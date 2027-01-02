"""The file repository: the whole store in one file, read once and written whole when a block of writes ends.

``JsonRepository`` and ``YamlRepository`` are this one store with two formats. Each says only how
its file's text becomes data and back. :class:`FileRepositoryBase` holds the rest of the port.

The repository writes atomically. It writes the whole store to a temporary file in the same
directory, and flushes that file with ``os.fsync``. Then ``os.replace`` renames that file into place,
so the storage file is never partly written.
"""

import functools
import os
import stat
import tempfile
import threading
from abc import ABC, abstractmethod
from collections.abc import Callable, Collection, Iterator, Mapping
from contextlib import contextmanager, suppress
from pathlib import Path
from types import MappingProxyType
from typing import Concatenate, Final, Literal, NamedTuple
from uuid import UUID

from taxomesh.adapters.repositories._external_id import (
    bulk_ids_by_external_id,
    bulk_lookup_by_external_id,
    check_external_id_unique,
)
from taxomesh.adapters.repositories._relation_types import require_relation_types
from taxomesh.adapters.repositories._root_links import normalise_root_links
from taxomesh.adapters.repositories._version import row_to_store
from taxomesh.domain.constants import ROOT_CATEGORY_NAME
from taxomesh.domain.info import RepositoryInfo
from taxomesh.domain.models import (
    Category,
    CategoryParentLink,
    Item,
    ItemCategoryLink,
    ItemRelationLink,
    ItemTagLink,
    Tag,
)
from taxomesh.exceptions import TaxomeshRepositoryError

# The encoding of every storage file.
ENCODING: Final[str] = "utf-8"

# The suffix of the temporary file a write fills before renaming it into place.
TEMP_SUFFIX: Final[str] = ".tmp"

# The key of a document that holds the category links of the items. A store written before 2.0 holds
# them under the earlier key: the store reads it, and writes the document back with the key of today.
ITEM_CATEGORY_LINKS_KEY: Final = "item_category_links"
EARLIER_ITEM_CATEGORY_LINKS_KEY: Final = "item_parent_links"

# What every write stores under the earlier key, in a list. A version before 2.0 reads each entry of
# that key as a link, so it fails to load the store, and its error shows these words. Without the
# marker, it would load the store with no category link, and drop the links at its next write. The
# mapping has one key: pydantic cuts a longer input in the message that 1.x prints.
EARLIER_KEY_MARKER: Final[Mapping[str, str]] = MappingProxyType({"needs": "taxomesh 2.0 or later"})

# What identifies one version of the file: its inode, its modification time and its size. A write
# renames a new file into place, so any write by anyone changes the inode.
type FileStamp = tuple[int, int, int]


def _stamp_of(status: os.stat_result) -> FileStamp:
    """Return the stamp of the file ``status`` describes."""
    return status.st_ino, status.st_mtime_ns, status.st_size


def _reading[S: FileRepositoryBase, **P, R](method: Callable[Concatenate[S, P], R]) -> Callable[Concatenate[S, P], R]:
    """Run a read whole while holding the store's lock, so no thread changes memory while the read runs."""

    @functools.wraps(method)
    def locked(self: S, /, *args: P.args, **kwargs: P.kwargs) -> R:
        with self._lock:
            return method(self, *args, **kwargs)

    return locked


def _writing[S: FileRepositoryBase, **P, R](method: Callable[Concatenate[S, P], R]) -> Callable[Concatenate[S, P], R]:
    """Run a write as an ``atomic()`` block of its own, so its checks and its change are one step.

    A write called outside a block therefore writes the file when it returns. A write called inside
    a block changes memory, and the outermost block writes the file.
    """

    @functools.wraps(method)
    def block(self: S, /, *args: P.args, **kwargs: P.kwargs) -> R:
        with self.atomic():
            return method(self, *args, **kwargs)

    return block


# The key of each kind of link: the fields that name one link of the kind.
def _tag_link_key(link: ItemTagLink) -> tuple[UUID, UUID]:
    return link.item_id, link.tag_id


def _parent_link_key(link: CategoryParentLink) -> tuple[UUID, UUID]:
    return link.category_id, link.parent_category_id


def _item_category_link_key(link: ItemCategoryLink) -> tuple[UUID, UUID]:
    return link.item_id, link.category_id


def _relation_key(link: ItemRelationLink) -> tuple[UUID, UUID, str]:
    return link.source_item_id, link.target_item_id, link.relation_type


def _upsert[L](links: list[L], link: L, key: Callable[[L], object]) -> None:
    """Put ``link`` in the place of the first link with its key, or append it when no link has its key."""
    wanted = key(link)
    for index, existing in enumerate(links):
        if key(existing) == wanted:
            links[index] = link
            return
    links.append(link)


def _upsert_all[L](links: list[L], new: Collection[L], key: Callable[[L], object]) -> None:
    """Put each of ``new`` where ``_upsert`` would, in one walk of ``links``. Of two with one key, the last stays."""
    waiting = {key(link): link for link in new}
    links[:] = [waiting.pop(key(link), link) for link in links]
    links.extend(waiting.values())


def _discard[L](links: list[L], key: Callable[[L], object], wanted: object) -> bool:
    """Remove each link whose key is ``wanted``, and return whether one was there.

    The list changes in place. A block takes a copy of memory before it starts, and that copy holds
    other lists. So a block that fails still puts back the links (see ``atomic``).
    """
    kept = [link for link in links if key(link) != wanted]
    removed = len(kept) < len(links)
    links[:] = kept
    return removed


def _rows_by_id[R: (Category, Item)](
    rows: Mapping[UUID, R], row_ids: Collection[UUID], enabled: bool | None
) -> dict[UUID, R]:
    """Return the rows whose identifier is in ``row_ids``, by identifier.

    ``enabled=None`` keeps every such row, and ``True`` or ``False`` keeps the rows with that value.
    """
    result: dict[UUID, R] = {}
    for row_id in row_ids:
        row = rows.get(row_id)
        if row is not None and (enabled is None or row.enabled == enabled):
            result[row_id] = row
    return result


def _rows_by_slug[R: (Category, Item)](
    rows: Mapping[UUID, R], slugs: Collection[str], enabled: bool | None
) -> dict[str, R]:
    """Return the rows whose slug is in ``slugs`` and that ``enabled`` keeps, as in ``_rows_by_id``, by slug."""
    wanted = set(slugs)
    return {row.slug: row for row in rows.values() if row.slug in wanted and enabled in (None, row.enabled)}


# The order of a relation read, by direction.
_RELATION_ORDER: Final[dict[str, Callable[[ItemRelationLink], tuple[object, ...]]]] = {
    "outgoing": lambda lnk: (str(lnk.source_item_id), lnk.relation_type, lnk.sort_index, str(lnk.target_item_id)),
    "incoming": lambda lnk: (str(lnk.target_item_id), lnk.relation_type, lnk.sort_index, str(lnk.source_item_id)),
    "both": lambda lnk: (lnk.sort_index, str(lnk.source_item_id), str(lnk.target_item_id)),
}


class _Contents(NamedTuple):
    """What a file store holds in memory: its rows and its links, as the file holds them."""

    categories: dict[UUID, Category]
    items: dict[UUID, Item]
    tags: dict[UUID, Tag]
    item_tag_links: list[ItemTagLink]
    category_parent_links: list[CategoryParentLink]
    item_category_links: list[ItemCategoryLink]
    item_relation_links: list[ItemRelationLink]


class FileRepositoryBase(ABC):
    """The repository port over one file that holds the whole store.

    The repository reads the file once, when it is built. Every read answers from memory. Every
    write changes memory, and the ``atomic()`` block that it runs in writes the whole store back to
    the file. A subclass names the format: :meth:`_parse` turns the file's text into a document, and
    :meth:`_render` turns a document into text.

    Threads may share one repository. Each member runs whole, holding the repository's lock, before
    another thread's member starts.

    A file has one writer. A repository records the file it read, and refuses to write once
    another writer has changed it. A new repository reads the change. The check runs when a block
    starts and before it writes. So when two repositories write at the same moment, in one process
    or in two, one write can still be lost.

    Args:
        path: The path of the storage file. The repository creates the parent directories that do
            not exist.

    Raises:
        TaxomeshRepositoryError: If ``path`` is a directory, if the file exists but cannot be read
            or parsed, or if a new file cannot be written.
    """

    def __init__(self, path: Path | str) -> None:
        """Open the store at ``path``, and create the file and its directories when they are not there.

        Args:
            path: The path of the storage file.

        Raises:
            TaxomeshRepositoryError: If the path is a directory, if the file exists but cannot be
                read or parsed, or if a new file cannot be written.
        """
        self._path = Path(path)
        self._lock = threading.RLock()
        # The thread whose ``atomic()`` block is open, or ``None``.
        self._block_thread: int | None = None
        self._stamp: FileStamp | None = None
        # The stamp of the file a write is putting in place, from just before its rename.
        self._pending_stamp: FileStamp | None = None
        self._categories: dict[UUID, Category] = {}
        self._items: dict[UUID, Item] = {}
        self._tags: dict[UUID, Tag] = {}
        self._item_tag_links: list[ItemTagLink] = []
        self._category_parent_links: list[CategoryParentLink] = []
        self._item_category_links: list[ItemCategoryLink] = []
        self._item_relation_links: list[ItemRelationLink] = []

        status = self._stat()
        if status is None:
            try:
                self._path.parent.mkdir(parents=True, exist_ok=True)
            except OSError as exc:
                raise TaxomeshRepositoryError(f"Could not write {self._path}: {exc}") from exc
            self._flush()
        elif stat.S_ISDIR(status.st_mode):
            raise TaxomeshRepositoryError(f"path is a directory, not a file: {self._path}")
        else:
            self._load()

    def __repr__(self) -> str:
        """Return the constructor call that opens the same file, as text."""
        return f"{type(self).__name__}({str(self._path)!r})"

    # ------------------------------------------------------------------
    # The format
    # ------------------------------------------------------------------

    @abstractmethod
    def _parse(self, text: str) -> object:
        """Return the document the file's text holds.

        Args:
            text: The whole file.

        Returns:
            The parsed document, which a store holds as a mapping.
        """

    @abstractmethod
    def _render(self, document: Mapping[str, object]) -> str:
        """Return the text of a file that holds this document.

        Args:
            document: The whole store, made of plain JSON values.

        Returns:
            The file's new text.
        """

    # ------------------------------------------------------------------
    # Atomicity boundary
    # ------------------------------------------------------------------

    @contextmanager
    def atomic(self) -> Iterator[None]:
        """Run the block alone, and store its writes together when it ends, or not at all.

        The block holds the repository's lock, so no other thread reads or writes while it runs. A
        write inside the block changes memory alone. When the outermost block ends, it writes the
        whole store to the file once, or not at all when the block changed nothing.

        When the block raises, memory gets back a copy of what it held before the block. A block
        inside another one puts back only its own changes, and the outer block goes on. When the
        write to the file fails, the outermost block puts memory back and raises, so memory and file
        are as they were before it.

        Once the new file is in place, memory keeps the block and the repository records the file's
        stamp. The file then holds the block, so an interrupt that arrives before the block returns
        loses nothing.

        A process that stops inside a block loses the block: the file holds what it held before.

        Raises:
            TaxomeshRepositoryError: If another writer changed the file since this repository read
                it, when the outermost block starts or when it is about to write. Also if the file
                cannot be written.
        """
        with self._lock:
            outer = self._block_thread
            if outer is None:
                self._require_unchanged()
            before, stamp = self._contents(), self._stamp
            try:
                if outer is None:
                    self._block_thread, self._pending_stamp = threading.get_ident(), None
                yield
                if outer is None and self._contents() != before:
                    self._require_unchanged()
                    self._flush()
            except BaseException:
                if self._stamp == stamp:
                    self._settle(before)
                raise
            finally:
                self._block_thread = outer

    @property
    def in_transaction(self) -> bool:
        """Whether an ``atomic()`` block of this repository is open on the calling thread."""
        return self._block_thread == threading.get_ident()

    # ------------------------------------------------------------------
    # Internal helpers
    # ------------------------------------------------------------------

    def _load(self) -> None:
        """Read what the file holds into memory, and record the file's stamp.

        The method drops each link that names a row that is not stored, and links each category
        that holds no parent link to the implicit root.

        Raises:
            TaxomeshRepositoryError: If the file cannot be read or parsed.
        """
        try:
            with self._path.open(encoding=ENCODING) as fh:
                text = fh.read()
                stamp = _stamp_of(os.fstat(fh.fileno()))
            document = self._parse(text)
            if not isinstance(document, dict):
                raise ValueError("The file must hold a mapping")
            item_category_links = document.get(ITEM_CATEGORY_LINKS_KEY)
            if item_category_links is None:
                earlier = document.get(EARLIER_ITEM_CATEGORY_LINKS_KEY, [])
                item_category_links = [lnk for lnk in earlier if lnk != EARLIER_KEY_MARKER]
            contents = _Contents(
                categories={UUID(k): Category.model_validate(v) for k, v in document.get("categories", {}).items()},
                items={UUID(k): Item.model_validate(v) for k, v in document.get("items", {}).items()},
                tags={UUID(k): Tag.model_validate(v) for k, v in document.get("tags", {}).items()},
                item_tag_links=[ItemTagLink.model_validate(lnk) for lnk in document.get("item_tag_links", [])],
                category_parent_links=[
                    CategoryParentLink.model_validate(lnk) for lnk in document.get("category_parent_links", [])
                ],
                item_category_links=[ItemCategoryLink.model_validate(lnk) for lnk in item_category_links],
                item_relation_links=[
                    ItemRelationLink.model_validate(lnk) for lnk in document.get("item_relation_links", [])
                ],
            )
        except Exception as exc:
            raise TaxomeshRepositoryError(f"Could not load repository from {self._path}: {exc}") from exc
        self._stamp = stamp
        self._put(contents)
        self._drop_dangling_links()
        self._category_parent_links, self._item_category_links = normalise_root_links(
            self._categories, self._category_parent_links, self._item_category_links
        )

    def _contents(self) -> _Contents:
        """Return a copy of what memory holds, which no later write changes.

        The method copies the dicts and the lists, and shares the rows. Rows are frozen, so this is
        a full copy.
        """
        return _Contents(
            categories=dict(self._categories),
            items=dict(self._items),
            tags=dict(self._tags),
            item_tag_links=list(self._item_tag_links),
            category_parent_links=list(self._category_parent_links),
            item_category_links=list(self._item_category_links),
            item_relation_links=list(self._item_relation_links),
        )

    def _put(self, contents: _Contents) -> None:
        """Make memory hold ``contents``."""
        self._categories, self._items, self._tags = contents.categories, contents.items, contents.tags
        self._item_tag_links = contents.item_tag_links
        self._category_parent_links = contents.category_parent_links
        self._item_category_links = contents.item_category_links
        self._item_relation_links = contents.item_relation_links

    def _stat(self) -> os.stat_result | None:
        """Return the status of the store file, or ``None`` when there is no file.

        Raises:
            TaxomeshRepositoryError: If the file's status cannot be read, such as when the process
                has no permission to search the file's directory.
        """
        try:
            return self._path.stat()
        except FileNotFoundError:
            return None
        except OSError as exc:
            raise TaxomeshRepositoryError(f"Could not read {self._path}: {exc}") from exc

    def _settle(self, before: _Contents) -> None:
        """Put memory back after a block that failed with no new stamp recorded, unless the file holds the block.

        The file holds the block when its stamp is the pending one. In that case the rename was done,
        and the repository had not yet recorded the stamp. Memory then keeps the block, and the
        repository records the stamp. Otherwise memory gets back ``before``. A status that cannot be
        read counts as the old file, so the caller gets the block's own error.

        Args:
            before: What memory held before the block.
        """
        try:
            status = self._stat()
        except TaxomeshRepositoryError:
            status = None
        if self._pending_stamp is not None and status is not None and _stamp_of(status) == self._pending_stamp:
            self._stamp = self._pending_stamp
        else:
            self._put(before)

    def _require_unchanged(self) -> None:
        """Refuse to write over a file another writer changed since this repository read it.

        Raises:
            TaxomeshRepositoryError: If the file is gone, if its status cannot be read, or if its
                stamp is not the recorded one. The recorded stamp is the one from when this
                repository last read or wrote the file.
        """
        status = self._stat()
        current = None if status is None else _stamp_of(status)
        if current != self._stamp:
            raise TaxomeshRepositoryError(
                f"{self._path} changed since this repository read it: build a new repository to read the change"
            )

    def _drop_dangling_links(self) -> None:
        """Drop every link that names a row that is not stored.

        Each delete calls this after it removes its row, so the same write deletes every link that
        names that row. Loading calls it too, so a store that holds such links loads without them,
        and the next save writes the store without them.
        """
        self._item_tag_links = [
            lnk for lnk in self._item_tag_links if lnk.item_id in self._items and lnk.tag_id in self._tags
        ]
        self._category_parent_links = [
            lnk
            for lnk in self._category_parent_links
            if lnk.category_id in self._categories and lnk.parent_category_id in self._categories
        ]
        self._item_category_links = [
            lnk
            for lnk in self._item_category_links
            if lnk.item_id in self._items and lnk.category_id in self._categories
        ]
        self._item_relation_links = [
            lnk
            for lnk in self._item_relation_links
            if lnk.source_item_id in self._items and lnk.target_item_id in self._items
        ]

    def _document(self) -> dict[str, object]:
        """Return the whole store as the document the file holds."""
        return {
            "categories": {str(k): v.model_dump(mode="json") for k, v in self._categories.items()},
            "items": {str(k): v.model_dump(mode="json") for k, v in self._items.items()},
            "tags": {str(k): v.model_dump(mode="json") for k, v in self._tags.items()},
            "item_tag_links": [lnk.model_dump(mode="json") for lnk in self._item_tag_links],
            "category_parent_links": [lnk.model_dump(mode="json") for lnk in self._category_parent_links],
            ITEM_CATEGORY_LINKS_KEY: [lnk.model_dump(mode="json") for lnk in self._item_category_links],
            EARLIER_ITEM_CATEGORY_LINKS_KEY: [dict(EARLIER_KEY_MARKER)],
            "item_relation_links": [lnk.model_dump(mode="json") for lnk in self._item_relation_links],
        }

    def _flush(self) -> None:
        """Write the whole store to the file atomically, or raise and leave the file as it was.

        The method turns the whole store into text, and writes the text to a temporary file in the
        same directory. It calls ``os.fsync`` to flush the buffers of the operating system. Then
        ``os.replace`` puts the temporary file over the storage file, which is an atomic rename on
        POSIX. When a step fails, the storage file still holds what it held before, and the method
        removes the temporary file when it can. The new file has the mode of the file that it
        replaces. After a failure, the block that called this puts memory back (see ``atomic``).

        Raises:
            TaxomeshRepositoryError: If the store cannot be written.
        """
        tmp_path: Path | None = None
        try:
            payload = self._render(self._document())
            fd, tmp_path_str = tempfile.mkstemp(dir=self._path.parent, suffix=TEMP_SUFFIX)
            tmp_path = Path(tmp_path_str)
            with os.fdopen(fd, "w", encoding=ENCODING) as fh:
                with suppress(FileNotFoundError):
                    os.fchmod(fh.fileno(), stat.S_IMODE(self._path.stat().st_mode))
                fh.write(payload)
                fh.flush()
                os.fsync(fh.fileno())
                stamp = _stamp_of(os.fstat(fh.fileno()))
            self._pending_stamp = stamp
            os.replace(tmp_path, self._path)
            self._stamp = stamp
        except BaseException as exc:
            if tmp_path is not None:
                with suppress(OSError):
                    tmp_path.unlink(missing_ok=True)
            if not isinstance(exc, Exception):
                raise
            raise TaxomeshRepositoryError(f"Could not write {self._path}: {exc}") from exc

    # ------------------------------------------------------------------
    # Category
    # ------------------------------------------------------------------

    @_writing
    def save_category(self, category: Category, *, expected_version: int | None = None) -> Category:
        """Store a category row: insert it, or replace the stored row with its identifier.

        The given row does not change. An update stores the version of the row that it replaces
        plus one. A write that stores the implicit root also restores the root invariant, as a
        load does. Each category that holds no parent link gains a link to the root.

        Args:
            category: The category row to store.
            expected_version: The version that the stored row must be at, or ``None`` for no
                comparison. The repository compares it before it writes anything.

        Returns:
            The row as stored, with the version that the repository assigned.

        Raises:
            TaxomeshVersionConflictError: If ``expected_version`` is given and the stored row is
                not at it, or no row is stored.
            TaxomeshDuplicateExternalIdError: If ``category.external_id`` is not ``None`` and another
                category already has it.
            TaxomeshRepositoryError: If another writer changed the file since this repository read
                it, or the file cannot be written. The repository writes nothing.
        """
        replaced = self._categories.get(category.category_id)
        stored = row_to_store(
            category,
            replaced,
            expected_version=expected_version,
            entity_name="category",
            entity_id=category.category_id,
        )
        check_external_id_unique(category.category_id, category.external_id, self._categories, "category")
        self._categories[category.category_id] = stored
        if stored.name == ROOT_CATEGORY_NAME:
            # A load of the file that this write makes links each category with no parent to the root.
            # Memory gets the same links, in the same write.
            self._category_parent_links, self._item_category_links = normalise_root_links(
                self._categories, self._category_parent_links, self._item_category_links
            )
        return stored

    @_reading
    def get_category_by_id(self, category_id: UUID) -> Category | None:
        """Return the category with this identifier, or ``None``.

        Args:
            category_id: The identifier of the category.

        Returns:
            The category row, or ``None`` when no category with this identifier is stored.
        """
        return self._categories.get(category_id)

    @_reading
    def list_categories(self, *, enabled: bool | None = True) -> list[Category]:
        """Return the stored categories, ordered by name and then by identifier.

        Args:
            enabled: ``True`` (the default) returns only the enabled categories, ``False`` only the
                disabled ones, and ``None`` all of them.

        Returns:
            The matching categories, ordered by ``(name ASC, category_id ASC)``. The list is empty
            when none match.
        """
        cats = list(self._categories.values())
        if enabled is not None:
            cats = [c for c in cats if c.enabled == enabled]
        return sorted(cats, key=lambda c: (c.name, str(c.category_id)))

    @_writing
    def delete_category(self, category_id: UUID) -> bool:
        """Delete a category and every link that names it, in one write.

        The links deleted with it are its parent links, as child and as parent, and its
        category links.

        Args:
            category_id: The identifier of the category to delete.

        Returns:
            ``True`` if the category was stored and is deleted. ``False`` if it was not stored.

        Raises:
            TaxomeshRepositoryError: If another writer changed the file since this repository read
                it, or the file cannot be written. The repository writes nothing.
        """
        if category_id not in self._categories:
            return False
        del self._categories[category_id]
        self._drop_dangling_links()
        return True

    # ------------------------------------------------------------------
    # Item
    # ------------------------------------------------------------------

    @_writing
    def save_item(self, item: Item, *, expected_version: int | None = None) -> Item:
        """Store an item row: insert it, or replace the stored row with its identifier.

        The given row does not change. An update stores the version of the row that it replaces
        plus one.

        Args:
            item: The item row to store.
            expected_version: The version that the stored row must be at, or ``None`` for no
                comparison. The repository compares it before it writes anything.

        Returns:
            The row as stored, with the version that the repository assigned.

        Raises:
            TaxomeshVersionConflictError: If ``expected_version`` is given and the stored row is
                not at it, or no row is stored.
            TaxomeshDuplicateExternalIdError: If ``item.external_id`` is not ``None`` and another item
                already has it.
            TaxomeshRepositoryError: If another writer changed the file since this repository read
                it, or the file cannot be written. The repository writes nothing.
        """
        replaced = self._items.get(item.item_id)
        stored = row_to_store(
            item,
            replaced,
            expected_version=expected_version,
            entity_name="item",
            entity_id=item.item_id,
        )
        check_external_id_unique(item.item_id, item.external_id, self._items, "item")
        self._items[item.item_id] = stored
        return stored

    @_reading
    def get_item_by_id(self, item_id: UUID) -> Item | None:
        """Return the item with this identifier, or ``None``.

        Args:
            item_id: The identifier of the item.

        Returns:
            The item row, or ``None`` when no item with this identifier is stored.
        """
        return self._items.get(item_id)

    @_reading
    def list_items(self, *, enabled: bool | None = True) -> list[Item]:
        """Return the stored items, ordered by name and then by identifier.

        Args:
            enabled: ``True`` (the default) returns only the enabled items, ``False`` only the
                disabled ones, and ``None`` all of them.

        Returns:
            The matching items, ordered by ``(name ASC, item_id ASC)``. The list is empty when none
            match.
        """
        items = list(self._items.values())
        if enabled is not None:
            items = [i for i in items if i.enabled == enabled]
        return sorted(items, key=lambda i: (i.name, str(i.item_id)))

    @_writing
    def delete_item(self, item_id: UUID) -> bool:
        """Delete an item and every link that names it, in one write.

        The links deleted with it are its category links, its tag links and its relations at either
        end.

        Args:
            item_id: The identifier of the item to delete.

        Returns:
            ``True`` if the item was stored and is deleted. ``False`` if it was not stored.

        Raises:
            TaxomeshRepositoryError: If another writer changed the file since this repository read
                it, or the file cannot be written. The repository writes nothing.
        """
        if item_id not in self._items:
            return False
        del self._items[item_id]
        self._drop_dangling_links()
        return True

    # ------------------------------------------------------------------
    # Tag
    # ------------------------------------------------------------------

    @_writing
    def save_tag(self, tag: Tag) -> None:
        """Store a tag row: insert it, or replace the stored row with its identifier.

        Args:
            tag: The tag row to store.

        Raises:
            TaxomeshRepositoryError: If another writer changed the file since this repository read
                it, or the file cannot be written. The repository writes nothing.
        """
        self._tags[tag.tag_id] = tag

    @_reading
    def get_tag_by_id(self, tag_id: UUID) -> Tag | None:
        """Return the tag with this identifier, or ``None``.

        Args:
            tag_id: The identifier of the tag.

        Returns:
            The tag row, or ``None`` when no tag with this identifier is stored.
        """
        return self._tags.get(tag_id)

    @_reading
    def list_tags(self) -> list[Tag]:
        """Return every stored tag.

        Returns:
            Every tag row. The list is empty when no tag is stored.
        """
        return list(self._tags.values())

    @_reading
    def get_many_tags_by_id(self, tag_ids: Collection[UUID]) -> Mapping[UUID, Tag]:
        """Return the tags whose ``tag_id`` is in ``tag_ids``.

        Args:
            tag_ids: The identifiers of the tags to look up.

        Returns:
            A dict from the identifier of each stored tag to its row. The dict leaves out an
            identifier that names no stored tag, and the method raises no error.
        """
        return {tag_id: self._tags[tag_id] for tag_id in tag_ids if tag_id in self._tags}

    @_writing
    def delete_tag(self, tag_id: UUID) -> bool:
        """Delete a tag and every link that names it, in one write.

        The links deleted with it are its tag links.

        Args:
            tag_id: The identifier of the tag to delete.

        Returns:
            ``True`` if the tag was stored and is deleted. ``False`` if it was not stored.

        Raises:
            TaxomeshRepositoryError: If another writer changed the file since this repository read
                it, or the file cannot be written. The repository writes nothing.
        """
        if tag_id not in self._tags:
            return False
        del self._tags[tag_id]
        self._drop_dangling_links()
        return True

    # ------------------------------------------------------------------
    # Tag ↔ Item association
    # ------------------------------------------------------------------

    @_writing
    def save_item_tag_link(self, link: ItemTagLink) -> None:
        """Store a tag link: the tag on the item. Nothing changes when the link is already stored.

        Args:
            link: The tag link to store.

        Raises:
            TaxomeshRepositoryError: If another writer changed the file since this repository read
                it, or the file cannot be written. The repository writes nothing.
        """
        already_linked = any(_tag_link_key(lnk) == _tag_link_key(link) for lnk in self._item_tag_links)
        if not already_linked:
            self._item_tag_links.append(link)

    @_writing
    def delete_item_tag_link(self, item_id: UUID, tag_id: UUID) -> bool:
        """Delete the tag link of this tag on this item.

        Args:
            item_id: The identifier of the item.
            tag_id: The identifier of the tag.

        Returns:
            ``True`` if the link was stored and is deleted. ``False`` if it was not stored.

        Raises:
            TaxomeshRepositoryError: If another writer changed the file since this repository read
                it, or the file cannot be written. The repository writes nothing.
        """
        return _discard(self._item_tag_links, _tag_link_key, (item_id, tag_id))

    @_reading
    def list_item_tag_links(
        self,
        *,
        item_ids: Collection[UUID] | None = None,
        tag_ids: Collection[UUID] | None = None,
    ) -> list[ItemTagLink]:
        """Return the stored tag links, filtered by either end when a filter is given.

        Args:
            item_ids: When given, only the links whose ``item_id`` is in it. An empty collection
                returns ``[]``: it is not "no filter".
            tag_ids: When given, only the links whose ``tag_id`` is in it. An empty collection
                returns ``[]``: it is not "no filter". When both filters are given, a link must
                match both.

        Returns:
            The matching tag links, ordered by ``(item_id ASC, tag_id ASC)``.
        """
        links: list[ItemTagLink] = self._item_tag_links
        if item_ids is not None:
            wanted_items = set(item_ids)
            links = [lnk for lnk in links if lnk.item_id in wanted_items]
        if tag_ids is not None:
            wanted_tags = set(tag_ids)
            links = [lnk for lnk in links if lnk.tag_id in wanted_tags]
        return sorted(links, key=lambda lnk: (str(lnk.item_id), str(lnk.tag_id)))

    # ------------------------------------------------------------------
    # Category parent links
    # ------------------------------------------------------------------

    @_writing
    def save_category_parent_link(self, link: CategoryParentLink) -> None:
        """Store a parent link: insert it, or update the stored one.

        When a link with the same ``(category_id, parent_category_id)`` is stored, the given link
        takes its place, with its own ``sort_index``. The repository creates no second link.

        Args:
            link: The parent link to store.

        Raises:
            TaxomeshRepositoryError: If another writer changed the file since this repository read
                it, or the file cannot be written. The repository writes nothing.
        """
        _upsert(self._category_parent_links, link, _parent_link_key)

    @_writing
    def save_category_parent_links(self, links: Collection[CategoryParentLink]) -> None:
        """Store each parent link as ``save_category_parent_link`` does, in one walk of the stored links.

        Args:
            links: The parent links to store. When it is empty, the repository writes nothing. Of two with
                the same ``(category_id, parent_category_id)``, it stores the last.

        Raises:
            TaxomeshRepositoryError: If another writer changed the file since this repository read
                it, or the file cannot be written. The repository writes nothing.
        """
        _upsert_all(self._category_parent_links, links, _parent_link_key)

    @_reading
    def list_category_parent_links(
        self,
        *,
        category_ids: Collection[UUID] | None = None,
        parent_category_ids: Collection[UUID] | None = None,
    ) -> list[CategoryParentLink]:
        """Return the stored parent links, filtered by either end when a filter is given.

        Args:
            category_ids: When given, only the links whose ``category_id`` is in it. An empty
                collection returns ``[]``: it is not "no filter". ``None`` (the default) applies no
                child filter.
            parent_category_ids: When given, only the links whose ``parent_category_id`` is in it.
                An empty collection returns ``[]``: it is not "no filter". ``None`` (the default)
                applies no parent filter. When both filters are given, a link must match both.

        Returns:
            The matching parent links, ordered by ``(parent_category_id ASC, sort_index ASC,
            category_id ASC)``.
        """
        links = self._category_parent_links
        if category_ids is not None:
            wanted_children = set(category_ids)
            links = [lnk for lnk in links if lnk.category_id in wanted_children]
        if parent_category_ids is not None:
            wanted = set(parent_category_ids)
            links = [lnk for lnk in links if lnk.parent_category_id in wanted]
        return sorted(
            links,
            key=lambda lnk: (str(lnk.parent_category_id), lnk.sort_index, str(lnk.category_id)),
        )

    # ------------------------------------------------------------------
    # Item → category link
    # ------------------------------------------------------------------

    @_writing
    def save_item_category_link(self, link: ItemCategoryLink) -> None:
        """Store a category link: insert it, or update the stored one.

        When a category link with the same ``(item_id, category_id)`` is stored, the given category link
        takes its place, with its own ``sort_index``. The repository creates no second category link.

        Args:
            link: The category link to store.

        Raises:
            TaxomeshRepositoryError: If another writer changed the file since this repository read
                it, or the file cannot be written. The repository writes nothing.
        """
        _upsert(self._item_category_links, link, _item_category_link_key)

    @_writing
    def save_item_category_links(self, links: Collection[ItemCategoryLink]) -> None:
        """Store each category link as ``save_item_category_link`` does, in one walk of the stored links.

        Args:
            links: The category links to store. When it is empty, the repository writes nothing. Of two with
                the same ``(item_id, category_id)``, it stores the last.

        Raises:
            TaxomeshRepositoryError: If another writer changed the file since this repository read
                it, or the file cannot be written. The repository writes nothing.
        """
        _upsert_all(self._item_category_links, links, _item_category_link_key)

    @_reading
    def list_item_category_links(
        self,
        *,
        item_ids: Collection[UUID] | None = None,
        category_ids: Collection[UUID] | None = None,
    ) -> list[ItemCategoryLink]:
        """Return the stored category links, filtered by either end when a filter is given.

        Args:
            item_ids: When given, only the category links whose ``item_id`` is in it.
            category_ids: When given, only the category links whose ``category_id`` is in it. An empty
                collection in either filter returns ``[]``: it is not "no filter". When both
                filters are given, a category link must match both.

        Returns:
            The matching category links, ordered by ``(category_id ASC, sort_index ASC, item_id ASC)``.
        """
        links: list[ItemCategoryLink] = self._item_category_links
        if item_ids is not None:
            wanted_items = set(item_ids)
            links = [lnk for lnk in links if lnk.item_id in wanted_items]
        if category_ids is not None:
            wanted = set(category_ids)
            links = [lnk for lnk in links if lnk.category_id in wanted]
        return sorted(
            links,
            key=lambda lnk: (str(lnk.category_id), lnk.sort_index, str(lnk.item_id)),
        )

    @_writing
    def delete_category_parent_link(self, category_id: UUID, parent_category_id: UUID) -> bool:
        """Delete the parent link of this category under this parent.

        Args:
            category_id: The identifier of the child category.
            parent_category_id: The identifier of the parent category.

        Returns:
            ``True`` if the link was stored and is deleted. ``False`` if it was not stored.

        Raises:
            TaxomeshRepositoryError: If another writer changed the file since this repository read
                it, or the file cannot be written. The repository writes nothing.
        """
        return _discard(self._category_parent_links, _parent_link_key, (category_id, parent_category_id))

    @_writing
    def delete_item_category_link(self, item_id: UUID, category_id: UUID) -> bool:
        """Delete the category link of this item in this category.

        Args:
            item_id: The identifier of the item.
            category_id: The identifier of the category.

        Returns:
            ``True`` if the category link was stored and is deleted. ``False`` if it was not stored.

        Raises:
            TaxomeshRepositoryError: If another writer changed the file since this repository read
                it, or the file cannot be written. The repository writes nothing.
        """
        return _discard(self._item_category_links, _item_category_link_key, (item_id, category_id))

    # ------------------------------------------------------------------
    # Item relation links
    # ------------------------------------------------------------------

    @_writing
    def save_item_relation_link(self, link: ItemRelationLink) -> None:
        """Store a relation: insert it, or update the stored one.

        When a relation with the same ``(source_item_id, target_item_id, relation_type)`` is
        stored, the given relation takes its place, with its own ``sort_index`` and ``metadata``.
        The repository creates no second relation.

        Args:
            link: The relation to store.

        Raises:
            TaxomeshRepositoryError: If another writer changed the file since this repository read
                it, or the file cannot be written. The repository writes nothing.
        """
        _upsert(self._item_relation_links, link, _relation_key)

    @_reading
    def list_item_relation_links(
        self,
        item_ids: Collection[UUID],
        *,
        relation_types: Collection[str] | None = None,
        direction: Literal["outgoing", "incoming", "both"] = "outgoing",
    ) -> list[ItemRelationLink]:
        """Return the relations of the given items in one pass over the stored relations.

        Their order is the order of the direction. One identifier is kept in a tuple, where a member
        test is one comparison and no hash.
        """
        wanted = tuple(item_ids) if len(item_ids) == 1 else set(item_ids)
        return sorted(self._relations_of(wanted, relation_types, direction), key=_RELATION_ORDER[direction])

    def _relations_of(
        self,
        item_ids: Collection[UUID],
        relation_types: Collection[str] | None,
        direction: Literal["outgoing", "incoming", "both"],
    ) -> list[ItemRelationLink]:
        """Return the stored relations that have one of ``item_ids`` at the end that ``direction`` names.

        ``"both"`` matches either end, and returns each relation once.

        Args:
            item_ids: The identifiers of the items: a set for many items, or a tuple for one item. A
                member test on a tuple of one is one comparison and no hash, so it costs less than
                on a set.
            relation_types: The relation types to keep. ``None`` or an empty collection is no filter.
            direction: ``"outgoing"``, ``"incoming"`` or ``"both"``.

        Raises:
            TypeError: If ``relation_types`` is a ``str``, even when ``item_ids`` is empty.
        """
        require_relation_types(relation_types)
        if not item_ids:
            return []
        links = self._item_relation_links
        if direction == "outgoing":
            relations = [lnk for lnk in links if lnk.source_item_id in item_ids]
        elif direction == "incoming":
            relations = [lnk for lnk in links if lnk.target_item_id in item_ids]
        else:
            relations = [lnk for lnk in links if lnk.source_item_id in item_ids or lnk.target_item_id in item_ids]
        if relation_types:
            wanted_types = set(relation_types)
            relations = [lnk for lnk in relations if lnk.relation_type in wanted_types]
        return relations

    @_writing
    def delete_item_relation_link(
        self,
        source_item_id: UUID,
        target_item_id: UUID,
        relation_type: str,
    ) -> bool:
        """Delete the one relation that these three values name.

        Args:
            source_item_id: The identifier of the source item.
            target_item_id: The identifier of the target item.
            relation_type: The relation type exactly as stored: stripped and in lowercase.

        Returns:
            ``True`` if the relation was stored and is deleted. ``False`` if it was not stored.

        Raises:
            TaxomeshRepositoryError: If another writer changed the file since this repository read
                it, or the file cannot be written. The repository writes nothing.
        """
        return _discard(self._item_relation_links, _relation_key, (source_item_id, target_item_id, relation_type))

    # ------------------------------------------------------------------
    # External-ID lookup
    # ------------------------------------------------------------------

    @_reading
    def get_item_by_external_id(self, external_id: str) -> Item | None:
        """Return the item with this external id, or ``None``.

        Args:
            external_id: The external id to look up, in its stored form: a ``str``, never ``None``.

        Returns:
            The item row, or ``None`` when no item has this external id.
        """
        return next((item for item in self._items.values() if item.external_id == external_id), None)

    @_reading
    def get_category_by_external_id(self, external_id: str) -> Category | None:
        """Return the category with this external id, or ``None``.

        Args:
            external_id: The external id to look up, in its stored form: a ``str``, never ``None``.

        Returns:
            The category row, or ``None`` when no category has this external id. The repository
            does not leave out the implicit root: the caller does.
        """
        return next((cat for cat in self._categories.values() if cat.external_id == external_id), None)

    @_reading
    def get_many_items_by_id(
        self,
        item_ids: Collection[UUID],
        *,
        enabled: bool | None = None,
    ) -> Mapping[UUID, Item]:
        """Return the items whose ``item_id`` is in ``item_ids``.

        Args:
            item_ids: The identifiers of the items to look up, with no duplicates.
            enabled: ``True`` returns only the enabled items, ``False`` only the disabled ones, and
                ``None`` (the default) every matching item.

        Returns:
            A dict from the identifier of each stored item to its row. The dict leaves out an
            identifier that names no stored item, and the method raises no error.
        """
        return _rows_by_id(self._items, item_ids, enabled)

    @_reading
    def get_many_categories_by_id(
        self,
        category_ids: Collection[UUID],
        *,
        enabled: bool | None = None,
    ) -> Mapping[UUID, Category]:
        """Return the categories whose ``category_id`` is in ``category_ids``.

        Args:
            category_ids: The identifiers of the categories to look up, with no duplicates.
            enabled: ``True`` returns only the enabled categories, ``False`` only the disabled
                ones, and ``None`` (the default) every matching category.

        Returns:
            A dict from the identifier of each stored category to its row. The dict leaves out an
            identifier that names no stored category, and the method raises no error.
        """
        return _rows_by_id(self._categories, category_ids, enabled)

    @_reading
    def get_many_items_by_external_id(
        self,
        external_ids: Collection[str],
        *,
        enabled: bool | None = None,
    ) -> Mapping[str, Item]:
        """Return the items whose ``external_id`` is in ``external_ids``.

        Args:
            external_ids: The external ids to look up, in stored form, with no duplicates.
            enabled: ``True`` returns only the enabled items, ``False`` only the disabled ones, and
                ``None`` (the default) every matching item.

        Returns:
            A dict from the external id of each stored item to its row. The dict leaves out an
            external id that no stored item has, and the method raises no error.
        """
        return bulk_lookup_by_external_id(self._items, external_ids, enabled)

    @_reading
    def get_many_item_ids_by_external_id(
        self,
        external_ids: Collection[str],
        *,
        enabled: bool | None = None,
    ) -> Mapping[str, UUID]:
        """Return the identifier of each item whose ``external_id`` is in ``external_ids``, and build no row.

        Args:
            external_ids: The external ids to look up, in stored form, with no duplicates.
            enabled: ``True`` returns only the enabled items, ``False`` only the disabled ones, and
                ``None`` (the default) every matching item.

        Returns:
            A dict from the external id of each stored item to its ``item_id``. The dict leaves out
            an external id that no stored item has, and the method raises no error.
        """
        return bulk_ids_by_external_id(self._items, external_ids, enabled)

    @_reading
    def get_many_categories_by_external_id(
        self,
        external_ids: Collection[str],
        *,
        enabled: bool | None = None,
    ) -> Mapping[str, Category]:
        """Return the categories whose ``external_id`` is in ``external_ids``.

        The service leaves out the implicit root, and the repository does not: the repository
        returns the implicit root too when its external id matches.

        Args:
            external_ids: The external ids to look up, in stored form, with no duplicates.
            enabled: ``True`` returns only the enabled categories, ``False`` only the disabled
                ones, and ``None`` (the default) every matching category.

        Returns:
            A dict from the external id of each stored category to its row. The dict leaves out an
            external id that no stored category has, and the method raises no error.
        """
        return bulk_lookup_by_external_id(self._categories, external_ids, enabled)

    @_reading
    def get_many_category_ids_by_external_id(
        self,
        external_ids: Collection[str],
        *,
        enabled: bool | None = None,
    ) -> Mapping[str, UUID]:
        """Return the identifier of each category whose ``external_id`` is in ``external_ids``, and build no row.

        The service leaves out the implicit root, and the repository does not: the repository
        returns the identifier of the implicit root too when its external id matches.

        Args:
            external_ids: The external ids to look up, in stored form, with no duplicates.
            enabled: ``True`` returns only the enabled categories, ``False`` only the disabled ones, and
                ``None`` (the default) every matching category.

        Returns:
            A dict from the external id of each stored category to its ``category_id``. The dict leaves out
            an external id that no stored category has, and the method raises no error.
        """
        return bulk_ids_by_external_id(self._categories, external_ids, enabled)

    @_reading
    def get_item_by_slug(self, slug: str) -> Item | None:
        """Return the item with this slug, or ``None``.

        Args:
            slug: The slug to look up, which is not empty.

        Returns:
            The item row, or ``None`` when no item has this slug.
        """
        return next((i for i in self._items.values() if i.slug == slug), None)

    @_reading
    def get_category_by_slug(self, slug: str) -> Category | None:
        """Return the category with this slug, or ``None``.

        Args:
            slug: The slug to look up, which is not empty.

        Returns:
            The category row, or ``None`` when no category has this slug.
        """
        return next((c for c in self._categories.values() if c.slug == slug), None)

    @_reading
    def get_many_items_by_slug(self, slugs: Collection[str], *, enabled: bool | None = None) -> Mapping[str, Item]:
        """Return the items whose slug is in ``slugs``, keyed by slug.

        Args:
            slugs: The slugs to look up, none of them empty, with no duplicates.
            enabled: ``True`` returns only the enabled items, ``False`` only the disabled ones, and
                ``None`` (the default) every matching item.

        Returns:
            A dict from the slug of each stored item to its row. The dict leaves out a slug that no
            stored item has, and the method raises no error.
        """
        return _rows_by_slug(self._items, slugs, enabled)

    @_reading
    def get_many_categories_by_slug(
        self, slugs: Collection[str], *, enabled: bool | None = None
    ) -> Mapping[str, Category]:
        """Return the categories whose slug is in ``slugs``, keyed by slug.

        The service leaves out the implicit root, and the repository does not.

        Args:
            slugs: The slugs to look up, none of them empty, with no duplicates.
            enabled: ``True`` returns only the enabled categories, ``False`` only the disabled ones, and
                ``None`` (the default) every matching category.

        Returns:
            A dict from the slug of each stored category to its row. The dict leaves out a slug that no
            stored category has, and the method raises no error.
        """
        return _rows_by_slug(self._categories, slugs, enabled)

    # ------------------------------------------------------------------
    # The counts: optional members of the port
    # ------------------------------------------------------------------

    @_reading
    def count_items(
        self, *, category_id: UUID | None = None, tag_id: UUID | None = None, enabled: bool | None = True
    ) -> int:
        """Return the number of stored items that the filters and ``enabled`` keep.

        Args:
            category_id: When given, only the items in this category.
            tag_id: When given, only the items that have this tag.
            enabled: ``True`` (the default) counts only the enabled items, ``False`` only the
                disabled ones, and ``None`` all of them.

        Returns:
            The number of items.
        """
        item_ids = set(self._items)
        if category_id is not None:
            item_ids &= {lnk.item_id for lnk in self._item_category_links if lnk.category_id == category_id}
        if tag_id is not None:
            item_ids &= {lnk.item_id for lnk in self._item_tag_links if lnk.tag_id == tag_id}
        return sum(enabled is None or self._items[item_id].enabled == enabled for item_id in item_ids)

    @_reading
    def count_categories(
        self, *, parent_category_id: UUID | None = None, item_id: UUID | None = None, enabled: bool | None = True
    ) -> int:
        """Return the number of stored categories that the filter and ``enabled`` keep, without the implicit root.

        Args:
            parent_category_id: When given, only the children of this parent.
            item_id: When given, only the categories that this item is in.
            enabled: ``True`` (the default) counts only the enabled categories, ``False`` only the
                disabled ones, and ``None`` all of them.

        Returns:
            The number of categories.

        Raises:
            ValueError: If both ``parent_category_id`` and ``item_id`` are given.
        """
        if parent_category_id is not None and item_id is not None:
            raise ValueError("Pass parent_category_id or item_id, not both")
        category_ids = set(self._categories)
        if parent_category_id is not None:
            category_ids &= {
                lnk.category_id for lnk in self._category_parent_links if lnk.parent_category_id == parent_category_id
            }
        elif item_id is not None:
            category_ids &= {lnk.category_id for lnk in self._item_category_links if lnk.item_id == item_id}
        # The implicit root is the category with the reserved name that holds no parent link.
        named_as_root = {cid for cid in category_ids if self._categories[cid].name == ROOT_CATEGORY_NAME}
        if named_as_root:
            category_ids -= named_as_root - {lnk.category_id for lnk in self._category_parent_links}
        return sum(enabled is None or self._categories[cid].enabled == enabled for cid in category_ids)

    @_reading
    def count_tags(self) -> int:
        """Return the number of stored tags."""
        return len(self._tags)

    # ------------------------------------------------------------------
    # Configuration introspection
    # ------------------------------------------------------------------

    def describe(self) -> RepositoryInfo:
        """Return what this repository reports about itself.

        Returns:
            A :class:`RepositoryInfo` with the name of the class and the path of the storage file.
            Its ``diagnostics`` is empty: a file backend has nothing to report beyond its path.
        """
        return RepositoryInfo(backend=type(self).__name__, path=str(self._path), diagnostics={})
