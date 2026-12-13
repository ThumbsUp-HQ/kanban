## Turn-1 Primary Source Files

Inspect these primary non-`docs/qa/` files directly via `repo_read_file` on Turn 1:

| File | Exact HEAD Line Range | Role |
| :--- | :--- | :--- |
| `database/migrations/sql/p6_42_harden_outbox_rls_and_replay.down.sql` | `L1-L142` | Migration |
| `database/migrations/sql/p6_42_harden_outbox_rls_and_replay.up.sql` | `L1-L174` | Migration |
| `database/migrations/versions/p6_42_harden_outbox_rls_and_replay.py` | `L1-L28` | Migration |
| `database/outbox/broker.py` | `L100-L111` | Primary Source |
| `database/outbox/pg_broker.py` | `L14-L149` | Primary Source |
| `database/outbox/relay.py` | `L73-L95` | Primary Source |
| `database/outbox/valkey_broker.py` | `L6-L21, L62-L87, L92-L174, L180-L207` | Primary Source |
| `database/tests/migrations/test_p6_42_harden_outbox_rls_and_replay_migration.py` | `L1-L86` | Test |
| `database/tests/test_p1_18_relay_concurrency.py` | `L40-L52` | Test |
| `database/tests/test_sec_dbrls_005.py` | `L1-L687` | Test |

---

# Reality-Checker Forensic Proof Packet - KAN-748 (SEC-DBRLS-005, CWE-863)

## Summary of Changes
Additively hardened transactional outbox replay security, `outbox_events` insert RLS, `OutboxRelay` diagnostics, and cross-workspace / cross-replica broker fanout via forward linear Alembic migration `p6_42_harden_outbox_rls_and_replay` (revising `p6_41_harden_email_automerge_and_switch`) and backward-compatible updates to `database/outbox/` (`broker.py`, `pg_broker.py`, `valkey_broker.py`, `relay.py`).

## Requirement-to-Proof Mapping

1. **Harden `p4_22` Outbox Replay `SECURITY DEFINER` RPCs (Fail Closed)**
   - Migration files:
     - `database/migrations/versions/p6_42_harden_outbox_rls_and_replay.py` (`down_revision = "p6_41_harden_email_automerge_and_switch"`)
     - `database/migrations/sql/p6_42_harden_outbox_rls_and_replay.up.sql` lines 6-148
     - `database/migrations/sql/p6_42_harden_outbox_rls_and_replay.down.sql` lines 16-146
   - Implementation: `public.fetch_replay_outbox_events`, `public.get_outbox_retention_stats`, and `public.get_outbox_missed_count` now evaluate `v_ws := public.app_current_workspace_id()` and `v_pset := public.app_effective_principal_set()`, failing closed (returning 0 rows or `0::BIGINT`) unless `v_ws IS NOT NULL`, `p_workspace_id = v_ws`, and `cardinality(v_pset) > 0`. Execution privileges are isolated strictly to `kanban_app` and `kanban_migrator` (revoked from `PUBLIC`, `app_rls_reader`, `kanban_relay`).
   - Verification proof (`database/tests/test_sec_dbrls_005.py` + `database/tests/migrations/test_p6_42_harden_outbox_rls_and_replay_migration.py`):
     - `test_01a_authorized_insert_replay_and_diagnostics`: confirms active workspace members replay committed outbox events and retrieve accurate retention stats and missed counts.
     - `test_02a_replay_rpcs_fail_closed_on_unbound_and_mismatch`: proves unbound sessions (`app.workspace_id = ''`), cross-tenant sessions, workspace-spoofed sessions (`principal_id` from `ws_attacker` with `app.workspace_id = ws_victim`), and credential-workspace exclusions (`app.credential_workspaces`) all receive empty replay sets and `0` missed counts.
     - `test_03a_diagnostics_error_logs_warning_and_acls_enforced`: confirms `app_rls_reader` and `kanban_relay` cannot execute the replay RPCs while `kanban_app` retains access.
     - `test_p6_42_harden_outbox_rls_and_replay_migration_lifecycle`: proves full upgrade, owner/ACL/policy verification, downgrade to `p6_41`, and re-upgrade parity.

2. **Harden `outbox_events_insert_rls` Against Cross-Tenant Spoofing**
   - Implementation (`database/migrations/sql/p6_42_harden_outbox_rls_and_replay.up.sql` lines 153-160): recreates `outbox_events_insert_rls` requiring `workspace_id = public.app_current_workspace_id() AND public.app_current_principal_id() IS NOT NULL AND cardinality(public.app_effective_principal_set()) > 0`.
   - Verification proof (`database/tests/test_sec_dbrls_005.py` `test_02b_outbox_insert_rls_blocks_spoofed_workspace_context`): proves under `SET LOCAL SESSION AUTHORIZATION kanban_app` with `FORCE ROW LEVEL SECURITY` that cross-workspace `principal_id` spoofing, unregistered `principal_id` spoofing, and `DISABLED` principals fail with `SQLAlchemyError`.

3. **Fix `OutboxRelay.get_diagnostics_snapshot()` Column Query and Logging**
   - Implementation (`database/outbox/relay.py` lines 68-92): replaces non-existent `status` column grouping with `count(*) FILTER (WHERE published_at IS NULL AND dead_lettered_at IS NULL) AS pending_count` and `count(*) FILTER (WHERE dead_lettered_at IS NOT NULL) AS dead_letter_count` from `outbox_events`, preserving existing snapshot dictionary keys and logging exceptions at `logger.warning(...)` instead of `logger.debug(...)`.
   - Verification proof (`database/tests/test_sec_dbrls_005.py`):
     - `test_01b_diagnostics_snapshot_real_columns_and_counts`: verifies accurate live DB counts for pending, published, and dead-lettered rows.
     - `test_03a_diagnostics_error_logs_warning_and_acls_enforced`: verifies database errors emit `WARNING` log records and return safe `0` counts.

4. **Workspace-Scoped Broker Fanout & Cross-Replica Valkey Streams**
   - Implementation:
     - `database/outbox/broker.py` lines 103-108: adds `workspace_id: UUID | None = None` to `RealtimeBroker.subscribe`.
     - `database/outbox/pg_broker.py` lines 32-135: tracks `_subscriber_workspaces`, accepts `workspace_id: UUID | None = None` in `subscribe`, and filters `_on_notification` by `envelope.workspace_id == target_ws` when scoped.
     - `database/outbox/valkey_broker.py` lines 53-196: enforces `workspace_id` isolation in `_dispatch_local`, tags `xadd` payloads with `"broker_id"` and `"workspace_id"`, reads peer-replica envelopes via `_stream_reader_loop` (`xread`) deduplicating self-published entries cleanly, and cancels `_stream_reader_task` cleanly on `close()`.
   - Verification proof (`database/tests/test_sec_dbrls_005.py`):
     - `test_02c_pg_broker_enforces_workspace_isolation` & `test_02d_valkey_broker_cross_replica_workspace_isolation`: verify both `PgNotifyBroker` and cross-replica `ValkeyBroker` (`xread`) isolate delivered envelopes strictly by `workspace_id`.
     - `test_03b_valkey_stream_error_and_malformed_entry_resilience` & `test_04_null_arguments_savepoint_and_broker_boundaries`: verify `xread` recovery, malformed stream skipping, `NULL_ARGUMENT` rejection, wildcard co-existence, and clean `close()`.

## Verification Results
- **Static Gates (`docs/qa/KAN-748/build-check.txt`, all exit 0):**
  - `uv run ruff check .`: All checks passed
  - `uv run ruff format --check .`: 3794 files already formatted
  - `uv run mypy database kanban/realtime/replay.py kanban/realtime/hub.py`: Success, no issues found in 312 source files
  - `uv run lint-imports`: Contracts: 2 kept, 0 broken (1396 files, 5672 dependencies)
  - `uv run python -m scripts.check_no_dashes --all`: exit 0
  - `uv run kanban-ctl db check-migrations --static-only`: OK, All 107 migrations valid, Single head `p6_42_harden_outbox_rls_and_replay`
- **Automated Tests & Coverage (`docs/qa/KAN-748/unit-test-results.txt`):**
  - Targeted new KAN-748 tests (`-q -W error`): 11/11 passed in 2.07s with zero warnings.
  - Full target + regression suite (`-q`): 125/125 passed in 67.77s (`test_sec_dbrls_005.py`, `test_p6_42_harden_outbox_rls_and_replay_migration.py`, `test_p1_18_outbox_broker.py`, `test_p1_18_relay_concurrency.py`, `test_p1_18_migration.py`, `test_sec_dbrls_003.py`, `test_sec_dbrls_004.py`, `test_p1_14_rls_catalog.py`, `test_p1_14_rls_policies.py`, `test_p1_17_models.py`, `test_hub_unit.py`, `test_notification_realtime_isolation.py`, `test_sec_rltime_001.py`, `test_sec_rltime_002.py`, `test_sec_rltime_006.py`, `test_sec_rltime_007.py`, `test_admin_diagnostics.py`).
  - Coverage: `database/outbox/broker.py` 100%, `database/outbox/pg_broker.py` 96%, `database/outbox/relay.py` 96%, `database/outbox/valkey_broker.py` 99%, `database/tests/test_p1_18_relay_concurrency.py` 97%, `database/tests/test_sec_dbrls_005.py` 99%, `kanban/realtime/replay.py` 99%, TOTAL 98%.
- **Specialist Reviews:** N/A (non-UI, non-API internal DBRLS & outbox migration; documented in `docs/qa/KAN-748/ui-specialist-review.md` and `docs/qa/KAN-748/api-specialist-review.md`).
