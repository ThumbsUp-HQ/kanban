## Turn-1 Primary Source Files

Inspect these primary non-`docs/qa/` files directly via `repo_read_file` on Turn 1:

| File | Exact HEAD Line Range | Role |
| :--- | :--- | :--- |
| `kanban/services/search.py` | `L65-L1008` | Primary Source |
| `kanban/services/synaptic_rescorer.py` | `L19-L26, L39-L45, L311-L330, L334-L346, L393-L444` | Primary Source |
| `kanban/tests/api/test_sec_domain_004.py` | `L1-L899` | Test |
| `kanban/tests/services/test_synaptic_search.py` | `L211-L1290` | Test |

---

# KAN-818 Reality-Checker Verification Packet (SEC-DOMAIN-004)

- **Ticket:** `KAN-818` (`[SEC-DOMAIN-004][HIGH] Explicit-Deny ACL Bypass (EXISTS vs BIT_OR) and Workspace Context Overwrite in Hybrid Search and Synaptic Rescoring`, `CWE-863`)
- **Branch:** `fix/KAN-818-search-synaptic-deny-precedence` (branched from `22393015`)
- **Visual Browser Screenshots:** `N/A - Non-UI Ticket (zero frontend component/style changes)`

## Summary of Implemented Controls

1. **Explicit-Deny BIT_OR Aggregation & Capabilities Filtering (`kanban/services/synaptic_rescorer.py`, `kanban/services/search.py`):**
   - Replaced vulnerable `EXISTS (...)` ACL checks in `_hydrate_object_candidates()` (`search.py`) and `spread_synaptic_activation()` (`synaptic_rescorer.py`) with `BIT_OR` deny-precedence aggregation (`(COALESCE(BIT_OR(era.allow_mask), 0) & (~COALESCE(BIT_OR(era.deny_mask), 0)) & 1) = 1`) over `app_effective_principal_set_for(:p_id)` (plus `obj.workspace_id = :ws_id` in `spread_synaptic_activation`), closing Group A ALLOW + Group B / Direct DENY bypasses.
   - Added shared helper `filter_authorized_object_ids()` in `kanban/services/synaptic_rescorer.py` delegating to `evaluate_capabilities()` (`kanban/security/permissions.py`), enforcing OBO `agent_principal_id` intersection, `CredentialBoundary` project allowlist & capability mask, `ephemeral_project_id` confinement, and `token_scopes` VIEW check across `_hydrate_object_candidates`, `_execute_hybrid_search_core` pre-fetched lexical candidates, and `spread_synaptic_activation` neighbor discovery.
2. **Active RLS Workspace Preservation (`kanban/services/search.py`, `kanban/services/synaptic_rescorer.py`):**
   - Removed unconditional `set_config('app.principal_id', ...)` / `set_config('app.workspace_id', ...)` calls from `_execute_hybrid_search_core()` and `spread_synaptic_activation()` that previously overwrote `X-KB-Scope-Workspace`.
   - Added `_resolve_active_workspace_id()` in `kanban/services/search.py` (reading `session.info["rls_context"].workspace_id` -> `current_setting('app.workspace_id', true)` -> `caller.workspace_id`) and passed `active_ws_id` across vector query, candidate hydration, and synaptic spreading.
3. **Tests & Fixture Alignment (`kanban/tests/api/test_sec_domain_004.py`, `kanban/tests/services/test_synaptic_search.py`):**
   - Added 4 self-contained `kanban_app` FORCE RLS + service tests in `kanban/tests/api/test_sec_domain_004.py` covering positive hybrid/synaptic parity, Group ALLOW + DENY / OBO / CredentialBoundary / ephemeral / X-KB-Scope-Workspace closure, standalone/production parity + GUC fallbacks, and multi-hop / empty-input / board-triage pagination boundaries.
   - Updated legitimate `PrincipalContext` fixtures in `kanban/tests/services/test_synaptic_search.py` to specify `token_scopes=("session",)` matching `evaluate_capabilities` fail-closed semantics.

## Verification Summary (Observed Locally)

- Targeted security suite: `pytest kanban/tests/api/test_sec_domain_004.py -q -W error` -> `4 passed in 3.28s` (0 warnings).
- Search & synaptic regression suite (`test_sec_domain_004.py`, `test_search.py`, `test_synaptic_search.py`, `test_predicate_compiler_fts_hnsw.py`): `35 passed in 21.31s` (`-q -W error`, 0 warnings).
- Branch+statement coverage (`docs/qa/KAN-818/unit-test-results.txt`): `kanban/services/search.py` `96%`, `kanban/services/synaptic_rescorer.py` `97%`, `kanban/tests/api/test_sec_domain_004.py` `100%`, combined `97%`.
- Static gates (`docs/qa/KAN-818/build-check.txt`): `ruff check .`, `ruff format --check .`, `mypy`, `lint-imports`, and `python -m scripts.check_no_dashes --all` all exit `0`.
