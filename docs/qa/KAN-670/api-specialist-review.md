# API Specialist Gate Review (Round 2) - KAN-670 (SEC-DOMAIN-015)

- **Ticket:** `KAN-670` (`[SEC-DOMAIN-015][MEDIUM] Audit-Log Spoofing on Issue Unarchive and Direct caller.aal_level Checks Bypassing Centralized AAL2 Expiry Enforcement`, `CWE-117` / `CWE-613`)
- **Evaluated Commit (`main`):** `9dad601bc2a297fac4e2f064385130fe3eb33f81` (Round-2 remediation builder commit `7cb1c171f1f668314c7e457048dd0452351d0abb`; Round-1 baseline `0990cc0675b31c7b13772ff3feaf223a4686f7fe`)
- **Reviewer Role:** `backend-architect` (Native Custom Subagent - API Specialist Gate)
- **Verdict:** `APPROVED`

---

## 1. Files Inspected Directly from Disk

- `kanban/auth/mfa/policy.py` (`L1-L638`, specifically `_validate_aal2_timestamps` at `L243-L297` and `require_aal2_freshness` at `L299-L365`)
- `kanban/services/issue_archive.py` (`L1-L244`, specifically `MAX_UNARCHIVE_REASON_LEN` & `_normalize_unarchive_reason` at `L32-L58` and `unarchive_issue` at `L162-L244`)
- `kanban/services/issue_move.py` (`L1-L448`, specifically `_enforce_wip_limits` at `L186-L279`)
- `kanban/services/issue_provenance.py` (`L1-L317`, specifically `_verify_admin_override_auth` and `_validate_override_reason` at `L109-L161`)
- `kanban/api/v1/issue_archive.py` (`L1-L93`), `kanban/api/v1/issue_move.py` (`L1-L54`), `kanban/api/v1/issue_provenance.py` (`L1-L41`)
- `kanban/tests/api/test_sec_domain_015.py` (`L1-L1575`)
- `docs/qa/KAN-670/git-diff.patch` (`L1-L2012`)
- `docs/qa/KAN-670/unit-test-results.txt` (`L1-L56`)
- `docs/qa/KAN-670/contract-sample.json` (`L1-L148`)
- `docs/qa/KAN-670/build-check.txt` (`L1-L34`) and `docs/qa/KAN-670/message-to-reality-checker.md` (`L1-L49`)

---

## 2. Round-1 `NEEDS_WORK` Defect Resolution Audit

### 2.1 Round-1 Defect 1: Headless Verified Admin API Key (`kb_adm_*`) Compatibility & Fail-Closed Freshness (`RESOLVED`)
- **Code Verification (`kanban/auth/mfa/policy.py:243-365`):**
  - `require_aal2_freshness` (`L312-L327`) tracks `is_verified_admin_credential = True` strictly when `caller.is_mcp_credential or caller.credential_boundary is not None` AND `boundary is not None and boundary.surface == "admin" and getattr(boundary, "has_aal2_provenance", False)` (rejecting `agent`/`docs`/OAuth/missing-boundary credentials with `403 AAL2_REQUIRED`).
  - `L328-L334` still enforces `caller.aal_level >= AAL2_LEVEL` (`403 AAL2_REQUIRED`).
  - `L336-L358` still enforces PostgreSQL `kb_auth.session_touch_aal2(:sid, :idle, 14400, FALSE)` unconditionally whenever `caller.session_id is not None` (`403 AAL2_STALE` on idle `> 900s`, absolute `> 14400s`, `NULL` `aal2_verified_at`, or revoked session).
  - For stateless callers (`caller.session_id is None`), `L360-L364` delegates to `_validate_aal2_timestamps(caller, max_age_seconds=max_age_seconds, allow_missing_verified_at=is_verified_admin_credential)` (`L243-L297`):
    - Verified headless `kb_adm_*` API keys resolved by `SessionCookieResolver._resolve_subject_token` (`session_id=None`, `aal2_verified_at=None`, `aal2_expires_at=None`) now succeed (`200 OK`), restoring 100% parity with `require_admin_aal2` (`L367-L532`).
    - Populated expired `aal2_verified_at` (`> 900s`) or populated expired `aal2_expires_at` (`now >= expires_at`, even when `aal2_verified_at is None`) still fails closed with `403 AAL2_STALE` (`L265-L296`).
    - Non-MCP / non-admin-bounded callers with `session_id=None` and `aal2_verified_at=None` still fail closed with `403 AAL2_STALE` (`L252-L264`).
- **Test Proof (`kanban/tests/api/test_sec_domain_015.py`):**
  - `test_sec_domain_015_case3_mode_and_role_parity` (`L726-L825`, `L871-L884`) validates `session_id=None, aal2_verified_at=None` success, expired `aal2_expires_at` / `aal2_verified_at` `403 AAL2_STALE` rejection, and missing-boundary `403 AAL2_REQUIRED` rejection.
  - `test_sec_domain_015_case3f_real_kb_adm_key_via_resolver` (`L887-L964`) mints a real `kb_adm_*` API key via `mint_mcp_api_key`, wires the production `SessionCookieResolver`, and verifies `200 OK` over `Authorization: Bearer kb_adm_...` on both `POST /api/v1/issues/{issue_ref}/move` (hard WIP override) and `PATCH /api/v1/issues/{issue_ref}/created-by` (creator provenance override).

### 2.2 Round-1 Defect 2: `unarchive_issue` `CWE-117` Plain-Text Neutralization & `<= 500` Character Cap (`RESOLVED`)
- **Code Verification (`kanban/services/issue_archive.py:32-58, 215-242`):**
  - `_normalize_unarchive_reason` (`L35-L58`) preserves optional semantics (`None` or stripped-empty strings return `None` and omit `payload["reason"]` at `L230-L231`), sanitizes non-null input through `normalize_plain_text(reason).strip()` (`L40`), maps `(ContentNormalizeError, UnicodeEncodeError)` (such as UTF-16 lone surrogates `0xD800..0xDFFF` or `> 65536`-byte inputs) to `422 ProblemException(code="INVALID_CONTENT", field="reason")` (`L41-L48`), and enforces `len(clean_reason) <= 500` (`MAX_UNARCHIVE_REASON_LEN`) with `422 ProblemException(code="REASON_TOO_LONG", field="reason")` (`L49-L56`).
  - Invoked at `L215` prior to `obj.archived_at = None` (`L226`) and `record_activity` (`L235-L242`), eliminating unhandled `500` `ActivityPayloadTooLarge` exceptions (`> 16384` bytes), partial state mutations, and `CWE-117` control-character / newline / BiDi log injection.
  - Additive parity hardening was also applied to `kanban/services/issue_move.py:242-251` and `kanban/services/issue_provenance.py:142-151` so lone-surrogate or `> 64 KiB` reasons deterministically return `422 INVALID_CONTENT`.
- **Test Proof (`kanban/tests/api/test_sec_domain_015.py:1313-1484`):**
  - `test_sec_domain_015_case4b_reason_sanitization_and_bounds` verifies `None`, whitespace/control-only strings, control/newline/BiDi stripping (`"Control\x00\x07\x1b[31m\n\tchars \u202espoof"` -> `"Control[31m chars spoof"`), exact `500`-char acceptance, `501`-char and `20000`-char `422 REASON_TOO_LONG`, `70000`-char `422 INVALID_CONTENT` (with `objects.archived_at` verified unchanged), and UTF-16 lone-surrogate `422 INVALID_CONTENT` across `unarchive_issue`, `move_issue`, and `override_issue_created_by`.

### 2.3 Round-1 Defect 3: `>= 95%` Coverage Across All 4 Touched Modules & Complete Pytest Proof Output (`RESOLVED`)
- **Test Execution & Coverage Proof (`docs/qa/KAN-670/unit-test-results.txt:1-56`):**
  - Full, unedited verbose pytest run of `35` tests (`35 passed in 43.64s`, `0` failures) spanning:
    - `kanban/tests/api/test_sec_domain_015.py` (`7` passed)
    - `kanban/tests/api/test_issue_archive.py` (`3` passed)
    - `kanban/tests/api/test_issue_move.py` (`5` passed)
    - `kanban/tests/api/test_issue_provenance.py` (`8` passed)
    - `kanban/tests/auth/test_aal2_policy.py` (`4` passed)
    - `kanban/tests/auth/test_websudo_sliding_aal2.py` (`8` passed)
  - Per-module coverage across all 4 touched modules (`docs/qa/KAN-670/unit-test-results.txt:48-55`):
    - `kanban/auth/mfa/policy.py`: **`99%`** (`217` stmts, `0` miss, `106` branch, `3` brpart)
    - `kanban/services/issue_archive.py`: **`100%`** (`80` stmts, `0` miss, `24` branch, `0` brpart)
    - `kanban/services/issue_move.py`: **`99%`** (`129` stmts, `1` miss, `38` branch, `1` brpart)
    - `kanban/services/issue_provenance.py`: **`100%`** (`98` stmts, `0` miss, `26` branch, `0` brpart)
    - **`TOTAL`: `99%` (`524` stmts, `1` miss, `194` branch, `4` brpart)**
- **Static Quality Gates (`docs/qa/KAN-670/build-check.txt:1-34`):**
  - `ruff check .`, `ruff format --check .`, `mypy` (`1712` source files, `0` issues), `lint-imports` (`2 kept, 0 broken`), `check_no_dashes --all`, and `check-migrations --static-only` all exited `0`.

---

## 3. Wire Contract & Security Invariant Matrix

| Endpoint / Surface | Method & Route | Authorized Contract | Hostile / Stale Rejection Contract | Status |
| :--- | :--- | :--- | :--- | :--- |
| Issue Archive | `POST /api/v1/issues/{issue_ref}/archive` | `200 IssueResponse` (unchanged DTO, `25ms` timing floor, optional fencing token) | `404 NOT_FOUND` (RLS anti-enumeration), `403 INSUFFICIENT_CAPABILITY`, `409 ALREADY_ARCHIVED / ARCHIVE_NOT_ALLOWED / ARCHIVE_OPEN_SUBISSUES` | `PASS` |
| Issue Unarchive (Standard) | `POST /api/v1/issues/{issue_ref}/unarchive` | `200 IssueResponse`; optional `reason` plain-text normalized (`<= 500` chars); `admin_override` omitted when `False` | `422 REASON_TOO_LONG` (`> 500` chars), `422 INVALID_CONTENT` (surrogates / `> 64 KiB`), `409 NOT_ARCHIVED` | `PASS` |
| Issue Unarchive (`admin_override=true`) | `POST /api/v1/issues/{issue_ref}/unarchive` | `200 IssueResponse` + `payload["admin_override"] = True` for `PROJECT_ADMIN`, `WORKSPACE_ADMIN`, `SERVER_ADMIN` | `403 INSUFFICIENT_CAPABILITY` for non-admins; issue remains archived and zero `ISSUE_UNARCHIVED` rows emitted | `PASS` |
| Issue Move & Hard WIP Override | `POST /api/v1/issues/{issue_ref}/move` | `200` / `202 IssueMoveResponse` for fresh interactive AAL2 session or active `kb_adm_*` Bearer key (`surface="admin"`, `has_aal2_provenance=True`) | `409 WIP_HARD_LIMIT_EXCEEDED` (non-admin), `403 AAL2_REQUIRED` (AAL1 / non-admin credential boundary), `403 AAL2_STALE` (expired DB sliding/abs window or stale timestamps), `422 INVALID_CONTENT` | `PASS` |
| Issue Creator Provenance Override | `PATCH /api/v1/issues/{issue_ref}/created-by` | `200 IssueResponse` + `ETag` header + `CREATOR_OVERRIDDEN` ledger row for fresh interactive AAL2 session or active `kb_adm_*` Bearer key | `404 NOT_FOUND` (outsider), `403 INSUFFICIENT_CAPABILITY` (non-admin), `403 AAL2_REQUIRED`, `403 AAL2_STALE`, `422 REASON_REQUIRED / INVALID_CONTENT / CREATOR_NOT_ELIGIBLE / CREATOR_UNCHANGED` | `PASS` |

---

## 4. Final Gate Sign-Off

**Verdict: `APPROVED`**

Commit `9dad601bc2a297fac4e2f064385130fe3eb33f81` resolves all three Round-1 `NEEDS_WORK` findings cleanly and additively, closes `SEC-DOMAIN-015` (`CWE-117` / `CWE-613`) fail-closed across `issue_archive.py`, `issue_move.py`, `issue_provenance.py`, and `kanban/auth/mfa/policy.py`, preserves 100% of REST/MCP wire contracts (including real `kb_adm_*` headless admin API keys via `SessionCookieResolver`), and achieves `99%-100%` test coverage across all four touched modules (`35 passed in 43.64s`).
