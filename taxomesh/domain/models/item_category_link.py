"""ItemCategoryLink domain model."""

from uuid import UUID

from taxomesh.domain.models.base import ModelBase


class ItemCategoryLink(ModelBase):
    """A category link: one item in one category. ``add_to_category`` stores one.

    Attributes:
        item_id: The item.
        category_id: The category it is in.
        sort_index: The item's position among the category's items, lower first, as ``reorder``
            and ``move`` set it.
    """

    item_id: UUID
    category_id: UUID
    sort_index: int = 0

    def __str__(self) -> str:
        """Return the item in its category and its position, such as ``<id> in <id> (sort_index: 0)``."""
        return f"{self.item_id} in {self.category_id} (sort_index: {self.sort_index})"
