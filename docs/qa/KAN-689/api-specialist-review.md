# API Specialist Review - KAN-689

- **Ticket:** `KAN-689` - `[SEC-AUTH-005][CRITICAL] Privilege Escalation to SERVER_ADMIN via Mutable display_name, Email Local-Part Collisions, and Naive LDAP CN Splitting`
- **Commit:** `4b561dba` (merged on `main`)
- **Reviewer:** `backend-architect` (API Specialist Gate)
- **Verdict:** **APPROVED**

## Executive Summary

Commit `4b561dba` eliminates all `SEC-AUTH-005` (`CWE-269`) privilege-escalation vectors in external OIDC/OAuth2 and LDAP identity evaluation (`kanban/auth/identity_service.py` and `kanban/auth/ldap/service.py`) while preserving legitimate verified-email, immutable-subject, and canonical LDAP DN / `group_dn_map` logins. Mutable `display_name` values, domain-stripped email local-parts, unverified emails (`email_verified=False`), crafted `@`-bearing subjects, raw external OIDC `"SERVER_ADMIN"` group claims, and naive LDAP comma-split `CN=` segments can no longer grant access or elevate principals to `SERVER_ADMIN`.

## Technical Audit

### 1. Strict OIDC/OAuth2 Allowlist Matching & Raw Group Claim Isolation
- **File:** `kanban/auth/identity_service.py` (`L42-L190`)
- **Verified Implementation:**
  - `_matches_allowlist_entry` (`L70-L106`) and `_matches_subject_entry` (`L45-L67`) match allowlist entries strictly against:
    - Verified full email addresses ONLY when `assertion.email_verified is True` and `"@" in assertion.email` (`L98-L104`).
    - Immutable `(issuer, subject)` tuple/list pairs (`L81-L90`), `"https://...|sub"` / `"https://...#sub"` composites (`L51-L59`), explicit `"sub:<subject>"` entries (`L61-L62`), or bare subject IDs ONLY when `"@" not in entry and "@" not in subj` (`L64-L65`, preventing crafted `subject="alice@corp.com"` from bypassing email verification).
  - Completely removes `assertion.display_name` and `assertion.email.split("@")[0]` from allowlist candidate matching.
  - `_evaluate_card_access` (`L151-L189`) never trusts raw `"SERVER_ADMIN"` group claims from external OIDC/OAuth2 IdPs (`L175-L181`); `"SERVER_ADMIN"` is only honored when `provider_kind == "LDAP" and bool(admin_groups)`.
  - `_evaluate_ldap_group_access` (`L109-L148`) excludes literal `"SERVER_ADMIN"` from `matched_groups_lower` (`L122-L126`) and matches configured `admin_groups` / `user_groups` strictly against canonical mapped group names or RFC 4514 normalized full DNs via `normalize_dn` (`L127-L138`).

### 2. RFC 4514 Full-DN & Canonical `group_dn_map` Matching in LDAP Auth
- **File:** `kanban/auth/ldap/service.py` (`L251-L299`)
- **Verified Implementation:**
  - Removes the vulnerable `member_of_dns` comma-split `CN=` extraction loop entirely.
  - `_matches_ldap_group` (`L264-L270`) matches `config.admin_groups` and `config.user_groups` strictly against:
    - Explicitly mapped canonical group names from `group_dn_map` (`matched_group_names_lower`, `L268-L269`), or
    - RFC 4514 normalized full DNs (`normalize_dn(cleaned_group) in user_norm_dns`, `L270`).
  - Strips any literal `"SERVER_ADMIN"` entry from `matched_group_names` before building `assertion_groups` (`L294-L296`), appending `"SERVER_ADMIN"` exclusively when `is_admin_member` is True (`L297-L298`).
  - Properly rejects unauthorized directory users with `403 IDENTITY_NOT_PROVISIONED` (`L284-L292`).

### 3. Wire Contract & Backwards Compatibility
- Login endpoints, `ExternalIdentityAssertion` / `ResolvedLogin` DTOs, `ProblemException` (`403 IDENTITY_NOT_PROVISIONED`) error contracts, and existing legitimate OIDC/OAuth2/LDAP authentication flows remain unchanged.
- Issuer trailing-slash normalization (`rstrip("/").lower()`) and RFC 4514 escaped-comma DN normalization ensure clean compatibility with production IdPs and Active Directory / OpenLDAP directories.

## Verification Proof Audit

- **Targeted Security Suite (`docs/qa/KAN-689/unit-test-results.txt`):**
  - `kanban/tests/api/test_sec_auth_005.py` (`-q -W error`): **4 passed in 0.12s** (covering happy-path verified email / `(issuer, subject)` / LDAP DN & `group_dn_map`, all exploit/bypass vectors including `DatabaseIdentityResolver` bound & unbound paths, mode parity, and concurrency isolation).
- **Regression Suite (`docs/qa/KAN-689/unit-test-results.txt`):**
  - `test_sec_auth_005.py` + full `kanban/tests/auth/` suite: **367 passed in 47.77s**.
- **Code Coverage (`docs/qa/KAN-689/unit-test-results.txt`):**
  - `kanban/auth/identity_service.py`: `368` stmts (`1` miss), `148` branches (`9` partial) -> **98%**.
  - `kanban/auth/ldap/service.py`: `150` stmts (`0` miss), `46` branches (`2` partial) -> **99%**.
  - `kanban/tests/api/test_sec_auth_005.py`: `201` stmts (`3` miss), `14` branches (`1` partial) -> **98%**.
  - Combined total: `719` stmts, `208` branches -> **98%**.
- **Static & Quality Gates (`docs/qa/KAN-689/build-check.txt`):**
  - `ruff check .`: `All checks passed!`
  - `ruff format --check .`: `3790 files already formatted`
  - `mypy`: `Success: no issues found in 1583 source files`
  - `lint-imports`: `Contracts: 2 kept, 0 broken` (`1394 files, 5673 dependencies`)
  - `check_no_dashes --all`: passed.

## Final Verdict

**APPROVED** - Commit `4b561dba` cleanly and completely closes `SEC-AUTH-005` (`KAN-689`) across OIDC/OAuth2 allowlist evaluation and LDAP group matching with zero regressions, `98%-99%` coverage, and clean static analysis gates.
