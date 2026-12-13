"""Lookups, paging and explain over HTTP."""

import uuid

import pytest
from fastapi.testclient import TestClient

from tests.conftest import ADMIN_HEADERS
from src.ApiDefinitions import create_app
from src.DBDefinitions.runtime import DatabaseRuntime


@pytest.fixture
def client(tmp_path, monkeypatch):
    db_path = tmp_path / "lookups.db"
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
    return client.post(
        "/admin/roles", headers=ADMIN_HEADERS,
        json={
            "item_id": item_id,
            "roletype_id": role_type_id,
            "subject_id": str(subject_id),
        },
    )


@pytest.fixture
def world(client):
    doc_type = make_type(client, "doc")
    folder_type = make_type(client, "folder")

    folder = make_item(client, folder_type["id"])
    document = make_item(client, doc_type["id"], parent_id=folder["id"])
    other_document = make_item(client, doc_type["id"])

    subject = make_item(client, doc_type["id"])
    other_subject = make_item(client, doc_type["id"])

    reader = make_role_type(client, "reader")
    grant(client, reader["id"], "Doc.Read")
    add_role(client, folder["id"], reader["id"], subject["id"])

    approver = make_role_type(client, "approver")
    grant(client, approver["id"], "Doc.Approve")
    add_role(client, other_document["id"], approver["id"], other_subject["id"])

    return {
        "doc_type": doc_type,
        "folder_type": folder_type,
        "folder": folder,
        "document": document,
        "other_document": other_document,
        "subject": subject,
        "other_subject": other_subject,
    }


# ------------------------------------------------------------- lookups


def test_lookup_items(client, world):
    response = client.get(
        "/lookup/items",
        params={
            "subject_id": world["subject"]["id"],
            "operation": "Doc.Read",
            "scope": "ancestors",
        },
    )

    assert response.status_code == 200, response.text
    body = response.json()
    assert body["operation"] == "Doc.Read"
    assert body["scope"] == "ancestors"
    assert sorted(body["item_ids"]) == sorted(
        [world["folder"]["id"], world["document"]["id"]]
    )


def test_lookup_items_filtered_by_type(client, world):
    response = client.get(
        "/lookup/items",
        params={
            "subject_id": world["subject"]["id"],
            "operation": "Doc.Read",
            "scope": "ancestors",
            "item_type_id": world["doc_type"]["id"],
        },
    )

    assert response.json()["item_ids"] == [world["document"]["id"]]


def test_lookup_items_without_permission_is_empty(client, world):
    response = client.get(
        "/lookup/items",
        params={"subject_id": world["subject"]["id"], "operation": "Doc.Approve"},
    )

    assert response.json()["item_ids"] == []


def test_lookup_subjects(client, world):
    response = client.get(
        "/lookup/subjects",
        params={
            "item_id": world["document"]["id"],
            "operation": "Doc.Read",
            "scope": "ancestors",
        },
    )

    assert response.status_code == 200, response.text
    assert response.json()["subject_ids"] == [world["subject"]["id"]]


def test_lookup_subjects_filtered_by_type(client, world):
    response = client.get(
        "/lookup/subjects",
        params={
            "item_id": world["document"]["id"],
            "operation": "Doc.Read",
            "scope": "ancestors",
            "subject_type_id": world["folder_type"]["id"],
        },
    )

    assert response.json()["subject_ids"] == []


def test_lookup_subjects_without_permission_is_empty(client, world):
    response = client.get(
        "/lookup/subjects",
        params={"item_id": world["document"]["id"], "operation": "Doc.Approve"},
    )

    assert response.json()["subject_ids"] == []


# ------------------------------------------------------------ pagination


def test_page_items_of_subject(client, world):
    response = client.get(
        f"/subjects/{world['subject']['id']}/items/page",
        params={"scope": "ancestors", "limit": 1, "offset": 0},
    )

    assert response.status_code == 200, response.text
    body = response.json()
    assert body["page"]["total"] == 2
    assert body["page"]["limit"] == 1
    assert len(body["items"]) == 1


def test_page_items_of_subject_second_page(client, world):
    first = client.get(
        f"/subjects/{world['subject']['id']}/items/page",
        params={"scope": "ancestors", "limit": 1, "offset": 0},
    ).json()
    second = client.get(
        f"/subjects/{world['subject']['id']}/items/page",
        params={"scope": "ancestors", "limit": 1, "offset": 1},
    ).json()

    assert first["items"][0]["item_id"] != second["items"][0]["item_id"]


def test_page_subjects_on_item(client, world):
    response = client.get(
        f"/items/{world['document']['id']}/subjects/page",
        params={"scope": "ancestors"},
    )

    assert response.status_code == 200, response.text
    body = response.json()
    assert body["page"]["total"] == 1
    assert body["subjects"][0]["subject_id"] == world["subject"]["id"]


def test_page_rejects_bad_limit(client, world):
    response = client.get(
        f"/subjects/{world['subject']['id']}/items/page", params={"limit": 0}
    )

    assert response.status_code == 422


# --------------------------------------------------------------- explain


def test_explain_reports_the_source_role(client, world):
    response = client.get(
        f"/items/{world['document']['id']}/subjects/{world['subject']['id']}/explain",
        params={"operation": "Doc.Read", "scope": "ancestors"},
    )

    assert response.status_code == 200, response.text
    body = response.json()
    assert body["operation"] == "Doc.Read"
    assert len(body["paths"]) == 1
    path = body["paths"][0]
    assert path["granted_on_item_id"] == world["folder"]["id"]
    assert path["path"] == "ancestor"


def test_explain_is_empty_without_permission(client, world):
    response = client.get(
        f"/items/{world['document']['id']}/subjects/{world['subject']['id']}/explain",
        params={"operation": "Doc.Approve"},
    )

    assert response.json()["paths"] == []


def test_explain_does_not_change_the_decision(client, world):
    plain = client.get(
        f"/items/{world['document']['id']}/operations/Doc.Read",
        params={"scope": "ancestors"},
    ).json()
    explained = client.get(
        f"/items/{world['document']['id']}/subjects/{world['subject']['id']}/explain",
        params={"operation": "Doc.Read", "scope": "ancestors"},
    ).json()

    assert plain is True
    assert len(explained["paths"]) == 1
