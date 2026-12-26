# Copyright 2026 Kanban Platform Contributors
# Apache-2.0 License. See LICENSE for details.
"""Unit tests for System Health Checks and Troubleshooting guide (KAN-351 / KAN-903)."""

from __future__ import annotations

import json
import os
import re
from pathlib import Path
from typing import Any

from scripts.sync_wiki_bundle import CHAPTER_TAXONOMY

REPO_ROOT = Path(__file__).resolve().parents[2]
MANIFEST_PATH = (
    REPO_ROOT / "kanban" / "web" / "src" / "features" / "docs-center" / "wikiManifest.ts"
)
_LOCAL_WIKI = REPO_ROOT / "thumbs-up-kanban.wiki"
_DEFAULT_WIKI = (
    str(_LOCAL_WIKI) if _LOCAL_WIKI.is_dir() else "/home/adamoutler/kanban/thumbs-up-kanban.wiki"
)
WIKI_DIR = Path(os.environ.get("KANBAN_WIKI_PATH", _DEFAULT_WIKI))
CHAPTER_SLUG = "system-health-and-troubleshooting"
MARKDOWN_FILENAME = "System-Health-and-Troubleshooting.md"


def load_chapter() -> tuple[str, dict[str, Any]]:
    """Load chapter content and manifest metadata, falling back to wikiManifest.ts in CI."""
    wiki_file = WIKI_DIR / MARKDOWN_FILENAME
    content = ""
    if wiki_file.is_file():
        content = wiki_file.read_text(encoding="utf-8")

    assert MANIFEST_PATH.is_file(), f"Missing manifest at {MANIFEST_PATH}"
    manifest_text = MANIFEST_PATH.read_text(encoding="utf-8")
    m = re.search(
        r"export const WIKI_CHAPTERS: WikiChapter\[\] = (\[.*?\]);", manifest_text, re.DOTALL
    )
    assert m, "Failed to find WIKI_CHAPTERS in wikiManifest.ts"
    chapters = json.loads(m.group(1))
    meta = next((c for c in chapters if c["slug"] == CHAPTER_SLUG), None)
    assert meta, f"Chapter '{CHAPTER_SLUG}' not found in wikiManifest.ts"

    if not content:
        content = meta["content"]
    return content, meta


def test_diagnostics_guide_taxonomy() -> None:
    """Assert chapter is correctly registered in taxonomy."""
    assert CHAPTER_SLUG in CHAPTER_TAXONOMY
    tax = CHAPTER_TAXONOMY[CHAPTER_SLUG]
    assert tax["category"] == "guide"
    assert tax["track"] == "Self-Hosting, SSO & Administration"
    assert tax["subtrack"] == "Health Checks & Diagnostics"
    assert tax["audience"] == "System Administrators & SREs"


def test_diagnostics_guide_markdown_content() -> None:
    """Verify chapter title, core architecture, and operational procedures."""
    content, meta = load_chapter()

    # Title verification
    assert content.startswith("# System Health Checks, Troubleshooting, and Database Integrity")
    assert meta["title"] == "System Health Checks, Troubleshooting, and Database Integrity"
    assert meta["category"] == "guide"

    # Core architecture concepts
    assert "/admin/diagnostics" in content
    assert "/admin/link-auditor" in content
    assert "require_admin_aal2" in content
    assert "assert_admin_routes_protected" in content

    # 7 Defect Classes
    defect_classes = [
        "DANGLING_SOURCE",
        "DANGLING_TARGET",
        "SOFT_DELETED_ENDPOINT",
        "TYPE_MATRIX_VIOLATION",
        "CROSS_WORKSPACE_LEAK",
        "PERMISSION_SEVERED",
    ]
    for defect in defect_classes:
        assert defect in content, f"Missing defect class {defect} in diagnostics guide"

    # Remediation & Blast-Radius
    assert "Purge" in content
    assert "POST /api/v1/admin/object-links:purge" in content or "link-auditor/purge" in content
    assert "purged_count" in content or "audit_events" in content

    # Subsystem Probes
    assert "PostgreSQL" in content
    assert "FORCE ROW LEVEL SECURITY" in content or "FORCE RLS" in content
    assert "Wasmtime" in content


def test_diagnostics_guide_no_forbidden_dashes() -> None:
    """Assert zero Unicode em-dashes or en-dashes exist in diagnostics guide."""
    content, meta = load_chapter()
    assert "\u2014" not in content, "Forbidden em-dash found in content"
    assert "\u2013" not in content, "Forbidden en-dash found in content"
    assert "\u2014" not in meta["summary"], "Forbidden em-dash found in summary"
    assert "\u2013" not in meta["summary"], "Forbidden en-dash found in summary"


def test_diagnostics_guide_sections_and_anchors() -> None:
    """Verify table of contents sections and anchor slugs."""
    _, meta = load_chapter()
    section_ids = [s["id"] for s in meta["sections"]]
    assert "executive-summary-and-architecture-overview" in section_ids
    assert any("universal-object-graph-link-auditor" in s for s in section_ids)
    assert any("operational-runbook" in s for s in section_ids)
