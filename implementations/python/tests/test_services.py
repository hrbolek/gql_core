import datetime
import uuid

import pytest

from src.DBDefinitions import (
    ItemModel,
    ItemTypeModel,
    LinkModel,
    RoleModel,
    RoleTypeModel,
)
from src.Dataloaders import LoaderMap
from src.ServiceDefinitions import ServiceContext, ServiceExceptionWithCode


@pytest.fixture
def ctx(session):
    return ServiceContext(loaders=LoaderMap(session), user={"id": str(uuid.uuid4())})


async def make_item_type(ctx, name):
    return await ctx.Services.ItemService.Create(ctx, ItemTypeModel(name=name))


async def make_item(ctx, type_id, parent_id=None):
    return await ctx.Services.ItemService.Create(
        ctx, ItemModel(type_id=type_id, parent_id=parent_id)
    )


async def grant(ctx, item_id, operation_name, subject_id=None):
    """Create a role type, an operation and the assignment, then the role.

    A role without a subject grants nothing, so a subject is created when the
    caller does not supply one.
    """
    role_type = await ctx.Services.RBACService.CreateRoleType(
        ctx, RoleTypeModel(name=f"role-{operation_name}")
    )
    await ctx.Services.RBACService.EnsureOperation(ctx, operation_name)
    await ctx.Services.RBACService.AssignOperation(ctx, role_type.id, operation_name)
    if subject_id is None:
        subject_id = (await make_item(ctx, (await make_item_type(ctx, "subject")).id)).id
    await ctx.Services.RBACService.CreateRole(
        ctx,
        RoleModel(item_id=item_id, subject_id=subject_id, roletype_id=role_type.id),
    )
    return role_type


# --------------------------------------------------------------- operations


@pytest.mark.asyncio
async def test_operation_name_is_unique(ctx):
    await ctx.Services.RBACService.CreateOperation(ctx, "User.Read")

    with pytest.raises(ServiceExceptionWithCode) as error:
        await ctx.Services.RBACService.CreateOperation(ctx, "User.Read")

    assert error.value.code == "operation_duplicate"


@pytest.mark.asyncio
async def test_operation_lookup_by_name(ctx):
    created = await ctx.Services.RBACService.CreateOperation(ctx, "User.Update.Email")

    loaded = await ctx.Services.RBACService.OperationByName(ctx, "User.Update.Email")

    assert loaded is not None
    assert loaded.name == created.name
    assert await ctx.Services.RBACService.OperationByName(ctx, "User.Delete") is None


@pytest.mark.asyncio
async def test_operation_ensure_is_idempotent(ctx):
    first = await ctx.Services.RBACService.EnsureOperation(ctx, "User.Read")
    second = await ctx.Services.RBACService.EnsureOperation(ctx, "User.Read")

    assert first.name == second.name


@pytest.mark.asyncio
async def test_all_operations_are_ordered(ctx):
    await ctx.Services.RBACService.CreateOperation(ctx, "User.Update")
    await ctx.Services.RBACService.CreateOperation(ctx, "User.Read")

    names = [operation.name for operation in await ctx.Services.RBACService.AllOperations(ctx)]

    assert names == ["User.Read", "User.Update"]


# -------------------------------------------------------------- assignments


@pytest.mark.asyncio
async def test_role_type_operation_pair_is_unique(ctx):
    role_type = await ctx.Services.RBACService.CreateRoleType(ctx, RoleTypeModel(name="admin"))
    await ctx.Services.RBACService.CreateOperation(ctx, "User.Read")

    await ctx.Services.RBACService.AssignOperation(ctx, role_type.id, "User.Read")

    with pytest.raises(ServiceExceptionWithCode) as error:
        await ctx.Services.RBACService.AssignOperation(ctx, role_type.id, "User.Read")

    assert error.value.code == "role_type_operation_duplicate"


@pytest.mark.asyncio
async def test_unassign_operation(ctx):
    role_type = await ctx.Services.RBACService.CreateRoleType(ctx, RoleTypeModel(name="admin"))
    await ctx.Services.RBACService.CreateOperation(ctx, "User.Read")
    await ctx.Services.RBACService.AssignOperation(ctx, role_type.id, "User.Read")

    await ctx.Services.RBACService.UnassignOperation(ctx, role_type.id, "User.Read")

    assert await ctx.Services.RBACService.OperationNamesOf(ctx, role_type.id) == []


@pytest.mark.asyncio
async def test_operation_names_of_role_type(ctx):
    role_type = await ctx.Services.RBACService.CreateRoleType(ctx, RoleTypeModel(name="admin"))
    await ctx.Services.RBACService.CreateOperation(ctx, "User.Read")
    await ctx.Services.RBACService.CreateOperation(ctx, "User.Update")
    await ctx.Services.RBACService.AssignOperation(ctx, role_type.id, "User.Read")
    await ctx.Services.RBACService.AssignOperation(ctx, role_type.id, "User.Update")

    names = await ctx.Services.RBACService.OperationNamesOf(ctx, role_type.id)

    assert sorted(names) == ["User.Read", "User.Update"]


# -------------------------------------------------------------- permissions


@pytest.mark.asyncio
async def test_operations_for_item_joins_roles_and_operations(ctx):
    item_type = await make_item_type(ctx, "group")
    item = await make_item(ctx, item_type.id)
    role_type = await ctx.Services.RBACService.CreateRoleType(ctx, RoleTypeModel(name="admin"))
    await ctx.Services.RBACService.CreateOperation(ctx, "User.Read")
    await ctx.Services.RBACService.CreateOperation(ctx, "User.Update.Email")
    await ctx.Services.RBACService.AssignOperation(ctx, role_type.id, "User.Read")
    await ctx.Services.RBACService.AssignOperation(ctx, role_type.id, "User.Update.Email")
    subject = await make_item(ctx, item_type.id)
    await ctx.Services.RBACService.CreateRole(
        ctx, RoleModel(item_id=item.id, roletype_id=role_type.id, subject_id=subject.id)
    )

    grants = await ctx.Services.RBACService.OperationsForItem(ctx, item.id)

    assert [grant.operation for grant in grants] == ["User.Read", "User.Update.Email"]


@pytest.mark.asyncio
async def test_operations_for_item_works_for_a_type(ctx):
    """A type is an item, so the same query answers for it."""
    item_type = await make_item_type(ctx, "group")
    await grant(ctx, item_type.id, "User.Read")

    grants = await ctx.Services.RBACService.OperationsForItem(ctx, item_type.id)
    assert [grant.operation for grant in grants] == ["User.Read"]


@pytest.mark.asyncio
async def test_expired_role_grants_nothing(ctx):
    item_type = await make_item_type(ctx, "group")
    item = await make_item(ctx, item_type.id)
    role_type = await ctx.Services.RBACService.CreateRoleType(ctx, RoleTypeModel(name="admin"))
    await ctx.Services.RBACService.CreateOperation(ctx, "User.Read")
    await ctx.Services.RBACService.AssignOperation(ctx, role_type.id, "User.Read")

    past = datetime.datetime.now() - datetime.timedelta(days=10)
    subject = await make_item(ctx, item_type.id)
    await ctx.Services.RBACService.CreateRole(
        ctx,
        RoleModel(
            item_id=item.id,
            roletype_id=role_type.id,
            subject_id=subject.id,
            startdate=past - datetime.timedelta(days=1),
            enddate=past,
        ),
    )

    assert await ctx.Services.RBACService.OperationsForItem(ctx, item.id) == []


@pytest.mark.asyncio
async def test_has_operation(ctx):
    item_type = await make_item_type(ctx, "group")
    item = await make_item(ctx, item_type.id)
    await grant(ctx, item.id, "User.Read")

    assert await ctx.Services.RBACService.IsGranted(ctx, item.id, "User.Read") is True
    assert await ctx.Services.RBACService.IsGranted(ctx, item.id, "User.Delete") is False


@pytest.mark.asyncio
async def test_operations_for_subject_on_item(ctx):
    item_type = await make_item_type(ctx, "group")
    group = await make_item(ctx, item_type.id)
    user = await make_item(ctx, item_type.id)
    await grant(ctx, group.id, "User.Read", subject_id=user.id)

    assert await ctx.Services.RBACService.OperationsForSubjectOnItem(ctx, group.id, user.id) == {"User.Read"}
    assert await ctx.Services.RBACService.OperationsForSubjectOnItem(ctx, group.id, group.id) == set()


@pytest.mark.asyncio
async def test_roles_on_item_and_of_subject(ctx):
    item_type = await make_item_type(ctx, "group")
    group = await make_item(ctx, item_type.id)
    user = await make_item(ctx, item_type.id)
    await grant(ctx, group.id, "User.Read", subject_id=user.id)

    assert len(await ctx.Services.RBACService.RolesOnItem(ctx, group.id)) == 1
    assert len(await ctx.Services.RBACService.RolesOfSubject(ctx, user.id)) == 1


# ------------------------------------------------------- items and relations


@pytest.mark.asyncio
async def test_item_tree_and_type_queries(ctx):
    item_type = await make_item_type(ctx, "group")
    parent = await make_item(ctx, item_type.id)
    child = await make_item(ctx, item_type.id, parent_id=parent.id)

    children = await ctx.Services.ItemService.Children(ctx, parent.id)
    assert [row.id for row in children] == [child.id]

    items = await ctx.Services.ItemService.ItemsOfType(ctx, item_type.id)
    assert sorted(row.id for row in items) == sorted([parent.id, child.id])


@pytest.mark.asyncio
async def test_subtypes_are_children_of_a_type(ctx):
    parent = await make_item_type(ctx, "group")
    child = await ctx.Services.ItemService.Create(
        ctx, ItemTypeModel(name="faculty", parent_id=parent.id)
    )

    subtypes = await ctx.Services.ItemService.Subtypes(ctx, parent.id)

    assert [row.id for row in subtypes] == [child.id]


@pytest.mark.asyncio
async def test_link_membership_queries(ctx):
    item_type = await make_item_type(ctx, "group")
    group = await make_item(ctx, item_type.id)
    user = await make_item(ctx, item_type.id)
    await ctx.Services.ItemService.Create(ctx, LinkModel(item_id=user.id, container_id=group.id))

    members = await ctx.Services.ItemService.MembersOf(ctx, group.id)
    assert [link.item_id for link in members] == [user.id]

    containers = await ctx.Services.ItemService.ContainersOf(ctx, user.id)
    assert [link.container_id for link in containers] == [group.id]


@pytest.mark.asyncio
async def test_valid_members_skip_expired_links(ctx):
    item_type = await make_item_type(ctx, "group")
    group = await make_item(ctx, item_type.id)
    user = await make_item(ctx, item_type.id)
    past = datetime.datetime.now() - datetime.timedelta(days=10)
    await ctx.Services.ItemService.Create(
        ctx,
        LinkModel(
            item_id=user.id,
            container_id=group.id,
            startdate=past - datetime.timedelta(days=1),
            enddate=past,
        ),
    )

    assert await ctx.Services.ItemService.ValidMembersOf(ctx, group.id) == []


@pytest.mark.asyncio
async def test_service_context_behaves_like_a_dict(ctx):
    """uoishelpers input models read ``info.context`` as a mapping."""
    assert ctx["loaders"] is ctx.loaders
    assert ctx.get("loaders") is ctx.loaders
    assert "loaders" in ctx
    assert ctx.context is ctx