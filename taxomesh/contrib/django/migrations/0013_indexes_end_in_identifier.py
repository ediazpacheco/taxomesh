"""Migration 0013: each index that serves an ordered listing ends in the identifier that the order ends in.

The four indexes keep their names, and each gets the identifier as its last column:

- ``taxomesh_itemlink_cat_sort_idx``: ``category_id``, ``sort_index``, ``item_id``;
- ``taxomesh_catlink_par_sort_idx``: ``parent_category_id``, ``sort_index``, ``category_id``;
- ``taxomesh_item_name_idx``: ``name``, ``item_id``;
- ``taxomesh_category_name_idx``: ``name``, ``category_id``.

Each listing that one of them serves orders its rows by the sort index or the name, then by the
identifier. So a page of such a listing with tied sort indexes, or tied names, reads its rows in the
order of the index, and the database does not sort them. The migration changes no stored row. Each
operation reverses, so migrating back to ``0012_implicit_root`` gives the indexes their earlier
columns.
"""

from django.db import migrations, models


class Migration(migrations.Migration):
    """Replace each of the four indexes with one of the same name that ends in its identifier."""

    dependencies = [
        ("taxomesh_contrib_django", "0012_implicit_root"),
    ]

    operations = [
        migrations.RemoveIndex(model_name="itemparentlinkmodel", name="taxomesh_itemlink_cat_sort_idx"),
        migrations.AddIndex(
            model_name="itemparentlinkmodel",
            index=models.Index(fields=["category_id", "sort_index", "item_id"], name="taxomesh_itemlink_cat_sort_idx"),
        ),
        migrations.RemoveIndex(model_name="categoryparentlinkmodel", name="taxomesh_catlink_par_sort_idx"),
        migrations.AddIndex(
            model_name="categoryparentlinkmodel",
            index=models.Index(
                fields=["parent_category_id", "sort_index", "category_id"], name="taxomesh_catlink_par_sort_idx"
            ),
        ),
        migrations.RemoveIndex(model_name="itemmodel", name="taxomesh_item_name_idx"),
        migrations.AddIndex(
            model_name="itemmodel",
            index=models.Index(fields=["name", "item_id"], name="taxomesh_item_name_idx"),
        ),
        migrations.RemoveIndex(model_name="categorymodel", name="taxomesh_category_name_idx"),
        migrations.AddIndex(
            model_name="categorymodel",
            index=models.Index(fields=["name", "category_id"], name="taxomesh_category_name_idx"),
        ),
    ]
