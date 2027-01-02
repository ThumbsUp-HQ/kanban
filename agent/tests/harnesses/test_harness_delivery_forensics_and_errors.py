# Copyright 2026 Kanban Platform Contributors
# Apache-2.0 License. See LICENSE for details.
# ruff: noqa: E501, PLR0915
"""KAN-625: Cryptographic tool-delivery proof, wire turn capture, and error clarity tests."""

from __future__ import annotations

import asyncio
import base64
import hashlib
import json
import subprocess
import uuid
from typing import TYPE_CHECKING

import pytest

from agent.budget import Reservation
from agent.context.transition_context import RepoContext, build_transition_context
from agent.context.verdict import parse_verdict_output
from agent.harnesses.context_compressor import CompressionStats
from agent.harnesses.in_app_sdk import (
    MAX_TOOL_OUTPUT_BYTES,
    MAX_TURN_TOOL_OUTPUT_BYTES,
    InAppSdkHarness,
    StrictVerdictSchema,
    _extract_pre_final_verdict,
    _read_repo_blob_text,
    _record_compression_event,
)
from agent.providers.base import (
    ChatImage,
    ChatMessage,
    ChatToolCall,
    ChatTurnRequest,
    ChatTurnResponse,
    ModelContextProfile,
    StructuredRequest,
    StructuredResponse,
)
from agent.providers.errors import ProviderProtocolError, ProviderTimeout
from agent.tools.mcp_read_tools import (
    CODE_MCP_TRANSPORT_UNAVAILABLE,
    EphemeralMcpReadToolkit,
)
from agent.tools.repo_path_guard import (
    CODE_REPO_BINARY_FILE_UNSUPPORTED,
    CODE_REPO_EXEC_FAILED,
    CODE_REPO_LINE_RANGE_INVALID,
    RepoToolPolicyError,
)
from agent.tools.repo_tools import BareGitRepoToolkit
from kanban.workflows.transcript_collector import TranscriptCollector

if TYPE_CHECKING:
    from pathlib import Path


_PNG_BYTES = base64.b64decode(
    "iVBORw0KGgoAAAANSUhEUgAAAAEAAAABCAYAAAAfFcSJAAAADUlEQVR42mNk+M9QDwADhgGAWjR9awAAAABJRU5ErkJggg=="
)


@pytest.fixture(autouse=True)
def _allow_tmp_git_mirrors(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    """Permit tmp_path bare git mirrors under STOR-03 containment in tests (KAN-958)."""
    monkeypatch.setenv("KB_GIT_MIRRORS_DIR", str(tmp_path))


def _create_bare_repo(tmp_path: Path, files: dict[str, bytes | str]) -> tuple[Path, str]:
    work = tmp_path / "work"
    work.mkdir(parents=True, exist_ok=True)

    def _git(*args: str) -> str:
        return subprocess.run(
            ["git", *args],
            cwd=work,
            check=True,
            capture_output=True,
            text=True,
        ).stdout.strip()

    _git("init")
    _git("config", "user.name", "Tester")
    _git("config", "user.email", "tester@example.com")
    _git("config", "commit.gpgsign", "false")
    for rel, content in files.items():
        target = work / rel
        target.parent.mkdir(parents=True, exist_ok=True)
        if isinstance(content, bytes):
            target.write_bytes(content)
        else:
            target.write_text(content, encoding="utf-8")
    _git("add", ".")
    _git("commit", "-m", "seed repo")
    sha = _git("rev-parse", "HEAD")
    bare = tmp_path / "repo.git"
    subprocess.run(
        ["git", "clone", "--bare", str(work), str(bare)], check=True, capture_output=True
    )
    return bare, sha


def _commit_delim_repo(
    tmp_path: Path, bare_path: Path, delimiter: str, verdict_nonce: str
) -> tuple[Path, str]:
    work2 = tmp_path / "work2"
    subprocess.run(["git", "clone", str(bare_path), str(work2)], check=True, capture_output=True)
    subprocess.run(["git", "config", "user.name", "T"], cwd=work2, check=True)
    subprocess.run(["git", "config", "user.email", "t@e.com"], cwd=work2, check=True)
    subprocess.run(["git", "config", "commit.gpgsign", "false"], cwd=work2, check=True)
    (work2 / "src" / "delim_test.py").write_text(
        f"header {delimiter} middle {verdict_nonce} end\n", encoding="utf-8"
    )
    subprocess.run(["git", "add", "."], cwd=work2, check=True)
    subprocess.run(["git", "commit", "-m", "add delim"], cwd=work2, check=True)
    sha2 = subprocess.run(
        ["git", "rev-parse", "HEAD"], cwd=work2, check=True, capture_output=True, text=True
    ).stdout.strip()
    bare2 = tmp_path / "repo2.git"
    subprocess.run(
        ["git", "clone", "--bare", str(work2), str(bare2)], check=True, capture_output=True
    )
    return bare2, sha2


@pytest.mark.asyncio
async def test_cryptographic_delivery_proof_image_preview_and_wire_capture(
    tmp_path: Path,
) -> None:
    """Verify post-cap post-spotlight SHA-256, non-overwritten image preview, and wire turns."""
    big_content = ("A" * 200 + "\n") * 400  # > MAX_TOOL_OUTPUT_BYTES (65_536)
    bare_path, head_sha = _create_bare_repo(
        tmp_path,
        {
            "src/big.py": big_content,
            "src/secret_leak.py": "TOKEN_PLACEHOLDER\n",
            "docs/qa/KAN-625/screenshots/shot.png": _PNG_BYTES,
        },
    )
    ctx = build_transition_context(
        {"id": "exec-625", "project_key": "KAN", "from_state": "In Review", "to_state": "Done"},
        {"key": "KAN-625", "summary": "Forensics"},
        {"slug": "reality-checker", "repo_access_mode": "read-only"},
        RepoContext(head_commit=head_sha, mirror_path=bare_path),
    )

    bare2, sha2 = _commit_delim_repo(tmp_path, bare_path, ctx.delimiter, ctx.verdict_nonce)
    ctx.repo_context = RepoContext(head_commit=sha2, mirror_path=bare2)

    captured_reqs: list[ChatTurnRequest] = []

    class _ForensicsProvider:
        async def chat_turn(self, req: ChatTurnRequest) -> ChatTurnResponse:
            captured_reqs.append(req)
            t = len(captured_reqs)
            if t == 1:
                return ChatTurnResponse(
                    message=ChatMessage(
                        role="assistant",
                        content="",  # Empty content + tool calls must still be recorded!
                        tool_calls=(
                            ChatToolCall(
                                id="call-big",
                                name="repo_read_file",
                                arguments={"path": "src/big.py", "start_line": 1, "end_line": 400},
                            ),
                            ChatToolCall(
                                id="call-delim",
                                name="repo_read_file",
                                arguments={
                                    "path": "src/delim_test.py",
                                    "start_line": 1,
                                    "end_line": 5,
                                },
                            ),
                            ChatToolCall(
                                id="call-img",
                                name="repo_view_image",
                                arguments={"path": "docs/qa/KAN-625/screenshots/shot.png"},
                            ),
                            ChatToolCall(
                                id="call-dup",
                                name="repo_view_image",
                                arguments={"path": "docs/qa/KAN-625/screenshots/shot.png"},
                            ),
                        ),
                    ),
                    raw_content="",
                    done_reason="tool_calls",
                    ttft_ms=1.0,
                    total_latency_ms=2.0,
                    prompt_tokens=100,
                    completion_tokens=20,
                )
            if t == 2:
                # 1 call over max_total_tool_calls=4 -> budget exhausted!
                return ChatTurnResponse(
                    message=ChatMessage(
                        role="assistant",
                        content="",
                        tool_calls=(
                            ChatToolCall(
                                id="call-over-budget",
                                name="repo_tree",
                                arguments={"path": ""},
                            ),
                        ),
                    ),
                    raw_content="",
                    done_reason="tool_calls",
                    ttft_ms=1.0,
                    total_latency_ms=2.0,
                    prompt_tokens=100,
                    completion_tokens=10,
                )
            verdict = json.dumps(
                {
                    "schema": "kb-transition-verdict/v1",
                    "decision": "approve",
                    "grade": "A",
                    "cited_files": ["src/big.py"],
                    "dod_checks": [
                        "DoD 1: Inspected src/big.py directly via repo_read_file with bounded truncation -> PASS"
                    ],
                    "adversarial_checks": [
                        "Verified cryptographic delivery hashes and call-budget enforcement on oversized repo_tree"
                    ],
                    "reason_markdown": (
                        "Forensically audited src/big.py and cryptographic delivery hashes across "
                        "bounded tool outputs; all Definition of Done criteria verified with zero defects."
                    ),
                    "nonce": ctx.verdict_nonce,
                }
            )
            return ChatTurnResponse(
                message=ChatMessage(role="assistant", content=verdict),
                raw_content=verdict,
                done_reason="stop",
                ttft_ms=1.0,
                total_latency_ms=2.0,
                prompt_tokens=120,
                completion_tokens=15,
            )

    harness = InAppSdkHarness(provider=_ForensicsProvider(), max_total_tool_calls=4)
    out = await harness.run(
        ctx,
        {
            "slug": "reality-checker",
            "repo_access_mode": "read-only",
            "provider_kind": "ollama",
            "model": "qwen3:30b",
        },
    )
    assert parse_verdict_output(out, ctx).verdict.decision == "approve"

    # Unconfigured MCP tools were NOT advertised in req.tools
    tool_names = {td.name for td in captured_reqs[0].tools}
    assert "search_tickets" not in tool_names
    assert "repo_read_file" in tool_names

    tc = ctx.transcript_collector
    assert tc is not None
    assert tc.harness_label == "in_app_sdk (ollama/qwen3:30b)"
    assert tc.harness_metadata.get("llm_turn_count") == 3
    assert "context_budget" in tc.harness_metadata
    assert tc.harness_metadata["context_budget"]["effective_max_output_tokens"] > 0

    # Empty-content assistant turn recorded with requested_tool_calls metadata
    empty_asst_msgs = [m for m in tc.messages if m["role"] == "assistant" and m["content"] == ""]
    assert len(empty_asst_msgs) == 2
    assert empty_asst_msgs[0]["metadata"]["requested_tool_calls"][0]["name"] == "repo_read_file"

    # Synthetic user prompts captured
    assert any(
        m.get("metadata", {}).get("synthetic") == "untrusted_visual_screenshots"
        for m in tc.messages
    )
    assert any(m.get("metadata", {}).get("synthetic") == "final_verdict_turn" for m in tc.messages)

    # Monotonic turn_index across messages (no self.max_turns + 1 jump)
    turn_indices = [m["turn_index"] for m in tc.messages]
    assert turn_indices == sorted(turn_indices)
    assert max(turn_indices) == 3

    # Tool calls inspection
    by_id = {t["call_id"]: t for t in tc.tool_calls}

    # 1. Truncated big read: raw_output_bytes > delivered_bytes, SHA-256 differs, truncated=True,
    # and delivered_sha256 matches the exact inner body inside ChatMessage(role="tool") sent to LLM!
    big_t = by_id["call-big"]
    assert big_t["raw_output_bytes"] > MAX_TOOL_OUTPUT_BYTES
    assert big_t["delivered_bytes"] < big_t["raw_output_bytes"]
    assert big_t["truncated"] is True
    assert big_t["truncation_reason"] == "max_tool_output_bytes"
    assert big_t["framing_verified"] is True
    assert big_t["delivered_sha256"] != big_t["raw_sha256"]
    sent_big_msg = next(
        m for m in captured_reqs[1].messages if m.role == "tool" and m.tool_call_id == "call-big"
    )
    sent_big_inner = sent_big_msg.content.split(f"\n{ctx.delimiter}\n", 1)[1].rsplit(
        f"\n{ctx.delimiter}", 1
    )[0]
    assert big_t["delivered_bytes"] == len(sent_big_inner.encode("utf-8"))
    assert big_t["delivered_sha256"] == hashlib.sha256(sent_big_inner.encode("utf-8")).hexdigest()

    # 2. Delimiter & nonce redacted before hashing (no nonce oracle!)
    delim_t = by_id["call-delim"]
    assert "[DELIMITER_REDACTED]" in delim_t["output_preview"]
    assert ctx.verdict_nonce not in delim_t["output_preview"]
    assert "[REDACTED:TRANSCRIPT_SECRET]" in delim_t["output_preview"]
    raw_unscrubbed_sha = hashlib.sha256(
        f"[File: src/delim_test.py | Showing lines 1-1 of 1]\n   1 | header [DELIMITER_REDACTED] middle {ctx.verdict_nonce} end\n[EOF - line 1 of 1]".encode()
    ).hexdigest()
    assert delim_t["delivered_sha256"] != raw_unscrubbed_sha

    # 3. repo_view_image preserves IMAGE_ATTACHED verbatim and sets image metadata
    img_t = by_id["call-img"]
    assert img_t["output_preview"].startswith(
        "IMAGE_ATTACHED path=docs/qa/KAN-625/screenshots/shot.png"
    )
    assert not img_t["output_preview"].startswith("[image path=")
    assert img_t["image_sha256"] == hashlib.sha256(_PNG_BYTES).hexdigest()
    assert img_t["image_dims"] == "1x1"
    assert img_t["image_mime"] == "image/png"
    assert img_t["image_delivery_status"] == "attached"

    # 4. Duplicate image preserves [IMAGE_ALREADY_ATTACHED ...]
    dup_t = by_id["call-dup"]
    assert dup_t["output_preview"].startswith("[IMAGE_ALREADY_ATTACHED path=")
    assert dup_t["image_delivery_status"] == "deduplicated"

    # 5. Budget-exhausted skipped call recorded
    over_t = by_id["call-over-budget"]
    assert over_t["status"] == "error"
    assert over_t["truncation_reason"] == "call_budget_exhausted"
    assert over_t["framing_verified"] is False


@pytest.mark.asyncio
async def test_turn_tool_output_budget_truncation_recorded(tmp_path: Path) -> None:
    """Per-turn output budget cap records truncation_reason='turn_output_budget_reached'."""
    medium_text = (
        "B" * 100 + "\n"
    ) * 590  # ~64 KB each -> 5th call capped to ~7 KB < 16 KB preview cap
    bare_path, head_sha = _create_bare_repo(
        tmp_path,
        {
            "a.txt": medium_text,
            "b.txt": medium_text,
            "c.txt": medium_text,
            "d.txt": medium_text,
            "e.txt": medium_text,
        },
    )
    ctx = build_transition_context(
        {"id": "exec-tb", "project_key": "KAN"},
        {"key": "KAN-625", "summary": "Turn budget"},
        {"slug": "rc", "repo_access_mode": "read-only"},
        RepoContext(head_commit=head_sha, mirror_path=bare_path),
    )

    class _ThreeMediumReads:
        def __init__(self) -> None:
            self.n = 0
            self.reqs: list[ChatTurnRequest] = []

        async def chat_turn(self, req: ChatTurnRequest) -> ChatTurnResponse:
            self.reqs.append(req)
            self.n += 1
            if self.n == 1:
                return ChatTurnResponse(
                    message=ChatMessage(
                        role="assistant",
                        content="",
                        tool_calls=(
                            ChatToolCall(
                                id="r1",
                                name="repo_read_file",
                                arguments={"path": "a.txt", "start_line": 1, "end_line": 590},
                            ),
                            ChatToolCall(
                                id="r2",
                                name="repo_read_file",
                                arguments={"path": "b.txt", "start_line": 1, "end_line": 590},
                            ),
                            ChatToolCall(
                                id="r3",
                                name="repo_read_file",
                                arguments={"path": "c.txt", "start_line": 1, "end_line": 590},
                            ),
                            ChatToolCall(
                                id="r4",
                                name="repo_read_file",
                                arguments={"path": "d.txt", "start_line": 1, "end_line": 590},
                            ),
                            ChatToolCall(
                                id="r5",
                                name="repo_read_file",
                                arguments={"path": "e.txt", "start_line": 1, "end_line": 590},
                            ),
                            ChatToolCall(
                                id="r6",
                                name="repo_read_file",
                                arguments={"path": "e.txt", "start_line": 1, "end_line": 590},
                            ),
                            ChatToolCall(
                                id="r_miss",
                                name="repo_read_file",
                                arguments={"path": "does_not_exist.txt"},
                            ),
                        ),
                    ),
                    raw_content="",
                    done_reason="tool_calls",
                    ttft_ms=1.0,
                    total_latency_ms=2.0,
                    prompt_tokens=50,
                    completion_tokens=10,
                )
            if self.n == 2:
                return ChatTurnResponse(
                    message=ChatMessage(
                        role="assistant",
                        content="",
                        tool_calls=(
                            ChatToolCall(
                                id="r_img_miss",
                                name="repo_view_image",
                                arguments={"path": "does_not_exist.png"},
                            ),
                        ),
                    ),
                    raw_content="",
                    done_reason="tool_calls",
                    ttft_ms=1.0,
                    total_latency_ms=2.0,
                    prompt_tokens=50,
                    completion_tokens=10,
                )
            v = json.dumps(
                {
                    "decision": "approve",
                    "grade": "A",
                    "reason_markdown": "Tool output budget truncation verified.",
                    "nonce": ctx.verdict_nonce,
                }
            )
            return ChatTurnResponse(
                message=ChatMessage(role="assistant", content=v),
                raw_content=v,
                done_reason="stop",
                ttft_ms=1.0,
                total_latency_ms=2.0,
                prompt_tokens=50,
                completion_tokens=10,
            )

    prov = _ThreeMediumReads()
    harness = InAppSdkHarness(provider=prov)
    await harness.run(ctx, {"slug": "rc", "repo_access_mode": "read-only"})
    assert MAX_TURN_TOOL_OUTPUT_BYTES == 262_144
    assert harness.last_tool_traces[4].truncated is True
    assert harness.last_tool_traces[4].truncation_reason == "turn_output_budget_reached"
    assert harness.last_tool_traces[5].truncated is True
    assert harness.last_tool_traces[5].truncation_reason == "turn_output_budget_reached"
    assert harness.last_tool_traces[6].status == "error"
    assert harness.last_tool_traces[7].status == "error"
    assert harness.last_tool_traces[7].image_delivery_status == "error"

    tc = ctx.transcript_collector
    assert tc is not None
    by_id = {t["call_id"]: t for t in tc.tool_calls}

    # Exact post-turn-budget-cap assertions on collector tool_calls
    expected_budget_text = (
        "[TURN_TOOL_OUTPUT_BUDGET_REACHED - narrow path/lines or continue next turn]"
    )
    r6_t = by_id["r6"]
    assert r6_t["truncated"] is True
    assert r6_t["truncation_reason"] == "turn_output_budget_reached"
    assert r6_t["output_preview"] == expected_budget_text
    assert r6_t["delivered_bytes"] == len(expected_budget_text.encode("utf-8"))
    assert (
        r6_t["delivered_sha256"] == hashlib.sha256(expected_budget_text.encode("utf-8")).hexdigest()
    )
    assert r6_t["raw_output_bytes"] > r6_t["delivered_bytes"]
    assert r6_t["delivered_sha256"] != r6_t["raw_sha256"]

    sent_r6_msg = next(
        m for m in prov.reqs[1].messages if m.role == "tool" and m.tool_call_id == "r6"
    )
    sent_r6_inner = sent_r6_msg.content.split(f"\n{ctx.delimiter}\n", 1)[1].rsplit(
        f"\n{ctx.delimiter}", 1
    )[0]
    assert sent_r6_inner == expected_budget_text
    assert r6_t["delivered_bytes"] == len(sent_r6_inner.encode("utf-8"))
    assert r6_t["delivered_sha256"] == hashlib.sha256(sent_r6_inner.encode("utf-8")).hexdigest()

    r5_t = by_id["r5"]
    assert r5_t["truncated"] is True
    assert r5_t["truncation_reason"] == "turn_output_budget_reached"
    assert r5_t["output_preview"].endswith("\n[TRUNCATED - narrow your path or pattern]")
    assert r5_t["delivered_bytes"] == len(r5_t["output_preview"].encode("utf-8"))
    assert (
        r5_t["delivered_sha256"]
        == hashlib.sha256(r5_t["output_preview"].encode("utf-8")).hexdigest()
    )

    # Missing-image repo_view_image preserves status=='error', image_delivery_status=='error', and REPO_FILE_NOT_FOUND
    img_miss_t = by_id["r_img_miss"]
    assert img_miss_t["status"] == "error"
    assert img_miss_t["image_delivery_status"] == "error"
    assert "TOOL_ERROR REPO_FILE_NOT_FOUND" in img_miss_t["output_preview"]
    assert "does_not_exist.png" in img_miss_t["output_preview"]


@pytest.mark.asyncio
async def test_compression_events_and_cancelled_run_telemetry(tmp_path: Path) -> None:
    """Compression events mark compressed_in_later_turn and CancelledError releases budget."""
    big_a = "\n".join(f"line_a_{i} = 'payload_xxxxxxxx'" for i in range(120))
    bare_path, head_sha = _create_bare_repo(
        tmp_path,
        {"src/a.py": big_a, "src/b.py": "print('b')\n"},
    )
    ctx = build_transition_context(
        {"id": "exec-comp", "project_key": "KAN"},
        {"key": "KAN-625", "summary": "Compression"},
        {"slug": "rc", "repo_access_mode": "read-only"},
        RepoContext(head_commit=head_sha, mirror_path=bare_path),
    )

    class _CompProvider:
        residency_tier = "local"

        def __init__(self) -> None:
            self.n = 0

        async def resolve_context_profile(self, model: str, **_kw: object) -> ModelContextProfile:
            return ModelContextProfile(
                provider_kind="ollama",
                backend_flavor="ollama",
                model=model,
                effective_ctx_tokens=2048,
                effective_max_output_tokens=512,
                eligible_for_task=True,
            )

        async def chat_turn(self, _req: ChatTurnRequest) -> ChatTurnResponse:
            self.n += 1
            if self.n == 1:
                return ChatTurnResponse(
                    message=ChatMessage(
                        role="assistant",
                        content="",
                        tool_calls=(
                            ChatToolCall(
                                id="c-comp-1",
                                name="repo_read_file",
                                arguments={"path": "src/a.py", "start_line": 1, "end_line": 120},
                            ),
                        ),
                    ),
                    raw_content="",
                    done_reason="tool_calls",
                    ttft_ms=1.0,
                    total_latency_ms=2.0,
                    prompt_tokens=1400,
                    completion_tokens=10,
                )
            if self.n == 2:
                return ChatTurnResponse(
                    message=ChatMessage(
                        role="assistant",
                        content="",
                        tool_calls=(
                            ChatToolCall(
                                id="c-comp-2",
                                name="repo_read_file",
                                arguments={"path": "src/b.py"},
                            ),
                        ),
                    ),
                    raw_content="",
                    done_reason="tool_calls",
                    ttft_ms=1.0,
                    total_latency_ms=2.0,
                    prompt_tokens=1500,
                    completion_tokens=10,
                )
            v = json.dumps(
                {
                    "decision": "approve",
                    "grade": "A",
                    "reason_markdown": "Context compression telemetry verified.",
                    "nonce": ctx.verdict_nonce,
                }
            )
            return ChatTurnResponse(
                message=ChatMessage(role="assistant", content=v),
                raw_content=v,
                done_reason="stop",
                ttft_ms=1.0,
                total_latency_ms=2.0,
                prompt_tokens=800,
                completion_tokens=10,
            )

    await InAppSdkHarness(provider=_CompProvider()).run(
        ctx, {"slug": "rc", "repo_access_mode": "read-only"}
    )
    tc = ctx.transcript_collector
    assert tc is not None
    assert tc.harness_metadata.get("compression_events")
    assert tc.tool_calls[0].get("compressed_in_later_turn") is True

    # Cancelled run releases reservation and marks partial GATE_TIMEOUT
    released: list[Reservation] = []

    class _CancelBudget:
        async def reserve(
            self,
            ws: uuid.UUID,
            proj: uuid.UUID | None,
            cfg: uuid.UUID,
            estimate_tokens: int,
            session: object = None,
        ) -> Reservation:
            del estimate_tokens, session
            return Reservation(
                id=uuid.uuid4(),
                workspace_id=ws,
                project_id=proj,
                provider_config_id=cfg,
                estimate_tokens=100,
                reserved_ledger_ids=(uuid.uuid4(),),
            )

        async def settle(self, *_a: object, **_kw: object) -> None:
            return None

        async def release(self, res: Reservation, session: object = None) -> None:
            del session
            released.append(res)

    class _SlowProvider:
        residency_tier = "local"

        async def chat_turn(self, _req: ChatTurnRequest) -> ChatTurnResponse:
            await asyncio.sleep(5.0)
            raise AssertionError

    ctx2 = build_transition_context(
        {"id": "exec-cancel", "project_key": "KAN"},
        {"key": "KAN-625", "summary": "Cancel"},
        {"slug": "rc", "repo_access_mode": "none"},
    )
    with pytest.raises(TimeoutError):
        await asyncio.wait_for(
            InAppSdkHarness(
                provider=_SlowProvider(),
                budget_enforcer=_CancelBudget(),  # type: ignore[arg-type]
            ).run(
                ctx2,
                {
                    "slug": "rc",
                    "workspace_id": str(uuid.uuid4()),
                    "provider_config_id": str(uuid.uuid4()),
                    "repo_access_mode": "none",
                },
            ),
            timeout=0.05,
        )
    assert len(released) == 1
    assert ctx2.transcript_collector is not None
    assert ctx2.transcript_collector.outcome_status == "timed_out"
    assert ctx2.transcript_collector.error_code == "GATE_TIMEOUT"


def test_collector_compacts_previews_to_512_before_fifo_drop() -> None:
    """to_persisted_fields compacts long output_preview to 512 chars instead of popping entries."""
    col = TranscriptCollector(harness_kind="in_app_sdk", harness_label="sdk")
    big = "X" * 16_000
    for i in range(65):  # 65 * 16KB > 900KB MAX_SERIALIZED_ARRAY_BYTES
        col.record_tool_call(
            call_id=f"c-{i}",
            turn_index=1,
            tool_name="repo_read_file",
            args={"path": "f.py"},
            output_preview=big,
            output_bytes=len(big),
            duration_ms=1,
            status="ok",
        )
    persisted = col.to_persisted_fields()
    assert len(persisted["tool_calls_json"]) == 65
    assert persisted["harness_metadata"].get("tool_previews_compacted") is True
    assert "tool_calls_truncated" not in persisted["harness_metadata"]
    assert all(len(t["output_preview"]) == 512 for t in persisted["tool_calls_json"])


@pytest.mark.asyncio
async def test_eliminate_silent_tool_lies_in_mcp_and_repo_toolkits(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Unconfigured MCP and failing git tools raise explicit policy errors; empty tree/grep explain cleanly."""
    # 1. EphemeralMcpReadToolkit
    mcp = EphemeralMcpReadToolkit(None, "tok", allowed_tools=["read_ticket"])
    assert mcp.is_configured is False
    with pytest.raises(RepoToolPolicyError) as exc_mcp:
        await mcp.execute_tool("read_ticket", {"identifier": "KAN-625"})
    assert exc_mcp.value.code == CODE_MCP_TRANSPORT_UNAVAILABLE

    # 2. BareGitRepoToolkit
    bare_path, head_sha = _create_bare_repo(
        tmp_path,
        {
            "src/ok.py": "x = 1\n",
            "assets/bin.png": b"\x89PNG\r\n\x1a\n\x00binary",
            "pkg/.npmrc": "ONLY_IN_SECRET_NPMRC\n",
        },
    )
    tk = BareGitRepoToolkit(mirror_path=bare_path, head_commit=head_sha)

    # Empty non-root repo_tree returns explicit marker instead of ""
    missing_tree = await tk.repo_tree(path="does/not/exist")
    assert missing_tree == "[PATH_NOT_FOUND_OR_EMPTY path=does/not/exist]"

    # Zero-match repo_grep (rc == 1) returns explicit marker instead of ""
    no_match = await tk.repo_grep("NON_EXISTENT_PATTERN")
    assert no_match == "[0 matches for pattern 'NON_EXISTENT_PATTERN' in .]"

    # Post-filter 0-match repo_grep (rc == 0 where all matches are in secret paths) never returns ""
    post_filtered_root = await tk.repo_grep("ONLY_IN_SECRET_NPMRC")
    assert post_filtered_root == "[0 matches for pattern 'ONLY_IN_SECRET_NPMRC' in .]"
    post_filtered_sub = await tk.repo_grep("ONLY_IN_SECRET_NPMRC", path="pkg")
    assert post_filtered_sub == "[0 matches for pattern 'ONLY_IN_SECRET_NPMRC' in pkg]"

    # Invalid line range (start < 1 or end < start) raises REPO_LINE_RANGE_INVALID; wide spans clamp
    with pytest.raises(RepoToolPolicyError) as exc_rng:
        await tk.repo_read_file("src/ok.py", start_line=10, end_line=5)
    assert exc_rng.value.code == CODE_REPO_LINE_RANGE_INVALID
    assert "must satisfy 1 <= start <= end" in exc_rng.value.message
    clamped = await tk.repo_read_file("src/ok.py", start_line=1, end_line=1500)
    assert "Showing lines 1-1 of 1" in clamped

    # Binary file hint mentions repo_view_image
    with pytest.raises(RepoToolPolicyError) as exc_bin:
        await tk.repo_read_file("assets/bin.png")
    assert exc_bin.value.code == CODE_REPO_BINARY_FILE_UNSUPPORTED
    assert "(use repo_view_image for .png/.jpg/.webp)" in exc_bin.value.message

    # Git rc != 0 raises CODE_REPO_EXEC_FAILED on tree, grep (rc >= 2), log, diff
    async def _bad_git(*args: str, **_kwargs: object) -> tuple[int, bytes, bytes]:
        if "rev-parse" in args:
            return 0, head_sha.encode("utf-8"), b""
        return 2, b"", b"fatal: simulated error"

    monkeypatch.setattr(tk, "_exec_git", _bad_git)
    for coro in (
        tk.repo_tree(),
        tk.repo_grep("x"),
        tk.repo_git_log(),
        tk.repo_git_diff(base_ref=head_sha),
    ):
        with pytest.raises(RepoToolPolicyError) as exc_git:
            await coro
        assert exc_git.value.code == CODE_REPO_EXEC_FAILED


@pytest.mark.asyncio
async def test_in_app_sdk_collector_none_and_toolkit_cap_and_repair_branches(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Exercise collector=None, toolkit_output_cap, runtime OSError, pre-final draft, and repair."""
    bare_path, head_sha = _create_bare_repo(
        tmp_path,
        {
            "src/a.py": "x = 1\n",
            "docs/qa/KAN-625/screenshots/shot.png": _PNG_BYTES,
        },
    )

    # Helper branches: _record_compression_event(None, ...) and _extract_pre_final_verdict
    _record_compression_event(
        None,
        CompressionStats(
            compressed_messages=1,
            evicted_images=0,
            bytes_before=100,
            bytes_after=20,
            estimated_tokens_before=25,
            estimated_tokens_after=5,
            compressed_call_ids=("c1",),
        ),
        1,
    )
    assert _extract_pre_final_verdict('{"unrelated_key": 42}') is None
    assert _extract_pre_final_verdict('{"decision": "reject", "grade": "F-"}') == {
        "decision": "reject",
        "grade": "F",
    }

    # Run 1: collector=None with image attach, toolkit_output_cap, runtime ValueError, over-budget, and verdict repair
    ctx = build_transition_context(
        {"id": "exec-nc1", "project_key": "KAN"},
        {"key": "KAN-625", "summary": "No collector"},
        {"slug": "rc", "repo_access_mode": "read-only"},
        RepoContext(head_commit=head_sha, mirror_path=bare_path),
    )
    ctx.transcript_collector = None

    orig_repo_tree = BareGitRepoToolkit.repo_tree

    async def _capped_tree(self: BareGitRepoToolkit, path: str = "", max_depth: int = 3) -> str:
        if path == "raise_os_err":
            msg = "simulated disk error"
            raise OSError(msg)
        if path == "truncated_tree":
            return (
                "100644 blob abc\tsrc/a.py\n[TRUNCATED after 1000 entries - pass a narrower path]"
            )
        return await orig_repo_tree(self, path=path, max_depth=max_depth)

    monkeypatch.setattr(BareGitRepoToolkit, "repo_tree", _capped_tree)

    class _NoCollectorProvider:
        def __init__(self) -> None:
            self.n = 0

        async def chat_turn(self, _req: ChatTurnRequest) -> ChatTurnResponse:
            self.n += 1
            if self.n == 1:
                msg = "malformed chunk"
                raise ProviderProtocolError(msg, code="MALFORMED_STREAM")
            if self.n == 2:
                return ChatTurnResponse(
                    message=ChatMessage(
                        role="assistant",
                        content="",
                        tool_calls=(
                            ChatToolCall(
                                id="nc-img",
                                name="repo_view_image",
                                arguments={"path": "docs/qa/KAN-625/screenshots/shot.png"},
                            ),
                            ChatToolCall(
                                id="nc-trunc",
                                name="repo_tree",
                                arguments={"path": "truncated_tree"},
                            ),
                            ChatToolCall(
                                id="nc-oserr",
                                name="repo_tree",
                                arguments={"path": "raise_os_err"},
                            ),
                            ChatToolCall(
                                id="nc-over",
                                name="repo_tree",
                                arguments={"path": ""},
                            ),
                        ),
                    ),
                    raw_content="",
                    done_reason="tool_calls",
                    ttft_ms=1.0,
                    total_latency_ms=2.0,
                    prompt_tokens=40,
                    completion_tokens=10,
                )
            if self.n == 3:
                return ChatTurnResponse(
                    message=ChatMessage(role="assistant", content="not-json-at-all"),
                    raw_content="not-json-at-all",
                    done_reason="stop",
                    ttft_ms=1.0,
                    total_latency_ms=2.0,
                    prompt_tokens=40,
                    completion_tokens=5,
                )
            repaired = json.dumps(
                {
                    "decision": "approve",
                    "grade": "A",
                    "reason_markdown": "Repaired cleanly.",
                    "nonce": ctx.verdict_nonce,
                }
            )
            return ChatTurnResponse(
                message=ChatMessage(role="assistant", content=repaired),
                raw_content=repaired,
                done_reason="stop",
                ttft_ms=1.0,
                total_latency_ms=2.0,
                prompt_tokens=40,
                completion_tokens=10,
            )

    harness = InAppSdkHarness(provider=_NoCollectorProvider(), max_total_tool_calls=3)
    out = await harness.run(ctx, {"slug": "rc", "repo_access_mode": "read-only"})
    assert parse_verdict_output(out, ctx).verdict.decision == "approve"
    assert harness.last_tool_traces[1].truncated is True
    assert harness.last_tool_traces[1].truncation_reason == "toolkit_output_cap"
    assert harness.last_tool_traces[2].status == "error"


@pytest.mark.asyncio
async def test_in_app_sdk_blob_and_image_helpers_and_stream_error(
    tmp_path: Path,
) -> None:
    """Cover _execute_view_image_call, _read_repo_blob_text errors, and STREAM_TOO_LARGE."""
    bare_path, head_sha = _create_bare_repo(
        tmp_path,
        {
            "src/a.py": "x = 1\n",
            "docs/qa/KAN-625/screenshots/shot.png": _PNG_BYTES,
        },
    )
    tk = BareGitRepoToolkit(mirror_path=bare_path, head_commit=head_sha)

    h_img = InAppSdkHarness()
    turn_imgs: list[ChatImage] = []
    st, out_len, txt, att_bytes = await h_img._execute_view_image_call(  # noqa: SLF001
        {"path": "docs/qa/KAN-625/screenshots/shot.png"},
        tk,
        seen_image_paths=set(),
        images_loaded=0,
        total_image_bytes=0,
        turn_images=turn_imgs,
    )
    assert st == "ok"
    assert out_len == len(_PNG_BYTES)
    assert txt.startswith("IMAGE_ATTACHED ")
    assert att_bytes == len(_PNG_BYTES)

    class _FakeRepoForBlob:
        head_commit = head_sha

        def __init__(self, ls_out: bytes, cat_rc: int = 0) -> None:
            self._ls_out = ls_out
            self._cat_rc = cat_rc

        async def _exec_git(self, *args: str) -> tuple[int, bytes, bytes]:
            if args[0] == "ls-tree":
                return 0, self._ls_out, b""
            return self._cat_rc, b"", b"cat error"

    with pytest.raises(ValueError, match="not a regular file blob"):
        await _read_repo_blob_text(
            _FakeRepoForBlob(b"040000 tree deadbeef\tsrc"),  # type: ignore[arg-type]
            "src/a.py",
        )
    with pytest.raises(ValueError, match="Failed to read report"):
        await _read_repo_blob_text(
            _FakeRepoForBlob(b"100644 blob deadbeef\tsrc/a.py", cat_rc=1),  # type: ignore[arg-type]
            "src/a.py",
        )

    class _StreamTooLargeProvider:
        async def chat_turn(self, _req: ChatTurnRequest) -> ChatTurnResponse:
            msg = "stream exceeded cap"
            raise ProviderProtocolError(msg, code="STREAM_TOO_LARGE")

    ctx_stl = build_transition_context(
        {"id": "exec-stl", "project_key": "KAN"},
        {"key": "KAN-625", "summary": "STL"},
        {"slug": "rc", "repo_access_mode": "none"},
    )
    with pytest.raises(ProviderProtocolError):
        await InAppSdkHarness(provider=_StreamTooLargeProvider()).run(
            ctx_stl, {"slug": "rc", "repo_access_mode": "none"}
        )


@pytest.mark.asyncio
async def test_in_app_sdk_timeouts_tight_cutoff_and_structured_fallback() -> None:
    """Cover final/repair ProviderTimeout, tight-cutoff fail-closed, and structured fallback."""

    class _FinalTimeoutProvider:
        def __init__(self) -> None:
            self.n = 0

        async def chat_turn(self, _req: ChatTurnRequest) -> ChatTurnResponse:
            self.n += 1
            if self.n == 1:
                return ChatTurnResponse(
                    message=ChatMessage(
                        role="assistant", content='{"decision": "approve", "grade": "A"}'
                    ),
                    raw_content="",
                    done_reason="stop",
                    ttft_ms=1.0,
                    total_latency_ms=2.0,
                    prompt_tokens=10,
                    completion_tokens=5,
                )
            msg = "final verdict timed out"
            raise ProviderTimeout(msg)

    ctx_fto = build_transition_context(
        {"id": "exec-fto", "project_key": "KAN"},
        {"key": "KAN-625", "summary": "FTO"},
        {"slug": "rc", "repo_access_mode": "none"},
    )
    with pytest.raises(ProviderTimeout):
        await InAppSdkHarness(provider=_FinalTimeoutProvider()).run(
            ctx_fto, {"slug": "rc", "repo_access_mode": "none"}
        )
    assert ctx_fto.transcript_collector is not None
    assert ctx_fto.transcript_collector.harness_metadata["llm_turn_count"] == 1

    class _RepairTimeoutProvider:
        def __init__(self) -> None:
            self.n = 0

        async def chat_turn(self, _req: ChatTurnRequest) -> ChatTurnResponse:
            self.n += 1
            if self.n in (1, 2):
                body = "draft" if self.n == 1 else "broken-json"
                return ChatTurnResponse(
                    message=ChatMessage(role="assistant", content=body),
                    raw_content=body,
                    done_reason="stop",
                    ttft_ms=1.0,
                    total_latency_ms=2.0,
                    prompt_tokens=10,
                    completion_tokens=5,
                )
            msg = "repair timed out"
            raise ProviderTimeout(msg)

    ctx_rto = build_transition_context(
        {"id": "exec-rto", "project_key": "KAN"},
        {"key": "KAN-625", "summary": "RTO"},
        {"slug": "rc", "repo_access_mode": "none"},
    )
    with pytest.raises(ProviderTimeout):
        await InAppSdkHarness(provider=_RepairTimeoutProvider()).run(
            ctx_rto, {"slug": "rc", "repo_access_mode": "none", "timeout_ms": 30_000}
        )
    assert ctx_rto.transcript_collector is not None
    assert ctx_rto.transcript_collector.harness_metadata["llm_turn_count"] == 2

    class _BadFinalTightCutoffProvider:
        def __init__(self) -> None:
            self.n = 0

        async def chat_turn(self, _req: ChatTurnRequest) -> ChatTurnResponse:
            self.n += 1
            body = "draft" if self.n == 1 else "invalid-json"
            return ChatTurnResponse(
                message=ChatMessage(role="assistant", content=body),
                raw_content=body,
                done_reason="stop",
                ttft_ms=1.0,
                total_latency_ms=2.0,
                prompt_tokens=10,
                completion_tokens=5,
            )

    ctx_tight = build_transition_context(
        {"id": "exec-tight", "project_key": "KAN"},
        {"key": "KAN-625", "summary": "Tight"},
        {"slug": "rc", "repo_access_mode": "none"},
    )
    out_tight = await InAppSdkHarness(provider=_BadFinalTightCutoffProvider()).run(
        ctx_tight, {"slug": "rc", "repo_access_mode": "none", "timeout_ms": 2000}
    )
    parsed_tight = parse_verdict_output(out_tight, ctx_tight)
    assert parsed_tight.verdict.decision == "reject"
    assert parsed_tight.verdict.grade == "F"
    assert "insufficient time for repair" in parsed_tight.verdict.reason_markdown


@pytest.mark.asyncio
async def test_in_app_sdk_structured_provider_recovery_and_timeout() -> None:
    """Cover structured LLMProvider non-JSON raw_json recovery and ProviderTimeout re-raise."""

    class _StructuredRecoverProvider:
        residency_tier = "local"

        async def generate_structured(
            self, _req: StructuredRequest[StrictVerdictSchema]
        ) -> StructuredResponse[StrictVerdictSchema]:
            return StructuredResponse.model_construct(
                parsed=StrictVerdictSchema(
                    decision="approve",
                    reason_markdown="Recovered from parsed model.",
                    add_labels=["verified"],
                    cited_files=["src/a.py"],
                    grade="A",
                ),
                raw_json="not-valid-json",
                ttft_ms=1.0,
                total_latency_ms=2.0,
                prompt_tokens=20,
                completion_tokens=10,
                model="mock-struct",
            )

    ctx_struct = build_transition_context(
        {"id": "exec-struct", "project_key": "KAN"},
        {"key": "KAN-625", "summary": "Struct"},
        {"slug": "rc", "repo_access_mode": "none"},
    )
    out_struct = await InAppSdkHarness(provider=_StructuredRecoverProvider()).run(  # type: ignore[arg-type]
        ctx_struct, {"slug": "rc", "repo_access_mode": "none"}
    )
    assert parse_verdict_output(out_struct, ctx_struct).verdict.decision == "approve"

    class _StructuredTimeoutProvider:
        residency_tier = "local"

        async def generate_structured(
            self, _req: StructuredRequest[StrictVerdictSchema]
        ) -> StructuredResponse[StrictVerdictSchema]:
            msg = "structured timed out"
            raise ProviderTimeout(msg)

    ctx_sto = build_transition_context(
        {"id": "exec-sto", "project_key": "KAN"},
        {"key": "KAN-625", "summary": "STO"},
        {"slug": "rc", "repo_access_mode": "none"},
    )
    with pytest.raises(ProviderTimeout):
        await InAppSdkHarness(provider=_StructuredTimeoutProvider()).run(  # type: ignore[arg-type]
            ctx_sto, {"slug": "rc", "repo_access_mode": "none"}
        )
