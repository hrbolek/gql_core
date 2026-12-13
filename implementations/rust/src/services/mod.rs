//! The rules of the service, with no HTTP and no transport types.
//!
//! The layering mirrors the Python implementation, because the three
//! implementations must be readable side by side:
//!
//! * [`item`] - the item tree, its materialized paths and the topology gate,
//! * [`item_type`] - item types and the container / content links,
//! * [`rbac`] - roles, operations and the effective permission set.
//!
//! Every rule lives here. The `api` module only translates HTTP into calls on
//! these services and back.

pub mod item;
pub mod item_type;
pub mod rbac;

pub use item::ItemService;
pub use item_type::{ItemTypeService, LinkService};
pub use rbac::RbacService;
