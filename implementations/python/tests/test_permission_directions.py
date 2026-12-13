"""The three directions of a permission query."""

import uuid

import pytest
from fastapi.testclient import TestClient

from tests.conftest import ADMIN_HEADERS
from src.ApiDefinitions import create_app
from src.DBDefinitions.runtime import DatabaseRuntime


@pytest.fixture
def client(tmp_path, monkeypatch):
    db_path = tmp_path / "directions.db"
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


def make_type(client, name):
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


def add_role(client, item_id, role_type_id, subject_id):
    client.post(
        "/admin/roles", headers=ADMIN_HEADERS,
        json={
            "item_id": item_id,
            "roletype_id": role_type_id,
            "subject_id": str(subject_id),
        },
    )


@pytest.fixture
def world(client):
    """A document with a user reader and a group approver."""
    user_type = make_type(client, "user")
    group_type = make_type(client, "group")
    document_type = make_type(client, "document")

    document = make_item(client, document_type["id"])
    user = make_item(client, user_type["id"])
    other_user = make_item(client, user_type["id"])
    group = make_item(client, group_type["id"])

    reader = make_role_type(client, "reader")
    grant(client, reader["id"], "Doc.Read")
    approver = make_role_type(client, "approver")
    grant(client, approver["id"], "Doc.Approve")

    add_role(client, document["id"], reader["id"], user["id"])
    add_role(client, document["id"], approver["id"], group["id"])

    return {
        "user_type": user_type,
        "group_type": group_type,
        "document_type": document_type,
        "document": document,
        "user": user,
        "other_user": other_user,
        "group": group,
    }


# ------------------------------------------- subjects that hold a role on item


def test_subjects_on_item(client, world):
    response = client.get(f"/items/{world['document']['id']}/subjects")

    assert response.status_code == 200, response.text
    body = response.json()
    assert body["item_id"] == world["document"]["id"]
    assert body["scope"] == "direct"
    by_subject = {row["subject_id"]: row["operations"] for row in body["subjects"]}
    assert by_subject == {
        world["user"]["id"]: ["Doc.Read"],
        world["group"]["id"]: ["Doc.Approve"],
    }


def test_subjects_on_item_filtered_by_type(client, world):
    response = client.get(
        f"/items/{world['document']['id']}/subjects",
        params={"subject_type_id": world["user_type"]["id"]},
    )

    body = response.json()
    assert [row["subject_id"] for row in body["subjects"]] == [world["user"]["id"]]


def test_subjects_on_item_filtered_by_group_type(client, world):
    response = client.get(
        f"/items/{world['document']['id']}/subjects",
        params={"subject_type_id": world["group_type"]["id"]},
    )

    body = response.json()
    assert [row["subject_id"] for row in body["subjects"]] == [world["group"]["id"]]


def test_subjects_on_item_without_roles_is_empty(client, world):
    response = client.get(f"/items/{world['other_user']['id']}/subjects")

    assert response.json()["subjects"] == []


def test_subjects_on_item_scope_ancestors(client, world):
    child = make_item(
        client, world["document_type"]["id"], parent_id=world["document"]["id"]
    )

    direct = client.get(f"/items/{child['id']}/subjects").json()
    ancestors = client.get(
        f"/items/{child['id']}/subjects", params={"scope": "ancestors"}
    ).json()

    assert direct["subjects"] == []
    assert len(ancestors["subjects"]) == 2


# ------------------------------------------------ items a subject holds a role on


def test_items_of_subject(client, world):
    response = client.get(f"/subjects/{world['user']['id']}/items")

    assert response.status_code == 200, response.text
    body = response.json()
    assert body["subject_id"] == world["user"]["id"]
    assert body["items"] == [
        {"item_id": world["document"]["id"], "operations": ["Doc.Read"]}
    ]


def test_items_of_subject_filtered_by_type(client, world):
    response = client.get(
        f"/subjects/{world['user']['id']}/items",
        params={"item_type_id": world["document_type"]["id"]},
    )

    assert len(response.json()["items"]) == 1

    response = client.get(
        f"/subjects/{world['user']['id']}/items",
        params={"item_type_id": world["group_type"]["id"]},
    )

    assert response.json()["items"] == []


def test_items_of_subject_without_roles_is_empty(client, world):
    response = client.get(f"/subjects/{world['other_user']['id']}/items")

    assert response.json()["items"] == []


def test_items_of_subject_scope_ancestors_includes_descendants(client, world):
    child = make_item(
        client, world["document_type"]["id"], parent_id=world["document"]["id"]
    )

    direct = client.get(f"/subjects/{world['user']['id']}/items").json()
    ancestors = client.get(
        f"/subjects/{world['user']['id']}/items", params={"scope": "ancestors"}
    ).json()

    assert [row["item_id"] for row in direct["items"]] == [world["document"]["id"]]
    assert sorted(row["item_id"] for row in ancestors["items"]) == sorted(
        [world["document"]["id"], child["id"]]
    )


# ------------------------------------- operations an item may do on a subject


def test_operations_for_subject_on_item(client, world):
    response = client.get(
        f"/items/{world['document']['id']}/subjects/{world['user']['id']}/operations"
    )

    assert response.status_code == 200, response.text
    body = response.json()
    assert body["operations"] == ["Doc.Read"]
    assert body["item_id"] == world["document"]["id"]


def test_operations_for_subject_on_group(client, world):
    response = client.get(
        f"/items/{world['document']['id']}/subjects/{world['group']['id']}/operations"
    )

    assert response.json()["operations"] == ["Doc.Approve"]


def test_operations_for_unrelated_subject(client, world):
    response = client.get(
        f"/items/{world['document']['id']}/subjects/{world['other_user']['id']}/operations"
    )

    assert response.json()["operations"] == []


def test_operations_for_subject_scope_ancestors(client, world):
    child = make_item(
        client, world["document_type"]["id"], parent_id=world["document"]["id"]
    )

    direct = client.get(
        f"/items/{child['id']}/subjects/{world['user']['id']}/operations"
    ).json()
    ancestors = client.get(
        f"/items/{child['id']}/subjects/{world['user']['id']}/operations",
        params={"scope": "ancestors"},
    ).json()

    assert direct["operations"] == []
    assert ancestors["operations"] == ["Doc.Read"]


# --------------------------------------------------------------- validation


def test_unknown_scope_is_rejected(client, world):
    response = client.get(
        f"/items/{world['document']['id']}/subjects", params={"scope": "nonsense"}
    )

    assert response.status_code == 422


def test_expired_role_is_ignored(client, world):
    role_type = make_role_type(client, "expired")
    grant(client, role_type["id"], "Doc.Expired")
    client.post(
        "/admin/roles", headers=ADMIN_HEADERS,
        json={
            "item_id": world["document"]["id"],
            "roletype_id": role_type["id"],
            "subject_id": str(world["user"]["id"]),
            "startdate": "2020-01-01T00:00:00",
            "enddate": "2020-01-02T00:00:00",
        },
    )

    body = client.get(f"/items/{world['document']['id']}/subjects").json()
    by_subject = {row["subject_id"]: row["operations"] for row in body["subjects"]}

    assert by_subject[world["user"]["id"]] == ["Doc.Read"]