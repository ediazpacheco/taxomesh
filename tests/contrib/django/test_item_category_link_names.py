"""The Django model, the inline and the mixin of an item in a category say ``ItemCategory``."""

import pytest

from taxomesh.contrib.django import admin, models


@pytest.mark.parametrize(
    ("module", "name", "old"),
    [
        (models, "ItemCategoryLinkModel", "ItemParentLinkModel"),
        (models, "ITEM_CATEGORY_LINK_TABLE", "ITEM_PARENT_LINK_TABLE"),
        (admin, "ItemCategoryLinkInline", "ItemParentLinkInline"),
        (admin, "TaxomeshItemCategoriesMixin", "ItemCategoryAssignmentMixin"),
        (admin, "OutgoingRelationLinkInline", "OutgoingRelationInline"),
        (admin, "IncomingRelationLinkInline", "IncomingRelationInline"),
        (admin, "HasSlugListFilter", "HasSlugFilter"),
    ],
)
def test_the_name_is_the_new_one(module: object, name: str, old: str) -> None:
    assert hasattr(module, name)
    assert not hasattr(module, old)


def test_the_table_has_the_name_of_the_model() -> None:
    assert models.ITEM_CATEGORY_LINK_TABLE == "taxomesh_item_category_link"
    assert models.ItemCategoryLinkModel._meta.db_table == "taxomesh_item_category_link"
