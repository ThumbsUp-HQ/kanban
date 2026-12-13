## Turn-1 Primary Source Files

Inspect these primary non-`docs/qa/` files directly via `repo_read_file` on Turn 1:

| File | Exact HEAD Line Range | Role |
| :--- | :--- | :--- |
| `kanban/realtime/hub.py` | `L587-L653, L659-L668, L811-L819, L1108-L1154` | Primary Source |
| `kanban/realtime/replay.py` | `L14-L300` | Primary Source |
| `kanban/realtime/rls_filter.py` | `L19-L36, L44-L58, L65-L84, L140-L244` | Primary Source |
| `kanban/tests/realtime/test_rls_event_filter.py` | `L30-L41, L162-L183` | Test |
| `kanban/tests/realtime/test_sec_rltime_001.py` | `L20-L26, L310-L324, L400-L413, L525-L537` | Test |
| `kanban/tests/realtime/test_sec_rltime_004.py` | `L1-L857` | Test |

---

# KAN-794 Reality-Checker Verification Packet (SEC-RLTIME-004)

- **Ticket:** `KAN-794` (`[SEC-RLTIME-004][HIGH] Fail-Open RLS Authorization on Object-Less Outbox Events and Unfiltered Security Event Replay`, `CWE-863`)
- **Branch:** `fix/KAN-794-realtime-rls-replay-filter` (branched from `22393015`)

## Summary of Implemented Controls

1. **Fail-Closed Object-Less Authorization & Topic Filtering (`kanban/realtime/rls_filter.py`):**
   - Added `EXCLUDED_CLIENT_TOPIC_PREFIXES = ("security.", "internal.", "system.", "audit.")`, `WORKSPACE_ALLOWLISTED_TOPICS = frozenset({"workspace.updated"})`, `is_excluded_client_topic()`, `requires_object_id()`, and `authorize_workspace_principals()`.
   - Updated `authorize_event_recipients()` (with `_authorize_objectless_event()`) so:
     - Internal/security/system/audit topics fail closed (`set()`) before candidate or notification checks.
     - `sticky.*` events lacking non-null `object_id` fail closed (`set()`).
     - Non-notification events lacking both `object_id` and `project_id` fail closed (`set()`), unless explicitly allowlisted in `WORKSPACE_ALLOWLISTED_TOPICS` and verified against active non-guest `SERVER_ADMIN` / `WORKSPACE_ADMIN` / `WORKSPACE_MEMBER` role bindings in `role_bindings` (`app_effective_principal_set_for`, blocking `WORKSPACE_GUEST`, `DISABLED`, `SCRIPT_EPHEMERAL`, role-less, and project-only principals).
2. **Replay Defense-in-Depth (`kanban/realtime/replay.py`):**
   - Updated `OutboxReplayer._fetch_and_filter_events()` and `_match_channel()` so excluded client topics (`security.*`, `internal.*`, `system.*`, `audit.*`) and `sticky.*` events lacking `object_id` are dropped, allowlisted workspace topics enforce `authorize_workspace_principals()`, and any unallowlisted non-notification object-less events are dropped instead of failing open.
3. **Workspace Channel Subscription Guard (`kanban/realtime/hub.py`):**
   - Added `RealtimeHub._principal_can_subscribe_workspace()` and `_filter_authorized_workspace_channels()`, wired into `_resolve_workspace_channel()`, `resolve_channel()`, and `_resolve_channels_batch()`, rejecting `WORKSPACE_GUEST`, `DISABLED`, `SCRIPT_EPHEMERAL`, and cross-workspace principals on `workspace:*` channels and requiring a non-guest role binding for `workspace:stickies`.
4. **Tests & Regression Alignment:**
   - Updated `kanban/tests/realtime/test_rls_event_filter.py` (`test_authorize_event_recipients_no_target_id_fails_closed`) and `kanban/tests/realtime/test_sec_rltime_001.py` (passing `project_id=fixtures["proj_id"], topic="project.updated"` for `maya_id` `PROJECT_ADMIN` fan-out fixtures).
   - Added `kanban/tests/realtime/test_sec_rltime_004.py` covering positive workspace/sticky/issue/notification parity, negative fail-closed exploit closure, standalone/production WS+SSE parity, and group-inherited `WORKSPACE_MEMBER` vs `WORKSPACE_GUEST` + cursor boundaries.

## Verification Summary (Observed Locally)

- Targeted security suite: `pytest kanban/tests/realtime/test_sec_rltime_004.py -q -W error` -> `4 passed in 1.99s` (0 warnings).
- Full realtime + achievement regression suite: `pytest kanban/tests/realtime/ kanban/tests/achievements/test_metric_evaluator.py -q -W error --cov=... --cov-report=term-missing` -> `105 passed in 75.95s` (0 warnings).
- Coverage (`--cov-report=term-missing`): `kanban/realtime/rls_filter.py` `100%`, `kanban/realtime/replay.py` `99%`, `kanban/realtime/hub.py` `97%`, `kanban/tests/realtime/test_sec_rltime_004.py` `99%`, combined `98%`.
- Static gates (`docs/qa/KAN-794/build-check.txt`): `ruff check .`, `ruff format --check .` (3790 files), `mypy` (1583 files), `lint-imports` (2 kept, 0 broken), and `python -m scripts.check_no_dashes --all` all exit `0`.
