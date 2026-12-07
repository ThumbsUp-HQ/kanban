# API Specialist Review - KAN-818 (SEC-DOMAIN-004)

- **Reviewer:** Backend Architect (API Specialist Gate)
- **Ticket:** `KAN-818` (`[SEC-DOMAIN-004][HIGH] Hybrid Search & Synaptic Graph Rescoring Bypass Deny Masks, OBO Agent Intersection & CredentialBoundary Project/Workspace Confinement`)
- **Commit Reviewed:** `c0d3c246` (`main`)
- **Verdict:** **APPROVED**

## Scope & Files Audited
- [kanban/services/search.py](file:///home/adamoutler/kanban/kanban/services/search.py)
- [kanban/services/synaptic_rescorer.py](file:///home/adamoutler/kanban/kanban/services/synaptic_rescorer.py)
- [docs/qa/KAN-818/git-diff.patch](file:///home/adamoutler/kanban/docs/qa/KAN-818/git-diff.patch)
- [docs/qa/KAN-818/unit-test-results.txt](file:///home/adamoutler/kanban/docs/qa/KAN-818/unit-test-results.txt)
- [docs/qa/KAN-818/build-check.txt](file:///home/adamoutler/kanban/docs/qa/KAN-818/build-check.txt)

## Architecture & Security Evaluation

1. **Workspace Context Integrity (`_resolve_active_workspace_id`):**
   - `kanban/services/search.py` introduces `_resolve_active_workspace_id(session, caller)` which reads the active transaction-bound workspace from `session.info["rls_context"].workspace_id` or `current_setting('app.workspace_id', true)` rather than overwriting `app.workspace_id` back to `caller.workspace_id`.
   - `spread_synaptic_activation()` in `kanban/services/synaptic_rescorer.py` removes the `set_config` workspace clobber and scopes graph traversal explicitly with `obj.workspace_id = :ws_id`. This preserves `X-KB-Scope-Workspace` isolation and prevents cross-workspace leakage during hybrid search and synaptic spreading.

2. **Explicit Deny-Mask Precedence (`BIT_OR` Aggregation):**
   - Both `_hydrate_object_candidates()` in `kanban/services/search.py` and `spread_synaptic_activation()` in `kanban/services/synaptic_rescorer.py` replace the fail-open `EXISTS (SELECT 1 FROM effective_resource_access ...)` check with `BIT_OR` aggregation over `app_effective_principal_set_for(:p_id)`:
     `(COALESCE(BIT_OR(era.allow_mask), 0) & (~COALESCE(BIT_OR(era.deny_mask), 0)) & 1) = 1`.
   - Explicit denies now unconditionally override group or inherited allow grants in SQL before hydration or synaptic activation.

3. **OBO Agent Intersection & `CredentialBoundary` Confinement:**
   - `kanban/services/synaptic_rescorer.py` adds `filter_authorized_object_ids(session, caller, object_ids)`, delegating per-object verification to `evaluate_capabilities(session, caller, oid)` (enforcing OBO agent intersection, project allowlists, and capability masks).
   - `_execute_hybrid_search_core()`, `_hydrate_object_candidates()`, and `spread_synaptic_activation()` all filter lexical candidates, hydrated objects, and synaptic neighbors through `filter_authorized_object_ids(...)`, eliminating secondary bypass paths via lexical prefetch or 1-hop/2-hop graph links.

4. **API Wire Contract & Backward Compatibility:**
   - Zero breaking changes to REST or MCP search response schemas or error payloads.

## Verification & Quality Gates
- **Targeted Security Suite (`test_sec_domain_004.py`):** `4 passed in 3.28s`
- **Search & Synaptic Regression Suite:** `35 passed in 21.31s`
- **Coverage:** `kanban/services/search.py` **96%** (`660` stmts, `236` branches), `kanban/services/synaptic_rescorer.py` **97%** (`236` stmts, `64` branches), `test_sec_domain_004.py` **100%**, combined **97%**.
- **Static Gates (`build-check.txt`):** `ruff check .`, `ruff format --check .` (`3791` files), `mypy` (`1583` files), `lint-imports` (`2 kept, 0 broken`), `check_no_dashes --all` - all passed with exit code `0`.
