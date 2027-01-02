"""The storage port: the members that a taxomesh repository implements.

``TaxomeshRepositoryBase`` is a ``typing.Protocol``. A class that has every member below, with
compatible signatures, is a repository. It does not need to inherit from the port. The type checker
mypy checks that a class has the members of the port. ``TaxomeshService`` looks for each member by
its name when it is built, and refuses a repository that lacks one.

``TaxomeshOptionalRepositoryBase`` is a second ``Protocol``, which declares the optional members of
the port. A backend implements any of them beside the port, one by one. The service looks for each
by its name, and reads or writes through the members of the port when the backend lacks it.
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
    ItemCategoryLink,
    ItemRelationLink,
    ItemTagLink,
    Tag,
)


@runtime_checkable
class TaxomeshRepositoryBase(Protocol):
    """The members that every storage backend implements: the contract of a repository.

    The names and the signatures below are the contract. Implement them in any class, with no
    inheritance. Give an instance to ``TaxomeshService`` when you build the service.

    Given an object that lacks one of them, the service raises ``TypeError``, and the message names
    each member that the object lacks. The service looks for each member by its name: a callable
    attribute for a method, and an attribute for ``in_transaction``. So a member that
    ``__getattr__`` gives counts, and no class needs ``register``.

    A store holds the implicit root: a ``Category`` row named ``__root__``. Its identifier can be
    any ``UUID``, because the service finds the row by its name. When the service is built over a
    store that holds no such row, it stores one. Each root category holds a parent link to the
    implicit root, and the service writes these links.

    A category that holds no parent link is not a root category: ``svc.categories.list_roots()`` and
    ``svc.load_graph().roots`` leave it out, and nothing raises. So a backend that loads a store written
    without these links repairs it. It first stores the implicit root, when the store holds none.
    Then it links each category that holds no parent link to the root. The file repositories link
    them when they load a file that holds the implicit root, or in the write that stores it.
    """

    # --- Atomicity boundary ---

    def atomic(self) -> AbstractContextManager[None]:
        """Return a context manager that keeps every other block out, and stores its writes together or not at all.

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
        block.

        If the body raises, the backend rolls back every write of the block, and the data is then
        as it was before the block. Blocks nest. A block inside another one that raises rolls back
        only its own writes, and the outer block goes on. ``DjangoRepository`` runs the block as a
        database transaction, and a block inside it as a savepoint. The file repositories write
        their file once, when the outermost block ends, and put their memory back when a block
        raises or that write fails.

        Entering the block may wait for another block, and raises only ``TaxomeshRepositoryError``,
        when storage fails. On a normal exit of the outermost block, the writes are durable as the
        backend's writes always are. A failure to store them raises ``TaxomeshRepositoryError``,
        and the data is as it was before the block. On an exit by an exception, the context manager
        must propagate the exception.

        Returns:
            A context manager for ``with repo.atomic():``, which yields ``None``.
        """
        ...

    @property
    def in_transaction(self) -> bool:
        """Whether a transaction of this store is open on the calling thread, as ``sqlite3.Connection.in_transaction``.

        A read inside a transaction sees the transaction's own writes before they commit, and a
        rollback undoes them. So while this is ``True``, the service does not cache such a read,
        and does not answer a read from its cache. The transaction may be an ``atomic()`` block of
        this repository or, on a database, the caller's own.

        - ``DjangoRepository`` answers for the calling thread's connection: ``True`` inside an
          ``atomic`` block of its database alias, and while autocommit is off.
        - A file repository answers ``True`` on the thread whose ``atomic()`` block is open.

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
            TaxomeshDuplicateExternalIdError: If ``category.external_id`` is not ``None`` and
                another category already has it.
            TaxomeshRepositoryError: On storage failure. Nothing is written.
        """
        ...

    def get_category_by_id(self, category_id: UUID) -> Category | None:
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
        category links. No stored link names the category afterwards.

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
            TaxomeshDuplicateExternalIdError: If ``item.external_id`` is not ``None`` and another
                item already has it.
            TaxomeshRepositoryError: On storage failure. Nothing is written.
        """
        ...

    def get_item_by_id(self, item_id: UUID) -> Item | None:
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

        The links deleted with it are its category links, its tag links and its relation links at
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

    def get_tag_by_id(self, tag_id: UUID) -> Tag | None:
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

    def get_many_tags_by_id(self, tag_ids: Collection[UUID]) -> Mapping[UUID, Tag]:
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

    def save_item_tag_link(self, link: ItemTagLink) -> None:
        """Store a tag link: the tag on the item. Nothing changes when the link is already stored.

        Args:
            link: The tag link to store.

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

    # --- Item → category link ---

    def save_item_category_link(self, link: ItemCategoryLink) -> None:
        """Store a category link: insert it, or update the stored one.

        When a category link with the same ``(item_id, category_id)`` is stored, the repository
        updates its ``sort_index``. The repository creates no second category link.

        Args:
            link: The category link to store.

        Raises:
            TaxomeshRepositoryError: On storage failure. Nothing is written.
        """
        ...

    def list_item_category_links(
        self,
        *,
        item_ids: Collection[UUID] | None = None,
        category_ids: Collection[UUID] | None = None,
    ) -> Sequence[ItemCategoryLink]:
        """Return the stored category links, filtered by either end when a filter is given.

        The order is ``(category_id ASC, sort_index ASC, item_id ASC)``. So the items of one
        category are together, in the order of their ``sort_index``. Two category links with the same
        category and ``sort_index`` are in the order of ``item_id``. Every combination of filters
        keeps this order.

        Args:
            item_ids: When given, the repository returns only the category links whose ``item_id`` is
                in it. An **empty** collection returns ``[]``: it is **not** "no filter". ``None``
                (the default) applies no item filter.
            category_ids: When given, the repository returns only the category links whose
                ``category_id`` is in it. An **empty** collection returns ``[]``: it is **not** "no
                filter". ``None`` (the default) applies no category filter. When both filters are
                given, a category link must match both.

        Returns:
            The matching category links, ordered by ``(category_id ASC, sort_index ASC, item_id ASC)``.
            Empty when none match. With both filters ``None``, every stored category link.

        Raises:
            TaxomeshRepositoryError: On storage failure.
        """
        ...

    # --- External-ID lookup ---

    def get_item_by_external_id(self, external_id: str) -> Item | None:
        """Return the item with the given external id, or ``None``.

        Args:
            external_id: The external id to look up, in its stored form: a ``str``, never ``None``.

        Returns:
            The item row, or ``None`` when no item has this external id.

        Raises:
            TaxomeshRepositoryError: On storage failure.
        """
        ...

    def get_category_by_external_id(self, external_id: str) -> Category | None:
        """Return the category with the given external id, or ``None``.

        Args:
            external_id: The external id to look up, in its stored form: a ``str``, never ``None``.

        Returns:
            The category row, or ``None`` when no category has this external id. The repository
            does not leave out the implicit root: the caller does.

        Raises:
            TaxomeshRepositoryError: On storage failure.
        """

    def get_many_items_by_id(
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

    def get_many_categories_by_id(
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

    def get_many_items_by_external_id(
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

    def get_many_item_ids_by_external_id(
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

    def get_many_categories_by_external_id(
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

    def get_many_category_ids_by_external_id(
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

    def get_item_by_slug(self, slug: str) -> Item | None:
        """Return the item with the given non-empty slug, or ``None``.

        Args:
            slug: A non-empty slug string to look up.

        Returns:
            The item row, or ``None`` when no item has this slug.

        Raises:
            TaxomeshRepositoryError: On storage failure.
        """
        ...

    def get_category_by_slug(self, slug: str) -> Category | None:
        """Return the category with the given non-empty slug, or ``None``.

        Args:
            slug: A non-empty slug string to look up.

        Returns:
            The category row, or ``None`` when no category has this slug.

        Raises:
            TaxomeshRepositoryError: On storage failure.
        """
        ...

    def get_many_items_by_slug(self, slugs: Collection[str], *, enabled: bool | None = None) -> Mapping[str, Item]:
        """Return the items whose slug is in ``slugs``, keyed by slug.

        Args:
            slugs: The slugs to look up, none of them empty, with no duplicates.
            enabled: ``True`` returns only the enabled items, ``False`` only the disabled ones, and
                ``None`` (the default) every matching item.

        Returns:
            A mapping from the slug of each stored item to its row. The mapping leaves out a slug that no
            stored item has, and the member raises no error.

        Raises:
            TaxomeshRepositoryError: On storage failure.
        """
        ...

    def get_many_categories_by_slug(
        self, slugs: Collection[str], *, enabled: bool | None = None
    ) -> Mapping[str, Category]:
        """Return the categories whose slug is in ``slugs``, keyed by slug.

        The service leaves out the implicit root, and the repository does not.

        Args:
            slugs: The slugs to look up, none of them empty, with no duplicates.
            enabled: ``True`` returns only the enabled categories, ``False`` only the disabled ones, and
                ``None`` (the default) every matching category.

        Returns:
            A mapping from the slug of each stored category to its row. The mapping leaves out a slug that no
            stored category has, and the member raises no error.

        Raises:
            TaxomeshRepositoryError: On storage failure.
        """
        ...

    # --- Configuration introspection ---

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

    def delete_item_category_link(self, item_id: UUID, category_id: UUID) -> bool:
        """Delete the category link of this item in this category.

        Args:
            item_id: The identifier of the item.
            category_id: The identifier of the category.

        Returns:
            ``True`` if the repository found and deleted the category link. ``False`` if the category link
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
        item_ids: Collection[UUID],
        *,
        relation_types: Collection[str] | None = None,
        direction: Literal["outgoing", "incoming", "both"] = "outgoing",
    ) -> Sequence[ItemRelationLink]:
        """Return the relations of the given items, by direction.

        The repository reads every given item in one query, whatever the *direction*: ``"both"``
        also uses one ``source OR target`` query, and not two. The storage may limit the number of
        parameters in one query. The repository may then cut ``item_ids`` into parts that fit, and
        read each part in one such query, as ``DjangoRepository`` does.

        What each direction selects, and its fixed order:

        - ``"outgoing"``: links where ``source_item_id`` is in *item_ids*,
          ordered by ``(source_item_id, relation_type, sort_index, target_item_id)``.
        - ``"incoming"``: links where ``target_item_id`` is in *item_ids*,
          ordered by ``(target_item_id, relation_type, sort_index, source_item_id)``.
        - ``"both"``: links where *item_ids* contains the source **or** the
          target, ordered by ``(sort_index, source_item_id, target_item_id)``.

        Args:
            item_ids: The identifiers of the items, also for one item. An empty collection returns
                ``[]`` at once, and the repository does not read storage.
            relation_types: The relation types to keep, already stripped and in lowercase. ``None``
                or ``[]`` is no filter: the repository returns every type.
            direction: The end of the link that the given items are matched on.

        Returns:
            The matching :class:`~taxomesh.domain.models.ItemRelationLink` relations, in the fixed
            order above. Empty when *item_ids* is empty or no link matches.

        Example::

            # links: item_a --(related_to)--> item_b
            #        item_c --(related_to)--> item_b

            links = repo.list_item_relation_links(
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


class TaxomeshOptionalRepositoryBase(Protocol):
    """The optional members of the port: what a backend may do in storage for the service.

    A backend implements any of the members below beside ``TaxomeshRepositoryBase``, one by one. The
    port requires none of them, and none requires another. ``DjangoRepository`` implements them all.
    ``YamlRepository`` and ``JsonRepository`` implement the two that store many links and the three
    counts: their store is in memory, so the others would save them nothing.

    ``TaxomeshService`` looks for each member once, when it is built. A repository has a member when
    it has a callable attribute of that name, so a member that ``__getattr__`` gives counts. The
    service then calls a member that the repository has, and reads or writes through the port when
    it lacks it, with the same result:

    - ``list_items_page`` and ``list_categories_page`` read one page, ``limit`` or ``offset``, of a
      listing whose order comes from storage. Without one, the service reads the full listing and
      slices it. The recursive item listing and the item listing filtered by a tag alone have an
      order that the service makes, so the service never calls ``list_items_page`` for them.
    - ``list_item_ids_in_categories`` orders the identifiers of a page, and of a count, of the recursive item
      listing. Without it, the service reads the full listing.
    - ``save_item_category_links`` and ``save_category_parent_links`` store, in one call inside the
      ``atomic()`` block, every link that a ``reorder`` or a ``move`` orders. Without one, the
      service stores the links one at a time.
    - ``get_last_item_category_link`` and ``get_last_category_parent_link`` find the last link of a
      category when a new link gets no position: in ``items.add_to_category`` and ``categories.add_parent``
      given no ``sort_index``, and in every write that makes a category a root category. Without
      one, the service lists the links of the category.
    - ``count_items``, ``count_categories`` and ``count_tags`` count rows for ``count`` given no
      ``external_ids``, when the cache does not hold the listing, and for ``len()`` of a collection.
      Without one, the service reads the rows and counts them.
    - ``list_categories_by_name`` finds the implicit root by its reserved name when a service is built.
      Without it, the service lists every category.

    The service checks that each filter names a stored entity before it calls a member. It passes a
    page only an ``offset`` that is an ``int`` of at least 0, and a ``limit`` that is ``None`` or an
    ``int`` of at least 1.

    The class is not for ``isinstance``, which would ask for all the members together. A backend
    that implements them all may name the class in an annotation, and mypy then checks each signature.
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
        - With ``category_id``, the items in that category that ``enabled`` keeps, ordered by
          the ``(sort_index ASC, item_id ASC)`` of their category links. With ``tag_id`` too, only the
          items that have the tag.

        Then the member cuts the rows: ``rows[offset:offset + limit]``, or ``rows[offset:]`` when
        ``limit`` is ``None``. An item comes at most once.

        Args:
            category_id: When given, only the items in this category.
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
        - With ``item_id``, the categories that the item is in that ``enabled`` keeps,
          ordered by the ``(sort_index ASC, category_id ASC)`` of its category links.

        The implicit root is never in a page and never takes a position. It is the ``Category`` named
        ``__root__`` that holds no parent link: every other category holds one. Leave it out by both,
        not by the name alone. Under a collation that ignores case, the name of a valid category,
        ``__ROOT__``, matches the root's name too. Then the member cuts the rows: ``rows[offset:offset + limit]``, or
        ``rows[offset:]`` when ``limit`` is ``None``. A category comes at most once.

        The service never passes both filters. A backend may raise ``ValueError`` for that call.

        Args:
            parent_category_id: When given, only the children of this parent.
            item_id: When given, only the categories that this item is in.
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

    def list_item_ids_in_categories(
        self, category_ids: Sequence[UUID], *, enabled: bool | None = True
    ) -> Sequence[UUID]:
        """Return the identifiers of the items in these categories, each item once.

        The order is the order of ``category_ids``, then the ``(sort_index ASC, item_id ASC)`` of the
        category links in each category. An item in several of the categories takes the position
        of its first category link in that order.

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

    def save_item_category_links(self, links: Collection[ItemCategoryLink]) -> None:
        """Store each category link as ``save_item_category_link`` does, all in one write.

        The repository inserts a category link that is not stored, and updates the ``sort_index`` of one
        that is. Of two category links with the same ``(item_id, category_id)``, it stores the last. It
        changes no other category link.

        Args:
            links: The category links to store. When it is empty, the repository writes nothing.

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

    def get_last_item_category_link(self, category_id: UUID) -> ItemCategoryLink | None:
        """Return the category link of this category with the largest ``sort_index``, or ``None``.

        When several category links share the largest ``sort_index``, the member may return any of them:
        the service uses only the ``sort_index``. The service calls the member inside an ``atomic()``
        block, so the member must see the writes of that block.

        Args:
            category_id: The identifier of the category.

        Returns:
            The last category link, or ``None`` when the category holds no item or is not stored.

        Raises:
            TaxomeshRepositoryError: On storage failure.
        """
        ...

    def get_last_category_parent_link(self, parent_category_id: UUID) -> CategoryParentLink | None:
        """Return the link of a child to this parent with the largest ``sort_index``, or ``None``.

        A tie and the writes of the block are as for :meth:`get_last_item_category_link`.

        Args:
            parent_category_id: The identifier of the parent. For the root categories, the service gives
                the identifier of the implicit root.

        Returns:
            The link of the last child, or ``None`` when the parent has no child or is not stored.

        Raises:
            TaxomeshRepositoryError: On storage failure.
        """
        ...

    def count_items(
        self, *, category_id: UUID | None = None, tag_id: UUID | None = None, enabled: bool | None = True
    ) -> int:
        """Return the number of stored items that the filters and ``enabled`` keep, each item once.

        Args:
            category_id: When given, only the items in this category.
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
        alone, as ``list_categories_page`` says.

        The service never passes both filters. A backend may raise ``ValueError`` for that call.

        Args:
            parent_category_id: When given, only the children of this parent.
            item_id: When given, only the categories that this item is in.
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

    def list_categories_by_name(self, name: str) -> Sequence[Category]:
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
