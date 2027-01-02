"""The three autocompletes of the admin page their rows in a fixed order: the name, then the identifier.

A select asks for its rows a page at a time. With no order, the database can answer each page in
another order, so a row can show on two pages and another on none.
"""

import json
import warnings
from uuid import uuid4

import pytest

django = pytest.importorskip("django", reason="Django is not installed")

from django.contrib import admin as django_admin  # noqa: E402
from django.core.paginator import UnorderedObjectListWarning  # noqa: E402
from django.db.models import Model  # noqa: E402
from django.test import Client  # noqa: E402

from taxomesh.contrib.django.models import CategoryModel, ItemModel, TagModel  # noqa: E402

pytestmark = pytest.mark.django_db

# Django's autocomplete answers 20 rows a page, so these rows fill two pages and a part of a third.
ROWS = 45
# An inline of the admin whose select lists the model, and the field of that select.
SELECTS: dict[type[Model], tuple[str, str]] = {
    CategoryModel: ("categoryparentlinkmodel", "parent_category"),
    ItemModel: ("itemcategorylinkmodel", "item"),
    TagModel: ("itemtaglinkmodel", "tag"),
}


def _pages(client: Client, model: type[Model]) -> list[list[str]]:
    """Return the identifiers that each page of the model's autocomplete answers, until the last page."""
    model_name, field_name = SELECTS[model]
    query: dict[str, str | int] = {
        "app_label": "taxomesh_contrib_django",
        "model_name": model_name,
        "field_name": field_name,
        "term": "",
    }
    pages: list[list[str]] = []
    more = True
    while more:
        answer = json.loads(client.get("/admin/autocomplete/", {**query, "page": len(pages) + 1}).content)
        pages.append([result["id"] for result in answer["results"]])
        more = answer["pagination"]["more"]
    return pages


@pytest.mark.parametrize("model", SELECTS, ids=lambda model: model.__name__)
class TestAutocompleteOrder:
    def test_the_pages_hold_each_row_once_by_name_and_then_by_identifier(
        self, admin_client: Client, model: type[Model]
    ) -> None:
        """Many rows share a name, so only the identifier decides their order."""
        names = {uuid4(): f"name {number % 3}" for number in range(ROWS)}
        for identifier, name in names.items():
            model._default_manager.create(pk=identifier, name=name)
        expected = [
            str(identifier)
            for identifier in sorted(names, key=lambda identifier: (names[identifier], str(identifier)))
        ]

        with warnings.catch_warnings():
            warnings.simplefilter("error", UnorderedObjectListWarning)
            pages = _pages(admin_client, model)

        assert len(pages) == 3
        assert [identifier for page in pages for identifier in page] == expected

    def test_the_change_list_has_the_same_order(self, model: type[Model]) -> None:
        identifier = model._meta.pk
        assert identifier is not None
        assert django_admin.site.get_model_admin(model).ordering == ("name", identifier.name)
