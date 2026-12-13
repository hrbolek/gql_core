import uuid

import pytest
from sqlalchemy import text

from src.DBDefinitions import ItemModel, ItemTypeModel
from src.DBDefinitions.runtime import DatabaseRuntime, DatabaseSettings, TopologyError


@pytest.mark.asyncio
async def test_runtime_starts_and_serves_sessions(monkeypatch, tmp_path):
    db_path = tmp_path / "runtime.db"
    monkeypatch.setenv("CONNECTION_STRING", f"sqlite+aiosqlite:///{db_path.as_posix()}")
    monkeypatch.setenv("DEMODATA", "False")

    runtime = DatabaseRuntime()
    await runtime.stop()

    await runtime.start(DatabaseSettings(make_drop=True, make_up=True, seed_data=True))
    assert runtime.is_started is True

    async with runtime.session() as session:
        item_type = ItemTypeModel(name="group")
        session.add(item_type)
        await session.commit()
        assert item_type.name == "group"

    await runtime.stop()
    assert runtime.is_started is False


@pytest.mark.asyncio
async def test_runtime_seed_is_skipped_without_systemdata(monkeypatch, tmp_path):
    db_path = tmp_path / "runtime2.db"
    monkeypatch.setenv("CONNECTION_STRING", f"sqlite+aiosqlite:///{db_path.as_posix()}")
    monkeypatch.setenv("DEMODATA", "False")
    monkeypatch.setenv("SYSTEMDATA_PATH", str(tmp_path / "missing.json"))

    runtime = DatabaseRuntime()
    await runtime.stop()
    await runtime.start(DatabaseSettings(make_drop=True, make_up=True, seed_data=True))

    async with runtime.session() as session:
        from sqlalchemy import func, select

        count = await session.scalar(select(func.count()).select_from(ItemTypeModel))
        assert count == 0

    await runtime.stop()


@pytest.mark.asyncio
async def test_runtime_refuses_to_start_on_a_broken_tree(monkeypatch, tmp_path):
    """A stale path would make the forward and reverse lookups disagree.

    The service must stop instead of answering authorization questions from
    damaged topology.
    """
    db_path = tmp_path / "runtime3.db"
    monkeypatch.setenv("CONNECTION_STRING", f"sqlite+aiosqlite:///{db_path.as_posix()}")
    monkeypatch.setenv("DEMODATA", "False")
    monkeypatch.setenv("SYSTEMDATA_PATH", str(tmp_path / "missing.json"))

    runtime = DatabaseRuntime()
    await runtime.stop()
    await runtime.start(DatabaseSettings(make_drop=True, make_up=True, seed_data=True))

    # Write a row whose path does not match its parent, the way a direct SQL
    # write or an old bug would. A type is an item as well, so it needs a path
    # too; only the child is left stale.
    async with runtime.session() as session:
        type_id = uuid.uuid4()
        item_type = ItemTypeModel(id=type_id, name="doc", path=str(type_id))
        session.add(item_type)
        await session.flush()

        parent_id = uuid.uuid4()
        parent = ItemModel(id=parent_id, type_id=type_id, path=str(parent_id))
        session.add(parent)
        await session.flush()

        child = ItemModel(type_id=type_id, parent_id=parent_id, path="stale")
        session.add(child)
        await session.commit()

    await runtime.stop()

    with pytest.raises(TopologyError) as error:
        await runtime.start(DatabaseSettings(make_drop=False, make_up=False, seed_data=False))

    assert len(error.value.problems) == 1
    assert error.value.problems[0]["item_id"] == child.id
    assert runtime.is_started is False

    await runtime.stop()


@pytest.mark.asyncio
async def test_runtime_can_skip_the_topology_check(monkeypatch, tmp_path):
    """The check is a startup gate, not a permanent constraint on the runtime."""
    db_path = tmp_path / "runtime4.db"
    monkeypatch.setenv("CONNECTION_STRING", f"sqlite+aiosqlite:///{db_path.as_posix()}")
    monkeypatch.setenv("DEMODATA", "False")
    monkeypatch.setenv("SYSTEMDATA_PATH", str(tmp_path / "missing.json"))

    runtime = DatabaseRuntime()
    await runtime.stop()
    await runtime.start(DatabaseSettings(make_drop=True, make_up=True, seed_data=True))

    async with runtime.session() as session:
        type_id = uuid.uuid4()
        item_type = ItemTypeModel(id=type_id, name="doc", path=str(type_id))
        session.add(item_type)
        await session.flush()
        item = ItemModel(type_id=type_id, path="stale")
        session.add(item)
        await session.commit()

    await runtime.stop()

    await runtime.start(
        DatabaseSettings(make_drop=False, make_up=False, seed_data=False, check_paths=False)
    )
    assert runtime.is_started is True

    await runtime.stop()