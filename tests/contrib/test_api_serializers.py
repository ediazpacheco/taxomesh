"""Tests for taxomesh.contrib.api.serializers — graph_to_dict, items_to_list, categories_to_list."""

import json

import taxomesh.contrib.api as contrib_api
from taxomesh.application.service import TaxomeshService
from taxomesh.contrib.api.serializers import categories_to_list, graph_to_dict, items_to_list


class TestSerializersReExport:
    """serializers is accessible via taxomesh.contrib.api."""

    def test_serializers_importable_from_contrib_api(self) -> None:
        """from taxomesh.contrib.api import serializers succeeds."""
        from taxomesh.contrib.api import serializers  # noqa: PLC0415

        assert callable(serializers.graph_to_dict)

    def test_serializers_in_all(self) -> None:
        """'serializers' appears in taxomesh.contrib.api.__all__."""
        assert "serializers" in contrib_api.__all__


class TestGraphToDictEmptyGraph:
    """graph_to_dict on an empty graph."""

    def test_returns_empty_roots(self, service: TaxomeshService) -> None:
        """Empty graph produces {"roots": []}."""
        graph = service.load_graph()
        result = graph_to_dict(graph)
        assert result == {"roots": []}


class TestGraphToDictSingleRoot:
    """One node in ``roots``, with no items or children."""

    def test_node_shape(self, service: TaxomeshService) -> None:
        """A node in ``roots`` has exactly category, items, and children keys."""
        service.categories.create(name="Music")
        graph = service.load_graph()
        result = graph_to_dict(graph)
        assert len(result["roots"]) == 1
        node = result["roots"][0]
        assert set(node.keys()) == {"category", "items", "children"}
        assert node["items"] == []
        assert node["children"] == []

    def test_category_matches_model_dump(self, service: TaxomeshService) -> None:
        """category dict equals category.model_dump(mode='json')."""
        cat = service.categories.create(name="Books")
        graph = service.load_graph()
        result = graph_to_dict(graph)
        assert result["roots"][0]["category"] == cat.model_dump(mode="json")


class TestGraphToDictRootWithItems:
    """A node in ``roots`` that has items but no children."""

    def test_items_match_model_dump(self, service: TaxomeshService) -> None:
        """items list contains dicts equal to item.model_dump()."""
        cat = service.categories.create(name="Jazz")
        item = service.items.create(name="Kind of Blue")
        service.items.add_to_category(item.item_id, cat.category_id)
        graph = service.load_graph()
        result = graph_to_dict(graph)
        node = result["roots"][0]
        assert len(node["items"]) == 1
        assert node["items"][0] == item.model_dump(mode="json")
        assert node["children"] == []


class TestGraphToDictRootWithChildren:
    """A node in ``roots`` that has children but no items."""

    def test_children_list_has_node_shape(self, service: TaxomeshService) -> None:
        """children list contains correctly shaped node dicts."""
        parent = service.categories.create(name="Fiction")
        child = service.categories.create(name="Fantasy")
        service.categories.add_parent(child.category_id, parent.category_id)
        graph = service.load_graph()
        result = graph_to_dict(graph)
        root_node = result["roots"][0]
        assert root_node["items"] == []
        assert len(root_node["children"]) == 1
        child_node = root_node["children"][0]
        assert set(child_node.keys()) == {"category", "items", "children"}
        assert child_node["category"] == child.model_dump(mode="json")
        assert child_node["children"] == []


class TestGraphToDictMultiLevel:
    """Multi-level nesting: root → child → grandchild."""

    def test_three_levels_preserved(self, service: TaxomeshService) -> None:
        """Nesting is preserved recursively at three levels."""
        root_cat = service.categories.create(name="Root")
        child_cat = service.categories.create(name="Child")
        grand_cat = service.categories.create(name="Grandchild")
        service.categories.add_parent(child_cat.category_id, root_cat.category_id)
        service.categories.add_parent(grand_cat.category_id, child_cat.category_id)
        graph = service.load_graph()
        result = graph_to_dict(graph)
        root_node = result["roots"][0]
        assert len(root_node["children"]) == 1
        child_node = root_node["children"][0]
        assert child_node["category"] == child_cat.model_dump(mode="json")
        assert len(child_node["children"]) == 1
        grand_node = child_node["children"][0]
        assert grand_node["category"] == grand_cat.model_dump(mode="json")
        assert grand_node["children"] == []


class TestGraphToDictMultipleRoots:
    """Several top-level categories."""

    def test_all_roots_present(self, service: TaxomeshService) -> None:
        """All top-level categories appear in the ``roots`` list."""
        service.categories.create(name="Alpha")
        service.categories.create(name="Beta")
        service.categories.create(name="Gamma")
        graph = service.load_graph()
        result = graph_to_dict(graph)
        assert len(result["roots"]) == 3
        names = {node["category"]["name"] for node in result["roots"]}
        assert names == {"Alpha", "Beta", "Gamma"}


class TestGraphToDictItemsAndChildren:
    """Node with both items and children simultaneously."""

    def test_items_and_children_both_present(self, service: TaxomeshService) -> None:
        """A node with both items and children serializes both correctly."""
        parent = service.categories.create(name="Science")
        child = service.categories.create(name="Physics")
        service.categories.add_parent(child.category_id, parent.category_id)
        item = service.items.create(name="Principia")
        service.items.add_to_category(item.item_id, parent.category_id)
        graph = service.load_graph()
        result = graph_to_dict(graph)
        root_node = result["roots"][0]
        assert len(root_node["items"]) == 1
        assert root_node["items"][0] == item.model_dump(mode="json")
        assert len(root_node["children"]) == 1
        assert root_node["children"][0]["category"] == child.model_dump(mode="json")


class TestGraphToDictJsonSerializable:
    """Output is JSON-serializable for any valid graph."""

    def test_empty_graph_json_safe(self, service: TaxomeshService) -> None:
        """Empty graph output passes json.dumps without raising TypeError."""
        result = graph_to_dict(service.load_graph())
        json.dumps(result)  # must not raise

    def test_populated_graph_json_safe(self, service: TaxomeshService) -> None:
        """Populated graph with categories, items, and children passes json.dumps."""
        cat = service.categories.create(name="History")
        child = service.categories.create(name="Ancient")
        service.categories.add_parent(child.category_id, cat.category_id)
        item = service.items.create(name="Sapiens")
        service.items.add_to_category(item.item_id, cat.category_id)
        result = graph_to_dict(service.load_graph())
        json.dumps(result)  # must not raise


# ---------------------------------------------------------------------------
# items_to_list
# ---------------------------------------------------------------------------


class TestItemsToList:
    """Tests for items_to_list serializer."""

    def test_single_item_returns_dict_with_string_uuid(self, service: TaxomeshService) -> None:
        """A single Item is serialized to a dict with item_id as a string."""
        item = service.items.create(name="Kind of Blue")
        result = items_to_list([item])
        assert len(result) == 1
        entry = result[0]
        assert isinstance(entry, dict)
        assert isinstance(entry["item_id"], str)
        assert entry["name"] == "Kind of Blue"

    def test_empty_list_returns_empty(self) -> None:
        """Empty input returns an empty list."""
        assert items_to_list([]) == []

    def test_multiple_items_all_serialized(self, service: TaxomeshService) -> None:
        """All items in the input are serialized."""
        items = [service.items.create(name=f"Item {i}") for i in range(3)]
        result = items_to_list(items)
        assert len(result) == 3
        assert all(isinstance(r, dict) for r in result)

    def test_output_matches_model_dump(self, service: TaxomeshService) -> None:
        """Each dict matches Item.model_dump(mode='json')."""
        item = service.items.create(name="Troilo")
        result = items_to_list([item])
        assert result[0] == item.model_dump(mode="json")

    def test_json_serializable(self, service: TaxomeshService) -> None:
        """Output passes json.dumps without raising."""
        item = service.items.create(name="Piazzolla")
        json.dumps(items_to_list([item]))  # must not raise


# ---------------------------------------------------------------------------
# categories_to_list
# ---------------------------------------------------------------------------


class TestCategoriesToList:
    """Tests for categories_to_list serializer."""

    def test_single_category_returns_dict_with_string_uuid(self, service: TaxomeshService) -> None:
        """A single Category is serialized to a dict with category_id as a string."""
        cat = service.categories.create(name="Tango")
        result = categories_to_list([cat])
        assert len(result) == 1
        entry = result[0]
        assert isinstance(entry, dict)
        assert isinstance(entry["category_id"], str)
        assert entry["name"] == "Tango"

    def test_empty_list_returns_empty(self) -> None:
        """Empty input returns an empty list."""
        assert categories_to_list([]) == []

    def test_multiple_categories_all_serialized(self, service: TaxomeshService) -> None:
        """All categories in the input are serialized."""
        cats = [service.categories.create(name=f"Cat {i}") for i in range(3)]
        result = categories_to_list(cats)
        assert len(result) == 3
        assert all(isinstance(r, dict) for r in result)

    def test_output_matches_model_dump(self, service: TaxomeshService) -> None:
        """Each dict matches Category.model_dump(mode='json')."""
        cat = service.categories.create(name="Jazz")
        result = categories_to_list([cat])
        assert result[0] == cat.model_dump(mode="json")

    def test_json_serializable(self, service: TaxomeshService) -> None:
        """Output passes json.dumps without raising."""
        cat = service.categories.create(name="Folk")
        json.dumps(categories_to_list([cat]))  # must not raise
