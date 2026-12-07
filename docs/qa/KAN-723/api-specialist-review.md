# API Specialist Review - KAN-723 (SEC-AGENT-009)

- **Reviewer:** Backend Architect (API Specialist Gate)
- **Ticket:** `KAN-723` (`[SEC-AGENT-009][HIGH] Write-Only Stored AI Provider API Key Exfiltration via PATCH base_url Plus Saved-Provider Probe and Unscrubbed Error Bodies`)
- **Commit Reviewed:** `e0efb1f0` (`main`)
- **Verdict:** **APPROVED**

## Scope & Files Audited
- [kanban/ai_config/service.py](file:///home/adamoutler/kanban/kanban/ai_config/service.py)
- [kanban/api/v1/admin/ai_providers.py](file:///home/adamoutler/kanban/kanban/api/v1/admin/ai_providers.py)
- [docs/qa/KAN-723/git-diff.patch](file:///home/adamoutler/kanban/docs/qa/KAN-723/git-diff.patch)
- [docs/qa/KAN-723/unit-test-results.txt](file:///home/adamoutler/kanban/docs/qa/KAN-723/unit-test-results.txt)
- [docs/qa/KAN-723/build-check.txt](file:///home/adamoutler/kanban/docs/qa/KAN-723/build-check.txt)

## Architecture & Security Evaluation

1. **Origin-Bound Write-Only Key Custody (`update_config` & `probe_provider`):**
   - `kanban/ai_config/service.py` adds `_default_base_url()` and RFC-6454 `_base_url_origin(provider_kind, base_url)` normalizing scheme, host/IP, and default port.
   - In `AIProviderConfigService.update_config()`, any `PATCH` that changes the canonical `base_url` origin without supplying a replacement `api_key` automatically clears `wrapped_api_key`, `api_key_nonce`, `wrapped_dek`, and `dek_kid` (while same-origin path tweaks keep the stored key intact).
   - As defense-in-depth, `probe_provider()` compares the persisted config's canonical origin against the probed `resolved_base_url` origin before calling `unwrap_api_key(config_id)`, returning `ok=False, error_code="PROBE_ORIGIN_MISMATCH"` on any mismatch.

2. **Bounded Secret-Scrubbed Upstream Error Snippets:**
   - Adds `_scrub_probe_text()` and `_scrub_probe_snippet()` (bounding raw input scan to `4096` chars and output to `200` chars), applying `scrub_text()` plus explicit redaction of both raw and URL-encoded `active_key` (`[REDACTED:API_KEY]`) across Ollama, OpenAI, Gemini, Vertex fallback, and all network exception handlers.

3. **Admin Router Consolidation & Activity Audit (`kanban/api/v1/admin/ai_providers.py`):**
   - Consolidates update and saved-probe handling in `_execute_provider_update()` and `_execute_saved_provider_probe()`, accurately auditing `api_key_cleared` in `AI_PROVIDER_CONFIG_UPDATED` events when an origin change clears the stored key.

## Verification & Quality Gates
- **Standalone Security Suite (`test_sec_agent_009.py`):** `6 passed in 3.86s`
- **Agent Runtime & Fixture Non-Regression (`agent/tests/`):** `77 passed in 9.01s` (plus `kanban-agent validate-tool-call` CLI smoke check)
- **AI Config & Provider API Suite:** `66 passed in 31.13s`
- **Coverage:** `kanban/ai_config/service.py` **97%**, `kanban/api/v1/admin/ai_providers.py` **98%**, `test_sec_agent_009.py` **99%** (combined **98%**).
- **Static Gates (`build-check.txt`):** `ruff check .`, `ruff format --check .` (`3968` files), `mypy` (`1635` files), `lint-imports` (`2 kept, 0 broken`), `check_no_dashes --all` - all clean with exit code `0`.
