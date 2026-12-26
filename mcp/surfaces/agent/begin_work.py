# Copyright 2026 Kanban Platform Contributors
# Apache-2.0 License. See LICENSE for details.
"""Implementation of the begin_work MCP tool (S11.2, KB-P4-06, KB-MCP-AX-05)."""

from __future__ import annotations

from typing import TYPE_CHECKING, Any, Final

from mcp.context import get_current_mcp_context
from mcp.errors import KbMcpError, McpErrorCode
from mcp.help import build_help
from mcp.internal_client import encode_path_segment
from mcp.lod import short_etag
from mcp.surfaces.agent._common import (
    ForwardedArgsDict,
    apply_alias,
    merge_forwarded_args,
    parse_batch_identifiers,
    validate_text_field,
)
from mcp.surfaces.agent.read_ticket import _format_assignees

if TYPE_CHECKING:
    from mcp.internal_client import KanbanApiClient

__all__ = [
    "BEGIN_WORK_SCHEMA",
    "_validate_begin_work_arguments",
    "begin_work",
    "pre_validate_begin_work",
]

_MAX_IDENTIFIER_LEN: Final[int] = 200
_MAX_PLAN_BYTES: Final[int] = 65536
_MIN_TTL_SECONDS: Final[int] = 60
_MAX_TTL_SECONDS: Final[int] = 7200
_MAX_BATCH: Final[int] = 25

_FORWARDED_LEGACY_KEYS: Final[tuple[str, ...]] = (
    "ttl_seconds",
    "fencing_token",
    "lease_action",
    "use_workpad",
)

BEGIN_WORK_SCHEMA: Final[dict[str, Any]] = {
    "type": "object",
    "properties": {
        "identifier": {
            "type": ["string", "array"],
            "items": {"type": "string"},
            "maxItems": _MAX_BATCH,
        },
        "plan": {
            "type": "string",
            "maxLength": _MAX_PLAN_BYTES,
        },
    },
    "required": ["identifier"],
    "additionalProperties": False,
}


def pre_validate_begin_work(arguments: dict[str, Any]) -> dict[str, Any]:
    """Normalize legacy identifiers/plan_markdown and forward lease/workpad knobs."""
    if isinstance(arguments, ForwardedArgsDict):
        return arguments

    data = dict(arguments)
    forwarded: dict[str, Any] = {}
    for key in _FORWARDED_LEGACY_KEYS:
        if key in data:
            forwarded[key] = data.pop(key)

    apply_alias(data, "identifiers", "identifier")
    apply_alias(data, "plan_markdown", "plan")

    if forwarded:
        return ForwardedArgsDict(data, forwarded)
    return data


def _validate_lease_and_ttl(arguments: dict[str, Any]) -> None:
    """Validate optional ttl_seconds, fencing_token, and lease_action arguments."""
    ttl = arguments.get("ttl_seconds")
    if ttl is not None and (
        not isinstance(ttl, int)
        or isinstance(ttl, bool)
        or ttl < _MIN_TTL_SECONDS
        or ttl > _MAX_TTL_SECONDS
    ):
        msg = f"Argument 'ttl_seconds' must be between {_MIN_TTL_SECONDS} and {_MAX_TTL_SECONDS}"
        raise KbMcpError(McpErrorCode.VALIDATION_FAILED, msg)

    ft = arguments.get("fencing_token")
    if ft is not None and (not isinstance(ft, int) or isinstance(ft, bool)):
        msg = "Argument 'fencing_token' must be an integer"
        raise KbMcpError(McpErrorCode.VALIDATION_FAILED, msg)

    la = arguments.get("lease_action")
    if la is not None and la not in ("acquire", "renew"):
        msg = "Argument 'lease_action' must be 'acquire' or 'renew'"
        raise KbMcpError(McpErrorCode.VALIDATION_FAILED, msg)


def _validate_begin_work_arguments(arguments: dict[str, Any]) -> str | list[str]:
    """Validate begin_work arguments against schema constraints and return parsed identifiers."""
    if "identifier" not in arguments:
        msg = "Missing required argument 'identifier'"
        raise KbMcpError(McpErrorCode.VALIDATION_FAILED, msg)

    raw_id = arguments["identifier"]
    if isinstance(raw_id, str) and raw_id.strip() == "help":
        return "help"

    parsed = parse_batch_identifiers(
        raw_id,
        max_batch=_MAX_BATCH,
        max_len=_MAX_IDENTIFIER_LEN,
    )

    raw_plan = arguments.get("plan")
    if raw_plan is None and "plan_markdown" in arguments:
        raw_plan = arguments["plan_markdown"]
    if raw_plan is not None:
        validate_text_field(
            raw_plan,
            field_name="plan",
            max_bytes=_MAX_PLAN_BYTES,
            allow_empty=True,
            check_secrets=True,
        )

    _validate_lease_and_ttl(arguments)
    return parsed


def _build_begin_work_payload(args: dict[str, Any]) -> dict[str, Any]:
    """Build upstream POST /begin-work JSON body preserving empty workpad omission."""
    plan_val = args.get("plan") if args.get("plan") is not None else args.get("plan_markdown")
    payload: dict[str, Any] = {}
    if isinstance(plan_val, str) and plan_val.strip():
        payload["plan_markdown"] = plan_val
    for key in _FORWARDED_LEGACY_KEYS:
        if args.get(key) is not None:
            payload[key] = args[key]
    return payload


async def _begin_single(
    identifier: str,
    args: dict[str, Any],
    *,
    active_client: KanbanApiClient,
    subject_token: str | None,
    session_id: str | None,
) -> dict[str, Any]:
    """Execute upstream begin-work call for a single issue identifier."""
    encoded_identifier = encode_path_segment(identifier, field_name="identifier", allow_slash=False)
    resp_data = await active_client.request(
        "POST",
        f"/api/v1/issues/{encoded_identifier}/begin-work",
        json_data=_build_begin_work_payload(args),
        subject_token=subject_token,
        mcp_session_id=session_id,
    )

    if not isinstance(resp_data, dict):
        msg = "Invalid response from upstream begin-work endpoint"
        raise KbMcpError(McpErrorCode.UPSTREAM_ERROR, msg)

    key = str(resp_data.get("key", identifier))
    if "execution_id" in resp_data and "active_agent" in resp_data:
        return {
            "key": key,
            "status": "pending_gate",
            "execution_id": str(resp_data.get("execution_id", "")),
        }

    state_val = resp_data.get("state")
    state_str = (
        str(state_val.get("name", "")) if isinstance(state_val, dict) else str(state_val or "")
    )
    result: dict[str, Any] = {"key": key, "state": state_str}
    assignees = _format_assignees(resp_data.get("assignees", []))
    if assignees:
        result["assignees"] = assignees

    cycle_val = resp_data.get("cycle")
    if isinstance(cycle_val, dict) and cycle_val.get("name"):
        result["cycle"] = str(cycle_val["name"])
    elif isinstance(cycle_val, str) and cycle_val:
        result["cycle"] = cycle_val

    raw_etag = resp_data.get("etag") or resp_data.get("description_sha256") or ""
    result["etag"] = short_etag(str(raw_etag)) if raw_etag else ""
    return result


async def _run_batch_begin_work(
    identifiers: list[str],
    args: dict[str, Any],
    *,
    active_client: KanbanApiClient,
    subject_token: str | None,
    session_id: str | None,
) -> dict[str, Any]:
    """Execute batch begin_work sequentially over identifiers with error isolation."""
    sub_args = (
        {k: v for k, v in args.items() if k != "fencing_token"} if len(identifiers) > 1 else args
    )
    started: list[str] = []
    states: list[str] = []
    cycles: list[str] = []
    failures: list[dict[str, Any]] = []

    for ident in identifiers:
        try:
            res = await _begin_single(
                ident,
                sub_args,
                active_client=active_client,
                subject_token=subject_token,
                session_id=session_id,
            )
            started.append(str(res.get("key", ident)))
            if res.get("state"):
                states.append(str(res["state"]))
            if res.get("cycle"):
                cycles.append(str(res["cycle"]))
        except KbMcpError as exc:
            failures.append(
                {
                    "key": ident,
                    "code": str(getattr(exc.code, "value", exc.code)),
                    "message": exc.message,
                }
            )
        except Exception as exc:  # noqa: BLE001 - isolate individual batch item failures
            failures.append(
                {
                    "key": ident,
                    "code": "INTERNAL",
                    "message": type(exc).__name__,
                }
            )

    batch_out: dict[str, Any] = {"started": started, "state": states[0] if states else ""}
    if cycles:
        batch_out["cycle"] = cycles[0]
    if failures:
        batch_out["failed"] = failures
    return batch_out


async def begin_work(
    arguments: dict[str, Any],
    *,
    client: KanbanApiClient | None = None,
) -> dict[str, Any]:
    """Execute zero-ceremony begin_work workflow for single or batch ticket keys."""
    normalized = pre_validate_begin_work(arguments)
    args = merge_forwarded_args(normalized)
    parsed_id = _validate_begin_work_arguments(args)

    ctx = get_current_mcp_context()
    if ctx is not None and ctx.connection_scope is not None:
        from mcp.scoping import enforce_connection_scope_on_tool_call  # noqa: PLC0415

        enforce_connection_scope_on_tool_call("begin_work", args, ctx.connection_scope)

    active_client = client or (ctx.client if ctx else None)
    if active_client is None:
        msg = "MCP request context or client unavailable"
        raise KbMcpError(McpErrorCode.INTERNAL, msg)

    subject_token = ctx.subject_token if ctx else None
    session_id = ctx.session_id if ctx else None

    if parsed_id == "help":
        return await build_help(
            "begin_work",
            client=active_client,
            subject_token=subject_token,
            mcp_session_id=session_id,
        )

    if isinstance(parsed_id, str):
        return await _begin_single(
            parsed_id,
            args,
            active_client=active_client,
            subject_token=subject_token,
            session_id=session_id,
        )

    return await _run_batch_begin_work(
        parsed_id,
        args,
        active_client=active_client,
        subject_token=subject_token,
        session_id=session_id,
    )
