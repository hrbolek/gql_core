import uuid

from sqlalchemy import ForeignKey, String
from sqlalchemy.orm import Mapped, mapped_column, relationship

from .ItemModel import ItemModel


class ItemTypeModel(ItemModel):
    """Named type of an item.

    Joined-table subclass of ``ItemModel``: the row lives in ``items`` and the
    type specific part in ``item_types``, sharing the primary key. Because a
    type is an item, it inherits ``roles``, ``parent`` and ``children``, so
    permissions can be derived from a type exactly like from an item.

    The type tree is the item tree restricted to types, so ``parent_id`` points
    at ``items.id`` and a type never has ``type_id`` set.
    """

    __tablename__ = "item_types"

    id: Mapped[uuid.UUID] = mapped_column(
        ForeignKey("items.id"),
        primary_key=True,
        default_factory=uuid.uuid4,
        comment="Shares the primary key with items",
    )
    name: Mapped[str] = mapped_column(
        String,
        nullable=False,
        comment="Name of the item type",
    )


    # ``subtypes`` is the type-only view of the inherited ``children``
    # relationship, so callers can stay explicit about the type tree.
    subtypes = relationship(
        "ItemTypeModel",
        primaryjoin="foreign(ItemTypeModel.parent_id) == ItemTypeModel.id",
        viewonly=True,
        uselist=True,
    )
    items = relationship(
        "ItemModel",
        primaryjoin="ItemModel.type_id == foreign(ItemTypeModel.id)",
        viewonly=True,
        uselist=True,
    )