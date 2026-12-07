"""Regression and security tests for SEC-CNTWEB-010 (KAN-684).

Validates hidden-DOM paste-jacking pruner bypass closures (multi-line Markdown
blocks, plain-text normalization, standalone summary lines, !important CSS
declarations, HTML character-entity decoding, duplicate attribute precedence,
4/8-digit hex alpha, CSS Color 4 space/slash alpha, transform:scale(0), and
CSS escape codepoint bounds) alongside happy-path and mode compatibility checks.
"""

from __future__ import annotations

import pytest

from kanban.content.hidden_dom import (
    MAX_DEPTH,
    MAX_NODES,
    decode_css_escapes,
    parse_css_color,
    parse_inline_style_declarations,
    prune_hidden_dom,
)
from kanban.content.normalize import (
    is_hostile_paste,
    normalize_inspect,
    normalize_markdown,
    normalize_plain_text,
)
from kanban.content.unicode_guard import ContentNormalizeError

CANARY = "SEC_CNTWEB_010_HIDDEN_CANARY_PAYLOAD"
OPACITY_BOUNDARY_PASS = 0.06
OPACITY_BOUNDARY_HIDE = 0.05
EXPECTED_LOW_RGB = (20, 30, 40)
EXPECTED_DARK_RGB = (10, 20, 30)
EXPECTED_PCT_RGB = (255, 128, 0)
HEX_BOUNDARY_SCALAR = chr(0x10FFFF)


# ---------------------------------------------------------------------------
# 1. Authorized Happy-Path Non-Regression (Positive)
# ---------------------------------------------------------------------------


def test_happy_path_markdown_elements_preserved() -> None:
    """Visible Markdown, code fences, inline code, tables, and details survive."""
    md = (
        "# Heading\n\n"
        'Paragraph with `inline <span style="display:none">code</span>` preserved.\n\n'
        "| Key | Value |\n"
        "| --- | ----- |\n"
        "| alpha | 1 |\n\n"
        "```html\n"
        '<div style="display:none">example snippet in fence</div>\n'
        "```\n\n"
        "<details>\n"
        "<summary>Visible details title</summary>\n\n"
        "Body inside details with 2 < 5 comparison.\n\n"
        "</details>\n"
    )
    res = normalize_inspect(md, mode="markdown")
    assert res.hidden_nodes_pruned == 0
    assert "# Heading" in res.output_markdown
    assert '<span style="display:none">code</span>' in res.output_markdown
    assert '<div style="display:none">example snippet in fence</div>' in res.output_markdown
    assert "<summary>Visible details title</summary>" in res.output_markdown
    assert "2 < 5" in res.output_markdown


def test_happy_path_visible_colors_and_scale_preserved() -> None:
    """Opaque CSS Color 4, valid 8-digit hex alpha, and scale(1) are preserved."""
    html = (
        '<p style="color: rgb(20 30 40 / 0.9); transform: scale(1);">Visible Color 4</p>'
        '<span style="color: #112233ff; opacity: 0.06;">Opaque Hex8</span>'
    )
    pruned, reasons = prune_hidden_dom(html)
    assert reasons == []
    assert "Visible Color 4" in pruned
    assert "Opaque Hex8" in pruned
    assert parse_css_color("rgb(20 30 40 / 0.9)") == EXPECTED_LOW_RGB
    assert parse_css_color("rgb(10 20 30)") == EXPECTED_DARK_RGB
    assert parse_css_color("rgb(100% 50% 0% / 1)") == EXPECTED_PCT_RGB


def test_happy_path_plain_text_preserves_visible_content() -> None:
    """Plain text normalization preserves normal characters and collapses newlines."""
    out = normalize_plain_text("Fix comparison a < b & c > d\nin sprint")
    assert "a < b & c > d" in out
    assert "in sprint" in out
    assert "\n" not in out


# ---------------------------------------------------------------------------
# 2. Exploit / Bypass Closure (SEC-CNTWEB-010 Negative Security Invariant)
# ---------------------------------------------------------------------------


def test_bypass_multiline_hidden_html_in_markdown_blocked() -> None:
    """Multi-line hidden HTML blocks and multi-line tags are pruned in Markdown mode."""
    payloads = [
        f'Visible intro\n<div style="display:none">\n{CANARY}\n</div>\nVisible outro',
        f'<span\nstyle="display:none">\n{CANARY}\n</span>\nVisible line',
        f'<div style="visibility:hidden">\nFirst hidden\n\n{CANARY}\n</div>',
        f'> Quoted visible\n> <span style="opacity:0">\n> {CANARY}\n> </span>',
        # Unmatched backtick on line 1 must not mask line 2+ HTML blocks
        f'Unclosed `backtick here\n<div style="display:none">\n{CANARY}\n</div>\nAfter',
    ]
    for md in payloads:
        res = normalize_inspect(md, mode="markdown")
        assert CANARY not in res.output_markdown, f"Leaked in: {res.output_markdown!r}"
        assert res.hidden_nodes_pruned >= 1


def test_bypass_standalone_summary_and_multiline_summary_pruned() -> None:
    """Standalone <summary> and multi-line <summary> lines prune hidden content."""
    standalone = (
        f'<details>\n<summary style="display:none">{CANARY}</summary>\nVisible body\n</details>'
    )
    res1 = normalize_inspect(standalone, mode="markdown")
    assert CANARY not in res1.output_markdown
    assert "Visible body" in res1.output_markdown
    assert res1.hidden_nodes_pruned >= 1

    nested = (
        "<details>\n"
        f'<summary>Heading <span style="font-size:0">{CANARY}</span></summary>\n'
        "Visible body\n"
        "</details>"
    )
    res2 = normalize_inspect(nested, mode="markdown")
    assert CANARY not in res2.output_markdown
    assert "Heading" in res2.output_markdown
    assert res2.hidden_nodes_pruned >= 1

    multiline_summary = (
        f'<details>\n<summary\nstyle="display:none">\n{CANARY}\n</summary>\nBody\n</details>'
    )
    res3 = normalize_inspect(multiline_summary, mode="markdown")
    assert CANARY not in res3.output_markdown


def test_bypass_plain_mode_prunes_hidden_dom_before_stripping_tags() -> None:
    """Plain-text mode runs prune_hidden_dom before nh3 tag removal."""
    single_line = f'Title prefix <span style="display:none">{CANARY}</span> suffix'
    out1 = normalize_plain_text(single_line)
    assert CANARY not in out1
    assert "Title prefix" in out1
    assert "suffix" in out1

    multi_line = f'Visible\n<div style="opacity:0">\n{CANARY}\n</div>\nEnd'
    res = normalize_inspect(multi_line, mode="plain")
    assert CANARY not in res.output_markdown
    assert res.hidden_nodes_pruned >= 1
    assert "Visible" in res.output_markdown
    assert "End" in res.output_markdown


def test_bypass_important_entities_and_duplicate_attrs() -> None:
    """!important, entity-encoded attributes, and duplicate attributes cannot bypass."""
    vectors = [
        f'<span style="display: none !important">{CANARY}</span>Visible',
        f'<span style="display:none !important; display:block">{CANARY}</span>Visible',
        f'<span style="opacity:0 !IMPORTANT; opacity:1">{CANARY}</span>Visible',
        f'<span style="&#100;isplay&#58;none">{CANARY}</span>Visible',
        f'<span style="&#x64;isplay&#58;&#110;one">{CANARY}</span>Visible',
        f'<span aria-hidden="&#116;rue">{CANARY}</span>Visible',
        f'<span style="display:none" style="color:black">{CANARY}</span>Visible',
        f'<span hidden="" hidden="false">{CANARY}</span>Visible',
    ]
    for html in vectors:
        pruned, reasons = prune_hidden_dom(html)
        assert CANARY not in pruned, f"Vector bypassed pruner: {html!r} -> {pruned!r}"
        assert reasons
        assert "Visible" in pruned

    decls = parse_inline_style_declarations("display: none !important; display: block; color: red")
    assert decls["display"] == "none"
    assert decls["color"] == "red"


def test_bypass_alpha_hex_color4_and_transform_scale_zero() -> None:
    """4/8-digit hex alpha, CSS Color 4 slash alpha, and scale(0) variants are pruned."""
    vectors = [
        f'<span style="color: #0000">{CANARY}</span>Visible',
        f'<span style="color: #ffffff00">{CANARY}</span>Visible',
        f'<span style="color: #11223305">{CANARY}</span>Visible',
        f'<span style="color: rgb(0 0 0 / 0)">{CANARY}</span>Visible',
        f'<span style="color: hsl(120 100% 50% / 0%)">{CANARY}</span>Visible',
        f'<span style="color: oklch(0.7 0.1 120 / 0.02)">{CANARY}</span>Visible',
        (
            f'<span style="background: rgb(255 255 255); color: rgb(255 255 255)">'
            f"{CANARY}</span>Visible"
        ),
        f'<span style="transform: scale(0)">{CANARY}</span>Visible',
        f'<span style="transform: translateX(10px) scaleX(0)">{CANARY}</span>Visible',
        f'<span style="transform: scaleY(0.0)">{CANARY}</span>Visible',
        f'<span style="transform: scale3d(1, 0, 1)">{CANARY}</span>Visible',
    ]
    for html in vectors:
        pruned, reasons = prune_hidden_dom(html)
        assert CANARY not in pruned, f"Color/scale vector bypassed: {html!r} -> {pruned!r}"
        assert reasons
        assert "Visible" in pruned


def test_bypass_css_escape_crash_dos_closed() -> None:
    """Out-of-range, zero, and surrogate CSS hex escapes never raise ValueError."""
    for escaped in (r"\ffffff", r"\110000", r"\0", r"\000000", r"\d800", r"\dfff"):
        decoded = decode_css_escapes(escaped)
        assert decoded == "\ufffd"

    # Valid CSS escape bypass still caught inside hidden style
    html = f'<span style="\\64isplay: \\6eone">{CANARY}</span>Visible'
    pruned, reasons = prune_hidden_dom(html)
    assert CANARY not in pruned
    assert reasons

    # Crash payload inside style attribute must not raise
    crash_html = f'<span style="color: \\ffffff; display: none">{CANARY}</span>Safe'
    pruned_crash, reasons_crash = prune_hidden_dom(crash_html)
    assert CANARY not in pruned_crash
    assert "Safe" in pruned_crash
    assert reasons_crash


# ---------------------------------------------------------------------------
# 3. Environment & Mode Compatibility Parity
# ---------------------------------------------------------------------------


def test_mode_compatibility_parity_across_auto_markdown_html_plain() -> None:
    """All normalize_inspect modes enforce hidden-DOM removal identically."""
    payload = f'Start\n<div style="display:none">\n{CANARY}\n</div>\nFinish'
    for mode in ("auto", "markdown", "html", "plain"):
        res = normalize_inspect(payload, mode=mode)
        assert CANARY not in res.output_markdown, f"Mode {mode} leaked canary"
        assert res.hidden_nodes_pruned >= 1
        assert "Start" in res.output_markdown
        assert "Finish" in res.output_markdown

    # Direct convenience wrapper parity
    md_out = normalize_markdown(payload)
    assert CANARY not in md_out
    assert "Start" in md_out


def test_mode_parity_preserves_fenced_and_blockquote_legitimate_markdown() -> None:
    """Legitimate Markdown fences and blockquotes are preserved alongside pruning."""
    md = (
        "```\n"
        f'<span style="display:none">{CANARY}</span>\n'
        "```\n\n"
        "> Visible quote line\n"
        f'> <span style="opacity:0">{CANARY}</span>\n'
    )
    res = normalize_inspect(md, mode="markdown")
    # Fence retains literal example; quote prunes hidden span
    assert res.output_markdown.count(CANARY) == 1
    assert "> Visible quote line" in res.output_markdown


# ---------------------------------------------------------------------------
# 4. Resource, Concurrency & Boundary Limits
# ---------------------------------------------------------------------------


def test_boundary_unicode_scalar_limits_and_alpha_thresholds() -> None:
    """Verify exact scalar boundaries (0x10FFFF vs 0x110000) and alpha 0.05 vs 0.06."""
    assert decode_css_escapes(r"\10ffff") == HEX_BOUNDARY_SCALAR
    assert decode_css_escapes(r"\110000") == "\ufffd"
    assert decode_css_escapes(r"\d7ff") == chr(0xD7FF)
    assert decode_css_escapes(r"\e000") == chr(0xE000)

    hidden_edge, r_hide = prune_hidden_dom(
        f'<span style="color: rgb(0 0 0 / {OPACITY_BOUNDARY_HIDE})">{CANARY}</span>Keep'
    )
    assert CANARY not in hidden_edge
    assert r_hide

    visible_edge, r_pass = prune_hidden_dom(
        f'<span style="color: rgb(0 0 0 / {OPACITY_BOUNDARY_PASS})">KeptAtSixPercent</span>'
    )
    assert "KeptAtSixPercent" in visible_edge
    assert r_pass == []


def test_boundary_deep_and_wide_dom_pruned_fail_closed() -> None:
    """Excessive depth or node counts raise ContentNormalizeError fail-closed."""
    deep = ("<div>" * (MAX_DEPTH + 10)) + CANARY + ("</div>" * (MAX_DEPTH + 10))
    with pytest.raises(ContentNormalizeError, match="HTML_COMPLEXITY_EXCEEDED"):
        prune_hidden_dom(deep)

    wide = "<span>x</span>" * (MAX_NODES + 5)
    with pytest.raises(ContentNormalizeError, match="HTML_COMPLEXITY_EXCEEDED"):
        prune_hidden_dom(wide)


def test_edge_nested_pruned_details_fences_backticks_and_hostile_paste() -> None:
    """Nested pruned details, double-backticks, nested fences, and is_hostile_paste."""
    nested_pruned = (
        f'<details style="display:none">\n'
        "<details>\n"
        "```\n"
        f"{CANARY}\n"
        "```\n"
        "</details>\n"
        f"<p>{CANARY}</p>\n"
        "</details>\n"
        "AfterPrunedDetails"
    )
    res_nested = normalize_inspect(nested_pruned, mode="markdown")
    assert CANARY not in res_nested.output_markdown
    assert "AfterPrunedDetails" in res_nested.output_markdown
    assert is_hostile_paste(nested_pruned, res_nested) is True

    # Double-backtick inline span containing single backtick + sentinel collision + inner fence
    edge_md = (
        "Use ``a `b` c`` and __KBCODESPAN__ safely.\n\n````markdown\n```\ninner fence\n```\n````\n"
    )
    res_edge = normalize_inspect(edge_md, mode="markdown")
    assert "``a `b` c``" in res_edge.output_markdown
    assert "__KBCODESPAN__" in res_edge.output_markdown
    assert is_hostile_paste(edge_md, res_edge) is False

    # Hostile script paste without hidden DOM
    xss_raw = "Hello <script>alert(1)</script>"
    res_xss = normalize_inspect(xss_raw, mode="markdown")
    assert is_hostile_paste(xss_raw, res_xss) is True
