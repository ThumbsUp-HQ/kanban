"""Unit tests for documentation taxonomy and link integrity audit script (KAN-33)."""

from __future__ import annotations

import json
import re
from pathlib import Path
from typing import TYPE_CHECKING

if TYPE_CHECKING:
    import pytest

from scripts.check_docs_taxonomy import (
    DEFAULT_MANIFEST_PATH,
    DEFAULT_PROBLEMS_PATH,
    DEFAULT_WEB_SRC_DIR,
    DEFAULT_WIKI_DIR,
    build_manifest_chapter_anchors_map,
    build_wiki_chapter_anchors_map,
    check_internal_wiki_links,
    check_manifest_taxonomy,
    check_no_em_en_dashes,
    check_problems_py_doc_links,
    check_web_src_doc_links,
    check_wiki_chapters_taxonomy,
    check_wiki_manifest_sync,
    extract_renderer_anchors,
    extract_wiki_anchors,
    load_manifest_data,
    main,
    resolve_alias_slug,
    run_taxonomy_audit,
    slugify_anchor,
    slugify_gfm_anchor,
)


class TestSlugifyAnchor:
    """Tests for anchor slug generation."""

    def test_slugify_clean_text(self) -> None:
        """Assert clean ASCII slug generation unwrapping inline code backticks."""
        assert slugify_anchor("Introduction to WebAuthn") == "introduction-to-webauthn"
        assert slugify_anchor("1. Section Heading") == "section-heading"
        assert slugify_anchor("Code `sample` with [Link](url)") == "code-sample-with"
        assert slugify_anchor("1. `text`") == "text"
        assert slugify_anchor("4. `severity_pill`") == "severity-pill"
        assert (
            slugify_anchor("RFC 8628 `/activate` Device Flow and Bulk Purge")
            == "rfc-8628-activate-device-flow-and-bulk-purge"
        )
        assert (
            slugify_anchor("Envelope Encryption (`MASTER_KEK`)") == "envelope-encryption-master-kek"
        )
        assert slugify_anchor("Special !@#$ Characters") == "special-characters"
        assert slugify_anchor("") == "section"
        assert slugify_anchor("   ") == "section"

    def test_slugify_gfm_anchor(self) -> None:
        """Assert GitHub Flavored Markdown github-slugger anchor compatibility."""
        assert (
            slugify_gfm_anchor("1. Security, Identity, Audit & Deployment")
            == "1-security-identity-audit--deployment"
        )
        assert (
            slugify_gfm_anchor("5. Orchestration, Provenance & Day-2 Operations")
            == "5-orchestration-provenance--day-2-operations"
        )
        assert slugify_gfm_anchor("") == "section"


class TestExtractWikiAnchors:
    """Tests for anchor extraction from markdown content."""

    def test_extract_headings_and_anchor_tags(self) -> None:
        """Assert extraction of headings and explicit anchor tags."""
        content = """# Main Heading
## Second Level Heading
### Third Level Heading
<a id="custom-anchor-1"></a>
<a name="custom-anchor-2"></a>
Some paragraph content.
"""
        anchors = extract_wiki_anchors(content)
        assert "main-heading" in anchors
        assert "second-level-heading" in anchors
        assert "third-level-heading" in anchors
        assert "custom-anchor-1" in anchors
        assert "custom-anchor-2" in anchors

    def test_extract_renderer_anchors_deduplicates_and_ignores_code_fences(self) -> None:
        """Assert renderer anchor extraction deduplicates repeated headings and skips fences."""
        content = (
            "# Title\n"
            "## Repeated Section\n"
            "```bash\n"
            "## Fake Heading Inside Fence\n"
            "```\n"
            "### Repeated Section\n"
            "### 1. `text`\n"
            "### Repeated Section\n"
        )
        anchors = extract_renderer_anchors(content)
        assert "title" in anchors
        assert "repeated-section" in anchors
        assert "repeated-section-2" in anchors
        assert "repeated-section-3" in anchors
        assert "text" in anchors
        assert "fake-heading-inside-fence" not in anchors


class TestCheckWikiChaptersTaxonomy:
    """Tests for chapter title taxonomy enforcement."""

    def test_valid_wiki_directory_accepts_unprefixed_and_legacy(self, tmp_path: Path) -> None:
        """Assert validation accepts both clean unprefixed and legacy prefixed H1 headings."""
        (tmp_path / "Clean-Guide.md").write_text("# Getting Started\nContent", encoding="utf-8")
        (tmp_path / "Guide-Test.md").write_text("# [Guide] Test Guide\nContent", encoding="utf-8")
        (tmp_path / "Info-Test.md").write_text(
            "# [Informational] Test Info\nContent", encoding="utf-8"
        )
        (tmp_path / "Arch-Test.md").write_text(
            "# [Architectural] Test Arch\nContent", encoding="utf-8"
        )
        (tmp_path / "Home.md").write_text("# Home Overview\nContent", encoding="utf-8")
        (tmp_path / "_Sidebar.md").write_text("- Sidebar", encoding="utf-8")

        violations = check_wiki_chapters_taxonomy(tmp_path, forbid_title_prefixes=False)
        assert not violations

    def test_empty_directory_reports_violation(self, tmp_path: Path) -> None:
        """Assert empty wiki directory is flagged as a violation."""
        violations = check_wiki_chapters_taxonomy(tmp_path)
        assert len(violations) == 1
        assert "No markdown files found" in violations[0]

    def test_missing_or_empty_h1_reports_violation(self, tmp_path: Path) -> None:
        """Assert file without a non-empty H1 heading is flagged."""
        (tmp_path / "Missing-H1.md").write_text(
            "Just some text without an H1 heading.", encoding="utf-8"
        )
        (tmp_path / "Empty-H1.md").write_text("#   \nBody", encoding="utf-8")
        (tmp_path / "Prefix-Only.md").write_text("# [Guide]   \nBody", encoding="utf-8")
        violations = check_wiki_chapters_taxonomy(tmp_path, forbid_title_prefixes=False)
        assert len(violations) == 3
        assert all("Missing H1 title heading" in v for v in violations)

    def test_forbid_title_prefixes_rejects_bracketed_h1_headings(self, tmp_path: Path) -> None:
        """Assert forbid_title_prefixes=True rejects [Guide]/[Informational]/[Architectural]."""
        (tmp_path / "Clean.md").write_text("# Clean Heading\nContent", encoding="utf-8")
        (tmp_path / "Prefixed-Guide.md").write_text("# [Guide] Legacy\nContent", encoding="utf-8")
        (tmp_path / "Prefixed-Info.md").write_text(
            "# [Informational] Legacy\nContent", encoding="utf-8"
        )
        (tmp_path / "Prefixed-Arch.md").write_text(
            "# [Architectural] Legacy\nContent", encoding="utf-8"
        )

        assert not check_wiki_chapters_taxonomy(tmp_path, forbid_title_prefixes=False)
        violations = check_wiki_chapters_taxonomy(tmp_path, forbid_title_prefixes=True)
        assert len(violations) == 3
        assert all("must not start with bracketed prefix" in v for v in violations)


class TestCheckManifestTaxonomy:
    """Tests for wikiManifest.ts taxonomy metadata checks."""

    def test_missing_manifest_file(self, tmp_path: Path) -> None:
        """Assert missing manifest file is reported as a violation."""
        violations = check_manifest_taxonomy(tmp_path / "nonexistent.ts")
        assert len(violations) == 1
        assert "Manifest file not found" in violations[0]

    def test_manifest_missing_array_pattern(self, tmp_path: Path) -> None:
        """Assert manifest without WIKI_CHAPTERS array is reported."""
        manifest = tmp_path / "manifest.ts"
        manifest.write_text("export const SOMETHING_ELSE = 123;", encoding="utf-8")
        violations = check_manifest_taxonomy(manifest, forbid_title_prefixes=False)
        assert len(violations) == 1
        assert "Failed to locate WIKI_CHAPTERS" in violations[0]

    def test_manifest_invalid_json(self, tmp_path: Path) -> None:
        """Assert malformed JSON in WIKI_CHAPTERS is reported."""
        manifest = tmp_path / "manifest.ts"
        manifest.write_text(
            "export const WIKI_CHAPTERS: WikiChapter[] = [ { invalid json } ];", encoding="utf-8"
        )
        violations = check_manifest_taxonomy(manifest, forbid_title_prefixes=False)
        assert len(violations) == 1
        assert "Failed to parse WIKI_CHAPTERS JSON" in violations[0]

    def test_manifest_valid_and_invalid_entries(self, tmp_path: Path) -> None:
        """Assert decoupled validation of clean/legacy titles, categories, and forbid flag."""
        valid_json = """[
  {
    "slug": "home",
    "title": "Home Title",
    "category": "informational",
    "track": "Overview",
    "subtrack": "Overview",
    "audience": "All Users"
  },
  {
    "slug": "clean-guide",
    "title": "Getting Started",
    "category": "guide",
    "track": "Stage 1",
    "subtrack": "Onboarding",
    "audience": "Evaluators"
  },
  {
    "slug": "good-guide",
    "title": "[Guide] Proper Title",
    "category": "guide",
    "track": "Track 1",
    "subtrack": "Subtrack 1",
    "audience": "Developers"
  },
  {
    "slug": "bad-entry",
    "title": "",
    "category": "invalid-cat",
    "track": "",
    "subtrack": "",
    "audience": ""
  }
]"""
        manifest = tmp_path / "manifest.ts"
        manifest.write_text(
            f"export const WIKI_CHAPTERS: WikiChapter[] = {valid_json};", encoding="utf-8"
        )
        violations = check_manifest_taxonomy(manifest, forbid_title_prefixes=False)
        assert any("Missing non-empty title" in v for v in violations)
        assert any("Invalid category" in v for v in violations)
        assert any("Missing required 'track'" in v for v in violations)
        assert any("Missing required 'subtrack'" in v for v in violations)
        assert any("Missing required 'audience'" in v for v in violations)
        assert not any("clean-guide" in v for v in violations)
        assert not any("good-guide" in v for v in violations)

        strict_violations = check_manifest_taxonomy(manifest, forbid_title_prefixes=True)
        assert any(
            "good-guide" in v and "Title must not start with" in v for v in strict_violations
        )
        assert not any("clean-guide" in v for v in strict_violations)

    def test_manifest_invalid_home_metadata(self, tmp_path: Path) -> None:
        """Assert invalid Home chapter metadata is reported."""
        invalid_home = """[
  {
    "slug": "home",
    "title": "Home Title",
    "category": "bad_cat",
    "track": "",
    "subtrack": "",
    "audience": ""
  }
]"""
        manifest = tmp_path / "manifest.ts"
        manifest.write_text(
            f"export const WIKI_CHAPTERS: WikiChapter[] = {invalid_home};", encoding="utf-8"
        )
        violations = check_manifest_taxonomy(manifest, forbid_title_prefixes=False)
        assert any("category must be one of" in v for v in violations)
        assert any("Missing required 'track'" in v for v in violations)
        assert any("Missing required 'audience'" in v for v in violations)


class TestInternalAndCodeLinks:
    """Tests for link and anchor resolution across wiki files and web/src."""

    def test_internal_wiki_links(self, tmp_path: Path) -> None:
        """Assert detection of broken internal wiki links and anchors."""
        doc_a_content = (
            "# [Guide] Doc A\n"
            "## Section One\n"
            "[Link to B](doc-b#section-b)\n"
            "[Broken Link](doc-nonexistent)\n"
            "[Broken Anchor](doc-b#missing-anchor)\n"
            "[Local Anchor](#section-one)\n"
            "[Broken Local](#missing-local)"
        )
        (tmp_path / "doc-a.md").write_text(doc_a_content, encoding="utf-8")
        (tmp_path / "doc-b.md").write_text(
            "# [Informational] Doc B\n## Section B\nContent B", encoding="utf-8"
        )

        anchors_map = build_wiki_chapter_anchors_map(tmp_path)
        violations = check_internal_wiki_links(tmp_path, anchors_map)
        assert any("Broken internal link target" in v for v in violations)
        assert any("Broken anchor '#missing-anchor'" in v for v in violations)
        assert any("Broken local anchor '#missing-local'" in v for v in violations)

    def test_web_src_doc_links(self, tmp_path: Path) -> None:
        """Assert positive valid #anchor passes and whole-page, omitted, dynamic, bogus fail."""
        src_dir = tmp_path / "src"
        src_dir.mkdir()
        (src_dir / "ValidComponent.tsx").write_text(
            """
        export function ValidComponent() {
          return (
            <div>
              <FieldHelpHint
                title="Valid"
                summary="Valid help"
                docHref="/docs/custom-fields#text"
              />
              <StudioDocLink href="/docs/custom-fields#text" />
            </div>
          );
        }
        """,
            encoding="utf-8",
        )

        anchors_map = {
            "custom-fields": {"text", "number"},
            "valid-doc": {"valid-sec"},
        }
        assert check_web_src_doc_links(src_dir, anchors_map) == []

        (src_dir / "BadComponent.tsx").write_text(
            """
        export const ERROR_HELP_CATALOG = {
          WHOLE_PAGE: { docHref: '/docs/custom-fields' },
          BOGUS_ANCHOR: { docHref: '/docs/custom-fields#nonexistent' },
        };
        export function BadComponent({ slug }: { slug: string }) {
          return (
            <div>
              <FieldHelpHint title="Omitted" summary="No href" />
              <FieldHelpHint title="Whole" summary="No hash" docHref="/docs/custom-fields" />
              <FieldHelpHint
                title="Bogus"
                summary="Bad"
                docHref="/docs/custom-fields#nonexistent"
              />
              <FieldHelpHint title="Dyn" summary="Dyn" docHref={`/docs/custom-fields#${slug}`} />
              <StudioDocLink label="Omitted" />
              <StudioDocLink href="/docs/unknown-doc#sec" />
              <StudioDocLink href="/docs/valid-doc#broken-sec" />
              <a href="/docs/custom-fields">Whole page link</a>
            </div>
          );
        }
        """,
            encoding="utf-8",
        )

        violations = check_web_src_doc_links(src_dir, anchors_map)
        assert any("omits required 'docHref' prop" in v for v in violations)
        assert any("omits required 'href' prop" in v for v in violations)
        assert any(
            "Whole-page documentation link missing '#<header-anchor>': '/docs/custom-fields'" in v
            for v in violations
        )
        assert any(
            "Unknown anchor '#nonexistent' in chapter 'custom-fields'" in v for v in violations
        )
        assert any("Unverified dynamic fragment" in v for v in violations)
        assert any("Unknown documentation chapter 'unknown-doc'" in v for v in violations)
        assert any("Unknown anchor '#broken-sec'" in v for v in violations)

    def test_problems_py_doc_links_positive_and_negative(self, tmp_path: Path) -> None:
        """Assert problems.py audit rejects whole-page and bogus anchors and accepts valid ones."""
        anchors_map = {"custom-fields": {"text"}}

        good_py = tmp_path / "good_problems.py"
        good_py.write_text(
            'PROBLEM_HELP_CATALOG = {"OK": ("/docs/custom-fields#text", "ok")}\n',
            encoding="utf-8",
        )
        assert check_problems_py_doc_links(good_py, anchors_map) == []

        bad_py = tmp_path / "bad_problems.py"
        bad_py.write_text(
            "PROBLEM_HELP_CATALOG = {\n"
            '    "WHOLE": ("/docs/custom-fields", "whole"),\n'
            '    "BOGUS": ("/docs/custom-fields#nonexistent", "bogus"),\n'
            "}\n",
            encoding="utf-8",
        )
        violations = check_problems_py_doc_links(bad_py, anchors_map)
        assert any(
            "Whole-page documentation link missing '#<header-anchor>'" in v for v in violations
        )
        assert any("Unknown anchor '#nonexistent'" in v for v in violations)
        assert check_problems_py_doc_links(tmp_path / "missing.py", anchors_map)

    def test_wiki_manifest_sync_detects_drift(self, tmp_path: Path) -> None:
        """Assert check_wiki_manifest_sync flags missing chapters or drifted markdown content."""
        wiki_dir = tmp_path / "wiki"
        wiki_dir.mkdir()
        (wiki_dir / "Alpha.md").write_text("# [Guide] Alpha\n## Sec\nUpdated\n", encoding="utf-8")
        (wiki_dir / "Extra.md").write_text("# [Guide] Extra\n", encoding="utf-8")

        manifest = tmp_path / "wikiManifest.ts"
        manifest.write_text(
            "export const WIKI_CHAPTERS: WikiChapter[] = [\n"
            '  {"slug": "alpha", "title": "[Guide] Alpha", "category": "guide", '
            '"track": "T", "subtrack": "S", "audience": "A", '
            '"sections": [{"id": "missing-sec", "title": "Missing", "level": 2}], '
            '"content": "# [Guide] Alpha\\n## Sec\\nOld\\n"}\n'
            "];\n"
            'export const SLUG_ALIASES: Record<string, string> = {"a": "alpha"};\n',
            encoding="utf-8",
        )

        sync_violations = check_wiki_manifest_sync(wiki_dir, manifest)
        assert any("Alpha.md" in v and "differs" in v for v in sync_violations)
        assert any("Extra.md" in v and "missing" in v for v in sync_violations)

        taxonomy_violations = check_manifest_taxonomy(manifest)
        assert any("missing-sec" in v for v in taxonomy_violations)

        anchors = build_manifest_chapter_anchors_map(manifest)
        assert "sec" in anchors["alpha"]
        assert "sec" in anchors["a"]

    def test_transitive_slug_aliases_bounded_and_cycle_safe(self, tmp_path: Path) -> None:
        """Assert multi-hop aliases (<= 8 hops) and cycle guards work in manifest and wiki."""
        aliases = {
            "auth": "multi-card-authentication-studio",
            "multi-card-authentication-studio": "sso-ldap-passkeys-and-2fa",
            "hop1": "hop2",
            "hop2": "hop3",
            "hop3": "hop4",
            "hop4": "hop5",
            "hop5": "hop6",
            "hop6": "hop7",
            "hop7": "hop8",
            "hop8": "sso-ldap-passkeys-and-2fa",
            "hop0": "hop1",
            "cyc-a": "cyc-b",
            "cyc-b": "cyc-a",
        }
        assert (
            resolve_alias_slug("auth", aliases, {"sso-ldap-passkeys-and-2fa"})
            == "sso-ldap-passkeys-and-2fa"
        )
        assert (
            resolve_alias_slug("hop1", aliases, {"sso-ldap-passkeys-and-2fa"})
            == "sso-ldap-passkeys-and-2fa"
        )
        # 9 hops from hop0 -> sso-ldap-passkeys-and-2fa stops at hop 8 (hop8)
        assert resolve_alias_slug("hop0", aliases, {"sso-ldap-passkeys-and-2fa"}) == "hop8"
        assert resolve_alias_slug("cyc-a", aliases, {"sso-ldap-passkeys-and-2fa"}) == "cyc-b"

        manifest = tmp_path / "wikiManifest.ts"
        manifest.write_text(
            "export const WIKI_CHAPTERS: WikiChapter[] = [\n"
            '  {"slug": "sso-ldap-passkeys-and-2fa", "title": "SSO", "category": "guide", '
            '"track": "Stage 4", "subtrack": "Identity", "audience": "Admins", '
            '"sections": [{"id": "passkey-setup", "title": "Passkey Setup", "level": 2}], '
            '"content": "# SSO\\n## Passkey Setup\\nBody\\n"}\n'
            "];\n"
            "export const SLUG_ALIASES: Record<string, string> = "
            + str(aliases).replace("'", '"')
            + ";\n",
            encoding="utf-8",
        )
        manifest_anchors = build_manifest_chapter_anchors_map(manifest)
        assert "passkey-setup" in manifest_anchors["auth"]
        assert "passkey-setup" in manifest_anchors["multi-card-authentication-studio"]
        assert "passkey-setup" in manifest_anchors["hop1"]
        assert "hop0" not in manifest_anchors
        assert "cyc-a" not in manifest_anchors

        wiki_dir = tmp_path / "wiki"
        wiki_dir.mkdir()
        (wiki_dir / "SSO-LDAP-Passkeys-and-2FA.md").write_text(
            "# SSO\n## Passkey Setup\n[Self](auth#passkey-setup)\n", encoding="utf-8"
        )
        wiki_anchors = build_wiki_chapter_anchors_map(wiki_dir, slug_aliases=aliases)
        assert "passkey-setup" in wiki_anchors["auth"]
        assert "passkey-setup" in wiki_anchors["hop1"]
        assert "hop0" not in wiki_anchors
        assert check_internal_wiki_links(wiki_dir, wiki_anchors) == []

        default_wiki_anchors = build_wiki_chapter_anchors_map(wiki_dir)
        assert isinstance(default_wiki_anchors, dict)

    def test_web_src_nonexistent_directory(self, tmp_path: Path) -> None:
        """Assert nonexistent web source directory yields zero violations."""
        violations = check_web_src_doc_links(tmp_path / "nonexistent", {})
        assert not violations


class TestCheckNoEmEnDashes:
    """Tests for em/en-dash detection in documentation."""

    def test_clean_files_pass(self, tmp_path: Path) -> None:
        """Assert clean markdown and manifest files pass without dash violations."""
        clean_file = tmp_path / "clean.md"
        clean_file.write_text("# Clean Title - Subtitle\nPlain ASCII hyphens.", encoding="utf-8")
        manifest = tmp_path / "manifest.ts"
        manifest.write_text("// Clean manifest\nexport const x = 1;", encoding="utf-8")

        violations = check_no_em_en_dashes(tmp_path, manifest)
        assert not violations

    def test_forbidden_dashes_detected(self, tmp_path: Path) -> None:
        """Assert em-dashes and en-dashes are detected and reported."""
        em_file = tmp_path / "em.md"
        em_file.write_text("Contains em\u2014dash and en\u2013dash.", encoding="utf-8")
        violations = check_no_em_en_dashes(tmp_path, tmp_path / "nonexistent.ts")
        assert len(violations) == 2
        assert "U+2014 (em-dash)" in violations[0]
        assert "U+2013 (en-dash)" in violations[1]

    def test_invalid_utf8_file(self, tmp_path: Path) -> None:
        """Assert non-UTF-8 files are reported as encoding errors."""
        bad_file = tmp_path / "bad.md"
        bad_file.write_bytes(b"\xff\xfe\x00\x00\x80\x81")
        violations = check_no_em_en_dashes(tmp_path, tmp_path / "nonexistent.ts")
        assert len(violations) == 1
        assert "Invalid UTF-8 encoding" in violations[0]


class TestAuditIntegrationAndCLI:
    """Integration and CLI tests."""

    def test_live_repository_taxonomy_passes_hermetically_and_with_wiki(self) -> None:
        """Assert live repository passes hermetically (no skip!) and with wiki if present."""
        repo_root = Path(__file__).resolve().parents[3]
        manifest_path = repo_root / DEFAULT_MANIFEST_PATH
        web_src = repo_root / DEFAULT_WEB_SRC_DIR
        problems_path = repo_root / DEFAULT_PROBLEMS_PATH

        # 1. Hermetic mode (wiki_dir=None) MUST ALWAYS run and pass (never skips in CI)
        count_hermetic, violations_hermetic = run_taxonomy_audit(
            None, manifest_path, web_src, problems_path=problems_path
        )
        assert count_hermetic == 0, (
            f"Expected 0 hermetic violations, found {count_hermetic}: {violations_hermetic}"
        )

        # 2. Full mode when wiki directory is present on host
        wiki_dir = Path(DEFAULT_WIKI_DIR)
        if wiki_dir.is_dir():
            count, violations = run_taxonomy_audit(
                wiki_dir, manifest_path, web_src, problems_path=problems_path
            )
            assert count == 0, f"Expected 0 violations, found {count}: {violations}"

    def test_main_cli_success_hermetic_and_full(self, monkeypatch: pytest.MonkeyPatch) -> None:
        """Assert CLI main returns exit code 0 both hermetically and with wiki dir."""
        repo_root = Path(__file__).resolve().parents[3]
        manifest_path = repo_root / DEFAULT_MANIFEST_PATH
        web_src = repo_root / DEFAULT_WEB_SRC_DIR
        problems_path = repo_root / DEFAULT_PROBLEMS_PATH

        # Hermetic CLI run (no external wiki dir)
        monkeypatch.setenv("KANBAN_WIKI_PATH", "/nonexistent/hermetic/wiki")
        code_hermetic = main(
            [
                "--manifest-file",
                str(manifest_path),
                "--web-src",
                str(web_src),
                "--problems-file",
                str(problems_path),
            ]
        )
        assert code_hermetic == 0

        wiki_dir = Path(DEFAULT_WIKI_DIR)
        if wiki_dir.is_dir():
            code = main(
                [
                    "--wiki-dir",
                    str(wiki_dir),
                    "--manifest-file",
                    str(manifest_path),
                    "--web-src",
                    str(web_src),
                    "--problems-file",
                    str(problems_path),
                ]
            )
            assert code == 0

    def test_main_cli_missing_wiki_dir_or_manifest(self, tmp_path: Path) -> None:
        """Assert CLI main returns exit code 1 when explicit wiki dir or manifest is missing."""
        assert main(["--wiki-dir", str(tmp_path / "nonexistent")]) == 1
        assert main(["--manifest-file", str(tmp_path / "missing_manifest.ts")]) == 1

    def test_main_cli_failure_reports_nonzero(self, tmp_path: Path) -> None:
        """Assert CLI main exits 1 on violations or --forbid-title-prefixes failures."""
        (tmp_path / "MissingH1.md").write_text("No H1 heading here\nContent", encoding="utf-8")
        manifest = tmp_path / "manifest.ts"
        manifest.write_text("export const WIKI_CHAPTERS: WikiChapter[] = [];", encoding="utf-8")

        code = main(
            [
                "--wiki-dir",
                str(tmp_path),
                "--manifest-file",
                str(manifest),
                "--web-src",
                str(tmp_path),
            ]
        )
        assert code == 1

        prefixed_dir = tmp_path / "prefixed"
        prefixed_dir.mkdir()
        (prefixed_dir / "Legacy.md").write_text("# [Guide] Legacy\nBody\n", encoding="utf-8")
        prefixed_manifest = tmp_path / "prefixed_manifest.ts"
        prefixed_manifest.write_text(
            "export const WIKI_CHAPTERS: WikiChapter[] = [\n"
            '  {"slug": "legacy", "title": "[Guide] Legacy", "category": "guide", '
            '"track": "T", "subtrack": "S", "audience": "A", '
            '"sections": [], "content": "# [Guide] Legacy\\nBody\\n"}\n'
            "];\n",
            encoding="utf-8",
        )
        assert (
            main(
                [
                    "--wiki-dir",
                    str(prefixed_dir),
                    "--manifest-file",
                    str(prefixed_manifest),
                    "--web-src",
                    str(prefixed_dir),
                    "--problems-file",
                    "",
                    "--allow-title-prefixes",
                ]
            )
            == 0
        )
        assert (
            main(
                [
                    "--wiki-dir",
                    str(prefixed_dir),
                    "--manifest-file",
                    str(prefixed_manifest),
                    "--web-src",
                    str(prefixed_dir),
                    "--problems-file",
                    "",
                ]
            )
            == 1
        )

    def test_feature_comparison_matrix_sync_and_gfm_columns(self) -> None:
        """Assert Feature Comparison has 9 columns (with OpenAI Symphony) and stays in sync."""
        repo_root = Path(__file__).resolve().parents[3]
        spec_file = repo_root / "docs" / "FEATURE_COMPARISON.md"
        assert spec_file.is_file()
        spec_lines = spec_file.read_text(encoding="utf-8").splitlines()
        assert spec_lines[0] == "# Comparing 👍kanban against the others"

        expected_header = (
            "| Feature | 👍kanban | Jira | Plane | GitHub | "
            "Vibe Kanban | OpenAI Symphony | Businessmap | Codebeamer |"
        )
        expected_separator = "| --- | --- | --- | --- | --- | --- | --- | --- | --- |"

        sec6_idx = next(
            i
            for i, line in enumerate(spec_lines)
            if line.startswith("## 6. When 👍kanban Is Not the Right Fit")
        )
        cap_table_lines = [line for line in spec_lines[:sec6_idx] if line.startswith("|")]
        header_lines = [line for line in cap_table_lines if line.startswith("| Feature |")]
        separator_lines = [line for line in cap_table_lines if line.startswith("| --- |")]
        data_lines = [
            line
            for line in cap_table_lines
            if line not in header_lines and line not in separator_lines
        ]

        assert header_lines == [expected_header] * 5
        assert separator_lines == [expected_separator] * 5
        assert len(data_lines) == 50
        planned_core_rows = [row for row in data_lines if "| 🎯✅ |" in row]
        assert len(planned_core_rows) == 0
        for row in cap_table_lines:
            cells = [cell.strip() for cell in row.strip("|").split("|")]
            assert len(cells) == 9, f"Expected 9 GFM columns, got {len(cells)} in row: {row}"

        feature_names = [row.strip("|").split("|")[0].strip() for row in data_lines]
        assert "Active Directory / LDAP" in feature_names
        assert "OIDC" in feature_names
        assert "/llms.txt & Skills Discovery" in feature_names
        assert "Issue Tracker" in feature_names
        assert "Kanban Board" in feature_names
        assert "Synaptic Hybrid Vector Search" in feature_names
        assert "Multi-Card OIDC & LDAPS" not in feature_names
        assert "Core Kanban & Issues" not in feature_names

        sec6_table_lines = [line for line in spec_lines[sec6_idx:] if line.startswith("|")]
        sec6_9col = sec6_table_lines[:8]
        sec6_4col = sec6_table_lines[8:]
        assert sec6_9col[0].startswith("| Non-Goal Use Case | 👍kanban |")
        assert sec6_9col[1] == expected_separator
        for row in sec6_9col:
            assert len(row.strip("|").split("|")) == 9
        assert sec6_4col[0] == (
            "| Use Case | 👍kanban Fit | Recommended Tools (FOSS & Commercial) | "
            "How to Pair Alongside 👍kanban (or When to Replace) |"
        )
        assert sec6_4col[1] == "| --- | --- | --- | --- |"
        assert len(sec6_4col) == 8
        for row in sec6_4col:
            assert len(row.strip("|").split("|")) == 4

        wiki_dir = Path(DEFAULT_WIKI_DIR)
        if wiki_dir.is_dir():
            wiki_file = wiki_dir / "Feature-Comparison.md"
            wiki_lines = wiki_file.read_text(encoding="utf-8").splitlines()
            assert wiki_lines[0] == "# Comparing 👍kanban against the others"
            assert wiki_lines[1:] == spec_lines[1:]

    def test_project_settings_14_tab_help_anchors_synced(self) -> None:
        """Assert 3-group / 14-tab Project Settings & onboarding #header anchors sync."""
        repo_root = Path(__file__).resolve().parents[3]
        manifest_path = repo_root / DEFAULT_MANIFEST_PATH
        manifest_anchors = build_manifest_chapter_anchors_map(manifest_path)

        studio_anchors = manifest_anchors["studio-configuration-reference"]
        for expected_anchor in (
            "project-general-settings-and-icons",
            "project-feature-toggles",
            "project-workflow-states-and-wip-limits",
            "project-priorities",
            "project-labels",
            "project-members-and-access",
            "project-trash-and-retention",
            "project-danger-zone-and-deletion",
        ):
            assert expected_anchor in studio_anchors, (
                f"Missing Project Settings anchor '#{expected_anchor}' "
                "in studio-configuration-reference"
            )

        board_anchors = manifest_anchors["enterprise-whitespace-and-kanban-board"]
        assert "project-settings-studio-3-groups-14-tabs-and-governance" in board_anchors
        assert "workflow-states-and-wip-limits" in board_anchors

        ai_anchors = manifest_anchors["multi-provider-ai-engine-and-runners"]
        assert "agent-onboarding-prompt-axes" in ai_anchors

    def test_kan_904_five_stage_sidebar_sequence_and_pruned_audit_removal(self) -> None:
        """Assert WIKI_CATEGORIES/WIKI_CHAPTERS match 5-Stage _Sidebar.md and prune audit docs."""
        repo_root = Path(__file__).resolve().parents[3]
        manifest_path = repo_root / DEFAULT_MANIFEST_PATH
        manifest_text = manifest_path.read_text(encoding="utf-8")

        chapters, slug_aliases, errors = load_manifest_data(manifest_path)
        assert not errors
        cat_match = re.search(
            r"export const WIKI_CATEGORIES: WikiCategory\[\] = (\[.*?\]);",
            manifest_text,
            re.DOTALL,
        )
        assert cat_match is not None
        categories = json.loads(cat_match.group(1))

        assert [cat["name"] for cat in categories] == [
            "Overview",
            "Getting Started & Switching",
            "Boards, Sprints & Docs",
            "AI & Coding Agents",
            "Self-Hosting, SSO & Administration",
            "Security, API & Architecture",
        ]

        expected_order = [
            "home",
            "getting-started",
            "importing-from-jira-linear-github-and-plane",
            "feature-comparison",
            "boards-views-and-swimlanes",
            "tickets-subtasks-and-activity",
            "cycles-sprints-and-modules",
            "sticky-notes-and-project-docs",
            "markdown-editor-diagrams-and-ai-autocomplete",
            "custom-fields-and-calculated-metrics",
            "delivery-analytics-and-forecasting",
            "keyboard-shortcuts-and-command-palette",
            "connecting-coding-agents-via-mcp",
            "using-ai-agents-and-runners",
            "automating-workflows-and-qa-gates",
            "mcp-tools-and-commands",
            "self-hosting-docker-and-backups",
            "sso-ldap-passkeys-and-2fa",
            "roles-permissions-and-guest-access",
            "workspace-project-and-admin-settings",
            "system-health-and-troubleshooting",
            "configuration-value-reference",
            "rest-api-and-openapi-guide",
            "database-row-level-security-and-access-model",
            "security-architecture-and-threat-model",
            "workload-oidc-and-service-authentication",
            "how-agent-leases-and-secret-scanning-work",
            "multi-container-and-5-network-architecture",
            "object-graph-and-link-auditing-architecture",
            "real-time-updates-and-websockets",
            "markdown-sanitization-and-media-security",
            "sandboxed-custom-scripts-and-json-limits",
        ]
        assert [ch["slug"] for ch in chapters] == expected_order
        assert [ch["order"] for ch in chapters] == list(range(1, 33))

        by_slug = {str(ch["slug"]): ch for ch in chapters}
        superseded_and_pruned = (
            # Stage 1 superseded slugs (KAN-900)
            "migration-and-cutover-runbook",
            "multi-source-migration-and-key-alias-redirects",
            # Stage 2 superseded slugs (KAN-901)
            "enterprise-whitespace-and-kanban-board",
            "ticket-screen-and-work-item-features",
            "hierarchical-docs-and-stickies-with-smart-promotion",
            "blinking-cursor-sparkle-completion-engine",
            "guide-custom-fields",
            "statistical-flow-telemetry-and-lean-analytics",
            # Stage 3 superseded slugs (KAN-902)
            "three-surface-mcp-server-architecture",
            "multi-provider-ai-engine-and-runners",
            "scripted-workflows-and-transition-helpers",
            "mcp-tools-reference",
            "agent-lease-fencing-workpads-and-push-protection",
            # Stage 4 superseded slugs (KAN-903)
            "production-promotion-and-backup-runbook",
            "multi-card-authentication-studio",
            "role-and-permission-matrix",
            "studio-configuration-reference",
            "admin-diagnostics-and-link-inspector-studio",
            # Stage 5 superseded & pruned internal audit slugs (KAN-904)
            "architecture-delta-and-missing-features",
            "user-tasks-and-qa-matrix",
            "clean-db-testing-and-governance-gates",
            "rest-api-architecture-and-openapi-guide",
            "zero-trust-security-and-access-visibility",
            "security-and-stride-threat-matrix",
            "zero-trust-service-auth-and-workload-oidc",
            "system-topology-and-multi-container-architecture",
            "universal-object-graph-and-link-auditor",
            "real-time-web-and-websocket-architecture",
            "canonical-markdown-and-safe-media-pipeline",
            "admin-custom-scripted-fields-and-sandbox",
            "custom-scripts-and-json-security-architecture",
        )
        for old_slug in superseded_and_pruned:
            assert old_slug not in by_slug, f"Superseded/pruned slug still bundled: {old_slug}"
            resolved = resolve_alias_slug(old_slug, slug_aliases, by_slug)
            assert resolved in by_slug, f"Alias '{old_slug}' failed to resolve"

        manifest_anchors = build_manifest_chapter_anchors_map(manifest_path)
        stage2_human_aliases = {
            "boards": "boards-views-and-swimlanes",
            "views": "boards-views-and-swimlanes",
            "tickets": "tickets-subtasks-and-activity",
            "issues": "tickets-subtasks-and-activity",
            "cycles": "cycles-sprints-and-modules",
            "sprints": "cycles-sprints-and-modules",
            "modules": "cycles-sprints-and-modules",
            "docs-and-stickies": "sticky-notes-and-project-docs",
            "stickies": "sticky-notes-and-project-docs",
            "sparkle": "markdown-editor-diagrams-and-ai-autocomplete",
            "editor": "markdown-editor-diagrams-and-ai-autocomplete",
            "custom-fields": "custom-fields-and-calculated-metrics",
            "analytics": "delivery-analytics-and-forecasting",
            "flow": "delivery-analytics-and-forecasting",
            "shortcuts": "keyboard-shortcuts-and-command-palette",
        }
        for alias, target in stage2_human_aliases.items():
            assert resolve_alias_slug(alias, slug_aliases, by_slug) == target
            assert target in manifest_anchors
            assert alias in manifest_anchors

        stage3_short_aliases = {
            "mcp": "mcp-tools-and-commands",
            "mcp-server": "connecting-coding-agents-via-mcp",
            "mcp-tools": "mcp-tools-and-commands",
            "agents": "using-ai-agents-and-runners",
            "ai": "using-ai-agents-and-runners",
            "runners": "using-ai-agents-and-runners",
            "workflows": "automating-workflows-and-qa-gates",
            "qa-gates": "automating-workflows-and-qa-gates",
            "leases": "how-agent-leases-and-secret-scanning-work",
        }
        for alias, target in stage3_short_aliases.items():
            assert resolve_alias_slug(alias, slug_aliases, by_slug) == target

        assert not by_slug["sticky-notes-and-project-docs"]["content"].count("ltree")
        assert not by_slug["markdown-editor-diagrams-and-ai-autocomplete"]["content"].count("FIM")
        assert "automated 7-class link auditing" in by_slug["home"]["content"]
        assert "16 typed" in by_slug["object-graph-and-link-auditing-architecture"]["content"]
