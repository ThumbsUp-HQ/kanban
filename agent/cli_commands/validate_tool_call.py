# Copyright 2026 Kanban Platform Contributors
# Apache-2.0 License. See LICENSE for details.
"""CLI subcommand validate-tool-call for canary tool-calling probes (KAN-556)."""

from __future__ import annotations

import ipaddress
import os
import time
from pathlib import Path
from typing import TYPE_CHECKING, Any
from uuid import uuid4

from pydantic import HttpUrl, SecretStr

from agent.cli_report import (
    ContextScrubber,
    ExitCode,
    ReportMetrics,
    SchemaStatus,
    ValidationReport,
    default_context_scrubber,
    map_exception_to_exit_code,
)
from agent.providers.air_gap import AirGapGuard
from agent.providers.base import LLMProvider, ToolCallStep, ToolProbingProvider
from agent.providers.gemini import GeminiSettings
from agent.providers.ollama import OllamaSettings
from agent.providers.openai_provider import OpenAISettings
from agent.providers.registry import build_provider
from agent.providers.router import ProviderRouter, RouteCandidate
from agent.runners.cli_pipe import CliPipeHarness
from agent.testing.fixtures import (
    Cassette,
    FixtureCLIRunner,
    FixtureLLMProvider,
    load_cassette,
)
from agent.testing.http_cassette import CassetteTransport
from agent.validation.canary import (
    run_cli_canary_probe,
    run_provider_canary_probe,
    scrub_canary_secrets,
)
from kanban.security.validation_mcp_tokens import get_validation_probe_store

if TYPE_CHECKING:
    import argparse

    import httpx

__all__ = [
    "configure_validate_tool_call_parser",
    "handle_validate_tool_call",
]

_DEFAULT_CANARY_CASSETTE: Path = Path("tests/fixtures/ai/canary_ping_ok.yaml")


class _ExplicitFixtureLLMProvider(FixtureLLMProvider):
    """Fixture provider that replays a single explicit cassette without prompt mismatches."""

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


class _ExplicitFixtureCLIRunner(FixtureCLIRunner):
    """Fixture CLI runner that replays a single explicit cassette."""

    def _find_matching_cassette(
        self,
        *,
        argv: tuple[str, ...],
        stdin_str: str,
    ) -> Cassette:
        if len(self._cassettes) == 1:
            return self._cassettes[0]
        return super()._find_matching_cassette(argv=argv, stdin_str=stdin_str)


def configure_validate_tool_call_parser(parser: argparse.ArgumentParser) -> None:
    """Configure arguments and flags for validate-tool-call subcommand."""
    from agent.cli import add_common_agent_flags  # noqa: PLC0415

    add_common_agent_flags(
        parser,
        available_providers=("fixture", "ollama", "gemini", "openai", "router", "cli_pipe"),
    )
    parser.add_argument(
        "--ttft-deadline-ms",
        type=int,
        default=None,
        help="TTFT SLA deadline in milliseconds (1..600000).",
    )
    parser.add_argument(
        "--num-ctx",
        type=int,
        default=None,
        help="Ollama context window size (2048..262144).",
    )
    parser.add_argument(
        "--api-key",
        type=str,
        default=None,
        help="Optional API key override for OpenAI or Gemini providers.",
    )
    parser.add_argument(
        "--system-prompt",
        type=str,
        default=None,
        help="Optional system prompt override.",
    )
    parser.add_argument(
        "--cli-binary",
        type=str,
        default="agy",
        help="Allowlisted CLI binary ID for --provider cli_pipe (default: agy).",
    )
    parser.add_argument(
        "--cli-args",
        nargs="*",
        default=["-p"],
        help="Arguments passed to CLI binary for --provider cli_pipe.",
    )
    parser.add_argument(
        "--timeout-ms",
        type=int,
        default=25_000,
        help="Timeout in milliseconds for CLI probe execution (default: 25000).",
    )
    parser.add_argument(
        "--mcp-url",
        type=str,
        default="",
        help="MCP agent endpoint URL advertised to CLI probes.",
    )


def _allowed_local_cidrs() -> tuple[ipaddress.IPv4Network | ipaddress.IPv6Network, ...]:
    return (
        ipaddress.ip_network("127.0.0.0/8"),
        ipaddress.ip_network("10.0.0.0/8"),
        ipaddress.ip_network("172.16.0.0/12"),
        ipaddress.ip_network("192.168.0.0/16"),
        ipaddress.ip_network("::1/128"),
    )


def _resolve_transport(args: argparse.Namespace) -> httpx.AsyncBaseTransport | None:
    http_cassette = getattr(args, "http_cassette", None)
    return CassetteTransport(Path(http_cassette)) if http_cassette else None


def _resolve_ollama(args: argparse.Namespace, model: str) -> ToolProbingProvider:
    base_url_str = getattr(args, "base_url", None) or "http://127.0.0.1:11434"
    kwargs: dict[str, Any] = {
        "base_url": HttpUrl(base_url_str),
        "allowed_ollama_cidrs": _allowed_local_cidrs(),
        "model_allowlist": (model, "qwen2.5-coder:7b", "llama3.3", "fixture-echo-v1"),
    }
    raw_num_ctx = getattr(args, "num_ctx", None)
    if raw_num_ctx is not None:
        kwargs["num_ctx"] = int(raw_num_ctx)
    settings = OllamaSettings(**kwargs)
    return build_provider("ollama", settings, transport=_resolve_transport(args))  # type: ignore[return-value]


def _resolve_openai(args: argparse.Namespace, model: str) -> ToolProbingProvider:
    base_url_str = getattr(args, "base_url", None)
    base_url = HttpUrl(base_url_str) if base_url_str else None
    api_key_str = (
        getattr(args, "api_key", None)
        or os.environ.get("OPENAI_API_KEY")
        or "sk-placeholder-test-key-00000000000000000000"
    )
    settings = OpenAISettings(
        api_key=SecretStr(api_key_str),
        base_url=base_url,
        model_allowlist=(model, "gpt-4o-mini", "gpt-4.1", "o3-mini"),
    )
    return build_provider("openai", settings, transport=_resolve_transport(args))  # type: ignore[return-value]


def _resolve_gemini(args: argparse.Namespace, model: str) -> ToolProbingProvider:
    api_key_str = (
        getattr(args, "api_key", None)
        or os.environ.get("GEMINI_API_KEY")
        or "fake-gemini-key-for-test"
    )
    settings = GeminiSettings(
        mode="ai_studio_paid",
        api_key=SecretStr(api_key_str),
        model_allowlist=(model, "gemini-2.5-flash", "gemini-2.5-pro"),
    )
    return build_provider("gemini", settings, transport=_resolve_transport(args))  # type: ignore[return-value]


def _resolve_fixture(args: argparse.Namespace) -> tuple[ToolProbingProvider, str]:
    cassette_arg = getattr(args, "cassette", None)
    cassette_path = Path(cassette_arg) if cassette_arg else _DEFAULT_CANARY_CASSETTE
    if not cassette_path.exists():
        msg = f"Cassette file not found: {cassette_path}"
        raise FileNotFoundError(msg)
    cas = load_cassette(cassette_path)
    model = str(args.model)
    if model == "fixture-echo-v1" and cas.matcher.model:
        model = cas.matcher.model
    return _ExplicitFixtureLLMProvider(cas), model


def _resolve_router(args: argparse.Namespace, model: str) -> ProviderRouter:
    route_str = getattr(args, "route", "fixture,fixture") or "fixture,fixture"
    route_kinds = [k.strip() for k in route_str.split(",") if k.strip()] or ["fixture", "fixture"]
    cassette_arg = getattr(args, "cassette", None)
    primary_path = Path(cassette_arg) if cassette_arg else _DEFAULT_CANARY_CASSETTE
    if not primary_path.exists():
        msg = f"Cassette file not found: {primary_path}"
        raise FileNotFoundError(msg)
    primary_cas = load_cassette(primary_path)
    fallback_cas = load_cassette(_DEFAULT_CANARY_CASSETTE)

    candidates: list[RouteCandidate] = []
    for idx, kind in enumerate(route_kinds):
        cid = uuid4()
        if kind == "fixture":
            cas = primary_cas if idx == 0 else fallback_cas
            prov: LLMProvider = _ExplicitFixtureLLMProvider(cas)
            candidates.append(
                RouteCandidate(
                    provider_config_id=cid,
                    provider=prov,
                    residency_tier="fixture",
                    priority=idx,
                )
            )
        elif kind == "ollama":
            candidates.append(
                RouteCandidate(
                    provider_config_id=cid,
                    provider=_resolve_ollama(args, model),  # type: ignore[arg-type]
                    residency_tier="local",
                    priority=idx,
                )
            )
        elif kind == "openai":
            candidates.append(
                RouteCandidate(
                    provider_config_id=cid,
                    provider=_resolve_openai(args, model),  # type: ignore[arg-type]
                    residency_tier="cloud",
                    priority=idx,
                )
            )
        elif kind == "gemini":
            candidates.append(
                RouteCandidate(
                    provider_config_id=cid,
                    provider=_resolve_gemini(args, model),  # type: ignore[arg-type]
                    residency_tier="cloud",
                    priority=idx,
                )
            )
        else:
            msg = f"Unsupported route candidate kind: {kind}"
            raise ValueError(msg)

    return ProviderRouter(
        workspace_id=uuid4(),
        candidates=candidates,
        air_gap_mode=bool(getattr(args, "air_gap", False)),
    )


def _load_cli_cassette(cassette_arg: str) -> Cassette:
    cas_path = Path(cassette_arg)
    if not cas_path.exists():
        msg = f"Cassette file not found: {cas_path}"
        raise FileNotFoundError(msg)
    return load_cassette(cas_path)


async def _run_cli_pipe_probe(args: argparse.Namespace) -> Any:  # noqa: ANN401
    store = get_validation_probe_store()
    cassette_arg = getattr(args, "cassette", None)
    if cassette_arg:
        cas = _load_cli_cassette(str(cassette_arg))

        def _on_tool_call(
            tool_name: str, tool_args: dict[str, Any], env: dict[str, str] | None
        ) -> None:
            token = (env or {}).get("KANBAN_EPHEMERAL_MCP_TOKEN", "")
            if token:
                store.consume_and_record(
                    token,
                    tool_name=tool_name,
                    arguments=tool_args,
                    surface="agent",
                )

        runner: Any = _ExplicitFixtureCLIRunner(cas, on_tool_call=_on_tool_call)
    else:
        runner = None

    harness = CliPipeHarness(runner=runner)
    cli_binary = str(getattr(args, "cli_binary", "agy"))
    cli_args = list(getattr(args, "cli_args", ["-p"]) or ["-p"])
    if cli_binary == "codex" and cli_args == ["-p"]:
        cli_args = ["exec", "-s", "read-only", "-"]

    agent_def: dict[str, Any] = {
        "cli_binary_allowlist_id": cli_binary,
        "cli_args_json": cli_args,
        "timeout_ms": int(getattr(args, "timeout_ms", 25_000)),
        "repo_access_mode": "none",
    }
    return await run_cli_canary_probe(
        harness=harness,
        agent_def=agent_def,
        store=store,
        mcp_agent_url=str(getattr(args, "mcp_url", "") or ""),
    )


def _resolve_probe_provider(
    provider_name: str,
    args: argparse.Namespace,
    model: str,
) -> tuple[ToolProbingProvider, str]:
    if provider_name == "fixture":
        return _resolve_fixture(args)
    if provider_name == "ollama":
        return _resolve_ollama(args, model), model
    if provider_name == "openai":
        return _resolve_openai(args, model), model
    if provider_name == "gemini":
        return _resolve_gemini(args, model), model
    if provider_name == "router":
        return _resolve_router(args, model), model
    msg = f"Unsupported provider '{provider_name}'"
    raise ValueError(msg)


async def handle_validate_tool_call(
    args: argparse.Namespace,
    *,
    scrubber: ContextScrubber = default_context_scrubber,
) -> tuple[ValidationReport, ExitCode]:
    """Execute a canary tool-call probe and render a 4-section ValidationReport."""
    t0 = time.perf_counter()
    provider_name = str(getattr(args, "provider", "fixture"))
    model = str(getattr(args, "model", "fixture-echo-v1"))
    air_gap_flag = bool(getattr(args, "air_gap", False))

    try:
        if air_gap_flag and provider_name not in ("router", "cli_pipe"):
            AirGapGuard.check(provider_name, air_gap_mode=True)

        if provider_name == "cli_pipe":
            outcome = await _run_cli_pipe_probe(args)
        else:
            provider, model = _resolve_probe_provider(provider_name, args, model)
            outcome = await run_provider_canary_probe(
                provider,
                model=model,
                system_prompt=getattr(args, "system_prompt", None),
                num_ctx=getattr(args, "num_ctx", None),
                ttft_deadline_ms=getattr(args, "ttft_deadline_ms", None),
            )
    except Exception as err:  # noqa: BLE001
        total_ms = (time.perf_counter() - t0) * 1000.0
        exit_code = map_exception_to_exit_code(err)
        err_code = getattr(err, "code", type(err).__name__)
        detail = scrubber(scrub_canary_secrets(str(err)))
        report = ValidationReport(
            command="validate-tool-call",
            rendered_context=scrubber(f"Canary probe aborted for provider={provider_name}"),
            tool_trace=(),
            metrics=ReportMetrics(
                ttft_ms=None,
                total_latency_ms=total_ms,
                prompt_tokens=0,
                completion_tokens=0,
            ),
            schema_status=SchemaStatus(
                valid=False,
                status="failed" if exit_code == ExitCode.SCHEMA_OR_POLICY_VIOLATION else "error",
                error_code=str(err_code),
                detail=detail,
            ),
        )
        return report, exit_code

    tool_trace = tuple(
        ToolCallStep(
            tool=call.name,
            args=call.arguments,
            result={"aborted_early": outcome.aborted_early},
        )
        for call in outcome.tool_calls
    )
    rendered_context = scrubber(outcome.prompt_scrubbed)

    if outcome.validation.valid:
        report = ValidationReport(
            command="validate-tool-call",
            rendered_context=rendered_context,
            tool_trace=tool_trace,
            metrics=ReportMetrics(
                ttft_ms=outcome.ttft_ms,
                total_latency_ms=outcome.total_latency_ms,
                prompt_tokens=outcome.prompt_tokens,
                completion_tokens=outcome.completion_tokens,
                route_trace=outcome.route_trace,
            ),
            schema_status=SchemaStatus(valid=True, status="ok"),
        )
        return report, ExitCode.OK

    detail = scrubber(scrub_canary_secrets(outcome.validation.detail or "Validation failed"))
    report = ValidationReport(
        command="validate-tool-call",
        rendered_context=rendered_context,
        tool_trace=tool_trace,
        metrics=ReportMetrics(
            ttft_ms=outcome.ttft_ms,
            total_latency_ms=outcome.total_latency_ms,
            prompt_tokens=outcome.prompt_tokens,
            completion_tokens=outcome.completion_tokens,
            route_trace=outcome.route_trace,
        ),
        schema_status=SchemaStatus(
            valid=False,
            status="failed",
            error_code=outcome.validation.error_code,
            detail=detail,
        ),
    )
    return report, ExitCode.SCHEMA_OR_POLICY_VIOLATION
