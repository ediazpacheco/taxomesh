"""The storage port: the members that a taxomesh repository implements.

``TaxomeshRepositoryBase`` is a ``typing.Protocol``. A class that has every member below, with
compatible signatures, is a repository. It does not need to inherit from the port. The type checker
mypy checks that a class has the members of the port. ``TaxomeshService`` checks, with
``isinstance``, that the repository it is given has them.

Six more ``Protocol`` classes are optional extensions of the port. A backend implements any of them
beside the port. The port requires none, and none requires another:

- ``TaxomeshPagedRepositoryBase``, when the backend can read one page of a listing in storage.
- ``TaxomeshItemIdsRepositoryBase``, when it can order the identifiers of the items placed in many
  categories.
- ``TaxomeshBatchRepositoryBase``, when it can store many links in one write.
- ``TaxomeshLastLinkRepositoryBase``, when it can find the last item or child of a category in storage.
- ``TaxomeshCountRepositoryBase``, when it can count rows without listing them.
- ``TaxomeshCategoryNameRepositoryBase``, when it can find the categories of one name in storage.
"""

from collections.abc import Collection, Mapping, Sequence
from contextlib import AbstractContextManager
from typing import Literal, Protocol, runtime_checkable
from uuid import UUID

from taxomesh.domain.info import RepositoryInfo
from taxomesh.domain.models import (
    Category,
    CategoryParentLink,
    Item,
    ItemParentLink,
    ItemRelationLink,
    ItemTagLink,
    Tag,
)


@runtime_checkable
class TaxomeshRepositoryBase(Protocol):
    """The members that every storage backend implements: the contract of a repository.

    The names and the signatures below are the contract. Implement them in any class, with no
    inheritance. Give an instance to ``TaxomeshService`` when you build the service.

    Given an object that lacks one of them, the service raises ``TypeError``. The service checks
    with ``isinstance``, which does not see a member that ``__getattr__`` gives. So pass a class
    that forwards the port that way to ``TaxomeshRepositoryBase.register``.

    A store holds the implicit root: a ``Category`` row named ``__root__``. Its identifier can be
    any ``UUID``, because the service finds the row by its name. When the service is built over a
    store that holds no such row, it stores one. Each top-level category holds a parent link to the
    implicit root, and the service writes these links.

    A category that holds no parent link is not at the top level: ``svc.categories.roots()`` and
    ``svc.graph().roots`` leave it out, and nothing raises. So a backend that loads a store written
    without these links repairs it. It first stores the implicit root, when the store holds none.
    Then it links each category that holds no parent link to the root. The file repositories link
    them when they load a file that holds the implicit root, or in the write that stores it.
    """

    # --- Atomicity boundary ---

    def atomic(self) -> AbstractContextManager[None]:
        """Return a context manager that keeps every other block out, and groups writes as far as it can.

        Each member of the collections that writes runs its writes inside one
        ``with repository.atomic():`` block. Inside the block, the member also makes the reads that
        its writes depend on, such as:

        - the row that an update builds on,
        - the slug that a create checks,
        - the parent links that the cycle check of a new parent link reads.

        While a block is open, no other block runs on the same repository, or on a database that
        several processes share. A block that another thread opens on the same repository waits
        until this block ends. On such a database, a block that another process opens waits too. So
        no write comes between the reads of a block and its writes.

        ``DjangoRepository`` starts each block with an ``UPDATE`` of the implicit root's row, which
        the database makes the next block wait for. The file repositories hold their lock for the
        block. A backend that one thread at a time uses may do nothing, as
        ``contextlib.nullcontext()`` does.

        What the block guarantees for a failure depends on the backend:

        - **A backend with transactions**, such as ``DjangoRepository``, must roll back the whole
          block. If the body raises, the backend rolls back every write in the block. That
          includes the inner blocks that the backend's own writes open (Django savepoints). The
          data is then as it was before the block.
        - **A backend without transactions**, such as ``JsonRepository``, ``YamlRepository`` or
          one in memory, does **not roll back**. When the block succeeds, the writes are the same
          as without the block. After a failure in the block, the writes made before the failure
          stay.

        Entering the block may wait for another block, and raises only ``TaxomeshRepositoryError``,
        when storage fails. On a normal exit, the writes are durable as the backend's writes always
        are. On an exit by an exception, the context manager must propagate the exception, and a
        backend with transactions also rolls back.

        Returns:
            A context manager for ``with repo.atomic():``, which yields ``None``.
        """
        ...

    @property
    def in_transaction(self) -> bool:
        """Whether a transaction of this store is open on the calling thread, as ``sqlite3.Connection.in_transaction``.

        A read inside a transaction sees the transaction's own writes before they commit, and a
        rollback undoes them. So while this is ``True``, the service does not cache such a read,
        and does not answer a read from its cache. The transaction may be the caller's or one that
        the backend opens for ``atomic()``.

        - A backend with transactions answers for the calling thread's connection.
          ``DjangoRepository`` answers ``True`` inside an ``atomic`` block of its database alias,
          and while autocommit is off.
        - A backend without transactions, such as ``JsonRepository``, ``YamlRepository`` or one in
          memory, answers ``False``, inside its ``atomic()`` too.

        Reading it never raises, and opens no connection.

        Returns:
            ``True`` while a transaction of this store is open on the calling thread.
        """
        ...

    # --- Category ---

    def save_category(self, category: Category, *, expected_version: int | None = None) -> Category:
        """Store a category row: insert it, or replace the stored row with its identifier.

        The given row does not change. The repository assigns the ``version`` of the stored row.
        An update stores the version of the row that it replaces, plus one, whatever version the
        given row has. With ``expected_version``, the save is a conditional update. The comparison
        and the write are one atomic step, so two writers that hold the same version cannot both
        succeed.

        Args:
            category: The category row to store.
            expected_version: The version that the stored row must be at, or ``None`` (the
                default) for no comparison. A row that is not stored is at no version.

        Returns:
            The row as stored, with the version that the repository assigned.

        Raises:
            TaxomeshVersionConflictError: If ``expected_version`` is given and the stored row is
                not at it, or no row is stored. Nothing is written.
            TaxomeshExternalIdConflictError: If ``category.external_id`` is not ``None`` and
                another category already has it.
            TaxomeshRepositoryError: On storage failure. Nothing is written.
        """
        ...

    def find_category(self, category_id: UUID) -> Category | None:
        """Return the category with this identifier, or ``None``.

        Args:
            category_id: The identifier of the category.

        Returns:
            The category row, or ``None`` when no category with this identifier is stored.

        Raises:
            TaxomeshRepositoryError: On storage failure.
        """
        ...

    def list_categories(self, *, enabled: bool | None = True) -> Sequence[Category]:
        """Return the stored categories, ordered by name and then by identifier.

        The order is ascending by ``name``. Two categories with the same name are in ascending
        order of ``category_id``, so the order is always the same. ``Category`` has no
        ``sort_index`` field of its own, so a listing of every category is ordered by ``name``.

        Args:
            enabled: ``True`` (the default) returns only the enabled categories, ``False`` only the
                disabled ones, and ``None`` all of them.

        Returns:
            The matching categories, ordered by ``(name ASC, category_id ASC)``. Empty when none
            match.

        Raises:
            TaxomeshRepositoryError: On storage failure.
        """
        ...

    def delete_category(self, category_id: UUID) -> bool:
        """Delete a category and every link that names it, in one write.

        The links deleted with it are its parent links, as child and as parent, and its item
        placements. No stored link names the category afterwards.

        Args:
            category_id: The identifier of the category to delete.

        Returns:
            ``True`` if the repository found and deleted the category. ``False`` if the category
            was not stored.

        Raises:
            TaxomeshRepositoryError: On storage failure. Nothing is written.
        """
        ...

    # --- Item ---

    def save_item(self, item: Item, *, expected_version: int | None = None) -> Item:
        """Store an item row: insert it, or replace the stored row with its identifier.

        The given row does not change. The repository assigns the ``version`` of the stored row.
        An update stores the version of the row that it replaces, plus one, whatever version the
        given row has. With ``expected_version``, the save is a conditional update. The comparison
        and the write are one atomic step, so two writers that hold the same version cannot both
        succeed.

        Args:
            item: The item row to store.
            expected_version: The version that the stored row must be at, or ``None`` (the
                default) for no comparison. A row that is not stored is at no version.

        Returns:
            The row as stored, with the version that the repository assigned.

        Raises:
            TaxomeshVersionConflictError: If ``expected_version`` is given and the stored row is
                not at it, or no row is stored. Nothing is written.
            TaxomeshExternalIdConflictError: If ``item.external_id`` is not ``None`` and another
                item already has it.
            TaxomeshRepositoryError: On storage failure. Nothing is written.
        """
        ...

    def find_item(self, item_id: UUID) -> Item | None:
        """Return the item with this identifier, or ``None``.

        Args:
            item_id: The identifier of the item.

        Returns:
            The item row, or ``None`` when no item with this identifier is stored.

        Raises:
            TaxomeshRepositoryError: On storage failure.
        """
        ...

    def list_items(self, *, enabled: bool | None = True) -> Sequence[Item]:
        """Return the stored items, ordered by name and then by identifier.

        The order is ascending by ``name``. Two items with the same name are in ascending order
        of ``item_id``, so the order is always the same. ``Item`` has no ``sort_index`` field of its
        own, so a listing of every item is ordered by ``name``.

        Args:
            enabled: ``True`` (the default) returns only the enabled items, ``False`` only the
                disabled ones, and ``None`` all of them.

        Returns:
            The matching items, ordered by ``(name ASC, item_id ASC)``. Empty when none match.

        Raises:
            TaxomeshRepositoryError: On storage failure.
        """
        ...

    def delete_item(self, item_id: UUID) -> bool:
        """Delete an item and every link that names it, in one write.

        The links deleted with it are its placements, its tag links and its relation links at
        either end. No stored link names the item afterwards.

        Args:
            item_id: The identifier of the item to delete.

        Returns:
            ``True`` if the repository found and deleted the item. ``False`` if the item
            was not stored.

        Raises:
            TaxomeshRepositoryError: On storage failure. Nothing is written.
        """
        ...

    # --- Tag ---

    def save_tag(self, tag: Tag) -> None:
        """Store a tag row: insert it, or replace the stored row with its identifier.

        Args:
            tag: The tag row to store.

        Raises:
            TaxomeshRepositoryError: On storage failure. Nothing is written.
        """
        ...

    def find_tag(self, tag_id: UUID) -> Tag | None:
        """Return the tag with this identifier, or ``None``.

        Args:
            tag_id: The identifier of the tag.

        Returns:
            The tag row, or ``None`` when no tag with this identifier is stored.

        Raises:
            TaxomeshRepositoryError: On storage failure.
        """
        ...

    def list_tags(self) -> Sequence[Tag]:
        """Return every stored tag.

        Returns:
            Every tag row. Empty when no tag is stored.

        Raises:
            TaxomeshRepositoryError: On storage failure.
        """
        ...

    def map_tags_by_id(self, tag_ids: Collection[UUID]) -> Mapping[UUID, Tag]:
        """Return the tags whose ``tag_id`` is in ``tag_ids``.

        A tag has no ``enabled`` field, so this member takes no ``enabled`` filter.

        Args:
            tag_ids: The identifiers of the tags to look up. An empty collection returns an empty
                mapping.

        Returns:
            A mapping from the identifier of each stored tag to its row. The mapping leaves out an
            identifier that names no stored tag, and the member raises no error.

        Raises:
            TaxomeshRepositoryError: On storage failure.
        """
        ...

    # --- Tag ↔ Item association ---

    def add_item_tag_link(self, item_id: UUID, tag_id: UUID) -> None:
        """Store a tag link: the tag on the item. Nothing changes when the link is already stored.

        Args:
            item_id: The identifier of the item.
            tag_id: The identifier of the tag.

        Raises:
            TaxomeshRepositoryError: On storage failure. Nothing is written.
        """
        ...

    def delete_item_tag_link(self, item_id: UUID, tag_id: UUID) -> bool:
        """Delete the tag link of this tag on this item.

        Args:
            item_id: The identifier of the item.
            tag_id: The identifier of the tag.

        Returns:
            ``True`` if the repository found and deleted the link. ``False`` if the link
            was not stored.

        Raises:
            TaxomeshRepositoryError: On storage failure. Nothing is written.
        """
        ...

    def list_item_tag_links(
        self,
        *,
        item_ids: Collection[UUID] | None = None,
        tag_ids: Collection[UUID] | None = None,
    ) -> Sequence[ItemTagLink]:
        """Return the stored tag links, filtered by either end when a filter is given.

        The order is ``(item_id ASC, tag_id ASC)``. A tag link has no sort index, so its two
        identifiers are the whole order. Every combination of filters keeps this order.

        Args:
            item_ids: When given, the repository returns only the links whose ``item_id`` is in
                it. An **empty** collection returns ``[]``: it is **not** "no filter". ``None`` (the
                default) applies no item filter.
            tag_ids: When given, the repository returns only the links whose ``tag_id`` is in it.
                An **empty** collection returns ``[]``: it is **not** "no filter". ``None`` (the
                default) applies no tag filter. When both filters are given, a link must match
                both.

        Returns:
            The matching links, ordered by ``(item_id ASC, tag_id ASC)``. Empty when none match.
            With both filters ``None``, every stored link.

        Raises:
            TaxomeshRepositoryError: On storage failure.
        """
        ...

    # --- Category parent links ---

    def save_category_parent_link(self, link: CategoryParentLink) -> None:
        """Store a parent link: insert it, or update the stored one.

        When a link with the same ``(category_id, parent_category_id)`` is stored, the repository
        updates its ``sort_index``. The repository creates no second link.

        Args:
            link: The parent link to store.

        Raises:
            TaxomeshRepositoryError: On storage failure. Nothing is written.
        """
        ...

    def list_category_parent_links(
        self,
        *,
        category_ids: Collection[UUID] | None = None,
        parent_category_ids: Collection[UUID] | None = None,
    ) -> Sequence[CategoryParentLink]:
        """Return the stored parent links, filtered by either end when a filter is given.

        The order is ``(parent_category_id ASC, sort_index ASC, category_id ASC)``. So the children
        of one parent are together, in the order of their ``sort_index``. Two links with the same
        parent and ``sort_index`` are in the order of ``category_id``. Every combination of filters
        keeps this order.

        Args:
            category_ids: When given, the repository returns only the links whose ``category_id``
                is in it. An **empty** collection returns ``[]``: it is **not** "no filter".
                ``None`` (the default) applies no child filter.
            parent_category_ids: When given, the repository returns only the links whose
                ``parent_category_id`` is in it. An **empty** collection returns ``[]``: it is
                **not** "no filter". ``None`` (the default) applies no parent filter. When both
                filters are given, a link must match both.

        Returns:
            The matching links, ordered by ``(parent_category_id ASC, sort_index ASC,
            category_id ASC)``. Empty when none match. With both filters ``None``, every stored
            link.

        Raises:
            TaxomeshRepositoryError: On storage failure.
        """
        ...

    # --- Tag delete ---

    def delete_tag(self, tag_id: UUID) -> bool:
        """Delete a tag and every link that names it, in one write.

        The links deleted with it are its tag links. No stored link names the tag afterwards.

        Args:
            tag_id: The identifier of the tag to delete.

        Returns:
            ``True`` if the repository found and deleted the tag. ``False`` if the tag
            was not stored.

        Raises:
            TaxomeshRepositoryError: On storage failure. Nothing is written.
        """
        ...

    # --- Item → Category placement ---

    def save_item_parent_link(self, link: ItemParentLink) -> None:
        """Store a placement: insert it, or update the stored one.

        When a placement with the same ``(item_id, category_id)`` is stored, the repository
        updates its ``sort_index``. The repository creates no second placement.

        Args:
            link: The placement to store.

        Raises:
            TaxomeshRepositoryError: On storage failure. Nothing is written.
        """
        ...

    def list_item_parent_links(
        self,
        *,
        item_ids: Collection[UUID] | None = None,
        category_ids: Collection[UUID] | None = None,
    ) -> Sequence[ItemParentLink]:
        """Return the stored placements, filtered by either end when a filter is given.

        The order is ``(category_id ASC, sort_index ASC, item_id ASC)``. So the items of one
        category are together, in the order of their ``sort_index``. Two placements with the same
        category and ``sort_index`` are in the order of ``item_id``. Every combination of filters
        keeps this order.

        Args:
            item_ids: When given, the repository returns only the placements whose ``item_id`` is
                in it. An **empty** collection returns ``[]``: it is **not** "no filter". ``None``
                (the default) applies no item filter.
            category_ids: When given, the repository returns only the placements whose
                ``category_id`` is in it. An **empty** collection returns ``[]``: it is **not** "no
                filter". ``None`` (the default) applies no category filter. When both filters are
                given, a placement must match both.

        Returns:
            The matching placements, ordered by ``(category_id ASC, sort_index ASC, item_id ASC)``.
            Empty when none match. With both filters ``None``, every stored placement.

        Raises:
            TaxomeshRepositoryError: On storage failure.
        """
        ...

    # --- External-ID lookup ---

    def find_item_by_external_id(self, external_id: str) -> Item | None:
        """Return the item with the given external id, or ``None``.

        Args:
            external_id: The external id to look up, in its stored form: a ``str``, never ``None``.

        Returns:
            The item row, or ``None`` when no item has this external id.

        Raises:
            TaxomeshRepositoryError: On storage failure.
        """
        ...

    def find_category_by_external_id(self, external_id: str) -> Category | None:
        """Return the category with the given external id, or ``None``.

        Args:
            external_id: The external id to look up, in its stored form: a ``str``, never ``None``.

        Returns:
            The category row, or ``None`` when no category has this external id. The repository
            does not leave out the implicit root: the caller does.

        Raises:
            TaxomeshRepositoryError: On storage failure.
        """

    def map_items_by_id(
        self,
        item_ids: Collection[UUID],
        *,
        enabled: bool | None = None,
    ) -> Mapping[UUID, Item]:
        """Return the items whose ``item_id`` is in ``item_ids``.

        The caller, such as ``TaxomeshService``, removes the duplicates before the call. The
        repository must not change the input further.

        Args:
            item_ids: The identifiers of the items to look up, with no duplicates. An empty
                collection returns an empty mapping.
            enabled: ``True`` returns only the enabled items, ``False`` only the disabled ones, and
                ``None`` (the default) every matching item.

        Returns:
            A mapping from the identifier of each stored item to its row. The mapping leaves out
            an identifier that names no stored item, and the member raises no error.

        Raises:
            TaxomeshRepositoryError: On storage failure.
        """
        ...

    def map_categories_by_id(
        self,
        category_ids: Collection[UUID],
        *,
        enabled: bool | None = None,
    ) -> Mapping[UUID, Category]:
        """Return the categories whose ``category_id`` is in ``category_ids``.

        The caller, such as ``TaxomeshService``, removes the duplicates before the call. The
        repository must not change the input further.

        Args:
            category_ids: The identifiers of the categories to look up, with no duplicates. An
                empty collection returns an empty mapping, and the repository does not read
                storage.
            enabled: ``True`` returns only the enabled categories, ``False`` only the disabled
                ones, and ``None`` (the default) every matching category.

        Returns:
            A mapping from the identifier of each stored category to its row. The mapping leaves
            out an identifier that names no stored category, and the member raises no error.

        Raises:
            TaxomeshRepositoryError: On storage failure.
        """
        ...

    def map_items_by_external_id(
        self,
        external_ids: Collection[str],
        *,
        enabled: bool | None = None,
    ) -> Mapping[str, Item]:
        """Return the items whose ``external_id`` is in ``external_ids``.

        The caller, such as ``TaxomeshService``, converts each value to its stored form with the
        one rule that writes use, and removes the duplicates. The repository must not change the
        input further: a value matches a row only as written. Surrounding whitespace counts, and the
        empty string is a value like any other.

        Args:
            external_ids: The external ids to look up, in stored form, with no duplicates.
            enabled: ``True`` returns only the enabled items, ``False`` only the disabled ones, and
                ``None`` (the default) every matching item.

        Returns:
            A mapping from the external id of each stored item to its row. The mapping leaves out
            an external id that no stored item has, and the member raises no error.

        Raises:
            TaxomeshRepositoryError: On storage failure.
        """
        ...

    def map_item_ids_by_external_id(
        self,
        external_ids: Collection[str],
        *,
        enabled: bool | None = None,
    ) -> Mapping[str, UUID]:
        """Return the identifier of each item whose ``external_id`` is in ``external_ids``.

        The caller, such as ``TaxomeshService``, converts each value to its stored form with the
        one rule that writes use, and removes the duplicates. The repository must not change the
        input further: a value matches a row only as written. Surrounding whitespace counts, and the
        empty string is a value like any other.

        The member builds no row, so a caller can read the identifiers of many keys and then the
        rows of a few of them. The mapping promises no order.

        Args:
            external_ids: The external ids to look up, in stored form, with no duplicates. An empty
                collection returns an empty mapping.
            enabled: ``True`` returns only the enabled items, ``False`` only the disabled ones, and
                ``None`` (the default) every matching item.

        Returns:
            A mapping from the external id of each stored item to its ``item_id``. The mapping
            leaves out an external id that no stored item has, and the member raises no error.

        Raises:
            TaxomeshRepositoryError: On storage failure.
        """
        ...

    def map_categories_by_external_id(
        self,
        external_ids: Collection[str],
        *,
        enabled: bool | None = None,
    ) -> Mapping[str, Category]:
        """Return the categories whose ``external_id`` is in ``external_ids``.

        The caller, such as ``TaxomeshService``, converts each value to its stored form with the
        one rule that writes use, and removes the duplicates. The repository must not change the
        input further: a value matches a row only as written. Surrounding whitespace counts, and the
        empty string is a value like any other.

        The service leaves out the implicit root, and the repository does not: the repository
        returns the implicit root too when its external id matches.

        Args:
            external_ids: The external ids to look up, in stored form, with no duplicates.
            enabled: ``True`` returns only the enabled categories, ``False`` only the disabled
                ones, and ``None`` (the default) every matching category.

        Returns:
            A mapping from the external id of each stored category to its row. The mapping leaves
            out an external id that no stored category has, and the member raises no error.

        Raises:
            TaxomeshRepositoryError: On storage failure.
        """
        ...

    def map_category_ids_by_external_id(
        self,
        external_ids: Collection[str],
        *,
        enabled: bool | None = None,
    ) -> Mapping[str, UUID]:
        """Return the identifier of each category whose ``external_id`` is in ``external_ids``.

        The caller, such as ``TaxomeshService``, converts each value to its stored form with the
        one rule that writes use, and removes the duplicates. The repository must not change the
        input further: a value matches a row only as written. Surrounding whitespace counts, and the
        empty string is a value like any other.

        The member builds no row, so a caller can read the identifiers of many keys and then the
        rows of a few of them. The mapping promises no order.

        The service leaves out the implicit root, and the repository does not: the repository
        returns the identifier of the implicit root too when its external id matches.

        Args:
            external_ids: The external ids to look up, in stored form, with no duplicates. An empty
                collection returns an empty mapping.
            enabled: ``True`` returns only the enabled categories, ``False`` only the disabled ones, and
                ``None`` (the default) every matching category.

        Returns:
            A mapping from the external id of each stored category to its ``category_id``. The mapping
            leaves out an external id that no stored category has, and the member raises no error.

        Raises:
            TaxomeshRepositoryError: On storage failure.
        """
        ...

    def find_item_by_slug(self, slug: str) -> Item | None:
        """Return the item with the given non-empty slug, or ``None``.

        Args:
            slug: A non-empty slug string to look up.

        Returns:
            The item row, or ``None`` when no item has this slug.

        Raises:
            TaxomeshRepositoryError: On storage failure.
        """
        ...

    def find_category_by_slug(self, slug: str) -> Category | None:
        """Return the category with the given non-empty slug, or ``None``.

        Args:
            slug: A non-empty slug string to look up.

        Returns:
            The category row, or ``None`` when no category has this slug.

        Raises:
            TaxomeshRepositoryError: On storage failure.
        """
        ...

    # --- Configuration introspection ---

    @property
    def config_summary(self) -> str:
        """Text, for a person to read, that describes the configuration of this repository.

        An implementation must keep this contract:

        - The text is not empty.
        - Reading it never raises.
        - The text contains no password, credential or other secret: the implementation removes
          or masks each sensitive value.

        Returns:
            A description of the configuration of the repository, not empty, for a person to read.
            Examples are the path of the storage file, a connection string without its secrets, and
            the name of a data source.
        """
        ...

    def describe(self) -> RepositoryInfo:
        """Return what this repository reports about itself.

        Returns:
            A :class:`RepositoryInfo` that names the class of the repository, its storage path if
            it has one, and the facts that only its backend has. This member must never raise.
        """
        ...

    def delete_category_parent_link(self, category_id: UUID, parent_category_id: UUID) -> bool:
        """Delete the parent link of this category under this parent.

        Args:
            category_id: The identifier of the child category.
            parent_category_id: The identifier of the parent category.

        Returns:
            ``True`` if the repository found and deleted the link. ``False`` if the link
            was not stored.

        Raises:
            TaxomeshRepositoryError: On storage failure. Nothing is written.
        """
        ...

    def delete_item_parent_link(self, item_id: UUID, category_id: UUID) -> bool:
        """Delete the placement of this item in this category.

        Args:
            item_id: The identifier of the item.
            category_id: The identifier of the category.

        Returns:
            ``True`` if the repository found and deleted the placement. ``False`` if the placement
            was not stored.

        Raises:
            TaxomeshRepositoryError: On storage failure. Nothing is written.
        """
        ...

    # --- Item relation links ---

    def save_item_relation_link(self, link: ItemRelationLink) -> None:
        """Store a relation: insert it, or update the stored one.

        When a relation with the same ``(source_item_id, target_item_id, relation_type)`` is
        stored, the repository updates its ``sort_index`` and ``metadata``. The repository creates
        no second relation.

        Args:
            link: The relation to store.

        Raises:
            TaxomeshRepositoryError: On storage failure. Nothing is written.
        """
        ...

    def list_item_relation_links(
        self,
        item_id: UUID,
        *,
        relation_types: Collection[str] | None = None,
        direction: Literal["outgoing", "incoming", "both"] = "outgoing",
    ) -> Sequence[ItemRelationLink]:
        """Return the relations of one item, ordered by sort index.

        The order is ``(sort_index ASC, source_item_id ASC, target_item_id ASC)``. The filters
        apply before the sort.

        Args:
            item_id: The identifier of the item.
            relation_types: The relation types to keep, already stripped and in lowercase, as
                :meth:`list_item_relation_links_batch` takes them. ``None`` or an empty collection
                is no filter.
            direction: ``"outgoing"`` returns the links whose ``source_item_id`` is ``item_id``.
                ``"incoming"`` returns the links whose ``target_item_id`` is ``item_id``.
                ``"both"`` returns the links whose source *or* target is ``item_id``, each link at
                most once.

        Returns:
            The matching relations, ordered by ``(sort_index ASC, source_item_id ASC,
            target_item_id ASC)``. Empty when none match.

        Raises:
            TypeError: If ``relation_types`` is a ``str``: one type goes in a list.
            TaxomeshRepositoryError: On storage failure.
        """
        ...

    def list_item_relation_links_batch(
        self,
        item_ids: Collection[UUID],
        *,
        relation_types: Collection[str] | None = None,
        direction: Literal["outgoing", "incoming", "both"] = "outgoing",
    ) -> Sequence[ItemRelationLink]:
        """Return the relations of many items, by direction.

        One call replaces a loop of :meth:`list_item_relation_links` calls, one for each item: the
        N+1 query pattern. The repository reads every given item in one query, whatever the
        *direction*: ``"both"`` also uses one ``source OR target`` query, and not two. The storage
        may limit the number of parameters in one query. The repository may then cut ``item_ids``
        into parts that fit, and read each part in one such query, as ``DjangoRepository`` does.

        What each direction selects, and its fixed order:

        - ``"outgoing"``: links where ``source_item_id`` is in *item_ids*,
          ordered by ``(source_item_id, relation_type, sort_index, target_item_id)``.
        - ``"incoming"``: links where ``target_item_id`` is in *item_ids*,
          ordered by ``(target_item_id, relation_type, sort_index, source_item_id)``.
        - ``"both"``: links where *item_ids* contains the source **or** the
          target, ordered by ``(sort_index, source_item_id, target_item_id)``.

        Args:
            item_ids: The identifiers of the items. An empty collection returns ``[]`` at once,
                and the repository does not read storage.
            relation_types: The relation types to keep. ``None`` or ``[]`` is no filter: the
                repository returns every type.
            direction: The end of the link that the given items are matched on.

        Returns:
            The matching :class:`~taxomesh.domain.models.ItemRelationLink` relations, in the fixed
            order above. Empty when *item_ids* is empty or no link matches.

        Example::

            # links: item_a --(related_to)--> item_b
            #        item_c --(related_to)--> item_b

            links = repo.list_item_relation_links_batch(
                [item_b_id],
                direction="incoming",
                relation_types=["related_to"],
            )
            # → [
            #     ItemRelationLink(source=item_a_id, target=item_b_id, relation_type="related_to"),
            #     ItemRelationLink(source=item_c_id, target=item_b_id, relation_type="related_to"),
            #   ]

        Raises:
            TypeError: If ``relation_types`` is a ``str``: one type goes in a list.
            TaxomeshRepositoryError: On storage failure.
        """
        ...

    def delete_item_relation_link(
        self,
        source_item_id: UUID,
        target_item_id: UUID,
        relation_type: str,
    ) -> bool:
        """Delete the one relation that these three values name.

        Args:
            source_item_id: The identifier of the source item.
            target_item_id: The identifier of the target item.
            relation_type: The relation type exactly as stored: stripped and in lowercase.

        Returns:
            ``True`` if the repository found and deleted the relation. ``False`` if the relation
            was not stored.

        Raises:
            TaxomeshRepositoryError: On storage failure. Nothing is written.
        """
        ...


@runtime_checkable
class TaxomeshPagedRepositoryBase(Protocol):
    """The optional members that read one page of a listing in storage.

    A backend may implement this extension beside ``TaxomeshRepositoryBase``. The port does not
    require it, and no member of the port changes for it. ``DjangoRepository`` implements it.

    The service checks the repository with ``isinstance`` once, when it builds its collections. It
    calls a member below only for a call that gives a page, ``limit`` or ``offset``, and only for a
    listing whose order comes from storage. The recursive item listing and the item listing filtered
    by a tag alone have an order that the service makes, so the service never calls a member for
    them. A page of the recursive listing uses ``TaxomeshItemIdsRepositoryBase`` when the repository
    has it. For every other page that no extension serves, the service reads the full listing and
    slices it.

    The service checks that each filter names a stored entity before the call. It passes only an
    ``offset`` that is an ``int`` of at least 0, and a ``limit`` that is ``None`` or an ``int`` of at
    least 1.

    The service checks with ``isinstance``, which does not see a member that ``__getattr__`` gives.
    So pass a class that forwards these members that way to ``TaxomeshPagedRepositoryBase.register``.
    """

    def list_items_page(
        self,
        *,
        category_id: UUID | None = None,
        tag_id: UUID | None = None,
        enabled: bool | None = True,
        offset: int = 0,
        limit: int | None = None,
    ) -> Sequence[Item]:
        """Return one page of the stored items: the filters and ``enabled`` first, then the order, then the cut.

        The rows and their order depend on the filters:

        - With no filter, the rows of ``list_items(enabled=enabled)``, ordered by
          ``(name ASC, item_id ASC)``.
        - With ``tag_id`` alone, the same rows and order, keeping only the items that have the tag.
        - With ``category_id``, the items placed in that category that ``enabled`` keeps, ordered by
          the ``(sort_index ASC, item_id ASC)`` of their placements. With ``tag_id`` too, only the
          items that have the tag.

        Then the member cuts the rows: ``rows[offset:offset + limit]``, or ``rows[offset:]`` when
        ``limit`` is ``None``. An item comes at most once.

        Args:
            category_id: When given, only the items placed in this category.
            tag_id: When given, only the items that have this tag.
            enabled: ``True`` (the default) returns only the enabled items, ``False`` only the
                disabled ones, and ``None`` all of them.
            offset: The position of the first row of the page. Any ``int`` from 0 is accepted. A
                page that starts at or after the end is empty, also for a value larger than any
                store holds.
            limit: The most rows that the page holds. ``None`` (the default) is no limit.

        Returns:
            The items of the page, in order. Empty when the page starts at or after the end, or when
            a filter names no stored entity.

        Raises:
            TaxomeshRepositoryError: On storage failure.
        """
        ...

    def list_categories_page(
        self,
        *,
        parent_category_id: UUID | None = None,
        item_id: UUID | None = None,
        enabled: bool | None = True,
        offset: int = 0,
        limit: int | None = None,
    ) -> Sequence[Category]:
        """Return one page of the stored categories: the filter and ``enabled`` first, then the order, then the cut.

        The rows and their order depend on the filter:

        - With no filter, the rows of ``list_categories(enabled=enabled)``, ordered by
          ``(name ASC, category_id ASC)``.
        - With ``parent_category_id``, the children of that parent that ``enabled`` keeps, ordered
          by the ``(sort_index ASC, category_id ASC)`` of their parent links.
        - With ``item_id``, the categories that the item is placed in that ``enabled`` keeps,
          ordered by the ``(sort_index ASC, category_id ASC)`` of its placements.

        The implicit root is never in a page and never takes a position. It is the ``Category`` named
        ``__root__`` that holds no parent link: every other category holds one. Leave it out by both,
        not by the name alone. Under a collation that ignores case, the name of a valid category,
        ``__ROOT__``, matches the root's name too. Then the member cuts the rows: ``rows[offset:offset + limit]``, or
        ``rows[offset:]`` when ``limit`` is ``None``. A category comes at most once.

        The service never passes both filters. A backend may raise ``ValueError`` for that call.

        Args:
            parent_category_id: When given, only the children of this parent.
            item_id: When given, only the categories that this item is placed in.
            enabled: ``True`` (the default) returns only the enabled categories, ``False`` only the
                disabled ones, and ``None`` all of them.
            offset: The position of the first row of the page. Any ``int`` from 0 is accepted. A
                page that starts at or after the end is empty, also for a value larger than any
                store holds.
            limit: The most rows that the page holds. ``None`` (the default) is no limit.

        Returns:
            The categories of the page, in order. Empty when the page starts at or after the end, or
            when the filter names no stored entity.

        Raises:
            TaxomeshRepositoryError: On storage failure.
        """
        ...


@runtime_checkable
class TaxomeshItemIdsRepositoryBase(Protocol):
    """The optional member that orders the identifiers of the items placed in several categories.

    A backend may implement this extension beside ``TaxomeshRepositoryBase``, with or without
    ``TaxomeshPagedRepositoryBase``. ``DjangoRepository`` implements it.

    The service checks the repository with ``isinstance`` once, when it builds its item collection.
    It calls the member only for a page, ``limit`` or ``offset``, of the recursive item listing, and
    for the count of that listing. The service walks the category graph and gives the member the
    categories in walk order. For a page, it cuts the answer and reads the rows of that page. For a
    count, it takes the length of the answer. On a backend without this extension, the service reads
    the full listing.

    The service checks with ``isinstance``, which does not see a member that ``__getattr__`` gives.
    So pass a class that forwards the member that way to ``TaxomeshItemIdsRepositoryBase.register``.
    """

    def list_placed_item_ids(self, category_ids: Sequence[UUID], *, enabled: bool | None = True) -> Sequence[UUID]:
        """Return the identifiers of the items placed in these categories, each item once.

        The order is the order of ``category_ids``, then the ``(sort_index ASC, item_id ASC)`` of the
        placements in each category. An item placed in several of the categories takes the position
        of its first placement in that order.

        Args:
            category_ids: The identifiers of the categories, in order. A category given twice counts
                at its first position. An empty sequence returns no identifier: it is not "no filter".
            enabled: ``True`` (the default) keeps only the enabled items, ``False`` only the disabled
                ones, and ``None`` all of them.

        Returns:
            The identifiers, in order. A category that is not stored adds none.

        Raises:
            TaxomeshRepositoryError: On storage failure.
        """
        ...


@runtime_checkable
class TaxomeshBatchRepositoryBase(Protocol):
    """The optional members that store many links in one write.

    A backend may implement this extension beside ``TaxomeshRepositoryBase``. The port does not
    require it, and no member of the port changes for it. ``YamlRepository``, ``JsonRepository`` and
    ``DjangoRepository`` implement it.

    The service checks the repository with ``isinstance`` once, when it builds its collections. The
    ``reorder`` and ``move`` members of ``svc.items`` and ``svc.categories`` then give a member below,
    in one call inside their ``atomic()`` block, every link that they order. They make no call when
    there is no link to store. On a backend without this extension, they store the links one at a
    time, with ``save_item_parent_link`` or ``save_category_parent_link``.

    The service checks with ``isinstance``, which does not see a member that ``__getattr__`` gives.
    So pass a class that forwards these members that way to ``TaxomeshBatchRepositoryBase.register``.
    """

    def save_item_parent_links(self, links: Collection[ItemParentLink]) -> None:
        """Store each placement as ``save_item_parent_link`` does, all in one write.

        The repository inserts a placement that is not stored, and updates the ``sort_index`` of one
        that is. Of two placements with the same ``(item_id, category_id)``, it stores the last. It
        changes no other placement.

        Args:
            links: The placements to store. When it is empty, the repository writes nothing.

        Raises:
            TaxomeshRepositoryError: On storage failure. Nothing is written.
        """
        ...

    def save_category_parent_links(self, links: Collection[CategoryParentLink]) -> None:
        """Store each parent link as ``save_category_parent_link`` does, all in one write.

        The repository inserts a link that is not stored, and updates the ``sort_index`` of one that
        is. Of two links with the same ``(category_id, parent_category_id)``, it stores the last. It
        changes no other link.

        Args:
            links: The parent links to store. When it is empty, the repository writes nothing.

        Raises:
            TaxomeshRepositoryError: On storage failure. Nothing is written.
        """
        ...


@runtime_checkable
class TaxomeshLastLinkRepositoryBase(Protocol):
    """The optional members that find the last item, or the last child, of a category in storage.

    A backend may implement this extension beside ``TaxomeshRepositoryBase``. The port does not
    require it, and no member of the port changes for it. ``DjangoRepository`` implements it.

    The service checks the repository with ``isinstance`` once, when it builds its collections. It
    calls a member below when a new link gets no position: in ``items.place_in`` and
    ``categories.add_parent`` given no ``sort_index``, and in every write that puts a category at the
    top level. On a backend without this extension, the service lists the links of the category
    instead, and gives the same position.

    The service checks with ``isinstance``, which does not see a member that ``__getattr__`` gives.
    So pass a class that forwards these members that way to
    ``TaxomeshLastLinkRepositoryBase.register``.
    """

    def find_last_item_parent_link(self, category_id: UUID) -> ItemParentLink | None:
        """Return the placement of this category with the largest ``sort_index``, or ``None``.

        When several placements share the largest ``sort_index``, the member may return any of them:
        the service uses only the ``sort_index``. The service calls the member inside an ``atomic()``
        block, so the member must see the writes of that block.

        Args:
            category_id: The identifier of the category.

        Returns:
            The last placement, or ``None`` when the category holds no item or is not stored.

        Raises:
            TaxomeshRepositoryError: On storage failure.
        """
        ...

    def find_last_category_parent_link(self, parent_category_id: UUID) -> CategoryParentLink | None:
        """Return the link of a child to this parent with the largest ``sort_index``, or ``None``.

        A tie and the writes of the block are as for :meth:`find_last_item_parent_link`.

        Args:
            parent_category_id: The identifier of the parent. For the top level, the service gives
                the identifier of the implicit root.

        Returns:
            The link of the last child, or ``None`` when the parent has no child or is not stored.

        Raises:
            TaxomeshRepositoryError: On storage failure.
        """
        ...


@runtime_checkable
class TaxomeshCountRepositoryBase(Protocol):
    """The optional members that count stored rows without a listing.

    A backend may implement this extension beside ``TaxomeshRepositoryBase``. The port does not
    require it, and no member of the port changes for it. ``YamlRepository``, ``JsonRepository`` and
    ``DjangoRepository`` implement it.

    The service checks the repository with ``isinstance`` once, when it builds its collections.
    ``svc.items.count`` and ``svc.categories.count`` call a member below when they are given no
    ``external_ids`` and the cache does not hold the listing. The recursive item count is the
    exception: it uses ``TaxomeshItemIdsRepositoryBase``, or the listing. ``len()`` of a collection
    always calls a member. On a backend without this extension, the service reads the rows and counts
    them.

    The service checks that each filter names a stored entity before the call.

    The service checks with ``isinstance``, which does not see a member that ``__getattr__`` gives.
    So pass a class that forwards these members that way to ``TaxomeshCountRepositoryBase.register``.
    """

    def count_items(
        self, *, category_id: UUID | None = None, tag_id: UUID | None = None, enabled: bool | None = True
    ) -> int:
        """Return the number of stored items that the filters and ``enabled`` keep, each item once.

        Args:
            category_id: When given, only the items placed in this category.
            tag_id: When given, only the items that have this tag. With ``category_id`` too, an item
                must match both.
            enabled: ``True`` (the default) counts only the enabled items, ``False`` only the
                disabled ones, and ``None`` all of them.

        Returns:
            The number of items, ``0`` when none match or a filter names no stored entity.

        Raises:
            TaxomeshRepositoryError: On storage failure.
        """
        ...

    def count_categories(
        self, *, parent_category_id: UUID | None = None, item_id: UUID | None = None, enabled: bool | None = True
    ) -> int:
        """Return the number of stored categories that the filter and ``enabled`` keep, each category once.

        The count never includes the implicit root. It is the ``Category`` named ``__root__`` that
        holds no parent link: every other category holds one. Leave it out by both, not by the name
        alone, as ``TaxomeshPagedRepositoryBase.list_categories_page`` says.

        The service never passes both filters. A backend may raise ``ValueError`` for that call.

        Args:
            parent_category_id: When given, only the children of this parent.
            item_id: When given, only the categories that this item is placed in.
            enabled: ``True`` (the default) counts only the enabled categories, ``False`` only the
                disabled ones, and ``None`` all of them.

        Returns:
            The number of categories, ``0`` when none match or the filter names no stored entity.

        Raises:
            TaxomeshRepositoryError: On storage failure.
        """
        ...

    def count_tags(self) -> int:
        """Return the number of stored tags.

        Returns:
            The number of tags, ``0`` when no tag is stored.

        Raises:
            TaxomeshRepositoryError: On storage failure.
        """
        ...


@runtime_checkable
class TaxomeshCategoryNameRepositoryBase(Protocol):
    """The optional member that finds the categories of one name in storage.

    A backend may implement this extension beside ``TaxomeshRepositoryBase``. The port does not
    require it, and no member of the port changes for it. ``DjangoRepository`` implements it.

    ``TaxomeshService`` calls the member when it is built, to find the implicit root by its reserved
    name. On a backend without this extension, it lists every category instead.

    The service checks with ``isinstance``, which does not see a member that ``__getattr__`` gives.
    So pass a class that forwards this member that way to
    ``TaxomeshCategoryNameRepositoryBase.register``.
    """

    def list_categories_named(self, name: str) -> Sequence[Category]:
        """Return the stored categories with this name, enabled or not, ordered by ``category_id``.

        A database may compare names under a collation that ignores case or accents, so the member
        may also return a category whose name matches under it. The service compares the names again.

        Args:
            name: The name to look up. It is ``__root__`` for the implicit root, which the member
                returns as any other category.

        Returns:
            The matching categories, empty when none match.

        Raises:
            TaxomeshRepositoryError: On storage failure.
        """
        ...
