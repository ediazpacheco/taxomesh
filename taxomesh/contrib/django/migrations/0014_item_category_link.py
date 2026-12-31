"""Migration 0014: the model of an item in a category is ``ItemCategoryLinkModel``.

The model was ``ItemParentLinkModel``. The migration renames it, and Django renames its content
type with it. The table keeps its name and every row, so the migration changes no stored link.

Django does not rename the four permissions of a renamed model: it makes four new ones, and a user
who had an old one loses the right. So the migration gives each stored permission the codename and
the name of the new model, and the users and groups that had it keep it. Migrating back to
``0013_indexes_end_in_identifier`` gives the model and the permissions their earlier names.
"""

from django.apps.registry import Apps
from django.db import migrations
from django.db.backends.base.schema import BaseDatabaseSchemaEditor

APP_LABEL = "taxomesh_contrib_django"
ACTIONS = ("add", "change", "delete", "view")
OLD = ("itemparentlinkmodel", "item parent link model")
NEW = ("itemcategorylinkmodel", "item category link model")


def _move_permissions(apps: Apps, source: tuple[str, str], target: tuple[str, str]) -> None:
    """Give each permission of the model ``source`` the codename and the name of ``target``.

    A site without ``django.contrib.auth`` stores no permission, and the function does nothing. It
    leaves a permission where one with the target codename is already stored.
    """
    try:
        permission = apps.get_model("auth", "Permission")
    except LookupError:
        return
    stored = permission.objects.filter(content_type__app_label=APP_LABEL)
    for action in ACTIONS:
        if stored.filter(codename=f"{action}_{target[0]}").exists():
            continue
        stored.filter(codename=f"{action}_{source[0]}").update(
            codename=f"{action}_{target[0]}", name=f"Can {action} {target[1]}"
        )


def rename_permissions(apps: Apps, schema_editor: BaseDatabaseSchemaEditor | None) -> None:
    """Move the four permissions to the codenames of ``ItemCategoryLinkModel``."""
    _move_permissions(apps, OLD, NEW)


def restore_permissions(apps: Apps, schema_editor: BaseDatabaseSchemaEditor | None) -> None:
    """Move the four permissions back to the codenames of ``ItemParentLinkModel``."""
    _move_permissions(apps, NEW, OLD)


class Migration(migrations.Migration):
    """Rename the model, then its permissions."""

    dependencies = [
        ("taxomesh_contrib_django", "0013_indexes_end_in_identifier"),
    ]

    operations = [
        migrations.RenameModel(old_name="ItemParentLinkModel", new_name="ItemCategoryLinkModel"),
        migrations.RunPython(rename_permissions, restore_permissions),
    ]
