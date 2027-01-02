"""The ``service.categories`` collection."""

from __future__ import annotations

import builtins
from collections.abc import Collection, Iterable, Mapping, Sequence
from datetime import UTC, datetime
from typing import TYPE_CHECKING, Any, ClassVar, Final
from uuid import UUID, uuid4

from taxomesh.application.collections.base import (
    _as_validation_error,
    _changed,
    _given,
    _in_order,
    _normalise_external_ids,
    _ordered_external_ids,
    _page,
    _position_among,
    _require_collection,
    _require_enabled,
    _require_limit,
    _require_no_repeat,
    _require_page,
    _require_plain_json,
    _require_sequence,
    _require_text,
    _require_version,
    _selects,
    _unique_slugs,
    _UniqueKeysCollection,
)
from taxomesh.application.optional_members import OptionalMembers
from taxomesh.application.search import (
    DEFAULT_SEARCH_LIMIT,
    SearchCorpus,
    candidate_of,
    normalize,
    score_corpus,
)
from taxomesh.domain.constants import DEFAULT_CATEGORY_EXTERNAL_ID, ROOT_CATEGORY_NAME
from taxomesh.domain.dag import check_no_cycle, check_not_own_parent
from taxomesh.domain.models import Category, CategoryParentLink
from taxomesh.domain.refs import CategoryRef, ItemRef, category_id_of, item_id_of
from taxomesh.domain.types import UNSET, ExternalId, UnsetType, normalise_external_id
from taxomesh.exceptions import (
    TaxomeshCategoryNotFoundError,
    TaxomeshNotFoundError,
    TaxomeshReservedNameError,
    TaxomeshValidationError,
)
from taxomesh.utils.memoize import Miss, ReadCache, memoize

if TYPE_CHECKING:  # pragma: no cover - import cycle broken for type checking only
    from taxomesh.application.service import TaxomeshService

# The most levels of ancestors that the cycle check reads one at a time. Each level costs one storage
# read. Past this many, one read of every parent link takes the rest, so the number of reads has a bound.
_MAX_ANCESTOR_LEVELS: Final[int] = 10


class CategoryCollection(_UniqueKeysCollection[Category, CategoryRef]):
    """The category collection of a service.

    The category reads and writes are here: subscript, the lookups, the count,
    listing, search, creation, update, deletion and parent links.

    A caller reaches it as ``service.categories`` and never constructs it, because every memoized
    read below keeps its entries in the service's cache. The service gives that cache to this
    collection when it builds it.
    """

    _not_found: ClassVar[type[TaxomeshNotFoundError]] = TaxomeshCategoryNotFoundError
    _namespace: ClassVar[str] = "categories"
    _kind: ClassVar[str] = "category"

    def __init__(
        self,
        service: TaxomeshService,
        *,
        cache: ReadCache,
        optional: OptionalMembers,
        root_id: UUID,
        corpus: SearchCorpus[Category],
    ) -> None:
        """Bind the collection to its service and to the state that service owns.

        Args:
            service: The owning service.
            cache: The service's cache, which holds the memoized reads below.
            root_id: The identifier of the implicit root, which the service finds once.
            corpus: The category search corpus. The service holds it. This collection fills it on
                search, and drops it whenever it creates, updates or deletes a category.
        """
        super().__init__(service, cache=cache, optional=optional)
        self._root_id = root_id
        self._corpus = corpus

    def _is_root(self, category_id: UUID, /) -> bool:
        """Return whether this is the identifier of the implicit root.

        Every member treats that identifier as that of a category that is not stored.
        """
        return category_id == self._root_id

    def _holder_of_slug(self, slug: str) -> UUID | None:
        found = self._repo.get_category_by_slug(slug)
        return None if found is None else found.category_id

    def _holder_of_external_id(self, external_id: str) -> UUID | None:
        found = self._repo.get_category_by_external_id(external_id)
        return None if found is None else found.category_id

    def _find(self, category_id: UUID, /) -> Category | None:
        """Return the stored category, or ``None``, which it also returns for the implicit root."""
        return None if self._is_root(category_id) else self._repo.get_category_by_id(category_id)

    @staticmethod
    def _require_unreserved(name: str, /) -> None:
        """Refuse the reserved name of the implicit root, on create and on rename.

        The service finds the implicit root by this name (``_ensure_root``). If a caller's category
        had the name, the next service built over the same store could take that category as the
        implicit root. Then no member would return the category, and members would return the real
        implicit root as a row. The check reads the name of the built row, as the model decoded
        it, so it refuses ``b"__root__"`` too.

        Args:
            name: The name of a built category row.

        Raises:
            TaxomeshReservedNameError: If the name is the reserved name of the implicit root.
        """
        if name == ROOT_CATEGORY_NAME:
            raise TaxomeshReservedNameError(f"Category name '{ROOT_CATEGORY_NAME}' is reserved for the implicit root")

    def __getitem__(self, key: CategoryRef, /) -> Category:
        """Return the category this names, or raise.

        Args:
            key: The category, or its identifier. The method reads only the identifier.

        Returns:
            The stored ``Category``.

        Raises:
            TaxomeshCategoryNotFoundError: If no category with this identifier is stored, or if
                the identifier is that of the implicit root. Every member treats its identifier
                as that of a category that is not stored.
            TypeError: If ``key`` is neither a ``Category`` nor a ``UUID``.
        """
        category_id = category_id_of(key)
        if self._is_root(category_id):
            raise self._missing(category_id)
        return self._lookup(category_id)

    @memoize
    def _lookup(self, category_id: UUID, /) -> Category:
        """Read one category through the cache: the entry that every listing primes.

        The one cached read of a single row behind subscript, ``get`` and ``in``. It is
        positional-only because ``memoize`` builds the key from the arguments as the call passes
        them. So a keyword call would build a different key and would miss every primed entry.

        A listing primes this entry with each row that it reads, before it applies its ``enabled``
        filter. So the cached row is the stored row, and subscript, ``get`` and ``in`` still find a
        category that the filter left out.

        Raises:
            TaxomeshCategoryNotFoundError: If no category with this identifier is stored.
        """
        return self._require_stored(category_id)

    def _all(self) -> Sequence[Category]:
        """Return every stored category except the implicit root: the rows that ``len`` counts.

        It applies no ``enabled`` filter, so the count agrees with ``in``. The implicit root is the
        one row that it does not count, because it is the one stored row for which ``in`` answers
        ``False``.
        """
        return tuple(row for row in self._repo.list_categories(enabled=None) if not self._is_root(row.category_id))

    def _count_all(self) -> int | None:
        if not self._optional.count_categories:
            return None
        return self._optional.repository.count_categories(enabled=None)

    def get_many(
        self,
        categories: CategoryRef | Collection[CategoryRef],
        /,
        *,
        enabled: bool | None = None,
        strict: bool = False,
    ) -> Mapping[UUID, Category]:
        """Return the categories these name, keyed by identifier.

        Args:
            categories: The category or identifier to look up, or a collection of them. The method
                leaves an absent key out of the result: the key does not raise, unless ``strict``
                is true, and it does not appear with a ``None`` value. The identifier of the implicit
                root is an absent key here, and subscript raises not-found for it.
            enabled: ``True`` enabled only, ``False`` disabled only, ``None`` (the default) all.
                The default agrees with subscript and :meth:`get`, which do not filter.
            strict: When it is true, the method raises for the first key, in the order given, that
                the result leaves out: no category is stored with it, it names the implicit root, or
                ``enabled`` leaves the category out. Read as ``if strict:``. ``False`` (the default)
                raises nothing.

        Returns:
            A mapping of category identifier to ``Category``, with only the categories that the
            method found. The method answers an empty request without a storage read. The service's
            cache keeps the answer. Calls that name the same categories and the same ``enabled``
            share one entry, in any order and with any repeats.

        Raises:
            TaxomeshCategoryNotFoundError: When ``strict`` is true and the result leaves a key out.
            TypeError: If ``categories`` is neither one key nor a collection, or a key is neither
                a ``Category`` nor a ``UUID``. Also if ``enabled`` is neither a ``bool`` nor
                ``None``.
        """
        _require_enabled(enabled)
        keys = (categories,) if isinstance(categories, (Category, UUID)) else categories
        _require_collection("categories", keys)
        category_ids = tuple(category_id_of(category) for category in keys)
        if not category_ids:
            return {}
        found = {k: v for k, v in self._fetch(frozenset(category_ids), enabled).items() if not self._is_root(k)}
        if strict:
            self._require_answered(category_ids, found, enabled)
        return found

    @memoize
    def _fetch(self, category_ids: frozenset[UUID], enabled: bool | None, /) -> dict[UUID, Category]:
        """The cached read behind :meth:`get_many`, keyed by the set of identifiers."""
        return dict(self._repo.get_many_categories_by_id(category_ids, enabled=enabled))

    def _top_level_links(self, category_ids: Sequence[UUID], /) -> list[CategoryParentLink]:
        """Return the links that make these categories root categories, after the last one, in this order.

        A category holds such a link exactly when it holds no other parent link. So :meth:`create`
        stores one, and every write that takes a category's last parent stores it again. The method
        reads the last link to the implicit root, so the caller calls it inside its block.
        """
        start = _position_among(self._last_links_of(self._root_id))
        return [
            CategoryParentLink(category_id=category_id, parent_category_id=self._root_id, sort_index=start + n)
            for n, category_id in enumerate(category_ids)
        ]

    def _last_links_of(self, parent_id: UUID, /) -> Sequence[CategoryParentLink]:
        """Return the links of a parent that decide where a new child goes when it is given no position.

        They are the last one, or none. On a repository that does not find the last link in storage,
        they are all the links of the parent.
        """
        if not self._optional.get_last_category_parent_link:
            return self._repo.list_category_parent_links(parent_category_ids=[parent_id])
        last = self._optional.repository.get_last_category_parent_link(parent_id)
        return () if last is None else (last,)

    def _links_above(self, parent_id: UUID, /) -> Sequence[CategoryParentLink]:
        """Return the parent links from this category up to the root categories: those that a cycle check needs.

        The method reads one level of ancestors at a time, each category once, so a stored cycle ends
        it. With ancestors left after ``_MAX_ANCESTOR_LEVELS``, it reads every parent link instead.
        """
        links: list[CategoryParentLink] = []
        seen = {self._root_id, parent_id}
        level = [parent_id]
        for _ in range(_MAX_ANCESTOR_LEVELS):
            above = self._repo.list_category_parent_links(category_ids=level)
            links += above
            level = [pid for pid in dict.fromkeys(lnk.parent_category_id for lnk in above) if pid not in seen]
            if not level:
                return links
            seen.update(level)
        return self._repo.list_category_parent_links()

    def delete(self, key: CategoryRef, /) -> None:
        """Delete a category, with its links to its parents and its children and its category links.

        The method does not delete the items that were in it, or the categories under it. A
        child left with no other parent becomes a root category, after the last one, in the same
        ``atomic()`` block.

        Args:
            key: The category to delete, or its identifier.

        Raises:
            TaxomeshCategoryNotFoundError: If no category with this identifier is stored, or if the
                identifier is that of the implicit root. Every member treats its identifier as that
                of a category that is not stored.
            TypeError: If ``key`` is neither a ``Category`` nor a ``UUID``.
        """
        category_id = category_id_of(key)
        if self._is_root(category_id):
            raise self._missing(category_id)
        with self._atomic(then=self._corpus.invalidate):
            # Read before the delete, which deletes these links too.
            children = [
                lnk.category_id for lnk in self._repo.list_category_parent_links(parent_category_ids=[category_id])
            ]
            if not self._repo.delete_category(category_id):
                raise self._missing(category_id)
            if children:
                parented = {lnk.category_id for lnk in self._repo.list_category_parent_links(category_ids=children)}
                orphans = [child_id for child_id in children if child_id not in parented]
                if orphans:
                    self._save_parent_links(self._top_level_links(orphans))

    def get_by_slug(self, slug: str, /) -> Category | None:
        """Return the category with this slug, or ``None``.

        Args:
            slug: The slug: a text key for URLs, unique among categories.

        Returns:
            The matching ``Category``, or ``None`` when no category has this slug. An empty slug
            is no slug: the method answers ``None`` without a storage read, however many categories
            were created without one. The method never returns the implicit root.

        Raises:
            TypeError: If ``slug`` is not a ``str``.
        """
        _require_text("slug", slug)
        if not slug:
            return None
        return self._by_slug(slug)

    @memoize
    def _by_slug(self, slug: str, /) -> Category | None:
        """The cached read behind :meth:`get_by_slug`, for a slug that is not empty."""
        result = self._repo.get_category_by_slug(slug)
        if result is None or self._is_root(result.category_id):
            return None
        return result

    def get_many_by_slug(
        self, slugs: str | Collection[str], /, *, enabled: bool | None = None, strict: bool = False
    ) -> Mapping[str, Category]:
        """Return the categories for these slugs, keyed by slug, in one read.

        The method counts a duplicate once, and leaves out an empty slug, which is no slug. The implicit
        root is never in the result.

        Args:
            slugs: The slug to look up, or a collection of them. The method leaves a slug that no
                category has out of the result, unless ``strict`` is true.
            enabled: ``True`` enabled only, ``False`` disabled only, ``None`` (the default) all.
            strict: When it is true, the method raises for the first slug, in the order given, that
                the result leaves out: no category has it, or ``enabled`` leaves the category out.
                Read as ``if strict:``. ``False`` (the default) raises nothing.

        Returns:
            A mapping of slug to ``Category``, with only the categories that the method found.

        Raises:
            TaxomeshCategoryNotFoundError: When ``strict`` is true and the result leaves a slug out.
            TypeError: If a slug is not a ``str``, or ``slugs`` is neither one slug nor a collection.
                Also if ``enabled`` is neither a ``bool`` nor ``None``.
            TaxomeshRepositoryError: If the repository raises it.
        """
        _require_enabled(enabled)
        wanted = _unique_slugs(slugs)
        if not wanted:
            return {}
        found = {
            slug: row
            for slug, row in self._fetch_by_slugs(frozenset(wanted), enabled).items()
            if not self._is_root(row.category_id)
        }
        if strict:
            self._require_answered(wanted, found, enabled, key_name="slug")
        return found

    @memoize
    def _fetch_by_slugs(self, slugs: frozenset[str], enabled: bool | None, /) -> dict[str, Category]:
        """The cached read behind :meth:`get_many_by_slug`, keyed by the set of slugs."""
        return dict(self._repo.get_many_categories_by_slug(slugs, enabled=enabled))

    def get_by_external_id(self, external_id: ExternalId, /) -> Category | None:
        """Return the category with this external id, or ``None``.

        The method answers ``None`` for an external id of ``None`` without a storage read. It never
        returns the implicit root. It converts the external id to its stored form before the cached
        read, so ``42`` and ``"42"`` share one cache entry.

        Args:
            external_id: The external id: text, an integer or a UUID. Values with the same string
                form name the same row.

        Returns:
            The matching ``Category``, or ``None`` when no category has this external id.

        Raises:
            TypeError: If ``external_id`` is not text, an integer, a UUID or ``None``.
            TaxomeshRepositoryError: If the repository raises it.
        """
        normalised = normalise_external_id(external_id)
        if normalised is None:
            return None
        return self._by_external_id(normalised)

    @memoize
    def _by_external_id(self, external_id: str, /) -> Category | None:
        """The cached read behind :meth:`get_by_external_id`, keyed by the stored form."""
        found = self._repo.get_category_by_external_id(external_id)
        if found is None or self._is_root(found.category_id):
            return None
        return found

    def get_many_by_external_id(
        self,
        external_ids: ExternalId | Collection[ExternalId],
        /,
        *,
        enabled: bool | None = None,
        strict: bool = False,
    ) -> Mapping[str, Category]:
        """Return the categories for these external ids, keyed by external id.

        The method converts each value to its stored text by the rule that writes use, and by
        nothing else. So it keeps the surrounding whitespace and the empty string, as a write keeps
        them. It leaves out ``None`` and counts a duplicate once, so calls that differ only in
        these respects share one cache entry. The implicit root is never in the result.

        Args:
            external_ids: The external id to look up, or a collection of them. A collection can
                mix text, integers and UUIDs: values with the same string form name the same row,
                and a ``None`` adds nothing. The method leaves an absent external id out of the
                result, unless ``strict`` is true.
            enabled: ``True`` enabled only, ``False`` disabled only, ``None`` (the default) all.
            strict: When it is true, the method raises for the first external id, in the order
                given, that the result leaves out: no category holds it, the implicit root holds
                it, or ``enabled`` leaves the category out. A ``None`` adds no key, so it raises
                nothing. Read as ``if strict:``. ``False`` (the default) raises nothing.

        Returns:
            A mapping of external id, as stored, to ``Category``, with only the categories that
            the method found.

        Raises:
            TaxomeshCategoryNotFoundError: When ``strict`` is true and the result leaves an external
                id out.
            TypeError: If an external id is not text, an integer, a UUID or ``None``. Also if
                ``external_ids`` is bytes, a bytearray or a memoryview, or is neither one external
                id nor a collection. Also if ``enabled`` is neither a ``bool`` nor ``None``.
            TaxomeshRepositoryError: If the repository raises it.
        """
        _require_enabled(enabled)
        normalised = _normalise_external_ids(external_ids)
        if not normalised:
            return {}
        found = {
            k: v
            for k, v in self._fetch_by_external_ids(frozenset(normalised), enabled).items()
            if not self._is_root(v.category_id)
        }
        if strict:
            self._require_answered(normalised, found, enabled)
        return found

    @memoize
    def _fetch_by_external_ids(self, external_ids: frozenset[str], enabled: bool | None, /) -> dict[str, Category]:
        """The cached read behind :meth:`get_many_by_external_id`, keyed by the set of stored external ids."""
        return dict(self._repo.get_many_categories_by_external_id(external_ids, enabled=enabled))

    def list(
        self,
        *,
        parent: CategoryRef | None = None,
        item: ItemRef | None = None,
        external_ids: Sequence[ExternalId] | None = None,
        enabled: bool | None = True,
        strict: bool = False,
        limit: int | None = None,
        offset: int = 0,
    ) -> Sequence[Category]:
        """Return categories: every one, a parent's children, an item's categories, or those of your keys.

        With ``limit`` or ``offset``, the method returns one page: the rows that the same call
        without them returns, sliced as ``[offset:offset + limit]``. The filters, ``enabled`` and
        the order apply before the cut. A repository that has the optional member
        ``list_categories_page`` reads the page in storage, and the method primes the rows
        of the page. On any other backend, the method reads the full listing, primes it, and
        slices it.

        The method primes each row into the cache of single rows, whatever the filter. So a
        category returned here costs no read at its next check through that cache. Subscript,
        ``get`` and ``in`` check through it. So does a member that checks a filter or a location by
        subscript. This method's ``parent`` is such a filter, and a tree walk passes it at every
        level.

        :meth:`get_many`, and the members that read a stored row directly, read the row again. A
        filtered call takes the rows that the cache holds and reads the rest in one batch. An
        unfiltered call reads every row, and primes what it read.

        With ``external_ids``, the listing holds the categories whose external id is one of the keys
        and that ``enabled`` keeps, in the order of the keys. The service reads the identifiers of
        every key in one storage read, which it caches for the keys and ``enabled``. Then it reads,
        in one more at most, the rows of the page that the cache does not hold. So the cost grows with the
        number of keys, not with the size of the page.

        Args:
            parent: When given, this parent's children, ordered by sort index. The category or
                its identifier. ``None`` (the default) is no filter, not the root categories, which
                :meth:`list_roots` lists.
            item: When given, the categories this item is in, ordered by the sort index
                of each category link. The item or its identifier.
            external_ids: When given, the categories of these external ids, in this order: a
                sequence, such as a ``list``, a ``tuple`` or a ``range``. Each element is converted
                as a write converts it, so ``42`` and ``"42"`` are one key, which keeps the place of
                the first. A ``None`` element adds nothing, and a key that no category holds, or
                that the implicit root holds, is left out. ``None`` (the default) is no filter.
            enabled: ``True`` (the default) enabled only, ``False`` disabled only, ``None`` all.
            strict: When it is true and ``external_ids`` is given, the method raises for the first
                key, in the order given, that the listing leaves out: no category holds it, the
                implicit root holds it, or ``enabled`` leaves the category out. It checks every key,
                not only those of the page, before it reads a row. Then it raises for a key whose
                row the read of the page's rows leaves out: another writer deleted it, its state no
                longer passes ``enabled``, or the per-row cache holds an older row that ``enabled``
                leaves out. A call without ``external_ids`` is given no keys, so the flag changes
                nothing there. Read as ``if strict:``. ``False`` (the default) raises nothing.
            limit: The most rows that the page holds. ``None`` (the default) is no limit.
            offset: The position of the first row of the page in the listing. ``0`` (the
                default) is the first row. A page that starts at or after the end is empty.

        Returns:
            The matching categories, empty when there are none. With neither ``parent`` nor
            ``item``, every stored category that the ``enabled`` filter keeps, at every level. By
            default, the filter keeps the enabled ones. The order is by name, then by identifier.

        Raises:
            TaxomeshValidationError: If both ``parent`` and ``item`` are given. They need
                different reads, so the method cannot apply both. To apply only one, with no
                error, would ignore an argument that the caller gave. Also if ``limit`` is less
                than 1, or ``offset`` less than 0. Also if ``external_ids`` is given with
                ``parent`` or ``item``, naming the first of them.
            TaxomeshCategoryNotFoundError: If ``parent`` is given and names a category that is not
                stored, or the implicit root, even for a page past the end. Also if a parent link or
                a category link names a category that is not stored, as when another writer deletes it
                during the call. Also when ``strict`` is true and the listing leaves out a key of
                ``external_ids``.
            TaxomeshItemNotFoundError: If ``item`` is given and names an item that is not stored,
                even for a page past the end.
            TypeError: If ``parent`` is neither a ``Category`` nor a ``UUID``, ``item`` neither an
                ``Item`` nor a ``UUID``, ``enabled`` neither a ``bool`` nor ``None``, ``limit``
                neither an ``int`` nor ``None``, or ``offset`` not an ``int``. Also if
                ``external_ids`` is not a sequence, or is a ``str``, ``bytes``, a ``bytearray`` or a
                ``memoryview``, or holds a value that is not text, an integer, a UUID or ``None``.

        Example::

            svc.categories.list(external_ids=["c7", "c2", "c9"], limit=2)
            # the categories of c7 and c2, in that order

        Note:
            The method never returns the implicit root, with any filter. Every member treats its
            identifier as that of a category that is not stored (:meth:`_is_root`), so the root
            never takes a position in a page. :meth:`list_roots` lists the root categories.
        """
        _require_enabled(enabled)
        _require_page(limit, offset)
        keys, parent_id, item_id = self._checked_filters(parent, item, external_ids)
        if keys is not None:
            return self._listing_of_keys(keys, enabled, strict, offset, limit)
        if limit is None and offset == 0:
            return self._listing(parent_id, item_id, enabled)
        if self._optional.list_categories_page:
            return self._stored_page(parent_id, item_id, enabled, offset, limit)
        # The slice is not cached on its own, so it expires with the listing it is cut from.
        return _page(self._listing(parent_id, item_id, enabled), offset, limit)

    def count(
        self,
        *,
        parent: CategoryRef | None = None,
        item: ItemRef | None = None,
        external_ids: Sequence[ExternalId] | None = None,
        enabled: bool | None = True,
        strict: bool = False,
    ) -> int:
        """Return how many categories :meth:`list` returns for the same arguments: ``len(list(...))``.

        The method takes the arguments of :meth:`list` except ``limit`` and ``offset``, with the same
        defaults, and checks them as :meth:`list` does.

        With ``external_ids``, the method reads the identifiers of the keys in one storage read, and
        builds no row. :meth:`list` with the same keys and ``enabled`` shares that read. So within
        ``cache_ttl``, after another writer changes or deletes a row, the count can include a key
        that :meth:`list` leaves out.

        Without ``external_ids``, the method counts the listing when the cache holds it. Otherwise a
        repository that has the optional member ``count_categories``, as each of the three that
        taxomesh ships does, counts the rows, and the cache keeps the number. On any other
        repository, the method reads the listing.

        Args:
            parent: As in :meth:`list`.
            item: As in :meth:`list`.
            external_ids: As in :meth:`list`.
            enabled: ``True`` (the default) enabled only, ``False`` disabled only, ``None`` all.
            strict: As in :meth:`list`: with ``external_ids``, the method raises for the first key
                whose identifier the read of the identifiers leaves out. So :meth:`list` and this
                method raise for the same arguments, while no other writer changes the store within
                ``cache_ttl``.

        Returns:
            The number of categories of the listing, ``0`` when there are none.

        Raises:
            TaxomeshValidationError: If both ``parent`` and ``item`` are given, or ``external_ids``
                with either.
            TaxomeshCategoryNotFoundError: If ``parent`` names a category that is not stored, or the
                implicit root. Also when ``strict`` is true and the listing leaves out a key of
                ``external_ids``, and when the method reads the listing and :meth:`list` raises it.
            TaxomeshItemNotFoundError: If ``item`` names an item that is not stored.
            TypeError: If an argument is of the wrong type, as :meth:`list` says.

        Example::

            svc.categories.count(parent=music)
            # the number of the enabled children of Music
        """
        _require_enabled(enabled)
        keys, parent_id, item_id = self._checked_filters(parent, item, external_ids)
        if keys is not None:
            return self._count_of_keys(keys, enabled, strict)
        held = self._listing.cached(parent_id, item_id, enabled)
        if not isinstance(held, Miss):
            return len(held)
        if self._optional.count_categories:
            return self._stored_count(parent_id, item_id, enabled)
        return len(self._listing(parent_id, item_id, enabled))

    @memoize
    def _stored_count(self, parent_id: UUID | None, item_id: UUID | None, enabled: bool | None, /) -> int:
        """The cached count through the optional member of the port, after the check of the filter.

        :meth:`count` calls this method only when the repository has the member.
        """
        if item_id is not None:
            self._service.items[item_id]
        elif parent_id is not None:
            self[parent_id]
        return self._optional.repository.count_categories(
            parent_category_id=parent_id, item_id=item_id, enabled=enabled
        )

    @staticmethod
    def _checked_filters(
        parent: CategoryRef | None, item: ItemRef | None, external_ids: Sequence[ExternalId] | None, /
    ) -> tuple[tuple[str, ...] | None, UUID | None, UUID | None]:
        """Convert the filters of :meth:`list`, then refuse the combinations that it refuses.

        Returns:
            The converted keys, or ``None`` without ``external_ids``, and the identifiers of
            ``parent`` and ``item``.

        Raises:
            TypeError: If a filter is of the wrong type, ``external_ids`` first.
            TaxomeshValidationError: If ``external_ids`` is given with ``parent`` or ``item``,
                naming the first of them, or, without ``external_ids``, ``parent`` with ``item``.
        """
        keys = None if external_ids is None else _ordered_external_ids(external_ids)
        parent_id = None if parent is None else category_id_of(parent)
        item_id = None if item is None else item_id_of(item)
        if keys is not None:
            first = "parent" if parent_id is not None else "item" if item_id is not None else None
            if first is not None:
                raise TaxomeshValidationError(f"Pass external_ids without {first}")
        elif parent_id is not None and item_id is not None:
            raise TaxomeshValidationError("Pass parent or item, not both")
        return keys, parent_id, item_id

    @memoize
    def _ordered_ids(self, keys: tuple[str, ...], enabled: bool | None, /) -> tuple[UUID | None, ...]:
        """The cached identifier of each key, in key order, or ``None`` for the root or a key that no row holds."""
        found = self._repo.get_many_category_ids_by_external_id(keys, enabled=enabled)
        return tuple(
            None if (category_id := found.get(key)) is None or self._is_root(category_id) else category_id
            for key in keys
        )

    def _kept_rows_of_page(self, page: Sequence[UUID], enabled: bool | None, /) -> Mapping[UUID, Category]:
        """Read the rows of a page through the per-row cache, which primes them, and keep what ``enabled`` keeps."""
        return {row_id: row for row_id, row in self._resolve_categories(page).items() if _selects(enabled, row)}

    @memoize
    def _stored_page(
        self,
        parent_id: UUID | None,
        item_id: UUID | None,
        enabled: bool | None,
        offset: int,
        limit: int | None,
        /,
    ) -> Sequence[Category]:
        """The cached read of one page through the optional member of the port, after the check of the filter.

        The method primes each row of the page, as :meth:`_listing` primes each row that it reads.
        :meth:`list` calls this method only when the repository has the member. The method
        reads the repository itself rather than take it as an argument: the cache keys an entry
        by the arguments, and a repository need not be hashable.
        """
        if item_id is not None:
            self._service.items[item_id]
        elif parent_id is not None:
            self[parent_id]
        rows = tuple(
            self._optional.repository.list_categories_page(
                parent_category_id=parent_id, item_id=item_id, enabled=enabled, offset=offset, limit=limit
            )
        )
        accessor = self._lookup
        for row in rows:
            accessor.prime(row, row.category_id)
        return rows

    @memoize
    def _listing(self, parent_id: UUID | None, item_id: UUID | None, enabled: bool | None, /) -> Sequence[Category]:
        """The cached read behind :meth:`list`, keyed by identifiers."""
        if item_id is not None:
            self._service.items[item_id]
            # The links of one item come ordered by category_id. This STABLE sort by sort_index
            # gives the order that callers see: sort_index, then category_id. Without it, the
            # order of the ties would change, and no error would show it.
            item_category_links = sorted(
                self._repo.list_item_category_links(item_ids=[item_id]), key=lambda lnk: lnk.sort_index
            )
            # Stored data can hold an item in the implicit root, and that category link is not a
            # category that the caller added it to. It is left out before the rows are read, so
            # it is not primed either.
            ordered_ids = [lnk.category_id for lnk in item_category_links if not self._is_root(lnk.category_id)]
        elif parent_id is not None:
            self[parent_id]
            ordered_ids = self._child_ids(parent_id)
        else:
            return self._every_category(enabled=enabled)
        return _in_order(ordered_ids, self._resolve_categories(ordered_ids), enabled, self._missing)

    def _child_ids(self, parent_id: UUID, /) -> builtins.list[UUID]:
        """Return the identifiers of a parent's children, ordered by sort index.

        It does not check the parent: :meth:`list` checks it first, and :meth:`list_roots` passes the
        implicit root, which the check refuses.
        """
        children = sorted(
            self._repo.list_category_parent_links(parent_category_ids=[parent_id]), key=lambda lnk: lnk.sort_index
        )
        return [lnk.category_id for lnk in children]

    def _every_category(self, *, enabled: bool | None) -> Sequence[Category]:
        """Return every stored category except the implicit root, priming each row it reads.

        The unfiltered path of :meth:`list`. It reads every row with no filter and primes it, as
        :meth:`_lookup` says, and then applies the ``enabled`` filter. The cost is that a SQL
        backend cannot apply the filter in its query.

        Returns:
            Every category except the implicit root, after the ``enabled`` filter, in the order
            that the repository listed them.
        """
        rows = self._all()
        accessor = self._lookup
        for row in rows:
            accessor.prime(row, row.category_id)
        return tuple(row for row in rows if _selects(enabled, row))

    def _resolve_categories(self, category_ids: Iterable[UUID]) -> dict[UUID, Category]:
        """Read category rows through the cache of :meth:`_lookup`, and read from storage only the misses.

        The port's batch read is not memoized, so this method gives it the two things that a
        memoized read would give:

        * **Read-through.** The cache serves each identifier that it holds. One batch read gets
          the rest. So a call with an empty cache and at least one identifier makes exactly one
          read, and a call with no miss makes none.
        * **Priming.** Each row that the batch read returns primes the entry that :meth:`_lookup`
          reads. So a row returned as a *result* is a cache hit when a caller next passes it as an
          *argument*. A tree walk depends on this: each child becomes the ``parent`` of the next
          call.

        Returns:
            The rows found, keyed by identifier, with no ``enabled`` filter. An identifier with no
            stored row is not in the result.
        """
        accessor = self._lookup
        found: dict[UUID, Category] = {}
        missing: set[UUID] = set()
        for category_id in category_ids:
            hit = accessor.cached(category_id)
            if isinstance(hit, Miss):
                missing.add(category_id)
            else:
                found[category_id] = hit
        if missing:
            fetched = self._repo.get_many_categories_by_id(missing, enabled=None)
            for category_id, category in fetched.items():
                accessor.prime(category, category_id)
            found.update(fetched)
        return found

    def list_roots(self, *, enabled: bool | None = True) -> Sequence[Category]:
        """Return the root categories: the categories that have no parent.

        The same categories, in the same order, as ``service.load_graph(enabled=enabled).roots``. The
        method primes each row into the cache of single rows, as :meth:`list` primes it.

        Args:
            enabled: ``True`` (the default) enabled only, ``False`` disabled only, ``None`` all.

        Returns:
            The root categories, ordered by sort index.

        Raises:
            TaxomeshCategoryNotFoundError: If a link to the implicit root names a category that is not
                stored, as when another writer deletes it during the call.
            TypeError: If ``enabled`` is neither a ``bool`` nor ``None``.

        Note:
            A category whose parents the ``enabled`` filter all leaves out still has them, so the
            method does not list it.
        """
        _require_enabled(enabled)
        return self._roots(enabled)

    @memoize
    def _roots(self, enabled: bool | None, /) -> Sequence[Category]:
        """The cached read behind :meth:`list_roots`, called after the filter is checked."""
        top_level = self._child_ids(self._root_id)
        return _in_order(top_level, self._resolve_categories(top_level), enabled, self._missing)

    def search(
        self,
        query: str,
        *,
        limit: int = DEFAULT_SEARCH_LIMIT,
        parent: CategoryRef | None = None,
        enabled: bool | None = True,
        fuzzy: bool = True,
    ) -> Sequence[Category]:
        """Return categories matching a query, best match first.

        Without ``parent``, the candidates come from a corpus whose fields are normalized once.
        The service holds the corpus for ``cache_ttl``, or until it next creates, updates or
        deletes a category. With ``parent``, the candidates are the children of that parent, read
        from the cached listing. The implicit root is never a candidate.

        Args:
            query: The text to match against the name, the slug and the external id.
            limit: The maximum number of results, at least 1.
            parent: When it is given, the search covers only the direct children of this parent.
                The category or its identifier.
            enabled: ``True`` (the default) enabled only, ``False`` disabled only, ``None`` all.
            fuzzy: Whether to add approximate matching to the exact, prefix and substring matching.

        Returns:
            The matching categories, ranked by descending score, empty when nothing matches.

        Raises:
            TaxomeshValidationError: If ``limit`` is less than 1.
            TaxomeshCategoryNotFoundError: If ``parent`` is given and names a category that is not
                stored, or the implicit root. Also if the query is not blank, ``parent`` is given,
                and a link to one of its children names a category that is not stored. For that
                link, :meth:`list` raises the same error.
            TypeError: If ``query`` is not a ``str``, ``limit`` not an ``int``, ``parent``
                neither a ``Category`` nor a ``UUID``, or ``enabled`` neither a ``bool`` nor ``None``.
        """
        _require_text("query", query)
        _require_enabled(enabled)
        parent_id = None if parent is None else category_id_of(parent)
        _require_limit(limit)
        if not query.strip():
            # Nothing to match, but the filter still names a category: a filter that names no
            # stored category raises here, as it does for any other query.
            if parent_id is not None:
                self[parent_id]
            return ()

        if parent_id is None:
            corpus = self._corpus.held_or(lambda: [candidate_of(row) for row in self._all()])
            pool = [candidate for candidate in corpus if _selects(enabled, candidate.obj)]
        else:
            pool = [candidate_of(row) for row in self._listing(parent_id, None, enabled)]
        return score_corpus(normalize(query), pool, fuzzy=fuzzy, limit=limit)

    def create(
        self,
        name: str,
        *,
        description: str = "",
        slug: str = "",
        external_id: ExternalId = DEFAULT_CATEGORY_EXTERNAL_ID,
        # Any: metadata is the caller's own JSON — arbitrary keys, heterogeneous values.
        metadata: dict[str, Any] | None = None,
    ) -> Category:
        """Create a root category, after the last one.

        Args:
            name: The name of the category.
            description: An optional longer description.
            slug: An optional slug: a text key for URLs, unique among categories.
            external_id: The optional external id, the key of your record. It is unique among
                categories when it is given. It is text, an integer or a UUID. The method stores its
                string form, so a read returns a string even when the caller gave an ``int`` or a
                ``UUID``. Values with the same string form name the same row.
            metadata: Optional data of your own, stored with the category.

        Returns:
            The new ``Category``.

        Raises:
            TaxomeshDuplicateSlugError: If another category already has the slug.
            TaxomeshDuplicateExternalIdError: If another category already has the external id.
            TaxomeshReservedNameError: If the name is the reserved name of the implicit root.
            TaxomeshValidationError: If the model refuses a value, such as a name over its maximum
                length, or ``metadata`` is not plain JSON. Plain JSON is a mapping whose keys are
                text and whose values are text, finite numbers, booleans, ``None``, lists or
                tuples, and such dicts. taxomesh takes a tuple as a list, and a ``StrEnum`` or
                ``IntEnum`` member as its value. For another ``Enum``, pass ``.value``.
            TaxomeshRepositoryError: If storage fails while writing the category or its link to the
                implicit root.
            TypeError: If an argument is of a type the model does not take, or ``description`` is
                ``None``. Also if ``external_id`` is not text, an integer, a UUID or ``None``.
        """
        if description is None:
            raise TypeError('description cannot be None: pass "" for no description')
        _require_plain_json(metadata)
        now = datetime.now(tz=UTC)
        with _as_validation_error():
            category = Category(
                category_id=uuid4(),
                name=name,
                description=description,
                slug=slug,
                metadata=metadata if metadata is not None else {},
                external_id=normalise_external_id(external_id),
                created_at=now,
                updated_at=now,
            )
        self._require_unreserved(category.name)
        with self._atomic(then=self._corpus.invalidate):
            self._require_free_slug(category.slug)
            stored = self._repo.save_category(category)
            (link,) = self._top_level_links([category.category_id])
            self._repo.save_category_parent_link(link)
        return stored

    def update(
        self,
        category: CategoryRef,
        *,
        name: str | UnsetType = UNSET,
        description: str | UnsetType = UNSET,
        slug: str | UnsetType = UNSET,
        external_id: ExternalId | UnsetType = UNSET,
        enabled: bool | UnsetType = UNSET,
        # Any: metadata is the caller's own JSON — arbitrary keys, heterogeneous values.
        metadata: dict[str, Any] | UnsetType = UNSET,
        expected_version: int | None = None,
    ) -> Category:
        """Update a category, and keep every field that the call does not give.

        Every field defaults to ``UNSET``, which keeps it as it is, and any other value replaces
        it. ``None`` clears ``external_id``, the one nullable field. The method refuses ``None`` for
        the others.

        The repository replaces the row with a new one, which this method returns. A row that a
        caller already holds keeps the values it was read with.

        Every check comes before the save. The method checks the name against the reserved name of
        the implicit root, and each new value against the model. It checks the slug and the
        external id against storage.

        The read, the checks and the save run in one ``atomic()`` block, so no write of another
        block comes between them. The save checks the external id again, for two cases that the
        method's own check does not cover. One is a write made outside a block. The other is another
        stored category that already has the external id that this category keeps. A refused update
        stores nothing.

        Args:
            category: The category to update, or its identifier. The method reads only the
                identifier: the update applies to the stored row.
            name: The new name.
            description: The new description.
            slug: The new slug. ``""`` clears it.
            external_id: The new external id: text, an integer or a UUID, stored as its string
                form. ``None`` clears it.
            enabled: The new enabled state.
            metadata: The new metadata. It replaces the stored dict, and the method does not merge
                it into that dict.
            expected_version: The ``version`` of the row that the caller read. When it is given,
                the repository makes the update only if the stored row is still at that version.
                The repository compares and writes in one step. ``None`` (the default) makes no
                comparison.

        Returns:
            The updated ``Category`` as stored, its version one higher than the row it replaced.

        Raises:
            TaxomeshCategoryNotFoundError: If no category with this identifier is stored, or if the
                identifier is that of the implicit root. Every member treats its identifier as that
                of a category that is not stored.
            TaxomeshReservedNameError: If the new name is the reserved name of the implicit root.
            TaxomeshDuplicateSlugError: If another category already has the new slug.
            TaxomeshDuplicateExternalIdError: If another category already has the new external id,
                or the one that this category keeps.
            TaxomeshValidationError: If the model refuses a new value, such as a name over its
                maximum length, ``metadata`` is not plain JSON, or ``expected_version`` is below 0.
            TaxomeshVersionConflictError: If ``expected_version`` is given and the stored row is
                no longer at it.
            TypeError: If ``category`` is neither a ``Category`` nor a ``UUID``, or a field other
                than ``external_id`` is ``None``. Also if a new value is of a type the model does
                not take, or ``expected_version`` is neither an ``int`` nor ``None``.
        """
        category_id = category_id_of(category)
        _require_version(expected_version)
        changes = _given(
            {"name": name, "description": description, "slug": slug, "metadata": metadata, "enabled": enabled}
        )
        _require_plain_json(metadata)
        with self._atomic(then=self._corpus.invalidate):
            stored_row = self._require_stored(category_id)
            normalised = None if external_id is UNSET else normalise_external_id(external_id)
            if external_id is not UNSET:
                changes["external_id"] = normalised
            changes["updated_at"] = datetime.now(tz=UTC)
            row = _changed(stored_row, changes)
            if name is not UNSET:
                self._require_unreserved(row.name)
            if slug is not UNSET:
                self._require_free_slug(row.slug, category_id)
            self._require_free_external_id(normalised, category_id)
            stored = self._repo.save_category(row, expected_version=expected_version)
        return stored

    def add_parent(
        self, category: CategoryRef, parent: CategoryRef, *, sort_index: int | None = None
    ) -> CategoryParentLink:
        """Give a category an additional parent.

        A category with a parent is not a root category. So a category that was at the top
        level leaves it, in the same ``atomic()`` block.

        Args:
            category: The category that gets a parent, or its identifier.
            parent: The category that becomes a parent, or its identifier.
            sort_index: The position among the children of that parent. ``None`` (the default) puts
                a new link after the last child, and leaves a stored link where it is.

        Returns:
            The new ``CategoryParentLink``.

        Raises:
            TaxomeshCategoryNotFoundError: If either category is not stored, or if either
                identifier is that of the implicit root. Every member treats its identifier as that
                of a category that is not stored.
            TaxomeshCycleError: If the link would make a cycle. A category given as its
                own parent is one, and the method refuses it before it looks up either identifier.
            TaxomeshValidationError: If ``sort_index`` is a value the link refuses, such as text
                that is not a number.
            TypeError: If either is neither a ``Category`` nor a ``UUID``, or ``sort_index`` is of
                a type the link does not take. The method refuses both before it reads anything.
        """
        category_id = category_id_of(category)
        parent_id = category_id_of(parent)
        with _as_validation_error():
            link = CategoryParentLink(
                category_id=category_id,
                parent_category_id=parent_id,
                sort_index=0 if sort_index is None else sort_index,
            )
        if self._is_root(category_id):
            raise self._missing(category_id)
        check_not_own_parent(category_id, parent_id)
        with self._atomic():
            child = self._require_stored(category_id)
            joined = self._require_stored(parent_id)
            names = {category_id: child.name, parent_id: joined.name}
            check_no_cycle(category_id, parent_id, self._links_above(parent_id), names)
            if sort_index is None:
                own = self._repo.list_category_parent_links(
                    category_ids=[category_id], parent_category_ids=[parent_id]
                )
                position = own[0].sort_index if own else _position_among(self._last_links_of(parent_id))
                link = link.model_copy(update={"sort_index": position})
            self._repo.save_category_parent_link(link)
            self._repo.delete_category_parent_link(category_id, self._root_id)
        return link

    def remove_parent(self, category: CategoryRef, parent: CategoryRef) -> None:
        """Remove one parent link from a category.

        A no-op when the link is not stored. A category that loses its last parent becomes a
        root category, after the last one, in the same ``atomic()`` block.

        Args:
            category: The category that loses a parent, or its identifier.
            parent: The parent to remove, or its identifier.

        Raises:
            TaxomeshCategoryNotFoundError: If either category is not stored, or if either
                identifier is that of the implicit root. Every member treats its identifier as that
                of a category that is not stored.
            TypeError: If either is neither a ``Category`` nor a ``UUID``.
        """
        category_id = category_id_of(category)
        parent_id = category_id_of(parent)
        with self._atomic():
            self._require_stored(category_id)
            self._require_stored(parent_id)
            removed = self._repo.delete_category_parent_link(category_id, parent_id)
            if removed and not self._repo.list_category_parent_links(category_ids=[category_id]):
                (link,) = self._top_level_links([category_id])
                self._repo.save_category_parent_link(link)

    def move(
        self,
        category: CategoryRef,
        *,
        from_parent: CategoryRef | None,
        to_parent: CategoryRef | None,
        before: CategoryRef | None = None,
    ) -> None:
        """Move a category from one parent to another, to no parent, or from no parent.

        ``None`` on either side is no parent: there the category is a root category. Every check
        comes before the first write, so a refused move changes nothing. The caller gives each
        category as the row or as its identifier.

        Args:
            category: The category to move.
            from_parent: The parent that it leaves, or ``None`` when it is a root category.
            to_parent: The parent that it joins, or ``None`` to make it a root category.
            before: The sibling to put it before: a child of ``to_parent``, or a root
                category when ``to_parent`` is ``None``, other than the category that moves. When it
                is ``None``, the category goes last.

        Raises:
            TaxomeshCategoryNotFoundError: If the category, a given parent or a given ``before`` is
                not stored, or is the implicit root.
            TaxomeshCycleError: If ``to_parent`` is the category or one of its
                descendants.
            TaxomeshValidationError: If ``to_parent`` is ``None`` and the category keeps another
                parent: a category with a parent is not a root category. Also if ``before`` is the
                category that moves, or is not a child of ``to_parent``, or, for ``None``, is not
                a root category.
            TaxomeshRepositoryError: If storage fails while writing the move.
            TypeError: If one of them is neither a ``Category`` nor a ``UUID``.

        Note:
            A category that is not under ``from_parent`` loses nothing: to remove the absent link
            is a no-op. Given a ``to_parent``, it then gets that parent, as :meth:`add_parent`
            would give it.
        """
        category_id = category_id_of(category)
        from_parent_id = None if from_parent is None else category_id_of(from_parent)
        to_parent_id = None if to_parent is None else category_id_of(to_parent)
        before_id = None if before is None else category_id_of(before)
        leaving = self._root_id if from_parent_id is None else from_parent_id
        joining = self._root_id if to_parent_id is None else to_parent_id

        with self._atomic():
            names = {category_id: self._require_stored(category_id).name}
            for parent_id in (from_parent_id, to_parent_id):
                if parent_id is not None:
                    names[parent_id] = self._require_stored(parent_id).name

            if to_parent_id is None:
                own = self._repo.list_category_parent_links(category_ids=[category_id])
                kept = {lnk.parent_category_id for lnk in own}
                if kept - {leaving, self._root_id}:
                    raise TaxomeshValidationError(
                        f"Category {category_id} keeps another parent, so it cannot be a root category"
                    )
            else:
                check_no_cycle(category_id, to_parent_id, self._links_above(to_parent_id), names)

            siblings = sorted(
                (
                    lnk
                    for lnk in self._repo.list_category_parent_links(parent_category_ids=[joining])
                    if lnk.category_id != category_id
                ),
                key=lambda lnk: lnk.sort_index,
            )
            if before_id is None:
                insert_pos = len(siblings)
            else:
                insert_pos = self._position_before(before_id, category_id, to_parent_id, siblings)
            siblings.insert(
                insert_pos,
                CategoryParentLink(category_id=category_id, parent_category_id=joining, sort_index=insert_pos),
            )

            self._repo.delete_category_parent_link(category_id, leaving)
            if from_parent_id is not None and to_parent_id is not None:
                self._repo.delete_category_parent_link(category_id, self._root_id)
            self._save_parent_links([lnk.model_copy(update={"sort_index": i}) for i, lnk in enumerate(siblings)])

    def _save_parent_links(self, links: Sequence[CategoryParentLink]) -> None:
        """Store these parent links: in one write when the repository takes a batch, one at a time otherwise.

        The caller calls it inside its block. With no link, the method does not call the repository.
        """
        if not self._optional.save_category_parent_links:
            for link in links:
                self._repo.save_category_parent_link(link)
        elif links:
            self._optional.repository.save_category_parent_links(links)

    def _position_before(
        self, before_id: UUID, category_id: UUID, parent_id: UUID | None, siblings: Sequence[CategoryParentLink]
    ) -> int:
        """Return the position of ``before`` among the children of the parent that a category joins.

        A parent link names only a stored category, so a ``before`` among the siblings costs no
        read. The method reads only a refused ``before``, to choose its error: not-found when no
        category is stored with its identifier, a validation error otherwise.

        Args:
            before_id: The category that the moving category goes before.
            category_id: The category that moves.
            parent_id: The parent that it joins, or ``None`` for no parent.
            siblings: The links of that parent, the moving category's own left out, in order.

        Returns:
            The index of the link of ``before`` in ``siblings``.

        Raises:
            TaxomeshValidationError: If ``before`` is the category that moves, or is not a child of
                the parent, or, for ``None``, not a root category.
            TaxomeshCategoryNotFoundError: If ``before`` names no stored category, or the implicit
                root.
        """
        if before_id == category_id:
            raise TaxomeshValidationError(f"Category {category_id} cannot go before itself")
        for position, link in enumerate(siblings):
            if link.category_id == before_id:
                return position
        self._require_stored(before_id)
        where = "a root category" if parent_id is None else f"a child of {parent_id}"
        raise TaxomeshValidationError(f"before names category {before_id}, which is not {where}")

    def reorder(self, parent: CategoryRef | None, categories: Sequence[CategoryRef]) -> None:
        """Set the order of a parent's children, or of the root categories.

        Args:
            parent: The parent whose children get the order, or its identifier, or ``None`` for
                the root categories.
            categories: The children of that parent, in the new order, each the category or its
                identifier. A child left out keeps its position.

        Raises:
            TaxomeshCategoryNotFoundError: If the parent is not stored, or is the implicit root.
            TaxomeshValidationError: If ``categories`` names a category twice, as the category or as
                its identifier. The method checks that before it reads storage. Also if a category is
                not a child of that parent, or, for ``None``, not a root category.
            TaxomeshRepositoryError: If storage fails while writing the order.
            TypeError: If the parent or a category is neither a ``Category`` nor a ``UUID``. Also
                if ``categories`` is not a sequence, such as a set, a mapping or an iterator.
        """
        parent_id = None if parent is None else category_id_of(parent)
        _require_sequence("categories", categories)
        category_ids = [category_id_of(category) for category in categories]
        _require_no_repeat("Category", category_ids)
        scope = self._root_id if parent_id is None else parent_id
        with self._atomic():
            if parent_id is not None:
                self._require_stored(parent_id)
            stored = self._repo.list_category_parent_links(category_ids=set(category_ids), parent_category_ids=[scope])
            existing = {lnk.category_id: lnk for lnk in stored}
            for uid in category_ids:
                if uid not in existing:
                    where = "a root category" if parent_id is None else f"a child of {parent_id}"
                    raise TaxomeshValidationError(f"Category {uid} is not {where}")
            self._save_parent_links(
                [existing[uid].model_copy(update={"sort_index": i}) for i, uid in enumerate(category_ids)]
            )
