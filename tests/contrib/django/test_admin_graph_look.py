"""What the graph page of the admin shows: its rows, its marks, and that nothing in it is inline."""

import re
from dataclasses import dataclass
from pathlib import Path
from typing import get_type_hints

import pytest

django = pytest.importorskip("django", reason="Django is not installed")

from django.test import Client  # noqa: E402
from django.urls import reverse  # noqa: E402

from taxomesh import TaxomeshService  # noqa: E402
from taxomesh.adapters.repositories.django_repository import DjangoRepository  # noqa: E402
from taxomesh.contrib.django.graph_types import GraphEntry  # noqa: E402
from taxomesh.domain.models import Category, Item  # noqa: E402

pytestmark = pytest.mark.django_db

PACKAGE = Path(__file__).parents[3] / "taxomesh" / "contrib" / "django"
TEMPLATES = PACKAGE / "templates" / "admin" / "taxomesh_contrib_django"
STATIC = PACKAGE / "static" / "taxomesh_contrib_django"
INLINE = re.compile(r"<style|<script(?![^>]*\bsrc=)|\sstyle=|\son[a-z]+=")


@dataclass(frozen=True)
class Store:
    """Game consoles under two parents, at other positions, with one item. TVs under one parent."""

    video_games: Category
    electronics: Category
    consoles: Category
    tvs: Category
    handheld: Item


@pytest.fixture
def store() -> Store:
    svc = TaxomeshService(repository=DjangoRepository())
    video_games = svc.categories.create(name="Video games")
    electronics = svc.categories.create(name="Electronics")
    consoles = svc.categories.create(name="Game consoles")
    tvs = svc.categories.create(name="TVs")
    svc.categories.add_parent(consoles, video_games, sort_index=0)
    svc.categories.add_parent(tvs, electronics, sort_index=0)
    svc.categories.add_parent(consoles, electronics, sort_index=10)
    handheld = svc.items.create(name="Handheld")
    svc.items.add_to_category(handheld, consoles, sort_index=20)
    return Store(video_games, electronics, consoles, tvs, handheld)


def graph_page(client: Client, **query: str) -> str:
    return client.get(reverse("admin:taxomesh_contrib_django_graph"), query).content.decode()


def children(client: Client, parent: Category, **query: str) -> str:
    url = reverse("admin:taxomesh_contrib_django_graph_children")
    return client.get(url, {"parent_id": str(parent.category_id), "depth": "1", **query}).content.decode()


def row(fragment: str, name: str) -> str:
    """Return the HTML of the entry whose link shows ``name``."""
    rows = [part for part in fragment.split('class="taxomesh-entry"')[1:] if f">{name}</a>" in part]
    assert len(rows) == 1, f"{len(rows)} rows show {name}"
    return rows[0].split('class="taxomesh-children"')[0]


class TestEntryKeys:
    def test_an_entry_has_the_number_of_parents_and_no_key_that_nothing_reads(self) -> None:
        keys = set(get_type_hints(GraphEntry))
        assert "parent_count" in keys
        assert not keys & {"depth_limited", "initially_collapsed"}


class TestRows:
    def test_the_page_has_one_title(self, admin_client: Client, store: Store) -> None:
        assert graph_page(admin_client).count("<h1>") == 1

    def test_the_head_names_the_three_columns(self, admin_client: Client, store: Store) -> None:
        head = graph_page(admin_client).split('class="taxomesh-head"')[1].split("</div>")[0]
        assert re.findall(r">(\w+)</span>", head) == ["Name", "Position", "Id"]

    def test_a_row_shows_the_name_the_position_and_the_start_of_the_identifier(
        self, admin_client: Client, store: Store
    ) -> None:
        consoles = row(children(admin_client, store.electronics), "Game consoles")
        identifier = str(store.consoles.category_id)
        assert '<span class="taxomesh-position">10</span>' in consoles
        assert f'<span class="taxomesh-id" title="{identifier}">{identifier[:8]}</span>' in consoles
        assert f"{identifier}/change/" in consoles, "the link holds the whole identifier"
        assert "(id:" not in consoles

    def test_a_category_shows_its_own_position_under_each_parent(self, admin_client: Client, store: Store) -> None:
        under_video_games = row(children(admin_client, store.video_games), "Game consoles")
        assert '<span class="taxomesh-position">0</span>' in under_video_games

    def test_an_item_has_the_item_mark_and_a_category_has_none(self, admin_client: Client, store: Store) -> None:
        assert '<span class="taxomesh-kind">item</span>' in row(children(admin_client, store.consoles), "Handheld")
        assert "taxomesh-kind" not in row(children(admin_client, store.electronics), "TVs")

    def test_each_level_above_an_entry_draws_one_guide(self, admin_client: Client, store: Store) -> None:
        assert "taxomesh-guide" not in graph_page(admin_client)
        assert row(children(admin_client, store.electronics), "TVs").count("taxomesh-guide") == 1
        url = reverse("admin:taxomesh_contrib_django_graph_children")
        deep = admin_client.get(url, {"parent_id": str(store.consoles.category_id), "depth": "2"}).content.decode()
        assert row(deep, "Handheld").count("taxomesh-guide") == 2

    def test_a_request_for_an_absurd_depth_draws_a_bounded_number_of_guides(
        self, admin_client: Client, store: Store
    ) -> None:
        url = reverse("admin:taxomesh_contrib_django_graph_children")
        query = {"parent_id": str(store.consoles.category_id), "depth": str(10**9)}
        assert row(admin_client.get(url, query).content.decode(), "Handheld").count("taxomesh-guide") == 50

    def test_an_entry_without_a_toggle_keeps_the_slot_of_one(self, admin_client: Client, store: Store) -> None:
        """So the names of one depth start at one place."""
        tvs = row(children(admin_client, store.electronics), "TVs")
        assert "taxomesh-toggle" not in tvs
        assert 'class="taxomesh-slot"' in tvs


class TestParentsBadge:
    def test_a_category_with_two_parents_says_so_under_each(self, admin_client: Client, store: Store) -> None:
        """Each fragment counts the stored parents, so it needs no other branch to be open."""
        for parent in (store.video_games, store.electronics):
            consoles = row(children(admin_client, parent), "Game consoles")
            assert '<span class="taxomesh-parents">2 parents</span>' in consoles

    def test_a_category_with_one_parent_has_no_badge(self, admin_client: Client, store: Store) -> None:
        assert "taxomesh-parents" not in row(children(admin_client, store.electronics), "TVs")

    def test_the_implicit_root_is_no_parent(self, admin_client: Client, store: Store) -> None:
        assert "taxomesh-parents" not in graph_page(admin_client)


class TestToggle:
    def test_the_toggle_of_a_category_is_a_button_that_says_what_it_opens(
        self, admin_client: Client, store: Store
    ) -> None:
        toggle = re.search(r"<button[^>]*>", row(graph_page(admin_client), "Electronics"))
        assert toggle is not None
        for attribute in ('type="button"', 'aria-expanded="false"', 'aria-label="Children of Electronics"'):
            assert attribute in toggle.group()

    def test_a_branch_knows_the_address_of_its_children(self, admin_client: Client, store: Store) -> None:
        """The script builds no URL: each closed branch carries the one that loads it, with the sort mode."""
        page = graph_page(admin_client, sort_by="sort_index_desc")
        url = reverse("admin:taxomesh_contrib_django_graph_children")
        query = f"?parent_id={store.electronics.category_id}&amp;depth=1&amp;sort_by=sort_index_desc"
        assert f'data-url="{url}{query}"' in page

    def test_the_page_gives_the_script_the_addresses_of_a_move_and_a_reorder(
        self, admin_client: Client, store: Store
    ) -> None:
        page = graph_page(admin_client)
        assert f'data-move-url="{reverse("admin:taxomesh_contrib_django_graph_move")}"' in page
        assert f'data-reorder-url="{reverse("admin:taxomesh_contrib_django_graph_reorder")}"' in page
        assert re.search(r'data-csrf-token="\w+"', page)


class TestDragOnlyInTheStoredOrder:
    """A drop names a place in the order that the page shows, and the store keeps the ascending sort index."""

    def test_the_ascending_sort_index_has_drag_handles(self, admin_client: Client, store: Store) -> None:
        assert 'class="taxomesh-drag-handle" draggable="true"' in graph_page(admin_client)
        assert 'class="taxomesh-drag-handle" draggable="true"' in children(admin_client, store.electronics)

    def test_another_order_has_none_and_says_why(self, admin_client: Client, store: Store) -> None:
        page = graph_page(admin_client, sort_by="sort_index_desc")
        assert "taxomesh-drag-handle" not in page
        assert "draggable" not in page
        assert "Drag and drop works only in the order of the ascending sort index." in page
        assert "draggable" not in children(admin_client, store.electronics, sort_by="sort_index_desc")

    def test_the_ascending_sort_index_does_not_say_it(self, admin_client: Client, store: Store) -> None:
        assert "Drag and drop works only" not in graph_page(admin_client)


class TestNothingInline:
    """A Content Security Policy that allows only the site's own files blocks nothing of the page."""

    @pytest.mark.parametrize("template", ["graph.html", "_graph_entry_list.html"])
    def test_a_graph_template_has_no_inline_script_or_style(self, template: str) -> None:
        assert INLINE.findall((TEMPLATES / template).read_text(encoding="utf-8")) == []

    def test_the_rendered_page_and_fragment_have_none(self, admin_client: Client, store: Store) -> None:
        content = graph_page(admin_client).split('<div id="content"')[1].split('id="footer"')[0]
        assert INLINE.findall(content) == []
        assert INLINE.findall(children(admin_client, store.consoles)) == []

    def test_the_page_loads_its_stylesheet_and_its_script(self, admin_client: Client, store: Store) -> None:
        page = graph_page(admin_client)
        assert 'href="taxomesh_contrib_django/graph.css"' in page
        assert 'src="taxomesh_contrib_django/graph.js"' in page

    @pytest.mark.parametrize("name", ["graph.css", "graph.js", "json_editor.css", "json_editor.js"])
    def test_the_package_has_the_static_file(self, name: str) -> None:
        assert (STATIC / name).read_text(encoding="utf-8").strip()

    def test_the_stylesheet_takes_its_colours_from_the_admin(self) -> None:
        """So the page follows the light and the dark theme. The green of the enabled tick is the one literal."""
        stylesheet = (STATIC / "graph.css").read_text(encoding="utf-8")
        assert re.findall(r"#[0-9a-fA-F]{3,8}\b", stylesheet) == ["#28a745"]
