"""Admin registration smoke tests for taxomesh Django models."""

import json
import re
from pathlib import Path
from typing import TYPE_CHECKING
from unittest.mock import MagicMock
from uuid import uuid4

import pytest

django = pytest.importorskip("django", reason="Django is not installed")

from django.contrib import admin  # noqa: E402
from django.contrib.auth.models import User  # noqa: E402
from django.forms import ModelForm  # noqa: E402
from django.test import Client, RequestFactory  # noqa: E402
from django.utils.datastructures import MultiValueDict  # noqa: E402
from pytest_django.fixtures import SettingsWrapper  # noqa: E402

from taxomesh import TaxomeshService  # noqa: E402
from taxomesh.adapters.repositories.django_repository import DjangoRepository  # noqa: E402
from taxomesh.contrib.django.admin import CategoryAdmin, ItemAdmin  # noqa: E402
from taxomesh.contrib.django.models import (  # noqa: E402
    CategoryModel,
    CategoryParentLinkModel,
    ItemCategoryLinkModel,
    ItemModel,
    ItemRelationLinkModel,
    ItemTagLinkModel,
    TagModel,
)

pytestmark = pytest.mark.django_db

# Django cannot subscript ``ModelForm`` at run time; the type checker reads it with its model.
if TYPE_CHECKING:
    _ItemFormBase = ModelForm[ItemModel]
else:
    _ItemFormBase = ModelForm


def test_core_models_registered_in_admin() -> None:
    registered = set(admin.site._registry.keys())
    expected = {CategoryModel, ItemModel, TagModel}
    missing = expected - registered
    assert not missing, f"Models not registered in admin: {missing}"


def test_core_models_admin_plural_labels() -> None:
    assert CategoryModel._meta.verbose_name_plural == "Categories"
    assert ItemModel._meta.verbose_name_plural == "Items"
    assert TagModel._meta.verbose_name_plural == "Tags"


def test_category_model_str_shows_name_and_uuid() -> None:
    """CategoryModel.__str__ without slug returns '📂 Name (id: <category_id>)'."""
    cat = CategoryModel(name="Electronics")
    assert str(cat) == f"📂 Electronics (id: {cat.category_id})"


def test_category_model_str_with_slug_shows_name_slug_and_uuid() -> None:
    """CategoryModel.__str__ with slug returns '📂 Name (s: <slug> - id: <category_id>)'."""
    cat = CategoryModel(name="Electronics", slug="electronics")
    assert str(cat) == f"📂 Electronics (s: electronics - id: {cat.category_id})"


def test_item_model_str_shows_icon_name_and_uuid() -> None:
    """ItemModel.__str__ without slug returns '🏷️ Name (id: <item_id>)'."""
    item = ItemModel(name="My Item", external_id="some-ext")
    s = str(item)
    assert s.startswith("🏷️")
    assert "My Item" in s
    assert str(item.item_id) in s


def test_item_model_str_with_slug_shows_icon_name_slug_and_uuid() -> None:
    """ItemModel.__str__ with slug returns '🏷️ Name (s: <slug> - id: <item_id>)'."""
    item = ItemModel(name="My Track", external_id="track-1", slug="my-track")
    s = str(item)
    assert s.startswith("🏷️")
    assert "My Track" in s
    assert "s: my-track" in s
    assert str(item.item_id) in s


@pytest.mark.django_db
def test_item_category_link_model_str_shows_item_and_category() -> None:
    """ItemCategoryLinkModel.__str__ delegates to Item.__str__ and appends category name."""
    cat = CategoryModel.objects.create(name="Music")
    item = ItemModel.objects.create(name="track-1", external_id="track-1")
    link = ItemCategoryLinkModel.objects.create(item=item, category=cat)
    s = str(link)
    assert str(item.item_id) in s
    assert "track-1" in s
    assert "Music" in s


def test_tag_model_str_shows_name_and_uuid() -> None:
    """TagModel.__str__ returns 'Name (id: <tag_id>)', as the domain's Tag does."""
    tag = TagModel.objects.create(tag_id=uuid4(), name="featured")
    assert str(tag) == f"featured (id: {tag.tag_id})"


def test_category_parent_link_model_str_shows_the_category_under_its_parent_and_its_sort_index() -> None:
    music = CategoryModel.objects.create(name="Music")
    jazz = CategoryModel.objects.create(name="Jazz")
    link = CategoryParentLinkModel.objects.create(category=jazz, parent_category=music, sort_index=2)
    assert str(link) == f"{jazz} under {music} (sort_index: 2)"


def test_item_category_link_model_str_shows_the_item_in_its_category_and_its_sort_index() -> None:
    music = CategoryModel.objects.create(name="Music")
    track = ItemModel.objects.create(name="Track")
    link = ItemCategoryLinkModel.objects.create(item=track, category=music, sort_index=3)
    assert str(link) == f"{track} in {music} (sort_index: 3)"


def test_item_tag_link_model_str_shows_the_tag_on_its_item() -> None:
    track = ItemModel.objects.create(name="Track")
    tag = TagModel.objects.create(tag_id=uuid4(), name="featured")
    link = ItemTagLinkModel.objects.create(tag=tag, item=track)
    assert str(link) == f"{tag} on {track}"


def test_item_relation_link_model_str_shows_the_source_its_type_the_target_and_its_sort_index() -> None:
    cover = ItemModel.objects.create(name="Cover")
    original = ItemModel.objects.create(name="Original")
    link = ItemRelationLinkModel.objects.create(
        source_item=cover, target_item=original, relation_type="covers", sort_index=1
    )
    assert str(link) == f"{cover} --[covers]--> {original} (sort_index: 1)"


def _inline_headings(page: str) -> list[str]:
    """The headings of the inlines of an admin page."""
    return re.findall(r'class="inline-heading">\s*(.*?)\s*</h2>', page, re.S)


class TestTheEditorReadsNoModelClassName:
    """The tag select and the inline headings and rows read as text, not as Django's default for a model."""

    def test_the_tag_autocomplete_shows_the_tag(self, admin_client: Client) -> None:
        tag = TaxomeshService(DjangoRepository()).tags.create("featured")
        query = {"app_label": "taxomesh_contrib_django", "model_name": "itemtaglinkmodel", "field_name": "tag"}

        response = admin_client.get("/admin/autocomplete/", {**query, "term": "feat"})

        assert [result["text"] for result in json.loads(response.content)["results"]] == [str(tag)]

    def test_the_category_page_names_its_parent_links(self, admin_client: Client) -> None:
        svc = TaxomeshService(DjangoRepository())
        music = svc.categories.create("Music")
        jazz = svc.categories.create("Jazz")
        svc.categories.add_parent(jazz, music)

        page = admin_client.get(f"/admin/taxomesh_contrib_django/categorymodel/{jazz.category_id}/change/")

        text = page.content.decode()
        assert _inline_headings(text) == ["Parent categories", "Child categories", "Items"]
        assert "Model object" not in text

    def test_each_inline_reads_the_two_ends_of_its_links_with_them(self, admin_user: User) -> None:
        """A row's label names both ends of its link: the inline reads them in the query of its links."""
        request = RequestFactory().get("/")
        request.user = admin_user
        category_admin = CategoryAdmin(CategoryModel, admin.site)
        item_admin = ItemAdmin(ItemModel, admin.site)
        inlines = [*category_admin.get_inline_instances(request), *item_admin.get_inline_instances(request)]

        for inline in inlines:
            assert inline.get_queryset(request).query.select_related is True, type(inline).__name__

    def test_the_item_page_names_its_tag_links(self, admin_client: Client) -> None:
        svc = TaxomeshService(DjangoRepository())
        track = svc.items.create("Track")
        svc.items.add_tag(track, svc.tags.create("featured"))

        page = admin_client.get(f"/admin/taxomesh_contrib_django/itemmodel/{track.item_id}/change/")

        text = page.content.decode()
        headings = _inline_headings(text)
        assert headings[0] == "Categories"
        assert headings[-1] == "Tags"
        assert "Model object" not in text


# ---------------------------------------------------------------------------
# TestGraphAdminView
# ---------------------------------------------------------------------------


class TestGraphAdminView:
    """Tests for the taxonomy graph admin view."""

    def test_graph_url_is_registered(self) -> None:
        """reverse('admin:taxomesh_contrib_django_graph') must not raise NoReverseMatch."""
        from django.urls import reverse  # noqa: PLC0415

        url = reverse("admin:taxomesh_contrib_django_graph")
        assert url  # Does not raise NoReverseMatch

    def test_graph_view_returns_200_for_staff_user(self, admin_client: Client) -> None:
        """GET the graph URL as a staff user must return HTTP 200."""
        from django.urls import reverse  # noqa: PLC0415

        url = reverse("admin:taxomesh_contrib_django_graph")
        response = admin_client.get(url)
        assert response.status_code == 200

    def test_graph_view_shows_category_name(self, admin_client: Client) -> None:
        """GET the graph URL shows category names from the database."""
        from django.urls import reverse  # noqa: PLC0415

        from taxomesh import TaxomeshService  # noqa: PLC0415
        from taxomesh.adapters.repositories.django_repository import DjangoRepository  # noqa: PLC0415

        repo = DjangoRepository()
        svc = TaxomeshService(repository=repo)
        svc.categories.create(name="TestCategory")
        url = reverse("admin:taxomesh_contrib_django_graph")
        response = admin_client.get(url)
        assert b"TestCategory" in response.content

    def test_graph_view_empty_state_message(self, admin_client: Client) -> None:
        """GET the graph URL with no categories shows the empty-state message."""
        from django.urls import reverse  # noqa: PLC0415

        url = reverse("admin:taxomesh_contrib_django_graph")
        response = admin_client.get(url)
        assert response.status_code == 200
        assert b"No categories found. Add one on the Categories page." in response.content

    def test_graph_view_shows_error_on_db_failure(self, admin_client: Client) -> None:
        """GET the graph URL with a mocked DB failure shows error in content, status 200."""
        from unittest.mock import patch  # noqa: PLC0415

        from django.urls import reverse  # noqa: PLC0415

        from taxomesh.exceptions import TaxomeshError  # noqa: PLC0415

        url = reverse("admin:taxomesh_contrib_django_graph")
        with patch(
            "taxomesh.adapters.repositories.django_repository.DjangoRepository.list_category_parent_links",
            side_effect=TaxomeshError("db error"),
        ):
            response = admin_client.get(url)
        assert response.status_code == 200
        assert b"db error" in response.content

    def test_graph_view_renders_anchor_links(self, admin_client: Client) -> None:
        """Each entry label in the graph view must be wrapped in an <a> tag."""
        from django.urls import reverse  # noqa: PLC0415

        from taxomesh import TaxomeshService  # noqa: PLC0415
        from taxomesh.adapters.repositories.django_repository import DjangoRepository  # noqa: PLC0415

        repo = DjangoRepository()
        svc = TaxomeshService(repository=repo)
        cat = svc.categories.create(name="LinkTestCat")
        item = svc.items.create(name="LinkTestItem")
        svc.items.add_to_category(item.item_id, cat.category_id)
        url = reverse("admin:taxomesh_contrib_django_graph")
        response = admin_client.get(url)
        assert b"<a href=" in response.content


class TestFlattenGraph:
    """Unit tests for the _item_entry and _category_entry builders of the graph entries."""

    def test_entry_schema_has_no_slug_or_indent_keys(self) -> None:
        """The entries carry no slug or indent_em key; external_id is a field."""
        from uuid import uuid4  # noqa: PLC0415

        from taxomesh.contrib.django.graph_views import _category_entry, _item_entry  # noqa: PLC0415
        from taxomesh.domain.models import Category, Item  # noqa: PLC0415

        parent_id = str(uuid4())
        cat = Category(name="TestCat", slug="test-cat", external_id="ext-1")
        item = Item(name="TestItem", slug="test-item", external_id="EXT-1")
        entries = [
            _item_entry(item, depth=1, parent_id=parent_id, sort_index=0),
            _category_entry(cat, depth=1, parent_id=parent_id, has_children=False, parent_count=1, sort_index=0),
        ]
        forbidden_keys = {"slug", "indent_em", "depth_limited", "initially_collapsed"}
        for entry in entries:
            assert not forbidden_keys & entry.keys(), f"Unexpected keys in entry: {entry.keys()}"

    def test_entry_name_is_the_name_alone(self) -> None:
        """The entry 'name' is the name of the category or the item, with no identifier."""
        from uuid import uuid4  # noqa: PLC0415

        from taxomesh.contrib.django.graph_views import _category_entry, _item_entry  # noqa: PLC0415
        from taxomesh.domain.models import Category, Item  # noqa: PLC0415

        parent_id = str(uuid4())
        cat = Category(name="Rock", slug="rock", external_id="genre-rock")
        item = Item(name="Song", external_id="EXT-2")
        cat_entry = _category_entry(
            cat, depth=1, parent_id=parent_id, has_children=False, parent_count=1, sort_index=0
        )
        item_entry = _item_entry(item, depth=1, parent_id=parent_id, sort_index=0)
        assert cat_entry["kind"] == "category"
        assert item_entry["kind"] == "item"
        assert cat_entry["name"] == "Rock"
        assert item_entry["name"] == "Song"
        assert (cat_entry["parent_count"], item_entry["parent_count"]) == (1, 0)


# ---------------------------------------------------------------------------
# Proxy model: Graph link on main admin index
# ---------------------------------------------------------------------------


class TestGraphProxyAdminIndex:
    """Tests for CategoryGraphProxy surfacing the Graph link on the main admin index."""

    def test_graph_proxy_model_appears_in_admin_app_list(self, admin_client: Client) -> None:
        """GET /admin/ must contain 'Graph' — the proxy model row in the Taxomesh section."""
        from django.urls import reverse  # noqa: PLC0415

        url = reverse("admin:index")
        response = admin_client.get(url)
        assert response.status_code == 200
        assert b"Graph" in response.content

    def test_graph_proxy_changelist_redirects(self, admin_client: Client) -> None:
        """GET /admin/taxomesh_contrib_django/categorygraphproxy/ must 302 to the graph view URL."""
        from django.urls import reverse  # noqa: PLC0415

        changelist_url = reverse("admin:taxomesh_contrib_django_categorygraphproxy_changelist")
        graph_url = reverse("admin:taxomesh_contrib_django_graph")
        response = admin_client.get(changelist_url)
        assert response.status_code == 302
        assert response["Location"] == graph_url


# ---------------------------------------------------------------------------
# Root category hidden from list view and dropdowns
# ---------------------------------------------------------------------------


class TestRootCategoryHidden:
    """Root category must not appear in CategoryAdmin list view or FK dropdowns."""

    def test_get_queryset_excludes_root(self) -> None:
        """CategoryAdmin.get_queryset() must not return the root category."""
        from django.contrib.admin.sites import AdminSite  # noqa: PLC0415
        from django.http import HttpRequest  # noqa: PLC0415

        from taxomesh.contrib.django.admin import CategoryAdmin  # noqa: PLC0415
        from taxomesh.contrib.django.models import CategoryModel  # noqa: PLC0415
        from taxomesh.domain.constants import ROOT_CATEGORY_NAME  # noqa: PLC0415

        CategoryModel.objects.create(name=ROOT_CATEGORY_NAME)
        CategoryModel.objects.create(name="Electronics")

        site = AdminSite()
        admin_obj = CategoryAdmin(CategoryModel, site)
        request = MagicMock(spec=HttpRequest)
        qs = admin_obj.get_queryset(request)

        names = list(qs.values_list("name", flat=True))
        assert ROOT_CATEGORY_NAME not in names
        assert "Electronics" in names

    def test_parent_category_dropdown_excludes_root(self) -> None:
        """CategoryParentsInline FK dropdown for parent_category must exclude root."""
        from django.contrib.admin.sites import AdminSite  # noqa: PLC0415
        from django.http import HttpRequest  # noqa: PLC0415

        from taxomesh.contrib.django.admin import CategoryParentsInline  # noqa: PLC0415
        from taxomesh.contrib.django.models import CategoryModel, CategoryParentLinkModel  # noqa: PLC0415
        from taxomesh.domain.constants import ROOT_CATEGORY_NAME  # noqa: PLC0415

        CategoryModel.objects.create(name=ROOT_CATEGORY_NAME)
        CategoryModel.objects.create(name="Electronics")

        site = AdminSite()
        inline = CategoryParentsInline(CategoryModel, site)
        request = MagicMock(spec=HttpRequest)

        db_field = CategoryParentLinkModel._meta.get_field("parent_category")
        form_field = inline.formfield_for_foreignkey(db_field, request)
        assert form_field is not None
        assert form_field.queryset is not None

        names = list(form_field.queryset.values_list("name", flat=True))
        assert ROOT_CATEGORY_NAME not in names
        assert "Electronics" in names


# ---------------------------------------------------------------------------
# Slug field visibility and filter
# ---------------------------------------------------------------------------


class TestSlugAdminConfig:
    """Verify slug is exposed in admin fields, search_fields, and list_filter."""

    def test_category_admin_fields_includes_slug(self) -> None:
        from django.contrib.admin.sites import AdminSite  # noqa: PLC0415

        from taxomesh.contrib.django.admin import CategoryAdmin  # noqa: PLC0415

        admin_obj = CategoryAdmin(CategoryModel, AdminSite())
        assert "slug" in admin_obj.fields

    def test_category_admin_search_fields_includes_slug(self) -> None:
        from django.contrib.admin.sites import AdminSite  # noqa: PLC0415

        from taxomesh.contrib.django.admin import CategoryAdmin  # noqa: PLC0415

        admin_obj = CategoryAdmin(CategoryModel, AdminSite())
        assert "slug" in admin_obj.search_fields

    def test_the_record_that_a_row_links_to_is_a_linked_record(self) -> None:
        """The glossary says "record" for a row of the application, and the two admin names follow it."""
        from taxomesh.contrib.django import admin as taxomesh_admin  # noqa: PLC0415

        assert hasattr(taxomesh_admin.TaxomeshLinkedRecordMixin, "linked_record_url")
        assert not hasattr(taxomesh_admin.TaxomeshLinkedRecordMixin, "linked_object_url")
        assert hasattr(taxomesh_admin, "HasLinkedRecordListFilter")
        assert not hasattr(taxomesh_admin, "HasLinkedObjectListFilter")
        assert taxomesh_admin.HasLinkedRecordListFilter.parameter_name == "has_linked_record"

    def test_category_admin_list_filter_includes_has_slug_filter(self) -> None:
        from django.contrib.admin.sites import AdminSite  # noqa: PLC0415

        from taxomesh.contrib.django.admin import CategoryAdmin, HasSlugListFilter  # noqa: PLC0415

        admin_obj = CategoryAdmin(CategoryModel, AdminSite())
        assert HasSlugListFilter in admin_obj.list_filter

    def test_item_admin_fields_includes_slug(self) -> None:
        from django.contrib.admin.sites import AdminSite  # noqa: PLC0415

        from taxomesh.contrib.django.admin import ItemAdmin  # noqa: PLC0415

        admin_obj = ItemAdmin(ItemModel, AdminSite())
        assert "slug" in admin_obj.fields

    def test_item_admin_search_fields_includes_slug(self) -> None:
        from django.contrib.admin.sites import AdminSite  # noqa: PLC0415

        from taxomesh.contrib.django.admin import ItemAdmin  # noqa: PLC0415

        admin_obj = ItemAdmin(ItemModel, AdminSite())
        assert "slug" in admin_obj.search_fields

    def test_item_admin_list_filter_includes_has_slug_filter(self) -> None:
        from django.contrib.admin.sites import AdminSite  # noqa: PLC0415

        from taxomesh.contrib.django.admin import HasSlugListFilter, ItemAdmin  # noqa: PLC0415

        admin_obj = ItemAdmin(ItemModel, AdminSite())
        assert HasSlugListFilter in admin_obj.list_filter

    @pytest.mark.django_db
    def test_has_slug_filter_yes_returns_only_slugged(self) -> None:
        from unittest.mock import MagicMock  # noqa: PLC0415

        from django.http import HttpRequest  # noqa: PLC0415

        from taxomesh.contrib.django.admin import CategoryAdmin, HasSlugListFilter  # noqa: PLC0415

        CategoryModel.objects.create(name="With Slug", slug="w")
        CategoryModel.objects.create(name="No Slug", slug="")

        f = HasSlugListFilter(
            MagicMock(spec=HttpRequest),
            {"has_slug": ["yes"]},
            CategoryModel,
            CategoryAdmin(CategoryModel, admin.site),
        )
        qs = f.queryset(MagicMock(spec=HttpRequest), CategoryModel.objects.all())
        names = list(qs.values_list("name", flat=True))
        assert "With Slug" in names
        assert "No Slug" not in names

    @pytest.mark.django_db
    def test_has_slug_filter_no_returns_only_unslugged(self) -> None:
        from unittest.mock import MagicMock  # noqa: PLC0415

        from django.http import HttpRequest  # noqa: PLC0415

        from taxomesh.contrib.django.admin import CategoryAdmin, HasSlugListFilter  # noqa: PLC0415

        CategoryModel.objects.create(name="With Slug", slug="w")
        CategoryModel.objects.create(name="No Slug", slug="")

        f = HasSlugListFilter(
            MagicMock(spec=HttpRequest),
            {"has_slug": ["no"]},
            CategoryModel,
            CategoryAdmin(CategoryModel, admin.site),
        )
        qs = f.queryset(MagicMock(spec=HttpRequest), CategoryModel.objects.all())
        names = list(qs.values_list("name", flat=True))
        assert "No Slug" in names
        assert "With Slug" not in names


# ---------------------------------------------------------------------------
# Metadata field visibility and save routing — Category
# ---------------------------------------------------------------------------


class TestCategoryMetadataAdminConfig:
    """Verify metadata is exposed in admin fields and routed through save_model."""

    def test_category_admin_fields_includes_metadata(self) -> None:
        from django.contrib.admin.sites import AdminSite  # noqa: PLC0415

        from taxomesh.contrib.django.admin import CategoryAdmin  # noqa: PLC0415

        admin_obj = CategoryAdmin(CategoryModel, AdminSite())
        assert "metadata" in admin_obj.fields

    def test_category_admin_save_model_passes_metadata_on_update(self) -> None:
        from unittest.mock import patch  # noqa: PLC0415

        from django.contrib.admin.sites import AdminSite  # noqa: PLC0415
        from django.http import HttpRequest  # noqa: PLC0415

        from taxomesh.contrib.django.admin import CategoryAdmin  # noqa: PLC0415

        site = AdminSite()
        admin_obj = CategoryAdmin(CategoryModel, site)
        request = MagicMock(spec=HttpRequest)

        mock_obj = MagicMock(spec=CategoryModel)
        mock_obj.category_id = __import__("uuid").uuid4()
        mock_obj.name = "Updated"
        mock_obj.description = "desc"
        mock_obj.slug = ""
        mock_obj.metadata = {"x": 1}

        with patch("taxomesh.contrib.django.admin.TaxomeshService") as MockSvc:
            mock_svc = MagicMock()
            MockSvc.return_value = mock_svc
            admin_obj.save_model(request, mock_obj, MagicMock(), True)
            call_kwargs = mock_svc.categories.update.call_args.kwargs
            assert call_kwargs.get("metadata") == {"x": 1}

    def test_category_admin_save_model_passes_metadata_on_create(self) -> None:
        from unittest.mock import patch  # noqa: PLC0415

        from django.contrib.admin.sites import AdminSite  # noqa: PLC0415
        from django.http import HttpRequest  # noqa: PLC0415

        from taxomesh.contrib.django.admin import CategoryAdmin  # noqa: PLC0415

        site = AdminSite()
        admin_obj = CategoryAdmin(CategoryModel, site)
        request = MagicMock(spec=HttpRequest)

        mock_obj = MagicMock(spec=CategoryModel)
        mock_obj.name = "New"
        mock_obj.description = ""
        mock_obj.slug = ""
        mock_obj.metadata = {"new": True}
        mock_obj._state = MagicMock()

        with patch("taxomesh.contrib.django.admin.TaxomeshService") as MockSvc:
            mock_svc = MagicMock()
            MockSvc.return_value = mock_svc
            mock_svc.categories.create.return_value = MagicMock(category_id=__import__("uuid").uuid4())
            admin_obj.save_model(request, mock_obj, MagicMock(), False)
            call_kwargs = mock_svc.categories.create.call_args.kwargs
            assert call_kwargs.get("metadata") == {"new": True}


# ---------------------------------------------------------------------------
# Metadata field visibility and save routing — Item
# ---------------------------------------------------------------------------


class TestItemMetadataAdminConfig:
    """Verify metadata is exposed in admin fields and routed through save_model."""

    def test_item_admin_fields_includes_metadata(self) -> None:
        from django.contrib.admin.sites import AdminSite  # noqa: PLC0415

        from taxomesh.contrib.django.admin import ItemAdmin  # noqa: PLC0415

        admin_obj = ItemAdmin(ItemModel, AdminSite())
        assert "metadata" in admin_obj.fields

    def test_item_admin_save_model_passes_metadata_on_update(self) -> None:
        from unittest.mock import patch  # noqa: PLC0415

        from django.contrib.admin.sites import AdminSite  # noqa: PLC0415
        from django.http import HttpRequest  # noqa: PLC0415

        from taxomesh.contrib.django.admin import ItemAdmin  # noqa: PLC0415

        site = AdminSite()
        admin_obj = ItemAdmin(ItemModel, site)
        request = MagicMock(spec=HttpRequest)

        mock_obj = MagicMock(spec=ItemModel)
        mock_obj.item_id = __import__("uuid").uuid4()
        mock_obj.name = "Updated Item"
        mock_obj.external_id = "ext-1"
        mock_obj.enabled = True
        mock_obj.slug = ""
        mock_obj.metadata = {"x": 1}

        with patch("taxomesh.contrib.django.admin.TaxomeshService") as MockSvc:
            mock_svc = MagicMock()
            MockSvc.return_value = mock_svc
            admin_obj.save_model(request, mock_obj, MagicMock(), True)
            call_kwargs = mock_svc.items.update.call_args.kwargs
            assert call_kwargs.get("metadata") == {"x": 1}

    def test_item_admin_save_model_passes_metadata_on_create(self) -> None:
        from unittest.mock import patch  # noqa: PLC0415

        from django.contrib.admin.sites import AdminSite  # noqa: PLC0415
        from django.http import HttpRequest  # noqa: PLC0415

        from taxomesh.contrib.django.admin import ItemAdmin  # noqa: PLC0415

        site = AdminSite()
        admin_obj = ItemAdmin(ItemModel, site)
        request = MagicMock(spec=HttpRequest)

        mock_obj = MagicMock(spec=ItemModel)
        mock_obj.name = "New Item"
        mock_obj.external_id = "ext-new"
        mock_obj.slug = ""
        mock_obj.metadata = {"new": True}
        mock_obj._state = MagicMock()

        with patch("taxomesh.contrib.django.admin.TaxomeshService") as MockSvc:
            mock_svc = MagicMock()
            MockSvc.return_value = mock_svc
            mock_svc.items.create.return_value = MagicMock(item_id=__import__("uuid").uuid4())
            admin_obj.save_model(request, mock_obj, MagicMock(), False)
            call_kwargs = mock_svc.items.create.call_args.kwargs
            assert call_kwargs.get("metadata") == {"new": True}


class TestItemExternalIdOptional:
    """Tests that external_id is not required when creating an Item via the admin form."""

    def test_admin_create_item_blank_external_id(self) -> None:
        """ItemModel form must accept a blank external_id (the reported bug)."""

        class _ItemForm(_ItemFormBase):
            class Meta:
                model = ItemModel
                fields = ["name", "external_id", "slug", "enabled", "metadata"]

        form = _ItemForm(
            data={"name": "Item Without External ID", "external_id": "", "slug": "", "enabled": True, "metadata": "{}"}
        )
        assert form.is_valid(), f"Form should be valid with blank external_id but got errors: {form.errors}"


# ---------------------------------------------------------------------------
# Category linked_record_url using TAXOMESH_CATEGORY_LINKED_MODEL
# ---------------------------------------------------------------------------


class TestCategoryLinkedRecordUrl:
    """Tests for CategoryAdmin.linked_record_url using the category-specific setting."""

    def test_category_linked_record_url_empty_external_id(self) -> None:
        """With empty external_id, linked_record_url returns empty string regardless of settings."""
        from django.contrib import admin as dj_admin  # noqa: PLC0415

        from taxomesh.contrib.django.admin import CategoryAdmin  # noqa: PLC0415

        cat_admin = CategoryAdmin(CategoryModel, dj_admin.site)
        mock_obj = MagicMock()
        mock_obj.external_id = ""
        result = cat_admin.linked_record_url(mock_obj)
        assert result == ""

    def test_category_linked_record_url_no_setting(self, settings: SettingsWrapper) -> None:
        """Without TAXOMESH_CATEGORY_LINKED_MODEL, linked_record_url returns empty string."""
        import django.conf  # noqa: PLC0415

        if hasattr(django.conf.settings, "TAXOMESH_CATEGORY_LINKED_MODEL"):
            delattr(django.conf.settings, "TAXOMESH_CATEGORY_LINKED_MODEL")
        from django.contrib import admin as dj_admin  # noqa: PLC0415

        from taxomesh.contrib.django.admin import CategoryAdmin  # noqa: PLC0415

        cat_admin = CategoryAdmin(CategoryModel, dj_admin.site)
        mock_obj = MagicMock()
        mock_obj.external_id = "some-ext-id"
        result = cat_admin.linked_record_url(mock_obj)
        assert result == ""


# ---------------------------------------------------------------------------
# UUID search fields
# ---------------------------------------------------------------------------


class TestUUIDSearchFields:
    """Tests for UUID-based search in Category and Item admin."""

    def test_category_search_by_uuid_substring(self, admin_client: Client) -> None:
        """Category admin list search by partial UUID returns matching category."""
        from django.urls import reverse  # noqa: PLC0415

        cat = CategoryModel.objects.create(name="SearchCat")
        uuid_str = str(cat.category_id)
        partial = uuid_str[:8]
        url = reverse("admin:taxomesh_contrib_django_categorymodel_changelist") + f"?q={partial}"
        response = admin_client.get(url)
        assert response.status_code == 200
        assert "SearchCat" in response.content.decode()

    def test_item_search_by_uuid_substring(self, admin_client: Client) -> None:
        """Item admin list search by partial UUID returns matching item."""
        from django.urls import reverse  # noqa: PLC0415

        item = ItemModel.objects.create(name="SearchItem")
        uuid_str = str(item.item_id)
        partial = uuid_str[:8]
        url = reverse("admin:taxomesh_contrib_django_itemmodel_changelist") + f"?q={partial}"
        response = admin_client.get(url)
        assert response.status_code == 200
        assert "SearchItem" in response.content.decode()


# ---------------------------------------------------------------------------
# Admin filters
# ---------------------------------------------------------------------------


class TestAdminFilters:
    """Tests for HasLinkedRecordListFilter and TaxomeshCategoryListFilter."""

    def test_has_linked_record_filter_yes(self, admin_client: Client) -> None:
        """Filter 'yes' returns only categories with non-empty external_id."""
        from django.urls import reverse  # noqa: PLC0415

        CategoryModel.objects.create(name="WithExt", external_id="ext-123")
        CategoryModel.objects.create(name="WithoutExt", external_id="")
        url = reverse("admin:taxomesh_contrib_django_categorymodel_changelist") + "?has_linked_record=yes"
        response = admin_client.get(url)
        content = response.content.decode()
        assert response.status_code == 200
        assert "WithExt" in content
        assert "WithoutExt" not in content

    def test_has_linked_record_filter_no(self, admin_client: Client) -> None:
        """Filter 'no' returns only categories with empty external_id."""
        from django.urls import reverse  # noqa: PLC0415

        CategoryModel.objects.create(name="WithExt2", external_id="ext-456")
        CategoryModel.objects.create(name="WithoutExt2", external_id="")
        url = reverse("admin:taxomesh_contrib_django_categorymodel_changelist") + "?has_linked_record=no"
        response = admin_client.get(url)
        content = response.content.decode()
        assert response.status_code == 200
        assert "WithoutExt2" in content
        assert "WithExt2" not in content

    def test_the_filter_reads_a_category_the_service_made_without_an_external_id(self, admin_client: Client) -> None:
        """The service stores "no external id" as ``NULL``, and the filter files it under "no"."""
        from django.urls import reverse  # noqa: PLC0415

        from taxomesh import TaxomeshService  # noqa: PLC0415
        from taxomesh.repositories import DjangoRepository  # noqa: PLC0415

        service = TaxomeshService(repository=DjangoRepository())
        service.categories.create("Vinyl Alpha")
        service.categories.create("Vinyl Beta", external_id="ext-beta")
        changelist = reverse("admin:taxomesh_contrib_django_categorymodel_changelist")

        yes = admin_client.get(changelist + "?has_linked_record=yes").content.decode()
        no = admin_client.get(changelist + "?has_linked_record=no").content.decode()

        assert "Vinyl Beta" in yes
        assert "Vinyl Alpha" not in yes
        assert "Vinyl Alpha" in no
        assert "Vinyl Beta" not in no

    def test_taxomesh_category_list_filter_in_mixin(self) -> None:
        """TaxomeshItemCategoriesMixin includes TaxomeshCategoryListFilter in list_filter."""
        from taxomesh.contrib.django.admin import (  # noqa: PLC0415
            TaxomeshCategoryListFilter,
            TaxomeshItemCategoriesMixin,
        )

        assert TaxomeshCategoryListFilter in TaxomeshItemCategoriesMixin.list_filter


# ---------------------------------------------------------------------------
# TestAutocompleteInlines — FK inlines use autocomplete_fields
# ---------------------------------------------------------------------------


class TestAutocompleteInlines:
    """Inline FK fields must use autocomplete_fields for scalability."""

    def test_category_parents_inline_uses_autocomplete(self) -> None:
        from taxomesh.contrib.django.admin import CategoryParentsInline  # noqa: PLC0415

        assert CategoryParentsInline.autocomplete_fields == ["parent_category"]

    def test_item_category_link_inline_uses_autocomplete(self) -> None:
        from taxomesh.contrib.django.admin import ItemCategoriesInline  # noqa: PLC0415

        assert ItemCategoriesInline.autocomplete_fields == ["category"]

    def test_item_tag_link_inline_uses_autocomplete(self) -> None:
        from taxomesh.contrib.django.admin import ItemTagsInline  # noqa: PLC0415

        assert ItemTagsInline.autocomplete_fields == ["tag"]

    def test_outgoing_relation_inline_uses_autocomplete(self) -> None:
        from taxomesh.contrib.django.admin import ItemOutgoingRelationsInline  # noqa: PLC0415

        assert ItemOutgoingRelationsInline.autocomplete_fields == ["target_item"]

    @pytest.mark.django_db
    def test_root_exclusion_still_applied(self) -> None:
        """formfield_for_foreignkey on CategoryParentsInline still excludes ROOT after autocomplete."""
        from django.contrib.admin.sites import AdminSite  # noqa: PLC0415
        from django.http import HttpRequest  # noqa: PLC0415

        from taxomesh.contrib.django.admin import CategoryParentsInline  # noqa: PLC0415
        from taxomesh.contrib.django.models import CategoryModel, CategoryParentLinkModel  # noqa: PLC0415
        from taxomesh.domain.constants import ROOT_CATEGORY_NAME  # noqa: PLC0415

        CategoryModel.objects.create(name=ROOT_CATEGORY_NAME)
        CategoryModel.objects.create(name="Visible")

        site = AdminSite()
        inline = CategoryParentsInline(CategoryModel, site)
        request = MagicMock(spec=HttpRequest)
        db_field = CategoryParentLinkModel._meta.get_field("parent_category")
        form_field = inline.formfield_for_foreignkey(db_field, request)
        assert form_field is not None
        assert form_field.queryset is not None

        names = list(form_field.queryset.values_list("name", flat=True))
        assert ROOT_CATEGORY_NAME not in names
        assert "Visible" in names


# ---------------------------------------------------------------------------
# TestJsonEditorWidget — unit tests for the JsonEditorWidget class
# ---------------------------------------------------------------------------


EDITOR_SCRIPT = (
    Path(__file__).parents[3]
    / "taxomesh"
    / "contrib"
    / "django"
    / "static"
    / "taxomesh_contrib_django"
    / "json_editor.js"
).read_text(encoding="utf-8")


class TestJsonEditorWidget:
    """Unit tests for JsonEditorWidget in taxomesh/contrib/django/widgets.py."""

    def test_render_is_one_visible_textarea(self) -> None:
        """The HTML is a text area that works with no script: nothing hides it, and nothing is inline."""
        from taxomesh.contrib.django.widgets import JsonEditorWidget  # noqa: PLC0415

        output = JsonEditorWidget().render("metadata", {"key": "val"}, {"id": "id_metadata"})
        assert output.strip().startswith("<textarea ")
        assert output.strip().endswith("</textarea>")
        assert 'name="metadata"' in output
        assert 'id="id_metadata"' in output
        for inline in ("hidden", "style=", "<script", "<div"):
            assert inline not in output

    def test_render_tells_the_script_where_ace_is_and_how_high_the_editor_is(self) -> None:
        from taxomesh.contrib.django.widgets import ACE_EDITOR_BASE_PATH, JsonEditorWidget  # noqa: PLC0415

        output = JsonEditorWidget(height="120px").render("metadata", {}, {"id": "id_metadata"})
        assert f'data-ace-base-path="{ACE_EDITOR_BASE_PATH}"' in output
        assert 'data-height="120px"' in output

    def test_render_none_value_defaults_to_empty_object(self) -> None:
        from taxomesh.contrib.django.widgets import JsonEditorWidget  # noqa: PLC0415

        widget = JsonEditorWidget()
        output = widget.render("metadata", None, {"id": "id_metadata"})
        assert "{}" in output

    def test_render_dict_value_is_json_serialised(self) -> None:
        import html  # noqa: PLC0415

        from taxomesh.contrib.django.widgets import JsonEditorWidget  # noqa: PLC0415

        widget = JsonEditorWidget()
        output = widget.render("metadata", {"a": 1}, {"id": "id_metadata"})
        # format_html HTML-escapes quotes; unescape to verify JSON serialisation
        assert '"a"' in html.unescape(output)

    def test_render_indents_the_compact_json_of_a_form_field(self) -> None:
        import html  # noqa: PLC0415

        from taxomesh.contrib.django.widgets import JsonEditorWidget  # noqa: PLC0415

        output = JsonEditorWidget().render("metadata", '{"a": {"b": 1}}', {"id": "id_metadata"})
        assert '{\n  "a": {\n    "b": 1\n  }\n}' in html.unescape(output)

    def test_render_shows_text_that_is_not_json_as_it_is(self) -> None:
        from taxomesh.contrib.django.widgets import JsonEditorWidget  # noqa: PLC0415

        assert "{oops" in JsonEditorWidget().render("metadata", "{oops", {"id": "id_metadata"})

    def test_media_loads_ace_and_then_the_script_of_the_widget(self) -> None:
        from taxomesh.contrib.django.widgets import ACE_EDITOR_CDN_URL, JsonEditorWidget  # noqa: PLC0415

        media = str(JsonEditorWidget().media)
        assert media.index(ACE_EDITOR_CDN_URL) < media.index("taxomesh_contrib_django/json_editor.js")
        assert "taxomesh_contrib_django/json_editor.css" in media

    def test_the_script_starts_no_editor_without_ace(self) -> None:
        """With the Ace library blocked, the script leaves the text area as the page shows it."""
        assert "if (!window.ace) return;" in EDITOR_SCRIPT
        assert EDITOR_SCRIPT.index("if (!window.ace) return;") < EDITOR_SCRIPT.index("textarea.hidden = true")

    def test_value_from_datadict_reads_textarea_name(self) -> None:
        from taxomesh.contrib.django.widgets import JsonEditorWidget  # noqa: PLC0415

        widget = JsonEditorWidget()
        result = widget.value_from_datadict({"metadata": '{"x":1}'}, MultiValueDict(), "metadata")
        assert result == '{"x":1}'


# ---------------------------------------------------------------------------
# TestJsonEditorAdminIntegration — admin change pages render Ace editor
# ---------------------------------------------------------------------------


@pytest.mark.django_db
class TestJsonEditorAdminIntegration:
    """Integration tests: the Category and Item change pages edit metadata in the JSON editor."""

    @pytest.mark.parametrize("model_name", ["categorymodel", "itemmodel"])
    def test_change_page_has_the_textarea_and_loads_the_editor(self, admin_client: Client, model_name: str) -> None:
        from django.apps import apps  # noqa: PLC0415
        from django.urls import reverse  # noqa: PLC0415

        row = apps.get_model("taxomesh_contrib_django", model_name).objects.create(name="Row", metadata={"k": "v"})
        url = reverse(f"admin:taxomesh_contrib_django_{model_name}_change", args=[row.pk])
        page = admin_client.get(url).content.decode()
        textarea = re.search(r'<textarea name="metadata"[^>]*>', page)
        assert textarea is not None
        assert "data-ace-base-path=" in textarea.group()
        assert "hidden" not in textarea.group()
        assert "style=" not in textarea.group()
        assert 'src="taxomesh_contrib_django/json_editor.js"' in page
        assert "ace.edit(" not in page, "the page holds no inline script of the editor"


# ---------------------------------------------------------------------------
# TestJsonEditorWidgetValidation — the editor's validation guards
# ---------------------------------------------------------------------------


class TestJsonEditorWidgetValidation:
    """Real-time validation worker, submit guard and blank guard."""

    def test_the_script_uses_the_worker(self) -> None:
        assert "useWorker: true" in EDITOR_SCRIPT

    def test_the_script_stops_a_submission_of_invalid_json(self) -> None:
        assert "getAnnotations" in EDITOR_SCRIPT
        assert "preventDefault" in EDITOR_SCRIPT
        assert "Metadata is not valid JSON. Correct it, then save." in EDITOR_SCRIPT

    def test_the_script_submits_an_empty_object_for_an_empty_editor(self) -> None:
        assert 'textarea.value = editor.getValue().trim() ? editor.getValue() : "{}";' in EDITOR_SCRIPT

    def test_clean_empty_string_returns_empty_dict(self) -> None:
        from taxomesh.contrib.django.widgets import JsonObjectFormField  # noqa: PLC0415

        # metadata is blank=True in the model, so required=False in the form
        field = JsonObjectFormField(required=False)
        result = field.clean("")
        assert result == {}

    @pytest.mark.parametrize("raw", ["null", "[1]", "5", '"x"'], ids=["null", "list", "number", "string"])
    def test_clean_refuses_anything_but_an_object(self, raw: str) -> None:
        """Metadata is a JSON object: anything else is a form error, before the service sees it."""
        from django.core.exceptions import ValidationError  # noqa: PLC0415

        from taxomesh.contrib.django.widgets import JsonObjectFormField  # noqa: PLC0415

        field = JsonObjectFormField(required=False)
        with pytest.raises(ValidationError, match="object"):
            field.clean(raw)

    @pytest.mark.parametrize(
        ("raw", "reason"),
        [
            ('{"a":' * 101 + "1" + "}" * 101, "metadata is nested deeper than 100 levels"),
            ('{"a": NaN}', r"metadata\['a'\] is nan, which JSON cannot hold"),
        ],
        ids=["too deep", "nan"],
    )
    def test_clean_refuses_what_the_service_refuses(self, raw: str, reason: str) -> None:
        """The error belongs to the field, so the form comes back with the text that the user typed."""
        from django.core.exceptions import ValidationError  # noqa: PLC0415

        from taxomesh.contrib.django.widgets import JsonObjectFormField  # noqa: PLC0415

        with pytest.raises(ValidationError, match=reason):
            JsonObjectFormField(required=False).clean(raw)


class TestCategoryChildrenInline:
    def test_category_children_inline_registered_on_category_admin(self) -> None:
        from django.contrib.admin.sites import AdminSite  # noqa: PLC0415

        from taxomesh.contrib.django.admin import CategoryAdmin, CategoryChildrenInline  # noqa: PLC0415

        site = AdminSite()
        admin_obj = CategoryAdmin(CategoryModel, site)
        inline_classes = [type(inline) for inline in admin_obj.get_inline_instances(MagicMock())]
        assert CategoryChildrenInline in inline_classes

    def test_category_children_inline_shows_category_field(self) -> None:
        from django.contrib.admin.sites import AdminSite  # noqa: PLC0415

        from taxomesh.contrib.django.admin import CategoryChildrenInline  # noqa: PLC0415

        site = AdminSite()
        inline = CategoryChildrenInline(CategoryModel, site)
        # No custom fields override — Django renders all fields including the
        # 'category' FK, which displays CategoryModel.__str__ (the child's name).
        assert not hasattr(inline, "fields") or inline.fields is None

    def test_category_children_inline_queryset_reflects_parent_links(self) -> None:
        from django.contrib.admin.sites import AdminSite  # noqa: PLC0415

        from taxomesh.contrib.django.admin import CategoryChildrenInline  # noqa: PLC0415
        from taxomesh.contrib.django.models import CategoryParentLinkModel  # noqa: PLC0415

        parent = CategoryModel.objects.create(name="Parent")
        child = CategoryModel.objects.create(name="Child")
        CategoryParentLinkModel.objects.create(category=child, parent_category=parent, sort_index=0)

        site = AdminSite()
        inline = CategoryChildrenInline(CategoryModel, site)
        request = MagicMock()
        qs = inline.get_queryset(request).filter(parent_category=parent)

        assert qs.count() == 1
        assert qs.get().category == child


# ---------------------------------------------------------------------------
# TestCategoryParentLinkForm — DAG integrity validation via clean()
# ---------------------------------------------------------------------------


class TestCategoryParentLinkForm:
    def test_valid_link_form_is_valid(self) -> None:
        from taxomesh.contrib.django.admin import CategoryParentLinkForm  # noqa: PLC0415

        cat_a = CategoryModel.objects.create(name="Cat A")
        cat_b = CategoryModel.objects.create(name="Cat B")
        form = CategoryParentLinkForm(
            data={"category": str(cat_b.pk), "parent_category": str(cat_a.pk), "sort_index": "0"}
        )
        assert form.is_valid()

    def test_self_link_raises_validation_error(self) -> None:
        from taxomesh.contrib.django.admin import CategoryParentLinkForm  # noqa: PLC0415

        cat_a = CategoryModel.objects.create(name="Cat A")
        form = CategoryParentLinkForm(
            data={"category": str(cat_a.pk), "parent_category": str(cat_a.pk), "sort_index": "0"}
        )
        assert not form.is_valid()

    def test_cycle_raises_validation_error(self) -> None:
        from taxomesh.contrib.django.admin import CategoryParentLinkForm  # noqa: PLC0415
        from taxomesh.contrib.django.models import CategoryParentLinkModel  # noqa: PLC0415

        cat_a = CategoryModel.objects.create(name="Cat A")
        cat_b = CategoryModel.objects.create(name="Cat B")
        CategoryParentLinkModel.objects.create(category=cat_b, parent_category=cat_a, sort_index=0)
        # Making A a child of B would create a cycle
        form = CategoryParentLinkForm(
            data={"category": str(cat_a.pk), "parent_category": str(cat_b.pk), "sort_index": "0"}
        )
        assert not form.is_valid()
        errors = str(form.errors)
        assert "cycle" in errors.lower() or "cyclic" in errors.lower()

    def test_duplicate_raises_validation_error(self) -> None:
        from taxomesh.contrib.django.admin import CategoryParentLinkForm  # noqa: PLC0415
        from taxomesh.contrib.django.models import CategoryParentLinkModel  # noqa: PLC0415

        cat_a = CategoryModel.objects.create(name="Cat A")
        cat_b = CategoryModel.objects.create(name="Cat B")
        CategoryParentLinkModel.objects.create(category=cat_b, parent_category=cat_a, sort_index=0)
        form = CategoryParentLinkForm(
            data={"category": str(cat_b.pk), "parent_category": str(cat_a.pk), "sort_index": "0"}
        )
        assert not form.is_valid()


# ---------------------------------------------------------------------------
# TestCategoryChildrenInlineEditable — permissions, autocomplete, service calls
# ---------------------------------------------------------------------------


class TestCategoryChildrenInlineEditable:
    def test_has_add_permission_returns_true(self) -> None:
        from django.contrib.admin.sites import AdminSite  # noqa: PLC0415

        from taxomesh.contrib.django.admin import CategoryChildrenInline  # noqa: PLC0415

        site = AdminSite()
        inline = CategoryChildrenInline(CategoryModel, site)
        request = MagicMock()
        request.user.has_perm.return_value = True
        assert inline.has_add_permission(request, obj=None)

    def test_has_change_permission_returns_true(self) -> None:
        from django.contrib.admin.sites import AdminSite  # noqa: PLC0415

        from taxomesh.contrib.django.admin import CategoryChildrenInline  # noqa: PLC0415

        site = AdminSite()
        inline = CategoryChildrenInline(CategoryModel, site)
        request = MagicMock()
        request.user.has_perm.return_value = True
        assert inline.has_change_permission(request, obj=None)

    def test_fk_name_is_parent_category(self) -> None:
        from taxomesh.contrib.django.admin import CategoryChildrenInline  # noqa: PLC0415

        assert CategoryChildrenInline.fk_name == "parent_category"

    def test_autocomplete_fields_includes_category(self) -> None:
        from taxomesh.contrib.django.admin import CategoryChildrenInline  # noqa: PLC0415

        assert "category" in CategoryChildrenInline.autocomplete_fields

    @pytest.mark.django_db
    def test_root_category_excluded_from_child_selector(self) -> None:
        from django.contrib.admin.sites import AdminSite  # noqa: PLC0415
        from django.http import HttpRequest  # noqa: PLC0415

        from taxomesh.contrib.django.admin import CategoryChildrenInline  # noqa: PLC0415
        from taxomesh.contrib.django.models import CategoryParentLinkModel  # noqa: PLC0415
        from taxomesh.domain.constants import ROOT_CATEGORY_NAME  # noqa: PLC0415

        CategoryModel.objects.create(name=ROOT_CATEGORY_NAME)
        CategoryModel.objects.create(name="Visible")

        site = AdminSite()
        inline = CategoryChildrenInline(CategoryModel, site)
        request = MagicMock(spec=HttpRequest)
        db_field = CategoryParentLinkModel._meta.get_field("category")
        form_field = inline.formfield_for_foreignkey(db_field, request)
        assert form_field is not None
        assert form_field.queryset is not None

        names = list(form_field.queryset.values_list("name", flat=True))
        assert ROOT_CATEGORY_NAME not in names
        assert "Visible" in names

    def test_sort_index_field_is_editable(self) -> None:
        from taxomesh.contrib.django.admin import CategoryChildrenInline  # noqa: PLC0415

        assert "sort_index" not in (getattr(CategoryChildrenInline, "readonly_fields", None) or [])

    def test_sort_index_field_accessible_in_form(self) -> None:
        from taxomesh.contrib.django.admin import CategoryParentLinkForm  # noqa: PLC0415

        cat_a = CategoryModel.objects.create(name="Cat A")
        cat_b = CategoryModel.objects.create(name="Cat B")
        form = CategoryParentLinkForm(
            data={"category": str(cat_b.pk), "parent_category": str(cat_a.pk), "sort_index": "0"}
        )
        assert form.is_valid()
        assert form.cleaned_data["sort_index"] == 0

    def test_has_delete_permission_returns_true(self) -> None:
        from django.contrib.admin.sites import AdminSite  # noqa: PLC0415

        from taxomesh.contrib.django.admin import CategoryChildrenInline  # noqa: PLC0415

        site = AdminSite()
        inline = CategoryChildrenInline(CategoryModel, site)
        request = MagicMock()
        request.user.has_perm.return_value = True
        assert inline.has_delete_permission(request, obj=None)


# ---------------------------------------------------------------------------
# TestCategoryItemsInline — items inline on the Category admin change page
# ---------------------------------------------------------------------------


@pytest.mark.django_db
class TestCategoryItemsInline:
    def test_inline_registered_on_category_admin(self) -> None:
        """CategoryItemsInline must appear in CategoryAdmin.inlines."""
        from django.contrib.admin.sites import AdminSite  # noqa: PLC0415

        from taxomesh.contrib.django.admin import CategoryAdmin, CategoryItemsInline  # noqa: PLC0415

        site = AdminSite()
        admin_obj = CategoryAdmin(CategoryModel, site)
        inline_classes = [type(inline) for inline in admin_obj.get_inline_instances(MagicMock())]
        assert CategoryItemsInline in inline_classes

    def test_queryset_returns_items_for_category(self) -> None:
        """get_queryset filtered by category returns only items linked to that category."""
        from django.contrib.admin.sites import AdminSite  # noqa: PLC0415

        from taxomesh.contrib.django.admin import CategoryItemsInline  # noqa: PLC0415

        cat_a = CategoryModel.objects.create(name="Cat A")
        cat_b = CategoryModel.objects.create(name="Cat B")
        item_a = ItemModel.objects.create(name="Item A")
        item_b = ItemModel.objects.create(name="Item B")
        ItemCategoryLinkModel.objects.create(item=item_a, category=cat_a)
        ItemCategoryLinkModel.objects.create(item=item_b, category=cat_b)

        site = AdminSite()
        inline = CategoryItemsInline(CategoryModel, site)
        qs = inline.get_queryset(MagicMock()).filter(category=cat_a)

        assert qs.count() == 1
        assert qs.get().item == item_a

    def test_autocomplete_fields_and_sort_index_not_excluded(self) -> None:
        """Inline uses autocomplete for item FK and does not hide sort_index."""
        from django.contrib.admin.sites import AdminSite  # noqa: PLC0415

        from taxomesh.contrib.django.admin import CategoryItemsInline  # noqa: PLC0415

        site = AdminSite()
        inline = CategoryItemsInline(CategoryModel, site)
        assert "item" in inline.autocomplete_fields
        # sort_index must not be excluded — no fields/exclude override that hides it
        assert not hasattr(inline, "fields") or inline.fields is None
        assert not hasattr(inline, "exclude") or not inline.exclude or "sort_index" not in inline.exclude

    def test_duplicate_item_link_raises_integrity_error(self) -> None:
        """Adding the same item to the same category twice violates the unique constraint."""
        from django.db import IntegrityError  # noqa: PLC0415

        cat = CategoryModel.objects.create(name="Cat Dup")
        item = ItemModel.objects.create(name="Item Dup")
        ItemCategoryLinkModel.objects.create(item=item, category=cat)

        with pytest.raises(IntegrityError):
            ItemCategoryLinkModel.objects.create(item=item, category=cat)

    def test_delete_model_preserves_item_record(self) -> None:
        """Removing a link deletes only the link; the ItemModel row must stay."""
        cat = CategoryModel.objects.create(name="Cat Del")
        item = ItemModel.objects.create(name="Item Del")
        link = ItemCategoryLinkModel.objects.create(item=item, category=cat)

        # Call delete_model directly via the ORM path (bypassing service mock)
        # to confirm that the item row stays after the link is removed.
        link.delete()

        assert ItemModel.objects.filter(pk=item.pk).exists()
        assert not ItemCategoryLinkModel.objects.filter(pk=link.pk).exists()
