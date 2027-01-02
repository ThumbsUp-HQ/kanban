# Copyright 2026 Kanban Platform Contributors
# Apache-2.0 License. See LICENSE for details.
"""Migration lifecycle and security verification test for p6_71_harden_rls_gucs_switch_and_era."""

from __future__ import annotations

import uuid
from dataclasses import dataclass
from unittest.mock import AsyncMock, MagicMock

import asyncpg  # type: ignore[import-untyped]  # asyncpg lacks PEP 561 py.typed marker
import pytest

from database.session import (
    RLSRoleViolationError,
    RLSSessionFactory,
    UnboundRLSSessionError,
    _after_nested_begin,
    _after_soft_rollback,
    _after_transaction_end,
)
from database.tests.migration_harness import MigrationHarness

_REV = "p6_71_harden_rls_gucs_switch_and_era"
_PREV_REV = "p6_70_wire_agent_runtime_secret_role"
_ERA_TRIGGERS = (
    "role_bindings_era_refresh_aiud",
    "principals_era_refresh_au",
    "principal_group_edges_era_refresh_aiud",
    "resource_acl_era_refresh_aiud",
    "objects_era_refresh_aiud",
    "views_era_refresh_au",
    "principal_role_labels_after_sync_trg",
)


@dataclass(frozen=True, slots=True)
class _Ids:
    ws_a: uuid.UUID
    ws_b: uuid.UUID
    sa_id: uuid.UUID
    wa_proj_scoped_id: uuid.UUID
    sa_ws_scoped_id: uuid.UUID
    member_a_id: uuid.UUID
    victim_b_id: uuid.UUID
    grp_proj_admin_id: uuid.UUID
    grp_member_id: uuid.UUID
    disabled_id: uuid.UUID
    agent_id: uuid.UUID
    proj_a1_id: uuid.UUID
    proj_a2_id: uuid.UUID
    proj_b1_id: uuid.UUID
    issue_a1_id: uuid.UUID
    issue_a2_id: uuid.UUID
    issue_b1_id: uuid.UUID
    auth_card_id: uuid.UUID
    linked_b_id: uuid.UUID


@dataclass(frozen=True, slots=True)
class _UserSeed:
    ws_id: uuid.UUID
    uid: uuid.UUID
    ckey: str
    display_name: str
    email: str
    status: str = "ACTIVE"


@dataclass(frozen=True, slots=True)
class _ProjectSeed:
    ws_id: uuid.UUID
    proj_id: uuid.UUID
    ident: str
    owner_id: uuid.UUID
    issue_id: uuid.UUID


async def _seed_user(harness: MigrationHarness, seed: _UserSeed) -> None:
    await harness.execute(
        "SELECT public.register_object('user'::public.object_kind, $1, NULL, $2, $3, $4, $4)",
        seed.ws_id,
        seed.ckey,
        seed.display_name,
        seed.uid,
    )
    await harness.execute(
        "INSERT INTO public.principals (id, workspace_id, principal_type, display_name, status) "
        "VALUES ($1, $2, 'USER', $3, $4)",
        seed.uid,
        seed.ws_id,
        seed.display_name,
        seed.status,
    )
    await harness.execute(
        "INSERT INTO public.users (id, workspace_id, email) VALUES ($1, $2, $3)",
        seed.uid,
        seed.ws_id,
        seed.email,
    )


async def _seed_project_and_issue(harness: MigrationHarness, seed: _ProjectSeed) -> None:
    await harness.execute(
        "SELECT public.register_object('project'::public.object_kind, $1, NULL, $2, $3, $4, $5)",
        seed.ws_id,
        seed.ident,
        f"Project {seed.ident}",
        seed.owner_id,
        seed.proj_id,
    )
    await harness.execute(
        "INSERT INTO public.projects (id, workspace_id, identifier, name) VALUES ($1, $2, $3, $4)",
        seed.proj_id,
        seed.ws_id,
        seed.ident,
        f"Project {seed.ident}",
    )
    await harness.execute(
        "UPDATE public.projects SET issue_seq_counter = 1 WHERE id = $1", seed.proj_id
    )
    st_id = await harness.fetchval(
        "SELECT id FROM public.workflow_states WHERE project_id = $1 AND is_default = true LIMIT 1",
        seed.proj_id,
    )
    prio_id = await harness.fetchval(
        "SELECT id FROM public.project_priorities "
        "WHERE project_id = $1 AND is_default = true LIMIT 1",
        seed.proj_id,
    )
    await harness.execute(
        "SELECT public.register_object("
        "'issue'::public.object_kind, $1, $2, $3, 'Test Issue', $4, $5)",
        seed.ws_id,
        seed.proj_id,
        f"{seed.ident}-1",
        seed.owner_id,
        seed.issue_id,
    )
    await harness.execute(
        "INSERT INTO public.issues ("
        "id, workspace_id, project_id, sequence_id, state_id, priority_id, "
        "summary, created_by_id, board_rank"
        ") VALUES ($1, $2, $3, 1, $4, $5, 'Test Issue', $6, '0|hzzzzz:')",
        seed.issue_id,
        seed.ws_id,
        seed.proj_id,
        st_id,
        prio_id,
        seed.owner_id,
    )


async def _seed_fixtures(harness: MigrationHarness) -> _Ids:
    ids = _Ids(
        ws_a=uuid.uuid4(),
        ws_b=uuid.uuid4(),
        sa_id=uuid.uuid4(),
        wa_proj_scoped_id=uuid.uuid4(),
        sa_ws_scoped_id=uuid.uuid4(),
        member_a_id=uuid.uuid4(),
        victim_b_id=uuid.uuid4(),
        grp_proj_admin_id=uuid.uuid4(),
        grp_member_id=uuid.uuid4(),
        disabled_id=uuid.uuid4(),
        agent_id=uuid.uuid4(),
        proj_a1_id=uuid.uuid4(),
        proj_a2_id=uuid.uuid4(),
        proj_b1_id=uuid.uuid4(),
        issue_a1_id=uuid.uuid4(),
        issue_a2_id=uuid.uuid4(),
        issue_b1_id=uuid.uuid4(),
        auth_card_id=uuid.uuid4(),
        linked_b_id=uuid.uuid4(),
    )
    await harness.execute(
        "INSERT INTO public.workspaces (id, slug, name) VALUES ($1, $2, 'WS A'), ($3, $4, 'WS B')",
        ids.ws_a,
        f"p671a-{ids.ws_a.hex[:8]}",
        ids.ws_b,
        f"p671b-{ids.ws_b.hex[:8]}",
    )
    for u_seed in (
        _UserSeed(ids.ws_a, ids.sa_id, "p671-sa", "SA User", "shared-sa@p671.local"),
        _UserSeed(ids.ws_a, ids.wa_proj_scoped_id, "p671-wap", "Proj WA", "wap@p671.local"),
        _UserSeed(ids.ws_a, ids.sa_ws_scoped_id, "p671-saws", "WS SA", "saws@p671.local"),
        _UserSeed(ids.ws_a, ids.member_a_id, "p671-mema", "Member A", "collide@p671.local"),
        _UserSeed(ids.ws_a, ids.grp_member_id, "p671-gm", "Group Member", "gm@p671.local"),
        _UserSeed(
            ids.ws_a, ids.disabled_id, "p671-dis", "Disabled User", "dis@p671.local", "DISABLED"
        ),
        _UserSeed(ids.ws_b, ids.victim_b_id, "p671-vicb", "Victim B", "shared-sa@p671.local"),
        _UserSeed(ids.ws_b, ids.linked_b_id, "p671-lnkb", "Linked B", "linked@p671.local"),
    ):
        await _seed_user(harness, u_seed)
    await harness.execute(
        "INSERT INTO public.principals (id, workspace_id, principal_type, display_name) "
        "VALUES ($1, $2, 'AGENT', 'P671 Agent'), ($3, $2, 'GROUP', 'Proj Admin Grp')",
        ids.agent_id,
        ids.ws_a,
        ids.grp_proj_admin_id,
    )
    await harness.execute(
        "INSERT INTO public.groups (id, workspace_id, name) VALUES ($1, $2, 'Proj Admin Grp')",
        ids.grp_proj_admin_id,
        ids.ws_a,
    )
    await harness.execute(
        "INSERT INTO public.principal_group_edges (workspace_id, group_id, member_id) "
        "VALUES ($1, $2, $3)",
        ids.ws_a,
        ids.grp_proj_admin_id,
        ids.grp_member_id,
    )
    for p_seed in (
        _ProjectSeed(ids.ws_a, ids.proj_a1_id, "P71A", ids.sa_id, ids.issue_a1_id),
        _ProjectSeed(ids.ws_a, ids.proj_a2_id, "P71B", ids.sa_id, ids.issue_a2_id),
        _ProjectSeed(ids.ws_b, ids.proj_b1_id, "P71C", ids.victim_b_id, ids.issue_b1_id),
    ):
        await _seed_project_and_issue(harness, p_seed)
    await harness.execute("SELECT public.seed_workspace_rbac_roles($1)", ids.ws_a)
    sys_admin_role_id = await harness.fetchval(
        "SELECT id FROM public.rbac_roles WHERE workspace_id = $1 AND slug = 'system-admin'",
        ids.ws_a,
    )
    ws_admin_role_id = await harness.fetchval(
        "SELECT id FROM public.rbac_roles WHERE workspace_id = $1 AND slug = 'workspace-admin'",
        ids.ws_a,
    )
    assert sys_admin_role_id is not None
    assert ws_admin_role_id is not None
    await harness.execute(
        "INSERT INTO public.role_bindings "
        "(id, workspace_id, principal_id, role, scope_type, project_id) VALUES "
        "($1, $4, $5, 'SERVER_ADMIN', 'server', NULL), "
        "($2, $4, $6, 'MEMBER', 'project', $8), "
        "($3, $4, $7, 'MEMBER', 'project', $8)",
        uuid.uuid4(),
        uuid.uuid4(),
        uuid.uuid4(),
        ids.ws_a,
        ids.sa_id,
        ids.member_a_id,
        ids.agent_id,
        ids.proj_a1_id,
    )
    # Project-scoped SERVER_ADMIN / WORKSPACE_ADMIN labels (direct + group) MUST NOT escalate
    conn_seed = await asyncpg.connect(
        user=harness.user, database=harness.db_name, host=harness.socket_dir
    )
    try:
        async with conn_seed.transaction():
            await conn_seed.execute("SET LOCAL ROLE kanban_migrator")
            await conn_seed.execute(
                "INSERT INTO public.principal_role_labels "
                "(workspace_id, principal_id, role_id, project_id) VALUES "
                "($1, $2, $5, $7), "
                "($1, $3, $6, $7), "
                "($1, $4, $5, $7)",
                ids.ws_a,
                ids.wa_proj_scoped_id,
                ids.sa_ws_scoped_id,
                ids.grp_proj_admin_id,
                ws_admin_role_id,
                sys_admin_role_id,
                ids.proj_a1_id,
            )
    finally:
        await conn_seed.close()
    await harness.execute(
        "INSERT INTO public.role_bindings "
        "(id, workspace_id, principal_id, role, scope_type, project_id) VALUES "
        "($1, $2, $3, 'WORKSPACE_MEMBER', 'workspace', NULL), "
        "($4, $2, $5, 'WORKSPACE_MEMBER', 'workspace', NULL)",
        uuid.uuid4(),
        ids.ws_b,
        ids.victim_b_id,
        uuid.uuid4(),
        ids.linked_b_id,
    )
    await harness.execute(
        "INSERT INTO public.auth_provider_cards "
        "(id, provider_kind, slug, display_name, is_enabled, sort_rank, public_config) "
        "VALUES ($1, 'OIDC', 'p671-oidc', 'P671 OIDC', true, '0|hzzzzz:', '{}'::jsonb)",
        ids.auth_card_id,
    )
    await harness.execute(
        "INSERT INTO public.user_identities "
        "(id, workspace_id, principal_id, auth_card_id, immutable_subject_id, "
        "subject_email_at_link) VALUES "
        "($1, $2, $3, $4, 'sub-verified-1', 'mem@p671.local'), "
        "($5, $6, $7, $4, 'sub-verified-1', 'linked@p671.local')",
        uuid.uuid4(),
        ids.ws_a,
        ids.member_a_id,
        ids.auth_card_id,
        uuid.uuid4(),
        ids.ws_b,
        ids.linked_b_id,
    )
    await harness.execute(
        "SELECT * FROM kb_auth.system_settings_upsert("
        "true, true, 'deny', '[]'::jsonb, NULL, true, $1)",
        "a" * 64,
    )
    return ids


async def _verify_guc_and_scope_helpers(conn: asyncpg.Connection, ids: _Ids) -> None:
    """Verify app_try_parse_uuid, token scope normalization, and zero 22P02 cast failures."""
    async with conn.transaction():
        await conn.execute("SET LOCAL ROLE kanban_app")
        # 1. app_try_parse_uuid
        assert await conn.fetchval("SELECT public.app_try_parse_uuid(NULL)") is None
        assert await conn.fetchval("SELECT public.app_try_parse_uuid('')") is None
        assert await conn.fetchval("SELECT public.app_try_parse_uuid('   ')") is None
        assert await conn.fetchval("SELECT public.app_try_parse_uuid('NONE')") is None
        assert await conn.fetchval("SELECT public.app_try_parse_uuid('none')") is None
        assert await conn.fetchval("SELECT public.app_try_parse_uuid('not-a-uuid')") is None
        assert (
            await conn.fetchval("SELECT public.app_try_parse_uuid($1)", str(ids.ws_a)) == ids.ws_a
        )

        # 2. app_current_token_scopes normalization & NONE dominance
        for empty_raw in ("", "   ", "NONE", "none", "read, NONE", " , , "):
            await conn.execute("SELECT set_config('app.token_scopes', $1, true)", empty_raw)
            assert await conn.fetchval("SELECT public.app_current_token_scopes()") == []
            assert (
                await conn.fetchval("SELECT public.app_parse_token_scope_mask($1)", empty_raw) == 0
            )

        await conn.execute("SELECT set_config('app.token_scopes', ' read , , write ', true)")
        assert await conn.fetchval("SELECT public.app_current_token_scopes()") == ["read", "write"]

        # 3. Malformed principal/workspace/cred/aal/mask GUCs fail closed without 22P02
        await conn.execute(
            "SELECT set_config('app.principal_id', 'NONE', true), "
            "set_config('app.workspace_id', 'bad-uuid', true), "
            "set_config('app.credential_workspaces', $1, true), "
            "set_config('app.credential_projects', $2, true), "
            "set_config('app.aal_level', 'nan', true), "
            "set_config('app.credential_capability_mask', '999', true)",
            f"{ids.ws_a},bad",
            f"{ids.proj_a1_id},bad",
        )
        assert await conn.fetchval("SELECT public.app_current_principal_id()") is None
        assert await conn.fetchval("SELECT public.app_current_workspace_id()") is None
        assert await conn.fetchval("SELECT public.app_credential_workspaces()") == []
        assert await conn.fetchval("SELECT public.app_credential_projects()") == []
        assert await conn.fetchval("SELECT public.app_current_aal_level()") == 0
        assert await conn.fetchval("SELECT public.app_credential_capability_mask()") == 0
        assert (
            await conn.fetchval("SELECT public.app_principal_has_role(NULL, ARRAY['SERVER_ADMIN'])")
            is False
        )
        assert (
            await conn.fetchval("SELECT public.app_has_object_capability($1, 1)", ids.issue_a1_id)
            is False
        )


async def _verify_scopes_obo_and_system_settings(conn: asyncpg.Connection, ids: _Ids) -> None:
    """Verify narrowed scopes, OBO, and credential boundaries in role/settings helpers."""
    # Narrowed scopes / NONE / bad mask / cred_projects / OBO fail closed
    for bad_gucs in (
        {"app.token_scopes": "read"},
        {"app.token_scopes": "admin:read"},
        {"app.token_scopes": "write"},
        {"app.token_scopes": "NONE"},
        {"app.token_scopes": "unknown:scope"},
        {"app.token_scopes": "   "},
        {"app.token_scopes": "", "app.agent_principal_id": str(ids.agent_id)},
        {"app.token_scopes": "session", "app.agent_principal_id": str(ids.agent_id)},
        {"app.token_scopes": "session", "app.ephemeral_project_id": str(ids.proj_a1_id)},
        {"app.token_scopes": "session", "app.credential_projects": str(ids.proj_a1_id)},
        {"app.token_scopes": "session", "app.credential_workspaces": str(ids.ws_b)},
        {"app.token_scopes": "session", "app.credential_capability_mask": "63"},
        {"app.token_scopes": "session", "app.credential_capability_mask": "bad"},
        {"app.token_scopes": "session", "app.workspace_id": "bad-uuid"},
    ):
        async with conn.transaction():
            await conn.execute("SET LOCAL ROLE kanban_app")
            await conn.execute(
                "SELECT set_config('app.principal_id', $1, true), "
                "set_config('app.workspace_id', $2, true), "
                "set_config('app.aal_level', '2', true)",
                str(ids.sa_id),
                str(ids.ws_a),
            )
            for k, v in bad_gucs.items():
                await conn.execute("SELECT set_config($1, $2, true)", k, v)
            assert (
                await conn.fetchval(
                    "SELECT public.app_principal_has_role(NULL, ARRAY['SERVER_ADMIN'])"
                )
                is False
            ), f"expected False for {bad_gucs}"
            row = await conn.fetchrow("SELECT * FROM kb_auth.system_settings_get()")
            assert row is not None
            assert row["fake_env_decoy_salt"] == "", f"expected redacted salt for {bad_gucs}"
            with pytest.raises(asyncpg.InsufficientPrivilegeError):
                async with conn.transaction():
                    await conn.fetch(
                        "SELECT * FROM kb_auth.system_settings_upsert("
                        "true, true, 'deny', '[]'::jsonb, $1, true, $2)",
                        ids.sa_id,
                        "b" * 64,
                    )

    # Full SA at AAL2 with session scope passes both role check & settings read/write
    async with conn.transaction():
        await conn.execute("SET LOCAL ROLE kanban_app")
        await conn.execute(
            "SELECT set_config('app.principal_id', $1, true), "
            "set_config('app.workspace_id', $2, true), "
            "set_config('app.token_scopes', 'session', true), "
            "set_config('app.aal_level', '2', true)",
            str(ids.sa_id),
            str(ids.ws_a),
        )
        assert (
            await conn.fetchval("SELECT public.app_principal_has_role(NULL, ARRAY['SERVER_ADMIN'])")
            is True
        )
        row = await conn.fetchrow("SELECT * FROM kb_auth.system_settings_get()")
        assert row is not None
        assert row["fake_env_decoy_salt"] == "a" * 64

    # kanban_agent_runtime revoked from settings and switch RPCs
    async with conn.transaction():
        await conn.execute("SET LOCAL ROLE kanban_agent_runtime")
        for sql in (
            "SELECT * FROM kb_auth.system_settings_get()",
            "SELECT * FROM public.kb_auth_switch_workspace(gen_random_uuid(), gen_random_uuid())",
        ):
            with pytest.raises(asyncpg.InsufficientPrivilegeError):
                async with conn.transaction():
                    await conn.fetch(sql)


async def _verify_workspace_switch(conn: asyncpg.Connection, ids: _Ids) -> None:
    """Verify zero email auto-merge and strict active/verified checks in workspace switch."""
    prosrc = await conn.fetchval(
        "SELECT prosrc FROM pg_proc p JOIN pg_namespace n ON n.oid = p.pronamespace "
        "WHERE n.nspname = 'public' AND p.proname = 'kb_auth_switch_workspace'"
    )
    assert "lower(u.email)" not in str(prosrc).lower()
    assert "lower(v_email)" not in str(prosrc).lower()

    # 1. Colliding SA provisions synthetic principal; victim_b untouched
    async with conn.transaction():
        await conn.execute("SET LOCAL ROLE kanban_app")
        await conn.execute(
            "SELECT set_config('app.principal_id', $1, true), "
            "set_config('app.workspace_id', $2, true), "
            "set_config('app.token_scopes', 'session', true)",
            str(ids.sa_id),
            str(ids.ws_a),
        )
        sw = await conn.fetchrow(
            "SELECT workspace_id, principal_id FROM public.kb_auth_switch_workspace($1, $2)",
            ids.ws_b,
            ids.sa_id,
        )
        assert sw is not None
        assert sw["workspace_id"] == ids.ws_b
        assert sw["principal_id"] != ids.victim_b_id
    prov_email = await conn.fetchval(
        "SELECT email FROM public.users WHERE id = $1", sw["principal_id"]
    )
    assert str(prov_email).startswith("server-admin+")
    assert str(prov_email).endswith("@local.kanban")
    victim_roles = await conn.fetch(
        "SELECT role::text FROM public.role_bindings WHERE workspace_id = $1 AND principal_id = $2",
        ids.ws_b,
        ids.victim_b_id,
    )
    assert [r["role"] for r in victim_roles] == ["WORKSPACE_MEMBER"]

    # 2. Verified user_identities link succeeds; colliding-email unlinked fails
    async with conn.transaction():
        await conn.execute("SET LOCAL ROLE kanban_app")
        await conn.execute(
            "SELECT set_config('app.principal_id', $1, true), "
            "set_config('app.workspace_id', $2, true), "
            "set_config('app.token_scopes', 'session', true)",
            str(ids.member_a_id),
            str(ids.ws_a),
        )
        sw_linked = await conn.fetchrow(
            "SELECT workspace_id, principal_id FROM public.kb_auth_switch_workspace($1, $2)",
            ids.ws_b,
            ids.member_a_id,
        )
        assert sw_linked is not None
        assert sw_linked["principal_id"] == ids.linked_b_id

    # 3. OBO agent, disallowed credential_workspaces, credential_projects, mask=0,
    #    token_scopes=NONE, AGENT caller, disabled caller, missing WS denied
    for pid, ws, extra_k, extra_v, target_ws in (
        (ids.sa_id, ids.ws_a, "app.agent_principal_id", str(ids.agent_id), ids.ws_b),
        (ids.sa_id, ids.ws_a, "app.credential_workspaces", str(ids.ws_a), ids.ws_b),
        (ids.member_a_id, ids.ws_a, "app.credential_projects", str(ids.proj_a1_id), ids.ws_a),
        (ids.member_a_id, ids.ws_a, "app.credential_capability_mask", "0", ids.ws_a),
        (ids.member_a_id, ids.ws_a, "app.token_scopes", "NONE", ids.ws_a),
        (ids.agent_id, ids.ws_a, "app.token_scopes", "session", ids.ws_a),
        (ids.disabled_id, ids.ws_a, "app.token_scopes", "session", ids.ws_a),
    ):
        async with conn.transaction():
            await conn.execute("SET LOCAL ROLE kanban_app")
            await conn.execute(
                "SELECT set_config('app.principal_id', $1, true), "
                "set_config('app.workspace_id', $2, true), "
                "set_config('app.token_scopes', 'session', true), "
                "set_config($3, $4, true)",
                str(pid),
                str(ws),
                extra_k,
                extra_v,
            )
            with pytest.raises(asyncpg.InsufficientPrivilegeError):
                async with conn.transaction():
                    await conn.fetch(
                        "SELECT * FROM public.kb_auth_switch_workspace($1, $2)",
                        target_ws,
                        pid,
                    )

    # 4. kb_auth_create_workspace enforces USER, credential boundaries, mask>=64, and scopes
    for pid, extra_k, extra_v in (
        (ids.agent_id, "app.token_scopes", "session"),
        (ids.member_a_id, "app.credential_workspaces", str(ids.ws_a)),
        (ids.member_a_id, "app.credential_projects", str(ids.proj_a1_id)),
        (ids.member_a_id, "app.credential_capability_mask", "63"),
        (ids.member_a_id, "app.token_scopes", "NONE"),
    ):
        async with conn.transaction():
            await conn.execute("SET LOCAL ROLE kanban_app")
            await conn.execute(
                "SELECT set_config('app.principal_id', $1, true), "
                "set_config('app.workspace_id', $2, true), "
                "set_config('app.token_scopes', 'session', true), "
                "set_config($3, $4, true)",
                str(pid),
                str(ids.ws_a),
                extra_k,
                extra_v,
            )
            with pytest.raises(asyncpg.InsufficientPrivilegeError):
                async with conn.transaction():
                    await conn.fetch(
                        "SELECT * FROM public.kb_auth_create_workspace("
                        "'Blocked WS', $1, $2, 'letters', NULL)",
                        f"blk-{uuid.uuid4().hex[:8]}",
                        pid,
                    )

    async with conn.transaction():
        await conn.execute("SET LOCAL ROLE kanban_app")
        await conn.execute(
            "SELECT set_config('app.principal_id', $1, true), "
            "set_config('app.workspace_id', $2, true), "
            "set_config('app.token_scopes', 'session', true)",
            str(ids.member_a_id),
            str(ids.ws_a),
        )
        created = await conn.fetchrow(
            "SELECT workspace_id, principal_id FROM public.kb_auth_create_workspace("
            "'Allowed WS', $1, $2, 'letters', NULL)",
            f"ok-{uuid.uuid4().hex[:8]}",
            ids.member_a_id,
        )
        assert created is not None
        assert created["workspace_id"] is not None

    async with conn.transaction():
        await conn.execute("SET LOCAL ROLE kanban_app")
        await conn.execute(
            "SELECT set_config('app.principal_id', $1, true), "
            "set_config('app.workspace_id', $2, true), "
            "set_config('app.token_scopes', 'session', true)",
            str(ids.sa_id),
            str(ids.ws_a),
        )
        with pytest.raises(asyncpg.NoDataFoundError):
            async with conn.transaction():
                await conn.fetch(
                    "SELECT * FROM public.kb_auth_switch_workspace($1, $2)",
                    uuid.uuid4(),
                    ids.sa_id,
                )


async def _verify_scope_dominance_and_era_triggers(conn: asyncpg.Connection, ids: _Ids) -> None:
    """Verify scope dominance, SECDEF ERA trigger hardening, and cross-WS revocation purge."""
    # 1. Inspect ERA trigger function metadata
    rows = await conn.fetch(
        """
        SELECT p.proname, p.prosecdef, pg_get_userbyid(p.proowner) AS owner_role,
               p.proconfig,
               has_function_privilege('public', p.oid, 'EXECUTE') AS pub_exec,
               has_function_privilege('kanban_app', p.oid, 'EXECUTE') AS app_exec
        FROM pg_proc p
        JOIN pg_namespace n ON n.oid = p.pronamespace
        WHERE n.nspname = 'public' AND p.proname = ANY($1::text[])
        """,
        list(_ERA_TRIGGERS),
    )
    assert len(rows) == len(_ERA_TRIGGERS)
    for row in rows:
        assert row["prosecdef"] is True
        assert row["owner_role"] == "kanban_migrator"
        assert row["proconfig"] is not None
        assert "search_path=pg_catalog, public, kb_auth" in row["proconfig"]
        assert row["pub_exec"] is False
        assert row["app_exec"] is False

    # 2. Project-scoped WORKSPACE_ADMIN/SERVER_ADMIN labels (direct + group)
    #    must NOT sync into role_bindings or escalate workspace-wide or to project ADMIN (255)
    synced_escalation = await conn.fetchval(
        "SELECT count(*) FROM public.role_bindings "
        "WHERE workspace_id = $1 AND principal_id = ANY($2::uuid[]) "
        "AND role IN ('SERVER_ADMIN', 'WORKSPACE_ADMIN')",
        ids.ws_a,
        [ids.wa_proj_scoped_id, ids.grp_proj_admin_id, ids.grp_member_id, ids.sa_ws_scoped_id],
    )
    assert synced_escalation == 0
    for bad_admin_id in (ids.wa_proj_scoped_id, ids.grp_member_id, ids.sa_ws_scoped_id):
        mask_a1 = await conn.fetchval(
            "SELECT allow_mask FROM public.effective_resource_access "
            "WHERE workspace_id = $1 AND object_id = $2 AND principal_id = $3",
            ids.ws_a,
            ids.issue_a1_id,
            bad_admin_id,
        )
        mask_a2 = await conn.fetchval(
            "SELECT allow_mask FROM public.effective_resource_access "
            "WHERE workspace_id = $1 AND object_id = $2 AND principal_id = $3",
            ids.ws_a,
            ids.issue_a2_id,
            bad_admin_id,
        )
        assert (mask_a1 or 0) == 0
        assert (mask_a2 or 0) == 0
    # role_bindings CHECK constraint rejects mismatched scope_type rows
    with pytest.raises(asyncpg.CheckViolationError):
        async with conn.transaction():
            await conn.execute(
                "INSERT INTO public.role_bindings "
                "(id, workspace_id, principal_id, role, scope_type, project_id) "
                "VALUES ($1, $2, $3, 'WORKSPACE_ADMIN', 'project', $4)",
                uuid.uuid4(),
                ids.ws_a,
                ids.wa_proj_scoped_id,
                ids.proj_a1_id,
            )

    for bad_admin_id, role_name in (
        (ids.wa_proj_scoped_id, "WORKSPACE_ADMIN"),
        (ids.grp_member_id, "WORKSPACE_ADMIN"),
        (ids.sa_ws_scoped_id, "SERVER_ADMIN"),
    ):
        async with conn.transaction():
            await conn.execute("SET LOCAL ROLE kanban_app")
            await conn.execute(
                "SELECT set_config('app.principal_id', $1, true), "
                "set_config('app.workspace_id', $2, true), "
                "set_config('app.token_scopes', 'session', true)",
                str(bad_admin_id),
                str(ids.ws_a),
            )
            assert (
                await conn.fetchval(
                    "SELECT public.app_principal_has_role($1, ARRAY[$2::text])",
                    ids.proj_a1_id,
                    role_name,
                )
                is False
            )

    # 3. PL/pgSQL wrapper DO block cannot bypass CROSS_WORKSPACE_ERA_REBUILD_FORBIDDEN
    async with conn.transaction():
        await conn.execute("SET LOCAL ROLE kanban_app")
        await conn.execute(
            "SELECT set_config('app.principal_id', $1, true), "
            "set_config('app.workspace_id', $2, true), "
            "set_config('app.token_scopes', 'session', true)",
            str(ids.member_a_id),
            str(ids.ws_a),
        )
        with pytest.raises(asyncpg.InsufficientPrivilegeError, match="CROSS_WORKSPACE"):
            async with conn.transaction():
                await conn.execute(
                    f"DO $$ BEGIN "
                    f"PERFORM public.rebuild_effective_access_for_workspace('{ids.ws_b}'::uuid); "
                    f"END $$;"
                )
        with pytest.raises(asyncpg.InsufficientPrivilegeError):
            async with conn.transaction():
                await conn.execute(
                    "SELECT public._rebuild_effective_access_for_workspace_internal($1)",
                    ids.ws_a,
                )

    # 4. Revoking SERVER_ADMIN purges stale cross-workspace allow_mask via SECDEF trigger
    before_mask = await conn.fetchval(
        "SELECT allow_mask FROM public.effective_resource_access "
        "WHERE workspace_id = $1 AND object_id = $2 AND principal_id = $3",
        ids.ws_b,
        ids.issue_b1_id,
        ids.sa_id,
    )
    assert before_mask == 255
    async with conn.transaction():
        await conn.execute("SET LOCAL ROLE kanban_app")
        await conn.execute("SELECT set_config('app.principal_id', $1, true)", str(ids.sa_id))
        await conn.execute("SELECT set_config('app.workspace_id', $1, true)", str(ids.ws_a))
        await conn.execute("SELECT set_config('app.aal_level', '2', true)")
        await conn.execute("SELECT set_config('app.token_scopes', 'session', true)")
        await conn.execute(
            "DELETE FROM public.role_bindings "
            "WHERE workspace_id = $1 AND principal_id = $2 "
            "AND role = 'SERVER_ADMIN' AND scope_type = 'server'",
            ids.ws_a,
            ids.sa_id,
        )
    after_mask = await conn.fetchval(
        "SELECT allow_mask FROM public.effective_resource_access "
        "WHERE workspace_id = $1 AND object_id = $2 AND principal_id = $3",
        ids.ws_b,
        ids.issue_b1_id,
        ids.sa_id,
    )
    assert (after_mask or 0) == 0


_ACL_PARITY_FUNCS = (
    "app_current_principal_id",
    "app_credential_workspaces",
    "app_credential_projects",
    "app_current_workspace_id",
    "app_current_aal_level",
    "app_credential_capability_mask",
    "app_current_token_scopes",
    "app_parse_token_scope_mask",
    "app_principal_has_role",
    "role_bindings_era_refresh_aiud",
    "principals_era_refresh_au",
    "principal_group_edges_era_refresh_aiud",
    "resource_acl_era_refresh_aiud",
    "objects_era_refresh_aiud",
    "views_era_refresh_au",
)


async def _fetch_func_acls(harness: MigrationHarness) -> dict[str, dict[str, bool]]:
    rows = await harness.fetch(
        """
        SELECT p.proname,
               has_function_privilege('public', p.oid, 'EXECUTE') AS pub,
               has_function_privilege('kanban_app', p.oid, 'EXECUTE') AS app,
               has_function_privilege('app_rls_reader', p.oid, 'EXECUTE') AS rdr,
               has_function_privilege('kanban_relay', p.oid, 'EXECUTE') AS rel,
               has_function_privilege('kanban_agent_runtime', p.oid, 'EXECUTE') AS ag_rt,
               has_function_privilege('kb_auth_owner', p.oid, 'EXECUTE') AS auth_own,
               has_function_privilege('kb_infra_owner', p.oid, 'EXECUTE') AS infra_own,
               has_function_privilege('kanban_migrator', p.oid, 'EXECUTE') AS mig
        FROM pg_proc p JOIN pg_namespace n ON n.oid = p.pronamespace
        WHERE n.nspname = 'public' AND p.proname = ANY($1::text[])
        """,
        list(_ACL_PARITY_FUNCS),
    )
    return {
        str(r["proname"]): {
            role: bool(r[role])
            for role in ("pub", "app", "rdr", "rel", "ag_rt", "auth_own", "infra_own", "mig")
        }
        for r in rows
    }


@pytest.mark.migration
async def test_p6_71_harden_rls_gucs_switch_and_era_migration_lifecycle() -> None:
    """Verify p6_71 upgrade from p6_70, security invariants, downgrade ACL parity, re-upgrade."""
    async with MigrationHarness() as harness:
        assert harness.previous_of(_REV) == _PREV_REV

        await harness.upgrade(_PREV_REV)
        pre_p671_acls = await _fetch_func_acls(harness)

        await harness.upgrade(_REV)
        ids = await _seed_fixtures(harness)

        conn = await asyncpg.connect(
            user=harness.user, database=harness.db_name, host=harness.socket_dir
        )
        try:
            await _verify_guc_and_scope_helpers(conn, ids)
            await _verify_scopes_obo_and_system_settings(conn, ids)
            await _verify_workspace_switch(conn, ids)
            await _verify_scope_dominance_and_era_triggers(conn, ids)
        finally:
            await conn.close()

        # Downgrade cleanly back to p6_70 and verify exact pg_proc.proacl parity
        await harness.downgrade(_PREV_REV)
        gone_fn = await harness.fetchval(
            "SELECT proname FROM pg_proc p JOIN pg_namespace n ON n.oid = p.pronamespace "
            "WHERE n.nspname = 'public' AND p.proname = 'app_try_parse_uuid'"
        )
        assert gone_fn is None
        post_down_acls = await _fetch_func_acls(harness)
        assert post_down_acls == pre_p671_acls

        # Re-upgrade cleanly back to p6_71
        await harness.upgrade(_REV)
        back_fn = await harness.fetchval(
            "SELECT proname FROM pg_proc p JOIN pg_namespace n ON n.oid = p.pronamespace "
            "WHERE n.nspname = 'public' AND p.proname = 'app_try_parse_uuid'"
        )
        assert back_fn == "app_try_parse_uuid"


async def test_rls_session_forbids_agent_runtime_inheritance_and_guards_snapshots() -> None:
    """Verify kanban_agent_runtime inheritance rejection and defensive session snapshot guards."""
    assert "kanban_agent_runtime" in RLSSessionFactory._FORBIDDEN_INHERITED_ROLES  # noqa: SLF001

    mock_result = MagicMock()
    mock_result.all.return_value = [
        ("kanban_app", False, False, False),
        ("kanban_agent_runtime", False, False, False),
    ]
    mock_conn = AsyncMock()
    mock_conn.execute.return_value = mock_result
    mock_ctx = AsyncMock()
    mock_ctx.__aenter__.return_value = mock_conn
    mock_ctx.__aexit__.return_value = False
    mock_engine = MagicMock()
    mock_engine.connect.return_value = mock_ctx

    factory = RLSSessionFactory(mock_engine)
    assert factory.sessionmaker is not None
    with pytest.raises(RLSRoleViolationError, match="kanban_agent_runtime"):
        await factory.verify_non_bypass_role()

    # Defensive snapshot-container guards (non-dict info values and missing rollback snapshots)
    nested_tx = MagicMock()
    nested_tx.parent = MagicMock()

    sess_bad_snap = MagicMock()
    sess_bad_snap.info = {"_rls_savepoint_snapshots": "not-a-dict"}
    _after_nested_begin(sess_bad_snap, nested_tx)
    _after_transaction_end(sess_bad_snap, nested_tx)

    sess_ended_bad = MagicMock()
    sess_ended_bad.info = {
        "_rls_savepoint_snapshots": {id(nested_tx): (True, object(), 1)},
        "_rls_ended_sp_snaps": "not-a-dict",
    }
    _after_transaction_end(sess_ended_bad, nested_tx)

    sess_no_snap = MagicMock()
    sess_no_snap.info = {"_rls_ended_sp_snaps": "not-a-dict"}
    _after_soft_rollback(sess_no_snap, nested_tx)

    sess_missing_ended = MagicMock()
    sess_missing_ended.info = {"_rls_ended_sp_snaps": {}}
    _after_soft_rollback(sess_missing_ended, nested_tx)

    sess_same_epoch = MagicMock()
    sess_same_epoch.info = {
        "_rls_savepoint_snapshots": {id(nested_tx): (True, object(), 7)},
        "rls_bound": True,
        "rls_tx_epoch": 7,
    }
    _after_soft_rollback(sess_same_epoch, nested_tx)
    assert sess_same_epoch.info["rls_tx_epoch"] == 7

    sess_empty_dict = MagicMock()
    sess_empty_dict.info = {"_rls_savepoint_snapshots": {}}
    _after_transaction_end(sess_empty_dict, nested_tx)

    # Top-level rollback (parent=None) is a no-op and factory.engine returns bound engine
    top_tx = MagicMock()
    top_tx.parent = None
    _after_soft_rollback(sess_empty_dict, top_tx)
    assert factory.engine is mock_engine


async def _run_managed_session_raising(
    factory: RLSSessionFactory,
    ctx: object,
    message: str,
) -> None:
    async with factory.session(ctx):  # type: ignore[arg-type]
        raise RuntimeError(message)


@pytest.mark.asyncio
async def test_rls_managed_session_rollback_and_unbound_guards() -> None:
    """Cover managed session unbound-begin rejection, exception rollback, and commit paths."""
    from unittest.mock import patch  # noqa: PLC0415

    from database.rls.context import RLSContext  # noqa: PLC0415

    ctx = RLSContext(
        principal_id=uuid.uuid4(),
        workspace_id=uuid.uuid4(),
        token_scopes=("session",),
        aal_level=2,
    )
    captured_cb: list[object] = []

    def _capture_listen(_target: object, _name: str, fn: object) -> None:
        captured_cb.append(fn)

    fake_sess = AsyncMock()
    fake_sess.sync_session = MagicMock()
    fake_sess.info = {}
    fake_sess.in_transaction = MagicMock(return_value=True)
    fake_factory = RLSSessionFactory(MagicMock())
    fake_factory._sessionmaker = MagicMock(return_value=fake_sess)  # noqa: SLF001

    with (
        patch("sqlalchemy.event.listen", side_effect=_capture_listen),
        patch("sqlalchemy.event.remove"),
    ):
        with pytest.raises(UnboundRLSSessionError):
            async with fake_factory.session(ctx):
                pass
        assert len(captured_cb) == 1
        cb = captured_cb[0]
        assert callable(cb)
        cb(fake_sess.sync_session, MagicMock(), None)

        fake_sess.info["rls_bound"] = True
        with pytest.raises(RuntimeError, match="boom"):
            await _run_managed_session_raising(fake_factory, ctx, "boom")
        fake_sess.rollback.assert_awaited()

        fake_sess.info["rls_bound"] = True
        fake_sess.in_transaction = MagicMock(return_value=False)
        with pytest.raises(RuntimeError, match="boom2"):
            await _run_managed_session_raising(fake_factory, ctx, "boom2")
        fake_sess.info["rls_bound"] = True
        async with fake_factory.session(ctx):
            pass
