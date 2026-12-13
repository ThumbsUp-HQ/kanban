## Turn-1 Primary Source Files

Inspect these primary non-`docs/qa/` files directly via `repo_read_file` on Turn 1:

| File | Exact HEAD Line Range | Role |
| :--- | :--- | :--- |
| `kanban/api/middleware/script_depth.py` | `L5-L146` | Primary Source |
| `kanban/api/v1/issue_workflow.py` | `L19-L25, L166-L175, L245-L254, L320-L329` | Primary Source |
| `kanban/tests/workflows/test_sec_sndbx_007.py` | `L1-L584` | Test |

---

# KAN-758 (SEC-SNDBX-007) Verification Guide for Reality-Checker

## Summary of Additive Security Hardening
KAN-758 closes `SEC-SNDBX-007` (`CWE-863` / `CWE-693`) in `ScriptDepthGuardMiddleware` and the composite issue workflow endpoints without altering legitimate depth-`0` or absent-header workflows:

1. **Path Normalization & Composite Route Coverage (`kanban/api/middleware/script_depth.py`):**
   - Added `_normalize_request_path(path)` collapsing repeated slashes (`//`) and normalizing dot-segments via `posixpath.normpath` prior to regex matching so non-normalized URL variants such as `//api/v1/issues/.../transition` or `/api/v1/./issues/.../../.../complete-work` cannot evade `_BLOCKED_PATH_PATTERNS`.
   - Added `^/api/v1/issues/[^/]+/(?:transition|begin-work|complete-work)(?:/.*)?$` to `_BLOCKED_PATH_PATTERNS` while preserving safe non-triggering endpoints such as `/lease/heartbeat`, `/lease/release`, and `/reset-rework-breaker`.
2. **Duplicate & Malformed Header Hardening (`kanban/api/middleware/script_depth.py`):**
   - Added `evaluate_script_depth_headers(raw_headers)` inspecting all `X-Kanban-Script-Depth` raw ASGI headers (case-insensitive) and rejecting multiple `X-Kanban-Script-Depth` headers (`409 SCRIPT_RECURSION_BLOCKED`, detail containing `duplicate headers`), empty/non-ASCII/non-digit values, or any integer `>= 1`.
   - Exposed `require_zero_script_depth(request)` FastAPI dependency importing `starlette.requests.Request` at runtime so direct router mounts without `ScriptDepthGuardMiddleware` enforce identical `409 SCRIPT_RECURSION_BLOCKED` semantics (`state.script_depth` OR raw ASGI header evaluation).
3. **Defense-in-Depth Endpoint Binding (`kanban/api/v1/issue_workflow.py`):**
   - Added `Depends(require_zero_script_depth)` to `api_begin_work`, `api_transition_ticket`, and `api_complete_work`.

## Test Coverage & Verification Scope
- **New Test Suite:** `kanban/tests/workflows/test_sec_sndbx_007.py` (5 tests covering Positive Happy Path, Exploit/Bypass Vectors, Mode/Helper Parity, Concurrent Boundary Limits, and Committable Hook Rejection Parity at depth `0`).
  - `uv run pytest kanban/tests/workflows/test_sec_sndbx_007.py -q -W error`: `5 passed in 2.10s` (`0` warnings).
- **Combined Regression Suites (`-q -W error`):** `42 passed in 34.07s` (`0` warnings) across `test_sec_sndbx_007.py`, `test_issue_workflow.py`, `test_gate_hold_response.py`, `test_workflow_complete_work.py`, `test_rework_circuit_breaker.py`, `test_execution_api.py`, and `test_manifest_and_formula_security.py`.
- **Sandbox Non-Regression (`kanban/tests/sandbox/ -q`):** `92 passed in 6.50s`.
- **Branch + Statement Coverage (`uv run coverage report -m`):**
  - `kanban/api/middleware/script_depth.py`: `100%` (`65` stmts, `0` miss, `26` branch, `0` brpart)
  - `kanban/api/v1/issue_workflow.py`: `96%` (`196` stmts, `4` miss, `28` branch, `6` brpart)
  - `kanban/tests/workflows/test_sec_sndbx_007.py`: `97%` (`212` stmts, `5` miss, `20` branch, `1` brpart)
  - `TOTAL`: `97%` (`473` stmts, `9` miss, `74` branch, `7` brpart)
- **Static Gates (`docs/qa/KAN-758/build-check.txt`):** `ruff check .`, `ruff format --check .` (`4048` files), `mypy` (`1661` files), `lint-imports` (`1472` files, `2` kept, `0` broken), and `python -m scripts.check_no_dashes --all` all exited `0`.

## Notes on Proof Artifacts
- Visual browser screenshots: `N/A - Non-UI Ticket (zero frontend component/style changes)`.
