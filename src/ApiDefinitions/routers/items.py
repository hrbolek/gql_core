"""Items, item types and links."""

from __future__ import annotations

import uuid

from fastapi import APIRouter, Depends, HTTPException, Query, Response, status
from sqlalchemy import select

from src.ApiDefinitions.dependencies import get_context
from src.ApiDefinitions.security import admin_router
from src.ApiDefinitions.schemas import (
    ItemCreate,
    ItemRead,
    ItemTypeCreate,
    ItemTypeRead,
    LinkCreate,
    LinkRead,
    LinkValidityRequest,
    MoveItemRequest,
)
from src.DBDefinitions import ItemModel, ItemTypeModel, LinkModel
from src.ServiceDefinitions import ServiceContext

router = APIRouter(tags=["items"])

# Write endpoints live under /admin and are guarded by the admin key.
admin = admin_router()


@admin.post("/itemtypes", response_model=ItemTypeRead, status_code=status.HTTP_201_CREATED)
async def create_item_type(
    payload: ItemTypeCreate,
    ctx: ServiceContext = Depends(get_context),
) -> ItemTypeModel:
    """Create an item type."""
    entity = await ctx.Services.ItemService.Create(
        ctx,
        ItemTypeModel(name=payload.name, parent_id=payload.parent_id),
    )
    await ctx.loaders.session.commit()
    return entity


@router.get("/itemtypes", response_model=list[ItemTypeRead])
async def list_item_types(
    limit: int = Query(default=100, ge=1, le=1000),
    offset: int = Query(default=0, ge=0),
    ctx: ServiceContext = Depends(get_context),
) -> list[ItemTypeModel]:
    """List item types."""
    statement = select(ItemTypeModel).order_by(ItemTypeModel.name).limit(limit).offset(offset)
    return list((await ctx.loaders.session.execute(statement)).scalars())


@router.get("/itemtypes/{type_id}", response_model=ItemTypeRead)
async def get_item_type(
    type_id: uuid.UUID,
    ctx: ServiceContext = Depends(get_context),
) -> ItemTypeModel:
    """Read one item type."""
    entity = await ctx.loaders.session.get(ItemTypeModel, type_id)
    if entity is None:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="item type not found")
    return entity


@router.get("/itemtypes/{type_id}/subtypes", response_model=list[ItemTypeRead])
async def list_subtypes(
    type_id: uuid.UUID,
    ctx: ServiceContext = Depends(get_context),
) -> list[ItemTypeModel]:
    """Direct subtypes of a type."""
    return await ctx.Services.ItemService.Subtypes(ctx, type_id)


@router.get("/itemtypes/{type_id}/items", response_model=list[ItemRead])
async def list_items_of_type(
    type_id: uuid.UUID,
    ctx: ServiceContext = Depends(get_context),
) -> list[ItemModel]:
    """Items of a type."""
    return await ctx.Services.ItemService.ItemsOfType(ctx, type_id)


@admin.post("/items", response_model=ItemRead, status_code=status.HTTP_201_CREATED)
async def create_item(
    payload: ItemCreate,
    ctx: ServiceContext = Depends(get_context),
) -> ItemModel:
    """Create an item.

    ``id`` may be supplied so an item can mirror a record of another
    application and keep that record's identity.
    """
    entity = await ctx.Services.ItemService.Create(
        ctx,
        ItemModel(id=payload.id, type_id=payload.type_id, parent_id=payload.parent_id),
    )
    await ctx.loaders.session.commit()
    return entity


@router.get("/items/{item_id}", response_model=ItemRead)
async def get_item(
    item_id: uuid.UUID,
    ctx: ServiceContext = Depends(get_context),
) -> ItemModel:
    """Read one item."""
    entity = await ctx.loaders.session.get(ItemModel, item_id)
    if entity is None:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="item not found")
    return entity


@router.get("/items/{item_id}/children", response_model=list[ItemRead])
async def list_children(
    item_id: uuid.UUID,
    ctx: ServiceContext = Depends(get_context),
) -> list[ItemModel]:
    """Direct children of an item."""
    return await ctx.Services.ItemService.Children(ctx, item_id)


@admin.post("/links", response_model=LinkRead, status_code=status.HTTP_201_CREATED)
async def create_link(
    payload: LinkCreate,
    ctx: ServiceContext = Depends(get_context),
) -> LinkModel:
    """Create a container / content link."""
    entity = await ctx.Services.ItemService.Create(
        ctx,
        LinkModel(
            item_id=payload.item_id,
            container_id=payload.container_id,
            startdate=payload.startdate,
            enddate=payload.enddate,
        ),
    )
    await ctx.loaders.session.commit()
    return entity


@router.get("/containers/{container_id}/members", response_model=list[LinkRead])
async def list_members(
    container_id: uuid.UUID,
    valid_only: bool = Query(default=False, description="Return only links valid now"),
    ctx: ServiceContext = Depends(get_context),
) -> list[LinkModel]:
    """Members of a container."""
    if valid_only:
        return await ctx.Services.ItemService.ValidMembersOf(ctx, container_id)
    return await ctx.Services.ItemService.MembersOf(ctx, container_id)


@router.get("/items/{item_id}/containers", response_model=list[LinkRead])
async def list_containers(
    item_id: uuid.UUID,
    ctx: ServiceContext = Depends(get_context),
) -> list[LinkModel]:
    """Containers an item belongs to."""
    return await ctx.Services.ItemService.ContainersOf(ctx, item_id)

@admin.post("/items/{item_id}/move", response_model=ItemRead)
async def move_item(
    item_id: uuid.UUID,
    payload: MoveItemRequest,
    ctx: ServiceContext = Depends(get_context),
) -> ItemModel:
    """Move an item under another parent and rewrite the paths below it.

    Cycles are refused: an item cannot become its own parent, nor be moved under
    its own descendant. The whole operation runs in one transaction.
    """
    entity = await ctx.Services.ItemService.Move(ctx, item_id, payload.new_parent_id)
    await ctx.loaders.session.commit()
    return entity


@admin.delete("/items/{item_id}", status_code=status.HTTP_204_NO_CONTENT, response_class=Response)
async def delete_item(
    item_id: uuid.UUID,
    ctx: ServiceContext = Depends(get_context),
) -> Response:
    """Delete an item.

    Refused when the item still has children, roles or links, so a delete never
    silently orphans authorization data.
    """
    await ctx.Services.ItemService.DeleteSafely(ctx, item_id)
    await ctx.loaders.session.commit()
    return Response(status_code=status.HTTP_204_NO_CONTENT)


@admin.patch("/links/{link_id}", response_model=LinkRead)
async def set_link_validity(
    link_id: uuid.UUID,
    payload: LinkValidityRequest,
    ctx: ServiceContext = Depends(get_context),
) -> LinkModel:
    """Change the validity window of a link.

    Roles are independent of links: ending a link removes the path, it does not
    touch any role.
    """
    entity = await ctx.Services.ItemService.SetLinkValidity(
        ctx, link_id, payload.startdate, payload.enddate
    )
    await ctx.loaders.session.commit()
    return entity


@admin.delete("/links/{link_id}", status_code=status.HTTP_204_NO_CONTENT, response_class=Response)
async def delete_link(
    link_id: uuid.UUID,
    ctx: ServiceContext = Depends(get_context),
) -> Response:
    """Delete a link."""
    await ctx.Services.ItemService.DeleteLink(ctx, link_id)
    await ctx.loaders.session.commit()
    return Response(status_code=status.HTTP_204_NO_CONTENT)