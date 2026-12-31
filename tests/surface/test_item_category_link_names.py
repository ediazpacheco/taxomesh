"""An item in a category has one name, ``ItemCategoryLink``, wherever a caller or a backend author reads it."""

from typing import get_protocol_members

import taxomesh
from taxomesh.ports.repository import TaxomeshOptionalRepositoryBase, TaxomeshRepositoryBase
from tests.surface._surface import SUBJECTS, public_names

REQUIRED_MEMBERS = {"save_item_category_link", "delete_item_category_link", "list_item_category_links"}
OPTIONAL_MEMBERS = {"find_last_item_category_link", "save_item_category_links"}


def _says_parent_for_the_category_of_an_item(name: str) -> bool:
    return "itemparent" in name.lower().replace("_", "")


def test_the_model_is_exported_under_one_name() -> None:
    assert "ItemCategoryLink" in taxomesh.__all__
    assert "ItemParentLink" not in taxomesh.__all__
    assert not hasattr(taxomesh, "ItemParentLink")


def test_the_port_names_the_link_as_the_model_does() -> None:
    assert get_protocol_members(TaxomeshRepositoryBase) >= REQUIRED_MEMBERS
    assert get_protocol_members(TaxomeshOptionalRepositoryBase) >= OPTIONAL_MEMBERS


def test_no_public_name_says_parent_for_the_category_of_an_item() -> None:
    """The glossary keeps "parent" for a category above a category. The parent of a category link is no word."""
    names = [*taxomesh.__all__, *(name for subject in SUBJECTS for name in public_names(subject))]

    assert not [name for name in names if _says_parent_for_the_category_of_an_item(name)]


def test_the_probe_knows_the_old_names() -> None:
    assert _says_parent_for_the_category_of_an_item("ItemParentLink")
    assert _says_parent_for_the_category_of_an_item("find_last_item_parent_link")
    assert not _says_parent_for_the_category_of_an_item("save_category_parent_link")
    assert not _says_parent_for_the_category_of_an_item("ItemCategoryLink")
