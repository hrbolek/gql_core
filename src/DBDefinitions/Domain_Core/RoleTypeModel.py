import uuid
import sqlalchemy
from sqlalchemy import (
    Column,
    String,
    ForeignKey,
    DateTime,
    Boolean,
)
from sqlalchemy.orm import relationship
from sqlalchemy import ForeignKey, DateTime, Index, CheckConstraint, func
from ..BaseModel import BaseModel
import datetime
from sqlalchemy.orm import relationship, Mapped, mapped_column
from sqlalchemy.ext.hybrid import hybrid_property

class RoleTypeModel(BaseModel):

    __tablename__ = "role_types"

    path: Mapped[str]
    parent_id: Mapped[]
