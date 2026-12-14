## Turn-1 Primary Source Files

Inspect these primary non-`docs/qa/` files directly on Turn 1:

| File | Exact HEAD Line Range | Role |
| :--- | :--- | :--- |
| `database/migrations/versions/p6_54_harden_activity_ledger_chain_integrity.py` | `L1-L28` | Forward Alembic Migration |
| `database/migrations/sql/p6_54_harden_activity_ledger_chain_integrity.up.sql` | `L1-L425` | Forward Migration Up SQL |
| `database/migrations/sql/p6_54_harden_activity_ledger_chain_integrity.down.sql` | `L1-L248` | Reversible Migration Down SQL |
| `database/tests/test_sec_dbrls_013.py` | `L1-L843` | 4-Category Security & RLS Tests |
| `database/tests/migrations/test_p6_54_harden_activity_ledger_chain_integrity_migration.py` | `L1-L24` | Migration Lifecycle Test |
| `database/models/activity_key.py` | `L1-L41` | ORM Model (`shredded_by_id` FK Parity) |

---

# Verification Proof Packet: KAN-738 (SEC-DBRLS-013)

- **Ticket:** KAN-738 (`SEC-DBRLS-013`, Medium, `CWE-345`)
- **Branch:** `fix/KAN-738-sec`
- **UI / API Scope:** Internal database schema, triggers, RLS policies, and hash-chain invariants (`ui-specialist-review.md` and `api-specialist-review.md` marked `N/A - Non-UI / Non-API Internal Ticket`)

## Requirement-to-Implementation Mapping

1. **`encryption_ver` and Envelope `CHECK` Constraints (`p6_54_harden_activity_ledger_chain_integrity.up.sql:L6-L39`):**
   - Added `activity_records_encryption_ver_chk` (`CHECK (encryption_ver IN (0, 1, 2))`) and `activity_records_encryption_envelope_chk` on partitioned `public.activity_records`.
   - `encryption_ver = 0`: enforces `payload_ciphertext IS NULL AND payload_nonce IS NULL AND payload_aad_sha256 IS NULL`.
   - `encryption_ver = 1`: preserves compatibility with existing `kanban/services/activity.py:L577` and `database/tests/test_crypto_shred_activity_chain.py` inserts (`payload IN ('{}'::jsonb, '{"encrypted": true}'::jsonb, '{"encrypted": true, "v": 1}'::jsonb)`) while blocking arbitrary JSON payload smuggling and enforcing `payload_ciphertext IS NOT NULL`, `octet_length(payload_nonce) = 12`, and `octet_length(payload_aad_sha256) = 32`.
   - `encryption_ver = 2`: strictly enforces `payload = '{}'::jsonb`, `payload_ciphertext IS NOT NULL`, `octet_length(payload_nonce) = 12`, and `octet_length(payload_aad_sha256) = 32`.
   - Verified in `test_sec_dbrls_013_happy_path_v0_v1_v2_chain_and_fk`, `test_sec_dbrls_013_encryption_envelope_checks`, `test_sec_dbrls_013_boundary_and_rls_limits`, and `database/tests/test_crypto_shred_activity_chain.py`.

2. **Length-Delimited `compute_activity_row_hash` (`p6_54_harden_activity_ledger_chain_integrity.up.sql:L41-L133`):**
   - Preserves exact historical hash computation for `p_encryption_ver = 0` and `p_encryption_ver = 1` so existing audit trails remain 100% verifiable.
   - For `p_encryption_ver >= 2`, adds version tag `'v' || p_encryption_ver::text` and fixed-width 4-byte length-prefixed framing (`pg_catalog.int4send(pg_catalog.octet_length(...))`) over `p_payload::text`, `p_payload_ciphertext`, `p_payload_nonce`, and `p_payload_aad_sha256` to eliminate concatenation boundary-shift collisions and cross-version downgrade ambiguity.
   - Verified by `verify_activity_chain` in `test_sec_dbrls_013_v2_hash_collision_resistance` and `test_sec_dbrls_013_partition_and_timezone_parity`.

3. **Unconditional Non-Superuser `recorded_at` Stamping in `activity_records_chain_bi()` (`p6_54_harden_activity_ledger_chain_integrity.up.sql:L135-L215`):**
   - Resolves caller role via `COALESCE(NULLIF(NULLIF(current_setting('role', true), ''), 'none'), SESSION_USER)` (matching `p6_47`/`p6_49`/`p6_50` precedent inside `SECURITY DEFINER` routines).
   - Overwrites `NEW.recorded_at := date_trunc('microseconds', clock_timestamp())` unconditionally whenever caller is not `rolsuper`, `app.enforce_immutable_triggers_on_superuser = 'true'`, or `NEW.recorded_at IS NULL`, while preserving explicit superuser seeding in `test_p1_12_activity_ledger.py::test_02_partition_rollover_and_continuous_chain` and `kanban/tests/services/test_burndown.py`.
   - Verified in `test_sec_dbrls_013_recorded_at_spoofing_blocked` across `kanban_app`, `kanban_migrator`, `kb_auth_owner`, and superuser with `app.enforce_immutable_triggers_on_superuser = 'true'` (confirming both same-month `clock_timestamp()` overwrite and cross-month `23514`/`0A000` rejection).

4. **`BEFORE TRUNCATE` Trigger on `activity_records` and Partitions (`p6_54_harden_activity_ledger_chain_integrity.up.sql:L217-L310, L352-L374`):**
   - Created `activity_records_prevent_truncate()` (`SECURITY INVOKER`) raising `42501` (`ACTIVITY_LEDGER_IMMUTABLE: TRUNCATE on activity_records is forbidden`) for all non-superuser roles (including table owner `kanban_migrator`) and for superusers when `app.enforce_immutable_triggers_on_superuser = 'true'`, while leaving superuser test-harness teardowns (`pg_harness.py`, `test_setup_claim.py`, `test_emergency_unlock.py`) intact.
   - Attached `activity_records_immutable_bt_trg` to `activity_records`, all existing `activity_records_y*` partitions, and dynamically created future partitions in `ensure_activity_partitions()`.
   - Verified in `test_sec_dbrls_013_truncate_blocked` and `test_sec_dbrls_013_partition_and_timezone_parity`.

5. **Immutability Trigger on `activity_chain_heads` (`p6_54_harden_activity_ledger_chain_integrity.up.sql:L312-L343`):**
   - Created `activity_chain_heads_immutable_bud()` + `activity_chain_heads_immutable_bud_trg` (`BEFORE UPDATE OR DELETE`) blocking `DELETE`, `workspace_id` mutation, and any `UPDATE` where `NEW.last_seq IS NULL OR NEW.last_seq <= OLD.last_seq` (`42501`, `ACTIVITY_CHAIN_HEAD_IMMUTABLE`).
   - Verified in `test_sec_dbrls_013_chain_head_and_kb_auth_owner_hardening`.

6. **Narrow `kb_auth_owner` RLS Policies & Grants (`p6_54_harden_activity_ledger_chain_integrity.up.sql:L345-L410`):**
   - Revoked `UPDATE, DELETE, TRUNCATE` on `activity_records` (parent + partitions) and `DELETE, TRUNCATE` on `activity_chain_heads` from `kb_auth_owner`.
   - Dropped legacy `FOR ALL` policies (`kb_auth_owner_all_activity_records`, `kb_auth_owner_activity_records`, `kb_auth_owner_all_activity_chain_heads`, `kb_auth_owner_activity_chain_heads`).
   - Created narrowed `SELECT`/`INSERT` policies on `activity_records` and separate `SELECT`/`INSERT`/`UPDATE` (`WITH CHECK (last_seq > 0)`) policies on `activity_chain_heads`.
   - Verified in `test_sec_dbrls_013_kb_auth_owner_can_append_activity` and `test_sec_dbrls_013_chain_head_and_kb_auth_owner_hardening`.

7. **`activity_record_keys.shredded_by_id` Foreign Key (`p6_54_harden_activity_ledger_chain_integrity.up.sql:L412-L425`):**
   - Added `activity_record_keys_shredded_by_id_fkey` (`FOREIGN KEY (shredded_by_id) REFERENCES public.principals(id) ON DELETE SET NULL`) matching `database/models/activity_key.py:L38-L40`.
   - Verified in `test_sec_dbrls_013_shredded_by_id_fk_enforced` and `database/tests/test_p1_17_models.py`.

## Verification Evidence Summary

- **Database Activity, RLS, Model Parity & Migration Lifecycle (`docs/qa/KAN-738/unit-test-results.txt`):**
  - `database/tests/test_sec_dbrls_013.py` (10 tests), `database/tests/migrations/test_p6_54_harden_activity_ledger_chain_integrity_migration.py`, `test_p1_12_activity_ledger.py`, `test_p1_12_chain_concurrency.py`, `test_crypto_shred_activity_chain.py`, `test_p1_14_rls_catalog.py`, `test_p1_14_rls_policies.py`, `test_p1_17_models.py`, `test_migration_consistency_static.py`, `test_lockout_safeguards.py` (`-W error`): **49 passed in 5.93s**, `database/models/activity.py` **100%**, `database/models/activity_key.py` **100%**.
- **Cross-Module Kanban Activity & Auth Tests (`docs/qa/KAN-738/unit-test-results.txt`):**
  - `kanban/tests/auth/test_setup_claim.py`, `kanban/tests/services/test_burndown.py`, `kanban/tests/api/test_activity_feed.py`, `kanban/tests/security/test_audit_crypto_shred.py`, `kanban/tests/cli/test_emergency_unlock.py` (`-W error`): **36 passed in 18.63s**.
- **Static & Migration Governance Gates (`docs/qa/KAN-738/build-check.txt`):**
  - `uv run ruff check .` -> `All checks passed!`
  - `uv run ruff format --check .` -> `4286 files already formatted`
  - `uv run mypy database/` -> `Success: no issues found in 346 source files` (full-repo `uv run mypy` hits 4 pre-existing `main` errors solely in `kanban/tests/ops/test_sec_opsio_007.py:989-999`)
  - `uv run lint-imports` -> `Contracts: 2 kept, 0 broken.`
  - `uv run python -m scripts.check_no_dashes --all` -> exit `0`
  - `uv run kanban-ctl db check-migrations --static-only` -> `OK: All 121 migrations valid. Single head: p6_54_harden_activity_ledger_chain_integrity`
