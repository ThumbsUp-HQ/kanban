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
from typing import Any, Self

import pytest
import yaml

from scripts.ci import sync_dockerhub_readme

REPO_ROOT = Path(__file__).resolve().parents[2]
DOCKERHUB_README = REPO_ROOT / "deploy" / "dockerhub" / "README.md"
ROOT_README = REPO_ROOT / "README.md"
GITHUB_WORKFLOW = REPO_ROOT / ".github" / "workflows" / "ci.yml"
FORGEJO_WORKFLOW = REPO_ROOT / ".forgejo" / "workflows" / "ci.yml"

_MD_LINK_RE = re.compile(r"!?\[[^\]]*\]\(([^)]+)\)")
_COMPOSE_BLOCK_RE = re.compile(r"```yaml\n(.*?)```", re.DOTALL)


class _FakeResponse:
    def __init__(self, payload: dict[str, Any] | str) -> None:
        self._raw = payload if isinstance(payload, str) else json.dumps(payload)

    def read(self) -> bytes:
        return self._raw.encode("utf-8")

    def __enter__(self) -> Self:
        return self

    def __exit__(self, *_args: object) -> None:
        return None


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
    """Verify both GitHub and Forgejo workflows invoke sync_dockerhub_readme.py via env secrets."""
    gh = yaml.safe_load(GITHUB_WORKFLOW.read_text(encoding="utf-8"))
    gh_steps = gh["jobs"]["docker-publish"]["steps"]
    gh_sync = next(s for s in gh_steps if s.get("name") == "Sync Docker Hub README")
    assert gh_sync["if"] == "steps.check-auth.outputs.configured == 'true'"
    assert gh_sync["env"] == {
        "DOCKERHUB_USERNAME": "${{ secrets.DOCKERHUB_USERNAME }}",
        "DOCKERHUB_TOKEN": "${{ secrets.DOCKERHUB_TOKEN }}",
    }
    assert "sync_dockerhub_readme.py" in gh_sync["run"]
    assert "secrets." not in gh_sync["run"]

    fg = yaml.safe_load(FORGEJO_WORKFLOW.read_text(encoding="utf-8"))
    fg_steps = fg["jobs"]["docker-push"]["steps"]
    fg_sync = next(s for s in fg_steps if s.get("name") == "Sync Docker Hub README")
    assert fg_sync["env"] == {
        "DOCKERHUB_USERNAME": "${{ secrets.DOCKERHUB_USERNAME }}",
        "DOCKERHUB_TOKEN": "${{ secrets.DOCKERHUB_TOKEN }}",
    }
    assert "sync_dockerhub_readme.py" in fg_sync["run"]
    assert "secrets." not in fg_sync["run"]
    assert fg_steps[-1]["name"] == "Upload logs to Dash"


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

    def _boom(*_args: object, **_kwargs: object) -> None:
        msg = "urlopen must not be called during --dry-run"
        raise AssertionError(msg)

    monkeypatch.setattr(urllib.request, "urlopen", _boom)
    rc = sync_dockerhub_readme.main(["--readme", str(readme), "--dry-run"])
    assert rc == 0
    out = capsys.readouterr().out
    assert "[dry-run] Validated" in out


def test_main_live_sync_success(
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
    tmp_path: Path,
) -> None:
    """Verify full login POST + repository PATCH flow with mocked urllib.request."""
    readme = tmp_path / "README.md"
    readme.write_text("# Live README\n", encoding="utf-8")
    calls: list[tuple[str, str, dict[str, Any], dict[str, str], float]] = []

    def _fake_urlopen(req: urllib.request.Request, timeout: float = 0.0) -> _FakeResponse:
        assert req.data is not None
        assert isinstance(req.data, bytes)
        body = json.loads(req.data.decode("utf-8"))
        headers = {k.lower(): v for k, v in req.header_items()}
        calls.append((req.get_method(), req.full_url, body, headers, timeout))
        if req.full_url.endswith("/users/login/"):
            return _FakeResponse({"token": "jwt-secret-value"})
        return _FakeResponse("")

    monkeypatch.setattr(urllib.request, "urlopen", _fake_urlopen)
    monkeypatch.setenv("DOCKERHUB_USERNAME", "thumbsupuser")
    monkeypatch.setenv("DOCKERHUB_TOKEN", "dckr_pat_supersecret")
    monkeypatch.delenv("DOCKERHUB_NAMESPACE", raising=False)

    rc = sync_dockerhub_readme.main(["--readme", str(readme), "--timeout", "12"])
    assert rc == 0
    assert len(calls) == 2

    login_method, login_url, login_body, _, login_timeout = calls[0]
    assert login_method == "POST"
    assert login_url == sync_dockerhub_readme.DOCKERHUB_LOGIN_URL
    assert login_body == {"username": "thumbsupuser", "password": "dckr_pat_supersecret"}
    assert login_timeout == 12.0

    patch_method, patch_url, patch_body, patch_headers, patch_timeout = calls[1]
    assert patch_method == "PATCH"
    assert patch_url == "https://hub.docker.com/v2/repositories/thumbsupuser/thumbs-up-kanban/"
    assert patch_body["full_description"] == "# Live README\n"
    assert patch_body["description"] == sync_dockerhub_readme.DEFAULT_SHORT_DESCRIPTION
    assert patch_headers["authorization"] == "Bearer jwt-secret-value"
    assert patch_timeout == 12.0

    out = capsys.readouterr().out
    assert "Synced Docker Hub overview for thumbsupuser/thumbs-up-kanban" in out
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

    monkeypatch.setattr(urllib.request, "urlopen", _http_err)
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

    monkeypatch.setattr(urllib.request, "urlopen", _url_err)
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
    monkeypatch.setattr(
        urllib.request,
        "urlopen",
        lambda *_args, **_kwargs: _FakeResponse({"token": ""}),
    )
    assert sync_dockerhub_readme.main(["--readme", str(readme)]) == 1
    assert "did not contain a valid JWT" in capsys.readouterr().err

    monkeypatch.setattr(
        urllib.request,
        "urlopen",
        lambda *_args, **_kwargs: _FakeResponse("[]"),
    )
    assert sync_dockerhub_readme.main(["--readme", str(readme)]) == 1
    assert "Unexpected JSON response type" in capsys.readouterr().err


def test_allow_insufficient_scope_warns_only_on_403_scope_error(
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
    tmp_path: Path,
) -> None:
    """Verify --allow-insufficient-scope exits 0 on 403 insufficient scope, 1 on 401/500."""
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

    monkeypatch.setattr(urllib.request, "urlopen", _scope_403)
    assert sync_dockerhub_readme.main(["--readme", str(readme)]) == 1
    capsys.readouterr()

    assert sync_dockerhub_readme.main(["--readme", str(readme), "--allow-insufficient-scope"]) == 0
    err = capsys.readouterr().err
    assert "Warning:" in err
    assert "dckr_pat_rw_only" not in err

    def _auth_401(req: urllib.request.Request, timeout: float = 0.0) -> _FakeResponse:
        assert timeout > 0
        raise urllib.error.HTTPError(
            url=req.full_url,
            code=401,
            msg="Unauthorized",
            hdrs=None,  # type: ignore[arg-type]
            fp=io.BytesIO(b'{"message":"incorrect username or password"}'),
        )

    monkeypatch.setattr(urllib.request, "urlopen", _auth_401)
    assert sync_dockerhub_readme.main(["--readme", str(readme), "--allow-insufficient-scope"]) == 1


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
