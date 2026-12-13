//! Types shared by every layer.
//!
//! Nothing here performs I/O. The types are the vocabulary of the service: a
//! scope, a path kind, a grant, an error code. Keeping them free of I/O is what
//! lets the service layer be read as a specification.

use serde::{Deserialize, Serialize};
use uuid::Uuid;

/// How far a permission lookup reaches.
///
/// The wire values are the same in every implementation: `direct`, `ancestors`,
/// `containers`.
#[derive(Debug, Clone, Copy, PartialEq, Eq, Serialize, Deserialize)]
#[serde(rename_all = "lowercase")]
pub enum PermissionScope {
    Direct,
    Ancestors,
    Containers,
}

impl PermissionScope {
    pub fn as_wire(self) -> &'static str {
        match self {
            PermissionScope::Direct => "direct",
            PermissionScope::Ancestors => "ancestors",
            PermissionScope::Containers => "containers",
        }
    }

    /// Parse a wire value, rejecting anything unknown.
    pub fn parse(value: &str) -> Option<Self> {
        match value {
            "direct" => Some(PermissionScope::Direct),
            "ancestors" => Some(PermissionScope::Ancestors),
            "containers" => Some(PermissionScope::Containers),
            _ => None,
        }
    }
}

/// How an effective permission was derived.
#[derive(Debug, Clone, Copy, PartialEq, Eq, Hash, Serialize, Deserialize)]
#[serde(rename_all = "snake_case")]
pub enum PermissionPath {
    Direct,
    Ancestor,
    Container,
    ContainerAncestor,
}

impl PermissionPath {
    pub fn as_wire(self) -> &'static str {
        match self {
            PermissionPath::Direct => "direct",
            PermissionPath::Ancestor => "ancestor",
            PermissionPath::Container => "container",
            PermissionPath::ContainerAncestor => "container_ancestor",
        }
    }
}

/// One operation granted on an item, with the roles that grant it.
#[derive(Debug, Clone, Serialize)]
pub struct OperationGrant {
    pub operation: String,
    pub role_ids: Vec<Uuid>,
    pub roletype_ids: Vec<Uuid>,
    pub subject_ids: Vec<Uuid>,
    pub item_ids: Vec<Uuid>,
}

/// One element of the logical permission set, with its provenance.
#[derive(Debug, Clone, Serialize)]
pub struct EffectivePermission {
    pub subject_id: Uuid,
    pub item_id: Uuid,
    pub operation_name: String,
    pub role_id: Option<Uuid>,
    pub roletype_id: Option<Uuid>,
    pub granted_on_item_id: Option<Uuid>,
    pub path: PermissionPath,
}

/// Outcome of an authorization decision.
#[derive(Debug, Clone)]
pub struct AuthorizationResult {
    pub operation: String,
    pub scope: PermissionScope,
    pub allowed: Vec<Uuid>,
    pub denied: Vec<Uuid>,
    pub grants: Vec<OperationGrant>,
}

/// One subject/operation question about an item.
#[derive(Debug, Clone)]
pub struct PermissionQuery {
    pub subject_id: Uuid,
    pub operation: String,
}

/// Answer to one subject/operation question.
#[derive(Debug, Clone)]
pub struct PermissionDecision {
    pub subject_id: Uuid,
    pub operation: String,
    pub allowed: bool,
    pub grants: Vec<OperationGrant>,
}

/// Outcome of deciding many subject/operation pairs on one item.
#[derive(Debug, Clone)]
pub struct PairsAuthorizationResult {
    pub item_id: Uuid,
    pub scope: PermissionScope,
    pub decisions: Vec<PermissionDecision>,
}

/// A subject that holds a role on an item, with the operations granted.
#[derive(Debug, Clone)]
pub struct SubjectGrant {
    pub subject_id: Uuid,
    pub operations: Vec<String>,
}

/// An item a subject holds a role on, with the operations granted.
#[derive(Debug, Clone)]
pub struct ItemGrant {
    pub item_id: Uuid,
    pub operations: Vec<String>,
}

/// One page of a result.
#[derive(Debug, Clone)]
pub struct Page<T> {
    pub total: usize,
    pub limit: usize,
    pub offset: usize,
    pub items: Vec<T>,
}

/// A service level failure carrying a stable machine readable code.
///
/// The codes are part of the contract: the HTTP layer maps them to status codes
/// and the conformance runner compares them. They must match the Python
/// implementation exactly.
#[derive(Debug, Clone)]
pub struct ServiceError {
    pub message: String,
    pub code: &'static str,
    pub location: Option<&'static str>,
}

impl ServiceError {
    pub fn new(message: impl Into<String>, code: &'static str, location: &'static str) -> Self {
        Self {
            message: message.into(),
            code,
            location: Some(location),
        }
    }

    /// HTTP status of this error, matching the Python error handler.
    pub fn status(&self) -> u16 {
        match self.code {
            "reference_missing" | "subject_required" | "permission_scope_unknown"
            | "role_invalid_window" | "link_invalid_window" => 422,
            "reference_not_found" | "operation_not_found" | "role_type_operation_not_found"
            | "role_not_found" => 404,
            // An unclassified service failure is a rule violation, not a crash.
            _ => 409,
        }
    }
}

impl std::fmt::Display for ServiceError {
    fn fmt(&self, formatter: &mut std::fmt::Formatter<'_>) -> std::fmt::Result {
        write!(formatter, "{} ({})", self.message, self.code)
    }
}

impl std::error::Error for ServiceError {}

impl From<sqlx::Error> for ServiceError {
    fn from(error: sqlx::Error) -> Self {
        Self {
            message: format!("database error: {error}"),
            code: "database_error",
            location: None,
        }
    }
}

/// The item tree is inconsistent, so the service refuses to start.
#[derive(Debug, Clone)]
pub struct TopologyProblem {
    pub item_id: Uuid,
    pub stored: Option<String>,
    pub expected: Option<String>,
    pub reason: &'static str,
}

pub type ServiceResult<T> = Result<T, ServiceError>;

