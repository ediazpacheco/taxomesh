"""Multi-parent category graphs for Python with dict-like collections, ordered item placements, and typed relations.

taxomesh gives a multi-parent category graph a Python stdlib-style interface: categories, items and
tags take subscript, get, in, len and del as a dict does. The graph is stored in a YAML file, a JSON
file, the Django ORM or a backend of your own.

You place items in categories, tag them, and relate them to other items. A category has its own sort
index under each parent, and an item under each category. A storage backend of your own implements
``TaxomeshRepositoryBase``. It may also implement ``TaxomeshPagedRepositoryBase`` to read a page in storage,
``TaxomeshItemIdsRepositoryBase`` to order the items of a recursive page there,
``TaxomeshBatchRepositoryBase`` to store many links in one write,
``TaxomeshLastLinkRepositoryBase`` to find the last item or child of a category in storage,
``TaxomeshCountRepositoryBase`` to count rows without listing them, and
``TaxomeshCategoryNameRepositoryBase`` to find the categories of one name in storage.
"""

import logging
from importlib.metadata import version

from taxomesh.application.service import TaxomeshService
from taxomesh.domain.graph import CategoryNode, TaxomeshGraph
from taxomesh.domain.info import RepositoryInfo, TaxomeshInfo
from taxomesh.domain.models import (
    Category,
    CategoryParentLink,
    Item,
    ItemParentLink,
    ItemRelationLink,
    ItemTagLink,
    Tag,
)
from taxomesh.domain.refs import CategoryRef, ItemRef, TagRef
from taxomesh.domain.related import RelatedItems
from taxomesh.domain.types import UNSET, Direction, ExternalId, UnsetType
from taxomesh.exceptions import (
    TaxomeshCategoryNotFoundError,
    TaxomeshConfigError,
    TaxomeshCyclicDependencyError,
    TaxomeshDuplicateSlugError,
    TaxomeshError,
    TaxomeshExternalIdConflictError,
    TaxomeshItemNotFoundError,
    TaxomeshNotFoundError,
    TaxomeshRelationError,
    TaxomeshRepositoryError,
    TaxomeshRootCategoryError,
    TaxomeshTagNotFoundError,
    TaxomeshValidationError,
    TaxomeshVersionConflictError,
)
from taxomesh.ports.repository import (
    TaxomeshBatchRepositoryBase,
    TaxomeshCategoryNameRepositoryBase,
    TaxomeshCountRepositoryBase,
    TaxomeshItemIdsRepositoryBase,
    TaxomeshLastLinkRepositoryBase,
    TaxomeshPagedRepositoryBase,
    TaxomeshRepositoryBase,
)

__version__ = version("taxomesh")

# When no handler is found, Python's last-resort handler writes each WARNING log record to stderr.
# This NullHandler stops that, so no log record is written until the application configures logging.
logging.getLogger("taxomesh").addHandler(logging.NullHandler())

__all__ = [
    # Service
    "TaxomeshService",
    # Exceptions — the full hierarchy
    "TaxomeshError",
    "TaxomeshNotFoundError",
    "TaxomeshCategoryNotFoundError",
    "TaxomeshItemNotFoundError",
    "TaxomeshTagNotFoundError",
    "TaxomeshValidationError",
    "TaxomeshCyclicDependencyError",
    "TaxomeshDuplicateSlugError",
    "TaxomeshExternalIdConflictError",
    "TaxomeshRelationError",
    "TaxomeshRepositoryError",
    "TaxomeshConfigError",
    "TaxomeshRootCategoryError",
    "TaxomeshVersionConflictError",
    # Domain models
    "Category",
    "Item",
    "Tag",
    "CategoryParentLink",
    "ItemParentLink",
    "ItemRelationLink",
    "ItemTagLink",
    # Read models
    "TaxomeshGraph",
    "CategoryNode",
    "RelatedItems",
    "TaxomeshInfo",
    "RepositoryInfo",
    # Repository port, and its optional extensions
    "TaxomeshRepositoryBase",
    "TaxomeshPagedRepositoryBase",
    "TaxomeshItemIdsRepositoryBase",
    "TaxomeshBatchRepositoryBase",
    "TaxomeshCategoryNameRepositoryBase",
    "TaxomeshCountRepositoryBase",
    "TaxomeshLastLinkRepositoryBase",
    # Public types
    "ExternalId",
    "UnsetType",
    "UNSET",
    "Direction",
    "CategoryRef",
    "ItemRef",
    "TagRef",
]
