"""On Django, placing an item last costs the same in a category of any size.

``DjangoRepository`` implements ``TaxomeshLastPlacementRepositoryBase``. So ``items.place_in`` with
no position builds at most one stored placement, and an index serves the query that finds it.
"""

from collections import Counter
from typing import TYPE_CHECKING, Final
from unittest.mock import patch
from uuid import uuid4

import pytest

django = pytest.importorskip("django", reason="Django is not installed")

from django.db import connection  # noqa: E402
from django.test.utils import CaptureQueriesContext  # noqa: E402

from taxomesh.adapters.repositories import django_repository  # noqa: E402
from taxomesh.adapters.repositories.django_repository import DjangoRepository  # noqa: E402
from taxomesh.application.service import TaxomeshService  # noqa: E402
from taxomesh.domain.models import Category, Item, ModelBase  # noqa: E402
from taxomesh.exceptions import TaxomeshRepositoryError  # noqa: E402

if TYPE_CHECKING:
    from django.db.models import Model

pytestmark = pytest.mark.django_db

# Two sizes far enough apart that a cost for each item shows.
SIZES: Final[tuple[int, int]] = (5, 200)


def _shelf(svc: TaxomeshService, size: int) -> tuple[Category, Item]:
    """Store a category that holds ``size`` items, and return it with its first item."""
    shelf = svc.categories.create(f"Shelf of {size}")
    items = [svc.items.create(f"Item {n} of {size}") for n in range(size)]
    for n, item in enumerate(items):
        svc.items.place_in(item, shelf, sort_index=n)
    return shelf, items[0]


def _cost(svc: TaxomeshService, item: Item, shelf: Category) -> tuple[int, int]:
    """Return the placements built and the queries made to place the item with no position."""
    built: Counter[str] = Counter()
    build = django_repository._row

    def counting[R: ModelBase](row_type: type[R], orm_row: "Model") -> R:
        built[row_type.__name__] += 1
        return build(row_type, orm_row)

    with patch.object(django_repository, "_row", counting), CaptureQueriesContext(connection) as queries:
        svc.items.place_in(item, shelf)
    return built["ItemParentLink"], len(queries.captured_queries)


def test_placing_a_new_item_last_costs_the_same_at_any_size() -> None:
    svc = TaxomeshService(repository=DjangoRepository())
    costs = [_cost(svc, svc.items.create("New"), _shelf(svc, size)[0]) for size in SIZES]

    assert costs[0] == costs[1]
    assert costs[0][0] == 1


def test_placing_a_stored_item_again_costs_the_same_at_any_size() -> None:
    svc = TaxomeshService(repository=DjangoRepository())
    costs = []
    for size in SIZES:
        shelf, first = _shelf(svc, size)
        costs.append(_cost(svc, first, shelf))

    assert costs[0] == costs[1]
    assert costs[0][0] == 1


def test_an_index_serves_the_last_placement() -> None:
    if connection.vendor != "sqlite":
        pytest.skip("the plan is read on SQLite")
    repository = DjangoRepository()
    shelf, _ = _shelf(TaxomeshService(repository=repository), 5)

    with CaptureQueriesContext(connection) as queries:
        repository.find_last_item_parent_link(shelf.category_id)
    assert len(queries.captured_queries) == 1
    with connection.cursor() as cursor:
        cursor.execute(f"EXPLAIN QUERY PLAN {queries.captured_queries[0]['sql']}")
        plan = " ".join(str(row[-1]) for row in cursor.fetchall())

    assert "taxomesh_itemlink_cat_sort_idx" in plan
    assert "USE TEMP B-TREE" not in plan


def test_a_database_error_is_a_repository_error() -> None:
    repository = DjangoRepository()

    with (
        patch.object(repository._placements, "get_queryset", side_effect=django.db.DatabaseError("db down")),
        pytest.raises(TaxomeshRepositoryError, match="db down"),
    ):
        repository.find_last_item_parent_link(uuid4())
