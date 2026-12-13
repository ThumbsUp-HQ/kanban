## Turn-1 Primary Source Files

Inspect these primary non-`docs/qa/` files directly via `repo_read_file` on Turn 1:

| File | Exact HEAD Line Range | Role |
| :--- | :--- | :--- |
| `kanban/api/deps.py` | `L5-L15, L217-L273, L281-L291, L298-L438, L454-L466` | Primary Source |
| `kanban/api/v1/admin/link_auditor.py` | `L7-L21, L39-L50, L57-L65, L92-L103, L115-L126` | Primary Source |
| `kanban/api/v1/admin/workspace_settings.py` | `L18-L597` | Primary Source |
| `kanban/tests/api/test_sec_rbac_009.py` | `L1-L686` | Test |

---

# Verification Proof Packet - KAN-742 (SEC-RBAC-009, CWE-639)

## Executive Summary
Closed `SEC-RBAC-009` (`CWE-639`, High) across `kanban/api/deps.py`, `kanban/api/v1/admin/workspace_settings.py`, and `kanban/api/v1/admin/link_auditor.py` (branched cleanly from `fix/KAN-822-scope-workspace-admin-aal2` at `05d53779`) with zero loss of existing functionality.

## Requirement-to-Proof Mapping

| Requirement | Implementation Location | Verification Proof |
| :--- | :--- | :--- |
| 1. Bind active scoped workspace on session metadata in `get_rls_session` and clean up on exit | `kanban/api/deps.py` (`get_rls_session`) | `test_sec_rbac_009.py::test_cat4_*` verifies `session.info["scoped_workspace_id"]` matches resolved workspace inside request and is popped on exit |
| 2. Unify admin workspace verification and synchronize `caller.workspace_id` to verified active RLS workspace (rejecting metadata/GUC drift `403 WORKSPACE_SCOPE_MISMATCH`) | `kanban/api/deps.py` (`require_verified_workspace_admin`, `_resolve_session_rls_workspace_id`, `ensure_verified_workspace_id`) | `test_sec_rbac_009.py::test_cat2_*`, `test_cat3_*`, `test_cat4_*` verify synced `caller.workspace_id`, metadata/PG GUC mismatch rejection (`403 WORKSPACE_SCOPE_MISMATCH`), and seed-session fallback (`403 INSUFFICIENT_CAPABILITY`) |
| 3. Enforce verified workspace alignment in `workspace_settings.py` and `link_auditor.py` guards and handlers | `kanban/api/v1/admin/workspace_settings.py` (`require_workspace_or_server_admin`, `get_workspace_settings`, `update_workspace_settings`), `kanban/api/v1/admin/link_auditor.py` (`require_workspace_or_server_admin`, `post_audit_object_links`, `get_object_link_audits`, `post_purge_object_links`) | `test_sec_rbac_009.py::test_cat1_*` & `test_cat2_*` verify WS-A `WORKSPACE_MEMBER` / WS-B `WORKSPACE_ADMIN` sending `X-KB-Scope-Workspace: <ws_b>` operates strictly in WS-B with zero audit/list/patch leakage into WS-A, and direct handler invocations with split `caller.workspace_id` fail closed `403 WORKSPACE_SCOPE_MISMATCH` |

## Test & Coverage Results (`docs/qa/KAN-742/unit-test-results.txt`)
- New tests (`-q -W error`, zero warnings): `4 passed in 2.17s` (`kanban/tests/api/test_sec_rbac_009.py`)
- Regression suite (`-q`): `136 passed in 115.58s` across 22 security, admin, auth, and realtime test suites
- Per-module branch + statement coverage: `link_auditor.py` `100%`, `workspace_settings.py` `97%`, `test_sec_rbac_009.py` `97%`, `deps.py` `81%` (`92%` combined total across all 4 files; pre-existing uncovered lines in `deps.py` are `get_optional_principal` and `PrincipalContext` scope helpers)

## Static Gates & Proof Artifacts
- `docs/qa/KAN-742/build-check.txt`: all 6 static gates (`ruff check .`, `ruff format --check .`, `mypy`, `lint-imports`, `check_no_dashes --all`, `check-migrations --static-only`) exit `0`
- `docs/qa/KAN-742/contract-sample.json`: captured happy-path cross-workspace response sample and rejected `403` split-brain payload
- `docs/qa/KAN-742/changed-files-manifest.txt`: `sha256sum -c` verified clean across all modified files and proof artifacts
