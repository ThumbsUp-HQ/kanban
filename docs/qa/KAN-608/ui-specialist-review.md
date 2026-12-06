# UI Specialist Review: KAN-608 (`[KB-MCP-ZERO-INSTRUCTION-BOARD-TRIAGE]`)

- **Verdict:** `APPROVED`
- **Reviewer:** `ui-designer` (API + UI Dual Specialist Gate)
- **Commit Reviewed:** `6b4cf639`
- **Artifacts Inspected:**
  - `docs/qa/KAN-608/git-diff.patch`
  - `docs/qa/KAN-608/sample-board-scan.yaml`
  - `docs/qa/KAN-608/message-to-reality-checker.md`
  - `docs/qa/KAN-608/changed-files-manifest.txt`
  - `kanban/web/src/features/settings/agentOnboardingPrompt.ts`

---

## 1. API Schema & Behavioral Backward Compatibility (`POST /api/v1/search/issues`)

- **Strictly Additive Schema Changes (`kanban/api/v1/schemas/search.py`):**
  - `IssueSearchRequest` adds two optional fields, both defaulting to `None`:
    - `state_groups: list[StateGroupName] | Literal["open"] | None = None`
    - `include_closed: bool | None = None`
  - `IssueSearchItem` adds one optional scalar field defaulting to `None`:
    - `stage: str | None = None` (mapped from `WorkflowState.state_group`)
  - All existing request fields (`query`, `project`, `workspace`, `filters`, `mode`, `limit`, `cursor`) and existing response fields remain unchanged in name, type, and semantics.
- **UI Caller Compatibility (`kanban/services/search.py`):**
  - `_resolve_issue_state_group_policy()` preserves full backward compatibility for interactive UI search callers:
    - Non-empty keyword queries (`clean_query`) do not inject an implicit open-only filter and continue using lexical/hybrid relevance score ordering.
    - Callers passing explicit `filters.state_ids` or `filters.state_groups` retain their exact requested state filter without override.
    - Empty-query unfiltered board scans cleanly default to actionable open stages (`started`, `unstarted`, `backlog`) ordered deterministically (`started -> unstarted -> backlog`, descending `WorkflowState.sort_order`, priority rank, `board_rank`, `sequence_id`, `id`) with HMAC-signed keyset cursor pagination.
- **MCP / Agent Output Ergonomics (`docs/qa/KAN-608/sample-board-scan.yaml`):**
  - Compact YAML output cleanly exposes `state`, canonical `stage`, `priority`, and a concise trailing `next` affordance guiding progressive 2-step triage (`search_tickets` -> `read_ticket`).

## 2. Frontend & `agentOnboardingPrompt.ts` Copy / Layout Verification

- **Modified File Scope:** All 13 modified source/test/skill files in `changed-files-manifest.txt` are backend Python, MCP, or Markdown skill files. Zero frontend files (`kanban/web/**`, CSS, React components, or design tokens) were modified.
- **`agentOnboardingPrompt.ts` Verification:**
  - Directly inspected `kanban/web/src/features/settings/agentOnboardingPrompt.ts` (untouched in `6b4cf639`).
  - Confirmed clean copy already referencing `Gemini 4 Hydrogen` and `${origin}/llms.txt`, using plain ASCII hyphens only (zero em-dashes or en-dashes).
  - The backend `ONBOARDING_PROMPT_TEMPLATE` and `/llms.txt` Axis 2 updates in `kanban/ops/llms_txt.py` now bring server-rendered onboarding copy into exact parity with `agentOnboardingPrompt.ts` (removing retired `Flash 3.8` / `Gemini 3.8 Flash` references).
- **Visual / Layout Regression Check:** Zero layout, typography, spacing, contrast, or interactive UI regressions.

## 3. Visual Screenshot Scope (`N/A - Non-UI Ticket`)

- **Screenshot Requirement Status:** `N/A - Non-UI Ticket`.
- **Rationale:** Accurately documented in `docs/qa/KAN-608/message-to-reality-checker.md`. Commit `6b4cf639` modifies backend search schemas/services, MCP protocol/tools, `/llms.txt`, and Markdown skills with zero browser UI surface changes. Playwright desktop/tablet/mobile screenshots (`docs/qa/KAN-608/screenshots/`) are not applicable; live output proof is provided in `docs/qa/KAN-608/sample-board-scan.yaml`.

---

## Final Gate Decision

**`APPROVED`** - Commit `6b4cf639` satisfies the UI Specialist half of the API + UI Dual Specialist Gate with 100% backward-compatible additive fields on `POST /api/v1/search/issues`, verified copy parity and zero regressions across `agentOnboardingPrompt.ts` and the web UI, and accurately documented `N/A - Non-UI Ticket` visual screenshot scope.
