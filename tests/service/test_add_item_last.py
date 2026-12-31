"""``items.add_to_category`` with no position puts an item last, and gives the same position on every backend.

A backend that has the optional members ``find_last_item_category_link`` and
``find_last_category_parent_link`` finds the last category link of a
category in storage. On any other backend, the service lists the category links of the category. The
tests check that the two ways give the same position, and which reads each one makes.
"""

from typing import Final
from uuid import UUID

import pytest

from taxomesh import TaxomeshService
from taxomesh.domain.models import Category, CategoryParentLink, Item, ItemCategoryLink
from tests.service.conftest import OPTIONAL_MEMBERS, CountedService, CountingRepository, InMemoryRepository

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
        svc.items.add_to_category(item, shelf, sort_index=sort_index)
    return shelf, items


@pytest.mark.parametrize(("stored", "expected"), AFTER.values(), ids=AFTER)
def test_a_new_item_goes_after_the_largest_position(
    service: TaxomeshService, stored: tuple[int, ...], expected: int
) -> None:
    shelf, _ = _shelf(service, *stored)
    new = service.items.create("New")

    link = service.items.add_to_category(new, shelf)

    assert link == ItemCategoryLink(item_id=new.item_id, category_id=shelf.category_id, sort_index=expected)
    assert service.items.list(category=shelf)[-1] == new


def test_an_item_added_again_keeps_its_position(service: TaxomeshService) -> None:
    shelf, items = _shelf(service, 0, 3, 9)

    assert service.items.add_to_category(items[1], shelf).sort_index == 3
    assert list(service.items.list(category=shelf)) == items


def test_a_position_in_another_category_has_no_effect(service: TaxomeshService) -> None:
    shelf, _ = _shelf(service, 0, 1)
    other = service.categories.create("Other")
    item = service.items.create("Both")
    service.items.add_to_category(item, other, sort_index=50)

    assert service.items.add_to_category(item, shelf).sort_index == 2


def test_items_added_in_one_block_follow_each_other(service: TaxomeshService) -> None:
    shelf, _ = _shelf(service, 4)
    new = [service.items.create(f"New {n}") for n in range(3)]

    with service.repository.atomic():
        positions = [service.items.add_to_category(item, shelf).sort_index for item in new]

    assert positions == [5, 6, 7]


def test_only_a_backend_that_does_not_find_the_last_link_lists_the_category(counting_service: CountedService) -> None:
    svc, reads = counting_service.service, counting_service.reads
    shelf, items = _shelf(svc, *range(6))
    new = svc.items.create("New")
    extended = hasattr(reads, "find_last_item_category_link")

    counting_service.cold()
    svc.items.add_to_category(new, shelf)
    assert reads.count_of("list_item_category_links") == 1
    assert reads.count_of("find_last_item_category_link") == int(extended)
    assert reads.rows_of("list_item_category_links") == (0 if extended else 6)

    counting_service.cold()
    svc.items.add_to_category(items[0], shelf)
    assert reads.count_of("list_item_category_links") == 1
    assert reads.count_of("find_last_item_category_link") == 0
    assert reads.rows_of("list_item_category_links") == (1 if extended else 7)


def test_a_given_position_reads_no_item_category_link(counting_service: CountedService) -> None:
    svc, reads = counting_service.service, counting_service.reads
    shelf, items = _shelf(svc, 0, 1)

    counting_service.cold()
    svc.items.add_to_category(items[0], shelf, sort_index=5)

    assert reads.count_of("list_item_category_links") == reads.count_of("find_last_item_category_link") == 0


class _LastLinkRepository(InMemoryRepository):
    """A backend that implements the port and the last link, and does not read pages."""

    def find_last_item_category_link(self, category_id: UUID) -> ItemCategoryLink | None:
        """Return the category link of the category with the largest sort index, or ``None``."""
        item_category_links = self.list_item_category_links(category_ids=[category_id])
        return item_category_links[-1] if item_category_links else None

    def find_last_category_parent_link(self, parent_category_id: UUID) -> CategoryParentLink | None:
        """Return the link to the parent with the largest sort index, or ``None``."""
        links = self.list_category_parent_links(parent_category_ids=[parent_category_id])
        return links[-1] if links else None


@pytest.mark.parametrize(("stored", "expected"), AFTER.values(), ids=AFTER)
def test_a_backend_may_implement_the_last_link_alone(stored: tuple[int, ...], expected: int) -> None:
    svc = TaxomeshService(repository=_LastLinkRepository())
    shelf, _ = _shelf(svc, *stored)

    assert svc.items.add_to_category(svc.items.create("New"), shelf).sort_index == expected
    for n, sort_index in enumerate(stored):
        svc.categories.add_parent(svc.categories.create(f"Child {n}"), shelf, sort_index=sort_index)
    assert svc.categories.add_parent(svc.categories.create("New"), shelf).sort_index == expected


@pytest.mark.django_db(transaction=True)
def test_a_backend_that_only_reads_pages_keeps_reading_them() -> None:
    pytest.importorskip("django", reason="django not installed")
    from taxomesh.adapters.repositories.django_repository import DjangoRepository  # noqa: PLC0415

    # The port and the pages, as a backend written before the last link was added.
    reads = CountingRepository(
        DjangoRepository(), hidden=OPTIONAL_MEMBERS - {"list_items_page", "list_categories_page"}
    )
    svc = TaxomeshService(repository=reads)
    shelf, items = _shelf(svc, 0, 1, 2)
    reads.reset()

    assert svc.items.list(category=shelf, limit=1) == (items[0],)
    assert reads.count_of("list_items_page") == 1
    assert svc.items.add_to_category(svc.items.create("New"), shelf).sort_index == 3
    assert reads.count_of("find_last_item_category_link") == 0
