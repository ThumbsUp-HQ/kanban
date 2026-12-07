"""Regression and security tests for SEC-CNTWEB-012 (KAN-686).

Validates closure of raw HTML re-injection via AstBuilder character-reference
decoding outside code blocks/spans and inside <summary>/<img> alt attributes,
alongside dynamic fence-length protection against <pre>, <code>, and IDE
wrapper fenced-code breakouts.
"""

from __future__ import annotations

from kanban.content.html_to_gfm import (
    compute_backtick_fence,
    nh3_sanitize_and_serialize_gfm,
)
from kanban.content.normalize import (
    _detect_and_bypass_ide_wrapper,
    normalize_inspect,
    normalize_to_markdown,
)

LONG_BACKTICK_RUN = 64


# ---------------------------------------------------------------------------
# 1. Authorized Happy-Path Non-Regression (Positive)
# ---------------------------------------------------------------------------


def test_happy_path_code_comparisons_and_ide_preserved() -> None:
    """Code blocks/spans keep literal '<'/'>' while IDE wrappers retain clean fences."""
    html_doc = (
        "<h2>Overview</h2>"
        "<p>Compare inline <code>x &lt; y &amp;&amp; z &gt; 0</code> and "
        "<code>has ` tick</code>.</p>"
        '<pre><code class="language-python">if a &lt; b:\n    return True</code></pre>'
        "<details><summary>Safe Section</summary><p>Normal content.</p></details>"
    )
    gfm = nh3_sanitize_and_serialize_gfm(html_doc)
    assert "## Overview" in gfm
    assert "`x < y && z > 0`" in gfm
    assert "`` has ` tick ``" in gfm
    assert "```python\nif a < b:\n    return True\n```" in gfm
    assert "<summary>Safe Section</summary>" in gfm

    ide_html = (
        '<div><span style="color:#d4d4d4">def ok():</span><br>'
        '<span style="color:#ce9178">    return a &lt; b</span></div>'
    )
    ide_md = normalize_to_markdown(ide_html, mode="auto")
    assert ide_md == "```\ndef ok():\n    return a < b\n```"


# ---------------------------------------------------------------------------
# 2. Exploit / Bypass Closure (SEC-CNTWEB-012 Negative Security Invariant)
# ---------------------------------------------------------------------------


def test_bypass_entity_encoded_html_reinjection_blocked() -> None:
    """Encoded HTML tags in text nodes, links, images, tables, and summary stay escaped."""
    vectors = [
        "<p>&lt;script&gt;alert(1)&lt;/script&gt;</p>",
        "<p>&lt;img src=x onerror=alert(1)&gt;</p>",
        "<blockquote><p>&lt;svg onload=alert(1)&gt;</p></blockquote>",
        "<table><tr><td>&lt;iframe src=//evil.example&gt;</td></tr></table>",
        "<ul><li>&lt;script&gt;li_xss&lt;/script&gt;</li></ul>",
        '<a href="javascript:alert(1)">&lt;script&gt;a_xss&lt;/script&gt;</a>',
        '<a href="https://safe.example/p">&lt;img src=x onerror=alert(1)&gt;</a>',
        '<img src="javascript:alert(1)" alt="&lt;img src=x onerror=alert(1)&gt;">',
        '<img src="https://safe.example/a.png" alt="&lt;script&gt;img_alt&lt;/script&gt;">',
        (
            "<details><summary>&lt;img src=x onerror=alert(1)&gt;</summary>"
            "<p>&lt;script&gt;body_xss&lt;/script&gt;</p></details>"
        ),
    ]
    for payload in vectors:
        for mode in ("html", "auto"):
            rep = normalize_inspect(payload, mode=mode)
            out = rep.output_markdown
            for raw_tag in ("<script", "<img", "<svg", "<iframe"):
                assert raw_tag not in out.lower(), f"Raw tag {raw_tag} leaked in {out!r}"
            assert "&lt;" in out

    # Entity-encoded dangerous markdown link inside HTML must also be disarmed
    link_md = normalize_to_markdown("<p>[click](javascript&#x3a;alert(1))</p>", mode="html")
    assert "javascript:" not in link_md
    assert "click" in link_md


def test_bypass_ide_wrapper_fenced_code_breakout_closed() -> None:
    """IDE wrapper containing triple or quadruple backticks cannot break out of fence."""
    ide_breakout_3 = (
        "<div>"
        "<span>safe_line</span><br>"
        "<span>```</span><br>"
        "<span>&lt;script&gt;alert(1)&lt;/script&gt;</span><br>"
        "<span>[evil](javascript:alert(1))</span><br>"
        "<span>```</span>"
        "</div>"
    )
    is_ide, fenced = _detect_and_bypass_ide_wrapper(ide_breakout_3)
    assert is_ide
    assert fenced.startswith("````\n")
    assert fenced.endswith("\n````")

    rep3 = normalize_inspect(ide_breakout_3, mode="auto")
    assert rep3.output_markdown.startswith("````\n")
    assert rep3.output_markdown.endswith("\n````")

    # Quadruple backticks inside IDE wrapper force quintuple outer fence
    ide_breakout_4 = "<div><span>````</span><br><span>[evil](javascript:alert(1))</span></div>"
    rep4 = normalize_inspect(ide_breakout_4, mode="auto")
    assert rep4.output_markdown.startswith("`````\n")
    assert rep4.output_markdown.endswith("\n`````")


def test_bypass_pre_and_inline_code_breakout_closed() -> None:
    """<pre> and inline <code> dynamically lengthen backtick fences to prevent breakout."""
    pre_payload = "<pre><code>alpha\n```\n&lt;script&gt;alert(1)&lt;/script&gt;\n```</code></pre>"
    pre_out = normalize_to_markdown(pre_payload, mode="html")
    assert pre_out.startswith("````\n")
    assert pre_out.endswith("\n````")

    inline_payload = "<p><code>foo `` &lt;script&gt;alert(1)&lt;/script&gt;</code></p>"
    inline_out = nh3_sanitize_and_serialize_gfm(inline_payload)
    assert inline_out.startswith("``` ")
    assert inline_out.endswith(" ```")

    # Blank line inside inline <code> cannot split paragraph to escape backticks
    blank_inline = "<p><code>a\n\n&lt;script&gt;alert(1)&lt;/script&gt;</code></p>"
    blank_out = nh3_sanitize_and_serialize_gfm(blank_inline)
    assert "\n\n" not in blank_out
    assert blank_out.startswith("`")
    assert blank_out.endswith("`")


# ---------------------------------------------------------------------------
# 3. Environment & Mode Compatibility Parity
# ---------------------------------------------------------------------------


def test_mode_parity_and_round_trip_stability() -> None:
    """HTML -> GFM -> Markdown round-trip keeps escaped entities and fences inert."""
    hostile_html = (
        "<details><summary>&lt;script&gt;sum&lt;/script&gt;\nsecond line</summary>"
        "<p>Text &amp; &lt;img src=x onerror=alert(1)&gt;</p></details>"
    )
    first_pass = normalize_inspect(hostile_html, mode="html")
    second_pass = normalize_inspect(first_pass.output_markdown, mode="markdown")

    for out in (first_pass.output_markdown, second_pass.output_markdown):
        assert "<script" not in out.lower()
        assert "<img" not in out.lower()
        assert "&lt;script&gt;sum&lt;/script&gt;" in out
        assert "&lt;img src=x onerror=alert(1)&gt;" in out


# ---------------------------------------------------------------------------
# 4. Resource, Concurrency & Boundary Limits
# ---------------------------------------------------------------------------


def test_boundary_compute_backtick_fence_thresholds() -> None:
    """compute_backtick_fence scales cleanly from min_len through arbitrarily long runs."""
    assert compute_backtick_fence("no ticks here", min_len=3) == "```"
    assert compute_backtick_fence("two `` ticks", min_len=3) == "```"
    assert compute_backtick_fence("three ``` ticks", min_len=3) == "````"
    assert compute_backtick_fence("one ` tick", min_len=2) == "``"
    assert compute_backtick_fence("two `` ticks", min_len=2) == "```"

    long_code = "`" * LONG_BACKTICK_RUN
    expected_fence = "`" * (LONG_BACKTICK_RUN + 1)
    assert compute_backtick_fence(long_code, min_len=3) == expected_fence

    ide_long = f"<div><span>{long_code}</span><br><span>tail</span></div>"
    rep = normalize_inspect(ide_long, mode="auto")
    assert rep.output_markdown.startswith(f"{expected_fence}\n")
    assert rep.output_markdown.endswith(f"\n{expected_fence}")
