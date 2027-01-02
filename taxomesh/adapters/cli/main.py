"""The ``taxomesh`` command.

It has three groups of commands, ``category``, ``item`` and ``tag``, one for each collection of
the service. Each command is the name of the collection member that it calls, with ``_`` written
``-``: ``taxomesh item add-to-category`` calls ``svc.items.add_to_category``. Each command calls one member. The
configuration is ``taxomesh.toml`` in the working directory, or the file that ``--config`` names.
"""

from __future__ import annotations

from collections.abc import Iterator, Mapping, Sequence
from contextlib import contextmanager
from dataclasses import dataclass
from enum import StrEnum
from pathlib import Path
from typing import Final, NoReturn
from uuid import UUID

import typer
from rich.console import Console
from rich.markup import escape as _markup_escape
from rich.table import Table
from rich.tree import Tree

import taxomesh
from taxomesh._config import effective_config
from taxomesh.adapters.cli.config import BuildResult, build, dump_config
from taxomesh.domain.constants import MAX_EMITTED_NODES, MAX_TAG_NAME_LENGTH
from taxomesh.domain.graph import CategoryNode
from taxomesh.domain.models import Item
from taxomesh.domain.paths import walk_paths
from taxomesh.domain.related import RelatedItems
from taxomesh.domain.types import UNSET, Direction, UnsetType
from taxomesh.exceptions import TaxomeshConfigError, TaxomeshError

ENABLED_ICON: Final[str] = "✓"
DISABLED_ICON: Final[str] = "✗"
MAX_DEPTH_UNLIMITED: Final[int] = 0
GRAPH_DEFAULT_MAX_DEPTH: Final[int] = 3
CYCLE_MARK: Final[str] = "↻ cycle"
"""What ``graph`` draws after a category already on the path being drawn: a cycle in stored data."""
DIRECTION_HELP: Final[str] = "Which relations to read: outgoing, incoming or both"
EXTERNAL_ID_HELP: Final[str] = "External id, stored as written"
ENABLED_HELP: Final[str] = "Enable or disable (with neither, the state stays)"
RELATION_TYPE_HELP: Final[str] = "Only this relation type (repeat the option for several)"
CATEGORY_STATE_HELP: Final[str] = "Which categories to list: enabled, disabled or all"
LIMIT_HELP: Final[str] = "Print at most this many rows (by default, every row)"
OFFSET_HELP: Final[str] = "Skip this many rows before the first one printed (by default, 0)"


class EnabledState(StrEnum):
    """Which rows a listing returns, by their enabled state.

    It is a ``StrEnum`` and not a plain ``Enum``, so that the members are ordinary strings. Typer
    shows them as the choices of ``--state`` and refuses any other value. It passes the member
    itself to the command.

    This is how the command line names the three values of the service's ``enabled`` filter. The
    domain has no such type: it takes ``bool | None``. So this class is here, and not beside
    :class:`~taxomesh.domain.types.Direction`.

    Attributes:
        ENABLED: Only the enabled rows. The default, as a member that finds rows defaults to
            ``enabled=True``.
        DISABLED: Only the disabled rows.
        ALL: Every row, whatever its state.
    """

    ENABLED = "enabled"
    DISABLED = "disabled"
    ALL = "all"


STATE_FILTERS: Final[Mapping[EnabledState, bool | None]] = {
    EnabledState.ENABLED: True,
    EnabledState.DISABLED: False,
    EnabledState.ALL: None,
}
"""The one place where the command line's state names become the service's ``enabled`` filter."""

app = typer.Typer(no_args_is_help=True)
category_app = typer.Typer(no_args_is_help=True, help="Read and change categories, and their parents.")
item_app = typer.Typer(no_args_is_help=True, help="Read and change items: their category links, tags and relations.")
tag_app = typer.Typer(no_args_is_help=True, help="Read and change tags.")

app.add_typer(category_app, name="category")
app.add_typer(item_app, name="item")
app.add_typer(tag_app, name="tag")


@dataclass(frozen=True, slots=True)
class _GlobalOptions:
    """The options given before the command, which ``main`` keeps as the Typer context object."""

    config_path: Path | None = None
    verbose: bool = False


def _print_verbose(result: BuildResult) -> None:
    """Print the repository block to stdout.

    The block is three aligned lines: the class of the repository, where its data is, and the path
    of the config file. Where the data is comes from ``describe()``: the path of the storage file,
    or the diagnostics of a repository without one, as ``key=value``. ``[not found]`` follows the
    path of the config file when the file does not exist. Each command calls this before its own
    output, so the block comes first, also when the command fails after it.
    """
    repository = result.service.repository
    info = repository.describe()
    config = info.path or ", ".join(f"{key}={value}" for key, value in info.diagnostics.items()) or "-"
    config_file = str(result.config_file_path)
    if not result.config_file_exists:
        config_file += " [not found]"
    typer.echo(f"Repository  : {type(repository).__name__}")
    typer.echo(f"Config      : {config}")
    typer.echo(f"Config file : {config_file}")


def _service(ctx: typer.Context) -> taxomesh.TaxomeshService:
    """Build the service the command uses, and print the repository block first when ``--verbose`` is set."""
    options = ctx.ensure_object(_GlobalOptions)
    result = build(options.config_path)
    if options.verbose:
        _print_verbose(result)
    return result.service


def _err(msg: str) -> NoReturn:
    typer.echo(msg, err=True)
    raise typer.Exit(code=1)


@contextmanager
def _cli_errors() -> Iterator[None]:
    """Report a failure inside the block as one line on stderr, and exit with code 1.

    A library error prints its message. Any other exception prints ``Unexpected error:`` and its text.
    """
    try:
        yield
    except TaxomeshError as exc:
        _err(str(exc))
    except Exception as exc:
        _err(f"Unexpected error: {exc}")


def _given[V](option: V | None) -> V | UnsetType:
    """Return the option's value, or ``UNSET`` when the command line omits it: the stored value stays."""
    return UNSET if option is None else option


def _echo_rows(title: str, rows: Sequence[object]) -> None:
    """Print a listing: a header, one row per line, and the total."""
    typer.echo(f"--- {title} ---")
    for row in rows:
        typer.echo(row)
    typer.echo(f"--- Total: {len(rows)} ---")


@app.callback(invoke_without_command=True)
def main(
    ctx: typer.Context,
    config: Path | None = typer.Option(
        None, "--config", help="Path of the config file (by default, taxomesh.toml in the working directory)"
    ),
    verbose: bool = typer.Option(
        False, "--verbose", help="Print the repository, its configuration and the config file before the output"
    ),
    show_config: bool = typer.Option(
        False, "--show-config", help="Print the configuration in effect, as TOML, and exit"
    ),
) -> None:
    """Read and change the categories, items and tags that taxomesh stores."""
    ctx.obj = _GlobalOptions(config_path=config, verbose=verbose)
    if show_config:
        try:
            repo_type, repo_path, config_name = effective_config(config)
        except TaxomeshConfigError as exc:
            _err(str(exc))
        typer.echo(dump_config(repo_type, repo_path, config_name), nl=False)
        raise typer.Exit()


# ---------------------------------------------------------------------------
# Category commands
# ---------------------------------------------------------------------------


@category_app.command("list")
def category_list(
    ctx: typer.Context,
    parent_category_id: UUID | None = typer.Option(None, "--parent-category-id", help="Only this parent's children"),
    item_id: UUID | None = typer.Option(None, "--item-id", help="Only the categories this item is in"),
    state: EnabledState = typer.Option(EnabledState.ENABLED, "--state", help=CATEGORY_STATE_HELP),
    limit: int | None = typer.Option(None, "--limit", help=LIMIT_HELP),
    offset: int = typer.Option(0, "--offset", help=OFFSET_HELP),
) -> None:
    """List categories: every one, the children of a parent, or the categories an item is in."""
    svc = _service(ctx)
    with _cli_errors():
        categories = svc.categories.list(
            parent=parent_category_id, item=item_id, enabled=STATE_FILTERS[state], limit=limit, offset=offset
        )
    _echo_rows("Categories", categories)


@category_app.command("list-roots")
def category_list_roots(
    ctx: typer.Context,
    state: EnabledState = typer.Option(EnabledState.ENABLED, "--state", help=CATEGORY_STATE_HELP),
) -> None:
    """List the root categories: the categories that have no parent."""
    svc = _service(ctx)
    with _cli_errors():
        categories = svc.categories.list_roots(enabled=STATE_FILTERS[state])
    _echo_rows("Categories", categories)


@category_app.command("create")
def category_create(
    ctx: typer.Context,
    name: str = typer.Option(..., "--name", help="Name of the category"),
    description: str = typer.Option("", "--description", help="Description of the category"),
    slug: str = typer.Option("", "--slug", help="Slug, unique within its kind (by default, none)"),
    external_id: str | None = typer.Option(None, "--external-id", help=EXTERNAL_ID_HELP),
) -> None:
    """Create a root category."""
    svc = _service(ctx)
    with _cli_errors():
        cat = svc.categories.create(name=name, description=description, slug=slug, external_id=external_id)
        typer.echo(cat)


@category_app.command("add-parent")
def category_add_parent(
    ctx: typer.Context,
    category_id: UUID = typer.Argument(..., help="Identifier of the category"),
    parent_category_id: UUID = typer.Option(..., "--parent-category-id", help="Identifier of the parent to add"),
    sort_index: int | None = typer.Option(
        None, "--sort-index", help="Sort index within the parent (by default, after the last child)"
    ),
) -> None:
    """Add a parent to a category. A category with a parent is not a root category."""
    svc = _service(ctx)
    with _cli_errors():
        link = svc.categories.add_parent(category_id, parent_category_id, sort_index=sort_index)
        typer.echo(
            f"Added parent {link.parent_category_id} to category {link.category_id} at sort index {link.sort_index}"
        )


@category_app.command("remove-parent")
def category_remove_parent(
    ctx: typer.Context,
    category_id: UUID = typer.Argument(..., help="Identifier of the category"),
    parent_category_id: UUID = typer.Option(..., "--parent-category-id", help="Identifier of the parent to remove"),
) -> None:
    """Remove one parent from a category. Its other parents stay (idempotent).

    \f
    Args:
        ctx: Typer context carrying verbose flag and config path.
        category_id: The category losing a parent.
        parent_category_id: The parent to remove. A category that loses its last parent is a root
            category again.
    """
    svc = _service(ctx)
    with _cli_errors():
        svc.categories.remove_parent(category_id, parent_category_id)
        typer.echo(f"Category {category_id} has no parent {parent_category_id}")


@category_app.command("update")
def category_update(
    ctx: typer.Context,
    category_id: UUID = typer.Argument(..., help="Identifier of the category to update"),
    name: str | None = typer.Option(None, "--name", help="New name"),
    description: str | None = typer.Option(None, "--description", help="New description"),
    slug: str | None = typer.Option(None, "--slug", help="New slug (an empty string clears it)"),
    enabled: bool | None = typer.Option(None, "--enable/--disable", help=ENABLED_HELP),
) -> None:
    """Update a category's name, description, slug or enabled state. An omitted option keeps the stored value."""
    if name is None and description is None and slug is None and enabled is None:
        _err("At least one of --name, --description, --slug or --enable/--disable is required")
    svc = _service(ctx)
    with _cli_errors():
        updated = svc.categories.update(
            category_id,
            name=_given(name),
            description=_given(description),
            slug=_given(slug),
            enabled=_given(enabled),
        )
        typer.echo(updated)


@category_app.command("delete")
def category_delete(
    ctx: typer.Context,
    category_id: UUID = typer.Argument(..., help="Identifier of the category to delete"),
) -> None:
    """Delete a category, and every link that names it."""
    svc = _service(ctx)
    with _cli_errors():
        svc.categories.delete(category_id)
        typer.echo(f"Deleted category {category_id}")


# ---------------------------------------------------------------------------
# Item commands
# ---------------------------------------------------------------------------


@item_app.command("list")
def item_list(
    ctx: typer.Context,
    category_id: UUID | None = typer.Option(None, "--category-id", help="Only the items in this category"),
    recursive: bool = typer.Option(
        False, "--recursive", help="With --category-id, also list the items in the category's descendants"
    ),
    tag_id: UUID | None = typer.Option(None, "--tag-id", help="Only the items with this tag"),
    state: EnabledState = typer.Option(
        EnabledState.ENABLED, "--state", help="Which items to list: enabled, disabled or all"
    ),
    limit: int | None = typer.Option(None, "--limit", help=LIMIT_HELP),
    offset: int = typer.Option(0, "--offset", help=OFFSET_HELP),
) -> None:
    """List items: every one, the items in a category, the items with a tag, or both."""
    svc = _service(ctx)
    with _cli_errors():
        items = svc.items.list(
            category=category_id,
            recursive=recursive,
            tag=tag_id,
            enabled=STATE_FILTERS[state],
            limit=limit,
            offset=offset,
        )
    _echo_rows("Items", items)


@item_app.command("create")
def item_create(
    ctx: typer.Context,
    name: str = typer.Option(..., "--name", help="Name of the item"),
    slug: str = typer.Option("", "--slug", help="Slug, unique within its kind (by default, none)"),
    external_id: str | None = typer.Option(None, "--external-id", help=EXTERNAL_ID_HELP),
) -> None:
    """Create an item."""
    svc = _service(ctx)
    with _cli_errors():
        item = svc.items.create(name=name, slug=slug, external_id=external_id)
        typer.echo(item)


@item_app.command("update")
def item_update(
    ctx: typer.Context,
    item_id: UUID = typer.Argument(..., help="Identifier of the item to update"),
    name: str | None = typer.Option(None, "--name", help="New name"),
    slug: str | None = typer.Option(None, "--slug", help="New slug (an empty string clears it)"),
    enabled: bool | None = typer.Option(None, "--enable/--disable", help=ENABLED_HELP),
) -> None:
    """Update an item's name, slug or enabled state. An omitted option keeps the stored value."""
    if name is None and slug is None and enabled is None:
        _err("At least one of --name, --slug or --enable/--disable is required")
    svc = _service(ctx)
    with _cli_errors():
        updated = svc.items.update(item_id, name=_given(name), slug=_given(slug), enabled=_given(enabled))
        typer.echo(updated)


@item_app.command("delete")
def item_delete(
    ctx: typer.Context,
    item_id: UUID = typer.Argument(..., help="Identifier of the item to delete"),
) -> None:
    """Delete an item, and every link that names it."""
    svc = _service(ctx)
    with _cli_errors():
        svc.items.delete(item_id)
        typer.echo(f"Deleted item {item_id}")


@item_app.command("add-to-category")
def item_add_to_category(
    ctx: typer.Context,
    item_id: UUID = typer.Argument(..., help="Identifier of the item"),
    category_id: UUID = typer.Option(..., "--category-id", help="Identifier of the category"),
    sort_index: int | None = typer.Option(
        None, "--sort-index", help="Sort index within the category (by default, after the last item)"
    ),
) -> None:
    """Add an item to a category (idempotent)."""
    svc = _service(ctx)
    with _cli_errors():
        link = svc.items.add_to_category(item_id, category_id, sort_index=sort_index)
        typer.echo(f"Added item {link.item_id} to category {link.category_id} at sort index {link.sort_index}")


@item_app.command("remove-from-category")
def item_remove_from_category(
    ctx: typer.Context,
    item_id: UUID = typer.Argument(..., help="Identifier of the item"),
    category_id: UUID = typer.Option(..., "--category-id", help="Identifier of the category"),
) -> None:
    """Remove an item from one category. Its other category links stay (idempotent).

    \f
    Args:
        ctx: Typer context carrying verbose flag and config path.
        item_id: The item losing a category link.
        category_id: The category to remove it from.
    """
    svc = _service(ctx)
    with _cli_errors():
        svc.items.remove_from_category(item_id, category_id)
        typer.echo(f"Item {item_id} is not in category {category_id}")


@item_app.command("add-tag")
def item_add_tag(
    ctx: typer.Context,
    item_id: UUID = typer.Argument(..., help="Identifier of the item"),
    tag_id: UUID = typer.Option(..., "--tag-id", help="Identifier of the tag"),
) -> None:
    """Add a tag to an item (idempotent)."""
    svc = _service(ctx)
    with _cli_errors():
        svc.items.add_tag(item_id, tag_id)
        typer.echo(f"Added tag {tag_id} to item {item_id}")


@item_app.command("remove-tag")
def item_remove_tag(
    ctx: typer.Context,
    item_id: UUID = typer.Argument(..., help="Identifier of the item"),
    tag_id: UUID = typer.Option(..., "--tag-id", help="Identifier of the tag"),
) -> None:
    """Remove a tag from an item (idempotent).

    \f
    Args:
        ctx: Typer context carrying verbose flag and config path.
        item_id: The item losing the tag.
        tag_id: The tag to remove.
    """
    svc = _service(ctx)
    with _cli_errors():
        svc.items.remove_tag(item_id, tag_id)
        typer.echo(f"Item {item_id} has no tag {tag_id}")


def _parse_metadata(raw: list[str]) -> dict[str, str]:
    """Parse a list of 'KEY=VALUE' strings into a dict."""
    result: dict[str, str] = {}
    for entry in raw:
        if "=" not in entry:
            _err(f"--metadata must be KEY=VALUE, not {entry!r}")
        key, _, value = entry.partition("=")
        result[key] = value
    return result


@item_app.command("add-relation")
def item_add_relation(
    ctx: typer.Context,
    source_item_id: UUID = typer.Argument(..., help="Identifier of the source item"),
    target_item_id: UUID = typer.Argument(..., help="Identifier of the target item"),
    relation_type: str = typer.Argument(..., help="Relation type, such as related_to"),
    sort_index: int | None = typer.Option(
        None,
        "--sort-index",
        help="Sort index among the relations of the source item (by default, after the last relation)",
    ),
    metadata: list[str] | None = typer.Option(
        None,
        "--metadata",
        help="A KEY=VALUE pair (repeat the option for several; with none, a stored relation keeps its metadata)",
    ),
) -> None:
    """Create or update a directed relation between two items."""
    svc = _service(ctx)
    # With no --metadata, the member keeps the metadata of a stored relation.
    meta = UNSET if metadata is None else _parse_metadata(metadata)
    with _cli_errors():
        link = svc.items.add_relation(
            source_item_id, target_item_id, relation_type, sort_index=sort_index, metadata=meta
        )
        typer.echo(f"Added relation: {link.source_item_id} --[{link.relation_type}]--> {link.target_item_id}")


@item_app.command("remove-relation")
def item_remove_relation(
    ctx: typer.Context,
    source_item_id: UUID = typer.Argument(..., help="Identifier of the source item"),
    target_item_id: UUID = typer.Argument(..., help="Identifier of the target item"),
    relation_type: str = typer.Argument(..., help="Relation type"),
) -> None:
    """Remove a directed relation between two items (idempotent)."""
    svc = _service(ctx)
    with _cli_errors():
        svc.items.remove_relation(source_item_id, target_item_id, relation_type)
        typer.echo(f"No relation {source_item_id} --[{relation_type}]--> {target_item_id}")


@item_app.command("list-relation-links")
def item_list_relation_links(
    ctx: typer.Context,
    item_id: UUID = typer.Argument(..., help="Identifier of the item"),
    relation_types: list[str] | None = typer.Option(None, "--relation-type", help=RELATION_TYPE_HELP),
    direction: Direction = typer.Option(Direction.OUTGOING, "--direction", help=DIRECTION_HELP),
) -> None:
    """List an item's relations."""
    svc = _service(ctx)
    with _cli_errors():
        links = svc.items.list_relation_links(item_id, relation_types=relation_types, direction=direction.value)
    table = Table(title=f"Relations ({direction}) for {item_id}")
    table.add_column("Source")
    table.add_column("Type")
    table.add_column("Target")
    table.add_column("Sort")
    for lnk in links:
        table.add_row(str(lnk.source_item_id), lnk.relation_type, str(lnk.target_item_id), str(lnk.sort_index))
    Console().print(table)
    typer.echo(f"--- Total: {len(links)} ---")


@item_app.command("list-related-items")
def item_list_related_items(
    ctx: typer.Context,
    item_id: UUID = typer.Argument(..., help="Identifier of the item"),
    relation_types: list[str] | None = typer.Option(None, "--relation-type", help=RELATION_TYPE_HELP),
    direction: Direction = typer.Option(Direction.OUTGOING, "--direction", help=DIRECTION_HELP),
    state: EnabledState = typer.Option(
        EnabledState.ENABLED, "--state", help="Which related items to list: enabled, disabled or all"
    ),
) -> None:
    """List the items related to an item."""
    svc = _service(ctx)
    with _cli_errors():
        items = svc.items.list_related_items(
            item_id,
            relation_types=relation_types,
            direction=direction.value,
            enabled=STATE_FILTERS[state],
        )
    _echo_rows(f"Related items ({direction}) for {item_id}", items)


# ---------------------------------------------------------------------------
# Tag commands
# ---------------------------------------------------------------------------


@tag_app.command("list")
def tag_list(
    ctx: typer.Context,
    item_id: UUID | None = typer.Option(None, "--item-id", help="Only the tags on this item"),
) -> None:
    """List tags: every one, or the tags on an item."""
    svc = _service(ctx)
    with _cli_errors():
        tags = svc.tags.list(item=item_id)
    _echo_rows("Tags", tags)


@tag_app.command("create")
def tag_create(
    ctx: typer.Context,
    name: str = typer.Option(..., "--name", help=f"Tag name, at most {MAX_TAG_NAME_LENGTH} characters"),
) -> None:
    """Create a tag."""
    svc = _service(ctx)
    with _cli_errors():
        tag = svc.tags.create(name=name)
        typer.echo(tag)


@tag_app.command("update")
def tag_update(
    ctx: typer.Context,
    tag_id: UUID = typer.Argument(..., help="Identifier of the tag to update"),
    name: str | None = typer.Option(None, "--name", help="New name"),
) -> None:
    """Rename a tag."""
    if name is None:
        _err("--name is required")
    svc = _service(ctx)
    with _cli_errors():
        updated = svc.tags.update(tag_id, name=_given(name))
        typer.echo(updated)


@tag_app.command("delete")
def tag_delete(
    ctx: typer.Context,
    tag_id: UUID = typer.Argument(..., help="Identifier of the tag to delete"),
) -> None:
    """Delete a tag, and every link that names it."""
    svc = _service(ctx)
    with _cli_errors():
        svc.tags.delete(tag_id)
        typer.echo(f"Deleted tag {tag_id}")


# ---------------------------------------------------------------------------
# Version command
# ---------------------------------------------------------------------------


@app.command("version")
def version_cmd() -> None:
    """Print the taxomesh package version and exit."""
    typer.echo(taxomesh.__version__)


# ---------------------------------------------------------------------------
# Graph command
# ---------------------------------------------------------------------------


def _state_icon(enabled: bool) -> str:
    """The colored enabled mark drawn after a row."""
    return f"[green]{ENABLED_ICON}[/green]" if enabled else f"[red]{DISABLED_ICON}[/red]"


def _draw_graph(
    tree: Tree,
    roots: Sequence[CategoryNode],
    *,
    max_depth: int = MAX_DEPTH_UNLIMITED,
) -> list[tuple[Tree, Item]]:
    """Draw the categories reachable from ``roots`` onto ``tree``, and return each drawn item.

    Each category is a bold cyan branch, and each of its items a yellow leaf. The enabled mark
    follows both. A category deeper than ``max_depth`` is drawn without its items or children.
    ``0`` (``MAX_DEPTH_UNLIMITED``) sets no limit.

    :func:`~taxomesh.domain.paths.walk_paths` makes the descent, as it does for the HTTP
    serializer. A category that several parents share is drawn under each of them. A category that
    is already on the path being drawn is drawn with :data:`CYCLE_MARK` and its items, and its
    children are not drawn. Only a cycle in stored data produces such a category. So the drawing
    ends on any stored shape at every ``max_depth``, and no chain is too deep for it. Drawing once
    for each path is exponential in shared parents, so the drawing keeps the serializer's budget
    too.

    Args:
        tree: The Rich tree to draw onto.
        roots: The categories to draw from, in order.
        max_depth: Maximum depth to draw. ``0`` sets no limit.

    Returns:
        Each drawn item with the leaf it was drawn as, in drawing order. An item drawn under
        several paths appears once per path.

    Raises:
        typer.Exit: With code 1 and a message on stderr, if the drawing would pass
            ``MAX_EMITTED_NODES`` categories.
    """
    drawn: list[tuple[Tree, Item]] = []
    depth_limited = max_depth != MAX_DEPTH_UNLIMITED
    for emitted, visit in enumerate(walk_paths(roots, tree), 1):
        if emitted > MAX_EMITTED_NODES:
            _err(
                f"This graph would draw more than {MAX_EMITTED_NODES} categories: a category appears once for "
                "each path to it, so give a smaller --max-depth"
            )
        category = visit.node.category
        label = f"[bold cyan]{category}[/bold cyan]  {_state_icon(category.enabled)}"
        branch = visit.outer.add(f"{label}  [dim]{CYCLE_MARK}[/dim]" if visit.repeated else label)
        if depth_limited and visit.depth + 1 > max_depth:
            continue
        drawn.extend(
            (branch.add(f"[yellow]{item}[/yellow]  {_state_icon(item.enabled)}"), item) for item in visit.node.items
        )
        visit.inner = branch
    return drawn


def _draw_relations(drawn: Sequence[tuple[Tree, Item]], related: Mapping[UUID, RelatedItems]) -> None:
    """Add the related items of each drawn item under its leaf, as one dim ``[type] → name`` line each."""
    for leaf, item in drawn:
        found = related.get(item.item_id)
        if found is None:
            continue
        for relation_type in found.relation_types:
            relation_label = _markup_escape(f"[{relation_type}]")
            for target in found.list_items_by_relation_type(relation_type):
                leaf.add(f"[dim]{relation_label} → {target.name}[/dim]")


@app.command("graph")
def graph_cmd(
    ctx: typer.Context,
    show_relations: bool = typer.Option(
        True, "--show-relations/--no-show-relations", help="Draw each item's outgoing relations"
    ),
    max_depth: int = typer.Option(
        GRAPH_DEFAULT_MAX_DEPTH, "--max-depth", help="Maximum depth to draw (0 draws every level)"
    ),
    state: EnabledState = typer.Option(
        EnabledState.ENABLED,
        "--state",
        metavar="STATE",
        help="Which rows to draw: enabled, disabled or all",
    ),
) -> None:
    """Draw the category graph as a tree, from the root categories down.

    A category that several parents share is drawn under each of them. A
    category that is already on the path being drawn is marked ↻ cycle, and
    its children are not drawn. Only a cycle in stored data produces one. A
    drawing with too many categories stops with an error. The error gives the
    limit and asks for a smaller --max-depth.

    \f
    Args:
        ctx: Typer context carrying verbose flag and config path.
        show_relations: When True, draw each drawn item's outgoing relations as dim leaves. They
            are read in one batch for every item drawn.
        max_depth: Maximum depth to draw. ``0`` sets no limit.
        state: Which rows to draw: enabled only (the default), disabled only, or all. A filtered
            tree is not the whole tree with rows hidden. The graph keeps a link only when both of
            its ends pass the filter, so a disabled category under an enabled parent loses that
            link. The category stays under any parent that the filter keeps. With no such parent,
            it is not drawn. A relation is drawn when its related item passes the filter too.

    Raises:
        typer.BadParameter: If ``max_depth`` is negative: a usage error, before anything is read.
    """
    # Checked here rather than with ``min=0``, which would widen the help past 80 columns.
    if max_depth < 0:
        raise typer.BadParameter(f"{max_depth} is negative: 0 draws every level", param_hint="'--max-depth'")
    svc = _service(ctx)
    enabled = STATE_FILTERS[state]
    try:
        graph = svc.load_graph(enabled=enabled)
    except TaxomeshError as exc:
        _err(str(exc))
    if not graph.roots:
        typer.echo("No categories found. Add one with: taxomesh category create --name <name>")
        return
    tree = Tree("Taxonomy")
    drawn = _draw_graph(tree, graph.roots, max_depth=max_depth)
    if show_relations:
        try:
            related = svc.items.get_many_related_items([item for _, item in drawn], enabled=enabled)
        except TaxomeshError as exc:
            _err(str(exc))
        _draw_relations(drawn, related)
    Console().print(tree)


if __name__ == "__main__":
    app()
