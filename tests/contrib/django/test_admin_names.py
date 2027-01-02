"""The public names of the Django admin: each new name exists, and each earlier one is gone."""

import json
import uuid
from typing import get_type_hints

import pytest

django = pytest.importorskip("django", reason="Django is not installed")

from django.contrib import admin as django_admin  # noqa: E402
from django.test import Client  # noqa: E402
from django.urls import NoReverseMatch, reverse  # noqa: E402

from taxomesh import TaxomeshService  # noqa: E402
from taxomesh.adapters.repositories.django_repository import DjangoRepository  # noqa: E402
from taxomesh.contrib.django import admin as taxomesh_admin  # noqa: E402
from taxomesh.contrib.django import graph_sort, graph_types, widgets  # noqa: E402
from taxomesh.contrib.django.models import CategoryModel, ItemModel, TagModel  # noqa: E402
from taxomesh.contrib.django.templatetags import taxomesh_tags  # noqa: E402

ADMIN_CLASSES = (
    "TaxomeshForeignKeyMixin",
    "TaxomeshLinkedRecordMixin",
    "CategoryAdmin",
    "ItemAdmin",
    "TagAdmin",
    "CategoryForm",
    "TagForm",
    "CategoryParentsInline",
    "CategoryChildrenInline",
    "CategoryItemsInline",
    "ItemCategoriesInline",
    "ItemTagsInline",
    "ItemOutgoingRelationsInline",
    "ItemIncomingRelationsInline",
)
EARLIER_ADMIN_CLASSES = (
    "TaxomeshLinkedFKMixin",
    "TaxomeshAdminMixin",
    "CategoryModelAdmin",
    "ItemModelAdmin",
    "TagModelAdmin",
    "CategoryModelForm",
    "TagModelForm",
    "CategoryChildLinkForm",
    "CategoryParentLinkInline",
    "CategoryChildLinkInline",
    "CategoryItemLinkInline",
    "ItemCategoryLinkInline",
    "ItemTagLinkInline",
    "OutgoingRelationLinkInline",
    "IncomingRelationLinkInline",
)
ADMIN_CONSTANTS = (
    "NO_PARENT",
    "GRAPH_MOVE_URL_NAME",
    "GRAPH_MOVE_PATH",
    "GRAPH_ENTRY_KIND_ITEM",
    "GRAPH_ENTRY_KIND_CATEGORY",
)
EARLIER_ADMIN_CONSTANTS = (
    "TOP_LEVEL_FIELD",
    "TOP_LEVEL_PARENT",
    "GRAPH_REPARENT_URL_NAME",
    "GRAPH_REPARENT_PATH",
    "DRAG_KIND_ITEM",
    "DRAG_KIND_CATEGORY",
)


class TestClasses:
    """The classes of the admin and of its widgets."""

    @pytest.mark.parametrize("name", ADMIN_CLASSES)
    def test_the_admin_has_the_class(self, name: str) -> None:
        assert isinstance(getattr(taxomesh_admin, name), type)

    @pytest.mark.parametrize("name", EARLIER_ADMIN_CLASSES)
    def test_the_admin_has_no_earlier_class(self, name: str) -> None:
        assert not hasattr(taxomesh_admin, name)

    def test_the_widgets_have_the_two_classes(self) -> None:
        assert isinstance(widgets.TaxomeshForeignKeyWidget, type)
        assert isinstance(widgets.JsonObjectFormField, type)
        assert not hasattr(widgets, "TaxomeshLinkedFKWidget")
        assert not hasattr(widgets, "JsonEditorFormField")

    def test_each_model_is_registered_with_its_admin(self) -> None:
        registry = django_admin.site._registry
        assert type(registry[CategoryModel]) is taxomesh_admin.CategoryAdmin
        assert type(registry[ItemModel]) is taxomesh_admin.ItemAdmin
        assert type(registry[TagModel]) is taxomesh_admin.TagAdmin

    def test_each_admin_lists_its_inlines(self) -> None:
        assert taxomesh_admin.CategoryAdmin.inlines == [
            taxomesh_admin.CategoryParentsInline,
            taxomesh_admin.CategoryChildrenInline,
            taxomesh_admin.CategoryItemsInline,
        ]
        assert taxomesh_admin.ItemAdmin.inlines == [
            taxomesh_admin.ItemCategoriesInline,
            taxomesh_admin.ItemOutgoingRelationsInline,
            taxomesh_admin.ItemIncomingRelationsInline,
            taxomesh_admin.ItemTagsInline,
        ]

    def test_both_inlines_of_parent_links_use_one_form(self) -> None:
        assert taxomesh_admin.CategoryParentsInline.form is taxomesh_admin.CategoryParentLinkForm
        assert taxomesh_admin.CategoryChildrenInline.form is taxomesh_admin.CategoryParentLinkForm

    def test_the_forms_of_the_admins(self) -> None:
        assert taxomesh_admin.CategoryAdmin.form is taxomesh_admin.CategoryForm
        assert taxomesh_admin.TagAdmin.form is taxomesh_admin.TagForm
        assert isinstance(taxomesh_admin.TagForm.base_fields["metadata"], widgets.JsonObjectFormField)


class TestMembers:
    """The members, the attributes and the constants of the admin."""

    @pytest.mark.parametrize(
        "name", ["is_root_category", "graph_move_view", "graph_reorder_view", "graph_sort_modes", "graph_view"]
    )
    def test_the_category_admin_has_the_member(self, name: str) -> None:
        assert hasattr(taxomesh_admin.CategoryAdmin, name)

    @pytest.mark.parametrize("name", ["at_top_level", "reparent_view", "reorder_view", "sort_modes"])
    def test_the_category_admin_has_no_earlier_member(self, name: str) -> None:
        assert not hasattr(taxomesh_admin.CategoryAdmin, name)

    def test_the_root_category_flag_is_a_read_only_field(self) -> None:
        assert "is_root_category" in taxomesh_admin.CategoryAdmin.fields
        assert "is_root_category" in taxomesh_admin.CategoryAdmin.readonly_fields

    @pytest.mark.parametrize("name", ADMIN_CONSTANTS)
    def test_the_module_has_the_constant(self, name: str) -> None:
        assert isinstance(getattr(taxomesh_admin, name), str)

    @pytest.mark.parametrize("name", EARLIER_ADMIN_CONSTANTS)
    def test_the_module_has_no_earlier_constant(self, name: str) -> None:
        assert not hasattr(taxomesh_admin, name)

    def test_the_field_of_the_root_category_flag_is_private(self) -> None:
        assert taxomesh_admin._ROOT_CATEGORY_FIELD == "is_root_category"
        assert not hasattr(taxomesh_admin, "ROOT_CATEGORY_FIELD")

    def test_the_values_of_the_constants(self) -> None:
        assert taxomesh_admin.NO_PARENT == ""
        assert taxomesh_admin.GRAPH_MOVE_URL_NAME == "taxomesh_contrib_django_graph_move"
        assert taxomesh_admin.GRAPH_MOVE_PATH == "graph/move/"
        assert taxomesh_admin.GRAPH_ENTRY_KIND_ITEM == "item"
        assert taxomesh_admin.GRAPH_ENTRY_KIND_CATEGORY == "category"

    def test_the_move_of_the_graph_has_its_url(self) -> None:
        assert reverse("admin:taxomesh_contrib_django_graph_move").endswith("/categorymodel/graph/move/")
        with pytest.raises(NoReverseMatch):
            reverse("admin:taxomesh_contrib_django_graph_reparent")

    def test_the_columns_of_the_linked_record(self) -> None:
        mixin = taxomesh_admin.TaxomeshLinkedRecordMixin
        assert hasattr(mixin, "linked_record_url")
        assert hasattr(mixin, "external_id_with_linked_record_url")
        assert not hasattr(mixin, "external_id_with_link")
        assert "external_id_with_linked_record_url" in taxomesh_admin.CategoryAdmin.list_display
        assert "external_id_with_linked_record_url" in taxomesh_admin.ItemAdmin.list_display

    def test_the_attribute_that_names_the_field_of_the_external_id(self) -> None:
        mixin = taxomesh_admin.TaxomeshItemCategoriesMixin
        assert mixin.taxomesh_external_id_field == "pk"
        assert not hasattr(mixin, "taxomesh_external_id_attr")


class TestGraphPage:
    """The sort modes, the entries and the requests of the graph page."""

    def test_the_sort_module(self) -> None:
        assert callable(graph_sort.sort_by_sort_index)
        assert callable(graph_sort.sort_by_sort_index_descending)
        assert hasattr(graph_sort, "SortModeFunction")
        assert graph_sort.DEFAULT_SORT_MODE_KEY == "sort_index_asc"
        for earlier in ("sort_index_asc", "sort_index_desc", "SortModeFn", "DEFAULT_SORT_MODE"):
            assert not hasattr(graph_sort, earlier)

    def test_the_two_shipped_modes_keep_their_keys(self) -> None:
        assert [(key, function) for key, _label, function in graph_sort.DEFAULT_SORT_MODES] == [
            ("sort_index_asc", graph_sort.sort_by_sort_index),
            ("sort_index_desc", graph_sort.sort_by_sort_index_descending),
        ]
        assert taxomesh_admin.CategoryAdmin.graph_sort_modes == graph_sort.DEFAULT_SORT_MODES

    def test_the_keys_of_a_graph_entry(self) -> None:
        keys = set(get_type_hints(graph_types.GraphEntry))
        assert {"id", "parent_id", "linked_record_url", "has_children"} <= keys
        assert not {"uuid", "parent_uuid", "linked_url", "has_descendants"} & keys

    def test_the_keys_of_a_relation_entry(self) -> None:
        assert set(get_type_hints(graph_types.RelationEntry)) == {
            "relation_type",
            "target_item_name",
            "target_item_id",
        }

    @pytest.mark.django_db
    def test_a_move_reads_the_new_fields(self, admin_client: Client) -> None:
        svc = TaxomeshService(repository=DjangoRepository())
        first = svc.categories.create(name="First")
        second = svc.categories.create(name="Second")
        item = svc.items.create(name="Moved")
        svc.items.add_to_category(item, first)

        body = {
            "kind": "item",
            "id": str(item.item_id),
            "from_parent_id": str(first.category_id),
            "to_parent_id": str(second.category_id),
            "before_id": None,
        }
        response = admin_client.post(
            reverse("admin:taxomesh_contrib_django_graph_move"), json.dumps(body), content_type="application/json"
        )

        assert response.status_code == 200, response.content
        assert [found.item_id for found in svc.items.list(category=second)] == [item.item_id]

    @pytest.mark.django_db
    def test_a_move_refuses_the_earlier_fields(self, admin_client: Client) -> None:
        body = {
            "kind": "item",
            "node_uuid": str(uuid.uuid4()),
            "old_parent_uuid": str(uuid.uuid4()),
            "new_parent_uuid": str(uuid.uuid4()),
            "insert_before_uuid": None,
        }
        response = admin_client.post(
            reverse("admin:taxomesh_contrib_django_graph_move"), json.dumps(body), content_type="application/json"
        )

        assert response.status_code == 400
        assert response.json() == {"error": "Missing field: id"}

    @pytest.mark.django_db
    def test_a_reorder_reads_the_new_fields(self, admin_client: Client) -> None:
        svc = TaxomeshService(repository=DjangoRepository())
        category = svc.categories.create(name="Holder")
        first = svc.items.create(name="One")
        second = svc.items.create(name="Two")
        svc.items.add_to_category(first, category)
        svc.items.add_to_category(second, category)

        url = reverse("admin:taxomesh_contrib_django_graph_reorder")
        body = {
            "kind": "item",
            "parent_id": str(category.category_id),
            "ordered_ids": [str(second.item_id), str(first.item_id)],
        }
        response = admin_client.post(url, json.dumps(body), content_type="application/json")
        assert response.status_code == 200, response.content
        assert [found.item_id for found in svc.items.list(category=category)] == [second.item_id, first.item_id]

        earlier = {"kind": "item", "parent_uuid": body["parent_id"], "ordered_uuids": body["ordered_ids"]}
        response = admin_client.post(url, json.dumps(earlier), content_type="application/json")
        assert response.status_code == 400
        assert response.json() == {"error": "Missing field: parent_id"}

    @pytest.mark.django_db
    def test_the_children_view_reads_parent_id(self, admin_client: Client) -> None:
        svc = TaxomeshService(repository=DjangoRepository())
        category = svc.categories.create(name="Opened")
        item = svc.items.create(name="Inside")
        svc.items.add_to_category(item, category)

        url = reverse("admin:taxomesh_contrib_django_graph_children")
        response = admin_client.get(url, {"parent_id": str(category.category_id), "depth": "1"})
        assert response.status_code == 200
        html = response.content.decode()
        assert f'data-id="{item.item_id}"' in html
        assert f'data-parent-id="{category.category_id}"' in html
        assert "uuid" not in html

        response = admin_client.get(url, {"parent_uuid": str(category.category_id), "depth": "1"})
        assert response.status_code == 400
        assert response.json() == {"error": "Missing or invalid parent_id or depth"}


class TestOutsideTheModule:
    """The template tags, and the member of the repository that the admin calls."""

    def test_the_tag_library(self) -> None:
        assert "get_value" in taxomesh_tags.register.filters
        assert "get_item" not in taxomesh_tags.register.filters
        assert "get_taxomesh_version_info" in taxomesh_tags.register.tags
        assert "taxomesh_version_info" not in taxomesh_tags.register.tags
        assert taxomesh_tags.get_value({"key": "value"}, "key") == "value"
        assert taxomesh_tags.get_value({"key": "value"}, "absent") is None

    @pytest.mark.django_db
    def test_the_queryset_of_the_enabled_categories(self) -> None:
        svc = TaxomeshService(repository=DjangoRepository())
        enabled = svc.categories.create(name="Enabled")
        disabled = svc.categories.create(name="Disabled")
        svc.categories.update(disabled, enabled=False)

        queryset = DjangoRepository().get_enabled_categories_queryset()

        assert [row.category_id for row in queryset] == [enabled.category_id]
        assert not hasattr(DjangoRepository, "assignable_categories_qs")
