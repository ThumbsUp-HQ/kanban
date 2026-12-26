# UI / UX Specialist Review - KAN-916 (`[KB-PERF-STICKIES-01]`)

- **Ticket:** `KAN-916` (`[KB-PERF-STICKIES-01] Batch stickies listing hydration & cap project limit <= 500`)
- **Status:** `Pending` (API route query-param gate: `GET /api/v1/projects/{project_ref}/stickies` `limit` default `200`, max `500`; zero frontend UI files modified)
- **Notes:**
  - `StickyResponse` and `StickyList` payloads, `sort_rank COLLATE "C"` ordering on project stickies, and keyset cursor pagination on workspace stickies remain unchanged.
  - Zero files under `kanban/web/` were modified; awaiting specialist review of API query-param alignment.

Verdict: Pending
