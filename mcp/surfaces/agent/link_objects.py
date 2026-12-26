# Copyright 2026 Kanban Platform Contributors
# Apache-2.0 License. See LICENSE for details.
"""Implementation of the link_objects MCP tool (S11.2, S12.1, KB-P4-07, KB-MCP-AX-05)."""

from __future__ import annotations

from typing import Any, Final

from mcp.context import get_current_mcp_context
from mcp.errors import KbMcpError, McpErrorCode
from mcp.help import build_help
from mcp.internal_client import encode_path_segment
from mcp.resolver import EntityResolver

__all__ = [
    "ALLOWED_LINK_TYPES",
    "LINK_OBJECTS_SCHEMA",
    "_validate_link_objects_arguments",
    "link_objects",
    "pre_validate_link_objects",
]

_MAX_REF_LEN: Final[int] = 200

ALLOWED_LINK_TYPES: Final[frozenset[str]] = frozenset(
    {"BLOCKS", "BLOCKED_BY", "RELATES_TO", "DUPLICATES", "DUPLICATED_BY", "VERIFIED_BY_DOC"}
)

LINK_OBJECTS_SCHEMA: Final[dict[str, Any]] = {
    "type": "object",
    "properties": {
        "source": {"type": "string"},
        "target": {"type": "string"},
        "link_type": {
            "type": "string",
            "enum": [
                "blocks",
                "blocked_by",
                "relates_to",
                "duplicates",
                "duplicated_by",
                "verified_by_doc",
            ],
        },
        "action": {
            "type": "string",
            "enum": ["add", "remove"],
            "default": "add",
        },
    },
    "required": ["source", "target", "link_type"],
    "additionalProperties": False,
}

_ALLOWED_KEYS: Final[frozenset[str]] = frozenset(LINK_OBJECTS_SCHEMA["properties"].keys())


def pre_validate_link_objects(arguments: dict[str, Any]) -> dict[str, Any]:
    """Normalize link_type case to match the lowercase enum before schema validation."""
    raw_type = arguments.get("link_type")
    if isinstance(raw_type, str):
        lowered = raw_type.strip().lower()
        if lowered != raw_type:
            return {**arguments, "link_type": lowered}
    return arguments


def _validate_link_objects_arguments(arguments: dict[str, Any]) -> None:  # noqa: C901, PLR0912
    """Strictly validate link_objects arguments against schema constraints."""
    if arguments.get("source") == "help" or arguments.get("action") == "help":
        return

    for key in arguments:
        if key not in _ALLOWED_KEYS:
            msg = f"Unknown parameter '{key}'"
            raise KbMcpError(McpErrorCode.VALIDATION_FAILED, msg)

    if "source" not in arguments:
        msg = "source is required"
        raise KbMcpError(McpErrorCode.VALIDATION_FAILED, msg)

    source = arguments["source"]
    if not isinstance(source, str) or not source.strip():
        msg = "source must be a non-empty string"
        raise KbMcpError(McpErrorCode.VALIDATION_FAILED, msg)
    if len(source) > _MAX_REF_LEN:
        msg = f"source length ({len(source)}) exceeds maximum of {_MAX_REF_LEN}"
        raise KbMcpError(McpErrorCode.VALIDATION_FAILED, msg)

    if "target" not in arguments:
        msg = "target is required"
        raise KbMcpError(McpErrorCode.VALIDATION_FAILED, msg)

    target = arguments["target"]
    if not isinstance(target, str) or not target.strip():
        msg = "target must be a non-empty string"
        raise KbMcpError(McpErrorCode.VALIDATION_FAILED, msg)
    if len(target) > _MAX_REF_LEN:
        msg = f"target length ({len(target)}) exceeds maximum of {_MAX_REF_LEN}"
        raise KbMcpError(McpErrorCode.VALIDATION_FAILED, msg)

    if source.strip().lower() == target.strip().lower():
        msg = "Self-linking is not allowed"
        raise KbMcpError(McpErrorCode.VALIDATION_FAILED, msg)

    if "link_type" not in arguments:
        msg = "link_type is required"
        raise KbMcpError(McpErrorCode.VALIDATION_FAILED, msg)

    link_type = str(arguments["link_type"]).strip().upper()
    if link_type not in ALLOWED_LINK_TYPES:
        msg = f"Unsupported link_type: {arguments['link_type']}"
        raise KbMcpError(McpErrorCode.VALIDATION_FAILED, msg)

    action = arguments.get("action", "add")
    if action not in ("add", "remove"):
        msg = f"Unsupported action: {action}"
        raise KbMcpError(McpErrorCode.VALIDATION_FAILED, msg)


async def _resolve_key(resolver: EntityResolver, ref: str) -> tuple[str, str]:
    """Resolve reference to (id_or_ref, canonical_key)."""
    for kind in ("issue", "doc"):
        try:
            resolved = await resolver.resolve(kind, ref)
        except KbMcpError:
            continue
        else:
            return (resolved.id, resolved.key)
    return (ref, ref)


def _find_matching_link_id(
    links_res: dict[str, Any],
    *,
    link_type: str,
    target_id: str,
    target_key: str,
    target: str,
) -> str | None:
    """Find matching outbound or inbound link ID for removal."""
    for direction, node_key in (("outbound", "target"), ("inbound", "source")):
        entries = links_res.get(direction, [])
        if not isinstance(entries, list):
            continue
        for link in entries:
            if not isinstance(link, dict):
                continue
            if str(link.get("link_type", "")).upper() != link_type.upper():
                continue
            peer = link.get(node_key)
            if isinstance(peer, dict):
                p_id = str(peer.get("id", ""))
                p_key = str(peer.get("key", ""))
                if p_id in (target_id, target) or p_key.lower() in (
                    target_key.lower(),
                    target.lower(),
                ):
                    return str(link.get("id"))
    return None


async def link_objects(arguments: dict[str, Any]) -> dict[str, Any]:
    """Execute link_objects MCP tool to create or delete typed links."""
    ctx = get_current_mcp_context()
    if ctx is None or ctx.client is None:
        msg = "MCP request context or API client is unavailable"
        raise KbMcpError(McpErrorCode.INTERNAL, msg)

    if (
        arguments.get("identifier") == "help"
        or arguments.get("action") == "help"
        or arguments.get("source") == "help"
    ):
        return await build_help(
            "link_objects",
            client=ctx.client,
            subject_token=ctx.subject_token,
            mcp_session_id=ctx.session_id,
        )

    args = pre_validate_link_objects(arguments)
    _validate_link_objects_arguments(args)

    source = str(args["source"]).strip()
    target = str(args["target"]).strip()
    link_type = str(args["link_type"]).strip().lower()
    action = str(args.get("action", "add")).strip()

    resolver = EntityResolver(
        ctx.client,
        subject_token=ctx.subject_token,
        mcp_session_id=ctx.session_id,
    )

    source_id, source_key = await _resolve_key(resolver, source)
    target_id, target_key = await _resolve_key(resolver, target)
    encoded_source_id = encode_path_segment(source_id, field_name="source", allow_slash=False)

    if source_id == target_id or source_key.lower() == target_key.lower():
        msg = "An object cannot be linked to itself"
        raise KbMcpError(McpErrorCode.VALIDATION_FAILED, msg)

    if action == "add":
        payload = {"target": target_id, "link_type": link_type.upper()}
        res = await ctx.client.request(
            "POST",
            f"/api/v1/objects/{encoded_source_id}/links",
            json_data=payload,
            subject_token=ctx.subject_token,
            mcp_session_id=ctx.session_id,
            headers={"X-KB-MCP-Tool": "link_objects"},
        )
        resolved_target_key = (
            res["target"].get("key") or target_key
            if isinstance(res, dict) and isinstance(res.get("target"), dict)
            else target_key
        )
        return {"linked": f"{source_key} {link_type} {resolved_target_key}"}

    links_res = await ctx.client.request(
        "GET",
        f"/api/v1/objects/{encoded_source_id}/links",
        subject_token=ctx.subject_token,
        mcp_session_id=ctx.session_id,
    )
    if not isinstance(links_res, dict):
        msg = f"Failed to retrieve links for object '{source}'"
        raise KbMcpError(McpErrorCode.UPSTREAM_ERROR, msg)

    target_link_id = _find_matching_link_id(
        links_res,
        link_type=link_type,
        target_id=target_id,
        target_key=target_key,
        target=target,
    )
    if target_link_id is None:
        msg = f"No link of type '{link_type}' found between '{source_key}' and '{target_key}'"
        raise KbMcpError(
            McpErrorCode.NOT_FOUND,
            msg,
            field="link_type",
            fix_hint=f"Verify existing links on ticket '{source_key}' before unlinking.",
            cli_example=f'kanban-cli-agent read_ticket --identifier="{source_key}"',
        )

    encoded_link_id = encode_path_segment(target_link_id, field_name="link_id", allow_slash=False)
    await ctx.client.request(
        "DELETE",
        f"/api/v1/links/{encoded_link_id}",
        subject_token=ctx.subject_token,
        mcp_session_id=ctx.session_id,
        headers={"X-KB-MCP-Tool": "link_objects"},
    )
    return {"unlinked": f"{source_key} {link_type} {target_key}"}
