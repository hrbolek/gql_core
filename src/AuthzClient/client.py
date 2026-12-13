"""Thin client for the core authorization service.

An external application uses this instead of hand written HTTP calls::

    from src.AuthzClient import AuthzClient

    authz = AuthzClient("http://core:8000")

    if await authz.can(subject_id, "User.Read", item_id, scope="ancestors"):
        ...

    allowed = await authz.filter_allowed(subject_id, "User.Read", item_ids)

The client is deliberately small: it builds the request, maps transport errors
to one exception type and nothing else. Caching belongs to the caller, because
only the caller knows how long a decision may be reused.
"""

from __future__ import annotations

import dataclasses
import typing
import uuid

import aiohttp


class AuthzError(Exception):
    """The authorization service could not answer."""


@dataclasses.dataclass(frozen=True)
class Grant:
    """One operation granted on an item, with the roles behind it."""

    operation: str
    role_ids: tuple
    roletype_ids: tuple
    subject_ids: tuple
    item_ids: tuple


@dataclasses.dataclass(frozen=True)
class PairDecision:
    """Answer to one subject/operation question about an item."""

    subject_id: uuid.UUID
    operation: str
    allowed: bool
    grants: tuple = ()


@dataclasses.dataclass(frozen=True)
class PairsDecision:
    """Outcome of deciding many subject/operation pairs on one item."""

    item_id: uuid.UUID
    scope: str
    decisions: list

    @property
    def allowed(self) -> list:
        """Pairs that were allowed."""
        return [decision for decision in self.decisions if decision.allowed]

    @property
    def denied(self) -> list:
        """Pairs that were denied."""
        return [decision for decision in self.decisions if not decision.allowed]


@dataclasses.dataclass(frozen=True)
class Decision:
    """Outcome of an authorization decision."""

    operation: str
    scope: str
    allowed: list
    denied: list
    grants: list

    @property
    def is_allowed(self) -> bool:
        """True when the single requested item was allowed."""
        return len(self.allowed) > 0 and len(self.denied) == 0


def _to_uuid(value) -> uuid.UUID:
    return value if isinstance(value, uuid.UUID) else uuid.UUID(str(value))


@dataclasses.dataclass(frozen=True)
class PairQuery:
    """One question: may ``subject_id`` do ``operation`` on the item?"""

    subject_id: uuid.UUID
    operation: str



@dataclasses.dataclass(frozen=True)
class ItemGrant:
    """An item a subject holds a role on, with the operations granted."""

    item_id: uuid.UUID
    operations: tuple


@dataclasses.dataclass(frozen=True)
class SubjectGrant:
    """A subject that holds a role on an item, with the operations granted."""

    subject_id: uuid.UUID
    operations: tuple


@dataclasses.dataclass(frozen=True)
class Page:
    """One page of a result."""

    items: list
    total: int
    limit: int
    offset: int


def _parse_page(payload: dict, key: str, grant_type, id_field: str) -> Page:
    meta = payload.get("page", {})
    return Page(
        items=[
            grant_type(
                **{id_field: _to_uuid(row[id_field])},
                operations=tuple(row.get("operations", [])),
            )
            for row in payload.get(key, [])
        ],
        total=meta.get("total", 0),
        limit=meta.get("limit", 0),
        offset=meta.get("offset", 0),
    )
def _parse_pairs_decision(payload: dict) -> PairsDecision:
    return PairsDecision(
        item_id=_to_uuid(payload["item_id"]),
        scope=payload["scope"],
        decisions=[
            PairDecision(
                subject_id=_to_uuid(decision["subject_id"]),
                operation=decision["operation"],
                allowed=decision["allowed"],
                grants=tuple(
                    Grant(
                        operation=grant["operation"],
                        role_ids=tuple(_to_uuid(value) for value in grant.get("role_ids", [])),
                        roletype_ids=tuple(_to_uuid(value) for value in grant.get("roletype_ids", [])),
                        subject_ids=tuple(_to_uuid(value) for value in grant.get("subject_ids", [])),
                        item_ids=tuple(_to_uuid(value) for value in grant.get("item_ids", [])),
                    )
                    for grant in decision.get("grants", [])
                ),
            )
            for decision in payload.get("decisions", [])
        ],
    )


def _parse_decision(payload: dict) -> Decision:
    return Decision(
        operation=payload["operation"],
        scope=payload["scope"],
        allowed=[_to_uuid(value) for value in payload.get("allowed", [])],
        denied=[_to_uuid(value) for value in payload.get("denied", [])],
        grants=[
            Grant(
                operation=grant["operation"],
                role_ids=tuple(_to_uuid(value) for value in grant.get("role_ids", [])),
                roletype_ids=tuple(_to_uuid(value) for value in grant.get("roletype_ids", [])),
                subject_ids=tuple(_to_uuid(value) for value in grant.get("subject_ids", [])),
                item_ids=tuple(_to_uuid(value) for value in grant.get("item_ids", [])),
            )
            for grant in payload.get("grants", [])
        ],
    )


class AuthzClient:
    """Client of the core authorization service."""

    def __init__(
        self,
        base_url: str,
        *,
        timeout: float = 5.0,
        session: aiohttp.ClientSession | None = None,
    ) -> None:
        self.base_url = base_url.rstrip("/")
        self.timeout = timeout
        self._session = session
        self._owns_session = session is None

    async def __aenter__(self) -> "AuthzClient":
        return self

    async def __aexit__(self, *exc_info) -> None:
        await self.close()

    async def close(self) -> None:
        """Close the underlying session when the client created it."""
        if self._owns_session and self._session is not None:
            await self._session.close()
            self._session = None

    def _get_session(self) -> aiohttp.ClientSession:
        if self._session is None:
            self._session = aiohttp.ClientSession(
                timeout=aiohttp.ClientTimeout(total=self.timeout)
            )
            self._owns_session = True
        return self._session

    async def _get(self, path: str, params: dict) -> dict:
        session = self._get_session()
        try:
            async with session.get(self.base_url + path, params=params) as response:
                if response.status != 200:
                    body = await response.text()
                    raise AuthzError(f"{path} returned {response.status}: {body[:200]}")
                return await response.json()
        except aiohttp.ClientError as error:
            raise AuthzError(f"{path} failed: {error}") from error
        except TimeoutError as error:
            raise AuthzError(f"{path} timed out after {self.timeout}s") from error

    async def _post(self, path: str, payload: dict) -> dict:
        session = self._get_session()
        try:
            async with session.post(self.base_url + path, json=payload) as response:
                if response.status != 200:
                    body = await response.text()
                    raise AuthzError(
                        f"{path} returned {response.status}: {body[:200]}"
                    )
                return await response.json()
        except aiohttp.ClientError as error:
            raise AuthzError(f"{path} failed: {error}") from error
        except TimeoutError as error:
            raise AuthzError(f"{path} timed out after {self.timeout}s") from error

    async def authorize(
        self,
        operation: str,
        item_ids: typing.Iterable,
        *,
        subject_id,
        scope: str = "direct",
        explain: bool = False,
    ) -> Decision:
        """Decide ``operation`` for many items in one round trip.

        ``subject_id`` is required: an authorization decision is always about one
        subject. A missing subject raises :class:`AuthzError` before any request
        is sent, so a caller cannot accidentally ask for "any subject".
        """
        if subject_id is None:
            raise AuthzError("subject_id is required for an authorization decision")

        payload = {
            "operation": operation,
            "item_ids": [str(_to_uuid(item_id)) for item_id in item_ids],
            "subject_id": str(_to_uuid(subject_id)),
            "scope": scope,
            "explain": explain,
        }
        return _parse_decision(await self._post("/authorize", payload))

    async def can(
        self,
        subject_id,
        operation: str,
        item_id,
        *,
        scope: str = "direct",
        explain: bool = False,
    ) -> bool:
        """Whether ``subject_id`` may do ``operation`` on ``item_id``."""
        decision = await self.authorize(
            operation,
            [item_id],
            subject_id=subject_id,
            scope=scope,
            explain=explain,
        )
        return decision.is_allowed

    async def explain(
        self,
        subject_id,
        operation: str,
        item_id,
        *,
        scope: str = "direct",
    ) -> Decision:
        """Decision including the roles that produced it."""
        return await self.authorize(
            operation,
            [item_id],
            subject_id=subject_id,
            scope=scope,
            explain=True,
        )

    async def filter_allowed(
        self,
        subject_id,
        operation: str,
        item_ids: typing.Iterable,
        *,
        scope: str = "direct",
    ) -> list:
        """Subset of ``item_ids`` on which ``subject_id`` may do ``operation``."""
        decision = await self.authorize(
            operation,
            item_ids,
            subject_id=subject_id,
            scope=scope,
        )
        return decision.allowed


    async def authorize_pairs(
        self,
        item_id,
        queries: typing.Iterable,
        *,
        scope: str = "direct",
        explain: bool = False,
    ) -> PairsDecision:
        """Decide many ``(subject_id, operation)`` pairs on one item.

        ``queries`` is an iterable of ``(subject_id, operation)`` tuples or
        :class:`PairQuery` instances. All pairs are answered in one round trip.
        """
        payload_queries = []
        for query in queries:
            if isinstance(query, PairQuery):
                subject_id, operation = query.subject_id, query.operation
            else:
                subject_id, operation = query
            payload_queries.append(
                {"subject_id": str(_to_uuid(subject_id)), "operation": operation}
            )

        payload = {
            "queries": payload_queries,
            "scope": scope,
            "explain": explain,
        }
        body = await self._post(f"/items/{_to_uuid(item_id)}/authorize", payload)
        return _parse_pairs_decision(body)

    async def lookup_items(
        self,
        subject_id,
        operation: str,
        *,
        item_type_id=None,
        scope: str = "direct",
    ) -> list:
        """Identifiers of items on which a subject may do an operation."""
        params = {"subject_id": str(_to_uuid(subject_id)), "operation": operation, "scope": scope}
        if item_type_id is not None:
            params["item_type_id"] = str(_to_uuid(item_type_id))
        payload = await self._get("/lookup/items", params)
        return [_to_uuid(value) for value in payload.get("item_ids", [])]

    async def lookup_subjects(
        self,
        item_id,
        operation: str,
        *,
        subject_type_id=None,
        scope: str = "direct",
    ) -> list:
        """Identifiers of subjects that may do an operation on an item."""
        params = {"item_id": str(_to_uuid(item_id)), "operation": operation, "scope": scope}
        if subject_type_id is not None:
            params["subject_type_id"] = str(_to_uuid(subject_type_id))
        payload = await self._get("/lookup/subjects", params)
        return [_to_uuid(value) for value in payload.get("subject_ids", [])]

    async def explain_paths(
        self,
        subject_id,
        item_id,
        operation: str,
        *,
        scope: str = "direct",
    ) -> list:
        """Every path that grants an operation, with its provenance."""
        params = {"operation": operation, "scope": scope}
        payload = await self._get(
            f"/items/{_to_uuid(item_id)}/subjects/{_to_uuid(subject_id)}/explain",
            params,
        )
        return payload.get("paths", [])

    async def items_of_subject(
        self,
        subject_id,
        *,
        item_type_id=None,
        scope: str = "direct",
        operation: str | None = None,
    ) -> list:
        """Items a subject holds a role on, with the operations granted."""
        params = {"scope": scope}
        if item_type_id is not None:
            params["item_type_id"] = str(_to_uuid(item_type_id))
        if operation is not None:
            params["operation"] = operation
        payload = await self._get(f"/subjects/{_to_uuid(subject_id)}/items", params)
        return [
            ItemGrant(
                item_id=_to_uuid(row["item_id"]),
                operations=tuple(row.get("operations", [])),
            )
            for row in payload.get("items", [])
        ]

    async def subjects_on_item(
        self,
        item_id,
        *,
        subject_type_id=None,
        scope: str = "direct",
        operation: str | None = None,
    ) -> list:
        """Subjects that hold a role on an item, with the operations granted."""
        params = {"scope": scope}
        if subject_type_id is not None:
            params["subject_type_id"] = str(_to_uuid(subject_type_id))
        if operation is not None:
            params["operation"] = operation
        payload = await self._get(f"/items/{_to_uuid(item_id)}/subjects", params)
        return [
            SubjectGrant(
                subject_id=_to_uuid(row["subject_id"]),
                operations=tuple(row.get("operations", [])),
            )
            for row in payload.get("subjects", [])
        ]

    async def operations_for_subject_on_item(
        self,
        subject_id,
        item_id,
        *,
        scope: str = "direct",
    ) -> list[str]:
        """Operations a subject may perform on an item.

        Orientation is ``subject -> operation -> item``.
        """
        params = {"scope": scope}
        payload = await self._get(
            f"/items/{_to_uuid(item_id)}/subjects/{_to_uuid(subject_id)}/operations",
            params,
        )
        return payload.get("operations", [])

    async def items_of_subject_page(
        self,
        subject_id,
        *,
        item_type_id=None,
        scope: str = "direct",
        operation: str | None = None,
        limit: int = 100,
        offset: int = 0,
    ) -> Page:
        """Paged items of a subject."""
        params = {"scope": scope, "limit": limit, "offset": offset}
        if item_type_id is not None:
            params["item_type_id"] = str(_to_uuid(item_type_id))
        if operation is not None:
            params["operation"] = operation
        payload = await self._get(f"/subjects/{_to_uuid(subject_id)}/items/page", params)
        return _parse_page(payload, "items", ItemGrant, "item_id")

    async def subjects_on_item_page(
        self,
        item_id,
        *,
        subject_type_id=None,
        scope: str = "direct",
        operation: str | None = None,
        limit: int = 100,
        offset: int = 0,
    ) -> Page:
        """Paged subjects of an item."""
        params = {"scope": scope, "limit": limit, "offset": offset}
        if subject_type_id is not None:
            params["subject_type_id"] = str(_to_uuid(subject_type_id))
        if operation is not None:
            params["operation"] = operation
        payload = await self._get(f"/items/{_to_uuid(item_id)}/subjects/page", params)
        return _parse_page(payload, "subjects", SubjectGrant, "subject_id")
    async def permissions(self, item_id) -> list[str]:
        """Operations granted on an item, without a subject filter."""
        session = self._get_session()
        url = f"{self.base_url}/items/{_to_uuid(item_id)}/operations"
        try:
            async with session.get(url) as response:
                if response.status != 200:
                    body = await response.text()
                    raise AuthzError(f"/operations returned {response.status}: {body[:200]}")
                payload = await response.json()
                return payload.get("operations", [])
        except aiohttp.ClientError as error:
            raise AuthzError(f"/operations failed: {error}") from error