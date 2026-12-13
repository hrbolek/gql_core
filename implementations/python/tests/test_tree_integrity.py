"""Tree integrity: cycles, self-parenting and path rewriting."""

import uuid

import pytest

from src.DBDefinitions import ItemModel, ItemTypeModel
from src.Dataloaders import LoaderMap
from src.ServiceDefinitions import ServiceContext, ServiceExceptionWithCode


@pytest.fixture
def ctx(session):
    return ServiceContext(loaders=LoaderMap(session), user={"id": str(uuid.uuid4())})


async def make_type(ctx, name="doc"):
    return await ctx.Services.ItemService.Create(ctx, ItemTypeModel(name=name))


async def make_item(ctx, type_id, parent_id=None):
    return await ctx.Services.ItemService.Create(
        ctx, ItemModel(type_id=type_id, parent_id=parent_id)
    )


@pytest.mark.asyncio
async def test_path_is_composed_from_parent(ctx):
    item_type = await make_type(ctx)
    root = await make_item(ctx, item_type.id)
    child = await make_item(ctx, item_type.id, parent_id=root.id)
    grandchild = await make_item(ctx, item_type.id, parent_id=child.id)

    assert root.path == str(root.id)
    assert child.path == f"{root.id}/{child.id}"
    assert grandchild.path == f"{root.id}/{child.id}/{grandchild.id}"


@pytest.mark.asyncio
async def test_item_cannot_be_its_own_parent(ctx):
    item_type = await make_type(ctx)
    item = await make_item(ctx, item_type.id)

    with pytest.raises(ServiceExceptionWithCode) as error:
        await ctx.Services.ItemService.Move(ctx, item.id, item.id)

    assert error.value.code == "tree_self_parent"


@pytest.mark.asyncio
async def test_item_cannot_be_moved_under_its_descendant(ctx):
    item_type = await make_type(ctx)
    root = await make_item(ctx, item_type.id)
    child = await make_item(ctx, item_type.id, parent_id=root.id)
    grandchild = await make_item(ctx, item_type.id, parent_id=child.id)

    with pytest.raises(ServiceExceptionWithCode) as error:
        await ctx.Services.ItemService.Move(ctx, root.id, grandchild.id)

    assert error.value.code == "tree_cycle"


@pytest.mark.asyncio
async def test_move_rewrites_descendant_paths(ctx):
    item_type = await make_type(ctx)
    old_parent = await make_item(ctx, item_type.id)
    new_parent = await make_item(ctx, item_type.id)
    moved = await make_item(ctx, item_type.id, parent_id=old_parent.id)
    child = await make_item(ctx, item_type.id, parent_id=moved.id)

    await ctx.Services.ItemService.Move(ctx, moved.id, new_parent.id)

    session = ctx.loaders.session
    await session.refresh(moved)
    await session.refresh(child)

    assert moved.parent_id == new_parent.id
    assert moved.path == f"{new_parent.id}/{moved.id}"
    assert child.path == f"{new_parent.id}/{moved.id}/{child.id}"


@pytest.mark.asyncio
async def test_move_to_root(ctx):
    item_type = await make_type(ctx)
    parent = await make_item(ctx, item_type.id)
    child = await make_item(ctx, item_type.id, parent_id=parent.id)

    await ctx.Services.ItemService.Move(ctx, child.id, None)

    session = ctx.loaders.session
    await session.refresh(child)

    assert child.parent_id is None
    assert child.path == str(child.id)


@pytest.mark.asyncio
async def test_move_to_missing_parent_is_refused(ctx):
    item_type = await make_type(ctx)
    item = await make_item(ctx, item_type.id)

    with pytest.raises(ServiceExceptionWithCode) as error:
        await ctx.Services.ItemService.Move(ctx, item.id, uuid.uuid4())

    assert error.value.code == "reference_not_found"


@pytest.mark.asyncio
async def test_create_with_missing_parent_is_refused(ctx):
    item_type = await make_type(ctx)

    with pytest.raises(ServiceExceptionWithCode) as error:
        await make_item(ctx, item_type.id, parent_id=uuid.uuid4())

    assert error.value.code == "reference_not_found"


@pytest.mark.asyncio
async def test_path_segments_are_whole_identifiers(ctx):
    """A prefix match must not confuse ``abc`` with ``abcd``."""
    item_type = await make_type(ctx)
    root = await make_item(ctx, item_type.id)
    child = await make_item(ctx, item_type.id, parent_id=root.id)

    ancestors = await ctx.Services.ItemService.AncestorIds(ctx, child.id)

    assert ancestors == [root.id, child.id]
    assert len(ancestors) == 2


@pytest.mark.asyncio
async def test_extra_values_cannot_move_an_item(ctx):
    """``extraValues`` reaches the row through ``setattr``, past every check.

    The loader applies it after copying the entity, so without an explicit
    rejection a caller could move an item and leave the paths below it stale.
    """
    item_type = await make_type(ctx)
    item = await make_item(ctx, item_type.id)
    other_parent = await make_item(ctx, item_type.id)

    with pytest.raises(ServiceExceptionWithCode) as error:
        await ctx.Services.ItemService.Update(
            ctx, item, extraValues={"parent_id": other_parent.id}
        )

    assert error.value.code == "tree_use_move"

    session = ctx.loaders.session
    await session.refresh(item)
    assert item.parent_id is None
    assert item.path == str(item.id)


@pytest.mark.asyncio
async def test_extra_values_cannot_set_a_path(ctx):
    item_type = await make_type(ctx)
    item = await make_item(ctx, item_type.id)

    with pytest.raises(ServiceExceptionWithCode) as error:
        await ctx.Services.ItemService.Update(
            ctx, item, extraValues={"path": "forged/path"}
        )

    assert error.value.code == "tree_path_readonly"


@pytest.mark.asyncio
async def test_extra_values_still_allow_ordinary_attributes(ctx):
    """The guard must reject the tree columns only, not every extra value."""
    item_type = await make_type(ctx)
    item = await make_item(ctx, item_type.id)
    other_type = await make_type(ctx, name="folder")

    await ctx.Services.ItemService.Update(ctx, item, extraValues={"type_id": other_type.id})

    session = ctx.loaders.session
    await session.commit()
    await session.refresh(item)
    assert item.type_id == other_type.id

