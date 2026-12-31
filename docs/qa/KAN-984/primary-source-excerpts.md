# KAN-984 Primary Source Excerpts

## Exact Warning & Lock Strings (`kanban/web/src/features/gates/GateStatusPill.tsx`)
- `REWORK_LOCKED_MESSAGE`: `"This ticket is now locked and requires human intervention to clear"`
- `formatReworkWarningMessage(1)`: `"This ticket will become locked, requiring human intervention, in 1 more failed attempt"`
- `formatReworkWarningMessage(n)`: `"This ticket will become locked, requiring human intervention, in ${n} more failed attempts"`

## Tripped Pill & Countdown Popover (`GateStatusPill.tsx`)
- `status="tripped"` renders `Veto Lock Active` danger pill (`🛑🤖`) with `REWORK_LOCKED_MESSAGE` and optional `Clear Veto Lock` button gated by `canClearVetoLock && onClearVetoLock`.
- `status="rejected"` renders amber `gate-popover__rework-warning` (`data-testid="gate-rework-countdown-warning"`) whenever `reworkRemainingAttempts >= 1`.

## Realtime Sync (`kanban/web/src/features/gates/useGateRealtimeSync.ts`)
- `extractReworkPatch()` propagates `rework_rejection_streak`, `rework_tripped_at`, `rework_max_attempts`, and `rework_remaining_attempts` on `workflow.gate.rejected` (and reject/veto/timeout aliases) and `issue.updated` events across both board and issue detail caches.

## Confirmation Modal (`kanban/web/src/features/gates/ClearVetoLockModal.tsx`)
- Portal-mounted confirmation modal (`z-index: 10100`, focus trap, `Escape` cancel, optional 500-char audit note textarea with counter, `Confirm Clear Veto Lock` initially focused).
- Supports optional `mode?: 'single' | 'bulk'` and `issueKeys?: string[]` so `KAN-986` can extend cleanly for bulk unlock.
- Calls `POST /api/v1/issues/{issue_key}/reset-rework-breaker` with `{ note: noteValue }` and surfaces API errors via `role="alert"` (`data-testid="clear-veto-lock-error"`).

## Card & Drawer Event/Permission Guards (`BoardCard.tsx`, `IssueHeader.tsx`, `IssueSurface.tsx`)
- `BoardCard.tsx` stops propagation (`onClick`, `onPointerDown`, `onKeyDown`) on `.board-card-tripped-pill-guard` so clicking the tripped pill, popover, or modal never opens the peek drawer.
- `Clear Veto Lock` is gated strictly on `effectiveIsHumanUser && canTransition` (hidden from agents and read-only viewers).
- `IssueSurface.tsx` renders `.surface__rework-tripped-banner` and `.surface__rework-warning-banner` (standard and split layouts) and wires `ClearVetoLockModal`, replacing silent `catch {}` with visible error alerts.

## Customizable Bounds UI (`WorkflowStudioPage.tsx`, `ProjectSettingsPage.tsx`, `AttachHookDialog.tsx`, `DefaultWorkflowHooksStudio.tsx`)
- Project-level `default_max_rework_attempts` (`0..20`) with presets `Disabled (0)`, `3 (Default)`, `5`, `10`, and `FieldHelpHint` anchored to `/docs/how-agent-leases-and-secret-scanning-work#per-issue-rework-loop-circuit-breaker`.
- Per-hook `max_rework_attempts` override (`Inherit`, `Disabled (0)`, `3`, `5`, `10`) inside `AttachHookDialog.tsx` Advanced Hook Settings.
- `DefaultWorkflowHooksStudio.tsx` allows `min={0}` (including `0` Disabled) for template `max_rework_attempts`.
