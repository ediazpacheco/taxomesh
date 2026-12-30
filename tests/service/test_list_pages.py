"""A page of a listing is the listing that the same call returns without ``limit`` and ``offset``, sliced.

``svc.items.list`` and ``svc.categories.list`` take ``limit`` and ``offset``. The filters,
``enabled`` and the order apply first, and then the cut: ``full[offset:offset + limit]``, or
``full[offset:]`` with no limit. A page past the end is an empty tuple. The checks of ``limit`` and
``offset`` run before any storage read, and a wrong address raises as it does without a page.

Every test runs on the four backends of the ``service`` and ``counting_service`` fixtures.
"""

import re
from collections.abc import Callable, Sequence
from dataclasses import dataclass
from typing import Any
from unittest.mock import patch
from uuid import uuid4

import pytest

from taxomesh import (
    Category,
    Item,
    Tag,
    TaxomeshCategoryNotFoundError,
    TaxomeshItemNotFoundError,
    TaxomeshService,
    TaxomeshTagNotFoundError,
    TaxomeshValidationError,
)
from taxomesh.ports.repository import TaxomeshItemIdsRepositoryBase, TaxomeshPagedRepositoryBase
from taxomesh.utils.memoize import ReadCache
from tests.service.conftest import CountedService

# Offsets and limits beyond what any table holds, and beyond what SQL stores as a 64-bit integer.
HUGE: tuple[int, ...] = (2**63, 2**70)

ENABLED: tuple[bool | None, ...] = (True, False, None)

Listing = Callable[..., Sequence[object]]


# Any: these calls pass what the annotations refuse, as an untyped caller can.
def untyped(value: object) -> Any:
    """Return ``value`` typed as anything, so a call can pass what its annotation refuses."""
    return value


@dataclass(frozen=True, slots=True)
class Store:
    """The rows that the listings below read."""

    top: Category
    left: Category
    right: Category
    shared: Category
    empty: Category
    off: Category
    twice: Item
    multi: Item
    hot: Tag
    cold: Tag


def _store(svc: TaxomeshService) -> Store:
    """Store a taxonomy with ties, two paths to one category, a repeated item and disabled rows.

    - ``left`` and ``right`` are under ``top`` at the same sort index, and ``off``, a disabled
      category, is under it too.
    - ``shared`` is under both ``left`` and ``right``: the subtree of ``top`` reaches it twice.
    - Eight items are placed in ``top``, at sort indexes that tie in pairs; one of them is
      disabled. Three items share a name, and the names mix upper and lower case.
    - ``twice`` is placed in ``left`` and in ``shared``, so the recursive listing meets it twice.
    - ``multi`` is placed in five categories, two of them at the same sort index.
    - ``hot`` tags items inside and outside ``top``; ``cold`` tags no item.
    """
    top = svc.categories.create("Top")
    left = svc.categories.create("Left")
    right = svc.categories.create("Right")
    shared = svc.categories.create("Shared")
    empty = svc.categories.create("Empty")
    off = svc.categories.create("Off")
    svc.categories.add_parent(left, top, sort_index=0)
    svc.categories.add_parent(right, top, sort_index=0)
    svc.categories.add_parent(off, top, sort_index=1)
    svc.categories.add_parent(shared, left)
    svc.categories.add_parent(shared, right)
    svc.categories.update(off, enabled=False)

    names = ("apple", "Banana", "Same", "Same", "cherry", "Date", "elder", "Fig", "grape", "Honeydew", "Same", "kiwi")
    items = [svc.items.create(name) for name in names]
    svc.items.update(items[5], enabled=False)
    for n, item in enumerate(items[:8]):
        svc.items.place_in(item, top, sort_index=n // 2)
    twice = items[8]
    svc.items.place_in(twice, left)
    svc.items.place_in(twice, shared)
    svc.items.place_in(items[9], shared)
    svc.items.place_in(items[0], right)

    multi = svc.items.create("Multi")
    for category, sort_index in ((top, 9), (left, 0), (right, 0), (shared, 2), (off, 1)):
        svc.items.place_in(multi, category, sort_index=sort_index)

    hot = svc.tags.create("hot")
    cold = svc.tags.create("cold")
    for item in (items[0], items[2], items[3], twice, items[11], multi):
        svc.items.tag(item, hot)
    return Store(
        top=top,
        left=left,
        right=right,
        shared=shared,
        empty=empty,
        off=off,
        twice=twice,
        multi=multi,
        hot=hot,
        cold=cold,
    )


@dataclass(frozen=True, slots=True)
class Form:
    """One listing: the collection whose ``list`` reads it, and its filters."""

    name: str
    collection: str
    filters: Callable[[Store], dict[str, object]]


FORMS: list[Form] = [
    Form("items", "items", lambda s: {}),
    Form("items-recursive-without-category", "items", lambda s: {"recursive": True}),
    Form("items-category", "items", lambda s: {"category": s.top}),
    Form("items-category-tag", "items", lambda s: {"category": s.top, "tag": s.hot}),
    Form("items-tag", "items", lambda s: {"tag": s.hot}),
    Form("items-tag-with-no-item", "items", lambda s: {"tag": s.cold}),
    Form("items-recursive", "items", lambda s: {"category": s.top, "recursive": True}),
    Form("items-recursive-tag", "items", lambda s: {"category": s.top, "recursive": True, "tag": s.hot}),
    Form("items-empty-category", "items", lambda s: {"category": s.empty}),
    Form("categories", "categories", lambda s: {}),
    Form("categories-parent", "categories", lambda s: {"parent": s.top}),
    Form("categories-parent-with-no-child", "categories", lambda s: {"parent": s.empty}),
    Form("categories-item", "categories", lambda s: {"item": s.multi}),
]


def _listing(svc: TaxomeshService, form: Form) -> Listing:
    """Return the ``list`` member that reads this form."""
    if form.collection == "items":
        return svc.items.list
    return svc.categories.list


def _offsets(size: int) -> list[int]:
    """The offsets of the grid: the start, inside, the last row, the end, past it, and huge values."""
    return sorted({0, 1, size // 2, max(size - 1, 0), size, size + 1, *HUGE})


def _limits(size: int) -> list[int | None]:
    """The limits of the grid: none, one row, a few rows, more rows than the listing, and huge values."""
    return [None, 1, 3, size + 5, *HUGE]


def _sliced(full: Sequence[object], offset: int, limit: int | None) -> Sequence[object]:
    """Return the page that the rule gives."""
    return full[offset:] if limit is None else full[offset : offset + limit]


class TestThePageRule:
    """A page equals the full listing sliced, for every form, every ``enabled`` value and the grid."""

    @pytest.mark.parametrize("form", FORMS, ids=lambda form: form.name)
    def test_a_page_is_the_listing_sliced(self, service: TaxomeshService, form: Form) -> None:
        store = _store(service)
        listing = _listing(service, form)
        filters = form.filters(store)
        for enabled in ENABLED:
            full = listing(**filters, enabled=enabled)
            for offset in _offsets(len(full)):
                for limit in _limits(len(full)):
                    page = listing(**filters, enabled=enabled, limit=limit, offset=offset)
                    assert type(page) is tuple
                    assert page == _sliced(full, offset, limit), f"enabled={enabled}, offset={offset}, limit={limit}"

    @pytest.mark.parametrize("form", FORMS, ids=lambda form: form.name)
    def test_consecutive_pages_join_into_the_listing(self, service: TaxomeshService, form: Form) -> None:
        store = _store(service)
        listing = _listing(service, form)
        filters = form.filters(store)
        for enabled in ENABLED:
            joined: list[object] = []
            offset = 0
            while page := listing(**filters, enabled=enabled, limit=2, offset=offset):
                joined.extend(page)
                offset += 2
            assert tuple(joined) == listing(**filters, enabled=enabled), f"enabled={enabled}"

    def test_the_recursive_listing_removes_a_repeated_item_before_the_cut(self, service: TaxomeshService) -> None:
        store = _store(service)
        full = service.items.list(category=store.top, recursive=True)
        assert [item.item_id for item in full].count(store.twice.item_id) == 1
        pages = [service.items.list(category=store.top, recursive=True, limit=1, offset=n) for n in range(len(full))]
        assert [row for page in pages for row in page] == list(full)

    def test_the_implicit_root_takes_no_position(self, service: TaxomeshService) -> None:
        _store(service)
        assert service.categories.list(limit=1) == service.categories.list()[:1]
        assert service.categories.list(enabled=None, offset=1) == service.categories.list(enabled=None)[1:]


class TestTrueAndFalse:
    """``True`` and ``False`` are the integers 1 and 0, as for the search ``limit``."""

    def test_limit_true_is_one_row(self, service: TaxomeshService) -> None:
        store = _store(service)
        assert service.items.list(category=store.top, limit=True) == service.items.list(category=store.top)[:1]

    def test_offset_false_is_the_start_and_true_skips_one_row(self, service: TaxomeshService) -> None:
        store = _store(service)
        full = service.categories.list(parent=store.top)
        assert service.categories.list(parent=store.top, offset=False) == full
        assert service.categories.list(parent=store.top, offset=True) == full[1:]


WRONG_TYPES: list[tuple[dict[str, object], str]] = [
    ({"limit": 2.5}, "limit must be an int, not float"),
    ({"limit": "3"}, "limit must be an int, not str"),
    ({"offset": None}, "offset must be an int, not NoneType"),
    ({"offset": 1.0}, "offset must be an int, not float"),
    ({"offset": "0"}, "offset must be an int, not str"),
]

OUT_OF_RANGE: list[tuple[dict[str, object], str]] = [
    ({"limit": 0}, "limit must be ≥ 1, got 0"),
    ({"limit": -1}, "limit must be ≥ 1, got -1"),
    ({"limit": False}, "limit must be ≥ 1, got False"),
    ({"offset": -1}, "offset must be ≥ 0, got -1"),
]


def _filtered(svc: TaxomeshService, collection: str) -> tuple[Listing, dict[str, object]]:
    """Return a ``list`` member and a filter that names a stored entity, so the filter could be read."""
    category = svc.categories.create("Filter")
    if collection == "items":
        return svc.items.list, {"category": category}
    return svc.categories.list, {"parent": category}


class TestRefusedValues:
    """A refused ``limit`` or ``offset`` raises before any storage read, with the message's own form."""

    @pytest.mark.parametrize("collection", ["items", "categories"])
    @pytest.mark.parametrize(("page", "message"), WRONG_TYPES, ids=[message for _, message in WRONG_TYPES])
    def test_a_wrong_type_raises_type_error_and_reads_nothing(
        self, counting_service: CountedService, collection: str, page: dict[str, object], message: str
    ) -> None:
        listing, filters = _filtered(counting_service.service, collection)
        counting_service.cold()
        with pytest.raises(TypeError, match=f"^{re.escape(message)}$"):
            listing(**filters, **{key: untyped(value) for key, value in page.items()})
        assert counting_service.reads.total == 0

    @pytest.mark.parametrize("collection", ["items", "categories"])
    @pytest.mark.parametrize(("page", "message"), OUT_OF_RANGE, ids=[message for _, message in OUT_OF_RANGE])
    def test_a_value_out_of_range_raises_validation_error_and_reads_nothing(
        self, counting_service: CountedService, collection: str, page: dict[str, object], message: str
    ) -> None:
        listing, filters = _filtered(counting_service.service, collection)
        counting_service.cold()
        with pytest.raises(TaxomeshValidationError, match=f"^{re.escape(message)}$"):
            listing(**filters, **page)
        assert counting_service.reads.total == 0


class TestOrderOfChecks:
    """``enabled``, then ``limit``, then ``offset``, then the filters' types, then the filters' values."""

    @pytest.mark.parametrize("collection", ["items", "categories"])
    def test_enabled_is_checked_before_limit(self, service: TaxomeshService, collection: str) -> None:
        listing = service.items.list if collection == "items" else service.categories.list
        with pytest.raises(TypeError, match="^enabled must be"):
            listing(enabled=untyped("yes"), limit=0)

    @pytest.mark.parametrize("collection", ["items", "categories"])
    def test_limit_is_checked_before_offset(self, service: TaxomeshService, collection: str) -> None:
        listing = service.items.list if collection == "items" else service.categories.list
        with pytest.raises(TaxomeshValidationError, match="^limit must be"):
            listing(limit=0, offset=-1)

    def test_offset_is_checked_before_the_type_of_a_filter(self, service: TaxomeshService) -> None:
        with pytest.raises(TaxomeshValidationError, match="^offset must be"):
            service.items.list(category=untyped("Top"), offset=-1)
        with pytest.raises(TaxomeshValidationError, match="^offset must be"):
            service.categories.list(parent=untyped("Top"), offset=-1)

    def test_parent_and_item_together_are_refused_after_the_page_checks(self, service: TaxomeshService) -> None:
        store = _store(service)
        with pytest.raises(TaxomeshValidationError, match="^limit must be"):
            service.categories.list(parent=store.top, item=store.multi, limit=0)
        with pytest.raises(TaxomeshValidationError, match="^Pass parent or item, not both$"):
            service.categories.list(parent=store.top, item=store.multi, limit=1)


WRONG_ADDRESSES: list[tuple[str, Callable[[TaxomeshService], object], type[Exception]]] = [
    ("items-category", lambda svc: svc.items.list(category=uuid4(), offset=10**6), TaxomeshCategoryNotFoundError),
    (
        "items-recursive",
        lambda svc: svc.items.list(category=uuid4(), recursive=True, limit=1),
        TaxomeshCategoryNotFoundError,
    ),
    ("items-tag", lambda svc: svc.items.list(tag=uuid4(), limit=1), TaxomeshTagNotFoundError),
    (
        "items-category-before-tag",
        lambda svc: svc.items.list(category=uuid4(), tag=uuid4(), limit=1),
        TaxomeshCategoryNotFoundError,
    ),
    ("categories-parent", lambda svc: svc.categories.list(parent=uuid4(), limit=1), TaxomeshCategoryNotFoundError),
    ("categories-item", lambda svc: svc.categories.list(item=uuid4(), offset=5), TaxomeshItemNotFoundError),
    (
        "categories-implicit-root",
        lambda svc: svc.categories.list(parent=svc._root_id, limit=1),
        TaxomeshCategoryNotFoundError,
    ),
]


class TestWrongAddress:
    """A filter that names an entity that is not stored raises its not-found error, even for an empty page."""

    @pytest.mark.parametrize(
        ("call", "error"), [case[1:] for case in WRONG_ADDRESSES], ids=[c[0] for c in WRONG_ADDRESSES]
    )
    def test_a_wrong_address_raises_with_a_page(
        self, service: TaxomeshService, call: Callable[[TaxomeshService], object], error: type[Exception]
    ) -> None:
        _store(service)
        with pytest.raises(error):
            call(service)


class TestUnpagedCalls:
    """A call that omits ``limit`` and ``offset`` reads what it read before they existed."""

    @pytest.mark.parametrize("form", FORMS, ids=lambda form: form.name)
    def test_the_defaults_read_as_the_omitted_arguments(self, counting_service: CountedService, form: Form) -> None:
        svc = counting_service.service
        filters = form.filters(_store(svc))
        listing = _listing(svc, form)

        counting_service.cold()
        omitted = listing(**filters)
        reads_omitted = list(counting_service.reads.calls)
        counting_service.cold()
        defaults = listing(**filters, limit=None, offset=0)

        assert defaults == omitted
        assert counting_service.reads.calls == reads_omitted

    @pytest.mark.parametrize("form", FORMS, ids=lambda form: form.name)
    def test_the_same_page_twice_reads_nothing_the_second_time(
        self, counting_service: CountedService, form: Form
    ) -> None:
        svc = counting_service.service
        filters = form.filters(_store(svc))
        listing = _listing(svc, form)

        counting_service.cold()
        first = listing(**filters, limit=2, offset=1)
        counting_service.reads.reset()

        assert listing(**filters, limit=2, offset=1) == first
        if _has_extension(counting_service) and form.name in RECURSIVE_FORMS:
            assert counting_service.reads.calls == ["map_items_by_id"]  # the rows, never from the cache
        else:
            assert counting_service.reads.total == 0


# The listings whose order comes from storage, with the reads of one page through the extension:
# the page, after the check of each filter that the cache does not hold.
SQL_FORMS: dict[str, int] = {
    "items": 1,
    "items-recursive-without-category": 1,
    "items-category": 2,
    "items-category-tag": 3,
    "categories": 1,
    "categories-parent": 2,
    "categories-item": 2,
}

# The listings that every backend cuts from the full listing.
SLICED_FORMS: tuple[str, ...] = ("items-tag", "items-tag-with-no-item")

# The listings whose page is cut from identifiers that storage orders, with the reads of one page:
# the check of each filter, the parent links, the tag links, the identifiers and the page's rows.
RECURSIVE_FORMS: dict[str, list[str]] = {
    "items-recursive": ["find_category", "list_category_parent_links", "list_placed_item_ids", "map_items_by_id"],
    "items-recursive-tag": [
        "find_category",
        "find_tag",
        "list_item_tag_links",
        "list_category_parent_links",
        "list_placed_item_ids",
        "map_items_by_id",
    ],
}

PAGE_READS: tuple[str, ...] = ("list_items_page", "list_categories_page")

FULL_LISTING_READS: tuple[str, ...] = (
    "list_items",
    "list_categories",
    "list_item_parent_links",
    "list_category_parent_links",
    "list_item_tag_links",
    "map_items_by_id",
    "map_categories_by_id",
)


def _form(name: str) -> Form:
    return next(form for form in FORMS if form.name == name)


def _page_reads(counted: CountedService) -> int:
    return sum(counted.reads.count_of(name) for name in PAGE_READS)


def _has_extension(counted: CountedService) -> bool:
    """Whether the backend has the optional extensions of the port. The counter claims both or neither."""
    assert isinstance(counted.reads, TaxomeshItemIdsRepositoryBase) is isinstance(
        counted.reads, TaxomeshPagedRepositoryBase
    )
    return isinstance(counted.reads, TaxomeshPagedRepositoryBase)


class TestReadPath:
    """Which read each page makes: one page read through the extension, or the full listing."""

    @pytest.mark.parametrize(("name", "reads"), SQL_FORMS.items(), ids=list(SQL_FORMS))
    def test_a_page_of_a_listing_ordered_in_storage_reads_one_page(
        self, counting_service: CountedService, name: str, reads: int
    ) -> None:
        svc = counting_service.service
        form = _form(name)
        filters = form.filters(_store(svc))
        counting_service.cold()

        _listing(svc, form)(**filters, limit=2, offset=1)

        if _has_extension(counting_service):
            assert _page_reads(counting_service) == 1
            assert not [read for read in FULL_LISTING_READS if counting_service.reads.count_of(read)]
            assert counting_service.reads.total == reads, counting_service.reads.calls
        else:
            assert _page_reads(counting_service) == 0

    @pytest.mark.parametrize(("name", "reads"), RECURSIVE_FORMS.items(), ids=list(RECURSIVE_FORMS))
    def test_a_recursive_page_reads_the_identifiers_then_its_own_rows(
        self, counting_service: CountedService, name: str, reads: list[str]
    ) -> None:
        svc = counting_service.service
        form = _form(name)
        filters = form.filters(_store(svc))
        counting_service.cold()

        page = _listing(svc, form)(**filters, limit=2, offset=1)

        assert len(page) == 2
        if _has_extension(counting_service):
            assert counting_service.reads.calls == reads
            assert counting_service.reads.rows_of("map_items_by_id") == 2
        else:
            assert counting_service.reads.count_of("list_placed_item_ids") == 0
            assert counting_service.reads.rows_of("map_items_by_id") > 2

    def test_a_recursive_page_past_the_end_reads_no_row(self, counting_service: CountedService) -> None:
        svc = counting_service.service
        store = _store(svc)
        counting_service.cold()

        assert svc.items.list(category=store.top, recursive=True, offset=10**6) == ()

        if _has_extension(counting_service):
            assert counting_service.reads.count_of("map_items_by_id") == 0

    @pytest.mark.parametrize("name", [*SLICED_FORMS, *RECURSIVE_FORMS])
    def test_a_page_of_a_listing_ordered_by_the_service_reads_no_page(
        self, counting_service: CountedService, name: str
    ) -> None:
        svc = counting_service.service
        form = _form(name)
        filters = form.filters(_store(svc))
        counting_service.cold()

        _listing(svc, form)(**filters, limit=2, offset=1)

        assert _page_reads(counting_service) == 0

    @pytest.mark.parametrize("form", FORMS, ids=lambda form: form.name)
    def test_an_unpaged_call_reads_no_page(self, counting_service: CountedService, form: Form) -> None:
        svc = counting_service.service
        filters = form.filters(_store(svc))
        counting_service.cold()

        _listing(svc, form)(**filters)

        assert _page_reads(counting_service) == 0

    @pytest.mark.parametrize("form", FORMS, ids=lambda form: form.name)
    def test_a_second_page_reads_one_page_or_nothing(self, counting_service: CountedService, form: Form) -> None:
        svc = counting_service.service
        filters = form.filters(_store(svc))
        listing = _listing(svc, form)
        counting_service.cold()
        listing(**filters, limit=2, offset=0)
        counting_service.reads.reset()

        listing(**filters, limit=2, offset=2)

        if _has_extension(counting_service) and form.name in RECURSIVE_FORMS:
            assert counting_service.reads.calls == ["map_items_by_id"]  # the identifiers are in the cache
        elif _has_extension(counting_service) and form.name not in SLICED_FORMS:
            assert _page_reads(counting_service) == 1  # each page is a read of its own
        else:
            assert counting_service.reads.total == 0  # the full listing is in the cache


# The listings that hold at least one row in ``_store``.
NON_EMPTY_FORMS: list[Form] = [
    form
    for form in FORMS
    if form.name not in {"items-tag-with-no-item", "items-empty-category", "categories-parent-with-no-child"}
]


class TestPageLifetime:
    """A page is served for at most ``cache_ttl`` after the storage read that its rows come from.

    A page that is a slice of the full listing expires with that listing. So a page read from a
    listing cached before a write shows the write once the listing's lifetime ends, as the full
    listing does.
    """

    @pytest.mark.parametrize("form", NON_EMPTY_FORMS, ids=lambda form: form.name)
    def test_a_page_is_never_older_than_the_cache_lifetime(self, service: TaxomeshService, form: Form) -> None:
        clock = [0.0]
        with patch.object(ReadCache, "now", lambda _cache: clock[0]):
            filters = form.filters(_store(service))
            writer = TaxomeshService(service.repository)
            listing = _listing(service, form)
            service._cache.clear()

            first = listing(**filters)[0]  # t = 0: the full listing is read and cached
            clock[0] = 0.5
            if form.collection == "items":
                writer.items.update(untyped(first).item_id, name="zz renamed")
            else:
                writer.categories.update(untyped(first).category_id, name="zz renamed")
            clock[0] = 4.0
            listing(**filters, limit=1)  # t = 4: within the lifetime of the read at t = 0
            clock[0] = 6.0  # 6 s after the read at t = 0, with a lifetime of 5 s

            assert listing(**filters, limit=1) == listing(**filters)[:1]

    def test_a_recursive_page_is_never_older_than_the_identifiers_it_is_cut_from(
        self, service: TaxomeshService
    ) -> None:
        """A page read late in the lifetime of the identifiers does not start a lifetime of its own."""
        clock = [0.0]
        with patch.object(ReadCache, "now", lambda _cache: clock[0]):
            top = _store(service).top
            writer = TaxomeshService(service.repository)
            service._cache.clear()

            first = service.items.list(category=top, recursive=True, limit=1)[0]  # t = 0
            clock[0] = 4.0
            service.items.list(category=top, recursive=True, limit=1, offset=1)
            writer.items.remove_from(first, top)
            clock[0] = 6.0

            page = service.items.list(category=top, recursive=True, limit=1, offset=1)
            assert page == writer.items.list(category=top, recursive=True)[1:2]


class TestAnotherWriter:
    """A recursive page cut from cached identifiers leaves out a row that another writer changed since."""

    @pytest.mark.parametrize("change", ["delete", "disable"])
    def test_the_page_leaves_the_item_out(self, service: TaxomeshService, change: str) -> None:
        if not isinstance(service.repository, TaxomeshItemIdsRepositoryBase):
            pytest.skip("this backend serves the page from the cached listing")
        top = _store(service).top
        writer = TaxomeshService(service.repository)
        service._cache.clear()
        first, second, third = service.items.list(category=top, recursive=True, limit=3)
        if change == "delete":
            writer.items.delete(second)
        else:
            writer.items.update(second, enabled=False)

        assert service.items.list(category=top, recursive=True, limit=3) == (first, third)
