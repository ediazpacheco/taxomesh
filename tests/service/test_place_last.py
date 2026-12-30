"""``items.place_in`` with no position puts an item last, and gives the same position on every backend.

A backend that implements ``TaxomeshLastLinkRepositoryBase`` finds the last placement of a
category in storage. On any other backend, the service lists the placements of the category. The
tests check that the two ways give the same position, and which reads each one makes.
"""

from typing import Final
from uuid import UUID

import pytest

from taxomesh import TaxomeshLastLinkRepositoryBase, TaxomeshPagedRepositoryBase, TaxomeshService
from taxomesh.domain.models import Category, CategoryParentLink, Item, ItemParentLink
from tests.service.conftest import CountedService, CountingRepository, InMemoryRepository

# The positions stored in a category, and the position that a new item gets after them.
AFTER: Final[dict[str, tuple[tuple[int, ...], int]]] = {
    "an empty category": ((), 0),
    "one item": ((0,), 1),
    "a gap": ((0, 7), 8),
    "stored out of order": ((9, 2, 5), 10),
    "only negative positions": ((-5, -3), -2),
    "a tie at the end": ((1, 4, 4), 5),
}


def _shelf(svc: TaxomeshService, *sort_indexes: int) -> tuple[Category, list[Item]]:
    """Store a category and an item at each of these positions."""
    shelf = svc.categories.create("Shelf")
    items = [svc.items.create(f"Item {n}") for n in range(len(sort_indexes))]
    for item, sort_index in zip(items, sort_indexes, strict=True):
        svc.items.place_in(item, shelf, sort_index=sort_index)
    return shelf, items


@pytest.mark.parametrize(("stored", "expected"), AFTER.values(), ids=AFTER)
def test_a_new_item_goes_after_the_largest_position(
    service: TaxomeshService, stored: tuple[int, ...], expected: int
) -> None:
    shelf, _ = _shelf(service, *stored)
    new = service.items.create("New")

    link = service.items.place_in(new, shelf)

    assert link == ItemParentLink(item_id=new.item_id, category_id=shelf.category_id, sort_index=expected)
    assert service.items.list(category=shelf)[-1] == new


def test_an_item_placed_again_keeps_its_position(service: TaxomeshService) -> None:
    shelf, items = _shelf(service, 0, 3, 9)

    assert service.items.place_in(items[1], shelf).sort_index == 3
    assert list(service.items.list(category=shelf)) == items


def test_a_position_in_another_category_has_no_effect(service: TaxomeshService) -> None:
    shelf, _ = _shelf(service, 0, 1)
    other = service.categories.create("Other")
    item = service.items.create("Both")
    service.items.place_in(item, other, sort_index=50)

    assert service.items.place_in(item, shelf).sort_index == 2


def test_items_placed_in_one_block_follow_each_other(service: TaxomeshService) -> None:
    shelf, _ = _shelf(service, 4)
    new = [service.items.create(f"New {n}") for n in range(3)]

    with service.repository.atomic():
        positions = [service.items.place_in(item, shelf).sort_index for item in new]

    assert positions == [5, 6, 7]


def test_only_a_backend_without_the_extension_lists_the_category(counting_service: CountedService) -> None:
    svc, reads = counting_service.service, counting_service.reads
    shelf, items = _shelf(svc, *range(6))
    new = svc.items.create("New")
    extended = isinstance(reads, TaxomeshLastLinkRepositoryBase)

    counting_service.cold()
    svc.items.place_in(new, shelf)
    assert reads.count_of("list_item_parent_links") == 1
    assert reads.count_of("find_last_item_parent_link") == int(extended)
    assert reads.rows_of("list_item_parent_links") == (0 if extended else 6)

    counting_service.cold()
    svc.items.place_in(items[0], shelf)
    assert reads.count_of("list_item_parent_links") == 1
    assert reads.count_of("find_last_item_parent_link") == 0
    assert reads.rows_of("list_item_parent_links") == (1 if extended else 7)


def test_a_given_position_reads_no_placement(counting_service: CountedService) -> None:
    svc, reads = counting_service.service, counting_service.reads
    shelf, items = _shelf(svc, 0, 1)

    counting_service.cold()
    svc.items.place_in(items[0], shelf, sort_index=5)

    assert reads.count_of("list_item_parent_links") == reads.count_of("find_last_item_parent_link") == 0


class _LastLinkRepository(InMemoryRepository):
    """A backend that implements the port and the last link, and does not read pages."""

    def find_last_item_parent_link(self, category_id: UUID) -> ItemParentLink | None:
        """Return the placement of the category with the largest sort index, or ``None``."""
        placements = self.list_item_parent_links(category_ids=[category_id])
        return placements[-1] if placements else None

    def find_last_category_parent_link(self, parent_category_id: UUID) -> CategoryParentLink | None:
        """Return the link to the parent with the largest sort index, or ``None``."""
        links = self.list_category_parent_links(parent_category_ids=[parent_category_id])
        return links[-1] if links else None


@pytest.mark.parametrize(("stored", "expected"), AFTER.values(), ids=AFTER)
def test_a_backend_may_implement_the_last_link_alone(stored: tuple[int, ...], expected: int) -> None:
    repository = _LastLinkRepository()
    assert isinstance(repository, TaxomeshLastLinkRepositoryBase)
    assert not isinstance(repository, TaxomeshPagedRepositoryBase)
    svc = TaxomeshService(repository=repository)
    shelf, _ = _shelf(svc, *stored)

    assert svc.items.place_in(svc.items.create("New"), shelf).sort_index == expected
    for n, sort_index in enumerate(stored):
        svc.categories.add_parent(svc.categories.create(f"Child {n}"), shelf, sort_index=sort_index)
    assert svc.categories.add_parent(svc.categories.create("New"), shelf).sort_index == expected


@TaxomeshPagedRepositoryBase.register
class _PagedOnly(CountingRepository):
    """A backend that implements the port and the pages, as one written before the last placement was added."""


@pytest.mark.django_db(transaction=True)
def test_a_backend_that_only_reads_pages_keeps_reading_them() -> None:
    pytest.importorskip("django", reason="django not installed")
    from taxomesh.adapters.repositories.django_repository import DjangoRepository  # noqa: PLC0415

    reads = _PagedOnly(DjangoRepository())
    svc = TaxomeshService(repository=reads)
    shelf, items = _shelf(svc, 0, 1, 2)
    reads.reset()

    assert svc.items.list(category=shelf, limit=1) == (items[0],)
    assert reads.count_of("list_items_page") == 1
    assert svc.items.place_in(svc.items.create("New"), shelf).sort_index == 3
    assert reads.count_of("find_last_item_parent_link") == 0
