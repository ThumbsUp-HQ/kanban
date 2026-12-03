# Copyright 2026 Kanban Platform Contributors
# Apache-2.0 License. See LICENSE for details.
"""Automated consistency and parity tests for Feature Comparison and Core Docs (KAN-322)."""

from __future__ import annotations

import importlib
import re
from pathlib import Path
from typing import Final

from database.models.base import Base
from kanban.app import create_app

ROOT_DIR: Final[Path] = Path(__file__).resolve().parents[2]
WIKI_ROOT_DIR: Final[Path] = (
    ROOT_DIR / "thumbs-up-kanban.wiki"
    if (ROOT_DIR / "thumbs-up-kanban.wiki").is_dir()
    else Path("/home/adamoutler/kanban/thumbs-up-kanban.wiki")
)
DOCS_FC_PATH: Final[Path] = ROOT_DIR / "docs" / "FEATURE_COMPARISON.md"
WIKI_FC_PATH: Final[Path] = WIKI_ROOT_DIR / "Feature-Comparison.md"
README_PATH: Final[Path] = ROOT_DIR / "README.md"
DOCKERHUB_README_PATH: Final[Path] = ROOT_DIR / "deploy" / "dockerhub" / "README.md"
DOCS_DELTA_PATH: Final[Path] = ROOT_DIR / "docs" / "ARCHITECTURE_DELTA.md"
WIKI_DELTA_PATH: Final[Path] = WIKI_ROOT_DIR / "Architecture-Delta-and-Missing-Features.md"
WIKI_HOME_PATH: Final[Path] = WIKI_ROOT_DIR / "Home.md"
WIKI_MANIFEST_PATH: Final[Path] = (
    ROOT_DIR / "kanban" / "web" / "src" / "features" / "docs-center" / "wikiManifest.ts"
)

SHIPPED_FEATURES: Final[list[str]] = [
    "Atomic Agent Lease & Fencing",
    "Prompt-Injection Taint Gate",
    "Dedicated Agent Workpad Slot",
    "Pre-Write Secret Redaction",
    "Crypto-Shredded Audit Chain",
    "Ephemeral OIDC Agent Auth",
    "Git Worktree / PR & Sig Gate",
    "Lossless Import & Full Export",
    "Deterministic JSON/Unix CLI",
    "Native CFD, Lead & Aging WIP",
]


def test_feature_comparison_markdown_parity() -> None:
    """Verify 1:1 parity between docs/FEATURE_COMPARISON.md and wiki Feature-Comparison.md."""
    assert DOCS_FC_PATH.exists(), f"Missing {DOCS_FC_PATH}"
    docs_lines = DOCS_FC_PATH.read_text(encoding="utf-8").splitlines()
    assert docs_lines[0] == "# Feature Comparison"

    if WIKI_FC_PATH.exists():
        wiki_lines = WIKI_FC_PATH.read_text(encoding="utf-8").splitlines()
        assert wiki_lines[0] == "# [Informational] Feature Comparison Matrix (50 Features)"
        # All lines from line 2 onwards must match with 100% identical content
        assert docs_lines[1:] == wiki_lines[1:], (
            "Parity mismatch between docs and wiki Feature-Comparison"
        )
    else:
        manifest_text = WIKI_MANIFEST_PATH.read_text(encoding="utf-8")
        assert "[Informational] Feature Comparison Matrix (50 Features)" in manifest_text


def test_feature_comparison_tables_and_shipped_status() -> None:
    """Assert all 50 comparison rows in Sections 1-5 have checkmark for thumbs-up-kanban."""
    content = DOCS_FC_PATH.read_text(encoding="utf-8")

    # Extract all rows from comparison tables in Sections 1 through 5
    # Feature tables have header: | Feature | 👍kanban | Jira | ...
    table_row_re = re.compile(r"^\|\s*([^|]+?)\s*\|\s*([^|]+?)\s*\|.*\|$")

    section_feature_rows: list[tuple[str, str]] = []
    section_counts: dict[str, int] = {}
    current_section = ""
    in_section = False

    for line in content.splitlines():
        if line.startswith(("## 1. ", "## 2. ", "## 3. ", "## 4. ", "## 5. ")):
            in_section = True
            current_section = line.split(".")[0].replace("## ", "").strip()
            section_counts[current_section] = 0
            continue
        if line.startswith(("## Skeptic's FAQ", "## 6. ")):
            in_section = False
            break
        if in_section and line.startswith("|") and not line.startswith(("| Feature", "| ---")):
            cells = [c.strip() for c in line.strip("|").split("|")]
            assert len(cells) == 9, f"Expected 9 GFM columns in row: {line}"
            m = table_row_re.match(line)
            if m:
                feat_name = m.group(1).strip()
                status = m.group(2).strip()
                section_feature_rows.append((feat_name, status))
                section_counts[current_section] += 1

    assert len(section_feature_rows) == 50, (
        f"Expected 50 feature rows, got {len(section_feature_rows)}"
    )
    assert section_counts == {"1": 10, "2": 9, "3": 13, "4": 8, "5": 10}, (
        f"Unexpected section row counts: {section_counts}"
    )

    feature_names = [feat for feat, _ in section_feature_rows]
    assert "Active Directory / LDAP" in feature_names
    assert "OIDC" in feature_names
    assert "/llms.txt & Skills Discovery" in feature_names
    assert "Issue Tracker" in feature_names
    assert "Kanban Board" in feature_names
    assert "Synaptic Hybrid Vector Search" in feature_names
    assert "Inline Editor AI Autocomplete" in feature_names
    assert "Cursor Sparkle FIM" not in feature_names
    assert "Multi-Card OIDC & LDAPS" not in feature_names
    assert "Core Kanban & Issues" not in feature_names
    assert "## Skeptic's FAQ & Methodology Notes" in content

    for feat_name, status in section_feature_rows:
        assert status == "✅", f"Feature '{feat_name}' has status '{status}', expected '✅'"


def test_shipped_tickets_documented() -> None:
    """Assert all shipped capabilities are documented cleanly in FEATURE_COMPARISON and README."""
    fc_text = DOCS_FC_PATH.read_text(encoding="utf-8")
    readme_text = README_PATH.read_text(encoding="utf-8")
    combined = fc_text + "\n" + readme_text

    for feature in SHIPPED_FEATURES:
        assert feature in combined, (
            f"Feature {feature} is not documented in FEATURE_COMPARISON or README"
        )
    assert not re.findall(r"\bKAN-\d+\b", fc_text)


def test_mcp_tool_counts_and_architecture_delta_parity() -> None:
    """Assert exact MCP tool counts and verify ARCHITECTURE_DELTA reports live metrics."""
    agent_mod = importlib.import_module("mcp.surfaces.agent")
    docs_mod = importlib.import_module("mcp.surfaces.docs")
    admin_mod = importlib.import_module("mcp.surfaces.admin")

    agent_reg = agent_mod.create_agent_registry()
    docs_reg = docs_mod.build_docs_registry()
    admin_reg = admin_mod.build_admin_registry()

    agent_count = len(agent_reg.list_specs())
    docs_count = len(docs_reg.list_specs())
    admin_count = len(admin_reg.list_specs())
    total_tools = agent_count + docs_count + admin_count

    assert agent_count == 10  # 9 core + update_workpad (KAN-71)
    assert docs_count == 3  # search, create, update
    assert admin_count == 12  # 12 admin governance tools
    assert total_tools == 25  # 24 standard + 1 workpad

    for delta_path in [p for p in (DOCS_DELTA_PATH, WIKI_DELTA_PATH) if p.exists()]:
        text = delta_path.read_text(encoding="utf-8")
        # Ensure delta docs do not claim hybrid search is unexecuted or locked to lexical
        assert 'locking executed_mode="lexical"' not in text
        assert "24-25" in text or "24" in text


def test_codebase_metrics_parity() -> None:
    """Assert ORM model, migration, and OpenAPI counts in README match live codebase."""
    # Live ORM models
    orm_count = len(Base.metadata.tables)
    assert orm_count == 97, f"Expected 97 Base.metadata.tables, got {orm_count}"

    # Live migrations
    sql_up_files = list((ROOT_DIR / "database" / "migrations" / "sql").glob("*.up.sql"))
    versions_dir = ROOT_DIR / "database" / "migrations" / "versions"
    alembic_files = [f for f in versions_dir.glob("*.py") if not f.name.endswith("__init__.py")]
    assert len(sql_up_files) >= 96, f"Expected >=96 SQL up files, got {len(sql_up_files)}"
    assert len(alembic_files) == len(sql_up_files), (
        f"Expected {len(sql_up_files)} Alembic versions, got {len(alembic_files)}"
    )

    # Live OpenAPI schema
    app = create_app()
    openapi = app.openapi()
    paths_count = len(openapi.get("paths", {}))
    http_verbs = {"get", "post", "put", "delete", "patch", "options", "head"}
    ops_count = sum(
        len([m for m in methods if m.lower() in http_verbs])
        for methods in openapi.get("paths", {}).values()
    )
    schemas_count = len(openapi.get("components", {}).get("schemas", {}))

    assert paths_count == 309
    assert ops_count == 414
    assert schemas_count == 415

    readme_text = README_PATH.read_text(encoding="utf-8")
    assert "97 SQLAlchemy 2.0 models" in readme_text
    assert "97 Alembic single-head migrations" in readme_text
    assert "309" in readme_text
    assert "414" in readme_text
    assert "415" in readme_text


def test_wiki_manifest_synchronization() -> None:
    """Assert wikiManifest.ts contains synchronized feature comparison content."""
    assert WIKI_MANIFEST_PATH.exists()
    manifest_text = WIKI_MANIFEST_PATH.read_text(encoding="utf-8")
    assert "Feature Comparison Matrix" in manifest_text
    assert "Atomic Agent Lease & Fencing" in manifest_text
    assert "Inline Editor AI Autocomplete" in manifest_text
    assert "Skeptic's FAQ & Methodology Notes" in manifest_text


def test_privacy_pledge_callout_present() -> None:
    """Assert verbatim zero-telemetry Privacy & Data Collection callout in both READMEs."""
    verbatim_pledge = "We request your permission to collect the following data: nothing."
    for path in (README_PATH, DOCKERHUB_README_PATH):
        assert path.exists(), f"Missing {path}"
        text = path.read_text(encoding="utf-8")
        assert verbatim_pledge in text, f"Missing verbatim privacy pledge in {path}"
        assert "connect-src 'self' wss:" in text, f"Missing CSP connect-src explanation in {path}"


def test_no_unicode_dashes() -> None:
    """Assert zero Unicode em-dashes (U+2014) or en-dashes (U+2013) across audited files."""
    files_to_check = [
        DOCS_FC_PATH,
        WIKI_FC_PATH,
        README_PATH,
        DOCS_DELTA_PATH,
        WIKI_DELTA_PATH,
        WIKI_HOME_PATH,
    ]
    for path in files_to_check:
        if path.exists():
            text = path.read_text(encoding="utf-8")
            assert "\u2014" not in text, f"Em-dash found in {path}"
            assert "\u2013" not in text, f"En-dash found in {path}"
