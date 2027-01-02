# Copyright 2026 Kanban Platform Contributors
# Apache-2.0 License. See LICENSE for details.
# ruff: noqa: E501, D103, SLF001, ASYNC221
"""Comprehensive tests for repo_view_image, passive raster inspection, and multimodal harness loop."""

from __future__ import annotations

import base64
import hashlib
import json
import struct
import subprocess
from typing import TYPE_CHECKING

import pytest

from agent.context.transition_context import RepoContext, build_transition_context
from agent.harnesses.in_app_sdk import (
    HARDENED_GATE_PREAMBLE,
    MAX_IMAGES_PER_RUN,
    MAX_IMAGES_PER_TURN,
    MAX_TOTAL_IMAGE_BYTES,
    InAppSdkHarness,
    load_reality_checker_guidance,
)
from agent.providers.base import (
    ChatMessage,
    ChatToolCall,
    ChatTurnRequest,
    ChatTurnResponse,
)
from agent.testing.fixtures import (
    Cassette,
    CassetteMatcher,
    CassetteToolCall,
    CassetteToolInvocation,
    FixtureLLMProvider,
)
from agent.tools.repo_path_guard import (
    CODE_REPO_FILE_NOT_FOUND,
    CODE_REPO_IMAGE_UNSUPPORTED,
    CODE_REPO_PATH_INVALID,
    CODE_REPO_SECRET_PATH_DENIED,
    RepoToolPolicyError,
)
from agent.tools.repo_tools import (
    MAX_IMAGE_DIMENSION,
    MAX_IMAGE_PIXELS,
    MAX_IMAGE_READ_BYTES,
    BareGitRepoToolkit,
    _inspect_raster_image,
)
from agent.tools.schemas import REPO_TOOL_DEFINITIONS, validate_tool_args

if TYPE_CHECKING:
    from pathlib import Path


@pytest.fixture(autouse=True)
def _allow_tmp_git_mirrors(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    """Permit tmp_path bare git mirrors under STOR-03 containment in tests (KAN-958)."""
    monkeypatch.setenv("KB_GIT_MIRRORS_DIR", str(tmp_path))


def _make_png(width: int, height: int, *, payload: bytes = b"idat") -> bytes:
    ihdr = struct.pack(">IIBBBBB", width, height, 8, 2, 0, 0, 0)
    return (
        b"\x89PNG\r\n\x1a\n"
        + struct.pack(">I", len(ihdr))
        + b"IHDR"
        + ihdr
        + b"\x00\x00\x00\x00"
        + payload
    )


def _make_jpeg(width: int, height: int, *, marker: int = 0xC0) -> bytes:
    app0 = b"\xff\xe0\x00\x10JFIF\x00\x01\x01\x00\x00\x01\x00\x01\x00\x00"
    sof_body = struct.pack(">BHHB", 8, height, width, 3) + b"\x01\x11\x00" * 3
    sof = bytes([0xFF, marker]) + struct.pack(">H", len(sof_body) + 2) + sof_body
    sos = b"\xff\xda\x00\x08\x01\x01\x00\x00\x3f\x00"
    return b"\xff\xd8" + app0 + sof + sos + b"\x00" + b"\xff\xd9"


def _make_webp_vp8(width: int, height: int) -> bytes:
    vp8_payload = b"\x00\x00\x00\x9d\x01\x2a" + struct.pack("<HH", width, height) + b"\x00" * 8
    riff_body = b"WEBP" + b"VP8 " + struct.pack("<I", len(vp8_payload)) + vp8_payload
    return b"RIFF" + struct.pack("<I", len(riff_body)) + riff_body


def _make_webp_vp8l(width: int, height: int) -> bytes:
    bits = ((width - 1) & 0x3FFF) | (((height - 1) & 0x3FFF) << 14)
    vp8l_payload = b"\x2f" + struct.pack("<I", bits) + b"\x00" * 8
    riff_body = b"WEBP" + b"VP8L" + struct.pack("<I", len(vp8l_payload)) + vp8l_payload
    return b"RIFF" + struct.pack("<I", len(riff_body)) + riff_body


def _make_webp_vp8x(width: int, height: int) -> bytes:
    w_bytes = (width - 1).to_bytes(3, "little")
    h_bytes = (height - 1).to_bytes(3, "little")
    vp8x_payload = b"\x00\x00\x00\x00" + w_bytes + h_bytes
    riff_body = b"WEBP" + b"VP8X" + struct.pack("<I", len(vp8x_payload)) + vp8x_payload
    return b"RIFF" + struct.pack("<I", len(riff_body)) + riff_body


@pytest.fixture
def bare_image_repo(tmp_path: Path) -> tuple[Path, str]:
    """Create a bare git mirror containing raster images and hostile fixtures."""
    work = tmp_path / "work"
    work.mkdir()

    def run_git(*args: str) -> str:
        res = subprocess.run(
            ["git", *args],
            cwd=work,
            check=True,
            capture_output=True,
            text=True,
        )
        return res.stdout.strip()

    run_git("init")
    run_git("config", "user.name", "Test")
    run_git("config", "user.email", "test@example.com")
    run_git("config", "commit.gpgsign", "false")

    shots = work / "docs" / "qa" / "KAN-562" / "screenshots"
    shots.mkdir(parents=True)

    (shots / "desktop.png").write_bytes(_make_png(1280, 720))
    (shots / "mobile.JPG").write_bytes(_make_jpeg(390, 844))
    (shots / "tablet.jpeg").write_bytes(_make_jpeg(768, 1024, marker=0xC2))
    (shots / "vp8.webp").write_bytes(_make_webp_vp8(640, 480))
    (shots / "vp8l.webp").write_bytes(_make_webp_vp8l(800, 600))
    (shots / "vp8x.webp").write_bytes(_make_webp_vp8x(1024, 768))
    (shots / "shot1.png").write_bytes(_make_png(100, 100, payload=b"1"))
    (shots / "shot2.png").write_bytes(_make_png(101, 100, payload=b"2"))
    (shots / "shot3.png").write_bytes(_make_png(102, 100, payload=b"3"))
    (shots / "shot4.png").write_bytes(_make_png(103, 100, payload=b"4"))
    (shots / "shot5.png").write_bytes(_make_png(104, 100, payload=b"5"))
    (shots / "shot6.png").write_bytes(_make_png(105, 100, payload=b"6"))
    (shots / "shot7.png").write_bytes(_make_png(106, 100, payload=b"7"))
    (shots / "big_ok.png").write_bytes(_make_png(200, 200, payload=b"x" * 1_600_000))
    (shots / "oversized.png").write_bytes(
        _make_png(200, 200, payload=b"x" * (MAX_IMAGE_READ_BYTES + 10))
    )
    (shots / "bomb.png").write_bytes(_make_png(65535, 65535))
    (shots / "pixel_bomb.png").write_bytes(_make_png(4097, 4097))
    (shots / "zero_dim.png").write_bytes(_make_png(0, 100))
    (shots / "diagram.svg").write_text(
        "<svg xmlns='http://www.w3.org/2000/svg'/>", encoding="utf-8"
    )
    (shots / "polyglot.png").write_text(
        "  <!DOCTYPE html><html><script>alert(1)</script></html>", encoding="utf-8"
    )
    (shots / "xml_fake.jpg").write_text("<?xml version='1.0'?><svg/>", encoding="utf-8")
    (shots / "bad_magic.png").write_bytes(b"NOT_A_PNG_HEADER_AT_ALL_00000000")
    (shots / "bad_ext.bmp").write_bytes(b"BM" + b"\x00" * 40)
    (work / ".env.png").write_bytes(_make_png(10, 10))
    (work / "secrets.png").write_bytes(_make_png(10, 10))
    (shots / "link.png").symlink_to("desktop.png")

    run_git("add", ".")
    run_git("commit", "-m", "Add image fixtures")
    sha = run_git("rev-parse", "HEAD")

    mirror = tmp_path / "mirror.git"
    subprocess.run(
        ["git", "clone", "--bare", str(work), str(mirror)], check=True, capture_output=True
    )
    return mirror, sha


async def test_repo_view_image_valid_formats(bare_image_repo: tuple[Path, str]) -> None:
    kit = BareGitRepoToolkit(*bare_image_repo)

    png_res = await kit.repo_view_image("docs/qa/KAN-562/screenshots/desktop.png")
    assert png_res.mime_type == "image/png"
    assert (png_res.width, png_res.height) == (1280, 720)
    assert png_res.sha256 == hashlib.sha256(png_res.data).hexdigest()

    jpg_res = await kit.repo_view_image("./docs/qa/KAN-562/screenshots/mobile.JPG")
    assert jpg_res.path == "docs/qa/KAN-562/screenshots/mobile.JPG"
    assert jpg_res.mime_type == "image/jpeg"
    assert (jpg_res.width, jpg_res.height) == (390, 844)

    prog_res = await kit.repo_view_image("docs/qa/KAN-562/screenshots/tablet.jpeg")
    assert prog_res.mime_type == "image/jpeg"
    assert (prog_res.width, prog_res.height) == (768, 1024)

    for name, dims in [
        ("vp8.webp", (640, 480)),
        ("vp8l.webp", (800, 600)),
        ("vp8x.webp", (1024, 768)),
    ]:
        w_res = await kit.repo_view_image(f"docs/qa/KAN-562/screenshots/{name}")
        assert w_res.mime_type == "image/webp"
        assert (w_res.width, w_res.height) == dims


async def test_repo_view_image_security_rejections(bare_image_repo: tuple[Path, str]) -> None:
    kit = BareGitRepoToolkit(*bare_image_repo)

    with pytest.raises(RepoToolPolicyError) as exc_empty:
        await kit.repo_view_image("")
    assert exc_empty.value.code == CODE_REPO_PATH_INVALID

    for secret_path in (".env.png", "secrets.png"):
        with pytest.raises(RepoToolPolicyError) as exc_sec:
            await kit.repo_view_image(secret_path)
        assert exc_sec.value.code == CODE_REPO_SECRET_PATH_DENIED

    with pytest.raises(RepoToolPolicyError) as exc_sym:
        await kit.repo_view_image("docs/qa/KAN-562/screenshots/link.png")
    assert exc_sym.value.code == CODE_REPO_PATH_INVALID

    with pytest.raises(RepoToolPolicyError) as exc_dir:
        await kit.repo_view_image("docs/qa/KAN-562/screenshots")
    assert exc_dir.value.code == CODE_REPO_PATH_INVALID

    with pytest.raises(RepoToolPolicyError) as exc_missing:
        await kit.repo_view_image("docs/qa/KAN-562/screenshots/missing.png")
    assert exc_missing.value.code == CODE_REPO_FILE_NOT_FOUND

    for bad_path in (
        "docs/qa/KAN-562/screenshots/diagram.svg",
        "docs/qa/KAN-562/screenshots/polyglot.png",
        "docs/qa/KAN-562/screenshots/xml_fake.jpg",
        "docs/qa/KAN-562/screenshots/bad_magic.png",
        "docs/qa/KAN-562/screenshots/bad_ext.bmp",
        "docs/qa/KAN-562/screenshots/oversized.png",
        "docs/qa/KAN-562/screenshots/bomb.png",
        "docs/qa/KAN-562/screenshots/pixel_bomb.png",
        "docs/qa/KAN-562/screenshots/zero_dim.png",
    ):
        with pytest.raises(RepoToolPolicyError) as exc_img:
            await kit.repo_view_image(bad_path)
        assert exc_img.value.code == CODE_REPO_IMAGE_UNSUPPORTED, bad_path


def test_inspect_raster_image_edge_cases() -> None:
    # Truncated / malformed JPEG and WebP cases
    for name, blob in [
        ("a.svgz", b"<svg/>"),
        ("a.png", b"<svg/>"),
        ("a.jpg", b"\xff\xd8\xff\x00"),  # missing EOI
        ("a.jpg", b"\xff\xd8\xff\xe0\x00\x01\xff\xd9"),  # seg_len < 2
        ("a.jpg", b"\xff\xd8\xff\xc0\x00\x04\x08\xff\xd9"),  # truncated SOF
        ("a.jpg", b"\xff\xd8\xff\xd9"),  # no SOF marker
        ("a.jpg", b"\xff\xd8\xff\x01\xff\xda\x00\x02\xff\xd9"),  # TEM + SOS without SOF
        ("a.jpg", b"\xff\xd8\xff\xff\xfe\x00\x02\xff\xd9"),  # fill 0xFF + COM + EOI
        ("a.jpg", b"\xff\xd8\xff\x12\x34\xff\xd9"),  # non-marker byte after SOI
        ("a.jpg", b"\xff\xd8\xff\xe0\x00\x10\xff\xd9"),  # truncated pos+2 / seg_len > n
        ("a.webp", b"RIFF\x00\x00\x00\x00WEBP" + b"VP8 " + b"\x00" * 18),  # bad VP8 sig
        ("a.webp", b"RIFF\x00\x00\x00\x00WEBP" + b"VP8L" + b"\x00" * 18),  # bad VP8L sig
        ("a.webp", b"RIFF\x00\x00\x00\x00WEBP" + b"XXXX" + b"\x00" * 18),  # unknown chunk
        ("a.webp", b"RIFF\x00\x00\x00\x00WEBP"),  # < 30 bytes
    ]:
        with pytest.raises(RepoToolPolicyError) as exc:
            _inspect_raster_image(blob, name)
        assert exc.value.code == CODE_REPO_IMAGE_UNSUPPORTED

    # Boundary valid image (MAX_IMAGE_DIMENSION x 1 -> <= MAX_IMAGE_PIXELS)
    mime, w, h = _inspect_raster_image(_make_png(MAX_IMAGE_DIMENSION, 1), "edge.png")
    assert (mime, w, h) == ("image/png", MAX_IMAGE_DIMENSION, 1)
    assert MAX_IMAGE_PIXELS == 16_777_216


def test_repo_view_image_schema_validation() -> None:
    assert any(t.name == "repo_view_image" for t in REPO_TOOL_DEFINITIONS)
    assert validate_tool_args("repo_view_image", {"path": "docs/a.png"}) == {"path": "docs/a.png"}
    with pytest.raises(RepoToolPolicyError):
        validate_tool_args("repo_view_image", {"path": "docs/a.png", "extra": 1})


class _CapturingToolProvider:
    def __init__(self, turns: list[ChatTurnResponse]) -> None:
        self._turns = list(turns)
        self.requests: list[ChatTurnRequest] = []

    async def chat_turn(self, req: ChatTurnRequest) -> ChatTurnResponse:
        self.requests.append(req)
        return self._turns.pop(0)


def _turn_resp(*, calls: tuple[ChatToolCall, ...] = (), content: str = "") -> ChatTurnResponse:
    return ChatTurnResponse(
        message=ChatMessage(role="assistant", content=content, tool_calls=calls),
        raw_content=content,
        done_reason="stop",
        ttft_ms=1.0,
        total_latency_ms=2.0,
        prompt_tokens=10,
        completion_tokens=5,
    )


async def test_harness_repo_view_image_dedup_budgets_and_hygiene(
    bare_image_repo: tuple[Path, str],
) -> None:
    mirror, sha = bare_image_repo
    assert "repo_view_image" in HARDENED_GATE_PREAMBLE
    assert "UNTRUSTED VISUAL DATA" in HARDENED_GATE_PREAMBLE
    assert "repo_view_image" in load_reality_checker_guidance()
    assert "UNTRUSTED VISUAL DATA" in load_reality_checker_guidance()

    ctx = build_transition_context(
        execution={"id": "e1", "project_key": "KAN"},
        issue={"key": "KAN-562", "summary": "Test vision"},
        agent_def={"slug": "rc", "repo_access_mode": "read-only"},
        repo_context=RepoContext(mount_path=str(mirror), mirror_path=str(mirror), head_commit=sha),
    )

    # Turn 1: attach 4 images + 1 duplicate path + 1 over-per-turn (5th) + 1 policy error
    # Turn 2: attach 2 more images (reaching MAX_IMAGES_PER_RUN=6) + 1 over-per-run (7th)
    # Turn 3: no tool calls -> final verdict turn
    verdict_json = json.dumps(
        {
            "decision": "approve",
            "reason_markdown": "Screenshots verified",
            "grade": "A",
            "nonce": ctx.verdict_nonce,
        }
    )
    provider = _CapturingToolProvider(
        [
            _turn_resp(
                calls=(
                    ChatToolCall(
                        id="c1",
                        name="repo_view_image",
                        arguments={"path": "docs/qa/KAN-562/screenshots/shot1.png"},
                    ),
                    ChatToolCall(
                        id="c2",
                        name="repo_view_image",
                        arguments={"path": "./docs/qa/KAN-562/screenshots/shot1.png"},
                    ),
                    ChatToolCall(
                        id="c3",
                        name="repo_view_image",
                        arguments={"path": "docs/qa/KAN-562/screenshots/shot2.png"},
                    ),
                    ChatToolCall(
                        id="c4",
                        name="repo_view_image",
                        arguments={"path": "docs/qa/KAN-562/screenshots/shot3.png"},
                    ),
                    ChatToolCall(
                        id="c5",
                        name="repo_view_image",
                        arguments={"path": "docs/qa/KAN-562/screenshots/shot4.png"},
                    ),
                    ChatToolCall(
                        id="c6",
                        name="repo_view_image",
                        arguments={"path": "docs/qa/KAN-562/screenshots/shot5.png"},
                    ),
                    ChatToolCall(
                        id="c7",
                        name="repo_view_image",
                        arguments={"path": "docs/qa/KAN-562/screenshots/diagram.svg"},
                    ),
                )
            ),
            _turn_resp(
                calls=(
                    ChatToolCall(
                        id="c8",
                        name="repo_view_image",
                        arguments={"path": "docs/qa/KAN-562/screenshots/shot5.png"},
                    ),
                    ChatToolCall(
                        id="c9",
                        name="repo_view_image",
                        arguments={"path": "docs/qa/KAN-562/screenshots/shot6.png"},
                    ),
                    ChatToolCall(
                        id="c10",
                        name="repo_view_image",
                        arguments={"path": "docs/qa/KAN-562/screenshots/shot7.png"},
                    ),
                )
            ),
            _turn_resp(calls=(), content=""),
            _turn_resp(calls=(), content=verdict_json),
        ]
    )

    harness = InAppSdkHarness()
    out_bytes = await harness.run(
        ctx,
        {
            "slug": "rc",
            "repo_access_mode": "read-only",
            "model": "gemma4:31b",
            "num_ctx": 65_536,
            "provider": provider,
        },
    )
    assert json.loads(out_bytes)["decision"] == "approve"
    assert MAX_IMAGES_PER_TURN == 4
    assert MAX_IMAGES_PER_RUN == 16

    # Verify turn 2 received 4 1:1 user messages with 1 attached image each and outside-delimiter framing
    req2 = provider.requests[1]
    assert req2.num_ctx == 65_536
    user_img_msgs_t2 = [m for m in req2.messages if m.role == "user" and m.images]
    assert len(user_img_msgs_t2) == 4
    assert all(len(m.images) == 1 for m in user_img_msgs_t2)
    assert f"<{ctx.delimiter}>" not in user_img_msgs_t2[0].content
    assert ctx.delimiter in user_img_msgs_t2[0].content
    assert "UNTRUSTED_VISUAL_SCREENSHOT [1/4]" in user_img_msgs_t2[0].content
    assert "UNTRUSTED_VISUAL_SCREENSHOT [4/4]" in user_img_msgs_t2[3].content

    tool_msgs_t2 = [m for m in req2.messages if m.role == "tool"]
    assert any(
        "[IMAGE_ALREADY_ATTACHED path=docs/qa/KAN-562/screenshots/shot1.png]" in m.content
        for m in tool_msgs_t2
    )
    assert any("[IMAGE_BUDGET_EXHAUSTED: limit reached]" in m.content for m in tool_msgs_t2)
    assert any("TOOL_ERROR REPO_IMAGE_UNSUPPORTED" in m.content for m in tool_msgs_t2)

    # Verify turn 3 retains Turn 1's 4 images and Turn 2's 3 images (7 <= 16) under watermark
    req3 = provider.requests[2]
    all_images = [img for m in req3.messages for img in m.images]
    assert len(all_images) == 7
    assert all("UNTRUSTED_VISUAL_SCREENSHOT" in m.content for m in req3.messages if m.images)

    # Verify trace hygiene: output_bytes == raw bytes for attached images, zero base64 in trace
    shot1_bytes = len(_make_png(100, 100, payload=b"1"))
    assert harness.last_tool_traces[0].output_bytes == shot1_bytes
    b64_sample = base64.b64encode(_make_png(100, 100, payload=b"1")).decode("ascii")
    for tr in harness.last_tool_traces:
        assert b64_sample not in json.dumps(tr.model_dump())


async def test_harness_total_image_bytes_cap(bare_image_repo: tuple[Path, str]) -> None:
    mirror, _sha = bare_image_repo
    # big_ok.png is ~1.6 MB -> 3 copies would exceed 6 MB only if >= 4 copies; use 4 copies (> 6 MB)
    # Wait: test total_image_bytes > MAX_TOTAL_IMAGE_BYTES across turns using big_ok + another path
    # Clone work to create 4 distinct >1.6MB images (4 * 1.6MB = 6.4MB > 6MB)
    work2 = mirror.parent / "work_bytes"
    subprocess.run(["git", "clone", str(mirror), str(work2)], check=True, capture_output=True)
    subprocess.run(["git", "config", "user.name", "T"], cwd=work2, check=True)
    subprocess.run(["git", "config", "user.email", "t@e.com"], cwd=work2, check=True)
    subprocess.run(["git", "config", "commit.gpgsign", "false"], cwd=work2, check=True)
    shots2 = work2 / "docs" / "qa" / "KAN-562" / "screenshots"
    for idx in range(4):
        (shots2 / f"huge_{idx}.png").write_bytes(
            _make_png(300, 300, payload=bytes([65 + idx]) * 4_300_000)
        )
    subprocess.run(["git", "add", "."], cwd=work2, check=True)
    subprocess.run(["git", "commit", "-m", "Add 4x4.3MB images"], cwd=work2, check=True)
    sha2 = subprocess.run(
        ["git", "rev-parse", "HEAD"], cwd=work2, check=True, capture_output=True, text=True
    ).stdout.strip()
    mirror2 = mirror.parent / "mirror2.git"
    subprocess.run(
        ["git", "clone", "--bare", str(work2), str(mirror2)], check=True, capture_output=True
    )

    ctx = build_transition_context(
        execution={"id": "e2", "project_key": "KAN"},
        issue={"key": "KAN-562", "summary": "Test bytes cap"},
        agent_def={"slug": "rc", "repo_access_mode": "read-only"},
        repo_context=RepoContext(
            mount_path=str(mirror2), mirror_path=str(mirror2), head_commit=sha2
        ),
    )
    verdict_json = json.dumps(
        {
            "decision": "approve",
            "reason_markdown": "Image budget cap behavior verified.",
            "nonce": ctx.verdict_nonce,
        }
    )
    provider = _CapturingToolProvider(
        [
            _turn_resp(
                calls=(
                    ChatToolCall(
                        id="h0",
                        name="repo_view_image",
                        arguments={"path": "docs/qa/KAN-562/screenshots/huge_0.png"},
                    ),
                    ChatToolCall(
                        id="h1",
                        name="repo_view_image",
                        arguments={"path": "docs/qa/KAN-562/screenshots/huge_1.png"},
                    ),
                    ChatToolCall(
                        id="h2",
                        name="repo_view_image",
                        arguments={"path": "docs/qa/KAN-562/screenshots/huge_2.png"},
                    ),
                )
            ),
            _turn_resp(
                calls=(
                    ChatToolCall(
                        id="h3",
                        name="repo_view_image",
                        arguments={"path": "docs/qa/KAN-562/screenshots/huge_3.png"},
                    ),
                )
            ),
            _turn_resp(calls=(), content=""),
            _turn_resp(calls=(), content=verdict_json),
        ]
    )
    harness = InAppSdkHarness()
    await harness.run(ctx, {"slug": "rc", "repo_access_mode": "read-only", "provider": provider})
    assert MAX_TOTAL_IMAGE_BYTES == 16 * 1024 * 1024
    # Turn 2 received 3 attached images (~12.9 MiB) from Turn 1; huge_3 in Turn 2 hit the 16 MiB cap
    req2 = provider.requests[1]
    assert sum(len(m.images) for m in req2.messages) == 3
    final_req = provider.requests[-1]
    # KAN-624: FINAL VERDICT TURN retains the most recent image turn (3 images) instead of blindfolding
    assert sum(len(m.images) for m in final_req.messages) == 3
    assert not any("[PRIOR_TURN_IMAGES_EVICTED" in m.content for m in final_req.messages)
    tool_msgs = [m for m in final_req.messages if m.role == "tool"]
    assert any("[IMAGE_BUDGET_EXHAUSTED: limit reached]" in m.content for m in tool_msgs)


async def test_harness_cassette_replay_repo_view_image(bare_image_repo: tuple[Path, str]) -> None:
    mirror, sha = bare_image_repo
    ctx = build_transition_context(
        execution={"id": "e3", "project_key": "KAN"},
        issue={"key": "KAN-562", "summary": "Test cassette replay"},
        agent_def={"slug": "rc", "repo_access_mode": "read-only"},
        repo_context=RepoContext(mount_path=str(mirror), mirror_path=str(mirror), head_commit=sha),
    )
    cas = Cassette(
        matcher=CassetteMatcher(agent_slug="rc"),
        tool_script=[
            CassetteToolCall(
                call=CassetteToolInvocation(
                    tool="repo_view_image",
                    args={"path": "docs/qa/KAN-562/screenshots/desktop.png"},
                )
            )
        ],
        final_verdict={
            "decision": "approve",
            "reason_markdown": "Cassette image replay verified.",
        },
    )
    harness = InAppSdkHarness(provider=FixtureLLMProvider([cas]))
    out = await harness.run(ctx, {"slug": "rc", "repo_access_mode": "read-only"})
    assert json.loads(out)["decision"] == "approve"
    assert harness.last_tool_traces[0].tool_name == "repo_view_image"
    assert harness.last_tool_traces[0].status == "ok"


async def test_harness_execute_view_image_without_repo_raises() -> None:
    harness = InAppSdkHarness()
    with pytest.raises(RepoToolPolicyError, match="repo access disabled"):
        await harness._execute_view_image_call(
            {"path": "a.png"},
            None,
            seen_image_paths=set(),
            images_loaded=0,
            total_image_bytes=0,
            turn_images=[],
        )


async def test_repo_view_image_cat_file_failure_and_stream_overflow(
    bare_image_repo: tuple[Path, str],
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    kit = BareGitRepoToolkit(*bare_image_repo)

    async def fake_git_fail_cat_p(*args: str) -> tuple[int, bytes, bytes]:
        if args[:2] == ("ls-tree", "--end-of-options"):
            return 0, b"100644 blob " + b"a" * 40 + b"\tdocs/a.png\n", b""
        if args[:2] == ("cat-file", "-s"):
            return 0, b"100\n", b""
        return 1, b"", b"corrupt object"

    monkeypatch.setattr(kit, "_exec_git", fake_git_fail_cat_p)
    with pytest.raises(RepoToolPolicyError) as exc_fail:
        await kit.repo_view_image("docs/a.png")
    assert exc_fail.value.code == CODE_REPO_FILE_NOT_FOUND

    async def fake_git_overflow(*args: str) -> tuple[int, bytes, bytes]:
        if args[:2] == ("ls-tree", "--end-of-options"):
            return 0, b"100644 blob " + b"a" * 40 + b"\tdocs/a.png\n", b""
        if args[:2] == ("cat-file", "-s"):
            return 0, b"100\n", b""
        return 0, b"x" * (MAX_IMAGE_READ_BYTES + 1), b""

    monkeypatch.setattr(kit, "_exec_git", fake_git_overflow)
    with pytest.raises(RepoToolPolicyError) as exc_over:
        await kit.repo_view_image("docs/a.png")
    assert exc_over.value.code == CODE_REPO_IMAGE_UNSUPPORTED

    # JPEG truncated before 2-byte length & marker without EOI
    with pytest.raises(RepoToolPolicyError):
        _inspect_raster_image(b"\xff\xd8\xff\xe0\xff\xd9", "short.jpg")
    with pytest.raises(RepoToolPolicyError):
        _inspect_raster_image(b"\xff\xd8\xff\xff\xff\xd9", "endff.jpg")
