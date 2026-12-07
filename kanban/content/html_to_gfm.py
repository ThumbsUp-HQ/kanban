"""Step B: Rust nh3 Sanitization, URI Allowlist, and Canonical GFM Serializer.

Sanitizes HTML using nh3 with a strict 32-tag allowlist and safe relative URL
filter, disarms dangerous link schemes, and serializes the AST to canonical
GitHub-Flavored Markdown.
"""

from __future__ import annotations

import contextlib
import html
import re
import urllib.parse
from dataclasses import dataclass
from html.parser import HTMLParser

import nh3

# Strict 32-tag allowlist permitted by specification S5.2 item 4
ALLOWED_TAGS: frozenset[str] = frozenset(
    {
        "h1",
        "h2",
        "h3",
        "h4",
        "h5",
        "h6",
        "p",
        "br",
        "hr",
        "strong",
        "b",
        "em",
        "i",
        "del",
        "s",
        "code",
        "pre",
        "blockquote",
        "ul",
        "ol",
        "li",
        "input",
        "table",
        "thead",
        "tbody",
        "tr",
        "th",
        "td",
        "a",
        "img",
        "details",
        "summary",
    }
)

ALLOWED_ATTRIBUTES: dict[str, set[str]] = {
    "a": {"href", "title"},
    "img": {"src", "alt", "title"},
    "code": {"class"},
    "input": {"type", "checked", "disabled"},
    "th": {"colspan", "rowspan", "align"},
    "td": {"colspan", "rowspan", "align"},
    "details": {"open"},
}

DANGEROUS_SCHEME_PREFIXES: tuple[str, ...] = (
    "javascript:",
    "vbscript:",
    "data:",
    "file:",
    "blob:",
)

# CASCADING CONTRACT [URI-02]: Sanitizer allowlist preserves canonical attachment://att_<uuid>,
# legacy attachment://<uuid>, and relative /api/v1/attachments/<uuid> URIs.
ALLOWED_SCHEME_PREFIXES: tuple[str, ...] = (
    "https://",
    "mailto:",
    "attachment://",
)

DEL_CODE_POINT = 127
SPACE_CODE_POINT = 32


def _url_relative_filter(url: str) -> str | None:
    r"""Allow only safe same-origin relative #fragment and /path matching ^/(?![/\\])."""
    if url.startswith("#"):
        return url
    if re.match(r"^/(?![/\\])", url):
        return url
    return None


def _attribute_filter(tag: str, attr: str, value: str) -> str | None:
    """Filter attributes: class permitted only on code, type=checkbox only on input."""
    if tag == "code" and attr == "class":
        if re.match(r"^language-[a-z0-9_+-]{1,32}$", value):
            return value
        return None
    if tag == "input" and attr == "type":
        if value.lower() == "checkbox":
            return "checkbox"
        return None
    return value


def nh3_clean_html(html_content: str) -> str:
    """Sanitize HTML fragment using nh3 with strict allowlist and relative URL filter."""
    return nh3.clean(
        html_content,
        tags=ALLOWED_TAGS,
        attributes=ALLOWED_ATTRIBUTES,
        url_schemes={"https", "mailto", "attachment"},
        url_relative=_url_relative_filter,
        attribute_filter=_attribute_filter,
        link_rel=None,
    )


def _has_dangerous_scheme(clean_url_lower: str) -> bool:
    """Return True if clean URL starts with a banned scheme or tricky prefix."""
    for bad in DANGEROUS_SCHEME_PREFIXES:
        if clean_url_lower.startswith(bad):
            return True
    return clean_url_lower.startswith(("//", "/\\", "\\"))


def is_safe_url(raw_url: str) -> bool:
    """Return True if URL is allowed, False if dangerous or disallowed.

    Allowed schemes: https, mailto, attachment, and safe relative #frag or /path.
    Explicitly denied: javascript, vbscript, data, file, blob, //protocol-relative.
    """
    if not raw_url:
        return False

    url = raw_url.strip()
    if url.startswith("<") and url.endswith(">"):
        url = url[1:-1].strip()

    url = html.unescape(url).strip()
    with contextlib.suppress(Exception):
        url = urllib.parse.unquote(url)

    clean_url = "".join(c for c in url if ord(c) > SPACE_CODE_POINT and ord(c) != DEL_CODE_POINT)
    clean_url_lower = clean_url.lower()

    if _has_dangerous_scheme(clean_url_lower):
        return False

    if clean_url.startswith("#") or re.match(r"^/(?![/\\])", clean_url):
        return True

    return any(clean_url_lower.startswith(sch) for sch in ALLOWED_SCHEME_PREFIXES)


def _extract_url_from_target(target: str) -> str:
    """Extract raw URL part from a markdown link target (url "optional title")."""
    target = target.strip()
    if target.startswith("<"):
        m = re.match(r"^<([^>]+)>", target)
        if m:
            return m.group(1).strip()
    parts = target.split(None, 1)
    return parts[0] if parts else ""


def _find_matching_paren(token: str, paren_start: int, limit: int | None = None) -> int:
    """Find matching close parenthesis, respecting escapes, <angles>, and balanced quotes."""
    end = len(token) if limit is None else min(limit, len(token))
    matched = _scan_matching_paren(token, paren_start, end, respect_quotes=True)
    if matched != -1:
        return matched
    return _scan_matching_paren(token, paren_start, end, respect_quotes=False)


def _consume_quoted_or_angled(token: str, start: int, end: int, stopper: tuple[str, ...]) -> int:
    """Advance past a delimited quote or angle-bracket run ending at any char in stopper."""
    idx = start + 1
    while idx < end:
        if token[idx] == "\\":
            idx += 2
            continue
        if token[idx] in stopper:
            return idx + 1
        idx += 1
    return end


def _scan_matching_paren(token: str, paren_start: int, end: int, *, respect_quotes: bool) -> int:
    """Scan forward from paren_start to end to find the closing ')'."""
    paren_depth = 0
    idx = paren_start
    while idx < end:
        ch = token[idx]
        if ch == "\\":
            idx += 2
            continue
        if respect_quotes and ch in ('"', "'"):
            idx = _consume_quoted_or_angled(token, idx, end, (ch,))
            continue
        if ch == "<":
            idx = _consume_quoted_or_angled(token, idx, end, (">", "\n"))
            continue
        if ch == "(":
            paren_depth += 1
        elif ch == ")":
            paren_depth -= 1
            if paren_depth == 0:
                return idx
        idx += 1
    return -1


_REF_DEF_RE = re.compile(
    r"^(?P<prefix>[ \t]{0,3}(?:>[ \t]?)*[ \t]{0,3})"
    r"\[(?P<label>(?:[^\[\]\n\\]|\\.)+)\]:"
    r"[ \t]*(?:\n[ \t]*)?"
    r"(?P<dest><[^<>\n\\]*(?:\\.[^<>\n\\]*)*>|[^\s\x00-\x1f<>]+)"
    r"(?:[ \t]*(?:\n[ \t]*)?(?:\"(?:[^\"\\]|\\.)*\"|'(?:[^'\\]|\\.)*'|\((?:[^()\\]|\\.)*\)))?"
    r"[ \t]*(?=\n|$)",
    re.MULTILINE,
)


def _normalize_ref_label(label: str) -> str:
    """Normalize a Markdown link reference label per CommonMark matching rules."""
    return re.sub(r"\s+", " ", label.strip()).casefold()


def _split_fenced_segments(markdown: str) -> list[tuple[bool, str]]:
    """Split markdown into alternating (is_fenced_code, segment_text) chunks."""
    segments: list[tuple[bool, str]] = []
    cur_lines: list[str] = []
    in_code_block = False
    fence_char = ""
    fence_len = 0

    for line in markdown.split("\n"):
        stripped = line.strip()
        fence_match = re.match(r"^(`{3,}|~{3,})", stripped)
        if fence_match:
            fchars = fence_match.group(1)
            char = fchars[0]
            flen = len(fchars)
            if not in_code_block:
                if cur_lines:
                    segments.append((False, "\n".join(cur_lines)))
                    cur_lines = []
                in_code_block = True
                fence_char = char
                fence_len = flen
                cur_lines.append(line)
                continue
            if char == fence_char and flen >= fence_len:
                cur_lines.append(line)
                segments.append((True, "\n".join(cur_lines)))
                cur_lines = []
                in_code_block = False
                continue
        cur_lines.append(line)

    if cur_lines:
        segments.append((in_code_block, "\n".join(cur_lines)))
    return segments


def _make_code_sentinel_prefix(text: str) -> str:
    """Return an alphanumeric sentinel prefix guaranteed absent from text."""
    candidate = "__KBGFLINKCODE__"
    idx = 0
    while candidate in text:
        idx += 1
        candidate = f"__KBGFLINKCODE_{idx}__"
    return candidate


def _mask_matched_code_spans_in_para(paragraph: str, prefix: str, spans: list[str]) -> str:
    """Mask only matched CommonMark backtick spans inside a single paragraph."""
    tokens = re.split(r"(`+)", paragraph)
    out: list[str] = []
    idx = 0
    n = len(tokens)
    while idx < n:
        tok = tokens[idx]
        if not tok:
            idx += 1
            continue
        if tok.startswith("`"):
            close_idx = -1
            for j in range(idx + 1, n):
                if tokens[j] == tok:
                    close_idx = j
                    break
            if close_idx != -1:
                span_idx = len(spans)
                spans.append("".join(tokens[idx : close_idx + 1]))
                out.append(f"{prefix}{span_idx}X")
                idx = close_idx + 1
                continue
        out.append(tok)
        idx += 1
    return "".join(out)


def _mask_non_code_segment(segment: str) -> tuple[str, str, list[str]]:
    """Mask matched inline code spans per paragraph inside a non-fence segment."""
    prefix = _make_code_sentinel_prefix(segment)
    spans: list[str] = []
    parts = re.split(r"(\n[ \t]*\n)", segment)
    masked_parts = [
        p if idx % 2 == 1 else _mask_matched_code_spans_in_para(p, prefix, spans)
        for idx, p in enumerate(parts)
    ]
    return "".join(masked_parts), prefix, spans


def _restore_code_spans(text: str, prefix: str, spans: list[str]) -> str:
    """Restore previously masked inline code spans."""
    for idx, raw_span in enumerate(spans):
        text = text.replace(f"{prefix}{idx}X", raw_span)
    return text


def _strip_unsafe_ref_defs(segment: str) -> tuple[str, set[str], int]:
    """Remove unsafe [id]: url link reference definitions and return disarmed labels."""
    disarmed_refs: set[str] = set()
    removed_ranges: list[tuple[int, int]] = []
    for match in _REF_DEF_RE.finditer(segment):
        dest = match.group("dest")
        if is_safe_url(dest):
            continue
        disarmed_refs.add(_normalize_ref_label(match.group("label")))
        start, end = match.span()
        if end < len(segment) and segment[end] == "\n":
            end += 1
        elif start > 0 and segment[start - 1] == "\n":
            start -= 1
        removed_ranges.append((start, end))

    if not removed_ranges:
        return segment, disarmed_refs, 0

    chunks: list[str] = []
    cursor = 0
    for start, end in removed_ranges:
        chunks.append(segment[cursor:start])
        cursor = end
    chunks.append(segment[cursor:])
    cleaned = "".join(chunks)
    cleaned = re.sub(r"\n{3,}", "\n\n", cleaned)
    return cleaned, disarmed_refs, len(removed_ranges)


def _build_bracket_map(text: str) -> dict[int, int]:
    """Map every balanced opening '[' index to its matching ']' index in O(N)."""
    pairs: dict[int, int] = {}
    stack: list[int] = []
    idx = 0
    n = len(text)
    while idx < n:
        ch = text[idx]
        if ch == "\\":
            idx += 2
            continue
        if ch == "[":
            stack.append(idx)
        elif ch == "]" and stack:
            pairs[stack.pop()] = idx
        idx += 1
    return pairs


@dataclass
class _ScanFrame:
    """Iterative frame for nested Markdown link scanning."""

    pos: int
    end: int
    out: list[str]
    wrap_prefix: str = ""
    wrap_suffix: str = ""


@dataclass(frozen=True)
class _LinkScanCtx:
    """Shared read-only state for iterative link disarming."""

    text: str
    pairs: dict[int, int]
    disarmed_refs: set[str]


def _disarm_text_links(text: str, disarmed_refs: set[str]) -> tuple[str, int]:
    """Disarm nested, multi-line, and reference-linked dangerous URLs in O(N)."""
    ctx = _LinkScanCtx(
        text=text,
        pairs=_build_bracket_map(text),
        disarmed_refs=disarmed_refs,
    )
    stack: list[_ScanFrame] = [_ScanFrame(pos=0, end=len(text), out=[])]
    disarmed = 0

    while stack:
        frame = stack[-1]
        while frame.pos < frame.end:
            pos = frame.pos
            if text[pos] == "\\":
                step = min(2, frame.end - pos)
                frame.out.append(text[pos : pos + step])
                frame.pos += step
                continue

            is_img = pos + 1 < frame.end and text[pos : pos + 2] == "!["
            bracket_idx = pos + 1 if is_img else (pos if text[pos] == "[" else -1)
            close_idx = ctx.pairs.get(bracket_idx, -1) if bracket_idx != -1 else -1

            if close_idx == -1 or close_idx >= frame.end:
                frame.out.append(text[pos])
                frame.pos += 1
                continue

            child = _try_open_link_frame(
                ctx,
                bracket_idx,
                close_idx,
                frame.end,
                is_img=is_img,
            )
            if child is None:
                frame.out.append(text[pos])
                frame.pos += 1
                continue

            child_frame, resume_pos, delta = child
            disarmed += delta
            frame.pos = resume_pos
            stack.append(child_frame)
            break
        else:
            finished = f"{frame.wrap_prefix}{''.join(frame.out)}{frame.wrap_suffix}"
            stack.pop()
            if not stack:
                return finished, disarmed
            stack[-1].out.append(finished)

    return text, disarmed  # pragma: no cover


def _try_open_link_frame(
    ctx: _LinkScanCtx,
    bracket_idx: int,
    close_idx: int,
    frame_end: int,
    *,
    is_img: bool,
) -> tuple[_ScanFrame, int, int] | None:
    """Inspect balanced [...] at close_idx for inline or reference link syntax."""
    text = ctx.text
    next_idx = close_idx + 1
    prefix = "![" if is_img else "["

    if next_idx < frame_end and text[next_idx] == "(":
        paren_end = _find_matching_paren(text, next_idx, frame_end)
        if paren_end != -1:
            target = text[next_idx + 1 : paren_end]
            url = _extract_url_from_target(target)
            if is_safe_url(url):
                return (
                    _ScanFrame(
                        pos=bracket_idx + 1,
                        end=close_idx,
                        out=[],
                        wrap_prefix=prefix,
                        wrap_suffix=f"]({target})",
                    ),
                    paren_end + 1,
                    0,
                )
            return (
                _ScanFrame(pos=bracket_idx + 1, end=close_idx, out=[]),
                paren_end + 1,
                1,
            )

    if next_idx < frame_end and text[next_idx] == "[":
        ref_close = ctx.pairs.get(next_idx, -1)
        if ref_close != -1 and ref_close < frame_end:
            raw_ref = text[next_idx + 1 : ref_close]
            ref_lookup = raw_ref if raw_ref.strip() else text[bracket_idx + 1 : close_idx]
            if _normalize_ref_label(ref_lookup) in ctx.disarmed_refs:
                return (
                    _ScanFrame(pos=bracket_idx + 1, end=close_idx, out=[]),
                    ref_close + 1,
                    1,
                )
            return (
                _ScanFrame(
                    pos=bracket_idx + 1,
                    end=close_idx,
                    out=[],
                    wrap_prefix=prefix,
                    wrap_suffix=f"][{raw_ref}]",
                ),
                ref_close + 1,
                0,
            )

    if _normalize_ref_label(text[bracket_idx + 1 : close_idx]) in ctx.disarmed_refs:
        return (
            _ScanFrame(pos=bracket_idx + 1, end=close_idx, out=[]),
            next_idx,
            1,
        )

    return None


def disarm_dangerous_markdown_links(markdown: str) -> tuple[str, int]:
    """Disarm dangerous links in markdown outside code blocks and code spans.

    Validates inline links/images, nested-bracket links, multi-line links, and
    reference-style link definitions ([id]: url) against is_safe_url, replacing
    dangerous [label](url) with label and ![alt](url) with alt.

    Returns:
        Tuple of (disarmed_markdown, count_of_disarmed_links).

    """
    segments = _split_fenced_segments(markdown)
    masked_entries: list[tuple[bool, str, str, list[str]]] = []
    disarmed_refs: set[str] = set()
    total_disarmed = 0

    for is_code, seg_text in segments:
        if is_code:
            masked_entries.append((True, seg_text, "", []))
            continue
        masked, prefix, spans = _mask_non_code_segment(seg_text)
        cleaned_seg, seg_refs, ref_count = _strip_unsafe_ref_defs(masked)
        disarmed_refs.update(seg_refs)
        total_disarmed += ref_count
        masked_entries.append((False, cleaned_seg, prefix, spans))

    out_segments: list[str] = []
    for is_code, seg_text, prefix, spans in masked_entries:
        if is_code:
            out_segments.append(seg_text)
            continue
        disarmed_seg, link_count = _disarm_text_links(seg_text, disarmed_refs)
        total_disarmed += link_count
        out_segments.append(_restore_code_spans(disarmed_seg, prefix, spans))

    return "\n".join(out_segments), total_disarmed


class AstNode:
    """Node in sanitized HTML AST."""

    def __init__(self, tag: str, attrs: dict[str, str] | None = None) -> None:
        """Initialize AST node."""
        self.tag = tag
        self.attrs = attrs or {}
        self.children: list[AstNode] = []
        self.text: str = ""


class AstBuilder(HTMLParser):
    """Parses sanitized HTML into a lightweight AstNode tree."""

    VOID_TAGS: frozenset[str] = frozenset({"br", "hr", "img", "input"})

    def __init__(self) -> None:
        """Initialize builder with root node."""
        super().__init__()
        self.root = AstNode("[root]")
        self.stack = [self.root]

    def handle_starttag(self, tag: str, attrs: list[tuple[str, str | None]]) -> None:
        """Handle opening element tag."""
        attr_dict = {k: v for k, v in attrs if v is not None}
        node = AstNode(tag.lower(), attr_dict)
        self.stack[-1].children.append(node)
        if node.tag not in self.VOID_TAGS:
            self.stack.append(node)

    def handle_endtag(self, tag: str) -> None:
        """Handle closing element tag."""
        t = tag.lower()
        for i in range(len(self.stack) - 1, 0, -1):
            if self.stack[i].tag == t:
                self.stack = self.stack[:i]
                break

    def handle_data(self, data: str) -> None:
        """Handle text data."""
        node = AstNode("#text")
        node.text = data
        self.stack[-1].children.append(node)


def _get_text_content(node: AstNode) -> str:
    """Extract concatenated text content from node subtree."""
    if node.tag == "#text":
        return node.text
    return "".join(_get_text_content(c) for c in node.children)


def _wrap_inline(inner: str, marker: str) -> str:
    """Wrap inline text in markdown markers while preserving outer whitespace."""
    if not inner.strip():
        return inner
    lead_ws = inner[: len(inner) - len(inner.lstrip())]
    trail_ws = inner[len(inner.rstrip()) :]
    core = inner.strip()
    return f"{lead_ws}{marker}{core}{marker}{trail_ws}"


def compute_backtick_fence(code_text: str, *, min_len: int = 3) -> str:
    """Return a backtick fence strictly longer than any contiguous backtick run in code_text."""
    max_run = max((len(m.group(0)) for m in re.finditer(r"`+", code_text)), default=0)
    return "`" * max(min_len, max_run + 1)


def _serialize_pre(node: AstNode) -> str:
    """Serialize pre/code block to dynamically fenced code block."""
    lang = ""
    for c in node.children:
        if c.tag == "code" and "class" in c.attrs:
            m = re.match(r"^language-([a-z0-9_+-]{1,32})$", c.attrs["class"])
            if m:
                lang = m.group(1)
                break
    code_text = _get_text_content(node).strip("\r\n")
    fence = compute_backtick_fence(code_text, min_len=3)
    return f"\n\n{fence}{lang}\n{code_text}\n{fence}\n\n"


def _serialize_blockquote(node: AstNode, list_depth: int) -> str:
    """Serialize blockquote lines with > prefix."""
    inner = "".join(_serialize_ast_node(c, list_depth) for c in node.children).strip()
    lines = inner.split("\n")
    quoted_lines = [f"> {line}" if line.strip() else ">" for line in lines]
    return "\n\n" + "\n".join(quoted_lines) + "\n\n"


def _serialize_list(node: AstNode, list_depth: int) -> str:
    """Serialize ul or ol list items to GFM list."""
    out_items: list[str] = []
    is_ordered = node.tag == "ol"
    item_idx = 1
    indent = "  " * list_depth

    for child in node.children:
        if child.tag == "#text" and not child.text.strip():
            continue
        if child.tag != "li":
            continue

        prefix = f"{indent}{item_idx}. " if is_ordered else f"{indent}- "
        item_idx += 1
        has_checkbox = False
        checkbox_checked = False
        li_parts: list[str] = []

        for li_child in child.children:
            if (
                not has_checkbox
                and li_child.tag == "input"
                and li_child.attrs.get("type") == "checkbox"
            ):
                has_checkbox = True
                checkbox_checked = "checked" in li_child.attrs
                continue
            if li_child.tag in {"ul", "ol"}:
                if li_parts:
                    li_parts[-1] = li_parts[-1].rstrip()
                li_parts.append(_serialize_ast_node(li_child, list_depth + 1))
            else:
                li_parts.append(_serialize_ast_node(li_child, list_depth))

        if has_checkbox:
            prefix = f"{indent}- [x] " if checkbox_checked else f"{indent}- [ ] "

        item_text = "".join(li_parts).strip()
        out_items.append(f"{prefix}{item_text}")

    if list_depth > 0:
        return "\n" + "\n".join(out_items)
    return "\n\n" + "\n".join(out_items) + "\n\n"


def _collect_table_rows(
    node: AstNode, list_depth: int, rows: list[list[str]], alignments: list[str]
) -> None:
    """Recursively collect rows and alignments from table elements."""
    if node.tag == "tr":
        cell_texts: list[str] = []
        for cell in node.children:
            if cell.tag in {"th", "td"}:
                t = "".join(_serialize_ast_node(c, list_depth) for c in cell.children).strip()
                t = t.replace("\n", " ").replace("|", "\\|")
                cell_texts.append(t)
                if len(alignments) < len(cell_texts):
                    align = cell.attrs.get("align", "").lower()
                    if align == "center":
                        alignments.append(":---:")
                    elif align == "right":
                        alignments.append("---:")
                    elif align == "left":
                        alignments.append(":---")
                    else:
                        alignments.append("---")
        if cell_texts:
            rows.append(cell_texts)
    else:
        for c in node.children:
            _collect_table_rows(c, list_depth, rows, alignments)


def _serialize_table(node: AstNode, list_depth: int) -> str:
    """Serialize HTML table to GFM pipe table."""
    rows: list[list[str]] = []
    alignments: list[str] = []
    _collect_table_rows(node, list_depth, rows, alignments)
    if not rows:
        return ""

    max_cols = max(len(r) for r in rows)
    if len(alignments) < max_cols:
        alignments.extend(["---"] * (max_cols - len(alignments)))

    lines: list[str] = []
    header = rows[0] + [""] * (max_cols - len(rows[0]))
    lines.append("| " + " | ".join(header) + " |")
    lines.append("| " + " | ".join(alignments[:max_cols]) + " |")
    for r in rows[1:]:
        padded = r + [""] * (max_cols - len(r))
        lines.append("| " + " | ".join(padded) + " |")
    return "\n\n" + "\n".join(lines) + "\n\n"


def _serialize_inline_element(node: AstNode, list_depth: int) -> str:
    """Serialize inline formatting tags."""
    tag = node.tag
    if tag in {"strong", "b"}:
        return _wrap_inline(
            "".join(_serialize_ast_node(c, list_depth) for c in node.children), "**"
        )
    if tag in {"em", "i"}:
        return _wrap_inline("".join(_serialize_ast_node(c, list_depth) for c in node.children), "*")
    if tag in {"del", "s"}:
        return _wrap_inline(
            "".join(_serialize_ast_node(c, list_depth) for c in node.children), "~~"
        )
    if tag == "code":
        inner = re.sub(r"\n[ \t]*\n+", " ", _get_text_content(node))
        if "`" in inner:
            delim = compute_backtick_fence(inner, min_len=2)
            return f"{delim} {inner} {delim}"
        return f"`{inner}`"
    return ""


def _serialize_link_or_image(node: AstNode, list_depth: int) -> str:
    """Serialize a or img elements."""
    if node.tag == "a":
        href = node.attrs.get("href", "")
        inner = "".join(_serialize_ast_node(c, list_depth) for c in node.children).strip()
        if href and is_safe_url(href):
            return f"[{inner}]({href})"
        return inner
    if node.tag == "img":
        src = node.attrs.get("src", "")
        alt = html.escape(node.attrs.get("alt", ""), quote=False)
        if src and is_safe_url(src):
            return f"![{alt}]({src})"
        return alt
    return ""


def _serialize_details(node: AstNode, list_depth: int) -> str:
    """Serialize details/summary elements."""
    summary_text = "Details"
    body_parts: list[str] = []
    for c in node.children:
        if c.tag == "summary":
            raw_sum = re.sub(r"\s+", " ", _get_text_content(c)).strip()
            summary_text = html.escape(raw_sum, quote=False)
        else:
            body_parts.append(_serialize_ast_node(c, list_depth))
    body = "".join(body_parts).strip()
    return f"\n\n<details>\n<summary>{summary_text}</summary>\n\n{body}\n</details>\n\n"


def _serialize_heading(node: AstNode, list_depth: int) -> str:
    """Serialize heading h1..h6 to markdown."""
    level = int(node.tag[1])
    inner = "".join(_serialize_ast_node(c, list_depth) for c in node.children).strip()
    return f"\n\n{'#' * level} {inner}\n\n"


def _serialize_block(node: AstNode, list_depth: int) -> str:
    """Serialize p, br, hr blocks."""
    if node.tag == "p":
        inner = "".join(_serialize_ast_node(c, list_depth) for c in node.children).strip()
        return f"\n\n{inner}\n\n"
    if node.tag == "br":
        return "\n"
    return "\n\n---\n\n"


def _serialize_compound(node: AstNode, list_depth: int) -> str:
    """Serialize compound containers: pre, blockquote, lists, tables, details."""
    tag = node.tag
    if tag == "pre":
        return _serialize_pre(node)
    if tag == "blockquote":
        return _serialize_blockquote(node, list_depth)
    if tag in {"ul", "ol"}:
        return _serialize_list(node, list_depth)
    if tag == "table":
        return _serialize_table(node, list_depth)
    if tag == "details":
        return _serialize_details(node, list_depth)
    return "".join(_serialize_ast_node(c, list_depth) for c in node.children)


def _serialize_ast_node(node: AstNode, list_depth: int = 0) -> str:
    """Serialize an AstNode to canonical GFM Markdown."""
    tag = node.tag
    if tag == "#text":
        return html.escape(node.text, quote=False)
    if tag in {"strong", "b", "em", "i", "del", "s", "code"}:
        return _serialize_inline_element(node, list_depth)
    if tag in {"a", "img"}:
        return _serialize_link_or_image(node, list_depth)
    if tag in {"h1", "h2", "h3", "h4", "h5", "h6"}:
        return _serialize_heading(node, list_depth)
    if tag in {"p", "br", "hr"}:
        return _serialize_block(node, list_depth)
    return _serialize_compound(node, list_depth)


def nh3_sanitize_and_serialize_gfm(html_str: str) -> str:
    """Sanitize HTML via nh3 and serialize the resulting AST to canonical GFM Markdown."""
    if not html_str:
        return ""
    cleaned = nh3_clean_html(html_str)
    parser = AstBuilder()
    parser.feed(cleaned)
    parser.close()
    gfm = _serialize_ast_node(parser.root)
    return re.sub(r"\n{3,}", "\n\n", gfm).strip()
