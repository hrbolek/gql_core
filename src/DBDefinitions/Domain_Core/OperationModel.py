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

class OperationModel(BaseModel):
    """Links User to Group when a User is a member of a Group.
    Allows maintaining historical records of membership."""

    __tablename__ = "operations"

    name: Mapped[str]
    
