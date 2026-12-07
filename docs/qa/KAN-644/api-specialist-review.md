# API Specialist Review - KAN-644 (`[SEC-RLTIME-006][HIGH]`)

- **Ticket:** `KAN-644` - Unvalidated Issue Sequence Digits, Unbounded Replay Cursor, and JSON Lone-Surrogate Bypass in WS and SSE
- **Commit Reviewed:** `c5a77884` (merged locally on `main`)
- **Reviewer Role:** Backend Architect (`backend-architect` subagent)
- **Verdict:** **APPROVED**

---

## Executive Summary

Commit `c5a77884` closes all three `CWE-20` input validation crashes and the SSE connection-slot leak across `kanban/realtime/hub.py`, `kanban/realtime/replay.py`, `kanban/api/ws.py`, and `kanban/api/sse.py` while preserving all valid WS/SSE subscriptions, emoji/Unicode payloads, and cursor replay behavior:

1. **Strict ASCII Bounded Issue Sequence Parsing (`kanban/realtime/hub.py`):**
   - Adds `MAX_PG_INT32 = (1 << 31) - 1` and `_parse_issue_sequence_id(seq_str)` requiring `seq_str.isascii() and seq_str.isdigit()` and `1 <= seq_id <= MAX_PG_INT32`, applied in both `_resolve_issue_channel` and `_classify_issue_or_workspace` (blocking Unicode superscript/Arabic-Indic digits and PostgreSQL integer overflows).
   - `_parse_channel_request` rejects channels containing UTF-16 lone surrogates (`contains_lone_surrogates(channel)`), shared by both `resolve_channel` and `_resolve_channels_batch`.
2. **Bounded 64-Bit Replay Cursor (`kanban/realtime/replay.py`):**
   - Adds `MAX_PG_BIGINT = (1 << 63) - 1` and `_parse_cursor(last_event_id)` rejecting `bool`, empty, lone-surrogate, non-ASCII, non-digit, `< 0`, and `> MAX_PG_BIGINT` cursors with `ReplayResult(resync_required=True, latest_event_id="0", events=[])`.
3. **Post-`json.loads` Lone-Surrogate Guard in WebSocket (`kanban/api/ws.py`):**
   - Rejects lone surrogates in `mcp_session_id` before registration (`WS_CLOSE_UNAUTHENTICATED`, `INVALID_UTF8_SURROGATE`), in raw `text_payload`, and recursively in decoded `data` after `json.loads` (`{"type": "error", "code": "INVALID_UTF8_SURROGATE", ...}`, omitting `req_id` if tainted) without terminating healthy WebSocket loops.
4. **SSE Lone-Surrogate Guard & Zero Slot Leak (`kanban/api/sse.py`):**
   - Validates `channels`/`channel` and `Last-Event-ID`/`last_event_id` with `contains_lone_surrogates` prior to registration, returning `422 application/problem+json` (`INVALID_UTF8_SURROGATE`).
   - Extracts `_bind_sse_channels` with `try ... except Exception: await hub.unregister_connection(conn.id); raise`, eliminating connection-slot leaks on post-registration setup errors.

---

## API Contract, Error Codes & Verification Evidence

- **Error Codes:** Canonical `INVALID_UTF8_SURROGATE` (`422` RFC 7807 on `/sse`, structured error frame on `/ws`, `4401` on tainted `mcp_session`), `NOT_FOUND` on invalid channel names, and `resync_required=True` on invalid replay cursors.
- **Tests & Coverage (`docs/qa/KAN-644/unit-test-results.txt`, `EXIT_CODE=0`):**
  - `kanban/tests/realtime/test_sec_rltime_006.py` + `kanban/tests/realtime/`: **85 passed in 66.29s** (`TOTAL: 1507 stmts, 500 branches -> 97%`).
  - Touched module coverage: `kanban/api/sse.py` **98%**, `kanban/api/ws.py` **96%**, `kanban/realtime/hub.py` **96%**, `kanban/realtime/replay.py` **99%**, `kanban/realtime/rls_filter.py` **100%**, `kanban/tests/realtime/test_sec_rltime_006.py` **100%**.
- **Static Gates (`docs/qa/KAN-644/build-check.txt`, `EXIT_CODE=0`):** `ruff check`, `ruff format --check` (`3625 files`), `mypy` (`1543 source files`), `lint-imports` (`Contracts: 2 kept, 0 broken`), and `scripts.check_no_dashes --all`.

## Final Verdict

**APPROVED** - Commit `c5a77884` cleanly closes `SEC-RLTIME-006` with strict ASCII/range bounds, recursive lone-surrogate rejection, zero SSE slot leaks, and `96%-99%` coverage across all touched modules.
