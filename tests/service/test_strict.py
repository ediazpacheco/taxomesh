"""With ``strict=True``, each key that a member was given is in its answer, or the member raises.

The member raises the not-found error of its kind for the first key, in the caller's order, that its
answer leaves out after the filters, ``enabled`` included. The message names the key, and the
``enabled`` filter when it is not ``None``. With ``strict=False``, the default, each member answers
as without the flag. A ``list`` or ``count`` call without ``external_ids`` is given no keys, so the
flag changes nothing there. Every test runs on the four backends.
"""

import re
from collections.abc import Callable
from contextlib import AbstractContextManager
from dataclasses import dataclass
from typing import Any
from uuid import UUID, uuid4

import pytest

from taxomesh import (
    Category,
    Item,
    Tag,
    TaxomeshCategoryNotFoundError,
    TaxomeshItemNotFoundError,
    TaxomeshService,
    TaxomeshTagNotFoundError,
)
from tests.service.conftest import CountedService
from tests.service.test_external_ids_listings import ROOT_KEY


# Any: these calls pass what the annotations refuse, as an untyped caller can.
def untyped(value: object) -> Any:
    """Return ``value`` typed as anything, so a call can pass what its annotation refuses."""
    return value


@dataclass(frozen=True, slots=True)
class Store:
    """Rows of each kind: ``a`` enabled and ``c`` disabled, a category that holds ``a``, and two tags."""

    item_a: Item
    item_c: Item
    category_a: Category
    category_c: Category
    jazz: Category
    live: Tag
    deleted: UUID


def _store(svc: TaxomeshService) -> Store:
    item_a = svc.items.create("Item a", external_id="a")
    item_c = svc.items.update(svc.items.create("Item c", external_id="c"), enabled=False)
    category_a = svc.categories.create("Category a", external_id="a")
    category_c = svc.categories.update(svc.categories.create("Category c", external_id="c"), enabled=False)
    jazz = svc.categories.create("Jazz")
    svc.items.add_to_category(item_a, jazz)
    live = svc.tags.create("live")
    gone = svc.tags.create("gone")
    del svc.tags[gone]
    root = svc.repository.get_category_by_id(svc._root_id)
    assert root is not None
    svc.repository.save_category(root.model_copy(update={"external_id": ROOT_KEY}))
    svc._cache.clear()
    return Store(item_a, item_c, category_a, category_c, jazz, live, gone.tag_id)


def _raises[E: Exception](error: type[E], text: str) -> AbstractContextManager[pytest.ExceptionInfo[E]]:
    """Expect ``error`` with exactly this message."""
    return pytest.raises(error, match=f"^{re.escape(text)}$")


class TestTheDefaultChangesNothing:
    """``strict=False`` answers as a call without the flag, on each of the eleven members."""

    def test_each_member(self, service: TaxomeshService) -> None:
        s = _store(service)
        absent = uuid4()
        calls: list[Callable[..., object]] = [
            lambda **flag: service.items.list(external_ids=["c", "zz", "a"], **flag),
            lambda **flag: service.items.count(external_ids=["c", "zz", "a"], **flag),
            lambda **flag: service.categories.list(external_ids=["c", ROOT_KEY, "a"], **flag),
            lambda **flag: service.categories.count(external_ids=["c", ROOT_KEY, "a"], **flag),
            lambda **flag: service.items.get_many([s.item_a, absent], **flag),
            lambda **flag: service.items.get_many_by_external_id(["a", "zz"], **flag),
            lambda **flag: service.items.get_many_by_slug(["zz"], **flag),
            lambda **flag: service.categories.get_many_by_slug(["zz"], **flag),
            lambda **flag: service.categories.get_many([s.category_a, absent, service._root_id], **flag),
            lambda **flag: service.categories.get_many_by_external_id(["a", ROOT_KEY], **flag),
            lambda **flag: service.tags.get_many([s.live, s.deleted], **flag),
        ]
        for number, call in enumerate(calls):
            assert call(strict=False) == call(), number


class TestItems:
    """``strict`` on the item members."""

    def test_get_many_raises_for_an_absent_identifier(self, service: TaxomeshService) -> None:
        s = _store(service)
        absent = uuid4()
        with _raises(TaxomeshItemNotFoundError, f"Item not found: {absent}") as caught:
            service.items.get_many([s.item_a, absent], strict=True)
        assert isinstance(caught.value, KeyError)

    def test_get_many_by_external_id_keeps_a_disabled_row_by_default(self, service: TaxomeshService) -> None:
        s = _store(service)
        assert service.items.get_many_by_external_id(["c"], strict=True) == {"c": s.item_c}

    def test_enabled_true_raises_for_a_disabled_row(self, service: TaxomeshService) -> None:
        s = _store(service)
        with _raises(TaxomeshItemNotFoundError, "Enabled item not found: external id 'c'"):
            service.items.get_many_by_external_id(["c"], enabled=True, strict=True)
        with _raises(TaxomeshItemNotFoundError, f"Enabled item not found: {s.item_c.item_id}"):
            service.items.get_many([s.item_c], enabled=True, strict=True)

    def test_enabled_false_raises_for_an_enabled_row(self, service: TaxomeshService) -> None:
        s = _store(service)
        with _raises(TaxomeshItemNotFoundError, "Disabled item not found: external id 'a'"):
            service.items.get_many_by_external_id(["a"], enabled=False, strict=True)
        assert service.items.get_many_by_external_id(["c"], enabled=False, strict=True) == {"c": s.item_c}

    def test_a_listing_checks_every_key_not_only_the_page(self, service: TaxomeshService) -> None:
        _store(service)
        with _raises(TaxomeshItemNotFoundError, "Enabled item not found: external id 'c'"):
            service.items.list(external_ids=["a", "c"], strict=True, limit=1)

    @pytest.mark.parametrize(
        "arguments",
        [
            {"external_ids": ["a", "c"]},
            {"external_ids": ["a", "c"], "enabled": None},
            {"external_ids": ["a", "c"], "enabled": False},
            {"external_ids": ["a", "zz"], "enabled": None},
            {"external_ids": ["a"]},
            {"external_ids": []},
        ],
        ids=["disabled", "every-row", "enabled-row", "absent", "found", "empty"],
    )
    def test_list_and_count_raise_together(self, service: TaxomeshService, arguments: dict[str, Any]) -> None:
        _store(service)
        outcomes: list[str | None] = []
        for member in (service.items.list, service.items.count):
            try:
                member(**arguments, strict=True)
            except TaxomeshItemNotFoundError as error:
                outcomes.append(str(error))
            else:
                outcomes.append(None)
        assert outcomes[0] == outcomes[1]

    def test_the_first_key_left_out_in_the_callers_order_is_named(self, service: TaxomeshService) -> None:
        _store(service)
        with _raises(TaxomeshItemNotFoundError, "Item not found: external id 'yy'"):
            service.items.list(external_ids=["a", "yy", "zz"], enabled=None, strict=True)
        with _raises(TaxomeshItemNotFoundError, "Item not found: external id 'zz'"):
            service.items.get_many_by_external_id(["a", "zz", "yy"], strict=True)

    def test_a_repeated_absent_key_raises_once_and_none_raises_nothing(self, service: TaxomeshService) -> None:
        s = _store(service)
        with _raises(TaxomeshItemNotFoundError, "Item not found: external id 'zz'"):
            service.items.list(external_ids=["zz", "a", "zz"], enabled=None, strict=True)
        assert service.items.list(external_ids=[None, "a", None], strict=True) == (s.item_a,)
        assert service.items.get_many_by_external_id([None, "a"], strict=True) == {"a": s.item_a}

    def test_the_flag_is_read_as_if_strict(self, service: TaxomeshService) -> None:
        s = _store(service)
        with pytest.raises(TaxomeshItemNotFoundError):
            service.items.list(external_ids=["a", "zz"], strict=untyped(1))
        for false in (0, ""):
            assert service.items.list(external_ids=["a", "zz"], strict=untyped(false)) == (s.item_a,)

    def test_a_call_given_no_keys_ignores_the_flag(self, service: TaxomeshService) -> None:
        s = _store(service)
        assert service.items.list(category=s.jazz, strict=True) == service.items.list(category=s.jazz)
        assert service.items.count(category=s.jazz, strict=True) == service.items.count(category=s.jazz)
        assert service.items.list(strict=True, enabled=None) == service.items.list(enabled=None)

    def test_an_iterable_read_once_is_checked_against_its_own_keys(self, service: TaxomeshService) -> None:
        _store(service)
        with _raises(TaxomeshItemNotFoundError, "Item not found: external id 'zz'"):
            service.items.get_many_by_external_id(untyped(iter(["a", "zz"])), strict=True)
        with _raises(TaxomeshItemNotFoundError, "Item not found: external id 'zz'"):
            service.items.get_many_by_external_id(untyped(key for key in ["a", "zz"]), strict=True)


class TestCategories:
    """``strict`` on the category members: the implicit root is a key left out."""

    def test_get_many_raises_for_the_implicit_root(self, service: TaxomeshService) -> None:
        s = _store(service)
        with _raises(TaxomeshCategoryNotFoundError, f"Category not found: {service._root_id}"):
            service.categories.get_many([s.category_a, service._root_id], strict=True)

    def test_the_external_id_of_the_implicit_root_raises(self, service: TaxomeshService) -> None:
        _store(service)
        with _raises(TaxomeshCategoryNotFoundError, f"Category not found: external id {ROOT_KEY!r}"):
            service.categories.get_many_by_external_id(["a", ROOT_KEY], strict=True)
        with _raises(TaxomeshCategoryNotFoundError, f"Enabled category not found: external id {ROOT_KEY!r}"):
            service.categories.list(external_ids=["a", ROOT_KEY], strict=True)
        with _raises(TaxomeshCategoryNotFoundError, f"Enabled category not found: external id {ROOT_KEY!r}"):
            service.categories.count(external_ids=["a", ROOT_KEY], strict=True)

    def test_each_enabled_value(self, service: TaxomeshService) -> None:
        s = _store(service)
        with _raises(TaxomeshCategoryNotFoundError, "Enabled category not found: external id 'c'"):
            service.categories.list(external_ids=["a", "c"], strict=True)
        with _raises(TaxomeshCategoryNotFoundError, "Disabled category not found: external id 'a'"):
            service.categories.get_many_by_external_id(["a", "c"], enabled=False, strict=True)
        with _raises(TaxomeshCategoryNotFoundError, f"Enabled category not found: {s.category_c.category_id}"):
            service.categories.get_many([s.category_c], enabled=True, strict=True)
        assert service.categories.list(external_ids=["c"], enabled=False, strict=True) == (s.category_c,)

    def test_a_call_given_no_keys_ignores_the_flag(self, service: TaxomeshService) -> None:
        s = _store(service)
        assert service.categories.list(parent=s.jazz, strict=True) == service.categories.list(parent=s.jazz)
        assert service.categories.count(strict=True) == service.categories.count()


class TestTags:
    """``strict`` on ``tags.get_many``: a tag has no ``enabled``, so its message has one form."""

    def test_an_absent_tag_raises(self, service: TaxomeshService) -> None:
        s = _store(service)
        with _raises(TaxomeshTagNotFoundError, f"Tag not found: {s.deleted}"):
            service.tags.get_many([s.live, s.deleted], strict=True)
        assert service.tags.get_many([s.live], strict=True) == {s.live.tag_id: s.live}


class TestReads:
    """The check reads nothing more than the member does without it."""

    def test_a_listing_that_raises_reads_the_identifiers_only(self, counting_service: CountedService) -> None:
        svc, reads = counting_service.service, counting_service.reads
        _store(svc)
        counting_service.cold()

        with pytest.raises(TaxomeshItemNotFoundError):
            svc.items.list(external_ids=["a", "c"], strict=True, limit=1)

        assert reads.calls == ["get_many_item_ids_by_external_id"]

    def test_get_many_reads_as_without_the_flag(self, counting_service: CountedService) -> None:
        svc, reads = counting_service.service, counting_service.reads
        s = _store(svc)
        keys: list[Item | UUID] = [s.item_a, uuid4()]
        counting_service.cold()
        svc.items.get_many(keys)
        without = list(reads.calls)
        counting_service.cold()

        with pytest.raises(TaxomeshItemNotFoundError):
            svc.items.get_many(keys, strict=True)

        assert reads.calls == without
