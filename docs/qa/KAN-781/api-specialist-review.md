# API Specialist Review - KAN-781 (SEC-RBAC-013)

- **Reviewer:** Backend Architect (API Specialist Gate)
- **Ticket:** `KAN-781` (`[SEC-RBAC-013][HIGH] Principal PII Disclosure on Object ACL Sharing Endpoint and AccessManifest Guest Enumeration / Email Fallback`)
- **Commit Reviewed:** `bc4c7bf5` (`main`)
- **Verdict:** **APPROVED**

## Scope & Files Audited
- `kanban/admin/principal_service.py`
- `kanban/api/v1/objects_access.py`
- `kanban/security/access_manifest.py`
- `docs/qa/KAN-781/git-diff.patch`
- `docs/qa/KAN-781/message-to-reality-checker.md`

## Evaluation
1. **Non-PII Shareable Principal Projection & Guest Block (`principal_service.py` & `objects_access.py`):**
   - Adds `list_shareable_principals()` filtering strictly to `Principal.status == "ACTIVE"` and projecting only non-PII fields (`id`, `principal`, `handle`, `display_name`, `name`, `type`, `principal_type`), omitting `email`, `role`, `provider`, and `status` while keeping full admin metadata on `list_principals()`.
   - `GET /objects/{id}/access/principals` rejects direct and group-inherited `WORKSPACE_GUEST` callers (`PrincipalGroupClosure`) with RFC 7807 `403 INSUFFICIENT_CAPABILITY`.
2. **AccessManifest Guest Redaction & Email Fallback Removal (`access_manifest.py`):**
   - Redacts all non-self principals, groups, agents, and deny overrides for `WORKSPACE_GUEST` callers (`caller_is_guest`), removes `User.email.split('@')[0]` handle fallback in favor of `f"@{principal.id.hex[:8]}"`, returns `denied_capabilities=[]` on redacted overrides, and excludes redacted principals from `explicit_grant_count`.
3. **Verification & Quality Gates:**
   - `5 passed` (`test_sec_rbac_013.py -q -W error`), `49 passed` regression (`-q -W error`); coverage: `objects_access.py` 100%, `principal_service.py` 97%, `access_manifest.py` 95%, `test_sec_rbac_013.py` 99% (combined 97%); all static gates clean.
