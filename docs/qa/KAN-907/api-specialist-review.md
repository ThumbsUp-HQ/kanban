# API, MCP & Architecture Manifest Specialist Review - KAN-907

- **Ticket:** `KAN-907` (`[KB-AUDIT-AGENTS-01] Refresh 5 existing AGENTS.md manifests and add 5 new manifests + CLAUDE.md symlinks (kanban/web, deploy, scripts, docs, tests)`)
- **Reviewer:** `backend-architect` (Native Custom Subagent, Read-Only Audit)
- **Reviewed Worktree Commit:** `464c562c58577d2ab6b44325e5758e35836da532` (`swarm-b-agents-faf0de70`)

## 1. Factual Accuracy of API, MCP, Database & Runtime Contracts

1. **MCP Surface & Tool Contracts (`mcp/AGENTS.md:1-19`, `L59-67`, `AGENTS.md:22`):**
   - Accurately documents `24` total live MCP tools across the 3 isolated surfaces: `9` on `/mcp/agent` (`search_tickets`, `read_ticket`, `create_ticket`, `update_ticket`, `begin_work`, `transition_ticket`, `complete_work`, `add_comment`, `link_objects`, noting `update_workpad` is retired from `/mcp/agent` while retained in `mcp/auth.py`, `kanban.security.lemmas.primitives`, and hidden `mcp/cli/schema_cli.py` shims), `3` on `/mcp/docs` (`search`, `create`, `update`), and `12` on `/mcp/admin` (`ADMIN_TOOL_NAMES`).
   - Accurately records the `<= 1,350`-token `tools/list` schema budget (`< 4,800` compact bytes on `/mcp/agent`), 3-parameter `search_tickets` Query DSL (`mcp/query_dsl.py`: `query`, `limit <= 50`, `cursor`, `MAX_QUERY_LEN=500`, `MAX_TOKENS=32`, `MAX_ARRAY_ITEMS=20`), `mcp/scoping.py` `identifiers[]` and DSL `project:`/`p:`/`parent:` guards, `internal_hmac` + `mcp/jwks_cache.py` (`JwksKeyCache` zero-`MASTER_KEK` ES256 key cache), and `45s` (`_GATE_WAIT_TIMEOUT_MS = 45000`, `_GATE_HTTP_TIMEOUT_S = 52.0`) async gate waits on `complete_work` and `transition_ticket`.
2. **Database & Migration Contracts (`database/AGENTS.md:20-23`, `AGENTS.md:21`):**
   - Accurately reflects the `101` SQLAlchemy 2.0 `DeclarativeBase` models, current linear Alembic head `p6_68_fake_env_decoy_settings` (`p6_65_raise_gate_timeout_ceiling_60m` through `p6_68_fake_env_decoy_settings`), and `database/dsn.py` `*_FILE` secret-pointer helpers (`resolve_cli_database_dsn`, `resolve_tcp_dsn_from_password_file`, `resolve_valkey_url_from_acl_file`, `read_secret_file` with `O_NOFOLLOW` and `MAX_SECRET_FILE_BYTES=4096`).
3. **Agent Runtime & Kanban Core Contracts (`agent/AGENTS.md:38-42`, `kanban/AGENTS.md:9-18`, `AGENTS.md:20-23`):**
   - `agent/AGENTS.md` accurately documents the `60m` (`3_600_000` ms) gate timeout ceiling with proportional `compute_final_verdict_reserve_ms` capped at `5m` (`FINAL_VERDICT_RESERVE_MS = 300_000`, `KAN-893`), `agent/tools/schemas.py` Query DSL hints, and `agent/tests/test_onboarding_casting_behavior.py` (`KAN-895`).
   - `kanban/AGENTS.md` accurately documents `kanban/origin_utils.py`, `kanban/sandbox/remote_client.py` (`RemoteSandboxTierBRunner`, `MAX_REQUEST_FRAME_BYTES=262_144`, `MAX_RESPONSE_FRAME_BYTES=131_072`), `kanban/api/internal/mcp_introspect.py`, `kanban/ops/llms_txt.py` 4-level `OnboardingCastConfig`, `kanban/issues/proof.py` (`hydrate_verification_proof`), opt-in `/.env` decoy (`fake_env_decoy`), conditional `Strict-Transport-Security` / `X-Robots-Tag`, and links cleanly to `kanban/web/AGENTS.md`.
   - Root `AGENTS.md` preserves Section `7. **Cascading Storage, Persisted URI & Key-Derivation Contracts` and `TOOLS.md`, while member manifests retain `STOR-*`, `URI-*`, and `CRYP-*` contract markers.

## 2. Layout, Byte Budgets, Symlinks & Proof Packet Verification

- **All 10 `AGENTS.md` Byte Caps (`<= 24,000` UTF-8 bytes):** `AGENTS.md` (`15,572` B), `kanban/AGENTS.md` (`20,842` B), `database/AGENTS.md` (`14,157` B), `mcp/AGENTS.md` (`10,187` B), `agent/AGENTS.md` (`9,258` B), `kanban/web/AGENTS.md` (`3,039` B), `deploy/AGENTS.md` (`2,824` B), `scripts/AGENTS.md` (`2,454` B), `docs/AGENTS.md` (`2,445` B), and `tests/AGENTS.md` (`1,958` B).
- **Headings, Symlinks & Hygiene:** All 5 new folder manifests (`kanban/web`, `deploy`, `scripts`, `docs`, `tests`) include all 7 `REQUIRED_HEADINGS` and relative `CLAUDE.md -> AGENTS.md` symlinks, with zero legacy `GEMINI.md` files, zero stale MCP wrapper tool references, and zero Unicode em/en-dashes.
- **Automated Regression Suite & QA Packet (`docs/qa/KAN-907/`):** `tests/test_workspace_layout.py`, `scripts/tests/test_custom_agent_manifests.py`, `kanban/tests/contracts/test_storage_and_url_contracts.py`, and `scripts/tests/test_ci_workflow.py` all pass (`57 passed in 6.44s`), `check_no_dashes --all` and `secret_scan_gate.py --staged` pass cleanly, and `message-to-reality-checker.md` provides 5 verified `<100`-line Turn-1 source slices.

Verdict: APPROVED
