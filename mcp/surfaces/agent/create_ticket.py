# Copyright 2026 Kanban Platform Contributors
# Apache-2.0 License. See LICENSE for details.
"""Implementation of the create_ticket MCP tool (KB-P4-05, KB-MCP-AX-05)."""

from __future__ import annotations

from typing import Any, Final

from mcp.context import get_current_mcp_context
from mcp.errors import KbMcpError, McpErrorCode
from mcp.help import build_help
from mcp.internal_client import encode_path_segment
from mcp.protocol import format_cli_example
from mcp.registry import Surface
from mcp.surfaces.agent._common import (
    ForwardedArgsDict,
    apply_alias,
    merge_forwarded_args,
    validate_text_field,
)

__all__ = [
    "CREATE_TICKET_SCHEMA",
    "_validate_node_scalars",
    "_validate_tree_node",
    "create_ticket",
    "pre_validate_create_ticket",
]

_MAX_NODES_PER_CALL: Final[int] = 50
_MAX_CHILDREN_PER_NODE: Final[int] = 49
_MAX_DEPTH: Final[int] = 6
_MAX_SUMMARY_LEN: Final[int] = 500
_MAX_DESCRIPTION_BYTES: Final[int] = 1048576

_FORWARDED_NODE_KEYS: Final[tuple[str, ...]] = (
    "modules",
    "start_date",
    "due_date",
)

_CREATE_TICKET_CLI_EXAMPLE: Final[str] = format_cli_example(
    Surface.AGENT, "create_ticket", {"project": "KAN", "summary": "<summary>"}
)

CREATE_TICKET_SCHEMA: Final[dict[str, Any]] = {
    "type": "object",
    "$defs": {
        "child": {
            "type": "object",
            "properties": {
                "summary": {
                    "type": "string",
                    "minLength": 1,
                    "maxLength": _MAX_SUMMARY_LEN,
                },
                "description": {"type": "string"},
                "state": {"type": "string"},
                "priority": {"type": "string"},
                "assignees": {"type": "array", "items": {"type": "string"}},
                "labels": {"type": "array", "items": {"type": "string"}},
                "cycle": {"type": "string"},
                "children": {
                    "type": "array",
                    "maxItems": _MAX_CHILDREN_PER_NODE,
                    "items": {"$ref": "#/$defs/child"},
                },
            },
            "required": ["summary"],
            "additionalProperties": False,
        },
    },
    "properties": {
        "project": {"type": "string"},
        "summary": {"type": "string", "minLength": 1, "maxLength": _MAX_SUMMARY_LEN},
        "description": {"type": "string"},
        "state": {"type": "string"},
        "priority": {"type": "string"},
        "assignees": {"type": "array", "items": {"type": "string"}},
        "labels": {"type": "array", "items": {"type": "string"}},
        "cycle": {"type": "string"},
        "parent": {"type": "string"},
        "children": {
            "type": "array",
            "maxItems": _MAX_CHILDREN_PER_NODE,
            "items": {"$ref": "#/$defs/child"},
        },
    },
    "required": ["project", "summary"],
    "additionalProperties": False,
}

_ALLOWED_ROOT_KEYS: Final[frozenset[str]] = frozenset(
    set(CREATE_TICKET_SCHEMA["properties"].keys()) | set(_FORWARDED_NODE_KEYS)
)
_ALLOWED_CHILD_KEYS: Final[frozenset[str]] = frozenset(
    set(CREATE_TICKET_SCHEMA["$defs"]["child"]["properties"].keys()) | set(_FORWARDED_NODE_KEYS)
)


def _normalize_node_tree(node: dict[str, Any], *, depth: int = 1) -> dict[str, Any]:
    """Recursively normalize legacy node aliases and forward pruned fields."""
    if isinstance(node, ForwardedArgsDict):
        return node
    if depth > _MAX_DEPTH + 2:
        return node

    data = dict(node)
    forwarded: dict[str, Any] = {}
    for key in _FORWARDED_NODE_KEYS:
        if key in data:
            forwarded[key] = data.pop(key)

    apply_alias(data, "description_markdown", "description")
    apply_alias(data, "title", "summary")
    apply_alias(data, "state_name", "state", strip_compare=True)

    raw_children = data.get("children")
    if isinstance(raw_children, list):
        data["children"] = [
            _normalize_node_tree(c, depth=depth + 1) if isinstance(c, dict) else c
            for c in raw_children
        ]

    if forwarded:
        return ForwardedArgsDict(data, forwarded)
    return data


def pre_validate_create_ticket(arguments: dict[str, Any]) -> dict[str, Any]:
    """Normalize root and nested child aliases and hide pruned schema keys."""
    return _normalize_node_tree(arguments, depth=1)


def _merge_tree_node(node: dict[str, Any]) -> dict[str, Any]:
    """Recursively merge ForwardedArgsDict nodes for validation and serialization."""
    merged = merge_forwarded_args(node)
    raw_children = merged.get("children")
    if isinstance(raw_children, list):
        merged["children"] = [
            _merge_tree_node(c) if isinstance(c, dict) else c for c in raw_children
        ]
    return merged


def _to_upstream_node(node: dict[str, Any]) -> dict[str, Any]:
    """Convert canonical MCP tree node into upstream IssueTreeNode JSON payload."""
    out = dict(node)
    if "description" in out:
        desc_val = out.pop("description")
        if desc_val is not None:
            out["description_markdown"] = desc_val
    raw_children = out.get("children")
    if isinstance(raw_children, list):
        out["children"] = [_to_upstream_node(c) if isinstance(c, dict) else c for c in raw_children]
    return out


def _count_tree_nodes(node: dict[str, Any]) -> int:
    """Count total issues in the tree structure."""
    children = node.get("children", [])
    if not isinstance(children, list):
        return 1
    return 1 + sum(_count_tree_nodes(c) for c in children if isinstance(c, dict))


def _compute_tree_height(node: dict[str, Any]) -> int:
    """Compute maximum height of the tree structure."""
    children = node.get("children", [])
    if not isinstance(children, list) or not children:
        return 1
    child_heights = [_compute_tree_height(c) for c in children if isinstance(c, dict)]
    return 1 + max(child_heights) if child_heights else 1


def _validate_node_scalars(node: dict[str, Any]) -> None:
    """Validate summary, description, and date scalar properties."""
    if "summary" not in node:
        raise KbMcpError(McpErrorCode.VALIDATION_FAILED, "Missing required parameter 'summary'")

    summary = node["summary"]
    if not isinstance(summary, str) or not summary.strip():
        raise KbMcpError(McpErrorCode.VALIDATION_FAILED, "summary must be a non-empty string")
    if len(summary.strip()) > _MAX_SUMMARY_LEN:
        msg = f"summary length ({len(summary.strip())}) exceeds maximum of {_MAX_SUMMARY_LEN}"
        raise KbMcpError(McpErrorCode.VALIDATION_FAILED, msg)
    validate_text_field(
        summary,
        field_name="summary",
        max_bytes=_MAX_SUMMARY_LEN * 4,
        allow_empty=False,
        check_secrets=True,
    )

    desc = node.get("description")
    if desc is None and "description_markdown" in node:
        desc = node["description_markdown"]
    if desc is not None:
        validate_text_field(
            desc,
            field_name="description",
            max_bytes=_MAX_DESCRIPTION_BYTES,
            allow_empty=True,
            check_secrets=True,
        )

    start_date = node.get("start_date")
    due_date = node.get("due_date")
    if start_date is not None and due_date is not None and str(due_date) < str(start_date):
        raise KbMcpError(
            McpErrorCode.VALIDATION_FAILED, "due_date cannot be earlier than start_date"
        )


def _validate_child_key(k: str, allowed_keys: frozenset[str]) -> None:
    """Validate invalid child keys and raise self-correcting progressive disclosure error."""
    if k == "project":
        raise KbMcpError(
            McpErrorCode.VALIDATION_FAILED,
            "Parameter 'project' is only allowed on the root ticket",
            hint=(
                "Omit 'project' inside children[]; "
                "child issues automatically inherit the root project."
            ),
            cli_example=_CREATE_TICKET_CLI_EXAMPLE,
        )
    if k == "parent":
        raise KbMcpError(
            McpErrorCode.VALIDATION_FAILED,
            "Parameter 'parent' is only allowed on the root ticket",
            hint=(
                "Omit 'parent' inside children[]; "
                "each child's parent is its enclosing node in children[]."
            ),
            cli_example=_CREATE_TICKET_CLI_EXAMPLE,
        )
    raise KbMcpError(
        McpErrorCode.VALIDATION_FAILED,
        f"Unknown parameter '{k}'",
        hint=f"Allowed parameters: {', '.join(sorted(allowed_keys))}",
    )


def _validate_children(children: object, depth: int) -> None:
    """Validate children list bounds and recursively validate each child node."""
    if not isinstance(children, list):
        raise KbMcpError(McpErrorCode.VALIDATION_FAILED, "children must be an array")
    if len(children) > _MAX_CHILDREN_PER_NODE:
        msg = f"children cannot exceed {_MAX_CHILDREN_PER_NODE} items per node"
        raise KbMcpError(McpErrorCode.VALIDATION_FAILED, msg)
    if children and depth >= _MAX_DEPTH:
        msg = f"Tree depth ({depth + 1}) exceeds maximum hierarchy depth of {_MAX_DEPTH}"
        raise KbMcpError(McpErrorCode.VALIDATION_FAILED, msg)
    for child in children:
        if not isinstance(child, dict):
            raise KbMcpError(McpErrorCode.VALIDATION_FAILED, "child nodes must be JSON objects")
        _validate_tree_node(child, is_root=False, depth=depth + 1)


def _validate_tree_node(node: dict[str, Any], *, is_root: bool, depth: int = 1) -> None:
    """Recursively validate tree nodes against structural and bounds constraints."""
    if depth > _MAX_DEPTH:
        msg = f"Tree depth ({depth}) exceeds maximum hierarchy depth of {_MAX_DEPTH}"
        raise KbMcpError(McpErrorCode.VALIDATION_FAILED, msg)

    norm = _merge_tree_node(_normalize_node_tree(node, depth=depth))
    allowed_keys = _ALLOWED_ROOT_KEYS if is_root else _ALLOWED_CHILD_KEYS
    for k in norm:
        if k not in allowed_keys:
            if not is_root:
                _validate_child_key(k, allowed_keys)
            raise KbMcpError(
                McpErrorCode.VALIDATION_FAILED,
                f"Unknown parameter '{k}'",
                hint=f"Allowed parameters: {', '.join(sorted(allowed_keys))}",
            )

    _validate_node_scalars(norm)

    children = norm.get("children")
    if children is not None:
        _validate_children(children, depth)


async def create_ticket(arguments: dict[str, Any]) -> dict[str, Any]:
    """Execute create_ticket MCP tool to create a ticket or parent-child tree."""
    ctx = get_current_mcp_context()
    if ctx is None or ctx.client is None:
        msg = "MCP request context unavailable"
        raise KbMcpError(McpErrorCode.INTERNAL, msg)

    args = _merge_tree_node(pre_validate_create_ticket(arguments))
    project_arg = args.get("project")
    summary_arg = args.get("summary")
    if project_arg == "help" or summary_arg == "help":
        target_project: str | None = None
        if (
            summary_arg == "help"
            and isinstance(project_arg, str)
            and project_arg.strip()
            and project_arg.strip() != "help"
        ):
            target_project = project_arg.strip()
        return await build_help(
            "create_ticket",
            project=target_project,
            client=ctx.client,
            subject_token=ctx.subject_token,
            mcp_session_id=ctx.session_id,
        )

    if "project" not in args:
        raise KbMcpError(McpErrorCode.VALIDATION_FAILED, "Missing required parameter 'project'")

    if not isinstance(project_arg, str) or not project_arg.strip():
        raise KbMcpError(McpErrorCode.VALIDATION_FAILED, "project must be a non-empty string")

    _validate_tree_node(args, is_root=True)

    total_nodes = _count_tree_nodes(args)
    if total_nodes > _MAX_NODES_PER_CALL:
        msg = f"Total nodes per call ({total_nodes}) exceeds maximum of {_MAX_NODES_PER_CALL}"
        raise KbMcpError(McpErrorCode.VALIDATION_FAILED, msg)

    tree_height = _compute_tree_height(args)
    if tree_height > _MAX_DEPTH:
        msg = f"Tree depth ({tree_height}) exceeds maximum hierarchy depth of {_MAX_DEPTH}"
        raise KbMcpError(McpErrorCode.VALIDATION_FAILED, msg)

    project = project_arg.strip()
    encoded_project = encode_path_segment(project, field_name="project")
    payload = _to_upstream_node(args)
    payload.pop("project", None)

    res = await ctx.client.request(
        "POST",
        f"/api/v1/projects/{encoded_project}/issue-trees",
        json_data=payload,
        subject_token=ctx.subject_token,
        mcp_session_id=ctx.session_id,
    )

    if not isinstance(res, dict):
        msg = "Unexpected response from issue tree creation"
        raise KbMcpError(McpErrorCode.UPSTREAM_ERROR, msg)

    root_raw = res.get("root", {})
    children_raw = res.get("children", [])
    root_key = str(root_raw.get("key", ""))
    child_keys = [
        str(c["key"])
        for c in (children_raw if isinstance(children_raw, list) else [])
        if isinstance(c, dict) and c.get("key")
    ]

    if child_keys:
        return {
            "key": root_key,
            "children": child_keys,
        }
    return {"key": root_key}
