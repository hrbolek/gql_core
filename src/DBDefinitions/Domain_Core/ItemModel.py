import sqlalchemy
import typing
import uuid
from sqlalchemy import (
    Uuid,
    Column,
    String,
    ForeignKey,
    DateTime,
    Boolean,
)
from sqlalchemy.orm import relationship
from sqlalchemy.ext.hybrid import hybrid_property

from ..BaseModel import BaseModel


# from .utils import createTypeAndCategory
# GroupTypeModel, GroupCategoryModel = createTypeAndCategory(tableNamePrefix="group")
# print("GroupTypeModel", GroupTypeModel.__name__)

import datetime
from sqlalchemy.orm import relationship, Mapped, mapped_column

class ItemModel(BaseModel):
    __tablename__ = "items"

    path: Mapped[str] = mapped_column(String, nullable=False)
    parent_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("items.id"), nullable=True)
    type_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("item_types.id"), nullable=False)