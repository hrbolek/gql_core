import datetime
import uuid

import sqlalchemy
from sqlalchemy import CheckConstraint, DateTime, ForeignKey, Index, func
from sqlalchemy.ext.hybrid import hybrid_property
from sqlalchemy.orm import Mapped, mapped_column, relationship

from ..BaseModel import BaseModel


class LinkModel(BaseModel):
    """Connects two items in the container / content mode.

    ``container_id`` is the container, ``item_id`` is the content placed in it.
    The validity window is optional; a link without dates is always valid.
    """

    __tablename__ = "links"

    item_id: Mapped[uuid.UUID] = mapped_column(
        ForeignKey("items.id"),
        index=True,
        nullable=True,
        default=None,
        comment="Content item",
    )
    container_id: Mapped[uuid.UUID] = mapped_column(
        ForeignKey("items.id"),
        index=True,
        nullable=True,
        default=None,
        comment="Container item",
    )

    startdate: Mapped[datetime.datetime] = mapped_column(
        DateTime,
        nullable=True,
        default=None,
        comment="First date the link is valid",
    )
    enddate: Mapped[datetime.datetime] = mapped_column(
        DateTime,
        nullable=True,
        default=None,
        comment="Last date the link is valid",
    )

    __table_args__ = (
        Index("ix_links_item_container", "item_id", "container_id"),
        Index("ix_links_container_item", "container_id", "item_id"),
        CheckConstraint(
            "(startdate IS NULL) OR (enddate IS NULL) OR (startdate <= enddate)",
            name="ck_links_start_le_end",
        ),
    )

    # Relationships are deliberately declared without a Mapped annotation.
    # MappedAsDataclass would turn them into dataclass fields, and
    # uoishelpers.dataloaders.detach_entity() then touches them outside the
    # async context, which raises MissingGreenlet.
    item = relationship(
        "ItemModel",
        foreign_keys=[item_id],
        back_populates="links_as_item",
    )
    container = relationship(
        "ItemModel",
        foreign_keys=[container_id],
        back_populates="links_as_container",
    )

    @hybrid_property
    def valid(self) -> bool:
        """Evaluates if the link is valid based on the current datetime."""
        return self.valid_at(None)

    def valid_at(self, now: datetime.datetime | None = None) -> bool:
        """Evaluates if the link is valid at ``now``.

        A missing bound means "no bound", so a link without dates is always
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