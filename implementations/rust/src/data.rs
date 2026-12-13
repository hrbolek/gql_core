//! Connection pool.
//!
//! The schema is created by the `migrate` service from `contract/schema.sql`, so
//! this module never creates or drops tables. It only opens connections.

use sqlx::postgres::{PgPool, PgPoolOptions};
use sqlx::Row;

/// Connection pool of the shared PostgreSQL schema.
#[derive(Clone)]
pub struct Database {
    pool: PgPool,
}

impl Database {
    /// Build the pool from the same environment variables the Python and C#
    /// implementations read, so one deployment configuration works for all
    /// three.
    pub fn from_environment() -> Result<Self, Box<dyn std::error::Error>> {
        let connection_string = match std::env::var("CONNECTION_STRING") {
            Ok(value) if !value.trim().is_empty() => value,
            _ => {
                let host = std::env::var("POSTGRES_HOST").unwrap_or_else(|_| "localhost:5432".into());
                let user = std::env::var("POSTGRES_USER").unwrap_or_else(|_| "postgres".into());
                let password =
                    std::env::var("POSTGRES_PASSWORD").unwrap_or_else(|_| "example".into());
                let database = std::env::var("POSTGRES_DB").unwrap_or_else(|_| "data".into());
                format!("postgres://{user}:{password}@{host}/{database}")
            }
        };

        let pool = PgPoolOptions::new()
            .max_connections(20)
            .acquire_timeout(std::time::Duration::from_secs(15))
            .connect_lazy(&connection_string)?;

        Ok(Self { pool })
    }

    pub fn pool(&self) -> &PgPool {
        &self.pool
    }

    /// Whether the database answers a trivial query.
    pub async fn is_healthy(&self) -> bool {
        match sqlx::query("SELECT 1").fetch_one(&self.pool).await {
            Ok(_) => true,
            Err(_) => false,
        }
    }
}

/// Read a nullable UUID column.
pub fn optional_uuid(row: &sqlx::postgres::PgRow, index: usize) -> Option<uuid::Uuid> {
    row.try_get::<Option<uuid::Uuid>, _>(index).ok().flatten()
}

/// Read a nullable timestamp column.
pub fn optional_timestamp(
    row: &sqlx::postgres::PgRow,
    index: usize,
) -> Option<chrono::NaiveDateTime> {
    row.try_get::<Option<chrono::NaiveDateTime>, _>(index)
        .ok()
        .flatten()
}

/// Read a nullable text column.
pub fn optional_text(row: &sqlx::postgres::PgRow, index: usize) -> Option<String> {
    row.try_get::<Option<String>, _>(index).ok().flatten()
}
