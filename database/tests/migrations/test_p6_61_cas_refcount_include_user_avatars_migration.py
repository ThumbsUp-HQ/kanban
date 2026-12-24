# Copyright 2026 Kanban Platform Contributors
# Apache-2.0 License. See LICENSE for details.
"""Migration lifecycle and avatar CAS refcount tests for p6_61."""

from __future__ import annotations

import hashlib
import uuid

import pytest

from database.tests.migration_harness import MigrationHarness


@pytest.mark.migration
async def test_p6_61_cas_refcount_include_user_avatars_migration_lifecycle() -> None:
    """Verify p6_61 upgrade -> downgrade -> upgrade cleanly reverts and preserves avatars."""
    async with MigrationHarness() as harness:
        prev_rev = harness.previous_of("p6_61_cas_refcount_include_user_avatars")
        assert prev_rev == "p6_60_attachment_owner_and_manifest_conservation"

        await harness.upgrade("p6_61_cas_refcount_include_user_avatars")

        ws_id = uuid.uuid4()
        u_id = uuid.uuid4()
        av_sha = hashlib.sha256(b"shared-user-avatar").digest()
        av_hex = av_sha.hex()
        av_key = f"sha256/{av_hex[:2]}/{av_hex[2:4]}/{av_hex}"
        free_hex = hashlib.sha256(b"unreferenced-blob").hexdigest()
        free_key = f"sha256/{free_hex[:2]}/{free_hex[2:4]}/{free_hex}"

        await harness.execute(
            "INSERT INTO public.workspaces (id, slug, name) VALUES ($1, $2, 'AV WS')",
            ws_id,
            f"av-{ws_id.hex[:6]}",
        )
        await harness.execute(
            "INSERT INTO public.principals "
            "(id, workspace_id, principal_type, status, display_name) "
            "VALUES ($1, $2, 'USER', 'ACTIVE', 'Avatar Owner')",
            u_id,
            ws_id,
        )
        await harness.execute(
            "INSERT INTO public.user_preferences "
            "(principal_id, workspace_id, avatar_storage_key, avatar_content_type, avatar_sha256) "
            "VALUES ($1, $2, $3, 'image/png', $4)",
            u_id,
            ws_id,
            av_key,
            av_sha,
        )

        # Under p6_61, avatar-referenced key is preserved and unreferenced key is returned.
        unref_up = await harness.fetchval(
            "SELECT public.app_filter_unreferenced_storage_keys($1::text[])",
            [av_key, free_key],
        )
        assert unref_up == [free_key]

        # Downgrade to p6_60 restores pre-avatar check; both keys are reported unreferenced.
        await harness.downgrade(prev_rev)
        unref_down = await harness.fetchval(
            "SELECT public.app_filter_unreferenced_storage_keys($1::text[])",
            [av_key, free_key],
        )
        assert isinstance(unref_down, list)
        assert sorted(unref_down) == sorted([av_key, free_key])

        # Re-upgrade to p6_61 restores avatar protection.
        await harness.upgrade("p6_61_cas_refcount_include_user_avatars")
        unref_reup = await harness.fetchval(
            "SELECT public.app_filter_unreferenced_storage_keys($1::text[])",
            [av_key, free_key],
        )
        assert unref_reup == [free_key]
