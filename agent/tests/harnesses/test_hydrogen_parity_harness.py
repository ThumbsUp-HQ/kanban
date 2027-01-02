# Copyright 2026 Kanban Platform Contributors
# Apache-2.0 License. See LICENSE for details.
# ruff: noqa: E501
"""KAN-630: Hydrogen parity tests (think, schema order, 800-line reads, 16-image 1:1 wire, INV-RC-CITED-01)."""

from __future__ import annotations

import base64
import hashlib
import json
import struct
import subprocess
from typing import TYPE_CHECKING, Any

import httpx
import pytest
from pydantic import HttpUrl

from agent.context.transition_context import RepoContext, build_transition_context
from agent.context.verdict import parse_verdict_output
from agent.harnesses.context_compressor import (
    MAX_IMAGES_PER_TURN as COMPRESSOR_MAX_IMAGES_PER_TURN,
)
from agent.harnesses.context_compressor import (
    _estimate_messages_tokens,
    _find_tool_turns,
    compress_older_tool_messages,
)
from agent.harnesses.in_app_sdk import (
    HARDENED_GATE_PREAMBLE,
    MAX_IMAGES_PER_RUN,
    MAX_TOOL_CALLS_LIMIT,
    MAX_TOOL_OUTPUT_BYTES,
    MAX_TOTAL_IMAGE_BYTES,
    MAX_TOTAL_TOOL_OUTPUT_BYTES,
    MAX_TURN_TOOL_OUTPUT_BYTES,
    MAX_TURNS_LIMIT,
    InAppSdkHarness,
    StrictRcVerdictSchema,
    StrictVerdictSchema,
    _build_system_prompt_and_strip_meta,
    _read_repo_blob_text,
    load_reality_checker_guidance,
)
from agent.providers.base import (
    MAX_CHAT_IMAGES,
    MAX_IMAGE_BASE64_CHARS,
    ChatImage,
    ChatMessage,
    ChatToolCall,
    ChatTurnRequest,
    ChatTurnResponse,
    CompletionRequest,
    StructuredRequest,
    StructuredResponse,
)
from agent.providers.ollama import (
    OllamaProvider,
    OllamaSettings,
    _message_to_wire,
    _messages_to_ollama_wire,
)
from agent.providers.schema_utils import clean_ollama_schema
from agent.tools.repo_path_guard import CODE_REPO_LINE_RANGE_INVALID, RepoToolPolicyError
from agent.tools.repo_tools import (
    MAX_FILE_READ_LINES_SPAN,
    MAX_IMAGE_READ_BYTES,
    BareGitRepoToolkit,
)
from agent.tools.schemas import REPO_TOOL_DEFINITIONS, validate_tool_args
from kanban.ai_config.model_capabilities import (
    parse_ollama_show_capabilities,
    parse_ollama_show_metadata,
    parse_openai_model_entry,
)

if TYPE_CHECKING:
    from pathlib import Path


@pytest.fixture(autouse=True)
def _allow_tmp_git_mirrors(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    """Permit tmp_path bare git mirrors under STOR-03 containment in tests (KAN-958)."""
    monkeypatch.setenv("KB_GIT_MIRRORS_DIR", str(tmp_path))


def _make_png(width: int = 2, height: int = 2, payload: bytes = b"idat") -> bytes:
    ihdr = struct.pack(">IIBBBBB", width, height, 8, 2, 0, 0, 0)
    return (
        b"\x89PNG\r\n\x1a\n"
        + struct.pack(">I", len(ihdr))
        + b"IHDR"
        + ihdr
        + b"\x00\x00\x00\x00"
        + payload
    )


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
        ["git", "clone", "--bare", str(work), str(bare)],
        check=True,
        capture_output=True,
    )
    return bare, sha


def test_evidence_first_schema_property_order_and_constants() -> None:
    """Verify exact property ordering on both strict schemas and raised KAN-630 constants."""
    expected_order = [
        "cited_files",
        "dod_checks",
        "adversarial_checks",
        "reason_markdown",
        "grade",
        "decision",
        "add_labels",
    ]
    assert list(clean_ollama_schema(StrictVerdictSchema)["properties"].keys()) == expected_order
    assert list(clean_ollama_schema(StrictRcVerdictSchema)["properties"].keys()) == expected_order
    assert issubclass(StrictRcVerdictSchema, StrictVerdictSchema)

    assert MAX_FILE_READ_LINES_SPAN == 800
    assert MAX_IMAGE_READ_BYTES == 5 * 1024 * 1024
    assert MAX_IMAGE_BASE64_CHARS == 7_000_000
    assert MAX_CHAT_IMAGES == 16
    assert COMPRESSOR_MAX_IMAGES_PER_TURN == 16
    assert MAX_IMAGES_PER_RUN == 16
    assert MAX_TOTAL_IMAGE_BYTES == 16 * 1024 * 1024
    assert MAX_TOOL_OUTPUT_BYTES == 65_536
    assert MAX_TURN_TOOL_OUTPUT_BYTES == 262_144
    assert MAX_TOTAL_TOOL_OUTPUT_BYTES == 262_144
    assert MAX_TURNS_LIMIT == 12
    assert MAX_TOOL_CALLS_LIMIT == 80


@pytest.mark.asyncio
async def test_800_line_repo_read_file_clamping_and_fallback_pagination(tmp_path: Path) -> None:
    """Verify 800-line default/span, graceful clamping >800, strict invalid start/end, and fallback."""
    lines_850 = "\n".join(f"line_{i}" for i in range(1, 851)) + "\n"
    bare, sha = _create_bare_repo(tmp_path, {"src/big.py": lines_850})
    tk = BareGitRepoToolkit(mirror_path=bare, head_commit=sha)

    assert validate_tool_args("repo_read_file", {"path": "src/big.py"}) == {
        "path": "src/big.py",
        "start_line": 1,
        "end_line": 800,
    }
    assert validate_tool_args("repo_read_file", {"path": "src/big.py", "start_line": 801}) == {
        "path": "src/big.py",
        "start_line": 801,
        "end_line": 1600,
    }
    assert validate_tool_args(
        "repo_read_file", {"path": "src/big.py", "start_line": 801, "end_line": 850}
    ) == {
        "path": "src/big.py",
        "start_line": 801,
        "end_line": 850,
    }
    read_def = next(d for d in REPO_TOOL_DEFINITIONS if d.name == "repo_read_file")
    assert "(default 1..800, max 800 lines per call)" in read_def.description

    # Default read returns lines 1-800 and hints up to 850; start_line=801 with omitted end_line works!
    default_out = await tk.repo_read_file("src/big.py")
    assert "[File: src/big.py | Showing lines 1-800 of 850]" in default_out
    assert " 800 | line_800" in default_out
    assert "start_line=801, end_line=850" in default_out
    page2_out = await tk.repo_read_file("src/big.py", start_line=801)
    assert "[File: src/big.py | Showing lines 801-850 of 850]" in page2_out
    assert " 850 | line_850" in page2_out

    # Wide range (1..1500) clamps gracefully to 800 lines without raising
    clamped_out = await tk.repo_read_file("src/big.py", start_line=1, end_line=1500)
    assert "[File: src/big.py | Showing lines 1-800 of 850]" in clamped_out
    assert " 800 | line_800" in clamped_out

    # Invalid start<1 or end<start still raises CODE_REPO_LINE_RANGE_INVALID
    with pytest.raises(RepoToolPolicyError) as exc_zero:
        await tk.repo_read_file("src/big.py", start_line=0, end_line=10)
    assert exc_zero.value.code == CODE_REPO_LINE_RANGE_INVALID
    with pytest.raises(RepoToolPolicyError) as exc_rev:
        await tk.repo_read_file("src/big.py", start_line=20, end_line=10)
    assert exc_rev.value.code == CODE_REPO_LINE_RANGE_INVALID

    # Duck-typed _read_repo_blob_text fallback paginates by 800
    seen_calls: list[tuple[int, int]] = []

    class _PagedDuckToolkit:
        async def repo_read_file(self, path: str, start_line: int = 1, end_line: int = 800) -> str:
            del path
            seen_calls.append((start_line, end_line))
            if start_line == 1:
                return (
                    "[File: doc.md | Showing lines 1-800 of 802]\n"
                    "   1 | first\n"
                    "[... 2 more lines below (lines 801-802) - call repo_read_file]"
                )
            return "[File: doc.md | Showing lines 801-802 of 802]\n 801 | last\n[EOF - line 802 of 802]"

    combined = await _read_repo_blob_text(_PagedDuckToolkit(), "doc.md")  # type: ignore[arg-type]
    assert seen_calls == [(1, 800), (801, 1600)]
    assert combined == "first\nlast"


@pytest.mark.asyncio
async def test_native_think_propagation_scrubbing_and_ollama_wire(tmp_path: Path) -> None:
    """Verify think=None/True/False propagation, scrubbed thinking traces, and Ollama wire behavior."""
    bare, sha = _create_bare_repo(tmp_path, {"src/app.py": "print('ok')\n"})
    ctx = build_transition_context(
        {"id": "exec-think", "project_key": "KAN", "from_state": "In Review", "to_state": "Done"},
        {"key": "KAN-630", "summary": "Think parity"},
        {"slug": "reality-checker", "repo_access_mode": "read-only"},
        RepoContext(head_commit=sha, mirror_path=bare),
    )

    seen_reqs: list[ChatTurnRequest] = []

    class _ThinkingToolProvider:
        async def chat_turn(self, req: ChatTurnRequest) -> ChatTurnResponse:
            seen_reqs.append(req)
            t = len(seen_reqs)
            if t == 1:
                return ChatTurnResponse(
                    message=ChatMessage(
                        role="assistant",
                        content="",
                        thinking=f"Inspecting src/app.py with secret {ctx.verdict_nonce}",
                        tool_calls=(
                            ChatToolCall(
                                id="c1",
                                name="repo_read_file",
                                arguments={"path": "src/app.py"},
                            ),
                        ),
                    ),
                    raw_content="",
                    done_reason="tool_calls",
                    ttft_ms=1.0,
                    total_latency_ms=2.0,
                    prompt_tokens=10,
                    completion_tokens=10,
                )
            if t == 2:
                # Emit invalid JSON on FINAL VERDICT TURN to trigger repair_turn
                return ChatTurnResponse(
                    message=ChatMessage(
                        role="assistant",
                        content="not-json",
                        thinking="Final turn raw thinking",
                    ),
                    raw_content="not-json",
                    done_reason="stop",
                    ttft_ms=1.0,
                    total_latency_ms=2.0,
                    prompt_tokens=10,
                    completion_tokens=5,
                )
            repaired = json.dumps(
                {
                    "cited_files": ["src/app.py"],
                    "dod_checks": [
                        "DoD 1: Primary module src/app.py verified directly via repo_read_file -> PASS"
                    ],
                    "adversarial_checks": [
                        "Checked malformed final verdict recovery and verified fail-closed handling in src/app.py"
                    ],
                    "reason_markdown": (
                        "Forensically inspected src/app.py via repo_read_file and confirmed all "
                        "Definition of Done clauses and adversarial edge cases pass with zero defects."
                    ),
                    "grade": "A",
                    "decision": "approve",
                    "add_labels": [],
                }
            )
            return ChatTurnResponse(
                message=ChatMessage(
                    role="assistant",
                    content=repaired,
                    thinking="Repair turn reasoning",
                ),
                raw_content=repaired,
                done_reason="stop",
                ttft_ms=1.0,
                total_latency_ms=2.0,
                prompt_tokens=10,
                completion_tokens=10,
            )

    out = await InAppSdkHarness(provider=_ThinkingToolProvider()).run(
        ctx,
        {
            "slug": "reality-checker",
            "repo_access_mode": "read-only",
            "timeout_ms": 60_000,
            "think": "non-bool-ignored",
        },
    )
    assert parse_verdict_output(out, ctx).verdict.decision == "approve"
    # All 3 turns (tool loop, FINAL VERDICT TURN, repair_turn) received think=None
    assert [r.think for r in seen_reqs] == [None, None, None]
    # final_prompt_msg omits nonce
    assert ctx.verdict_nonce not in seen_reqs[1].messages[-1].content
    # Multi-turn assistant message preserved thinking for subsequent turns
    asst_in_final_req = next(m for m in seen_reqs[1].messages if m.role == "assistant")
    assert asst_in_final_req.thinking is not None

    tc = ctx.transcript_collector
    assert tc is not None
    asst_msgs = [m for m in tc.messages if m["role"] == "assistant"]
    assert len(asst_msgs) == 3
    assert "[REDACTED:TRANSCRIPT_SECRET]" in asst_msgs[0]["metadata"]["thinking"]
    assert ctx.verdict_nonce not in asst_msgs[0]["metadata"]["thinking"]
    assert asst_msgs[1]["metadata"]["thinking"] == "Final turn raw thinking"
    assert asst_msgs[2]["metadata"]["thinking"] == "Repair turn reasoning"

    # Explicit think=False propagates into StructuredRequest as well
    struct_reqs: list[StructuredRequest[Any]] = []

    class _StructCapture:
        residency_tier = "local"

        async def generate_structured(
            self, req: StructuredRequest[Any]
        ) -> StructuredResponse[StrictVerdictSchema]:
            struct_reqs.append(req)
            v = StrictVerdictSchema(
                decision="approve", reason_markdown="Structured think propagation verified."
            )
            return StructuredResponse(
                parsed=v,
                raw_json=json.dumps(
                    {
                        "decision": "approve",
                        "reason_markdown": "Structured think propagation verified.",
                    }
                ),
                ttft_ms=1.0,
                total_latency_ms=1.0,
            )

    ctx_st = build_transition_context(
        {"id": "exec-st-think", "project_key": "KAN"},
        {"key": "KAN-630", "summary": "Struct think"},
        {"slug": "helper", "repo_access_mode": "none"},
    )
    await InAppSdkHarness(provider=_StructCapture()).run(  # type: ignore[arg-type]
        ctx_st, {"slug": "helper", "repo_access_mode": "none", "think": False}
    )
    assert struct_reqs[0].think is False

    # Ollama wire: assistant thinking preserved, tool images split, think=None omitted, thinking retry bumps to 8192
    png_b64 = base64.b64encode(_make_png()).decode("ascii")
    img = ChatImage(mime_type="image/png", data_base64=png_b64)
    asst_wire = _message_to_wire(ChatMessage(role="assistant", content="x", thinking="step 1"))
    assert asst_wire["thinking"] == "step 1"

    wire_list = _messages_to_ollama_wire(
        (
            ChatMessage(role="assistant", content="", thinking="ponder"),
            ChatMessage(role="tool", content="IMG", tool_name="repo_view_image", images=(img,)),
        )
    )
    assert wire_list[0]["thinking"] == "ponder"
    assert "images" not in wire_list[1]
    assert wire_list[2]["role"] == "user"
    assert wire_list[2]["content"].startswith("UNTRUSTED_VISUAL_DATA")
    assert wire_list[2]["images"] == [png_b64]

    sent_payloads: list[dict[str, Any]] = []

    def _ollama_handler(request: httpx.Request) -> httpx.Response:
        body = json.loads(request.content)
        sent_payloads.append(body)
        if request.url.path.endswith("/api/generate"):
            return httpx.Response(
                200,
                content=(json.dumps({"response": "ok", "done": True}) + "\n").encode("utf-8"),
            )
        if len(sent_payloads) == 1:
            return httpx.Response(
                200,
                json={
                    "message": {"role": "assistant", "content": "", "thinking": "t" * 40},
                    "done_reason": "length",
                },
            )
        return httpx.Response(
            200, json={"message": {"role": "assistant", "content": "ok"}, "done_reason": "stop"}
        )

    oll = OllamaProvider(
        OllamaSettings(
            base_url=HttpUrl("http://127.0.0.1:11434"),
            model_allowlist=("gemma4:31b",),
            num_ctx=32_768,
        ),
        transport=httpx.MockTransport(_ollama_handler),
    )
    chat_res = await oll.chat_turn(
        ChatTurnRequest(
            model="gemma4:31b",
            messages=(ChatMessage(role="user", content="check"),),
            max_output_tokens=2048,
            think=None,
        )
    )
    assert chat_res.message.content == "ok"
    assert "think" not in sent_payloads[0]
    assert sent_payloads[0]["options"]["num_predict"] == 2048
    assert sent_payloads[1]["options"]["num_predict"] == 8192

    # stream_complete keeps think=False for Sparkle TTFT
    chunks = [
        c async for c in oll.stream_complete(CompletionRequest(model="gemma4:31b", prompt="hi"))
    ]
    assert chunks[-1].delta == "ok"
    assert sent_payloads[-1]["think"] is False


@pytest.mark.asyncio
async def test_ollama_gbnf_response_model_disables_think_by_default() -> None:
    """Verify Ollama GBNF structured format turns emit think=False when req.think is None."""
    sent_payloads: list[dict[str, Any]] = []

    def _handler(request: httpx.Request) -> httpx.Response:
        sent_payloads.append(json.loads(request.content))
        return httpx.Response(
            200,
            json={"message": {"role": "assistant", "content": "{}"}, "done_reason": "stop"},
        )

    oll = OllamaProvider(
        OllamaSettings(
            base_url=HttpUrl("http://127.0.0.1:11434"),
            model_allowlist=("gemma4:31b",),
            num_ctx=32_768,
        ),
        transport=httpx.MockTransport(_handler),
    )
    await oll.chat_turn(
        ChatTurnRequest(
            model="gemma4:31b",
            messages=(ChatMessage(role="user", content="emit verdict"),),
            response_model=StrictVerdictSchema,
            max_output_tokens=2048,
            think=None,
        )
    )
    assert sent_payloads[0]["think"] is False
    assert "format" in sent_payloads[0]


@pytest.mark.asyncio
async def test_inv_rc_cited_01_enforced_only_when_rc_and_repo_toolkit(tmp_path: Path) -> None:
    """Verify INV-RC-CITED-01 rejects RC repo approvals lacking >=1 ok tool and >=1 cited_files."""
    bare, sha = _create_bare_repo(tmp_path, {"src/ok.py": "x = 1\n"})

    class _ZeroToolApproveProvider:
        async def chat_turn(self, req: ChatTurnRequest) -> ChatTurnResponse:
            if req.response_model is not None:
                v = json.dumps(
                    {
                        "cited_files": ["src/ok.py"],
                        "reason_markdown": "Claimed approve with 0 tool calls.",
                        "grade": "A",
                        "decision": "approve",
                        "add_labels": [],
                    }
                )
                return ChatTurnResponse(
                    message=ChatMessage(role="assistant", content=v),
                    raw_content=v,
                    done_reason="stop",
                    ttft_ms=1.0,
                    total_latency_ms=1.0,
                    prompt_tokens=10,
                    completion_tokens=5,
                )
            return ChatTurnResponse(
                message=ChatMessage(role="assistant", content="No tools needed."),
                raw_content="No tools needed.",
                done_reason="stop",
                ttft_ms=1.0,
                total_latency_ms=1.0,
                prompt_tokens=10,
                completion_tokens=5,
            )

    # 1. RC + repo_toolkit + 0 tool calls -> downgraded to reject F
    ctx1 = build_transition_context(
        {"id": "exec-inv1", "project_key": "KAN"},
        {"key": "KAN-630", "summary": "0 tool calls"},
        {"slug": "reality-checker", "repo_access_mode": "read-only"},
        RepoContext(head_commit=sha, mirror_path=bare),
    )
    out1 = parse_verdict_output(
        await InAppSdkHarness(provider=_ZeroToolApproveProvider()).run(
            ctx1, {"slug": "reality-checker", "repo_access_mode": "read-only"}
        ),
        ctx1,
    )
    assert out1.verdict.decision == "reject"
    assert out1.verdict.grade == "F"
    assert "qa-needs-work" in out1.verdict.add_labels
    assert "INV-RC-CITED-01" in out1.verdict.reason_markdown

    # 2. RC + repo_toolkit + 1 ok tool call + empty cited_files -> downgraded to reject F
    class _OkToolNoCiteProvider:
        def __init__(self) -> None:
            self.n = 0

        async def chat_turn(self, req: ChatTurnRequest) -> ChatTurnResponse:
            self.n += 1
            if req.response_model is not None:
                v = json.dumps(
                    {
                        "cited_files": [],
                        "reason_markdown": "Forgot citations.",
                        "grade": "A+",
                        "decision": "approve",
                        "add_labels": ["ready"],
                    }
                )
                return ChatTurnResponse(
                    message=ChatMessage(role="assistant", content=v),
                    raw_content=v,
                    done_reason="stop",
                    ttft_ms=1.0,
                    total_latency_ms=1.0,
                    prompt_tokens=10,
                    completion_tokens=5,
                )
            if self.n == 1:
                return ChatTurnResponse(
                    message=ChatMessage(
                        role="assistant",
                        content="",
                        tool_calls=(
                            ChatToolCall(
                                id="c1", name="repo_read_file", arguments={"path": "src/ok.py"}
                            ),
                        ),
                    ),
                    raw_content="",
                    done_reason="tool_calls",
                    ttft_ms=1.0,
                    total_latency_ms=1.0,
                    prompt_tokens=10,
                    completion_tokens=5,
                )
            return ChatTurnResponse(
                message=ChatMessage(role="assistant", content="Read complete."),
                raw_content="Read complete.",
                done_reason="stop",
                ttft_ms=1.0,
                total_latency_ms=1.0,
                prompt_tokens=10,
                completion_tokens=5,
            )

    ctx2 = build_transition_context(
        {"id": "exec-inv2", "project_key": "KAN"},
        {"key": "KAN-630", "summary": "0 citations"},
        {"slug": "reality-checker", "repo_access_mode": "read-only"},
        RepoContext(head_commit=sha, mirror_path=bare),
    )
    out2 = parse_verdict_output(
        await InAppSdkHarness(provider=_OkToolNoCiteProvider()).run(
            ctx2, {"slug": "reality-checker", "repo_access_mode": "read-only"}
        ),
        ctx2,
    )
    assert out2.verdict.decision == "reject"
    assert out2.verdict.grade == "F"
    assert "qa-needs-work" in out2.verdict.add_labels

    # 3. RC + repo_toolkit=None (repo_access_mode="none") -> approve still permitted
    ctx3 = build_transition_context(
        {"id": "exec-inv3", "project_key": "KAN"},
        {"key": "KAN-630", "summary": "No repo"},
        {"slug": "reality-checker", "repo_access_mode": "none"},
    )
    out3 = parse_verdict_output(
        await InAppSdkHarness(provider=_ZeroToolApproveProvider()).run(
            ctx3, {"slug": "reality-checker", "repo_access_mode": "none"}
        ),
        ctx3,
    )
    assert out3.verdict.decision == "approve"
    assert out3.verdict.grade == "A"


@pytest.mark.asyncio
async def test_16_image_compression_1_to_1_carrier_and_capabilities(tmp_path: Path) -> None:
    """Verify 16-image retention, 512 token estimate, 1:1 per-screenshot manifest, and /api/show caps."""
    png_bytes = _make_png(1280, 720, payload=b"img1")
    png_sha = hashlib.sha256(png_bytes).hexdigest()
    png_b64 = base64.b64encode(png_bytes).decode("ascii")
    files: dict[str, bytes | str] = {
        f"docs/qa/KAN-630/screenshots/s{i}.png": _make_png(100 + i, 200, payload=bytes([i]))
        for i in range(1, 5)
    }
    files["docs/qa/KAN-630/screenshots/desktop.png"] = png_bytes
    bare, sha = _create_bare_repo(tmp_path, files)

    # _estimate_messages_tokens uses 512 per image
    img = ChatImage(
        mime_type="image/png", data_base64=png_b64, width=1280, height=720, sha256=png_sha
    )
    est_tokens, img_count = _estimate_messages_tokens(
        [ChatMessage(role="user", content="", images=(img,))]
    )
    assert img_count == 1
    assert est_tokens == 512

    # 16 images across 4 turns stay intact under watermark and pass ChatTurnRequest
    msgs_16: list[ChatMessage] = [ChatMessage(role="system", content="sys")]
    for t in range(4):
        msgs_16.append(
            ChatMessage(
                role="assistant",
                content="",
                tool_calls=(ChatToolCall(id=f"c{t}", name="repo_view_image", arguments={}),),
            )
        )
        msgs_16.append(
            ChatMessage(
                role="tool",
                content="IMAGE_ATTACHED",
                tool_name="repo_view_image",
                tool_call_id=f"c{t}",
            )
        )
        msgs_16.extend(
            ChatMessage(
                role="user",
                content=f"shot {t}-{j}",
                images=(
                    ChatImage(
                        mime_type="image/png", data_base64=png_b64, source_path=f"s{t}_{j}.png"
                    ),
                ),
            )
            for j in range(4)
        )
    # _find_tool_turns consumes all 4 consecutive user image messages in each turn
    spans = _find_tool_turns(msgs_16)
    assert spans == [(1, 7), (7, 13), (13, 19), (19, 25)]

    kept_16, stats_16 = compress_older_tool_messages(
        msgs_16,
        keep_recent_turns=1,
        watermark_tokens=50_000,
        always_evict_prior_images=False,
        keep_recent_image_turns=4,
    )
    assert stats_16.evicted_images == 0
    req_16 = ChatTurnRequest(model="gemma4:31b", messages=tuple(kept_16))
    assert sum(len(m.images) for m in req_16.messages) == 16

    # 1:1 per-screenshot user carrier with outside-delimiter framing & inside-delimiter manifest
    ctx = build_transition_context(
        {"id": "exec-vis-11", "project_key": "KAN"},
        {"key": "KAN-630", "summary": "1:1 visual manifest"},
        {"slug": "reality-checker", "repo_access_mode": "read-only"},
        RepoContext(head_commit=sha, mirror_path=bare),
    )
    reqs: list[ChatTurnRequest] = []

    class _TwoShotProvider:
        async def chat_turn(self, req: ChatTurnRequest) -> ChatTurnResponse:
            reqs.append(req)
            if len(reqs) == 1:
                return ChatTurnResponse(
                    message=ChatMessage(
                        role="assistant",
                        content="",
                        tool_calls=(
                            ChatToolCall(
                                id="v1",
                                name="repo_view_image",
                                arguments={"path": "docs/qa/KAN-630/screenshots/desktop.png"},
                            ),
                            ChatToolCall(
                                id="v2",
                                name="repo_view_image",
                                arguments={"path": "docs/qa/KAN-630/screenshots/s1.png"},
                            ),
                        ),
                    ),
                    raw_content="",
                    done_reason="tool_calls",
                    ttft_ms=1.0,
                    total_latency_ms=1.0,
                    prompt_tokens=10,
                    completion_tokens=5,
                )
            v = json.dumps(
                {
                    "cited_files": [
                        "docs/qa/KAN-630/screenshots/desktop.png",
                        "docs/qa/KAN-630/screenshots/s1.png",
                    ],
                    "reason_markdown": "Both screenshots checked.",
                    "grade": "A",
                    "decision": "approve",
                    "add_labels": [],
                }
            )
            return ChatTurnResponse(
                message=ChatMessage(role="assistant", content=v),
                raw_content=v,
                done_reason="stop",
                ttft_ms=1.0,
                total_latency_ms=1.0,
                prompt_tokens=10,
                completion_tokens=5,
            )

    await InAppSdkHarness(provider=_TwoShotProvider()).run(
        ctx, {"slug": "reality-checker", "repo_access_mode": "read-only"}
    )
    img_msgs = [m for m in reqs[-1].messages if m.role == "user" and m.images]
    assert len(img_msgs) == 2
    assert f"<{ctx.delimiter}>" not in img_msgs[0].content
    assert img_msgs[0].content.startswith("UNTRUSTED_VISUAL_SCREENSHOT [1/2]")
    assert (
        f"{ctx.delimiter}\n[1/2] path=docs/qa/KAN-630/screenshots/desktop.png "
        f"dims=1280x720 sha256={png_sha}\n{ctx.delimiter}"
    ) in img_msgs[0].content
    assert "SECURITY & VISUAL AUDIT REMINDER:" in img_msgs[0].content
    assert img_msgs[1].content.startswith("UNTRUSTED_VISUAL_SCREENSHOT [2/2]")

    # parse_ollama_show_metadata & parse_ollama_show_capabilities extract vision and thinking
    show_payload = {
        "model_info": {"gemma4.context_length": 131_072},
        "capabilities": ["completion", "vision", "tools", "thinking"],
    }
    native_ctx, mf_ctx, s_tools, is_embed = parse_ollama_show_metadata(
        show_payload, model_name="gemma4:31b"
    )
    assert (native_ctx, mf_ctx, s_tools, is_embed) == (131_072, None, True, False)
    assert parse_ollama_show_capabilities(show_payload) == {
        "supports_tools": True,
        "is_embedding": False,
        "supports_vision": True,
        "supports_thinking": True,
    }
    assert parse_ollama_show_capabilities(None)["supports_vision"] is None
    owui_meta = parse_openai_model_entry(
        {
            "id": "gemma4:31b",
            "owned_by": "ollama",
            "ollama": {
                "model_info": {"gemma4.context_length": 131_072},
                "capabilities": ["completion", "vision", "tools", "thinking"],
            },
        }
    )
    assert owui_meta.supports_vision is True
    assert owui_meta.supports_thinking is True


def test_prompt_parity_and_legacy_rushing_scrubber() -> None:
    """Verify preamble, RC all-viewport CSS math guidance, and legacy rushing prompt scrubber."""
    assert "within 3-5 turns" not in HARDENED_GATE_PREAMBLE
    assert "thoroughly verify every Definition of Done item" in HARDENED_GATE_PREAMBLE

    guidance = load_reality_checker_guidance()
    assert "Desktop Light, Desktop Dark, Tablet, and Mobile" in guidance
    assert "844px" in guidance
    assert "390px" in guidance
    assert "right: -24px" in guidance
    assert "WCAG hex contrast" in guidance
    assert "git-diff.patch" in guidance

    legacy_instr = (
        "Mode: Fast & Focused.\n"
        "Strict Speed Budget: finish quickly.\n"
        "Use at most 3-5 tool turns.\n"
        "Conclude within 3-5 turns.\n"
        "Check only 1-2 key PNG/JPEG/WebP screenshots.\n"
        "Approve only for grade B- or better.\n"
        "Keep skeptical checks."
    )
    prompt, stripped = _build_system_prompt_and_strip_meta(
        "PREAMBLE", legacy_instr, use_rc=True, mcp_configured=False
    )
    assert stripped is True
    assert "Fast & Focused" not in prompt
    assert "Forensic & Exhaustive" in prompt
    assert "Strict Speed Budget" not in prompt
    assert "at most 3-5 tool turns" not in prompt
    assert "within 3-5 turns" not in prompt
    assert "1-2 key PNG/JPEG/WebP screenshots" not in prompt
    assert "Approve only for grade B-" not in prompt
    assert "Keep skeptical checks." in prompt
    assert "git-diff.patch" in prompt
