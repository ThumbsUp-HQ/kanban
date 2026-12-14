# API Specialist Gate Review (Round 2) - KAN-753 (`SEC-RLTIME-010`)

- **Ticket:** `KAN-753` (`[SEC-RLTIME-010][MEDIUM] Orphaned Key-Based Channel Aliases on Unsubscribe, Mid-Session Revocation, and SSE Channel Cap`, `CWE-672`, `A01:2021 - Broken Access Control`)
- **Reviewer Role:** `backend-architect` (Native Custom Sub-Agent, Read-Only Sandbox)
- **Merged `main` Commits Reviewed:** `22f84baa08bde3f84160318618d7b16d996d6722` (Round-2 remediated `main` HEAD; `KAN-753` merge commit `c82638d88c50ddf657083a9b52c2b56603b21445`, builder commit `84cc3906f06c75bd9f5a41b8e43155e4430b055a`)
- **Verdict:** **APPROVED**

---

## 1. Executive Summary & Round-2 Delta Verification

I re-verified `docs/qa/KAN-753/build-check.txt`, `kanban/tests/ops/test_sec_opsio_007.py:985-1002`, and `docs/qa/KAN-753/changed-files-manifest.txt` directly from disk at `main` HEAD `22f84baa08bde3f84160318618d7b16d996d6722` alongside the previously audited `KAN-753` implementation files (`kanban/realtime/hub.py`, `kanban/api/sse.py`, `kanban/tests/realtime/test_sec_rltime_010.py`, and `kanban/tests/realtime/test_notification_realtime_isolation.py`, whose SHA-256 digests remain unchanged from `c82638d88c50ddf657083a9b52c2b56603b21445`).

- **Round-1 Blocker Resolution (Verified Closed):** `kanban/tests/ops/test_sec_opsio_007.py:990` and `999` now use explicit `cast("KeySource", SimpleNamespace(...))` typing, and `docs/qa/KAN-753/build-check.txt:1-36` passes all 5 static quality gates with `EXIT=0` (`ruff check .`, `ruff format --check .`, repo-wide `mypy` across all `1760` source files with `0` issues, `lint-imports` `2 kept, 0 broken`, and `check_no_dashes --all`).
- **`SEC-RLTIME-010` (`CWE-672`) Closure (Verified Fail-Closed):** Canonical-only `conn.subscribed_channels`, bidirectional `channel_aliases` eviction on `unsubscribe` and mid-session RLS revocation (zero orphaned DB RLS query overhead), uniform `MAX_CHANNELS_PER_CONNECTION` (`64`) enforcement across `/ws` and `/sse`, `KAN-752` close/drain lifecycle preservation, `>=95%` coverage (`99%` on `kanban/api/sse.py`, `97%` on `kanban/realtime/hub.py`), and 100% WebSocket/SSE wire contract stability are all verified.

---

## 2. Direct-From-Disk Security & Contract Audit

### 2.1 Canonical-Only `subscribed_channels` & Alias Tracking
- **`WebSocketConnection.channel_aliases` (`kanban/realtime/hub.py:129-130`) & `SSEConnection.channel_aliases` (`kanban/realtime/hub.py:298-299`):**
  - Both connection dataclasses track `channel_aliases: dict[str, str] = field(default_factory=dict)` mapping `requested_alias -> canonical_channel`.
- **`RealtimeHub.bind_connection_channel` (`kanban/realtime/hub.py:1189-1203`):**
  - Stores strictly canonical channel identifiers (`issue:<uuid>`, `project:<uuid>`, `workspace:<uuid>`, `workspace:stickies`, `doc:<uuid>`, `user:<uuid>`) in `conn.subscribed_channels` and records `aliases[requested_ch] = canonical_ch` only when `requested_ch != canonical_ch` (`issue:PROJ-1`, `project:PROJ`, `workspace:<slug>`, 32-hex unhyphenated UUIDs, and `notifications:self -> user:<principal_uuid>`).
  - Computes `is_new = canonical_ch not in conn.subscribed_channels` prior to insertion, preventing duplicate replay when subscribing to both an alias and canonical UUID for the same object (`kanban/realtime/hub.py:1251-1256`).

### 2.2 Bidirectional Alias Eviction on Unsubscribe (`handle_unsubscribe`)
- **`RealtimeHub._needs_db_channel_resolution`, `_resolve_unsubscribe_canonical`, `_resolve_unsubscribe_fallbacks`, and `handle_unsubscribe` (`kanban/realtime/hub.py:1286-1404`):**
  - Unsubscribing via a tracked alias (`channel in aliases`, 0 DB queries), via a canonical or 32-hex UUID (`_try_parse_uuid`, 0 DB queries, rejecting cross-workspace and cross-principal UUIDs at `L1316-L1319`), or via an unmapped key/slug alias after subscribing by UUID (`_resolve_unsubscribe_fallbacks` under `RLSContext(principal_id=conn.principal_id, workspace_id=conn.workspace_id)` at `L1345-L1358`) removes `canonical_ch` from `conn.subscribed_channels` and purges every alias pointing to `canonical_ch` via `_purge_aliases_for_canonical(conn, canonical_ch)` (`L1179-L1187`, `L1381`, `L1388`, `L1392`, `L1395`).
  - Echoes the caller's requested channel strings in `unsubscribe_ack.channels` while preserving anti-enumeration for unsubscribed or unauthorized targets.

### 2.3 Mid-Session Access Revocation Alias Purge & Zero Orphaned RLS Queries
- **`RealtimeHub._match_channel` (`kanban/realtime/hub.py:1447-1469`) & `_resolve_notification_candidates` (`kanban/realtime/hub.py:1471-1500`):**
  - Resolves `canonical = aliases.get(chan)` **only** while `canonical is not None and canonical in conn.subscribed_channels` (`L1463`, `L1494-L1495`), returning the client's original alias `chan` for outbound `event.channel` attribution.
- **`RealtimeHub._dispatch_single_candidate` (`kanban/realtime/hub.py:1592-1623`):**
  - When delivery-time `authorize_event_recipients()` (`L1636-L1638`) rejects `conn.principal_id`, `revoked_chan` (`issue:<uuid>` or `doc:<uuid>`) is removed from `conn.subscribed_channels` (`L1613`), `cls._purge_aliases_for_canonical(conn, revoked_chan)` purges all aliases pointing to `revoked_chan` (`L1614`), and `{"type": "channel.revoked", "channel": revoked_chan}` is dispatched (`L1615-L1616`).
  - Subsequent events for that revoked object match `0` candidates in `_resolve_candidate_connections()` (`L1631-L1633`) and execute **zero** SQL queries (`_assert_zero_sql_dispatch` verified in `kanban/tests/realtime/test_sec_rltime_010.py:242-254`, `618-622`).

### 2.4 Uniform `MAX_CHANNELS_PER_CONNECTION` (`64`) Cap & `KAN-752` Preservation
- **WebSocket (`kanban/realtime/hub.py:1220-1239`):** Enforces `MAX_CHANNELS_PER_CONNECTION` (`64`) on distinct canonical entries in `conn.subscribed_channels`; re-subscribing an already-subscribed resource succeeds without consuming an extra slot, while a 65th distinct channel (and any unauthorized channel when at cap) returns `subscribe_error` with `code: "CHANNEL_LIMIT_EXCEEDED"`.
- **SSE (`kanban/api/sse.py:160-171`, `195-204`, `299-311`):** Rejects `> 64` requested channels upfront with HTTP `422 CHANNEL_LIMIT_EXCEEDED` (`application/problem+json`), enforces `len(conn.subscribed_channels) >= MAX_CHANNELS_PER_CONNECTION` in `_bind_sse_channels` while storing strictly canonical keys via `hub.bind_connection_channel(conn, ch, canonical_ch)` (`64` entries for `64` aliases, never `128`), and passes `[*conn.subscribed_channels, *conn.channel_aliases]` in `_stream_replay_frames` so `notifications:self` replay framing remains intact.
- **`KAN-752` Lifecycle Preservation:** `SSEConnection.closed`, `_close_and_drain()` (`kanban/realtime/hub.py:302-349`, `576-577`, `1431-1433`), `_SSELifecycleIterator`, and `_SSEStreamingResponse` (`kanban/api/sse.py:45-107`, `177-257`) remain 100% intact.

---

## 3. Wire Contract, Test Coverage & Quality Gate Verification

- **Wire Contract Stability (`docs/qa/KAN-753/contract-sample.json:1-93`):** `subscribe_ack`, `unsubscribe_ack`, `subscribe_error` (`NOT_FOUND`, `CHANNEL_LIMIT_EXCEEDED`), `event` (retaining client-requested alias in `channel`), `channel.revoked` (emitting canonical key in `channel`), `resync_required`, SSE `id:`/`event:`/`data:` frames, and RFC 7807 `401`/`422`/`429` error responses are 100% preserved.
- **Test Execution & Module Coverage (`docs/qa/KAN-753/unit-test-results.txt:1-144`):**
  - **`125 passed in 141.12s`**, `0` failures, `0` warnings (`-W error`) across `test_sec_rltime_010.py` (`9 passed` across all 4 required test categories and 4 deployment modes), `test_sec_rltime_009.py` (`10 passed`), and the full `kanban/tests/realtime/` suite.
  - `kanban/api/sse.py`: **`99%`** coverage (`145` statements, `1` missed, `48` branches, `0` partial) - exceeds `>=95%`.
  - `kanban/realtime/hub.py`: **`97%`** coverage (`949` statements, `15` missed, `378` branches, `23` partial) - exceeds `>=95%`.
- **Static Analysis & Dash Hygiene (`docs/qa/KAN-753/build-check.txt:1-36`):**
  - `ruff check .` -> `All checks passed!` (`EXIT=0`)
  - `ruff format --check .` -> `4334 files already formatted` (`EXIT=0`)
  - `mypy` -> `Success: no issues found in 1760 source files` (`EXIT=0`)
  - `lint-imports` -> `Contracts: 2 kept, 0 broken.` (`EXIT=0`)
  - `check_no_dashes --all` -> `EXIT=0`

---

## 4. Final Specialist Gate Decision

**Status:** **APPROVED**

`KAN-753` (`SEC-RLTIME-010`, `CWE-672`) at merged `main` commit `c82638d88c50ddf657083a9b52c2b56603b21445` (verified at remediated `main` HEAD `22f84baa08bde3f84160318618d7b16d996d6722`) closes all orphaned channel-alias and SSE 64-channel cap exposures fail-closed while preserving 100% of WebSocket/SSE wire contracts, `KAN-752` stream-revocation guarantees, `97%-99%` coverage, and 0-error repo-wide type/lint hygiene.
