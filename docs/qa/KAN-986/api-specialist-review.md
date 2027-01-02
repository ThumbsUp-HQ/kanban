### API & Security Specialist Review: KAN-986 (`[KB-VETO-BREAKER-03]`)

**Branch / Commit:** `feat/KAN-986` (`6fe4946c2`)

#### Findings

1. **Human-Only RBAC & Anti-Enumeration Guard (PASS):**
   - `kanban/api/v1/issue_workflow.py:576-587` enforces `timing_floor(floor_ms=25.0)`, rejects `caller.is_agent_or_mcp_caller` with `403 FORBIDDEN_AGENT` prior to any DB lookup, resolves the project via `get_project_or_404(session, caller, project_ref)`, and enforces `require_capability(session, caller, project.id, Capability.ADMIN | Capability.EDIT | Capability.TRANSITION)`.
   - Zero agent bypass or authorization regression.

2. **Rate Limiting (PASS):**
   - Route declares `dependencies=[Depends(rate_limited(ISSUE_WORKFLOW_RATE_LIMIT, key_func=_principal_rate_key))]`.

3. **RLS, Project Scoping & `FOR UPDATE` Race Safety (PASS):**
   - Joins `Issue` with `ObjectRecord` and filters `Issue.project_id == project.id`, `ObjectRecord.deleted_at.is_(None)`, `ObjectRecord.archived_at.is_(None)`, and `Issue.rework_tripped_at.is_not(None)`.
   - Uses `.order_by(Issue.sequence_id.asc()).with_for_update()` for deterministic lock ordering (deadlock avoidance) and protection against concurrent state/archive/delete mutations.

4. **Pending-Transition Skip Logic (PASS):**
   - Issues with `pending_transition_exec_id is not None` are skipped untouched, remain locked, emit no reset activity, and are returned in `skipped_pending_keys`.

5. **Input Validation & Audit Note Scrubbing (PASS):**
   - Reuses `ResetReworkBreakerRequest` (`model_config = ConfigDict(extra="forbid")`, `note` `max_length=500`, empty-body compatible `Body() = None`).
   - Trims and sanitizes non-empty notes via `scrub_text(stripped)[:500]` prior to persisting per-issue `ActivityEventType.ISSUE_FIELD_CHANGED` (`action: "rework_breaker_bulk_reset"`).

6. **Unit Tests (PASS):**
   - `kanban/tests/workflows/test_bulk_reset_rework_breakers.py` verifies unlock + pending skip, empty body, SQL query contract (`FOR UPDATE`, deleted/archived/project/tripped filters), agent `403 FORBIDDEN_AGENT` before DB lookup, and non-admin `403 INSUFFICIENT_CAPABILITY` without commit.

#### Informational Notes (Non-Blocking)
- `kanban/tests/workflows/test_bulk_reset_rework_breakers.py` now includes a test asserting `scrub_text` redacts a synthetic secret token in `ResetReworkBreakerRequest.note`.
- Follow-up: Once OpenAPI types are regenerated, remove the `apiFetch as unknown as ...` cast in `ClearVetoLockModal.tsx:156`.
- Follow-up: `WorkflowStudioPage.tsx:127-133` counts locked issues via `fetchAllBoardIssues(..., { maxPages: 10 })` (1,000-issue cap); consider a dedicated count endpoint for very large projects.

**Verdict:** **`APPROVED`**
