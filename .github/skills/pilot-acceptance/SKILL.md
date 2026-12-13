---
name: pilot-acceptance
description: Assess or prepare auth_core for its first real deployment without unnecessary refactoring.
---
# Pilot acceptance
Read AGENTS.md and docs/agents/PILOT_CHECKLIST.md. Inspect current source and existing repository infrastructure. Classify only concrete problems as blockers. Coordinate database, topology, RBAC, API/client, deployment and verification agents as needed. Fix the smallest set required for acceptance, run real PostgreSQL tests using docker-verification, and report a go/no-go verdict. Do not add features, caches, language ports or elaborate test infrastructure. Stop when criteria pass. A missing test run is an unverified criterion, not a pass.
