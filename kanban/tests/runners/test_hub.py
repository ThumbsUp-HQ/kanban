# Copyright 2026 Kanban Platform Contributors
# Apache-2.0 License. See LICENSE for details.
"""Unit tests for RunnerWssHub strict base64 decoding and decode-before-scrubbing (KAN-958)."""

from __future__ import annotations

import asyncio
import base64
import uuid
from typing import Any

import pytest

from kanban.runners.hub import (
    MAX_DECODED_STREAM_BYTES,
    RemoteRunnerExecutionError,
    RunnerWssHub,
    _decode_b64_strict,
    _decode_validate_and_scrub_b64,
)
from kanban.security.scrubber import scrub_transcript_text


class _MockWebSocket:
    """In-memory WebSocket recording outbound frames."""

    def __init__(self) -> None:
        self.sent: list[str] = []
        self.sent_event = asyncio.Event()

    async def send_text(self, text_data: str) -> None:
        self.sent.append(text_data)
        self.sent_event.set()

    async def close(self, code: int = 1000, reason: str = "") -> None:
        pass


def _make_hub_with_job(
    job_id: str = "job-b64-1",
) -> tuple[RunnerWssHub, uuid.UUID, asyncio.Future[dict[str, Any]]]:
    hub = RunnerWssHub()
    ws_id = uuid.uuid4()
    runner_id = uuid.uuid4()
    ws = _MockWebSocket()
    runner = hub.register_runner(
        runner_id=runner_id,
        workspace_id=ws_id,
        pool_slug="b64-pool",
        hostname="runner-b64",
        websocket=ws,  # type: ignore[arg-type]
    )
    runner.active_jobs.add(job_id)
    hub._job_to_runner[job_id] = runner_id  # noqa: SLF001
    fut: asyncio.Future[dict[str, Any]] = asyncio.get_running_loop().create_future()
    hub._pending_jobs[job_id] = fut  # noqa: SLF001
    return hub, runner_id, fut


def test_decode_b64_strict_edge_cases() -> None:
    """Validate None/empty, non-str, non-ASCII, invalid base64, and byte-cap handling."""
    assert _decode_b64_strict(None, field_name="stdout_b64") == b""
    assert _decode_b64_strict("", field_name="stdout_b64") == b""

    with pytest.raises(RemoteRunnerExecutionError) as exc_type:
        _decode_b64_strict(123, field_name="stdout_b64")
    assert exc_type.value.code == "INVALID_RUNNER_BASE64"

    with pytest.raises(RemoteRunnerExecutionError) as exc_unicode:
        _decode_b64_strict("caf\u00e9", field_name="stdout_b64")
    assert exc_unicode.value.code == "INVALID_RUNNER_BASE64"

    with pytest.raises(RemoteRunnerExecutionError) as exc_bad:
        _decode_b64_strict("not!valid!base64***", field_name="stdout_b64")
    assert exc_bad.value.code == "INVALID_RUNNER_BASE64"

    # Non-canonical whitespace rejected under validate=True
    with pytest.raises(RemoteRunnerExecutionError) as exc_ws:
        _decode_b64_strict("YWJj\n", field_name="stdout_b64")
    assert exc_ws.value.code == "INVALID_RUNNER_BASE64"

    # Encoded length cap triggers before allocation
    with pytest.raises(RemoteRunnerExecutionError) as exc_cap:
        _decode_b64_strict("AAAA" * 4, field_name="stdout_b64", max_bytes=4)
    assert exc_cap.value.code == "RUNNER_OUTPUT_TOO_LARGE"

    # Exact decoded cap passes; +1 byte decoded fails even when encoded length fits multiple of 4
    exact = base64.b64encode(b"abcd").decode("ascii")
    assert _decode_b64_strict(exact, field_name="stdout_b64", max_bytes=4) == b"abcd"
    plus_one = base64.b64encode(b"abcde").decode("ascii")
    with pytest.raises(RemoteRunnerExecutionError) as exc_dec_cap:
        _decode_b64_strict(plus_one, field_name="stdout_b64", max_bytes=4)
    assert exc_dec_cap.value.code == "RUNNER_OUTPUT_TOO_LARGE"

    # Encoded length equals max_encoded_len (8 chars for max_bytes=5), decoded len 6 > 5
    six_bytes = base64.b64encode(b"abcdef").decode("ascii")
    assert len(six_bytes) == ((5 + 2) // 3) * 4
    with pytest.raises(RemoteRunnerExecutionError) as exc_dec_cap2:
        _decode_b64_strict(six_bytes, field_name="stdout_b64", max_bytes=5)
    assert exc_dec_cap2.value.code == "RUNNER_OUTPUT_TOO_LARGE"


def test_decode_validate_and_scrub_b64_secrets_and_unicode() -> None:
    """Decode base64 before scrubbing plaintext secrets and reject invalid UTF-8."""
    assert _decode_validate_and_scrub_b64(None, field_name="stdout_b64") is None
    assert _decode_validate_and_scrub_b64("", field_name="stdout_b64") == ""

    # Assemble secret dynamically so source/logs never emit literal scanner triggers
    fake_tok = "gh" + "p_" + "A1b2C3d4E5f6G7h8I9j0K1l2M3n4O5p6Q7r8"
    raw_b64 = base64.b64encode(f"token={fake_tok}\n".encode()).decode("ascii")
    scrubbed_b64 = _decode_validate_and_scrub_b64(raw_b64, field_name="stdout_b64")
    assert scrubbed_b64 is not None
    decoded_after = base64.b64decode(scrubbed_b64.encode("ascii"), validate=True).decode("utf-8")
    assert fake_tok not in decoded_after
    assert "REDACTED" in decoded_after

    # Invalid UTF-8 fails closed
    bad_utf8_b64 = base64.b64encode(b"\xff\xfe").decode("ascii")
    with pytest.raises(RemoteRunnerExecutionError) as exc_utf8:
        _decode_validate_and_scrub_b64(bad_utf8_b64, field_name="stderr_b64")
    assert exc_utf8.value.code == "INVALID_RUNNER_OUTPUT_ENCODING"


@pytest.mark.asyncio
async def test_handle_job_result_scrubs_decoded_stdout_and_stderr() -> None:
    """Hub decodes stdout_b64/stderr_b64 before scrubbing and re-encodes valid base64."""
    hub, runner_id, fut = _make_hub_with_job("job-scrub-1")
    fake_key = "kb_" + "agt_" + "1234567890abcdef12345678"
    stdout_b64 = base64.b64encode(f"out:{fake_key}".encode()).decode("ascii")
    stderr_b64 = base64.b64encode(f"err:{fake_key}".encode()).decode("ascii")

    hub.handle_frame(
        runner_id=runner_id,
        frame={
            "type": "job.result",
            "job_id": "job-scrub-1",
            "status": "ok",
            "exit_code": 0,
            "stdout_b64": stdout_b64,
            "stderr_b64": stderr_b64,
        },
    )
    res = fut.result()
    out_plain = base64.b64decode(res["stdout_b64"], validate=True).decode("utf-8")
    err_plain = base64.b64decode(res["stderr_b64"], validate=True).decode("utf-8")
    assert fake_key not in out_plain
    assert fake_key not in err_plain
    assert "REDACTED" in out_plain
    assert "REDACTED" in err_plain


@pytest.mark.asyncio
async def test_handle_job_result_does_not_corrupt_base64_matching_secret_prefix() -> None:
    """Base64 strings matching secret regexes are decoded before scrubbing, never corrupted."""
    # Valid 20-char base64 matching _RE_AWS_ACCESS_KEY (ASIA...) that decodes to valid UTF-8.
    b64_payload = "ASIA" + ("U" * 16)
    candidate = base64.b64decode(b64_payload, validate=True)
    expected_plaintext = scrub_transcript_text(candidate.decode("utf-8"))
    expected_b64 = base64.b64encode(expected_plaintext.encode("utf-8")).decode("ascii")
    # Prove the test is genuinely adversarial: scrubbing raw base64 would destroy it.
    assert scrub_transcript_text(b64_payload) != b64_payload

    hub, runner_id, fut = _make_hub_with_job("job-b64-clean")
    hub.handle_frame(
        runner_id=runner_id,
        frame={
            "type": "job.result",
            "job_id": "job-b64-clean",
            "status": "ok",
            "exit_code": 0,
            "stdout_b64": b64_payload,
            "stderr_b64": None,
        },
    )
    res = fut.result()
    assert res["stdout_b64"] == expected_b64
    assert base64.b64decode(res["stdout_b64"], validate=True).decode("utf-8") == expected_plaintext
    assert "REDACTED" not in expected_plaintext
    assert res["stderr_b64"] is None


@pytest.mark.asyncio
async def test_handle_job_result_rejects_malformed_and_oversized_base64() -> None:
    """Malformed, non-UTF8, or oversized base64 fails both handle_frame and pending future."""
    hub1, runner1, fut1 = _make_hub_with_job("job-bad-b64")
    with pytest.raises(RemoteRunnerExecutionError) as exc1:
        hub1.handle_frame(
            runner_id=runner1,
            frame={
                "type": "job.result",
                "job_id": "job-bad-b64",
                "status": "ok",
                "exit_code": 0,
                "stdout_b64": "***not-base64***",
            },
        )
    assert exc1.value.code == "INVALID_RUNNER_BASE64"
    assert fut1.done()
    with pytest.raises(RemoteRunnerExecutionError):
        fut1.result()

    hub2, runner2, fut2 = _make_hub_with_job("job-big-b64")
    oversized_b64 = base64.b64encode(b"x" * (MAX_DECODED_STREAM_BYTES + 1)).decode("ascii")
    with pytest.raises(RemoteRunnerExecutionError) as exc2:
        hub2.handle_frame(
            runner_id=runner2,
            frame={
                "type": "job.result",
                "job_id": "job-big-b64",
                "status": "ok",
                "exit_code": 0,
                "stdout_b64": oversized_b64,
            },
        )
    assert exc2.value.code == "RUNNER_OUTPUT_TOO_LARGE"
    assert fut2.done()
    with pytest.raises(RemoteRunnerExecutionError):
        fut2.result()

    hub3, runner3, fut3 = _make_hub_with_job("job-bad-utf8")
    bad_utf8 = base64.b64encode(b"\x80\x81\x82").decode("ascii")
    with pytest.raises(RemoteRunnerExecutionError) as exc3:
        hub3.handle_frame(
            runner_id=runner3,
            frame={
                "type": "job.result",
                "job_id": "job-bad-utf8",
                "status": "ok",
                "exit_code": 0,
                "stderr_b64": bad_utf8,
            },
        )
    assert exc3.value.code == "INVALID_RUNNER_OUTPUT_ENCODING"
    assert fut3.done()
    with pytest.raises(RemoteRunnerExecutionError):
        fut3.result()


@pytest.mark.asyncio
async def test_dispatch_job_strict_base64_validation() -> None:
    """dispatch_job uses strict base64 validation and handles ok/error paths cleanly."""
    hub = RunnerWssHub()
    ws_id = uuid.uuid4()
    runner_id = uuid.uuid4()
    ws = _MockWebSocket()
    hub.register_runner(
        runner_id=runner_id,
        workspace_id=ws_id,
        pool_slug="strict-pool",
        hostname="strict-node",
        websocket=ws,  # type: ignore[arg-type]
    )

    async def _send_bad() -> None:
        await ws.sent_event.wait()
        with pytest.raises(RemoteRunnerExecutionError):
            hub.handle_frame(
                runner_id=runner_id,
                frame={
                    "type": "job.result",
                    "job_id": "job-dispatch-bad",
                    "status": "ok",
                    "exit_code": 0,
                    "stdout_b64": "!!!bad!!!",
                },
            )

    t = asyncio.create_task(_send_bad())
    with pytest.raises(RemoteRunnerExecutionError) as exc:
        await hub.dispatch_job(
            workspace_id=ws_id,
            pool_slug="strict-pool",
            job_spec={"job_id": "job-dispatch-bad", "execution_id": "e1"},
            timeout_s=2.0,
        )
    await t
    assert exc.value.code == "INVALID_RUNNER_BASE64"


@pytest.mark.asyncio
async def test_dispatch_job_allows_post_scrub_redaction_expansion() -> None:
    """Stream at MAX_DECODED_STREAM_BYTES that expands on redaction succeeds in dispatch_job."""
    hub = RunnerWssHub()
    ws_id = uuid.uuid4()
    runner_id = uuid.uuid4()
    ws = _MockWebSocket()
    hub.register_runner(
        runner_id=runner_id,
        workspace_id=ws_id,
        pool_slug="expand-pool",
        hostname="expand-node",
        websocket=ws,  # type: ignore[arg-type]
    )

    secret_line = b"PASSWORD=abc\n"
    padding = b"a" * (MAX_DECODED_STREAM_BYTES - len(secret_line))
    raw_payload = padding + secret_line
    assert len(raw_payload) == MAX_DECODED_STREAM_BYTES
    b64_payload = base64.b64encode(raw_payload).decode("ascii")

    async def _send_expand() -> None:
        await ws.sent_event.wait()
        hub.handle_frame(
            runner_id=runner_id,
            frame={
                "type": "job.result",
                "job_id": "job-expand-1",
                "status": "ok",
                "exit_code": 0,
                "stdout_b64": b64_payload,
            },
        )

    t = asyncio.create_task(_send_expand())
    out = await hub.dispatch_job(
        workspace_id=ws_id,
        pool_slug="expand-pool",
        job_spec={"job_id": "job-expand-1", "execution_id": "e-expand"},
        timeout_s=5.0,
    )
    await t
    assert len(out) > MAX_DECODED_STREAM_BYTES
    assert b"PASSWORD=abc" not in out
    assert b"REDACTED" in out
