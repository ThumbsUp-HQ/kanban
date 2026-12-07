# API Specialist Review - KAN-810 (`[SEC-AGENT-001][CRITICAL]`)

- **Ticket:** `KAN-810` - Multi-Vector Air-Gap and CIDR Egress Bypasses via `OllamaSettings` Auto-Whitelist, Router Tier Spoofing, Syntactic LAN Hostnames, and `sticky_promo_ai`
- **Commit Reviewed:** `436f9e4a` (merged locally on `main`)
- **Reviewer Role:** Backend Architect (`backend-architect` subagent)
- **Verdict:** **APPROVED**

---

## Executive Summary

Commit `436f9e4a` closes all four `CWE-863` air-gap and CIDR egress bypasses across `agent/providers/ollama.py`, `agent/providers/router.py`, `kanban/ai_config/net_guard.py`, and `kanban/api/v1/sticky_promo_ai.py` while preserving local/LAN Ollama support, `FixtureLLMProvider` offline tests, and `kanban-agent` CLI validation:

1. **`OllamaSettings` Auto-Whitelist Removed (`agent/providers/ollama.py`):**
   - `_default_allowed_cidrs_for_url` auto-populates default CIDRs **only** for loopback (`127.0.0.1`, `::1`, `localhost`) or `is_local_or_private_ip(ip)` when `allowed_ollama_cidrs` is omitted.
   - `validate_settings` no longer appends arbitrary literal IPs to explicit `allowed_ollama_cidrs` and rejects hard-denied link-local, multicast, or metadata literal IPs via `is_hard_denied(ip)`.
2. **Router Tier Spoofing Eliminated & Async Air-Gap Egress Enforced (`agent/providers/router.py`):**
   - `_get_candidate_kind` resolves provider kind strictly from concrete provider classes (`GeminiProvider`, `OpenAIProvider`, `OllamaProvider`), exact `FixtureLLMProvider`, `provider.kind`, or class name token (defaulting to `"unknown"`), never from `candidate.residency_tier`.
   - `_enforce_air_gap_egress` and `_get_air_gap_eligible_candidates` are wired into all five async router methods (`stream_complete`, `generate_structured`, `probe_tool_call`, `embed_batch`, `health_probe`), enforcing both `AirGapGuard.check(...)` and `enforce_local_private_egress(str(raw_url), resolver=resolver)` against `LOCAL_AND_PRIVATE_CIDRS`.
3. **DNS-Verified Local/Private Egress Guard (`kanban/ai_config/net_guard.py`):**
   - Hardens `is_private_lan_hostname` (rejecting invalid DNS labels, colon/bracket forms, and decimal/octal/hex integer IP encodings) and `is_local_base_url` (rejecting non-HTTP(S) schemes and userinfo).
   - Adds `enforce_local_private_egress`, which resolves hostnames via `resolve_and_pin(..., LOCAL_AND_PRIVATE_CIDRS)` and raises `EgressDeniedError(..., code="AIR_GAP_EGRESS_DENIED")` on public/metadata/invalid targets even for `.local`/`.internal` suffixes.
4. **Fail-Closed Air-Gap Resolution in `sticky_promo_ai` (`kanban/api/v1/sticky_promo_ai.py`):**
   - `_resolve_air_gap_mode` evaluates `resolve_air_gap_mode(app_settings)` (env `KB_AIR_GAP_MODE` / settings), `app.state.air_gap_mode`, and `WorkspaceSettings.air_gap_mode` fail-closed.
   - `_get_structurer_and_router` defaults `air_gap_mode: bool = True` and wraps/re-instantiates any `app.state.provider_router` that lacks `air_gap_mode=True` or has a mismatched `workspace_id` when air-gap is active.

---

## API Contract, Error Codes & Verification Evidence

- **Error Codes:** Preserves `EgressDenied` / `EgressDeniedError` (`AIR_GAP_EGRESS_DENIED`, `OLLAMA_CIDR_DENIED`), `AllProvidersUnavailable` (`NO_PROVIDER_IN_RESIDENCY_TIER`), and `StickyPromotePreviewResponse` fallback behavior when air-gapped.
- **Tests & Coverage (`docs/qa/KAN-810/unit-test-results.txt`):**
  - **286 passed in 20.35s** across `kanban/tests/api/test_sec_agent_001.py`, `kanban/tests/ai_config/`, `kanban/tests/stickies/`, and `agent/tests/` (including CLI validators).
  - Coverage (`TOTAL: 1836 stmts, 538 branches -> 96%`): `agent/providers/ollama.py` **96%**, `agent/providers/router.py` **96%**, `kanban/ai_config/net_guard.py` **99%**, `kanban/api/v1/sticky_promo_ai.py` **99%**, `kanban/tests/api/test_sec_agent_001.py` **95%**.
- **Static Gates (`docs/qa/KAN-810/build-check.txt`, all passed):** `ruff check`, `ruff format --check` (`3628 files`), `mypy` (`1543 source files`), `lint-imports` (`Contracts: 2 kept, 0 broken`), and `check_no_dashes`.

## Final Verdict

**APPROVED** - Commit `436f9e4a` closes all four `SEC-AGENT-001` air-gap and CIDR egress bypasses with fail-closed semantics and `96%-99%` coverage across all touched modules.
