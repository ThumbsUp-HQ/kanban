# Copyright 2026 Kanban Platform Contributors
# Apache-2.0 License. See LICENSE for details.
"""Migration lifecycle test for p6_70_wire_agent_runtime_secret_role."""

import pytest

from database.tests.migration_harness import MigrationHarness


@pytest.mark.migration
async def test_p6_70_wire_agent_runtime_secret_role_migration_lifecycle() -> None:
    """Verify p6_70 upgrade, role/ACL hardening, downgrade, and re-upgrade parity."""
    async with MigrationHarness() as harness:
        prev_rev = harness.previous_of("p6_70_wire_agent_runtime_secret_role")
        assert prev_rev == "p6_69_harden_system_settings_and_rls_gucs"

        async def _assert_p6_70_state() -> None:
            role_row = (
                await harness.fetch(
                    "SELECT rolcanlogin, rolinherit, rolsuper, rolbypassrls, "
                    "       rolcreaterole, rolcreatedb, rolconfig "
                    "FROM pg_roles WHERE rolname = 'kanban_agent_runtime'"
                )
            )[0]
            assert role_row["rolcanlogin"] is True
            assert role_row["rolinherit"] is False
            assert role_row["rolsuper"] is False
            assert role_row["rolbypassrls"] is False
            assert role_row["rolcreaterole"] is False
            assert role_row["rolcreatedb"] is False
            rolconfig = list(role_row["rolconfig"] or ())
            assert "default_transaction_read_only=on" in rolconfig

            sig = "public.ai_provider_secret(uuid)"
            priv = (
                await harness.fetch(
                    "SELECT "
                    "  pg_has_role('kanban_app', 'agent-runtime', 'MEMBER') AS app_ag, "
                    "  pg_has_role('kanban_app', 'kanban_agent_runtime', 'MEMBER') AS app_rt, "
                    "  pg_has_role('app_rls_reader', 'agent-runtime', 'MEMBER') AS rdr_ag, "
                    "  pg_has_role('kanban_relay', 'agent-runtime', 'MEMBER') AS rel_ag, "
                    "  pg_has_role('kanban_agent_runtime', 'agent-runtime', 'MEMBER') AS rt_ag, "
                    "  has_function_privilege('public', $1, 'EXECUTE') AS pub_exec, "
                    "  has_function_privilege('kanban_app', $1, 'EXECUTE') AS app_exec, "
                    "  has_function_privilege('app_rls_reader', $1, 'EXECUTE') AS rls_exec, "
                    "  has_function_privilege('kanban_relay', $1, 'EXECUTE') AS relay_exec, "
                    "  has_function_privilege('kanban_agent_runtime', $1, 'EXECUTE') AS rt_exec, "
                    "  has_function_privilege('kanban_migrator', $1, 'EXECUTE') AS mig_exec, "
                    "  has_table_privilege("
                    "    'kanban_agent_runtime', 'public.ai_provider_configs', 'SELECT'"
                    "  ) AS rt_tbl_sel",
                    sig,
                )
            )[0]
            assert priv["app_ag"] is False
            assert priv["app_rt"] is False
            assert priv["rdr_ag"] is False
            assert priv["rel_ag"] is False
            assert priv["rt_ag"] is False
            assert priv["pub_exec"] is False
            assert priv["app_exec"] is False
            assert priv["rls_exec"] is False
            assert priv["relay_exec"] is False
            assert priv["rt_exec"] is True
            assert priv["mig_exec"] is True
            assert priv["rt_tbl_sel"] is False

            gate_fn_sig = "kb_auth.resolve_gate_worker_principal(uuid)"
            gate_priv = (
                await harness.fetch(
                    "SELECT "
                    "  has_function_privilege('public', $1, 'EXECUTE') AS pub_exec, "
                    "  has_function_privilege('kanban_app', $1, 'EXECUTE') AS app_exec, "
                    "  has_function_privilege('app_rls_reader', $1, 'EXECUTE') AS rls_exec, "
                    "  has_function_privilege('kanban_relay', $1, 'EXECUTE') AS relay_exec, "
                    "  has_function_privilege('kanban_agent_runtime', $1, 'EXECUTE') AS rt_exec",
                    gate_fn_sig,
                )
            )[0]
            assert gate_priv["pub_exec"] is False
            assert gate_priv["app_exec"] is True
            assert gate_priv["rls_exec"] is False
            assert gate_priv["relay_exec"] is False
            assert gate_priv["rt_exec"] is False

        # 1. Upgrade to p6_70_wire_agent_runtime_secret_role
        await harness.upgrade("p6_70_wire_agent_runtime_secret_role")
        await _assert_p6_70_state()

        # 2. Downgrade to p6_69
        await harness.downgrade(prev_rev)
        down_priv = (
            await harness.fetch(
                "SELECT "
                "  pg_has_role('kanban_agent_runtime', 'agent-runtime', 'MEMBER') AS rt_ag, "
                "  has_function_privilege("
                "    'kanban_agent_runtime', 'public.ai_provider_secret(uuid)', 'EXECUTE'"
                "  ) AS rt_exec, "
                "  to_regprocedure('kb_auth.resolve_gate_worker_principal(uuid)') AS gate_fn"
            )
        )[0]
        assert down_priv["rt_ag"] is True
        assert down_priv["rt_exec"] is False
        assert down_priv["gate_fn"] is None

        # 3. Re-upgrade to head
        await harness.upgrade("p6_70_wire_agent_runtime_secret_role")
        await _assert_p6_70_state()
