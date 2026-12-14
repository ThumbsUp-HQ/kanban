## Turn-1 Primary Source Files

Inspect these primary non-`docs/qa/` files directly via `repo_read_file` on Turn 1:

| File | Exact HEAD Line Range | Role |
| :--- | :--- | :--- |
| `kanban/services/issue_archive.py` | `L13-L35, L149-L244` | Primary Source |
| `kanban/services/issue_move.py` | `L13-L15, L235-L270` | Primary Source |
| `kanban/services/issue_provenance.py` | `L22-L24, L132-L162` | Primary Source |
| `kanban/auth/mfa/policy.py` | `L22-L33, L243-L366` | Centralized AAL2 Helper |
| `kanban/auth/mfa/__init__.py` | `L5-L43` | Package Export |
| `kanban/tests/api/test_issue_provenance.py` | `L7, L475-L482, L594-L601, L714-L722` | Legacy Test Alignment |
| `kanban/tests/api/test_sec_domain_015.py` | `L1-L1575` | Security Regression Suite |

---

# KAN-670 (SEC-DOMAIN-015) Verification Guide for Reality-Checker (Round-2 Remediation)

## Summary of Security Hardening & Round-2 Fixes

KAN-670 closes `SEC-DOMAIN-015` (`CWE-117` / AAL2 expiry bypass) across `issue_archive.py`, `issue_move.py`, `issue_provenance.py`, and `kanban/auth/mfa/policy.py`, including all Round-2 API Specialist Gate remediations:

1. **Unarchive Audit-Log Spoofing Closure & Reason Sanitization (`kanban/services/issue_archive.py`):**
   - In `unarchive_issue`, passing `admin_override=True` verifies `app_principal_has_role(:project_id, ARRAY['PROJECT_ADMIN', 'WORKSPACE_ADMIN', 'SERVER_ADMIN'])` before allowing the unarchive or writing `payload["admin_override"] = True`.
   - Non-admin callers holding `Capability.EDIT` and `issue:archive` passing `admin_override=True` are rejected fail-closed with `403 ProblemException` (`code="INSUFFICIENT_CAPABILITY"`), leaving `objects.archived_at` intact and emitting zero `ISSUE_UNARCHIVED` activity records.
   - Added `_normalize_unarchive_reason(reason)`: optional `reason` (`None` or stripped-empty strings omit `payload["reason"]` without regression) is sanitized via `normalize_plain_text`, translates `ContentNormalizeError` / `UnicodeEncodeError` to `422 INVALID_CONTENT`, and enforces `<= 500` characters (`422 REASON_TOO_LONG`), preventing CWE-117 control-char/BiDi injection and uncaught `500` `ActivityPayloadTooLarge` errors.

2. **Centralized AAL2 Freshness Verification & Headless `kb_adm_*` Compatibility (`kanban/auth/mfa/policy.py`, `kanban/services/issue_move.py`, `kanban/services/issue_provenance.py`):**
   - `require_aal2_freshness` and `_validate_aal2_timestamps` enforce:
     - `CredentialBoundary` provenance (`surface == "admin"` and `has_aal2_provenance == True`) for MCP/API-key callers (`403 AAL2_REQUIRED`).
     - `caller.aal_level >= 2` (`403 AAL2_REQUIRED`).
     - Interactive session sliding-window and absolute-cap verification via `kb_auth.session_touch_aal2(:sid, :idle, 14400, FALSE)` when `caller.session_id is not None` (`403 AAL2_STALE` on idle >900s, absolute >14400s, NULL timestamp, or revoked session).
     - Headless `kb_adm_*` admin API keys (`is_mcp_credential` or `credential_boundary` with `surface == "admin"` and `has_aal2_provenance == True`, `aal_level >= 2`, `session_id is None`) pass cleanly when `aal2_verified_at is None` (matching `SessionCookieResolver._resolve_subject_token` and `require_admin_aal2`), while still rejecting if `aal2_verified_at` or `aal2_expires_at` IS populated and expired (`403 AAL2_STALE`). Non-MCP/non-bounded callers with `session_id is None` and `aal2_verified_at is None` still fail closed with `403 AAL2_STALE`.
   - `issue_move.py` and `issue_provenance.py` also translate `ContentNormalizeError` / `UnicodeEncodeError` from `normalize_plain_text` into `422 INVALID_CONTENT`.

## Test Coverage & Verification Scope

- **Combined Regression & Coverage Run (`docs/qa/KAN-670/unit-test-results.txt`, `-W error`):** `35 passed in 43.64s` (`0` warnings) across `test_sec_domain_015.py`, `test_issue_archive.py`, `test_issue_move.py`, `test_issue_provenance.py`, `test_aal2_policy.py`, and `test_websudo_sliding_aal2.py`:
  - `kanban/auth/mfa/policy.py`: `99%` (`217` stmts, `0` miss, `106` branch, `3` brpart)
  - `kanban/services/issue_archive.py`: `100%` (`80` stmts, `0` miss, `24` branch, `0` brpart)
  - `kanban/services/issue_move.py`: `99%` (`129` stmts, `1` miss, `38` branch, `1` brpart)
  - `kanban/services/issue_provenance.py`: `100%` (`98` stmts, `0` miss, `26` branch, `0` brpart)
  - `TOTAL`: `99%` (`524` stmts, `1` miss, `194` branch, `4` brpart)
- **Additional Regression Suite (`-W error`):** `26 passed in 16.25s` across `test_sec_domain_007.py`, `test_sec_auth_001.py`, `test_sec_auth_002.py`, `test_sec_auth_003.py`, `test_workspace_admin_project_rbac.py`, and `test_issue_patch_etag_parity.py`.
- **Static Gates (`docs/qa/KAN-670/build-check.txt`):** `ruff check .`, `ruff format --check .`, `mypy` (1712 files), `lint-imports` (2 kept / 0 broken), `check_no_dashes --all`, and `check-migrations --static-only` all exited `0`.

## Notes on Proof Artifacts

- Visual browser screenshots: `N/A - Non-UI Ticket (zero frontend component/style changes)`.
