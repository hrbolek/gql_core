"""FastAPI dependencies of the core HTTP API.

Every request gets its own ``AsyncSession`` and ``LoaderMap``; only the engine
and session maker are process wide, owned by ``DatabaseRuntime``.
"""

from __future__ import annotations

import typing

from fastapi import Depends, Request

from src.Dataloaders import LoaderMap
from src.DBDefinitions.runtime import DatabaseRuntime
from src.ServiceDefinitions import ServiceContext


def get_runtime() -> DatabaseRuntime:
    """Process wide database runtime, started by the application lifespan."""
    return DatabaseRuntime()


async def get_context(
    request: Request,
    runtime: DatabaseRuntime = Depends(get_runtime),
) -> typing.AsyncIterator[ServiceContext]:
    """Service context bound to one request.

    The session is committed by the endpoint that writes, so a failing request
    leaves nothing behind.
    """
    async with runtime.session() as session:
        yield ServiceContext(
            loaders=LoaderMap(session),
            session=session,
            request=request,
            raw_context=request.scope,
        )