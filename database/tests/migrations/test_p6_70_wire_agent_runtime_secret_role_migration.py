# Copyright 2026 Kanban Platform Contributors
# Apache-2.0 License. See LICENSE for details.
"""Migration lifecycle test for p6_70_wire_agent_runtime_secret_role."""

import re
from pathlib import Path

import asyncpg  # type: ignore[import-untyped]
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


def _load_p6_70_guard_block() -> str:
    """Extract the DO $$ role-hardening/assertion block from p6_70 up migration."""
    up_sql_path = (
        Path(__file__).resolve().parents[2]
        / "migrations"
        / "sql"
        / "p6_70_wire_agent_runtime_secret_role.up.sql"
    )
    up_sql = up_sql_path.read_text(encoding="utf-8")
    guard_match = re.search(
        r"-- Guarded for least-privilege kanban_migrator deployments.*?END \$\$;",
        up_sql,
        flags=re.DOTALL,
    )
    assert guard_match is not None
    return guard_match.group(0)


async def _drop_migrator_role_admins(
    harness: MigrationHarness,
) -> list[str]:
    """Revoke cluster-global kanban_agent_runtime admin membership; return prior roles."""
    conn = await asyncpg.connect(
        user=harness.user, database=harness.db_name, host=harness.socket_dir
    )
    prior_roles: list[str] = []
    try:
        has_mem = bool(
            await conn.fetchval(
                "SELECT EXISTS ("
                "  SELECT 1 FROM pg_auth_members am "
                "  JOIN pg_roles r ON r.oid = am.roleid "
                "  JOIN pg_roles m ON m.oid = am.member "
                "  WHERE r.rolname = 'kanban_agent_runtime' "
                "    AND m.rolname = 'kanban_migrator'"
                ")"
            )
        )
        if has_mem:
            await conn.execute("REVOKE kanban_agent_runtime FROM kanban_migrator")
            prior_roles.append("kanban_agent_runtime")
        await conn.execute(
            "ALTER ROLE kanban_agent_runtime LOGIN NOINHERIT NOSUPERUSER "
            "NOCREATEDB NOCREATEROLE NOREPLICATION NOBYPASSRLS"
        )
        await conn.execute("ALTER ROLE kanban_agent_runtime SET default_transaction_read_only = on")
    finally:
        await conn.close()
    return prior_roles


@pytest.mark.migration
async def test_p6_70_least_privilege_migrator_without_admin_option() -> None:
    """Verify p6_70 up+down succeed when roles.sql pre-created roles without ADMIN."""
    guard_block_sql = _load_p6_70_guard_block()

    async with MigrationHarness() as harness:
        await harness.upgrade("p6_69_harden_system_settings_and_rls_gucs")
        prior_roles = await _drop_migrator_role_admins(harness)

        try:
            # Must succeed under SET ROLE kanban_migrator without ADMIN OPTION
            await harness.upgrade("p6_70_wire_agent_runtime_secret_role")

            row = (
                await harness.fetch(
                    "SELECT rolcanlogin, rolinherit, rolsuper, rolbypassrls, "
                    "       rolcreaterole, rolcreatedb, rolconfig "
                    "FROM pg_roles WHERE rolname = 'kanban_agent_runtime'"
                )
            )[0]
            assert row["rolcanlogin"] is True
            assert row["rolinherit"] is False
            assert row["rolsuper"] is False
            assert row["rolbypassrls"] is False
            assert row["rolcreaterole"] is False
            assert row["rolcreatedb"] is False
            assert "default_transaction_read_only=on" in list(row["rolconfig"] or ())

            # Fail closed inside rolled-back transaction if role attributes drift
            probe_conn = await asyncpg.connect(
                user=harness.user,
                database=harness.db_name,
                host=harness.socket_dir,
            )
            try:
                tx = probe_conn.transaction()
                await tx.start()
                try:
                    await probe_conn.execute("ALTER ROLE kanban_agent_runtime BYPASSRLS")
                    await probe_conn.execute("SET LOCAL ROLE kanban_migrator")
                    with pytest.raises(
                        asyncpg.exceptions.RaiseError,
                        match="Least-privilege assertion failed for kanban_agent_runtime",
                    ):
                        await probe_conn.execute(guard_block_sql)
                finally:
                    await tx.rollback()
            finally:
                await probe_conn.close()

            # Downgrade + re-upgrade must also succeed without ADMIN OPTION
            await harness.downgrade("p6_69_harden_system_settings_and_rls_gucs")
            await harness.upgrade("p6_70_wire_agent_runtime_secret_role")
        finally:
            if prior_roles:
                restore_conn = await asyncpg.connect(
                    user=harness.user,
                    database=harness.db_name,
                    host=harness.socket_dir,
                )
                try:
                    for sql_ident in prior_roles:
                        await restore_conn.execute(
                            f"GRANT {sql_ident} TO kanban_migrator WITH ADMIN OPTION"
                        )
                finally:
                    await restore_conn.close()
