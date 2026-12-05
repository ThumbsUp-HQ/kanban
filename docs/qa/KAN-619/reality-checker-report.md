# Integration Agent Reality-Based Report

## Reality Check Validation
- Verified hardware-aware `ModelContextProfile` and `resolve_context_profile` (`300s` TTL cache per `(base_url, model)`) in `agent/providers/{base,ollama,openai_provider,gemini}.py` backed by `kanban/ai_config/model_capabilities.py`.
- Verified `OllamaSettings.api_key` Bearer proxy forwarding, `num_ctx: None` (`auto`) default, `max_context_tokens`, widened `[2048, 2_097_152]` bounds, `<24 GiB` `4,096` floor rescue to `32,768`, cold >128k ceiling at `131,072`, and automatic HTTP 500 OOM step-down `(131072 -> 65536 -> 32768 -> 16384)` with working ceiling cache.
- Verified Open WebUI 3-URL normalization, HTML `200 OK` fallback to `/api/v1/models`, `openwebui_ollama` `extra_body.options.num_ctx` scoping, and strict zero-`options.num_ctx` enforcement on vLLM, LM Studio, llama.cpp, LiteLLM, Cloud OpenAI, and Gemini.
- Verified `TaskRequirements` exclusion gate (`EMBEDDING_MODEL`, `NO_TOOL_SUPPORT`, `CONTEXT_BELOW_MIN_16K`, `OUTPUT_BELOW_MIN_4K`), runtime fail-fast `ProviderPolicyError(code="MODEL_INELIGIBLE_FOR_TASK")`, `compute_context_budgets` scaled outputs (`4096`/`8192`/`16384`), and lazy `78%` watermark preservation in `agent/harnesses/{context_compressor,in_app_sdk}.py`.
- Verified Admin AI Studio segmented `Auto` vs `Cap Smaller` radiogroup, hardware preset chips, live `role="status"` pill, `role="note"` excluded-models `<Callout variant="tip" compact>`, `Context: Auto` / `Context Cap: <Nk>` card badges, zero inline styles, and `62px` coarse-pointer mobile tap targets.

## Complete System Evidence
- `docs/qa/KAN-619/api-specialist-review.md`: Native `backend-architect` API Specialist Gate review (`Verdict: APPROVED`) covering `model_capabilities.py`, provider adapters, OpenWebUI proxy isolation, SSRF pinning, task exclusions, and `78%` lazy watermark wiring.
- `docs/qa/KAN-619/ui-specialist-review.md`: Native `ui-designer` UI Specialist Gate review (`Verdict: APPROVED`) certifying desktop light/dark (`1440x900`), tablet (`768x1024`), and mobile (`390x844`) Playwright screenshots, WCAG AA contrast, `44px` tap targets, and strict CSP compliance.
- `docs/qa/KAN-619/context-scaling-proof.txt`: Live deterministic execution trace proving warm 128k zero-reload, 4k VRAM rescue, HTTP 500 OOM step-down ladder, OpenWebUI `403` tolerance + `wire_options=[{'num_ctx': 32768}]`, vLLM zero-`num_ctx` isolation, exclusion reason codes, and 128k vs 16k lazy 78% watermark compression.
- `docs/qa/KAN-619/build-check.txt`: Full `make check` (`ruff check`, `ruff format --check`, `mypy`, `lint-imports`, `check_no_dashes --all`, `check-migrations --static-only`), `tsc -b --noEmit`, and `eslint src/features/admin-ai --max-warnings 0` passing with exit code 0.
- `docs/qa/KAN-619/unit-test-results.txt`: 1,046 Python unit and integration tests passing (`96%` coverage on `agent/harnesses/context_compressor.py`, `97%` coverage on `kanban/ai_config/model_capabilities.py`, `97%` combined) plus 144 `@kanban/web` Vitest tests (`5/5` files) passing.
- `docs/qa/KAN-619/contract-sample.json`: Canonical `ProviderProbeResult`, `ContextBudgetPlan`, and OOM step-down ladder schema sample.
- `docs/qa/KAN-619/screenshots/`: Six zero-mock Playwright screenshots (`01-ai-studio-cards-desktop-light.png`, `02a-ai-drawer-probe-callout-desktop-light.png`, `02-ai-drawer-auto-probe-desktop-light.png`, `03-ai-drawer-cap-smaller-desktop-dark.png`, `04-ai-drawer-cap-smaller-tablet.png`, `05-ai-drawer-cap-smaller-mobile.png`) captured against live local FastAPI + compiled Vite SPA + local PostgreSQL.

## Integration Testing Results
- End-to-end Playwright browser run against real FastAPI + Vite + PostgreSQL confirmed live `Context: Auto` and `Context Cap: 32k` provider cards, real `/api/v1/workspaces/current/ai-providers/probe` execution against loopback Open WebUI, disabled `128k` chip above `64k` server limit, zero console/page/5xx errors, and `62px` mobile tap targets.
- Real PostgreSQL RLS harness (`agent/tests/gates/test_gate_runner_rls_session.py`) and `InAppSdkHarness` tests passed with 0 failures.

## Comprehensive Issue Assessment
- Zero DB schema migrations required (`ai_provider_configs.settings_json` JSONB).
- Security invariants preserved: loopback/CIDR pinning, Bearer secret scrubbing, strict CSP with zero inline styles and zero raw hexes in `aiStudio.css`, and `import-linter` unidirectional layers `agent -> mcp -> kanban -> database` unbroken.
- Plain ASCII hyphens only verified via `uv run python -m scripts.check_no_dashes --all` (`exit 0`).

## Realistic Quality Certification
- Verdict: READY
- Grade: A

## Deployment Readiness Assessment
- READY for `backend-architect` / `ui-designer` specialist certification, Dual-Gate `reality-checker` signoff, and merge to `main`.
