# Copyright 2026 Kanban Platform Contributors
# Apache-2.0 License. See LICENSE for details.
"""Live agent validation service orchestrating 3-phase canary probes (KAN-557)."""

from __future__ import annotations

import asyncio
import contextlib
import ipaddress
import os
import time
import urllib.parse
from collections.abc import Callable
from dataclasses import dataclass
from pathlib import Path
from typing import TYPE_CHECKING, Any, Final, Literal, cast

from pydantic import BaseModel, ConfigDict, HttpUrl, SecretStr
from sqlalchemy import or_, select

from agent.budget import BudgetEnforcer, BudgetExceeded, Reservation
from agent.cli_report import (
    ExitCode,
    ReportMetrics,
    SchemaStatus,
    ValidationReport,
    map_exception_to_exit_code,
    render_report,
)
from agent.harnesses.remote_runner import RemoteRunnerHarness
from agent.providers.air_gap import AirGapGuard
from agent.providers.base import ToolCallStep, ToolProbingProvider
from agent.providers.errors import EgressDenied, ProviderError
from agent.providers.gemini import GeminiSettings, infer_gemini_mode
from agent.providers.net_guard import (
    EgressPolicy,
    build_pinned_transport,
    is_local_base_url,
    resolve_and_pin_egress,
)
from agent.providers.ollama import OllamaProvider, OllamaSettings
from agent.providers.openai_provider import OpenAISettings
from agent.providers.registry import build_provider
from agent.runners.cli_pipe import CliPipeHarness
from agent.testing.fixtures import Cassette, FixtureLLMProvider, load_cassette
from agent.validation.canary import (
    VALIDATION_CANARY_TOOL_NAME,
    CanaryProbeOutcome,
    run_cli_canary_probe,
    run_provider_canary_probe,
    run_remote_runner_canary_probe,
    scrub_canary_secrets,
)
from database.models.ai import AIProviderConfig
from database.models.workspace_settings import WorkspaceSettings
from kanban.agents.cli_policy import CliPolicyError, validate_cli_args
from kanban.ai_config.net_guard import (
    LOCAL_AND_PRIVATE_CIDRS,
    EgressDeniedError,
    Resolver,
)
from kanban.ai_config.service import (
    AIConfigNotFoundError,
    AIConfigValidationError,
    AIProviderConfigService,
    EnvelopeIntegrityError,
    validate_base_url,
)
from kanban.runners.hub import RunnerWssHub, get_global_hub
from kanban.sandbox.probe import SandboxUnavailableError
from kanban.security.scrubber import scrub_text
from kanban.security.validation_mcp_tokens import (
    MAX_VALIDATION_TTL_SECONDS,
    ValidationProbeStore,
    zeroize_bytearray,
)

if TYPE_CHECKING:
    import uuid

    from sqlalchemy.ext.asyncio import AsyncSession

    from database.models.agent_definition import AgentDefinition
    from database.session import RLSSessionFactory
    from kanban.security.envelope import KekProvider

__all__ = [
    "MAX_VALIDATION_TIMEOUT_MS",
    "VALIDATION_RESERVATION_TOKENS",
    "AgentValidationOutcome",
    "AgentValidationService",
]

MAX_VALIDATION_TIMEOUT_MS: Final[int] = 20_000
VALIDATION_RESERVATION_TOKENS: Final[int] = 512
_MIN_OLLAMA_NUM_CTX: Final[int] = 2048
_MAX_CONTEXT_TOKENS: Final[int] = 2_097_152
_DEFAULT_FIXTURE_CASSETTE_PATH: Final[Path] = Path("tests/fixtures/ai/canary_ping_ok.yaml")

_POLICY_VIOLATION_CODES: Final[frozenset[str]] = frozenset(
    {
        "BANNED_CLI_FLAG",
        "CODEX_SANDBOX_OVERRIDE",
        "CLI_BINARY_NOT_ALLOWLISTED",
        "CLI_ARGS_INVALID",
        "MODEL_NOT_ALLOWLISTED",
        "MODEL_INELIGIBLE_FOR_TASK",
        "AIR_GAP_EGRESS_DENIED",
        "OLLAMA_METADATA_DENIED",
        "OLLAMA_CIDR_DENIED",
        "EGRESS_DENIED",
        "SSRF_BLOCKED",
        "AI_BUDGET_EXCEEDED",
        "TOOL_CALLING_UNSUPPORTED",
    }
)

_REMEDIATION_HINTS: Final[dict[str, str]] = {
    "BANNED_CLI_FLAG": (
        "Remove banned or unsafe CLI flags and verify the binary is in the "
        "platform allowlist (agy, codex, gemini-cli, claude-code)."
    ),
    "CODEX_SANDBOX_OVERRIDE": (
        "Codex CLI agents must preserve the pinned prefix 'exec -s read-only -' "
        "without overriding sandbox mode."
    ),
    "CLI_BINARY_NOT_ALLOWLISTED": (
        "Select an allowlisted CLI binary (agy, codex, gemini-cli, claude-code)."
    ),
    "CLI_ARGS_INVALID": (
        "Check CLI arguments for control characters, empty strings, or excessive lengths."
    ),
    "PROVIDER_NOT_CONFIGURED": (
        "Configure and enable a matching AI Provider in Admin -> AI Providers for this "
        "workspace or project."
    ),
    "MODEL_NOT_ALLOWLISTED": (
        "Select a model listed in the enabled AI Provider's model_allowlist, or add this "
        "model_id to the provider allowlist."
    ),
    "AIR_GAP_EGRESS_DENIED": (
        "Air-gap mode is active in this workspace. Switch the agent to a local Ollama or "
        "private LAN provider, or disable air-gap mode."
    ),
    "OLLAMA_METADATA_DENIED": (
        "The provider base_url resolved to a forbidden metadata or link-local IP address. "
        "Verify the endpoint hostname and DNS records."
    ),
    "OLLAMA_CIDR_DENIED": (
        "The provider base_url resolved outside allowed local or private CIDR ranges."
    ),
    "EGRESS_DENIED": (
        "Outbound network egress was blocked by SSRF or air-gap policy. Verify the base_url."
    ),
    "SSRF_BLOCKED": (
        "The provider base_url was blocked by SSRF protection. Verify the endpoint URL."
    ),
    "AI_BUDGET_EXCEEDED": (
        "Token budget cap exhausted for this AI provider. Increase the daily or monthly "
        "token cap in Admin -> AI Providers and retry."
    ),
    "TOOL_NOT_CALLED": (
        "The model or agent completed without calling kanban_validation_ping. Verify the "
        "model supports structured tool calling and system instructions do not suppress tools."
    ),
    "WRONG_TOOL_CALLED": (
        "The model or agent called an unexpected tool instead of kanban_validation_ping."
    ),
    "MULTIPLE_TOOLS_CALLED": (
        "The model or agent emitted multiple tool calls; validation requires exactly 1 call."
    ),
    "SCHEMA_INVALID": (
        "Tool call arguments failed strict schema validation (requires echo_nonce and "
        "probe_status='ready')."
    ),
    "NONCE_MISMATCH": (
        "The echo_nonce returned by kanban_validation_ping did not match the per-run "
        "challenge nonce."
    ),
    "TOOL_CALLING_UNSUPPORTED": (
        "The configured model or provider rejected tool definitions. Choose a tool-capable model."
    ),
    "MODEL_INELIGIBLE_FOR_TASK": (
        "The configured model is ineligible for this task (e.g. embedding model, lacks tool "
        "calling, or context/output limit is below the task minimum). "
        "Select a tool-capable chat model."
    ),
    "RUNNER_OFFLINE": (
        "No online remote runner is connected to this pool. Start or enroll a runner "
        "node in the workspace pool and retry."
    ),
    "REMOTE_RUNNER_POOL_OFFLINE": (
        "No online remote runner is connected to this pool. Start or enroll a runner "
        "node in the workspace pool and retry."
    ),
    "REMOTE_RUNNER_DISCONNECTED": (
        "The remote runner disconnected during probe execution. Check runner host logs."
    ),
    "REMOTE_RUNNER_REVOKED": ("The remote runner certificate was revoked during probe execution."),
    "SANDBOX_UNAVAILABLE_IN_STANDALONE": (
        "The nsjail user-namespace sandbox required for cli_pipe probes is unavailable "
        "in this host environment."
    ),
    "NSJAIL_UNAVAILABLE": (
        "The nsjail user-namespace sandbox required for cli_pipe probes is unavailable."
    ),
    "TIMEOUT": (
        "Validation probe exceeded the 20,000 ms hard timeout cap without completing "
        "the canary tool call."
    ),
    "GATE_TIMEOUT": (
        "Validation probe exceeded the 20,000 ms hard timeout cap without completing "
        "the canary tool call."
    ),
    "ENVELOPE_INTEGRITY_ERROR": (
        "Stored AI provider API key failed envelope decryption integrity verification. "
        "Re-save the provider API key in Admin -> AI Providers."
    ),
    "PROVIDER_CONFIG_INVALID": (
        "AI provider configuration is incomplete or invalid (for example, missing API key "
        "or malformed base_url)."
    ),
    "UNSUPPORTED_HARNESS": ("Unsupported agent harness_kind configured on this agent definition."),
}

type ProviderFactory = Callable[
    [AIProviderConfig, bytearray | None, int],
    ToolProbingProvider,
]
type CliHarnessFactory = Callable[[dict[str, Any], int], CliPipeHarness]
type RemoteHarnessFactory = Callable[[RunnerWssHub, dict[str, Any], int], RemoteRunnerHarness]
type SessionOpener = Callable[[], contextlib.AbstractAsyncContextManager[AsyncSession]]


class AgentValidationOutcome(BaseModel):
    """Canonical result model returned by AgentValidationService."""

    model_config = ConfigDict(frozen=True, extra="forbid")

    valid: bool
    exit_code: int
    status: str
    command: str = "validate-tool-call"
    latency_ms: float
    tokens_in: int
    tokens_out: int
    rendered_context: str
    tool_trace: str
    report_text: str
    tool_calls_count: int = 0
    canary_verified: bool = False
    session_killed_cleanly: bool = False
    error_code: str | None = None
    remediation_hint: str | None = None


@dataclass(slots=True)
class _PreparedProbe:
    """Ephemeral Phase 1 output released cleanly before Phase 2 external execution."""

    harness_kind: str
    effective_timeout_ms: int
    safe_agent_def: dict[str, Any]
    workspace_id: uuid.UUID
    principal_id: uuid.UUID
    slug: str
    system_instructions_md: str
    provider: ToolProbingProvider | None = None
    model_id: str | None = None
    provider_kind: str | None = None
    provider_config_id: uuid.UUID | None = None
    project_id: uuid.UUID | None = None
    reservation: Reservation | None = None
    runner_hub: RunnerWssHub | None = None
    mcp_agent_url: str = ""
    early_failure: AgentValidationOutcome | None = None


class _InlineFixtureProvider(FixtureLLMProvider):
    """Fallback single-cassette fixture provider when replaying canonical canary YAML."""

    def _find_matching_cassette(
        self,
        *,
        model: str,
        prompt: str,
        metadata: dict[str, str],
    ) -> Cassette:
        if len(self._cassettes) == 1:
            return self._cassettes[0]
        return super()._find_matching_cassette(model=model, prompt=prompt, metadata=metadata)


def _inline_canary_cassette() -> Cassette:
    return Cassette.model_validate(
        {
            "cassette_version": 1,
            "matcher": {},
            "simulated_ttft_ms": 2.0,
            "usage": {"prompt_tokens": 32, "completion_tokens": 16},
            "tool_script": [
                {
                    "call": {
                        "tool": VALIDATION_CANARY_TOOL_NAME,
                        "args": {
                            "echo_nonce": "{{challenge_nonce}}",
                            "probe_status": "ready",
                        },
                    }
                }
            ],
        }
    )


def _scrub(text_val: str) -> str:
    return scrub_text(scrub_canary_secrets(text_val))


def _remediation_for(error_code: str, fallback: str | None = None) -> str:
    if error_code in _REMEDIATION_HINTS:
        return _REMEDIATION_HINTS[error_code]
    if fallback:
        return _scrub(fallback)
    return "Inspect agent configuration, provider connectivity, and retry validation."


def _classify_status(error_code: str, exit_code: int) -> str:
    if error_code in ("TIMEOUT", "GATE_TIMEOUT"):
        return "timeout"
    if error_code in _POLICY_VIOLATION_CODES:
        return "policy_violation"
    if exit_code == ExitCode.SCHEMA_OR_POLICY_VIOLATION:
        return "failed"
    return "error"


@dataclass(frozen=True, slots=True)
class _FailureSpec:
    rendered_context: str
    error_code: str
    detail: str
    exit_code: int = ExitCode.SCHEMA_OR_POLICY_VIOLATION
    status: str | None = None
    latency_ms: float = 0.0
    tokens_in: int = 0
    tokens_out: int = 0
    tool_trace_steps: tuple[ToolCallStep, ...] = ()
    tool_calls_count: int = 0
    session_killed_cleanly: bool = True
    remediation_hint: str | None = None


def _build_failure_outcome(spec: _FailureSpec) -> AgentValidationOutcome:
    clean_context = _scrub(spec.rendered_context)
    clean_detail = _scrub(spec.detail)
    clean_status = spec.status or _classify_status(spec.error_code, spec.exit_code)
    clean_hint = _scrub(spec.remediation_hint or _remediation_for(spec.error_code, clean_detail))
    report = ValidationReport(
        command="validate-tool-call",
        rendered_context=clean_context,
        tool_trace=spec.tool_trace_steps,
        metrics=ReportMetrics(
            ttft_ms=None,
            total_latency_ms=spec.latency_ms,
            prompt_tokens=spec.tokens_in,
            completion_tokens=spec.tokens_out,
        ),
        schema_status=SchemaStatus(
            valid=False,
            status=clean_status,
            error_code=spec.error_code,
            detail=clean_detail,
        ),
    )
    report_text = _scrub(render_report(report, "text"))
    if spec.tool_trace_steps:
        names = ", ".join(s.tool for s in spec.tool_trace_steps)
        tool_trace_str = f"Calls: {len(spec.tool_trace_steps)}; Tools: {names}"
    else:
        tool_trace_str = "Calls: 0; Tools: (none)"
    return AgentValidationOutcome(
        valid=False,
        exit_code=int(spec.exit_code),
        status=clean_status,
        command="validate-tool-call",
        latency_ms=round(spec.latency_ms, 2),
        tokens_in=spec.tokens_in,
        tokens_out=spec.tokens_out,
        rendered_context=clean_context,
        tool_trace=tool_trace_str,
        report_text=report_text,
        tool_calls_count=spec.tool_calls_count,
        canary_verified=False,
        session_killed_cleanly=spec.session_killed_cleanly,
        error_code=spec.error_code,
        remediation_hint=clean_hint,
    )


def _parse_allowed_cidrs(
    settings_json: dict[str, Any],
) -> tuple[ipaddress.IPv4Network | ipaddress.IPv6Network, ...]:
    raw_cidrs = settings_json.get("allowed_ollama_cidrs") or settings_json.get("allowed_cidrs")
    if isinstance(raw_cidrs, (list, tuple)) and raw_cidrs:
        parsed: list[ipaddress.IPv4Network | ipaddress.IPv6Network] = []
        for entry in raw_cidrs:
            with contextlib.suppress(ValueError):
                parsed.append(ipaddress.ip_network(str(entry), strict=False))
        if parsed:
            return tuple(parsed)
    return LOCAL_AND_PRIVATE_CIDRS


def _extract_mcp_agent_url(app_state: object | None, explicit_url: str | None) -> str:
    if explicit_url is not None:
        return explicit_url
    if app_state is not None:
        settings_obj = getattr(app_state, "settings", None)
        pub_url = getattr(settings_obj, "public_base_url", None) if settings_obj else None
        if isinstance(pub_url, str) and pub_url.strip():
            return f"{pub_url.strip().rstrip('/')}/mcp/agent"
    return ""


async def _is_air_gap_active(
    session: AsyncSession,
    workspace_id: uuid.UUID,
    app_state: object | None,
) -> bool:
    env_val = os.environ.get("KANBAN_AIR_GAP_MODE") or os.environ.get("KB_AIR_GAP_MODE", "")
    if env_val.strip().lower() in ("true", "1", "yes"):
        return True
    if app_state is not None:
        app_settings = getattr(app_state, "settings", None)
        if bool(getattr(app_settings, "air_gap_mode", False)):
            return True
    stmt = select(WorkspaceSettings.air_gap_mode).where(
        WorkspaceSettings.workspace_id == workspace_id
    )
    val = (await session.execute(stmt)).scalar_one_or_none()
    return bool(val) if val is not None else False


def _build_ollama_provider(
    config: AIProviderConfig,
    api_key_str: str | None,
    *,
    timeout_s: float,
    max_ctx_val: int | None,
    resolver: Resolver | None,
) -> ToolProbingProvider:
    settings_json = dict(config.settings_json or {})
    base_url_str = config.base_url or "http://127.0.0.1:11434"
    ollama_kwargs: dict[str, Any] = {
        "base_url": HttpUrl(base_url_str),
        "allowed_ollama_cidrs": _parse_allowed_cidrs(settings_json),
        "model_allowlist": tuple(config.model_allowlist),
        "read_timeout_s": timeout_s,
        "connect_timeout_s": min(2.0, timeout_s),
    }
    if api_key_str:
        ollama_kwargs["api_key"] = SecretStr(api_key_str)
    raw_num_ctx = settings_json.get("num_ctx")
    if (
        raw_num_ctx is not None
        and not isinstance(raw_num_ctx, bool)
        and isinstance(raw_num_ctx, int)
        and _MIN_OLLAMA_NUM_CTX <= raw_num_ctx <= _MAX_CONTEXT_TOKENS
    ):
        ollama_kwargs["num_ctx"] = int(raw_num_ctx)
    if max_ctx_val is not None:
        ollama_kwargs["max_context_tokens"] = max_ctx_val
    if resolver is not None:
        return cast(
            "ToolProbingProvider",
            OllamaProvider(OllamaSettings(**ollama_kwargs), resolver=resolver),
        )
    return cast("ToolProbingProvider", build_provider("ollama", OllamaSettings(**ollama_kwargs)))


def _build_openai_provider(  # noqa: PLR0913
    config: AIProviderConfig,
    api_key_str: str | None,
    *,
    timeout_s: float,
    max_ctx_val: int | None,
    resolver: Resolver | None,
    air_gap_active: bool,
) -> ToolProbingProvider:
    openai_settings = OpenAISettings(
        api_key=SecretStr(api_key_str) if api_key_str else None,
        base_url=HttpUrl(config.base_url) if config.base_url else None,
        model_allowlist=tuple(config.model_allowlist),
        timeout_s=timeout_s,
        max_context_tokens=max_ctx_val,
        residency_tier=config.residency_tier or "openai-zdr-us",
    )
    openai_base = config.base_url or "https://api.openai.com/v1"
    allow_local = air_gap_active or is_local_base_url(openai_base)
    oa_transport = build_pinned_transport(
        raw_base_url=openai_base,
        resolver=resolver,
        policy=EgressPolicy(
            allowed_cidrs=LOCAL_AND_PRIVATE_CIDRS if allow_local else None,
            allow_private_ips=allow_local,
        ),
    )
    return cast(
        "ToolProbingProvider",
        build_provider("openai", openai_settings, transport=oa_transport),
    )


def _build_gemini_provider(  # noqa: PLR0913
    config: AIProviderConfig,
    api_key_str: str | None,
    *,
    timeout_s: float,
    max_ctx_val: int | None,
    resolver: Resolver | None,
    air_gap_active: bool,
) -> ToolProbingProvider:
    gemini_base_url = (
        HttpUrl(config.base_url)
        if config.base_url
        else (
            HttpUrl("https://generativelanguage.googleapis.com")
            if (api_key_str and api_key_str.startswith("AQ."))
            else None
        )
    )
    gemini_mode: Literal["vertex", "ai_studio_paid", "vertex_express"] = infer_gemini_mode(
        api_key_str, gemini_base_url
    )
    gemini_settings = GeminiSettings(
        mode=gemini_mode,
        api_key=SecretStr(api_key_str) if api_key_str else None,
        base_url=gemini_base_url,
        model_allowlist=tuple(config.model_allowlist),
        timeout_s=timeout_s,
        max_context_tokens=max_ctx_val,
    )
    raw_gemini_url = str(gemini_base_url) if gemini_base_url is not None else None
    allow_local = air_gap_active or is_local_base_url(raw_gemini_url)
    gem_transport = build_pinned_transport(
        raw_base_url=raw_gemini_url,
        resolver=resolver,
        policy=EgressPolicy(
            allowed_cidrs=LOCAL_AND_PRIVATE_CIDRS if allow_local else None,
            allow_private_ips=allow_local,
        ),
    )
    return cast(
        "ToolProbingProvider",
        build_provider("gemini", gemini_settings, transport=gem_transport),
    )


def _default_build_provider(  # noqa: PLR0913
    config: AIProviderConfig,
    api_key_ba: bytearray | None,
    effective_timeout_ms: int,
    *,
    default_cassette: Path | str | Cassette | None = None,
    resolver: Resolver | None = None,
    air_gap_active: bool = False,
) -> ToolProbingProvider:
    kind = config.provider_kind.strip().lower()
    timeout_s = max(1.0, float(effective_timeout_ms) / 1000.0)
    settings_json = dict(config.settings_json or {})

    if kind == "fixture":
        cas_target = default_cassette or _DEFAULT_FIXTURE_CASSETTE_PATH
        if isinstance(cas_target, Cassette):
            return _InlineFixtureProvider(cas_target)
        cas_path = Path(cas_target)
        if cas_path.exists():
            return _InlineFixtureProvider(load_cassette(cas_path))
        return _InlineFixtureProvider(_inline_canary_cassette())

    api_key_str = api_key_ba.decode("utf-8") if api_key_ba is not None else None
    raw_max_ctx = settings_json.get("max_context_tokens")
    max_ctx_val = (
        int(raw_max_ctx)
        if (
            raw_max_ctx is not None
            and not isinstance(raw_max_ctx, bool)
            and isinstance(raw_max_ctx, int)
            and _MIN_OLLAMA_NUM_CTX <= raw_max_ctx <= _MAX_CONTEXT_TOKENS
        )
        else None
    )

    if kind == "ollama":
        return _build_ollama_provider(
            config,
            api_key_str,
            timeout_s=timeout_s,
            max_ctx_val=max_ctx_val,
            resolver=resolver,
        )
    if kind == "openai":
        return _build_openai_provider(
            config,
            api_key_str,
            timeout_s=timeout_s,
            max_ctx_val=max_ctx_val,
            resolver=resolver,
            air_gap_active=air_gap_active,
        )
    if kind == "gemini":
        return _build_gemini_provider(
            config,
            api_key_str,
            timeout_s=timeout_s,
            max_ctx_val=max_ctx_val,
            resolver=resolver,
            air_gap_active=air_gap_active,
        )

    msg = f"Unsupported provider_kind '{config.provider_kind}'"
    raise ValueError(msg)


class AgentValidationService:
    """Executes 3-phase DB-lock-free live canary tool-call probes for agent definitions."""

    def __init__(  # noqa: PLR0913
        self,
        *,
        provider_factory: ProviderFactory | None = None,
        cli_harness_factory: CliHarnessFactory | None = None,
        remote_harness_factory: RemoteHarnessFactory | None = None,
        probe_store: ValidationProbeStore | None = None,
        runner_hub: RunnerWssHub | None = None,
        resolver: Resolver | None = None,
        kek_provider: KekProvider | None = None,
        mcp_agent_url: str | None = None,
        default_fixture_cassette: Path | str | Cassette | None = None,
        secret_session_factory: RLSSessionFactory | None = None,
    ) -> None:
        """Initialize validation service with optional test or runtime dependency hooks."""
        self._provider_factory = provider_factory
        self._cli_harness_factory = cli_harness_factory
        self._remote_harness_factory = remote_harness_factory
        self._probe_store = probe_store
        self._runner_hub = runner_hub
        self._resolver = resolver
        self._kek_provider = kek_provider
        self._mcp_agent_url = mcp_agent_url
        self._default_fixture_cassette = default_fixture_cassette
        self._secret_session_factory = secret_session_factory

    async def prepare(
        self,
        agent_def: AgentDefinition,
        *,
        session: AsyncSession,
        app_state: object | None = None,
    ) -> _PreparedProbe:
        """Execute Phase 1 under a short DB session and release all ORM references."""
        return await self._prepare_with_session(
            agent_def,
            session=session,
            app_state=app_state,
        )

    async def execute_prepared(
        self,
        prepared: _PreparedProbe,
        *,
        session_opener: SessionOpener,
    ) -> AgentValidationOutcome:
        """Execute Phase 2 (zero DB locks) and Phase 3 (budget settle/release + scrub)."""
        if prepared.early_failure is not None:
            return prepared.early_failure

        outcome: CanaryProbeOutcome | None = None
        probe_error: Exception | None = None
        t0 = time.perf_counter()

        elapsed_ms = 0.0
        try:
            outcome = await self._phase2_execute_probe(prepared)
        except Exception as exc:  # noqa: BLE001
            probe_error = exc
        finally:
            elapsed_ms = (time.perf_counter() - t0) * 1000.0
            await asyncio.shield(
                self._phase3_settle_budget(
                    prepared,
                    outcome=outcome,
                    session_opener=session_opener,
                )
            )

        if probe_error is not None:
            return self._outcome_from_exception(
                prepared=prepared,
                err=probe_error,
                elapsed_ms=elapsed_ms,
            )

        assert outcome is not None  # noqa: S101
        return self._outcome_from_probe(
            prepared=prepared,
            outcome=outcome,
        )

    async def validate(
        self,
        agent_def: AgentDefinition,
        *,
        session_opener: SessionOpener,
        initial_session: AsyncSession | None = None,
        app_state: object | None = None,
    ) -> AgentValidationOutcome:
        """Execute 3-phase validation probe for an already-authorized AgentDefinition.

        Phase 1 (under short DB session): Policy/SSRF validation, AIProviderConfig lookup,
        mutable key unwrapping + zeroization, and atomic 512-token budget reservation.
        Phase 2 (zero DB sessions/locks): Bounded isolated probe (<= 20,000 ms).
        Phase 3 (short DB session if reserved): Budget settle/release and scrubbed report.
        """
        if initial_session is not None:
            prepared = await self.prepare(
                agent_def,
                session=initial_session,
                app_state=app_state,
            )
        else:
            async with session_opener() as phase1_session:
                prepared = await self.prepare(
                    agent_def,
                    session=phase1_session,
                    app_state=app_state,
                )
        return await self.execute_prepared(prepared, session_opener=session_opener)

    async def _prepare_with_session(
        self,
        agent_def: AgentDefinition,
        *,
        session: AsyncSession,
        app_state: object | None,
    ) -> _PreparedProbe:
        effective_timeout_ms = min(max(int(agent_def.timeout_ms), 1000), MAX_VALIDATION_TIMEOUT_MS)
        mcp_agent_url = _extract_mcp_agent_url(app_state, self._mcp_agent_url)
        safe_agent_def: dict[str, Any] = {
            "id": str(agent_def.id),
            "workspace_id": agent_def.workspace_id,
            "project_id": agent_def.project_id,
            "slug": agent_def.slug,
            "harness_kind": agent_def.harness_kind,
            "provider_kind": agent_def.provider_kind,
            "model_id": agent_def.model_id,
            "cli_binary_allowlist_id": agent_def.cli_binary_allowlist_id,
            "cli_args_json": list(agent_def.cli_args_json or []),
            "remote_runner_pool_slug": agent_def.remote_runner_pool_slug,
            "repo_access_mode": "none",
            "mcp_allowed_tools": [VALIDATION_CANARY_TOOL_NAME],
            "system_instructions_md": agent_def.system_instructions_md or "",
            "timeout_ms": effective_timeout_ms,
        }

        if agent_def.harness_kind == "cli_pipe":
            return self._prepare_cli_pipe(
                agent_def,
                effective_timeout_ms=effective_timeout_ms,
                safe_agent_def=safe_agent_def,
                mcp_agent_url=mcp_agent_url,
            )

        if agent_def.harness_kind == "remote_runner":
            return self._prepare_remote_runner(
                agent_def,
                effective_timeout_ms=effective_timeout_ms,
                safe_agent_def=safe_agent_def,
                mcp_agent_url=mcp_agent_url,
                app_state=app_state,
            )

        if agent_def.harness_kind == "in_app_sdk":
            return await self._prepare_in_app_sdk(
                agent_def,
                session=session,
                effective_timeout_ms=effective_timeout_ms,
                safe_agent_def=safe_agent_def,
                app_state=app_state,
            )

        failure = _build_failure_outcome(
            _FailureSpec(
                rendered_context=f"Agent: @{agent_def.slug} | Harness: {agent_def.harness_kind}",
                error_code="UNSUPPORTED_HARNESS",
                detail=f"Unsupported harness_kind '{agent_def.harness_kind}'",
                exit_code=ExitCode.SCHEMA_OR_POLICY_VIOLATION,
            )
        )
        return _PreparedProbe(
            harness_kind=agent_def.harness_kind,
            effective_timeout_ms=effective_timeout_ms,
            safe_agent_def=safe_agent_def,
            workspace_id=agent_def.workspace_id,
            principal_id=agent_def.principal_id,
            slug=agent_def.slug,
            system_instructions_md=agent_def.system_instructions_md or "",
            early_failure=failure,
        )

    def _prepare_cli_pipe(
        self,
        agent_def: AgentDefinition,
        *,
        effective_timeout_ms: int,
        safe_agent_def: dict[str, Any],
        mcp_agent_url: str,
    ) -> _PreparedProbe:
        try:
            validate_cli_args(
                agent_def.cli_binary_allowlist_id or "",
                agent_def.cli_args_json or [],
            )
        except CliPolicyError as err:
            failure = _build_failure_outcome(
                _FailureSpec(
                    rendered_context=(
                        f"CLI Pipe Policy Check | Binary: {agent_def.cli_binary_allowlist_id}"
                    ),
                    error_code=err.code,
                    detail=err.detail,
                    exit_code=ExitCode.SCHEMA_OR_POLICY_VIOLATION,
                    status="policy_violation",
                )
            )
            return _PreparedProbe(
                harness_kind="cli_pipe",
                effective_timeout_ms=effective_timeout_ms,
                safe_agent_def=safe_agent_def,
                workspace_id=agent_def.workspace_id,
                principal_id=agent_def.principal_id,
                slug=agent_def.slug,
                system_instructions_md=agent_def.system_instructions_md or "",
                early_failure=failure,
            )

        return _PreparedProbe(
            harness_kind="cli_pipe",
            effective_timeout_ms=effective_timeout_ms,
            safe_agent_def=safe_agent_def,
            workspace_id=agent_def.workspace_id,
            principal_id=agent_def.principal_id,
            slug=agent_def.slug,
            system_instructions_md=agent_def.system_instructions_md or "",
            mcp_agent_url=mcp_agent_url,
        )

    def _prepare_remote_runner(
        self,
        agent_def: AgentDefinition,
        *,
        effective_timeout_ms: int,
        safe_agent_def: dict[str, Any],
        mcp_agent_url: str,
        app_state: object | None,
    ) -> _PreparedProbe:
        if agent_def.cli_binary_allowlist_id:
            try:
                validate_cli_args(
                    agent_def.cli_binary_allowlist_id,
                    agent_def.cli_args_json or [],
                )
            except CliPolicyError as err:
                failure = _build_failure_outcome(
                    _FailureSpec(
                        rendered_context=(
                            f"Pool: {agent_def.remote_runner_pool_slug} | "
                            f"Binary: {agent_def.cli_binary_allowlist_id}"
                        ),
                        error_code=err.code,
                        detail=err.detail,
                        exit_code=ExitCode.SCHEMA_OR_POLICY_VIOLATION,
                        status="policy_violation",
                    )
                )
                return _PreparedProbe(
                    harness_kind="remote_runner",
                    effective_timeout_ms=effective_timeout_ms,
                    safe_agent_def=safe_agent_def,
                    workspace_id=agent_def.workspace_id,
                    principal_id=agent_def.principal_id,
                    slug=agent_def.slug,
                    system_instructions_md=agent_def.system_instructions_md or "",
                    early_failure=failure,
                )

        pool_slug = (agent_def.remote_runner_pool_slug or "").strip()
        hub: RunnerWssHub = (
            self._runner_hub
            or (getattr(app_state, "runner_hub", None) if app_state is not None else None)
            or get_global_hub()
        )
        hub.evict_stale_runners()
        online_runners = (
            hub.get_pool_runners(agent_def.workspace_id, pool_slug) if pool_slug else []
        )
        if not online_runners:
            failure = _build_failure_outcome(
                _FailureSpec(
                    rendered_context=f"Pool: {pool_slug or '(unset)'} | Agent: @{agent_def.slug}",
                    error_code="RUNNER_OFFLINE",
                    detail=(
                        f"No online runners are currently connected in pool "
                        f"'{pool_slug or '(unset)'}'."
                    ),
                    exit_code=ExitCode.RUNTIME_ERROR,
                    status="error",
                    remediation_hint=(
                        f"No online remote runners connected to pool '{pool_slug or 'default'}'. "
                        "Start or enroll a runner node for this workspace and retry."
                    ),
                )
            )
            return _PreparedProbe(
                harness_kind="remote_runner",
                effective_timeout_ms=effective_timeout_ms,
                safe_agent_def=safe_agent_def,
                workspace_id=agent_def.workspace_id,
                principal_id=agent_def.principal_id,
                slug=agent_def.slug,
                system_instructions_md=agent_def.system_instructions_md or "",
                early_failure=failure,
            )

        return _PreparedProbe(
            harness_kind="remote_runner",
            effective_timeout_ms=effective_timeout_ms,
            safe_agent_def=safe_agent_def,
            workspace_id=agent_def.workspace_id,
            principal_id=agent_def.principal_id,
            slug=agent_def.slug,
            system_instructions_md=agent_def.system_instructions_md or "",
            runner_hub=hub,
            mcp_agent_url=mcp_agent_url,
        )

    async def _resolve_provider_config(
        self,
        session: AsyncSession,
        agent_def: AgentDefinition,
        target_provider_kind: str,
    ) -> AIProviderConfig | None:
        scope_filter = (
            or_(
                AIProviderConfig.project_id == agent_def.project_id,
                AIProviderConfig.project_id.is_(None),
            )
            if agent_def.project_id is not None
            else AIProviderConfig.project_id.is_(None)
        )
        stmt = (
            select(AIProviderConfig)
            .where(
                AIProviderConfig.workspace_id == agent_def.workspace_id,
                AIProviderConfig.provider_kind == target_provider_kind,
                AIProviderConfig.is_enabled.is_(True),
                scope_filter,
            )
            .order_by(
                AIProviderConfig.project_id.is_(None).asc(),
                AIProviderConfig.priority.asc(),
                AIProviderConfig.created_at.asc(),
            )
            .limit(1)
        )
        return (await session.execute(stmt)).scalar_one_or_none()

    async def _check_sdk_network_policy(
        self,
        config: AIProviderConfig,
        *,
        air_gap_active: bool,
        rendered_ctx: str,
    ) -> AgentValidationOutcome | None:
        try:
            AirGapGuard.check(
                config.provider_kind,
                {"base_url": config.base_url},
                air_gap_mode=air_gap_active,
            )
        except EgressDenied as err:
            return _build_failure_outcome(
                _FailureSpec(
                    rendered_context=rendered_ctx,
                    error_code=err.code,
                    detail=err.message,
                    exit_code=ExitCode.SCHEMA_OR_POLICY_VIOLATION,
                    status="policy_violation",
                )
            )

        base_url_to_pin = config.base_url or (
            "http://127.0.0.1:11434" if config.provider_kind == "ollama" else None
        )
        if not base_url_to_pin or config.provider_kind == "fixture":
            return None

        try:
            validated_url = validate_base_url(base_url_to_pin)
            if validated_url is not None:
                parsed = urllib.parse.urlsplit(validated_url)
                host = (parsed.hostname or "").strip("[]")
                port = parsed.port or (443 if parsed.scheme == "https" else 80)
                allowed_cidrs = None
                if config.provider_kind == "ollama":
                    allowed_cidrs = _parse_allowed_cidrs(dict(config.settings_json or {}))
                    allow_private = True
                elif air_gap_active:
                    allowed_cidrs = LOCAL_AND_PRIVATE_CIDRS
                    allow_private = True
                else:
                    is_local = is_local_base_url(validated_url)
                    allowed_cidrs = LOCAL_AND_PRIVATE_CIDRS if is_local else None
                    allow_private = is_local
                await resolve_and_pin_egress(
                    host,
                    port,
                    allowed_cidrs=allowed_cidrs,
                    allow_private_ips=allow_private,
                    resolver=self._resolver,
                )
        except (AIConfigValidationError, EgressDeniedError, EgressDenied) as err:
            err_code = getattr(err, "code", "SSRF_BLOCKED")
            return _build_failure_outcome(
                _FailureSpec(
                    rendered_context=rendered_ctx,
                    error_code=str(err_code),
                    detail=str(err),
                    exit_code=ExitCode.SCHEMA_OR_POLICY_VIOLATION,
                    status="policy_violation",
                )
            )
        return None

    def _resolve_kek(self, app_state: object | None) -> KekProvider | None:
        kek = self._kek_provider or (
            getattr(app_state, "kek_provider", None) if app_state is not None else None
        )
        if kek is None and app_state is not None:
            km = getattr(app_state, "key_material", None)
            if km is not None:
                from kanban.security.envelope import StaticKekProvider  # noqa: PLC0415

                kek = StaticKekProvider(
                    {km.master_kek_kid: km.master_kek}, current=km.master_kek_kid
                )
        return kek

    async def _construct_sdk_provider(  # noqa: PLR0913
        self,
        config: AIProviderConfig,
        *,
        session: AsyncSession,
        effective_timeout_ms: int,
        app_state: object | None,
        rendered_ctx: str,
        air_gap_active: bool = False,
    ) -> tuple[ToolProbingProvider | None, AgentValidationOutcome | None]:
        kek = self._resolve_kek(app_state)
        api_key_ba: bytearray | None = None
        has_wrapped_key = (
            config.dek_kid is not None or config.__dict__.get("wrapped_api_key") is not None
        )
        if has_wrapped_key:
            _app_secret_sf = (
                getattr(app_state, "agent_runtime_session_factory", None)
                if app_state is not None
                else None
            )
            secret_sf = (
                self._secret_session_factory
                if self._secret_session_factory is not None
                else _app_secret_sf
            )
            cfg_svc = AIProviderConfigService(
                session,
                kek_provider=kek,
                secret_session_factory=secret_sf,
            )
            try:
                api_key_ba = await cfg_svc.unwrap_api_key(config.id)
            except (EnvelopeIntegrityError, AIConfigNotFoundError, RuntimeError) as err:
                return None, _build_failure_outcome(
                    _FailureSpec(
                        rendered_context=rendered_ctx,
                        error_code="ENVELOPE_INTEGRITY_ERROR",
                        detail=f"Failed to unwrap provider API key: {err}",
                        exit_code=ExitCode.RUNTIME_ERROR,
                        status="error",
                    )
                )

        try:
            if self._provider_factory is not None:
                provider = self._provider_factory(config, api_key_ba, effective_timeout_ms)
            else:
                provider = _default_build_provider(
                    config,
                    api_key_ba,
                    effective_timeout_ms,
                    default_cassette=self._default_fixture_cassette,
                    resolver=self._resolver,
                    air_gap_active=air_gap_active,
                )
        except Exception as err:  # noqa: BLE001
            return None, _build_failure_outcome(
                _FailureSpec(
                    rendered_context=rendered_ctx,
                    error_code=str(getattr(err, "code", "PROVIDER_CONFIG_INVALID")),
                    detail=str(err),
                    exit_code=ExitCode.RUNTIME_ERROR,
                    status="error",
                )
            )
        else:
            return provider, None
        finally:
            zeroize_bytearray(api_key_ba)

    async def _prepare_in_app_sdk(
        self,
        agent_def: AgentDefinition,
        *,
        session: AsyncSession,
        effective_timeout_ms: int,
        safe_agent_def: dict[str, Any],
        app_state: object | None,
    ) -> _PreparedProbe:
        target_provider_kind = (agent_def.provider_kind or "").strip().lower()
        target_model = (agent_def.model_id or "").strip()
        rendered_ctx = (
            f"Provider: {target_provider_kind or '(unset)'} | Model: {target_model or '(unset)'}"
        )

        def _early(fail: AgentValidationOutcome) -> _PreparedProbe:
            return _PreparedProbe(
                harness_kind="in_app_sdk",
                effective_timeout_ms=effective_timeout_ms,
                safe_agent_def=safe_agent_def,
                workspace_id=agent_def.workspace_id,
                principal_id=agent_def.principal_id,
                slug=agent_def.slug,
                system_instructions_md=agent_def.system_instructions_md or "",
                early_failure=fail,
            )

        config = await self._resolve_provider_config(session, agent_def, target_provider_kind)
        if config is None:
            return _early(
                _build_failure_outcome(
                    _FailureSpec(
                        rendered_context=rendered_ctx,
                        error_code="PROVIDER_NOT_CONFIGURED",
                        detail=(
                            f"No enabled AI provider configuration of kind "
                            f"'{target_provider_kind}' found for this workspace or project."
                        ),
                        exit_code=ExitCode.SCHEMA_OR_POLICY_VIOLATION,
                        status="failed",
                    )
                )
            )

        if not target_model or target_model not in config.model_allowlist:
            return _early(
                _build_failure_outcome(
                    _FailureSpec(
                        rendered_context=rendered_ctx,
                        error_code="MODEL_NOT_ALLOWLISTED",
                        detail=(
                            f"Model '{target_model or '(unset)'}' is not permitted by provider "
                            f"'{config.display_name}' allowlist."
                        ),
                        exit_code=ExitCode.SCHEMA_OR_POLICY_VIOLATION,
                        status="policy_violation",
                        remediation_hint=(
                            f"Add '{target_model}' to model_allowlist on provider "
                            f"'{config.display_name}' or switch the agent's model_id."
                        ),
                    )
                )
            )

        air_gap_active = await _is_air_gap_active(session, agent_def.workspace_id, app_state)
        net_fail = await self._check_sdk_network_policy(
            config,
            air_gap_active=air_gap_active,
            rendered_ctx=rendered_ctx,
        )
        if net_fail is not None:
            return _early(net_fail)

        provider, prov_fail = await self._construct_sdk_provider(
            config,
            session=session,
            effective_timeout_ms=effective_timeout_ms,
            app_state=app_state,
            rendered_ctx=rendered_ctx,
            air_gap_active=air_gap_active,
        )
        if prov_fail is not None:
            return _early(prov_fail)

        try:
            reservation = await BudgetEnforcer(session).reserve(
                workspace_id=agent_def.workspace_id,
                project_id=config.project_id,
                provider_config_id=config.id,
                estimate_tokens=VALIDATION_RESERVATION_TOKENS,
            )
        except BudgetExceeded as err:
            return _early(
                _build_failure_outcome(
                    _FailureSpec(
                        rendered_context=rendered_ctx,
                        error_code=err.code,
                        detail=err.message,
                        exit_code=ExitCode.SCHEMA_OR_POLICY_VIOLATION,
                        status="policy_violation",
                    )
                )
            )

        return _PreparedProbe(
            harness_kind="in_app_sdk",
            effective_timeout_ms=effective_timeout_ms,
            safe_agent_def=safe_agent_def,
            workspace_id=agent_def.workspace_id,
            principal_id=agent_def.principal_id,
            slug=agent_def.slug,
            system_instructions_md=agent_def.system_instructions_md or "",
            provider=provider,
            model_id=target_model,
            provider_kind=config.provider_kind,
            provider_config_id=config.id,
            project_id=config.project_id,
            reservation=reservation,
        )

    async def _phase2_execute_probe(
        self,
        prepared: _PreparedProbe,
    ) -> CanaryProbeOutcome:
        timeout_s = float(prepared.effective_timeout_ms) / 1000.0
        ttl_s = min(float(MAX_VALIDATION_TTL_SECONDS), timeout_s + 2.0)

        async with asyncio.timeout(timeout_s):
            if prepared.harness_kind == "in_app_sdk":
                assert prepared.provider is not None  # noqa: S101
                assert prepared.model_id is not None  # noqa: S101
                return await run_provider_canary_probe(
                    prepared.provider,
                    model=prepared.model_id,
                    system_prompt=prepared.system_instructions_md or None,
                    ttft_deadline_ms=prepared.effective_timeout_ms,
                    metadata={
                        "agent_slug": prepared.slug,
                        "provider": prepared.provider_kind or "",
                    },
                )

            if prepared.harness_kind == "cli_pipe":
                cli_harness = (
                    self._cli_harness_factory(
                        prepared.safe_agent_def, prepared.effective_timeout_ms
                    )
                    if self._cli_harness_factory is not None
                    else CliPipeHarness()
                )
                return await run_cli_canary_probe(
                    harness=cli_harness,
                    agent_def=prepared.safe_agent_def,
                    store=self._probe_store,
                    workspace_id=prepared.workspace_id,
                    principal_id=prepared.principal_id,
                    mcp_agent_url=prepared.mcp_agent_url,
                    ttl_s=ttl_s,
                )

            assert prepared.runner_hub is not None  # noqa: S101
            remote_harness = (
                self._remote_harness_factory(
                    prepared.runner_hub,
                    prepared.safe_agent_def,
                    prepared.effective_timeout_ms,
                )
                if self._remote_harness_factory is not None
                else RemoteRunnerHarness(hub=prepared.runner_hub)
            )
            return await run_remote_runner_canary_probe(
                harness=remote_harness,
                agent_def=prepared.safe_agent_def,
                workspace_id=prepared.workspace_id,
                store=self._probe_store,
                principal_id=prepared.principal_id,
                mcp_agent_url=prepared.mcp_agent_url,
                ttl_s=ttl_s,
            )

    async def _phase3_settle_budget(
        self,
        prepared: _PreparedProbe,
        *,
        outcome: CanaryProbeOutcome | None,
        session_opener: SessionOpener,
    ) -> None:
        reservation = prepared.reservation
        if reservation is None or not reservation.reserved_ledger_ids:
            return

        async with session_opener() as settle_session:
            enforcer = BudgetEnforcer(settle_session)
            if outcome is not None:
                actual_tokens = max(0, int(outcome.prompt_tokens) + int(outcome.completion_tokens))
                await enforcer.settle(reservation, actual_tokens)
            else:
                await enforcer.release(reservation)

    def _outcome_from_exception(
        self,
        *,
        prepared: _PreparedProbe,
        err: Exception,
        elapsed_ms: float,
    ) -> AgentValidationOutcome:
        if isinstance(err, TimeoutError):
            err_code = "TIMEOUT"
            exit_code: int = ExitCode.RUNTIME_ERROR
            session_killed = False
        elif isinstance(err, SandboxUnavailableError):
            err_code = err.code
            exit_code = ExitCode.RUNTIME_ERROR
            session_killed = True
        elif isinstance(err, ProviderError):
            err_code = err.code
            exit_code = int(map_exception_to_exit_code(err))
            session_killed = True
        else:
            err_code = str(getattr(err, "code", type(err).__name__.upper()))
            exit_code = int(map_exception_to_exit_code(err))
            session_killed = not isinstance(err, TimeoutError)

        rendered_ctx = (
            f"Canary probe aborted for @{prepared.slug} "
            f"(harness={prepared.harness_kind}, provider={prepared.provider_kind or 'n/a'})"
        )
        return _build_failure_outcome(
            _FailureSpec(
                rendered_context=rendered_ctx,
                error_code=err_code,
                detail=str(err) or err_code,
                exit_code=exit_code,
                latency_ms=elapsed_ms,
                session_killed_cleanly=session_killed,
            )
        )

    def _outcome_from_probe(
        self,
        *,
        prepared: _PreparedProbe,
        outcome: CanaryProbeOutcome,
    ) -> AgentValidationOutcome:
        tool_steps = tuple(
            ToolCallStep(
                tool=call.name,
                args=call.arguments,
                result={"aborted_early": outcome.aborted_early},
            )
            for call in outcome.tool_calls
        )
        rendered_ctx = _scrub(outcome.prompt_scrubbed)
        tool_calls_count = len(outcome.tool_calls)

        if prepared.harness_kind == "in_app_sdk":
            session_killed = bool(outcome.aborted_early or outcome.validation.valid)
        else:
            session_killed = bool(outcome.aborted_early)

        if outcome.validation.valid:
            report = ValidationReport(
                command="validate-tool-call",
                rendered_context=rendered_ctx,
                tool_trace=tool_steps,
                metrics=ReportMetrics(
                    ttft_ms=outcome.ttft_ms,
                    total_latency_ms=outcome.total_latency_ms,
                    prompt_tokens=outcome.prompt_tokens,
                    completion_tokens=outcome.completion_tokens,
                    route_trace=outcome.route_trace,
                ),
                schema_status=SchemaStatus(valid=True, status="ok"),
            )
            report_text = _scrub(render_report(report, "text"))
            tools_joined = ", ".join(s.tool for s in tool_steps)
            return AgentValidationOutcome(
                valid=True,
                exit_code=int(ExitCode.OK),
                status="ok",
                command="validate-tool-call",
                latency_ms=round(outcome.total_latency_ms, 2),
                tokens_in=outcome.prompt_tokens,
                tokens_out=outcome.completion_tokens,
                rendered_context=rendered_ctx,
                tool_trace=f"Calls: {tool_calls_count}; Tools: {tools_joined}",
                report_text=report_text,
                tool_calls_count=tool_calls_count,
                canary_verified=True,
                session_killed_cleanly=session_killed,
                error_code=None,
                remediation_hint=None,
            )

        err_code = outcome.validation.error_code or "TOOL_NOT_CALLED"
        detail = outcome.validation.detail or f"Canary validation failed for @{prepared.slug}"
        return _build_failure_outcome(
            _FailureSpec(
                rendered_context=rendered_ctx,
                error_code=err_code,
                detail=detail,
                exit_code=ExitCode.SCHEMA_OR_POLICY_VIOLATION,
                status="failed",
                latency_ms=outcome.total_latency_ms,
                tokens_in=outcome.prompt_tokens,
                tokens_out=outcome.completion_tokens,
                tool_trace_steps=tool_steps,
                tool_calls_count=tool_calls_count,
                session_killed_cleanly=session_killed,
            )
        )
