# Copyright 2026 Kanban Platform Contributors
# Apache-2.0 License. See LICENSE for details.
"""Unit tests for Getting Started and Unified Import Guide (KAN-352 / KAN-900)."""

from __future__ import annotations

import json
import os
import re
from pathlib import Path
from typing import Any

from scripts.check_docs_taxonomy import extract_renderer_anchors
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

CHAPTER_SLUG = "importing-from-jira-linear-github-and-plane"
MARKDOWN_FILENAME = "Importing-from-Jira-Linear-GitHub-and-Plane.md"
GETTING_STARTED_SLUG = "getting-started"
GETTING_STARTED_FILENAME = "Getting-Started.md"


def load_chapter(
    filename: str = MARKDOWN_FILENAME,
    slug: str = CHAPTER_SLUG,
) -> tuple[str, dict[str, Any]]:
    """Load chapter content and manifest metadata when bundled, falling back cleanly."""
    wiki_file = WIKI_DIR / filename
    content = ""
    if wiki_file.is_file():
        content = wiki_file.read_text(encoding="utf-8")

    meta: dict[str, Any] = {}
    if MANIFEST_PATH.is_file():
        manifest_text = MANIFEST_PATH.read_text(encoding="utf-8")
        m = re.search(
            r"export const WIKI_CHAPTERS: WikiChapter\[\] = (\[.*?\]);",
            manifest_text,
            re.DOTALL,
        )
        if m:
            chapters = json.loads(m.group(1))
            meta = next((c for c in chapters if c["slug"] == slug), {})

    if not content and meta:
        content = meta.get("content", "")
    assert content, f"Failed to load chapter content for {filename} / {slug}"
    return content, meta


def test_migration_guide_taxonomy() -> None:
    """Assert unified import and getting-started chapters work with taxonomy when registered."""
    if CHAPTER_SLUG in CHAPTER_TAXONOMY:
        tax = CHAPTER_TAXONOMY[CHAPTER_SLUG]
        assert tax["category"] == "guide"
    if GETTING_STARTED_SLUG in CHAPTER_TAXONOMY:
        gs_tax = CHAPTER_TAXONOMY[GETTING_STARTED_SLUG]
        assert gs_tax["category"] == "guide"


def test_migration_guide_markdown_content() -> None:
    """Verify unified import title, 4-source importers, alias routing, and endpoints."""
    content, meta = load_chapter()

    expected_title = "Importing from Jira, Linear, GitHub Issues, and Plane"
    assert content.startswith(f"# {expected_title}")
    if meta:
        assert meta["title"] == expected_title
        assert meta["category"] == "guide"

    assert "Jira" in content
    assert "GitHub" in content
    assert "Linear" in content
    assert "Plane" in content
    assert "Atlassian Document Format" in content or "ADF" in content
    assert "gh issue list" in content

    assert "IssueKeyAlias" in content
    assert "issue_key_aliases" in content
    assert "HTTP 308" in content

    assert "/api/v1/admin/imports/plane" in content
    assert "/api/v1/admin/imports/jira" in content
    assert "/api/v1/admin/imports/github" in content
    assert "/api/v1/admin/imports/linear" in content


def test_getting_started_markdown_content() -> None:
    """Verify Getting Started guide covers Docker, /setup?token=, TOTP tip, and MCP."""
    content, meta = load_chapter(GETTING_STARTED_FILENAME, GETTING_STARTED_SLUG)

    expected_title = "Getting Started with 👍kanban"
    assert content.startswith(f"# {expected_title}")
    if meta:
        assert meta["title"] == expected_title
        assert meta["category"] == "guide"

    assert "/setup?token=" in content
    assert "Authenticator App (TOTP)" in content
    assert "/llms.txt" in content
    assert "compose.yaml" in content
    assert "\u2014" not in content
    assert "\u2013" not in content


def test_migration_guide_no_forbidden_dashes() -> None:
    """Assert zero Unicode em-dashes or en-dashes exist in migration guide."""
    content, meta = load_chapter()
    assert "\u2014" not in content, "Forbidden em-dash found in content"
    assert "\u2013" not in content, "Forbidden en-dash found in content"
    if meta:
        assert "\u2014" not in meta.get("summary", ""), "Forbidden em-dash found in summary"
        assert "\u2013" not in meta.get("summary", ""), "Forbidden en-dash found in summary"


def test_migration_guide_sections_and_anchors() -> None:
    """Verify all PlaneImportStudio.tsx #anchor targets resolve cleanly in rendered headings."""
    content, meta = load_chapter()
    rendered_anchors = extract_renderer_anchors(content)
    for required_anchor in (
        "overview-and-lossless-migration-philosophy",
        "setting-by-setting-technical-reference",
        "legacy-key-alias-routing-and-http-308-permalinks",
        "portable-workspace-bundles-targz",
    ):
        assert required_anchor in rendered_anchors, (
            f"Missing required PlaneImportStudio anchor: #{required_anchor}"
        )

    if meta:
        section_ids = [s["id"] for s in meta["sections"]]
        assert "overview-and-lossless-migration-philosophy" in section_ids
        assert "legacy-key-alias-routing-and-http-308-permalinks" in section_ids
        assert "portable-workspace-bundles-targz" in section_ids
