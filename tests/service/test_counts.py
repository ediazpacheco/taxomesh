"""``count(...)`` is ``len(list(...))`` for the same arguments, and raises what ``list`` raises.

``items.count`` and ``categories.count`` take the arguments of their ``list`` except ``limit`` and
``offset``, with the same defaults. Every test runs on the four backends of the ``service`` fixture.
"""

from collections.abc import Callable
from typing import Any
from uuid import uuid4

import pytest

from taxomesh import TaxomeshService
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
