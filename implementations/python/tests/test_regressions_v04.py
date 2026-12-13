"""Regression tests for the v04 defects.

Each test reproduces one defect and would fail on the code as it was before the
fix. The FIX-01 test is the important one: the old implementation produced a
different answer depending on the order of the link rows.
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


async def build_abc(ctx, link_order):
    """A has Read, B has Update, B is in A, C is in B."""
    item_type = await make_type(ctx)
    A = await make_item(ctx, item_type.id)
    B = await make_item(ctx, item_type.id)
    C = await make_item(ctx, item_type.id)
    subject = await make_item(ctx, item_type.id)

    await grant(ctx, A, "Read", subject_id=subject.id)
    await grant(ctx, B, "Update", subject_id=subject.id)

    for item_id, container_id in link_order(A, B, C):
        await ctx.Services.ItemService.Create(
            ctx, LinkModel(item_id=item_id, container_id=container_id)
        )

    return A, B, C, subject


def links_forward(A, B, C):
    return [(B.id, A.id), (C.id, B.id)]


def links_reverse(A, B, C):
    return [(C.id, B.id), (B.id, A.id)]


@pytest.mark.asyncio
@pytest.mark.parametrize("link_order", [links_forward, links_reverse])
async def test_fix01_link_is_crossed_at_most_once(ctx, link_order):
    """A: Read, B: Read+Update, C: Update. Read must never reach C."""
    A, B, C, subject = await build_abc(ctx, link_order)

    grants = await ctx.Services.RBACService.ItemsOfSubject(
        ctx, subject.id, scope=PermissionScope.CONTAINERS
    )
    by_id = {grant.item_id: set(grant.operations) for grant in grants}

    assert by_id[A.id] == {"Read"}
    assert by_id[B.id] == {"Read", "Update"}
    assert by_id[C.id] == {"Update"}
    assert "Read" not in by_id[C.id]


@pytest.mark.asyncio
async def test_fix01_result_does_not_depend_on_row_order(ctx):
    """Both insertion orders must produce the same answer."""
    A1, B1, C1, subject1 = await build_abc(ctx, links_forward)
    forward = await ctx.Services.RBACService.ItemsOfSubject(
        ctx, subject1.id, scope=PermissionScope.CONTAINERS
    )
    forward_map = {grant.item_id: set(grant.operations) for grant in forward}

    # a second, independent world in the same session
    A2, B2, C2, subject2 = await build_abc(ctx, links_reverse)
    reverse = await ctx.Services.RBACService.ItemsOfSubject(
        ctx, subject2.id, scope=PermissionScope.CONTAINERS
    )
    reverse_map = {grant.item_id: set(grant.operations) for grant in reverse}

    assert forward_map[A1.id] == reverse_map[A2.id]
    assert forward_map[B1.id] == reverse_map[B2.id]
    assert forward_map[C1.id] == reverse_map[C2.id]


@pytest.mark.asyncio
async def test_fix01_expired_link_is_filtered_in_sql(ctx):
    """An expired link must not carry a permission at all."""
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
    found = {grant.item_id for grant in grants}

    assert member.id not in found


# ------------------------------------------------------------------ FIX-02


@pytest.mark.asyncio
async def test_fix02_authorize_requires_subject(ctx):
    item_type = await make_type(ctx)
    item = await make_item(ctx, item_type.id)
    subject = await make_item(ctx, item_type.id)
    await grant(ctx, item, "Read", subject_id=subject.id)

    with pytest.raises(ServiceExceptionWithCode) as error:
        await ctx.Services.RBACService.AuthorizeMany(ctx, [item.id], "Read")

    assert error.value.code == "subject_required"


@pytest.mark.asyncio
async def test_fix02_has_operation_stays_a_search(ctx):
    """HasOperation is a search over the permission set, not a decision."""
    item_type = await make_type(ctx)
    item = await make_item(ctx, item_type.id)
    subject = await make_item(ctx, item_type.id)
    await grant(ctx, item, "Read", subject_id=subject.id)

    # no subject: still answers "is this granted to anyone"
    assert await ctx.Services.RBACService.IsGranted(ctx, item.id, "Read") is True
    # with a subject: answers for that subject only
    assert await ctx.Services.RBACService.IsGranted(
        ctx, item.id, "Read", subject_id=subject.id
    ) is True
    assert await ctx.Services.RBACService.IsGranted(
        ctx, item.id, "Read", subject_id=uuid.uuid4()
    ) is False


# ------------------------------------------------------------------ FIX-03


@pytest.mark.asyncio
async def test_fix03_role_with_missing_subject_grants_nothing(ctx):
    """A role pointing at a non-existent subject must not grant anything."""
    item_type = await make_type(ctx)
    item = await make_item(ctx, item_type.id)
    role_type = await ctx.Services.RBACService.CreateRoleType(
        ctx, RoleTypeModel(name="r")
    )
    await ctx.Services.RBACService.CreateOperation(ctx, "Read")
    await ctx.Services.RBACService.AssignOperation(ctx, role_type.id, "Read")

    ghost = uuid.uuid4()
    session = ctx.loaders.session
    await session.execute(
        text(
            "INSERT INTO roles (id, item_id, subject_id, roletype_id) "
            "VALUES (:i, :it, :su, :rt)"
        ),
        {
            "i": uuid.uuid4().hex,
            "it": item.id.hex,
            "su": ghost.hex,
            "rt": role_type.id.hex,
        },
    )
    await session.commit()

    result = await ctx.Services.RBACService.Authorize(
        ctx, item.id, "Read", subject_id=ghost
    )
    assert result.is_allowed is False

    subjects = await ctx.Services.RBACService.SubjectsOnItem(ctx, item.id)
    assert all(grant.subject_id != ghost for grant in subjects)

    items = await ctx.Services.RBACService.ItemsOfSubject(ctx, ghost)
    assert items == []


# ------------------------------------------------------------------ FIX-04


@pytest.mark.asyncio
async def test_fix04_create_ignores_supplied_path(ctx):
    """The path is derived data and must not be forged."""
    item_type = await make_type(ctx)
    parent = await make_item(ctx, item_type.id)

    forged = await ctx.Services.ItemService.Create(
        ctx,
        ItemModel(type_id=item_type.id, parent_id=parent.id, path="forged/path"),
    )

    assert forged.path == f"{parent.id}/{forged.id}"


@pytest.mark.asyncio
async def test_fix04_update_cannot_change_parent(ctx):
    item_type = await make_type(ctx)
    parent = await make_item(ctx, item_type.id)
    other = await make_item(ctx, item_type.id)
    child = await make_item(ctx, item_type.id, parent_id=parent.id)

    child.parent_id = other.id

    with pytest.raises(ServiceExceptionWithCode) as error:
        await ctx.Services.ItemService.Update(ctx, child)

    assert error.value.code == "tree_use_move"


@pytest.mark.asyncio
async def test_fix04_update_cannot_change_path(ctx):
    item_type = await make_type(ctx)
    item = await make_item(ctx, item_type.id)

    item.path = "forged"

    with pytest.raises(ServiceExceptionWithCode) as error:
        await ctx.Services.ItemService.Update(ctx, item)

    assert error.value.code == "tree_path_readonly"


@pytest.mark.asyncio
async def test_fix04_forward_and_reverse_hierarchy_agree(ctx):
    """Ancestors of a child must be exactly the path of the child."""
    item_type = await make_type(ctx)
    root = await make_item(ctx, item_type.id)
    middle = await make_item(ctx, item_type.id, parent_id=root.id)
    leaf = await make_item(ctx, item_type.id, parent_id=middle.id)

    ancestors = await ctx.Services.ItemService.AncestorIds(ctx, leaf.id)

    assert ancestors == [root.id, middle.id, leaf.id]
    assert leaf.path == f"{root.id}/{middle.id}/{leaf.id}"


# ------------------------------------------------------------------ FIX-05


@pytest.mark.asyncio
async def test_fix05_explain_classifies_direct(ctx):
    item_type = await make_type(ctx)
    item = await make_item(ctx, item_type.id)
    subject = await make_item(ctx, item_type.id)
    await grant(ctx, item, "Read", subject_id=subject.id)

    paths = await ctx.Services.RBACService.Explain(ctx, subject.id, item.id, "Read")

    assert len(paths) == 1
    assert paths[0].path is PermissionPath.DIRECT
    assert paths[0].link_id is None


@pytest.mark.asyncio
async def test_fix05_explain_classifies_ancestor(ctx):
    item_type = await make_type(ctx)
    parent = await make_item(ctx, item_type.id)
    child = await make_item(ctx, item_type.id, parent_id=parent.id)
    subject = await make_item(ctx, item_type.id)
    await grant(ctx, parent, "Read", subject_id=subject.id)

    paths = await ctx.Services.RBACService.Explain(
        ctx, subject.id, child.id, "Read", PermissionScope.ANCESTORS
    )

    assert len(paths) == 1
    assert paths[0].path is PermissionPath.ANCESTOR
    assert paths[0].granted_on_item_id == parent.id


@pytest.mark.asyncio
async def test_fix05_explain_classifies_container(ctx):
    item_type = await make_type(ctx)
    container = await make_item(ctx, item_type.id)
    member = await make_item(ctx, item_type.id)
    subject = await make_item(ctx, item_type.id)

    link = await ctx.Services.ItemService.Create(
        ctx, LinkModel(item_id=member.id, container_id=container.id)
    )
    await grant(ctx, container, "Read", subject_id=subject.id)

    paths = await ctx.Services.RBACService.Explain(
        ctx, subject.id, member.id, "Read", PermissionScope.CONTAINERS
    )

    assert len(paths) == 1
    assert paths[0].path is PermissionPath.CONTAINER
    assert paths[0].container_id == container.id
    assert paths[0].link_id == link.id


@pytest.mark.asyncio
async def test_fix05_explain_classifies_container_ancestor(ctx):
    item_type = await make_type(ctx)
    container_parent = await make_item(ctx, item_type.id)
    container = await make_item(ctx, item_type.id, parent_id=container_parent.id)
    member = await make_item(ctx, item_type.id)
    subject = await make_item(ctx, item_type.id)

    link = await ctx.Services.ItemService.Create(
        ctx, LinkModel(item_id=member.id, container_id=container.id)
    )
    await grant(ctx, container_parent, "Read", subject_id=subject.id)

    paths = await ctx.Services.RBACService.Explain(
        ctx, subject.id, member.id, "Read", PermissionScope.CONTAINERS
    )

    assert len(paths) == 1
    assert paths[0].path is PermissionPath.CONTAINER_ANCESTOR
    assert paths[0].container_id == container.id
    assert paths[0].link_id == link.id
    assert paths[0].granted_on_item_id == container_parent.id


@pytest.mark.asyncio
async def test_fix05_explain_keeps_all_paths_of_one_role(ctx):
    """One role reachable through two containers must report both paths."""
    item_type = await make_type(ctx)
    shared = await make_item(ctx, item_type.id)
    member = await make_item(ctx, item_type.id)
    subject = await make_item(ctx, item_type.id)

    # the member is linked into two containers, both are children of `shared`
    first = await make_item(ctx, item_type.id, parent_id=shared.id)
    second = await make_item(ctx, item_type.id, parent_id=shared.id)
    await ctx.Services.ItemService.Create(
        ctx, LinkModel(item_id=member.id, container_id=first.id)
    )
    await ctx.Services.ItemService.Create(
        ctx, LinkModel(item_id=member.id, container_id=second.id)
    )
    await grant(ctx, shared, "Read", subject_id=subject.id)

    paths = await ctx.Services.RBACService.Explain(
        ctx, subject.id, member.id, "Read", PermissionScope.CONTAINERS
    )

    assert len(paths) == 2
    assert {path.container_id for path in paths} == {first.id, second.id}
    assert all(path.path is PermissionPath.CONTAINER_ANCESTOR for path in paths)


@pytest.mark.asyncio
async def test_fix05_explain_does_not_change_the_decision(ctx):
    item_type = await make_type(ctx)
    parent = await make_item(ctx, item_type.id)
    child = await make_item(ctx, item_type.id, parent_id=parent.id)
    subject = await make_item(ctx, item_type.id)
    await grant(ctx, parent, "Read", subject_id=subject.id)

    plain = await ctx.Services.RBACService.Authorize(
        ctx, child.id, "Read", scope=PermissionScope.ANCESTORS, subject_id=subject.id
    )
    explained = await ctx.Services.RBACService.Authorize(
        ctx, child.id, "Read", scope=PermissionScope.ANCESTORS,
        subject_id=subject.id, explain=True,
    )

    assert plain.allowed == explained.allowed
    assert plain.denied == explained.denied
