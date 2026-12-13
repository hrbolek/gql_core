"""Batch authorization endpoint and the external client."""

import uuid

import pytest
from fastapi.testclient import TestClient

from tests.conftest import ADMIN_HEADERS
from src.ApiDefinitions import create_app
from src.DBDefinitions.runtime import DatabaseRuntime


@pytest.fixture
def client(tmp_path, monkeypatch):
    db_path = tmp_path / "authz.db"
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


def make_item_type(client, name="group"):
    return client.post("/admin/itemtypes", headers=ADMIN_HEADERS, json={"name": name}).json()


def make_item(client, type_id, parent_id=None):
    return client.post(
        "/admin/items", headers=ADMIN_HEADERS, json={"type_id": type_id, "parent_id": parent_id}
    ).json()


def make_role_type(client, name="admin"):
    return client.post("/admin/roletypes", headers=ADMIN_HEADERS, json={"name": name}).json()


def grant(client, role_type_id, operation_name):
    client.post("/admin/operations", headers=ADMIN_HEADERS, json={"name": operation_name})
    client.post(
        f"/admin/roletypes/{role_type_id}/operations", headers=ADMIN_HEADERS,
        json={"operation_name": operation_name},
    )


def make_subject(client, type_id=None):
    """A subject must exist as an item: roles are checked for reference integrity."""
    return make_item(client, type_id)["id"]


def add_role(client, item_id, role_type_id, subject_id=None):
    payload = {"item_id": item_id, "roletype_id": role_type_id}
    if subject_id is not None:
        payload["subject_id"] = str(subject_id)
    return client.post("/admin/roles", headers=ADMIN_HEADERS, json=payload)


# ------------------------------------------------------------- batch


def test_authorize_splits_allowed_and_denied(client):
    item_type = make_item_type(client)
    allowed_items = [make_item(client, item_type["id"]) for _ in range(3)]
    denied_items = [make_item(client, item_type["id"]) for _ in range(2)]
    role_type = make_role_type(client)
    grant(client, role_type["id"], "User.Read")
    subject_id = make_subject(client, item_type["id"])
    for item in allowed_items:
        add_role(client, item["id"], role_type["id"], subject_id)

    response = client.post(
        "/authorize",
        json={
            "operation": "User.Read",
            "item_ids": [item["id"] for item in allowed_items + denied_items],
            "subject_id": str(subject_id),
        },
    )

    assert response.status_code == 200
    body = response.json()
    assert body["allowed"] == [item["id"] for item in allowed_items]
    assert body["denied"] == [item["id"] for item in denied_items]
    assert body["scope"] == "direct"
    assert body["grants"] == []


def test_authorize_with_ancestors_scope(client):
    item_type = make_item_type(client)
    root = make_item(client, item_type["id"])
    child = make_item(client, item_type["id"], parent_id=root["id"])
    role_type = make_role_type(client)
    grant(client, role_type["id"], "Root.Op")
    subject_id = make_subject(client, item_type["id"])
    add_role(client, root["id"], role_type["id"], subject_id)

    direct = client.post(
        "/authorize",
        json={
            "operation": "Root.Op",
            "item_ids": [child["id"]],
            "scope": "direct",
            "subject_id": str(subject_id),
        },
    ).json()
    ancestors = client.post(
        "/authorize",
        json={
            "operation": "Root.Op",
            "item_ids": [child["id"]],
            "scope": "ancestors",
            "subject_id": str(subject_id),
        },
    ).json()

    assert direct["allowed"] == []
    assert ancestors["allowed"] == [child["id"]]


def test_authorize_with_containers_scope(client):
    item_type = make_item_type(client)
    container = make_item(client, item_type["id"])
    member = make_item(client, item_type["id"])
    client.post("/admin/links", headers=ADMIN_HEADERS, json={"item_id": member["id"], "container_id": container["id"]})
    role_type = make_role_type(client)
    grant(client, role_type["id"], "Container.Op")
    subject_id = make_subject(client, item_type["id"])
    add_role(client, container["id"], role_type["id"], subject_id)

    body = client.post(
        "/authorize",
        json={
            "operation": "Container.Op",
            "item_ids": [member["id"]],
            "scope": "containers",
            "subject_id": str(subject_id),
        },
    ).json()

    assert body["allowed"] == [member["id"]]


def test_authorize_filters_by_subject(client):
    item_type = make_item_type(client)
    item = make_item(client, item_type["id"])
    owner = make_subject(client, item_type["id"])
    stranger = make_subject(client, item_type["id"])
    role_type = make_role_type(client)
    grant(client, role_type["id"], "User.Read")
    add_role(client, item["id"], role_type["id"], subject_id=owner)

    owner_decision = client.post(
        "/authorize",
        json={
            "operation": "User.Read",
            "item_ids": [item["id"]],
            "subject_id": str(owner),
        },
    ).json()
    stranger_decision = client.post(
        "/authorize",
        json={
            "operation": "User.Read",
            "item_ids": [item["id"]],
            "subject_id": str(stranger),
        },
    ).json()

    assert owner_decision["allowed"] == [item["id"]]
    assert stranger_decision["denied"] == [item["id"]]


def test_authorize_explain_returns_grants(client):
    item_type = make_item_type(client)
    item = make_item(client, item_type["id"])
    role_type = make_role_type(client)
    grant(client, role_type["id"], "User.Read")
    subject_id = make_subject(client, item_type["id"])
    add_role(client, item["id"], role_type["id"], subject_id)

    body = client.post(
        "/authorize",
        json={
            "operation": "User.Read",
            "item_ids": [item["id"]],
            "explain": True,
            "subject_id": str(subject_id),
        },
    ).json()

    assert [grant["operation"] for grant in body["grants"]] == ["User.Read"]
    assert body["grants"][0]["roletype_ids"] == [role_type["id"]]


def test_authorize_rejects_unknown_scope(client):
    item_type = make_item_type(client)
    item = make_item(client, item_type["id"])

    response = client.post(
        "/authorize",
        json={"operation": "User.Read", "item_ids": [item["id"]], "scope": "nonsense"},
    )

    assert response.status_code == 422


def test_authorize_rejects_empty_item_list(client):
    response = client.post(
        "/authorize", json={"operation": "User.Read", "item_ids": []}
    )

    assert response.status_code == 422


def test_authorize_rejects_an_oversized_batch(client):
    """One request must not turn into an unbounded amount of work."""
    from src.ApiDefinitions.schemas import MAX_BATCH_SIZE

    response = client.post(
        "/authorize",
        json={
            "operation": "User.Read",
            "item_ids": [str(uuid.uuid4()) for _ in range(MAX_BATCH_SIZE + 1)],
            "subject_id": str(uuid.uuid4()),
        },
    )

    assert response.status_code == 422
    assert "item_ids" in response.text


def test_authorize_accepts_a_batch_at_the_limit(client):
    from src.ApiDefinitions.schemas import MAX_BATCH_SIZE

    response = client.post(
        "/authorize",
        json={
            "operation": "User.Read",
            "item_ids": [str(uuid.uuid4()) for _ in range(MAX_BATCH_SIZE)],
            "subject_id": str(uuid.uuid4()),
        },
    )

    assert response.status_code == 200
    assert len(response.json()["denied"]) == MAX_BATCH_SIZE


def test_authorize_ignores_expired_roles(client):
    item_type = make_item_type(client)
    item = make_item(client, item_type["id"])
    role_type = make_role_type(client)
    grant(client, role_type["id"], "User.Read")
    subject_id = make_subject(client, item_type["id"])
    client.post(
        "/admin/roles", headers=ADMIN_HEADERS,
        json={
            "item_id": item["id"],
            "roletype_id": role_type["id"],
            "subject_id": str(subject_id),
            "startdate": "2020-01-01T00:00:00",
            "enddate": "2020-01-02T00:00:00",
        },
    )

    body = client.post(
        "/authorize",
        json={
            "operation": "User.Read",
            "item_ids": [item["id"]],
            "subject_id": str(subject_id),
        },
    ).json()

    assert body["denied"] == [item["id"]]