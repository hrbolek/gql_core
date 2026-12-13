"""Lifecycle endpoints, error mapping and the extended client."""

import uuid

import pytest
from fastapi.testclient import TestClient

from src.ApiDefinitions import create_app
from src.DBDefinitions.runtime import DatabaseRuntime
from tests.conftest import ADMIN_HEADERS


@pytest.fixture
def client(tmp_path, monkeypatch):
    db_path = tmp_path / "lifecycle.db"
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


def make_type(client, name="doc"):
    return client.post(
        "/admin/itemtypes", headers=ADMIN_HEADERS, json={"name": name}
    ).json()


def make_item(client, type_id, parent_id=None):
    return client.post(
        "/admin/items",
        headers=ADMIN_HEADERS,
        json={"type_id": type_id, "parent_id": parent_id},
    ).json()


def make_role_type(client, name="r"):
    return client.post(
        "/admin/roletypes", headers=ADMIN_HEADERS, json={"name": name}
    ).json()


def grant(client, role_type_id, operation_name):
    client.post("/admin/operations", headers=ADMIN_HEADERS, json={"name": operation_name})
    client.post(
        f"/admin/roletypes/{role_type_id}/operations",
        headers=ADMIN_HEADERS,
        json={"operation_name": operation_name},
    )


def add_role(client, item_id, role_type_id, subject_id):
    return client.post(
        "/admin/roles",
        headers=ADMIN_HEADERS,
        json={
            "item_id": item_id,
            "roletype_id": role_type_id,
            "subject_id": str(subject_id),
        },
    )


# ------------------------------------------------------------- lifecycle


def test_move_item(client):
    item_type = make_type(client)
    old_parent = make_item(client, item_type["id"])
    new_parent = make_item(client, item_type["id"])
    moved = make_item(client, item_type["id"], parent_id=old_parent["id"])

    response = client.post(
        f"/admin/items/{moved['id']}/move",
        headers=ADMIN_HEADERS,
        json={"new_parent_id": new_parent["id"]},
    )

    assert response.status_code == 200, response.text
    assert response.json()["parent_id"] == new_parent["id"]


def test_move_item_to_root(client):
    item_type = make_type(client)
    parent = make_item(client, item_type["id"])
    child = make_item(client, item_type["id"], parent_id=parent["id"])

    response = client.post(
        f"/admin/items/{child['id']}/move",
        headers=ADMIN_HEADERS,
        json={"new_parent_id": None},
    )

    assert response.status_code == 200
    assert response.json()["parent_id"] is None


def test_move_item_into_own_descendant_is_refused(client):
    item_type = make_type(client)
    root = make_item(client, item_type["id"])
    child = make_item(client, item_type["id"], parent_id=root["id"])

    response = client.post(
        f"/admin/items/{root['id']}/move",
        headers=ADMIN_HEADERS,
        json={"new_parent_id": child["id"]},
    )

    assert response.status_code == 409
    assert response.json()["code"] == "tree_cycle"


def test_delete_item_with_children_is_refused(client):
    item_type = make_type(client)
    parent = make_item(client, item_type["id"])
    make_item(client, item_type["id"], parent_id=parent["id"])

    response = client.delete(f"/admin/items/{parent['id']}", headers=ADMIN_HEADERS)

    assert response.status_code == 409
    assert response.json()["code"] == "item_has_children"


def test_delete_item_with_roles_is_refused(client):
    item_type = make_type(client)
    item = make_item(client, item_type["id"])
    subject = make_item(client, item_type["id"])
    role_type = make_role_type(client)
    grant(client, role_type["id"], "Read")
    add_role(client, item["id"], role_type["id"], subject["id"])

    response = client.delete(f"/admin/items/{item['id']}", headers=ADMIN_HEADERS)

    assert response.status_code == 409
    assert response.json()["code"] == "item_has_roles"


def test_delete_clean_item(client):
    item_type = make_type(client)
    item = make_item(client, item_type["id"])

    response = client.delete(f"/admin/items/{item['id']}", headers=ADMIN_HEADERS)

    assert response.status_code == 204
    assert client.get(f"/items/{item['id']}").status_code == 404


def test_set_link_validity(client):
    item_type = make_type(client)
    container = make_item(client, item_type["id"])
    member = make_item(client, item_type["id"])
    link = client.post(
        "/admin/links",
        headers=ADMIN_HEADERS,
        json={"item_id": member["id"], "container_id": container["id"]},
    ).json()

    response = client.patch(
        f"/admin/links/{link['id']}",
        headers=ADMIN_HEADERS,
        json={"startdate": "2020-01-01T00:00:00", "enddate": "2020-01-02T00:00:00"},
    )

    assert response.status_code == 200, response.text
    assert response.json()["valid"] is False


def test_delete_link(client):
    item_type = make_type(client)
    container = make_item(client, item_type["id"])
    member = make_item(client, item_type["id"])
    link = client.post(
        "/admin/links",
        headers=ADMIN_HEADERS,
        json={"item_id": member["id"], "container_id": container["id"]},
    ).json()

    response = client.delete(f"/admin/links/{link['id']}", headers=ADMIN_HEADERS)

    assert response.status_code == 204
    assert client.get(f"/containers/{container['id']}/members").json() == []


def test_revoke_role(client):
    item_type = make_type(client)
    item = make_item(client, item_type["id"])
    subject = make_item(client, item_type["id"])
    role_type = make_role_type(client)
    grant(client, role_type["id"], "Read")
    role = add_role(client, item["id"], role_type["id"], subject["id"]).json()

    response = client.delete(f"/admin/roles/{role['id']}", headers=ADMIN_HEADERS)

    assert response.status_code == 204
    assert client.get(f"/items/{item['id']}/operations").json()["operations"] == []


# ---------------------------------------------------------- error mapping


def test_missing_reference_is_404(client):
    item_type = make_type(client)
    item = make_item(client, item_type["id"])
    role_type = make_role_type(client)

    response = client.post(
        "/admin/roles",
        headers=ADMIN_HEADERS,
        json={
            "item_id": item["id"],
            "roletype_id": role_type["id"],
            "subject_id": str(uuid.uuid4()),
        },
    )

    assert response.status_code == 404
    assert response.json()["code"] == "reference_not_found"


def test_missing_subject_in_authorize_is_422(client):
    item_type = make_type(client)
    item = make_item(client, item_type["id"])

    response = client.post(
        "/authorize", json={"operation": "Read", "item_ids": [item["id"]]}
    )

    assert response.status_code == 422


def test_duplicate_operation_is_409(client):
    client.post("/admin/operations", headers=ADMIN_HEADERS, json={"name": "Read"})

    response = client.post("/admin/operations", headers=ADMIN_HEADERS, json={"name": "Read"})

    assert response.status_code == 409
    assert response.json()["code"] == "operation_duplicate"


# --------------------------------------------------------------- client


@pytest.mark.asyncio
async def test_client_parses_items_of_subject():
    from src.AuthzClient.client import _parse_page, ItemGrant

    item_id = uuid.uuid4()
    page = _parse_page(
        {
            "page": {"total": 1, "limit": 10, "offset": 0},
            "items": [{"item_id": str(item_id), "operations": ["Read"]}],
        },
        "items",
        ItemGrant,
        "item_id",
    )

    assert page.total == 1
    assert page.items[0].item_id == item_id
    assert page.items[0].operations == ("Read",)


@pytest.mark.asyncio
async def test_client_parses_subjects_on_item():
    from src.AuthzClient.client import _parse_page, SubjectGrant

    subject_id = uuid.uuid4()
    page = _parse_page(
        {
            "page": {"total": 1, "limit": 10, "offset": 0},
            "subjects": [{"subject_id": str(subject_id), "operations": ["Read"]}],
        },
        "subjects",
        SubjectGrant,
        "subject_id",
    )

    assert page.items[0].subject_id == subject_id
