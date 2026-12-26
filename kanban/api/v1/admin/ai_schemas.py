# Copyright 2026 Kanban Platform Contributors
# Apache-2.0 License. See LICENSE for details.
"""Pydantic schemas for AI provider configuration and budget administration (KB-P5-05b)."""

from __future__ import annotations

import uuid  # noqa: TC003
from datetime import date  # noqa: TC003
from typing import Any, Literal

from pydantic import BaseModel, ConfigDict, Field, SecretStr, field_validator

_MAX_KEY_LENGTH = 512
_MIN_TIMEOUT_MS = 1000
_MAX_TIMEOUT_MS = 3_600_000
_MIN_NUM_CTX = 2048
_MAX_NUM_CTX = 2_097_152


def _validate_provider_settings(v: dict[str, Any] | None) -> dict[str, Any] | None:
    """Validate optional timeout_ms, cutoff_timeout_ms, num_ctx, and max_context_tokens keys."""
    if v is None:
        return v
    for key in ("timeout_ms", "cutoff_timeout_ms"):
        if key in v and v[key] is not None:
            val = v[key]
            if (
                isinstance(val, bool)
                or not isinstance(val, int)
                or val < _MIN_TIMEOUT_MS
                or val > _MAX_TIMEOUT_MS
            ):
                msg = f"settings.{key} must be between {_MIN_TIMEOUT_MS} and {_MAX_TIMEOUT_MS}"
                raise ValueError(msg)
    for ctx_key in ("num_ctx", "max_context_tokens"):
        if ctx_key in v and v[ctx_key] is not None:
            num_ctx_val = v[ctx_key]
            if (
                isinstance(num_ctx_val, bool)
                or not isinstance(num_ctx_val, int)
                or num_ctx_val < _MIN_NUM_CTX
                or num_ctx_val > _MAX_NUM_CTX
            ):
                msg = f"settings.{ctx_key} must be between {_MIN_NUM_CTX} and {_MAX_NUM_CTX}"
                raise ValueError(msg)
    return v


class ProviderConfigPublic(BaseModel):
    """Public representation of an AI provider configuration with write-only key custody."""

    model_config = ConfigDict(extra="forbid")

    id: uuid.UUID = Field(description="Unique AI provider configuration UUID")
    provider_kind: str = Field(
        description="Provider kind identifier (e.g. openai, gemini, ollama, custom)"
    )
    display_name: str = Field(description="Human-readable provider display label")
    base_url: str | None = Field(
        default=None, description="Optional custom HTTP base URL for provider endpoint"
    )
    model_allowlist: list[str] = Field(
        description="List of model names authorized for completions on this provider"
    )
    residency_tier: str = Field(
        description="Data residency classification tier (e.g. us-east, eu-central, local)"
    )
    priority: int = Field(description="Provider fallback priority order (lower evaluates first)")
    settings: dict[str, Any] = Field(
        default_factory=dict,
        description="Arbitrary provider-specific configuration key-value pairs",
    )
    api_key_set: bool = Field(
        description="Whether an API secret key has been configured (key itself is write-only)"
    )
    is_enabled: bool = Field(description="Whether the provider configuration is currently enabled")
    project_id: uuid.UUID | None = Field(
        default=None, description="Owning project UUID if scoped to a project, null for workspace"
    )


class ProviderConfigCreate(BaseModel):
    """Payload for creating a new AI provider configuration."""

    model_config = ConfigDict(extra="forbid")

    provider_kind: str = Field(
        description="Provider kind identifier (e.g. openai, gemini, ollama, custom)"
    )
    display_name: str = Field(
        min_length=1, max_length=80, description="Human-readable provider display label"
    )
    model_allowlist: list[str] = Field(
        default_factory=list, description="List of authorized model names"
    )
    residency_tier: str = Field(default="default", description="Data residency tier classification")
    base_url: str | None = Field(
        default=None, description="Optional custom HTTP base URL for provider"
    )
    priority: int = Field(
        default=100, description="Provider fallback priority order (lower evaluates first)"
    )
    settings: dict[str, Any] = Field(
        default_factory=dict, description="Provider-specific configuration dictionary"
    )
    project_id: uuid.UUID | None = Field(
        default=None, description="Optional project UUID if scoping to a single project"
    )
    is_enabled: bool = Field(
        default=True, description="Whether to immediately enable this provider"
    )
    api_key: SecretStr | None = Field(
        default=None, description="Secret API key credential (stored using envelope encryption)"
    )

    @field_validator("api_key")
    @classmethod
    def _validate_api_key_len(cls, v: SecretStr | None) -> SecretStr | None:
        if v is not None and len(v.get_secret_value()) > _MAX_KEY_LENGTH:
            msg = f"api_key length exceeds {_MAX_KEY_LENGTH} characters"
            raise ValueError(msg)
        return v

    @field_validator("settings", "settings_json", check_fields=False)
    @classmethod
    def _validate_settings_timeouts(cls, v: dict[str, Any] | None) -> dict[str, Any] | None:
        return _validate_provider_settings(v)


class ProviderConfigUpdate(BaseModel):
    """Payload for updating an existing AI provider configuration."""

    model_config = ConfigDict(extra="forbid")

    display_name: str | None = Field(
        default=None, min_length=1, max_length=80, description="Updated display label"
    )
    model_allowlist: list[str] | None = Field(
        default=None, description="Updated list of authorized model names"
    )
    residency_tier: str | None = Field(
        default=None, description="Updated data residency tier classification"
    )
    base_url: str | None = Field(
        default=None, description="Updated custom HTTP base URL for provider"
    )
    priority: int | None = Field(default=None, description="Updated fallback priority order")
    settings: dict[str, Any] | None = Field(
        default=None, description="Updated provider-specific configuration dictionary"
    )
    is_enabled: bool | None = Field(
        default=None, description="Updated provider enablement status toggle"
    )
    api_key: SecretStr | None = Field(
        default=None, description="Updated secret API key (pass null to clear existing key)"
    )

    @field_validator("api_key")
    @classmethod
    def _validate_api_key_len(cls, v: SecretStr | None) -> SecretStr | None:
        if v is not None and len(v.get_secret_value()) > _MAX_KEY_LENGTH:
            msg = f"api_key length exceeds {_MAX_KEY_LENGTH} characters"
            raise ValueError(msg)
        return v

    @field_validator("settings", "settings_json", check_fields=False)
    @classmethod
    def _validate_settings_timeouts(cls, v: dict[str, Any] | None) -> dict[str, Any] | None:
        return _validate_provider_settings(v)


class BudgetRecord(BaseModel):
    """Active or historical token budget ledger row."""

    model_config = ConfigDict(extra="forbid")

    period_kind: Literal["daily", "monthly"] = Field(
        description="Accounting period tier: daily or monthly"
    )
    period_start: date = Field(description="Period start calendar date (YYYY-MM-DD)")
    token_cap: int = Field(
        ge=0, le=10_000_000_000, description="Configured maximum token budget cap"
    )
    tokens_used: int = Field(ge=0, description="Tokens committed and consumed in this period")
    tokens_reserved: int = Field(ge=0, description="Tokens currently held in active reservations")


class BudgetSetRequest(BaseModel):
    """Payload for setting or updating token caps."""

    model_config = ConfigDict(extra="forbid")

    provider_config_id: uuid.UUID = Field(description="Target AI provider configuration UUID")
    project_id: uuid.UUID | None = Field(
        default=None, description="Optional project UUID if setting a project-specific budget"
    )
    period_kind: Literal["daily", "monthly"] = Field(
        description="Budget period tier: daily or monthly"
    )
    token_cap: int = Field(ge=0, le=10_000_000_000, description="Target maximum token budget cap")


class ProviderReorderRequest(BaseModel):
    """Payload for atomically reordering AI providers."""

    model_config = ConfigDict(extra="forbid")

    ordered_ids: list[uuid.UUID] = Field(
        min_length=1, description="List of provider UUIDs in ascending priority order"
    )
    project_id: uuid.UUID | None = Field(
        default=None, description="Optional project UUID if reordering within a project scope"
    )


class ProviderProbeRequest(BaseModel):
    """Payload for probing or testing connection to an unsaved AI provider."""

    model_config = ConfigDict(extra="forbid")

    provider_kind: str = Field(description="Provider kind identifier (e.g. openai, gemini, ollama)")
    base_url: str | None = Field(default=None, description="Optional custom HTTP base URL")
    api_key: SecretStr | None = Field(default=None, description="Optional secret API key")
    settings_json: dict[str, Any] | None = Field(default=None, description="Optional settings")
    project_id: uuid.UUID | None = Field(
        default=None, description="Optional project UUID if probing within project scope"
    )

    @field_validator("api_key")
    @classmethod
    def _validate_api_key_len(cls, v: SecretStr | None) -> SecretStr | None:
        if v is not None and len(v.get_secret_value()) > _MAX_KEY_LENGTH:
            msg = f"api_key length exceeds {_MAX_KEY_LENGTH} characters"
            raise ValueError(msg)
        return v

    @field_validator("settings", "settings_json", check_fields=False)
    @classmethod
    def _validate_settings_timeouts(cls, v: dict[str, Any] | None) -> dict[str, Any] | None:
        return _validate_provider_settings(v)


class SavedProviderProbeRequest(BaseModel):
    """Optional payload when probing or testing an existing saved provider."""

    model_config = ConfigDict(extra="forbid")

    api_key: SecretStr | None = Field(
        default=None, description="Optional override API key (uses saved key if omitted)"
    )
    settings_json: dict[str, Any] | None = Field(
        default=None, description="Optional override settings (uses saved settings if omitted)"
    )

    @field_validator("api_key")
    @classmethod
    def _validate_api_key_len(cls, v: SecretStr | None) -> SecretStr | None:
        if v is not None and len(v.get_secret_value()) > _MAX_KEY_LENGTH:
            msg = f"api_key length exceeds {_MAX_KEY_LENGTH} characters"
            raise ValueError(msg)
        return v

    @field_validator("settings", "settings_json", check_fields=False)
    @classmethod
    def _validate_settings_timeouts(cls, v: dict[str, Any] | None) -> dict[str, Any] | None:
        return _validate_provider_settings(v)


class ExcludedModelInfo(BaseModel):
    """Diagnostic record for a probed model excluded by task eligibility rules."""

    model_config = ConfigDict(extra="forbid")

    id: str = Field(description="Discovered model identifier")
    reason_code: str = Field(description="Machine-readable exclusion reason code")
    message: str = Field(description="Human-readable exclusion explanation")


class ModelCapabilityInfo(BaseModel):
    """Normalized model capability and context limits discovered during probing."""

    model_config = ConfigDict(extra="forbid")

    backend_flavor: str = Field(default="unknown", description="Detected upstream server flavor")
    native_max_ctx_tokens: int | None = Field(
        default=None, description="Model native context limit"
    )
    slot_ctx_tokens: int | None = Field(default=None, description="Active loaded slot context size")
    effective_ctx_tokens: int | None = Field(
        default=None, description="Resolved effective context window"
    )
    max_output_tokens: int | None = Field(default=None, description="Maximum output token limit")
    supports_tools: bool | None = Field(
        default=None, description="Whether tool calling is supported"
    )
    supports_vision: bool | None = Field(
        default=None, description="Whether vision/image input is supported"
    )
    supports_thinking: bool | None = Field(
        default=None, description="Whether native reasoning/thinking output is supported"
    )
    is_embedding: bool = Field(default=False, description="Whether model is embedding-only")
    cpu_spill_detected: bool = Field(
        default=False, description="Whether active VRAM slot spills into CPU RAM"
    )
    source: str | None = Field(default=None, description="Context resolution source")


class ProviderProbeResult(BaseModel):
    """Structured diagnostic result of server-side model probing or connection test."""

    model_config = ConfigDict(extra="forbid")

    ok: bool = Field(description="Whether connection and probe succeeded")
    latency_ms: float = Field(ge=0.0, description="Round-trip latency in milliseconds")
    models: list[str] = Field(
        default_factory=list,
        description="List of discovered eligible model identifiers",
    )
    model_count: int = Field(ge=0, description="Count of discovered eligible models")
    error_code: str | None = Field(default=None, description="Diagnostic error code if failed")
    message: str | None = Field(default=None, description="Human-readable status or error message")
    excluded_models: list[ExcludedModelInfo] = Field(
        default_factory=list,
        description=(
            "Models excluded by task eligibility gate (embedding, no tools, <16k ctx, <4k output)"
        ),
    )
    model_capabilities: dict[str, ModelCapabilityInfo] = Field(
        default_factory=dict,
        description="Capability and context metadata per discovered model ID",
    )
    backend_flavor: str | None = Field(
        default=None,
        description=(
            "Detected upstream backend flavor (e.g. ollama, openwebui_ollama, vllm, gemini)"
        ),
    )
    server_max_ctx_tokens: int | None = Field(
        default=None,
        description="Maximum context window probed across discovered models on this server",
    )


class AISettingsPublic(BaseModel):
    """Workspace AI runtime settings including air gap policy."""

    model_config = ConfigDict(extra="forbid")

    air_gap_mode: bool = Field(description="Whether air-gap zero-egress mode is enforced")
