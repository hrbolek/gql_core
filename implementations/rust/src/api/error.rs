//! Error mapping.
//!
//! A rule violation must not surface as HTTP 500. The mapping is explicit so a
//! validation error, a missing entity and a conflict stay distinguishable,
//! exactly as in the Python implementation.

use axum::http::StatusCode;
use axum::response::{IntoResponse, Response};
use axum::Json;

use crate::api::contracts::ErrorResponse;
use crate::domain::ServiceError;

impl IntoResponse for ServiceError {
    fn into_response(self) -> Response {
        let status = StatusCode::from_u16(self.status()).unwrap_or(StatusCode::CONFLICT);
        let body = ErrorResponse {
            detail: self.message,
            code: self.code.to_string(),
            location: self.location.map(|value| value.to_string()),
        };
        (status, Json(body)).into_response()
    }
}
