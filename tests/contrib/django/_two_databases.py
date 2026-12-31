"""Migrate one of two SQLite databases, and print what each holds as one JSON object.

``python -m tests.contrib.django._two_databases <directory> <case>`` builds ``default`` and
``other`` as two files in ``<directory>``, prepares both, migrates ``other`` alone and prints both.
It runs in a process of its own, so its second database never reaches the settings the other
Django tests share. Rows are written and read through the migration state's historical models.
"""

import json
import sys
from collections.abc import Callable
from pathlib import Path
from uuid import uuid4

import django
from django.apps.registry import Apps
from django.conf import settings
from django.core.management import call_command
from django.db import connections
from django.db.migrations.executor import MigrationExecutor
from django.db.migrations.recorder import MigrationRecorder

from taxomesh.domain.constants import ROOT_CATEGORY_NAME

APP = "taxomesh_contrib_django"
ALIASES = ("default", "other")
BEFORE_EXTERNAL_IDS = "0007_taxomeshdebugproxy"
EXTERNAL_IDS = "0008_unique_external_id"
BEFORE_ROOT_INVARIANT = "0010_item_relation_link_target_type_idx"
ROOT_INVARIANT = "0011_root_invariant"
IMPLICIT_ROOT = "0012_implicit_root"
BEFORE_ITEM_CATEGORY_LINK = "0013_indexes_end_in_identifier"
ITEM_CATEGORY_LINK = "0014_item_category_link"
# The cases that need the permissions of ``django.contrib.auth``.
CASES_WITH_AUTH = frozenset({"link-permissions", "link-permissions-back"})


def _configure(directory: Path, *, with_auth: bool = False) -> None:
    settings.configure(
        INSTALLED_APPS=[
            "django.contrib.contenttypes",
            *(["django.contrib.auth"] if with_auth else []),
            "taxomesh.contrib.django",
        ],
        DATABASES={
            alias: {"ENGINE": "django.db.backends.sqlite3", "NAME": str(directory / f"{alias}.sqlite3")}
            for alias in ALIASES
        },
        DEFAULT_AUTO_FIELD="django.db.models.BigAutoField",
        USE_TZ=True,
    )
    django.setup()


def _migrate(alias: str, target: str) -> None:
    call_command("migrate", APP, target, database=alias, verbosity=0)


def _models(alias: str, migration: str) -> Apps:
    """The app's models as they stand after ``migration``."""
    return MigrationExecutor(connections[alias]).loader.project_state((APP, migration)).apps


def _seed_root_links(alias: str) -> None:
    """A root link beside another parent, a category with no parent link, and an item in the root."""
    models = _models(alias, BEFORE_ROOT_INVARIANT)
    categories = models.get_model(APP, "CategoryModel").objects.using(alias)
    links = models.get_model(APP, "CategoryParentLinkModel").objects.using(alias)
    root = categories.create(category_id=uuid4(), name=ROOT_CATEGORY_NAME)
    jazz = categories.create(category_id=uuid4(), name="Jazz")
    bop = categories.create(category_id=uuid4(), name="Bop")
    categories.create(category_id=uuid4(), name="Orphan")
    links.create(category=jazz, parent_category=root)
    links.create(category=bop, parent_category=root)
    links.create(category=bop, parent_category=jazz)
    song = models.get_model(APP, "ItemModel").objects.using(alias).create(item_id=uuid4(), name="Song")
    models.get_model(APP, "ItemParentLinkModel").objects.using(alias).create(item=song, category=root)


def _links(alias: str) -> list[str]:
    """Each parent link and category link, by name, and sorted."""
    models = _models(alias, BEFORE_ROOT_INVARIANT)
    names = dict(models.get_model(APP, "CategoryModel").objects.using(alias).values_list("pk", "name"))
    parents = models.get_model(APP, "CategoryParentLinkModel").objects.using(alias)
    item_category_links = models.get_model(APP, "ItemParentLinkModel").objects.using(alias)
    held = [
        f"{names[child]} -> {names[parent]}" for child, parent in parents.values_list("category", "parent_category")
    ]
    held += [f"Song -> {names[category]}" for category in item_category_links.values_list("category", flat=True)]
    return sorted(held)


def _seed_without_a_root(alias: str) -> None:
    """Two categories and no root: a database that no service has opened."""
    categories = _models(alias, ROOT_INVARIANT).get_model(APP, "CategoryModel").objects.using(alias)
    categories.filter(name=ROOT_CATEGORY_NAME).delete()
    for name in ("Jazz", "Tango"):
        categories.create(category_id=uuid4(), name=name)


def _external_ids(alias: str) -> dict[str, list[str | None]]:
    """The external id each item and each category holds."""
    models = _models(alias, BEFORE_EXTERNAL_IDS)
    return {
        model: list(models.get_model(APP, model).objects.using(alias).values_list("external_id", flat=True))
        for model in ("ItemModel", "CategoryModel")
    }


def _seed_external_id(alias: str, migration: str, external_id: str | None) -> None:
    """Two items and two categories holding ``external_id``, which no unique column takes twice."""
    models = _models(alias, migration)
    for name in ("Jazz", "Tango"):
        models.get_model(APP, "ItemModel").objects.using(alias).create(
            item_id=uuid4(), name=name, external_id=external_id
        )
        models.get_model(APP, "CategoryModel").objects.using(alias).create(
            category_id=uuid4(), name=name, external_id=external_id
        )


def root_invariant() -> dict[str, object]:
    """Both databases at the migration before the root invariant; ``other`` migrated to it."""
    for alias in ALIASES:
        _migrate(alias, BEFORE_ROOT_INVARIANT)
        _seed_root_links(alias)
    before = {alias: _links(alias) for alias in ALIASES}
    _migrate("other", ROOT_INVARIANT)
    return {
        alias: {
            "before": before[alias],
            "after": _links(alias),
            "recorded": (APP, ROOT_INVARIANT) in MigrationRecorder(connections[alias]).applied_migrations(),
        }
        for alias in ALIASES
    }


def implicit_root() -> dict[str, object]:
    """Both databases at the root invariant, with no root; ``other`` migrated to the implicit root."""
    for alias in ALIASES:
        _migrate(alias, ROOT_INVARIANT)
        _seed_without_a_root(alias)
    _migrate("other", IMPLICIT_ROOT)
    return {
        alias: {
            "links": _links(alias),
            "recorded": (APP, IMPLICIT_ROOT) in MigrationRecorder(connections[alias]).applied_migrations(),
        }
        for alias in ALIASES
    }


def empty_external_ids() -> dict[str, object]:
    """Both databases before the external-id migration, each with ``''``; ``other`` migrated."""
    for alias in ALIASES:
        _migrate(alias, BEFORE_EXTERNAL_IDS)
        _seed_external_id(alias, BEFORE_EXTERNAL_IDS, "")
    _migrate("other", EXTERNAL_IDS)
    return {alias: _external_ids(alias) for alias in ALIASES}


def null_external_ids() -> dict[str, object]:
    """Both databases at the external-id migration, each with no external id; ``other`` migrated back."""
    for alias in ALIASES:
        _migrate(alias, EXTERNAL_IDS)
        _seed_external_id(alias, EXTERNAL_IDS, None)
    _migrate("other", BEFORE_EXTERNAL_IDS)
    return {alias: _external_ids(alias) for alias in ALIASES}


def only_other() -> dict[str, object]:
    """Every migration on ``other``, with nothing migrated on ``default``."""
    call_command("migrate", database="other", verbosity=0)
    return {alias: sorted(connections[alias].introspection.table_names()) for alias in ALIASES}


def _link_permissions(alias: str) -> dict[str, list[str]]:
    """The codenames of the permissions of an item's category link, stored and held by the group."""
    from django.contrib.auth.models import Group, Permission  # noqa: PLC0415 - needs the configured settings

    stored = Permission.objects.using(alias).filter(codename__regex="_item(parent|category)linkmodel$")
    group = Group.objects.using(alias).get(name="editors")
    return {
        "stored": sorted(stored.values_list("codename", flat=True)),
        "editors": sorted(group.permissions.values_list("codename", flat=True)),
    }


def _seed_editors(alias: str, codename: str) -> None:
    """A group that holds one permission of the model, as a site gives it to its editors."""
    from django.contrib.auth.models import Group, Permission  # noqa: PLC0415 - needs the configured settings

    group = Group.objects.using(alias).create(name="editors")
    group.permissions.add(Permission.objects.using(alias).get(codename=codename))


def link_permissions() -> dict[str, object]:
    """Both databases before the rename of the category link model; ``other`` migrated to it."""
    for alias in ALIASES:
        call_command("migrate", "auth", database=alias, verbosity=0)
        _migrate(alias, BEFORE_ITEM_CATEGORY_LINK)
        _seed_editors(alias, "change_itemparentlinkmodel")
    _migrate("other", ITEM_CATEGORY_LINK)
    return {alias: _link_permissions(alias) for alias in ALIASES}


def link_permissions_back() -> dict[str, object]:
    """Both databases at the rename of the category link model; ``other`` migrated back."""
    for alias in ALIASES:
        call_command("migrate", "auth", database=alias, verbosity=0)
        _migrate(alias, ITEM_CATEGORY_LINK)
        _seed_editors(alias, "change_itemcategorylinkmodel")
    _migrate("other", BEFORE_ITEM_CATEGORY_LINK)
    return {alias: _link_permissions(alias) for alias in ALIASES}


CASES: dict[str, Callable[[], dict[str, object]]] = {
    "root-invariant": root_invariant,
    "implicit-root": implicit_root,
    "empty-external-ids": empty_external_ids,
    "null-external-ids": null_external_ids,
    "only-other": only_other,
    "link-permissions": link_permissions,
    "link-permissions-back": link_permissions_back,
}


def main(directory: str, case: str) -> None:
    _configure(Path(directory), with_auth=case in CASES_WITH_AUTH)
    print(json.dumps(CASES[case]()))


if __name__ == "__main__":
    main(*sys.argv[1:])
