"""DjangoRepository — taxomesh storage adapter backed by the Django ORM.

Every Django import is inside a function or a method body, so that this module, and
``import taxomesh``, work when Django is not installed.
Every deferred import line has ``# noqa: PLC0415``. The module imports the names that only the
annotations use, such as ``QuerySet``, at module level under ``TYPE_CHECKING``, for the type
checker only.

Usage::

    from taxomesh import TaxomeshService
    from taxomesh.adapters.repositories.django_repository import DjangoRepository

    svc = TaxomeshService(repository=DjangoRepository())
"""

from collections.abc import Callable, Collection, Iterator, Mapping, Sequence
from contextlib import contextmanager
from itertools import batched, product
from operator import attrgetter
from typing import TYPE_CHECKING, Final, Literal
from uuid import UUID

from pydantic import TypeAdapter

from taxomesh.adapters.repositories._relation_types import require_relation_types
from taxomesh.adapters.repositories._version import version_conflict
from taxomesh.domain.constants import ROOT_CATEGORY_NAME
from taxomesh.domain.info import RepositoryInfo
from taxomesh.domain.models import (
    Category,
    CategoryParentLink,
    Item,
    ItemCategoryLink,
    ItemRelationLink,
    ItemTagLink,
    ModelBase,
    Tag,
)
from taxomesh.exceptions import (
    TaxomeshDuplicateExternalIdError,
    TaxomeshDuplicateSlugError,
    TaxomeshError,
    TaxomeshRepositoryError,
)

if TYPE_CHECKING:
    from django.db.models import Manager, Model, QuerySet

    from taxomesh.contrib.django.models import CategoryModel, ItemModel

# ---------------------------------------------------------------------------
# Repository
# ---------------------------------------------------------------------------

DEFAULT_DJANGO_USING: Final[str] = "default"
DJANGO_REPO_TYPE: Final[str] = "django"

# The largest LIMIT or OFFSET that SQLite and PostgreSQL store: a signed 64-bit integer. No table
# holds that many rows, so a larger offset is past the end, and a larger limit is no limit.
MAX_SQL_INTEGER: Final[int] = 2**63 - 1

# The key of the PostgreSQL advisory lock that a block takes while no implicit root is stored: the
# letters of "taxomesh" as one integer. An advisory lock has a number and no name.
_NO_ROOT_LOCK: Final[int] = int.from_bytes(b"taxomesh")


def django_import_error(exc: ImportError) -> TaxomeshRepositoryError:
    """Return the error for an ``ImportError`` that setting up Django raised: Django, or its settings module.

    ``exc.name`` is ``django`` or one of its submodules when Django is not installed. Any other name
    is a module that the settings need, the settings module itself first.
    """
    if exc.name is None or exc.name == "django" or exc.name.startswith("django."):
        return TaxomeshRepositoryError("Django is not installed. Run: pip install 'taxomesh[django]'")
    return TaxomeshRepositoryError(
        f"Django could not import the module {exc.name!r}: check that DJANGO_SETTINGS_MODULE names a module "
        "on the Python path, and that the module imports"
    )


@contextmanager
def _storage_errors() -> Iterator[None]:
    """Raise a database error from the block as a ``TaxomeshRepositoryError`` with the error as its cause.

    The function imports Django when the block fails, so that this module works without it.
    """
    try:
        yield
    except Exception as exc:
        from django.db import DatabaseError  # noqa: PLC0415

        if isinstance(exc, DatabaseError):
            raise TaxomeshRepositoryError(str(exc)) from exc
        raise


def _unique_key_failure(
    others: "QuerySet[CategoryModel] | QuerySet[ItemModel]",
    kind: str,
    slug: str,
    external_id: str | None,
    exc: Exception,
) -> TaxomeshError:
    """Return the error for a save that a unique column refused: the error of the key another row holds.

    Each database engine names the refused column in a different text. So the function queries
    the other rows instead: it looks for the slug first, then for the external id. When another
    row holds neither, the refusal is a storage failure.

    Args:
        others: The stored rows of the kind, without the saved row.
        kind: The noun the messages use, ``"category"`` or ``"item"``.
        slug: The slug of the saved row. ``""`` is no slug.
        external_id: The external id of the saved row, or ``None``.
        exc: The ``IntegrityError`` that the database raised.
    """
    if slug and others.filter(slug=slug).exists():
        return TaxomeshDuplicateSlugError(f"Slug '{slug}' is already used by another {kind}")
    if external_id is not None and others.filter(external_id=external_id).exists():
        return TaxomeshDuplicateExternalIdError(f"External id {external_id!r} is already used by another {kind}")
    return TaxomeshRepositoryError(str(exc))


def _row[R: ModelBase](row_type: type[R], orm_row: "Model") -> R:
    """Return the ``row_type`` row that ``orm_row`` holds: each field comes from the attribute of its name."""
    return row_type.model_validate(orm_row, from_attributes=True)


class _RowReader[R: ModelBase]:
    """Reads the rows of one type from a query on their ORM model, and builds no Django model object.

    A model object for each stored row takes a large part of the time of a large read. So the query
    returns the values of the row's fields, and pydantic validates all of its rows in one call. A
    row that breaks a rule of its type raises ``ValidationError``, which names the row by its
    position in the query.

    Args:
        row_type: The type of the rows. Each of its fields has the name of a field, or of a foreign
            key's column, of the ORM model.
        rows: The validator of a list of ``row_type``. mypy does not accept ``list[row_type]``, so
            the caller builds it.
    """

    def __init__(self, row_type: type[R], rows: TypeAdapter[list[R]]) -> None:
        self._fields = tuple(row_type.model_fields)
        self._rows = rows

    def read(self, *queries: "QuerySet[Model]") -> list[R]:
        """Return the rows of the queries, one query after the other, each in its own order."""
        return self._rows.validate_python([values for query in queries for values in query.values(*self._fields)])


_CATEGORIES: Final = _RowReader(Category, TypeAdapter(list[Category]))
_ITEMS: Final = _RowReader(Item, TypeAdapter(list[Item]))
_TAGS: Final = _RowReader(Tag, TypeAdapter(list[Tag]))
_PARENT_LINKS: Final = _RowReader(CategoryParentLink, TypeAdapter(list[CategoryParentLink]))
_ITEM_CATEGORY_LINKS: Final = _RowReader(ItemCategoryLink, TypeAdapter(list[ItemCategoryLink]))
_RELATIONS: Final = _RowReader(ItemRelationLink, TypeAdapter(list[ItemRelationLink]))


def _page_slice(offset: int, limit: int | None) -> slice | None:
    """Return the slice of a page that SQL can store, or ``None`` for a page past what any table holds."""
    if offset > MAX_SQL_INTEGER:
        return None
    if limit is None or offset + limit > MAX_SQL_INTEGER:
        return slice(offset, None)
    return slice(offset, offset + limit)


def _count(rows: "QuerySet[Model]", enabled: bool | None, *, of: str = "") -> int:
    """Return how many of these rows the ``enabled`` filter keeps, in one ``COUNT`` query.

    ``of`` is the path from a link to the row that has the enabled state, ending in ``__``. It is
    empty when the queryset holds those rows themselves.
    """
    return rows.count() if enabled is None else rows.filter(**{f"{of}enabled": enabled}).count()


def _rows_of_links[M: "Model", R: ModelBase](
    links: "QuerySet[M]", end: str, row_type: type[R], *, enabled: bool | None, cut: slice
) -> list[R]:
    """Return the rows at the ``end`` of these links that ``enabled`` keeps, by sort index and identifier, cut.

    One query reads the links and their rows together. A link is unique for its two ends, so no row
    comes twice.
    """
    links = links.select_related(end)
    if enabled is not None:
        links = links.filter(**{f"{end}__enabled": enabled})
    return [_row(row_type, getattr(link, end)) for link in links.order_by("sort_index", f"{end}_id")[cut]]


class DjangoRepository:
    """The storage adapter that stores taxomesh data through the Django ORM.

    It has the members of ``TaxomeshRepositoryBase``, and it does not inherit from the port.

    Args:
        using: The Django database alias. The default is ``"default"``.

    Raises:
        TaxomeshRepositoryError: If Django is not installed, with a message that names
            ``pip install 'taxomesh[django]'``, or if the settings of Django are not configured.
        TypeError: If ``using`` is not a ``str``.
    """

    def __init__(self, using: str = DEFAULT_DJANGO_USING) -> None:
        """Check that Django is installed and configured, and bind the manager of each ORM model to ``using``.

        Args:
            using: The Django database alias. The default is ``"default"``.

        Raises:
            TaxomeshRepositoryError: If Django cannot be imported, or if its settings are not
                configured.
            TypeError: If ``using`` is not a ``str``. Django reads ``None`` as ``"default"``, so the
                constructor refuses it before it imports Django.
        """
        if not isinstance(using, str):
            raise TypeError(f"using must be a str, not {type(using).__name__}")
        try:
            from taxomesh.contrib.django.models import (  # noqa: PLC0415
                CategoryModel,
                CategoryParentLinkModel,
                ItemCategoryLinkModel,
                ItemModel,
                ItemRelationLinkModel,
                ItemTagLinkModel,
                TagModel,
            )
        except ImportError as exc:
            raise django_import_error(exc) from exc
        except Exception as exc:
            from django.core.exceptions import ImproperlyConfigured  # noqa: PLC0415

            if isinstance(exc, ImproperlyConfigured):
                raise TaxomeshRepositoryError(
                    "Django settings are not configured: set the DJANGO_SETTINGS_MODULE environment "
                    "variable before running taxomesh with type = 'django'"
                ) from exc
            raise

        self._using = using
        # The manager of each ORM model on the database alias, so that no member imports the models again
        self._categories = CategoryModel.objects.db_manager(using)
        self._items = ItemModel.objects.db_manager(using)
        self._tags = TagModel.objects.db_manager(using)
        self._parent_links = CategoryParentLinkModel.objects.db_manager(using)
        self._item_category_links = ItemCategoryLinkModel.objects.db_manager(using)
        self._tag_links = ItemTagLinkModel.objects.db_manager(using)
        self._relations = ItemRelationLinkModel.objects.db_manager(using)

    def __repr__(self) -> str:
        """Return the text of the constructor call that opens the same database alias."""
        return f"{type(self).__name__}(using={self._using!r})"

    # ------------------------------------------------------------------
    # Atomicity boundary
    # ------------------------------------------------------------------

    @contextmanager
    def atomic(self) -> Iterator[None]:
        """Run the block in one database transaction that starts with a lock, and rolls back on a failure.

        The block is ``django.db.transaction.atomic`` on this repository's database. Its first
        statement is an ``UPDATE`` of the implicit root's row that changes nothing. The statement
        takes a lock that the transaction holds until it ends. On PostgreSQL, it is the lock of
        the row. On SQLite, where ``select_for_update()`` takes no lock, it is the write
        lock of the database.

        So a block that another thread or another worker opens on the same database waits at its
        first statement until this block ends. Then that block reads what this block stored. On
        SQLite, a block that waits longer than the connection's timeout, 5 seconds by default,
        raises. Migration ``0012`` stores the implicit root. The service also stores it when it is
        built, if it is absent, as after ``manage.py flush``. While the row is absent, PostgreSQL has
        no row to lock, so the block takes an advisory lock that the transaction holds instead, and then
        the lock of the row if another block stored it meanwhile. So two services that start at the
        same moment store one implicit root.

        On PostgreSQL, this needs the isolation level ``READ COMMITTED``, the default of PostgreSQL and
        Django. At a stricter level, a block that waited still reads what was stored before it waited:
        its write can fail with a serialization error, and two services can each store a root.

        When a collection runs one member inside the block and the body raises, the whole
        transaction rolls back. The database commits no write of the block.

        Django's ``atomic()`` blocks nest. The outermost block opens the database transaction. The
        ``transaction.atomic`` block that a write of this repository opens, such as
        ``save_category``, is a **savepoint** inside it. An exception that leaves the block rolls
        back every savepoint and the transaction, so the data is as it was before the block. A
        block inside a transaction that the caller opened takes the lock too, and holds it until
        the caller's transaction ends.

        Raises:
            TaxomeshRepositoryError: If the database fails while the block opens its transaction,
                takes the lock or commits. An exception that the body raises, a database error of
                the caller's own query included, leaves the block as it is.
        """
        from django.db import DatabaseError, connections, transaction  # noqa: PLC0415

        from taxomesh.contrib.django.models import _implicit_root  # noqa: PLC0415

        body_raised = False
        try:
            with transaction.atomic(using=self._using):
                root = self._categories.filter(_implicit_root())
                locked = root.update(name=ROOT_CATEGORY_NAME)
                if not locked and connections[self._using].vendor == "postgresql":
                    with connections[self._using].cursor() as cursor:
                        cursor.execute("SELECT pg_advisory_xact_lock(%s)", [_NO_ROOT_LOCK])
                    # The block that held the advisory lock may have stored the root: later blocks lock its row.
                    root.update(name=ROOT_CATEGORY_NAME)
                try:
                    yield
                except BaseException:
                    body_raised = True
                    raise
        except DatabaseError as exc:
            if body_raised:
                raise
            raise TaxomeshRepositoryError(str(exc)) from exc

    @property
    def in_transaction(self) -> bool:
        """Whether a transaction of this repository's database is open on the calling thread.

        ``True`` inside an ``atomic`` block of the database alias, the caller's or this
        repository's own, and while the open connection's autocommit is off. Django keeps one
        connection for each thread, so another thread's transaction is not this thread's. Reading
        it opens no connection.
        """
        from django.db import connections  # noqa: PLC0415

        connection = connections[self._using]
        return connection.in_atomic_block or (connection.connection is not None and not connection.get_autocommit())

    # ------------------------------------------------------------------
    # Internal helpers
    # ------------------------------------------------------------------

    def _first[R: ModelBase](self, row_type: type[R], objects: "Manager[Model]", **lookup: object) -> R | None:
        """Return the first stored row that ``lookup`` matches, as a ``row_type`` row, or ``None``."""
        with _storage_errors():
            orm_row = objects.filter(**lookup).first()
        return None if orm_row is None else _row(row_type, orm_row)

    def _delete(self, objects: "Manager[Model]", **lookup: object) -> bool:
        """Delete the stored rows that ``lookup`` matches, and return whether one was stored."""
        with _storage_errors():
            deleted, _ = objects.filter(**lookup).delete()
        return int(deleted) > 0

    def _upsert_links[M: "Model"](
        self,
        objects: "Manager[M]",
        ends: tuple[str, str],
        links: Collection[CategoryParentLink] | Collection[ItemCategoryLink],
    ) -> None:
        """Insert each link, or update the ``sort_index`` of the stored link with the same two ``ends``.

        PostgreSQL refuses a statement that names one link twice, so the method keeps the last link of
        each pair of ends. A database that takes no conflict target uses any unique key of the table.
        """
        from django.db import connections  # noqa: PLC0415

        targeted = connections[self._using].features.supports_update_conflicts_with_target
        rows = {(getattr(link, ends[0]), getattr(link, ends[1])): link.sort_index for link in links}
        with _storage_errors():
            objects.bulk_create(
                [
                    objects.model(**dict(zip(ends, pair, strict=True)), sort_index=sort_index)
                    for pair, sort_index in rows.items()
                ],
                update_conflicts=True,
                unique_fields=ends if targeted else None,
                update_fields=["sort_index"],
            )

    def _matching[M: Model, R: ModelBase](
        self,
        reader: _RowReader[R],
        objects: "Manager[M]",
        lookup: str,
        values: Collection[object],
        enabled: bool | None = None,
    ) -> list[R]:
        """Return the stored rows that the lookup ``lookup``, such as ``item_id__in``, matches in ``values``.

        When ``enabled`` is not ``None``, the method returns only the rows with that ``enabled``
        value. It reads the values in as many queries as the database's limit on parameters needs.
        """
        with _storage_errors():
            return reader.read(*self._parts(objects, lookup, values, enabled))

    def _parts[M: Model](
        self, objects: "Manager[M]", lookup: str, values: Collection[object], enabled: bool | None
    ) -> "Iterator[QuerySet[M]]":
        """Yield one query for each part of ``values`` that :meth:`_batches` cuts, filtered by ``enabled`` when given.

        The caller runs the queries inside ``_storage_errors()``, and chooses what each one reads.
        """
        rows = objects.all()
        if enabled is not None:
            rows = rows.filter(enabled=enabled)
        for lookups in self._batches({lookup: values}, fixed=int(enabled is not None)):
            yield rows.filter(**lookups)

    def _ids_by_external_id(
        self,
        objects: "Manager[CategoryModel] | Manager[ItemModel]",
        id_field: str,
        external_ids: Collection[str],
        enabled: bool | None,
    ) -> dict[str, UUID]:
        """Return the identifier, read from ``id_field``, of each stored row whose external id is in ``external_ids``.

        The method builds no row: each query reads two columns. It reads the values in as many
        queries as the database's limit on parameters needs, through :meth:`_parts`, as :meth:`_matching` does.
        """
        with _storage_errors():
            return {
                external_id: row_id
                for part in self._parts(objects, "external_id__in", external_ids, enabled)
                for external_id, row_id in part.values_list("external_id", id_field)
            }

    def _save_versioned[R: (Category, Item)](
        self,
        objects: "Manager[CategoryModel] | Manager[ItemModel]",
        kind: str,
        row: R,
        row_id: UUID,
        expected_version: int | None,
    ) -> R:
        """Store a category row or an item row, as ``save_category`` and ``save_item`` describe.

        Args:
            objects: The manager of the row's ORM model.
            kind: The noun of the messages, ``"category"`` or ``"item"``.
            row: The row to store.
            row_id: The identifier of the row.
            expected_version: The version the stored row must be at, or ``None`` for no comparison.

        Returns:
            The row, with the version that the database assigned.
        """
        from django.db import IntegrityError, transaction  # noqa: PLC0415
        from django.db.models import F  # noqa: PLC0415

        # Every column but the primary key, which the lookups name, and the version, which the database assigns
        fields = row.model_dump(exclude={objects.model._meta.pk.name, "version"})
        with _storage_errors():
            try:
                with transaction.atomic(using=self._using):
                    rows = objects.filter(pk=row_id)
                    if expected_version is not None:
                        if not rows.filter(version=expected_version).update(**fields, version=F("version") + 1):
                            raise version_conflict(kind, row_id, expected_version)
                        version = expected_version + 1
                    else:
                        stored, created = objects.get_or_create(pk=row_id, defaults={**fields, "version": 0})
                        if not created:
                            rows.update(**fields, version=F("version") + 1)
                            stored.refresh_from_db(using=self._using)
                        version = stored.version
            except IntegrityError as exc:
                raise _unique_key_failure(objects.exclude(pk=row_id), kind, row.slug, row.external_id, exc) from exc
        return row.model_copy(update={"version": version})

    def _batches(
        self, lists: Mapping[str, Collection[object] | None], *, fixed: int = 0, uses: int = 1
    ) -> list[dict[str, list[object]]]:
        """Cut the values that one read filters by into the parts of its queries, so no query passes the limit.

        A database accepts a limited number of parameters in one query. The limit is
        ``max_query_params`` on the connection's features: by default 32,766 on SQLite, and
        ``None``, no limit, on PostgreSQL. The method keeps a value given twice only once, in its
        first place. So the parts return each row once, as one query does.

        When the values fit, or the engine sets no limit, the read is one query, as it would be
        without this method. When the values pass the limit, the method cuts each list, in its
        order, into parts of at most ``(limit - fixed) // (uses * number of lists)`` values. One
        query reads each combination of parts. A row that matches every list matches one
        combination.

        Args:
            lists: Each list of values, by the key that the caller reads it under. A lookup such as
                ``item_id__in`` goes to ``filter()`` as it is. ``None`` is no filter, and the method
                leaves its key out.
            fixed: The number of the query's other parameters.
            uses: How many times the query passes each list: 2 for ``source OR target``.

        Returns:
            The values of each query, by key. The list holds one mapping when one query reads them
            all. It holds no mapping when one list of values is empty and the values pass the limit,
            since no row matches an empty list.
        """
        from django.db import connections  # noqa: PLC0415

        given = {key: list(dict.fromkeys(values)) for key, values in lists.items() if values is not None}
        limit = connections[self._using].features.max_query_params
        if not given or limit is None or fixed + uses * sum(len(values) for values in given.values()) <= limit:
            return [given]
        size = max(1, (limit - fixed) // (uses * len(given)))
        return [
            {key: list(part) for key, part in zip(given, parts, strict=True)}
            for parts in product(*(batched(values, size, strict=False) for values in given.values()))
        ]

    # ------------------------------------------------------------------
    # Config
    # ------------------------------------------------------------------

    def describe(self) -> RepositoryInfo:
        """Return what this repository reports about itself.

        Returns:
            A :class:`RepositoryInfo`. Its ``path`` is ``None``, since the data is in a database
            and not in a file. Its ``diagnostics`` hold the database alias under
            ``database_alias``.
        """
        return RepositoryInfo(backend=type(self).__name__, path=None, diagnostics={"database_alias": self._using})

    # ------------------------------------------------------------------
    # Category CRUD
    # ------------------------------------------------------------------

    def save_category(self, category: Category, *, expected_version: int | None = None) -> Category:
        """Store a category row: insert it, or replace the stored row with its identifier.

        The given row does not change.

        Args:
            category: The category row to store.
            expected_version: The version the stored row must be at, or ``None`` for no
                comparison. When it is given, the save is one ``UPDATE`` filtered on it, so the
                comparison and the write are one statement. A row count of zero is the conflict.

        Returns:
            The row as stored, with the version that the database assigned. The version is ``0``
            on an insert, and the replaced row's version plus one on an update.

        Raises:
            TaxomeshVersionConflictError: If ``expected_version`` is given and the stored row is
                not at it, or no row is stored.
            TaxomeshDuplicateSlugError: If ``category.slug`` is not empty and another category already
                has it.
            TaxomeshDuplicateExternalIdError: If ``category.external_id`` is not ``None`` and another
                category already has it.
            TaxomeshRepositoryError: On any other database error.
        """
        return self._save_versioned(self._categories, "category", category, category.category_id, expected_version)

    def get_category_by_id(self, category_id: UUID) -> Category | None:
        """Return the category with this identifier, or ``None``.

        Args:
            category_id: The identifier of the category.

        Returns:
            The category row, or ``None`` when no category with this identifier is stored.
        """
        return self._first(Category, self._categories, category_id=category_id)

    def list_categories(self, *, enabled: bool | None = True) -> list[Category]:
        """Return the stored categories, ordered by name and then by identifier.

        Args:
            enabled: ``True`` (the default) returns only the enabled categories, ``False`` only the
                disabled ones, and ``None`` all of them.

        Returns:
            The matching categories, ordered by ``(name ASC, category_id ASC)``. Empty when none
            match.
        """
        with _storage_errors():
            qs = self._categories.all()
            if enabled is not None:
                qs = qs.filter(enabled=enabled)
            return _CATEGORIES.read(qs.order_by("name", "category_id"))

    def delete_category(self, category_id: UUID) -> bool:
        """Delete a category and every link that names it, in one transaction.

        The links deleted with it are its parent links, as child and as parent, and its
        category links. ``on_delete=CASCADE`` deletes them, inside the transaction that Django opens
        for the delete.

        Args:
            category_id: The identifier of the category to delete.

        Returns:
            ``True`` if the category was stored and is deleted. ``False`` if it was not stored.

        Raises:
            TaxomeshRepositoryError: On a database error.
        """
        return self._delete(self._categories, category_id=category_id)

    # ------------------------------------------------------------------
    # Item CRUD
    # ------------------------------------------------------------------

    def save_item(self, item: Item, *, expected_version: int | None = None) -> Item:
        """Store an item row: insert it, or replace the stored row with its identifier.

        The given row does not change.

        Args:
            item: The item row to store.
            expected_version: The version the stored row must be at, or ``None`` for no
                comparison. When it is given, the save is one ``UPDATE`` filtered on it, so the
                comparison and the write are one statement. A row count of zero is the conflict.

        Returns:
            The row as stored, with the version that the database assigned. The version is ``0``
            on an insert, and the replaced row's version plus one on an update.

        Raises:
            TaxomeshVersionConflictError: If ``expected_version`` is given and the stored row is
                not at it, or no row is stored.
            TaxomeshDuplicateSlugError: If ``item.slug`` is not empty and another item already
                has it.
            TaxomeshDuplicateExternalIdError: If ``item.external_id`` is not ``None`` and another
                item already has it.
            TaxomeshRepositoryError: On any other database error.
        """
        return self._save_versioned(self._items, "item", item, item.item_id, expected_version)

    def get_item_by_id(self, item_id: UUID) -> Item | None:
        """Return the item with this identifier, or ``None``.

        Args:
            item_id: The identifier of the item.

        Returns:
            The item row, or ``None`` when no item with this identifier is stored.
        """
        return self._first(Item, self._items, item_id=item_id)

    def list_items(self, *, enabled: bool | None = True) -> list[Item]:
        """Return the stored items, ordered by name and then by identifier.

        Args:
            enabled: ``True`` (the default) returns only the enabled items, ``False`` only the
                disabled ones, and ``None`` all of them.

        Returns:
            The matching items, ordered by ``(name ASC, item_id ASC)``. Empty when none match.
        """
        with _storage_errors():
            qs = self._items.all()
            if enabled is not None:
                qs = qs.filter(enabled=enabled)
            return _ITEMS.read(qs.order_by("name", "item_id"))

    def delete_item(self, item_id: UUID) -> bool:
        """Delete an item and every link that names it, in one transaction.

        The links deleted with it are its category links, its tag links and its relations at either
        end. ``on_delete=CASCADE`` deletes them, inside the transaction that Django opens for the
        delete.

        Args:
            item_id: The identifier of the item to delete.

        Returns:
            ``True`` if the item was stored and is deleted. ``False`` if it was not stored.

        Raises:
            TaxomeshRepositoryError: On a database error.
        """
        return self._delete(self._items, item_id=item_id)

    # ------------------------------------------------------------------
    # Tag CRUD
    # ------------------------------------------------------------------

    def save_tag(self, tag: Tag) -> None:
        """Store a tag row: insert it, or replace the stored row with its identifier.

        Args:
            tag: The tag row to store.

        Raises:
            TaxomeshRepositoryError: On a database error.
        """
        with _storage_errors():
            self._tags.update_or_create(
                tag_id=tag.tag_id,
                defaults={
                    "name": tag.name,
                    "metadata": tag.metadata,
                },
            )

    def get_tag_by_id(self, tag_id: UUID) -> Tag | None:
        """Return the tag with this identifier, or ``None``.

        Args:
            tag_id: The identifier of the tag.

        Returns:
            The tag row, or ``None`` when no tag with this identifier is stored.
        """
        return self._first(Tag, self._tags, tag_id=tag_id)

    def list_tags(self) -> list[Tag]:
        """Return every stored tag, in no fixed order.

        Returns:
            Every tag row, in the order that the database returns them. Empty when no tag is
            stored.
        """
        with _storage_errors():
            return _TAGS.read(self._tags.all())

    def get_many_tags_by_id(self, tag_ids: Collection[UUID]) -> Mapping[UUID, Tag]:
        """Return the tags whose ``tag_id`` is in ``tag_ids``.

        A ``tag_id__in`` query does the lookup, one for each part of ``tag_ids`` that the database
        accepts in one query. The repository does not read every tag and filter them in Python.

        Args:
            tag_ids: The identifiers of the tags to look up.

        Returns:
            A dict from the identifier of each stored tag to its row. The repository leaves out an
            identifier that names no stored tag, and raises no error.

        Raises:
            TaxomeshRepositoryError: On a database error.
        """
        return {row.tag_id: row for row in self._matching(_TAGS, self._tags, "tag_id__in", tag_ids)}

    def delete_tag(self, tag_id: UUID) -> bool:
        """Delete a tag and every link that names it, in one transaction.

        The links deleted with it are its tag links. ``on_delete=CASCADE`` deletes them, inside
        the transaction that Django opens for the delete.

        Args:
            tag_id: The identifier of the tag to delete.

        Returns:
            ``True`` if the tag was stored and is deleted. ``False`` if it was not stored.

        Raises:
            TaxomeshRepositoryError: On a database error.
        """
        return self._delete(self._tags, tag_id=tag_id)

    # ------------------------------------------------------------------
    # Tag ↔ Item links
    # ------------------------------------------------------------------

    def save_item_tag_link(self, link: ItemTagLink) -> None:
        """Store a tag link: the tag on the item. Nothing changes when the link is already stored.

        The link table holds one link for each ``(item_id, tag_id)``.

        Args:
            link: The tag link to store.

        Raises:
            TaxomeshRepositoryError: On a database error.
        """
        with _storage_errors():
            self._tag_links.get_or_create(tag_id=link.tag_id, item_id=link.item_id)

    def delete_item_tag_link(self, item_id: UUID, tag_id: UUID) -> bool:
        """Delete the tag link of this tag on this item.

        Args:
            item_id: The identifier of the item.
            tag_id: The identifier of the tag.

        Returns:
            ``True`` if the link was stored and is deleted. ``False`` if it was not stored.

        Raises:
            TaxomeshRepositoryError: On a database error.
        """
        return self._delete(self._tag_links, tag_id=tag_id, item_id=item_id)

    def list_item_tag_links(
        self,
        *,
        item_ids: Collection[UUID] | None = None,
        tag_ids: Collection[UUID] | None = None,
    ) -> list[ItemTagLink]:
        """Return the stored tag links, filtered by either end when a filter is given.

        The filters are part of the database query: the repository does not read every link and
        filter them in Python.

        Args:
            item_ids: When given, only the links whose ``item_id`` is in it. An empty collection
                returns ``[]``: it is not "no filter".
            tag_ids: When given, only the links whose ``tag_id`` is in it. An empty collection
                returns ``[]``: it is not "no filter". When both filters are given, a link must
                match both.

        Returns:
            The matching tag links, ordered by ``(item_id ASC, tag_id ASC)``.

        Raises:
            TaxomeshRepositoryError: On a database error.
        """
        with _storage_errors():
            qs = self._tag_links.order_by("item_id", "tag_id")
            batches = self._batches({"item_id__in": item_ids, "tag_id__in": tag_ids})
            rows = [row for lookups in batches for row in qs.filter(**lookups).values_list("item_id", "tag_id")]
        if len(batches) > 1:
            rows.sort()
        return [ItemTagLink(item_id=item_id, tag_id=tag_id) for item_id, tag_id in rows]

    # ------------------------------------------------------------------
    # Category parent links
    # ------------------------------------------------------------------

    def save_category_parent_link(self, link: CategoryParentLink) -> None:
        """Store a parent link: insert it, or update the stored one.

        When a link with the same ``(category_id, parent_category_id)`` is stored, the repository
        updates its ``sort_index``. It creates no second link.

        Args:
            link: The parent link to store.

        Raises:
            TaxomeshRepositoryError: On a database error.
        """
        with _storage_errors():
            self._parent_links.update_or_create(
                category_id=link.category_id,
                parent_category_id=link.parent_category_id,
                defaults={"sort_index": link.sort_index},
            )

    def save_category_parent_links(self, links: Collection[CategoryParentLink]) -> None:
        """Store each parent link as ``save_category_parent_link`` does, in one statement.

        A batch with more parameters than the database takes in one query runs as several
        statements, in one transaction. Django sends no ``pre_save`` or ``post_save`` signal for them.

        Args:
            links: The parent links to store. When it is empty, the repository runs no query. Of two with
                the same ``(category_id, parent_category_id)``, it stores the last.

        Raises:
            TaxomeshRepositoryError: On a database error. The repository writes nothing.
        """
        self._upsert_links(self._parent_links, ("category_id", "parent_category_id"), links)

    def list_category_parent_links(
        self,
        *,
        category_ids: Collection[UUID] | None = None,
        parent_category_ids: Collection[UUID] | None = None,
    ) -> list[CategoryParentLink]:
        """Return the stored parent links, filtered by either end when a filter is given.

        Both filters are part of the database query, as ``category_id__in`` and
        ``parent_category_id__in``. The repository runs as many queries as the database's limit on
        parameters needs. It does not read every link and filter them in Python.

        Args:
            category_ids: When given, only the links whose ``category_id`` is in it. An empty
                collection returns ``[]``: it is not "no filter". ``None`` (the default) applies no
                child filter.
            parent_category_ids: When given, only the links whose ``parent_category_id`` is in it.
                An empty collection returns ``[]``: it is not "no filter". ``None`` (the default)
                applies no parent filter. When both filters are given, a link must match both.

        Returns:
            The matching parent links, ordered by ``(parent_category_id ASC, sort_index ASC,
            category_id ASC)``.

        Raises:
            TaxomeshRepositoryError: On a database error.
        """
        order = ("parent_category_id", "sort_index", "category_id")
        with _storage_errors():
            qs = self._parent_links.order_by(*order)
            batches = self._batches({"category_id__in": category_ids, "parent_category_id__in": parent_category_ids})
            links = _PARENT_LINKS.read(*(qs.filter(**lookups) for lookups in batches))
        if len(batches) > 1:
            links.sort(key=attrgetter(*order))
        return links

    # ------------------------------------------------------------------
    # Item parent links
    # ------------------------------------------------------------------

    def save_item_category_link(self, link: ItemCategoryLink) -> None:
        """Store a category link: insert it, or update the stored one.

        When a category link with the same ``(item_id, category_id)`` is stored, the repository updates
        its ``sort_index``. It creates no second category link.

        Args:
            link: The category link to store.

        Raises:
            TaxomeshRepositoryError: On a database error.
        """
        with _storage_errors():
            self._item_category_links.update_or_create(
                item_id=link.item_id,
                category_id=link.category_id,
                defaults={"sort_index": link.sort_index},
            )

    def save_item_category_links(self, links: Collection[ItemCategoryLink]) -> None:
        """Store each category link as ``save_item_category_link`` does, in one statement.

        A batch with more parameters than the database takes in one query runs as several
        statements, in one transaction. Django sends no ``pre_save`` or ``post_save`` signal for them.

        Args:
            links: The category links to store. When it is empty, the repository runs no query. Of two with
                the same ``(item_id, category_id)``, it stores the last.

        Raises:
            TaxomeshRepositoryError: On a database error. The repository writes nothing.
        """
        self._upsert_links(self._item_category_links, ("item_id", "category_id"), links)

    def list_item_category_links(
        self,
        *,
        item_ids: Collection[UUID] | None = None,
        category_ids: Collection[UUID] | None = None,
    ) -> list[ItemCategoryLink]:
        """Return the stored category links, filtered by either end when a filter is given.

        The filters are part of the database query: the repository does not read every category link
        and filter them in Python.

        Args:
            item_ids: When given, only the category links whose ``item_id`` is in it.
            category_ids: When given, only the category links whose ``category_id`` is in it. An empty
                collection in either filter returns ``[]``: it is not "no filter". When both
                filters are given, a category link must match both.

        Returns:
            The matching category links, ordered by ``(category_id ASC, sort_index ASC, item_id ASC)``.

        Raises:
            TaxomeshRepositoryError: On a database error.
        """
        order = ("category_id", "sort_index", "item_id")
        with _storage_errors():
            qs = self._item_category_links.order_by(*order)
            batches = self._batches({"item_id__in": item_ids, "category_id__in": category_ids})
            links = _ITEM_CATEGORY_LINKS.read(*(qs.filter(**lookups) for lookups in batches))
        if len(batches) > 1:
            links.sort(key=attrgetter(*order))
        return links

    # ------------------------------------------------------------------
    # Link deletion
    # ------------------------------------------------------------------

    def delete_category_parent_link(self, category_id: UUID, parent_category_id: UUID) -> bool:
        """Delete the parent link of this category under this parent.

        Args:
            category_id: The identifier of the child category.
            parent_category_id: The identifier of the parent category.

        Returns:
            ``True`` if the link was stored and is deleted. ``False`` if it was not stored.

        Raises:
            TaxomeshRepositoryError: On a database error.
        """
        return self._delete(self._parent_links, category_id=category_id, parent_category_id=parent_category_id)

    def delete_item_category_link(self, item_id: UUID, category_id: UUID) -> bool:
        """Delete the category link of this item in this category.

        Args:
            item_id: The identifier of the item.
            category_id: The identifier of the category.

        Returns:
            ``True`` if the category link was stored and is deleted. ``False`` if it was not stored.

        Raises:
            TaxomeshRepositoryError: On a database error.
        """
        return self._delete(self._item_category_links, item_id=item_id, category_id=category_id)

    # ------------------------------------------------------------------
    # External-ID lookup
    # ------------------------------------------------------------------

    def get_item_by_external_id(self, external_id: str) -> Item | None:
        """Return the item with this external id, or ``None``.

        Args:
            external_id: The external id to look up, in its stored form: a ``str``, never ``None``.

        Returns:
            The item row, or ``None`` when no item has this external id.

        Raises:
            TaxomeshRepositoryError: On a database error.
        """
        return self._first(Item, self._items, external_id=external_id)

    def get_category_by_external_id(self, external_id: str) -> Category | None:
        """Return the category with this external id, or ``None``.

        Args:
            external_id: The external id to look up, in its stored form: a ``str``, never ``None``.

        Returns:
            The category row, or ``None`` when no category has this external id. The repository
            does not leave out the implicit root: the caller does.

        Raises:
            TaxomeshRepositoryError: On a database error.
        """
        return self._first(Category, self._categories, external_id=external_id)

    def get_many_items_by_id(
        self,
        item_ids: Collection[UUID],
        *,
        enabled: bool | None = None,
    ) -> Mapping[UUID, "Item"]:
        """Return the items whose ``item_id`` is in ``item_ids``.

        An ``item_id__in`` query does the lookup, one for each part of ``item_ids`` that the database
        accepts in one query. The repository does not read every item and filter them in Python.

        Args:
            item_ids: The identifiers of the items to look up, with no duplicates.
            enabled: ``True`` returns only the enabled items, ``False`` only the disabled ones, and
                ``None`` (the default) every matching item.

        Returns:
            A dict from the identifier of each stored item to its row. The repository leaves out
            an identifier that names no stored item, and raises no error.

        Raises:
            TaxomeshRepositoryError: On a database error.
        """
        rows = self._matching(_ITEMS, self._items, "item_id__in", item_ids, enabled)
        return {row.item_id: row for row in rows}

    def get_many_categories_by_id(
        self,
        category_ids: Collection[UUID],
        *,
        enabled: bool | None = None,
    ) -> Mapping[UUID, "Category"]:
        """Return the categories whose ``category_id`` is in ``category_ids``.

        A ``category_id__in`` query does the lookup, one for each part of ``category_ids`` that the
        database accepts in one query. The repository does not read every category and filter them
        in Python.

        Args:
            category_ids: The identifiers of the categories to look up, with no duplicates.
            enabled: ``True`` returns only the enabled categories, ``False`` only the disabled
                ones, and ``None`` (the default) every matching category.

        Returns:
            A dict from the identifier of each stored category to its row. The repository leaves
            out an identifier that names no stored category, and raises no error.

        Raises:
            TaxomeshRepositoryError: On a database error.
        """
        rows = self._matching(_CATEGORIES, self._categories, "category_id__in", category_ids, enabled)
        return {row.category_id: row for row in rows}

    def get_many_items_by_external_id(
        self,
        external_ids: Collection[str],
        *,
        enabled: bool | None = None,
    ) -> Mapping[str, "Item"]:
        """Return the items whose ``external_id`` is in ``external_ids``.

        Args:
            external_ids: The external ids to look up, in stored form, with no duplicates.
            enabled: ``True`` returns only the enabled items, ``False`` only the disabled ones, and
                ``None`` (the default) every matching item.

        Returns:
            A dict from the external id of each stored item to its row. The repository leaves out
            an external id that no stored item has, and raises no error.

        Raises:
            TaxomeshRepositoryError: On a database error.
        """
        rows = self._matching(_ITEMS, self._items, "external_id__in", external_ids, enabled)
        return {row.external_id: row for row in rows if row.external_id is not None}

    def get_many_item_ids_by_external_id(
        self,
        external_ids: Collection[str],
        *,
        enabled: bool | None = None,
    ) -> Mapping[str, UUID]:
        """Return the identifier of each item whose ``external_id`` is in ``external_ids``, and build no row.

        Args:
            external_ids: The external ids to look up, in stored form, with no duplicates.
            enabled: ``True`` returns only the enabled items, ``False`` only the disabled ones, and
                ``None`` (the default) every matching item.

        Returns:
            A dict from the external id of each stored item to its ``item_id``. The repository
            leaves out an external id that no stored item has, and raises no error.

        Raises:
            TaxomeshRepositoryError: On a database error.
        """
        return self._ids_by_external_id(self._items, "item_id", external_ids, enabled)

    def get_many_categories_by_external_id(
        self,
        external_ids: Collection[str],
        *,
        enabled: bool | None = None,
    ) -> Mapping[str, "Category"]:
        """Return the categories whose ``external_id`` is in ``external_ids``.

        The service leaves out the implicit root, and the repository does not: the repository
        returns the implicit root too when its external id matches.

        Args:
            external_ids: The external ids to look up, in stored form, with no duplicates.
            enabled: ``True`` returns only the enabled categories, ``False`` only the disabled
                ones, and ``None`` (the default) every matching category.

        Returns:
            A dict from the external id of each stored category to its row. The repository leaves
            out an external id that no stored category has, and raises no error.

        Raises:
            TaxomeshRepositoryError: On a database error.
        """
        rows = self._matching(_CATEGORIES, self._categories, "external_id__in", external_ids, enabled)
        return {row.external_id: row for row in rows if row.external_id is not None}

    def get_many_category_ids_by_external_id(
        self,
        external_ids: Collection[str],
        *,
        enabled: bool | None = None,
    ) -> Mapping[str, UUID]:
        """Return the identifier of each category whose ``external_id`` is in ``external_ids``, and build no row.

        The service leaves out the implicit root, and the repository does not: the repository
        returns the identifier of the implicit root too when its external id matches.

        Args:
            external_ids: The external ids to look up, in stored form, with no duplicates.
            enabled: ``True`` returns only the enabled categories, ``False`` only the disabled ones, and
                ``None`` (the default) every matching category.

        Returns:
            A dict from the external id of each stored category to its ``category_id``. The repository
            leaves out an external id that no stored category has, and raises no error.

        Raises:
            TaxomeshRepositoryError: On a database error.
        """
        return self._ids_by_external_id(self._categories, "category_id", external_ids, enabled)

    def get_item_by_slug(self, slug: str) -> Item | None:
        """Return the item with this slug, or ``None``.

        Args:
            slug: The slug to look up, which is not empty.

        Returns:
            The item row, or ``None`` when no item has this slug.
        """
        return self._first(Item, self._items, slug=slug)

    def get_category_by_slug(self, slug: str) -> Category | None:
        """Return the category with this slug, or ``None``.

        Args:
            slug: The slug to look up, which is not empty.

        Returns:
            The category row, or ``None`` when no category has this slug.
        """
        return self._first(Category, self._categories, slug=slug)

    def get_many_items_by_slug(self, slugs: Collection[str], *, enabled: bool | None = None) -> Mapping[str, Item]:
        """Return the items whose slug is in ``slugs``, keyed by slug.

        Args:
            slugs: The slugs to look up, none of them empty, with no duplicates.
            enabled: ``True`` returns only the enabled items, ``False`` only the disabled ones, and
                ``None`` (the default) every matching item.

        Returns:
            A dict from the slug of each stored item to its row. The dict leaves out a slug that no
            stored item has, and the method raises no error.

        Raises:
            TaxomeshRepositoryError: On a database error.
        """
        return {row.slug: row for row in self._matching(_ITEMS, self._items, "slug__in", slugs, enabled)}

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
            A dict from the slug of each stored category to its row. The dict leaves out a slug that no
            stored category has, and the method raises no error.

        Raises:
            TaxomeshRepositoryError: On a database error.
        """
        return {row.slug: row for row in self._matching(_CATEGORIES, self._categories, "slug__in", slugs, enabled)}

    # ------------------------------------------------------------------
    # Item relation links
    # ------------------------------------------------------------------

    def save_item_relation_link(self, link: ItemRelationLink) -> None:
        """Store a relation: insert it, or update the stored one.

        When a relation with the same ``(source_item_id, target_item_id, relation_type)`` is
        stored, the repository updates its ``sort_index`` and ``metadata``. It creates no second
        relation.

        Args:
            link: The relation to store.

        Raises:
            TaxomeshRepositoryError: On a database error.
        """
        with _storage_errors():
            self._relations.update_or_create(
                source_item_id=link.source_item_id,
                target_item_id=link.target_item_id,
                relation_type=link.relation_type,
                defaults={"sort_index": link.sort_index, "metadata": link.metadata},
            )

    def list_item_relation_links(
        self,
        item_ids: Collection[UUID],
        *,
        relation_types: Collection[str] | None = None,
        direction: Literal["outgoing", "incoming", "both"] = "outgoing",
    ) -> list[ItemRelationLink]:
        """Return the relations of the given items in one ORM query, by direction.

        ``"both"`` is one ``source OR target`` query, ``Q(...) | Q(...)``, and not two. So every
        direction reads the relations in one query, or in one for each part of ``item_ids`` that
        the database accepts in one query. The method does not cut the relation types: a caller
        passes a few.
        """
        from django.db.models import Q  # noqa: PLC0415

        require_relation_types(relation_types)
        id_list = list(item_ids)
        if not id_list:
            return []
        types = list(relation_types or ())
        queries: dict[str, tuple[tuple[str, ...], Callable[[list[object]], Q]]] = {
            "outgoing": (
                ("source_item_id", "relation_type", "sort_index", "target_item_id"),
                lambda ids: Q(source_item_id__in=ids),
            ),
            "incoming": (
                ("target_item_id", "relation_type", "sort_index", "source_item_id"),
                lambda ids: Q(target_item_id__in=ids),
            ),
            "both": (
                ("sort_index", "source_item_id", "target_item_id"),
                lambda ids: Q(source_item_id__in=ids) | Q(target_item_id__in=ids),
            ),
        }
        order, matching = queries[direction]
        with _storage_errors():
            qs = self._relations.order_by(*order)
            if types:
                qs = qs.filter(relation_type__in=types)
            batches = self._batches({"ids": id_list}, fixed=len(types), uses=2 if direction == "both" else 1)
            links = _RELATIONS.read(*(qs.filter(matching(part["ids"])) for part in batches))
        if len(batches) > 1:
            # The parts are read apart, and "both" reads a relation between two parts in each of them.
            unique = {(link.source_item_id, link.target_item_id, link.relation_type): link for link in links}
            links = sorted(unique.values(), key=attrgetter(*order))
        return links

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
            ``True`` if the relation was stored and is deleted. ``False`` if it was not stored.

        Raises:
            TaxomeshRepositoryError: On a database error.
        """
        return self._delete(
            self._relations, source_item_id=source_item_id, target_item_id=target_item_id, relation_type=relation_type
        )

    # ------------------------------------------------------------------
    # Pages: optional members of the port
    # ------------------------------------------------------------------

    def list_items_page(
        self,
        *,
        category_id: UUID | None = None,
        tag_id: UUID | None = None,
        enabled: bool | None = True,
        offset: int = 0,
        limit: int | None = None,
    ) -> list[Item]:
        """Return one page of the stored items, read in one query.

        The filters, ``enabled``, the order and the cut are part of the query, so the method builds
        only the rows of the page.

        Args:
            category_id: When given, only the items in this category, ordered by
                ``(sort_index ASC, item_id ASC)`` of their category links.
            tag_id: When given, only the items that have this tag.
            enabled: ``True`` (the default) returns only the enabled items, ``False`` only the
                disabled ones, and ``None`` all of them.
            offset: The position of the first row of the page. An offset above
                ``MAX_SQL_INTEGER`` returns ``[]`` with no query.
            limit: The most rows that the page holds. ``None`` (the default), or a page that ends
                past ``MAX_SQL_INTEGER``, reads to the end.

        Returns:
            The items of the page. Without ``category_id``, ordered by ``(name ASC, item_id ASC)``.

        Raises:
            TaxomeshRepositoryError: On a database error.
        """
        cut = _page_slice(offset, limit)
        if cut is None:
            return []
        with _storage_errors():
            if category_id is not None:
                item_category_links = self._item_category_links.filter(category_id=category_id)
                if tag_id is not None:
                    item_category_links = item_category_links.filter(item__tag_links__tag_id=tag_id)
                return _rows_of_links(item_category_links, "item", Item, enabled=enabled, cut=cut)
            items = self._items.all()
            if enabled is not None:
                items = items.filter(enabled=enabled)
            if tag_id is not None:
                items = items.filter(tag_links__tag_id=tag_id)
            return _ITEMS.read(items.order_by("name", "item_id")[cut])

    def list_categories_page(
        self,
        *,
        parent_category_id: UUID | None = None,
        item_id: UUID | None = None,
        enabled: bool | None = True,
        offset: int = 0,
        limit: int | None = None,
    ) -> list[Category]:
        """Return one page of the stored categories, without the implicit root, read in one query.

        The filter, ``enabled``, the order and the cut are part of the query, so the method builds
        only the rows of the page. The implicit root is the category named ``__root__`` that holds
        no parent link: every other category holds one, to a parent or to the root. The name alone
        is not enough. A database compares names under its collation, and under one that ignores
        case, ``__ROOT__`` matches the root's name: a valid category that
        holds a parent link. A child holds a parent link too, so the form by parent never meets the
        root.

        Args:
            parent_category_id: When given, only the children of this parent, ordered by
                ``(sort_index ASC, category_id ASC)`` of their parent links.
            item_id: When given, only the categories this item is in, ordered by
                ``(sort_index ASC, category_id ASC)`` of its category links.
            enabled: ``True`` (the default) returns only the enabled categories, ``False`` only the
                disabled ones, and ``None`` all of them.
            offset: The position of the first row of the page. An offset above
                ``MAX_SQL_INTEGER`` returns ``[]`` with no query.
            limit: The most rows that the page holds. ``None`` (the default), or a page that ends
                past ``MAX_SQL_INTEGER``, reads to the end.

        Returns:
            The categories of the page. With no filter, ordered by ``(name ASC, category_id ASC)``.

        Raises:
            ValueError: If both ``parent_category_id`` and ``item_id`` are given.
            TaxomeshRepositoryError: On a database error.
        """
        from taxomesh.contrib.django.models import _implicit_root  # noqa: PLC0415

        if parent_category_id is not None and item_id is not None:
            raise ValueError("Pass parent_category_id or item_id, not both")
        cut = _page_slice(offset, limit)
        if cut is None:
            return []
        with _storage_errors():
            if parent_category_id is not None:
                children = self._parent_links.filter(parent_category_id=parent_category_id)
                return _rows_of_links(children, "category", Category, enabled=enabled, cut=cut)
            if item_id is not None:
                item_category_links = self._item_category_links.filter(item_id=item_id).exclude(
                    _implicit_root("category__")
                )
                return _rows_of_links(item_category_links, "category", Category, enabled=enabled, cut=cut)
            categories = self._categories.exclude(_implicit_root())
            if enabled is not None:
                categories = categories.filter(enabled=enabled)
            return _CATEGORIES.read(categories.order_by("name", "category_id")[cut])

    # ------------------------------------------------------------------
    # Ordered item identifiers: optional members of the port
    # ------------------------------------------------------------------

    def list_item_ids_in_categories(self, category_ids: Sequence[UUID], *, enabled: bool | None = True) -> list[UUID]:
        """Return the identifiers of the items in these categories, each item once.

        The filters and the order inside each category are part of the query, which reads two columns
        and builds no row. The repository runs as many queries as the database's limit on parameters
        needs. Python puts the categories in the order given.

        Args:
            category_ids: The identifiers of the categories, in order.
            enabled: ``True`` (the default) keeps only the enabled items, ``False`` only the disabled
                ones, and ``None`` all of them.

        Returns:
            The identifiers, in the order of ``category_ids``, then by ``(sort_index ASC, item_id
            ASC)`` of the category links. An item takes the position of its first category link.

        Raises:
            TaxomeshRepositoryError: On a database error.
        """
        item_category_links = self._item_category_links.order_by("category_id", "sort_index", "item_id")
        if enabled is not None:
            item_category_links = item_category_links.filter(item__enabled=enabled)
        in_category: dict[UUID, list[UUID]] = {}
        with _storage_errors():
            for lookups in self._batches({"category_id__in": category_ids}, fixed=int(enabled is not None)):
                for category_id, item_id in item_category_links.filter(**lookups).values_list(
                    "category_id", "item_id"
                ):
                    in_category.setdefault(category_id, []).append(item_id)
        # ``dict.fromkeys`` keeps the insertion order, so each item keeps its first category link.
        return list(dict.fromkeys(item_id for cid in category_ids for item_id in in_category.get(cid, ())))

    # ------------------------------------------------------------------
    # The last link: optional members of the port
    # ------------------------------------------------------------------

    def get_last_item_category_link(self, category_id: UUID) -> ItemCategoryLink | None:
        """Return the category link of this category with the largest ``sort_index``, read in one query of one row.

        Args:
            category_id: The identifier of the category.

        Returns:
            The last category link, or ``None`` when the category holds no item or is not stored.

        Raises:
            TaxomeshRepositoryError: On a database error.
        """
        with _storage_errors():
            last = self._item_category_links.filter(category_id=category_id).order_by("-sort_index").first()
        return None if last is None else _row(ItemCategoryLink, last)

    def get_last_category_parent_link(self, parent_category_id: UUID) -> CategoryParentLink | None:
        """Return the link to this parent with the largest ``sort_index``, read in one query of one row.

        Args:
            parent_category_id: The identifier of the parent.

        Returns:
            The link of the last child, or ``None`` when the parent has no child or is not stored.

        Raises:
            TaxomeshRepositoryError: On a database error.
        """
        with _storage_errors():
            last = self._parent_links.filter(parent_category_id=parent_category_id).order_by("-sort_index").first()
        return None if last is None else _row(CategoryParentLink, last)

    # ------------------------------------------------------------------
    # The counts: optional members of the port
    # ------------------------------------------------------------------

    def count_items(
        self, *, category_id: UUID | None = None, tag_id: UUID | None = None, enabled: bool | None = True
    ) -> int:
        """Return the number of stored items that the filters and ``enabled`` keep, in one ``COUNT`` query.

        Args:
            category_id: When given, only the items in this category.
            tag_id: When given, only the items that have this tag.
            enabled: ``True`` (the default) counts only the enabled items, ``False`` only the
                disabled ones, and ``None`` all of them.

        Returns:
            The number of items.

        Raises:
            TaxomeshRepositoryError: On a database error.
        """
        # A category link and a tag link are each stored once for a pair, so no join repeats an item.
        with _storage_errors():
            if category_id is not None:
                item_category_links = self._item_category_links.filter(category_id=category_id)
                if tag_id is not None:
                    item_category_links = item_category_links.filter(item__tag_links__tag_id=tag_id)
                return _count(item_category_links, enabled, of="item__")
            return _count(
                self._items.all() if tag_id is None else self._items.filter(tag_links__tag_id=tag_id), enabled
            )

    def count_categories(
        self, *, parent_category_id: UUID | None = None, item_id: UUID | None = None, enabled: bool | None = True
    ) -> int:
        """Return the number of stored categories that the filter and ``enabled`` keep, in one ``COUNT`` query.

        The query leaves out the implicit root, as :meth:`list_categories_page` does.

        Args:
            parent_category_id: When given, only the children of this parent.
            item_id: When given, only the categories that this item is in.
            enabled: ``True`` (the default) counts only the enabled categories, ``False`` only the
                disabled ones, and ``None`` all of them.

        Returns:
            The number of categories.

        Raises:
            ValueError: If both ``parent_category_id`` and ``item_id`` are given.
            TaxomeshRepositoryError: On a database error.
        """
        from taxomesh.contrib.django.models import _implicit_root  # noqa: PLC0415

        if parent_category_id is not None and item_id is not None:
            raise ValueError("Pass parent_category_id or item_id, not both")
        with _storage_errors():
            if parent_category_id is not None:
                children = self._parent_links.filter(parent_category_id=parent_category_id)
                return _count(children, enabled, of="category__")
            if item_id is not None:
                item_category_links = self._item_category_links.filter(item_id=item_id).exclude(
                    _implicit_root("category__")
                )
                return _count(item_category_links, enabled, of="category__")
            return _count(self._categories.exclude(_implicit_root()), enabled)

    def count_tags(self) -> int:
        """Return the number of stored tags, in one ``COUNT`` query.

        Returns:
            The number of tags.

        Raises:
            TaxomeshRepositoryError: On a database error.
        """
        with _storage_errors():
            return self._tags.count()

    # ------------------------------------------------------------------
    # Categories by name: optional members of the port
    # ------------------------------------------------------------------

    def list_categories_by_name(self, name: str) -> list[Category]:
        """Return the stored categories with this name, ordered by identifier, read in one query.

        The database compares the names under its collation. So under one that ignores case,
        the result can hold a category named ``Jazz`` for ``jazz``.

        Args:
            name: The name to look up.

        Returns:
            The matching categories, enabled or not.

        Raises:
            TaxomeshRepositoryError: On a database error.
        """
        with _storage_errors():
            return _CATEGORIES.read(self._categories.filter(name=name).order_by("category_id"))

    # ------------------------------------------------------------------
    # Members for Django only, outside the port
    # ------------------------------------------------------------------

    def get_enabled_categories_queryset(self) -> "QuerySet[CategoryModel]":
        """Return a queryset of the enabled categories, without the implicit root, for the admin.

        The port does not have this member: it is for the Django ORM only, so a caller that needs
        it imports ``DjangoRepository``. The admin uses it for the category choices of its list
        filter and its ``categories`` field.

        The queryset keeps the rows with ``enabled=True``, and leaves out the category named
        ``__root__``, the implicit root.

        Returns:
            A lazy ``QuerySet[CategoryModel]`` that the caller can filter and order further.
            Building it reads nothing. When the caller evaluates it, Django raises a database
            error as its ``DatabaseError``.
        """
        from taxomesh.contrib.django.models import _implicit_root  # noqa: PLC0415

        return self._categories.filter(enabled=True).exclude(_implicit_root())
