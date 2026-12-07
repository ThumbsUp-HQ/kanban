# API Specialist Review - KAN-760 (SEC-AGENT-011)

- **Reviewer:** Backend Architect (API Specialist Gate)
- **Ticket:** `KAN-760` (`[SEC-AGENT-011][HIGH] AI Token Budget Cap Bypasses Across BudgetEnforcer, sticky_promo_ai, InAppSdkHarness, and Cancellation Reservation Leaks`)
- **Commit Reviewed:** `bc4c7bf5` (`main`)
- **Verdict:** **APPROVED**

## Scope & Files Audited
- `agent/budget.py`
- `agent/harnesses/in_app_sdk.py`
- `agent/validation/service.py`
- `kanban/api/v1/sticky_promo_ai.py`
- `docs/qa/KAN-760/git-diff.patch`
- `docs/qa/KAN-760/message-to-reality-checker.md`

## Evaluation
1. **Atomic Hierarchical Ledger Enforcement (`agent/budget.py`):**
   - `BudgetEnforcer.reserve()` atomically selects and locks both workspace-wide (`project_id IS NULL`) and project-scoped (`project_id = :proj_id`) `ai_token_ledgers` rows in deterministic order (`ORDER BY project_id NULLS FIRST, period_kind ASC, id ASC`) so project calls cannot bypass workspace caps and cap breaches leave zero partial reservations.
2. **Fail-Closed Budget Context & Cancellation Cleanup (`in_app_sdk.py` & `validation/service.py`):**
   - Removes dummy UUID fallbacks in `InAppSdkHarness._run_inner()`, raising `ProviderPolicyError` (`BUDGET_CONTEXT_MISSING` / `BUDGET_CONTEXT_INVALID`) when `budget_enforcer` is configured without valid `workspace_id`/`provider_config_id`.
   - Wraps `AgentValidationService.execute_prepared()` Phase 2 in `try / finally` with `await asyncio.shield(self._phase3_settle_budget(...))` so `CancelledError` always releases reserved validation tokens.
3. **Sticky Promo AI Budget Wiring (`kanban/api/v1/sticky_promo_ai.py`):**
   - Resolves `BudgetEnforcer` (via `svc-agent-runtime` when available so RLS-protected ledgers are enforced even for `EDIT`-only callers) and `provider_config_id`, mapping `BudgetExceeded` (`AI_BUDGET_EXCEEDED`) cleanly to RFC 7807 HTTP `429`.
4. **Verification & Quality Gates:**
   - `4 passed` (`test_sec_agent_011.py -q -W error`), `167 passed` targeted (`-q -W error`), `1228 passed` full regression; coverage: `budget.py` 100%, `validation/service.py` 98%, `sticky_promo_ai.py` 98%, `in_app_sdk.py` 97%, `test_sec_agent_011.py` 99% (combined 98%); all static gates clean.
