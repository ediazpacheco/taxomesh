"""The application service of taxomesh.

``TaxomeshService`` is the one class that a caller builds. The operations on categories, items and
tags are on the three collections that it builds: ``svc.categories``, ``svc.items`` and
``svc.tags``. The graph snapshot and the diagnostic information stay on the service, because they
do not belong to one kind of entity. The service owns the repository and the state that the
collections share, and it holds no storage logic.
"""

from collections.abc import Iterator, Mapping, Sequence
from contextlib import AbstractContextManager, contextmanager
from dataclasses import dataclass
from pathlib import Path
from typing import Final
from uuid import UUID, uuid4

from taxomesh.application.collections.base import _require_enabled
from taxomesh.application.collections.categories import CategoryCollection
from taxomesh.application.collections.items import ItemCollection
from taxomesh.application.collections.tags import TagCollection
from taxomesh.application.optional_members import OptionalMembers
from taxomesh.application.required_members import MEMBERS, missing_members
from taxomesh.application.search import SearchCorpus
from taxomesh.domain.constants import ROOT_CATEGORY_NAME
from taxomesh.domain.dag import collect_subtree
from taxomesh.domain.graph import TaxomeshGraph
from taxomesh.domain.info import TaxomeshInfo
from taxomesh.domain.models import Category, CategoryParentLink, Item, ItemCategoryLink
from taxomesh.domain.refs import CategoryRef, category_id_of
from taxomesh.exceptions import TaxomeshValidationError
from taxomesh.ports.repository import TaxomeshRepositoryBase
from taxomesh.utils.memoize import ReadCache, memoize

__all__ = ["DEFAULT_CACHE_TTL", "TaxomeshService"]

DEFAULT_CACHE_TTL: Final[float] = 5.0
"""Seconds a service serves a cached read from memory, unless the caller builds it with another ``cache_ttl``."""


@dataclass(frozen=True, slots=True)
class _GraphRows:
    """The flat rows and links that one graph is assembled from.

    The service caches these, and not the assembled graph, as :meth:`TaxomeshService.load_graph` says.

    The class declares every field as ``Sequence``, not ``list``, and the code depends on that.
    Every assembly within one cache lifetime reads the same instance. So an assembler that sorted
    or filtered a field in place would change what the next caller reads. With the annotation, mypy
    refuses such a change. A comment could only ask for care.

    Attributes:
        categories: Every category row that the ``enabled`` filter selects. It includes the implicit
            root when the filter selects it, and the assembler leaves the implicit root out.
        category_links: Every parent link, unfiltered.
        item_links: The category links, or empty when the service builds the graph without items.
        items: The item rows that the ``enabled`` filter selects, or empty when the service builds
            the graph without items.
    """

    categories: Sequence[Category]
    category_links: Sequence[CategoryParentLink]
    item_links: Sequence[ItemCategoryLink]
    items: Sequence[Item]


class TaxomeshService:
    """The one entry point for the categories, items and tags of taxomesh.

    The operations on one kind of entity are on the three collections that the service builds:
    ``svc.categories``, ``svc.items`` and ``svc.tags``. The service keeps what does not belong to
    one kind of entity. That is the graph snapshot (:meth:`load_graph`), the diagnostic information
    (:attr:`info`) and the repository (:attr:`repository`).

    The service caches its reads for ``cache_ttl`` seconds, in a cache of its own. A write through
    the service clears that cache, and no other service's.
    """

    def __init__(
        self,
        repository: TaxomeshRepositoryBase | None = None,
        *,
        config_path: Path | str | None = None,
        cache_ttl: float = DEFAULT_CACHE_TTL,
    ) -> None:
        """Build the service over one repository, and store the implicit root if it is absent.

        Building a service makes one storage read, to find the implicit root: the category with the
        reserved name that holds no parent link. On a repository that does not find a category by
        name, that read takes every category. When no root is stored, the service reads again inside
        one ``atomic()`` block and stores one root there.
        So two services built at the same moment over one repository, or over one Django database,
        store one root. Build one service and share it, rather than one for each request.

        Args:
            repository: The repository to use. When the caller gives one, the service reads no
                config file and ignores ``config_path``.
            config_path: The ``taxomesh.toml`` to read when the caller gives no repository. The
                file that it names must exist. When it is ``None``, the service reads
                ``taxomesh.toml`` in the working directory, which need not exist. When that file
                does not exist, or a file has no ``[repository]`` section, the repository is a
                ``YamlRepository`` at its default path. The ``YamlRepository`` creates its file and
                the directory of that file when they are absent.
            cache_ttl: How many seconds the service serves a read from memory. That covers a lookup,
                a batch lookup, a listing, the rows that the service builds a graph from, and each
                search corpus. ``0`` caches nothing, so every read reaches storage.

        Raises:
            TypeError: If the caller gives a ``repository`` that lacks a member of
                ``TaxomeshRepositoryBase``, or if ``cache_ttl`` is not a number. The service looks
                for each member of the port by its name, so a member that ``__getattr__`` gives
                counts. The message names the members that the object lacks. For an object that
                has none of them, such as a path, it names only the type of the object.
            TaxomeshValidationError: If ``cache_ttl`` is negative or NaN. The service checks it
                before it reads the config file or storage.
            TaxomeshConfigError: If the caller gives no repository and a ``config_path`` that names
                no file. Also if the config file exists but cannot be read or parsed, or names a
                repository type that taxomesh does not support.
            TaxomeshRepositoryError: If the service builds the repository and the build fails, or
                if the write that stores the implicit root fails.
        """
        if repository is not None and (missing := missing_members(repository)):
            name = type(repository).__name__
            if missing == MEMBERS:
                raise TypeError(f"repository must implement TaxomeshRepositoryBase, not {name}")
            raise TypeError(f"repository must implement TaxomeshRepositoryBase: {name} lacks {', '.join(missing)}")
        if not isinstance(cache_ttl, (int, float)):
            raise TypeError(f"cache_ttl must be a number of seconds, not {type(cache_ttl).__name__}")
        # Written as a negation so that NaN, which compares false with everything, is refused too.
        if not cache_ttl >= 0:
            raise TaxomeshValidationError(f"cache_ttl must be ≥ 0, got {cache_ttl!r}")
        self._config_name: str | None = None
        if repository is None:
            # Resolving a repository reaches the adapters, so the module that does it is imported
            # only on the path that needs it.
            from taxomesh._config import resolve_repository  # noqa: PLC0415

            repository, self._config_name = resolve_repository(config_path)
        self._repo = repository
        # Found once, here: the optional members of the port that this repository has.
        self._optional = OptionalMembers(repository)
        self._root_id: UUID = self._ensure_root()
        # A read inside a transaction may see a write that a rollback takes back, so the cache
        # neither stores nor serves one: it asks the repository at each read.
        self._cache = ReadCache(cache_ttl, suspended=lambda: self._repo.in_transaction)
        self._item_corpus: SearchCorpus[Item] = SearchCorpus(self._cache)
        self._category_corpus: SearchCorpus[Category] = SearchCorpus(self._cache)
        # Built once, here, and not on each access. Building them does no I/O. The service owns the
        # identifier of the implicit root, the cache and the corpora, and gives them to the
        # collections, so a collection never reads a private attribute of the service, and a write
        # through any collection clears the one cache that they share.
        self.categories = CategoryCollection(
            self, cache=self._cache, optional=self._optional, root_id=self._root_id, corpus=self._category_corpus
        )
        self.items = ItemCollection(self, cache=self._cache, optional=self._optional, corpus=self._item_corpus)
        self.tags = TagCollection(self, cache=self._cache, optional=self._optional)

    def __repr__(self) -> str:
        """Return the constructor call over this service's repository, as text.

        The method reads no storage. The text shows ``cache_ttl`` only when it is not the default.
        """
        lifetime = "" if self._cache.ttl == DEFAULT_CACHE_TTL else f", cache_ttl={self._cache.ttl!r}"
        return f"{type(self).__name__}({self._repo!r}{lifetime})"

    @property
    def repository(self) -> TaxomeshRepositoryBase:
        """Return the repository that this service reads and writes."""
        return self._repo

    def atomic(self) -> AbstractContextManager[None]:
        """Store the writes of a ``with svc.atomic():`` block together, or none of them.

        When the block raises, storage holds what it held before the block. A block inside
        another one takes back only its own writes, and the outer block goes on. The block keeps
        out every other block of the repository, so no other write comes between a read in the
        block and the write that builds on it. A read through the service inside the block comes
        from storage, never from the cache, so it sees the writes of the block.

        When the block ends or raises, the service forgets its cached reads and both search
        corpora. So it drops a row that another thread read and cached while the block was open. A
        read that is still running at that moment can cache the row as it was, and the service can
        serve it for up to ``cache_ttl``. Inside a Django transaction that the caller opened around
        the block, the same holds for every read before that transaction commits.

        Do not ``yield`` or ``await`` inside the block. It belongs to the thread, so every write that
        the thread makes before the block ends is part of it, and goes if the block raises.

        Example::

            with svc.atomic():
                item = svc.items[item]
                svc.items.update(item, metadata={**item.metadata, "color": "red"})

        Returns:
            A context manager for ``with svc.atomic():``, which yields ``None``.

        Raises:
            TaxomeshRepositoryError: If storage fails when the block starts or when it stores its
                writes.
        """
        return self._block()

    @contextmanager
    def _block(self) -> Iterator[None]:
        try:
            with self._repo.atomic():
                yield
        finally:
            self._cache.clear()
            self._item_corpus.invalidate()
            self._category_corpus.invalidate()

    @property
    def info(self) -> TaxomeshInfo:
        """Return diagnostic information about this service, its repository and the installed version.

        Returns:
            A :class:`~taxomesh.domain.info.TaxomeshInfo` snapshot. It holds the installed version,
            the config name, the size of each search corpus, and the repository's own
            :class:`~taxomesh.domain.info.RepositoryInfo`. The ``RepositoryInfo`` names the
            repository class and its path. A corpus size is ``None`` when the service holds no
            corpus of that kind.
        """
        import importlib.metadata  # noqa: PLC0415

        try:
            version: str = importlib.metadata.version("taxomesh")
        except importlib.metadata.PackageNotFoundError:
            version = "unknown"
        return TaxomeshInfo(
            version=version,
            config_name=self._config_name,
            item_search_corpus_size=self._item_corpus.size,
            category_search_corpus_size=self._category_corpus.size,
            repository=self._repo.describe(),
        )

    def _ensure_root(self) -> UUID:
        """Make sure that the implicit root is stored, and return its identifier.

        The method finds the implicit root by its reserved name. ``__init__`` calls the method once.
        On a store that holds the root, this is the one storage read that building a service makes.
        A repository that has the optional member ``list_categories_by_name``, such as
        ``DjangoRepository``, reads the categories of that name. The port has no lookup by name, so
        on any other repository the method reads every category. A store that holds a second row of
        that name costs one more read: see :meth:`_find_root`.

        When the root is absent, the method reads again inside one ``atomic()`` block, and stores
        the root only if it is still absent. A service that another thread or worker builds at the
        same moment waits for the block, and then finds the root that this one stored. On Django,
        migration ``0012`` stores the root, so the block opens only on a store that the migration
        has not reached.
        """
        root_id = self._find_root()
        if root_id is not None:
            return root_id
        with self._repo.atomic():
            root_id = self._find_root()
            if root_id is not None:
                return root_id
            root = Category(category_id=uuid4(), name=ROOT_CATEGORY_NAME)
            self._repo.save_category(root)
            return root.category_id

    def _find_root(self) -> UUID | None:
        """Return the identifier of the stored implicit root, or ``None`` when none is stored.

        The root is the category with the reserved name that holds no parent link: every other
        category holds one. A store can hold a second row of that name. On Django under a collation
        that ignores case, the write lock of 1.0.0 to 1.0.3 renamed a category named ``__ROOT__`` to
        ``__root__``. With more than one such row, the method reads their parent links and keeps
        the first that holds none. When each of them holds one, it keeps the first, so it never
        stores a second root beside a stored one.
        """
        found = (
            self._optional.repository.list_categories_by_name(ROOT_CATEGORY_NAME)
            if self._optional.list_categories_by_name
            else self._repo.list_categories(enabled=None)
        )
        named = [cat.category_id for cat in found if cat.name == ROOT_CATEGORY_NAME]
        if len(named) <= 1:
            return named[0] if named else None
        linked = {link.category_id for link in self._repo.list_category_parent_links(category_ids=named)}
        return next((category_id for category_id in named if category_id not in linked), named[0])

    @memoize
    def _load_graph_rows(self, *, enabled: bool | None, include_items: bool) -> _GraphRows:
        """Read the flat rows a graph is assembled from, and cache them.

        This method is the cached half of the graph read. Its key is ``(enabled, include_items)``,
        so it holds at most six entries, however many graphs the service assembles from them.

        Neither parameter has a default. ``memoize`` builds the key from the arguments as the call
        passes them, and adds no defaults. So a call that omitted one would store the same read
        under a second key. It would not find the entry that a call of the other form stored.

        Args:
            enabled: ``True`` enabled only, ``False`` disabled only, ``None`` all.
            include_items: Whether to read the category links and the items. When it is ``False``,
                the method makes neither read. The purpose is to save the two reads, not to return
                empty fields.

        Returns:
            The rows, with the item fields empty when ``include_items`` is ``False``.

        Raises:
            TaxomeshRepositoryError: If the repository cannot read its storage.
        """
        categories = self._repo.list_categories(enabled=enabled)
        category_links = self._repo.list_category_parent_links()
        if not include_items:
            return _GraphRows(
                categories=categories,
                category_links=category_links,
                item_links=(),
                items=(),
            )
        # The order of these reads matters outside this method: the read-count tests compare the
        # ordered list of calls, not only its length.
        item_links = self._repo.list_item_category_links()
        items = self._repo.list_items(enabled=enabled)
        return _GraphRows(
            categories=categories,
            category_links=category_links,
            item_links=item_links,
            items=items,
        )

    def load_graph(
        self,
        *,
        root: CategoryRef | None = None,
        enabled: bool | None = True,
        include_items: bool = True,
    ) -> TaxomeshGraph:
        """Build and return a snapshot of the whole category graph, or of one category and its descendants.

        The service reads, from the repository, the categories and items that the ``enabled``
        filter selects, every parent link and every category link. With ``include_items=False``,
        it reads no item and no category link. With ``root``, it first reads the row of that category,
        whatever its state. The snapshot holds each of its categories as one node, however many
        paths reach it. The implicit root is never one of them.

        The service does **not** cache the assembly. It caches the flat rows behind the assembly
        (:meth:`_load_graph_rows`). So a repeated call reads no storage, but builds the nodes
        again. It uses a bounded amount of CPU on each call, and not an unbounded amount of memory.

        For the same reason, a graph limited by ``root`` costs no more memory. The service assembles
        every such graph from the same cached rows. So the cache holds one copy of the taxonomy, and
        not one snapshot for each category that a caller asks for.

        Args:
            root: When the caller gives it, the snapshot holds only that category and its
                descendants, and that category is the only node in ``roots``. The category or its
                identifier: the result is the same for both. When it is ``None`` (the default), the
                snapshot holds the whole category graph.
            enabled: ``True`` (the default) includes only enabled categories and items, ``False``
                only disabled ones, and ``None`` all of them.
            include_items: ``True`` (the default) gives each node its items. ``False`` reads no item
                row, which suits a caller that draws a navigation menu. Every node's ``items`` is
                then empty, as it is for a category that has no items.

        Returns:
            A ``TaxomeshGraph`` snapshot. Without ``root``, its ``roots`` is empty when the snapshot
            holds no root category. The nodes in ``roots`` are ordered by the ``sort_index`` of
            their link to the implicit root, then by identifier. In a graph limited by ``root``, the
            only node in ``roots`` is ``root``.

        Raises:
            TaxomeshCategoryNotFoundError: If ``root`` names a category that is not stored, or names
                the implicit root. Also if ``root`` names a category that the ``enabled`` filter of
                this snapshot leaves out.
            TaxomeshRepositoryError: If the repository cannot read its storage.
            TypeError: If ``root`` is neither a ``Category`` nor a ``UUID``, or ``enabled`` neither
                a ``bool`` nor ``None``.

        Example::

            g = svc.load_graph(root=music, include_items=False)
            len(g)                      # the subtree, not the taxonomy
            [n.category.name for n in g.roots]   # ['Music']
        """
        _require_enabled(enabled)
        root_id = None if root is None else category_id_of(root)
        if root_id is not None:
            # Checked through subscript, which raises for an identifier that names no stored
            # category and for the implicit root. Checked here, before the loader runs, so that
            # this read is first in the ordered list of calls that the read-count tests compare.
            self.categories[root_id]
        rows = self._load_graph_rows(enabled=enabled, include_items=include_items)
        categories = {c.category_id: c for c in rows.categories if c.category_id != self._root_id}

        # A link is kept only when the snapshot holds both of its categories, so every identifier
        # in these maps names a node: when the enabled filter leaves out a category, it leaves out
        # its links too. The links to the implicit root give the root categories, which is what
        # ``categories.list_roots()`` lists.
        top_level: dict[UUID, int] = {}
        child_links: dict[UUID, list[CategoryParentLink]] = {}
        parents: dict[UUID, list[UUID]] = {}
        for link in rows.category_links:
            if link.category_id not in categories:
                continue
            if link.parent_category_id == self._root_id:
                top_level[link.category_id] = link.sort_index
            elif link.parent_category_id in categories:
                child_links.setdefault(link.parent_category_id, []).append(link)
                parents.setdefault(link.category_id, []).append(link.parent_category_id)
        children = {
            parent_id: [lnk.category_id for lnk in sorted(group, key=lambda lnk: lnk.sort_index)]
            for parent_id, group in child_links.items()
        }

        items_by_id = {item.item_id: item for item in rows.items}
        item_category_links: dict[UUID, list[ItemCategoryLink]] = {}
        for item_category_link in rows.item_links:
            if item_category_link.item_id in items_by_id:
                item_category_links.setdefault(item_category_link.category_id, []).append(item_category_link)
        items = {
            category_id: [items_by_id[p.item_id] for p in sorted(group, key=lambda p: p.sort_index)]
            for category_id, group in item_category_links.items()
        }

        if root_id is not None:
            return self._subtree_graph(root_id, categories, children, parents, items)

        return TaxomeshGraph(
            categories=categories,
            children=children,
            parents=parents,
            items=items,
            # The identifier breaks a tie: ``create`` puts each new category after the last, but a
            # position given by hand, or root categories that a migration or a file repository normalized
            # at 0, can tie. With the identifier, the order does not depend on the order in which the
            # repository lists the links: it is the port's ``(parent, sort_index, category_id)``
            # order, which ``categories.list_roots()`` also gives.
            roots=sorted(top_level, key=lambda cid: (top_level[cid], str(cid))),
        )

    def _subtree_graph(
        self,
        root_id: UUID,
        categories: Mapping[UUID, Category],
        children: Mapping[UUID, Sequence[UUID]],
        parents: Mapping[UUID, Sequence[UUID]],
        items: Mapping[UUID, Sequence[Item]],
    ) -> TaxomeshGraph:
        """Assemble a snapshot of one category and its descendants.

        To change ``roots`` alone is not enough. ``len()`` counts the flat maps, and ``walk()``
        goes through all of them. So a graph that kept them whole would report the size of the
        whole category graph, and would walk out of the subtree. Every assertion about ``roots``
        would still pass.

        Args:
            root_id: The category that the snapshot starts at. The caller checked that it is
                stored. The check below decides whether this snapshot holds it.
            categories: Every category that the snapshot would hold without ``root``, keyed by
                identifier.
            children: The child identifiers of each category, in display order.
            parents: The parent identifiers of each category.
            items: The items of each category, in category link order.

        Returns:
            A snapshot that holds ``root_id`` and its descendants, with ``root_id`` as the only
            node in ``roots``.

        Raises:
            TaxomeshCategoryNotFoundError: If the ``enabled`` filter left out ``root_id``.
        """
        # The subscript in ``graph`` applies no ``enabled`` filter, so the category that it found
        # can be absent from these rows. Without this check, the caller would get a bare
        # ``KeyError``, which a caller that catches ``TaxomeshError`` does not catch.
        if root_id not in categories:
            raise self.categories._missing(root_id)

        subtree = collect_subtree(root_id, children)
        kept = set(subtree)
        return TaxomeshGraph(
            categories={cid: categories[cid] for cid in subtree},
            children={cid: children.get(cid, ()) for cid in subtree},
            # Every child of a category in the subtree is in the subtree, but a parent can be outside
            # it. Such a parent is not a node here, and ``node.parents`` would raise a bare
            # ``KeyError`` for it, so only the parents are filtered.
            parents={cid: [pid for pid in parents.get(cid, ()) if pid in kept] for cid in subtree},
            items={cid: items[cid] for cid in subtree if cid in items},
            roots=[root_id],
        )
