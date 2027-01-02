"""A listing given ``external_ids`` reads the identifiers once for each key sequence, then the rows of its page.

The identifiers of the keys come from one storage read, which the service caches for the key
sequence and ``enabled``. The rows of a page come from one more read, of at most the page's rows.
Each measurement starts cold, on every backend.
"""

from typing import Final

from taxomesh import TaxomeshService
from tests.service.conftest import CountedService

# The external ids of the stored items, in the order of their creation.
STORED: Final = [f"key-{n}" for n in range(6)]

# A key sequence in an order of its own, with an absent key.
KEYS: Final = ["key-4", "key-1", "absent", "key-5", "key-0", "key-3"]


def _store(svc: TaxomeshService) -> None:
    for key in STORED:
        svc.items.create(f"item {key}", external_id=key)


class TestItemReads:
    """The reads of ``items.list(external_ids=…)``."""

    def test_a_page_reads_the_identifiers_then_its_rows(self, counting_service: CountedService) -> None:
        svc, reads = counting_service.service, counting_service.reads
        _store(svc)
        counting_service.cold()

        page = svc.items.list(external_ids=KEYS, limit=2)

        assert [item.external_id for item in page] == ["key-4", "key-1"]
        assert reads.calls == ["get_many_item_ids_by_external_id", "get_many_items_by_id"]
        assert reads.rows_of("get_many_items_by_id") <= 2
        assert reads.count_of("get_many_items_by_external_id") == 0
        assert reads.count_of("list_items") == 0

    def test_another_page_of_the_same_keys_reads_only_its_rows(self, counting_service: CountedService) -> None:
        svc, reads = counting_service.service, counting_service.reads
        _store(svc)
        counting_service.cold()
        svc.items.list(external_ids=KEYS, limit=2)
        reads.reset()

        page = svc.items.list(external_ids=KEYS, limit=2, offset=2)

        assert [item.external_id for item in page] == ["key-5", "key-0"]
        assert reads.calls == ["get_many_items_by_id"]

    def test_the_same_page_again_reads_only_its_rows(self, counting_service: CountedService) -> None:
        """The identifiers come from the cache; the page's rows come from storage, so they agree with the count."""
        svc, reads = counting_service.service, counting_service.reads
        _store(svc)
        counting_service.cold()
        first = svc.items.list(external_ids=KEYS, limit=2)
        reads.reset()

        assert svc.items.list(external_ids=KEYS, limit=2) == first
        assert reads.calls == ["get_many_items_by_id"]

    def test_the_listing_without_a_page_reads_twice(self, counting_service: CountedService) -> None:
        svc, reads = counting_service.service, counting_service.reads
        _store(svc)
        counting_service.cold()

        assert len(svc.items.list(external_ids=KEYS)) == 5
        assert reads.calls == ["get_many_item_ids_by_external_id", "get_many_items_by_id"]

    def test_no_key_reads_nothing(self, counting_service: CountedService) -> None:
        svc, reads = counting_service.service, counting_service.reads
        _store(svc)
        counting_service.cold()

        assert svc.items.list(external_ids=[]) == ()
        assert svc.items.list(external_ids=[None]) == ()
        assert reads.total == 0

    def test_a_count_reads_the_identifiers_only(self, counting_service: CountedService) -> None:
        svc, reads = counting_service.service, counting_service.reads
        _store(svc)
        counting_service.cold()

        assert svc.items.count(external_ids=KEYS) == 5
        assert reads.calls == ["get_many_item_ids_by_external_id"]

    def test_a_page_after_its_count_reads_only_its_rows(self, counting_service: CountedService) -> None:
        svc, reads = counting_service.service, counting_service.reads
        _store(svc)
        counting_service.cold()
        svc.items.count(external_ids=KEYS)
        reads.reset()

        svc.items.list(external_ids=KEYS, limit=2, offset=2)

        assert reads.calls == ["get_many_items_by_id"]

    def test_a_count_of_no_key_reads_nothing(self, counting_service: CountedService) -> None:
        svc, reads = counting_service.service, counting_service.reads
        _store(svc)
        counting_service.cold()

        assert svc.items.count(external_ids=[]) == 0
        assert reads.total == 0


class TestCountsWithoutKeysShareTheListing:
    """A count without ``external_ids`` takes the listing of the same arguments that the cache holds.

    The other way round, a backend that counts in storage gives a number and no row, so the listing
    reads the rows. On any other backend the count read the listing, which the cache then serves.
    """

    def test_items(self, counting_service: CountedService) -> None:
        svc, reads = counting_service.service, counting_service.reads
        holder = svc.categories.create("Holder")
        for key in STORED:
            svc.items.add_to_category(svc.items.create(f"item {key}"), holder)
        for first, second in (("count", "list"), ("list", "count")):
            counting_service.cold()
            getattr(svc.items, first)(category=holder)
            reads.reset()
            getattr(svc.items, second)(category=holder)
            counted_in_storage = first == "count" and hasattr(reads, "count_items")
            assert (reads.total == 0) is not counted_in_storage, (first, second)

    def test_categories(self, counting_service: CountedService) -> None:
        svc, reads = counting_service.service, counting_service.reads
        parent = svc.categories.create("Parent")
        for key in STORED:
            svc.categories.add_parent(svc.categories.create(f"category {key}"), parent)
        for first, second in (("count", "list"), ("list", "count")):
            counting_service.cold()
            getattr(svc.categories, first)(parent=parent)
            reads.reset()
            getattr(svc.categories, second)(parent=parent)
            counted_in_storage = first == "count" and hasattr(reads, "count_items")
            assert (reads.total == 0) is not counted_in_storage, (first, second)


def _store_categories(svc: TaxomeshService) -> None:
    for key in STORED:
        svc.categories.create(f"category {key}", external_id=key)


class TestCategoryReads:
    """The reads of ``categories.list(external_ids=…)`` and ``categories.count(external_ids=…)``."""

    def test_a_page_reads_the_identifiers_then_the_rows_that_the_cache_does_not_hold(
        self, counting_service: CountedService
    ) -> None:
        svc, reads = counting_service.service, counting_service.reads
        _store_categories(svc)
        counting_service.cold()

        page = svc.categories.list(external_ids=KEYS, limit=2)

        assert [category.external_id for category in page] == ["key-4", "key-1"]
        assert reads.calls == ["get_many_category_ids_by_external_id", "get_many_categories_by_id"]
        assert reads.rows_of("get_many_categories_by_id") <= 2

    def test_a_page_whose_rows_the_cache_holds_reads_the_identifiers_only(
        self, counting_service: CountedService
    ) -> None:
        svc, reads = counting_service.service, counting_service.reads
        _store_categories(svc)
        counting_service.cold()
        svc.categories.list()
        reads.reset()

        assert len(svc.categories.list(external_ids=KEYS, limit=2)) == 2
        assert reads.calls == ["get_many_category_ids_by_external_id"]

    def test_a_count_reads_the_identifiers_only(self, counting_service: CountedService) -> None:
        svc, reads = counting_service.service, counting_service.reads
        _store_categories(svc)
        counting_service.cold()

        assert svc.categories.count(external_ids=KEYS) == 5
        assert reads.calls == ["get_many_category_ids_by_external_id"]

    def test_no_key_reads_nothing(self, counting_service: CountedService) -> None:
        svc, reads = counting_service.service, counting_service.reads
        _store_categories(svc)
        counting_service.cold()

        assert svc.categories.list(external_ids=[]) == ()
        assert svc.categories.count(external_ids=[]) == 0
        assert reads.total == 0
