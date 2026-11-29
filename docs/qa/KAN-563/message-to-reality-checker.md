# Verification Proof Packet - KAN-563 (`[KB-WIKI-GATE-WIRING-DOCS]`)

## Summary of Changes
Implemented the Ollama `num_ctx` field in `AiProviderEditorDrawer.tsx`, updated the 5 target chapters in `thumbs-up-kanban.wiki`, synchronized the in-app Docs Center manifest (`wikiManifest.ts`) and `/llms.txt` (`kanban/ops/llms_txt.py`), and verified everything with unit tests, static checks, and Playwright screenshots on branch `feat/kan-563`.

1. **Ollama `num_ctx` Field (`kanban/web/src/features/admin-ai/AiProviderEditorDrawer.tsx` & `AiProviderEditorDrawer.test.tsx`):**
   - Rendered `Context Window (num_ctx)` (`provider-num-ctx-input`, `provider-num-ctx-help`) ONLY when `providerKind === 'ollama'` inside `<AdvancedSection title="Advanced Settings" testId="advanced-settings-details">` -> `.kb-model-params-grid` as the 4th grid item right after `Max Tokens`, leaving all JSX outside `Advanced Settings` untouched.
   - Initialized `initialNumCtx = typeof provider?.settings.num_ctx === 'number' ? provider.settings.num_ctx : 65536`, tracked raw `numCtx` string state (zero mid-keystroke snapping) + `numCtxModified`, and included `providerKind === 'ollama' && numCtxModified` in `isDirty`.
   - Emitted `s.num_ctx = parsedNumCtx` in `computeSettings` ONLY when `providerKind === 'ollama' && (numCtxModified || (baseSettings && 'num_ctx' in baseSettings))`, ensuring `openai` and `gemini` payloads never emit `num_ctx` (`AiStudioPage.test.tsx` unaffected).
   - Enforced integer `[2048, 262144]` validation and cross-field `parsedNumCtx > maxTokens` validation matching `agent/providers/ollama.py`.
   - Zero inline JSX `style={{...}}` attributes and zero raw hex literals.

2. **External Wiki Repo Updates (`/home/adamoutler/kanban/thumbs-up-kanban.wiki`, local commit `097ee3c6227efb23ac7623ea988de7df85397bfa`):**
   - `Scripted-Workflows-and-Transition-Helpers.md`: Replaced the 3-step recipe with the 4-Step `👍kanban` Gate Wiring Sequence (AI Provider -> `:ro` Git Binding + `/refresh` -> Agent Definition + `:validate` -> `* Any State -> Done` `agent_interceptor` hook up to `600,000 ms`), documented `KANBAN_REPO_MIRROR_DIR` / `KANBAN_GIT_MIRRORS_DIR` (`/var/lib/kanban/data/git-mirrors/<workspace_id>/<binding_id>.git`) + automatic pre-gate `MirrorManager` fetch, all 6 read-only repo tools (`repo_tree`, `repo_read_file`, `repo_view_image` vs `.svg` via `repo_read_file`, `repo_grep`, `repo_git_log`, `repo_git_diff`) + live `InAppSdkHarness` budgets (`7` turns, `28` tool calls, `80 KiB` / `81,920` bytes total text, `32 KiB` per call, `6` images / `4` per turn / `6 MiB` total), `<TICKET_ID>` -> `transition.issue`, SQL exclusion of prior agent/service-principal comments, and `GATE_TIMEOUT` (`decision="timed_out"`, `outcome_kind="timeout"`, `system_error=False`, `🛑🤖` timeout header, streak unchanged) vs. non-timeout `⚠️🤖` `system_error=True` (streak unchanged) vs. `🛑🤖` QA veto (streak incremented).
   - `Multi-Provider-AI-Engine-and-Runners.md` & `Studio-Configuration-Reference.md`: Updated `timeout_ms` ceiling to `600,000 ms` (`10m`), documented timeout precedence (`hook -> project -> agent -> 60,000` capped by `provider.settings.timeout_ms`), `settings.num_ctx` (`2048..262144`, default `65536`, `KANBAN_OLLAMA_NUM_CTX`), `cutoff_timeout_ms`, `model_allowlist` (`>= 1`), `allowed_ollama_cidrs` SSRF pinning, `ToolCallingProvider.chat_turn()` + `ChatImage` + `ToolProbingProvider.probe_tool_call()`, `git --git-dir` execution for `bare_git_tools`, default `load_reality_checker_guidance()`, `/api/v1/workspaces/{ws}/agent-definitions` + `:validate`, and `kanban-agent validate-tool-call` / `validate-transition` CLI flags.
   - `Agent-Lease-Fencing-Workpads-and-Push-Protection.md` & `MCP-Tools-Reference.md`: Documented `GATE_TIMEOUT` (`decision="timed_out"`, `system_error=False`, streak unchanged) and non-timeout `⚠️🤖` `system_error=True` (streak unchanged) vs. `decision="reject"` (`🛑🤖`, streak incremented), and aligned `manage_workflow_interceptors` and `manage_ai_and_agent_runners` actions and parameters with live MCP tool schemas.

3. **In-App Docs Center & `/llms.txt` Sync (`scripts/sync_wiki_bundle.py`, `wikiManifest.ts`, `kanban/ops/llms_txt.py`):**
   - Added `KANBAN_REPO_MIRROR_DIR`, `KANBAN_GIT_MIRRORS_DIR`, `KANBAN_ALLOW_FILE_PROTOCOL_MIRRORS`, and `KANBAN_OLLAMA_NUM_CTX` to `build_configuration_reference()` and regenerated `kanban/web/src/features/docs-center/wikiManifest.ts`.
   - Updated `/llms.txt` in `kanban/ops/llms_txt.py` (strictly `<= 12288` bytes) with `GATE_TIMEOUT` (`decision="timed_out"`, `outcome_kind="timeout"`, `system_error=false`, `🛑🤖` timeout header, streak unchanged), non-timeout `⚠️🤖` `system_error=true` (streak unchanged), `🛑🤖` `GATE_REJECTED` / `REWORK_LOOP_LIMIT_EXCEEDED` semantics, and the 4-step gate wiring map pointing to `/docs/scripted-workflows-and-transition-helpers`.

## Automated Verification & Coverage
- **Python & Vitest Unit Tests (`docs/qa/KAN-563/unit-test-results.txt`):**
  - Python Pytest: **62 passed** (`test_llms_txt.py`, `test_wiki_bundle_sync.py`, `test_check_docs_taxonomy.py`, `test_wiki_media_audit.py`, `test_docs_agent_safety_guide.py`, `test_sync_wiki_bundle.py`), with **100%** coverage on `kanban/ops/llms_txt.py` and **96%** coverage on `scripts/sync_wiki_bundle.py`.
  - Frontend Vitest: **114 passed** (`AiStudioPage.test.tsx` 50/50, `AiProviderEditorDrawer.test.tsx` 64/64), with **99.65% Stmts, 96.71% Branch, 100% Funcs, 100% Lines** on `AiProviderEditorDrawer.tsx`.
- **Static & Build Checks (`docs/qa/KAN-563/build-check.txt`):**
  - `uv run ruff check kanban/ scripts/` exited `0`
  - `uv run python -m scripts.check_docs_taxonomy --wiki-dir /home/adamoutler/kanban/thumbs-up-kanban.wiki` exited `0` (0 violations)
  - `uv run python -m scripts.check_no_dashes --all` exited `0`
  - `uv run python -m scripts.check_no_dashes /home/adamoutler/kanban/thumbs-up-kanban.wiki/*.md` exited `0`
  - `pnpm --dir kanban/web typecheck` exited `0`
  - `pnpm --dir kanban/web lint` (`eslint . --max-warnings 0`) exited `0`
  - `pnpm --dir kanban/web build` exited `0`
- **Playwright Chromium Screenshots (`docs/qa/KAN-563/screenshots/`):**
  - `drawer-ollama-num-ctx-light-1440x900.png`
  - `drawer-ollama-num-ctx-dark-1440x900.png`
  - `docs-center-4step-gate-light-1440x900.png`
  - `tablet-768x1024.png`
  - `mobile-390x844.png`
