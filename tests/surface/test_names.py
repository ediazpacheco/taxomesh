"""Names that tell two things apart: a member and its neighbor, two kinds of error, a field and its subject."""

import dataclasses
import inspect

import click
import pytest
from pydantic import BaseModel
from typer.main import get_command

import taxomesh
from taxomesh.adapters.cli.main import category_app, item_app
from taxomesh.application.collections.categories import CategoryCollection
from taxomesh.application.collections.items import ItemCollection
from taxomesh.application.service import TaxomeshService
from taxomesh.contrib.api import errors, schemas
from taxomesh.domain.graph import CategoryNode, TaxomeshGraph
from taxomesh.domain.info import TaxomeshInfo
from taxomesh.domain.related import RelatedItems
from taxomesh.exceptions import TaxomeshError, TaxomeshValidationError
from taxomesh.ports.repository import TaxomeshRepositoryBase
from tests.surface._surface import SUBJECTS, public_names


def _error_names() -> set[str]:
    return {name for name in taxomesh.__all__ if name.endswith("Error")}


class TestTheListingOfRelationLinks:
    """``list_relation_links`` returns the links, and its name says so."""

    def test_the_collection_names_what_the_listing_returns(self) -> None:
        assert hasattr(ItemCollection, "list_relation_links")
        assert not hasattr(ItemCollection, "list_relations")

    def test_the_command_has_the_name_of_the_member(self) -> None:
        commands = {command.name for command in item_app.registered_commands}

        assert "list-relation-links" in commands
        assert "list-relations" not in commands


class TestTheListingOfTheTopLevel:
    """A member that returns a list says ``list``, so the root categories are ``list_roots``."""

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


# The first word of a public method. A name outside this set is a noun, and a noun is a property.
METHOD_VERBS = {
    "add",
    "count",
    "create",
    "delete",
    "describe",
    "get",
    "list",
    "load",
    "move",
    "remove",
    "reorder",
    "save",
    "search",
    "update",
    "walk",
}
# ``atomic`` is the name that Django gives the same thing, ``transaction.atomic()``.
METHODS_THAT_KEEP_ANOTHER_NAME = {"atomic"}
CLASSES_WITH_PUBLIC_METHODS = [*SUBJECTS, CategoryNode, TaxomeshGraph, RelatedItems]


def _public_methods(subject: type) -> list[str]:
    return [
        name
        for name, member in inspect.getmembers(subject, callable)
        if not name.startswith("_") and not isinstance(inspect.getattr_static(subject, name), property)
    ]


class TestAMethodIsAVerb:
    """A method does something, so its first word is a verb, and what a noun names is a property."""

    @pytest.mark.parametrize("subject", CLASSES_WITH_PUBLIC_METHODS)
    def test_the_first_word_of_a_public_method_is_a_verb(self, subject: type) -> None:
        offenders = [
            name
            for name in _public_methods(subject)
            if name.split("_")[0] not in METHOD_VERBS and name not in METHODS_THAT_KEEP_ANOTHER_NAME
        ]

        assert not offenders, f"{subject.__name__}: a method starts with a verb: {offenders}"

    @pytest.mark.parametrize("name", ["ancestors", "descendants", "children", "parents", "items", "category"])
    def test_what_a_node_holds_is_a_property(self, name: str) -> None:
        assert isinstance(inspect.getattr_static(CategoryNode, name), property)

    def test_the_service_loads_the_graph(self) -> None:
        assert hasattr(TaxomeshService, "load_graph")
        assert not hasattr(TaxomeshService, "graph")

    def test_the_related_items_are_listed_by_relation_type(self) -> None:
        assert hasattr(RelatedItems, "list_items_by_relation_type")
        assert not hasattr(RelatedItems, "list_items_of_type")
        assert not hasattr(RelatedItems, "of_type")


class TestAListingOfRelatedItemsSaysItems:
    """``list_related_items`` returns items and ``list_relation_links`` the links: each name ends in its noun."""

    @pytest.mark.parametrize(
        ("new", "old"), [("list_related_items", "list_related"), ("get_many_related_items", "get_many_related")]
    )
    def test_the_collection_names_the_items(self, new: str, old: str) -> None:
        assert hasattr(ItemCollection, new)
        assert not hasattr(ItemCollection, old)

    def test_the_command_has_the_name_of_the_member(self) -> None:
        commands = {command.name for command in item_app.registered_commands}

        assert "list-related-items" in commands
        assert "list-related" not in commands


class TestTheIdentifierOfAParentHasOneName:
    """The port and the link model say ``parent_category_id``, so a request and a command option say it too."""

    @pytest.mark.parametrize("schema", [schemas.AddCategoryParentRequest, schemas.SearchCategoriesRequest])
    def test_the_request_schemas_say_parent_category_id(self, schema: type[BaseModel]) -> None:
        assert "parent_category_id" in schema.model_fields
        assert "parent_id" not in schema.model_fields

    @pytest.mark.parametrize("command", ["list", "add-parent", "remove-parent"])
    def test_the_commands_say_parent_category_id(self, command: str) -> None:
        group = get_command(category_app)
        assert isinstance(group, click.Group)
        options = {option for parameter in group.commands[command].params for option in parameter.opts}

        assert "--parent-category-id" in options
        assert "--parent-id" not in options


class TestThePortReadsWithTheVerbsOfTheService:
    """A lookup is ``get`` and a batch lookup ``get_many``, on the port as on the collections."""

    def test_no_member_finds_or_maps(self) -> None:
        members = [name for subject in SUBJECTS for name in public_names(subject)]
        assert [name for name in members if name.startswith(("find", "map"))] == []

    @pytest.mark.parametrize("entity", ["item", "category"])
    @pytest.mark.parametrize("key", ["slug", "external_id"])
    def test_the_lookups_of_a_collection_have_their_pair_on_the_port(self, entity: str, key: str) -> None:
        plural = {"item": "items", "category": "categories"}[entity]
        collection = {"item": ItemCollection, "category": CategoryCollection}[entity]
        assert hasattr(collection, f"get_by_{key}")
        assert hasattr(collection, f"get_many_by_{key}")
        assert hasattr(TaxomeshRepositoryBase, f"get_{entity}_by_{key}")
        assert hasattr(TaxomeshRepositoryBase, f"get_many_{plural}_by_{key}")
