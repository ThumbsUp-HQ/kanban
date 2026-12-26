# Copyright 2026 Kanban Platform Contributors
# Apache-2.0 License. See LICENSE for details.
"""Implementation of the read_ticket MCP tool (S11.2, S3.4, KB-P4-04)."""

from __future__ import annotations

import asyncio
import re
from typing import TYPE_CHECKING, Any, Final

from kanban.security.scrubber import scrub_text
from mcp.context import get_current_mcp_context
from mcp.errors import KbMcpError, McpErrorCode
from mcp.help import build_help
from mcp.internal_client import encode_path_segment
from mcp.lod import Lod, parse_lod, project_issue, short_etag

if TYPE_CHECKING:
    from collections.abc import Sequence

    from mcp.context import McpRequestContext

__all__ = [
    "READ_TICKET_SCHEMA",
    "format_compact_comments",
    "normalize_read_ticket_args",
    "read_ticket",
]

_MAX_IDENTIFIER_LEN: Final[int] = 200
_COMMENTS_PAGE_LIMIT: Final[int] = 100
_MAX_COMMENT_PAGES: Final[int] = 25
_LINK_SUMMARY_THRESHOLD: Final[int] = 4
_COMMENT_AT_LEN: Final[int] = 16
_STANDARD_COMMENT_WINDOW_MAX: Final[int] = 5
_STANDARD_COMMENT_MAX_CHARS: Final[int] = 3000
_STANDARD_COMMENT_TRUNC_SUFFIX: Final[str] = "... [truncated; pass lod='full']"

READ_TICKET_SCHEMA: Final[dict[str, Any]] = {
    "type": "object",
    "properties": {
        "identifier": {
            "type": "string",
            "description": "Issue ref",
        },
        "lod": {
            "type": "string",
            "enum": ["summary", "standard", "full"],
            "default": "standard",
            "description": "LOD tier",
        },
    },
    "required": ["identifier"],
    "additionalProperties": False,
}

_ALLOWED_KEYS: Final[frozenset[str]] = frozenset(READ_TICKET_SCHEMA["properties"].keys())


def _norm_identifier_value(val: object) -> object:
    return val.strip() if isinstance(val, str) else val


def normalize_read_ticket_args(arguments: dict[str, Any]) -> dict[str, Any]:
    """Normalize legacy read_ticket aliases (ticket_id/ticket, lod='low', legacy keys)."""
    args = dict(arguments)

    present_ids: list[tuple[str, object]] = [
        (k, args[k])
        for k in ("identifier", "ticket_id", "ticket")
        if k in args and args[k] is not None
    ]
    if len(present_ids) > 1:
        first_val = _norm_identifier_value(present_ids[0][1])
        for other_key, other_val in present_ids[1:]:
            if _norm_identifier_value(other_val) != first_val:
                msg = f"Conflicting values provided for 'identifier' and '{other_key}'"
                raise KbMcpError(McpErrorCode.VALIDATION_FAILED, msg)

    if ("identifier" not in args or args["identifier"] is None) and present_ids:
        args["identifier"] = present_ids[0][1]

    args.pop("ticket_id", None)
    args.pop("ticket", None)
    args.pop("workspace", None)
    args.pop("comments_limit", None)

    lod_val = args.get("lod")
    if isinstance(lod_val, str) and lod_val.strip().lower() == "low":
        args["lod"] = "summary"

    return args


def _validate_read_arguments(arguments: dict[str, Any]) -> None:
    """Strictly validate read_ticket arguments against schema constraints."""
    for key in arguments:
        if key not in _ALLOWED_KEYS:
            msg = f"Unknown parameter '{key}'"
            raise KbMcpError(McpErrorCode.VALIDATION_FAILED, msg)

    if "identifier" not in arguments:
        msg = "Missing required parameter 'identifier'"
        raise KbMcpError(McpErrorCode.VALIDATION_FAILED, msg)

    identifier = arguments["identifier"]
    if not isinstance(identifier, str) or not identifier.strip():
        msg = "identifier must be a non-empty string"
        raise KbMcpError(McpErrorCode.VALIDATION_FAILED, msg)
    if len(identifier) > _MAX_IDENTIFIER_LEN:
        msg = f"identifier length ({len(identifier)}) exceeds maximum of {_MAX_IDENTIFIER_LEN}"
        raise KbMcpError(McpErrorCode.VALIDATION_FAILED, msg)

    lod = arguments.get("lod")
    if lod is not None and lod not in ("summary", "standard", "full"):
        msg = f"Invalid lod '{lod}'. Expected 'summary', 'standard', or 'full'"
        raise KbMcpError(McpErrorCode.VALIDATION_FAILED, msg)


_UUID_RE: Final[re.Pattern[str]] = re.compile(
    r"^[0-9a-fA-F]{8}-[0-9a-fA-F]{4}-[0-9a-fA-F]{4}-[0-9a-fA-F]{4}-[0-9a-fA-F]{12}$"
)


def _format_canonical_handle(raw: str) -> str:
    """Format a handle string as canonical single-'@' @handle, never @@handle or @<uuid>."""
    cleaned = raw.strip()
    if not cleaned:
        return ""
    stripped = cleaned.lstrip("@")
    if not stripped:
        return ""
    if _UUID_RE.match(stripped):
        return stripped.lower()
    if "@" in stripped:
        local = stripped.split("@", 1)[0].lower().replace(" ", "")
        if local and not _UUID_RE.match(local):
            return f"@{local}"
        return ""
    return f"@{stripped}"


def _extract_principal_name(principal: dict[str, Any]) -> str | None:
    """Extract canonical @handle from a principal dictionary."""
    h = principal.get("handle")
    if h:
        formatted = _format_canonical_handle(str(h))
        if formatted and not _UUID_RE.match(formatted):
            return formatted
    if principal.get("display_name"):
        compact = str(principal["display_name"]).strip().lower().replace(" ", "").lstrip("@")
        if compact and not _UUID_RE.match(compact) and "@" not in compact:
            return f"@{compact}"
    if principal.get("id"):
        return str(principal["id"])
    return None


def _extract_assignee_name(item: object) -> str | None:
    """Extract display handle or string representation for an assignee entry."""
    if isinstance(item, str):
        return item
    if not isinstance(item, dict):
        return None
    if item.get("kind") == "free_text" and item.get("free_text"):
        return str(item["free_text"])
    principal = item.get("principal")
    if isinstance(principal, dict):
        return _extract_principal_name(principal)
    if item.get("handle"):
        return _format_canonical_handle(str(item["handle"]))
    return None


def _format_assignees(raw_assignees: Sequence[object]) -> list[str]:
    """Format assignee models into human handles or names."""
    results: list[str] = []
    for item in raw_assignees:
        name = _extract_assignee_name(item)
        if name:
            results.append(name)
    return results


def _format_parent(raw_parent: object) -> object:
    """Format parent reference with privacy masking for restricted parents."""
    if raw_parent is None:
        return None
    if isinstance(raw_parent, dict):
        if raw_parent.get("restricted") is True:
            return {"restricted": True, "label": "🔒 Restricted Parent Issue"}
        return raw_parent.get("key") or raw_parent.get("summary")
    return raw_parent


def _compact_link_endpoint(endpoint: object, *, include_summary: bool = True) -> object:
    if not isinstance(endpoint, dict):
        return endpoint
    if endpoint.get("restricted"):
        return {"restricted": True, "label": endpoint.get("label", "🔒 Restricted Object")}
    compact: dict[str, Any] = {}
    if "key" in endpoint:
        compact["key"] = endpoint["key"]
    if include_summary and endpoint.get("summary"):
        compact["summary"] = endpoint["summary"]
    return compact or endpoint


def _project_compact_link_entries(
    raw_links: list[object],
    endpoint_key: str,
    *,
    include_summary: bool = True,
) -> list[dict[str, Any]]:
    """Project compact link entries for outbound or inbound lists."""
    compact_entries: list[dict[str, Any]] = []
    for item in raw_links:
        if not isinstance(item, dict):
            continue
        entry: dict[str, Any] = {"link_type": item.get("link_type")}
        if endpoint_key in item:
            entry[endpoint_key] = _compact_link_endpoint(
                item[endpoint_key], include_summary=include_summary
            )
        compact_entries.append(entry)
    return compact_entries


def _project_links_payload(links_res: dict[str, Any]) -> dict[str, Any] | None:
    """Project compact outbound/inbound links payload, returning None when empty."""
    raw_outbound = links_res.get("outbound")
    raw_inbound = links_res.get("inbound")
    outbound_list = raw_outbound if isinstance(raw_outbound, list) else []
    inbound_list = raw_inbound if isinstance(raw_inbound, list) else []

    total_links = len(outbound_list) + len(inbound_list)
    if total_links == 0:
        return None
    include_summary = total_links <= _LINK_SUMMARY_THRESHOLD

    projected: dict[str, Any] = {}
    if outbound_list:
        compact_out = _project_compact_link_entries(
            outbound_list, "target", include_summary=include_summary
        )
        if compact_out:
            projected["outbound"] = compact_out

    if inbound_list:
        compact_in = _project_compact_link_entries(
            inbound_list, "source", include_summary=include_summary
        )
        if compact_in:
            projected["inbound"] = compact_in

    if links_res.get("truncated") is True:
        projected["truncated"] = True

    return projected or None


async def _load_links(issue_key: str, ctx: McpRequestContext) -> dict[str, Any] | None:
    """Load object links for an issue, returning None when empty or on failure."""
    if ctx.client is None:
        return None
    try:
        encoded_key = encode_path_segment(issue_key, field_name="identifier")
        links_res = await ctx.client.request(
            "GET",
            f"/api/v1/objects/{encoded_key}/links",
            subject_token=ctx.subject_token,
            mcp_session_id=ctx.session_id,
        )
        if not isinstance(links_res, dict):
            return None
    except KbMcpError as exc:
        if exc.code == McpErrorCode.VALIDATION_FAILED:
            raise
        return None
    except StopAsyncIteration:
        return None

    return _project_links_payload(links_res)


def _format_comment_author(author: object) -> str:
    """Format comment author as canonical single-'@' @handle (never @@handle or @<uuid>)."""
    if isinstance(author, dict):
        h = author.get("handle")
        if h:
            formatted = _format_canonical_handle(str(h))
            if formatted and not _UUID_RE.match(formatted):
                return formatted
        name = author.get("display_name") or author.get("name")
        if name:
            compact = str(name).strip().lower().replace(" ", "").lstrip("@")
            if compact and not _UUID_RE.match(compact) and "@" not in compact:
                return f"@{compact}"
        uid = author.get("id")
        if uid:
            return _format_canonical_handle(str(uid))
        return ""
    s = str(author or "").strip()
    return _format_canonical_handle(s)


def _format_comment_at(raw_ts: object) -> str:
    """Format comment ISO timestamp as 'YYYY-MM-DD HH:MM'."""
    if not isinstance(raw_ts, str):
        return ""
    cleaned = raw_ts.strip()
    if len(cleaned) >= _COMMENT_AT_LEN and "T" in cleaned:
        return cleaned[:_COMMENT_AT_LEN].replace("T", " ")
    return cleaned[:_COMMENT_AT_LEN]


def _flatten_comment_items(raw_items: list[dict[str, Any]]) -> list[dict[str, Any]]:
    """Flatten top-level comments and their nested replies in chronological order."""
    flat: list[dict[str, Any]] = []
    for item in raw_items:
        flat.append(item)
        replies = item.get("replies")
        if isinstance(replies, list):
            flat.extend(reply for reply in replies if isinstance(reply, dict))
    return flat


def _build_compact_comment_entry(
    idx: int,
    item: dict[str, Any],
    id_to_ref: dict[str, str],
) -> dict[str, Any]:
    ref = f"#c{idx}"
    raw_id = item.get("id")
    if raw_id is not None:
        id_to_ref[str(raw_id)] = ref

    if "author" in item:
        author = _format_comment_author(item["author"])
    elif "author_id" in item:
        author = _format_comment_author(item["author_id"])
    else:
        author = ""

    raw_body = item.get("body_markdown")
    if raw_body is None and item.get("deleted") is True:
        body = "[deleted]"
    elif isinstance(raw_body, str):
        body = scrub_text(raw_body)
    else:
        body = ""

    entry: dict[str, Any] = {
        "ref": ref,
        "author": author,
        "at": _format_comment_at(item.get("created_at")),
        "body": body,
    }
    parent_cid = item.get("parent_comment_id")
    if parent_cid is not None:
        parent_ref = id_to_ref.get(str(parent_cid))
        if parent_ref:
            entry["reply_to"] = parent_ref
    return entry


def format_compact_comments(
    raw_items: list[dict[str, Any]],
    tier: Lod,
) -> list[dict[str, Any]]:
    """Format chronological comments as #c1..#cN, pinning #c1 + latest 4 at standard LOD."""
    flat_items = _flatten_comment_items(raw_items)
    if not flat_items:
        return []

    id_to_ref: dict[str, str] = {}
    entries = [
        _build_compact_comment_entry(idx, item, id_to_ref)
        for idx, item in enumerate(flat_items, start=1)
    ]

    if tier == Lod.FULL:
        return entries

    total = len(entries)
    if total <= _STANDARD_COMMENT_WINDOW_MAX:
        window: list[dict[str, Any]] = list(entries)
    else:
        omitted_count = total - _STANDARD_COMMENT_WINDOW_MAX
        window = [
            entries[0],
            {"omitted": f"+{omitted_count} middle comments; pass lod='full' for all"},
            *entries[-4:],
        ]

    # Cap older comment bodies in standard window at 3,000 chars; keep latest (-1) untruncated.
    for i in range(len(window) - 1):
        item = window[i]
        if "omitted" in item:
            continue
        body_str = item.get("body", "")
        if isinstance(body_str, str) and len(body_str) > _STANDARD_COMMENT_MAX_CHARS:
            window[i] = {
                **item,
                "body": body_str[:_STANDARD_COMMENT_MAX_CHARS] + _STANDARD_COMMENT_TRUNC_SUFFIX,
            }

    return window


async def _load_comments(issue_key: str, ctx: McpRequestContext) -> list[dict[str, Any]]:
    """Paginate chronological comments so #c1 and the true tail are always available."""
    if ctx.client is None:
        return []
    encoded_key = encode_path_segment(issue_key, field_name="identifier")
    all_items: list[dict[str, Any]] = []
    cursor: str | None = None
    seen_cursors: set[str] = set()

    for _ in range(_MAX_COMMENT_PAGES):
        params: dict[str, Any] = {"limit": _COMMENTS_PAGE_LIMIT}
        if cursor is not None:
            params["cursor"] = cursor
        try:
            comm_res = await ctx.client.request(
                "GET",
                f"/api/v1/issues/{encoded_key}/comments",
                params=params,
                subject_token=ctx.subject_token,
                mcp_session_id=ctx.session_id,
            )
        except KbMcpError as exc:
            if exc.code == McpErrorCode.VALIDATION_FAILED:
                raise
            return all_items
        except StopAsyncIteration:
            return all_items

        if not isinstance(comm_res, dict):
            break
        raw_items = comm_res.get("items", [])
        if isinstance(raw_items, list):
            all_items.extend(it for it in raw_items if isinstance(it, dict))

        next_cursor = comm_res.get("next_cursor")
        if not isinstance(next_cursor, str) or not next_cursor or next_cursor in seen_cursors:
            break
        seen_cursors.add(next_cursor)
        cursor = next_cursor

    return all_items


async def _load_workpad_markdown(issue_key: str, ctx: McpRequestContext) -> str | None:
    """Load and scrub plain-text agent workpad markdown, returning None if empty or missing."""
    if ctx.client is None:
        return None
    try:
        encoded_key = encode_path_segment(issue_key, field_name="identifier")
        res = await ctx.client.request(
            "GET",
            f"/api/v1/issues/{encoded_key}/workpad",
            subject_token=ctx.subject_token,
            mcp_session_id=ctx.session_id,
        )
    except KbMcpError as exc:
        if exc.code == McpErrorCode.VALIDATION_FAILED:
            raise
        return None
    except StopAsyncIteration:
        return None
    if not isinstance(res, dict) or res.get("id") is None:
        return None
    body = res.get("body_markdown")
    if not isinstance(body, str) or not body.strip():
        return None
    return scrub_text(body)


async def _load_cycle_name(cycle_id: object, ctx: McpRequestContext) -> str | None:
    """Hydrate cycle name from cycle_id UUID; return None on failure or missing."""
    if not cycle_id or ctx.client is None:
        return None
    try:
        encoded_cid = encode_path_segment(str(cycle_id), field_name="cycle_id")
        res = await ctx.client.request(
            "GET",
            f"/api/v1/cycles/{encoded_cid}",
            subject_token=ctx.subject_token,
            mcp_session_id=ctx.session_id,
        )
    except KbMcpError as exc:
        if exc.code == McpErrorCode.VALIDATION_FAILED:
            raise
        return None
    except StopAsyncIteration:
        return None
    if isinstance(res, dict):
        name = res.get("name")
        if isinstance(name, str) and name.strip():
            return name.strip()
    return None


async def _load_single_module_name(module_id: object, ctx: McpRequestContext) -> str | None:
    """Hydrate a single module name from module_id UUID."""
    if not module_id or ctx.client is None:
        return None
    try:
        encoded_mid = encode_path_segment(str(module_id), field_name="module_id")
        res = await ctx.client.request(
            "GET",
            f"/api/v1/modules/{encoded_mid}",
            subject_token=ctx.subject_token,
            mcp_session_id=ctx.session_id,
        )
    except KbMcpError as exc:
        if exc.code == McpErrorCode.VALIDATION_FAILED:
            raise
        return None
    except StopAsyncIteration:
        return None
    if isinstance(res, dict):
        name = res.get("name")
        if isinstance(name, str) and name.strip():
            return name.strip()
    return None


async def _load_module_names(module_ids: object, ctx: McpRequestContext) -> list[str] | None:
    """Hydrate module names concurrently from module_ids UUIDs."""
    if not isinstance(module_ids, list) or not module_ids or ctx.client is None:
        return None
    names = await asyncio.gather(*(_load_single_module_name(mid, ctx) for mid in module_ids))
    filtered = [n for n in names if n]
    return filtered or None


def _extract_labels(raw_labels: object) -> list[str]:
    if not isinstance(raw_labels, list):
        return []
    res: list[str] = []
    for lbl in raw_labels:
        if isinstance(lbl, dict):
            val = lbl.get("name")
            if val is not None:
                res.append(str(val))
        elif lbl is not None:
            res.append(str(lbl))
    return res


def _format_children(raw_children: object) -> list[dict[str, Any]] | None:
    if not isinstance(raw_children, list) or not raw_children:
        return None
    formatted: list[dict[str, Any]] = []
    for c in raw_children:
        if not isinstance(c, dict):
            continue
        if c.get("restricted") is True:
            formatted.append(
                {
                    "restricted": True,
                    "label": str(c.get("label") or "🔒 Restricted Child Issue"),
                }
            )
            continue
        state_val = c.get("state")
        state_str = (
            str(state_val.get("name", "")) if isinstance(state_val, dict) else str(state_val or "")
        )
        formatted.append(
            {
                "key": str(c.get("key") or c.get("issue_key") or ""),
                "summary": str(c.get("summary", "")),
                "state": state_str,
            }
        )
    return formatted or None


async def _fetch_issue_data(
    ctx: McpRequestContext,
    identifier: str,
    req_params: dict[str, Any],
    safe_identifier: str,
) -> dict[str, Any]:
    if ctx.client is None:
        msg = "MCP request context client unavailable"
        raise KbMcpError(McpErrorCode.INTERNAL, msg)
    encoded_identifier = encode_path_segment(identifier, field_name="identifier")
    try:
        issue_data = await ctx.client.request(
            "GET",
            f"/api/v1/issues/{encoded_identifier}",
            params=req_params or None,
            subject_token=ctx.subject_token,
            mcp_session_id=ctx.session_id,
        )
    except KbMcpError as err:
        if err.code == McpErrorCode.NOT_FOUND:
            fix_hint = (
                err.fix_hint
                if err.fix_hint
                and err.fix_hint
                != "Verify identifier or use search tool to discover valid entities."
                else (
                    f"Ticket '{identifier}' was not found or you do not have access. "
                    "Search accessible tickets first."
                )
            )
            cli_example = (
                err.cli_example
                if err.cli_example
                and err.cli_example != 'kanban-cli-agent search_tickets --query=""'
                else f'kanban-cli-agent search_tickets --query="{safe_identifier}"'
            )
            raise KbMcpError(
                McpErrorCode.NOT_FOUND,
                message="ticket not found",
                field="identifier",
                fix_hint=fix_hint,
                cli_example=cli_example,
                closest_match=err.closest_match,
            ) from None
        raise

    if not isinstance(issue_data, dict):
        raise KbMcpError(
            McpErrorCode.NOT_FOUND,
            message=f"ticket not found: {identifier}",
            field="identifier",
            fix_hint=(
                f"Ticket '{identifier}' was not found or you do not have access. "
                "Search accessible tickets first."
            ),
            cli_example=f'kanban-cli-agent search_tickets --query="{safe_identifier}"',
        )
    return issue_data


async def read_ticket(arguments: dict[str, Any]) -> dict[str, Any]:
    """Execute read_ticket tool loading issue details, links, workpad, and comments."""
    arguments = normalize_read_ticket_args(arguments)
    _validate_read_arguments(arguments)

    identifier = arguments["identifier"].strip()
    lod = arguments.get("lod", "standard")
    tier = parse_lod(lod)

    ctx = get_current_mcp_context()
    if ctx is None or ctx.client is None:
        msg = "MCP request context unavailable"
        raise KbMcpError(McpErrorCode.INTERNAL, msg)

    if identifier == "help":
        return await build_help(
            "read_ticket",
            client=ctx.client,
            subject_token=ctx.subject_token,
            mcp_session_id=ctx.session_id,
        )

    safe_identifier = identifier.replace('"', '\\"')
    issue_data = await _fetch_issue_data(ctx, identifier, {}, safe_identifier)

    issue_key = str(issue_data.get("key", identifier))
    state_val = issue_data.get("state")
    state_str = (
        str(state_val.get("name", "")) if isinstance(state_val, dict) else str(state_val or "")
    )
    pri_val = issue_data.get("priority")
    pri_str = str(pri_val.get("slug", "")) if isinstance(pri_val, dict) else str(pri_val or "")

    links: dict[str, Any] | None = None
    workpad: str | None = None
    comments: list[dict[str, Any]] | None = None
    cycle_name: object = issue_data.get("cycle")
    module_names: object = issue_data.get("modules")

    if tier in (Lod.STANDARD, Lod.FULL):

        async def _noop_none() -> None:
            return None

        cycle_coro = (
            _load_cycle_name(issue_data.get("cycle_id"), ctx)
            if not cycle_name and issue_data.get("cycle_id")
            else _noop_none()
        )
        modules_coro = (
            _load_module_names(issue_data.get("module_ids"), ctx)
            if not module_names and issue_data.get("module_ids")
            else _noop_none()
        )
        links, workpad, raw_comments, loaded_cycle, loaded_modules = await asyncio.gather(
            _load_links(issue_key, ctx),
            _load_workpad_markdown(issue_key, ctx),
            _load_comments(issue_key, ctx),
            cycle_coro,
            modules_coro,
        )
        if not cycle_name and loaded_cycle:
            cycle_name = loaded_cycle
        if not module_names and loaded_modules:
            module_names = loaded_modules
        compact_comments = format_compact_comments(raw_comments, tier)
        comments = compact_comments or None

    labels_list = _extract_labels(issue_data.get("labels"))
    etag_raw = issue_data.get("etag") or issue_data.get("description_sha256") or ""
    etag = short_etag(str(etag_raw))
    children_list = _format_children(issue_data.get("children"))
    gate_val = issue_data.get("gate") or issue_data.get("pending_gate")

    normalized_issue: dict[str, Any] = {
        "key": issue_key,
        "summary": issue_data.get("summary", ""),
        "state": state_str,
        "priority": pri_str,
        "assignees": _format_assignees(issue_data.get("assignees", [])),
        "description_markdown": (
            scrub_text(issue_data.get("description_markdown", ""))
            if isinstance(issue_data.get("description_markdown"), str)
            else ""
        ),
        "labels": labels_list,
        "cycle": cycle_name,
        "modules": module_names,
        "parent": _format_parent(issue_data.get("parent")),
        "start_date": issue_data.get("start_date"),
        "due_date": issue_data.get("due_date"),
        "links": links,
        "etag": etag,
        "comments": comments,
        "workpad": workpad,
        "gate": gate_val,
        "custom_fields": issue_data.get("custom_fields"),
        "latest_gate_verdict": issue_data.get("latest_gate_verdict"),
    }
    if children_list is not None:
        normalized_issue["children"] = children_list

    return project_issue(normalized_issue, tier)
