"""Tests for migration 0008_unique_external_id.

Verifies that:
1. ItemModel.external_id and CategoryModel.external_id are null=True, unique=True.
2. The migration file exists with the correct structure.
3. The database refuses a second row with the same external id, and takes any number with none.
"""

import importlib
from pathlib import Path

import pytest

django = pytest.importorskip("django", reason="Django is not installed")


pytestmark = pytest.mark.django_db


# ---------------------------------------------------------------------------
# ORM field schema
# ---------------------------------------------------------------------------


def test_item_external_id_field_is_null_true() -> None:
    from taxomesh.contrib.django.models import ItemModel  # noqa: PLC0415

    field = ItemModel._meta.get_field("external_id")
    assert field.null is True, "ItemModel.external_id must be null=True"


def test_item_external_id_field_is_unique() -> None:
    from taxomesh.contrib.django.models import ItemModel  # noqa: PLC0415

    field = ItemModel._meta.get_field("external_id")
    assert field.unique is True, "ItemModel.external_id must be unique=True"


def test_item_external_id_field_has_no_db_index() -> None:
    """unique=True implies a unique index; db_index=True would create a redundant second index."""
    from taxomesh.contrib.django.models import ItemModel  # noqa: PLC0415

    field = ItemModel._meta.get_field("external_id")
    # db_index should be False/not set; unique already creates the index
    assert not getattr(field, "db_index", False), "ItemModel.external_id must not have db_index=True"


def test_category_external_id_field_is_null_true() -> None:
    from taxomesh.contrib.django.models import CategoryModel  # noqa: PLC0415

    field = CategoryModel._meta.get_field("external_id")
    assert field.null is True, "CategoryModel.external_id must be null=True"


def test_category_external_id_field_is_unique() -> None:
    from taxomesh.contrib.django.models import CategoryModel  # noqa: PLC0415

    field = CategoryModel._meta.get_field("external_id")
    assert field.unique is True, "CategoryModel.external_id must be unique=True"


def test_category_external_id_field_has_no_db_index() -> None:
    from taxomesh.contrib.django.models import CategoryModel  # noqa: PLC0415

    field = CategoryModel._meta.get_field("external_id")
    assert not getattr(field, "db_index", False), "CategoryModel.external_id must not have db_index=True"


# ---------------------------------------------------------------------------
# Migration file exists and has correct structure
# ---------------------------------------------------------------------------


def test_migration_0008_exists() -> None:
    mod = importlib.import_module("taxomesh.contrib.django.migrations.0008_unique_external_id")
    assert hasattr(mod, "Migration")


def test_migration_0008_has_correct_dependency() -> None:
    mod = importlib.import_module("taxomesh.contrib.django.migrations.0008_unique_external_id")
    deps = mod.Migration.dependencies
    assert any("0007" in str(d) for d in deps), f"0008 must depend on 0007, got: {deps}"


def test_migration_0008_has_run_python_operation() -> None:
    mod = importlib.import_module("taxomesh.contrib.django.migrations.0008_unique_external_id")
    op_types = [type(op).__name__ for op in mod.Migration.operations]
    assert "RunPython" in op_types, f"Migration 0008 must contain RunPython operation, got: {op_types}"


def test_migration_0008_has_alter_field_operations() -> None:
    from django.db.migrations.operations import AlterField  # noqa: PLC0415

    mod = importlib.import_module("taxomesh.contrib.django.migrations.0008_unique_external_id")
    alter_ops = [op for op in mod.Migration.operations if isinstance(op, AlterField)]
    assert len(alter_ops) == 4, f"Migration 0008 must contain 4 AlterField operations, got: {len(alter_ops)}"


# ---------------------------------------------------------------------------
# DB-level uniqueness enforced after migration
# ---------------------------------------------------------------------------


def test_unique_constraint_enforced_at_db_level() -> None:
    """Two items with the same non-None external_id must raise IntegrityError."""
    from uuid import uuid4  # noqa: PLC0415

    import django.db  # noqa: PLC0415

    from taxomesh.contrib.django.models import ItemModel  # noqa: PLC0415

    eid = f"unique-test-{uuid4()}"
    ItemModel.objects.create(item_id=uuid4(), name="A", external_id=eid)
    with pytest.raises(django.db.IntegrityError):
        ItemModel.objects.create(item_id=uuid4(), name="B", external_id=eid)


def test_multiple_null_external_ids_are_allowed() -> None:
    """Multiple NULL external_ids must not trigger unique constraint violation."""
    from uuid import uuid4  # noqa: PLC0415

    from taxomesh.contrib.django.models import ItemModel  # noqa: PLC0415

    ids = [ItemModel.objects.create(item_id=uuid4(), name="NullItem", external_id=None).item_id for _ in range(3)]

    assert ItemModel.objects.filter(item_id__in=ids, external_id__isnull=True).count() == 3


# ---------------------------------------------------------------------------
# Migration 0013: the indexes of the ordered listings end in their identifier
# ---------------------------------------------------------------------------

INDEXES_END_IN_IDENTIFIER = "taxomesh.contrib.django.migrations.0013_indexes_end_in_identifier"

# The columns of each index, by table and name: in 1.1.0, then after 0013.
INDEX_COLUMNS: dict[tuple[str, str], tuple[list[str], list[str]]] = {
    ("taxomesh_item_category_link", "taxomesh_itemlink_cat_sort_idx"): (
        ["category_id", "sort_index"],
        ["category_id", "sort_index", "item_id"],
    ),
    ("taxomesh_category_parent_link", "taxomesh_catlink_par_sort_idx"): (
        ["parent_category_id", "sort_index"],
        ["parent_category_id", "sort_index", "category_id"],
    ),
    ("taxomesh_item", "taxomesh_item_name_idx"): (["name"], ["name", "item_id"]),
    ("taxomesh_category", "taxomesh_category_name_idx"): (["name"], ["name", "category_id"]),
}


def test_migration_0014_is_the_latest_migration() -> None:
    migrations_dir = Path(__file__).resolve().parents[3] / "taxomesh" / "contrib" / "django" / "migrations"
    numbered = sorted(path.stem for path in migrations_dir.glob("[0-9][0-9][0-9][0-9]_*.py"))

    assert numbered[-2:] == [INDEXES_END_IN_IDENTIFIER.rsplit(".", 1)[1], "0014_item_category_link"]


def test_migration_0013_depends_on_0012() -> None:
    mod = importlib.import_module(INDEXES_END_IN_IDENTIFIER)
    assert mod.Migration.dependencies == [("taxomesh_contrib_django", "0012_implicit_root")]


def test_migration_0013_replaces_each_index_under_its_name() -> None:
    from django.db import migrations  # noqa: PLC0415

    operations = importlib.import_module(INDEXES_END_IN_IDENTIFIER).Migration.operations
    removed = [op.name for op in operations if isinstance(op, migrations.RemoveIndex)]
    added = [op.index.name for op in operations if isinstance(op, migrations.AddIndex)]
    names = sorted(name for _, name in INDEX_COLUMNS)
    assert len(operations) == 8
    assert sorted(removed) == sorted(added) == names


def _stored_table(table: str) -> str:
    """The table as the database names it now: before migration 0014, an item's category links had another."""
    from django.db import connection  # noqa: PLC0415

    earlier = {"taxomesh_item_category_link": "taxomesh_item_parent_link"}.get(table, table)
    return table if table in connection.introspection.table_names() else earlier


def _columns() -> dict[tuple[str, str], list[str]]:
    from django.db import connection  # noqa: PLC0415

    with connection.cursor() as cursor:
        return {
            (table, name): connection.introspection.get_constraints(cursor, _stored_table(table))[name]["columns"]
            for table, name in INDEX_COLUMNS
        }


def _stored_rows() -> list[tuple[object, ...]]:
    from django.db import connection  # noqa: PLC0415

    from taxomesh.contrib.django.models import CategoryModel, CategoryParentLinkModel, ItemModel  # noqa: PLC0415

    with connection.cursor() as cursor:
        table = _stored_table("taxomesh_item_category_link")
        cursor.execute(f"SELECT id, item_id, category_id, sort_index FROM {table} ORDER BY id")
        item_category_links = list(cursor.fetchall())
    return [
        *CategoryModel.objects.order_by("category_id").values_list(),
        *ItemModel.objects.order_by("item_id").values_list(),
        *CategoryParentLinkModel.objects.order_by("pk").values_list(),
        *item_category_links,
    ]


@pytest.mark.django_db(transaction=True)
def test_migration_0013_reverses_and_changes_no_row() -> None:
    from django.core.management import call_command  # noqa: PLC0415

    from taxomesh.adapters.repositories.django_repository import DjangoRepository  # noqa: PLC0415
    from taxomesh.application.service import TaxomeshService  # noqa: PLC0415

    svc = TaxomeshService(repository=DjangoRepository())
    parent = svc.categories.create("Parent")
    for n in range(3):
        child = svc.categories.create("Same", external_id=f"c{n}")
        svc.categories.add_parent(child, parent, sort_index=0)
        svc.items.add_to_category(svc.items.create("Same", external_id=f"i{n}"), child, sort_index=0)
    before = _stored_rows()

    call_command("migrate", "taxomesh_contrib_django", "0012_implicit_root", verbosity=0)
    assert _columns() == {key: columns[0] for key, columns in INDEX_COLUMNS.items()}
    assert _stored_rows() == before

    call_command("migrate", "taxomesh_contrib_django", verbosity=0)
    assert _columns() == {key: columns[1] for key, columns in INDEX_COLUMNS.items()}
    assert _stored_rows() == before
