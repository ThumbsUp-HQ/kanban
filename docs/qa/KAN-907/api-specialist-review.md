Status: APPROVED

# API, MCP & Architecture Manifest Specialist Review (Round 2) - KAN-907

- **Ticket:** `KAN-907` (`[KB-AUDIT-AGENTS-01]`)
- **Reviewer:** `backend-architect` (Native Custom Subagent, Read-Only Audit)
- **Worktree:** `/home/adamoutler/.gemini/antigravity-cli/worktrees/8767cbda-b2ab-45a7-9298-b4ebce8f3242/swarm-b-kan907-e8fa573e`
- **Reported Worktree Commit:** `9d354dd28732ebb843d9efbf83c34276f0e3f396` (tested commit in raw logs: `eafe6cb037fc9888646b7727e3fd5eaec5d9c88f`)

## 1. Round 1 Remediation Verification Against Live Source

1. **`agent/AGENTS.md:40` vs `agent/harnesses/in_app_sdk.py:128-129,133` - PASS:**
   - `agent/AGENTS.md:40` states `60m` (`3_600_000` ms) gate timeout ceilings with proportional `compute_final_verdict_reserve_ms` (`FINAL_VERDICT_RESERVE_MS = 90_000`, capped at `5m` via `MAX_FINAL_VERDICT_RESERVE_MS = 300_000`, `KAN-893`).
   - Live source confirms `FINAL_VERDICT_RESERVE_MS: Final[int] = 90_000` (`agent/harnesses/in_app_sdk.py:128`), `MAX_FINAL_VERDICT_RESERVE_MS: Final[int] = 300_000` (`agent/harnesses/in_app_sdk.py:129`), and `_MAX_TTFT_DEADLINE_MS: Final[int] = 3_600_000` (`agent/harnesses/in_app_sdk.py:133`). This corrects the Round 1 review text that mistakenly listed `FINAL_VERDICT_RESERVE_MS = 300_000`.

2. **`deploy/AGENTS.md:17` `*_FILE` Environment Variables - PASS:**
   - `deploy/AGENTS.md:17` lists `KB_DATA_DIR`, `KB_RUNNER_STATE_DIR`, `KB_PUBLIC_ORIGIN`, `KANBAN_DB_PASSWORD_FILE`, `KANBAN_MIGRATOR_PASSWORD_FILE`, `KANBAN_RELAY_PASSWORD_FILE`, and `KANBAN_VALKEY_ACL_FILE`.
   - Live source confirms all four `*_FILE` secret pointers:
     - `KANBAN_DB_PASSWORD_FILE`: `deploy/compose/docker-compose.yml:87` (`kanban-api`), `deploy/compose/docker-compose.yml:249` (`outbox-relay`), and `deploy/compose/init-db-roles.sh:8`.
     - `KANBAN_MIGRATOR_PASSWORD_FILE`: `deploy/compose/docker-compose.yml:124` (`kanban-migrate`) and `deploy/compose/init-db-roles.sh:9`.
     - `KANBAN_RELAY_PASSWORD_FILE`: `deploy/compose/init-db-roles.sh:10` (non-blocking note: `outbox-relay` in `deploy/compose/docker-compose.yml:249` passes `/run/secrets/kanban_relay_password` via `KANBAN_DB_PASSWORD_FILE`, while `init-db-roles.sh:10` consumes `KANBAN_RELAY_PASSWORD_FILE`).
     - `KANBAN_VALKEY_ACL_FILE`: `deploy/compose/docker-compose.yml:88` (`kanban-api`), `deploy/compose/docker-compose.yml:250` (`outbox-relay`), and `database/dsn.py` (`resolve_valkey_url_from_acl_file` default `acl_file_env`).

3. **`scripts/AGENTS.md:18` vs `scripts/check_no_dashes.py` - PASS:**
   - `scripts/AGENTS.md:18` states `scripts/check_no_dashes.py --all` walks `docs/` and `.agents/` (`.md`, `.yaml`, `.yml`, `.toml`, `.txt`) for forbidden Unicode dashes (`\u2014`, `\u2013`), and explicit paths outside those directories must be passed as positional arguments.
   - Live source confirms `FORBIDDEN_DASHES = {"\u2014": "U+2014", "\u2013": "U+2013"}` (`scripts/check_no_dashes.py:8-11`), `SCAN_EXTENSIONS = {".md", ".yaml", ".yml", ".toml", ".txt"}` (`scripts/check_no_dashes.py:15`), `SCAN_DIRECTORIES = ["docs", ".agents"]` (`scripts/check_no_dashes.py:16`), and `collect_all_files` / `main` handling `--all` vs positional arguments. Non-blocking note: `check_file` skips files larger than `5 MiB` (`MAX_FILE_SIZE = 5 * 1024 * 1024`, line 13) with a stderr notice, as logged in `docs/qa/KAN-907/build-check.txt`.

4. **`mcp/AGENTS.md:64` vs `mcp/surfaces/agent/complete_work.py` - PASS:**
   - `mcp/AGENTS.md:64` states batch calls return `{completed, failed, results[]}` (no `status: batch,` key) with isolated per-ticket execution, `_MAX_BATCH = 25`, `_GATE_WAIT_TIMEOUT_MS = 45000`, and `_GATE_HTTP_TIMEOUT_S = 52.0`.
   - Live source confirms `_MAX_BATCH: Final[int] = 25`, `_DEFAULT_SUMMARY: Final[str] = "Completed via MCP"`, `_GATE_WAIT_TIMEOUT_MS: Final[int] = 45000`, `_GATE_HTTP_TIMEOUT_S: Final[float] = 52.0` (`mcp/surfaces/agent/complete_work.py:44-47`), per-ticket `try`/`except` isolation (`mcp/surfaces/agent/complete_work.py:223-230`), and the exact batch return dict `{"completed": len(results) - failed, "failed": failed, "results": results}` with no `status` key (`mcp/surfaces/agent/complete_work.py:232-237`).

5. **`kanban/AGENTS.md:15` vs `kanban/api/internal/mcp_introspect.py` - PASS:**
   - `kanban/AGENTS.md:15` documents `kanban.api.internal.mcp_introspect`: `/internal/v1/mcp/introspect`, `/internal/mcp/introspect`, `/api/v1/internal/mcp/introspect`, `verify_internal_auth` delegating to `verify_internal_service_auth`, and `McpIntrospectResponse` for `mcp-server`.
   - Live source confirms `McpIntrospectResponse`, `async def verify_internal_auth(request: Request) -> None` delegating to `verify_internal_service_auth(request, allowed_principals=_ALLOWED_INTERNAL_INTROSPECT_PRINCIPALS, body_bytes=body_bytes)` (`kanban/api/internal/mcp_introspect.py:114-121`), `@router.post("/internal/v1/mcp/introspect", ...)` and `@router.post("/internal/mcp/introspect", ...)` (`kanban/api/internal/mcp_introspect.py:136-147`), and `mcp_introspect_router` (`prefix="/internal/mcp"`) with `@mcp_introspect_router.post("/introspect", ...)` mounted under `/api/v1` as `POST /api/v1/internal/mcp/introspect` (`include_in_schema=False`, `dependencies=[Depends(verify_internal_auth)]`, `kanban/api/internal/mcp_introspect.py:155-176`).

6. **`docs/AGENTS.md:12,23` vs `scripts/check_docs_taxonomy.py` - PASS:**
   - `docs/AGENTS.md:12` and `docs/AGENTS.md:23` list `scripts/check_docs_taxonomy.py` scan targets as `kanban/web/src/features/docs-center/wikiManifest.ts`, `kanban/web/src`, `kanban/api/problems.py`, and optional `--wiki-dir` / `KANBAN_WIKI_PATH`.
   - Live source confirms `DEFAULT_MANIFEST_PATH = "kanban/web/src/features/docs-center/wikiManifest.ts"`, `DEFAULT_WEB_SRC_DIR = "kanban/web/src"`, and `DEFAULT_PROBLEMS_PATH = "kanban/api/problems.py"` (`scripts/check_docs_taxonomy.py:35-37`), plus `run_taxonomy_audit` (`scripts/check_docs_taxonomy.py:782-820`) running manifest taxonomy, web-src link checks, `problems.py` link checks, optional `wiki_dir` checks (`--wiki-dir` or `KANBAN_WIKI_PATH` fallback in `main`), and dash checks.

## 2. QA Evidence Packet & Layout Integrity (`docs/qa/KAN-907/`)

- **`unit-test-results.txt`:** `HEAD=eafe6cb037fc9888646b7727e3fd5eaec5d9c88f`; `uv run pytest -W error tests/test_workspace_layout.py scripts/tests/test_custom_agent_manifests.py kanban/tests/contracts/test_storage_and_url_contracts.py scripts/tests/test_ci_workflow.py` reported `58 passed in 7.99s` (`EXIT=0`).
- **`build-check.txt`:** `HEAD=eafe6cb037fc9888646b7727e3fd5eaec5d9c88f`; `check_no_dashes.py --all` (`EXIT=0`, skipping >5 MiB `docs/qa/KANBA-205/mcp-transcript.txt`), explicit `check_no_dashes.py` on all 10 `AGENTS.md` files (`EXIT=0`), `check_docs_taxonomy.py` (`EXIT=0`, 0 violations), `secret_scan_gate.py --full-history` (`EXIT=0`, 0 un-allowlisted secrets), `wc -c` total `83644` UTF-8 bytes across 10 `AGENTS.md` files (every file <= `24,000` bytes; largest is `kanban/AGENTS.md` at `21210` bytes), all 10 `CLAUDE.md -> AGENTS.md` symlinks verified, `OVERALL_EXIT=0`.
- **`message-to-reality-checker.md`:** Lists 12 Turn-1 primary source entries with concise line ranges (max range 66 lines: `tests/test_workspace_layout.py` `L85-L150`, verified on disk alongside `scripts/tests/test_custom_agent_manifests.py` `L255-L286`). Explicitly documents the 5 relative `CLAUDE.md -> AGENTS.md` symlinks (`deploy/CLAUDE.md`, `docs/CLAUDE.md`, `kanban/web/CLAUDE.md`, `scripts/CLAUDE.md`, `tests/CLAUDE.md`, mode `120000` in `git-diff.patch`) and explains that `kanban/ops/qa_packet_verifier.py` (`check_no_symlink_segments` at line 445, raising `CODE_SYMLINK_ESCAPE` on symlink segments) excludes symlinks from `changed-files-manifest.txt`.
- **`changed-files-manifest.txt`:** Clean `sha256sum` format with 18 entries covering the 12 regular repo files plus 6 `docs/qa/KAN-907/*` artifacts (excluding the 5 relative `CLAUDE.md -> AGENTS.md` symlinks as documented in `message-to-reality-checker.md`).
- **`git-diff.patch`:** Clean 17-file diff scope covering the 5 refreshed `AGENTS.md` files, 5 new `AGENTS.md` manifests, 5 new `CLAUDE.md -> AGENTS.md` symlinks (`120000`), `scripts/tests/test_custom_agent_manifests.py`, and `tests/test_workspace_layout.py`.

## 3. Non-Blocking Coordinator Follow-Ups

1. **Refresh Packet Hashes & R2 Note After Writing Reviews:** This read-only review sandbox has no shell access, so `changed-files-manifest.txt` SHA-256 digests could not be recomputed here. After saving this Round 2 `api-specialist-review.md` and the refreshed `ui-specialist-review.md`, update the specialist review note in `docs/qa/KAN-907/message-to-reality-checker.md` and regenerate `docs/qa/KAN-907/changed-files-manifest.txt` before re-running `reality-checker`.
2. **Commit Parity Verification:** Raw test/build logs record `HEAD=eafe6cb037fc9888646b7727e3fd5eaec5d9c88f`, while the reported worktree commit is `9d354dd28732ebb843d9efbf83c34276f0e3f396`. Without `git` execution in this sandbox, verify `git diff eafe6cb037fc9888646b7727e3fd5eaec5d9c88f..9d354dd28732ebb843d9efbf83c34276f0e3f396` touches only `docs/qa/KAN-907/` artifacts (all inspected repo manifest files match `git-diff.patch`).
3. **Byte-Cap Headroom (`kanban/AGENTS.md`):** `kanban/AGENTS.md` is `21210` bytes (`88%` of the `24,000`-byte cap). Future additions should stay concise or offload deep references into `docs/`.
4. **Future Scope Note (`32`-lemma count):** `agent/AGENTS.md` and `mcp/AGENTS.md` still cite the `32`-lemma catalog present on this base branch. Once `KAN-911` merges into `main`, refresh that count in a follow-up manifest pass.
5. **Doc Precision Note (`check_no_dashes.py` 5 MiB skip):** Optionally mention the `5 MiB` skip threshold in `scripts/AGENTS.md:18` during a future touch.

Verdict: APPROVED
