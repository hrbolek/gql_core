import asyncio
import time
import uuid

from collections.abc import MutableMapping as ABCMutableMapping
from typing import Any, Hashable

import src.DBDefinitions
from src.DBDefinitions import (
    BaseDBModel,
    ForeignBaseDBModel,
    GroupModel,
    ItemModel,
    ItemTypeModel,
    LinkModel,
    OperationModel,
    RoleModel,
    RoleTypeModel,
    RoleTypeOperationModel,
    UserModel,
)

from uoishelpers.dataloaders.LoaderMapBase import LoaderMapBase
from uoishelpers.dataloaders.IDLoader import IDLoader


class TTLFutureCache(ABCMutableMapping):
    def __init__(self, ttl: float, maxsize: int = 100_000):
        self.ttl = ttl
        self.maxsize = maxsize
        # key -> (expires_at, future)
        self._data: dict[Hashable, tuple[float, Any]] = {}

    def _purge_if_needed(self):
        if len(self._data) <= self.maxsize:
            return
        self._data.clear()

    def __getitem__(self, key: Hashable) -> Any:
        expires_at, future = self._data[key]
        delta = expires_at - time.time()
        if delta < 0:
            print(f"__getitem__ {key} Expired")
            del self._data[key]
            raise KeyError(key)
        return future

    def __setitem__(self, key: Hashable, value: Any) -> None:
        self._purge_if_needed()
        self._data[key] = (time.time() + self.ttl, value)

    def __delitem__(self, key: Hashable) -> None:
        self._data.pop(key, None)

    def __iter__(self):
        return iter(self._data)

    def __len__(self) -> int:
        return len(self._data)

    def invalidate(self, key: Hashable):
        self._data.pop(key, None)

    def clear_all(self):
        self._data.clear()


shared_cache = None  # TTLFutureCache(10, maxsize=100_000)


class LoaderMap(LoaderMapBase[BaseDBModel]):
    """LoaderMap is a map of IDLoaders for all models in the BaseDBModel registry.

    ``LoaderMapBase`` builds its loaders from ``BaseModel.registry``, so it only
    sees the core domain. Models of a foreign domain live in their own metadata
    (``ForeignBaseDBModel``) and are therefore registered explicitly below.

    ``OperationModel`` and ``RoleTypeOperationModel`` are **not** here: they
    inherit ``BareBase`` and have no ``id``, while ``IDLoader`` filters on
    ``dbModel.id``. They are read with a plain ``select`` through their service.
    """

    BaseModel = BaseDBModel

    ItemModel: IDLoader[src.DBDefinitions.ItemModel] = None
    ItemTypeModel: IDLoader[src.DBDefinitions.ItemTypeModel] = None
    LinkModel: IDLoader[src.DBDefinitions.LinkModel] = None
    RoleModel: IDLoader[src.DBDefinitions.RoleModel] = None
    RoleTypeModel: IDLoader[src.DBDefinitions.RoleTypeModel] = None
    GroupModel: IDLoader[src.DBDefinitions.GroupModel] = None
    UserModel: IDLoader[src.DBDefinitions.UserModel] = None

    def __init__(self, session):
        super().__init__(session)
        self.ItemModel = self.get(ItemModel)
        self.ItemTypeModel = self.get(ItemTypeModel)
        self.LinkModel = self.get(LinkModel)
        self.RoleModel = self.get(RoleModel)
        self.RoleTypeModel = self.get(RoleTypeModel)
        # Foreign domain models are not in BaseDBModel.registry.
        self.GroupModel = self.get(GroupModel)
        self.UserModel = self.get(UserModel)

    def get_by_name(self, name: str):
        return getattr(self, name)


def getUserFromInfo(info):
    context = info.context
    result = context.get("user", None)
    if result is None:
        request = context.get("request", None)
        assert request is not None, context
        result = request.scope.get("user", None)

    if result is None:
        result = {"id": None}
    else:
        result = {**result, "id": uuid.UUID(result["id"])}
    return result


def getLoadersFromInfo(info) -> LoaderMap:
    context = info.context
    loaders = context.get("loaders", None)
    assert loaders is not None, "'loaders' key missing in context"
    return loaders


def createLoadersContext(session):
    """Create a ``{"loaders": LoaderMap}`` context.

    ``session`` may be either an ``AsyncSession`` or an async session maker.
    Tests commonly pass a session maker, while production passes a session.
    """
    if not hasattr(session, "identity_map") and callable(session):
        session = session()
    return {
        "loaders": LoaderMap(session)
    }


__all__ = [
    'LoaderMap',
    'TTLFutureCache',
    'shared_cache',
    'getUserFromInfo',
    'getLoadersFromInfo',
    'createLoadersContext',
]