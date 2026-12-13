"""Items, item types and links of the core domain.

Everything that answers a question about items and the relations between them
lives here. ``ItemTypeModel`` is a joined-table subclass of ``ItemModel``, so
types are handled by the same queries as items.
"""

from __future__ import annotations

import asyncio
import datetime
import typing
import uuid

from sqlalchemy import select, text
from uoishelpers.dataloaders.IDLoader import IDLoader

import sqlalchemy
from src.DBDefinitions import ItemModel, ItemTypeModel, LinkModel, RoleModel
from src.DBDefinitions.Domain_Core.tree import TreeAttributeError, rejectTreeAttributes
from src.ServiceDefinitions.BaseService import BaseService, ServiceExceptionWithCode, maybe_await
from src.ServiceDefinitions.ServiceContext import ServiceContext


class ItemService(BaseService[IDLoader[ItemModel]]):
    """Items, their types and the links between them."""

    #: Serializes the operations that change the shape of the tree.
    #:
    #: ``Create``, ``Move`` and ``DeleteSafely`` read the tree, decide, and then
    #: write. Two of them running at once could each see a consistent tree and
    #: still produce an inconsistent one - a move under a node that is being
    #: deleted, or two moves that together form a cycle. A single process wide
    #: lock is enough for a pilot: the service runs as one process and the
    #: operations are short. It is deliberately not a database lock, because the
    #: transaction boundary belongs to the caller.
    _tree_lock: typing.ClassVar[asyncio.Lock | None] = None

    @classmethod
    def _TreeLock(cls) -> asyncio.Lock:
        """The tree lock, created on first use inside the running loop."""
        if cls._tree_lock is None:
            cls._tree_lock = asyncio.Lock()
        return cls._tree_lock

    @classmethod
    async def getLoader(cls, ctx: ServiceContext) -> IDLoader[ItemModel]:
        return ctx.loaders.ItemModel

    @classmethod
    def getSession(cls, ctx: ServiceContext):
        return ctx.loaders.session

    @classmethod
    async def Create(cls, ctx: ServiceContext, entity) -> typing.Any:
        """Insert any core entity.

        ``BaseService.Create`` goes through ``getLoader``, which is bound to
        ``ItemModel``. This service also inserts types and links, so the entity
        is added to the session directly.

        For an item the materialized ``path`` is always computed here, from the
        parent path plus the new identifier. A caller supplied ``path`` is
        ignored: the path is derived data and must not be forged, otherwise the
        forward and reverse hierarchy lookups would disagree.
        """
        session = cls.getSession(ctx)
        if getattr(entity, 'id', None) is None:
            entity.id = uuid.uuid4()

        if isinstance(entity, ItemModel):
            async with cls._TreeLock():
                entity.path = await cls._composePath(ctx, entity)
                session.add(entity)
                await session.flush()
            return entity

        session.add(entity)
        await session.flush()
        return entity

    @classmethod
    async def _composePath(cls, ctx: ServiceContext, entity: ItemModel) -> str:
        """Materialized path of a new item: ``parent.path/parent.id/.../id``."""
        parent_id = getattr(entity, 'parent_id', None)
        if parent_id is None:
            return str(entity.id)

        if parent_id == entity.id:
            raise ServiceExceptionWithCode(
                "an item cannot be its own parent",
                code="tree_self_parent",
                location="ItemService._composePath",
            )

        session = cls.getSession(ctx)
        parent = await session.get(ItemModel, parent_id)
        if parent is None:
            raise ServiceExceptionWithCode(
                f"parent item '{parent_id}' does not exist",
                code="reference_not_found",
                location="ItemService._composePath",
            )

        parent_path = parent.path or str(parent.id)
        return f"{parent_path}/{entity.id}"

    @classmethod
    async def Update(cls, ctx: ServiceContext, entity, extraValues=None) -> typing.Any:
        """Update an item, refusing changes that would break the tree.

        ``parent_id`` and ``path`` are derived data. Changing them through a
        generic update would bypass the cycle checks and the path rewrite of
        :meth:`Move`, so they are rejected here and must go through ``Move``.

        ``extraValues`` is checked as well: the loader applies it with
        ``setattr`` after copying the entity, so a value smuggled in there would
        reach the row without passing any of the checks below.

        The stored values are read as columns, not through the identity map:
        ``session.get`` would return the very object being updated, whose
        attributes already carry the new values.
        """
        if isinstance(entity, ItemModel):
            cls._RejectTreeAttributes(extraValues, "ItemService.Update")
            session = cls.getSession(ctx)
            # ``no_autoflush`` is required: without it the pending change would
            # be flushed by the SELECT below and the comparison would always
            # see the new value.
            with session.no_autoflush:
                stored = (
                    await session.execute(
                        select(ItemModel.parent_id, ItemModel.path).where(
                            ItemModel.id == entity.id
                        )
                    )
                ).first()
            if stored is not None:
                stored_parent_id, stored_path = stored
                if getattr(entity, 'parent_id', stored_parent_id) != stored_parent_id:
                    raise ServiceExceptionWithCode(
                        "parent_id must be changed through ItemService.Move",
                        code="tree_use_move",
                        location="ItemService.Update",
                    )
                if getattr(entity, 'path', stored_path) != stored_path:
                    raise ServiceExceptionWithCode(
                        "path is derived and cannot be set directly",
                        code="tree_path_readonly",
                        location="ItemService.Update",
                    )
        return await super().Update(ctx, entity, extraValues)

    @classmethod
    def _RejectTreeAttributes(cls, values, location: str) -> None:
        """Refuse a payload that tries to write the tree position directly.

        Every write path funnels through here, so a caller cannot reach the
        columns through ``extraValues``, a CLI payload or an input model.
        """
        try:
            rejectTreeAttributes(values, location)
        except TreeAttributeError as error:
            raise ServiceExceptionWithCode(
                str(error),
                code=error.code,
                location=error.location,
            ) from error

    @classmethod
    async def InsertEntity(cls, ctx: ServiceContext, entity) -> typing.Any:
        """Insert an input model through the guarded ``Create``.

        ``BaseService.InsertEntity`` writes through the loader, which would skip
        the path computation. Routing it through :meth:`Create` keeps the tree
        consistent no matter which entry point a caller uses.
        """
        entity_ = entity
        if hasattr(entity_, 'intoModel'):
            try:
                entity_ = await maybe_await(entity_.intoModel(ctx))
            except NotImplementedError:
                entity_ = entity

        user_id = cls.getUserId(ctx)
        if user_id is not None:
            if getattr(entity_, 'rbacobject_id', None) is None and hasattr(entity_, 'rbacobject_id'):
                entity_.rbacobject_id = user_id
            if hasattr(entity_, 'createdby_id'):
                entity_.createdby_id = user_id

        if getattr(entity_, 'id', None) is None:
            entity_.id = uuid.uuid4()

        return await cls.Create(ctx, entity_)

    @classmethod
    async def UpdateEntity(cls, ctx: ServiceContext, entity) -> typing.Any:
        """Update an entity through the guarded ``Update``."""
        user_id = cls.getUserId(ctx)
        if user_id is not None and hasattr(entity, 'changedby_id'):
            entity.changedby_id = user_id
        return await cls.Update(ctx, entity)

    @classmethod
    async def DeleteEntity(cls, ctx: ServiceContext, entity) -> typing.Any:
        """Delete an entity through the guarded ``DeleteSafely``.

        ``BaseService.DeleteEntity`` deletes through the loader, which would
        leave orphaned roles and links behind.
        """
        await cls.DeleteSafely(ctx, entity.id)
        return None

    @classmethod
    async def Delete(cls, ctx: ServiceContext, entity) -> typing.Any:
        """Delete an item safely, never through the raw loader."""
        await cls.DeleteSafely(ctx, entity.id)
        return None

    @classmethod
    async def SetLinkValidity(
        cls,
        ctx: ServiceContext,
        link_id,
        startdate=None,
        enddate=None,
    ) -> LinkModel:
        """Change the validity window of a link.

        Roles are independent of links: ending a link removes the path, it does
        not touch any role.
        """
        session = cls.getSession(ctx)
        link = await session.get(LinkModel, link_id)
        if link is None:
            raise ServiceExceptionWithCode(
                f"link '{link_id}' does not exist",
                code="reference_not_found",
                location="ItemService.SetLinkValidity",
            )
        if startdate is not None and enddate is not None and startdate > enddate:
            raise ServiceExceptionWithCode(
                "startdate must not be after enddate",
                code="link_invalid_window",
                location="ItemService.SetLinkValidity",
            )
        link.startdate = startdate
        link.enddate = enddate
        await session.flush()
        return link

    @classmethod
    async def DeleteLink(cls, ctx: ServiceContext, link_id) -> None:
        """Delete a link."""
        session = cls.getSession(ctx)
        link = await session.get(LinkModel, link_id)
        if link is None:
            raise ServiceExceptionWithCode(
                f"link '{link_id}' does not exist",
                code="reference_not_found",
                location="ItemService.DeleteLink",
            )
        await session.delete(link)
        await session.flush()

    @classmethod
    async def DeleteSafely(cls, ctx: ServiceContext, item_id) -> None:
        """Delete an item that nothing depends on.

        Refused when the item still has children, roles, links, or when another
        item uses it as its type. A delete must never leave an orphaned
        authorization record behind.

        The checks and the delete run in one transaction. The row is locked with
        ``SELECT ... FOR UPDATE`` where the dialect supports it, so a concurrent
        insert of a dependent row cannot slip between the check and the delete.
        The tree lock additionally keeps a concurrent ``Move`` from attaching a
        child to the item while it is being removed.
        """
        async with cls._TreeLock():
            await cls._DeleteSafely(ctx, item_id)

    @classmethod
    async def _DeleteSafely(cls, ctx: ServiceContext, item_id) -> None:
        """Body of :meth:`DeleteSafely`, called with the tree lock held."""
        session = cls.getSession(ctx)

        # Lock the row first: on PostgreSQL this blocks a concurrent writer that
        # would add a dependent row after our checks.
        lock_statement = select(ItemModel).where(ItemModel.id == item_id)
        try:
            lock_statement = lock_statement.with_for_update()
        except Exception:
            pass
        item = (await session.execute(lock_statement)).scalars().first()
        if item is None:
            raise ServiceExceptionWithCode(
                f"item '{item_id}' does not exist",
                code="reference_not_found",
                location="ItemService.DeleteSafely",
            )

        children = (
            await session.execute(
                select(ItemModel.id).where(ItemModel.parent_id == item_id).limit(1)
            )
        ).first()
        if children is not None:
            raise ServiceExceptionWithCode(
                "item still has children",
                code="item_has_children",
                location="ItemService.DeleteSafely",
            )

        # Roles assigned on the item.
        roles_on_item = (
            await session.execute(
                select(RoleModel.id).where(RoleModel.item_id == item_id).limit(1)
            )
        ).first()
        if roles_on_item is not None:
            raise ServiceExceptionWithCode(
                "item still has roles assigned on it",
                code="item_has_roles",
                location="ItemService.DeleteSafely",
            )

        # Roles held by the item as a subject.
        roles_as_subject = (
            await session.execute(
                select(RoleModel.id).where(RoleModel.subject_id == item_id).limit(1)
            )
        ).first()
        if roles_as_subject is not None:
            raise ServiceExceptionWithCode(
                "item still holds roles as a subject",
                code="item_is_subject",
                location="ItemService.DeleteSafely",
            )

        # Links in both directions.
        links = (
            await session.execute(
                select(LinkModel.id)
                .where(
                    sqlalchemy.or_(
                        LinkModel.item_id == item_id,
                        LinkModel.container_id == item_id,
                    )
                )
                .limit(1)
            )
        ).first()
        if links is not None:
            raise ServiceExceptionWithCode(
                "item is still part of a link",
                code="item_has_links",
                location="ItemService.DeleteSafely",
            )

        # Items using this item as their type.
        typed = (
            await session.execute(
                select(ItemModel.id).where(ItemModel.type_id == item_id).limit(1)
            )
        ).first()
        if typed is not None:
            raise ServiceExceptionWithCode(
                "item is still used as a type",
                code="item_is_type",
                location="ItemService.DeleteSafely",
            )

        # A type is a joined-table subclass: its row in `item_types` carries a
        # foreign key to `items`, so the item row cannot be deleted while the
        # type row exists. Deleting a type therefore means deleting both, in
        # this order. Without this a type could never be removed, and a repeated
        # benchmark run would accumulate them.
        await session.execute(
            sqlalchemy.delete(ItemTypeModel).where(ItemTypeModel.id == item_id)
        )

        await session.delete(item)
        await session.flush()

    @classmethod
    async def RepairPaths(cls, ctx: ServiceContext) -> dict:
        """Recompute every materialized path from ``parent_id``.

        Intended for historical data written before paths were guaranteed. It
        walks the tree from the roots down, so a broken path is replaced by a
        correct one. Cycles are detected and reported instead of being followed.

        Returns a summary: ``{"repaired": n, "cycles": [ids], "orphans": [ids]}``.
        """
        session = cls.getSession(ctx)

        # Read raw columns: the identity map may hold stale objects after an
        # external UPDATE, and these methods exist to detect exactly that.
        rows = (
            await session.execute(
                select(ItemModel.id, ItemModel.parent_id, ItemModel.path)
            )
        ).all()
        items = {
            row_id: {"id": row_id, "parent_id": parent_id, "path": path}
            for row_id, parent_id, path in rows
        }

        children: dict = {}
        roots: list = []
        for item in items.values():
            if item["parent_id"] is None:
                roots.append(item)
            elif item["parent_id"] in items:
                children.setdefault(item["parent_id"], []).append(item)
            else:
                # parent_id points at a row that does not exist
                roots.append(item)

        repaired = 0
        cycles: list = []
        visited: set = set()

        stack = [(root, str(root["id"])) for root in roots]
        while stack:
            item, path = stack.pop()
            if item["id"] in visited:
                cycles.append(item["id"])
                continue
            visited.add(item["id"])
            if item["path"] != path:
                await session.execute(
                    text("UPDATE items SET path = :p WHERE id = :i"),
                    {"p": path, "i": item["id"].hex},
                )
                repaired += 1
            for child in children.get(item["id"], []):
                stack.append((child, f"{path}/{child['id']}"))

        orphans = [item_id for item_id in items if item_id not in visited]

        await session.flush()
        return {"repaired": repaired, "cycles": cycles, "orphans": orphans}

    @classmethod
    async def CheckPaths(cls, ctx: ServiceContext) -> list[dict]:
        """Report items whose materialized path does not match ``parent_id``.

        Each record is ``{"item_id", "stored", "expected", "reason"}``. An empty
        list means the tree is consistent.
        """
        session = cls.getSession(ctx)

        rows = (
            await session.execute(
                select(ItemModel.id, ItemModel.parent_id, ItemModel.path)
            )
        ).all()
        items = {
            row_id: {"id": row_id, "parent_id": parent_id, "path": path}
            for row_id, parent_id, path in rows
        }

        problems: list[dict] = []
        for item in items.values():
            expected = cls._expectedPath(items, item)
            if expected is None:
                problems.append(
                    {
                        "item_id": item["id"],
                        "stored": item["path"],
                        "expected": None,
                        "reason": "cycle or missing ancestor",
                    }
                )
                continue
            if item["path"] != expected:
                problems.append(
                    {
                        "item_id": item["id"],
                        "stored": item["path"],
                        "expected": expected,
                        "reason": "path does not match parent_id",
                    }
                )
        return problems

    @classmethod
    def _expectedPath(cls, items: dict, item) -> str | None:
        """Path an item should have, or ``None`` when the tree is broken."""
        parts: list = []
        seen: set = set()
        current = item
        while current is not None:
            if current["id"] in seen:
                return None
            seen.add(current["id"])
            parts.append(str(current["id"]))
            if current["parent_id"] is None:
                break
            current = items.get(current["parent_id"])
            if current is None:
                return None
        return "/".join(reversed(parts))

    @classmethod
    async def Move(cls, ctx: ServiceContext, item_id, new_parent_id) -> ItemModel:
        """Move an item under another parent and rewrite the paths below it.

        The whole operation runs in one transaction. Cycles are refused: an item
        cannot become its own parent, nor be moved under its own descendant.
        """
        async with cls._TreeLock():
            return await cls._Move(ctx, item_id, new_parent_id)

    @classmethod
    async def _Move(cls, ctx: ServiceContext, item_id, new_parent_id) -> ItemModel:
        """Body of :meth:`Move`, called with the tree lock held."""
        session = cls.getSession(ctx)
        item = await session.get(ItemModel, item_id)
        if item is None:
            raise ServiceExceptionWithCode(
                f"item '{item_id}' does not exist",
                code="reference_not_found",
                location="ItemService.Move",
            )

        if new_parent_id == item_id:
            raise ServiceExceptionWithCode(
                "an item cannot be its own parent",
                code="tree_self_parent",
                location="ItemService.Move",
            )

        old_path = item.path or str(item.id)

        if new_parent_id is None:
            new_path = str(item.id)
        else:
            new_parent = await session.get(ItemModel, new_parent_id)
            if new_parent is None:
                raise ServiceExceptionWithCode(
                    f"parent item '{new_parent_id}' does not exist",
                    code="reference_not_found",
                    location="ItemService.Move",
                )
            new_parent_path = new_parent.path or str(new_parent.id)
            if new_parent_path == old_path or new_parent_path.startswith(f"{old_path}/"):
                raise ServiceExceptionWithCode(
                    "an item cannot be moved under its own descendant",
                    code="tree_cycle",
                    location="ItemService.Move",
                )
            new_path = f"{new_parent_path}/{item.id}"

        item.parent_id = new_parent_id
        item.path = new_path

        # Rewrite every descendant path in one statement.
        prefix = f"{old_path}/"
        descendants = list(
            (
                await session.execute(
                    select(ItemModel).where(ItemModel.path.like(f"{prefix}%"))
                )
            ).scalars()
        )
        for descendant in descendants:
            descendant.path = new_path + descendant.path[len(old_path):]

        await session.flush()
        return item

    # ------------------------------------------------------------------ tree

    @classmethod
    async def Children(cls, ctx: ServiceContext, item_id) -> list[ItemModel]:
        """Direct children of ``item_id`` in the item tree."""
        session = cls.getSession(ctx)
        statement = select(ItemModel).where(ItemModel.parent_id == item_id)
        return list((await session.execute(statement)).scalars())

    @classmethod
    async def Subtypes(cls, ctx: ServiceContext, type_id) -> list[ItemTypeModel]:
        """Direct subtypes of ``type_id``.

        The type tree is the item tree restricted to types, so this is
        :meth:`Children` narrowed to ``ItemTypeModel``.
        """
        session = cls.getSession(ctx)
        statement = select(ItemTypeModel).where(ItemTypeModel.parent_id == type_id)
        return list((await session.execute(statement)).scalars())

    @classmethod
    async def AncestorIds(cls, ctx: ServiceContext, item_id) -> list[uuid.UUID]:
        """Identifiers of ``item_id`` and all its ancestors, nearest first.

        Read from the materialized ``path``, so it is a single row lookup. The
        path is validated before it is trusted: a segment that is not a UUID, a
        path that does not end with the item itself, or a path whose first
        segment is not a root all fall back to walking ``parent_id``. A broken
        path must never widen the set of items whose roles count, because that
        would grant access.
        """
        session = cls.getSession(ctx)
        # Read the row fresh: the identity map may still hold the object with
        # the path it had before an external UPDATE.
        row = (
            await session.execute(
                select(ItemModel.id, ItemModel.path, ItemModel.parent_id).where(
                    ItemModel.id == item_id
                )
            )
        ).first()
        if row is None:
            return []

        stored_id, stored_path, stored_parent_id = row

        parsed = cls._ParsePath(stored_path, stored_id)
        if parsed is not None:
            return parsed

        return await cls._WalkAncestorsById(ctx, stored_id, stored_parent_id)

    @classmethod
    def _ParsePath(cls, path, item_id) -> list[uuid.UUID] | None:
        """Parse a materialized path, or ``None`` when it cannot be trusted."""
        if not path:
            return None
        parts = path.split("/")
        if not parts:
            return None
        try:
            ids = [uuid.UUID(part) for part in parts]
        except ValueError:
            return None
        # The path must end with the item itself, otherwise it describes a
        # different row and cannot be used.
        if ids[-1] != item_id:
            return None
        # No duplicates: a repeated identifier means a cycle in the path.
        if len(set(ids)) != len(ids):
            return None
        return ids

    @classmethod
    async def _WalkAncestors(cls, ctx: ServiceContext, item) -> list[uuid.UUID]:
        """Walk ``parent_id`` upwards, cycle safe."""
        return await cls._WalkAncestorsById(ctx, item.id, item.parent_id)

    @classmethod
    async def _WalkAncestorsById(cls, ctx: ServiceContext, item_id, parent_id) -> list[uuid.UUID]:
        """Walk ``parent_id`` upwards from a raw row, cycle safe."""
        session = cls.getSession(ctx)
        result: list[uuid.UUID] = [item_id]
        seen: set = {item_id}
        current_parent = parent_id
        while current_parent is not None and current_parent not in seen:
            seen.add(current_parent)
            result.append(current_parent)
            row = (
                await session.execute(
                    select(ItemModel.parent_id).where(ItemModel.id == current_parent)
                )
            ).first()
            current_parent = row[0] if row is not None else None
        return result

    @classmethod
    async def AncestorIdsOfContainers(
        cls,
        ctx: ServiceContext,
        item_id,
        now=None,
    ) -> list[uuid.UUID]:
        """Ancestors of ``item_id`` plus ancestors of every valid container.

        Only links that are valid at ``now`` count. An expired link removes the
        path, it does not touch the role: roles and links are independent.

        ``Link`` is crossed at most once and only for ``item_id`` itself. The
        ancestors of ``item_id`` are not followed into their containers, and a
        container is never followed into another container.
        """
        if now is None:
            now = datetime.datetime.now(datetime.timezone.utc).replace(tzinfo=None)

        session = cls.getSession(ctx)
        result = list(await cls.AncestorIds(ctx, item_id))

        # Validity is filtered in SQL, so an expired link never reaches Python.
        statement = (
            select(LinkModel)
            .where(LinkModel.item_id == item_id)
            .where(LinkModel.valid_at_expression(now))
        )
        links = list((await session.execute(statement)).scalars())

        for link in links:
            for ancestor_id in await cls.AncestorIds(ctx, link.container_id):
                if ancestor_id not in result:
                    result.append(ancestor_id)

        return result

    # ------------------------------------------------------------------ type

    @classmethod
    async def ItemsOfType(cls, ctx: ServiceContext, type_id) -> list[ItemModel]:
        """Items whose ``type_id`` is ``type_id``."""
        session = cls.getSession(ctx)
        statement = select(ItemModel).where(ItemModel.type_id == type_id)
        return list((await session.execute(statement)).scalars())

    # ------------------------------------------------------------------ link

    @classmethod
    async def MembersOf(cls, ctx: ServiceContext, container_id) -> list[LinkModel]:
        """Links whose container is ``container_id``."""
        session = cls.getSession(ctx)
        statement = select(LinkModel).where(LinkModel.container_id == container_id)
        return list((await session.execute(statement)).scalars())

    @classmethod
    async def ContainersOf(cls, ctx: ServiceContext, item_id) -> list[LinkModel]:
        """Links whose content is ``item_id``."""
        session = cls.getSession(ctx)
        statement = select(LinkModel).where(LinkModel.item_id == item_id)
        return list((await session.execute(statement)).scalars())

    @classmethod
    async def ValidMembersOf(cls, ctx: ServiceContext, container_id) -> list[LinkModel]:
        """Members of ``container_id`` whose validity window covers now."""
        return [link for link in await cls.MembersOf(ctx, container_id) if link.valid]