# Copyright 2026 Kanban Platform Contributors
# Apache-2.0 License. See LICENSE for details.
"""Implementation of the add_comment MCP tool (S11.2, KB-P4-07, KB-MCP-AX-05)."""

from __future__ import annotations

from typing import Any, Final

from mcp.context import get_current_mcp_context
from mcp.errors import KbMcpError, McpErrorCode
from mcp.help import build_help
from mcp.internal_client import encode_path_segment
from mcp.surfaces.agent._common import (
    ForwardedArgsDict,
    apply_alias,
    merge_forwarded_args,
    validate_text_field,
)

__all__ = [
    "ADD_COMMENT_SCHEMA",
    "_validate_add_comment_arguments",
    "add_comment",
    "pre_validate_add_comment",
]

_MAX_IDENTIFIER_LEN: Final[int] = 200
_MAX_BODY_BYTES: Final[int] = 65536

_FORWARDED_LEGACY_KEYS: Final[tuple[str, ...]] = (
    "reply_to",
    "ack_mentions",
)

ADD_COMMENT_SCHEMA: Final[dict[str, Any]] = {
    "type": "object",
    "properties": {
        "identifier": {"type": "string"},
        "body": {"type": "string"},
    },
    "required": ["identifier", "body"],
    "additionalProperties": False,
}

_ALLOWED_KEYS: Final[frozenset[str]] = frozenset(
    set(ADD_COMMENT_SCHEMA["properties"].keys()) | set(_FORWARDED_LEGACY_KEYS)
)


def pre_validate_add_comment(arguments: dict[str, Any]) -> dict[str, Any]:
    """Normalize body_markdown -> body and forward reply_to/ack_mentions."""
    if isinstance(arguments, ForwardedArgsDict):
        return arguments

    data = dict(arguments)
    forwarded: dict[str, Any] = {}
    for key in _FORWARDED_LEGACY_KEYS:
        if key in data:
            forwarded[key] = data.pop(key)

    apply_alias(data, "body_markdown", "body")

    if forwarded:
        return ForwardedArgsDict(data, forwarded)
    return data


def _validate_add_comment_arguments(arguments: dict[str, Any]) -> None:
    """Strictly validate add_comment arguments against schema constraints."""
    if arguments.get("identifier") == "help" or arguments.get("action") == "help":
        return

    norm = merge_forwarded_args(pre_validate_add_comment(arguments))
    for key in norm:
        if key not in _ALLOWED_KEYS:
            msg = f"Unknown parameter '{key}'"
            raise KbMcpError(McpErrorCode.VALIDATION_FAILED, msg)

    if "identifier" not in norm:
        msg = "identifier is required"
        raise KbMcpError(McpErrorCode.VALIDATION_FAILED, msg)

    identifier = norm["identifier"]
    if not isinstance(identifier, str) or not identifier.strip():
        msg = "identifier must be a non-empty string"
        raise KbMcpError(McpErrorCode.VALIDATION_FAILED, msg)
    if len(identifier) > _MAX_IDENTIFIER_LEN:
        msg = f"identifier length ({len(identifier)}) exceeds maximum of {_MAX_IDENTIFIER_LEN}"
        raise KbMcpError(McpErrorCode.VALIDATION_FAILED, msg)

    if "body" not in norm:
        msg = "body is required"
        raise KbMcpError(McpErrorCode.VALIDATION_FAILED, msg)

    validate_text_field(
        norm["body"],
        field_name="body",
        max_bytes=_MAX_BODY_BYTES,
        allow_empty=False,
        check_secrets=True,
    )

    reply_to = norm.get("reply_to")
    if reply_to is not None and (not isinstance(reply_to, str) or not reply_to.strip()):
        msg = "reply_to must be a non-empty string"
        raise KbMcpError(McpErrorCode.VALIDATION_FAILED, msg)

    ack_mentions = norm.get("ack_mentions")
    if ack_mentions is not None and not isinstance(ack_mentions, bool):
        msg = "ack_mentions must be a boolean"
        raise KbMcpError(McpErrorCode.VALIDATION_FAILED, msg)


async def add_comment(arguments: dict[str, Any]) -> dict[str, Any]:
    """Execute add_comment MCP tool to post Markdown comment with slim receipt."""
    ctx = get_current_mcp_context()
    if ctx is None or ctx.client is None:
        msg = "MCP request context or API client is unavailable"
        raise KbMcpError(McpErrorCode.INTERNAL, msg)

    if arguments.get("identifier") == "help" or arguments.get("action") == "help":
        return await build_help(
            "add_comment",
            client=ctx.client,
            subject_token=ctx.subject_token,
            mcp_session_id=ctx.session_id,
        )

    args = merge_forwarded_args(pre_validate_add_comment(arguments))
    _validate_add_comment_arguments(args)

    identifier = encode_path_segment(args["identifier"], field_name="identifier")
    body_markdown = str(args["body"])
    reply_to = args.get("reply_to")
    ack_mentions = bool(args.get("ack_mentions", False))

    payload: dict[str, Any] = {
        "body_markdown": body_markdown,
    }
    if reply_to:
        payload["parent_comment_id"] = str(reply_to).strip()

    try:
        res = await ctx.client.request(
            "POST",
            f"/api/v1/issues/{identifier}/comments",
            json_data=payload,
            subject_token=ctx.subject_token,
            mcp_session_id=ctx.session_id,
            headers={"X-KB-MCP-Tool": "add_comment"},
        )
    except KbMcpError as exc:
        if exc.code == McpErrorCode.MENTION_ACCESS_WARNING:
            unauth = (exc.extra or {}).get("unauthorized_mentions", [])
            if ack_mentions and unauth:
                ack_pids = [
                    u["principal_id"] for u in unauth if isinstance(u, dict) and "principal_id" in u
                ]
                payload["acknowledge_mentions"] = ack_pids
                res = await ctx.client.request(
                    "POST",
                    f"/api/v1/issues/{identifier}/comments",
                    json_data=payload,
                    subject_token=ctx.subject_token,
                    mcp_session_id=ctx.session_id,
                    headers={"X-KB-MCP-Tool": "add_comment"},
                )
            else:
                handles = [
                    str(u.get("handle")) for u in unauth if isinstance(u, dict) and u.get("handle")
                ]
                handles_str = (
                    ", ".join(f"@{h.lstrip('@')}" for h in handles) if handles else "unknown"
                )
                msg = f"Mentioned users lack access to issue: {handles_str}."
                raise KbMcpError(
                    McpErrorCode.MENTION_ACCESS_WARNING,
                    msg,
                    hint="Pass ack_mentions=true to post without granting access.",
                    extra={"unauthorized_mentions": unauth},
                ) from exc
        else:
            raise

    if not isinstance(res, dict):
        msg = "Unexpected response from comment creation"
        raise KbMcpError(McpErrorCode.UPSTREAM_ERROR, msg)

    comment_id = str(res.get("id", ""))
    short_id = comment_id.replace("-", "")[:8]
    permalink = str(res.get("permalink", ""))
    if "/issues/" in permalink:
        issue_key = permalink.rsplit("/issues/", maxsplit=1)[-1].split("#", maxsplit=1)[0]
    else:
        issue_key = identifier

    return {
        "comment": f"{issue_key}#c-{short_id}",
    }
