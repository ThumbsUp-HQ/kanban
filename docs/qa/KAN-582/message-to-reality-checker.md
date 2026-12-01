# KAN-582 Verification Packet: Project Settings Mobile/Dark UI Overhaul & Custom Workflow State Emojis

## Summary of Delivered Changes

1. **Database Migration `p6_30_workflow_state_emoji` (`92` Linear Migrations) & ORM Parity:**
   - Added linear migration `database/migrations/versions/p6_30_workflow_state_emoji.py` (`down_revision = "p6_29_editable_custom_fields"`) with raw SQL `p6_30_workflow_state_emoji.up.sql` and reversible `.down.sql`.
   - Added `emoji TEXT NULL` on `workflow_states` guarded by `chk_workflow_states_emoji CHECK (emoji IS NULL OR (octet_length(emoji) BETWEEN 1 AND 32 AND emoji !~ '[[:cntrl:][:space:]<>]'))`.
   - Added `WorkflowState.emoji: Mapped[str | None]` in `database/models/projects.py`, updated `database/GEMINI.md`, `README.md`, `kanban/tests/test_feature_comparison_parity.py`, `database/tests/test_p1_17_models.py`, and added dedicated round-trip + constraint tests in `database/tests/migrations/test_p6_30_workflow_state_emoji_migration.py`.

2. **Hostile-Input Emoji Validator & Full Backend/OpenAPI Parity:**
   - Added `validate_custom_emoji` in `kanban/content/icon_validator.py` rejecting UTF-16 lone surrogates (`0xD800..0xDFFF` -> HTTP 422 `INVALID_UTF8_SURROGATE`), HTML/SVG/script characters (`<script>`), ASCII alphanumerics, whitespace, C0/C1 controls, BiDi overrides, tag codepoints, >32 UTF-8 byte payloads, and >2 extended grapheme clusters (`INVALID_CUSTOM_EMOJI`).
   - Wired `emoji` into `StateCreate`, `StatePatch` (supporting explicit `{"emoji": null}` reset via `model_fields_set`), `StateResponse`, `PriorityCreate`, and `PriorityPatch` in `kanban/api/v1/schemas/project_config.py` and `kanban/services/project_config.py` (including partial WIP update cross-check against persisted limits).
   - Propagated `emoji: str | None = None` across `StateSummary` (`kanban/api/v1/schemas/issues.py`, `kanban/services/issues.py` `serialize_issue` & `serialize_issues_batch`, `kanban/services/issue_delete.py`), `BlueprintState` (`kanban/projects/blueprint_service.py`), and `kanban/exporter/portable_bundle.py` (`state_dict` and `priority_dict`).
   - Regenerated `kanban/web/openapi.json` and `kanban/web/src/api/schema.gen.ts` (`npm --prefix kanban/web run check:api` exits 0).

3. **Reusable `<SingleEmojiPicker>` & 4-Surface Custom State Emoji Rendering:**
   - Implemented zero-upload `<SingleEmojiPicker>` (`kanban/web/src/components/emoji/SingleEmojiPicker.tsx` + `SingleEmojiPicker.css`) with curated workflow/status emojis, keyword search, client-side paste validation matching server rules, and 1-click reset to lifecycle group default (`Use group default` / `Clear emoji`).
   - Wired custom state emoji (`customEmoji?.trim() || STATE_EMOJI_MAP[resolvedGroup]`) across all 4 surfaces:
     - Surface (a): `StateBadge.tsx` and Project Settings (`ProjectSettingsPage.tsx`)
     - Surface (b): Kanban Board column header (`BoardColumn.tsx`, `boardApi.ts`, `SwimlaneBoardGrid.tsx`)
     - Surface (c): `QuickFieldPopover.tsx` (`S` shortcut menu) and `StateFilterPopover.tsx`
     - Surface (d): Issue detail header (`IssueHeader.tsx`) and right-rail state control (`StatePriorityRows.tsx`, `PropertiesRail.tsx`, `railApi.ts`, `slots.tsx`, `IssueSurface.tsx`)

4. **Project Settings Mobile/Dark UI Overhaul, Scoped Tables, Semantic Tokens & Zero CSP Violations:**
   - Replaced anonymous 7-row mobile `<td>` stacks in `ProjectSettingsPage.tsx` + `ProjectSettingsPage.css` with labeled State Cards / rows (`Order` `#1..#N`, `State` `<StateBadge>`, semantic `Lifecycle Stage` pill using `--state-<group>-fg/bg/border`, `WIP Limits` showing `WIP: Unlimited` vs `Soft: X` / `Hard: Y` with zero bare `-` rows, `⭐ Default` rendered only when `is_default === true`, 44x44px `[ ▲ ] [ ▼ ]` + `[ Edit ] [ Delete ]` action bar, labeled full-width `colSpan` inline editor card, auto-computed `sort_order = max + 10`, and WIP `""` or `"0"` normalized to `null` Unlimited with zero HTTP 422 while preserving `KAN-504` `FieldHelpHint`s).
   - Added `data-label` attributes and `.kb-table-cell-content` wrappers across `priorities-table`, `labels-table`, `members-table`, and `trash-items-table`, plus `td:not([data-label])::before, td[colspan]::before { content: none; display: none; }`.
   - Scoped mobile stacked table rules strictly to `.kb-settings-container .kb-table:not(.ProseMirror table)` and `.kb-workspace-settings-container .kb-table:not(.ProseMirror table)` so ProseMirror Markdown `<table>` elements remain `display: table` on mobile.
   - Renamed `.state-badge` in `workflows.css` (`TransitionRuleCard.tsx`, `DefaultWorkflowHooksStudio.tsx`) to `.workflow-state-badge`.
   - Replaced hardcoded light-mode badge hexes (`.kb-role-*`, `.kb-type-pill--*`, `.kb-exclusive-pill`, `.rbac-warning-banner`) with semantic tokens in the second `:root:not([hidden])` block of `tokens.css` (keeping the first `:root` block strictly at 16 declarations) and `theme.css` with WCAG AA contrast in both Light and Dark themes.
   - Added `<- Back to {projectKey} Board` (`ProjectSettingsPage.tsx`) and `<- Back to Project Settings` (`WorkflowStudioPage.tsx`, `CustomFieldDefinitionEditor.tsx` while preserving `KAN-577` `Field Mode`), added the `Git Repository Bindings` card (`integration-repo-bindings-card`) linking to `/projects/{projectKey}/settings/workflows#repo-bindings`, added bottom toast `env(safe-area-inset-bottom)` offset in `board.css`, and eliminated inline `style={{...}}` attributes in `AgentStudioPage.tsx`, `WorkflowStudioPage.tsx`, and `WorkspaceSettingsPage.tsx` (`0` CSP violations).

## Verification Proof Index (`docs/qa/KAN-582/`)

- `docs/qa/KAN-582/api-specialist-review.md` - Verbatim `APPROVED` audit from `@api-spec-2`.
- `docs/qa/KAN-582/ui-specialist-review.md` - Verbatim `APPROVED` audit from `@ui-spec-2`.
- `docs/qa/KAN-582/unit-test-results.txt` - Raw piped stdout from backend Pytest + `96%` coverage across all 9 touched Python modules (`>=95%` each) and targeted Vitest suites (`src/styles/tokens.test.ts`, `src/styles/__tests__/cssTokensAudit.test.ts`, `src/features/a11y/formInputsA11y.test.tsx`, `SingleEmojiPicker.test.tsx`, `ProjectSettingsPage.test.tsx`, and all 4 custom-emoji surface suites; full 309-suite Vitest coverage also verified at `98.7%` Stmts / `95%` Branch).
- `docs/qa/KAN-582/build-check.txt` - Raw piped stdout from `ruff check .`, `ruff format --check .`, `mypy`, `lint-imports`, `check-migrations --static-only`, `npm --prefix kanban/web run lint`, `npm --prefix kanban/web run build`, and `npm --prefix kanban/web run check:api` (all exit 0).
- `docs/qa/KAN-582/contract-sample.json` - Live HTTP API contract captures (`PATCH /states/{id}` setting `emoji: "💡"` + `WIP 0 -> null`, `PATCH /states/{id}` resetting `emoji: null`, and `GET /api/v1/issues/KAN-1` returning `state.emoji: "💡"` with `csp_violations_count: 0` and `page_errors_count: 0`).
- `docs/qa/KAN-582/screenshots/` (15 zero-mock live ASGI + PostgreSQL + Chromium screenshots):
  - `01-mobile-states-dark.png` & `02-mobile-states-light.png` - Mobile (`390x844`) Dark & Light Workflow States cards showing `💡 Crazy_Ideas`, `WIP: Unlimited`, zero bare `-` rows, and 44x44px action buttons.
  - `03-mobile-priorities-dark.png`, `04-mobile-labels-dark.png`, `05-mobile-members-dark.png`, `06-mobile-trash-dark.png` - Mobile (`390x844`) Dark labeled cards across all 4 remaining Project Settings tables with semantic dark-mode role/type/exclusive pills.
  - `07-mobile-prosemirror-table-uncollapsed-dark.png` - Mobile (`390x844`) Dark Issue `KAN-1` proving Markdown `<table>` stays `display: table` (uncollapsed) while `💡 Crazy_Ideas` renders in the mobile header.
  - `08-desktop-state-emoji-picker-dark.png` & `09-desktop-priority-emoji-picker-light.png` - Desktop (`1440x900`) `<SingleEmojiPicker>` editing `Crazy_Ideas` (`WIP 0 -> Unlimited`) and Priority row.
  - `10-desktop-ai-agents-zero-csp-dark.png` & `11-desktop-integrations-repo-bindings-dark.png` - Desktop (`1440x900`) `<- Back to KAN Board`, `AI & Agents` (`0` CSP violations), and `Automation & Integrations` (`Git Repository Bindings` card).
  - `12-surface-a-project-settings-state-badge.png`, `13-surface-b-board-column-header.png`, `14-surface-c-quick-field-popover-s-menu.png`, `15-surface-d-issue-detail-header-and-rail.png` - End-to-end `💡 Crazy_Ideas` across all 4 surfaces.
