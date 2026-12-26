# Copyright 2026 Kanban Platform Contributors
# Apache-2.0 License. See LICENSE for details.
"""Unit tests for Getting Started and Unified Import Guide (KAN-352 / KAN-900)."""

from __future__ import annotations

import json
import os
import re
from pathlib import Path
from typing import Any

from scripts.check_docs_taxonomy import extract_renderer_anchors, resolve_alias_slug
from scripts.sync_wiki_bundle import _WIKI_SLUG_ALIAS_PAIRS, CHAPTER_TAXONOMY

REPO_ROOT = Path(__file__).resolve().parents[2]
MANIFEST_PATH = (
    REPO_ROOT / "kanban" / "web" / "src" / "features" / "docs-center" / "wikiManifest.ts"
)
PUBLIC_DOCS_IMAGES = REPO_ROOT / "kanban" / "web" / "public" / "docs-images"
_LOCAL_WIKI = REPO_ROOT / "thumbs-up-kanban.wiki"
_DEFAULT_WIKI = (
    str(_LOCAL_WIKI) if _LOCAL_WIKI.is_dir() else "/home/adamoutler/kanban/thumbs-up-kanban.wiki"
)
WIKI_DIR = Path(os.environ.get("KANBAN_WIKI_PATH", _DEFAULT_WIKI))

CHAPTER_SLUG = "importing-from-jira-linear-github-and-plane"
MARKDOWN_FILENAME = "Importing-from-Jira-Linear-GitHub-and-Plane.md"
GETTING_STARTED_SLUG = "getting-started"
GETTING_STARTED_FILENAME = "Getting-Started.md"
FEATURE_COMPARISON_SLUG = "feature-comparison"
FEATURE_COMPARISON_FILENAME = "Feature-Comparison.md"
HOME_SLUG = "home"
HOME_FILENAME = "Home.md"


def _load_manifest_data() -> tuple[dict[str, dict[str, Any]], dict[str, str]]:
    """Load bundled WIKI_CHAPTERS and SLUG_ALIASES directly from wikiManifest.ts."""
    assert MANIFEST_PATH.is_file(), f"Missing manifest at {MANIFEST_PATH}"
    manifest_text = MANIFEST_PATH.read_text(encoding="utf-8")
    m = re.search(
        r"export const WIKI_CHAPTERS: WikiChapter\[\] = (\[.*?\]);",
        manifest_text,
        re.DOTALL,
    )
    assert m is not None, "Failed to locate WIKI_CHAPTERS in wikiManifest.ts"
    chapters = {c["slug"]: c for c in json.loads(m.group(1))}

    a = re.search(
        r"export const SLUG_ALIASES: Record<string, string> = (\{.*?\});",
        manifest_text,
        re.DOTALL,
    )
    assert a is not None, "Failed to locate SLUG_ALIASES in wikiManifest.ts"
    aliases = {str(k).lower(): str(v).lower() for k, v in json.loads(a.group(1)).items()}
    return chapters, aliases


def load_chapter(
    filename: str = MARKDOWN_FILENAME,
    slug: str = CHAPTER_SLUG,
) -> tuple[str, dict[str, Any]]:
    """Load chapter content and required manifest metadata (zero silent skips)."""
    chapters, _ = _load_manifest_data()
    assert slug in chapters, f"Missing chapter '{slug}' in wikiManifest.ts"
    meta = chapters[slug]

    wiki_file = WIKI_DIR / filename
    content = wiki_file.read_text(encoding="utf-8") if wiki_file.is_file() else str(meta["content"])
    assert content, f"Failed to load chapter content for {filename} / {slug}"
    return content, meta


def test_migration_guide_taxonomy() -> None:
    """Assert Stage 1 chapters are strictly registered in CHAPTER_TAXONOMY and wikiManifest.ts."""
    chapters, _ = _load_manifest_data()
    expected_stage1 = {
        HOME_SLUG: ("informational", "Welcome to 👍kanban Documentation"),
        GETTING_STARTED_SLUG: ("guide", "Getting Started with 👍kanban"),
        CHAPTER_SLUG: ("guide", "Importing from Jira, Linear, GitHub Issues, and Plane"),
        FEATURE_COMPARISON_SLUG: ("informational", "Comparing 👍kanban against the others"),
    }
    for slug, (expected_cat, expected_title) in expected_stage1.items():
        assert slug in CHAPTER_TAXONOMY, f"Missing {slug} in CHAPTER_TAXONOMY"
        assert CHAPTER_TAXONOMY[slug]["category"] == expected_cat
        assert slug in chapters, f"Missing {slug} in wikiManifest.ts"
        meta = chapters[slug]
        assert meta["category"] == expected_cat
        assert meta["title"] == expected_title
        assert not str(meta["title"]).startswith(("[Guide]", "[Informational]", "[Architectural]"))
        for img_match in re.finditer(r"!\[[^\]]*\]\(images/([^)]+)\)", str(meta["content"])):
            assert (PUBLIC_DOCS_IMAGES / img_match.group(1)).is_file(), (
                f"Missing public docs image {img_match.group(1)} referenced in {slug}"
            )


def test_stage1_migration_aliases_and_home_jargon_removal() -> None:
    """Assert all 7 Stage 1 migration aliases resolve and Home removes legacy spec jargon."""
    chapters, manifest_aliases = _load_manifest_data()
    alias_map = {k.lower(): v.lower() for k, v in _WIKI_SLUG_ALIAS_PAIRS}

    for alias in (
        "migration-and-cutover-runbook",
        "multi-source-migration-and-key-alias-redirects",
        "migration",
        "migrations",
        "importers",
        "import",
        "cutover",
    ):
        assert resolve_alias_slug(alias, alias_map, chapters) == CHAPTER_SLUG
        assert resolve_alias_slug(alias, manifest_aliases, chapters) == CHAPTER_SLUG

    home_content, _ = load_chapter(HOME_FILENAME, HOME_SLUG)
    assert "Plain ASCII Hyphen Invariant" not in home_content
    assert "Executive Architecture and System Overview" not in home_content
    assert "Plain ASCII Hyphen Invariant" not in str(chapters[HOME_SLUG]["content"])
    assert "Executive Architecture and System Overview" not in str(chapters[HOME_SLUG]["content"])


def test_migration_guide_markdown_content() -> None:
    """Verify unified import title, 4-source importers, alias routing, and endpoints."""
    content, meta = load_chapter()

    expected_title = "Importing from Jira, Linear, GitHub Issues, and Plane"
    assert content.startswith(f"# {expected_title}")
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

    section_ids = [s["id"] for s in meta["sections"]]
    assert "overview-and-lossless-migration-philosophy" in section_ids
    assert "legacy-key-alias-routing-and-http-308-permalinks" in section_ids
    assert "portable-workspace-bundles-targz" in section_ids
