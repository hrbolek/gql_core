"""The production implementation must agree with the reference algorithm.

The reference implementation in ``tests/reference`` is a naive, readable
transcription of the specification. These tests build the same state in the
database and in memory, then compare every public method against it.

If a test here fails, either the SQL implementation or the reference is wrong.
The reference is the specification, so the SQL implementation is what must
change.
"""

import datetime
import uuid

import pytest

from src.DBDefinitions import ItemModel, ItemTypeModel, LinkModel, RoleModel, RoleTypeModel
from src.Dataloaders import LoaderMap
from src.ServiceDefinitions import ServiceContext
from src.ServiceDefinitions.Domain_Core.RBACService import PermissionScope
from tests.reference import (
    RefItem,
    RefLink,
    RefRole,
    RefRoleTypeOperation,
    RefState,
    authorize as ref_authorize,
    items_of_subject as ref_items_of_subject,
    lookup_items as ref_lookup_items,
    lookup_subjects as ref_lookup_subjects,
    subjects_on_item as ref_subjects_on_item,
)

SCOPES = [PermissionScope.DIRECT, PermissionScope.ANCESTORS, PermissionScope.CONTAINERS]


class World:
    """One database state plus its in-memory mirror."""

    def __init__(self, ctx):
        self.ctx = ctx
        self.items = {}
        self.links = []
        self.roles = []
        self.roletype_operations = []
        self.types = {}

    async def make_type(self, name):
        entity = await self.ctx.Services.ItemService.Create(
            self.ctx, ItemTypeModel(name=name)
        )
        self.types[name] = entity.id
        return entity

    async def make_item(self, type_name, parent=None):
        entity = await self.ctx.Services.ItemService.Create(
            self.ctx,
            ItemModel(
                type_id=self.types[type_name],
                parent_id=parent.id if parent is not None else None,
            ),
        )
        self.items[entity.id] = RefItem(
            id=entity.id,
            parent_id=entity.parent_id,
            type_id=entity.type_id,
        )
        return entity

    async def make_link(self, item, container, startdate=None, enddate=None):
        await self.ctx.Services.ItemService.Create(
            self.ctx,
            LinkModel(
                item_id=item.id,
                container_id=container.id,
                startdate=startdate,
                enddate=enddate,
            ),
        )
        self.links.append(
            RefLink(
                item_id=item.id,
                container_id=container.id,
                startdate=startdate,
                enddate=enddate,
            )
        )

    async def grant(self, item, operation_name, subject, startdate=None, enddate=None):
        role_type = await self.ctx.Services.RBACService.CreateRoleType(
            self.ctx, RoleTypeModel(name=f"rt-{operation_name}-{uuid.uuid4().hex[:6]}")
        )
        await self.ctx.Services.RBACService.EnsureOperation(self.ctx, operation_name)
        await self.ctx.Services.RBACService.AssignOperation(
            self.ctx, role_type.id, operation_name
        )
        role = await self.ctx.Services.RBACService.CreateRole(
            self.ctx,
            RoleModel(
                item_id=item.id,
                roletype_id=role_type.id,
                subject_id=subject.id,
                startdate=startdate,
                enddate=enddate,
            ),
        )
        self.roles.append(
            RefRole(
                item_id=item.id,
                subject_id=subject.id,
                roletype_id=role_type.id,
                startdate=startdate,
                enddate=enddate,
            )
        )
        self.roletype_operations.append(
            RefRoleTypeOperation(
                roletype_id=role_type.id, operation_name=operation_name
            )
        )
        return role

    def state(self) -> RefState:
        return RefState(
            items=dict(self.items),
            links=tuple(self.links),
            roles=tuple(self.roles),
            roletype_operations=tuple(self.roletype_operations),
        )


@pytest.fixture
def ctx(session):
    return ServiceContext(loaders=LoaderMap(session), user={"id": str(uuid.uuid4())})


async def build_world(ctx):
    """A tree, a container chain and roles at several levels.

    root -> a -> b
    container -> child_container, b is linked into child_container
    """
    world = World(ctx)
    await world.make_type("doc")
    await world.make_type("folder")

    root = await world.make_item("folder")
    a = await world.make_item("folder", parent=root)
    b = await world.make_item("doc", parent=a)
    container = await world.make_item("folder")
    child_container = await world.make_item("folder", parent=container)

    await world.make_link(b, child_container)

    subject = await world.make_item("doc")
    other = await world.make_item("doc")

    await world.grant(root, "Doc.Read", subject)
    await world.grant(a, "Doc.Update", subject)
    await world.grant(b, "Doc.Delete", subject)
    await world.grant(container, "Doc.Approve", subject)
    await world.grant(child_container, "Doc.Share", other)

    return world, {
        "root": root,
        "a": a,
        "b": b,
        "container": container,
        "child_container": child_container,
        "subject": subject,
        "other": other,
    }


# --------------------------------------------------------------- TEST-01


@pytest.mark.asyncio
@pytest.mark.parametrize("scope", SCOPES)
async def test_authorize_matches_reference(ctx, scope):
    world, nodes = await build_world(ctx)
    state = world.state()
    now = datetime.datetime.now()

    for item in nodes.values():
        for subject in (nodes["subject"], nodes["other"]):
            for operation in ("Doc.Read", "Doc.Update", "Doc.Delete", "Doc.Approve", "Doc.Share"):
                expected = ref_authorize(
                    state, subject.id, item.id, operation, scope.value, now
                )
                result = await ctx.Services.RBACService.Authorize(
                    ctx, item.id, operation, scope=scope, subject_id=subject.id
                )
                assert result.is_allowed is expected, (
                    f"{scope.value} {operation} on {item.id} for {subject.id}"
                )


@pytest.mark.asyncio
@pytest.mark.parametrize("scope", SCOPES)
async def test_items_of_subject_matches_reference(ctx, scope):
    world, nodes = await build_world(ctx)
    state = world.state()
    now = datetime.datetime.now()

    for subject in (nodes["subject"], nodes["other"]):
        expected = ref_items_of_subject(state, subject.id, scope.value, now)
        grants = await ctx.Services.RBACService.ItemsOfSubject(
            ctx, subject.id, scope=scope
        )
        actual = {grant.item_id: set(grant.operations) for grant in grants}
        assert actual == expected, f"{scope.value} for {subject.id}"


@pytest.mark.asyncio
@pytest.mark.parametrize("scope", SCOPES)
async def test_subjects_on_item_matches_reference(ctx, scope):
    world, nodes = await build_world(ctx)
    state = world.state()
    now = datetime.datetime.now()

    for item in nodes.values():
        expected = ref_subjects_on_item(state, item.id, scope.value, now)
        grants = await ctx.Services.RBACService.SubjectsOnItem(ctx, item.id, scope=scope)
        actual = {grant.subject_id: set(grant.operations) for grant in grants}
        assert actual == expected, f"{scope.value} on {item.id}"


@pytest.mark.asyncio
@pytest.mark.parametrize("scope", SCOPES)
async def test_lookup_items_matches_reference(ctx, scope):
    world, nodes = await build_world(ctx)
    state = world.state()
    now = datetime.datetime.now()

    for subject in (nodes["subject"], nodes["other"]):
        for operation in ("Doc.Read", "Doc.Approve", "Doc.Share"):
            expected = ref_lookup_items(state, subject.id, operation, scope.value, now)
            actual = await ctx.Services.RBACService.LookupItems(
                ctx, subject.id, operation, scope=scope
            )
            assert actual == expected, f"{scope.value} {operation} for {subject.id}"


@pytest.mark.asyncio
@pytest.mark.parametrize("scope", SCOPES)
async def test_lookup_subjects_matches_reference(ctx, scope):
    world, nodes = await build_world(ctx)
    state = world.state()
    now = datetime.datetime.now()

    for item in nodes.values():
        for operation in ("Doc.Read", "Doc.Approve", "Doc.Share"):
            expected = ref_lookup_subjects(state, item.id, operation, scope.value, now)
            actual = await ctx.Services.RBACService.LookupSubjects(
                ctx, item.id, operation, scope=scope
            )
            assert actual == expected, f"{scope.value} {operation} on {item.id}"


@pytest.mark.asyncio
async def test_authorize_many_matches_reference(ctx):
    world, nodes = await build_world(ctx)
    state = world.state()
    now = datetime.datetime.now()
    item_ids = [node.id for node in nodes.values()]

    for scope in SCOPES:
        for subject in (nodes["subject"], nodes["other"]):
            for operation in ("Doc.Read", "Doc.Approve"):
                expected = {
                    item_id
                    for item_id in item_ids
                    if ref_authorize(state, subject.id, item_id, operation, scope.value, now)
                }
                result = await ctx.Services.RBACService.AuthorizeMany(
                    ctx, item_ids, operation, scope=scope, subject_id=subject.id
                )
                assert set(result.allowed) == expected


@pytest.mark.asyncio
async def test_authorize_pairs_matches_reference(ctx):
    world, nodes = await build_world(ctx)
    state = world.state()
    now = datetime.datetime.now()
    item = nodes["b"]

    pairs = [
        (nodes["subject"].id, "Doc.Read"),
        (nodes["subject"].id, "Doc.Approve"),
        (nodes["other"].id, "Doc.Share"),
        (nodes["other"].id, "Doc.Read"),
    ]

    for scope in SCOPES:
        from src.ServiceDefinitions.Domain_Core.RBACService import PermissionQuery

        result = await ctx.Services.RBACService.AuthorizePairs(
            ctx,
            item.id,
            [PermissionQuery(subject_id=s, operation=o) for s, o in pairs],
            scope=scope,
        )
        for decision in result.decisions:
            expected = ref_authorize(
                state, decision.subject_id, item.id, decision.operation, scope.value, now
            )
            assert decision.allowed is expected


# --------------------------------------------------------------- TEST-02


@pytest.mark.asyncio
async def test_expired_role_is_ignored_everywhere(ctx):
    world = World(ctx)
    await world.make_type("doc")
    item = await world.make_item("doc")
    subject = await world.make_item("doc")

    past = datetime.datetime.now() - datetime.timedelta(days=10)
    await world.grant(
        item,
        "Doc.Read",
        subject,
        startdate=past - datetime.timedelta(days=1),
        enddate=past,
    )

    state = world.state()
    now = datetime.datetime.now()

    for scope in SCOPES:
        assert ref_authorize(state, subject.id, item.id, "Doc.Read", scope.value, now) is False
        result = await ctx.Services.RBACService.Authorize(
            ctx, item.id, "Doc.Read", scope=scope, subject_id=subject.id
        )
        assert result.is_allowed is False


@pytest.mark.asyncio
async def test_future_role_is_ignored_everywhere(ctx):
    world = World(ctx)
    await world.make_type("doc")
    item = await world.make_item("doc")
    subject = await world.make_item("doc")

    future = datetime.datetime.now() + datetime.timedelta(days=10)
    await world.grant(item, "Doc.Read", subject, startdate=future)

    state = world.state()
    now = datetime.datetime.now()

    for scope in SCOPES:
        assert ref_authorize(state, subject.id, item.id, "Doc.Read", scope.value, now) is False
        result = await ctx.Services.RBACService.Authorize(
            ctx, item.id, "Doc.Read", scope=scope, subject_id=subject.id
        )
        assert result.is_allowed is False


@pytest.mark.asyncio
async def test_two_links_are_not_chained_forward(ctx):
    """A permission must not travel through two links."""
    world = World(ctx)
    await world.make_type("doc")
    outer = await world.make_item("doc")
    inner = await world.make_item("doc")
    member = await world.make_item("doc")
    subject = await world.make_item("doc")

    await world.make_link(member, inner)
    await world.make_link(inner, outer)
    await world.grant(outer, "Doc.Read", subject)

    state = world.state()
    now = datetime.datetime.now()

    expected = ref_authorize(state, subject.id, member.id, "Doc.Read", "containers", now)
    result = await ctx.Services.RBACService.Authorize(
        ctx, member.id, "Doc.Read", scope=PermissionScope.CONTAINERS, subject_id=subject.id
    )

    assert result.is_allowed is expected
    assert expected is False


@pytest.mark.asyncio
async def test_ancestor_membership_is_not_used(ctx):
    """A link of an ancestor must not contribute to the item's permissions."""
    world = World(ctx)
    await world.make_type("doc")
    container = await world.make_item("doc")
    parent = await world.make_item("doc")
    child = await world.make_item("doc", parent=parent)
    subject = await world.make_item("doc")

    # the parent is linked into the container, the child is not
    await world.make_link(parent, container)
    await world.grant(container, "Doc.Read", subject)

    state = world.state()
    now = datetime.datetime.now()

    expected = ref_authorize(state, subject.id, child.id, "Doc.Read", "containers", now)
    result = await ctx.Services.RBACService.Authorize(
        ctx, child.id, "Doc.Read", scope=PermissionScope.CONTAINERS, subject_id=subject.id
    )

    assert result.is_allowed is expected
    assert expected is False


@pytest.mark.asyncio
async def test_type_permission_is_not_inherited_by_instances(ctx):
    """A role on a type must not grant on its instances."""
    world = World(ctx)
    await world.make_type("doc")
    item = await world.make_item("doc")
    subject = await world.make_item("doc")

    # the role is on the type, not on the item
    type_item = await ctx.Services.ItemService.Create(
        ctx, ItemTypeModel(name="special")
    )
    await world.grant(type_item, "Doc.Read", subject)

    state = world.state()
    now = datetime.datetime.now()

    for scope in SCOPES:
        expected = ref_authorize(state, subject.id, item.id, "Doc.Read", scope.value, now)
        result = await ctx.Services.RBACService.Authorize(
            ctx, item.id, "Doc.Read", scope=scope, subject_id=subject.id
        )
        assert result.is_allowed is expected
        assert expected is False


@pytest.mark.asyncio
async def test_group_role_is_not_inherited_by_members(ctx):
    """A role granted to a group must not reach the group's members."""
    world = World(ctx)
    await world.make_type("doc")
    item = await world.make_item("doc")
    group = await world.make_item("doc")
    member = await world.make_item("doc")

    await world.make_link(member, group)
    await world.grant(item, "Doc.Read", group)

    state = world.state()
    now = datetime.datetime.now()

    for scope in SCOPES:
        expected = ref_authorize(state, member.id, item.id, "Doc.Read", scope.value, now)
        result = await ctx.Services.RBACService.Authorize(
            ctx, item.id, "Doc.Read", scope=scope, subject_id=member.id
        )
        assert result.is_allowed is expected
        assert expected is False


@pytest.mark.asyncio
async def test_revoking_one_of_two_roles_keeps_the_permission(ctx):
    world = World(ctx)
    await world.make_type("doc")
    item = await world.make_item("doc")
    subject = await world.make_item("doc")

    first = await world.grant(item, "Doc.Read", subject)
    await world.grant(item, "Doc.Read", subject)

    await ctx.Services.RBACService.RevokeRole(ctx, first.id)

    result = await ctx.Services.RBACService.Authorize(
        ctx, item.id, "Doc.Read", subject_id=subject.id
    )
    assert result.is_allowed is True


@pytest.mark.asyncio
async def test_explain_does_not_change_the_decision(ctx):
    world, nodes = await build_world(ctx)
    item = nodes["b"]
    subject = nodes["subject"]

    for scope in SCOPES:
        plain = await ctx.Services.RBACService.Authorize(
            ctx, item.id, "Doc.Read", scope=scope, subject_id=subject.id
        )
        explained = await ctx.Services.RBACService.Authorize(
            ctx, item.id, "Doc.Read", scope=scope, subject_id=subject.id, explain=True
        )
        assert plain.allowed == explained.allowed
        assert plain.denied == explained.denied


@pytest.mark.asyncio
async def test_explain_reports_every_source_role(ctx):
    world = World(ctx)
    await world.make_type("doc")
    item = await world.make_item("doc")
    subject = await world.make_item("doc")

    first = await world.grant(item, "Doc.Read", subject)
    second = await world.grant(item, "Doc.Read", subject)

    paths = await ctx.Services.RBACService.Explain(
        ctx, subject.id, item.id, "Doc.Read"
    )

    assert len(paths) == 2
    assert {path.role_id for path in paths} == {first.id, second.id}


@pytest.mark.asyncio
async def test_pagination_is_consistent_with_the_full_result(ctx):
    world = World(ctx)
    await world.make_type("doc")
    subject = await world.make_item("doc")
    items = [await world.make_item("doc") for _ in range(10)]
    for item in items:
        await world.grant(item, "Doc.Read", subject)

    full = await ctx.Services.RBACService.ItemsOfSubject(ctx, subject.id)
    page = await ctx.Services.RBACService.ItemsOfSubjectPage(
        ctx, subject.id, limit=4, offset=2
    )

    assert page.total == len(full)
    assert page.items == full[2:6]


@pytest.mark.asyncio
@pytest.mark.parametrize("scope", SCOPES)
async def test_explain_matches_authorize(ctx, scope):
    """Explain is non-empty exactly when Authorize is positive."""
    world, nodes = await build_world(ctx)
    state = world.state()
    now = datetime.datetime.now()

    for item in nodes.values():
        for subject in (nodes["subject"], nodes["other"]):
            for operation in ("Doc.Read", "Doc.Update", "Doc.Approve", "Doc.Share"):
                expected = ref_authorize(
                    state, subject.id, item.id, operation, scope.value, now
                )
                paths = await ctx.Services.RBACService.Explain(
                    ctx, subject.id, item.id, operation, scope
                )
                assert (len(paths) > 0) is expected, (
                    f"{scope.value} {operation} on {item.id} for {subject.id}"
                )


@pytest.mark.asyncio
@pytest.mark.parametrize("scope", SCOPES)
async def test_operations_for_subject_on_item_matches_reference(ctx, scope):
    world, nodes = await build_world(ctx)
    state = world.state()
    now = datetime.datetime.now()

    all_operations = ("Doc.Read", "Doc.Update", "Doc.Delete", "Doc.Approve", "Doc.Share")

    for item in nodes.values():
        for subject in (nodes["subject"], nodes["other"]):
            expected = {
                operation
                for operation in all_operations
                if ref_authorize(state, subject.id, item.id, operation, scope.value, now)
            }
            actual = await ctx.Services.RBACService.OperationsForSubjectOnItem(
                ctx, item.id, subject.id, scope
            )
            assert actual == expected, f"{scope.value} on {item.id} for {subject.id}"


@pytest.mark.asyncio
@pytest.mark.parametrize("scope", SCOPES)
async def test_authorize_pairs_matches_reference_for_all_pairs(ctx, scope):
    world, nodes = await build_world(ctx)
    state = world.state()
    now = datetime.datetime.now()

    from src.ServiceDefinitions.Domain_Core.RBACService import PermissionQuery

    item = nodes["b"]
    pairs = [
        (subject.id, operation)
        for subject in (nodes["subject"], nodes["other"])
        for operation in ("Doc.Read", "Doc.Update", "Doc.Approve", "Doc.Share")
    ]

    result = await ctx.Services.RBACService.AuthorizePairs(
        ctx,
        item.id,
        [PermissionQuery(subject_id=s, operation=o) for s, o in pairs],
        scope=scope,
    )

    for decision in result.decisions:
        expected = ref_authorize(
            state, decision.subject_id, item.id, decision.operation, scope.value, now
        )
        assert decision.allowed is expected