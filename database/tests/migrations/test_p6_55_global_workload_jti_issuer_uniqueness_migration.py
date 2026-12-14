# Copyright 2026 Kanban Platform Contributors
# Apache-2.0 License. See LICENSE for details.
"""Migration lifecycle test for p6_55_global_workload_jti_issuer_uniqueness."""

from __future__ import annotations

import pytest

from database.tests.migration_harness import MigrationHarness


@pytest.mark.migration
async def test_p6_55_global_workload_jti_issuer_uniqueness_migration_lifecycle() -> None:
    """Verify p6_55 upgrade adds issuer + UNIQUE(issuer, jti) and reverts cleanly."""
    async with MigrationHarness() as harness:
        prev_rev = harness.previous_of("p6_55_global_workload_jti_issuer_uniqueness")
        assert prev_rev == "p6_54_harden_activity_ledger_chain_integrity"

        async def _assert_upgraded() -> None:
            col_nullable = await harness.fetchval(
                "SELECT is_nullable FROM information_schema.columns "
                "WHERE table_schema = 'public' AND table_name = 'workload_jti_replays' "
                "  AND column_name = 'issuer'"
            )
            assert col_nullable == "NO"

            uq_cnt = await harness.fetchval(
                "SELECT count(*) FROM pg_constraint "
                "WHERE conrelid = 'public.workload_jti_replays'::regclass "
                "  AND conname = 'uq_workload_jti_replays_issuer_jti'"
            )
            assert uq_cnt == 1

            trg_cnt = await harness.fetchval(
                "SELECT count(*) FROM pg_trigger "
                "WHERE tgrelid = 'public.workload_jti_replays'::regclass "
                "  AND tgname = 'workload_jti_replays_populate_issuer_bi_trg'"
            )
            assert trg_cnt == 1

        # 1. Upgrade to p6_55_global_workload_jti_issuer_uniqueness
        await harness.upgrade("p6_55_global_workload_jti_issuer_uniqueness")
        await _assert_upgraded()

        # 2. Downgrade to previous revision
        await harness.downgrade(prev_rev)
        col_cnt_down = await harness.fetchval(
            "SELECT count(*) FROM information_schema.columns "
            "WHERE table_schema = 'public' AND table_name = 'workload_jti_replays' "
            "  AND column_name = 'issuer'"
        )
        assert col_cnt_down == 0

        uq_cnt_down = await harness.fetchval(
            "SELECT count(*) FROM pg_constraint "
            "WHERE conrelid = 'public.workload_jti_replays'::regclass "
            "  AND conname = 'uq_workload_jti_replays_issuer_jti'"
        )
        assert uq_cnt_down == 0

        # 3. Upgrade back to head
        await harness.upgrade("p6_55_global_workload_jti_issuer_uniqueness")
        await _assert_upgraded()
