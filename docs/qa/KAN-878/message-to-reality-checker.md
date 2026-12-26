## Turn-1 Primary Source Files

- `kanban/services/principals.py` (L1-L276) - Unified 6-tier `resolve_workspace_principal`, `resolve_single_workspace_principal` (with `project_id` Tier-6 `VIEW` eligibility filtering), and `format_principal_handle` (canonical single-`@` `@handle`, email-named principal fallback, `outerjoin(User)` so `AGENT` principals resolve, Tier-6 zero-PII 409).
- `kanban/resolve/service.py` (L13-L20, L427-L448) - Delegates `kind="user"` resolution in `ResolutionService._resolve_user` to `resolve_workspace_principal`.
- `kanban/services/assignees.py` (L12-L26, L64-L148, L190-L230, L295-L345, L385-L435) - Delegates `_add_principal_assignee` to `resolve_single_workspace_principal(..., project_id=issue.project_id)`, scopes all queries/inserts/activity to `issue.workspace_id`, and emits canonical single-`@` `@handle` in `get_issue_assignees`.
- `kanban/issues/tree_service.py` (L15-L44, L175-L190, L286-L327, L635-L685, L755-L895) - Delegates assignee principal resolution to `resolve_single_workspace_principal(..., project_id=project.id)`, scopes all DB writes/activity/queries to `project.workspace_id`, and supports `PrincipalContext | uuid.UUID` in `_is_principal_eligible_for_project`.
- `kanban/services/comments.py` (L42-L44, L212-L216) - Delegates `_resolve_authors` handle formatting to `format_principal_handle`.
- `mcp/resolver.py` (L1-L136) - Adds `canonicalize_principal_ref(ref)` and applies it to `kind="user"` in `EntityResolver.resolve` and `EntityResolver.resolve_many`.
- `mcp/help.py` (L1-L554) - Adds thread-safe `WorkspaceHelpCache` (`OrderedDict` + `Lock`, `max_entries=256`, `ttl_s=300.0`, injectable `clock`, zero `/tmp` writes, `copy.deepcopy`, bypasses when `subject_token is None`, never caches 4xx/5xx errors) and live multi-endpoint `build_help` returning string name lists for cycles/modules and respecting `cycles`/`modules` feature flags.
- `mcp/surfaces/agent/read_ticket.py` (L96-L150, L240-L265) - Fixes `_extract_principal_name`, `_extract_assignee_name`, and `_format_comment_author` to emit canonical single-`@` `@handle` and never `@@handle`, `@email`, or `@<uuid>`.
- `kanban/tests/resolve/test_principal_resolution.py` (L1-L352) - Integration and unit tests covering all 6 tiers, `AGENT` principals, email-named handle fallback, Tier-6 project `VIEW` eligibility filtering and 409 zero-PII, `ResolutionService` delegation, and global-token (`caller.workspace_id=None`) `assignees.py` and `tree_service.py`.
- `mcp/tests/test_resolver.py` (L143-L234) - Unit tests for `canonicalize_principal_ref` and `EntityResolver` user ref deduplication.
- `mcp/tests/test_lod_help.py` (L771-L998) - Unit tests for `WorkspaceHelpCache`, workspace overview (`<=8` and `>8` projects), multi-endpoint `build_help` (including `cycles_enabled=False`), error non-caching, and `read_ticket` handle formatting.

## Verification Summary

- Full test run (`pytest kanban/tests/resolve/test_principal_resolution.py kanban/tests/resolve/ kanban/tests/api/test_resolve.py kanban/tests/api/test_sec_domain_013.py mcp/tests/ -W error -q`): 622 passed in 106.88s (`docs/qa/KAN-878/unit-test-results.txt`).
- Static checks (`ruff check`, `ruff format --check`, `mypy`, `lint-imports`, `check_no_dashes --all`): all passed with exit code 0 (`docs/qa/KAN-878/build-check.txt`).
- Samples captured in `docs/qa/KAN-878/help-and-principal-samples.yaml` and full diff in `docs/qa/KAN-878/git-diff.patch`.
