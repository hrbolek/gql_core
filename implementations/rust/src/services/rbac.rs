//! Roles, role types, operations and the permissions they grant.
//!
//! The source of truth is the `roles` table joined with `role_types` and,
//! through `role_type_operations`, with `operations`. The authorization system
//! represents one logical set of effective permissions:
//!
//! ```text
//! EffectivePermissions(subject_id, item_id, operation_name)
//! ```
//!
//! It is not materialized. Every public method is a different query over that
//! same set, and all of them go through [`RbacService::effective_rows`], so they
//! cannot drift apart.
//!
//! Scopes: `DIRECT` is the item itself; `ANCESTORS` adds its ancestors;
//! `CONTAINERS` adds the containers the item is directly linked into and their
//! ancestors. `Link` is crossed at most once, only for the original item, and a
//! permission obtained through a link is not propagated to descendants of the
//! member.

use std::collections::{HashMap, HashSet};

use chrono::NaiveDateTime;
use sqlx::postgres::PgRow;
use sqlx::Row;
use uuid::Uuid;

use crate::data::{optional_text, optional_timestamp, optional_uuid, Database};
use crate::domain::{
    AuthorizationResult, EffectivePermission, ItemGrant, OperationGrant, Page,
    PairsAuthorizationResult, PermissionDecision, PermissionPath, PermissionQuery,
    PermissionScope, ServiceError, ServiceResult, SubjectGrant,
};
use crate::services::item::ItemService;

/// Reference time of one authorization query.
///
/// Every method takes `now` once and passes it down, so two parts of the same
/// query never disagree about what "valid" means. Timestamps are stored without
/// a time zone and are always UTC.
pub fn now() -> NaiveDateTime {
    chrono::Utc::now().naive_utc()
}

#[derive(Debug, Clone)]
pub struct RoleRow {
    pub id: Uuid,
    pub item_id: Uuid,
    pub subject_id: Uuid,
    pub roletype_id: Uuid,
    pub deputy: Option<bool>,
    pub startdate: Option<NaiveDateTime>,
    pub enddate: Option<NaiveDateTime>,
}

#[derive(Debug, Clone)]
pub struct OperationRow {
    pub name: String,
    pub description: Option<String>,
}

#[derive(Debug, Clone)]
pub struct RoleTypeRow {
    pub id: Uuid,
    pub name: Option<String>,
    pub parent_id: Option<Uuid>,
}

/// One row of the effective permission set.
#[derive(Debug, Clone)]
struct EffectiveRow {
    role_id: Uuid,
    item_id: Uuid,
    subject_id: Uuid,
    roletype_id: Uuid,
    operation: String,
}

pub struct RbacService {
    database: Database,
    items: std::sync::Arc<ItemService>,
}

impl RbacService {
    pub fn new(database: Database, items: std::sync::Arc<ItemService>) -> Self {
        Self { database, items }
    }

    // --------------------------------------------------------------- writing

    pub async fn create_role(
        &self,
        item_id: Uuid,
        subject_id: Uuid,
        roletype_id: Uuid,
        deputy: Option<bool>,
        startdate: Option<NaiveDateTime>,
        enddate: Option<NaiveDateTime>,
    ) -> ServiceResult<Uuid> {
        self.ensure_item_exists(item_id, "role.item_id").await?;
        self.ensure_item_exists(subject_id, "role.subject_id").await?;
        self.ensure_role_type_exists(roletype_id).await?;

        if let (Some(start), Some(end)) = (startdate, enddate) {
            if start > end {
                return Err(ServiceError::new(
                    "startdate must not be after enddate",
                    "role_invalid_window",
                    "RBACService.CreateRole",
                ));
            }
        }

        let role_id = Uuid::new_v4();
        sqlx::query(
            "INSERT INTO roles (id, item_id, subject_id, roletype_id, deputy, \
                                startdate, enddate, created, lastchange) \
             VALUES ($1, $2, $3, $4, $5, $6, $7, now(), now())",
        )
        .bind(role_id)
        .bind(item_id)
        .bind(subject_id)
        .bind(roletype_id)
        .bind(deputy)
        .bind(startdate)
        .bind(enddate)
        .execute(self.database.pool())
        .await?;

        Ok(role_id)
    }

    pub async fn create_role_type(
        &self,
        id: Option<Uuid>,
        name: &str,
        parent_id: Option<Uuid>,
    ) -> ServiceResult<Uuid> {
        if let Some(parent) = parent_id {
            self.ensure_role_type_exists(parent).await?;
        }

        let role_type_id = id.unwrap_or_else(Uuid::new_v4);
        sqlx::query(
            "INSERT INTO role_types (id, name, parent_id, path, created, lastchange) \
             VALUES ($1, $2, $3, $4, now(), now())",
        )
        .bind(role_type_id)
        .bind(name)
        .bind(parent_id)
        .bind(role_type_id.to_string())
        .execute(self.database.pool())
        .await?;

        Ok(role_type_id)
    }

    pub async fn create_operation(
        &self,
        name: &str,
        description: Option<&str>,
    ) -> ServiceResult<()> {
        if self.operation_exists(name).await? {
            return Err(ServiceError::new(
                format!("operation '{name}' already exists"),
                "operation_duplicate",
                "RBACService.CreateOperation",
            ));
        }

        sqlx::query("INSERT INTO operations (name, description) VALUES ($1, $2)")
            .bind(name)
            .bind(description)
            .execute(self.database.pool())
            .await?;

        Ok(())
    }

    pub async fn assign_operation(
        &self,
        roletype_id: Uuid,
        operation_name: &str,
    ) -> ServiceResult<()> {
        self.ensure_role_type_exists(roletype_id).await?;
        if !self.operation_exists(operation_name).await? {
            return Err(ServiceError::new(
                format!("operation '{operation_name}' does not exist"),
                "operation_not_found",
                "RBACService.AssignOperation",
            ));
        }

        let existing = sqlx::query(
            "SELECT 1 FROM role_type_operations \
              WHERE role_type_id = $1 AND operation_name = $2",
        )
        .bind(roletype_id)
        .bind(operation_name)
        .fetch_optional(self.database.pool())
        .await?;

        if existing.is_some() {
            return Err(ServiceError::new(
                "operation is already assigned to the role type",
                "role_type_operation_duplicate",
                "RBACService.AssignOperation",
            ));
        }

        sqlx::query(
            "INSERT INTO role_type_operations (role_type_id, operation_name) VALUES ($1, $2)",
        )
        .bind(roletype_id)
        .bind(operation_name)
        .execute(self.database.pool())
        .await?;

        Ok(())
    }

    pub async fn unassign_operation(
        &self,
        roletype_id: Uuid,
        operation_name: &str,
    ) -> ServiceResult<()> {
        let affected = sqlx::query(
            "DELETE FROM role_type_operations \
              WHERE role_type_id = $1 AND operation_name = $2",
        )
        .bind(roletype_id)
        .bind(operation_name)
        .execute(self.database.pool())
        .await?
        .rows_affected();

        if affected == 0 {
            return Err(ServiceError::new(
                "operation is not assigned to the role type",
                "role_type_operation_not_found",
                "RBACService.UnassignOperation",
            ));
        }

        Ok(())
    }

    pub async fn revoke_role(&self, role_id: Uuid) -> ServiceResult<()> {
        let affected = sqlx::query("DELETE FROM roles WHERE id = $1")
            .bind(role_id)
            .execute(self.database.pool())
            .await?
            .rows_affected();

        if affected == 0 {
            return Err(ServiceError::new(
                format!("role '{role_id}' does not exist"),
                "role_not_found",
                "RBACService.RevokeRole",
            ));
        }

        Ok(())
    }

    pub async fn set_role_validity(
        &self,
        role_id: Uuid,
        startdate: Option<NaiveDateTime>,
        enddate: Option<NaiveDateTime>,
    ) -> ServiceResult<RoleRow> {
        if let (Some(start), Some(end)) = (startdate, enddate) {
            if start > end {
                return Err(ServiceError::new(
                    "startdate must not be after enddate",
                    "role_invalid_window",
                    "RBACService.SetRoleValidity",
                ));
            }
        }

        let row = sqlx::query(
            "UPDATE roles SET startdate = $1, enddate = $2, lastchange = now() \
              WHERE id = $3 \
            RETURNING id, item_id, subject_id, roletype_id, deputy, startdate, enddate",
        )
        .bind(startdate)
        .bind(enddate)
        .bind(role_id)
        .fetch_optional(self.database.pool())
        .await?;

        let Some(row) = row else {
            return Err(ServiceError::new(
                format!("role '{role_id}' does not exist"),
                "role_not_found",
                "RBACService.SetRoleValidity",
            ));
        };

        Ok(read_role(&row))
    }

    // ------------------------------------------------------- reference checks

    async fn ensure_item_exists(&self, item_id: Uuid, label: &str) -> ServiceResult<()> {
        let found = sqlx::query("SELECT 1 FROM items WHERE id = $1")
            .bind(item_id)
            .fetch_optional(self.database.pool())
            .await?;

        if found.is_none() {
            return Err(ServiceError::new(
                format!("{label} '{item_id}' does not exist"),
                "reference_not_found",
                "RBACService._EnsureItemExists",
            ));
        }

        Ok(())
    }

    async fn ensure_role_type_exists(&self, roletype_id: Uuid) -> ServiceResult<()> {
        let found = sqlx::query("SELECT 1 FROM role_types WHERE id = $1")
            .bind(roletype_id)
            .fetch_optional(self.database.pool())
            .await?;

        if found.is_none() {
            return Err(ServiceError::new(
                format!("role type '{roletype_id}' does not exist"),
                "reference_not_found",
                "RBACService._EnsureRoleTypeExists",
            ));
        }

        Ok(())
    }

    async fn operation_exists(&self, name: &str) -> ServiceResult<bool> {
        let found = sqlx::query("SELECT 1 FROM operations WHERE name = $1")
            .bind(name)
            .fetch_optional(self.database.pool())
            .await?;
        Ok(found.is_some())
    }

    // --------------------------------------------------------------- reading

    pub async fn roles_on_item(&self, item_id: Uuid) -> ServiceResult<Vec<RoleRow>> {
        self.read_roles("item_id = $1", item_id).await
    }

    pub async fn roles_of_subject(&self, subject_id: Uuid) -> ServiceResult<Vec<RoleRow>> {
        self.read_roles("subject_id = $1", subject_id).await
    }

    async fn read_roles(&self, where_clause: &str, id: Uuid) -> ServiceResult<Vec<RoleRow>> {
        let sql = format!(
            "SELECT id, item_id, subject_id, roletype_id, deputy, startdate, enddate \
               FROM roles WHERE {where_clause} ORDER BY id"
        );
        let rows = sqlx::query(&sql)
            .bind(id)
            .fetch_all(self.database.pool())
            .await?;

        Ok(rows.iter().map(read_role).collect())
    }

    pub async fn operation_names_of(&self, roletype_id: Uuid) -> ServiceResult<Vec<String>> {
        let rows = sqlx::query(
            "SELECT operation_name FROM role_type_operations \
              WHERE role_type_id = $1 ORDER BY operation_name",
        )
        .bind(roletype_id)
        .fetch_all(self.database.pool())
        .await?;

        Ok(rows.iter().map(|row| row.get(0)).collect())
    }

    pub async fn all_operations(&self) -> ServiceResult<Vec<OperationRow>> {
        let rows = sqlx::query("SELECT name, description FROM operations ORDER BY name")
            .fetch_all(self.database.pool())
            .await?;

        Ok(rows
            .iter()
            .map(|row| OperationRow {
                name: row.get(0),
                description: optional_text(row, 1),
            })
            .collect())
    }

    pub async fn operation_by_name(&self, name: &str) -> ServiceResult<Option<OperationRow>> {
        let row = sqlx::query("SELECT name, description FROM operations WHERE name = $1")
            .bind(name)
            .fetch_optional(self.database.pool())
            .await?;

        Ok(row.map(|row| OperationRow {
            name: row.get(0),
            description: optional_text(&row, 1),
        }))
    }

    pub async fn all_role_types(&self) -> ServiceResult<Vec<RoleTypeRow>> {
        let rows = sqlx::query("SELECT id, name, parent_id FROM role_types ORDER BY name")
            .fetch_all(self.database.pool())
            .await?;

        Ok(rows
            .iter()
            .map(|row| RoleTypeRow {
                id: row.get(0),
                name: optional_text(row, 1),
                parent_id: optional_uuid(row, 2),
            })
            .collect())
    }

    // ------------------------------------------------- effective permissions

    /// Base query over valid roles joined with their operations.
    ///
    /// The join, the validity rule and the subject existence rule live here
    /// once, so no caller can forget one of them. Each caller adds its own
    /// filters and can be optimized separately.
    const ROLE_OPERATION_SQL: &'static str =
        "SELECT r.id, r.item_id, r.subject_id, r.roletype_id, o.name \
           FROM roles r \
           JOIN role_type_operations rto ON rto.role_type_id = r.roletype_id \
           JOIN operations o ON o.name = rto.operation_name \
          WHERE (r.startdate IS NULL OR r.startdate <= $1) \
            AND (r.enddate   IS NULL OR r.enddate   >= $1) \
            AND EXISTS (SELECT 1 FROM items i WHERE i.id = r.subject_id)";

    /// Valid roles on `item_ids` with their operation.
    ///
    /// Every public method funnels through here, so the definition of an
    /// effective permission exists exactly once. A role whose `subject_id` does
    /// not exist as an item grants nothing; the database enforces that with a
    /// foreign key, and the query repeats it so a damaged schema cannot open a
    /// hole.
    async fn effective_rows(
        &self,
        item_ids: &[Uuid],
        now: NaiveDateTime,
        subject_ids: Option<&[Uuid]>,
        operation_names: Option<&[String]>,
    ) -> ServiceResult<Vec<EffectiveRow>> {
        if item_ids.is_empty() {
            return Ok(Vec::new());
        }
        if matches!(subject_ids, Some(ids) if ids.is_empty()) {
            return Ok(Vec::new());
        }
        if matches!(operation_names, Some(names) if names.is_empty()) {
            return Ok(Vec::new());
        }

        // The parameter positions are assigned in the order the filters are
        // added, so a gap can never appear. A fixed `$4` for the operation set
        // would leave `$3` unbound whenever the subject filter is absent, and
        // PostgreSQL rejects that at run time as a bind mismatch.
        let mut sql = format!("{} AND r.item_id = ANY($2::uuid[])", Self::ROLE_OPERATION_SQL);
        let mut next = 3;
        if subject_ids.is_some() {
            sql.push_str(&format!(" AND r.subject_id = ANY(${next}::uuid[])"));
            next += 1;
        }
        if operation_names.is_some() {
            sql.push_str(&format!(" AND o.name = ANY(${next}::text[])"));
        }

        let mut query = sqlx::query(&sql).bind(now).bind(item_ids);
        if let Some(ids) = subject_ids {
            query = query.bind(ids);
        }
        if let Some(names) = operation_names {
            query = query.bind(names);
        }

        let rows = query.fetch_all(self.database.pool()).await?;

        Ok(rows
            .iter()
            .map(|row| EffectiveRow {
                role_id: row.get(0),
                item_id: row.get(1),
                subject_id: row.get(2),
                roletype_id: row.get(3),
                operation: row.get(4),
            })
            .collect())
    }

    /// Items whose roles count for `item_id` at `scope`.
    async fn authorization_item_ids(
        &self,
        item_id: Uuid,
        scope: PermissionScope,
        now: NaiveDateTime,
    ) -> ServiceResult<Vec<Uuid>> {
        match scope {
            PermissionScope::Direct => Ok(vec![item_id]),
            PermissionScope::Ancestors => self.items.ancestor_ids(item_id).await,
            PermissionScope::Containers => {
                self.items.ancestor_ids_of_containers(item_id, now).await
            }
        }
    }

    /// Map each requested item to the identifiers its lookup covers.
    ///
    /// Set based: the paths of all requested items are read in one query, the
    /// valid links of all of them in another, and the container paths in a
    /// third. The number of statements does not grow with the number of items.
    async fn authorization_item_ids_many(
        &self,
        item_ids: &[Uuid],
        scope: PermissionScope,
        now: NaiveDateTime,
    ) -> ServiceResult<HashMap<Uuid, Vec<Uuid>>> {
        let mut result: HashMap<Uuid, Vec<Uuid>> = HashMap::new();
        if item_ids.is_empty() {
            return Ok(result);
        }

        if scope == PermissionScope::Direct {
            for item_id in item_ids {
                result.insert(*item_id, vec![*item_id]);
            }
            return Ok(result);
        }

        // 1) paths of the requested items, one query. A path is trusted only
        //    when it parses and ends with the item itself; otherwise the tree is
        //    walked through parent_id.
        let path_rows = sqlx::query("SELECT id, path FROM items WHERE id = ANY($1::uuid[])")
            .bind(item_ids)
            .fetch_all(self.database.pool())
            .await?;

        let mut paths: HashMap<Uuid, Option<String>> = HashMap::new();
        for row in &path_rows {
            paths.insert(row.get(0), optional_text(row, 1));
        }

        for item_id in item_ids {
            let parsed = ItemService::parse_path(
                paths.get(item_id).and_then(|path| path.as_deref()),
                *item_id,
            );
            let covered = match parsed {
                Some(ids) => ids,
                None => self.items.ancestor_ids(*item_id).await?,
            };
            result.insert(*item_id, covered);
        }

        if scope == PermissionScope::Ancestors {
            return Ok(result);
        }

        // 2) valid links whose content is one of the requested items, one query
        let link_rows = sqlx::query(
            "SELECT item_id, container_id FROM links \
              WHERE item_id = ANY($1::uuid[]) \
                AND (startdate IS NULL OR startdate <= $2) \
                AND (enddate   IS NULL OR enddate   >= $2)",
        )
        .bind(item_ids)
        .bind(now)
        .fetch_all(self.database.pool())
        .await?;

        let mut containers_by_item: HashMap<Uuid, Vec<Uuid>> = HashMap::new();
        let mut all_containers: Vec<Uuid> = Vec::new();
        for row in &link_rows {
            let item_id: Uuid = row.get(0);
            let container_id: Option<Uuid> = row.get(1);
            let Some(container_id) = container_id else {
                continue;
            };

            containers_by_item
                .entry(item_id)
                .or_default()
                .push(container_id);
            if !all_containers.contains(&container_id) {
                all_containers.push(container_id);
            }
        }

        if all_containers.is_empty() {
            return Ok(result);
        }

        // 3) paths of the containers, one query
        let container_rows = sqlx::query("SELECT id, path FROM items WHERE id = ANY($1::uuid[])")
            .bind(&all_containers)
            .fetch_all(self.database.pool())
            .await?;

        let mut container_paths: HashMap<Uuid, Option<String>> = HashMap::new();
        for row in &container_rows {
            container_paths.insert(row.get(0), optional_text(row, 1));
        }

        for (item_id, container_ids) in containers_by_item {
            let covered = result.entry(item_id).or_default();
            for container_id in container_ids {
                match container_paths.get(&container_id).and_then(|path| path.as_ref()) {
                    Some(path) => {
                        for part in path.split('/') {
                            if let Ok(ancestor_id) = Uuid::parse_str(part) {
                                if !covered.contains(&ancestor_id) {
                                    covered.push(ancestor_id);
                                }
                            }
                        }
                    }
                    None => {
                        if !covered.contains(&container_id) {
                            covered.push(container_id);
                        }
                    }
                }
            }
        }

        Ok(result)
    }

    // ----------------------------------------------------------- permissions

    /// Every operation granted on `item_id`, with the roles behind it.
    pub async fn operations_for_item(&self, item_id: Uuid) -> ServiceResult<Vec<OperationGrant>> {
        let now = now();
        let rows = self.effective_rows(&[item_id], now, None, None).await?;
        Ok(group_grants(&rows))
    }

    /// Whether `operation_name` is granted on `item_id` at `scope`.
    ///
    /// This is a **search** over the permission set, not an authorization
    /// decision: `subject_id` is optional and, when omitted, the answer is
    /// "granted to anyone". Use [`RbacService::authorize`] when the question is
    /// about one concrete subject.
    pub async fn is_granted(
        &self,
        item_id: Uuid,
        operation_name: &str,
        scope: PermissionScope,
        subject_id: Option<Uuid>,
    ) -> ServiceResult<bool> {
        let now = now();
        let item_ids = self.authorization_item_ids(item_id, scope, now).await?;

        let subjects = subject_id.map(|id| vec![id]);
        let operations = vec![operation_name.to_string()];
        let rows = self
            .effective_rows(
                &item_ids,
                now,
                subjects.as_deref(),
                Some(operations.as_slice()),
            )
            .await?;

        Ok(!rows.is_empty())
    }

    /// Operations granted on `item_id` to the roles held by `subject_id`.
    ///
    /// Orientation is always `subject -> operation -> item`: the subject is the
    /// actor, the item is the object acted upon.
    pub async fn operations_for_subject_on_item(
        &self,
        item_id: Uuid,
        subject_id: Uuid,
        scope: PermissionScope,
    ) -> ServiceResult<HashSet<String>> {
        let now = now();
        let item_ids = self.authorization_item_ids(item_id, scope, now).await?;
        let rows = self
            .effective_rows(&item_ids, now, Some(&[subject_id]), None)
            .await?;

        Ok(rows.into_iter().map(|row| row.operation).collect())
    }

    // ------------------------------------------------------ search directions

    /// Subjects that hold a role on `item_id`, with their operations.
    pub async fn subjects_on_item(
        &self,
        item_id: Uuid,
        subject_type_id: Option<Uuid>,
        scope: PermissionScope,
        operation_names: Option<&[String]>,
    ) -> ServiceResult<Vec<SubjectGrant>> {
        let now = now();
        let item_ids = self.authorization_item_ids(item_id, scope, now).await?;
        let rows = self
            .effective_rows(&item_ids, now, None, operation_names)
            .await?;

        let mut grouped: HashMap<Uuid, HashSet<String>> = HashMap::new();
        for row in rows {
            grouped
                .entry(row.subject_id)
                .or_default()
                .insert(row.operation);
        }

        if let Some(type_id) = subject_type_id {
            grouped = self.filter_subjects_by_type(grouped, type_id).await?;
        }

        let mut result: Vec<SubjectGrant> = grouped
            .into_iter()
            .map(|(subject_id, operations)| {
                let mut operations: Vec<String> = operations.into_iter().collect();
                operations.sort();
                SubjectGrant {
                    subject_id,
                    operations,
                }
            })
            .collect();
        result.sort_by_key(|grant| grant.subject_id);
        Ok(result)
    }

    async fn filter_subjects_by_type(
        &self,
        grouped: HashMap<Uuid, HashSet<String>>,
        subject_type_id: Uuid,
    ) -> ServiceResult<HashMap<Uuid, HashSet<String>>> {
        if grouped.is_empty() {
            return Ok(HashMap::new());
        }

        let ids: Vec<Uuid> = grouped.keys().copied().collect();
        let rows = sqlx::query("SELECT id FROM items WHERE id = ANY($1::uuid[]) AND type_id = $2")
            .bind(&ids)
            .bind(subject_type_id)
            .fetch_all(self.database.pool())
            .await?;

        let allowed: HashSet<Uuid> = rows.iter().map(|row| row.get(0)).collect();
        Ok(grouped
            .into_iter()
            .filter(|(subject_id, _)| allowed.contains(subject_id))
            .collect())
    }

    /// Items `subject_id` holds a role on, with the operations granted.
    ///
    /// The order of operations matters and is fixed: find the valid roles of the
    /// subject, find the operations those roles provide, derive the set of items
    /// according to `scope`, apply the type filter to the resulting items, drop
    /// duplicates. Filtering by type before the derivation would lose
    /// permissions granted on an item of a different type than the requested
    /// result type.
    pub async fn items_of_subject(
        &self,
        subject_id: Uuid,
        item_type_id: Option<Uuid>,
        scope: PermissionScope,
        operation_names: Option<&[String]>,
    ) -> ServiceResult<Vec<ItemGrant>> {
        let now = now();

        if matches!(operation_names, Some(names) if names.is_empty()) {
            return Ok(Vec::new());
        }

        // `$1` is the reference time, `$2` the subject and `$3` the optional
        // operation set. The positions are fixed, so the bind order below always
        // matches the statement.
        let mut sql = format!("{} AND r.subject_id = $2", Self::ROLE_OPERATION_SQL);
        if operation_names.is_some() {
            sql.push_str(" AND o.name = ANY($3::text[])");
        }

        let mut query = sqlx::query(&sql).bind(now).bind(subject_id);
        if let Some(names) = operation_names {
            query = query.bind(names);
        }

        let rows = query.fetch_all(self.database.pool()).await?;

        let mut direct: HashMap<Uuid, HashSet<String>> = HashMap::new();
        for row in &rows {
            let item_id: Uuid = row.get(1);
            let operation: String = row.get(4);
            direct.entry(item_id).or_default().insert(operation);
        }

        let mut derived = if scope == PermissionScope::Direct {
            direct
        } else {
            self.derive_items(direct, scope, now).await?
        };

        if let Some(type_id) = item_type_id {
            derived = self.filter_items_by_type(derived, type_id).await?;
        }

        let mut result: Vec<ItemGrant> = derived
            .into_iter()
            .map(|(item_id, operations)| {
                let mut operations: Vec<String> = operations.into_iter().collect();
                operations.sort();
                ItemGrant {
                    item_id,
                    operations,
                }
            })
            .collect();
        result.sort_by_key(|grant| grant.item_id);
        Ok(result)
    }

    /// Expand `role_item -> operations` to the items the scope covers.
    ///
    /// `ANCESTORS`: a role on an item also grants on its descendants.
    /// `CONTAINERS`: additionally, a role on a container grants on the items
    /// linked into it.
    ///
    /// The operations of the containers are frozen into a snapshot before the
    /// walk. Reading them from the result while writing into it would let a
    /// permission obtained through one link travel through the next link, and
    /// the outcome would depend on the order of the rows. With a snapshot the
    /// walk crosses at most one link per path, whatever the order.
    async fn derive_items(
        &self,
        direct: HashMap<Uuid, HashSet<String>>,
        scope: PermissionScope,
        now: NaiveDateTime,
    ) -> ServiceResult<HashMap<Uuid, HashSet<String>>> {
        if direct.is_empty() {
            return Ok(HashMap::new());
        }

        let mut result = direct.clone();

        // 1) descendants of every item the subject has a role on, in one query.
        let ids: Vec<Uuid> = direct.keys().copied().collect();
        let path_rows = sqlx::query("SELECT id, path FROM items WHERE id = ANY($1::uuid[])")
            .bind(&ids)
            .fetch_all(self.database.pool())
            .await?;

        let mut role_items: HashMap<Uuid, Option<String>> = HashMap::new();
        for row in &path_rows {
            role_items.insert(row.get(0), optional_text(row, 1));
        }

        // A prefix is used only when the stored path is trustworthy. A broken
        // path would otherwise match unrelated rows and grant access.
        let mut prefixes: Vec<(String, HashSet<String>)> = Vec::new();
        for (item_id, operations) in &direct {
            let stored = role_items.get(item_id).and_then(|path| path.as_deref());
            if ItemService::parse_path(stored, *item_id).is_none() {
                continue;
            }
            prefixes.push((format!("{}/", stored.unwrap()), operations.clone()));
        }

        if !prefixes.is_empty() {
            let patterns: Vec<String> = prefixes
                .iter()
                .map(|(prefix, _)| format!("{prefix}%"))
                .collect();

            let descendant_rows = sqlx::query("SELECT id, path FROM items WHERE path LIKE ANY($1::text[])")
                .bind(&patterns)
                .fetch_all(self.database.pool())
                .await?;

            for row in &descendant_rows {
                let descendant_id: Uuid = row.get(0);
                let descendant_path: Option<String> = row.get(1);
                let Some(descendant_path) = descendant_path else {
                    continue;
                };

                for (prefix, operations) in &prefixes {
                    if descendant_path.starts_with(prefix) {
                        result
                            .entry(descendant_id)
                            .or_default()
                            .extend(operations.iter().cloned());
                    }
                }
            }
        }

        if scope == PermissionScope::Ancestors {
            return Ok(result);
        }

        // 2) members of every container in the derived set, through valid links.
        let snapshot: HashMap<Uuid, Vec<String>> = result
            .iter()
            .map(|(item_id, operations)| {
                (*item_id, operations.iter().cloned().collect::<Vec<_>>())
            })
            .collect();

        let container_ids: Vec<Uuid> = snapshot.keys().copied().collect();
        let link_rows = sqlx::query(
            "SELECT item_id, container_id FROM links \
              WHERE container_id = ANY($1::uuid[]) \
                AND (startdate IS NULL OR startdate <= $2) \
                AND (enddate   IS NULL OR enddate   >= $2)",
        )
        .bind(&container_ids)
        .bind(now)
        .fetch_all(self.database.pool())
        .await?;

        for row in &link_rows {
            let member_id: Option<Uuid> = row.get(0);
            let container_id: Uuid = row.get(1);
            let Some(member_id) = member_id else {
                continue;
            };

            let Some(operations) = snapshot.get(&container_id) else {
                continue;
            };

            result
                .entry(member_id)
                .or_default()
                .extend(operations.iter().cloned());
        }

        Ok(result)
    }

    async fn filter_items_by_type(
        &self,
        grouped: HashMap<Uuid, HashSet<String>>,
        item_type_id: Uuid,
    ) -> ServiceResult<HashMap<Uuid, HashSet<String>>> {
        if grouped.is_empty() {
            return Ok(HashMap::new());
        }

        let ids: Vec<Uuid> = grouped.keys().copied().collect();
        let rows = sqlx::query("SELECT id FROM items WHERE id = ANY($1::uuid[]) AND type_id = $2")
            .bind(&ids)
            .bind(item_type_id)
            .fetch_all(self.database.pool())
            .await?;

        let allowed: HashSet<Uuid> = rows.iter().map(|row| row.get(0)).collect();
        Ok(grouped
            .into_iter()
            .filter(|(item_id, _)| allowed.contains(item_id))
            .collect())
    }

    // ------------------------------------------------------------- lookups

    /// Identifiers of items on which `subject_id` may do `operation_name`.
    pub async fn lookup_items(
        &self,
        subject_id: Uuid,
        operation_name: &str,
        item_type_id: Option<Uuid>,
        scope: PermissionScope,
    ) -> ServiceResult<HashSet<Uuid>> {
        let operations = vec![operation_name.to_string()];
        let grants = self
            .items_of_subject(subject_id, item_type_id, scope, Some(&operations))
            .await?;

        Ok(grants.into_iter().map(|grant| grant.item_id).collect())
    }

    /// Identifiers of subjects that may do `operation_name` on `item_id`.
    pub async fn lookup_subjects(
        &self,
        item_id: Uuid,
        operation_name: &str,
        subject_type_id: Option<Uuid>,
        scope: PermissionScope,
    ) -> ServiceResult<HashSet<Uuid>> {
        let operations = vec![operation_name.to_string()];
        let grants = self
            .subjects_on_item(item_id, subject_type_id, scope, Some(&operations))
            .await?;

        Ok(grants.into_iter().map(|grant| grant.subject_id).collect())
    }

    // ---------------------------------------------------------- pagination

    pub fn paginate<T: Clone>(values: &[T], limit: usize, offset: usize) -> Page<T> {
        Page {
            total: values.len(),
            limit,
            offset,
            items: values.iter().skip(offset).take(limit).cloned().collect(),
        }
    }

    pub async fn items_of_subject_page(
        &self,
        subject_id: Uuid,
        item_type_id: Option<Uuid>,
        scope: PermissionScope,
        operation_names: Option<&[String]>,
        limit: usize,
        offset: usize,
    ) -> ServiceResult<Page<ItemGrant>> {
        let grants = self
            .items_of_subject(subject_id, item_type_id, scope, operation_names)
            .await?;
        Ok(Self::paginate(&grants, limit, offset))
    }

    pub async fn subjects_on_item_page(
        &self,
        item_id: Uuid,
        subject_type_id: Option<Uuid>,
        scope: PermissionScope,
        operation_names: Option<&[String]>,
        limit: usize,
        offset: usize,
    ) -> ServiceResult<Page<SubjectGrant>> {
        let grants = self
            .subjects_on_item(item_id, subject_type_id, scope, operation_names)
            .await?;
        Ok(Self::paginate(&grants, limit, offset))
    }

    // ---------------------------------------------------------- authorization

    /// Decide `operation_name` for many items in one round trip.
    ///
    /// `subject_id` is **required**: an authorization decision is always about
    /// one subject. Without it the query would silently match roles of other
    /// subjects and grant access, so a missing subject is a validation error,
    /// not "no filter".
    pub async fn authorize_many(
        &self,
        item_ids: &[Uuid],
        operation_name: &str,
        scope: PermissionScope,
        subject_id: Option<Uuid>,
        explain: bool,
    ) -> ServiceResult<AuthorizationResult> {
        let Some(subject_id) = subject_id else {
            return Err(ServiceError::new(
                "subject_id is required for an authorization decision",
                "subject_required",
                "RBACService.AuthorizeMany",
            ));
        };

        let mut requested: Vec<Uuid> = Vec::new();
        for item_id in item_ids {
            if !requested.contains(item_id) {
                requested.push(*item_id);
            }
        }

        if requested.is_empty() || operation_name.is_empty() {
            return Ok(AuthorizationResult {
                operation: operation_name.to_string(),
                scope,
                allowed: Vec::new(),
                denied: requested,
                grants: Vec::new(),
            });
        }

        let now = now();
        let covered = self
            .authorization_item_ids_many(&requested, scope, now)
            .await?;

        let mut all_ids: Vec<Uuid> = Vec::new();
        for ids in covered.values() {
            for id in ids {
                if !all_ids.contains(id) {
                    all_ids.push(*id);
                }
            }
        }

        let operations = vec![operation_name.to_string()];
        let rows = self
            .effective_rows(&all_ids, now, Some(&[subject_id]), Some(&operations))
            .await?;

        let granting_ids: HashSet<Uuid> = rows.iter().map(|row| row.item_id).collect();
        let allowed: Vec<Uuid> = requested
            .iter()
            .filter(|item_id| {
                covered
                    .get(item_id)
                    .map(|ids| ids.iter().any(|id| granting_ids.contains(id)))
                    .unwrap_or(false)
            })
            .copied()
            .collect();
        let denied: Vec<Uuid> = requested
            .iter()
            .filter(|item_id| !allowed.contains(item_id))
            .copied()
            .collect();

        let grants = if explain && !allowed.is_empty() {
            group_grants(&rows)
        } else {
            Vec::new()
        };

        Ok(AuthorizationResult {
            operation: operation_name.to_string(),
            scope,
            allowed,
            denied,
            grants,
        })
    }

    /// Decide `operation_name` for a single item and one subject.
    pub async fn authorize(
        &self,
        item_id: Uuid,
        operation_name: &str,
        scope: PermissionScope,
        subject_id: Option<Uuid>,
        explain: bool,
    ) -> ServiceResult<AuthorizationResult> {
        self.authorize_many(&[item_id], operation_name, scope, subject_id, explain)
            .await
    }

    /// Decide many `(subject, operation)` pairs on one item.
    ///
    /// This is the shape an application needs when it renders one record and
    /// asks several questions about it. All pairs are answered with one query,
    /// so the cost does not grow with the number of pairs.
    pub async fn authorize_pairs(
        &self,
        item_id: Uuid,
        queries: &[PermissionQuery],
        scope: PermissionScope,
        explain: bool,
    ) -> ServiceResult<PairsAuthorizationResult> {
        if queries.is_empty() {
            return Ok(PairsAuthorizationResult {
                item_id,
                scope,
                decisions: Vec::new(),
            });
        }

        let now = now();
        let item_ids = self.authorization_item_ids(item_id, scope, now).await?;

        let mut subject_ids: Vec<Uuid> = Vec::new();
        let mut operation_names: Vec<String> = Vec::new();
        for query in queries {
            if !subject_ids.contains(&query.subject_id) {
                subject_ids.push(query.subject_id);
            }
            if !operation_names.contains(&query.operation) {
                operation_names.push(query.operation.clone());
            }
        }

        let rows = self
            .effective_rows(
                &item_ids,
                now,
                Some(&subject_ids),
                Some(&operation_names),
            )
            .await?;

        let mut decisions = Vec::with_capacity(queries.len());
        for query in queries {
            let matching: Vec<&EffectiveRow> = rows
                .iter()
                .filter(|row| {
                    row.subject_id == query.subject_id && row.operation == query.operation
                })
                .collect();

            let grants = if explain && !matching.is_empty() {
                let owned: Vec<EffectiveRow> = matching.iter().map(|row| (*row).clone()).collect();
                group_grants(&owned)
            } else {
                Vec::new()
            };

            decisions.push(PermissionDecision {
                subject_id: query.subject_id,
                operation: query.operation.clone(),
                allowed: !matching.is_empty(),
                grants,
            });
        }

        Ok(PairsAuthorizationResult {
            item_id,
            scope,
            decisions,
        })
    }

    // -------------------------------------------------------------- explain

    /// Every path that grants an operation to a subject on an item.
    ///
    /// The candidate set is the same one [`RbacService::authorize`] uses, so the
    /// result is non-empty exactly when the decision is positive. One record per
    /// source role and path, so a permission derived from several roles or
    /// containers is visible in full.
    pub async fn explain(
        &self,
        subject_id: Uuid,
        item_id: Uuid,
        operation_name: &str,
        scope: PermissionScope,
    ) -> ServiceResult<Vec<EffectivePermission>> {
        let now = now();
        let item_ids = self.authorization_item_ids(item_id, scope, now).await?;

        let operations = vec![operation_name.to_string()];
        let rows = self
            .effective_rows(&item_ids, now, Some(&[subject_id]), Some(&operations))
            .await?;

        if rows.is_empty() {
            return Ok(Vec::new());
        }

        // Which containers are directly linked to the evaluated item, so a role
        // on a container can be classified as CONTAINER rather than ANCESTOR.
        let container_rows = sqlx::query(
            "SELECT container_id FROM links \
              WHERE item_id = $1 \
                AND (startdate IS NULL OR startdate <= $2) \
                AND (enddate   IS NULL OR enddate   >= $2)",
        )
        .bind(item_id)
        .bind(now)
        .fetch_all(self.database.pool())
        .await?;

        let containers: HashSet<Uuid> = container_rows
            .iter()
            .filter_map(|row| row.try_get::<Option<Uuid>, _>(0).ok().flatten())
            .collect();

        let ancestors: HashSet<Uuid> = self
            .items
            .ancestor_ids(item_id)
            .await?
            .into_iter()
            .collect();

        let mut result = Vec::new();
        let mut seen: HashSet<(Uuid, Uuid, PermissionPath)> = HashSet::new();

        for row in rows {
            let path = classify_path(row.item_id, item_id, &ancestors, &containers);
            if !seen.insert((row.role_id, row.item_id, path)) {
                continue;
            }

            result.push(EffectivePermission {
                subject_id: row.subject_id,
                item_id,
                operation_name: row.operation.clone(),
                role_id: Some(row.role_id),
                roletype_id: Some(row.roletype_id),
                granted_on_item_id: Some(row.item_id),
                path,
            });
        }

        Ok(result)
    }
}

fn classify_path(
    granted_on: Uuid,
    evaluated: Uuid,
    ancestors: &HashSet<Uuid>,
    containers: &HashSet<Uuid>,
) -> PermissionPath {
    if granted_on == evaluated {
        return PermissionPath::Direct;
    }
    if containers.contains(&granted_on) {
        return PermissionPath::Container;
    }
    if ancestors.contains(&granted_on) {
        return PermissionPath::Ancestor;
    }
    // A role on an ancestor of a container: the item is not an ancestor of the
    // evaluated item, but it is reachable through a container.
    PermissionPath::ContainerAncestor
}

fn read_role(row: &PgRow) -> RoleRow {
    RoleRow {
        id: row.get(0),
        item_id: row.get(1),
        subject_id: row.get(2),
        roletype_id: row.get(3),
        deputy: row.try_get::<Option<bool>, _>(4).ok().flatten(),
        startdate: optional_timestamp(row, 5),
        enddate: optional_timestamp(row, 6),
    }
}

/// Group effective rows into one grant per operation.
fn group_grants(rows: &[EffectiveRow]) -> Vec<OperationGrant> {
    let mut grouped: HashMap<String, Vec<&EffectiveRow>> = HashMap::new();
    for row in rows {
        grouped.entry(row.operation.clone()).or_default().push(row);
    }

    let mut result: Vec<OperationGrant> = grouped
        .into_iter()
        .map(|(operation, rows)| {
            let mut role_ids: Vec<Uuid> = rows.iter().map(|row| row.role_id).collect();
            role_ids.sort();
            role_ids.dedup();

            let mut roletype_ids: Vec<Uuid> = rows.iter().map(|row| row.roletype_id).collect();
            roletype_ids.sort();
            roletype_ids.dedup();

            let mut subject_ids: Vec<Uuid> = rows.iter().map(|row| row.subject_id).collect();
            subject_ids.sort();
            subject_ids.dedup();

            let mut item_ids: Vec<Uuid> = rows.iter().map(|row| row.item_id).collect();
            item_ids.sort();
            item_ids.dedup();

            OperationGrant {
                operation,
                role_ids,
                roletype_ids,
                subject_ids,
                item_ids,
            }
        })
        .collect();

    result.sort_by(|left, right| left.operation.cmp(&right.operation));
    result
}

