# Copyright 2026 Kanban Platform Contributors
"""Agent CLI entry point, subcommand registry, and manual validation workbench."""

from __future__ import annotations

import argparse
import asyncio
import sys
from dataclasses import dataclass
from typing import TYPE_CHECKING, NoReturn

from agent.cli_commands.benchmark_gatelab import (
    configure_benchmark_gatelab_parser,
    handle_benchmark_gatelab,
)
from agent.cli_commands.run_gate_worker import (
    configure_run_gate_worker_parser,
    handle_run_gate_worker,
)
from agent.cli_commands.validate_echo import (
    configure_validate_echo_parser,
    handle_validate_echo,
)
from agent.cli_commands.validate_lemmas import (
    configure_validate_lemmas_parser,
    handle_validate_lemmas,
)
from agent.cli_commands.validate_qa_packet import (
    configure_validate_qa_packet_parser,
    handle_validate_qa_packet,
)
from agent.cli_commands.validate_sparkle import (
    configure_validate_sparkle_parser,
    handle_validate_sparkle,
)
from agent.cli_commands.validate_sticky_promo import (
    configure_validate_sticky_promo_parser,
    handle_validate_sticky_promo,
)
from agent.cli_commands.validate_tool_call import (
    configure_validate_tool_call_parser,
    handle_validate_tool_call,
)
from agent.cli_commands.validate_transition import (
    configure_validate_transition_parser,
    handle_validate_transition,
)
from agent.cli_commands.validate_verdict import (
    configure_validate_verdict_parser,
    handle_validate_verdict,
)
from agent.cli_report import (
    ContextScrubber,
    ExitCode,
    ValidationReport,
    render_report,
)
from kanban.logging import configure_logging

if TYPE_CHECKING:
    from collections.abc import Awaitable, Callable, Mapping, Sequence

__all__ = [
    "SubcommandSpec",
    "add_common_agent_flags",
    "get_registered_subcommands",
    "main",
    "register_subcommand",
]


@dataclass(frozen=True)
class SubcommandSpec:
    """Specification defining a registered agent CLI subcommand."""

    name: str
    help: str
    configure_parser: Callable[[argparse.ArgumentParser], None]
    handler: Callable[[argparse.Namespace], Awaitable[tuple[ValidationReport, ExitCode]]]


_REGISTRY: dict[str, SubcommandSpec] = {}


def register_subcommand(spec: SubcommandSpec) -> None:
    """Register a new subcommand specification in the agent CLI registry."""
    if spec.name in _REGISTRY:
        msg = f"Subcommand '{spec.name}' is already registered"
        raise ValueError(msg)
    _REGISTRY[spec.name] = spec


def get_registered_subcommands() -> Mapping[str, SubcommandSpec]:
    """Return an immutable view of registered CLI subcommands."""
    return dict(_REGISTRY)


def add_common_agent_flags(
    parser: argparse.ArgumentParser,
    *,
    available_providers: Sequence[str] = ("fixture", "ollama", "gemini", "openai", "router"),
) -> None:
    """Add standard provider, model, cassette, and reporting flags to a parser."""
    parser.add_argument(
        "--provider",
        choices=available_providers,
        default="fixture",
        help="LLM provider or execution runtime harness.",
    )
    parser.add_argument(
        "--route",
        type=str,
        default="fixture,fixture",
        help="Comma-separated candidate provider kinds for router (e.g. 'fixture,fixture').",
    )
    parser.add_argument(
        "--air-gap",
        action="store_true",
        default=False,
        help="Enforce air-gap restrictions (blocks cloud providers before DNS/socket transport).",
    )
    parser.add_argument(
        "--model",
        type=str,
        default="fixture-echo-v1",
        help="Target model identifier.",
    )
    parser.add_argument(
        "--cassette",
        type=str,
        default=None,
        help="Path to YAML fixture cassette for offline replay.",
    )
    parser.add_argument(
        "--http-cassette",
        type=str,
        default=None,
        help="Path to YAML HTTP cassette for offline HTTP provider replay.",
    )
    parser.add_argument(
        "--base-url",
        type=str,
        default=None,
        help="Base URL for remote or local LLM daemon (e.g. http://127.0.0.1:11434).",
    )
    parser.add_argument(
        "--verbose-tools",
        action="store_true",
        help="Print verbose JSON arguments and results for all executed tool steps.",
    )
    parser.add_argument(
        "--report",
        choices=("text", "json"),
        default="text",
        help="Output report serialization format.",
    )


class _CustomArgumentParser(argparse.ArgumentParser):
    """Custom ArgumentParser exiting with code 2 on flag or validation errors."""

    def error(self, message: str) -> NoReturn:
        sys.stderr.write(f"❌ error: {message}\n")
        sys.exit(ExitCode.SCHEMA_OR_POLICY_VIOLATION.value)


async def _async_main(
    argv: Sequence[str] | None = None,
    *,
    scrubber: ContextScrubber | None = None,
) -> int:
    parser = _CustomArgumentParser(
        prog="kanban-agent",
        description="Kanban AI agent manual CLI validation workbench",
    )
    subparsers = parser.add_subparsers(dest="subcommand", required=True)

    for name, spec in _REGISTRY.items():
        sub = subparsers.add_parser(name, help=spec.help)
        spec.configure_parser(sub)

    args = parser.parse_args(argv)
    spec = _REGISTRY[args.subcommand]

    try:
        if scrubber is not None:
            try:
                report, exit_code = await spec.handler(args, scrubber=scrubber)  # type: ignore[call-arg]
            except TypeError:
                report, exit_code = await spec.handler(args)
        else:
            report, exit_code = await spec.handler(args)
    except Exception as err:  # noqa: BLE001  # Top-level CLI boundary catches all errors
        sys.stderr.write(f"❌ error: {err}\n")
        return ExitCode.RUNTIME_ERROR.value

    output = render_report(
        report,
        getattr(args, "report", "text"),
        verbose_tools=getattr(args, "verbose_tools", False),
    )
    sys.stdout.write(output + "\n")
    return exit_code.value


def main(
    argv: Sequence[str] | None = None,
    *,
    scrubber: ContextScrubber | None = None,
) -> int:
    """Run kanban-agent CLI entry point synchronously."""
    configure_logging()
    return asyncio.run(_async_main(argv, scrubber=scrubber))


# Register built-in validate-echo demo subcommand
register_subcommand(
    SubcommandSpec(
        name="validate-echo",
        help="Validate echo stream and structured output against FixtureLLMProvider",
        configure_parser=configure_validate_echo_parser,
        handler=handle_validate_echo,
    )
)

# Register validate-qa-packet subcommand
register_subcommand(
    SubcommandSpec(
        name="validate-qa-packet",
        help="Run local reality-checker forensic QA audit over proof directory and ticket file",
        configure_parser=configure_validate_qa_packet_parser,
        handler=handle_validate_qa_packet,
    )
)

# Register validate-sparkle subcommand
register_subcommand(
    SubcommandSpec(
        name="validate-sparkle",
        help="Validate Sparkle FIM latency, RLS filtering and ghost-text output at a cursor offset",
        configure_parser=configure_validate_sparkle_parser,
        handler=handle_validate_sparkle,
    )
)

# Register validate-sticky-promo subcommand
register_subcommand(
    SubcommandSpec(
        name="validate-sticky-promo",
        help="Validate Sticky -> Doc AI preview, ACL preservation and fenced block integrity",
        configure_parser=configure_validate_sticky_promo_parser,
        handler=handle_validate_sticky_promo,
    )
)

# Register validate-verdict subcommand
register_subcommand(
    SubcommandSpec(
        name="validate-verdict",
        help="Validate transition gate verdict or render spotlighted context YAML",
        configure_parser=configure_validate_verdict_parser,
        handler=handle_validate_verdict,
    )
)

# Register validate-transition subcommand
register_subcommand(
    SubcommandSpec(
        name="validate-transition",
        help="Validate transition gate interceptor across in_app_sdk, cli_pipe and remote_runner",
        configure_parser=configure_validate_transition_parser,
        handler=handle_validate_transition,
    )
)

# Register validate-tool-call subcommand
register_subcommand(
    SubcommandSpec(
        name="validate-tool-call",
        help="Validate single-turn canary tool-calling support across providers and CLI harnesses",
        configure_parser=configure_validate_tool_call_parser,
        handler=handle_validate_tool_call,
    )
)

# Register run-gate-worker subcommand
register_subcommand(
    SubcommandSpec(
        name="run-gate-worker",
        help="Run background gate worker executing asynchronous transition gates",
        configure_parser=configure_run_gate_worker_parser,
        handler=handle_run_gate_worker,
    )
)

# Register benchmark-gatelab subcommand
register_subcommand(
    SubcommandSpec(
        name="benchmark-gatelab",
        help="Run or score the 15-scenario GATELAB transition-gate calibration suite",
        configure_parser=configure_benchmark_gatelab_parser,
        handler=handle_benchmark_gatelab,
    )
)

# Register validate-lemmas subcommand
register_subcommand(
    SubcommandSpec(
        name="validate-lemmas",
        help=(
            "Validate formal QF_BV security lemmas, DRT oracles, and AMEP delegation "
            "cassettes offline"
        ),
        configure_parser=configure_validate_lemmas_parser,
        handler=handle_validate_lemmas,
    )
)

if __name__ == "__main__":
    raise SystemExit(main())
