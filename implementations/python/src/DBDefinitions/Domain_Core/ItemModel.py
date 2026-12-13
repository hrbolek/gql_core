import uuid

from sqlalchemy import ForeignKey, String
from sqlalchemy.orm import Mapped, mapped_column, relationship

from ..BaseModel import BaseModel


class ItemModel(BaseModel):
    """Base entity of the whole system.

    Every other data entity is composed on top of an item by sharing its
    primary key, so relationships and roles can be expressed over any item.
    Items form a tree through ``parent_id``.

    ``ItemTypeModel`` is a joined-table subclass of this model, so a type is
    also an item and inherits ``roles``. That is what makes
    ``select * from roles where item_id = X`` work for items and types alike.
    """

    __tablename__ = "items"

    path: Mapped[str] = mapped_column(
        String,
        index=True,
        nullable=True,
        default=None,
        comment="Materialized path technique, not implemented",
    )
    parent_id: Mapped[uuid.UUID] = mapped_column(
        ForeignKey("items.id"),
        index=True,
        nullable=True,
        default=None,
        comment="Parent item, the tree root has NULL",
    )
    type_id: Mapped[uuid.UUID] = mapped_column(
        ForeignKey("items.id"),
        index=True,
        nullable=True,
        default=None,
        comment="Type of the item. NULL means the row is a type, not an item.",
    )

    # Relationships are deliberately declared without a Mapped annotation.
    # MappedAsDataclass would turn them into dataclass fields, and
    # uoishelpers.dataloaders.detach_entity() then touches them outside the
    # async context, which raises MissingGreenlet.
    parent = relationship(
        "ItemModel",
        remote_side="ItemModel.id",
        back_populates="children",
        foreign_keys=[parent_id],
    )
    children = relationship(
        "ItemModel",
        back_populates="parent",
        foreign_keys=[parent_id],
    )
    type = relationship(
        "ItemTypeModel",
        primaryjoin="foreign(ItemModel.type_id) == ItemTypeModel.id",
        viewonly=True,
    )

    links_as_item = relationship(
        "LinkModel",
        foreign_keys="LinkModel.item_id",
        back_populates="item",
    )
    links_as_container = relationship(
        "LinkModel",
        foreign_keys="LinkModel.container_id",
        back_populates="container",
    )
    roles = relationship(
        "RoleModel",
        foreign_keys="RoleModel.item_id",
        back_populates="item",
    )
    roles_as_subject = relationship(
        "RoleModel",
        foreign_keys="RoleModel.subject_id",
        back_populates="subject",
    )