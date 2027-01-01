"""The ``TypedDict`` types of the admin's graph views.

They are here, and not in ``graph_views.py``, because ``graph_views.py`` and ``graph_sort.py`` both
need ``GraphEntry``, and each one importing the other would be a circular import.
"""

from typing import TypedDict


class GraphEntry(TypedDict):
    """One entry of the graph page, as the template shows it: a category or an item.

    ``name`` is the name of the category or the item, with no identifier.
    ``parent_id`` is the identifier of the entry above this one in the drawn tree. For a category it
    is a parent category, or ``""`` for a root category. For an item it is the category that the
    entry is drawn in: the page draws an item once for each category that it is in. An item has no
    parent in the graph of categories, so "parent" here is only the place of the entry in the tree.
    ``has_children`` tells whether the page draws entries below this one: child categories or items.
    ``parent_count`` is the number of stored parents of a category, in which the implicit root does
    not count. The page draws a category once under each parent. For an item it is ``0``.
    """

    depth: int
    kind: str
    name: str
    id: str
    enabled: bool
    external_id: str | None
    linked_record_url: str | None
    has_children: bool
    parent_count: int
    sort_index: int
    parent_id: str


class RelationEntry(TypedDict):
    """One outgoing relation of an item, as the template shows it."""

    relation_type: str
    target_item_name: str
    target_item_id: str
