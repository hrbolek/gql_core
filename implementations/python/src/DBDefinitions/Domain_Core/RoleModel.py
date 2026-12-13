import datetime
import uuid

import sqlalchemy
from sqlalchemy import Boolean, CheckConstraint, DateTime, ForeignKey, Index, func
from sqlalchemy.ext.hybrid import hybrid_property
from sqlalchemy.orm import Mapped, mapped_column, relationship

from ..BaseModel import BaseModel


class RoleModel(BaseModel):
    """Assigns a role type to a subject on a specific item.

    ``subject_id``
        The holder of the role: typically a user, an AI agent or a technical
        account. This is the actor; the orientation of every authorization
        question is ``subject -> operation -> item``.
    ``item_id``
        The object on which the role is assigned. This is the thing acted upon.
    ``roletype_id``
        The type of the assigned role; the type carries the operations.

    All three identifiers are non-null and carry a real foreign key, so the
    database itself refuses a role that points at a missing item, subject or
    role type. Referential integrity is a property of the schema, not something
    the service layer has to re-check on every read.
    """

    __tablename__ = "roles"

    item_id: Mapped[uuid.UUID] = mapped_column(
        ForeignKey("items.id"),
        index=True,
        nullable=False,
        comment="Item the role is assigned on",
    )
    subject_id: Mapped[uuid.UUID] = mapped_column(
        ForeignKey("items.id"),
        index=True,
        nullable=False,
        comment="Holder of the role",
    )
    roletype_id: Mapped[uuid.UUID] = mapped_column(
        ForeignKey("role_types.id"),
        index=True,
        nullable=False,
        comment="Type of the assigned role",
    )

    deputy: Mapped[bool] = mapped_column(
        Boolean,
        nullable=True,
        default=None,
        comment="if this role is deputy role",
    )
    startdate: Mapped[datetime.datetime] = mapped_column(
        DateTime,
        nullable=True,
        default=None,
        comment="When the role begins",
    )
    enddate: Mapped[datetime.datetime] = mapped_column(
        DateTime,
        nullable=True,
        default=None,
        comment="When the role ends",
    )

    __table_args__ = (
        Index("ix_roles_item_roletype", "item_id", "roletype_id"),
        Index("ix_roles_subject_item", "subject_id", "item_id"),
        CheckConstraint(
            "(startdate IS NULL) OR (enddate IS NULL) OR (startdate <= enddate)",
            name="ck_roles_start_le_end",
        ),
    )

    # Relationships are deliberately declared without a Mapped annotation.
    # MappedAsDataclass would turn them into dataclass fields, and
    # uoishelpers.dataloaders.detach_entity() then touches them outside the
    # async context, which raises MissingGreenlet.
    item = relationship(
        "ItemModel",
        foreign_keys=[item_id],
        back_populates="roles",
    )
    subject = relationship(
        "ItemModel",
        foreign_keys=[subject_id],
        back_populates="roles_as_subject",
    )
    roletype = relationship(
        "RoleTypeModel",
        back_populates="roles",
    )

    @hybrid_property
    def valid(self) -> bool:
        """Evaluates if the role is valid based on the current datetime."""
        return self.valid_at(None)

    def valid_at(self, now: datetime.datetime | None = None) -> bool:
        """Evaluates if the role is valid at ``now``.

        A missing bound means "no bound", so a role without dates is always
        valid. Passing ``now`` lets one authorization query use a single
        reference time for every row it inspects.
        """
        if now is None:
            now = datetime.datetime.now(datetime.timezone.utc).replace(tzinfo=None)
        if self.startdate and self.enddate:
            return self.startdate <= now <= self.enddate
        if self.startdate:
            return self.startdate <= now
        if self.enddate:
            return now <= self.enddate
        return True

    @classmethod
    def valid_at_expression(cls, now: datetime.datetime):
        """SQL predicate equivalent to :meth:`valid_at` for one reference time."""
        return sqlalchemy.and_(
            sqlalchemy.or_(cls.startdate <= now, cls.startdate.is_(None)),
            sqlalchemy.or_(cls.enddate >= now, cls.enddate.is_(None)),
        )

    @valid.expression
    def valid(cls):
        """Defines the SQL expression for the 'valid' property."""
        now = func.now()
        return sqlalchemy.and_(
            sqlalchemy.or_(cls.startdate <= now, cls.startdate.is_(None)),
            sqlalchemy.or_(cls.enddate >= now, cls.enddate.is_(None)),
        )