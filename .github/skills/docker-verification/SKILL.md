---
name: docker-verification
description: Execute auth_core builds, tests and database verification in an approved Docker or DevExec MCP environment.
---
# Docker verification
1. Inspect actual repository manifests, Docker/Compose files and configured MCP tools. Do not assume a service name or dependency version.
2. If DevExec is available, discover environments using the actual tool schema (v01 uses environments_list and environment_info). Check that its workspace is this repository using a harmless read command such as `pwd` and `ls`; verify expected files. Use `execute` with argv arrays, relative or approved workspace cwd and finite timeout. Use spawn/wait/logs/stop only if needed. No Docker socket or host commands via runner.
3. Otherwise use the existing, explicitly approved Docker Compose environment. Inspect service definitions and run `docker compose exec -T <service> ...` only after appropriate approval. Do not rebuild on every edit. If none exists, ask for bootstrap approval or report the blocker.
4. Install/restore dependencies using the verified manifest inside the environment. Execute `python -m compileall -q src` and `python -m pytest` when tests exist; choose targeted test paths first. Verify PostgreSQL integration separately; SQLite is not a substitute.
5. Never touch production data; use dedicated test DB. Do not drop volumes or publish images automatically.
6. Record command/tool args (redact secrets), exit code, test counts and failures. Missing tools or dependencies mean not verified, not success.
