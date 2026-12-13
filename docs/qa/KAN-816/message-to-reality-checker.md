## Turn-1 Primary Source Files

Inspect these primary non-`docs/qa/` files directly via `repo_read_file` on Turn 1:

| File | Exact HEAD Line Range | Role |
| :--- | :--- | :--- |
| `kanban/api/v1/schemas/public_share.py` | `L579-L644, L649-L658` | Primary Source |
| `kanban/services/public_share_service.py` | `L27-L33, L97-L107, L2048-L2228, L2238-L2267` | Primary Source |
| `kanban/tests/api/test_sec_pubshr_003.py` | `L1-L376` | Test |

---

# Reality-Checker Forensic Orientation: KAN-816 (`SEC-PUBSHR-003`)

## Summary of Additive Fix (`CWE-200`)

`KAN-816` replaces untyped `dict[str, Any]` filter and display serialization on `GET /api/v1/public/shares/{token}/views` with strict positive-allowlist Pydantic models (`extra="forbid"`) and positive visibility filtering, preventing internal principal UUIDs and unscrubbed JSON metadata from crossing the unauthenticated boundary:

1. **Strict Positive-Allowlist Pydantic Schemas (`kanban/api/v1/schemas/public_share.py`):**
   - Added `PublicShareSavedViewFilters` (`extra="forbid"`, allowlisting bounded `state_ids`, `state_groups`, `priority_ids`, `label_ids`, `label_match`, `cycle_ids`, `module_ids`, date bounds, `overdue_only`, `blocked`, and `search_query` up to 200 chars; completely omitting `assignee_ids`, `created_by_ids`, `reporter_ids`, `gate_status`, `include_archived`, `parent_issue_id`, and `has_free_text_assignee`).
   - Added `PublicShareSavedViewDisplayProps` (`extra="forbid"`, allowlisting bounded UI display booleans and allowlisted `visible_columns`; completely omitting `full_filters` and arbitrary extra JSON keys).
   - Updated `PublicShareSavedView.filters` and `PublicShareSavedView.display_props` to use `PublicShareSavedViewFilters` and `PublicShareSavedViewDisplayProps`.

2. **Fail-Closed Query Allowlist & Service Scrubber (`kanban/services/public_share_service.py`):**
   - Replaced the `View.visibility != "private"` denylist in `list_public_views` with the explicit positive allowlist `View.visibility.in_(_ALLOWED_PUBLIC_VIEW_VISIBILITIES)` (`("project",)`), excluding both `private` and `workspace` views from project-scoped shares.
   - Added `_sanitize_public_view_filters`, `_sanitize_public_view_display_props`, `_sanitize_public_group_axis`, `_coerce_uuid_list`, and `_coerce_str_bound` to safely scrub `filters_json` and `display_props_json` (including `full_filters` persisted by authenticated `POST /views`), strip `cycle_ids`/`module_ids`/`show_cycle`/`show_module`/columns/grouping axes whenever `cycles`, `modules`, or `show_assignees` are disabled, never emit internal principal UUIDs regardless of `show_assignees`, and safely ignore malformed JSON fields without `500` errors.

## Merge & Specialist Gate Notes

- Branch `fix/KAN-816-public-views-scrubbing` is stacked directly on `fix/KAN-783-public-share-archived-filter` (`7f66f48e`), so `docs/qa/KAN-816/git-diff.patch` (`git diff 7f66f48e..HEAD`) contains strictly KAN-816 hunks.
- Visual browser screenshots: `N/A - Non-UI Ticket (zero frontend component/style changes)`.
