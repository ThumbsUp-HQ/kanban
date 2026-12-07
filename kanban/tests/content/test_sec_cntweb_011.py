"""Regression and security tests for SEC-CNTWEB-011 (KAN-685).

Validates closure of dangerous Markdown link disarmer bypasses via nested
brackets, reference-style link definitions, multi-line inline links, unbalanced
parens inside quoted link targets, and unmatched backtick/bracket guards while
preserving safe CommonMark/GFM links, reference definitions, and code blocks.
"""

from __future__ import annotations

from kanban.content.html_to_gfm import (
    disarm_dangerous_markdown_links,
    is_safe_url,
    nh3_sanitize_and_serialize_gfm,
)
from kanban.content.normalize import normalize_inspect

DEEP_NEST_COUNT = 1200
WIDE_UNCLOSED_COUNT = 10_000


# ---------------------------------------------------------------------------
# 1. Authorized Happy-Path Non-Regression (Positive)
# ---------------------------------------------------------------------------


def test_happy_path_safe_nested_reference_and_multiline_links() -> None:
    """Safe nested image links, reference links, and multi-line links survive."""
    md = (
        "[![logo](https://safe.example/a.png)](https://safe.example/home)\n\n"
        "See [docs][safe] and [safe][] and [safe] or [attachment](attachment://att_0196abc).\n\n"
        "Also [multi\nline](https://safe.example/ml) and "
        "[apostrophe](https://safe.example/it's_(ok)) and [Note]: plain prose.\n\n"
        '[safe]: https://safe.example/docs "Documentation"\n'
        "[rel]: /api/v1/items\n"
    )
    out, count = disarm_dangerous_markdown_links(md)
    assert count == 0
    assert out == md
    assert is_safe_url("https://safe.example/docs")
    assert is_safe_url("attachment://att_0196abc")
    assert is_safe_url("#anchor")


def test_happy_path_html_to_gfm_preserves_safe_and_strips_unsafe_anchors() -> None:
    """nh3_sanitize_and_serialize_gfm preserves safe HTML links and disarms unsafe ones."""
    raw_html = (
        '<p><a href="https://safe.example/ok">Safe</a> '
        '<a href="javascript:alert(1)">Bad</a> '
        '<img src="/api/v1/attachments/123" alt="Pic"></p>'
    )
    gfm = nh3_sanitize_and_serialize_gfm(raw_html)
    assert "[Safe](https://safe.example/ok)" in gfm
    assert "javascript:" not in gfm
    assert "Bad" in gfm
    assert "![Pic](/api/v1/attachments/123)" in gfm


# ---------------------------------------------------------------------------
# 2. Exploit / Bypass Closure (SEC-CNTWEB-011 Negative Security Invariant)
# ---------------------------------------------------------------------------


def test_bypass_nested_brackets_and_image_inside_link() -> None:
    """Nested brackets and image-inside-link wrappers cannot bypass disarming."""
    # Safe inner image wrapped in javascript: outer link
    md1 = "[![img](https://safe.example/a.png)](javascript:alert(1))"
    out1, cnt1 = disarm_dangerous_markdown_links(md1)
    assert cnt1 == 1
    assert "javascript:" not in out1
    assert out1 == "![img](https://safe.example/a.png)"

    # Evil inner image wrapped in safe outer link
    md2 = "[![evil](javascript:alert(1))](https://safe.example/page)"
    out2, cnt2 = disarm_dangerous_markdown_links(md2)
    assert cnt2 == 1
    assert "javascript:" not in out2
    assert out2 == "[evil](https://safe.example/page)"

    # Both inner and outer dangerous
    md3 = "[![evil](javascript:alert(2))](javascript:alert(1))"
    out3, cnt3 = disarm_dangerous_markdown_links(md3)
    assert cnt3 == 2
    assert out3 == "evil"

    # Nested non-link brackets and escaped brackets inside label
    md4 = r"[outer [nested] text](javascript:alert(1)) and [ok \[esc\]](vbscript:MsgBox(1))"
    out4, cnt4 = disarm_dangerous_markdown_links(md4)
    assert cnt4 == 2
    assert "javascript:" not in out4
    assert "vbscript:" not in out4
    assert "outer [nested] text" in out4
    assert r"ok \[esc\]" in out4


def test_bypass_reference_style_link_definitions_and_usages() -> None:
    """Reference-style link definitions and full/collapsed/shortcut refs are disarmed."""
    md = (
        "Click [here][x], [fold][X  Y], [collapsed][], [shortcut], and ![img][q].\n\n"
        "[x]: javascript:alert(1)\n"
        "[x y]: data:text/html;base64,PHNjcmlwdD4=\n"
        "[collapsed]: vbscript:MsgBox(1)\n"
        "[shortcut]: jav&#x09;ascript:alert(1)\n"
        '[q]:\n  <javascript:alert(1)>\n  "evil title"\n'
        "> [bq]: file:///etc/passwd\n"
        "[unused]: blob:https://evil.example/1\n"
    )
    out, count = disarm_dangerous_markdown_links(md)
    assert count >= 6
    for forbidden in ("javascript:", "vbscript:", "data:text/html", "file:///", "blob:", "&#x09;"):
        assert forbidden not in out
    assert "Click here, fold, collapsed, shortcut, and img." in out


def test_bypass_multiline_inline_links_and_quoted_parens() -> None:
    """Multi-line links, angle-wrapped multiline URLs, and quoted parens are disarmed."""
    vectors = [
        "[click\nme](javascript:alert(1))",
        '[click](\n  <javascript:alert(1)>\n  "title"\n)',
        '[click](javascript:alert("("))',
        '[click](https://safe.example/x "ignored" ) [bad](javascript:alert(1))',
        "[click](\n  <java\tscript:alert(1)>\n)",
        "Unclosed ` backtick\n[evil](javascript:alert(1))",
        "Prefix [unclosed bracket and [evil](javascript:alert(1))",
        r"Escaped \ backslash before [evil](javascript:alert(1))",
        "[label with `a]b` inside](javascript:alert(1))",
    ]
    for payload in vectors:
        out, count = disarm_dangerous_markdown_links(payload)
        assert count >= 1, f"Vector bypassed disarmer: {payload!r} -> {out!r}"
        assert "javascript:alert" not in out
        assert "java\tscript:" not in out


def test_bypass_end_to_end_normalize_inspect_disarms_all_vectors() -> None:
    """normalize_inspect disarms nested-bracket links via html_to_gfm integration."""
    md = "[![img](https://safe.example/a.png)](javascript:alert(1))"
    report = normalize_inspect(md, mode="markdown")
    assert report.links_disarmed >= 1
    assert "javascript:" not in report.output_markdown
    assert "![img](https://safe.example/a.png)" in report.output_markdown


# ---------------------------------------------------------------------------
# 3. Environment & Mode Compatibility Parity
# ---------------------------------------------------------------------------


def test_mode_parity_across_auto_markdown_html_and_code_blocks() -> None:
    """Fenced code and matched inline code spans stay intact while outer links disarm."""
    md = (
        "Inline ``[multi\ncode](javascript:alert(1))`` and __KBGFLINKCODE__ preserved.\n\n"
        "````markdown\n"
        "```\n"
        "[x]: javascript:alert(1)\n"
        "[![img](https://safe.example/a.png)](javascript:alert(1))\n"
        "```\n"
        "````\n\n"
        "Outside [bad](javascript:alert(2)).\n"
    )
    out, count = disarm_dangerous_markdown_links(md)
    assert count == 1
    assert "``[multi\ncode](javascript:alert(1))``" in out
    assert "__KBGFLINKCODE__" in out
    assert "[x]: javascript:alert(1)" in out
    assert "Outside bad." in out

    for mode in ("auto", "markdown", "html"):
        rep = normalize_inspect(
            '<a href="javascript:alert(1)">bad</a> <a href="https://safe.example/ok">ok</a>',
            mode=mode,
        )
        assert "javascript:" not in rep.output_markdown
        assert "https://safe.example/ok" in rep.output_markdown
        if mode == "html":
            assert "[ok](https://safe.example/ok)" in rep.output_markdown


# ---------------------------------------------------------------------------
# 4. Resource, Concurrency & Boundary Limits
# ---------------------------------------------------------------------------


def test_boundary_deeply_nested_and_wide_unclosed_brackets_no_dos() -> None:
    """Deep link nesting and thousands of unclosed brackets complete linearly without errors."""
    deep = ("[" * DEEP_NEST_COUNT) + "core" + ("](javascript:alert(1))" * DEEP_NEST_COUNT)
    out_deep, count_deep = disarm_dangerous_markdown_links(deep)
    assert count_deep == DEEP_NEST_COUNT
    assert out_deep == "core"
    assert "javascript:" not in out_deep

    wide_unclosed = ("[" * WIDE_UNCLOSED_COUNT) + " [bad](javascript:alert(1))"
    out_wide, count_wide = disarm_dangerous_markdown_links(wide_unclosed)
    assert count_wide == 1
    assert out_wide.endswith(" bad")
    assert "javascript:" not in out_wide
