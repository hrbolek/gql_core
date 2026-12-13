from sqlalchemy import Column, ForeignKey, String
from sqlalchemy.orm import relationship

from ..BaseModel import BaseModel


def createTypeAndCategory(tableNamePrefix: str):
    """Returns SQLAlchemy models named {Prefix}TypeModel and {Prefix}CategoryModel.

    Describes tables {prefix}types and {prefix}categories. The type model keeps
    a nullable ``category_id`` pointing at the category table.
    """
    prefixModelName = tableNamePrefix.capitalize()
    EntityTypeModelName = f"{prefixModelName}TypeModel"
    EntityCategoryModelName = f"{prefixModelName}CategoryModel"

    EntityTypeTableName = f"{tableNamePrefix}types"
    EntityCategoryTableName = f"{tableNamePrefix}categories"

    ECAttrs = {
        "__tablename__": EntityCategoryTableName,
        "name": Column(String, comment="name of category"),
        "name_en": Column(String, comment="english name of category"),
        "types": relationship(EntityTypeModelName, uselist=True, viewonly=True),
    }
    ETAttrs = {
        "__tablename__": EntityTypeTableName,
        "name": Column(String, comment="name of type"),
        "name_en": Column(String, comment="english name of type"),
        "category_id": Column(ForeignKey(f"{EntityCategoryTableName}.id"), index=True, nullable=True),
        "category": relationship(EntityCategoryModelName, viewonly=True),
    }

    EntityCategoryModel = type(
        EntityCategoryModelName,
        (BaseModel,),
        ECAttrs,
    )
    EntityTypeModel = type(
        EntityTypeModelName,
        (BaseModel,),
        ETAttrs,
    )

    return EntityTypeModel, EntityCategoryModel