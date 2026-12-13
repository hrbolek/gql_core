from sqlalchemy import String
from sqlalchemy.orm import Mapped, mapped_column, relationship

from ..BaseModel import BareBase


class OperationModel(BareBase):
    """Scope granted by a role type, for example ``User.Read``.

    The operation name **is** the primary key. There is no surrogate ``id`` and
    no audit columns: an operation is a codebook entry, not a document.

    Because the model has no ``id``, ``uoishelpers`` ``IDLoader`` cannot serve
    it (``batch_load_fn`` filters on ``dbModel.id``). Operations are therefore
    read with a plain ``select`` through ``OperationService``, never through
    ``LoaderMap``.
    """

    __tablename__ = "operations"

    name: Mapped[str] = mapped_column(
        String,
        primary_key=True,
        comment="Unique name of the operation, for example User.Read",
    )
    description: Mapped[str] = mapped_column(
        String,
        nullable=True,
        default=None,
        comment="Description of the operation",
    )

    # Relationships are deliberately declared without a Mapped annotation.
    # MappedAsDataclass would turn them into dataclass fields, and
    # uoishelpers.dataloaders.detach_entity() then touches them outside the
    # async context, which raises MissingGreenlet.
    role_types = relationship(
        "RoleTypeModel",
        secondary="role_type_operations",
        back_populates="operations",
        viewonly=True,
    )