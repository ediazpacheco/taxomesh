"""On Django, a count and ``len()`` build no row, and make the same number of queries at any size.

``DjangoRepository`` has the optional counts of the port, so each count is one ``COUNT`` query
after the lookup of its filters. The recursive item count reads the ordered identifiers of the
listing, as a recursive page does.
"""

from collections.abc import Callable
from typing import Final, NamedTuple
from unittest.mock import patch

import pytest

django = pytest.importorskip("django", reason="Django is not installed")

from django.db import connection  # noqa: E402
from django.test.utils import CaptureQueriesContext  # noqa: E402

from taxomesh.adapters.repositories.django_repository import DjangoRepository  # noqa: E402
from taxomesh.application.service import TaxomeshService  # noqa: E402
from taxomesh.domain.models import Category, Item, Tag  # noqa: E402
from taxomesh.exceptions import TaxomeshRepositoryError  # noqa: E402
from tests.contrib.django.test_django_page_queries import rows_built  # noqa: E402

pytestmark = pytest.mark.django_db

# Two sizes far enough apart that a cost for each row shows.
SIZES: Final[tuple[int, int]] = (3, 40)


class _Shelf(NamedTuple):
    """A category with ``size`` children and ``size`` items, a tag on each item, and an item in each child."""

    top: Category
    everywhere: Item
    tag: Tag


def _shelf(svc: TaxomeshService, size: int) -> _Shelf:
    top, tag, everywhere = svc.categories.create("Top"), svc.tags.create("Tag"), svc.items.create("Everywhere")
    for n in range(size):
        child, item = svc.categories.create(f"Child {n}"), svc.items.create(f"Item {n}")
        svc.categories.add_parent(child, top, sort_index=n)
        svc.items.add_to_category(item, top, sort_index=n)
        svc.items.add_to_category(everywhere, child, sort_index=0)
        svc.items.add_tag(item, tag)
    return _Shelf(top, everywhere, tag)


# Each count, the rows that its filters look up, and its result over a shelf of ``n``.
COUNTS: Final[dict[str, tuple[Callable[[TaxomeshService, _Shelf], int], int, Callable[[int], int]]]] = {
    "items": (lambda s, shelf: s.items.count(), 0, lambda n: n + 1),
    "items of a category": (lambda s, shelf: s.items.count(category=shelf.top), 1, lambda n: n),
    "items of a tag": (lambda s, shelf: s.items.count(tag=shelf.tag), 1, lambda n: n),
    "items of both": (lambda s, shelf: s.items.count(category=shelf.top, tag=shelf.tag), 2, lambda n: n),
    "len of items": (lambda s, shelf: len(s.items), 0, lambda n: n + 1),
    "categories": (lambda s, shelf: s.categories.count(), 0, lambda n: n + 1),
    "categories of a parent": (lambda s, shelf: s.categories.count(parent=shelf.top), 1, lambda n: n),
    "categories of an item": (lambda s, shelf: s.categories.count(item=shelf.everywhere), 1, lambda n: n),
    "len of categories": (lambda s, shelf: len(s.categories), 0, lambda n: n + 1),
    "len of tags": (lambda s, shelf: len(s.tags), 0, lambda n: 1),
}


@pytest.mark.parametrize("size", SIZES)
@pytest.mark.parametrize("name", COUNTS)
def test_a_count_is_one_query_and_builds_no_row_but_its_filters(name: str, size: int) -> None:
    count, filters, expected = COUNTS[name]
    svc = TaxomeshService(repository=DjangoRepository())
    shelf = _shelf(svc, size)

    with rows_built() as built, CaptureQueriesContext(connection) as queries:
        counted = count(svc, shelf)

    assert counted == expected(size)
    assert built.total() == filters
    assert len(queries.captured_queries) == filters + 1
    assert "COUNT(" in queries.captured_queries[-1]["sql"]


def test_a_recursive_count_builds_no_item() -> None:
    svc = TaxomeshService(repository=DjangoRepository())
    shelf = _shelf(svc, 5)

    with rows_built() as built:
        assert svc.items.count(category=shelf.top, recursive=True) == 6

    assert built["Item"] == built["ItemCategoryLink"] == 0


def test_a_database_error_is_a_repository_error() -> None:
    repository = DjangoRepository()
    for manager, count in (
        (repository._items, repository.count_items),
        (repository._categories, repository.count_categories),
        (repository._tags, repository.count_tags),
    ):
        with (
            patch.object(manager, "get_queryset", side_effect=django.db.DatabaseError("db down")),
            pytest.raises(TaxomeshRepositoryError, match="db down"),
        ):
            count()
