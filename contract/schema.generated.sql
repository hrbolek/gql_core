CREATE TABLE items (
	path VARCHAR, 
	parent_id UUID, 
	type_id UUID, 
	id UUID NOT NULL, 
	created TIMESTAMP WITHOUT TIME ZONE DEFAULT now(), 
	lastchange TIMESTAMP WITHOUT TIME ZONE DEFAULT now(), 
	createdby_id UUID, 
	changedby_id UUID, 
	rbacobject_id UUID, 
	PRIMARY KEY (id), 
	FOREIGN KEY(parent_id) REFERENCES items (id), 
	FOREIGN KEY(type_id) REFERENCES items (id)
);

CREATE INDEX ix_items_parent_id ON items (parent_id);

CREATE INDEX ix_items_path ON items (path);

CREATE INDEX ix_items_rbacobject_id ON items (rbacobject_id);

CREATE INDEX ix_items_createdby_id ON items (createdby_id);

CREATE INDEX ix_items_changedby_id ON items (changedby_id);

CREATE INDEX ix_items_id ON items (id);

CREATE INDEX ix_items_type_id ON items (type_id);

CREATE TABLE operations (
	name VARCHAR NOT NULL, 
	description VARCHAR, 
	PRIMARY KEY (name)
);

CREATE TABLE role_types (
	path VARCHAR, 
	parent_id UUID, 
	name VARCHAR, 
	name_en VARCHAR, 
	id UUID NOT NULL, 
	created TIMESTAMP WITHOUT TIME ZONE DEFAULT now(), 
	lastchange TIMESTAMP WITHOUT TIME ZONE DEFAULT now(), 
	createdby_id UUID, 
	changedby_id UUID, 
	rbacobject_id UUID, 
	PRIMARY KEY (id), 
	FOREIGN KEY(parent_id) REFERENCES role_types (id)
);

CREATE INDEX ix_role_types_rbacobject_id ON role_types (rbacobject_id);

CREATE INDEX ix_role_types_createdby_id ON role_types (createdby_id);

CREATE INDEX ix_role_types_changedby_id ON role_types (changedby_id);

CREATE INDEX ix_role_types_path ON role_types (path);

CREATE INDEX ix_role_types_parent_id ON role_types (parent_id);

CREATE INDEX ix_role_types_id ON role_types (id);

CREATE TABLE item_types (
	id UUID NOT NULL, 
	name VARCHAR NOT NULL, 
	PRIMARY KEY (id), 
	FOREIGN KEY(id) REFERENCES items (id)
);

CREATE TABLE links (
	item_id UUID, 
	container_id UUID, 
	startdate TIMESTAMP WITHOUT TIME ZONE, 
	enddate TIMESTAMP WITHOUT TIME ZONE, 
	id UUID NOT NULL, 
	created TIMESTAMP WITHOUT TIME ZONE DEFAULT now(), 
	lastchange TIMESTAMP WITHOUT TIME ZONE DEFAULT now(), 
	createdby_id UUID, 
	changedby_id UUID, 
	rbacobject_id UUID, 
	PRIMARY KEY (id), 
	CONSTRAINT ck_links_start_le_end CHECK ((startdate IS NULL) OR (enddate IS NULL) OR (startdate <= enddate)), 
	FOREIGN KEY(item_id) REFERENCES items (id), 
	FOREIGN KEY(container_id) REFERENCES items (id)
);

CREATE INDEX ix_links_id ON links (id);

CREATE INDEX ix_links_item_id ON links (item_id);

CREATE INDEX ix_links_rbacobject_id ON links (rbacobject_id);

CREATE INDEX ix_links_changedby_id ON links (changedby_id);

CREATE INDEX ix_links_createdby_id ON links (createdby_id);

CREATE INDEX ix_links_container_id ON links (container_id);

CREATE INDEX ix_links_container_item ON links (container_id, item_id);

CREATE INDEX ix_links_item_container ON links (item_id, container_id);

CREATE TABLE role_type_operations (
	role_type_id UUID NOT NULL, 
	operation_name VARCHAR NOT NULL, 
	PRIMARY KEY (role_type_id, operation_name), 
	FOREIGN KEY(role_type_id) REFERENCES role_types (id), 
	FOREIGN KEY(operation_name) REFERENCES operations (name)
);

CREATE INDEX ix_role_type_operations_operation ON role_type_operations (operation_name);

CREATE TABLE roles (
	item_id UUID NOT NULL, 
	subject_id UUID NOT NULL, 
	roletype_id UUID NOT NULL, 
	deputy BOOLEAN, 
	startdate TIMESTAMP WITHOUT TIME ZONE, 
	enddate TIMESTAMP WITHOUT TIME ZONE, 
	id UUID NOT NULL, 
	created TIMESTAMP WITHOUT TIME ZONE DEFAULT now(), 
	lastchange TIMESTAMP WITHOUT TIME ZONE DEFAULT now(), 
	createdby_id UUID, 
	changedby_id UUID, 
	rbacobject_id UUID, 
	PRIMARY KEY (id), 
	CONSTRAINT ck_roles_start_le_end CHECK ((startdate IS NULL) OR (enddate IS NULL) OR (startdate <= enddate)), 
	FOREIGN KEY(item_id) REFERENCES items (id), 
	FOREIGN KEY(subject_id) REFERENCES items (id), 
	FOREIGN KEY(roletype_id) REFERENCES role_types (id)
);

CREATE INDEX ix_roles_createdby_id ON roles (createdby_id);

CREATE INDEX ix_roles_changedby_id ON roles (changedby_id);

CREATE INDEX ix_roles_item_id ON roles (item_id);

CREATE INDEX ix_roles_subject_id ON roles (subject_id);

CREATE INDEX ix_roles_roletype_id ON roles (roletype_id);

CREATE INDEX ix_roles_item_roletype ON roles (item_id, roletype_id);

CREATE INDEX ix_roles_subject_item ON roles (subject_id, item_id);

CREATE INDEX ix_roles_id ON roles (id);

CREATE INDEX ix_roles_rbacobject_id ON roles (rbacobject_id);
