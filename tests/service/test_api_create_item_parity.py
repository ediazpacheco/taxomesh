"""Item creation from a request schema, on every backend: ``create(**body.model_dump())``."""

import pytest

from taxomesh.application.service import TaxomeshService
from taxomesh.contrib.api.schemas import CreateItemRequest

pytestmark = pytest.mark.django_db


def test_create_multiple_items_without_external_ids(service: TaxomeshService) -> None:
    """Omitted external IDs remain unset and do not conflict on any backend."""
    first = service.items.create(**CreateItemRequest(name="First item").model_dump())
    second = service.items.create(**CreateItemRequest(name="Second item").model_dump())

    assert first.item_id != second.item_id
    assert first.external_id is None
    assert second.external_id is None
    assert service.items[first.item_id] == first
    assert service.items[second.item_id] == second


def test_create_passes_every_field_of_the_request(service: TaxomeshService) -> None:
    """The fields of the create schema are the member's parameters, so the dump is the call."""
    body = CreateItemRequest(name="Kind of Blue", slug="kind-of-blue", external_id="kob", metadata={"year": 1959})
    item = service.items.create(**body.model_dump())

    assert (item.name, item.slug, item.external_id, item.metadata) == (
        "Kind of Blue",
        "kind-of-blue",
        "kob",
        {"year": 1959},
    )
