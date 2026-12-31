# Copyright 2026 Kanban Platform Contributors
# Apache-2.0 License. See LICENSE for details.
"""CLI tests for kanban-agent validate-tool-call (KAN-556)."""

from __future__ import annotations

import json
from types import SimpleNamespace
from typing import TYPE_CHECKING, Any

import httpx
import pytest
import yaml

from agent.cli import get_registered_subcommands, main
from agent.cli_commands.validate_tool_call import handle_validate_tool_call
from agent.cli_report import ExitCode, ValidationReport
from agent.providers.base import EmittedToolCall, ToolProbeResult
from agent.testing.fixtures import Cassette
from agent.validation.canary import VALIDATION_CANARY_TOOL_NAME

if TYPE_CHECKING:
    from pathlib import Path


def test_validate_tool_call_is_registered() -> None:
    """Verify validate-tool-call subcommand is registered on agent CLI."""
    assert "validate-tool-call" in get_registered_subcommands()


def test_validate_tool_call_fixture_pass_text_and_json(
    tmp_path: Path,
    capsys: pytest.CaptureFixture[str],
) -> None:
    """Verify positive fixture canary run exits 0, renders 4 sections, and scrubs nonces."""
    code = main(["validate-tool-call", "--verbose-tools"])
    assert code == ExitCode.OK.value
    out = capsys.readouterr().out
    assert "=== 1. RENDERED CONTEXT ===" in out
    assert "=== 2. TOOL TRACE ===" in out
    assert "=== 3. LATENCY & TOKENS ===" in out
    assert "=== 4. SCHEMA & POLICY STATUS ===" in out
    assert "kanban_validation_ping" in out
    assert "[REDACTED_NONCE]" in out
    assert "valid: true" in out

    code_json = main(["validate-tool-call", "--report", "json"])
    assert code_json == ExitCode.OK.value
    parsed = ValidationReport.model_validate(json.loads(capsys.readouterr().out))
    assert parsed.command == "validate-tool-call"
    assert parsed.schema_status.valid is True
    assert parsed.tool_trace[0].tool == "kanban_validation_ping"

    # Explicit cassette with matcher.model overrides default fixture-echo-v1 model
    model_cas = tmp_path / "model_match.yaml"
    model_cas.write_text(
        yaml.safe_dump(
            {
                "cassette_version": 1,
                "matcher": {"model": "custom-fixture-model"},
                "tool_script": [
                    {
                        "call": {
                            "tool": VALIDATION_CANARY_TOOL_NAME,
                            "args": {"echo_nonce": "{{challenge_nonce}}", "probe_status": "ready"},
                        }
                    }
                ],
            }
        ),
        encoding="utf-8",
    )
    assert main(["validate-tool-call", "--cassette", str(model_cas)]) == ExitCode.OK.value
    capsys.readouterr()


@pytest.mark.parametrize(
    ("cassette_body", "expected_code"),
    [
        (
            {"cassette_version": 1, "matcher": {}, "stream_chunks": ["no tool"]},
            "TOOL_NOT_CALLED",
        ),
        (
            {
                "cassette_version": 1,
                "matcher": {},
                "tool_script": [{"call": {"tool": "read_ticket", "args": {"identifier": "KAN-1"}}}],
            },
            "WRONG_TOOL_CALLED",
        ),
        (
            {
                "cassette_version": 1,
                "matcher": {},
                "tool_script": [
                    {
                        "call": {
                            "tool": "kanban_validation_ping",
                            "args": {"echo_nonce": "{{challenge_nonce}}", "probe_status": "ready"},
                        }
                    },
                    {
                        "call": {
                            "tool": "kanban_validation_ping",
                            "args": {"echo_nonce": "{{challenge_nonce}}", "probe_status": "ready"},
                        }
                    },
                ],
            },
            "MULTIPLE_TOOLS_CALLED",
        ),
        (
            {
                "cassette_version": 1,
                "matcher": {},
                "tool_script": [
                    {
                        "call": {
                            "tool": "kanban_validation_ping",
                            "args": {
                                "echo_nonce": "wrong-nonce-value-123456",
                                "probe_status": "ready",
                            },
                        }
                    }
                ],
            },
            "NONCE_MISMATCH",
        ),
        (
            {
                "cassette_version": 1,
                "matcher": {},
                "tool_script": [
                    {
                        "call": {
                            "tool": "kanban_validation_ping",
                            "args": {"echo_nonce": "short", "probe_status": "ready"},
                        }
                    }
                ],
            },
            "SCHEMA_INVALID",
        ),
    ],
)
def test_validate_tool_call_negative_cassettes_exit_2(
    tmp_path: Path,
    capsys: pytest.CaptureFixture[str],
    cassette_body: dict[str, Any],
    expected_code: str,
) -> None:
    """Verify all canary policy/validation failure modes exit with code 2."""
    cas_path = tmp_path / f"{expected_code.lower()}.yaml"
    Cassette.model_validate(cassette_body)
    cas_path.write_text(yaml.safe_dump(cassette_body), encoding="utf-8")

    code = main(["validate-tool-call", "--cassette", str(cas_path), "--report", "json"])
    assert code == ExitCode.SCHEMA_OR_POLICY_VIOLATION.value
    report = ValidationReport.model_validate(json.loads(capsys.readouterr().out))
    assert report.schema_status.valid is False
    assert report.schema_status.error_code == expected_code


def test_validate_tool_call_router_and_air_gap(
    tmp_path: Path,
    capsys: pytest.CaptureFixture[str],
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Verify router mode succeeds across candidates and --air-gap blocks cloud providers."""
    code = main(
        [
            "validate-tool-call",
            "--provider",
            "router",
            "--route",
            "fixture,fixture",
            "--report",
            "json",
        ]
    )
    assert code == ExitCode.OK.value
    report = ValidationReport.model_validate(json.loads(capsys.readouterr().out))
    assert len(report.metrics.route_trace) == 1
    assert report.metrics.route_trace[0]["outcome"] == "success"

    # Router with ollama/openai/gemini candidate builders & air-gap filtering to ollama
    monkeypatch.setattr(
        "agent.cli_commands.validate_tool_call._resolve_transport",
        lambda _args: httpx.MockTransport(lambda _r: httpx.Response(503)),
    )
    assert (
        main(
            [
                "validate-tool-call",
                "--provider",
                "router",
                "--route",
                "ollama,openai,gemini,fixture",
                "--model",
                "qwen2.5-coder:7b",
                "--report",
                "json",
            ]
        )
        # Strict residency lock (KAN-970): ollama 503 never fails over across tiers
        == ExitCode.RUNTIME_ERROR.value
    )
    capsys.readouterr()

    # Router missing cassette -> exit 1
    assert (
        main(
            [
                "validate-tool-call",
                "--provider",
                "router",
                "--cassette",
                str(tmp_path / "missing.yaml"),
                "--report",
                "json",
            ]
        )
        == ExitCode.RUNTIME_ERROR.value
    )
    capsys.readouterr()

    # Router unsupported candidate kind -> exit 1
    assert (
        main(
            [
                "validate-tool-call",
                "--provider",
                "router",
                "--route",
                "bogus",
                "--report",
                "json",
            ]
        )
        == ExitCode.RUNTIME_ERROR.value
    )
    capsys.readouterr()

    code_ag = main(["validate-tool-call", "--provider", "openai", "--air-gap", "--report", "json"])
    assert code_ag == ExitCode.SCHEMA_OR_POLICY_VIOLATION.value
    ag_report = ValidationReport.model_validate(json.loads(capsys.readouterr().out))
    assert ag_report.schema_status.valid is False
    assert ag_report.schema_status.error_code == "AIR_GAP_EGRESS_DENIED"


def test_validate_tool_call_cli_pipe_and_scrubbing(
    tmp_path: Path,
    capsys: pytest.CaptureFixture[str],
) -> None:
    """Verify cli_pipe mode runs end-to-end with fixture cassette and scrubs tokens/nonces."""
    cas_path = tmp_path / "cli_canary.yaml"
    cas_path.write_text(
        """
cassette_version: 1
matcher: {}
simulated_ttft_ms: 50.0
tool_script:
  - call:
      tool: kanban_validation_ping
      args:
        echo_nonce: "{{challenge_nonce}}"
        probe_status: ready
""",
        encoding="utf-8",
    )

    def _custom_scrubber(text: str) -> str:
        return text.replace("CANARY VALIDATION PROBE", "SCRUBBED PROBE")

    code = main(
        [
            "validate-tool-call",
            "--provider",
            "cli_pipe",
            "--cli-binary",
            "codex",
            "--cassette",
            str(cas_path),
        ],
        scrubber=_custom_scrubber,
    )
    assert code == ExitCode.OK.value
    out = capsys.readouterr().out
    assert "SCRUBBED PROBE" in out
    assert "kb_agt_val_" not in out

    # Missing cli_pipe cassette -> exit 1
    code_miss = main(
        [
            "validate-tool-call",
            "--provider",
            "cli_pipe",
            "--cassette",
            str(tmp_path / "no_cli.yaml"),
            "--report",
            "json",
        ]
    )
    assert code_miss == ExitCode.RUNTIME_ERROR.value
    capsys.readouterr()


def test_validate_tool_call_openai_gemini_and_http_cassette(
    tmp_path: Path,
    capsys: pytest.CaptureFixture[str],
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Verify openai, gemini, num_ctx, http_cassette, and unknown provider error branches."""
    # Empty http_cassette path passes through CassetteTransport construction
    http_cas = tmp_path / "http_cas.yaml"
    http_cas.write_text(
        yaml.safe_dump({"cassette_version": 1, "matcher": {}, "http_exchanges": []}),
        encoding="utf-8",
    )

    async def _fake_probe(self: object, req: object) -> ToolProbeResult:
        _ = self
        prompt_txt = getattr(req, "prompt", "")
        nonce = prompt_txt.split("echo_nonce=")[1].split(" ")[0]
        return ToolProbeResult(
            tool_calls=(
                EmittedToolCall(
                    id="c1",
                    name=VALIDATION_CANARY_TOOL_NAME,
                    arguments={"echo_nonce": nonce, "probe_status": "ready"},
                ),
            ),
            aborted_early=True,
            ttft_ms=1.0,
            total_latency_ms=2.0,
            prompt_tokens=10,
            completion_tokens=5,
        )

    monkeypatch.setattr(
        "agent.providers.openai_provider.OpenAIProvider.probe_tool_call", _fake_probe
    )
    monkeypatch.setattr("agent.providers.gemini.GeminiProvider.probe_tool_call", _fake_probe)

    assert (
        main(
            [
                "validate-tool-call",
                "--provider",
                "openai",
                "--model",
                "gpt-4o-mini",
                "--http-cassette",
                str(http_cas),
                "--report",
                "json",
            ]
        )
        == ExitCode.OK.value
    )
    capsys.readouterr()

    assert (
        main(
            [
                "validate-tool-call",
                "--provider",
                "gemini",
                "--model",
                "gemini-2.5-flash",
                "--report",
                "json",
            ]
        )
        == ExitCode.OK.value
    )
    capsys.readouterr()

    # Ollama with --num-ctx
    monkeypatch.setattr("agent.providers.ollama.OllamaProvider.probe_tool_call", _fake_probe)
    assert (
        main(
            [
                "validate-tool-call",
                "--provider",
                "ollama",
                "--model",
                "qwen2.5-coder:7b",
                "--num-ctx",
                "4096",
                "--report",
                "json",
            ]
        )
        == ExitCode.OK.value
    )
    capsys.readouterr()


@pytest.mark.asyncio
async def test_validate_tool_call_unsupported_provider_namespace() -> None:
    """Verify unsupported provider name returns RUNTIME_ERROR cleanly."""
    rep, exit_code = await handle_validate_tool_call(
        SimpleNamespace(provider="unsupported_kind", model="m", air_gap=False)  # type: ignore[arg-type]
    )
    assert exit_code == ExitCode.RUNTIME_ERROR
    assert rep.schema_status.valid is False
    assert rep.schema_status.error_code == "ValueError"


def test_validate_tool_call_runtime_errors_exit_1(
    tmp_path: Path,
    capsys: pytest.CaptureFixture[str],
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Verify missing cassette exits 1, HTTP 400 tool-unsupported exits 2, HTTP 500 exits 1."""
    code_missing = main(
        ["validate-tool-call", "--cassette", str(tmp_path / "missing.yaml"), "--report", "json"]
    )
    assert code_missing == ExitCode.RUNTIME_ERROR.value
    rep_missing = ValidationReport.model_validate(json.loads(capsys.readouterr().out))
    assert rep_missing.schema_status.valid is False

    def _mock_400_transport(_args: object) -> httpx.MockTransport:
        return httpx.MockTransport(
            lambda _req: httpx.Response(
                400,
                json={"error": "model does not support tools"},
            )
        )

    monkeypatch.setattr(
        "agent.cli_commands.validate_tool_call._resolve_transport",
        _mock_400_transport,
    )
    code_unsupported = main(
        [
            "validate-tool-call",
            "--provider",
            "ollama",
            "--model",
            "llama3.3",
            "--report",
            "json",
        ]
    )
    assert code_unsupported == ExitCode.SCHEMA_OR_POLICY_VIOLATION.value
    rep_unsup = ValidationReport.model_validate(json.loads(capsys.readouterr().out))
    assert rep_unsup.schema_status.error_code == "TOOL_CALLING_UNSUPPORTED"

    def _mock_500_transport(_args: object) -> httpx.MockTransport:
        return httpx.MockTransport(lambda _req: httpx.Response(500, json={"error": "server down"}))

    monkeypatch.setattr(
        "agent.cli_commands.validate_tool_call._resolve_transport",
        _mock_500_transport,
    )
    code_500 = main(
        [
            "validate-tool-call",
            "--provider",
            "ollama",
            "--model",
            "llama3.3",
            "--report",
            "json",
        ]
    )
    assert code_500 == ExitCode.RUNTIME_ERROR.value
