"""The base class that the collection of each kind of entity inherits, and the checks that they share."""

from __future__ import annotations

import math
from abc import ABC, abstractmethod
from collections.abc import Callable, Collection, Container, Iterable, Iterator, Mapping, Sequence
from contextlib import contextmanager
from numbers import Integral
from typing import TYPE_CHECKING, ClassVar, Protocol, overload
from uuid import UUID

from pydantic import BaseModel, ValidationError

from taxomesh.application.optional_members import OptionalMembers
from taxomesh.domain.constants import MAX_METADATA_DEPTH
from taxomesh.domain.types import UNSET, ExternalId, normalise_external_id
from taxomesh.exceptions import (
    TaxomeshDuplicateExternalIdError,
    TaxomeshDuplicateSlugError,
    TaxomeshNotFoundError,
    TaxomeshValidationError,
)
from taxomesh.utils.memoize import ReadCache

if TYPE_CHECKING:  # pragma: no cover - import cycle broken for type checking only
    from taxomesh.application.service import TaxomeshService


def _normalise_external_ids(external_ids: ExternalId | Collection[ExternalId]) -> tuple[str, ...]:
    """Convert each external id by the one rule, remove duplicates, and leave out ``None``, in the caller's order.

    One external id, as text, an integer, a UUID or ``None``, is one key. The function applies
    :func:`~taxomesh.domain.types.normalise_external_id` and nothing else. A write and a lookup use
    the same conversion, so a value written and a value looked up always get the same conversion.
    So the function keeps the surrounding whitespace and the empty string, as a write keeps them.
    ``None`` means *no match*, and the rule never gives the text ``"None"``, so it adds no key.
    A duplicate keeps its first place. The function reads ``external_ids`` once, so an iterator is
    read once, and ``strict`` checks the keys in the order that the caller gave.

    Raises:
        TypeError: If ``external_ids`` is ``bytes``, a ``bytearray`` or a ``memoryview``. Each is
            a collection of integers, and a lookup would look them up as their digits. Also if
            ``external_ids`` is neither one external id nor a collection, or an external id is not
            text, an integer, a UUID or ``None``.
    """
    if isinstance(external_ids, (bytes, bytearray, memoryview)):
        raise TypeError(
            f"external_ids must be an external id or a collection of them, not {type(external_ids).__name__}"
        )
    if external_ids is None or isinstance(external_ids, (str, int, Integral, UUID)):
        external_ids = (external_ids,)
    _require_collection("external_ids", external_ids)
    return _unique_stored_forms(external_ids)


def _unique_slugs(slugs: str | Collection[str], /) -> tuple[str, ...]:
    """Return each slug once, at its first place, and leave out the empty one, which is no slug.

    A ``str`` is one slug, never the collection of its letters. So is ``bytes``, which is then refused
    under its own name, and not under that of the integers in it.

    Raises:
        TypeError: If ``slugs`` is neither a slug nor a collection, or if one of them is not a ``str``.
    """
    if isinstance(slugs, (str, bytes)):
        slugs = (slugs,)
    _require_collection("slugs", slugs)
    unique = dict.fromkeys(slugs)
    for slug in unique:
        _require_text("slug", slug)
    return tuple(slug for slug in unique if slug)


def _ordered_external_ids(external_ids: object, /) -> tuple[str, ...]:
    """Convert the keys of a listing in the caller's order: each key once, at its first place, ``None`` left out.

    A listing's ``external_ids`` is an order, so it must be a ``Sequence``. A set, a mapping or an
    iterator holds no order of the caller's, and one external id is no order. A ``str`` is a
    ``Sequence``, but as one it would list its characters, so it is refused too. ``bytes``, a
    ``bytearray`` and a ``memoryview`` are sequences of integers, which a lookup would read as their
    digits. The function applies :func:`~taxomesh.domain.types.normalise_external_id`, the rule that
    writes use, to each element. Values with the same stored form, such as ``42`` and ``"42"``, are
    one key, which keeps the place of the first.

    Raises:
        TypeError: If ``external_ids`` is not a sequence, or is a ``str``, ``bytes``, a
            ``bytearray`` or a ``memoryview``. Also if an element is not text, an integer, a UUID
            or ``None``.
    """
    if isinstance(external_ids, (str, bytes, bytearray, memoryview)) or not isinstance(external_ids, Sequence):
        raise TypeError(f"external_ids must be a sequence of external ids, not {type(external_ids).__name__}")
    return _unique_stored_forms(external_ids)


def _unique_stored_forms(external_ids: Iterable[ExternalId], /) -> tuple[str, ...]:
    """Return the stored form of each external id, ``None`` left out, each once at its first place.

    The two conversions above call it after their own checks of the argument's type.

    Raises:
        TypeError: If an external id is not text, an integer, a UUID or ``None``.
    """
    return tuple(dict.fromkeys(text for text in map(normalise_external_id, external_ids) if text is not None))


@contextmanager
def _as_validation_error() -> Iterator[None]:
    """Raise the error that Python and this library use for what the model refuses, chained to pydantic's.

    This context manager wraps the collection code that builds a row or a link from a caller's
    values. So no public member raises pydantic's own error. An argument of the wrong type, such as
    a name that is not text, raises ``TypeError``, as ``int(None)`` does. A value of the right type
    that the model refuses raises ``TaxomeshValidationError``, as ``int("ten")`` raises
    ``ValueError``. Examples are a name over its maximum length and a sort index that reads
    ``"ten"``. The lax coercion of pydantic decides what the right type is, so ``"5"`` is a sort
    index of 5.

    A check that the model makes itself can raise one of this library's validation errors, as a
    relation's checks do. The caller gets that error. Every taxomesh validation error is a
    ``ValueError``, so pydantic reports it as its own and carries the original in the error's
    context.

    Raises:
        TypeError: If an argument is of a type the model does not take.
        TaxomeshValidationError: If the model refuses a value. If the model's own check raised a
            taxomesh validation error, the context manager raises that error.
    """
    try:
        yield
    except ValidationError as exc:
        raise _refusal(exc) from exc


def _refusal(exc: ValidationError) -> TaxomeshValidationError | TypeError:
    """Return the error to raise for a model's refusal, naming each refused field.

    If a model's own check raised a taxomesh error, the function returns that error. Otherwise an
    argument of the wrong type makes the result a ``TypeError``. For such an argument, pydantic
    names the error ``…_type``. Only the argument itself counts, so a key of the wrong type inside
    a ``metadata`` dict is a value that the dict holds.
    """
    details = exc.errors(include_url=False, include_input=False)
    for detail in details:
        raised = detail.get("ctx", {}).get("error")
        if isinstance(raised, TaxomeshValidationError):
            return raised
    reasons = "; ".join(
        f"{'.'.join(str(part) for part in detail['loc'])}: {detail['msg']}" if detail["loc"] else detail["msg"]
        for detail in details
    )
    if any(len(detail["loc"]) == 1 and detail["type"].endswith("_type") for detail in details):
        return TypeError(reasons)
    return TaxomeshValidationError(reasons)


def _require_plain_json(metadata: object, /) -> None:
    """Refuse metadata that is not plain JSON, before a member builds or writes anything.

    Plain JSON is a dict with ``str`` keys, a list or tuple, a ``str``, an ``int``, a finite
    ``float``, a ``bool`` or ``None``. The same holds at each of the levels that
    ``MAX_METADATA_DEPTH`` allows. Every backend can store these values, a tuple as a list.

    The model takes any mapping as a dict, so the function checks a mapping's contents as it checks
    a dict's. A ``metadata`` that is no mapping at all is the wrong type, which the model refuses.
    The check is where a caller's metadata comes in, not on the model. So a store that already holds
    another value still loads.

    Raises:
        TaxomeshValidationError: Naming the first value, or key, that is not plain JSON. Also if the
            metadata is nested deeper than the limit.
    """
    if isinstance(metadata, Mapping):
        problem = _not_json(dict(metadata), "metadata", {})
        if problem is not None:
            raise TaxomeshValidationError(problem)


def _not_json(value: object, where: str, open_containers: dict[int, str], /) -> str | None:  # noqa: PLR0911
    """Return why ``value``, found at ``where``, is not plain JSON, or ``None`` when it is.

    ``open_containers`` maps each dict, list and tuple on the path down to ``value`` to where the
    function found it, as ``json.dumps`` keeps its markers. A dict, a list or a tuple that the
    function meets again on its own path contains itself. One held twice side by side is not on its
    own path, and is plain JSON twice.
    """
    children: list[tuple[str, object]] = []
    if isinstance(value, float) and not math.isfinite(value):
        return f"{where} is {value!r}, which JSON cannot hold"
    if isinstance(value, dict | list | tuple) and id(value) in open_containers:
        return f"{open_containers[id(value)]} contains itself, which JSON cannot hold"
    if isinstance(value, dict | list | tuple) and len(open_containers) >= MAX_METADATA_DEPTH:
        return f"metadata is nested deeper than {MAX_METADATA_DEPTH} levels"
    if isinstance(value, dict):
        for key, item in value.items():
            if not isinstance(key, str):
                return f"{where} has the key {key!r}, which is not text"
            children.append((f"{where}[{key!r}]", item))
    elif isinstance(value, (list, tuple)):
        children = [(f"{where}[{index}]", item) for index, item in enumerate(value)]
    elif value is not None and not isinstance(value, (str, int, float)):
        return f"{where} is of type {type(value).__name__}, which is not JSON"
    if not children:
        return None
    open_containers[id(value)] = where
    try:
        return next(
            (problem for path, item in children if (problem := _not_json(item, path, open_containers)) is not None),
            None,
        )
    finally:
        del open_containers[id(value)]


def _require_enabled(enabled: object, /) -> None:
    """Refuse an ``enabled`` filter that is not ``True``, ``False`` or ``None``.

    A filter compares each row's state with the value, so any other value would match nothing and
    answer an empty result rather than raise.

    Raises:
        TypeError: If ``enabled`` is neither a ``bool`` nor ``None``.
    """
    if enabled is not None and not isinstance(enabled, bool):
        raise TypeError(f"enabled must be True, False or None, not {type(enabled).__name__}")


def _require_text(name: str, value: object, /) -> None:
    """Refuse an argument that must be text, before a member compares it with what is stored.

    Raises:
        TypeError: If ``value`` is not a ``str``.
    """
    if not isinstance(value, str):
        raise TypeError(f"{name} must be a str, not {type(value).__name__}")


def _require_version(expected_version: object, /) -> None:
    """Refuse an expected version that is neither an integer from 0 nor ``None``.

    Storage compares it with the stored row's version, so any other value would appear as a
    conflict, and not as the mistake that it is. ``True`` is the integer 1, as it is for ``limit``.

    Raises:
        TypeError: If ``expected_version`` is neither an ``int`` nor ``None``.
        TaxomeshValidationError: If ``expected_version`` is below 0, which no stored row is at.
    """
    if expected_version is None:
        return
    if not isinstance(expected_version, int):
        raise TypeError(f"expected_version must be an int or None, not {type(expected_version).__name__}")
    if expected_version < 0:
        raise TaxomeshValidationError(f"expected_version must be ≥ 0, got {expected_version}")


def _require_sequence(name: str, value: object, /) -> None:
    """Refuse an order that is not a sequence, before a member reads any element of it.

    A set or a mapping holds no order of the caller's. To store its iteration order would store an
    order that nobody gave. In the same way, ``random.sample`` refuses a set.

    Raises:
        TypeError: If ``value`` is not a ``Sequence``.
    """
    if not isinstance(value, Sequence):
        raise TypeError(f"{name} must be a sequence, not {type(value).__name__}")


def _require_no_repeat(kind: str, ids: Sequence[UUID], /) -> None:
    """Refuse an order that names one entity twice, before a member reads storage.

    An order holds each entity once. A row and its identifier name one entity, so the member passes
    the identifiers. The function reports the first identifier that comes again, in the order given.

    Args:
        kind: The noun that the message starts with, such as ``"Item"``.
        ids: The identifiers of the entities, in the order that the caller gave.

    Raises:
        TaxomeshValidationError: If an identifier is in ``ids`` twice.
    """
    seen: set[UUID] = set()
    for entity_id in ids:
        if entity_id in seen:
            raise TaxomeshValidationError(f"{kind} {entity_id} is given twice")
        seen.add(entity_id)


def _require_collection(name: str, value: object, /) -> None:
    """Refuse a batch argument that is neither one value nor a collection of them.

    A batch lookup takes one value as a one-item collection before this check, so what reaches it
    is meant as a collection. Anything Python cannot iterate would otherwise fail inside the
    lookup, with a message naming no argument.

    Raises:
        TypeError: If ``value`` is not iterable.
    """
    if not isinstance(value, Iterable):
        raise TypeError(f"{name} must be one value or a collection of them, not {type(value).__name__}")


def _require_limit(limit: object, /) -> None:
    """Refuse a result limit that is not an integer of at least 1.

    A float is the wrong type however many rows match. ``NaN``, which compares false with
    everything, would otherwise pass a range check and limit nothing.

    Raises:
        TypeError: If ``limit`` is not an ``int``.
        TaxomeshValidationError: If ``limit`` is less than 1.
    """
    if not isinstance(limit, int):
        raise TypeError(f"limit must be an int, not {type(limit).__name__}")
    if limit < 1:
        raise TaxomeshValidationError(f"limit must be ≥ 1, got {limit}")


def _require_page(limit: object, offset: object, /) -> None:
    """Refuse a page limit that is neither ``None`` nor an integer from 1, then an offset below 0 or not an int.

    The offset is the position of the first row of a page, and the first row is at 0. A float is
    the wrong type for either. ``True`` and ``False`` are the integers 1 and 0, as they are for the
    search ``limit``.

    Raises:
        TypeError: If ``limit`` is neither an ``int`` nor ``None``, or ``offset`` is not an ``int``.
        TaxomeshValidationError: If ``limit`` is less than 1, or ``offset`` is less than 0.
    """
    if limit is not None:
        _require_limit(limit)
    if not isinstance(offset, int):
        raise TypeError(f"offset must be an int, not {type(offset).__name__}")
    if offset < 0:
        raise TaxomeshValidationError(f"offset must be ≥ 0, got {offset}")


def _page[T](rows: Sequence[T], offset: int, limit: int | None, /) -> Sequence[T]:
    """Return the page of a listing: ``rows[offset:offset + limit]``, or ``rows[offset:]`` with no limit."""
    return rows[offset:] if limit is None else rows[offset : offset + limit]


def _given(fields: Mapping[str, object], /) -> dict[str, object]:
    """Return the fields an update was given a value for.

    ``UNSET`` keeps a field as it is, so the function leaves it out. ``None`` is not a value of any
    field passed here: each ``update`` handles ``external_id``, the one nullable field, itself. The
    check is here, and not in the model, because the model reads a stored ``None`` description as
    empty.

    Args:
        fields: Each field's argument, by name.

    Returns:
        The fields to change, with their new values.

    Raises:
        TypeError: If a field is ``None``, the wrong type for it, naming each such field.
    """
    refused = [name for name, value in fields.items() if value is None]
    if refused:
        raise TypeError("; ".join(f"{name} cannot be None: UNSET keeps the stored value" for name in refused))
    return {name: value for name, value in fields.items() if value is not UNSET}


class _Positioned(Protocol):
    """A link that holds a position among its siblings."""

    @property
    def sort_index(self) -> int: ...


def _position_among[L: _Positioned](siblings: Iterable[L], /, *, stored: Callable[[L], bool] | None = None) -> int:
    """Return where a link goes among its siblings when the caller gives no position.

    A stored link, the sibling that ``stored`` picks, keeps its position. A new link goes after the
    last: the largest position plus one, or 0 when there is no sibling. The function takes the
    largest position, and not the number of siblings. With a gap, or a position that a caller gave,
    the number can come before the last position.

    Args:
        siblings: The stored links of the same parent, category or source item, read inside the
            block of the write that adds the link.
        stored: Picks the link itself among the siblings, when it may be stored already.

    Returns:
        The position of the stored link, or the position after the last sibling.
    """
    last: int | None = None
    for sibling in siblings:
        if stored is not None and stored(sibling):
            return sibling.sort_index
        last = sibling.sort_index if last is None else max(last, sibling.sort_index)
    return 0 if last is None else last + 1


class _Switchable(Protocol):
    """A row with an enabled state: a category or an item."""

    @property
    def enabled(self) -> bool: ...


def _selects(enabled: bool | None, row: _Switchable, /) -> bool:
    """Return whether the ``enabled`` filter keeps this row. ``None`` keeps every row."""
    return enabled is None or row.enabled == enabled


def _in_order[R: _Switchable](
    ids: Iterable[UUID],
    rows: Mapping[UUID, R],
    enabled: bool | None,
    missing: Callable[[UUID], TaxomeshNotFoundError],
    /,
) -> tuple[R, ...]:
    """Return the row of each identifier, in the order given, that the ``enabled`` filter keeps.

    ``rows`` holds the stored rows with no ``enabled`` filter. So an identifier that is not in it
    names a row that is not stored. The function does not take a disabled row for a deleted one.

    Args:
        ids: The identifiers, in the order of the result.
        rows: The stored rows of those identifiers, keyed by identifier.
        enabled: ``True`` enabled only, ``False`` disabled only, ``None`` all.
        missing: Builds the not-found error of an identifier that is not in ``rows``.

    Returns:
        The rows that the filter keeps, in the order of ``ids``.

    Raises:
        TaxomeshNotFoundError: The error that ``missing`` builds, for the first identifier that
            is not in ``rows``.
    """
    selected: list[R] = []
    for row_id in ids:
        row = rows.get(row_id)
        if row is None:
            raise missing(row_id)
        if _selects(enabled, row):
            selected.append(row)
    return tuple(selected)


def _changed[R: BaseModel](row: R, changes: Mapping[str, object], /) -> R:
    """Return a new row with these fields changed, checked as a new row would be.

    ``model_copy(update=…)`` checks nothing, so a name past its limit would pass it. Instead, the
    function validates the new row from the original's fields, with each change in place of the
    original value. So every check that the model makes runs again. The function leaves the
    original as it was.

    Args:
        row: The row to change. The function does not modify it.
        changes: The new value of each field that changes.

    Returns:
        A new row of the same model.

    Raises:
        TypeError: If a change is of a type the model does not take, chained to pydantic's error.
        TaxomeshValidationError: If the model refuses a value, chained to pydantic's error.
    """
    with _as_validation_error():
        return type(row).model_validate({**row.model_dump(), **changes})


class EntityCollectionBase[T, K](ABC):
    """The stored rows of one kind of entity, reached as a Python container is reached.

    This base makes the law part of the structure:

        For an absent key, subscript raises. Anything named ``get*`` does not, unless the caller
        passes ``strict=True``.

    This class defines ``get`` and ``__contains__`` **once, here**, and both call the subclass's
    ``__getitem__``. So the three forms cannot disagree, as three forms written separately could.
    ``key in coll`` is true exactly when ``coll[key]`` does not raise, because it is the same call.

    It is **not** a ``collections.abc.Mapping``, for the following reason. ``Mapping`` requires an
    ``__iter__`` that yields keys, and builds ``keys()``, ``items()``, ``values()`` and ``==`` on
    it. To iterate a view, or to compare with another mapping, reads every row, and the call does
    not show that cost.

    ``__iter__`` and ``__reversed__`` are ``None``, not left undefined. Through Python's old
    sequence protocol, a class with ``__getitem__`` is iterable even with no ``__iter__``, and with
    ``__len__`` it is also reversible. Then ``iter()`` succeeds, and ``reversed()`` succeeds after
    it reads every row to take the length. The first ``next()`` calls ``coll[0]`` or
    ``coll[len(coll) - 1]``, which raises ``TypeError`` for an integer key that the caller did not
    give. Over an empty store, ``reversed()`` yields nothing. ``None`` makes ``iter()`` and
    ``reversed()`` raise ``TypeError`` immediately, as ``Mapping`` itself does for ``reversed()``.

    ``T`` is the row and ``K`` what names one: ``CategoryRef``, ``ItemRef`` or ``TagRef``, the row
    or its identifier. ``T`` is only in **return** positions and ``K`` only in parameters. So the
    class is covariant in ``T`` and contravariant in ``K``, and every concrete collection is a
    subtype of ``EntityCollectionBase[object, UUID]``. So one parametrized test can state the law
    for the three kinds of entity with no ``Any``, no cast and no ``type: ignore``. A ``T`` in a
    parameter would reverse that inference. That is also why :meth:`_all` returns ``Sequence[T]``
    and not the invariant ``list[T]``.

    A subclass sets :attr:`_not_found` to its own ``TaxomeshNotFoundError`` subclass. So a caller
    that catches the error of one kind never gets the error of another kind. A subclass also sets
    :attr:`_namespace` to the service attribute that a caller reaches it through, and :attr:`_kind`
    to the noun that its messages use.
    """

    _not_found: ClassVar[type[TaxomeshNotFoundError]]
    _namespace: ClassVar[str]
    _kind: ClassVar[str]
    __iter__: ClassVar[None] = None
    __reversed__: ClassVar[None] = None

    def __init__(self, service: TaxomeshService, *, cache: ReadCache, optional: OptionalMembers) -> None:
        """Bind the collection to the service that owns it.

        ``TaxomeshService.__init__`` builds the collections once, and a caller never constructs
        one, because the cache that a collection reads through is the service's.

        Args:
            service: The service that owns the collection. The collection keeps its public
                ``repository``, which a service never replaces, and reaches storage through it.
            cache: The service's cache, which holds this collection's memoized reads and which
                a write through this collection clears.
            optional: Which optional members of the port the repository has. The service looks
                for them once, so a listing, a write or a count does not look at each call.
        """
        self._service = service
        self._repo = service.repository
        self._cache = cache
        self._optional = optional

    def __repr__(self) -> str:
        """Return the expression that reaches this collection, and read no storage.

        The result is the attribute path, and not a constructor call, because a caller never
        constructs a collection directly.
        """
        return f"{self._service!r}.{self._namespace}"

    @abstractmethod
    def __getitem__(self, key: K, /) -> T:
        """Return the row this names, or raise.

        Each subclass implements it over the port's lookup of one row, and turns a miss into its
        own not-found error. The collection of categories does the same for the implicit root. This
        class builds the rest of the law on this one method.

        Args:
            key: The row, or its identifier. The method reads only the identifier.

        Returns:
            The stored row.

        Raises:
            TaxomeshNotFoundError: The subclass's own subclass of it, when the row is not stored.
            TypeError: If ``key`` is neither a row of this kind nor a ``UUID``.
        """

    @abstractmethod
    def _all(self) -> Sequence[T]:
        """Return every stored row, unfiltered."""

    @abstractmethod
    def _count_all(self) -> int | None:
        """Return how many rows :meth:`_all` returns, counted by storage, or ``None``.

        It is ``None`` when the repository has no optional member that counts rows of this kind.
        """

    @abstractmethod
    def _find(self, key_id: UUID, /) -> T | None:
        """Return the stored row with this identifier, read from storage, or ``None``."""

    def _missing(self, key_id: UUID, /) -> TaxomeshNotFoundError:
        """Return the not-found error of this kind for this identifier."""
        return self._not_found(f"{self._kind.capitalize()} not found: {key_id}")

    def _left_out(
        self, key: UUID | str, enabled: bool | None, /, key_name: str = "external id"
    ) -> TaxomeshNotFoundError:
        """Return the not-found error of this kind for a key that an answer given ``strict=True`` leaves out.

        The message names the key: an identifier as it is, and a text key by ``key_name`` and the
        ``repr`` of its stored form. It also names the ``enabled`` filter that the answer applied, so
        it never says that a stored row is not found without saying which filter left it out.
        """
        named = str(key) if isinstance(key, UUID) else f"{key_name} {key!r}"
        if enabled is None:
            return self._not_found(f"{self._kind.capitalize()} not found: {named}")
        state = "Enabled" if enabled else "Disabled"
        return self._not_found(f"{state} {self._kind} not found: {named}")

    def _require_answered(
        self,
        keys: Iterable[UUID | str],
        answered: Container[UUID | str],
        enabled: bool | None,
        /,
        key_name: str = "external id",
    ) -> None:
        """Raise for the first key, in the caller's order, that the answer leaves out: the check of ``strict=True``.

        Raises:
            TaxomeshNotFoundError: The error that :meth:`_left_out` builds.
        """
        for key in keys:
            if key not in answered:
                raise self._left_out(key, enabled, key_name)

    def _kept_ids(
        self, keys: tuple[str, ...], ordered_ids: Sequence[UUID | None], enabled: bool | None, strict: bool, /
    ) -> list[UUID]:
        """Return the identifiers of a listing given ``external_ids``: those of the keys that a row holds.

        ``ordered_ids`` holds the identifier of each key, in the order of the keys, or ``None`` for a
        key that the answer leaves out. With a true ``strict``, the method raises for the first such
        key, before any row is read.

        Raises:
            TaxomeshNotFoundError: With a true ``strict``, the error that :meth:`_left_out` builds.
        """
        if strict:
            self._require_answered(
                keys, {key for key, row_id in zip(keys, ordered_ids, strict=True) if row_id is not None}, enabled
            )
        return [row_id for row_id in ordered_ids if row_id is not None]

    def _require_page_kept(
        self,
        keys: tuple[str, ...],
        ordered_ids: Sequence[UUID | None],
        page: Sequence[UUID],
        kept: Container[UUID],
        enabled: bool | None,
        /,
    ) -> None:
        """Raise for the first key of a page whose row the read of the page's rows leaves out: ``strict=True``.

        The identifiers of the keys pass ``enabled`` when they are read. A row of the page can still
        fail it, when its state changed after that read, or when the per-row cache holds an older
        row. With a true ``strict``, such a row is a key that the answer leaves out.

        Raises:
            TaxomeshNotFoundError: The error that :meth:`_left_out` builds, for the key of that row.
        """
        key_of = {row_id: key for key, row_id in zip(keys, ordered_ids, strict=True) if row_id is not None}
        self._require_answered([key_of[row_id] for row_id in page], {key_of[r] for r in page if r in kept}, enabled)

    def _require_stored(self, key_id: UUID, /) -> T:
        """Return the stored row with this identifier, read from storage, or raise.

        A write calls it, and not subscript, because a write checks, and builds on, what it is
        about to change. So the write reads the stored state of a row that another service changed
        or deleted after this service read it. The cached ``_lookup`` of categories and items calls
        it on a miss.

        Raises:
            TaxomeshNotFoundError: The subclass's own subclass of it, when no row with this
                identifier is stored.
        """
        found = self._find(key_id)
        if found is None:
            raise self._missing(key_id)
        return found

    @contextmanager
    def _atomic(self, *, then: Callable[[], None] | None = None) -> Iterator[None]:
        """Run a member's storage writes in one ``atomic()`` block, then clear the service's cache.

        Every member that writes runs in one block, and makes inside it every read that its writes
        depend on. These reads cover the rows it names or builds on, and the slug and external id
        it checks. They also cover the links it checks or puts in order. The block keeps out every
        other block of the same store, so no other write comes between those reads and the writes.

        The method clears the service's cache, and calls ``then``, whether the writes end or fail.
        A read that another thread cached while the block was open may hold a write that the
        failed block took back.

        Args:
            then: The method calls it last. A member that changes rows passes the method that drops
                its search corpus.
        """
        try:
            with self._repo.atomic():
                yield
        finally:
            self._cache.clear()
            if then is not None:
                then()

    @abstractmethod
    def get_many(self, keys: K | Collection[K], /, *, strict: bool = False) -> Mapping[UUID, T]:
        """Return the rows these name, keyed by identifier.

        One row or identifier is one key, as ``str.startswith`` takes one prefix or a tuple of
        them.

        The method **leaves an absent key out of the result**: the key does not raise, and it does
        not appear with a ``None`` value. Either of those would make every caller write the same
        check, and ``get_many`` exists to remove that check. A caller that expects every key to be
        found passes ``strict=True``, and gets the not-found error instead, as ``zip(strict=True)``
        raises for iterables of different lengths.

        Args:
            keys: The row or identifier to look up, or a collection of them. A duplicate causes no
                error, and neither does an absent key unless ``strict`` is true.
            strict: When it is true, the method raises for the first key, in the order given, that
                the result leaves out. Read as ``if strict:``. ``False`` (the default) raises
                nothing.

        Returns:
            A mapping of identifier to row, with only the keys that the method found.

        Raises:
            TaxomeshNotFoundError: The subclass's own subclass of it, when ``strict`` is true and
                the result leaves a key out.
            TypeError: If ``keys`` is neither one key nor a collection, or a key is neither a row
                of this kind nor a ``UUID``.
        """

    @abstractmethod
    def delete(self, key: K, /) -> None:
        """Delete the row this names.

        Args:
            key: The row to delete, or its identifier.

        Raises:
            TaxomeshNotFoundError: The subclass's own subclass of it, when the row is not stored.
            TypeError: If ``key`` is neither a row of this kind nor a ``UUID``.
        """

    @overload
    def get(self, key: K, /) -> T | None: ...

    @overload
    def get[D](self, key: K, default: D, /) -> T | D: ...

    def get[D](self, key: K, default: D | None = None, /) -> T | D | None:
        """Return the row this names, or a default instead of raising.

        This form and subscript exist for two different questions. ``coll[key]`` asks for a row
        that must be stored, and ``coll.get(key)`` asks *whether* it is stored. Both parameters are
        positional-only, as on ``dict``.

        Args:
            key: The row, or its identifier.
            default: The value that the method returns when the row is absent. Defaults to
                ``None``.

        Returns:
            The stored row, or ``default`` when the row is not stored.

        Raises:
            TypeError: If ``key`` is neither a row of this kind nor a ``UUID``: a wrong type is
                not an absence.
        """
        try:
            return self[key]
        except self._not_found:
            return default

    def __contains__(self, key: K) -> bool:
        """Return whether the row this names is stored.

        Args:
            key: The row, or its identifier.

        Returns:
            ``True`` exactly when ``self[key]`` would not raise a not-found error.

        Raises:
            TypeError: If ``key`` is neither a row of this kind nor a ``UUID``.
        """
        try:
            self[key]
        except self._not_found:
            return False
        return True

    def __len__(self) -> int:
        """Return how many rows are stored, counting the same rows that ``in`` finds.

        Note:
            Every call reads storage, never the cache. A repository that has the optional count
            of its kind, as each of the three that taxomesh ships does, counts the rows itself. On
            any other repository, this method reads every stored row and counts them. A truth test,
            ``if coll:``, calls this method as well.

        Returns:
            The number of stored rows, unfiltered by enabled state.
        """
        counted = self._count_all()
        return len(self._all()) if counted is None else counted

    def __delitem__(self, key: K, /) -> None:
        """Delete the row this names: the same operation as :meth:`delete`.

        Args:
            key: The row to delete, or its identifier.

        Raises:
            TaxomeshNotFoundError: The subclass's own subclass of it, when the row is not stored.
            TypeError: If ``key`` is neither a row of this kind nor a ``UUID``.
        """
        self.delete(key)


class _UniqueKeysCollection[T, K](EntityCollectionBase[T, K]):
    """The base of the collections whose rows have a slug and an external id, with the checks of those keys.

    A category and an item each have a slug and an external id, unique among rows of their kind. A
    subclass answers which stored row, if any, already has a key. Both checks read storage, never
    the cache, inside the ``atomic()`` block of the write that calls them. Both let a row keep its
    own key: ``own_id`` is the identifier of the row that the write saves.
    """

    @abstractmethod
    def _ordered_ids(self, keys: tuple[str, ...], enabled: bool | None, /) -> tuple[UUID | None, ...]:
        """Return the identifier of each key, in key order, or ``None`` for a key that the listing leaves out.

        Each subclass memoizes it on its own method, so the entries of items and categories never meet
        in the service's one cache.
        """

    @abstractmethod
    def _kept_rows_of_page(self, page: Sequence[UUID], enabled: bool | None, /) -> Mapping[UUID, T]:
        """Return the rows of a page that are stored and that ``enabled`` keeps, keyed by identifier."""

    def _listing_of_keys(
        self, keys: tuple[str, ...], enabled: bool | None, strict: bool, offset: int, limit: int | None, /
    ) -> Sequence[T]:
        """The listing of ``list`` given ``external_ids``: the page of the keys' identifiers, then its rows.

        The identifiers come from :meth:`_ordered_ids`, the rows from :meth:`_kept_rows_of_page`. A
        row that the read of the rows does not keep is left out: another writer deleted it, or its
        state no longer passes ``enabled``. With a true ``strict``, its key raises instead.
        """
        if not keys:
            return ()
        ordered_ids = self._ordered_ids(keys, enabled)
        page = _page(self._kept_ids(keys, ordered_ids, enabled, strict), offset, limit)
        if not page:
            return ()
        kept = self._kept_rows_of_page(page, enabled)
        if strict and len(kept) < len(page):
            self._require_page_kept(keys, ordered_ids, page, kept, enabled)
        return tuple(kept[row_id] for row_id in page if row_id in kept)

    def _count_of_keys(self, keys: tuple[str, ...], enabled: bool | None, strict: bool, /) -> int:
        """The count of ``count`` given ``external_ids``: the number of keys whose identifier the listing keeps."""
        return len(self._kept_ids(keys, self._ordered_ids(keys, enabled), enabled, strict)) if keys else 0

    @abstractmethod
    def _holder_of_slug(self, slug: str) -> UUID | None:
        """Return the identifier of the stored row that has this slug, or ``None``."""

    @abstractmethod
    def _holder_of_external_id(self, external_id: str) -> UUID | None:
        """Return the identifier of the stored row that has this external id, or ``None``."""

    def _require_free_slug(self, slug: str, own_id: UUID | None = None) -> None:
        """Refuse a slug that another stored row has. The empty slug is no slug, so it is free.

        Raises:
            TaxomeshDuplicateSlugError: If a row other than ``own_id`` has the slug.
        """
        if slug:
            holder = self._holder_of_slug(slug)
            if holder is not None and holder != own_id:
                raise TaxomeshDuplicateSlugError(f"Slug '{slug}' is already used by another {self._kind}")

    def _require_free_external_id(self, external_id: str | None, own_id: UUID) -> None:
        """Refuse an external id that another stored row has. ``None`` is no external id, so it is free.

        Raises:
            TaxomeshDuplicateExternalIdError: If a row other than ``own_id`` has the external id.
        """
        if external_id is not None:
            holder = self._holder_of_external_id(external_id)
            if holder is not None and holder != own_id:
                raise TaxomeshDuplicateExternalIdError(
                    f"External id {external_id!r} is already used by another {self._kind}"
                )
