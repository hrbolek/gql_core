"""Deciding many subject/operation pairs on one item."""

import uuid

import pytest
from fastapi.testclient import TestClient

from tests.conftest import ADMIN_HEADERS
from src.ApiDefinitions import create_app
from src.DBDefinitions.runtime import DatabaseRuntime


@pytest.fixture
def client(tmp_path, monkeypatch):
    db_path = tmp_path / "pairs.db"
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


def make_item_type(client, name="invoice"):
    return client.post("/admin/itemtypes", headers=ADMIN_HEADERS, json={"name": name}).json()


def make_item(client, type_id, parent_id=None):
    return client.post(
        "/admin/items", headers=ADMIN_HEADERS, json={"type_id": type_id, "parent_id": parent_id}
    ).json()


def make_role_type(client, name):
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


def add_role(client, item_id, role_type_id, subject_id):
    client.post(
        "/admin/roles", headers=ADMIN_HEADERS,
        json={
            "item_id": item_id,
            "roletype_id": role_type_id,
            "subject_id": str(subject_id),
        },
    )


def seed_three_pairs(client):
    """One item, three subjects, each with a different operation."""
    item_type = make_item_type(client)
    item = make_item(client, item_type["id"])

    pairs = []
    for index, operation in enumerate(
        ["Invoice.Read", "Invoice.Update", "Invoice.Approve"]
    ):
        role_type = make_role_type(client, f"rt-{index}")
        grant(client, role_type["id"], operation)
        subject_id = make_subject(client, item_type["id"])
        add_role(client, item["id"], role_type["id"], subject_id)
        pairs.append((subject_id, operation))

    return item, pairs


def authorize(client, item_id, queries, **extra):
    payload = {"queries": queries}
    payload.update(extra)
    return client.post(f"/items/{item_id}/authorize", json=payload)


# --------------------------------------------------------------- decisions


def test_decides_each_pair(client):
    item, pairs = seed_three_pairs(client)
    stranger = make_subject(client)

    response = authorize(
        client,
        item["id"],
        [
            {"subject_id": str(subject_id), "operation": operation}
            for subject_id, operation in pairs
        ]
        + [{"subject_id": str(stranger), "operation": "Invoice.Read"}],
    )

    assert response.status_code == 200, response.text
    body = response.json()
    assert body["item_id"] == item["id"]
    assert body["scope"] == "direct"
    assert [decision["allowed"] for decision in body["decisions"]] == [
        True,
        True,
        True,
        False,
    ]


def test_decision_keeps_subject_and_operation(client):
    item, pairs = seed_three_pairs(client)
    subject_id, operation = pairs[0]

    body = authorize(
        client,
        item["id"],
        [{"subject_id": str(subject_id), "operation": operation}],
    ).json()

    decision = body["decisions"][0]
    assert decision["subject_id"] == str(subject_id)
    assert decision["operation"] == operation


def test_cross_pair_is_denied(client):
    """Subject A has Read, subject B has Approve; A must not get Approve."""
    item, pairs = seed_three_pairs(client)
    subject_a = pairs[0][0]
    subject_b = pairs[2][0]

    body = authorize(
        client,
        item["id"],
        [
            {"subject_id": str(subject_a), "operation": "Invoice.Approve"},
            {"subject_id": str(subject_b), "operation": "Invoice.Read"},
        ],
    ).json()

    assert [decision["allowed"] for decision in body["decisions"]] == [False, False]


def test_explain_returns_grants(client):
    item, pairs = seed_three_pairs(client)
    subject_id, operation = pairs[0]

    body = authorize(
        client,
        item["id"],
        [{"subject_id": str(subject_id), "operation": operation}],
        explain=True,
    ).json()

    decision = body["decisions"][0]
    assert len(decision["grants"]) == 1
    assert decision["grants"][0]["operation"] == operation
    assert decision["grants"][0]["subject_ids"] == [str(subject_id)]


def test_explain_is_empty_for_denied(client):
    item, _ = seed_three_pairs(client)

    body = authorize(
        client,
        item["id"],
        [{"subject_id": str(make_subject(client)), "operation": "Invoice.Read"}],
        explain=True,
    ).json()

    assert body["decisions"][0]["grants"] == []


# ------------------------------------------------------------------ scope


def test_scope_ancestors(client):
    item_type = make_item_type(client)
    root = make_item(client, item_type["id"])
    child = make_item(client, item_type["id"], parent_id=root["id"])
    role_type = make_role_type(client, "owner")
    grant(client, role_type["id"], "Invoice.Read")
    subject_id = make_subject(client, item_type["id"])
    add_role(client, root["id"], role_type["id"], subject_id)

    query = [{"subject_id": str(subject_id), "operation": "Invoice.Read"}]
    direct = authorize(client, child["id"], query).json()
    ancestors = authorize(client, child["id"], query, scope="ancestors").json()

    assert direct["decisions"][0]["allowed"] is False
    assert ancestors["decisions"][0]["allowed"] is True


def test_scope_containers(client):
    item_type = make_item_type(client)
    container = make_item(client, item_type["id"])
    member = make_item(client, item_type["id"])
    client.post("/admin/links", headers=ADMIN_HEADERS, json={"item_id": member["id"], "container_id": container["id"]})
    role_type = make_role_type(client, "owner")
    grant(client, role_type["id"], "Invoice.Read")
    subject_id = make_subject(client, item_type["id"])
    add_role(client, container["id"], role_type["id"], subject_id)

    query = [{"subject_id": str(subject_id), "operation": "Invoice.Read"}]
    body = authorize(client, member["id"], query, scope="containers").json()

    assert body["decisions"][0]["allowed"] is True


# --------------------------------------------------------------- validation


def test_unknown_scope_is_rejected(client):
    item, pairs = seed_three_pairs(client)
    subject_id, operation = pairs[0]

    response = authorize(
        client,
        item["id"],
        [{"subject_id": str(subject_id), "operation": operation}],
        scope="nonsense",
    )

    assert response.status_code == 422


def test_empty_queries_are_rejected(client):
    item, _ = seed_three_pairs(client)

    response = authorize(client, item["id"], [])

    assert response.status_code == 422


def test_expired_role_is_denied(client):
    item_type = make_item_type(client)
    item = make_item(client, item_type["id"])
    role_type = make_role_type(client, "owner")
    grant(client, role_type["id"], "Invoice.Read")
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

    body = authorize(
        client,
        item["id"],
        [{"subject_id": str(subject_id), "operation": "Invoice.Read"}],
    ).json()

    assert body["decisions"][0]["allowed"] is False