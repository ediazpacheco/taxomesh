"""Migration 0014: the model of an item in a category is renamed, and a staff user keeps its permissions."""

from importlib import import_module
from types import ModuleType

import pytest
from django.apps import apps
from django.contrib.auth.models import Permission, User
from django.core.management import call_command
from django.db import connection, migrations

from taxomesh.adapters.repositories.django_repository import DjangoRepository
from taxomesh.application.service import TaxomeshService

pytestmark = pytest.mark.django_db

APP_LABEL = "taxomesh_contrib_django"
OLD = [
    "add_itemparentlinkmodel",
    "change_itemparentlinkmodel",
    "delete_itemparentlinkmodel",
    "view_itemparentlinkmodel",
]
NEW = [
    "add_itemcategorylinkmodel",
    "change_itemcategorylinkmodel",
    "delete_itemcategorylinkmodel",
    "view_itemcategorylinkmodel",
]


def _migration() -> ModuleType:
    return import_module("taxomesh.contrib.django.migrations.0014_item_category_link")


def _codenames() -> list[str]:
    stored = Permission.objects.filter(content_type__app_label=APP_LABEL, codename__contains="link")
    return sorted(stored.filter(codename__regex="item(parent|category)linkmodel").values_list("codename", flat=True))


class TestThePermissionsFollowTheModel:
    def test_back_gives_the_old_codenames_and_forward_the_new(self) -> None:
        assert _codenames() == NEW

        _migration().restore_permissions(apps, connection.schema_editor())
        assert _codenames() == OLD
        assert Permission.objects.get(codename="view_itemparentlinkmodel").name == "Can view item parent link model"

        _migration().rename_permissions(apps, connection.schema_editor())
        assert _codenames() == NEW
        assert (
            Permission.objects.get(codename="view_itemcategorylinkmodel").name == "Can view item category link model"
        )

    def test_a_user_keeps_the_permission(self) -> None:
        _migration().restore_permissions(apps, connection.schema_editor())
        user = User.objects.create_user("editor")
        user.user_permissions.add(Permission.objects.get(codename="change_itemparentlinkmodel"))

        _migration().rename_permissions(apps, connection.schema_editor())

        assert User.objects.get(pk=user.pk).has_perm(f"{APP_LABEL}.change_itemcategorylinkmodel")

    def test_a_store_with_no_permission_is_left_as_it_is(self) -> None:
        Permission.objects.filter(codename__in=NEW).delete()

        _migration().rename_permissions(apps, connection.schema_editor())

        assert _codenames() == []

    def test_a_permission_that_already_has_the_new_codename_is_kept(self) -> None:
        """Django makes the permissions of the new name after a migration, and a second run finds them."""
        new = Permission.objects.get(codename="add_itemcategorylinkmodel")
        Permission.objects.create(content_type=new.content_type, codename="add_itemparentlinkmodel", name="old")

        _migration().rename_permissions(apps, connection.schema_editor())

        assert "add_itemparentlinkmodel" in _codenames()
        assert "add_itemcategorylinkmodel" in _codenames()


class TestTheMigrationFile:
    def test_it_follows_the_index_migration(self) -> None:
        assert _migration().Migration.dependencies == [(APP_LABEL, "0013_indexes_end_in_identifier")]

    def test_it_renames_the_model_its_table_and_then_the_permissions(self) -> None:
        rename, table, permissions = _migration().Migration.operations

        assert isinstance(rename, migrations.RenameModel)
        assert (rename.old_name, rename.new_name) == ("ItemParentLinkModel", "ItemCategoryLinkModel")
        assert isinstance(table, migrations.AlterModelTable)
        assert (table.name, table.table) == ("ItemCategoryLinkModel", "taxomesh_item_category_link")
        assert isinstance(permissions, migrations.RunPython)
        assert permissions.reversible


def _rows(table: str) -> list[tuple[object, ...]]:
    with connection.cursor() as cursor:
        cursor.execute(f"SELECT item_id, category_id, sort_index FROM {table} ORDER BY item_id")
        return list(cursor.fetchall())


def _tables() -> set[str]:
    return set(connection.introspection.table_names())


@pytest.mark.django_db(transaction=True)
def test_the_table_is_renamed_forward_and_back_with_every_row() -> None:
    svc = TaxomeshService(repository=DjangoRepository())
    category = svc.categories.create("Parent")
    for n in range(3):
        svc.items.add_to_category(svc.items.create(f"Item {n}"), category, sort_index=n)
    before = _rows("taxomesh_item_category_link")
    assert len(before) == 3

    call_command("migrate", APP_LABEL, "0013_indexes_end_in_identifier", verbosity=0)
    assert "taxomesh_item_category_link" not in _tables()
    assert _rows("taxomesh_item_parent_link") == before

    call_command("migrate", APP_LABEL, verbosity=0)
    assert "taxomesh_item_parent_link" not in _tables()
    assert _rows("taxomesh_item_category_link") == before
