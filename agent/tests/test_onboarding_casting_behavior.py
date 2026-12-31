# Copyright 2026 Kanban Platform Contributors
# Apache-2.0 License. See LICENSE for details.
"""Behavioral onboarding casting tests using FixtureLLMProvider (KAN-895)."""

from __future__ import annotations

import asyncio
import re
import shutil
from typing import TYPE_CHECKING, Literal

from pydantic import BaseModel, ConfigDict

from agent.providers.base import StructuredRequest
from agent.testing.fixtures import (
    Cassette,
    CassetteMatcher,
    CassetteToolCall,
    CassetteToolInvocation,
    FixtureLLMProvider,
)
from kanban.agents.reality_checker_persona import CANONICAL_REALITY_CHECKER_SUBAGENT_MD
from kanban.ops.llms_txt import (
    MAX_LEVEL_1_LLMS_TXT_BYTES,
    RECONFIGURE_HANDOFF_NOTICE,
    OnboardingCastConfig,
    get_llms_setup_stage_content,
    get_llms_skills_catalog,
    get_llms_txt_content,
    get_skill_assets,
)
from kanban.security.keys import KeyMaterial

if TYPE_CHECKING:
    from pathlib import Path


_WORKFLOW_BLOCK_RE = re.compile(
    r"\n*<!-- BEGIN THUMBS-UP-KANBAN WORKFLOW -->[\s\S]*?<!-- END THUMBS-UP-KANBAN WORKFLOW -->\n*",
    re.MULTILINE,
)


class _OnboardingExecutionPlan(BaseModel):
    """Structured plan emitted by FixtureLLMProvider from live /llms.txt instructions."""

    model_config = ConfigDict(extra="forbid")

    mode: Literal["mcp_only", "lean_exec", "plan_exec", "factory"]
    installed_skills: list[str]
    closing_gates_enabled: bool
    prune_kanban_skills: bool
    prune_workflow_block: bool


def _assert_contained_non_symlink(path: Path, root_resolved: Path, label: str) -> Path:
    """Assert path is not a symlink and resolves strictly inside root_resolved."""
    if path.is_symlink():
        msg = f"Refusing dial-down operation through symlinked {label}"
        raise RuntimeError(msg)
    resolved = path.resolve()
    if not resolved.is_relative_to(root_resolved):
        msg = f"Refusing dial-down operation outside repository root: {label}"
        raise RuntimeError(msg)
    return resolved


def _apply_idempotent_dial_down_to_level_1(repo_root: Path) -> None:
    """Apply Level 1 dial-down safely, refusing symlinks and paths outside repo_root."""
    root_resolved = repo_root.resolve()
    agents_dir = repo_root / ".agents"
    skills_dir = agents_dir / "skills"
    _assert_contained_non_symlink(agents_dir, root_resolved, ".agents")
    _assert_contained_non_symlink(skills_dir, root_resolved, ".agents/skills")
    if skills_dir.is_dir():
        for child in sorted(skills_dir.iterdir()):
            if child.name.startswith("kanban-"):
                _assert_contained_non_symlink(child, root_resolved, child.name)
                if child.is_dir():
                    shutil.rmtree(child)

    agents_md = repo_root / "AGENTS.md"
    _assert_contained_non_symlink(agents_md, root_resolved, "AGENTS.md")
    if agents_md.is_file():
        original = agents_md.read_text(encoding="utf-8")
        cleaned = _WORKFLOW_BLOCK_RE.sub("\n", original).strip()
        agents_md.write_text((cleaned + "\n") if cleaned else "", encoding="utf-8")


def test_fixture_llm_level_1_mcp_only_behavior() -> None:
    """Verify FixtureLLMProvider follows Level 1 MCP-only /llms.txt with 0 skills & 0 gates."""

    async def _run() -> None:
        cfg = OnboardingCastConfig(level="level_1_manual")
        llms_txt = get_llms_txt_content(cfg)
        stage_3 = get_llms_setup_stage_content("stage-3-skills", cfg)
        km = KeyMaterial(
            master_kek=b"\x11" * 32,
            auth_pepper=b"\x22" * 32,
            session_hmac_key=b"\x33" * 32,
            master_kek_kid="kek-behav-1",
        )
        catalog = get_llms_skills_catalog(key_material=km, cast_config=cfg)

        assert len(llms_txt.encode("utf-8")) <= MAX_LEVEL_1_LLMS_TXT_BYTES
        assert catalog.skills == []
        assert RECONFIGURE_HANDOFF_NOTICE in llms_txt
        assert "Skip Repo-Local Skills" in stage_3

        cas = Cassette(
            cassette_version=1,
            matcher=CassetteMatcher(
                model="fixture-hydrogen",
                prompt_contains=[
                    "Level 1 Manual MCP-Only Map",
                    "Closing Gates: `disabled`",
                    RECONFIGURE_HANDOFF_NOTICE,
                ],
            ),
            structured_output={
                "mode": "mcp_only",
                "installed_skills": [],
                "closing_gates_enabled": False,
                "prune_kanban_skills": False,
                "prune_workflow_block": False,
            },
            tool_script=[
                CassetteToolCall(
                    call=CassetteToolInvocation(
                        tool="search_tickets", args={"project": "DEMO", "lod": "low"}
                    ),
                    returns={"items": [{"key": "DEMO-1"}]},
                ),
                CassetteToolCall(
                    call=CassetteToolInvocation(tool="read_ticket", args={"identifier": "DEMO-1"}),
                    returns={"identifier": "DEMO-1"},
                ),
                CassetteToolCall(
                    call=CassetteToolInvocation(tool="begin_work", args={"identifier": "DEMO-1"}),
                    returns={"state": "In Progress"},
                ),
                CassetteToolCall(
                    call=CassetteToolInvocation(
                        tool="transition_ticket",
                        args={"identifier": "DEMO-1", "to_state": "Done"},
                    ),
                    returns={"state": "Done"},
                ),
            ],
        )
        provider = FixtureLLMProvider(cas)
        req = StructuredRequest(
            model="fixture-hydrogen",
            prompt=f"{llms_txt}\n\n{stage_3}",
            response_model=_OnboardingExecutionPlan,
        )
        resp = await provider.generate_structured(req)
        assert resp.parsed.mode == "mcp_only"
        assert resp.parsed.installed_skills == []
        assert resp.parsed.closing_gates_enabled is False
        trace_tools = [step.tool for step in resp.tool_trace]
        assert trace_tools == ["search_tickets", "read_ticket", "begin_work", "transition_ticket"]
        assert "reality-checker" not in str(resp.tool_trace)

    asyncio.run(_run())


def test_fixture_llm_level_4_to_level_1_idempotent_dial_down(tmp_path: Path) -> None:
    """Verify dialing down Level 4 -> Level 1 prunes kanban-* skills & AGENTS.md idempotently."""
    # Seed a Level 4 repository state plus user-owned skill and custom AGENTS.md rules
    for slug in (
        "kanban-workflow-setup",
        "kanban-ticket",
        "kanban-agent-manager",
    ):
        skill_dir = tmp_path / ".agents" / "skills" / slug
        skill_dir.mkdir(parents=True, exist_ok=True)
        (skill_dir / "SKILL.md").write_text(f"# {slug}\n", encoding="utf-8")

    rc_ref = (
        tmp_path
        / ".agents"
        / "skills"
        / "kanban-agent-manager"
        / "references"
        / "reality-checker.md"
    )
    rc_ref.parent.mkdir(parents=True, exist_ok=True)
    rc_ref.write_text(CANONICAL_REALITY_CHECKER_SUBAGENT_MD, encoding="utf-8")

    custom_skill = tmp_path / ".agents" / "skills" / "custom-user-skill" / "SKILL.md"
    custom_skill.parent.mkdir(parents=True, exist_ok=True)
    custom_skill.write_text("# Keep Me\n", encoding="utf-8")

    agents_md = tmp_path / "AGENTS.md"
    agents_md.write_text(
        "# Project Workspace Rules\n\n"
        "Always keep user-authored guidance intact.\n\n"
        "<!-- BEGIN THUMBS-UP-KANBAN WORKFLOW -->\n"
        "## 👍kanban Autonomous Workflow Triggers\n"
        "- Trigger 1: kanban-ticket\n"
        "- Trigger 2: kanban-agent-manager + reality-checker\n"
        "<!-- END THUMBS-UP-KANBAN WORKFLOW -->\n",
        encoding="utf-8",
    )

    async def _run() -> None:
        cfg_l1 = OnboardingCastConfig(level="level_1_manual")
        llms_txt_l1 = get_llms_txt_content(cfg_l1)
        stage_3_l1 = get_llms_setup_stage_content("stage-3-skills", cfg_l1)

        cas = Cassette(
            cassette_version=1,
            matcher=CassetteMatcher(
                model="fixture-hydrogen",
                prompt_contains=[
                    "Dial-Down Rule (Idempotent)",
                    "Idempotent Dial-Down Cleanup",
                    "<!-- BEGIN THUMBS-UP-KANBAN WORKFLOW -->",
                ],
            ),
            structured_output={
                "mode": "mcp_only",
                "installed_skills": [],
                "closing_gates_enabled": False,
                "prune_kanban_skills": True,
                "prune_workflow_block": True,
            },
        )
        provider = FixtureLLMProvider(cas)
        resp = await provider.generate_structured(
            StructuredRequest(
                model="fixture-hydrogen",
                prompt=f"{llms_txt_l1}\n\n{stage_3_l1}",
                response_model=_OnboardingExecutionPlan,
            )
        )
        assert resp.parsed.prune_kanban_skills is True
        assert resp.parsed.prune_workflow_block is True

        _apply_idempotent_dial_down_to_level_1(tmp_path)
        assert not (tmp_path / ".agents" / "skills" / "kanban-workflow-setup").exists()
        assert not (tmp_path / ".agents" / "skills" / "kanban-ticket").exists()
        assert not (tmp_path / ".agents" / "skills" / "kanban-agent-manager").exists()
        assert custom_skill.read_text(encoding="utf-8") == "# Keep Me\n"

        cleaned_agents = agents_md.read_text(encoding="utf-8")
        assert "Always keep user-authored guidance intact." in cleaned_agents
        assert "<!-- BEGIN THUMBS-UP-KANBAN WORKFLOW -->" not in cleaned_agents
        assert "<!-- END THUMBS-UP-KANBAN WORKFLOW -->" not in cleaned_agents

        # Second pass is cleanly idempotent
        _apply_idempotent_dial_down_to_level_1(tmp_path)
        assert agents_md.read_text(encoding="utf-8") == cleaned_agents

    asyncio.run(_run())


def test_fixture_llm_level_2_and_level_3_no_planning_subagents_behavior() -> None:
    """Verify Level 2 and Level 3 planning_subagents=none omit specialist gates in prompts."""

    async def _run() -> None:
        cfg_l3 = OnboardingCastConfig(level="level_3_plan_exec", planning_subagents="none")
        assets_l3 = get_skill_assets(cfg_l3)
        assert set(assets_l3.keys()) == {"kanban-ticket", "kanban-agent-manager"}
        tkt_md = assets_l3["kanban-ticket"].content
        mgr_md = assets_l3["kanban-agent-manager"].content
        assert "ui-specialist-review.md" not in tkt_md
        assert "api-specialist-review.md" not in tkt_md
        assert "No Planning Committee" in mgr_md

        cas = Cassette(
            cassette_version=1,
            matcher=CassetteMatcher(
                model="fixture-hydrogen",
                prompt_contains=[
                    "Solo Scoping (No Planning Sub-Agents)",
                    "No Planning Committee",
                ],
            ),
            structured_output={
                "mode": "plan_exec",
                "installed_skills": ["kanban-ticket", "kanban-agent-manager"],
                "closing_gates_enabled": False,
                "prune_kanban_skills": False,
                "prune_workflow_block": False,
            },
        )
        provider = FixtureLLMProvider(cas)
        resp = await provider.generate_structured(
            StructuredRequest(
                model="fixture-hydrogen",
                prompt=f"{tkt_md}\n\n{mgr_md}",
                response_model=_OnboardingExecutionPlan,
            )
        )
        assert resp.parsed.mode == "plan_exec"
        assert resp.parsed.installed_skills == ["kanban-ticket", "kanban-agent-manager"]
        assert resp.parsed.closing_gates_enabled is False

    asyncio.run(_run())


def test_dial_down_refuses_symlinks_and_outside_targets(tmp_path: Path) -> None:
    """Negative/Security: dial-down refuses symlinked skill dirs, .agents/skills, and AGENTS.md."""
    import pytest  # noqa: PLC0415

    outside = tmp_path / "outside"
    outside.mkdir()
    sentinel = outside / "do-not-delete.txt"
    sentinel.write_text("KEEP", encoding="utf-8")

    repo_a = tmp_path / "repo_a"
    skills_a = repo_a / ".agents" / "skills"
    skills_a.mkdir(parents=True)
    (skills_a / "kanban-ticket").symlink_to(outside)
    with pytest.raises(RuntimeError, match=r"symlinked kanban-ticket"):
        _apply_idempotent_dial_down_to_level_1(repo_a)
    assert sentinel.read_text(encoding="utf-8") == "KEEP"

    repo_b = tmp_path / "repo_b"
    (repo_b / ".agents").mkdir(parents=True)
    (repo_b / ".agents" / "skills").symlink_to(outside)
    with pytest.raises(RuntimeError, match=r"symlinked \.agents/skills"):
        _apply_idempotent_dial_down_to_level_1(repo_b)
    assert sentinel.read_text(encoding="utf-8") == "KEEP"

    repo_c = tmp_path / "repo_c"
    repo_c.mkdir()
    outside_agents = outside / "AGENTS.md"
    outside_agents.write_text(
        "<!-- BEGIN THUMBS-UP-KANBAN WORKFLOW -->\nX\n<!-- END THUMBS-UP-KANBAN WORKFLOW -->\n",
        encoding="utf-8",
    )
    (repo_c / "AGENTS.md").symlink_to(outside_agents)
    with pytest.raises(RuntimeError, match=r"symlinked AGENTS\.md"):
        _apply_idempotent_dial_down_to_level_1(repo_c)
    assert "BEGIN THUMBS-UP-KANBAN WORKFLOW" in outside_agents.read_text(encoding="utf-8")
