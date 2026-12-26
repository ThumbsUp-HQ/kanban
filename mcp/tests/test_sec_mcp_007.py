# Copyright 2026 Kanban Platform Contributors
# Apache-2.0 License. See LICENSE for details.
"""Security and regression tests for KAN-677 (SEC-MCP-007, CWE-319).

Validates:
1. HTTPS enforcement in auth_login / auth_status (loopback-only cleartext http://)
   and OAuth PKCE state generation + verification.
2. Symlink TOCTOU elimination via O_NOFOLLOW + os.fchmod(fd, 0o600) in
   save_credentials / load_credentials and safe TOML string/key escaping.
3. Restriction of @path file reads strictly to prose/markdown (and structured/label)
   fields so @handle or @/etc/passwd in non-prose fields stays literal.
4. Secret redaction via redact_secrets() before --json and --jsonl serialization
   with expanded _SECRET_KEY_NAMES preserving non-secret keys (fencing_token,
   next_cursor, page_token, confirmation_token).
"""

from __future__ import annotations

import errno
import io
import json
import os
import re
import sys
import tomllib
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
from typing import Any

import httpx
import pytest

from mcp.cli.auth import (
    ResolvedConfig,
    auth_login,
    auth_logout,
    auth_status,
    get_credentials_path,
    load_credentials,
    resolve_config,
    save_credentials,
    validate_cli_url,
)
from mcp.cli.schema_cli import (
    _normalize_parsed_arguments,
    _parse_structured_value,
    execute_tool_action,
    parse_and_execute_cli,
)
from mcp.registry import Surface, ToolSpec
from mcp.surfaces.admin import build_admin_registry
from mcp.surfaces.agent import create_agent_registry
from mcp.surfaces.docs import build_docs_registry
from mcp.tests.cli.test_kanban_cli_parity import _build_mock_parity_client
from mcp.yaml_out import dump_yaml, redact_secrets


@pytest.fixture(autouse=True)
def _isolated_cli_env(monkeypatch: pytest.MonkeyPatch, tmp_path: Path) -> None:
    """Isolate config dir and clear ambient KANBAN_* env vars for each test."""
    for var in (
        "KANBAN_URL",
        "KANBAN_WORKSPACE",
        "KANBAN_PROJECT",
        "KANBAN_API_KEY",
        "KANBAN_TOKEN",
        "XDG_CONFIG_HOME",
    ):
        monkeypatch.delenv(var, raising=False)
    monkeypatch.setenv("KANBAN_CONFIG_DIR", str(tmp_path / "cfg"))


def _extract_state_from_stdout(output: str) -> str:
    """Extract the OAuth state parameter printed inside the authorize URL."""
    match = re.search(r"[?&]state=([^&\s]+)", output)
    assert match is not None, f"Missing state query parameter in auth output: {output}"
    return match.group(1)


# ---------------------------------------------------------------------------
# Test Case 1: Authorized Happy-Path Non-Regression (Positive)
# ---------------------------------------------------------------------------


def test_case_1_authorized_happy_path_auth_and_credentials(
    monkeypatch: pytest.MonkeyPatch,
    tmp_path: Path,
    capsys: pytest.CaptureFixture[str],
) -> None:
    """HTTPS and loopback auth_login/auth_status, credentials roundtrip, and prose @file work."""
    # 1a. validate_cli_url accepts HTTPS and loopback HTTP
    assert validate_cli_url("https://kanban.example.com/") == "https://kanban.example.com"
    assert validate_cli_url("http://localhost:8080/") == "http://localhost:8080"
    assert validate_cli_url("http://127.0.0.1:8080") == "http://127.0.0.1:8080"
    assert validate_cli_url("http://[::1]:8080") == "http://[::1]:8080"

    # 1b. PKCE flow over HTTPS with full callback URL carrying matching state
    def _pkce_handler(request: httpx.Request) -> httpx.Response:
        if request.url.path == "/oauth/token":
            return httpx.Response(200, json={"access_token": "tok_https_pkce_ok"})
        return httpx.Response(404)

    https_client = httpx.Client(
        transport=httpx.MockTransport(_pkce_handler),
        base_url="https://kanban.example.com",
    )

    def _callback_with_matching_state(_prompt: str) -> str:
        captured = capsys.readouterr()
        state_val = _extract_state_from_stdout(captured.out)
        return f"http://127.0.0.1:54321/callback?code=code_ok_99&state={state_val}"

    monkeypatch.setattr("builtins.input", _callback_with_matching_state)
    assert auth_login("https://kanban.example.com", client=https_client) == 0
    assert load_credentials()["api_key"] == "tok_https_pkce_ok"

    # 1c. auth_status over HTTPS and loopback HTTP
    def _status_handler(request: httpx.Request) -> httpx.Response:
        if request.url.path == "/api/v1/auth/session":
            return httpx.Response(200, json={"user": {"handle": "@sec_admin"}})
        return httpx.Response(404)

    status_client_https = httpx.Client(
        transport=httpx.MockTransport(_status_handler),
        base_url="https://kanban.example.com",
    )
    tok_https_ok = "tok_https_pkce_ok"
    cfg_https = ResolvedConfig(
        url="https://kanban.example.com",
        workspace="eng",
        project="KAN",
        token=tok_https_ok,
    )
    assert auth_status(cfg_https, client=status_client_https) == 0

    status_client_loopback = httpx.Client(
        transport=httpx.MockTransport(_status_handler),
        base_url="http://[::1]:8080",
    )
    cfg_v6 = ResolvedConfig(
        url="http://[::1]:8080",
        workspace=None,
        project=None,
        token=tok_https_ok,
    )
    assert auth_status(cfg_v6, client=status_client_loopback) == 0

    # 1d. save_credentials / load_credentials roundtrip with special characters and 0600 mode
    special_token = 'tok_\\slash_"quote"_\nline2_\ttab_👍'
    save_credentials({"api_key": special_token, "retries": 2, "enabled": True, "ratio": 1.5})
    cred_path = get_credentials_path()
    assert (cred_path.stat().st_mode & 0o777) == 0o600
    loaded = load_credentials()
    assert loaded == {
        "api_key": special_token,
        "retries": 2,
        "enabled": True,
        "ratio": 1.5,
    }

    # 1e. @file.md on prose fields and @file.json on labels/verification_proof still work
    md_file = tmp_path / "prose.md"
    md_file.write_text("# Plan\nStep 1: Harden CLI.", encoding="utf-8")
    labels_file = tmp_path / "labels.json"
    labels_file.write_text('["security", "cli"]', encoding="utf-8")

    agent_reg = create_agent_registry()
    create_spec = agent_reg.get("create_ticket")
    begin_spec = agent_reg.get("begin_work")
    assert create_spec is not None
    assert begin_spec is not None

    norm_create = _normalize_parsed_arguments(
        create_spec,
        {
            "project": "KAN",
            "summary": "Keep literal @alice in summary",
            "description_markdown": f"@{md_file}",
            "labels": f"@{labels_file}",
        },
    )
    assert norm_create["description_markdown"] == "# Plan\nStep 1: Harden CLI."
    assert norm_create["labels"] == ["security", "cli"]
    assert norm_create["summary"] == "Keep literal @alice in summary"

    norm_begin = _normalize_parsed_arguments(
        begin_spec,
        {"identifier": "KAN-677", "plan_markdown": f"@{md_file}"},
    )
    assert norm_begin["plan_markdown"] == "# Plan\nStep 1: Harden CLI."


@pytest.mark.asyncio
async def test_case_1_non_secret_fields_preserved_in_yaml_json_jsonl(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Legitimate fields like fencing_token, next_cursor, page_token stay intact."""
    payload: dict[str, Any] = {
        "key": "KAN-677",
        "fencing_token": 42,
        "next_cursor": "cur_page_2",
        "page_token": "ptok_abc",
        "confirmation_token": "kb_del_confirm_123",
        "color_token": "sky",
        "token_kind": "api_key",
        "items": [
            {
                "key": "KAN-677",
                "fencing_token": 7,
                "page_token": "ptok_item",
            }
        ],
    }

    # YAML preserves all non-secret tokens
    yaml_rendered = dump_yaml(payload)
    assert "fencing_token: 42" in yaml_rendered
    assert "next_cursor: cur_page_2" in yaml_rendered
    assert "page_token: ptok_abc" in yaml_rendered
    assert "confirmation_token: kb_del_confirm_123" in yaml_rendered

    # --json and --jsonl preserve all non-secret tokens
    spec = ToolSpec(
        name="probe_non_secret",
        description="Probe non-secret preservation",
        surface=Surface.AGENT,
        input_schema={"type": "object", "properties": {}},
        handler=lambda _args: dict(payload),
    )
    cfg = ResolvedConfig(url="https://kanban.example.com", workspace=None, project=None, token=None)

    cap_json = io.StringIO()
    monkeypatch.setattr(sys, "stdout", cap_json)
    assert await execute_tool_action(Surface.AGENT, spec, {}, cfg, json_mode=True) == 0
    parsed_json = json.loads(cap_json.getvalue())
    assert parsed_json["fencing_token"] == 42
    assert parsed_json["next_cursor"] == "cur_page_2"
    assert parsed_json["page_token"] == "ptok_abc"
    assert parsed_json["confirmation_token"] == "kb_del_confirm_123"
    assert parsed_json["color_token"] == "sky"
    assert parsed_json["token_kind"] == "api_key"


# ---------------------------------------------------------------------------
# Test Case 2: Exploit / Bypass Closure (SEC-MCP-007 Negative Security Invariant)
# ---------------------------------------------------------------------------


def test_case_2_cleartext_http_and_oauth_state_rejected(
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
) -> None:
    """Remote cleartext http:// and mismatched/missing OAuth state fail closed."""
    insecure_urls = [
        "http://example.com",
        "http://example.com:8080",
        "http://192.168.1.50:8080",
        "http://localhost.evil.com:8080",
        "http://127.0.0.1.nip.io:8080",
        "http://0.0.0.0:8080",
        "ftp://kanban.example.com",
        "https://",
        "",
    ]

    tok_test = "tok_check"
    for bad_url in insecure_urls:
        with pytest.raises(ValueError, match=r"base URL|strictly prohibited"):
            auth_login(bad_url)
        with pytest.raises(ValueError, match=r"base URL|strictly prohibited"):
            auth_login(bad_url, token=tok_test)
        with pytest.raises(ValueError, match=r"base URL|strictly prohibited"):
            auth_status(ResolvedConfig(url=bad_url, workspace=None, project=None, token=None))
        with pytest.raises(ValueError, match=r"base URL|strictly prohibited"):
            auth_status(ResolvedConfig(url=bad_url, workspace=None, project=None, token=tok_test))

    # Also reject if pre-built httpx.Client has insecure remote http:// base_url
    bad_client = httpx.Client(base_url="http://example.com")
    with pytest.raises(ValueError, match="strictly prohibited for remote hosts"):
        auth_login("https://kanban.example.com", client=bad_client)
    with pytest.raises(ValueError, match="strictly prohibited for remote hosts"):
        auth_status(
            ResolvedConfig(
                url="https://kanban.example.com", workspace=None, project=None, token=tok_test
            ),
            client=bad_client,
        )
    bad_client.close()

    # Credentials file must NOT have been created by any failed auth_login call
    assert not get_credentials_path().exists()

    # Mismatched OAuth state in callback URL rejected fail-closed
    token_calls = 0

    def _pkce_spy(request: httpx.Request) -> httpx.Response:
        nonlocal token_calls
        token_calls += 1
        if request.url.path == "/oauth/token":
            return httpx.Response(200, json={"access_token": "should_never_persist"})
        return httpx.Response(404)

    client = httpx.Client(
        transport=httpx.MockTransport(_pkce_spy),
        base_url="https://kanban.example.com",
    )

    monkeypatch.setattr(
        "builtins.input",
        lambda _p: "http://127.0.0.1:54321/callback?code=stolen_code&state=attacker_forged_state",
    )
    assert auth_login("https://kanban.example.com", client=client) == 1
    assert token_calls == 0
    assert not get_credentials_path().exists()

    # Missing state parameter in callback URL rejected fail-closed
    monkeypatch.setattr(
        "builtins.input",
        lambda _p: "http://127.0.0.1:54321/callback?code=code_no_state",
    )
    assert auth_login("https://kanban.example.com", client=client) == 1
    assert token_calls == 0

    # OAuth error parameter in callback rejected fail-closed
    monkeypatch.setattr(
        "builtins.input",
        lambda _p: "http://127.0.0.1:54321/callback?error=access_denied",
    )
    assert auth_login("https://kanban.example.com", client=client) == 1
    assert token_calls == 0

    # Missing code parameter in callback rejected fail-closed
    def _missing_code_cb(_p: str) -> str:
        state_val = _extract_state_from_stdout(capsys.readouterr().out)
        return f"http://127.0.0.1:54321/callback?state={state_val}"

    monkeypatch.setattr("builtins.input", _missing_code_cb)
    assert auth_login("https://kanban.example.com", client=client) == 1
    assert token_calls == 0

    # Token response carrying mismatched state rejected fail-closed
    def _bad_resp_state_handler(request: httpx.Request) -> httpx.Response:
        if request.url.path == "/oauth/token":
            return httpx.Response(
                200,
                json={"access_token": "tok_bad_state", "state": "wrong_server_state"},
            )
        return httpx.Response(404)

    bad_state_client = httpx.Client(
        transport=httpx.MockTransport(_bad_resp_state_handler),
        base_url="https://kanban.example.com",
    )

    def _valid_cb(_p: str) -> str:
        state_val = _extract_state_from_stdout(capsys.readouterr().out)
        return f"code=valid_code&state={state_val}"

    monkeypatch.setattr("builtins.input", _valid_cb)
    assert auth_login("https://kanban.example.com", client=bad_state_client) == 1
    assert not get_credentials_path().exists()


def test_case_2_symlink_toctou_and_toml_injection_blocked(
    tmp_path: Path,
) -> None:
    """Symlinks (including dangling) rejected via O_NOFOLLOW; TOML injection neutralized."""
    cred_path = get_credentials_path()
    cred_path.parent.mkdir(parents=True, exist_ok=True, mode=0o700)

    # 2a. Existing symlink target rejected by both save_credentials and load_credentials
    victim = tmp_path / "victim_target.txt"
    victim.write_text("KEEP_ME_UNTOUCHED", encoding="utf-8")
    cred_path.symlink_to(victim)

    with pytest.raises(ValueError, match="must not be a symlink"):
        save_credentials({"api_key": "overwrite_attempt"})
    assert victim.read_text(encoding="utf-8") == "KEEP_ME_UNTOUCHED"

    with pytest.raises(ValueError, match="must not be a symlink"):
        load_credentials()

    # 2b. Dangling symlink rejected fail-closed by both save_credentials and load_credentials
    cred_path.unlink()
    cred_path.symlink_to(tmp_path / "nonexistent_victim.toml")

    with pytest.raises(ValueError, match="must not be a symlink"):
        save_credentials({"api_key": "create_through_dangling_link"})
    assert not (tmp_path / "nonexistent_victim.toml").exists()

    with pytest.raises(ValueError, match="must not be a symlink"):
        load_credentials()
    cred_path.unlink()

    # 2c. Verify O_NOFOLLOW and os.fchmod(fd, 0o600) are invoked on atomic open
    seen_flags: list[int] = []
    seen_fchmod: list[int] = []
    orig_open = os.open
    orig_fchmod = os.fchmod

    def _spy_open(path: str | os.PathLike[str], flags: int, mode: int | None = None) -> int:
        if Path(path) == cred_path:
            seen_flags.append(flags)
        return orig_open(path, flags) if mode is None else orig_open(path, flags, mode)

    def _spy_fchmod(fd: int, mode: int) -> None:
        seen_fchmod.append(mode)
        orig_fchmod(fd, mode)

    with pytest.MonkeyPatch.context() as mp:
        mp.setattr(os, "open", _spy_open)
        mp.setattr(os, "fchmod", _spy_fchmod)
        save_credentials({"api_key": "tok_atomic"})

    expected_nofollow = getattr(os, "O_NOFOLLOW", 0)
    assert any((f & expected_nofollow) == expected_nofollow for f in seen_flags)
    assert 0o600 in seen_fchmod

    # 2d. TOML newline, quote, backslash, and control-character injection neutralized
    injected_val = 'safe"\n[injected_section]\nadmin = true\nbad = "\\\r\n\x00\x07\x1b\x7f'
    injected_key = 'custom"\n[evil]\npwn'
    save_credentials({"api_key": injected_val, injected_key: "val"})

    raw_toml = cred_path.read_text(encoding="utf-8")
    raw_lines = [ln for ln in raw_toml.splitlines() if ln.strip()]
    assert len(raw_lines) == 2
    assert not any(ln.lstrip().startswith("[") for ln in raw_lines)

    parsed = tomllib.loads(raw_toml)
    assert set(parsed.keys()) == {"api_key", injected_key}
    assert parsed["api_key"] == injected_val
    assert parsed[injected_key] == "val"
    assert "injected_section" not in parsed
    assert "evil" not in parsed


def test_case_2_at_file_reads_blocked_on_non_prose_fields(tmp_path: Path) -> None:
    """@handle and @/etc/passwd in non-prose fields remain literal and never read files."""
    secret_file = tmp_path / "secret_passwd.txt"
    secret_file.write_text("root:x:0:0:root:/root:/bin/bash", encoding="utf-8")
    at_secret = f"@{secret_file}"

    agent_reg = create_agent_registry()
    admin_reg = build_admin_registry()

    create_spec = agent_reg.get("create_ticket")
    read_spec = agent_reg.get("read_ticket")
    search_spec = agent_reg.get("search_tickets")
    complete_spec = agent_reg.get("complete_work")
    principals_spec = admin_reg.get("manage_principals_and_groups")

    assert create_spec is not None
    assert read_spec is not None
    assert search_spec is not None
    assert complete_spec is not None
    assert principals_spec is not None

    # 1. assignees (array) with @handle and @<existing_file>
    norm_create = _normalize_parsed_arguments(
        create_spec,
        {
            "project": "KAN",
            "summary": at_secret,
            "assignees": ["@alice", at_secret, "@/etc/passwd"],
        },
    )
    assert norm_create["assignees"] == ["@alice", at_secret, "@/etc/passwd"]
    assert norm_create["summary"] == at_secret

    # Single string passed directly to array field assignees
    norm_single_assignee = _normalize_parsed_arguments(
        create_spec,
        {"project": "KAN", "summary": "Test", "assignees": at_secret},
    )
    assert norm_single_assignee["assignees"] == [at_secret]

    # 2. identifier (string)
    norm_read = _normalize_parsed_arguments(read_spec, {"identifier": at_secret})
    assert norm_read["identifier"] == at_secret

    # 3. query (string) and assignees (array)
    norm_search = _normalize_parsed_arguments(
        search_spec,
        {"query": "@/etc/passwd", "assignees": ["@bob", at_secret]},
    )
    assert norm_search["query"] == "@/etc/passwd"
    assert norm_search["assignees"] == ["@bob", at_secret]

    # 4. identifiers (array)
    norm_complete = _normalize_parsed_arguments(
        complete_spec,
        {"identifiers": [at_secret, "@/etc/passwd"]},
    )
    assert norm_complete["identifiers"] == [at_secret, "@/etc/passwd"]

    # 5. handle (string) on admin.manage_principals_and_groups
    norm_admin = _normalize_parsed_arguments(
        principals_spec,
        {"action": "get", "handle": at_secret, "principal": "@/etc/passwd"},
    )
    assert norm_admin["handle"] == at_secret
    assert norm_admin["principal"] == "@/etc/passwd"


@pytest.mark.asyncio
async def test_case_2_json_and_jsonl_redact_secrets(monkeypatch: pytest.MonkeyPatch) -> None:
    """--json and --jsonl outputs redact sensitive credential keys and free-text secrets."""
    secret_payload: dict[str, Any] = {
        "id": "card-1",
        "fencing_token": 11,
        "next_cursor": None,
        "client_secret": "raw_client_secret_val",
        "access_token": "raw_access_token_val",
        "refresh_token": "raw_refresh_token_val",
        "id_token": "raw_id_token_val",
        "api_key": "raw_api_key_val",
        "token": "raw_token_val",
        "password": "raw_password_val",
        "secret": "raw_secret_val",
        "signing_secret": "raw_signing_secret_val",
        "webhook_secret": "raw_webhook_secret_val",
        "private_key": "raw_private_key_val",
        "authorization": "Bearer raw_auth_header_val",
        "nested": {
            "Client_Secret": "upper_case_secret",
            "note": "Leaked sk-proj-1234567890abcdef1234567890abcdef1234567890 in note",
        },
        "items": [
            {
                "key": "KAN-1",
                "token": "item_secret_tok",
                "fencing_token": 99,
            }
        ],
    }

    spec = ToolSpec(
        name="secret_probe",
        description="Return sensitive payload",
        surface=Surface.ADMIN,
        input_schema={"type": "object", "properties": {}},
        handler=lambda _args: dict(secret_payload),
    )
    cfg = ResolvedConfig(url="https://kanban.example.com", workspace=None, project=None, token=None)

    # --json mode redaction
    cap_json = io.StringIO()
    monkeypatch.setattr(sys, "stdout", cap_json)
    assert await execute_tool_action(Surface.ADMIN, spec, {}, cfg, json_mode=True) == 0
    json_out = cap_json.getvalue()
    for leaked in (
        "raw_client_secret_val",
        "raw_access_token_val",
        "raw_refresh_token_val",
        "raw_id_token_val",
        "raw_api_key_val",
        "raw_token_val",
        "raw_password_val",
        "raw_secret_val",
        "raw_signing_secret_val",
        "raw_webhook_secret_val",
        "raw_private_key_val",
        "raw_auth_header_val",
        "upper_case_secret",
        "sk-proj-1234567890",
        "item_secret_tok",
    ):
        assert leaked not in json_out

    parsed = json.loads(json_out)
    assert parsed["client_secret"] == "***"
    assert parsed["access_token"] == "***"
    assert parsed["refresh_token"] == "***"
    assert parsed["token"] == "***"
    assert parsed["password"] == "***"
    assert parsed["signing_secret"] == "***"
    assert parsed["webhook_secret"] == "***"
    assert parsed["private_key"] == "***"
    assert parsed["authorization"] == "***"
    assert parsed["nested"]["Client_Secret"] == "***"
    assert "[REDACTED:API_KEY]" in parsed["nested"]["note"]
    assert parsed["fencing_token"] == 11
    assert parsed["items"][0]["fencing_token"] == 99

    # --jsonl mode redaction across paginated cursors
    page = 0

    async def _paged_secret_handler(_args: dict[str, Any]) -> dict[str, Any]:
        nonlocal page
        page += 1
        if page == 1:
            return {
                "items": [{"key": "C-1", "access_token": "tok_p1", "fencing_token": 1}],
                "next_cursor": "cursor_2",
            }
        return {
            "items": [
                {
                    "key": "C-2",
                    "webhook_secret": "whsec_p2",
                    "msg": "ghp_1234567890abcdefghijklmnopqrstuvwxyz12",
                    "page_token": "keep_me",
                }
            ],
            "next_cursor": None,
        }

    paged_spec = ToolSpec(
        name="paged_secret_probe",
        description="Paginated secret probe",
        surface=Surface.ADMIN,
        input_schema={"type": "object", "properties": {}},
        handler=_paged_secret_handler,
    )
    cap_jsonl = io.StringIO()
    monkeypatch.setattr(sys, "stdout", cap_jsonl)
    assert await execute_tool_action(Surface.ADMIN, paged_spec, {}, cfg, jsonl_mode=True) == 0
    lines = [json.loads(line) for line in cap_jsonl.getvalue().strip().splitlines()]
    assert len(lines) == 2
    assert lines[0] == {"key": "C-1", "access_token": "***", "fencing_token": 1}
    assert lines[1]["webhook_secret"] == "***"
    assert lines[1]["page_token"] == "keep_me"
    assert "ghp_1234567890" not in lines[1]["msg"]
    assert "[REDACTED:GITHUB_TOKEN]" in lines[1]["msg"]


# ---------------------------------------------------------------------------
# Test Case 3: Environment & Mode Compatibility Parity
# ---------------------------------------------------------------------------


@pytest.mark.asyncio
async def test_case_3_environment_and_mode_compatibility_parity(
    monkeypatch: pytest.MonkeyPatch,
    tmp_path: Path,
) -> None:
    """Verify CLI auth error exit codes, docs/prose @file parity, and scalar/list JSONL."""
    # 3a. CLI auth login / status with remote cleartext http:// exits cleanly with code 2
    cap_err = io.StringIO()
    monkeypatch.setattr(sys, "stderr", cap_err)
    assert await parse_and_execute_cli(["--url", "http://example.com", "auth", "login"]) == 2
    assert "Security error:" in cap_err.getvalue()

    cap_err2 = io.StringIO()
    monkeypatch.setattr(sys, "stderr", cap_err2)
    assert await parse_and_execute_cli(["--url", "http://example.com", "auth", "status"]) == 2
    assert "Security error:" in cap_err2.getvalue()

    # 3b. Docs surface prose field (`content`) still supports @file.md
    doc_file = tmp_path / "guide.md"
    doc_file.write_text("# Guide\nDocs content.", encoding="utf-8")
    docs_reg = build_docs_registry()
    docs_create_spec = docs_reg.get("create")
    assert docs_create_spec is not None
    norm_doc = _normalize_parsed_arguments(
        docs_create_spec,
        {"type": "doc", "title": "@LiteralTitle", "content": f"@{doc_file}"},
    )
    assert norm_doc["title"] == "@LiteralTitle"
    assert norm_doc["content"] == "# Guide\nDocs content."

    # 3c. JSONL list mode, scalar mode, and raw string mode all apply redact_secrets()
    cfg = ResolvedConfig(url="https://kanban.example.com", workspace=None, project=None, token=None)

    list_spec = ToolSpec(
        name="list_probe",
        description="List probe",
        surface=Surface.AGENT,
        input_schema={"type": "object", "properties": {}},
        handler=lambda _a: [{"api_key": "secret_1", "fencing_token": 5}],
    )
    cap_list = io.StringIO()
    monkeypatch.setattr(sys, "stdout", cap_list)
    assert await execute_tool_action(Surface.AGENT, list_spec, {}, cfg, jsonl_mode=True) == 0
    assert json.loads(cap_list.getvalue().strip()) == {"api_key": "***", "fencing_token": 5}

    str_spec = ToolSpec(
        name="str_probe",
        description="String probe",
        surface=Surface.AGENT,
        input_schema={"type": "object", "properties": {}},
        handler=lambda _a: "leaked kb_agt_0123456789abcdef in text",
    )
    cap_str = io.StringIO()
    monkeypatch.setattr(sys, "stdout", cap_str)
    assert await execute_tool_action(Surface.AGENT, str_spec, {}, cfg) == 0
    assert "kb_agt_0123456789abcdef" not in cap_str.getvalue()
    assert "[REDACTED:KANBAN_KEY]" in cap_str.getvalue()

    # 3d. auth_login / auth_status work without pre-supplied client over loopback
    monkeypatch.setenv("KANBAN_URL", "http://127.0.0.1:8080")
    resolved = resolve_config()
    assert resolved.url == "http://127.0.0.1:8080"
    assert auth_status(resolved) == 0
    assert auth_logout() == 0


# ---------------------------------------------------------------------------
# Test Case 4: Resource, Concurrency & Boundary Limits
# ---------------------------------------------------------------------------


def test_case_4_boundary_limits_and_concurrency(
    monkeypatch: pytest.MonkeyPatch,
    tmp_path: Path,
) -> None:
    """Verify edge-case URL boundaries, TOML/fd limits, and symlinked config dir."""
    # 4a. Loopback IPv4/IPv6 boundary vs non-loopback
    assert validate_cli_url("http://127.0.0.2:8080") == "http://127.0.0.2:8080"
    assert validate_cli_url("https://[::1]:8443/") == "https://[::1]:8443"
    with pytest.raises(ValueError, match="strictly prohibited for remote hosts"):
        validate_cli_url("http://[::2]:8080")
    with pytest.raises(ValueError, match="missing scheme"):
        validate_cli_url("not_a_url_without_scheme")

    # 4b. save_credentials rejects empty/non-str keys, lone surrogates, non-finite floats
    with pytest.raises(ValueError, match="non-empty string"):
        save_credentials({"": "bad"})
    with pytest.raises(ValueError, match="lone surrogate"):
        save_credentials({"api_key": "bad\ud800surrogate"})
    with pytest.raises(ValueError, match="non-finite float"):
        save_credentials({"ratio": float("nan")})

    # 4c. Symlinked config directory rejected
    symlink_cfg_dir = tmp_path / "sym_cfg_dir"
    real_cfg_dir = tmp_path / "real_cfg_dir"
    real_cfg_dir.mkdir()
    symlink_cfg_dir.symlink_to(real_cfg_dir)
    monkeypatch.setenv("KANBAN_CONFIG_DIR", str(symlink_cfg_dir))
    with pytest.raises(ValueError, match=r"config directory .* must not be a symlink"):
        save_credentials({"api_key": "tok"})

    # Restore valid config dir
    monkeypatch.setenv("KANBAN_CONFIG_DIR", str(tmp_path / "cfg_conc"))

    # 4d. Non-regular file at credentials.toml (directory) rejected by both save and load
    cred_path = get_credentials_path()
    cred_path.parent.mkdir(parents=True, exist_ok=True, mode=0o700)
    cred_path.mkdir()
    with pytest.raises((ValueError, IsADirectoryError, OSError)):
        save_credentials({"api_key": "tok"})
    with pytest.raises(ValueError, match=r"regular file|Failed to open"):
        load_credentials()
    cred_path.rmdir()

    # 4e. Non-ELOOP OSError on load_credentials raises ValueError cleanly
    def _eperm_open(*_args: object, **_kwargs: object) -> int:
        raise OSError(errno.EACCES, "Permission denied")

    with pytest.MonkeyPatch.context() as mp:
        mp.setattr(os, "open", _eperm_open)
        with pytest.raises(ValueError, match="Failed to open credentials file"):
            load_credentials()


def test_case_4_concurrency_and_oauth_failure_branches() -> None:
    """Verify concurrent credential writes, control-char roundtrip, and OAuth error branches."""
    cred_path = get_credentials_path()

    # 4f. Concurrent save_credentials calls preserve valid TOML and 0600 mode
    def _worker(idx: int) -> None:
        save_credentials({"api_key": f'tok_{idx}_"quoted"\\n'})

    with ThreadPoolExecutor(max_workers=4) as pool:
        list(pool.map(_worker, range(12)))

    final_creds = load_credentials()
    assert final_creds["api_key"].startswith("tok_")
    assert (cred_path.stat().st_mode & 0o777) == 0o600

    # 4g. All control characters (0x00..0x1f and 0x7f) escape and roundtrip cleanly
    all_ctrl = "".join(chr(i) for i in range(0x20)) + chr(0x7F) + 'quote"back\\'
    save_credentials({"api_key": all_ctrl})
    assert load_credentials()["api_key"] == all_ctrl

    # 4h. _parse_structured_value direct check with allow_at_file=False stays literal
    assert _parse_structured_value("@/etc/passwd", allow_at_file=False) == "@/etc/passwd"
    assert redact_secrets(12345) == 12345

    # 4i. PKCE EOFError & missing access_token & device timeout branches
    def _raise_eof(_prompt: str) -> str:
        raise EOFError

    with pytest.MonkeyPatch.context() as mp:
        mp.setattr("builtins.input", _raise_eof)
        assert auth_login("https://kanban.example.com") == 1

    def _no_token_handler(request: httpx.Request) -> httpx.Response:
        if request.url.path == "/oauth/token":
            return httpx.Response(200, json={"token_type": "bearer"})
        return httpx.Response(404)

    no_tok_client = httpx.Client(
        transport=httpx.MockTransport(_no_token_handler),
        base_url="https://kanban.example.com",
    )
    with pytest.MonkeyPatch.context() as mp:
        mp.setattr("builtins.input", lambda _p: "bare_code")
        assert auth_login("https://kanban.example.com", client=no_tok_client) == 1

    def _timeout_device_handler(request: httpx.Request) -> httpx.Response:
        if request.url.path == "/oauth/device/authorize":
            return httpx.Response(
                200,
                json={
                    "device_code": "dc",
                    "user_code": "UC",
                    "verification_uri": "https://kanban.example.com/device",
                    "interval": 0,
                    "expires_in": 0,
                },
            )
        return httpx.Response(404)

    timeout_client = httpx.Client(
        transport=httpx.MockTransport(_timeout_device_handler),
        base_url="https://kanban.example.com",
    )
    assert auth_login("https://kanban.example.com", device=True, client=timeout_client) == 1


@pytest.mark.asyncio
async def test_case_4_schema_cli_pagination_and_array_list_branches(
    monkeypatch: pytest.MonkeyPatch,
    tmp_path: Path,
) -> None:
    """Cover JSONL sync-handler pagination break, array list @file expansion, and --filter CLI."""
    # 1. labels: ["@list_file.json"] expands list items cleanly
    list_file = tmp_path / "list_labels.json"
    list_file.write_text('["sec", "mcp"]', encoding="utf-8")
    agent_reg = create_agent_registry()
    create_spec = agent_reg.get("create_ticket")
    assert create_spec is not None
    norm = _normalize_parsed_arguments(
        create_spec,
        {"project": "KAN", "summary": "T", "labels": [f"@{list_file}"]},
    )
    assert norm["labels"] == ["sec", "mcp"]

    # 2. JSONL sync handler pagination stops when next_res lacks 'items'
    calls = 0

    def _sync_paged(_args: dict[str, Any]) -> dict[str, Any]:
        nonlocal calls
        calls += 1
        if calls == 1:
            return {"items": [{"key": "K-1", "token": "hide"}], "next_cursor": "c2"}
        return {"done": True}

    paged_spec = ToolSpec(
        name="sync_paged_probe",
        description="Sync paged probe",
        surface=Surface.AGENT,
        input_schema={"type": "object", "properties": {}},
        handler=_sync_paged,
    )
    cfg = ResolvedConfig(url="https://kanban.example.com", workspace=None, project=None, token=None)
    cap = io.StringIO()
    monkeypatch.setattr(sys, "stdout", cap)
    assert await execute_tool_action(Surface.AGENT, paged_spec, {}, cfg, jsonl_mode=True) == 0
    assert json.loads(cap.getvalue().strip()) == {"key": "K-1", "token": "***"}

    # 3. Unknown flag with no subcommand triggers tool_name fallback
    cap_err = io.StringIO()
    monkeypatch.setattr(sys, "stderr", cap_err)
    assert await parse_and_execute_cli(["--unknown-top-flag"]) == 2
    assert "kanban-cli" in cap_err.getvalue()

    # 4. --filter on search-tickets through parse_and_execute_cli with mock client
    mock_client = _build_mock_parity_client()
    cap_search = io.StringIO()
    monkeypatch.setattr(sys, "stdout", cap_search)
    ret = await parse_and_execute_cli(
        ["search-tickets", "--project", "KAN", "--filter", "state:Todo", "--lod", "summary"],
        client=mock_client,
    )
    assert ret == 0
