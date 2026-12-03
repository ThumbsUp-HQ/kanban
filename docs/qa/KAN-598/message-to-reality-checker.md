# KAN-598 Forensic Verification Handoff (`message-to-reality-checker.md`)

**Ticket:** `KAN-598` - Fair Generic Feature Comparison + Skeptic FAQ, Zero-Telemetry Privacy Pledge & Realistic Inline Autocomplete Timeouts
**Branch:** `feat/KAN-598-privacy-comparison-sparkle`
**Screenshots:** `N/A - Non-UI Ticket` (documentation, backend Ollama/Sparkle pipeline, and frontend Sparkle client timeout budgets only; zero UI layout/styling changes).

## Implemented Scope

1. **Zero-Telemetry Privacy Pledge (`README.md`, `deploy/dockerhub/README.md`)**
   - Added prominent **Privacy & Data Collection** callout immediately under the hero/value proposition in both `README.md` and `deploy/dockerhub/README.md`.
   - Includes verbatim string: `We request your permission to collect the following data: nothing.`
   - Includes 1-sentence explanation of zero remote analytics, zero usage telemetry, and zero phone-home requests enforced by strict CSP (`connect-src 'self' wss:`).
   - Verified `deploy/dockerhub/README.md` obeys byte cap, absolute HTTPS links, zero `curl`, and zero Mermaid (`scripts/tests/test_sync_dockerhub_readme.py`: 11/11 passed).

2. **Fair Generic Feature Comparison, Skeptic's FAQ & Wiki Parity (`docs/FEATURE_COMPARISON.md`, `README.md`, `kanban/web/src/features/docs-center/wikiManifest.ts`, `kanban/tests/test_feature_comparison_parity.py`)**
   - Replaced insider jargon (`Cursor Sparkle FIM (<120ms)` -> `Inline Editor AI Autocomplete`, plus plain generic industry terms for `Universal Object Graph`, `AAL2 Step-Up`, `LOD Tiers`, and `Zero-Shell Pipe Harnesses`).
   - Audited all 50 matrix rows and `README.md` summary matrix across Jira Cloud, Linear, Plane, GitHub Projects + Issues, Vibe Kanban, OpenAI Symphony, Businessmap, and Codebeamer for fair accuracy (including Rovo/Copilot/Linear/Plane AI prompt/chat/IDE support and clarifying `<20ms` server RLS context retrieval vs provider-dependent LLM generation).
   - Added **Skeptic's FAQ & Methodology Notes** directly below Section 5 (above Section 6 intentional non-goals).
   - Regenerated `kanban/web/src/features/docs-center/wikiManifest.ts` via `scripts/sync_wiki_bundle.py` with 100% parity against `Feature-Comparison.md`.
   - Updated `kanban/tests/test_feature_comparison_parity.py` to support worktree-local `thumbs-up-kanban.wiki` fallback and enforce the new `Inline Editor AI Autocomplete`, `Skeptic's FAQ & Methodology Notes`, and verbatim privacy pledge assertions.

3. **Ollama `stream_complete()` & Provider-Aware Autocomplete Timeouts (`agent/providers/ollama.py`, `agent/sparkle/pipeline.py`, `kanban/web/src/editor/sparkle/sparkleClient.ts`, `kanban/web/src/editor/sparkle/SparkleCompletionPlugin.ts`, `kanban/web/src/editor/sparkle/index.ts`)**
   - `OllamaProvider.stream_complete()` now passes `"think": False` (with HTTP 400 fallback retry if rejected by older Ollama servers), bounded `options.num_ctx` (`min(settings.num_ctx, 4096)`), and `options.num_predict`.
   - `agent/sparkle/pipeline.py` now resolves provider-aware defaults via `resolve_sparkle_timeouts()` (`1500ms` cloud default, `3000ms` local `ollama` default, `115ms`/`0.130s` deterministic `fixture` default) while preserving explicit `ttft_deadline_ms` and `pipeline_timeout_s` fast-timeout override hooks (exercised in `agent/tests/sparkle/test_latency_budget.py`) and env var overrides (`KANBAN_SPARKLE_CLOUD_TIMEOUT_MS`, `KANBAN_SPARKLE_OLLAMA_TIMEOUT_MS`). Also added `_resolve_sparkle_model()` so real providers receive an allowlisted model ID instead of `residency_tier`.
   - `kanban/web/src/editor/sparkle/sparkleClient.ts` (and `SparkleCompletionPlugin.ts`) updated from `200ms` to `resolveSparkleTimeoutMs()` (`1500ms` cloud, `3000ms` local `ollama`/default, preserving explicit `timeoutMs` overrides).

## Important `.wiki` Handoff Note for `merge-ci`

- `thumbs-up-kanban.wiki/` is `.gitignore`d in the main repository and lives on disk at `/home/adamoutler/kanban/thumbs-up-kanban.wiki` as an independent git repository outside this isolated `share` worktree.
- Because `b-kan-598` did not mutate `/home/adamoutler/kanban/thumbs-up-kanban.wiki` directly during parallel swarm execution, `docs/qa/KAN-598/wiki-Feature-Comparison.md` and `docs/qa/KAN-598/wiki-diff.patch` are included in this proof packet.
- During `merge-ci` landing on `main`, apply `docs/qa/KAN-598/wiki-diff.patch` (or copy `docs/qa/KAN-598/wiki-Feature-Comparison.md` to `/home/adamoutler/kanban/thumbs-up-kanban.wiki/Feature-Comparison.md`) so `kanban/tests/docs/test_check_docs_taxonomy.py::TestAuditIntegrationAndCLI::test_feature_comparison_matrix_sync_and_gfm_columns` and `test_feature_comparison_parity.py` pass against the host wiki repo.

## Proof Files & Verification Summary

- `docs/qa/KAN-598/git-diff.patch` - Full diff against `main`
- `docs/qa/KAN-598/unit-test-results.txt` - Pytest (`47 + 136 + 34 = 217 passed`) + branch coverage (`agent/sparkle/pipeline.py` `95%`, `agent/providers/ollama.py` `100%` on touched `stream_complete()` / `86%` whole-file) and Vitest (`7 files, 110 tests passed`, `src/editor/sparkle/` `99.29%` Stmts / `96.05%` Branch / `100%` Funcs / `100%` Lines, `sparkleClient.ts` `100%` Stmts / `97.87%` Branch / `100%` Lines)
- `docs/qa/KAN-598/build-check.txt` - `ruff check .`, `ruff format --check .`, `mypy --strict agent kanban` (885 files), `lint-imports` (2/2 contracts), `check_no_dashes --all`, `pnpm typecheck`, `pnpm lint` (0 warnings), and `pnpm build` all exited `0`
- `docs/qa/KAN-598/doc-audit.txt` - Wiki bundle sync, zero-dash checks, parity tests (27/27 passed), and taxonomy checks (22/22 non-host-wiki checks passed)
- `docs/qa/KAN-598/cli-validation.txt` - `uv run kanban-agent validate-sparkle` positive runs against seeded `kanban_demo`
- `docs/qa/KAN-598/wiki-Feature-Comparison.md` & `docs/qa/KAN-598/wiki-diff.patch` - Exact `.wiki` update for `merge-ci`
