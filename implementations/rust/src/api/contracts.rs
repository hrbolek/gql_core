//! Wire models of the HTTP API.
//!
//! They mirror `contract/openapi.json` exactly: the field names, the nullability
//! and the shape of every response are part of the contract, so a client written
//! against the Python implementation works against this one without a change.
//!
//! The contract is snake_case (`item_id`, `roletype_id`, `startdate`). Serde
//! renames are explicit rather than derived, because a few names are irregular
//! and a silent rename would send a default value.

use chrono::NaiveDateTime;
use serde::{Deserialize, Serialize};
use uuid::Uuid;

// ------------------------------------------------------------------- requests

#[derive(Debug, Deserialize)]
pub struct ItemTypeCreateRequest {
    pub id: Option<Uuid>,
    pub name: String,
    pub parent_id: Option<Uuid>,
}

#[derive(Debug, Deserialize)]
pub struct ItemCreateRequest {
    pub id: Option<Uuid>,
    pub type_id: Option<Uuid>,
    pub parent_id: Option<Uuid>,
}

#[derive(Debug, Deserialize)]
pub struct LinkCreateRequest {
    pub item_id: Uuid,
    pub container_id: Uuid,
    pub startdate: Option<NaiveDateTime>,
    pub enddate: Option<NaiveDateTime>,
}

#[derive(Debug, Deserialize)]
pub struct RoleCreateRequest {
    pub item_id: Uuid,
    pub roletype_id: Uuid,
    pub subject_id: Uuid,
    pub deputy: Option<bool>,
    pub startdate: Option<NaiveDateTime>,
    pub enddate: Option<NaiveDateTime>,
}

#[derive(Debug, Deserialize)]
pub struct RoleTypeCreateRequest {
    pub id: Option<Uuid>,
    pub name: String,
    pub parent_id: Option<Uuid>,
}

#[derive(Debug, Deserialize)]
pub struct OperationCreateRequest {
    pub name: String,
    pub description: Option<String>,
}

#[derive(Debug, Deserialize)]
pub struct OperationAssignRequest {
    pub operation_name: String,
}

#[derive(Debug, Deserialize)]
pub struct AuthorizeRequest {
    pub operation: String,
    pub item_ids: Vec<Uuid>,
    pub subject_id: Uuid,
    #[serde(default = "default_scope")]
    pub scope: String,
    #[serde(default)]
    pub explain: bool,
}

#[derive(Debug, Deserialize)]
pub struct PermissionQueryRead {
    pub subject_id: Uuid,
    pub operation: String,
}

#[derive(Debug, Deserialize)]
pub struct PairsAuthorizeRequest {
    pub queries: Vec<PermissionQueryRead>,
    #[serde(default = "default_scope")]
    pub scope: String,
    #[serde(default)]
    pub explain: bool,
}

#[derive(Debug, Deserialize)]
pub struct MoveItemRequest {
    pub new_parent_id: Option<Uuid>,
}

#[derive(Debug, Deserialize)]
pub struct RoleValidityRequest {
    pub startdate: Option<NaiveDateTime>,
    pub enddate: Option<NaiveDateTime>,
}

#[derive(Debug, Deserialize)]
pub struct LinkValidityRequest {
    pub startdate: Option<NaiveDateTime>,
    pub enddate: Option<NaiveDateTime>,
}

fn default_scope() -> String {
    "direct".to_string()
}

// ------------------------------------------------------------------ responses

#[derive(Debug, Serialize)]
pub struct ItemTypeReadResponse {
    pub id: Uuid,
    pub name: String,
    pub parent_id: Option<Uuid>,
    pub type_id: Option<Uuid>,
}

#[derive(Debug, Serialize)]
pub struct ItemReadResponse {
    pub id: Uuid,
    pub type_id: Option<Uuid>,
    pub parent_id: Option<Uuid>,
    pub created: Option<NaiveDateTime>,
    pub lastchange: Option<NaiveDateTime>,
}

#[derive(Debug, Serialize)]
pub struct LinkReadResponse {
    pub id: Uuid,
    pub item_id: Option<Uuid>,
    pub container_id: Option<Uuid>,
    pub startdate: Option<NaiveDateTime>,
    pub enddate: Option<NaiveDateTime>,
    pub valid: bool,
}

#[derive(Debug, Serialize)]
pub struct RoleReadResponse {
    pub id: Uuid,
    pub item_id: Option<Uuid>,
    pub subject_id: Option<Uuid>,
    pub roletype_id: Option<Uuid>,
    pub deputy: Option<bool>,
    pub startdate: Option<NaiveDateTime>,
    pub enddate: Option<NaiveDateTime>,
    pub valid: bool,
}

#[derive(Debug, Serialize)]
pub struct RoleTypeReadResponse {
    pub id: Uuid,
    pub name: String,
    pub parent_id: Option<Uuid>,
}

#[derive(Debug, Serialize)]
pub struct OperationReadResponse {
    pub name: String,
    pub description: Option<String>,
}

#[derive(Debug, Serialize)]
pub struct GrantReadResponse {
    pub operation: String,
    pub role_ids: Vec<Uuid>,
    pub roletype_ids: Vec<Uuid>,
    pub subject_ids: Vec<Uuid>,
    pub item_ids: Vec<Uuid>,
}

#[derive(Debug, Serialize)]
pub struct PermissionsReadResponse {
    pub item_id: Uuid,
    pub operations: Vec<String>,
    pub grants: Vec<GrantReadResponse>,
}

#[derive(Debug, Serialize)]
pub struct HealthReadResponse {
    pub status: String,
    pub database: bool,
}

#[derive(Debug, Serialize)]
pub struct AuthorizeResponse {
    pub operation: String,
    pub scope: String,
    pub allowed: Vec<Uuid>,
    pub denied: Vec<Uuid>,
    pub grants: Vec<GrantReadResponse>,
}

#[derive(Debug, Serialize)]
pub struct PermissionDecisionRead {
    pub subject_id: Uuid,
    pub operation: String,
    pub allowed: bool,
    pub grants: Vec<GrantReadResponse>,
}

#[derive(Debug, Serialize)]
pub struct PairsAuthorizeResponse {
    pub item_id: Uuid,
    pub scope: String,
    pub decisions: Vec<PermissionDecisionRead>,
}

#[derive(Debug, Serialize)]
pub struct SubjectGrantRead {
    pub subject_id: Uuid,
    pub operations: Vec<String>,
}

#[derive(Debug, Serialize)]
pub struct ItemGrantRead {
    pub item_id: Uuid,
    pub operations: Vec<String>,
}

#[derive(Debug, Serialize)]
pub struct SubjectsOnItemRead {
    pub item_id: Uuid,
    pub scope: String,
    pub subjects: Vec<SubjectGrantRead>,
}

#[derive(Debug, Serialize)]
pub struct ItemsOfSubjectRead {
    pub subject_id: Uuid,
    pub scope: String,
    pub items: Vec<ItemGrantRead>,
}

#[derive(Debug, Serialize)]
pub struct OperationsRead {
    pub item_id: Uuid,
    pub subject_id: Uuid,
    pub scope: String,
    pub operations: Vec<String>,
}

#[derive(Debug, Serialize)]
pub struct LookupItemsRead {
    pub subject_id: Uuid,
    pub operation: String,
    pub scope: String,
    pub item_ids: Vec<Uuid>,
}

#[derive(Debug, Serialize)]
pub struct LookupSubjectsRead {
    pub item_id: Uuid,
    pub operation: String,
    pub scope: String,
    pub subject_ids: Vec<Uuid>,
}

#[derive(Debug, Serialize)]
pub struct PageMeta {
    pub total: usize,
    pub limit: usize,
    pub offset: usize,
}

#[derive(Debug, Serialize)]
pub struct ItemsOfSubjectPageRead {
    pub subject_id: Uuid,
    pub scope: String,
    pub page: PageMeta,
    pub items: Vec<ItemGrantRead>,
}

#[derive(Debug, Serialize)]
pub struct SubjectsOnItemPageRead {
    pub item_id: Uuid,
    pub scope: String,
    pub page: PageMeta,
    pub subjects: Vec<SubjectGrantRead>,
}

#[derive(Debug, Serialize)]
pub struct EffectivePermissionRead {
    pub subject_id: Uuid,
    pub item_id: Uuid,
    pub operation_name: String,
    pub role_id: Option<Uuid>,
    pub roletype_id: Option<Uuid>,
    pub granted_on_item_id: Option<Uuid>,
    pub path: String,
}

#[derive(Debug, Serialize)]
pub struct ExplainRead {
    pub subject_id: Uuid,
    pub item_id: Uuid,
    pub operation: String,
    pub scope: String,
    pub paths: Vec<EffectivePermissionRead>,
}

/// Body of a service failure, matching the Python error handler.
#[derive(Debug, Serialize)]
pub struct ErrorResponse {
    pub detail: String,
    pub code: String,
    pub location: Option<String>,
}

/// Upper bound of one authorization batch.
///
/// A batch is answered with a bounded number of SQL queries, but the response
/// and the in-memory work still grow with the input. The limit keeps one caller
/// from turning a single request into an unbounded amount of work.
pub const MAX_BATCH_SIZE: usize = 1000;
