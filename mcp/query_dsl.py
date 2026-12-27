# Copyright 2026 Kanban Platform Contributors
# Apache-2.0 License. See LICENSE for details.
"""Bounded O(N) search query DSL parser and legacy argument normalizer (KAN-880)."""

from __future__ import annotations

from dataclasses import dataclass, field
from typing import Any, Final

from mcp.errors import KbMcpError, McpErrorCode

__all__ = [
    "MAX_ARRAY_ITEMS",
    "MAX_CURSOR_LEN",
    "MAX_LIMIT",
    "MAX_QUERY_LEN",
    "MAX_STATE_GROUPS",
    "MAX_SURROGATE_DEPTH",
    "MAX_SURROGATE_NODES",
    "MAX_TOKENS",
    "SearchQueryAst",
    "assert_no_surrogates",
    "normalize_search_tickets_args",
    "parse_search_query_dsl",
]

MAX_QUERY_LEN: Final[int] = 500
MAX_TOKENS: Final[int] = 32
MAX_ARRAY_ITEMS: Final[int] = 20
MAX_STATE_GROUPS: Final[int] = 5
MAX_LIMIT: Final[int] = 50
MAX_CURSOR_LEN: Final[int] = 200
MAX_SURROGATE_DEPTH: Final[int] = 32
MAX_SURROGATE_NODES: Final[int] = 10_000

_SURROGATE_MIN: Final[int] = 0xD800
_SURROGATE_MAX: Final[int] = 0xDFFF
_ASCII_CTRL_MAX: Final[int] = 32
_ASCII_DEL: Final[int] = 127
_C1_CTRL_MIN: Final[int] = 0x80
_C1_CTRL_MAX: Final[int] = 0x9F

_VALID_STAGES: Final[tuple[str, ...]] = (
    "open",
    "started",
    "unstarted",
    "backlog",
    "completed",
    "cancelled",
)
_VALID_STAGE_GROUPS: Final[tuple[str, ...]] = (
    "started",
    "unstarted",
    "backlog",
    "completed",
    "cancelled",
)
_VALID_PRIORITIES: Final[tuple[str, ...]] = ("urgent", "high", "medium", "low", "none")
_VALID_GATES: Final[tuple[str, ...]] = ("pending", "approved", "rejected")
_VALID_IS: Final[tuple[str, ...]] = (
    "closed",
    "open",
    "blocked",
    "unblocked",
    "fixture",
    "fixtures",
)
_VALID_MODES: Final[tuple[str, ...]] = ("lexical", "hybrid")
_VALID_LODS: Final[tuple[str, ...]] = ("low", "summary", "standard")

_CANONICAL_KEYS: Final[frozenset[str]] = frozenset({"query", "limit", "cursor"})
_LEGACY_KEYS: Final[frozenset[str]] = frozenset(
    {
        "project",
        "project_slug",
        "workspace",
        "states",
        "state_groups",
        "priority",
        "priorities",
        "assignees",
        "labels",
        "cycle",
        "modules",
        "blocked",
        "gate_status",
        "include_closed",
        "include_fixtures",
        "mode",
        "lod",
    }
)
_ALLOWED_INPUT_KEYS: Final[frozenset[str]] = _CANONICAL_KEYS | _LEGACY_KEYS

_KNOWN_QUALIFIERS: Final[frozenset[str]] = frozenset(
    {
        "project",
        "p",
        "workspace",
        "ws",
        "state",
        "-state",
        "stage",
        "priority",
        "pri",
        "assignee",
        "label",
        "cycle",
        "module",
        "gate",
        "gate_status",
        "parent",
        "is",
        "mode",
    }
)


@dataclass(frozen=True, slots=True)
class SearchQueryAst:
    """Structured AST produced by bounded O(N) parsing of a search_tickets DSL query."""

    text: str = ""
    project: str | None = None
    workspace: str | None = None
    states: tuple[str, ...] = ()
    exclude_states: tuple[str, ...] = ()
    stages: tuple[str, ...] = ()
    priorities: tuple[str, ...] = ()
    assignees: tuple[str, ...] = ()
    labels: tuple[str, ...] = ()
    cycles: tuple[str, ...] = ()
    modules: tuple[str, ...] = ()
    gate_status: str | None = None
    parent: str | None = None
    include_closed: bool | None = None
    blocked: bool | None = None
    include_fixtures: bool = False
    mode: str = "lexical"
    mode_explicit: bool = False
    is_help: bool = False


def assert_no_surrogates(
    value: object,
    *,
    field: str = "query",
    _depth: int = 0,
    _budget: list[int] | None = None,
) -> None:
    """Reject UTF-16 lone surrogates fail-closed with bounded depth and total node count."""
    if _depth > MAX_SURROGATE_DEPTH:
        msg = f"Nesting depth exceeds maximum of {MAX_SURROGATE_DEPTH}"
        raise KbMcpError(McpErrorCode.VALIDATION_FAILED, msg, field=field)
    budget = [0] if _budget is None else _budget
    budget[0] += 1
    if budget[0] > MAX_SURROGATE_NODES:
        msg = f"Input structure exceeds maximum of {MAX_SURROGATE_NODES} nodes"
        raise KbMcpError(McpErrorCode.VALIDATION_FAILED, msg, field=field)
    if isinstance(value, str):
        for ch in value:
            cp = ord(ch)
            if _SURROGATE_MIN <= cp <= _SURROGATE_MAX:
                msg = "INVALID_UTF8_SURROGATE"
                raise KbMcpError(McpErrorCode.VALIDATION_FAILED, msg, field=field)
        return
    if isinstance(value, (list, tuple, set, frozenset)):
        for item in value:
            assert_no_surrogates(item, field=field, _depth=_depth + 1, _budget=budget)
        return
    if isinstance(value, dict):
        for k, v in value.items():
            assert_no_surrogates(k, field=field, _depth=_depth + 1, _budget=budget)
            assert_no_surrogates(v, field=field, _depth=_depth + 1, _budget=budget)


def _is_control_char(ch: str) -> bool:
    """Return True for ASCII control chars, DEL, and Unicode C1 control chars."""
    cp = ord(ch)
    return 0 <= cp < _ASCII_CTRL_MAX or cp == _ASCII_DEL or _C1_CTRL_MIN <= cp <= _C1_CTRL_MAX


def _assert_no_control_chars(value: str, *, field: str) -> None:
    """Reject control characters in scalar legacy parameters fail-closed."""
    if any(_is_control_char(ch) for ch in value):
        msg = f"{field} contains invalid control characters"
        raise KbMcpError(McpErrorCode.VALIDATION_FAILED, msg, field=field)


def _assert_no_query_control_chars(raw_query: str, *, field: str = "query") -> None:
    """Reject non-whitespace ASCII/C1/DEL control chars (including NUL and NEL 0x85) fail-closed."""
    if any(_is_control_char(ch) and ch not in ("\t", "\n", "\r") for ch in raw_query):
        msg = f"{field} contains invalid control characters"
        raise KbMcpError(McpErrorCode.VALIDATION_FAILED, msg, field=field)


def _scan_quoted_segment(text: str, start: int, quote: str, qual: str | None) -> tuple[str, int]:
    """Scan a quoted segment starting after the opening quote, returning (inner, next_idx)."""
    n = len(text)
    i = start
    buf: list[str] = []
    while i < n:
        ch = text[i]
        if ch == "\\" and i + 1 < n and text[i + 1] in (quote, "\\"):
            buf.append(text[i + 1])
            i += 2
            continue
        if ch == quote:
            return "".join(buf), i + 1
        buf.append(ch)
        i += 1
    ctx = f"qualifier '{qual}:'" if qual else "search query"
    msg = f"Unclosed quote in {ctx}"
    raise KbMcpError(McpErrorCode.VALIDATION_FAILED, msg, field="query")


def _scan_single_qualifier_atom(text: str, start: int, qual: str) -> tuple[str, int]:
    """Scan one quoted or unquoted atom inside a comma-separated qualifier value."""
    n = len(text)
    if start >= n or text[start].isspace():
        msg = f"Qualifier '{qual}:' requires a non-empty value"
        raise KbMcpError(McpErrorCode.VALIDATION_FAILED, msg, field="query")

    if text[start] in ('"', "'"):
        val, next_idx = _scan_quoted_segment(text, start + 1, text[start], qual)
        cleaned = val.strip()
        if not cleaned:
            msg = f"Empty value in qualifier '{qual}:'"
            raise KbMcpError(McpErrorCode.VALIDATION_FAILED, msg, field="query")
        if next_idx < n and text[next_idx] != "," and not text[next_idx].isspace():
            msg = f"Unexpected character after closing quote in '{qual}:'"
            raise KbMcpError(McpErrorCode.VALIDATION_FAILED, msg, field="query")
        return cleaned, next_idx

    idx = start
    while idx < n and not text[idx].isspace() and text[idx] != ",":
        idx += 1
    raw_val = text[start:idx].strip()
    if not raw_val:
        msg = f"Empty value in qualifier '{qual}:'"
        raise KbMcpError(McpErrorCode.VALIDATION_FAILED, msg, field="query")
    return raw_val, idx


def _scan_qualifier_values(text: str, start: int, qual: str) -> tuple[list[str], int]:
    """Parse comma-separated values after 'qual:', supporting mid-token quotes."""
    n = len(text)
    i = start
    values: list[str] = []
    while True:
        atom, i = _scan_single_qualifier_atom(text, i, qual)
        values.append(atom)
        if i < n and text[i] == ",":
            i += 1
            continue
        break

    if len(values) > MAX_ARRAY_ITEMS:
        msg = f"Qualifier '{qual}:' exceeds maximum of {MAX_ARRAY_ITEMS} items"
        raise KbMcpError(McpErrorCode.VALIDATION_FAILED, msg, field="query")
    return values, i


def _tokenize_dsl(cleaned: str) -> list[tuple[str | None, list[str], bool]]:
    """Tokenize cleaned DSL string in bounded O(N) time without regexes."""
    tokens: list[tuple[str | None, list[str], bool]] = []
    n = len(cleaned)
    i = 0

    while i < n:
        while i < n and cleaned[i].isspace():
            i += 1
        if i >= n:
            break

        if cleaned[i] in ('"', "'"):
            quote = cleaned[i]
            inner, i = _scan_quoted_segment(cleaned, i + 1, quote, None)
            if i < n and not cleaned[i].isspace():
                msg = "Unexpected character after closing quote in query"
                raise KbMcpError(McpErrorCode.VALIDATION_FAILED, msg, field="query")
            tokens.append((None, [f"{quote}{inner}{quote}"], True))
        else:
            tok_start = i
            while i < n and not cleaned[i].isspace() and cleaned[i] != ":":
                i += 1
            candidate_key = cleaned[tok_start:i].lower()
            if i < n and cleaned[i] == ":" and candidate_key in _KNOWN_QUALIFIERS:
                values, i = _scan_qualifier_values(cleaned, i + 1, candidate_key)
                tokens.append((candidate_key, values, False))
            else:
                while i < n and not cleaned[i].isspace():
                    i += 1
                tokens.append((None, [cleaned[tok_start:i]], False))

        if len(tokens) > MAX_TOKENS:
            msg = f"Query exceeds maximum of {MAX_TOKENS} tokens"
            raise KbMcpError(McpErrorCode.VALIDATION_FAILED, msg, field="query")

    return tokens


@dataclass
class _AstAccumulator:
    """Mutable accumulator for assembling immutable SearchQueryAst."""

    free_tokens: list[tuple[str, bool]] = field(default_factory=list)
    project: str | None = None
    workspace: str | None = None
    states: list[str] = field(default_factory=list)
    exclude_states: list[str] = field(default_factory=list)
    stages: list[str] = field(default_factory=list)
    priorities: list[str] = field(default_factory=list)
    assignees: list[str] = field(default_factory=list)
    labels: list[str] = field(default_factory=list)
    cycles: list[str] = field(default_factory=list)
    modules: list[str] = field(default_factory=list)
    gate_status: str | None = None
    parent: str | None = None
    include_closed: bool | None = None
    blocked: bool | None = None
    include_fixtures: bool = False
    mode: str = "lexical"
    mode_explicit: bool = False
    has_non_project_qualifier: bool = False


def _apply_project_qualifier(acc: _AstAccumulator, values: list[str]) -> None:
    if len(values) != 1:
        msg = "Qualifier 'project:' accepts a single value"
        raise KbMcpError(McpErrorCode.VALIDATION_FAILED, msg, field="query")
    raw_val = values[0].strip()
    ws_part: str | None = None
    proj_part = raw_val
    if "/" in raw_val:
        parts = raw_val.split("/")
        if len(parts) != 2 or not parts[0].strip() or not parts[1].strip():  # noqa: PLR2004
            msg = f"Invalid project reference '{raw_val}'. Expected 'KEY' or 'workspace/KEY'"
            raise KbMcpError(McpErrorCode.VALIDATION_FAILED, msg, field="query")
        ws_part, proj_part = parts[0].strip(), parts[1].strip()

    if acc.project is not None and acc.project.upper() != proj_part.upper():
        msg = f"Conflicting project qualifiers '{acc.project}' and '{proj_part}'"
        raise KbMcpError(McpErrorCode.VALIDATION_FAILED, msg, field="query")
    acc.project = proj_part
    if ws_part is not None:
        if acc.workspace is not None and acc.workspace != ws_part:
            msg = f"Conflicting workspace qualifiers '{acc.workspace}' and '{ws_part}'"
            raise KbMcpError(McpErrorCode.VALIDATION_FAILED, msg, field="query")
        acc.workspace = ws_part


def _apply_workspace_qualifier(acc: _AstAccumulator, values: list[str]) -> None:
    if len(values) != 1:
        msg = "Qualifier 'workspace:' accepts a single value"
        raise KbMcpError(McpErrorCode.VALIDATION_FAILED, msg, field="query")
    ws_val = values[0].strip()
    if acc.workspace is not None and acc.workspace != ws_val:
        msg = f"Conflicting workspace qualifiers '{acc.workspace}' and '{ws_val}'"
        raise KbMcpError(McpErrorCode.VALIDATION_FAILED, msg, field="query")
    acc.workspace = ws_val


def _set_exclusive_bool(
    *,
    current: bool | None,
    target: bool,
    conflict_msg: str,
) -> bool:
    if current is not None and current is not target:
        raise KbMcpError(McpErrorCode.VALIDATION_FAILED, conflict_msg, field="query")
    return target


def _apply_is_qualifier(acc: _AstAccumulator, values: list[str]) -> None:
    for v in values:
        norm = v.strip().lower()
        if norm not in _VALID_IS:
            msg = f"Invalid is: qualifier '{v}'"
            raise KbMcpError(
                McpErrorCode.VALIDATION_FAILED,
                msg,
                field="query",
                valid_options=list(_VALID_IS),
            )
        if norm in ("closed", "open"):
            acc.include_closed = _set_exclusive_bool(
                current=acc.include_closed,
                target=(norm == "closed"),
                conflict_msg="Conflicting 'is:closed' and 'is:open' qualifiers",
            )
        elif norm in ("blocked", "unblocked"):
            acc.blocked = _set_exclusive_bool(
                current=acc.blocked,
                target=(norm == "blocked"),
                conflict_msg="Conflicting 'is:blocked' and 'is:unblocked' qualifiers",
            )
        else:
            acc.include_fixtures = True


def _apply_enum_list_qualifier(
    target: list[str],
    values: list[str],
    valid: tuple[str, ...],
    label: str,
) -> None:
    for v in values:
        norm = v.strip().lower()
        if norm not in valid:
            msg = f"Invalid {label} '{v}'"
            raise KbMcpError(
                McpErrorCode.VALIDATION_FAILED,
                msg,
                field="query",
                valid_options=list(valid),
            )
        if norm not in target:
            target.append(norm)


def _normalize_assignee_value(raw: str) -> str:
    cleaned = raw.strip()
    low = cleaned.lower()
    if low in ("@me", "me"):
        return "me"
    if low == "unassigned":
        return "unassigned"
    return cleaned


def _apply_scalar_enum_qualifier(
    current: str | None,
    values: list[str],
    valid: tuple[str, ...],
    label: str,
) -> str:
    if len(values) != 1:
        msg = f"Qualifier '{label}:' accepts a single value"
        raise KbMcpError(McpErrorCode.VALIDATION_FAILED, msg, field="query")
    norm = values[0].strip().lower()
    if norm not in valid:
        msg = f"Invalid {label} '{values[0]}'"
        raise KbMcpError(
            McpErrorCode.VALIDATION_FAILED,
            msg,
            field="query",
            valid_options=list(valid),
        )
    if current is not None and current != norm:
        msg = f"Conflicting {label} qualifiers '{current}' and '{norm}'"
        raise KbMcpError(McpErrorCode.VALIDATION_FAILED, msg, field="query")
    return norm


def _apply_qualifier_token(acc: _AstAccumulator, key: str, values: list[str]) -> None:  # noqa: C901, PLR0912
    if key in ("project", "p"):
        _apply_project_qualifier(acc, values)
        return
    if key in ("workspace", "ws"):
        _apply_workspace_qualifier(acc, values)
        return

    acc.has_non_project_qualifier = True
    if key == "state":
        acc.states.extend(values)
    elif key == "-state":
        acc.exclude_states.extend(values)
    elif key == "stage":
        _apply_enum_list_qualifier(acc.stages, values, _VALID_STAGES, "stage")
    elif key in ("priority", "pri"):
        _apply_enum_list_qualifier(acc.priorities, values, _VALID_PRIORITIES, "priority")
    elif key == "assignee":
        acc.assignees.extend(_normalize_assignee_value(v) for v in values)
    elif key == "label":
        acc.labels.extend(values)
    elif key == "cycle":
        acc.cycles.extend(values)
    elif key == "module":
        acc.modules.extend(values)
    elif key in ("gate", "gate_status"):
        acc.gate_status = _apply_scalar_enum_qualifier(
            acc.gate_status, values, _VALID_GATES, "gate_status"
        )
    elif key == "parent":
        if len(values) != 1:
            msg = "Qualifier 'parent:' accepts a single value"
            raise KbMcpError(McpErrorCode.VALIDATION_FAILED, msg, field="query")
        if acc.parent is not None:
            msg = "Repeated or conflicting 'parent:' qualifier"
            raise KbMcpError(McpErrorCode.VALIDATION_FAILED, msg, field="query")
        p_val = values[0].strip()
        acc.parent = "none" if p_val.lower() == "none" else p_val
    elif key == "is":
        _apply_is_qualifier(acc, values)
    elif key == "mode":
        prev = acc.mode if acc.mode_explicit else None
        acc.mode = _apply_scalar_enum_qualifier(prev, values, _VALID_MODES, "mode")
        acc.mode_explicit = True


def _check_array_cap(items: list[str], label: str) -> tuple[str, ...]:
    if not items:
        return ()
    if len(items) > MAX_ARRAY_ITEMS:
        msg = f"Qualifier '{label}:' exceeds maximum of {MAX_ARRAY_ITEMS} items"
        raise KbMcpError(McpErrorCode.VALIDATION_FAILED, msg, field="query")
    return tuple(items)


def parse_search_query_dsl(raw_query: str | None) -> SearchQueryAst:
    """Parse search_tickets DSL query string into a validated SearchQueryAst in O(N) time."""
    if raw_query is None:
        return SearchQueryAst()
    raw_obj: object = raw_query
    if not isinstance(raw_obj, str):
        msg = "query must be a string"
        raise KbMcpError(McpErrorCode.VALIDATION_FAILED, msg, field="query")

    assert_no_surrogates(raw_query, field="query")
    if len(raw_query) > MAX_QUERY_LEN:
        msg = f"query length ({len(raw_query)}) exceeds maximum of {MAX_QUERY_LEN}"
        raise KbMcpError(McpErrorCode.VALIDATION_FAILED, msg, field="query")
    _assert_no_query_control_chars(raw_query, field="query")

    if not raw_query.strip():
        return SearchQueryAst()

    tokens = _tokenize_dsl(raw_query)
    acc = _AstAccumulator()
    for key, values, is_quoted in tokens:
        if key is None:
            acc.free_tokens.append((values[0], is_quoted))
        else:
            _apply_qualifier_token(acc, key, values)

    is_help = (
        len(acc.free_tokens) == 1
        and not acc.free_tokens[0][1]
        and acc.free_tokens[0][0].lower() == "help"
        and not acc.has_non_project_qualifier
    )
    free_text = "" if is_help else " ".join(tok for tok, _ in acc.free_tokens)

    return SearchQueryAst(
        text=free_text,
        project=acc.project,
        workspace=acc.workspace,
        states=_check_array_cap(acc.states, "state"),
        exclude_states=_check_array_cap(acc.exclude_states, "-state"),
        stages=_check_array_cap(acc.stages, "stage"),
        priorities=_check_array_cap(acc.priorities, "priority"),
        assignees=_check_array_cap(acc.assignees, "assignee"),
        labels=_check_array_cap(acc.labels, "label"),
        cycles=_check_array_cap(acc.cycles, "cycle"),
        modules=_check_array_cap(acc.modules, "module"),
        gate_status=acc.gate_status,
        parent=acc.parent,
        include_closed=acc.include_closed,
        blocked=acc.blocked,
        include_fixtures=acc.include_fixtures,
        mode=acc.mode,
        mode_explicit=acc.mode_explicit,
        is_help=is_help,
    )


def _format_dsl_atom(value: str) -> str:
    """Quote a qualifier atom if it contains whitespace, quotes, colons, or commas."""
    needs_quotes = any(c.isspace() or c in ('"', "'", ":", ",") for c in value)
    if not needs_quotes:
        return value
    escaped = value.replace("\\", "\\\\").replace('"', '\\"')
    return f'"{escaped}"'


def _validate_enum_arg(
    val: object,
    valid: tuple[str, ...],
    field: str,
    err_msg: str,
) -> None:
    if val is not None and (not isinstance(val, str) or val not in valid):
        raise KbMcpError(
            McpErrorCode.VALIDATION_FAILED,
            err_msg,
            field=field,
            valid_options=list(valid),
        )


def _validate_legacy_scalar_fields(args: dict[str, Any]) -> None:  # noqa: C901
    """Validate legacy scalar, enum, boolean, and paging arguments strictly."""
    limit = args.get("limit")
    if limit is not None and (
        not isinstance(limit, int) or isinstance(limit, bool) or limit < 1 or limit > MAX_LIMIT
    ):
        msg = f"limit must be an integer between 1 and {MAX_LIMIT}"
        raise KbMcpError(McpErrorCode.VALIDATION_FAILED, msg, field="limit")

    cursor = args.get("cursor")
    if cursor is not None:
        if not isinstance(cursor, str):
            msg = "cursor must be a string"
            raise KbMcpError(McpErrorCode.VALIDATION_FAILED, msg, field="cursor")
        _assert_no_control_chars(cursor, field="cursor")
        if len(cursor) > MAX_CURSOR_LEN:
            msg = f"cursor length ({len(cursor)}) exceeds maximum of {MAX_CURSOR_LEN}"
            raise KbMcpError(McpErrorCode.VALIDATION_FAILED, msg, field="cursor")

    query = args.get("query")
    if query is not None:
        if not isinstance(query, str):
            msg = "query must be a string"
            raise KbMcpError(McpErrorCode.VALIDATION_FAILED, msg, field="query")
        if len(query) > MAX_QUERY_LEN:
            msg = f"query length ({len(query)}) exceeds maximum of {MAX_QUERY_LEN}"
            raise KbMcpError(McpErrorCode.VALIDATION_FAILED, msg, field="query")
        _assert_no_query_control_chars(query, field="query")

    _validate_enum_arg(
        args.get("lod"),
        _VALID_LODS,
        "lod",
        f"Invalid lod '{args.get('lod')}'. Expected 'low', 'summary', or 'standard'",
    )
    _validate_enum_arg(
        args.get("mode"),
        _VALID_MODES,
        "mode",
        f"Invalid mode '{args.get('mode')}'. Expected 'lexical' or 'hybrid'",
    )
    _validate_enum_arg(
        args.get("gate_status"),
        _VALID_GATES,
        "gate_status",
        f"Invalid gate_status '{args.get('gate_status')}'. "
        "Expected 'pending', 'approved', or 'rejected'",
    )

    for bool_field in ("blocked", "include_closed", "include_fixtures"):
        val = args.get(bool_field)
        if val is not None and not isinstance(val, bool):
            msg = f"{bool_field} must be a boolean"
            raise KbMcpError(McpErrorCode.VALIDATION_FAILED, msg, field=bool_field)

    for str_field in ("project", "project_slug", "workspace", "cycle"):
        s_val = args.get(str_field)
        if s_val is not None:
            if not isinstance(s_val, str):
                msg = f"{str_field} must be a string"
                raise KbMcpError(McpErrorCode.VALIDATION_FAILED, msg, field=str_field)
            _assert_no_control_chars(s_val, field=str_field)


def _validate_legacy_collections(args: dict[str, Any]) -> None:  # noqa: C901, PLR0912
    """Validate legacy array and state_groups arguments strictly."""
    for arr_field in ("states", "assignees", "modules", "labels", "priorities"):
        val = args.get(arr_field)
        if val is None:
            continue
        if not isinstance(val, list):
            msg = f"{arr_field} must be an array of strings"
            raise KbMcpError(McpErrorCode.VALIDATION_FAILED, msg, field=arr_field)
        if len(val) > MAX_ARRAY_ITEMS:
            msg = f"{arr_field} exceeds maximum of {MAX_ARRAY_ITEMS} items"
            raise KbMcpError(McpErrorCode.VALIDATION_FAILED, msg, field=arr_field)
        for item in val:
            if not isinstance(item, str):
                msg = f"All items in {arr_field} must be strings"
                raise KbMcpError(McpErrorCode.VALIDATION_FAILED, msg, field=arr_field)
            _assert_no_control_chars(item, field=arr_field)
            if arr_field == "priorities" and item.strip().lower() not in _VALID_PRIORITIES:
                msg = f"Invalid priority '{item}'"
                raise KbMcpError(
                    McpErrorCode.VALIDATION_FAILED,
                    msg,
                    field="priorities",
                    valid_options=list(_VALID_PRIORITIES),
                )

    pri = args.get("priority")
    if pri is not None:
        if not isinstance(pri, str):
            msg = f"Invalid priority '{pri}'"
            raise KbMcpError(
                McpErrorCode.VALIDATION_FAILED,
                msg,
                field="priority",
                valid_options=list(_VALID_PRIORITIES),
            )
        _assert_no_control_chars(pri, field="priority")
        if pri.strip().lower() not in _VALID_PRIORITIES:
            msg = f"Invalid priority '{pri}'"
            raise KbMcpError(
                McpErrorCode.VALIDATION_FAILED,
                msg,
                field="priority",
                valid_options=list(_VALID_PRIORITIES),
            )

    sg = args.get("state_groups")
    if sg is None:
        return
    if isinstance(sg, str):
        if sg != "open":
            msg = f"Invalid state_groups '{sg}'. Expected 'open' or an array of stage names"
            raise KbMcpError(
                McpErrorCode.VALIDATION_FAILED,
                msg,
                field="state_groups",
                valid_options=list(_VALID_STAGES),
            )
        return
    if not isinstance(sg, list):
        msg = "state_groups must be 'open' or an array of stage names"
        raise KbMcpError(McpErrorCode.VALIDATION_FAILED, msg, field="state_groups")
    if len(sg) > MAX_STATE_GROUPS:
        msg = f"state_groups exceeds maximum of {MAX_STATE_GROUPS} items"
        raise KbMcpError(McpErrorCode.VALIDATION_FAILED, msg, field="state_groups")
    for item in sg:
        if not isinstance(item, str) or item not in _VALID_STAGE_GROUPS:
            msg = (
                f"Invalid state_groups item '{item}'. Expected one of: "
                "started, unstarted, backlog, completed, cancelled"
            )
            raise KbMcpError(
                McpErrorCode.VALIDATION_FAILED,
                msg,
                field="state_groups",
                valid_options=list(_VALID_STAGE_GROUPS),
            )


def _append_project_and_workspace_tokens(args: dict[str, Any], tokens: list[str]) -> None:
    raw_proj = args.get("project")
    raw_proj_slug = args.get("project_slug")
    if (
        raw_proj is not None
        and raw_proj_slug is not None
        and raw_proj.strip() != raw_proj_slug.strip()
    ):
        msg = "Conflicting values provided for 'project' and 'project_slug'"
        raise KbMcpError(McpErrorCode.VALIDATION_FAILED, msg, field="project_slug")
    eff_proj = (raw_proj if raw_proj is not None else raw_proj_slug) or ""
    eff_proj = eff_proj.strip()
    eff_ws = (args.get("workspace") or "").strip()

    if eff_proj.lower() == "help":
        tokens.append("help")
    elif eff_proj and eff_ws:
        if "/" in eff_proj:
            parts = eff_proj.split("/")
            if len(parts) != 2 or not parts[0].strip() or not parts[1].strip():  # noqa: PLR2004
                msg = f"Invalid project reference '{eff_proj}'. Expected 'KEY' or 'workspace/KEY'"
                raise KbMcpError(McpErrorCode.VALIDATION_FAILED, msg, field="project")
            if parts[0].strip() != eff_ws:
                msg = f"Conflicting workspace '{eff_ws}' and project '{eff_proj}'"
                raise KbMcpError(McpErrorCode.VALIDATION_FAILED, msg, field="workspace")
            combined = f"{parts[0].strip()}/{parts[1].strip()}"
        else:
            combined = f"{eff_ws}/{eff_proj}"
        tokens.append(f"project:{_format_dsl_atom(combined)}")
    elif eff_proj:
        tokens.append(f"project:{_format_dsl_atom(eff_proj)}")
    elif eff_ws:
        tokens.append(f"workspace:{_format_dsl_atom(eff_ws)}")


def _append_flag_and_enum_tokens(args: dict[str, Any], tokens: list[str]) -> None:
    cycle_val = args.get("cycle")
    if isinstance(cycle_val, str) and cycle_val.strip():
        tokens.append(f"cycle:{_format_dsl_atom(cycle_val.strip())}")

    for flag_key, true_tok, false_tok in (
        ("blocked", "is:blocked", "is:unblocked"),
        ("include_closed", "is:closed", "is:open"),
    ):
        flag_val = args.get(flag_key)
        if flag_val is True:
            tokens.append(true_tok)
        elif flag_val is False:
            tokens.append(false_tok)

    if args.get("include_fixtures") is True:
        tokens.append("is:fixture")

    gate = args.get("gate_status")
    if isinstance(gate, str) and gate:
        tokens.append(f"gate:{gate}")

    mode = args.get("mode")
    if isinstance(mode, str) and mode != "lexical":
        tokens.append(f"mode:{mode}")


def _build_legacy_dsl_tokens(args: dict[str, Any]) -> list[str]:
    """Translate validated legacy search_tickets keys into canonical DSL tokens."""
    tokens: list[str] = []
    _append_project_and_workspace_tokens(args, tokens)

    for arg_key, prefix in (
        ("states", "state"),
        ("assignees", "assignee"),
        ("labels", "label"),
        ("modules", "module"),
    ):
        vals = [v.strip() for v in (args.get(arg_key) or []) if v.strip()]
        if vals:
            tokens.append(f"{prefix}:{','.join(_format_dsl_atom(v) for v in vals)}")

    sg = args.get("state_groups")
    if isinstance(sg, str) and sg == "open":
        tokens.append("stage:open")
    elif isinstance(sg, list) and sg:
        tokens.append(f"stage:{','.join(sg)}")

    pri_vals: list[str] = []
    if args.get("priority"):
        pri_vals.append(str(args["priority"]).strip().lower())
    for p in args.get("priorities") or []:
        p_norm = p.strip().lower()
        if p_norm and p_norm not in pri_vals:
            pri_vals.append(p_norm)
    if pri_vals:
        tokens.append(f"priority:{','.join(pri_vals)}")

    _append_flag_and_enum_tokens(args, tokens)
    return tokens


def _combine_query_and_tokens(base_query: str | None, legacy_tokens: list[str]) -> str | None:
    if base_query is not None and legacy_tokens:
        if base_query.strip().lower() == "help" and legacy_tokens == ["help"]:
            return "help"
        return f"{base_query.strip()} {' '.join(legacy_tokens)}".strip()
    if legacy_tokens:
        return " ".join(legacy_tokens)
    return base_query


def normalize_search_tickets_args(raw_args: dict[str, Any]) -> dict[str, Any]:
    """Validate and translate legacy search_tickets args into canonical 3-param DSL form."""
    args_obj: object = raw_args
    if not isinstance(args_obj, dict):
        msg = "Arguments must be an object"
        raise KbMcpError(McpErrorCode.VALIDATION_FAILED, msg)

    for key in raw_args:
        if key not in _ALLOWED_INPUT_KEYS:
            msg = f"Unknown parameter '{key}' for tool 'search_tickets'"
            raise KbMcpError(
                McpErrorCode.VALIDATION_FAILED,
                msg,
                field=key,
                valid_options=sorted(_CANONICAL_KEYS),
            )

    assert_no_surrogates(raw_args, field="query")
    _validate_legacy_scalar_fields(raw_args)
    _validate_legacy_collections(raw_args)

    legacy_tokens = _build_legacy_dsl_tokens(raw_args)
    combined_query = _combine_query_and_tokens(raw_args.get("query"), legacy_tokens)
    if combined_query is not None:
        parse_search_query_dsl(combined_query)

    normalized: dict[str, Any] = {}
    if combined_query is not None:
        normalized["query"] = combined_query
    if raw_args.get("limit") is not None:
        normalized["limit"] = raw_args["limit"]
    if raw_args.get("cursor") is not None:
        normalized["cursor"] = raw_args["cursor"]
    return normalized
