# Copyright 2026 Kanban Platform Contributors
# Apache-2.0 License. See LICENSE for details.
"""Migration lifecycle test for p6_43_harden_ai_provider_secret_rls."""

import pytest

from database.tests.migration_harness import MigrationHarness


@pytest.mark.migration
async def test_p6_43_harden_ai_provider_secret_rls_migration_lifecycle() -> None:
    """Verify p6_43 upgrade, role isolation, downgrade, and re-upgrade parity."""
    async with MigrationHarness() as harness:
        prev_rev = harness.previous_of("p6_43_harden_ai_provider_secret_rls")
        assert prev_rev == "p6_43_public_share_archived_filter"

        async def _assert_hardened_state() -> None:
            role_row = (
                await harness.fetch(
                    "SELECT rolcanlogin, rolinherit, rolsuper, rolbypassrls "
                    "FROM pg_roles WHERE rolname = 'kanban_agent_runtime'"
                )
            )[0]
            assert role_row["rolcanlogin"] is True
            assert role_row["rolinherit"] is False
            assert role_row["rolsuper"] is False
            assert role_row["rolbypassrls"] is False

            sig = "public.ai_provider_secret(uuid)"
            priv = (
                await harness.fetch(
                    "SELECT "
                    "  pg_has_role('kanban_app', 'agent-runtime', 'MEMBER') AS app_member, "
                    "  pg_has_role('kanban_agent_runtime', 'agent-runtime', 'MEMBER') "
                    "    AS rt_member, "
                    "  has_function_privilege('kanban_app', $1, 'EXECUTE') AS app_exec, "
                    "  has_function_privilege('app_rls_reader', $1, 'EXECUTE') AS rls_exec, "
                    "  has_function_privilege('kanban_relay', $1, 'EXECUTE') AS relay_exec, "
                    "  has_function_privilege('agent-runtime', $1, 'EXECUTE') AS role_exec",
                    sig,
                )
            )[0]
            assert priv["app_member"] is False
            assert priv["rt_member"] is True
            assert priv["app_exec"] is False
            assert priv["rls_exec"] is False
            assert priv["relay_exec"] is False
            assert priv["role_exec"] is True

            fn_def = (
                await harness.fetch(
                    "SELECT pg_get_functiondef(p.oid) AS fn_def "
                    "FROM pg_proc p JOIN pg_namespace n ON n.oid = p.pronamespace "
                    "WHERE n.nspname = 'public' AND p.proname = 'ai_provider_secret'"
                )
            )[0]["fn_def"]
            assert "app_current_workspace_id" in fn_def
            assert "svc-agent-runtime" in fn_def

        # 1. Upgrade to p6_43_harden_ai_provider_secret_rls
        await harness.upgrade("p6_43_harden_ai_provider_secret_rls")
        await _assert_hardened_state()

        # 2. Downgrade to p6_42 and confirm prior grants/definition return
        await harness.downgrade(prev_rev)
        down_priv = (
            await harness.fetch(
                "SELECT "
                "  pg_has_role('kanban_app', 'agent-runtime', 'MEMBER') AS app_member, "
                "  has_function_privilege("
                "    'kanban_app', 'public.ai_provider_secret(uuid)', 'EXECUTE'"
                "  ) AS app_exec"
            )
        )[0]
        assert down_priv["app_member"] is True
        assert down_priv["app_exec"] is True
        down_fn = (
            await harness.fetch(
                "SELECT pg_get_functiondef(p.oid) AS fn_def "
                "FROM pg_proc p JOIN pg_namespace n ON n.oid = p.pronamespace "
                "WHERE n.nspname = 'public' AND p.proname = 'ai_provider_secret'"
            )
        )[0]["fn_def"]
        assert "app_current_workspace_id" not in down_fn

        # 3. Re-upgrade to head and re-assert hardened state
        await harness.upgrade("p6_43_harden_ai_provider_secret_rls")
        await _assert_hardened_state()
