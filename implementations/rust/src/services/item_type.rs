//! Item types and the links between items.
//!
//! `ItemTypeModel` is a joined-table subclass of `ItemModel`: a type is an item
//! that carries a name. The item row is created by [`ItemService`], which owns
//! the tree rules; this service only adds the type row and reads types back.
//!
//! Links are the container / content relation. A link is crossed at most once
//! per authorization path and only when it is valid at the reference time. Roles
//! and links are independent: an expired link removes the path, it does not
//! touch any role.

use chrono::NaiveDateTime;
use sqlx::Row;
use uuid::Uuid;

use crate::data::{optional_text, optional_timestamp, optional_uuid, Database};
use crate::domain::{ServiceError, ServiceResult};
use crate::services::item::{ItemRow, ItemService};

#[derive(Debug, Clone)]
pub struct ItemTypeRow {
    pub id: Uuid,
    pub name: String,
    pub parent_id: Option<Uuid>,
    pub type_id: Option<Uuid>,
}

pub struct ItemTypeService {
    database: Database,
    items: std::sync::Arc<ItemService>,
}

impl ItemTypeService {
    pub fn new(database: Database, items: std::sync::Arc<ItemService>) -> Self {
        Self { database, items }
    }

    /// Create a type: an item row plus its type row.
    pub async fn create(
        &self,
        id: Option<Uuid>,
        name: &str,
        parent_id: Option<Uuid>,
    ) -> ServiceResult<ItemTypeRow> {
        let item = self.items.create_item(id, None, parent_id).await?;

        sqlx::query("INSERT INTO item_types (id, name) VALUES ($1, $2)")
            .bind(item.id)
            .bind(name)
            .execute(self.database.pool())
            .await?;

        Ok(ItemTypeRow {
            id: item.id,
            name: name.to_string(),
            parent_id: item.parent_id,
            type_id: item.type_id,
        })
    }

    pub async fn all(&self) -> ServiceResult<Vec<ItemTypeRow>> {
        self.read(
            "SELECT t.id, t.name, i.parent_id, i.type_id \
               FROM item_types t JOIN items i ON i.id = t.id ORDER BY t.name",
            None,
        )
        .await
    }

    pub async fn get(&self, type_id: Uuid) -> ServiceResult<Option<ItemTypeRow>> {
        let rows = self
            .read(
                "SELECT t.id, t.name, i.parent_id, i.type_id \
                   FROM item_types t JOIN items i ON i.id = t.id WHERE t.id = $1",
                Some(type_id),
            )
            .await?;
        Ok(rows.into_iter().next())
    }

    /// Direct subtypes of a type: the type tree is the item tree.
    pub async fn subtypes(&self, type_id: Uuid) -> ServiceResult<Vec<ItemTypeRow>> {
        self.read(
            "SELECT t.id, t.name, i.parent_id, i.type_id \
               FROM item_types t JOIN items i ON i.id = t.id \
              WHERE i.parent_id = $1 ORDER BY t.name",
            Some(type_id),
        )
        .await
    }

    /// Items of a type.
    pub async fn items_of_type(&self, type_id: Uuid) -> ServiceResult<Vec<ItemRow>> {
        let rows = sqlx::query(
            "SELECT id, path, parent_id, type_id, created, lastchange \
               FROM items WHERE type_id = $1 ORDER BY id",
        )
        .bind(type_id)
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

    async fn read(&self, sql: &str, id: Option<Uuid>) -> ServiceResult<Vec<ItemTypeRow>> {
        let mut query = sqlx::query(sql);
        if let Some(id) = id {
            query = query.bind(id);
        }

        let rows = query.fetch_all(self.database.pool()).await?;

        Ok(rows
            .iter()
            .map(|row| ItemTypeRow {
                id: row.get(0),
                name: row.get(1),
                parent_id: optional_uuid(row, 2),
                type_id: optional_uuid(row, 3),
            })
            .collect())
    }
}

#[derive(Debug, Clone)]
pub struct LinkRow {
    pub id: Uuid,
    pub item_id: Option<Uuid>,
    pub container_id: Option<Uuid>,
    pub startdate: Option<NaiveDateTime>,
    pub enddate: Option<NaiveDateTime>,
}

impl LinkRow {
    /// Same rule as `LinkModel.valid`: a missing bound is no bound.
    pub fn valid_at(&self, now: NaiveDateTime) -> bool {
        match (self.startdate, self.enddate) {
            (Some(start), Some(end)) => start <= now && now <= end,
            (Some(start), None) => start <= now,
            (None, Some(end)) => now <= end,
            (None, None) => true,
        }
    }
}

pub struct LinkService {
    database: Database,
}

impl LinkService {
    pub fn new(database: Database) -> Self {
        Self { database }
    }

    pub async fn create(
        &self,
        item_id: Uuid,
        container_id: Uuid,
        startdate: Option<NaiveDateTime>,
        enddate: Option<NaiveDateTime>,
    ) -> ServiceResult<LinkRow> {
        if let (Some(start), Some(end)) = (startdate, enddate) {
            if start > end {
                return Err(ServiceError::new(
                    "startdate must not be after enddate",
                    "link_invalid_window",
                    "LinkService.Create",
                ));
            }
        }

        let link_id = Uuid::new_v4();
        sqlx::query(
            "INSERT INTO links (id, item_id, container_id, startdate, enddate, created, lastchange) \
             VALUES ($1, $2, $3, $4, $5, now(), now())",
        )
        .bind(link_id)
        .bind(item_id)
        .bind(container_id)
        .bind(startdate)
        .bind(enddate)
        .execute(self.database.pool())
        .await?;

        Ok(LinkRow {
            id: link_id,
            item_id: Some(item_id),
            container_id: Some(container_id),
            startdate,
            enddate,
        })
    }

    /// Change the validity window of a link.
    ///
    /// Roles are independent of links: ending a link removes the path, it does
    /// not touch any role.
    pub async fn set_validity(
        &self,
        link_id: Uuid,
        startdate: Option<NaiveDateTime>,
        enddate: Option<NaiveDateTime>,
    ) -> ServiceResult<LinkRow> {
        if let (Some(start), Some(end)) = (startdate, enddate) {
            if start > end {
                return Err(ServiceError::new(
                    "startdate must not be after enddate",
                    "link_invalid_window",
                    "LinkService.SetValidity",
                ));
            }
        }

        let row = sqlx::query(
            "UPDATE links SET startdate = $1, enddate = $2, lastchange = now() \
              WHERE id = $3 \
            RETURNING id, item_id, container_id, startdate, enddate",
        )
        .bind(startdate)
        .bind(enddate)
        .bind(link_id)
        .fetch_optional(self.database.pool())
        .await?;

        let Some(row) = row else {
            return Err(ServiceError::new(
                format!("link '{link_id}' does not exist"),
                "reference_not_found",
                "LinkService.SetValidity",
            ));
        };

        Ok(read_link(&row))
    }

    pub async fn delete(&self, link_id: Uuid) -> ServiceResult<()> {
        let affected = sqlx::query("DELETE FROM links WHERE id = $1")
            .bind(link_id)
            .execute(self.database.pool())
            .await?
            .rows_affected();

        if affected == 0 {
            return Err(ServiceError::new(
                format!("link '{link_id}' does not exist"),
                "reference_not_found",
                "LinkService.Delete",
            ));
        }

        Ok(())
    }

    /// Members of a container.
    pub async fn members_of(
        &self,
        container_id: Uuid,
        valid_only: bool,
    ) -> ServiceResult<Vec<LinkRow>> {
        self.read("container_id = $1", container_id, valid_only).await
    }

    /// Containers an item belongs to.
    pub async fn containers_of(
        &self,
        item_id: Uuid,
        valid_only: bool,
    ) -> ServiceResult<Vec<LinkRow>> {
        self.read("item_id = $1", item_id, valid_only).await
    }

    async fn read(
        &self,
        where_clause: &str,
        id: Uuid,
        valid_only: bool,
    ) -> ServiceResult<Vec<LinkRow>> {
        let mut sql = format!(
            "SELECT id, item_id, container_id, startdate, enddate FROM links WHERE {where_clause}"
        );
        if valid_only {
            sql.push_str(
                " AND (startdate IS NULL OR startdate <= now()) \
                  AND (enddate IS NULL OR enddate >= now())",
            );
        }
        sql.push_str(" ORDER BY id");

        let rows = sqlx::query(&sql)
            .bind(id)
            .fetch_all(self.database.pool())
            .await?;

        Ok(rows.iter().map(read_link).collect())
    }
}

fn read_link(row: &sqlx::postgres::PgRow) -> LinkRow {
    LinkRow {
        id: row.get(0),
        item_id: optional_uuid(row, 1),
        container_id: optional_uuid(row, 2),
        startdate: optional_timestamp(row, 3),
        enddate: optional_timestamp(row, 4),
    }
}

