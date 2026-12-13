//! HTTP transport.
//!
//! A thin layer: every rule lives in `services`. The paths, the payloads and the
//! status codes match `contract/openapi.json`, so a client written against the
//! Python implementation works here unchanged.
//!
//! Handlers are named functions, not closures, so a rule cannot hide in an
//! anonymous block and the service layer stays the only place that knows about
//! the domain.

use axum::extract::{Path, Query, State};
use axum::http::StatusCode;
use axum::response::{IntoResponse, Response};
use axum::routing::{delete, get, patch, post};
use axum::{Json, Router};
use serde::Deserialize;
use uuid::Uuid;

use crate::domain::{PermissionQuery, PermissionScope, ServiceError, ServiceResult};
use crate::filters::AdminKey;
use crate::AppState;

mod contracts;
mod error;

pub use contracts::*;

/// Build the router.
pub fn router() -> Router<AppState> {
    Router::new()
        // ------------------------------------------------------------- health
        .route("/health", get(health))
        // -------------------------------------------------------------- items
        .route("/items/{item_id}", get(get_item))
        .route("/items/{item_id}/children", get(get_children))
        .route("/itemtypes", get(list_item_types))
        .route("/itemtypes/{type_id}", get(get_item_type))
        .route("/itemtypes/{type_id}/subtypes", get(get_subtypes))
        .route("/itemtypes/{type_id}/items", get(get_items_of_type))
        .route("/containers/{container_id}/members", get(get_members))
        .route("/items/{item_id}/containers", get(get_containers))
        // --------------------------------------------------------------- rbac
        .route("/roletypes", get(list_role_types))
        .route(
            "/roletypes/{role_type_id}/operations",
            get(list_operations_of_role_type),
        )
        .route("/operations", get(list_operations))
        .route("/operations/{name}", get(get_operation))
        .route("/items/{item_id}/roles", get(list_roles_on_item))
        .route("/subjects/{subject_id}/roles", get(list_roles_of_subject))
        .route("/items/{item_id}/operations", get(list_operations_on_item))
        .route(
            "/items/{item_id}/operations/{operation_name}",
            get(is_granted),
        )
        .route(
            "/items/{item_id}/subjects/{subject_id}/operations",
            get(list_operations_for_subject_on_item),
        )
        // ------------------------------------------------------ authorization
        .route("/authorize", post(authorize))
        .route("/items/{item_id}/authorize", post(authorize_pairs))
        .route("/items/{item_id}/subjects", get(list_subjects_on_item))
        .route("/subjects/{subject_id}/items", get(list_items_of_subject))
        .route(
            "/items/{item_id}/subjects/{subject_id}/explain",
            get(explain),
        )
        .route("/lookup/items", get(lookup_items))
        .route("/lookup/subjects", get(lookup_subjects))
        .route(
            "/subjects/{subject_id}/items/page",
            get(page_items_of_subject),
        )
        .route("/items/{item_id}/subjects/page", get(page_subjects_on_item))
        // -------------------------------------------------------------- admin
        .route("/admin/itemtypes", post(create_item_type))
        .route("/admin/items", post(create_item))
        .route("/admin/items/{item_id}/move", post(move_item))
        .route("/admin/items/{item_id}", delete(delete_item))
        .route("/admin/links", post(create_link))
        .route("/admin/links/{link_id}", patch(set_link_validity))
        .route("/admin/links/{link_id}", delete(delete_link))
        .route("/admin/roletypes", post(create_role_type))
        .route("/admin/operations", post(create_operation))
        .route(
            "/admin/roletypes/{role_type_id}/operations",
            post(assign_operation),
        )
        .route(
            "/admin/roletypes/{role_type_id}/operations/{operation_name}",
            delete(unassign_operation),
        )
        .route("/admin/roles", post(create_role))
        .route("/admin/roles/{role_id}", delete(revoke_role))
        .route("/admin/roles/{role_id}", patch(set_role_validity))
}

// --------------------------------------------------------------------- health

async fn health(State(state): State<AppState>) -> Response {
    // The database is actually queried, not just inspected: a container that is
    // running but cannot reach PostgreSQL must not report healthy, or an
    // orchestrator would keep routing traffic to it.
    if state.database.is_healthy().await {
        Json(HealthReadResponse {
            status: "ok".to_string(),
            database: true,
        })
        .into_response()
    } else {
        (
            StatusCode::SERVICE_UNAVAILABLE,
            Json(HealthReadResponse {
                status: "unavailable".to_string(),
                database: false,
            }),
        )
            .into_response()
    }
}

// ---------------------------------------------------------------------- items

async fn get_item(
    State(state): State<AppState>,
    Path(item_id): Path<Uuid>,
) -> ServiceResult<Response> {
    match state.items.get_item(item_id).await? {
        Some(item) => Ok(Json(to_item_read(item)).into_response()),
        None => Ok(not_found("item not found")),
    }
}

async fn get_children(
    State(state): State<AppState>,
    Path(item_id): Path<Uuid>,
) -> ServiceResult<Response> {
    let children = state.items.children(item_id).await?;
    Ok(Json(
        children.into_iter().map(to_item_read).collect::<Vec<_>>(),
    )
    .into_response())
}

async fn list_item_types(State(state): State<AppState>) -> ServiceResult<Response> {
    let types = state.item_types.all().await?;
    Ok(Json(
        types.into_iter().map(to_item_type_read).collect::<Vec<_>>(),
    )
    .into_response())
}

async fn get_item_type(
    State(state): State<AppState>,
    Path(type_id): Path<Uuid>,
) -> ServiceResult<Response> {
    match state.item_types.get(type_id).await? {
        Some(item_type) => Ok(Json(to_item_type_read(item_type)).into_response()),
        None => Ok(not_found("item type not found")),
    }
}

async fn get_subtypes(
    State(state): State<AppState>,
    Path(type_id): Path<Uuid>,
) -> ServiceResult<Response> {
    let subtypes = state.item_types.subtypes(type_id).await?;
    Ok(Json(
        subtypes
            .into_iter()
            .map(to_item_type_read)
            .collect::<Vec<_>>(),
    )
    .into_response())
}

async fn get_items_of_type(
    State(state): State<AppState>,
    Path(type_id): Path<Uuid>,
) -> ServiceResult<Response> {
    let items = state.item_types.items_of_type(type_id).await?;
    Ok(Json(items.into_iter().map(to_item_read).collect::<Vec<_>>()).into_response())
}

#[derive(Debug, Deserialize)]
struct MembersQuery {
    #[serde(default)]
    valid_only: Option<bool>,
}

async fn get_members(
    State(state): State<AppState>,
    Path(container_id): Path<Uuid>,
    Query(query): Query<MembersQuery>,
) -> ServiceResult<Response> {
    let links = state
        .links
        .members_of(container_id, query.valid_only.unwrap_or(false))
        .await?;
    Ok(Json(links.into_iter().map(to_link_read).collect::<Vec<_>>()).into_response())
}

async fn get_containers(
    State(state): State<AppState>,
    Path(item_id): Path<Uuid>,
) -> ServiceResult<Response> {
    let links = state.links.containers_of(item_id, false).await?;
    Ok(Json(links.into_iter().map(to_link_read).collect::<Vec<_>>()).into_response())
}

// ----------------------------------------------------------------------- rbac

async fn list_role_types(State(state): State<AppState>) -> ServiceResult<Response> {
    let role_types = state.rbac.all_role_types().await?;
    Ok(Json(
        role_types
            .into_iter()
            .map(|row| RoleTypeReadResponse {
                id: row.id,
                name: row.name.unwrap_or_default(),
                parent_id: row.parent_id,
            })
            .collect::<Vec<_>>(),
    )
    .into_response())
}

async fn list_operations_of_role_type(
    State(state): State<AppState>,
    Path(role_type_id): Path<Uuid>,
) -> ServiceResult<Response> {
    Ok(Json(state.rbac.operation_names_of(role_type_id).await?).into_response())
}

async fn list_operations(State(state): State<AppState>) -> ServiceResult<Response> {
    let operations = state.rbac.all_operations().await?;
    Ok(Json(
        operations
            .into_iter()
            .map(|row| OperationReadResponse {
                name: row.name,
                description: row.description,
            })
            .collect::<Vec<_>>(),
    )
    .into_response())
}

async fn get_operation(
    State(state): State<AppState>,
    Path(name): Path<String>,
) -> ServiceResult<Response> {
    match state.rbac.operation_by_name(&name).await? {
        Some(operation) => Ok(Json(OperationReadResponse {
            name: operation.name,
            description: operation.description,
        })
        .into_response()),
        None => Ok(not_found("operation not found")),
    }
}

async fn list_roles_on_item(
    State(state): State<AppState>,
    Path(item_id): Path<Uuid>,
) -> ServiceResult<Response> {
    let roles = state.rbac.roles_on_item(item_id).await?;
    Ok(Json(roles.into_iter().map(to_role_read).collect::<Vec<_>>()).into_response())
}

async fn list_roles_of_subject(
    State(state): State<AppState>,
    Path(subject_id): Path<Uuid>,
) -> ServiceResult<Response> {
    let roles = state.rbac.roles_of_subject(subject_id).await?;
    Ok(Json(roles.into_iter().map(to_role_read).collect::<Vec<_>>()).into_response())
}

async fn list_operations_on_item(
    State(state): State<AppState>,
    Path(item_id): Path<Uuid>,
) -> ServiceResult<Response> {
    let grants = state.rbac.operations_for_item(item_id).await?;
    Ok(Json(PermissionsReadResponse {
        item_id,
        operations: grants.iter().map(|grant| grant.operation.clone()).collect(),
        grants: grants.into_iter().map(to_grant_read).collect(),
    })
    .into_response())
}

#[derive(Debug, Deserialize)]
struct ScopeQuery {
    scope: Option<String>,
}

async fn is_granted(
    State(state): State<AppState>,
    Path((item_id, operation_name)): Path<(Uuid, String)>,
    Query(query): Query<ScopeQuery>,
) -> ServiceResult<Response> {
    let scope = parse_scope(query.scope.as_deref())?;
    let granted = state
        .rbac
        .is_granted(item_id, &operation_name, scope, None)
        .await?;
    Ok(Json(granted).into_response())
}

async fn list_operations_for_subject_on_item(
    State(state): State<AppState>,
    Path((item_id, subject_id)): Path<(Uuid, Uuid)>,
    Query(query): Query<ScopeQuery>,
) -> ServiceResult<Response> {
    let scope = parse_scope(query.scope.as_deref())?;
    let operations = state
        .rbac
        .operations_for_subject_on_item(item_id, subject_id, scope)
        .await?;

    let mut operations: Vec<String> = operations.into_iter().collect();
    operations.sort();

    Ok(Json(OperationsRead {
        item_id,
        subject_id,
        scope: scope.as_wire().to_string(),
        operations,
    })
    .into_response())
}

// ---------------------------------------------------------------- authorization

async fn authorize(
    State(state): State<AppState>,
    Json(request): Json<AuthorizeRequest>,
) -> ServiceResult<Response> {
    let scope = parse_scope(Some(&request.scope))?;

    if request.item_ids.is_empty() || request.item_ids.len() > MAX_BATCH_SIZE {
        return Ok(batch_size_error("item_ids", MAX_BATCH_SIZE));
    }

    let result = state
        .rbac
        .authorize_many(
            &request.item_ids,
            &request.operation,
            scope,
            Some(request.subject_id),
            request.explain,
        )
        .await?;

    Ok(Json(AuthorizeResponse {
        operation: result.operation,
        scope: result.scope.as_wire().to_string(),
        allowed: result.allowed,
        denied: result.denied,
        grants: result.grants.into_iter().map(to_grant_read).collect(),
    })
    .into_response())
}

async fn authorize_pairs(
    State(state): State<AppState>,
    Path(item_id): Path<Uuid>,
    Json(request): Json<PairsAuthorizeRequest>,
) -> ServiceResult<Response> {
    let scope = parse_scope(Some(&request.scope))?;

    if request.queries.is_empty() || request.queries.len() > MAX_BATCH_SIZE {
        return Ok(batch_size_error("queries", MAX_BATCH_SIZE));
    }

    let queries: Vec<PermissionQuery> = request
        .queries
        .into_iter()
        .map(|query| PermissionQuery {
            subject_id: query.subject_id,
            operation: query.operation,
        })
        .collect();

    let result = state
        .rbac
        .authorize_pairs(item_id, &queries, scope, request.explain)
        .await?;

    Ok(Json(PairsAuthorizeResponse {
        item_id,
        scope: result.scope.as_wire().to_string(),
        decisions: result
            .decisions
            .into_iter()
            .map(|decision| PermissionDecisionRead {
                subject_id: decision.subject_id,
                operation: decision.operation,
                allowed: decision.allowed,
                grants: decision.grants.into_iter().map(to_grant_read).collect(),
            })
            .collect(),
    })
    .into_response())
}

#[derive(Debug, Deserialize)]
struct SubjectTypeQuery {
    subject_type_id: Option<Uuid>,
    scope: Option<String>,
}

async fn list_subjects_on_item(
    State(state): State<AppState>,
    Path(item_id): Path<Uuid>,
    Query(query): Query<SubjectTypeQuery>,
) -> ServiceResult<Response> {
    let scope = parse_scope(query.scope.as_deref())?;
    let grants = state
        .rbac
        .subjects_on_item(item_id, query.subject_type_id, scope, None)
        .await?;

    Ok(Json(SubjectsOnItemRead {
        item_id,
        scope: scope.as_wire().to_string(),
        subjects: grants
            .into_iter()
            .map(|grant| SubjectGrantRead {
                subject_id: grant.subject_id,
                operations: grant.operations,
            })
            .collect(),
    })
    .into_response())
}

#[derive(Debug, Deserialize)]
struct ItemTypeQuery {
    item_type_id: Option<Uuid>,
    scope: Option<String>,
}

async fn list_items_of_subject(
    State(state): State<AppState>,
    Path(subject_id): Path<Uuid>,
    Query(query): Query<ItemTypeQuery>,
) -> ServiceResult<Response> {
    let scope = parse_scope(query.scope.as_deref())?;
    let grants = state
        .rbac
        .items_of_subject(subject_id, query.item_type_id, scope, None)
        .await?;

    Ok(Json(ItemsOfSubjectRead {
        subject_id,
        scope: scope.as_wire().to_string(),
        items: grants
            .into_iter()
            .map(|grant| ItemGrantRead {
                item_id: grant.item_id,
                operations: grant.operations,
            })
            .collect(),
    })
    .into_response())
}

#[derive(Debug, Deserialize)]
struct ExplainQuery {
    operation: String,
    scope: Option<String>,
}

async fn explain(
    State(state): State<AppState>,
    Path((item_id, subject_id)): Path<(Uuid, Uuid)>,
    Query(query): Query<ExplainQuery>,
) -> ServiceResult<Response> {
    let scope = parse_scope(query.scope.as_deref())?;
    let paths = state
        .rbac
        .explain(subject_id, item_id, &query.operation, scope)
        .await?;

    Ok(Json(ExplainRead {
        subject_id,
        item_id,
        operation: query.operation,
        scope: scope.as_wire().to_string(),
        paths: paths
            .into_iter()
            .map(|path| EffectivePermissionRead {
                subject_id: path.subject_id,
                item_id: path.item_id,
                operation_name: path.operation_name,
                role_id: path.role_id,
                roletype_id: path.roletype_id,
                granted_on_item_id: path.granted_on_item_id,
                path: path.path.as_wire().to_string(),
            })
            .collect(),
    })
    .into_response())
}

// -------------------------------------------------------------------- lookups

#[derive(Debug, Deserialize)]
struct LookupItemsQuery {
    subject_id: Uuid,
    operation: String,
    item_type_id: Option<Uuid>,
    scope: Option<String>,
}

async fn lookup_items(
    State(state): State<AppState>,
    Query(query): Query<LookupItemsQuery>,
) -> ServiceResult<Response> {
    let scope = parse_scope(query.scope.as_deref())?;
    let item_ids = state
        .rbac
        .lookup_items(query.subject_id, &query.operation, query.item_type_id, scope)
        .await?;

    let mut item_ids: Vec<Uuid> = item_ids.into_iter().collect();
    item_ids.sort();

    Ok(Json(LookupItemsRead {
        subject_id: query.subject_id,
        operation: query.operation,
        scope: scope.as_wire().to_string(),
        item_ids,
    })
    .into_response())
}

#[derive(Debug, Deserialize)]
struct LookupSubjectsQuery {
    item_id: Uuid,
    operation: String,
    subject_type_id: Option<Uuid>,
    scope: Option<String>,
}

async fn lookup_subjects(
    State(state): State<AppState>,
    Query(query): Query<LookupSubjectsQuery>,
) -> ServiceResult<Response> {
    let scope = parse_scope(query.scope.as_deref())?;
    let subject_ids = state
        .rbac
        .lookup_subjects(query.item_id, &query.operation, query.subject_type_id, scope)
        .await?;

    let mut subject_ids: Vec<Uuid> = subject_ids.into_iter().collect();
    subject_ids.sort();

    Ok(Json(LookupSubjectsRead {
        item_id: query.item_id,
        operation: query.operation,
        scope: scope.as_wire().to_string(),
        subject_ids,
    })
    .into_response())
}

// ----------------------------------------------------------------- pagination

#[derive(Debug, Deserialize)]
struct PageQuery {
    item_type_id: Option<Uuid>,
    subject_type_id: Option<Uuid>,
    scope: Option<String>,
    #[serde(default)]
    operation: Option<Vec<String>>,
    limit: Option<usize>,
    offset: Option<usize>,
}

async fn page_items_of_subject(
    State(state): State<AppState>,
    Path(subject_id): Path<Uuid>,
    Query(query): Query<PageQuery>,
) -> ServiceResult<Response> {
    let scope = parse_scope(query.scope.as_deref())?;
    let page = state
        .rbac
        .items_of_subject_page(
            subject_id,
            query.item_type_id,
            scope,
            query.operation.as_deref(),
            query.limit.unwrap_or(100).clamp(1, 1000),
            query.offset.unwrap_or(0),
        )
        .await?;

    Ok(Json(ItemsOfSubjectPageRead {
        subject_id,
        scope: scope.as_wire().to_string(),
        page: PageMeta {
            total: page.total,
            limit: page.limit,
            offset: page.offset,
        },
        items: page
            .items
            .into_iter()
            .map(|grant| ItemGrantRead {
                item_id: grant.item_id,
                operations: grant.operations,
            })
            .collect(),
    })
    .into_response())
}

async fn page_subjects_on_item(
    State(state): State<AppState>,
    Path(item_id): Path<Uuid>,
    Query(query): Query<PageQuery>,
) -> ServiceResult<Response> {
    let scope = parse_scope(query.scope.as_deref())?;
    let page = state
        .rbac
        .subjects_on_item_page(
            item_id,
            query.subject_type_id,
            scope,
            query.operation.as_deref(),
            query.limit.unwrap_or(100).clamp(1, 1000),
            query.offset.unwrap_or(0),
        )
        .await?;

    Ok(Json(SubjectsOnItemPageRead {
        item_id,
        scope: scope.as_wire().to_string(),
        page: PageMeta {
            total: page.total,
            limit: page.limit,
            offset: page.offset,
        },
        subjects: page
            .items
            .into_iter()
            .map(|grant| SubjectGrantRead {
                subject_id: grant.subject_id,
                operations: grant.operations,
            })
            .collect(),
    })
    .into_response())
}

// ---------------------------------------------------------------------- admin

async fn create_item_type(
    State(state): State<AppState>,
    _admin: AdminKey,
    Json(request): Json<ItemTypeCreateRequest>,
) -> ServiceResult<Response> {
    let item_type = state
        .item_types
        .create(request.id, &request.name, request.parent_id)
        .await?;

    Ok((
        StatusCode::CREATED,
        Json(ItemTypeReadResponse {
            id: item_type.id,
            name: item_type.name,
            parent_id: item_type.parent_id,
            type_id: item_type.type_id,
        }),
    )
        .into_response())
}

async fn create_item(
    State(state): State<AppState>,
    _admin: AdminKey,
    Json(request): Json<ItemCreateRequest>,
) -> ServiceResult<Response> {
    let item = state
        .items
        .create_item(request.id, request.type_id, request.parent_id)
        .await?;

    Ok((StatusCode::CREATED, Json(to_item_read(item))).into_response())
}

async fn move_item(
    State(state): State<AppState>,
    _admin: AdminKey,
    Path(item_id): Path<Uuid>,
    Json(request): Json<MoveItemRequest>,
) -> ServiceResult<Response> {
    let item = state.items.move_item(item_id, request.new_parent_id).await?;
    Ok(Json(to_item_read(item)).into_response())
}

async fn delete_item(
    State(state): State<AppState>,
    _admin: AdminKey,
    Path(item_id): Path<Uuid>,
) -> ServiceResult<Response> {
    state.items.delete_safely(item_id).await?;
    Ok(StatusCode::NO_CONTENT.into_response())
}

async fn create_link(
    State(state): State<AppState>,
    _admin: AdminKey,
    Json(request): Json<LinkCreateRequest>,
) -> ServiceResult<Response> {
    let link = state
        .links
        .create(
            request.item_id,
            request.container_id,
            request.startdate,
            request.enddate,
        )
        .await?;

    Ok((StatusCode::CREATED, Json(to_link_read(link))).into_response())
}

async fn set_link_validity(
    State(state): State<AppState>,
    _admin: AdminKey,
    Path(link_id): Path<Uuid>,
    Json(request): Json<LinkValidityRequest>,
) -> ServiceResult<Response> {
    let link = state
        .links
        .set_validity(link_id, request.startdate, request.enddate)
        .await?;
    Ok(Json(to_link_read(link)).into_response())
}

async fn delete_link(
    State(state): State<AppState>,
    _admin: AdminKey,
    Path(link_id): Path<Uuid>,
) -> ServiceResult<Response> {
    state.links.delete(link_id).await?;
    Ok(StatusCode::NO_CONTENT.into_response())
}

async fn create_role_type(
    State(state): State<AppState>,
    _admin: AdminKey,
    Json(request): Json<RoleTypeCreateRequest>,
) -> ServiceResult<Response> {
    let id = state
        .rbac
        .create_role_type(request.id, &request.name, request.parent_id)
        .await?;

    Ok((
        StatusCode::CREATED,
        Json(RoleTypeReadResponse {
            id,
            name: request.name,
            parent_id: request.parent_id,
        }),
    )
        .into_response())
}

async fn create_operation(
    State(state): State<AppState>,
    _admin: AdminKey,
    Json(request): Json<OperationCreateRequest>,
) -> ServiceResult<Response> {
    state
        .rbac
        .create_operation(&request.name, request.description.as_deref())
        .await?;

    Ok((
        StatusCode::CREATED,
        Json(OperationReadResponse {
            name: request.name,
            description: request.description,
        }),
    )
        .into_response())
}

async fn assign_operation(
    State(state): State<AppState>,
    _admin: AdminKey,
    Path(role_type_id): Path<Uuid>,
    Json(request): Json<OperationAssignRequest>,
) -> ServiceResult<Response> {
    state
        .rbac
        .assign_operation(role_type_id, &request.operation_name)
        .await?;

    Ok((
        StatusCode::CREATED,
        Json(state.rbac.operation_names_of(role_type_id).await?),
    )
        .into_response())
}

async fn unassign_operation(
    State(state): State<AppState>,
    _admin: AdminKey,
    Path((role_type_id, operation_name)): Path<(Uuid, String)>,
) -> ServiceResult<Response> {
    state
        .rbac
        .unassign_operation(role_type_id, &operation_name)
        .await?;
    Ok(StatusCode::NO_CONTENT.into_response())
}

async fn create_role(
    State(state): State<AppState>,
    _admin: AdminKey,
    Json(request): Json<RoleCreateRequest>,
) -> ServiceResult<Response> {
    let role_id = state
        .rbac
        .create_role(
            request.item_id,
            request.subject_id,
            request.roletype_id,
            request.deputy,
            request.startdate,
            request.enddate,
        )
        .await?;

    Ok((
        StatusCode::CREATED,
        Json(RoleReadResponse {
            id: role_id,
            item_id: Some(request.item_id),
            subject_id: Some(request.subject_id),
            roletype_id: Some(request.roletype_id),
            deputy: request.deputy,
            startdate: request.startdate,
            enddate: request.enddate,
            valid: is_valid(request.startdate, request.enddate),
        }),
    )
        .into_response())
}

async fn revoke_role(
    State(state): State<AppState>,
    _admin: AdminKey,
    Path(role_id): Path<Uuid>,
) -> ServiceResult<Response> {
    state.rbac.revoke_role(role_id).await?;
    Ok(StatusCode::NO_CONTENT.into_response())
}

async fn set_role_validity(
    State(state): State<AppState>,
    _admin: AdminKey,
    Path(role_id): Path<Uuid>,
    Json(request): Json<RoleValidityRequest>,
) -> ServiceResult<Response> {
    let role = state
        .rbac
        .set_role_validity(role_id, request.startdate, request.enddate)
        .await?;
    Ok(Json(to_role_read(role)).into_response())
}

// -------------------------------------------------------------------- helpers

fn parse_scope(value: Option<&str>) -> ServiceResult<PermissionScope> {
    let value = value.unwrap_or("direct");
    PermissionScope::parse(value).ok_or_else(|| {
        ServiceError::new(
            format!("unknown scope '{value}', use direct, ancestors or containers"),
            "permission_scope_unknown",
            "api.parse_scope",
        )
    })
}

fn not_found(detail: &str) -> Response {
    (
        StatusCode::NOT_FOUND,
        Json(serde_json::json!({ "detail": detail })),
    )
        .into_response()
}

fn batch_size_error(field: &str, maximum: usize) -> Response {
    (
        StatusCode::UNPROCESSABLE_ENTITY,
        Json(serde_json::json!({
            "detail": format!("{field} must contain between 1 and {maximum} entries"),
        })),
    )
        .into_response()
}

fn is_valid(startdate: Option<chrono::NaiveDateTime>, enddate: Option<chrono::NaiveDateTime>) -> bool {
    let now = crate::services::rbac::now();
    match (startdate, enddate) {
        (Some(start), Some(end)) => start <= now && now <= end,
        (Some(start), None) => start <= now,
        (None, Some(end)) => now <= end,
        (None, None) => true,
    }
}

fn to_item_read(item: crate::services::item::ItemRow) -> ItemReadResponse {
    ItemReadResponse {
        id: item.id,
        type_id: item.type_id,
        parent_id: item.parent_id,
        created: item.created,
        lastchange: item.lastchange,
    }
}

fn to_item_type_read(item_type: crate::services::item_type::ItemTypeRow) -> ItemTypeReadResponse {
    ItemTypeReadResponse {
        id: item_type.id,
        name: item_type.name,
        parent_id: item_type.parent_id,
        type_id: item_type.type_id,
    }
}

fn to_link_read(link: crate::services::item_type::LinkRow) -> LinkReadResponse {
    let valid = link.valid_at(crate::services::rbac::now());
    LinkReadResponse {
        id: link.id,
        item_id: link.item_id,
        container_id: link.container_id,
        startdate: link.startdate,
        enddate: link.enddate,
        valid,
    }
}

fn to_role_read(role: crate::services::rbac::RoleRow) -> RoleReadResponse {
    let valid = is_valid(role.startdate, role.enddate);
    RoleReadResponse {
        id: role.id,
        item_id: Some(role.item_id),
        subject_id: Some(role.subject_id),
        roletype_id: Some(role.roletype_id),
        deputy: role.deputy,
        startdate: role.startdate,
        enddate: role.enddate,
        valid,
    }
}

fn to_grant_read(grant: crate::domain::OperationGrant) -> GrantReadResponse {
    GrantReadResponse {
        operation: grant.operation,
        role_ids: grant.role_ids,
        roletype_ids: grant.roletype_ids,
        subject_ids: grant.subject_ids,
        item_ids: grant.item_ids,
    }
}


