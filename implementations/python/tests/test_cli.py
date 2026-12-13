import json
import os
import uuid

import pytest

from src.DBDefinitions import ItemModel, ItemTypeModel
from src.DBDefinitions.main import main


@pytest.fixture
def cli_env(tmp_path, monkeypatch):
    db_path = tmp_path / "cli.db"
    monkeypatch.setenv("CONNECTION_STRING", f"sqlite+aiosqlite:///{db_path.as_posix()}")
    monkeypatch.setenv("DEMODATA", "False")
    return tmp_path


def run_cli(capsys, *argv):
    exit_code = main(list(argv))
    captured = capsys.readouterr()
    return exit_code, json.loads(captured.out)


def test_cli_create_and_list(cli_env, capsys):
    exit_code, created = run_cli(
        capsys, "ItemType", "create", '{"name": "group"}', "--drop"
    )
    assert exit_code == 0
    assert created["name"] == "group"

    exit_code, listed = run_cli(capsys, "ItemType", "list", "{}")
    assert exit_code == 0
    assert [row["name"] for row in listed] == ["group"]


def test_cli_get_accepts_string_uuid(cli_env, capsys):
    _, created = run_cli(capsys, "ItemType", "create", '{"name": "group"}', "--drop")

    exit_code, loaded = run_cli(
        capsys, "ItemType", "get", json.dumps({"id": created["id"]})
    )
    assert exit_code == 0
    assert loaded["id"] == created["id"]


def test_cli_update_and_delete(cli_env, capsys):
    _, created = run_cli(capsys, "ItemType", "create", '{"name": "group"}', "--drop")

    exit_code, updated = run_cli(
        capsys,
        "ItemType",
        "update",
        json.dumps({"id": created["id"], "name": "renamed"}),
    )
    assert exit_code == 0
    assert updated["name"] == "renamed"

    exit_code, deleted = run_cli(
        capsys, "ItemType", "delete", json.dumps({"id": created["id"]})
    )
    assert exit_code == 0
    assert deleted["ok"] is True


def test_cli_payload_file_with_bom(cli_env, capsys):
    payload_path = cli_env / "payload.json"
    payload_path.write_text('{"name": "group"}', encoding="utf-8-sig")

    exit_code, created = run_cli(
        capsys, "ItemType", "create", f"@{payload_path}", "--drop"
    )
    assert exit_code == 0
    assert created["name"] == "group"


def test_cli_list_with_filter_and_order(cli_env, capsys):
    run_cli(capsys, "ItemType", "create", '{"name": "beta"}', "--drop")
    run_cli(capsys, "ItemType", "create", '{"name": "alpha"}')

    exit_code, listed = run_cli(
        capsys,
        "ItemType",
        "list",
        json.dumps({"where": {"name": {"_ilike": "%a%"}}, "order_by": "name"}),
    )
    assert exit_code == 0
    assert [row["name"] for row in listed] == ["alpha", "beta"]


def test_cli_unknown_entity_reports_error(cli_env, capsys):
    exit_code, result = run_cli(capsys, "NoSuchEntity", "list", "{}")
    assert exit_code == 2
    assert result["ok"] is False
    assert "Unknown entity" in result["error"]


def test_cli_cannot_move_an_item(cli_env, capsys):
    """The CLI writes rows directly, so it must apply the tree rule itself."""
    _, item_type = run_cli(capsys, "ItemType", "create", '{"name": "doc"}', "--drop")
    _, parent = run_cli(
        capsys, "Item", "create", json.dumps({"type_id": item_type["id"]})
    )
    _, item = run_cli(
        capsys, "Item", "create", json.dumps({"type_id": item_type["id"]})
    )

    exit_code, result = run_cli(
        capsys,
        "Item",
        "update",
        json.dumps({"id": item["id"], "parent_id": parent["id"]}),
    )

    assert exit_code == 2
    assert result["code"] == "tree_use_move"

    _, reloaded = run_cli(capsys, "Item", "get", json.dumps({"id": item["id"]}))
    assert reloaded["parent_id"] is None


def test_cli_cannot_set_a_path(cli_env, capsys):
    _, item_type = run_cli(capsys, "ItemType", "create", '{"name": "doc"}', "--drop")
    _, item = run_cli(
        capsys, "Item", "create", json.dumps({"type_id": item_type["id"]})
    )

    exit_code, result = run_cli(
        capsys,
        "Item",
        "update",
        json.dumps({"id": item["id"], "path": "forged"}),
    )

    assert exit_code == 2
    assert result["code"] == "tree_path_readonly"
