"""Unit tests for scripts/sync_wiki_bundle.py offline documentation bundler."""

from __future__ import annotations

import errno
import json
import os
import re
import struct
import sys
from pathlib import Path

import pytest

from scripts import sync_wiki_bundle
from scripts.check_docs_taxonomy import load_manifest_data


def test_slugify_and_sanitize_dashes() -> None:
    """Verify anchor slug generation (unwrapping inline code) and Unicode dash sanitization."""
    assert sync_wiki_bundle.slugify("1. Hello [World](https://example.com) `code`!") == "hello-code"
    assert sync_wiki_bundle.slugify("1. `text`") == "text"
    assert (
        sync_wiki_bundle.slugify("Envelope Encryption (`MASTER_KEK`)")
        == "envelope-encryption-master-kek"
    )
    assert sync_wiki_bundle.slugify("Role & Permission_Matrix") == "role-permission-matrix"
    assert sync_wiki_bundle.slugify("!!!") == "section"
    assert sync_wiki_bundle.sanitize_dashes("a\u2014b\u2013c") == "a-b-c"


def test_parse_sidebar_hierarchy_and_orphans() -> None:
    """Verify _Sidebar.md category and chapter link extraction."""
    sidebar = (
        "  - [Orphan Before Category](Orphan.md)\n"
        "- **Track 1: Step-by-Step Guides**\n"
        "  - [Custom Fields](Guide-Custom-Fields.md)\n"
        "  - [Auth Studio](Multi-Card-Authentication-Studio)\n"
        "- **Empty Category**\n"
        "Plain text line ignored\n"
    )
    categories, file_to_cat = sync_wiki_bundle.parse_sidebar(sidebar)
    assert len(categories) == 2
    assert categories[0]["name"] == "Track 1: Step-by-Step Guides"
    assert len(categories[0]["chapters"]) == 2
    assert categories[0]["chapters"][0] == {
        "title": "Custom Fields",
        "file": "Guide-Custom-Fields",
    }
    assert file_to_cat["guide-custom-fields"] == "Track 1: Step-by-Step Guides"
    assert file_to_cat["multi-card-authentication-studio"] == "Track 1: Step-by-Step Guides"
    assert categories[1] == {"name": "Empty Category", "chapters": []}


def test_extract_sections_and_summary_branches() -> None:
    """Verify H1/H2/H3 extraction and multi-line or EOF summary handling."""
    md_with_trailing_block = (
        "# [Guide] First Title\n\n"
        "First sentence of summary\n"
        "second line of summary.\n\n"
        "```bash\n"
        "# Comment inside code fence must not become heading\n"
        "## Also ignored\n"
        "```\n"
        "# Ignored Duplicate H1\n"
        "## 1. Setup `Step`\n"
        "### Deep Detail\n"
        "### Deep Detail\n"
        "Later paragraph ignored for summary.\n"
    )
    sections, title, summary = sync_wiki_bundle.extract_sections_and_summary(md_with_trailing_block)
    assert title == "[Guide] First Title"
    assert summary == "First sentence of summary second line of summary."
    assert sections == [
        {"id": "setup-step", "title": "1. Setup Step", "level": 2},
        {"id": "deep-detail", "title": "Deep Detail", "level": 3},
        {"id": "deep-detail-2", "title": "Deep Detail", "level": 3},
    ]

    md_eof_paragraph = "# Simple Title\nSummary right at EOF without blank line."
    sections_eof, title_eof, summary_eof = sync_wiki_bundle.extract_sections_and_summary(
        md_eof_paragraph
    )
    assert sections_eof == []
    assert title_eof == "Simple Title"
    assert summary_eof == "Summary right at EOF without blank line."


def test_build_config_chapter_structure() -> None:
    """Verify synthetic Configuration Value Reference chapter generation."""
    refs = sync_wiki_bundle.build_configuration_reference()
    assert "environment_variables" in refs
    assert "custom_field_tiers" in refs
    assert "system_roles_and_capabilities" in refs

    chapter = sync_wiki_bundle.build_config_chapter(35)
    assert chapter["slug"] == "configuration-value-reference"
    assert chapter["title"] == "Environment Variables, Docker Volumes, and Ports Reference"
    assert chapter["order"] == 35
    assert chapter["content"].startswith(
        "# Environment Variables, Docker Volumes, and Ports Reference"
    )
    assert "KB_DOMAIN=kanban.example.com" in chapter["content"]
    assert "KB_PUBLIC_ORIGIN=https://kanban.example.com" in chapter["content"]
    for stor_id in (
        "STOR-01",
        "STOR-02",
        "STOR-03",
        "STOR-04",
        "STOR-05",
        "STOR-06",
        "STOR-07",
        "STOR-08",
    ):
        assert stor_id in chapter["content"]
    assert "8080/tcp" in chapter["content"]
    assert "8444/tcp" in chapter["content"]
    assert "DATABASE_URL" in chapter["content"]
    assert "KANBAN_REPO_MIRROR_DIR" in chapter["content"]
    assert "KANBAN_GIT_MIRRORS_DIR" in chapter["content"]
    assert "KANBAN_ALLOW_FILE_PROTOCOL_MIRRORS" in chapter["content"]
    assert "KANBAN_OLLAMA_NUM_CTX" in chapter["content"]
    assert "nsjail" in chapter["content"]
    assert "SERVER_ADMIN" in chapter["content"]


def test_kan_903_stage4_chapters_and_aliases() -> None:
    """Assert all 6 Stage 4 chapters exist prefix-free and all 23 Stage 4/env aliases resolve."""
    repo_root = Path(__file__).resolve().parents[2]
    manifest_path = (
        repo_root / "kanban" / "web" / "src" / "features" / "docs-center" / "wikiManifest.ts"
    )
    manifest_text = manifest_path.read_text(encoding="utf-8")

    m = re.search(
        r"export const WIKI_CHAPTERS: WikiChapter\[\] = (\[.*?\]);", manifest_text, re.DOTALL
    )
    assert m is not None
    chapters = {ch["slug"]: ch for ch in json.loads(m.group(1))}

    expected_stage4 = {
        "self-hosting-docker-and-backups": (
            "Self-Hosting with Docker, HTTPS Reverse Proxy, and Encrypted Backups"
        ),
        "sso-ldap-passkeys-and-2fa": (
            "Single Sign-On (SSO), Active Directory / LDAP, Passkeys, and 2FA"
        ),
        "roles-permissions-and-guest-access": "Roles, Team Permissions, and Guest Access",
        "workspace-project-and-admin-settings": "Workspace, Project, and Admin Settings Guide",
        "system-health-and-troubleshooting": (
            "System Health Checks, Troubleshooting, and Database Integrity"
        ),
        "configuration-value-reference": (
            "Environment Variables, Docker Volumes, and Ports Reference"
        ),
    }
    for slug, expected_title in expected_stage4.items():
        assert slug in chapters, f"Missing Stage 4 slug '{slug}'"
        assert chapters[slug]["title"] == expected_title
        assert str(chapters[slug]["content"]).startswith(f"# {expected_title}")

    _, alias_map, parse_errors = load_manifest_data(manifest_path)
    assert not parse_errors
    stage4_aliases = {
        "production-promotion-and-backup-runbook": "self-hosting-docker-and-backups",
        "multi-card-authentication-studio": "sso-ldap-passkeys-and-2fa",
        "role-and-permission-matrix": "roles-permissions-and-guest-access",
        "studio-configuration-reference": "workspace-project-and-admin-settings",
        "admin-diagnostics-and-link-inspector-studio": "system-health-and-troubleshooting",
        "self-hosting": "self-hosting-docker-and-backups",
        "backups": "self-hosting-docker-and-backups",
        "docker": "self-hosting-docker-and-backups",
        "sso": "sso-ldap-passkeys-and-2fa",
        "oidc": "sso-ldap-passkeys-and-2fa",
        "ldap": "sso-ldap-passkeys-and-2fa",
        "passkeys": "sso-ldap-passkeys-and-2fa",
        "2fa": "sso-ldap-passkeys-and-2fa",
        "roles": "roles-permissions-and-guest-access",
        "permissions": "roles-permissions-and-guest-access",
        "guests": "roles-permissions-and-guest-access",
        "settings": "workspace-project-and-admin-settings",
        "health": "system-health-and-troubleshooting",
        "troubleshooting": "system-health-and-troubleshooting",
        "environment-variables-and-docker-reference": "configuration-value-reference",
        "env-vars": "configuration-value-reference",
        "volumes": "configuration-value-reference",
        "ports": "configuration-value-reference",
    }
    for alias, target in stage4_aliases.items():
        assert sync_wiki_bundle.resolve_slug_alias(alias, alias_map, chapters) == target


def test_sync_wiki_images_and_load_chapters(tmp_path: Path) -> None:
    """Verify image copying, fallback taxonomy inference, and Home ordering."""
    wiki_dir = tmp_path / "wiki"
    images_dir = wiki_dir / "images"
    images_dir.mkdir(parents=True)
    (images_dir / "shot.png").write_bytes(b"png")
    (images_dir / "diagram.svg").write_text("<svg/>", encoding="utf-8")
    (images_dir / "notes.txt").write_text("skip", encoding="utf-8")
    (images_dir / "nested").mkdir()

    public_dir = tmp_path / "public"
    copied = sync_wiki_bundle.sync_wiki_images(wiki_dir, public_dir)
    assert copied == 2
    assert (public_dir / "docs-images" / "shot.png").is_file()
    assert (public_dir / "docs-images" / "diagram.svg").is_file()
    assert not (public_dir / "docs-images" / "notes.txt").exists()

    (wiki_dir / "_Sidebar.md").write_text("- **Custom Track**\n", encoding="utf-8")
    (wiki_dir / "Home.md").write_text("# Home\n\nWelcome home.\n", encoding="utf-8")
    (wiki_dir / "Alpha-Guide.md").write_text("# [Guide] Alpha\n\nGuide body.\n", encoding="utf-8")
    (wiki_dir / "Beta-Arch.md").write_text("# [Architectural] Beta\n", encoding="utf-8")
    (wiki_dir / "Gamma-Info.md").write_text("No H1 heading here.\n", encoding="utf-8")

    chapters = sync_wiki_bundle.load_chapters_from_wiki(wiki_dir, {"alpha-guide": "Custom Track"})
    assert chapters[0]["slug"] == "home"
    slug_map = {c["slug"]: c for c in chapters}
    assert slug_map["alpha-guide"]["category"] == "guide"
    assert slug_map["alpha-guide"]["track"] == "Custom Track"
    assert slug_map["beta-arch"]["category"] == "architectural"
    assert slug_map["beta-arch"]["summary"].startswith("Documentation guide for")
    assert slug_map["gamma-info"]["category"] == "informational"
    assert slug_map["gamma-info"]["title"] == "Gamma Info"
    assert slug_map["configuration-value-reference"]["order"] == len(chapters)


def test_sidebar_ordering_and_config_slot(tmp_path: Path) -> None:
    """Verify _Sidebar.md reading-journey ordering, unlisted sorting, and config-ref slot."""
    wiki_dir = tmp_path / "wiki"
    wiki_dir.mkdir()
    (wiki_dir / "Home.md").write_text("# Welcome\n\nHome body.\n", encoding="utf-8")
    (wiki_dir / "Zebra-First.md").write_text("# Zebra First\n\nBody.\n", encoding="utf-8")
    (wiki_dir / "Alpha-Second.md").write_text("# Alpha Second\n\nBody.\n", encoding="utf-8")
    (wiki_dir / "Unlisted-One.md").write_text("# Unlisted One\n\nBody.\n", encoding="utf-8")
    (wiki_dir / "Unlisted-Two.md").write_text("# Unlisted Two\n\nBody.\n", encoding="utf-8")

    sidebar_categories = [
        {
            "name": "Stage 1",
            "chapters": [
                {"title": "Zebra", "file": "Zebra-First"},
                {"title": "Home Duplicate", "file": "Home"},
                {"title": "Missing Chapter", "file": "Does-Not-Exist"},
            ],
        },
        {
            "name": "Stage 2",
            "chapters": [
                {"title": "Env Reference", "file": "configuration-value-reference"},
                {"title": "Alpha", "file": "Alpha-Second"},
                {"title": "Alpha Duplicate", "file": "Alpha-Second"},
            ],
        },
    ]

    chapters = sync_wiki_bundle.load_chapters_from_wiki(
        wiki_dir,
        {"zebra-first": "Stage 1", "alpha-second": "Stage 2"},
        sidebar_categories,
    )
    assert [c["slug"] for c in chapters] == [
        "home",
        "zebra-first",
        "configuration-value-reference",
        "alpha-second",
        "unlisted-one",
        "unlisted-two",
    ]
    assert [c["order"] for c in chapters] == [1, 2, 3, 4, 5, 6]


def test_taxonomy_alias_resolution_and_bounded_cycles(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Verify CHAPTER_TAXONOMY lookup via _WIKI_SLUG_ALIAS_PAIRS and 8-hop cycle safety."""
    alias_map = {
        "auth": "multi-card-authentication-studio",
        "multi-card-authentication-studio": "sso-ldap-passkeys-and-2fa",
        "cyc-a": "cyc-b",
        "cyc-b": "cyc-a",
        "h0": "h1",
        "h1": "h2",
        "h2": "h3",
        "h3": "h4",
        "h4": "h5",
        "h5": "h6",
        "h6": "h7",
        "h7": "h8",
        "h8": "h9",
    }
    monkeypatch.setattr(
        sync_wiki_bundle,
        "_WIKI_SLUG_ALIAS_PAIRS",
        tuple(alias_map.items()),
    )

    resolved_sso = sync_wiki_bundle.resolve_slug_alias(
        "auth", alias_map, {"sso-ldap-passkeys-and-2fa"}
    )
    assert resolved_sso == "sso-ldap-passkeys-and-2fa"
    assert sync_wiki_bundle.resolve_slug_alias("cyc-a", alias_map, {"home"}) == "cyc-b"
    assert sync_wiki_bundle.resolve_slug_alias("h1", alias_map, {"h9"}) == "h9"
    assert sync_wiki_bundle.resolve_slug_alias("h0", alias_map, {"h9"}) == "h8"

    wiki_dir = tmp_path / "wiki"
    wiki_dir.mkdir()
    (wiki_dir / "Home.md").write_text("# Home\n\nBody.\n", encoding="utf-8")
    (wiki_dir / "SSO-LDAP-Passkeys-and-2FA.md").write_text(
        "# Single Sign-On and Passkeys\n\nBody.\n", encoding="utf-8"
    )
    sidebar = [
        {"name": "Stage 4", "chapters": [{"title": "SSO", "file": "auth"}]},
    ]
    chapters = sync_wiki_bundle.load_chapters_from_wiki(
        wiki_dir, {"sso-ldap-passkeys-and-2fa": "Stage 4"}, sidebar
    )
    slug_map = {c["slug"]: c for c in chapters}
    sso = slug_map["sso-ldap-passkeys-and-2fa"]
    assert sso["category"] == "guide"
    assert sso["track"] == "Self-Hosting, SSO & Administration"
    assert sso["subtrack"] == "SSO, LDAP & MFA"
    assert sso["audience"] == "Security & Identity Administrators"
    assert sso["order"] == 2

    # Forward alias lookup when a file keeps an alias slug that forwards to CHAPTER_TAXONOMY
    monkeypatch.setattr(
        sync_wiki_bundle,
        "_WIKI_SLUG_ALIAS_PAIRS",
        (("custom-alias", "custom-fields-and-calculated-metrics"),),
    )
    fwd_wiki = tmp_path / "fwd_wiki"
    fwd_wiki.mkdir()
    (fwd_wiki / "Custom-Alias.md").write_text("# Custom Fields Alias\n\nBody.\n", encoding="utf-8")
    fwd_chapters = sync_wiki_bundle.load_chapters_from_wiki(fwd_wiki, {})
    assert fwd_chapters[0]["slug"] == "custom-alias"
    assert fwd_chapters[0]["category"] == "guide"
    assert fwd_chapters[0]["subtrack"] == "Custom Fields & Formulas"


def test_path_safety_and_missing_images_branches(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Verify CLI path validation, symlink rejection, SVG safety, and no silent fallback."""
    monkeypatch.chdir(tmp_path)
    with pytest.raises(ValueError, match="Invalid --wiki-dir"):
        sync_wiki_bundle.sync_wiki("bad\x00path", str(tmp_path / "out.ts"))

    with pytest.raises(ValueError, match="escapes allowed roots"):
        sync_wiki_bundle.sync_wiki(str(tmp_path), "/etc/passwd")

    with pytest.raises(ValueError, match="Directory traversal"):
        sync_wiki_bundle.sync_wiki("../escape", str(tmp_path / "out.ts"))

    # tempfile.gettempdir() must NOT be implicitly allowed when cwd is elsewhere
    other_root = tmp_path / "workspace"
    other_root.mkdir()
    outside = tmp_path / "outside_dir"
    outside.mkdir()
    monkeypatch.chdir(other_root)
    with pytest.raises(ValueError, match="escapes allowed roots"):
        sync_wiki_bundle.sync_wiki(str(outside), str(other_root / "out.ts"), str(other_root / "p"))
    monkeypatch.chdir(tmp_path)

    # Silent repo-root fallback must NOT trigger when wiki/images is missing
    fake_repo = tmp_path / "fake_repo"
    fallback_imgs = fake_repo / "thumbs-up-kanban.wiki" / "images"
    fallback_imgs.mkdir(parents=True)
    (fallback_imgs / "should-not-copy.png").write_bytes(b"png")
    monkeypatch.setattr(sync_wiki_bundle, "_REPO_ROOT_ANCHOR", fake_repo)
    assert sync_wiki_bundle.sync_wiki_images(tmp_path / "no_images", tmp_path / "pub") == 0
    assert not (tmp_path / "pub" / "docs-images" / "should-not-copy.png").exists()

    no_sidebar_wiki = tmp_path / "no_sidebar_wiki"
    no_sidebar_wiki.mkdir()
    (no_sidebar_wiki / "Home.md").write_text("# Home\n\nBody.\n", encoding="utf-8")
    out_ts = tmp_path / "out.ts"
    sync_wiki_bundle.sync_wiki(str(no_sidebar_wiki), str(out_ts), str(tmp_path / "pub2"))
    assert out_ts.is_file()


def test_symlink_nofollow_and_svg_safety(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    """Reject symlinks across wiki inputs/outputs, validate SVGs, and enforce O_NOFOLLOW."""
    monkeypatch.chdir(tmp_path)
    outside = tmp_path / "outside_dir"
    outside.mkdir()
    outside_secret = tmp_path / "secret.md"
    outside_secret.write_text("# Secret\n", encoding="utf-8")
    fallback_imgs = tmp_path / "real_imgs"
    fallback_imgs.mkdir()
    (fallback_imgs / "img.png").write_bytes(b"png")

    sym_wiki = tmp_path / "sym_wiki"
    sym_wiki.symlink_to(outside)
    with pytest.raises(ValueError, match="Symlink refused"):
        sync_wiki_bundle.sync_wiki(str(sym_wiki), str(tmp_path / "out.ts"), str(tmp_path / "p"))

    wiki_sym_sb = tmp_path / "wiki_sym_sb"
    wiki_sym_sb.mkdir()
    (wiki_sym_sb / "_Sidebar.md").symlink_to(outside_secret)
    with pytest.raises(ValueError, match="Symlink refused"):
        sync_wiki_bundle.sync_wiki(str(wiki_sym_sb), str(tmp_path / "out.ts"), str(tmp_path / "p"))

    wiki_sym_md = tmp_path / "wiki_sym_md"
    wiki_sym_md.mkdir()
    (wiki_sym_md / "Home.md").symlink_to(outside_secret)
    with pytest.raises(ValueError, match="Symlink refused"):
        sync_wiki_bundle.load_chapters_from_wiki(wiki_sym_md, {})

    wiki_sym_imgs = tmp_path / "wiki_sym_imgs"
    wiki_sym_imgs.mkdir()
    (wiki_sym_imgs / "images").symlink_to(fallback_imgs)
    with pytest.raises(ValueError, match="Symlink refused"):
        sync_wiki_bundle.sync_wiki_images(wiki_sym_imgs, tmp_path / "p_sym")

    wiki_sym_file = tmp_path / "wiki_sym_file"
    (wiki_sym_file / "images").mkdir(parents=True)
    (wiki_sym_file / "images" / "bad.png").symlink_to(fallback_imgs / "img.png")
    with pytest.raises(ValueError, match="Symlink refused"):
        sync_wiki_bundle.sync_wiki_images(wiki_sym_file, tmp_path / "p_sym2")

    pub_sym_docs = tmp_path / "pub_sym_docs"
    pub_sym_docs.mkdir()
    (pub_sym_docs / "docs-images").symlink_to(fallback_imgs)
    good_img_wiki = tmp_path / "good_img_wiki"
    (good_img_wiki / "images").mkdir(parents=True)
    (good_img_wiki / "images" / "ok.png").write_bytes(b"png")
    with pytest.raises(ValueError, match="Symlink refused"):
        sync_wiki_bundle.sync_wiki_images(good_img_wiki, pub_sym_docs)

    pub_dest_sym = tmp_path / "pub_dest_sym"
    (pub_dest_sym / "docs-images").mkdir(parents=True)
    (pub_dest_sym / "docs-images" / "ok.png").symlink_to(outside_secret)
    with pytest.raises(ValueError, match="Symlink refused"):
        sync_wiki_bundle.sync_wiki_images(good_img_wiki, pub_dest_sym)


def test_svg_and_nofollow_edge_cases(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    """Validate SVG active-content rejection, safe SVG copy, and O_NOFOLLOW bounds."""
    monkeypatch.chdir(tmp_path)
    outside = tmp_path / "outside_dir"
    outside.mkdir()
    outside_secret = tmp_path / "secret.md"
    outside_secret.write_text("# Secret\n", encoding="utf-8")
    fallback_imgs = tmp_path / "real_imgs"
    fallback_imgs.mkdir()
    (fallback_imgs / "img.png").write_bytes(b"png")

    svg_wiki = tmp_path / "svg_wiki"
    (svg_wiki / "images").mkdir(parents=True)
    evil_svgs: list[tuple[str, bytes]] = [
        ("script.svg", b"<svg><script>alert(1)</script></svg>"),
        ("utf16.svg", "<svg><script>alert(1)</script></svg>".encode("utf-16")),
        ("ns.svg", b'<svg xmlns:svg="http://www.w3.org/2000/svg"><svg:script>1</svg:script></svg>'),
        (
            "ent.svg",
            b'<svg xmlns="http://www.w3.org/2000/svg"><a href="&#x6a;avascript:alert(1)"/></svg>',
        ),
        ("set.svg", b'<svg><set attributeName="onload" to="alert(1)"/></svg>'),
        ("on.svg", b'<svg onclick="alert(1)"/>'),
        ("dtd.svg", b'<!DOCTYPE svg [<!ENTITY x "1">]><svg/>'),
        ("badxml.svg", b"<svg><unclosed></svg>"),
        ("notsvg.svg", b"<html/>"),
        ("badutf8.svg", b"\x80\x81"),
        ("css.svg", b'<svg><style>rect{fill:url("https://evil.example/x")}</style></svg>'),
        ("styleattr.svg", b'<svg style="background:url(https://evil.example/x)"/>'),
    ]
    for name, payload in evil_svgs:
        svg_file = svg_wiki / "images" / name
        svg_file.write_bytes(payload)
        with pytest.raises(ValueError, match="Unsafe active content"):
            sync_wiki_bundle.sync_wiki_images(svg_wiki, tmp_path / "p_svg")
        svg_file.unlink()

    (svg_wiki / "images" / "clean.svg").write_text(
        '<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 10 10">'
        '<defs><linearGradient id="g"/></defs>'
        "<style>rect{fill:url(#g)}</style>"
        '<rect width="10" height="10" style="fill:url(#g)"/>'
        '<a href="#g"><circle cx="5" cy="5" r="2"/></a></svg>',
        encoding="utf-8",
    )
    assert sync_wiki_bundle.sync_wiki_images(svg_wiki, tmp_path / "p_svg_ok") == 1
    assert (tmp_path / "p_svg_ok" / "docs-images" / "clean.svg").is_file()

    sym_out = tmp_path / "out_link.ts"
    sym_out.symlink_to(outside_secret)
    no_sidebar_wiki = tmp_path / "ok_wiki"
    no_sidebar_wiki.mkdir()
    (no_sidebar_wiki / "Home.md").write_text("# Home\n\nBody.\n", encoding="utf-8")
    with pytest.raises(ValueError, match="Symlink refused"):
        sync_wiki_bundle.sync_wiki(str(no_sidebar_wiki), str(sym_out), str(tmp_path / "pub2"))


def test_nofollow_and_gitdir_edge_cases(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    """Verify O_NOFOLLOW bounds, atomic temp cleanup, and gitdir symlink/format rejection."""
    monkeypatch.chdir(tmp_path)
    outside = tmp_path / "outside_dir"
    outside.mkdir()
    outside_secret = tmp_path / "secret.md"
    outside_secret.write_text("# Secret\n", encoding="utf-8")
    fallback_imgs = tmp_path / "real_imgs"
    fallback_imgs.mkdir()
    (fallback_imgs / "img.png").write_bytes(b"png")

    # PNG dimension reader skips symlinks and non-regular files cleanly
    sym_png = tmp_path / "sym.png"
    sym_png.symlink_to(fallback_imgs / "img.png")
    assert sync_wiki_bundle.parse_png_dimensions(sym_png) is None
    assert sync_wiki_bundle.parse_png_dimensions(fallback_imgs) is None

    # Oversized read and non-regular read rejected by _read_bytes_nofollow
    with pytest.raises(ValueError, match="Non-regular file"):
        sync_wiki_bundle._read_bytes_nofollow(fallback_imgs, label="dir", max_bytes=1024)  # noqa: SLF001
    with pytest.raises(ValueError, match="exceeds maximum size"):
        sync_wiki_bundle._read_bytes_nofollow(outside_secret, label="big", max_bytes=2)  # noqa: SLF001

    # Symlink parent rejected by _reject_symlink_path
    sym_parent = tmp_path / "sym_parent"
    sym_parent.symlink_to(outside)
    with pytest.raises(ValueError, match="Symlink parent directory refused"):
        sync_wiki_bundle._reject_symlink_path(sym_parent / "x.md", label="test")  # noqa: SLF001

    # Symlinked .git file ignored by git_common_repo_root
    sym_git_dir = tmp_path / "sym_git_repo"
    sym_git_dir.mkdir()
    (sym_git_dir / ".git").symlink_to(outside_secret)
    assert sync_wiki_bundle.git_common_repo_root(sym_git_dir) is None

    # Non-gitdir .git file returns None
    plain_git_dir = tmp_path / "plain_git_repo"
    plain_git_dir.mkdir()
    (plain_git_dir / ".git").write_text("not-a-gitdir\n", encoding="utf-8")
    assert sync_wiki_bundle.git_common_repo_root(plain_git_dir) is None

    # ELOOP in _read_bytes_nofollow and _read_png_header OSError
    real_open = os.open

    def raise_eloop(*_a: object, **_kw: object) -> int:
        raise OSError(errno.ELOOP, "Too many levels of symbolic links")

    monkeypatch.setattr(os, "open", raise_eloop)
    with pytest.raises(ValueError, match="Symlink refused"):
        sync_wiki_bundle._read_bytes_nofollow(outside_secret, label="eloop", max_bytes=1024)  # noqa: SLF001
    assert sync_wiki_bundle.parse_png_dimensions(fallback_imgs / "img.png") is None
    monkeypatch.setattr(os, "open", real_open)

    # _write_bytes_nofollow_atomic cleans up temp file when replace fails
    bad_parent_target = tmp_path / "bad_replace_dir"
    bad_parent_target.mkdir()
    with pytest.raises(IsADirectoryError):
        sync_wiki_bundle._write_bytes_nofollow_atomic(bad_parent_target, b"x", label="bad")  # noqa: SLF001
    assert list(tmp_path.glob(".*.tmp")) == []

    # Invalid gitdir target (does not match .git/worktrees/*)
    other_git_dir = tmp_path / "other_git_repo"
    other_git_dir.mkdir()
    (other_git_dir / ".git").write_text(f"gitdir: {outside}\n", encoding="utf-8")
    assert sync_wiki_bundle.git_common_repo_root(other_git_dir) is None


def test_generate_manifest_ts_category_merging() -> None:
    """Verify generate_manifest_ts handles both Track 2 append and new track creation."""
    chapters = [
        {
            "slug": "home",
            "title": "Home",
            "category": "informational",
            "track": "Overview",
            "subtrack": "Overview",
            "audience": "All",
            "order": 1,
            "summary": "Home summary",
            "sections": [],
            "content": "# Home",
        },
        {
            "slug": "extra-ref",
            "title": "Extra Ref",
            "category": "informational",
            "track": "Feature & Field Reference",
            "subtrack": "General",
            "audience": "Devs",
            "order": 2,
            "summary": "Extra summary",
            "sections": [],
            "content": "# Extra Ref",
        },
    ]
    sidebar_with_track2 = [
        {
            "name": "Track 2: Feature & Field Reference",
            "chapters": [
                {"title": "Home", "file": "Home"},
                {"title": "Missing", "file": "Does-Not-Exist"},
            ],
        },
        {"name": "Empty Cat", "chapters": [{"title": "Ghost", "file": "Ghost"}]},
    ]
    ts_track2 = sync_wiki_bundle.generate_manifest_ts(
        chapters, {"docs-home": "home"}, sidebar_with_track2
    )
    assert "export const WIKI_CHAPTERS: WikiChapter[]" in ts_track2
    assert '"extra-ref"' in ts_track2
    assert '"docs-home": "home"' in ts_track2
    assert "const maxHops = 8;" in ts_track2
    assert "visited.has(nextSlug)" in ts_track2

    ts_no_sidebar = sync_wiki_bundle.generate_manifest_ts(chapters, {}, None)
    assert '"Overview"' in ts_no_sidebar


def test_sync_wiki_end_to_end_and_cli_main(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    """Verify sync_wiki error exit on missing dir and full CLI execution via main()."""
    monkeypatch.chdir(tmp_path)
    with pytest.raises(SystemExit) as exc_info:
        sync_wiki_bundle.sync_wiki(
            str(tmp_path / "missing_wiki"),
            str(tmp_path / "out.ts"),
            str(tmp_path / "pub"),
        )
    assert exc_info.value.code == 1

    wiki_dir = tmp_path / "valid_wiki"
    (wiki_dir / "images").mkdir(parents=True)
    (wiki_dir / "images" / "test.webp").write_bytes(b"webp")
    (wiki_dir / "_Sidebar.md").write_text("- **Overview**\n  - [Home](Home.md)\n", encoding="utf-8")
    (wiki_dir / "Home.md").write_text("# Home\n\nOverview text.\n", encoding="utf-8")

    out_ts = tmp_path / "generated" / "wikiManifest.ts"
    pub_dir = tmp_path / "public"
    monkeypatch.setattr(
        sys,
        "argv",
        [
            "sync_wiki_bundle.py",
            "--wiki-dir",
            str(wiki_dir),
            "--out-file",
            str(out_ts),
            "--public-dir",
            str(pub_dir),
        ],
    )
    sync_wiki_bundle.main()
    captured = capsys.readouterr()
    assert "Successfully synchronized" in captured.out
    assert out_ts.is_file()
    assert (pub_dir / "docs-images" / "test.webp").is_file()


def _make_png_header(
    width: int,
    height: int,
    *,
    signature: bytes = b"\x89PNG\r\n\x1a\n",
    chunk_len: int = 13,
    chunk_type: bytes = b"IHDR",
) -> bytes:
    """Build a synthetic 24+ byte PNG header for unit testing parse_png_dimensions."""
    ihdr = struct.pack(">I4sII", chunk_len, chunk_type, width, height)
    return signature + ihdr + b"\x08\x06\x00\x00\x00"


def test_parse_png_dimensions_and_collect_image_dimensions(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Verify pure-stdlib PNG IHDR parser handles valid, malformed, non-PNG, and missing files."""
    docs_images = tmp_path / "docs-images"
    docs_images.mkdir()

    valid_a = docs_images / "01-board.png"
    valid_a.write_bytes(_make_png_header(1440, 900))

    valid_b = docs_images / "02-mobile.PNG"
    valid_b.write_bytes(_make_png_header(390, 844))

    bad_magic = docs_images / "03-not-png.png"
    bad_magic.write_bytes(_make_png_header(800, 600, signature=b"GIF89a\x00\x00"))

    truncated = docs_images / "04-truncated.png"
    truncated.write_bytes(b"\x89PNG\r\n\x1a\nshort")

    non_ihdr = docs_images / "05-non-ihdr.png"
    non_ihdr.write_bytes(_make_png_header(640, 480, chunk_type=b"tEXt"))

    bad_len = docs_images / "06-bad-len.png"
    bad_len.write_bytes(_make_png_header(640, 480, chunk_len=12))

    zero_dim = docs_images / "07-zero-dim.png"
    zero_dim.write_bytes(_make_png_header(0, 480))

    non_png_ext = docs_images / "diagram.svg"
    non_png_ext.write_text("<svg viewBox='0 0 100 100'/>", encoding="utf-8")

    (docs_images / "subdir.png").mkdir()

    assert sync_wiki_bundle.parse_png_dimensions(valid_a) == {"width": 1440, "height": 900}
    assert sync_wiki_bundle.parse_png_dimensions(bad_magic) is None
    assert sync_wiki_bundle.parse_png_dimensions(truncated) is None
    assert sync_wiki_bundle.parse_png_dimensions(non_ihdr) is None
    assert sync_wiki_bundle.parse_png_dimensions(bad_len) is None
    assert sync_wiki_bundle.parse_png_dimensions(zero_dim) is None
    assert sync_wiki_bundle.parse_png_dimensions(tmp_path / "missing.png") is None
    assert sync_wiki_bundle.collect_image_dimensions(tmp_path / "no-such-dir") == {}

    collected = sync_wiki_bundle.collect_image_dimensions(docs_images)
    assert collected == {
        "01-board.png": {"width": 1440, "height": 900},
        "02-mobile.PNG": {"width": 390, "height": 844},
    }

    # End-to-end sync_wiki emits IMAGE_DIMENSIONS in generated wikiManifest.ts
    monkeypatch.chdir(tmp_path)
    wiki_dir = tmp_path / "wiki_img"
    (wiki_dir / "images").mkdir(parents=True)
    (wiki_dir / "images" / "hero.png").write_bytes(_make_png_header(1280, 720))
    (wiki_dir / "images" / "corrupt.png").write_bytes(b"not-a-png")
    (wiki_dir / "Home.md").write_text("# Home\n\n![Hero](images/hero.png)\n", encoding="utf-8")

    out_ts = tmp_path / "wikiManifest.ts"
    pub_dir = tmp_path / "public_img"
    sync_wiki_bundle.sync_wiki(str(wiki_dir), str(out_ts), str(pub_dir))

    ts_text = out_ts.read_text(encoding="utf-8")
    dim_match = re.search(
        r"export const IMAGE_DIMENSIONS: "
        r"Record<string, \{ width: number; height: number \}> = (\{.*?\});",
        ts_text,
        re.DOTALL,
    )
    assert dim_match is not None
    parsed_dims = json.loads(dim_match.group(1))
    assert parsed_dims == {"hero.png": {"width": 1280, "height": 720}}


def test_live_public_docs_images_have_positive_dimensions() -> None:
    """Assert live kanban/web/public/docs-images/*.png parse cleanly with positive dimensions."""
    repo_root = Path(__file__).resolve().parents[2]
    public_images = repo_root / "kanban" / "web" / "public" / "docs-images"
    dims = sync_wiki_bundle.collect_image_dimensions(public_images)
    png_files = sorted(p.name for p in public_images.glob("*.png") if p.is_file())
    assert len(png_files) >= 70
    assert sorted(dims.keys()) == png_files
    for name, entry in dims.items():
        assert entry["width"] > 0, f"Non-positive width for {name}: {entry}"
        assert entry["height"] > 0, f"Non-positive height for {name}: {entry}"


def test_worktree_git_common_repo_root_detection(tmp_path: Path) -> None:
    """Verify _git_common_repo_root and _detect_default_wiki_dir resolve linked git worktrees."""
    main_repo = tmp_path / "main_repo"
    worktree_gitdir = main_repo / ".git" / "worktrees" / "wt-docs"
    worktree_gitdir.mkdir(parents=True)
    main_wiki = main_repo / "thumbs-up-kanban.wiki"
    main_wiki.mkdir()

    wt_dir = tmp_path / "worktrees" / "wt-docs"
    wt_dir.mkdir(parents=True)
    (wt_dir / ".git").write_text(f"gitdir: {worktree_gitdir}\n", encoding="utf-8")

    assert sync_wiki_bundle.git_common_repo_root(wt_dir) == main_repo.resolve()
    assert sync_wiki_bundle.detect_default_wiki_dir(wt_dir) == str(main_wiki.resolve())
    assert sync_wiki_bundle.git_common_repo_root(tmp_path) is None
