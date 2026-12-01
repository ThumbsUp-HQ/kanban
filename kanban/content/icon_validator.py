# Copyright 2026 Kanban Platform Contributors
# Apache-2.0 License. See LICENSE for details.
"""Strict single-grapheme emoji validator for workspace and project icons (KAN-565)."""

from __future__ import annotations

import unicodedata
from typing import Final, NoReturn

from kanban.api.problems import ProblemException

MAX_ICON_EMOJI_BYTES: Final[int] = 32
MAX_CUSTOM_EMOJI_CLUSTERS: Final[int] = 2

_SURROGATE_MIN: Final[int] = 0xD800
_SURROGATE_MAX: Final[int] = 0xDFFF

_C0_MAX: Final[int] = 0x1F
_C1_MIN: Final[int] = 0x7F
_C1_MAX: Final[int] = 0x9F

_ZWJ: Final[int] = 0x200D
_VS15: Final[int] = 0xFE0E
_VS16: Final[int] = 0xFE0F
_COMBINING_KEYCAP: Final[int] = 0x20E3

_SKIN_TONE_MIN: Final[int] = 0x1F3FB
_SKIN_TONE_MAX: Final[int] = 0x1F3FF

_RI_MIN: Final[int] = 0x1F1E6
_RI_MAX: Final[int] = 0x1F1FF
_RI_PAIR_LEN: Final[int] = 2

_KEYCAP_SHORT_LEN: Final[int] = 2
_KEYCAP_VS_LEN: Final[int] = 3
_MIN_SUBDIVISION_LEN: Final[int] = 3

_BLACK_FLAG: Final[int] = 0x1F3F4
_TAG_CANCEL: Final[int] = 0xE007F
_TAG_LETTER_MIN: Final[int] = 0xE0061
_TAG_LETTER_MAX: Final[int] = 0xE007A
_TAG_DIGIT_MIN: Final[int] = 0xE0030
_TAG_DIGIT_MAX: Final[int] = 0xE0039
_MAX_TAG_CHARS: Final[int] = 16

_PLANE_14_MIN: Final[int] = 0xE0000
_PLANE_14_MAX: Final[int] = 0xE007F

_BASE_EMOJI_RANGES: Final[tuple[tuple[int, int], ...]] = (
    (0x2194, 0x2199),
    (0x2300, 0x23FF),
    (0x25AA, 0x25FE),
    (0x2600, 0x26FF),
    (0x2700, 0x27BF),
    (0x2B05, 0x2B55),
    (0x1F000, 0x1FAFF),
)

_BIDI_CONTROLS: Final[frozenset[int]] = frozenset(
    {
        0x061C,
        0x200E,
        0x200F,
        *range(0x202A, 0x202F),
        *range(0x2066, 0x206A),
    }
)

_FORBIDDEN_INVISIBLE: Final[frozenset[int]] = frozenset(
    {
        0x00AD,
        0x034F,
        0x200B,
        0x200C,
        *range(0x2060, 0x2065),
        0xFEFF,
        *range(0xFFF9, 0xFFFC),
    }
)

_BMP_STANDALONE_EMOJI_CPS: Final[frozenset[int]] = frozenset(
    {
        0x00A9,
        0x00AE,
        0x203C,
        0x2049,
        0x2122,
        0x2139,
        0x21A9,
        0x21AA,
        0x24C2,
        0x2934,
        0x2935,
        0x3030,
        0x303D,
        0x3297,
        0x3299,
    }
)


def _raise_invalid_emoji(detail: str) -> NoReturn:
    raise ProblemException(
        code="INVALID_ICON_EMOJI",
        status=422,
        title="Invalid Icon Emoji",
        detail=detail,
    )


def _is_tag_payload_cp(cp: int) -> bool:
    return (_TAG_LETTER_MIN <= cp <= _TAG_LETTER_MAX) or (_TAG_DIGIT_MIN <= cp <= _TAG_DIGIT_MAX)


def _is_base_emoji_cp(cp: int) -> bool:
    """Return True if code point is a valid non-modifier, non-RI base emoji character."""
    if _RI_MIN <= cp <= _RI_MAX or _SKIN_TONE_MIN <= cp <= _SKIN_TONE_MAX:
        return False
    if cp in (_ZWJ, _VS15, _VS16, _COMBINING_KEYCAP):
        return False
    if cp in _BMP_STANDALONE_EMOJI_CPS:
        return True
    return any(lo <= cp <= hi for lo, hi in _BASE_EMOJI_RANGES)


def _is_valid_keycap(cps: list[int]) -> bool:
    if len(cps) == _KEYCAP_SHORT_LEN:
        return chr(cps[0]) in "0123456789#*" and cps[1] == _COMBINING_KEYCAP
    if len(cps) == _KEYCAP_VS_LEN:
        return chr(cps[0]) in "0123456789#*" and cps[1] == _VS16 and cps[2] == _COMBINING_KEYCAP
    return False


def _is_valid_subdivision_flag(cps: list[int]) -> bool:
    if len(cps) < _MIN_SUBDIVISION_LEN or cps[0] != _BLACK_FLAG or cps[-1] != _TAG_CANCEL:
        return False
    tag_body = cps[1:-1]
    if not (1 <= len(tag_body) <= _MAX_TAG_CHARS):
        return False
    return all(_is_tag_payload_cp(cp) for cp in tag_body)


def _is_valid_emoji_segment(seg: list[int]) -> bool:
    """Validate one emoji segment: base + optional [FE0E|FE0F] + optional [1F3FB..1F3FF]."""
    if not seg or not _is_base_emoji_cp(seg[0]):
        return False
    if len(seg) == 1:
        return True

    has_vs = False
    has_skin = False
    for cp in seg[1:]:
        if cp in (_VS15, _VS16) and not has_vs:
            has_vs = True
        elif _SKIN_TONE_MIN <= cp <= _SKIN_TONE_MAX and not has_skin:
            has_skin = True
        else:
            return False
    return True


def _is_valid_zwj_or_single_emoji(cps: list[int]) -> bool:
    if not cps or cps[0] == _ZWJ or cps[-1] == _ZWJ:
        return False

    segments: list[list[int]] = []
    current: list[int] = []
    for cp in cps:
        if cp == _ZWJ:
            if not current:
                return False
            segments.append(current)
            current = []
        else:
            current.append(cp)
    if not current:
        return False
    segments.append(current)

    return all(_is_valid_emoji_segment(seg) for seg in segments)


def _extract_safe_codepoints(value: str) -> list[int]:
    """Verify surrogates, byte bounds, and absence of whitespace/controls/marks."""
    for ch in value:
        cp = ord(ch)
        if _SURROGATE_MIN <= cp <= _SURROGATE_MAX:
            surr_detail = "Icon emoji contains a forbidden UTF-16 lone surrogate character."
            raise ProblemException(
                code="INVALID_UTF8_SURROGATE",
                status=422,
                title="Invalid UTF-8 Surrogate",
                detail=surr_detail,
            )

    if not value:
        _raise_invalid_emoji("Icon emoji must not be empty.")

    if len(value.encode("utf-8")) > MAX_ICON_EMOJI_BYTES:
        _raise_invalid_emoji(f"Icon emoji exceeds maximum {MAX_ICON_EMOJI_BYTES} UTF-8 bytes.")

    cps: list[int] = []
    for ch in value:
        cp = ord(ch)
        if ch.isspace() or unicodedata.category(ch).startswith("Z"):
            _raise_invalid_emoji("Icon emoji must not contain whitespace.")
        if cp in _BIDI_CONTROLS or cp in _FORBIDDEN_INVISIBLE:
            _raise_invalid_emoji("Icon emoji contains forbidden control or BiDi characters.")
        if cp <= _C0_MAX or (_C1_MIN <= cp <= _C1_MAX):
            _raise_invalid_emoji("Icon emoji contains forbidden C0/C1 control characters.")
        cat = unicodedata.category(ch)
        if cat in ("Mn", "Mc", "Me") and cp not in (_VS15, _VS16, _COMBINING_KEYCAP):
            _raise_invalid_emoji("Icon emoji contains disallowed combining marks.")
        cps.append(cp)
    return cps


def validate_icon_emoji(value: str) -> str:
    """Validate that ``value`` is exactly one visual emoji grapheme cluster (<= 32 UTF-8 bytes).

    Never strips or mutates input; raises ``ProblemException(422)`` on lone surrogates or
    malformed/multi-emoji/control inputs.
    """
    if not isinstance(value, str):
        _raise_invalid_emoji("Icon emoji must be a string.")

    cps = _extract_safe_codepoints(value)

    if _is_valid_keycap(cps):
        return value

    if len(cps) == _RI_PAIR_LEN and all(_RI_MIN <= cp <= _RI_MAX for cp in cps):
        return value

    if _is_valid_subdivision_flag(cps):
        return value

    if any(_PLANE_14_MIN <= cp <= _PLANE_14_MAX for cp in cps):
        _raise_invalid_emoji("Icon emoji contains disallowed Plane-14 tag characters.")

    if _is_valid_zwj_or_single_emoji(cps):
        return value

    _raise_invalid_emoji("Icon emoji must be a single valid emoji grapheme cluster.")


def _raise_invalid_custom_emoji(detail: str) -> NoReturn:
    raise ProblemException(
        code="INVALID_CUSTOM_EMOJI",
        status=422,
        title="Invalid Custom Emoji",
        detail=detail,
    )


def _consume_emoji_segment(cps: list[int], start: int) -> int | None:
    """Consume one base emoji + optional VS15/VS16 + optional skin tone modifier."""
    if start >= len(cps) or not _is_base_emoji_cp(cps[start]):
        return None
    pos = start + 1
    has_vs = False
    has_skin = False
    while pos < len(cps):
        cp = cps[pos]
        if cp in (_VS15, _VS16) and not has_vs:
            has_vs = True
            pos += 1
        elif _SKIN_TONE_MIN <= cp <= _SKIN_TONE_MAX and not has_skin:
            has_skin = True
            pos += 1
        else:
            break
    return pos


def _consume_subdivision_flag(cps: list[int], start: int) -> int | None:
    """Consume a subdivision flag sequence starting at ``start`` if valid."""
    pos = start + 1
    while pos < len(cps) and _is_tag_payload_cp(cps[pos]) and (pos - start - 1) <= _MAX_TAG_CHARS:
        pos += 1
    tag_count = pos - (start + 1)
    if 1 <= tag_count <= _MAX_TAG_CHARS and pos < len(cps) and cps[pos] == _TAG_CANCEL:
        return pos + 1
    return None


def _consume_zwj_emoji_cluster(cps: list[int], start: int) -> int | None:
    """Consume a single base emoji or ZWJ emoji sequence starting at ``start``."""
    end_seg = _consume_emoji_segment(cps, start)
    if end_seg is None:
        return None
    pos = end_seg
    while pos < len(cps) and cps[pos] == _ZWJ:
        next_seg = _consume_emoji_segment(cps, pos + 1)
        if next_seg is None:
            return None
        pos = next_seg
    return pos


def _consume_emoji_cluster(cps: list[int], start: int) -> int | None:
    """Consume exactly one valid emoji grapheme cluster starting at ``start``."""
    rem = len(cps) - start
    if rem >= _KEYCAP_VS_LEN and _is_valid_keycap(cps[start : start + _KEYCAP_VS_LEN]):
        return start + _KEYCAP_VS_LEN
    if rem >= _KEYCAP_SHORT_LEN and _is_valid_keycap(cps[start : start + _KEYCAP_SHORT_LEN]):
        return start + _KEYCAP_SHORT_LEN
    if rem >= _RI_PAIR_LEN and all(
        _RI_MIN <= cp <= _RI_MAX for cp in cps[start : start + _RI_PAIR_LEN]
    ):
        return start + _RI_PAIR_LEN
    if (
        cps[start] == _BLACK_FLAG
        and rem >= _MIN_SUBDIVISION_LEN
        and _is_tag_payload_cp(cps[start + 1])
    ):
        return _consume_subdivision_flag(cps, start)
    if _PLANE_14_MIN <= cps[start] <= _PLANE_14_MAX:
        return None
    return _consume_zwj_emoji_cluster(cps, start)


def validate_custom_emoji(value: str) -> str:
    """Validate that ``value`` is 1..2 valid emoji grapheme clusters (<= 32 UTF-8 bytes).

    Rejects UTF-16 lone surrogates (0xD800..0xDFFF) first with ``422 INVALID_UTF8_SURROGATE``,
    and rejects empty strings, ASCII/HTML tags (e.g. ``<script>``), whitespace, C0/C1/BiDi
    controls, and > 2 emoji clusters with ``422 INVALID_CUSTOM_EMOJI``.
    """
    if not isinstance(value, str):
        _raise_invalid_custom_emoji("Custom emoji must be a string.")

    try:
        cps = _extract_safe_codepoints(value)
    except ProblemException as exc:
        if exc.code == "INVALID_UTF8_SURROGATE":
            raise
        _raise_invalid_custom_emoji(exc.detail or "Invalid custom emoji.")

    if "<" in value or ">" in value:
        _raise_invalid_custom_emoji("Custom emoji must not contain HTML angle brackets.")

    pos = 0
    clusters = 0
    while pos < len(cps):
        next_pos = _consume_emoji_cluster(cps, pos)
        if next_pos is None:
            _raise_invalid_custom_emoji(
                "Custom emoji must consist strictly of 1 to 2 valid emoji grapheme clusters."
            )
        clusters += 1
        if clusters > MAX_CUSTOM_EMOJI_CLUSTERS:
            _raise_invalid_custom_emoji(
                f"Custom emoji must not exceed {MAX_CUSTOM_EMOJI_CLUSTERS} emoji grapheme clusters."
            )
        pos = next_pos

    return value
