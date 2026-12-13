import os
import uuid

import pytest
from fastapi.testclient import TestClient

os.environ.setdefault("CONNECTION_STRING", "sqlite+aiosqlite:///:memory:")
os.environ.setdefault("DEMODATA", "False")

from tests.conftest import ADMIN_HEADERS
from src.ApiDefinitions import create_app  # noqa: E402
from src.DBDefinitions.runtime import DatabaseRuntime  # noqa: E402


@pytest.fixture
def client(tmp_path, monkeypatch):
    db_path = tmp_path / "api.db"
    monkeypatch.setenv("CONNECTION_STRING", f"sqlite+aiosqlite:///{db_path.as_posix()}")
    monkeypatch.setenv("DB_MAKE_DROP", "True")
    monkeypatch.setenv("DB_MAKE_UP", "True")
    monkeypatch.setenv("DB_SEED", "False")

    runtime = DatabaseRuntime()
    # The runtime is a process wide singleton; make sure a previous test left
    # it stopped so the lifespan starts a fresh engine.
    import asyncio

    asyncio.get_event_loop_policy().new_event_loop().run_until_complete(runtime.stop())

    with TestClient(create_app()) as test_client:
        yield test_client


def make_item_type(client, name="group"):
    response = client.post("/admin/itemtypes", headers=ADMIN_HEADERS, json={"name": name})
    assert response.status_code == 201, response.text
    return response.json()


def make_item(client, type_id=None):
    response = client.post("/admin/items", headers=ADMIN_HEADERS, json={"type_id": type_id})
    assert response.status_code == 201, response.text
    return response.json()


def make_role_type(client, name="admin"):
    response = client.post("/admin/roletypes", headers=ADMIN_HEADERS, json={"name": name})
    assert response.status_code == 201, response.text
    return response.json()


def grant(client, role_type_id, operation_name):
    response = client.post(
        f"/admin/roletypes/{role_type_id}/operations", headers=ADMIN_HEADERS,
        json={"operation_name": operation_name},
    )
    assert response.status_code == 201, response.text
    return response.json()


# ------------------------------------------------------------------- health


def test_health_reports_database(client):
    response = client.get("/health")

    assert response.status_code == 200
    assert response.json() == {"status": "ok", "database": True}


def test_health_fails_when_the_database_is_unreachable(client):
    """A container that cannot reach PostgreSQL must not report healthy.

    Otherwise an orchestrator keeps routing traffic to a service that cannot
    answer, and every authorization check would fail in a way the caller has to
    guess about.
    """
    from src.ApiDefinitions.dependencies import get_runtime

    runtime = get_runtime()
    original = runtime._session_maker
    runtime._session_maker = None
    try:
        response = client.get("/health")
    finally:
        runtime._session_maker = original

    assert response.status_code == 503
    assert response.json() == {"status": "unavailable", "database": False}



# -------------------------------------------------------------------- items


def test_create_and_read_item_type(client):
    created = make_item_type(client, "group")

    assert created["name"] == "group"
    assert client.get(f"/itemtypes/{created['id']}").json()["name"] == "group"


def test_list_item_types(client):
    make_item_type(client, "group")
    make_item_type(client, "user")

    names = [row["name"] for row in client.get("/itemtypes").json()]

    assert names == ["group", "user"]


def test_missing_item_type_returns_404(client):
    response = client.get(f"/itemtypes/{uuid.uuid4()}")

    assert response.status_code == 404


def test_create_item_and_read_it(client):
    item_type = make_item_type(client)
    item = make_item(client, item_type["id"])

    assert item["type_id"] == item_type["id"]
    assert client.get(f"/items/{item['id']}").json()["id"] == item["id"]


def test_missing_item_returns_404(client):
    assert client.get(f"/items/{uuid.uuid4()}").status_code == 404


def test_item_tree(client):
    item_type = make_item_type(client)
    parent = make_item(client, item_type["id"])
    child = make_item(client, item_type["id"])
    # reparent through a second create is not supported; use the tree endpoint
    # on the parent and check the empty result first
    assert client.get(f"/items/{parent['id']}/children").json() == []


def test_subtypes_and_items_of_type(client):
    parent = make_item_type(client, "group")
    child = client.post("/admin/itemtypes", headers=ADMIN_HEADERS, json={"name": "faculty", "parent_id": parent["id"]}).json()
    item = make_item(client, child["id"])

    subtypes = client.get(f"/itemtypes/{parent['id']}/subtypes").json()
    assert [row["id"] for row in subtypes] == [child["id"]]

    items = client.get(f"/itemtypes/{child['id']}/items").json()
    assert [row["id"] for row in items] == [item["id"]]


def test_link_membership(client):
    item_type = make_item_type(client)
    group = make_item(client, item_type["id"])
    user = make_item(client, item_type["id"])

    response = client.post(
        "/admin/links", headers=ADMIN_HEADERS, json={"item_id": user["id"], "container_id": group["id"]}
    )
    assert response.status_code == 201, response.text

    members = client.get(f"/containers/{group['id']}/members").json()
    assert [row["item_id"] for row in members] == [user["id"]]

    containers = client.get(f"/items/{user['id']}/containers").json()
    assert [row["container_id"] for row in containers] == [group["id"]]


def test_valid_only_members_skips_expired_links(client):
    item_type = make_item_type(client)
    group = make_item(client, item_type["id"])
    user = make_item(client, item_type["id"])
    client.post(
        "/admin/links", headers=ADMIN_HEADERS,
        json={
            "item_id": user["id"],
            "container_id": group["id"],
            "startdate": "2020-01-01T00:00:00",
            "enddate": "2020-01-02T00:00:00",
        },
    )

    assert client.get(f"/containers/{group['id']}/members?valid_only=true").json() == []
    assert len(client.get(f"/containers/{group['id']}/members").json()) == 1


# ---------------------------------------------------------------- operations


def test_create_operation_and_read_by_name(client):
    response = client.post("/admin/operations", headers=ADMIN_HEADERS, json={"name": "User.Read"})
    assert response.status_code == 201, response.text

    assert client.get("/operations/User.Read").json()["name"] == "User.Read"


def test_duplicate_operation_returns_409(client):
    client.post("/admin/operations", headers=ADMIN_HEADERS, json={"name": "User.Read"})

    response = client.post("/admin/operations", headers=ADMIN_HEADERS, json={"name": "User.Read"})

    assert response.status_code == 409


def test_missing_operation_returns_404(client):
    assert client.get("/operations/User.Delete").status_code == 404


def test_list_operations_is_ordered(client):
    client.post("/admin/operations", headers=ADMIN_HEADERS, json={"name": "User.Update"})
    client.post("/admin/operations", headers=ADMIN_HEADERS, json={"name": "User.Read"})

    names = [row["name"] for row in client.get("/operations").json()]

    assert names == ["User.Read", "User.Update"]


# --------------------------------------------------------------- assignments


def test_assign_and_list_operations_of_role_type(client):
    role_type = make_role_type(client)
    client.post("/admin/operations", headers=ADMIN_HEADERS, json={"name": "User.Read"})

    names = grant(client, role_type["id"], "User.Read")
    assert names == ["User.Read"]

    assert client.get(f"/roletypes/{role_type['id']}/operations").json() == ["User.Read"]


def test_duplicate_assignment_returns_409(client):
    role_type = make_role_type(client)
    client.post("/admin/operations", headers=ADMIN_HEADERS, json={"name": "User.Read"})
    grant(client, role_type["id"], "User.Read")

    response = client.post(
        f"/admin/roletypes/{role_type['id']}/operations",
        headers=ADMIN_HEADERS,
        json={"operation_name": "User.Read"},
    )

    assert response.status_code == 409


def test_unassign_operation(client):
    role_type = make_role_type(client)
    client.post("/admin/operations", headers=ADMIN_HEADERS, json={"name": "User.Read"})
    grant(client, role_type["id"], "User.Read")

    response = client.delete(f"/admin/roletypes/{role_type['id']}/operations/User.Read", headers=ADMIN_HEADERS)

    assert response.status_code == 204
    assert client.get(f"/roletypes/{role_type['id']}/operations").json() == []


def test_unassign_missing_returns_404(client):
    role_type = make_role_type(client)

    response = client.delete(f"/admin/roletypes/{role_type['id']}/operations/User.Read", headers=ADMIN_HEADERS)

    assert response.status_code == 404


# --------------------------------------------------------------- permissions


def test_permissions_of_an_item(client):
    item_type = make_item_type(client)
    item = make_item(client, item_type["id"])
    role_type = make_role_type(client)
    client.post("/admin/operations", headers=ADMIN_HEADERS, json={"name": "User.Read"})
    grant(client, role_type["id"], "User.Read")
    client.post(
        "/admin/roles", headers=ADMIN_HEADERS, json={"item_id": item["id"], "roletype_id": role_type["id"], "subject_id": make_item(client, item_type["id"])["id"]}
    )

    response = client.get(f"/items/{item['id']}/operations")

    assert response.status_code == 200
    body = response.json()
    assert body["item_id"] == item["id"]
    assert body["operations"] == ["User.Read"]
    assert [grant["operation"] for grant in body["grants"]] == ["User.Read"]
    assert len(body["grants"][0]["role_ids"]) == 1


def test_permissions_of_an_item_type(client):
    """A type is an item, so permissions answer for it too."""
    item_type = make_item_type(client)
    role_type = make_role_type(client)
    client.post("/admin/operations", headers=ADMIN_HEADERS, json={"name": "User.Read"})
    grant(client, role_type["id"], "User.Read")
    client.post(
        "/admin/roles", headers=ADMIN_HEADERS, json={"item_id": item_type["id"], "roletype_id": role_type["id"], "subject_id": make_item(client, item_type["id"])["id"]}
    )

    response = client.get(f"/items/{item_type['id']}/operations")

    assert response.json()["operations"] == ["User.Read"]


def test_has_permission(client):
    item_type = make_item_type(client)
    item = make_item(client, item_type["id"])
    role_type = make_role_type(client)
    client.post("/admin/operations", headers=ADMIN_HEADERS, json={"name": "User.Read"})
    grant(client, role_type["id"], "User.Read")
    client.post("/admin/roles", headers=ADMIN_HEADERS, json={"item_id": item["id"], "roletype_id": role_type["id"], "subject_id": make_item(client, item_type["id"])["id"]})

    assert client.get(f"/items/{item['id']}/operations/User.Read").json() is True
    assert client.get(f"/items/{item['id']}/operations/User.Delete").json() is False


def test_permissions_of_subject_on_item(client):
    item_type = make_item_type(client)
    group = make_item(client, item_type["id"])
    user = make_item(client, item_type["id"])
    role_type = make_role_type(client)
    client.post("/admin/operations", headers=ADMIN_HEADERS, json={"name": "User.Read"})
    grant(client, role_type["id"], "User.Read")
    client.post(
        "/admin/roles", headers=ADMIN_HEADERS,
        json={
            "item_id": group["id"],
            "roletype_id": role_type["id"],
            "subject_id": user["id"],
        },
    )

    response = client.get(f"/items/{group['id']}/subjects/{user['id']}/operations")
    assert response.json()["operations"] == ["User.Read"]

    response = client.get(f"/items/{group['id']}/subjects/{group['id']}/operations")
    assert response.json()["operations"] == []


def test_expired_role_grants_nothing(client):
    item_type = make_item_type(client)
    item = make_item(client, item_type["id"])
    role_type = make_role_type(client)
    client.post("/admin/operations", headers=ADMIN_HEADERS, json={"name": "User.Read"})
    grant(client, role_type["id"], "User.Read")
    client.post(
        "/admin/roles", headers=ADMIN_HEADERS,
        json={
            "item_id": item["id"],
            "roletype_id": role_type["id"],
            "subject_id": make_item(client, item_type["id"])["id"],
            "startdate": "2020-01-01T00:00:00",
            "enddate": "2020-01-02T00:00:00",
        },
    )

    assert client.get(f"/items/{item['id']}/operations").json()["operations"] == []


def test_roles_on_item_and_of_subject(client):
    item_type = make_item_type(client)
    group = make_item(client, item_type["id"])
    user = make_item(client, item_type["id"])
    role_type = make_role_type(client)
    client.post(
        "/admin/roles", headers=ADMIN_HEADERS,
        json={
            "item_id": group["id"],
            "roletype_id": role_type["id"],
            "subject_id": user["id"],
        },
    )

    assert len(client.get(f"/items/{group['id']}/roles").json()) == 1
    assert len(client.get(f"/subjects/{user['id']}/roles").json()) == 1


def test_invalid_uuid_is_rejected(client):
    assert client.get("/items/not-a-uuid").status_code == 422


def test_role_without_subject_is_a_validation_error(client):
    """A role without a holder can never grant anything.

    The database column is ``NOT NULL``; the schema must reject the payload
    before it reaches the database, so the caller sees a validation error
    instead of a server error.
    """
    item_type = make_item_type(client)
    group = make_item(client, item_type["id"])
    role_type = make_role_type(client)

    response = client.post(
        "/admin/roles", headers=ADMIN_HEADERS,
        json={"item_id": group["id"], "roletype_id": role_type["id"]},
    )

    assert response.status_code == 422
    assert "subject_id" in response.text


def test_role_with_missing_subject_is_refused(client):
    """A subject that does not exist must not produce a role."""
    item_type = make_item_type(client)
    group = make_item(client, item_type["id"])
    role_type = make_role_type(client)

    response = client.post(
        "/admin/roles", headers=ADMIN_HEADERS,
        json={
            "item_id": group["id"],
            "roletype_id": role_type["id"],
            "subject_id": str(uuid.uuid4()),
        },
    )

    assert response.status_code == 404
    assert response.json()["code"] == "reference_not_found"

# ------------------------------------------------------------ permission scope


def test_permission_scope_ancestors(client):
    item_type = make_item_type(client)
    root = make_item(client, item_type["id"])
    child = client.post(
        "/admin/items", headers=ADMIN_HEADERS, json={"type_id": item_type["id"], "parent_id": root["id"]}
    ).json()
    role_type = make_role_type(client)
    client.post("/admin/operations", headers=ADMIN_HEADERS, json={"name": "Root.Op"})
    grant(client, role_type["id"], "Root.Op")
    client.post("/admin/roles", headers=ADMIN_HEADERS, json={"item_id": root["id"], "roletype_id": role_type["id"], "subject_id": make_item(client, item_type["id"])["id"]})

    direct = client.get(f"/items/{child['id']}/operations/Root.Op").json()
    ancestors = client.get(
        f"/items/{child['id']}/operations/Root.Op?scope=ancestors"
    ).json()

    assert direct is False
    assert ancestors is True


def test_permission_scope_containers(client):
    item_type = make_item_type(client)
    container = make_item(client, item_type["id"])
    member = make_item(client, item_type["id"])
    client.post("/admin/links", headers=ADMIN_HEADERS, json={"item_id": member["id"], "container_id": container["id"]})
    role_type = make_role_type(client)
    client.post("/admin/operations", headers=ADMIN_HEADERS, json={"name": "Container.Op"})
    grant(client, role_type["id"], "Container.Op")
    client.post(
        "/admin/roles", headers=ADMIN_HEADERS, json={"item_id": container["id"], "roletype_id": role_type["id"], "subject_id": make_item(client, item_type["id"])["id"]}
    )

    assert client.get(f"/items/{member['id']}/operations/Container.Op").json() is False
    assert (
        client.get(f"/items/{member['id']}/operations/Container.Op?scope=containers").json()
        is True
    )


def test_permission_scope_rejects_unknown_value(client):
    item_type = make_item_type(client)
    item = make_item(client, item_type["id"])

    response = client.get(f"/items/{item['id']}/operations/User.Read?scope=nonsense")

    assert response.status_code == 422


def test_permissions_report_grants(client):
    item_type = make_item_type(client)
    item = make_item(client, item_type["id"])
    role_type = make_role_type(client)
    client.post("/admin/operations", headers=ADMIN_HEADERS, json={"name": "User.Read"})
    grant(client, role_type["id"], "User.Read")
    client.post("/admin/roles", headers=ADMIN_HEADERS, json={"item_id": item["id"], "roletype_id": role_type["id"], "subject_id": make_item(client, item_type["id"])["id"]})

    body = client.get(f"/items/{item['id']}/operations").json()

    assert body["operations"] == ["User.Read"]
    assert body["grants"][0]["operation"] == "User.Read"
    assert body["grants"][0]["roletype_ids"] == [role_type["id"]]


def test_item_path_is_filled_on_create(client):
    item_type = make_item_type(client)
    root = make_item(client, item_type["id"])
    child = client.post(
        "/admin/items", headers=ADMIN_HEADERS, json={"type_id": item_type["id"], "parent_id": root["id"]}
    ).json()

    assert child["parent_id"] == root["id"]
    # path is not part of the read model, so verify through the tree endpoint
    assert [row["id"] for row in client.get(f"/items/{root['id']}/children").json()] == [
        child["id"]
    ]

def test_create_item_with_supplied_id(client):
    """An item can mirror a record of another application and keep its identity."""
    item_type = make_item_type(client)
    own_id = uuid.uuid4()

    response = client.post(
        "/admin/items", headers=ADMIN_HEADERS, json={"id": str(own_id), "type_id": item_type["id"]}
    )

    assert response.status_code == 201, response.text
    assert response.json()["id"] == str(own_id)
    assert client.get(f"/items/{own_id}").json()["id"] == str(own_id)


def test_create_item_without_id_generates_one(client):
    item_type = make_item_type(client)

    response = client.post("/admin/items", headers=ADMIN_HEADERS, json={"type_id": item_type["id"]})

    assert response.status_code == 201
    assert uuid.UUID(response.json()["id"])