"""Roles, role types, operations and the permissions they grant.

The source of truth is the ``roles`` table:

    select * from roles where item_id = :value

joined with ``role_types`` and, through ``role_type_operations``, with
``operations``. Because ``ItemTypeModel`` is a joined-table subclass of
``ItemModel``, the same query works for an item and for a type.

The authorization system represents one logical set of effective permissions::

    EffectivePermissions(subject_id, item_id, operation_name)

It is not materialized. Every public method is a different query over that same
set, and all of them go through :meth:`RBACService._EffectiveRows`, so they
cannot drift apart.

Scopes
------

``DIRECT``
    roles on the item itself.

``ANCESTORS``
    roles on the item and on its ancestors. ``Link`` is not followed.

``CONTAINERS``
    roles on the item, on its ancestors, on the containers the item is directly
    linked into, and on the ancestors of those containers.

Transitivity limits, enforced by :meth:`ItemService.AncestorIdsOfContainers`:

* ``Link`` is crossed at most once per path,
* ``Link`` is evaluated only for the original item, never for its ancestors,
* a container is never followed into another container,
* a permission obtained through ``Link`` is not propagated to descendants of
  the member,
* permissions are not inherited from an item type to its instances,
* roles granted to a group are not inherited by the group's members.

Roles and links are independent. An expired link removes the path; it does not
touch the role.

``OperationModel`` has no ``id``: the operation name is its primary key and
``role_type_operations`` references it by name. ``IDLoader`` filters on
``dbModel.id``, so operations and assignments are read with a plain ``select``.
"""

from __future__ import annotations

import dataclasses
import datetime
import enum
import typing
import uuid

import sqlalchemy
from sqlalchemy import select
from sqlalchemy.orm import selectinload

from src.DBDefinitions import (
    ItemModel,
    LinkModel,
    OperationModel,
    RoleModel,
    RoleTypeModel,
    RoleTypeOperationModel,
)
from src.ServiceDefinitions.BaseService import BaseService, ServiceExceptionWithCode
from src.ServiceDefinitions.ServiceContext import ServiceContext


class PermissionScope(str, enum.Enum):
    """How far a permission lookup reaches."""

    DIRECT = "direct"
    ANCESTORS = "ancestors"
    CONTAINERS = "containers"


class PermissionPath(str, enum.Enum):
    """How an effective permission was derived."""

    DIRECT = "direct"
    ANCESTOR = "ancestor"
    CONTAINER = "container"
    CONTAINER_ANCESTOR = "container_ancestor"


def _now() -> datetime.datetime:
    """Reference time of one authorization query.

    Every method takes ``now`` once and passes it down, so two parts of the same
    query never disagree about what "valid" means.
    """
    return datetime.datetime.now(datetime.timezone.utc).replace(tzinfo=None)


@dataclasses.dataclass(frozen=True)
class OperationGrant:
    """One operation granted on an item, with the roles that grant it."""

    operation: str
    role_ids: tuple
    roletype_ids: tuple
    subject_ids: tuple
    item_ids: tuple


@dataclasses.dataclass(frozen=True)
class EffectivePermission:
    """One element of the logical permission set, with its provenance."""

    subject_id: typing.Any
    item_id: typing.Any
    operation_name: str
    role_id: typing.Any = None
    roletype_id: typing.Any = None
    granted_on_item_id: typing.Any = None
    path: PermissionPath = PermissionPath.DIRECT
    link_id: typing.Any = None
    container_id: typing.Any = None


@dataclasses.dataclass(frozen=True)
class AuthorizationResult:
    """Outcome of an authorization decision for one or many items."""

    operation: str
    scope: "PermissionScope"
    allowed: list
    denied: list
    grants: list

    @property
    def is_allowed(self) -> bool:
        """True when the single requested item was allowed."""
        return len(self.allowed) > 0 and len(self.denied) == 0


@dataclasses.dataclass(frozen=True)
class PermissionQuery:
    """One question: may ``subject_id`` do ``operation`` on the item?"""

    subject_id: typing.Any
    operation: str


@dataclasses.dataclass(frozen=True)
class PermissionDecision:
    """Answer to one :class:`PermissionQuery`."""

    subject_id: typing.Any
    operation: str
    allowed: bool
    grants: tuple = ()


@dataclasses.dataclass(frozen=True)
class PairsAuthorizationResult:
    """Outcome of deciding many subject/operation pairs on one item."""

    item_id: typing.Any
    scope: "PermissionScope"
    decisions: list

    @property
    def allowed(self) -> list:
        """Pairs that were allowed."""
        return [decision for decision in self.decisions if decision.allowed]

    @property
    def denied(self) -> list:
        """Pairs that were denied."""
        return [decision for decision in self.decisions if not decision.allowed]


@dataclasses.dataclass(frozen=True)
class SubjectGrant:
    """A subject that holds a role on an item, with the operations granted."""

    subject_id: typing.Any
    operations: tuple


@dataclasses.dataclass(frozen=True)
class ItemGrant:
    """An item a subject holds a role on, with the operations granted."""

    item_id: typing.Any
    operations: tuple


@dataclasses.dataclass(frozen=True)
class Page:
    """One page of a potentially large result."""

    items: list
    total: int
    limit: int
    offset: int


class RBACService(BaseService):
    """Roles, role types, operations and the permissions they grant."""

    @classmethod
    def getSession(cls, ctx: ServiceContext):
        return ctx.loaders.session

    # --------------------------------------------------------------- writing

    @classmethod
    async def CreateRole(cls, ctx: ServiceContext, role: RoleModel) -> RoleModel:
        """Insert a role after checking that every referenced object exists.

        All three identifiers are required. A role without a subject can never
        grant anything, so accepting one would only create a row that silently
        does nothing; the database column is ``NOT NULL`` for the same reason.
        """
        await cls._EnsureItemExists(ctx, role.item_id, "role.item_id", required=True)
        await cls._EnsureItemExists(ctx, role.subject_id, "role.subject_id", required=True)
        await cls._EnsureRoleTypeExists(ctx, role.roletype_id)

        session = cls.getSession(ctx)
        session.add(role)
        await session.flush()
        return role

    @classmethod
    async def CreateRoleType(cls, ctx: ServiceContext, role_type: RoleTypeModel) -> RoleTypeModel:
        """Insert a role type.

        ``id`` may be supplied by the caller, which lets a test build a world
        with identifiers it already knows. When omitted, one is generated.
        """
        if role_type.parent_id is not None:
            await cls._EnsureRoleTypeExists(ctx, role_type.parent_id)

        if getattr(role_type, "id", None) is None:
            role_type.id = uuid.uuid4()

        session = cls.getSession(ctx)
        session.add(role_type)
        await session.flush()
        return role_type

    @classmethod
    async def CreateOperation(
        cls,
        ctx: ServiceContext,
        name: str,
        description: str | None = None,
    ) -> OperationModel:
        """Create an operation, refusing a duplicate name."""
        if await cls.OperationByName(ctx, name) is not None:
            raise ServiceExceptionWithCode(
                f"operation '{name}' already exists",
                code="operation_duplicate",
                location="RBACService.CreateOperation",
            )
        session = cls.getSession(ctx)
        operation = OperationModel(name=name, description=description)
        session.add(operation)
        await session.flush()
        return operation

    @classmethod
    async def EnsureOperation(
        cls,
        ctx: ServiceContext,
        name: str,
        description: str | None = None,
    ) -> OperationModel:
        """Return the operation with ``name``, creating it when missing."""
        existing = await cls.OperationByName(ctx, name)
        if existing is not None:
            return existing
        return await cls.CreateOperation(ctx, name, description)

    @classmethod
    async def AssignOperation(
        cls,
        ctx: ServiceContext,
        role_type_id,
        operation_name: str,
    ) -> RoleTypeOperationModel:
        """Grant ``operation_name`` to ``role_type_id``, refusing a duplicate pair."""
        await cls._EnsureRoleTypeExists(ctx, role_type_id)
        if await cls.OperationByName(ctx, operation_name) is None:
            raise ServiceExceptionWithCode(
                f"operation '{operation_name}' does not exist",
                code="operation_not_found",
                location="RBACService.AssignOperation",
            )

        existing = await cls.AssignmentsOf(ctx, role_type_id)
        if any(row.operation_name == operation_name for row in existing):
            raise ServiceExceptionWithCode(
                "operation is already assigned to the role type",
                code="role_type_operation_duplicate",
                location="RBACService.AssignOperation",
            )
        session = cls.getSession(ctx)
        assignment = RoleTypeOperationModel(
            role_type_id=role_type_id,
            operation_name=operation_name,
        )
        session.add(assignment)
        await session.flush()
        return assignment

    @classmethod
    async def UnassignOperation(
        cls,
        ctx: ServiceContext,
        role_type_id,
        operation_name: str,
    ) -> None:
        """Remove the assignment of ``operation_name`` from ``role_type_id``."""
        session = cls.getSession(ctx)
        assignment = await session.get(
            RoleTypeOperationModel, (role_type_id, operation_name)
        )
        if assignment is None:
            raise ServiceExceptionWithCode(
                "operation is not assigned to the role type",
                code="role_type_operation_not_found",
                location="RBACService.UnassignOperation",
            )
        await session.delete(assignment)
        await session.flush()

    @classmethod
    async def RevokeRole(cls, ctx: ServiceContext, role_id) -> None:
        """Delete one role.

        A permission granted by another valid role survives, because the
        permission set is derived from all roles, not from one of them.
        """
        session = cls.getSession(ctx)
        role = await session.get(RoleModel, role_id)
        if role is None:
            raise ServiceExceptionWithCode(
                f"role '{role_id}' does not exist",
                code="role_not_found",
                location="RBACService.RevokeRole",
            )
        await session.delete(role)
        await session.flush()

    @classmethod
    async def SetRoleValidity(
        cls,
        ctx: ServiceContext,
        role_id,
        startdate=None,
        enddate=None,
    ) -> RoleModel:
        """Change the validity window of a role."""
        session = cls.getSession(ctx)
        role = await session.get(RoleModel, role_id)
        if role is None:
            raise ServiceExceptionWithCode(
                f"role '{role_id}' does not exist",
                code="role_not_found",
                location="RBACService.SetRoleValidity",
            )
        if startdate is not None and enddate is not None and startdate > enddate:
            raise ServiceExceptionWithCode(
                "startdate must not be after enddate",
                code="role_invalid_window",
                location="RBACService.SetRoleValidity",
            )
        role.startdate = startdate
        role.enddate = enddate
        await session.flush()
        return role

    # ------------------------------------------------------- reference checks

    @classmethod
    async def _EnsureItemExists(
        cls,
        ctx: ServiceContext,
        item_id,
        label: str,
        required: bool = True,
    ) -> None:
        if item_id is None:
            if not required:
                return
            raise ServiceExceptionWithCode(
                f"{label} is required",
                code="reference_missing",
                location="RBACService._EnsureItemExists",
            )
        session = cls.getSession(ctx)
        if await session.get(ItemModel, item_id) is None:
            raise ServiceExceptionWithCode(
                f"{label} '{item_id}' does not exist",
                code="reference_not_found",
                location="RBACService._EnsureItemExists",
            )

    @classmethod
    async def _EnsureRoleTypeExists(cls, ctx: ServiceContext, role_type_id) -> None:
        if role_type_id is None:
            raise ServiceExceptionWithCode(
                "roletype_id is required",
                code="reference_missing",
                location="RBACService._EnsureRoleTypeExists",
            )
        session = cls.getSession(ctx)
        if await session.get(RoleTypeModel, role_type_id) is None:
            raise ServiceExceptionWithCode(
                f"role type '{role_type_id}' does not exist",
                code="reference_not_found",
                location="RBACService._EnsureRoleTypeExists",
            )

    # --------------------------------------------------------------- reading

    @classmethod
    async def OperationByName(cls, ctx: ServiceContext, name: str) -> OperationModel | None:
        """Operation with the given name, or ``None``."""
        session = cls.getSession(ctx)
        statement = select(OperationModel).where(OperationModel.name == name)
        return (await session.execute(statement)).scalars().first()

    @classmethod
    async def AllOperations(cls, ctx: ServiceContext) -> list[OperationModel]:
        """Every operation, ordered by name."""
        session = cls.getSession(ctx)
        statement = select(OperationModel).order_by(OperationModel.name)
        return list((await session.execute(statement)).scalars())

    @classmethod
    async def AssignmentsOf(
        cls,
        ctx: ServiceContext,
        role_type_id,
    ) -> list[RoleTypeOperationModel]:
        """Assignments granted to ``role_type_id``."""
        session = cls.getSession(ctx)
        statement = select(RoleTypeOperationModel).where(
            RoleTypeOperationModel.role_type_id == role_type_id
        )
        return list((await session.execute(statement)).scalars())

    @classmethod
    async def OperationNamesOf(cls, ctx: ServiceContext, role_type_id) -> list[str]:
        """Operation names granted to ``role_type_id``."""
        return [row.operation_name for row in await cls.AssignmentsOf(ctx, role_type_id)]

    @classmethod
    async def RolesOnItem(cls, ctx: ServiceContext, item_id) -> list[RoleModel]:
        """Roles declared on ``item_id``."""
        session = cls.getSession(ctx)
        statement = select(RoleModel).where(RoleModel.item_id == item_id)
        return list((await session.execute(statement)).scalars())

    @classmethod
    async def RolesOfSubject(cls, ctx: ServiceContext, subject_id) -> list[RoleModel]:
        """Roles held by ``subject_id``."""
        session = cls.getSession(ctx)
        statement = select(RoleModel).where(RoleModel.subject_id == subject_id)
        return list((await session.execute(statement)).scalars())

    @classmethod
    async def RolesWithOperations(cls, ctx: ServiceContext, item_id) -> list[RoleModel]:
        """Roles on ``item_id`` with their role type and that type's operations."""
        session = cls.getSession(ctx)
        statement = (
            select(RoleModel)
            .where(RoleModel.item_id == item_id)
            .options(
                selectinload(RoleModel.roletype).selectinload(RoleTypeModel.operations)
            )
        )
        return list((await session.execute(statement)).scalars())

    # ------------------------------------------------- the single query core

    @classmethod
    def _RoleOperationStatement(cls, now):
        """Base query over valid roles joined with their operations.

        The join, the validity rule and the subject existence rule live here
        once, so no caller can forget one of them. Each caller adds its own
        filters and can be optimized separately.

        ``now`` is the single reference time of the whole authorization query.
        """
        return (
            select(RoleModel, OperationModel.name)
            .join(
                RoleTypeOperationModel,
                RoleTypeOperationModel.role_type_id == RoleModel.roletype_id,
            )
            .join(
                OperationModel,
                OperationModel.name == RoleTypeOperationModel.operation_name,
            )
            .where(RoleModel.valid_at_expression(now))
            .where(
                sqlalchemy.exists().where(ItemModel.id == RoleModel.subject_id)
            )
        )

    @classmethod
    async def _EffectiveRows(
        cls,
        ctx: ServiceContext,
        item_ids,
        now,
        subject_ids=None,
        operation_names=None,
    ) -> list:
        """Valid roles on ``item_ids`` with their operation.

        Every public method funnels through here, so the definition of an
        effective permission exists exactly once. ``subject_ids`` and
        ``operation_names`` are optional filters; ``None`` means "no filter",
        an empty collection means "nothing matches".

        A role whose ``subject_id`` does not exist as an item grants nothing.
        The database cannot enforce that (``subject_id`` carries no foreign key
        on purpose), so the check is part of the query: the subject must be a
        row in ``items``. This keeps fail closed even for historically
        inconsistent data.
        """
        if not item_ids:
            return []
        if subject_ids is not None and not subject_ids:
            return []
        if operation_names is not None and not operation_names:
            return []

        session = cls.getSession(ctx)
        statement = (
            cls._RoleOperationStatement(now)
            .where(RoleModel.item_id.in_(list(item_ids)))
        )
        if subject_ids is not None:
            statement = statement.where(RoleModel.subject_id.in_(list(subject_ids)))
        if operation_names is not None:
            statement = statement.where(OperationModel.name.in_(list(operation_names)))

        return list((await session.execute(statement)).all())

    @classmethod
    async def _AuthorizationItemIds(
        cls,
        ctx: ServiceContext,
        item_id,
        scope: PermissionScope,
        now,
    ) -> list:
        """Items whose roles count for ``item_id`` at ``scope``."""
        from src.ServiceDefinitions.Domain_Core.ItemService import ItemService

        if scope is PermissionScope.DIRECT:
            return [item_id]
        if scope is PermissionScope.ANCESTORS:
            return await ItemService.AncestorIds(ctx, item_id)
        if scope is PermissionScope.CONTAINERS:
            return await ItemService.AncestorIdsOfContainers(ctx, item_id, now=now)
        raise ServiceExceptionWithCode(
            f"unknown permission scope '{scope}'",
            code="permission_scope_unknown",
            location="RBACService._AuthorizationItemIds",
        )

    @classmethod
    async def _AuthorizationItemIdsMany(
        cls,
        ctx: ServiceContext,
        item_ids,
        scope: PermissionScope,
        now,
    ) -> dict:
        """Map each requested item to the identifiers its lookup covers.

        Set based: the paths of all requested items are read in one query, the
        valid links of all of them in another, and the container paths in a
        third. The number of statements does not grow with the number of items.
        """
        requested = list(item_ids)
        if not requested:
            return {}

        if scope is PermissionScope.DIRECT:
            return {item_id: [item_id] for item_id in requested}

        session = cls.getSession(ctx)

        # 1) paths of the requested items, one query. A path is trusted only
        #    when it parses and ends with the item itself; otherwise the tree is
        #    walked through parent_id, exactly like ItemService.AncestorIds.
        from src.ServiceDefinitions.Domain_Core.ItemService import ItemService

        path_statement = select(ItemModel.id, ItemModel.path).where(
            ItemModel.id.in_(requested)
        )
        paths = {
            row_id: path for row_id, path in (await session.execute(path_statement)).all()
        }

        result: dict = {}
        for item_id in requested:
            parsed = ItemService._ParsePath(paths.get(item_id), item_id)
            if parsed is not None:
                result[item_id] = parsed
            else:
                result[item_id] = await ItemService.AncestorIds(ctx, item_id)

        if scope is PermissionScope.ANCESTORS:
            return result

        # 2) valid links whose content is one of the requested items, one query
        link_statement = (
            select(LinkModel.item_id, LinkModel.container_id)
            .where(LinkModel.item_id.in_(requested))
            .where(LinkModel.valid_at_expression(now))
        )
        containers_by_item: dict = {}
        all_containers: list = []
        for item_id, container_id in (await session.execute(link_statement)).all():
            if container_id is None:
                continue
            containers_by_item.setdefault(item_id, []).append(container_id)
            if container_id not in all_containers:
                all_containers.append(container_id)

        if not all_containers:
            return result

        # 3) paths of the containers, one query
        container_path_statement = select(ItemModel.id, ItemModel.path).where(
            ItemModel.id.in_(all_containers)
        )
        container_paths = {
            row_id: path
            for row_id, path in (await session.execute(container_path_statement)).all()
        }

        for item_id, container_ids in containers_by_item.items():
            covered = result[item_id]
            for container_id in container_ids:
                path = container_paths.get(container_id)
                if path:
                    for part in path.split("/"):
                        ancestor_id = uuid.UUID(part)
                        if ancestor_id not in covered:
                            covered.append(ancestor_id)
                elif container_id not in covered:
                    covered.append(container_id)

        return result


    # ----------------------------------------------------------- permissions


    @classmethod
    async def OperationsForItem(cls, ctx: ServiceContext, item_id) -> list[OperationGrant]:
        """Every operation granted on ``item_id``, with the roles behind it.

        This is the descriptive answer: not only *what* may be done, but *who*
        grants it. Only valid roles count, so an expired role grants nothing.
        """
        if item_id is None:
            return []

        now = _now()
        rows = await cls._EffectiveRows(ctx, [item_id], now)

        grouped: dict = {}
        for role, operation_name in rows:
            grouped.setdefault(operation_name, []).append(role)

        return [
            OperationGrant(
                operation=operation_name,
                role_ids=tuple(role.id for role in roles),
                roletype_ids=tuple({role.roletype_id for role in roles}),
                subject_ids=tuple({role.subject_id for role in roles if role.subject_id}),
                item_ids=tuple({role.item_id for role in roles if role.item_id}),
            )
            for operation_name, roles in sorted(grouped.items())
        ]

    @classmethod
    async def IsGranted(
        cls,
        ctx: ServiceContext,
        item_id,
        operation_name: str,
        scope: PermissionScope = PermissionScope.DIRECT,
        subject_id=None,
    ) -> bool:
        """Whether ``operation_name`` is granted on ``item_id`` at ``scope``.

        This is a **search** over the permission set, not an authorization
        decision: ``subject_id`` is optional and, when omitted, the answer is
        "granted to anyone". Use :meth:`Authorize` when the question is about
        one concrete subject, because that method requires the subject and
        cannot be mistaken for a search.

        The operation name is part of the query, so the database can stop at the
        first matching row.
        """
        if item_id is None or operation_name is None:
            return False

        now = _now()
        item_ids = await cls._AuthorizationItemIds(ctx, item_id, scope, now)
        rows = await cls._EffectiveRows(
            ctx,
            item_ids,
            now,
            subject_ids=[subject_id] if subject_id is not None else None,
            operation_names=[operation_name],
        )
        return len(rows) > 0


    @classmethod
    async def OperationsForSubjectOnItem(
        cls,
        ctx: ServiceContext,
        item_id,
        subject_id,
        scope: PermissionScope = PermissionScope.DIRECT,
    ) -> set[str]:
        """Operations granted on ``item_id`` to the roles held by ``subject_id``.

        Orientation is always ``subject -> operation -> item``: ``subject_id``
        is the actor, ``item_id`` is the object acted upon.
        """
        if item_id is None or subject_id is None:
            return set()

        now = _now()
        item_ids = await cls._AuthorizationItemIds(ctx, item_id, scope, now)
        rows = await cls._EffectiveRows(ctx, item_ids, now, subject_ids=[subject_id])
        return {operation_name for _, operation_name in rows}


    # ------------------------------------------------------ search directions

    @classmethod
    async def SubjectsOnItem(
        cls,
        ctx: ServiceContext,
        item_id,
        subject_type_id=None,
        scope: PermissionScope = PermissionScope.DIRECT,
        operation_names=None,
    ) -> list[SubjectGrant]:
        """Subjects that hold a role on ``item_id``, with their operations.

        Answers "who may do something with this item?". ``subject_type_id``
        narrows the result to subjects of one item type. ``operation_names``
        narrows it to subjects that hold at least one of the given operations;
        the returned operations are then limited to that set.

        ``RoleModel.subject_id`` carries no foreign key on purpose (a second FK
        to ``items`` would make every ``prepareSelect`` join ambiguous), so the
        type filter joins ``items`` on the raw identifier. A subject that does
        not exist as an item is therefore silently skipped when a type filter is
        used.
        """
        if item_id is None:
            return []

        now = _now()
        item_ids = await cls._AuthorizationItemIds(ctx, item_id, scope, now)
        rows = await cls._EffectiveRows(
            ctx,
            item_ids,
            now,
            operation_names=list(operation_names) if operation_names is not None else None,
        )

        grouped: dict = {}
        for role, operation_name in rows:
            if role.subject_id is None:
                continue
            grouped.setdefault(role.subject_id, set()).add(operation_name)

        if subject_type_id is not None:
            grouped = await cls._FilterSubjectsByType(ctx, grouped, subject_type_id)

        return [
            SubjectGrant(subject_id=subject_id, operations=tuple(sorted(operations)))
            for subject_id, operations in sorted(grouped.items(), key=lambda pair: str(pair[0]))
        ]

    @classmethod
    async def _FilterSubjectsByType(cls, ctx: ServiceContext, grouped: dict, subject_type_id) -> dict:
        """Keep only subjects whose item type is ``subject_type_id``."""
        if not grouped:
            return {}
        session = cls.getSession(ctx)
        statement = (
            select(ItemModel.id)
            .where(ItemModel.id.in_(list(grouped)))
            .where(ItemModel.type_id == subject_type_id)
        )
        allowed = set((await session.execute(statement)).scalars())
        return {
            subject_id: operations
            for subject_id, operations in grouped.items()
            if subject_id in allowed
        }

    @classmethod
    async def ItemsOfSubject(
        cls,
        ctx: ServiceContext,
        subject_id,
        item_type_id=None,
        scope: PermissionScope = PermissionScope.DIRECT,
        operation_names=None,
    ) -> list[ItemGrant]:
        """Items ``subject_id`` holds a role on, with the operations granted.

        Answers "what may this subject do, and where?".

        The order of operations matters and is fixed:

        1. find the valid roles of the subject,
        2. find the operations those roles provide,
        3. derive the set of items according to ``scope``,
        4. apply ``item_type_id`` to the resulting items,
        5. drop duplicates.

        Filtering by type before step 3 would lose permissions granted on an
        item of a different type than the requested result type.
        """
        if subject_id is None:
            return []

        now = _now()
        session = cls.getSession(ctx)

        statement = (
            cls._RoleOperationStatement(now)
            .where(RoleModel.subject_id == subject_id)
            .where(RoleModel.item_id.is_not(None))
        )
        if operation_names is not None:
            names = list(operation_names)
            if not names:
                return []
            statement = statement.where(OperationModel.name.in_(names))

        rows = list((await session.execute(statement)).all())

        # role_item -> operations granted there
        direct: dict = {}
        for role, operation_name in rows:
            direct.setdefault(role.item_id, set()).add(operation_name)

        if scope is PermissionScope.DIRECT:
            derived = direct
        else:
            derived = await cls._DeriveItems(ctx, direct, scope, now)

        if item_type_id is not None:
            derived = await cls._FilterItemsByType(ctx, derived, item_type_id)

        return [
            ItemGrant(item_id=item_id, operations=tuple(sorted(operations)))
            for item_id, operations in sorted(derived.items(), key=lambda pair: str(pair[0]))
        ]

    @classmethod
    async def _DeriveItems(cls, ctx: ServiceContext, direct: dict, scope: PermissionScope, now) -> dict:
        """Expand ``role_item -> operations`` to the items the scope covers.

        ``ANCESTORS``: a role on an item also grants on its descendants.

        ``CONTAINERS``: additionally, a role on a container grants on the items
        linked into it. The reverse direction is not the same as the forward
        one: forward we walk ``item -> container -> container ancestors``, here
        we walk ``role_item -> descendants -> linked members``. After crossing a
        link we do not continue into the members' descendants.

        Both steps are set based: one query for the paths, one for the
        descendants, one for the links. The number of statements does not grow
        with the number of items the subject has a role on.
        """
        if not direct:
            return {}

        session = cls.getSession(ctx)
        result: dict = {item_id: set(operations) for item_id, operations in direct.items()}

        # 1) descendants of every item the subject has a role on, in one query.
        #    A descendant inherits the operations of the nearest role item on
        #    its path, so the path prefix decides which operations apply.
        statement = (
            select(ItemModel.id, ItemModel.path)
            .where(ItemModel.id.in_(list(direct)))
        )
        role_items = {
            row_id: path for row_id, path in (await session.execute(statement)).all()
        }

        if role_items:
            from src.ServiceDefinitions.Domain_Core.ItemService import ItemService

            # A prefix is used only when the stored path is trustworthy. A
            # broken path would otherwise match unrelated rows and grant access.
            prefixes = []
            for item_id, operations in direct.items():
                stored = role_items.get(item_id)
                parsed = ItemService._ParsePath(stored, item_id)
                if parsed is None:
                    continue
                prefixes.append((f"{stored}/", operations))
            if prefixes:
                # One query with an OR over the prefixes, not one query per item.
                descendant_statement = select(ItemModel.id, ItemModel.path).where(
                    sqlalchemy.or_(
                        *[
                            ItemModel.path.like(prefix + "%")
                            for prefix, _ in prefixes
                        ]
                    )
                )
                for descendant_id, descendant_path in (
                    await session.execute(descendant_statement)
                ).all():
                    for prefix, operations in prefixes:
                        if descendant_path and descendant_path.startswith(prefix):
                            result.setdefault(descendant_id, set()).update(operations)

        if scope is PermissionScope.ANCESTORS:
            return result

        # 2) members of every container in the derived set, through valid links.
        #
        # The operations of the containers are frozen into a snapshot before the
        # walk. Reading them from ``result`` while writing into it would let a
        # permission obtained through one link travel through the next link, and
        # the outcome would depend on the order of the rows. With a snapshot the
        # walk crosses at most one link per path, whatever the order.
        snapshot = {item_id: frozenset(operations) for item_id, operations in result.items()}

        # Validity is filtered in SQL, so an expired link never reaches Python.
        link_statement = (
            select(LinkModel)
            .where(LinkModel.container_id.in_(list(snapshot)))
            .where(LinkModel.valid_at_expression(now))
        )
        for link in (await session.execute(link_statement)).scalars():
            if link.item_id is None:
                continue
            operations = snapshot.get(link.container_id, frozenset())
            result.setdefault(link.item_id, set()).update(operations)

        return result

    @classmethod
    async def _FilterItemsByType(cls, ctx: ServiceContext, grouped: dict, item_type_id) -> dict:
        """Keep only items whose type is ``item_type_id``."""
        if not grouped:
            return {}
        session = cls.getSession(ctx)
        statement = (
            select(ItemModel.id)
            .where(ItemModel.id.in_(list(grouped)))
            .where(ItemModel.type_id == item_type_id)
        )
        allowed = set((await session.execute(statement)).scalars())
        return {
            item_id: operations
            for item_id, operations in grouped.items()
            if item_id in allowed
        }

    # ------------------------------------------------------------- lookups

    @classmethod
    async def LookupItems(
        cls,
        ctx: ServiceContext,
        subject_id,
        operation_name: str,
        item_type_id=None,
        scope: PermissionScope = PermissionScope.DIRECT,
    ) -> set:
        """Identifiers of items on which ``subject_id`` may do ``operation_name``.

        Meant for building authorization filters in external systems: it returns
        identifiers only, never the other operations.
        """
        if subject_id is None or operation_name is None:
            return set()

        grants = await cls.ItemsOfSubject(
            ctx,
            subject_id,
            item_type_id=item_type_id,
            scope=scope,
            operation_names=[operation_name],
        )
        return {grant.item_id for grant in grants}

    @classmethod
    async def LookupSubjects(
        cls,
        ctx: ServiceContext,
        item_id,
        operation_name: str,
        subject_type_id=None,
        scope: PermissionScope = PermissionScope.DIRECT,
    ) -> set:
        """Identifiers of subjects that may do ``operation_name`` on ``item_id``.

        Meant for finding approvers, delegates or authorized agents.
        """
        if item_id is None or operation_name is None:
            return set()

        grants = await cls.SubjectsOnItem(
            ctx,
            item_id,
            subject_type_id=subject_type_id,
            scope=scope,
            operation_names=[operation_name],
        )
        return {grant.subject_id for grant in grants}

    # ---------------------------------------------------------- pagination

    @classmethod
    def _Page(cls, values: list, limit: int, offset: int) -> Page:
        """Slice an already ordered and de-duplicated list."""
        total = len(values)
        return Page(
            items=values[offset:offset + limit],
            total=total,
            limit=limit,
            offset=offset,
        )

    @classmethod
    async def ItemsOfSubjectPage(
        cls,
        ctx: ServiceContext,
        subject_id,
        item_type_id=None,
        scope: PermissionScope = PermissionScope.DIRECT,
        operation_names=None,
        limit: int = 100,
        offset: int = 0,
    ) -> Page:
        """Paged :meth:`ItemsOfSubject`, ordered by item identifier."""
        grants = await cls.ItemsOfSubject(
            ctx,
            subject_id,
            item_type_id=item_type_id,
            scope=scope,
            operation_names=operation_names,
        )
        return cls._Page(grants, limit, offset)

    @classmethod
    async def SubjectsOnItemPage(
        cls,
        ctx: ServiceContext,
        item_id,
        subject_type_id=None,
        scope: PermissionScope = PermissionScope.DIRECT,
        operation_names=None,
        limit: int = 100,
        offset: int = 0,
    ) -> Page:
        """Paged :meth:`SubjectsOnItem`, ordered by subject identifier."""
        grants = await cls.SubjectsOnItem(
            ctx,
            item_id,
            subject_type_id=subject_type_id,
            scope=scope,
            operation_names=operation_names,
        )
        return cls._Page(grants, limit, offset)

    # ------------------------------------------------- external authorization

    @classmethod
    async def AuthorizeMany(
        cls,
        ctx: ServiceContext,
        item_ids,
        operation_name: str,
        scope: PermissionScope = PermissionScope.DIRECT,
        subject_id=None,
        explain: bool = False,
    ) -> "AuthorizationResult":
        """Decide ``operation_name`` for many items in one round trip.

        ``subject_id`` is **required**: an authorization decision is always about
        one subject. Without it the query would silently match roles of other
        subjects and grant access, so a missing subject is a validation error,
        not "no filter". Use :meth:`LookupSubjects` to search over subjects.
        """
        if subject_id is None:
            raise ServiceExceptionWithCode(
                "subject_id is required for an authorization decision",
                code="subject_required",
                location="RBACService.AuthorizeMany",
            )

        requested = [item_id for item_id in item_ids if item_id is not None]
        if not requested or operation_name is None:
            return AuthorizationResult(
                operation=operation_name,
                scope=scope,
                allowed=[],
                denied=list(requested),
                grants=[],
            )

        now = _now()
        covered = await cls._AuthorizationItemIdsMany(ctx, requested, scope, now)

        all_ids: list = []
        for ids in covered.values():
            for item_id in ids:
                if item_id not in all_ids:
                    all_ids.append(item_id)

        rows = await cls._EffectiveRows(
            ctx,
            all_ids,
            now,
            subject_ids=[subject_id],
            operation_names=[operation_name],
        )

        granting_ids = {role.item_id for role, _ in rows}
        allowed = [item_id for item_id in requested if granting_ids & set(covered[item_id])]
        denied = [item_id for item_id in requested if item_id not in allowed]

        grants: list[OperationGrant] = []
        if explain and allowed:
            grouped: dict = {}
            for role, name in rows:
                grouped.setdefault(name, []).append(role)
            grants = [
                OperationGrant(
                    operation=name,
                    role_ids=tuple(role.id for role in roles),
                    roletype_ids=tuple({role.roletype_id for role in roles}),
                    subject_ids=tuple({role.subject_id for role in roles if role.subject_id}),
                    item_ids=tuple({role.item_id for role in roles if role.item_id}),
                )
                for name, roles in sorted(grouped.items())
            ]

        return AuthorizationResult(
            operation=operation_name,
            scope=scope,
            allowed=allowed,
            denied=denied,
            grants=grants,
        )

    @classmethod
    async def Authorize(
        cls,
        ctx: ServiceContext,
        item_id,
        operation_name: str,
        scope: PermissionScope = PermissionScope.DIRECT,
        subject_id=None,
        explain: bool = False,
    ) -> "AuthorizationResult":
        """Decide ``operation_name`` for a single item and one subject."""
        return await cls.AuthorizeMany(
            ctx,
            [item_id],
            operation_name,
            scope=scope,
            subject_id=subject_id,
            explain=explain,
        )

    @classmethod
    async def AuthorizePairs(
        cls,
        ctx: ServiceContext,
        item_id,
        queries,
        scope: PermissionScope = PermissionScope.DIRECT,
        explain: bool = False,
    ) -> "PairsAuthorizationResult":
        """Decide many ``(subject, operation)`` pairs on one item.

        This is the shape an application needs when it renders one record and
        asks several questions about it: "may A read it, may B approve it?".
        All pairs are answered with a single query, so the cost does not grow
        with the number of pairs.
        """
        pairs = [
            PermissionQuery(subject_id=query.subject_id, operation=query.operation)
            for query in queries
            if query.subject_id is not None and query.operation is not None
        ]
        if item_id is None or not pairs:
            return PairsAuthorizationResult(item_id=item_id, scope=scope, decisions=[])

        now = _now()
        item_ids = await cls._AuthorizationItemIds(ctx, item_id, scope, now)

        subjects = list({pair.subject_id for pair in pairs})
        operations = list({pair.operation for pair in pairs})

        rows = await cls._EffectiveRows(
            ctx,
            item_ids,
            now,
            subject_ids=subjects,
            operation_names=operations,
        )

        granted: dict = {}
        for role, operation_name in rows:
            granted.setdefault((role.subject_id, operation_name), []).append(role)

        decisions: list[PermissionDecision] = []
        for pair in pairs:
            roles = granted.get((pair.subject_id, pair.operation), [])
            grants: tuple = ()
            if explain and roles:
                grants = (
                    OperationGrant(
                        operation=pair.operation,
                        role_ids=tuple(role.id for role in roles),
                        roletype_ids=tuple({role.roletype_id for role in roles}),
                        subject_ids=tuple({role.subject_id for role in roles if role.subject_id}),
                        item_ids=tuple({role.item_id for role in roles if role.item_id}),
                    ),
                )
            decisions.append(
                PermissionDecision(
                    subject_id=pair.subject_id,
                    operation=pair.operation,
                    allowed=len(roles) > 0,
                    grants=grants,
                )
            )

        return PairsAuthorizationResult(item_id=item_id, scope=scope, decisions=decisions)

    # ------------------------------------------------------------- explain

    @classmethod
    async def Explain(
        cls,
        ctx: ServiceContext,
        subject_id,
        item_id,
        operation_name: str,
        scope: PermissionScope = PermissionScope.DIRECT,
    ) -> list[EffectivePermission]:
        """Every path that grants ``operation_name`` to ``subject_id`` on ``item_id``.

        The candidate set is exactly the set :meth:`Authorize` uses, so the
        result is non-empty if and only if the decision is positive. ``Explain``
        never applies different rules than ``Authorize``.

        One role can grant the same permission through several independent
        paths, and every path is reported:

        ``DIRECT``
            the role is on the item itself.
        ``ANCESTOR``
            the role is on an ancestor of the item.
        ``CONTAINER``
            the role is on a container the item is directly linked into.
        ``CONTAINER_ANCESTOR``
            the role is on an ancestor of such a container.

        For the two container paths the concrete ``link_id`` and ``container_id``
        are reported. When several valid links connect the same pair of items,
        each link produces its own record. Identical paths are not duplicated.
        """
        if subject_id is None or item_id is None or operation_name is None:
            return []

        now = _now()
        session = cls.getSession(ctx)

        item = await session.get(ItemModel, item_id)
        if item is None:
            return []

        # The candidate set is derived by the same helper Authorize uses, so the
        # two methods cannot disagree about which items count.
        candidate_ids = await cls._AuthorizationItemIds(ctx, item_id, scope, now)
        if not candidate_ids:
            return []

        # Ancestors of the item, used only to classify a path. For DIRECT the
        # item is the only candidate, so the set is just the item itself.
        if scope is PermissionScope.DIRECT:
            ancestor_set = {item_id}
        else:
            ancestor_set = set(await cls._AncestorIds(ctx, item_id))

        # Valid links whose content is the item itself. Link is crossed only for
        # the original item, never for its ancestors.
        links_by_container: dict = {}
        if scope is PermissionScope.CONTAINERS:
            link_statement = (
                select(LinkModel)
                .where(LinkModel.item_id == item_id)
                .where(LinkModel.valid_at_expression(now))
            )
            for link in (await session.execute(link_statement)).scalars():
                if link.container_id is None:
                    continue
                links_by_container.setdefault(link.container_id, []).append(link)

        # container ancestor -> list of containers through which it is reached.
        # A container is not its own ancestor here: the CONTAINER path already
        # covers it, and listing it again would duplicate the record.
        container_ancestors: dict = {}
        for container_id in links_by_container:
            for ancestor_id in await cls._AncestorIds(ctx, container_id):
                if ancestor_id == container_id:
                    continue
                container_ancestors.setdefault(ancestor_id, []).append(container_id)

        rows = await cls._EffectiveRows(
            ctx,
            candidate_ids,
            now,
            subject_ids=[subject_id],
            operation_names=[operation_name],
        )

        paths: list[EffectivePermission] = []
        seen: set = set()

        def add(role, name, path, link_id=None, container_id=None):
            key = (role.id, name, path, link_id, container_id)
            if key in seen:
                return
            seen.add(key)
            paths.append(
                EffectivePermission(
                    subject_id=role.subject_id,
                    item_id=item_id,
                    operation_name=name,
                    role_id=role.id,
                    roletype_id=role.roletype_id,
                    granted_on_item_id=role.item_id,
                    path=path,
                    link_id=link_id,
                    container_id=container_id,
                )
            )

        for role, name in rows:
            granted_on = role.item_id

            if granted_on == item_id:
                add(role, name, PermissionPath.DIRECT)

            if granted_on in ancestor_set and granted_on != item_id:
                add(role, name, PermissionPath.ANCESTOR)

            if granted_on in links_by_container:
                for link in links_by_container[granted_on]:
                    add(role, name, PermissionPath.CONTAINER, link.id, granted_on)

            if granted_on in container_ancestors:
                for container_id in container_ancestors[granted_on]:
                    for link in links_by_container[container_id]:
                        add(
                            role,
                            name,
                            PermissionPath.CONTAINER_ANCESTOR,
                            link.id,
                            container_id,
                        )

        return paths

    @classmethod
    async def _AncestorIds(cls, ctx: ServiceContext, item_id) -> list:
        """Ancestors of ``item_id`` including itself, nearest first."""
        from src.ServiceDefinitions.Domain_Core.ItemService import ItemService

        return await ItemService.AncestorIds(ctx, item_id)