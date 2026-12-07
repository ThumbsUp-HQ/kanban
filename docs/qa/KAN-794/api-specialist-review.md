# API Specialist Review - KAN-794

- **Ticket:** `KAN-794` - `[SEC-RLTIME-004][HIGH] Fail-Open RLS Authorization on Object-Less Outbox Events and Unfiltered Security Event Replay`
- **Commit:** Merged on `main` (`2bb29ef2`)
- **Reviewer:** `backend-architect` (API Specialist Gate)
- **Verdict:** **APPROVED**

## Executive Summary

This change closes `SEC-RLTIME-004` (`CWE-863`) across `kanban/realtime/rls_filter.py`, `kanban/realtime/replay.py`, and `kanban/realtime/hub.py`. Object-less non-notification outbox events now fail closed (`set()`) unless explicitly allowlisted (`workspace.updated`) and backed by active non-guest workspace membership, `security.*`/`internal.*`/`system.*`/`audit.*` topics are unconditionally dropped from client fan-out and replay, `sticky.*` events require a non-null `object_id`, and `workspace:*` channel subscriptions reject guests, inactive principals, and ephemeral script tokens.

## Technical Audit

### 1. Fail-Closed Object-Less Authorization & Topic Exclusions
- **File:** `kanban/realtime/rls_filter.py` (`EXCLUDED_CLIENT_TOPIC_PREFIXES`, `WORKSPACE_ALLOWLISTED_TOPICS`, `is_excluded_client_topic`, `requires_object_id`, `authorize_workspace_principals`, `_authorize_objectless_event`, `authorize_event_recipients`)
- **Verified Implementation:**
  - `authorize_event_recipients` immediately returns `set()` for `is_excluded_client_topic(topic)` (`security.*`, `internal.*`, `system.*`, `audit.*`) and for `requires_object_id(topic)` (`sticky.*`) when `object_id is None`.
  - When both `object_id` and `project_id` are `None`, `_authorize_objectless_event` allows recipient-scoped notification topics, authorizes `WORKSPACE_ALLOWLISTED_TOPICS` (`{"workspace.updated"}`) strictly via `authorize_workspace_principals` (requiring `ACTIVE`, non-`SCRIPT_EPHEMERAL`, internal `SERVER_ADMIN`/`WORKSPACE_ADMIN`/`WORKSPACE_MEMBER` role binding, and `NOT EXISTS` `WORKSPACE_GUEST`), and returns `set()` for all other topics.

### 2. Hardened Outbox Replay & Workspace Channel Subscriptions
- **Files:** `kanban/realtime/replay.py`, `kanban/realtime/hub.py`
- **Verified Implementation:**
  - `OutboxReplayer._fetch_and_filter_events` skips `is_excluded_client_topic` and object-less `sticky.*` events, restricts object-less non-notification events to `WORKSPACE_ALLOWLISTED_TOPICS`, and verifies `authorize_workspace_principals` before delivering them.
  - `RealtimeHub._principal_can_subscribe_workspace` and `_filter_authorized_workspace_channels` enforce active non-guest workspace membership on `workspace:<id>` and non-guest role binding on `workspace:stickies` across both single-channel and batch subscribe paths.

## Verification Proof Audit

- **Targeted & Regression Suites (`docs/qa/KAN-794/unit-test-results.txt`):**
  - `kanban/tests/realtime/test_sec_rltime_004.py`: **4 passed in 1.99s**.
  - Full realtime + achievement regression suite: **105 passed in 75.95s**.
- **Code Coverage (`docs/qa/KAN-794/unit-test-results.txt`):**
  - `kanban/realtime/hub.py`: `843` stmts (`15` miss), `324` branches (`22` partial) -> **97%**.
  - `kanban/realtime/replay.py`: `158` stmts (`1` miss), `64` branches (`1` partial) -> **99%**.
  - `kanban/realtime/rls_filter.py`: `101` stmts (`0` miss), `40` branches (`0` partial) -> **100%**.
  - `kanban/tests/realtime/test_sec_rltime_004.py`: `267` stmts (`3` miss) -> **99%**.
  - Combined total: `1369` stmts, `450` branches -> **98%**.
- **Static & Quality Gates (`docs/qa/KAN-794/build-check.txt`):**
  - `ruff check .`, `ruff format --check .` (`3790` files), `mypy` (`1583` files), `lint-imports` (`2 kept, 0 broken`), `check_no_dashes --all`: all clean.

## Final Verdict

**APPROVED** - `SEC-RLTIME-004` (`KAN-794`) is cleanly closed fail-closed across live fan-out, replay, and workspace subscriptions with `97%-100%` coverage and clean static gates.
