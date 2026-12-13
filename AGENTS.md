# auth_core — repository instructions

## Mission and stop rule
Deliver a small, reliable internal authorization service suitable for a first PostgreSQL-backed pilot. The project has not been deployed; backward compatibility is not required. Prefer targeted fixes over architectural perfection. Do not add capabilities, caches, language ports, generic frameworks or new layers without a demonstrated deployment need. Stop once the requested acceptance criteria pass.

## Existing architecture (v06)
- `src/DBDefinitions/`: SQLAlchemy models, metadata, runtime, seed and CLI. `Domain_Core` owns Item, ItemType, Link, Role, RoleType, Operation and role-operation assignments. `Domain_UG` is separate foreign-domain metadata.
- `src/Dataloaders/`: request-local LoaderMap / uoishelpers IDLoader. Operation and RoleTypeOperation have no `id`; use explicit SQL rather than IDLoader.
- `src/ServiceDefinitions/`: BaseService, ServiceContext, ItemService (topology and lifecycle), RBACService (authorization and role management).
- `src/ApiDefinitions/`: FastAPI transport, schemas, dependencies and security. Domain rules belong to services, not routers. Use ServiceContext and the service registry; do not introduce a new Resolver layer merely to mirror other projects.
- `src/AuthzClient/`: asynchronous HTTP client; no local reimplementation of authorization.
- The supplied baseline contains only src; discover actual dependency manifests, tests and deployment files in the real checkout before assuming they are absent.

## Non-negotiable semantics
`subject_id` is the role holder (normally a user); `item_id` is the protected object or role anchor. `roletype_id` identifies the role type. Operation name is its primary key. RoleTypeOperation assigns operations to role types.
- DIRECT: evaluated item only.
- ANCESTORS: item and its ancestors via parent_id.
- CONTAINERS: ANCESTORS plus containers directly linked from the evaluated item and their ancestors.
- At most one Link jump; never follow links of ancestors or containers. Never propagate link-derived permissions to descendants of the linked member. No automatic subject-group-to-member or type-to-instance grant. Link validity and role validity are independent.
- `parent_id` is authoritative; `path` is derived. Maintain integrity at write time. Do not accept client-supplied path. Reject cycles and unsafe moves. Do not bypass these constraints through CLI, BaseService or extraValues.
- Use one reference time per decision; respect role and link validity. Unknown/missing subjects cannot obtain a positive subject-specific decision. IsGranted without subject is an existential query, not user authorization.
- Authorize, AuthorizeMany, AuthorizePairs, LookupItems, LookupSubjects, ItemsOfSubject, SubjectsOnItem, OperationsForSubjectOnItem and Explain must agree on effective permissions for identical inputs/scope/time/state. Explain may expose multiple distinct paths.

## Implementation and operations
Use async SQLAlchemy and request-local sessions/loaders. Preserve clear transaction ownership (current HTTP writes commit at the endpoint); coordinate changes if moving that boundary. Ensure tree serialization covers the actual commit, not only an inner method. Preserve FK and uniqueness constraints. Avoid unsafe fallback grants from damaged topology. Use PostgreSQL for acceptance tests. Keep query API private to trusted callers; admin routes require ADMIN_API_KEY, and caller identity must come from a verified upstream identity. Fail closed at the enforcement point on errors. No production secrets, destructive startup flags, demo seed or public DB ports.

## Execution
Follow `.github/skills/docker-verification/SKILL.md`. Prefer configured DevExec MCP tools if present and authorized for this exact checkout; otherwise use approved project Docker Compose. Never assume a runner is attached to the right workspace. Never silently execute code on the host. Bootstrap, image publication and destructive operations require explicit approval. Do not change tool permissions or auto-approval policies.

## Workflow
Read existing code and tests, identify the smallest safe change, coordinate affected layers, implement, run targeted and relevant full tests, report evidence. Tests must cover denied as well as allowed cases. Do not weaken valid tests. Do not report unexecuted tests as passed. If blocked, record command, failure and next step. Orchestrator owns cross-layer decisions; specialists own their assigned paths. Avoid parallel writes to the same files. See docs/agents/WORKFLOW.md.
