"""The required members of the port that an object lacks.

``TaxomeshRepositoryBase`` declares the members that every repository has. ``TaxomeshService`` asks
this module, when it is built, which of them its repository lacks, and raises for one that lacks any.
"""

from inspect import getattr_static
from typing import Final, get_protocol_members

from taxomesh.ports.repository import TaxomeshRepositoryBase

# The names of the members of the port, in alphabetical order. They are read from the protocol when
# the module is imported, so the port is the only list of its members.
MEMBERS: Final = tuple(sorted(get_protocol_members(TaxomeshRepositoryBase)))
_PROPERTIES: Final = frozenset(name for name in MEMBERS if isinstance(vars(TaxomeshRepositoryBase)[name], property))
_ABSENT: Final = object()


def _has(repository: object, name: str, /) -> bool:
    """Return whether the object has the member of the port of this name.

    A method is a callable attribute of that name. ``getattr`` also finds one that ``__getattr__``
    gives, which ``isinstance`` does not.

    A property is an attribute of that name. The function first looks without running anything, so
    it reads no property that the class defines. It reads the attribute only when the class and
    the instance hold none of that name, which is how it finds one that ``__getattr__`` gives.
    """
    if name not in _PROPERTIES:
        return callable(getattr(repository, name, None))
    return getattr_static(repository, name, _ABSENT) is not _ABSENT or hasattr(repository, name)


def missing_members(repository: object, /) -> tuple[str, ...]:
    """Return the names of the members of the port that the object lacks.

    Args:
        repository: Any object, such as what a caller gives ``TaxomeshService`` as its repository.

    Returns:
        The names in alphabetical order. An empty tuple when the object has every member.
    """
    return tuple(name for name in MEMBERS if not _has(repository, name))
