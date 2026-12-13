"""Request and response models of the core HTTP API.

The API is a thin transport over ``ServiceDefinitions``. Models only describe
the wire format; no business rule lives here.
"""

from __future__ import annotations

import datetime
import uuid

from pydantic import BaseModel, ConfigDict, Field

#: Upper bound of one authorization batch.
#:
#: A batch is answered with a bounded number of SQL queries, but the response
#: and the in-memory work still grow with the input. The limit keeps one caller
#: from turning a single request into an unbounded amount of work; a caller that
#: needs more sends several batches.
MAX_BATCH_SIZE = 1000


class ItemTypeCreate(BaseModel):
    """Payload for creating an item type."""

    name: str = Field(description="Name of the type, for example group")
    parent_id: uuid.UUID | None = Field(default=None, description="Parent type, NULL for a root")


class ItemTypeRead(BaseModel):
    """Item type as returned by the API."""

    model_config = ConfigDict(from_attributes=True)

    id: uuid.UUID
    name: str
    parent_id: uuid.UUID | None = None
    type_id: uuid.UUID | None = None


class ItemCreate(BaseModel):
    """Payload for creating an item."""

    id: uuid.UUID | None = Field(
        default=None,
        description=(
            "Identifier of the item. Supply it when the item mirrors a record "
            "of another application, so the record keeps its identity. When "
            "omitted, the service generates one."
        ),
    )
    type_id: uuid.UUID | None = Field(default=None, description="Type of the item")
    parent_id: uuid.UUID | None = Field(default=None, description="Parent item, NULL for a root")


class ItemRead(BaseModel):
    """Item as returned by the API."""

    model_config = ConfigDict(from_attributes=True)

    id: uuid.UUID
    type_id: uuid.UUID | None = None
    parent_id: uuid.UUID | None = None
    created: datetime.datetime | None = None
    lastchange: datetime.datetime | None = None


class LinkCreate(BaseModel):
    """Payload for creating a container / content link."""

    item_id: uuid.UUID = Field(description="Content item")
    container_id: uuid.UUID = Field(description="Container item")
    startdate: datetime.datetime | None = None
    enddate: datetime.datetime | None = None


class LinkRead(BaseModel):
    """Link as returned by the API."""

    model_config = ConfigDict(from_attributes=True)

    id: uuid.UUID
    item_id: uuid.UUID | None = None
    container_id: uuid.UUID | None = None
    startdate: datetime.datetime | None = None
    enddate: datetime.datetime | None = None
    valid: bool


class RoleCreate(BaseModel):
    """Payload for creating a role.

    ``subject_id`` is required: a role without a holder can never grant
    anything, and the database column is ``NOT NULL``. Requiring it here turns a
    missing subject into a validation error instead of a database failure.
    """

    item_id: uuid.UUID = Field(description="Item the role is declared on")
    roletype_id: uuid.UUID = Field(description="Type of the role")
    subject_id: uuid.UUID = Field(description="Holder of the role, normally a user")
    deputy: bool | None = None
    startdate: datetime.datetime | None = None
    enddate: datetime.datetime | None = None


class RoleRead(BaseModel):
    """Role as returned by the API."""

    model_config = ConfigDict(from_attributes=True)

    id: uuid.UUID
    item_id: uuid.UUID | None = None
    subject_id: uuid.UUID | None = None
    roletype_id: uuid.UUID | None = None
    deputy: bool | None = None
    startdate: datetime.datetime | None = None
    enddate: datetime.datetime | None = None
    valid: bool


class RoleTypeCreate(BaseModel):
    """Payload for creating a role type.

    ``id`` may be supplied so a caller can build a world with identifiers it
    already knows, which is what the conformance runner does. When omitted, the
    service generates one.
    """

    id: uuid.UUID | None = Field(
        default=None,
        description="Identifier of the role type; generated when omitted",
    )
    name: str
    parent_id: uuid.UUID | None = None


class RoleTypeRead(BaseModel):
    """Role type as returned by the API."""

    model_config = ConfigDict(from_attributes=True)

    id: uuid.UUID
    name: str
    parent_id: uuid.UUID | None = None


class OperationCreate(BaseModel):
    """Payload for creating an operation."""

    name: str = Field(description="Unique name, for example User.Read")
    description: str | None = None


class OperationRead(BaseModel):
    """Operation as returned by the API."""

    model_config = ConfigDict(from_attributes=True)

    name: str
    description: str | None = None


class OperationAssign(BaseModel):
    """Payload for granting an operation to a role type."""

    operation_name: str = Field(description="Name of the operation to grant")


class GrantRead(BaseModel):
    """One operation granted on an item, with the roles behind it."""

    operation: str
    role_ids: list[uuid.UUID] = Field(default_factory=list)
    roletype_ids: list[uuid.UUID] = Field(default_factory=list)
    subject_ids: list[uuid.UUID] = Field(default_factory=list)
    item_ids: list[uuid.UUID] = Field(default_factory=list)


class PermissionsRead(BaseModel):
    """Operations granted on an item."""

    item_id: uuid.UUID
    operations: list[str]
    grants: list[GrantRead] = Field(default_factory=list)


class HealthRead(BaseModel):
    """Liveness of the service."""

    status: str
    database: bool

class AuthorizeRequest(BaseModel):
    """Ask whether an operation is granted on one or many items.

    ``subject_id`` is required: an authorization decision is always about one
    subject. A missing subject is a validation error, never "no filter".
    """

    operation: str = Field(description="Operation name, for example User.Read")
    item_ids: list[uuid.UUID] = Field(
        min_length=1,
        max_length=MAX_BATCH_SIZE,
        description=(
            f"Items to decide; the batch is answered in one round trip. "
            f"At most {MAX_BATCH_SIZE} items per request."
        ),
    )
    subject_id: uuid.UUID = Field(
        description="Subject the decision is about; required",
    )
    scope: str = Field(
        default="direct",
        description="direct: only the item; ancestors: item and parents; containers: plus containers",
    )
    explain: bool = Field(
        default=False,
        description="Include the roles that produced each positive decision",
    )


class AuthorizeResponse(BaseModel):
    """Outcome of an authorization decision."""

    operation: str
    scope: str
    allowed: list[uuid.UUID] = Field(default_factory=list)
    denied: list[uuid.UUID] = Field(default_factory=list)
    grants: list[GrantRead] = Field(default_factory=list)

class PermissionQueryRead(BaseModel):
    """One question: may a subject do an operation on the item?"""

    subject_id: uuid.UUID = Field(description="Subject the question is about")
    operation: str = Field(description="Operation name, for example Invoice.Approve")


class PermissionDecisionRead(BaseModel):
    """Answer to one subject/operation question."""

    subject_id: uuid.UUID
    operation: str
    allowed: bool
    grants: list[GrantRead] = Field(default_factory=list)


class PairsAuthorizeRequest(BaseModel):
    """Ask many subject/operation questions about one item."""

    queries: list[PermissionQueryRead] = Field(
        min_length=1,
        max_length=MAX_BATCH_SIZE,
        description=(
            f"Pairs to decide; all are answered in one round trip. "
            f"At most {MAX_BATCH_SIZE} pairs per request."
        ),
    )
    scope: str = Field(
        default="direct",
        description="direct: only the item; ancestors: item and parents; containers: plus containers",
    )
    explain: bool = Field(
        default=False,
        description="Include the roles that produced each positive decision",
    )


class PairsAuthorizeResponse(BaseModel):
    """Outcome of deciding many subject/operation pairs on one item."""

    item_id: uuid.UUID
    scope: str
    decisions: list[PermissionDecisionRead] = Field(default_factory=list)

class SubjectGrantRead(BaseModel):
    """A subject that holds a role on an item, with the operations granted."""

    subject_id: uuid.UUID
    operations: list[str] = Field(default_factory=list)


class ItemGrantRead(BaseModel):
    """An item a subject holds a role on, with the operations granted."""

    item_id: uuid.UUID
    operations: list[str] = Field(default_factory=list)


class SubjectsOnItemRead(BaseModel):
    """Subjects that hold a role on an item."""

    item_id: uuid.UUID
    scope: str
    subjects: list[SubjectGrantRead] = Field(default_factory=list)


class ItemsOfSubjectRead(BaseModel):
    """Items a subject holds a role on."""

    subject_id: uuid.UUID
    scope: str
    items: list[ItemGrantRead] = Field(default_factory=list)


class OperationsRead(BaseModel):
    """Operations granted in one direction."""

    item_id: uuid.UUID
    subject_id: uuid.UUID
    scope: str
    operations: list[str] = Field(default_factory=list)

class LookupItemsRead(BaseModel):
    """Identifiers of items on which a subject may do an operation."""

    subject_id: uuid.UUID
    operation: str
    scope: str
    item_ids: list[uuid.UUID] = Field(default_factory=list)


class LookupSubjectsRead(BaseModel):
    """Identifiers of subjects that may do an operation on an item."""

    item_id: uuid.UUID
    operation: str
    scope: str
    subject_ids: list[uuid.UUID] = Field(default_factory=list)


class PageMeta(BaseModel):
    """Paging metadata of a result."""

    total: int
    limit: int
    offset: int


class ItemsOfSubjectPageRead(BaseModel):
    """One page of items a subject holds a role on."""

    subject_id: uuid.UUID
    scope: str
    page: PageMeta
    items: list[ItemGrantRead] = Field(default_factory=list)


class SubjectsOnItemPageRead(BaseModel):
    """One page of subjects that hold a role on an item."""

    item_id: uuid.UUID
    scope: str
    page: PageMeta
    subjects: list[SubjectGrantRead] = Field(default_factory=list)


class EffectivePermissionRead(BaseModel):
    """One path that grants an operation, with its provenance."""

    subject_id: uuid.UUID
    item_id: uuid.UUID
    operation_name: str
    role_id: uuid.UUID | None = None
    roletype_id: uuid.UUID | None = None
    granted_on_item_id: uuid.UUID | None = None
    path: str


class ExplainRead(BaseModel):
    """Every path that grants an operation to a subject on an item."""

    subject_id: uuid.UUID
    item_id: uuid.UUID
    operation: str
    scope: str
    paths: list[EffectivePermissionRead] = Field(default_factory=list)

class MoveItemRequest(BaseModel):
    """Move an item under another parent."""

    new_parent_id: uuid.UUID | None = Field(
        default=None,
        description="New parent; NULL moves the item to the root",
    )


class RoleValidityRequest(BaseModel):
    """Change the validity window of a role."""

    startdate: datetime.datetime | None = None
    enddate: datetime.datetime | None = None


class LinkValidityRequest(BaseModel):
    """Change the validity window of a link."""

    startdate: datetime.datetime | None = None
    enddate: datetime.datetime | None = None