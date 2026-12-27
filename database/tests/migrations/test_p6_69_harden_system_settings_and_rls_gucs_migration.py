# Copyright 2026 Kanban Platform Contributors
# Apache-2.0 License. See LICENSE for details.
"""Migration lifecycle and RLS/AAL2 security test for p6_69_harden_system_settings_and_rls_gucs."""

from __future__ import annotations

import uuid
from dataclasses import dataclass

import asyncpg  # type: ignore[import-untyped]  # asyncpg lacks PEP 561 py.typed marker
import pytest

from database.tests.migration_harness import MigrationHarness


@dataclass(frozen=True, slots=True)
class _SeedIds:
    ws_id: uuid.UUID
    sa_id: uuid.UUID
    wa_id: uuid.UUID
    member_id: uuid.UUID
    agent_id: uuid.UUID
    proj_id: uuid.UUID
    other_proj_id: uuid.UUID
    issue_id: uuid.UUID


async def _seed_p6_69_entities(harness: MigrationHarness) -> _SeedIds:
    ws_id = uuid.uuid4()
    sa_id = uuid.uuid4()
    wa_id = uuid.uuid4()
    member_id = uuid.uuid4()
    agent_id = uuid.uuid4()
    proj_id = uuid.uuid4()
    other_proj_id = uuid.uuid4()
    issue_id = uuid.uuid4()

    await harness.execute(
        "INSERT INTO public.workspaces (id, slug, name) VALUES ($1, $2, 'P669 WS')",
        ws_id,
        f"p669-{ws_id.hex[:8]}",
    )
    for idx, uid in enumerate((sa_id, wa_id, member_id), start=1):
        await harness.execute(
            "SELECT public.register_object('user'::public.object_kind, $1, NULL, $2, $3, $4, $4)",
            ws_id,
            f"p669-usr-{idx}-{uid.hex[:6]}",
            f"P669 User {idx}",
            uid,
        )
    await harness.execute(
        """
        INSERT INTO public.principals (id, workspace_id, principal_type, display_name)
        VALUES
            ($1, $5, 'USER', 'P669 Server Admin'),
            ($2, $5, 'USER', 'P669 Workspace Admin'),
            ($3, $5, 'USER', 'P669 Member'),
            ($4, $5, 'AGENT', 'P669 Agent')
        """,
        sa_id,
        wa_id,
        member_id,
        agent_id,
        ws_id,
    )
    for idx, uid in enumerate((sa_id, wa_id, member_id), start=1):
        await harness.execute(
            "INSERT INTO public.users (id, workspace_id, email) VALUES ($1, $2, $3)",
            uid,
            ws_id,
            f"u{idx}-{uid.hex[:6]}@p669.local",
        )
    await harness.execute(
        "SELECT public.register_object("
        "'project'::public.object_kind, $1, NULL, 'P69A', 'P669 Project A', $2, $3)",
        ws_id,
        sa_id,
        proj_id,
    )
    await harness.execute(
        "SELECT public.register_object("
        "'project'::public.object_kind, $1, NULL, 'P69B', 'P669 Project B', $2, $3)",
        ws_id,
        sa_id,
        other_proj_id,
    )
    await harness.execute(
        """
        INSERT INTO public.projects (id, workspace_id, identifier, name)
        VALUES ($1, $3, 'P69A', 'P669 Project A'), ($2, $3, 'P69B', 'P669 Project B')
        """,
        proj_id,
        other_proj_id,
        ws_id,
    )
    await harness.execute(
        "UPDATE public.projects SET issue_seq_counter = 1 WHERE id = $1",
        proj_id,
    )
    await harness.execute(
        "SELECT public.register_object("
        "'issue'::public.object_kind, $1, $2, 'P69A-1', 'P669 Issue', $3, $4)",
        ws_id,
        proj_id,
        member_id,
        issue_id,
    )
    st_id = await harness.fetchval(
        "SELECT id FROM public.workflow_states WHERE project_id = $1 AND is_default = true LIMIT 1",
        proj_id,
    )
    prio_id = await harness.fetchval(
        "SELECT id FROM public.project_priorities "
        "WHERE project_id = $1 AND is_default = true LIMIT 1",
        proj_id,
    )
    await harness.execute(
        """
        INSERT INTO public.issues (
            id, workspace_id, project_id, sequence_id, state_id, priority_id,
            summary, created_by_id, board_rank
        ) VALUES ($1, $2, $3, 1, $4, $5, 'P669 Issue', $6, '0|hzzzzz:')
        """,
        issue_id,
        ws_id,
        proj_id,
        st_id,
        prio_id,
        member_id,
    )
    await harness.execute(
        """
        INSERT INTO public.role_bindings (id, workspace_id, principal_id, role, scope_type)
        VALUES
            ($1, $3, $4, 'SERVER_ADMIN', 'server'),
            ($2, $3, $5, 'WORKSPACE_ADMIN', 'workspace')
        """,
        uuid.uuid4(),
        uuid.uuid4(),
        ws_id,
        sa_id,
        wa_id,
    )
    await harness.execute(
        """
        INSERT INTO public.role_bindings (
            id, workspace_id, principal_id, role, scope_type, project_id
        ) VALUES
            ($1, $3, $4, 'MEMBER', 'project', $6),
            ($2, $3, $5, 'MEMBER', 'project', $6)
        """,
        uuid.uuid4(),
        uuid.uuid4(),
        ws_id,
        member_id,
        agent_id,
        proj_id,
    )
    return _SeedIds(
        ws_id=ws_id,
        sa_id=sa_id,
        wa_id=wa_id,
        member_id=member_id,
        agent_id=agent_id,
        proj_id=proj_id,
        other_proj_id=other_proj_id,
        issue_id=issue_id,
    )


async def _verify_system_settings_denied_callers(conn: asyncpg.Connection, ids: _SeedIds) -> None:
    # 1. Unbound kanban_app rejected on upsert; gets redacted salt on get
    async with conn.transaction():
        await conn.execute("SET LOCAL ROLE kanban_app")
        with pytest.raises(asyncpg.InsufficientPrivilegeError):
            async with conn.transaction():
                await conn.fetch(
                    "SELECT * FROM kb_auth.system_settings_upsert("
                    "true, true, 'deny', '[]'::jsonb, NULL, true, $1)",
                    "a" * 64,
                )
        anon_get = await conn.fetchrow("SELECT * FROM kb_auth.system_settings_get()")
        assert anon_get is not None
        assert anon_get["fake_env_decoy_enabled"] is True
        assert anon_get["webauthn_multi_origin_policy"] == "allow"
        assert anon_get["fake_env_decoy_salt"] == ""

    # 2. SERVER_ADMIN without AAL2 (unset, AAL1, malformed 'nan') rejected on upsert & redacted get
    for bad_aal in ("", "1", "nan", "-2"):
        async with conn.transaction():
            await conn.execute("SET LOCAL ROLE kanban_app")
            await conn.execute("SELECT set_config('app.principal_id', $1, true)", str(ids.sa_id))
            await conn.execute("SELECT set_config('app.aal_level', $1, true)", bad_aal)
            with pytest.raises(asyncpg.InsufficientPrivilegeError, match="AAL2_REQUIRED"):
                async with conn.transaction():
                    await conn.fetch(
                        "SELECT * FROM kb_auth.system_settings_upsert("
                        "true, true, 'deny', '[]'::jsonb, $1, true, $2)",
                        ids.sa_id,
                        "b" * 64,
                    )
            aal1_get = await conn.fetchrow("SELECT * FROM kb_auth.system_settings_get()")
            assert aal1_get is not None
            assert aal1_get["fake_env_decoy_salt"] == ""

    # 3. Non-admin & WORKSPACE_ADMIN at AAL2 rejected on upsert and receive redacted salt on get
    for non_sa in (ids.member_id, ids.wa_id):
        async with conn.transaction():
            await conn.execute("SET LOCAL ROLE kanban_app")
            await conn.execute("SELECT set_config('app.principal_id', $1, true)", str(non_sa))
            await conn.execute("SELECT set_config('app.aal_level', '2', true)")
            with pytest.raises(asyncpg.InsufficientPrivilegeError):
                async with conn.transaction():
                    await conn.fetch(
                        "SELECT * FROM kb_auth.system_settings_upsert("
                        "true, true, 'deny', '[]'::jsonb, $1, true, $2)",
                        non_sa,
                        "c" * 64,
                    )
            non_sa_get = await conn.fetchrow("SELECT * FROM kb_auth.system_settings_get()")
            assert non_sa_get is not None
            assert non_sa_get["fake_env_decoy_salt"] == ""


async def _verify_system_settings_rpcs(conn: asyncpg.Connection, ids: _SeedIds) -> None:
    """Verify AAL2 enforcement on upsert and decoy-salt redaction on get under PG16 roles."""
    seeded = await conn.fetchrow(
        "SELECT * FROM kb_auth.system_settings_upsert("
        "true, true, 'allow', '[\"https://alt.example\"]'::jsonb, NULL, true, $1)",
        "d" * 64,
    )
    assert seeded is not None
    assert seeded["fake_env_decoy_enabled"] is True
    assert seeded["fake_env_decoy_salt"] == "d" * 64

    await _verify_system_settings_denied_callers(conn, ids)

    # 4. SERVER_ADMIN at AAL2 succeeds on upsert (when principal matches) and reads real decoy salt
    async with conn.transaction():
        await conn.execute("SET LOCAL ROLE kanban_app")
        await conn.execute("SELECT set_config('app.principal_id', $1, true)", str(ids.sa_id))
        await conn.execute("SELECT set_config('app.aal_level', '2', true)")
        with pytest.raises(asyncpg.InsufficientPrivilegeError):
            async with conn.transaction():
                await conn.fetch(
                    "SELECT * FROM kb_auth.system_settings_upsert("
                    "true, true, 'deny', '[]'::jsonb, $1, true, $2)",
                    ids.member_id,
                    "e" * 64,
                )
        updated = await conn.fetchrow(
            "SELECT * FROM kb_auth.system_settings_upsert("
            "true, true, 'deny', '[]'::jsonb, $1, true, $2)",
            ids.sa_id,
            "e" * 64,
        )
        assert updated is not None
        assert updated["fake_env_decoy_salt"] == "e" * 64

        sa_get = await conn.fetchrow("SELECT * FROM kb_auth.system_settings_get()")
        assert sa_get is not None
        assert sa_get["fake_env_decoy_salt"] == "e" * 64

    # 5. app_rls_reader and kanban_relay NEVER execute upsert OR get even at SA + AAL2
    for denied_role in ("app_rls_reader", "kanban_relay"):
        async with conn.transaction():
            await conn.execute(f"SET LOCAL ROLE {denied_role}")
            await conn.execute("SELECT set_config('app.principal_id', $1, true)", str(ids.sa_id))
            await conn.execute("SELECT set_config('app.aal_level', '2', true)")
            with pytest.raises(asyncpg.InsufficientPrivilegeError):
                async with conn.transaction():
                    await conn.fetch(
                        "SELECT * FROM kb_auth.system_settings_upsert("
                        "true, true, 'deny', '[]'::jsonb, $1, true, $2)",
                        ids.sa_id,
                        "f" * 64,
                    )
            with pytest.raises(asyncpg.InsufficientPrivilegeError):
                async with conn.transaction():
                    await conn.fetchrow("SELECT * FROM kb_auth.system_settings_get()")


async def _verify_capability_guc_hardening(conn: asyncpg.Connection, ids: _SeedIds) -> None:
    """Verify human sessions work while invalid/empty token scopes & bad GUCs fail closed."""
    # 1. Human cookie session ('session') and non-token human RLSContext ('') succeed
    for human_scope in ("session", ""):
        async with conn.transaction():
            await conn.execute("SET LOCAL ROLE kanban_app")
            await conn.execute(
                "SELECT set_config('app.principal_id', $1, true), "
                "set_config('app.workspace_id', $2, true), "
                "set_config('app.token_scopes', $3, true)",
                str(ids.member_id),
                str(ids.ws_id),
                human_scope,
            )
            allowed = await conn.fetchval(
                "SELECT public.app_has_object_capability($1, 1)", ids.issue_id
            )
            assert allowed is True

    # 2. Invalid / empty-sentinel / auth-only token_scopes fail closed
    for bad_scope in ("NONE", "   ", ",", "auth", "unknown:scope"):
        async with conn.transaction():
            await conn.execute("SET LOCAL ROLE kanban_app")
            await conn.execute(
                "SELECT set_config('app.principal_id', $1, true), "
                "set_config('app.workspace_id', $2, true), "
                "set_config('app.token_scopes', $3, true)",
                str(ids.member_id),
                str(ids.ws_id),
                bad_scope,
            )
            allowed = await conn.fetchval(
                "SELECT public.app_has_object_capability($1, 1)", ids.issue_id
            )
            assert allowed is False

    # 3. Empty token_scopes fails closed for OBO agent, ephemeral script, or AGENT principal
    for principal_id, extra_guc, extra_val in (
        (ids.member_id, "app.agent_principal_id", str(ids.agent_id)),
        (ids.member_id, "app.ephemeral_project_id", str(ids.proj_id)),
        (ids.agent_id, "app.agent_principal_id", ""),
    ):
        async with conn.transaction():
            await conn.execute("SET LOCAL ROLE kanban_app")
            await conn.execute(
                "SELECT set_config('app.principal_id', $1, true), "
                "set_config('app.workspace_id', $2, true), "
                "set_config('app.token_scopes', '', true), "
                "set_config($3, $4, true)",
                str(principal_id),
                str(ids.ws_id),
                extra_guc,
                extra_val,
            )
            allowed = await conn.fetchval(
                "SELECT public.app_has_object_capability($1, 1)", ids.issue_id
            )
            assert allowed is False

    # 4. Malformed GUC casts & out-of-range masks fail closed cleanly (zero 22P02 cast exceptions)
    for bad_guc, bad_val in (
        ("app.credential_capability_mask", "not-an-int"),
        ("app.credential_capability_mask", "-1"),
        ("app.credential_capability_mask", "256"),
        ("app.credential_capability_mask", "0"),
        ("app.ephemeral_project_id", "not-a-uuid"),
        ("app.ephemeral_project_id", str(ids.other_proj_id)),
        ("app.credential_projects", "NONE"),
        ("app.credential_projects", "not-a-uuid"),
        ("app.credential_projects", str(ids.other_proj_id)),
        ("app.agent_principal_id", "not-a-uuid"),
    ):
        async with conn.transaction():
            await conn.execute("SET LOCAL ROLE kanban_app")
            await conn.execute(
                "SELECT set_config('app.principal_id', $1, true), "
                "set_config('app.workspace_id', $2, true), "
                "set_config('app.token_scopes', 'session', true), "
                "set_config($3, $4, true)",
                str(ids.member_id),
                str(ids.ws_id),
                bad_guc,
                bad_val,
            )
            allowed = await conn.fetchval(
                "SELECT public.app_has_object_capability($1, 1)", ids.issue_id
            )
            assert allowed is False

    # 5. Out-of-bounds p_object_id / p_mask arguments fail closed
    async with conn.transaction():
        await conn.execute("SET LOCAL ROLE kanban_app")
        await conn.execute(
            "SELECT set_config('app.principal_id', $1, true), "
            "set_config('app.workspace_id', $2, true), "
            "set_config('app.token_scopes', 'session', true)",
            str(ids.member_id),
            str(ids.ws_id),
        )
        assert await conn.fetchval("SELECT public.app_has_object_capability(NULL, 1)") is False
        assert (
            await conn.fetchval("SELECT public.app_has_object_capability($1, 0)", ids.issue_id)
            is False
        )
        assert (
            await conn.fetchval("SELECT public.app_has_object_capability($1, 256)", ids.issue_id)
            is False
        )


@pytest.mark.migration
async def test_p6_69_harden_system_settings_and_rls_gucs_migration_lifecycle() -> None:
    """Verify p6_69 upgrade, FORCE RLS + AAL2 behavioral hardening, downgrade, and re-upgrade."""
    async with MigrationHarness() as harness:
        prev_rev = harness.previous_of("p6_69_harden_system_settings_and_rls_gucs")
        assert prev_rev == "p6_68_fake_env_decoy_settings"

        # 1. Upgrade to p6_69
        await harness.upgrade("p6_69_harden_system_settings_and_rls_gucs")

        fn_rows = await harness.fetch(
            """
            SELECT n.nspname AS schema_name,
                   p.proname AS fn_name,
                   pg_get_userbyid(p.proowner) AS owner_role,
                   p.proconfig AS proconfig
            FROM pg_proc p
            JOIN pg_namespace n ON n.oid = p.pronamespace
            WHERE (n.nspname = 'kb_auth'
                   AND p.proname IN ('system_settings_get', 'system_settings_upsert'))
               OR (n.nspname = 'public' AND p.proname = 'app_has_object_capability')
            ORDER BY n.nspname, p.proname
            """
        )
        assert len(fn_rows) == 3
        by_name = {f"{r['schema_name']}.{r['fn_name']}": r for r in fn_rows}
        assert by_name["kb_auth.system_settings_get"]["owner_role"] == "kb_auth_owner"
        assert by_name["kb_auth.system_settings_upsert"]["owner_role"] == "kb_auth_owner"
        assert all(
            row["proconfig"] is not None and "search_path=pg_catalog, public" in row["proconfig"]
            for row in fn_rows
        )

        ids = await _seed_p6_69_entities(harness)
        conn = await asyncpg.connect(
            user=harness.user, database=harness.db_name, host=harness.socket_dir
        )
        try:
            await _verify_system_settings_rpcs(conn, ids)
            await _verify_capability_guc_hardening(conn, ids)
        finally:
            await conn.close()

        # 2. Downgrade back to p6_68 restores pre-p6_69 RPCs cleanly
        await harness.downgrade(prev_rev)
        down_owners = await harness.fetch(
            """
            SELECT p.proname, pg_get_userbyid(p.proowner) AS owner_role
            FROM pg_proc p
            JOIN pg_namespace n ON n.oid = p.pronamespace
            WHERE n.nspname = 'kb_auth'
              AND p.proname IN ('system_settings_get', 'system_settings_upsert')
            """
        )
        assert len(down_owners) == 2
        assert all(r["owner_role"] == "kb_auth_owner" for r in down_owners)

        # 3. Re-upgrade back to p6_69 re-enforces schema/EXECUTE ACL, AAL2 & salt redaction
        await harness.upgrade("p6_69_harden_system_settings_and_rls_gucs")
        conn_reup = await asyncpg.connect(
            user=harness.user, database=harness.db_name, host=harness.socket_dir
        )
        try:
            for denied_role in ("app_rls_reader", "kanban_relay"):
                async with conn_reup.transaction():
                    await conn_reup.execute(f"SET LOCAL ROLE {denied_role}")
                    with pytest.raises(asyncpg.InsufficientPrivilegeError):
                        await conn_reup.fetchrow("SELECT * FROM kb_auth.system_settings_get()")

            async with conn_reup.transaction():
                await conn_reup.execute("SET LOCAL ROLE kanban_app")
                await conn_reup.execute(
                    "SELECT set_config('app.principal_id', $1, true), "
                    "set_config('app.aal_level', '1', true)",
                    str(ids.sa_id),
                )
                row_aal1 = await conn_reup.fetchrow("SELECT * FROM kb_auth.system_settings_get()")
                assert row_aal1 is not None
                assert row_aal1["fake_env_decoy_salt"] == ""

                await conn_reup.execute("SELECT set_config('app.aal_level', '2', true)")
                row_aal2 = await conn_reup.fetchrow("SELECT * FROM kb_auth.system_settings_get()")
                assert row_aal2 is not None
                assert row_aal2["fake_env_decoy_salt"] == "e" * 64
        finally:
            await conn_reup.close()
