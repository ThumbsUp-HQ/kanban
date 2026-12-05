# Copyright 2026 Kanban Platform Contributors
# Apache-2.0 License. See LICENSE for details.
"""Unit tests for hardened Jira ADF-to-Markdown conversion (KAN-610)."""

from __future__ import annotations

from typing import Any

import pytest

from kanban.content.unicode_guard import ContentNormalizeError
from kanban.importer.jira_importer import (
    MAX_ADF_DEPTH,
    MAX_ADF_NODES,
    adf_to_markdown,
)


def test_adf_cards_safe_and_unsafe_urls() -> None:
    """Verify inlineCard, blockCard, and embedCard URL validation and encoding."""
    doc: dict[str, Any] = {
        "type": "doc",
        "content": [
            {
                "type": "paragraph",
                "content": [
                    {"type": "text", "text": "See "},
                    {
                        "type": "inlineCard",
                        "attrs": {
                            "url": "https://example.com/issue (1) <tag>",
                            "title": "Issue [1] | View (a)",
                        },
                    },
                ],
            },
            {
                "type": "blockCard",
                "attrs": {
                    "data": {
                        "url": "https://example.com/board?q=a b",
                        "name": "Board Name",
                    }
                },
            },
            {
                "type": "embedCard",
                "attrs": {
                    "url": "https://example.com/embed/1",
                },
            },
            {
                "type": "paragraph",
                "content": [
                    {
                        "type": "inlineCard",
                        "attrs": {
                            "url": "java\u202escript:alert(1)",
                            "title": "Evil [Link]",
                        },
                    },
                    {"type": "text", "text": " / "},
                    {
                        "type": "inlineCard",
                        "attrs": {
                            "url": "data:text/html,<script>alert(1)</script>",
                        },
                    },
                ],
            },
        ],
    }

    md = adf_to_markdown(doc)
    assert (
        "See [Issue \\[1\\] \\| View \\(a\\)](https://example.com/issue%20%281%29%20%3Ctag%3E)"
        in md
    )
    assert "\n\n[Board Name](https://example.com/board?q=a%20b)\n\n" in md
    assert "\n\n[https://example.com/embed/1](https://example.com/embed/1)\n\n" in md
    assert "Evil \\[Link\\] /" in md
    assert "javascript:" not in md.lower()
    assert "data:" not in md.lower()


def test_adf_mention_emoji_and_hard_break() -> None:
    """Verify mention, emoji, and hardBreak rendering with metacharacter escaping."""
    doc: dict[str, Any] = {
        "type": "doc",
        "content": [
            {
                "type": "paragraph",
                "content": [
                    {"type": "mention", "attrs": {"text": "alice [admin]|(1)"}},
                    {"type": "text", "text": " "},
                    {"type": "mention", "attrs": {"id": "bob-42"}},
                    {"type": "text", "text": " "},
                    {"type": "mention", "attrs": {}},
                    {"type": "hardBreak"},
                    {"type": "emoji", "attrs": {"text": "👍", "shortName": ":thumbsup:"}},
                    {"type": "text", "text": " "},
                    {"type": "emoji", "attrs": {"text": "", "shortName": ":rocket[1]|(x):"}},
                    {"type": "emoji", "attrs": {}},
                ],
            }
        ],
    }

    md = adf_to_markdown(doc)
    assert md == "@alice \\[admin\\]\\|\\(1\\) @bob-42   \n👍 :rocket\\[1\\]\\|\\(x\\):"


def test_adf_tables_header_and_headerless_and_escaping() -> None:
    """Verify GFM pipe tables, synthesized headers, pipe escaping, and multiline collapse."""
    header_table: dict[str, Any] = {
        "type": "table",
        "content": [
            {
                "type": "tableRow",
                "content": [
                    {
                        "type": "tableHeader",
                        "content": [
                            {"type": "paragraph", "content": [{"type": "text", "text": "Col | A"}]}
                        ],
                    },
                    {
                        "type": "tableHeader",
                        "content": [
                            {"type": "paragraph", "content": [{"type": "text", "text": "Col B"}]}
                        ],
                    },
                ],
            },
            {
                "type": "tableRow",
                "content": [
                    {
                        "type": "tableCell",
                        "content": [
                            {"type": "paragraph", "content": [{"type": "text", "text": "Line 1"}]},
                            {"type": "paragraph", "content": [{"type": "text", "text": "Line 2"}]},
                        ],
                    },
                    {
                        "type": "tableCell",
                        "content": [
                            {
                                "type": "paragraph",
                                "content": [
                                    {"type": "mention", "attrs": {"text": "a|b"}},
                                    {"type": "hardBreak"},
                                    {"type": "text", "text": "c|d"},
                                ],
                            }
                        ],
                    },
                ],
            },
            {
                "type": "tableRow",
                "content": [
                    {
                        "type": "tableCell",
                        "content": [
                            {"type": "paragraph", "content": [{"type": "text", "text": "Short"}]}
                        ],
                    }
                ],
            },
        ],
    }

    md_header = adf_to_markdown(header_table)
    assert md_header == (
        "| Col \\| A | Col B |\n| --- | --- |\n| Line 1 Line 2 | @a\\|b c\\|d |\n| Short |  |"
    )
    assert "<br>" not in md_header

    # Table starting with tableCell synthesizes empty header row
    headerless_table: dict[str, Any] = {
        "type": "table",
        "content": [
            {
                "type": "tableRow",
                "content": [
                    {
                        "type": "tableCell",
                        "content": [
                            {"type": "paragraph", "content": [{"type": "text", "text": "X"}]}
                        ],
                    },
                    {
                        "type": "tableCell",
                        "content": [
                            {"type": "paragraph", "content": [{"type": "text", "text": "Y"}]}
                        ],
                    },
                ],
            }
        ],
    }
    assert adf_to_markdown(headerless_table) == "|  |  |\n| --- | --- |\n| X | Y |"
    assert adf_to_markdown({"type": "table", "content": []}) == ""
    assert (
        adf_to_markdown(
            {
                "type": "tableCell",
                "content": [{"type": "paragraph", "content": [{"type": "text", "text": "Solo"}]}],
            }
        )
        == "Solo"
    )


def test_adf_media_nodes_safe_and_unsafe() -> None:
    """Verify mediaSingle, mediaGroup, and media preserve safe URLs and alt text safely."""
    doc: dict[str, Any] = {
        "type": "doc",
        "content": [
            {
                "type": "mediaSingle",
                "content": [
                    {
                        "type": "media",
                        "attrs": {
                            "url": "https://cdn.example.com/img (1).png",
                            "alt": "Diagram [v1]",
                        },
                    }
                ],
            },
            {
                "type": "mediaGroup",
                "content": [
                    {"type": "media", "attrs": {"alt": "local-file.png"}},
                    {
                        "type": "media",
                        "attrs": {"url": "javascript:alert(1)", "alt": "Bad [Img]"},
                    },
                    {"type": "media", "attrs": {}},
                ],
            },
        ],
    }

    md = adf_to_markdown(doc)
    assert "![Diagram \\[v1\\]](https://cdn.example.com/img%20%281%29.png)" in md
    assert "local-file.png\nBad \\[Img\\]" in md
    assert "javascript:" not in md


def test_adf_codeblock_fence_sizing_and_language_validation() -> None:
    """Verify codeBlock validates language and sizes outer backtick fence beyond inner runs."""
    valid_code: dict[str, Any] = {
        "type": "codeBlock",
        "attrs": {"language": "python"},
        "content": [{"type": "text", "text": "x = '''\n```\n````\n'''"}],
    }
    md_valid = adf_to_markdown(valid_code)
    assert md_valid.startswith("`````python\n")
    assert md_valid.endswith("\n`````")

    invalid_lang: dict[str, Any] = {
        "type": "codeBlock",
        "attrs": {"language": "python\n<script>alert(1)</script>"},
        "content": [{"type": "text", "text": "print(1)"}, "ignored-non-dict"],
    }
    md_invalid = adf_to_markdown(invalid_lang)
    assert md_invalid == "```\nprint(1)\n```"


def test_adf_text_link_marks_and_bidi_control_stripping() -> None:
    """Verify text link marks enforce is_safe_url, bidi/control stripping, and paren encoding."""
    doc: dict[str, Any] = {
        "type": "paragraph",
        "content": [
            {
                "type": "text",
                "text": "Safe",
                "marks": [
                    {"type": "link", "attrs": {"href": "https://example.com/a(b)<c> d"}},
                    "non-dict-mark",
                ],
            },
            {"type": "text", "text": " "},
            {
                "type": "text",
                "text": "Unsafe",
                "marks": [{"type": "link", "attrs": {"href": "\x00\u202ejavascript:alert(1)"}}],
            },
            {"type": "text", "text": " "},
            {
                "type": "text",
                "text": "ControlSafe",
                "marks": [{"type": "link", "attrs": {"href": "https://example.com/\u200bok"}}],
            },
        ],
    }
    md = adf_to_markdown(doc)
    assert "[Safe](https://example.com/a%28b%29%3Cc%3E%20d)" in md
    assert " Unsafe " in md
    assert "javascript:" not in md
    assert "[ControlSafe](https://example.com/ok)" in md


def test_adf_depth_node_and_surrogate_limits() -> None:
    """Verify MAX_ADF_DEPTH=64, MAX_ADF_NODES=10_000, and lone-surrogate rejection."""
    assert MAX_ADF_DEPTH == 64
    assert MAX_ADF_NODES == 10_000

    # Depth 64 succeeds
    node_64: dict[str, Any] = {"type": "text", "text": "leaf"}
    for _ in range(MAX_ADF_DEPTH):
        node_64 = {"type": "blockquote", "content": [node_64]}
    assert "leaf" in adf_to_markdown(node_64)

    # Depth 65 fails closed
    node_65 = {"type": "blockquote", "content": [node_64]}
    with pytest.raises(ContentNormalizeError) as exc_depth:
        adf_to_markdown(node_65)
    assert exc_depth.value.code == "ADF_MAX_DEPTH_EXCEEDED"

    # Node count 10_000 succeeds (1 doc + 9_999 text nodes)
    ok_doc: dict[str, Any] = {
        "type": "doc",
        "content": [{"type": "text", "text": "x"} for _ in range(MAX_ADF_NODES - 1)],
    }
    assert len(adf_to_markdown(ok_doc).split("\n\n")) == MAX_ADF_NODES - 1

    # Node count 10_001 fails closed (in doc, codeBlock, and tableRow)
    too_many_doc: dict[str, Any] = {
        "type": "doc",
        "content": [{"type": "text", "text": "x"} for _ in range(MAX_ADF_NODES)],
    }
    with pytest.raises(ContentNormalizeError) as exc_nodes:
        adf_to_markdown(too_many_doc)
    assert exc_nodes.value.code == "ADF_MAX_NODES_EXCEEDED"

    too_many_code: dict[str, Any] = {
        "type": "codeBlock",
        "attrs": {"language": "text"},
        "content": [{"type": "text", "text": "a"} for _ in range(MAX_ADF_NODES)],
    }
    with pytest.raises(ContentNormalizeError) as exc_code_nodes:
        adf_to_markdown(too_many_code)
    assert exc_code_nodes.value.code == "ADF_MAX_NODES_EXCEEDED"

    too_many_table: dict[str, Any] = {
        "type": "table",
        "content": [{"type": "tableRow", "content": []} for _ in range(MAX_ADF_NODES)],
    }
    with pytest.raises(ContentNormalizeError) as exc_table_nodes:
        adf_to_markdown(too_many_table)
    assert exc_table_nodes.value.code == "ADF_MAX_NODES_EXCEEDED"

    # Depth 64 in tableRow fails closed when row is at depth 64
    deep_table: dict[str, Any] = {
        "type": "table",
        "content": [{"type": "tableRow", "content": []}],
    }
    for _ in range(MAX_ADF_DEPTH):
        deep_table = {"type": "blockquote", "content": [deep_table]}
    with pytest.raises(ContentNormalizeError) as exc_table_depth:
        adf_to_markdown(deep_table)
    assert exc_table_depth.value.code == "ADF_MAX_DEPTH_EXCEEDED"

    # Lone surrogates rejected across scalars, keys, attrs, and text
    for bad_payload in [
        "bad \ud800 scalar",
        {"type": "text", "text": "bad \udfff text"},
        {"type": "inlineCard", "attrs": {"url": "https://example.com/\ud800"}},
        {"type": "paragraph", "content": [{"\ud800": "key"}]},
    ]:
        with pytest.raises(ContentNormalizeError) as exc_surr:
            adf_to_markdown(bad_payload)
        assert exc_surr.value.code == "INVALID_UTF8_SURROGATE"


def test_adf_misc_edge_branches() -> None:
    """Cover malformed heading level, empty list items, and fallback containers."""
    assert (
        adf_to_markdown(
            {
                "type": "heading",
                "attrs": {"level": "invalid"},
                "content": [{"type": "text", "text": "Title"}],
            }
        )
        == "# Title"
    )
    assert (
        adf_to_markdown(
            {
                "type": "bulletList",
                "content": [{"type": "listItem", "content": []}],
            }
        )
        == ""
    )
    assert (
        adf_to_markdown(
            {
                "type": "orderedList",
                "content": [{"type": "listItem", "content": []}],
            }
        )
        == ""
    )
    assert (
        adf_to_markdown(
            {
                "type": "panel",
                "content": [{"type": "text", "text": "Panel body"}],
            }
        )
        == "Panel body"
    )
    assert adf_to_markdown({"type": "text", "text": 123}) == "123"
