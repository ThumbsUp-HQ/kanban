## Turn-1 Primary Source Files

Inspect these primary non-`docs/qa/` files directly via `repo_read_file` on Turn 1:

| File | Exact HEAD Line Range | Role |
| :--- | :--- | :--- |
| `kanban/api/v1/admin/ai_providers.py` | `L20-L26, L35-L41, L217-L262, L831-L840` | Primary Source |
| `kanban/api/v1/agent_definitions.py` | `L26-L42, L185-L197` | Primary Source |
| `kanban/tests/agents/test_agent_definitions_api.py` | `L41-L2010` | Test |
| `kanban/tests/api/test_agent_definitions.py` | `L56-L63` | Test |
| `kanban/tests/api/test_ai_providers_commit_sync.py` | `L75-L81` | Test |
| `kanban/tests/api/test_sec_agent_010.py` | `L1-L670` | Test |

---

# Verification Packet - KAN-759 (SEC-AGENT-010)

## Scope & Branch Lineage
- **Ticket:** `KAN-759` (`[SEC-AGENT-010][HIGH]` Missing AAL2 MFA Enforcement on Workspace AI Provider and Agent Definition Administrative Routers)
- **Branch:** `fix/KAN-759-ai-agents-admin-aal2` (branched cleanly from `fix/KAN-723-ai-provider-baseurl-key-clear` at `9fd0e3bf`)

## Summary of Changes
1. **`kanban/api/v1/admin/ai_providers.py`**
   - Added `dependencies=[Depends(require_admin_aal2)]` on `workspace_router` (`/api/v1/workspaces/{workspace}/ai-providers*`).
   - Updated `WorkspaceCaller` type alias from `Depends(get_principal)` to `Depends(require_admin_aal2)` and removed unused `get_principal` import.
   - Added `_assert_caller_aal2(caller)` invoked at the start of `_assert_admin_for_scope` as defense-in-depth (`AAL2_REQUIRED` with `403` when `caller.aal_level < 2` even if the helper is invoked directly outside FastAPI route dependencies).
2. **`kanban/api/v1/agent_definitions.py`**
   - Added `dependencies=[Depends(require_admin_aal2)]` on `router` (`/api/v1/workspaces/{workspace}/agent-definitions`, `/api/v1/agent-definitions/{agent}*`, `:validate`, and `/validate`).
   - Updated `Caller` type alias from `Depends(get_principal)` to `Depends(require_admin_aal2)` and removed unused `get_principal` import.
   - Added explicit `caller.aal_level < AAL2_LEVEL` enforcement (`403 AAL2_REQUIRED`) inside `_authorize_validation_caller` as defense-in-depth.
3. **`kanban/tests/api/test_sec_agent_010.py`**
   - Added 5 comprehensive security/regression tests covering:
     1. Positive AAL2 parity across workspace AI provider CRUD/test/default/models routes and workspace/top-level agent-definition CRUD/validate routes.
     2. Rejection of AAL1 sessions (`403 AAL2_REQUIRED`), MFA-unenrolled admins (`403 MFA_ENROLLMENT_REQUIRED`), non-admin members (`403 FORBIDDEN`), and `agent`/`docs` surface API keys (`403`).
     3. Verified `admin` API keys (`has_aal2_provenance=True` -> allowed, `has_aal2_provenance=False` -> `403`) plus `current` workspace alias parity.
     4. Direct defense-in-depth guard invocations (`_assert_admin_for_scope`, `_authorize_validation_caller`) and concurrent async session isolation across AAL1 and AAL2 principals.
     5. Validation route prepare/legacy dispatch, `x-kb-scope-workspace` slug/UUID resolution, `get_rls_session` override modes, and credential-boundary enforcement.
4. **Existing Test Alignments**
   - `kanban/tests/api/test_agent_definitions.py`: enrolled TOTP and set `aal_level=2` for workspace admin fixture.
   - `kanban/tests/api/test_ai_providers_commit_sync.py`: set `aal_level=2` on workspace admin principal helper.
   - `kanban/tests/agents/test_agent_definitions_api.py`: enrolled TOTP and set `aal_level=2` on admin principal helper (`_as_aal2`), updated non-admin member `test_case_6` expectation from `404` to `403 FORBIDDEN` (and restored `admin` AAL2 for cross-workspace `404`), updated `test_kan557_db_lock_free_phase_isolation` session event expectation, and aligned `CredentialBoundary` provenance in `test_kan557_credential_boundary_rest_enforcement`.

## Verification Results
- **Static Gates (`docs/qa/KAN-759/build-check.txt`, all exit 0):**
  - `uv run ruff check .`: All checks passed.
  - `uv run ruff format --check .`: 3970 files already formatted.
  - `uv run mypy`: Success, no issues found in 1636 source files.
  - `uv run lint-imports`: Analyzed 1447 files; Contracts: 2 kept, 0 broken.
  - `uv run python -m scripts.check_no_dashes --all`: exited 0.
- **Test & Coverage Evidence (`docs/qa/KAN-759/unit-test-results.txt`, all steps exit 0):**
  - `kanban/tests/api/test_sec_agent_010.py` (`-q -W error`): `5 passed in 4.07s` (0 warnings).
  - CLI smoke check (`uv run kanban-agent validate-tool-call --help`): exited 0.
  - `agent/tests/` (`-q`): `1167 passed` (`3 warnings` pre-existing in `pytest_socket` / `httpx`, `44.07s`).
  - Combined API/Security suite (`-q -W error`, `8` test files): `64 passed in 38.08s` with `0` warnings.
    - `kanban/api/v1/admin/ai_providers.py`: `97%` (`486` Stmts, `11` Miss, `90` Branch, `7` BrPart)
    - `kanban/api/v1/agent_definitions.py`: `98%` (`201` Stmts, `1` Miss, `44` Branch, `4` BrPart)
    - `kanban/tests/api/test_sec_agent_010.py`: `99%` (`214` Stmts, `1` Miss, `10` Branch, `1` BrPart)
    - Total across measured files: `98%`
  - `kanban/tests/agents/test_agent_definitions_api.py` (`-k` excluding 3 `test_kan557_*` cases that hit pre-existing `b1f30469` `ai_provider_secret` PostgreSQL RPC privilege bug fixed separately on `main` in `#381`, `-q -W error`): `31 passed, 3 deselected in 13.40s`.
