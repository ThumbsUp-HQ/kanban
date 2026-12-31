# KAN-986 Primary Source Excerpts

## Bulk Reset Endpoint (`kanban/api/v1/issue_workflow.py`)
- Route: `POST /api/v1/projects/{project_ref}/reset-rework-breakers`
- Rate limit: `dependencies=[Depends(rate_limited(ISSUE_WORKFLOW_RATE_LIMIT, key_func=_principal_rate_key))]`
- Timing floor: `async with timing_floor(floor_ms=25.0):`
- Agent rejection: raises `ProblemException(code="FORBIDDEN_AGENT", status=403, detail="Only human users can reset the rework loop circuit breaker")` before DB lookup.
- Authorization: `get_project_or_404(session, caller, project_ref)` + `require_capability(session, caller, project.id, Capability.ADMIN | Capability.EDIT | Capability.TRANSITION)`.
- Request body: `ResetReworkBreakerRequest | None = Body(default=None)` (empty-body compatible; `note` trimmed and scrubbed via `scrub_text(stripped)[:500]`).
- Locking query: joins `Issue` with `ObjectRecord`, filters `Issue.project_id == project.id`, `ObjectRecord.deleted_at.is_(None)`, `ObjectRecord.archived_at.is_(None)`, `Issue.rework_tripped_at.is_not(None)`, ordered by `Issue.sequence_id.asc()`, with `.with_for_update()`.
- Pending-gate skip: rows with `pending_transition_exec_id is not None` stay locked and are returned in `skipped_pending_keys`.
- Activity audit: resets `rework_rejection_streak = 0` and `rework_tripped_at = None`, emits `ActivityEventType.ISSUE_FIELD_CHANGED` with `action: "rework_breaker_bulk_reset"`, `issue_key`, `previous_rework_rejection_streak`, `previous_rework_tripped_at`, and optional `note`.
- Response (`200 OK`): `{ "status": "reset", "project_key": project.identifier, "unlocked_count": len(unlocked_keys), "unlocked_keys": unlocked_keys, "skipped_pending_keys": skipped_pending_keys }`.

## Bulk Confirmation Modal (`kanban/web/src/features/gates/ClearVetoLockModal.tsx`, `gates.css`)
- Extends `ClearVetoLockModalProps` with `projectKey?: string`, `lockedCount?: number`, and `onBulkCleared?: (result: BulkResetReworkBreakersResponse) => void`.
- Bulk heading renders `"Unlock <N> locked ticket(s) in <PROJECT>?"` with `white-space: nowrap` on `.clear-veto-modal__issue-key` and `.clear-veto-modal__count`.
- Submits `POST /api/v1/projects/{project_ref}/reset-rework-breakers` with `{ note: noteValue }`, displays errors in `role="alert"`, keeps `z-index: 10100`, focus trap, `Escape` cancel, and `#be123c`/`#ffffff` contrast.
- Shared `.veto-bulk-unlock-btn` enforces zero inline styles, WCAG AA contrast in light/dark themes, and `>= 44x44px` mobile/coarse touch target.

## Board Toolbar & Workflow Studio Entry Points (`BoardView.tsx`, `viewRegistry.tsx`, `WorkflowStudioPage.tsx`)
- `viewRegistry.tsx` forwards `rework_rejection_streak`, `rework_tripped_at`, `rework_max_attempts`, and `rework_remaining_attempts` into `BoardIssue` so live boards render accurate lock counts.
- `BoardView.tsx` renders `Unlock All (N)` (`data-testid="board-unlock-all-vetos-btn"`) strictly when `isHumanUser && isAdmin && lockedCount >= 1`, where `isAdmin` matches `ADMIN`, `PROJECT_ADMIN`, `WORKSPACE_ADMIN`, or `SERVER_ADMIN`.
- `WorkflowStudioPage.tsx` mirrors `Unlock All Locked Tickets (N)` (`data-testid="workflow-unlock-all-vetos-btn"`) alongside the `Max Consecutive Gate Rejections` card using `['project-locked-count', projectKey]`.
- Both handlers optimistically clear state/show status, invalidate `['issues', projectKey]` and `['project-locked-count', projectKey]`, and call `announce(\`Unlocked ${res.unlocked_count} tickets\`)`.
