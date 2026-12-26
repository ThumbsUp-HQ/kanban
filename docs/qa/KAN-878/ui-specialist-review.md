# UI, UX & AX Specialist Gate Review - KAN-878

- **Ticket:** `KAN-878` (`[KB-MCP-AX-02]`)
- **Reviewed Commit:** `2bd2e755ad448ba8ed44735a828741b6ba2bb32f`
- **Reviewer:** `ux-architect` (Native Read-Only Custom Subagent)
- **Screenshots:** `N/A - Non-UI Backend/MCP Ticket`
- **Reviewed Artifacts:**
  - `docs/qa/KAN-878/git-diff.patch`
  - `docs/qa/KAN-878/help-and-principal-samples.yaml`
  - `docs/qa/KAN-878/unit-test-results.txt`
  - `docs/qa/KAN-878/build-check.txt`
  - `kanban/services/principals.py`
  - `kanban/resolve/service.py`
  - `kanban/services/assignees.py`
  - `kanban/issues/tree_service.py`
  - `mcp/resolver.py`
  - `mcp/help.py`
  - `mcp/surfaces/agent/read_ticket.py`

---

## 1. Principal Round-Trip Canonicalization & `@handle` Formatting Ergonomics

- **6-Tier Workspace Principal Resolution (`kanban/services/principals.py:130-239`):**
  - `resolve_workspace_principal()` unifies principal lookup across `/api/v1/resolve` (`kind="user"`), `kanban/services/assignees.py`, and `kanban/issues/tree_service.py` using deterministic precedence: (1) `"me"` -> `caller_principal_id`, (2) RFC 4122 UUID -> active `USER`/`AGENT`, (3) `ObjectRecord.canonical_key` (`@handle` / `@agent-slug`), (4) exact `User.email` (handling both `user@domain.tld` and `@user@domain.tld`), (5) exact or space-collapsed `Principal.display_name`, and (6) unambiguous `User.email` local-part prefix (preferring non-synthetic `USER` records and raising HTTP 409 `AMBIGUOUS_IDENTIFIER` with structured candidate handles when genuinely ambiguous).
  - `create_issue_tree()` (`kanban/issues/tree_service.py:188, 657, 762-887`) consistently binds workspace checks and child records to `project.workspace_id` rather than `caller.workspace_id`, eliminating HTTP 500 failures when global credentials (`caller.workspace_id=None`) create or assign issues.
- **Request Memoization & Clean Outbound `@handle` Serialization (`mcp/resolver.py`, `read_ticket.py`):**
  - `canonicalize_principal_ref()` (`mcp/resolver.py:30-51`) normalizes `"@me"`/`"me"` -> `"me"`, `"@<uuid>"`/`"<uuid>"` -> lowercase UUID, `"@user@domain.tld"` -> `"user@domain.tld"` (preventing double-`@` corruption on emails), and `"handle"`/`"@handle"` -> `"@handle"` prior to `EntityResolver` cache lookup (`resolve` and `resolve_many`).
  - `format_principal_handle()` (`kanban/services/principals.py:60-74`) and `_format_canonical_handle()` / `_format_comment_author()` (`mcp/surfaces/agent/read_ticket.py:100-141, 232-249`) ensure assignees and comment authors always serialize as clean single-`@` `@handle` strings (never `@@handle`, never `@user@domain.tld` when a handle exists, and never `@<uuid>`).

---

## 2. Live 1-Turn `build_help` Wire Ergonomics & `WorkspaceHelpCache` (`mcp/help.py`)

- **Compact Workspace & Single-Project YAML Shapes (`help-and-principal-samples.yaml`):**
  - **Workspace Discovery (`project=None` or `"help"`, `<= 8` projects):** `_fetch_workspace_overview()` (`mcp/help.py:397-449`) concurrently hydrates `/states`, `/priorities`, `/labels`, and active `/cycles` via `asyncio.gather`, emitting flat single-line flow arrays (`states: [Backlog, Done]`, `labels: [bug]`, `priorities: [urgent, high, medium, low, none]`) and omitting empty arrays.
  - **Large Workspace Discovery (`> 8` projects):** Emits compact `{key, name}` entries, `priorities`, and an actionable single-line hint: `Pass project='<KEY>' for states and labels`.
  - **Project-Scoped Discovery (`project="KAN"`):** `_fetch_project_detail()` (`mcp/help.py:249-336`) concurrently fetches `/api/v1/projects/{key}` and `/states`, `/priorities`, `/labels`, `/cycles`, and `/modules` (honoring `modules_enabled is not False`), projecting flat scalar lists and omitting empty `labels`, `cycles`, `modules`, `custom_fields`, and `agents` collections so agents get live valid values in 1 turn with zero empty-list noise.
- **Zero-`/tmp`, RBAC-Partitioned In-Memory Caching (`mcp/help.py:121-174, 497-543`):**
  - `WorkspaceHelpCache` enforces `max_entries=256` and `ttl_s=300.0` purely in process memory (`OrderedDict` + `Lock` + `copy.deepcopy`, zero `/tmp` filesystem writes per `STOR-01..08`), partitions entries by `(workspace_scope or "global", (project or "*").upper(), sha256(subject_token)[:16])` to prevent cross-caller metadata leakage, and skips caching whenever `had_error` is `True`.

---

## 3. Automated Test & Build Verification

- **Unit & `FORCE RLS` Integration Tests (`unit-test-results.txt`):** `622 passed` with `0` failures across `kanban/tests/resolve/test_principal_resolution.py`, `mcp/tests/test_resolver.py`, `mcp/tests/test_lod_help.py`, and regression suites.
- **Static & Hygiene Gates (`build-check.txt`):** `ruff check kanban/ mcp/`, `ruff format --check kanban/ mcp/` (`1096` files), `mypy kanban/ mcp/` (`1092` files), `lint-imports` (`2 kept, 0 broken`), and `python -m scripts.check_no_dashes --all` all exited `0`.

Verdict: APPROVED
