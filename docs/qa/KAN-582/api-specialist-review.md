# API & Security Specialist Review - KAN-582

- **Ticket:** `KAN-582` (`[KB-PROJECT-SETTINGS-AND-STATE-EMOJI] Overhaul Project Settings Mobile/Dark UI, Eliminate Unlabeled Table Rows & Add Custom Workflow State Emojis`)
- **Reviewer:** `api-spec-2` (API & Security Specialist)
- **Worktree:** `/home/adamoutler/.gemini/antigravity-cli/worktrees/9e0717fe-81d4-4260-b1a8-c35c5f951afb/swarm-b-kan582-1fbe7160`
- **Branch:** `feat/KAN-582-project-settings-state-emoji`
- **Commit SHA:** `8177dbbb522a0d1b2f060336e427bcb261264743`
- **Verdict:** **APPROVED**

## Scope Audited

1. **Linear Database Migration `p6_30_workflow_state_emoji` & ORM Parity (`database/migrations/`, `database/models/projects.py`):**
   - Verified linear single-head migration `p6_30_workflow_state_emoji` (`Revises: p6_29_editable_custom_fields`, `OK: All 92 migrations valid`) with clean reversible `.down.sql`.
   - Added nullable `emoji TEXT NULL` on `workflow_states` guarded by `chk_workflow_states_emoji` (`CHECK (emoji IS NULL OR (octet_length(emoji) BETWEEN 1 AND 32 AND emoji !~ '[[:cntrl:][:space:]<>]'))`). Existing `workflow_states` RLS policies remain intact (`test_p1_14_rls_catalog.py` pass).
   - Verified full ORM parity (`WorkflowState.emoji: Mapped[str | None]`) via `test_p1_17_models.py` and `test_p6_30_workflow_state_emoji_migration.py`, plus `README.md`, `database/GEMINI.md`, and `test_feature_comparison_parity.py` (`92` migrations).

2. **Hostile Input Sanitization (`validate_custom_emoji` in `kanban/content/icon_validator.py`):**
   - Rejects UTF-16 lone surrogates (`0xD800..0xDFFF`) first with `422 INVALID_UTF8_SURROGATE`.
   - Rejects empty strings, ASCII/HTML markup (`<script>`, angle brackets), whitespace, C0/C1/BiDi controls, disallowed combining marks, Plane-14 non-subdivision tags, `> 32` UTF-8 bytes, and `> 2` emoji grapheme clusters with `422 INVALID_CUSTOM_EMOJI`.
   - Permits valid 1-2 emoji grapheme clusters (including keycaps, regional indicator flags, subdivision flags, ZWJ sequences, VS15/VS16, and skin-tone modifiers).

3. **REST Schema, Service, Blueprint, Exporter & OpenAPI Parity:**
   - Wired `validate_custom_emoji` into `StateCreate`, `StatePatch`, `PriorityCreate`, `PriorityPatch`, and `BlueprintState`.
   - `update_state` (`kanban/services/project_config.py`) honors `model_fields_set` so `{"emoji": null}` cleanly resets `state.emoji` to `None` (group default) and partial WIP updates (`{"wip_hard_limit": null}` / `{"wip_soft_limit": null}`) cross-validate `effective_soft <= effective_hard` without clobbering existing fields, recording `emoji` diffs in the activity audit payload.
   - Propagated `emoji: str | None = None` across `StateResponse`, `StateSummary` (`kanban/api/v1/schemas/issues.py`, `serialize_issue`, `serialize_issues_batch`, `list_trash`), `BlueprintState` (`compute_plan`, `apply_blueprint`, `get_blueprint`), and `PortableWorkspaceExporter` (`state_dict` and `priority_dict`).
   - Synchronized `kanban/web/openapi.json` and `kanban/web/src/api/schema.gen.ts` (`npm --prefix kanban/web run check:api` exit `0`).

## Verification Results

- **Backend & DB Pytest + Coverage (`docs/qa/KAN-582/unit-test-results.txt`):** `194 passed` (`database/models/projects.py`: `99%`, `kanban/api/v1/schemas/issues.py`: `99%`, `kanban/api/v1/schemas/project_config.py`: `100%`, `kanban/content/icon_validator.py`: `99%`, `kanban/exporter/portable_bundle.py`: `97%`, `kanban/projects/blueprint_service.py`: `95%`, `kanban/services/issue_delete.py`: `95%`, `kanban/services/issues.py`: `96%`, `kanban/services/project_config.py`: `95%`, combined `96%`).
- **Static & Architecture Gates (`docs/qa/KAN-582/build-check.txt`):** `check-migrations --static-only` (`OK: All 92 migrations valid`), `uv run lint-imports` (`Contracts: 2 kept, 0 broken`), `uv run ruff check .` (`All checks passed!`), `uv run ruff format --check .` (`3319 files already formatted`), `uv run mypy` (`Success: no issues found in 1513 source files`), `npm --prefix kanban/web run check:api` (`0`), and `python3 scripts/check_no_dashes.py --all` (`0`).
- **Contract & Live Runtime Telemetry (`docs/qa/KAN-582/contract-sample.json`):** Verified `"csp_violations_count": 0`, `"page_errors_count": 0`, `patchedStateEmoji` (`"emoji": "💡"`), `resetStateEmoji` (`"emoji": null`), and `issueWithCustomStateEmoji` (`state.emoji == "💡"`).
