"""Roles, role types, operations and permissions."""

from __future__ import annotations

import uuid

from fastapi import APIRouter, Depends, HTTPException, Query, Response, status
from sqlalchemy import select

from src.ApiDefinitions.dependencies import get_context
from src.ApiDefinitions.security import admin_router
from src.ApiDefinitions.schemas import (
    AuthorizeRequest,
    AuthorizeResponse,
    GrantRead,
    EffectivePermissionRead,
    ExplainRead,
    ItemsOfSubjectPageRead,
    ItemsOfSubjectRead,
    ItemGrantRead,
    LookupItemsRead,
    LookupSubjectsRead,
    OperationsRead,
    PageMeta,
    SubjectsOnItemPageRead,
    PairsAuthorizeRequest,
    PairsAuthorizeResponse,
    PermissionDecisionRead,
    SubjectGrantRead,
    SubjectsOnItemRead,
    OperationAssign,
    OperationCreate,
    OperationRead,
    PermissionsRead,
    RoleCreate,
    RoleRead,
    RoleTypeCreate,
    RoleTypeRead,
    RoleValidityRequest,
)
from src.DBDefinitions import OperationModel, RoleModel, RoleTypeModel
from src.ServiceDefinitions import ServiceContext, ServiceExceptionWithCode
from src.ServiceDefinitions.Domain_Core.RBACService import PermissionQuery, PermissionScope

router = APIRouter(tags=["rbac"])

# Write endpoints live under /admin and are guarded by the admin key.
admin = admin_router()


@admin.post("/roletypes", response_model=RoleTypeRead, status_code=status.HTTP_201_CREATED)
async def create_role_type(
    payload: RoleTypeCreate,
    ctx: ServiceContext = Depends(get_context),
) -> RoleTypeModel:
    """Create a role type."""
    entity = await ctx.Services.RBACService.CreateRoleType(
        ctx,
        RoleTypeModel(id=payload.id, name=payload.name, parent_id=payload.parent_id),
    )
    await ctx.loaders.session.commit()
    return entity


@router.get("/roletypes", response_model=list[RoleTypeRead])
async def list_role_types(ctx: ServiceContext = Depends(get_context)) -> list[RoleTypeModel]:
    """List role types."""
    statement = select(RoleTypeModel).order_by(RoleTypeModel.name)
    return list((await ctx.loaders.session.execute(statement)).scalars())


@admin.post("/operations", response_model=OperationRead, status_code=status.HTTP_201_CREATED)
async def create_operation(
    payload: OperationCreate,
    ctx: ServiceContext = Depends(get_context),
) -> OperationModel:
    """Create an operation. The name is unique."""
    # The service error is left to the application handler, which maps the code
    # to the right HTTP status. Catching it here would lose the code.
    entity = await ctx.Services.RBACService.CreateOperation(
        ctx, payload.name, payload.description
    )
    await ctx.loaders.session.commit()
    return entity


@router.get("/operations", response_model=list[OperationRead])
async def list_operations(ctx: ServiceContext = Depends(get_context)) -> list[OperationModel]:
    """List operations."""
    return await ctx.Services.RBACService.AllOperations(ctx)


@router.get("/operations/{name}", response_model=OperationRead)
async def get_operation(
    name: str,
    ctx: ServiceContext = Depends(get_context),
) -> OperationModel:
    """Read one operation by name."""
    entity = await ctx.Services.RBACService.OperationByName(ctx, name)
    if entity is None:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="operation not found")
    return entity


@admin.post(
    "/roletypes/{role_type_id}/operations",
    response_model=list[str],
    status_code=status.HTTP_201_CREATED,
)
async def assign_operation(
    role_type_id: uuid.UUID,
    payload: OperationAssign,
    ctx: ServiceContext = Depends(get_context),
) -> list[str]:
    """Grant an operation to a role type."""
    await ctx.Services.RBACService.AssignOperation(ctx, role_type_id, payload.operation_name)
    await ctx.loaders.session.commit()
    return await ctx.Services.RBACService.OperationNamesOf(ctx, role_type_id)


@router.get("/roletypes/{role_type_id}/operations", response_model=list[str])
async def list_operations_of_role_type(
    role_type_id: uuid.UUID,
    ctx: ServiceContext = Depends(get_context),
) -> list[str]:
    """Operations granted to a role type."""
    return await ctx.Services.RBACService.OperationNamesOf(ctx, role_type_id)


@admin.delete(
    "/roletypes/{role_type_id}/operations/{operation_name}",
    status_code=status.HTTP_204_NO_CONTENT,
    response_class=Response,
)
async def unassign_operation(
    role_type_id: uuid.UUID,
    operation_name: str,
    ctx: ServiceContext = Depends(get_context),
) -> Response:
    """Remove an operation from a role type."""
    await ctx.Services.RBACService.UnassignOperation(ctx, role_type_id, operation_name)
    await ctx.loaders.session.commit()
    return Response(status_code=status.HTTP_204_NO_CONTENT)


@admin.post("/roles", response_model=RoleRead, status_code=status.HTTP_201_CREATED)
async def create_role(
    payload: RoleCreate,
    ctx: ServiceContext = Depends(get_context),
) -> RoleModel:
    """Create a role."""
    entity = await ctx.Services.RBACService.CreateRole(
        ctx,
        RoleModel(
            item_id=payload.item_id,
            roletype_id=payload.roletype_id,
            subject_id=payload.subject_id,
            deputy=payload.deputy,
            startdate=payload.startdate,
            enddate=payload.enddate,
        ),
    )
    await ctx.loaders.session.commit()
    return entity


@router.get("/items/{item_id}/roles", response_model=list[RoleRead])
async def list_roles_on_item(
    item_id: uuid.UUID,
    ctx: ServiceContext = Depends(get_context),
) -> list[RoleModel]:
    """Roles declared on an item."""
    return await ctx.Services.RBACService.RolesOnItem(ctx, item_id)


@router.get("/subjects/{subject_id}/roles", response_model=list[RoleRead])
async def list_roles_of_subject(
    subject_id: uuid.UUID,
    ctx: ServiceContext = Depends(get_context),
) -> list[RoleModel]:
    """Roles held by a subject."""
    return await ctx.Services.RBACService.RolesOfSubject(ctx, subject_id)


@router.get("/items/{item_id}/operations", response_model=PermissionsRead)
async def list_operations_on_item(
    item_id: uuid.UUID,
    scope: PermissionScope = Query(default=PermissionScope.DIRECT),
    ctx: ServiceContext = Depends(get_context),
) -> PermissionsRead:
    """Operations granted on an item, with the roles behind each of them.

    This is a search over the permission set: it answers "what is granted on
    this item", not "what may one subject do". Use ``/authorize`` for a decision
    about a concrete subject.
    """
    grants = await ctx.Services.RBACService.OperationsForItem(ctx, item_id)
    return PermissionsRead(
        item_id=item_id,
        operations=[grant.operation for grant in grants],
        grants=[
            GrantRead(
                operation=grant.operation,
                role_ids=list(grant.role_ids),
                roletype_ids=list(grant.roletype_ids),
                subject_ids=list(grant.subject_ids),
                item_ids=list(grant.item_ids),
            )
            for grant in grants
        ],
    )


@router.get("/items/{item_id}/operations/{operation_name}", response_model=bool)
async def is_granted(
    item_id: uuid.UUID,
    operation_name: str,
    scope: PermissionScope = Query(
        default=PermissionScope.DIRECT,
        description="direct: only this item; ancestors: item and its parents; containers: plus containers",
    ),
    ctx: ServiceContext = Depends(get_context),
) -> bool:
    """Whether an operation is granted on an item at the given scope.

    A search, not a decision: it answers "granted to anyone". Use
    ``POST /authorize`` when the question is about one concrete subject.
    """
    return await ctx.Services.RBACService.IsGranted(ctx, item_id, operation_name, scope)


@router.get(
    "/items/{item_id}/subjects/{subject_id}/operations",
    response_model=OperationsRead,
)
async def list_operations_for_subject_on_item(
    item_id: uuid.UUID,
    subject_id: uuid.UUID,
    scope: PermissionScope = Query(default=PermissionScope.DIRECT),
    ctx: ServiceContext = Depends(get_context),
) -> OperationsRead:
    """Operations a subject may perform on an item.

    The orientation is ``subject -> operation -> item``: the subject is the
    actor, the item is the object acted upon.
    """
    operations = await ctx.Services.RBACService.OperationsForSubjectOnItem(
        ctx, item_id, subject_id, scope
    )
    return OperationsRead(
        item_id=item_id,
        subject_id=subject_id,
        scope=scope.value,
        operations=sorted(operations),
    )

# ------------------------------------------------- external authorization


def _to_scope(value: str) -> PermissionScope:
    """Translate the wire value into a scope, rejecting unknown ones."""
    try:
        return PermissionScope(value)
    except ValueError as error:
        raise HTTPException(
            status_code=422,
            detail=f"unknown scope '{value}', use direct, ancestors or containers",
        ) from error


@router.post("/authorize", response_model=AuthorizeResponse)
async def authorize(
    payload: AuthorizeRequest,
    ctx: ServiceContext = Depends(get_context),
) -> AuthorizeResponse:
    """Decide an operation for one or many items in a single round trip.

    This is the entry point for external applications. A list of items is
    decided with one query instead of one request per item; on 50 items the
    batch is roughly 14 times faster than 50 separate checks.

    ``explain=true`` adds the roles that produced each positive decision.
    """
    result = await ctx.Services.RBACService.AuthorizeMany(
        ctx,
        payload.item_ids,
        payload.operation,
        scope=_to_scope(payload.scope),
        subject_id=payload.subject_id,
        explain=payload.explain,
    )
    return AuthorizeResponse(
        operation=result.operation,
        scope=result.scope.value,
        allowed=result.allowed,
        denied=result.denied,
        grants=[
            GrantRead(
                operation=grant.operation,
                role_ids=list(grant.role_ids),
                roletype_ids=list(grant.roletype_ids),
                subject_ids=list(grant.subject_ids),
                item_ids=list(grant.item_ids),
            )
            for grant in result.grants
        ],
    )

@router.post("/items/{item_id}/authorize", response_model=PairsAuthorizeResponse)
async def authorize_pairs(
    item_id: uuid.UUID,
    payload: PairsAuthorizeRequest,
    ctx: ServiceContext = Depends(get_context),
) -> PairsAuthorizeResponse:
    """Decide many subject/operation pairs on one item in a single round trip.

    This is the shape an application needs when it renders one record and asks
    several questions about it: "may A read it, may B approve it?". All pairs
    are answered with one query, so the cost does not grow with the number of
    pairs.

    ``explain=true`` adds the roles behind each positive decision.
    """
    result = await ctx.Services.RBACService.AuthorizePairs(
        ctx,
        item_id,
        [
            PermissionQuery(subject_id=query.subject_id, operation=query.operation)
            for query in payload.queries
        ],
        scope=_to_scope(payload.scope),
        explain=payload.explain,
    )
    return PairsAuthorizeResponse(
        item_id=item_id,
        scope=result.scope.value,
        decisions=[
            PermissionDecisionRead(
                subject_id=decision.subject_id,
                operation=decision.operation,
                allowed=decision.allowed,
                grants=[
                    GrantRead(
                        operation=grant.operation,
                        role_ids=list(grant.role_ids),
                        roletype_ids=list(grant.roletype_ids),
                        subject_ids=list(grant.subject_ids),
                        item_ids=list(grant.item_ids),
                    )
                    for grant in decision.grants
                ],
            )
            for decision in result.decisions
        ],
    )

# ------------------------------------------------- three directions of a query


@router.get("/items/{item_id}/subjects", response_model=SubjectsOnItemRead)
async def list_subjects_on_item(
    item_id: uuid.UUID,
    subject_type_id: uuid.UUID | None = Query(
        default=None,
        description="Only subjects of this item type, for example only users",
    ),
    scope: PermissionScope = Query(default=PermissionScope.DIRECT),
    ctx: ServiceContext = Depends(get_context),
) -> SubjectsOnItemRead:
    """Subjects that hold a role on an item, with the operations granted.

    Answers "who may do something with this item?".
    """
    grants = await ctx.Services.RBACService.SubjectsOnItem(
        ctx, item_id, subject_type_id=subject_type_id, scope=scope
    )
    return SubjectsOnItemRead(
        item_id=item_id,
        scope=scope.value,
        subjects=[
            SubjectGrantRead(
                subject_id=grant.subject_id,
                operations=list(grant.operations),
            )
            for grant in grants
        ],
    )


@router.get("/subjects/{subject_id}/items", response_model=ItemsOfSubjectRead)
async def list_items_of_subject(
    subject_id: uuid.UUID,
    item_type_id: uuid.UUID | None = Query(
        default=None,
        description="Only items of this type",
    ),
    scope: PermissionScope = Query(default=PermissionScope.DIRECT),
    ctx: ServiceContext = Depends(get_context),
) -> ItemsOfSubjectRead:
    """Items a subject holds a role on, with the operations granted.

    Answers "what may this subject do, and where?". With ``scope=ancestors``
    the result also contains the descendants of every item the subject has a
    role on, because a role on a parent grants on its children.
    """
    grants = await ctx.Services.RBACService.ItemsOfSubject(
        ctx, subject_id, item_type_id=item_type_id, scope=scope
    )
    return ItemsOfSubjectRead(
        subject_id=subject_id,
        scope=scope.value,
        items=[
            ItemGrantRead(item_id=grant.item_id, operations=list(grant.operations))
            for grant in grants
        ],
    )



# ------------------------------------------------------------- lookups


@router.get("/lookup/items", response_model=LookupItemsRead)
async def lookup_items(
    subject_id: uuid.UUID,
    operation: str,
    item_type_id: uuid.UUID | None = Query(default=None),
    scope: PermissionScope = Query(default=PermissionScope.DIRECT),
    ctx: ServiceContext = Depends(get_context),
) -> LookupItemsRead:
    """Identifiers of items on which a subject may do an operation.

    Meant for building authorization filters in external systems: identifiers
    only, never the other operations.
    """
    item_ids = await ctx.Services.RBACService.LookupItems(
        ctx, subject_id, operation, item_type_id=item_type_id, scope=scope
    )
    return LookupItemsRead(
        subject_id=subject_id,
        operation=operation,
        scope=scope.value,
        item_ids=sorted(item_ids, key=str),
    )


@router.get("/lookup/subjects", response_model=LookupSubjectsRead)
async def lookup_subjects(
    item_id: uuid.UUID,
    operation: str,
    subject_type_id: uuid.UUID | None = Query(default=None),
    scope: PermissionScope = Query(default=PermissionScope.DIRECT),
    ctx: ServiceContext = Depends(get_context),
) -> LookupSubjectsRead:
    """Identifiers of subjects that may do an operation on an item.

    Meant for finding approvers, delegates or authorized agents.
    """
    subject_ids = await ctx.Services.RBACService.LookupSubjects(
        ctx, item_id, operation, subject_type_id=subject_type_id, scope=scope
    )
    return LookupSubjectsRead(
        item_id=item_id,
        operation=operation,
        scope=scope.value,
        subject_ids=sorted(subject_ids, key=str),
    )


# ---------------------------------------------------------- pagination


@router.get("/subjects/{subject_id}/items/page", response_model=ItemsOfSubjectPageRead)
async def page_items_of_subject(
    subject_id: uuid.UUID,
    item_type_id: uuid.UUID | None = Query(default=None),
    scope: PermissionScope = Query(default=PermissionScope.DIRECT),
    operation: list[str] | None = Query(default=None),
    limit: int = Query(default=100, ge=1, le=1000),
    offset: int = Query(default=0, ge=0),
    ctx: ServiceContext = Depends(get_context),
) -> ItemsOfSubjectPageRead:
    """Paged items of a subject, ordered by item identifier.

    All authorization filters and de-duplication run before paging, so a page
    never disagrees with the full result.
    """
    page = await ctx.Services.RBACService.ItemsOfSubjectPage(
        ctx,
        subject_id,
        item_type_id=item_type_id,
        scope=scope,
        operation_names=operation,
        limit=limit,
        offset=offset,
    )
    return ItemsOfSubjectPageRead(
        subject_id=subject_id,
        scope=scope.value,
        page=PageMeta(total=page.total, limit=page.limit, offset=page.offset),
        items=[
            ItemGrantRead(item_id=grant.item_id, operations=list(grant.operations))
            for grant in page.items
        ],
    )


@router.get("/items/{item_id}/subjects/page", response_model=SubjectsOnItemPageRead)
async def page_subjects_on_item(
    item_id: uuid.UUID,
    subject_type_id: uuid.UUID | None = Query(default=None),
    scope: PermissionScope = Query(default=PermissionScope.DIRECT),
    operation: list[str] | None = Query(default=None),
    limit: int = Query(default=100, ge=1, le=1000),
    offset: int = Query(default=0, ge=0),
    ctx: ServiceContext = Depends(get_context),
) -> SubjectsOnItemPageRead:
    """Paged subjects of an item, ordered by subject identifier."""
    page = await ctx.Services.RBACService.SubjectsOnItemPage(
        ctx,
        item_id,
        subject_type_id=subject_type_id,
        scope=scope,
        operation_names=operation,
        limit=limit,
        offset=offset,
    )
    return SubjectsOnItemPageRead(
        item_id=item_id,
        scope=scope.value,
        page=PageMeta(total=page.total, limit=page.limit, offset=page.offset),
        subjects=[
            SubjectGrantRead(subject_id=grant.subject_id, operations=list(grant.operations))
            for grant in page.items
        ],
    )


# ------------------------------------------------------------- explain


@router.get(
    "/items/{item_id}/subjects/{subject_id}/explain",
    response_model=ExplainRead,
)
async def explain_permission(
    item_id: uuid.UUID,
    subject_id: uuid.UUID,
    operation: str,
    scope: PermissionScope = Query(default=PermissionScope.DIRECT),
    ctx: ServiceContext = Depends(get_context),
) -> ExplainRead:
    """Every path that grants an operation to a subject on an item.

    One record per source role, so a permission derived from several roles or
    containers is visible in full. The decision itself is not affected.
    """
    paths = await ctx.Services.RBACService.Explain(
        ctx, subject_id, item_id, operation, scope
    )
    return ExplainRead(
        subject_id=subject_id,
        item_id=item_id,
        operation=operation,
        scope=scope.value,
        paths=[
            EffectivePermissionRead(
                subject_id=path.subject_id,
                item_id=path.item_id,
                operation_name=path.operation_name,
                role_id=path.role_id,
                roletype_id=path.roletype_id,
                granted_on_item_id=path.granted_on_item_id,
                path=path.path.value,
            )
            for path in paths
        ],
    )

@admin.delete("/roles/{role_id}", status_code=status.HTTP_204_NO_CONTENT, response_class=Response)
async def revoke_role(
    role_id: uuid.UUID,
    ctx: ServiceContext = Depends(get_context),
) -> Response:
    """Delete one role.

    A permission granted by another valid role survives, because the permission
    set is derived from all roles, not from one of them.
    """
    await ctx.Services.RBACService.RevokeRole(ctx, role_id)
    await ctx.loaders.session.commit()
    return Response(status_code=status.HTTP_204_NO_CONTENT)


@admin.patch("/roles/{role_id}", response_model=RoleRead)
async def set_role_validity(
    role_id: uuid.UUID,
    payload: RoleValidityRequest,
    ctx: ServiceContext = Depends(get_context),
) -> RoleModel:
    """Change the validity window of a role."""
    entity = await ctx.Services.RBACService.SetRoleValidity(
        ctx, role_id, payload.startdate, payload.enddate
    )
    await ctx.loaders.session.commit()
    return entity