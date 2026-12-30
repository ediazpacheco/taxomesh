"""``count(...)`` is ``len(list(...))`` for the same arguments, and raises what ``list`` raises.

``items.count`` and ``categories.count`` take the arguments of their ``list`` except ``limit`` and
``offset``, with the same defaults. Every test runs on the four backends of the ``service`` fixture.
"""

from collections.abc import Callable
from typing import Any
from uuid import uuid4

import pytest

from taxomesh import TaxomeshCountRepositoryBase, TaxomeshItemIdsRepositoryBase, TaxomeshService
from tests.service.conftest import CountedService
from tests.service.test_external_ids_listings import CATEGORY_KEY_SEQUENCES, KEY_SEQUENCES, _categories, _items
from tests.service.test_list_pages import FORMS, Form, _store

ENABLED: tuple[bool | None, ...] = (True, False, None)


# Any: these calls pass what the annotations refuse, as an untyped caller can.
def untyped(value: object) -> Any:
    """Return ``value`` typed as anything, so a call can pass what its annotation refuses."""
    return value


def _raised(member: Callable[..., object], arguments: dict[str, object]) -> tuple[type[BaseException], str]:
    """Return the type and the message of the error that ``member(**arguments)`` raises."""
    with pytest.raises(Exception) as caught:
        member(**arguments)
    return type(caught.value), str(caught.value)


class TestCountIsTheLengthOfTheListing:
    """``count`` against ``len(list(...))``, for every form of the listing and every ``enabled``."""

    @pytest.mark.parametrize("enabled", ENABLED, ids=["true", "false", "none"])
    @pytest.mark.parametrize("form", FORMS, ids=lambda form: form.name)
    def test_each_form(self, service: TaxomeshService, form: Form, enabled: bool | None) -> None:
        filters = form.filters(_store(service))
        collection = service.items if form.collection == "items" else service.categories

        counted = collection.count(**untyped(filters), enabled=enabled)

        assert type(counted) is int
        assert counted == len(collection.list(**untyped(filters), enabled=enabled))

    @pytest.mark.parametrize("enabled", ENABLED, ids=["true", "false", "none"])
    @pytest.mark.parametrize("name", KEY_SEQUENCES)
    def test_items_given_external_ids(self, service: TaxomeshService, name: str, enabled: bool | None) -> None:
        _items(service)
        keys = KEY_SEQUENCES[name]
        assert service.items.count(external_ids=keys, enabled=enabled) == len(
            service.items.list(external_ids=keys, enabled=enabled)
        )

    @pytest.mark.parametrize("enabled", ENABLED, ids=["true", "false", "none"])
    @pytest.mark.parametrize("name", CATEGORY_KEY_SEQUENCES)
    def test_categories_given_external_ids(self, service: TaxomeshService, name: str, enabled: bool | None) -> None:
        _categories(service)
        keys = CATEGORY_KEY_SEQUENCES[name]
        assert service.categories.count(external_ids=keys, enabled=enabled) == len(
            service.categories.list(external_ids=keys, enabled=enabled)
        )

    def test_every_row_is_the_length_of_the_collection(self, service: TaxomeshService) -> None:
        _store(service)
        assert service.items.count(enabled=None) == len(service.items)
        assert service.categories.count(enabled=None) == len(service.categories)

    def test_no_key_counts_zero(self, service: TaxomeshService) -> None:
        _items(service)
        assert service.items.count(external_ids=[]) == 0


class TestCountRaisesWhatListRaises:
    """A wrong address and a refused combination raise from ``count`` the error of ``list``."""

    def test_the_same_error(self, service: TaxomeshService) -> None:
        store = _store(service)
        wrong: list[tuple[str, dict[str, object]]] = [
            ("items", {"category": uuid4()}),
            ("items", {"tag": uuid4()}),
            ("items", {"external_ids": ["a"], "category": store.top}),
            ("categories", {"parent": uuid4()}),
            ("categories", {"item": uuid4()}),
            ("categories", {"parent": service._root_id}),
            ("categories", {"parent": store.top, "item": store.multi}),
            ("categories", {"external_ids": ["a"], "parent": store.top}),
            ("categories", {"external_ids": ["a"], "item": store.multi}),
        ]
        for collection_name, arguments in wrong:
            collection = getattr(service, collection_name)
            listed = _raised(collection.list, arguments)
            counted = _raised(collection.count, arguments)
            assert counted == listed, (collection_name, arguments)
            assert not issubclass(counted[0], TypeError), (collection_name, arguments)

    @pytest.mark.parametrize("page", [{"limit": 1}, {"offset": 0}], ids=["limit", "offset"])
    def test_count_takes_no_page(self, service: TaxomeshService, page: dict[str, int]) -> None:
        with pytest.raises(TypeError, match="unexpected keyword argument"):
            service.items.count(**untyped(page))
        with pytest.raises(TypeError, match="unexpected keyword argument"):
            service.categories.count(**untyped(page))


class TestTheReadsOfACount:
    """A count reads the listing only on a backend that does not count, and never twice what the cache holds."""

    @pytest.mark.parametrize("form", FORMS, ids=lambda form: form.name)
    def test_a_backend_that_counts_lists_no_row(self, counting_service: CountedService, form: Form) -> None:
        svc, reads = counting_service.service, counting_service.reads
        filters = form.filters(_store(svc))
        collection = svc.items if form.collection == "items" else svc.categories
        recursive = "category" in filters and "recursive" in filters
        in_storage = isinstance(reads, TaxomeshItemIdsRepositoryBase if recursive else TaxomeshCountRepositoryBase)

        counting_service.cold()
        collection.count(**untyped(filters))

        listed = [name for name in reads.calls if name in {"list_items", "list_categories", "map_items_by_id"}]
        assert (not listed) or not in_storage, reads.calls
        counted = reads.count_of(f"count_{form.collection}") + reads.count_of("list_placed_item_ids")
        assert counted == int(in_storage)

    @pytest.mark.parametrize("form", FORMS, ids=lambda form: form.name)
    def test_the_count_of_a_held_listing_reads_nothing(self, counting_service: CountedService, form: Form) -> None:
        svc = counting_service.service
        filters = form.filters(_store(svc))
        collection = svc.items if form.collection == "items" else svc.categories
        listed = collection.list(**untyped(filters))

        counting_service.reads.reset()
        assert collection.count(**untyped(filters)) == len(listed)
        assert counting_service.reads.total == 0

    @pytest.mark.parametrize("form", FORMS, ids=lambda form: form.name)
    def test_a_count_is_cached_until_a_write(self, counting_service: CountedService, form: Form) -> None:
        svc = counting_service.service
        filters = form.filters(_store(svc))
        collection = svc.items if form.collection == "items" else svc.categories
        counting_service.cold()
        first = collection.count(**untyped(filters))
        counting_service.reads.reset()
        assert collection.count(**untyped(filters)) == first
        assert counting_service.reads.total == 0

        svc.items.create("A write clears the cache")
        counting_service.reads.reset()
        assert collection.count(**untyped(filters)) == len(collection.list(**untyped(filters)))
        assert counting_service.reads.total > 0

    def test_a_recursive_count_and_a_recursive_page_share_a_read(self, counting_service: CountedService) -> None:
        svc, reads = counting_service.service, counting_service.reads
        top = _store(svc).top
        counting_service.cold()

        counted = svc.items.count(category=top, recursive=True)
        page = svc.items.list(category=top, recursive=True, limit=3)

        assert (counted, len(page)) == (len(svc.items.list(category=top, recursive=True)), 3)
        assert reads.count_of("list_placed_item_ids") == int(isinstance(reads, TaxomeshItemIdsRepositoryBase))

    def test_len_reads_storage_on_every_call(self, counting_service: CountedService) -> None:
        svc, reads = counting_service.service, counting_service.reads
        _store(svc)
        for collection, count, listing in (
            (svc.items, "count_items", "list_items"),
            (svc.categories, "count_categories", "list_categories"),
            (svc.tags, "count_tags", "list_tags"),
        ):
            reads.reset()
            assert len({len(collection) for _ in range(2)}) == 1
            assert reads.calls == [count if isinstance(reads, TaxomeshCountRepositoryBase) else listing] * 2
