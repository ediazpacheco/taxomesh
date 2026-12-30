"""The cycle check and the depth-first walk of the category graph.

The parent links of the categories form a directed acyclic graph (DAG). This module has the cycle
check that the category collection runs before it stores a new parent link. The domain owns that
check, and no adapter repeats it. The module also has the one depth-first walk.
``svc.graph(root=…)``, a recursive item listing, the graph's ``walk()``, and a node's
``ancestors()`` and ``descendants()`` run it, and so does the cycle check.

The walk is **iterative**, and it keeps a set of the categories it visited. Neither is an
optimization. Without them, a chain deeper than the interpreter's recursion limit would raise
``RecursionError``. That error is a builtin, and a caller who catches only this library's errors
does not catch it. And stored data can contain a cycle, because ``check_no_cycle`` guards only the
writes. Rows also come from direct SQL, a migration or a restored backup.
"""

from collections.abc import Iterable, Iterator, Mapping, Sequence
from uuid import UUID

from taxomesh.domain.models import CategoryParentLink
from taxomesh.exceptions import TaxomeshCyclicDependencyError


def check_not_own_parent(category_id: UUID, parent_id: UUID) -> None:
    """Raise TaxomeshCyclicDependencyError if a category would be its own parent.

    The shortest cycle, and the one refusal that needs no stored link. :func:`check_no_cycle` runs
    it first, so every entry point refuses it in the same words.

    Args:
        category_id: The child category.
        parent_id: The proposed parent.

    Raises:
        TaxomeshCyclicDependencyError: If both identifiers are the same.
    """
    if category_id == parent_id:
        raise TaxomeshCyclicDependencyError(f"Category {category_id} cannot be its own parent")


def check_no_cycle(
    category_id: UUID,
    parent_id: UUID,
    existing_links: Sequence[CategoryParentLink],
    names: Mapping[UUID, str] | None = None,
) -> None:
    """Raise TaxomeshCyclicDependencyError if the link category_id → parent_id makes a cycle.

    The function builds the parent graph from ``existing_links``, and checks whether ``parent_id``
    reaches ``category_id``. If it does, the new link would close a cycle.

    Args:
        category_id: The child category that would get a new parent.
        parent_id: The new parent category.
        existing_links: The parent links that the repository stores now: at least each one from
            ``parent_id`` up. Other links have no effect.
        names: The names of the two categories, when the caller has read them: the message then
            names each as ``'Jazz' (<id>)``.

    Raises:
        TaxomeshCyclicDependencyError: If the proposed link would introduce a cycle.
    """
    check_not_own_parent(category_id, parent_id)
    parents_map: dict[UUID, list[UUID]] = {}
    for link in existing_links:
        parents_map.setdefault(link.category_id, []).append(link.parent_category_id)

    if category_id in depth_first([parent_id], parents_map):
        known = names or {}

        def label(key: UUID) -> str:
            return f"'{known[key]}' ({key})" if key in known else str(key)

        raise TaxomeshCyclicDependencyError(
            f"Category {label(category_id)} cannot have the parent {label(parent_id)}: the parent link makes a cycle"
        )


def depth_first(seeds: Iterable[UUID], neighbours: Mapping[UUID, Sequence[UUID]]) -> Iterator[UUID]:
    """Yield the seeds and every category they reach, depth-first, each exactly once.

    The one walk of the category graph. ``svc.graph(root=…)``, a recursive item listing,
    ``TaxomeshGraph.walk`` and a node's ``ancestors()`` and ``descendants()`` all run it, over the
    children or over the parents. So they cannot disagree about cycles or about the order.

    Every seed shares one visited set. The walk does not yield again, from a later seed, a category
    that an earlier seed reached. The walk skips a later seed that it already reached. So a stored
    cycle ends the walk.

    Args:
        seeds: The categories to walk from, in order. Each is yielded before what it reaches.
        neighbours: The identifiers to go on to from each category, in their stored order: its
            children to walk down, or its parents to walk up. A category with none may be absent
            instead of mapped to an empty sequence.

    Yields:
        Each identifier once, a category's neighbors in their stored order.

    Example::

        list(depth_first([alpha, beta], {alpha: [gamma], beta: [gamma, delta]}))
        # [alpha, gamma, beta, delta]
    """
    visited: set[UUID] = set()
    for seed in seeds:
        stack = [seed]
        while stack:
            category_id = stack.pop()
            # Skipping on arrival rather than before pushing is what makes a diamond cost one
            # visit and a stored cycle terminate, with no separate bookkeeping for either.
            if category_id in visited:
                continue
            visited.add(category_id)
            yield category_id
            # Reversed, so that popping restores the neighbors' stored order.
            stack.extend(reversed(neighbours.get(category_id, ())))


def collect_subtree(root_id: UUID, children_map: Mapping[UUID, Sequence[UUID]]) -> list[UUID]:
    """Return ``root_id`` and every category below it, each exactly once, in walk order.

    The result is a list and not a set, because the caller builds its node map in this order.

    Args:
        root_id: The category to go down from. It is the first identifier of the result. This
            function does not check that it is stored: the caller does.
        children_map: The child identifiers of each category. A category with no children may be
            absent.

    Returns:
        The subtree's identifiers, depth-first, children in their stored order.
    """
    return list(depth_first([root_id], children_map))
