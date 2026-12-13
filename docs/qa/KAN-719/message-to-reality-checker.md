## Turn-1 Primary Source Files

Inspect these primary non-`docs/qa/` files directly via `repo_read_file` on Turn 1:

| File | Exact HEAD Line Range | Role |
| :--- | :--- | :--- |
| `agent/providers/circuit_breaker.py` | `L6-L318` | Primary Source |
| `agent/providers/router.py` | `L275-L525` | Primary Source |
| `agent/tests/test_sec_agent_005.py` | `L1-L518` | Test |

---

# Verification Orientation for reality-checker - KAN-719 (SEC-AGENT-005)

## Summary of Hardening Changes
KAN-719 closes `SEC-AGENT-005` (`CWE-400` - Permanent `HALF_OPEN` Circuit Breaker Wedge on Non-Availability Errors, Task Cancellation, or Failing `health_probe`) additively across `agent/providers/circuit_breaker.py` and `agent/providers/router.py` while preserving all existing breaker state transitions, failover behavior, and `FixtureLLMProvider` parity:

1. **CircuitBreaker Probe Lifecycle, Deadline TTL, and Bounded Transition Log (`agent/providers/circuit_breaker.py`):**
   - Added `release_probe(workspace_id, provider_config_id)` and `@contextmanager probe_slot(workspace_id, provider_config_id)` clearing `probe_in_flight` and `probe_started_at` on any unsettled exit (`BaseException` / `CancelledError`, non-availability errors, skipped providers, or unhealthy `health_probe`), while ensuring concurrent denied callers (`allowed=False`) never clear another caller's active probe slot.
   - Updated `CircuitBreaker.record_failure` so non-availability errors (`ProviderRefusal`, `ProviderSafetyBlock`, `ProviderSchemaError`, `ProviderPolicyError`) immediately invoke `release_probe(...)` before returning.
   - Added `probe_started_at: float | None` and `probe_deadline_s: float = DEFAULT_PROBE_DEADLINE_S` (`120.0s`) with `_expire_stale_probe` invoked by `get_state` and `can_attempt`, preventing orphaned `HALF_OPEN` slots from wedging permanently while remaining compatible with direct state injection (`probe_started_at=None`).
   - Bounded `_transition_log` using `collections.deque(maxlen=max_transition_log)` (`DEFAULT_MAX_TRANSITION_LOG = 1000`).

2. **Router Dispatch & Cancellation Cleanup (`agent/providers/router.py`):**
   - Wrapped candidate attempts across `stream_complete`, `generate_structured`, `probe_tool_call`, `embed_batch`, and `health_probe` in `with self._breakers.probe_slot(self.workspace_id, cid) as allowed:`.
   - Extracted `_close_stream_iter` and `_probe_stream_first_chunk` so `stream_complete` and `_stream_tail` close `stream_iter` (`aclose()`) cleanly and release `probe_in_flight` on `CancelledError`, non-availability errors, TTFT breaches, and failover retries.

## Observed Evidence & Metrics
- **Unit & Regression Tests (`docs/qa/KAN-719/unit-test-results.txt`):** `351 passed in 17.02s` under `pytest -q -W error` (0 warnings) across `agent/tests/test_sec_agent_005.py`, `agent/tests/providers/`, `agent/tests/test_sec_agent_002.py`, `agent/tests/test_sparkle_pipeline.py`, `agent/tests/cli/test_validate_sticky_promo.py`, and `kanban/tests/api/test_sec_agent_001.py`.
- **Statement + Branch Coverage:** `agent/providers/circuit_breaker.py` = `100%` (165 stmts, 44 branches), `agent/providers/router.py` = `95%`, `agent/tests/test_sec_agent_005.py` = `96%`, combined = `96%`.
- **Static Gates (`docs/qa/KAN-719/build-check.txt`):** `ruff check .` (0 errors), `ruff format --check .` (3790 files formatted), `mypy` (1583 source files, 0 issues), `lint-imports` (2 kept, 0 broken), and `python -m scripts.check_no_dashes --all` all exited `0`.
- **Visual Browser Screenshots:** `N/A - Non-UI Ticket (pure internal backend/DB/CLI/infrastructure security hardening with zero UI changes)`.
