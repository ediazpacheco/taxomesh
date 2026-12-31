"""The indexes that serve the ordered listings on Django.

Each index that serves an ordered listing ends in the identifier that the order ends in. So a page
with tied sort indexes, or tied names, reads its rows in the order of the index, and the database
does not sort them. The tests read each index from the migrated test database, read the plan of
each page query that one of them serves on SQLite, and check that the models and the migrations
agree. The order of each listing is tested on every backend in tests/service/test_default_order.py
and tests/service/test_list_pages.py.
"""

import importlib
from collections.abc import Callable
from io import StringIO
from typing import Final

import pytest

django = pytest.importorskip("django", reason="Django is not installed")

from django.core.management import call_command  # noqa: E402
from django.db import connection  # noqa: E402
from django.test.utils import CaptureQueriesContext  # noqa: E402

from taxomesh.adapters.repositories.django_repository import DjangoRepository  # noqa: E402
from taxomesh.application.service import TaxomeshService  # noqa: E402
from taxomesh.domain.models import Category  # noqa: E402

pytestmark = pytest.mark.django_db

# ---------------------------------------------------------------------------
# Index-name length guard
# Oracle and some other backends impose a 30-character limit on identifiers.
# This test catches violations at CI time before they can reach production.
# ---------------------------------------------------------------------------
_MAX_INDEX_NAME_LEN = 30


def _all_index_names() -> list[tuple[str, str]]:
    """Return (model_name, index_name) for every index across all taxomesh models."""
    results = []
    module = importlib.import_module("taxomesh.contrib.django.models")
    for attr in dir(module):
        obj = getattr(module, attr)
        try:
            meta = obj._meta
        except AttributeError:
            continue
        if not hasattr(meta, "indexes"):
            continue
        for idx in meta.indexes:
            if idx.name:
                results.append((attr, idx.name))
    return results


def test_all_index_names_fit_30_chars() -> None:
    """Every index name in taxomesh Django models must be ≤ 30 characters.

    Databases such as Oracle and older PostgreSQL versions impose a 30-character
    limit on identifier names.  Django itself raises models.E034 when this limit
    is exceeded, which causes `migrate` to fail at runtime.
    """
    violations = [
        f"{model}.{name!r} ({len(name)} chars)"
        for model, name in _all_index_names()
        if len(name) > _MAX_INDEX_NAME_LEN
    ]
    assert not violations, "Index names longer than 30 characters found — shorten them:\n" + "\n".join(
        f"  {v}" for v in violations
    )


def _index_names(table: str) -> set[str]:
    """Return the set of index names present on the given table."""
    with connection.cursor() as cursor:
        constraints = connection.introspection.get_constraints(cursor, table)
    return {name for name, info in constraints.items() if info.get("index")}


class TestOrderingIndexesPresent:
    """All four ordering indexes must exist after migration 0005 is applied."""

    def test_category_name_index_exists(self) -> None:
        """taxomesh_category_name_idx must be present on taxomesh_category."""
        assert "taxomesh_category_name_idx" in _index_names("taxomesh_category")

    def test_item_name_index_exists(self) -> None:
        """taxomesh_item_name_idx must be present on taxomesh_item."""
        assert "taxomesh_item_name_idx" in _index_names("taxomesh_item")

    def test_category_parent_link_composite_index_exists(self) -> None:
        """taxomesh_catlink_par_sort_idx must be present on taxomesh_category_parent_link."""
        assert "taxomesh_catlink_par_sort_idx" in _index_names("taxomesh_category_parent_link")

    def test_item_category_link_composite_index_exists(self) -> None:
        """taxomesh_itemlink_cat_sort_idx must be present on taxomesh_item_category_link."""
        assert "taxomesh_itemlink_cat_sort_idx" in _index_names("taxomesh_item_category_link")


# The columns of each index that serves an ordered listing, by table and index name.
ORDERED_LISTING_INDEXES: Final[dict[tuple[str, str], list[str]]] = {
    ("taxomesh_item_category_link", "taxomesh_itemlink_cat_sort_idx"): ["category_id", "sort_index", "item_id"],
    ("taxomesh_category_parent_link", "taxomesh_catlink_par_sort_idx"): [
        "parent_category_id",
        "sort_index",
        "category_id",
    ],
    ("taxomesh_item", "taxomesh_item_name_idx"): ["name", "item_id"],
    ("taxomesh_category", "taxomesh_category_name_idx"): ["name", "category_id"],
}

# How many rows tie in each listing of the plan tests: more than one page of them.
TIED: Final[int] = 60


@pytest.mark.parametrize(("table", "index"), ORDERED_LISTING_INDEXES, ids=str)
def test_each_index_ends_in_the_identifier_of_its_order(table: str, index: str) -> None:
    with connection.cursor() as cursor:
        constraints = connection.introspection.get_constraints(cursor, table)

    assert constraints[index]["columns"] == ORDERED_LISTING_INDEXES[(table, index)]


def _tied_store() -> tuple[TaxomeshService, Category, Category]:
    """Store a category that holds ``TIED`` items and a parent of ``TIED`` children, at one sort index and one name."""
    svc = TaxomeshService(repository=DjangoRepository())
    holder = svc.categories.create("Holder")
    parent = svc.categories.create("Parent")
    for _ in range(TIED):
        svc.items.add_to_category(svc.items.create("Same"), holder, sort_index=0)
        svc.categories.add_parent(svc.categories.create("Same"), parent, sort_index=0)
    return svc, holder, parent


def _plan_of_the_page_query(read: Callable[[], object]) -> list[str]:
    """Return the steps of the SQLite plan of the last query that ``read`` makes: the page query."""
    with CaptureQueriesContext(connection) as queries:
        read()
    with connection.cursor() as cursor:
        cursor.execute(f"EXPLAIN QUERY PLAN {queries.captured_queries[-1]['sql']}")
        return [str(row[-1]) for row in cursor.fetchall()]


@pytest.mark.parametrize("listing", ["items-category", "categories-parent", "items", "categories"])
def test_no_page_query_that_an_index_serves_sorts(listing: str) -> None:
    if connection.vendor != "sqlite":
        pytest.skip("the plan is read on SQLite")
    svc, holder, parent = _tied_store()
    reads: dict[str, Callable[[], object]] = {
        "items-category": lambda: svc.items.list(category=holder, limit=24, offset=24),
        "categories-parent": lambda: svc.categories.list(parent=parent, limit=24, offset=24),
        "items": lambda: svc.items.list(limit=24, offset=24),
        "categories": lambda: svc.categories.list(limit=24, offset=24),
    }

    plan = _plan_of_the_page_query(reads[listing])

    assert not [step for step in plan if "USE TEMP B-TREE" in step], plan


def test_the_models_and_the_migrations_agree() -> None:
    call_command("makemigrations", "taxomesh_contrib_django", "--check", "--dry-run", stdout=StringIO())
