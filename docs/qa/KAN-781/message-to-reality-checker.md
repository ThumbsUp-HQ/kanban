## Turn-1 Primary Source Files

Inspect these primary non-`docs/qa/` files directly via `repo_read_file` on Turn 1:

| File | Exact HEAD Line Range | Role |
| :--- | :--- | :--- |
| `kanban/admin/principal_service.py` | `L553-L639, L644-L713` | Primary Source |
| `kanban/api/v1/objects_access.py` | `L10-L23, L311-L332` | Primary Source |
| `kanban/security/access_manifest.py` | `L22-L558` | Primary Source |
| `kanban/tests/api/test_sec_rbac_013.py` | `L1-L454` | Test |
| `kanban/tests/security/test_access_manifest.py` | `L11-L24, L484-L507` | Test |

---

# Verification Packet for KAN-781 (SEC-RBAC-013)

## Summary of Changes

Closed `SEC-RBAC-013` (`CWE-200`, `A01:2021`) across [objects_access.py](../../kanban/api/v1/objects_access.py), [principal_service.py](../../kanban/admin/principal_service.py), and [access_manifest.py](../../kanban/security/access_manifest.py), branched cleanly from `40e445b4` onto `fix/KAN-781-access-manifest-principals-pii`.

## Requirement-to-Proof Matrix

1. **Project `GET /objects/{id}/access/principals` to minimal non-PII fields for active principals only and block `WORKSPACE_GUEST` callers:**
   - Added `_resolve_user_handle_only`, `_compute_principal_handle`, `_resolve_raw_principal_label`, `_query_principals`, and `list_shareable_principals` in `kanban/admin/principal_service.py#L553-L710` (plus `include_pii=False` mode in `_format_principal_entry`), filtering strictly to `Principal.status == "ACTIVE"` and projecting only `id`, `principal`, `handle`, `display_name`, `name`, `type`, and `principal_type` (omitting `email`, `role`, `provider`, and `status` while preserving full fields on `list_principals` for admin governance).
   - Updated `list_object_acl_principals` (`kanban/api/v1/objects_access.py#L312-L340`) to reject direct and group-inherited `WORKSPACE_GUEST` callers (`PrincipalGroupClosure`) with `403 INSUFFICIENT_CAPABILITY` and delegate to `principal_service.list_shareable_principals`.
   - Proven by `test_case_1_authorized_principals_projection_and_manifest_non_regression`, `test_case_2a_share_principals_no_pii_and_guest_blocked`, and `test_case_3_direct_helper_and_admin_parity` in `kanban/tests/api/test_sec_rbac_013.py`.

2. **Redact non-self principals, groups, and agents for `WORKSPACE_GUEST` callers in `AccessManifest`:**
   - Extended `_ManifestContext` (`kanban/security/access_manifest.py#L54-L55`) with `caller_id` and `caller_is_guest`, expanded `workspace_roles` over `scope_type.in_(("workspace", "server"))` and `PrincipalGroupClosure` (`L511-L536`), and updated `_is_out_of_boundary` (`L191-L194`) so `WORKSPACE_GUEST` callers keep visibility of self (`principal.id == ctx.caller_id`) while all non-self users, groups, agents, and deny overrides are redacted.
   - Proven by `test_case_2b_guest_access_manifest_redaction_and_no_email_fallback` and `test_case_3_direct_helper_and_admin_parity`.

3. **Remove `email.split('@')[0]` handle fallback:**
   - Updated `_create_manifest_user` (`kanban/security/access_manifest.py#L248`) to fall back directly to `f"@{principal.id.hex[:8]}"` when `ObjectRecord.canonical_key` is absent, eliminating all `User.email` reads in `access_manifest.py`, and aligned `kanban/tests/security/test_access_manifest.py`.
   - Proven by `test_case_2b_guest_access_manifest_redaction_and_no_email_fallback` (`test_sec_rbac_013.py`) and `test_access_manifest_edge_cases` (`test_access_manifest.py`).

4. **Omit `denied_capabilities` on redacted overrides and exclude redacted principals from `explicit_grant_count`:**
   - Updated `_collect_deny_overrides` (`kanban/security/access_manifest.py#L434`) to return `denied_capabilities=[]` on redacted overrides while preserving the `list[str]` schema expected by `ManageAccessModal.tsx`.
   - Computed `explicit_grant_count` and `pill_label` after `_ManifestContext` construction (`kanban/security/access_manifest.py#L540-L555`), counting only non-redacted direct `ALLOW` principals.
   - Proven by `test_case_2b_guest_access_manifest_redaction_and_no_email_fallback`.

## Verification Artifacts

- `docs/qa/KAN-781/unit-test-results.txt`: `5 passed in 1.37s` standalone (`test_sec_rbac_013.py`, `-q -W error`) and `49 passed in 47.91s` across 8 regression suites (`-q -W error`, `97%` coverage on `principal_service.py`, `100%` on `objects_access.py`, `95%` on `access_manifest.py`, `99%` on `test_sec_rbac_013.py`, `97%` combined branch+statement coverage).
- `docs/qa/KAN-781/build-check.txt`: All 5 static gates passed (`ruff check .`, `ruff format --check .` 4048 files, `mypy` 1661 files, `lint-imports` 1472 files / 2 kept / 0 broken, `python -m scripts.check_no_dashes --all`).
- `docs/qa/KAN-781/contract-sample.json`: Authorized minimal projection and redacted `WORKSPACE_GUEST` responses (`Visual browser screenshots: N/A - Non-UI Ticket`).
- `docs/qa/KAN-781/git-diff.patch`: Clean unified diff generated via `git diff --cached 40e445b4`.
- `docs/qa/KAN-781/changed-files-manifest.txt`: SHA-256 manifest verified via `sha256sum -c`.
