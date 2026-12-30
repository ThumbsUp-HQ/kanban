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


@pytest.fixture(autouse=True)
def _allow_tmp_git_mirrors(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    """Permit tmp_path bare git mirrors under STOR-03 containment in tests (KAN-958)."""
    monkeypatch.setenv("KB_GIT_MIRRORS_DIR", str(tmp_path))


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
    # File exceeding MAX_TOOL_OUTPUT_BYTES (65536) for truncation verification
    big_lines = [f"line {i:04d} " + ("x" * 200) for i in range(800)]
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
            "args_redacted": {"path": "large.txt", "start_line": 151, "end_line": 500},
            "output_preview": "wrong-3",
            "status": "ok",
        },
        {
            "call_id": "read-turn-cap-3b",
            "turn_index": 3,
            "tool_name": "repo_read_file",
            "args_redacted": {"path": "large.txt", "start_line": 201, "end_line": 600},
            "output_preview": "wrong-3b",
            "status": "ok",
        },
        {
            "call_id": "read-turn-cap-3c",
            "turn_index": 3,
            "tool_name": "repo_read_file",
            "args_redacted": {"path": "large.txt", "start_line": 251, "end_line": 650},
            "output_preview": "wrong-3c",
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
    assert verified_2 == 10
    assert len(mismatches_2) >= 5


def _init_custom_repo(repo_dir: Path, files: dict[str, bytes | str]) -> Path:
    """Create a temporary committed Git repository containing the given files."""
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
    for relpath, content in files.items():
        target = repo_dir / relpath
        target.parent.mkdir(parents=True, exist_ok=True)
        if isinstance(content, bytes):
            target.write_bytes(content)
        else:
            target.write_text(content, encoding="utf-8")
    subprocess.run(["git", "add", "."], cwd=repo_dir, check=True, capture_output=True)
    subprocess.run(
        ["git", "commit", "-m", "Initial commit"],
        cwd=repo_dir,
        check=True,
        capture_output=True,
    )
    return repo_dir


def _chat_turn(
    content: str,
    *,
    tool_calls: tuple[ChatToolCall, ...] = (),
    done_reason: str = "stop",
    prompt_tokens: int = 50,
    completion_tokens: int = 20,
) -> ChatTurnResponse:
    """Construct a ChatTurnResponse with default latency and token metrics."""
    return ChatTurnResponse(
        message=ChatMessage(role="assistant", content=content, tool_calls=tool_calls),
        raw_content=content,
        done_reason=done_reason,
        ttft_ms=5.0,
        total_latency_ms=10.0,
        prompt_tokens=prompt_tokens,
        completion_tokens=completion_tokens,
    )


def _valid_rc_report_md() -> str:
    """Return a canonical Reality-Checker report satisfying validate_reality_checker_report."""
    return (
        "# Integration Agent Reality-Based Report\n\n"
        "## Reality Check Validation\n"
        "- Inspected committed artifacts.\n\n"
        "## Complete System Evidence\n"
        "- Evidence verified at HEAD.\n\n"
        "## Integration Testing Results\n"
        "- All unit and CLI tests passed.\n\n"
        "## Comprehensive Issue Assessment\n"
        "- Zero gaps found.\n\n"
        "## Realistic Quality Certification\n"
        "- Grade: A\n\n"
        "## Deployment Readiness Assessment\n"
        "- Status: READY\n"
    )


async def test_comments_and_verification_proof_preloop_pass_and_reject(
    tmp_path: Path,
) -> None:
    """Comments + verification_proof wire into build_transition_context and pre-loop _verify_repo_proof."""
    repo_dir = _init_custom_repo(
        tmp_path / "proof_repo",
        {
            "README.md": "# Proof Repo\n",
            "docs/qa/KAN-628/reality-checker-report.md": _valid_rc_report_md(),
            "docs/qa/KAN-628/evidence.txt": "All 97 tests passed.\n",
        },
    )
    agent_cfg = tmp_path / "sdk_agent.yaml"
    agent_cfg.write_text(
        """slug: forensics-checker
harness_kind: in_app_sdk
provider: openai
model_id: gpt-4o-mini
repo_access_mode: bare_git_tools
allowed_mutable_fields: [labels, priority]
timeout_ms: 60000
""",
        encoding="utf-8",
    )

    class _FailIfCalledProvider(_FakeToolCallingProvider):
        async def chat_turn(self, request: ChatTurnRequest) -> ChatTurnResponse:
            msg = "LLM must not be invoked when pre-loop proof verification rejects"
            raise AssertionError(msg)

    # 1. Missing artifact in verification_proof -> pre-loop rejects on * -> Done without LLM call
    ticket_reject = tmp_path / "ticket_reject.yaml"
    ticket_reject.write_text(
        """id: KAN-628
title: Pre-loop proof reject test
priority: High
labels: [qa]
description_markdown: Verify pre-loop proof enforcement.
comments:
  - author: "@builder"
    provenance_tier: trusted_member
    body: "Pre-loop comment body visible in context."
  - "String comment entry"
verification_proof:
  qa_dir: docs/qa/KAN-628
  artifacts:
    - docs/qa/KAN-628/missing-artifact.txt
  ci_run_url: https://ci.example.com/runs/100
  reality_checker:
    verdict: READY
    grade: A
    report_path: docs/qa/KAN-628/reality-checker-report.md
""",
        encoding="utf-8",
    )
    args_reject = argparse.Namespace(
        agent_config=str(agent_cfg),
        ticket_file=str(ticket_reject),
        repo_path=str(repo_dir),
        head_ref="HEAD",
        from_state="In Review",
        to_state="Done",
        provider="openai",
        print_stdin_context=True,
        report="json",
    )
    with patch(
        "agent.cli_commands.validate_transition._build_openai_provider",
        return_value=(_FailIfCalledProvider([]), None),
    ):
        rep_rej, code_rej = await handle_validate_transition(args_reject)

    assert code_rej == 0, rep_rej.schema_status.detail
    jsonschema.validate(rep_rej.model_dump(mode="json"), _REPORT_SCHEMA)
    assert "comments:" in rep_rej.rendered_context
    assert "Pre-loop comment body visible in context." in rep_rej.rendered_context
    assert "String comment entry" in rep_rej.rendered_context
    assert rep_rej.transition_details is not None
    assert rep_rej.transition_details["verdict"]["decision"] == "reject"
    assert rep_rej.transition_details["verdict"]["grade"] == "F"
    assert (
        "docs/qa/KAN-628/missing-artifact.txt"
        in rep_rej.transition_details["verdict"]["cited_files"]
    )
    assert rep_rej.tool_trace[0].tool == "pre_loop_proof_verify"

    # 2. Valid committed verification_proof -> pre-loop passes and LLM approves (with empty cited_files)
    ticket_pass = tmp_path / "ticket_pass.yaml"
    ticket_pass.write_text(
        """id: KAN-628
title: Pre-loop proof pass test
priority: High
description_markdown: Valid proof packet.
comments:
  - author: "@builder"
    body: "Committed proof ready."
verification_proof:
  qa_dir: docs/qa/KAN-628
  artifacts:
    - docs/qa/KAN-628/evidence.txt
  ci_run_url: https://ci.example.com/runs/101
  reality_checker:
    verdict: READY
    grade: A
    report_path: docs/qa/KAN-628/reality-checker-report.md
""",
        encoding="utf-8",
    )
    pre_final_turn = _chat_turn("Pre-loop verified; ready for final verdict.")
    approve_turn = _chat_turn(
        json.dumps(
            {
                "schema": "kb-transition-verdict/v1",
                "decision": "approve",
                "grade": "A",
                "reason_markdown": "All committed proof artifacts verified.",
            }
        ),
        prompt_tokens=80,
        completion_tokens=25,
    )
    args_pass = argparse.Namespace(
        agent_config=str(agent_cfg),
        ticket_file=str(ticket_pass),
        repo_path=str(repo_dir),
        head_ref="HEAD",
        from_state="In Review",
        to_state="Done",
        provider="openai",
        report="json",
    )
    with patch(
        "agent.cli_commands.validate_transition._build_openai_provider",
        return_value=(_FakeToolCallingProvider([pre_final_turn, approve_turn]), None),
    ):
        rep_pass, code_pass = await handle_validate_transition(args_pass)

    assert code_pass == 0, rep_pass.schema_status.detail
    dumped_pass = rep_pass.model_dump(mode="json")
    jsonschema.validate(dumped_pass, _REPORT_SCHEMA)
    assert dumped_pass["transition_details"]["verdict"]["decision"] == "approve"
    assert dumped_pass["transition_details"]["verdict"]["cited_files"] == []

    # 3. Non-Done transition does not trigger pre-loop Done proof rejection
    args_non_done = argparse.Namespace(
        agent_config=str(agent_cfg),
        ticket_file=str(ticket_reject),
        repo_path=str(repo_dir),
        head_ref="HEAD",
        from_state="In Progress",
        to_state="In Review",
        provider="openai",
        report="json",
    )
    with patch(
        "agent.cli_commands.validate_transition._build_openai_provider",
        return_value=(_FakeToolCallingProvider([pre_final_turn, approve_turn]), None),
    ):
        rep_nd, code_nd = await handle_validate_transition(args_non_done)
    assert code_nd == 0
    assert rep_nd.transition_details is not None
    assert rep_nd.transition_details["verdict"]["decision"] == "approve"


def test_unconditional_cited_files_schema_enforcement() -> None:
    """Report JSON schema allows empty cited_files=[] and rejects omitted cited_files."""
    base_report: dict[str, Any] = {
        "schema_version": "kb-validate-transition-report/v1",
        "command": "validate-transition",
        "rendered_context": "# Summary",
        "tool_trace": [],
        "metrics": {
            "total_latency_ms": 1.0,
            "prompt_tokens": 10,
            "completion_tokens": 5,
            "route_trace": [],
        },
        "schema_status": {"valid": True, "status": "passed"},
        "transition_details": {
            "harness": "in_app_sdk",
            "verdict": {
                "decision": "approve",
                "reason_markdown": "ok",
                "verdict_sha256": "a" * 64,
                "forged_candidates": 0,
                "field_updates": {},
                "add_labels": [],
                "cited_files": [],
            },
        },
    }
    jsonschema.validate(base_report, _REPORT_SCHEMA)
    del base_report["transition_details"]["verdict"]["cited_files"]
    with pytest.raises(jsonschema.ValidationError):
        jsonschema.validate(base_report, _REPORT_SCHEMA)


async def test_bom_and_zwj_parity_direct_tool_and_verify_delivery(
    tmp_path: Path,
) -> None:
    """UTF-8 BOM and ZWJ stripping matches between --direct-tool and InAppSdkHarness."""
    repo_dir = _init_custom_repo(
        tmp_path / "bom_repo",
        {
            "bom_zwj.txt": "\ufeff# BOM Header\nHello\u200dWorld\u200b!\n",
        },
    )
    rep_dt_obj, code_dt = await handle_validate_transition(
        argparse.Namespace(
            direct_tool="repo_read_file",
            tool_args='{"path":"bom_zwj.txt","start_line":1,"end_line":10}',
            repo_path=str(repo_dir),
            report="json",
        )
    )
    assert code_dt == 0
    rep_dt = rep_dt_obj.model_dump(mode="json")
    jsonschema.validate(rep_dt, _REPORT_SCHEMA)
    td_dt = rep_dt["transition_details"]
    assert "\ufeff" not in td_dt["delivered_output"]
    assert "\u200d" not in td_dt["delivered_output"]
    assert "\u200b" not in td_dt["delivered_output"]
    assert td_dt["truncated"] is False
    assert td_dt["delivered_bytes"] == len(td_dt["delivered_output"].encode("utf-8"))
    assert (
        td_dt["delivered_sha256"]
        == hashlib.sha256(td_dt["delivered_output"].encode("utf-8")).hexdigest()
    )

    agent_cfg = tmp_path / "sdk_agent.yaml"
    agent_cfg.write_text(
        """slug: bom-checker
harness_kind: in_app_sdk
provider: openai
model_id: gpt-4o-mini
repo_access_mode: bare_git_tools
""",
        encoding="utf-8",
    )
    turns = [
        _chat_turn(
            "",
            tool_calls=(
                ChatToolCall(
                    id="bom-1",
                    name="repo_read_file",
                    arguments={"path": "bom_zwj.txt", "start_line": 1, "end_line": 10},
                ),
            ),
            done_reason="tool_calls",
        ),
        _chat_turn("Done."),
        _chat_turn(
            json.dumps(
                {
                    "schema": "kb-transition-verdict/v1",
                    "decision": "approve",
                    "grade": "A",
                    "cited_files": ["bom_zwj.txt"],
                    "reason_markdown": "Checked BOM file.",
                }
            ),
        ),
    ]
    args = argparse.Namespace(
        agent_config=str(agent_cfg),
        ticket_file=str(_EXAMPLES_TICKETS / "kan-142.yaml"),
        repo_path=str(repo_dir),
        head_ref="HEAD",
        from_state="In Review",
        to_state="Done",
        provider="openai",
        verify_tool_delivery=True,
        report="json",
    )
    with patch(
        "agent.cli_commands.validate_transition._build_openai_provider",
        return_value=(_FakeToolCallingProvider(turns), None),
    ):
        rep_sdk, code_sdk = await handle_validate_transition(args)

    assert code_sdk == 0, rep_sdk.schema_status.detail
    assert rep_sdk.transition_details is not None
    assert rep_sdk.transition_details["delivery_verification"] == {
        "verified_calls": 1,
        "mismatches": [],
    }
    assert isinstance(rep_sdk.tool_trace[0].result, dict)
    assert rep_sdk.tool_trace[0].result["delivered_sha256"] == td_dt["delivered_sha256"]


async def test_mixed_image_and_read_file_64kib_turn_cap_and_image_budgets(
    tmp_path: Path,
) -> None:
    """_verify_tool_delivery tracks repo_view_image text bytes against 64 KiB turn cap and image caps."""
    from agent.cli_commands.validate_transition import _resolve_head_commit, _verify_tool_delivery
    from agent.context.transition_context import RepoContext

    png_bytes = _make_1x1_png()
    # Two slices of ~32,720 bytes each leave ~96 bytes (< len(IMAGE_ATTACHED ...)) in turn 1
    part_lines = [f"L{i:04d} " + ("a" * 120) for i in range(600)]
    repo_dir = _init_custom_repo(
        tmp_path / "turn_cap_repo",
        {
            "big.txt": "\n".join(part_lines) + "\n",
            "assets/a.png": png_bytes,
            "assets/b.png": png_bytes,
            "assets/c.png": png_bytes,
            "assets/d.png": png_bytes,
            "assets/e.png": png_bytes,
        },
    )
    agent_cfg = tmp_path / "sdk_agent.yaml"
    agent_cfg.write_text(
        """slug: cap-checker
harness_kind: in_app_sdk
provider: openai
model_id: gpt-4o-mini
repo_access_mode: bare_git_tools
""",
        encoding="utf-8",
    )
    dump_path = tmp_path / "cap_transcript.json"
    turns = [
        _chat_turn(
            "",
            tool_calls=(
                ChatToolCall(
                    id="t1-read-1",
                    name="repo_read_file",
                    arguments={"path": "big.txt", "start_line": 1, "end_line": 240},
                ),
                ChatToolCall(
                    id="t1-read-2",
                    name="repo_read_file",
                    arguments={"path": "big.txt", "start_line": 241, "end_line": 480},
                ),
                ChatToolCall(
                    id="t1-img-cap",
                    name="repo_view_image",
                    arguments={"path": "assets/a.png"},
                ),
                ChatToolCall(
                    id="t1-read-exhaust",
                    name="repo_read_file",
                    arguments={"path": "big.txt", "start_line": 481, "end_line": 500},
                ),
            ),
            done_reason="tool_calls",
        ),
        _chat_turn(
            "",
            tool_calls=(
                ChatToolCall(
                    id="t2-img-dup",
                    name="repo_view_image",
                    arguments={"path": "assets/a.png"},
                ),
                ChatToolCall(
                    id="t2-img-b",
                    name="repo_view_image",
                    arguments={"path": "assets/b.png"},
                ),
                ChatToolCall(
                    id="t2-img-c",
                    name="repo_view_image",
                    arguments={"path": "assets/c.png"},
                ),
                ChatToolCall(
                    id="t2-img-d",
                    name="repo_view_image",
                    arguments={"path": "assets/d.png"},
                ),
                ChatToolCall(
                    id="t2-img-e-over-turn-cap",
                    name="repo_view_image",
                    arguments={"path": "assets/e.png"},
                ),
                ChatToolCall(
                    id="t2-img-f-over-turn-cap-2",
                    name="repo_view_image",
                    arguments={"path": "assets/e.png"},
                ),
            ),
            done_reason="tool_calls",
        ),
        _chat_turn("Done."),
        _chat_turn(
            json.dumps(
                {
                    "schema": "kb-transition-verdict/v1",
                    "decision": "approve",
                    "grade": "A",
                    "cited_files": ["big.txt", "assets/a.png"],
                    "reason_markdown": "Verified turn cap and image caps.",
                }
            ),
        ),
    ]
    args = argparse.Namespace(
        agent_config=str(agent_cfg),
        ticket_file=str(_EXAMPLES_TICKETS / "kan-142.yaml"),
        repo_path=str(repo_dir),
        head_ref="HEAD",
        from_state="In Review",
        to_state="Done",
        provider="openai",
        dump_transcript=str(dump_path),
        verify_tool_delivery=True,
        report="json",
    )
    with patch(
        "agent.cli_commands.validate_transition._build_openai_provider",
        return_value=(_FakeToolCallingProvider(turns), None),
    ):
        rep, code = await handle_validate_transition(args)

    assert code == 0, rep.schema_status.detail
    assert rep.transition_details is not None
    assert rep.transition_details["delivery_verification"] == {
        "verified_calls": 10,
        "mismatches": [],
    }

    # Verify independent detection when IMAGE_ATTACHED delivered_sha256 is tampered (with valid image_sha256)
    dumped = json.loads(dump_path.read_text(encoding="utf-8"))
    repo_ctx = RepoContext(
        mount_path=str(repo_dir),
        mirror_path=str(repo_dir / ".git"),
        head_commit=_resolve_head_commit(repo_dir, "HEAD"),
    )
    img_call = dict(dumped["tool_calls"][5])  # assets/b.png (attached)
    img_call["delivered_sha256"] = "1" * 64
    v_txt, mm_txt = await _verify_tool_delivery([img_call], repo_ctx)
    assert v_txt == 1
    assert len(mm_txt) == 1
    assert mm_txt[0]["actual_sha256"] == "1" * 64

    # Both image_sha256 and delivered_sha256 tampered -> 1 combined mismatch dict
    img_call_both = dict(img_call)
    img_call_both["image_sha256"] = "2" * 64
    v_both, mm_both = await _verify_tool_delivery([img_call_both], repo_ctx)
    assert v_both == 1
    assert len(mm_both) == 1
    assert mm_both[0]["actual_sha256"] == "2" * 64
    assert mm_both[0]["text_actual_sha256"] == "1" * 64


async def test_ephemeral_token_and_verdict_nonce_scrubbing_parity(
    tmp_path: Path,
) -> None:
    """_verify_tool_delivery receives ephemeral_token + verdict_nonce + delimiter before zeroization."""
    from agent.cli_commands.validate_transition import _resolve_head_commit, _verify_tool_delivery
    from agent.context.transition_context import RepoContext

    repo_dir = _init_custom_repo(
        tmp_path / "secret_repo",
        {
            "leak.txt": (
                "ephemeral=kb_agt_eph_sample_token_for_cli_demo\n"
                "nonce=custom_verdict_nonce_998877\n"
                "delim=<<<CUSTOM_DELIM_ABC>>>\n"
            ),
        },
    )
    agent_cfg = tmp_path / "sdk_agent.yaml"
    agent_cfg.write_text(
        """slug: scrub-checker
harness_kind: in_app_sdk
provider: openai
model_id: gpt-4o-mini
repo_access_mode: bare_git_tools
""",
        encoding="utf-8",
    )
    dump_path = tmp_path / "scrub_transcript.json"
    turns = [
        _chat_turn(
            "",
            tool_calls=(
                ChatToolCall(
                    id="leak-1",
                    name="repo_read_file",
                    arguments={"path": "leak.txt", "start_line": 1, "end_line": 10},
                ),
            ),
            done_reason="tool_calls",
        ),
        _chat_turn("Done."),
        _chat_turn(
            json.dumps(
                {
                    "schema": "kb-transition-verdict/v1",
                    "decision": "approve",
                    "grade": "A",
                    "cited_files": ["leak.txt"],
                    "reason_markdown": "Verified secret scrubbing.",
                }
            ),
        ),
    ]
    args = argparse.Namespace(
        agent_config=str(agent_cfg),
        ticket_file=str(_EXAMPLES_TICKETS / "kan-142.yaml"),
        repo_path=str(repo_dir),
        head_ref="HEAD",
        from_state="In Review",
        to_state="Done",
        provider="openai",
        dump_transcript=str(dump_path),
        verify_tool_delivery=True,
        report="json",
    )
    with patch(
        "agent.cli_commands.validate_transition._build_openai_provider",
        return_value=(_FakeToolCallingProvider(turns), None),
    ):
        rep, code = await handle_validate_transition(args)

    assert code == 0, rep.schema_status.detail
    assert rep.transition_details is not None
    assert rep.transition_details["delivery_verification"] == {
        "verified_calls": 1,
        "mismatches": [],
    }
    dumped_raw = dump_path.read_text(encoding="utf-8")
    assert "kb_agt_eph_sample_token_for_cli_demo" not in dumped_raw
    assert "[REDACTED:TRANSCRIPT_SECRET]" in dumped_raw

    # Direct _verify_tool_delivery parity with verdict_nonce + delimiter replacement
    from agent.harnesses.in_app_sdk import InAppSdkHarness
    from agent.tools.repo_tools import BareGitRepoToolkit
    from kanban.security.scrubber import scrub_transcript_text

    head_sha = _resolve_head_commit(repo_dir, "HEAD")
    repo_ctx = RepoContext(
        mount_path=str(repo_dir),
        mirror_path=str(repo_dir / ".git"),
        head_commit=head_sha,
    )
    tk = BareGitRepoToolkit(mirror_path=repo_dir / ".git", head_commit=head_sha)
    raw_slice = await tk.repo_read_file(path="leak.txt", start_line=1, end_line=10)
    custom_delim = "<<<CUSTOM_DELIM_ABC>>>"
    custom_nonce = "custom_verdict_nonce_998877"
    custom_eph = "kb_agt_eph_sample_token_for_cli_demo"
    expected_inner = raw_slice.replace(custom_delim, "[DELIMITER_REDACTED]")
    expected_scrubbed = scrub_transcript_text(
        expected_inner, extra_secrets=(custom_eph, custom_nonce)
    )
    expected_sha = hashlib.sha256(expected_scrubbed.encode("utf-8")).hexdigest()
    assert InAppSdkHarness is not None
    v_cnt, mm_cnt = await _verify_tool_delivery(
        [
            {
                "call_id": "nonce-delim-1",
                "turn_index": 1,
                "tool_name": "repo_read_file",
                "args_redacted": {"path": "leak.txt", "start_line": 1, "end_line": 10},
                "delivered_sha256": expected_sha,
                "output_preview": expected_scrubbed,
                "status": "ok",
            }
        ],
        repo_ctx,
        extra_secrets=(custom_eph, custom_nonce),
        delimiter=custom_delim,
    )
    assert v_cnt == 1
    assert mm_cnt == []


async def test_repo_tool_policy_error_and_synthetic_calls_delivery_parity(
    forensics_git_repo: Path,
    tmp_path: Path,
) -> None:
    """_verify_tool_delivery verifies TOOL_ERROR calls and synthetic short-circuit/budget entries."""
    from agent.cli_commands.validate_transition import _resolve_head_commit, _verify_tool_delivery
    from agent.context.transition_context import RepoContext

    agent_cfg = tmp_path / "sdk_agent.yaml"
    agent_cfg.write_text(
        """slug: err-checker
harness_kind: in_app_sdk
provider: openai
model_id: gpt-4o-mini
repo_access_mode: bare_git_tools
""",
        encoding="utf-8",
    )
    turns = [
        _chat_turn(
            "",
            tool_calls=(
                ChatToolCall(
                    id="err-not-found",
                    name="repo_read_file",
                    arguments={"path": "does_not_exist.py", "start_line": 1, "end_line": 5},
                ),
                ChatToolCall(
                    id="err-line-range",
                    name="repo_read_file",
                    arguments={"path": "README.md", "start_line": 10, "end_line": 2},
                ),
                ChatToolCall(
                    id="err-img-missing",
                    name="repo_view_image",
                    arguments={"path": "assets/missing.png"},
                ),
                ChatToolCall(
                    id="ok-readme",
                    name="repo_read_file",
                    arguments={"path": "README.md", "start_line": 1, "end_line": 5},
                ),
            ),
            done_reason="tool_calls",
        ),
        _chat_turn("Done."),
        _chat_turn(
            json.dumps(
                {
                    "schema": "kb-transition-verdict/v1",
                    "decision": "approve",
                    "grade": "A",
                    "cited_files": ["README.md"],
                    "reason_markdown": "Verified error-call delivery parity.",
                }
            ),
        ),
    ]
    args = argparse.Namespace(
        agent_config=str(agent_cfg),
        ticket_file=str(_EXAMPLES_TICKETS / "kan-142.yaml"),
        repo_path=str(forensics_git_repo),
        head_ref="HEAD",
        from_state="In Review",
        to_state="Done",
        provider="openai",
        verify_tool_delivery=True,
        report="json",
    )
    with patch(
        "agent.cli_commands.validate_transition._build_openai_provider",
        return_value=(_FakeToolCallingProvider(turns), None),
    ):
        rep, code = await handle_validate_transition(args)

    assert code == 0, rep.schema_status.detail
    assert rep.transition_details is not None
    assert rep.transition_details["delivery_verification"] == {
        "verified_calls": 4,
        "mismatches": [],
    }

    # Synthetic short-circuit, call_budget_exhausted, and error status mismatch branches
    repo_ctx = RepoContext(
        mount_path=str(forensics_git_repo),
        mirror_path=str(forensics_git_repo / ".git"),
        head_commit=_resolve_head_commit(forensics_git_repo, "HEAD"),
    )
    dup_msg = (
        "[DUPLICATE_TOOL_CALL_SKIPPED: identical call already succeeded in turn 1 "
        "(call_id=c1) and its full output is above in your context.]"
    )
    budget_msg = "[TOOL_BUDGET_REACHED: call not executed]"
    synth_calls = [
        {
            "call_id": "dup-ok",
            "turn_index": 2,
            "tool_name": "repo_read_file",
            "args_redacted": {"path": "README.md", "start_line": 1, "end_line": 5},
            "output_preview": dup_msg,
            "delivered_sha256": hashlib.sha256(dup_msg.encode("utf-8")).hexdigest(),
            "truncation_reason": "duplicate_call_short_circuit",
            "status": "ok",
        },
        {
            "call_id": "budget-ok",
            "turn_index": 2,
            "tool_name": "repo_tree",
            "args_redacted": {"path": "", "max_depth": 2},
            "output_preview": budget_msg,
            "delivered_sha256": hashlib.sha256(budget_msg.encode("utf-8")).hexdigest(),
            "truncation_reason": "call_budget_exhausted",
            "status": "error",
        },
    ]
    v_synth, mm_synth = await _verify_tool_delivery(synth_calls, repo_ctx)
    assert v_synth == 2
    assert mm_synth == []

    bad_synth = [
        {
            "call_id": "dup-bad-sha",
            "turn_index": 2,
            "tool_name": "repo_read_file",
            "args_redacted": {"path": "README.md", "start_line": 1, "end_line": 5},
            "output_preview": dup_msg,
            "delivered_sha256": "f" * 64,
            "truncation_reason": "duplicate_call_short_circuit",
            "status": "ok",
        },
        {
            "call_id": "dup-bad-status",
            "turn_index": 2,
            "tool_name": "repo_read_file",
            "args_redacted": {"path": "README.md", "start_line": 1, "end_line": 5},
            "output_preview": dup_msg,
            "truncation_reason": "duplicate_call_short_circuit",
            "status": "error",
        },
        {
            "call_id": "dup-bad-preview",
            "turn_index": 2,
            "tool_name": "repo_read_file",
            "args_redacted": {"path": "README.md", "start_line": 1, "end_line": 5},
            "output_preview": "not a skip banner",
            "truncation_reason": "duplicate_call_short_circuit",
            "status": "ok",
        },
        {
            "call_id": "budget-bad-status",
            "turn_index": 2,
            "tool_name": "repo_tree",
            "args_redacted": {"path": "", "max_depth": 2},
            "output_preview": budget_msg,
            "truncation_reason": "call_budget_exhausted",
            "status": "ok",
        },
        {
            "call_id": "budget-bad-sha",
            "turn_index": 2,
            "tool_name": "repo_tree",
            "args_redacted": {"path": "", "max_depth": 2},
            "output_preview": budget_msg,
            "delivered_sha256": "e" * 64,
            "truncation_reason": "call_budget_exhausted",
            "status": "error",
        },
        {
            "call_id": "err-recorded-but-ok",
            "turn_index": 2,
            "tool_name": "repo_read_file",
            "args_redacted": {"path": "README.md", "start_line": 1, "end_line": 5},
            "status": "error",
        },
        {
            "call_id": "err-img-unexpected-sha",
            "turn_index": 2,
            "tool_name": "repo_view_image",
            "args_redacted": {"path": "assets/missing.png"},
            "image_sha256": "a" * 64,
            "delivered_sha256": "b" * 64,
            "status": "error",
        },
        {
            "call_id": "img-only-sha-mismatch",
            "turn_index": 2,
            "tool_name": "repo_view_image",
            "args_redacted": {"path": "assets/pixel.png"},
            "image_sha256": "c" * 64,
            "output_preview": "",
            "status": "ok",
        },
    ]
    v_bad, mm_bad = await _verify_tool_delivery(bad_synth, repo_ctx)
    assert v_bad == 8
    assert len(mm_bad) == 8

    # Also test delivered_bytes fallback mismatch on a fresh repo_view_image replay
    v_img_bytes, mm_img_bytes = await _verify_tool_delivery(
        [
            {
                "call_id": "img-bytes-fallback-mismatch",
                "turn_index": 2,
                "tool_name": "repo_view_image",
                "args_redacted": {"path": "assets/pixel.png"},
                "output_preview": "",
                "delivered_bytes": 99999,
                "status": "ok",
            }
        ],
        repo_ctx,
    )
    assert v_img_bytes == 1
    assert len(mm_img_bytes) == 1

    # Also verify exact delivered_bytes fallback match (no delivered_sha256, no output_preview)
    from agent.harnesses.in_app_sdk import InAppSdkHarness
    from agent.tools.mcp_read_tools import EphemeralMcpReadToolkit
    from agent.tools.repo_tools import BareGitRepoToolkit

    tk = BareGitRepoToolkit(
        mirror_path=forensics_git_repo / ".git",
        head_commit=_resolve_head_commit(forensics_git_repo, "HEAD"),
    )
    _st, readme_len, _txt = await InAppSdkHarness()._execute_single_tool(  # noqa: SLF001
        "repo_read_file",
        {"path": "README.md", "start_line": 1, "end_line": 5},
        tk,
        EphemeralMcpReadToolkit(None, None, allowed_tools=frozenset()),
    )
    v_bytes_ok, mm_bytes_ok = await _verify_tool_delivery(
        [
            {
                "call_id": "bytes-match",
                "turn_index": 1,
                "tool_name": "repo_read_file",
                "args_redacted": {"path": "README.md", "start_line": 1, "end_line": 5},
                "output_preview": "",
                "delivered_bytes": readme_len,
                "status": "ok",
            }
        ],
        repo_ctx,
    )
    assert v_bytes_ok == 1
    assert mm_bytes_ok == []


async def test_ollama_builder_dispatch_and_exception_transcript_dump(
    forensics_git_repo: Path,
    tmp_path: Path,
) -> None:
    """Cover _build_ollama_provider branches, provider dispatch modes, dict tool_args, and exception dump."""
    from agent.cli_commands.validate_transition import _build_ollama_provider

    # 1. _build_ollama_provider missing base_url/model, agent_config ctx fallback, http_cassette, record_http_cassette
    with pytest.raises(ValueError, match="requires --base-url and --model"):
        _build_ollama_provider(argparse.Namespace(), {})

    cas_file = tmp_path / "ollama_http.yaml"
    cas_file.write_text("cassette_version: 1\nhttp_exchanges: []\n", encoding="utf-8")
    prov_cas, rec_none = _build_ollama_provider(
        argparse.Namespace(http_cassette=str(cas_file)),
        {
            "base_url": "http://127.0.0.1:11434",
            "model_id": "qwen2.5-coder:7b",
            "num_ctx": 16384,
            "max_context_tokens": 32768,
        },
    )
    assert prov_cas is not None
    assert rec_none is None

    prov_rec, rec_obj = _build_ollama_provider(
        argparse.Namespace(record_http_cassette=str(tmp_path / "rec_ollama.yaml")),
        {
            "base_url": "http://127.0.0.1:11434",
            "model_id": "qwen2.5-coder:7b",
        },
    )
    assert prov_rec is not None
    assert rec_obj is not None

    # 2. _handle_direct_tool with dict tool_args
    rep_dict_args, code_dict_args = await handle_validate_transition(
        argparse.Namespace(
            direct_tool="repo_read_file",
            tool_args={"path": "README.md", "start_line": 1, "end_line": 3},
            repo_path=str(forensics_git_repo),
            report="json",
        )
    )
    assert code_dict_args == 0
    assert rep_dict_args.transition_details is not None
    assert rep_dict_args.transition_details["status"] == "ok"

    # 3. handle_validate_transition num_ctx/max_context_tokens, ollama/gemini dispatch, record_http_cassette
    agent_cfg = tmp_path / "sdk_dispatch.yaml"
    agent_cfg.write_text(
        """slug: dispatch-checker
harness_kind: in_app_sdk
model_id: qwen2.5-coder:7b
repo_access_mode: bare_git_tools
""",
        encoding="utf-8",
    )
    approve_turns = [
        _chat_turn("Ready."),
        _chat_turn(
            json.dumps(
                {
                    "schema": "kb-transition-verdict/v1",
                    "decision": "approve",
                    "grade": "A",
                    "cited_files": [],
                    "reason_markdown": "Approved.",
                }
            )
        ),
    ]
    mock_rec = MagicMock()
    rec_out = tmp_path / "saved_http.yaml"
    with patch(
        "agent.cli_commands.validate_transition._build_ollama_provider",
        return_value=(_FakeToolCallingProvider(approve_turns), mock_rec),
    ):
        rep_oll, code_oll = await handle_validate_transition(
            argparse.Namespace(
                agent_config=str(agent_cfg),
                ticket_file=str(_EXAMPLES_TICKETS / "kan-142.yaml"),
                repo_path=str(forensics_git_repo),
                head_ref="HEAD",
                from_state="In Review",
                to_state="Done",
                provider="ollama",
                num_ctx=16384,
                max_context_tokens=32768,
                record_http_cassette=str(rec_out),
                report="json",
            )
        )
    assert code_oll == 0
    assert rep_oll.transition_details is not None
    mock_rec.save.assert_called_once_with(str(rec_out))

    with patch(
        "agent.cli_commands.validate_transition._build_gemini_provider",
        return_value=(_FakeToolCallingProvider(approve_turns), None),
    ):
        rep_gem, code_gem = await handle_validate_transition(
            argparse.Namespace(
                agent_config=str(agent_cfg),
                ticket_file=str(_EXAMPLES_TICKETS / "kan-142.yaml"),
                repo_path=str(forensics_git_repo),
                head_ref="HEAD",
                from_state="In Review",
                to_state="Done",
                provider="gemini",
                report="json",
            )
        )
    assert code_gem == 0
    assert rep_gem.transition_details is not None

    # 4. provider_kind='openai' in agent_config (args.provider=None) + fixture cassette fallback
    openai_cfg = tmp_path / "openai_kind.yaml"
    openai_cfg.write_text(
        """slug: oai-kind
harness_kind: in_app_sdk
provider_kind: openai
model_id: gpt-4o-mini
repo_access_mode: bare_git_tools
""",
        encoding="utf-8",
    )
    with patch(
        "agent.cli_commands.validate_transition._build_openai_provider",
        return_value=(_FakeToolCallingProvider(approve_turns), None),
    ):
        _rep_oai, code_oai = await handle_validate_transition(
            argparse.Namespace(
                agent_config=str(openai_cfg),
                ticket_file=str(_EXAMPLES_TICKETS / "kan-142.yaml"),
                repo_path=str(forensics_git_repo),
                head_ref="HEAD",
                from_state="In Review",
                to_state="Done",
                provider=None,
                report="json",
            )
        )
    assert code_oai == 0

    cassette_path = _REPO_ROOT / "tests" / "fixtures" / "ai" / "transition_rls_veto.yaml"
    _rep_cas, code_cas = await handle_validate_transition(
        argparse.Namespace(
            agent_config=str(_EXAMPLES_AGENTS / "ollama-gate.yaml"),
            ticket_file=str(_EXAMPLES_TICKETS / "kan-142.yaml"),
            repo_path=str(forensics_git_repo),
            head_ref="HEAD",
            from_state="In Review",
            to_state="Done",
            provider="unknown_fallback",
            cassette=str(cassette_path),
            report="json",
        )
    )
    assert code_cas == 0

    # 5. --dump-transcript when harness raises RuntimeError
    err_dump = tmp_path / "runtime_err_transcript.json"
    with patch("agent.cli_commands.validate_transition.InAppSdkHarness") as mock_h:
        mock_h.return_value.run = AsyncMock(side_effect=RuntimeError("boom"))
        rep_err, code_err = await handle_validate_transition(
            argparse.Namespace(
                agent_config=str(agent_cfg),
                ticket_file=str(_EXAMPLES_TICKETS / "kan-142.yaml"),
                repo_path=str(forensics_git_repo),
                head_ref="HEAD",
                from_state="In Review",
                to_state="Done",
                provider="fixture",
                dump_transcript=str(err_dump),
                report="json",
            )
        )
    assert code_err == 1
    assert rep_err.schema_status.error_code == "RuntimeError"
    assert err_dump.exists()
    assert json.loads(err_dump.read_text(encoding="utf-8"))["outcome_status"] == "error"
