> Gate inspection tip: Call `read_file('deploy/AGENTS.md')`, `read_file('tests/test_workspace_layout.py')`, `read_file('scripts/tests/test_custom_agent_manifests.py')`, and `read_file('docs/qa/KAN-907/build-check.txt')` directly.
> Do NOT rely on `repo_tree` for git mode `120000` symlinks (`deploy/CLAUDE.md`, `docs/CLAUDE.md`, `kanban/web/CLAUDE.md`, `scripts/CLAUDE.md`, `tests/CLAUDE.md` -> `AGENTS.md`).
> Exact `git ls-tree HEAD` mode `120000` blob output for all 5 symlinks (plus `deploy/AGENTS.md`) is appended to `docs/qa/KAN-907/build-check.txt`.

## Turn-1 Primary Source Files

| File | Verified Range | Purpose |
| :--- | :--- | :--- |
| `AGENTS.md` | `L19-L24` | Refreshed top-level module topology (`kanban/web/AGENTS.md`, `p6_68`, `24` MCP tools, `60m`/`5m` gate ceiling) |
| `agent/AGENTS.md` | `L38-L42` | Corrected `FINAL_VERDICT_RESERVE_MS = 90_000` and `MAX_FINAL_VERDICT_RESERVE_MS = 300_000` (`in_app_sdk.py:128-129`) |
| `database/AGENTS.md` | `L19-L25` | Refreshed `101` SQLAlchemy models, Alembic head `p6_68_fake_env_decoy_settings`, and `database/dsn.py` `*_FILE` helpers |
| `deploy/AGENTS.md` | `L1-L31` | Corrected `*_FILE` env vars (`KANBAN_DB_PASSWORD_FILE`, `KANBAN_MIGRATOR_PASSWORD_FILE`, `KANBAN_RELAY_PASSWORD_FILE`, `KANBAN_VALKEY_ACL_FILE`) |
| `docs/AGENTS.md` | `L1-L29` | Documented exact `check_docs_taxonomy.py` scan targets (`wikiManifest.ts`, `kanban/web/src`, `kanban/api/problems.py`, optional `--wiki-dir`) |
| `kanban/AGENTS.md` | `L1-L20` | Added `/internal/v1/mcp/introspect`, `/api/v1/internal/mcp/introspect`, and `verify_internal_auth` |
| `kanban/web/AGENTS.md` | `L1-L35` | Added `kanban-worker` Trusted Types policy alongside `kanban-sanitizer` and `dompurify` |
| `mcp/AGENTS.md` | `L61-L67` | Removed `status: batch,` from `complete_work` batch return shape (`{completed, failed, results[]}`) |
| `scripts/AGENTS.md` | `L1-L32` | Clarified `scripts/check_no_dashes.py --all` walks `docs/` and `.agents/` (`.md`, `.yaml`, `.yml`, `.toml`, `.txt`) |
| `scripts/tests/test_custom_agent_manifests.py` | `L255-L286` | Enforces zero `"call_mcp_tool"` and zero Unicode dashes across all 10 `AGENTS.md` files |
| `tests/AGENTS.md` | `L1-L29` | New test suite manifest documenting fixtures, `SAVEPOINT` RLS isolation, and coverage contracts |
| `tests/test_workspace_layout.py` | `L85-L150` | Enforces 5 new `AGENTS.md` manifests, `CLAUDE.md -> AGENTS.md` symlinks, 7 headings, and 24,000-byte cap |

# Verification Packet - KAN-907 (`[KB-AUDIT-AGENTS-01]`) - Round 2

- Tested commit (`HEAD` in raw logs): `eafe6cb037fc9888646b7727e3fd5eaec5d9c88f`
- `git-diff.patch` scope: exact 17 repo files from `9f19ac09f~1..eafe6cb03` (note: `kanban/AGENTS.md` preserves the 2-line `KAN-905` `e3138a665` update to `PrecompressedSPAStaticApp` and `SecurityHeadersMiddleware`).
- Symlink note (5 of the 17 repo files): `deploy/CLAUDE.md`, `docs/CLAUDE.md`, `kanban/web/CLAUDE.md`, `scripts/CLAUDE.md`, and `tests/CLAUDE.md` are relative symlinks (`-> AGENTS.md`, mode `120000` in `git-diff.patch`, verified by `ls -la` in `build-check.txt` and `tests/test_workspace_layout.py`). `kanban/ops/qa_packet_verifier.py` (`check_no_symlink_segments`) rejects symlinks from `changed-files-manifest.txt`, so the 12 regular repo files + 6 `docs/qa/KAN-907/*` artifacts (`18` entries) are hashed in `changed-files-manifest.txt`.
- Specialist reviews (Round 2): Both `api-specialist-review.md` (`backend-architect`, correcting `FINAL_VERDICT_RESERVE_MS = 90_000` / `MAX_FINAL_VERDICT_RESERVE_MS = 300_000`) and `ui-specialist-review.md` (`ux-architect`, exact `routes.tsx:379,402,645-654,703-708,854-869` citations including `data-testid` at `L707`) are refreshed and `Status: APPROVED`.

| Check | Outcome | Evidence |
| :--- | :--- | :--- |
| RC R1 Factual Fixes (7 `AGENTS.md` files) | PASS (verified in source) | `git-diff.patch` (`17` repo files) |
| New Manifests + `CLAUDE.md` Symlinks (5 dirs) | PASS (`-> AGENTS.md`, 7 headings, `< 24,000` B) | `build-check.txt`, `tests/test_workspace_layout.py` |
| Targeted Pytest Suite (`-W error`) | PASS (`58 passed in 7.99s`, `EXIT=0`) | `unit-test-results.txt` |
| Dash, Taxonomy & Full-History Secret Gates | PASS (all `EXIT=0`, `OVERALL_EXIT=0`) | `build-check.txt` |
| Specialist Reviews (Docs/Manifests) | PASS (Round 2 `APPROVED`) | `api-specialist-review.md`, `ui-specialist-review.md` |
| Integrity Manifest (`sha256sum`) | PASS (`12` regular repo files + `6` packet files) | `changed-files-manifest.txt` |
