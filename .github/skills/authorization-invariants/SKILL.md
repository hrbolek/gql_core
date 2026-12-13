---
name: authorization-invariants
description: Review or test effective authorization, scope, topology, time validity and lookup equivalence in auth_core.
---
# Authorization invariants
Use AGENTS.md as normative semantics and inspect RBACService and ItemService. Build a small deterministic fixture with a user, unrelated user, ancestor, evaluated item, directly linked container, container ancestor, nested link and child of linked item. Assign distinguishable operations to each anchor. Compare direct, batch, pair and reverse query results and Explain for the same scope and time. Verify negative cases, expired roles/links, revocation and no automatic group/type inheritance. Ensure reverse derivation cannot reuse link-derived rights as new source rights. Test a move and reject cycle/path bypass. Prefer small explicit fixtures over new framework. Report mismatch with inputs and evidence.
