## Turn-1 Primary Source Files

Inspect these primary non-`docs/qa/` files directly via `repo_read_file` on Turn 1:

| File | Exact HEAD Line Range | Role |
| :--- | :--- | :--- |
| `agent/providers/ollama.py` | `L76-L82, L127-L151, L170-L184, L217-L232` | Primary Source |
| `agent/providers/router.py` | `L7-L516` | Primary Source |
| `agent/tests/providers/test_ollama.py` | `L783-L804` | Test |
| `agent/tests/providers/test_router.py` | `L644-L650` | Test |
| `kanban/ai_config/net_guard.py` | `L7-L13, L25-L31, L141-L227, L326-L375` | Primary Source |
| `kanban/api/v1/sticky_promo_ai.py` | `L15-L21, L30-L36, L208-L256, L365-L377` | Primary Source |
| `kanban/tests/api/test_sec_agent_001.py` | `L1-L932` | Test |

---

# Verification Orientation for reality-checker - KAN-810 (SEC-AGENT-001)

## Summary of Hardening Changes
KAN-810 closes all four critical air-gap and CIDR egress bypass vectors in `SEC-AGENT-001` (`CWE-863`) additively while preserving authorized local/LAN Ollama, DNS-verified private OpenAI-compatible endpoints, `FixtureLLMProvider`, and offline `sticky_promo_ai` preview fallback:

1. **Ollama Literal-IP Auto-Whitelist Removal (`agent/providers/ollama.py`):**
   - Removed automatic appending of literal `base_url` IPs into `allowed_ollama_cidrs` inside `OllamaSettings.validate_settings`.
   - Extracted `_default_allowed_cidrs_for_url` for `populate_default_cidrs_and_num_ctx` so omitted `allowed_ollama_cidrs` auto-populates only for loopback or `is_local_or_private_ip(ip)` (never public or hard-denied IPs).
   - Rejected hard-denied metadata/link-local/multicast literal IPs directly in `validate_settings`.
   - Updated legacy stale assertions in `agent/tests/providers/test_ollama.py`.

2. **Router Tier-Spoofing Closure & Async Air-Gap DNS/CIDR Pinning (`agent/providers/router.py`):**
   - Updated `ProviderRouter._get_candidate_kind` to classify strictly via concrete provider runtime class (`GeminiProvider`, `OpenAIProvider`, `OllamaProvider`, exact `FixtureLLMProvider`), explicit non-empty `.kind`, or class name token precedence (`gemini`/`openai` checked before `ollama`/`fixture`), defaulting to `"unknown"` and never trusting `candidate.residency_tier`.
   - Added `_enforce_air_gap_egress` and `_get_air_gap_eligible_candidates` across all async dispatch methods (`stream_complete`, `generate_structured`, `probe_tool_call`, `embed_batch`, `health_probe`) so non-fixture providers verify resolved DNS IPs against `LOCAL_AND_PRIVATE_CIDRS` before transport when `air_gap_mode is not False`.
   - Updated stale mock assertion in `agent/tests/providers/test_router.py`.

3. **Syntactic Hostname Spoofing Defense & Local-Private Pinning (`kanban/ai_config/net_guard.py`):**
   - Hardened `is_private_lan_hostname` and `is_local_base_url` against integer/hex/octal IP tokens (`134744072`, `0x08080808`, `0o17700000001`), IPv6 colons, trailing/empty DNS labels, >253-char hostnames, non-HTTP(S) schemes, and userinfo smuggling.
   - Added async `enforce_local_private_egress` verifying URL syntax and pinning every DNS-resolved IP against `LOCAL_AND_PRIVATE_CIDRS` (`AIR_GAP_EGRESS_DENIED`).

4. **Fail-Closed Air-Gap Resolution in Sticky Promotion Preview (`kanban/api/v1/sticky_promo_ai.py`):**
   - Added async `_resolve_air_gap_mode` combining `resolve_air_gap_mode(app.state.settings)` (`KB_AIR_GAP_MODE`/`KANBAN_AIR_GAP_MODE` + settings), `app.state.air_gap_mode`, and `WorkspaceSettings.air_gap_mode`, failing closed (`True`) when policy is unspecified.
   - Updated `_get_structurer_and_router` to re-scope shared `ProviderRouter` or custom mock router wrappers when `air_gap_mode` is active or `workspace_id` differs, triggering deterministic offline preview fallback with 0 cloud transport calls.

## Observed Evidence & Metrics
- **Unit & Regression Tests (`docs/qa/KAN-810/unit-test-results.txt`):** `286 passed in 20.35s` under `pytest -W error` (0 warnings) across `kanban/tests/api/test_sec_agent_001.py`, `kanban/tests/ai_config/{test_net_guard,test_service}.py`, `kanban/tests/stickies/test_sticky_promo_ai_api.py`, `agent/tests/providers/*`, `agent/tests/sparkle/test_ollama_and_timeouts.py`, `agent/tests/harnesses/test_hydrogen_parity_harness.py`, `agent/tests/test_sparkle_pipeline.py`, and `agent/tests/cli/{test_validate_sticky_promo,test_validate_tool_call}.py`.
- **Statement + Branch Coverage:**
  - `agent/providers/ollama.py`: `96%`
  - `agent/providers/router.py`: `96%`
  - `kanban/ai_config/net_guard.py`: `99%`
  - `kanban/api/v1/sticky_promo_ai.py`: `99%`
  - `kanban/tests/api/test_sec_agent_001.py`: `95%`
  - Combined Total: `96%`
- **Static Gates (`docs/qa/KAN-810/build-check.txt`):** `ruff check .` (0 errors), `ruff format --check .` (3628 files formatted), `mypy` (1543 source files, 0 issues), `lint-imports` (2 kept, 0 broken), and `python -m scripts.check_no_dashes --all` all exited `0`.
- **Visual Browser Screenshots:** `N/A - Non-UI Ticket (zero frontend component/style changes)`.
