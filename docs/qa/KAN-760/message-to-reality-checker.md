## Turn-1 Primary Source Files

Inspect these primary non-`docs/qa/` files directly via `repo_read_file` on Turn 1:

| File | Exact HEAD Line Range | Role |
| :--- | :--- | :--- |
| `agent/budget.py` | `L153-L200` | Primary Source |
| `agent/harnesses/in_app_sdk.py` | `L2436-L2457` | Primary Source |
| `agent/tests/harnesses/test_harness_delivery_forensics_and_errors.py` | `L655-L669` | Test |
| `agent/tests/harnesses/test_in_app_sdk.py` | `L156-L163, L326-L336` | Test |
| `agent/tests/harnesses/test_in_app_sdk_loop.py` | `L246-L253` | Test |
| `agent/validation/service.py` | `L683-L702` | Primary Source |
| `kanban/api/v1/sticky_promo_ai.py` | `L5-L28, L40-L187, L365-L411` | Primary Source |
| `kanban/tests/api/test_sec_agent_011.py` | `L1-L886` | Test |

---

# Verification Packet - KAN-760 (SEC-AGENT-011)

## Scope & Branch Lineage
- **Ticket:** `KAN-760` (`[SEC-AGENT-011][HIGH]` AI Token Budget Cap Bypasses Across `BudgetEnforcer`, `sticky_promo_ai`, `InAppSdkHarness`, and Cancellation Reservation Leaks)
- **Branch:** `fix/KAN-760-budget-enforcer-caps-leak` (branched cleanly from `9996adc1`)

## Summary of Changes
1. **`agent/budget.py`**
   - Updated `BudgetEnforcer.reserve` so project-scoped calls (`project_id is not None`) atomically select and enforce BOTH workspace-wide (`project_id IS NULL`) and project-scoped (`project_id = :proj_id`) `ai_token_ledgers` rows in deterministic lock order (`ORDER BY project_id NULLS FIRST, period_kind ASC, id ASC`), while `project_id is None` enforces workspace-wide (`project_id IS NULL`) rows cleanly without touching unrelated projects.
   - Any cap breach on either tier rolls back the entire savepoint/transaction atomically so neither ledger keeps partial `tokens_reserved`, and `settle`/`release` apply across all `reserved_ledger_ids`.
2. **`kanban/api/v1/sticky_promo_ai.py`**
   - Added `_resolve_budget_runtime` and `_resolve_provider_config_id` to resolve `BudgetEnforcer` (using `svc-agent-runtime` via `app.state.session_factory` when present so low-privilege `EDIT` sticky callers cannot bypass RLS-protected `ai_token_ledgers`, falling back to request `session` otherwise) and active `provider_config_id` across router candidates, enabled `AIProviderConfig`, and active `AITokenLedger` rows.
   - Wired `budget_enforcer` and `provider_config_id` into `preview_sticky_promotion` (`structure_sticky_to_doc_proposal` and compatible custom structurers via `_supports_kwarg`).
   - Added `_is_budget_exceeded_error` converting `BudgetExceeded` (`AI_BUDGET_EXCEEDED`) into deterministic RFC 7807 `429` `ProblemException` instead of unhandled `500` errors.
3. **`agent/harnesses/in_app_sdk.py`**
   - Removed hardcoded dummy UUID fallbacks (`00000000-0000-0000-0000-000000000001` / `00000000-0000-0000-0000-000000000002`) from `InAppSdkHarness._run_inner`.
   - When `budget_enforcer` is configured, missing `workspace_id` or `provider_config_id` fails closed with `ProviderPolicyError(..., code="BUDGET_CONTEXT_MISSING")` and malformed UUID values fail closed with `ProviderPolicyError(..., code="BUDGET_CONTEXT_INVALID")`.
4. **`agent/validation/service.py`**
   - Wrapped `AgentValidationService.execute_prepared` Phase 2 execution in `try / except Exception / finally` with `await asyncio.shield(self._phase3_settle_budget(...))` inside `finally:` so `asyncio.CancelledError` during Phase 2 always releases the `512` reserved validation tokens cleanly.
5. **Tests**
   - Added `kanban/tests/api/test_sec_agent_011.py` (4 comprehensive positive, negative exploit/bypass, helper/mode parity, and concurrent hierarchical boundary tests).
   - Aligned `agent_def` test fixtures in `agent/tests/harnesses/test_in_app_sdk.py`, `agent/tests/harnesses/test_in_app_sdk_loop.py`, and `agent/tests/harnesses/test_harness_delivery_forensics_and_errors.py` to supply explicit `workspace_id` and `provider_config_id` UUIDs alongside mock `budget_enforcer` stubs.

## Verification Results
- **Static Gates (`docs/qa/KAN-760/build-check.txt`, all exit 0):**
  - `uv run ruff check .`: All checks passed.
  - `uv run ruff format --check .`: 4040 files already formatted.
  - `uv run mypy`: Success, no issues found in 1658 source files.
  - `uv run lint-imports`: Analyzed 1469 files, 6071 dependencies; Contracts: 2 kept, 0 broken.
  - `uv run python -m scripts.check_no_dashes --all`: exited 0.
- **Test & Coverage Evidence (`docs/qa/KAN-760/unit-test-results.txt`, all exit 0):**
  - `kanban/tests/api/test_sec_agent_011.py` (`-q -W error`): `4 passed in 2.60s` (`0` warnings).
  - CLI smoke checks (`kanban-agent validate-tool-call --help`, `kanban-agent validate-sticky-promo --help`): exit `0`.
  - Targeted Kanban/Agent suites (`test_sec_agent_011.py`, `test_sticky_promo_ai_api.py`, `test_sec_agent_001.py`, `test_agent_definitions_api.py`, `test_budget.py`, `test_budget_real_wiring.py`, `agent/tests/harnesses/`, `agent/tests/validation/`, `-q -W error`): `167 passed in 24.29s` (`0` warnings).
  - Full `agent/tests/` + Kanban Agent/Sticky regression & branch coverage (`-q`): `1228 passed in 147.58s` (`3` pre-existing warnings in `agent/tests/` `pytest_socket` / `httpx`).
    - `agent/budget.py`: `100%` (`123` Stmts, `0` Miss, `38` Branch, `0` BrPart)
    - `agent/validation/service.py`: `98%` (`422` Stmts, `4` Miss, `110` Branch, `7` BrPart)
    - `kanban/api/v1/sticky_promo_ai.py`: `98%` (`159` Stmts, `2` Miss, `50` Branch, `3` BrPart)
    - `agent/harnesses/in_app_sdk.py`: `97%` (`1121` Stmts, `10` Miss, `396` Branch, `36` BrPart)
    - `kanban/tests/api/test_sec_agent_011.py`: `99%` (`314` Stmts, `1` Miss, `14` Branch, `2` BrPart)
    - Total: `98%` (`2139` Stmts, `17` Miss, `608` Branch, `48` BrPart)
