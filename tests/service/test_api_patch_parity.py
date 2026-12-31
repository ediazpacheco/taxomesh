"""Partial updates from a request schema, on every backend.

An omitted field carries no instruction, so a partial update mentioning a strict subset of an
entity's fields leaves every unmentioned field untouched. The three external-identifier
intents (preserve, replace, clear) are exercised through the item schema on each backend.

An application passes an update schema to the member with ``**body.model_dump(exclude_unset=True)``:
pydantic then gives only the fields that the request set, under the names of the member's
parameters. So the member gets no argument for an omitted field, and leaves it as stored.

These tests live under ``tests/service/`` deliberately: the parametrized ``service``
fixture (in ``tests/service/conftest.py``) runs each test once per backend
(in-memory, JSON, YAML, Django). ``tests/contrib/`` overrides that fixture with an
in-memory-only one, which would leave the other three untested.
"""

import pytest

from taxomesh import TaxomeshVersionConflictError
from taxomesh.application.service import TaxomeshService
from taxomesh.contrib.api.schemas import (
    UpdateCategoryRequest,
    UpdateItemRequest,
    UpdateTagRequest,
)

pytestmark = pytest.mark.django_db


# ---------------------------------------------------------------------------
# Item — the external-identifier intents (preserve / replace / clear)
# ---------------------------------------------------------------------------


def test_item_name_only_update_preserves_external_id(service: TaxomeshService) -> None:
    """Renaming an item leaves its stored external identifier untouched."""
    item = service.items.create(name="Item", external_id="ext-original")
    body = UpdateItemRequest(name="Renamed")
    result = service.items.update(item.item_id, **body.model_dump(exclude_unset=True))
    assert result.name == "Renamed"
    assert result.external_id == "ext-original"


def test_item_explicit_string_replaces_external_id(service: TaxomeshService) -> None:
    """A supplied external identifier string replaces the stored value."""
    item = service.items.create(name="Item", external_id="ext-original")
    result = service.items.update(
        item.item_id, **UpdateItemRequest(external_id="ext-new").model_dump(exclude_unset=True)
    )
    assert result.external_id == "ext-new"


def test_item_explicit_null_clears_external_id(service: TaxomeshService) -> None:
    """An explicit null external identifier clears the stored value."""
    item = service.items.create(name="Item", external_id="ext-original")
    body = UpdateItemRequest(external_id=None)
    result = service.items.update(item.item_id, **body.model_dump(exclude_unset=True))
    assert result.external_id is None


def test_item_empty_body_is_noop(service: TaxomeshService) -> None:
    """A partial update mentioning no fields changes nothing."""
    item = service.items.create(name="Item", external_id="ext-original", slug="the-item")
    body = UpdateItemRequest()
    result = service.items.update(item.item_id, **body.model_dump(exclude_unset=True))
    assert result.name == "Item"
    assert result.external_id == "ext-original"
    assert result.slug == "the-item"
    assert result.enabled is True


def test_item_name_only_update_preserves_every_other_field(service: TaxomeshService) -> None:
    """A single-field item update leaves all unmentioned fields untouched."""
    item = service.items.create(
        name="Item",
        external_id="ext-original",
        slug="the-item",
        metadata={"k": "v"},
    )
    body = UpdateItemRequest(name="Renamed")
    result = service.items.update(item.item_id, **body.model_dump(exclude_unset=True))
    assert result.name == "Renamed"
    assert result.external_id == "ext-original"
    assert result.slug == "the-item"
    assert result.metadata == {"k": "v"}
    assert result.enabled is True


# ---------------------------------------------------------------------------
# Category — subset preservation
# ---------------------------------------------------------------------------


def test_category_name_only_update_preserves_every_other_field(service: TaxomeshService) -> None:
    """A single-field category update leaves all unmentioned fields untouched."""
    category = service.categories.create(
        name="Fiction",
        description="All fiction",
        slug="fiction",
        metadata={"k": "v"},
    )
    result = service.categories.update(
        category.category_id, **UpdateCategoryRequest(name="Novels").model_dump(exclude_unset=True)
    )
    assert result.name == "Novels"
    assert result.description == "All fiction"
    assert result.slug == "fiction"
    assert result.metadata == {"k": "v"}


# ---------------------------------------------------------------------------
# Tag — subset preservation
# ---------------------------------------------------------------------------


def test_tag_name_only_update_preserves_metadata(service: TaxomeshService) -> None:
    """Renaming a tag leaves its stored metadata untouched.

    Until the tag-update schema carried ``metadata``, this passed for a weaker reason than it
    appears to: the request had no metadata to pass on, so "untouched" was vacuously true. The
    schema can now express the field, so the omission is a real instruction being honoured.
    """
    tag = service.tags.create(name="scifi", metadata={"k": "v"})
    body = UpdateTagRequest(name="sci-fi")
    result = service.tags.update(tag.tag_id, **body.model_dump(exclude_unset=True))
    assert result.name == "sci-fi"
    assert result.metadata == {"k": "v"}


def test_tag_metadata_only_update_preserves_name(service: TaxomeshService) -> None:
    """The inverse subset: replacing metadata alone leaves the stored name untouched.

    Asserted by reading the tag back through ``service.tags[...]`` rather than trusting the
    returned object: three of the four repositories return the same instance that they store,
    so a return-value assertion would pass on those three even if nothing were persisted.
    """
    tag = service.tags.create(name="scifi", metadata={"k": "v"})
    body = UpdateTagRequest(metadata={"k": "w"})
    service.tags.update(tag.tag_id, **body.model_dump(exclude_unset=True))
    stored = service.tags[tag.tag_id]
    assert stored.name == "scifi"
    assert stored.metadata == {"k": "w"}


# ---------------------------------------------------------------------------
# expected_version: a condition, passed on like a field
# ---------------------------------------------------------------------------


def test_expected_version_passes_as_the_condition_of_the_update(service: TaxomeshService) -> None:
    """A request that gives the stored version updates; one that gives another version is refused."""
    item = service.items.create(name="Item")
    current = UpdateItemRequest(name="Renamed", expected_version=item.version)
    renamed = service.items.update(item.item_id, **current.model_dump(exclude_unset=True))
    assert renamed.name == "Renamed"

    stale = UpdateItemRequest(name="Again", expected_version=item.version)
    with pytest.raises(TaxomeshVersionConflictError):
        service.items.update(item.item_id, **stale.model_dump(exclude_unset=True))
    assert service.items[item.item_id].name == "Renamed"


def test_a_null_expected_version_makes_no_comparison(service: TaxomeshService) -> None:
    """``"expected_version": null`` is passed on as ``None``, which compares nothing."""
    category = service.categories.create(name="Fiction")
    body = UpdateCategoryRequest.model_validate({"name": "Novels", "expected_version": None})
    assert service.categories.update(category.category_id, **body.model_dump(exclude_unset=True)).name == "Novels"
