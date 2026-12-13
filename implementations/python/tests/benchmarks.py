"""Reproducible benchmarks of the authorization queries.

Run with::

    python -m tests.benchmarks

Every measurement prints the elapsed time, the number of SQL statements, the
number of input objects and the number of results, so a claim of speedup can be
checked instead of trusted.

The dataset is built in memory on SQLite, so the numbers show relative cost, not
production latency. What matters is how the cost grows with the input size.
"""

from __future__ import annotations

import asyncio
import contextlib
import dataclasses
import os
import time
import uuid

os.environ.setdefault("CONNECTION_STRING", "sqlite+aiosqlite:///:memory:")
os.environ.setdefault("DEMODATA", "False")

from sqlalchemy import event  # noqa: E402

from src.DBDefinitions import (  # noqa: E402
    ItemModel,
    ItemTypeModel,
    LinkModel,
    RoleModel,
    RoleTypeModel,
    startEngine,
    ComposeConnectionString,
)
from src.Dataloaders import LoaderMap  # noqa: E402
from src.ServiceDefinitions import ServiceContext  # noqa: E402
from src.ServiceDefinitions.Domain_Core.RBACService import PermissionScope  # noqa: E402


@dataclasses.dataclass
class Measurement:
    """One benchmark result."""

    name: str
    seconds: float
    statements: int
    inputs: int
    results: int

    def line(self) -> str:
        return (
            f"{self.name:<44} {self.seconds * 1000:8.2f} ms "
            f"{self.statements:5d} SQL {self.inputs:6d} in {self.results:6d} out"
        )


class StatementCounter:
    """Count SQL statements issued on one engine."""

    def __init__(self, engine):
        self.engine = engine
        self.count = 0

    def __enter__(self):
        event.listen(self.engine.sync_engine, "before_cursor_execute", self._on)
        return self

    def __exit__(self, *exc_info):
        event.remove(self.engine.sync_engine, "before_cursor_execute", self._on)

    def _on(self, *args, **kwargs):
        self.count += 1


async def measure(name, coroutine_factory, engine, inputs=0):
    """Run one coroutine and record time, statements and result size."""
    with StatementCounter(engine) as counter:
        started = time.perf_counter()
        result = await coroutine_factory()
        elapsed = time.perf_counter() - started

    if isinstance(result, (list, set, tuple)):
        size = len(result)
    elif hasattr(result, "allowed"):
        size = len(result.allowed)
    elif hasattr(result, "items"):
        size = len(result.items)
    else:
        size = 1 if result else 0

    return Measurement(name, elapsed, counter.count, inputs, size)


async def build_dataset(ctx, item_count, subject_count):
    """A tree of items, a container per item, roles for every subject."""
    doc_type = await ctx.Services.ItemService.Create(ctx, ItemTypeModel(name="doc"))
    folder_type = await ctx.Services.ItemService.Create(ctx, ItemTypeModel(name="folder"))

    root = await ctx.Services.ItemService.Create(ctx, ItemModel(type_id=folder_type.id))
    items = []
    for _ in range(item_count):
        items.append(
            await ctx.Services.ItemService.Create(
                ctx, ItemModel(type_id=doc_type.id, parent_id=root.id)
            )
        )

    subjects = []
    for _ in range(subject_count):
        subjects.append(
            await ctx.Services.ItemService.Create(ctx, ItemModel(type_id=doc_type.id))
        )

    role_type = await ctx.Services.RBACService.CreateRoleType(
        ctx, RoleTypeModel(name="reader")
    )
    await ctx.Services.RBACService.CreateOperation(ctx, "Doc.Read")
    await ctx.Services.RBACService.AssignOperation(ctx, role_type.id, "Doc.Read")

    for item in items:
        await ctx.Services.ItemService.Create(
            ctx, LinkModel(item_id=item.id, container_id=root.id)
        )
        for subject in subjects:
            await ctx.Services.RBACService.CreateRole(
                ctx,
                RoleModel(item_id=item.id, roletype_id=role_type.id, subject_id=subject.id),
            )

    return {
        "doc_type": doc_type,
        "folder_type": folder_type,
        "root": root,
        "items": items,
        "subjects": subjects,
    }


async def run():
    maker = await startEngine(ComposeConnectionString(), makeDrop=True, makeUp=True)
    engine = maker.kw["bind"]

    measurements = []

    async with maker() as session:
        ctx = ServiceContext(loaders=LoaderMap(session), user={"id": str(uuid.uuid4())})
        data = await build_dataset(ctx, item_count=100, subject_count=5)
        await session.commit()

        item_ids = [item.id for item in data["items"]]
        subject_id = data["subjects"][0].id
        one_item = item_ids[0]

        # single authorization
        measurements.append(
            await measure(
                "Authorize (1 item)",
                lambda: ctx.Services.RBACService.Authorize(
                    ctx, one_item, "Doc.Read", subject_id=subject_id
                ),
                engine,
                inputs=1,
            )
        )

        # batch authorization at three sizes
        for size in (10, 100):
            batch = item_ids[:size]
            measurements.append(
                await measure(
                    f"AuthorizeMany ({size} items)",
                    lambda batch=batch: ctx.Services.RBACService.AuthorizeMany(
                        ctx, batch, "Doc.Read", subject_id=subject_id
                    ),
                    engine,
                    inputs=size,
                )
            )

        # explain on and off
        measurements.append(
            await measure(
                "Authorize (explain=False)",
                lambda: ctx.Services.RBACService.Authorize(
                    ctx, one_item, "Doc.Read", subject_id=subject_id, explain=False
                ),
                engine,
                inputs=1,
            )
        )
        measurements.append(
            await measure(
                "Authorize (explain=True)",
                lambda: ctx.Services.RBACService.Authorize(
                    ctx, one_item, "Doc.Read", subject_id=subject_id, explain=True
                ),
                engine,
                inputs=1,
            )
        )

        # search directions
        measurements.append(
            await measure(
                "ItemsOfSubject (direct)",
                lambda: ctx.Services.RBACService.ItemsOfSubject(
                    ctx, subject_id, scope=PermissionScope.DIRECT
                ),
                engine,
                inputs=1,
            )
        )
        measurements.append(
            await measure(
                "ItemsOfSubject (ancestors)",
                lambda: ctx.Services.RBACService.ItemsOfSubject(
                    ctx, subject_id, scope=PermissionScope.ANCESTORS
                ),
                engine,
                inputs=1,
            )
        )
        measurements.append(
            await measure(
                "ItemsOfSubject (containers)",
                lambda: ctx.Services.RBACService.ItemsOfSubject(
                    ctx, subject_id, scope=PermissionScope.CONTAINERS
                ),
                engine,
                inputs=1,
            )
        )
        measurements.append(
            await measure(
                "SubjectsOnItem (direct)",
                lambda: ctx.Services.RBACService.SubjectsOnItem(
                    ctx, one_item, scope=PermissionScope.DIRECT
                ),
                engine,
                inputs=1,
            )
        )

        # lookups
        measurements.append(
            await measure(
                "LookupItems (direct)",
                lambda: ctx.Services.RBACService.LookupItems(
                    ctx, subject_id, "Doc.Read", scope=PermissionScope.DIRECT
                ),
                engine,
                inputs=1,
            )
        )
        measurements.append(
            await measure(
                "LookupSubjects (direct)",
                lambda: ctx.Services.RBACService.LookupSubjects(
                    ctx, one_item, "Doc.Read", scope=PermissionScope.DIRECT
                ),
                engine,
                inputs=1,
            )
        )

        # paging
        measurements.append(
            await measure(
                "ItemsOfSubjectPage (limit 10)",
                lambda: ctx.Services.RBACService.ItemsOfSubjectPage(
                    ctx, subject_id, scope=PermissionScope.DIRECT, limit=10
                ),
                engine,
                inputs=1,
            )
        )

        # explain paths
        measurements.append(
            await measure(
                "Explain (1 path)",
                lambda: ctx.Services.RBACService.Explain(
                    ctx, subject_id, one_item, "Doc.Read"
                ),
                engine,
                inputs=1,
            )
        )

    print()
    print(f"dataset: {len(data['items'])} items, {len(data['subjects'])} subjects")
    print()
    for measurement in measurements:
        print(measurement.line())
    print()

    await engine.dispose()


if __name__ == "__main__":
    asyncio.run(run())
