"""Service context and service registry.

``ServiceContext`` is what the GraphQL layer passes around. It carries the
loaders of the current request, the acting user and the service registry, so a
resolver never reaches for a loader directly.

The registry resolves services lazily through properties. Importing every
service eagerly would create an import cycle: services import the context for
type hints, and the context would import the services.

There are only two services on purpose. The dividing line is not "one entity,
one service" but "what answers questions about items and their relations" and
"what answers questions about permissions".
"""

from __future__ import annotations

import dataclasses
import typing

from src.Dataloaders import LoaderMap

if typing.TYPE_CHECKING:
    from src.ServiceDefinitions.Domain_Core.ItemService import ItemService as _ItemService
    from src.ServiceDefinitions.Domain_Core.RBACService import RBACService as _RBACService


@dataclasses.dataclass(frozen=True)
class ServiceRegistry:
    """Lazy access to the domain services."""

    @property
    def ItemService(self) -> type['_ItemService']:
        from src.ServiceDefinitions.Domain_Core.ItemService import ItemService
        return ItemService

    @property
    def RBACService(self) -> type['_RBACService']:
        from src.ServiceDefinitions.Domain_Core.RBACService import RBACService
        return RBACService


SERVICES = ServiceRegistry()


@dataclasses.dataclass
class ServiceContext:
    """Everything a service needs for one GraphQL operation."""

    loaders: LoaderMap
    user: typing.Any = None
    request: typing.Any = None
    session: typing.Any = None
    Services: ServiceRegistry = SERVICES
    raw_context: typing.Any = None

    # uoishelpers helpers commonly expect info.context to behave like a dict
    # with at least the key "loaders". Keeping these methods lets us pass a
    # typed ServiceContext directly as Strawberry context.
    @property
    def context(self) -> "ServiceContext":
        """``uoishelpers`` input models call ``info.context``; expose self."""
        return self

    def __getitem__(self, key: str) -> typing.Any:
        return getattr(self, key)

    def get(self, key: str, default: typing.Any = None) -> typing.Any:
        return getattr(self, key, default)

    def __contains__(self, key: str) -> bool:
        return hasattr(self, key)