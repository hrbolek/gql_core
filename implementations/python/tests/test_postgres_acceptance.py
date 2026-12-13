"""Acceptance tests over PostgreSQL.

These tests exercise the whole chain - HTTP API, service layer, database - on a
real PostgreSQL instance, because SQLite does not enforce foreign keys by
default and does not behave the same way under concurrency. They are skipped
unless ``AUTH_CORE_TEST_POSTGRES`` points at a disposable database, so a normal
``pytest`` run stays fast and needs no server.

Run them with::

    docker compose up -d db
    docker compose exec -T db createdb -U auth_core auth_core_test
    AUTH_CORE_TEST_POSTGRES=postgresql+asyncpg://auth_core:...@localhost:5432/auth_core_test \\
        python -m pytest tests/test_postgres_acceptance.py -v

or, without publishing the database port, from inside the service container::

    docker compose exec -T auth_core python -m pytest tests/test_postgres_acceptance.py -v

The database named by the variable is dropped and recreated for every test, so
it must never point at a database that holds data you care about.
"""

from __future__ import annotations

import os
import uuid

import pytest
from fastapi.testclient import TestClient

from src.ApiDefinitions import create_app
from src.DBDefinitions.runtime import DatabaseRuntime

POSTGRES_URL = os.environ.get("AUTH_CORE_TEST_POSTGRES")

pytestmark = pytest.mark.skipif(
    not POSTGRES_URL,
    reason="set AUTH_CORE_TEST_POSTGRES to run the PostgreSQL acceptance tests",
)

ADMIN_KEY = "acceptance-admin-key"
ADMIN_HEADERS = {"X-Admin-Key": ADMIN_KEY}


@pytest.fixture
def client(monkeypatch):
    """A client over a freshly created PostgreSQL schema."""
    monkeypatch.setenv("CONNECTION_STRING", POSTGRES_URL)
    monkeypatch.setenv("DB_MAKE_DROP", "True")
    monkeypatch.setenv("DB_MAKE_UP", "True")
    monkeypatch.setenv("DB_SEED", "False")
    monkeypatch.setenv("DB_CHECK_PATHS", "True")
    monkeypatch.setenv("ADMIN_API_KEY", ADMIN_KEY)

    import asyncio

    asyncio.get_event_loop_policy().new_event_loop().run_until_complete(
        DatabaseRuntime().stop()
    )

    with TestClient(create_app()) as test_client:
        yield test_client

    asyncio.get_event_loop_policy().new_event_loop().run_until_complete(
        DatabaseRuntime().stop()
    )


# ------------------------------------------------------------------ helpers


def make_type(client, name):
    response = client.post("/admin/itemtypes", headers=ADMIN_HEADERS, json={"name": name})
    assert response.status_code == 201, response.text
    return response.json()


def make_item(client, type_id, parent_id=None):
    response = client.post(
        "/admin/items",
        headers=ADMIN_HEADERS,
        json={"type_id": type_id, "parent_id": parent_id},
    )
    assert response.status_code == 201, response.text
    return response.json()


def make_role_type(client, name):
    response = client.post("/admin/roletypes", headers=ADMIN_HEADERS, json={"name": name})
    assert response.status_code == 201, response.text
    return response.json()


def make_operation(client, name):
    response = client.post("/admin/operations", headers=ADMIN_HEADERS, json={"name": name})
    assert response.status_code == 201, response.text
    return response.json()


def grant_operation(client, role_type_id, operation_name):
    response = client.post(
        f"/admin/roletypes/{role_type_id}/operations",
        headers=ADMIN_HEADERS,
        json={"operation_name": operation_name},
    )
    assert response.status_code == 201, response.text
    return response.json()


def grant_role(client, item_id, role_type_id, subject_id, **extra):
    response = client.post(
        "/admin/roles",
        headers=ADMIN_HEADERS,
        json={
            "item_id": item_id,
            "roletype_id": role_type_id,
            "subject_id": subject_id,
            **extra,
        },
    )
    assert response.status_code == 201, response.text
    return response.json()


def authorize(client, item_ids, operation, subject_id, scope="direct"):
    response = client.post(
        "/authorize",
        json={
            "operation": operation,
            "item_ids": item_ids,
            "subject_id": subject_id,
            "scope": scope,
        },
    )
    assert response.status_code == 200, response.text
    return response.json()


@pytest.fixture
def world(client):
    """A small world: a type, a subject, a role type with one operation."""
    item_type = make_type(client, "document")
    subject = make_item(client, item_type["id"])
    role_type = make_role_type(client, "reader")
    make_operation(client, "Document.Read")
    grant_operation(client, role_type["id"], "Document.Read")
    return {
        "type": item_type,
        "subject": subject,
        "role_type": role_type,
        "operation": "Document.Read",
    }


# ------------------------------------------------------- direct and inherited


def test_direct_permission(client, world):
    item = make_item(client, world["type"]["id"])
    grant_role(client, item["id"], world["role_type"]["id"], world["subject"]["id"])

    result = authorize(client, [item["id"]], world["operation"], world["subject"]["id"])

    assert result["allowed"] == [item["id"]]
    assert result["denied"] == []


def test_inherited_permission_needs_the_ancestors_scope(client, world):
    root = make_item(client, world["type"]["id"])
    child = make_item(client, world["type"]["id"], parent_id=root["id"])
    grandchild = make_item(client, world["type"]["id"], parent_id=child["id"])
    grant_role(client, root["id"], world["role_type"]["id"], world["subject"]["id"])

    direct = authorize(
        client, [grandchild["id"]], world["operation"], world["subject"]["id"], "direct"
    )
    inherited = authorize(
        client, [grandchild["id"]], world["operation"], world["subject"]["id"], "ancestors"
    )

    assert direct["denied"] == [grandchild["id"]]
    assert inherited["allowed"] == [grandchild["id"]]


def test_permission_is_not_inherited_from_a_type(client, world):
    """A role on a type must not reach its instances."""
    item = make_item(client, world["type"]["id"])
    grant_role(
        client, world["type"]["id"], world["role_type"]["id"], world["subject"]["id"]
    )

    result = authorize(
        client, [item["id"]], world["operation"], world["subject"]["id"], "ancestors"
    )

    assert result["denied"] == [item["id"]]


# ------------------------------------------------------------ link derivation


def test_link_derives_a_permission(client, world):
    container = make_item(client, world["type"]["id"])
    member = make_item(client, world["type"]["id"])
    response = client.post(
        "/admin/links",
        headers=ADMIN_HEADERS,
        json={"item_id": member["id"], "container_id": container["id"]},
    )
    assert response.status_code == 201, response.text
    grant_role(
        client, container["id"], world["role_type"]["id"], world["subject"]["id"]
    )

    result = authorize(
        client, [member["id"]], world["operation"], world["subject"]["id"], "containers"
    )

    assert result["allowed"] == [member["id"]]


def test_link_is_crossed_at_most_once(client, world):
    """A permission obtained through a link must not travel through another."""
    outer = make_item(client, world["type"]["id"])
    middle = make_item(client, world["type"]["id"])
    inner = make_item(client, world["type"]["id"])
    for member, container in ((middle, outer), (inner, middle)):
        response = client.post(
            "/admin/links",
            headers=ADMIN_HEADERS,
            json={"item_id": member["id"], "container_id": container["id"]},
        )
        assert response.status_code == 201, response.text
    grant_role(client, outer["id"], world["role_type"]["id"], world["subject"]["id"])

    result = authorize(
        client, [inner["id"]], world["operation"], world["subject"]["id"], "containers"
    )

    assert result["denied"] == [inner["id"]]


def test_link_permission_does_not_reach_descendants_of_the_member(client, world):
    container = make_item(client, world["type"]["id"])
    member = make_item(client, world["type"]["id"])
    child = make_item(client, world["type"]["id"], parent_id=member["id"])
    client.post(
        "/admin/links",
        headers=ADMIN_HEADERS,
        json={"item_id": member["id"], "container_id": container["id"]},
    )
    grant_role(
        client, container["id"], world["role_type"]["id"], world["subject"]["id"]
    )

    result = authorize(
        client, [child["id"]], world["operation"], world["subject"]["id"], "containers"
    )

    assert result["denied"] == [child["id"]]


# ------------------------------------------------------------- time validity


def test_expired_role_grants_nothing(client, world):
    item = make_item(client, world["type"]["id"])
    grant_role(
        client,
        item["id"],
        world["role_type"]["id"],
        world["subject"]["id"],
        startdate="2020-01-01T00:00:00",
        enddate="2020-01-02T00:00:00",
    )

    result = authorize(client, [item["id"]], world["operation"], world["subject"]["id"])

    assert result["denied"] == [item["id"]]


def test_future_role_grants_nothing(client, world):
    item = make_item(client, world["type"]["id"])
    grant_role(
        client,
        item["id"],
        world["role_type"]["id"],
        world["subject"]["id"],
        startdate="2999-01-01T00:00:00",
    )

    result = authorize(client, [item["id"]], world["operation"], world["subject"]["id"])

    assert result["denied"] == [item["id"]]


def test_expired_link_removes_the_path_but_not_the_role(client, world):
    container = make_item(client, world["type"]["id"])
    member = make_item(client, world["type"]["id"])
    link = client.post(
        "/admin/links",
        headers=ADMIN_HEADERS,
        json={"item_id": member["id"], "container_id": container["id"]},
    ).json()
    grant_role(
        client, container["id"], world["role_type"]["id"], world["subject"]["id"]
    )

    before = authorize(
        client, [member["id"]], world["operation"], world["subject"]["id"], "containers"
    )
    assert before["allowed"] == [member["id"]]

    response = client.patch(
        f"/admin/links/{link['id']}",
        headers=ADMIN_HEADERS,
        json={"startdate": "2020-01-01T00:00:00", "enddate": "2020-01-02T00:00:00"},
    )
    assert response.status_code == 200, response.text

    after = authorize(
        client, [member["id"]], world["operation"], world["subject"]["id"], "containers"
    )
    assert after["denied"] == [member["id"]]

    # The role itself is untouched: the container still grants it directly.
    direct = authorize(
        client, [container["id"]], world["operation"], world["subject"]["id"], "direct"
    )
    assert direct["allowed"] == [container["id"]]


# ---------------------------------------------------------------- revocation


def test_revocation_takes_effect(client, world):
    item = make_item(client, world["type"]["id"])
    role = grant_role(
        client, item["id"], world["role_type"]["id"], world["subject"]["id"]
    )

    assert authorize(
        client, [item["id"]], world["operation"], world["subject"]["id"]
    )["allowed"] == [item["id"]]

    response = client.delete(f"/admin/roles/{role['id']}", headers=ADMIN_HEADERS)
    assert response.status_code == 204, response.text

    assert authorize(
        client, [item["id"]], world["operation"], world["subject"]["id"]
    )["denied"] == [item["id"]]


def test_revoking_one_role_keeps_a_permission_granted_by_another(client, world):
    item = make_item(client, world["type"]["id"])
    second_role_type = make_role_type(client, "editor")
    grant_operation(client, second_role_type["id"], world["operation"])
    first = grant_role(
        client, item["id"], world["role_type"]["id"], world["subject"]["id"]
    )
    grant_role(client, item["id"], second_role_type["id"], world["subject"]["id"])

    client.delete(f"/admin/roles/{first['id']}", headers=ADMIN_HEADERS)

    assert authorize(
        client, [item["id"]], world["operation"], world["subject"]["id"]
    )["allowed"] == [item["id"]]


# --------------------------------------------------------------------- move


def test_move_rewrites_paths_and_changes_the_decision(client, world):
    old_parent = make_item(client, world["type"]["id"])
    new_parent = make_item(client, world["type"]["id"])
    moved = make_item(client, world["type"]["id"], parent_id=old_parent["id"])
    child = make_item(client, world["type"]["id"], parent_id=moved["id"])
    grant_role(
        client, old_parent["id"], world["role_type"]["id"], world["subject"]["id"]
    )

    before = authorize(
        client, [child["id"]], world["operation"], world["subject"]["id"], "ancestors"
    )
    assert before["allowed"] == [child["id"]]

    response = client.post(
        f"/admin/items/{moved['id']}/move",
        headers=ADMIN_HEADERS,
        json={"new_parent_id": new_parent["id"]},
    )
    assert response.status_code == 200, response.text

    after = authorize(
        client, [child["id"]], world["operation"], world["subject"]["id"], "ancestors"
    )
    assert after["denied"] == [child["id"]]


def test_move_refuses_a_cycle(client, world):
    root = make_item(client, world["type"]["id"])
    child = make_item(client, world["type"]["id"], parent_id=root["id"])
    grandchild = make_item(client, world["type"]["id"], parent_id=child["id"])

    response = client.post(
        f"/admin/items/{root['id']}/move",
        headers=ADMIN_HEADERS,
        json={"new_parent_id": grandchild["id"]},
    )

    assert response.status_code == 409
    assert response.json()["code"] == "tree_cycle"


def test_move_refuses_self_parenting(client, world):
    item = make_item(client, world["type"]["id"])

    response = client.post(
        f"/admin/items/{item['id']}/move",
        headers=ADMIN_HEADERS,
        json={"new_parent_id": item["id"]},
    )

    assert response.status_code == 409
    assert response.json()["code"] == "tree_self_parent"


# ------------------------------------------------- query direction consistency


def test_all_query_directions_agree(client, world):
    root = make_item(client, world["type"]["id"])
    child = make_item(client, world["type"]["id"], parent_id=root["id"])
    grant_role(client, root["id"], world["role_type"]["id"], world["subject"]["id"])

    subject_id = world["subject"]["id"]
    operation = world["operation"]

    decision = authorize(client, [child["id"]], operation, subject_id, "ancestors")
    assert decision["allowed"] == [child["id"]]

    items = client.get(
        f"/lookup/items?subject_id={subject_id}&operation={operation}&scope=ancestors"
    ).json()
    assert child["id"] in items["item_ids"]

    subjects = client.get(
        f"/lookup/subjects?item_id={child['id']}&operation={operation}&scope=ancestors"
    ).json()
    assert subject_id in subjects["subject_ids"]

    operations = client.get(
        f"/items/{child['id']}/subjects/{subject_id}/operations?scope=ancestors"
    ).json()
    assert operation in operations["operations"]

    explain = client.get(
        f"/items/{child['id']}/subjects/{subject_id}/explain"
        f"?operation={operation}&scope=ancestors"
    ).json()
    assert len(explain["paths"]) > 0

    of_subject = client.get(
        f"/subjects/{subject_id}/items?scope=ancestors"
    ).json()
    assert any(entry["item_id"] == child["id"] for entry in of_subject["items"])

    on_item = client.get(f"/items/{child['id']}/subjects?scope=ancestors").json()
    assert any(entry["subject_id"] == subject_id for entry in on_item["subjects"])


def test_explain_is_empty_exactly_when_authorize_denies(client, world):
    root = make_item(client, world["type"]["id"])
    child = make_item(client, world["type"]["id"], parent_id=root["id"])
    grant_role(client, root["id"], world["role_type"]["id"], world["subject"]["id"])

    subject_id = world["subject"]["id"]
    operation = world["operation"]

    for scope in ("direct", "ancestors", "containers"):
        decision = authorize(client, [child["id"]], operation, subject_id, scope)
        explain = client.get(
            f"/items/{child['id']}/subjects/{subject_id}/explain"
            f"?operation={operation}&scope={scope}"
        ).json()
        assert bool(explain["paths"]) == bool(decision["allowed"]), scope


# ------------------------------------------------------------------- batches


def test_batch_authorization_matches_single_checks(client, world):
    items = [make_item(client, world["type"]["id"]) for _ in range(5)]
    for item in items[:3]:
        grant_role(
            client, item["id"], world["role_type"]["id"], world["subject"]["id"]
        )

    batch = authorize(
        client, [item["id"] for item in items], world["operation"], world["subject"]["id"]
    )

    assert set(batch["allowed"]) == {item["id"] for item in items[:3]}
    assert set(batch["denied"]) == {item["id"] for item in items[3:]}

    for item in items:
        single = authorize(
            client, [item["id"]], world["operation"], world["subject"]["id"]
        )
        assert (single["allowed"] == [item["id"]]) == (item["id"] in batch["allowed"])


def test_pairs_authorization_matches_single_checks(client, world):
    item = make_item(client, world["type"]["id"])
    other_subject = make_item(client, world["type"]["id"])
    grant_role(client, item["id"], world["role_type"]["id"], world["subject"]["id"])

    response = client.post(
        f"/items/{item['id']}/authorize",
        json={
            "queries": [
                {"subject_id": world["subject"]["id"], "operation": world["operation"]},
                {"subject_id": other_subject["id"], "operation": world["operation"]},
            ]
        },
    )
    assert response.status_code == 200, response.text
    decisions = {entry["subject_id"]: entry["allowed"] for entry in response.json()["decisions"]}

    assert decisions[world["subject"]["id"]] is True
    assert decisions[other_subject["id"]] is False


# --------------------------------------------------------- admin API security


def test_admin_write_without_key_is_rejected(client, world):
    response = client.post("/admin/itemtypes", json={"name": "sneaky"})

    assert response.status_code == 401


def test_admin_write_with_wrong_key_is_rejected(client, world):
    response = client.post(
        "/admin/itemtypes", json={"name": "sneaky"}, headers={"X-Admin-Key": "wrong"}
    )

    assert response.status_code == 401


def test_queries_do_not_need_the_admin_key(client, world):
    response = client.get(f"/itemtypes/{world['type']['id']}")

    assert response.status_code == 200


# ------------------------------------------------------- referential integrity


def test_role_with_a_missing_subject_is_refused(client, world):
    """PostgreSQL enforces the foreign key; the service reports it as 404."""
    item = make_item(client, world["type"]["id"])

    response = client.post(
        "/admin/roles",
        headers=ADMIN_HEADERS,
        json={
            "item_id": item["id"],
            "roletype_id": world["role_type"]["id"],
            "subject_id": str(uuid.uuid4()),
        },
    )

    assert response.status_code == 404
    assert response.json()["code"] == "reference_not_found"


def test_role_without_a_subject_is_a_validation_error(client, world):
    item = make_item(client, world["type"]["id"])

    response = client.post(
        "/admin/roles",
        headers=ADMIN_HEADERS,
        json={"item_id": item["id"], "roletype_id": world["role_type"]["id"]},
    )

    assert response.status_code == 422


def test_delete_is_refused_while_a_role_exists(client, world):
    item = make_item(client, world["type"]["id"])
    grant_role(client, item["id"], world["role_type"]["id"], world["subject"]["id"])

    response = client.delete(f"/admin/items/{item['id']}", headers=ADMIN_HEADERS)

    assert response.status_code == 409
    assert response.json()["code"] == "item_has_roles"


def test_delete_is_refused_while_a_child_exists(client, world):
    parent = make_item(client, world["type"]["id"])
    make_item(client, world["type"]["id"], parent_id=parent["id"])

    response = client.delete(f"/admin/items/{parent['id']}", headers=ADMIN_HEADERS)

    assert response.status_code == 409
    assert response.json()["code"] == "item_has_children"


# ------------------------------------------------------------ health and tree


def test_health_queries_the_database(client):
    response = client.get("/health")

    assert response.status_code == 200
    assert response.json() == {"status": "ok", "database": True}


def test_paths_stay_consistent_through_the_api(client, world):
    """Every write path must leave a path that matches ``parent_id``."""
    root = make_item(client, world["type"]["id"])
    child = make_item(client, world["type"]["id"], parent_id=root["id"])
    grandchild = make_item(client, world["type"]["id"], parent_id=child["id"])

    # Move the middle node to the root and check the grandchild followed.
    response = client.post(
        f"/admin/items/{child['id']}/move",
        headers=ADMIN_HEADERS,
        json={"new_parent_id": None},
    )
    assert response.status_code == 200, response.text

    # The grandchild is still a child of the moved node, so a role on the moved
    # node still reaches it.
    grant_role(
        client, child["id"], world["role_type"]["id"], world["subject"]["id"]
    )
    result = authorize(
        client, [grandchild["id"]], world["operation"], world["subject"]["id"], "ancestors"
    )
    assert result["allowed"] == [grandchild["id"]]
