"""Names that tell two things apart: a member and its neighbor, two kinds of error, a field and its subject."""

import dataclasses

import pytest

import taxomesh
from taxomesh.adapters.cli.main import category_app, item_app
from taxomesh.application.collections.categories import CategoryCollection
from taxomesh.application.collections.items import ItemCollection
from taxomesh.contrib.api import errors, schemas
from taxomesh.domain.info import TaxomeshInfo
from taxomesh.exceptions import TaxomeshError, TaxomeshValidationError
from tests.surface._surface import public_names


def _error_names() -> set[str]:
    return {name for name in taxomesh.__all__ if name.endswith("Error")}


class TestTheListingOfRelationLinks:
    """``list_related`` returns items and ``list_relation_links`` the links, so the two names differ by a noun."""

    def test_the_collection_names_what_the_listing_returns(self) -> None:
        assert hasattr(ItemCollection, "list_relation_links")
        assert not hasattr(ItemCollection, "list_relations")

    def test_the_command_has_the_name_of_the_member(self) -> None:
        commands = {command.name for command in item_app.registered_commands}

        assert "list-relation-links" in commands
        assert "list-relations" not in commands


class TestTheListingOfTheTopLevel:
    """A member that returns a list says ``list``, so the top level is ``list_roots``."""

    def test_the_collection_says_list(self) -> None:
        assert hasattr(CategoryCollection, "list_roots")
        assert not hasattr(CategoryCollection, "roots")

    def test_the_command_has_the_name_of_the_member(self) -> None:
        commands = {command.name for command in category_app.registered_commands}

        assert "list-roots" in commands
        assert "roots" not in commands


class TestOneKindOfErrorOneWord:
    def test_a_value_that_another_entity_has_is_a_duplicate(self) -> None:
        """The slug and the external id are unique within their kind, and their two errors say so alike."""
        assert {"TaxomeshDuplicateSlugError", "TaxomeshDuplicateExternalIdError"} <= _error_names()
        assert "TaxomeshExternalIdConflictError" not in _error_names()
        assert issubclass(taxomesh.TaxomeshDuplicateExternalIdError, TaxomeshValidationError)

    def test_conflict_names_the_version_alone(self) -> None:
        assert {name for name in _error_names() if "Conflict" in name} == {"TaxomeshVersionConflictError"}

    def test_the_error_for_the_name_of_the_implicit_root_says_reserved_name(self) -> None:
        assert "TaxomeshReservedNameError" in _error_names()
        assert "TaxomeshRootCategoryError" not in _error_names()
        assert issubclass(taxomesh.TaxomeshReservedNameError, TaxomeshValidationError)

    def test_the_http_mapping_says_what_it_returns(self) -> None:
        assert not hasattr(errors, "to_tuple")
        assert errors.to_status_and_body(TaxomeshError("x"))[0] == 500


class TestTheCorpusFieldsSayWhichCorpus:
    def test_the_two_sizes_are_of_the_search_corpus(self) -> None:
        fields = {field.name for field in dataclasses.fields(TaxomeshInfo)}

        assert {"item_search_corpus_size", "category_search_corpus_size"} <= fields
        assert not {"item_corpus_size", "category_corpus_size"} & fields


LINK_VERBS = {
    "add_to_category": "place_in",
    "remove_from_category": "remove_from",
    "add_tag": "tag",
    "remove_tag": "untag",
    "add_relation": "relate",
    "remove_relation": "unrelate",
}


class TestALinkIsAddedAndRemoved:
    """The four links are stored with ``add_`` and deleted with ``remove_``, so one tells how to write the others."""

    @pytest.mark.parametrize(("new", "old"), LINK_VERBS.items())
    def test_the_item_collection_says_add_and_remove(self, new: str, old: str) -> None:
        assert hasattr(ItemCollection, new)
        assert not hasattr(ItemCollection, old)

    def test_the_commands_have_the_names_of_the_members(self) -> None:
        commands = {command.name for command in item_app.registered_commands}

        assert {name.replace("_", "-") for name in LINK_VERBS} <= commands
        assert not {name.replace("_", "-") for name in LINK_VERBS.values()} & commands

    @pytest.mark.parametrize("collection", [CategoryCollection, ItemCollection])
    def test_every_add_has_its_remove(self, collection: type) -> None:
        adds = [name for name in public_names(collection) if name.startswith("add_")]

        assert adds
        for name in adds:
            inverse = name.replace("add_to_", "remove_from_") if "_to_" in name else name.replace("add_", "remove_")
            assert hasattr(collection, inverse), f"{name} has no {inverse}"

    def test_the_request_schema_follows_the_member(self) -> None:
        assert hasattr(schemas, "AddItemToCategoryRequest")
        assert not hasattr(schemas, "PlaceItemRequest")


class TestAnErrorSaysWhatFailed:
    def test_a_cycle_is_a_cycle(self) -> None:
        assert "TaxomeshCycleError" in _error_names()
        assert "TaxomeshCyclicDependencyError" not in _error_names()
        assert issubclass(taxomesh.TaxomeshCycleError, TaxomeshValidationError)

    def test_a_relation_that_is_refused_is_an_invalid_relation(self) -> None:
        assert "TaxomeshInvalidRelationError" in _error_names()
        assert "TaxomeshRelationError" not in _error_names()
        assert issubclass(taxomesh.TaxomeshInvalidRelationError, TaxomeshValidationError)
