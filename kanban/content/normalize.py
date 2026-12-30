"""Unified server Markdown ingestion normalizer.

Enforces the Canonical Markdown-Only Database Invariant. Classifies input,
prunes hidden DOM paste-jacking trees BEFORE style removal, sanitizes remaining
HTML via Rust nh3, converts semantic HTML to canonical GFM Markdown, and strips
zero-width and Unicode Plane-14 tag characters.
"""

from __future__ import annotations

import html
import re
from dataclasses import dataclass
from html.parser import HTMLParser
from typing import TYPE_CHECKING, Literal

if TYPE_CHECKING:
    from collections.abc import Iterator

import nh3

from kanban.content.hidden_dom import prune_hidden_dom
from kanban.content.html_to_gfm import (
    compute_backtick_fence,
    disarm_dangerous_markdown_links,
    nh3_clean_html,
    nh3_sanitize_and_serialize_gfm,
)
from kanban.content.unicode_guard import (
    SURROGATE_MAX,
    SURROGATE_MIN,
    ContentNormalizeError,
    strip_invisible_and_control_chars,
    strip_invisible_html_entities,
)

__all__ = [
    "ContentNormalizeError",
    "InputKind",
    "NormalizationReport",
    "normalize_inspect",
    "normalize_markdown",
    "normalize_plain_text",
    "normalize_to_markdown",
]

InputKind = Literal["auto", "markdown", "html", "plain"]

HTML_DETECTION_PATTERN = re.compile(
    r"<(?:html|body|div|p|table|ul|ol|h[1-6]|span|pre|blockquote|section|article|a|img|style|script)\b",
    re.IGNORECASE,
)

GFM_AUTOLINK_RE = re.compile(r"<(?:https?://[^\s<>]+|mailto:[^\s<>]+)>", re.IGNORECASE)
HTML_TAG_START_RE = re.compile(r"<[a-zA-Z!/]")
DETAILS_OPEN_LINE_RE = re.compile(
    r"^(<details(?:\s[^>]*)?>)[ \t]*(<summary(?:\s[^>]*)?>.*</summary>)?$",
    re.IGNORECASE,
)
DETAILS_CLOSE_LINE_RE = re.compile(r"^</details>$", re.IGNORECASE)
SUMMARY_LINE_RE = re.compile(r"^<summary(?:\s[^>]*)?>.*</summary>$", re.IGNORECASE)

SEMANTIC_TAGS: frozenset[str] = frozenset(
    {
        "a",
        "table",
        "thead",
        "tbody",
        "tfoot",
        "tr",
        "th",
        "td",
        "h1",
        "h2",
        "h3",
        "h4",
        "h5",
        "h6",
        "ul",
        "ol",
        "li",
        "img",
        "blockquote",
        "hr",
        "details",
        "summary",
        "input",
        "p",
        "section",
        "article",
    }
)

IDE_ALLOWED_TAGS: frozenset[str] = frozenset(
    {
        "div",
        "pre",
        "span",
        "br",
        "code",
        "#text",
    }
)

DEFAULT_MAX_INPUT_BYTES = 2_097_152
DEFAULT_PLAIN_MAX_INPUT_BYTES = 65_536


@dataclass(frozen=True)
class NormalizationReport:
    """Forensic report returned by normalize_inspect."""

    input_kind: InputKind
    input_bytes: int
    output_bytes: int
    zero_width_stripped: int
    control_chars_stripped: int
    hidden_nodes_pruned: int
    pruned_reasons: list[str]
    links_disarmed: int
    output_markdown: str


class _IdeDetectorNode:
    """Lightweight node for inspecting IDE wrapper candidates."""

    def __init__(self, tag: str, attrs: dict[str, str] | None = None) -> None:
        """Initialize IDE detector node."""
        self.tag = tag
        self.attrs = attrs or {}
        self.children: list[_IdeDetectorNode] = []
        self.text: str = ""


class _IdeDetectorParser(HTMLParser):
    """Parses pruned HTML to inspect structure for IDE syntax-highlighted blocks."""

    VOID_TAGS = frozenset({"br", "hr", "img", "input"})

    def __init__(self) -> None:
        """Initialize parser with root."""
        super().__init__()
        self.root = _IdeDetectorNode("[root]")
        self.stack = [self.root]

    def handle_starttag(self, tag: str, attrs: list[tuple[str, str | None]]) -> None:
        """Handle opening tag."""
        attr_dict = {k: v for k, v in attrs if v is not None}
        node = _IdeDetectorNode(tag.lower(), attr_dict)
        self.stack[-1].children.append(node)
        if node.tag not in self.VOID_TAGS:
            self.stack.append(node)

    def handle_endtag(self, tag: str) -> None:
        """Handle closing tag."""
        t = tag.lower()
        for i in range(len(self.stack) - 1, 0, -1):
            if self.stack[i].tag == t:
                self.stack = self.stack[:i]
                break

    def handle_data(self, data: str) -> None:
        """Handle text data."""
        node = _IdeDetectorNode("#text")
        node.text = data
        self.stack[-1].children.append(node)


def _check_ide_descendants(node: _IdeDetectorNode) -> bool:
    """Return True if all descendants are purely IDE wrapper elements without semantic tags."""
    if node.tag in SEMANTIC_TAGS or node.tag not in IDE_ALLOWED_TAGS:
        return False
    return all(_check_ide_descendants(c) for c in node.children)


def _extract_ide_code_lines(node: _IdeDetectorNode, lines: list[str]) -> None:
    """Recursively extract code lines from IDE elements."""
    if node.tag == "#text":
        lines[-1] += node.text
    elif node.tag == "br":
        lines.append("")
    elif node.tag == "div":
        if lines[-1]:
            lines.append("")
        for c in node.children:
            _extract_ide_code_lines(c, lines)
        if lines[-1]:
            lines.append("")
    else:
        for c in node.children:
            _extract_ide_code_lines(c, lines)


def _detect_and_bypass_ide_wrapper(pruned_html: str) -> tuple[bool, str]:
    """Detect if pruned HTML is an IDE syntax-highlighted block and extract code.

    Specification S5.2 item 2: If HTML input consists solely of a single outer div or pre
    containing only span / br elements with inline color/font styles and zero semantic tags,
    extract visible text lines and emit a canonical fenced code block directly.
    """
    parser = _IdeDetectorParser()
    parser.feed(pruned_html)
    parser.close()

    root_elements = [c for c in parser.root.children if c.tag != "#text" or c.text.strip()]
    if len(root_elements) != 1:
        return False, ""

    top = root_elements[0]
    if top.tag not in {"div", "pre"}:
        return False, ""

    if not all(_check_ide_descendants(c) for c in top.children):
        return False, ""

    lines: list[str] = [""]
    for c in top.children:
        _extract_ide_code_lines(c, lines)

    while lines and not lines[-1]:
        lines.pop()

    code_text = "\n".join(lines)
    fence = compute_backtick_fence(code_text, min_len=3)
    return True, f"{fence}\n{code_text}\n{fence}"


def _strip_inline_spans(line: str) -> str:
    """Strip text inside inline code spans from a line."""
    tokens = re.split(r"(`+)", line)
    out: list[str] = []
    in_span = False
    span_delim = ""
    for token in tokens:
        if not token:
            continue
        if token.startswith("`"):
            if not in_span:
                in_span = True
                span_delim = token
            elif token == span_delim:
                in_span = False
            continue
        if not in_span:
            out.append(token)
    return " ".join(out)


def _extract_non_code_text(text: str) -> str:
    """Extract concatenated text outside fenced code blocks and inline code spans."""
    lines = text.split("\n")
    out_parts: list[str] = []
    in_code_block = False
    fence_char = ""
    fence_len = 0

    for line in lines:
        stripped = line.strip()
        fence_match = re.match(r"^(`{3,}|~{3,})", stripped)
        if fence_match:
            fchars = fence_match.group(1)
            char = fchars[0]
            flen = len(fchars)
            if not in_code_block:
                in_code_block = True
                fence_char = char
                fence_len = flen
                continue
            if char == fence_char and flen >= fence_len:
                in_code_block = False
                continue

        if not in_code_block:
            out_parts.append(_strip_inline_spans(line))

    return " ".join(out_parts)


MD_BLOCK_PATTERN = re.compile(
    r"^[ \t]*(?:#{1,6}\s|[-*+]\s|\d+\.\s|>\s|\|[^|\n]+\||`{3,}|~{3,})",
    re.MULTILINE,
)
HTML_ROOT_START_PATTERN = re.compile(
    r"^\s*(?:<!doctype\b|<html\b|<body\b|<div\b|<p\b|<table\b|<ul\b|<ol\b|<h[1-6]\b|<blockquote\b|<pre\b|<section\b|<article\b)",
    re.IGNORECASE,
)


def _classify_input(text: str) -> Literal["html", "markdown"]:
    """Classify input as html or markdown based on balanced semantic tags outside code."""
    non_code = _extract_non_code_text(text)
    if not HTML_DETECTION_PATTERN.search(non_code):
        return "markdown"
    if HTML_ROOT_START_PATTERN.match(non_code):
        return "html"
    if MD_BLOCK_PATTERN.search(text):
        return "markdown"
    return "html"


def _normalize_plain(text: str, max_input_bytes: int) -> tuple[str, int, int, int, list[str], int]:
    """Normalize input to single-line plain text after pruning hidden DOM subtrees."""
    clean_str, zw_count, ctrl_count = strip_invisible_and_control_chars(
        text, max_input_bytes=max_input_bytes
    )
    clean_str, zw_ent, ctrl_ent = strip_invisible_html_entities(clean_str)
    pruned_str, pruned_records = prune_hidden_dom(clean_str)
    hidden_count = len(pruned_records)
    reasons = [r["reason"] for r in pruned_records]
    stripped_tags = nh3.clean(pruned_str, tags=set())
    unescaped = html.unescape(stripped_tags)
    clean_again, zw2, ctrl2 = strip_invisible_and_control_chars(
        unescaped, max_input_bytes=max_input_bytes
    )
    single_line = re.sub(r"\s+", " ", clean_again).strip()
    return (
        single_line,
        zw_count + zw_ent + zw2,
        ctrl_count + ctrl_ent + ctrl2,
        hidden_count,
        reasons,
        0,
    )


def _normalize_html_content(
    clean_text: str,
    *,
    max_input_bytes: int = DEFAULT_MAX_INPUT_BYTES,
) -> tuple[str, int, list[str], int, int, int]:
    """Process HTML content through Step A pruner, IDE check, nh3, and GFM serialization."""
    clean_text, zw_ent, ctrl_ent = strip_invisible_html_entities(clean_text)
    pruned_html, pruned_records = prune_hidden_dom(clean_text)
    hidden_count = len(pruned_records)
    reasons = [r["reason"] for r in pruned_records]

    is_ide, fenced_code = _detect_and_bypass_ide_wrapper(pruned_html)
    if is_ide:
        clean_ide, zw_post, ctrl_post = strip_invisible_and_control_chars(
            fenced_code, max_input_bytes=max_input_bytes
        )
        disarmed_ide, ide_disarmed = disarm_dangerous_markdown_links(clean_ide)
        return (
            disarmed_ide,
            hidden_count,
            reasons,
            ide_disarmed,
            zw_ent + zw_post,
            ctrl_ent + ctrl_post,
        )

    gfm = nh3_sanitize_and_serialize_gfm(pruned_html)
    clean_gfm, zw_post, ctrl_post = strip_invisible_and_control_chars(
        gfm, max_input_bytes=max_input_bytes
    )
    disarmed_gfm, disarmed_count = disarm_dangerous_markdown_links(clean_gfm)
    return (
        disarmed_gfm,
        hidden_count,
        reasons,
        disarmed_count,
        zw_ent + zw_post,
        ctrl_ent + ctrl_post,
    )


def _make_unique_sentinel(text: str, prefix: str) -> str:
    """Return a deterministic token absent from both raw text and entity-decoded text."""
    decoded = html.unescape(text)
    candidate = f"__{prefix}__"
    idx = 0
    while candidate in text or candidate in decoded:
        idx += 1
        candidate = f"__{prefix}_{idx}__"
    return candidate


def _scan_html_tag_end(
    text: str,
    lt_idx: int,
    n: int,
    dead_tables: tuple[bytearray, bytearray, bytearray] | None,
) -> tuple[int, list[tuple[int, int, int]]]:
    """Scan a single HTML tag starting at lt_idx; return (end_idx, visited_segments)."""
    j = lt_idx + 2
    state = 0  # 0=outside quotes, 1=in "...", 2=in '...'
    visited_segments: list[tuple[int, int, int]] = []

    while j < n:
        if dead_tables is not None and dead_tables[state][j]:
            break
        if state == 0:
            gt = text.find(">", j)
            if gt == -1:
                visited_segments.append((0, j, n))
                break
            dq = text.find('"', j, gt)
            sq = text.find("'", j, gt)
            if dq == -1 and sq == -1:
                return gt + 1, visited_segments
            if dq != -1 and (sq == -1 or dq < sq):
                visited_segments.append((0, j, dq + 1))
                j = dq + 1
                state = 1
            else:
                visited_segments.append((0, j, sq + 1))
                j = sq + 1
                state = 2
        else:
            quote_char = '"' if state == 1 else "'"
            q_end = text.find(quote_char, j)
            if q_end == -1:
                visited_segments.append((state, j, n))
                break
            visited_segments.append((state, j, q_end + 1))
            j = q_end + 1
            state = 0

    return -1, visited_segments


def _is_html_tag_starter(ch: str) -> bool:
    """Return True if ch is an ASCII letter, '!', or '/' starting an HTML tag."""
    return ("a" <= ch <= "z") or ("A" <= ch <= "Z") or ch in "!/"


def _record_dead_segments(
    dead_tables: tuple[bytearray, bytearray, bytearray] | None,
    n: int,
    visited_segments: list[tuple[int, int, int]],
) -> tuple[bytearray, bytearray, bytearray]:
    """Lazily allocate and populate dead-state tables from failed tag scan segments."""
    tables = dead_tables if dead_tables is not None else (bytearray(n), bytearray(n), bytearray(n))
    for seg_state, seg_start, seg_end in visited_segments:
        if seg_end > seg_start:
            tables[seg_state][seg_start:seg_end] = b"\x01" * (seg_end - seg_start)
    return tables


def _iter_html_token_spans(text: str) -> Iterator[tuple[int, int]]:
    """Yield (start, end) spans for HTML comments and tags in linear O(N) time."""
    n = len(text)
    last_gt = text.rfind(">")
    dead_tables: tuple[bytearray, bytearray, bytearray] | None = None
    i = 0

    while i < n:
        lt_idx = text.find("<", i)
        if lt_idx == -1:
            break
        if text.startswith("<!--", lt_idx):
            std_end = text.find("-->", lt_idx + 4)
            bang_end = text.find("--!>", lt_idx + 4)
            if std_end == -1 and bang_end == -1:
                end = n
            elif std_end != -1 and (bang_end == -1 or std_end < bang_end):
                end = std_end + 3
            else:
                end = bang_end + 4
            yield (lt_idx, end)
            i = end
            continue
        if lt_idx + 1 >= n or lt_idx > last_gt:
            if lt_idx + 1 >= n:
                break
            i = lt_idx + 1
            continue
        if not _is_html_tag_starter(text[lt_idx + 1]):
            i = lt_idx + 1
            continue

        matched_end, visited_segments = _scan_html_tag_end(text, lt_idx, n, dead_tables)
        if matched_end != -1:
            yield (lt_idx, matched_end)
            i = matched_end
            continue

        dead_tables = _record_dead_segments(dead_tables, n, visited_segments)
        i = lt_idx + 1


def _mask_bare_angles(text: str, lt_token: str, gt_token: str) -> str:
    """Mask bare < and > outside HTML tags/comments while leaving tags intact."""
    out: list[str] = []
    last = 0
    for start, end in _iter_html_token_spans(text):
        outside = text[last:start]
        if outside:
            out.append(outside.replace("<", lt_token).replace(">", gt_token))
        out.append(text[start:end])
        last = end
    tail = text[last:]
    if tail:
        out.append(tail.replace("<", lt_token).replace(">", gt_token))
    return "".join(out)


def _restore_sentinels(text: str, prefix: str, values: list[str]) -> str:
    """Restore indexed sentinel tokens in a single linear O(N) regex pass."""
    if not values:
        return text
    pattern = re.compile(rf"{re.escape(prefix)}(\d+)X")

    def _replace(match: re.Match[str]) -> str:
        idx = int(match.group(1))
        return values[idx] if idx < len(values) else match.group(0)

    return pattern.sub(_replace, text)


def _process_markdown_segment(
    segment: str,
    *,
    max_input_bytes: int = DEFAULT_MAX_INPUT_BYTES,
) -> tuple[str, int, list[str], int, int, int]:
    """Sanitize embedded HTML tags and disarm dangerous links within a markdown segment."""
    hidden_count = 0
    reasons: list[str] = []
    zw_extra = 0
    ctrl_extra = 0
    text = segment
    # Strip entity-encoded invisibles/surrogates BEFORE tag detection so payloads like
    # <&#8203;script> cannot bypass HTML_TAG_START_RE and synthesize raw <script> tags.
    text, zw_ent0, ctrl_ent0 = strip_invisible_html_entities(text)
    text, zw_pre0, ctrl_pre0 = strip_invisible_and_control_chars(
        text, max_input_bytes=max_input_bytes
    )
    zw_extra += zw_ent0 + zw_pre0
    ctrl_extra += ctrl_ent0 + ctrl_pre0

    if "<" in text:
        autolinks: list[str] = []
        autolink_prefix = _make_unique_sentinel(text, "KBAUTOLINK")
        lt_token = _make_unique_sentinel(text, "KBLT")
        gt_token = _make_unique_sentinel(text, "KBGT")

        def _mask_autolink(match: re.Match[str]) -> str:
            idx = len(autolinks)
            autolinks.append(match.group(0))
            return f"{autolink_prefix}{idx}X"

        current = GFM_AUTOLINK_RE.sub(_mask_autolink, text)

        if HTML_TAG_START_RE.search(current):
            reformed_tag_re = re.compile(rf"{re.escape(lt_token)}[a-zA-Z!/]")
            for _ in range(5):
                masked = _mask_bare_angles(current, lt_token, gt_token)
                pruned, records = prune_hidden_dom(masked)
                hidden_count += len(records)
                reasons.extend(r["reason"] for r in records)
                cleaned = nh3_clean_html(pruned)
                cleaned, zw_loop_ent, ctrl_loop_ent = strip_invisible_html_entities(cleaned)
                cleaned, zw_loop, ctrl_loop = strip_invisible_and_control_chars(
                    cleaned, max_input_bytes=max_input_bytes
                )
                zw_extra += zw_loop_ent + zw_loop
                ctrl_extra += ctrl_loop_ent + ctrl_loop
                has_reformed = bool(reformed_tag_re.search(cleaned))
                current = cleaned.replace(lt_token, "<").replace(gt_token, ">")
                if not has_reformed:
                    break
            else:
                # Pass-5 fallback must NEVER skip prune_hidden_dom before nh3_clean_html.
                pruned_fallback, fallback_records = prune_hidden_dom(current)
                hidden_count += len(fallback_records)
                reasons.extend(r["reason"] for r in fallback_records)
                current = nh3_clean_html(pruned_fallback)
                current, zw_fb_ent, ctrl_fb_ent = strip_invisible_html_entities(current)
                current, zw_fb, ctrl_fb = strip_invisible_and_control_chars(
                    current, max_input_bytes=max_input_bytes
                )
                zw_extra += zw_fb_ent + zw_fb
                ctrl_extra += ctrl_fb_ent + ctrl_fb

            current = _restore_sentinels(current, autolink_prefix, autolinks)
            text = current

    disarmed_text, disarmed_count = disarm_dangerous_markdown_links(text)
    return disarmed_text, hidden_count, reasons, disarmed_count, zw_extra, ctrl_extra


def _mask_inline_code_line(line: str, code_prefix: str, spans: list[str]) -> str:
    """Replace matched backtick code spans on a single line with deterministic sentinels."""
    tokens = re.split(r"(`+)", line)
    out: list[str] = []
    in_span = False
    span_delim = ""
    buf: list[str] = []

    for token in tokens:
        if not token:
            continue
        if token.startswith("`"):
            if not in_span:
                in_span = True
                span_delim = token
                buf = [token]
            elif token == span_delim:
                buf.append(token)
                idx = len(spans)
                spans.append("".join(buf))
                out.append(f"{code_prefix}{idx}X")
                in_span = False
                span_delim = ""
                buf = []
            else:
                buf.append(token)
            continue

        if in_span:
            buf.append(token)
        else:
            out.append(token)

    if in_span:
        out.extend(buf)
    return "".join(out)


def _process_markdown_block(
    block_lines: list[str],
    *,
    max_input_bytes: int = DEFAULT_MAX_INPUT_BYTES,
) -> tuple[list[str], int, list[str], int, int, int]:
    """Sanitize a multi-line non-code Markdown block preserving per-line inline code spans."""
    if not block_lines:
        return [], 0, [], 0, 0, 0

    block_text = "\n".join(block_lines)
    code_prefix = _make_unique_sentinel(block_text, "KBCODESPAN")
    spans: list[str] = []
    masked_lines = [_mask_inline_code_line(line, code_prefix, spans) for line in block_lines]
    masked_block = "\n".join(masked_lines)

    seg_out, h_cnt, seg_reasons, d_cnt, zw_extra, ctrl_extra = _process_markdown_segment(
        masked_block, max_input_bytes=max_input_bytes
    )
    seg_out = _restore_sentinels(seg_out, code_prefix, spans)

    return seg_out.split("\n"), h_cnt, seg_reasons, d_cnt, zw_extra, ctrl_extra


def _sanitize_details_open_tag(raw_tag: str) -> str:
    """Sanitize a standalone <details ...> opening line via nh3, preserving open attribute."""
    cleaned = nh3_clean_html(f"{raw_tag}</details>")
    if cleaned.lower().startswith("<details"):
        end_idx = cleaned.find(">")
        if end_idx != -1:
            return cleaned[: end_idx + 1]
    return ""


def _update_fence_state(
    stripped: str,
    *,
    in_code_block: bool,
    fence_char: str,
    fence_len: int,
) -> tuple[bool, bool, str, int]:
    """Check whether stripped line toggles code-fence state.

    Returns:
        (is_fence_line, next_in_code_block, next_fence_char, next_fence_len).

    """
    fence_match = re.match(r"^(`{3,}|~{3,})", stripped)
    if not fence_match:
        return False, in_code_block, fence_char, fence_len
    fchars = fence_match.group(1)
    char = fchars[0]
    flen = len(fchars)
    if not in_code_block:
        return True, True, char, flen
    if char == fence_char and flen >= fence_len:
        return True, False, fence_char, fence_len
    return False, in_code_block, fence_char, fence_len


@dataclass
class _MdNormState:
    in_code_block: bool = False
    fence_char: str = ""
    fence_len: int = 0
    details_depth: int = 0
    pruned_details_depth: int = 0
    total_hidden: int = 0
    total_disarmed: int = 0
    total_zw_extra: int = 0
    total_ctrl_extra: int = 0


def _open_details_line(
    match: re.Match[str],
    state: _MdNormState,
    out_lines: list[str],
    total_reasons: list[str],
) -> None:
    """Process an opening <details...>[<summary>...</summary>] line."""
    raw_open = match.group(1)
    raw_summary = match.group(2) or ""
    _, open_records = prune_hidden_dom(f"{raw_open}</details>")
    if open_records:
        state.total_hidden += len(open_records)
        total_reasons.extend(r["reason"] for r in open_records)
        state.pruned_details_depth = 1
        return
    sanitized_open = _sanitize_details_open_tag(raw_open)
    if not sanitized_open:
        return
    state.details_depth += 1
    cleaned_sum = ""
    if raw_summary:
        pruned_sum, sum_records = prune_hidden_dom(raw_summary)
        state.total_hidden += len(sum_records)
        total_reasons.extend(r["reason"] for r in sum_records)
        pruned_sum, zw_ent, ctrl_ent = strip_invisible_html_entities(pruned_sum)
        cleaned_sum = nh3_clean_html(pruned_sum)
        cleaned_sum, zw_post, ctrl_post = strip_invisible_and_control_chars(cleaned_sum)
        state.total_zw_extra += zw_ent + zw_post
        state.total_ctrl_extra += ctrl_ent + ctrl_post
    out_lines.append(f"{sanitized_open}{cleaned_sum}" if cleaned_sum else sanitized_open)


def _try_handle_details_line(
    stripped: str,
    state: _MdNormState,
    out_lines: list[str],
    total_reasons: list[str],
) -> bool:
    """Handle <details>/<summary>/</details> lines; return True if line was consumed."""
    open_match = (
        DETAILS_OPEN_LINE_RE.match(stripped) if "</details>" not in stripped.lower() else None
    )

    if state.pruned_details_depth > 0:
        if open_match:
            state.pruned_details_depth += 1
        elif DETAILS_CLOSE_LINE_RE.match(stripped):
            state.pruned_details_depth -= 1
        return True

    if open_match:
        _open_details_line(open_match, state, out_lines, total_reasons)
        return True

    if state.details_depth > 0 and DETAILS_CLOSE_LINE_RE.match(stripped):
        state.details_depth -= 1
        out_lines.append("</details>")
        return True

    if state.details_depth > 0 and SUMMARY_LINE_RE.match(stripped):
        pruned_summary, sum_records = prune_hidden_dom(stripped)
        state.total_hidden += len(sum_records)
        total_reasons.extend(r["reason"] for r in sum_records)
        pruned_summary, zw_ent, ctrl_ent = strip_invisible_html_entities(pruned_summary)
        cleaned_summary = nh3_clean_html(pruned_summary)
        cleaned_summary, zw_post, ctrl_post = strip_invisible_and_control_chars(cleaned_summary)
        state.total_zw_extra += zw_ent + zw_post
        state.total_ctrl_extra += ctrl_ent + ctrl_post
        if cleaned_summary:
            out_lines.append(cleaned_summary)
        return True

    return False


def _flush_markdown_block(
    block_lines: list[str],
    state: _MdNormState,
    out_lines: list[str],
    total_reasons: list[str],
    *,
    max_input_bytes: int = DEFAULT_MAX_INPUT_BYTES,
) -> None:
    """Process and flush buffered non-code multi-line markdown lines."""
    if not block_lines:
        return
    processed_lines, h_cnt, reasons, d_cnt, zw_extra, ctrl_extra = _process_markdown_block(
        block_lines, max_input_bytes=max_input_bytes
    )
    state.total_hidden += h_cnt
    total_reasons.extend(reasons)
    state.total_disarmed += d_cnt
    state.total_zw_extra += zw_extra
    state.total_ctrl_extra += ctrl_extra
    out_lines.extend(processed_lines)
    block_lines.clear()


def _normalize_markdown_content(
    clean_text: str,
    *,
    max_input_bytes: int = DEFAULT_MAX_INPUT_BYTES,
) -> tuple[str, int, list[str], int, int, int]:
    """Process markdown input preserving code fences/spans across multi-line HTML blocks."""
    out_lines: list[str] = []
    block_lines: list[str] = []
    state = _MdNormState()
    total_reasons: list[str] = []

    for line in clean_text.split("\n"):
        stripped = line.strip()
        is_fence, state.in_code_block, state.fence_char, state.fence_len = _update_fence_state(
            stripped,
            in_code_block=state.in_code_block,
            fence_char=state.fence_char,
            fence_len=state.fence_len,
        )
        if is_fence or state.in_code_block:
            _flush_markdown_block(
                block_lines, state, out_lines, total_reasons, max_input_bytes=max_input_bytes
            )
            if state.pruned_details_depth == 0:
                out_lines.append(line)
            continue

        if (
            state.pruned_details_depth > 0
            or (DETAILS_OPEN_LINE_RE.match(stripped) and "</details>" not in stripped.lower())
            or (state.details_depth > 0 and DETAILS_CLOSE_LINE_RE.match(stripped))
            or (state.details_depth > 0 and SUMMARY_LINE_RE.match(stripped))
        ):
            _flush_markdown_block(
                block_lines, state, out_lines, total_reasons, max_input_bytes=max_input_bytes
            )
            _try_handle_details_line(stripped, state, out_lines, total_reasons)
            continue

        block_lines.append(line)

    _flush_markdown_block(
        block_lines, state, out_lines, total_reasons, max_input_bytes=max_input_bytes
    )
    assembled = "\n".join(out_lines)
    clean_assembled, zw_post, ctrl_post = strip_invisible_and_control_chars(
        assembled, max_input_bytes=max_input_bytes
    )
    normalized = re.sub(r"\n{3,}", "\n\n", clean_assembled).strip()
    return (
        normalized,
        state.total_hidden,
        total_reasons,
        state.total_disarmed,
        state.total_zw_extra + zw_post,
        state.total_ctrl_extra + ctrl_post,
    )


def normalize_inspect(
    raw: str,
    *,
    mode: Literal["auto", "markdown", "html", "plain"] = "auto",
    max_input_bytes: int = DEFAULT_MAX_INPUT_BYTES,
) -> NormalizationReport:
    """Inspect and normalize input, returning a detailed forensic report.

    Args:
        raw: Raw input content string.
        mode: Ingestion mode ('auto', 'markdown', 'html', 'plain').
        max_input_bytes: Maximum allowed UTF-8 byte length.

    Returns:
        NormalizationReport containing metrics and canonical markdown output.

    Raises:
        ContentNormalizeError: If input size, complexity, or surrogate boundaries are violated.

    """
    for ch in raw:
        if SURROGATE_MIN <= ord(ch) <= SURROGATE_MAX:
            err_code = "INVALID_UTF8_SURROGATE"
            raise ContentNormalizeError(err_code)

    input_bytes = len(raw.encode("utf-8"))

    if mode == "plain":
        output_text, zw, ctrl, hid, reasons, disarmed = _normalize_plain(
            raw, max_input_bytes=max_input_bytes
        )
        return NormalizationReport(
            input_kind="plain",
            input_bytes=input_bytes,
            output_bytes=len(output_text.encode("utf-8")),
            zero_width_stripped=zw,
            control_chars_stripped=ctrl,
            hidden_nodes_pruned=hid,
            pruned_reasons=reasons,
            links_disarmed=disarmed,
            output_markdown=output_text,
        )

    clean_text, zw, ctrl = strip_invisible_and_control_chars(raw, max_input_bytes=max_input_bytes)

    effective_kind: Literal["html", "markdown"]
    if mode == "auto":
        effective_kind = _classify_input(clean_text)
    elif mode == "html":
        effective_kind = "html"
    else:
        effective_kind = "markdown"

    if effective_kind == "html":
        out_md, hid, reasons, disarmed, zw2, ctrl2 = _normalize_html_content(
            clean_text, max_input_bytes=max_input_bytes
        )
    else:
        out_md, hid, reasons, disarmed, zw2, ctrl2 = _normalize_markdown_content(
            clean_text, max_input_bytes=max_input_bytes
        )

    return NormalizationReport(
        input_kind=effective_kind,
        input_bytes=input_bytes,
        output_bytes=len(out_md.encode("utf-8")),
        zero_width_stripped=zw + zw2,
        control_chars_stripped=ctrl + ctrl2,
        hidden_nodes_pruned=hid,
        pruned_reasons=reasons,
        links_disarmed=disarmed,
        output_markdown=out_md,
    )


_HOSTILE_PASTE_RE = re.compile(
    r"<\s*(?:script|iframe|object|embed|svg|math|base|form|meta|style)\b"
    r"|\bon[a-z]+\s*="
    r"|javascript\s*:"
    r"|vbscript\s*:"
    r"|data\s*:\s*text/html",
    re.IGNORECASE,
)


def is_hostile_paste(raw: str, report: NormalizationReport) -> bool:
    """Return True when sanitizer stripped hostile scripts, URIs, event attrs, or hidden DOM."""
    if report.hidden_nodes_pruned > 0 or report.links_disarmed > 0:
        return True
    if not raw or report.output_markdown == raw:
        return False
    non_code = _extract_non_code_text(raw)
    return bool(_HOSTILE_PASTE_RE.search(non_code))


def normalize_to_markdown(
    raw: str,
    *,
    mode: Literal["auto", "markdown", "html", "plain"] = "auto",
    max_input_bytes: int = DEFAULT_MAX_INPUT_BYTES,
) -> str:
    """Normalize input string to canonical GFM Markdown."""
    report = normalize_inspect(raw, mode=mode, max_input_bytes=max_input_bytes)
    return report.output_markdown


normalize_markdown = normalize_to_markdown


def normalize_plain_text(
    raw: str,
    *,
    max_input_bytes: int = DEFAULT_PLAIN_MAX_INPUT_BYTES,
) -> str:
    """Normalize input string to single-line sanitized plain text."""
    report = normalize_inspect(raw, mode="plain", max_input_bytes=max_input_bytes)
    return report.output_markdown
