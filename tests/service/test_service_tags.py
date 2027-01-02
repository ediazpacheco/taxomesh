"""Tests for TaxomeshService tag operations."""

from uuid import UUID, uuid4

import pytest

from taxomesh.application.service import TaxomeshService
from taxomesh.domain.models import ItemTagLink
from taxomesh.exceptions import TaxomeshItemNotFoundError, TaxomeshTagNotFoundError
from tests.service.conftest import CountedService


def test_tags_create_returns_tag_with_id(service: TaxomeshService) -> None:
    tag = service.tags.create(name="urgent")
    assert isinstance(tag.tag_id, UUID)
    assert tag.name == "urgent"


def test_tag_puts_the_tag_on_the_item(service: TaxomeshService) -> None:
    tag = service.tags.create(name="hot")
    item = service.items.create(name="ref-x", external_id="ref-x")
    service.items.add_tag(item.item_id, tag.tag_id)
    assert list(service.tags.list(item=item)) == [tag]


def test_tag_idempotent(service: TaxomeshService) -> None:
    tag = service.tags.create(name="cold")
    item = service.items.create(name="ref-y", external_id="ref-y")
    service.items.add_tag(item.item_id, tag.tag_id)
    service.items.add_tag(item.item_id, tag.tag_id)
    assert service.repository.list_item_tag_links(item_ids=[item.item_id]) == [
        ItemTagLink(item_id=item.item_id, tag_id=tag.tag_id)
    ]


def test_tag_returns_the_stored_link(service: TaxomeshService) -> None:
    """``add_tag`` returns its link, as ``add_parent``, ``add_to_category`` and ``add_relation`` return theirs."""
    tag = service.tags.create(name="warm")
    item = service.items.create(name="ref-z", external_id="ref-z")

    link = service.items.add_tag(item, tag)

    assert link == ItemTagLink(item_id=item.item_id, tag_id=tag.tag_id)
    assert service.repository.list_item_tag_links(item_ids=[item.item_id]) == [link]


def test_tag_again_returns_the_same_link(service: TaxomeshService) -> None:
    tag = service.tags.create(name="mild")
    item = service.items.create(name="ref-w", external_id="ref-w")

    first = service.items.add_tag(item, tag)
    second = service.items.add_tag(item, tag)

    assert second == first
    assert len(service.repository.list_item_tag_links(item_ids=[item.item_id])) == 1


def test_remove_tag_takes_the_tag_off_the_item(service: TaxomeshService) -> None:
    tag = service.tags.create(name="temp")
    item = service.items.create(name="ref-z", external_id="ref-z")
    service.items.add_tag(item.item_id, tag.tag_id)
    service.items.remove_tag(item.item_id, tag.tag_id)
    assert list(service.tags.list(item=item)) == []
    assert service.repository.list_item_tag_links(item_ids=[item.item_id]) == []


def test_remove_tag_noop_if_not_linked(service: TaxomeshService) -> None:
    tag = service.tags.create(name="unused")
    item = service.items.create(name="ref-w", external_id="ref-w")
    service.items.remove_tag(item.item_id, tag.tag_id)  # no prior assignment, must not raise
    assert service.repository.list_item_tag_links(item_ids=[item.item_id]) == []
    assert tag.tag_id in service.tags
    assert item.item_id in service.items


def test_assign_missing_tag_raises(service: TaxomeshService) -> None:
    item = service.items.create(name="ref-1", external_id="ref-1")
    with pytest.raises(TaxomeshTagNotFoundError):
        service.items.add_tag(item.item_id, uuid4())


def test_assign_missing_item_raises(service: TaxomeshService) -> None:
    tag = service.tags.create(name="tag1")
    with pytest.raises(TaxomeshItemNotFoundError):
        service.items.add_tag(uuid4(), tag.tag_id)


def test_remove_missing_tag_raises(service: TaxomeshService) -> None:
    item = service.items.create(name="ref-2", external_id="ref-2")
    with pytest.raises(TaxomeshTagNotFoundError):
        service.items.remove_tag(item.item_id, uuid4())


def test_remove_missing_item_raises(service: TaxomeshService) -> None:
    tag = service.tags.create(name="tag2")
    with pytest.raises(TaxomeshItemNotFoundError):
        service.items.remove_tag(uuid4(), tag.tag_id)


def test_assign_both_missing_raises_tag_first(service: TaxomeshService) -> None:
    """Tag existence is validated before item existence (contract guarantee)."""
    with pytest.raises(TaxomeshTagNotFoundError):
        service.items.add_tag(uuid4(), uuid4())


class TestItemFirstTagging:
    """``items.add_tag`` and ``items.remove_tag`` take the item first, then the tag."""

    def test_tag_links_the_item_to_the_tag(self, service: TaxomeshService) -> None:
        """The link ``add_tag(item_id, tag_id)`` leaves is the item's link to that tag."""
        tag = service.tags.create("hot")
        item = service.items.create("ref-x")

        service.items.add_tag(item.item_id, tag.tag_id)

        assert service.repository.delete_item_tag_link(item.item_id, tag.tag_id) is True

    def test_a_reversed_call_raises_and_links_nothing(self, service: TaxomeshService) -> None:
        """A call still written tag-first fails loudly on the tag, and no link is left behind."""
        tag = service.tags.create("hot")
        item = service.items.create("ref-x")

        with pytest.raises(TaxomeshTagNotFoundError):
            service.items.add_tag(tag.tag_id, item.item_id)

        assert service.repository.delete_item_tag_link(item.item_id, tag.tag_id) is False

    def test_remove_tag_with_both_ids_unknown_raises_the_tags_error(self, service: TaxomeshService) -> None:
        """Detaching checks the tag first too, exactly as attaching does."""
        with pytest.raises(TaxomeshTagNotFoundError):
            service.items.remove_tag(uuid4(), uuid4())


# ---------------------------------------------------------------------------
# tags.update, tags.delete and tags.get_many
# ---------------------------------------------------------------------------


def test_tags_update_name(service: TaxomeshService) -> None:
    tag = service.tags.create(name="old")
    updated = service.tags.update(tag.tag_id, name="new")
    assert updated.name == "new"


def test_tags_update_not_found_raises(service: TaxomeshService) -> None:
    with pytest.raises(TaxomeshTagNotFoundError):
        service.tags.update(uuid4(), name="ghost")


def test_tags_delete_removes_it(service: TaxomeshService) -> None:
    tag = service.tags.create(name="gone")
    service.tags.delete(tag.tag_id)
    with pytest.raises(TaxomeshTagNotFoundError):
        service.tags.delete(tag.tag_id)


def test_tags_delete_not_found_raises(service: TaxomeshService) -> None:
    with pytest.raises(TaxomeshTagNotFoundError):
        service.tags.delete(uuid4())


def test_get_many_reads_storage_once_for_any_number_of_tags(counting_service: CountedService) -> None:
    """Five identifiers, one of them never stored, cost one keyed read, cold."""
    service = counting_service.service
    stored = [service.tags.create(name=f"tag-{n}") for n in range(4)]
    absent = uuid4()
    counting_service.cold()

    found = service.tags.get_many([*(tag.tag_id for tag in stored), absent])

    assert found == {tag.tag_id: tag for tag in stored}
    assert counting_service.reads.total == 1
    assert counting_service.reads.count_of("get_many_tags_by_id") == 1
