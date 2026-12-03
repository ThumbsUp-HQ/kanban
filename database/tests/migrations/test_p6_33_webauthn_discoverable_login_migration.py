# Copyright 2026 Kanban Platform Contributors
# Apache-2.0 License. See LICENSE for details.
"""Migration lifecycle test for p6_33_webauthn_discoverable_login (KAN-600)."""

import secrets
import uuid

import pytest

from database.tests.migration_harness import MigrationHarness


@pytest.mark.asyncio
@pytest.mark.migration
async def test_p6_33_webauthn_discoverable_login_migration_lifecycle() -> None:
    """Verify p6_33_webauthn_discoverable_login upgrade, kb_auth functions, and downgrade."""
    async with MigrationHarness() as harness:
        prev_rev = harness.previous_of("p6_33_webauthn_discoverable_login")
        assert prev_rev == "p6_32_workspace_admin_rls_parity"

        # 1. Upgrade to p6_33_webauthn_discoverable_login
        await harness.upgrade("p6_33_webauthn_discoverable_login")

        # Verify webauthn_challenges.session_id is nullable
        nullable = await harness.fetchval(
            "SELECT is_nullable FROM information_schema.columns "
            "WHERE table_schema = 'public' "
            "  AND table_name = 'webauthn_challenges' "
            "  AND column_name = 'session_id'"
        )
        assert nullable == "YES"

        # Verify kb_auth functions exist and are SECURITY DEFINER
        funcs = await harness.fetch(
            "SELECT proname, prosecdef FROM pg_proc p "
            "JOIN pg_namespace n ON p.pronamespace = n.oid "
            "WHERE n.nspname = 'kb_auth' "
            "  AND proname LIKE 'passkey_login_%'"
        )
        assert {f["proname"] for f in funcs} == {
            "passkey_login_challenge_create",
            "passkey_login_challenge_consume",
            "passkey_login_principal_info",
        }
        assert all(f["prosecdef"] is True for f in funcs)

        # Verify single-use login challenge lifecycle
        challenge = secrets.token_bytes(32)
        chal_id = await harness.fetchval(
            "SELECT kb_auth.passkey_login_challenge_create($1, 180)",
            challenge,
        )
        assert isinstance(chal_id, uuid.UUID)
        consumed_first = await harness.fetchval(
            "SELECT kb_auth.passkey_login_challenge_consume($1)",
            challenge,
        )
        assert consumed_first is True
        consumed_second = await harness.fetchval(
            "SELECT kb_auth.passkey_login_challenge_consume($1)",
            challenge,
        )
        assert consumed_second is False

        # 2. Downgrade to previous revision
        await harness.downgrade(prev_rev)

        nullable_down = await harness.fetchval(
            "SELECT is_nullable FROM information_schema.columns "
            "WHERE table_schema = 'public' "
            "  AND table_name = 'webauthn_challenges' "
            "  AND column_name = 'session_id'"
        )
        assert nullable_down == "NO"

        funcs_down = await harness.fetch(
            "SELECT 1 FROM pg_proc p "
            "JOIN pg_namespace n ON p.pronamespace = n.oid "
            "WHERE n.nspname = 'kb_auth' "
            "  AND proname LIKE 'passkey_login_%'"
        )
        assert len(funcs_down) == 0

        # 3. Upgrade back to head
        await harness.upgrade("p6_33_webauthn_discoverable_login")
