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

class RoleTypeOperationModel(BaseModel):

    __tablename__ = "role_type_operations"

    role_type_id: Mapped[]
    operation_id: Mapped[]
