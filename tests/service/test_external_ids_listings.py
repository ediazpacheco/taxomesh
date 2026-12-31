"""A listing given ``external_ids`` lists the rows of those keys, in the order of the keys.

The listing holds the rows whose external id is one of the keys and that ``enabled`` keeps, in the
order of the keys, each once. A page is that listing sliced. Each listing is compared with a
reference built from ``get_many_by_external_id``, on every backend. The checks of the arguments
read no storage.
"""

from collections.abc import Callable, Iterator, Sequence
from dataclasses import dataclass
from typing import Any, Final
from uuid import UUID, uuid4

import pytest

from taxomesh import (
    Category,
    ExternalId,
    Item,
    TaxomeshCategoryNotFoundError,
    TaxomeshItemNotFoundError,
    TaxomeshService,
    TaxomeshValidationError,
)
from taxomesh.domain.types import normalise_external_id
from tests.service.conftest import CountedService

# The external id of one stored row, given as a UUID.
KEY_UUID: Final = UUID("6ba7b810-9dad-11d1-80b4-00c04fd430c8")

# Each key sequence of the grid, by name: absent keys, repeats, mixed forms of one key, None
# elements, blanks, the empty sequence, and other kinds of sequence.
KEY_SEQUENCES: Final[dict[str, Sequence[ExternalId]]] = {
    "order": ["d", "a", "c", "b"],
    "absent": ["zz", "a", "yy", "d"],
    "repeats": ["a", "b", "a"],
    "forms": [42, "42", KEY_UUID, str(KEY_UUID)],
    "none": [None, "b", None, "a"],
    "blanks": [" a", "a", ""],
    "empty": [],
    "only-none": [None],
    "tuple": ("d", "a", "c", "b"),
    "range": range(40, 45),
}

# The external id that the implicit root holds in the category tests: no listing returns the root.
ROOT_KEY: Final = "root-key"

# The key sequences of the category grid: those of the items, and one with the key of the implicit root.
CATEGORY_KEY_SEQUENCES: Final[dict[str, Sequence[ExternalId]]] = {**KEY_SEQUENCES, "root": [ROOT_KEY, "a", ROOT_KEY]}

# The values that ``external_ids`` refuses with TypeError, as not a sequence of external ids.
NOT_A_SEQUENCE: Final[dict[str, Callable[[], object]]] = {
    "str": lambda: "abc",
    "bytes": lambda: b"ab",
    "bytearray": lambda: bytearray(b"ab"),
    "memoryview": lambda: memoryview(b"ab"),
    "set": lambda: {"a"},
    "frozenset": lambda: frozenset({"a"}),
    "dict": lambda: {"a": 1},
    "iterator": lambda: iter(["a"]),
    "generator": lambda: (key for key in ["a"]),
    "int": lambda: 42,
    "uuid": lambda: KEY_UUID,
}


# Any: these calls pass what the annotations refuse, as an untyped caller can.
def untyped(value: object) -> Any:
    """Return ``value`` typed as anything, so a call can pass what its annotation refuses."""
    return value


@dataclass(frozen=True)
class Stored[R: (Item, Category)]:
    """The rows of the grid, by external id as stored."""

    rows: dict[str, R]


def _items(svc: TaxomeshService) -> Stored[Item]:
    """Store items with the external ids of the grid. ``"c"`` is disabled, and one item has no external id."""
    rows: dict[str, Item] = {}
    for key in ("a", "b", "c", "d", 42, KEY_UUID, " a", ""):
        item = svc.items.create(f"item {key!r}", external_id=key)
        rows[str(key)] = item
    rows["c"] = svc.items.update(rows["c"], enabled=False)
    svc.items.create("no external id")
    return Stored(rows)


def _categories(svc: TaxomeshService) -> Stored[Category]:
    """Store categories with the external ids of the grid, and give the implicit root the external id ``ROOT_KEY``.

    The root's external id is written through the repository, since no member of the service
    writes the implicit root, and the service's cache is cleared after it.
    """
    rows: dict[str, Category] = {}
    for key in ("a", "b", "c", "d", 42, KEY_UUID, " a", ""):
        rows[str(key)] = svc.categories.create(f"category {key!r}", external_id=key)
    rows["c"] = svc.categories.update(rows["c"], enabled=False)
    svc.categories.create("no external id")
    root = svc.repository.find_category_by_id(svc._root_id)
    assert root is not None
    svc.repository.save_category(root.model_copy(update={"external_id": ROOT_KEY}))
    svc._cache.clear()
    return Stored(rows)


def _ordered_keys(keys: Sequence[ExternalId]) -> list[str]:
    """Each key's stored form, ``None`` left out, each key once at its first place."""
    return list(dict.fromkeys(text for text in map(normalise_external_id, keys) if text is not None))


def _reference(svc: TaxomeshService, keys: Sequence[ExternalId], enabled: bool | None) -> tuple[Item, ...]:
    """The listing, built in Python from ``get_many_by_external_id`` with no filter."""
    ordered = _ordered_keys(keys)
    found = svc.items.get_many_by_external_id(ordered, enabled=None)
    return tuple(found[key] for key in ordered if key in found and (enabled is None or found[key].enabled == enabled))


def _category_reference(
    svc: TaxomeshService, keys: Sequence[ExternalId], enabled: bool | None
) -> tuple[Category, ...]:
    """The category listing, built in Python from ``get_many_by_external_id`` with no filter."""
    ordered = _ordered_keys(keys)
    found = svc.categories.get_many_by_external_id(ordered, enabled=None)
    return tuple(found[key] for key in ordered if key in found and (enabled is None or found[key].enabled == enabled))


def _check_pages(listing: Callable[..., Sequence[object]], reference: Sequence[object]) -> None:
    """Assert that the listing is the reference as a tuple, and that each page of the grid is the reference sliced."""
    full = listing()
    assert isinstance(full, tuple)
    assert full == tuple(reference)
    for offset in _offsets(len(reference)):
        for limit in (None, 1, 2, len(reference) + 5):
            expected = reference[offset:] if limit is None else reference[offset : offset + limit]
            assert listing(limit=limit, offset=offset) == tuple(expected), (offset, limit)


def _offsets(length: int) -> Iterator[int]:
    """The offsets of the grid of pages: the start, one in, the last row, the end and one past it."""
    yield from sorted({offset for offset in (0, 1, length - 1, length, length + 1) if offset >= 0})


class TestItemsInTheOrderOfTheKeys:
    """``items.list(external_ids=…)`` against the reference, on every backend."""

    @pytest.mark.parametrize("enabled", [True, False, None], ids=["true", "false", "none"])
    @pytest.mark.parametrize("name", KEY_SEQUENCES)
    def test_the_listing_and_each_page_are_the_reference(
        self, service: TaxomeshService, name: str, enabled: bool | None
    ) -> None:
        _items(service)
        keys = KEY_SEQUENCES[name]
        _check_pages(
            lambda **page: service.items.list(external_ids=keys, enabled=enabled, **page),
            _reference(service, keys, enabled),
        )

    def test_the_pages_of_a_walk_join_into_the_listing(self, service: TaxomeshService) -> None:
        _items(service)
        keys: list[ExternalId] = ["d", "zz", "a", "b", "c", 42, KEY_UUID, " a", "", "a"]
        walked: list[Item] = []
        offset = 0
        while page := service.items.list(external_ids=keys, enabled=None, limit=2, offset=offset):
            walked.extend(page)
            offset += 2
        assert tuple(walked) == service.items.list(external_ids=keys, enabled=None)

    def test_a_disabled_key_is_left_out_and_the_rest_keep_their_order(self, service: TaxomeshService) -> None:
        stored = _items(service)
        listing = service.items.list(external_ids=["d", "a", "c", "b"])
        assert listing == (stored.rows["d"], stored.rows["a"], stored.rows["b"])

    def test_no_external_ids_is_the_listing_without_them(self, service: TaxomeshService) -> None:
        _items(service)
        assert service.items.list(external_ids=None) == service.items.list()
        assert service.items.list(external_ids=None, enabled=None, limit=3) == service.items.list(
            enabled=None, limit=3
        )


class TestItemRefusals:
    """``items.list`` refuses a value of ``external_ids``, and the combinations, before any storage read."""

    @pytest.mark.parametrize("name", NOT_A_SEQUENCE)
    def test_a_value_that_is_not_a_sequence_of_external_ids(self, service: TaxomeshService, name: str) -> None:
        value = NOT_A_SEQUENCE[name]()
        message = f"^external_ids must be a sequence of external ids, not {type(value).__name__}$"
        with pytest.raises(TypeError, match=message):
            service.items.list(external_ids=untyped(value))

    @pytest.mark.parametrize("element", [1.5, True, object()], ids=["float", "bool", "object"])
    def test_an_element_that_is_not_an_external_id(self, service: TaxomeshService, element: object) -> None:
        with pytest.raises(TypeError, match="^An external id is text, an integer or a UUID, not "):
            service.items.list(external_ids=untyped(["a", element]))

    @pytest.mark.parametrize(
        ("filters", "first"),
        [
            ({"category": uuid4()}, "category"),
            ({"recursive": True}, "recursive"),
            ({"tag": uuid4()}, "tag"),
            ({"category": uuid4(), "recursive": True}, "category"),
            ({"category": uuid4(), "tag": uuid4()}, "category"),
            ({"recursive": True, "tag": uuid4()}, "recursive"),
            ({"category": uuid4(), "recursive": True, "tag": uuid4()}, "category"),
        ],
        ids=["category", "recursive", "tag", "category-recursive", "category-tag", "recursive-tag", "all"],
    )
    def test_a_combination_names_the_first_other_filter(
        self, service: TaxomeshService, filters: dict[str, object], first: str
    ) -> None:
        with pytest.raises(TaxomeshValidationError, match=f"^Pass external_ids without {first}$"):
            service.items.list(external_ids=["a"], **untyped(filters))

    def test_recursive_false_is_no_combination(self, service: TaxomeshService) -> None:
        stored = _items(service)
        assert service.items.list(external_ids=["a"], recursive=False) == (stored.rows["a"],)

    @pytest.mark.parametrize(
        ("arguments", "error", "message"),
        [
            ({"enabled": "yes", "external_ids": "abc"}, TypeError, "^enabled must be"),
            ({"limit": 0, "external_ids": "abc"}, TaxomeshValidationError, "^limit must be"),
            ({"external_ids": "abc", "category": "x"}, TypeError, "^external_ids must be"),
            ({"external_ids": ["a"], "category": "x"}, TypeError, "^Expected a Category or a UUID"),
        ],
        ids=["enabled-first", "page-second", "external-ids-third", "filters-before-the-combination"],
    )
    def test_the_order_of_the_checks(
        self, service: TaxomeshService, arguments: dict[str, object], error: type[Exception], message: str
    ) -> None:
        with pytest.raises(error, match=message):
            service.items.list(**untyped(arguments))

    def test_a_refused_call_reads_nothing(self, counting_service: CountedService) -> None:
        svc = counting_service.service
        _items(svc)
        refused: list[tuple[dict[str, object], str]] = [
            ({"external_ids": "abc"}, "^external_ids must be"),
            ({"external_ids": ["a", 1.5]}, "^An external id is"),
            ({"external_ids": ["a"], "category": uuid4()}, "^Pass external_ids without category$"),
            ({"external_ids": ["a"], "recursive": True}, "^Pass external_ids without recursive$"),
            ({"external_ids": ["a"], "tag": uuid4()}, "^Pass external_ids without tag$"),
            ({"external_ids": ["a"], "enabled": "yes"}, "^enabled must be"),
            ({"external_ids": ["a"], "limit": 0}, "^limit must be"),
        ]
        for arguments, message in refused:
            counting_service.cold()
            with pytest.raises((TypeError, TaxomeshValidationError), match=message):
                svc.items.list(**untyped(arguments))
            assert counting_service.reads.total == 0, arguments


class TestCategoriesInTheOrderOfTheKeys:
    """``categories.list(external_ids=…)`` against the reference, on every backend."""

    @pytest.mark.parametrize("enabled", [True, False, None], ids=["true", "false", "none"])
    @pytest.mark.parametrize("name", CATEGORY_KEY_SEQUENCES)
    def test_the_listing_and_each_page_are_the_reference(
        self, service: TaxomeshService, name: str, enabled: bool | None
    ) -> None:
        _categories(service)
        keys = CATEGORY_KEY_SEQUENCES[name]
        _check_pages(
            lambda **page: service.categories.list(external_ids=keys, enabled=enabled, **page),
            _category_reference(service, keys, enabled),
        )

    def test_a_disabled_key_is_left_out_and_the_rest_keep_their_order(self, service: TaxomeshService) -> None:
        stored = _categories(service)
        listing = service.categories.list(external_ids=["d", "a", "c", "b"])
        assert listing == (stored.rows["d"], stored.rows["a"], stored.rows["b"])

    def test_the_key_of_the_implicit_root_is_left_out(self, service: TaxomeshService) -> None:
        stored = _categories(service)
        for enabled in (True, False, None):
            listing = service.categories.list(external_ids=[ROOT_KEY, "a"], enabled=enabled)
            assert listing == ((stored.rows["a"],) if enabled is not False else ())

    def test_no_external_ids_is_the_listing_without_them(self, service: TaxomeshService) -> None:
        _categories(service)
        assert service.categories.list(external_ids=None) == service.categories.list()


class TestCategoryRefusals:
    """``categories.list`` refuses a value of ``external_ids``, and the combinations, before any storage read."""

    @pytest.mark.parametrize("name", NOT_A_SEQUENCE)
    def test_a_value_that_is_not_a_sequence_of_external_ids(self, service: TaxomeshService, name: str) -> None:
        value = NOT_A_SEQUENCE[name]()
        message = f"^external_ids must be a sequence of external ids, not {type(value).__name__}$"
        with pytest.raises(TypeError, match=message):
            service.categories.list(external_ids=untyped(value))

    @pytest.mark.parametrize("element", [1.5, True, object()], ids=["float", "bool", "object"])
    def test_an_element_that_is_not_an_external_id(self, service: TaxomeshService, element: object) -> None:
        with pytest.raises(TypeError, match="^An external id is text, an integer or a UUID, not "):
            service.categories.list(external_ids=untyped(["a", element]))

    @pytest.mark.parametrize(
        ("filters", "first"),
        [
            ({"parent": uuid4()}, "parent"),
            ({"item": uuid4()}, "item"),
            ({"parent": uuid4(), "item": uuid4()}, "parent"),
        ],
        ids=["parent", "item", "both"],
    )
    def test_a_combination_names_the_first_other_filter(
        self, service: TaxomeshService, filters: dict[str, object], first: str
    ) -> None:
        with pytest.raises(TaxomeshValidationError, match=f"^Pass external_ids without {first}$"):
            service.categories.list(external_ids=["a"], **untyped(filters))

    @pytest.mark.parametrize(
        ("arguments", "error", "message"),
        [
            ({"enabled": "yes", "external_ids": "abc"}, TypeError, "^enabled must be"),
            ({"limit": 0, "external_ids": "abc"}, TaxomeshValidationError, "^limit must be"),
            ({"external_ids": "abc", "parent": "x"}, TypeError, "^external_ids must be"),
            ({"external_ids": ["a"], "parent": "x"}, TypeError, "^Expected a Category or a UUID"),
            ({"external_ids": ["a"], "item": "x"}, TypeError, "^Expected an Item or a UUID"),
        ],
        ids=["enabled-first", "page-second", "external-ids-third", "parent-before-the-combination", "item-too"],
    )
    def test_the_order_of_the_checks(
        self, service: TaxomeshService, arguments: dict[str, object], error: type[Exception], message: str
    ) -> None:
        with pytest.raises(error, match=message):
            service.categories.list(**untyped(arguments))

    def test_a_refused_call_reads_nothing(self, counting_service: CountedService) -> None:
        svc = counting_service.service
        _categories(svc)
        refused: list[tuple[dict[str, object], str]] = [
            ({"external_ids": "abc"}, "^external_ids must be"),
            ({"external_ids": ["a", 1.5]}, "^An external id is"),
            ({"external_ids": ["a"], "parent": uuid4()}, "^Pass external_ids without parent$"),
            ({"external_ids": ["a"], "item": uuid4()}, "^Pass external_ids without item$"),
            ({"external_ids": ["a"], "enabled": "yes"}, "^enabled must be"),
            ({"external_ids": ["a"], "limit": 0}, "^limit must be"),
        ]
        for arguments, message in refused:
            counting_service.cold()
            with pytest.raises((TypeError, TaxomeshValidationError), match=message):
                svc.categories.list(**untyped(arguments))
            assert counting_service.reads.total == 0, arguments


class TestAnotherService:
    """A listing given ``external_ids`` agrees with its count when another service writes to the same store."""

    def test_an_item_page_reads_its_rows_from_storage(self, service: TaxomeshService) -> None:
        """A row that this service cached while disabled, and that another service enabled, is in the page."""
        other = TaxomeshService(service.repository)
        item = service.items.update(service.items.create("k1", external_id="k1"), enabled=False)
        service.items.get_many([item])
        other.items.update(item, enabled=True)

        assert service.items.count(external_ids=["k1"]) == 1
        assert [i.item_id for i in service.items.list(external_ids=["k1"], strict=True)] == [item.item_id]

    def test_strict_raises_for_a_row_that_the_page_leaves_out(self, service: TaxomeshService) -> None:
        """A category row that the per-row cache holds as disabled, and that another service enabled, raises."""
        other = TaxomeshService(service.repository)
        category = service.categories.update(service.categories.create("c1", external_id="c1"), enabled=False)
        service.categories[category]
        other.categories.update(category, enabled=True)

        assert service.categories.count(external_ids=["c1"]) == 1
        with pytest.raises(TaxomeshCategoryNotFoundError, match="^Enabled category not found: external id 'c1'$"):
            service.categories.list(external_ids=["c1"], strict=True)
        with pytest.raises(TaxomeshCategoryNotFoundError, match="^Enabled category not found: external id 'c1'$"):
            service.categories.list(external_ids=["c1"], strict=True, limit=1)

    def test_strict_raises_for_an_item_disabled_after_the_identifiers_were_read(
        self, service: TaxomeshService
    ) -> None:
        """The identifiers come from the cache and the rows from storage: a row that fails ``enabled`` raises."""
        other = TaxomeshService(service.repository)
        item = service.items.create("k1", external_id="k1")
        assert service.items.list(external_ids=["k1"]) == (item,)
        other.items.update(item, enabled=False)

        assert service.items.list(external_ids=["k1"]) == ()
        with pytest.raises(TaxomeshItemNotFoundError, match="^Enabled item not found: external id 'k1'$"):
            service.items.list(external_ids=["k1"], strict=True)

    def test_a_row_that_another_service_deleted_is_left_out(self, service: TaxomeshService) -> None:
        """A key whose row another service deleted after the read of the identifiers is a miss: left out, or raises."""
        other = TaxomeshService(service.repository)
        gone = service.items.create("k1", external_id="k1")
        kept = service.items.create("k2", external_id="k2")
        assert service.items.list(external_ids=["k1", "k2"]) == (gone, kept)
        del other.items[gone]

        assert service.items.list(external_ids=["k1", "k2"]) == (kept,)
        with pytest.raises(TaxomeshItemNotFoundError, match="^Enabled item not found: external id 'k1'$"):
            service.items.list(external_ids=["k1", "k2"], strict=True)

    def test_a_category_that_another_service_deleted_is_left_out(self, service: TaxomeshService) -> None:
        other = TaxomeshService(service.repository)
        gone = service.categories.create("c1", external_id="c1")
        kept = service.categories.create("c2", external_id="c2")
        assert service.categories.list(external_ids=["c1", "c2"], limit=2) == (gone, kept)
        del other.categories[gone]
        service.categories._lookup.clear_cache()

        assert service.categories.list(external_ids=["c1", "c2"], limit=2) == (kept,)
        with pytest.raises(TaxomeshCategoryNotFoundError, match="^Enabled category not found: external id 'c1'$"):
            service.categories.list(external_ids=["c1", "c2"], strict=True, limit=2)
