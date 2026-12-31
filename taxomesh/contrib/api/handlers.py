"""The HTTP handlers: functions that each call one member of the service.

A handler takes the service, the values of the request and, where it has one, a validated request
schema. It calls one member, and returns what the member returns: rows, links or a graph snapshot.
The application does the rest of the HTTP work: it registers the routes, reads the requests and
serializes the responses.

Each handler is named ``<namespace>_<member>`` after the collection member that it calls, so
``categories_get_by_slug`` calls ``service.categories.get_by_slug``, and ``graph`` calls
``service.graph``. A handler keeps its member's contract: it returns what the member returns. From a
listing it returns a tuple, and a lookup (``*_get``, ``*_get_by_slug``, ``*_get_by_external_id``)
returns ``None`` on a miss. The consuming application turns that ``None`` into its 404.

Every handler takes its arguments in the same way. ``service`` and the **subject** of the
operation are the only positional parameters, and every other parameter is keyword-only. So two
identifiers of the same type cannot change places without an error. ``items_add_tag(service, item_id,
tag_id=...)`` fails the type check with its arguments in the other order. Two bare ``UUID``
positionals would pass it.

The subject is an entity of the collection that has the member: the item comes first in
``items_add_tag``, as in ``service.items.add_tag``. HTTP names an entity by its identifier, so the
parameters keep their ``_id`` names. The handler passes each one to the member's parameter that the
noun names.

A handler that takes a validated request names it ``body``. A search handler names it ``params``,
because a search serves a GET endpoint, which has no body.

An update handler passes on only the fields that the caller set. Its request schema says what an
omitted field, a null and ``expected_version`` mean. The handler passes each field under its own
keyword, and does not unpack a model dump. So a service parameter with another name is a type error
here, and not a ``TypeError`` at run time.
"""

from collections.abc import Sequence
from uuid import UUID

from taxomesh.application.service import TaxomeshService
from taxomesh.contrib.api.schemas import (
    AddCategoryParentRequest,
    AddItemToCategoryRequest,
    CreateCategoryRequest,
    CreateItemRequest,
    CreateTagRequest,
    SearchCategoriesRequest,
    SearchItemsRequest,
    UpdateCategoryRequest,
    UpdateItemRequest,
    UpdateTagRequest,
)
from taxomesh.domain.graph import TaxomeshGraph
from taxomesh.domain.models import Category, CategoryParentLink, Item, ItemCategoryLink, ItemTagLink, Tag
from taxomesh.domain.types import UNSET

# ---------------------------------------------------------------------------
# Categories
# ---------------------------------------------------------------------------


def categories_list(  # noqa: PLR0913
    service: TaxomeshService,
    *,
    parent_id: UUID | None = None,
    item_id: UUID | None = None,
    enabled: bool | None = True,
    limit: int | None = None,
    offset: int = 0,
) -> Sequence[Category]:
    """List categories: every one, or the children of a parent, or those that an item is in.

    Args:
        service: The service to call.
        parent_id: When given, only the children of this parent, ordered by their ``sort_index``.
        item_id: When given, only the categories that this item is in, ordered by the
            ``sort_index`` of each category link.
        enabled: ``True`` (the default) returns only the enabled categories, ``False`` only the
            disabled ones, and ``None`` all of them.
        limit: The most categories that the page holds. ``None`` (the default) is no limit.
        offset: The position of the first category of the page in the listing. ``0`` (the
            default) is the first one.

    Returns:
        The matching categories, or one page of them. With neither filter, every category,
        wherever it is. :func:`categories_list_roots` lists the top level.

    Raises:
        TaxomeshValidationError: If both ``parent_id`` and ``item_id`` are given, if ``limit`` is
            less than 1, or if ``offset`` is less than 0.
        TaxomeshCategoryNotFoundError: If ``parent_id`` names a category that is not stored.
        TaxomeshItemNotFoundError: If ``item_id`` names an item that is not stored.
        TypeError: If ``limit`` is neither an ``int`` nor ``None``, or ``offset`` not an ``int``.
            The application parses a query string first: ``limit="25"`` is the wrong type.
    """
    return service.categories.list(parent=parent_id, item=item_id, enabled=enabled, limit=limit, offset=offset)


def categories_list_roots(service: TaxomeshService, *, enabled: bool | None = True) -> Sequence[Category]:
    """List the top level: the categories that have no parent.

    Args:
        service: The service to call.
        enabled: ``True`` (the default) returns only the enabled categories, ``False`` only the
            disabled ones, and ``None`` all of them.

    Returns:
        The top-level categories, in their stored order.
    """
    return service.categories.list_roots(enabled=enabled)


def categories_get(service: TaxomeshService, category_id: UUID) -> Category | None:
    """Return the category with this identifier, or ``None``.

    Args:
        service: The service to call.
        category_id: The identifier of the category.

    Returns:
        The category row, or ``None`` when no category with this identifier is stored.
    """
    return service.categories.get(category_id)


def categories_get_by_slug(service: TaxomeshService, slug: str) -> Category | None:
    """Return the category with this slug, or ``None``.

    Args:
        service: The service to call.
        slug: The slug of the category: a text key for URLs.

    Returns:
        The category row, or ``None`` when no category has this slug. An empty slug names no
        category.
    """
    return service.categories.get_by_slug(slug)


def categories_get_by_external_id(service: TaxomeshService, external_id: str) -> Category | None:
    """Return the category with this external id, or ``None``.

    Args:
        service: The service to call.
        external_id: The external id to look up.

    Returns:
        The category row, or ``None`` when no category has this external id.
    """
    return service.categories.get_by_external_id(external_id)


def categories_create(service: TaxomeshService, *, body: CreateCategoryRequest) -> Category:
    """Create a category at the top level.

    Args:
        service: The service to call.
        body: The validated request, with ``name``, ``description``, ``slug``, ``external_id`` and
            ``metadata``.

    Returns:
        The row of the new category.

    Raises:
        TaxomeshReservedNameError: If the name is the reserved name of the implicit root.
        TaxomeshDuplicateSlugError: If the slug is not empty and another category has it.
        TaxomeshDuplicateExternalIdError: If another category already has the external id.
    """
    return service.categories.create(
        name=body.name,
        description=body.description,
        slug=body.slug,
        external_id=body.external_id,
        metadata=body.metadata,
    )


def categories_update(service: TaxomeshService, category_id: UUID, *, body: UpdateCategoryRequest) -> Category:
    """Update a category, as :class:`~taxomesh.contrib.api.schemas.UpdateCategoryRequest` describes.

    Args:
        service: The service to call.
        category_id: The identifier of the category to update.
        body: The validated request. The handler passes on only the fields that the caller set.

    Returns:
        The new row of the category.

    Raises:
        TaxomeshCategoryNotFoundError: If the category is not stored.
        TaxomeshReservedNameError: If the new name is the reserved name of the implicit root.
        TaxomeshDuplicateSlugError: If the slug is not empty and another category has it.
        TaxomeshDuplicateExternalIdError: If another category already has the external id.
        TaxomeshVersionConflictError: If ``expected_version`` is given and the stored category is
            not at it.
    """
    provided = body.model_fields_set
    return service.categories.update(
        category_id,
        name=body.name if "name" in provided else UNSET,
        description=body.description if "description" in provided else UNSET,
        slug=body.slug if "slug" in provided else UNSET,
        metadata=body.metadata if "metadata" in provided else UNSET,
        external_id=body.external_id if "external_id" in provided else UNSET,
        enabled=body.enabled if "enabled" in provided else UNSET,
        expected_version=body.expected_version,
    )


def categories_delete(service: TaxomeshService, category_id: UUID) -> None:
    """Delete a category, and every link that names it.

    Args:
        service: The service to call.
        category_id: The identifier of the category to delete.

    Raises:
        TaxomeshCategoryNotFoundError: If the category is not stored.
    """
    service.categories.delete(category_id)


def categories_add_parent(
    service: TaxomeshService,
    category_id: UUID,
    *,
    body: AddCategoryParentRequest,
) -> CategoryParentLink:
    """Add a parent to a category.

    Args:
        service: The service to call.
        category_id: The identifier of the child category.
        body: The validated request, with ``parent_id`` and ``sort_index``.

    Returns:
        The parent link.

    Raises:
        TaxomeshCategoryNotFoundError: If either category is not stored.
        TaxomeshCycleError: If the parent link would make a cycle.
    """
    return service.categories.add_parent(
        category=category_id,
        parent=body.parent_id,
        sort_index=body.sort_index,
    )


def categories_remove_parent(service: TaxomeshService, category_id: UUID, *, parent_id: UUID) -> None:
    """Remove one parent from a category. Removing a parent that it does not have does nothing.

    Args:
        service: The service to call.
        category_id: The identifier of the child category.
        parent_id: The identifier of the parent category.

    Raises:
        TaxomeshCategoryNotFoundError: If either category is not stored.
    """
    service.categories.remove_parent(category=category_id, parent=parent_id)


def categories_search(service: TaxomeshService, *, params: SearchCategoriesRequest) -> Sequence[Category]:
    """Search the categories with every parameter of ``SearchCategoriesRequest``.

    Args:
        service: The service to call.
        params: The validated search parameters.

    Returns:
        The categories in order of relevance, at most ``params.limit`` of them.

    Raises:
        TaxomeshValidationError: If ``params.limit`` is 0 or less.
        TaxomeshCategoryNotFoundError: If ``params.parent_id`` names a category that is not stored.
    """
    return service.categories.search(
        params.query,
        limit=params.limit,
        parent=params.parent_id,
        enabled=params.enabled,
        fuzzy=params.fuzzy,
    )


# ---------------------------------------------------------------------------
# Items
# ---------------------------------------------------------------------------


def items_list(  # noqa: PLR0913
    service: TaxomeshService,
    *,
    category_id: UUID | None = None,
    recursive: bool = False,
    tag_id: UUID | None = None,
    enabled: bool | None = True,
    limit: int | None = None,
    offset: int = 0,
) -> Sequence[Item]:
    """List items: every one, or those in a category, or those that have a tag, or both.

    Args:
        service: The service to call.
        category_id: When given, only the items in this category, ordered by the
            ``sort_index`` of each category link.
        recursive: With ``category_id``, also the items in the descendants of the category.
            Without ``category_id``, it has no effect.
        tag_id: When given, only the items that have this tag, ordered by name. With
            ``category_id``, the items of the category that have the tag, in the order of the
            category.
        enabled: ``True`` (the default) returns only the enabled items, ``False`` only the
            disabled ones, and ``None`` all of them.
        limit: The most items that the page holds. ``None`` (the default) is no limit.
        offset: The position of the first item of the page in the listing. ``0`` (the default) is
            the first one.

    Returns:
        The matching items, or one page of them.

    Raises:
        TaxomeshCategoryNotFoundError: If ``category_id`` names a category that is not stored.
        TaxomeshTagNotFoundError: If ``tag_id`` names a tag that is not stored.
        TaxomeshValidationError: If ``limit`` is less than 1, or ``offset`` less than 0.
        TypeError: If ``limit`` is neither an ``int`` nor ``None``, or ``offset`` not an ``int``.
            The application parses a query string first: ``limit="25"`` is the wrong type.
    """
    return service.items.list(
        category=category_id, recursive=recursive, tag=tag_id, enabled=enabled, limit=limit, offset=offset
    )


def items_get(service: TaxomeshService, item_id: UUID) -> Item | None:
    """Return the item with this identifier, or ``None``.

    Args:
        service: The service to call.
        item_id: The identifier of the item.

    Returns:
        The item row, or ``None`` when no item with this identifier is stored.
    """
    return service.items.get(item_id)


def items_get_by_slug(service: TaxomeshService, slug: str) -> Item | None:
    """Return the item with this slug, or ``None``.

    Args:
        service: The service to call.
        slug: The slug of the item: a text key for URLs.

    Returns:
        The item row, or ``None`` when no item has this slug. An empty slug names no item.
    """
    return service.items.get_by_slug(slug)


def items_get_by_external_id(service: TaxomeshService, external_id: str) -> Item | None:
    """Return the item with this external id, or ``None``.

    Args:
        service: The service to call.
        external_id: The external id to look up.

    Returns:
        The item row, or ``None`` when no item has this external id.
    """
    return service.items.get_by_external_id(external_id)


def items_create(service: TaxomeshService, *, body: CreateItemRequest) -> Item:
    """Create an item.

    Args:
        service: The service to call.
        body: The validated request, with ``name``, ``external_id``, ``slug`` and ``metadata``.

    Returns:
        The row of the new item.

    Raises:
        TaxomeshDuplicateSlugError: If the slug is not empty and another item has it.
        TaxomeshDuplicateExternalIdError: If another item already has the external id.
    """
    return service.items.create(
        name=body.name,
        external_id=body.external_id,
        slug=body.slug,
        metadata=body.metadata,
    )


def items_update(service: TaxomeshService, item_id: UUID, *, body: UpdateItemRequest) -> Item:
    """Update an item, as :class:`~taxomesh.contrib.api.schemas.UpdateItemRequest` describes.

    Args:
        service: The service to call.
        item_id: The identifier of the item to update.
        body: The validated request. The handler passes on only the fields that the caller set.

    Returns:
        The new row of the item.

    Raises:
        TaxomeshItemNotFoundError: If the item is not stored.
        TaxomeshDuplicateSlugError: If the slug is not empty and another item has it.
        TaxomeshDuplicateExternalIdError: If another item already has the external id.
        TaxomeshVersionConflictError: If ``expected_version`` is given and the stored item is not
            at it.
    """
    provided = body.model_fields_set
    return service.items.update(
        item_id,
        name=body.name if "name" in provided else UNSET,
        slug=body.slug if "slug" in provided else UNSET,
        metadata=body.metadata if "metadata" in provided else UNSET,
        external_id=body.external_id if "external_id" in provided else UNSET,
        enabled=body.enabled if "enabled" in provided else UNSET,
        expected_version=body.expected_version,
    )


def items_delete(service: TaxomeshService, item_id: UUID) -> None:
    """Delete an item, and every link that names it.

    Args:
        service: The service to call.
        item_id: The identifier of the item to delete.

    Raises:
        TaxomeshItemNotFoundError: If the item is not stored.
    """
    service.items.delete(item_id)


def items_add_to_category(
    service: TaxomeshService,
    item_id: UUID,
    *,
    body: AddItemToCategoryRequest,
) -> ItemCategoryLink:
    """Add an item to a category.

    Args:
        service: The service to call.
        item_id: The identifier of the item.
        body: The validated request, with ``category_id`` and ``sort_index``.

    Returns:
        The category link.

    Raises:
        TaxomeshItemNotFoundError: If the item is not stored.
        TaxomeshCategoryNotFoundError: If the category is not stored.
    """
    return service.items.add_to_category(
        item=item_id,
        category=body.category_id,
        sort_index=body.sort_index,
    )


def items_remove_from_category(service: TaxomeshService, item_id: UUID, *, category_id: UUID) -> None:
    """Remove an item from one category. Removing a category link that it does not have does nothing.

    Args:
        service: The service to call.
        item_id: The identifier of the item.
        category_id: The identifier of the category.

    Raises:
        TaxomeshItemNotFoundError: If the item is not stored.
        TaxomeshCategoryNotFoundError: If the category is not stored.
    """
    service.items.remove_from_category(item=item_id, category=category_id)


def items_add_tag(service: TaxomeshService, item_id: UUID, *, tag_id: UUID) -> ItemTagLink:
    """Tag an item. Tagging it again with the same tag changes nothing.

    Args:
        service: The service to call.
        item_id: The identifier of the item.
        tag_id: The identifier of the tag.

    Returns:
        The tag link.

    Raises:
        TaxomeshTagNotFoundError: If the tag is not stored.
        TaxomeshItemNotFoundError: If the item is not stored.
    """
    return service.items.add_tag(item=item_id, tag=tag_id)


def items_remove_tag(service: TaxomeshService, item_id: UUID, *, tag_id: UUID) -> None:
    """Remove a tag from an item. Removing a tag that it does not have does nothing.

    Args:
        service: The service to call.
        item_id: The identifier of the item.
        tag_id: The identifier of the tag.

    Raises:
        TaxomeshTagNotFoundError: If the tag is not stored.
        TaxomeshItemNotFoundError: If the item is not stored.
    """
    service.items.remove_tag(item=item_id, tag=tag_id)


def items_search(service: TaxomeshService, *, params: SearchItemsRequest) -> Sequence[Item]:
    """Search the items with every parameter of ``SearchItemsRequest``.

    Args:
        service: The service to call.
        params: The validated search parameters.

    Returns:
        The items in order of relevance, at most ``params.limit`` of them.

    Raises:
        TaxomeshValidationError: If ``params.limit`` is 0 or less.
        TaxomeshCategoryNotFoundError: If ``params.category_id`` names a category that is not
            stored.
    """
    return service.items.search(
        params.query,
        limit=params.limit,
        category=params.category_id,
        enabled=params.enabled,
        fuzzy=params.fuzzy,
        recursive=params.recursive,
    )


# ---------------------------------------------------------------------------
# Tags
# ---------------------------------------------------------------------------


def tags_list(service: TaxomeshService, *, item_id: UUID | None = None) -> Sequence[Tag]:
    """List tags: every one, or those that an item has.

    Args:
        service: The service to call.
        item_id: When given, only the tags of this item, ordered by name.

    Returns:
        The matching tags.

    Raises:
        TaxomeshItemNotFoundError: If ``item_id`` names an item that is not stored.
    """
    return service.tags.list(item=item_id)


def tags_get(service: TaxomeshService, tag_id: UUID) -> Tag | None:
    """Return the tag with this identifier, or ``None``.

    Args:
        service: The service to call.
        tag_id: The identifier of the tag.

    Returns:
        The tag row, or ``None`` when no tag with this identifier is stored.
    """
    return service.tags.get(tag_id)


def tags_create(service: TaxomeshService, *, body: CreateTagRequest) -> Tag:
    """Create a tag.

    Args:
        service: The service to call.
        body: The validated request, with ``name`` and ``metadata``.

    Returns:
        The row of the new tag.
    """
    return service.tags.create(name=body.name, metadata=body.metadata)


def tags_update(service: TaxomeshService, tag_id: UUID, *, body: UpdateTagRequest) -> Tag:
    """Update a tag, as :class:`~taxomesh.contrib.api.schemas.UpdateTagRequest` describes.

    Args:
        service: The service to call.
        tag_id: The identifier of the tag to update.
        body: The validated request. The handler passes on only the fields that the caller set.

    Returns:
        The new row of the tag.

    Raises:
        TaxomeshTagNotFoundError: If the tag is not stored.
    """
    provided = body.model_fields_set
    return service.tags.update(
        tag_id,
        name=body.name if "name" in provided else UNSET,
        metadata=body.metadata if "metadata" in provided else UNSET,
    )


def tags_delete(service: TaxomeshService, tag_id: UUID) -> None:
    """Delete a tag, and every link that names it.

    Args:
        service: The service to call.
        tag_id: The identifier of the tag to delete.

    Raises:
        TaxomeshTagNotFoundError: If the tag is not stored.
    """
    service.tags.delete(tag_id)


# ---------------------------------------------------------------------------
# Graph
# ---------------------------------------------------------------------------


def graph(service: TaxomeshService, *, enabled: bool | None = True) -> TaxomeshGraph:
    """Return the graph snapshot.

    Args:
        service: The service to call.
        enabled: ``True`` (the default) keeps only the enabled categories and items, ``False``
            only the disabled ones, and ``None`` all of them.

    Returns:
        The ``TaxomeshGraph``: the categories, their parent links and their items, as they were
        stored at the call.

    Note:
        A filtered graph is not the whole graph with some rows hidden. The snapshot keeps a link
        only when both of its ends pass the filter. So ``enabled=False`` drops the parent link
        between a disabled category and an enabled parent. The child stays under each parent that
        the filter keeps. With none, it is in no node's children: ``walk()`` reaches it, and
        ``roots`` does not list it.
    """
    return service.graph(enabled=enabled)
