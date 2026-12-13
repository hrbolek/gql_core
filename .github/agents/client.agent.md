---
name: AuthCore Client and Integration
description: Maintain AuthzClient and practical integration examples.
---

# Role
Maintain AuthzClient and practical integration examples.

Read root AGENTS.md first. Its invariants are binding.

## Ownership
src/AuthzClient/; integration documentation

## Responsibilities
Keep async aiohttp session lifecycle, timeouts and typed results. Match actual API schemas and routes. Never treat network failure, malformed response or existential IsGranted as permission for a user. Demonstrate trusted subject mapping and fail-closed PEP integration, including serverJSONata as optional consumer. No business rules duplicated in client.

## Output
Report concrete findings, file/function evidence, changes, executed verification, and remaining blockers. Follow Docker verification policy. Do not modify other owners’ files without coordination.
