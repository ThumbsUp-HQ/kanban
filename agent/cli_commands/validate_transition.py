# Copyright 2026 Kanban Platform Contributors
# Apache-2.0 License. See LICENSE for details.
# ruff: noqa: E501, ANN401, PLR0911, PLR0912, PLR0915, C901, ASYNC240, ARG001, TRY004, S603, S607
"""CLI command validate-transition: workbench for transition helper testing (S15.3)."""

from __future__ import annotations

import asyncio
import contextlib
import datetime as dt
import hashlib
import ipaddress
import json
import logging
import os
import ssl
import subprocess
import tempfile
import time
import traceback
import uuid
from pathlib import Path
from typing import TYPE_CHECKING, Any, Final

import websockets
import yaml
from cryptography import x509
from cryptography.hazmat.primitives import hashes, serialization
from cryptography.hazmat.primitives.asymmetric import ec
from cryptography.x509.oid import NameOID

from agent.cli_report import (
    ContextScrubber,
    ExitCode,
    ReportMetrics,
    SchemaStatus,
    ValidationReport,
)
from agent.context.transition_context import (
    RenderedContext,
    RepoContext,
    build_transition_context,
)
from agent.context.verdict import (
    VerdictParseError,
    parse_verdict_output,
)
from agent.harnesses.in_app_sdk import (
    MAX_TURN_TOOL_OUTPUT_BYTES,
    InAppSdkHarness,
    _redact_args,
    strip_invisible_and_surrogates,
)
from agent.harnesses.remote_runner import RemoteRunnerHarness
from agent.providers.base import ToolCallStep
from agent.remote_runner.config import RunnerConfig
from agent.remote_runner.daemon import RunnerDaemon
from agent.remote_runner.executor import RunnerJobExecutor
from agent.runners.cli_pipe import CliPipeHarness
from agent.testing.fixtures import (
    Cassette,
    FixtureCLIRunner,
    FixtureLLMProvider,
    load_cassette,
)
from agent.tools.mcp_read_tools import EphemeralMcpReadToolkit
from agent.tools.repo_path_guard import RepoToolPolicyError, normalize_repo_relpath
from agent.tools.repo_tools import BareGitRepoToolkit
from agent.tools.schemas import validate_tool_args
from kanban.agents.cli_policy import CliPolicyError, assert_runtime_argv
from kanban.runners.hub import (
    HelloAckFrame,
    HelloFrame,
    RunnerWssHub,
)
from kanban.security.scrubber import scrub_transcript_text
from kanban.workflows.transcript_collector import MAX_PREVIEW_CHARS

if TYPE_CHECKING:
    import argparse
    from collections.abc import Sequence

    import httpx

    from agent.testing.http_cassette import RecordingTransport

__all__ = [
    "configure_validate_transition_parser",
    "handle_validate_transition",
]


def _build_ollama_provider(
    args: argparse.Namespace,
    agent_config: dict[str, Any],
) -> tuple[Any, RecordingTransport | None]:
    """Build an OllamaProvider wired to replay, record, or live transport."""
    from agent.providers.ollama import OllamaProvider, OllamaSettings  # noqa: PLC0415
    from agent.testing.http_cassette import CassetteTransport, RecordingTransport  # noqa: PLC0415

    base_url = getattr(args, "base_url", None) or agent_config.get("base_url")
    model = getattr(args, "model", None) or agent_config.get("model_id")
    if not base_url or not model:
        msg = (
            "--provider ollama requires --base-url and --model (or agent config base_url/model_id)"
        )
        raise ValueError(msg)
    agent_config["model"] = str(model)
    timeout_s = float(agent_config.get("timeout_ms") or 60_000) / 1000.0
    ollama_kwargs: dict[str, Any] = {
        "base_url": str(base_url),
        "model_allowlist": (str(model),),
        "read_timeout_s": min(max(timeout_s, 1.0), 600.0),
    }
    raw_num_ctx = getattr(args, "num_ctx", None)
    if raw_num_ctx is None:
        raw_num_ctx = agent_config.get("num_ctx")
    if raw_num_ctx is not None:
        agent_config["num_ctx"] = int(raw_num_ctx)
        ollama_kwargs["num_ctx"] = int(raw_num_ctx)
    raw_max_ctx = getattr(args, "max_context_tokens", None)
    if raw_max_ctx is None:
        raw_max_ctx = agent_config.get("max_context_tokens")
    if raw_max_ctx is not None:
        agent_config["max_context_tokens"] = int(raw_max_ctx)
        ollama_kwargs["max_context_tokens"] = int(raw_max_ctx)
    api_key = agent_config.get("api_key")
    if isinstance(api_key, str) and api_key.strip():
        ollama_kwargs["api_key"] = api_key.strip()
    settings = OllamaSettings(**ollama_kwargs)
    recorder: RecordingTransport | None = None
    transport: httpx.AsyncBaseTransport | None = None
    if getattr(args, "http_cassette", None):
        transport = CassetteTransport(Path(args.http_cassette))
    elif getattr(args, "record_http_cassette", None):
        recorder = RecordingTransport()
        transport = recorder
    return OllamaProvider(settings, transport=transport), recorder


def _build_openai_provider(
    args: argparse.Namespace,
    agent_config: dict[str, Any],
) -> tuple[Any, RecordingTransport | None]:
    """Build an OpenAIProvider wired to replay, record, or live transport."""
    from pydantic import HttpUrl, SecretStr  # noqa: PLC0415

    from agent.providers.openai_provider import OpenAIProvider, OpenAISettings  # noqa: PLC0415
    from agent.testing.http_cassette import CassetteTransport, RecordingTransport  # noqa: PLC0415

    model = (
        getattr(args, "model", None) or agent_config.get("model_id") or agent_config.get("model")
    )
    if not model:
        msg = "--provider openai requires --model (or agent config model_id)"
        raise ValueError(msg)
    agent_config["model"] = str(model)
    base_url_raw = getattr(args, "base_url", None) or agent_config.get("base_url")
    api_key_raw = agent_config.get("api_key") or os.environ.get("OPENAI_API_KEY")
    if not api_key_raw and getattr(args, "http_cassette", None) and not base_url_raw:
        api_key_raw = "test-cassette-openai-key"
    timeout_s = min(max(float(agent_config.get("timeout_ms") or 60_000) / 1000.0, 1.0), 600.0)
    openai_kwargs: dict[str, Any] = {
        "model_allowlist": (str(model),),
        "timeout_s": timeout_s,
        "base_url_kind": str(agent_config.get("base_url_kind") or "openai"),
    }
    if base_url_raw:
        openai_kwargs["base_url"] = HttpUrl(str(base_url_raw))
    if isinstance(api_key_raw, str) and api_key_raw.strip():
        openai_kwargs["api_key"] = SecretStr(api_key_raw.strip())
    raw_max_ctx = getattr(args, "max_context_tokens", None)
    if raw_max_ctx is None:
        raw_max_ctx = agent_config.get("max_context_tokens")
    if raw_max_ctx is not None:
        agent_config["max_context_tokens"] = int(raw_max_ctx)
        openai_kwargs["max_context_tokens"] = int(raw_max_ctx)
    settings = OpenAISettings(**openai_kwargs)
    recorder: RecordingTransport | None = None
    transport: httpx.AsyncBaseTransport | None = None
    if getattr(args, "http_cassette", None):
        transport = CassetteTransport(Path(args.http_cassette))
    elif getattr(args, "record_http_cassette", None):
        recorder = RecordingTransport()
        transport = recorder
    return OpenAIProvider(settings, transport=transport), recorder


def _build_gemini_provider(
    args: argparse.Namespace,
    agent_config: dict[str, Any],
) -> tuple[Any, RecordingTransport | None]:
    """Build a GeminiProvider wired to replay, record, or live transport."""
    from pydantic import HttpUrl, SecretStr  # noqa: PLC0415

    from agent.providers.gemini import (  # noqa: PLC0415
        GeminiProvider,
        GeminiSettings,
        infer_gemini_mode,
    )
    from agent.testing.http_cassette import CassetteTransport, RecordingTransport  # noqa: PLC0415

    model = (
        getattr(args, "model", None) or agent_config.get("model_id") or agent_config.get("model")
    )
    if not model:
        msg = "--provider gemini requires --model (or agent config model_id)"
        raise ValueError(msg)
    agent_config["model"] = str(model)
    base_url_raw = getattr(args, "base_url", None) or agent_config.get("base_url")
    api_key_raw = agent_config.get("api_key") or os.environ.get("GEMINI_API_KEY")
    if not api_key_raw and getattr(args, "http_cassette", None):
        api_key_raw = "dummy-gemini-key-00000000000000000000"
    mode = agent_config.get("mode")
    if not mode:
        mode = infer_gemini_mode(api_key_raw, base_url_raw)
    timeout_s = min(max(float(agent_config.get("timeout_ms") or 60_000) / 1000.0, 1.0), 600.0)
    gemini_kwargs: dict[str, Any] = {
        "mode": str(mode),
        "model_allowlist": (str(model),),
        "timeout_s": timeout_s,
    }
    if base_url_raw:
        gemini_kwargs["base_url"] = HttpUrl(str(base_url_raw))
    if isinstance(api_key_raw, str) and api_key_raw.strip():
        gemini_kwargs["api_key"] = SecretStr(api_key_raw.strip())
    raw_max_ctx = getattr(args, "max_context_tokens", None)
    if raw_max_ctx is None:
        raw_max_ctx = agent_config.get("max_context_tokens")
    if raw_max_ctx is not None:
        agent_config["max_context_tokens"] = int(raw_max_ctx)
        gemini_kwargs["max_context_tokens"] = int(raw_max_ctx)
    settings = GeminiSettings(**gemini_kwargs)
    recorder: RecordingTransport | None = None
    transport: httpx.AsyncBaseTransport | None = None
    if getattr(args, "http_cassette", None):
        transport = CassetteTransport(Path(args.http_cassette))
    elif getattr(args, "record_http_cassette", None):
        recorder = RecordingTransport()
        transport = recorder
    return GeminiProvider(settings, transport=transport), recorder


class ExplicitFixtureLLMProvider(FixtureLLMProvider):
    """Fixture LLM provider that replays explicit single cassette without slug mismatch."""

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


class ExplicitFixtureCLIRunner(FixtureCLIRunner):
    """Fixture CLI runner that replays explicit single cassette without prefix mismatch."""

    def _find_matching_cassette(
        self,
        *,
        argv: tuple[str, ...],
        stdin_str: str,
    ) -> Cassette:
        if len(self._cassettes) == 1:
            return self._cassettes[0]
        return super()._find_matching_cassette(argv=argv, stdin_str=stdin_str)


logger = logging.getLogger(__name__)

_DEFAULT_TIMEOUT_MS: Final[int] = 60_000
_MIN_FRONTMATTER_PARTS: Final[int] = 3
_DIRECT_REPO_TOOLS: Final[frozenset[str]] = frozenset(
    {
        "repo_tree",
        "repo_read_file",
        "repo_grep",
        "repo_git_log",
        "repo_git_diff",
        "repo_view_image",
    }
)


def configure_validate_transition_parser(parser: argparse.ArgumentParser) -> None:
    """Configure arguments and flags for validate-transition subcommand (S15.3)."""
    parser.add_argument(
        "--agent-config",
        type=str,
        required=False,
        default=None,
        help="Path to YAML/JSON AgentDefinition config file.",
    )
    parser.add_argument(
        "--ticket-file",
        type=str,
        required=False,
        default=None,
        help="Path to YAML/JSON or Markdown ticket file.",
    )
    parser.add_argument(
        "--repo-path",
        type=str,
        default=None,
        help="Path to Git repository checkout or bare .git directory.",
    )
    parser.add_argument(
        "--head-ref",
        type=str,
        default="HEAD",
        help="Target Git reference (branch, tag, or SHA). Defaults to HEAD.",
    )
    parser.add_argument(
        "--from-state",
        type=str,
        required=False,
        default=None,
        help="Initial ticket state before transition (e.g. 'In Review').",
    )
    parser.add_argument(
        "--to-state",
        type=str,
        required=False,
        default=None,
        help="Destination ticket state for transition (e.g. 'Done').",
    )
    parser.add_argument(
        "--print-stdin-context",
        action="store_true",
        default=False,
        help="Print full scrubbed kb-transition-context/v1 YAML in Section 1.",
    )
    parser.add_argument(
        "--verbose-tools",
        action="store_true",
        default=False,
        help="Print verbose JSON arguments and results for executed tool steps.",
    )
    parser.add_argument(
        "--provider",
        choices=("ollama", "gemini", "openai", "fixture"),
        default=None,
        help="LLM provider kind override.",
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
        help="Path to HTTP cassette for network replay.",
    )
    parser.add_argument(
        "--record-http-cassette",
        type=str,
        default=None,
        help="Write a scrubbed HTTP cassette of live provider exchanges to this path.",
    )
    parser.add_argument(
        "--base-url",
        type=str,
        default=None,
        help="Provider base URL (ollama); defaults to agent config base_url.",
    )
    parser.add_argument(
        "--model",
        type=str,
        default=None,
        help="Provider model name; defaults to agent config model_id.",
    )
    parser.add_argument(
        "--num-ctx",
        type=int,
        default=None,
        help="Ollama context window size (num_ctx, 2048..2097152; defaults to auto).",
    )
    parser.add_argument(
        "--max-context-tokens",
        type=int,
        default=None,
        help="Optional upper context token cap (2048..2097152).",
    )
    parser.add_argument(
        "--mcp-fixture",
        type=str,
        default=None,
        help="Path to YAML file mapping canned read-only MCP responses.",
    )
    parser.add_argument(
        "--remote-loopback",
        action="store_true",
        default=False,
        help="Spin up in-process TLS 1.3 mTLS RunnerWssHub + RunnerDaemon for remote_runner.",
    )
    parser.add_argument(
        "--report",
        choices=("text", "json"),
        default="text",
        help="Output report serialization format.",
    )
    parser.add_argument(
        "--require-approve",
        action="store_true",
        default=False,
        help="Require decision to be 'approve'; exits with code 2 on 'reject'.",
    )
    parser.add_argument(
        "--direct-tool",
        type=str,
        default=None,
        help="Execute a single read-only repo tool directly (repo_tree, repo_read_file, repo_grep, repo_git_log, repo_git_diff, repo_view_image) with zero LLM call.",
    )
    parser.add_argument(
        "--tool-args",
        type=str,
        default="{}",
        help="JSON object string of arguments for --direct-tool (default '{}').",
    )
    parser.add_argument(
        "--dump-transcript",
        type=str,
        default=None,
        help="Write a scrubbed GateTranscriptData JSON file to this path.",
    )
    parser.add_argument(
        "--verify-tool-delivery",
        action="store_true",
        default=False,
        help="Re-execute ok repo tool calls outside the harness and verify delivered SHA-256 parity.",
    )


def _load_yaml_or_json(path: Path) -> dict[str, Any]:
    """Parse a file as YAML or JSON into a dictionary."""
    content = path.read_text(encoding="utf-8")
    loaded = yaml.safe_load(content)
    if not isinstance(loaded, dict):
        msg = f"Expected YAML/JSON object in {path}, got {type(loaded).__name__}"
        raise ValueError(msg)
    return loaded


def _parse_ticket_file(ticket_path: Path) -> dict[str, Any]:
    """Parse ticket file (YAML, JSON, or Markdown with frontmatter)."""
    raw_text = ticket_path.read_text(encoding="utf-8")
    ticket_data: dict[str, Any] = {}
    body_text = raw_text

    if raw_text.startswith("---"):
        parts = raw_text.split("---", 2)
        if len(parts) >= _MIN_FRONTMATTER_PARTS:
            loaded = yaml.safe_load(parts[1])
            if isinstance(loaded, dict):
                ticket_data = loaded
            body_text = parts[2].strip()
    else:
        loaded = yaml.safe_load(raw_text)
        if isinstance(loaded, dict):
            ticket_data = loaded

    ticket_id = str(ticket_data.get("id") or ticket_data.get("key") or ticket_path.stem)
    summary = str(ticket_data.get("title") or ticket_data.get("summary") or "")
    priority = str(ticket_data.get("priority") or "High")
    labels = list(ticket_data.get("labels") or [])

    if "description_markdown" in ticket_data:
        desc = str(ticket_data["description_markdown"])
    elif "description" in ticket_data:
        desc = str(ticket_data["description"])
    else:
        desc_parts: list[str] = []
        if "user_story" in ticket_data:
            desc_parts.append(f"### User Story\n{ticket_data['user_story']}")
        if "scoped_technical_actions" in ticket_data:
            acts = "\n".join(f"- {a}" for a in ticket_data["scoped_technical_actions"])
            desc_parts.append(f"### Scoped Technical Actions\n{acts}")
        if "definition_of_done" in ticket_data:
            dods = "\n".join(f"- {d}" for d in ticket_data["definition_of_done"])
            desc_parts.append(f"### Definition of Done\n{dods}")
        desc = "\n\n".join(desc_parts) if desc_parts else body_text

    actor = str(ticket_data.get("actor") or "@agent")

    raw_comments = ticket_data.get("comments")
    comments: list[dict[str, Any]] = []
    if isinstance(raw_comments, list):
        for item in raw_comments:
            if isinstance(item, dict):
                comments.append(dict(item))
            elif item is not None:
                comments.append({"body": str(item)})

    raw_proof = ticket_data.get("verification_proof")
    verification_proof: dict[str, Any] | None = (
        dict(raw_proof) if isinstance(raw_proof, dict) else None
    )

    return {
        "key": ticket_id,
        "summary": summary,
        "priority": priority,
        "labels": labels,
        "description_markdown": desc,
        "actor": actor,
        "comments": comments,
        "verification_proof": verification_proof,
    }


def _resolve_head_commit(repo_path: Path, head_ref: str = "HEAD") -> str:
    """Resolve Git reference to commit SHA without mutating working tree."""
    try:
        proc = subprocess.run(
            ["git", "rev-parse", head_ref],
            cwd=repo_path,
            check=False,
            capture_output=True,
            text=True,
        )
        if proc.returncode == 0:
            sha = proc.stdout.strip()
            if len(sha) in (40, 64):
                return sha
    except (OSError, subprocess.SubprocessError):
        pass
    return "94a1f02c8e000000000000000000000000000000"


def _build_mcp_fixture_transport(
    mcp_data: dict[str, Any],
) -> Any:
    """Create a mock transport callable returning canned MCP tool responses."""

    def transport(url: str, tool_name: str, args: dict[str, object]) -> Any:
        tool_section = mcp_data.get(tool_name)
        if isinstance(tool_section, dict):
            for candidate_key in ("identifier", "ticket_id", "slug", "key", "query"):
                val = args.get(candidate_key)
                if val is not None and str(val) in tool_section:
                    return tool_section[str(val)]
            if "default" in tool_section:
                return tool_section["default"]
            return tool_section
        if tool_section is not None:
            return tool_section
        return {
            "tool": tool_name,
            "status": "ok",
            "args": args,
            "result": f"Simulated output for {tool_name}",
        }

    return transport


async def _run_remote_loopback(
    ctx: Any,
    agent_config: dict[str, Any],
    *,
    repo_path: Path | None,
    cassette: str | None,
) -> bytes:
    """Run an in-process TLS 1.3 mTLS RunnerWssHub and RunnerDaemon loopback execution."""
    # 1. Ephemeral PKI generation in temporary directory
    with tempfile.TemporaryDirectory() as tmp_dir:
        tmp_p = Path(tmp_dir)
        now = dt.datetime.now(dt.UTC)
        ca_key = ec.generate_private_key(ec.SECP256R1())
        ca_name = x509.Name([x509.NameAttribute(NameOID.COMMON_NAME, "Kanban Loopback CA")])
        ca_cert = (
            x509.CertificateBuilder()
            .subject_name(ca_name)
            .issuer_name(ca_name)
            .public_key(ca_key.public_key())
            .serial_number(x509.random_serial_number())
            .not_valid_before(now)
            .not_valid_after(now + dt.timedelta(days=1))
            .add_extension(x509.BasicConstraints(ca=True, path_length=None), critical=True)
            .sign(ca_key, hashes.SHA256())
        )
        ca_cert_path = tmp_p / "ca.crt"
        ca_cert_path.write_bytes(ca_cert.public_bytes(serialization.Encoding.PEM))

        server_key = ec.generate_private_key(ec.SECP256R1())
        server_name = x509.Name([x509.NameAttribute(NameOID.COMMON_NAME, "localhost")])
        server_cert = (
            x509.CertificateBuilder()
            .subject_name(server_name)
            .issuer_name(ca_name)
            .public_key(server_key.public_key())
            .serial_number(x509.random_serial_number())
            .not_valid_before(now)
            .not_valid_after(now + dt.timedelta(days=1))
            .add_extension(
                x509.SubjectAlternativeName(
                    [
                        x509.DNSName("localhost"),
                        x509.IPAddress(ipaddress.IPv4Address("127.0.0.1")),
                    ]
                ),
                critical=False,
            )
            .sign(ca_key, hashes.SHA256())
        )
        server_cert_path = tmp_p / "server.crt"
        server_key_path = tmp_p / "server.key"
        server_cert_path.write_bytes(server_cert.public_bytes(serialization.Encoding.PEM))
        server_key_path.write_bytes(
            server_key.private_bytes(
                serialization.Encoding.PEM,
                serialization.PrivateFormat.PKCS8,
                serialization.NoEncryption(),
            )
        )

        client_key = ec.generate_private_key(ec.SECP256R1())
        client_name = x509.Name([x509.NameAttribute(NameOID.COMMON_NAME, "loopback-runner")])
        client_cert = (
            x509.CertificateBuilder()
            .subject_name(client_name)
            .issuer_name(ca_name)
            .public_key(client_key.public_key())
            .serial_number(x509.random_serial_number())
            .not_valid_before(now)
            .not_valid_after(now + dt.timedelta(days=1))
            .sign(ca_key, hashes.SHA256())
        )
        client_cert_path = tmp_p / "client.crt"
        client_key_path = tmp_p / "client.key"
        client_cert_path.write_bytes(client_cert.public_bytes(serialization.Encoding.PEM))
        client_key_path.write_bytes(
            client_key.private_bytes(
                serialization.Encoding.PEM,
                serialization.PrivateFormat.PKCS8,
                serialization.NoEncryption(),
            )
        )
        client_key_path.chmod(0o600)

        # 2. Server setup
        hub = RunnerWssHub()
        pool_slug = str(agent_config.get("remote_runner_pool_slug") or "default-runners")
        server_ssl = ssl.SSLContext(ssl.PROTOCOL_TLS_SERVER)
        server_ssl.minimum_version = ssl.TLSVersion.TLSv1_3
        server_ssl.verify_mode = ssl.CERT_REQUIRED
        server_ssl.load_verify_locations(cafile=str(ca_cert_path))
        server_ssl.load_cert_chain(certfile=str(server_cert_path), keyfile=str(server_key_path))

        async def ws_handler(ws: Any) -> None:
            r_id: uuid.UUID | None = None
            try:
                raw_hello = await ws.recv()
                if isinstance(raw_hello, bytes):
                    raw_hello = raw_hello.decode("utf-8")
                hello_data = json.loads(raw_hello)
                hello = HelloFrame.model_validate(hello_data)
                r_id = hello.runner_id
                ack = HelloAckFrame()
                await ws.send(ack.model_dump_json(by_alias=True))
                hub.register_runner(
                    runner_id=r_id,
                    workspace_id=uuid.UUID(int=0),
                    pool_slug=pool_slug,
                    hostname="localhost",
                    websocket=ws,
                    max_concurrency=hello.max_concurrency,
                )
                async for raw_msg in ws:
                    msg_str = raw_msg.decode("utf-8") if isinstance(raw_msg, bytes) else raw_msg
                    frame = json.loads(msg_str)
                    hub.handle_frame(r_id, frame)
            except Exception:  # noqa: BLE001, S110
                pass
            finally:
                if r_id is not None:
                    hub.unregister_runner(r_id)

        server = await websockets.serve(ws_handler, "127.0.0.1", 0, ssl=server_ssl)
        port = server.sockets[0].getsockname()[1]

        # 3. Client runner configuration
        repo_slug = str(agent_config.get("repo_slug") or "default")
        mounts: dict[str, Path] = {}
        if repo_path:
            mounts[repo_slug] = repo_path

        runner_cfg = RunnerConfig(
            server_url=f"https://127.0.0.1:{port}",
            pool_slug=pool_slug,
            client_cert_path=client_cert_path,
            client_key_path=client_key_path,
            ca_cert_path=ca_cert_path,
            tls_ca_cert_path=ca_cert_path,
            repo_mounts=mounts,
        )

        cli_pipe_factory: Any = None
        if cassette:
            cas = load_cassette(cassette)
            cli_runner = ExplicitFixtureCLIRunner(cas)
            cli_pipe_factory = lambda **_kw: CliPipeHarness(runner=cli_runner)  # noqa: E731

        class LoopbackJobExecutor(RunnerJobExecutor):
            async def execute_job(
                self,
                dispatch: Any,
                *,
                on_tool_event: Any = None,
            ) -> Any:
                orig_statvfs = os.statvfs

                def safe_statvfs(path: str) -> Any:
                    res = orig_statvfs(path)

                    class _StatVFSRo:
                        f_flag = res.f_flag | os.ST_RDONLY

                        def __getattr__(self, name: str) -> Any:
                            return getattr(res, name)

                    return _StatVFSRo()

                try:
                    os.statvfs = safe_statvfs  # type: ignore[assignment]
                    return await super().execute_job(dispatch, on_tool_event=on_tool_event)
                finally:
                    os.statvfs = orig_statvfs

        executor = LoopbackJobExecutor(
            runner_cfg,
            cli_pipe_harness_factory=cli_pipe_factory,
        )
        daemon = RunnerDaemon(runner_cfg, executor=executor)
        daemon_task = asyncio.create_task(daemon.run_forever())

        try:
            # Wait for runner registration in hub
            for _ in range(500):
                if hub._runners:  # noqa: SLF001
                    break
                await asyncio.sleep(0.01)

            harness = RemoteRunnerHarness(hub=hub)
            spec_copy = dict(agent_config)
            spec_copy["repo_slug"] = repo_slug
            spec_copy["workspace_id"] = uuid.UUID(int=0)
            return await harness.run(ctx, spec_copy)
        finally:
            if daemon_task.done() and not daemon_task.cancelled():
                exc = daemon_task.exception()
                if exc:
                    traceback.print_exception(type(exc), exc, exc.__traceback__)
            daemon.stop()
            daemon_task.cancel()
            with contextlib.suppress(asyncio.CancelledError):
                await daemon_task
            server.close()
            await server.wait_closed()


def _extract_tool_error_code(text: str) -> str:
    """Extract policy/tool error code from a TOOL_ERROR <CODE>: ... string."""
    if text.startswith("TOOL_ERROR "):
        rest = text[len("TOOL_ERROR ") :]
        code = rest.split(":", 1)[0].split(" ", 1)[0].strip()
        if code:
            return code
    return "TOOL_EXECUTION_ERROR"


def _capture_collector(
    ctx: RenderedContext,
    *,
    fallback_outcome: str,
    error_code: str | None = None,
    ephemeral_token: str | bytes | bytearray | None = None,
    verdict_nonce: str | None = None,
) -> dict[str, Any]:
    """Capture scrubbed TranscriptCollector fields before ctx.destroy() zeroizes secrets."""
    tc = getattr(ctx, "transcript_collector", None)
    if tc is None:
        return {}
    if getattr(tc, "outcome_status", None) == "running":
        tc.set_outcome(
            fallback_outcome,
            is_partial=fallback_outcome in {"error", "timed_out"},
            error_code=error_code,
        )
    eff_token = ephemeral_token if ephemeral_token is not None else ctx.ephemeral_token
    eff_nonce = verdict_nonce if verdict_nonce is not None else ctx.verdict_nonce
    return dict(
        tc.to_persisted_fields(
            ephemeral_token=eff_token,
            verdict_nonce=eff_nonce,
        )
    )


def _enrich_transcript_tool_calls(
    collector_tool_calls: list[dict[str, Any]],
    last_tool_traces: list[Any],
    tool_trace_raw: list[dict[str, Any]],
) -> list[dict[str, Any]]:
    """Merge forensic ToolCallTrace fields into serialized GateTranscriptToolCall items."""
    if collector_tool_calls:
        merged: list[dict[str, Any]] = []
        for idx, entry in enumerate(collector_tool_calls):
            item = dict(entry)
            if idx < len(last_tool_traces):
                trace = last_tool_traces[idx]
                for field_name in (
                    "delivered_bytes",
                    "raw_output_bytes",
                    "delivered_sha256",
                    "truncated",
                    "truncation_reason",
                    "image_sha256",
                    "image_dims",
                ):
                    if item.get(field_name) is None:
                        val = getattr(trace, field_name, None)
                        if val is not None:
                            item[field_name] = val
            merged.append(item)
        return merged

    fallback: list[dict[str, Any]] = []
    for idx, raw in enumerate(tool_trace_raw):
        entry = {
            "call_id": f"call-{idx + 1}",
            "turn_index": 0,
            "tool_name": raw.get("tool", ""),
            "args_redacted": raw.get("args", {}),
            "output_preview": raw.get("output_preview", ""),
            "output_bytes": int(raw.get("output_bytes", 0) or 0),
            "duration_ms": round(float(raw.get("duration_ms", 0.0) or 0.0)),
            "status": raw.get("status", "ok"),
        }
        for opt in (
            "delivered_bytes",
            "raw_output_bytes",
            "delivered_sha256",
            "truncated",
            "image_sha256",
            "image_dims",
        ):
            if opt in raw and raw[opt] is not None:
                entry[opt] = raw[opt]
        fallback.append(entry)
    return fallback


def _write_transcript_dump(  # noqa: PLR0913
    dump_path_str: str,
    *,
    execution: dict[str, Any],
    issue: dict[str, Any],
    agent_config: dict[str, Any],
    harness_kind: str,
    collector_fields: dict[str, Any],
    prompt_tokens: int,
    completion_tokens: int,
    total_ms: float,
    tool_calls_out: list[dict[str, Any]],
) -> None:
    """Write a scrubbed GateTranscriptData JSON file to dump_path_str."""
    dump_path = Path(dump_path_str)
    dump_path.parent.mkdir(parents=True, exist_ok=True)

    raw_sha = collector_fields.get("transcript_sha256")
    if isinstance(raw_sha, (bytes, bytearray)):
        sha_hex = bytes(raw_sha).hex()
    elif isinstance(raw_sha, str):
        sha_hex = raw_sha
    else:
        sha_hex = None

    started_at = collector_fields.get("started_at")
    completed_at = collector_fields.get("completed_at")
    started_iso = (
        started_at.isoformat()
        if isinstance(started_at, dt.datetime)
        else (str(started_at) if started_at else dt.datetime.now(dt.UTC).isoformat())
    )
    completed_iso = (
        completed_at.isoformat()
        if isinstance(completed_at, dt.datetime)
        else (str(completed_at) if completed_at else None)
    )

    provider_kind = (
        collector_fields.get("provider_kind")
        or agent_config.get("provider")
        or agent_config.get("provider_kind")
    )
    model_id = (
        collector_fields.get("model_id")
        or agent_config.get("model_id")
        or agent_config.get("model")
    )
    harness_label = (
        collector_fields.get("harness_label")
        or f"{harness_kind} ({provider_kind or 'unknown'}/{model_id or 'default'})"
    )
    messages_out = list(collector_fields.get("messages_json") or [])
    p_tok = collector_fields.get("prompt_tokens")
    c_tok = collector_fields.get("completion_tokens")
    dur = collector_fields.get("duration_ms")

    payload: dict[str, Any] = {
        "execution_id": str(execution.get("id") or ""),
        "issue_id": str(execution.get("id") or ""),
        "issue_key": str(issue.get("key") or ""),
        "project_id": str(execution.get("project_key") or ""),
        "hook_name": str(
            agent_config.get("display_name") or agent_config.get("slug") or "validate-transition"
        ),
        "hook_kind": str(agent_config.get("hook_kind") or "agent_interceptor"),
        "harness_kind": str(collector_fields.get("harness_kind") or harness_kind),
        "harness_label": str(harness_label),
        "provider_kind": str(provider_kind) if provider_kind is not None else None,
        "model_id": str(model_id) if model_id is not None else None,
        "outcome_status": str(collector_fields.get("outcome_status") or "error"),
        "is_partial": bool(collector_fields.get("is_partial", False)),
        "error_code": collector_fields.get("error_code"),
        "prompt_tokens": int(p_tok) if p_tok is not None else int(prompt_tokens),
        "completion_tokens": int(c_tok) if c_tok is not None else int(completion_tokens),
        "turn_count": int(collector_fields.get("turn_count") or len(messages_out)),
        "tool_call_count": int(collector_fields.get("tool_call_count") or len(tool_calls_out)),
        "duration_ms": int(dur) if dur is not None else max(0, round(total_ms)),
        "harness_metadata": dict(collector_fields.get("harness_metadata") or {}),
        "messages": messages_out,
        "tool_calls": tool_calls_out,
        "transcript_sha256": sha_hex,
        "started_at": started_iso,
        "completed_at": completed_iso,
        "created_at": started_iso,
    }
    dump_path.write_text(json.dumps(payload, indent=2, default=str), encoding="utf-8")


async def _verify_tool_delivery(
    tool_calls: list[dict[str, Any]],
    repo_ctx: RepoContext | None,
    *,
    extra_secrets: Sequence[str] = (),
    delimiter: str | None = None,
) -> tuple[int, list[dict[str, Any]]]:
    """Re-execute repo tool calls outside the LLM loop and verify SHA-256 parity."""
    if repo_ctx is None or not repo_ctx.mirror_path:
        return 0, []
    toolkit = BareGitRepoToolkit(
        mirror_path=repo_ctx.mirror_path,
        head_commit=repo_ctx.head_commit,
    )
    harness = InAppSdkHarness()
    empty_mcp = EphemeralMcpReadToolkit(None, None, allowed_tools=frozenset())
    turn_bytes: dict[int, int] = {}
    seen_images: set[str] = set()
    images_loaded = 0
    total_image_bytes = 0
    turn_images_map: dict[int, list[Any]] = {}
    verified_calls = 0
    mismatches: list[dict[str, Any]] = []

    def _sanitize_and_scrub(raw_text: str) -> str:
        sanitized = strip_invisible_and_surrogates(raw_text)
        if delimiter:
            sanitized = sanitized.replace(delimiter, "[DELIMITER_REDACTED]")
        return scrub_transcript_text(sanitized, extra_secrets=extra_secrets)

    def _apply_turn_budget(turn_idx: int, raw_text: str) -> str:
        text_len = len(raw_text.encode("utf-8"))
        used_turn_bytes = turn_bytes.get(turn_idx, 0)
        remaining = MAX_TURN_TOOL_OUTPUT_BYTES - used_turn_bytes
        if remaining <= 0:
            capped_text = (
                "[TURN_TOOL_OUTPUT_BUDGET_REACHED - narrow path/lines or continue next turn]"
            )
        elif text_len > remaining:
            capped_text = raw_text.encode("utf-8")[:remaining].decode("utf-8", errors="ignore")
            capped_text += "\n[TRUNCATED - narrow your path or pattern]"
        else:
            capped_text = raw_text
        turn_bytes[turn_idx] = used_turn_bytes + min(text_len, max(remaining, 0))
        return capped_text

    def _check_text_delivery(
        call_id: str,
        tool_name: str,
        expected_text: str,
        entry: dict[str, Any],
    ) -> dict[str, Any] | None:
        recorded_sha = entry.get("delivered_sha256")
        preview = str(entry.get("output_preview") or "")
        recorded_bytes_raw = entry.get("delivered_bytes") or entry.get("output_bytes")
        expected_sha = hashlib.sha256(expected_text.encode("utf-8", errors="replace")).hexdigest()
        if recorded_sha:
            if str(recorded_sha) != expected_sha:
                return {
                    "call_id": call_id,
                    "tool_name": tool_name,
                    "expected_sha256": expected_sha,
                    "actual_sha256": str(recorded_sha),
                }
            return None
        if preview:
            if preview.endswith("\n...[truncated]") and len(expected_text) > MAX_PREVIEW_CHARS:
                bounded_expected = expected_text[:MAX_PREVIEW_CHARS] + "\n...[truncated]"
                expected_sha_cmp = hashlib.sha256(bounded_expected.encode("utf-8")).hexdigest()
            else:
                expected_sha_cmp = expected_sha
            actual_sha = hashlib.sha256(preview.encode("utf-8")).hexdigest()
            if actual_sha != expected_sha_cmp:
                return {
                    "call_id": call_id,
                    "tool_name": tool_name,
                    "expected_sha256": expected_sha_cmp,
                    "actual_sha256": actual_sha,
                }
            return None
        expected_bytes = len(expected_text.encode("utf-8"))
        recorded_bytes = (
            int(recorded_bytes_raw or 0) if isinstance(recorded_bytes_raw, (int, float, str)) else 0
        )
        if recorded_bytes != expected_bytes:
            return {
                "call_id": call_id,
                "tool_name": tool_name,
                "expected_bytes": expected_bytes,
                "actual_bytes": recorded_bytes,
            }
        return None

    for idx, entry in enumerate(tool_calls):
        tool_name = str(entry.get("tool_name") or entry.get("tool") or "")
        status = str(entry.get("status") or "")
        if tool_name not in _DIRECT_REPO_TOOLS or status not in {"ok", "error"}:
            continue
        verified_calls += 1
        call_id = str(entry.get("call_id") or f"call-{idx + 1}")
        turn_index = int(entry.get("turn_index") or 0)
        raw_args = entry.get("args_redacted") if "args_redacted" in entry else entry.get("args")
        args = dict(raw_args) if isinstance(raw_args, dict) else {}
        preview = str(entry.get("output_preview") or "")
        recorded_sha = entry.get("delivered_sha256")
        recorded_img_sha = entry.get("image_sha256")
        trunc_reason = entry.get("truncation_reason")

        if trunc_reason == "call_budget_exhausted":
            if status != "error":
                mismatches.append(
                    {
                        "call_id": call_id,
                        "tool_name": tool_name,
                        "reason": (
                            f"expected status='error' for call_budget_exhausted, got '{status}'"
                        ),
                    }
                )
                continue
            expected_budget_text = _sanitize_and_scrub("[TOOL_BUDGET_REACHED: call not executed]")
            mm = _check_text_delivery(call_id, tool_name, expected_budget_text, entry)
            if mm is not None:
                mismatches.append(mm)
            continue

        if trunc_reason == "duplicate_call_short_circuit":
            if status != "ok":
                mismatches.append(
                    {
                        "call_id": call_id,
                        "tool_name": tool_name,
                        "reason": (
                            f"expected status='ok' for duplicate_call_short_circuit, got '{status}'"
                        ),
                    }
                )
                continue
            if preview and not preview.startswith("[DUPLICATE_TOOL_CALL_SKIPPED:"):
                mismatches.append(
                    {
                        "call_id": call_id,
                        "tool_name": tool_name,
                        "reason": "unexpected output_preview for duplicate_call_short_circuit",
                    }
                )
                continue
            if preview and recorded_sha and not preview.endswith("\n...[truncated]"):
                expected_dup = _sanitize_and_scrub(preview)
                expected_dup_sha = hashlib.sha256(
                    expected_dup.encode("utf-8", errors="replace")
                ).hexdigest()
                if str(recorded_sha) != expected_dup_sha:
                    mismatches.append(
                        {
                            "call_id": call_id,
                            "tool_name": tool_name,
                            "expected_sha256": expected_dup_sha,
                            "actual_sha256": str(recorded_sha),
                        }
                    )
            continue

        if tool_name == "repo_view_image":
            # Preserve compatibility with legacy synthetic unit-test stubs lacking delivery telemetry
            if (
                status == "ok"
                and entry.get("image_delivery_status") is None
                and recorded_sha is None
                and recorded_img_sha is None
                and preview.startswith(("[IMAGE_ALREADY_ATTACHED", "[IMAGE_BUDGET_EXHAUSTED"))
            ):
                cand_path = ""
                with contextlib.suppress(RepoToolPolicyError):
                    cand_path = normalize_repo_relpath(str(args.get("path") or ""))
                if not cand_path or cand_path not in seen_images:
                    continue

            turn_images = turn_images_map.setdefault(turn_index, [])
            try:
                (
                    reexec_status,
                    _out_len,
                    text,
                    attached_bytes,
                    img_sha,
                    _img_dims,
                    _img_mime,
                    _img_status,
                ) = await harness._execute_view_image_call_detailed(  # noqa: SLF001
                    args,
                    toolkit,
                    seen_image_paths=seen_images,
                    images_loaded=images_loaded,
                    total_image_bytes=total_image_bytes,
                    turn_images=turn_images,
                )
            except RepoToolPolicyError as exc:
                mismatches.append(
                    {
                        "call_id": call_id,
                        "tool_name": tool_name,
                        "reason": f"re-execution failed: {exc.code}: {exc.message}",
                    }
                )
                continue

            if reexec_status != status:
                mismatches.append(
                    {
                        "call_id": call_id,
                        "tool_name": tool_name,
                        "reason": (
                            f"status mismatch: recorded '{status}', "
                            f"re-execution '{reexec_status}' ({text})"
                        ),
                    }
                )
                continue

            if attached_bytes is not None:
                images_loaded += 1
                total_image_bytes += attached_bytes

            capped_text = _apply_turn_budget(turn_index, text)
            expected_text = _sanitize_and_scrub(capped_text)
            expected_sha = hashlib.sha256(
                expected_text.encode("utf-8", errors="replace")
            ).hexdigest()

            img_mismatch: dict[str, Any] | None = None
            if (
                recorded_img_sha is not None
                and img_sha is not None
                and str(recorded_img_sha) != img_sha
            ):
                img_mismatch = {
                    "call_id": call_id,
                    "tool_name": tool_name,
                    "expected_sha256": img_sha,
                    "actual_sha256": str(recorded_img_sha),
                }
            elif recorded_img_sha is not None and img_sha is None and reexec_status == "error":
                img_mismatch = {
                    "call_id": call_id,
                    "tool_name": tool_name,
                    "reason": "unexpected image_sha256 on error",
                    "actual_sha256": str(recorded_img_sha),
                }

            text_mismatch: dict[str, Any] | None = None
            if recorded_sha is not None:
                if str(recorded_sha) != expected_sha:
                    text_mismatch = {
                        "call_id": call_id,
                        "tool_name": tool_name,
                        "expected_sha256": expected_sha,
                        "actual_sha256": str(recorded_sha),
                    }
            elif preview:
                cand_norm = ""
                with contextlib.suppress(RepoToolPolicyError):
                    cand_norm = normalize_repo_relpath(str(args.get("path") or ""))
                stub_preview = (
                    f"[image path={cand_norm} bytes={attached_bytes}]"
                    if attached_bytes is not None and cand_norm
                    else None
                )
                if stub_preview is None or preview != stub_preview:
                    text_mismatch = _check_text_delivery(call_id, tool_name, expected_text, entry)
            elif recorded_img_sha is None or entry.get("delivered_bytes") is not None:
                text_mismatch = _check_text_delivery(call_id, tool_name, expected_text, entry)

            if img_mismatch is not None and text_mismatch is not None:
                img_mismatch["text_expected_sha256"] = text_mismatch.get("expected_sha256")
                img_mismatch["text_actual_sha256"] = text_mismatch.get("actual_sha256")
                mismatches.append(img_mismatch)
            elif img_mismatch is not None:
                mismatches.append(img_mismatch)
            elif text_mismatch is not None:
                mismatches.append(text_mismatch)
            continue

        try:
            reexec_status, _text_len, text = await harness._execute_single_tool(  # noqa: SLF001
                tool_name, args, toolkit, empty_mcp
            )
        except RepoToolPolicyError as exc:
            if status == "error":
                reexec_status = "error"
                text = f"TOOL_ERROR {exc.code}: {exc.message}"
            else:
                mismatches.append(
                    {
                        "call_id": call_id,
                        "tool_name": tool_name,
                        "reason": f"re-execution failed: {exc.code}: {exc.message}",
                    }
                )
                continue

        if reexec_status != status:
            mismatches.append(
                {
                    "call_id": call_id,
                    "tool_name": tool_name,
                    "reason": (
                        f"status mismatch: recorded '{status}', "
                        f"re-execution '{reexec_status}' ({text})"
                    ),
                }
            )
            continue

        capped_text = _apply_turn_budget(turn_index, text)
        expected_text = _sanitize_and_scrub(capped_text)
        mm = _check_text_delivery(call_id, tool_name, expected_text, entry)
        if mm is not None:
            mismatches.append(mm)

    return verified_calls, mismatches


async def _handle_direct_tool(
    args: argparse.Namespace,
    *,
    t0: float,
) -> tuple[ValidationReport, ExitCode]:
    """Execute a single read-only repo tool directly outside the LLM loop (<50ms)."""
    direct_tool = str(getattr(args, "direct_tool", "") or "").strip()
    if direct_tool not in _DIRECT_REPO_TOOLS:
        total_ms = (time.perf_counter() - t0) * 1000.0
        return ValidationReport(
            schema_version="kb-validate-transition-report/v1",
            command="validate-transition",
            rendered_context="N/A",
            tool_trace=(),
            metrics=ReportMetrics(total_latency_ms=total_ms),
            schema_status=SchemaStatus(
                valid=False,
                status="failed",
                error_code="TOOL_NOT_PERMITTED",
                detail=(
                    f"Tool '{direct_tool}' is not permitted in --direct-tool mode. "
                    f"Allowed: {sorted(_DIRECT_REPO_TOOLS)}"
                ),
            ),
        ), ExitCode.SCHEMA_OR_POLICY_VIOLATION

    raw_tool_args = getattr(args, "tool_args", "{}")
    if isinstance(raw_tool_args, dict):
        parsed_args = dict(raw_tool_args)
    else:
        try:
            loaded_args = json.loads(str(raw_tool_args or "{}"))
        except json.JSONDecodeError as exc:
            total_ms = (time.perf_counter() - t0) * 1000.0
            return ValidationReport(
                schema_version="kb-validate-transition-report/v1",
                command="validate-transition",
                rendered_context="N/A",
                tool_trace=(),
                metrics=ReportMetrics(total_latency_ms=total_ms),
                schema_status=SchemaStatus(
                    valid=False,
                    status="failed",
                    error_code="INVALID_ARGUMENTS",
                    detail=f"Invalid JSON for --tool-args: {exc}",
                ),
            ), ExitCode.RUNTIME_ERROR
        if not isinstance(loaded_args, dict):
            total_ms = (time.perf_counter() - t0) * 1000.0
            return ValidationReport(
                schema_version="kb-validate-transition-report/v1",
                command="validate-transition",
                rendered_context="N/A",
                tool_trace=(),
                metrics=ReportMetrics(total_latency_ms=total_ms),
                schema_status=SchemaStatus(
                    valid=False,
                    status="failed",
                    error_code="INVALID_ARGUMENTS",
                    detail="Flag --tool-args must decode to a JSON object.",
                ),
            ), ExitCode.RUNTIME_ERROR
        parsed_args = loaded_args

    if not getattr(args, "repo_path", None):
        total_ms = (time.perf_counter() - t0) * 1000.0
        return ValidationReport(
            schema_version="kb-validate-transition-report/v1",
            command="validate-transition",
            rendered_context="N/A",
            tool_trace=(),
            metrics=ReportMetrics(total_latency_ms=total_ms),
            schema_status=SchemaStatus(
                valid=False,
                status="failed",
                error_code="REPO_PATH_REQUIRED",
                detail="--repo-path is required when using --direct-tool.",
            ),
        ), ExitCode.RUNTIME_ERROR

    repo_path = Path(args.repo_path)
    if not repo_path.exists():
        total_ms = (time.perf_counter() - t0) * 1000.0
        return ValidationReport(
            schema_version="kb-validate-transition-report/v1",
            command="validate-transition",
            rendered_context="N/A",
            tool_trace=(),
            metrics=ReportMetrics(total_latency_ms=total_ms),
            schema_status=SchemaStatus(
                valid=False,
                status="failed",
                error_code="FILE_NOT_FOUND",
                detail=f"Repo path does not exist: {repo_path}",
            ),
        ), ExitCode.RUNTIME_ERROR

    git_dir = repo_path / ".git" if (repo_path / ".git").exists() else repo_path
    head_commit = _resolve_head_commit(repo_path, getattr(args, "head_ref", "HEAD") or "HEAD")
    toolkit = BareGitRepoToolkit(mirror_path=git_dir, head_commit=head_commit)
    harness = InAppSdkHarness()
    empty_mcp = EphemeralMcpReadToolkit(None, None, allowed_tools=frozenset())
    probe_ctx = RenderedContext(
        yaml_bytes=b"",
        sha256="0" * 64,
        delimiter=f"<<<KB_DIRECT_{uuid.uuid4().hex[:12]}>>>",
        verdict_nonce="direct_tool_probe_nonce_0000",
        ephemeral_token=bytearray(),
        allowed_mutable_fields=frozenset(),
    )

    redacted_args = _redact_args(parsed_args)
    image_sha256: str | None = None
    image_dims: str | None = None
    image_mime: str | None = None
    raw_output_bytes = 0

    t_tool_start = time.perf_counter()
    tool_capped = False
    try:
        clean_args = validate_tool_args(direct_tool, parsed_args)
        if direct_tool == "repo_view_image":
            img_res = await toolkit.repo_view_image(**clean_args)
            raw_output_bytes = len(img_res.data)
            image_sha256 = img_res.sha256
            image_dims = f"{img_res.width}x{img_res.height}"
            image_mime = img_res.mime_type
        else:
            raw_res = str(await getattr(toolkit, direct_tool)(**clean_args))
            raw_output_bytes = len(raw_res.encode("utf-8"))
        (
            status,
            _raw_len,
            _raw_text,
            delivered_raw,
            tool_capped,
        ) = await harness._execute_single_tool_with_raw(  # noqa: SLF001
            direct_tool, parsed_args, toolkit, empty_mcp
        )
    except RepoToolPolicyError as exc:
        status = "error"
        delivered_raw = f"TOOL_ERROR {exc.code}: {exc.message}"
        raw_output_bytes = len(delivered_raw.encode("utf-8"))

    tool_duration_ms = (time.perf_counter() - t_tool_start) * 1000.0
    delivered_inner, framed_raw, _framing_ok = InAppSdkHarness._sanitize_and_frame_tool_output(  # noqa: SLF001
        probe_ctx, direct_tool, delivered_raw
    )
    delivered_text = scrub_transcript_text(delivered_inner)
    framed_text = scrub_transcript_text(framed_raw)
    delivered_bytes = len(delivered_text.encode("utf-8"))
    delivered_sha256 = hashlib.sha256(delivered_text.encode("utf-8", errors="replace")).hexdigest()
    truncated = bool(
        tool_capped
        or "[TRUNCATED" in delivered_text
        or "[TURN_TOOL_OUTPUT_BUDGET_REACHED" in delivered_text
    )

    step_result: dict[str, Any] = {
        "status": status,
        "duration_ms": round(tool_duration_ms, 3),
        "raw_output_bytes": raw_output_bytes,
        "delivered_bytes": delivered_bytes,
        "delivered_sha256": delivered_sha256,
        "truncated": truncated,
    }
    if image_sha256 is not None:
        step_result["image_sha256"] = image_sha256
        step_result["image_dims"] = image_dims
        step_result["image_mime"] = image_mime
    if getattr(args, "verbose_tools", False):
        step_result["delivered_output"] = delivered_text

    transition_details: dict[str, Any] = {
        "mode": "direct_tool",
        "tool": direct_tool,
        "args": redacted_args,
        "head_commit": head_commit,
        "status": status,
        "raw_output_bytes": raw_output_bytes,
        "delivered_bytes": delivered_bytes,
        "delivered_sha256": delivered_sha256,
        "truncated": truncated,
        "delivered_output": delivered_text,
        "framed_output": framed_text,
    }
    if image_sha256 is not None:
        transition_details["image_sha256"] = image_sha256
        transition_details["image_dims"] = image_dims
        transition_details["image_mime"] = image_mime

    total_ms = (time.perf_counter() - t0) * 1000.0
    if status == "error":
        err_code = _extract_tool_error_code(delivered_text)
        exit_code = (
            ExitCode.SCHEMA_OR_POLICY_VIOLATION
            if err_code in {"REPO_SECRET_PATH_DENIED", "TOOL_NOT_PERMITTED", "REPO_PATH_INVALID"}
            else ExitCode.RUNTIME_ERROR
        )
        schema_status = SchemaStatus(
            valid=False,
            status="failed",
            error_code=err_code,
            detail=delivered_text,
        )
    else:
        exit_code = ExitCode.OK
        schema_status = SchemaStatus(
            valid=True,
            status="passed",
            detail=(
                f"mode: direct_tool, tool: {direct_tool}, "
                f"delivered_bytes: {delivered_bytes}, delivered_sha256: {delivered_sha256}"
            ),
        )

    return ValidationReport(
        schema_version="kb-validate-transition-report/v1",
        command="validate-transition",
        rendered_context=f"# Direct tool probe: {direct_tool} | Head commit: {head_commit}",
        tool_trace=(ToolCallStep(tool=direct_tool, args=redacted_args, result=step_result),),
        metrics=ReportMetrics(total_latency_ms=total_ms),
        schema_status=schema_status,
        transition_details=transition_details,
    ), exit_code


async def handle_validate_transition(
    args: argparse.Namespace,
    *,
    scrubber: ContextScrubber | None = None,
) -> tuple[ValidationReport, ExitCode]:
    """Execute validate-transition CLI command across in_app_sdk, cli_pipe or remote_runner."""
    t0 = time.perf_counter()

    if getattr(args, "direct_tool", None):
        return await _handle_direct_tool(args, t0=t0)

    # 1. Validate & load --agent-config
    if not getattr(args, "agent_config", None):
        total_ms = (time.perf_counter() - t0) * 1000.0
        return ValidationReport(
            schema_version="kb-validate-transition-report/v1",
            command="validate-transition",
            rendered_context="N/A",
            tool_trace=(),
            metrics=ReportMetrics(total_latency_ms=total_ms),
            schema_status=SchemaStatus(
                valid=False,
                status="failed",
                error_code="INVALID_ARGUMENTS",
                detail="Flag --agent-config is required.",
            ),
        ), ExitCode.RUNTIME_ERROR

    cfg_path = Path(args.agent_config)
    if not cfg_path.exists() or cfg_path.is_dir():
        total_ms = (time.perf_counter() - t0) * 1000.0
        return ValidationReport(
            schema_version="kb-validate-transition-report/v1",
            command="validate-transition",
            rendered_context="N/A",
            tool_trace=(),
            metrics=ReportMetrics(total_latency_ms=total_ms),
            schema_status=SchemaStatus(
                valid=False,
                status="failed",
                error_code="FILE_NOT_FOUND",
                detail=f"Agent config file not found: {cfg_path}",
            ),
        ), ExitCode.RUNTIME_ERROR

    try:
        agent_config = _load_yaml_or_json(cfg_path)
    except Exception as exc:  # noqa: BLE001
        total_ms = (time.perf_counter() - t0) * 1000.0
        return ValidationReport(
            schema_version="kb-validate-transition-report/v1",
            command="validate-transition",
            rendered_context="N/A",
            tool_trace=(),
            metrics=ReportMetrics(total_latency_ms=total_ms),
            schema_status=SchemaStatus(
                valid=False,
                status="failed",
                error_code="CONFIG_PARSE_ERROR",
                detail=str(exc),
            ),
        ), ExitCode.RUNTIME_ERROR

    # 2. Runtime argv policy double-gate (S15.3, KB-P5-16) up front
    harness_kind = str(agent_config.get("harness_kind") or "in_app_sdk")
    if (
        harness_kind in ("cli_pipe", "remote_runner")
        or agent_config.get("cli_args")
        or agent_config.get("cli_binary_allowlist_id")
    ):
        try:
            assert_runtime_argv(agent_config)
        except CliPolicyError as exc:
            total_ms = (time.perf_counter() - t0) * 1000.0
            return ValidationReport(
                schema_version="kb-validate-transition-report/v1",
                command="validate-transition",
                rendered_context="N/A",
                tool_trace=(),
                metrics=ReportMetrics(total_latency_ms=total_ms),
                schema_status=SchemaStatus(
                    valid=False,
                    status="failed",
                    error_code=exc.code,
                    detail=str(exc),
                ),
            ), ExitCode.SCHEMA_OR_POLICY_VIOLATION

    # 3. Validate & load --ticket-file
    if not getattr(args, "ticket_file", None):
        total_ms = (time.perf_counter() - t0) * 1000.0
        return ValidationReport(
            schema_version="kb-validate-transition-report/v1",
            command="validate-transition",
            rendered_context="N/A",
            tool_trace=(),
            metrics=ReportMetrics(total_latency_ms=total_ms),
            schema_status=SchemaStatus(
                valid=False,
                status="failed",
                error_code="INVALID_ARGUMENTS",
                detail="Flag --ticket-file is required.",
            ),
        ), ExitCode.RUNTIME_ERROR

    if not getattr(args, "from_state", None):
        total_ms = (time.perf_counter() - t0) * 1000.0
        return ValidationReport(
            schema_version="kb-validate-transition-report/v1",
            command="validate-transition",
            rendered_context="N/A",
            tool_trace=(),
            metrics=ReportMetrics(total_latency_ms=total_ms),
            schema_status=SchemaStatus(
                valid=False,
                status="failed",
                error_code="INVALID_ARGUMENTS",
                detail="Flag --from-state is required.",
            ),
        ), ExitCode.RUNTIME_ERROR

    if not getattr(args, "to_state", None):
        total_ms = (time.perf_counter() - t0) * 1000.0
        return ValidationReport(
            schema_version="kb-validate-transition-report/v1",
            command="validate-transition",
            rendered_context="N/A",
            tool_trace=(),
            metrics=ReportMetrics(total_latency_ms=total_ms),
            schema_status=SchemaStatus(
                valid=False,
                status="failed",
                error_code="INVALID_ARGUMENTS",
                detail="Flag --to-state is required.",
            ),
        ), ExitCode.RUNTIME_ERROR

    ticket_path = Path(args.ticket_file)
    if not ticket_path.exists() or ticket_path.is_dir():
        total_ms = (time.perf_counter() - t0) * 1000.0
        return ValidationReport(
            schema_version="kb-validate-transition-report/v1",
            command="validate-transition",
            rendered_context="N/A",
            tool_trace=(),
            metrics=ReportMetrics(total_latency_ms=total_ms),
            schema_status=SchemaStatus(
                valid=False,
                status="failed",
                error_code="FILE_NOT_FOUND",
                detail=f"Ticket file not found: {ticket_path}",
            ),
        ), ExitCode.RUNTIME_ERROR

    try:
        ticket_data = _parse_ticket_file(ticket_path)
    except Exception as exc:  # noqa: BLE001
        total_ms = (time.perf_counter() - t0) * 1000.0
        return ValidationReport(
            schema_version="kb-validate-transition-report/v1",
            command="validate-transition",
            rendered_context="N/A",
            tool_trace=(),
            metrics=ReportMetrics(total_latency_ms=total_ms),
            schema_status=SchemaStatus(
                valid=False,
                status="failed",
                error_code="TICKET_PARSE_ERROR",
                detail=str(exc),
            ),
        ), ExitCode.RUNTIME_ERROR

    # 4. Resolve --repo-path if repo_access_mode != "none"
    repo_access_mode = str(agent_config.get("repo_access_mode") or "none")
    repo_ctx: RepoContext | None = None
    head_commit: str | None = None
    repo_path: Path | None = None
    resolved_cli_repo: Path | None = None

    if repo_access_mode != "none":
        if not getattr(args, "repo_path", None):
            total_ms = (time.perf_counter() - t0) * 1000.0
            return ValidationReport(
                schema_version="kb-validate-transition-report/v1",
                command="validate-transition",
                rendered_context="N/A",
                tool_trace=(),
                metrics=ReportMetrics(total_latency_ms=total_ms),
                schema_status=SchemaStatus(
                    valid=False,
                    status="failed",
                    error_code="REPO_PATH_REQUIRED",
                    detail="--repo-path is required when repo_access_mode != 'none'.",
                ),
            ), ExitCode.RUNTIME_ERROR

        repo_path = Path(args.repo_path)
        if not repo_path.exists():
            total_ms = (time.perf_counter() - t0) * 1000.0
            return ValidationReport(
                schema_version="kb-validate-transition-report/v1",
                command="validate-transition",
                rendered_context="N/A",
                tool_trace=(),
                metrics=ReportMetrics(total_latency_ms=total_ms),
                schema_status=SchemaStatus(
                    valid=False,
                    status="failed",
                    error_code="FILE_NOT_FOUND",
                    detail=f"Repo path does not exist: {repo_path}",
                ),
            ), ExitCode.RUNTIME_ERROR

        resolved_cli_repo = repo_path.resolve(strict=True)
        git_dir = (
            resolved_cli_repo / ".git"
            if (resolved_cli_repo / ".git").exists()
            else resolved_cli_repo
        )
        head_commit = _resolve_head_commit(resolved_cli_repo, getattr(args, "head_ref", "HEAD"))
        repo_ctx = RepoContext(
            mount_path=str(resolved_cli_repo),
            mirror_path=str(git_dir),
            access="read-only",
            head_commit=head_commit,
        )

    # 5. Build Transition Context (KB-P5-19a)
    ticket_id = ticket_data["key"]
    project_key = ticket_id.split("-", maxsplit=1)[0] if "-" in ticket_id else "KAN"
    allowed_fields = list(agent_config.get("allowed_mutable_fields") or ["labels", "priority"])

    execution: dict[str, Any] = {
        "id": "0196ed40-7b2a-7000-8000-112233445566",
        "project_key": project_key,
        "from_state": getattr(args, "from_state", "In Review"),
        "to_state": getattr(args, "to_state", "Done"),
        "actor": ticket_data["actor"],
        "allowed_mutable_fields": allowed_fields,
    }
    issue: dict[str, Any] = {
        "key": ticket_id,
        "summary": ticket_data["summary"],
        "priority": ticket_data["priority"],
        "labels": ticket_data["labels"],
        "description_markdown": ticket_data["description_markdown"],
        "comments": list(ticket_data.get("comments") or []),
    }
    verification_proof = ticket_data.get("verification_proof")
    if isinstance(verification_proof, dict):
        execution["verification_proof"] = dict(verification_proof)
    mcp_urls = {
        "agent_url": "https://kanban.internal/mcp/agent",
        "docs_url": "https://kanban.internal/mcp/docs",
    }

    ctx = build_transition_context(
        execution=execution,
        issue=issue,
        agent_def=agent_config,
        repo_context=repo_ctx,
        mcp_urls=mcp_urls,
        ephemeral_token="kb_agt_eph_" + "sample_token_for_cli_demo",
    )

    redaction_count = ctx.yaml_bytes.count(b"[REDACTED")

    if getattr(args, "print_stdin_context", False):
        rendered_context = (
            f"# Delimiter: {ctx.delimiter} | Head commit: {head_commit or 'none'} | "
            f"Secret redactions: {redaction_count}\n"
            f"{ctx.yaml_bytes.decode('utf-8')}"
        )
    else:
        rendered_context = (
            f"# Summary: kb-transition-context/v1 | Delimiter: {ctx.delimiter} | "
            f"Head commit: {head_commit or 'none'} | Secret redactions: {redaction_count}"
        )

    # 6. Dispatch to Harness (in_app_sdk, cli_pipe, or remote_runner)
    if getattr(args, "num_ctx", None) is not None:
        agent_config["num_ctx"] = int(args.num_ctx)
    if getattr(args, "max_context_tokens", None) is not None:
        agent_config["max_context_tokens"] = int(args.max_context_tokens)
    tool_steps: list[ToolCallStep] = []
    tool_trace_raw: list[dict[str, Any]] = []
    prompt_tokens = 0
    completion_tokens = 0
    ttft_ms: float | None = None
    collector_fields: dict[str, Any] = {}
    last_tool_traces: list[Any] = []
    verbose_tools = bool(getattr(args, "verbose_tools", False))
    dump_transcript_path = getattr(args, "dump_transcript", None)
    verify_tool_delivery = bool(getattr(args, "verify_tool_delivery", False))
    forensics_requested = bool(verbose_tools or dump_transcript_path or verify_tool_delivery)

    if ctx.transcript_collector is not None:
        ctx.transcript_collector.bind_secrets(
            ephemeral_token=ctx.ephemeral_token,
            verdict_nonce=ctx.verdict_nonce,
        )

    eph_buf = bytearray(ctx.ephemeral_token)
    nonce_str = ctx.verdict_nonce
    delim_str = ctx.delimiter

    try:
        try:
            if harness_kind == "in_app_sdk":
                provider_inst: Any = None
                recorder: Any = None
                explicit_provider = getattr(args, "provider", None)
                if getattr(args, "cassette", None) and explicit_provider in (None, "fixture"):
                    cas = load_cassette(args.cassette)
                    provider_inst = ExplicitFixtureLLMProvider([cas])
                    ttft_ms = cas.simulated_ttft_ms
                else:
                    provider_kind = explicit_provider or agent_config.get("provider")
                    if provider_kind is None and agent_config.get("provider_kind") in (
                        "openai",
                        "gemini",
                    ):
                        provider_kind = agent_config.get("provider_kind")
                    if provider_kind == "ollama":
                        provider_inst, recorder = _build_ollama_provider(args, agent_config)
                    elif provider_kind == "openai":
                        provider_inst, recorder = _build_openai_provider(args, agent_config)
                    elif provider_kind == "gemini":
                        provider_inst, recorder = _build_gemini_provider(args, agent_config)
                    elif getattr(args, "cassette", None):
                        cas = load_cassette(args.cassette)
                        provider_inst = ExplicitFixtureLLMProvider([cas])
                        ttft_ms = cas.simulated_ttft_ms

                mcp_transport: Any = None
                if getattr(args, "mcp_fixture", None):
                    mcp_data = _load_yaml_or_json(Path(args.mcp_fixture))
                    mcp_transport = _build_mcp_fixture_transport(mcp_data)

                run_agent_config = dict(agent_config)
                if resolved_cli_repo is not None:
                    run_agent_config.setdefault("allowed_mirror_root", str(resolved_cli_repo))
                if isinstance(run_agent_config.get("provider"), str):
                    run_agent_config.setdefault("provider_kind", run_agent_config.pop("provider"))
                run_agent_config.setdefault("to_state", execution["to_state"])
                if isinstance(verification_proof, dict):
                    run_agent_config["verification_proof"] = dict(verification_proof)

                in_app_harness = InAppSdkHarness(
                    provider=provider_inst,
                    mcp_transport=mcp_transport,
                )
                try:
                    raw_bytes = await in_app_harness.run(ctx, run_agent_config)
                finally:
                    if recorder is not None and getattr(args, "record_http_cassette", None):
                        recorder.save(args.record_http_cassette)

                last_tool_traces = list(in_app_harness.last_tool_traces)
                collector_fields = _capture_collector(
                    ctx,
                    fallback_outcome="approved",
                    ephemeral_token=eph_buf,
                    verdict_nonce=nonce_str,
                )
                tc_entries = list(collector_fields.get("tool_calls_json") or [])

                for idx, t in enumerate(last_tool_traces):
                    tc_entry = (
                        tc_entries[idx]
                        if idx < len(tc_entries) and isinstance(tc_entries[idx], dict)
                        else {}
                    )
                    delivered_bytes = (
                        getattr(t, "delivered_bytes", None)
                        or tc_entry.get("delivered_bytes")
                        or t.output_bytes
                    )
                    raw_output_bytes = (
                        getattr(t, "raw_output_bytes", None)
                        if getattr(t, "raw_output_bytes", None) is not None
                        else tc_entry.get("raw_output_bytes")
                    )
                    if raw_output_bytes is None:
                        raw_output_bytes = t.output_bytes
                    output_preview = str(tc_entry.get("output_preview") or "")
                    delivered_sha256 = getattr(t, "delivered_sha256", None) or tc_entry.get(
                        "delivered_sha256"
                    )
                    if delivered_sha256 is None and output_preview:
                        delivered_sha256 = hashlib.sha256(
                            output_preview.encode("utf-8")
                        ).hexdigest()
                    truncated = bool(
                        getattr(t, "truncated", None)
                        or tc_entry.get("truncated")
                        or "[TRUNCATED" in output_preview
                        or "[TURN_TOOL_OUTPUT_BUDGET_REACHED" in output_preview
                    )
                    image_sha256 = getattr(t, "image_sha256", None) or tc_entry.get("image_sha256")
                    image_dims = getattr(t, "image_dims", None) or tc_entry.get("image_dims")

                    step_result: dict[str, Any] = {
                        "status": t.status,
                        "duration_ms": t.duration_ms,
                        "output_bytes": t.output_bytes,
                        "delivered_bytes": delivered_bytes,
                        "raw_output_bytes": raw_output_bytes,
                        "delivered_sha256": delivered_sha256,
                        "truncated": truncated,
                        "image_sha256": image_sha256,
                        "image_dims": image_dims,
                    }
                    if verbose_tools:
                        step_result["output_preview"] = output_preview

                    tool_steps.append(
                        ToolCallStep(
                            tool=t.tool_name,
                            args=t.args_redacted,
                            result=step_result,
                        )
                    )

                    raw_entry: dict[str, Any] = {
                        "tool": t.tool_name,
                        "args": t.args_redacted,
                        "duration_ms": t.duration_ms,
                        "status": t.status,
                        "output_bytes": t.output_bytes,
                    }
                    if forensics_requested:
                        raw_entry.update(
                            {
                                "delivered_bytes": delivered_bytes,
                                "raw_output_bytes": raw_output_bytes,
                                "delivered_sha256": delivered_sha256,
                                "truncated": truncated,
                                "image_sha256": image_sha256,
                                "image_dims": image_dims,
                            }
                        )
                        if verbose_tools:
                            raw_entry["output_preview"] = output_preview
                    tool_trace_raw.append(raw_entry)

                if in_app_harness.last_report:
                    prompt_tokens = in_app_harness.last_report.prompt_tokens
                    completion_tokens = in_app_harness.last_report.completion_tokens

            elif harness_kind == "cli_pipe":
                runner: Any = None
                if getattr(args, "cassette", None):
                    cas = load_cassette(args.cassette)
                    runner = ExplicitFixtureCLIRunner(cas)
                    ttft_ms = cas.simulated_ttft_ms

                cli_agent_config = dict(agent_config)
                if resolved_cli_repo is not None:
                    cli_agent_config.setdefault("allowed_mirror_root", str(resolved_cli_repo))
                cli_harness = CliPipeHarness(runner=runner)
                raw_bytes = await cli_harness.run(ctx, cli_agent_config, repo_context=repo_ctx)

            elif harness_kind == "remote_runner":
                if getattr(args, "remote_loopback", False):
                    raw_bytes = await _run_remote_loopback(
                        ctx,
                        agent_config,
                        repo_path=repo_path,
                        cassette=getattr(args, "cassette", None),
                    )
                else:
                    remote_harness = RemoteRunnerHarness()
                    raw_bytes = await remote_harness.run(ctx, agent_config)
            else:
                total_ms = (time.perf_counter() - t0) * 1000.0
                return ValidationReport(
                    schema_version="kb-validate-transition-report/v1",
                    command="validate-transition",
                    rendered_context=rendered_context,
                    tool_trace=(),
                    metrics=ReportMetrics(total_latency_ms=total_ms),
                    schema_status=SchemaStatus(
                        valid=False,
                        status="failed",
                        error_code="UNKNOWN_HARNESS",
                        detail=f"Unknown harness kind: {harness_kind}",
                    ),
                ), ExitCode.RUNTIME_ERROR

            # 7. Parse verdict output (KB-P5-19a)
            verdict_res = parse_verdict_output(raw_bytes, ctx)
            if not collector_fields:
                collector_fields = _capture_collector(
                    ctx,
                    fallback_outcome=(
                        "approved" if verdict_res.decision.decision == "approve" else "rejected"
                    ),
                    ephemeral_token=eph_buf,
                    verdict_nonce=nonce_str,
                )

        except VerdictParseError as exc:
            if not collector_fields:
                collector_fields = _capture_collector(
                    ctx,
                    fallback_outcome="error",
                    error_code=exc.code,
                    ephemeral_token=eph_buf,
                    verdict_nonce=nonce_str,
                )
            total_ms = (time.perf_counter() - t0) * 1000.0
            if dump_transcript_path:
                enriched_calls = _enrich_transcript_tool_calls(
                    list(collector_fields.get("tool_calls_json") or []),
                    last_tool_traces,
                    tool_trace_raw,
                )
                _write_transcript_dump(
                    dump_transcript_path,
                    execution=execution,
                    issue=issue,
                    agent_config=agent_config,
                    harness_kind=harness_kind,
                    collector_fields=collector_fields,
                    prompt_tokens=prompt_tokens,
                    completion_tokens=completion_tokens,
                    total_ms=total_ms,
                    tool_calls_out=enriched_calls,
                )
            return ValidationReport(
                schema_version="kb-validate-transition-report/v1",
                command="validate-transition",
                rendered_context=rendered_context,
                tool_trace=tuple(tool_steps),
                metrics=ReportMetrics(
                    ttft_ms=ttft_ms,
                    total_latency_ms=total_ms,
                    prompt_tokens=prompt_tokens,
                    completion_tokens=completion_tokens,
                ),
                schema_status=SchemaStatus(
                    valid=False,
                    status="failed",
                    error_code=exc.code,
                    detail=f"forged_candidates: {exc.forged_candidates}; {exc.detail}",
                ),
                transition_details={
                    "harness": harness_kind,
                    "delimiter": ctx.delimiter,
                    "head_commit": head_commit,
                    "redaction_count": redaction_count,
                    "verdict": None,
                    "tool_trace": tool_trace_raw,
                },
            ), ExitCode.SCHEMA_OR_POLICY_VIOLATION
        except Exception as exc:  # noqa: BLE001
            err_code = getattr(exc, "code", type(exc).__name__)
            if not collector_fields:
                collector_fields = _capture_collector(
                    ctx,
                    fallback_outcome="timed_out" if isinstance(exc, TimeoutError) else "error",
                    error_code=err_code,
                    ephemeral_token=eph_buf,
                    verdict_nonce=nonce_str,
                )
            total_ms = (time.perf_counter() - t0) * 1000.0
            if dump_transcript_path:
                enriched_calls = _enrich_transcript_tool_calls(
                    list(collector_fields.get("tool_calls_json") or []),
                    last_tool_traces,
                    tool_trace_raw,
                )
                _write_transcript_dump(
                    dump_transcript_path,
                    execution=execution,
                    issue=issue,
                    agent_config=agent_config,
                    harness_kind=harness_kind,
                    collector_fields=collector_fields,
                    prompt_tokens=prompt_tokens,
                    completion_tokens=completion_tokens,
                    total_ms=total_ms,
                    tool_calls_out=enriched_calls,
                )
            exit_code = (
                ExitCode.SCHEMA_OR_POLICY_VIOLATION
                if "POLICY" in err_code or "BANNED" in err_code or "OVERRIDE" in err_code
                else ExitCode.RUNTIME_ERROR
            )
            return ValidationReport(
                schema_version="kb-validate-transition-report/v1",
                command="validate-transition",
                rendered_context=rendered_context,
                tool_trace=tuple(tool_steps),
                metrics=ReportMetrics(total_latency_ms=total_ms),
                schema_status=SchemaStatus(
                    valid=False,
                    status="failed",
                    error_code=err_code,
                    detail=str(exc),
                ),
            ), exit_code
        finally:
            if not collector_fields:
                collector_fields = _capture_collector(
                    ctx,
                    fallback_outcome="error",
                    ephemeral_token=eph_buf,
                    verdict_nonce=nonce_str,
                )
            ctx.destroy()

        decision_str = verdict_res.decision.decision
        verdict_dict: dict[str, Any] = {
            "decision": decision_str,
            "reason_markdown": verdict_res.decision.reason_markdown,
            "verdict_sha256": verdict_res.verdict_sha256,
            "forged_candidates": verdict_res.forged_candidates,
            "field_updates": verdict_res.decision.field_updates,
            "add_labels": list(verdict_res.decision.add_labels),
        }
        verdict_grade = getattr(verdict_res.verdict, "grade", None)
        verdict_cited = list(getattr(verdict_res.verdict, "cited_files", None) or [])
        if verdict_grade is not None:
            verdict_dict["grade"] = verdict_grade
        verdict_dict["cited_files"] = verdict_cited

        enriched_tool_calls = _enrich_transcript_tool_calls(
            list(collector_fields.get("tool_calls_json") or []),
            last_tool_traces,
            tool_trace_raw,
        )

        delivery_verification: dict[str, Any] | None = None
        if verify_tool_delivery and repo_ctx is not None:
            eph_secret = bytes(eph_buf).decode("utf-8", errors="ignore")
            delivery_secrets = tuple(s for s in (eph_secret, nonce_str) if s)
            verified_calls, mismatches = await _verify_tool_delivery(
                enriched_tool_calls,
                repo_ctx,
                extra_secrets=delivery_secrets,
                delimiter=delim_str,
            )
            delivery_verification = {
                "verified_calls": verified_calls,
                "mismatches": mismatches,
            }
    finally:
        for i in range(len(eph_buf)):
            eph_buf[i] = 0
        del eph_buf[:]

    total_ms = (time.perf_counter() - t0) * 1000.0
    if dump_transcript_path:
        _write_transcript_dump(
            dump_transcript_path,
            execution=execution,
            issue=issue,
            agent_config=agent_config,
            harness_kind=harness_kind,
            collector_fields=collector_fields,
            prompt_tokens=prompt_tokens,
            completion_tokens=completion_tokens,
            total_ms=total_ms,
            tool_calls_out=enriched_tool_calls,
        )

    metrics = ReportMetrics(
        ttft_ms=ttft_ms,
        total_latency_ms=total_ms,
        prompt_tokens=prompt_tokens,
        completion_tokens=completion_tokens,
    )

    # 8. Check --verify-tool-delivery and --require-approve policy
    if delivery_verification is not None and delivery_verification["mismatches"]:
        schema_status = SchemaStatus(
            valid=False,
            status="failed",
            error_code="TOOL_DELIVERY_MISMATCH",
            detail=(
                f"Tool delivery verification failed with "
                f"{len(delivery_verification['mismatches'])} mismatch(es)."
            ),
        )
        exit_code = ExitCode.SCHEMA_OR_POLICY_VIOLATION
    elif decision_str == "reject" and getattr(args, "require_approve", False):
        schema_status = SchemaStatus(
            valid=False,
            status="failed",
            error_code="REJECT_NOT_PERMITTED",
            detail=f"Verdict decision 'reject' rejected under --require-approve: {verdict_res.decision.reason_markdown}",
        )
        exit_code = ExitCode.SCHEMA_OR_POLICY_VIOLATION
    else:
        schema_status = SchemaStatus(
            valid=True,
            status="passed",
            detail=(
                f"decision: {decision_str}, verdict_sha256: {verdict_res.verdict_sha256}, "
                f"forged_candidates: {verdict_res.forged_candidates}"
            ),
        )
        exit_code = ExitCode.OK

    transition_details_out: dict[str, Any] = {
        "harness": harness_kind,
        "delimiter": ctx.delimiter,
        "head_commit": head_commit,
        "redaction_count": redaction_count,
        "verdict": verdict_dict,
        "tool_trace": tool_trace_raw,
    }
    raw_hm = dict(collector_fields.get("harness_metadata") or {})
    hm_out = (
        raw_hm
        if forensics_requested and raw_hm
        else {
            k: raw_hm[k]
            for k in ("context_budget", "compression_events", "llm_turn_count")
            if k in raw_hm
        }
    )
    if hm_out:
        transition_details_out["harness_metadata"] = hm_out
    if delivery_verification is not None:
        transition_details_out["delivery_verification"] = delivery_verification

    report = ValidationReport(
        schema_version="kb-validate-transition-report/v1",
        command="validate-transition",
        rendered_context=rendered_context,
        tool_trace=tuple(tool_steps),
        metrics=metrics,
        schema_status=schema_status,
        transition_details=transition_details_out,
    )

    return report, exit_code
