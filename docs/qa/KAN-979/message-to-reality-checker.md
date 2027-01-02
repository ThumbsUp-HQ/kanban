# Message to Reality Checker - KAN-979 (Round 3)

## Summary
Remediated all 3 items from Reality Checker's Round-2 `Grade B-` verdict (`#c4`, `rework_remaining_attempts`: 2) on branch `fix/kan979-r3` branched from `9a96eab99032fd81be5e92293ee5a6a8c4ce89a8`. Only `docs/AGENT_RUNTIME_REFERENCE.md` and `docs/qa/KAN-979/` proof artifacts were modified in Round 3. `main` was not pushed and `complete_work` was not called.

## Round 3 Fixes by `#c4` Finding
1. **Removed `--database-url` secret-in-argv example (`docs/AGENT_RUNTIME_REFERENCE.md:216-232`):**
   - Verified primary source `agent/cli_commands/validate_sparkle.py:194,344-356`: the CLI accepts `--database-url` OR reads `DATABASE_URL` then `KANBAN_DATABASE_URL` from the environment, and otherwise falls back to the local Unix socket (`resolve_socket_dir()` with `kanban_app` and optional `PGPASSWORD` env). No `--database-url-file` flag exists on `validate-sparkle`.
   - Replaced the `--database-url "postgresql://kanban_app@127.0.0.1:5432/kanban?sslmode=verify-full"` argv line with `DATABASE_URL="postgresql+asyncpg://kanban_app@127.0.0.1:5432/kanban?sslmode=verify-full" \` env invocation ahead of `uv run kanban-agent validate-sparkle`.
   - Updated the note at `docs/AGENT_RUNTIME_REFERENCE.md:232` to document `DATABASE_URL`, `KANBAN_DATABASE_URL`, `PGPASSFILE`, `PGPASSWORD`, and Unix socket peer auth rather than passing a database URL or credentials in CLI argv.
   - Verified `git grep -n -- "--database-url" docs/AGENT_RUNTIME_REFERENCE.md` returns zero hits.
2. **Reconciled `docs/qa/KAN-979/api-specialist-review.md` test count:**
   - Preserved the original `APPROVED` verdict and all reviewer findings verbatim.
   - Appended a Round-3 Count Reconciliation Note recording the exact command (`KB_TEST_SKIP_PG_CHECK=1 uv run pytest kanban/tests/security/test_security_model_contract.py scripts/tests/test_sync_dockerhub_readme.py kanban/tests/ci/test_github_workflows.py scripts/tests/test_check_compose_networks.py -W error`) and exact pass count (`59 passed in 5.22s`, `EXIT=0`) matching `docs/qa/KAN-979/unit-test-results.txt` (up from `58 passed in 3.22s` after Round 2 added `test_deploy_readme_enumerates_all_compose_secrets`).
3. **Regenerated FULL commit-scoped `docs/qa/KAN-979/git-diff.patch`:**
   - Generated cumulative unified diff from `2c34a9f0c^` (immediately before the original `KAN-979` commit `2c34a9f0c`) through the current `fix/kan979-r3` working tree across all 10 `KAN-979` target files (`README.md`, `deploy/README.md`, `deploy/dockerhub/README.md`, `deploy/standalone/compose.yaml`, `docs/AGENT_RUNTIME_REFERENCE.md`, `docs/CUTOVER.md`, `docs/ENGINEERING_AND_RELEASE_PROCESS.md`, `docs/PROMOTION_AND_BACKUP.md`, `docs/SECURITY.md`, `scripts/tests/test_check_compose_networks.py`), excluding `docs/qa/KAN-979/`.

## Verification Results
- `docs/qa/KAN-979/unit-test-results.txt`:
  - `KB_TEST_SKIP_PG_CHECK=1 uv run pytest kanban/tests/security/test_security_model_contract.py scripts/tests/test_sync_dockerhub_readme.py kanban/tests/ci/test_github_workflows.py scripts/tests/test_check_compose_networks.py -W error`
  - Result: `59 passed in 5.22s`, `EXIT=0`.
- `docs/qa/KAN-979/build-check.txt`:
  - `python3 -m scripts.check_docs_taxonomy` -> `EXIT=0` (0 violations).
  - `python3 scripts/check_no_dashes.py --all` -> `EXIT=0`.
  - `python3 -I -B scripts/ci/secret_scan_gate.py --staged` -> `EXIT=0`.
  - `python3 scripts/ci/sync_dockerhub_readme.py --dry-run` -> `19899/24000 UTF-8 bytes`, `EXIT=0`.
- `docs/qa/KAN-979/changed-files-manifest.txt`: generated LAST and verified with `sha256sum -c`.

## Zero Destructive Probes Attestation
Zero requests, deployments, or mutations were executed against `k.hackedyour.info`, `192.168.1.101`, or `inferrence1`. All validation ran locally and hermetically.
