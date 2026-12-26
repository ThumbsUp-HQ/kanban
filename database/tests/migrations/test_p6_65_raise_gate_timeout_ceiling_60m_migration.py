# Copyright 2026 Kanban Platform Contributors
# Apache-2.0 License. See LICENSE for details.
"""Migration lifecycle test for p6_65_raise_gate_timeout_ceiling_60m."""

from __future__ import annotations

import uuid

import pytest

from database.tests.migration_harness import MigrationHarness


@pytest.mark.migration
async def test_p6_65_raise_gate_timeout_ceiling_60m_migration_lifecycle() -> None:
    """Verify p6_65 upgrade, RC 30m backfill, 60m bounds, and downgrade clamping."""
    async with MigrationHarness() as harness:
        prev_rev = harness.previous_of("p6_65_raise_gate_timeout_ceiling_60m")
        assert prev_rev == "p6_64_harden_manifest_role_bindings_rpc"

        # 0. Upgrade to prev_rev and seed legacy rows across tables
        await harness.upgrade(prev_rev)

        ws_id = uuid.uuid4()
        user_id = uuid.uuid4()
        agent_p_id = uuid.uuid4()
        proj_id = uuid.uuid4()
        agent_id = uuid.uuid4()
        dwh_id = uuid.uuid4()
        wth_id = uuid.uuid4()

        await harness.execute(
            "INSERT INTO workspaces (id, slug, name) VALUES ($1, $2, 'Mig WS')",
            ws_id,
            f"ws-{ws_id.hex[:8]}",
        )
        await harness.execute(
            "INSERT INTO principals (id, workspace_id, principal_type, display_name) "
            "VALUES ($1, $2, 'USER', 'U'), ($3, $2, 'AGENT', 'A')",
            user_id,
            ws_id,
            agent_p_id,
        )
        await harness.execute(
            "SELECT register_object('project'::object_kind, $1, NULL, 'MIGP', 'MigP', $2, $3)",
            ws_id,
            user_id,
            proj_id,
        )
        await harness.execute(
            "INSERT INTO projects (id, workspace_id, identifier, name, default_gate_timeout_ms) "
            "VALUES ($1, $2, 'MIGP', 'MigP', 600000)",
            proj_id,
            ws_id,
        )
        state_id = await harness.fetchval(
            "SELECT id FROM workflow_states WHERE project_id = $1 AND name = 'Done'",
            proj_id,
        )
        assert state_id is not None
        sentinel_prompt = "# Integration Agent Personality\nUntouched verbatim RC instructions."
        await harness.execute(
            "INSERT INTO agent_definitions ("
            "  id, workspace_id, principal_id, slug, display_name, harness_kind, "
            "  provider_kind, model_id, system_instructions_md, timeout_ms"
            ") VALUES ($1, $2, $3, 'agency-reality-checker-done-gate', 'RC', "
            "'in_app_sdk', 'gemini', 'gemini-4-hydrogen-low', $4, 60000)",
            agent_id,
            ws_id,
            agent_p_id,
            sentinel_prompt,
        )
        await harness.execute(
            "INSERT INTO default_workflow_hooks ("
            "  id, scope_kind, workspace_id, name, to_state_name, hook_kind, agent_slug, timeout_ms"
            ") VALUES ($1, 'system', NULL, 'agency-reality-checker-done-gate', 'Done', "
            "'agent_async', 'agency-reality-checker-done-gate', NULL)",
            dwh_id,
        )
        await harness.execute(
            "INSERT INTO workflow_transition_hooks ("
            "  id, workspace_id, project_id, name, to_state_id, hook_kind, sort_rank, "
            "  agent_definition_id, manifest_sha256, timeout_ms"
            ") VALUES ($1, $2, $3, 'agency-reality-checker-done-gate', $4, 'agent_interceptor', "
            "'0000000000000001', $5, $6, 600000)",
            wth_id,
            ws_id,
            proj_id,
            state_id,
            agent_id,
            b"\x01" * 32,
        )

        # 1. Upgrade to p6_65_raise_gate_timeout_ceiling_60m
        await harness.upgrade("p6_65_raise_gate_timeout_ceiling_60m")

        assert (
            await harness.fetchval(
                "SELECT timeout_ms FROM agent_definitions WHERE id = $1", agent_id
            )
            == 1_800_000
        )
        assert (
            await harness.fetchval(
                "SELECT system_instructions_md FROM agent_definitions WHERE id = $1", agent_id
            )
            == sentinel_prompt
        )
        assert (
            await harness.fetchval(
                "SELECT timeout_ms FROM default_workflow_hooks WHERE id = $1", dwh_id
            )
            == 1_800_000
        )
        assert (
            await harness.fetchval(
                "SELECT timeout_ms FROM workflow_transition_hooks WHERE id = $1", wth_id
            )
            == 1_800_000
        )

        # Exercise 3,600,000 ms across all 4 tables before downgrade clamping
        await harness.execute(
            "UPDATE projects SET default_gate_timeout_ms = 3600000 WHERE id = $1", proj_id
        )
        await harness.execute(
            "UPDATE agent_definitions SET timeout_ms = 3600000 WHERE id = $1", agent_id
        )
        await harness.execute(
            "UPDATE default_workflow_hooks SET timeout_ms = 3600000 WHERE id = $1", dwh_id
        )
        await harness.execute(
            "UPDATE workflow_transition_hooks SET timeout_ms = 3600000 WHERE id = $1", wth_id
        )

        # 2. Downgrade to previous revision -> clamps > 600000 rows to 600000 cleanly
        await harness.downgrade(prev_rev)

        assert (
            await harness.fetchval(
                "SELECT default_gate_timeout_ms FROM projects WHERE id = $1", proj_id
            )
            == 600_000
        )
        assert (
            await harness.fetchval(
                "SELECT timeout_ms FROM agent_definitions WHERE id = $1", agent_id
            )
            == 600_000
        )
        assert (
            await harness.fetchval(
                "SELECT timeout_ms FROM default_workflow_hooks WHERE id = $1", dwh_id
            )
            == 600_000
        )
        assert (
            await harness.fetchval(
                "SELECT timeout_ms FROM workflow_transition_hooks WHERE id = $1", wth_id
            )
            == 600_000
        )

        # 3. Upgrade back to head
        await harness.upgrade("p6_65_raise_gate_timeout_ceiling_60m")
        assert (
            await harness.fetchval(
                "SELECT timeout_ms FROM agent_definitions WHERE id = $1", agent_id
            )
            == 1_800_000
        )
