## Turn-1 Primary Source Files

Inspect these primary non-`docs/qa/` files directly via `repo_read_file` on Turn 1:

| File | Exact HEAD Line Range | Role |
| :--- | :--- | :--- |
| `kanban/ai_config/service.py` | `L75-L1570` | Primary Source |
| `kanban/api/v1/admin/ai_providers.py` | `L108-L1394` | Primary Source |
| `kanban/tests/api/test_sec_agent_009.py` | `L1-L860` | Test |

---

# Forensic Verification Orientation for KAN-723 (SEC-AGENT-009)

## Vulnerability Summary (CWE-200)
Updating `base_url` on a saved `AIProviderConfig` via `PATCH` in `kanban/ai_config/service.py` (`AIProviderConfigService.update_config`) did not clear `wrapped_api_key`, `api_key_nonce`, `wrapped_dek`, or `dek_kid`. An admin could redirect `base_url` to an external server and probe the saved config to receive the plaintext key out-of-band; additionally, non-200 HTTP probe responses in `_probe_ollama_models`, `_probe_openai_models`, and `probe_provider` returned unscrubbed `resp.text[:200]`.

## Additive Hardening Applied
1. **`kanban/ai_config/service.py`:**
   - Added `_default_base_url(provider_kind)` and `_base_url_origin(provider_kind, base_url)` normalizing `(scheme, host, port)` (handling blank/null defaults, IPv6 normalization, and trailing FQDN dots).
   - Updated `AIProviderConfigService.update_config` so any `base_url` origin change automatically clears `wrapped_api_key`, `api_key_nonce`, `wrapped_dek`, and `dek_kid` to `None` unless a replacement `api_key` is explicitly re-supplied in the same update.
   - Added defense-in-depth inside `AIProviderConfigService.probe_provider`: verifies `_base_url_origin` of the saved `ai_provider_configs` row against the resolved probe origin before calling `unwrap_api_key(config_id)`, returning fail-closed `PROBE_ORIGIN_MISMATCH` without unwrapping on mismatch.
   - Added `_scrub_probe_text` and `_scrub_probe_snippet` (running `scrub_text` and redacting raw and percent-encoded `active_key` with `"[REDACTED:API_KEY]"` before 200-char slicing) across `_probe_ollama_models`, `_probe_openai_models`, Gemini non-200 responses, Vertex fallback debug logs, and `ConnectError` / `TimeoutException` / `Exception` handlers.
2. **`kanban/api/v1/admin/ai_providers.py`:**
   - Extracted shared helpers `_execute_provider_update` and `_execute_saved_provider_probe` across both the `/admin/ai/providers` and `/workspaces/{workspace}/ai-providers` routers so origin-change key clearing is accurately recorded in `AI_PROVIDER_CONFIG_UPDATED` (`"api_key_cleared": True` when cleared by URL change) and saved-provider probes behave uniformly.

## Verification Artifacts
- `kanban/tests/api/test_sec_agent_009.py` (6 test functions, `99%` cov): Positive same-origin & rotated-key+URL parity, Negative `SEC-AGENT-009` CWE-200 exploit closure across both workspace & global admin PATCH/probe endpoints + direct `probe_provider` origin mismatch + Ollama/OpenAI/Gemini error-body & exception scrubbing, Air-gap Ollama & workspace-router parity, and SSRF/Air-gap rollback preservation + 200-char boundary & concurrency limits.
- `docs/qa/KAN-723/unit-test-results.txt`: Standalone `6/6` passed in `3.86s`, `kanban-agent validate-tool-call --help` CLI smoke check, `77/77` passed in `9.01s` across `agent/tests/` runtime & fixture non-regression suites, and `66/66` passed in `31.13s` across `kanban/tests/api/test_sec_agent_009.py`, `kanban/tests/ai_config/`, `test_ai_providers_api.py`, `test_sec_agent_001.py`, and `test_ai_provider_kek_enforcement.py` (`97%` cov on `kanban/ai_config/service.py`, `98%` cov on `kanban/api/v1/admin/ai_providers.py`, `99%` cov on `kanban/tests/api/test_sec_agent_009.py`, `98%` combined, all `-q -W error` with 0 warnings). Note: `test_workspace_project_ai_agents.py` has 2 pre-existing `b1f30469` failures (`InsufficientPrivilegeError: permission denied for function ai_provider_secret` from `p6_43` / `KAN-786`, tracked separately on `main`).
- `docs/qa/KAN-723/build-check.txt`: All 5 static gates (`ruff check .`, `ruff format --check .`, `mypy`, `lint-imports`, `python -m scripts.check_no_dashes --all`) passed with exit code 0.
- `docs/qa/KAN-723/contract-sample.json`: Authorized same-origin PATCH, key-clearing cross-origin PATCH, fail-closed `PROBE_ORIGIN_MISMATCH`, and `422 INVALID_BASE_URL` SSRF rejection samples.
- Visual screenshots: `N/A - Non-UI Ticket (zero frontend component/style changes)`. API and UI specialist reviews are archived in `docs/qa/KAN-723/api-specialist-review.md` and `docs/qa/KAN-723/ui-specialist-review.md`.
