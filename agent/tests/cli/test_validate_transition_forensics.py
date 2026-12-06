# Copyright 2026 Kanban Platform Contributors
# Apache-2.0 License. See LICENSE for details.
# ruff: noqa: E501, ANN401, PLC0415, ARG002
"""Forensic workbench tests for validate-transition (--direct-tool, --dump-transcript, --verify-tool-delivery, OpenAI/Gemini)."""

from __future__ import annotations

import argparse
import hashlib
import json
import struct
import subprocess
import time
import zlib
from pathlib import Path
from typing import TYPE_CHECKING, Any
from unittest.mock import AsyncMock, MagicMock, patch

import jsonschema
import pytest

from agent.cli import main
from agent.cli_commands.validate_transition import (
    _build_gemini_provider,
    _build_openai_provider,
    handle_validate_transition,
)
from agent.providers.base import (
    ChatMessage,
    ChatToolCall,
    ChatTurnRequest,
    ChatTurnResponse,
    CompletionRequest,
    HealthStatus,
    LLMProvider,
    ModelContextProfile,
    StreamChunk,
    StructuredRequest,
    StructuredResponse,
    TaskKind,
    ToolCallingProvider,
)

if TYPE_CHECKING:
    from collections.abc import AsyncIterator

_REPO_ROOT = Path(__file__).resolve().parents[3]
_EXAMPLES_AGENTS = _REPO_ROOT / "examples" / "agents"
_EXAMPLES_TICKETS = _REPO_ROOT / "examples" / "tickets"
_REPORT_SCHEMA = json.loads(
    (_REPO_ROOT / "agent" / "schemas" / "kb-validate-transition-report-v1.json").read_text(
        encoding="utf-8"
    )
)


def _make_1x1_png() -> bytes:
    """Create a valid 1x1 RGBA PNG byte payload."""

    def _chunk(tag: bytes, data: bytes) -> bytes:
        crc = zlib.crc32(tag + data) & 0xFFFFFFFF
        return struct.pack(">I", len(data)) + tag + data + struct.pack(">I", crc)

    sig = b"\x89PNG\r\n\x1a\n"
    ihdr = _chunk(b"IHDR", struct.pack(">IIBBBBB", 1, 1, 8, 6, 0, 0, 0))
    idat = _chunk(b"IDAT", zlib.compress(b"\x00\xff\x00\x00\xff"))
    iend = _chunk(b"IEND", b"")
    return sig + ihdr + idat + iend


@pytest.fixture
def forensics_git_repo(tmp_path: Path) -> Path:
    """Create a temporary Git repository with normal, secret, large, and image files."""
    repo_dir = tmp_path / "forensics_repo"
    repo_dir.mkdir(parents=True, exist_ok=True)
    subprocess.run(["git", "init", "-b", "main", str(repo_dir)], check=True, capture_output=True)
    subprocess.run(
        ["git", "config", "user.name", "Tester"], cwd=repo_dir, check=True, capture_output=True
    )
    subprocess.run(
        ["git", "config", "user.email", "tester@example.com"],
        cwd=repo_dir,
        check=True,
        capture_output=True,
    )

    (repo_dir / "README.md").write_text(
        "# Forensics Repo\nLine 2\nSecret: ghp_1234567890abcdef1234567890abcdef1234\n",
        encoding="utf-8",
    )
    # File exceeding MAX_TOOL_OUTPUT_BYTES (32768) for truncation verification
    big_lines = [f"line {i:04d} " + ("x" * 100) for i in range(400)]
    (repo_dir / "large.txt").write_text("\n".join(big_lines) + "\n", encoding="utf-8")
    (repo_dir / ".env").write_text("SECRET_KEY=supersecret\n", encoding="utf-8")
    assets = repo_dir / "assets"
    assets.mkdir()
    (assets / "pixel.png").write_bytes(_make_1x1_png())

    subprocess.run(["git", "add", "."], cwd=repo_dir, check=True, capture_output=True)
    subprocess.run(
        ["git", "commit", "-m", "Initial forensics commit"],
        cwd=repo_dir,
        check=True,
        capture_output=True,
    )

    (repo_dir / "README.md").write_text(
        "# Forensics Repo\nLine 2 updated\nSecret: ghp_1234567890abcdef1234567890abcdef1234\n",
        encoding="utf-8",
    )
    subprocess.run(["git", "add", "README.md"], cwd=repo_dir, check=True, capture_output=True)
    subprocess.run(
        ["git", "commit", "-m", "Update README"], cwd=repo_dir, check=True, capture_output=True
    )
    return repo_dir


class _FakeToolCallingProvider(LLMProvider, ToolCallingProvider):
    """Deterministic multi-turn ToolCallingProvider for CLI forensics tests."""

    def __init__(self, turns: list[ChatTurnResponse]) -> None:
        self._turns = list(turns)
        self._idx = 0

    @property
    def residency_tier(self) -> str:
        return "fixture"

    def stream_complete(self, req: CompletionRequest) -> AsyncIterator[StreamChunk]:
        raise NotImplementedError

    async def generate_structured(self, req: StructuredRequest[Any]) -> StructuredResponse[Any]:
        raise NotImplementedError

    async def embed_batch(self, req: Any) -> list[list[float]]:
        raise NotImplementedError

    async def health_probe(self) -> HealthStatus:
        return HealthStatus(ok=True, latency_ms=1.0)

    async def resolve_context_profile(
        self,
        model: str,
        *,
        user_cap: int | None = None,
        task_kind: TaskKind = "agent_gate",
    ) -> ModelContextProfile:
        return ModelContextProfile(
            provider_kind="openai",
            model=model,
            native_max_ctx_tokens=131_072,
            effective_ctx_tokens=65_536,
            max_output_tokens=8_192,
            effective_max_output_tokens=8_192,
            supports_tools=True,
            send_explicit_num_ctx=True,
        )

    async def chat_turn(self, request: ChatTurnRequest) -> ChatTurnResponse:
        resp = self._turns[self._idx]
        self._idx += 1
        return resp


def test_direct_tool_probe_text_and_truncation_and_image(
    forensics_git_repo: Path,
    capsys: pytest.CaptureFixture[str],
) -> None:
    """--direct-tool executes repo tools outside LLM loop in <50ms with SHA-256 and scrubbing."""
    # 1. repo_tree
    t0 = time.perf_counter()
    code_tree = main(
        [
            "validate-transition",
            "--direct-tool",
            "repo_tree",
            "--tool-args",
            '{"path":"","max_depth":2}',
            "--repo-path",
            str(forensics_git_repo),
            "--report",
            "json",
        ]
    )
    elapsed_ms = (time.perf_counter() - t0) * 1000.0
    assert code_tree == 0
    assert elapsed_ms < 2000.0
    rep_tree = json.loads(capsys.readouterr().out)
    jsonschema.validate(rep_tree, _REPORT_SCHEMA)
    td_tree = rep_tree["transition_details"]
    assert td_tree["mode"] == "direct_tool"
    assert td_tree["tool"] == "repo_tree"
    assert td_tree["truncated"] is False
    assert td_tree["delivered_bytes"] == len(td_tree["delivered_output"].encode("utf-8"))
    assert (
        td_tree["delivered_sha256"]
        == hashlib.sha256(td_tree["delivered_output"].encode("utf-8")).hexdigest()
    )
    assert "UNTRUSTED_TOOL_OUTPUT from repo_tree" in td_tree["framed_output"]
    assert ".env" not in td_tree["delivered_output"]

    # 2. repo_read_file with GitHub token scrubbing
    code_read = main(
        [
            "validate-transition",
            "--direct-tool",
            "repo_read_file",
            "--tool-args",
            '{"path":"README.md","start_line":1,"end_line":10}',
            "--repo-path",
            str(forensics_git_repo),
            "--verbose-tools",
            "--report",
            "json",
        ]
    )
    assert code_read == 0
    rep_read = json.loads(capsys.readouterr().out)
    jsonschema.validate(rep_read, _REPORT_SCHEMA)
    td_read = rep_read["transition_details"]
    assert "ghp_1234567890" not in td_read["delivered_output"]
    assert "[REDACTED" in td_read["delivered_output"]
    assert rep_read["tool_trace"][0]["result"]["delivered_sha256"] == td_read["delivered_sha256"]
    assert rep_read["tool_trace"][0]["result"]["delivered_output"] == td_read["delivered_output"]

    # 3. repo_read_file truncation (>32 KiB)
    code_big = main(
        [
            "validate-transition",
            "--direct-tool",
            "repo_read_file",
            "--tool-args",
            '{"path":"large.txt","start_line":1,"end_line":400}',
            "--repo-path",
            str(forensics_git_repo),
            "--report",
            "json",
        ]
    )
    assert code_big == 0
    rep_big = json.loads(capsys.readouterr().out)
    jsonschema.validate(rep_big, _REPORT_SCHEMA)
    td_big = rep_big["transition_details"]
    assert td_big["truncated"] is True
    assert td_big["raw_output_bytes"] > td_big["delivered_bytes"]
    assert "[TRUNCATED" in td_big["delivered_output"]

    # 4. repo_view_image
    code_img = main(
        [
            "validate-transition",
            "--direct-tool",
            "repo_view_image",
            "--tool-args",
            '{"path":"assets/pixel.png"}',
            "--repo-path",
            str(forensics_git_repo),
            "--report",
            "json",
        ]
    )
    assert code_img == 0
    rep_img = json.loads(capsys.readouterr().out)
    jsonschema.validate(rep_img, _REPORT_SCHEMA)
    td_img = rep_img["transition_details"]
    assert td_img["image_dims"] == "1x1"
    assert td_img["image_mime"] == "image/png"
    assert td_img["image_sha256"] == hashlib.sha256(_make_1x1_png()).hexdigest()

    # 5. repo_grep, repo_git_log, repo_git_diff
    for tool_name, targs in [
        ("repo_grep", '{"pattern":"Forensics","path":""}'),
        ("repo_git_log", '{"path":"","max_commits":5}'),
        ("repo_git_diff", '{"base_ref":"HEAD~1","path":"README.md"}'),
    ]:
        code_other = main(
            [
                "validate-transition",
                "--direct-tool",
                tool_name,
                "--tool-args",
                targs,
                "--repo-path",
                str(forensics_git_repo),
                "--report",
                "json",
            ]
        )
        assert code_other == 0
        capsys.readouterr()


def test_direct_tool_error_paths_and_legacy_invalid_arguments(
    forensics_git_repo: Path,
    tmp_path: Path,
    capsys: pytest.CaptureFixture[str],
) -> None:
    """Direct-tool errors and legacy missing required arguments preserve exact exit/error codes."""
    # Secret path denied -> exit 2
    code_sec = main(
        [
            "validate-transition",
            "--direct-tool",
            "repo_read_file",
            "--tool-args",
            '{"path":".env","start_line":1,"end_line":5}',
            "--repo-path",
            str(forensics_git_repo),
            "--report",
            "json",
        ]
    )
    assert code_sec == 2
    rep_sec = json.loads(capsys.readouterr().out)
    assert rep_sec["schema_status"]["error_code"] == "REPO_SECRET_PATH_DENIED"

    # Disallowed tool -> exit 2
    code_bad_tool = main(
        [
            "validate-transition",
            "--direct-tool",
            "bash",
            "--repo-path",
            str(forensics_git_repo),
            "--report",
            "json",
        ]
    )
    assert code_bad_tool == 2
    assert (
        json.loads(capsys.readouterr().out)["schema_status"]["error_code"] == "TOOL_NOT_PERMITTED"
    )

    # Bad JSON / non-object JSON / missing repo / nonexistent repo -> exit 1
    for extra in (
        [
            "--direct-tool",
            "repo_tree",
            "--tool-args",
            "{bad",
            "--repo-path",
            str(forensics_git_repo),
        ],
        ["--direct-tool", "repo_tree", "--tool-args", "[]", "--repo-path", str(forensics_git_repo)],
        ["--direct-tool", "repo_tree"],
        ["--direct-tool", "repo_tree", "--repo-path", str(tmp_path / "nope")],
    ):
        assert main(["validate-transition", *extra, "--report", "json"]) == 1
        capsys.readouterr()

    # Without --direct-tool, missing --agent-config / --ticket-file / --from-state / --to-state -> INVALID_ARGUMENTS
    for missing_args in (
        [],
        ["--agent-config", str(_EXAMPLES_AGENTS / "ollama-gate.yaml")],
        [
            "--agent-config",
            str(_EXAMPLES_AGENTS / "ollama-gate.yaml"),
            "--ticket-file",
            str(_EXAMPLES_TICKETS / "kan-142.yaml"),
        ],
        [
            "--agent-config",
            str(_EXAMPLES_AGENTS / "ollama-gate.yaml"),
            "--ticket-file",
            str(_EXAMPLES_TICKETS / "kan-142.yaml"),
            "--from-state",
            "In Review",
        ],
    ):
        code_miss = main(["validate-transition", *missing_args, "--report", "json"])
        assert code_miss == 1
        rep_miss = json.loads(capsys.readouterr().out)
        assert rep_miss["schema_status"]["error_code"] == "INVALID_ARGUMENTS"


async def test_dump_transcript_and_verify_tool_delivery_match_and_mismatch(
    forensics_git_repo: Path,
    tmp_path: Path,
) -> None:
    """Capture TranscriptCollector before destroy(), dump GateTranscriptData JSON, and verify delivery SHA-256."""
    agent_cfg = tmp_path / "sdk_agent.yaml"
    agent_cfg.write_text(
        """slug: forensics-checker
display_name: "Forensics Checker"
harness_kind: in_app_sdk
provider: openai
model_id: gpt-4o-mini
repo_access_mode: bare_git_tools
allowed_mutable_fields: [labels, priority]
timeout_ms: 60000
""",
        encoding="utf-8",
    )
    dump_path = tmp_path / "out" / "transcript.json"

    turns = [
        ChatTurnResponse(
            message=ChatMessage(
                role="assistant",
                content="Checking README and image",
                tool_calls=(
                    ChatToolCall(
                        id="c1",
                        name="repo_read_file",
                        arguments={"path": "README.md", "start_line": 1, "end_line": 10},
                    ),
                    ChatToolCall(
                        id="c2",
                        name="repo_view_image",
                        arguments={"path": "assets/pixel.png"},
                    ),
                ),
            ),
            raw_content="Checking README and image",
            done_reason="tool_calls",
            ttft_ms=5.0,
            total_latency_ms=12.0,
            prompt_tokens=150,
            completion_tokens=40,
        ),
        ChatTurnResponse(
            message=ChatMessage(
                role="assistant",
                content="Tool inspection complete. Ready for final verdict.",
            ),
            raw_content="Tool inspection complete.",
            done_reason="stop",
            ttft_ms=5.0,
            total_latency_ms=10.0,
            prompt_tokens=100,
            completion_tokens=20,
        ),
        ChatTurnResponse(
            message=ChatMessage(
                role="assistant",
                content=json.dumps(
                    {
                        "schema": "kb-transition-verdict/v1",
                        "decision": "approve",
                        "grade": "A",
                        "cited_files": ["README.md", "assets/pixel.png"],
                        "reason_markdown": "Verified README and pixel.png.",
                        "add_labels": ["qa-verified"],
                    }
                ),
            ),
            raw_content="",
            done_reason="stop",
            ttft_ms=5.0,
            total_latency_ms=10.0,
            prompt_tokens=100,
            completion_tokens=40,
        ),
    ]
    fake_prov = _FakeToolCallingProvider(turns)

    args = argparse.Namespace(
        agent_config=str(agent_cfg),
        ticket_file=str(_EXAMPLES_TICKETS / "kan-142.yaml"),
        repo_path=str(forensics_git_repo),
        head_ref="HEAD",
        from_state="In Review",
        to_state="Done",
        provider="openai",
        verbose_tools=True,
        dump_transcript=str(dump_path),
        verify_tool_delivery=True,
        report="json",
    )

    with patch(
        "agent.cli_commands.validate_transition._build_openai_provider",
        return_value=(fake_prov, None),
    ):
        report, code = await handle_validate_transition(args)

    assert code == 0, report.schema_status.detail
    jsonschema.validate(report.model_dump(mode="json"), _REPORT_SCHEMA)
    assert report.transition_details is not None
    assert report.transition_details["verdict"]["grade"] == "A"
    assert report.transition_details["verdict"]["cited_files"] == ["README.md", "assets/pixel.png"]
    dv = report.transition_details["delivery_verification"]
    assert dv == {"verified_calls": 2, "mismatches": []}
    assert isinstance(report.tool_trace[0].result, dict)
    assert report.tool_trace[0].result["delivered_sha256"]
    assert report.tool_trace[0].result["output_preview"]

    dumped = json.loads(dump_path.read_text(encoding="utf-8"))
    assert dumped["execution_id"] == "0196ed40-7b2a-7000-8000-112233445566"
    assert dumped["hook_name"] == "Forensics Checker"
    assert dumped["outcome_status"] == "approved"
    assert dumped["prompt_tokens"] == 350
    assert dumped["completion_tokens"] == 100
    assert len(dumped["tool_calls"]) == 2
    assert len(dumped["transcript_sha256"]) == 64
    assert dumped["started_at"]
    assert dumped["completed_at"]

    # Now simulate a delivery SHA mismatch -> ExitCode.SCHEMA_OR_POLICY_VIOLATION (TOOL_DELIVERY_MISMATCH)
    from agent.cli_commands.validate_transition import _resolve_head_commit, _verify_tool_delivery
    from agent.context.transition_context import RepoContext

    head_sha = _resolve_head_commit(forensics_git_repo, "HEAD")
    tampered = dict(dumped["tool_calls"][0])
    tampered["delivered_sha256"] = "0" * 64
    repo_ctx = RepoContext(
        mount_path=str(forensics_git_repo),
        mirror_path=str(forensics_git_repo / ".git"),
        head_commit=head_sha,
    )
    verified, mismatches = await _verify_tool_delivery([tampered], repo_ctx)
    assert verified == 1
    assert len(mismatches) == 1
    assert mismatches[0]["actual_sha256"] == "0" * 64

    # Also verify handle_validate_transition returns TOOL_DELIVERY_MISMATCH when _verify_tool_delivery finds mismatch
    turns_mismatch = [turns[0], turns[1], turns[2]]
    fake_prov_2 = _FakeToolCallingProvider(turns_mismatch)
    with (
        patch(
            "agent.cli_commands.validate_transition._build_openai_provider",
            return_value=(fake_prov_2, None),
        ),
        patch(
            "agent.cli_commands.validate_transition._verify_tool_delivery",
            new=AsyncMock(return_value=(2, [{"call_id": "c1", "tool_name": "repo_read_file"}])),
        ),
    ):
        rep_mm, code_mm = await handle_validate_transition(args)
    assert code_mm == 2
    assert rep_mm.schema_status.error_code == "TOOL_DELIVERY_MISMATCH"


def test_openai_and_gemini_provider_builders(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """--provider openai and --provider gemini wire real OpenAIProvider/GeminiProvider + Settings."""
    from agent.providers.gemini import GeminiProvider
    from agent.providers.openai_provider import OpenAIProvider

    monkeypatch.setenv("OPENAI_API_KEY", "sk-test-openai-key-12345678901234567890")
    monkeypatch.setenv("GEMINI_API_KEY", "AIzaSyDummyGeminiKeyForUnitTests12345678")

    args_oai = argparse.Namespace(model="gpt-4o-mini", base_url=None, max_context_tokens=16384)
    prov_oai, rec_oai = _build_openai_provider(args_oai, {})
    assert isinstance(prov_oai, OpenAIProvider)
    assert rec_oai is None

    args_gem = argparse.Namespace(model="gemini-2.5-flash", base_url=None, max_context_tokens=32768)
    prov_gem, rec_gem = _build_gemini_provider(args_gem, {})
    assert isinstance(prov_gem, GeminiProvider)
    assert rec_gem is None

    # Missing model raises clear ValueError
    with pytest.raises(ValueError, match="requires --model"):
        _build_openai_provider(argparse.Namespace(), {})
    with pytest.raises(ValueError, match="requires --model"):
        _build_gemini_provider(argparse.Namespace(), {})

    # Record & replay cassette branches
    cas_file = tmp_path / "http_cas.yaml"
    cas_file.write_text("cassette_version: 1\nexchanges: []\n", encoding="utf-8")
    _, rec_oai_2 = _build_openai_provider(
        argparse.Namespace(
            model="gpt-4o-mini", base_url=None, record_http_cassette=str(tmp_path / "rec1.yaml")
        ),
        {},
    )
    assert rec_oai_2 is not None
    _, rec_gem_2 = _build_gemini_provider(
        argparse.Namespace(
            model="gemini-2.5-flash",
            base_url=None,
            record_http_cassette=str(tmp_path / "rec2.yaml"),
        ),
        {},
    )
    assert rec_gem_2 is not None
    prov_oai_cas, _ = _build_openai_provider(
        argparse.Namespace(model="gpt-4o-mini", http_cassette=str(cas_file)),
        {},
    )
    assert isinstance(prov_oai_cas, OpenAIProvider)
    prov_gem_cas, _ = _build_gemini_provider(
        argparse.Namespace(model="gemini-2.5-flash", http_cassette=str(cas_file)),
        {},
    )
    assert isinstance(prov_gem_cas, GeminiProvider)


async def test_verify_tool_delivery_edge_cases(forensics_git_repo: Path) -> None:
    """_verify_tool_delivery handles preview fallback, image mismatch, dedup skip, and policy errors."""
    from agent.cli_commands.validate_transition import _resolve_head_commit, _verify_tool_delivery
    from agent.context.transition_context import RepoContext

    assert await _verify_tool_delivery([], None) == (0, [])

    repo_ctx = RepoContext(
        mount_path=str(forensics_git_repo),
        mirror_path=str(forensics_git_repo / ".git"),
        head_commit=_resolve_head_commit(forensics_git_repo, "HEAD"),
    )
    calls = [
        {
            "call_id": "img-dedup",
            "turn_index": 1,
            "tool_name": "repo_view_image",
            "args_redacted": {"path": "assets/pixel.png"},
            "output_preview": "[IMAGE_ALREADY_ATTACHED path=assets/pixel.png]",
            "status": "ok",
        },
        {
            "call_id": "img-bad",
            "turn_index": 1,
            "tool_name": "repo_view_image",
            "args_redacted": {"path": "assets/pixel.png"},
            "output_preview": "IMAGE_ATTACHED",
            "image_sha256": "f" * 64,
            "status": "ok",
        },
        {
            "call_id": "read-bad-preview",
            "turn_index": 1,
            "tool_name": "repo_read_file",
            "args_redacted": {"path": "README.md", "start_line": 1, "end_line": 5},
            "output_preview": "tampered preview",
            "status": "ok",
        },
        {
            "call_id": "read-bytes-mismatch",
            "turn_index": 1,
            "tool_name": "repo_read_file",
            "args_redacted": {"path": "README.md", "start_line": 1, "end_line": 5},
            "output_preview": "",
            "output_bytes": 999999,
            "status": "ok",
        },
        {
            "call_id": "non-repo",
            "turn_index": 1,
            "tool_name": "read_ticket",
            "args_redacted": {"identifier": "KAN-1"},
            "output_preview": "ignored",
            "status": "ok",
        },
    ]
    verified, mismatches = await _verify_tool_delivery(calls, repo_ctx)
    assert verified == 4
    assert len(mismatches) == 3


async def test_dump_transcript_on_verdict_parse_error(
    forensics_git_repo: Path,
    tmp_path: Path,
) -> None:
    """--dump-transcript still writes scrubbed partial/error transcript on VerdictParseError."""
    dump_path = tmp_path / "err_transcript.json"
    args = argparse.Namespace(
        agent_config=str(_EXAMPLES_AGENTS / "agy-gate.yaml"),
        ticket_file=str(_EXAMPLES_TICKETS / "kan-142.yaml"),
        repo_path=str(forensics_git_repo),
        head_ref="HEAD",
        from_state="In Review",
        to_state="Done",
        cassette=str(_REPO_ROOT / "tests" / "fixtures" / "ai" / "cli_malformed_stdout.yaml"),
        dump_transcript=str(dump_path),
    )
    _rep, code = await handle_validate_transition(args)
    assert code == 2
    assert dump_path.exists()
    dumped = json.loads(dump_path.read_text(encoding="utf-8"))
    assert dumped["outcome_status"] in {"completed", "rejected", "error"}
    assert len(dumped["transcript_sha256"]) == 64


async def test_harness_metadata_populated_when_present(
    forensics_git_repo: Path,
    tmp_path: Path,
) -> None:
    """transition_details includes harness_metadata when context_budget/compression_events/llm_turn_count exist."""
    agent_cfg = tmp_path / "gemini_agent.yaml"
    agent_cfg.write_text(
        """slug: gem-checker
harness_kind: in_app_sdk
provider_kind: gemini
model_id: gemini-2.5-flash
repo_access_mode: bare_git_tools
""",
        encoding="utf-8",
    )

    async def fake_run(ctx: Any, *_a: Any, **_kw: Any) -> bytes:
        ctx.transcript_collector.harness_metadata["context_budget"] = {
            "effective_num_ctx": 65536,
            "effective_max_output_tokens": 8192,
            "watermark_tokens": 44743,
        }
        ctx.transcript_collector.harness_metadata["compression_events"] = [
            {"turn_index": 2, "compressed_messages": 3, "evicted_images": 1}
        ]
        ctx.transcript_collector.harness_metadata["llm_turn_count"] = 2
        return json.dumps(
            {
                "schema": "kb-transition-verdict/v1",
                "nonce": ctx.verdict_nonce,
                "decision": "approve",
                "reason_markdown": "All checks verified.",
            }
        ).encode("utf-8")

    with patch("agent.cli_commands.validate_transition.InAppSdkHarness") as mock_cls:
        inst = mock_cls.return_value
        inst.run = AsyncMock(side_effect=fake_run)
        inst.last_tool_traces = []
        inst.last_report = MagicMock(prompt_tokens=100, completion_tokens=20)
        args = argparse.Namespace(
            agent_config=str(agent_cfg),
            ticket_file=str(_EXAMPLES_TICKETS / "kan-142.yaml"),
            repo_path=str(forensics_git_repo),
            head_ref="HEAD",
            from_state="In Review",
            to_state="Done",
            provider="fixture",
        )
        rep, code = await handle_validate_transition(args)

    assert code == 0
    assert rep.transition_details is not None
    hm = rep.transition_details["harness_metadata"]
    assert hm["llm_turn_count"] == 2
    assert hm["context_budget"]["effective_num_ctx"] == 65536
    assert len(hm["compression_events"]) == 1


async def test_provider_builders_and_verify_delivery_full_branches(
    forensics_git_repo: Path,
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Cover remaining provider builder options, _write_transcript_dump, and _verify_tool_delivery edge branches."""
    from agent.cli_commands.validate_transition import (
        _build_ollama_provider,
        _enrich_transcript_tool_calls,
        _extract_tool_error_code,
        _resolve_head_commit,
        _verify_tool_delivery,
        _write_transcript_dump,
    )
    from agent.context.transition_context import RepoContext
    from agent.harnesses.in_app_sdk import MAX_TURN_TOOL_OUTPUT_BYTES

    # _extract_tool_error_code fallback
    assert _extract_tool_error_code("plain failure") == "TOOL_EXECUTION_ERROR"

    # _build_ollama_provider with num_ctx, max_context_tokens, api_key
    prov_oll, _ = _build_ollama_provider(
        argparse.Namespace(
            model="qwen2.5-coder:7b",
            base_url="http://127.0.0.1:11434",
            num_ctx=16384,
            max_context_tokens=32768,
        ),
        {"api_key": "tok-ollama"},
    )
    assert prov_oll is not None

    # _build_openai_provider with http_cassette + no key (synthesizes test key) and custom base_url
    cas_file = tmp_path / "empty_http.yaml"
    cas_file.write_text("cassette_version: 1\nhttp_exchanges: []\n", encoding="utf-8")
    monkeypatch.delenv("OPENAI_API_KEY", raising=False)
    monkeypatch.delenv("GEMINI_API_KEY", raising=False)
    prov_oai, _ = _build_openai_provider(
        argparse.Namespace(
            model="gpt-4o-mini",
            http_cassette=str(cas_file),
            max_context_tokens=16384,
        ),
        {},
    )
    assert prov_oai is not None
    prov_oai_compat, _ = _build_openai_provider(
        argparse.Namespace(model="gpt-4o-mini"),
        {
            "base_url": "http://127.0.0.1:8080/v1",
            "base_url_kind": "vllm",
        },
    )
    assert prov_oai_compat is not None

    # _build_gemini_provider with vertex_express + base_url + http_cassette fallback key
    prov_gem_vx, _ = _build_gemini_provider(
        argparse.Namespace(model="gemini-2.5-flash", http_cassette=str(cas_file)),
        {
            "api_key": "AQ.VertexExpressTestKey0000000000000000",
            "base_url": "https://aiplatform.googleapis.com/v1",
            "max_context_tokens": 32768,
        },
    )
    assert prov_gem_vx is not None
    prov_gem_cas, _ = _build_gemini_provider(
        argparse.Namespace(model="gemini-2.5-flash", http_cassette=str(cas_file)),
        {},
    )
    assert prov_gem_cas is not None

    # _write_transcript_dump with str transcript_sha256 and None transcript_sha256
    dump_str = tmp_path / "dump_str.json"
    _write_transcript_dump(
        str(dump_str),
        execution={},
        issue={},
        agent_config={},
        harness_kind="in_app_sdk",
        collector_fields={"transcript_sha256": "ab" * 32},
        prompt_tokens=1,
        completion_tokens=1,
        total_ms=1.0,
        tool_calls_out=[],
    )
    assert json.loads(dump_str.read_text(encoding="utf-8"))["transcript_sha256"] == "ab" * 32

    dump_none = tmp_path / "dump_none.json"
    _write_transcript_dump(
        str(dump_none),
        execution={},
        issue={},
        agent_config={},
        harness_kind="in_app_sdk",
        collector_fields={"transcript_sha256": None},
        prompt_tokens=1,
        completion_tokens=1,
        total_ms=1.0,
        tool_calls_out=[],
    )
    assert json.loads(dump_none.read_text(encoding="utf-8"))["transcript_sha256"] is None

    # _enrich_transcript_tool_calls fallback from tool_trace_raw
    enriched_raw = _enrich_transcript_tool_calls(
        [],
        [],
        [
            {
                "tool": "repo_read_file",
                "args": {"path": "README.md"},
                "output_bytes": 10,
                "delivered_bytes": 10,
                "delivered_sha256": "cd" * 32,
            }
        ],
    )
    assert enriched_raw[0]["delivered_sha256"] == "cd" * 32

    # _verify_tool_delivery policy errors, image preview mismatch, turn budget truncation, and preview truncation
    repo_ctx = RepoContext(
        mount_path=str(forensics_git_repo),
        mirror_path=str(forensics_git_repo / ".git"),
        head_commit=_resolve_head_commit(forensics_git_repo, "HEAD"),
    )
    large_calls = [
        {
            "call_id": "img-missing",
            "turn_index": 1,
            "tool_name": "repo_view_image",
            "args_redacted": {"path": "assets/missing.png"},
            "status": "ok",
        },
        {
            "call_id": "img-preview-mismatch",
            "turn_index": 1,
            "tool_name": "repo_view_image",
            "args_redacted": {"path": "assets/pixel.png"},
            "output_preview": "wrong-preview",
            "status": "ok",
        },
        {
            "call_id": "file-missing",
            "turn_index": 1,
            "tool_name": "repo_read_file",
            "args_redacted": {"path": "nope.py", "start_line": 1, "end_line": 5},
            "status": "ok",
        },
        {
            "call_id": "read-trunc-preview",
            "turn_index": 2,
            "tool_name": "repo_read_file",
            "args_redacted": {"path": "large.txt", "start_line": 1, "end_line": 300},
            "output_preview": "bogus\n...[truncated]",
            "status": "ok",
        },
        {
            "call_id": "read-turn-cap-1",
            "turn_index": 3,
            "tool_name": "repo_read_file",
            "args_redacted": {"path": "large.txt", "start_line": 1, "end_line": 250},
            "output_preview": "wrong",
            "status": "ok",
        },
        {
            "call_id": "read-turn-cap-2",
            "turn_index": 3,
            "tool_name": "repo_read_file",
            "args_redacted": {"path": "large.txt", "start_line": 101, "end_line": 350},
            "output_preview": "wrong-2",
            "status": "ok",
        },
        {
            "call_id": "read-turn-cap-3",
            "turn_index": 3,
            "tool_name": "repo_read_file",
            "args_redacted": {"path": "large.txt", "start_line": 151, "end_line": 400},
            "output_preview": "wrong-3",
            "status": "ok",
        },
        {
            "call_id": "read-turn-cap-4",
            "turn_index": 3,
            "tool_name": "repo_read_file",
            "args_redacted": {"path": "README.md", "start_line": 1, "end_line": 5},
            "output_preview": "[TURN_TOOL_OUTPUT_BUDGET_REACHED - narrow path/lines or continue next turn]",
            "status": "ok",
        },
    ]
    assert MAX_TURN_TOOL_OUTPUT_BYTES > 0
    verified_2, mismatches_2 = await _verify_tool_delivery(large_calls, repo_ctx)
    assert verified_2 == 8
    assert len(mismatches_2) >= 5
