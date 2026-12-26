# Copyright 2026 Kanban Platform Contributors
# Apache-2.0 License. See LICENSE for details.
"""Implementation of the read_ticket MCP tool (S11.2, S3.4, KB-P4-04)."""

from __future__ import annotations

import re
from typing import TYPE_CHECKING, Any, Final

from kanban.security.scrubber import scrub_text
from mcp.context import get_current_mcp_context
from mcp.errors import KbMcpError, McpErrorCode
from mcp.help import build_help
from mcp.internal_client import encode_path_segment
from mcp.lod import Lod, _compact_access_manifest, extract_issue_sequence, parse_lod, project_issue

if TYPE_CHECKING:
    from collections.abc import Sequence

    from mcp.context import McpRequestContext

__all__ = [
    "READ_TICKET_SCHEMA",
    "read_ticket",
]

_MAX_COMMENTS_LIMIT: Final[int] = 50
_MAX_IDENTIFIER_LEN: Final[int] = 200

READ_TICKET_SCHEMA: Final[dict[str, Any]] = {
    "type": "object",
    "properties": {
        "identifier": {
            "type": "string",
            "description": "Issue ref",
        },
        "workspace": {
            "type": "string",
            "description": "Workspace",
        },
        "lod": {
            "type": "string",
            "enum": ["low", "summary", "standard", "full"],
            "default": "standard",
            "description": "LOD tier",
        },
        "comments_limit": {
            "type": "integer",
            "minimum": 0,
            "maximum": 50,
            "default": 20,
            "description": "Max comments",
        },
    },
    "required": ["identifier"],
    "additionalProperties": False,
}

_ALLOWED_KEYS: Final[frozenset[str]] = frozenset(READ_TICKET_SCHEMA["properties"].keys())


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
    if lod is not None and lod not in ("low", "summary", "standard", "full"):
        msg = f"Invalid lod '{lod}'. Expected 'low', 'summary', 'standard', or 'full'"
        raise KbMcpError(McpErrorCode.VALIDATION_FAILED, msg)

    comments_limit = arguments.get("comments_limit")
    if comments_limit is not None and (
        not isinstance(comments_limit, int)
        or isinstance(comments_limit, bool)
        or comments_limit < 0
        or comments_limit > _MAX_COMMENTS_LIMIT
    ):
        msg = f"comments_limit must be an integer between 0 and {_MAX_COMMENTS_LIMIT}"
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


def _compact_link_endpoint(endpoint: object) -> object:
    if not isinstance(endpoint, dict):
        return endpoint
    if endpoint.get("restricted"):
        return {"restricted": True, "label": endpoint.get("label", "🔒 Restricted Object")}
    compact: dict[str, Any] = {}
    if "key" in endpoint:
        compact["key"] = endpoint["key"]
    if endpoint.get("summary"):
        compact["summary"] = endpoint["summary"]
    return compact or endpoint


def _project_compact_link_entries(
    raw_links: list[object],
    endpoint_key: str,
) -> list[dict[str, Any]]:
    """Project compact link entries for outbound or inbound lists."""
    compact_entries: list[dict[str, Any]] = []
    for item in raw_links:
        if not isinstance(item, dict):
            continue
        entry: dict[str, Any] = {"link_type": item.get("link_type")}
        if endpoint_key in item:
            entry[endpoint_key] = _compact_link_endpoint(item[endpoint_key])
        compact_entries.append(entry)
    return compact_entries


def _project_links_payload(links_res: dict[str, Any]) -> dict[str, Any] | None:
    """Project compact outbound/inbound links payload, returning None when empty."""
    raw_outbound = links_res.get("outbound")
    raw_inbound = links_res.get("inbound")
    outbound_list = raw_outbound if isinstance(raw_outbound, list) else []
    inbound_list = raw_inbound if isinstance(raw_inbound, list) else []

    if not outbound_list and not inbound_list:
        return None

    projected: dict[str, Any] = {}
    if outbound_list:
        compact_out = _project_compact_link_entries(outbound_list, "target")
        if compact_out:
            projected["outbound"] = compact_out

    if inbound_list:
        compact_in = _project_compact_link_entries(inbound_list, "source")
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


def _compact_single_comment(item: dict[str, Any]) -> dict[str, Any]:
    """Compact a single comment entry, omitting author_id, issue_id, body_sha256."""
    entry: dict[str, Any] = {}
    if "id" in item:
        entry["id"] = item["id"]
    if "author" in item:
        entry["author"] = _format_comment_author(item["author"])
    elif "author_id" in item:
        entry["author"] = _format_comment_author(item["author_id"])
    if "body_markdown" in item:
        bm = item["body_markdown"]
        entry["body_markdown"] = scrub_text(bm) if isinstance(bm, str) else bm
    if "created_at" in item:
        entry["created_at"] = item["created_at"]
    if "permalink" in item:
        entry["permalink"] = item["permalink"]
    return entry


async def _load_comments(
    issue_key: str, comments_limit: int, ctx: McpRequestContext
) -> list[dict[str, Any]]:
    """Load comments for an issue up to limit, compacting author handle and omitting UUIDs."""
    if comments_limit <= 0 or ctx.client is None:
        return []
    try:
        encoded_key = encode_path_segment(issue_key, field_name="identifier")
        comm_res = await ctx.client.request(
            "GET",
            f"/api/v1/issues/{encoded_key}/comments",
            params={"limit": comments_limit},
            subject_token=ctx.subject_token,
            mcp_session_id=ctx.session_id,
        )
    except KbMcpError as exc:
        if exc.code == McpErrorCode.VALIDATION_FAILED:
            raise
        return []

    if not isinstance(comm_res, dict):
        return []
    raw_items = comm_res.get("items", [])
    if not isinstance(raw_items, list):
        return []
    return [_compact_single_comment(it) for it in raw_items if isinstance(it, dict)]


def _format_activity_actor(actor: object) -> str:
    """Format activity actor as @handle or agent slug."""
    if isinstance(actor, dict):
        h = (
            actor.get("handle")
            or actor.get("agent_slug")
            or actor.get("slug")
            or actor.get("name")
            or ""
        )
        s = str(h).strip()
        return s if s.startswith("@") else (f"@{s}" if actor.get("type") == "USER" else s)
    s = str(actor or "").strip()
    return s if s.startswith("@") else f"@{s}"


def _compact_single_activity(item: dict[str, Any]) -> dict[str, Any]:
    """Compact a single activity entry, omitting state IDs, sha256, and comments."""
    act_entry: dict[str, Any] = {}
    if "event_type" in item:
        act_entry["event_type"] = item["event_type"]
    if "actor" in item:
        act_entry["actor"] = _format_activity_actor(item["actor"])
    if "created_at" in item:
        act_entry["created_at"] = item["created_at"]
    if "payload" in item and isinstance(item["payload"], dict):
        raw_payload = dict(item["payload"])
        raw_payload.pop("from_state_id", None)
        raw_payload.pop("to_state_id", None)
        raw_payload.pop("body_sha256", None)
        raw_payload.pop("comment", None)
        raw_payload.pop("body_markdown", None)
        if raw_payload:
            act_entry["payload"] = raw_payload
    return act_entry


async def _load_activity(issue_key: str, ctx: McpRequestContext) -> list[dict[str, Any]]:
    """Load activity history for an issue, compacting actor and omitting internal IDs."""
    if ctx.client is None:
        return []
    try:
        encoded_key = encode_path_segment(issue_key, field_name="identifier")
        act_res = await ctx.client.request(
            "GET",
            f"/api/v1/issues/{encoded_key}/activity",
            params={"limit": 50},
            subject_token=ctx.subject_token,
            mcp_session_id=ctx.session_id,
        )
    except KbMcpError as exc:
        if exc.code == McpErrorCode.VALIDATION_FAILED:
            raise
        return []

    if not isinstance(act_res, dict):
        return []
    raw_items = act_res.get("items", [])
    if not isinstance(raw_items, list):
        return []
    return [_compact_single_activity(it) for it in raw_items if isinstance(it, dict)]


async def _load_workpad(issue_key: str, ctx: McpRequestContext) -> dict[str, Any] | None:
    """Load agent workpad slot for issue, returning None if empty or not found."""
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
    if not isinstance(res, dict):
        return None
    return res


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
    if not isinstance(raw_children, list):
        return None
    return [
        {
            "key": str(c.get("key", "")),
            "issue_key": str(c.get("issue_key") or c.get("key", "")),
            "sequence_number": extract_issue_sequence(c, str(c.get("key", ""))),
            "summary": str(c.get("summary", "")),
            **({"parent": str(c["parent"])} if "parent" in c else {}),
        }
        for c in raw_children
        if isinstance(c, dict)
    ]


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
    """Execute read_ticket tool loading issue details, links, comments, and activity."""
    _validate_read_arguments(arguments)

    identifier = arguments["identifier"].strip()
    lod = arguments.get("lod", "standard")
    tier = parse_lod(lod)
    comments_limit = arguments.get("comments_limit", 20)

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

    req_params: dict[str, Any] = {}
    if arguments.get("workspace"):
        req_params["workspace"] = arguments["workspace"]

    safe_identifier = identifier.replace('"', '\\"')
    issue_data = await _fetch_issue_data(ctx, identifier, req_params, safe_identifier)

    issue_key = str(issue_data.get("key", identifier))
    seq_num = extract_issue_sequence(issue_data, issue_key)
    state_val = issue_data.get("state")
    state_str = (
        str(state_val.get("name", "")) if isinstance(state_val, dict) else str(state_val or "")
    )
    stage_str = (
        str(state_val.get("state_group") or state_val.get("group") or "")
        if isinstance(state_val, dict)
        else str(issue_data.get("stage") or "")
    ) or None

    pri_val = issue_data.get("priority")
    pri_str = str(pri_val.get("slug", "")) if isinstance(pri_val, dict) else str(pri_val or "")

    links: dict[str, Any] | None = None
    if tier in (Lod.STANDARD, Lod.FULL):
        links = await _load_links(issue_key, ctx)

    comments: list[Any] | None = None
    activity: list[Any] | None = None
    workpad: dict[str, Any] | None = None
    if tier == Lod.FULL:
        comments = await _load_comments(issue_key, comments_limit, ctx)
        activity = await _load_activity(issue_key, ctx)
        workpad = await _load_workpad(issue_key, ctx)

    labels_list = _extract_labels(issue_data.get("labels"))

    etag_raw = issue_data.get("etag") or issue_data.get("description_sha256") or ""
    etag = str(etag_raw).strip('"')

    access_val = issue_data.get("access")
    access_manifest_raw = issue_data.get("access_manifest")
    if not access_val and isinstance(access_manifest_raw, dict):
        access_val = access_manifest_raw.get("pill_label")

    compact_manifest = _compact_access_manifest(access_manifest_raw)
    children_list = _format_children(issue_data.get("children"))

    normalized_issue: dict[str, Any] = {
        "key": issue_key,
        "issue_key": issue_key,
        "sequence_number": seq_num,
        "workspace": issue_data.get("workspace"),
        "summary": issue_data.get("summary", ""),
        "state": state_str,
        "stage": stage_str,
        "priority": pri_str,
        "assignees": _format_assignees(issue_data.get("assignees", [])),
        "description_markdown": (
            scrub_text(issue_data.get("description_markdown", ""))
            if isinstance(issue_data.get("description_markdown"), str)
            else ""
        ),
        "labels": labels_list,
        "cycle": issue_data.get("cycle_id"),
        "modules": issue_data.get("module_ids"),
        "parent": _format_parent(issue_data.get("parent")),
        "start_date": issue_data.get("start_date"),
        "due_date": issue_data.get("due_date"),
        "links": links,
        "etag": etag,
        "access": access_val,
        "access_manifest": compact_manifest,
        "comments": comments,
        "activity": activity,
        "provenance": issue_data.get("provenance"),
        "workpad": workpad,
    }
    if children_list is not None:
        normalized_issue["children"] = children_list

    return project_issue(normalized_issue, tier)
