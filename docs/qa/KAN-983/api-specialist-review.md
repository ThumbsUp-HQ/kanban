### API & Security Specialist Review: KAN-983 (`[KB-VETO-BREAKER-01]`)

**Branch / Commit:** `feat/KAN-983` (`b99c19029`, impl `d6ff5d5e1`)

#### Findings

1. **Authorization & Human-Only Reset Guard (PASS):**
   - `kanban/api/v1/issue_workflow.py:472-490` preserves `if caller.is_agent_or_mcp_caller:` -> `403 FORBIDDEN_AGENT`, `require_capability(session, caller, issue.id, Capability.ADMIN | Capability.EDIT | Capability.TRANSITION)`, `timing_floor(floor_ms=25.0)`, `with_for_update()` locking, `ISSUE_ARCHIVED` / `TRANSITION_HELD` `409` guards, and `ISSUE_WORKFLOW_RATE_LIMIT`.
   - Zero agent bypass, AAL2, or RBAC regressions observed.

2. **Zero-as-Disabled Falsiness Safety (PASS):**
   - `kanban/workflows/gate_types.py`: `resolve_effective_max_rework_attempts` uses explicit `isinstance(..., int) and not isinstance(..., bool)` checks (no falsy `or`), preserving `0` (disabled) and clamping to `[0, 20]`.
   - `compute_rework_remaining_attempts` and `format_rework_countdown_warning` return `None` when `max_attempts <= 0`.
   - `async_gate.py:919` and `engine.py:1064` gate streak increment and tripping behind `if max_rework > 0:`.
   - `hooks_service.py:910` checks `"max_rework_attempts" in payload.model_fields_set` (distinguishing omitted vs `null` vs `0`).
   - `services/projects.py:499-508` checks `"default_max_rework_attempts" in fields and body.default_max_rework_attempts is not None`.
   - `compute_issue_etag` checks `is None` for `rework_remaining_attempts`, and MCP formatters check `is not None` so `0` is never dropped.

3. **Migration Safety & Rollback Symmetry (PASS):**
   - `p6_72_customizable_rework_breaker_bounds.up.sql` adds `projects.default_max_rework_attempts SMALLINT NOT NULL DEFAULT 3 CHECK (BETWEEN 0 AND 20)`, makes `workflow_transition_hooks.max_rework_attempts` nullable (`CHECK (IS NULL OR BETWEEN 0 AND 20)`), and relaxes `default_workflow_hooks.max_rework_attempts` to `BETWEEN 0 AND 20`.
   - `.down.sql` clamps `0 -> 1`, backfills `NULL -> 3`, restores `NOT NULL DEFAULT 3` and `BETWEEN 1 AND 20`, and drops the constraint and column from `projects`.
   - ORM column nullability and constraint names match SQL; `down_revision` chains cleanly from `p6_71_harden_rls_gucs_switch_and_era`.

4. **Input Validation & Audit Secret Scrubbing (PASS):**
   - `ResetReworkBreakerRequest` enforces `model_config = ConfigDict(extra="forbid")` and `note: Annotated[str | None, Field(default=None, max_length=500)] = None`, remaining empty-body compatible (`Body() = None`).
   - Non-empty notes are stripped and passed through `scrub_text(stripped)[:500]` before recording in `activity`.

5. **MCP Error Mapping & Timeout Isolation (PASS):**
   - `McpErrorCode.REWORK_LOOP_LIMIT_EXCEEDED` is registered in `mcp/errors.py` and mapped across all three lookup tables in `mcp/internal_client.py`.
   - Rework streak/trip/warning updates execute exclusively inside `decision.decision == "reject"` (`async_gate.py`) and `is_reject` (`engine.py`); `_gate_result_from_row` only forwards `rework_*` fields for `status in ("approved", "rejected")`, and `transition_ticket.py` bypasses rejected formatting on `GATE_TIMEOUT`.

#### Informational Note (Non-Blocking)
- `serialize_issue` / `serialize_issues_batch` pass `hook_max=None`, so `IssueResponse.rework_max_attempts` reflects the project default rather than per-hook overrides (reasonable for issue-level serialization where multiple transition hooks may exist).

**Verdict:** **`APPROVED`**
