# Copyright 2026 Kanban Platform Contributors
# Apache-2.0 License. See LICENSE for details.
"""Implementation of the complete_work MCP tool (S11.2, KB-P4-06, KB-MCP-AX-05)."""

from __future__ import annotations

from typing import TYPE_CHECKING, Any, Final

from pydantic import ValidationError

from mcp.context import get_current_mcp_context
from mcp.errors import KbMcpError, McpErrorCode
from mcp.help import build_help
from mcp.internal_client import encode_path_segment
from mcp.surfaces.agent._common import (
    ForwardedArgsDict,
    apply_alias,
    merge_forwarded_args,
    parse_batch_identifiers,
    validate_text_field,
)
from mcp.surfaces.agent.proof import (
    VERIFICATION_PROOF_SCHEMA,
    VerificationProof,
    hydrate_verification_proof,
    validate_proof_ticket_key,
)

if TYPE_CHECKING:
    from mcp.context import McpRequestContext
    from mcp.internal_client import KanbanApiClient

__all__ = [
    "COMPLETE_WORK_SCHEMA",
    "_complete_single",
    "_validate_complete_work_arguments",
    "complete_work",
    "pre_validate_complete_work",
]

_MAX_IDENTIFIER_LEN: Final[int] = 200
_MAX_SUMMARY_BYTES: Final[int] = 65536
_MAX_STATE_LEN: Final[int] = 100
_MAX_BATCH: Final[int] = 25
_DEFAULT_SUMMARY: Final[str] = "Completed via MCP"
_GATE_WAIT_TIMEOUT_MS: Final[int] = 45000
_GATE_HTTP_TIMEOUT_S: Final[float] = 52.0

_FORWARDED_LEGACY_KEYS: Final[tuple[str, ...]] = (
    "fencing_token",
    "lease_action",
)

COMPLETE_WORK_SCHEMA: Final[dict[str, Any]] = {
    "type": "object",
    "properties": {
        "identifier": {
            "type": ["string", "array"],
            "items": {"type": "string"},
            "maxItems": _MAX_BATCH,
        },
        "summary": {"type": "string"},
        "verification_proof": VERIFICATION_PROOF_SCHEMA,
        "to_state": {
            "type": "string",
        },
    },
    "required": ["identifier"],
    "additionalProperties": False,
}


def pre_validate_complete_work(arguments: dict[str, Any]) -> dict[str, Any]:
    """Normalize summary/identifier aliases and forward lease knobs before schema checks."""
    if isinstance(arguments, ForwardedArgsDict):
        return arguments

    data = dict(arguments)
    forwarded: dict[str, Any] = {}
    for key in _FORWARDED_LEGACY_KEYS:
        if key in data:
            forwarded[key] = data.pop(key)

    apply_alias(data, "identifiers", "identifier")
    apply_alias(data, "summary_markdown", "summary")
    apply_alias(data, "resolution", "summary")
    apply_alias(data, "comment", "summary")

    if forwarded:
        return ForwardedArgsDict(data, forwarded)
    return data


def _summary_of(arguments: dict[str, Any]) -> object:
    """Return the summary (alias of summary_markdown) or the server default."""
    for key in ("summary", "summary_markdown"):
        if arguments.get(key) is not None:
            return arguments[key]
    return _DEFAULT_SUMMARY


def _validate_complete_work_arguments(  # noqa: C901, PLR0912
    arguments: dict[str, Any],
) -> tuple[VerificationProof | None, dict[str, Any] | None]:
    """Validate complete_work arguments for a single ticket and return (proof, hydrated_dict)."""
    if "identifier" not in arguments:
        msg = "Missing required argument 'identifier'"
        raise KbMcpError(McpErrorCode.VALIDATION_FAILED, msg)

    identifier = arguments["identifier"]
    if not isinstance(identifier, str) or not identifier.strip():
        msg = "Argument 'identifier' must be a non-empty string"
        raise KbMcpError(McpErrorCode.VALIDATION_FAILED, msg)

    if len(identifier.strip()) > _MAX_IDENTIFIER_LEN:
        msg = f"Argument 'identifier' exceeds maximum length of {_MAX_IDENTIFIER_LEN}"
        raise KbMcpError(McpErrorCode.VALIDATION_FAILED, msg)

    if identifier.strip() == "help":
        return None, None

    summary = _summary_of(arguments)
    validate_text_field(
        summary,
        field_name="summary",
        max_bytes=_MAX_SUMMARY_BYTES,
        allow_empty=False,
        check_secrets=True,
    )

    proof: VerificationProof | None = None
    hydrated_dict: dict[str, Any] | None = None
    raw_proof = arguments.get("verification_proof")
    if raw_proof is not None:
        if not isinstance(raw_proof, dict):
            msg = "Argument 'verification_proof' must be a dictionary"
            raise KbMcpError(McpErrorCode.VALIDATION_FAILED, msg)
        try:
            hydrated_dict = hydrate_verification_proof(raw_proof, identifier.strip())
            proof = VerificationProof.model_validate(hydrated_dict)
            validate_proof_ticket_key(proof, identifier.strip())
        except (ValidationError, ValueError, TypeError) as err:
            raise KbMcpError(McpErrorCode.VALIDATION_FAILED, str(err)) from err

    if "to_state" in arguments and arguments["to_state"] is not None:
        ts = arguments["to_state"]
        if not isinstance(ts, str) or not ts.strip():
            msg = "Argument 'to_state' must be a non-empty string"
            raise KbMcpError(McpErrorCode.VALIDATION_FAILED, msg)
        if len(ts.strip()) > _MAX_STATE_LEN:
            msg = f"Argument 'to_state' exceeds maximum length of {_MAX_STATE_LEN}"
            raise KbMcpError(McpErrorCode.VALIDATION_FAILED, msg)

    if "fencing_token" in arguments and arguments["fencing_token"] is not None:
        token = arguments["fencing_token"]
        if not isinstance(token, int) or isinstance(token, bool):
            msg = "Argument 'fencing_token' must be an integer"
            raise KbMcpError(McpErrorCode.VALIDATION_FAILED, msg)

    if "lease_action" in arguments and arguments["lease_action"] is not None:
        act = arguments["lease_action"]
        if act not in ("release", "keep", "renew"):
            msg = "Argument 'lease_action' must be one of: release, keep, renew"
            raise KbMcpError(McpErrorCode.VALIDATION_FAILED, msg)

    return proof, hydrated_dict


def _enforce_complete_work_scope(arguments: dict[str, Any]) -> McpRequestContext | None:
    """Enforce project-pinned connection scope when an active MCP context exists."""
    ctx = get_current_mcp_context()
    if ctx is not None and ctx.connection_scope is not None:
        from mcp.scoping import enforce_connection_scope_on_tool_call  # noqa: PLC0415

        enforce_connection_scope_on_tool_call("complete_work", arguments, ctx.connection_scope)
    return ctx


async def complete_work(
    arguments: dict[str, Any],
    *,
    client: KanbanApiClient | None = None,
) -> dict[str, Any]:
    """Complete one ticket or a batch of tickets via the server gate."""
    normalized = pre_validate_complete_work(arguments)
    args = merge_forwarded_args(normalized)
    _enforce_complete_work_scope(args)

    if "identifier" not in args or args["identifier"] is None:
        raise KbMcpError(
            McpErrorCode.VALIDATION_FAILED,
            "Missing required argument 'identifier'",
            fix_hint="Pass 'identifier': 'KEY-1' or 'identifier': ['KEY-1', 'KEY-2'].",
        )

    raw_id = args["identifier"]
    if isinstance(raw_id, str) and raw_id.strip() == "help":
        return await _complete_single(args, client=client)

    parsed_id = parse_batch_identifiers(raw_id, max_batch=_MAX_BATCH, max_len=_MAX_IDENTIFIER_LEN)
    if isinstance(parsed_id, str):
        return await _complete_single({**args, "identifier": parsed_id}, client=client)

    results: list[dict[str, Any]] = []
    for ident in parsed_id:
        sub_args = {k: v for k, v in args.items() if k != "fencing_token"}
        sub_args["identifier"] = ident
        try:
            res = await _complete_single(sub_args, client=client)
            results.append(res)
        except KbMcpError as exc:
            results.append(
                {
                    "key": ident,
                    "status": "failed",
                    "error": {
                        "code": str(getattr(exc.code, "value", exc.code)),
                        "message": exc.message,
                        "fix_hint": exc.fix_hint or exc.hint or "",
                    },
                }
            )
        except Exception as exc:  # noqa: BLE001 - one failure must never abort the batch
            results.append(
                {
                    "key": ident,
                    "status": "failed",
                    "error": {"code": "INTERNAL", "message": type(exc).__name__, "fix_hint": ""},
                }
            )

    failed = sum(1 for r in results if r.get("status") == "failed")
    return {
        "completed": len(results) - failed,
        "failed": failed,
        "results": results,
    }


def _format_complete_response(resp_data: dict[str, Any], identifier: str) -> dict[str, Any]:
    """Format upstream complete-work response into slim pass/pending_gate/reject receipt."""
    key = str(resp_data.get("key", identifier))
    state_val = resp_data.get("state")
    state_str = (
        str(state_val.get("name", "")) if isinstance(state_val, dict) else str(state_val or "")
    )
    to_val = resp_data.get("to_state")
    to_str = str(to_val.get("name", "")) if isinstance(to_val, dict) else str(to_val or "")
    resolved_state = str(resp_data.get("target_state") or state_str or to_str or "Done")

    gate_result = resp_data.get("gate")
    if isinstance(gate_result, dict) and gate_result.get("error_code") != "GATE_TIMEOUT":
        if bool(gate_result.get("passed")):
            out: dict[str, Any] = {"key": key, "state": resolved_state}
            if gate_result.get("verdict") is not None:
                out["verdict"] = gate_result["verdict"]
            if gate_result.get("grade"):
                out["grade"] = gate_result["grade"]
            return out
        rejected_out: dict[str, Any] = {
            "key": key,
            "state": state_str or to_str or resolved_state,
            "verdict": gate_result.get("verdict"),
            "grade": gate_result.get("grade"),
            "comment": str(gate_result.get("comment", "")),
            "findings": list(gate_result.get("findings") or []),
        }
        for rw_key in (
            "rework_warning",
            "rework_rejection_streak",
            "rework_max_attempts",
            "rework_remaining_attempts",
            "rework_tripped_at",
        ):
            if gate_result.get(rw_key) is not None:
                rejected_out[rw_key] = gate_result[rw_key]
        return rejected_out

    if "execution_id" in resp_data and "active_agent" in resp_data:
        return {
            "key": key,
            "status": "pending_gate",
            "execution_id": str(resp_data.get("execution_id", "")),
        }

    result: dict[str, Any] = {"key": key, "state": resolved_state}
    if resp_data.get("verdict") is not None:
        result["verdict"] = resp_data["verdict"]
    if resp_data.get("grade"):
        result["grade"] = resp_data["grade"]
    return result


async def _complete_single(
    arguments: dict[str, Any],
    *,
    client: KanbanApiClient | None = None,
) -> dict[str, Any]:
    """Execute complete_work workflow for one ticket."""
    normalized = pre_validate_complete_work(arguments)
    args = merge_forwarded_args(normalized)
    _proof_obj, hydrated_proof = _validate_complete_work_arguments(args)
    identifier = str(args["identifier"]).strip()

    ctx = _enforce_complete_work_scope(args)
    active_client = client or (ctx.client if ctx else None)
    if active_client is None:
        msg = "MCP request context or client unavailable"
        raise KbMcpError(McpErrorCode.INTERNAL, msg)

    subject_token = ctx.subject_token if ctx else None
    session_id = ctx.session_id if ctx else None

    if identifier == "help":
        return await build_help(
            "complete_work",
            client=active_client,
            subject_token=subject_token,
            mcp_session_id=session_id,
        )

    payload: dict[str, Any] = {"summary_markdown": str(_summary_of(args))}
    if hydrated_proof is not None:
        payload["verification_proof"] = hydrated_proof
    if args.get("to_state"):
        payload["to_state"] = str(args["to_state"]).strip()
    if args.get("fencing_token") is not None:
        payload["fencing_token"] = args["fencing_token"]
    if args.get("lease_action") is not None:
        payload["lease_action"] = args["lease_action"]

    encoded_identifier = encode_path_segment(identifier, field_name="identifier")
    resp_data = await active_client.request(
        "POST",
        f"/api/v1/issues/{encoded_identifier}/complete-work",
        json_data=payload,
        params={"wait": "true", "wait_timeout_ms": _GATE_WAIT_TIMEOUT_MS},
        timeout_s=_GATE_HTTP_TIMEOUT_S,
        subject_token=subject_token,
        mcp_session_id=session_id,
    )

    if not isinstance(resp_data, dict):
        msg = "Invalid response from upstream complete-work endpoint"
        raise KbMcpError(McpErrorCode.UPSTREAM_ERROR, msg)

    return _format_complete_response(resp_data, identifier)
