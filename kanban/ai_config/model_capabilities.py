# Copyright 2026 Kanban Platform Contributors
# Apache-2.0 License. See LICENSE for details.
"""Shared hardware-aware context window sizing, capability parsing, and task eligibility gates."""

from __future__ import annotations

import re
import urllib.parse
from dataclasses import dataclass
from typing import Any, Final, Literal

from pydantic import BaseModel, ConfigDict

__all__ = [
    "COLD_STOCK_SAFE_CAP_CTX",
    "DEFAULT_FALLBACK_OLLAMA_CTX",
    "MAX_CONTEXT_TOKENS_UPPER",
    "MIN_CONTEXT_TOKENS_LOWER",
    "OOM_ERROR_MARKERS",
    "OOM_STEPDOWN_LADDER",
    "RESCUE_4K_FLOOR_TARGET_CTX",
    "TASK_REQUIREMENTS",
    "ParsedModelMetadata",
    "TaskKind",
    "TaskRequirements",
    "compute_ollama_effective_ctx",
    "evaluate_task_eligibility",
    "extract_context_length_from_model_info",
    "get_task_requirements",
    "is_embedding_model_name",
    "is_oom_error_body",
    "next_oom_stepdown_ctx",
    "normalize_openai_models_urls",
    "parse_gemini_model_entry",
    "parse_modelfile_num_ctx",
    "parse_ollama_ps_metadata",
    "parse_ollama_show_capabilities",
    "parse_ollama_show_metadata",
    "parse_openai_model_entry",
    "try_parse_json_dict",
]

MIN_CONTEXT_TOKENS_LOWER: Final[int] = 2_048
MAX_CONTEXT_TOKENS_UPPER: Final[int] = 2_097_152
DEFAULT_FALLBACK_OLLAMA_CTX: Final[int] = 65_536
COLD_STOCK_SAFE_CAP_CTX: Final[int] = 131_072
RESCUE_4K_FLOOR_TARGET_CTX: Final[int] = 32_768
_OLLAMA_FLOOR_CTX: Final[int] = 4_096
_MIN_AGENT_GATE_CTX: Final[int] = 16_384

OOM_STEPDOWN_LADDER: Final[tuple[int, ...]] = (131_072, 65_536, 32_768, 16_384)
OOM_ERROR_MARKERS: Final[tuple[str, ...]] = (
    "requires more system memory",
    "out of memory",
    "cudamalloc",
    "ggml",
    "unable to allocate",
)

_EMBED_NAME_RE: Final[re.Pattern[str]] = re.compile(
    r"(?:^|[:/_-])(?:embed|embedding|embeddings|bge-|e5-|gte-|minilm)(?:[:/_-]|$)|"
    r"text-embedding|nomic-embed|mxbai-embed|snowflake-arctic-embed|all-minilm|gemini-embedding",
    re.IGNORECASE,
)
_PARAMS_NUM_CTX_RE: Final[re.Pattern[str]] = re.compile(
    r"^\s*(?:PARAMETER\s+)?num_ctx\s+(\d+)\b",
    re.IGNORECASE | re.MULTILINE,
)

TaskKind = Literal["agent_gate", "structured_synthesis", "sparkle_fim"]


class TaskRequirements(BaseModel):
    """Minimum context, output, and capability requirements for a platform AI task."""

    model_config = ConfigDict(frozen=True, extra="forbid")

    task_kind: TaskKind
    min_ctx_tokens: int
    recommended_ctx_tokens: int
    min_output_tokens: int
    target_output_tokens: int
    requires_tools: bool = False
    exclude_embedding: bool = True


TASK_REQUIREMENTS: Final[dict[TaskKind, TaskRequirements]] = {
    "agent_gate": TaskRequirements(
        task_kind="agent_gate",
        min_ctx_tokens=16_384,
        recommended_ctx_tokens=32_768,
        min_output_tokens=4_096,
        target_output_tokens=8_192,
        requires_tools=True,
        exclude_embedding=True,
    ),
    "structured_synthesis": TaskRequirements(
        task_kind="structured_synthesis",
        min_ctx_tokens=8_192,
        recommended_ctx_tokens=16_384,
        min_output_tokens=4_096,
        target_output_tokens=4_096,
        requires_tools=False,
        exclude_embedding=True,
    ),
    "sparkle_fim": TaskRequirements(
        task_kind="sparkle_fim",
        min_ctx_tokens=4_096,
        recommended_ctx_tokens=8_192,
        min_output_tokens=256,
        target_output_tokens=256,
        requires_tools=False,
        exclude_embedding=True,
    ),
}


def get_task_requirements(task_kind: str) -> TaskRequirements:
    """Return canonical TaskRequirements for task_kind, defaulting to agent_gate."""
    if task_kind in TASK_REQUIREMENTS:
        return TASK_REQUIREMENTS[task_kind]
    return TASK_REQUIREMENTS["agent_gate"]


@dataclass(frozen=True, slots=True)
class ParsedModelMetadata:
    """Normalized model capability and context limits parsed from upstream metadata."""

    model_id: str
    backend_flavor: str = "unknown"
    native_max_ctx_tokens: int | None = None
    slot_ctx_tokens: int | None = None
    max_output_tokens: int | None = None
    info_params_num_ctx: int | None = None
    modelfile_num_ctx: int | None = None
    supports_tools: bool | None = None
    supports_vision: bool | None = None
    supports_thinking: bool | None = None
    is_embedding: bool = False
    cpu_spill_detected: bool = False


def _pos_int(val: object) -> int | None:
    if isinstance(val, bool):
        return None
    if isinstance(val, int) and val > 0:
        return val
    if isinstance(val, str) and val.strip().isdigit():
        parsed = int(val.strip())
        return parsed if parsed > 0 else None
    return None


def is_embedding_model_name(model_name: str) -> bool:
    """Return True if model_name positively identifies an embedding-only model."""
    return bool(_EMBED_NAME_RE.search(model_name.strip()))


def extract_context_length_from_model_info(model_info: object) -> int | None:
    """Extract *.context_length or context_length integer from Ollama model_info."""
    if not isinstance(model_info, dict):
        return None
    for key, val in model_info.items():
        if isinstance(key, str) and (key == "context_length" or key.endswith(".context_length")):
            parsed = _pos_int(val)
            if parsed is not None:
                return parsed
    return None


def parse_modelfile_num_ctx(parameters: object, modelfile: object = None) -> int | None:
    """Parse num_ctx from Ollama /api/show parameters or modelfile text."""
    for source in (parameters, modelfile):
        if isinstance(source, str) and source:
            matches = _PARAMS_NUM_CTX_RE.findall(source)
            if matches:
                parsed = _pos_int(matches[-1])
                if parsed is not None:
                    return parsed
    return None


def _parse_capabilities_extended(
    raw_caps: object,
) -> tuple[bool | None, bool, bool | None, bool | None]:
    """Parse capabilities list or dict into (tools, is_embedding, vision, thinking)."""
    if isinstance(raw_caps, dict):
        tools_val = raw_caps.get("tools")
        supports_tools = bool(tools_val) if isinstance(tools_val, bool) else None
        embed_val = raw_caps.get("embedding") or raw_caps.get("embeddings")
        comp_val = raw_caps.get("completion")
        is_embedding = bool(embed_val) and not bool(comp_val)
        vision_val = raw_caps.get("vision")
        supports_vision = bool(vision_val) if isinstance(vision_val, bool) else None
        thinking_val = raw_caps.get("thinking")
        supports_thinking = bool(thinking_val) if isinstance(thinking_val, bool) else None
        return supports_tools, is_embedding, supports_vision, supports_thinking
    if isinstance(raw_caps, (list, tuple)):
        lowered = [str(c).strip().lower() for c in raw_caps if isinstance(c, str) and c.strip()]
        if not lowered:
            return None, False, None, None
        supports_tools = ("tools" in lowered) or ("tool_use" in lowered)
        has_embed = ("embedding" in lowered) or ("embeddings" in lowered)
        has_chat = ("completion" in lowered) or ("chat" in lowered) or ("tools" in lowered)
        is_embedding = has_embed and not has_chat
        supports_vision = "vision" in lowered
        supports_thinking = "thinking" in lowered
        return supports_tools, is_embedding, supports_vision, supports_thinking
    return None, False, None, None


def _parse_capabilities_field(raw_caps: object) -> tuple[bool | None, bool]:
    """Parse capabilities list or dict into (supports_tools, is_embedding)."""
    tools, is_embed, _vis, _think = _parse_capabilities_extended(raw_caps)
    return tools, is_embed


def parse_ollama_show_capabilities(show_data: object) -> dict[str, bool | None]:
    """Extract normalized capability flags (tools, embedding, vision, thinking) from /api/show."""
    if not isinstance(show_data, dict):
        return {
            "supports_tools": None,
            "is_embedding": False,
            "supports_vision": None,
            "supports_thinking": None,
        }
    tools, is_embed, vision, thinking = _parse_capabilities_extended(show_data.get("capabilities"))
    return {
        "supports_tools": tools,
        "is_embedding": is_embed,
        "supports_vision": vision,
        "supports_thinking": thinking,
    }


def parse_ollama_show_metadata(
    show_data: object,
    *,
    model_name: str = "",
) -> tuple[int | None, int | None, bool | None, bool]:
    """Parse /api/show into (native_max_ctx, modelfile_num_ctx, supports_tools, is_embedding)."""
    if not isinstance(show_data, dict):
        return None, None, None, is_embedding_model_name(model_name)
    native_max_ctx = extract_context_length_from_model_info(show_data.get("model_info"))
    modelfile_num_ctx = parse_modelfile_num_ctx(
        show_data.get("parameters"), show_data.get("modelfile")
    )
    supports_tools, caps_embed, _vis, _think = _parse_capabilities_extended(
        show_data.get("capabilities")
    )
    is_embedding = caps_embed or is_embedding_model_name(model_name)
    return native_max_ctx, modelfile_num_ctx, supports_tools, is_embedding


def parse_ollama_ps_metadata(ps_data: object, model_name: str) -> tuple[int | None, bool]:
    """Parse Ollama /api/ps for model_name into (slot_ctx_tokens, cpu_spill_detected)."""
    if not isinstance(ps_data, dict):
        return None, False
    models = ps_data.get("models")
    if not isinstance(models, list):
        return None, False

    target_norm = model_name.strip()
    target_base = target_norm.removesuffix(":latest")
    matched: dict[str, Any] | None = None
    for entry in models:
        if not isinstance(entry, dict):
            continue
        name = str(entry.get("name") or entry.get("model") or "").strip()
        if not name:
            continue
        if name == target_norm:
            matched = entry
            break
        if matched is None and name.removesuffix(":latest") == target_base:
            matched = entry

    if matched is None:
        return None, False

    slot_ctx = _pos_int(matched.get("context_length")) or _pos_int(matched.get("context"))
    size = _pos_int(matched.get("size"))
    size_vram = _pos_int(matched.get("size_vram"))
    cpu_spill = bool(size is not None and size_vram is not None and 0 < size_vram < size)
    return slot_ctx, cpu_spill


def compute_ollama_effective_ctx(  # noqa: PLR0911, PLR0913
    *,
    pinned_num_ctx: int | None,
    user_cap: int | None,
    slot_ctx: int | None,
    cpu_spill: bool,
    modelfile_num_ctx: int | None,
    native_max_ctx: int | None,
    oom_ceiling: int | None = None,
) -> tuple[int, bool, str]:
    """Compute (effective_ctx_tokens, send_explicit_num_ctx, source) for Ollama."""
    cap = user_cap
    if oom_ceiling is not None:
        cap = min(cap, oom_ceiling) if cap is not None else oom_ceiling

    if pinned_num_ctx is not None:
        eff = min(pinned_num_ctx, cap) if cap is not None else pinned_num_ctx
        if oom_ceiling is not None and eff == oom_ceiling and oom_ceiling < pinned_num_ctx:
            return eff, True, "oom_stepdown"
        return eff, True, "pinned"

    # Active /api/ps slot >= 16k with zero CPU spill -> zero runner reload when uncapped
    if slot_ctx is not None and slot_ctx >= _MIN_AGENT_GATE_CTX and not cpu_spill:
        eff = min(slot_ctx, cap) if cap is not None else slot_ctx
        send_explicit = cap is not None and cap < slot_ctx
        source = (
            "oom_stepdown" if (oom_ceiling is not None and eff == oom_ceiling) else "ps_active_slot"
        )
        return eff, send_explicit, source

    # Rescue <24 GiB 4,096 floor when native_max_ctx >= 16,384
    if (
        slot_ctx is not None
        and slot_ctx <= _OLLAMA_FLOOR_CTX
        and native_max_ctx is not None
        and native_max_ctx >= _MIN_AGENT_GATE_CTX
    ):
        target = min(RESCUE_4K_FLOOR_TARGET_CTX, native_max_ctx)
        eff = min(target, cap) if cap is not None else target
        return eff, True, "rescue_4k_floor"

    # Modelfile parameters num_ctx >= 16k -> zero runner reload when uncapped
    if modelfile_num_ctx is not None and modelfile_num_ctx >= _MIN_AGENT_GATE_CTX:
        eff = min(modelfile_num_ctx, cap) if cap is not None else modelfile_num_ctx
        send_explicit = cap is not None and cap < modelfile_num_ctx
        source = (
            "oom_stepdown"
            if (oom_ceiling is not None and eff == oom_ceiling)
            else "modelfile_num_ctx"
        )
        return eff, send_explicit, source

    # Prevent cold stock 256k x NUM_PARALLEL refusal-to-load
    if native_max_ctx is not None and native_max_ctx > COLD_STOCK_SAFE_CAP_CTX:
        eff = min(COLD_STOCK_SAFE_CAP_CTX, cap) if cap is not None else COLD_STOCK_SAFE_CAP_CTX
        source = (
            "oom_stepdown"
            if (oom_ceiling is not None and eff == oom_ceiling)
            else "cold_stock_128k_cap"
        )
        return eff, True, source

    if native_max_ctx is not None:
        eff = min(native_max_ctx, cap) if cap is not None else native_max_ctx
        return eff, True, "native_max_ctx"

    fallback = (
        min(DEFAULT_FALLBACK_OLLAMA_CTX, cap) if cap is not None else DEFAULT_FALLBACK_OLLAMA_CTX
    )
    return fallback, True, "fallback"


def normalize_openai_models_urls(base_url: str) -> tuple[str, list[str], str]:
    """Return (root_url, ordered_models_urls, normalized_api_v1_base) for OpenAI / Open WebUI."""
    base = base_url.strip().rstrip("/")
    parsed = urllib.parse.urlsplit(base)
    path = parsed.path.rstrip("/")

    root_path = path
    for suffix in ("/api/v1", "/api", "/v1"):
        if root_path.endswith(suffix):
            root_path = root_path[: -len(suffix)]
            break
    root_url = urllib.parse.urlunsplit((parsed.scheme, parsed.netloc, root_path, "", "")).rstrip(
        "/"
    )

    if path.endswith("/api/v1"):
        models_urls = [f"{base}/models", f"{root_url}/api/models"]
        api_v1_base = base
    elif path.endswith("/v1"):
        models_urls = [f"{base}/models"]
        api_v1_base = base
    elif path.endswith("/api"):
        models_urls = [f"{base}/v1/models", f"{base}/models"]
        api_v1_base = f"{base}/v1"
    else:
        models_urls = [f"{base}/v1/models", f"{base}/models", f"{base}/api/v1/models"]
        api_v1_base = f"{base}/api/v1"

    return root_url, models_urls, api_v1_base


def _as_dict(value: object) -> dict[str, Any]:
    return value if isinstance(value, dict) else {}


def parse_openai_model_entry(entry: object, *, model_id: str = "") -> ParsedModelMetadata:
    """Parse OpenAI-compatible /models entry (OpenWebUI, vLLM, LM Studio, llama.cpp, LiteLLM)."""
    if not isinstance(entry, dict):
        return ParsedModelMetadata(
            model_id=model_id,
            is_embedding=is_embedding_model_name(model_id),
        )

    resolved_id = str(entry.get("id") or entry.get("model") or model_id).strip()
    owned_by = str(entry.get("owned_by") or "").strip().lower()
    is_embed = is_embedding_model_name(resolved_id)

    # 1. Open WebUI Ollama model
    ollama_obj = entry.get("ollama")
    if owned_by == "ollama" or isinstance(ollama_obj, dict):
        info_obj = _as_dict(entry.get("info"))
        params_obj = _as_dict(info_obj.get("params"))
        meta_obj = _as_dict(info_obj.get("meta"))
        ollama_dict = _as_dict(ollama_obj)

        info_params_num_ctx = _pos_int(params_obj.get("num_ctx"))
        native_max_ctx = extract_context_length_from_model_info(ollama_dict.get("model_info"))
        modelfile_num_ctx = parse_modelfile_num_ctx(
            ollama_dict.get("parameters"),
            ollama_dict.get("modelfile"),
        )
        caps_raw = meta_obj.get("capabilities")
        if caps_raw is None:
            caps_raw = ollama_dict.get("capabilities")
        supports_tools, caps_embed, supports_vision, supports_thinking = (
            _parse_capabilities_extended(caps_raw)
        )
        return ParsedModelMetadata(
            model_id=resolved_id,
            backend_flavor="openwebui_ollama",
            native_max_ctx_tokens=native_max_ctx,
            info_params_num_ctx=info_params_num_ctx,
            modelfile_num_ctx=modelfile_num_ctx,
            supports_tools=supports_tools,
            supports_vision=supports_vision,
            supports_thinking=supports_thinking,
            is_embedding=is_embed or caps_embed,
        )

    # 2. vLLM
    max_model_len = _pos_int(entry.get("max_model_len"))
    if max_model_len is not None or owned_by == "vllm":
        return ParsedModelMetadata(
            model_id=resolved_id,
            backend_flavor="vllm",
            native_max_ctx_tokens=max_model_len,
            max_output_tokens=_pos_int(entry.get("max_output_tokens")),
            is_embedding=is_embed,
        )

    # 3. LM Studio
    loaded_ctx = _pos_int(entry.get("loaded_context_length"))
    lm_max_ctx = _pos_int(entry.get("max_context_length"))
    lm_type = str(entry.get("type") or "").strip().lower()
    if loaded_ctx is not None or lm_max_ctx is not None or lm_type in ("llm", "vlm", "embeddings"):
        if lm_type == "embeddings":
            is_embed = True
        supports_tools, caps_embed, supports_vision, supports_thinking = (
            _parse_capabilities_extended(entry.get("capabilities"))
        )
        if isinstance(entry.get("tool_use"), bool):
            supports_tools = bool(entry["tool_use"])
        return ParsedModelMetadata(
            model_id=resolved_id,
            backend_flavor="lmstudio",
            native_max_ctx_tokens=lm_max_ctx or _pos_int(entry.get("context_length")),
            slot_ctx_tokens=loaded_ctx,
            max_output_tokens=_pos_int(entry.get("max_output_tokens")),
            supports_tools=supports_tools,
            supports_vision=supports_vision,
            supports_thinking=supports_thinking,
            is_embedding=is_embed or caps_embed,
        )

    # 4. llama.cpp
    meta = _as_dict(entry.get("meta"))
    n_ctx_train = _pos_int(meta.get("n_ctx_train"))
    if n_ctx_train is not None or owned_by == "llamacpp":
        return ParsedModelMetadata(
            model_id=resolved_id,
            backend_flavor="llamacpp",
            native_max_ctx_tokens=n_ctx_train,
            slot_ctx_tokens=_pos_int(entry.get("n_ctx")),
            is_embedding=is_embed,
        )

    # 5. LiteLLM / Generic OpenAI-compatible
    model_info_obj = _as_dict(entry.get("model_info"))
    max_input = _pos_int(entry.get("max_input_tokens")) or _pos_int(
        model_info_obj.get("max_input_tokens")
    )
    max_out = (
        _pos_int(entry.get("max_output_tokens"))
        or _pos_int(model_info_obj.get("max_output_tokens"))
        or _pos_int(entry.get("max_completion_tokens"))
        or _pos_int(model_info_obj.get("max_tokens"))
    )
    generic_ctx = (
        max_input or _pos_int(entry.get("context_length")) or _pos_int(entry.get("context_window"))
    )
    flavor = "litellm" if (max_input is not None or model_info_obj) else "openai_compat"
    supports_tools, caps_embed, supports_vision, supports_thinking = _parse_capabilities_extended(
        entry.get("capabilities")
    )
    if isinstance(model_info_obj.get("supports_function_calling"), bool):
        supports_tools = bool(model_info_obj["supports_function_calling"])
    return ParsedModelMetadata(
        model_id=resolved_id,
        backend_flavor=flavor,
        native_max_ctx_tokens=generic_ctx,
        max_output_tokens=max_out,
        supports_tools=supports_tools,
        supports_vision=supports_vision,
        supports_thinking=supports_thinking,
        is_embedding=is_embed or caps_embed,
    )


def parse_gemini_model_entry(entry: object, *, model_id: str = "") -> ParsedModelMetadata:
    """Parse Gemini /v1beta/models entry or google-genai Model object."""
    if isinstance(entry, dict):
        raw_name = str(entry.get("name") or model_id)
        resolved = raw_name.removeprefix("models/")
        in_limit = _pos_int(entry.get("inputTokenLimit")) or _pos_int(
            entry.get("input_token_limit")
        )
        out_limit = _pos_int(entry.get("outputTokenLimit")) or _pos_int(
            entry.get("output_token_limit")
        )
        methods_raw = entry.get("supportedGenerationMethods") or entry.get(
            "supported_generation_methods"
        )
    else:
        raw_name = str(getattr(entry, "name", None) or model_id)
        resolved = raw_name.removeprefix("models/")
        in_limit = _pos_int(getattr(entry, "input_token_limit", None))
        out_limit = _pos_int(getattr(entry, "output_token_limit", None))
        methods_raw = getattr(entry, "supported_generation_methods", None)

    is_embed = is_embedding_model_name(resolved)
    if isinstance(methods_raw, (list, tuple)) and methods_raw:
        lowered = [str(m).strip().lower() for m in methods_raw]
        if "embedcontent" in lowered and "generatecontent" not in lowered:
            is_embed = True

    return ParsedModelMetadata(
        model_id=resolved,
        backend_flavor="gemini",
        native_max_ctx_tokens=in_limit,
        max_output_tokens=out_limit,
        supports_tools=None if is_embed else True,
        is_embedding=is_embed,
    )


def evaluate_task_eligibility(  # noqa: PLR0913
    *,
    model: str,
    task_kind: str,
    is_embedding: bool,
    supports_tools: bool | None,
    effective_ctx_tokens: int | None,
    max_output_tokens: int | None,
    ctx_known: bool,
) -> tuple[bool, str | None, str | None]:
    """Evaluate whether a model satisfies task_kind minimum requirements."""
    req = get_task_requirements(task_kind)
    if req.exclude_embedding and is_embedding:
        return (
            False,
            "EMBEDDING_MODEL",
            f"Model '{model}' is an embedding model and cannot execute {req.task_kind}",
        )
    if req.requires_tools and supports_tools is False:
        return (
            False,
            "NO_TOOL_SUPPORT",
            f"Model '{model}' does not advertise tool-calling capability",
        )
    if ctx_known and effective_ctx_tokens is not None and effective_ctx_tokens < req.min_ctx_tokens:
        code = (
            "CONTEXT_BELOW_MIN_16K"
            if req.min_ctx_tokens == _MIN_AGENT_GATE_CTX
            else "CONTEXT_BELOW_MIN"
        )
        return (
            False,
            code,
            (
                f"Model '{model}' context ({effective_ctx_tokens} tokens) is below "
                f"minimum {req.min_ctx_tokens} tokens required for {req.task_kind}"
            ),
        )
    if max_output_tokens is not None and max_output_tokens < req.min_output_tokens:
        code = (
            "OUTPUT_BELOW_MIN_4K"
            if req.min_output_tokens == _OLLAMA_FLOOR_CTX
            else "OUTPUT_BELOW_MIN"
        )
        return (
            False,
            code,
            (
                f"Model '{model}' max output ({max_output_tokens} tokens) is below "
                f"minimum {req.min_output_tokens} tokens required for {req.task_kind}"
            ),
        )
    return True, None, None


def is_oom_error_body(text: str) -> bool:
    """Return True if an HTTP 500 error body indicates a context/VRAM allocation failure."""
    lowered = text.lower()
    return any(marker in lowered for marker in OOM_ERROR_MARKERS)


def next_oom_stepdown_ctx(current_ctx: int | None, *, min_exclusive: int = 0) -> int | None:
    """Return next smaller num_ctx from OOM_STEPDOWN_LADDER strictly below current_ctx."""
    for candidate in OOM_STEPDOWN_LADDER:
        if current_ctx is not None and candidate >= current_ctx:
            continue
        if candidate <= min_exclusive:
            continue
        return candidate
    return None


def try_parse_json_dict(resp: object) -> dict[str, Any] | None:
    """Safely parse a dict JSON response, returning None on HTML/non-JSON or non-dict payloads."""
    try:
        json_fn = getattr(resp, "json", None)
        if not callable(json_fn):
            return None
        parsed = json_fn()
    except (ValueError, TypeError):
        return None
    if isinstance(parsed, dict):
        return parsed
    return None
