# Reality Checker Verification Packet: KAN-970

## Summary
KAN-970 (`[SEC-AISPK-001] Scrub Secrets Pre-Truncation in Sparkle and Enforce Air-Gap, Residency Lock, and Rate Limits`) hardens Sparkle completion ingestion, context retrieval, budget accounting, routing, SSRF protection, rate limiting, and surface-matched authorization.

## Specialist Reviews
- API Specialist Review: Attached and APPROVED in `docs/qa/KAN-970/api-specialist-review.md`
- UI Specialist Review: `N/A - Non-UI Ticket` (see `docs/qa/KAN-970/ui-specialist-review.md`)

## Key Code Changes
1. **Scrub Before Truncation:** `agent/sparkle/pipeline.py` runs `outbound_secret_scrubber` on full unsliced `req.prefix` and `req.suffix` before slicing to 1,500/500 characters. `agent/sparkle/retrieval.py` scrubs the full `raw_chunk` before slicing to `_MAX_SNIPPET_CHARS` (400 chars).
2. **Scoped `RLSContext` and Budget Split:** `agent/sparkle/pipeline.py` introduces `_to_budget_rls_context` (writable, preserving `credential_boundary`, `ephemeral_project_id`, `agent_principal_id`, `user_access_hash`, and deny-all frozensets), keeps retrieval strictly `read_only=True` under `app_rls_reader` (18ms timeout), removes `contextlib.suppress(Exception)` around `bind_rls_context` (fail closed), and marks `reservation_finalized = True` before `settle()` so failed settlement never refunds consumed tokens as free.
3. **Residency Lock, Per-Workspace Air-Gap, and `ollama` SSRF Pinning:** `agent/providers/router.py` locks `_select_eligible_from_candidates` strictly to `first_candidate.residency_tier` regardless of `air_gap_mode`. `agent/sparkle/router.py` resolves `WorkspaceSettings.air_gap_mode` per request (failing closed to `True` on DB error, never mutating shared routers). `kanban/ai_config/net_guard.py` imports and enforces `HARD_DENIED_METADATA_NETWORKS` and `is_hard_denied_metadata_ip` from `kanban.security.ssrf` (including IPv4-mapped, NAT64, 6to4, and Teredo). `kanban/ai_config/service.py` strips trailing dots before literal-IP checks and preserves `KAN-922` runtime DB pool wiring.
4. **Rate Limits and Surface-Matched Capabilities:** `agent/sparkle/router.py` enforces fail-closed per-principal (`30/60s`) and per-IP (`60/60s`) rate limits (`429 RATE_LIMITED`, `503 RATE_LIMIT_UNAVAILABLE` on backend error) before reading body or touching DB/LLM, and requires `COMMENT` (bit 2) strictly for `surface == "comment"` and `EDIT` (bit 4) for `summary`/`description`/`sticky`/`doc` (`403 FORBIDDEN` for `VIEW`-only callers, `404 NOT_FOUND` for unreadable resources).

## Test, Coverage, and Static Proof
- `docs/qa/KAN-970/unit-test-results.txt` (unfiltered `-W error`, zero `-W ignore` flags, `KB_TEST_DB_PREFIX=kanban_test_kan970`): **42 passed in 51.29s**, `PYTEST_EXIT=0`, `CLI_HELP_EXIT=0`.
  - `agent/sparkle/pipeline.py`: **98%** (322 stmts, 4 miss, 96 branches, 6 partial)
  - `agent/sparkle/retrieval.py`: **98%** (131 stmts, 1 miss, 50 branches, 2 partial)
  - `agent/sparkle/router.py`: **97%** (269 stmts, 6 miss, 96 branches, 6 partial)
  - `kanban/ai_config/net_guard.py`: **96%** (200 stmts, 5 miss, 92 branches, 4 partial)
  - `kanban/ai_config/service.py`: **95%** (757 stmts, 25 miss, 256 branches, 18 partial)
- `docs/qa/KAN-970/build-check.txt`: `ruff check .` (0), `ruff format --check .` (0, 4941 files), `mypy` (0, 1944 files), `lint-imports` (2 kept, 0 broken, 0), `scripts.check_no_dashes --all` (0), `EXIT_CODE=0`.
- Updated legacy and companion tests (`agent/tests/test_sec_agent_002.py`, `agent/tests/test_sec_agent_003.py`, `agent/tests/providers/test_router.py`, `agent/tests/cli/test_validate_tool_call.py`, `agent/tests/sparkle/test_router_endpoint.py`) to match KAN-970 hardened invariants (no refund on settle failure, `403` for VIEW-only callers, strict residency lock with `air_gap_mode=False`, fail-closed rate limiter mock on isolated unit apps). Companion + offline `test_validate_sparkle.py` CLI run appended to `docs/qa/KAN-970/unit-test-results.txt` (**77 passed, `LEGACY_AND_CLI_EXIT=0`**).

## Turn-1 Primary Source Files
- `agent/sparkle/pipeline.py` (L230-L258)
- `agent/sparkle/pipeline.py` (L455-L483)
- `agent/sparkle/pipeline.py` (L746-L765)
- `agent/sparkle/retrieval.py` (L245-L263)
- `agent/sparkle/router.py` (L77-L110)
- `agent/sparkle/router.py` (L129-L150)
- `agent/sparkle/router.py` (L415-L448)
- `agent/sparkle/router.py` (L452-L480)
- `agent/providers/router.py` (L205-L226)
- `kanban/ai_config/net_guard.py` (L128-L156)
- `kanban/ai_config/service.py` (L142-L165)
- `docs/qa/KAN-970/unit-test-results.txt` (L141-L160)
- `docs/qa/KAN-970/build-check.txt` (L1-L35)
