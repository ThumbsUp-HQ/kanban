### UI/UX & Contract Specialist Review - KAN-983 (`feat/KAN-983` @ `b99c19029`, impl `d6ff5d5e1`)

**Screenshots:** N/A - Non-UI Backend & MCP Ticket

**Scope Inspected:**
- `docs/qa/KAN-983/git-diff.patch`
- `docs/qa/KAN-983/primary-source-excerpts.md`

**Findings:**
1. **`IssueResponse` Contract for `KAN-984` UI (`BoardCard`, `GateStatusPill`, `IssueHeader`, `IssueSurface`):**
   - Exposes all 4 fields cleanly: `rework_rejection_streak` (`int >= 0`), `rework_tripped_at` (`datetime | None`), `rework_max_attempts` (`0..20`, `0 = disabled`), and `rework_remaining_attempts` (`int | None`, `null` when disabled, `0` when locked).
   - Populated consistently in both `serialize_issue` and `serialize_issues_batch`.
   - All 4 fields are hashed into `compute_issue_etag`, ensuring ETag/UI cache invalidation stays accurate when streak, cap, or lock state changes.
2. **Countdown Warning Grammar (`format_rework_countdown_warning`):**
   - Singular (`remaining == 1`): `"This ticket will become locked, requiring human intervention, in 1 more failed attempt"` (exact match).
   - Plural (`remaining > 1`): `"This ticket will become locked, requiring human intervention, in {remaining} more failed attempts"` (exact match).
   - Locked (`is_tripped` or `remaining == 0`): `"This ticket is now locked and requires human intervention to clear"` (exact match).
   - Disabled (`max_attempts <= 0`): returns `None` cleanly (and `format_veto_comment` omits `> Warning:` when `None`).
3. **Bounds & Effective Config (`ProjectResponse` / `WorkflowHookResponse`):**
   - `ProjectCreate`, `ProjectPatch`, and `ProjectResponse` expose `default_max_rework_attempts` (`ge=0, le=20`, default `3`).
   - `WorkflowHookCreateRequest` / `WorkflowHookUpdateRequest` / `WorkflowHookResponse` expose `max_rework_attempts` (`None` = inherit, `0` = disabled, `1..20` = limit) plus `effective_max_rework_attempts`, with `model_fields_set` preserving omitted vs explicit `null` PATCH semantics.
   - `resolve_effective_max_rework_attempts` checks `isinstance(..., int) and not isinstance(..., bool)` so `0` is never treated as falsy.
   - `DefaultWorkflowHookCreateRequest` / `DefaultWorkflowHookUpdateRequest` allow `ge=0, le=20`.
4. **Reset Audit Note & MCP Propagation:**
   - `ResetReworkBreakerRequest` accepts optional scrubbed `note` (max 500 chars) logged on reset activity.
   - `REWORK_LOOP_LIMIT_EXCEEDED` is mapped in `mcp/errors.py` and `mcp/internal_client.py`, and rejected `complete_work` / `transition_ticket` receipts forward `rework_*` fields cleanly.

**Verdict:** **`APPROVED`**
