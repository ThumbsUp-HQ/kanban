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
from pathlib import Path
from typing import Any, Self

import pytest

from scripts import drain_cancelled_gate_queue as mod

_VALID_RC_REPORT = """# Integration Agent Reality-Based Report

## Reality Check Validation
All checks passed.
verdict: READY
grade: A

## Complete System Evidence
Evidence verified.

## Integration Testing Results
14 passed.

## Comprehensive Issue Assessment
No blocking issues.

## Realistic Quality Certification
Certified READY grade A.

## Deployment Readiness Assessment
Ready for deployment.
"""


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
    canonical_rc: bool = True,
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
        body = _VALID_RC_REPORT if canonical_rc else "verdict: READY\ngrade: A\n"
        (ticket_dir / "reality-checker-report.md").write_text(
            body,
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
        "https://user" + ":pass@k.hackedyour.info/mcp",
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


def test_discover_qa_artifacts_and_rc_validation(tmp_path: Path) -> None:
    """Symlinks are ignored and RC report validation enforces canonical headers."""
    qa_root = tmp_path / "qa"
    _make_qa_ticket(qa_root, "KAN-15", with_rc_report=True, canonical_rc=True)
    secret = tmp_path / "outside.txt"
    secret.write_text("secret", encoding="utf-8")
    (qa_root / "KAN-15" / "evil-link.txt").symlink_to(secret)
    (qa_root / "KAN-15" / "notes.txt").write_text("notes", encoding="utf-8")
    artifacts, ci_url, rc_info, rc_body = mod.discover_qa_artifacts(qa_root, "KAN-15")
    assert ci_url == "https://dash.hackedyour.info/runs/12345"
    assert rc_info == {"verdict": "READY", "grade": "A"}
    assert rc_body is not None
    assert "# Integration Agent Reality-Based Report" in rc_body
    assert "docs/qa/KAN-15/evil-link.txt" not in artifacts
    assert "docs/qa/KAN-15/reality-checker-report.md" in artifacts
    assert mod.discover_qa_artifacts(qa_root, "../etc") == ([], None, None, None)
    assert mod.has_reality_checker_report(qa_root, "../etc") is False
    assert mod.has_reality_checker_report(qa_root, "KAN-404") is False

    # Non-canonical RC report is excluded from complete_work proof & summary
    _make_qa_ticket(qa_root, "KAN-16", with_rc_report=True, canonical_rc=False)
    assert mod.is_valid_rc_report_body("verdict: READY\ngrade: A\n") is False
    assert mod.is_valid_rc_report_body("bad \ud800 surrogate") is False
    assert mod.is_valid_rc_report_body("x" * 70000) is False


def test_parse_inline_safe_yaml_subset() -> None:
    """Pure-stdlib YAML parser decodes Kanban InlineSafeDumper payloads accurately."""
    yaml_payload = (
        "total: 2\n"
        "next_cursor: null\n"
        "items:\n"
        "- key: KAN-1\n"
        "  summary: '[DONE] It''s working'  # inline comment\n"
        '  tags: [ops, "gate"]\n'
        "  meta: {priority: 1, active: true}\n"
        "  gate:\n"
        "    status: pending\n"
        "- key: KAN-2\n"
        '  summary: "[done] Second"\n'
        "  score: 9.5\n"
        "  active: false\n"
        "  nested_list:\n"
        "  - alpha\n"
        "  - beta\n"
        "  empty_val:\n"
    )
    parsed = mod.parse_inline_safe_yaml(yaml_payload)
    assert parsed["total"] == 2
    assert parsed["next_cursor"] is None
    assert parsed["items"][0]["key"] == "KAN-1"
    assert parsed["items"][0]["summary"] == "[DONE] It's working"
    assert parsed["items"][0]["tags"] == ["ops", "gate"]
    assert parsed["items"][0]["meta"] == {"priority": 1, "active": True}
    assert parsed["items"][0]["gate"] == {"status": "pending"}
    assert parsed["items"][1]["score"] == 9.5
    assert parsed["items"][1]["active"] is False
    assert parsed["items"][1]["nested_list"] == ["alpha", "beta"]
    assert parsed["items"][1]["empty_val"] is None
    assert mod.parse_inline_safe_yaml("---\n# comment only\n") == {}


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
    _make_qa_ticket(qa_root, "KAN-5", with_rc_report=True, canonical_rc=True)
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
            assert "# Integration Agent Reality-Based Report" in args["summary"]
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


def test_live_noncanonical_rc_omits_smuggled_report_and_redacts_error(tmp_path: Path) -> None:
    """Non-canonical RC report is omitted from proof; error secrets are redacted."""
    qa_root = tmp_path / "docs" / "qa"
    _make_qa_ticket(qa_root, "KAN-8", with_rc_report=True, canonical_rc=False)
    _make_qa_ticket(qa_root, "KAN-9", with_rc_report=True, canonical_rc=True)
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
            proof = args["verification_proof"]
            assert "reality_checker" not in proof
            assert "docs/qa/KAN-8/reality-checker-report.md" not in proof["artifacts"]
            err_msg = "GATE_TIMEOUT super-secret-token-value"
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
        "last_error": "GATE_TIMEOUT [REDACTED]",
    }
    assert persisted["tickets"]["KAN-9"]["reason"] == "max_retries_exceeded"
    assert persisted["tickets"]["KAN-10"]["reason"] == "missing_reality_checker_report"


def test_http_transport_initialize_404_reinit_yaml_sse_and_429_503(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Transport performs MCP initialize, 404 re-init, YAML parsing, SSE, and 429/503."""
    secret = "tok_live_very_secret_123"
    sleeps: list[float] = []
    client = mod.McpHttpClient(
        "https://k.hackedyour.info/mcp/agent",
        secret,
        sleep_fn=sleeps.append,
    )

    methods_seen: list[str] = []
    tool_attempts = 0

    def fake_open(req: urllib.request.Request, *, timeout: float = 0.0) -> _FakeHttpResponse:
        nonlocal tool_attempts
        del timeout
        assert req.get_header("Authorization") == f"Bearer {secret}"
        assert req.get_header("Mcp-protocol-version") == mod.MCP_PROTOCOL_VERSION
        raw_data = req.data if isinstance(req.data, bytes) else b"{}"
        payload = json.loads(raw_data.decode("utf-8"))
        method = str(payload.get("method", ""))
        methods_seen.append(method)

        if method == "initialize":
            assert payload["params"]["protocolVersion"] == mod.MCP_PROTOCOL_VERSION
            body = json.dumps({"jsonrpc": "2.0", "id": payload["id"], "result": {}}).encode()
            return _FakeHttpResponse(body, session_id="sid-init")
        if method == "notifications/initialized":
            return _FakeHttpResponse(b"")

        tool_attempts += 1
        if tool_attempts == 1:
            hdrs = email.message.Message()
            hdrs["Retry-After"] = "2"
            raise urllib.error.HTTPError(req.full_url, 429, "Too Many Requests", hdrs, None)
        if tool_attempts == 2:
            raise urllib.error.HTTPError(
                req.full_url, 404, "Session Not Found", email.message.Message(), None
            )
        yaml_text = "total: 0\nitems: []\n"
        sse_json = json.dumps(
            {
                "jsonrpc": "2.0",
                "id": payload["id"],
                "result": {"content": [{"type": "text", "text": yaml_text}]},
            }
        )
        sse_body = f"event: message\ndata: {sse_json}\n\n".encode()
        return _FakeHttpResponse(sse_body, content_type="text/event-stream")

    monkeypatch.setattr(client.opener, "open", fake_open)
    res = client.call_tool("search_tickets", {"project": "KAN"})
    assert res == {"total": 0, "items": []}
    assert methods_seen == [
        "initialize",
        "notifications/initialized",
        "tools/call",
        "tools/call",
        "initialize",
        "notifications/initialized",
        "tools/call",
    ]
    assert sleeps == [2.0]
    assert client.session_id == "sid-init"

    handler = mod.NoRedirectHandler()
    req = urllib.request.Request("https://k.hackedyour.info/mcp/agent", method="POST")
    with pytest.raises(mod.McpTransportError, match="refused for security"):
        handler.redirect_request(
            req, None, 302, "Found", http.client.HTTPMessage(), "https://evil.test"
        )


def test_http_transport_fail_closed_on_unparsed_raw_text(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """_wait_for_no_pending_gates fails closed if response is unparsed raw_text."""
    client = mod.McpHttpClient(
        "http://127.0.0.1:8921/mcp/agent",
        "tok_123",
        sleep_fn=lambda _s: None,
    )
    client.session_id = "sid-pre"
    raw_resp = json.dumps(
        {
            "jsonrpc": "2.0",
            "id": 1,
            "result": {"content": [{"type": "text", "text": "plain text"}]},
        }
    ).encode()
    monkeypatch.setattr(
        client.opener,
        "open",
        lambda _r, *, timeout=0.0: _FakeHttpResponse(raw_resp),  # noqa: ARG005
    )
    with pytest.raises(mod.McpTransportError, match="Unparseable non-structured response"):
        mod._wait_for_no_pending_gates(  # noqa: SLF001
            client, project="KAN", poll_seconds=5, sleep_fn=lambda _s: None
        )


def test_http_transport_errors_and_redaction(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Oversized, URL errors, 401 redaction, bad JSON/SSE, and JSON-RPC errors."""
    client = mod.McpHttpClient(
        "http://127.0.0.1:8921/mcp/agent",
        "tok_123",
        max_response_bytes=32,
        sleep_fn=lambda _s: None,
    )
    client.session_id = "sid-pre"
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
    client_normal.session_id = "sid-pre"
    err_payload = json.dumps(
        {"jsonrpc": "2.0", "id": 1, "error": {"code": -32000, "message": "boom tok_123"}}
    ).encode()
    monkeypatch.setattr(
        client_normal.opener,
        "open",
        lambda _req, *, timeout=0.0: _FakeHttpResponse(err_payload),  # noqa: ARG005
    )
    with pytest.raises(mod.McpToolError, match=r"\[REDACTED\]"):
        client_normal.call_tool("search_tickets", {})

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
        err_msg = "connection refused tok_123"
        raise urllib.error.URLError(err_msg)

    monkeypatch.setattr(client_normal.opener, "open", url_err_open)
    with pytest.raises(mod.McpTransportError, match=r"Network error.*\[REDACTED\]"):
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


def test_initialize_error_and_yaml_error_paths(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Cover initialize error paths, fenced RC blocks, and YAML error guards."""
    client = mod.McpHttpClient(
        "http://127.0.0.1:8921/mcp/agent",
        "tok_init_err",
        sleep_fn=lambda _s: None,
    )
    init_err_resp = json.dumps(
        {"jsonrpc": "2.0", "id": 1, "error": {"code": -32001, "message": "tok_init_err"}}
    ).encode()
    monkeypatch.setattr(
        client.opener,
        "open",
        lambda _r, *, timeout=0.0: _FakeHttpResponse(init_err_resp),  # noqa: ARG005
    )
    with pytest.raises(mod.McpToolError, match=r"\[REDACTED\]"):
        client.call_tool("search_tickets", {})

    def http_500_open(req: urllib.request.Request, *, timeout: float = 0.0) -> _FakeHttpResponse:
        del timeout
        raise urllib.error.HTTPError(
            req.full_url, 500, "Internal", email.message.Message(), None
        )

    monkeypatch.setattr(client.opener, "open", http_500_open)
    with pytest.raises(mod.McpTransportError, match="HTTP 500 during MCP initialize"):
        client.call_tool("search_tickets", {})

    fenced_rc = _VALID_RC_REPORT + "\n```md\n## Ignored Heading\n```\n"
    assert mod.is_valid_rc_report_body(fenced_rc) is True
    assert mod.is_valid_rc_report_body("") is False

    with pytest.raises(mod.McpTransportError, match="Invalid flow mapping"):
        mod.parse_inline_safe_yaml("bad: {novalue}")
    with pytest.raises(mod.McpTransportError, match="Expected YAML mapping entry"):
        mod.parse_inline_safe_yaml("not_a_mapping")
    assert mod.parse_inline_safe_yaml('a: "escaped \\"quote\\""') == {"a": 'escaped "quote"'}
    assert mod.parse_inline_safe_yaml("- item1\n- item2\n") == ["item1", "item2"]
    assert mod.parse_inline_safe_yaml("k:\n- a\n- b\n") == {"k": ["a", "b"]}
    assert mod.parse_inline_safe_yaml("-\n  x: 1\n-\n") == [{"x": 1}, None]
    assert mod.parse_inline_safe_yaml("a: 'nested [1, 2]'\nb: \"bad\\q\"\n") == {
        "a": "nested [1, 2]",
        "b": "bad\\q",
    }
    with pytest.raises(mod.McpTransportError, match="maximum depth"):
        mod._parse_yaml_scalar("x", depth=mod._MAX_YAML_DEPTH + 1)  # noqa: SLF001
    with pytest.raises(mod.McpTransportError, match="maximum depth"):
        mod._parse_yaml_block([], 0, 0, depth=mod._MAX_YAML_DEPTH + 1)  # noqa: SLF001

    # Additional RC & bounded read & transport coverage
    assert mod.is_valid_rc_report_body("x\n## Custom\nbody\n") is False
    monkeypatch.setattr(mod, "MAX_PROOF_READ_BYTES", 8)
    assert mod._read_bounded_text(  # noqa: SLF001
        Path(__file__), 8
    ) is not None
    assert mod._read_bounded_text(Path("/nonexistent/file/xyz"), 8) is None  # noqa: SLF001

    # _fetch_cancelled_candidates & _poll_until_gate_settles fail closed on raw_text
    monkeypatch.setattr(
        client.opener,
        "open",
        lambda _r, *, timeout=0.0: _FakeHttpResponse(  # noqa: ARG005
            json.dumps(
                {
                    "jsonrpc": "2.0",
                    "id": 1,
                    "result": {"content": [{"type": "text", "text": "raw_only"}]},
                }
            ).encode()
        ),
    )
    client.session_id = "sid-pre"
    with pytest.raises(mod.McpTransportError, match="Unparseable"):
        mod._fetch_cancelled_candidates(client, project="KAN", prefixes=("[DONE]",))  # noqa: SLF001
    with pytest.raises(mod.McpTransportError, match="Unparseable"):
        mod._poll_until_gate_settles(  # noqa: SLF001
            client, ticket_key="KAN-1", poll_seconds=5, sleep_fn=lambda _s: None
        )

    # Non-dict JSON/YAML in content[].text
    monkeypatch.setattr(
        client.opener,
        "open",
        lambda _r, *, timeout=0.0: _FakeHttpResponse(  # noqa: ARG005
            json.dumps(
                {
                    "jsonrpc": "2.0",
                    "id": 1,
                    "result": {"content": [{"type": "text", "text": "[1, 2, 3]"}]},
                }
            ).encode()
        ),
    )
    assert client.call_tool("search_tickets", {}) == {"data": [1, 2, 3]}

    monkeypatch.setattr(
        client.opener,
        "open",
        lambda _r, *, timeout=0.0: _FakeHttpResponse(  # noqa: ARG005
            json.dumps(
                {
                    "jsonrpc": "2.0",
                    "id": 1,
                    "result": {"content": [{"type": "text", "text": "- a\n- b\n"}]},
                }
            ).encode()
        ),
    )
    assert client.call_tool("search_tickets", {}) == {"raw_text": "- a\n- b"}

    # YAML nested sequence-in-sequence-dict
    nested_yaml = "- sub:\n    a: 1\n  b: 2\n"
    assert mod.parse_inline_safe_yaml(nested_yaml) == [{"sub": {"a": 1}, "b": 2}]
    assert mod.parse_inline_safe_yaml("k:\n  a: 1\n") == {"k": {"a": 1}}


def test_main_error_redaction(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
) -> None:
    """main() returns 1 on DrainQueueError with secret redaction."""
    monkeypatch.setenv("TEST_GATE_TOKEN", "cli-secret-2")

    def boom_call(_self: mod.McpHttpClient, _t: str, _a: dict[str, Any]) -> dict[str, Any]:
        msg = "boom cli-secret-2"
        raise mod.McpTransportError(msg)

    monkeypatch.setattr(mod.McpHttpClient, "call_tool", boom_call)
    rc = mod.main(
        [
            "--base-url",
            "http://127.0.0.1:8921/mcp/agent",
            "--token-env",
            "TEST_GATE_TOKEN",
            "--qa-root",
            str(tmp_path),
            "--state-file",
            str(tmp_path / "s.json"),
            "--dry-run",
        ]
    )
    assert rc == 1
    err = capsys.readouterr().err
    assert "[REDACTED]" in err
    assert "cli-secret-2" not in err


def test_remaining_branches_for_high_coverage(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Cover remaining error, bounce, and edge branches."""
    # discover_qa_artifacts skips non-matching filenames
    qa_root = tmp_path / "qa"
    (qa_root / "KAN-30").mkdir(parents=True)
    (qa_root / "KAN-30" / "bad name!.txt").write_text("x", encoding="utf-8")
    arts, _, _, _ = mod.discover_qa_artifacts(qa_root, "KAN-30")
    assert arts == []

    # _poll_until_gate_settles pending -> bounced
    polls = 0

    def poll_handler(_t: str, _a: dict[str, Any], _c: list[Any]) -> dict[str, Any]:
        nonlocal polls
        polls += 1
        if polls == 1:
            return {"key": "KAN-30", "gate_status": "pending"}
        return {"key": "KAN-30", "state": "In Progress", "gate_status": "rejected"}

    assert (
        mod._poll_until_gate_settles(  # noqa: SLF001
            _FakeMcpClient(poll_handler),
            ticket_key="KAN-30",
            poll_seconds=5,
            sleep_fn=lambda _s: None,
        )
        == "bounced"
    )

    # _extract_mcp_tool_result structuredContent isError + empty content + raw isError
    with pytest.raises(mod.McpToolError):
        mod._extract_mcp_tool_result(  # noqa: SLF001
            {"result": {"isError": True, "structuredContent": {"e": 1}}}, None
        )
    with pytest.raises(mod.McpToolError):
        mod._extract_mcp_tool_result({"result": {"isError": True}}, None)  # noqa: SLF001
    assert mod._extract_mcp_tool_result({"result": {"content": []}}, None) == {}  # noqa: SLF001
    assert mod._extract_mcp_tool_result({"result": {"ok": True}}, None) == {"ok": True}  # noqa: SLF001
    with pytest.raises(mod.McpTransportError, match="missing object 'result'"):
        mod._extract_mcp_tool_result({}, None)  # noqa: SLF001

    # 429 retry exhaustion
    sleeps: list[float] = []
    client = mod.McpHttpClient("http://127.0.0.1:8921/mcp/agent", "tok", sleep_fn=sleeps.append)
    client.session_id = "sid-1"

    def always_429(req: urllib.request.Request, *, timeout: float = 0.0) -> _FakeHttpResponse:
        del timeout
        hdrs = email.message.Message()
        hdrs["Retry-After"] = "bad"
        raise urllib.error.HTTPError(req.full_url, 429, "Too Many", hdrs, None)

    monkeypatch.setattr(client.opener, "open", always_429)
    with pytest.raises(mod.McpTransportError, match="HTTP 429"):
        client.call_tool("search_tickets", {})
    assert len(sleeps) == mod.MAX_HTTP_RETRIES

    # YAML block scalars (|-, >) do not terminate mapping before subsequent keys
    rejection_yaml = (
        "key: KAN-12\n"
        "state: In Progress\n"
        "verdict: NEEDS_WORK\n"
        "comment: |-\n"
        "  Line one of rejection\n"
        "  Line two of rejection\n"
        "findings:\n"
        "- code: MISSING_PROOF\n"
        "  detail: >\n"
        "    wrapped line 1\n"
        "    wrapped line 2\n"
    )
    parsed_rej = mod.parse_inline_safe_yaml(rejection_yaml)
    assert parsed_rej["comment"] == "Line one of rejection\nLine two of rejection"
    assert parsed_rej["findings"] == [
        {"code": "MISSING_PROOF", "detail": "wrapped line 1 wrapped line 2"}
    ]

    # Immediate done & non-exception bounced in live drain_queue
    live_qa_root = tmp_path / "docs" / "qa"
    _make_qa_ticket(live_qa_root, "KAN-31", with_rc_report=True, canonical_rc=True)
    _make_qa_ticket(live_qa_root, "KAN-32", with_rc_report=True, canonical_rc=True)
    live_cfg = _make_config(tmp_path, poll_seconds=5)

    def live_handler(tool: str, args: dict[str, Any], _c: list[Any]) -> dict[str, Any]:
        if tool == "search_tickets" and args.get("gate_status") == "pending":
            return {"total": 0, "items": []}
        if tool == "search_tickets":
            return {
                "total": 2,
                "items": [
                    {"key": "KAN-31", "summary": "[DONE] Immediate pass"},
                    {"key": "KAN-32", "summary": "[DONE] Immediate bounce"},
                ],
            }
        if tool == "read_ticket":
            ident = args["identifier"]
            return {"key": ident, "summary": f"[DONE] {ident}"}
        if tool == "complete_work":
            if args["identifier"] == "KAN-31":
                return {"key": "KAN-31", "state": "Done"}
            return {"key": "KAN-32", "state": "In Progress", "verdict": "NEEDS_WORK"}
        return {"key": args.get("identifier", "")}

    live_summary = mod.drain_queue(_FakeMcpClient(live_handler), live_cfg, sleep_fn=lambda _s: None)
    assert live_summary.done == 1
    assert live_summary.bounced == 1


def test_atomic_state_cleanup_and_sse_yaml_edge_branches(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Cover atomic write failure cleanup, SSE fallback, and YAML quote/comment branches."""
    err_state_path = tmp_path / "atomic_fail" / "state.json"

    def fail_replace(_self: Path, _target: Path) -> Path:
        err_msg = "disk full"
        raise OSError(err_msg)

    monkeypatch.setattr(Path, "replace", fail_replace)
    with pytest.raises(OSError, match="disk full"):
        mod.save_state_file_atomic(err_state_path, {"version": 1, "tickets": {}})
    assert not list((tmp_path / "atomic_fail").glob(".gate-queue-state-*.tmp"))

    sse_fallback = 'data: {"jsonrpc": "2.0", "method": "ping"}\n\n'
    assert mod._parse_sse_jsonrpc(sse_fallback, 99) == {  # noqa: SLF001
        "jsonrpc": "2.0",
        "method": "ping",
    }
    assert mod.parse_inline_safe_yaml('k: "a \\" # b" # tail\nn: [1, [2, 3]]\n') == {
        "k": 'a " # b',
        "n": [1, [2, 3]],
    }
    assert mod._strip_yaml_comment("s: 'a # b' # tail") == "s: 'a # b'"  # noqa: SLF001
    assert mod._is_gate_pending_ticket({"gate": {"status": "approved"}}) is False  # noqa: SLF001

    monkeypatch.setattr(mod, "_MAX_PENDING_POLLS", 1)
    assert (
        mod._poll_until_gate_settles(  # noqa: SLF001
            _FakeMcpClient(lambda _t, _a, _c: {"key": "KAN-1", "gate_status": "pending"}),
            ticket_key="KAN-1",
            poll_seconds=5,
            sleep_fn=lambda _s: None,
        )
        == "bounced"
    )
