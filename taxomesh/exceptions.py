"""The errors of the taxomesh library.

Every error class inherits ``TaxomeshError``, so the caller can catch one class, a branch of the
tree, or every error at once. Each class name starts with ``Taxomesh``, so the name tells which
library raised it.

Two branches are also standard exceptions, so a caller who knows only the standard library catches
them. A not-found error is a ``KeyError``, as for an absent key of a ``dict``. A validation error
is a ``ValueError``, as ``int("x")`` raises.
"""


class TaxomeshError(Exception):
    """The base class of every taxomesh error."""


class TaxomeshNotFoundError(TaxomeshError, KeyError):
    """Raised when a key, a subject or a filter names an entity that is not stored.

    Also a ``KeyError``, so ``except KeyError`` catches it from ``coll[key]`` as it does from a
    ``dict``.
    """

    def __str__(self) -> str:
        """Return the message as written, without the quotes that ``KeyError`` puts around it."""
        return BaseException.__str__(self)


class TaxomeshCategoryNotFoundError(TaxomeshNotFoundError):
    """Raised when an identifier names a category that is not stored.

    Also raised for the identifier of the implicit root, and for a stored category that a graph
    snapshot does not hold. A member given ``strict=True`` raises it for a key that its answer
    leaves out: an identifier or an external id. The message then names the key, and the
    ``enabled`` filter when it is not ``None``.
    """


class TaxomeshItemNotFoundError(TaxomeshNotFoundError):
    """Raised when an identifier names an item that is not stored.

    A member given ``strict=True`` raises it for a key that its answer leaves out: an identifier or
    an external id. The message then names the key, and the ``enabled`` filter when it is not
    ``None``.
    """


class TaxomeshTagNotFoundError(TaxomeshNotFoundError):
    """Raised when an identifier names a tag that is not stored, also by ``tags.get_many(..., strict=True)``."""


class TaxomeshValidationError(TaxomeshError, ValueError):
    """Raised when a value of the right type is refused.

    Also a ``ValueError``, so ``except ValueError`` catches a refused value or argument.
    """


class TaxomeshCyclicDependencyError(TaxomeshValidationError):
    """Raised when a parent link would make a cycle in the category graph.

    A category that would be its own parent is the shortest cycle.
    """


class TaxomeshRelationError(TaxomeshValidationError):
    """Raised when an item-to-item relation is not valid.

    Two cases: the source and the target are the same item, or the relation type is empty or
    only whitespace.
    """


class TaxomeshDuplicateSlugError(TaxomeshValidationError):
    """Raised when another entity of the same kind already has the slug, which is not empty."""


class TaxomeshRepositoryError(TaxomeshError):
    """Raised when a repository cannot read or write its storage.

    The causes include:

    - A file that the repository cannot read, parse or write.
    - A path that is a directory.
    - A file that another writer changed after the repository read it.
    - Django that is not installed or not configured.
    - A database error that Django raises.

    Every member of ``DjangoRepository``, reads included, raises this error for a ``DatabaseError``,
    with the database's error as its cause.
    """


class TaxomeshConfigError(TaxomeshError):
    """Raised when a ``taxomesh.toml`` cannot be read or parsed, or holds a value that is not accepted.

    Such a value is of the wrong type, or it is a repository type that taxomesh does not support.
    For a value of the wrong type, the message names its key.
    """


class TaxomeshReservedNameError(TaxomeshValidationError):
    """Raised when a category would have the reserved name of the implicit root, on create or on rename."""


class TaxomeshDuplicateExternalIdError(TaxomeshValidationError):
    """Raised when another entity of the same kind already has the external id, which is not ``None``."""


class TaxomeshVersionConflictError(TaxomeshError):
    """Raised when an update expects the stored row at a version that it is no longer at.

    It is a ``TaxomeshError`` and not a validation error. The request was valid, and the stored row
    changed after the caller read it. To continue, read the row again and update it with its new
    version. Through the service, a row deleted in between raises its not-found error instead.
    Through the port, a save that expects a version of a row that is not stored raises this error.
    """
