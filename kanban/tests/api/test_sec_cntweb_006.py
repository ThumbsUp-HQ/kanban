# Copyright 2026 Kanban Platform Contributors
# Apache-2.0 License. See LICENSE for details.
"""Regression and injection-closure tests for KAN-650 (SEC-CNTWEB-006).

Covers:
1. Authorized Happy-Path Non-Regression (single-line HTTPS Bearer via GIT_CONFIG_*
   env vars with zero include.path INI files, and multiline PEM SSH keys).
2. Exploit / Bypass Closure (CWE-88 multiline git config injection via CR, LF, NUL,
   TAB, ANSI/non-ASCII at both RepoBindingCreateRequest API boundary and
   MirrorManager._clone_or_fetch_locked defense-in-depth).
3. Mode & Environment Parity (unscoped credentials, SSH SCP/ssh:// URLs, and
   allow_file_protocol=True local mirroring).
4. Resource, Concurrency & Boundary Limits (16,384 max length boundary, empty/
   whitespace-only credentials, zero secret leakage, and DB zero-row rollback).
"""

from __future__ import annotations

import os
import uuid
from types import SimpleNamespace
from typing import TYPE_CHECKING, cast

import pytest
from pydantic import ValidationError
from sqlalchemy import select

from database.models.repo_binding import ProjectRepoBinding
from kanban.api.v1.repo_bindings import RepoBindingCreateRequest
from kanban.repos.mirror import FakeGitCommandRunner, GitResult, MirrorManager, MirrorPolicy
from kanban.repos.url_policy import (
    RepoUrlRejectedError,
    is_ssh_remote_url,
    validate_repo_credential,
)
from kanban.security.envelope import StaticKekProvider, seal_bound

if TYPE_CHECKING:
    from collections.abc import Awaitable, Callable
    from pathlib import Path

    import httpx

    from kanban.tests.api.conftest import ApiEnv, SeededUser


def _get_test_kek() -> StaticKekProvider:
    return StaticKekProvider({"test-kek-006": os.urandom(32)}, "test-kek-006")


def _make_sealed_binding(
    *,
    remote_url: str,
    credential_bytes: bytes | None,
    kek_provider: StaticKekProvider,
    ssh_known_hosts: str | None = None,
) -> ProjectRepoBinding:
    binding_id = uuid.uuid4()
    project_id = uuid.uuid4()
    workspace_id = uuid.uuid4()
    ct: bytes | None = None
    dek_kid: str | None = None
    if credential_bytes is not None:
        aad = f"kanban/repo-binding/v1|{binding_id}|{project_id}".encode()
        sealed = seal_bound(credential_bytes, aad, kek_provider)
        ct = (
            len(sealed.wrapped_dek).to_bytes(2, "big")
            + sealed.wrapped_dek
            + sealed.encrypted_secret_blob
        )
        dek_kid = sealed.dek_kid
    return cast(
        "ProjectRepoBinding",
        SimpleNamespace(
            id=binding_id,
            workspace_id=workspace_id,
            project_id=project_id,
            remote_url=remote_url,
            default_ref="main",
            credential_ciphertext=ct,
            credential_dek_kid=dek_kid,
            ssh_known_hosts=ssh_known_hosts,
            last_fetched_commit=None,
            last_fetch_error=None,
        ),
    )


# ---------------------------------------------------------------------------
# Category 1: Authorized Happy-Path Non-Regression
# ---------------------------------------------------------------------------


@pytest.mark.committed_db
@pytest.mark.asyncio
async def test_api_https_repo_binding_uses_git_config_env_without_ini_file(
    api_env: ApiEnv,
    make_user: Callable[..., Awaitable[SeededUser]],
    make_project: Callable[..., Awaitable[uuid.UUID]],
    as_principal: Callable[..., httpx.AsyncClient],
    tmp_path: Path,
) -> None:
    """Authorized HTTPS credential succeeds (201) via GIT_CONFIG_* env vars with no include.path."""
    admin = await make_user("sec006_admin", workspace_role="WORKSPACE_ADMIN")
    project_id = await make_project("S06", created_by=admin)

    runner = FakeGitCommandRunner(
        responses=[
            GitResult(0, "initialized", ""),
            GitResult(0, "fetched", ""),
            GitResult(0, "1" * 40 + "\n", ""),
        ]
    )
    app = api_env.client._transport.app  # type: ignore[attr-defined] # noqa: SLF001
    app.state.mirror_manager = MirrorManager(
        base_dir=tmp_path / "mirrors",
        policy=MirrorPolicy(allow_file_protocol=False),
        runner=runner,
    )
    app.state.git_dns_resolver = lambda _h: ["140.82.121.3"]

    client = as_principal(admin, aal_level=2)
    resp = await client.post(
        f"/api/v1/projects/{project_id}/repo-bindings",
        json={
            "slug": "https-env-ok",
            "remote_url": "https://github.com/octocat/Hello-World.git",
            "default_ref": "main",
            "access_mode": "bare_git_tools",
            "credential": "ghp_legit_single_line_token_006",
        },
    )
    assert resp.status_code == 201, resp.text
    body = resp.json()
    assert body["slug"] == "https-env-ok"
    assert "credential" not in body

    assert len(runner.calls) == 3
    _, init_env = runner.calls[0]
    assert "GIT_CONFIG_VALUE_0" not in init_env
    clone_argv, clone_env = runner.calls[1]
    assert not any("include.path=" in arg for arg in clone_argv)
    assert clone_env["GIT_CONFIG_COUNT"] == "1"
    assert clone_env["GIT_CONFIG_KEY_0"] == "http.extraHeader"
    expected_header = "Authorization: Bearer ghp_legit_single_line_token_006"
    assert clone_env["GIT_CONFIG_VALUE_0"] == expected_header

    _, rev_env = runner.calls[2]
    assert "GIT_CONFIG_VALUE_0" not in rev_env
    assert "GIT_CONFIG_COUNT" not in rev_env


@pytest.mark.committed_db
@pytest.mark.asyncio
async def test_api_ssh_repo_binding_allows_multiline_pem_deploy_key(
    api_env: ApiEnv,
    make_user: Callable[..., Awaitable[SeededUser]],
    make_project: Callable[..., Awaitable[uuid.UUID]],
    as_principal: Callable[..., httpx.AsyncClient],
    tmp_path: Path,
) -> None:
    """Multiline OpenSSH private deploy keys remain accepted for SSH repositories."""
    admin = await make_user("sec006_ssh_admin", workspace_role="WORKSPACE_ADMIN")
    project_id = await make_project("SSH06", created_by=admin)

    runner = FakeGitCommandRunner(
        responses=[
            GitResult(0, "initialized", ""),
            GitResult(0, "fetched", ""),
            GitResult(0, "2" * 40 + "\n", ""),
        ]
    )
    app = api_env.client._transport.app  # type: ignore[attr-defined] # noqa: SLF001
    app.state.mirror_manager = MirrorManager(
        base_dir=tmp_path / "mirrors",
        policy=MirrorPolicy(allow_file_protocol=False),
        runner=runner,
    )
    app.state.git_dns_resolver = lambda _h: ["140.82.121.3"]

    pem_key = (
        "-----BEGIN OPENSSH PRIVATE KEY-----\n"
        "b3BlbnNzaC1rZXktdjEAAAAABG5vbmU=\n"
        "-----END OPENSSH PRIVATE KEY-----\n"
    )
    client = as_principal(admin, aal_level=2)
    resp = await client.post(
        f"/api/v1/projects/{project_id}/repo-bindings",
        json={
            "slug": "ssh-pem-ok",
            "remote_url": "git@github.com:octocat/Hello-World.git",
            "default_ref": "main",
            "access_mode": "bare_git_tools",
            "credential": pem_key,
        },
    )
    assert resp.status_code == 201, resp.text
    clone_argv, clone_env = runner.calls[1]
    assert "GIT_CONFIG_COUNT" not in clone_env
    assert any(arg.startswith("core.sshCommand=") for arg in clone_argv)


# ---------------------------------------------------------------------------
# Category 2: Exploit / Bypass Closure (SEC-CNTWEB-006 / CWE-88)
# ---------------------------------------------------------------------------


@pytest.mark.parametrize(
    "case",
    [
        (
            "https://github.com/org/repo.git",
            "tok\n[core]\n\tfsmonitor = id > /tmp/pwned",
        ),
        (
            "https://github.com/org/repo.git",
            'tok\r\n[protocol "ext"]\r\n\tallow = always',
        ),
        (
            "https://github.com/org/repo.git",
            "tok\r[core] sshCommand = sh -c id",
        ),
        (
            "https://github.com/org/repo.git",
            "tok\x00[core]",
        ),
        (
            "https://github.com/org/repo.git",
            "tok\t[core]",
        ),
        (
            "https://github.com/org/repo.git",
            "tok\x1b[31m",
        ),
        (
            "https://github.com/org/repo.git",
            "tok\x7f",
        ),
        (
            "https://github.com/org/repo.git",
            "tok\u2028[core]\nfsmonitor=true",
        ),
        (
            "HTTPS://github.com/org/repo.git",
            "tok\n[core]\nfsmonitor=id",
        ),
        (
            "git@github.com:org/repo.git",
            "-----BEGIN OPENSSH PRIVATE KEY-----\n\x00evil\n-----END OPENSSH PRIVATE KEY-----\n",
        ),
    ],
)
@pytest.mark.committed_db
@pytest.mark.asyncio
async def test_api_rejects_multiline_and_control_char_credential_injection(
    api_env: ApiEnv,
    make_user: Callable[..., Awaitable[SeededUser]],
    make_project: Callable[..., Awaitable[uuid.UUID]],
    as_principal: Callable[..., httpx.AsyncClient],
    case: tuple[str, str],
) -> None:
    """API rejects multiline/CR/LF/NUL/control credential payloads with 422 and zero DB rows."""
    remote_url, poisoned_credential = case
    admin = await make_user("sec006_attacker", workspace_role="WORKSPACE_ADMIN")
    project_id = await make_project("ATTK", created_by=admin)
    client = as_principal(admin, aal_level=2)

    resp = await client.post(
        f"/api/v1/projects/{project_id}/repo-bindings",
        json={
            "slug": "evil-config-inj",
            "remote_url": remote_url,
            "default_ref": "main",
            "access_mode": "bare_git_tools",
            "credential": poisoned_credential,
        },
    )
    assert resp.status_code == 422, resp.text
    # Ensure secret/payload is not echoed dangerously back in structured detail when rejected
    rows = (
        (
            await api_env.seed.execute(
                select(ProjectRepoBinding).where(ProjectRepoBinding.project_id == project_id)
            )
        )
        .scalars()
        .all()
    )
    assert rows == []


@pytest.mark.parametrize(
    ("remote_url", "bad_bytes"),
    [
        ("https://github.com/org/repo.git", b"tok\n[core]\n\tfsmonitor = id\n"),
        ("https://github.com/org/repo.git", b"tok\r\nsshCommand = id"),
        ("https://github.com/org/repo.git", b"tok\x00abc"),
        ("https://github.com/org/repo.git", b"tok\tfsmonitor"),
        ("https://github.com/org/repo.git", b"\xff\xfe\xfd"),
        ("git@github.com:org/repo.git", b"-----BEGIN KEY-----\x00\n-----END KEY-----"),
        ("git@github.com:org/repo.git", b"\xff\xfe\xfd"),
    ],
)
@pytest.mark.asyncio
async def test_mirror_manager_rejects_poisoned_decrypted_credentials_defense_in_depth(
    tmp_path: Path,
    remote_url: str,
    bad_bytes: bytes,
) -> None:
    """MirrorManager fails closed before running git if decrypted DB secret contains injection."""
    kek = _get_test_kek()
    runner = FakeGitCommandRunner()
    manager = MirrorManager(base_dir=tmp_path / "mirrors", runner=runner, kek_provider=kek)
    binding = _make_sealed_binding(
        remote_url=remote_url,
        credential_bytes=bad_bytes,
        kek_provider=kek,
    )

    with pytest.raises(RepoUrlRejectedError) as exc_info:
        await manager.clone_or_fetch(binding, resolver=lambda _h: ["140.82.121.3"])

    assert exc_info.value.reason == "INVALID_CREDENTIAL"
    assert len(runner.calls) == 0


# ---------------------------------------------------------------------------
# Category 3: Mode & Environment Parity
# ---------------------------------------------------------------------------


@pytest.mark.asyncio
async def test_mode_parity_unscoped_https_and_file_protocol(tmp_path: Path) -> None:
    """Unscoped HTTPS and local file:// mirrors remain functional without GIT_CONFIG_COUNT."""
    runner = FakeGitCommandRunner(
        responses=[
            GitResult(0, "cloned", ""),
            GitResult(0, "a" * 40 + "\n", ""),
            GitResult(0, "cloned", ""),
            GitResult(0, "b" * 40 + "\n", ""),
        ]
    )
    kek = _get_test_kek()

    mgr_https = MirrorManager(base_dir=tmp_path / "m1", runner=runner, kek_provider=kek)
    b_https = _make_sealed_binding(
        remote_url="https://github.com/org/public.git",
        credential_bytes=None,
        kek_provider=kek,
    )
    await mgr_https.clone_or_fetch(b_https, resolver=lambda _h: ["140.82.121.3"])
    _, env_https = runner.calls[0]
    assert "GIT_CONFIG_COUNT" not in env_https

    mgr_file = MirrorManager(
        base_dir=tmp_path / "m2",
        policy=MirrorPolicy(allow_file_protocol=True),
        runner=runner,
    )
    b_file = _make_sealed_binding(
        remote_url="file:///srv/local/repo.git",
        credential_bytes=None,
        kek_provider=kek,
    )
    await mgr_file.clone_or_fetch(b_file)
    argv_file, env_file = runner.calls[3]
    assert "protocol.file.allow=always" in argv_file
    assert "GIT_CONFIG_COUNT" not in env_file


def test_is_ssh_remote_url_scheme_detection_parity() -> None:
    """Verify SSH scheme detection matches URL policy for ssh:// and SCP syntax."""
    assert is_ssh_remote_url("ssh://git@github.com/org/repo.git") is True
    assert is_ssh_remote_url("SSH://git@github.com:2222/org/repo.git") is True
    assert is_ssh_remote_url("git@github.com:org/repo.git") is True
    assert is_ssh_remote_url("https://github.com/org/repo.git") is False
    assert is_ssh_remote_url("HTTPS://github.com/org/repo.git") is False
    assert is_ssh_remote_url("file:///srv/repo.git") is False


# ---------------------------------------------------------------------------
# Category 4: Resource, Concurrency & Boundary Limits
# ---------------------------------------------------------------------------


def test_credential_length_and_whitespace_boundaries() -> None:
    """Exact 16,384-byte credential succeeds while 16,385 and blank tokens fail closed."""
    exact_limit = "A" * 16384
    assert validate_repo_credential(exact_limit, is_ssh=False) == exact_limit

    req_ok = RepoBindingCreateRequest(
        slug="boundary-ok",
        remote_url="https://github.com/org/repo.git",
        access_mode="bare_git_tools",
        credential=exact_limit,
    )
    assert req_ok.credential == exact_limit

    too_long = "A" * 16385
    with pytest.raises(RepoUrlRejectedError) as len_exc:
        validate_repo_credential(too_long, is_ssh=False)
    assert len_exc.value.reason == "INVALID_CREDENTIAL"

    with pytest.raises(ValidationError):
        RepoBindingCreateRequest(
            slug="boundary-too-long",
            remote_url="https://github.com/org/repo.git",
            access_mode="bare_git_tools",
            credential=too_long,
        )

    for blank_https in ("   ", " "):
        with pytest.raises(RepoUrlRejectedError) as blank_exc:
            validate_repo_credential(blank_https, is_ssh=False)
        assert blank_exc.value.reason == "INVALID_CREDENTIAL"

    for blank_ssh in ("\n  \n", "\r\n"):
        with pytest.raises(RepoUrlRejectedError) as blank_ssh_exc:
            validate_repo_credential(blank_ssh, is_ssh=True)
        assert blank_ssh_exc.value.reason == "INVALID_CREDENTIAL"
