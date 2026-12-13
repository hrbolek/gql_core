//! Guard of the administrative endpoints.
//!
//! The authorization queries and the operations that change authorization data
//! are separated by route prefix. Queries live under `/` and are meant to be
//! readable by any client that may see the organizational structure. Writes live
//! under `/admin` and are meant to be reachable only by trusted clients.
//!
//! The mechanism is deliberately simple: a shared secret in the `X-Admin-Key`
//! header. It is not an identity provider and does not replace one. When
//! `ADMIN_API_KEY` is not set, every admin request is refused, so a
//! misconfigured deployment fails closed instead of exposing writes.

use axum::extract::FromRequestParts;
use axum::http::request::Parts;
use axum::http::StatusCode;
use axum::response::{IntoResponse, Response};
use axum::Json;
use subtle::ConstantTimeEq;

pub const ENVIRONMENT_VARIABLE: &str = "ADMIN_API_KEY";
pub const HEADER_NAME: &str = "x-admin-key";

/// Extractor that refuses a request without the configured admin key.
///
/// Being an extractor rather than a middleware means a handler cannot forget it:
/// the handler signature either asks for it or the route is not an admin route.
pub struct AdminKey;

impl<S> FromRequestParts<S> for AdminKey
where
    S: Send + Sync,
{
    type Rejection = Response;

    async fn from_request_parts(parts: &mut Parts, _state: &S) -> Result<Self, Self::Rejection> {
        let expected = std::env::var(ENVIRONMENT_VARIABLE)
            .ok()
            .filter(|value| !value.is_empty());

        let Some(expected) = expected else {
            return Err((
                StatusCode::NOT_FOUND,
                Json(serde_json::json!({ "detail": "admin API is disabled" })),
            )
                .into_response());
        };

        let provided = parts
            .headers
            .get(HEADER_NAME)
            .and_then(|value| value.to_str().ok())
            .unwrap_or_default();

        // Constant time comparison: a plain `==` returns as soon as it finds a
        // difference, so the time it takes depends on the input. An attacker who
        // can measure response times could recover the key one character at a
        // time.
        if provided.is_empty() || !bool::from(provided.as_bytes().ct_eq(expected.as_bytes())) {
            return Err((
                StatusCode::UNAUTHORIZED,
                Json(serde_json::json!({ "detail": "invalid or missing admin key" })),
            )
                .into_response());
        }

        Ok(AdminKey)
    }
}
