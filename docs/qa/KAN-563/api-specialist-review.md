# API Specialist Gate Review - KAN-563 ([KB-WIKI-GATE-WIRING-DOCS])

- **Reviewer Persona:** Backend Architect (`backend-architect.md`)
- **Ticket:** `KAN-563` (`[KB-WIKI-GATE-WIRING-DOCS]`)
- **Wiki Commit Audited:** `097ee3c6227efb23ac7623ea988de7df85397bfa`
- **Scope Audited (Read-Only):**
  - `kanban/ops/llms_txt.py`
  - `scripts/sync_wiki_bundle.py`
  - `kanban/web/src/features/docs-center/wikiManifest.ts`
  - `kanban/web/src/features/admin-ai/AiProviderEditorDrawer.tsx`
  - `docs/qa/KAN-563/wiki-git-diff.patch` and `/home/adamoutler/kanban/thumbs-up-kanban.wiki` (`Agent-Lease-Fencing-Workpads-and-Push-Protection.md`, `MCP-Tools-Reference.md`, `Multi-Provider-AI-Engine-and-Runners.md`, `Scripted-Workflows-and-Transition-Helpers.md`, `Studio-Configuration-Reference.md`)
  - `docs/qa/KAN-563/unit-test-results.txt`, `docs/qa/KAN-563/build-check.txt`
  - Cross-checked against live contracts in `kanban/api/v1/admin/ai_providers.py`, `kanban/api/v1/admin/ai_schemas.py`, `kanban/ai_config/service.py`, `kanban/api/v1/agent_definitions.py`, `kanban/api/v1/repo_bindings.py`, `kanban/api/v1/issue_workflow.py`, `kanban/workflows/gate_types.py`, `kanban/workflows/async_gate.py`, `kanban/repos/mirror.py`, `agent/providers/base.py`, `agent/providers/ollama.py`, `agent/gates/runner.py`, `agent/gates/worker.py`, `agent/harnesses/in_app_sdk.py`, `agent/tools/repo_tools.py`, `agent/cli_commands/validate_transition.py`, `mcp/admin/tools/manage_workflow_interceptors.py`, `mcp/admin/tools/manage_ai_and_agent_runners.py`, `mcp/surfaces/agent/complete_work.py`, and `mcp/surfaces/agent/transition_ticket.py`.

---

## 1. Platform Scope & Hygiene Check (`thumbs-up-kanban`-Only Policy)

- **Zero Ollama Installation / GPU Setup Guides:** Verified across `docs/qa/KAN-563/wiki-git-diff.patch`, `/home/adamoutler/kanban/thumbs-up-kanban.wiki/*.md`, `kanban/web/src/features/docs-center/wikiManifest.ts`, and `kanban/ops/llms_txt.py`. Documentation strictly covers `👍kanban` studios, REST/MCP APIs, CLI validators (`kanban-agent`, `kanban-agent-runner`), environment variables, and harness/provider configuration contracts without external Ollama installation or GPU/CUDA/ROCm/VRAM setup guides.
- **Zero Em-Dashes / En-Dashes & Taxonomy Compliance:** `docs/qa/KAN-563/build-check.txt` passes `check_docs_taxonomy` (0 violations), `check_no_dashes --all`, and `check_no_dashes wiki/*.md`.

---

## 2. Verified Live Contract Parity

| Contract Area | Documented Spec (`llms_txt.py` / Wiki / UI) | Live Implementation Verified | Status |
| :--- | :--- | :--- | :--- |
| **Ollama `num_ctx` bounds & UI parity** | `2048..262144` integer, default `65536`, `num_ctx > max_tokens`, `ollama`-only drawer control (`provider-num-ctx-input`), env `KANBAN_OLLAMA_NUM_CTX` | `OllamaSettings.num_ctx` (`agent/providers/ollama.py`: `StrictInt`, `ge=2048, le=262_144`, default `DEFAULT_OLLAMA_NUM_CTX = 65_536`, `KANBAN_OLLAMA_NUM_CTX` / `OLLAMA_NUM_CTX` fallback), `StructuredRequest.num_ctx` (`agent/providers/base.py`), `ai_schemas.py` (`_MIN_NUM_CTX = 2048`, `_MAX_NUM_CTX = 262_144`), `AiProviderEditorDrawer.tsx` (`providerKind === 'ollama'`) | **MATCHES** |
| **`model_allowlist >= 1` enforcement** | Requires `>= 1` non-empty model ID | `OllamaSettings.model_allowlist` (`min_length=1` in `agent/providers/ollama.py`) and `AIProviderConfigService._validate_fields` (`1 <= len(model_allowlist) <= _MAX_MODELS_LEN` in `kanban/ai_config/service.py`) | **MATCHES** |
| **Gate timeout precedence & bounds** | `1000..600000` ms; precedence `hook -> project -> agent -> 60000`, capped by `provider.settings.timeout_ms` | `resolve_effective_gate_timeout_ms` (`kanban/workflows/gate_types.py`) and `GateWorkerRunner.poll_once` (`agent/gates/runner.py` lines 664-670: `min(provider_timeout_ms, timeout_ms)`) | **MATCHES** |
| **4-step REST wiring endpoints** | `POST /api/v1/workspaces/{ws}/ai-providers`, `POST /api/v1/projects/{project}/repo-bindings`, `POST /api/v1/repo-bindings/{binding_id}/refresh`, `POST /api/v1/workspaces/{ws}/agent-definitions`, `POST /api/v1/agent-definitions/{agent}:validate`, `POST /api/v1/issues/{key}/reset-rework-breaker` | Confirmed across `kanban/api/v1/admin/ai_providers.py` (`workspace_router`), `repo_bindings.py`, `agent_definitions.py`, and `issue_workflow.py` (human-only breaker reset returns 403 `FORBIDDEN_AGENT` for agent/MCP callers) | **MATCHES** |
| **Mirror root & sync env vars** | `KANBAN_REPO_MIRROR_DIR`, `KANBAN_GIT_MIRRORS_DIR`, fallback `$KB_DATA_DIR/git-mirrors` or `/var/lib/kanban/data/git-mirrors`, `KANBAN_ALLOW_FILE_PROTOCOL_MIRRORS`, `sync=True` | `resolve_mirror_base_dir` (`kanban/repos/mirror.py`) and `_load_repo_context` (`agent/gates/runner.py`) | **MATCHES** |
| **Prior agent comment SQL exclusion** | Exclude `AgentDefinition.principal_id` and `Principal.principal_type IN ('AGENT', 'SERVICE_PRINCIPAL')` | `_load_issue_comments` (`agent/gates/runner.py`) | **MATCHES** |
| **`BareGitRepoToolkit` & `InAppSdkHarness` budgets** | 6 repo tools (`MAX_TREE_DEPTH = 6`, `MAX_TREE_ENTRIES = 1000`, `MAX_FILE_READ_LINES_SPAN = 400`, `MAX_GREP_PATTERN_LEN = 200`, `MAX_LOG_COMMITS = 50`, `1 MiB` blob, `2 MiB` / `8192x8192` / `16,777,216` px images), harness caps (`7` turns, `28` calls, `32,768` B/call, `81,920` B total, `6` images/run, `6 MiB` total), `ChatImage` (`MAX_CHAT_IMAGES = 8`, `MAX_IMAGE_BASE64_CHARS = 2,800,000`) | Verified in `agent/tools/repo_tools.py`, `agent/harnesses/in_app_sdk.py`, and `agent/providers/base.py` | **MATCHES** |
| **CLI flags (`validate-transition`)** | `--provider`, `--base-url`, `--model`, `--num-ctx`, `--http-cassette`, `--record-http-cassette` | Verified in `agent/cli_commands/validate_transition.py` | **MATCHES** |
| **MCP Admin tools** | `manage_workflow_interceptors` and `manage_ai_and_agent_runners` schemas/actions | Verified in `mcp/admin/tools/manage_workflow_interceptors.py` and `manage_ai_and_agent_runners.py` | **MATCHES** |
| **Timeout vs. `system_error` vs. Veto semantics** | `GATE_TIMEOUT` / `TIMED_OUT` sets `decision="timed_out"`, `outcome_kind="timeout"`, `system_error=False`, posts `🛑🤖 Gate` timeout header (or `pending_agent_gate` on sync wait expiry), fails closed, no streak increment; non-timeout harness/infra errors set `decision="error"`, `outcome_kind="system_error"`, `system_error=True`, post `⚠️🤖 Gate`, no streak increment; `decision="reject"` posts `🛑🤖 Gate` and increments streak | Verified in `kanban/workflows/async_gate.py` (lines 1069, 1210-1246, 1534-1618), `kanban/api/v1/issue_workflow.py` (lines 95-98), `mcp/surfaces/agent/complete_work.py` (line 317), and `mcp/surfaces/agent/transition_ticket.py` (line 227) | **MATCHES** |

---

## 3. Remediation Verification (`GATE_TIMEOUT` vs. `system_error` / `⚠️🤖`)

All 4 previously flagged documentation discrepancies have been remediated and verified against `kanban/workflows/async_gate.py`:

1. **`kanban/ops/llms_txt.py` (lines 308-309):** `GATE_TIMEOUT` accurately states `decision="timed_out"`, `outcome_kind="timeout"`, `system_error=false`, `🛑🤖` timeout header, fail-closed, `rework_rejection_streak` unchanged; `system_error=true (⚠️🤖)` accurately states non-timeout runtime/harness fault (`decision="error"`, `outcome_kind="system_error"`, `rework_rejection_streak` unchanged).
2. **`Agent-Lease-Fencing-Workpads-and-Push-Protection.md` (lines 102-105):** Accurately separates `GATE_TIMEOUT` / `TIMED_OUT` (`system_error=False`, `🛑🤖 Gate` timeout header or `pending_agent_gate` when the HTTP/MCP wait deadline expires first), non-timeout infrastructure/harness errors (`system_error=True`, `⚠️🤖 Gate` warning header), and QA content vetoes (`decision="reject"`, `🛑🤖 Gate`, increments streak).
3. **`Scripted-Workflows-and-Transition-Helpers.md` (lines 134-137):** Accurately separates `GATE_TIMEOUT` / `TIMED_OUT`, non-timeout infrastructure/harness failures (`HARNESS_ERROR`, `CONTEXT_BUILD_FAILED`, `ENTITY_LOAD_FAILED`, `HARNESS_UNAVAILABLE`), and `decision="reject"` vetoes.
4. **`Multi-Provider-AI-Engine-and-Runners.md` (line 338):** Accurately states `GATE_TIMEOUT` emits `decision="timed_out"`, `outcome_kind="timeout"`, `system_error=False`, `🛑🤖 Gate` timeout header, leaving `rework_rejection_streak` unchanged, while non-timeout harness/infrastructure errors record `system_error=True` with a `⚠️🤖 Gate` warning.

*(Non-blocking pre-existing note on `kanban/ops/llms_txt.py` lines 286-287: pre-existing lines list 10 tool names under `"9 tools"` for `/mcp/agent` and 4 tool names under `"3 knowledge tools"` for `/mcp/docs`; unrelated to KAN-563 changes.)*

---

## 4. Observed Verification Artifacts

- `docs/qa/KAN-563/unit-test-results.txt`:
  - 62 pytest tests passed in 12.48s (`kanban/ops/llms_txt.py` 100%, `scripts/sync_wiki_bundle.py` 96%, total 97%), including `test_kan_563_config_env_vars_and_manifest_sync` and `test_bundled_manifest_fallback_all_checks`.
  - 114 Vitest tests passed in 4.13s (`AiStudioPage.test.tsx` 50, `AiProviderEditorDrawer.test.tsx` 64; `AiProviderEditorDrawer.tsx` 99.65% stmts, 96.71% branch, 100% funcs/lines).
- `docs/qa/KAN-563/build-check.txt`:
  - `ruff format --check` (5 files already formatted), `ruff check`, `check_docs_taxonomy` (0 violations), `check_no_dashes --all`, `check_no_dashes wiki/*.md`, `tsc -b --noEmit`, `eslint . --max-warnings 0`, and `vite build` (built in 2.22s) all passed.

---

Verdict: APPROVED
