//! Authorization service - Rust implementation of the auth_core contract.
//!
//! The layering mirrors the Python implementation, because the three
//! implementations must be readable side by side:
//!
//! ```text
//! domain   types, scopes, errors          (no I/O)
//! data     connection pool               (no rules)
//! services the rules: tree, links, RBAC  (no HTTP)
//! api      transport: routes, DTOs       (no rules)
//! ```
//!
//! The contract is `contract/openapi.json` and `contract/schema.sql`; the
//! conformance file `contract/conformance.json` is what proves the three
//! implementations agree.

mod api;
mod filters;
mod data;
mod domain;
mod services;

use std::sync::Arc;

use axum::Router;
use sqlx::postgres::PgPoolOptions;
use tracing_subscriber::EnvFilter;

use crate::data::Database;
use crate::services::{ItemService, ItemTypeService, LinkService, RbacService};

/// Everything a handler needs, built once at startup.
#[derive(Clone)]
pub struct AppState {
    pub database: Database,
    pub items: Arc<ItemService>,
    pub item_types: Arc<ItemTypeService>,
    pub links: Arc<LinkService>,
    pub rbac: Arc<RbacService>,
}

#[tokio::main]
async fn main() -> Result<(), Box<dyn std::error::Error>> {
    tracing_subscriber::fmt()
        .with_env_filter(
            EnvFilter::try_from_default_env().unwrap_or_else(|_| EnvFilter::new("info")),
        )
        .init();

    let database = Database::from_environment()?;

    // The authorization queries read `path`. A stale path would make the forward
    // and reverse lookups disagree, so the service refuses to start instead of
    // answering from damaged topology. `DB_CHECK_PATHS=False` skips the gate for
    // a deliberate repair run.
    let check_paths = !matches!(
        std::env::var("DB_CHECK_PATHS").as_deref(),
        Ok("False") | Ok("false")
    );

    let items = Arc::new(ItemService::new(database.clone()));

    if check_paths {
        let problems = items.check_paths().await?;
        if !problems.is_empty() {
            let preview: Vec<String> = problems
                .iter()
                .take(5)
                .map(|problem| problem.item_id.to_string())
                .collect();
            eprintln!(
                "src.DBDefinitions.runtime.TopologyError: {} item(s) have an inconsistent \
                 materialized path: {}",
                problems.len(),
                preview.join(", ")
            );
            eprintln!("ERROR:    Application startup failed. Exiting.");
            std::process::exit(1);
        }
    }

    let state = AppState {
        database: database.clone(),
        items: items.clone(),
        item_types: Arc::new(ItemTypeService::new(database.clone(), items.clone())),
        links: Arc::new(LinkService::new(database.clone())),
        rbac: Arc::new(RbacService::new(database, items)),
    };

    let app = Router::new().merge(api::router()).with_state(state);

    let port = std::env::var("PORT").unwrap_or_else(|_| "8000".to_string());
    let address = format!("0.0.0.0:{port}");
    let listener = tokio::net::TcpListener::bind(&address).await?;
    tracing::info!("listening on {address}");

    axum::serve(listener, app)
        .with_graceful_shutdown(shutdown_signal())
        .await?;

    Ok(())
}

async fn shutdown_signal() {
    let _ = tokio::signal::ctrl_c().await;
}

/// Build the connection pool from the same environment variables the Python and
/// C# implementations read, so one deployment configuration works for all three.
pub fn pool_options() -> Result<PgPoolOptions, Box<dyn std::error::Error>> {
    Ok(PgPoolOptions::new()
        .max_connections(20)
        .acquire_timeout(std::time::Duration::from_secs(15)))
}

