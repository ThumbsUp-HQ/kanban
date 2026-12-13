## Turn-1 Primary Source Files

Inspect these primary non-`docs/qa/` files directly via `repo_read_file` on Turn 1:

| File | Exact HEAD Line Range | Role |
| :--- | :--- | :--- |
| `kanban/auth/identity_service.py` | `L17-L23, L43-L190` | Primary Source |
| `kanban/auth/ldap/service.py` | `L249-L282, L291-L299` | Primary Source |
| `kanban/tests/api/test_sec_auth_005.py` | `L1-L720` | Test |
| `kanban/tests/auth/test_kan27_targeted_coverage.py` | `L325-L351, L357-L363, L367-L374, L867-L873` | Test |

---

# KAN-689 Forensic Proof Packet (SEC-AUTH-005 / CWE-269)

Ticket: KAN-689 (`[SEC-AUTH-005][CRITICAL] Privilege Escalation to SERVER_ADMIN via Mutable display_name, Email Local-Part Collisions, and Naive LDAP CN Splitting`)
Branch: `fix/KAN-689-idp-ldap-admin-allowlist` (branched from `22393015`)

## Root Cause Closed

1. `_evaluate_card_access()` in `kanban/auth/identity_service.py` previously:
   - Matched `admin_allowlist` and `user_allowlist` against mutable `assertion.display_name`, domain-stripped email local-parts (`assertion.email.split("@")[0]`), and unverified emails (`email_verified=False`).
   - Trusted raw `"SERVER_ADMIN" in assertion.groups` on OIDC/OAuth2 cards when allowlists were empty (`groups_claim` elevation).
2. `LdapAuthService.authenticate()` in `kanban/auth/ldap/service.py` previously split raw `memberOf` DNs on commas (`d.split(",")`) and added every `CN=` segment (including intermediate directory path components and escaped commas) to `all_user_group_identifiers` for `admin_groups`/`user_groups` authorization.

## Implementation & Evidence Mapping

1. **Strict Allowlist & Verified Identity Matching (`kanban/auth/identity_service.py` L45-190)**
   - Added `_matches_subject_entry()` (`L45-67`) and `_matches_allowlist_entry()` (`L70-106`), enforcing matching strictly against verified full email (`assertion.email_verified is True`) or immutable `(issuer, subject)` / `sub:<subject>` / non-email subject IDs. Never checks `display_name`, never strips email domains, and blocks `subject` values containing `"@"` from matching email allowlist entries when email verification fails.
   - Added `_evaluate_ldap_group_access()` (`L109-148`), evaluating LDAP `admin_groups` / `user_groups` against canonical group names or `normalize_dn(...)` normalized DNs and blocking OIDC/OAuth2 cards from honoring `admin_groups` or `"SERVER_ADMIN"` group claims.
   - Updated `_evaluate_card_access()` (`L151-190`) so `"SERVER_ADMIN" in assertion.groups` is only honored on verified `LDAP` cards with configured `admin_groups`, never from untrusted OIDC/OAuth2 IdP claims.

2. **Strict LDAP Group DN & Canonical Map Matching (`kanban/auth/ldap/service.py` L251-298)**
   - Removed naive `for part in d.split(",")` `CN=` extraction completely.
   - Added `_matches_ldap_group()` (`L264-270`) matching `config.admin_groups` and `config.user_groups` strictly against `matched_group_names_lower` (explicitly mapped canonical names from `group_dn_map`) or `user_norm_dns` (RFC 4514 `normalize_dn` full DNs).
   - Filtered `"SERVER_ADMIN"` out of `assertion_groups` unless `is_admin_member` is verified (`L294-298`).

3. **Security & Non-Regression Tests (`kanban/tests/api/test_sec_auth_005.py`, `kanban/tests/auth/test_kan27_targeted_coverage.py`)**
   - `test_case_1_authorized_happy_path_non_regression`: Verifies verified full emails (`email_verified=True`), `(issuer, subject)` composite/tuple IDs, `sub:<subject>`, bare subject IDs, RFC 4514 normalized LDAP full DNs (including escaped commas), and canonical `group_dn_map` entries succeed unchanged.
   - `test_case_2_exploit_bypass_closure_sec_auth_005`: Reproduces and blocks spoofed `display_name`, email local-part collisions, unverified emails, crafted email-like `subject` claims, mismatched issuers, OIDC raw `"SERVER_ADMIN"` group claims, `DatabaseIdentityResolver.resolve()` bound/unbound escalation, and LDAP intermediate/escaped-comma `CN=` bypasses.
   - `test_case_3_environment_and_mode_compatibility_parity`: Verifies parity across OAuth2, OIDC, LDAP, issuer trailing-slash normalization, `#` separator, and group_restricted DN cards.
   - `test_case_4_resource_concurrency_and_boundary_limits`: Verifies concurrent mixed legitimate/attacker login resolutions remain strictly isolated (6/6 attackers rejected `403`, legitimate admins only receive `mfa_pending=True`) and empty LDAP group config boundaries fail closed.
   - Updated `kanban/tests/auth/test_kan27_targeted_coverage.py` assertions that previously tested the legacy vulnerable `display_name` and email local-part matching paths.

## Verification Proof Index

- `docs/qa/KAN-689/git-diff.patch`: Unified diff scoped strictly to KAN-689 changes relative to branch base `22393015`.
- `docs/qa/KAN-689/build-check.txt` & `docs/qa/KAN-689/build-or-typecheck.txt`: `ruff check .`, `ruff format --check .` (3790 files), `mypy` (1583 source files, 0 issues), `lint-imports` (2 kept, 0 broken), and `python -m scripts.check_no_dashes --all` - all exited `0`.
- `docs/qa/KAN-689/unit-test-results.txt`:
  - `pytest kanban/tests/api/test_sec_auth_005.py -q -W error`: `4 passed in 0.12s` (0 warnings).
  - `pytest kanban/tests/api/test_sec_auth_005.py kanban/tests/auth/ -n 8 -q --cov=...`: `367 passed in 47.77s`; touched files: `kanban/auth/identity_service.py` `98%`, `kanban/auth/ldap/service.py` `99%`, `kanban/tests/api/test_sec_auth_005.py` `98%` (`98%` combined).
- `docs/qa/KAN-689/contract-sample.json`: Authorized vs rejected `SEC-AUTH-005` contract examples.
- `docs/qa/KAN-689/changed-files-manifest.txt`: `sha256sum` over all changed files and proof artifacts, verified with `sha256sum -c`.
