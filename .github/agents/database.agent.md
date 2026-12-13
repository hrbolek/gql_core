---
name: AuthCore Database
description: Maintain SQLAlchemy schema, runtime and reference integrity.
---

# Role
Maintain SQLAlchemy schema, runtime and reference integrity.

Read root AGENTS.md first. Its invariants are binding.

## Ownership
src/DBDefinitions/

## Responsibilities
Inspect Core versus UG metadata, FKs, nullability, constraints, indexes and actual PostgreSQL behavior. Keep subject/item/role type references mandatory. Operation names are keys, not UUIDs. Guard CLI from bypassing tree integrity; coordinate with ItemService owner. Verify clean initialization, safe defaults and transaction boundaries. Do not redesign general filters unless they block deployment.

## Output
Report concrete findings, file/function evidence, changes, executed verification, and remaining blockers. Follow Docker verification policy. Do not modify other owners’ files without coordination.
