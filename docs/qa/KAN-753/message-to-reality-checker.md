## Turn-1 Primary Source Files

Inspect these primary non-`docs/qa/` files directly via `repo_read_file` on Turn 1:

| File | Exact HEAD Line Range | Role |
| :--- | :--- | :--- |
| `kanban/realtime/hub.py` | `L129-L131, L297-L299, L1173-L1408, L1447-L1500, L1612-L1616` | Primary Source |
| `kanban/api/sse.py` | `L164-L173, L195-L205` | Primary Source |
| `kanban/tests/realtime/test_sec_rltime_010.py` | `L1-L914` | Test |
| `kanban/tests/realtime/test_notification_realtime_isolation.py` | `L190-L236` | Test |

---

# Reality-Checker Forensic Orientation: KAN-753 (SEC-RLTIME-010)

## Summary of Additive Security Hardening (`CWE-672`)
- **Canonical-only `subscribed_channels` and dedicated `channel_aliases` tracking (`kanban/realtime/hub.py`, `kanban/api/sse.py`):**
  - Added `channel_aliases: dict[str, str] = field(default_factory=dict)` (mapping `alias -> canonical_channel`) on both `WebSocketConnection` and `SSEConnection`.
  - Added `RealtimeHub.bind_connection_channel()`, `_get_channel_aliases()`, and `_purge_aliases_for_canonical()`: `conn.subscribed_channels` now stores strictly canonical channel keys (`issue:<uuid>`, `project:<uuid>`, `workspace:<uuid>`, `user:<uuid>`, `doc:<uuid>`, `workspace:stickies`) while non-canonical key/slug/32-hex aliases (plus `notifications:self -> user:<uuid>`) are tracked in `conn.channel_aliases`.
  - Preserved 100% of `KAN-752` (`SSEConnection.closed`, `_close_and_drain()`, `_SSELifecycleIterator`, `_SSEStreamingResponse`, and `_is_connection_closed`) intact.
- **Unsubscribe alias eviction with unchanged wire DTO (`kanban/realtime/hub.py`):**
  - Updated `RealtimeHub.handle_unsubscribe()` (with `_needs_db_channel_resolution()`, `_resolve_unsubscribe_canonical()`, and `_resolve_unsubscribe_fallbacks()`) so unsubscribing via EITHER a key alias (e.g. `issue:KAN-1`, `project:KAN`, `notifications:self`) OR a canonical UUID (`issue:<uuid>`, `project:<uuid>`, `user:<uuid>`) removes the canonical channel from `conn.subscribed_channels`, purges all aliases pointing to it from `conn.channel_aliases`, and echoes the client's requested channel string in `unsubscribe_ack` while stopping all subsequent events.
- **Mid-session access revocation alias purge (`kanban/realtime/hub.py`):**
  - Updated `_match_channel()` and `_resolve_notification_candidates()` to resolve tracked aliases only while their canonical target remains in `conn.subscribed_channels`, preserving original alias `channel` field values on delivered events.
  - Updated `_dispatch_single_candidate()` so when `authorize_event_recipients()` detects revoked access and removes the canonical channel from `conn.subscribed_channels`, `_purge_aliases_for_canonical(conn, revoked_chan)` immediately purges all aliases pointing to that canonical channel so future events match zero candidates and execute zero DB RLS lookups.
- **Uniform `MAX_CHANNELS_PER_CONNECTION` (64) cap across WS and SSE (`kanban/realtime/hub.py`, `kanban/api/sse.py`):**
  - `handle_subscribe()` counts distinct canonical channels in `conn.subscribed_channels` (deduplicating alias + canonical UUID for the same resource without bloating to 128 entries) and rejects > 64 distinct channels with `CHANNEL_LIMIT_EXCEEDED`.
  - `_bind_sse_channels()` binds canonical keys via `hub.bind_connection_channel()` with the 64-channel cap, and `_stream_replay_frames()` passes `[*conn.subscribed_channels, *conn.channel_aliases]` to `replayer.replay_events()` to preserve `notifications:self` replay channel semantics.

## Proof Artifacts in `docs/qa/KAN-753/`
- `git-diff.patch`: Unified diff generated via `git show --format="" HEAD -- kanban/`.
- `unit-test-results.txt`: Raw `-W error` pytest output across `kanban/tests/realtime/test_sec_rltime_010.py`, `kanban/tests/realtime/test_sec_rltime_009.py`, and `kanban/tests/realtime/` (125 passed, 0 failed, 0 warnings; `kanban/api/sse.py`: 99% statement+branch coverage, `kanban/realtime/hub.py`: 97% statement+branch coverage, total: 97%).
- `build-check.txt`: Raw outputs of `uv run ruff check .` (pass), `uv run ruff format --check .` (4288 files pass), `uv run mypy` scoped to all 4 KAN-753 files (0 issues; repo-wide `uv run mypy` reports only 4 pre-existing errors in untouched `kanban/tests/ops/test_sec_opsio_007.py`), `uv run lint-imports` (2 kept, 0 broken), and `uv run python -m scripts.check_no_dashes --all` (0 errors).
- `contract-sample.json`: Canonical authorized vs. revoked/unsubscribe/cap-exceeded contract examples. Screenshots: N/A - Non-UI Ticket.
- `changed-files-manifest.txt`: SHA-256 integrity manifest verified via `sha256sum -c`.
