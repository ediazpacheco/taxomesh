"""A Django page of a listing that SQL can page reads one page of rows, and builds only those.

``DjangoRepository`` implements ``TaxomeshPagedRepositoryBase``. So a page of six listings is one
query with the filters, ``enabled``, the order and the cut in SQL, after the check of each filter.
The point of this module is that the cost does not grow with the listing: the same number of
queries for 50 rows as for 1,000, and at most one page of rows built.

The rows are counted where the adapter builds them, in ``_row`` and in ``_RowReader.read``. Every
measurement is cold: the service's cache is cleared before it.
"""

from collections import Counter
from collections.abc import Callable, Iterator, Sequence
from contextlib import contextmanager
from dataclasses import dataclass
from typing import TYPE_CHECKING
from unittest.mock import patch
from uuid import UUID, uuid4

import pytest

django = pytest.importorskip("django", reason="Django is not installed")

from django.db import connection  # noqa: E402
from django.test.utils import CaptureQueriesContext  # noqa: E402

from taxomesh.adapters.repositories import django_repository  # noqa: E402
from taxomesh.adapters.repositories.django_repository import DjangoRepository  # noqa: E402
from taxomesh.application.service import TaxomeshService  # noqa: E402
from taxomesh.domain.constants import ROOT_CATEGORY_NAME  # noqa: E402
from taxomesh.domain.models import Category, Item  # noqa: E402
from taxomesh.domain.models.base import ModelBase  # noqa: E402
from taxomesh.ports.repository import TaxomeshItemIdsRepositoryBase, TaxomeshPagedRepositoryBase  # noqa: E402

if TYPE_CHECKING:
    from django.db.models import Model, QuerySet

pytestmark = pytest.mark.django_db

# Two sizes far enough apart that any per-row term is unmissable.
CORPUS_SIZES = (50, 1000)

# The rows of one page.
PAGE = 25


@dataclass(frozen=True)
class Corpus:
    """A store that holds ``size`` rows in each listing."""

    service: TaxomeshService
    holder: UUID
    """A category with ``size`` items placed in it."""
    tag: UUID
    """A tag on every second item of ``holder``."""
    parent: UUID
    """A category with ``size`` children."""
    probe: UUID
    """An item placed in ``size`` categories."""
    size: int


@pytest.fixture(params=CORPUS_SIZES, ids=lambda n: f"n{n}")
def corpus(request: pytest.FixtureRequest) -> Corpus:
    """Store the corpus with one ``bulk_create`` per model, so that 1,000 rows cost a few queries."""
    from taxomesh.contrib.django.models import (  # noqa: PLC0415
        CategoryModel,
        CategoryParentLinkModel,
        ItemModel,
        ItemParentLinkModel,
        ItemTagLinkModel,
        TagModel,
    )

    size = int(request.param)
    service = TaxomeshService(repository=DjangoRepository())
    holder = CategoryModel.objects.create(name=f"holder-{size}")
    parent = CategoryModel.objects.create(name=f"parent-{size}")
    tag = TagModel.objects.create(tag_id=uuid4(), name="half")
    probe = ItemModel.objects.create(name=f"probe-{size}")
    items = ItemModel.objects.bulk_create(
        [ItemModel(item_id=uuid4(), name=f"item-{size}-{n:04d}") for n in range(size)]
    )
    children = CategoryModel.objects.bulk_create(
        [CategoryModel(category_id=uuid4(), name=f"child-{size}-{n:04d}") for n in range(size)]
    )
    ItemParentLinkModel.objects.bulk_create(
        [ItemParentLinkModel(item=item, category=holder, sort_index=n) for n, item in enumerate(items)]
        + [ItemParentLinkModel(item=probe, category=child, sort_index=n) for n, child in enumerate(children)]
    )
    CategoryParentLinkModel.objects.bulk_create(
        [
            CategoryParentLinkModel(category=child, parent_category=parent, sort_index=n)
            for n, child in enumerate(children)
        ]
    )
    ItemTagLinkModel.objects.bulk_create([ItemTagLinkModel(item=item, tag=tag) for item in items[::2]])
    return Corpus(
        service=service,
        holder=holder.category_id,
        tag=tag.tag_id,
        parent=parent.category_id,
        probe=probe.item_id,
        size=size,
    )


@dataclass(frozen=True)
class SqlListing:
    """A listing that SQL pages, what one page of it costs, and the rows its filters build."""

    name: str
    read: Callable[..., Sequence[object]]
    queries: int
    row_type: type[ModelBase]
    filter_rows: int


SQL_LISTINGS: list[SqlListing] = [
    SqlListing("items", lambda c, **page: c.service.items.list(**page), 1, Item, 0),
    SqlListing("items-category", lambda c, **page: c.service.items.list(category=c.holder, **page), 2, Item, 0),
    SqlListing(
        "items-category-tag",
        lambda c, **page: c.service.items.list(category=c.holder, tag=c.tag, **page),
        3,
        Item,
        0,
    ),
    SqlListing("categories", lambda c, **page: c.service.categories.list(**page), 1, Category, 0),
    SqlListing(
        "categories-parent", lambda c, **page: c.service.categories.list(parent=c.parent, **page), 2, Category, 1
    ),
    SqlListing("categories-item", lambda c, **page: c.service.categories.list(item=c.probe, **page), 2, Category, 0),
]


@contextmanager
def rows_built() -> Iterator[Counter[str]]:
    """Count, by type, the rows that the adapter builds inside the block."""
    built: Counter[str] = Counter()
    build = django_repository._row

    def counting[R: ModelBase](row_type: type[R], orm_row: "Model") -> R:
        built[row_type.__name__] += 1
        return build(row_type, orm_row)

    read = django_repository._RowReader.read

    def counting_read[R: ModelBase](reader: django_repository._RowReader[R], *queries: "QuerySet[Model]") -> list[R]:
        rows = read(reader, *queries)
        built.update(type(row).__name__ for row in rows)
        return rows

    with (
        patch.object(django_repository, "_row", counting),
        patch.object(django_repository._RowReader, "read", counting_read),
    ):
        yield built


def test_django_implements_the_extensions() -> None:
    assert isinstance(DjangoRepository(), TaxomeshPagedRepositoryBase)
    assert isinstance(DjangoRepository(), TaxomeshItemIdsRepositoryBase)


@pytest.mark.django_db(transaction=True)
def test_an_unhashable_repository_can_cache_pages() -> None:
    @dataclass(init=False)
    class UnhashableRepository(DjangoRepository):
        pass

    service = TaxomeshService(UnhashableRepository())
    category = service.categories.create("Jazz")
    item = service.items.create("Giant Steps")
    assert service.categories.list(limit=1) == (category,)
    assert service.items.list(limit=1) == (item,)

    with CaptureQueriesContext(connection) as queries:
        assert service.categories.list(limit=1) == (category,)
        assert service.items.list(limit=1) == (item,)

    assert len(queries) == 0


@pytest.mark.parametrize("listing", SQL_LISTINGS, ids=lambda listing: listing.name)
def test_a_page_reads_and_builds_only_its_rows(corpus: Corpus, listing: SqlListing) -> None:
    full = listing.read(corpus)
    offset = len(full) // 2
    corpus.service._cache.clear()

    with rows_built() as built, CaptureQueriesContext(connection) as queries:
        page = listing.read(corpus, limit=PAGE, offset=offset)

    assert page == full[offset : offset + PAGE]
    assert len(page) == min(PAGE, len(full) - offset) > 0
    assert len(queries.captured_queries) == listing.queries, (
        f"a page of {listing.name} made {len(queries.captured_queries)} queries for {corpus.size} rows"
    )
    assert built[listing.row_type.__name__] <= PAGE + listing.filter_rows


def test_an_offset_past_what_sql_stores_reads_no_page(corpus: Corpus) -> None:
    corpus.service._cache.clear()
    with CaptureQueriesContext(connection) as unfiltered:
        assert corpus.service.items.list(offset=2**63) == ()
    with CaptureQueriesContext(connection) as filtered:
        assert corpus.service.categories.list(parent=corpus.parent, offset=2**63) == ()

    assert len(unfiltered.captured_queries) == 0
    assert len(filtered.captured_queries) == 1  # the check of the parent


def test_the_parent_and_item_forms_together_raise_value_error() -> None:
    with pytest.raises(ValueError, match="^Pass parent_category_id or item_id, not both$"):
        DjangoRepository().list_categories_page(parent_category_id=uuid4(), item_id=uuid4())


def test_a_category_named_like_the_root_that_has_a_parent_is_in_every_page() -> None:
    """Only the implicit root is left out of a page, not every category whose name matches it.

    A database compares names under its collation. Under one that ignores case, as MySQL's default
    does, a valid category named ``__ROOT__`` matches the root's name. Such a category holds a parent
    link, and the implicit root holds none. The test stores a category with the root's exact name,
    which every collation matches, after the service has found the real root, and gives it a
    parent: each page must hold it where the full listing does.
    """
    from taxomesh.contrib.django.models import (  # noqa: PLC0415
        CategoryModel,
        CategoryParentLinkModel,
        ItemParentLinkModel,
    )

    service = TaxomeshService(repository=DjangoRepository())
    parent = service.categories.create("Parent")
    item = service.items.create("Item")
    for n in range(3):
        child = service.categories.create(f"Child {n}")
        service.categories.add_parent(child, parent, sort_index=n)
        service.items.place_in(item, child, sort_index=n)
    namesake = CategoryModel.objects.create(name=ROOT_CATEGORY_NAME)
    CategoryParentLinkModel.objects.create(category=namesake, parent_category_id=parent.category_id, sort_index=1)
    ItemParentLinkModel.objects.create(item_id=item.item_id, category=namesake, sort_index=1)

    listings: list[Callable[..., Sequence[Category]]] = [
        service.categories.list,
        lambda **page: service.categories.list(parent=parent, **page),
        lambda **page: service.categories.list(item=item, **page),
    ]
    for listing in listings:
        service._cache.clear()
        full = listing()
        assert namesake.category_id in {category.category_id for category in full}
        for offset in range(len(full) + 1):
            assert listing(limit=2, offset=offset) == full[offset : offset + 2]


# How many external ids a listing in the caller's order is given.
KEYED = 4000


@dataclass(frozen=True)
class Keyed:
    """``KEYED`` items and ``KEYED`` categories, each with an external id, and a key order of the caller's."""

    service: TaxomeshService
    keys: list[str]
    """Every external id, in an order that is neither the order of storage nor of the names."""
    item_ids: dict[str, UUID]
    category_ids: dict[str, UUID]


@pytest.fixture
def keyed() -> Keyed:
    """Store the rows with one ``bulk_create`` per model."""
    from taxomesh.contrib.django.models import CategoryModel, ItemModel  # noqa: PLC0415

    service = TaxomeshService(repository=DjangoRepository())
    names = [f"key-{n:04d}" for n in range(KEYED)]
    items = ItemModel.objects.bulk_create(
        [ItemModel(item_id=uuid4(), name=f"item-{key}", external_id=key) for key in names]
    )
    categories = CategoryModel.objects.bulk_create(
        [CategoryModel(category_id=uuid4(), name=f"category-{key}", external_id=key) for key in names]
    )
    keys = [names[(n * 7919) % KEYED] for n in range(KEYED)]
    return Keyed(
        service=service,
        keys=keys,
        item_ids={str(item.external_id): item.item_id for item in items},
        category_ids={str(category.external_id): category.category_id for category in categories},
    )


def test_an_identifier_map_reads_its_keys_in_one_query_and_builds_no_row(keyed: Keyed) -> None:
    repository = DjangoRepository()
    for member, expected in (
        (repository.map_item_ids_by_external_id, keyed.item_ids),
        (repository.map_category_ids_by_external_id, keyed.category_ids),
    ):
        with rows_built() as built, CaptureQueriesContext(connection) as queries:
            answer = member(keyed.keys)

        assert dict(answer) == expected
        assert len(answer) == KEYED
        assert len(queries.captured_queries) == 1
        assert not built


def test_an_item_page_in_the_order_of_the_keys_builds_only_its_rows(keyed: Keyed) -> None:
    keyed.service._cache.clear()

    with rows_built() as built, CaptureQueriesContext(connection) as queries:
        page = keyed.service.items.list(external_ids=keyed.keys, limit=24, offset=48)

    assert [item.item_id for item in page] == [keyed.item_ids[key] for key in keyed.keys[48:72]]
    assert len(queries.captured_queries) == 2
    assert built["Item"] <= 24


@pytest.mark.django_db(transaction=True)
def test_an_item_count_of_the_keys_reads_one_query_and_builds_no_row(keyed: Keyed) -> None:
    """The page after the count is served the identifiers from the cache, which serves no read inside a transaction."""
    keyed.service._cache.clear()

    with rows_built() as built, CaptureQueriesContext(connection) as counted:
        assert keyed.service.items.count(external_ids=keyed.keys) == KEYED
    with CaptureQueriesContext(connection) as paged:
        page = keyed.service.items.list(external_ids=keyed.keys, limit=24, offset=48)

    assert len(counted.captured_queries) == 1
    assert not built
    assert len(paged.captured_queries) == 1
    assert [item.item_id for item in page] == [keyed.item_ids[key] for key in keyed.keys[48:72]]


def test_a_category_page_in_the_order_of_the_keys_builds_only_its_rows(keyed: Keyed) -> None:
    keyed.service._cache.clear()

    with rows_built() as built, CaptureQueriesContext(connection) as paged:
        page = keyed.service.categories.list(external_ids=keyed.keys, limit=24, offset=48)
    keyed.service._cache.clear()
    with rows_built() as counted_rows, CaptureQueriesContext(connection) as counted:
        assert keyed.service.categories.count(external_ids=keyed.keys) == KEYED

    assert [category.category_id for category in page] == [keyed.category_ids[key] for key in keyed.keys[48:72]]
    assert len(paged.captured_queries) == 2
    assert built["Category"] <= 24
    assert len(counted.captured_queries) == 1
    assert not counted_rows


@dataclass(frozen=True)
class Subtree:
    """A category with ``size`` items in its four children, of which every third item is enabled."""

    service: TaxomeshService
    top: UUID
    size: int


@pytest.fixture(params=CORPUS_SIZES, ids=lambda n: f"n{n}")
def subtree(request: pytest.FixtureRequest) -> Subtree:
    """Store the subtree with one ``bulk_create`` per model."""
    from taxomesh.contrib.django.models import ItemModel, ItemParentLinkModel  # noqa: PLC0415

    # Three times the page sizes, so that a third of the items still fills a page.
    size = 3 * int(request.param)
    service = TaxomeshService(repository=DjangoRepository())
    top = service.categories.create("top")
    children = [service.categories.create(f"child-{n}") for n in range(4)]
    for child in children:
        service.categories.add_parent(child, top)
    items = ItemModel.objects.bulk_create(
        [ItemModel(item_id=uuid4(), name=f"item-{n:04d}", enabled=n % 3 == 0) for n in range(size)]
    )
    ItemParentLinkModel.objects.bulk_create(
        [
            ItemParentLinkModel(item=item, category_id=children[(n + extra) % 4].category_id, sort_index=n // 2)
            for n, item in enumerate(items)
            for extra in range(1 + (n % 5 == 0))  # every fifth item is placed twice
        ]
    )
    return Subtree(service=service, top=top.category_id, size=size)


@pytest.mark.parametrize("enabled", [True, False, None])
def test_a_recursive_page_builds_only_its_rows(subtree: Subtree, enabled: bool | None) -> None:
    listing = subtree.service.items.list
    full = listing(category=subtree.top, recursive=True, enabled=enabled)
    offset = len(full) - PAGE
    subtree.service._cache.clear()

    with rows_built() as built, CaptureQueriesContext(connection) as queries:
        page = listing(category=subtree.top, recursive=True, enabled=enabled, limit=PAGE, offset=offset)

    assert len(page) == PAGE
    assert page == full[offset:]
    assert built["Item"] == PAGE
    assert built["ItemParentLink"] == 0
    # The category, the parent links, the identifiers and the rows of the page, at either size.
    assert len(queries.captured_queries) == 4


@pytest.mark.django_db(transaction=True)
def test_a_later_recursive_page_makes_one_query(subtree: Subtree) -> None:
    """The identifiers come from the cache, which serves no read inside a transaction."""
    listing = subtree.service.items.list
    listing(category=subtree.top, recursive=True, limit=PAGE // 5)

    with CaptureQueriesContext(connection) as queries:
        listing(category=subtree.top, recursive=True, limit=PAGE // 5, offset=PAGE // 5)

    assert len(queries.captured_queries) == 1


def test_the_placed_identifiers_build_no_row(subtree: Subtree) -> None:
    children = [category.category_id for category in subtree.service.categories.list(parent=subtree.top)]

    with rows_built() as built, CaptureQueriesContext(connection) as queries:
        ids = DjangoRepository().list_placed_item_ids(children, enabled=None)

    assert len(ids) == subtree.size
    assert len(queries.captured_queries) == 1
    assert not built


def test_the_placed_identifiers_keep_their_order_when_the_categories_need_several_queries(subtree: Subtree) -> None:
    children = [category.category_id for category in subtree.service.categories.list(parent=subtree.top)]
    repository = DjangoRepository()
    expected = repository.list_placed_item_ids(children)

    with (
        patch.object(type(connection.features), "max_query_params", 3),
        CaptureQueriesContext(connection) as queries,
    ):
        answer = repository.list_placed_item_ids(children)

    assert len(queries.captured_queries) == 2  # two categories and the ``enabled`` value in each query
    assert answer == expected
