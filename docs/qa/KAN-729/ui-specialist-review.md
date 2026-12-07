# UI Specialist Review - KAN-729 (`SEC-PUBSHR-001`)

- **Ticket:** KAN-729 (`[SEC-PUBSHR-001][CRITICAL] Unauthenticated CPU, Memory, and Database DoS Amplification on Analytics, List, and Attachment Endpoints`)
- **Commit Reviewed:** `a295319f` (merged on `main`)
- **Reviewer:** UI Designer (`ui-designer` subagent, Mandatory API + UI Dual Specialist Gate)
- **Verdict:** **APPROVED**

## Scope & Frontend Diff Audit
- **Frontend files modified:** None (`0` files under `kanban/web/`).
- **Backend & DB files modified:** `database/migrations/versions/p6_42_attachment_references.py`, `database/migrations/sql/p6_42_attachment_references.{up,down}.sql`, `database/models/attachment_references.py` (and exports), `kanban/api/v1/public_shares.py`, `kanban/services/public_share_service.py`, plus tests.
- Zero visual, component, CSS, responsive layout, or WCAG AA accessibility regressions.

## Public Share Portal (`kanban/web/src/features/public-share/publicShareApi.ts`) Compatibility Verification
1. **Unchanged Wire DTO Shapes Across All 9 Portal Endpoints:**
   - `publicShareApi.ts` (`fetchPublicShareIssues`, `fetchPublicShareComments`, `fetchPublicShareHistory`, `fetchPublicShareCycles`, `fetchPublicShareModules`, `fetchPublicShareDocs`, `fetchPublicShareStickies`, `fetchPublicShareViews`, `fetchPublicShareAnalytics`) invokes every `/api/v1/public/shares/{token}/*` endpoint using default query parameters with `credentials: 'omit'`.
   - Adding bounded `limit` / `offset` parameters (`default=200, max=500` for lists; `default=50, max=100` for docs; `max_offset=50000`) and capping `/analytics` trials (`min=10, default=2000, max=5000`, with 30-second server-side LRU caching) preserves 100% of existing response schemas (`PublicShareIssueListResponse`, `PublicShareCommentListResponse`, `PublicShareHistoryListResponse`, `PublicShareCycleListResponse`, `PublicShareModuleListResponse`, `PublicShareDocListResponse`, `PublicShareStickyListResponse`, `PublicShareSavedViewListResponse`, `PublicShareAnalyticsResponse`).
2. **Attachment Reference Tracking & Rate-Limit Header Parity:**
   - Replacing unindexed `ILIKE` scans with the indexed `attachment_references` table (`extract_attachment_reference_ids`) preserves full `URI-02` (`attachment://`, `attachment://att_`, `/api/v1/attachments/`, `/api/v1/public/shares/{token}/attachments/`) rendering compatibility in public shared issues, comments, docs, pages, and stickies.
   - Stricter per-IP and per-token rate limits preserve `PUBLIC_SHARE_HEADERS` (`X-Robots-Tag: noindex, nofollow, noarchive`, etc.) on `429` / `503` responses and return canonical RFC 7807 `422 INVALID_PARAMETER` on out-of-range pagination values.

## Verdict
**APPROVED** - Commit `a295319f` introduces zero frontend regressions and maintains 100% DTO and UX compatibility across the anonymous `/share/:token` public share portal.
