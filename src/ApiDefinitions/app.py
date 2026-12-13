"""FastAPI application exposing the core services over HTTP.

The core domain runs as a standalone service: GraphQL containers in other
processes call it instead of importing the services. The API is a thin
transport, every rule lives in ``ServiceDefinitions``.

Run it with::

    uvicorn src.ApiDefinitions.app:app --host 0.0.0.0 --port 8000

Configuration comes from the environment, the same variables the database
layer already reads (``CONNECTION_STRING`` or ``POSTGRES_*``).

Operational limits
------------------

``MAX_BATCH_SIZE`` (in ``schemas``) caps one authorization batch. The service
answers a batch with a bounded number of queries, but the response and the
in-memory work still grow with the input, so a caller that needs more sends
several batches.

``REQUEST_TIMEOUT`` (``API_REQUEST_TIMEOUT``, seconds, default 30) bounds one
request. A caller must treat a timeout as a denial: the enforcement point fails
closed, it never assumes the answer would have been positive.
"""

from __future__ import annotations

import asyncio
import contextlib
import os
import typing

from fastapi import FastAPI, Request
from fastapi.responses import JSONResponse
from sqlalchemy import text

from src.ApiDefinitions.dependencies import get_runtime
from src.ApiDefinitions.routers import items_router, rbac_router
from src.ApiDefinitions.routers.items import admin as items_admin_router
from src.ApiDefinitions.routers.rbac import admin as rbac_admin_router
from src.ApiDefinitions.schemas import HealthRead
from src.ApiDefinitions.security import admin_key
from src.DBDefinitions.runtime import DatabaseSettings
from src.ServiceDefinitions import ServiceExceptionWithCode

#: Default bound of one HTTP request, in seconds.
DEFAULT_REQUEST_TIMEOUT = 30.0


def request_timeout() -> float:
    """Configured request timeout, in seconds."""
    raw = os.environ.get("API_REQUEST_TIMEOUT")
    if not raw:
        return DEFAULT_REQUEST_TIMEOUT
    try:
        value = float(raw)
    except ValueError:
        return DEFAULT_REQUEST_TIMEOUT
    return value if value > 0 else DEFAULT_REQUEST_TIMEOUT

# Service error codes mapped to HTTP status. Anything not listed is a conflict,
# because an unclassified service failure is a rule violation, not a crash.
_ERROR_STATUS = {
    "reference_missing": 422,
    "reference_not_found": 404,
    "subject_required": 422,
    "permission_scope_unknown": 422,
    "operation_duplicate": 409,
    "operation_not_found": 404,
    "role_type_operation_duplicate": 409,
    "role_type_operation_not_found": 404,
    "role_not_found": 404,
    "role_invalid_window": 422,
    "link_invalid_window": 422,
    "tree_self_parent": 409,
    "tree_cycle": 409,
    "tree_use_move": 409,
    "tree_path_readonly": 409,
    "item_has_children": 409,
    "item_has_roles": 409,
    "item_has_links": 409,
}


def _status_for(code) -> int:
    return _ERROR_STATUS.get(code, 409)


def _database_settings() -> DatabaseSettings:
    """Settings of the database runtime, driven by the environment."""
    return DatabaseSettings(
        connection_string=os.environ.get("CONNECTION_STRING"),
        make_drop=os.environ.get("DB_MAKE_DROP", "False") in ("True", "true"),
        make_up=os.environ.get("DB_MAKE_UP", "True") in ("True", "true"),
        seed_data=os.environ.get("DB_SEED", "False") in ("True", "true"),
        check_paths=os.environ.get("DB_CHECK_PATHS", "True") in ("True", "true"),
    )


@contextlib.asynccontextmanager
async def lifespan(app: FastAPI) -> typing.AsyncIterator[None]:
    """Start and stop the process wide database runtime."""
    runtime = get_runtime()
    await runtime.start(_database_settings())
    try:
        yield
    finally:
        await runtime.stop()


def create_app() -> FastAPI:
    """Build the application.

    A factory is used so tests can build an app without touching the module
    level instance.
    """
    app = FastAPI(
        title="gql_core",
        description=(
            "Core domain of the UOIS federation: items, their relations and "
            "the permissions derived from roles."
        ),
        version="1.0.0",
        lifespan=lifespan,
    )

    app.include_router(items_router)
    app.include_router(rbac_router)

    @app.middleware("http")
    async def enforce_request_timeout(request: Request, call_next):
        """Bound one request, so a slow query cannot hold a worker forever.

        A timeout is reported as ``504``. The caller must treat it as a denial:
        the enforcement point fails closed and never assumes the answer would
        have been positive.
        """
        try:
            return await asyncio.wait_for(call_next(request), timeout=request_timeout())
        except asyncio.TimeoutError:
            return JSONResponse(
                status_code=504,
                content={
                    "detail": f"request exceeded {request_timeout()}s",
                    "code": "request_timeout",
                },
            )

    @app.exception_handler(ServiceExceptionWithCode)
    async def service_error_handler(request: Request, error: ServiceExceptionWithCode):
        """Map a service failure to a proper HTTP status.

        Without this handler a rule violation would surface as HTTP 500. The
        mapping is explicit so a validation error, a missing entity and a
        conflict stay distinguishable.
        """
        return JSONResponse(
            status_code=_status_for(error.code),
            content={
                "detail": str(error),
                "code": error.code,
                "location": error.location,
            },
        )

    # Write endpoints are mounted only when an admin key is configured, so a
    # deployment that forgets the key fails closed instead of exposing writes.
    if admin_key() is not None:
        app.include_router(items_admin_router)
        app.include_router(rbac_admin_router)

    @app.get("/health", response_model=HealthRead, tags=["health"])
    async def health() -> HealthRead:
        """Liveness of the service and of its database.

        The database is actually queried, not just inspected: a container that
        is running but cannot reach PostgreSQL must not report healthy, or an
        orchestrator would keep routing traffic to it.
        """
        runtime = get_runtime()
        if not runtime.is_started:
            return JSONResponse(
                status_code=503,
                content={"status": "unavailable", "database": False},
            )
        try:
            async with runtime.session() as session:
                await session.execute(text("SELECT 1"))
        except Exception:
            return JSONResponse(
                status_code=503,
                content={"status": "unavailable", "database": False},
            )
        return HealthRead(status="ok", database=True)

    return app


app = create_app()