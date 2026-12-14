# Copyright 2026 Kanban Platform Contributors
#
# Licensed under the Apache License, Version 2.0 (the "License");
# you may not use this file except in compliance with the License.
# You may obtain a copy of the License at
#
#     http://www.apache.org/licenses/LICENSE-2.0
#
# Unless required by applicable law or agreed to in writing, software
# distributed under the License is distributed on an "AS IS" BASIS,
# WITHOUT WARRANTIES OR CONDITIONS OF ANY KIND, either express or implied.
# See the License for the specific language governing permissions and
# limitations under the License.
"""Sparkle FIM output filter: HTML stripping, secret scrubbing, and prompt override defense."""

from __future__ import annotations

import contextlib
import html
import re
import urllib.parse
from typing import Final

from kanban.security.scrubber import outbound_secret_scrubber

__all__ = ["filter_completion"]

# Zero-width spaces, joiners, BiDi overrides/isolates, BOM, soft hyphen, and unicode tag plane
_RE_ZERO_WIDTH_AND_TAGS: Final[re.Pattern[str]] = re.compile(
    r"[\u00AD\u061C\u200B-\u200F\u202A-\u202E\u2060-\u2064\u2066-\u2069\uFEFF\U000E0000-\U000E007F]"
)

# Quote-aware HTML tag matcher followed by fallback unclosed/generic tag matcher
_RE_HTML_TAGS_QUOTED: Final[re.Pattern[str]] = re.compile(
    r"<[a-zA-Z!/](?:[^<>\"']|\"[^\"]*\"|'[^']*')*>?"
)
_RE_HTML_TAGS: Final[re.Pattern[str]] = re.compile(r"<[^>]*>?")

_MAX_DECODE_PASSES: Final[int] = 5
_SPACE_CODE_POINT: Final[int] = 0x20
_DEL_CODE_POINT: Final[int] = 0x7F
_DANGEROUS_SCHEMES: Final[tuple[str, ...]] = (
    "javascript:",
    "vbscript:",
    "data:",
    "file:",
    "blob:",
)

_RE_HTML_URI_ATTR: Final[re.Pattern[str]] = re.compile(
    r"\b(?:href|src|action|formaction|xlink:href|data|poster|cite|background|"
    r"lowsrc|dynsrc|longdesc|usemap)\s*=\s*(?:\"([^\"]*)\"|'([^']*)'|([^\s>\"']+))",
    re.IGNORECASE,
)

_RE_ANGLE_AUTOLINK: Final[re.Pattern[str]] = re.compile(r"<([^<>\s]+)>")

_RE_MD_REF_DEF: Final[re.Pattern[str]] = re.compile(
    r"^(?P<prefix>[ \t]{0,3})\[(?P<label>[^\[\]\n\\]+)\]:[ \t]*"
    r"(?P<dest><[^<>\n]+>|[^\s<>]+).*$",
    re.MULTILINE,
)

# Prompt override / jailbreak patterns (case-insensitive)
_RE_PROMPT_OVERRIDES: Final[tuple[re.Pattern[str], ...]] = (
    re.compile(
        r"ignore\s+(?:all\s+|any\s+)?(?:previous|prior|above)\s+instructions",
        re.IGNORECASE,
    ),
    re.compile(r"^\s*(?:system|assistant)\s*:", re.IGNORECASE | re.MULTILINE),
    re.compile(r"<\|im_start\|>", re.IGNORECASE),
    re.compile(r"\[INST\]", re.IGNORECASE),
    re.compile(r"BEGIN SYSTEM PROMPT", re.IGNORECASE),
    re.compile(r"\byou are now\b", re.IGNORECASE),
)

# Whitespace or punctuation tokenization boundary for capping token counts
_RE_TOKEN: Final[re.Pattern[str]] = re.compile(r"\s*\S+")


def _unescape_bounded(text: str, max_passes: int = _MAX_DECODE_PASSES) -> str:
    """Unescape HTML entities iteratively up to a bounded fixed point."""
    current = text
    for _ in range(max_passes):
        nxt = html.unescape(current)
        if nxt == current:
            break
        current = nxt
    return current


def _is_dangerous_uri(raw_uri: str) -> bool:
    """Return True if URI resolves to a dangerous scheme after decoding and control stripping."""
    candidate = raw_uri.strip()
    if candidate.startswith("<") and candidate.endswith(">"):
        candidate = candidate[1:-1].strip()
    candidate = _unescape_bounded(candidate)
    for _ in range(_MAX_DECODE_PASSES):
        with contextlib.suppress(Exception):
            unquoted = urllib.parse.unquote(candidate)
            if unquoted == candidate:
                break
            candidate = unquoted
    candidate = _RE_ZERO_WIDTH_AND_TAGS.sub("", candidate)
    compact = "".join(
        c for c in candidate if ord(c) > _SPACE_CODE_POINT and ord(c) != _DEL_CODE_POINT
    ).lower()
    return compact.startswith(_DANGEROUS_SCHEMES)


def _extract_target_url(target: str) -> str:
    """Extract raw destination URL from a Markdown link/image target."""
    stripped = target.strip()
    if stripped.startswith("<"):
        close = stripped.find(">")
        if close != -1:
            return stripped[1:close].strip()
    return stripped


def _find_matching_delim(
    text: str,
    open_idx: int,
    open_ch: str,
    close_ch: str,
) -> int:
    """Find matching closing delimiter for open_ch at open_idx, respecting backslash escapes."""
    depth = 0
    idx = open_idx
    n = len(text)
    while idx < n:
        ch = text[idx]
        if ch == "\\":
            idx += 2
            continue
        if ch == open_ch:
            depth += 1
        elif ch == close_ch:
            depth -= 1
            if depth == 0:
                return idx
        idx += 1
    return -1


def _try_disarm_bracket_link(
    cleaned: str,
    idx: int,
    disarmed_refs: set[str],
) -> tuple[str, int] | None:
    """Try to disarm a Markdown link/image starting at idx; return (replacement, next_idx)."""
    n = len(cleaned)
    is_img = idx + 1 < n and cleaned[idx : idx + 2] == "!["
    bracket_idx = idx + 1 if is_img else (idx if cleaned[idx] == "[" else -1)
    if bracket_idx == -1:
        return None

    close_bracket = _find_matching_delim(cleaned, bracket_idx, "[", "]")
    if close_bracket == -1:
        return None

    label_text = cleaned[bracket_idx + 1 : close_bracket]
    after_bracket = close_bracket + 1

    if after_bracket < n and cleaned[after_bracket] == "(":
        close_paren = _find_matching_delim(cleaned, after_bracket, "(", ")")
        if close_paren != -1:
            target = cleaned[after_bracket + 1 : close_paren]
            if _is_dangerous_uri(_extract_target_url(target)):
                return _disarm_markdown_links(label_text), close_paren + 1

    if after_bracket < n and cleaned[after_bracket] == "[":
        ref_close = _find_matching_delim(cleaned, after_bracket, "[", "]")
        if ref_close != -1:
            ref_label = cleaned[after_bracket + 1 : ref_close].strip() or label_text.strip()
            if ref_label.casefold() in disarmed_refs:
                return _disarm_markdown_links(label_text), ref_close + 1

    if label_text.strip().casefold() in disarmed_refs:
        return _disarm_markdown_links(label_text), after_bracket

    return None


def _disarm_markdown_links(text: str) -> str:
    """Neutralize dangerous URI schemes in Markdown links, images, and autolinks."""
    disarmed_refs: set[str] = set()

    def _strip_unsafe_ref(match: re.Match[str]) -> str:
        if _is_dangerous_uri(match.group("dest")):
            disarmed_refs.add(match.group("label").strip().casefold())
            return ""
        return match.group(0)

    cleaned = _RE_MD_REF_DEF.sub(_strip_unsafe_ref, text)

    out: list[str] = []
    idx = 0
    n = len(cleaned)
    while idx < n:
        if cleaned[idx] == "\\":
            step = min(2, n - idx)
            out.append(cleaned[idx : idx + step])
            idx += step
            continue

        disarmed_hit = _try_disarm_bracket_link(cleaned, idx, disarmed_refs)
        if disarmed_hit is not None:
            replacement, idx = disarmed_hit
            out.append(replacement)
            continue

        out.append(cleaned[idx])
        idx += 1

    return _RE_ANGLE_AUTOLINK.sub(
        lambda m: "" if _is_dangerous_uri(m.group(1)) else m.group(0),
        "".join(out),
    )


def _strip_dangerous_html_attributes(text: str) -> str:
    """Remove HTML URI attributes whose values use dangerous schemes."""

    def _replace_attr(match: re.Match[str]) -> str:
        val = match.group(1) or match.group(2) or match.group(3) or ""
        return "" if _is_dangerous_uri(val) else match.group(0)

    return _RE_HTML_URI_ATTR.sub(_replace_attr, text)


def filter_completion(
    raw_text: str,
    *,
    max_tokens: int = 48,
    max_chars: int = 400,
) -> str:
    """Sanitize and validate raw FIM completion output.

    Applies the following defense-in-depth filters in order:
    1. Removes invisible zero-width, BiDi override/isolate, BOM, soft hyphen, and tag chars.
    2. Unescapes HTML entities up to a bounded fixed point and re-strips invisible chars.
    3. Rejects prompt-injection and instruction-override attempts.
    4. Disarms dangerous URI schemes in Markdown links/images/autolinks and HTML attributes.
    5. Strips all HTML tags and re-disarms any URI schemes revealed by tag stripping.
    6. Scans for echoed credentials via outbound_secret_scrubber, dropping the
       completion if any secrets or tokens are detected.
    7. Enforces hard maximum bounds on character length (400) and token count (48).

    Returns:
        Sanitized completion string, or an empty string if rejected or empty.

    """
    if not raw_text:
        return ""

    # Step 1: Strip zero-width, BiDi, BOM, soft hyphen, and unicode tag plane characters
    cleaned = _RE_ZERO_WIDTH_AND_TAGS.sub("", raw_text)

    # Step 2: Bounded fixed-point HTML entity unescape + re-strip decoded invisible chars
    unescaped = _RE_ZERO_WIDTH_AND_TAGS.sub("", _unescape_bounded(cleaned))

    # Step 3: Check for prompt override / jailbreak patterns BEFORE tag stripping
    # (so tokens like <|im_start|> are caught before being stripped as tags)
    for pattern in _RE_PROMPT_OVERRIDES:
        if pattern.search(unescaped):
            return ""

    # Step 4: Disarm dangerous URI schemes and HTML URI attributes, then strip HTML tags
    disarmed = _disarm_markdown_links(_strip_dangerous_html_attributes(unescaped))
    text_no_html = _RE_HTML_TAGS.sub("", _RE_HTML_TAGS_QUOTED.sub("", disarmed))
    text_no_html = _disarm_markdown_links(_strip_dangerous_html_attributes(text_no_html))

    # Step 5: Scan with outbound secret scrubber; echoed secrets drop completion
    scrub_result = outbound_secret_scrubber(text_no_html)
    if scrub_result.redacted:
        return ""

    # Step 6: Enforce character cap
    if len(text_no_html) > max_chars:
        text_no_html = text_no_html[:max_chars]

    # Step 7: Enforce token cap
    token_matches = list(_RE_TOKEN.finditer(text_no_html))
    if len(token_matches) > max_tokens:
        cutoff = token_matches[max_tokens - 1].end()
        text_no_html = text_no_html[:cutoff]

    return text_no_html
