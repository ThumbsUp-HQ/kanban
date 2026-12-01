# Copyright 2026 Kanban Platform Contributors
# Apache-2.0 License. See LICENSE for details.
"""Unit tests for strict single-grapheme emoji validator (KAN-565)."""

from __future__ import annotations

import pytest

from kanban.api.problems import ProblemException
from kanban.content.icon_validator import validate_custom_emoji, validate_icon_emoji


@pytest.mark.parametrize(
    "emoji",
    [
        "👍",
        "🚀",
        "🛡️",
        "⚙️",
        "©️",
        "®️",
        "™️",
        "\u2139\ufe0f",
        "‼️",
        "↔️",
        "⏰",
        "▪️",
        "⭐",
        "〰️",
        "㊗️",
        "👍🏽",
        "👨‍💻",
        "👩‍🔬",
        "👨‍👩‍👧‍👦",
        "🏳️‍🌈",
        "🏴‍☠️",
        "1️⃣",
        "#️⃣",
        "*️⃣",
        "1\u20e3",
        "🇺🇸",
        "🇯🇵",
        "🏴󠁧󠁢󠁥󠁮󠁧󠁿",
        "🏴󠁧󠁢󠁳󠁣󠁴󠁿",
        "🏴󠁧󠁢󠁷󠁬󠁳󠁿",
    ],
)
def test_validate_icon_emoji_accepts_single_graphemes(emoji: str) -> None:
    """Valid single visual emoji graphemes (including ZWJ, skin tone, keycaps, flags) pass."""
    assert validate_icon_emoji(emoji) == emoji


@pytest.mark.parametrize(
    "bad",
    [
        "",
        "A",
        "AB",
        "12",
        "1",
        "#",
        "*",
        "<script>",
        "👍 ",
        " 👍",
        "👍\n",
        "👍 👍",
        "👍👍",
        "🚀✨",
        "👨💻",  # two emojis without ZWJ
        "\u200d👍",  # leading ZWJ
        "👍\u200d",  # trailing ZWJ
        "👨\u200d\u200d💻",  # double ZWJ
        "🏽",  # standalone skin tone modifier
        "👍🏽🏽",  # duplicate skin tone modifier
        "👍\ufe0f\ufe0e",  # duplicate variation selector
        "🇺",  # incomplete regional indicator flag
        "🇺🇸🇬🇧",  # multiple flags
        "👍\u0301",  # combining acute accent
        "a\u0300",  # Latin with combining mark
        "a\u20e3",  # invalid keycap base
        "1\ufe0e\u20e3",  # VS15 instead of VS16 on keycap
        "\u202e👍",  # BiDi RLO
        "👍\u200f",  # BiDi RLM
        "\u061c👍",  # Arabic letter mark
        "\u2066👍",  # BiDi isolate
        "👍\u200b",  # zero-width space
        "👍\u00ad",  # soft hyphen
        "👍\ufeff",  # BOM
        "👍\x00",  # NUL C0 control
        "👍\x7f",  # DEL C1 control
        "\U000e0061",  # bare Plane-14 tag char
        "🏴\U000e007f",  # empty subdivision tag body
        "🏴" + ("\U000e0061" * 17) + "\U000e007f",  # > 16 tag chars (and > 32 bytes)
        "🏴\U000e0061",  # unterminated subdivision flag
        "🚀" * 10,  # > 32 UTF-8 bytes
    ],
)
def test_validate_icon_emoji_rejects_invalid_inputs(bad: str) -> None:
    """Reject empty, ASCII, multi-emoji, whitespace, BiDi, controls, and malformed tags."""
    with pytest.raises(ProblemException) as exc_info:
        validate_icon_emoji(bad)
    assert exc_info.value.status == 422
    assert exc_info.value.code == "INVALID_ICON_EMOJI"


def test_validate_icon_emoji_rejects_non_string() -> None:
    """Reject non-string input with 422 INVALID_ICON_EMOJI."""
    with pytest.raises(ProblemException) as exc_info:
        validate_icon_emoji(123)  # type: ignore[arg-type]
    assert exc_info.value.status == 422
    assert exc_info.value.code == "INVALID_ICON_EMOJI"


@pytest.mark.parametrize("surrogate_input", ["\ud83d", "👍\udfff"])
def test_validate_icon_emoji_rejects_lone_surrogates_first(surrogate_input: str) -> None:
    """Reject UTF-16 lone surrogates before UTF-8 encoding with INVALID_UTF8_SURROGATE."""
    with pytest.raises(ProblemException) as exc_info:
        validate_icon_emoji(surrogate_input)
    assert exc_info.value.status == 422
    assert exc_info.value.code == "INVALID_UTF8_SURROGATE"


@pytest.mark.parametrize(
    "emoji",
    [
        "💡",
        "⚙️",
        "👍🏽",
        "👍🏽✨",
        "🧪✨",
        "🚀🔥",
        "1️⃣",
        "1\u20e3",
        "#️⃣2️⃣",
        "🇺🇸",
        "🇺🇸🇬🇧",
        "🏴󠁧󠁢󠁥󠁮󠁧󠁿",
        "👩‍🔬✨",
        "⭐",
    ],
)
def test_validate_custom_emoji_accepts_one_or_two_clusters(emoji: str) -> None:
    """Accept 1 or 2 valid emoji grapheme clusters <= 32 UTF-8 bytes (KAN-582)."""
    assert validate_custom_emoji(emoji) == emoji


@pytest.mark.parametrize(
    "bad",
    [
        "",
        "A",
        "<script>",
        "💡>alert(1)",
        "💡 ",
        " 💡",
        "💡\n",
        "💡\t🚀",
        "💡🚀✨",
        "1️⃣2️⃣3️⃣",
        "🇺🇸🇬🇧🇯🇵",
        "🇺",
        "🇺🇸🇺",
        "1\ufe0e\u20e3",
        "\u200d💡",
        "💡\u200d",
        "🏽",
        "\u202e💡",
        "💡\u200b",
        "💡\x00",
        "🏴\U000e007f",
        "🏴\U000e0061",
        "🏴\U000e0061\U000e0062",
        "\U000e0061",
        "👨‍👩‍👧‍👦👨‍👩‍👧‍👦",  # 2 clusters exceeding 32 UTF-8 bytes (50 bytes)
    ],
)
def test_validate_custom_emoji_rejects_hostile_and_invalid_inputs(bad: str) -> None:
    """Reject HTML tags, ASCII, >2 clusters, >32 UTF-8 bytes, whitespace, BiDi, and controls."""
    with pytest.raises(ProblemException) as exc_info:
        validate_custom_emoji(bad)
    assert exc_info.value.status == 422
    assert exc_info.value.code == "INVALID_CUSTOM_EMOJI"


def test_validate_custom_emoji_rejects_non_string() -> None:
    """Reject non-string input with 422 INVALID_CUSTOM_EMOJI."""
    with pytest.raises(ProblemException) as exc_info:
        validate_custom_emoji(42)  # type: ignore[arg-type]
    assert exc_info.value.status == 422
    assert exc_info.value.code == "INVALID_CUSTOM_EMOJI"


@pytest.mark.parametrize("surrogate_input", ["\ud83d", "💡\udfff"])
def test_validate_custom_emoji_rejects_lone_surrogates_first(surrogate_input: str) -> None:
    """Reject UTF-16 lone surrogates before UTF-8 encoding with INVALID_UTF8_SURROGATE."""
    with pytest.raises(ProblemException) as exc_info:
        validate_custom_emoji(surrogate_input)
    assert exc_info.value.status == 422
    assert exc_info.value.code == "INVALID_UTF8_SURROGATE"
