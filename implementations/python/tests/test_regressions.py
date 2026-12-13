"""Regression tests for the bugs found in the initial implementation.

Each test reproduces one defect from the specification and would fail on the
code as it was before the fix.
"""

import datetime
import uuid

import pytest

from src.DBDefinitions import ItemModel, ItemTypeModel, LinkModel, RoleModel, RoleTypeModel
from src.Dataloaders import LoaderMap
from src.ServiceDefinitions import ServiceContext, ServiceExceptionWithCode
from src.ServiceDefinitions.Domain_Core.RBACService import PermissionScope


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
    """Create a role type, an operation and the assignment, then the role.

    A role always has a subject, so one is created when the caller does not
    supply it.
    """
    role_type = await ctx.Services.RBACService.CreateRoleType(
        ctx, RoleTypeModel(name=f"rt-{operation_name}")
    )
    await ctx.Services.RBACService.EnsureOperation(ctx, operation_name)
    await ctx.Services.RBACService.AssignOperation(ctx, role_type.id, operation_name)
    if subject_id is None:
        subject_id = (await make_item(ctx, item.type_id)).id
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
async def test_fix01_expired_link_is_not_followed(ctx):
    """An expired link must not contribute a container to the lookup."""
    item_type = await make_type(ctx)
    container = await make_item(ctx, item_type.id)
    member = await make_item(ctx, item_type.id)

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

    ids = await ctx.Services.ItemService.AncestorIdsOfContainers(ctx, member.id)

    assert container.id not in ids


@pytest.mark.asyncio
async def test_fix01_future_link_is_not_followed(ctx):
    """A link that starts in the future must not contribute either."""
    item_type = await make_type(ctx)
    container = await make_item(ctx, item_type.id)
    member = await make_item(ctx, item_type.id)

    future = datetime.datetime.now() + datetime.timedelta(days=10)
    await ctx.Services.ItemService.Create(
        ctx,
        LinkModel(
            item_id=member.id,
            container_id=container.id,
            startdate=future,
        ),
    )

    ids = await ctx.Services.ItemService.AncestorIdsOfContainers(ctx, member.id)

    assert container.id not in ids


@pytest.mark.asyncio
async def test_fix01_valid_link_is_followed(ctx):
    item_type = await make_type(ctx)
    container = await make_item(ctx, item_type.id)
    member = await make_item(ctx, item_type.id)
    await ctx.Services.ItemService.Create(
        ctx, LinkModel(item_id=member.id, container_id=container.id)
    )

    ids = await ctx.Services.ItemService.AncestorIdsOfContainers(ctx, member.id)

    assert container.id in ids


@pytest.mark.asyncio
async def test_fix01_expired_link_does_not_touch_the_role(ctx):
    """Roles and links are independent: the role stays, only the path goes."""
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
    role = await grant(ctx, container, "Doc.Read", subject_id=subject.id)

    # the role still exists and is valid
    assert role.valid is True
    # but the permission cannot be derived through the expired link
    assert await ctx.Services.RBACService.IsGranted(
        ctx, member.id, "Doc.Read", PermissionScope.CONTAINERS
    ) is False


# ------------------------------------------------------------------ FIX-02


@pytest.mark.asyncio
async def test_fix02_type_filter_applies_after_derivation(ctx):
    """A role on a folder must grant on a document below it, even when the
    result is filtered to documents only."""
    folder_type = await make_type(ctx, "folder")
    doc_type = await make_type(ctx, "doc")

    folder = await make_item(ctx, folder_type.id)
    document = await make_item(ctx, doc_type.id, parent_id=folder.id)
    subject = await make_item(ctx, doc_type.id)

    await grant(ctx, folder, "Doc.Read", subject_id=subject.id)

    grants = await ctx.Services.RBACService.ItemsOfSubject(
        ctx, subject.id, item_type_id=doc_type.id, scope=PermissionScope.ANCESTORS
    )

    assert [grant.item_id for grant in grants] == [document.id]


# ------------------------------------------------------------------ FIX-03


@pytest.mark.asyncio
async def test_fix03_reverse_containers_reaches_the_member(ctx):
    """Forward: member -> container -> container ancestors.
    Reverse must find the member from the container role."""
    item_type = await make_type(ctx)
    container = await make_item(ctx, item_type.id)
    member = await make_item(ctx, item_type.id)
    subject = await make_item(ctx, item_type.id)

    await ctx.Services.ItemService.Create(
        ctx, LinkModel(item_id=member.id, container_id=container.id)
    )
    await grant(ctx, container, "Doc.Read", subject_id=subject.id)

    forward = await ctx.Services.RBACService.OperationsForSubjectOnItem(
        ctx, member.id, subject.id, PermissionScope.CONTAINERS
    )
    reverse = await ctx.Services.RBACService.ItemsOfSubject(
        ctx, subject.id, scope=PermissionScope.CONTAINERS
    )

    assert forward == {"Doc.Read"}
    assert member.id in {grant.item_id for grant in reverse}


@pytest.mark.asyncio
async def test_fix03_reverse_containers_does_not_chain_links(ctx):
    """After crossing a link the reverse lookup must not continue into the
    member's own containers."""
    item_type = await make_type(ctx)
    outer = await make_item(ctx, item_type.id)
    inner = await make_item(ctx, item_type.id)
    member = await make_item(ctx, item_type.id)
    subject = await make_item(ctx, item_type.id)

    # member is in inner, inner is in outer
    await ctx.Services.ItemService.Create(
        ctx, LinkModel(item_id=member.id, container_id=inner.id)
    )
    await ctx.Services.ItemService.Create(
        ctx, LinkModel(item_id=inner.id, container_id=outer.id)
    )
    await grant(ctx, outer, "Doc.Read", subject_id=subject.id)

    reverse = await ctx.Services.RBACService.ItemsOfSubject(
        ctx, subject.id, scope=PermissionScope.CONTAINERS
    )
    found = {grant.item_id for grant in reverse}

    # outer grants on its direct members (inner), not on inner's members
    assert inner.id in found
    assert member.id not in found


# ------------------------------------------------------------------ FIX-04


@pytest.mark.asyncio
async def test_fix04_authorize_requires_subject(ctx):
    """A missing subject must be a validation error, never a grant."""
    item_type = await make_type(ctx)
    item = await make_item(ctx, item_type.id)
    other = await make_item(ctx, item_type.id)
    await grant(ctx, item, "Doc.Read", subject_id=other.id)

    with pytest.raises(ServiceExceptionWithCode) as error:
        await ctx.Services.RBACService.AuthorizeMany(ctx, [item.id], "Doc.Read")

    assert error.value.code == "subject_required"


@pytest.mark.asyncio
async def test_fix04_authorize_does_not_leak_other_subjects(ctx):
    """A subject without a role must be denied even when another subject has one."""
    item_type = await make_type(ctx)
    item = await make_item(ctx, item_type.id)
    owner = await make_item(ctx, item_type.id)
    stranger = await make_item(ctx, item_type.id)
    await grant(ctx, item, "Doc.Read", subject_id=owner.id)

    result = await ctx.Services.RBACService.Authorize(
        ctx, item.id, "Doc.Read", subject_id=stranger.id
    )

    assert result.allowed == []
    assert result.denied == [item.id]


# ------------------------------------------------------------------ FIX-06


@pytest.mark.asyncio
@pytest.mark.asyncio
async def test_fix06_role_requires_existing_item(ctx):
    """A role pointing at a missing item is refused by the database."""
    role_type = await ctx.Services.RBACService.CreateRoleType(
        ctx, RoleTypeModel(name="r")
    )
    item_type = await make_type(ctx)
    subject = await make_item(ctx, item_type.id)

    with pytest.raises(Exception):
        await ctx.Services.RBACService.CreateRole(
            ctx,
            RoleModel(
                item_id=uuid.uuid4(),
                roletype_id=role_type.id,
                subject_id=subject.id,
            ),
        )


@pytest.mark.asyncio
async def test_fix06_role_requires_existing_roletype(ctx):
    """A role pointing at a missing role type is refused by the database."""
    item_type = await make_type(ctx)
    item = await make_item(ctx, item_type.id)

    with pytest.raises(Exception):
        await ctx.Services.RBACService.CreateRole(
            ctx,
            RoleModel(
                item_id=item.id,
                roletype_id=uuid.uuid4(),
                subject_id=item.id,
            ),
        )


@pytest.mark.asyncio
async def test_fix06_role_requires_existing_subject(ctx):
    """A role pointing at a missing subject is refused by the database."""
    item_type = await make_type(ctx)
    item = await make_item(ctx, item_type.id)
    role_type = await ctx.Services.RBACService.CreateRoleType(
        ctx, RoleTypeModel(name="r")
    )

    with pytest.raises(Exception):
        await ctx.Services.RBACService.CreateRole(
            ctx,
            RoleModel(
                item_id=item.id,
                roletype_id=role_type.id,
                subject_id=uuid.uuid4(),
            ),
        )


@pytest.mark.asyncio
async def test_fix06_role_requires_subject(ctx):
    """A role without a subject is refused: the column is NOT NULL."""
    item_type = await make_type(ctx)
    item = await make_item(ctx, item_type.id)
    role_type = await ctx.Services.RBACService.CreateRoleType(
        ctx, RoleTypeModel(name="r")
    )

    with pytest.raises(Exception):
        await ctx.Services.RBACService.CreateRole(
            ctx, RoleModel(item_id=item.id, roletype_id=role_type.id)
        )


# ------------------------------------------------------------------ SEC-01


@pytest.mark.asyncio
async def test_sec01_unknown_item_is_denied(ctx):
    item_type = await make_type(ctx)
    subject = await make_item(ctx, item_type.id)

    result = await ctx.Services.RBACService.Authorize(
        ctx, uuid.uuid4(), "Doc.Read", subject_id=subject.id
    )

    assert result.allowed == []


@pytest.mark.asyncio
async def test_sec01_unknown_operation_is_denied(ctx):
    item_type = await make_type(ctx)
    item = await make_item(ctx, item_type.id)
    subject = await make_item(ctx, item_type.id)
    await grant(ctx, item, "Doc.Read", subject_id=subject.id)

    result = await ctx.Services.RBACService.Authorize(
        ctx, item.id, "Doc.Nonexistent", subject_id=subject.id
    )

    assert result.allowed == []


@pytest.mark.asyncio
async def test_sec01_unknown_subject_is_denied(ctx):
    """A subject that holds no role is denied."""
    item_type = await make_type(ctx)
    item = await make_item(ctx, item_type.id)
    owner = await make_item(ctx, item_type.id)
    await grant(ctx, item, "Doc.Read", subject_id=owner.id)

    result = await ctx.Services.RBACService.Authorize(
        ctx, item.id, "Doc.Read", subject_id=uuid.uuid4()
    )

    assert result.allowed == []


# ------------------------------------------------------------------ SEC-01


@pytest.mark.asyncio
async def test_sec01_unknown_item_is_denied(ctx):
    item_type = await make_type(ctx)
    subject = await make_item(ctx, item_type.id)

    result = await ctx.Services.RBACService.Authorize(
        ctx, uuid.uuid4(), "Doc.Read", subject_id=subject.id
    )

    assert result.allowed == []


@pytest.mark.asyncio
async def test_sec01_unknown_operation_is_denied(ctx):
    item_type = await make_type(ctx)
    item = await make_item(ctx, item_type.id)
    subject = await make_item(ctx, item_type.id)
    await grant(ctx, item, "Doc.Read", subject_id=subject.id)

    result = await ctx.Services.RBACService.Authorize(
        ctx, item.id, "Doc.Nonexistent", subject_id=subject.id
    )

    assert result.allowed == []


@pytest.mark.asyncio
async def test_sec01_unknown_subject_is_denied(ctx):
    item_type = await make_type(ctx)
    item = await make_item(ctx, item_type.id)
    await grant(ctx, item, "Doc.Read", subject_id=None)

    result = await ctx.Services.RBACService.Authorize(
        ctx, item.id, "Doc.Read", subject_id=uuid.uuid4()
    )

    assert result.allowed == []