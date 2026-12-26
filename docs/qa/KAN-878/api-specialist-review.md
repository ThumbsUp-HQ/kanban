# API & Backend Architecture Specialist Review - KAN-878

- **Ticket:** `KAN-878` (`[KB-MCP-AX-02] Implement Principal Round-Trip Canonicalization (@me, @handle, @email) and In-Memory Cached Live Help Discovery`)
- **Reviewed Worktree Commit:** `011962bfadbdc316cd7590f3026336d1021be906`
- **Reviewer:** `backend-architect` (Read-Only Sub-Agent Re-Audit)
- **Scope Audited:**
  - `kanban/services/principals.py`
  - `kanban/resolve/service.py`
  - `kanban/services/assignees.py`
  - `kanban/issues/tree_service.py`
  - `kanban/services/comments.py`
  - `mcp/resolver.py`
  - `mcp/help.py`
  - `mcp/surfaces/agent/read_ticket.py`
  - `kanban/tests/resolve/test_principal_resolution.py`, `mcp/tests/test_resolver.py`, and `mcp/tests/test_lod_help.py`
  - `docs/qa/KAN-878/git-diff.patch`, `changed-files-manifest.txt`, `help-and-principal-samples.yaml`, `unit-test-results.txt`, `build-check.txt`, and `message-to-reality-checker.md`

---

## 1. Unified 6-Tier Workspace Principal Resolution & Anti-Enumeration (`kanban/services/principals.py`)

- **6-Tier Precedence & `AGENT` Support (`kanban/services/principals.py:157-255`):** `resolve_workspace_principal` queries `Principal` (`ACTIVE`, `USER | AGENT`) with `outerjoin(User, User.id == Principal.id)` and `outerjoin(ObjectRecord, (ObjectRecord.id == Principal.id) & ObjectRecord.deleted_at.is_(None))`, guaranteeing `AGENT` principals without a `users` row resolve cleanly across all tiers:
  1. `me` / `@me` -> active `caller_principal_id` within `workspace_id`,
  2. Valid UUID (with or without leading `@`) -> active `USER` or `AGENT`,
  3. `func.lower(func.ltrim(ObjectRecord.canonical_key, "@")) == clean` (`@handle` / `@agent-slug`),
  4. `func.lower(User.email) == clean` (resolving both `user@domain.tld` and `@user@domain.tld`),
  5. Exact or space-collapsed `Principal.display_name`, and
  6. Unambiguous `func.split_part(func.lower(User.email), "@", 1) == clean` (preferring non-synthetic `USER` rows over `.local`/`.invalid` synthetic records).
- **Project `VIEW` Anti-Enumeration Guard (`kanban/services/principals.py:137-154, 249-254`, `kanban/services/assignees.py:72-83`, `kanban/issues/tree_service.py:658-680`):** When `project_id` is supplied by `_add_principal_assignee` or `create_issue_tree`, Tier-6 candidate rows are filtered through `filter_principals_with_object_view(:project_id, :candidate_ids)` prior to `_disambiguate_email_prefix`. Ineligible or cross-project principals collapse to uniform `422 ASSIGNEE_NOT_ELIGIBLE`, and `409 AMBIGUOUS_IDENTIFIER` only surfaces project-eligible candidate handles with zero email PII.

## 2. Global-Token Workspace Scoping & Canonical `@handle` Emission

- **Global-Token Safety (`kanban/services/assignees.py:72-331`, `kanban/issues/tree_service.py:181-891`):** Every lookup, `INSERT INTO issue_assignees`, `DELETE`, `register_object`, `ObjectLink`, and `record_activity` call binds `issue.workspace_id` / `project.workspace_id` rather than `caller.workspace_id`, preventing `None` workspace failures when global or server-scoped tokens assign principals.
- **Canonical Single-`@` Handle Formatting (`kanban/services/principals.py:59-86`, `kanban/services/comments.py:214`, `mcp/surfaces/agent/read_ticket.py:100-135, 258-280`):** `format_principal_handle` and `_format_canonical_handle` emit clean single-`@` `@handle` strings across assignees, `ResolutionService._resolve_user`, and comment authors, falling back to `@<local-part>` when a bootstrap/OIDC principal carries an email in `canonical_key`/`display_name` and never emitting `@@handle`, `@user@domain.tld`, or `@<uuid>`.

## 3. MCP `EntityResolver` Canonicalization & `WorkspaceHelpCache` (`mcp/resolver.py`, `mcp/help.py`)

- **Pre-Cache Principal Normalization (`mcp/resolver.py:29-50, 86-135`):** `canonicalize_principal_ref` maps `@me`/`me` -> `"me"`, UUIDs -> lowercase UUID, `@user@domain.tld` -> `"user@domain.tld"`, and `handle` -> `"@handle"` in both `EntityResolver.resolve` and `EntityResolver.resolve_many` before cache lookup and `/api/v1/resolve` dispatch.
- **In-Memory `WorkspaceHelpCache` & Concurrent Multi-Endpoint Hydration (`mcp/help.py:123-180, 213-435, 485-554`):**
  - Thread-safe `OrderedDict` + `Lock` cache (`max_entries=256`, `ttl_s=300.0`, injectable monotonic `clock`, `copy.deepcopy`, zero `/tmp` or filesystem I/O per `STOR-01..08`).
  - Keys are partitioned by `(workspace_scope or "global", (project or "*").upper(), sha256(subject_token)[:16])`, bypassing shared cache reads/writes when `subject_token is None` and refusing to cache partial/error responses (`not had_error`).
  - Workspace overview (`project=None` or `"help"`) queries `GET /api/v1/projects?limit=50`, concurrently hydrates `/states`, `/priorities`, `/labels`, and active `/cycles` string lists via `asyncio.gather` when `<= 8` projects are accessible, and emits `{projects: [{key, name}], priorities, hint: "Pass project='<KEY>' for states and labels"}` when `> 8` projects exist.
  - Single-project `build_help` concurrently fetches `/api/v1/projects/{key}` and `/states`, `/priorities`, `/labels`, `/cycles`, and `/modules`, hydrating string name lists, honoring `cycles` and `modules_enabled` feature flags, and omitting empty arrays.

## 4. QA Proof Packet & Test Verification

- All 4 prior review findings are fully resolved: `docs/qa/KAN-878/git-diff.patch` (`2263` lines) includes both `[NEW]` files (`kanban/services/principals.py` and `kanban/tests/resolve/test_principal_resolution.py`), `changed-files-manifest.txt` contains 16 valid SHA-256 entries verified by `kanban-ctl verify-qa-packets`, `unit-test-results.txt` records `622 passed` under `-W error`, and `build-check.txt` confirms `ruff`, `mypy`, `lint-imports` (`2 kept, 0 broken`), and `check_no_dashes` all exit `0`.

Verdict: APPROVED
