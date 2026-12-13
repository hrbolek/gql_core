from sqlalchemy import String
from sqlalchemy.orm import Mapped, mapped_column

from ..BaseModel import ForeignBaseDBModel


class UserModel(ForeignBaseDBModel):
    """User of the system.

    The user domain is a separate GraphQL subgraph with its own database, so
    this model uses ``ForeignBaseDBModel``: its own metadata and a plain UUID
    primary key with no foreign key to ``items``.

    The identifier is shared with the core domain. The core ``ItemModel`` row
    with the same ``id`` carries the tree position, the type and the roles; the
    GraphQL type composes over the external ``ItemGQLModel``. Permissions are
    read from the core domain:

        select(RoleModel).where(RoleModel.item_id == user.id)

    This model only adds user attributes.
    """

    __tablename__ = "users"

    email: Mapped[str] = mapped_column(
        String,
        index=True,
        nullable=True,
        default=None,
        comment="Email of the user",
    )
    givenname: Mapped[str] = mapped_column(
        String,
        nullable=True,
        default=None,
        comment="First name of the user",
    )
    surname: Mapped[str] = mapped_column(
        String,
        nullable=True,
        default=None,
        comment="Surname of the user",
    )