"""Tests for DjangoRepository external_id uniqueness and lookup."""

import pytest

django = pytest.importorskip("django", reason="Django is not installed")

from taxomesh.adapters.repositories.django_repository import DjangoRepository  # noqa: E402
from taxomesh.domain.models import Category, Item  # noqa: E402
from taxomesh.exceptions import TaxomeshDuplicateExternalIdError  # noqa: E402

pytestmark = pytest.mark.django_db


@pytest.fixture
def repo() -> DjangoRepository:
    return DjangoRepository()


# ---------------------------------------------------------------------------
# find_item_by_external_id — found/not-found
# ---------------------------------------------------------------------------


def test_find_item_by_external_id_found(repo: DjangoRepository) -> None:
    item = Item(name="Item", external_id="django-ext")
    repo.save_item(item)
    result = repo.find_item_by_external_id("django-ext")
    assert result is not None
    assert result.item_id == item.item_id


def test_find_item_by_external_id_not_found(repo: DjangoRepository) -> None:
    result = repo.find_item_by_external_id("no-such-id")
    assert result is None


# ---------------------------------------------------------------------------
# find_category_by_external_id — found/not-found
# ---------------------------------------------------------------------------


def test_find_category_by_external_id_found(repo: DjangoRepository) -> None:
    cat = Category(name="Test", external_id="django-cat-ext")
    repo.save_category(cat)
    result = repo.find_category_by_external_id("django-cat-ext")
    assert result is not None
    assert result.category_id == cat.category_id


def test_find_category_by_external_id_not_found(repo: DjangoRepository) -> None:
    result = repo.find_category_by_external_id("no-such-cat")
    assert result is None


# ---------------------------------------------------------------------------
# save_item — uniqueness enforcement (IntegrityError → TaxomeshDuplicateExternalIdError)
# ---------------------------------------------------------------------------


def test_save_item_duplicate_external_id_raises(repo: DjangoRepository) -> None:
    item_a = Item(name="Item", external_id="dj-dup-ext")
    repo.save_item(item_a)
    item_b = Item(name="Item", external_id="dj-dup-ext")
    with pytest.raises(TaxomeshDuplicateExternalIdError):
        repo.save_item(item_b)


def test_save_item_resave_same_item_does_not_raise(repo: DjangoRepository) -> None:
    item = Item(name="Item", external_id="dj-resave-ext")
    repo.save_item(item)
    repo.save_item(item.model_copy(update={"name": "Updated"}))
    result = repo.find_item_by_id(item.item_id)
    assert result is not None
    assert result.name == "Updated"


def test_save_item_none_external_id_does_not_conflict(repo: DjangoRepository) -> None:
    """Multiple NULL external_ids must not trigger unique constraint violation."""
    items = [repo.save_item(Item(name="Item", external_id=None)) for _ in range(3)]

    assert repo.map_items_by_id([item.item_id for item in items]) == {item.item_id: item for item in items}


# ---------------------------------------------------------------------------
# save_category — uniqueness enforcement
# ---------------------------------------------------------------------------


def test_save_category_duplicate_external_id_raises(repo: DjangoRepository) -> None:
    cat_a = Category(name="A", external_id="dj-dup-cat-ext")
    repo.save_category(cat_a)
    cat_b = Category(name="B", external_id="dj-dup-cat-ext")
    with pytest.raises(TaxomeshDuplicateExternalIdError):
        repo.save_category(cat_b)


def test_save_category_resave_same_category_does_not_raise(repo: DjangoRepository) -> None:
    cat = Category(name="Original", external_id="dj-resave-cat-ext")
    repo.save_category(cat)
    repo.save_category(cat.model_copy(update={"name": "Updated"}))
    result = repo.find_category_by_id(cat.category_id)
    assert result is not None
    assert result.name == "Updated"


def test_save_category_none_external_id_does_not_conflict(repo: DjangoRepository) -> None:
    """Multiple NULL external_ids must not trigger unique constraint violation."""
    categories = [repo.save_category(Category(name="NullCat", external_id=None)) for _ in range(3)]

    stored = repo.map_categories_by_id([category.category_id for category in categories])
    assert stored == {category.category_id: category for category in categories}


# ---------------------------------------------------------------------------
# None round-trip
# ---------------------------------------------------------------------------


def test_item_none_external_id_round_trip(repo: DjangoRepository) -> None:
    item = Item(name="Item", external_id=None)
    repo.save_item(item)
    result = repo.find_item_by_id(item.item_id)
    assert result is not None
    assert result.external_id is None


def test_category_none_external_id_round_trip(repo: DjangoRepository) -> None:
    cat = Category(name="Test", external_id=None)
    repo.save_category(cat)
    result = repo.find_category_by_id(cat.category_id)
    assert result is not None
    assert result.external_id is None
