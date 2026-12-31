"""ItemRelationLink domain model."""

from typing import Annotated
from uuid import UUID

from pydantic import Field, field_validator, model_validator

from taxomesh.domain.constants import RELATION_TYPE_MAX_LENGTH
from taxomesh.domain.models.base import MetadataModelBase
from taxomesh.domain.types import FrozenDict, Metadata, normalise_relation_type
from taxomesh.exceptions import TaxomeshInvalidRelationError


class ItemRelationLink(MetadataModelBase):
    """A relation: a directed, typed link from a source item to a target item.

    The triple ``(source_item_id, target_item_id, relation_type)`` is the key of a relation: two
    links with the same triple are the same link. The model strips ``relation_type`` and puts it in
    lowercase, so the caller can give it in any case.

    Attributes:
        source_item_id: The item the relation goes from.
        target_item_id: The item the relation goes to. It is never the source.
        relation_type: Your own label for the relation, at most ``RELATION_TYPE_MAX_LENGTH``
            characters, stored stripped and in lowercase.
        sort_index: The relation's position among the item's relations, lower first.
        metadata: Plain JSON. It is frozen at every level.
    """

    source_item_id: UUID
    target_item_id: UUID
    relation_type: Annotated[str, Field(max_length=RELATION_TYPE_MAX_LENGTH)]
    sort_index: int = 0
    metadata: Metadata = Field(default_factory=FrozenDict)

    def __str__(self) -> str:
        """Return the relation as the command line prints it, such as ``<id> --[covers]--> <id> (sort_index: 0)``.

        The text leaves out the metadata. ``repr()`` shows every field.
        """
        relation = f"{self.source_item_id} --[{self.relation_type}]--> {self.target_item_id}"
        return f"{relation} (sort_index: {self.sort_index})"

    @field_validator("relation_type", mode="before")
    @classmethod
    def _normalise_relation_type(cls, v: object) -> str:
        """Strip the relation type and put it in lowercase, before the field is validated.

        Args:
            v: The value given for the field.

        Returns:
            The stripped text, in lowercase.

        Raises:
            TypeError: If the value is not a string.
            TaxomeshInvalidRelationError: If the string is empty after stripping whitespace.
        """
        if not isinstance(v, str):
            raise TypeError(f"relation_type must be a str, not {type(v).__name__}")
        normalised = normalise_relation_type(v)
        if not normalised:
            raise TaxomeshInvalidRelationError("relation_type must not be empty or whitespace-only")
        return normalised

    @model_validator(mode="after")
    def _reject_self_relation(self) -> "ItemRelationLink":
        """Refuse a relation from an item to itself.

        Returns:
            This link, when it is valid.

        Raises:
            TaxomeshInvalidRelationError: If ``source_item_id`` equals ``target_item_id``.
        """
        if self.source_item_id == self.target_item_id:
            raise TaxomeshInvalidRelationError(
                "An item cannot be related to itself: source_item_id and target_item_id are both "
                f"{self.source_item_id}"
            )
        return self
