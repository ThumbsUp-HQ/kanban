# Copyright 2026 Kanban Platform Contributors
"""OpenAIProvider adapter implementing LLMProvider protocol over AsyncOpenAI."""

from __future__ import annotations

import asyncio
import contextlib
import inspect
import ipaddress
import json
import logging
import time
from dataclasses import dataclass
from typing import TYPE_CHECKING, Any, Final, Literal, NoReturn, TypeVar

import httpx
import openai
from openai import AsyncOpenAI
from pydantic import BaseModel, ConfigDict, Field, HttpUrl, SecretStr, StrictInt, model_validator

from agent.harnesses.context_compressor import compute_context_budgets
from agent.providers.base import (
    MAX_CONTEXT_TOKENS_UPPER,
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
    ProviderError,
    ProviderHTTPError,
    ProviderPolicyError,
    ProviderProtocolError,
    ProviderRefusal,
    ProviderSchemaError,
    ProviderTimeout,
    ProviderUnavailable,
)
from agent.providers.net_guard import (
    EgressPolicy,
    build_pinned_transport,
    unwrap_provider_error,
)
from agent.providers.schema_utils import (
    dereference_json_schema,
    extract_first_json_object,
    make_strict_json_schema,
    strip_think_tags,
)
from kanban.ai_config.model_capabilities import (
    ParsedModelMetadata,
    compute_ollama_effective_ctx,
    evaluate_task_eligibility,
    is_embedding_model_name,
    is_oom_error_body,
    next_oom_stepdown_ctx,
    normalize_openai_models_urls,
    parse_ollama_ps_metadata,
    parse_ollama_show_metadata,
    parse_openai_model_entry,
    try_parse_json_dict,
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

    from agent.providers.net_guard import Resolver

__all__ = [
    "OpenAIProvider",
    "OpenAISettings",
    "clear_openai_probe_cache",
]

TModel = TypeVar("TModel", bound=BaseModel)

_LOOPBACK_HOSTS: frozenset[str] = frozenset({"127.0.0.1", "::1", "localhost"})
_HTTP_REDIRECT_MIN: int = 300
_HTTP_REDIRECT_MAX: int = 400
_HTTP_BAD_REQUEST: int = 400
_HTTP_TOO_MANY_REQUESTS: int = 429
_HTTP_SERVER_ERROR_MIN: int = 500
_MAX_RESPONSE_BYTES: int = 8 * 1024 * 1024
_MAX_STREAM_CONTENT_BYTES: Final[int] = _MAX_RESPONSE_BYTES
_MAX_STREAM_THINKING_BYTES: Final[int] = 512 * 1024
_MAX_TOOL_CALLS: Final[int] = MAX_TOOL_CALLS_PER_TURN
_MAX_TOOL_NAME_CHARS: Final[int] = 128
_MAX_TOOL_ARGS_BYTES: int = 64 * 1024
_MAX_ERROR_CHARS: int = 512
_PROBE_CACHE_TTL_S: Final[float] = 300.0
_PROBE_HTTP_TIMEOUT_S: Final[float] = 2.0
_DEFAULT_OPENAI_CTX_TOKENS: Final[int] = 128_000
logger = logging.getLogger(__name__)


@dataclass(frozen=True, slots=True)
class _OpenAIRawProbe:
    metadata: ParsedModelMetadata
    resolved_api_v1_base: str | None
    probed_at: float


_GLOBAL_OPENAI_PROBE_CACHE: dict[tuple[str, str], _OpenAIRawProbe] = {}
_GLOBAL_OPENAI_OOM_CEILING: dict[tuple[str, str], int] = {}


def clear_openai_probe_cache() -> None:
    """Clear the module-level 300s TTL OpenAI/OpenWebUI probe and OOM ceiling caches."""
    _GLOBAL_OPENAI_PROBE_CACHE.clear()
    _GLOBAL_OPENAI_OOM_CEILING.clear()


async def enforce_response_cap(response: httpx.Response) -> None:
    """Refuse oversized non-streaming bodies (declared or actual) beyond 8 MiB."""
    if "text/event-stream" in response.headers.get("content-type", ""):
        return
    declared = response.headers.get("content-length", "")
    if declared.isdigit() and int(declared) > _MAX_RESPONSE_BYTES:
        msg = "Upstream response exceeds 8 MiB cap"
        raise ProviderProtocolError(msg, code="STREAM_TOO_LARGE")
    chunks: list[bytes] = []
    total = 0
    async for chunk in response.aiter_bytes():
        total += len(chunk)
        if total > _MAX_RESPONSE_BYTES:
            await response.aclose()
            msg = "Upstream response exceeds 8 MiB cap"
            raise ProviderProtocolError(msg, code="STREAM_TOO_LARGE")
        chunks.append(chunk)
    response._content = b"".join(chunks)  # noqa: SLF001  # re-arm body for the SDK reader


async def _close_stream_quietly(stream: Any) -> None:  # noqa: ANN401
    """Close an async stream best-effort without masking in-flight exceptions."""
    if stream is None:
        return
    closer = getattr(stream, "close", None) or getattr(stream, "aclose", None)
    if callable(closer):
        with contextlib.suppress(Exception):
            res = closer()
            if inspect.isawaitable(res):
                await res


async def _maybe_decode_json_stream(stream: Any) -> Any:  # noqa: ANN401
    """Decode an AsyncStream wrapping an application/json body as a ChatCompletion."""
    http_resp = getattr(stream, "response", None)
    headers = getattr(http_resp, "headers", None)
    if http_resp is None or headers is None or not hasattr(headers, "get"):
        return None
    content_type = str(headers.get("content-type", "")).lower()
    if "application/json" not in content_type or "text/event-stream" in content_type:
        return None
    try:
        raw_bytes = await http_resp.aread()
        if len(raw_bytes) > _MAX_RESPONSE_BYTES:
            msg = "Upstream response exceeds 8 MiB cap"
            raise ProviderProtocolError(msg, code="STREAM_TOO_LARGE")
        return openai.types.chat.ChatCompletion.model_validate_json(raw_bytes)
    finally:
        await _close_stream_quietly(stream)


def _delta_thinking_text(obj: Any) -> str:  # noqa: ANN401
    """Extract optional reasoning_content or reasoning string from a delta/message."""
    val = getattr(obj, "reasoning_content", None)
    if isinstance(val, str) and val:
        return val
    alt = getattr(obj, "reasoning", None)
    if isinstance(alt, str) and alt:
        return alt
    return ""


def _append_bounded_utf8(parts: list[str], current_bytes: int, text: str, limit: int) -> int:
    """Append text into parts without exceeding a UTF-8 byte limit."""
    if current_bytes >= limit or not text:
        return current_bytes
    encoded = text.encode("utf-8")
    if current_bytes + len(encoded) <= limit:
        parts.append(text)
        return current_bytes + len(encoded)
    remaining = limit - current_bytes
    if remaining > 0:
        parts.append(encoded[:remaining].decode("utf-8", errors="ignore"))
    return limit


def _parse_openai_tool_calls(raw: object, allowed: frozenset[str]) -> tuple[ChatToolCall, ...]:
    """Deserialize structured tool_calls without throwing on per-call schema or policy errors."""
    if not raw:
        return ()
    all_items = list(raw) if isinstance(raw, (list, tuple)) else []
    dropped = max(0, len(all_items) - MAX_WIRE_TOOL_CALLS_PER_TURN)
    items = all_items[:MAX_WIRE_TOOL_CALLS_PER_TURN]
    calls: list[ChatToolCall] = []
    for idx, item in enumerate(items):
        excess = dropped if idx == len(items) - 1 else 0
        fn = getattr(item, "function", None)
        call_id = getattr(item, "id", None)
        norm_id = call_id if isinstance(call_id, str) else None
        raw_args = getattr(fn, "arguments", "")
        if raw_args is None:
            raw_args = ""
        calls.append(
            build_wire_tool_call(
                call_id=norm_id,
                raw_name=getattr(fn, "name", None),
                raw_args=raw_args,
                allowed=allowed,
                provider_label="OpenAI",
                dropped_excess_count=excess,
            )
        )
    return tuple(calls)


def _image_url_parts(m: ChatMessage) -> list[dict[str, Any]]:
    """Build OpenAI image_url content parts using validated inline data URIs only."""
    return [
        {
            "type": "image_url",
            "image_url": {"url": f"data:{img.mime_type};base64,{img.data_base64}"},
        }
        for img in m.images
    ]


def _message_to_openai(m: ChatMessage) -> dict[str, Any]:
    """Map one ChatMessage to an OpenAI chat wire message."""
    if m.role == "tool":
        return {"role": "tool", "tool_call_id": m.tool_call_id or "", "content": m.content}
    if m.role == "user" and m.images:
        parts: list[dict[str, Any]] = []
        if m.content != "":
            parts.append({"type": "text", "text": m.content})
        parts.extend(_image_url_parts(m))
        return {"role": "user", "content": parts}
    if m.role != "assistant":
        return {"role": m.role, "content": m.content}
    out: dict[str, Any] = {
        "role": "assistant",
        "content": m.content or (None if m.tool_calls else ""),
    }
    if m.tool_calls:
        out["tool_calls"] = [
            {
                "id": tc.id or f"call_{i}",
                "type": "function",
                "function": {
                    "name": tc.name,
                    "arguments": json.dumps(tc.arguments, separators=(",", ":")),
                },
            }
            for i, tc in enumerate(m.tool_calls)
        ]
    return out


def _messages_to_openai(messages: tuple[ChatMessage, ...]) -> list[dict[str, Any]]:
    """Map ChatMessages to OpenAI wire messages, splitting tool-attached images safely."""
    wire: list[dict[str, Any]] = []
    for m in messages:
        wire.append(_message_to_openai(m))
        if m.role == "tool" and m.images:
            wire.append({"role": "user", "content": _image_url_parts(m)})
    return wire


def _validate_openai_base_url(url: HttpUrl) -> bool:
    """Validate OpenAI base_url and return whether it targets a local/private endpoint."""
    if url.username or url.password:
        msg = "base_url must not contain userinfo"
        raise ValueError(msg)
    if url.query:
        msg = "base_url must not contain query parameters"
        raise ValueError(msg)
    if url.fragment:
        msg = "base_url must not contain fragment"
        raise ValueError(msg)

    host = (url.host or "").strip("[]").rstrip(".").lower()
    try:
        ip = ipaddress.ip_address(host)
    except ValueError:
        ip = None

    if ip is not None:
        if is_hard_denied(ip):
            msg = f"base_url must not target link-local, multicast, or metadata address '{host}'"
            raise ValueError(msg)
        if url.scheme != "https" and not is_local_or_private_ip(ip):
            msg = (
                "base_url must use HTTPS unless targeting loopback (127.0.0.1, ::1) or private LAN"
            )
            raise ValueError(msg)
        return is_local_or_private_ip(ip)

    if url.scheme != "https" and not is_private_lan_hostname(host):
        msg = "base_url must use HTTPS unless targeting loopback (127.0.0.1, ::1) or private LAN"
        raise ValueError(msg)
    return is_private_lan_hostname(host)


class OpenAISettings(BaseModel):
    """Configuration settings for OpenAI provider with residency and URL controls."""

    model_config = ConfigDict(frozen=True, extra="forbid")

    api_key: SecretStr | None = None
    base_url: HttpUrl | None = None
    base_url_kind: Literal[
        "openai", "azure", "vllm", "litellm", "openwebui", "lmstudio", "llamacpp"
    ] = "openai"
    model_allowlist: tuple[str, ...] = Field(min_length=1)
    organization: str | None = None
    timeout_s: TimeoutSeconds = Field(
        default=30.0, ge=1.0, le=MAX_PROVIDER_TIMEOUT_S, allow_inf_nan=False
    )
    max_context_tokens: StrictInt | None = Field(
        default=None, ge=MIN_CONTEXT_TOKENS_LOWER, le=MAX_CONTEXT_TOKENS_UPPER
    )
    residency_tier: str = "openai-zdr-us"

    @model_validator(mode="after")
    def validate_settings(self) -> OpenAISettings:
        """Validate base URL scheme, host, and absence of userinfo/query/fragment."""
        is_local = False
        if self.base_url is not None:
            is_local = _validate_openai_base_url(self.base_url)

        if not is_local and (self.api_key is None or not self.api_key.get_secret_value().strip()):
            msg = "api_key is required for cloud OpenAI endpoints"
            raise ValueError(msg)

        return self


def _make_strict_json_schema(
    model: type[BaseModel], *, dereference: bool = False
) -> dict[str, Any]:
    """Generate OpenAI-compliant strict JSON schema with additionalProperties=False."""
    return make_strict_json_schema(model, dereference=dereference)


def _raise_ttft_timeout(ttft_ms: float, deadline: int) -> NoReturn:
    """Raise ProviderTimeout for TTFT SLA breach."""
    msg = f"TTFT SLA breached: {ttft_ms:.1f}ms > {deadline}ms"
    raise ProviderTimeout(msg, code="TIMEOUT")


class OpenAIProvider(LLMProvider, ToolCallingProvider, ToolProbingProvider):
    """Vendor-neutral LLM provider adapter for OpenAI and compatible inference endpoints."""

    def __init__(
        self,
        settings: OpenAISettings,
        *,
        transport: httpx.AsyncBaseTransport | None = None,
        resolver: Resolver | None = None,
        allowed_cidrs: Sequence[IPv4Network | IPv6Network] | None = None,
        allow_private_ips: bool | None = None,
    ) -> None:
        """Initialize provider with validated settings and pinned HTTP transport."""
        self._settings: OpenAISettings = settings
        self._resolver: Resolver | None = resolver
        self._has_custom_transport: bool = transport is not None
        self._probe_cache: dict[tuple[str, str], _OpenAIRawProbe] = {}
        self._oom_ceiling: dict[tuple[str, str], int] = {}
        raw_base_url = (
            str(settings.base_url) if settings.base_url is not None else "https://api.openai.com/v1"
        )
        base_url_str = raw_base_url
        stripped = raw_base_url.rstrip("/")
        if stripped.endswith("/api"):
            base_url_str = f"{stripped}/v1"
        elif settings.base_url_kind == "openwebui" and not stripped.endswith("/v1"):
            base_url_str = f"{stripped}/api/v1"
        self._raw_base_url: str = raw_base_url
        effective_transport = build_pinned_transport(
            raw_base_url=raw_base_url,
            transport=transport,
            resolver=resolver,
            resolver_getter=lambda: self._resolver,
            policy=EgressPolicy(
                allowed_cidrs=allowed_cidrs,
                allow_private_ips=allow_private_ips,
            ),
        )
        self._transport: httpx.AsyncBaseTransport | None = effective_transport
        self._http_client: httpx.AsyncClient = httpx.AsyncClient(
            transport=effective_transport,
            trust_env=False,
            follow_redirects=False,
            event_hooks={"response": [enforce_response_cap]},
        )
        api_key_val = (
            settings.api_key.get_secret_value()
            if settings.api_key is not None and settings.api_key.get_secret_value()
            else "none"
        )
        self._client: AsyncOpenAI = AsyncOpenAI(
            api_key=api_key_val,
            base_url=base_url_str,
            organization=settings.organization,
            timeout=settings.timeout_s,
            max_retries=0,
            http_client=self._http_client,  # type: ignore[arg-type]
        )

    def __repr__(self) -> str:
        """Return safe developer-facing string with API key strictly excluded."""
        base_url = (
            str(self._settings.base_url) if self._settings.base_url else "https://api.openai.com/v1"
        )
        return (
            f"OpenAIProvider(base_url={base_url!r}, "
            f"models={self._settings.model_allowlist!r}, "
            f"residency_tier={self._settings.residency_tier!r})"
        )

    @property
    def residency_tier(self) -> str:
        """Return admin-configured data residency tier."""
        return self._settings.residency_tier

    @property
    def http_client(self) -> httpx.AsyncClient:
        """Return underlying HTTPX async client instance."""
        return self._http_client

    def _cache_stores(
        self,
    ) -> tuple[dict[tuple[str, str], _OpenAIRawProbe], dict[tuple[str, str], int]]:
        if getattr(self, "_has_custom_transport", False):
            return self._probe_cache, self._oom_ceiling
        return _GLOBAL_OPENAI_PROBE_CACHE, _GLOBAL_OPENAI_OOM_CEILING

    def _base_cache_key(self) -> str:
        return (
            str(self._settings.base_url).rstrip("/")
            if self._settings.base_url is not None
            else "https://api.openai.com/v1"
        )

    def _auth_headers(self) -> dict[str, str]:
        if self._settings.api_key is not None:
            key = self._settings.api_key.get_secret_value().strip()
            if key:
                return {"Authorization": f"Bearer {key}"}
        return {}

    async def _probe_models_list(
        self,
        model: str,
        *,
        models_urls: list[str],
        api_v1_base: str,
        headers: dict[str, str],
        default_meta: ParsedModelMetadata,
    ) -> tuple[ParsedModelMetadata, str | None]:
        """Try ordered OpenAI / OpenWebUI /models endpoints (skipping HTML fallback)."""
        for m_url in models_urls:
            try:
                resp = await self._http_client.get(
                    m_url, headers=headers, timeout=_PROBE_HTTP_TIMEOUT_S
                )
            except Exception:
                logger.debug("OpenAI /models probe failed on %s", m_url, exc_info=True)
                continue
            if resp.status_code != 200:  # noqa: PLR2004
                continue
            data = try_parse_json_dict(resp)
            if data is None or not isinstance(data.get("data"), list):
                continue
            resolved_api_v1 = api_v1_base if m_url.endswith("/api/v1/models") else None
            if resolved_api_v1 is not None:
                self._client.base_url = f"{api_v1_base}/"
            for entry in data["data"]:
                if (
                    isinstance(entry, dict)
                    and str(entry.get("id") or entry.get("model") or "") == model
                ):
                    return parse_openai_model_entry(entry, model_id=model), resolved_api_v1
            return default_meta, resolved_api_v1
        return default_meta, None

    async def _probe_openwebui_ollama_meta(
        self,
        model: str,
        parsed_meta: ParsedModelMetadata,
        *,
        root_url: str,
        headers: dict[str, str],
    ) -> ParsedModelMetadata:
        """Best-effort probe Open WebUI /ollama/api/ps and /ollama/api/show."""
        slot_ctx: int | None = None
        cpu_spill = False
        native_max = parsed_meta.native_max_ctx_tokens
        modelfile_ctx = parsed_meta.modelfile_num_ctx
        supports_tools = parsed_meta.supports_tools
        is_embed = parsed_meta.is_embedding

        try:
            ps_resp = await self._http_client.get(
                f"{root_url}/ollama/api/ps", headers=headers, timeout=_PROBE_HTTP_TIMEOUT_S
            )
            if ps_resp.status_code == 200:  # noqa: PLR2004
                ps_data = try_parse_json_dict(ps_resp)
                if ps_data is not None:
                    slot_ctx, cpu_spill = parse_ollama_ps_metadata(ps_data, model)
        except Exception:
            logger.debug("OpenWebUI /ollama/api/ps probe failed for %s", model, exc_info=True)

        try:
            show_resp = await self._http_client.post(
                f"{root_url}/ollama/api/show",
                json={"model": model},
                headers=headers,
                timeout=_PROBE_HTTP_TIMEOUT_S,
            )
            if show_resp.status_code == 200:  # noqa: PLR2004
                show_data = try_parse_json_dict(show_resp)
                if show_data is not None:
                    s_native, s_mf, s_tools, s_embed = parse_ollama_show_metadata(
                        show_data, model_name=model
                    )
                    native_max = native_max or s_native
                    modelfile_ctx = modelfile_ctx or s_mf
                    if supports_tools is None:
                        supports_tools = s_tools
                    is_embed = is_embed or s_embed
        except Exception:
            logger.debug("OpenWebUI /ollama/api/show probe failed for %s", model, exc_info=True)

        return ParsedModelMetadata(
            model_id=model,
            backend_flavor="openwebui_ollama",
            native_max_ctx_tokens=native_max,
            slot_ctx_tokens=slot_ctx,
            max_output_tokens=parsed_meta.max_output_tokens,
            info_params_num_ctx=parsed_meta.info_params_num_ctx,
            modelfile_num_ctx=modelfile_ctx,
            supports_tools=supports_tools,
            is_embedding=is_embed,
            cpu_spill_detected=cpu_spill,
        )

    async def _probe_llamacpp_meta(
        self,
        parsed_meta: ParsedModelMetadata,
        *,
        root_url: str,
        headers: dict[str, str],
    ) -> ParsedModelMetadata:
        """Best-effort probe llama.cpp /props for loaded n_ctx."""
        try:
            props_resp = await self._http_client.get(
                f"{root_url}/props", headers=headers, timeout=_PROBE_HTTP_TIMEOUT_S
            )
            if props_resp.status_code == 200:  # noqa: PLR2004
                props_data = try_parse_json_dict(props_resp)
                dgs = props_data.get("default_generation_settings") if props_data else None
                n_ctx = dgs.get("n_ctx") if isinstance(dgs, dict) else None
                if isinstance(n_ctx, int) and not isinstance(n_ctx, bool) and n_ctx > 0:
                    return ParsedModelMetadata(
                        model_id=parsed_meta.model_id,
                        backend_flavor="llamacpp",
                        native_max_ctx_tokens=parsed_meta.native_max_ctx_tokens,
                        slot_ctx_tokens=n_ctx,
                        max_output_tokens=parsed_meta.max_output_tokens,
                        supports_tools=parsed_meta.supports_tools,
                        is_embedding=parsed_meta.is_embedding,
                    )
        except Exception:
            logger.debug("llama.cpp /props probe failed", exc_info=True)
        return parsed_meta

    async def _probe_model_metadata(self, model: str) -> _OpenAIRawProbe:
        """Probe /models (with OpenWebUI HTML fallback) and optional /ollama/api/* or /props."""
        probe_cache, _ = self._cache_stores()
        cache_key = (self._base_cache_key(), model)
        now = time.monotonic()
        cached = probe_cache.get(cache_key)
        if cached is not None and (now - cached.probed_at) < _PROBE_CACHE_TTL_S:
            return cached

        base_str = self._base_cache_key()
        root_url, models_urls, api_v1_base = normalize_openai_models_urls(base_str)
        headers = self._auth_headers()
        default_flavor = (
            "openwebui_ollama"
            if self._settings.base_url_kind == "openwebui"
            else (
                self._settings.base_url_kind
                if self._settings.base_url_kind in ("vllm", "litellm", "lmstudio", "llamacpp")
                else ("openai_cloud" if self._settings.base_url is None else "openai_compat")
            )
        )
        default_meta = ParsedModelMetadata(
            model_id=model,
            backend_flavor=default_flavor,
            is_embedding=is_embedding_model_name(model),
        )
        parsed_meta, resolved_api_v1_base = await self._probe_models_list(
            model,
            models_urls=models_urls,
            api_v1_base=api_v1_base,
            headers=headers,
            default_meta=default_meta,
        )
        if parsed_meta.backend_flavor == "openwebui_ollama":
            parsed_meta = await self._probe_openwebui_ollama_meta(
                model, parsed_meta, root_url=root_url, headers=headers
            )
        elif parsed_meta.backend_flavor == "llamacpp":
            parsed_meta = await self._probe_llamacpp_meta(
                parsed_meta, root_url=root_url, headers=headers
            )

        raw = _OpenAIRawProbe(
            metadata=parsed_meta,
            resolved_api_v1_base=resolved_api_v1_base,
            probed_at=now,
        )
        probe_cache[cache_key] = raw
        return raw

    def _effective_user_cap(self, user_cap: int | None = None) -> int | None:
        cfg_cap: int | None = self._settings.max_context_tokens
        if user_cap is not None and cfg_cap is not None:
            return min(user_cap, cfg_cap)
        return user_cap if user_cap is not None else cfg_cap

    def _build_profile_from_raw(
        self,
        raw: _OpenAIRawProbe,
        model: str,
        *,
        user_cap: int | None = None,
        task_kind: TaskKind = "agent_gate",
    ) -> ModelContextProfile:
        meta = raw.metadata
        cap = self._effective_user_cap(user_cap)
        _, oom_map = self._cache_stores()
        oom_ceiling = oom_map.get((self._base_cache_key(), model))

        if meta.backend_flavor == "openwebui_ollama":
            if meta.info_params_num_ctx is not None:
                if cap is not None and cap < meta.info_params_num_ctx:
                    effective_ctx = min(cap, oom_ceiling) if oom_ceiling else cap
                    send_explicit = True
                    source = (
                        "oom_stepdown"
                        if (oom_ceiling and effective_ctx == oom_ceiling and oom_ceiling < cap)
                        else "openwebui_params"
                    )
                else:
                    effective_ctx = (
                        min(meta.info_params_num_ctx, oom_ceiling)
                        if oom_ceiling
                        else meta.info_params_num_ctx
                    )
                    send_explicit = bool(oom_ceiling and oom_ceiling < meta.info_params_num_ctx)
                    source = "oom_stepdown" if send_explicit else "openwebui_params"
            else:
                effective_ctx, send_explicit, source = compute_ollama_effective_ctx(
                    pinned_num_ctx=None,
                    user_cap=cap,
                    slot_ctx=meta.slot_ctx_tokens,
                    cpu_spill=meta.cpu_spill_detected,
                    modelfile_num_ctx=meta.modelfile_num_ctx,
                    native_max_ctx=meta.native_max_ctx_tokens,
                    oom_ceiling=oom_ceiling,
                )
        else:
            send_explicit = False
            raw_ctx = meta.slot_ctx_tokens or meta.native_max_ctx_tokens
            if raw_ctx is not None and cap is not None:
                effective_ctx = min(raw_ctx, cap)
            elif raw_ctx is not None:
                effective_ctx = raw_ctx
            elif cap is not None:
                effective_ctx = cap
            else:
                effective_ctx = _DEFAULT_OPENAI_CTX_TOKENS
            source = (
                meta.backend_flavor
                if raw_ctx is not None
                else ("user_cap" if cap is not None else "default")
            )

        budget = compute_context_budgets(
            effective_ctx, model_max_output_tokens=meta.max_output_tokens
        )
        ctx_known = (
            meta.slot_ctx_tokens is not None
            or meta.native_max_ctx_tokens is not None
            or meta.info_params_num_ctx is not None
            or meta.modelfile_num_ctx is not None
            or cap is not None
        )
        eligible, reason_code, reason = evaluate_task_eligibility(
            model=model,
            task_kind=task_kind,
            is_embedding=meta.is_embedding,
            supports_tools=meta.supports_tools,
            effective_ctx_tokens=effective_ctx,
            max_output_tokens=meta.max_output_tokens,
            ctx_known=ctx_known,
        )
        return ModelContextProfile(
            provider_kind="openai",
            backend_flavor=meta.backend_flavor,
            model=model,
            native_max_ctx_tokens=meta.native_max_ctx_tokens,
            slot_ctx_tokens=meta.slot_ctx_tokens,
            max_output_tokens=meta.max_output_tokens,
            effective_ctx_tokens=effective_ctx,
            effective_max_output_tokens=budget.effective_max_output_tokens,
            send_explicit_num_ctx=send_explicit,
            supports_tools=meta.supports_tools,
            is_embedding=meta.is_embedding,
            cpu_spill_detected=meta.cpu_spill_detected,
            source=source,
            user_cap_tokens=cap,
            info_params_num_ctx=meta.info_params_num_ctx,
            eligible_for_task=eligible,
            ineligible_reason_code=reason_code,
            ineligible_reason=reason,
            probed_at=raw.probed_at,
        )

    async def resolve_context_profile(
        self,
        model: str,
        *,
        user_cap: int | None = None,
        task_kind: TaskKind = "agent_gate",
    ) -> ModelContextProfile:
        """Probe OpenAI-compatible / Open WebUI metadata and build ModelContextProfile."""
        raw = await self._probe_model_metadata(model)
        return self._build_profile_from_raw(raw, model, user_cap=user_cap, task_kind=task_kind)

    def _get_cached_profile(
        self,
        model: str,
        *,
        task_kind: TaskKind,
    ) -> ModelContextProfile | None:
        probe_cache, _ = self._cache_stores()
        raw = probe_cache.get((self._base_cache_key(), model))
        if raw is None or (time.monotonic() - raw.probed_at) >= _PROBE_CACHE_TTL_S:
            return None
        return self._build_profile_from_raw(raw, model, task_kind=task_kind)

    async def _prepare_openwebui_extra_body(
        self,
        model: str,
        *,
        req_num_ctx: int | None,
        task_kind: TaskKind,
        kwargs: dict[str, Any],
    ) -> tuple[bool, int | None]:
        """Populate extra_body.options.num_ctx ONLY for openwebui_ollama when required."""
        if is_embedding_model_name(model):
            msg = f"Model '{model}' is an embedding model and cannot execute {task_kind}"
            raise ProviderPolicyError(msg, code="MODEL_INELIGIBLE_FOR_TASK")

        profile = self._get_cached_profile(model, task_kind=task_kind)
        if profile is None and self._settings.base_url_kind == "openwebui":
            profile = await self.resolve_context_profile(model, task_kind=task_kind)

        if profile is None:
            return False, None

        if not profile.eligible_for_task:
            raise ProviderPolicyError(
                profile.ineligible_reason or f"Model '{model}' is ineligible for {task_kind}",
                code="MODEL_INELIGIBLE_FOR_TASK",
            )

        if profile.backend_flavor != "openwebui_ollama":
            return False, None

        target_ctx = req_num_ctx if req_num_ctx is not None else profile.effective_ctx_tokens
        should_send = profile.send_explicit_num_ctx or (req_num_ctx is not None)
        if (
            profile.info_params_num_ctx is not None
            and profile.info_params_num_ctx <= target_ctx
            and req_num_ctx is None
        ):
            should_send = False

        if should_send:
            kwargs["extra_body"] = {"options": {"num_ctx": target_ctx}}
            return True, target_ctx
        return True, profile.effective_ctx_tokens

    async def _create_completion_with_oom_stepdown(
        self,
        kwargs: dict[str, Any],
        *,
        is_openwebui_ollama: bool,
        current_ctx: int | None,
        min_output_tokens: int,
        model: str,
    ) -> Any:  # noqa: ANN401
        """Run chat.completions.create with OOM num_ctx step-down for OpenWebUI-Ollama."""
        active_ctx = current_ctx
        _, oom_map = self._cache_stores()
        while True:
            try:
                return await self._client.chat.completions.create(**kwargs)
            except Exception as exc:  # noqa: BLE001
                if (
                    is_openwebui_ollama
                    and isinstance(exc, openai.APIStatusError)
                    and exc.status_code == _HTTP_SERVER_ERROR_MIN
                ):
                    resp_text = ""
                    if hasattr(exc, "response") and exc.response is not None:
                        resp_text = getattr(exc.response, "text", "") or ""
                    if is_oom_error_body(f"{exc} {resp_text}"):
                        next_ctx = next_oom_stepdown_ctx(
                            active_ctx, min_exclusive=min_output_tokens
                        )
                        if next_ctx is not None:
                            active_ctx = next_ctx
                            oom_map[(self._base_cache_key(), model)] = next_ctx
                            extra = dict(kwargs.get("extra_body") or {})
                            opts = dict(extra.get("options") or {})
                            opts["num_ctx"] = next_ctx
                            extra["options"] = opts
                            kwargs["extra_body"] = extra
                            continue
                self._map_and_raise(exc)

    def _chat_kwargs(
        self,
        req: CompletionRequest | StructuredRequest[Any],
        **extra: object,
    ) -> dict[str, Any]:
        """Construct validated chat parameters enforcing store=False and allowlist bounds."""
        if req.model not in self._settings.model_allowlist:
            msg = f"Model '{req.model}' is not in allowlist"
            raise ProviderPolicyError(msg, code="MODEL_NOT_ALLOWED")

        messages: list[dict[str, str]] = []
        if req.system_prompt:
            messages.append({"role": "system", "content": req.system_prompt})
        messages.append({"role": "user", "content": req.prompt})

        return {
            "model": req.model,
            "messages": messages,
            "store": False,
            "temperature": req.temperature,
            "max_tokens": req.max_output_tokens,
            **extra,
        }

    def _scrub(self, text: str) -> str:
        """Remove the configured API key and secret patterns; cap at 512 chars."""
        key = self._settings.api_key.get_secret_value() if self._settings.api_key else ""
        if key:
            text = text.replace(key, "[REDACTED]")
        return scrub_text(text)[:_MAX_ERROR_CHARS]

    def _map_and_raise(self, exc: Exception) -> NoReturn:
        """Map upstream OpenAI SDK and HTTPX exceptions to typed ProviderError hierarchy."""
        unwrapped = unwrap_provider_error(exc)
        if unwrapped is not None:
            raise unwrapped
        if isinstance(exc, TimeoutError):
            raise ProviderTimeout(self._scrub(str(exc)), code="TIMEOUT") from exc

        if isinstance(exc, openai.APIStatusError):
            status = exc.status_code
            if _HTTP_REDIRECT_MIN <= status < _HTTP_REDIRECT_MAX:
                msg = f"Redirect refused ({status})"
                raise ProviderProtocolError(msg, code="REDIRECT_REFUSED") from exc
            if status == _HTTP_TOO_MANY_REQUESTS:
                retry_after = None
                if hasattr(exc.response, "headers") and "retry-after" in exc.response.headers:
                    with contextlib.suppress(ValueError):
                        retry_after = float(exc.response.headers["retry-after"])
                raise ProviderHTTPError(
                    self._scrub(str(exc)),
                    status=_HTTP_TOO_MANY_REQUESTS,
                    retry_after_s=retry_after,
                    code="RATE_LIMITED",
                ) from exc
            if status >= _HTTP_SERVER_ERROR_MIN:
                raise ProviderHTTPError(
                    self._scrub(str(exc)), status=status, code="UPSTREAM_5XX"
                ) from exc
            raise ProviderHTTPError(
                self._scrub(str(exc)), status=status, code="HTTP_ERROR"
            ) from exc

        if isinstance(exc, (openai.APITimeoutError, httpx.TimeoutException)):
            raise ProviderTimeout(self._scrub(str(exc)), code="TIMEOUT") from exc

        if isinstance(exc, (openai.APIConnectionError, httpx.ConnectError)):
            raise ProviderUnavailable(self._scrub(str(exc)), code="UNAVAILABLE") from exc

        raise ProviderError(self._scrub(str(exc)), code="PROVIDER_ERROR") from exc

    async def stream_complete(self, req: CompletionRequest) -> AsyncIterator[StreamChunk]:
        """Stream token-by-token completion chunks from OpenAI chat completion."""
        kwargs = self._chat_kwargs(req, stream=True, stream_options={"include_usage": True})
        t0 = time.perf_counter()
        index = 0
        first_chunk = True
        try:
            stream = await self._client.chat.completions.create(**kwargs)
            async for chunk in stream:
                delta = ""
                finish_reason: Literal["stop", "length", "tool_calls"] | None = None
                if chunk.choices:
                    choice = chunk.choices[0]
                    delta = choice.delta.content or ""
                    fr = choice.finish_reason
                    if fr in ("stop", "length", "tool_calls"):
                        finish_reason = fr

                ttft_ms = None
                if first_chunk:
                    ttft_ms = (time.perf_counter() - t0) * 1000.0
                    first_chunk = False
                    if req.ttft_deadline_ms is not None and ttft_ms > req.ttft_deadline_ms:
                        _raise_ttft_timeout(ttft_ms, req.ttft_deadline_ms)

                prompt_tokens = chunk.usage.prompt_tokens if chunk.usage else None
                completion_tokens = chunk.usage.completion_tokens if chunk.usage else None

                yield StreamChunk(
                    delta=delta,
                    index=index,
                    finish_reason=finish_reason,
                    ttft_ms=ttft_ms,
                    prompt_tokens=prompt_tokens,
                    completion_tokens=completion_tokens,
                )
                index += 1
        except Exception as exc:  # noqa: BLE001  # Map all exceptions to ProviderError
            self._map_and_raise(exc)

    async def generate_structured(
        self, req: StructuredRequest[TModel]
    ) -> StructuredResponse[TModel]:
        """Generate typed structured output parsed and validated into req.response_model."""
        t0 = time.perf_counter()
        strict_schema = _make_strict_json_schema(req.response_model, dereference=True)
        response_format = {
            "type": "json_schema",
            "json_schema": {
                "name": req.response_model.__name__,
                "strict": True,
                "schema": strict_schema,
            },
        }
        kwargs = self._chat_kwargs(req, response_format=response_format)
        is_owui_ollama, current_ctx = await self._prepare_openwebui_extra_body(
            req.model,
            req_num_ctx=req.num_ctx,
            task_kind="structured_synthesis",
            kwargs=kwargs,
        )
        resp = await self._create_completion_with_oom_stepdown(
            kwargs,
            is_openwebui_ollama=is_owui_ollama,
            current_ctx=current_ctx,
            min_output_tokens=req.max_output_tokens,
            model=req.model,
        )

        total_latency_ms = (time.perf_counter() - t0) * 1000.0
        if not resp.choices:
            msg = "OpenAI returned empty choices list"
            raise ProviderProtocolError(msg, code="PROTOCOL_ERROR")

        choice = resp.choices[0]
        if getattr(choice.message, "refusal", None):
            refusal_text = str(choice.message.refusal)
            raise ProviderRefusal(refusal_text, code="REFUSAL")

        content = choice.message.content or ""
        cleaned_content = strip_think_tags(content)
        try:
            raw_data = extract_first_json_object(content)
            if raw_data is None:
                raw_data = json.loads(cleaned_content)
            else:
                cleaned_content = json.dumps(raw_data)
            parsed = req.response_model.model_validate(raw_data)
        except Exception as exc:
            msg = f"Output validation failed against schema {req.response_model.__name__}: {exc}"
            raise ProviderSchemaError(msg, code="SCHEMA_ERROR") from exc

        prompt_tokens = resp.usage.prompt_tokens if resp.usage else 0
        completion_tokens = resp.usage.completion_tokens if resp.usage else 0

        return StructuredResponse(
            parsed=parsed,
            raw_json=cleaned_content,
            tool_trace=(),
            ttft_ms=total_latency_ms,
            total_latency_ms=total_latency_ms,
            prompt_tokens=prompt_tokens,
            completion_tokens=completion_tokens,
        )

    async def _consume_openai_chat_stream(  # noqa: C901, PLR0912, PLR0915
        self,
        stream: Any,  # noqa: ANN401
        *,
        allowed: frozenset[str],
        t0: float,
    ) -> ChatTurnResponse:
        """Consume an OpenAI SSE chat completion stream to EOF into a ChatTurnResponse."""
        ttft_ms: float | None = None
        first_chunk = True
        prompt_tokens = 0
        completion_tokens = 0
        raw_content_parts: list[str] = []
        raw_content_bytes = 0
        thinking_parts: list[str] = []
        thinking_bytes = 0
        refusal_parts: list[str] = []
        refusal_chars = 0
        done_reason: str | None = None
        acc: dict[int, dict[str, Any]] = {}
        id_to_idx: dict[str, int] = {}
        dropped_excess_count = 0
        dropped_keys: set[int | str] = set()
        next_synth_idx = 0
        last_idx: int | None = None

        try:
            async for chunk in stream:
                if first_chunk:
                    ttft_ms = (time.perf_counter() - t0) * 1000.0
                    first_chunk = False
                usage = getattr(chunk, "usage", None)
                if usage is not None:
                    pt = getattr(usage, "prompt_tokens", None)
                    ct = getattr(usage, "completion_tokens", None)
                    if isinstance(pt, int) and not isinstance(pt, bool):
                        prompt_tokens = pt
                    if isinstance(ct, int) and not isinstance(ct, bool):
                        completion_tokens = ct
                choices = getattr(chunk, "choices", None)
                if not choices:
                    continue
                choice = choices[0]
                fr = getattr(choice, "finish_reason", None)
                if fr:
                    done_reason = fr
                delta = getattr(choice, "delta", None)
                if delta is None:
                    continue

                refusal = getattr(delta, "refusal", None)
                if isinstance(refusal, str) and refusal and refusal_chars < _MAX_ERROR_CHARS:
                    take = refusal[: _MAX_ERROR_CHARS - refusal_chars]
                    refusal_parts.append(take)
                    refusal_chars += len(take)

                content = getattr(delta, "content", None)
                if isinstance(content, str) and content:
                    raw_content_bytes += len(content.encode("utf-8"))
                    if raw_content_bytes > _MAX_STREAM_CONTENT_BYTES:
                        msg = "OpenAI streamed content exceeds 8 MiB cap"
                        raise ProviderProtocolError(msg, code="STREAM_TOO_LARGE")
                    raw_content_parts.append(content)

                thinking_chunk = _delta_thinking_text(delta)
                if thinking_chunk:
                    thinking_bytes = _append_bounded_utf8(
                        thinking_parts,
                        thinking_bytes,
                        thinking_chunk,
                        _MAX_STREAM_THINKING_BYTES,
                    )

                for tc_delta in getattr(delta, "tool_calls", None) or ():
                    raw_idx = getattr(tc_delta, "index", None)
                    tc_id = getattr(tc_delta, "id", None)
                    norm_id = tc_id if isinstance(tc_id, str) and tc_id else None
                    if isinstance(raw_idx, int) and not isinstance(raw_idx, bool) and raw_idx >= 0:
                        idx = raw_idx
                        if norm_id is not None:
                            id_to_idx[norm_id] = idx
                        next_synth_idx = max(next_synth_idx, idx + 1)
                    elif norm_id is not None and norm_id in id_to_idx:
                        idx = id_to_idx[norm_id]
                    elif norm_id is not None:
                        idx = next_synth_idx
                        next_synth_idx += 1
                        id_to_idx[norm_id] = idx
                    elif last_idx is not None:
                        idx = last_idx
                    else:
                        idx = next_synth_idx
                        next_synth_idx += 1
                    last_idx = idx

                    if idx not in acc and len(acc) >= MAX_WIRE_TOOL_CALLS_PER_TURN:
                        drop_key: int | str = norm_id if norm_id is not None else idx
                        if drop_key not in dropped_keys:
                            dropped_keys.add(drop_key)
                            dropped_excess_count += 1
                        continue

                    entry = acc.setdefault(
                        idx,
                        {"id": None, "name": "", "args_parts": [], "args_bytes": 0},
                    )
                    if norm_id is not None:
                        entry["id"] = norm_id
                    fn = getattr(tc_delta, "function", None)
                    if fn is not None:
                        fn_name = getattr(fn, "name", None)
                        if (
                            isinstance(fn_name, str)
                            and fn_name
                            and len(entry["name"]) < _MAX_TOOL_NAME_CHARS
                        ):
                            rem = _MAX_TOOL_NAME_CHARS - len(entry["name"])
                            entry["name"] += fn_name[:rem]
                        fn_args = getattr(fn, "arguments", None)
                        if isinstance(fn_args, str) and fn_args:
                            entry["args_bytes"] += len(fn_args.encode("utf-8"))
                            if entry["args_bytes"] > _MAX_TOOL_ARGS_BYTES:
                                msg = "OpenAI tool call arguments too large"
                                raise ProviderProtocolError(msg, code="TOOL_ARGS_TOO_LARGE")
                            entry["args_parts"].append(fn_args)
        finally:
            await _close_stream_quietly(stream)

        if refusal_parts:
            raise ProviderRefusal(self._scrub("".join(refusal_parts)), code="REFUSAL")

        total_latency_ms = (time.perf_counter() - t0) * 1000.0
        final_ttft_ms = total_latency_ms if ttft_ms is None else ttft_ms

        ordered_items = [acc[k] for k in sorted(acc)]
        tool_calls: list[ChatToolCall] = []
        for pos, entry in enumerate(ordered_items):
            excess = dropped_excess_count if pos == len(ordered_items) - 1 else 0
            tool_calls.append(
                build_wire_tool_call(
                    call_id=entry["id"],
                    raw_name=entry["name"] or None,
                    raw_args="".join(entry["args_parts"]),
                    allowed=allowed,
                    provider_label="OpenAI",
                    dropped_excess_count=excess,
                )
            )

        raw_content = "".join(raw_content_parts)
        thinking = strip_think_tags("".join(thinking_parts)) or None
        return ChatTurnResponse(
            message=ChatMessage(
                role="assistant",
                content=strip_think_tags(raw_content),
                thinking=thinking,
                tool_calls=tuple(tool_calls),
            ),
            raw_content=raw_content,
            done_reason=done_reason,
            ttft_ms=final_ttft_ms,
            total_latency_ms=total_latency_ms,
            prompt_tokens=prompt_tokens,
            completion_tokens=completion_tokens,
        )

    async def chat_turn(self, req: ChatTurnRequest) -> ChatTurnResponse:  # noqa: C901, PLR0912
        """Run one tool-calling chat turn; tool calls come only from structured fields."""
        if req.model not in self._settings.model_allowlist:
            msg = f"Model '{req.model}' is not in allowlist"
            raise ProviderPolicyError(msg, code="MODEL_NOT_ALLOWED")
        kwargs: dict[str, Any] = {
            "model": req.model,
            "messages": _messages_to_openai(req.messages),
            "store": False,
            "temperature": req.temperature,
            "max_tokens": req.max_output_tokens,
            "stream": True,
            "stream_options": {"include_usage": True},
        }
        if req.tools:
            kwargs["tools"] = [
                {
                    "type": "function",
                    "function": {
                        "name": t.name,
                        "description": t.description,
                        "parameters": dereference_json_schema(t.parameters),
                    },
                }
                for t in req.tools
            ]
        elif req.response_model is not None:
            kwargs["response_format"] = {
                "type": "json_schema",
                "json_schema": {
                    "name": req.response_model.__name__,
                    "strict": True,
                    "schema": _make_strict_json_schema(req.response_model, dereference=True),
                },
            }
        allowed = frozenset(t.name for t in req.tools)
        task_kind: TaskKind = "agent_gate" if req.tools else "structured_synthesis"
        is_owui_ollama, current_ctx = await self._prepare_openwebui_extra_body(
            req.model,
            req_num_ctx=req.num_ctx,
            task_kind=task_kind,
            kwargs=kwargs,
        )
        t0 = time.perf_counter()
        try:
            async with asyncio.timeout(
                req.ttft_deadline_ms / 1000.0 if req.ttft_deadline_ms is not None else None
            ):
                try:
                    resp = await self._create_completion_with_oom_stepdown(
                        kwargs,
                        is_openwebui_ollama=is_owui_ollama,
                        current_ctx=current_ctx,
                        min_output_tokens=req.max_output_tokens,
                        model=req.model,
                    )
                except ProviderHTTPError as exc:
                    err_low = str(exc).lower()
                    if (
                        exc.status == _HTTP_BAD_REQUEST
                        and "stream_options" in kwargs
                        and ("stream_options" in err_low or "include_usage" in err_low)
                    ):
                        kwargs.pop("stream_options", None)
                        resp = await self._create_completion_with_oom_stepdown(
                            kwargs,
                            is_openwebui_ollama=is_owui_ollama,
                            current_ctx=current_ctx,
                            min_output_tokens=req.max_output_tokens,
                            model=req.model,
                        )
                    else:
                        raise
                if hasattr(resp, "__aiter__"):
                    json_completion = await _maybe_decode_json_stream(resp)
                    if json_completion is None:
                        return await self._consume_openai_chat_stream(resp, allowed=allowed, t0=t0)
                    resp = json_completion
        except (ProviderError, asyncio.CancelledError):
            raise
        except Exception as exc:  # noqa: BLE001  # Map all exceptions to ProviderError
            self._map_and_raise(exc)
        latency_ms = (time.perf_counter() - t0) * 1000.0
        if not resp.choices:
            msg = "OpenAI returned empty choices list"
            raise ProviderProtocolError(msg, code="PROTOCOL_ERROR")
        choice = resp.choices[0]
        if getattr(choice.message, "refusal", None):
            raise ProviderRefusal(self._scrub(str(choice.message.refusal)), code="REFUSAL")
        tool_calls = _parse_openai_tool_calls(getattr(choice.message, "tool_calls", None), allowed)
        raw_content = choice.message.content or ""
        thinking_parts: list[str] = []
        raw_thinking = _delta_thinking_text(choice.message)
        if raw_thinking:
            _append_bounded_utf8(thinking_parts, 0, raw_thinking, _MAX_STREAM_THINKING_BYTES)
        thinking = strip_think_tags("".join(thinking_parts)) or None
        return ChatTurnResponse(
            message=ChatMessage(
                role="assistant",
                content=strip_think_tags(raw_content),
                thinking=thinking,
                tool_calls=tool_calls,
            ),
            raw_content=raw_content,
            done_reason=choice.finish_reason,
            ttft_ms=latency_ms,
            total_latency_ms=latency_ms,
            prompt_tokens=resp.usage.prompt_tokens if resp.usage else 0,
            completion_tokens=resp.usage.completion_tokens if resp.usage else 0,
        )

    async def probe_tool_call(self, req: ToolCallRequest) -> ToolProbeResult:  # noqa: C901, PLR0912, PLR0915
        """Stream a single turn with tools and abort immediately on first tool call."""
        if req.model not in self._settings.model_allowlist:
            msg = f"Model '{req.model}' is not in allowlist"
            raise ProviderPolicyError(msg, code="MODEL_NOT_ALLOWED")

        messages: list[dict[str, str]] = []
        if req.system_prompt:
            messages.append({"role": "system", "content": req.system_prompt})
        messages.append({"role": "user", "content": req.prompt})

        kwargs: dict[str, Any] = {
            "model": req.model,
            "messages": messages,
            "store": False,
            "temperature": req.temperature,
            "max_tokens": min(req.max_output_tokens, 256),
            "stream": True,
            "stream_options": {"include_usage": True},
            "tools": [
                {
                    "type": "function",
                    "function": {
                        "name": t.name,
                        "description": t.description,
                        "parameters": dereference_json_schema(t.parameters),
                    },
                }
                for t in req.tools
            ],
        }

        t0 = time.perf_counter()
        ttft_ms: float | None = None
        first_chunk = True
        prompt_tokens = 0
        completion_tokens = 0
        raw_content_parts: list[str] = []
        done_reason: str | None = None
        aborted_early = False
        acc: dict[int, dict[str, Any]] = {}
        stream: Any = None

        try:
            async with asyncio.timeout(
                req.ttft_deadline_ms / 1000.0 if req.ttft_deadline_ms is not None else None
            ):
                stream = await self._client.chat.completions.create(**kwargs)
                try:
                    async for chunk in stream:
                        if first_chunk:
                            ttft_ms = (time.perf_counter() - t0) * 1000.0
                            first_chunk = False
                        if getattr(chunk, "usage", None) is not None:
                            prompt_tokens = chunk.usage.prompt_tokens or 0
                            completion_tokens = chunk.usage.completion_tokens or 0
                        if not getattr(chunk, "choices", None):
                            continue
                        choice = chunk.choices[0]
                        delta = choice.delta
                        if getattr(delta, "refusal", None):
                            raise ProviderRefusal(self._scrub(str(delta.refusal)), code="REFUSAL")
                        if getattr(delta, "content", None):
                            raw_content_parts.append(delta.content)

                        break_outer = False
                        for tc_delta in getattr(delta, "tool_calls", None) or ():
                            idx = getattr(tc_delta, "index", 0)
                            if idx is None:
                                idx = 0
                            if idx > 0 and 0 in acc:
                                aborted_early = True
                                break_outer = True
                                break
                            entry = acc.setdefault(
                                idx,
                                {"id": None, "name": "", "args_parts": [], "args_bytes": 0},
                            )
                            tc_id = getattr(tc_delta, "id", None)
                            if isinstance(tc_id, str) and tc_id:
                                entry["id"] = tc_id
                            fn = getattr(tc_delta, "function", None)
                            if fn is not None:
                                fn_name = getattr(fn, "name", None)
                                if isinstance(fn_name, str) and fn_name:
                                    entry["name"] += fn_name
                                fn_args = getattr(fn, "arguments", None)
                                if isinstance(fn_args, str) and fn_args:
                                    entry["args_bytes"] += len(fn_args.encode("utf-8"))
                                    if entry["args_bytes"] > _MAX_TOOL_ARGS_BYTES:
                                        msg = "OpenAI tool call arguments too large"
                                        raise ProviderProtocolError(msg, code="TOOL_ARGS_TOO_LARGE")
                                    entry["args_parts"].append(fn_args)

                        if break_outer:
                            break

                        if 0 in acc and acc[0]["name"]:
                            joined_0 = "".join(acc[0]["args_parts"]).strip()
                            if joined_0.startswith("{") and joined_0.endswith("}"):
                                with contextlib.suppress(json.JSONDecodeError):
                                    parsed_0 = json.loads(joined_0)
                                    if isinstance(parsed_0, dict):
                                        aborted_early = True
                                        break

                        fr = getattr(choice, "finish_reason", None)
                        if fr is not None:
                            done_reason = str(fr)
                            if fr == "tool_calls" and acc:
                                aborted_early = True
                                break
                finally:
                    if stream is not None and hasattr(stream, "aclose"):
                        with contextlib.suppress(Exception):
                            await stream.aclose()
        except Exception as exc:
            if isinstance(exc, openai.APIStatusError) and exc.status_code == 400:  # noqa: PLR2004
                err_lower = str(exc).lower()
                if any(
                    marker in err_lower
                    for marker in ("tool", "function", "unsupported", "not support")
                ):
                    raise ProviderPolicyError(
                        self._scrub(str(exc)), code="TOOL_CALLING_UNSUPPORTED"
                    ) from exc
            self._map_and_raise(exc)

        emitted: list[EmittedToolCall] = []
        for idx in sorted(acc):
            entry = acc[idx]
            name = str(entry["name"])
            raw_args = "".join(entry["args_parts"])
            try:
                parsed_args = json.loads(raw_args) if raw_args.strip() else {}
            except json.JSONDecodeError as err:
                msg = "OpenAI tool call arguments are malformed JSON"
                raise ProviderProtocolError(msg, code="PROTOCOL_ERROR") from err
            if not isinstance(parsed_args, dict):
                msg = "OpenAI tool call arguments are not an object"
                raise ProviderProtocolError(msg, code="PROTOCOL_ERROR")
            emitted.append(
                EmittedToolCall(
                    id=entry["id"] if isinstance(entry["id"], str) else None,
                    name=name,
                    arguments=parsed_args,
                )
            )

        total_latency_ms = (time.perf_counter() - t0) * 1000.0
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
        """Generate batch vector embeddings for up to 64 inputs."""
        if req.model not in self._settings.model_allowlist:
            msg = f"Model '{req.model}' is not in allowlist"
            raise ProviderPolicyError(msg, code="MODEL_NOT_ALLOWED")

        try:
            resp = await self._client.embeddings.create(
                model=req.model,
                input=list(req.inputs),
            )
        except Exception as exc:  # noqa: BLE001  # Map all exceptions to ProviderError
            self._map_and_raise(exc)

        return [item.embedding for item in resp.data]

    async def health_probe(self) -> HealthStatus:
        """Probe upstream availability by retrieving the first allowlisted model."""
        t0 = time.perf_counter()
        try:
            target_model = self._settings.model_allowlist[0]
            await self._client.models.retrieve(target_model)
            latency = (time.perf_counter() - t0) * 1000.0
            return HealthStatus(
                ok=True,
                latency_ms=latency,
                models=self._settings.model_allowlist,
            )
        except Exception as exc:  # noqa: BLE001  # Health probe must never raise
            latency = (time.perf_counter() - t0) * 1000.0
            return HealthStatus(
                ok=False,
                latency_ms=latency,
                models=(),
                detail=self._scrub(str(exc)),
            )
