# Copyright 2026 Kanban Platform Contributors
# Apache-2.0 License. See LICENSE for details.
"""Implementation of the transition_ticket MCP tool (S11.2, KB-P4-06, KB-MCP-AX-05)."""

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
    validate_text_field,
)
from mcp.surfaces.agent.proof import (
    VerificationProof,
    hydrate_verification_proof,
    validate_proof_ticket_key,
)

if TYPE_CHECKING:
    from mcp.internal_client import KanbanApiClient

__all__ = [
    "TRANSITION_TICKET_SCHEMA",
    "_validate_transition_arguments",
    "pre_validate_transition_ticket",
    "transition_ticket",
]

_MAX_IDENTIFIER_LEN: Final[int] = 200
_MAX_STATE_LEN: Final[int] = 100
_MAX_COMMENT_BYTES: Final[int] = 65536
_GATE_WAIT_TIMEOUT_MS: Final[int] = 45000
_GATE_HTTP_TIMEOUT_S: Final[float] = 52.0

_FORWARDED_LEGACY_KEYS: Final[tuple[str, ...]] = (
    "verification_proof",
    "fencing_token",
    "lease_action",
)

TRANSITION_TICKET_SCHEMA: Final[dict[str, Any]] = {
    "type": "object",
    "properties": {
        "identifier": {"type": "string"},
        "to_state": {"type": "string"},
        "comment": {"type": "string"},
    },
    "required": ["identifier", "to_state"],
    "additionalProperties": False,
}


def pre_validate_transition_ticket(arguments: dict[str, Any]) -> dict[str, Any]:
    """Normalize state/comment aliases and forward proof/lease legacy keys."""
    if isinstance(arguments, ForwardedArgsDict):
        return arguments

    data = dict(arguments)
    forwarded: dict[str, Any] = {}
    for key in _FORWARDED_LEGACY_KEYS:
        if key in data:
            forwarded[key] = data.pop(key)

    apply_alias(data, "state_name", "to_state", strip_compare=True)
    apply_alias(data, "state", "to_state", strip_compare=True)
    apply_alias(data, "comment_markdown", "comment")

    if forwarded:
        return ForwardedArgsDict(data, forwarded)
    return data


def _validate_transition_arguments(arguments: dict[str, Any]) -> None:  # noqa: C901, PLR0912
    """Validate transition_ticket arguments against schema constraints."""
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
        return

    if "to_state" not in arguments:
        msg = "Missing required argument 'to_state'"
        raise KbMcpError(McpErrorCode.VALIDATION_FAILED, msg)

    to_state = arguments["to_state"]
    if not isinstance(to_state, str) or not to_state.strip():
        msg = "Argument 'to_state' must be a non-empty string"
        raise KbMcpError(McpErrorCode.VALIDATION_FAILED, msg)

    if len(to_state.strip()) > _MAX_STATE_LEN:
        msg = f"Argument 'to_state' exceeds maximum length of {_MAX_STATE_LEN}"
        raise KbMcpError(McpErrorCode.VALIDATION_FAILED, msg)

    comment_val = arguments.get("comment")
    if comment_val is None and "comment_markdown" in arguments:
        comment_val = arguments["comment_markdown"]
    if comment_val is not None:
        validate_text_field(
            comment_val,
            field_name="comment",
            max_bytes=_MAX_COMMENT_BYTES,
            allow_empty=True,
            check_secrets=True,
        )

    if "verification_proof" in arguments and arguments["verification_proof"] is not None:
        raw_proof = arguments["verification_proof"]
        if not isinstance(raw_proof, dict):
            msg = "Argument 'verification_proof' must be a dictionary"
            raise KbMcpError(McpErrorCode.VALIDATION_FAILED, msg)
        try:
            hydrated = hydrate_verification_proof(raw_proof, identifier.strip())
            proof = VerificationProof.model_validate(hydrated)
            validate_proof_ticket_key(proof, identifier.strip())
        except (ValidationError, ValueError, TypeError) as err:
            raise KbMcpError(McpErrorCode.VALIDATION_FAILED, str(err)) from err

    if "fencing_token" in arguments and arguments["fencing_token"] is not None:
        token = arguments["fencing_token"]
        if not isinstance(token, int) or isinstance(token, bool):
            msg = "Argument 'fencing_token' must be an integer"
            raise KbMcpError(McpErrorCode.VALIDATION_FAILED, msg)

    if "lease_action" in arguments and arguments["lease_action"] is not None:
        act = arguments["lease_action"]
        if act not in ("renew", "release", "keep"):
            msg = "Argument 'lease_action' must be one of: renew, release, keep"
            raise KbMcpError(McpErrorCode.VALIDATION_FAILED, msg)


def _is_use_complete_work(exc: KbMcpError) -> bool:
    """Return True when upstream rejected a completed-group transition with USE_COMPLETE_WORK."""
    return "USE_COMPLETE_WORK" in {
        str(getattr(exc.code, "value", exc.code)),
        str((exc.extra or {}).get("code", "")),
    }


async def _route_to_complete_work(
    arguments: dict[str, Any], identifier: str, client: KanbanApiClient
) -> dict[str, Any]:
    """Route a completed-group transition through the complete_work server gate."""
    from mcp.surfaces.agent.complete_work import complete_work  # noqa: PLC0415

    cw: dict[str, Any] = {"identifier": identifier, "to_state": arguments["to_state"].strip()}
    comment_val = arguments.get("comment") or arguments.get("comment_markdown")
    if comment_val:
        cw["summary"] = comment_val
    for k in ("verification_proof", "fencing_token", "lease_action"):
        if arguments.get(k) is not None:
            cw[k] = arguments[k]
    return await complete_work(cw, client=client)


def _build_transition_payload(
    args: dict[str, Any], to_state: str, identifier: str
) -> dict[str, Any]:
    """Build upstream POST /transition JSON payload from normalized arguments."""
    payload: dict[str, Any] = {"to_state": to_state}
    comment_val = args.get("comment")
    if comment_val is None and "comment_markdown" in args:
        comment_val = args["comment_markdown"]
    if comment_val is not None:
        payload["comment_markdown"] = comment_val
    if args.get("verification_proof") is not None:
        payload["verification_proof"] = hydrate_verification_proof(
            args["verification_proof"], identifier
        )
    for key in ("fencing_token", "lease_action"):
        if args.get(key) is not None:
            payload[key] = args[key]
    return payload


def _format_transition_response(
    resp_data: dict[str, Any], identifier: str, to_state: str
) -> dict[str, Any]:
    """Format transition response into slim {key, state}, pending_gate, or gate rejection."""
    key = str(resp_data.get("key", identifier))
    state_val = resp_data.get("state")
    state_str = (
        str(state_val.get("name", "")) if isinstance(state_val, dict) else str(state_val or "")
    )
    resolved_state = str(resp_data.get("target_state") or state_str or to_state)

    gate_result = resp_data.get("gate")
    if isinstance(gate_result, dict) and gate_result.get("error_code") != "GATE_TIMEOUT":
        if bool(gate_result.get("passed")):
            return {"key": key, "state": resolved_state}
        rejected_out: dict[str, Any] = {
            "key": key,
            "state": resolved_state,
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

    return {"key": key, "state": resolved_state}


async def transition_ticket(
    arguments: dict[str, Any],
    *,
    client: KanbanApiClient | None = None,
) -> dict[str, Any]:
    """Execute intermediate state transition on an issue with slim write receipt."""
    normalized = pre_validate_transition_ticket(arguments)
    args = merge_forwarded_args(normalized)
    _validate_transition_arguments(args)
    identifier = args["identifier"].strip()

    ctx = get_current_mcp_context()
    active_client = client or (ctx.client if ctx else None)
    if active_client is None:
        msg = "MCP request context or client unavailable"
        raise KbMcpError(McpErrorCode.INTERNAL, msg)

    subject_token = ctx.subject_token if ctx else None
    session_id = ctx.session_id if ctx else None

    if identifier == "help":
        return await build_help(
            "transition_ticket",
            client=active_client,
            subject_token=subject_token,
            mcp_session_id=session_id,
        )

    to_state = args["to_state"].strip()
    payload = _build_transition_payload(args, to_state, identifier)
    encoded_identifier = encode_path_segment(identifier, field_name="identifier")
    try:
        resp_data = await active_client.request(
            "POST",
            f"/api/v1/issues/{encoded_identifier}/transition",
            json_data=payload,
            params={"wait": "true", "wait_timeout_ms": _GATE_WAIT_TIMEOUT_MS},
            timeout_s=_GATE_HTTP_TIMEOUT_S,
            subject_token=subject_token,
            mcp_session_id=session_id,
        )
    except KbMcpError as exc:
        if _is_use_complete_work(exc):
            return await _route_to_complete_work(args, identifier, active_client)
        if exc.code == McpErrorCode.INVALID_TRANSITION and exc.valid_options:
            first_state = exc.valid_options[0]
            opts_str = ", ".join(str(s) for s in exc.valid_options)
            raise KbMcpError(
                McpErrorCode.INVALID_TRANSITION,
                exc.message,
                hint=exc.hint,
                field="to_state",
                valid_options=exc.valid_options,
                did_you_mean=exc.did_you_mean,
                fix_hint=exc.fix_hint or f"Allowed target states: {opts_str}",
                cli_example=(
                    f'kanban-cli-agent transition_ticket --identifier="{identifier}" '
                    f'--to-state="{first_state}"'
                ),
                extra=exc.extra,
            ) from None
        raise

    if not isinstance(resp_data, dict):
        msg = "Invalid response from upstream transition endpoint"
        raise KbMcpError(McpErrorCode.UPSTREAM_ERROR, msg)

    return _format_transition_response(resp_data, identifier, to_state)
