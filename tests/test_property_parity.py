"""Property-based parity between the SQL implementation and the reference.

Hypothesis generates random worlds: a tree, links between items, roles with
random validity windows and a set of operations. For every generated world the
production implementation must agree with the reference algorithm on every
scope, every subject and every operation.

The reference is the specification, so a failure here means the SQL
implementation is wrong.
"""

import datetime
import uuid

import pytest
from hypothesis import HealthCheck, given, settings
from hypothesis import strategies as st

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
    subjects_on_item as ref_subjects_on_item,
)

SCOPES = [PermissionScope.DIRECT, PermissionScope.ANCESTORS, PermissionScope.CONTAINERS]
OPERATIONS = ["Op.A", "Op.B", "Op.C"]


@st.composite
def worlds(draw):
    """A random tree, random links and random roles."""
    item_count = draw(st.integers(min_value=2, max_value=6))
    # parent index for each item: -1 means root
    parents = [
        draw(st.integers(min_value=-1, max_value=index - 1)) if index > 0 else -1
        for index in range(item_count)
    ]

    link_count = draw(st.integers(min_value=0, max_value=4))
    links = [
        (
            draw(st.integers(min_value=0, max_value=item_count - 1)),
            draw(st.integers(min_value=0, max_value=item_count - 1)),
            draw(st.sampled_from(["none", "past", "future", "current"])),
        )
        for _ in range(link_count)
    ]

    role_count = draw(st.integers(min_value=0, max_value=6))
    roles = [
        (
            draw(st.integers(min_value=0, max_value=item_count - 1)),
            draw(st.integers(min_value=0, max_value=item_count - 1)),
            draw(st.sampled_from(OPERATIONS)),
            draw(st.sampled_from(["none", "past", "future", "current"])),
        )
        for _ in range(role_count)
    ]

    return parents, links, roles


def window(kind, now):
    """Translate a validity kind into a date window."""
    if kind == "none":
        return None, None
    if kind == "past":
        return (
            now - datetime.timedelta(days=10),
            now - datetime.timedelta(days=5),
        )
    if kind == "future":
        return (
            now + datetime.timedelta(days=5),
            now + datetime.timedelta(days=10),
        )
    return (
        now - datetime.timedelta(days=1),
        now + datetime.timedelta(days=1),
    )


async def build(ctx, parents, links, roles):
    """Create the generated world in the database and mirror it in memory."""
    now = datetime.datetime.now()
    item_type = await ctx.Services.ItemService.Create(ctx, ItemTypeModel(name="doc"))

    items = []
    ref_items = {}
    for index, parent_index in enumerate(parents):
        parent_id = items[parent_index].id if parent_index >= 0 else None
        item = await ctx.Services.ItemService.Create(
            ctx, ItemModel(type_id=item_type.id, parent_id=parent_id)
        )
        items.append(item)
        ref_items[item.id] = RefItem(
            id=item.id, parent_id=item.parent_id, type_id=item.type_id
        )

    ref_links = []
    for item_index, container_index, kind in links:
        startdate, enddate = window(kind, now)
        await ctx.Services.ItemService.Create(
            ctx,
            LinkModel(
                item_id=items[item_index].id,
                container_id=items[container_index].id,
                startdate=startdate,
                enddate=enddate,
            ),
        )
        ref_links.append(
            RefLink(
                item_id=items[item_index].id,
                container_id=items[container_index].id,
                startdate=startdate,
                enddate=enddate,
            )
        )

    ref_roles = []
    ref_assignments = []
    for item_index, subject_index, operation, kind in roles:
        startdate, enddate = window(kind, now)
        role_type = await ctx.Services.RBACService.CreateRoleType(
            ctx, RoleTypeModel(name=f"rt-{uuid.uuid4().hex[:8]}")
        )
        await ctx.Services.RBACService.EnsureOperation(ctx, operation)
        await ctx.Services.RBACService.AssignOperation(ctx, role_type.id, operation)
        await ctx.Services.RBACService.CreateRole(
            ctx,
            RoleModel(
                item_id=items[item_index].id,
                roletype_id=role_type.id,
                subject_id=items[subject_index].id,
                startdate=startdate,
                enddate=enddate,
            ),
        )
        ref_roles.append(
            RefRole(
                item_id=items[item_index].id,
                subject_id=items[subject_index].id,
                roletype_id=role_type.id,
                startdate=startdate,
                enddate=enddate,
            )
        )
        ref_assignments.append(
            RefRoleTypeOperation(roletype_id=role_type.id, operation_name=operation)
        )

    state = RefState(
        items=ref_items,
        links=tuple(ref_links),
        roles=tuple(ref_roles),
        roletype_operations=tuple(ref_assignments),
    )
    return items, state, now


@pytest.mark.asyncio
@given(world=worlds())
@settings(
    max_examples=25,
    deadline=None,
    suppress_health_check=[HealthCheck.function_scoped_fixture],
)
async def test_authorize_matches_reference(session, world):
    parents, links, roles = world
    ctx = ServiceContext(loaders=LoaderMap(session), user={"id": str(uuid.uuid4())})
    items, state, now = await build(ctx, parents, links, roles)

    for scope in SCOPES:
        for item in items:
            for subject in items:
                for operation in OPERATIONS:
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
@given(world=worlds())
@settings(
    max_examples=25,
    deadline=None,
    suppress_health_check=[HealthCheck.function_scoped_fixture],
)
async def test_items_of_subject_matches_reference(session, world):
    parents, links, roles = world
    ctx = ServiceContext(loaders=LoaderMap(session), user={"id": str(uuid.uuid4())})
    items, state, now = await build(ctx, parents, links, roles)

    for scope in SCOPES:
        for subject in items:
            expected = ref_items_of_subject(state, subject.id, scope.value, now)
            grants = await ctx.Services.RBACService.ItemsOfSubject(
                ctx, subject.id, scope=scope
            )
            actual = {grant.item_id: set(grant.operations) for grant in grants}
            assert actual == expected, f"{scope.value} for {subject.id}"


@pytest.mark.asyncio
@given(world=worlds())
@settings(
    max_examples=25,
    deadline=None,
    suppress_health_check=[HealthCheck.function_scoped_fixture],
)
async def test_subjects_on_item_matches_reference(session, world):
    parents, links, roles = world
    ctx = ServiceContext(loaders=LoaderMap(session), user={"id": str(uuid.uuid4())})
    items, state, now = await build(ctx, parents, links, roles)

    for scope in SCOPES:
        for item in items:
            expected = ref_subjects_on_item(state, item.id, scope.value, now)
            grants = await ctx.Services.RBACService.SubjectsOnItem(
                ctx, item.id, scope=scope
            )
            actual = {grant.subject_id: set(grant.operations) for grant in grants}
            assert actual == expected, f"{scope.value} on {item.id}"


@pytest.mark.asyncio
@given(world=worlds())
@settings(
    max_examples=25,
    deadline=None,
    suppress_health_check=[HealthCheck.function_scoped_fixture],
)
async def test_explain_matches_authorize(session, world):
    """Explain is non-empty exactly when Authorize is positive."""
    parents, links, roles = world
    ctx = ServiceContext(loaders=LoaderMap(session), user={"id": str(uuid.uuid4())})
    items, state, now = await build(ctx, parents, links, roles)

    for scope in SCOPES:
        for item in items:
            for subject in items:
                for operation in OPERATIONS:
                    expected = ref_authorize(
                        state, subject.id, item.id, operation, scope.value, now
                    )
                    paths = await ctx.Services.RBACService.Explain(
                        ctx, subject.id, item.id, operation, scope
                    )
                    assert (len(paths) > 0) is expected, (
                        f"{scope.value} {operation} on {item.id} for {subject.id}"
                    )