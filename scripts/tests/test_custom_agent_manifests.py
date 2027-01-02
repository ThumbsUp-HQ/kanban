"""Tests for Antigravity custom agent manifests and read-only sandbox invariants."""

from pathlib import Path
from typing import Any

import pytest
import yaml

REPO_ROOT = Path(__file__).resolve().parents[2]
AGENTS_DIR = REPO_ROOT / ".agents" / "agents"
EXPECTED_AGENT_NAMES = (
    "api-tester",
    "backend-architect",
    "reality-checker",
    "security-engineer",
    "ui-designer",
    "ux-architect",
)
VALID_READ_ONLY_TOOLS = frozenset({"read_file", "send_message", "list_resources", "read_resource"})
FORBIDDEN_WRITE_OR_SHELL_TOOLS = frozenset(
    {
        "write_file",
        "edit_file",
        "run_command",
        "run_shell_command",
        "replace_file_content",
        "multi_replace_file_content",
    }
)
INVALID_TOOL_IDENTIFIERS = frozenset({"call_mcp_tool"})
RETIRED_OR_DISALLOWED_MODELS = frozenset(
    {
        "flash",
        "flash_lite",
        "flash_3_8",
        "gemini-3.8-flash",
        "gemini-4-argon-low",
        "argon",
        "hydrogen",
        "gemini-4-hydrogen-low",
        "gemini-4-hydrogen-medium",
        "gemini-4-hydrogen-high",
    }
)
FORBIDDEN_UNICODE_DASHES = ("\u2014", "\u2013")


class ManifestValidationError(ValueError):
    """Raised when an Antigravity custom agent manifest violates sandbox policy."""


def parse_frontmatter(markdown_text: str) -> dict[str, Any]:
    """Extract and parse YAML frontmatter from a Markdown agent manifest."""
    lines = markdown_text.splitlines()
    if not lines or lines[0].strip() != "---":
        msg = "Missing opening YAML frontmatter delimiter"
        raise ManifestValidationError(msg)

    end_idx: int | None = None
    for idx in range(1, len(lines)):
        if lines[idx].strip() == "---":
            end_idx = idx
            break
    if end_idx is None:
        msg = "Missing closing YAML frontmatter delimiter"
        raise ManifestValidationError(msg)

    raw_yaml = "\n".join(lines[1:end_idx])
    parsed = yaml.safe_load(raw_yaml)
    if not isinstance(parsed, dict):
        msg = "Frontmatter must parse to a YAML mapping"
        raise ManifestValidationError(msg)
    return parsed


def _validate_identity_and_sandbox(meta: dict[str, Any], expected_name: str | None) -> None:
    name = meta.get("name")
    if not isinstance(name, str) or not name.strip():
        msg = "Agent manifest must define a non-empty string 'name'"
        raise ManifestValidationError(msg)
    if expected_name is not None and name != expected_name:
        msg = f"Agent name {name!r} does not match expected {expected_name!r}"
        raise ManifestValidationError(msg)

    description = meta.get("description")
    if not isinstance(description, str) or not description.strip():
        msg = "Agent manifest must define a non-empty string 'description'"
        raise ManifestValidationError(msg)

    if meta.get("subagent") is not True:
        msg = "Agent manifest must set 'subagent: true'"
        raise ManifestValidationError(msg)
    if meta.get("mainAgent") is not False:
        msg = "Agent manifest must set 'mainAgent: false'"
        raise ManifestValidationError(msg)
    if meta.get("commandExecutionPolicy") != "off":
        msg = 'Agent manifest must set commandExecutionPolicy to "off"'
        raise ManifestValidationError(msg)


def _validate_model(meta: dict[str, Any]) -> None:
    model = meta.get("model")
    if not isinstance(model, str) or not model.strip():
        msg = "Agent manifest must define 'model'"
        raise ManifestValidationError(msg)
    lowered = model.lower()
    if (
        lowered in RETIRED_OR_DISALLOWED_MODELS
        or "flash_3_8" in lowered
        or "argon" in lowered
        or "hydrogen" in lowered
    ):
        msg = f"Agent manifest uses retired or disallowed model {model!r}"
        raise ManifestValidationError(msg)
    if model != "inherit":
        msg = f"Agent manifest must use 'model: inherit', got {model!r}"
        raise ManifestValidationError(msg)


def _validate_tools(meta: dict[str, Any]) -> None:
    tools = meta.get("tools")
    if not isinstance(tools, list) or not tools:
        msg = "Agent manifest must define a non-empty 'tools' list"
        raise ManifestValidationError(msg)

    for tool in tools:
        if not isinstance(tool, str):
            msg = f"Tool entry must be a string, got {tool!r}"
            raise ManifestValidationError(msg)
        if tool in INVALID_TOOL_IDENTIFIERS:
            msg = f"Invalid Antigravity tool identifier {tool!r}"
            raise ManifestValidationError(msg)
        if tool in FORBIDDEN_WRITE_OR_SHELL_TOOLS:
            msg = f"Forbidden write/shell tool {tool!r} in read-only agent"
            raise ManifestValidationError(msg)
        if tool not in VALID_READ_ONLY_TOOLS:
            msg = f"Unexpected tool {tool!r} in read-only agent"
            raise ManifestValidationError(msg)


def validate_read_only_agent_manifest(
    markdown_text: str,
    expected_name: str | None = None,
) -> dict[str, Any]:
    """Validate that a custom agent manifest enforces Antigravity's read-only sandbox."""
    meta = parse_frontmatter(markdown_text)
    _validate_identity_and_sandbox(meta, expected_name)
    _validate_model(meta)
    _validate_tools(meta)
    return meta


def _make_manifest(
    *,
    subagent: str = "true",
    model: str = "inherit",
    policy: str = '"off"',
    tools: tuple[str, ...] = ("read_file",),
) -> str:
    tools_yaml = "\n".join(f"  - {t}" for t in tools)
    return (
        f"---\n"
        f"name: bad\n"
        f"description: synthetic test fixture\n"
        f"subagent: {subagent}\n"
        f"mainAgent: false\n"
        f"model: {model}\n"
        f"commandExecutionPolicy: {policy}\n"
        f"tools:\n{tools_yaml}\n"
        f"---\n"
    )


@pytest.mark.parametrize("agent_name", EXPECTED_AGENT_NAMES)
def test_custom_agent_manifest_is_valid_and_read_only(agent_name: str) -> None:
    """Verify each .agents/agents/*.md and <name>/agent.md manifest enforces read-only sandbox."""
    manifest_path = AGENTS_DIR / f"{agent_name}.md"
    assert manifest_path.is_file(), f"Missing manifest: {manifest_path}"
    content = manifest_path.read_text(encoding="utf-8")
    meta = validate_read_only_agent_manifest(content, expected_name=agent_name)
    assert meta["tools"] == ["read_file", "send_message"]

    nested_path = AGENTS_DIR / agent_name / "agent.md"
    assert nested_path.is_file(), f"Missing Antigravity discovery manifest: {nested_path}"
    nested_content = nested_path.read_text(encoding="utf-8")
    assert nested_content == content, f"{nested_path} must match {manifest_path}"
    nested_meta = validate_read_only_agent_manifest(nested_content, expected_name=agent_name)
    assert nested_meta == meta


def test_every_flat_agent_manifest_has_nested_discovery_entrypoint() -> None:
    """Verify every .agents/agents/*.md has a matching .agents/agents/<name>/agent.md."""
    flat_names = sorted(p.stem for p in AGENTS_DIR.glob("*.md"))
    assert flat_names == sorted(EXPECTED_AGENT_NAMES)
    for name in flat_names:
        nested_path = AGENTS_DIR / name / "agent.md"
        assert nested_path.is_file(), f"Missing Antigravity discovery manifest: {nested_path}"


def test_reference_reality_checker_manifest_matches_sandbox_contract() -> None:
    """Verify kanban-agent-manager/references/reality-checker.md matches the read-only contract."""
    ref_path = (
        REPO_ROOT
        / ".agents"
        / "skills"
        / "kanban-agent-manager"
        / "references"
        / "reality-checker.md"
    )
    assert ref_path.is_file()
    meta = validate_read_only_agent_manifest(
        ref_path.read_text(encoding="utf-8"),
        expected_name="reality-checker",
    )
    assert meta["tools"] == ["read_file", "send_message"]


@pytest.mark.parametrize(
    ("bad_manifest", "expected_error"),
    [
        (
            _make_manifest(tools=("read_file", "call_mcp_tool")),
            "Invalid Antigravity tool identifier 'call_mcp_tool'",
        ),
        (
            _make_manifest(tools=("read_file", "write_file")),
            "Forbidden write/shell tool 'write_file'",
        ),
        (
            _make_manifest(tools=("read_file", "run_command")),
            "Forbidden write/shell tool 'run_command'",
        ),
        (
            _make_manifest(policy='"on"'),
            "commandExecutionPolicy",
        ),
        (
            _make_manifest(model="flash"),
            "retired or disallowed model",
        ),
        (
            _make_manifest(model="gemini-3.8-flash"),
            "retired or disallowed model",
        ),
        (
            _make_manifest(model="gemini-4-argon-low"),
            "retired or disallowed model",
        ),
        (
            _make_manifest(model="gemini-4-hydrogen-low"),
            "retired or disallowed model",
        ),
        (
            _make_manifest(model="gemini-4-hydrogen-medium"),
            "retired or disallowed model",
        ),
        (
            _make_manifest(model="gemini-4-hydrogen-high"),
            "retired or disallowed model",
        ),
        (
            _make_manifest(model="hydrogen"),
            "retired or disallowed model",
        ),
        (
            _make_manifest(subagent="false"),
            "subagent: true",
        ),
        (
            "# No frontmatter\n",
            "Missing opening YAML frontmatter",
        ),
    ],
)
def test_negative_synthetic_manifests_rejected(bad_manifest: str, expected_error: str) -> None:
    """Verify negative synthetic manifests are rejected with clear validation errors."""
    with pytest.raises(ManifestValidationError, match=expected_error):
        validate_read_only_agent_manifest(bad_manifest, expected_name="bad")


def test_repo_instructions_have_no_stale_call_mcp_tool_or_forbidden_dashes() -> None:
    """Verify AGENTS.md, reference doc, SKILL.md, and manifests have no stale refs or dashes."""
    instruction_files = [
        REPO_ROOT / "AGENTS.md",
        REPO_ROOT / "agent" / "AGENTS.md",
        REPO_ROOT / "database" / "AGENTS.md",
        REPO_ROOT / "kanban" / "AGENTS.md",
        REPO_ROOT / "mcp" / "AGENTS.md",
        REPO_ROOT / "kanban" / "web" / "AGENTS.md",
        REPO_ROOT / "deploy" / "AGENTS.md",
        REPO_ROOT / "scripts" / "AGENTS.md",
        REPO_ROOT / "docs" / "AGENTS.md",
        REPO_ROOT / "tests" / "AGENTS.md",
        REPO_ROOT / "docs" / "AGENT_RUNTIME_REFERENCE.md",
        REPO_ROOT / ".agents" / "skills" / "kanban-agent-manager" / "SKILL.md",
        REPO_ROOT
        / ".agents"
        / "skills"
        / "kanban-agent-manager"
        / "examples"
        / "single-ticket-and-canary-swarm.md",
        REPO_ROOT
        / ".agents"
        / "skills"
        / "kanban-agent-manager"
        / "examples"
        / "fullstack-monorepo-wave.md",
        REPO_ROOT / ".agents" / "skills" / "kanban-ticket" / "SKILL.md",
        REPO_ROOT / ".agents" / "skills" / "kanban-admin" / "SKILL.md",
    ]
    manifest_files = [AGENTS_DIR / f"{name}.md" for name in EXPECTED_AGENT_NAMES]
    ref_files = [
        REPO_ROOT
        / ".agents"
        / "skills"
        / "kanban-agent-manager"
        / "references"
        / "reality-checker.md"
    ]

    for path in instruction_files + manifest_files + ref_files:
        text = path.read_text(encoding="utf-8")
        assert "call_mcp_tool" not in text, f"Stale 'call_mcp_tool' reference found in {path}"
        for dash in FORBIDDEN_UNICODE_DASHES:
            assert dash not in text, f"Forbidden unicode dash {dash!r} found in {path}"


def test_kanban_skills_use_helium_policy_and_link_examples() -> None:
    """Verify kanban skills use Gemini Helium defaults, ban Hydrogen, and link examples."""
    manager_dir = REPO_ROOT / ".agents" / "skills" / "kanban-agent-manager"
    skill_md = (manager_dir / "SKILL.md").read_text(encoding="utf-8")
    examples_dir = manager_dir / "examples"
    expected_examples = (
        "single-ticket-and-canary-swarm.md",
        "fullstack-monorepo-wave.md",
    )

    assert "gemini-helium-low" in skill_md
    assert 'Model: "Gemini Helium (Low)"' in skill_md
    for example_name in expected_examples:
        assert (examples_dir / example_name).is_file(), f"Missing example: {example_name}"
        assert f"./examples/{example_name}" in skill_md, (
            f"SKILL.md must link ./examples/{example_name}"
        )

    ticket_md = (REPO_ROOT / ".agents" / "skills" / "kanban-ticket" / "SKILL.md").read_text(
        encoding="utf-8"
    )
    assert "Gemini Helium" in ticket_md
    assert "Gemini 4 Hydrogen" not in ticket_md
    assert "gemini-4-hydrogen-" not in ticket_md

    admin_md = (REPO_ROOT / ".agents" / "skills" / "kanban-admin" / "SKILL.md").read_text(
        encoding="utf-8"
    )
    assert "gemini-helium-*" in admin_md
