# API Specialist Review - KAN-646

- **Ticket:** `KAN-646` - `[SEC-RLTIME-008][HIGH] Intra-Workspace User, Email-Prefix, UUID, and Issue-Access Enumeration via 409 MENTION_ACCESS_WARNING`
- **Commit:** `eca28a77` (merged on `main`)
- **Reviewer:** `backend-architect` (API Specialist Gate)
- **Verdict:** **APPROVED**

## Executive Summary

Commit `eca28a77` cleanly closes `SEC-RLTIME-008` (`CWE-200`) in `kanban/services/mentions.py` by enforcing Spec S3.4 caller visibility boundaries during mention resolution, eliminating private email local-part indexing, adding deterministic `ORDER BY Principal.id ASC` tie-breaking, and removing the `409 MENTION_ACCESS_WARNING` handle/UUID enumeration oracle for `WORKSPACE_GUEST` and restricted single-issue collaborators. Authorized workspace members, admins, and project collaborators retain unchanged mention resolution and acknowledgment contracts.

## Technical Audit

### 1. Spec S3.4 Caller Visibility Boundary & Elimination of Guest/External Enumeration
- **File:** `kanban/services/mentions.py` (`_CallerVisibility`, `_fetch_group_members_map`, `_fetch_view_capable_principals`, `_compute_caller_visibility`, `_load_visible_candidates`, `resolve_mentions`)
- **Verified Implementation:**
  - `_compute_caller_visibility` evaluates caller roles (`RoleBinding` expanded via `PrincipalGroupClosure`) and `EffectiveResourceAccess` (`(allow_mask & ~deny_mask) & Capability.VIEW`, honoring explicit `DENY` precedence):
    - `SERVER_ADMIN` / `WORKSPACE_ADMIN` (non-guest): sees non-guest workspace users plus collaborators sharing the project/issue (`allow_unauthorized_warning=True`).
    - `WORKSPACE_MEMBER` (non-guest): sees `(ws_internal_pids | proj_view_pids | issue_view_pids) - guest_pids` plus self (`allow_unauthorized_warning=True`).
    - Project collaborator (non-guest): sees `(proj_view_pids | issue_view_pids) - guest_pids` plus self (`allow_unauthorized_warning=True`).
    - `WORKSPACE_GUEST` / restricted external single-issue collaborator: sees ONLY non-guest principals already holding `VIEW` on the target issue plus self, with `allow_unauthorized_warning=False` so out-of-boundary probes never raise `409 MENTION_ACCESS_WARNING` and never disclose `principal_id` UUIDs.
  - `_load_visible_candidates` restricts the SQL query strictly to `Principal.workspace_id == caller.workspace_id`, `Principal.status == "ACTIVE"`, `Principal.principal_type == "USER"`, and the computed visibility set, ordered deterministically via `.order_by(Principal.id.asc())`.
  - In `resolve_mentions`, both out-of-boundary lookups and `not visibility.allow_unauthorized_warning` paths fail silently without raising `409` or leaking UUIDs, while preserving zero `resource_acl_entries` mutation.

### 2. Removal of Email Local-Part Indexing & Input Normalization
- **File:** `kanban/services/mentions.py` (`_build_candidate_map`, `_normalize_distinct_handles`)
- **Verified Implementation:**
  - `_build_candidate_map` no longer receives `User` or indexes `u.email.split("@")[0]`; it indexes only `ObjectRecord.canonical_key` and non-empty space-stripped `Principal.display_name` via `.setdefault(...)`, guaranteeing deterministic resolution on display-name ties under `ORDER BY Principal.id ASC`.
  - `_normalize_distinct_handles` filters out non-string and UTF-16 lone-surrogate inputs (`contains_lone_surrogates`), deduplicates case-insensitively, and enforces `MAX_DISTINCT_MENTIONS = 50` (`422 TOO_MANY_MENTIONS`).

### 3. Wire Contract & Behavioral Parity
- Comment creation and mention acknowledgment wire contracts (`ResolvedMention`, `409 MENTION_ACCESS_WARNING` for in-boundary colleagues lacking issue `VIEW`, and `acknowledge_mentions`) remain 100% compatible for authorized workspace members, admins, and project collaborators.

## Verification Proof Audit

- **Unit & Regression Suites (`docs/qa/KAN-646/unit-test-results.txt`, `EXIT_CODE=0`):**
  - `kanban/tests/realtime/test_sec_rltime_008.py`, `kanban/tests/realtime/`, and `kanban/tests/services/test_mentions.py`: **108 passed in 109.47s**.
- **Code Coverage (`docs/qa/KAN-646/unit-test-results.txt`):**
  - `kanban/services/mentions.py`: `183` stmts (`5` miss), `72` branches (`4` partial) -> **96%** (exceeds `>=95%` mandate).
  - `kanban/tests/realtime/test_sec_rltime_008.py`: `162` stmts, `10` branches -> **100%**.
  - `kanban/tests/services/test_mentions.py`: `75` stmts -> **100%**.
  - Combined total: `420` stmts, `82` branches -> **98%**.
- **Static & Quality Gates (`docs/qa/KAN-646/build-check.txt`, `EXIT_CODE=0`):**
  - `ruff check .`: `All checks passed!`
  - `ruff format --check .`: `3791 files already formatted`
  - `mypy`: `Success: no issues found in 1583 source files`
  - `lint-imports`: `Contracts: 2 kept, 0 broken` (`1394 files, 5670 dependencies`)
  - `check_no_dashes --all`: passed.

## Final Verdict

**APPROVED** - Commit `eca28a77` cleanly closes `SEC-RLTIME-008` (`KAN-646`) with Spec S3.4 visibility scoping, zero email-prefix indexing, deterministic ordering, `96%` module coverage, and clean static gates.
