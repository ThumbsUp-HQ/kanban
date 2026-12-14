# UI/UX Specialist Gate Review (Round 2) - KAN-670 (SEC-DOMAIN-015)

- **Ticket:** `KAN-670` (`[SEC-DOMAIN-015][MEDIUM] Stale AAL2 Session Accepts Privileged WIP Override, Provenance Override, and Issue Unarchive Mutations`, CWE-613 / CWE-117)
- **Merged `main` Commit Audited:** `9dad601bc2a297fac4e2f064385130fe3eb33f81` (builder commit `7cb1c171f1f668314c7e457048dd0452351d0abb`, superseding Round-1 commit `0990cc0675b31c7b13772ff3feaf223a4686f7fe`)
- **Specialist Gate:** `ux-architect` (ArchitectUX - Read-Only Sandboxed Custom Subagent)
- **Verdict:** **APPROVED**

---

## 1. Scope & Artifacts Audited

Read and verified directly from disk at merged `main` commit `9dad601bc2a297fac4e2f064385130fe3eb33f81`:

1. [policy.py](file:///home/adamoutler/kanban/kanban/auth/mfa/policy.py#L243-L365) (`_validate_aal2_timestamps` and `require_aal2_freshness`)
2. [issue_archive.py](file:///home/adamoutler/kanban/kanban/services/issue_archive.py#L32-L58) and [issue_archive.py](file:///home/adamoutler/kanban/kanban/services/issue_archive.py#L162-L244), plus route layer [issue_archive.py](file:///home/adamoutler/kanban/kanban/api/v1/issue_archive.py#L23-L93)
3. [issue_move.py](file:///home/adamoutler/kanban/kanban/api/v1/issue_move.py#L26-L54) and service layer [issue_move.py](file:///home/adamoutler/kanban/kanban/services/issue_move.py#L212-L278)
4. [issue_provenance.py](file:///home/adamoutler/kanban/kanban/api/v1/issue_provenance.py#L24-L41) and service layer [issue_provenance.py](file:///home/adamoutler/kanban/kanban/services/issue_provenance.py#L109-L161)
5. [test_sec_domain_015.py](file:///home/adamoutler/kanban/kanban/tests/api/test_sec_domain_015.py#L1-L1575)
6. [git-diff.patch](file:///home/adamoutler/kanban/docs/qa/KAN-670/git-diff.patch#L1-L2012)
7. [contract-sample.json](file:///home/adamoutler/kanban/docs/qa/KAN-670/contract-sample.json#L1-L148)
8. Frontend client consumers verified for wire and UX alignment:
   - [client.ts](file:///home/adamoutler/kanban/kanban/web/src/api/client.ts#L296-L356) and [problem.ts](file:///home/adamoutler/kanban/kanban/web/src/api/problem.ts#L27-L126)
   - [WebSudoModalHost.tsx](file:///home/adamoutler/kanban/kanban/web/src/components/help/WebSudoModalHost.tsx#L16-L103) and [SecondFactorStep.tsx](file:///home/adamoutler/kanban/kanban/web/src/features/auth/SecondFactorStep.tsx#L41-L65)
   - [IssueOverflowMenu.tsx](file:///home/adamoutler/kanban/kanban/web/src/features/drawer-actions/IssueOverflowMenu.tsx#L104-L125) and [actionsApi.ts](file:///home/adamoutler/kanban/kanban/web/src/features/drawer-actions/actionsApi.ts#L215-L219)
   - [boardApi.ts](file:///home/adamoutler/kanban/kanban/web/src/features/board/boardApi.ts#L200-L231), [BoardView.tsx](file:///home/adamoutler/kanban/kanban/web/src/features/board/BoardView.tsx#L288-L358), and [HardWipOverrideModal.tsx](file:///home/adamoutler/kanban/kanban/web/src/features/board/HardWipOverrideModal.tsx#L20-L111)
   - [railApi.ts](file:///home/adamoutler/kanban/kanban/web/src/features/drawer-rail/railApi.ts#L179-L188), [PropertiesRail.tsx](file:///home/adamoutler/kanban/kanban/web/src/features/drawer-rail/PropertiesRail.tsx#L248-L257), and [CreatedByRow.tsx](file:///home/adamoutler/kanban/kanban/web/src/features/drawer-rail/CreatedByRow.tsx#L48-L90)

---

## 2. Frontend / UX & Client Contract Compatibility Verification

### 2.1 WebSudo Sliding AAL2 Step-Up Modal & Replay Compatibility
- **Interactive Sliding Session Enforcement:** In `require_aal2_freshness` ([policy.py](file:///home/adamoutler/kanban/kanban/auth/mfa/policy.py#L328-L358)), interactive browser principals (`caller.session_id is not None`) are checked first for `caller.aal_level < 2` (`403 AAL2_REQUIRED`) and then validated against PostgreSQL `kb_auth.session_touch_aal2(:sid, :idle, 14400, FALSE)` (`idle = 900s`, absolute cap `14400s`). Active sessions within the 15-minute sliding window (kept alive during prolonged form edits by `useAal2DirtyKeepalive` in [WebSudoModalHost.tsx](file:///home/adamoutler/kanban/kanban/web/src/components/help/WebSudoModalHost.tsx#L16-L37)) succeed seamlessly (`200 OK`), while expired/revoked sessions fail closed with HTTP `403` `ProblemException(code="AAL2_STALE", title="AAL2 Session Stale", detail=...)`.
- **Singleflight Step-Up Prompt & Request Replay:** Both `moveIssueApi` ([boardApi.ts](file:///home/adamoutler/kanban/kanban/web/src/features/board/boardApi.ts#L200-L231)) and `overrideCreator` ([railApi.ts](file:///home/adamoutler/kanban/kanban/web/src/features/drawer-rail/railApi.ts#L179-L188)) route through `apiFetch` -> `executeRequest` ([client.ts](file:///home/adamoutler/kanban/kanban/web/src/api/client.ts#L302-L356)). Both `AAL2_REQUIRED` and `AAL2_STALE` match `isAal2StepUpCode` (`/^AAL2_(?:REQUIRED|STALE)$/` in [problem.ts](file:///home/adamoutler/kanban/kanban/web/src/api/problem.ts#L106-L108)). When `methods` is omitted by the service-layer exception, `client.ts` (`lines 316-318`) defaults `methods` to `['webauthn', 'totp']`, opens `WebSudoModalHost` (`z-index: 10050`, preserving underlying board/drawer/modal state and typed override reasons), refreshes the CSRF token after Passkey/TOTP re-verification, and replays the mutation once (`isReplay` guard). User cancellation raises `Aal2StepUpCancelledError`, rolling back optimistic board movement cleanly in [BoardView.tsx](file:///home/adamoutler/kanban/kanban/web/src/features/board/BoardView.tsx#L354-L357).

### 2.2 Headless Admin Key (`kb_adm_*`) Automation Compatibility
- **Round-2 Fix Verified:** Real minted `kb_adm_*` Bearer credentials resolved via `SessionCookieResolver._resolve_subject_token` carry `is_mcp_credential=True`, `credential_boundary=CredentialBoundary(surface="admin", has_aal2_provenance=True, ...)`, `aal_level=2`, `session_id=None`, and `aal2_verified_at=None`.
- In [policy.py](file:///home/adamoutler/kanban/kanban/auth/mfa/policy.py#L312-L327) and [policy.py](file:///home/adamoutler/kanban/kanban/auth/mfa/policy.py#L360-L364), `require_aal2_freshness` sets `is_verified_admin_credential = True` strictly after verifying `boundary.surface == "admin"` and `boundary.has_aal2_provenance == True`, passing `allow_missing_verified_at=is_verified_admin_credential` to `_validate_aal2_timestamps` ([policy.py](file:///home/adamoutler/kanban/kanban/auth/mfa/policy.py#L243-L297)).
- **Security Invariant Preserved:** Non-admin MCP keys (`surface="agent"` or `has_aal2_provenance=False` or `boundary=None`) still fail closed with `403 AAL2_REQUIRED`, non-credential principals with `aal2_verified_at=None` still fail closed with `403 AAL2_STALE`, and any credential carrying an expired `aal2_verified_at` (`> 900s`) or expired `aal2_expires_at` (`now >= expires_at`) still fails closed with `403 AAL2_STALE` ([policy.py](file:///home/adamoutler/kanban/kanban/auth/mfa/policy.py#L266-L296)). Proven end-to-end with a real minted `kb_adm_*` token in `test_sec_domain_015_case3f_real_kb_adm_key_via_resolver` ([test_sec_domain_015.py](file:///home/adamoutler/kanban/kanban/tests/api/test_sec_domain_015.py#L887-L964)) and [contract-sample.json](file:///home/adamoutler/kanban/docs/qa/KAN-670/contract-sample.json#L58-L74).

### 2.3 Unarchive & Override Reason Normalization, `422 REASON_TOO_LONG`, and `422 INVALID_CONTENT`
- **Standard UI Unarchive (`reason` & `admin_override` Omitted):** `IssueOverflowMenu.tsx` ([IssueOverflowMenu.tsx](file:///home/adamoutler/kanban/kanban/web/src/features/drawer-actions/IssueOverflowMenu.tsx#L104-L117)) invokes `unarchiveIssue(issue.key)` ([actionsApi.ts](file:///home/adamoutler/kanban/kanban/web/src/features/drawer-actions/actionsApi.ts#L215-L219)) with no body. `_normalize_unarchive_reason(None)` ([kanban/services/issue_archive.py](file:///home/adamoutler/kanban/kanban/services/issue_archive.py#L35-L38)) returns `None`, omitting `"reason"` and `"admin_override"` from the `ISSUE_UNARCHIVED` activity payload (`lines 229-233`) with zero UX impact for editors. Unauthorized `admin_override=true` from non-admins remains blocked prior to mutation with `403 INSUFFICIENT_CAPABILITY` (`lines 193-213`).
- **Plain-Text CWE-117 Sanitization & 500-Character Cap:**
  - `_normalize_unarchive_reason` ([kanban/services/issue_archive.py](file:///home/adamoutler/kanban/kanban/services/issue_archive.py#L32-L57)) normalizes provided reasons through `normalize_plain_text(reason).strip()` (neutralizing C0/C1 control characters, ANSI sequences, BiDi overrides, zero-width characters, and newlines/tabs; collapsing whitespace-only strings to `None`) and enforces `MAX_UNARCHIVE_REASON_LEN = 500` via `ProblemException(code="REASON_TOO_LONG", status=422, title="Unprocessable Entity", detail="Reason must not exceed 500 characters", field="reason")`. This matches the 500-character maximum already enforced in [HardWipOverrideModal.tsx](file:///home/adamoutler/kanban/kanban/web/src/features/board/HardWipOverrideModal.tsx#L21) and [CreatedByRow.tsx](file:///home/adamoutler/kanban/kanban/web/src/features/drawer-rail/CreatedByRow.tsx#L60) and prevents `ActivityPayloadTooLarge` (`> 16,384` bytes) `500` errors.
  - All three services - [issue_archive.py](file:///home/adamoutler/kanban/kanban/services/issue_archive.py#L40-L48), [issue_move.py](file:///home/adamoutler/kanban/kanban/services/issue_move.py#L242-L251), and [issue_provenance.py](file:///home/adamoutler/kanban/kanban/services/issue_provenance.py#L142-L151) - now catch `(ContentNormalizeError, UnicodeEncodeError)` (e.g., UTF-16 lone surrogates or `> 64 KiB` inputs) and map them deterministically to RFC 7807 `422 INVALID_CONTENT` with `field="reason"` or `field="wip_override_reason"`.
  - Frontend `ApiProblem` ([problem.ts](file:///home/adamoutler/kanban/kanban/web/src/api/problem.ts#L27-L93)) parses both `422 REASON_TOO_LONG` and `422 INVALID_CONTENT` into human-readable `error.message` / `error.detail` strings for `role="alert"` and `ErrorHelpHint` presentation without unhandled exceptions. Verified in `test_sec_domain_015_case4b_reason_sanitization_and_bounds` ([test_sec_domain_015.py](file:///home/adamoutler/kanban/kanban/tests/api/test_sec_domain_015.py#L1313-L1484)) and [contract-sample.json](file:///home/adamoutler/kanban/docs/qa/KAN-670/contract-sample.json#L123-L146).

### 2.4 Unchanged Route Signatures & Success DTOs
- `POST /api/v1/issues/{issue_ref}/archive` and `POST /api/v1/issues/{issue_ref}/unarchive` ([kanban/api/v1/issue_archive.py](file:///home/adamoutler/kanban/kanban/api/v1/issue_archive.py#L42-L93)) retain identical `IssueResponse` schemas, optional `IssueUnarchiveRequest` body, fencing token resolution, and 25.0ms timing floor.
- `POST /api/v1/issues/{issue_ref}/move` ([kanban/api/v1/issue_move.py](file:///home/adamoutler/kanban/kanban/api/v1/issue_move.py#L26-L54)) retains identical `IssueMoveRequest` / `IssueMoveResponse` schemas (`200 OK` and `202 Accepted` pending-gate contract) and 25.0ms timing floor.
- `PATCH /api/v1/issues/{issue_ref}/created-by` ([kanban/api/v1/issue_provenance.py](file:///home/adamoutler/kanban/kanban/api/v1/issue_provenance.py#L24-L41)) retains identical `IssueOverrideCreatorRequest` / `IssueResponse` schemas, `ETag` response header emission, and 25.0ms timing floor.

---

## 3. UI Component, Style & Visual Regression Audit

- **Diff Surface Inspection:** Confirmed from [git-diff.patch](file:///home/adamoutler/kanban/docs/qa/KAN-670/git-diff.patch#L1-L2012) that commit `9dad601bc2a297fac4e2f064385130fe3eb33f81` modifies strictly 7 Python backend and test files:
  - `kanban/auth/mfa/__init__.py`
  - `kanban/auth/mfa/policy.py`
  - `kanban/services/issue_archive.py`
  - `kanban/services/issue_move.py`
  - `kanban/services/issue_provenance.py`
  - `kanban/tests/api/test_issue_provenance.py`
  - `kanban/tests/api/test_sec_domain_015.py`
- **Zero Frontend Asset Diff:** Zero `.tsx`, `.ts`, `.css`, HTML, SVG, design token, whitespace, responsive layout, or `Content-Security-Policy` changes exist in this commit.
- **Visual Artifact Policy:** Screenshots remain N/A for this backend-only security hardening commit ([contract-sample.json](file:///home/adamoutler/kanban/docs/qa/KAN-670/contract-sample.json#L4)).

---

## 4. Final Verdict

**Verdict: `APPROVED`**

Merged `main` commit `9dad601bc2a297fac4e2f064385130fe3eb33f81` (builder commit `7cb1c171f1f668314c7e457048dd0452351d0abb`) resolves all Round-2 CWE-613 and CWE-117 requirements while preserving full frontend WebSudo sliding AAL2 step-up replay compatibility, headless `kb_adm_*` admin key automation compatibility, deterministic RFC 7807 `422 REASON_TOO_LONG` / `INVALID_CONTENT` validation contracts, unchanged success DTOs, and zero UI regressions.
