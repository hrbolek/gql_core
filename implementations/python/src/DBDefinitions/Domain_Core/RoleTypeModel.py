import uuid

from sqlalchemy import ForeignKey, String
from sqlalchemy.orm import Mapped, mapped_column, relationship

from ..BaseModel import BaseModel


class RoleTypeModel(BaseModel):
    """Type of a role. Role types form a tree through ``parent_id``."""

    __tablename__ = "role_types"

    path: Mapped[str] = mapped_column(
        String,
        index=True,
        nullable=True,
        default=None,
        comment="Materialized path technique, not implemented",
    )
    parent_id: Mapped[uuid.UUID] = mapped_column(
        ForeignKey("role_types.id"),
        index=True,
        nullable=True,
        default=None,
        comment="Parent role type, the tree root has NULL",
    )

    name: Mapped[str] = mapped_column(String, nullable=True, default=None, comment="Name of the role type")
    name_en: Mapped[str] = mapped_column(String, nullable=True, default=None, comment="English name of the role type")

    # Relationships are deliberately declared without a Mapped annotation.
    # MappedAsDataclass would turn them into dataclass fields, and
    # uoishelpers.dataloaders.detach_entity() then touches them outside the
    # async context, which raises MissingGreenlet.
    parent = relationship(
        "RoleTypeModel",
        remote_side="RoleTypeModel.id",
        back_populates="subtypes",
    )
    subtypes = relationship(
        "RoleTypeModel",
        back_populates="parent",
    )
    roles = relationship(
        "RoleModel",
        back_populates="roletype",
    )
    operations = relationship(
        "OperationModel",
        secondary="role_type_operations",
        back_populates="role_types",
        viewonly=True,
    )