import asyncio
import time
import uuid

from collections.abc import MutableMapping as ABCMutableMapping
from typing import Any, Hashable

import src.DBDefinitions
from src.DBDefinitions import (
    BaseDBModel,
    GroupCategoryModel,
    GroupModel,
    GroupTypeModel,
    MembershipModel,
    RoleCategoryModel,
    RoleModel,
    RoleTypeListModel,
    RoleTypeListNameModel,
    RoleTypeModel,
    StateMachineCategoryModel,
    StateMachineModel,
    StateMachineTypeModel,
    StateModel,
    StateTransitionModel,
    UserModel,
    UserTypeModel,
)

from uoishelpers.dataloaders.LoaderMapBase import LoaderMapBase
from uoishelpers.dataloaders.IDLoader import GlobalTTLCache, IDLoader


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
    """LoaderMap is a map of IDLoaders for all models in the BaseDBModel registry."""

    BaseModel = BaseDBModel

    UserModel: IDLoader[src.DBDefinitions.UserModel] = None
    UserTypeModel: IDLoader[src.DBDefinitions.UserTypeModel] = None
    GroupModel: IDLoader[src.DBDefinitions.GroupModel] = None
    GroupTypeModel: IDLoader[src.DBDefinitions.GroupTypeModel] = None
    GroupCategoryModel: IDLoader[src.DBDefinitions.GroupCategoryModel] = None
    MembershipModel: IDLoader[src.DBDefinitions.MembershipModel] = None
    RoleModel: IDLoader[src.DBDefinitions.RoleModel] = None
    RoleTypeModel: IDLoader[src.DBDefinitions.RoleTypeModel] = None
    RoleCategoryModel: IDLoader[src.DBDefinitions.RoleCategoryModel] = None
    RoleTypeListModel: IDLoader[src.DBDefinitions.RoleTypeListModel] = None
    RoleTypeListNameModel: IDLoader[src.DBDefinitions.RoleTypeListNameModel] = None
    StateModel: IDLoader[src.DBDefinitions.StateModel] = None
    StateMachineModel: IDLoader[src.DBDefinitions.StateMachineModel] = None
    StateMachineTypeModel: IDLoader[src.DBDefinitions.StateMachineTypeModel] = None
    StateMachineCategoryModel: IDLoader[src.DBDefinitions.StateMachineCategoryModel] = None
    StateTransitionModel: IDLoader[src.DBDefinitions.StateTransitionModel] = None

    def __init__(self, session):
        super().__init__(session)
        # uoishelpers uses a process-wide asyncio.Lock which breaks when the
        # same process runs several event loops (pytest, TestClient, ...).
        # Rebind every loader to a lock owned by this LoaderMap instance.
        lock = asyncio.Lock()
        for loader in self._all.values():
            loader.asyncio_lock = lock
        self.UserModel = self.get(UserModel)
        self.UserTypeModel = self.get(UserTypeModel)
        self.GroupModel = self.get(GroupModel)
        self.GroupTypeModel = self.get(GroupTypeModel)
        self.GroupCategoryModel = self.get(GroupCategoryModel)
        self.MembershipModel = self.get(MembershipModel)
        self.RoleModel = self.get(RoleModel)
        self.RoleTypeModel = self.get(RoleTypeModel)
        self.RoleCategoryModel = self.get(RoleCategoryModel)
        self.RoleTypeListModel = self.get(RoleTypeListModel)
        self.RoleTypeListNameModel = self.get(RoleTypeListNameModel)
        self.StateModel = self.get(StateModel)
        self.StateMachineModel = self.get(StateMachineModel)
        self.StateMachineTypeModel = self.get(StateMachineTypeModel)
        self.StateMachineCategoryModel = self.get(StateMachineCategoryModel)
        self.StateTransitionModel = self.get(StateTransitionModel)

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
