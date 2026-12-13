//! Items, their types and the links between them.
//!
//! `parent_id` is authoritative and `path` is derived from it. Both are written
//! only by [`ItemService::create_item`] and [`ItemService::move_item`], which
//! enforce the cycle and path rules. Everything else refuses to touch them,
//! otherwise the forward and reverse hierarchy lookups would disagree and a
//! permission could be derived from a stale path.
//!
//! The rules mirror `ItemService` of the Python implementation line by line.
//! They are not an interpretation: the conformance contract checks both
//! implementations against the same expectations.

use chrono::NaiveDateTime;
use sqlx::Row;
use uuid::Uuid;

use crate::data::{optional_text, optional_timestamp, optional_uuid, Database};
use crate::domain::{ServiceError, ServiceResult, TopologyProblem};

#[derive(Debug, Clone)]
pub struct ItemRow {
    pub id: Uuid,
    pub path: Option<String>,
    pub parent_id: Option<Uuid>,
    pub type_id: Option<Uuid>,
    pub created: Option<NaiveDateTime>,
    pub lastchange: Option<NaiveDateTime>,
}

pub struct ItemService {
    database: Database,
}

impl ItemService {
    pub fn new(database: Database) -> Self {
        Self { database }
    }

    /// Refuse a payload that tries to write the tree position directly.
    ///
    /// Every write path funnels through here, so a caller cannot reach the
    /// columns through an extra value, a CLI payload or an input model.
    pub fn reject_tree_attributes(
        attributes: &[String],
        location: &'static str,
    ) -> ServiceResult<()> {
        for attribute in attributes {
            if attribute == "parent_id" {
                return Err(ServiceError::new(
                    "parent_id must be changed through ItemService.Move",
                    "tree_use_move",
                    location,
                ));
            }
            if attribute == "path" {
                return Err(ServiceError::new(
                    "path is derived and cannot be set directly",
                    "tree_path_readonly",
                    location,
                ));
            }
        }
        Ok(())
    }

    // ------------------------------------------------------------------ items

    pub async fn get_item(&self, id: Uuid) -> ServiceResult<Option<ItemRow>> {
        let row = sqlx::query(
            "SELECT id, path, parent_id, type_id, created, lastchange FROM items WHERE id = $1",
        )
        .bind(id)
        .fetch_optional(self.database.pool())
        .await?;

        Ok(row.map(|row| ItemRow {
            id: row.get(0),
            path: optional_text(&row, 1),
            parent_id: optional_uuid(&row, 2),
            type_id: optional_uuid(&row, 3),
            created: optional_timestamp(&row, 4),
            lastchange: optional_timestamp(&row, 5),
        }))
    }

    /// Create an item, computing its materialized path from its parent.
    ///
    /// A caller supplied `path` is ignored: the path is derived data and must
    /// not be forged.
    pub async fn create_item(
        &self,
        id: Option<Uuid>,
        type_id: Option<Uuid>,
        parent_id: Option<Uuid>,
    ) -> ServiceResult<ItemRow> {
        let item_id = id.unwrap_or_else(Uuid::new_v4);
        let mut transaction = self.database.pool().begin().await?;

        let path = self
            .compose_path(&mut transaction, item_id, parent_id)
            .await?;

        sqlx::query(
            "INSERT INTO items (id, path, parent_id, type_id, created, lastchange) \
             VALUES ($1, $2, $3, $4, now(), now())",
        )
        .bind(item_id)
        .bind(&path)
        .bind(parent_id)
        .bind(type_id)
        .execute(&mut *transaction)
        .await?;

        transaction.commit().await?;

        Ok(ItemRow {
            id: item_id,
            path: Some(path),
            parent_id,
            type_id,
            created: None,
            lastchange: None,
        })
    }

    async fn compose_path(
        &self,
        transaction: &mut sqlx::Transaction<'_, sqlx::Postgres>,
        item_id: Uuid,
        parent_id: Option<Uuid>,
    ) -> ServiceResult<String> {
        let Some(parent_id) = parent_id else {
            return Ok(item_id.to_string());
        };

        if parent_id == item_id {
            return Err(ServiceError::new(
                "an item cannot be its own parent",
                "tree_self_parent",
                "ItemService._composePath",
            ));
        }

        let row = sqlx::query("SELECT path FROM items WHERE id = $1")
            .bind(parent_id)
            .fetch_optional(&mut **transaction)
            .await?;

        let Some(row) = row else {
            return Err(ServiceError::new(
                format!("parent item '{parent_id}' does not exist"),
                "reference_not_found",
                "ItemService._composePath",
            ));
        };

        let parent_path: Option<String> = row.get(0);
        let parent_path = parent_path.unwrap_or_else(|| parent_id.to_string());
        Ok(format!("{parent_path}/{item_id}"))
    }

    /// Move an item under another parent and rewrite the paths below it.
    ///
    /// Cycles are refused: an item cannot become its own parent, nor be moved
    /// under its own descendant. The whole operation runs in one transaction.
    pub async fn move_item(
        &self,
        item_id: Uuid,
        new_parent_id: Option<Uuid>,
    ) -> ServiceResult<ItemRow> {
        let mut transaction = self.database.pool().begin().await?;

        let item = self
            .read_for_update(&mut transaction, item_id)
            .await?
            .ok_or_else(|| {
                ServiceError::new(
                    format!("item '{item_id}' does not exist"),
                    "reference_not_found",
                    "ItemService.Move",
                )
            })?;

        if new_parent_id == Some(item_id) {
            return Err(ServiceError::new(
                "an item cannot be its own parent",
                "tree_self_parent",
                "ItemService.Move",
            ));
        }

        let old_path = item.path.clone().unwrap_or_else(|| item_id.to_string());

        let new_path = match new_parent_id {
            None => item_id.to_string(),
            Some(parent_id) => {
                let parent = self
                    .read_for_update(&mut transaction, parent_id)
                    .await?
                    .ok_or_else(|| {
                        ServiceError::new(
                            format!("parent item '{parent_id}' does not exist"),
                            "reference_not_found",
                            "ItemService.Move",
                        )
                    })?;

                let parent_path = parent.path.unwrap_or_else(|| parent_id.to_string());
                if parent_path == old_path || parent_path.starts_with(&format!("{old_path}/")) {
                    return Err(ServiceError::new(
                        "an item cannot be moved under its own descendant",
                        "tree_cycle",
                        "ItemService.Move",
                    ));
                }

                format!("{parent_path}/{item_id}")
            }
        };

        sqlx::query("UPDATE items SET parent_id = $1, path = $2, lastchange = now() WHERE id = $3")
            .bind(new_parent_id)
            .bind(&new_path)
            .bind(item_id)
            .execute(&mut *transaction)
            .await?;

        // Rewrite every descendant path in one statement. `substring` keeps the
        // tail of the old path, so the shape below the moved node is preserved.
        sqlx::query(
            "UPDATE items \
                SET path = $1 || substring(path FROM $2), lastchange = now() \
              WHERE path LIKE $3",
        )
        .bind(&new_path)
        .bind((old_path.len() + 1) as i32)
        .bind(format!("{old_path}/%"))
        .execute(&mut *transaction)
        .await?;

        transaction.commit().await?;

        Ok(ItemRow {
            id: item_id,
            path: Some(new_path),
            parent_id: new_parent_id,
            type_id: item.type_id,
            created: item.created,
            lastchange: None,
        })
    }

    async fn read_for_update(
        &self,
        transaction: &mut sqlx::Transaction<'_, sqlx::Postgres>,
        id: Uuid,
    ) -> ServiceResult<Option<ItemRow>> {
        let row = sqlx::query(
            "SELECT id, path, parent_id, type_id, created, lastchange \
               FROM items WHERE id = $1 FOR UPDATE",
        )
        .bind(id)
        .fetch_optional(&mut **transaction)
        .await?;

        Ok(row.map(|row| ItemRow {
            id: row.get(0),
            path: optional_text(&row, 1),
            parent_id: optional_uuid(&row, 2),
            type_id: optional_uuid(&row, 3),
            created: optional_timestamp(&row, 4),
            lastchange: optional_timestamp(&row, 5),
        }))
    }

    /// Delete an item that nothing depends on.
    ///
    /// Refused when the item still has children, roles, links, or when another
    /// item uses it as its type. A delete must never leave an orphaned
    /// authorization record behind.
    pub async fn delete_safely(&self, item_id: Uuid) -> ServiceResult<()> {
        let mut transaction = self.database.pool().begin().await?;

        if self
            .read_for_update(&mut transaction, item_id)
            .await?
            .is_none()
        {
            return Err(ServiceError::new(
                format!("item '{item_id}' does not exist"),
                "reference_not_found",
                "ItemService.DeleteSafely",
            ));
        }

        let checks: [(&str, &'static str, &'static str); 5] = [
            (
                "SELECT 1 FROM items WHERE parent_id = $1 LIMIT 1",
                "item_has_children",
                "item still has children",
            ),
            (
                "SELECT 1 FROM roles WHERE item_id = $1 LIMIT 1",
                "item_has_roles",
                "item still has roles assigned on it",
            ),
            (
                "SELECT 1 FROM roles WHERE subject_id = $1 LIMIT 1",
                "item_is_subject",
                "item still holds roles as a subject",
            ),
            (
                "SELECT 1 FROM links WHERE item_id = $1 OR container_id = $1 LIMIT 1",
                "item_has_links",
                "item is still part of a link",
            ),
            (
                "SELECT 1 FROM items WHERE type_id = $1 LIMIT 1",
                "item_is_type",
                "item is still used as a type",
            ),
        ];

        for (sql, code, message) in checks {
            let found = sqlx::query(sql)
                .bind(item_id)
                .fetch_optional(&mut *transaction)
                .await?;
            if found.is_some() {
                return Err(ServiceError::new(message, code, "ItemService.DeleteSafely"));
            }
        }

        // A type is a joined-table subclass: its row in `item_types` carries a
        // foreign key to `items`, so the item row cannot be deleted while the
        // type row exists. Deleting a type therefore means deleting both, in
        // this order. Without this a type could never be removed, and a repeated
        // benchmark run would accumulate them.
        sqlx::query("DELETE FROM item_types WHERE id = $1")
            .bind(item_id)
            .execute(&mut *transaction)
            .await?;

        sqlx::query("DELETE FROM items WHERE id = $1")
            .bind(item_id)
            .execute(&mut *transaction)
            .await?;

        transaction.commit().await?;
        Ok(())
    }

    // ------------------------------------------------------------------- tree

    /// Identifiers of `item_id` and all its ancestors, nearest first.
    ///
    /// Read from the materialized `path`, so it is a single row lookup. The path
    /// is validated before it is trusted: a segment that is not a UUID, a path
    /// that does not end with the item itself, or a path with a repeated
    /// identifier all fall back to walking `parent_id`. A broken path must never
    /// widen the set of items whose roles count, because that would grant
    /// access.
    pub async fn ancestor_ids(&self, item_id: Uuid) -> ServiceResult<Vec<Uuid>> {
        let row = sqlx::query("SELECT id, path, parent_id FROM items WHERE id = $1")
            .bind(item_id)
            .fetch_optional(self.database.pool())
            .await?;

        let Some(row) = row else {
            return Ok(Vec::new());
        };

        let stored_id: Uuid = row.get(0);
        let stored_path: Option<String> = row.get(1);
        let stored_parent_id: Option<Uuid> = row.get(2);

        if let Some(parsed) = Self::parse_path(stored_path.as_deref(), stored_id) {
            return Ok(parsed);
        }

        self.walk_ancestors(stored_id, stored_parent_id).await
    }

    /// Parse a materialized path, or `None` when it cannot be trusted.
    pub fn parse_path(path: Option<&str>, item_id: Uuid) -> Option<Vec<Uuid>> {
        let path = path?;
        if path.is_empty() {
            return None;
        }

        let mut ids = Vec::new();
        for part in path.split('/') {
            ids.push(Uuid::parse_str(part).ok()?);
        }

        // The path must end with the item itself, otherwise it describes a
        // different row and cannot be used.
        if ids.last() != Some(&item_id) {
            return None;
        }

        // No duplicates: a repeated identifier means a cycle in the path.
        let mut unique = ids.clone();
        unique.sort();
        unique.dedup();
        if unique.len() != ids.len() {
            return None;
        }

        Some(ids)
    }

    async fn walk_ancestors(
        &self,
        item_id: Uuid,
        parent_id: Option<Uuid>,
    ) -> ServiceResult<Vec<Uuid>> {
        let mut result = vec![item_id];
        let mut seen = std::collections::HashSet::from([item_id]);
        let mut current = parent_id;

        while let Some(parent) = current {
            if !seen.insert(parent) {
                break;
            }
            result.push(parent);

            let row = sqlx::query("SELECT parent_id FROM items WHERE id = $1")
                .bind(parent)
                .fetch_optional(self.database.pool())
                .await?;
            current = row.and_then(|row| row.try_get::<Option<Uuid>, _>(0).ok().flatten());
        }

        Ok(result)
    }

    /// Ancestors of `item_id` plus ancestors of every valid container.
    ///
    /// Only links valid at `now` count. An expired link removes the path, it
    /// does not touch the role: roles and links are independent. `Link` is
    /// crossed at most once and only for the item itself.
    pub async fn ancestor_ids_of_containers(
        &self,
        item_id: Uuid,
        now: NaiveDateTime,
    ) -> ServiceResult<Vec<Uuid>> {
        let mut result = self.ancestor_ids(item_id).await?;

        let containers = sqlx::query(
            "SELECT container_id FROM links \
              WHERE item_id = $1 \
                AND (startdate IS NULL OR startdate <= $2) \
                AND (enddate   IS NULL OR enddate   >= $2)",
        )
        .bind(item_id)
        .bind(now)
        .fetch_all(self.database.pool())
        .await?;

        for row in containers {
            let container_id: Option<Uuid> = row.get(0);
            let Some(container_id) = container_id else {
                continue;
            };

            for ancestor_id in self.ancestor_ids(container_id).await? {
                if !result.contains(&ancestor_id) {
                    result.push(ancestor_id);
                }
            }
        }

        Ok(result)
    }

    // --------------------------------------------------------------- topology

    /// Report items whose materialized path does not match `parent_id`.
    ///
    /// An empty list means the tree is consistent. The service refuses to start
    /// when this returns anything, because the authorization queries read `path`
    /// and a stale path would make the forward and reverse lookups disagree.
    pub async fn check_paths(&self) -> ServiceResult<Vec<TopologyProblem>> {
        let rows = sqlx::query("SELECT id, parent_id, path FROM items")
            .fetch_all(self.database.pool())
            .await?;

        let mut items: std::collections::HashMap<Uuid, (Option<Uuid>, Option<String>)> =
            std::collections::HashMap::new();
        for row in &rows {
            let id: Uuid = row.get(0);
            items.insert(id, (optional_uuid(row, 1), optional_text(row, 2)));
        }

        let mut problems = Vec::new();
        for (id, (parent_id, path)) in &items {
            match Self::expected_path(&items, *id, *parent_id) {
                None => problems.push(TopologyProblem {
                    item_id: *id,
                    stored: path.clone(),
                    expected: None,
                    reason: "cycle or missing ancestor",
                }),
                Some(expected) if path.as_deref() != Some(expected.as_str()) => {
                    problems.push(TopologyProblem {
                        item_id: *id,
                        stored: path.clone(),
                        expected: Some(expected),
                        reason: "path does not match parent_id",
                    })
                }
                Some(_) => {}
            }
        }

        Ok(problems)
    }

    fn expected_path(
        items: &std::collections::HashMap<Uuid, (Option<Uuid>, Option<String>)>,
        item_id: Uuid,
        parent_id: Option<Uuid>,
    ) -> Option<String> {
        let mut parts = vec![item_id.to_string()];
        let mut seen = std::collections::HashSet::from([item_id]);
        let mut current = parent_id;

        while let Some(parent) = current {
            if !seen.insert(parent) {
                return None;
            }
            parts.push(parent.to_string());

            let Some((next_parent, _)) = items.get(&parent) else {
                return None;
            };
            current = *next_parent;
        }

        parts.reverse();
        Some(parts.join("/"))
    }

    /// Recompute every materialized path from `parent_id`.
    ///
    /// Intended for historical data written before paths were guaranteed. It
    /// walks the tree from the roots down, so a broken path is replaced by a
    /// correct one. Cycles are detected and reported instead of being followed.
    pub async fn repair_paths(&self) -> ServiceResult<(usize, Vec<Uuid>, Vec<Uuid>)> {
        let rows = sqlx::query("SELECT id, parent_id, path FROM items")
            .fetch_all(self.database.pool())
            .await?;

        let mut items: std::collections::HashMap<Uuid, (Option<Uuid>, Option<String>)> =
            std::collections::HashMap::new();
        for row in &rows {
            let id: Uuid = row.get(0);
            items.insert(id, (optional_uuid(row, 1), optional_text(row, 2)));
        }

        let mut children: std::collections::HashMap<Uuid, Vec<Uuid>> =
            std::collections::HashMap::new();
        let mut roots = Vec::new();
        for (id, (parent_id, _)) in &items {
            match parent_id {
                Some(parent) if items.contains_key(parent) => {
                    children.entry(*parent).or_default().push(*id);
                }
                _ => roots.push(*id),
            }
        }

        let mut repaired = 0usize;
        let mut cycles = Vec::new();
        let mut visited = std::collections::HashSet::new();
        let mut stack: Vec<(Uuid, String)> =
            roots.iter().map(|id| (*id, id.to_string())).collect();

        let mut transaction = self.database.pool().begin().await?;

        while let Some((id, path)) = stack.pop() {
            if !visited.insert(id) {
                cycles.push(id);
                continue;
            }

            let stored = items.get(&id).and_then(|(_, path)| path.clone());
            if stored.as_deref() != Some(path.as_str()) {
                sqlx::query("UPDATE items SET path = $1 WHERE id = $2")
                    .bind(&path)
                    .bind(id)
                    .execute(&mut *transaction)
                    .await?;
                repaired += 1;
            }

            if let Some(list) = children.get(&id) {
                for child in list {
                    stack.push((*child, format!("{path}/{child}")));
                }
            }
        }

        transaction.commit().await?;

        let orphans = items
            .keys()
            .filter(|id| !visited.contains(id))
            .copied()
            .collect();

        Ok((repaired, cycles, orphans))
    }

    // --------------------------------------------------------------- children

    pub async fn children(&self, item_id: Uuid) -> ServiceResult<Vec<ItemRow>> {
        let rows = sqlx::query(
            "SELECT id, path, parent_id, type_id, created, lastchange \
               FROM items WHERE parent_id = $1 ORDER BY id",
        )
        .bind(item_id)
        .fetch_all(self.database.pool())
        .await?;

        Ok(rows
            .iter()
            .map(|row| ItemRow {
                id: row.get(0),
                path: optional_text(row, 1),
                parent_id: optional_uuid(row, 2),
                type_id: optional_uuid(row, 3),
                created: optional_timestamp(row, 4),
                lastchange: optional_timestamp(row, 5),
            })
            .collect())
    }
}

