# Copyright 2026 Kanban Platform Contributors
# Apache-2.0 License. See LICENSE for details.
"""Regression and SSH option-injection closure tests for KAN-651 (SEC-CNTWEB-007).

Covers:
1. Authorized Happy-Path Non-Regression (standard ssh://, SCP git@host:path,
   https://, IPv6 literals, and unkeyed SSH mirror hardening).
2. Exploit / Bypass Closure (CWE-88 leading-dash SSH usernames/hostnames in
   both ssh:// and SCP syntax, disallowed username/hostname syntax, out-of-range
   and non-numeric ports avoiding ValueError/500, and API 400 fail-closed checks).
3. Mode & Environment Parity (unkeyed vs keyed SSH known_hosts isolation,
   air_gap_mode with allowed_git_cidrs, and allow_file_protocol=True).
4. Resource, Concurrency & Boundary Limits (port 1/65535 vs 0/65536, username
   length 64 vs 65, hostname length 253 vs 254, and DB zero-row safety).
"""

from __future__ import annotations

import os
import stat
import uuid
from pathlib import Path
from types import SimpleNamespace
from typing import TYPE_CHECKING, cast

import pytest
from sqlalchemy import select

from database.models.repo_binding import ProjectRepoBinding
from kanban.repos.mirror import (
    FakeGitCommandRunner,
    GitResult,
    MirrorManager,
    MirrorPolicy,
)
from kanban.repos.url_policy import (
    RepoUrlRejectedError,
    ValidatedRemoteUrl,
    async_validate_remote_url,
    validate_remote_url,
)
from kanban.security.envelope import StaticKekProvider

if TYPE_CHECKING:
    from collections.abc import Awaitable, Callable, Sequence

    import httpx

    from kanban.tests.api.conftest import ApiEnv, SeededUser


def _make_binding(
    *,
    remote_url: str,
    ssh_known_hosts: str | None = None,
) -> ProjectRepoBinding:
    return cast(
        "ProjectRepoBinding",
        SimpleNamespace(
            id=uuid.uuid4(),
            workspace_id=uuid.uuid4(),
            project_id=uuid.uuid4(),
            remote_url=remote_url,
            default_ref="main",
            credential_ciphertext=None,
            credential_dek_kid=None,
            ssh_known_hosts=ssh_known_hosts,
            last_fetched_commit=None,
            last_fetch_error=None,
        ),
    )


class _KnownHostsInspectingRunner(FakeGitCommandRunner):
    """Fake runner asserting known_hosts exists with 0600 mode during SSH execution."""

    def __init__(self, responses: Sequence[GitResult] | None = None) -> None:
        super().__init__(list(responses) if responses else None)
        self.observed_ssh_cmd: str | None = None
        self.known_hosts_mode: int | None = None
        self.known_hosts_path: Path | None = None

    def _inspect_known_hosts(self, kh_path: str) -> None:
        path_obj = Path(kh_path)
        self.known_hosts_path = path_obj
        if path_obj.exists():
            self.known_hosts_mode = stat.S_IMODE(path_obj.stat().st_mode)

    async def run(
        self,
        argv: Sequence[str],
        env: dict[str, str] | object,
        timeout_seconds: float = 120.0,
    ) -> GitResult:
        for arg in argv:
            if arg.startswith("core.sshCommand="):
                cmd = arg.split("core.sshCommand=", 1)[1]
                self.observed_ssh_cmd = cmd
                for token in cmd.split():
                    if token.startswith("UserKnownHostsFile="):
                        self._inspect_known_hosts(token.split("UserKnownHostsFile=", 1)[1])
        return await super().run(argv, env, timeout_seconds)  # type: ignore[arg-type]


# ---------------------------------------------------------------------------
# Category 1: Authorized Happy-Path Non-Regression
# ---------------------------------------------------------------------------


@pytest.mark.asyncio
async def test_valid_ssh_scp_https_and_ipv6_urls_pass_validation() -> None:
    """Valid ssh://, SCP, https://, and bracketed IPv6 URLs validate cleanly."""
    ssh_res = validate_remote_url(
        "ssh://deploy-user_1@gitlab.internal.corp:2222/group/repo.git",
        resolver=lambda _h: ["140.82.121.3"],
    )
    assert ssh_res.scheme == "ssh"
    assert ssh_res.host == "gitlab.internal.corp"
    assert ssh_res.port == 2222

    scp_res = await async_validate_remote_url(
        "git@github.com:ThumbsUp-HQ/kanban.git",
        resolver=lambda _h: ["140.82.121.3"],
    )
    assert scp_res.normalized_url == "ssh://git@github.com/ThumbsUp-HQ/kanban.git"
    assert scp_res.port == 22

    ipv6_res = validate_remote_url("https://[2606:50c0:8000::154]:8443/org/repo.git")
    assert ipv6_res.host == "2606:50c0:8000::154"
    assert ipv6_res.port == 8443


@pytest.mark.asyncio
async def test_mirror_manager_unkeyed_ssh_still_enforces_hardened_ssh_command(
    tmp_path: Path,
) -> None:
    """SSH repositories without deploy keys still enforce full core.sshCommand hardening."""
    runner = _KnownHostsInspectingRunner(
        responses=[
            GitResult(0, "cloned", ""),
            GitResult(0, "a" * 40 + "\n", ""),
        ]
    )
    manager = MirrorManager(
        base_dir=tmp_path / "mirrors",
        policy=MirrorPolicy(allow_file_protocol=False),
        runner=runner,
    )
    binding = _make_binding(
        remote_url="ssh://git@github.com/org/public-ssh.git",
        ssh_known_hosts="github.com ssh-ed25519 AAAAC3NzaC1lZDI1NTE5AAAAIMockKey",
    )

    await manager.clone_or_fetch(binding, resolver=lambda _h: ["140.82.121.3"])

    assert runner.observed_ssh_cmd is not None
    assert "-F /dev/null" in runner.observed_ssh_cmd
    assert "-o BatchMode=yes" in runner.observed_ssh_cmd
    assert "-o StrictHostKeyChecking=yes" in runner.observed_ssh_cmd
    assert "-o HostName=127.0.0.1" in runner.observed_ssh_cmd
    assert "-o HostKeyAlias=github.com" in runner.observed_ssh_cmd
    assert "-o ProxyCommand=none" in runner.observed_ssh_cmd
    assert runner.known_hosts_mode == 0o600
    assert runner.known_hosts_path is not None
    assert not runner.known_hosts_path.exists()


# ---------------------------------------------------------------------------
# Category 2: Exploit / Bypass Closure (SEC-CNTWEB-007 / CWE-88)
# ---------------------------------------------------------------------------


@pytest.mark.parametrize(
    ("malicious_url", "expected_reason"),
    [
        ("ssh://-oProxyCommand=id@github.com/org/repo.git", "OPTION_INJECTION"),
        ("ssh://-i/etc/passwd@github.com/org/repo.git", "OPTION_INJECTION"),
        ("-oProxyCommand=id@github.com:org/repo.git", "OPTION_INJECTION"),
        ("git@-evil.com:org/repo.git", "OPTION_INJECTION"),
        ("git@-oProxyCommand=id:org/repo.git", "OPTION_INJECTION"),
        ("ssh://git@-evil.com/org/repo.git", "OPTION_INJECTION"),
        ("https://-evil.com/org/repo.git", "OPTION_INJECTION"),
        ("ssh://git=evil@github.com/org/repo.git", "INVALID_USERNAME"),
        ("ssh://%2doProxyCommand=id@github.com/org/repo.git", "INVALID_USERNAME"),
        ("https://evil_host.example.com/repo.git", "INVALID_HOSTNAME"),
        ("https://evil-.example.com/repo.git", "INVALID_HOSTNAME"),
        ("ssh://git@%2devil.com/org/repo.git", "INVALID_HOSTNAME"),
        ("https://github.com:99999/org/repo.git", "INVALID_PORT"),
        ("https://github.com:abc/org/repo.git", "INVALID_PORT"),
        ("https://github.com:-1/org/repo.git", "INVALID_PORT"),
        ("https://github.com:0/org/repo.git", "INVALID_PORT"),
        ("https://github.com:65536/org/repo.git", "INVALID_PORT"),
        ("ssh://git@github.com:99999/org/repo.git", "INVALID_PORT"),
    ],
)
@pytest.mark.asyncio
async def test_ssh_option_injection_and_invalid_ports_rejected_fail_closed(
    malicious_url: str,
    expected_reason: str,
) -> None:
    """Leading-dash user/host, bad authority chars, and invalid ports fail deterministically."""
    with pytest.raises(RepoUrlRejectedError) as sync_exc:
        validate_remote_url(malicious_url, resolver=lambda _h: ["140.82.121.3"])
    assert sync_exc.value.reason == expected_reason

    with pytest.raises(RepoUrlRejectedError) as async_exc:
        await async_validate_remote_url(malicious_url, resolver=lambda _h: ["140.82.121.3"])
    assert async_exc.value.reason == expected_reason


@pytest.mark.committed_db
@pytest.mark.parametrize(
    "hostile_url",
    [
        "ssh://-oProxyCommand=id@github.com/org/repo.git",
        "git@-evil.com:org/repo.git",
        "https://github.com:99999/org/repo.git",
    ],
)
@pytest.mark.asyncio
async def test_api_rejects_ssh_option_injection_and_bad_ports_without_500(
    api_env: ApiEnv,
    make_user: Callable[..., Awaitable[SeededUser]],
    make_project: Callable[..., Awaitable[uuid.UUID]],
    as_principal: Callable[..., httpx.AsyncClient],
    hostile_url: str,
) -> None:
    """POST /repo-bindings returns 400 (never 500) and stores zero rows on injection/port errors."""
    admin = await make_user("sec007_admin", workspace_role="WORKSPACE_ADMIN")
    project_id = await make_project("S07", created_by=admin)
    client = as_principal(admin, aal_level=2)

    resp = await client.post(
        f"/api/v1/projects/{project_id}/repo-bindings",
        json={
            "slug": "ssh-opt-inj",
            "remote_url": hostile_url,
            "default_ref": "main",
            "access_mode": "bare_git_tools",
        },
    )
    assert resp.status_code == 422, resp.text
    assert resp.json()["code"] == "REPO_URL_REJECTED"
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


# ---------------------------------------------------------------------------
# Category 3: Mode & Environment Parity
# ---------------------------------------------------------------------------


@pytest.mark.asyncio
async def test_mode_parity_air_gap_ssh_and_file_protocol(tmp_path: Path) -> None:
    """Air-gap CIDR allowlisted SSH and allow_file_protocol=True local mirrors stay functional."""
    kek = StaticKekProvider({"k007": os.urandom(32)}, "k007")
    runner = _KnownHostsInspectingRunner(
        responses=[
            GitResult(0, "cloned", ""),
            GitResult(0, "1" * 40 + "\n", ""),
            GitResult(0, "cloned", ""),
            GitResult(0, "2" * 40 + "\n", ""),
        ]
    )

    mgr_airgap = MirrorManager(base_dir=tmp_path / "m1", runner=runner, kek_provider=kek)
    ssh_binding = _make_binding(remote_url="ssh://git@git.internal.local:2222/team/repo.git")
    await mgr_airgap.clone_or_fetch(
        ssh_binding,
        allowed_git_cidrs=["10.20.0.0/16"],
        air_gap_mode=True,
        resolver=lambda _h: ["10.20.1.5"],
    )
    assert runner.observed_ssh_cmd is not None
    assert "-o HostKeyAlias=git.internal.local" in runner.observed_ssh_cmd

    mgr_file = MirrorManager(
        base_dir=tmp_path / "m2",
        policy=MirrorPolicy(allow_file_protocol=True),
        runner=runner,
    )
    file_binding = _make_binding(remote_url="file:///srv/local/repo.git")
    await mgr_file.clone_or_fetch(file_binding)
    file_argv, _ = runner.calls[2]
    assert "protocol.file.allow=always" in file_argv


# ---------------------------------------------------------------------------
# Category 4: Resource, Concurrency & Boundary Limits
# ---------------------------------------------------------------------------


def test_authority_port_and_length_boundaries() -> None:
    """Exact port (1..65535), username (1..64), and hostname (1..253) bounds behave strictly."""
    for valid_port in (1, 65535):
        res = validate_remote_url(
            f"ssh://u@a:{valid_port}/repo.git",
            resolver=lambda _h: ["140.82.121.3"],
        )
        assert res.port == valid_port

    user_64 = "a" * 64
    res_u64 = validate_remote_url(
        f"ssh://{user_64}@github.com/repo.git",
        resolver=lambda _h: ["140.82.121.3"],
    )
    assert res_u64.host == "github.com"

    user_65 = "a" * 65
    with pytest.raises(RepoUrlRejectedError) as u_exc:
        validate_remote_url(
            f"ssh://{user_65}@github.com/repo.git",
            resolver=lambda _h: ["140.82.121.3"],
        )
    assert u_exc.value.reason == "INVALID_USERNAME"

    host_253 = f"{'a' * 63}.{'b' * 63}.{'c' * 63}.{'d' * 61}"
    assert len(host_253) == 253
    res_h253 = validate_remote_url(
        f"https://{host_253}/repo.git",
        resolver=lambda _h: ["140.82.121.3"],
    )
    assert res_h253.host == host_253

    host_254 = f"{'a' * 63}.{'b' * 63}.{'c' * 63}.{'d' * 62}"
    assert len(host_254) == 254
    with pytest.raises(RepoUrlRejectedError) as h_exc:
        validate_remote_url(
            f"https://{host_254}/repo.git",
            resolver=lambda _h: ["140.82.121.3"],
        )
    assert h_exc.value.reason == "INVALID_HOSTNAME"


@pytest.mark.asyncio
async def test_mirror_manager_ssh_fails_closed_if_pinned_ip_missing(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Defensive fail-closed check rejects SSH execution if validated pinned_ip is missing."""
    runner = FakeGitCommandRunner()
    manager = MirrorManager(base_dir=tmp_path / "mirrors", runner=runner)
    binding = _make_binding(remote_url="ssh://git@github.com/org/repo.git")

    async def _empty_pinned(*_args: object, **_kwargs: object) -> ValidatedRemoteUrl:
        return ValidatedRemoteUrl(
            raw_url="ssh://git@github.com/org/repo.git",
            normalized_url="ssh://git@github.com/org/repo.git",
            scheme="ssh",
            host="github.com",
            port=22,
            pinned_ip="",
            path="/org/repo.git",
        )

    monkeypatch.setattr("kanban.repos.mirror.async_validate_remote_url", _empty_pinned)

    with pytest.raises(RepoUrlRejectedError) as exc_info:
        await manager.clone_or_fetch(binding)
    assert exc_info.value.reason == "SSH_HARDENING_REQUIRED"
    assert len(runner.calls) == 0
