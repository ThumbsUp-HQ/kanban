# Copyright 2026 Kanban Platform Contributors
# Apache-2.0 License. See LICENSE for details.
"""Migration lifecycle test for p6_44_harden_phase56_rls_policies."""

import pytest

from database.tests.migration_harness import MigrationHarness


@pytest.mark.migration
async def test_p6_44_harden_phase56_rls_policies_migration_lifecycle() -> None:
    """Verify p6_44_harden_phase56_rls_policies upgrade and downgrade revert cleanly."""
    async with MigrationHarness() as harness:
        prev_rev = harness.previous_of("p6_44_harden_phase56_rls_policies")
        assert prev_rev == "p6_43_harden_ai_provider_secret_rls"

        async def _assert_hardened_policies() -> None:
            wasm_rows = await harness.fetch(
                "SELECT qual, with_check FROM pg_policies "
                "WHERE schemaname = 'public' "
                "  AND tablename = 'approved_wasm_modules' "
                "  AND policyname = 'approved_wasm_modules_update_rls'"
            )
            assert len(wasm_rows) == 1
            assert "app_principal_has_role" in wasm_rows[0]["qual"]
            assert "app_current_aal_level" in wasm_rows[0]["qual"]

            exec_rows = await harness.fetch(
                "SELECT with_check FROM pg_policies "
                "WHERE schemaname = 'public' "
                "  AND tablename = 'workflow_transition_executions' "
                "  AND policyname = 'workflow_transition_executions_insert_rls'"
            )
            assert len(exec_rows) == 1
            assert "app_has_object_capability(issue_id, 4)" in exec_rows[0]["with_check"]
            assert "app_has_object_capability(issue_id, 8)" in exec_rows[0]["with_check"]

            inv_del_rows = await harness.fetch(
                "SELECT qual FROM pg_policies "
                "WHERE schemaname = 'public' "
                "  AND tablename = 'workflow_hook_invocations' "
                "  AND policyname = 'workflow_hook_invocations_delete_rls'"
            )
            assert len(inv_del_rows) == 1
            assert "app_principal_has_role" in inv_del_rows[0]["qual"]

            tr_del_rows = await harness.fetch(
                "SELECT qual FROM pg_policies "
                "WHERE schemaname = 'public' "
                "  AND tablename = 'workflow_gate_transcripts' "
                "  AND policyname = 'workflow_gate_transcripts_delete_rls'"
            )
            assert len(tr_del_rows) == 1
            assert "app_principal_has_role" in tr_del_rows[0]["qual"]

            att_rows = await harness.fetch(
                "SELECT policyname, qual, with_check FROM pg_policies "
                "WHERE schemaname = 'public' "
                "  AND tablename = 'commit_attestations' "
                "ORDER BY policyname"
            )
            assert len(att_rows) == 4
            for row in att_rows:
                combined = (row["qual"] or "") + " " + (row["with_check"] or "")
                assert "project_repo_bindings" in combined

        # 1. Upgrade to p6_44_harden_phase56_rls_policies
        await harness.upgrade("p6_44_harden_phase56_rls_policies")
        await _assert_hardened_policies()

        # 2. Downgrade to previous revision and verify pre-p6_44 state restores cleanly
        await harness.downgrade(prev_rev)
        reverted_att = await harness.fetch(
            "SELECT qual FROM pg_policies "
            "WHERE schemaname = 'public' "
            "  AND tablename = 'commit_attestations' "
            "  AND policyname = 'commit_attestations_delete_rls'"
        )
        assert len(reverted_att) == 1
        assert "project_repo_bindings" not in (reverted_att[0]["qual"] or "")

        reverted_wasm = await harness.fetch(
            "SELECT qual FROM pg_policies "
            "WHERE schemaname = 'public' "
            "  AND tablename = 'approved_wasm_modules' "
            "  AND policyname = 'approved_wasm_modules_update_rls'"
        )
        assert len(reverted_wasm) == 1
        assert "app_principal_has_role" not in (reverted_wasm[0]["qual"] or "")

        # 3. Upgrade back to head and verify re-apply parity
        await harness.upgrade("p6_44_harden_phase56_rls_policies")
        await _assert_hardened_policies()
