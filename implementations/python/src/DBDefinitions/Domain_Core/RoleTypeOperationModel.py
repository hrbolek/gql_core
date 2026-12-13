from sqlalchemy import ForeignKey, Index
from sqlalchemy.orm import Mapped, mapped_column

from ..BaseModel import BareBase


class RoleTypeOperationModel(BareBase):
    """Assigns an operation (scope) to a role type.

    The operation is referenced by its name, so the pair
    ``(role_type_id, operation_name)`` is the primary key. That makes a
    duplicate assignment impossible at the database level, without a separate
    unique constraint.
    """

    __tablename__ = "role_type_operations"

    role_type_id: Mapped = mapped_column(
        ForeignKey("role_types.id"),
        primary_key=True,
        comment="Role type the operation is granted to",
    )
    operation_name: Mapped[str] = mapped_column(
        ForeignKey("operations.name"),
        primary_key=True,
        comment="Granted operation, references operations.name",
    )

    __table_args__ = (
        # The primary key covers (role_type_id, operation_name). Authorization
        # queries also filter by operation_name alone, which the composite key
        # cannot serve, so it gets its own index.
        Index("ix_role_type_operations_operation", "operation_name"),
    )