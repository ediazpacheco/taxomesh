"""Migration 0014: the model of an item in a category is ``ItemCategoryLinkModel``.

The model was ``ItemParentLinkModel``, in the table ``taxomesh_item_parent_link``. The migration
renames the model, and Django renames its content type with it. Then it renames the table to
``taxomesh_item_category_link``. A rename moves no row, so the migration changes no stored link.
The index and the unique constraint of the table keep their names.

Django does not rename the four permissions of a renamed model: it makes four new ones, and a user
who had an old one loses the right. So the migration gives each stored permission the codename and
the name of the new model, and the users and groups that had it keep it. It does so in the database
that it migrates, and in no other. Migrating back to ``0013_indexes_end_in_identifier`` gives the
model, the table and the permissions their earlier names.
"""

from django.apps.registry import Apps
from django.db import migrations
from django.db.backends.base.schema import BaseDatabaseSchemaEditor

APP_LABEL = "taxomesh_contrib_django"
ACTIONS = ("add", "change", "delete", "view")
OLD = ("itemparentlinkmodel", "item parent link model")
NEW = ("itemcategorylinkmodel", "item category link model")


def _move_permissions(apps: Apps, alias: str, source: tuple[str, str], target: tuple[str, str]) -> None:
    """Give each permission of the model ``source`` the codename and the name of ``target``.

    The function reads and writes the database ``alias``, the one being migrated. A site without
    ``django.contrib.auth`` stores no permission, and the function does nothing. It leaves a
    permission where one with the target codename is already stored.
    """
    try:
        permission = apps.get_model("auth", "Permission")
    except LookupError:
        return
    stored = permission.objects.using(alias).filter(content_type__app_label=APP_LABEL)
    for action in ACTIONS:
        if stored.filter(codename=f"{action}_{target[0]}").exists():
            continue
        stored.filter(codename=f"{action}_{source[0]}").update(
            codename=f"{action}_{target[0]}", name=f"Can {action} {target[1]}"
        )


def rename_permissions(apps: Apps, schema_editor: BaseDatabaseSchemaEditor) -> None:
    """Move the four permissions to the codenames of ``ItemCategoryLinkModel``."""
    _move_permissions(apps, schema_editor.connection.alias, OLD, NEW)


def restore_permissions(apps: Apps, schema_editor: BaseDatabaseSchemaEditor) -> None:
    """Move the four permissions back to the codenames of ``ItemParentLinkModel``."""
    _move_permissions(apps, schema_editor.connection.alias, NEW, OLD)


class Migration(migrations.Migration):
    """Rename the model, then its table, then its permissions."""

    dependencies = [
        ("taxomesh_contrib_django", "0013_indexes_end_in_identifier"),
    ]

    operations = [
        migrations.RenameModel(old_name="ItemParentLinkModel", new_name="ItemCategoryLinkModel"),
        migrations.AlterModelTable(name="ItemCategoryLinkModel", table="taxomesh_item_category_link"),
        migrations.RunPython(rename_permissions, restore_permissions),
    ]
