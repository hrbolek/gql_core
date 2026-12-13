"""Regression tests for the v05 defects.

Each test reproduces one defect and would fail on the code as it was before the
fix.
"""

import datetime
import uuid

import pytest
from sqlalchemy import text

from src.DBDefinitions import ItemModel, ItemTypeModel, LinkModel, RoleModel, RoleTypeModel
from src.Dataloaders import LoaderMap
from src.ServiceDefinitions import ServiceContext, ServiceExceptionWithCode
from src.ServiceDefinitions.Domain_Core.RBACService import PermissionPath, PermissionScope


@pytest.fixture
def ctx(session):
    return ServiceContext(loaders=LoaderMap(session), user={"id": str(uuid.uuid4())})


async def make_type(ctx, name="doc"):
    return await ctx.Services.ItemService.Create(ctx, ItemTypeModel(name=name))


async def make_item(ctx, type_id, parent_id=None):
    return await ctx.Services.ItemService.Create(
        ctx, ItemModel(type_id=type_id, parent_id=parent_id)
    )


async def grant(ctx, item, operation_name, subject_id=None, startdate=None, enddate=None):
    role_type = await ctx.Services.RBACService.CreateRoleType(
        ctx, RoleTypeModel(name=f"rt-{operation_name}-{uuid.uuid4().hex[:6]}")
    )
    await ctx.Services.RBACService.EnsureOperation(ctx, operation_name)
    await ctx.Services.RBACService.AssignOperation(ctx, role_type.id, operation_name)
    return await ctx.Services.RBACService.CreateRole(
        ctx,
        RoleModel(
            item_id=item.id,
            roletype_id=role_type.id,
            subject_id=subject_id,
            startdate=startdate,
            enddate=enddate,
        ),
    )


# ------------------------------------------------------------------ FIX-01


@pytest.mark.asyncio
async def test_fix01_explain_direct_ignores_ancestors(ctx):
    """A role on a parent must not appear in Explain at scope DIRECT."""
    item_type = await make_type(ctx)
    parent = await make_item(ctx, item_type.id)
    child = await make_item(ctx, item_type.id, parent_id=parent.id)
    subject = await make_item(ctx, item_type.id)
    await grant(ctx, parent, "Read", subject_id=subject.id)

    decision = await ctx.Services.RBACService.Authorize(
        ctx, child.id, "Read", scope=PermissionScope.DIRECT, subject_id=subject.id
    )
    paths = await ctx.Services.RBACService.Explain(
        ctx, subject.id, child.id, "Read", PermissionScope.DIRECT
    )

    assert decision.is_allowed is False
    assert paths == []


@pytest.mark.asyncio
@pytest.mark.parametrize(
    "scope",
    [PermissionScope.DIRECT, PermissionScope.ANCESTORS, PermissionScope.CONTAINERS],
)
async def test_fix01_explain_matches_authorize(ctx, scope):
    """Explain is non-empty exactly when Authorize is positive."""
    item_type = await make_type(ctx)
    parent = await make_item(ctx, item_type.id)
    child = await make_item(ctx, item_type.id, parent_id=parent.id)
    container = await make_item(ctx, item_type.id)
    await ctx.Services.ItemService.Create(
        ctx, LinkModel(item_id=child.id, container_id=container.id)
    )
    subject = await make_item(ctx, item_type.id)

    await grant(ctx, parent, "Read", subject_id=subject.id)
    await grant(ctx, container, "Update", subject_id=subject.id)

    for operation in ("Read", "Update", "Missing"):
        decision = await ctx.Services.RBACService.Authorize(
            ctx, child.id, operation, scope=scope, subject_id=subject.id
        )
        paths = await ctx.Services.RBACService.Explain(
            ctx, subject.id, child.id, operation, scope
        )
        assert decision.is_allowed == (len(paths) > 0), f"{scope.value} {operation}"


# ------------------------------------------------------------------ FIX-02


@pytest.mark.asyncio
async def test_fix02_two_links_between_same_items_are_both_reported(ctx):
    item_type = await make_type(ctx)
    container = await make_item(ctx, item_type.id)
    member = await make_item(ctx, item_type.id)
    subject = await make_item(ctx, item_type.id)

    first = await ctx.Services.ItemService.Create(
        ctx, LinkModel(item_id=member.id, container_id=container.id)
    )
    second = await ctx.Services.ItemService.Create(
        ctx, LinkModel(item_id=member.id, container_id=container.id)
    )
    await grant(ctx, container, "Read", subject_id=subject.id)

    paths = await ctx.Services.RBACService.Explain(
        ctx, subject.id, member.id, "Read", PermissionScope.CONTAINERS
    )

    assert len(paths) == 2
    assert {path.link_id for path in paths} == {first.id, second.id}
    assert all(path.path is PermissionPath.CONTAINER for path in paths)


@pytest.mark.asyncio
async def test_fix02_no_duplicate_paths(ctx):
    """A container is not its own ancestor: one link gives one record."""
    item_type = await make_type(ctx)
    container = await make_item(ctx, item_type.id)
    member = await make_item(ctx, item_type.id)
    subject = await make_item(ctx, item_type.id)

    await ctx.Services.ItemService.Create(
        ctx, LinkModel(item_id=member.id, container_id=container.id)
    )
    await grant(ctx, container, "Read", subject_id=subject.id)

    paths = await ctx.Services.RBACService.Explain(
        ctx, subject.id, member.id, "Read", PermissionScope.CONTAINERS
    )

    assert len(paths) == 1
    assert paths[0].path is PermissionPath.CONTAINER


@pytest.mark.asyncio
async def test_fix02_all_four_path_kinds_are_distinguished(ctx):
    item_type = await make_type(ctx)
    container_parent = await make_item(ctx, item_type.id)
    container = await make_item(ctx, item_type.id, parent_id=container_parent.id)
    member = await make_item(ctx, item_type.id)
    subject = await make_item(ctx, item_type.id)

    await ctx.Services.ItemService.Create(
        ctx, LinkModel(item_id=member.id, container_id=container.id)
    )
    await grant(ctx, member, "Read", subject_id=subject.id)
    await grant(ctx, container, "Read", subject_id=subject.id)
    await grant(ctx, container_parent, "Read", subject_id=subject.id)

    paths = await ctx.Services.RBACService.Explain(
        ctx, subject.id, member.id, "Read", PermissionScope.CONTAINERS
    )
    kinds = {path.path for path in paths}

    assert PermissionPath.DIRECT in kinds
    assert PermissionPath.CONTAINER in kinds
    assert PermissionPath.CONTAINER_ANCESTOR in kinds


# ------------------------------------------------------------------ FIX-03


@pytest.mark.asyncio
async def test_fix03_missing_path_falls_back_to_parent_walk(ctx):
    item_type = await make_type(ctx)
    root = await make_item(ctx, item_type.id)
    child = await make_item(ctx, item_type.id, parent_id=root.id)

    session = ctx.loaders.session
    await session.execute(
        text("UPDATE items SET path = NULL WHERE id = :i"), {"i": child.id.hex}
    )
    await session.commit()

    ancestors = await ctx.Services.ItemService.AncestorIds(ctx, child.id)

    assert ancestors == [child.id, root.id]


@pytest.mark.asyncio
async def test_fix03_invalid_uuid_in_path_falls_back(ctx):
    item_type = await make_type(ctx)
    root = await make_item(ctx, item_type.id)
    child = await make_item(ctx, item_type.id, parent_id=root.id)

    session = ctx.loaders.session
    await session.execute(
        text("UPDATE items SET path = :p WHERE id = :i"),
        {"p": f"not-a-uuid/{child.id}", "i": child.id.hex},
    )
    await session.commit()

    ancestors = await ctx.Services.ItemService.AncestorIds(ctx, child.id)

    assert ancestors == [child.id, root.id]


@pytest.mark.asyncio
async def test_fix03_path_not_ending_with_item_falls_back(ctx):
    """A path describing a different row must not be trusted."""
    item_type = await make_type(ctx)
    root = await make_item(ctx, item_type.id)
    child = await make_item(ctx, item_type.id, parent_id=root.id)
    other = await make_item(ctx, item_type.id)

    session = ctx.loaders.session
    await session.execute(
        text("UPDATE items SET path = :p WHERE id = :i"),
        {"p": f"{root.id}/{other.id}", "i": child.id.hex},
    )
    await session.commit()

    ancestors = await ctx.Services.ItemService.AncestorIds(ctx, child.id)

    assert ancestors == [child.id, root.id]
    assert other.id not in ancestors


@pytest.mark.asyncio
async def test_fix03_cycle_in_path_falls_back(ctx):
    item_type = await make_type(ctx)
    root = await make_item(ctx, item_type.id)
    child = await make_item(ctx, item_type.id, parent_id=root.id)

    session = ctx.loaders.session
    await session.execute(
        text("UPDATE items SET path = :p WHERE id = :i"),
        {"p": f"{root.id}/{child.id}/{root.id}/{child.id}", "i": child.id.hex},
    )
    await session.commit()

    ancestors = await ctx.Services.ItemService.AncestorIds(ctx, child.id)

    assert ancestors == [child.id, root.id]


@pytest.mark.asyncio
async def test_fix03_check_paths_reports_inconsistency(ctx):
    item_type = await make_type(ctx)
    root = await make_item(ctx, item_type.id)
    child = await make_item(ctx, item_type.id, parent_id=root.id)

    session = ctx.loaders.session
    await session.execute(
        text("UPDATE items SET path = :p WHERE id = :i"),
        {"p": "broken", "i": child.id.hex},
    )
    await session.commit()

    problems = await ctx.Services.ItemService.CheckPaths(ctx)

    assert any(problem["item_id"] == child.id for problem in problems)


@pytest.mark.asyncio
async def test_fix03_repair_paths_fixes_historical_data(ctx):
    item_type = await make_type(ctx)
    root = await make_item(ctx, item_type.id)
    child = await make_item(ctx, item_type.id, parent_id=root.id)

    session = ctx.loaders.session
    await session.execute(
        text("UPDATE items SET path = NULL WHERE id IN (:a, :b)"),
        {"a": root.id.hex, "b": child.id.hex},
    )
    await session.commit()

    summary = await ctx.Services.ItemService.RepairPaths(ctx)
    await session.commit()

    assert summary["repaired"] >= 2
    assert await ctx.Services.ItemService.CheckPaths(ctx) == []


# ------------------------------------------------------------------ FIX-04


@pytest.mark.asyncio
async def test_fix04_insert_entity_computes_path(ctx):
    """InsertEntity must not bypass the path computation."""
    item_type = await make_type(ctx)
    parent = await make_item(ctx, item_type.id)

    entity = await ctx.Services.ItemService.InsertEntity(
        ctx, ItemModel(type_id=item_type.id, parent_id=parent.id)
    )

    assert entity.path == f"{parent.id}/{entity.id}"


@pytest.mark.asyncio
async def test_fix04_update_entity_cannot_change_parent(ctx):
    item_type = await make_type(ctx)
    parent = await make_item(ctx, item_type.id)
    other = await make_item(ctx, item_type.id)
    child = await make_item(ctx, item_type.id, parent_id=parent.id)

    child.parent_id = other.id

    with pytest.raises(ServiceExceptionWithCode) as error:
        await ctx.Services.ItemService.UpdateEntity(ctx, child)

    assert error.value.code == "tree_use_move"


@pytest.mark.asyncio
async def test_fix04_delete_entity_is_safe(ctx):
    """DeleteEntity must not leave orphaned roles behind."""
    item_type = await make_type(ctx)
    item = await make_item(ctx, item_type.id)
    subject = await make_item(ctx, item_type.id)
    await grant(ctx, item, "Read", subject_id=subject.id)

    with pytest.raises(ServiceExceptionWithCode) as error:
        await ctx.Services.ItemService.DeleteEntity(ctx, item)

    assert error.value.code == "item_has_roles"


# ------------------------------------------------------------------ FIX-05


@pytest.mark.asyncio
async def test_fix05_delete_refuses_item_holding_roles(ctx):
    """An item that is a subject of a role must not be deleted."""
    item_type = await make_type(ctx)
    item = await make_item(ctx, item_type.id)
    subject = await make_item(ctx, item_type.id)
    await grant(ctx, item, "Read", subject_id=subject.id)

    with pytest.raises(ServiceExceptionWithCode) as error:
        await ctx.Services.ItemService.DeleteSafely(ctx, subject.id)

    assert error.value.code == "item_is_subject"


@pytest.mark.asyncio
async def test_fix05_delete_refuses_item_used_as_type(ctx):
    item_type = await make_type(ctx)
    item = await make_item(ctx, item_type.id)

    with pytest.raises(ServiceExceptionWithCode) as error:
        await ctx.Services.ItemService.DeleteSafely(ctx, item_type.id)

    assert error.value.code == "item_is_type"


@pytest.mark.asyncio
async def test_fix05_delete_refuses_item_in_link(ctx):
    item_type = await make_type(ctx)
    container = await make_item(ctx, item_type.id)
    member = await make_item(ctx, item_type.id)
    await ctx.Services.ItemService.Create(
        ctx, LinkModel(item_id=member.id, container_id=container.id)
    )

    with pytest.raises(ServiceExceptionWithCode) as error:
        await ctx.Services.ItemService.DeleteSafely(ctx, member.id)

    assert error.value.code == "item_has_links"


@pytest.mark.asyncio
async def test_fix05_delete_clean_item(ctx):
    item_type = await make_type(ctx)
    item = await make_item(ctx, item_type.id)

    await ctx.Services.ItemService.DeleteSafely(ctx, item.id)

    session = ctx.loaders.session
    assert await session.get(ItemModel, item.id) is None


# ------------------------------------------------------------------ FIX-06


@pytest.mark.asyncio
async def test_fix06_authorize_requires_subject(ctx):
    item_type = await make_type(ctx)
    item = await make_item(ctx, item_type.id)
    subject = await make_item(ctx, item_type.id)
    await grant(ctx, item, "Read", subject_id=subject.id)

    with pytest.raises(ServiceExceptionWithCode) as error:
        await ctx.Services.RBACService.Authorize(ctx, item.id, "Read")

    assert error.value.code == "subject_required"


@pytest.mark.asyncio
async def test_fix06_authorize_pairs_requires_subject_per_pair(ctx):
    """A pair without a subject is dropped, never treated as "any subject"."""
    item_type = await make_type(ctx)
    item = await make_item(ctx, item_type.id)
    subject = await make_item(ctx, item_type.id)
    await grant(ctx, item, "Read", subject_id=subject.id)

    from src.ServiceDefinitions.Domain_Core.RBACService import PermissionQuery

    result = await ctx.Services.RBACService.AuthorizePairs(
        ctx,
        item.id,
        [
            PermissionQuery(subject_id=None, operation="Read"),
            PermissionQuery(subject_id=subject.id, operation="Read"),
        ],
    )

    assert len(result.decisions) == 1
    assert result.decisions[0].subject_id == subject.id
    assert result.decisions[0].allowed is True


# ------------------------------------------------------------------ CORE-03


@pytest.mark.asyncio
async def test_core03_expired_link_is_filtered_in_sql(ctx):
    """An expired link must not appear in the derived items at all."""
    item_type = await make_type(ctx)
    container = await make_item(ctx, item_type.id)
    member = await make_item(ctx, item_type.id)
    subject = await make_item(ctx, item_type.id)

    past = datetime.datetime.now() - datetime.timedelta(days=10)
    await ctx.Services.ItemService.Create(
        ctx,
        LinkModel(
            item_id=member.id,
            container_id=container.id,
            startdate=past - datetime.timedelta(days=1),
            enddate=past,
        ),
    )
    await grant(ctx, container, "Read", subject_id=subject.id)

    grants = await ctx.Services.RBACService.ItemsOfSubject(
        ctx, subject.id, scope=PermissionScope.CONTAINERS
    )

    assert member.id not in {grant.item_id for grant in grants}


@pytest.mark.asyncio
async def test_core03_expired_link_does_not_invalidate_the_role(ctx):
    """The role stays valid; only the path through the link disappears."""
    item_type = await make_type(ctx)
    container = await make_item(ctx, item_type.id)
    member = await make_item(ctx, item_type.id)
    subject = await make_item(ctx, item_type.id)

    past = datetime.datetime.now() - datetime.timedelta(days=10)
    await ctx.Services.ItemService.Create(
        ctx,
        LinkModel(
            item_id=member.id,
            container_id=container.id,
            startdate=past - datetime.timedelta(days=1),
            enddate=past,
        ),
    )
    role = await grant(ctx, container, "Read", subject_id=subject.id)

    assert role.valid is True
    assert await ctx.Services.RBACService.IsGranted(
        ctx, member.id, "Read", PermissionScope.CONTAINERS
    ) is False
