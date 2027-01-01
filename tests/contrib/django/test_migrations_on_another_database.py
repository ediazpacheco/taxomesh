"""A data migration changes the database being migrated, and no other.

``migrate --database other`` runs each migration on ``other``: its data steps read and write
through that connection, not through ``default``. The external-id migration also takes rows that
hold no external id: its column accepts NULL before their empty ids become NULL, and turns unique
after. The migration that renames the model of a category link renames its permissions there too.
Each case runs ``_two_databases.py`` in a process of its own, with two databases of its own, so the second
database stays out of the other Django tests.
"""

from pathlib import Path
from typing import Any

import pytest

pytest.importorskip("django", reason="Django is not installed")

from tests.contrib.django._process import run_helper

HELPER = "tests.contrib.django._two_databases"


# Any: the helper's JSON, whose shape each case knows.
def _run(directory: Path, case: str) -> Any:
    """Run one case of the helper and return what it printed."""
    return run_helper(HELPER, str(directory), case)


def test_the_root_invariant_migration_changes_only_the_database_it_migrates(tmp_path: Path) -> None:
    held = _run(tmp_path, "root-invariant")
    seeded = ["Bop -> Jazz", "Bop -> __root__", "Jazz -> __root__", "Song -> __root__"]

    assert held["default"] == {"before": seeded, "after": seeded, "recorded": False}
    assert held["other"] == {
        "before": seeded,
        "after": ["Bop -> Jazz", "Jazz -> __root__", "Orphan -> __root__"],
        "recorded": True,
    }


def test_the_implicit_root_migration_stores_the_root_only_in_the_database_it_migrates(tmp_path: Path) -> None:
    held = _run(tmp_path, "implicit-root")

    assert held["default"] == {"links": [], "recorded": False}
    assert held["other"] == {"links": ["Jazz -> __root__", "Tango -> __root__"], "recorded": True}


def test_the_external_id_migration_nulls_an_empty_id_only_in_the_database_it_migrates(tmp_path: Path) -> None:
    assert _run(tmp_path, "empty-external-ids") == {
        "default": {"ItemModel": ["", ""], "CategoryModel": ["", ""]},
        "other": {"ItemModel": [None, None], "CategoryModel": [None, None]},
    }


def test_the_external_id_migration_reversed_changes_only_the_database_it_migrates(tmp_path: Path) -> None:
    assert _run(tmp_path, "null-external-ids") == {
        "default": {"ItemModel": [None, None], "CategoryModel": [None, None]},
        "other": {"ItemModel": ["", ""], "CategoryModel": ["", ""]},
    }


OLD_LINK_PERMISSIONS = [f"{action}_itemparentlinkmodel" for action in ("add", "change", "delete", "view")]
NEW_LINK_PERMISSIONS = [f"{action}_itemcategorylinkmodel" for action in ("add", "change", "delete", "view")]


def test_the_category_link_migration_renames_the_permissions_only_in_the_database_it_migrates(tmp_path: Path) -> None:
    assert _run(tmp_path, "link-permissions") == {
        "default": {"stored": OLD_LINK_PERMISSIONS, "editors": ["change_itemparentlinkmodel"]},
        "other": {"stored": NEW_LINK_PERMISSIONS, "editors": ["change_itemcategorylinkmodel"]},
    }


def test_the_category_link_migration_reversed_restores_the_permissions_only_in_the_database_it_migrates(
    tmp_path: Path,
) -> None:
    assert _run(tmp_path, "link-permissions-back") == {
        "default": {"stored": NEW_LINK_PERMISSIONS, "editors": ["change_itemcategorylinkmodel"]},
        "other": {"stored": OLD_LINK_PERMISSIONS, "editors": ["change_itemparentlinkmodel"]},
    }


def test_every_migration_runs_on_a_database_that_alone_holds_taxomesh(tmp_path: Path) -> None:
    tables = _run(tmp_path, "only-other")

    assert tables["default"] == []
    assert "taxomesh_category" in tables["other"]
