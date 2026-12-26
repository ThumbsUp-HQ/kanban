"""Workspace layout and boundary contract test suite."""

import importlib
import os
import shutil
import subprocess
import tomllib
from pathlib import Path

REPO_ROOT = Path(__file__).resolve().parent.parent

MEMBER_MODULES = ["database", "kanban", "mcp", "agent"]
MANIFEST_SUBDIRS = ["kanban/web", "deploy", "scripts", "docs", "tests"]
MEMBER_PACKAGES = {
    "kanban-database": "database",
    "kanban-core": "kanban",
    "kanban-mcp": "mcp",
    "kanban-agent": "agent",
}

REQUIRED_HEADINGS = [
    "## Responsibility",
    "## Depends On",
    "## Depended On By",
    "## Inbound Contracts",
    "## Outbound Contracts",
    "## Performance Budgets",
    "## Failure Modes",
]


def test_member_packages_importable_and_version() -> None:
    """Test Case 1: Positive check that all member packages import and export version 0.0.0."""
    for module_name in MEMBER_MODULES:
        mod = importlib.import_module(module_name)
        assert hasattr(mod, "__version__"), f"Module {module_name} missing __version__ attribute"
        assert mod.__version__ == "0.0.0", (
            f"Module {module_name} version is {mod.__version__}, expected 0.0.0"
        )


MAX_AGENTS_MD_BYTES = 24_000


def test_workspace_layout_and_manifests() -> None:
    """Test Case 2: Positive check of module files, 7 manifest headings, and symlinks."""
    for module_name in MEMBER_MODULES:
        module_dir = REPO_ROOT / module_name
        assert module_dir.is_dir(), f"Expected directory {module_dir} to exist"

        pyproject_path = module_dir / "pyproject.toml"
        assert pyproject_path.is_file(), f"Missing pyproject.toml in {module_name}"

        init_path = module_dir / "__init__.py"
        assert init_path.is_file(), f"Missing __init__.py in {module_name}"

        gemini_path = module_dir / "GEMINI.md"
        assert not gemini_path.exists(), f"Legacy {gemini_path} must not exist"
        assert not os.path.islink(gemini_path), (  # noqa: PTH114
            f"Legacy {gemini_path} symlink must not exist"
        )

        agents_path = module_dir / "AGENTS.md"
        assert agents_path.is_file(), f"Missing AGENTS.md in {module_name}"
        assert not os.path.islink(agents_path), (  # noqa: PTH114
            f"Expected {agents_path} to be a regular file, not a symlink"
        )

        agents_content = agents_path.read_text(encoding="utf-8")
        assert len(agents_content.encode("utf-8")) <= MAX_AGENTS_MD_BYTES, (
            f"{agents_path} exceeds {MAX_AGENTS_MD_BYTES} UTF-8 bytes"
        )
        for heading in REQUIRED_HEADINGS:
            assert heading in agents_content, f"Heading '{heading}' missing from {agents_path}"

        claude_link = module_dir / "CLAUDE.md"
        assert os.path.islink(claude_link), (  # noqa: PTH114
            f"Expected {claude_link} to be a symlink"
        )
        readlink_val = os.readlink(claude_link)  # noqa: PTH115
        assert readlink_val == "AGENTS.md", (
            f"Symlink {claude_link} targets {readlink_val}, expected AGENTS.md"
        )

    # Root workspace instruction files and symlinks
    root_agents = REPO_ROOT / "AGENTS.md"
    assert root_agents.is_file(), "Missing root AGENTS.md"
    assert not os.path.islink(root_agents), (  # noqa: PTH114
        "Expected root AGENTS.md to be a regular file, not a symlink"
    )
    root_agents_bytes = len(root_agents.read_text(encoding="utf-8").encode("utf-8"))
    assert root_agents_bytes <= MAX_AGENTS_MD_BYTES, (
        f"Root AGENTS.md exceeds {MAX_AGENTS_MD_BYTES} UTF-8 bytes ({root_agents_bytes})"
    )

    root_claude = REPO_ROOT / "CLAUDE.md"
    assert os.path.islink(root_claude), (  # noqa: PTH114
        f"Expected {root_claude} to be a symlink"
    )
    readlink_claude = os.readlink(root_claude)  # noqa: PTH115
    assert readlink_claude == "AGENTS.md", (
        f"Symlink {root_claude} targets {readlink_claude}, expected AGENTS.md"
    )

    root_gemini = REPO_ROOT / "GEMINI.md"
    assert not root_gemini.exists(), f"Legacy {root_gemini} must not exist"
    assert not os.path.islink(root_gemini), (  # noqa: PTH114
        f"Legacy {root_gemini} symlink must not exist"
    )

    agent_ref_doc = REPO_ROOT / "docs" / "AGENT_RUNTIME_REFERENCE.md"
    assert agent_ref_doc.is_file(), "Missing docs/AGENT_RUNTIME_REFERENCE.md"

    for subdir in MANIFEST_SUBDIRS:
        sub_dir = REPO_ROOT / subdir
        assert sub_dir.is_dir(), f"Expected directory {sub_dir} to exist"

        gemini_path = sub_dir / "GEMINI.md"
        assert not gemini_path.exists(), f"Legacy {gemini_path} must not exist"
        assert not os.path.islink(gemini_path), (  # noqa: PTH114
            f"Legacy {gemini_path} symlink must not exist"
        )

        agents_path = sub_dir / "AGENTS.md"
        assert agents_path.is_file(), f"Missing AGENTS.md in {subdir}"
        assert not os.path.islink(agents_path), (  # noqa: PTH114
            f"Expected {agents_path} to be a regular file, not a symlink"
        )

        agents_content = agents_path.read_text(encoding="utf-8")
        assert len(agents_content.encode("utf-8")) <= MAX_AGENTS_MD_BYTES, (
            f"{agents_path} exceeds {MAX_AGENTS_MD_BYTES} UTF-8 bytes"
        )
        for heading in REQUIRED_HEADINGS:
            assert heading in agents_content, f"Heading '{heading}' missing from {agents_path}"

        claude_link = sub_dir / "CLAUDE.md"
        assert os.path.islink(claude_link), (  # noqa: PTH114
            f"Expected {claude_link} to be a symlink"
        )
        readlink_val = os.readlink(claude_link)  # noqa: PTH115
        assert readlink_val == "AGENTS.md", (
            f"Symlink {claude_link} targets {readlink_val}, expected AGENTS.md"
        )


def test_import_linter_negative_contract_violation(tmp_path: Path) -> None:
    """Test Case 3: Negative/security test asserting reverse imports fail lint-imports."""
    # Create throwaway package tree where database imports kanban
    db_pkg = tmp_path / "database"
    db_pkg.mkdir()
    (db_pkg / "__init__.py").write_text("import kanban\n", encoding="utf-8")

    kb_pkg = tmp_path / "kanban"
    kb_pkg.mkdir()
    (kb_pkg / "__init__.py").write_text('__version__ = "0.0.0"\n', encoding="utf-8")

    cfg_file = tmp_path / "importlinter.ini"
    cfg_file.write_text(
        """[importlinter]
root_packages =
    database
    kanban

[importlinter:contract:1]
name = Forbidden reverse dependency database -> kanban
type = layers
layers =
    kanban
    database
""",
        encoding="utf-8",
    )

    env = os.environ.copy()
    env["PYTHONPATH"] = str(tmp_path)

    lint_bin = shutil.which("lint-imports") or "lint-imports"
    result = subprocess.run(
        [lint_bin, "--config", str(cfg_file)],
        cwd=str(tmp_path),
        env=env,
        capture_output=True,
        text=True,
        shell=False,
        check=False,
    )

    assert result.returncode != 0, (
        f"Expected non-zero exit code on reverse import violation, got {result.returncode}"
    )
    has_broken = (
        "BROKEN" in result.stdout
        or "broken" in result.stdout
        or "is not allowed to import" in result.stdout
    )
    assert has_broken


def test_uv_lock_workspace_sources_and_python_version() -> None:
    """Test Case 4: Boundary test asserting workspace sources and requires-python >=3.12,<3.13."""
    lock_path = REPO_ROOT / "uv.lock"
    assert lock_path.is_file(), "uv.lock does not exist"

    lock_data = tomllib.loads(lock_path.read_text(encoding="utf-8"))
    packages = lock_data.get("package", [])

    for pkg in packages:
        name = pkg.get("name")
        if name in MEMBER_PACKAGES:
            source = pkg.get("source", {})
            is_workspace = (
                source.get("workspace") is True
                or "editable" in source
                or source.get("editable") == MEMBER_PACKAGES[name]
            )
            assert is_workspace, f"Package {name} has non-workspace source: {source}"

    root_pyproject_path = REPO_ROOT / "pyproject.toml"
    assert root_pyproject_path.is_file(), "Root pyproject.toml does not exist"

    pyproject_data = tomllib.loads(root_pyproject_path.read_text(encoding="utf-8"))
    requires_python = pyproject_data.get("project", {}).get("requires-python")
    expected_python = ">=3.12,<3.13"
    assert requires_python == expected_python, (
        f"Expected requires-python to be '{expected_python}', got {requires_python}"
    )


def test_license_and_notice_exist() -> None:
    """Test Case 5: Boundary test asserting LICENSE header contains Apache License."""
    license_path = REPO_ROOT / "LICENSE"
    assert license_path.is_file(), "LICENSE file does not exist"

    lines = [
        line.strip()
        for line in license_path.read_text(encoding="utf-8").splitlines()
        if line.strip()
    ]
    assert lines, "LICENSE file is empty"
    assert "Apache License" in lines[0], (
        f"Expected 'Apache License' in first non-empty line, got {lines[0]}"
    )

    notice_path = REPO_ROOT / "NOTICE"
    assert notice_path.is_file(), "NOTICE file does not exist"
    notice_text = notice_path.read_text(encoding="utf-8").strip()
    assert len(notice_text) > 0, "NOTICE file is empty"
    assert "Kanban Platform" in notice_text, "NOTICE missing Kanban Platform attribution"
