-- auth_core - canonical database schema.
--
-- This file is the single source of truth for the persistence layer of every
-- implementation (Python, C#, Rust). Each implementation creates its schema
-- from this file, so the authorization semantics cannot drift apart through a
-- difference in column types, constraints or indexes.
--
-- The schema is applied by the `migrate` service of each stack before the API
-- starts. It is idempotent: running it twice is a no-op.
--
-- Conventions
--   * identifiers are UUID
--   * timestamps are `timestamp without time zone`, always UTC
--   * `path` is derived from `parent_id` and is never written by a client
--   * `roles.subject_id` is NOT NULL with a foreign key: a role without a
--     holder can never grant anything, so the database refuses it

BEGIN;

-- --------------------------------------------------------------------- items
--
-- Base entity of the whole system. Every protected object is an item. Items
-- form a tree through `parent_id`; `path` is the materialized form of that
-- tree and is maintained by the service layer.
--
-- `type_id` points at another item: an item whose `type_id` is NULL is a type,
-- an item whose `type_id` is set is an instance of that type. This is what
-- makes `select * from roles where item_id = X` work for items and types alike.

CREATE TABLE IF NOT EXISTS items (
    id            UUID        NOT NULL,
    path          VARCHAR,
    parent_id     UUID,
    type_id       UUID,
    created       TIMESTAMP WITHOUT TIME ZONE DEFAULT now(),
    lastchange    TIMESTAMP WITHOUT TIME ZONE DEFAULT now(),
    createdby_id  UUID,
    changedby_id  UUID,
    rbacobject_id UUID,
    PRIMARY KEY (id),
    FOREIGN KEY (parent_id) REFERENCES items (id),
    FOREIGN KEY (type_id)   REFERENCES items (id)
);

CREATE INDEX IF NOT EXISTS ix_items_id            ON items (id);
CREATE INDEX IF NOT EXISTS ix_items_path          ON items (path);
CREATE INDEX IF NOT EXISTS ix_items_parent_id     ON items (parent_id);
CREATE INDEX IF NOT EXISTS ix_items_type_id       ON items (type_id);
CREATE INDEX IF NOT EXISTS ix_items_rbacobject_id ON items (rbacobject_id);
CREATE INDEX IF NOT EXISTS ix_items_createdby_id  ON items (createdby_id);
CREATE INDEX IF NOT EXISTS ix_items_changedby_id  ON items (changedby_id);

-- ---------------------------------------------------------------- item types
--
-- Joined-table subclass of `items`: a type is an item that carries a name.
-- The primary key is also a foreign key, so a type cannot exist without its
-- item row.

CREATE TABLE IF NOT EXISTS item_types (
    id   UUID NOT NULL,
    name VARCHAR NOT NULL,
    PRIMARY KEY (id),
    FOREIGN KEY (id) REFERENCES items (id)
);

-- ----------------------------------------------------------------- operations
--
-- The operation name is the primary key. An operation is what an application
-- checks; the core does not interpret it.

CREATE TABLE IF NOT EXISTS operations (
    name        VARCHAR NOT NULL,
    description VARCHAR,
    PRIMARY KEY (name)
);

-- ---------------------------------------------------------------- role types
--
-- A role type carries operations. It has its own tree (`parent_id`, `path`),
-- independent of the item tree.

CREATE TABLE IF NOT EXISTS role_types (
    id            UUID NOT NULL,
    path          VARCHAR,
    parent_id     UUID,
    name          VARCHAR,
    name_en       VARCHAR,
    created       TIMESTAMP WITHOUT TIME ZONE DEFAULT now(),
    lastchange    TIMESTAMP WITHOUT TIME ZONE DEFAULT now(),
    createdby_id  UUID,
    changedby_id  UUID,
    rbacobject_id UUID,
    PRIMARY KEY (id),
    FOREIGN KEY (parent_id) REFERENCES role_types (id)
);

CREATE INDEX IF NOT EXISTS ix_role_types_id            ON role_types (id);
CREATE INDEX IF NOT EXISTS ix_role_types_path          ON role_types (path);
CREATE INDEX IF NOT EXISTS ix_role_types_parent_id     ON role_types (parent_id);
CREATE INDEX IF NOT EXISTS ix_role_types_rbacobject_id ON role_types (rbacobject_id);
CREATE INDEX IF NOT EXISTS ix_role_types_createdby_id  ON role_types (createdby_id);
CREATE INDEX IF NOT EXISTS ix_role_types_changedby_id  ON role_types (changedby_id);

-- ------------------------------------------------------- role type operations
--
-- Assigns an operation to a role type. The pair is the primary key, so the
-- same operation cannot be assigned twice.

CREATE TABLE IF NOT EXISTS role_type_operations (
    role_type_id   UUID    NOT NULL,
    operation_name VARCHAR NOT NULL,
    PRIMARY KEY (role_type_id, operation_name),
    FOREIGN KEY (role_type_id)   REFERENCES role_types (id),
    FOREIGN KEY (operation_name) REFERENCES operations (name)
);

CREATE INDEX IF NOT EXISTS ix_role_type_operations_operation
    ON role_type_operations (operation_name);

-- ---------------------------------------------------------------------- roles
--
-- Assigns a role type to a subject on a specific item.
--
--   subject_id  the holder of the role (a user, an agent, a technical account)
--   item_id     the object on which the role is assigned
--   roletype_id the type of the assigned role; the type carries the operations
--
-- All three are NOT NULL with a real foreign key, so the database itself
-- refuses a role that points at a missing item, subject or role type.
-- Referential integrity is a property of the schema, not something the service
-- layer has to re-check on every read.

CREATE TABLE IF NOT EXISTS roles (
    id            UUID NOT NULL,
    item_id       UUID NOT NULL,
    subject_id    UUID NOT NULL,
    roletype_id   UUID NOT NULL,
    deputy        BOOLEAN,
    startdate     TIMESTAMP WITHOUT TIME ZONE,
    enddate       TIMESTAMP WITHOUT TIME ZONE,
    created       TIMESTAMP WITHOUT TIME ZONE DEFAULT now(),
    lastchange    TIMESTAMP WITHOUT TIME ZONE DEFAULT now(),
    createdby_id  UUID,
    changedby_id  UUID,
    rbacobject_id UUID,
    PRIMARY KEY (id),
    CONSTRAINT ck_roles_start_le_end CHECK (
        (startdate IS NULL) OR (enddate IS NULL) OR (startdate <= enddate)
    ),
    FOREIGN KEY (item_id)     REFERENCES items (id),
    FOREIGN KEY (subject_id)  REFERENCES items (id),
    FOREIGN KEY (roletype_id) REFERENCES role_types (id)
);

CREATE INDEX IF NOT EXISTS ix_roles_id            ON roles (id);
CREATE INDEX IF NOT EXISTS ix_roles_item_id       ON roles (item_id);
CREATE INDEX IF NOT EXISTS ix_roles_subject_id    ON roles (subject_id);
CREATE INDEX IF NOT EXISTS ix_roles_roletype_id   ON roles (roletype_id);
CREATE INDEX IF NOT EXISTS ix_roles_item_roletype ON roles (item_id, roletype_id);
CREATE INDEX IF NOT EXISTS ix_roles_subject_item  ON roles (subject_id, item_id);
CREATE INDEX IF NOT EXISTS ix_roles_rbacobject_id ON roles (rbacobject_id);
CREATE INDEX IF NOT EXISTS ix_roles_createdby_id  ON roles (createdby_id);
CREATE INDEX IF NOT EXISTS ix_roles_changedby_id  ON roles (changedby_id);

-- ---------------------------------------------------------------------- links
--
-- Container / content relation. `item_id` is the content, `container_id` is
-- the container. A link is crossed at most once per authorization path, and
-- only when it is valid at the reference time.
--
-- Roles and links are independent: an expired link removes the path, it does
-- not touch any role.

CREATE TABLE IF NOT EXISTS links (
    id            UUID NOT NULL,
    item_id       UUID,
    container_id  UUID,
    startdate     TIMESTAMP WITHOUT TIME ZONE,
    enddate       TIMESTAMP WITHOUT TIME ZONE,
    created       TIMESTAMP WITHOUT TIME ZONE DEFAULT now(),
    lastchange    TIMESTAMP WITHOUT TIME ZONE DEFAULT now(),
    createdby_id  UUID,
    changedby_id  UUID,
    rbacobject_id UUID,
    PRIMARY KEY (id),
    CONSTRAINT ck_links_start_le_end CHECK (
        (startdate IS NULL) OR (enddate IS NULL) OR (startdate <= enddate)
    ),
    FOREIGN KEY (item_id)      REFERENCES items (id),
    FOREIGN KEY (container_id) REFERENCES items (id)
);

CREATE INDEX IF NOT EXISTS ix_links_id            ON links (id);
CREATE INDEX IF NOT EXISTS ix_links_item_id       ON links (item_id);
CREATE INDEX IF NOT EXISTS ix_links_container_id  ON links (container_id);
CREATE INDEX IF NOT EXISTS ix_links_container_item ON links (container_id, item_id);
CREATE INDEX IF NOT EXISTS ix_links_item_container ON links (item_id, container_id);
CREATE INDEX IF NOT EXISTS ix_links_rbacobject_id ON links (rbacobject_id);
CREATE INDEX IF NOT EXISTS ix_links_createdby_id  ON links (createdby_id);
CREATE INDEX IF NOT EXISTS ix_links_changedby_id  ON links (changedby_id);

COMMIT;
