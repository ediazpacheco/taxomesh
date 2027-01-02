"""A request, from its schema to the service, and its error to a status.

An endpoint validates a request with a schema, calls the member of the service, and maps an error
with ``errors.to_status_and_body``. These tests follow that path for the cases where the three meet: the
status of an error that a request can cause, and what a schema leaves to its default.
"""

from pathlib import Path
from uuid import uuid4

import pytest
from pydantic import BaseModel

from taxomesh.adapters.repositories.json_repository import JsonRepository
from taxomesh.application.service import TaxomeshService
from taxomesh.contrib.api import serializers
from taxomesh.contrib.api.errors import to_status_and_body
from taxomesh.contrib.api.schemas import (
    AddCategoryParentRequest,
    SearchCategoriesRequest,
    SearchItemsRequest,
    UpdateCategoryRequest,
    UpdateItemRequest,
)
from taxomesh.domain.models import Category
from taxomesh.exceptions import (
    TaxomeshCategoryNotFoundError,
    TaxomeshDuplicateExternalIdError,
    TaxomeshItemNotFoundError,
    TaxomeshValidationError,
    TaxomeshVersionConflictError,
)


class TestAnUpdateRequestThatConflictsMapsTo409:
    """An external id that another row holds, and a stale ``expected_version``, are conflicts."""

    def test_a_category_external_id_that_another_category_holds(self, tmp_path: Path) -> None:
        # A stored backend: the conflict is the repository's to raise.
        service = TaxomeshService(repository=JsonRepository(tmp_path / "conflict.json"))
        service.categories.create(name="A", external_id="shared")
        target = service.categories.create(name="B")
        body = UpdateCategoryRequest(external_id="shared")

        with pytest.raises(TaxomeshDuplicateExternalIdError) as raised:
            service.categories.update(target.category_id, **body.model_dump(exclude_unset=True))

        assert to_status_and_body(raised.value)[0] == 409

    def test_an_item_external_id_that_another_item_holds(self, tmp_path: Path) -> None:
        service = TaxomeshService(repository=JsonRepository(tmp_path / "conflict.json"))
        service.items.create(name="A", external_id="shared")
        target = service.items.create(name="B")
        body = UpdateItemRequest(external_id="shared")

        with pytest.raises(TaxomeshDuplicateExternalIdError) as raised:
            service.items.update(target.item_id, **body.model_dump(exclude_unset=True))

        assert to_status_and_body(raised.value)[0] == 409

    def test_the_update_requests_leave_expected_version_to_none(self) -> None:
        """Omitted, it makes no comparison, as in the Python API."""
        assert UpdateCategoryRequest().expected_version is None
        assert UpdateItemRequest().expected_version is None

    def test_a_category_update_at_a_stale_version(self, service: TaxomeshService) -> None:
        category = service.categories.create(name="A")
        first = UpdateCategoryRequest(name="B", expected_version=0)
        service.categories.update(category.category_id, **first.model_dump(exclude_unset=True))
        stale = UpdateCategoryRequest(name="C", expected_version=0)

        with pytest.raises(TaxomeshVersionConflictError) as raised:
            service.categories.update(category.category_id, **stale.model_dump(exclude_unset=True))

        assert to_status_and_body(raised.value)[0] == 409
        assert service.categories[category.category_id].name == "B"

    def test_an_item_update_at_a_stale_version(self, service: TaxomeshService) -> None:
        item = service.items.create(name="A")
        first = UpdateItemRequest(name="B", expected_version=0)
        service.items.update(item.item_id, **first.model_dump(exclude_unset=True))
        stale = UpdateItemRequest(name="C", expected_version=0)

        with pytest.raises(TaxomeshVersionConflictError) as raised:
            service.items.update(item.item_id, **stale.model_dump(exclude_unset=True))

        assert to_status_and_body(raised.value)[0] == 409
        assert service.items[item.item_id].name == "B"


class TestAWriteAddressedToTheRootMapsTo404:
    """The identifier of the implicit root is not found, and the body says which identifier."""

    def test_an_update(self, service: TaxomeshService) -> None:
        body = UpdateCategoryRequest(name="x")
        with pytest.raises(TaxomeshCategoryNotFoundError) as raised:
            service.categories.update(service._root_id, **body.model_dump(exclude_unset=True))
        status, answer = to_status_and_body(raised.value)
        assert status == 404
        assert str(service._root_id) in answer["detail"]

    def test_a_delete(self, service: TaxomeshService) -> None:
        with pytest.raises(TaxomeshCategoryNotFoundError) as raised:
            service.categories.delete(service._root_id)
        status, answer = to_status_and_body(raised.value)
        assert status == 404
        assert str(service._root_id) in answer["detail"]

    def test_a_new_parent(self, service: TaxomeshService) -> None:
        category = service.categories.create(name="Alpha")
        body = AddCategoryParentRequest(parent_category_id=category.category_id, sort_index=0)
        with pytest.raises(TaxomeshCategoryNotFoundError) as raised:
            service.categories.add_parent(service._root_id, body.parent_category_id, sort_index=body.sort_index)
        status, answer = to_status_and_body(raised.value)
        assert status == 404
        assert str(service._root_id) in answer["detail"]


class TestAPageOfAListing:
    """``limit`` and ``offset`` over HTTP: the JSON of a page, and the status of a refused one."""

    @pytest.fixture
    def shelf(self, service: TaxomeshService) -> Category:
        """A category with five children and five items in it."""
        shelf = service.categories.create(name="Shelf")
        for n in range(5):
            service.categories.add_parent(service.categories.create(name=f"Child {n}"), shelf)
            service.items.add_to_category(service.items.create(name=f"Item {n}"), shelf, sort_index=n)
        return shelf

    def test_a_page_serializes_as_a_slice_of_the_full_list(self, service: TaxomeshService, shelf: Category) -> None:
        items = service.items.list(category=shelf, limit=2, offset=1)
        assert serializers.items_to_list(items) == serializers.items_to_list(service.items.list(category=shelf))[1:3]
        children = service.categories.list(parent=shelf, limit=2, offset=1)
        full = serializers.categories_to_list(service.categories.list(parent=shelf))
        assert serializers.categories_to_list(children) == full[1:3]

    @pytest.mark.parametrize(("limit", "offset"), [(0, 0), (None, -1)], ids=["limit-0", "offset-minus-1"])
    def test_a_refused_page_maps_to_422(self, service: TaxomeshService, limit: int | None, offset: int) -> None:
        for call in (
            lambda: service.items.list(limit=limit, offset=offset),
            lambda: service.categories.list(limit=limit, offset=offset),
        ):
            with pytest.raises(TaxomeshValidationError) as raised:
                call()
            assert to_status_and_body(raised.value)[0] == 422

    def test_a_wrong_address_maps_to_404_even_past_the_end(self, service: TaxomeshService) -> None:
        with pytest.raises(TaxomeshCategoryNotFoundError) as category:
            service.items.list(category=uuid4(), offset=10**6)
        with pytest.raises(TaxomeshItemNotFoundError) as item:
            service.categories.list(item=uuid4(), limit=1)
        assert (to_status_and_body(category.value)[0], to_status_and_body(item.value)[0]) == (404, 404)


SEARCH_SCHEMAS: list[tuple[str, type[BaseModel]]] = [
    ("SearchItemsRequest", SearchItemsRequest),
    ("SearchCategoriesRequest", SearchCategoriesRequest),
]


class TestTheEnabledFieldOfASearchRequest:
    """``enabled`` is a field of the two search schemas, with the member's three states and default.

    A default that changes by mistake passes every test that gives the filter. This one does not
    give it.
    """

    @pytest.mark.parametrize(("label", "schema"), SEARCH_SCHEMAS, ids=[label for label, _ in SEARCH_SCHEMAS])
    def test_enabled_is_three_state_and_defaults_to_enabled(self, label: str, schema: type[BaseModel]) -> None:
        field = schema.model_fields["enabled"]

        assert field.annotation == bool | None, f"{label}.enabled must be bool | None, not {field.annotation}"
        assert field.default is True, f"{label}.enabled must default to True, not {field.default!r}"

    def test_a_search_with_the_fields_of_the_request_filters_by_enabled(self, service: TaxomeshService) -> None:
        shown = service.items.create(name="Blue Train")
        hidden = service.items.create(name="Blue Moon")
        service.items.update(hidden, enabled=False)

        def found(params: SearchItemsRequest) -> set[str]:
            rows = service.items.search(params.query, limit=params.limit, enabled=params.enabled, fuzzy=params.fuzzy)
            return {row.name for row in rows}

        assert found(SearchItemsRequest(query="blue")) == {shown.name}
        assert found(SearchItemsRequest(query="blue", enabled=False)) == {hidden.name}
        assert found(SearchItemsRequest(query="blue", enabled=None)) == {shown.name, hidden.name}
