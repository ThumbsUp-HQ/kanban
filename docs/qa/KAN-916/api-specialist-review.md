# API Specialist Review - KAN-916 (`[KB-PERF-STICKIES-01]`)

- **Ticket:** `KAN-916` (`[KB-PERF-STICKIES-01] Batch stickies listing hydration & cap project limit <= 500`)
- **Status:** `Pending` (API route query-param gate for `GET /api/v1/projects/{project_ref}/stickies` and batch hydration)
- **Changed API/Service Surfaces:**
  - `kanban/api/v1/stickies.py` (`L29-L51`): added `limit: Annotated[int, Query(ge=1, le=500)] = 200` on `GET /projects/{project_ref}/stickies`.
  - `kanban/services/stickies.py` (`L293-L610`, `L743-L833`): added `_build_sticky_responses_batch`, `_batch_resolve_promoted_doc_summaries`, `_batch_evaluate_sticky_capabilities`, `_is_batch_principal_active`, `_passes_scope_confinement`, `_boundary_allows_workspace`, and `_assemble_sticky_response`; updated `list_project_stickies` and `list_workspace_stickies`.
  - `kanban/tests/api/test_stickies.py` (`L773-L1270`): added constant-query-count (`N=2` vs `N=10`, `<= 25` total SQL queries, `>= 3` promoted stickies), `DENY`/OBO/restricted-`Doc`/ephemeral/`CredentialBoundary` parity, `limit=501 -> 422`, and service edge-branch tests.

Verdict: Pending
