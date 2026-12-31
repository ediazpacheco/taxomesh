"""On Django, a category write costs the same whatever the store holds beside the rows that it touches.

``DjangoRepository`` has the optional members that find the last link, so a write finds the last position
under a parent, or among the root categories, without the other links. It has
the optional member ``list_categories_by_name``, so a service finds the implicit root without the other
categories.
"""

from collections.abc import Callable
from typing import Final
from unittest.mock import patch
from uuid import uuid4

import pytest

django = pytest.importorskip("django", reason="Django is not installed")

from django.db import connection  # noqa: E402
from django.test.utils import CaptureQueriesContext  # noqa: E402

from taxomesh.adapters.repositories.django_repository import DjangoRepository  # noqa: E402
from taxomesh.application.service import TaxomeshService  # noqa: E402
from taxomesh.domain.constants import ROOT_CATEGORY_NAME  # noqa: E402
from taxomesh.exceptions import TaxomeshRepositoryError  # noqa: E402
from tests.contrib.django.test_django_page_queries import rows_built  # noqa: E402

pytestmark = pytest.mark.django_db

# Two sizes far enough apart that a cost for each category shows.
SIZES: Final[tuple[int, int]] = (5, 60)


def _call(svc: TaxomeshService, name: str) -> Callable[[], object]:
    """Store what the write needs, and return the write."""
    categories = svc.categories
    if name == "create":
        return lambda: categories.create("Created")
    if name == "build a service":
        return lambda: TaxomeshService(repository=DjangoRepository())
    parent, child = categories.create("Parent"), categories.create("Child")
    if name == "add_parent":
        busy = categories.get_by_slug("busy")
        assert busy is not None
        return lambda: categories.add_parent(child, busy)
    categories.add_parent(child, parent)
    if name == "remove_parent":
        return lambda: categories.remove_parent(child, parent)
    return lambda: categories.delete(parent)


@pytest.mark.parametrize("name", ["create", "add_parent", "remove_parent", "delete", "build a service"])
def test_the_cost_does_not_grow_with_the_store(name: str) -> None:
    svc = TaxomeshService(repository=DjangoRepository())
    busy = svc.categories.create("Busy", slug="busy")
    costs, stored = [], 0
    for size in SIZES:
        for n in range(stored, size):
            svc.categories.create(f"Top level {n}")
            svc.categories.add_parent(svc.categories.create(f"Child {n}"), busy, sort_index=n)
        stored = size
        write = _call(svc, name)
        with rows_built() as built, CaptureQueriesContext(connection) as queries:
            write()
        costs.append((dict(built), len(queries.captured_queries)))

    assert costs[0] == costs[1]


def test_a_deleted_parent_moves_its_children_in_one_write() -> None:
    svc = TaxomeshService(repository=DjangoRepository())
    counts = []
    for size in SIZES:
        parent = svc.categories.create(f"Parent of {size}")
        for n in range(size):
            svc.categories.add_parent(svc.categories.create(f"Child {n} of {size}"), parent, sort_index=n)
        with CaptureQueriesContext(connection) as queries:
            svc.categories.delete(parent)
        counts.append(len(queries.captured_queries))

    assert counts[0] == counts[1]


@pytest.mark.parametrize(
    ("read", "index"),
    [
        (lambda r: r.find_last_category_parent_link(uuid4()), "taxomesh_catlink_par_sort_idx"),
        (lambda r: r.list_categories_by_name(ROOT_CATEGORY_NAME), "taxomesh_category_name_idx"),
    ],
    ids=["last link", "by name"],
)
def test_an_index_serves_the_lookup(read: Callable[[DjangoRepository], object], index: str) -> None:
    if connection.vendor != "sqlite":
        pytest.skip("the plan is read on SQLite")
    with CaptureQueriesContext(connection) as queries:
        read(DjangoRepository())
    assert len(queries.captured_queries) == 1
    with connection.cursor() as cursor:
        cursor.execute(f"EXPLAIN QUERY PLAN {queries.captured_queries[0]['sql']}")
        plan = " ".join(str(row[-1]) for row in cursor.fetchall())

    assert index in plan
    assert "USE TEMP B-TREE" not in plan


def test_a_database_error_is_a_repository_error() -> None:
    repository = DjangoRepository()
    with (
        patch.object(repository._parent_links, "get_queryset", side_effect=django.db.DatabaseError("db down")),
        pytest.raises(TaxomeshRepositoryError, match="db down"),
    ):
        repository.find_last_category_parent_link(uuid4())
    with (
        patch.object(repository._categories, "get_queryset", side_effect=django.db.DatabaseError("db down")),
        pytest.raises(TaxomeshRepositoryError, match="db down"),
    ):
        repository.list_categories_by_name("Jazz")
