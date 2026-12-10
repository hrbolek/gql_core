import os

import sqlalchemy
from sqlalchemy import create_engine
from sqlalchemy.orm import Session, sessionmaker
from sqlalchemy.ext.asyncio import AsyncSession, create_async_engine

from .BaseModel import BaseDBModel, BaseModel, IDType, UUIDColumn, UUIDFKey
from .Domain_Core import (
    GroupCategoryModel,
    GroupModel,
    GroupTypeModel,
    MembershipModel,
    RoleCategoryModel,
    RoleModel,
    RoleTypeListModel,
    RoleTypeListNameModel,
    RoleTypeModel,
    UserModel,
    UserTypeModel,
    createGroupPaths,
)
from .Domain_State import (
    StateMachineCategoryModel,
    StateMachineModel,
    StateMachineTypeModel,
    StateModel,
    StateTransitionModel,
)


dbInitIsDone = False


def startSyncEngine(connectionstring=None) -> Session:
    if connectionstring is None:
        connectionstring = ComposeConnectionString()
    syncEngine = create_engine(connectionstring)
    sessionMaker = sessionmaker(syncEngine, expire_on_commit=False)
    assert dbInitIsDone == True, "Seems DB has not been initialized"
    return sessionMaker


async def startEngine(connectionstring=None, makeDrop=False, makeUp=True) -> AsyncSession:
    """Provede nezbytne ukony a vrati asynchronni SessionMaker"""
    if connectionstring is None:
        connectionstring = ComposeConnectionString()
    global dbInitIsDone

    asyncEngine = create_async_engine(
        connectionstring,
        pool_pre_ping=True,
        pool_size=10,
        max_overflow=10,
    )

    async with asyncEngine.begin() as conn:
        if makeDrop:
            await conn.run_sync(BaseDBModel.metadata.drop_all)
            print("BaseDBModel.metadata.drop_all finished")
        if makeUp:
            try:
                await conn.run_sync(BaseDBModel.metadata.create_all)
                print("BaseDBModel.metadata.create_all finished")
            except sqlalchemy.exc.NoReferencedTableError as e:
                print(e)
                print("Unable automaticaly create tables")
                return None
    dbInitIsDone = True

    async_sessionMaker = sessionmaker(
        asyncEngine, expire_on_commit=False, class_=AsyncSession
    )
    return async_sessionMaker


def ComposeConnectionString():
    """Odvozuje connectionString z promennych prostredi (nebo z Docker Envs, coz je fakticky totez).
    Lze predelat na napr. konfiguracni file.
    """
    user = os.environ.get("POSTGRES_USER", "postgres")
    password = os.environ.get("POSTGRES_PASSWORD", "example")
    database = os.environ.get("POSTGRES_DB", "data")
    hostWithPort = os.environ.get("POSTGRES_HOST", "localhost:5432")

    driver = "postgresql+asyncpg"  # "postgresql+psycopg2"
    connectionstring = f"{driver}://{user}:{password}@{hostWithPort}/{database}"
    connectionstring = os.environ.get("CONNECTION_STRING", connectionstring)

    return connectionstring


__all__ = [
    'BaseDBModel', 'BaseModel', 'IDType', 'UUIDColumn', 'UUIDFKey',
    'UserModel', 'UserTypeModel',
    'GroupModel', 'GroupTypeModel', 'GroupCategoryModel',
    'MembershipModel',
    'RoleModel', 'RoleTypeModel', 'RoleCategoryModel',
    'RoleTypeListModel', 'RoleTypeListNameModel',
    'StateModel', 'StateMachineModel', 'StateMachineTypeModel',
    'StateMachineCategoryModel', 'StateTransitionModel',
    'createGroupPaths',
    'startEngine', 'startSyncEngine', 'ComposeConnectionString',
]
