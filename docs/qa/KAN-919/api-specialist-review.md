# API & Security Specialist Review: KAN-919 (commit `519c540302e7356a8e3de07795c284ec5a8bb9cb`)

## Verified Source Citations
- `kanban/services/realtime_outbox.py:634-655`: `sticky_payload` sets authoritative `id`, `activity_event_type`, and `actor_label`, excludes `("id", "key", "issue_key", "project_key", "activity_event_type", "actor_label")` when unpacking `**raw_payload`, and assigns resolved `project_id` (`:652-653`) and `project_key` (`:654-655`).
- `kanban/services/realtime_outbox.py:690-701`: `outbox_payload` applies the matching exclusion tuple `("key", "issue_key", "project_key", "activity_event_type", "actor_label")` before assigning resolved `project_id`, `to_state_id`, and `to_state_name`.
- `kanban/tests/realtime/test_board_activity_outbox_events.py:896-947`: `test_sticky_outbox_payload_cannot_be_spoofed_by_raw_payload` asserts caller-supplied `id`, `key`, `issue_key`, `project_key`, `project_id`, `activity_event_type`, and `actor_label` cannot override authoritative fields while benign `color` is preserved.

## Informational Note (Non-Blocking)
- In `sticky_payload` (`kanban/services/realtime_outbox.py:642-649`), `"project_id"` is not listed in the exclusion tuple (it is overwritten at `:653` when `sticky_project_id is not None`). Adding `"project_id"` to both exclusion tuples prevents a caller-supplied value from leaking through if project resolution ever returns `None`.

**Verdict:** `APPROVED`
