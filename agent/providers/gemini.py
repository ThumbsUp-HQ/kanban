# Copyright 2026 Kanban Platform Contributors
"""GeminiProvider adapter implementing LLMProvider protocol over google-genai."""

from __future__ import annotations

import asyncio
import base64
import contextlib
import ipaddress
import json
import logging
import re
import time
from dataclasses import dataclass
from typing import TYPE_CHECKING, Any, Final, Literal, TypeVar, cast
from urllib.parse import urlsplit

import httpx
from google import genai
from google.genai import errors, types
from pydantic import BaseModel, ConfigDict, Field, HttpUrl, SecretStr, StrictInt, model_validator

from agent.harnesses.context_compressor import compute_context_budgets
from agent.providers.base import (
    MAX_CONTEXT_TOKENS_UPPER,
    MAX_PROBE_TOOL_CALLS,
    MAX_PROVIDER_TIMEOUT_S,
    MAX_TOOL_CALLS_PER_TURN,
    MAX_WIRE_TOOL_CALLS_PER_TURN,
    MIN_CONTEXT_TOKENS_LOWER,
    ChatMessage,
    ChatToolCall,
    ChatTurnRequest,
    ChatTurnResponse,
    CompletionRequest,
    EmbedBatchRequest,
    EmittedToolCall,
    HealthStatus,
    LLMProvider,
    ModelContextProfile,
    StreamChunk,
    StructuredRequest,
    StructuredResponse,
    TaskKind,
    TimeoutSeconds,
    ToolCallingProvider,
    ToolCallRequest,
    ToolProbeResult,
    ToolProbingProvider,
    build_wire_tool_call,
)
from agent.providers.errors import (
    ProviderHTTPError,
    ProviderPolicyError,
    ProviderProtocolError,
    ProviderSafetyBlock,
    ProviderSchemaError,
    ProviderTimeout,
)
from agent.providers.net_guard import (
    EgressPolicy,
    build_pinned_transport,
    unwrap_provider_error,
)
from agent.providers.openai_provider import enforce_response_cap
from agent.providers.schema_utils import (
    clean_gemini_schema,
    extract_first_json_object,
    strip_think_tags,
)
from kanban.ai_config.model_capabilities import (
    ParsedModelMetadata,
    evaluate_task_eligibility,
    is_embedding_model_name,
    parse_gemini_model_entry,
)
from kanban.ai_config.net_guard import (
    is_hard_denied,
    is_local_or_private_ip,
    is_private_lan_hostname,
)
from kanban.security.scrubber import scrub_text

if TYPE_CHECKING:
    from collections.abc import AsyncIterator, Sequence
    from ipaddress import IPv4Network, IPv6Network

    from google.auth.credentials import Credentials

    from agent.providers.net_guard import Resolver

__all__ = [
    "DEFAULT_SAFETY_SETTINGS",
    "GeminiProvider",
    "GeminiSettings",
    "SafetySetting",
    "clear_gemini_probe_cache",
    "infer_gemini_mode",
    "is_ai_studio_base_url",
    "is_vertex_aiplatform_base_url",
]

TModel = TypeVar("TModel", bound=BaseModel)

_VERTEX_REGIONAL_HOST_RE: Final[re.Pattern[str]] = re.compile(
    r"^[a-z0-9-]+-aiplatform\.googleapis\.com\Z"
)


def is_ai_studio_base_url(url: object) -> bool:
    """Return True if url is an http(s) URL with exact host generativelanguage.googleapis.com."""
    if url is None:
        return False
    raw = str(url).strip()
    if not raw:
        return False
    try:
        parsed = urlsplit(raw)
    except ValueError:
        return False
    if parsed.scheme.lower() not in {"http", "https"}:
        return False
    return (parsed.hostname or "").lower() == "generativelanguage.googleapis.com"


def is_vertex_aiplatform_base_url(url: object) -> bool:
    """Return True if url is an http(s) URL pointing to Vertex AI aiplatform.googleapis.com."""
    if url is None:
        return False
    raw = str(url).strip()
    if not raw:
        return False
    try:
        parsed = urlsplit(raw)
    except ValueError:
        return False
    if parsed.scheme.lower() not in {"http", "https"}:
        return False
    host = (parsed.hostname or "").lower()
    return host == "aiplatform.googleapis.com" or bool(_VERTEX_REGIONAL_HOST_RE.fullmatch(host))


def infer_gemini_mode(
    api_key: object,
    base_url: object,
) -> Literal["vertex_express", "ai_studio_paid"]:
    """Infer Gemini auth mode from AQ. key prefix and validated Vertex AI host."""
    if (
        isinstance(api_key, str)
        and api_key.startswith("AQ.")
        and is_vertex_aiplatform_base_url(base_url)
    ):
        return "vertex_express"
    return "ai_studio_paid"


_MAX_BATCH_SIZE: int = 64
_MAX_INPUT_CHARS: int = 8192
_MAX_TOOL_CALLS: Final[int] = MAX_TOOL_CALLS_PER_TURN
_MAX_TOOL_ARGS_BYTES: int = 64 * 1024
_MAX_ERROR_CHARS: int = 512
_HTTP_REDIRECT_MIN: int = 300
_HTTP_REDIRECT_MAX: int = 400
_PROBE_CACHE_TTL_S: Final[float] = 300.0
_DEFAULT_GEMINI_INPUT_LIMIT: Final[int] = 1_048_576
_DEFAULT_GEMINI_OUTPUT_LIMIT: Final[int] = 65_536
logger = logging.getLogger(__name__)


@dataclass(frozen=True, slots=True)
class _GeminiRawProbe:
    metadata: ParsedModelMetadata
    ctx_known: bool
    probed_at: float


_GLOBAL_GEMINI_PROBE_CACHE: dict[tuple[str, str], _GeminiRawProbe] = {}


def clear_gemini_probe_cache() -> None:
    """Clear the module-level 300s TTL Gemini model metadata cache."""
    _GLOBAL_GEMINI_PROBE_CACHE.clear()


def _check_custom_base_url(base_url: HttpUrl | None) -> None:
    """Reject metadata/link-local targets and cleartext non-local custom base URLs."""
    if base_url is None:
        return
    host = (base_url.host or "").strip("[]").rstrip(".").lower()
    try:
        ip: ipaddress.IPv4Address | ipaddress.IPv6Address | None = ipaddress.ip_address(host)
    except ValueError:
        ip = None
    if ip is not None and is_hard_denied(ip):
        msg = f"base_url targets a denied address '{host}'"
        raise ProviderPolicyError(msg, code="BASE_URL_DENIED")
    local = is_local_or_private_ip(ip) if ip is not None else is_private_lan_hostname(host)
    if base_url.scheme != "https" and not local:
        msg = "base_url must use HTTPS unless targeting loopback or private LAN"
        raise ProviderPolicyError(msg, code="BASE_URL_DENIED")


def _contents_from_messages(  # noqa: C901
    messages: tuple[ChatMessage, ...],
) -> tuple[str | None, list[types.Content]]:
    """Map ChatMessages to (system_instruction, contents) coalescing consecutive user turns."""
    system: list[str] = []
    contents: list[types.Content] = []
    names: dict[str, str] = {}

    def add(role: str, parts: list[types.Part]) -> None:
        if contents and contents[-1].role == role == "user":
            contents[-1].parts = [*(contents[-1].parts or []), *parts]
        else:
            contents.append(types.Content(role=role, parts=parts))

    for m in messages:
        if m.role == "system":
            system.append(m.content)
        elif m.role == "user":
            user_parts: list[types.Part] = []
            if m.content or not m.images:
                user_parts.append(types.Part.from_text(text=m.content))
            user_parts.extend(
                types.Part.from_bytes(
                    data=base64.b64decode(img.data_base64),
                    mime_type=img.mime_type,
                )
                for img in m.images
            )
            add("user", user_parts)
        elif m.role == "assistant":
            parts: list[types.Part] = []
            if m.content:
                parts.append(types.Part.from_text(text=m.content))
            for tc in m.tool_calls:
                if tc.id:
                    names[tc.id] = tc.name
                parts.append(
                    types.Part(
                        function_call=types.FunctionCall(
                            id=tc.id, name=tc.name, args=dict(tc.arguments)
                        )
                    )
                )
            if parts:
                add("model", parts)
        else:
            name = m.tool_name or names.get(m.tool_call_id or "", "") or "tool"
            tool_parts: list[types.Part] = [
                types.Part(
                    function_response=types.FunctionResponse(
                        id=m.tool_call_id, name=name, response={"result": m.content}
                    )
                )
            ]
            tool_parts.extend(
                types.Part.from_bytes(
                    data=base64.b64decode(img.data_base64),
                    mime_type=img.mime_type,
                )
                for img in m.images
            )
            add("user", tool_parts)
    return ("\n\n".join(system) or None), contents


def _extract_function_calls(parts: list[types.Part], allowed: frozenset[str]) -> list[ChatToolCall]:
    """Extract structured function_call parts without throwing on per-call schema/policy errors."""
    found = [p.function_call for p in parts if p.function_call is not None]
    dropped = max(0, len(found) - MAX_WIRE_TOOL_CALLS_PER_TURN)
    items = found[:MAX_WIRE_TOOL_CALLS_PER_TURN]
    calls: list[ChatToolCall] = []
    for idx, fc in enumerate(items):
        excess = dropped if idx == len(items) - 1 else 0
        raw_args = fc.args if fc.args is not None else {}
        calls.append(
            build_wire_tool_call(
                call_id=fc.id if isinstance(fc.id, str) else None,
                raw_name=fc.name,
                raw_args=raw_args,
                allowed=allowed,
                provider_label="Gemini",
                dropped_excess_count=excess,
            )
        )
    return calls


class SafetySetting(BaseModel):
    """Explicit content safety threshold configuration for harm categories."""

    model_config = ConfigDict(frozen=True, extra="forbid")

    category: str
    threshold: str


DEFAULT_SAFETY_SETTINGS: tuple[SafetySetting, ...] = (
    SafetySetting(
        category="HARM_CATEGORY_HARASSMENT",
        threshold="BLOCK_MEDIUM_AND_ABOVE",
    ),
    SafetySetting(
        category="HARM_CATEGORY_HATE_SPEECH",
        threshold="BLOCK_MEDIUM_AND_ABOVE",
    ),
    SafetySetting(
        category="HARM_CATEGORY_SEXUALLY_EXPLICIT",
        threshold="BLOCK_MEDIUM_AND_ABOVE",
    ),
    SafetySetting(
        category="HARM_CATEGORY_DANGEROUS_CONTENT",
        threshold="BLOCK_MEDIUM_AND_ABOVE",
    ),
)


class GeminiSettings(BaseModel):
    """Configuration settings for Gemini provider supporting Vertex AI and AI Studio."""

    model_config = ConfigDict(frozen=True, extra="forbid")

    mode: Literal["vertex", "ai_studio_paid", "vertex_express"]
    base_url: HttpUrl | None = None
    api_key: SecretStr | None = None
    vertex_project: str | None = None
    vertex_location: str | None = None
    allowed_vertex_regions: tuple[str, ...] = ("europe-west4", "us-central1")
    model_allowlist: tuple[str, ...] = (
        "gemini-2.5-flash-lite",
        "gemini-2.5-flash",
        "gemini-2.5-pro",
        "text-embedding-004",
    )
    safety_settings: tuple[SafetySetting, ...] = DEFAULT_SAFETY_SETTINGS
    timeout_s: TimeoutSeconds = Field(
        default=30.0, ge=1.0, le=MAX_PROVIDER_TIMEOUT_S, allow_inf_nan=False
    )
    max_context_tokens: StrictInt | None = Field(
        default=None, ge=MIN_CONTEXT_TOKENS_LOWER, le=MAX_CONTEXT_TOKENS_UPPER
    )

    def _validate_ai_studio(self) -> None:
        if not self.api_key or not self.api_key.get_secret_value().strip():
            msg = "api_key is required when mode is 'ai_studio_paid'"
            raise ValueError(msg)
        if self.vertex_project is not None or self.vertex_location is not None:
            msg = "vertex_project and vertex_location are forbidden when mode is 'ai_studio_paid'"
            raise ValueError(msg)

    def _validate_vertex(self) -> None:
        if self.api_key is not None:
            msg = "api_key is forbidden when mode is 'vertex'"
            raise ValueError(msg)
        if not self.vertex_project or not self.vertex_project.strip():
            msg = "vertex_project is required when mode is 'vertex'"
            raise ValueError(msg)
        if not self.vertex_location or not self.vertex_location.strip():
            msg = "vertex_location is required when mode is 'vertex'"
            raise ValueError(msg)
        if not self.allowed_vertex_regions:
            msg = "allowed_vertex_regions must contain at least one region"
            raise ValueError(msg)

        lowered_allowed = tuple(r.lower() for r in self.allowed_vertex_regions)
        if "global" in lowered_allowed or self.vertex_location.lower() == "global":
            msg = "'global' region is rejected for Vertex AI; regional pinning required"
            raise ValueError(msg)

        if self.vertex_location not in self.allowed_vertex_regions:
            msg = (
                f"vertex_location '{self.vertex_location}' is not permitted; "
                f"must be one of {self.allowed_vertex_regions}"
            )
            raise ValueError(msg)

    @model_validator(mode="after")
    def validate_gemini_settings(self) -> GeminiSettings:  # noqa: C901
        """Enforce strict isolation between Vertex and AI Studio and validate regions."""
        if not self.model_allowlist:
            msg = "model_allowlist must contain at least one model"
            raise ValueError(msg)

        if self.base_url is not None:
            if self.base_url.username or self.base_url.password:
                msg = "base_url must not contain userinfo"
                raise ValueError(msg)
            if self.base_url.query:
                msg = "base_url must not contain query parameters"
                raise ValueError(msg)
            if self.base_url.fragment:
                msg = "base_url must not contain fragment"
                raise ValueError(msg)

        if self.mode == "ai_studio_paid":
            self._validate_ai_studio()
        elif self.mode == "vertex_express":
            if not self.api_key or not self.api_key.get_secret_value().strip():
                msg = "api_key is required when mode is 'vertex_express'"
                raise ValueError(msg)
            if self.vertex_project is not None:
                msg = "vertex_project is forbidden when mode is 'vertex_express'"
                raise ValueError(msg)
            if (
                self.vertex_location is not None
                and self.vertex_location not in self.allowed_vertex_regions
            ):
                msg = (
                    f"vertex_location '{self.vertex_location}' is not permitted; "
                    f"must be one of {self.allowed_vertex_regions}"
                )
                raise ValueError(msg)
        else:
            self._validate_vertex()

        return self


class GeminiProvider(LLMProvider, ToolCallingProvider, ToolProbingProvider):
    """Google Gemini LLM provider adapter wrapping google-genai SDK."""

    def __init__(  # noqa: PLR0913
        self,
        settings: GeminiSettings,
        *,
        transport: httpx.AsyncBaseTransport | None = None,
        credentials: Credentials | None = None,
        resolver: Resolver | None = None,
        allowed_cidrs: Sequence[IPv4Network | IPv6Network] | None = None,
        allow_private_ips: bool | None = None,
    ) -> None:
        """Initialize provider with settings, pinned HTTP transport, and credentials."""
        self._settings = settings
        self._resolver: Resolver | None = resolver
        self._has_custom_transport = transport is not None
        self._probe_cache: dict[tuple[str, str], _GeminiRawProbe] = {}

        effective_transport = build_pinned_transport(
            raw_base_url=str(settings.base_url) if settings.base_url is not None else None,
            transport=transport,
            resolver=resolver,
            resolver_getter=lambda: self._resolver,
            policy=EgressPolicy(
                allowed_cidrs=allowed_cidrs,
                allow_private_ips=allow_private_ips,
            ),
        )
        async_client_args: dict[str, object] = {
            "trust_env": False,
            "follow_redirects": False,
            "event_hooks": {"response": [enforce_response_cap]},
        }
        if effective_transport is not None:
            async_client_args["transport"] = effective_transport

        api_key_val = settings.api_key.get_secret_value() if settings.api_key else None
        base_url_str = str(settings.base_url).lower() if settings.base_url is not None else ""
        is_ai_studio_url = is_ai_studio_base_url(settings.base_url)
        is_vertex_express = (settings.mode == "vertex_express" and not is_ai_studio_url) or (
            api_key_val is not None
            and api_key_val.startswith("AQ.")
            and is_vertex_aiplatform_base_url(settings.base_url)
        )
        self._is_vertex_express = is_vertex_express

        api_version = (
            "v1beta"
            if (
                api_key_val
                and api_key_val.startswith("AQ.")
                and (is_ai_studio_url or not base_url_str)
            )
            else None
        )

        effective_base_url = (
            str(settings.base_url)
            if settings.base_url is not None
            else (
                "https://generativelanguage.googleapis.com"
                if (api_key_val and api_key_val.startswith("AQ.") and not is_vertex_express)
                else None
            )
        )

        http_options = types.HttpOptions(
            base_url=effective_base_url,
            api_version=api_version,
            timeout=int(settings.timeout_s * 1000),
            async_client_args=async_client_args,
        )

        if settings.mode == "vertex":
            self._client = genai.Client(
                vertexai=True,
                project=settings.vertex_project,
                location=settings.vertex_location,
                credentials=credentials,
                http_options=http_options,
            )
        elif is_vertex_express:
            self._client = genai.Client(
                vertexai=True,
                api_key=api_key_val,
                location=settings.vertex_location or "us-central1",
                http_options=http_options,
            )
        else:
            self._client = genai.Client(
                api_key=api_key_val,
                http_options=http_options,
            )

    @property
    def residency_tier(self) -> str:
        """Return data residency tier identifier."""
        if self._settings.mode == "vertex":
            return f"gemini-vertex:{self._settings.vertex_location}"
        if self._is_vertex_express:
            loc = self._settings.vertex_location or "us-central1"
            return f"gemini-vertex-express:{loc}"
        return "gemini-ai-studio-paid"

    def __repr__(self) -> str:
        """Return safe string representation without leaking secrets."""
        return (
            f"GeminiProvider(mode={self._settings.mode!r}, residency_tier={self.residency_tier!r})"
        )

    def __str__(self) -> str:
        """Return concise provider string identifier."""
        return f"GeminiProvider[{self.residency_tier}]"

    def _cache_store(self) -> dict[tuple[str, str], _GeminiRawProbe]:
        if getattr(self, "_has_custom_transport", False):
            return self._probe_cache
        return _GLOBAL_GEMINI_PROBE_CACHE

    def _base_cache_key(self) -> str:
        if self._settings.base_url is not None:
            return str(self._settings.base_url).rstrip("/")
        return f"gemini:{self._settings.mode}:{self._settings.vertex_location or 'default'}"

    def _effective_user_cap(self, user_cap: int | None = None) -> int | None:
        cfg_cap: int | None = self._settings.max_context_tokens
        if user_cap is not None and cfg_cap is not None:
            return min(user_cap, cfg_cap)
        return user_cap if user_cap is not None else cfg_cap

    async def resolve_context_profile(
        self,
        model: str,
        *,
        user_cap: int | None = None,
        task_kind: TaskKind = "agent_gate",
    ) -> ModelContextProfile:
        """Probe google-genai models.get and compute ModelContextProfile (never emits num_ctx)."""
        cache = self._cache_store()
        cache_key = (self._base_cache_key(), model)
        now = time.monotonic()
        raw = cache.get(cache_key)
        if raw is None or (now - raw.probed_at) >= _PROBE_CACHE_TTL_S:
            meta = ParsedModelMetadata(
                model_id=model,
                backend_flavor="gemini",
                native_max_ctx_tokens=_DEFAULT_GEMINI_INPUT_LIMIT,
                max_output_tokens=_DEFAULT_GEMINI_OUTPUT_LIMIT,
                supports_tools=None if is_embedding_model_name(model) else True,
                is_embedding=is_embedding_model_name(model),
            )
            ctx_known = False
            try:
                model_obj = await self._client.aio.models.get(model=model)
                parsed = parse_gemini_model_entry(model_obj, model_id=model)
                if parsed.native_max_ctx_tokens is not None or parsed.max_output_tokens is not None:
                    meta = parsed
                    ctx_known = parsed.native_max_ctx_tokens is not None
                elif parsed.is_embedding:
                    meta = parsed
            except Exception:
                logger.debug("Gemini models.get probe failed for %s", model, exc_info=True)
            raw = _GeminiRawProbe(metadata=meta, ctx_known=ctx_known, probed_at=now)
            cache[cache_key] = raw

        meta = raw.metadata
        cap = self._effective_user_cap(user_cap)
        raw_ctx = meta.native_max_ctx_tokens or _DEFAULT_GEMINI_INPUT_LIMIT
        effective_ctx = min(raw_ctx, cap) if cap is not None else raw_ctx
        budget = compute_context_budgets(
            effective_ctx, model_max_output_tokens=meta.max_output_tokens
        )
        eligible, reason_code, reason = evaluate_task_eligibility(
            model=model,
            task_kind=task_kind,
            is_embedding=meta.is_embedding,
            supports_tools=meta.supports_tools,
            effective_ctx_tokens=effective_ctx,
            max_output_tokens=meta.max_output_tokens,
            ctx_known=raw.ctx_known or (cap is not None),
        )
        return ModelContextProfile(
            provider_kind="gemini",
            backend_flavor="gemini",
            model=model,
            native_max_ctx_tokens=meta.native_max_ctx_tokens,
            max_output_tokens=meta.max_output_tokens,
            effective_ctx_tokens=effective_ctx,
            effective_max_output_tokens=budget.effective_max_output_tokens,
            send_explicit_num_ctx=False,
            supports_tools=meta.supports_tools,
            is_embedding=meta.is_embedding,
            source="gemini" if raw.ctx_known else ("user_cap" if cap is not None else "default"),
            user_cap_tokens=cap,
            eligible_for_task=eligible,
            ineligible_reason_code=reason_code,
            ineligible_reason=reason,
            probed_at=raw.probed_at,
        )

    def _assert_task_eligible(self, model: str, *, task_kind: TaskKind) -> None:
        if is_embedding_model_name(model):
            msg = f"Model '{model}' is an embedding model and cannot execute {task_kind}"
            raise ProviderPolicyError(msg, code="MODEL_INELIGIBLE_FOR_TASK")
        cached = self._cache_store().get((self._base_cache_key(), model))
        if cached is not None and (time.monotonic() - cached.probed_at) < _PROBE_CACHE_TTL_S:
            meta = cached.metadata
            cap = self._effective_user_cap()
            raw_ctx = meta.native_max_ctx_tokens or _DEFAULT_GEMINI_INPUT_LIMIT
            eff = min(raw_ctx, cap) if cap is not None else raw_ctx
            eligible, _code, reason = evaluate_task_eligibility(
                model=model,
                task_kind=task_kind,
                is_embedding=meta.is_embedding,
                supports_tools=meta.supports_tools,
                effective_ctx_tokens=eff,
                max_output_tokens=meta.max_output_tokens,
                ctx_known=cached.ctx_known or (cap is not None),
            )
            if not eligible:
                raise ProviderPolicyError(
                    reason or f"Model '{model}' is ineligible for {task_kind}",
                    code="MODEL_INELIGIBLE_FOR_TASK",
                )

    def _build_safety_settings(self) -> list[types.SafetySetting]:
        """Convert configured safety settings to google-genai SDK models."""
        return [
            types.SafetySetting(
                category=types.HarmCategory(s.category),
                threshold=types.HarmBlockThreshold(s.threshold),
            )
            for s in self._settings.safety_settings
        ]

    def _redact(self, message: str) -> str:
        """Redact configured API key if present in string message."""
        if self._settings.api_key is not None:
            message = message.replace(self._settings.api_key.get_secret_value(), "[REDACTED]")
        return scrub_text(message)[:_MAX_ERROR_CHARS]

    def _translate_error(self, exc: Exception) -> Exception:  # noqa: PLR0911
        """Map upstream SDK and network exceptions to typed ProviderError instances."""
        unwrapped = unwrap_provider_error(exc)
        if unwrapped is not None:
            return unwrapped
        if isinstance(exc, (httpx.TimeoutException, TimeoutError)):
            return ProviderTimeout(self._redact(str(exc)))
        if isinstance(exc, errors.APIError):
            status = int(exc.code) if exc.code else 500
            if _HTTP_REDIRECT_MIN <= status < _HTTP_REDIRECT_MAX:
                return ProviderProtocolError(
                    f"Redirect refused ({status})", code="REDIRECT_REFUSED"
                )
            msg = exc.message or str(exc)
            return ProviderHTTPError(self._redact(msg), status=status)
        if isinstance(exc, httpx.HTTPStatusError):
            if _HTTP_REDIRECT_MIN <= exc.response.status_code < _HTTP_REDIRECT_MAX:
                return ProviderProtocolError("Redirect refused", code="REDIRECT_REFUSED")
            return ProviderHTTPError(
                self._redact(str(exc)),
                status=exc.response.status_code,
            )
        return ProviderProtocolError(self._redact(f"Unexpected provider error: {exc}"))

    def _check_safety(self, response: types.GenerateContentResponse) -> None:
        """Verify prompt feedback and candidates against safety triggers."""
        if response.prompt_feedback and response.prompt_feedback.block_reason:
            msg = f"Prompt blocked by safety filters: {response.prompt_feedback.block_reason}"
            raise ProviderSafetyBlock(msg)

        if response.candidates:
            candidate = response.candidates[0]
            fr_val = getattr(candidate.finish_reason, "value", candidate.finish_reason)
            if fr_val == "SAFETY" or candidate.finish_reason == types.FinishReason.SAFETY:
                ratings_str = str(candidate.safety_ratings)
                msg = f"Generation blocked by safety filters: {ratings_str}"
                raise ProviderSafetyBlock(msg)

    def _extract_chunk(
        self,
        chunk: types.GenerateContentResponse,
        t0: float,
        chunk_idx: int,
    ) -> StreamChunk:
        """Extract typed StreamChunk from google-genai response chunk."""
        self._check_safety(chunk)

        delta = ""
        if chunk.candidates and chunk.candidates[0].content:
            parts = chunk.candidates[0].content.parts or []
            for part in parts:
                if part.text:
                    delta += part.text
        elif getattr(chunk, "text", None):
            delta = chunk.text or ""

        mapped_finish_reason: Literal["stop", "length", "tool_calls"] | None = None
        if chunk.candidates and chunk.candidates[0].finish_reason:
            fr = chunk.candidates[0].finish_reason
            fr_str = getattr(fr, "value", str(fr)).upper()
            if fr_str == "STOP" or fr == types.FinishReason.STOP:
                mapped_finish_reason = "stop"
            elif fr_str in ("MAX_TOKENS", "LENGTH") or fr == types.FinishReason.MAX_TOKENS:
                mapped_finish_reason = "length"

        prompt_tokens: int | None = None
        completion_tokens: int | None = None
        if chunk.usage_metadata is not None:
            prompt_tokens = chunk.usage_metadata.prompt_token_count
            completion_tokens = chunk.usage_metadata.candidates_token_count

        ttft_ms = ((time.monotonic() - t0) * 1000.0) if chunk_idx == 0 else None

        return StreamChunk(
            delta=delta,
            index=chunk_idx,
            finish_reason=mapped_finish_reason,
            ttft_ms=ttft_ms,
            prompt_tokens=prompt_tokens,
            completion_tokens=completion_tokens,
        )

    async def stream_complete(self, req: CompletionRequest) -> AsyncIterator[StreamChunk]:
        """Stream token-by-token completion chunks from Gemini."""
        if req.model not in self._settings.model_allowlist:
            msg = f"Model '{req.model}' is not in allowed models: {self._settings.model_allowlist}"
            raise ProviderPolicyError(msg, code="MODEL_NOT_ALLOWED")
        _check_custom_base_url(self._settings.base_url)

        config = types.GenerateContentConfig(
            temperature=req.temperature,
            max_output_tokens=req.max_output_tokens,
            safety_settings=self._build_safety_settings(),
            system_instruction=req.system_prompt or None,
        )

        t0 = time.monotonic()
        chunk_idx = 0

        try:
            stream = await self._client.aio.models.generate_content_stream(
                model=req.model,
                contents=req.prompt,
                config=config,
            )
            async for chunk in stream:
                yield self._extract_chunk(chunk, t0, chunk_idx)
                chunk_idx += 1

        except Exception as exc:
            raise self._translate_error(exc) from exc

    async def generate_structured(
        self, req: StructuredRequest[TModel]
    ) -> StructuredResponse[TModel]:
        """Generate structured JSON output validated into req.response_model."""
        if req.model not in self._settings.model_allowlist:
            msg = f"Model '{req.model}' is not in allowed models: {self._settings.model_allowlist}"
            raise ProviderPolicyError(msg, code="MODEL_NOT_ALLOWED")
        self._assert_task_eligible(req.model, task_kind="structured_synthesis")
        _check_custom_base_url(self._settings.base_url)

        clean_schema = clean_gemini_schema(req.response_model)
        config = types.GenerateContentConfig(
            temperature=req.temperature,
            max_output_tokens=req.max_output_tokens,
            response_mime_type="application/json",
            response_schema=clean_schema,
            safety_settings=self._build_safety_settings(),
            system_instruction=req.system_prompt or None,
        )

        t0 = time.monotonic()

        try:
            resp = await self._client.aio.models.generate_content(
                model=req.model,
                contents=req.prompt,
                config=config,
            )
        except Exception as exc:
            raise self._translate_error(exc) from exc

        total_latency_ms = (time.monotonic() - t0) * 1000.0

        self._check_safety(resp)

        raw_json = ""
        if resp.candidates and resp.candidates[0].content:
            parts = resp.candidates[0].content.parts or []
            for part in parts:
                if part.text:
                    raw_json += part.text
        elif getattr(resp, "text", None):
            raw_json = resp.text or ""

        raw_json = strip_think_tags(raw_json)
        extracted = extract_first_json_object(raw_json)
        if extracted is not None:
            raw_json = json.dumps(extracted)

        try:
            parsed_model = req.response_model.model_validate_json(raw_json)
        except Exception as err:
            msg = f"Model output failed local schema validation: {err}"
            raise ProviderSchemaError(msg) from err

        prompt_tokens = 0
        completion_tokens = 0
        if resp.usage_metadata is not None:
            prompt_tokens = resp.usage_metadata.prompt_token_count or 0
            completion_tokens = resp.usage_metadata.candidates_token_count or 0

        return StructuredResponse(
            parsed=parsed_model,
            raw_json=raw_json,
            tool_trace=(),
            ttft_ms=total_latency_ms,
            total_latency_ms=total_latency_ms,
            prompt_tokens=prompt_tokens,
            completion_tokens=completion_tokens,
        )

    async def chat_turn(self, req: ChatTurnRequest) -> ChatTurnResponse:
        """Run one tool-calling chat turn; tool calls come only from structured parts."""
        if req.model not in self._settings.model_allowlist:
            msg = f"Model '{req.model}' is not in allowed models: {self._settings.model_allowlist}"
            raise ProviderPolicyError(msg, code="MODEL_NOT_ALLOWED")
        self._assert_task_eligible(
            req.model, task_kind="agent_gate" if req.tools else "structured_synthesis"
        )
        _check_custom_base_url(self._settings.base_url)
        system, contents = _contents_from_messages(req.messages)
        config = types.GenerateContentConfig(
            temperature=req.temperature,
            max_output_tokens=req.max_output_tokens,
            safety_settings=self._build_safety_settings(),
            system_instruction=system,
        )
        if req.think is False:
            config.thinking_config = types.ThinkingConfig(thinking_budget=0)
        if req.tools:
            config.tools = [
                types.Tool(
                    function_declarations=[
                        types.FunctionDeclaration(
                            name=t.name,
                            description=t.description,
                            parameters_json_schema=clean_gemini_schema(t.parameters),
                        )
                        for t in req.tools
                    ]
                )
            ]
        elif req.response_model is not None:
            config.response_mime_type = "application/json"
            config.response_schema = clean_gemini_schema(req.response_model)
        allowed = frozenset(t.name for t in req.tools)
        t0 = time.monotonic()
        try:
            async with asyncio.timeout(
                req.ttft_deadline_ms / 1000.0 if req.ttft_deadline_ms is not None else None
            ):
                resp = await self._client.aio.models.generate_content(
                    model=req.model,
                    contents=cast("Any", contents),
                    config=config,
                )
        except Exception as exc:
            raise self._translate_error(exc) from exc
        latency_ms = (time.monotonic() - t0) * 1000.0
        self._check_safety(resp)

        parts: list[types.Part] = []
        if resp.candidates and resp.candidates[0].content:
            parts = list(resp.candidates[0].content.parts or [])
        raw_content = "".join(p.text for p in parts if p.text and not getattr(p, "thought", False))
        thinking = "".join(p.text for p in parts if p.text and getattr(p, "thought", False))
        tool_calls = _extract_function_calls(parts, allowed)
        fr = resp.candidates[0].finish_reason if resp.candidates else None
        usage = resp.usage_metadata
        return ChatTurnResponse(
            message=ChatMessage(
                role="assistant",
                content=strip_think_tags(raw_content),
                thinking=thinking or None,
                tool_calls=tuple(tool_calls),
            ),
            raw_content=raw_content,
            done_reason=str(getattr(fr, "value", fr)).lower() if fr is not None else None,
            ttft_ms=latency_ms,
            total_latency_ms=latency_ms,
            prompt_tokens=(usage.prompt_token_count or 0) if usage else 0,
            completion_tokens=(usage.candidates_token_count or 0) if usage else 0,
        )

    async def probe_tool_call(self, req: ToolCallRequest) -> ToolProbeResult:  # noqa: C901, PLR0912, PLR0915
        """Stream a single turn with tools and abort immediately on first function_call."""
        if req.model not in self._settings.model_allowlist:
            msg = f"Model '{req.model}' is not in allowed models: {self._settings.model_allowlist}"
            raise ProviderPolicyError(msg, code="MODEL_NOT_ALLOWED")
        _check_custom_base_url(self._settings.base_url)

        config = types.GenerateContentConfig(
            temperature=req.temperature,
            max_output_tokens=min(req.max_output_tokens, 256),
            safety_settings=self._build_safety_settings(),
            system_instruction=req.system_prompt or None,
            tools=[
                types.Tool(
                    function_declarations=[
                        types.FunctionDeclaration(
                            name=t.name,
                            description=t.description,
                            parameters_json_schema=clean_gemini_schema(t.parameters),
                        )
                        for t in req.tools
                    ]
                )
            ],
        )
        if req.think is False:
            config.thinking_config = types.ThinkingConfig(thinking_budget=0)

        t0 = time.monotonic()
        first_chunk = True
        ttft_ms: float | None = None
        prompt_tokens = 0
        completion_tokens = 0
        raw_content_parts: list[str] = []
        done_reason: str | None = None
        emitted: list[EmittedToolCall] = []
        aborted_early = False
        stream: Any = None

        try:
            async with asyncio.timeout(
                req.ttft_deadline_ms / 1000.0 if req.ttft_deadline_ms is not None else None
            ):
                stream = await self._client.aio.models.generate_content_stream(
                    model=req.model,
                    contents=req.prompt,
                    config=config,
                )
                try:
                    async for chunk in stream:
                        self._check_safety(chunk)
                        if first_chunk:
                            ttft_ms = (time.monotonic() - t0) * 1000.0
                            first_chunk = False
                        if getattr(chunk, "usage_metadata", None) is not None:
                            prompt_tokens = chunk.usage_metadata.prompt_token_count or 0
                            completion_tokens = chunk.usage_metadata.candidates_token_count or 0

                        parts: list[types.Part] = []
                        if chunk.candidates and chunk.candidates[0].content:
                            parts = list(chunk.candidates[0].content.parts or [])
                            fr = chunk.candidates[0].finish_reason
                            if fr is not None:
                                done_reason = str(getattr(fr, "value", fr)).lower()

                        for part in parts:
                            if part.text and not getattr(part, "thought", False):
                                raw_content_parts.append(part.text)
                            fc = getattr(part, "function_call", None)
                            if fc is not None:
                                if len(emitted) >= MAX_PROBE_TOOL_CALLS:
                                    msg = f"Gemini returned > {MAX_PROBE_TOOL_CALLS} tool calls"
                                    raise ProviderProtocolError(msg, code="TOO_MANY_TOOL_CALLS")
                                args = dict(fc.args) if fc.args is not None else {}
                                if len(json.dumps(args).encode("utf-8")) > _MAX_TOOL_ARGS_BYTES:
                                    msg = "Gemini tool call arguments too large"
                                    raise ProviderProtocolError(msg, code="TOOL_ARGS_TOO_LARGE")
                                emitted.append(
                                    EmittedToolCall(
                                        id=fc.id,
                                        name=fc.name or "",
                                        arguments=args,
                                    )
                                )

                        if emitted:
                            aborted_early = True
                            break
                finally:
                    if stream is not None and hasattr(stream, "aclose"):
                        with contextlib.suppress(Exception):
                            await stream.aclose()
        except Exception as exc:
            if isinstance(exc, errors.APIError) and int(exc.code or 0) == 400:  # noqa: PLR2004
                err_lower = (exc.message or str(exc)).lower()
                if any(
                    marker in err_lower
                    for marker in ("tool", "function", "unsupported", "not support")
                ):
                    raise ProviderPolicyError(
                        self._redact(exc.message or str(exc)),
                        code="TOOL_CALLING_UNSUPPORTED",
                    ) from exc
            raise self._translate_error(exc) from exc

        total_latency_ms = (time.monotonic() - t0) * 1000.0
        return ToolProbeResult(
            tool_calls=tuple(emitted),
            aborted_early=aborted_early,
            ttft_ms=ttft_ms if ttft_ms is not None else total_latency_ms,
            total_latency_ms=total_latency_ms,
            prompt_tokens=prompt_tokens,
            completion_tokens=completion_tokens,
            raw_content="".join(raw_content_parts),
            done_reason=done_reason,
        )

    async def embed_batch(self, req: EmbedBatchRequest) -> list[list[float]]:
        """Generate batch vector embeddings with input length checks."""
        if req.model not in self._settings.model_allowlist:
            msg = f"Model '{req.model}' is not in allowed models: {self._settings.model_allowlist}"
            raise ProviderPolicyError(msg, code="MODEL_NOT_ALLOWED")

        if len(req.inputs) > _MAX_BATCH_SIZE:
            msg = f"Batch size {len(req.inputs)} exceeds maximum allowed {_MAX_BATCH_SIZE}"
            raise ProviderProtocolError(msg, code="BATCH_TOO_LARGE")

        for idx, text_input in enumerate(req.inputs):
            if len(text_input) > _MAX_INPUT_CHARS:
                msg = (
                    f"Input at index {idx} length {len(text_input)} exceeds "
                    f"maximum allowed {_MAX_INPUT_CHARS}"
                )
                raise ProviderProtocolError(msg, code="INPUT_TOO_LARGE")

        _check_custom_base_url(self._settings.base_url)

        try:
            resp = await self._client.aio.models.embed_content(
                model=req.model,
                contents=cast("Any", list(req.inputs)),
            )
        except Exception as exc:
            raise self._translate_error(exc) from exc

        if resp.embeddings:
            return [list(emb.values) if emb.values else [] for emb in resp.embeddings]

        return []

    async def health_probe(self) -> HealthStatus:
        """Probe upstream provider availability without raising exceptions."""
        start_time = time.monotonic()
        probe_model = (
            self._settings.model_allowlist[0]
            if self._settings.model_allowlist
            else "gemini-2.5-flash"
        )
        try:
            _check_custom_base_url(self._settings.base_url)
            await self._client.aio.models.get(model=probe_model)
            latency_ms = (time.monotonic() - start_time) * 1000.0
            return HealthStatus(
                ok=True,
                latency_ms=latency_ms,
                models=self._settings.model_allowlist,
            )
        except Exception as exc:  # noqa: BLE001
            latency_ms = (time.monotonic() - start_time) * 1000.0
            err_msg = self._redact(str(exc))
            return HealthStatus(
                ok=False,
                latency_ms=latency_ms,
                models=(),
                detail=err_msg,
            )
