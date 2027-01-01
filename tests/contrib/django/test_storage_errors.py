"""A database failure leaves every member of the three collections as a ``TaxomeshRepositoryError``.

Each case builds a service over Django, stores a few rows, then makes every query fail and calls one
member. The error is a ``TaxomeshRepositoryError`` and its cause is the database's own error.
"""

from collections.abc import Callable, Iterator
from dataclasses import dataclass
from unittest.mock import patch

import pytest

pytest.importorskip("django", reason="Django is not installed")

from django.db import OperationalError
from django.db.models.sql.compiler import SQLCompiler, SQLInsertCompiler

from taxomesh import TaxomeshService
from taxomesh.adapters.repositories.django_repository import DjangoRepository
from taxomesh.domain.models import Category, Item, Tag
from taxomesh.exceptions import TaxomeshRepositoryError

pytestmark = pytest.mark.django_db


@dataclass(frozen=True)
class Rows:
    """The rows the cases name: categories c and p, items i and j, j in p, and tag t."""

    c: Category
    p: Category
    i: Item
    j: Item
    t: Tag


_Case = Callable[[TaxomeshService, Rows], object]

# Each member of the collections, with the rows it needs. A write reads its rows first, so a read
# that fails stops it before it writes.
_CASES: dict[str, _Case] = {
    "categories.get": lambda s, r: s.categories.get(r.c.category_id),
    "categories.get_many": lambda s, r: s.categories.get_many([r.c.category_id]),
    "categories.get_by_slug": lambda s, r: s.categories.get_by_slug("c"),
    "categories.get_by_external_id": lambda s, r: s.categories.get_by_external_id("x"),
    "categories.get_many_by_external_id": lambda s, r: s.categories.get_many_by_external_id(["x"]),
    "categories.get_many_by_slug": lambda s, r: s.categories.get_many_by_slug(["c"]),
    "categories.list": lambda s, r: s.categories.list(),
    "categories.list_roots": lambda s, r: s.categories.list_roots(),
    "categories.search": lambda s, r: s.categories.search("c"),
    "categories.create": lambda s, r: s.categories.create(name="n"),
    "categories.update": lambda s, r: s.categories.update(r.c, name="c2"),
    "categories.add_parent": lambda s, r: s.categories.add_parent(r.c, r.p),
    "categories.remove_parent": lambda s, r: s.categories.remove_parent(r.c, r.p),
    "categories.move": lambda s, r: s.categories.move(r.c, from_parent=None, to_parent=r.p),
    "categories.reorder": lambda s, r: s.categories.reorder(None, [r.c, r.p]),
    "categories.delete": lambda s, r: s.categories.delete(r.c),
    "items.get": lambda s, r: s.items.get(r.i.item_id),
    "items.get_many": lambda s, r: s.items.get_many([r.i.item_id]),
    "items.get_by_slug": lambda s, r: s.items.get_by_slug("i"),
    "items.get_by_external_id": lambda s, r: s.items.get_by_external_id("x"),
    "items.get_many_by_external_id": lambda s, r: s.items.get_many_by_external_id(["x"]),
    "items.get_many_by_slug": lambda s, r: s.items.get_many_by_slug(["i"]),
    "items.list": lambda s, r: s.items.list(),
    "items.search": lambda s, r: s.items.search("i"),
    "items.create": lambda s, r: s.items.create(name="n"),
    "items.update": lambda s, r: s.items.update(r.i, name="i2"),
    "items.add_to_category": lambda s, r: s.items.add_to_category(r.i, r.p),
    "items.remove_from_category": lambda s, r: s.items.remove_from_category(r.j, r.p),
    "items.move": lambda s, r: s.items.move(r.j, from_category=r.p, to_category=r.c),
    "items.reorder": lambda s, r: s.items.reorder(r.p, [r.j]),
    "items.add_tag": lambda s, r: s.items.add_tag(r.i, r.t),
    "items.remove_tag": lambda s, r: s.items.remove_tag(r.i, r.t),
    "items.add_relation": lambda s, r: s.items.add_relation(r.i, r.j, "x"),
    "items.remove_relation": lambda s, r: s.items.remove_relation(r.i, r.j, "x"),
    "items.list_relation_links": lambda s, r: s.items.list_relation_links(r.i),
    "items.list_related_items": lambda s, r: s.items.list_related_items(r.i),
    "items.get_many_related_items": lambda s, r: s.items.get_many_related_items([r.i]),
    "items.delete": lambda s, r: s.items.delete(r.i),
    "tags.get": lambda s, r: s.tags.get(r.t.tag_id),
    "tags.get_many": lambda s, r: s.tags.get_many([r.t.tag_id]),
    "tags.list": lambda s, r: s.tags.list(),
    "tags.list_for_item": lambda s, r: s.tags.list(item=r.i),
    "tags.create": lambda s, r: s.tags.create(name="n"),
    "tags.update": lambda s, r: s.tags.update(r.t, name="t2"),
    "tags.delete": lambda s, r: s.tags.delete(r.t),
}


@pytest.fixture
def service() -> TaxomeshService:
    return TaxomeshService(DjangoRepository(), cache_ttl=0)


@pytest.fixture
def rows(service: TaxomeshService) -> Rows:
    c = service.categories.create(name="c")
    p = service.categories.create(name="p")
    i = service.items.create(name="i")
    j = service.items.create(name="j")
    t = service.tags.create(name="t")
    service.items.add_to_category(j, p)
    return Rows(c=c, p=p, i=i, j=j, t=t)


def _fail(*_args: object, **_kwargs: object) -> object:
    raise OperationalError("no such table")


@pytest.fixture
def queries_fail() -> Iterator[None]:
    with (
        patch.object(SQLCompiler, "execute_sql", _fail),
        patch.object(SQLInsertCompiler, "execute_sql", _fail),
    ):
        yield


@pytest.mark.parametrize("case", _CASES)
def test_a_database_error_is_a_repository_error(
    case: str, service: TaxomeshService, rows: Rows, queries_fail: None
) -> None:
    with pytest.raises(TaxomeshRepositoryError) as caught:
        _CASES[case](service, rows)
    assert isinstance(caught.value.__cause__, OperationalError)
