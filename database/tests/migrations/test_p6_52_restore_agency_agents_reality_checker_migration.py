# Copyright 2026 Kanban Platform Contributors
# Apache-2.0 License. See LICENSE for details.
"""Migration lifecycle test for p6_52_restore_agency_agents_reality_checker."""

from __future__ import annotations

import uuid

import pytest

from database.tests.migration_harness import MigrationHarness


@pytest.mark.migration
async def test_p6_52_restore_agency_agents_reality_checker_migration_lifecycle() -> None:
    """Verify p6_52 upgrades stale reality-checker prompts while preserving other agents."""
    async with MigrationHarness() as harness:
        prev_rev = harness.previous_of("p6_52_restore_agency_agents_reality_checker")
        assert prev_rev == "p6_51_harden_role_bindings_server_admin_rls"

        # 1. Upgrade to p6_51 and seed a gutted reality-checker row + custom non-RC row
        await harness.upgrade(prev_rev)
        ws_id = uuid.uuid4()
        rc_p_id = uuid.uuid4()
        custom_p_id = uuid.uuid4()
        rc_agent_id = uuid.uuid4()
        custom_agent_id = uuid.uuid4()

        await harness.execute(
            "INSERT INTO workspaces (id, slug, name) VALUES ($1, $2, $3)",
            ws_id,
            f"ws-{ws_id.hex[:8]}",
            "RC Migration WS",
        )
        await harness.execute(
            "INSERT INTO principals (id, principal_type, workspace_id, display_name, status) "
            "VALUES ($1, 'AGENT', $2, 'RC Agent', 'ACTIVE'), "
            "       ($3, 'AGENT', $2, 'Custom Agent', 'ACTIVE')",
            rc_p_id,
            ws_id,
            custom_p_id,
        )
        await harness.execute(
            "INSERT INTO agent_definitions ("
            "  id, workspace_id, project_id, principal_id, slug, display_name,"
            "  harness_kind, provider_kind, model_id, system_instructions_md, timeout_ms"
            ") VALUES ("
            "  $1, $2, NULL, $3, 'reality-checker', 'Reality Checker',"
            "  'in_app_sdk', 'ollama', 'gemma4:31b', 'Gutted non-upstream summary', 60000"
            "), ("
            "  $4, $2, NULL, $5, 'triage-helper', 'Triage Helper',"
            "  'in_app_sdk', 'ollama', 'gemma4:31b', 'Custom triage instructions', 60000"
            ")",
            rc_agent_id,
            ws_id,
            rc_p_id,
            custom_agent_id,
            custom_p_id,
        )

        # 2. Upgrade to p6_52 and assert reality-checker received verbatim upstream prompt
        await harness.upgrade("p6_52_restore_agency_agents_reality_checker")
        rc_prompt = str(
            await harness.fetchval(
                "SELECT system_instructions_md FROM agent_definitions WHERE id = $1",
                rc_agent_id,
            )
        )
        assert rc_prompt.startswith("# Integration Agent Personality\n")
        assert "You are **TestingRealityChecker**" in rc_prompt
        assert 'Any claim of "zero issues found" from previous agents' in rc_prompt
        assert "## Read-Only Harness Tool & Verdict Schema Instructions" in rc_prompt

        custom_prompt = str(
            await harness.fetchval(
                "SELECT system_instructions_md FROM agent_definitions WHERE id = $1",
                custom_agent_id,
            )
        )
        assert custom_prompt == "Custom triage instructions"

        # 3. Downgrade to previous revision and upgrade back to head cleanly
        await harness.downgrade(prev_rev)
        await harness.upgrade("p6_52_restore_agency_agents_reality_checker")
