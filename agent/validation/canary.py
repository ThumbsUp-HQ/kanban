# Copyright 2026 Kanban Platform Contributors
# Apache-2.0 License. See LICENSE for details.
"""Zero-data canary tool-call probe core, validator, and runner orchestrators (KAN-556)."""

from __future__ import annotations

import hashlib
import hmac
import secrets
import time
import uuid
from collections.abc import Mapping, Sequence
from typing import TYPE_CHECKING, Any, Final, Literal

import yaml
from pydantic import BaseModel, ConfigDict, Field, ValidationError

from agent.context.transition_context import McpAccess, RenderedContext
from agent.providers.base import (
    ChatToolCall,
    EmittedToolCall,
    ToolCallRequest,
    ToolCallStep,
    ToolDefinition,
    ToolProbeResult,
    ToolProbingProvider,
)
from kanban.security.scrubber import scrub_text
from kanban.security.validation_mcp_tokens import (
    MAX_VALIDATION_TTL_SECONDS,
    ValidationProbeRecord,
    ValidationProbeStore,
    get_validation_probe_store,
    zeroize_bytearray,
)

if TYPE_CHECKING:
    from agent.harnesses.remote_runner import RemoteRunnerHarness
    from agent.runners.cli_pipe import CliPipeHarness

__all__ = [
    "CANARY_TOOL_DEFINITION",
    "CANARY_TOOL_PARAMETERS_SCHEMA",
    "VALIDATION_CANARY_TOOL_NAME",
    "CanaryPingArgs",
    "CanaryProbeOutcome",
    "CanaryValidationResult",
    "build_canary_cli_context",
    "build_canary_prompt",
    "generate_challenge_nonce",
    "run_cli_canary_probe",
    "run_provider_canary_probe",
    "run_remote_runner_canary_probe",
    "scrub_canary_secrets",
    "validate_canary_tool_calls",
]

VALIDATION_CANARY_TOOL_NAME: Final[str] = "kanban_validation_ping"

# Strict $defs-free JSON Schema compatible with OpenAI, Ollama, Gemini, and MCP.
CANARY_TOOL_PARAMETERS_SCHEMA: Final[dict[str, Any]] = {
    "type": "object",
    "additionalProperties": False,
    "required": ["echo_nonce", "probe_status"],
    "properties": {
        "echo_nonce": {
            "type": "string",
            "minLength": 16,
            "maxLength": 128,
        },
        "probe_status": {
            "type": "string",
            "enum": ["ready"],
        },
    },
}

CANARY_TOOL_DEFINITION: Final[ToolDefinition] = ToolDefinition(
    name=VALIDATION_CANARY_TOOL_NAME,
    description=(
        "Canary validation ping tool. Call once with the exact echo_nonce and "
        "probe_status='ready' to prove tool-calling support."
    ),
    parameters=CANARY_TOOL_PARAMETERS_SCHEMA,
)


class CanaryPingArgs(BaseModel):
    """Strict validated argument model for kanban_validation_ping."""

    model_config = ConfigDict(frozen=True, extra="forbid")

    echo_nonce: str = Field(min_length=16, max_length=128)
    probe_status: Literal["ready"]


class CanaryValidationResult(BaseModel):
    """Deterministic validation result for canary tool calls."""

    model_config = ConfigDict(frozen=True, extra="forbid")

    valid: bool
    error_code: str | None = None
    detail: str | None = None
    parsed_args: CanaryPingArgs | None = None


class CanaryProbeOutcome(BaseModel):
    """Complete execution and validation outcome for a canary probe."""

    model_config = ConfigDict(frozen=True, extra="forbid")

    validation: CanaryValidationResult
    tool_calls: tuple[EmittedToolCall, ...] = ()
    aborted_early: bool = False
    prompt_scrubbed: str
    ttft_ms: float | None = None
    total_latency_ms: float
    prompt_tokens: int = 0
    completion_tokens: int = 0
    route_trace: tuple[dict[str, Any], ...] = ()
    probe_result: ToolProbeResult | None = None


def generate_challenge_nonce() -> str:
    """Generate a per-run 128-bit URL-safe challenge nonce."""
    return secrets.token_urlsafe(16)


def scrub_canary_secrets(
    text: str,
    *,
    challenge_nonce: str | None = None,
) -> str:
    """Scrub raw challenge nonces and platform/provider secrets from text."""
    out = text
    if challenge_nonce:
        out = out.replace(challenge_nonce, "[REDACTED_NONCE]")
    return scrub_text(out)


def build_canary_prompt(
    challenge_nonce: str,
    *,
    mcp_agent_url: str | None = None,
) -> str:
    """Build a minimal zero-workspace-data canary prompt instructing one tool call."""
    lines = [
        "CANARY VALIDATION PROBE (repo_access_mode=none).",
        (
            f"Call the tool '{VALIDATION_CANARY_TOOL_NAME}' exactly once with "
            f"echo_nonce={challenge_nonce} and probe_status='ready'."
        ),
        "Do not call any other tool or emit free-text answers.",
    ]
    if mcp_agent_url:
        lines.append(f"MCP Agent endpoint: {mcp_agent_url}")
    return "\n".join(lines)


def build_canary_cli_context(
    challenge_nonce: str,
    *,
    ephemeral_token: bytearray,
    mcp_agent_url: str = "",
    execution_id: str | None = None,
) -> RenderedContext:
    """Construct a minimal zero-workspace RenderedContext for CLI/remote canary probes."""
    exec_id = execution_id or str(uuid.uuid4())
    payload: dict[str, Any] = {
        "schema": "kb-validation-probe/v1",
        "execution_id": exec_id,
        "repo_access_mode": "none",
        "challenge_nonce": challenge_nonce,
        "required_tool": VALIDATION_CANARY_TOOL_NAME,
        "required_args": {
            "echo_nonce": challenge_nonce,
            "probe_status": "ready",
        },
        "mcp_access": {
            "agent_url": mcp_agent_url,
            "docs_url": "",
            "ephemeral_bearer_env": "KANBAN_EPHEMERAL_MCP_TOKEN",
        },
        "prompt": build_canary_prompt(challenge_nonce, mcp_agent_url=mcp_agent_url or None),
    }
    yaml_text = yaml.safe_dump(payload, sort_keys=False, allow_unicode=True)
    yaml_bytes = yaml_text.encode("utf-8")
    return RenderedContext(
        yaml_bytes=yaml_bytes,
        sha256=hashlib.sha256(yaml_bytes).hexdigest(),
        delimiter="<<<VALIDATION_PROBE>>>",
        verdict_nonce="0" * 32,
        ephemeral_token=ephemeral_token,
        allowed_mutable_fields=frozenset(),
        mcp_access=McpAccess(
            agent_url=mcp_agent_url,
            docs_url="",
            ephemeral_bearer_env="KANBAN_EPHEMERAL_MCP_TOKEN",
        ),
    )


def _extract_call_fields(
    call: EmittedToolCall | ChatToolCall | ToolCallStep | Mapping[str, Any],
) -> tuple[str, object]:
    if isinstance(call, (EmittedToolCall, ChatToolCall)):
        return call.name, call.arguments
    if isinstance(call, ToolCallStep):
        return call.tool, call.args
    name = call.get("name") if "name" in call else call.get("tool")
    args = call.get("arguments") if "arguments" in call else call.get("args")
    return (str(name) if name is not None else ""), args


def validate_canary_tool_calls(  # noqa: PLR0911
    calls: Sequence[EmittedToolCall | ChatToolCall | ToolCallStep | Mapping[str, Any]],
    expected_nonce: str,
) -> CanaryValidationResult:
    """Validate emitted canary tool calls against strict single-call and nonce rules.

    Error codes:
    - TOOL_NOT_CALLED: 0 calls emitted.
    - MULTIPLE_TOOLS_CALLED: more than 1 call emitted.
    - WRONG_TOOL_CALLED: tool name != kanban_validation_ping.
    - SCHEMA_INVALID: arguments fail strict CanaryPingArgs validation.
    - NONCE_MISMATCH: echo_nonce fails constant-time comparison with expected_nonce.
    """
    if len(calls) == 0:
        return CanaryValidationResult(
            valid=False,
            error_code="TOOL_NOT_CALLED",
            detail="Model or agent did not emit any tool call.",
        )
    if len(calls) > 1:
        return CanaryValidationResult(
            valid=False,
            error_code="MULTIPLE_TOOLS_CALLED",
            detail=f"Expected exactly 1 tool call, received {len(calls)}.",
        )

    tool_name, raw_args = _extract_call_fields(calls[0])
    if tool_name != VALIDATION_CANARY_TOOL_NAME:
        return CanaryValidationResult(
            valid=False,
            error_code="WRONG_TOOL_CALLED",
            detail=(
                f"Expected tool '{VALIDATION_CANARY_TOOL_NAME}', "
                f"got '{tool_name}'."
            ),
        )

    if not isinstance(raw_args, Mapping):
        return CanaryValidationResult(
            valid=False,
            error_code="SCHEMA_INVALID",
            detail="Tool call arguments must be a JSON object.",
        )

    try:
        parsed = CanaryPingArgs.model_validate(dict(raw_args))
    except ValidationError as err:
        return CanaryValidationResult(
            valid=False,
            error_code="SCHEMA_INVALID",
            detail=f"Tool call arguments failed schema validation: {err}",
        )

    if not hmac.compare_digest(parsed.echo_nonce, expected_nonce):
        return CanaryValidationResult(
            valid=False,
            error_code="NONCE_MISMATCH",
            detail="echo_nonce did not match the per-run challenge nonce.",
        )

    return CanaryValidationResult(
        valid=True,
        parsed_args=parsed,
    )


def _scrubbed_emitted_calls(
    calls: Sequence[EmittedToolCall],
    challenge_nonce: str,
) -> tuple[EmittedToolCall, ...]:
    scrubbed: list[EmittedToolCall] = []
    for call in calls:
        clean_args: dict[str, Any] = {}
        for k, v in call.arguments.items():
            if isinstance(v, str):
                clean_args[k] = scrub_canary_secrets(v, challenge_nonce=challenge_nonce)
            else:
                clean_args[k] = v
        scrubbed.append(
            EmittedToolCall(
                id=call.id,
                name=call.name,
                arguments=clean_args,
            )
        )
    return tuple(scrubbed)


async def run_provider_canary_probe(  # noqa: PLR0913
    provider: ToolProbingProvider,
    *,
    model: str,
    system_prompt: str | None = None,
    temperature: float = 0.0,
    max_output_tokens: int = 256,
    num_ctx: int | None = None,
    think: bool | None = None,
    ttft_deadline_ms: int | None = None,
    metadata: dict[str, str] | None = None,
) -> CanaryProbeOutcome:
    """Execute a single-turn streaming canary probe against a ToolProbingProvider."""
    challenge_nonce = generate_challenge_nonce()
    prompt = build_canary_prompt(challenge_nonce)
    prompt_scrubbed = scrub_canary_secrets(prompt, challenge_nonce=challenge_nonce)

    req = ToolCallRequest(
        model=model,
        prompt=prompt,
        tools=(CANARY_TOOL_DEFINITION,),
        system_prompt=system_prompt,
        temperature=temperature,
        max_output_tokens=min(max_output_tokens, 256),
        num_ctx=num_ctx,
        think=think,
        ttft_deadline_ms=ttft_deadline_ms,
        metadata=dict(metadata) if metadata else {},
    )

    probe_result = await provider.probe_tool_call(req)
    validation = validate_canary_tool_calls(probe_result.tool_calls, challenge_nonce)
    route_trace = tuple(getattr(provider, "last_route_trace", ()))

    return CanaryProbeOutcome(
        validation=validation,
        tool_calls=_scrubbed_emitted_calls(probe_result.tool_calls, challenge_nonce),
        aborted_early=probe_result.aborted_early,
        prompt_scrubbed=prompt_scrubbed,
        ttft_ms=probe_result.ttft_ms,
        total_latency_ms=probe_result.total_latency_ms,
        prompt_tokens=probe_result.prompt_tokens,
        completion_tokens=probe_result.completion_tokens,
        route_trace=route_trace,
        probe_result=probe_result,
    )


def _normalize_probe_agent_def(agent_def: Mapping[str, Any] | object) -> dict[str, Any]:
    if isinstance(agent_def, Mapping):
        spec = dict(agent_def)
    else:
        spec = {
            "cli_binary_allowlist_id": getattr(agent_def, "cli_binary_allowlist_id", None),
            "cli_args_json": getattr(agent_def, "cli_args_json", None),
            "cli_args": getattr(agent_def, "cli_args", None),
            "remote_runner_pool_slug": getattr(agent_def, "remote_runner_pool_slug", None),
            "workspace_id": getattr(agent_def, "workspace_id", None),
            "harness_kind": getattr(agent_def, "harness_kind", None),
            "provider_kind": getattr(agent_def, "provider_kind", None),
            "model_id": getattr(agent_def, "model_id", None),
            "timeout_ms": getattr(agent_def, "timeout_ms", None),
        }
    spec["repo_access_mode"] = "none"
    spec["execution_mode"] = "validation_probe"
    spec["mcp_allowed_tools"] = [VALIDATION_CANARY_TOOL_NAME]
    return spec


def _outcome_from_probe_record(
    record: ValidationProbeRecord,
    *,
    challenge_nonce: str,
    prompt_scrubbed: str,
    total_latency_ms: float,
    aborted_early: bool,
) -> CanaryProbeOutcome:
    recorded_emitted = [
        EmittedToolCall(id=f"mcp-{idx}", name=tool_name, arguments=args)
        for idx, (tool_name, args) in enumerate(record.recorded_calls)
    ]
    validation = validate_canary_tool_calls(recorded_emitted, challenge_nonce)
    return CanaryProbeOutcome(
        validation=validation,
        tool_calls=_scrubbed_emitted_calls(recorded_emitted, challenge_nonce),
        aborted_early=aborted_early,
        prompt_scrubbed=prompt_scrubbed,
        ttft_ms=total_latency_ms,
        total_latency_ms=total_latency_ms,
    )


async def run_cli_canary_probe(  # noqa: PLR0913
    *,
    harness: CliPipeHarness,
    agent_def: Mapping[str, Any] | object,
    store: ValidationProbeStore | None = None,
    workspace_id: uuid.UUID | None = None,
    principal_id: uuid.UUID | None = None,
    mcp_agent_url: str = "",
    ttl_s: float = float(MAX_VALIDATION_TTL_SECONDS),
) -> CanaryProbeOutcome:
    """Run a zero-workspace canary probe via CliPipeHarness with immediate SIGKILL."""
    probe_store = store or get_validation_probe_store()
    challenge_nonce = generate_challenge_nonce()
    record, token_ba = probe_store.mint(
        challenge_nonce=challenge_nonce,
        workspace_id=workspace_id,
        principal_id=principal_id,
        ttl_s=ttl_s,
    )
    safe_spec = _normalize_probe_agent_def(agent_def)
    exec_id = str(record.probe_id)
    safe_spec["execution_id"] = exec_id
    ctx = build_canary_cli_context(
        challenge_nonce,
        ephemeral_token=token_ba,
        mcp_agent_url=mcp_agent_url,
        execution_id=exec_id,
    )
    prompt_scrubbed = scrub_canary_secrets(
        ctx.yaml_bytes.decode("utf-8", errors="replace"),
        challenge_nonce=challenge_nonce,
    )

    t0 = time.perf_counter()
    try:
        await harness.run(
            ctx,
            safe_spec,
            stop_event=record.result_event,
            execution_mode="validation_probe",
        )
    finally:
        probe_store.revoke(record.token_sha256)
        ctx.destroy()
        zeroize_bytearray(token_ba)

    total_ms = (time.perf_counter() - t0) * 1000.0
    return _outcome_from_probe_record(
        record,
        challenge_nonce=challenge_nonce,
        prompt_scrubbed=prompt_scrubbed,
        total_latency_ms=total_ms,
        aborted_early=record.result_event.is_set(),
    )


async def run_remote_runner_canary_probe(  # noqa: PLR0913
    *,
    harness: RemoteRunnerHarness,
    agent_def: Mapping[str, Any] | object,
    workspace_id: uuid.UUID,
    store: ValidationProbeStore | None = None,
    principal_id: uuid.UUID | None = None,
    mcp_agent_url: str = "",
    ttl_s: float = float(MAX_VALIDATION_TTL_SECONDS),
) -> CanaryProbeOutcome:
    """Run a zero-workspace canary probe via RemoteRunnerHarness with immediate cancel_job."""
    probe_store = store or get_validation_probe_store()
    challenge_nonce = generate_challenge_nonce()
    record, token_ba = probe_store.mint(
        challenge_nonce=challenge_nonce,
        workspace_id=workspace_id,
        principal_id=principal_id,
        ttl_s=ttl_s,
    )
    safe_spec = _normalize_probe_agent_def(agent_def)
    exec_id = str(record.probe_id)
    safe_spec["execution_id"] = exec_id
    safe_spec["workspace_id"] = workspace_id
    ctx = build_canary_cli_context(
        challenge_nonce,
        ephemeral_token=token_ba,
        mcp_agent_url=mcp_agent_url,
        execution_id=exec_id,
    )
    prompt_scrubbed = scrub_canary_secrets(
        ctx.yaml_bytes.decode("utf-8", errors="replace"),
        challenge_nonce=challenge_nonce,
    )

    t0 = time.perf_counter()
    try:
        await harness.run(
            ctx,
            safe_spec,
            stop_event=record.result_event,
            execution_mode="validation_probe",
        )
    finally:
        probe_store.revoke(record.token_sha256)
        ctx.destroy()
        zeroize_bytearray(token_ba)

    total_ms = (time.perf_counter() - t0) * 1000.0
    return _outcome_from_probe_record(
        record,
        challenge_nonce=challenge_nonce,
        prompt_scrubbed=prompt_scrubbed,
        total_latency_ms=total_ms,
        aborted_early=record.result_event.is_set(),
    )
