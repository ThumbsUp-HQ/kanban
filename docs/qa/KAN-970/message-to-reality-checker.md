# Reality Checker Verification Packet: KAN-970

## Summary
KAN-970 (`[SEC-AISPK-001] Scrub Secrets Pre-Truncation in Sparkle and Enforce Air-Gap, Residency Lock, and Rate Limits`) hardens Sparkle ingestion, retrieval, budget accounting, routing, SSRF protection, air-gap DNS pinning, rate limiting, and surface-matched authorization.

## Specialist Reviews
- API Specialist Review: Attached and APPROVED in `docs/qa/KAN-970/api-specialist-review.md`
- UI Specialist Review: `N/A - Non-UI Ticket` (see `docs/qa/KAN-970/ui-specialist-review.md`)

## Key Code Changes (Including Specialist Remediation Round)
1. **Scrub Before Truncation:** `agent/sparkle/pipeline.py` scrubs unsliced `req.prefix`/`req.suffix` before 1,500/500 slicing; `agent/sparkle/retrieval.py` scrubs full `raw_chunk` before 400-char slicing.
2. **Scoped `RLSContext` and Budget Split:** `agent/sparkle/pipeline.py` keeps retrieval `read_only=True` under `app_rls_reader`, runs budget checks in a separate writable `_to_budget_rls_context` (preserving `credential_boundary`, `ephemeral_project_id`, `agent_principal_id`, `user_access_hash`, deny-all frozensets), removes `contextlib.suppress(Exception)` around `bind_rls_context`, and sets `reservation_finalized = True` before `settle()` so failed settlement never refunds consumed tokens.
3. **Residency Lock, Per-Workspace Air-Gap, and SSRF Pinning:** `agent/providers/router.py` locks `_select_eligible_from_candidates` strictly to `first_candidate.residency_tier` regardless of `air_gap_mode`. `agent/sparkle/router.py` reads per-workspace `WorkspaceSettings.air_gap_mode` (failing closed to `True` on DB error, never mutating shared routers). `kanban/ai_config/net_guard.py` imports `HARD_DENIED_METADATA_NETWORKS` and `is_hard_denied_metadata_ip` from `kanban.security.ssrf` and rejects `PRIVATE_LAN_NETWORKS` for embedded 6to4 (`ip.sixtofour`) and Teredo (`ip.teredo`) addresses alongside NAT64. `kanban/ai_config/service.py` enforces local/private LAN on `ollama` under `air_gap_mode=True` in `_check_air_gap`, forces `allowed_cidrs = LOCAL_AND_PRIVATE_CIDRS` in `probe_provider` whenever `not is_https or norm_kind == "ollama" or air_gap_mode is True` (mapping non-ollama air-gap CIDR denials to `AIR_GAP_EGRESS_DENIED`), strips trailing dots, and preserves `KAN-922` runtime DB pool wiring.
4. **Rate Limits and Surface-Matched Capabilities:** `agent/sparkle/router.py` enforces fail-closed per-principal (`30/60s`) and per-IP (`60/60s`) rate limits (`429 RATE_LIMITED`, `503 RATE_LIMIT_UNAVAILABLE`) before body/DB/LLM, and requires `COMMENT` (bit 2) strictly for `surface == "comment"` and `EDIT` (bit 4) for ticket/doc/sticky surfaces (`403 FORBIDDEN` for `VIEW`-only callers, `404` for unreadable resources).

## Test, Coverage, CLI, and Static Proof
- **Pre-Production Safety Attestation:** Zero destructive probes, configuration mutations, or load tests were executed against the protected pre-production instance. All verification ran strictly against local hermetic ephemeral databases (`kanban_test_kan970*`) using non-superuser `kanban_app` and offline `FixtureLLMProvider`.
- `docs/qa/KAN-970/unit-test-results.txt` (unfiltered `-W error`, zero `-W ignore` flags):
  - Core suite (`test_sparkle_security.py`, `test_latency_budget.py`, `test_service.py`): **42 passed in 44.24s**, `PYTEST_EXIT=0`. Coverage: `pipeline.py` **98%**, `retrieval.py` **98%**, `router.py` **97%**, `net_guard.py` **96%**, `service.py` **95%**.
  - Updated legacy/companion suite (`test_router_endpoint.py`, `test_sec_agent_002.py`, `test_sec_agent_003.py`, `test_router.py`, `test_validate_tool_call.py`): **59 passed in 11.98s**, `LEGACY_EXIT=0`.
  - Real offline CLI (`uv run kanban-agent validate-sparkle --provider fixture --cassette tests/fixtures/ai/sparkle_cli_pkce_ldap.yaml --input-markdown "Enforce PKCE S256 on OAuth2 cards and verify | before LDAP bind." --project KAN --as-user @adam --database-url <kanban_app-ephemeral-db>`): **`VALIDATE_SPARKLE_EXIT=0`** (`Valid: true | Status: ok | TTFT: 19.6ms | Breaker: CLOSED`).
- `docs/qa/KAN-970/build-check.txt`: `ruff check .` (0), `ruff format --check .` (0), `mypy` (0), `lint-imports` (2 kept, 0 broken), `scripts.check_no_dashes --all` (0), `EXIT_CODE=0`.

## Turn-1 Primary Source Files
- `kanban/ai_config/service.py` (L290-L315)
- `kanban/ai_config/service.py` (L1461-L1491)
- `kanban/ai_config/net_guard.py` (L131-L157)
- `agent/sparkle/pipeline.py` (L455-L476)
- `agent/sparkle/retrieval.py` (L245-L263)
- `agent/sparkle/router.py` (L129-L148)
- `agent/providers/router.py` (L207-L226)
- `agent/tests/sparkle/test_sparkle_security.py` (L291-L310)
- `kanban/tests/ai_config/test_service.py` (L1856-L1880)
- `agent/tests/cli/test_validate_tool_call.py` (L195-L214)
- `agent/tests/providers/test_router.py` (L284-L300)
- `agent/tests/sparkle/test_router_endpoint.py` (L164-L180)
- `agent/tests/test_sec_agent_002.py` (L780-L798)
- `agent/tests/test_sec_agent_003.py` (L515-L530)
- `docs/qa/KAN-970/unit-test-results.txt` (L1-L21)
- `docs/qa/KAN-970/unit-test-results.txt` (L305-L326)
- `docs/qa/KAN-970/build-check.txt` (L1-L30)
