"""The ``service.tags`` collection."""

from __future__ import annotations

from collections.abc import Collection, Iterable, Mapping, Sequence
from typing import Any, ClassVar
from uuid import UUID, uuid4

from taxomesh.application.collections.base import (
    EntityCollectionBase,
    _as_validation_error,
    _changed,
    _given,
    _require_collection,
    _require_plain_json,
)
from taxomesh.domain.models import Tag
from taxomesh.domain.refs import ItemRef, TagRef, item_id_of, tag_id_of
from taxomesh.domain.types import UNSET, UnsetType
from taxomesh.exceptions import TaxomeshNotFoundError, TaxomeshTagNotFoundError
from taxomesh.ports.repository import TaxomeshCountRepositoryBase
from taxomesh.utils.memoize import memoize


def _by_name(tags: Iterable[Tag], /) -> tuple[Tag, ...]:
    """Return the tags in the order of a tag listing: by name, then by identifier."""
    return tuple(sorted(tags, key=lambda tag: (tag.name, str(tag.tag_id))))


class TagCollection(EntityCollectionBase[Tag, TagRef]):
    """The tag collection of a service.

    The tag reads and writes are here: subscript and :meth:`get`, :meth:`get_many`, ``in`` and
    ``len()``, listing, creation, update and deletion. Subscript and :meth:`get` read one tag
    through the port's ``find_tag``.

    No member here takes an ``enabled`` filter. ``Tag`` has no ``enabled`` field, and the port's
    ``list_tags()`` takes no filter. So a signature with the filter would promise a choice that
    does not exist.

    A caller reaches it as ``service.tags`` and never constructs it directly. Its memoized reads
    keep their entries in the service's cache. The service gives that cache to this collection
    when it builds it.
    """

    _not_found: ClassVar[type[TaxomeshNotFoundError]] = TaxomeshTagNotFoundError
    _namespace: ClassVar[str] = "tags"
    _kind: ClassVar[str] = "tag"

    def __getitem__(self, key: TagRef, /) -> Tag:
        """Return the tag this names, or raise.

        Args:
            key: The tag, or its identifier. The method reads only the identifier.

        Returns:
            The stored ``Tag``.

        Raises:
            TaxomeshTagNotFoundError: If no tag with this identifier is stored.
            TypeError: If ``key`` is neither a ``Tag`` nor a ``UUID``.

        Note:
            This method calls the port's ``find_tag`` directly, with no cache, and turns its
            ``None`` into the error.
        """
        return self._require_stored(tag_id_of(key))

    def _all(self) -> Sequence[Tag]:
        """Return every stored tag: the rows that ``len`` counts."""
        return tuple(self._repo.list_tags())

    def _count_all(self, counts: TaxomeshCountRepositoryBase, /) -> int:
        return counts.count_tags()

    def _find(self, tag_id: UUID, /) -> Tag | None:
        return self._repo.find_tag(tag_id)

    def get_many(self, tags: TagRef | Collection[TagRef], /, *, strict: bool = False) -> Mapping[UUID, Tag]:
        """Return the tags these name, keyed by identifier.

        Args:
            tags: The tag or identifier to look up, or a collection of them. The method leaves an
                absent key out of the result. It does not raise for that key, unless ``strict`` is
                true, and the key does not appear with a ``None`` value.
            strict: When it is true, the method raises for the first key, in the order given, that
                names no stored tag. Read as ``if strict:``. ``False`` (the default) raises nothing.

        Returns:
            A mapping of tag identifier to ``Tag``, with only the tags that the method found. Any
            number of identifiers costs one storage read, and an empty request none. The service's
            cache keeps the answer. Calls that name the same tags share one entry, in any order
            and with any repeats.

        Raises:
            TaxomeshTagNotFoundError: When ``strict`` is true and a key names no stored tag.
            TypeError: If ``tags`` is neither one key nor a collection, or a key is neither a
                ``Tag`` nor a ``UUID``.
        """
        keys = (tags,) if isinstance(tags, (Tag, UUID)) else tags
        _require_collection("tags", keys)
        tag_ids = tuple(tag_id_of(tag) for tag in keys)
        if not tag_ids:
            return {}
        found = dict(self._fetch(frozenset(tag_ids)))
        if strict:
            self._require_answered(tag_ids, found, None)
        return found

    @memoize
    def _fetch(self, tag_ids: frozenset[UUID], /) -> dict[UUID, Tag]:
        """The cached read behind :meth:`get_many`, keyed by the set of identifiers."""
        return dict(self._repo.map_tags_by_id(tag_ids))

    def delete(self, key: TagRef, /) -> None:
        """Delete a tag, and remove it from every item that has it.

        Args:
            key: The tag to delete, or its identifier.

        Raises:
            TaxomeshTagNotFoundError: If no tag with this identifier is stored.
            TypeError: If ``key`` is neither a ``Tag`` nor a ``UUID``.
        """
        tag_id = tag_id_of(key)
        with self._atomic():
            if not self._repo.delete_tag(tag_id):
                raise self._missing(tag_id)

    def list(self, *, item: ItemRef | None = None) -> Sequence[Tag]:
        """Return tags: every one, or those that an item has.

        Args:
            item: When it is given, only the tags that this item has, ordered by name, then by
                identifier: a tag link has no sort index.

        Returns:
            The matching tags, empty when there are none. Without ``item``, every stored tag, in the
            same order: by name, then by identifier.

        Raises:
            TaxomeshItemNotFoundError: If ``item`` is given and names an item that is not stored.
            TaxomeshTagNotFoundError: If a tag link names a tag that is not stored, as when another
                writer deletes it during the call.
            TypeError: If ``item`` is neither an ``Item`` nor a ``UUID``.

        Example::

            svc.tags.list(item=song)
            # the song's tags, by name
        """
        return self._listing(None if item is None else item_id_of(item))

    @memoize
    def _listing(self, item_id: UUID | None, /) -> Sequence[Tag]:
        """The cached read behind :meth:`list`, keyed by the item's identifier."""
        if item_id is None:
            return _by_name(self._all())
        self._service.items[item_id]
        links = self._repo.list_item_tag_links(item_ids=[item_id])
        if not links:
            return ()
        found = self._repo.map_tags_by_id({link.tag_id for link in links})
        missing = next((link.tag_id for link in links if link.tag_id not in found), None)
        if missing is not None:
            raise self._missing(missing)
        return _by_name(found.values())

    # Any: metadata is the caller's own JSON — arbitrary keys, heterogeneous values.
    def create(self, name: str, *, metadata: dict[str, Any] | None = None) -> Tag:
        """Create a tag.

        Args:
            name: The name of the tag.
            metadata: Optional data of your own, stored with the tag.

        Returns:
            The new ``Tag``.

        Raises:
            TaxomeshValidationError: If the model refuses a value, such as a name over its maximum
                length, or ``metadata`` is not plain JSON. Plain JSON is a mapping whose keys are
                text. Its values are text, finite numbers, booleans, ``None``, lists or tuples, and
                such dicts. taxomesh takes a tuple as a list, and a ``StrEnum`` or ``IntEnum``
                member as its value. For another ``Enum``, pass ``.value``.
            TypeError: If an argument is of a type the model does not take.
        """
        _require_plain_json(metadata)
        with _as_validation_error():
            tag = Tag(
                tag_id=uuid4(),
                name=name,
                metadata=metadata if metadata is not None else {},
            )
        with self._atomic():
            self._repo.save_tag(tag)
        return tag

    # Any: metadata is the caller's own JSON — arbitrary keys, heterogeneous values.
    def update(
        self, tag: TagRef, *, name: str | UnsetType = UNSET, metadata: dict[str, Any] | UnsetType = UNSET
    ) -> Tag:
        """Update a tag, and keep every field that the call does not give.

        Both fields default to ``UNSET``, which keeps the field as it is, and any other value
        replaces it. Neither is nullable, so the method refuses ``None``. The repository replaces
        the row with a new one, which this method returns. A row that a caller already holds keeps
        the values it was read with. The read and the save run in one ``atomic()`` block, so no
        write of another block comes between them.

        Args:
            tag: The tag to update, or its identifier. The method reads only the identifier.
            name: The new name.
            metadata: The new metadata. It replaces the stored dict. The method does not merge
                the two.

        Returns:
            The updated ``Tag``, a new row.

        Raises:
            TaxomeshTagNotFoundError: If no tag with this identifier is stored.
            TaxomeshValidationError: If the model refuses a new value, such as a name over its
                maximum length, or ``metadata`` is not plain JSON.
            TypeError: If ``tag`` is neither a ``Tag`` nor a ``UUID``, or a field is ``None``. Also
                if a new value is of a type the model does not take.
        """
        changes = _given({"name": name, "metadata": metadata})
        _require_plain_json(metadata)
        tag_id = tag_id_of(tag)
        with self._atomic():
            changed = _changed(self[tag_id], changes)
            self._repo.save_tag(changed)
        return changed
