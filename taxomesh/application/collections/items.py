"""The ``service.items`` collection."""

from __future__ import annotations

import builtins
import logging
from collections.abc import Collection, Mapping, Sequence
from datetime import UTC, datetime
from typing import TYPE_CHECKING, Any, ClassVar, Literal, NamedTuple
from uuid import UUID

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
from taxomesh.domain.constants import DEFAULT_ITEM_EXTERNAL_ID
from taxomesh.domain.dag import collect_subtree
from taxomesh.domain.models import Item, ItemCategoryLink, ItemRelationLink, ItemTagLink
from taxomesh.domain.refs import CategoryRef, ItemRef, TagRef, category_id_of, item_id_of, tag_id_of
from taxomesh.domain.related import RelatedItems
from taxomesh.domain.types import (
    UNSET,
    Direction,
    ExternalId,
    UnsetType,
    normalise_external_id,
    normalise_relation_type,
)
from taxomesh.exceptions import TaxomeshItemNotFoundError, TaxomeshNotFoundError, TaxomeshValidationError
from taxomesh.utils.memoize import Miss, ReadCache, memoize

if TYPE_CHECKING:  # pragma: no cover - import cycle broken for type checking only
    from taxomesh.application.service import TaxomeshService

logger = logging.getLogger(__name__)


class ItemCollection(_UniqueKeysCollection[Item, ItemRef]):
    """The item collection of a service.

    The item reads and writes are here: subscript and the lookups, the count, listing, search,
    creation, update, deletion, category links, tag links and relations.

    A caller reaches it as ``service.items`` and never constructs it directly. Every memoized read
    below keeps its entries in the service's cache. The service gives that cache to this collection
    when it builds it.
    """

    _not_found: ClassVar[type[TaxomeshNotFoundError]] = TaxomeshItemNotFoundError
    _namespace: ClassVar[str] = "items"
    _kind: ClassVar[str] = "item"

    def __init__(
        self, service: TaxomeshService, *, cache: ReadCache, optional: OptionalMembers, corpus: SearchCorpus[Item]
    ) -> None:
        """Bind the collection to its service and to the state that service owns.

        Args:
            service: The owning service.
            cache: The service's cache, which holds the memoized reads below.
            corpus: The item search corpus. The service holds it. This collection fills it on
                search, and drops it whenever it creates, updates or deletes an item.
        """
        super().__init__(service, cache=cache, optional=optional)
        self._corpus = corpus

    def __getitem__(self, key: ItemRef, /) -> Item:
        """Return the item this names, or raise.

        Args:
            key: The item, or its identifier. The method reads only the identifier.

        Returns:
            The stored ``Item``.

        Raises:
            TaxomeshItemNotFoundError: If no item with this identifier is stored.
            TypeError: If ``key`` is neither an ``Item`` nor a ``UUID``.
        """
        return self._lookup(item_id_of(key))

    @memoize
    def _lookup(self, item_id: UUID, /) -> Item:
        """Read one item through the cache.

        This method is the one cached read of a single row behind subscript, ``get`` and ``in``.
        It is positional-only for the same reason as the category method. ``memoize`` builds the
        key from the arguments as the call passes them, so a keyword call would build a different
        key.

        **Nothing primes this method**, unlike the category one. The cache has no size bound and
        item rows are large, so a listing does not keep every row that it read.

        Raises:
            TaxomeshItemNotFoundError: If no item with this identifier is stored.
        """
        return self._require_stored(item_id)

    def _holder_of_slug(self, slug: str) -> UUID | None:
        found = self._repo.get_item_by_slug(slug)
        return None if found is None else found.item_id

    def _holder_of_external_id(self, external_id: str) -> UUID | None:
        found = self._repo.get_item_by_external_id(external_id)
        return None if found is None else found.item_id

    def _find(self, item_id: UUID, /) -> Item | None:
        return self._repo.get_item_by_id(item_id)

    def _all(self) -> Sequence[Item]:
        """Return every stored item, with no filter: the rows that ``len`` counts."""
        return tuple(self._repo.list_items(enabled=None))

    def _count_all(self) -> int | None:
        return self._optional.repository.count_items(enabled=None) if self._optional.count_items else None

    def get_many(
        self,
        items: ItemRef | Collection[ItemRef],
        /,
        *,
        enabled: bool | None = None,
        strict: bool = False,
    ) -> Mapping[UUID, Item]:
        """Return the items these name, keyed by identifier.

        Args:
            items: The item or identifier to look up, or a collection of them. The method leaves
                an absent key out of the result. It does not raise for that key, unless ``strict``
                is true, and the key does not appear with a ``None`` value.
            enabled: ``True`` enabled only, ``False`` disabled only, ``None`` (the default) all.
                The default agrees with subscript and :meth:`get`, which do not filter.
            strict: When it is true, the method raises for the first key, in the order given, that
                the result leaves out: no item is stored with it, or ``enabled`` leaves the item
                out. Read as ``if strict:``. ``False`` (the default) raises nothing.

        Returns:
            A mapping of item identifier to ``Item``, with only the items that the method found.
            The method answers an empty request without a storage read. The service's cache keeps
            the answer. Calls that name the same items and the same ``enabled`` share one entry, in
            any order and with any repeats.

        Raises:
            TaxomeshItemNotFoundError: When ``strict`` is true and the result leaves a key out.
            TypeError: If ``items`` is neither one key nor a collection, or a key is neither an
                ``Item`` nor a ``UUID``. Also if ``enabled`` is neither a ``bool`` nor ``None``.
        """
        _require_enabled(enabled)
        keys = (items,) if isinstance(items, (Item, UUID)) else items
        _require_collection("items", keys)
        item_ids = tuple(item_id_of(item) for item in keys)
        if not item_ids:
            return {}
        found = dict(self._fetch(frozenset(item_ids), enabled))
        if strict:
            self._require_answered(item_ids, found, enabled)
        return found

    @memoize
    def _fetch(self, item_ids: frozenset[UUID], enabled: bool | None, /) -> dict[UUID, Item]:
        """The cached read behind :meth:`get_many`, keyed by the set of identifiers."""
        return dict(self._repo.get_many_items_by_id(item_ids, enabled=enabled))

    def delete(self, key: ItemRef, /) -> None:
        """Delete an item, with its category links, its tags and its relations in either direction.

        The method does not delete the categories, tags and items that the item was linked to.

        Args:
            key: The item to delete, or its identifier.

        Raises:
            TaxomeshItemNotFoundError: If no item with this identifier is stored.
            TypeError: If ``key`` is neither an ``Item`` nor a ``UUID``.
        """
        item_id = item_id_of(key)
        with self._atomic(then=self._corpus.invalidate):
            if not self._repo.delete_item(item_id):
                raise self._missing(item_id)

    def get_by_slug(self, slug: str, /) -> Item | None:
        """Return the item with this slug, or ``None``.

        Args:
            slug: The slug: a text key for URLs, unique among items.

        Returns:
            The matching ``Item``, or ``None`` when no item has this slug. An empty slug is no
            slug. The method answers it with ``None`` and without a storage read, however many
            items were created without a slug.

        Raises:
            TypeError: If ``slug`` is not a ``str``.
        """
        _require_text("slug", slug)
        if not slug:
            return None
        return self._by_slug(slug)

    @memoize
    def _by_slug(self, slug: str, /) -> Item | None:
        """The cached read behind :meth:`get_by_slug`, for a slug that is not empty."""
        return self._repo.get_item_by_slug(slug)

    def get_many_by_slug(
        self, slugs: str | Collection[str], /, *, enabled: bool | None = None, strict: bool = False
    ) -> Mapping[str, Item]:
        """Return the items for these slugs, keyed by slug, in one read.

        The method counts a duplicate once, and leaves out an empty slug, which is no slug.

        Args:
            slugs: The slug to look up, or a collection of them. The method leaves a slug that no
                item has out of the result, unless ``strict`` is true.
            enabled: ``True`` enabled only, ``False`` disabled only, ``None`` (the default) all.
            strict: When it is true, the method raises for the first slug, in the order given, that
                the result leaves out: no item has it, or ``enabled`` leaves the item out.
                Read as ``if strict:``. ``False`` (the default) raises nothing.

        Returns:
            A mapping of slug to ``Item``, with only the items that the method found.

        Raises:
            TaxomeshItemNotFoundError: When ``strict`` is true and the result leaves a slug out.
            TypeError: If a slug is not a ``str``, or ``slugs`` is neither one slug nor a collection.
                Also if ``enabled`` is neither a ``bool`` nor ``None``.
            TaxomeshRepositoryError: If the repository raises it.
        """
        _require_enabled(enabled)
        wanted = _unique_slugs(slugs)
        if not wanted:
            return {}
        found = dict(self._fetch_by_slugs(frozenset(wanted), enabled))
        if strict:
            self._require_answered(wanted, found, enabled, key_name="slug")
        return found

    @memoize
    def _fetch_by_slugs(self, slugs: frozenset[str], enabled: bool | None, /) -> dict[str, Item]:
        """The cached read behind :meth:`get_many_by_slug`, keyed by the set of slugs."""
        return dict(self._repo.get_many_items_by_slug(slugs, enabled=enabled))

    def get_by_external_id(self, external_id: ExternalId, /) -> Item | None:
        """Return the item with this external id, or ``None``.

        The method answers ``None`` for an external id of ``None`` without a storage read. It
        converts the external id to its stored form before the cached read, so ``42`` and ``"42"``
        share one cache entry.

        Args:
            external_id: The external id: text, an integer or a UUID. Values with the same string
                form name the same row.

        Returns:
            The matching ``Item``, or ``None`` when no item has this external id.

        Raises:
            TypeError: If ``external_id`` is not text, an integer, a UUID or ``None``.
            TaxomeshRepositoryError: If the repository raises it.
        """
        normalised = normalise_external_id(external_id)
        if normalised is None:
            return None
        return self._by_external_id(normalised)

    @memoize
    def _by_external_id(self, external_id: str, /) -> Item | None:
        """The cached read behind :meth:`get_by_external_id`, keyed by the stored form."""
        return self._repo.get_item_by_external_id(external_id)

    def get_many_by_external_id(
        self,
        external_ids: ExternalId | Collection[ExternalId],
        /,
        *,
        enabled: bool | None = None,
        strict: bool = False,
    ) -> Mapping[str, Item]:
        """Return the items for these external ids, keyed by external id.

        The method converts each value to its stored text by the rule that writes use, and by
        nothing else. It keeps the surrounding whitespace and the empty string, as a write keeps
        them. It leaves ``None`` out and counts a duplicate once, so calls that differ only in
        these respects share one cache entry.

        Args:
            external_ids: The external id to look up, or a collection of them. A collection can
                mix text, integers and UUIDs. Values with the same string form name the same row,
                and a ``None`` adds nothing. The method leaves an absent external id out of the
                result, unless ``strict`` is true.
            enabled: ``True`` enabled only, ``False`` disabled only, ``None`` (the default) all.
            strict: When it is true, the method raises for the first external id, in the order
                given, that the result leaves out: no item holds it, or ``enabled`` leaves the item
                out. A ``None`` adds no key, so it raises nothing. Read as ``if strict:``.
                ``False`` (the default) raises nothing.

        Returns:
            A mapping of external id, as stored, to ``Item``, with only the items that the method
            found.

        Raises:
            TaxomeshItemNotFoundError: When ``strict`` is true and the result leaves an external id
                out.
            TypeError: If an external id is not text, an integer, a UUID or ``None``. Also if
                ``external_ids`` is bytes, a bytearray or a memoryview, or is neither one external
                id nor a collection. Also if ``enabled`` is neither a ``bool`` nor ``None``.
            TaxomeshRepositoryError: If the repository raises it.
        """
        _require_enabled(enabled)
        normalised = _normalise_external_ids(external_ids)
        if not normalised:
            return {}
        found = dict(self._fetch_by_external_ids(frozenset(normalised), enabled))
        if strict:
            self._require_answered(normalised, found, enabled)
        return found

    @memoize
    def _fetch_by_external_ids(self, external_ids: frozenset[str], enabled: bool | None, /) -> dict[str, Item]:
        """The cached read behind :meth:`get_many_by_external_id`, keyed by the set of stored external ids."""
        return dict(self._repo.get_many_items_by_external_id(external_ids, enabled=enabled))

    def list(
        self,
        *,
        category: CategoryRef | None = None,
        recursive: bool = False,
        tag: TagRef | None = None,
        external_ids: Sequence[ExternalId] | None = None,
        enabled: bool | None = True,
        strict: bool = False,
        limit: int | None = None,
        offset: int = 0,
    ) -> Sequence[Item]:
        """Return items: every one, or those in a category, or those that have a tag, or both, or those of your keys.

        With ``limit`` or ``offset``, the method returns one page: the rows that the same call
        without them returns, sliced as ``[offset:offset + limit]``. The filters, ``enabled`` and
        the order apply before the cut. A repository that has the optional member
        ``list_items_page`` reads the page in storage. The recursive listing and the
        listing filtered by a tag alone are the exceptions, because the service makes their order.
        The service reads the full listing and slices it for a page of the second one, and for every
        page on another backend.

        For a page of the recursive listing, a repository that has the optional member
        ``list_item_ids_in_categories`` gives the ordered identifiers of the listing, which the
        service caches. The service then reads the rows of the page alone, from storage on every
        call, so that no page is older than ``cache_ttl``. The page leaves out an item that another
        writer deleted, or whose state no longer passes ``enabled``, after the read of the
        identifiers. So that page can hold fewer than ``limit`` rows before the end of the listing.

        With ``external_ids``, the listing holds the items whose external id is one of the keys and
        that ``enabled`` keeps, in the order of the keys. The service reads the identifiers of every
        key in one storage read, which it caches for the keys and ``enabled``, then, in one more at
        most, the rows of the page. So the cost grows with the number of keys, not with the size of
        the page. The service reads the rows from storage on every call, never from the cache, so
        that the page agrees with its identifiers.

        Args:
            category: When it is given, only the items directly in this category, ordered
                by sort index. The category or its identifier.
            recursive: When it is ``True`` and ``category`` is given, also the items of every
                descendant category. Each item comes once, however many categories of that subtree
                it is in. The categories come in depth-first order from ``category``, and
                the items in sort-index order in each category. An item in several
                categories takes the position of its first category link. ``recursive`` has no effect
                without ``category``.
            tag: When it is given, only the items that have this tag. Without ``category``, they
                are ordered by name, then by identifier, as an unfiltered listing is: a tag link
                has no sort index. With ``category``, the category's listing keeps its own order
                and only the items that have the tag. The tag or its identifier.
            external_ids: When it is given, the items of these external ids, in this order: a
                sequence, such as a ``list``, a ``tuple`` or a ``range``. Each element is converted
                as a write converts it, so ``42`` and ``"42"`` are one key, which keeps the place of
                the first. A ``None`` element adds nothing, and a key that no item holds is left out.
                ``None`` (the default) is no filter.
            enabled: ``True`` (the default) enabled only, ``False`` disabled only, ``None`` all.
            strict: When it is true and ``external_ids`` is given, the method raises for the first
                key, in the order given, that the listing leaves out: no item holds it, or
                ``enabled`` leaves the item out. It checks every key, not only those of the page,
                before it reads a row. Then it raises for a key whose row the read of the page's
                rows leaves out: another writer deleted it, or its state no longer passes
                ``enabled``. A call without ``external_ids`` is given no keys, so the flag changes
                nothing there. Read as ``if strict:``. ``False`` (the default) raises nothing.
            limit: The most rows that the page holds. ``None`` (the default) is no limit.
            offset: The position of the first row of the page in the listing. ``0`` (the
                default) is the first row. A page that starts at or after the end is empty.

        Returns:
            The matching items, empty when there are none.

        Raises:
            TaxomeshCategoryNotFoundError: If ``category`` is given and names a category that is
                not stored, or the implicit root. The method checks the category before the tag,
                and both before it reads a page, even a page past the end.
            TaxomeshTagNotFoundError: If ``tag`` is given and names a tag that is not stored.
            TaxomeshItemNotFoundError: If a category link or a tag link names an item that is not
                stored, as when another writer deletes it during the call. Also when ``strict`` is
                true and the listing leaves out a key of ``external_ids``.
            TaxomeshValidationError: If ``limit`` is less than 1, or ``offset`` less than 0. Also if
                ``external_ids`` is given with ``category``, ``tag`` or a true ``recursive``. The
                message names the first of them.
            TypeError: If ``category`` is neither a ``Category`` nor a ``UUID``, ``tag`` neither a
                ``Tag`` nor a ``UUID``, ``enabled`` neither a ``bool`` nor ``None``, ``limit``
                neither an ``int`` nor ``None``, or ``offset`` not an ``int``. Also if
                ``external_ids`` is not a sequence, or is a ``str``, ``bytes``, a ``bytearray`` or a
                ``memoryview``, or holds a value that is not text, an integer, a UUID or ``None``.

        Example::

            svc.items.list(external_ids=["k7", "k2", "k9"], limit=2)
            # the items of k7 and k2, in that order
            svc.items.list(category=music, recursive=True)
            # the items of Music and of every category under it, each one once
            svc.items.list(category=music, recursive=True, tag=live)
            # the same listing, keeping only the items tagged live
            svc.items.list(category=music, limit=25, offset=50)
            # the rows at positions 50 to 74 of svc.items.list(category=music)
        """
        _require_enabled(enabled)
        _require_page(limit, offset)
        keys, category_id, tag_id = self._checked_filters(category, recursive, tag, external_ids)
        if keys is not None:
            return self._listing_of_keys(keys, enabled, strict, offset, limit)
        if limit is None and offset == 0:
            return self._listing(category_id, recursive, tag_id, enabled)
        # A listing's order comes from storage unless the service makes it: the recursive listing
        # of a category, and the listing of a tag alone.
        ordered_in_storage = tag_id is None if category_id is None else not recursive
        if self._optional.list_items_page and ordered_in_storage:
            return self._stored_page(category_id, tag_id, enabled, offset, limit)
        if self._optional.list_item_ids_in_categories and category_id is not None and recursive:
            page = _page(self._recursive_ids(category_id, tag_id, enabled), offset, limit)
            kept = self._kept_rows_of_page(page, enabled) if page else {}
            return tuple(kept[item_id] for item_id in page if item_id in kept)
        # The slice is not cached on its own, so it expires with the listing it is cut from.
        return _page(self._listing(category_id, recursive, tag_id, enabled), offset, limit)

    def count(
        self,
        *,
        category: CategoryRef | None = None,
        recursive: bool = False,
        tag: TagRef | None = None,
        external_ids: Sequence[ExternalId] | None = None,
        enabled: bool | None = True,
        strict: bool = False,
    ) -> int:
        """Return how many items :meth:`list` returns for the same arguments: ``len(list(...))``.

        The method takes the arguments of :meth:`list` except ``limit`` and ``offset``, with the same
        defaults, and checks them as :meth:`list` does.

        With ``external_ids``, the method reads the identifiers of the keys in one storage read, and
        builds no row. :meth:`list` with the same keys and ``enabled`` shares that read. So within
        ``cache_ttl``, after another writer changes or deletes a row, the count can include a key
        that :meth:`list` leaves out.

        Without ``external_ids``, the method counts the listing when the cache holds it. Otherwise a
        repository that has the optional member ``count_items``, as each of the three that
        taxomesh ships does, counts the rows, and the cache keeps the number. For a recursive count,
        a repository that has ``list_item_ids_in_categories``, such as ``DjangoRepository``,
        reads the identifiers of the listing, as a page of it does. On any other repository, the
        method reads the listing.

        Args:
            category: As in :meth:`list`.
            recursive: As in :meth:`list`.
            tag: As in :meth:`list`.
            external_ids: As in :meth:`list`.
            enabled: ``True`` (the default) enabled only, ``False`` disabled only, ``None`` all.
            strict: As in :meth:`list`: with ``external_ids``, the method raises for the first key
                whose identifier the read of the identifiers leaves out. So :meth:`list` and this
                method raise for the same arguments, while no other writer changes the store within
                ``cache_ttl``.

        Returns:
            The number of items of the listing, ``0`` when there are none.

        Raises:
            TaxomeshCategoryNotFoundError: If ``category`` names a category that is not stored, or
                the implicit root.
            TaxomeshTagNotFoundError: If ``tag`` names a tag that is not stored.
            TaxomeshItemNotFoundError: When ``strict`` is true and the listing leaves out a key of
                ``external_ids``. Also when the method reads the listing and :meth:`list` raises it.
            TaxomeshValidationError: If ``external_ids`` is given with ``category``, ``tag`` or a
                true ``recursive``.
            TypeError: If an argument is of the wrong type, as :meth:`list` says.

        Example::

            svc.items.count(external_ids=["k7", "k2", "k9"])
            # 2, when no item holds k9
        """
        _require_enabled(enabled)
        keys, category_id, tag_id = self._checked_filters(category, recursive, tag, external_ids)
        if keys is not None:
            return self._count_of_keys(keys, enabled, strict)
        held = self._listing.cached(category_id, recursive, tag_id, enabled)
        if not isinstance(held, Miss):
            return len(held)
        if recursive and category_id is not None:
            if self._optional.list_item_ids_in_categories:
                return len(self._recursive_ids(category_id, tag_id, enabled))
        elif self._optional.count_items:
            return self._stored_count(category_id, tag_id, enabled)
        return len(self._listing(category_id, recursive, tag_id, enabled))

    @memoize
    def _stored_count(self, category_id: UUID | None, tag_id: UUID | None, enabled: bool | None, /) -> int:
        """The cached count through the optional member of the port, after the check of each filter.

        :meth:`count` calls this method only when the repository has the member.
        """
        if category_id is not None:
            self._service.categories[category_id]
        if tag_id is not None:
            self._service.tags[tag_id]
        return self._optional.repository.count_items(category_id=category_id, tag_id=tag_id, enabled=enabled)

    @staticmethod
    def _checked_filters(
        category: CategoryRef | None, recursive: bool, tag: TagRef | None, external_ids: Sequence[ExternalId] | None, /
    ) -> tuple[tuple[str, ...] | None, UUID | None, UUID | None]:
        """Convert the filters of :meth:`list`, then refuse ``external_ids`` with another filter.

        Returns:
            The converted keys, or ``None`` without ``external_ids``, and the identifiers of
            ``category`` and ``tag``.

        Raises:
            TypeError: If a filter is of the wrong type, ``external_ids`` first.
            TaxomeshValidationError: If ``external_ids`` is given with ``category``, a true
                ``recursive`` or ``tag``, naming the first of them.
        """
        keys = None if external_ids is None else _ordered_external_ids(external_ids)
        category_id = None if category is None else category_id_of(category)
        tag_id = None if tag is None else tag_id_of(tag)
        if keys is not None:
            others = {"category": category_id is not None, "recursive": bool(recursive), "tag": tag_id is not None}
            first = next((name for name, given in others.items() if given), None)
            if first is not None:
                raise TaxomeshValidationError(f"Pass external_ids without {first}")
        return keys, category_id, tag_id

    @memoize
    def _ordered_ids(self, keys: tuple[str, ...], enabled: bool | None, /) -> tuple[UUID | None, ...]:
        """The cached identifier of each key, in key order, or ``None`` for a key that no kept item holds."""
        found = self._repo.get_many_item_ids_by_external_id(keys, enabled=enabled)
        return tuple(found.get(key) for key in keys)

    def _kept_rows_of_page(self, page: Sequence[UUID], enabled: bool | None, /) -> Mapping[UUID, Item]:
        """Read the rows of a page that ``enabled`` keeps from storage, never from the cache of :meth:`get_many`."""
        return self._repo.get_many_items_by_id(set(page), enabled=enabled)

    @memoize
    def _stored_page(
        self,
        category_id: UUID | None,
        tag_id: UUID | None,
        enabled: bool | None,
        offset: int,
        limit: int | None,
        /,
    ) -> Sequence[Item]:
        """The cached read of one page through the optional member of the port, after the check of each filter.

        :meth:`list` calls this method only when the repository has the member. The method
        reads the repository itself rather than take it as an argument: the cache keys an entry
        by the arguments, and a repository need not be hashable.
        """
        if category_id is not None:
            self._service.categories[category_id]
        if tag_id is not None:
            self._service.tags[tag_id]
        return tuple(
            self._optional.repository.list_items_page(
                category_id=category_id, tag_id=tag_id, enabled=enabled, offset=offset, limit=limit
            )
        )

    @memoize
    def _recursive_ids(self, category_id: UUID, tag_id: UUID | None, enabled: bool | None, /) -> Sequence[UUID]:
        """The cached identifiers of the recursive listing, ordered by storage, after the check of each filter.

        :meth:`list` calls this method only when the repository has the member. The page is
        not cached beside them: an entry made from cached identifiers would outlive ``cache_ttl``.
        """
        self._service.categories[category_id]
        tagged = None if tag_id is None else set(self._tagged_item_ids(tag_id))
        ordered = self._optional.repository.list_item_ids_in_categories(self._subtree(category_id), enabled=enabled)
        return tuple(ordered) if tagged is None else tuple(item_id for item_id in ordered if item_id in tagged)

    @memoize
    def _listing(
        self, category_id: UUID | None, recursive: bool, tag_id: UUID | None, enabled: bool | None, /
    ) -> Sequence[Item]:
        """The cached read behind :meth:`list`, keyed by identifiers."""
        if category_id is None:
            if tag_id is None:
                return tuple(self._repo.list_items(enabled=enabled))
            tagged = self._read_in_order(self._tagged_item_ids(tag_id), enabled)
            return tuple(sorted(tagged, key=lambda item: (item.name, str(item.item_id))))
        self._service.categories[category_id]
        ordered_ids: list[UUID]
        if recursive:
            ordered_ids = self._ordered_subtree_item_ids(category_id)
        else:
            links = sorted(
                self._repo.list_item_category_links(category_ids=[category_id]), key=lambda lnk: lnk.sort_index
            )
            ordered_ids = [lnk.item_id for lnk in links]
        if tag_id is not None:
            tagged_ids = set(self._tagged_item_ids(tag_id))
            ordered_ids = [item_id for item_id in ordered_ids if item_id in tagged_ids]
        return self._read_in_order(ordered_ids, enabled)

    def _tagged_item_ids(self, tag_id: UUID) -> builtins.list[UUID]:
        """Return the identifiers of the items that have this tag, in the port's link order.

        Raises:
            TaxomeshTagNotFoundError: If the tag is not stored.
        """
        self._service.tags[tag_id]
        return [link.item_id for link in self._repo.list_item_tag_links(tag_ids=[tag_id])]

    def _read_in_order(self, item_ids: builtins.list[UUID], enabled: bool | None, /) -> tuple[Item, ...]:
        """Read these items in one batch with no filter, and return them in this order after the ``enabled`` filter.

        Raises:
            TaxomeshItemNotFoundError: If an identifier names no stored item.
        """
        if not item_ids:
            return ()
        return _in_order(
            item_ids, self._repo.get_many_items_by_id(set(item_ids), enabled=None), enabled, self._missing
        )

    def search(
        self,
        query: str,
        *,
        limit: int = DEFAULT_SEARCH_LIMIT,
        category: CategoryRef | None = None,
        recursive: bool = False,
        enabled: bool | None = True,
        fuzzy: bool = True,
    ) -> Sequence[Item]:
        """Return items matching a query, best match first.

        Without ``category``, the candidates come from a corpus whose fields are normalized once.
        The service holds the corpus for ``cache_ttl``, or until it next creates, updates or
        deletes an item. With ``category``, the candidates are the items of that category. The
        method reads them from the cached listing, or, with ``recursive``, from storage.

        Args:
            query: The text to match against the name, the slug and the external id.
            limit: The maximum number of results, at least 1.
            category: When it is given, the search covers only this category. The category or its
                identifier.
            recursive: Whether to include the items of the category's descendants. It has an
                effect only with ``category``.
            enabled: ``True`` (the default) enabled only, ``False`` disabled only, ``None`` all.
            fuzzy: Whether to add approximate matching to the exact, prefix and substring matching.

        Returns:
            The matching items, ranked by descending score, empty when nothing matches.

        Raises:
            TaxomeshValidationError: If ``limit`` is less than 1.
            TaxomeshCategoryNotFoundError: If ``category`` is given and names a category that is
                not stored, or the implicit root.
            TaxomeshItemNotFoundError: If a category link in ``category`` names an item that is not
                stored, as :meth:`list` raises. The method raises it only when the query is not
                blank and ``category`` is given without ``recursive``. The recursive form skips
                such a category link.
            TypeError: If ``query`` is not a ``str``, ``limit`` not an ``int``, ``category``
                neither a ``Category`` nor a ``UUID``, or ``enabled`` neither a ``bool`` nor ``None``.
        """
        _require_text("query", query)
        _require_enabled(enabled)
        category_id = None if category is None else category_id_of(category)
        _require_limit(limit)
        if not query.strip():
            # Nothing to match, but the filter still names a category: a filter that names no
            # stored category raises here, as it does for any other query.
            if category_id is not None:
                self._service.categories[category_id]
            return ()

        if category_id is None:
            corpus = self._corpus.held_or(lambda: [candidate_of(row) for row in self._all()])
            pool = [candidate for candidate in corpus if _selects(enabled, candidate.obj)]
        else:
            rows = self._load_item_candidates(category_id=category_id, recursive=recursive, enabled=enabled)
            pool = [candidate_of(row) for row in rows]
        return score_corpus(normalize(query), pool, fuzzy=fuzzy, limit=limit)

    def _subtree(self, category_id: UUID) -> builtins.list[UUID]:
        """Return the identifiers of this category and of its descendants, depth-first, in one storage read."""
        children: dict[UUID, list[UUID]] = {}
        for parent_link in self._repo.list_category_parent_links():
            children.setdefault(parent_link.parent_category_id, []).append(parent_link.category_id)
        # The same traversal as a graph limited by ``root``, not a second one: so there is one
        # answer about cycles and one about order.
        return collect_subtree(category_id, children)

    def _ordered_subtree_item_ids(self, category_id: UUID) -> builtins.list[UUID]:
        """Return the identifiers of the items in this category or in a descendant, each once.

        This method is the part that two recursive item reads share: this collection's full listing
        and the candidate loader of :meth:`search`. The two do different things with a category link
        whose item is not stored, so each caller reads the rows itself. The traversal, the
        category link read and the order are here, so there is one of each.

        The order is the subtree's depth-first order, then ``sort_index`` in each category. An item
        in several categories keeps the position of its first category link. The repository's
        own order would put ``category_id`` first, so the answer would depend on which category got
        the lower identifier.

        The method makes two storage reads at any depth: the parent links, then the category links.

        Args:
            category_id: The category to descend from. The caller checks it: whether it is stored,
                and whether the caller may descend from it.

        Returns:
            The item identifiers, in listing order.
        """
        subtree = self._subtree(category_id)
        item_category_links: dict[UUID, list[ItemCategoryLink]] = {}
        for item_category_link in self._repo.list_item_category_links(category_ids=subtree):
            item_category_links.setdefault(item_category_link.category_id, []).append(item_category_link)
        # ``dict.fromkeys`` keeps the insertion order, so each item keeps its first category link.
        return list(
            dict.fromkeys(
                found.item_id
                for cid in subtree
                for found in sorted(item_category_links.get(cid, []), key=lambda lnk: lnk.sort_index)
            )
        )

    def _load_item_candidates(
        self,
        *,
        category_id: UUID,
        recursive: bool,
        enabled: bool | None = True,
    ) -> Sequence[Item]:
        """Return the item candidates that a search limited to a category ranks.

        A search with no category reads its held corpus instead, so the caller always gives a
        category here.

        Args:
            category_id: The category that the search is limited to.
            recursive: When it is ``True``, include the items of every descendant category, each
                item once.
            enabled: ``True`` (the default) enabled only, ``False`` disabled only, ``None`` all.
                The recursive form gives the filter to the repository. The other form reads the
                cached listing for that ``enabled`` value.

        Returns:
            The items, each once.
        """
        if not recursive:
            # The listing checks that the category is stored.
            return self._listing(category_id, False, None, enabled)

        # Recursive: the items of category_id and of every descendant. The category is checked
        # first, so an identifier that names no stored category fails before the traversal.
        self._service.categories[category_id]
        matched_ids = self._ordered_subtree_item_ids(category_id)
        # Unlike ``list``, an identifier that names no stored item is SKIPPED and does not raise:
        # these are search candidates, and one category link of an item that is not stored must not
        # take every result from the caller.
        item_map = self._repo.get_many_items_by_id(matched_ids, enabled=enabled)
        return [item_map[item_id] for item_id in matched_ids if item_id in item_map]

    def create(
        self,
        name: str,
        *,
        slug: str = "",
        external_id: ExternalId = DEFAULT_ITEM_EXTERNAL_ID,
        # Any: metadata is the caller's own JSON — arbitrary keys, heterogeneous values.
        metadata: dict[str, Any] | None = None,
    ) -> Item:
        """Create an item.

        Args:
            name: The name of the item.
            slug: An optional slug: a text key for URLs, unique among items.
            external_id: The optional external id, the key of your record. It is unique among
                items when it is given. It is text, an integer or a UUID. The method stores the
                string form, so the value read back is a string even when the caller gave an
                ``int`` or a ``UUID``. Values with the same string form name the same row.
            metadata: Optional data of your own, stored with the item.

        Returns:
            The new ``Item``.

        Raises:
            TaxomeshDuplicateSlugError: If another item already has the slug.
            TaxomeshDuplicateExternalIdError: If another item already has the external id.
            TaxomeshValidationError: If the model refuses a value, such as a name over its maximum
                length, or ``metadata`` is not plain JSON. Plain JSON is a mapping whose keys are
                text. Its values are text, finite numbers, booleans, ``None``, lists or tuples, and
                such dicts. taxomesh takes a tuple as a list, and a ``StrEnum`` or ``IntEnum``
                member as its value. For another ``Enum``, pass ``.value``.
            TypeError: If an argument is of a type the model does not take, or ``external_id`` is
                not text, an integer, a UUID or ``None``.
        """
        _require_plain_json(metadata)
        now = datetime.now(tz=UTC)
        with _as_validation_error():
            item = Item(
                name=name,
                slug=slug,
                external_id=normalise_external_id(external_id),
                metadata=metadata if metadata is not None else {},
                created_at=now,
                updated_at=now,
            )
        with self._atomic(then=self._corpus.invalidate):
            self._require_free_slug(item.slug)
            stored = self._repo.save_item(item)
        return stored

    def update(
        self,
        item: ItemRef,
        *,
        name: str | UnsetType = UNSET,
        slug: str | UnsetType = UNSET,
        external_id: ExternalId | UnsetType = UNSET,
        enabled: bool | UnsetType = UNSET,
        # Any: metadata is the caller's own JSON — arbitrary keys, heterogeneous values.
        metadata: dict[str, Any] | UnsetType = UNSET,
        expected_version: int | None = None,
    ) -> Item:
        """Update an item, and keep every field that the call does not give.

        Every field defaults to ``UNSET``, which keeps it as it is, and any other value replaces
        it. ``None`` clears ``external_id``, the one nullable field, and the method refuses it for
        the others.

        The repository replaces the row with a new one, which this method returns. A row that a
        caller already holds keeps the values it was read with.

        Every check comes before the save: the slug and the external id against storage, and each
        new value against the model. The read, the checks and the save run in one ``atomic()``
        block, so no write of another block comes between them. The save checks the external id
        again, for what this check cannot see. That is a write made outside a block, or another
        stored item that already has the external id that this item keeps. A refused update stores
        nothing.

        Args:
            item: The item to update, or its identifier. The method reads only the identifier: the
                update applies to the stored row.
            name: The new name.
            slug: The new slug. ``""`` clears it.
            external_id: The new external id: text, an integer or a UUID, stored as its string
                form. ``None`` clears it.
            enabled: The new enabled state.
            metadata: The new metadata. It replaces the stored dict. The method does not merge
                the two.
            expected_version: The ``version`` of the row that the caller read. When it is given,
                the repository makes the update only if the stored row is still at that version.
                The repository compares and writes in one step. ``None`` (the default) makes no
                comparison.

        Returns:
            The updated ``Item`` as stored, its version one higher than the row it replaced.

        Raises:
            TaxomeshItemNotFoundError: If no item with this identifier is stored.
            TaxomeshDuplicateSlugError: If another item already has the new slug.
            TaxomeshDuplicateExternalIdError: If another item already has the new external id, or
                the one that this item keeps.
            TaxomeshValidationError: If the model refuses a new value, such as a name over its
                maximum length, ``metadata`` is not plain JSON, or ``expected_version`` is below 0.
            TaxomeshVersionConflictError: If ``expected_version`` is given and the stored row is
                no longer at it.
            TypeError: If ``item`` is neither an ``Item`` nor a ``UUID``, or a field other than
                ``external_id`` is ``None``. Also if a new value is of a type the model does not
                take, or ``expected_version`` is neither an ``int`` nor ``None``.
        """
        item_id = item_id_of(item)
        _require_version(expected_version)
        changes = _given({"name": name, "slug": slug, "metadata": metadata, "enabled": enabled})
        _require_plain_json(metadata)
        with self._atomic(then=self._corpus.invalidate):
            stored_row = self._require_stored(item_id)
            normalised = None if external_id is UNSET else normalise_external_id(external_id)
            if external_id is not UNSET:
                changes["external_id"] = normalised
            changes["updated_at"] = datetime.now(tz=UTC)
            row = _changed(stored_row, changes)
            if slug is not UNSET:
                self._require_free_slug(row.slug, item_id)
            self._require_free_external_id(normalised, item_id)
            stored = self._repo.save_item(row, expected_version=expected_version)
        return stored

    def add_to_category(
        self, item: ItemRef, category: CategoryRef, *, sort_index: int | None = None
    ) -> ItemCategoryLink:
        """Add an item to a category. An item can be in several categories.

        The method is idempotent. A call that adds an item to a category where it already
        is stores no second category link. A given ``sort_index`` updates the position of that
        category link.

        With no ``sort_index``, a repository that has the optional member
        ``get_last_item_category_link``, such as ``DjangoRepository``, finds the last category link in
        storage. On any other repository, the method reads the category's category links to find the last
        one, so its cost grows with the number of items in the category. There, to load many items
        into one category, pass their positions.

        Args:
            item: The item to add, or its identifier.
            category: The category to add it to, or its identifier.
            sort_index: The position among the items of that category. ``None`` (the default)
                puts a new category link after the last item, and leaves a stored one where it is.

        Returns:
            The stored ``ItemCategoryLink``.

        Raises:
            TaxomeshItemNotFoundError: If the item is not stored.
            TaxomeshCategoryNotFoundError: If the category is not stored, or is the implicit root.
            TaxomeshValidationError: If ``sort_index`` is a value that the link refuses, such as
                text that is not a number.
            TypeError: If ``item`` is neither an ``Item`` nor a ``UUID``, or ``category`` neither a
                ``Category`` nor a ``UUID``. Also if ``sort_index`` is of a type the link does not
                take. The method refuses all three before it reads anything.
        """
        item_id = item_id_of(item)
        category_id = category_id_of(category)
        with _as_validation_error():
            link = ItemCategoryLink(
                item_id=item_id, category_id=category_id, sort_index=0 if sort_index is None else sort_index
            )
        with self._atomic():
            self._require_stored(item_id)
            self._service.categories._require_stored(category_id)
            if sort_index is None:
                position = _position_among(
                    self._item_category_links_to_follow(item_id, category_id),
                    stored=lambda lnk: lnk.item_id == item_id,
                )
                link = link.model_copy(update={"sort_index": position})
            self._repo.save_item_category_link(link)
        return link

    def _item_category_links_to_follow(self, item_id: UUID, category_id: UUID, /) -> Sequence[ItemCategoryLink]:
        """Return the category links of a category that decide where an item goes when it is given no position.

        They are the item's own category link there or, when it has none, the last one. On a repository
        that does not find the last category link in storage, they are all the category links of the category.
        """
        if not self._optional.get_last_item_category_link:
            return self._repo.list_item_category_links(category_ids=[category_id])
        own = self._repo.list_item_category_links(item_ids=[item_id], category_ids=[category_id])
        if own:
            return own
        last = self._optional.repository.get_last_item_category_link(category_id)
        return () if last is None else (last,)

    def remove_from_category(self, item: ItemRef, category: CategoryRef) -> None:
        """Remove an item from one category, and keep its other category links.

        A no-op when the item is not in that category.

        Args:
            item: The item to remove, or its identifier.
            category: The category to remove it from, or its identifier.

        Raises:
            TaxomeshItemNotFoundError: If the item is not stored.
            TaxomeshCategoryNotFoundError: If the category is not stored, or is the implicit root.
            TypeError: If ``item`` is neither an ``Item`` nor a ``UUID``, or ``category`` neither a
                ``Category`` nor a ``UUID``.
        """
        item_id = item_id_of(item)
        category_id = category_id_of(category)
        with self._atomic():
            self._require_stored(item_id)
            self._service.categories._require_stored(category_id)
            self._repo.delete_item_category_link(item_id, category_id)

    def move(
        self,
        item: ItemRef,
        *,
        from_category: CategoryRef,
        to_category: CategoryRef,
        before: ItemRef | None = None,
    ) -> ItemCategoryLink:
        """Move an item from one category to another.

        The caller gives each item and category as itself or as its identifier. Every check comes
        before the first write, so a refused move changes nothing.

        Args:
            item: The item to move.
            from_category: The category that it leaves.
            to_category: The category that it joins.
            before: The item to put it before: an item in ``to_category``, other than the
                item that moves. When it is ``None``, the item goes last.

        Returns:
            The ``ItemCategoryLink`` in the new category.

        Raises:
            TaxomeshItemNotFoundError: If the item, or a given ``before``, is not stored.
            TaxomeshCategoryNotFoundError: If either category is not stored, or is the implicit root.
            TaxomeshValidationError: If ``before`` is the item that moves, or an item that is not
                in ``to_category``.
            TaxomeshRepositoryError: If storage fails while writing the move.
            TypeError: If one of them is neither a row of its kind nor a ``UUID``.
        """
        item_id = item_id_of(item)
        from_category_id = category_id_of(from_category)
        to_category_id = category_id_of(to_category)
        before_id = None if before is None else item_id_of(before)

        with self._atomic():
            self._require_stored(item_id)
            self._service.categories._require_stored(from_category_id)
            self._service.categories._require_stored(to_category_id)

            existing_siblings = sorted(
                [
                    lnk
                    for lnk in self._repo.list_item_category_links(category_ids=[to_category_id])
                    if lnk.item_id != item_id
                ],
                key=lambda lnk: lnk.sort_index,
            )

            if before_id is None:
                insert_pos = len(existing_siblings)
            else:
                insert_pos = self._position_before(before_id, item_id, to_category_id, existing_siblings)

            new_link = ItemCategoryLink(item_id=item_id, category_id=to_category_id, sort_index=insert_pos)
            existing_siblings.insert(insert_pos, new_link)

            self._repo.delete_item_category_link(item_id, from_category_id)
            self._save_item_category_links(
                [lnk.model_copy(update={"sort_index": i}) for i, lnk in enumerate(existing_siblings)]
            )

        return new_link

    def _save_item_category_links(self, links: Sequence[ItemCategoryLink]) -> None:
        """Store these category links: in one write when the repository takes a batch, one at a time otherwise.

        The caller calls it inside its block. With no link, the method does not call the repository.
        """
        if not self._optional.save_item_category_links:
            for link in links:
                self._repo.save_item_category_link(link)
        elif links:
            self._optional.repository.save_item_category_links(links)

    def _position_before(
        self, before_id: UUID, item_id: UUID, category_id: UUID, siblings: Sequence[ItemCategoryLink]
    ) -> int:
        """Return the position of ``before`` among the category links of the category that an item joins.

        A category link names only a stored item, so a ``before`` among the siblings costs no read. The
        method reads only a refused ``before``, to choose its error: not-found when no item is
        stored with its identifier, a validation error otherwise.

        Args:
            before_id: The item that the moving item goes before.
            item_id: The item that moves.
            category_id: The category that it joins.
            siblings: The category links of that category, the moving item's own left out, in order.

        Returns:
            The index of the category link of ``before`` in ``siblings``.

        Raises:
            TaxomeshValidationError: If ``before`` is the item that moves, or is not in the
                category.
            TaxomeshItemNotFoundError: If ``before`` names no stored item.
        """
        if before_id == item_id:
            raise TaxomeshValidationError(f"Item {item_id} cannot go before itself")
        for position, link in enumerate(siblings):
            if link.item_id == before_id:
                return position
        self._require_stored(before_id)
        raise TaxomeshValidationError(f"before names item {before_id}, which is not in category {category_id}")

    def reorder(self, category: CategoryRef, items: Sequence[ItemRef]) -> None:
        """Set the order of a category's items.

        Args:
            category: The category whose items get the order, or its identifier.
            items: The items in that category, in the new order, each the item or its
                identifier. An item left out keeps its position.

        Raises:
            TaxomeshCategoryNotFoundError: If the category is not stored, or is the implicit root.
            TaxomeshValidationError: If ``items`` names an item twice, as the item or as its
                identifier. The method checks that before it reads storage. Also if an item is not
                in that category.
            TaxomeshRepositoryError: If storage fails while writing the order.
            TypeError: If ``category`` is neither a ``Category`` nor a ``UUID``, or an item neither
                an ``Item`` nor a ``UUID``. Also if ``items`` is not a sequence: a set, a mapping or
                an iterator.
        """
        category_id = category_id_of(category)
        _require_sequence("items", items)
        item_ids = [item_id_of(item) for item in items]
        _require_no_repeat("Item", item_ids)
        with self._atomic():
            self._service.categories._require_stored(category_id)
            stored = self._repo.list_item_category_links(item_ids=set(item_ids), category_ids=[category_id])
            existing = {lnk.item_id: lnk for lnk in stored}
            for uid in item_ids:
                if uid not in existing:
                    raise TaxomeshValidationError(f"Item {uid} is not in category {category_id}")
            self._save_item_category_links(
                [existing[uid].model_copy(update={"sort_index": i}) for i, uid in enumerate(item_ids)]
            )

    def add_tag(self, item: ItemRef, tag: TagRef) -> ItemTagLink:
        """Tag an item. Idempotent.

        Args:
            item: The item to tag, or its identifier: **the item comes first**.
            tag: The tag to add, or its identifier.

        Returns:
            The tag link. When the item already has the tag, the method returns the same link, and
            the repository writes nothing again.

        Raises:
            TaxomeshTagNotFoundError: If the tag is not stored. The method checks the tag first.
                So a call with the two identifiers in the wrong order raises this error, and does
                not link the wrong pair.
            TaxomeshItemNotFoundError: If the item is not stored.
            TypeError: If ``item`` is neither an ``Item`` nor a ``UUID``, or ``tag`` neither a
                ``Tag`` nor a ``UUID``.
        """
        link = ItemTagLink(item_id=item_id_of(item), tag_id=tag_id_of(tag))
        with self._atomic():
            self._service.tags._require_stored(link.tag_id)
            self._require_stored(link.item_id)
            self._repo.save_item_tag_link(link)
        return link

    def remove_tag(self, item: ItemRef, tag: TagRef) -> None:
        """Remove a tag from an item. Idempotent.

        Args:
            item: The item that loses the tag, or its identifier: **the item comes first**.
            tag: The tag to remove, or its identifier.

        Raises:
            TaxomeshTagNotFoundError: If the tag is not stored. The method checks the tag first, as
                in :meth:`add_tag`.
            TaxomeshItemNotFoundError: If the item is not stored.
            TypeError: If ``item`` is neither an ``Item`` nor a ``UUID``, or ``tag`` neither a
                ``Tag`` nor a ``UUID``.
        """
        item_id = item_id_of(item)
        tag_id = tag_id_of(tag)
        with self._atomic():
            self._service.tags._require_stored(tag_id)
            self._require_stored(item_id)
            self._repo.delete_item_tag_link(item_id, tag_id)

    def add_relation(
        self,
        source: ItemRef,
        target: ItemRef,
        relation_type: str,
        *,
        sort_index: int | None = None,
        # Any: metadata is the caller's own JSON — arbitrary keys, heterogeneous values.
        metadata: dict[str, Any] | UnsetType = UNSET,
    ) -> ItemRelationLink:
        """Relate one item to another, in one direction.

        A call that relates the same source, target and relation type again does not add a second
        relation. It updates the stored one: a given ``sort_index`` replaces its position, and a
        given ``metadata`` replaces its metadata. What the call leaves out stays as it is stored.

        Args:
            source: The item that the relation goes from, or its identifier.
            target: The item that the relation goes to, or its identifier.
            relation_type: The caller's own name for the kind of relation, such as
                ``"related_to"``. taxomesh stores it stripped and lowercased, and gives it no
                meaning.
            sort_index: The position among the relations of that source, of every type. ``None``
                (the default) puts a new relation after the last one, and leaves a stored one where
                it is.
            metadata: Data of your own, stored with the relation. ``UNSET`` (the default) gives a
                new relation no metadata, and leaves the metadata of a stored one as it is. A
                mapping replaces the stored metadata, and ``{}`` clears it.

        Returns:
            The new or updated ``ItemRelationLink``.

        Raises:
            TaxomeshItemNotFoundError: If either item is not stored.
            TaxomeshInvalidRelationError: If the relation is invalid, such as an item related to itself
                or a blank relation type.
            TaxomeshValidationError: If the model refuses another value, such as a relation type
                over its maximum length, or ``metadata`` is not plain JSON.
            TypeError: If ``source`` or ``target`` is neither an ``Item`` nor a ``UUID``, or
                ``metadata`` is ``None``. Also if another argument is of a type the link does not
                take, such as a relation type that is not text. The method refuses each before it
                reads anything.
        """
        source_item_id = item_id_of(source)
        target_item_id = item_id_of(target)
        _given({"metadata": metadata})  # refuses None, as update does
        _require_plain_json(metadata)
        with _as_validation_error():
            link = ItemRelationLink(
                source_item_id=source_item_id,
                target_item_id=target_item_id,
                relation_type=relation_type,
                sort_index=0 if sort_index is None else sort_index,
                metadata={} if metadata is UNSET else metadata,
            )
        with self._atomic():
            self._require_stored(source_item_id)
            self._require_stored(target_item_id)
            if sort_index is None or metadata is UNSET:
                # What the call leaves out comes from the stored relation, read inside the block.
                kind = link.relation_type
                siblings = self._repo.list_item_relation_links([source_item_id])
                stored = next(
                    (lnk for lnk in siblings if lnk.target_item_id == target_item_id and lnk.relation_type == kind),
                    None,
                )
                kept: dict[str, object] = {}
                if sort_index is None:
                    kept["sort_index"] = _position_among(siblings) if stored is None else stored.sort_index
                if metadata is UNSET and stored is not None:
                    kept["metadata"] = stored.metadata
                link = link.model_copy(update=kept)
            self._repo.save_item_relation_link(link)
        return link

    def remove_relation(self, source: ItemRef, target: ItemRef, relation_type: str) -> None:
        """Remove one directed relation between two items.

        A no-op when that relation is not stored.

        Args:
            source: The item that the relation goes from, or its identifier.
            target: The item that the relation goes to, or its identifier.
            relation_type: The type of the relation to remove. The method ignores case and
                surrounding whitespace.

        Raises:
            TaxomeshItemNotFoundError: If either item is not stored.
            TypeError: If ``source`` or ``target`` is neither an ``Item`` nor a ``UUID``, or
                ``relation_type`` is not a ``str``.
        """
        source_item_id = item_id_of(source)
        target_item_id = item_id_of(target)
        _require_text("relation_type", relation_type)
        normalised = normalise_relation_type(relation_type)
        with self._atomic():
            if self._repo.delete_item_relation_link(source_item_id, target_item_id, normalised):
                return
            # A stored link names only stored items, so the two items are looked up only when no
            # link was deleted.
            for item_id in (source_item_id, target_item_id):
                self._require_stored(item_id)

    def list_relation_links(
        self,
        item: ItemRef,
        *,
        relation_types: str | Collection[str] | None = None,
        direction: Direction | Literal["outgoing", "incoming", "both"] = "outgoing",
    ) -> Sequence[ItemRelationLink]:
        """Return the relations of an item: the links themselves, not the items at their other end.

        Args:
            item: The item whose relations to return, or its identifier.
            relation_types: When it is given, only the relations of this type or of these types.
                The method ignores case and surrounding whitespace. ``None`` or an empty collection
                means every type.
            direction: ``"outgoing"`` (the default) where the item is the source, ``"incoming"``
                where it is the target, ``"both"`` for either, each link at most once. A relation
                stored in both directions is two links, so ``"both"`` returns both. The method
                takes a :class:`~taxomesh.domain.types.Direction` member as its value.

        Returns:
            The matching relations, empty when there are none.

        Raises:
            TaxomeshItemNotFoundError: If the item is not stored.
            TaxomeshValidationError: If ``direction`` is text naming no direction.
            TypeError: If ``item`` is neither an ``Item`` nor a ``UUID``, a relation type is not a
                ``str``, or ``direction`` is not text.
        """
        return self._relations(
            item_id_of(item), _normalise_relation_types(relation_types), _direction(direction).value
        )

    @memoize
    def _relations(
        self,
        item_id: UUID,
        relation_types: tuple[str, ...] | None,
        direction: Literal["outgoing", "incoming", "both"],
        /,
    ) -> Sequence[ItemRelationLink]:
        """The cached read behind :meth:`list_relation_links`, keyed by the normalized arguments.

        A stored link names only stored items. So the method looks up the item only when the read
        returns no link, and through the cache of single items.

        Raises:
            TaxomeshItemNotFoundError: If the item is not stored.
        """
        # The port groups the relations of an item by relation type. This listing is by sort index.
        found = self._repo.list_item_relation_links([item_id], relation_types=relation_types, direction=direction)
        links = tuple(sorted(found, key=_by_sort_index))
        if not links:
            self[item_id]
        return links

    def list_related_items(
        self,
        item: ItemRef,
        *,
        relation_types: str | Collection[str] | None = None,
        direction: Direction | Literal["outgoing", "incoming", "both"] = "outgoing",
        enabled: bool | None = True,
    ) -> Sequence[Item]:
        """Return the items on the other end of an item's relations.

        The method reads the related items in one batch and filters them by ``enabled``, as a
        listing does. It skips a relation whose other end is not stored, with a ``WARNING`` that
        names that end as absent. No state of a related row makes this method raise.

        Args:
            item: The item whose related items to return, or its identifier.
            relation_types: When it is given, only the relations of this type or of these types.
                The method ignores case and surrounding whitespace. ``None`` or an empty collection
                means every type.
            direction: ``"outgoing"`` (the default) returns the targets, ``"incoming"`` the
                sources, ``"both"`` the other end of every link of the item. The method takes a
                :class:`~taxomesh.domain.types.Direction` member as its value.
            enabled: ``True`` (the default) enabled related items only, ``False`` disabled only,
                ``None`` all. The state of the queried item has no effect.

        Returns:
            The related items in link order, empty when there are none.

        Raises:
            TaxomeshItemNotFoundError: If the item is not stored.
            TaxomeshValidationError: If ``direction`` is text naming no direction.
            TypeError: If ``item`` is neither an ``Item`` nor a ``UUID``, or a relation type is not
                a ``str``. Also if ``direction`` is not text, or ``enabled`` is neither a ``bool``
                nor ``None``.
        """
        _require_enabled(enabled)
        return self._related(
            item_id_of(item), _normalise_relation_types(relation_types), _direction(direction).value, enabled
        )

    @memoize
    def _related(
        self,
        item_id: UUID,
        relation_types: tuple[str, ...] | None,
        direction: Literal["outgoing", "incoming", "both"],
        enabled: bool | None,
        /,
    ) -> Sequence[Item]:
        """The cached read behind :meth:`list_related_items`, keyed by the normalized arguments."""
        links = self._relations(item_id, relation_types, direction)
        if not links:
            return ()
        # The other end of each link, whether that end is the link's target, and the link's type.
        # In "both", the other end is the end that is not the queried item.
        far: list[tuple[UUID, bool, str]] = []
        for lnk in links:
            is_target = lnk.source_item_id == item_id if direction == "both" else direction == "outgoing"
            far.append((lnk.target_item_id if is_target else lnk.source_item_id, is_target, lnk.relation_type))
        # Read in ONE batch, with no filter, and with the queried item, so that a warning can name
        # it: a disabled row must stay different from a row that is not stored.
        item_map = self._repo.get_many_items_by_id({end for end, _, _ in far} | {item_id}, enabled=None)
        result: list[Item] = []
        for related_id, is_target, relation_type in far:
            found = item_map.get(related_id)
            if found is None:
                _log_absent_end("list_related_items", item_map, item_id, related_id, relation_type, is_target)
            elif _selects(enabled, found):
                result.append(found)
        return tuple(result)

    def get_many_related_items(
        self,
        items: ItemRef | Collection[ItemRef],
        /,
        *,
        relation_types: str | Collection[str] | None = None,
        direction: Direction | Literal["outgoing", "incoming", "both"] = "outgoing",
        enabled: bool | None = True,
    ) -> Mapping[UUID, RelatedItems]:
        """Return the related items for many items at once, in two repository calls.

        The method makes one batch read of the links and one batch read of the items, in every
        direction and for any number of identifiers. It never makes one read for each item. It
        filters the related items by ``enabled``, as a listing does. It skips a relation whose
        other end is not stored, with a ``WARNING`` that names that end as absent. No state of a
        related row makes this method raise. On Django, a call with more keys than the database
        takes in one query runs as several queries.

        Args:
            items: The queried item or its identifier, or a collection of them. The order and the
                duplicates have no effect.
            relation_types: When it is given, only the relations of this type or of these types.
                The method ignores case and surrounding whitespace. ``None`` or an empty collection
                means every type.
            direction: ``"outgoing"`` (the default) returns the items that these relate to,
                ``"incoming"`` the items that relate to these, ``"both"`` the two together. The
                method takes a :class:`~taxomesh.domain.types.Direction` member as its value.
            enabled: ``True`` (the default) enabled related items only, ``False`` disabled only,
                ``None`` all. The state of the queried items has no effect.

        Returns:
            A mapping of queried item identifier to its :class:`RelatedItems`. The mapping leaves
            out a queried item with no related item to return. It leaves out a queried item that is
            not stored too: these are keys asked about, not subjects. In one relation type,
            ``"outgoing"`` items are ordered by ``(sort_index, target identifier)``, ``"incoming"``
            items by ``(sort_index, source identifier)``, and ``"both"`` lists first the items that
            the outgoing links give.

        Raises:
            TaxomeshValidationError: If ``direction`` is text naming no direction.
            TypeError: If ``items`` is neither one item nor a collection, or a queried item is
                neither an ``Item`` nor a ``UUID``. Also if a relation type is not a ``str``,
                ``direction`` is not text, or ``enabled`` is neither a ``bool`` nor ``None``. The
                method refuses each even when the call asks about no item.

        Example::

            found = service.items.get_many_related_items([item_a])
            found[item_a.item_id].list_items_by_relation_type("related_to")  # (item_b,)

        Note:
            Calls share one cache entry when they differ only in these respects:

            - the order of the identifiers, and the duplicates
            - an item or its identifier
            - one value or a collection that holds it
            - the case and the whitespace of a relation type

            ``direction`` and ``enabled`` are part of the key. The mapping is a new dict on every
            call. Each ``by_type`` is read-only and new on every call, and each group is a tuple of
            frozen rows. So a change that one caller makes reaches no other call.
        """
        _require_enabled(enabled)
        normalised_types = _normalise_relation_types(relation_types)
        direction_value: Literal["outgoing", "incoming", "both"] = _direction(direction).value
        keys = (items,) if isinstance(items, (Item, UUID)) else items
        _require_collection("items", keys)
        unique_ids = frozenset(item_id_of(item) for item in keys)
        if not unique_ids:
            return {}
        found = self._fetch_related(
            unique_ids,
            relation_types=normalised_types,
            enabled=enabled,
            direction=direction_value,
        )
        return {item_id: RelatedItems(item_id=item_id, by_type=dict(by_type)) for item_id, by_type in found.items()}

    @memoize
    def _fetch_related(
        self,
        item_ids: frozenset[UUID],
        *,
        relation_types: tuple[str, ...] | None,
        enabled: bool | None,
        direction: Literal["outgoing", "incoming", "both"],
    ) -> dict[UUID, dict[str, tuple[Item, ...]]]:
        """The cached read behind :meth:`get_many_related_items`, keyed by the normalized arguments.

        The method reads every direction with **one** batch read of the links
        (:meth:`list_item_relation_links`) and one batch read of the items. That is two
        repository calls in all, ``"both"`` included. Each link gives one :class:`_End` for each
        queried end that it has. For ``"both"``, the method sorts the ends again. So each group
        lists first the items that the outgoing links give, then those that the incoming links give.
        """
        links = self._repo.list_item_relation_links(item_ids, direction=direction, relation_types=relation_types)
        if not links:
            return {}
        ends: list[_End] = []
        needed_ids: set[UUID] = set()
        # One loop for every direction. The check that an end is a queried item tells the two
        # cases of "both" apart: a link can match at either end or at both. For "outgoing" and
        # "incoming", the repository already filtered the links, so the check is always true.
        for link in links:
            if direction in ("outgoing", "both") and link.source_item_id in item_ids:
                ends.append(_End(link.source_item_id, link.target_item_id, link.relation_type, link.sort_index, True))
                needed_ids.update((link.source_item_id, link.target_item_id))
            if direction in ("incoming", "both") and link.target_item_id in item_ids:
                ends.append(_End(link.target_item_id, link.source_item_id, link.relation_type, link.sort_index, False))
                needed_ids.update((link.target_item_id, link.source_item_id))
        if direction == "both":
            # One read returns the links of both directions in one order. Sort again, so that each
            # (queried, relation_type) lists the items of the outgoing links before those of the
            # incoming links.
            ends.sort(key=lambda e: (e.queried, e.relation_type, not e.related_is_target, e.sort_index, e.related))
        # With no filter, so a disabled row stays different from a row that is not stored.
        item_map: Mapping[UUID, Item] = self._repo.get_many_items_by_id(needed_ids, enabled=None)
        result: dict[UUID, dict[str, list[Item]]] = {}
        for end in ends:
            found = item_map.get(end.related)
            if found is None:
                _log_absent_end(
                    "get_many_related_items",
                    item_map,
                    end.queried,
                    end.related,
                    end.relation_type,
                    end.related_is_target,
                )
            elif _selects(enabled, found):
                result.setdefault(end.queried, {}).setdefault(end.relation_type, []).append(found)
        return {key: {kind: tuple(group) for kind, group in groups.items()} for key, groups in result.items()}


class _End(NamedTuple):
    """One relation link, seen from the queried item at one of its ends.

    Attributes:
        queried: The identifier of the queried item, which the result groups the related item under.
        related: The identifier of the item at the other end, whose row the read returns.
        relation_type: The type of the link.
        sort_index: The position of the link among the relations of its source.
        related_is_target: Whether ``related`` is the link's target.
    """

    queried: UUID
    related: UUID
    relation_type: str
    sort_index: int
    related_is_target: bool


def _normalise_relation_types(relation_types: str | Collection[str] | None) -> tuple[str, ...] | None:
    """Strip each type and put it in lowercase, as ``add_relation`` stores it, and make one sorted, hashable key.

    One string is one type. ``None`` and an empty collection both mean every type, and both come
    back as ``None``. ``""`` is one type, which no relation has.

    Raises:
        TypeError: If ``relation_types`` is neither a string nor a collection, or a type in it is
            not a ``str``.
    """
    if relation_types is None:
        return None
    if isinstance(relation_types, str):
        return (normalise_relation_type(relation_types),)
    _require_collection("relation_types", relation_types)
    types = tuple(relation_types)
    for relation_type in types:
        if not isinstance(relation_type, str):
            raise TypeError(f"relation_types must hold only str values, not {type(relation_type).__name__}")
    return tuple(sorted({normalise_relation_type(t) for t in types})) or None


def _by_sort_index(link: ItemRelationLink, /) -> tuple[int, UUID, UUID]:
    """Return the key that orders the relations of one item: the sort index, then the two ends."""
    return link.sort_index, link.source_item_id, link.target_item_id


def _direction(direction: object, /) -> Direction:
    """Return the direction a relation read was given: a :class:`Direction` or its text.

    Raises:
        TypeError: If ``direction`` is not text.
        TaxomeshValidationError: If it is text naming no direction.
    """
    if not isinstance(direction, str):
        raise TypeError(f"direction must be a Direction or its text, not {type(direction).__name__}")
    try:
        return Direction(direction)
    except ValueError:
        names = ", ".join(repr(member.value) for member in Direction)
        raise TaxomeshValidationError(f"direction must be one of {names}, not {direction!r}") from None


def _log_absent_end(
    read: str,
    item_map: Mapping[UUID, Item],
    present_id: UUID,
    absent_id: UUID,
    relation_type: str,
    absent_is_target: bool,
) -> None:
    """Log the WARNING for a relation that a read skips because its other end is not stored.

    *present_id* is the queried end, and *absent_id* the end that names no stored item. The roles
    come from the link itself, source or target, so the message is correct in every direction.
    """
    if not logger.isEnabledFor(logging.WARNING):
        return
    present_role = "source" if absent_is_target else "target"
    absent_role = "target" if absent_is_target else "source"
    present_item = item_map.get(present_id)
    present_repr = f"<absent {present_role} item {present_id}>" if present_item is None else str(present_item)
    logger.warning(
        f"{read}: relation skipped, its {absent_role} item %s is absent — {present_role}: %s, relation_type: %r",
        absent_id,
        present_repr,
        relation_type,
    )
