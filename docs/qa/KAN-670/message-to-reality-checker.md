## Turn-1 Primary Source Files

Inspect these primary non-`docs/qa/` files directly via `repo_read_file` on Turn 1:

| File | Exact HEAD Line Range | Role |
| :--- | :--- | :--- |
| `kanban/services/issue_archive.py` | `L9, L148-L206` | Primary Source |
| `kanban/services/issue_move.py` | `L13, L35, L235-L240` | Primary Source |
| `kanban/services/issue_provenance.py` | `L22, L35, L132-L137` | Primary Source |
| `kanban/auth/mfa/policy.py` | `L22-L33, L243-L358` | Centralized AAL2 Helper |
| `kanban/auth/mfa/__init__.py` | `L5-L43` | Package Export |
| `kanban/tests/api/test_issue_provenance.py` | `L7, L475-L482, L594-L601, L714-L722` | Legacy Test Alignment |
| `kanban/tests/api/test_sec_domain_015.py` | `L1-L1129` | Security Regression Suite |

---

# KAN-670 (SEC-DOMAIN-015) Verification Guide for Reality-Checker

## Summary of Security Hardening

KAN-670 closes `SEC-DOMAIN-015` (`CWE-117` / AAL2 expiry bypass) across `issue_archive.py`, `issue_move.py`, and `issue_provenance.py` while preserving all existing authorized workflows and wire DTO shapes:

1. **Unarchive Audit-Log Spoofing Closure (`kanban/services/issue_archive.py`):**
   - In `unarchive_issue`, passing `admin_override=True` now verifies `app_principal_has_role(:project_id, ARRAY['PROJECT_ADMIN', 'WORKSPACE_ADMIN', 'SERVER_ADMIN'])` before allowing the unarchive or writing `payload["admin_override"] = True`.
   - Non-admin callers (even those holding `Capability.EDIT` and `issue:archive` granular permission) passing `admin_override=True` are rejected fail-closed with `403 ProblemException` (`code="INSUFFICIENT_CAPABILITY"`), leaving `objects.archived_at` intact and emitting zero `ISSUE_UNARCHIVED` activity records.
   - Non-admin unarchive with `admin_override=False` continues to succeed without setting `admin_override` in the audit payload.

2. **Centralized AAL2 Freshness Verification (`kanban/auth/mfa/policy.py`, `kanban/services/issue_move.py`, `kanban/services/issue_provenance.py`):**
   - Added centralized service-layer `require_aal2_freshness` (with `_validate_aal2_timestamps`) in `kanban/auth/mfa/policy.py`, enforcing:
     - `CredentialBoundary` provenance (`surface == "admin"` and `has_aal2_provenance == True`) for MCP/API-key callers (`403 AAL2_REQUIRED`).
     - `caller.aal_level >= 2` (`403 AAL2_REQUIRED`).
     - Interactive session sliding-window and absolute-cap verification via `kb_auth.session_touch_aal2(:sid, :idle, 14400, FALSE)` when `caller.session_id is not None` (`403 AAL2_STALE` on idle >900s, absolute >14400s, NULL timestamp, or revoked session, even if `PrincipalContext` carries raw `aal_level=2`).
     - Timestamp freshness verification (`aal2_verified_at` non-None, age <= 900s, and `aal2_expires_at` not elapsed) when `caller.session_id is None` (`403 AAL2_STALE`).
   - Replaced raw `caller.aal_level < 2` checks in `issue_move.py:_enforce_wip_limits` and `issue_provenance.py:_verify_admin_override_auth` with `await require_aal2_freshness(...)`.
   - Aligned 3 legacy unit tests in `kanban/tests/api/test_issue_provenance.py` (`test_provenance_services_validation_edge_cases`, `test_provenance_services_execution_and_trigger_guards`, `test_provenance_trigger_error_mappings`) so valid admin `PrincipalContext` fixtures include `aal2_verified_at=datetime.now(UTC)`.

## Test Coverage & Verification Scope

- **Dedicated Security Suite (`kanban/tests/api/test_sec_domain_015.py`, `-W error`):** `4 passed in 9.25s` (`0` warnings):
  - `kanban/services/issue_archive.py`: `99%` (`67` stmts, `0` miss, `20` branch, `1` brpart)
  - `kanban/services/issue_move.py`: `99%` (`126` stmts, `1` miss, `38` branch, `1` brpart)
  - `kanban/services/issue_provenance.py`: `100%` (`95` stmts, `0` miss, `26` branch, `0` brpart)
  - `TOTAL`: `99%` (`288` stmts, `1` miss, `84` branch, `2` brpart)
- **AAL2 Policy & Sliding Window Combined (`test_sec_domain_015.py` + `test_aal2_policy.py` + `test_websudo_sliding_aal2.py`, `-W error`):** `16 passed in 17.46s`, `kanban/auth/mfa/policy.py` `92%` overall (`100%` on added `_validate_aal2_timestamps` and `require_aal2_freshness`).
- **Full Regression Suite (9 test files):** `45 passed in 25.13s` across `test_sec_domain_015.py`, `test_issue_archive.py`, `test_issue_move.py`, `test_issue_provenance.py`, `test_sec_domain_007.py`, `test_aal2_policy.py`, `test_websudo_sliding_aal2.py`, `test_workspace_admin_project_rbac.py`, and `test_issue_patch_etag_parity.py`.
- **Static Gates (`docs/qa/KAN-670/build-check.txt`):** `ruff check .`, `ruff format --check .`, `mypy`, `lint-imports`, `check_no_dashes --all`, and `check-migrations --static-only` all exited `0`.

## Notes on Proof Artifacts

- Visual browser screenshots: `N/A - Non-UI Ticket (zero frontend component/style changes)`.
