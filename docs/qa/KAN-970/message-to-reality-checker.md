# Reality Checker Verification Packet: KAN-970 (Round 2)

## Fast-Path Verbatim Primary Source Excerpts
Start with `docs/qa/KAN-970/primary-source-excerpts.md` (L1-L210) for compact verbatim line-numbered excerpts of every critical guard, and verify any file directly using `read_file` with `start_line`/`end_line` (`StartLine`/`EndLine`). Key ranges:
- `kanban/ai_config/service.py` (L290-L313: `_check_air_gap`, L760-L788: `KAN-922` `secret_session_factory` pool wiring intact, L1461-L1491: `require_local` & `AIR_GAP_EGRESS_DENIED` mapping)
- `kanban/ai_config/net_guard.py` (L131-L157: 6to4 / Teredo / NAT64 unwrap denial)
- `agent/providers/router.py` (L213-L220, L247-L276: residency lock & `_get_air_gap_eligible_candidates`)
- `agent/sparkle/router.py` (L85-L98: `_resolve_sparkle_client_ip` fail-closed contract)
- `agent/sparkle/retrieval.py` (L254-L265: fail-closed retrieval degradation + structured exception type logging)

## Summary
KAN-970 (`[SEC-AISPK-001] Scrub Secrets Pre-Truncation in Sparkle and Enforce Air-Gap, Residency Lock, and Rate Limits`) hardens Sparkle ingestion, retrieval, budget accounting, routing, SSRF protection, air-gap DNS pinning, rate limiting, and surface-matched authorization. Round 2 resolves the two adversarial findings, adds targeted regression unit tests, refreshes full PG16 branch-coverage and static-check logs, adds `primary-source-excerpts.md`, and recomputes the complete 20-file manifest.

## Specialist Reviews
- API Specialist Review: `docs/qa/KAN-970/api-specialist-review.md` (ready for fresh replacement by Wave Security Engineer)
- UI Specialist Review: `N/A - Non-UI Ticket` (see `docs/qa/KAN-970/ui-specialist-review.md`)

## Round-2 Adversarial Finding Resolutions
1. **`agent/sparkle/router.py` (L85-L98, `_resolve_sparkle_client_ip` `"unknown"` key):** Kept `"unknown"` intentionally to match the repo-wide fail-closed contract in `kanban/security/client_ip.py` (L193-L195: missing or peerless scope returns `"unknown"` without consulting forwarding headers). Returning a unique/random key would allow malformed-scope requests to bypass per-IP rate limiting; sharing the `"unknown"` bucket caps all peerless callers collectively at `60/60s` while per-principal limiting (`30/60s`) runs first. Documented directly in the docstring and verified by unit test in `agent/tests/sparkle/test_sparkle_security.py` asserting both `"unknown"` return and shared-bucket `429 RATE_LIMITED`.
2. **`agent/sparkle/retrieval.py` (L254-L265, broad `except` handler):** Kept graceful fail-closed degradation returning `([], "empty")` (zero snippets leaked, never queries without bound RLS context) because both `agent/tests/sparkle/test_retrieval.py` (`test_retrieve_context_statement_timeout_and_db_error`) and `agent/tests/sparkle/test_sparkle_security.py` explicitly require `RuntimeError` during retrieval to return `([], "empty")`. Removed redundant `DBAPIError` tuple member (and unused import), added structured exception type logging (`type(exc).__name__`), documented the fail-closed rationale inline, and added `test_retrieve_context_rls_bind_error_fails_closed_and_logs_type` in `agent/tests/sparkle/test_sparkle_security.py`.

## Key Code Changes (Round 1 + Round 2)
1. **Scrub Before Truncation:** `agent/sparkle/pipeline.py` scrubs unsliced `req.prefix`/`req.suffix` before 1,500/500 slicing; `agent/sparkle/retrieval.py` scrubs full `raw_chunk` before 400-char slicing.
2. **Scoped `RLSContext` and Budget Split:** `agent/sparkle/pipeline.py` keeps retrieval `read_only=True` under `app_rls_reader`, runs budget checks in a separate writable `_to_budget_rls_context`, removes `contextlib.suppress(Exception)` around `bind_rls_context`, and sets `reservation_finalized = True` before `settle()`.
3. **Residency Lock, Per-Workspace Air-Gap, and SSRF Pinning:** `agent/providers/router.py` locks `_select_eligible_from_candidates` strictly to `first_candidate.residency_tier` regardless of `air_gap_mode`. `agent/sparkle/router.py` reads per-workspace `WorkspaceSettings.air_gap_mode` (failing closed to `True` on DB error). `kanban/ai_config/net_guard.py` rejects `PRIVATE_LAN_NETWORKS` for embedded 6to4 (`ip.sixtofour`), Teredo (`ip.teredo`), and NAT64 addresses. `kanban/ai_config/service.py` enforces local/private LAN on `ollama` under `air_gap_mode=True` in `_check_air_gap`, forces `allowed_cidrs = LOCAL_AND_PRIVATE_CIDRS` in `probe_provider` when `require_local` is True, maps non-ollama air-gap CIDR denials to `AIR_GAP_EGRESS_DENIED`, and preserves `KAN-922` `secret_session_factory` pool wiring.
4. **Rate Limits and Surface-Matched Capabilities:** `agent/sparkle/router.py` enforces fail-closed per-principal (`30/60s`) and per-IP (`60/60s`) rate limits (`429 RATE_LIMITED`, `503 RATE_LIMIT_UNAVAILABLE`) before body/DB/LLM, and requires `COMMENT` (bit 2) for `surface == "comment"` and `EDIT` (bit 4) for ticket/doc/sticky surfaces.

## Test, Coverage, and Static Proof (Round 2)
- **Pre-Production Safety Attestation:** Zero destructive probes, configuration mutations, or load tests were executed against the protected pre-production instance. All verification ran strictly against an isolated local ephemeral `pgvector/pgvector:pg16` container (`kan970r2`, prefix `kanban_test_kan970r2`, torn down immediately after completion) using non-superuser `kanban_app` and offline `FixtureLLMProvider`.
- `docs/qa/KAN-970/unit-test-results.txt` (L1-L36, pure unfiltered `-W error`, **108 passed, 0 failed, `PYTEST_EXIT=0`**):
  - `agent/tests/sparkle/test_sparkle_security.py`, `test_latency_budget.py`, `test_retrieval.py`: **22 passed in 46.56s** (`AGENT_SPARKLE_EXIT=0`). Coverage: `agent/sparkle/pipeline.py` **98%**, `agent/sparkle/retrieval.py` **99%**, `agent/sparkle/router.py` **97%**.
  - `kanban/tests/ai_config/test_service.py`: **27 passed in 2.47s** (`KANBAN_AICONFIG_EXIT=0`). Coverage: `kanban/ai_config/net_guard.py` **96%**, `kanban/ai_config/service.py` **95%**.
  - Legacy companion suite (`test_router_endpoint.py`, `test_sec_agent_002.py`, `test_sec_agent_003.py`, `test_router.py`, `test_validate_tool_call.py`): **59 passed in 11.47s** (`LEGACY_COMPANION_EXIT=0`).
  - Note: Third-party `.venv/.../google/genai/types.py` bytecode was precompiled before running pure `-W error` so its upstream docstring escape sequence did not trigger a spurious Python 3.12 `SyntaxWarning` during collection.
- `docs/qa/KAN-970/build-check.txt` (L1-L37): `ruff check .` (`0`), `ruff format --check .` (`5100 files already formatted`, `0`), `mypy` (`1963 source files`, `0`), `lint-imports` (`2 kept, 0 broken`, `0`), `scripts.check_no_dashes --all` (`0`), **`EXIT_CODE=0`**.
- `docs/qa/KAN-970/changed-files-manifest.txt`: **20 files** (all source, test, and QA artifacts), verified with `sha256sum -c` (`0 FAILED`).

## Turn-1 Primary Source Files
- `docs/qa/KAN-970/primary-source-excerpts.md` (L1-L210)
- `docs/qa/KAN-970/unit-test-results.txt` (L1-L36)
- `docs/qa/KAN-970/build-check.txt` (L1-L37)
- `docs/qa/KAN-970/changed-files-manifest.txt` (L1-L20)
- `agent/sparkle/router.py` (L85-L98)
- `agent/sparkle/retrieval.py` (L254-L265)
- `kanban/ai_config/service.py` (L290-L313, L760-L788, L1461-L1491)
- `kanban/ai_config/net_guard.py` (L131-L157)
- `agent/providers/router.py` (L213-L220, L247-L276)
