## Turn-1 Primary Source Files

Inspect these primary non-`docs/qa/` files directly via `repo_read_file` on Turn 1:

| File | Exact HEAD Line Range | Role |
| :--- | :--- | :--- |
| `kanban/api/sse.py` | `L24-L30, L74-L108, L126-L149, L191-L198` | Primary Source |
| `kanban/api/ws.py` | `L32-L38, L343-L351, L380-L395, L415-L433` | Primary Source |
| `kanban/realtime/hub.py` | `L24-L1020` | Primary Source |
| `kanban/realtime/replay.py` | `L9-L23, L32-L47, L263-L286, L325-L332` | Primary Source |
| `kanban/tests/realtime/test_sec_rltime_006.py` | `L1-L411` | Test |

---

# Reality-Checker Forensic Orientation: KAN-644 (`SEC-RLTIME-006`)

## Summary of Additive Security Hardening
- **Finding Closed:** `SEC-RLTIME-006` (`CWE-20`, High) - Unvalidated Unicode/overflowing issue sequence digits, unbounded replay cursor, JSON-escaped UTF-16 lone surrogates in `/ws` and `/sse`, and `/sse` post-register connection slot leak.
- **Target Files Modified/Added:**
  - `kanban/realtime/hub.py`
  - `kanban/realtime/replay.py`
  - `kanban/api/ws.py`
  - `kanban/api/sse.py`
  - `kanban/tests/realtime/test_sec_rltime_006.py`

## Key Controls Implemented
1. **Strict ASCII 32-Bit Issue Sequence Validation (`kanban/realtime/hub.py`):**
   - Added `MAX_PG_INT32 = (1 << 31) - 1` (`2147483647`) and `_parse_issue_sequence_id(seq_str)` requiring `seq_str.isascii() and seq_str.isdigit()` and `1 <= seq_id <= MAX_PG_INT32` (matching PostgreSQL `issues.sequence_id` `int4` column bounds) across both `_resolve_issue_channel` and `_classify_issue_or_workspace`.
   - Added `contains_lone_surrogates(channel)` fail-closed rejection in `resolve_channel` and `_parse_channel_request`.
2. **Strict ASCII 64-Bit BIGINT Replay Cursor Validation (`kanban/realtime/replay.py`):**
   - Added `MAX_PG_BIGINT = (1 << 63) - 1` (`9223372036854775807`) and `_parse_cursor(last_event_id)` rejecting booleans, lone surrogates, non-ASCII/Unicode digits, underscore literals (`1_0`), negative numbers, and integers `> MAX_PG_BIGINT` fail-closed with `ReplayResult(resync_required=True, latest_event_id="0", events=[])` before hitting PostgreSQL.
3. **Post-Decode UTF-16 Lone-Surrogate Rejection (`kanban/api/ws.py`, `kanban/api/sse.py`):**
   - `handle_ws_connection` checks `contains_lone_surrogates` on `mcp_session_id`, raw inbound `text_payload` (before `.encode("utf-8")`), and decoded JSON `data` (after `json.loads`), returning `INVALID_UTF8_SURROGATE` without echoing tainted `req_id` values or crashing the WebSocket loop.
   - `handle_sse_endpoint` checks `contains_lone_surrogates(channels_raw)` and `contains_lone_surrogates(last_event_id)` before `hub.register_connection(conn)` (returning HTTP `422 INVALID_UTF8_SURROGATE` `application/problem+json`), and `_bind_sse_channels` wraps channel resolution in `try ... except Exception: await hub.unregister_connection(conn.id); raise` so setup errors never leak connection slots.

## Verification Proof Index
- `docs/qa/KAN-644/git-diff.patch`: Scoped unified diff against `fix/KAN-807-ws-subscribe-nplus1` containing only KAN-644 changes.
- `docs/qa/KAN-644/unit-test-results.txt`: `uv run pytest kanban/tests/realtime/test_sec_rltime_006.py kanban/tests/realtime/ -q -W error --cov=kanban.realtime --cov=kanban.api.ws --cov=kanban.api.sse --cov=kanban.tests.realtime.test_sec_rltime_006 --cov-report=term-missing` -> `85 passed in 66.29s`, `0` warnings (`kanban/api/sse.py` 98%, `kanban/api/ws.py` 96%, `kanban/realtime/hub.py` 96%, `kanban/realtime/replay.py` 99%, `kanban/realtime/rls_filter.py` 100%, `kanban/realtime/__init__.py` 100%, `kanban/tests/realtime/test_sec_rltime_006.py` 100%).
- `docs/qa/KAN-644/build-check.txt` and `docs/qa/KAN-644/build-or-typecheck.txt`: `ruff check .`, `ruff format --check .`, `mypy`, `lint-imports`, and `python -m scripts.check_no_dashes --all` all exited `0`.
- `docs/qa/KAN-644/contract-sample.json`: Canonical wire payloads for valid Unicode/BIGINT happy path and rejected surrogate/overflow/superscript inputs.
- `docs/qa/KAN-644/changed-files-manifest.txt`: SHA-256 manifest verified via `sha256sum -c`.
- Visual browser screenshots: `N/A - Non-UI Ticket (zero frontend component/style changes)`.
