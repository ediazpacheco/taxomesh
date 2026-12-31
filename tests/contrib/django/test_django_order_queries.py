"""A reorder or a move on Django runs a number of queries that does not grow with the links it orders.

``items.reorder``, ``items.move``, ``categories.reorder`` and ``categories.move`` store the links that
they order through the optional batch writes of the port. ``DjangoRepository`` stores a batch in one
statement, or in as many as the database's limit on parameters needs.
"""

from collections.abc import Callable

import pytest

pytest.importorskip("django", reason="Django is not installed")

from django.db import connection
from django.test.utils import CaptureQueriesContext

from taxomesh import Category, Item, TaxomeshService
from taxomesh.adapters.repositories.django_repository import DjangoRepository

pytestmark = pytest.mark.django_db

# The most queries that a reorder of any size runs: the block's savepoint and lock, two reads and one write.
MAX_REORDER_QUERIES = 10

# A parameter limit that a batch of 50 links passes, at three parameters for each link.
LOW_LIMIT = 60


class Shelf:
    """A parent that holds ``size`` items and ``size`` categories, and one entity of each kind outside it."""

    def __init__(self, size: int) -> None:
        self.svc = TaxomeshService(DjangoRepository(), cache_ttl=0)
        self.parent, self.other = self.svc.categories.create("Parent"), self.svc.categories.create("Other")
        self.items: list[Item] = [self.svc.items.create(f"Item {n}") for n in range(size)]
        self.children: list[Category] = [self.svc.categories.create(f"Child {n}") for n in range(size)]
        for item, child in zip(self.items, self.children, strict=True):
            self.svc.items.add_to_category(item, self.parent)
            self.svc.categories.add_parent(child, self.parent)
        self.item, self.child = self.svc.items.create("Moved item"), self.svc.categories.create("Moved child")
        self.svc.items.add_to_category(self.item, self.other)
        self.svc.categories.add_parent(self.child, self.other)


WRITES: dict[str, Callable[[Shelf], object]] = {
    "items.reorder": lambda s: s.svc.items.reorder(s.parent, s.items[::-1]),
    "categories.reorder": lambda s: s.svc.categories.reorder(s.parent, s.children[::-1]),
    "items.move": lambda s: s.svc.items.move(s.item, from_category=s.other, to_category=s.parent, before=s.items[0]),
    "categories.move": lambda s: s.svc.categories.move(
        s.child, from_parent=s.other, to_parent=s.parent, before=s.children[0]
    ),
}


def _queries(write: str, shelf: Shelf) -> int:
    """Return the number of queries that the write runs."""
    with CaptureQueriesContext(connection) as captured:
        WRITES[write](shelf)
    return len(captured)


@pytest.mark.parametrize("write", WRITES)
def test_the_queries_do_not_grow_with_the_links(write: str) -> None:
    small, large = _queries(write, Shelf(5)), _queries(write, Shelf(50))

    assert small == large
    if write.endswith("reorder"):
        assert large <= MAX_REORDER_QUERIES


@pytest.mark.skipif(connection.vendor != "sqlite", reason="only SQLite limits the parameters of one statement")
@pytest.mark.parametrize("write", WRITES)
def test_a_batch_past_the_parameter_limit_takes_more_statements(write: str, monkeypatch: pytest.MonkeyPatch) -> None:
    shelf = Shelf(50)
    monkeypatch.setattr(type(connection.features), "max_query_params", LOW_LIMIT)

    with CaptureQueriesContext(connection) as captured:
        WRITES[write](shelf)

    inserts = [query for query in captured.captured_queries if query["sql"].startswith("INSERT")]
    assert len(inserts) == 3
    if write.startswith("items"):
        expected = shelf.items[::-1] if write.endswith("reorder") else [shelf.item, *shelf.items]
        assert [row.name for row in shelf.svc.items.list(category=shelf.parent)] == [row.name for row in expected]
    else:
        children = shelf.children[::-1] if write.endswith("reorder") else [shelf.child, *shelf.children]
        assert [row.name for row in shelf.svc.categories.list(parent=shelf.parent)] == [row.name for row in children]
