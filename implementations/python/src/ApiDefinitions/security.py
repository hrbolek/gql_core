"""Optional protection of the administrative endpoints.

The authorization queries and the operations that change authorization data are
separated by router prefix. Queries live under ``/`` and are meant to be readable
by any client that may see the organizational structure. Writes live under
``/admin`` and are meant to be reachable only by trusted clients.

The mechanism is deliberately simple and pluggable: a shared secret in the
``X-Admin-Key`` header. It is not an identity provider and does not replace one.
When ``ADMIN_API_KEY`` is not set, the admin router is not mounted at all, so a
misconfigured deployment fails closed instead of exposing writes.

Security assumptions, documented so they can be reviewed:

* the service runs inside a trusted network; transport security is the
  deployment's responsibility,
* the admin key is distributed out of band and rotated by redeploying,
* authorization query results reveal organizational structure, so the query
  endpoints must also be restricted to trusted clients at the network level,
* this module does not implement authentication of end users. The acting subject
  is supplied by the caller; a deployment that needs verified identity must put
  an identity-aware proxy in front of the service.
"""

from __future__ import annotations

import hmac
import os

from fastapi import APIRouter, Depends, Header, HTTPException, status

ADMIN_KEY_ENV = "ADMIN_API_KEY"


def admin_key() -> str | None:
    """Configured admin key, or ``None`` when the admin API is disabled."""
    value = os.environ.get(ADMIN_KEY_ENV)
    return value or None


async def require_admin_key(x_admin_key: str | None = Header(default=None)) -> None:
    """Reject a request that does not carry the configured admin key.

    The comparison uses :func:`hmac.compare_digest`, so the time it takes does
    not depend on how many leading characters matched. A plain ``==`` would leak
    that information to an attacker who can measure response times.
    """
    expected = admin_key()
    if expected is None:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail="admin API is disabled",
        )
    if x_admin_key is None or not hmac.compare_digest(x_admin_key, expected):
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED,
            detail="invalid or missing admin key",
        )


def admin_router() -> APIRouter:
    """Router for the write endpoints, guarded by the admin key."""
    return APIRouter(
        prefix="/admin",
        tags=["admin"],
        dependencies=[Depends(require_admin_key)],
    )
