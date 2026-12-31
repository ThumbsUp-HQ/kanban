# Copyright 2026 Kanban Platform Contributors
# Apache-2.0 License. See LICENSE for details.
"""Security tests for hidden-DOM, post-entity Unicode guard, and sentinel perf (KAN-971)."""

from __future__ import annotations

import time
from typing import Literal
from unittest.mock import patch

import pytest

from kanban.content.hidden_dom import (
    _strip_css_comments,
    decode_css_escapes,
    prune_hidden_dom,
)
from kanban.content.normalize import (
    _make_unique_sentinel,
    _process_markdown_segment,
    _restore_sentinels,
    normalize_inspect,
    normalize_to_markdown,
)
from kanban.content.unicode_guard import (
    ContentNormalizeError,
    strip_invisible_and_control_chars,
    strip_invisible_html_entities,
)

CANARY = "KAN971_SECRET_CANARY_PAYLOAD"


def test_strip_css_comments_unclosed_fail_closed() -> None:
    """Unclosed /* CSS comments are stripped fail-closed to EOF."""
    assert _strip_css_comments("color:red") == "color:red"
    assert _strip_css_comments("color:red /* unclosed trailing") == "color:red  "
    assert _strip_css_comments("/*unclosed") == " "
    assert _strip_css_comments("/*/**/display:none") == " display:none"
    assert _strip_css_comments("/*/*/display:none") == " display:none"
    assert _strip_css_comments("a/*/*inner*/b") == "a b"


def test_decode_css_escapes_comment_opener_reconstruction_blocked() -> None:
    """Comment-opener tricks and unclosed comments cannot hide display:none or leak text."""
    assert "/*" not in decode_css_escapes("display: /* unclosed */ none; /* tail")
    assert "none" not in decode_css_escapes("color: red /* unclosed none")
    # Real style with unclosed trailing comment still prunes hidden node.
    pruned, records = prune_hidden_dom(
        f'<span style="display:none; /* unclosed">{CANARY}</span>Visible'
    )
    assert CANARY not in pruned
    assert "Visible" in pruned
    assert len(records) >= 1

    # Adversarial long comment input completes quickly in linear time with zero comment tokens.
    adversarial = "/*" * 5_000 + "tail"
    t0 = time.perf_counter()
    res = _strip_css_comments(adversarial)
    elapsed_ms = (time.perf_counter() - t0) * 1000
    assert "/*" not in res
    assert "*/" not in res
    assert elapsed_ms < 50.0

    # Strictly unclosed comment strips everything to EOF.
    unclosed = "color:red" + "/* " * 5_000 + "secret"
    assert _strip_css_comments(unclosed) == "color:red "


def test_pass5_fallback_never_skips_prune_hidden_dom() -> None:
    """When the 5-pass loop exhausts without stabilizing, prune_hidden_dom MUST still run."""
    prune_calls = 0
    real_prune = prune_hidden_dom

    def _counting_prune(html_content: str) -> tuple[str, list[dict[str, object]]]:
        nonlocal prune_calls
        prune_calls += 1
        # Simulate a reformed hidden div appearing on the Pass-5 fallback call.
        if prune_calls == 6:
            return real_prune(f'<div style="display:none">{CANARY}</div>Safe')
        return real_prune(html_content)

    # Always return a reformed tag sentinel (__KBLT__span) during passes 1..5 to force `else:`.
    with (
        patch("kanban.content.normalize.prune_hidden_dom", side_effect=_counting_prune),
        patch(
            "kanban.content.normalize.nh3_clean_html",
            side_effect=lambda s: "__KBLT__span" if prune_calls < 6 else s,
        ),
    ):
        md_input = "<<span style='color:red'>hi</span>>"
        out, hid, reasons, _d, _zw, _ctrl = _process_markdown_segment(md_input)

    assert prune_calls == 6
    assert CANARY not in out
    assert hid >= 1
    assert "display:none" in reasons


def test_strip_invisible_html_entities_behaviors() -> None:
    """Entity guard strips invisible/BiDi/control entities, rejects surrogates, preserves FE0F."""
    # Fast path without '&'
    assert strip_invisible_html_entities("plain text") == ("plain text", 0, 0)

    # Numeric + named invisible and control entities stripped
    raw = "A&#x200b;B&#8238;C&zwj;D&rlm;E&shy;F&#xE0041;G&#xFEFF;H&#7;I&#x08;J"
    cleaned, zw, ctrl = strip_invisible_html_entities(raw)
    assert cleaned == "ABCDEFGHIJ"
    assert zw == 7
    assert ctrl == 2

    # Preserves U+FE0F (required by comments.py heart reaction), &lt;, &copy;, tab &#x09;, unknown
    preserved = "heart &#xFE0F; &#65039; &lt;tag&gt; &copy; &#x09; &notarealentity; &amp;"
    out, zw_p, ctrl_p = strip_invisible_html_entities(preserved)
    assert out == preserved
    assert zw_p == 0
    assert ctrl_p == 0

    # Rejects numeric lone surrogates (hex, decimal, leading-zero padded, semicolonless)
    for bad in ("&#xD800;", "&#xdfff;", "&#55296;", "&#57343;", "&#x00000d800;", "&#xD800"):
        with pytest.raises(ContentNormalizeError) as exc:
            strip_invisible_html_entities(f"prefix {bad} suffix")
        assert exc.value.code == "INVALID_UTF8_SURROGATE"

    # Leading-zero padded (>8 hex / >10 dec), zero NUL, and semicolon-less named/numeric refs
    padded = "A&#x00000202e;B&#00000008238;C&#00000000000;D&#x0000;E&#x202e G&shy H"
    padded_out, padded_zw, padded_ctrl = strip_invisible_html_entities(padded)
    assert padded_out == "ABCDE G H"
    assert padded_zw == 4
    assert padded_ctrl == 2
    # Huge significant digit counts clamp safely without crashing or huge int conversion
    huge = "&#x" + ("1" * 30) + ";&#" + ("9" * 30) + ";"
    huge_out, huge_zw, huge_ctrl = strip_invisible_html_entities(huge)
    assert huge_out == huge
    assert huge_zw == 0
    assert huge_ctrl == 0


def test_script_synthesis_sentinel_forgery_and_quoted_css_comment_blocked() -> None:
    """Prevent entity-decoded <script> synthesis, sentinel forgery, and quoted /* CSS bypass."""
    for payload in (
        "<&#8203;script>alert(1)<&#8203;/script>",
        "<span>x</span> <&#8203;script>alert(1)<&#8203;/script>",
        "<\u200bscript>alert(1)</script>",
    ):
        for mode in ("markdown", "html"):
            out = normalize_to_markdown(payload, mode=mode)
            assert "<script" not in out.lower()
            assert "alert(1)" not in out

    # Entity-encoded sentinel collision forces a distinct sentinel token
    assert _make_unique_sentinel("&#95;&#95;KBCODESPAN__0X", "KBCODESPAN") != "__KBCODESPAN__"

    # Attribute entity-decoded invisible chars cannot evade hidden-DOM display:none pruning
    for html_case in (
        f'<span style="display&#x200b;:none">{CANARY}</span>Visible',
        f"<span style=\"font-family: '/*'; display: none\">{CANARY}</span>Visible",
        f"<span style='font-family: \"/*\"; display: none'>{CANARY}</span>Visible",
        f"<span style=\"font-family: '\\'/*'; display: none\">{CANARY}</span>Visible",
    ):
        pruned, records = prune_hidden_dom(html_case)
        assert CANARY not in pruned, f"Canary leaked for {html_case}"
        assert "Visible" in pruned
        assert len(records) >= 1

    # Outside-quote backslash escape and normal CSS comment remain handled
    assert _strip_css_comments(r"a\/\*b") == r"a\/\*b"
    assert _strip_css_comments("a/*c*/b") == "a b"


def test_markdown_code_spans_and_fences_preserve_literal_entities_while_summary_strips() -> None:
    """Code spans/fences keep literal entity docs while <summary> HTML strips them."""
    md_doc = (
        "Documenting `&#x200b;` and `&#xD800;` inline.\n\n"
        "```html\n"
        "<p>&#x202e;&#xD800;&#00000000000;</p>\n"
        "```\n\n"
        "<details><summary>Open&#x00000202e;Here</summary>\n"
        "<summary>Sub&#x200b;Title</summary>\n"
        "</details>\n"
    )
    report = normalize_inspect(md_doc, mode="markdown")
    assert "`&#x200b;`" in report.output_markdown
    assert "`&#xD800;`" in report.output_markdown
    assert "<p>&#x202e;&#xD800;&#00000000000;</p>" in report.output_markdown
    assert "OpenHere" in report.output_markdown
    assert "SubTitle" in report.output_markdown
    assert report.zero_width_stripped >= 2

    # Semicolonless lone surrogate inside HTML tag and <summary> MUST raise
    surrogate_cases: tuple[tuple[str, Literal["html", "markdown"]], ...] = (
        ("<p>&#xD800</p>", "html"),
        ("<details><summary>&#xD800</summary></details>", "markdown"),
    )
    for payload, mode in surrogate_cases:
        with pytest.raises(ContentNormalizeError) as exc:
            normalize_inspect(payload, mode=mode)
        assert exc.value.code == "INVALID_UTF8_SURROGATE"


def test_post_entity_unicode_guard_html_and_markdown_branches() -> None:
    """Both HTML (incl. IDE wrapper) and Markdown branches strip entity-encoded invisibles."""
    # HTML branch: entity-encoded ZWSP, RLO, Plane-14 tag, soft hyphen, BOM, control
    html_payload = "<p>Safe&#x200b;Text&#x202e;RLO&zwj;ZWJ&shy;SHY&#xE0041;TAG&#x07;CTRL</p>"
    report_html = normalize_inspect(html_payload, mode="html")
    for ch in ("\u200b", "\u202e", "\u200d", "\u00ad", "\U000e0041", "\x07"):
        assert ch not in report_html.output_markdown
    assert report_html.zero_width_stripped >= 5
    assert "SafeTextRLOZWJSHYTAGCTRL" in report_html.output_markdown

    # HTML IDE-wrapper branch: HTMLParser decodes entities; guard strips them post-decode
    ide_payload = '<div><span style="color:#d4d4d4">x = 1&#x200b;&#x202e;</span></div>'
    report_ide = normalize_inspect(ide_payload, mode="html")
    assert "\u200b" not in report_ide.output_markdown
    assert "\u202e" not in report_ide.output_markdown
    assert "x = 1" in report_ide.output_markdown

    # HTML branch: numeric entity without semicolon decoded by nh3 is still stripped post-decode
    no_semi_html = "<p>Foo&#x200b Bar&#x202e Baz</p>"
    md_no_semi = normalize_to_markdown(no_semi_html, mode="html")
    assert "\u200b" not in md_no_semi
    assert "\u202e" not in md_no_semi

    # Markdown branch with embedded HTML triggering nh3
    md_payload = "Hello <span>world</span>&#x200b;&#x202e;&rlm;&#xE0042;!"
    report_md = normalize_inspect(md_payload, mode="markdown")
    for ch in ("\u200b", "\u202e", "\u200f", "\U000e0042"):
        assert ch not in report_md.output_markdown
    assert report_md.zero_width_stripped >= 4

    # Markdown branch WITHOUT '<' still strips entity-encoded invisibles
    md_plain_ent = "Check [link](java&#x200b;script:alert(1)) and a&#x202e;b"
    report_md_plain = normalize_inspect(md_plain_ent, mode="markdown")
    assert "javascript:" not in report_md_plain.output_markdown.lower()
    assert "&#x202e;" not in report_md_plain.output_markdown
    assert report_md_plain.links_disarmed == 1

    # Lone-surrogate HTML entities rejected on both HTML and Markdown branches
    for mode in ("html", "markdown"):
        with pytest.raises(ContentNormalizeError) as exc:
            normalize_inspect("<p>&#xD800;</p>" if mode == "html" else "hi &#55296;", mode=mode)
        assert exc.value.code == "INVALID_UTF8_SURROGATE"


def test_variation_selector_fe0f_preserved_for_comments_heart() -> None:
    """U+FE0F MUST NOT be stripped in unicode_guard or normalize (comments.py requires ❤️)."""
    heart = "\u2764\ufe0f"  # ❤️
    cleaned, zw, ctrl = strip_invisible_and_control_chars(f"Love {heart}!")
    assert cleaned == f"Love {heart}!"
    assert zw == 0
    assert ctrl == 0

    for mode in ("html", "markdown", "plain"):
        raw = f"<p>Love {heart}!</p>" if mode == "html" else f"Love {heart}!"
        out = normalize_to_markdown(raw, mode=mode)
        assert heart in out
        assert "\ufe0f" in out

    # Entity-encoded U+FE0F is also preserved on HTML and Markdown branches
    assert "\ufe0f" in normalize_to_markdown("<p>\u2764&#xFE0F;</p>", mode="html")
    assert "&#xFE0F;" in normalize_to_markdown("heart \u2764&#xFE0F;", mode="markdown")


def test_restore_sentinels_linear_single_pass_under_50ms() -> None:
    """100 KiB adversarial multi-sentinel Markdown normalizes without O(N*K) slowdown."""
    assert _restore_sentinels("unchanged", "__P__", []) == "unchanged"
    assert _restore_sentinels("__P__0X __P__99X", "__P__", ["val0"]) == "val0 __P__99X"

    # Build ~100 KiB of Markdown packed with thousands of inline code spans and autolinks.
    chunk = "`c{i}` <https://e.example/{i}> "
    parts: list[str] = []
    total = 0
    idx = 0
    while total < 100_000:
        piece = chunk.format(i=idx)
        parts.append(piece)
        total += len(piece)
        idx += 1
    adversarial_md = "".join(parts)
    assert len(adversarial_md) >= 100_000

    # Benchmark single-pass sentinel restoration directly (< 50ms budget).
    spans = [f"`c{i}`" for i in range(idx)]
    masked = " ".join(f"__KBCODESPAN__{i}X" for i in range(idx))
    t0 = time.perf_counter()
    restored = _restore_sentinels(masked, "__KBCODESPAN__", spans)
    elapsed_ms = (time.perf_counter() - t0) * 1000
    assert restored == " ".join(spans)
    assert elapsed_ms < 50.0, f"Sentinel restoration took {elapsed_ms:.2f}ms (budget: 50ms)"

    # Also verify full normalize_to_markdown round-trips sentinels cleanly and quickly.
    t1 = time.perf_counter()
    out = normalize_to_markdown(adversarial_md, mode="markdown")
    full_ms = (time.perf_counter() - t1) * 1000
    assert "`c0`" in out
    assert f"`c{idx - 1}`" in out
    assert "<https://e.example/0>" in out
    assert f"<https://e.example/{idx - 1}>" in out
    assert "__KBCODESPAN__" not in out
    assert "__KBAUTOLINK__" not in out
    assert full_ms < 15_000.0


def test_html_scanner_and_comment_edge_cases() -> None:
    """Exercise unclosed quotes, dead-table pruning, and HTML comment terminators in O(N)."""
    # Unclosed double and single quotes trigger dead-state pruning without quadratic blowup.
    payload = "<a title=\"unclosed <b data='single <c <d> text"
    out = normalize_to_markdown(payload, mode="markdown")
    assert isinstance(out, str)

    # Standard, --!> bang-close, unclosed HTML comments, and trailing bare '<'.
    for comment_md in (
        "before <!-- hidden --> after",
        "before <!-- bang --!> after",
        "before <!-- unclosed comment",
        "value <",
        "a < b and c > d",
        "text <a x='y'>ok</a> end",
        "text <a x='unclosed",
        'text <a x="unclosed',
    ):
        res = normalize_to_markdown(comment_md, mode="markdown")
        assert isinstance(res, str)

    # Empty markdown block helper branch
    out_empty = normalize_to_markdown("   \n\n  ", mode="markdown")
    assert out_empty == ""
