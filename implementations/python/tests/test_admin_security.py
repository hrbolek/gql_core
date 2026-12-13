"""The administrative endpoints are separated from the queries and guarded."""

import os

import pytest
from fastapi.testclient import TestClient

from src.ApiDefinitions import create_app
from src.ApiDefinitions.security import ADMIN_KEY_ENV
from src.DBDefinitions.runtime import DatabaseRuntime


@pytest.fixture
def client(tmp_path, monkeypatch):
    db_path = tmp_path / "security.db"
    monkeypatch.setenv("CONNECTION_STRING", f"sqlite+aiosqlite:///{db_path.as_posix()}")
    monkeypatch.setenv("DB_MAKE_DROP", "True")
    monkeypatch.setenv("DB_MAKE_UP", "True")
    monkeypatch.setenv("DB_SEED", "False")
    monkeypatch.setenv(ADMIN_KEY_ENV, "secret-key")

    import asyncio

    asyncio.get_event_loop_policy().new_event_loop().run_until_complete(
        DatabaseRuntime().stop()
    )

    with TestClient(create_app()) as test_client:
        yield test_client


def test_write_without_key_is_rejected(client):
    response = client.post("/admin/itemtypes", json={"name": "group"})

    assert response.status_code == 401


def test_write_with_wrong_key_is_rejected(client):
    response = client.post(
        "/admin/itemtypes", json={"name": "group"}, headers={"X-Admin-Key": "wrong"}
    )

    assert response.status_code == 401


def test_write_with_key_is_accepted(client):
    response = client.post(
        "/admin/itemtypes",
        json={"name": "group"},
        headers={"X-Admin-Key": "secret-key"},
    )

    assert response.status_code == 201


def test_queries_do_not_need_the_key(client):
    created = client.post(
        "/admin/itemtypes",
        json={"name": "group"},
        headers={"X-Admin-Key": "secret-key"},
    ).json()

    response = client.get(f"/itemtypes/{created['id']}")

    assert response.status_code == 200


def test_admin_router_is_not_mounted_without_a_key(tmp_path, monkeypatch):
    """A deployment without a key must not expose writes at all."""
    db_path = tmp_path / "no_key.db"
    monkeypatch.setenv("CONNECTION_STRING", f"sqlite+aiosqlite:///{db_path.as_posix()}")
    monkeypatch.setenv("DB_MAKE_DROP", "True")
    monkeypatch.setenv("DB_MAKE_UP", "True")
    monkeypatch.setenv("DB_SEED", "False")
    monkeypatch.delenv(ADMIN_KEY_ENV, raising=False)

    import asyncio

    asyncio.get_event_loop_policy().new_event_loop().run_until_complete(
        DatabaseRuntime().stop()
    )

    with TestClient(create_app()) as test_client:
        response = test_client.post(
            "/admin/itemtypes", json={"name": "group"}, headers={"X-Admin-Key": "x"}
        )

    assert response.status_code == 404
