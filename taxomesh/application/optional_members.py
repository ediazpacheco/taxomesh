"""The optional members of the port that one repository has.

``TaxomeshOptionalRepositoryBase`` declares the members that a backend may implement beside the
port. ``TaxomeshService`` builds one ``OptionalMembers`` over its repository. A collection asks it
whether the repository has a member, and then calls the member on ``repository``, or uses its
fallback.
"""

from typing import cast

from taxomesh.ports.repository import TaxomeshOptionalRepositoryBase, TaxomeshRepositoryBase


def _has(repository: TaxomeshRepositoryBase, name: str, /) -> bool:
    """Return whether the repository has a callable attribute of this name.

    ``getattr`` also finds a member that ``__getattr__`` gives, which ``isinstance`` does not.
    """
    return callable(getattr(repository, name, None))


class OptionalMembers:
    """Which optional members of the port one repository has, and the repository typed with them.

    The class looks for each member by itself, once, when it is built. So a repository may have any
    of the members and lack the others, and a member that it gains later is not seen. Each attribute
    but ``repository`` has the name of a member of ``TaxomeshOptionalRepositoryBase``, and says
    whether the repository has that member. A test holds the two sets of names equal.

    Attributes:
        repository: The repository of the service, typed with the optional members. Call a member
            on it only when the attribute of that name is true.
    """

    def __init__(self, repository: TaxomeshRepositoryBase, /) -> None:
        """Find the optional members that the repository has.

        Args:
            repository: The repository of the service.
        """
        # The cast gives the repository the type of the optional members, so mypy checks every call
        # that the service makes of one. The code calls a member only when its attribute is true.
        self.repository = cast("TaxomeshOptionalRepositoryBase", repository)
        self.list_items_page = _has(repository, "list_items_page")
        self.list_categories_page = _has(repository, "list_categories_page")
        self.list_item_ids_in_categories = _has(repository, "list_item_ids_in_categories")
        self.save_item_category_links = _has(repository, "save_item_category_links")
        self.save_category_parent_links = _has(repository, "save_category_parent_links")
        self.find_last_item_category_link = _has(repository, "find_last_item_category_link")
        self.find_last_category_parent_link = _has(repository, "find_last_category_parent_link")
        self.count_items = _has(repository, "count_items")
        self.count_categories = _has(repository, "count_categories")
        self.count_tags = _has(repository, "count_tags")
        self.list_categories_by_name = _has(repository, "list_categories_by_name")
