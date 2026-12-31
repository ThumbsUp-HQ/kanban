# Copyright 2026 Kanban Platform Contributors
# Apache-2.0 License. See LICENSE for details.
"""Unit and contract tests for Docker Hub README and CI overview sync (KAN-587)."""

from __future__ import annotations

import io
import json
import re
import urllib.error
import urllib.request
from pathlib import Path
from typing import TYPE_CHECKING, Any, Self

if TYPE_CHECKING:
    from collections.abc import Callable

import pytest
import yaml

from scripts.ci import sync_dockerhub_readme

REPO_ROOT = Path(__file__).resolve().parents[2]
DOCKERHUB_README = REPO_ROOT / "deploy" / "dockerhub" / "README.md"
ROOT_README = REPO_ROOT / "README.md"
GITHUB_WORKFLOW = REPO_ROOT / ".github" / "workflows" / "ci.yml"
FORGEJO_WORKFLOW = REPO_ROOT / ".forgejo" / "workflows" / "ci.yml"
FORGEJO_RELEASE_WORKFLOW = REPO_ROOT / ".forgejo" / "workflows" / "release.yml"

_MD_LINK_RE = re.compile(r"!?\[[^\]]*\]\(([^)]+)\)")
_COMPOSE_BLOCK_RE = re.compile(r"```yaml\n(.*?)```", re.DOTALL)


class _FakeResponse:
    def __init__(self, payload: dict[str, Any] | str) -> None:
        self._raw = payload if isinstance(payload, str) else json.dumps(payload)

    def read(self, amt: int = -1) -> bytes:
        raw = self._raw.encode("utf-8")
        return raw if amt < 0 else raw[:amt]

    def __enter__(self) -> Self:
        return self

    def __exit__(self, *_args: object) -> None:
        return None


class _FakeOpener:
    def __init__(self, handler: Callable[..., _FakeResponse]) -> None:
        self._handler = handler

    def open(self, req: urllib.request.Request, timeout: float = 0.0) -> _FakeResponse:
        return self._handler(req, timeout=timeout)


def _patch_opener(monkeypatch: pytest.MonkeyPatch, handler: Callable[..., _FakeResponse]) -> None:
    monkeypatch.setattr(urllib.request, "build_opener", lambda *_a, **_kw: _FakeOpener(handler))


# --- Docker Hub & Root README Contract Tests ---


def test_dockerhub_readme_size_and_links_contract() -> None:
    """Verify deploy/dockerhub/README.md obeys byte cap, absolute URLs, and zero mermaid/curl."""
    text = DOCKERHUB_README.read_text(encoding="utf-8")
    raw_bytes = text.encode("utf-8")
    assert 0 < len(raw_bytes) <= sync_dockerhub_readme.MAX_README_BYTES
    assert len(sync_dockerhub_readme.DEFAULT_SHORT_DESCRIPTION) <= 100

    assert "```mermaid" not in text
    assert "\u2014" not in text
    assert "\u2013" not in text
    assert "curl" not in text.lower()
    assert "urllib.request.urlopen('http://127.0.0.1:8080/api/v1/healthz', timeout=3)" in text
    assert "docker exec thumbs-up-kanban cat /run/kanban/setup_token" in text
    assert "[REDACTED:SETUP_TOKEN]" in text

    for match in _MD_LINK_RE.finditer(text):
        target = match.group(1).strip()
        assert target.startswith("https://"), f"Non-HTTPS or relative link found: {target}"

    for expected_url in (
        "https://github.com/ThumbsUp-HQ/kanban",
        "https://github.com/ThumbsUp-HQ/kanban/wiki",
        "https://github.com/ThumbsUp-HQ/kanban/issues",
        "https://github.com/ThumbsUp-HQ/kanban/blob/main/docs/SECURITY.md",
        "https://github.com/ThumbsUp-HQ/kanban/blob/main/docs/FEATURE_COMPARISON.md",
        "https://github.com/ThumbsUp-HQ/kanban/blob/main/LICENSE",
        "https://github.com/ThumbsUp-HQ/kanban/blob/main/deploy/compose/docker-compose.yml",
    ):
        assert expected_url in text


def test_dockerhub_readme_embedded_compose_is_valid_yaml() -> None:
    """Verify the embedded standalone docker-compose.yml snippet parses cleanly with safe_load."""
    text = DOCKERHUB_README.read_text(encoding="utf-8")
    match = _COMPOSE_BLOCK_RE.search(text)
    assert match is not None, (
        "Expected ```yaml docker-compose.yml block in deploy/dockerhub/README.md"
    )
    parsed = yaml.safe_load(match.group(1))
    assert isinstance(parsed, dict)
    assert "services" in parsed
    assert "kanban" in parsed["services"]
    svc = parsed["services"]["kanban"]
    assert "kanban_data:/var/lib/kanban/data" in svc["volumes"]
    assert "healthcheck" in svc
    hc_cmd = " ".join(svc["healthcheck"]["test"])
    assert "urllib.request" in hc_cmd
    assert "curl" not in hc_cmd.lower()
    assert "kanban_data" in parsed["volumes"]


def test_root_readme_has_no_stale_dash_dev_image() -> None:
    """Verify stale adamoutler/dash-dev:latest references were removed from root README.md."""
    text = ROOT_README.read_text(encoding="utf-8")
    assert "dash-dev" not in text
    assert "thumbs-up-kanban:latest" in text


def test_ci_workflows_wire_sync_dockerhub_readme_safely() -> None:
    """Verify Forgejo workflow runs sync_dockerhub_readme.py safely and GitHub CI is absent."""
    assert not GITHUB_WORKFLOW.exists(), (
        "Public GitHub mirror must not contain .github/workflows/ci.yml (KAN-627)"
    )

    fg = yaml.safe_load(FORGEJO_WORKFLOW.read_text(encoding="utf-8"))
    fg_steps = fg["jobs"]["docker-push"]["steps"]
    fg_sync = next(s for s in fg_steps if s.get("name") == "Sync Docker Hub README")
    assert fg_sync["env"] == {
        "DOCKERHUB_USERNAME": "${{ secrets.DOCKERHUB_USERNAME }}",
        "DOCKERHUB_TOKEN": "${{ secrets.DOCKERHUB_TOKEN }}",
        "DOCKERHUB_README_TOKEN": "${{ secrets.DOCKERHUB_README_TOKEN }}",
    }
    assert "sync_dockerhub_readme.py" in fg_sync["run"]
    assert "--allow-insufficient-scope" not in fg_sync["run"]
    assert "secrets." not in fg_sync["run"]
    assert fg_steps[-1]["name"] == "Upload logs to Dash"

    rel = yaml.safe_load(FORGEJO_RELEASE_WORKFLOW.read_text(encoding="utf-8"))
    rel_steps = rel["jobs"]["docker-release-push"]["steps"]
    rel_sync = next(s for s in rel_steps if s.get("name") == "Sync Docker Hub README")
    assert rel_sync["env"] == {
        "DOCKERHUB_USERNAME": "${{ secrets.DOCKERHUB_USERNAME }}",
        "DOCKERHUB_TOKEN": "${{ secrets.DOCKERHUB_TOKEN }}",
        "DOCKERHUB_README_TOKEN": "${{ secrets.DOCKERHUB_README_TOKEN }}",
    }
    assert "sync_dockerhub_readme.py" in rel_sync["run"]
    assert "--allow-insufficient-scope" not in rel_sync["run"]
    assert "secrets." not in rel_sync["run"]


# --- sync_dockerhub_readme.py Unit Tests ---


def test_validate_payload_boundaries() -> None:
    """Validate byte cap and short description boundaries."""
    assert sync_dockerhub_readme.validate_payload("hello", "short") == 5

    with pytest.raises(ValueError, match="must not be empty"):
        sync_dockerhub_readme.validate_payload("   ", "short")

    with pytest.raises(ValueError, match="exceeds 24000"):
        sync_dockerhub_readme.validate_payload("a" * 24_001, "short")

    with pytest.raises(ValueError, match="must not be empty"):
        sync_dockerhub_readme.validate_payload("hello", "   ")

    with pytest.raises(ValueError, match="exceeds 100"):
        sync_dockerhub_readme.validate_payload("hello", "x" * 101)


def test_scrub_secrets_redacts_tokens_and_bearer() -> None:
    """Verify scrub_secrets redacts raw secrets and Bearer headers."""
    raw = "Authorization: Bearer my.jwt.token error with dckr_pat_secret123"
    cleaned = sync_dockerhub_readme.scrub_secrets(raw, ("dckr_pat_secret123", ""))
    assert "my.jwt.token" not in cleaned
    assert "dckr_pat_secret123" not in cleaned
    assert "[REDACTED]" in cleaned


def test_dry_run_mode_skips_network(
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
    tmp_path: Path,
) -> None:
    """Verify --dry-run validates locally without calling urllib.request.urlopen."""
    readme = tmp_path / "README.md"
    readme.write_text("# Test README\n", encoding="utf-8")

    def _boom(*_args: object, **_kwargs: object) -> _FakeResponse:
        msg = "urlopen must not be called during --dry-run"
        raise AssertionError(msg)

    monkeypatch.setattr(
        urllib.request,
        "build_opener",
        lambda *_a, **_kw: _FakeOpener(_boom),
    )
    rc = sync_dockerhub_readme.main(["--readme", str(readme), "--dry-run"])
    assert rc == 0
    out = capsys.readouterr().out
    assert "[dry-run] Validated" in out


def test_main_live_sync_success(
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
    tmp_path: Path,
) -> None:
    """Verify login POST + repository PATCH + GET readback flow with mocked urllib.request."""
    readme = tmp_path / "README.md"
    readme.write_text("# Live README\n", encoding="utf-8")
    calls: list[tuple[str, str, dict[str, Any] | None, dict[str, str], float]] = []

    def _fake_urlopen(req: urllib.request.Request, timeout: float = 0.0) -> _FakeResponse:
        method = req.get_method()
        headers = {k.lower(): v for k, v in req.header_items()}
        if method == "GET":
            assert req.data is None
            assert "content-type" not in headers
            calls.append((method, req.full_url, None, headers, timeout))
            return _FakeResponse(
                {
                    "description": sync_dockerhub_readme.DEFAULT_SHORT_DESCRIPTION,
                    "full_description": "# Live README\n",
                }
            )
        assert req.data is not None
        assert isinstance(req.data, bytes)
        body = json.loads(req.data.decode("utf-8"))
        calls.append((method, req.full_url, body, headers, timeout))
        if req.full_url.endswith("/users/login/"):
            return _FakeResponse({"token": "jwt-secret-value"})
        return _FakeResponse("")

    _patch_opener(monkeypatch, _fake_urlopen)
    monkeypatch.setenv("DOCKERHUB_USERNAME", "thumbsupuser")
    monkeypatch.setenv("DOCKERHUB_TOKEN", "dckr_pat_supersecret")
    monkeypatch.delenv("DOCKERHUB_README_TOKEN", raising=False)
    monkeypatch.delenv("DOCKERHUB_NAMESPACE", raising=False)

    rc = sync_dockerhub_readme.main(["--readme", str(readme), "--timeout", "12"])
    assert rc == 0
    assert len(calls) == 3

    login_method, login_url, login_body, _, login_timeout = calls[0]
    assert login_method == "POST"
    assert login_url == sync_dockerhub_readme.DOCKERHUB_LOGIN_URL
    assert login_body == {"username": "thumbsupuser", "password": "dckr_pat_supersecret"}
    assert login_timeout == 12.0

    patch_method, patch_url, patch_body, patch_headers, patch_timeout = calls[1]
    assert patch_method == "PATCH"
    assert patch_url == "https://hub.docker.com/v2/repositories/thumbsupuser/thumbs-up-kanban/"
    assert patch_body is not None
    assert patch_body["full_description"] == "# Live README\n"
    assert patch_body["description"] == sync_dockerhub_readme.DEFAULT_SHORT_DESCRIPTION
    assert patch_headers["authorization"] == "Bearer jwt-secret-value"
    assert patch_timeout == 12.0

    get_method, get_url, get_body, get_headers, get_timeout = calls[2]
    assert get_method == "GET"
    assert get_url == "https://hub.docker.com/v2/repositories/thumbsupuser/thumbs-up-kanban/"
    assert get_body is None
    assert "content-type" not in get_headers
    assert get_headers["authorization"] == "Bearer jwt-secret-value"
    assert get_timeout == 12.0

    out = capsys.readouterr().out
    assert "Synced and verified Docker Hub overview for thumbsupuser/thumbs-up-kanban" in out
    assert "dckr_pat_supersecret" not in out
    assert "jwt-secret-value" not in out


def test_http_error_and_url_error_scrub_secrets(
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
    tmp_path: Path,
) -> None:
    """Verify HTTP and network errors scrub secrets and JWTs from stderr."""
    readme = tmp_path / "README.md"
    readme.write_text("# Fail README\n", encoding="utf-8")

    def _http_err(req: urllib.request.Request, timeout: float = 0.0) -> _FakeResponse:
        assert timeout > 0
        if req.full_url.endswith("/users/login/"):
            return _FakeResponse({"token": "jwt-leak-candidate"})
        raise urllib.error.HTTPError(
            url=req.full_url,
            code=403,
            msg="Forbidden",
            hdrs=None,  # type: ignore[arg-type]
            fp=io.BytesIO(b"Denied for Bearer jwt-leak-candidate and dckr_pat_secret999"),
        )

    _patch_opener(monkeypatch, _http_err)
    monkeypatch.setenv("DOCKERHUB_USERNAME", "thumbsupuser")
    monkeypatch.setenv("DOCKERHUB_TOKEN", "dckr_pat_secret999")

    rc = sync_dockerhub_readme.main(["--readme", str(readme)])
    assert rc == 1
    err = capsys.readouterr().err
    assert "HTTP 403" in err
    assert "jwt-leak-candidate" not in err
    assert "dckr_pat_secret999" not in err
    assert "[REDACTED]" in err

    def _url_err(_req: urllib.request.Request, timeout: float = 0.0) -> _FakeResponse:
        assert timeout > 0
        reason = "timed out with dckr_pat_secret999"
        raise urllib.error.URLError(reason)

    _patch_opener(monkeypatch, _url_err)
    rc2 = sync_dockerhub_readme.main(["--readme", str(readme)])
    assert rc2 == 1
    err2 = capsys.readouterr().err
    assert "network error" in err2
    assert "dckr_pat_secret999" not in err2


def test_cli_validation_and_edge_errors(
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
    tmp_path: Path,
) -> None:
    """Cover invalid CLI flags, missing files, missing credentials, and malformed JSON responses."""
    missing = tmp_path / "missing.md"
    assert sync_dockerhub_readme.main(["--readme", str(missing)]) == 2
    assert "not found" in capsys.readouterr().err

    readme = tmp_path / "README.md"
    readme.write_text("ok", encoding="utf-8")

    assert sync_dockerhub_readme.main(["--readme", str(readme), "--timeout", "0"]) == 2
    assert "positive" in capsys.readouterr().err

    oversize = tmp_path / "big.md"
    oversize.write_text("x" * 24_001, encoding="utf-8")
    assert sync_dockerhub_readme.main(["--readme", str(oversize), "--dry-run"]) == 2
    assert "exceeds 24000" in capsys.readouterr().err

    monkeypatch.delenv("DOCKERHUB_USERNAME", raising=False)
    monkeypatch.delenv("DOCKERHUB_TOKEN", raising=False)
    assert sync_dockerhub_readme.main(["--readme", str(readme)]) == 2
    assert "DOCKERHUB_USERNAME" in capsys.readouterr().err

    monkeypatch.setenv("DOCKERHUB_USERNAME", "INVALID/NS")
    monkeypatch.setenv("DOCKERHUB_TOKEN", "tok")
    assert sync_dockerhub_readme.main(["--readme", str(readme)]) == 1
    assert "Invalid Docker Hub namespace" in capsys.readouterr().err

    monkeypatch.setenv("DOCKERHUB_USERNAME", "validuser")
    _patch_opener(monkeypatch, lambda *_args, **_kwargs: _FakeResponse({"token": ""}))
    assert sync_dockerhub_readme.main(["--readme", str(readme)]) == 1
    assert "did not contain a valid JWT" in capsys.readouterr().err

    _patch_opener(monkeypatch, lambda *_args, **_kwargs: _FakeResponse("[]"))
    assert sync_dockerhub_readme.main(["--readme", str(readme)]) == 1
    assert "Unexpected JSON response type" in capsys.readouterr().err


def test_allow_insufficient_scope_removed_and_403_fails_closed(
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
    tmp_path: Path,
) -> None:
    """Verify --allow-insufficient-scope is removed and HTTP 403 always fails closed."""
    readme = tmp_path / "README.md"
    readme.write_text("# Scope README\n", encoding="utf-8")
    monkeypatch.setenv("DOCKERHUB_USERNAME", "thumbsupuser")
    monkeypatch.setenv("DOCKERHUB_TOKEN", "dckr_pat_rw_only")

    def _scope_403(req: urllib.request.Request, timeout: float = 0.0) -> _FakeResponse:
        assert timeout > 0
        if req.full_url.endswith("/users/login/"):
            return _FakeResponse({"token": "jwt-ok"})
        raise urllib.error.HTTPError(
            url=req.full_url,
            code=403,
            msg="Forbidden",
            hdrs=None,  # type: ignore[arg-type]
            fp=io.BytesIO(b'{"message":"access denied: insufficient scope","errinfo":{}}'),
        )

    _patch_opener(monkeypatch, _scope_403)
    assert sync_dockerhub_readme.main(["--readme", str(readme)]) == 1
    assert "HTTP 403" in capsys.readouterr().err

    with pytest.raises(SystemExit) as exc_info:
        sync_dockerhub_readme.main(["--readme", str(readme), "--allow-insufficient-scope"])
    assert exc_info.value.code == 2

    # NoRedirectHandler refuses HTTP redirects
    handler = sync_dockerhub_readme.NoRedirectHandler()
    req = urllib.request.Request("https://hub.docker.com/v2/users/login/", method="POST")
    with pytest.raises(sync_dockerhub_readme.DockerHubSyncError, match="Refusing HTTP 302"):
        handler.redirect_request(req, None, 302, "Found", {}, "https://evil.example/steal")

    # Oversized responses fail closed
    _patch_opener(
        monkeypatch,
        lambda *_a, **_kw: _FakeResponse("A" * (sync_dockerhub_readme.MAX_RESPONSE_BYTES + 10)),
    )
    with pytest.raises(sync_dockerhub_readme.DockerHubSyncError, match="exceeded"):
        sync_dockerhub_readme._http_json(  # noqa: SLF001
            sync_dockerhub_readme._HttpRequestSpec(  # noqa: SLF001
                url="https://hub.docker.com/v2/repositories/a/b/",
                method="GET",
                payload=None,
                headers={},
                timeout=5.0,
                secrets=(),
            )
        )


def test_both_readmes_getting_started_and_llms_txt_onboarding() -> None:
    """Verify README.md and deploy/dockerhub/README.md document Getting Started and /llms.txt."""
    root_text = ROOT_README.read_text(encoding="utf-8")
    dockerhub_text = DOCKERHUB_README.read_text(encoding="utf-8")

    assert "[Getting Started](#getting-started)" in root_text
    assert "### Quick Start in 60 Seconds" in root_text
    assert "### First-Boot Claim Flow (Zero Default Passwords)" in root_text

    for name, text in (("README.md", root_text), ("deploy/dockerhub/README.md", dockerhub_text)):
        assert "## Getting Started" in text, f"Missing Getting Started in {name}"
        assert "### Point Your Agent at This Page" in text, (
            f"Missing Point Your Agent at This Page in {name}"
        )
        assert "### Connect Your Agent via /llms.txt on Your Deployment" in text, (
            f"Missing /llms.txt onboarding section in {name}"
        )
        for token in (
            "/llms.txt",
            "/llms-full.txt",
            "/llms-skills/*.md",
            "/mcp/agent",
            "/mcp/docs",
            "/mcp/admin",
            ".agents/skills/",
            "AGENTS.md",
            "Settings -> MCP Access",
            "About -> Agent Instructions",
        ):
            assert token in text, f"Missing '{token}' in {name}"

    validated_bytes = sync_dockerhub_readme.validate_payload(
        dockerhub_text,
        sync_dockerhub_readme.DEFAULT_SHORT_DESCRIPTION,
    )
    assert 0 < validated_bytes <= sync_dockerhub_readme.MAX_README_BYTES


def test_dockerhub_readme_token_precedence_and_scrubbing_before_truncation(
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
    tmp_path: Path,
) -> None:
    """Verify DOCKERHUB_README_TOKEN precedence and secret scrubbing before 400-char truncation."""
    readme = tmp_path / "README.md"
    readme.write_text("# Token Precedence\n", encoding="utf-8")
    seen_passwords: list[str] = []

    def _mock_ok(req: urllib.request.Request, timeout: float = 0.0) -> _FakeResponse:
        assert timeout > 0
        if req.full_url.endswith("/users/login/"):
            assert isinstance(req.data, bytes)
            seen_passwords.append(json.loads(req.data.decode("utf-8"))["password"])
            return _FakeResponse({"token": "jwt-tok-alpha"})
        if req.get_method() == "GET":
            return _FakeResponse({"full_description": "# Token Precedence\n"})
        return _FakeResponse("")

    _patch_opener(monkeypatch, _mock_ok)
    monkeypatch.setenv("DOCKERHUB_USERNAME", "thumbsupuser")
    monkeypatch.setenv("DOCKERHUB_TOKEN", "dckr_pat_push_token")
    monkeypatch.setenv("DOCKERHUB_README_TOKEN", "dckr_pat_readme_token")

    assert sync_dockerhub_readme.main(["--readme", str(readme)]) == 0
    assert seen_passwords == ["dckr_pat_readme_token"]
    capsys.readouterr()

    # Empty DOCKERHUB_README_TOKEN falls back to DOCKERHUB_TOKEN
    seen_passwords.clear()
    monkeypatch.setenv("DOCKERHUB_README_TOKEN", "   ")
    assert sync_dockerhub_readme.main(["--readme", str(readme)]) == 0
    assert seen_passwords == ["dckr_pat_push_token"]
    capsys.readouterr()

    # Scrubbing runs before [:400] truncation and covers BOTH tokens and raw jwt
    monkeypatch.setenv("DOCKERHUB_README_TOKEN", "dckr_pat_readme_secret_xyz")
    monkeypatch.setenv("DOCKERHUB_TOKEN", "dckr_pat_push_secret_abc")
    long_payload = (
        ("Z" * 395) + " dckr_pat_readme_secret_xyz dckr_pat_push_secret_abc jwt-raw-secret-123"
    ).encode("utf-8")

    def _mock_long_err(req: urllib.request.Request, timeout: float = 0.0) -> _FakeResponse:
        assert timeout > 0
        if req.full_url.endswith("/users/login/"):
            return _FakeResponse({"token": "jwt-raw-secret-123"})
        raise urllib.error.HTTPError(
            url=req.full_url,
            code=500,
            msg="Internal Server Error",
            hdrs=None,  # type: ignore[arg-type]
            fp=io.BytesIO(long_payload),
        )

    _patch_opener(monkeypatch, _mock_long_err)
    assert sync_dockerhub_readme.main(["--readme", str(readme)]) == 1
    err = capsys.readouterr().err
    assert "dckr_pat_readme_secret_xyz" not in err
    assert "dckr_pat_push_secret_abc" not in err
    assert "jwt-raw-secret-123" not in err


def test_post_patch_readback_fails_closed_on_empty_or_mismatch(
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
    tmp_path: Path,
) -> None:
    """Verify post-PATCH GET readback fails closed if full_description is empty or mismatched."""
    readme = tmp_path / "README.md"
    readme.write_text("# Expected Content\n", encoding="utf-8")
    monkeypatch.setenv("DOCKERHUB_USERNAME", "thumbsupuser")
    monkeypatch.setenv("DOCKERHUB_TOKEN", "dckr_pat_tok")
    monkeypatch.delenv("DOCKERHUB_README_TOKEN", raising=False)

    def _empty_readback(req: urllib.request.Request, timeout: float = 0.0) -> _FakeResponse:
        assert timeout > 0
        if req.full_url.endswith("/users/login/"):
            return _FakeResponse({"token": "jwt-tok"})
        if req.get_method() == "GET":
            return _FakeResponse({"full_description": "   "})
        return _FakeResponse("")

    _patch_opener(monkeypatch, _empty_readback)
    assert sync_dockerhub_readme.main(["--readme", str(readme)]) == 1
    assert "empty full_description" in capsys.readouterr().err

    def _mismatch_readback(req: urllib.request.Request, timeout: float = 0.0) -> _FakeResponse:
        assert timeout > 0
        if req.full_url.endswith("/users/login/"):
            return _FakeResponse({"token": "jwt-tok"})
        if req.get_method() == "GET":
            return _FakeResponse({"full_description": "# Stale Content\n"})
        return _FakeResponse("")

    _patch_opener(monkeypatch, _mismatch_readback)
    assert sync_dockerhub_readme.main(["--readme", str(readme)]) == 1
    assert "did not match" in capsys.readouterr().err


def test_verify_remote_and_require_tags(
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
) -> None:
    """Verify --verify-remote and --require-tags enforce GET without Content-Type."""
    monkeypatch.delenv("DOCKERHUB_USERNAME", raising=False)
    monkeypatch.delenv("DOCKERHUB_NAMESPACE", raising=False)
    monkeypatch.delenv("DOCKERHUB_TOKEN", raising=False)
    monkeypatch.delenv("DOCKERHUB_README_TOKEN", raising=False)

    # Missing namespace exits 2
    assert sync_dockerhub_readme.main(["--verify-remote"]) == 2
    assert "--namespace" in capsys.readouterr().err

    # Invalid --require-tags exits 2
    assert (
        sync_dockerhub_readme.main(
            ["--verify-remote", "--namespace", "adamoutler", "--require-tags", "../bad"]
        )
        == 2
    )
    assert "Invalid Docker Hub tag" in capsys.readouterr().err

    assert (
        sync_dockerhub_readme.main(
            ["--verify-remote", "--namespace", "adamoutler", "--require-tags", " , "]
        )
        == 2
    )
    assert "--require-tags" in capsys.readouterr().err

    seen_get_urls: list[str] = []

    def _remote_ok(req: urllib.request.Request, timeout: float = 0.0) -> _FakeResponse:
        assert timeout > 0
        assert req.get_method() == "GET"
        assert req.data is None
        headers = {k.lower(): v for k, v in req.header_items()}
        assert "content-type" not in headers
        seen_get_urls.append(req.full_url)
        if req.full_url.endswith("/thumbs-up-kanban/"):
            return _FakeResponse({"full_description": "# Remote Overview\n"})
        return _FakeResponse({"name": "tag-ok"})

    _patch_opener(monkeypatch, _remote_ok)
    rc_ok = sync_dockerhub_readme.main(
        ["--verify-remote", "--namespace", "adamoutler", "--require-tags", "0.1.0,latest"]
    )
    assert rc_ok == 0
    assert seen_get_urls == [
        "https://hub.docker.com/v2/repositories/adamoutler/thumbs-up-kanban/",
        "https://hub.docker.com/v2/repositories/adamoutler/thumbs-up-kanban/tags/0.1.0/",
        "https://hub.docker.com/v2/repositories/adamoutler/thumbs-up-kanban/tags/latest/",
    ]
    assert "verified tags: 0.1.0, latest" in capsys.readouterr().out

    # Missing tag (404) fails closed with exit 1
    def _missing_tag(req: urllib.request.Request, timeout: float = 0.0) -> _FakeResponse:
        assert timeout > 0
        if req.full_url.endswith("/thumbs-up-kanban/"):
            return _FakeResponse({"full_description": "# Remote Overview\n"})
        if req.full_url.endswith("/tags/missing-tag/"):
            raise urllib.error.HTTPError(
                url=req.full_url,
                code=404,
                msg="Not Found",
                hdrs=None,  # type: ignore[arg-type]
                fp=io.BytesIO(b'{"detail":"Object not found"}'),
            )
        return _FakeResponse({"name": "0.1.0"})

    _patch_opener(monkeypatch, _missing_tag)
    rc_miss = sync_dockerhub_readme.main(
        [
            "--verify-remote",
            "--namespace",
            "adamoutler",
            "--require-tags",
            "0.1.0,missing-tag",
        ]
    )
    assert rc_miss == 1
    assert "missing required tag(s): missing-tag" in capsys.readouterr().err

    # Authenticated --verify-remote also works and non-404 tag errors fail closed
    monkeypatch.setenv("DOCKERHUB_USERNAME", "adamoutler")
    monkeypatch.setenv("DOCKERHUB_README_TOKEN", "dckr_pat_verify_secret")

    def _tag_500(req: urllib.request.Request, timeout: float = 0.0) -> _FakeResponse:
        assert timeout > 0
        if req.full_url.endswith("/users/login/"):
            return _FakeResponse({"token": "jwt-verify"})
        if req.full_url.endswith("/thumbs-up-kanban/"):
            return _FakeResponse({"full_description": "# Remote Overview\n"})
        raise urllib.error.HTTPError(
            url=req.full_url,
            code=500,
            msg="Server Error",
            hdrs=None,  # type: ignore[arg-type]
            fp=io.BytesIO(b"upstream error dckr_pat_verify_secret jwt-verify"),
        )

    _patch_opener(monkeypatch, _tag_500)
    rc_500 = sync_dockerhub_readme.main(["--verify-remote", "--require-tags", "0.1.0"])
    assert rc_500 == 1
    err_500 = capsys.readouterr().err
    assert "HTTP 500" in err_500
    assert "dckr_pat_verify_secret" not in err_500
    assert "jwt-verify" not in err_500

    # SSRF host check rejects non-hub.docker.com lookalike hosts
    with pytest.raises(sync_dockerhub_readme.DockerHubSyncError, match="non-Docker-Hub"):
        sync_dockerhub_readme._http_json(  # noqa: SLF001
            sync_dockerhub_readme._HttpRequestSpec(  # noqa: SLF001
                url="https://hub.docker.com.evil.example/v2/repositories/a/b/",
                method="GET",
                payload=None,
                headers={},
                timeout=5.0,
                secrets=(),
            )
        )
