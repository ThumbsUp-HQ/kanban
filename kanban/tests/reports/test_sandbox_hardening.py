# Copyright 2026 Kanban Platform Contributors
# Apache-2.0 License. See LICENSE for details.
"""Hardening unit tests for kanban.reports.sandbox (KAN-965, SEC-OPSIO-001)."""

from __future__ import annotations

import asyncio
import io
import json
import os
import resource
import signal
import time
from typing import Any
from unittest.mock import patch

import pytest
from jinja2.exceptions import SecurityError, TemplateSyntaxError

from kanban.reports.presets import BUILTIN_REPORT_PRESETS
from kanban.reports.sandbox import (
    _RENDER_SEMAPHORES,
    MAX_CONCURRENT_RENDERS,
    MAX_PARAMETERS_DEPTH,
    MAX_PARAMETERS_NODES,
    MAX_PARAMETERS_SIZE_BYTES,
    MAX_TEMPLATE_AST_DEPTH,
    MAX_TEMPLATE_AST_NODES,
    MAX_TEMPLATE_SIZE_BYTES,
    ReportContext,
    ReportRenderBusyError,
    _apply_posix_rlimit,
    _get_render_semaphore,
    _raise_worker_failure,
    _run_subprocess_worker,
    _sanitize_error_detail,
    render_sandboxed_template_async,
    validate_json_payload_size,
    validate_template_syntax,
    validate_template_syntax_async,
)


def _ctx(parameters: dict[str, Any] | None = None) -> ReportContext:
    return ReportContext(
        workspace_name="HardenedWS",
        project_name="HardenedProj",
        project_key="HRD",
        parameters=parameters or {},
    )


async def test_weakkeydictionary_semaphore_per_event_loop() -> None:
    """Verify each event loop gets its own bounded semaphore stored via WeakKeyDictionary."""
    loop_a = asyncio.get_running_loop()
    sem_a1 = _get_render_semaphore(loop_a)
    sem_a2 = _get_render_semaphore(loop_a)
    assert sem_a1 is sem_a2
    assert sem_a1._value == MAX_CONCURRENT_RENDERS  # noqa: SLF001

    def _run_second_loop() -> tuple[int, int]:
        async def _inner() -> int:
            loop_b = asyncio.get_running_loop()
            sem_b = _get_render_semaphore(loop_b)
            assert loop_b in _RENDER_SEMAPHORES
            assert sem_b is not sem_a1
            return id(sem_b)

        return id(sem_a1), asyncio.run(_inner())

    id_a, id_b = await asyncio.to_thread(_run_second_loop)
    assert id_a != id_b


async def test_semaphore_saturation_raises_report_render_busy() -> None:
    """Verify saturated subprocess pool rejects excess callers without leaking permits."""
    sem = _get_render_semaphore()
    for _ in range(MAX_CONCURRENT_RENDERS):
        await sem.acquire()
    try:
        with pytest.raises(ReportRenderBusyError, match="currently busy"):
            await render_sandboxed_template_async(
                "Hello",
                _ctx(),
                queue_timeout_seconds=0.05,
            )
        # Task cancelled while waiting on semaphore acquire must not leak permits
        waiting_task = asyncio.create_task(
            render_sandboxed_template_async(
                "Hello",
                _ctx(),
                queue_timeout_seconds=5.0,
            )
        )
        await asyncio.sleep(0.02)
        waiting_task.cancel()
        with pytest.raises(asyncio.CancelledError):
            await waiting_task
        assert sem._value == 0  # noqa: SLF001
    finally:
        for _ in range(MAX_CONCURRENT_RENDERS):
            sem.release()
    assert sem._value == MAX_CONCURRENT_RENDERS  # noqa: SLF001


async def test_cancellation_kills_subprocess_process_group() -> None:
    """Verify asyncio.CancelledError kills the child process group and re-raises."""
    killed_pids: list[int] = []
    real_killpg = os.killpg

    def _spy_killpg(pgid: int, sig: int) -> None:
        if sig == signal.SIGKILL:
            killed_pids.append(pgid)
        real_killpg(pgid, sig)

    slow_template = (
        "{% for i in range(10000) %}{% for j in range(10000) %}"
        "{{ i }}{{ j }}{% endfor %}{% endfor %}"
    )
    with patch("kanban.reports.sandbox.os.killpg", side_effect=_spy_killpg):
        task = asyncio.create_task(
            render_sandboxed_template_async(slow_template, _ctx(), timeout_seconds=10.0)
        )
        await asyncio.sleep(0.15)
        task.cancel()
        with pytest.raises(asyncio.CancelledError):
            await task

    assert len(killed_pids) >= 1
    # Semaphore slot must have been released cleanly after cancellation
    sem = _get_render_semaphore()
    assert sem._value == MAX_CONCURRENT_RENDERS  # noqa: SLF001


def test_rlimit_fail_closed_on_oserror_valueerror_and_missing_attr(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Verify _apply_posix_rlimit fails closed on OSError, ValueError, and missing constants."""
    monkeypatch.setattr(resource, "getrlimit", lambda _r: (1024, 1024))

    def _raise_oserror(_r: int, _limits: tuple[int, int]) -> None:
        msg = "operation not permitted"
        raise OSError(msg)

    def _raise_valueerror(_r: int, _limits: tuple[int, int]) -> None:
        msg = "invalid limit"
        raise ValueError(msg)

    monkeypatch.setattr(resource, "setrlimit", _raise_oserror)
    with pytest.raises(RuntimeError, match="Failed to enforce sandbox resource limit RLIMIT_AS"):
        _apply_posix_rlimit("RLIMIT_AS", 1024)

    monkeypatch.setattr(resource, "setrlimit", _raise_valueerror)
    with pytest.raises(RuntimeError, match="Failed to enforce sandbox resource limit RLIMIT_CPU"):
        _apply_posix_rlimit("RLIMIT_CPU", 5)

    with pytest.raises(RuntimeError, match="is unavailable"):
        _apply_posix_rlimit("RLIMIT_DOES_NOT_EXIST", 10)


def test_rlimit_worker_exits_nonzero_on_failure(monkeypatch: pytest.MonkeyPatch) -> None:
    """Verify _run_subprocess_worker refuses to execute when rlimits fail."""
    monkeypatch.setattr(
        "kanban.reports.sandbox._set_sandbox_rlimits",
        lambda: (_ for _ in ()).throw(RuntimeError("cannot set limits")),
    )
    stderr = io.BytesIO()
    rc = _run_subprocess_worker(
        io.BytesIO(b'{"template_str":"ok","max_output_size":10,"context":{"issues":[]}}'),
        io.BytesIO(),
        stderr,
        apply_limits=True,
    )
    assert rc == 4
    payload = stderr.getvalue().decode("utf-8")
    assert "RuntimeError" in payload
    assert "cannot set limits" not in payload


def test_stderr_scrubbing_and_generic_runtime_errors() -> None:
    """Verify tracebacks, filesystem paths, and secrets are scrubbed from worker failures."""
    fake_tok = "ghp_" + ("Ab12" * 9)
    fake_dsn_pw = "Sup3r" + "SecretPass"
    fake_dsn = f"postgresql://admin:{fake_dsn_pw}@db.internal:5432/prod"
    raw_tb = (
        f"Traceback (most recent call last):\n"
        f'  File "/home/operator/app/kanban/reports/sandbox.py", line 42, in run\n'
        f"RuntimeError: leaked {fake_tok} and {fake_dsn}\n"
    ).encode()

    with pytest.raises(ValueError, match="failed with exit status 1") as exc_info:
        _raise_worker_failure(raw_tb, 1)
    msg = str(exc_info.value)
    assert "Traceback" not in msg
    assert "/home/operator" not in msg
    assert fake_tok not in msg
    assert fake_dsn_pw not in msg

    structured_rt = (
        "KANBAN_SANDBOX_ERROR:"
        + json.dumps(
            {
                "error_type": "RuntimeError",
                "detail": f"boom /var/lib/kanban/secret {fake_tok}",
            }
        )
        + "\n"
    ).encode()
    with pytest.raises(ValueError, match="Report rendering failed unexpectedly") as rt_exc:
        _raise_worker_failure(structured_rt, 2)
    assert "/var/lib/kanban" not in str(rt_exc.value)
    assert fake_tok not in str(rt_exc.value)

    structured_mem = (
        "KANBAN_SANDBOX_ERROR:"
        + json.dumps({"error_type": "MemoryError", "detail": f"oom {fake_tok}"})
        + "\n"
    ).encode()
    with pytest.raises(ValueError, match="memory cap") as mem_exc:
        _raise_worker_failure(structured_mem, 3)
    assert fake_tok not in str(mem_exc.value)

    structured_sec = (
        "KANBAN_SANDBOX_ERROR:"
        + json.dumps({"error_type": "SecurityError", "detail": f"bad /etc/passwd {fake_tok}"})
        + "\n"
    ).encode()
    with pytest.raises(SecurityError, match="violated security sandbox policy") as sec_exc:
        _raise_worker_failure(structured_sec, 2)
    assert "/etc/passwd" not in str(sec_exc.value)
    assert fake_tok not in str(sec_exc.value)

    assert _sanitize_error_detail("A" * 900, "fallback") == "A" * 500
    assert _sanitize_error_detail("", "fallback") == "fallback"
    assert _sanitize_error_detail("line1\nline2", "fallback") == "fallback"


def test_template_utf8_byte_cap_and_ast_bounds() -> None:
    """Verify UTF-8 byte cap, AST depth/node caps, and RecursionError handling."""
    # Multi-byte UTF-8 emojis: fewer chars than 131072, more bytes than 131072
    emoji_tpl = "\U0001f680" * 40_000  # 40k chars, 160k UTF-8 bytes
    assert len(emoji_tpl) < MAX_TEMPLATE_SIZE_BYTES
    assert len(emoji_tpl.encode("utf-8")) > MAX_TEMPLATE_SIZE_BYTES
    with pytest.raises(ValueError, match="exceeds maximum allowed cap"):
        validate_template_syntax(emoji_tpl)

    # All built-in presets must pass AST depth and node caps
    for preset in BUILTIN_REPORT_PRESETS:
        validate_template_syntax(preset["template_markdown"])

    # Deeply nested if blocks exceeding MAX_TEMPLATE_AST_DEPTH
    depth = MAX_TEMPLATE_AST_DEPTH + 10
    deep_tpl = ("{% if true %}" * depth) + "x" + ("{% endif %}" * depth)
    with pytest.raises(ValueError, match="AST nesting depth exceeds"):
        validate_template_syntax(deep_tpl)

    # Deeply nested parenthesized expression triggering RecursionError in parser
    rec_tpl = "{{ " + ("(" * 800) + "1" + (")" * 800) + " }}"
    with pytest.raises(ValueError, match="AST nesting depth exceeds"):
        validate_template_syntax(rec_tpl)

    # Wide template exceeding MAX_TEMPLATE_AST_NODES
    wide_tpl = "{% if a %}1{% endif %}" * (MAX_TEMPLATE_AST_NODES // 2 + 10)
    with pytest.raises(ValueError, match="AST node count exceeds"):
        validate_template_syntax(wide_tpl)

    # Invalid Jinja2 syntax raises TemplateSyntaxError
    with pytest.raises(TemplateSyntaxError):
        validate_template_syntax("{% for x in items %}")


async def test_validate_template_syntax_async_runs_off_event_loop() -> None:
    """Verify validate_template_syntax_async offloads env.parse to a worker thread."""
    # Oversized UTF-8 rejected fast before thread dispatch
    emoji_tpl = "\U0001f680" * 40_000
    with pytest.raises(ValueError, match="exceeds maximum allowed cap"):
        await validate_template_syntax_async(emoji_tpl)

    def _slow_validate(tpl: str, **_kw: object) -> None:
        time.sleep(0.12)
        assert tpl == "ok"

    ticks = 0

    async def _ticker() -> None:
        nonlocal ticks
        for _ in range(5):
            await asyncio.sleep(0.02)
            ticks += 1

    with patch("kanban.reports.sandbox.validate_template_syntax", side_effect=_slow_validate):
        await asyncio.gather(validate_template_syntax_async("ok"), _ticker())
    assert ticks >= 3


async def test_worker_ast_guard_catches_deep_and_recursive_templates() -> None:
    """Verify subprocess worker enforces AST bounds even when called directly."""
    deep_tpl = (
        ("{% if true %}" * (MAX_TEMPLATE_AST_DEPTH + 10))
        + "x"
        + ("{% endif %}" * (MAX_TEMPLATE_AST_DEPTH + 10))
    )
    payload = json.dumps(
        {"template_str": deep_tpl, "max_output_size": 1000, "context": {"issues": []}}
    ).encode()
    stderr = io.BytesIO()
    rc = _run_subprocess_worker(io.BytesIO(payload), io.BytesIO(), stderr, apply_limits=False)
    assert rc == 2
    assert b"AST nesting depth exceeds" in stderr.getvalue()

    rec_tpl = "{{ " + ("(" * 800) + "1" + (")" * 800) + " }}"
    payload_rec = json.dumps(
        {"template_str": rec_tpl, "max_output_size": 1000, "context": {"issues": []}}
    ).encode()
    stderr_rec = io.BytesIO()
    rc_rec = _run_subprocess_worker(
        io.BytesIO(payload_rec), io.BytesIO(), stderr_rec, apply_limits=False
    )
    assert rc_rec == 2
    assert b"AST nesting depth exceeds" in stderr_rec.getvalue()


def test_validate_json_payload_size_caps() -> None:
    """Verify parameters JSON cap rejects oversized, wide, deep, cyclic, and expanding values."""
    validate_json_payload_size({"ok": "value", "nums": [1, 2, 3], "nested": {"a": True}})

    # Oversized single string
    with pytest.raises(ValueError, match="exceeds maximum allowed cap"):
        validate_json_payload_size({"big": "A" * (MAX_PARAMETERS_SIZE_BYTES + 1)})

    # Oversized key
    with pytest.raises(ValueError, match="exceeds maximum allowed cap"):
        validate_json_payload_size({"K" * (MAX_PARAMETERS_SIZE_BYTES + 1): "v"})

    # Oversized cumulative dict values
    with pytest.raises(ValueError, match="exceeds maximum allowed cap"):
        validate_json_payload_size({f"k{i}": "V" * 2000 for i in range(40)})

    # Deep nesting & cyclic references
    nested: Any = "leaf"
    for _ in range(MAX_PARAMETERS_DEPTH + 2):
        nested = {"x": nested}
    with pytest.raises(ValueError, match="nesting depth exceeds"):
        validate_json_payload_size(nested)

    cyc: dict[str, Any] = {}
    cyc["self"] = cyc
    with pytest.raises(ValueError, match="nesting depth exceeds"):
        validate_json_payload_size(cyc)

    # Excessive node count in flat list and flat dict
    with pytest.raises(ValueError, match="node count exceeds"):
        validate_json_payload_size({"items": [1] * (MAX_PARAMETERS_NODES + 5)})

    with pytest.raises(ValueError, match="node count exceeds"):
        validate_json_payload_size({f"k{i}": 1 for i in range(MAX_PARAMETERS_NODES + 5)})

    # Custom object whose __str__ expands past cap during iterencode
    class _ExpandingStr:
        def __str__(self) -> str:
            return "E" * (MAX_PARAMETERS_SIZE_BYTES + 100)

    with pytest.raises(ValueError, match="exceeds maximum allowed cap"):
        validate_json_payload_size({"expand": _ExpandingStr()})

    # Broken __str__ returns clean generic serialization error
    class _BrokenStr:
        def __str__(self) -> str:
            msg = "cannot stringify secret"
            raise TypeError(msg)

    with pytest.raises(ValueError, match="serialization failed"):
        validate_json_payload_size({"bad": _BrokenStr()})
