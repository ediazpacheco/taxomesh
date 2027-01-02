"""A Django read of many rows builds the rows of taxomesh, and no Django model object.

A Django model object for each stored row costs a large part of the time of a large read, and the
adapter only copied its fields. So the listings, the batch lookups and the pages by name read the
fields alone. Django sends its ``post_init`` signal once for each model object, and the tests count
these signals. The rows must equal the rows that the model objects give.
"""

from collections.abc import Callable, Iterator, Mapping, Sequence
from contextlib import contextmanager
from datetime import UTC, datetime
from typing import Final
from uuid import UUID

import pytest

pytest.importorskip("django", reason="Django is not installed")

from django.db import connection, models
from django.db.models.signals import post_init
from pydantic import ValidationError

from taxomesh import TaxomeshService
from taxomesh.adapters.repositories.django_repository import DjangoRepository
from taxomesh.contrib.django.models import (
    CategoryModel,
    CategoryParentLinkModel,
    ItemCategoryLinkModel,
    ItemModel,
    ItemRelationLinkModel,
    TagModel,
)
from taxomesh.domain.constants import MAX_ITEM_NAME_LENGTH
from taxomesh.domain.models import Category, CategoryParentLink, Item, ItemCategoryLink, ItemRelationLink, Tag
from taxomesh.domain.models.base import ModelBase
from taxomesh.domain.types import FrozenDict, FrozenList

pytestmark = pytest.mark.django_db

# Metadata with a dict and a list below the root categories, and each kind of JSON value.
METADATA: Final = {"b": {"year": 1959, "rating": 4.5}, "a": [1, [True, None], {"label": "Año"}], "empty": {}}

# How many entities of each kind the store holds.
SIZE: Final[int] = 4

type Read = Callable[[DjangoRepository], Sequence[ModelBase]]


@contextmanager
def model_objects() -> Iterator[list[str]]:
    """List the class name of each Django model object that the block builds."""
    built: list[str] = []

    def record(sender: type[models.Model], **kwargs: object) -> None:
        built.append(sender.__name__)

    post_init.connect(record)
    try:
        yield built
    finally:
        post_init.disconnect(record)


@pytest.fixture(autouse=True)
def stored() -> None:
    """Store rows with every field set, and links whose order is not the order of storage."""
    service = TaxomeshService(DjangoRepository())
    categories = [
        service.categories.create(
            f"Category {n}",
            description=f"About {n}",
            external_id=f"category-{n}",
            slug=f"category-{n}",
            metadata=METADATA,
        )
        for n in reversed(range(SIZE))
    ]
    items = [
        service.items.create(f"Item {n}", external_id=f"item-{n}", slug=f"item-{n}", metadata=METADATA)
        for n in reversed(range(SIZE))
    ]
    service.items.create("No external id")
    tag = service.tags.create("Live", metadata=METADATA)
    for n, (category, item) in enumerate(zip(categories, items, strict=True)):
        service.items.add_to_category(item, category, sort_index=SIZE - n)
        service.items.add_to_category(item, categories[0], sort_index=SIZE - n)
        service.items.add_tag(item, tag)
        if n:
            service.categories.add_parent(category, categories[0], sort_index=SIZE - n)
            service.items.add_relation(items[0], item, "covers", sort_index=SIZE - n, metadata=METADATA)
    service.items.update(items[0], name="Item renamed")
    service.items.update(items[1], enabled=False)
    service.categories.update(categories[1], enabled=False)
    ItemModel.objects.filter(external_id="item-2").update(
        created_at=datetime(1959, 8, 17, 12, 30, 15, 250, tzinfo=UTC)
    )


def ids(model: type[models.Model]) -> list[UUID]:
    """Return the primary key of each stored row of ``model``."""
    return list(model._default_manager.values_list("pk", flat=True))


def rows_of[R: ModelBase](row_type: type[R], stored_rows: "models.QuerySet[models.Model]") -> list[R]:
    """Return the rows that the Django model objects of a query give, each field from the attribute of its name."""
    return [row_type.model_validate(row, from_attributes=True) for row in stored_rows]


def by_key[R: ModelBase](answer: Mapping[UUID, R] | Mapping[str, R], key: str) -> list[R]:
    """Return the rows of a batch lookup, by name, after a check that each one is under its own key."""
    assert all(getattr(row, key) == value for value, row in answer.items())
    return sorted(answer.values(), key=lambda row: str(getattr(row, "name", "")))


CATEGORIES = CategoryModel.objects.order_by("name", "category_id")
ITEMS = ItemModel.objects.order_by("name", "item_id")
PARENT_LINKS = CategoryParentLinkModel.objects.order_by("parent_category_id", "sort_index", "category_id")
ITEM_CATEGORY_LINKS = ItemCategoryLinkModel.objects.order_by("category_id", "sort_index", "item_id")
RELATIONS = ItemRelationLinkModel.objects.order_by("source_item_id", "relation_type", "sort_index", "target_item_id")

# Each read, the type of its rows, and the query that gives the same rows as model objects.
READS: dict[str, tuple[Read, type[ModelBase], "models.QuerySet[models.Model]"]] = {
    "list_categories": (lambda r: r.list_categories(enabled=None), Category, CATEGORIES),
    "list_categories-enabled": (lambda r: r.list_categories(), Category, CATEGORIES.filter(enabled=True)),
    "list_categories_page": (
        lambda r: r.list_categories_page(enabled=None, offset=1, limit=2),
        Category,
        CATEGORIES.exclude(name="__root__")[1:3],
    ),
    "get_many_categories_by_id": (
        lambda r: by_key(r.get_many_categories_by_id(ids(CategoryModel)), "category_id"),
        Category,
        CATEGORIES,
    ),
    "get_many_categories_by_external_id": (
        lambda r: by_key(r.get_many_categories_by_external_id([f"category-{n}" for n in range(SIZE)]), "external_id"),
        Category,
        CATEGORIES.exclude(external_id=None),
    ),
    "get_many_categories_by_slug": (
        lambda r: by_key(r.get_many_categories_by_slug([f"category-{n}" for n in range(SIZE)]), "slug"),
        Category,
        CATEGORIES.exclude(slug=""),
    ),
    "list_items": (lambda r: r.list_items(enabled=None), Item, ITEMS),
    "list_items-disabled": (lambda r: r.list_items(enabled=False), Item, ITEMS.filter(enabled=False)),
    "list_items_page": (lambda r: r.list_items_page(enabled=None, offset=1, limit=2), Item, ITEMS[1:3]),
    "get_many_items_by_id": (lambda r: by_key(r.get_many_items_by_id(ids(ItemModel)), "item_id"), Item, ITEMS),
    "get_many_items_by_external_id": (
        lambda r: by_key(r.get_many_items_by_external_id([f"item-{n}" for n in range(SIZE)]), "external_id"),
        Item,
        ITEMS.exclude(external_id=None),
    ),
    "get_many_items_by_slug": (
        lambda r: by_key(r.get_many_items_by_slug([f"item-{n}" for n in range(SIZE)]), "slug"),
        Item,
        ITEMS.exclude(slug=""),
    ),
    "list_tags": (lambda r: r.list_tags(), Tag, TagModel.objects.all()),
    "get_many_tags_by_id": (
        lambda r: by_key(r.get_many_tags_by_id(ids(TagModel)), "tag_id"),
        Tag,
        TagModel.objects.all(),
    ),
    "list_category_parent_links": (lambda r: r.list_category_parent_links(), CategoryParentLink, PARENT_LINKS),
    "list_item_category_links": (lambda r: r.list_item_category_links(), ItemCategoryLink, ITEM_CATEGORY_LINKS),
    "list_item_relation_links": (
        lambda r: r.list_item_relation_links(ids(ItemModel)),
        ItemRelationLink,
        RELATIONS,
    ),
}


def assert_frozen(value: object) -> None:
    """Assert that every dict and list in ``value`` refuses a change."""
    if isinstance(value, dict):
        assert type(value) is FrozenDict
        for item in value.values():
            assert_frozen(item)
    elif isinstance(value, list):
        assert type(value) is FrozenList
        for item in value:
            assert_frozen(item)


@pytest.mark.parametrize("name", READS)
def test_a_read_of_many_rows_builds_no_model_object(name: str) -> None:
    read, _, _ = READS[name]
    with model_objects() as built:
        rows = read(DjangoRepository())
    assert rows
    assert built == []


@pytest.mark.parametrize(
    "call",
    [
        lambda service: service.load_graph().roots,
        lambda service: service.items.search("item"),
        lambda service: service.categories.search("category"),
    ],
    ids=["graph", "items.search", "categories.search"],
)
def test_the_graph_and_a_search_build_no_model_object(call: Callable[[TaxomeshService], Sequence[object]]) -> None:
    service = TaxomeshService(DjangoRepository())
    with model_objects() as built:
        assert call(service)
    assert built == []


@pytest.mark.parametrize("name", READS)
def test_a_read_returns_the_rows_that_the_model_objects_give(name: str) -> None:
    read, row_type, stored_rows = READS[name]
    rows = read(DjangoRepository())
    # .all() makes a new query: these are module constants, and a query keeps the rows it read.
    expected = rows_of(row_type, stored_rows.all())
    assert rows == expected
    assert [repr(row) for row in rows] == [repr(row) for row in expected]
    for row in rows:
        assert type(row) is row_type
        if isinstance(row, (Category, Item, Tag, ItemRelationLink)):
            assert_frozen(row.metadata)


def test_a_read_that_matches_nothing_is_empty() -> None:
    repository = DjangoRepository()
    ItemRelationLinkModel.objects.all().delete()
    TagModel.objects.all().delete()
    assert repository.list_tags() == []
    assert repository.list_item_relation_links(ids(ItemModel)) == []
    assert repository.get_many_items_by_id([]) == {}


@pytest.mark.skipif(connection.vendor != "sqlite", reason="only SQLite stores a name over the limit of its column")
def test_a_stored_row_that_breaks_a_rule_of_its_model_is_refused() -> None:
    """SQLite stores a text of any length, so the model's own limit is what refuses the row."""
    ItemModel.objects.filter(external_id="item-2").update(name="x" * (MAX_ITEM_NAME_LENGTH + 1))
    with pytest.raises(ValidationError, match="string_too_long"):
        DjangoRepository().list_items(enabled=None)


def test_a_stored_relation_from_an_item_to_itself_is_refused() -> None:
    relation = ItemRelationLinkModel.objects.all()[0]
    ItemRelationLinkModel.objects.filter(pk=relation.pk).update(target_item_id=relation.source_item_id)
    with pytest.raises(ValidationError, match="An item cannot be related to itself"):
        DjangoRepository().list_item_relation_links([relation.source_item_id])
