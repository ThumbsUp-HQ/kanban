# Verification Packet: KAN-629 - Verdict Grade/Citations Enforcement, Multi-Turn Vision Retention, Loop Circuit Breaker & URL Scrubber

## Summary of Changes
1. **`StrictRcVerdictSchema`, `grade=None` Bypass Closure & `cited_files` Preservation (`agent/harnesses/in_app_sdk.py`, `agent/gates/worker.py`):** Added `StrictRcVerdictSchema` (requiring `grade` and `cited_files` in Ollama/Gemini/OpenAI JSON Schema for `is_rc_agent=True` while preserving `StrictVerdictSchema` / `kb-transition-verdict-v1.json` compatibility), wired `require_passing_grade=is_rc_agent` to all 3 `InAppSdkHarness` verdict paths + `_enforce_rc_passing_grade` in `GateWorker.handle_dispatch`, and merged `pre_final` `cited_files` into final verdict bytes.
2. **Multi-Turn Screenshot Retention Under Watermark (`in_app_sdk.py`, `context_compressor.py`):** Passed `always_evict_prior_images=False, keep_recent_image_turns=4` so multi-turn UI screenshots survive intact into `FINAL VERDICT TURN` under `watermark_tokens` and `max_images_per_turn`.
3. **Duplicate-Tool-Call Loop Circuit Breaker & Honest Prompt Gating (`in_app_sdk.py`):** Short-circuits uncompressed prior-turn duplicate reads (`duplicate_call_short_circuit`) without blocking retries after compression or transient `turn_output_budget_reached`, breaks to `FINAL VERDICT TURN` (`loop_circuit_breaker_tripped = True`) after 2 consecutive all-duplicate turns, clarifies `HARDENED_GATE_PREAMBLE`, and gates MCP read-tool claims on `mcp_toolkit.is_configured`.
4. **Zero-Bypass Backtick & Unmatched-Closer Safe `_RE_SIGNED_URL_SECRET` (`kanban/security/scrubber.py`):** Excludes `` ` ``, `<`, `>` in `_RE_SIGNED_URL_SECRET` and peels only unmatched trailing `)` / `]` and trailing `.,;:` in `_replace_signed_url_secret`.

## Verification Evidence
- **Unit Tests & Coverage (`docs/qa/KAN-629/unit-test-results.txt`):** Full harness, gate, workflow, and scrubber suites pass (`0` failures) with **`>=96%` coverage on every target module** (`in_app_sdk.py` `98%`, `context_compressor.py` `96%`, `worker.py` `97%`, `scrubber.py` `99%`).
- **Lint, Format, Mypy, Layer Contracts, Dash Hygiene & Migrations (`docs/qa/KAN-629/build-or-typecheck.txt`):** `make check` exited `0` (`ruff`, `mypy`, `lint-imports`, `check_no_dashes --all`, `check-migrations --static-only`).
- **Visual Proof:** `N/A - Non-UI Ticket` (confirmed in `docs/qa/KAN-629/ui-specialist-review.md`).
- **Specialist Approvals:** Unconditional `APPROVED` in both `docs/qa/KAN-629/api-specialist-review.md` and `docs/qa/KAN-629/ui-specialist-review.md`.
