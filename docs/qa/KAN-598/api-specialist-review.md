# Backend / API Specialist Audit - KAN-598

- **Ticket:** `KAN-598` (`[KB-DOCS-FAIR-COMPARISON-PRIVACY-SPARKLE] Fair Generic Feature Comparison + Skeptic FAQ, Zero-Telemetry Privacy Pledge & Realistic Inline Autocomplete Timeouts`)
- **Workspace:** `/home/adamoutler/kanban`
- **Merge Commit Audited:** `6afed49cdd7f800bd7b5dd6ba58a81c58f12f38c` (verified on current `main`)
- **Specialist Role:** `backend-architect`

## 1. Scope & Evidence Audited on Disk

1. QA Proof Packet in `/home/adamoutler/kanban/docs/qa/KAN-598/`:
   - `docs/qa/KAN-598/git-diff.patch`
   - `docs/qa/KAN-598/unit-test-results.txt` - Pytest: `47 + 136 + 34 = 217 passed` (`agent/sparkle/pipeline.py` 95% branch coverage, `agent/providers/ollama.py` 100% on touched `stream_complete()` / 86% whole-file); Vitest: `7 files, 110 passed` (`src/editor/sparkle/` 99.29% Stmts / 96.05% Branch / 100% Lines; `sparkleClient.ts` 100% Stmts / 97.87% Branch / 100% Lines).
   - `docs/qa/KAN-598/doc-audit.txt` - `check_no_dashes`, `sync_wiki_bundle` (`wikiManifest.ts` 100% in sync), parity & Docker Hub README suites (`27 passed`), and docs taxonomy suite (`22 passed`).
   - `docs/qa/KAN-598/cli-validation.txt` - `uv run kanban-agent validate-sparkle --provider fixture` verified across `sparkle_cli_pkce_ldap.yaml` and `sparkle_fim_ok.yaml` (`Valid: true`, `Status: ok`, `Breaker: CLOSED`).
   - `docs/qa/KAN-598/build-check.txt` - `ruff check`, `ruff format --check`, `mypy --strict agent kanban` (885 files, 0 issues), `lint-imports` (2/2 contracts kept), `check_no_dashes --all`, `pnpm typecheck`, `pnpm lint` (`--max-warnings 0`), and `pnpm build` all pass cleanly.
   - `docs/qa/KAN-598/message-to-reality-checker.md`
2. Runtime, Client, and Documentation Targets:
   - `agent/providers/ollama.py`
   - `agent/sparkle/pipeline.py`
   - `kanban/web/src/editor/sparkle/sparkleClient.ts` and `SparkleCompletionPlugin.ts`
   - `README.md`, `deploy/dockerhub/README.md`, `docs/FEATURE_COMPARISON.md`, and `thumbs-up-kanban.wiki/Feature-Comparison.md`
   - `agent/tests/sparkle/test_ollama_and_timeouts.py`, `agent/tests/sparkle/test_latency_budget.py`, `kanban/web/src/editor/sparkle/__tests__/sparkleClient.test.ts`, and `kanban/tests/test_feature_comparison_parity.py`

## 2. Backend, Provider, and Client Contract Audit

### 2.1 `OllamaProvider.stream_complete()` Hardening (`agent/providers/ollama.py`)
- **Reasoning-Token Suppression & Graceful Fallback:** `stream_complete()` explicitly sends `"think": False` so hybrid reasoning models on Ollama emit inline FIM tokens immediately instead of stalling TTFT inside hidden chain-of-thought blocks. If an older Ollama daemon or non-thinking model returns HTTP `400` when `"think"` is present, the stream drains `response.aread()`, strips `"think"`, and retries once; persistent `400` responses still fail closed via `_handle_error_response` (`ProviderHTTPError`).
- **Bounded KV-Cache Context & Output Caps:** `options.num_ctx` is capped via `min(self._settings.num_ctx, _STREAM_COMPLETE_MAX_NUM_CTX)` (`4096`), avoiding unnecessary 64k KV-cache allocation during short inline completions while respecting smaller configured `num_ctx` values (e.g., `2048`). `options.num_predict` is bounded via `min(raw_num_predict, bounded_num_ctx)` (`48` tokens from Sparkle, `256` default when `max_output_tokens is None`).
- **Security Invariants Preserved:** DNS-pinned CIDR SSRF protection (`_resolve_target("/api/generate")`), `_verify_model_allowed`, `_MAX_LINE_BYTES` (64 KiB), `_MAX_STREAM_BYTES` (8 MiB), `follow_redirects=False`, and first-chunk `ttft_deadline_ms` enforcement remain intact.

### 2.2 Sparkle Pipeline Provider-Aware Budgets & Model Resolution (`agent/sparkle/pipeline.py`)
- **Realistic Provider Budgets:** `resolve_sparkle_timeouts()` classifies the primary `ProviderRouter` candidate and assigns:
  - Cloud providers (`openai`, `gemini`, default): `1,500ms` TTFT / `1.75s` pipeline (`DEFAULT_CLOUD_TIMEOUT_MS = 1500`, overridable via validated `KANBAN_SPARKLE_CLOUD_TIMEOUT_MS` within `50..60,000ms`).
  - Local `ollama` / `local` providers: `3,000ms` TTFT / `3.25s` pipeline (`DEFAULT_OLLAMA_TIMEOUT_MS = 3000`, overridable via validated `KANBAN_SPARKLE_OLLAMA_TIMEOUT_MS` within `50..60,000ms`).
  - Deterministic `fixture` providers: `115ms` TTFT / `0.130s` pipeline (`DEFAULT_FIXTURE_TIMEOUT_MS = 115`, `DEFAULT_FIXTURE_PIPELINE_TIMEOUT_SECONDS = 0.130`).
- **Test Override Hooks Preserved:** `run_sparkle_pipeline(..., ttft_deadline_ms=..., pipeline_timeout_s=...)` honors explicit overrides and applies `_FAST_TAIL_MARGIN_S` (`15ms`) when only a sub-250ms `ttft_deadline_ms` is passed, keeping both `test_case_10_latency_budget_200_iterations` (`p95 < 150ms`) and fast-timeout unit tests deterministic.
- **Allowlisted Model Resolution:** `_resolve_sparkle_model(router)` extracts `model_allowlist[0]` from the primary candidate's `_settings` before falling back to `router.residency_tier`, fixing a latent mismatch where passing `residency_tier` as `req.model` would trigger `MODEL_NOT_ALLOWED` on live providers.
- **Scrub-First, RLS, and Budget Invariants:** Outbound secret scrubbing still executes before any embedding, DB, or LLM call; `retrieve_context` retains its `18ms` `READ ONLY` `app_rls_reader` statement timeout; and `BudgetEnforcer` reservations are released on timeout/unavailable/empty outcomes and settled on `ok`.

### 2.3 Frontend SSE Client Timeout Alignment (`kanban/web/src/editor/sparkle/sparkleClient.ts`)
- `resolveSparkleTimeoutMs()` aligns browser `AbortController` budgets with backend defaults: `1,500ms` for cloud `providerKind` (`openai`, `gemini`, `cloud`), `3,000ms` for `ollama`/`local` or unspecified `providerKind` (preventing premature client cancellation of local inference), and exact passthrough for finite positive `timeoutMs` overrides.
- Same-origin credentials, `X-CSRF-Token` propagation, `8,192`-byte response stream cap, and strict SSE event allowlisting (`completion` / `done`) remain intact. Local achievement events in `telemetryClient.ts` post exclusively to same-origin `/api/v1/telemetry/metrics`.

## 3. Zero-Telemetry Privacy Pledge, Fair Feature Comparison & Parity Audit

- **Zero-Telemetry Privacy Pledge & CSP Verification:** Both `README.md` and `deploy/dockerhub/README.md` place the `Privacy & Data Collection` callout directly below the hero summary with the exact required sentence (`We request your permission to collect the following data: nothing.`) and accurate CSP enforcement explanation (`connect-src 'self' wss:`, verified against `CSP_POLICY` in `kanban/security/headers.py`).
- **Fair Generic Terminology & Skeptic's FAQ:** `docs/FEATURE_COMPARISON.md` and `README.md` replace insider shorthand (`Cursor Sparkle FIM (<120ms)` -> `Inline Editor AI Autocomplete`, plain-language context for `FORCE RLS`, `AAL2`, `LOD`, `UOG`, and stdin-pipe CLI runners), credit competitor AI features fairly (Atlassian Rovo, Plane AI, Linear AI, GitHub Copilot), separate `<20ms` server-side `app_rls_reader` retrieval from provider-dependent `1,500ms`/`3,000ms` LLM generation, and include `## Skeptic's FAQ & Methodology Notes` immediately between Section 5 and Section 6.
- **Wiki, Manifest & Post-Merge Cleanliness:** On disk after merge, `docs/FEATURE_COMPARISON.md` and `thumbs-up-kanban.wiki/Feature-Comparison.md` are 100% line-for-line identical, `wikiManifest.ts` is synchronized, Docker Hub README constraints pass (`11/11`), and `AGENTS.md` / `.agents/skills/` on `main` retain all current Dual-Gate rules untouched.

Verdict: APPROVED
