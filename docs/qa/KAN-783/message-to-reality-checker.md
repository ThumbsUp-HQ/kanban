## Turn-1 Primary Source Files

Inspect these primary non-`docs/qa/` files directly via `repo_read_file` on Turn 1:

| File | Exact HEAD Line Range | Role |
| :--- | :--- | :--- |
| `database/migrations/sql/p6_43_public_share_archived_filter.down.sql` | `L1-L58` | Migration |
| `database/migrations/sql/p6_43_public_share_archived_filter.up.sql` | `L1-L59` | Migration |
| `database/migrations/versions/p6_43_public_share_archived_filter.py` | `L1-L28` | Migration |
| `database/tests/migrations/test_p6_43_public_share_archived_filter_migration.py` | `L1-L24` | Test |
| `kanban/services/public_share_service.py` | `L32-L2573` | Primary Source |
| `kanban/tests/api/test_sec_pubshr_002.py` | `L1-L824` | Test |

---

# Reality-Checker Forensic Orientation: KAN-783 (`SEC-PUBSHR-002`)

## Summary of Additive Fix (`CWE-200`)

`KAN-783` enforces `ObjectRecord.archived_at.is_(None)` (`archived_at IS NULL`) across the entire unauthenticated public project share surface without altering wire DTO schemas or legitimate active `/share/:token` viewing capabilities:

1. **Token Resolution & Session Bootstrap Fail-Closed on Archived Projects:**
   - Added linear Alembic migration `p6_43_public_share_archived_filter` (`database/migrations/versions/p6_43_public_share_archived_filter.py`, `.up.sql`, `.down.sql`) updating `kb_auth.resolve_public_share_token(BYTEA)` (`SECURITY DEFINER`, `OWNER TO kb_auth_owner`) to require `AND o.archived_at IS NULL`.
   - Added `ObjectRecord.archived_at.is_(None)` to `open_public_share_session` (`kanban/services/public_share_service.py`) so archived projects return `404 NOT_FOUND` fail-closed before any view endpoint or server-side analytics cache lookup executes.

2. **Consistent `ObjectRecord.archived_at.is_(None)` Filtering Across All Public Entity Queries & Hydrations:**
   - `_resolve_public_issue_or_404`: blocks direct sequential enumeration of archived issue keys on `/issues/{issue_key}`, `/comments`, and `/history` with `404`.
   - `_hydrate_public_issues`: filters archived parent keys, archived cycle names, and archived module tags (`parent_issue_key = None`, `cycle_name = None`, archived modules omitted).
   - `_load_history_cycle_names`: excludes archived cycle names from scrubbed issue history events.
   - `list_public_cycles` & `list_public_modules`: excludes both archived cycles/modules and archived issues inside `GROUP BY` `issue_count` / `completed_count` aggregations.
   - `list_public_docs`, `list_public_stickies`, `list_public_views`: excludes archived docs, archived nested pages, archived stickies, and archived saved views.
   - `get_public_analytics`: excludes archived issues when filtering `active_keys` for `cycle_lead_time.points` and `aging_wip.active_issues`.
   - `_is_attachment_actively_referenced` & `_has_live_attachment_source`: excludes attachments linked to archived issues (`attachment.issue_id`), unattached attachments referenced only on archived issues, comments on archived issues, archived docs, archived stickies, archived pages, or pages whose parent `Doc` is archived/deleted (via `aliased(ObjectRecord)` check on `Doc`).

## Merge & Specialist Gate Notes

- Branch `fix/KAN-783-public-share-archived-filter` is stacked directly on `fix/KAN-729-public-share-dos-bounds` (`5b7f216c`), so `docs/qa/KAN-783/git-diff.patch` (`git diff 5b7f216c..HEAD`) contains strictly KAN-783 hunks and `p6_43_public_share_archived_filter` revises `p6_42_attachment_references`. When `@merge-ci` linearizes `KAN-729` (`p6_42_attachment_references`) onto `main`, `p6_43_public_share_archived_filter` should be linearized directly onto `p6_42_attachment_references` (keeping linear single-head Alembic history).
- Visual browser screenshots: `N/A - Non-UI Ticket (zero frontend component/style changes)`.
