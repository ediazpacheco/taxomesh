"""``reorder`` refuses an order that names an entity twice, and stores nothing.

A repeated entry is a mistake of the caller: an order holds each entity once. Both ``reorder``
members raise ``TaxomeshValidationError`` for it before they read storage. A row and its identifier
name one entity, so the two forms together are a repeat. An order with no repeat is stored as before.
An order may leave out an entity: the entity keeps its position, which another may then share.
"""

import pytest

from taxomesh import TaxomeshValidationError
from taxomesh.application.service import TaxomeshService
from tests.service.conftest import CountedService


def test_an_item_given_twice_is_refused_and_nothing_is_stored(service: TaxomeshService) -> None:
    shelf = service.categories.create("Shelf")
    first, second, third = (service.items.create(name) for name in ("First", "Second", "Third"))
    for item in (first, second, third):
        service.items.add_to_category(item, shelf)

    with pytest.raises(TaxomeshValidationError, match=f"^Item {first.item_id} is given twice$"):
        service.items.reorder(shelf, [first, first, second])

    assert [i.name for i in service.items.list(category=shelf)] == ["First", "Second", "Third"]


def test_an_item_and_its_identifier_are_one_entity(service: TaxomeshService) -> None:
    shelf = service.categories.create("Shelf")
    first, second = service.items.create("First"), service.items.create("Second")
    for item in (first, second):
        service.items.add_to_category(item, shelf)

    with pytest.raises(TaxomeshValidationError, match=f"^Item {second.item_id} is given twice$"):
        service.items.reorder(shelf, [second, first, second.item_id])

    assert [i.name for i in service.items.list(category=shelf)] == ["First", "Second"]


def test_the_error_names_the_first_repeat_in_the_order_given(service: TaxomeshService) -> None:
    shelf = service.categories.create("Shelf")
    first, second = service.items.create("First"), service.items.create("Second")
    for item in (first, second):
        service.items.add_to_category(item, shelf)

    with pytest.raises(TaxomeshValidationError, match=f"^Item {second.item_id} is given twice$"):
        service.items.reorder(shelf, [first, second, second, first])


def test_a_child_given_twice_is_refused_and_nothing_is_stored(service: TaxomeshService) -> None:
    parent = service.categories.create("Parent")
    one, two = service.categories.create("One"), service.categories.create("Two")
    for child in (one, two):
        service.categories.add_parent(child, parent)

    with pytest.raises(TaxomeshValidationError, match=f"^Category {two.category_id} is given twice$"):
        service.categories.reorder(parent, [two, one, two])

    assert [c.name for c in service.categories.list(parent=parent)] == ["One", "Two"]


def test_a_top_level_category_given_twice_is_refused_and_nothing_is_stored(service: TaxomeshService) -> None:
    one, two = service.categories.create("One"), service.categories.create("Two")

    with pytest.raises(TaxomeshValidationError, match=f"^Category {one.category_id} is given twice$"):
        service.categories.reorder(None, [two, one, one.category_id])

    assert [c.name for c in service.categories.list_roots()] == ["One", "Two"]


def test_a_repeat_is_refused_before_any_storage_read(counting_service: CountedService) -> None:
    svc = counting_service.service
    shelf = svc.categories.create("Shelf")
    item = svc.items.create("Item")
    svc.items.add_to_category(item, shelf)

    counting_service.cold()
    with pytest.raises(TaxomeshValidationError):
        svc.items.reorder(shelf, [item, item])
    with pytest.raises(TaxomeshValidationError):
        svc.categories.reorder(None, [shelf, shelf])

    assert counting_service.reads.total == 0


def test_a_repeat_is_refused_before_an_entity_that_is_not_stored(service: TaxomeshService) -> None:
    """The check needs no storage, so it runs first: a deleted category does not hide the repeat."""
    shelf = service.categories.create("Shelf")
    item = service.items.create("Item")
    del service.categories[shelf]

    with pytest.raises(TaxomeshValidationError, match="is given twice"):
        service.items.reorder(shelf, [item, item])


def test_an_order_with_no_repeat_is_stored(service: TaxomeshService) -> None:
    shelf = service.categories.create("Shelf")
    parent = service.categories.create("Parent")
    items = [service.items.create(name) for name in ("First", "Second", "Third")]
    children = [service.categories.create(name) for name in ("One", "Two", "Three")]
    for item, child in zip(items, children, strict=True):
        service.items.add_to_category(item, shelf)
        service.categories.add_parent(child, parent)

    service.items.reorder(shelf, items[::-1])
    service.categories.reorder(parent, children[::-1])
    service.items.reorder(service.categories.create("Empty"), [])

    assert [i.name for i in service.items.list(category=shelf)] == ["Third", "Second", "First"]
    assert [c.name for c in service.categories.list(parent=parent)] == ["Three", "Two", "One"]


def test_an_entity_left_out_of_the_order_keeps_its_position(service: TaxomeshService) -> None:
    """A partial order is stored: ``reorder`` numbers the entities given, and touches no other."""
    shelf = service.categories.create("Shelf")
    parent = service.categories.create("Parent")
    items = [service.items.create(name) for name in ("First", "Second", "Third")]
    children = [service.categories.create(name) for name in ("One", "Two", "Three")]
    for item, child in zip(items, children, strict=True):
        service.items.add_to_category(item, shelf)
        service.categories.add_parent(child, parent)

    service.items.reorder(shelf, [items[2]])
    service.categories.reorder(parent, [children[2]])

    category_links = service.repository.list_item_category_links(category_ids=[shelf.category_id])
    links = service.repository.list_category_parent_links(parent_category_ids=[parent.category_id])
    assert {link.item_id: link.sort_index for link in category_links} == dict(
        zip((item.item_id for item in items), (0, 1, 0), strict=True)
    )
    assert {link.category_id: link.sort_index for link in links} == dict(
        zip((child.category_id for child in children), (0, 1, 0), strict=True)
    )
