# Copyright 2026 Kanban Platform Contributors
# Apache-2.0 License. See LICENSE for details.
"""Unit tests for docs/tickets/publish_to_board.py security hardening (KAN-981)."""

from __future__ import annotations

import email.message
import errno
import io
import json
import os
import subprocess
import sys
import time
import urllib.error
import urllib.request
from typing import TYPE_CHECKING, Literal, Self

import pytest

from docs.tickets import publish_to_board as mod

if TYPE_CHECKING:
    from pathlib import Path


class _FakeResp:
    """Minimal urllib response context manager."""

    def __init__(self, body: bytes) -> None:
        self._body = body

    def read(self, amt: int = -1) -> bytes:
        return self._body if amt < 0 else self._body[:amt]

    def __enter__(self) -> Self:
        return self

    def __exit__(self, *_args: object) -> Literal[False]:
        return False


def _http_error(
    url: str,
    code: int,
    msg: str,
    body: bytes = b"",
    headers: dict[str, str] | None = None,
) -> urllib.error.HTTPError:
    hdrs = email.message.Message()
    for k, v in (headers or {}).items():
        hdrs[k] = v
    return urllib.error.HTTPError(url, code, msg, hdrs, io.BytesIO(body))


def test_validate_server_url_and_workspace_slug() -> None:
    """Require HTTPS or loopback HTTP without credentials; reject bad workspace slugs."""
    assert mod.validate_server_url("https://kanban.example.com/") == "https://kanban.example.com"
    assert mod.validate_server_url("http://127.0.0.1:8080") == "http://127.0.0.1:8080"
    assert mod.validate_server_url("http://localhost:8080/") == "http://localhost:8080"
    assert mod.validate_server_url("http://[::1]:8080") == "http://[::1]:8080"

    for bad_url, pattern in (
        ("", "Invalid server URL"),
        ("https://kanban.example.com/\x00bad", "Invalid server URL"),
        ("https://kanban.example.com/\x85bad", "Invalid server URL"),
        ("https://kanban.example.com/\ud800", "Invalid server URL"),
        ("ftp://kanban.example.com", "Unsupported server URL scheme"),
        ("https://", "must include a hostname"),
        ("https://user" + ":pass@kanban.example.com", "must not embed credentials"),
        ("https://kanban.example.com?a=1", "query or fragment"),
        ("https://kanban.example.com#frag", "query or fragment"),
        ("https://kanban.example.com:99999", "invalid port"),
        ("https://kanban.example.com:notaport", "invalid port"),
        ("http://example.com", "only allowed for loopback"),
        ("http://192.168.1.101:8921", "only allowed for loopback"),
    ):
        with pytest.raises(ValueError, match=pattern):
            mod.validate_server_url(bad_url)

    assert mod.validate_workspace_slug("kanban") == "kanban"
    assert mod.validate_workspace_slug("my_ws.1-2") == "my_ws.1-2"
    for bad_ws in ("", "../etc", "a/b", "ws?x=1", "ws#frag"):
        with pytest.raises(ValueError, match="Invalid workspace slug"):
            mod.validate_workspace_slug(bad_ws)


def test_load_api_key_strict_sources(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    """Read API key strictly from KANBAN_API_KEY_FILE pointer or KANBAN_API_KEY env var."""
    monkeypatch.delenv("KANBAN_API_KEY", raising=False)
    monkeypatch.delenv("KANBAN_API_KEY_FILE", raising=False)
    assert mod.load_api_key() == ""

    monkeypatch.setenv("KANBAN_API_KEY", "env-key-123")
    assert mod.load_api_key() == "env-key-123"

    monkeypatch.setenv("KANBAN_API_KEY", "bad key")
    with pytest.raises(ValueError, match="invalid control or whitespace"):
        mod.load_api_key()

    secret_file = tmp_path / "api_key.txt"
    secret_file.write_text("file-key-456\n", encoding="utf-8")
    monkeypatch.setenv("KANBAN_API_KEY_FILE", str(secret_file))
    assert mod.load_api_key() == "file-key-456"

    bad_file = tmp_path / "bad_key.txt"
    bad_file.write_text("   \n", encoding="utf-8")
    monkeypatch.setenv("KANBAN_API_KEY_FILE", str(bad_file))
    with pytest.raises(ValueError, match="single non-empty key token"):
        mod.load_api_key()

    symlink_key = tmp_path / "link_key.txt"
    symlink_key.symlink_to(secret_file)
    monkeypatch.setenv("KANBAN_API_KEY_FILE", str(symlink_key))
    with pytest.raises(RuntimeError, match="Symlink refused"):
        mod.load_api_key()

    monkeypatch.setenv("KANBAN_API_KEY_FILE", "bad\x85path")
    with pytest.raises(ValueError, match="Invalid KANBAN_API_KEY_FILE"):
        mod.load_api_key()


def test_load_mcp_defaults_ignores_repo_local_settings_and_api_key(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Never auto-load repo-local .gemini/settings.json or API keys from mcp_config.json."""
    assert not hasattr(mod, "PROJECT_GEMINI_SETTINGS")
    fake_cfg = tmp_path / "mcp_config.json"
    fake_cfg.write_text(
        json.dumps(
            {
                "mcpServers": {
                    "kanban": {
                        "env": {
                            "KANBAN_SERVER": "https://cfg.example.com",
                            "KANBAN_WORKSPACE": "cfg-ws",
                            "KANBAN_PROJECT": "CFG",
                            "KANBAN_API_KEY": "should-never-load",
                        }
                    }
                }
            }
        ),
        encoding="utf-8",
    )
    monkeypatch.delenv("KANBAN_SERVER", raising=False)
    monkeypatch.delenv("KANBAN_WORKSPACE", raising=False)
    monkeypatch.delenv("KANBAN_PROJECT", raising=False)
    monkeypatch.setattr(mod, "MCP_CONFIG_PATH", fake_cfg)
    defaults = mod.load_mcp_defaults()
    assert defaults == {
        "server": "https://cfg.example.com",
        "workspace": "cfg-ws",
        "project": "CFG",
    }
    assert "api_key" not in defaults

    # Symlinked mcp_config.json is ignored and server falls back to default
    link_cfg = tmp_path / "link_mcp.json"
    link_cfg.symlink_to(fake_cfg)
    monkeypatch.setattr(mod, "MCP_CONFIG_PATH", link_cfg)
    fallback = mod.load_mcp_defaults()
    assert fallback["workspace"] == ""
    assert fallback["server"] == "https://kanban.hackedyour.info"


def test_nofollow_helpers_and_symlink_rejection(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Reject symlinks, parent symlinks, ELOOP, non-regular files, and oversized reads."""
    target = tmp_path / "real.txt"
    target.write_text("hello", encoding="utf-8")
    assert mod._read_text_nofollow(target, label="test") == "hello"  # noqa: SLF001

    link_file = tmp_path / "link.txt"
    link_file.symlink_to(target)
    with pytest.raises(RuntimeError, match="Symlink refused"):
        mod._read_text_nofollow(link_file, label="test")  # noqa: SLF001

    real_dir = tmp_path / "real_dir"
    real_dir.mkdir()
    link_dir = tmp_path / "link_dir"
    link_dir.symlink_to(real_dir)
    with pytest.raises(RuntimeError, match="Symlink parent directory refused"):
        mod._read_text_nofollow(link_dir / "x.txt", label="test")  # noqa: SLF001

    with pytest.raises(RuntimeError, match="not a regular file"):
        mod._read_text_nofollow(real_dir, label="dir")  # noqa: SLF001

    with pytest.raises(RuntimeError, match="exceeds maximum allowed size"):
        mod._read_text_nofollow(target, label="big", max_bytes=2)  # noqa: SLF001

    with pytest.raises(RuntimeError, match="Unable to read"):
        mod._read_text_nofollow(tmp_path / "missing.txt", label="missing")  # noqa: SLF001

    out = tmp_path / "out" / "data.json"
    mod._write_text_nofollow_atomic(out, '{"ok": true}\n', label="out")  # noqa: SLF001
    assert out.read_text(encoding="utf-8") == '{"ok": true}\n'

    with pytest.raises(RuntimeError, match="Symlink refused"):
        mod._write_text_nofollow_atomic(link_file, "clobber", label="out")  # noqa: SLF001

    with pytest.raises(RuntimeError, match="Symlink parent directory refused"):
        mod._write_text_nofollow_atomic(link_dir / "x.txt", "clobber", label="out")  # noqa: SLF001

    def raise_eloop(*_args: object, **_kwargs: object) -> int:
        raise OSError(errno.ELOOP, "Too many levels of symbolic links")

    monkeypatch.setattr(os, "open", raise_eloop)
    with pytest.raises(RuntimeError, match="Symlink refused"):
        mod._read_text_nofollow(target, label="eloop")  # noqa: SLF001


def test_markdown_to_html_passes_sandbox(monkeypatch: pytest.MonkeyPatch) -> None:
    """Invoke /usr/bin/pandoc with --sandbox flag."""
    seen_cmd: list[str] = []

    def fake_run(cmd: list[str], **_kwargs: object) -> subprocess.CompletedProcess[bytes]:
        seen_cmd.extend(cmd)
        return subprocess.CompletedProcess(cmd, 0, stdout=b"<p>hi</p>\n", stderr=b"")

    monkeypatch.setattr(subprocess, "run", fake_run)
    assert mod.markdown_to_html("hi") == "<p>hi</p>"
    assert seen_cmd == ["/usr/bin/pandoc", "--sandbox", "-f", "gfm", "-t", "html", "--no-highlight"]


def test_retry_after_strict_ascii_and_cap() -> None:
    """Accept only strict ASCII digits for Retry-After and cap at MAX_RETRY_AFTER_SECONDS."""
    assert mod._parse_retry_after_seconds("5", 0) == 6.0  # noqa: SLF001
    assert mod._parse_retry_after_seconds("999", 0) == mod.MAX_RETRY_AFTER_SECONDS  # noqa: SLF001
    assert mod._parse_retry_after_seconds("9" * 20, 0) == mod.MAX_RETRY_AFTER_SECONDS  # noqa: SLF001
    # Unicode digit must fall back instead of passing .isdigit()
    assert mod._parse_retry_after_seconds("\u0662", 0) == 15.0  # noqa: SLF001
    assert mod._parse_retry_after_seconds("Wed, 21 Oct 2015 07:28:00 GMT", 1) == 30.0  # noqa: SLF001
    assert mod._parse_retry_after_seconds(None, 5) == mod.MAX_RETRY_AFTER_SECONDS  # noqa: SLF001


def test_no_redirect_and_project_resolution_guards(monkeypatch: pytest.MonkeyPatch) -> None:
    """Block redirects and enforce NETALERTXN guard on canonical identifier after lookup."""
    handler = mod.NoRedirectHandler()
    req = urllib.request.Request("https://kanban.example.com/api/v1/workspaces/ws/projects/")
    with pytest.raises(RuntimeError, match="HTTP redirect"):
        handler.redirect_request(req, None, 302, "Found", {}, "https://evil.example.com/")

    secret = "super-secret-api-key-value"
    assert mod.redact_secret(f"err {secret}", secret) == "err [REDACTED]"
    assert mod.redact_secret("err", "") == "err"

    client = mod.PlaneClient("https://kanban.example.com", "kanban", "AliasName", secret)
    monkeypatch.setattr(
        client.opener,
        "open",
        lambda *_a, **_kw: _FakeResp(
            json.dumps(
                {"results": [{"id": "u1", "identifier": "NETALERTXN", "name": "AliasName"}]}
            ).encode("utf-8")
        ),
    )
    with pytest.raises(RuntimeError, match="NETALERTXN"):
        client.resolve_project_and_states()

    monkeypatch.setattr(
        client.opener,
        "open",
        lambda *_a, **_kw: _FakeResp(json.dumps({"results": []}).encode("utf-8")),
    )
    with pytest.raises(RuntimeError, match="not found"):
        client.resolve_project_and_states()

    responses = iter(
        [
            _FakeResp(
                json.dumps(
                    {"results": [{"id": "p1", "identifier": "KANBA", "name": "AliasName"}]}
                ).encode("utf-8")
            ),
            _FakeResp(json.dumps({"results": [{"id": "s1", "name": " Backlog "}]}).encode("utf-8")),
        ]
    )
    monkeypatch.setattr(client.opener, "open", lambda *_a, **_kw: next(responses))
    client.resolve_project_and_states()
    assert client.actual_identifier == "KANBA"
    assert client.states == {"backlog": "s1"}


def test_plane_client_bounds_retries_and_secret_redaction(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Bound response/error reads, scrub secrets from errors, and honor 429 Retry-After."""
    secret = "super-secret-api-key-value"
    client = mod.PlaneClient("https://kanban.example.com", "kanban", "KANBA", secret)
    err_url = "https://kanban.example.com/x"

    monkeypatch.setattr(
        client.opener,
        "open",
        lambda *_a, **_kw: _FakeResp(b"x" * (mod.MAX_RESPONSE_BYTES + 1)),
    )
    with pytest.raises(RuntimeError, match="exceeded"):
        client.call("projects/")

    def raise_500(*_a: object, **_kw: object) -> _FakeResp:
        raise _http_error(
            err_url,
            500,
            "Internal Server Error",
            body=(f"leak={secret} " + "A" * (mod.MAX_ERROR_BYTES + 100)).encode("utf-8"),
        )

    monkeypatch.setattr(client.opener, "open", raise_500)
    with pytest.raises(RuntimeError) as exc_info:
        client.call("projects/")
    assert secret not in str(exc_info.value)
    assert "[REDACTED]" in str(exc_info.value)
    assert len(str(exc_info.value)) < mod.MAX_ERROR_BYTES + 200

    sleeps: list[float] = []
    monkeypatch.setattr(time, "sleep", sleeps.append)
    calls = {"n": 0}

    def retry_once(*_a: object, **_kw: object) -> _FakeResp:
        calls["n"] += 1
        if calls["n"] == 1:
            raise _http_error(err_url, 429, "Too Many Requests", headers={"Retry-After": "2"})
        return _FakeResp(b"")

    monkeypatch.setattr(client.opener, "open", retry_once)
    assert client.call("projects/") == {}
    assert sleeps == [3.0]

    def raise_url_err(*_a: object, **_kw: object) -> _FakeResp:
        msg = f"boom {secret}"
        raise urllib.error.URLError(msg)

    monkeypatch.setattr(client.opener, "open", raise_url_err)
    with pytest.raises(RuntimeError) as url_exc:
        client.call("projects/")
    assert secret not in str(url_exc.value)
    assert "[REDACTED]" in str(url_exc.value)

    def always_429(*_a: object, **_kw: object) -> _FakeResp:
        raise _http_error(err_url, 429, "Too Many Requests")

    monkeypatch.setattr(client.opener, "open", always_429)
    with pytest.raises(RuntimeError, match="HTTP 429"):
        client.call("projects/")


def test_load_tickets_render_and_update_index(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Validate DAG loading, cycle/unknown/frontmatter errors, rendering, and index update."""
    tickets_dir = tmp_path / "tickets"
    tickets_dir.mkdir()
    monkeypatch.setattr(mod, "TICKETS_DIR", tickets_dir)
    monkeypatch.setattr(mod, "INDEX_FILE", tickets_dir / "INDEX.md")

    (tickets_dir / "KB-E0.md").write_text(
        "---\nid: KB-E0\ntitle: Epic 0\n---\nEpic referencing KB-P0-01 and <TICKET_ID>.\n",
        encoding="utf-8",
    )
    (tickets_dir / "KB-P0-01.md").write_text(
        "---\nid: KB-P0-01\ntitle: Ticket 1\nepic: KB-E0\n---\n"
        "Body for <TICKET_ID> and KB-P0-01.\n",
        encoding="utf-8",
    )
    (tickets_dir / "KB-P0-02.md").write_text(
        "---\nid: KB-P0-02\ntitle: Ticket 2\nepic: KB-E0\ndepends_on: [KB-P0-01]\n---\n"
        "Needs KB-P0-01 and KB-P9-99.\n",
        encoding="utf-8",
    )
    epics, tickets, waves = mod.load_all_tickets()
    assert list(epics.keys()) == ["KB-E0"]
    assert waves == [["KB-P0-01"], ["KB-P0-02"]]
    assert "KAN-1" in mod.render_final_markdown(
        "KB-P0-02", "KAN-2", tickets["KB-P0-02"][1], {"KB-P0-01": {"key": "KAN-1"}}
    )
    assert "KAN-2 (KB-P0-02)" in mod.render_final_markdown("KB-P0-02", "KAN-2", "KB-P0-02", {})

    mod.update_index_md({"KB-P0-01": {"key": "KAN-1"}})
    idx_file = tickets_dir / "INDEX.md"
    idx_file.write_text("| `KB-P0-01` | `TBD` |\n", encoding="utf-8")
    mod.update_index_md({"KB-P0-01": {"key": "KAN-1"}})
    assert "| `KB-P0-01` | `KAN-1` |" in idx_file.read_text(encoding="utf-8")

    real_idx = tickets_dir / "real_index.md"
    real_idx.write_text("x", encoding="utf-8")
    idx_file.unlink()
    idx_file.symlink_to(real_idx)
    with pytest.raises(RuntimeError, match="Symlink refused"):
        mod.update_index_md({"KB-P0-01": {"key": "KAN-1"}})

    bad_dir = tmp_path / "bad_tickets"
    bad_dir.mkdir()
    monkeypatch.setattr(mod, "TICKETS_DIR", bad_dir)
    (bad_dir / "KB-P0-01.md").write_text("no frontmatter", encoding="utf-8")
    with pytest.raises(ValueError, match="Missing YAML frontmatter"):
        mod.load_all_tickets()

    (bad_dir / "KB-P0-01.md").write_text(
        "---\nid: KB-P0-01\ndepends_on: [KB-P9-99]\n---\nx\n", encoding="utf-8"
    )
    with pytest.raises(ValueError, match="unknown"):
        mod.load_all_tickets()

    (bad_dir / "KB-P0-01.md").write_text(
        "---\nid: KB-P0-01\ndepends_on: [KB-P0-02]\n---\nx\n", encoding="utf-8"
    )
    (bad_dir / "KB-P0-02.md").write_text(
        "---\nid: KB-P0-02\ndepends_on: [KB-P0-01]\n---\nx\n", encoding="utf-8"
    )
    with pytest.raises(ValueError, match="Cycle detected"):
        mod.load_all_tickets()


def test_main_rejects_api_key_flag_and_runs_hardened_publish(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    """Reject --api-key CLI flag, dry-run cleanly, guard NETALERTXN, and publish end-to-end."""
    tickets_dir = tmp_path / "tickets"
    tickets_dir.mkdir()
    (tickets_dir / "KB-E0.md").write_text(
        "---\nid: KB-E0\ntitle: Epic\n---\nEpic body.\n", encoding="utf-8"
    )
    (tickets_dir / "KB-P0-01.md").write_text(
        "---\nid: KB-P0-01\ntitle: First\nepic: KB-E0\n---\nTicket body <TICKET_ID>.\n",
        encoding="utf-8",
    )
    (tickets_dir / "INDEX.md").write_text("| `KB-P0-01` | `TBD` |\n", encoding="utf-8")

    monkeypatch.setattr(mod, "TICKETS_DIR", tickets_dir)
    monkeypatch.setattr(mod, "MAPPING_FILE", tickets_dir / "board_mapping.json")
    monkeypatch.setattr(mod, "INDEX_FILE", tickets_dir / "INDEX.md")
    monkeypatch.setattr(mod, "MCP_CONFIG_PATH", tmp_path / "no_mcp.json")
    monkeypatch.setattr(time, "sleep", lambda _s: None)
    monkeypatch.setattr(mod, "markdown_to_html", lambda md: f"<p>{md}</p>")

    monkeypatch.setattr(sys, "argv", ["publish_to_board.py", "--api-key", "secret"])
    with pytest.raises(SystemExit) as exc:
        mod.main()
    assert exc.value.code == 2

    monkeypatch.setattr(
        sys,
        "argv",
        ["publish_to_board.py", "--dry-run", "--workspace", "ws", "--project", "NETALERTXN"],
    )
    assert mod.main() == 0
    assert "NETALERTXN" in capsys.readouterr().out

    monkeypatch.setenv("KANBAN_API_KEY", "test-key")
    monkeypatch.setattr(
        sys,
        "argv",
        [
            "publish_to_board.py",
            "--server",
            "http://evil.example.com",
            "--workspace",
            "ws",
            "--project",
            "KAN",
        ],
    )
    assert mod.main() == 2

    monkeypatch.delenv("KANBAN_API_KEY", raising=False)
    monkeypatch.delenv("KANBAN_API_KEY_FILE", raising=False)
    monkeypatch.setattr(
        sys, "argv", ["publish_to_board.py", "--workspace", "ws", "--project", "KAN"]
    )
    assert mod.main() == 2

    monkeypatch.setenv("KANBAN_API_KEY", "test-key")
    monkeypatch.setattr(
        sys,
        "argv",
        [
            "publish_to_board.py",
            "--server",
            "https://k.example.com",
            "--workspace",
            "ws",
            "--project",
            "NETALERTXN",
        ],
    )
    assert mod.main() == 2

    seq = {"n": 0}
    alias_mode = {"netalert": True}

    def fake_open(req: urllib.request.Request, **_kw: object) -> _FakeResp:
        url = req.full_url
        method = req.get_method()
        if url.endswith("/projects/"):
            ident = "NETALERTXN" if alias_mode["netalert"] else "KAN"
            payload = {"results": [{"id": "p1", "identifier": ident, "name": "Alias"}]}
            return _FakeResp(json.dumps(payload).encode())
        if url.endswith("/states/"):
            return _FakeResp(json.dumps({"results": [{"id": "s1", "name": "Backlog"}]}).encode())
        if method == "POST" and url.endswith("/issues/"):
            seq["n"] += 1
            return _FakeResp(json.dumps({"id": f"u-{seq['n']}", "sequence_id": seq["n"]}).encode())
        return _FakeResp(b"{}")

    monkeypatch.setattr(
        urllib.request.OpenerDirector, "open", lambda _s, req, **kw: fake_open(req, **kw)
    )
    monkeypatch.setattr(
        sys,
        "argv",
        [
            "publish_to_board.py",
            "--server",
            "https://k.example.com",
            "--workspace",
            "ws",
            "--project",
            "Alias",
            "--delay-ms",
            "0",
        ],
    )
    assert mod.main() == 2
    assert "NETALERTXN" in capsys.readouterr().err

    alias_mode["netalert"] = False
    assert mod.main() == 0
    mapping = json.loads((tickets_dir / "board_mapping.json").read_text(encoding="utf-8"))
    assert mapping["KB-E0"]["key"] == "KAN-1"
    assert mapping["KB-P0-01"]["key"] == "KAN-2"

    # Re-run skips already-mapped items cleanly
    assert mod.main() == 0
