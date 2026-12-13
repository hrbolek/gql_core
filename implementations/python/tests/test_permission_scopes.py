"""Permission lookups at the three scopes and the fast operation check."""

import uuid

import pytest

from src.DBDefinitions import ItemModel, ItemTypeModel, LinkModel, RoleModel, RoleTypeModel
from src.Dataloaders import LoaderMap
from src.ServiceDefinitions import ServiceContext
from src.ServiceDefinitions.Domain_Core.RBACService import PermissionScope


@pytest.fixture
def ctx(session):
    return ServiceContext(loaders=LoaderMap(session), user={"id": str(uuid.uuid4())})


async def make_type(ctx, name="group"):
    return await ctx.Services.ItemService.Create(ctx, ItemTypeModel(name=name))


async def make_item(ctx, type_id, parent_id=None):
    return await ctx.Services.ItemService.Create(
        ctx, ItemModel(type_id=type_id, parent_id=parent_id)
    )


async def grant(ctx, item, operation_name, subject_id=None):
    """Create a role type, an operation and the assignment, then the role.

    A role without a subject grants nothing, so a subject is created when the
    caller does not supply one.
    """
    role_type = await ctx.Services.RBACService.CreateRoleType(
        ctx, RoleTypeModel(name=f"rt-{operation_name}")
    )
    await ctx.Services.RBACService.EnsureOperation(ctx, operation_name)
    await ctx.Services.RBACService.AssignOperation(ctx, role_type.id, operation_name)
    if subject_id is None:
        subject_id = (await make_item(ctx, item.type_id)).id
    await ctx.Services.RBACService.CreateRole(
        ctx,
        RoleModel(item_id=item.id, roletype_id=role_type.id, subject_id=subject_id),
    )
    return role_type


@pytest.fixture
async def tree(ctx):
    """root -> a -> b, plus container c -> d with b linked into d."""
    item_type = await make_type(ctx)
    root = await make_item(ctx, item_type.id)
    a = await make_item(ctx, item_type.id, parent_id=root.id)
    b = await make_item(ctx, item_type.id, parent_id=a.id)
    c = await make_item(ctx, item_type.id)
    d = await make_item(ctx, item_type.id, parent_id=c.id)
    await ctx.Services.ItemService.Create(ctx, LinkModel(item_id=b.id, container_id=d.id))

    # One subject holds every role, so the tests can ask about a concrete actor.
    subject = await make_item(ctx, item_type.id)
    await grant(ctx, root, "Root.Op", subject_id=subject.id)
    await grant(ctx, a, "A.Op", subject_id=subject.id)
    await grant(ctx, b, "B.Op", subject_id=subject.id)
    await grant(ctx, d, "D.Op", subject_id=subject.id)

    return {"root": root, "a": a, "b": b, "c": c, "d": d, "subject": subject}


# ------------------------------------------------------------------- path


@pytest.mark.asyncio
async def test_create_fills_materialized_path(ctx):
    item_type = await make_type(ctx)
    root = await make_item(ctx, item_type.id)
    a = await make_item(ctx, item_type.id, parent_id=root.id)
    b = await make_item(ctx, item_type.id, parent_id=a.id)

    assert root.path == str(root.id)
    assert a.path == f"{root.id}/{a.id}"
    assert b.path == f"{root.id}/{a.id}/{b.id}"


@pytest.mark.asyncio
async def test_ancestor_ids_come_from_path(ctx, tree):
    ancestors = await ctx.Services.ItemService.AncestorIds(ctx, tree["b"].id)

    assert ancestors == [tree["root"].id, tree["a"].id, tree["b"].id]


@pytest.mark.asyncio
async def test_ancestor_ids_fall_back_to_parent_walk(ctx, tree):
    """A row created before paths were filled still resolves its ancestors."""
    session = ctx.loaders.session
    leaf = await session.get(ItemModel, tree["b"].id)
    leaf.path = None
    await session.commit()

    ancestors = await ctx.Services.ItemService.AncestorIds(ctx, tree["b"].id)

    assert ancestors == [tree["b"].id, tree["a"].id, tree["root"].id]


@pytest.mark.asyncio
async def test_ancestor_ids_of_containers(ctx, tree):
    ids = await ctx.Services.ItemService.AncestorIdsOfContainers(ctx, tree["b"].id)

    assert set(ids) == {
        tree["root"].id,
        tree["a"].id,
        tree["b"].id,
        tree["c"].id,
        tree["d"].id,
    }


# ---------------------------------------------------------------- scopes


@pytest.mark.asyncio
async def test_operations_direct(ctx, tree):
    grants = await ctx.Services.RBACService.OperationsForItem(ctx, tree["b"].id)

    assert {grant.operation for grant in grants} == {"B.Op"}


@pytest.mark.asyncio
async def test_operations_with_ancestors(ctx, tree):
    operations = await ctx.Services.RBACService.OperationsForSubjectOnItem(
        ctx, tree["b"].id, tree["subject"].id, PermissionScope.ANCESTORS
    )

    assert operations == {"Root.Op", "A.Op", "B.Op"}


@pytest.mark.asyncio
async def test_operations_with_containers(ctx, tree):
    operations = await ctx.Services.RBACService.OperationsForSubjectOnItem(
        ctx, tree["b"].id, tree["subject"].id, PermissionScope.CONTAINERS
    )

    assert operations == {"Root.Op", "A.Op", "B.Op", "D.Op"}


@pytest.mark.asyncio
async def test_is_granted_at_each_scope(ctx, tree):
    item_id = tree["b"].id

    assert await ctx.Services.RBACService.IsGranted(ctx, item_id, "Root.Op", PermissionScope.DIRECT) is False
    assert await ctx.Services.RBACService.IsGranted(ctx, item_id, "Root.Op", PermissionScope.ANCESTORS) is True
    assert await ctx.Services.RBACService.IsGranted(ctx, item_id, "D.Op", PermissionScope.ANCESTORS) is False
    assert await ctx.Services.RBACService.IsGranted(ctx, item_id, "D.Op", PermissionScope.CONTAINERS) is True
    assert await ctx.Services.RBACService.IsGranted(ctx, item_id, "Nope", PermissionScope.CONTAINERS) is False


@pytest.mark.asyncio
async def test_unknown_scope_is_rejected(ctx, tree):
    from src.ServiceDefinitions import ServiceExceptionWithCode

    with pytest.raises(ServiceExceptionWithCode) as error:
        await ctx.Services.RBACService.IsGranted(ctx, tree["b"].id, "B.Op", "nonsense")

    assert error.value.code == "permission_scope_unknown"


# ------------------------------------------------------------- grants


@pytest.mark.asyncio
async def test_operations_for_item_reports_the_granting_roles(ctx, tree):
    grants = await ctx.Services.RBACService.OperationsForItem(ctx, tree["b"].id)

    assert [grant.operation for grant in grants] == ["B.Op"]
    grant = grants[0]
    assert len(grant.role_ids) == 1
    assert len(grant.roletype_ids) == 1
    assert grant.item_ids == (tree["b"].id,)


@pytest.mark.asyncio
async def test_operations_for_item_groups_several_roles(ctx, tree):
    """Two roles granting the same operation collapse into one grant."""
    await grant(ctx, tree["b"], "B.Op")

    grants = await ctx.Services.RBACService.OperationsForItem(ctx, tree["b"].id)

    assert [grant.operation for grant in grants] == ["B.Op"]
    assert len(grants[0].role_ids) == 2


@pytest.mark.asyncio
async def test_operations_for_item_reports_subjects(ctx, tree):
    subject_id = (await make_item(ctx, tree["b"].type_id)).id
    await grant(ctx, tree["b"], "Subject.Op", subject_id=subject_id)

    grants = await ctx.Services.RBACService.OperationsForItem(ctx, tree["b"].id)
    by_operation = {grant.operation: grant for grant in grants}

    assert by_operation["Subject.Op"].subject_ids == (subject_id,)


@pytest.mark.asyncio
async def test_expired_role_is_ignored_at_every_scope(ctx, tree):
    import datetime

    past = datetime.datetime.now() - datetime.timedelta(days=10)
    role_type = await ctx.Services.RBACService.CreateRoleType(ctx, RoleTypeModel(name="expired"))
    await ctx.Services.RBACService.EnsureOperation(ctx, "Expired.Op")
    await ctx.Services.RBACService.AssignOperation(ctx, role_type.id, "Expired.Op")
    await ctx.Services.RBACService.CreateRole(
        ctx,
        RoleModel(
            item_id=tree["b"].id,
            roletype_id=role_type.id,
            subject_id=tree["subject"].id,
            startdate=past - datetime.timedelta(days=1),
            enddate=past,
        ),
    )

    assert "Expired.Op" not in await ctx.Services.RBACService.OperationsForItem(ctx, tree["b"].id)
    assert "Expired.Op" not in await ctx.Services.RBACService.OperationsForItem(ctx, tree["b"].id)
    assert "Expired.Op" not in await ctx.Services.RBACService.OperationsForItem(ctx, tree["b"].id)
    assert await ctx.Services.RBACService.IsGranted(ctx, tree["b"].id, "Expired.Op", PermissionScope.CONTAINERS) is False


@pytest.mark.asyncio
async def test_subject_operations_respect_scope(ctx, tree):
    subject_id = (await make_item(ctx, tree["b"].type_id)).id
    await grant(ctx, tree["root"], "Root.Subject.Op", subject_id=subject_id)

    direct = await ctx.Services.RBACService.OperationsForSubjectOnItem(
        ctx, tree["b"].id, subject_id, PermissionScope.DIRECT
    )
    ancestors = await ctx.Services.RBACService.OperationsForSubjectOnItem(
        ctx, tree["b"].id, subject_id, PermissionScope.ANCESTORS
    )

    assert direct == set()
    assert ancestors == {"Root.Subject.Op"}