# Forensic Audit Guide for Reality-Checker: KAN-664 (`SEC-AGENT-002`)

## Summary
Closes `SEC-AGENT-002` (`CWE-404`, `A04:2021-Insecure Design`) in `agent/sparkle/pipeline.py` additively without altering authorized Sparkle FIM behavior, SSE wire DTOs, provider failover semantics, or `FixtureLLMProvider` offline testing.

## Requirement-to-Proof Mapping

1. **Closed-Session Budget Settlement & Release Leak (`BudgetEnforcer(session_factory=..., rls_context=rls_ctx)`)**
   - `agent/sparkle/pipeline.py`: Replaced `BudgetEnforcer(session=session)` (which bound the transient pre-stream session that closed before streaming) with `BudgetEnforcer(session_factory=_adapt_budget_session_factory(session_factory), rls_context=rls_ctx)`.
   - Step 4b passes `session=session` to `budget_enforcer.reserve(...)` inside the pre-stream `async with session_cm as session:` transaction so reservation commits and releases DB row locks before streaming begins.
   - Post-stream `settle()` and `release()` execute without `session=` so `BudgetEnforcer._scoped_session()` opens a fresh active session via `session_factory.session(rls_ctx)`.
   - `try ... finally` block around Steps 5-7 closes `stream_iter` (`aclose()`) and invokes `await asyncio.shield(budget_enforcer.release(reservation))` whenever `not reservation_finalized`, covering `TimeoutError`, `ProviderTimeout`, `AllProvidersUnavailable`, `ProviderUnavailable`, `ProviderHTTPError`, empty filtered output, unexpected `Exception`, and `asyncio.CancelledError` (client disconnect).

2. **Unfiltered Historical Freeze DoS (`period_kind` + `period_start` Scoping)**
   - `agent/sparkle/pipeline.py`: Imported `get_current_period_dates` from `agent.budget` and scoped both `stmt_freeze` queries on `ai_token_ledgers` to active periods only:
     `(period_kind = 'daily' AND period_start = :daily_start) OR (period_kind = 'monthly' AND period_start = :monthly_start)`.
   - Historical exhausted or `token_cap = 0` ledger rows from previous days/months no longer freeze Sparkle on current or future periods, while active-period exhaustion/freeze continues to block fail-closed with `status="budget"`.

3. **Cross-Tenant Shared `ProviderRouter` Mutation & Trace Leakage**
   - `agent/sparkle/pipeline.py`: Removed the in-place mutation of `router._candidates[0]` and added `_build_request_router(router, workspace_id=principal_ws_id, provider_config_id=resolved_provider_config_id)`.
   - Every `ProviderRouter` call receives a request-scoped `ProviderRouter` copy with a copied `_candidates` list, caller-scoped `workspace_id` (`principal_ctx.workspace_id`), a fresh `last_route_trace = []`, and shared `breakers` (keyed by `(workspace_id, provider_config_id)`).
   - `agent/tests/test_sparkle_pipeline.py`: Updated lines 263-264 and 541-542 (which previously asserted the buggy in-place mutation of `router._candidates[0]`) to assert that `router._candidates[0].provider_config_id` remains untouched and `res.route_trace[0]["provider_config_id"]` reflects the DB-resolved ID.

4. **Tests & Verification Evidence**
   - `agent/tests/test_sec_agent_002.py`: Implements all 4 mandatory test categories (Positive happy-path PG settlement, Negative SEC-AGENT-002 exploit/bypass closure for closed-session leaks + `CancelledError` + historical freeze + shared router isolation/breaker scoping, Environment/mode compatibility parity, and Concurrent conservation + boundary cap tests).
   - `docs/qa/KAN-664/unit-test-results.txt`: Raw unedited pytest + branch coverage output (98% coverage on `agent/sparkle/pipeline.py`, 0 warnings on `test_sec_agent_002.py` under `-W error`, 396 passed across sparkle/provider/budget/CLI suites).
   - `docs/qa/KAN-664/build-check.txt`: Raw unedited output of `ruff check .`, `ruff format --check .`, `mypy`, `lint-imports`, and `python -m scripts.check_no_dashes --all` (all exit 0).
   - `docs/qa/KAN-664/git-diff.patch`: Complete unified diff scoped strictly to KAN-664 (`agent/sparkle/pipeline.py`, `agent/tests/test_sparkle_pipeline.py`, `agent/tests/test_sec_agent_002.py`).
   - `docs/qa/KAN-664/changed-files-manifest.txt`: SHA-256 checksums verified via `sha256sum -c`.
