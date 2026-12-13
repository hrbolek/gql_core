import uuid
import datetime

import sqlalchemy
from sqlalchemy.orm import DeclarativeBase
from sqlalchemy.orm import MappedAsDataclass, Mapped, mapped_column


def UUIDFKey(ForeignKeyArg=None, **kwargs):
    """UUID column intended to hold a foreign key.

    ``ForeignKeyArg`` is optional. Audit columns (``createdby_id``,
    ``changedby_id``, ``rbacobject_id``) point to entities owned by other
    federation containers, so they carry no local FK constraint.
    """
    args = () if ForeignKeyArg is None else (ForeignKeyArg,)
    if "default_factory" in kwargs:
        newkwargs = {
            **kwargs,
            "index": True,
            "primary_key": False,
            "nullable": True,
            "comment": "foreign key",
        }
    else:
        newkwargs = {
            **kwargs,
            "index": True,
            "primary_key": False,
            "default": None,
            "nullable": True,
            "comment": "foreign key",
        }
    return mapped_column(*args, **newkwargs)


def UUIDColumn(**kwargs):
    newkwargs = {
        **kwargs,
        "index": True,
        "primary_key": True,
        "default_factory": uuid.uuid4,
        "comment": "primary key",
    }
    return mapped_column(**newkwargs)


###########################################################################################################################
#
# zde definujte sve SQLAlchemy modely
# je-li treba, muzete definovat modely obsahujici jen id polozku, na ktere se budete odkazovat
#


IDType = uuid.UUID


class BareBase(MappedAsDataclass, DeclarativeBase, kw_only=True):
    """Attribute free declarative base.

    It carries no column, so a model can inherit from it without getting an
    ``id`` or audit columns. That is what ``OperationModel`` needs: its primary
    key is the operation name, not a surrogate UUID.

    ``kw_only=True`` is required: the bases below declare fields with defaults,
    so without it any subclass column without a default would break the
    generated dataclass ``__init__`` ("non-default argument follows default
    argument").
    """


class BaseDBModel(BareBase):
    """Common base of every database entity of the core domain.

    ``__abstract__`` keeps this class out of the metadata; only its subclasses
    become tables.
    """

    __abstract__ = True

    id: Mapped[IDType] = UUIDColumn(index=True, primary_key=True, default_factory=uuid.uuid4)

    created: Mapped[datetime.datetime] = mapped_column(default=None, nullable=True, server_default=sqlalchemy.sql.func.now(), comment="date time of creation")
    lastchange: Mapped[datetime.datetime] = mapped_column(default=None, nullable=True, server_default=sqlalchemy.sql.func.now(), comment="date time stamp")

    createdby_id: Mapped[IDType] = UUIDFKey(comment="id of user who created this entity")
    changedby_id: Mapped[IDType] = UUIDFKey(comment="id of user who changed this entity")
    rbacobject_id: Mapped[IDType] = UUIDFKey(comment="id rbacobject")


class ForeignBaseDBModel(MappedAsDataclass, DeclarativeBase, kw_only=True):
    """Base for entities owned by another federation container.

    The core domain is a separate GraphQL subgraph with its own database, so a
    foreign domain must not share ``BaseDBModel.metadata``: ``create_all`` and
    ``drop_all`` of the core schema would otherwise touch foreign tables.

    The primary key is a plain UUID with **no foreign key to** ``items``. The
    row lives in another database; only the identifier is shared with the core
    domain, and the composition happens in the GraphQL layer over the external
    ``ItemGQLModel``. Referential integrity across the boundary is the service
    layer's responsibility.
    """

    id: Mapped[IDType] = UUIDColumn(index=True, primary_key=True, default_factory=uuid.uuid4)

    created: Mapped[datetime.datetime] = mapped_column(default=None, nullable=True, server_default=sqlalchemy.sql.func.now(), comment="date time of creation")
    lastchange: Mapped[datetime.datetime] = mapped_column(default=None, nullable=True, server_default=sqlalchemy.sql.func.now(), comment="date time stamp")

    createdby_id: Mapped[IDType] = UUIDFKey(comment="id of user who created this entity")
    changedby_id: Mapped[IDType] = UUIDFKey(comment="id of user who changed this entity")
    rbacobject_id: Mapped[IDType] = UUIDFKey(comment="id rbacobject")


# Backwards compatible name used by the existing models and tests.
BaseModel = BaseDBModel
###