# Copyright 2026 Kanban Platform Contributors
# Apache-2.0 License. See LICENSE for details.
"""Migration lifecycle and behavioral test for p6_59_webauthn_multi_origin_policy."""

import json
import urllib.parse
import uuid

import asyncpg  # type: ignore[import-untyped]  # asyncpg lacks PEP 561 py.typed marker
import pytest

from database.tests.migration_harness import MigrationHarness


async def _verify_p6_59_upgrade_and_upsert(harness: MigrationHarness) -> uuid.UUID:
    """Verify public.system_settings RLS, ownership, and admin/non-admin upsert RPCs."""
    rls_row = await harness.fetch(
        """
        SELECT c.relrowsecurity, c.relforcerowsecurity, pg_get_userbyid(c.relowner) AS owner
        FROM pg_class c
        JOIN pg_namespace n ON n.oid = c.relnamespace
        WHERE n.nspname = 'public' AND c.relname = 'system_settings'
        """
    )
    assert len(rls_row) == 1
    assert rls_row[0]["relrowsecurity"] is True
    assert rls_row[0]["relforcerowsecurity"] is True
    assert rls_row[0]["owner"] == "kb_auth_owner"

    settings_count = await harness.fetchval("SELECT COUNT(*) FROM kb_auth.system_settings_get()")
    assert settings_count == 0

    conn = await asyncpg.connect(
        user=harness.user, database=harness.db_name, host=harness.socket_dir
    )
    try:
        async with conn.transaction():
            await conn.execute("SET LOCAL ROLE kanban_app")
            with pytest.raises(asyncpg.InsufficientPrivilegeError):
                await conn.fetch("SELECT * FROM public.system_settings")
    finally:
        await conn.close()

    ws_id = uuid.uuid4()
    admin_id = uuid.uuid4()
    non_admin_id = uuid.uuid4()
    await harness.execute(
        "INSERT INTO public.workspaces (id, slug, name) VALUES ($1, $2, 'Migration Test WS')",
        ws_id,
        f"mig-ws-{ws_id.hex[:8]}",
    )
    await harness.execute(
        """
        INSERT INTO public.principals (id, workspace_id, principal_type, display_name)
        VALUES ($1, $3, 'USER', 'Server Admin'), ($2, $3, 'USER', 'Regular User')
        """,
        admin_id,
        non_admin_id,
        ws_id,
    )
    await harness.execute(
        """
        INSERT INTO public.role_bindings (id, workspace_id, principal_id, role, scope_type)
        VALUES ($1, $2, $3, 'SERVER_ADMIN', 'server')
        """,
        uuid.uuid4(),
        ws_id,
        admin_id,
    )

    conn = await asyncpg.connect(
        user=harness.user, database=harness.db_name, host=harness.socket_dir
    )
    try:
        async with conn.transaction():
            await conn.execute("SET LOCAL ROLE kanban_app")
            await conn.execute(
                "SELECT set_config('app.principal_id', $1, true)",
                str(non_admin_id),
            )
            with pytest.raises(asyncpg.InsufficientPrivilegeError):
                await conn.fetch(
                    "SELECT * FROM kb_auth.system_settings_upsert("
                    "true, true, 'allow', '[]'::jsonb, $1)",
                    non_admin_id,
                )
    finally:
        await conn.close()

    await _verify_admin_upsert_and_mfa_counts(harness, admin_id, non_admin_id)
    return non_admin_id


async def _verify_admin_upsert_and_mfa_counts(
    harness: MigrationHarness,
    admin_id: uuid.UUID,
    non_admin_id: uuid.UUID,
) -> None:
    """Verify server-admin upsert and global vs domain passkey counts in mfa_status."""
    conn = await asyncpg.connect(
        user=harness.user, database=harness.db_name, host=harness.socket_dir
    )
    try:
        async with conn.transaction():
            await conn.execute("SET LOCAL ROLE kanban_app")
            await conn.execute(
                "SELECT set_config('app.principal_id', $1, true)",
                str(admin_id),
            )
            upserted = await conn.fetchrow(
                """
                SELECT * FROM kb_auth.system_settings_upsert(
                    false,
                    true,
                    'allow',
                    '["https://kanban.adamoutler.com"]'::jsonb,
                    $1
                )
                """,
                admin_id,
            )
            assert upserted is not None
            assert upserted["enable_issue_export"] is False
            assert upserted["enable_issue_import"] is True
            assert upserted["webauthn_multi_origin_policy"] == "allow"
            raw_origins = upserted["extra_public_origins"]
            origins = json.loads(raw_origins) if isinstance(raw_origins, str) else list(raw_origins)
            assert any(
                urllib.parse.urlsplit(o).hostname == "kanban.adamoutler.com" for o in origins
            )
    finally:
        await conn.close()

    legacy_cred_id = b"legacy-cred-1-000000000000000000"
    sec_cred_id = b"sec-cred-1-000000000000000000000"
    await harness.execute(
        """
        SELECT kb_auth.webauthn_credential_create(
            $1, $2, $3, 0, NULL, ARRAY['internal']::text[], 'Legacy Key', NULL
        )
        """,
        non_admin_id,
        legacy_cred_id,
        b"pk-1-000000000000000000000000000",
    )
    await harness.execute(
        """
        SELECT kb_auth.webauthn_credential_create(
            $1, $2, $3, 0, NULL, ARRAY['internal']::text[],
            'Secondary Key', 'kanban.adamoutler.com'
        )
        """,
        non_admin_id,
        sec_cred_id,
        b"pk-2-000000000000000000000000000",
    )

    mfa_primary = await harness.fetch(
        "SELECT * FROM kb_auth.mfa_status($1, 'k.hackedyour.info', 'k.hackedyour.info')",
        non_admin_id,
    )
    assert mfa_primary[0]["webauthn_credential_count"] == 2
    assert mfa_primary[0]["domain_webauthn_credential_count"] == 1

    mfa_secondary = await harness.fetch(
        "SELECT * FROM kb_auth.mfa_status($1, 'kanban.adamoutler.com', 'k.hackedyour.info')",
        non_admin_id,
    )
    assert mfa_secondary[0]["webauthn_credential_count"] == 2
    assert mfa_secondary[0]["domain_webauthn_credential_count"] == 1


@pytest.mark.migration
async def test_p6_59_webauthn_multi_origin_policy_migration_lifecycle() -> None:
    """Verify p6_59 upgrade, RLS, RPCs, downgrade, and re-upgrade."""
    async with MigrationHarness() as harness:
        prev_rev = harness.previous_of("p6_59_webauthn_multi_origin_policy")
        assert prev_rev == "p6_58_outbox_diagnostics_stats_rpc"

        # 1. Upgrade to p6_59_webauthn_multi_origin_policy
        await harness.upgrade("p6_59_webauthn_multi_origin_policy")
        non_admin_id = await _verify_p6_59_upgrade_and_upsert(harness)

        mfa_other = await harness.fetch(
            "SELECT * FROM kb_auth.mfa_status($1, 'other.example.com', 'k.hackedyour.info')",
            non_admin_id,
        )
        assert mfa_other[0]["webauthn_credential_count"] == 2
        assert mfa_other[0]["domain_webauthn_credential_count"] == 0

        # 2. Downgrade to previous revision
        await harness.downgrade(prev_rev)

        dropped_table = await harness.fetchval("SELECT to_regclass('public.system_settings')")
        assert dropped_table is None

        # 3. Upgrade back to head
        await harness.upgrade("p6_59_webauthn_multi_origin_policy")
        restored_table = await harness.fetchval("SELECT to_regclass('public.system_settings')")
        assert restored_table is not None
