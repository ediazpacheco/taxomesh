"""The sort modes that the admin's graph page offers: their functions and their list."""

from __future__ import annotations

from collections.abc import Callable
from typing import Final

from taxomesh.contrib.django.graph_types import GraphEntry

type SortModeFunction = Callable[[list[GraphEntry]], list[GraphEntry]]
type SortMode = tuple[str, str, SortModeFunction]

DEFAULT_SORT_MODE_KEY: Final[str] = "sort_index_asc"


def sort_by_sort_index(entries: list[GraphEntry]) -> list[GraphEntry]:
    """Return the entries in ascending order of ``sort_index``."""
    return sorted(entries, key=lambda e: e["sort_index"])


def sort_by_sort_index_descending(entries: list[GraphEntry]) -> list[GraphEntry]:
    """Return the entries in descending order of ``sort_index``."""
    return sorted(entries, key=lambda e: e["sort_index"], reverse=True)


DEFAULT_SORT_MODES: Final[list[SortMode]] = [
    ("sort_index_asc", "Sort index \u2191", sort_by_sort_index),
    ("sort_index_desc", "Sort index \u2193", sort_by_sort_index_descending),
]
