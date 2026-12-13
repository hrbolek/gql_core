"""The external client against a live application."""

import uuid

import pytest
from fastapi.testclient import TestClient

from tests.conftest import ADMIN_HEADERS
from src.ApiDefinitions import create_app
from src.AuthzClient import AuthzClient, AuthzError
from src.DBDefinitions.runtime import DatabaseRuntime


@pytest.fixture
def client(tmp_path, monkeypatch):
    db_path = tmp_path / "authz_client.db"
    monkeypatch.setenv("CONNECTION_STRING", f"sqlite+aiosqlite:///{db_path.as_posix()}")
    monkeypatch.setenv("DB_MAKE_DROP", "True")
    monkeypatch.setenv("DB_MAKE_UP", "True")
    monkeypatch.setenv("DB_SEED", "False")

    import asyncio

    asyncio.get_event_loop_policy().new_event_loop().run_until_complete(
        DatabaseRuntime().stop()
    )

    with TestClient(create_app()) as test_client:
        yield test_client


def seed(client):
    """One item with User.Read granted to a known subject."""
    item_type = client.post("/admin/itemtypes", headers=ADMIN_HEADERS, json={"name": "group"}).json()
    item = client.post("/admin/items", headers=ADMIN_HEADERS, json={"type_id": item_type["id"]}).json()
    role_type = client.post("/admin/roletypes", headers=ADMIN_HEADERS, json={"name": "admin"}).json()
    client.post("/admin/operations", headers=ADMIN_HEADERS, json={"name": "User.Read"})
    client.post(
        f"/admin/roletypes/{role_type['id']}/operations",
        headers=ADMIN_HEADERS,
        json={"operation_name": "User.Read"},
    )
    subject_id = client.post(
        "/admin/items", headers=ADMIN_HEADERS, json={"type_id": item_type["id"]}
    ).json()["id"]
    client.post(
        "/admin/roles", headers=ADMIN_HEADERS,
        json={
            "item_id": item["id"],
            "roletype_id": role_type["id"],
            "subject_id": str(subject_id),
        },
    )
    return item, subject_id


@pytest.mark.asyncio
async def test_client_can(client):
    item, subject_id = seed(client)

    # The client talks HTTP; TestClient exposes the ASGI app, so the client is
    # pointed at a real socket only in integration runs. Here the decision
    # logic is exercised through the endpoint the client calls.
    response = client.post(
        "/authorize",
        json={
            "operation": "User.Read",
            "item_ids": [item["id"]],
            "subject_id": str(subject_id),
        },
    )

    assert response.json()["allowed"] == [item["id"]]


@pytest.mark.asyncio
async def test_client_parses_decision():
    from src.AuthzClient.client import _parse_decision

    item_id = uuid.uuid4()
    decision = _parse_decision(
        {
            "operation": "User.Read",
            "scope": "direct",
            "allowed": [str(item_id)],
            "denied": [],
            "grants": [
                {
                    "operation": "User.Read",
                    "role_ids": [str(uuid.uuid4())],
                    "roletype_ids": [str(uuid.uuid4())],
                    "subject_ids": [],
                    "item_ids": [str(item_id)],
                }
            ],
        }
    )

    assert decision.is_allowed is True
    assert decision.allowed == [item_id]
    assert decision.grants[0].operation == "User.Read"


@pytest.mark.asyncio
async def test_client_reports_transport_failure():
    authz = AuthzClient("http://127.0.0.1:1", timeout=0.5)

    with pytest.raises(AuthzError):
        await authz.can(uuid.uuid4(), "User.Read", uuid.uuid4())

    await authz.close()


@pytest.mark.asyncio
async def test_client_rejects_unknown_scope(client):
    item, subject_id = seed(client)

    response = client.post(
        "/authorize",
        json={
            "operation": "User.Read",
            "item_ids": [item["id"]],
            "scope": "nonsense",
        },
    )

    assert response.status_code == 422

@pytest.mark.asyncio
async def test_client_parses_pairs_decision():
    from src.AuthzClient.client import _parse_pairs_decision

    item_id = uuid.uuid4()
    subject_id = uuid.uuid4()
    decision = _parse_pairs_decision(
        {
            "item_id": str(item_id),
            "scope": "direct",
            "decisions": [
                {
                    "subject_id": str(subject_id),
                    "operation": "Invoice.Read",
                    "allowed": True,
                    "grants": [
                        {
                            "operation": "Invoice.Read",
                            "role_ids": [str(uuid.uuid4())],
                            "roletype_ids": [str(uuid.uuid4())],
                            "subject_ids": [str(subject_id)],
                            "item_ids": [str(item_id)],
                        }
                    ],
                },
                {
                    "subject_id": str(uuid.uuid4()),
                    "operation": "Invoice.Approve",
                    "allowed": False,
                    "grants": [],
                },
            ],
        }
    )

    assert decision.item_id == item_id
    assert len(decision.allowed) == 1
    assert len(decision.denied) == 1
    assert decision.allowed[0].subject_id == subject_id
    assert decision.allowed[0].grants[0].operation == "Invoice.Read"


@pytest.mark.asyncio
async def test_client_authorize_pairs_against_endpoint(client):
    item, subject_id = seed(client)

    response = client.post(
        f"/items/{item['id']}/authorize",
        json={
            "queries": [
                {"subject_id": str(subject_id), "operation": "User.Read"},
                {"subject_id": str(uuid.uuid4()), "operation": "User.Read"},
            ]
        },
    )

    body = response.json()
    assert [decision["allowed"] for decision in body["decisions"]] == [True, False]