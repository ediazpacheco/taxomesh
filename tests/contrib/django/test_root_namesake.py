"""Django recognizes the implicit root as the category named ``__root__`` that holds no parent link.

A database compares names under its collation. Under one that ignores case, as MySQL's default
does, a valid category named ``__ROOT__`` matches the root's name. So no query may take a category
for the root by its name alone. Every other category holds a parent link, to a parent or to the
root, and the root holds none.

These tests store a namesake of the root: a category with the root's exact name, which every
collation matches, that holds a parent link. It is stored after the service has found the real
root. Each place that leaves the root out, or locks it, must treat the namesake as the valid
category that it is.
"""

from dataclasses import dataclass
from unittest.mock import MagicMock, patch
from uuid import UUID

import pytest

django = pytest.importorskip("django", reason="Django is not installed")

from django.contrib.admin.sites import AdminSite  # noqa: E402
from django.contrib.auth.models import User  # noqa: E402
from django.db.models.query import QuerySet  # noqa: E402
from django.http import HttpRequest  # noqa: E402
from django.test import RequestFactory  # noqa: E402

from taxomesh.adapters.repositories.django_repository import DjangoRepository  # noqa: E402
from taxomesh.application.service import TaxomeshService  # noqa: E402
from taxomesh.contrib.django.admin import CategoryModelAdmin, CategoryParentLinkInline  # noqa: E402
from taxomesh.contrib.django.models import CategoryModel, CategoryParentLinkModel  # noqa: E402
from taxomesh.domain.constants import ROOT_CATEGORY_NAME  # noqa: E402

pytestmark = pytest.mark.django_db


@dataclass(frozen=True)
class Store:
    """The real root, a top-level category, the namesake under it, and a child of the namesake."""

    root: UUID
    top: UUID
    namesake: UUID
    child: UUID


@pytest.fixture
def store() -> Store:
    service = TaxomeshService(repository=DjangoRepository())
    top = service.categories.create("Top")
    namesake = CategoryModel.objects.create(category_id=UUID(int=0), name=ROOT_CATEGORY_NAME)
    CategoryParentLinkModel.objects.create(category=namesake, parent_category_id=top.category_id, sort_index=0)
    child = CategoryModel.objects.create(name="Child")
    CategoryParentLinkModel.objects.create(category=child, parent_category=namesake, sort_index=0)
    return Store(root=service._root_id, top=top.category_id, namesake=namesake.category_id, child=child.category_id)


def _request() -> HttpRequest:
    request: HttpRequest = MagicMock(spec=HttpRequest)
    return request


def test_a_new_service_takes_the_real_root(store: Store) -> None:
    """The namesake holds the lowest identifier, so it is the first row of the root's name."""
    service = TaxomeshService(DjangoRepository())

    assert service._root_id == store.root
    assert service.categories.list(limit=10) == service.categories.list()
    assert service.categories[store.namesake].name == ROOT_CATEGORY_NAME
    assert [row.category_id for row in service.categories.list_roots()] == [store.top]
    added = service.categories.create("Another top-level category")
    assert CategoryParentLinkModel.objects.get(category_id=added.category_id).parent_category_id == store.root


def test_the_write_lock_updates_the_root_alone(store: Store) -> None:
    """Every write block opens with an UPDATE of the root's row: it must touch that row, and no namesake."""
    updated: list[int] = []
    update = QuerySet.update

    def counting(self: QuerySet[CategoryModel], **kwargs: object) -> int:
        rows = update(self, **kwargs)
        updated.append(rows)
        return rows

    with patch.object(QuerySet, "update", counting), DjangoRepository().atomic():
        pass

    assert updated == [1]


def test_the_assignable_categories_hold_the_namesake(store: Store) -> None:
    chosen = set(DjangoRepository().assignable_categories_qs().values_list("category_id", flat=True))
    assert store.namesake in chosen
    assert store.root not in chosen


def test_the_category_list_of_the_admin_holds_the_namesake(store: Store) -> None:
    listed = CategoryModelAdmin(CategoryModel, AdminSite()).get_queryset(_request())
    ids = set(listed.values_list("category_id", flat=True))
    assert store.namesake in ids
    assert store.root not in ids


def test_the_choices_of_a_parent_link_hold_the_namesake(store: Store) -> None:
    inline = CategoryParentLinkInline(CategoryModel, AdminSite())
    ends = (
        CategoryParentLinkModel._meta.get_field("category"),
        CategoryParentLinkModel._meta.get_field("parent_category"),
    )
    for end in ends:
        field = inline.formfield_for_foreignkey(end, _request())
        assert field is not None
        assert field.queryset is not None
        choices = set(field.queryset.values_list("category_id", flat=True))
        assert store.namesake in choices, end.name
        assert store.root not in choices, end.name


def test_the_parent_link_inline_shows_a_link_to_the_namesake(store: Store, admin_user: User) -> None:
    request = RequestFactory().get("/")
    request.user = admin_user
    links = CategoryParentLinkInline(CategoryModel, AdminSite()).get_queryset(request)
    shown = set(links.values_list("category_id", "parent_category_id"))
    assert (store.child, store.namesake) in shown
    assert (store.top, store.root) not in shown


def test_a_child_of_the_namesake_is_not_at_the_top_level(store: Store) -> None:
    category_admin = CategoryModelAdmin(CategoryModel, AdminSite())
    assert category_admin.at_top_level(CategoryModel.objects.get(pk=store.child)) is False
    assert category_admin.at_top_level(CategoryModel.objects.get(pk=store.top)) is True
