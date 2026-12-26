# Copyright 2026 Kanban Platform Contributors
# Apache-2.0 License. See LICENSE for details.
"""Unit tests for scripts.drain_cancelled_gate_queue."""

from __future__ import annotations

import email.message
import http.client
import io
import json
import stat
import urllib.error
import urllib.request
from typing import TYPE_CHECKING, Any, Self

import pytest

from scripts import drain_cancelled_gate_queue as mod

if TYPE_CHECKING:
    from pathlib import Path


class _FakeHttpResponse:
    """Minimal HTTP response context manager compatible with urllib.request."""

    def __init__(
        self,
        body: bytes,
        *,
        content_type: str = "application/json",
        session_id: str | None = None,
    ) -> None:
        self._stream = io.BytesIO(body)
        self.headers = email.message.Message()
        self.headers["Content-Type"] = content_type
        if session_id is not None:
            self.headers["Mcp-Session-Id"] = session_id

    def read(self, amt: int = -1) -> bytes:
        return self._stream.read(amt)

    def __enter__(self) -> Self:
        return self

    def __exit__(self, *_args: object) -> None:
        return None


class _FakeMcpClient(mod.McpHttpClient):
    """In-memory MCP client recording every tool call for queue tests."""

    def __init__(self, handler: Any) -> None:  # noqa: ANN401 - flexible test callback
        super().__init__(
            "https://k.hackedyour.info/mcp/agent",
            "super-secret-token-value",
            sleep_fn=lambda _s: None,
        )
        self._handler = handler
        self.calls: list[tuple[str, dict[str, Any]]] = []

    def call_tool(self, tool_name: str, arguments: dict[str, Any]) -> dict[str, Any]:
        self.calls.append((tool_name, dict(arguments)))
        return dict(self._handler(tool_name, arguments, self.calls))


def _make_qa_ticket(
    qa_root: Path,
    key: str,
    *,
    with_rc_report: bool = True,
    with_ci_url: bool = True,
) -> None:
    ticket_dir = qa_root / key
    ticket_dir.mkdir(parents=True, exist_ok=True)
    if with_ci_url:
        (ticket_dir / "build-check.txt").write_text(
            "CI: https://dash.hackedyour.info/runs/12345\n",
            encoding="utf-8",
        )
    if with_rc_report:
        (ticket_dir / "reality-checker-report.md").write_text(
            "verdict: READY\ngrade: A\n",
            encoding="utf-8",
        )


def _make_config(
    tmp_path: Path,
    *,
    dry_run: bool = False,
    max_retries: int = 3,
    poll_seconds: int = 10,
    limit: int | None = None,
) -> mod.DrainConfig:
    return mod.DrainConfig(
        project="KAN",
        prefixes=("[DONE]", "[done]"),
        dry_run=dry_run,
        max_retries=max_retries,
        state_path=tmp_path / ".local" / "state.json",
        poll_seconds=poll_seconds,
        limit=limit,
        qa_root=tmp_path / "docs" / "qa",
        allow_missing_rc_report=False,
    )


def test_validate_base_url_https_and_loopback() -> None:
    """HTTPS is required for non-loopback; HTTP is allowed only for loopback."""
    assert (
        mod.validate_base_url("https://k.hackedyour.info/mcp/agent")
        == "https://k.hackedyour.info/mcp/agent"
    )
    assert mod.validate_base_url("http://127.0.0.1:8921/mcp/agent").startswith("http://127.0.0.1")
    assert mod.validate_base_url("http://localhost:8000/mcp/agent").startswith("http://localhost")
    assert mod.validate_base_url("http://[::1]:8000/mcp/agent").startswith("http://[::1]")

    for bad in (
        "http://k.hackedyour.info/mcp/agent",
        "http://example.com/mcp",
        "ftp://k.hackedyour.info/mcp",
        "https://user:pass@k.hackedyour.info/mcp",
        "https://",
        "",
        "https://k.hackedyour.info/\x00bad",
    ):
        with pytest.raises(mod.ConfigValidationError):
            mod.validate_base_url(bad)


def test_validate_cli_scalars_and_poll_bounds() -> None:
    """Scalar validators reject invalid projects, prefixes, env names, and bounds."""
    assert mod.validate_project("KAN") == "KAN"
    assert mod.validate_prefixes("[DONE], [done]") == ("[DONE]", "[done]")
    assert mod.validate_poll_seconds(5) == 5
    assert mod.validate_poll_seconds(300) == 300
    assert mod.validate_max_retries(0) == 0
    assert mod.validate_limit(5) == 5
    assert mod.validate_limit(None) is None
    assert mod.validate_token_env("KANBAN_MCP_TOKEN") == "KANBAN_MCP_TOKEN"

    with pytest.raises(mod.ConfigValidationError):
        mod.validate_project("bad-proj")
    with pytest.raises(mod.ConfigValidationError):
        mod.validate_prefixes(" , ")
    with pytest.raises(mod.ConfigValidationError):
        mod.validate_poll_seconds(4)
    with pytest.raises(mod.ConfigValidationError):
        mod.validate_poll_seconds(301)
    with pytest.raises(mod.ConfigValidationError):
        mod.validate_max_retries(-1)
    with pytest.raises(mod.ConfigValidationError):
        mod.validate_limit(0)
    with pytest.raises(mod.ConfigValidationError):
        mod.validate_token_env("123-INVALID")


def test_state_file_and_qa_root_reject_traversal_symlinks_and_surrogates(
    tmp_path: Path,
) -> None:
    """--state-file and --qa-root reject .., symlinks, control chars, and surrogates."""
    with pytest.raises(mod.ConfigValidationError):
        mod.validate_state_file_path("../escape.json", cwd=tmp_path)
    with pytest.raises(mod.ConfigValidationError):
        mod.validate_qa_root("docs/../../etc", cwd=tmp_path)
    with pytest.raises(mod.ConfigValidationError):
        mod.validate_state_file_path("bad\x07.json", cwd=tmp_path)
    with pytest.raises(mod.ConfigValidationError):
        mod.validate_qa_root("docs/\ud800bad", cwd=tmp_path)

    real_dir = tmp_path / "real"
    real_dir.mkdir()
    link_dir = tmp_path / "link_dir"
    link_dir.symlink_to(real_dir, target_is_directory=True)
    with pytest.raises(mod.ConfigValidationError):
        mod.validate_state_file_path(str(link_dir / "state.json"), cwd=tmp_path)
    with pytest.raises(mod.ConfigValidationError):
        mod.validate_qa_root(str(link_dir), cwd=tmp_path)

    target_file = tmp_path / "target.json"
    target_file.write_text("{}", encoding="utf-8")
    link_file = tmp_path / "state_link.json"
    link_file.symlink_to(target_file)
    with pytest.raises(mod.ConfigValidationError):
        mod.validate_state_file_path(str(link_file), cwd=tmp_path)


def test_state_file_atomic_write_permissions_and_corrupt_fail_closed(tmp_path: Path) -> None:
    """State file writes atomically with 0600 mode and fails closed on corruption."""
    state_path = tmp_path / ".local" / "state.json"
    initial = mod.load_state_file(state_path, project="KAN")
    assert initial == {"version": 1, "project": "KAN", "tickets": {}}

    mod.save_state_file_atomic(
        state_path,
        {"version": 1, "project": "KAN", "tickets": {"KAN-1": {"status": "done", "retries": 0}}},
    )
    mode = stat.S_IMODE(state_path.stat().st_mode)
    assert mode == 0o600
    loaded = mod.load_state_file(state_path, project="KAN")
    assert loaded["tickets"]["KAN-1"]["status"] == "done"

    state_path.write_text("{corrupt json", encoding="utf-8")
    with pytest.raises(mod.CorruptStateError):
        mod.load_state_file(state_path, project="KAN")

    state_path.write_text("[]", encoding="utf-8")
    with pytest.raises(mod.CorruptStateError):
        mod.load_state_file(state_path, project="KAN")

    state_path.write_text('{"tickets": []}', encoding="utf-8")
    with pytest.raises(mod.CorruptStateError):
        mod.load_state_file(state_path, project="KAN")


def test_strip_leading_prefix_and_sequence_edge_cases() -> None:
    """Only a single leading matching prefix plus whitespace is stripped."""
    prefixes = ("[DONE]", "[done]")
    assert mod.strip_leading_prefix("[DONE] Fix bug", prefixes) == "Fix bug"
    assert mod.strip_leading_prefix("[done]   Fix [DONE] bug", prefixes) == "Fix [DONE] bug"
    assert mod.strip_leading_prefix("[DONE][DONE] Fix", prefixes) == "[DONE] Fix"
    assert mod.strip_leading_prefix("[DONE]", prefixes) == "[DONE]"
    assert mod.strip_leading_prefix("Regular title [DONE]", prefixes) == "Regular title [DONE]"
    assert mod.extract_sequence_number("KAN-910") == 910
    assert mod.extract_sequence_number("INVALID") > 10**12
    assert mod.redact_secrets("abc", None) == "abc"


def test_discover_qa_artifacts_filters_symlinks(tmp_path: Path) -> None:
    """Symlinked artifacts inside docs/qa/<KEY>/ are ignored safely."""
    qa_root = tmp_path / "qa"
    _make_qa_ticket(qa_root, "KAN-15", with_rc_report=True, with_ci_url=True)
    secret = tmp_path / "outside.txt"
    secret.write_text("secret", encoding="utf-8")
    (qa_root / "KAN-15" / "evil-link.txt").symlink_to(secret)
    (qa_root / "KAN-15" / "notes.txt").write_text("notes", encoding="utf-8")
    artifacts, ci_url, rc_info = mod.discover_qa_artifacts(qa_root, "KAN-15")
    assert ci_url == "https://dash.hackedyour.info/runs/12345"
    assert rc_info == {"verdict": "READY", "grade": "A"}
    assert "docs/qa/KAN-15/evil-link.txt" not in artifacts
    assert "docs/qa/KAN-15/reality-checker-report.md" in artifacts
    assert mod.discover_qa_artifacts(qa_root, "../etc") == ([], None, None)
    assert mod.has_reality_checker_report(qa_root, "../etc") is False
    assert mod.has_reality_checker_report(qa_root, "KAN-404") is False


def test_dry_run_is_strictly_read_only_paginated_and_sorted(tmp_path: Path) -> None:
    """--dry-run issues only search_tickets, paginates, sorts, and checks RC reports."""
    qa_root = tmp_path / "docs" / "qa"
    _make_qa_ticket(qa_root, "KAN-10", with_rc_report=True)
    _make_qa_ticket(qa_root, "KAN-2", with_rc_report=False)

    def handler(tool: str, args: dict[str, Any], _calls: list[Any]) -> dict[str, Any]:
        assert tool == "search_tickets"
        assert args["states"] == ["Cancelled"]
        if args.get("cursor") == "page-2":
            return {
                "total": 3,
                "items": [{"key": "KAN-2", "summary": "[DONE] Second"}],
            }
        return {
            "total": 3,
            "items": [
                {"key": "KAN-10", "summary": "[done] Tenth"},
                {"key": "KAN-99", "summary": "No prefix here"},
            ],
            "next_cursor": "page-2",
        }

    client = _FakeMcpClient(handler)
    summary = mod.drain_queue(
        client,
        _make_config(tmp_path, dry_run=True, limit=5),
    )
    assert [name for name, _ in client.calls] == ["search_tickets", "search_tickets"]
    assert [item.key for item in summary.plan] == ["KAN-2", "KAN-10"]
    assert summary.plan[0].action == "skip"
    assert summary.plan[0].reason == "missing_reality_checker_report"
    assert summary.plan[1].action == "drain"
    assert summary.plan[1].stripped_summary == "Tenth"
    assert not (tmp_path / ".local" / "state.json").exists()


def test_live_concurrency_one_pending_wait_and_full_drain(tmp_path: Path) -> None:
    """Live drain waits for gate_status=pending total==0 before touching next ticket."""
    qa_root = tmp_path / "docs" / "qa"
    _make_qa_ticket(qa_root, "KAN-5", with_rc_report=True)
    config = _make_config(tmp_path, poll_seconds=10)

    state = {"pending": 0, "polls": 0}
    sleeps: list[float] = []

    def handler(tool: str, args: dict[str, Any], _calls: list[Any]) -> dict[str, Any]:
        result: dict[str, Any] = {}
        if tool == "search_tickets" and args.get("gate_status") == "pending":
            state["pending"] += 1
            result = (
                {"total": 1, "items": [{"key": "KAN-1"}]}
                if state["pending"] == 1
                else {"total": 0, "items": []}
            )
        elif tool == "search_tickets":
            result = {
                "total": 1,
                "items": [{"key": "KAN-5", "summary": "[DONE] Implement feature"}],
            }
        elif tool == "transition_ticket":
            assert args == {"identifier": "KAN-5", "to_state": "In Progress"}
            result = {"key": "KAN-5", "state": "In Progress"}
        elif tool == "read_ticket":
            state["polls"] += 1
            if state["polls"] == 1:
                result = {"key": "KAN-5", "summary": "[DONE] Implement feature"}
            elif state["polls"] == 2:
                result = {"key": "KAN-5", "state": "In Progress", "gate_status": "pending"}
            else:
                result = {"key": "KAN-5", "state": "Done", "gate_status": "approved"}
        elif tool == "update_ticket":
            assert args == {"identifier": "KAN-5", "summary": "Implement feature"}
            result = {"key": "KAN-5"}
        elif tool == "complete_work":
            proof = args["verification_proof"]
            assert proof["ci_run_url"] == "https://dash.hackedyour.info/runs/12345"
            assert "docs/qa/KAN-5/reality-checker-report.md" in proof["artifacts"]
            assert proof["reality_checker"] == {"verdict": "READY", "grade": "A"}
            result = {"key": "KAN-5", "status": "pending_gate", "execution_id": "exec-1"}
        return result

    client = _FakeMcpClient(handler)
    summary = mod.drain_queue(client, config, sleep_fn=sleeps.append)
    assert summary.done == 1
    assert summary.bounced == 0
    assert state["pending"] == 2
    assert sleeps == [10.0, 10.0, 10.0]
    persisted = mod.load_state_file(config.state_path, project="KAN")
    assert persisted["tickets"]["KAN-5"]["status"] == "done"


def test_live_immediate_done_and_bounce_paths(tmp_path: Path) -> None:
    """Immediate Done and immediate bounce responses update state accurately."""
    qa_root = tmp_path / "docs" / "qa"
    _make_qa_ticket(qa_root, "KAN-1", with_rc_report=True)
    _make_qa_ticket(qa_root, "KAN-2", with_rc_report=True)
    config = _make_config(tmp_path, poll_seconds=5)

    def handler(tool: str, args: dict[str, Any], _calls: list[Any]) -> dict[str, Any]:
        if tool == "search_tickets" and args.get("gate_status") == "pending":
            return {"total": 0, "items": []}
        if tool == "search_tickets":
            return {
                "total": 2,
                "items": [
                    {"key": "KAN-1", "summary": "[DONE] One"},
                    {"key": "KAN-2", "summary": "[DONE] Two"},
                ],
            }
        if tool == "read_ticket":
            ident = args["identifier"]
            return {"key": ident, "summary": f"[DONE] {ident}"}
        if tool == "complete_work":
            if args["identifier"] == "KAN-1":
                return {"key": "KAN-1", "state": {"name": "Done"}}
            return {"key": "KAN-2", "state": "In Progress", "verdict": "NEEDS_WORK"}
        return {"key": args.get("identifier", "")}

    client = _FakeMcpClient(handler)
    summary = mod.drain_queue(client, config, sleep_fn=lambda _s: None)
    assert summary.done == 1
    assert summary.bounced == 1


def test_live_bounce_missing_rc_and_max_retries_skip(tmp_path: Path) -> None:
    """Bounced gate increments retries; missing RC and max-retries skip safely."""
    qa_root = tmp_path / "docs" / "qa"
    _make_qa_ticket(qa_root, "KAN-8", with_rc_report=True)
    _make_qa_ticket(qa_root, "KAN-9", with_rc_report=True)
    _make_qa_ticket(qa_root, "KAN-10", with_rc_report=False)
    config = _make_config(tmp_path, max_retries=2, poll_seconds=5)
    mod.save_state_file_atomic(
        config.state_path,
        {
            "version": 1,
            "project": "KAN",
            "tickets": {
                "KAN-9": {"status": "bounced", "retries": 2},
                "KAN-7": {"status": "done", "retries": 0},
            },
        },
    )

    def handler(tool: str, args: dict[str, Any], _calls: list[Any]) -> dict[str, Any]:
        if tool == "search_tickets" and args.get("gate_status") == "pending":
            return {"total": 0, "items": []}
        if tool == "search_tickets":
            return {
                "total": 4,
                "items": [
                    {"key": "KAN-7", "summary": "[done] Seven"},
                    {"key": "KAN-8", "summary": "[done] Eight"},
                    {"key": "KAN-9", "summary": "[done] Nine"},
                    {"key": "KAN-10", "summary": "[done] Ten"},
                ],
            }
        if tool == "read_ticket":
            return {"key": "KAN-8", "summary": "[done] Eight"}
        if tool == "complete_work":
            err_msg = "GATE_TIMEOUT"
            raise mod.McpToolError(err_msg)
        return {"key": "KAN-8"}

    client = _FakeMcpClient(handler)
    summary = mod.drain_queue(client, config, sleep_fn=lambda _s: None)
    assert summary.bounced == 1
    assert summary.skipped == 3
    persisted = mod.load_state_file(config.state_path, project="KAN")
    assert persisted["tickets"]["KAN-8"] == {
        "status": "bounced",
        "retries": 1,
        "last_error": "GATE_TIMEOUT",
    }
    assert persisted["tickets"]["KAN-9"]["status"] == "skipped"
    assert persisted["tickets"]["KAN-9"]["reason"] == "max_retries_exceeded"
    assert persisted["tickets"]["KAN-10"]["reason"] == "missing_reality_checker_report"


def test_http_transport_json_sse_429_503_redirects_and_redaction(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Transport handles SSE, JSON, 429/503 retries, redirect refusal, and redaction."""
    secret = "tok_live_very_secret_123"
    sleeps: list[float] = []
    client = mod.McpHttpClient(
        "https://k.hackedyour.info/mcp/agent",
        secret,
        sleep_fn=sleeps.append,
    )

    attempt_count = 0

    def fake_open(req: urllib.request.Request, *, timeout: float = 0.0) -> _FakeHttpResponse:
        nonlocal attempt_count
        del timeout
        assert req.get_header("Authorization") == f"Bearer {secret}"
        attempt_count += 1
        if attempt_count == 1:
            hdrs = email.message.Message()
            hdrs["Retry-After"] = "2"
            raise urllib.error.HTTPError(req.full_url, 429, "Too Many Requests", hdrs, None)
        if attempt_count == 2:
            hdrs = email.message.Message()
            raise urllib.error.HTTPError(req.full_url, 503, "Unavailable", hdrs, None)
        sse_body = (
            b"event: message\n"
            b'data: {"jsonrpc": "2.0", "id": 1, '
            b'"result": {"structuredContent": {"total": 0, "items": []}}}\n\n'
        )
        return _FakeHttpResponse(sse_body, content_type="text/event-stream", session_id="sid-1")

    monkeypatch.setattr(client.opener, "open", fake_open)
    res = client.call_tool("search_tickets", {"project": "KAN"})
    assert res == {"total": 0, "items": []}
    assert len(sleeps) == 2
    assert sleeps[0] == 2.0
    assert client.session_id == "sid-1"

    handler = mod.NoRedirectHandler()
    req = urllib.request.Request("https://k.hackedyour.info/mcp/agent", method="POST")
    with pytest.raises(mod.McpTransportError, match="refused for security"):
        handler.redirect_request(
            req,
            None,
            302,
            "Found",
            http.client.HTTPMessage(),
            "https://evil.test",
        )

    def failing_open(req: urllib.request.Request, *, timeout: float = 0.0) -> _FakeHttpResponse:
        del timeout
        raise urllib.error.HTTPError(
            req.full_url,
            401,
            f"Unauthorized for {secret}",
            email.message.Message(),
            None,
        )

    monkeypatch.setattr(client.opener, "open", failing_open)
    with pytest.raises(mod.McpTransportError) as exc_info:
        client.call_tool("read_ticket", {"identifier": "KAN-1"})
    assert secret not in str(exc_info.value)
    assert "[REDACTED]" in str(exc_info.value)


def test_http_transport_content_text_oversized_and_errors(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Oversized, content[].text, URL errors, bad JSON/SSE, and JSON-RPC errors."""
    client = mod.McpHttpClient(
        "http://127.0.0.1:8921/mcp/agent",
        "tok_123",
        max_response_bytes=32,
        sleep_fn=lambda _s: None,
    )
    monkeypatch.setattr(
        client.opener,
        "open",
        lambda _req, *, timeout=0.0: _FakeHttpResponse(b"x" * 64),  # noqa: ARG005
    )
    with pytest.raises(mod.McpTransportError, match="exceeded 32 bytes"):
        client.call_tool("search_tickets", {})

    client_normal = mod.McpHttpClient(
        "http://127.0.0.1:8921/mcp/agent",
        "tok_123",
        sleep_fn=lambda _s: None,
    )
    err_payload = json.dumps(
        {"jsonrpc": "2.0", "id": 1, "error": {"code": -32000, "message": "boom"}}
    ).encode()
    monkeypatch.setattr(
        client_normal.opener,
        "open",
        lambda _req, *, timeout=0.0: _FakeHttpResponse(err_payload),  # noqa: ARG005
    )
    with pytest.raises(mod.McpToolError, match="MCP JSON-RPC error"):
        client_normal.call_tool("search_tickets", {})

    text_payload = json.dumps(
        {"jsonrpc": "2.0", "id": 2, "result": {"content": [{"type": "text", "text": '{"ok": 1}'}]}}
    ).encode()
    monkeypatch.setattr(
        client_normal.opener,
        "open",
        lambda _req, *, timeout=0.0: _FakeHttpResponse(text_payload),  # noqa: ARG005
    )
    assert client_normal.call_tool("read_ticket", {"identifier": "KAN-1"}) == {"ok": 1}

    is_err_payload = json.dumps(
        {
            "jsonrpc": "2.0",
            "id": 3,
            "result": {"isError": True, "content": [{"type": "text", "text": "bad tok_123"}]},
        }
    ).encode()
    monkeypatch.setattr(
        client_normal.opener,
        "open",
        lambda _req, *, timeout=0.0: _FakeHttpResponse(is_err_payload),  # noqa: ARG005
    )
    with pytest.raises(mod.McpToolError, match=r"bad \[REDACTED\]"):
        client_normal.call_tool("read_ticket", {"identifier": "KAN-1"})

    monkeypatch.setattr(
        client_normal.opener,
        "open",
        lambda _req, *, timeout=0.0: _FakeHttpResponse(b"not-json"),  # noqa: ARG005
    )
    with pytest.raises(mod.McpTransportError, match="Invalid JSON"):
        client_normal.call_tool("read_ticket", {"identifier": "KAN-1"})

    monkeypatch.setattr(
        client_normal.opener,
        "open",
        lambda _req, *, timeout=0.0: _FakeHttpResponse(  # noqa: ARG005
            b"data: [DONE]\n\n", content_type="text/event-stream"
        ),
    )
    with pytest.raises(mod.McpTransportError, match="Empty SSE"):
        client_normal.call_tool("read_ticket", {"identifier": "KAN-1"})

    def url_err_open(_req: urllib.request.Request, *, timeout: float = 0.0) -> _FakeHttpResponse:
        del timeout
        err_msg = "connection refused"
        raise urllib.error.URLError(err_msg)

    monkeypatch.setattr(client_normal.opener, "open", url_err_open)
    with pytest.raises(mod.McpTransportError, match="Network error"):
        client_normal.call_tool("read_ticket", {"identifier": "KAN-1"})


def test_main_cli_missing_token_invalid_config_and_dry_run(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
) -> None:
    """main() validates config, fails closed without token, and runs --dry-run."""
    assert mod.main(["--base-url", "http://example.com/mcp"]) == 2
    assert "Configuration error" in capsys.readouterr().err

    monkeypatch.delenv("TEST_GATE_TOKEN", raising=False)
    rc_missing = mod.main(["--token-env", "TEST_GATE_TOKEN", "--dry-run"])
    assert rc_missing == 2
    assert "TEST_GATE_TOKEN" in capsys.readouterr().err

    qa_root = tmp_path / "qa"
    _make_qa_ticket(qa_root, "KAN-12", with_rc_report=True)
    monkeypatch.setenv("TEST_GATE_TOKEN", "cli-secret-token")

    def fake_call_tool(
        _self: mod.McpHttpClient,
        tool_name: str,
        _args: dict[str, Any],
    ) -> dict[str, Any]:
        assert tool_name == "search_tickets"
        return {"total": 1, "items": [{"key": "KAN-12", "summary": "[DONE] CLI test"}]}

    monkeypatch.setattr(mod.McpHttpClient, "call_tool", fake_call_tool)
    rc_ok = mod.main(
        [
            "--base-url",
            "http://127.0.0.1:8921/mcp/agent",
            "--token-env",
            "TEST_GATE_TOKEN",
            "--qa-root",
            str(qa_root),
            "--state-file",
            str(tmp_path / "state.json"),
            "--dry-run",
        ]
    )
    assert rc_ok == 0
    out_json = json.loads(capsys.readouterr().out)
    assert out_json["mode"] == "dry-run"
    assert out_json["plan"][0]["key"] == "KAN-12"
    assert "cli-secret-token" not in json.dumps(out_json)

    def failing_call_tool(
        _self: mod.McpHttpClient,
        _tool_name: str,
        _args: dict[str, Any],
    ) -> dict[str, Any]:
        msg = "transport boom cli-secret-token"
        raise mod.McpTransportError(msg)

    monkeypatch.setattr(mod.McpHttpClient, "call_tool", failing_call_tool)
    rc_err = mod.main(
        [
            "--base-url",
            "http://127.0.0.1:8921/mcp/agent",
            "--token-env",
            "TEST_GATE_TOKEN",
            "--qa-root",
            str(qa_root),
            "--state-file",
            str(tmp_path / "state.json"),
            "--dry-run",
        ]
    )
    assert rc_err == 1
    err_text = capsys.readouterr().err
    assert err_text
    assert "[REDACTED]" in err_text
    assert "cli-secret-token" not in err_text


def test_additional_edge_cases_for_coverage(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Cover relative path validation, SSE errors, backoff, and gate helpers."""
    assert mod.validate_state_file_path(".local/state.json", cwd=tmp_path) == (
        tmp_path / ".local" / "state.json"
    )
    assert mod.validate_qa_root("docs/qa", cwd=tmp_path) == (tmp_path / "docs" / "qa")

    # Exhausted 429 retries with non-numeric Retry-After
    sleeps: list[float] = []
    client = mod.McpHttpClient(
        "http://127.0.0.1:8921/mcp/agent",
        "tok_abc",
        sleep_fn=sleeps.append,
    )

    def always_429(req: urllib.request.Request, *, timeout: float = 0.0) -> _FakeHttpResponse:
        del timeout
        hdrs = email.message.Message()
        hdrs["Retry-After"] = "Wed, 21 Oct 2026 07:28:00 GMT"
        raise urllib.error.HTTPError(req.full_url, 429, "Too Many Requests", hdrs, None)

    monkeypatch.setattr(client.opener, "open", always_429)
    with pytest.raises(mod.McpTransportError, match="HTTP 429"):
        client.call_tool("search_tickets", {})
    assert len(sleeps) == mod.MAX_HTTP_RETRIES

    # Invalid JSON in SSE, non-dict JSON, structuredContent isError, and raw_text content
    monkeypatch.setattr(
        client.opener,
        "open",
        lambda _r, *, timeout=0.0: _FakeHttpResponse(  # noqa: ARG005
            b"data: {bad\n\n", content_type="text/event-stream"
        ),
    )
    with pytest.raises(mod.McpTransportError, match="Invalid JSON inside SSE"):
        client.call_tool("search_tickets", {})

    monkeypatch.setattr(
        client.opener,
        "open",
        lambda _r, *, timeout=0.0: _FakeHttpResponse(b"[]"),  # noqa: ARG005
    )
    with pytest.raises(mod.McpTransportError, match="must be a JSON object"):
        client.call_tool("search_tickets", {})

    monkeypatch.setattr(
        client.opener,
        "open",
        lambda _r, *, timeout=0.0: _FakeHttpResponse(  # noqa: ARG005
            json.dumps(
                {
                    "jsonrpc": "2.0",
                    "id": 1,
                    "result": {"isError": True, "structuredContent": {"e": 1}},
                }
            ).encode()
        ),
    )
    with pytest.raises(mod.McpToolError):
        client.call_tool("search_tickets", {})

    monkeypatch.setattr(
        client.opener,
        "open",
        lambda _r, *, timeout=0.0: _FakeHttpResponse(  # noqa: ARG005
            json.dumps(
                {
                    "jsonrpc": "2.0",
                    "id": 1,
                    "result": {"content": [{"type": "text", "text": "plain"}]},
                }
            ).encode()
        ),
    )
    assert client.call_tool("search_tickets", {}) == {"raw_text": "plain"}

    monkeypatch.setattr(
        client.opener,
        "open",
        lambda _r, *, timeout=0.0: _FakeHttpResponse(  # noqa: ARG005
            json.dumps({"jsonrpc": "2.0", "id": 1, "result": {"isError": True}}).encode()
        ),
    )
    with pytest.raises(mod.McpToolError):
        client.call_tool("search_tickets", {})

    monkeypatch.setattr(
        client.opener,
        "open",
        lambda _r, *, timeout=0.0: _FakeHttpResponse(  # noqa: ARG005
            json.dumps({"jsonrpc": "2.0", "id": 1, "result": {"content": []}}).encode()
        ),
    )
    assert client.call_tool("search_tickets", {}) == {}
    assert mod._is_gate_pending_ticket({"gate": {"status": "pending"}}) is True  # noqa: SLF001
    assert mod._is_gate_pending_ticket({"status": "pending_gate"}) is True  # noqa: SLF001
    assert mod._extract_summary({"title": "Fallback title"}) == "Fallback title"  # noqa: SLF001
    assert mod._extract_summary({}) == ""  # noqa: SLF001

    # _poll_until_gate_settles returning bounced
    def bounce_handler(_tool: str, _args: dict[str, Any], _calls: list[Any]) -> dict[str, Any]:
        return {"key": "KAN-20", "state": "In Progress", "gate_status": "rejected"}

    bounce_client = _FakeMcpClient(bounce_handler)
    assert (
        mod._poll_until_gate_settles(  # noqa: SLF001
            bounce_client,
            ticket_key="KAN-20",
            poll_seconds=5,
            sleep_fn=lambda _s: None,
        )
        == "bounced"
    )

    # _extract_mcp_tool_result error paths
    with pytest.raises(mod.McpTransportError, match="missing object 'result'"):
        mod._extract_mcp_tool_result({}, None)  # noqa: SLF001

    # _wait_for_no_pending_gates timeout
    def always_pending(_tool: str, _args: dict[str, Any], _calls: list[Any]) -> dict[str, Any]:
        return {"total": 1, "items": [{"key": "KAN-1"}]}

    monkeypatch.setattr(mod, "_MAX_PENDING_POLLS", 2)
    with pytest.raises(mod.McpTransportError, match="Timed out waiting"):
        mod._wait_for_no_pending_gates(  # noqa: SLF001
            _FakeMcpClient(always_pending),
            project="KAN",
            poll_seconds=5,
            sleep_fn=lambda _s: None,
        )

