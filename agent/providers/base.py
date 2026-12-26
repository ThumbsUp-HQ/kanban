# Copyright 2026 Kanban Platform Contributors
"""Vendor-neutral LLM provider protocol, DTOs, and CLI runner contracts."""

from __future__ import annotations

import base64
import binascii
import json
from typing import (
    TYPE_CHECKING,
    Annotated,
    Any,
    Final,
    Literal,
    Protocol,
    TypeVar,
    runtime_checkable,
)

from pydantic import (
    AliasChoices,
    BaseModel,
    BeforeValidator,
    ConfigDict,
    Field,
    StrictInt,
    field_validator,
    model_validator,
)

from agent.providers.errors import (
    AllProvidersUnavailable,
    EgressDenied,
    ProviderError,
    ProviderHTTPError,
    ProviderPolicyError,
    ProviderProtocolError,
    ProviderRefusal,
    ProviderSafetyBlock,
    ProviderSchemaError,
    ProviderTimeout,
    ProviderUnavailable,
)
from kanban.ai_config.model_capabilities import (
    DEFAULT_FALLBACK_OLLAMA_CTX,
    MAX_CONTEXT_TOKENS_UPPER,
    MIN_CONTEXT_TOKENS_LOWER,
    TASK_REQUIREMENTS,
    TaskKind,
    TaskRequirements,
    evaluate_task_eligibility,
    get_task_requirements,
    is_embedding_model_name,
)

if TYPE_CHECKING:
    from collections.abc import AsyncIterator

__all__ = [
    "MAX_CHAT_IMAGES",
    "MAX_CONTEXT_TOKENS_UPPER",
    "MAX_IMAGE_BASE64_CHARS",
    "MAX_PROBE_TOOL_CALLS",
    "MAX_PROVIDER_TIMEOUT_S",
    "MAX_TOOL_CALLS_PER_TURN",
    "MAX_TTFT_DEADLINE_MS",
    "MAX_WIRE_TOOL_CALLS_PER_TURN",
    "MIN_CONTEXT_TOKENS_LOWER",
    "TASK_REQUIREMENTS",
    "AllProvidersUnavailable",
    "CLIRunRequest",
    "CLIRunResult",
    "CLIRunner",
    "ChatImage",
    "ChatMessage",
    "ChatToolCall",
    "ChatTurnRequest",
    "ChatTurnResponse",
    "CompletionRequest",
    "ContextProbingProvider",
    "DeadlineMillis",
    "EgressDenied",
    "EmbedBatchRequest",
    "EmittedToolCall",
    "HealthStatus",
    "LLMProvider",
    "ModelContextProfile",
    "ProviderError",
    "ProviderHTTPError",
    "ProviderPolicyError",
    "ProviderProtocolError",
    "ProviderRefusal",
    "ProviderSafetyBlock",
    "ProviderSchemaError",
    "ProviderTimeout",
    "ProviderUnavailable",
    "StreamChunk",
    "StructuredRequest",
    "StructuredResponse",
    "TaskKind",
    "TaskRequirements",
    "TimeoutSeconds",
    "ToolCallRequest",
    "ToolCallStep",
    "ToolCallingProvider",
    "ToolDefinition",
    "ToolProbeResult",
    "ToolProbingProvider",
    "build_wire_tool_call",
    "get_task_requirements",
    "reject_bool_timeout",
    "resolve_context_profile",
]

TModel = TypeVar("TModel", bound=BaseModel)

MAX_IMAGE_BASE64_CHARS: Final[int] = 7_000_000
MAX_CHAT_IMAGES: Final[int] = 16
MAX_TOOL_CALLS_PER_TURN: Final[int] = 16
MAX_WIRE_TOOL_CALLS_PER_TURN: Final[int] = 128
MAX_PROBE_TOOL_CALLS: Final[int] = 8
MAX_PROVIDER_TIMEOUT_S: Final[float] = 3600.0
MAX_TTFT_DEADLINE_MS: Final[int] = 3_600_000


def reject_bool_timeout(value: object) -> object:
    """Reject boolean inputs before Pydantic coerces True/False into 1/0."""
    if isinstance(value, bool):
        msg = "Timeout value must be numeric, not boolean"
        raise ValueError(msg)  # noqa: TRY004  # Pydantic BeforeValidator requires ValueError
    return value


TimeoutSeconds = Annotated[float, BeforeValidator(reject_bool_timeout)]
DeadlineMillis = Annotated[int, BeforeValidator(reject_bool_timeout)]
_MAX_TOTAL_IMAGE_BASE64_CHARS: Final[int] = 24_000_000
_MAX_BATCH_INPUTS: int = 64
_MAX_INPUT_CHARS: int = 8192

_FORBIDDEN_SHELL_BINARIES: frozenset[str] = frozenset(
    {
        "/bin/sh",
        "/bin/bash",
        "/usr/bin/sh",
        "/usr/bin/bash",
        "sh",
        "bash",
    }
)


class CompletionRequest(BaseModel):
    """Request DTO for streaming text completion."""

    model_config = ConfigDict(frozen=True, extra="forbid")

    model: str
    prompt: str
    suffix: str | None = None
    system_prompt: str | None = None
    temperature: float = Field(default=0.15, ge=0.0, le=2.0)
    max_output_tokens: int = Field(
        default=256,
        ge=1,
        le=32768,
        validation_alias=AliasChoices("max_output_tokens", "max_tokens"),
    )
    ttft_deadline_ms: DeadlineMillis | None = Field(default=None, ge=1, le=MAX_TTFT_DEADLINE_MS)
    metadata: dict[str, str] = Field(default_factory=dict)

    @property
    def max_tokens(self) -> int:
        """Return the maximum token budget for the completion."""
        return self.max_output_tokens


class StreamChunk(BaseModel):
    """Single token or delta emitted during completion streaming."""

    model_config = ConfigDict(frozen=True, extra="forbid")

    delta: str
    index: int = Field(ge=0)
    finish_reason: Literal["stop", "length", "tool_calls"] | None = None
    ttft_ms: float | None = None
    prompt_tokens: int | None = None
    completion_tokens: int | None = None


class ToolCallStep(BaseModel):
    """Audit step representing a tool invocation during structured execution."""

    model_config = ConfigDict(frozen=True, extra="forbid")

    tool: str
    args: dict[str, Any]
    result: dict[str, Any] | str | None = None


class StructuredRequest[TModel: BaseModel](BaseModel):
    """Request DTO for structured output parsed into a typed Pydantic model."""

    model_config = ConfigDict(frozen=True, extra="forbid", arbitrary_types_allowed=True)

    model: str
    prompt: str
    response_model: type[TModel]
    system_prompt: str | None = None
    temperature: float = Field(default=0.0, ge=0.0, le=2.0)
    max_output_tokens: int = Field(default=4096, ge=1, le=32768)
    num_ctx: StrictInt | None = Field(
        default=None, ge=MIN_CONTEXT_TOKENS_LOWER, le=MAX_CONTEXT_TOKENS_UPPER
    )
    think: bool | None = None
    ttft_deadline_ms: DeadlineMillis | None = Field(default=None, ge=1, le=MAX_TTFT_DEADLINE_MS)
    metadata: dict[str, str] = Field(default_factory=dict)

    @model_validator(mode="after")
    def _validate_num_ctx(self) -> StructuredRequest[TModel]:
        if self.num_ctx is not None and self.num_ctx <= self.max_output_tokens:
            msg = (
                f"num_ctx ({self.num_ctx}) must be greater than "
                f"max_output_tokens ({self.max_output_tokens})"
            )
            raise ValueError(msg)
        return self


class StructuredResponse[TModel: BaseModel](BaseModel):
    """Response DTO carrying typed structured output and execution telemetry."""

    model_config = ConfigDict(frozen=True, extra="forbid", arbitrary_types_allowed=True)

    parsed: TModel
    raw_json: str
    tool_trace: tuple[ToolCallStep, ...] = ()
    ttft_ms: float
    total_latency_ms: float
    prompt_tokens: int = 0
    completion_tokens: int = 0


class EmbedBatchRequest(BaseModel):
    """Request DTO for batch vector embeddings."""

    model_config = ConfigDict(frozen=True, extra="forbid")

    model: str
    inputs: tuple[str, ...]

    @field_validator("inputs", mode="before")
    @classmethod
    def _validate_inputs(cls, value: tuple[object, ...] | list[object]) -> tuple[str, ...]:
        tuple_val = tuple(value)
        if not (1 <= len(tuple_val) <= _MAX_BATCH_INPUTS):
            msg = f"inputs length must be between 1 and {_MAX_BATCH_INPUTS}, got {len(tuple_val)}"
            raise ValueError(msg)
        for idx, item in enumerate(tuple_val):
            if not isinstance(item, str):
                msg = f"input at index {idx} must be a string"
                raise ValueError(msg)  # noqa: TRY004  # ValueError mandated by KB-P0-12 spec
            if not (1 <= len(item) <= _MAX_INPUT_CHARS):
                msg = (
                    f"input at index {idx} length must be between 1 and {_MAX_INPUT_CHARS} "
                    f"characters, got {len(item)}"
                )
                raise ValueError(msg)
        return tuple(str(x) for x in tuple_val)


class HealthStatus(BaseModel):
    """Health status and latency report for an LLM provider."""

    model_config = ConfigDict(frozen=True, extra="forbid")

    ok: bool
    latency_ms: float
    models: tuple[str, ...] = ()
    detail: str | None = None


@runtime_checkable
class LLMProvider(Protocol):
    """Vendor-neutral LLM provider protocol."""

    @property
    def residency_tier(self) -> str:
        """Return data residency tier identifier (e.g. 'local', 'cloud', 'fixture')."""
        ...

    def stream_complete(self, req: CompletionRequest) -> AsyncIterator[StreamChunk]:
        """Stream token-by-token completion chunks."""
        ...

    async def generate_structured(
        self, req: StructuredRequest[TModel]
    ) -> StructuredResponse[TModel]:
        """Generate typed structured output parsed into req.response_model."""
        ...

    async def embed_batch(self, req: EmbedBatchRequest) -> list[list[float]]:
        """Generate batch vector embeddings."""
        ...

    async def health_probe(self) -> HealthStatus:
        """Probe upstream provider availability and health."""
        ...


class ToolDefinition(BaseModel):
    """Declared tool (function) the model may call; the name forms the call allowlist."""

    model_config = ConfigDict(frozen=True, extra="forbid")

    name: str
    description: str
    parameters: dict[str, Any]


class ChatToolCall(BaseModel):
    """Structured tool call emitted by the model (never parsed from free text)."""

    model_config = ConfigDict(frozen=True, extra="forbid")

    id: str | None = None
    name: str
    arguments: dict[str, Any]
    parse_error: str | None = None
    dropped_excess_count: int = 0


_MAX_WIRE_TOOL_NAME_CHARS: Final[int] = 128
_MAX_WIRE_TOOL_ARGS_BYTES: Final[int] = 64 * 1024


def build_wire_tool_call(  # noqa: PLR0911, PLR0913
    *,
    call_id: str | None,
    raw_name: object,
    raw_args: object,
    allowed: frozenset[str],
    provider_label: str,
    dropped_excess_count: int = 0,
) -> ChatToolCall:
    """Deserialize one wire tool call without raising on per-call schema or policy errors."""
    if not isinstance(raw_name, str) or not raw_name:
        return ChatToolCall(
            id=call_id,
            name="__invalid_tool_name__",
            arguments={},
            parse_error=f"PROTOCOL_ERROR: {provider_label} tool call missing tool name",
            dropped_excess_count=dropped_excess_count,
        )
    name = raw_name[:_MAX_WIRE_TOOL_NAME_CHARS]
    if name not in allowed:
        return ChatToolCall(
            id=call_id,
            name=name,
            arguments={},
            parse_error=f"TOOL_NOT_ALLOWED: {provider_label} tool call '{name}' is not declared",
            dropped_excess_count=dropped_excess_count,
        )
    args_obj: object = raw_args
    if isinstance(args_obj, str):
        if len(args_obj.encode("utf-8")) > _MAX_WIRE_TOOL_ARGS_BYTES:
            return ChatToolCall(
                id=call_id,
                name=name,
                arguments={},
                parse_error=(
                    f"TOOL_ARGS_TOO_LARGE: {provider_label} tool call arguments exceed 64 KiB"
                ),
                dropped_excess_count=dropped_excess_count,
            )
        try:
            args_obj = json.loads(args_obj) if args_obj.strip() else {}
        except json.JSONDecodeError:
            return ChatToolCall(
                id=call_id,
                name=name,
                arguments={},
                parse_error=(
                    f"PROTOCOL_ERROR: {provider_label} tool call arguments are malformed JSON"
                ),
                dropped_excess_count=dropped_excess_count,
            )
    if not isinstance(args_obj, dict):
        return ChatToolCall(
            id=call_id,
            name=name,
            arguments={},
            parse_error=f"PROTOCOL_ERROR: {provider_label} tool call arguments are not an object",
            dropped_excess_count=dropped_excess_count,
        )
    if len(json.dumps(args_obj).encode("utf-8")) > _MAX_WIRE_TOOL_ARGS_BYTES:
        return ChatToolCall(
            id=call_id,
            name=name,
            arguments={},
            parse_error=f"TOOL_ARGS_TOO_LARGE: {provider_label} tool call arguments exceed 64 KiB",
            dropped_excess_count=dropped_excess_count,
        )
    return ChatToolCall(
        id=call_id,
        name=name,
        arguments=args_obj,
        parse_error=None,
        dropped_excess_count=dropped_excess_count,
    )


class ChatImage(BaseModel):
    """Validated base64-encoded raster image attached to a chat message."""

    model_config = ConfigDict(frozen=True, extra="forbid")

    mime_type: Literal["image/png", "image/jpeg", "image/webp"]
    data_base64: str
    sha256: str | None = None
    width: int | None = Field(default=None, ge=1, le=8192)
    height: int | None = Field(default=None, ge=1, le=8192)
    source_path: str | None = Field(default=None, max_length=512)

    @field_validator("data_base64", mode="after")
    @classmethod
    def _validate_data_base64(cls, value: str) -> str:
        if not value or not value.isascii():
            msg = "data_base64 must be a non-empty ASCII base64 string"
            raise ValueError(msg)
        if len(value) > MAX_IMAGE_BASE64_CHARS:
            msg = (
                f"data_base64 length ({len(value)}) exceeds "
                f"MAX_IMAGE_BASE64_CHARS ({MAX_IMAGE_BASE64_CHARS})"
            )
            raise ValueError(msg)
        try:
            decoded = base64.b64decode(value, validate=True)
        except (ValueError, binascii.Error) as err:
            msg = "data_base64 must be valid base64"
            raise ValueError(msg) from err
        if not decoded:
            msg = "data_base64 decoded payload must not be empty"
            raise ValueError(msg)
        return value


class ChatMessage(BaseModel):
    """Single chat transcript message."""

    model_config = ConfigDict(frozen=True, extra="forbid")

    role: Literal["system", "user", "assistant", "tool"]
    content: str = ""
    images: tuple[ChatImage, ...] = ()
    thinking: str | None = None
    tool_calls: tuple[ChatToolCall, ...] = ()
    tool_name: str | None = None
    tool_call_id: str | None = None

    @model_validator(mode="after")
    def _validate_images_role(self) -> ChatMessage:
        if self.images and self.role in ("system", "assistant"):
            msg = f"images are not permitted on ChatMessage with role '{self.role}'"
            raise ValueError(msg)
        return self


class ChatTurnRequest(BaseModel):
    """Single multi-turn chat request, optionally with tools or a structured schema."""

    model_config = ConfigDict(frozen=True, extra="forbid", arbitrary_types_allowed=True)

    model: str
    messages: tuple[ChatMessage, ...]
    tools: tuple[ToolDefinition, ...] = ()
    response_model: type[BaseModel] | None = None
    temperature: float = 0.0
    max_output_tokens: int = 4096
    num_ctx: StrictInt | None = Field(
        default=None, ge=MIN_CONTEXT_TOKENS_LOWER, le=MAX_CONTEXT_TOKENS_UPPER
    )
    think: bool | None = None
    ttft_deadline_ms: DeadlineMillis | None = Field(default=None, ge=1, le=MAX_TTFT_DEADLINE_MS)
    metadata: dict[str, Any] = Field(default_factory=dict)

    @model_validator(mode="after")
    def _validate_turn_request(self) -> ChatTurnRequest:
        if self.num_ctx is not None and self.num_ctx <= self.max_output_tokens:
            msg = (
                f"num_ctx ({self.num_ctx}) must be greater than "
                f"max_output_tokens ({self.max_output_tokens})"
            )
            raise ValueError(msg)
        total_images = sum(len(m.images) for m in self.messages)
        if total_images > MAX_CHAT_IMAGES:
            msg = (
                f"Total images across messages ({total_images}) exceeds "
                f"MAX_CHAT_IMAGES ({MAX_CHAT_IMAGES})"
            )
            raise ValueError(msg)
        total_b64 = sum(len(img.data_base64) for m in self.messages for img in m.images)
        if total_b64 > _MAX_TOTAL_IMAGE_BASE64_CHARS:
            msg = f"Total image base64 length ({total_b64}) exceeds {_MAX_TOTAL_IMAGE_BASE64_CHARS}"
            raise ValueError(msg)
        return self


class ChatTurnResponse(BaseModel):
    """Result of one chat turn with telemetry."""

    model_config = ConfigDict(frozen=True, extra="forbid")

    message: ChatMessage
    raw_content: str
    done_reason: str | None
    ttft_ms: float
    total_latency_ms: float
    prompt_tokens: int
    completion_tokens: int
    malformed_retries: int = Field(default=0, ge=0)


@runtime_checkable
class ToolCallingProvider(Protocol):
    """Provider supporting multi-turn tool-calling chat."""

    async def chat_turn(self, req: ChatTurnRequest) -> ChatTurnResponse:
        """Execute one chat turn; tool calls come only from structured fields."""
        ...


class ToolCallRequest(BaseModel):
    """Request DTO for single-turn streaming tool-call probing with early abort."""

    model_config = ConfigDict(frozen=True, extra="forbid")

    model: str
    prompt: str
    tools: tuple[ToolDefinition, ...] = Field(min_length=1)
    system_prompt: str | None = None
    temperature: float = Field(default=0.0, ge=0.0, le=2.0)
    max_output_tokens: int = Field(default=256, ge=1, le=256)
    num_ctx: StrictInt | None = Field(
        default=None, ge=MIN_CONTEXT_TOKENS_LOWER, le=MAX_CONTEXT_TOKENS_UPPER
    )
    think: bool | None = None
    ttft_deadline_ms: DeadlineMillis | None = Field(default=None, ge=1, le=MAX_TTFT_DEADLINE_MS)
    metadata: dict[str, str] = Field(default_factory=dict)

    @model_validator(mode="after")
    def _validate_num_ctx(self) -> ToolCallRequest:
        if self.num_ctx is not None and self.num_ctx <= self.max_output_tokens:
            msg = (
                f"num_ctx ({self.num_ctx}) must be greater than "
                f"max_output_tokens ({self.max_output_tokens})"
            )
            raise ValueError(msg)
        return self


class EmittedToolCall(BaseModel):
    """Single structured tool call emitted by a provider during a probe."""

    model_config = ConfigDict(frozen=True, extra="forbid")

    id: str | None = None
    name: str
    arguments: dict[str, Any] = Field(default_factory=dict)


class ToolProbeResult(BaseModel):
    """Result DTO of a single-turn streaming tool-call probe."""

    model_config = ConfigDict(frozen=True, extra="forbid")

    tool_calls: tuple[EmittedToolCall, ...] = ()
    aborted_early: bool = False
    ttft_ms: float | None = None
    total_latency_ms: float
    prompt_tokens: int = 0
    completion_tokens: int = 0
    raw_content: str = ""
    done_reason: str | None = None


@runtime_checkable
class ToolProbingProvider(Protocol):
    """Provider supporting single-turn streaming tool-call probing with early abort."""

    async def probe_tool_call(self, req: ToolCallRequest) -> ToolProbeResult:
        """Stream one turn with declared tools and abort immediately on first tool call."""
        ...


class CLIRunRequest(BaseModel):
    """Request DTO for executing zero-shell CLI pipe harnesses."""

    model_config = ConfigDict(frozen=True, extra="forbid")

    argv: tuple[str, ...]
    stdin_bytes: bytes
    timeout_s: float = 30.0
    env_keys: tuple[str, ...] = ()

    @field_validator("argv", mode="before")
    @classmethod
    def _coerce_argv(cls, value: tuple[str, ...] | list[str]) -> tuple[str, ...]:
        return tuple(value)

    @model_validator(mode="after")
    def _validate_cli_request(self) -> CLIRunRequest:
        if not self.argv:
            msg = "argv must not be empty"
            raise ValueError(msg)
        head = self.argv[0].strip().lower()
        if head in _FORBIDDEN_SHELL_BINARIES:
            msg = f"Shell wrapper '{head}' is forbidden; direct zero-shell execution required"
            raise ValueError(msg)
        if "-c" in self.argv:
            msg = "Shell invocation with '-c' wrapper is forbidden"
            raise ValueError(msg)
        return self


class CLIRunResult(BaseModel):
    """Result DTO of a completed zero-shell CLI invocation."""

    model_config = ConfigDict(frozen=True, extra="forbid")

    stdout: bytes
    stderr: bytes
    exit_code: int
    duration_ms: float


@runtime_checkable
class CLIRunner(Protocol):
    """Zero-shell CLI harness protocol for transition helpers."""

    async def run(self, req: CLIRunRequest) -> CLIRunResult:
        """Execute a CLI request returning raw stdout, stderr, and exit code."""
        ...


class ModelContextProfile(BaseModel):
    """Resolved hardware-aware context window, output ceiling, and task eligibility profile."""

    model_config = ConfigDict(frozen=True, extra="forbid")

    provider_kind: str
    backend_flavor: str = "unknown"
    model: str
    native_max_ctx_tokens: int | None = None
    slot_ctx_tokens: int | None = None
    max_output_tokens: int | None = None
    effective_ctx_tokens: int
    effective_max_output_tokens: int
    send_explicit_num_ctx: bool = False
    supports_tools: bool | None = None
    supports_vision: bool | None = None
    supports_thinking: bool | None = None
    is_embedding: bool = False
    cpu_spill_detected: bool = False
    source: str = "default"
    user_cap_tokens: int | None = None
    info_params_num_ctx: int | None = None
    eligible_for_task: bool = True
    ineligible_reason_code: str | None = None
    ineligible_reason: str | None = None
    probed_at: float = 0.0


@runtime_checkable
class ContextProbingProvider(Protocol):
    """Provider supporting hardware-aware context profile resolution."""

    async def resolve_context_profile(
        self,
        model: str,
        *,
        user_cap: int | None = None,
        task_kind: TaskKind = "agent_gate",
    ) -> ModelContextProfile:
        """Probe or compute ModelContextProfile for model and task_kind."""
        ...


async def resolve_context_profile(
    provider: object,
    model: str,
    *,
    user_cap: int | None = None,
    task_kind: TaskKind = "agent_gate",
) -> ModelContextProfile:
    """Resolve ModelContextProfile via provider hook, with safe fallback for fixtures/mocks."""
    resolver_fn = getattr(provider, "resolve_context_profile", None)
    if callable(resolver_fn):
        return await resolver_fn(model, user_cap=user_cap, task_kind=task_kind)  # type: ignore[no-any-return]

    from agent.harnesses.context_compressor import compute_context_budgets  # noqa: PLC0415

    residency = str(getattr(provider, "residency_tier", "unknown") or "unknown")
    is_embed = is_embedding_model_name(model)
    fallback_ctx = (
        min(DEFAULT_FALLBACK_OLLAMA_CTX, user_cap) if user_cap else DEFAULT_FALLBACK_OLLAMA_CTX
    )
    budget = compute_context_budgets(fallback_ctx)
    eligible, reason_code, reason = evaluate_task_eligibility(
        model=model,
        task_kind=task_kind,
        is_embedding=is_embed,
        supports_tools=None,
        effective_ctx_tokens=fallback_ctx,
        max_output_tokens=None,
        ctx_known=False,
    )
    return ModelContextProfile(
        provider_kind=residency,
        backend_flavor=residency,
        model=model,
        effective_ctx_tokens=fallback_ctx,
        effective_max_output_tokens=budget.effective_max_output_tokens,
        send_explicit_num_ctx=False,
        is_embedding=is_embed,
        source="fallback",
        user_cap_tokens=user_cap,
        eligible_for_task=eligible,
        ineligible_reason_code=reason_code,
        ineligible_reason=reason,
    )
