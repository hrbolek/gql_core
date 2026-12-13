import os
import sys

import sqlalchemy
from sqlalchemy import create_engine
from sqlalchemy.orm import Session, sessionmaker
from sqlalchemy.ext.asyncio import AsyncSession, create_async_engine

from .BaseModel import BareBase, BaseDBModel, BaseModel, ForeignBaseDBModel, IDType, UUIDColumn, UUIDFKey
from .Domain_Core import (
    ItemModel,
    ItemTypeModel,
    LinkModel,
    OperationModel,
    RoleModel,
    RoleTypeModel,
    RoleTypeOperationModel,
)
from .Domain_UG import (
    GroupModel,
    UserModel,
)


dbInitIsDone = False


def startSyncEngine(connectionstring=None) -> Session:
    if connectionstring is None:
        connectionstring = ComposeConnectionString()
    syncEngine = create_engine(connectionstring)
    sessionMaker = sessionmaker(syncEngine, expire_on_commit=False)
    assert dbInitIsDone == True, "Seems DB has not been initialized"
    return sessionMaker


def _engineOptions(connectionstring: str) -> dict:
    """Pool options are only valid for server based dialects.

    SQLite (used by tests through aiosqlite) rejects ``pool_size`` and
    ``max_overflow``, so they are applied only where they make sense.
    """
    if connectionstring.startswith("sqlite"):
        return {}
    return {
        "pool_pre_ping": True,
        "pool_size": 10,
        "max_overflow": 10,
    }


async def startEngine(connectionstring=None, makeDrop=False, makeUp=True) -> AsyncSession:
    """Provede nezbytne ukony a vrati asynchronni SessionMaker

    The core domain and the foreign domain have separate metadata, so both are
    created and dropped. In a real deployment the foreign domain owns its own
    database and this part would not run here; it is kept so the demo can be
    started with a single call.
    """
    if connectionstring is None:
        connectionstring = ComposeConnectionString()
    global dbInitIsDone

    asyncEngine = create_async_engine(
        connectionstring,
        **_engineOptions(connectionstring),
    )

    async with asyncEngine.begin() as conn:
        if makeDrop:
            await conn.run_sync(ForeignBaseDBModel.metadata.drop_all)
            print("ForeignBaseDBModel.metadata.drop_all finished", file=sys.stderr)
            await conn.run_sync(BaseDBModel.metadata.drop_all)
            print("BaseDBModel.metadata.drop_all finished", file=sys.stderr)
        if makeUp:
            await conn.run_sync(BaseDBModel.metadata.create_all)
            print("BaseDBModel.metadata.create_all finished", file=sys.stderr)
            await conn.run_sync(ForeignBaseDBModel.metadata.create_all)
            print("ForeignBaseDBModel.metadata.create_all finished", file=sys.stderr)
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
    'BareBase', 'BaseDBModel', 'BaseModel', 'ForeignBaseDBModel', 'IDType', 'UUIDColumn', 'UUIDFKey',
    'ItemModel', 'ItemTypeModel', 'LinkModel',
    'OperationModel', 'RoleModel', 'RoleTypeModel', 'RoleTypeOperationModel',
    'GroupModel', 'UserModel',
    'startEngine', 'startSyncEngine', 'ComposeConnectionString',
]