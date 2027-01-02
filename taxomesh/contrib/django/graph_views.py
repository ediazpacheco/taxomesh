"""The graph page of the Django admin, and the views that it calls.

``CategoryAdmin`` takes them from the mixin of this module.
"""

from __future__ import annotations

import json
import logging
from collections import Counter
from http import HTTPStatus
from typing import TYPE_CHECKING, Any, Final
from uuid import UUID

from django.contrib import admin
from django.contrib.admin.exceptions import NotRegistered
from django.contrib.auth import get_permission_codename
from django.http import HttpRequest, HttpResponse, JsonResponse
from django.template.loader import render_to_string
from django.template.response import TemplateResponse
from django.urls import URLPattern, path, reverse

from taxomesh import TaxomeshService
from taxomesh.contrib.api.errors import GENERIC_SERVER_ERROR_DETAIL, to_status_and_body
from taxomesh.contrib.django.graph_sort import (
    DEFAULT_SORT_MODE_KEY,
    DEFAULT_SORT_MODES,
    SortMode,
    SortModeFunction,
    sort_by_sort_index,
)
from taxomesh.contrib.django.graph_types import GraphEntry, RelationEntry
from taxomesh.contrib.django.linked_records import _category_linked_model_setting, _resolve_linked_url
from taxomesh.contrib.django.models import CategoryModel, ItemModel
from taxomesh.domain.models import Category, Item
from taxomesh.exceptions import TaxomeshCycleError, TaxomeshError

logger = logging.getLogger(__name__)

# django-stubs types ModelAdmin by its model, but Django cannot subscript it at run time.
if TYPE_CHECKING:
    _CategoryAdminBase = admin.ModelAdmin[CategoryModel]
else:
    _CategoryAdminBase = object

GRAPH_URL_NAME: Final[str] = "taxomesh_contrib_django_graph"
GRAPH_REORDER_URL_NAME: Final[str] = "taxomesh_contrib_django_graph_reorder"
GRAPH_MOVE_URL_NAME: Final[str] = "taxomesh_contrib_django_graph_move"
GRAPH_CHILDREN_URL_NAME: Final[str] = "taxomesh_contrib_django_graph_children"
GRAPH_REORDER_PATH: Final[str] = "graph/reorder/"
GRAPH_MOVE_PATH: Final[str] = "graph/move/"
GRAPH_CHILDREN_PATH: Final[str] = "graph/children/"
GRAPH_ENTRY_KIND_ITEM: Final[str] = "item"
GRAPH_ENTRY_KIND_CATEGORY: Final[str] = "category"
# How the graph's drag-and-drop names the parent of a root category, which has none.
NO_PARENT: Final[str] = ""
# The page draws one guide line for each level above an entry, and at most this many: the request
# of a branch gives its depth.
_MAX_GUIDES: Final[int] = 50


def _uuid_from_payload(raw: object) -> UUID:
    """Read an identifier that the graph's drag-and-drop sends as text.

    Args:
        raw: The identifier as the payload carries it.

    Returns:
        The identifier.

    Raises:
        ValueError: If it is text that is not a UUID.
        TypeError: If it is not a string.
    """
    if not isinstance(raw, str):
        raise TypeError(f"Expected a UUID as a string, not {type(raw).__name__}")
    return UUID(raw)


def _parent_from_payload(raw: object) -> UUID | None:
    """Read a parent the graph's drag-and-drop sends: the empty string is no parent.

    Args:
        raw: The parent as the payload carries it.

    Returns:
        The parent's identifier, or ``None`` for no parent.

    Raises:
        ValueError: If it is neither empty nor a UUID.
        TypeError: If it is not a string.
    """
    return None if raw == NO_PARENT else _uuid_from_payload(raw)


def _graph_view_error(exc: Exception) -> JsonResponse:
    """Answer an exception of a graph view as the HTTP edge answers it.

    The caller can correct a library error that maps to a client error. Such an error answers 400,
    with its own message. A library error that maps to 500 answers 500 with one generic text, and so
    does any other exception. The text is generic because their own text can name a table, a
    constraint or a path. The function logs the server error.

    Args:
        exc: The exception that the view caught.

    Returns:
        The JSON answer, with the key ``error``.
    """
    if isinstance(exc, TaxomeshError):
        status, body = to_status_and_body(exc)  # logs a server error
        if status != HTTPStatus.INTERNAL_SERVER_ERROR:
            return JsonResponse({"error": body["detail"]}, status=HTTPStatus.BAD_REQUEST)
    else:
        logger.exception("A graph view failed")
    return JsonResponse({"error": GENERIC_SERVER_ERROR_DETAIL}, status=HTTPStatus.INTERNAL_SERVER_ERROR)


def _item_entry(item: Item, *, depth: int, parent_id: str, sort_index: int) -> GraphEntry:
    """Return the graph entry of an item that is in the category ``parent_id`` names."""
    return GraphEntry(
        depth=depth,
        kind=GRAPH_ENTRY_KIND_ITEM,
        name=item.name,
        id=str(item.item_id),
        enabled=item.enabled,
        external_id=item.external_id or "",
        linked_record_url=_resolve_linked_url(item.external_id),
        has_children=False,
        parent_count=0,
        sort_index=sort_index,
        parent_id=parent_id,
    )


def _category_entry(  # noqa: PLR0913 - one keyword for each value of the entry that the category does not hold
    category: Category, *, depth: int, parent_id: str, has_children: bool, parent_count: int, sort_index: int
) -> GraphEntry:
    """Return the graph entry of a category under ``parent_id``: ``NO_PARENT`` for a root category."""
    return GraphEntry(
        depth=depth,
        kind=GRAPH_ENTRY_KIND_CATEGORY,
        name=category.name,
        id=str(category.category_id),
        enabled=category.enabled,
        external_id=category.external_id or "",
        linked_record_url=_resolve_linked_url(category.external_id, _category_linked_model_setting()),
        has_children=has_children,
        parent_count=parent_count,
        sort_index=sort_index,
        parent_id=parent_id,
    )


class _CategoryGraphViewsMixin(_CategoryAdminBase):
    """The graph page and its views, for ``CategoryAdmin``."""

    # The sort modes of the graph page. A subclass extends the list to add a mode.
    graph_sort_modes: list[SortMode] = list(DEFAULT_SORT_MODES)

    def _resolve_sort_fn(self, sort_by: str) -> SortModeFunction:
        """Return the function of the mode that ``sort_by`` names, or of the first mode in ``graph_sort_modes``."""
        return next((fn for key, _label, fn in self.graph_sort_modes if key == sort_by), self.graph_sort_modes[0][2])

    def _make_service(self) -> TaxomeshService:
        """Build the service of one view. ``CategoryAdmin`` has the method."""
        raise NotImplementedError

    def _entry_list_context(self, sort_by: str, depth: int) -> dict[str, object]:
        """Return what the template of the entries needs besides the entries, for entries of one depth.

        ``can_drag`` tells whether the page shows the stored order, which is the ascending sort
        index. Only then does the place of a drop name a place in the store, so only then do the
        entries have a drag handle.
        """
        return {
            "children_url": reverse(f"admin:{GRAPH_CHILDREN_URL_NAME}"),
            "sort_by": sort_by,
            "can_drag": self._resolve_sort_fn(sort_by) is sort_by_sort_index,
            "guides": range(min(depth, _MAX_GUIDES)),
        }

    def get_urls(self) -> list[URLPattern]:
        """Add the URLs of the graph page and its views to the URLs of the admin."""
        urls = super().get_urls()
        custom = [
            path(
                "graph/",
                self.admin_site.admin_view(self.graph_view),
                name=GRAPH_URL_NAME,
            ),
            path(
                GRAPH_REORDER_PATH,
                self.admin_site.admin_view(self.graph_reorder_view),
                name=GRAPH_REORDER_URL_NAME,
            ),
            path(
                GRAPH_MOVE_PATH,
                self.admin_site.admin_view(self.graph_move_view),
                name=GRAPH_MOVE_URL_NAME,
            ),
            path(
                GRAPH_CHILDREN_PATH,
                self.admin_site.admin_view(self.graph_children_view),
                name=GRAPH_CHILDREN_URL_NAME,
            ),
        ]
        return custom + urls

    def _may_move(self, request: HttpRequest, kind: str) -> bool:
        """Return whether the user may move a node of this kind: the change permission of its admin.

        For a category, the method asks this admin. For an item, it asks the admin that the same
        site registers for items. An override of ``has_change_permission`` therefore decides the
        answer. When the site has no admin for items, Django's own rule answers: the user's
        ``change`` permission on the item model.
        """
        if kind == GRAPH_ENTRY_KIND_CATEGORY:
            return self.has_change_permission(request)
        try:
            return self.admin_site.get_model_admin(ItemModel).has_change_permission(request)
        except NotRegistered:
            opts = ItemModel._meta
            return request.user.has_perm(f"{opts.app_label}.{get_permission_codename('change', opts)}")

    def _move_refused(self, kind: str) -> JsonResponse:
        """Answer a move that the user may not make: 403, in the format that the graph page shows."""
        plural = "categories" if kind == GRAPH_ENTRY_KIND_CATEGORY else "items"
        return JsonResponse(
            {"error": f"Moving {plural} needs the permission to change {plural}"}, status=HTTPStatus.FORBIDDEN
        )

    # Any: the JSON body of the request, whose values the view checks one by one.
    def _read_move(self, request: HttpRequest, fields: tuple[str, ...]) -> dict[str, Any] | JsonResponse:
        """Read the body of a move that the graph page sends, or return the answer that refuses it.

        A move is a POST whose JSON object holds ``kind`` and each of ``fields``. ``kind`` names a
        kind of node that the graph has, and the user may move that kind. A refusal answers 405,
        400 or 403.

        Args:
            request: The current HTTP request.
            fields: The fields the move needs besides ``kind``.

        Returns:
            The body, or the JSON answer that refuses the request.
        """
        if request.method != "POST":
            return JsonResponse({"error": "Method not allowed"}, status=HTTPStatus.METHOD_NOT_ALLOWED)
        try:
            body = json.loads(request.body)
        except (json.JSONDecodeError, UnicodeDecodeError):
            body = None
        if not isinstance(body, dict):
            return JsonResponse({"error": "Invalid JSON"}, status=HTTPStatus.BAD_REQUEST)
        for field in ("kind", *fields):
            if field not in body:
                return JsonResponse({"error": f"Missing field: {field}"}, status=HTTPStatus.BAD_REQUEST)
        kind = body["kind"]
        if kind not in (GRAPH_ENTRY_KIND_ITEM, GRAPH_ENTRY_KIND_CATEGORY):
            return JsonResponse({"error": f"Invalid kind: {kind}"}, status=HTTPStatus.BAD_REQUEST)
        if not self._may_move(request, kind):
            return self._move_refused(kind)
        return body

    def graph_reorder_view(self, request: HttpRequest) -> HttpResponse:
        """Reorder the items or the child categories of one parent, as the graph page's drag-and-drop sends them.

        An empty ``parent_id`` names no parent, which only a category can have. The user needs the
        permission to change the kind that the request reorders.
        """
        body = self._read_move(request, ("parent_id", "ordered_ids"))
        if isinstance(body, JsonResponse):
            return body
        kind = body["kind"]

        try:
            parent_id = _parent_from_payload(body["parent_id"])
            ordered_ids = [_uuid_from_payload(u) for u in body["ordered_ids"]]
        except (ValueError, TypeError):
            return JsonResponse({"error": "Invalid UUID format"}, status=HTTPStatus.BAD_REQUEST)

        try:
            svc = self._make_service()
            if kind == GRAPH_ENTRY_KIND_ITEM:
                if parent_id is None:
                    return JsonResponse({"error": "An item cannot be a root category"}, status=HTTPStatus.BAD_REQUEST)
                svc.items.reorder(parent_id, ordered_ids)
            else:
                svc.categories.reorder(parent_id, ordered_ids)
        except Exception as exc:
            return _graph_view_error(exc)

        return JsonResponse({"ok": True})

    def graph_move_view(self, request: HttpRequest) -> HttpResponse:  # noqa: PLR0911
        """Move an item or a category from one parent to another, as the graph page's drag-and-drop sends it.

        An empty ``from_parent_id`` or ``to_parent_id`` names no parent, which only
        a category can have. The user needs the permission to change the kind that the request moves.
        """
        body = self._read_move(request, ("id", "from_parent_id", "to_parent_id", "before_id"))
        if isinstance(body, JsonResponse):
            return body
        kind = body["kind"]

        try:
            node_id = _uuid_from_payload(body["id"])
            from_parent_id = _parent_from_payload(body["from_parent_id"])
            to_parent_id = _parent_from_payload(body["to_parent_id"])
            raw_insert = body["before_id"]
            before_id = _uuid_from_payload(raw_insert) if raw_insert is not None else None
        except (ValueError, TypeError):
            return JsonResponse({"error": "Invalid UUID format"}, status=HTTPStatus.BAD_REQUEST)

        try:
            svc = self._make_service()
            if kind == GRAPH_ENTRY_KIND_CATEGORY and node_id == svc._root_id:
                return JsonResponse({"error": "The implicit root cannot be moved"}, status=HTTPStatus.BAD_REQUEST)
            if kind == GRAPH_ENTRY_KIND_ITEM:
                if from_parent_id is None or to_parent_id is None:
                    return JsonResponse({"error": "An item cannot be a root category"}, status=HTTPStatus.BAD_REQUEST)
                svc.items.move(
                    node_id,
                    from_category=from_parent_id,
                    to_category=to_parent_id,
                    before=before_id,
                )
            else:
                svc.categories.move(
                    node_id,
                    from_parent=from_parent_id,
                    to_parent=to_parent_id,
                    before=before_id,
                )
        except TaxomeshCycleError as exc:
            return JsonResponse({"error": f"Cycle detected: {exc}"}, status=HTTPStatus.BAD_REQUEST)
        except Exception as exc:
            return _graph_view_error(exc)

        return JsonResponse({"ok": True})

    def graph_view(self, request: HttpRequest) -> HttpResponse:
        """Return the graph page: the root categories, whose children the page loads when it opens each one.

        The page reads the graph with ``enabled=None``, so the filter leaves out no category. It
        starts at ``graph.roots``. It therefore does not draw the categories of a stored cycle that
        no root category reaches. It also does not draw a category that only those categories
        reach. ``graph.walk()`` yields them all. When the graph holds only such categories, the
        page says "No categories found."

        Args:
            request: The current HTTP request.

        Returns:
            The graph page.
        """

        error: str | None = None
        entries: list[GraphEntry] = []
        sort_by = request.GET.get("sort_by", DEFAULT_SORT_MODE_KEY)

        try:
            svc = self._make_service()

            # One snapshot answers both of the page's questions: which categories are at the top
            # level, and whether each has anything under it.
            root_nodes = svc.load_graph(enabled=None).roots

            # A root category has one link, its link to the implicit root, which is no parent. So
            # this read of those links gives the STORED sort_index values that these entries render. The
            # drag-and-drop payload names their parent as the root categories, never by the identifier
            # of the implicit root.
            root_ids = [node.category.category_id for node in root_nodes]
            root_links = svc.repository.list_category_parent_links(category_ids=root_ids) if root_ids else []
            root_sort_map = {lnk.category_id: lnk.sort_index for lnk in root_links}

            entries = [
                _category_entry(
                    node.category,
                    depth=0,
                    parent_id=NO_PARENT,
                    has_children=bool(node.children or node.items),
                    parent_count=0,
                    sort_index=root_sort_map.get(node.category.category_id, idx),
                )
                for idx, node in enumerate(root_nodes)
            ]
        except TaxomeshError as exc:
            error = str(exc)

        entries = self._resolve_sort_fn(sort_by)(entries)

        context = {
            **self.admin_site.each_context(request),
            **self._entry_list_context(sort_by, depth=0),
            "title": "Taxonomy Graph",
            "entries": entries,
            "error": error,
            "move_url": reverse(f"admin:{GRAPH_MOVE_URL_NAME}"),
            "reorder_url": reverse(f"admin:{GRAPH_REORDER_URL_NAME}"),
            "sort_mode_options": [{"key": k, "label": lbl} for k, lbl, _ in self.graph_sort_modes],
            "opts": self.model._meta,
        }
        return TemplateResponse(request, "admin/taxomesh_contrib_django/graph.html", context)

    def graph_children_view(self, request: HttpRequest) -> HttpResponse:
        """Return an HTML fragment with the direct children of one category: its items and its child categories.

        A refusal or a failure answers as the graph's other views do: JSON with the key ``error``.
        """

        sort_by = request.GET.get("sort_by", DEFAULT_SORT_MODE_KEY)
        try:
            parent_id = UUID(request.GET["parent_id"])
            depth = int(request.GET.get("depth", 1))
        except (KeyError, ValueError):
            return JsonResponse({"error": "Missing or invalid parent_id or depth"}, status=HTTPStatus.BAD_REQUEST)

        try:
            svc = self._make_service()

            child_cats = svc.categories.list(parent=parent_id, enabled=None)
            items = svc.items.list(category=parent_id, enabled=None)

            # Only the links of this category and its children, which is all that these entries
            # need: the STORED sort_index values that they render, and whether each child has
            # anything under it. Reading both link tables whole, each time the page opens a
            # category, would cost more.
            scope_ids = [parent_id, *(cat.category_id for cat in child_cats)]
            cat_links = svc.repository.list_category_parent_links(parent_category_ids=scope_ids)
            item_links = svc.repository.list_item_category_links(category_ids=scope_ids)
            not_empty = {lnk.parent_category_id for lnk in cat_links} | {lnk.category_id for lnk in item_links}
            cat_sort_map = {
                lnk.category_id: lnk.sort_index for lnk in cat_links if lnk.parent_category_id == parent_id
            }
            item_sort_map = {lnk.item_id: lnk.sort_index for lnk in item_links if lnk.category_id == parent_id}

            # Every parent link of the child categories, in one read: a child with more parents
            # than this one says so, also while the page shows it only here.
            child_ids = scope_ids[1:]
            parent_links = svc.repository.list_category_parent_links(category_ids=child_ids) if child_ids else []
            parent_counts = Counter(lnk.category_id for lnk in parent_links)

            # The items first, then the child categories.
            parent = str(parent_id)
            entries = [
                _item_entry(item, depth=depth, parent_id=parent, sort_index=item_sort_map.get(item.item_id, idx))
                for idx, item in enumerate(items)
            ] + [
                _category_entry(
                    cat,
                    depth=depth,
                    parent_id=parent,
                    has_children=cat.category_id in not_empty,
                    parent_count=parent_counts[cat.category_id],
                    sort_index=cat_sort_map.get(cat.category_id, idx),
                )
                for idx, cat in enumerate(child_cats)
            ]

            # The relations of every rendered item in one batch read, one query for the links and
            # one for the items, and not a query for each item and a subscript for each relation.
            # The read itself logs and skips a relation whose other end is not stored, so this
            # view hides no failure. An item with no relation is not a key of ``related``.
            related = svc.items.get_many_related_items([item.item_id for item in items])
            item_relations = {
                str(item_id): [
                    RelationEntry(
                        relation_type=relation_type, target_item_name=target.name, target_item_id=str(target.item_id)
                    )
                    for relation_type in found.relation_types
                    for target in found.list_items_by_relation_type(relation_type)
                ]
                for item_id, found in related.items()
            }

        except Exception as exc:
            return _graph_view_error(exc)

        entries = self._resolve_sort_fn(sort_by)(entries)

        html = render_to_string(
            "admin/taxomesh_contrib_django/_graph_entry_list.html",
            {**self._entry_list_context(sort_by, depth), "entries": entries, "item_relations": item_relations},
            request=request,
        )
        return HttpResponse(html, content_type="text/html")
