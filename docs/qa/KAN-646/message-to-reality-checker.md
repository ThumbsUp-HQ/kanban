## Turn-1 Primary Source Files

Inspect these primary non-`docs/qa/` files directly via `repo_read_file` on Turn 1:

| File | Exact HEAD Line Range | Role |
| :--- | :--- | :--- |
| `kanban/services/mentions.py` | `L8-L425` | Primary Source |
| `kanban/tests/realtime/test_sec_rltime_008.py` | `L1-L518` | Test |
| `kanban/tests/services/test_mentions.py` | `L14-L20, L94-L105` | Test |

---

# Reality-Checker Forensic Orientation: KAN-646 (SEC-RLTIME-008)

## Summary of Additive Security Hardening (`CWE-200`)
- **Spec S3.4 Caller Visibility Scoping (`kanban/services/mentions.py`):**
  - Added `_compute_caller_visibility`, `_fetch_group_members_map`, and `_fetch_view_capable_principals` to compute each caller's workspace/project/issue visibility boundary (honoring `PrincipalGroupClosure` group inheritance and explicit `DENY` capability precedence):
    - `SERVER_ADMIN` / `WORKSPACE_ADMIN` (non-guest): sees non-guest workspace `USER` principals plus `WORKSPACE_GUEST` users actively sharing the target project or issue.
    - `WORKSPACE_MEMBER` (non-guest): sees internal workspace members and project/issue viewers (excluding out-of-boundary `WORKSPACE_GUEST` principals and project-only outsiders).
    - Project-only collaborator (`MEMBER`/`VIEWER`/`PROJECT_ADMIN` without workspace membership, non-guest): sees non-guest collaborators sharing the same project or issue, never cross-project or workspace-only users.
    - External guest / `WORKSPACE_GUEST` / single-issue direct-ACL collaborator: sees ONLY non-guest principals already holding `Capability.VIEW` on the target `issue_id`, with `allow_unauthorized_warning=False` so out-of-boundary or non-viewer probes yield zero `409 MENTION_ACCESS_WARNING`, zero handles, and zero `principal_id` UUIDs.
- **Private Email Local-Part Removal & Deterministic Ordering (`kanban/services/mentions.py`):**
  - Removed `u.email.split("@")[0]` indexing from `_build_candidate_map` completely.
  - Added `Principal.principal_type == "USER"` and deterministic `.order_by(Principal.id.asc())` in `_load_visible_candidates`, plus `_normalize_distinct_handles` filtering lone surrogates and enforcing `MAX_DISTINCT_MENTIONS = 50` (`422 TOO_MANY_MENTIONS`) on direct `resolve_mentions` calls.

## Proof Artifacts in `docs/qa/KAN-646/`
- `git-diff.patch`: Unified diff scoped strictly to `KAN-646` against `main` (`22393015`).
- `unit-test-results.txt`: Raw `-W error` pytest output (108 passed, 0 failed, 0 warnings across `test_sec_rltime_008.py`, `test_mentions.py`, `test_comments.py`, and `kanban/tests/realtime/`; `mentions.py` 96%, `test_sec_rltime_008.py` 100%, `test_mentions.py` 100%, total 98% statement+branch coverage).
- `build-check.txt` / `build-or-typecheck.txt`: Raw outputs of `ruff check .`, `ruff format --check .`, `mypy`, `lint-imports`, and `python -m scripts.check_no_dashes --all` (all exit 0).
- `contract-sample.json`: Canonical authorized vs. probed/blocked contract examples. Screenshots: N/A - Non-UI Ticket.
- `changed-files-manifest.txt`: SHA-256 integrity manifest verified via `sha256sum -c`.
