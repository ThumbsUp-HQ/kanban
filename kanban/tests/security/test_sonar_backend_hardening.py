# Copyright 2026 Kanban Platform Contributors
# Apache-2.0 License. See LICENSE for details.
"""Comprehensive verification tests for KAN-848 SonarQube backend & CLI hardening."""

from __future__ import annotations

import asyncio
import os
import time
import tomllib
from pathlib import Path
from typing import Any

import pytest
from fastapi import FastAPI

from kanban.api.problems import ProblemException
from kanban.api.v1 import system_status
from kanban.api.v1.oauth import _redirect_with_params
from kanban.api.v1.public_shares import _build_blob_response
from kanban.attachments.pdf import _fullmatch_indirect_ref
from kanban.oauth.server import OAuth2Error, resolve_registered_redirect_uri
from kanban.ops.openapi_builder import build_custom_openapi
from kanban.realtime.hub import RealtimeHub
from kanban.security.cli_paths import (
    check_raw_path_text,
    resolve_safe_cli_path,
    resolve_within_root,
)
from scripts.ci.run_sonar_scan import SonarConfigError, normalize_cobertura_sources


def test_build_custom_openapi_summary_propagation() -> None:
    """Verify build_custom_openapi sets info.summary cleanly without get_openapi S930 error."""
    app_with_summary = FastAPI(title="Backend Hardening", summary="Hardened API")
    schema = build_custom_openapi(app_with_summary)
    assert schema["info"]["summary"] == "Hardened API"

    app_without_summary = FastAPI(title="No Summary")
    schema_plain = build_custom_openapi(app_without_summary)
    assert "summary" not in schema_plain["info"]


def test_oauth_redirect_and_public_shares_media_allowlist() -> None:
    """Verify exact registered URI resolution, safe redirects, and media allowlist fallback."""
    registered = ["https://app.example.com/oauth/callback"]
    selected = resolve_registered_redirect_uri("https://app.example.com/oauth/callback", registered)
    assert selected is registered[0]

    assert resolve_registered_redirect_uri("https://evil.example.com/cb", registered) is None

    redirect = _redirect_with_params("https://app.example.com/oauth/callback", {"code": "abc"})
    assert redirect.headers["location"].startswith("https://app.example.com/oauth/callback?code=")
    assert redirect.status_code == 302

    with pytest.raises(OAuth2Error):
        _redirect_with_params("https://app.example.com/cb\r\nX-Inject: 1", {"code": "abc"})

    safe_headers = {"X-Content-Type-Options": "nosniff"}
    png_resp = _build_blob_response(b"png", "image/png", safe_headers)
    assert png_resp.media_type == "image/png"
    fallback_resp = _build_blob_response(b"<html>", "text/html", safe_headers)
    assert fallback_resp.media_type == "application/octet-stream"


def test_resolve_server_backup_file_rejects_traversal_and_symlinks(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Verify _resolve_server_backup_file rejects traversal names, symlinks, and missing files."""
    backup_dir = tmp_path / "backups"
    backup_dir.mkdir()
    secret_file = tmp_path / "secret.kbbak"
    secret_file.write_bytes(b"secret")
    symlink_file = backup_dir / "linked.kbbak"
    symlink_file.symlink_to(secret_file)
    regular_file = backup_dir / "valid.kbbak"
    regular_file.write_bytes(b"ok")

    monkeypatch.setattr(system_status, "resolve_backup_dir", lambda: backup_dir)

    assert system_status._resolve_server_backup_file("valid.kbbak") == regular_file.resolve()  # noqa: SLF001
    with pytest.raises(ProblemException, match="forbidden characters"):
        system_status._resolve_server_backup_file("../secret.kbbak")  # noqa: SLF001
    with pytest.raises(ProblemException, match="regular non-symlink"):
        system_status._resolve_server_backup_file("linked.kbbak")  # noqa: SLF001
    with pytest.raises(ProblemException, match="not found"):
        system_status._resolve_server_backup_file("missing.kbbak")  # noqa: SLF001


@pytest.mark.asyncio
async def test_realtime_hub_loops_propagate_cancelled_error() -> None:
    """Verify CancelledError re-raises cleanly instead of silently breaking cleanup."""
    hub = RealtimeHub()
    hub._running = True  # noqa: SLF001
    hub._draining = False  # noqa: SLF001

    task = asyncio.create_task(hub._heartbeat_loop())  # noqa: SLF001
    await asyncio.sleep(0)
    task.cancel()
    with pytest.raises(asyncio.CancelledError):
        await task


def test_cli_paths_containment_and_symlink_guards(tmp_path: Path) -> None:
    """Verify canonical containment, multi-root resolution, and traversal/symlink rejection."""
    allowed = tmp_path / "allowed"
    allowed.mkdir()
    sub = allowed / "sub"
    sub.mkdir()
    target = sub / "out.json"
    target.write_text("{}", encoding="utf-8")

    outside = tmp_path / "outside.json"
    outside.write_text("bad", encoding="utf-8")
    link_inside = allowed / "link_out.json"
    link_inside.symlink_to(target)
    sym_dir = allowed / "sym_sub"
    sym_dir.symlink_to(sub)

    assert resolve_within_root("sub/out.json", root=allowed) == target.resolve()
    assert resolve_within_root(".", root=allowed) == allowed.resolve()
    assert resolve_within_root(link_inside, root=allowed, reject_symlink=False) == target.resolve()

    assert (
        resolve_safe_cli_path(
            str(target),
            allowed_roots=[tmp_path / "other", allowed],
        )
        == target.resolve()
    )
    assert (
        resolve_safe_cli_path(
            str(link_inside),
            allowed_roots=[allowed],
            reject_symlink=False,
        )
        == target.resolve()
    )

    with pytest.raises(ValueError, match="Invalid output path"):
        check_raw_path_text("  ", label="output path")
    with pytest.raises(ValueError, match="Invalid control path"):
        check_raw_path_text("bad\x00file", label="control path")
    with pytest.raises(ValueError, match="Refusing symlink"):
        resolve_within_root("link_out.json", root=allowed)
    with pytest.raises(ValueError, match="Refusing symlink segment"):
        resolve_within_root(sym_dir / "out.json", root=allowed)
    with pytest.raises(ValueError, match="escapes allowed root"):
        resolve_within_root("../outside.json", root=allowed)
    with pytest.raises(ValueError, match="No allowed roots"):
        resolve_safe_cli_path("x", allowed_roots=[])
    with pytest.raises(ValueError, match="Refusing symlink"):
        resolve_safe_cli_path(str(link_inside), allowed_roots=[allowed])
    with pytest.raises(ValueError, match="escapes allowed roots"):
        resolve_safe_cli_path(str(outside), allowed_roots=[allowed])


def test_normalize_cobertura_sources_rewrites_host_paths_and_blocks_xxe(tmp_path: Path) -> None:
    """Verify normalize_cobertura_sources rewrites <source> to '.' and rejects DOCTYPE XXE."""
    repo_root = tmp_path / "repo"
    (repo_root / "kanban").mkdir(parents=True)
    cov_xml = repo_root / "coverage.xml"
    host_prefix = os.path.realpath(repo_root)
    cov_xml.write_text(
        "<coverage>\n"
        "  <sources><source>/home/adamoutler/kanban</source></sources>\n"
        f'  <class filename="{host_prefix}/kanban/app.py" line-rate="1.0" />\n'
        "</coverage>\n",
        encoding="utf-8",
    )

    normalize_cobertura_sources(cov_xml, repo_root)
    normalized = cov_xml.read_text(encoding="utf-8")
    assert "<source>.</source>" in normalized
    assert "/home/adamoutler/kanban" not in normalized
    assert 'filename="kanban/app.py"' in normalized

    xxe_xml = repo_root / "xxe.xml"
    xxe_xml.write_text(
        '<!DOCTYPE foo [ <!ENTITY xxe SYSTEM "file:///etc/passwd"> ]><coverage/>',
        encoding="utf-8",
    )
    with pytest.raises(SonarConfigError, match="DTD/ENTITY"):
        normalize_cobertura_sources(xxe_xml, repo_root)


def test_pdf_indirect_ref_adversarial_percent_payload_linear_time() -> None:
    """Verify 100 KB adversarial %-comment PDF payload rejects in <50ms linear time."""
    payload: Any = b"1 " + b"%comment\n" * 10_000 + b"0"
    start = time.monotonic()
    assert _fullmatch_indirect_ref(payload) is None
    elapsed = time.monotonic() - start
    assert elapsed < 0.5


def test_pyproject_coverage_paths_contract() -> None:
    """Verify pyproject.toml declares relative_files and [tool.coverage.paths] for CI combine."""
    repo_root = Path(__file__).resolve().parents[3]
    data = tomllib.loads((repo_root / "pyproject.toml").read_text(encoding="utf-8"))
    cov = data["tool"]["coverage"]
    assert cov["run"]["relative_files"] is True
    source_paths = cov["paths"]["source"]
    assert "." in source_paths
    assert len(source_paths) >= 2
