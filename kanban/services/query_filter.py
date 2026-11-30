# Copyright 2026 Kanban Platform Contributors
# Apache-2.0 License. See LICENSE for details.
"""Shared query parameter validation and SQL ILIKE substring escaping helpers."""

from __future__ import annotations

from kanban.api.problems import ProblemException

_SURROGATE_MIN = 0xD800
_SURROGATE_MAX = 0xDFFF


def reject_lone_surrogates(value: str) -> None:
    """Reject UTF-16 lone surrogate code points (0xD800-0xDFFF) before UTF-8 encoding."""
    for ch in value:
        if _SURROGATE_MIN <= ord(ch) <= _SURROGATE_MAX:
            raise ProblemException(
                code="INVALID_UTF8_SURROGATE",
                status=422,
                title="Invalid UTF-8 Surrogate",
                detail="Query parameter contains invalid UTF-16 lone surrogate code points.",
            )


def escape_ilike_literal(value: str) -> str:
    """Escape SQL LIKE/ILIKE metacharacters (backslash first, then percent and underscore)."""
    return value.replace("\\", "\\\\").replace("%", "\\%").replace("_", "\\_")


def build_ilike_substring_pattern(q: str | None) -> str | None:
    """Validate and trim ``q``, returning an escaped ``%...%`` ILIKE pattern or ``None``."""
    if q is None:
        return None
    reject_lone_surrogates(q)
    clean_q = q.strip()
    if not clean_q:
        return None
    escaped = escape_ilike_literal(clean_q)
    return f"%{escaped}%"
