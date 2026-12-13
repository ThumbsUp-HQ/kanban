## Turn-1 Primary Source Files

Inspect these primary non-`docs/qa/` files directly via `repo_read_file` on Turn 1:

| File | Exact HEAD Line Range | Role |
| :--- | :--- | :--- |
| `database/migrations/sql/p6_42_attachment_references.down.sql` | `L1-L33` | Migration |
| `database/migrations/sql/p6_42_attachment_references.up.sql` | `L1-L343` | Migration |
| `database/migrations/versions/p6_42_attachment_references.py` | `L1-L28` | Migration |
| `database/models/__init__.py` | `L9-L15, L134-L140` | Primary Source |
| `database/models/attachments.py` | `L122-L169` | Primary Source |
| `database/tests/migrations/test_p6_42_attachment_references_migration.py` | `L1-L24` | Test |
| `kanban/api/v1/public_shares.py` | `L30-L707` | Primary Source |
| `kanban/services/public_share_service.py` | `L21-L2610` | Primary Source |
| `kanban/tests/api/test_sec_pubshr_001.py` | `L1-L856` | Test |

---

# Reality-Checker Forensic Orientation: KAN-729 (`SEC-PUBSHR-001`)

## Summary of Additive Fix (`CWE-400`)

`KAN-729` hardens the unauthenticated public project share surface against unauthenticated CPU, memory, and database DoS amplification without modifying any response DTO schemas or breaking legitimate `/share/:token` viewing capabilities:

1. **Bounded `/analytics` Monte Carlo Execution, Rate Limiting, and Server-Side TTL Cache:**
   - Reduced maximum `trials` on `GET /api/v1/public/shares/{token}/analytics` (`kanban/api/v1/public_shares.py`) from `50000` to `5000` (`PUBLIC_SHARE_ANALYTICS_MAX_TRIALS = 5000`, default `2000`), enforced at both FastAPI `Query` validation and `svc.get_public_analytics` (`_validate_public_analytics_params`).
   - Added stricter per-IP (`PUBLIC_SHARE_ANALYTICS_IP`: 15 req / 60s) and per-token (`PUBLIC_SHARE_ANALYTICS_TOKEN`: 30 req / 60s, keyed by normalized SHA-256 token digest) sliding-window rate limiters on `/analytics`, plus a per-token read limit (`PUBLIC_SHARE_READ_TOKEN`: 300 req / 60s) on `public_router`, preserving `Retry-After` and all `PUBLIC_SHARE_HEADERS` (`Referrer-Policy: no-referrer`, `Cache-Control: no-store, max-age=0`, `X-Robots-Tag: noindex, nofollow, noarchive`) on `429`/`503`.
   - Added a bounded short-lived server-side TTL cache (`_PUBLIC_ANALYTICS_CACHE`: 30s TTL, max 256 LRU entries, keyed on `(workspace_id, project_id, share_id, window_days, horizon_days, target_items, trials, seed)`) inside `get_public_analytics` after live token resolution and feature-toggle enforcement, and replaced the full-project `canonical_key` scan with `ObjectRecord.canonical_key.in_(candidate_keys)`.

2. **Explicit SQL `LIMIT`/`OFFSET` Pagination Across All List Endpoints + SQL `GROUP BY` Counts:**
   - Added `limit` and `offset` `Query` bounds and service-layer `_validate_list_pagination` checks plus `.limit(limit).offset(offset)` clauses across `/issues/{issue_key}/comments`, `/issues/{issue_key}/history`, `/cycles`, `/modules`, `/docs` (`limit <= 100`, nested `Page` query capped at `PUBLIC_SHARE_DOC_PAGES_MAX_PER_REQUEST = 500`), `/stickies`, `/views`, and `offset` on `/issues`, keeping all existing `PublicShare*ListResponse` wire DTO shapes intact.
   - Replaced Python row-by-row counting loops in `list_public_cycles` and `list_public_modules` with SQL `GROUP BY` + `func.count(...)` / `func.count(...).filter(WorkflowState.state_group == "completed")`.
   - Scoped `list_public_issue_history` cycle name resolution (`_load_history_cycle_names`) strictly to cycle UUIDs present in the paginated `act_rows`.

3. **Indexed Attachment Reference Tracking (`attachment_references` Table + Triggers):**
   - Added Alembic migration `p6_42_attachment_references` (`database/migrations/versions/p6_42_attachment_references.py`, `.up.sql`, `.down.sql`, and `AttachmentReference` ORM model in `database/models/attachments.py`) with `FORCE ROW LEVEL SECURITY`, composite primary key `(attachment_id, source_type, source_id)`, B-tree index `(project_id, attachment_id, source_type)`, automatic maintenance triggers (`AFTER INSERT OR UPDATE OR DELETE`) on `issues`, `issue_comments`, `docs`, `pages`, and `stickies`, and backfill of active `URI-02` references.
   - Replaced all 5 unindexed `ILIKE '%%'` scans in `_is_attachment_actively_referenced` (`kanban/services/public_share_service.py`) with a single indexed query on `AttachmentReference` followed by `_has_live_attachment_source` liveness checks against `ObjectRecord.deleted_at.is_(None)`.

## Merge & Specialist Gate Notes

- Branch `fix/KAN-729-public-share-dos-bounds` is stacked cleanly on `main` (`22393015`), so `p6_42_attachment_references` sets `down_revision = "p6_41_harden_email_automerge_and_switch"`. When `@merge-ci` merges onto current `main` (which includes `p6_42_harden_outbox_rls_and_replay` from `KAN-748`), `down_revision` and `test_p6_42_attachment_references_migration.py` should be linearized cleanly onto the latest `main` head.
- Visual browser screenshots: `N/A - Non-UI Ticket (zero frontend component/style changes)`.
