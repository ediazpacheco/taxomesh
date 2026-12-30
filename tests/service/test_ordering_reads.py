"""A move, a reorder or a new parent reads the links that it needs, and no others.

``items.reorder`` and ``categories.reorder`` read the links that they order. ``items.move`` reads the
placements of the category that the item joins. ``categories.add_parent`` and ``categories.move`` read
the ancestors of the parent that a category joins, for the cycle check, and the links that give the
position.

Each test stores a busy category and a busy parent beside the ones it orders, and counts the links
that the listing returns, on the four backends.
"""

import pytest

from taxomesh import TaxomeshCyclicDependencyError, TaxomeshLastLinkRepositoryBase
from taxomesh.application.service import TaxomeshService
from taxomesh.domain.models import Category, CategoryParentLink
from tests.service.conftest import CountedService

BUSY = 6


def _busy(svc: TaxomeshService) -> None:
    """Store a category holding ``BUSY`` items and a parent holding ``BUSY`` children."""
    items_category = svc.categories.create("Busy items")
    parent = svc.categories.create("Busy parent")
    for n in range(BUSY):
        svc.items.place_in(svc.items.create(f"Busy {n}"), items_category)
        svc.categories.add_parent(svc.categories.create(f"Busy child {n}"), parent)


def test_an_item_move_reads_the_placements_of_the_category_it_joins(counting_service: CountedService) -> None:
    svc = counting_service.service
    _busy(svc)
    left, right = svc.categories.create("Left"), svc.categories.create("Right")
    moved, stayed = svc.items.create("Moved"), svc.items.create("Stayed")
    svc.items.place_in(moved, left)
    svc.items.place_in(stayed, right)

    counting_service.cold()
    svc.items.move(moved, from_category=left, to_category=right)

    assert counting_service.reads.rows_of("list_item_parent_links") == 1
    assert [i.name for i in svc.items.list(category=right)] == ["Stayed", "Moved"]


def test_an_item_reorder_reads_the_placements_that_it_orders(counting_service: CountedService) -> None:
    svc = counting_service.service
    _busy(svc)
    shelf = svc.categories.create("Shelf")
    first, second, third = (svc.items.create(name) for name in ("First", "Second", "Third"))
    for item in (first, second, third):
        svc.items.place_in(item, shelf)

    counting_service.cold()
    svc.items.reorder(shelf, [second, first])

    assert counting_service.reads.rows_of("list_item_parent_links") == 2
    assert [i.name for i in svc.items.list(category=shelf)] == ["Second", "First", "Third"]


def test_a_category_reorder_reads_the_links_that_it_orders(counting_service: CountedService) -> None:
    svc = counting_service.service
    _busy(svc)
    parent = svc.categories.create("Parent")
    children: list[Category] = [svc.categories.create(name) for name in ("One", "Two", "Three")]
    for child in children:
        svc.categories.add_parent(child, parent)

    counting_service.cold()
    svc.categories.reorder(parent, children[1::-1])

    assert counting_service.reads.rows_of("list_category_parent_links") == 2
    assert [c.name for c in svc.categories.list(parent=parent)] == ["Two", "One", "Three"]


def test_a_reorder_of_the_top_level_reads_the_links_that_it_orders(counting_service: CountedService) -> None:
    svc = counting_service.service
    _busy(svc)
    top_level = svc.categories.roots()

    counting_service.cold()
    svc.categories.reorder(None, top_level[1::-1])

    assert counting_service.reads.rows_of("list_category_parent_links") == 2
    assert svc.categories.roots() == (*top_level[1::-1], *top_level[2:])


def _chain(svc: TaxomeshService, length: int) -> list[Category]:
    """Store a chain of categories, each the parent of the next."""
    chain = [svc.categories.create(f"Level {n}") for n in range(length)]
    for parent, child in zip(chain, chain[1:], strict=False):
        svc.categories.add_parent(child, parent)
    return chain


def test_a_new_parent_reads_its_ancestors_and_not_the_store(counting_service: CountedService) -> None:
    svc, reads = counting_service.service, counting_service.reads
    _busy(svc)
    _, _, parent = _chain(svc, 3)
    children = [svc.categories.create(name) for name in ("One", "Two", "Three")]
    for child in children[:2]:
        svc.categories.add_parent(child, parent)

    counting_service.cold()
    link = svc.categories.add_parent(children[2], parent)

    # One link for each of the three levels, the top one to the implicit root, and the two siblings
    # when the backend does not find the last link.
    assert reads.rows_of("list_category_parent_links") == (
        3 if isinstance(reads, TaxomeshLastLinkRepositoryBase) else 5
    )
    assert link.sort_index == 2


def test_a_stored_parent_keeps_its_position_and_reads_no_sibling_on_an_extended_backend(
    counting_service: CountedService,
) -> None:
    svc, reads = counting_service.service, counting_service.reads
    parent = svc.categories.create("Parent")
    children = [svc.categories.create(name) for name in ("One", "Two", "Three")]
    for child in children:
        svc.categories.add_parent(child, parent)

    counting_service.cold()
    assert svc.categories.add_parent(children[0], parent).sort_index == 0
    assert reads.count_of("find_last_category_parent_link") == 0


def test_a_category_move_reads_the_ancestors_and_the_siblings(counting_service: CountedService) -> None:
    svc, reads = counting_service.service, counting_service.reads
    _busy(svc)
    _, parent = _chain(svc, 2)
    moved, stayed = svc.categories.create("Moved"), svc.categories.create("Stayed")
    svc.categories.add_parent(stayed, parent)

    counting_service.cold()
    svc.categories.move(moved, from_parent=None, to_parent=parent)

    assert reads.rows_of("list_category_parent_links") == 3  # two levels, and the one sibling
    assert [c.name for c in svc.categories.list(parent=parent)] == ["Stayed", "Moved"]


@pytest.mark.parametrize("length", [2, 9, 10, 11, 12, 40])
def test_a_cycle_is_refused_at_any_depth_with_a_bounded_number_of_reads(
    counting_service: CountedService, length: int
) -> None:
    svc, reads = counting_service.service, counting_service.reads
    chain = _chain(svc, length)

    counting_service.cold()
    with pytest.raises(TaxomeshCyclicDependencyError):
        svc.categories.add_parent(chain[0], chain[-1])
    assert reads.count_of("list_category_parent_links") <= 11

    counting_service.cold()
    with pytest.raises(TaxomeshCyclicDependencyError):
        svc.categories.move(chain[0], from_parent=None, to_parent=chain[-1])
    assert reads.count_of("list_category_parent_links") <= 11


def test_a_diamond_is_no_cycle_and_reads_each_ancestor_once(counting_service: CountedService) -> None:
    svc, reads = counting_service.service, counting_service.reads
    top, left, right, bottom, new = (svc.categories.create(n) for n in ("Top", "Left", "Right", "Bottom", "New"))
    for child, parent in ((left, top), (right, top), (bottom, left), (bottom, right)):
        svc.categories.add_parent(child, parent)

    counting_service.cold()
    svc.categories.add_parent(new, bottom, sort_index=0)

    assert reads.rows_of("list_category_parent_links") == 5
    with pytest.raises(TaxomeshCyclicDependencyError):
        svc.categories.add_parent(top, new)


def test_a_stored_cycle_above_the_parent_ends_the_check(counting_service: CountedService) -> None:
    """A cycle can be stored by other means than the service, and it must not keep the check reading."""
    svc, reads = counting_service.service, counting_service.reads
    first, second = _chain(svc, 2)
    svc.repository.save_category_parent_link(
        CategoryParentLink(category_id=first.category_id, parent_category_id=second.category_id, sort_index=0)
    )
    new = svc.categories.create("New")

    counting_service.cold()
    svc.categories.add_parent(new, second, sort_index=1)

    assert reads.count_of("list_category_parent_links") == 2
    assert [c.name for c in svc.categories.list(parent=second, enabled=None)] == ["Level 0", "New"]


def test_the_children_of_a_deleted_category_go_to_the_top_level_in_order(counting_service: CountedService) -> None:
    svc = counting_service.service
    parent = svc.categories.create("Parent")
    children = [svc.categories.create(f"Child {n}") for n in range(5)]
    for child in children:
        svc.categories.add_parent(child, parent)
    svc.categories.reorder(parent, children[::-1])
    last = svc.categories.create("Last")

    svc.categories.delete(parent)

    assert [c.name for c in svc.categories.roots()] == [last.name, *(child.name for child in children[::-1])]
