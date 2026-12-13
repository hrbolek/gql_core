from sqlalchemy import String
from sqlalchemy.orm import Mapped, mapped_column

from ..BaseModel import ForeignBaseDBModel


class GroupModel(ForeignBaseDBModel):
    """Group of users.

    The user domain is a separate GraphQL subgraph with its own database, so
    this model uses ``ForeignBaseDBModel``: its own metadata and a plain UUID
    primary key with no foreign key to ``items``.

    The identifier is shared with the core domain. The core ``ItemModel`` row
    with the same ``id`` carries the tree position, the type and the roles; the
    GraphQL type composes over the external ``ItemGQLModel``.

    Membership is not a table of this domain. It is a core ``LinkModel`` whose
    ``container_id`` is the group and whose ``item_id`` is the member:

        select(LinkModel).where(LinkModel.container_id == group.id)

    Permissions are read from the core domain:

        select(RoleModel).where(RoleModel.item_id == group.id)
    """

    __tablename__ = "groups"

    email: Mapped[str] = mapped_column(
        String,
        index=True,
        nullable=True,
        default=None,
        comment="Email of the group",
    )
    abbreviation: Mapped[str] = mapped_column(
        String,
        nullable=True,
        default=None,
        comment="Abbreviation of the group name",
    )