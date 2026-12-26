"""Automated documentation taxonomy, title classification, and #anchor audit gate (KAN-607)."""

from __future__ import annotations

import argparse
import ast
import json
import os
import re
import sys
from pathlib import Path
from typing import TYPE_CHECKING, Any

if TYPE_CHECKING:
    from scripts.sync_wiki_bundle import (
        _WIKI_SLUG_ALIAS_PAIRS,
        build_config_chapter,
        detect_default_wiki_dir,
    )
else:
    try:
        from scripts.sync_wiki_bundle import (
            _WIKI_SLUG_ALIAS_PAIRS,
            build_config_chapter,
            detect_default_wiki_dir,
        )
    except ModuleNotFoundError:  # pragma: no cover - direct script execution fallback
        from sync_wiki_bundle import (
            _WIKI_SLUG_ALIAS_PAIRS,
            build_config_chapter,
            detect_default_wiki_dir,
        )

DEFAULT_WIKI_DIR = detect_default_wiki_dir(Path(__file__).resolve().parents[1])
DEFAULT_MANIFEST_PATH = "kanban/web/src/features/docs-center/wikiManifest.ts"
DEFAULT_WEB_SRC_DIR = "kanban/web/src"
DEFAULT_PROBLEMS_PATH = "kanban/api/problems.py"

MAX_ALIAS_HOPS = 8
FORBIDDEN_DASHES = {"\u2014": "U+2014 (em-dash)", "\u2013": "U+2013 (en-dash)"}
VALID_CATEGORIES = {"guide", "informational", "architectural"}
VALID_PREFIXES = ("# [Guide] ", "# [Informational] ", "# [Architectural] ")
VALID_TITLE_PREFIXES = ("[Guide] ", "[Informational] ", "[Architectural] ")
TITLE_PREFIX_PATTERN = re.compile(
    r"^\[(Guide|Informational|Architectural)\](?:\s+|$)",
    re.IGNORECASE,
)
EXEMPT_WIKI_FILES = {"Home.md", "_Sidebar.md", "_Footer.md"}

# Internal docs-center files that build chapter/section navigation routes dynamically,
# plus PromotedStickyStub which links to dynamic workspace wiki pages (/docs/:pageId).
DYNAMIC_DOCS_EXEMPT_FILES = {
    "DocMarkdownViewer.tsx",
    "DocsCenterPage.tsx",
    "HelpDrawer.tsx",
    "docsService.ts",
    "wikiManifest.ts",
    "PromotedStickyStub.tsx",
}

# Route patterns or static prefixes that are not help section links.
NON_HELP_DOCS_LITERALS = {"/docs", "/docs/", "/docs/:slug", "/docs-images/"}


def slugify_anchor(text: str) -> str:
    """Generate a clean URL-safe anchor slug matching DocMarkdownViewer and sync_wiki_bundle."""
    clean = re.sub(r"\[.*?\]\(.*?\)", "", text)
    clean = re.sub(r"`([^`]*)`", r"\1", clean)
    clean = re.sub(r"^[0-9]+\.\s*", "", clean.strip())
    clean = clean.lower().strip()
    clean = re.sub(r"[^a-z0-9\s_-]", "", clean)
    clean = re.sub(r"[\s_]+", "-", clean)
    return clean.strip("-") or "section"


def slugify_gfm_anchor(text: str) -> str:
    """Generate a GitHub Flavored Markdown (github-slugger) anchor slug from heading text."""
    clean = re.sub(r"\[([^\]]*)\]\([^)]*\)", r"\1", text)
    clean = clean.replace("`", "").strip().lower()
    clean = re.sub(r"[^a-z0-9\s_-]", "", clean)
    clean = clean.replace(" ", "-")
    return clean.strip("-") or "section"


def _strip_heading_decorations(raw_heading: str) -> str:
    """Strip inline HTML anchor tags and trailing (`#...`) suffixes identically to renderer."""
    cleaned = re.sub(
        r'<a\s+(?:id|name)=["\'][^"\']*["\']\s*>\s*</a>',
        "",
        raw_heading,
        flags=re.IGNORECASE,
    )
    return re.sub(r"\s*\(`#[^`]+`\)$", "", cleaned).strip()


def extract_renderer_anchors(content: str) -> set[str]:
    """Extract exact deduplicated heading IDs produced by DocMarkdownViewer.tsx."""
    normalized = content.replace("\r\n", "\n")
    normalized = re.sub(
        r'<a\s+(?:id|name)=["\'][^"\']*["\']\s*>\s*</a>',
        "",
        normalized,
        flags=re.IGNORECASE,
    )
    normalized = re.sub(r"<!--[\s\S]*?-->", "", normalized)

    anchors: set[str] = set()
    seen_counts: dict[str, int] = {}
    in_code_block = False
    fence_char: str | None = None
    fence_len = 0

    for line in normalized.split("\n"):
        trimmed = line.strip()
        if in_code_block:
            close_match = re.match(r"^(`{3,}|~{3,})\s*$", trimmed)
            if (
                close_match
                and fence_char is not None
                and close_match.group(1).startswith(fence_char)
                and len(close_match.group(1)) >= fence_len
            ):
                in_code_block = False
                fence_char = None
                fence_len = 0
            continue

        open_match = re.match(r"^(`{3,}|~{3,})(.*)$", trimmed)
        if open_match:
            marker = open_match.group(1)
            info = open_match.group(2).strip()
            if not marker.startswith("`") or "`" not in info:
                in_code_block = True
                fence_char = "~" if marker.startswith("~") else "`"
                fence_len = len(marker)
                continue

        heading_match = re.match(r"^(#{1,6})\s+(.+)$", trimmed)
        if heading_match:
            raw_heading = _strip_heading_decorations(heading_match.group(2))
            base = slugify_anchor(raw_heading)
            prev = seen_counts.get(base, 0)
            seen_counts[base] = prev + 1
            anchor_id = base if prev == 0 else f"{base}-{prev + 1}"
            anchors.add(anchor_id)

    return anchors


def extract_wiki_anchors(content: str) -> set[str]:
    """Extract all heading and anchor IDs (renderer + GFM + HTML anchors) for wiki .md links."""
    anchors = extract_renderer_anchors(content)
    for line in content.splitlines():
        heading_match = re.match(r"^(#{1,6})\s+(.+)$", line)
        if heading_match:
            raw_heading = _strip_heading_decorations(heading_match.group(2))
            for slug in (slugify_anchor(raw_heading), slugify_gfm_anchor(raw_heading)):
                if slug:
                    anchors.add(slug)
        for anchor_match in re.finditer(r'<a\s+(?:id|name)=["\']([^"\']+)["\']', line):
            anchors.add(anchor_match.group(1).lower().strip("-"))
    return anchors


def load_manifest_data(
    manifest_path: Path,
) -> tuple[list[dict[str, Any]], dict[str, str], list[str]]:
    """Parse WIKI_CHAPTERS and SLUG_ALIASES directly from committed wikiManifest.ts."""
    violations: list[str] = []
    if not manifest_path.is_file():
        return [], {}, [f"Manifest file not found: {manifest_path}"]

    content = manifest_path.read_text(encoding="utf-8")
    chapters_match = re.search(
        r"export const WIKI_CHAPTERS: WikiChapter\[\] = (\[.*?\]);",
        content,
        re.DOTALL,
    )
    if not chapters_match:
        return (
            [],
            {},
            [f"{manifest_path.name}: Failed to locate WIKI_CHAPTERS array in manifest"],
        )

    try:
        chapters = json.loads(chapters_match.group(1))
    except (json.JSONDecodeError, ValueError) as exc:
        return [], {}, [f"{manifest_path.name}: Failed to parse WIKI_CHAPTERS JSON: {exc}"]

    slug_aliases: dict[str, str] = {}
    aliases_match = re.search(
        r"export const SLUG_ALIASES: Record<string, string> = (\{.*?\});",
        content,
        re.DOTALL,
    )
    if aliases_match:
        try:
            parsed_aliases = json.loads(aliases_match.group(1))
            if isinstance(parsed_aliases, dict):
                slug_aliases = {
                    str(k).lower().strip(): str(v).lower().strip()
                    for k, v in parsed_aliases.items()
                }
        except (json.JSONDecodeError, ValueError) as exc:
            violations.append(f"{manifest_path.name}: Failed to parse SLUG_ALIASES JSON: {exc}")

    return chapters, slug_aliases, violations


def resolve_alias_slug(
    slug: str,
    slug_aliases: dict[str, str],
    known_slugs: set[str] | dict[str, Any],
    *,
    max_hops: int = MAX_ALIAS_HOPS,
) -> str:
    """Resolve a chapter slug through up to max_hops transitive aliases with cycle detection."""
    current = slug.lower().strip()
    visited = {current}
    for _ in range(max_hops):
        if current in known_slugs:
            return current
        next_slug = slug_aliases.get(current, "").lower().strip()
        if not next_slug or next_slug in visited:
            return current
        visited.add(next_slug)
        current = next_slug
    return current


def _apply_transitive_slug_aliases(
    chapter_anchors: dict[str, set[str]],
    slug_aliases: dict[str, str],
) -> dict[str, set[str]]:
    """Populate chapter_anchors for every alias resolving within MAX_ALIAS_HOPS hops."""
    canonical_slugs = set(chapter_anchors)
    for alias in slug_aliases:
        if alias in canonical_slugs:
            continue
        resolved = resolve_alias_slug(alias, slug_aliases, canonical_slugs)
        if resolved in canonical_slugs:
            chapter_anchors[alias] = chapter_anchors[resolved]
    return chapter_anchors


def build_manifest_chapter_anchors_map(manifest_path: Path) -> dict[str, set[str]]:
    """Build strict chapter slug -> exact DocMarkdownViewer heading IDs map from wikiManifest.ts."""
    chapters, slug_aliases, _ = load_manifest_data(manifest_path)
    chapter_anchors: dict[str, set[str]] = {}
    for ch in chapters:
        slug = str(ch.get("slug", "")).lower().strip()
        if not slug:
            continue
        chapter_anchors[slug] = extract_renderer_anchors(str(ch.get("content", "")))

    return _apply_transitive_slug_aliases(chapter_anchors, slug_aliases)


def check_wiki_chapters_taxonomy(
    wiki_dir: Path,
    *,
    forbid_title_prefixes: bool = True,
) -> list[str]:
    """Assert every wiki chapter has a non-empty H1 and optionally forbid bracketed prefixes."""
    violations: list[str] = []
    md_files = sorted(wiki_dir.glob("*.md"))
    if not md_files:
        violations.append(f"No markdown files found in wiki directory: {wiki_dir}")
        return violations

    for md_file in md_files:
        if md_file.name in {"_Sidebar.md", "_Footer.md"}:
            continue

        content = md_file.read_text(encoding="utf-8")
        h1_line = ""
        for line in content.splitlines():
            if line.startswith("# "):
                h1_line = line.strip()
                break

        h1_title = h1_line[2:].strip() if h1_line.startswith("# ") else ""
        if not h1_line or not h1_title:
            violations.append(f"{md_file.name}: Missing H1 title heading (# <Title>)")
            continue

        if forbid_title_prefixes:
            if TITLE_PREFIX_PATTERN.match(h1_title):
                violations.append(
                    f"{md_file.name}: H1 title must not start with bracketed prefix "
                    "'[Guide]', '[Informational]', or '[Architectural]'. "
                    f"Found: '{h1_line}'"
                )
        elif not TITLE_PREFIX_PATTERN.sub("", h1_title).strip():
            violations.append(f"{md_file.name}: Missing H1 title heading (# <Title>)")

    return violations


def _validate_manifest_sections(
    slug: str,
    sections: object,
    content: str,
) -> list[str]:
    """Verify every manifest section id resolves to a rendered heading in chapter content."""
    if not isinstance(sections, list) or not content:
        return []
    violations: list[str] = []
    rendered_anchors = extract_renderer_anchors(content)
    for sec in sections:
        if isinstance(sec, dict):
            sec_id = str(sec.get("id", "")).strip()
            if sec_id and sec_id not in rendered_anchors:
                violations.append(
                    f"Chapter '{slug}': Manifest section id '#{sec_id}' does not match "
                    "any rendered heading in chapter content"
                )
    return violations


def _validate_manifest_chapter(
    ch: dict[str, Any],
    *,
    forbid_title_prefixes: bool = True,
) -> list[str]:
    """Validate metadata fields, title classification, and section anchor parity for one chapter."""
    violations: list[str] = []
    slug = str(ch.get("slug", ""))
    title = str(ch.get("title", "")).strip()
    category = str(ch.get("category", ""))

    if not title or (not forbid_title_prefixes and not TITLE_PREFIX_PATTERN.sub("", title).strip()):
        violations.append(f"Chapter '{slug}': Missing non-empty title")
    elif forbid_title_prefixes and TITLE_PREFIX_PATTERN.match(title):
        violations.append(
            f"Chapter '{slug}': Title must not start with '[Guide]', '[Informational]', "
            f"or '[Architectural]'. Found: '{title}'"
        )

    if category not in VALID_CATEGORIES:
        violations.append(
            f"Chapter '{slug}': Invalid category '{category}'; "
            f"category must be one of {VALID_CATEGORIES}"
        )

    required_fields: tuple[str, ...] = (
        ("track", "audience") if slug == "home" else ("track", "subtrack", "audience")
    )

    violations.extend(
        f"Chapter '{slug}': Missing required '{field_name}' metadata"
        for field_name in required_fields
        if not str(ch.get(field_name, ""))
    )

    violations.extend(
        _validate_manifest_sections(slug, ch.get("sections"), str(ch.get("content", "")))
    )
    return violations


def check_manifest_taxonomy(
    manifest_path: Path,
    *,
    forbid_title_prefixes: bool = True,
) -> list[str]:
    """Assert every WIKI_CHAPTERS entry has valid classification title, metadata, and sections."""
    chapters, _, violations = load_manifest_data(manifest_path)
    if violations:
        return violations

    for ch in chapters:
        violations.extend(
            _validate_manifest_chapter(ch, forbid_title_prefixes=forbid_title_prefixes)
        )

    return violations


def check_wiki_manifest_sync(wiki_dir: Path, manifest_path: Path) -> list[str]:
    """Verify wiki markdown files match committed wikiManifest.ts content when wiki_dir exists."""
    violations: list[str] = []
    chapters, _, parse_errors = load_manifest_data(manifest_path)
    if parse_errors:
        return parse_errors

    manifest_by_slug = {
        str(ch.get("slug", "")).lower(): str(ch.get("content", "")) for ch in chapters
    }
    for md_file in sorted(wiki_dir.glob("*.md")):
        if md_file.stem.startswith("_"):
            continue
        slug = md_file.stem.lower()
        raw_text = md_file.read_text(encoding="utf-8")
        sanitized = raw_text.replace("\u2014", "-").replace("\u2013", "-")
        if slug not in manifest_by_slug:
            violations.append(
                f"Wiki sync drift: '{md_file.name}' is missing from {manifest_path.name} "
                "(run scripts/sync_wiki_bundle.py)"
            )
        elif manifest_by_slug[slug] != sanitized:
            violations.append(
                f"Wiki sync drift: '{md_file.name}' content differs from {manifest_path.name} "
                "(run scripts/sync_wiki_bundle.py)"
            )

    return violations


def build_wiki_chapter_anchors_map(
    wiki_dir: Path,
    slug_aliases: dict[str, str] | None = None,
) -> dict[str, set[str]]:
    """Build a map of lowercase chapter slug -> set of lowercase anchor IDs from wiki .md files."""
    chapter_anchors: dict[str, set[str]] = {}
    for md_file in wiki_dir.glob("*.md"):
        slug = md_file.stem.lower()
        file_content = md_file.read_text(encoding="utf-8")
        chapter_anchors[slug] = extract_wiki_anchors(file_content)

    if "configuration-value-reference" not in chapter_anchors:
        synthetic_cfg = build_config_chapter(len(chapter_anchors) + 1)
        chapter_anchors["configuration-value-reference"] = extract_wiki_anchors(
            str(synthetic_cfg.get("content", ""))
        )

    effective_aliases = (
        {k.lower().strip(): v.lower().strip() for k, v in _WIKI_SLUG_ALIAS_PAIRS}
        if slug_aliases is None
        else {k.lower().strip(): v.lower().strip() for k, v in slug_aliases.items()}
    )
    return _apply_transitive_slug_aliases(chapter_anchors, effective_aliases)


def _strip_code_from_markdown(content: str) -> str:
    """Strip fenced code blocks and inline code spans before scanning Markdown links."""
    out_lines: list[str] = []
    in_code_block = False
    fence_char: str | None = None
    fence_len = 0
    for line in content.splitlines():
        trimmed = line.strip()
        if in_code_block:
            close_match = re.match(r"^(`{3,}|~{3,})\s*$", trimmed)
            if (
                close_match
                and fence_char is not None
                and close_match.group(1).startswith(fence_char)
                and len(close_match.group(1)) >= fence_len
            ):
                in_code_block = False
                fence_char = None
                fence_len = 0
            continue
        open_match = re.match(r"^(`{3,}|~{3,})(.*)$", trimmed)
        if open_match:
            marker = open_match.group(1)
            info = open_match.group(2).strip()
            if not marker.startswith("`") or "`" not in info:
                in_code_block = True
                fence_char = "~" if marker.startswith("~") else "`"
                fence_len = len(marker)
                continue
        out_lines.append(re.sub(r"(`+)([^`]*?)\1", "", line))
    return "\n".join(out_lines)


def check_internal_wiki_links(wiki_dir: Path, chapter_anchors: dict[str, set[str]]) -> list[str]:
    """Verify all internal markdown links and #anchors in wiki files resolve cleanly."""
    violations: list[str] = []
    link_pattern = re.compile(r"\[([^\]]+)\]\(([^)]+)\)")

    for md_file in sorted(wiki_dir.glob("*.md")):
        content = _strip_code_from_markdown(md_file.read_text(encoding="utf-8"))
        current_slug = md_file.stem.lower()

        for text, raw_link in link_pattern.findall(content):
            clean_link = raw_link.strip()
            if clean_link.startswith(("http://", "https://", "mailto:", "images/")):
                continue

            if clean_link.startswith("#"):
                anchor = clean_link[1:].lower().strip("-")
                if anchor and anchor not in chapter_anchors.get(current_slug, set()):
                    violations.append(
                        f"{md_file.name}: Broken local anchor '{clean_link}' "
                        f"in link '[{text}]({clean_link})'"
                    )
                continue

            target_part = clean_link.split("?")[0]
            if "#" in target_part:
                target_file, anchor = target_part.split("#", 1)
            else:
                target_file = target_part
                anchor = None

            target_slug = target_file.removesuffix(".md").lower()
            if not target_slug:
                target_slug = current_slug

            if target_slug not in chapter_anchors:
                violations.append(
                    f"{md_file.name}: Broken internal link target '{clean_link}' "
                    f"in link '[{text}]({clean_link})'"
                )
            elif anchor and anchor.lower().strip("-") not in chapter_anchors[target_slug]:
                violations.append(
                    f"{md_file.name}: Broken anchor '#{anchor}' on target '{target_slug}' "
                    f"in link '[{text}]({clean_link})'"
                )

    return violations


def _find_jsx_tag_end(content: str, start: int) -> int:
    """Return index of closing '>' for a JSX opening tag starting after '<TagName'."""
    depth = 0
    in_str: str | None = None
    j = start
    length = len(content)
    while j < length:
        ch = content[j]
        if in_str is not None:
            if ch == "\\" and in_str != "`":
                j += 2
                continue
            if ch == in_str:
                in_str = None
        elif ch in ("'", '"', "`"):
            in_str = ch
        elif ch == "{":
            depth += 1
        elif ch == "}":
            depth = max(0, depth - 1)
        elif ch == ">" and depth == 0:
            break
        j += 1
    return j


def _scan_jsx_tags(content: str, tag_name: str) -> list[tuple[int, str]]:
    """Scan balanced JSX opening tags for tag_name, returning (line_number, tag_source)."""
    results: list[tuple[int, str]] = []
    needle = f"<{tag_name}"
    pos = 0
    length = len(content)

    while True:
        idx = content.find(needle, pos)
        if idx == -1:
            break
        after_idx = idx + len(needle)
        if after_idx < length and (content[after_idx].isalnum() or content[after_idx] == "_"):
            pos = after_idx
            continue

        end_idx = _find_jsx_tag_end(content, after_idx)
        line_no = content[:idx].count("\n") + 1
        results.append((line_no, content[idx : end_idx + 1]))
        pos = end_idx + 1

    return results


def _validate_single_code_doc_link(
    raw_link: str,
    location: str,
    chapter_anchors: dict[str, set[str]],
) -> list[str]:
    """Validate that a /docs link has a verified chapter slug AND verified #header-anchor."""
    violations: list[str] = []
    trimmed = raw_link.strip()

    if "${" in trimmed:
        violations.append(f"{location}: Unverified dynamic documentation link '{trimmed}'")
        return violations

    if not trimmed.startswith("/docs/"):
        violations.append(
            f"{location}: Documentation link must use '/docs/<chapter>#<anchor>' format; "
            f"found '{trimmed}'"
        )
        return violations

    rest = trimmed[len("/docs/") :]
    if "#" not in rest:
        violations.append(
            f"{location}: Whole-page documentation link missing '#<header-anchor>': '{trimmed}'"
        )
        return violations

    target_slug, anchor = rest.split("#", 1)
    norm_slug = target_slug.lower().strip()
    norm_anchor = slugify_anchor(anchor) if anchor.strip() else ""

    if not norm_slug or norm_slug not in chapter_anchors:
        violations.append(
            f"{location}: Unknown documentation chapter '{norm_slug}' in link '{trimmed}'"
        )
    elif not anchor.strip():
        violations.append(f"{location}: Empty section anchor in link '{trimmed}'")
    elif norm_anchor not in chapter_anchors[norm_slug]:
        violations.append(
            f"{location}: Unknown anchor '#{anchor}' in chapter '{norm_slug}' in link '{trimmed}'"
        )
    return violations


def _is_test_source_path(file_path: Path) -> bool:
    """Return True if a TypeScript/TSX file is a test or story fixture."""
    parts = set(file_path.parts)
    if "__tests__" in parts:
        return True
    name = file_path.name
    return name.endswith((".test.ts", ".test.tsx", ".spec.ts", ".spec.tsx", ".stories.tsx"))


def _check_jsx_help_component_tags(
    content: str,
    file_path: Path,
    chapter_anchors: dict[str, set[str]],
) -> list[str]:
    """Enforce required verified docHref/href on every <FieldHelpHint> and <StudioDocLink>."""
    violations: list[str] = []
    component_rules = (
        ("FieldHelpHint", "docHref", "FieldHelpHint.tsx"),
        ("StudioDocLink", "href", "StudioDocLink.tsx"),
    )

    for tag_name, prop_name, self_file in component_rules:
        if file_path.name == self_file:
            continue
        prop_re = re.compile(
            rf"\b{prop_name}\s*=\s*(?:\"([^\"]*)\"|'([^']*)'|\{{([^}}]+)\}})",
            re.DOTALL,
        )
        for line_no, tag_src in _scan_jsx_tags(content, tag_name):
            loc = f"{file_path}:{line_no}"
            match = prop_re.search(tag_src)
            if not match:
                violations.append(f"{loc}: <{tag_name}> omits required '{prop_name}' prop")
                continue

            double_val, single_val, expr_val = match.group(1), match.group(2), match.group(3)
            if expr_val is not None:
                expr = expr_val.strip()
                if "${" in expr or ("/docs" in expr and ("+" in expr or "concat(" in expr)):
                    violations.append(
                        f"{loc}: Unverified dynamic fragment in <{tag_name}> {prop_name}={{{expr}}}"
                    )
                else:
                    # Static string literal wrapped in braces e.g. docHref={'/docs/...'}
                    wrapped_lit = re.match(r"""^(['"])(/docs[^'"]*)\1$""", expr)
                    if wrapped_lit:
                        violations.extend(
                            _validate_single_code_doc_link(
                                wrapped_lit.group(2), loc, chapter_anchors
                            )
                        )
            else:
                literal_val = double_val if double_val is not None else (single_val or "")
                violations.extend(_validate_single_code_doc_link(literal_val, loc, chapter_anchors))

    return violations


def _check_file_doc_literals(
    content: str,
    file_path: Path,
    chapter_anchors: dict[str, set[str]],
) -> list[str]:
    """Validate all /docs string/template literals and docSlug props in a single source file."""
    violations: list[str] = []
    docs_literal_re = re.compile(r"""(['"`])(/docs[^'"`]*)\1""")
    doc_slug_re = re.compile(r"""\bdocSlug\s*=\s*(?:["']([^"']+)["']|\{([^}]+)\})""")

    for m in doc_slug_re.finditer(content):
        line_no = content[: m.start()].count("\n") + 1
        slug_val = m.group(1) or m.group(2) or ""
        violations.extend(
            _validate_single_code_doc_link(
                f"/docs/{slug_val}", f"{file_path}:{line_no}", chapter_anchors
            )
        )

    if file_path.name in DYNAMIC_DOCS_EXEMPT_FILES:
        return violations

    seen_locs: set[tuple[int, str]] = set()
    for line_no, line in enumerate(content.splitlines(), start=1):
        if line.lstrip().startswith(("//", "*", "/*")):
            continue
        for m in docs_literal_re.finditer(line):
            raw_link = m.group(2)
            if raw_link in NON_HELP_DOCS_LITERALS or raw_link.startswith("/docs-images/"):
                continue
            key = (line_no, raw_link)
            if key in seen_locs:
                continue
            seen_locs.add(key)
            violations.extend(
                _validate_single_code_doc_link(raw_link, f"{file_path}:{line_no}", chapter_anchors)
            )
    return violations


def check_web_src_doc_links(web_src_dir: Path, chapter_anchors: dict[str, set[str]]) -> list[str]:
    """Verify 100% of help components and /docs links in web/src have verified #header-anchors."""
    violations: list[str] = []
    if not web_src_dir.is_dir():
        return violations

    for root, _, files in os.walk(web_src_dir):
        for file_name in sorted(files):
            if not file_name.endswith((".tsx", ".ts")) or file_name == "wikiManifest.ts":
                continue

            file_path = Path(root) / file_name
            if _is_test_source_path(file_path):
                continue

            content = file_path.read_text(encoding="utf-8")
            violations.extend(_check_jsx_help_component_tags(content, file_path, chapter_anchors))
            violations.extend(_check_file_doc_literals(content, file_path, chapter_anchors))

    return violations


def check_problems_py_doc_links(
    problems_path: Path,
    chapter_anchors: dict[str, set[str]],
) -> list[str]:
    """Verify every /docs link in kanban/api/problems.py has a verified chapter and #anchor."""
    violations: list[str] = []
    if not problems_path.is_file():
        return [f"Problems catalog file not found: {problems_path}"]

    source = problems_path.read_text(encoding="utf-8")
    try:
        tree = ast.parse(source, filename=str(problems_path))
    except SyntaxError as exc:
        return [f"{problems_path}: Failed to parse Python AST: {exc}"]

    for node in ast.walk(tree):
        if isinstance(node, ast.Constant) and isinstance(node.value, str):
            val = node.value.strip()
            if val.startswith("/docs"):
                loc = f"{problems_path}:{getattr(node, 'lineno', 1)}"
                violations.extend(_validate_single_code_doc_link(val, loc, chapter_anchors))

    return violations


def check_no_em_en_dashes(wiki_dir: Path | None, manifest_path: Path) -> list[str]:
    """Verify zero forbidden em/en-dashes exist across wiki markdown files and the manifest."""
    violations: list[str] = []
    files_to_check: list[Path] = []
    if wiki_dir is not None and wiki_dir.is_dir():
        files_to_check.extend(sorted(wiki_dir.glob("*.md")))
    if manifest_path.is_file():
        files_to_check.append(manifest_path)

    for path in files_to_check:
        try:
            content = path.read_text(encoding="utf-8")
        except UnicodeDecodeError:
            violations.append(f"{path}: Invalid UTF-8 encoding")
            continue

        for line_idx, line in enumerate(content.splitlines(), start=1):
            for col_idx, char in enumerate(line, start=1):
                if char in FORBIDDEN_DASHES:
                    violations.append(
                        f"{path}:{line_idx}:{col_idx}: Forbidden dash {FORBIDDEN_DASHES[char]}"
                    )

    return violations


def run_taxonomy_audit(
    wiki_dir: Path | None,
    manifest_path: Path,
    web_src_dir: Path,
    problems_path: Path | None = None,
    *,
    forbid_title_prefixes: bool = True,
) -> tuple[int, list[str]]:
    """Run hermetic manifest + code #header-anchor audit and optional wiki sync checks."""
    all_violations: list[str] = []

    # 1. Manifest taxonomy, metadata, and section ID parity (always runs hermetically)
    all_violations.extend(
        check_manifest_taxonomy(manifest_path, forbid_title_prefixes=forbid_title_prefixes)
    )

    # 2. Strict renderer anchor map directly from committed wikiManifest.ts
    manifest_anchors = build_manifest_chapter_anchors_map(manifest_path)

    # 3. Code & backend help link enforcement against exact rendered headings
    all_violations.extend(check_web_src_doc_links(web_src_dir, manifest_anchors))
    if problems_path is not None:
        all_violations.extend(check_problems_py_doc_links(problems_path, manifest_anchors))

    # 4. Optional wiki directory taxonomy, internal link, and manifest sync checks
    if wiki_dir is not None and wiki_dir.is_dir():
        all_violations.extend(
            check_wiki_chapters_taxonomy(wiki_dir, forbid_title_prefixes=forbid_title_prefixes)
        )
        all_violations.extend(check_wiki_manifest_sync(wiki_dir, manifest_path))
        wiki_anchors = build_wiki_chapter_anchors_map(wiki_dir)
        all_violations.extend(check_internal_wiki_links(wiki_dir, wiki_anchors))

    # 5. Forbidden em/en-dashes
    all_violations.extend(check_no_em_en_dashes(wiki_dir, manifest_path))

    # Deduplicate while preserving order
    unique_violations = list(dict.fromkeys(all_violations))
    return len(unique_violations), unique_violations


def main(argv: list[str] | None = None) -> int:
    """CLI entrypoint for check_docs_taxonomy."""
    parser = argparse.ArgumentParser(
        description=(
            "Verify wiki & /docs taxonomy, strict #header-anchor enforcement, and link integrity."
        )
    )
    parser.add_argument(
        "--wiki-dir",
        default=None,
        help=f"Optional path to wiki markdown dir (auto-detected default: {DEFAULT_WIKI_DIR})",
    )
    parser.add_argument(
        "--manifest-file",
        default=DEFAULT_MANIFEST_PATH,
        help=f"Path to wikiManifest.ts file (default: {DEFAULT_MANIFEST_PATH})",
    )
    parser.add_argument(
        "--web-src",
        default=DEFAULT_WEB_SRC_DIR,
        help=f"Path to web source directory (default: {DEFAULT_WEB_SRC_DIR})",
    )
    parser.add_argument(
        "--problems-file",
        default=DEFAULT_PROBLEMS_PATH,
        help=f"Path to backend problems catalog (default: {DEFAULT_PROBLEMS_PATH})",
    )
    parser.add_argument(
        "--forbid-title-prefixes",
        action="store_true",
        default=True,
        help="Reject bracketed [Guide]/[Informational]/[Architectural] H1 prefixes (default).",
    )
    parser.add_argument(
        "--allow-title-prefixes",
        action="store_true",
        default=False,
        help="Allow legacy bracketed [Guide]/[Informational]/[Architectural] H1/title prefixes.",
    )

    args = parser.parse_args(argv if argv is not None else sys.argv[1:])
    forbid_prefixes = bool(args.forbid_title_prefixes and not args.allow_title_prefixes)

    manifest_path = Path(args.manifest_file).resolve()
    web_src_path = Path(args.web_src).resolve()
    problems_path = Path(args.problems_file).resolve() if args.problems_file else None

    if args.wiki_dir is not None:
        explicit_wiki = Path(args.wiki_dir).resolve()
        if not explicit_wiki.is_dir():
            sys.stderr.write(f"Error: Wiki directory does not exist: {explicit_wiki}\n")
            return 1
        wiki_path: Path | None = explicit_wiki
    else:
        env_wiki = os.environ.get("KANBAN_WIKI_PATH", DEFAULT_WIKI_DIR)
        candidate = Path(env_wiki).resolve()
        wiki_path = candidate if candidate.is_dir() else None

    if not manifest_path.is_file():
        sys.stderr.write(f"Error: Manifest file does not exist: {manifest_path}\n")
        return 1

    scope_desc = (
        f"manifest {manifest_path} + wiki {wiki_path}"
        if wiki_path is not None
        else f"manifest {manifest_path} (hermetic mode, no external wiki directory)"
    )
    sys.stdout.write(
        f"Auditing documentation taxonomy and #header-anchor links ({scope_desc})...\n"
    )
    count, violations = run_taxonomy_audit(
        wiki_path,
        manifest_path,
        web_src_path,
        problems_path=problems_path,
        forbid_title_prefixes=forbid_prefixes,
    )

    if count == 0:
        sys.stdout.write(
            "OK: All documentation taxonomy, title labels, exact #header-anchor code links, "
            "backend problem links, and dashes verified successfully (0 violations).\n"
        )
        return 0

    sys.stderr.write(f"FAIL: Found {count} documentation taxonomy or link violation(s):\n")
    for v in violations:
        sys.stderr.write(f"  - {v}\n")
    return 1


if __name__ == "__main__":
    sys.exit(main())
