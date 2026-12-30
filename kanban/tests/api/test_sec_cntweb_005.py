# Copyright 2026 Kanban Platform Contributors
# Apache-2.0 License. See LICENSE for details.
"""Regression and SSRF bypass-closure tests for KAN-649 (SEC-CNTWEB-005).

Covers:
1. Authorized Happy-Path Non-Regression (async/sync URL validation, HTTPS CONNECT
   tunneling, SSH loopback forwarding, and live loopback relay).
2. Exploit / Bypass Closure (CGNAT 100.64.0.0/10, NAT64 64:ff9b::/96, invalid
   http.curloptResolve removal, unkeyed SSH pinning, CONNECT host/port mismatch,
   method smuggling, oversized/malformed headers, and runtime re-validation).
3. Mode & Environment Parity (allowed_git_cidrs CGNAT override, air_gap_mode,
   allow_file_protocol, and sync/async app.state.git_dns_resolver).
4. Resource, Concurrency & Timeout Boundaries (2.0s bounded DNS resolution,
   async/sync resolver timeouts, gaierror, and port boundary parsing).
"""

from __future__ import annotations

import asyncio
import ipaddress
import socket
import time
import uuid
from types import SimpleNamespace
from typing import TYPE_CHECKING, cast

import pytest

from kanban.repos.mirror import (
    FakeGitCommandRunner,
    GitResult,
    MirrorManager,
    MirrorPolicy,
    _ensure_pinned_ip_allowed,
    _parse_connect_authority,
    _PinnedHttpConnectProxy,
    _PinnedTcpForwarder,
    _PinnedTunnelTarget,
    _validate_connect_head,
)
from kanban.repos.url_policy import (
    DNS_RESOLVE_TIMEOUT_SECONDS,
    RepoUrlRejectedError,
    async_resolve_host_ips,
    async_validate_remote_url,
    classify_ip_address,
    validate_remote_url,
)

if TYPE_CHECKING:
    from collections.abc import Mapping, Sequence
    from pathlib import Path

    from database.models.repo_binding import ProjectRepoBinding


def _make_binding(
    *,
    remote_url: str = "https://github.com/org/repo.git",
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


class _RecordingAsyncTunnelRunner:
    """Custom non-FakeGitCommandRunner recording live proxy/SSH socket reachability."""

    def __init__(self) -> None:
        self.calls: list[list[str]] = []
        self.proxy_reachable = False

    async def run(
        self,
        argv: Sequence[str],
        env: Mapping[str, str],  # noqa: ARG002
        timeout_seconds: float = 120.0,  # noqa: ARG002
    ) -> GitResult:
        self.calls.append(list(argv))
        if "fetch" in argv:
            proxy_arg = next((a for a in argv if a.startswith("http.proxy=")), None)
            if proxy_arg is not None:
                port = int(proxy_arg.rsplit(":", 1)[1])
                reader, writer = await asyncio.open_connection("127.0.0.1", port)
                writer.close()
                await writer.wait_closed()
                self.proxy_reachable = reader is not None
            return GitResult(returncode=0, stdout="", stderr="")
        if "rev-parse" in argv:
            return GitResult(returncode=0, stdout="a" * 40 + "\n", stderr="")
        return GitResult(returncode=0, stdout="", stderr="")


class _MemoryStreamWriter:
    """Minimal in-memory StreamWriter stand-in for unit testing protocol error paths."""

    def __init__(self) -> None:
        self.buffer = bytearray()
        self.closed = False

    def write(self, data: bytes) -> None:
        self.buffer.extend(data)

    async def drain(self) -> None:
        return None

    def close(self) -> None:
        self.closed = True

    async def wait_closed(self) -> None:
        return None

    def can_write_eof(self) -> bool:
        return False


# ---------------------------------------------------------------------------
# Category 1: Authorized Happy-Path Non-Regression
# ---------------------------------------------------------------------------


@pytest.mark.asyncio
async def test_async_validate_remote_url_allows_public_https_and_ssh() -> None:
    """Valid HTTPS and SCP-style SSH URLs pass async validation and return pinned_ip."""
    https_res = await async_validate_remote_url(
        "https://github.com/ThumbsUp-HQ/kanban.git",
        resolver=lambda _h: ["140.82.121.3"],
    )
    assert https_res.scheme == "https"
    assert https_res.host == "github.com"
    assert https_res.port == 443
    assert https_res.pinned_ip == "140.82.121.3"

    async def _async_dns(_host: str) -> list[str]:
        return ["2606:50c0:8000::154"]

    ssh_res = await async_validate_remote_url(
        "git@github.com:ThumbsUp-HQ/kanban.git",
        resolver=_async_dns,
    )
    assert ssh_res.scheme == "ssh"
    assert ssh_res.normalized_url == "ssh://git@github.com/ThumbsUp-HQ/kanban.git"
    assert ssh_res.port == 22
    assert ssh_res.pinned_ip == "2606:50c0:8000::154"


@pytest.mark.asyncio
@pytest.mark.enable_socket
@pytest.mark.allow_hosts(["127.0.0.1"])
async def test_live_pinned_connect_proxy_relays_traffic_strictly_to_pinned_ip() -> None:
    """Live _PinnedHttpConnectProxy tunnels CONNECT strictly to pinned_ip without DNS."""
    received_on_upstream: list[bytes] = []

    async def _upstream_echo(reader: asyncio.StreamReader, writer: asyncio.StreamWriter) -> None:
        try:
            data = await reader.read(1024)
            received_on_upstream.append(data)
            writer.write(b"ACK:" + data)
            await writer.drain()
        finally:
            writer.close()
            await writer.wait_closed()

    upstream_srv = await asyncio.start_server(_upstream_echo, host="127.0.0.1", port=0)
    upstream_port = int(upstream_srv.sockets[0].getsockname()[1])

    try:
        target = _PinnedTunnelTarget(
            pinned_ip="127.0.0.1",
            target_port=upstream_port,
            allowed_git_cidrs=["127.0.0.1/32"],
            air_gap_mode=False,
        )
        async with _PinnedHttpConnectProxy(
            target,
            expected_host="nonexistent-rebind.invalid",
            bind_socket=True,
        ) as proxy:
            reader, writer = await asyncio.open_connection("127.0.0.1", proxy.listen_port)
            try:
                writer.write(
                    f"CONNECT nonexistent-rebind.invalid:{upstream_port} HTTP/1.1\r\n"
                    f"Host: nonexistent-rebind.invalid:{upstream_port}\r\n\r\n".encode("ascii")
                )
                await writer.drain()
                head = await reader.readuntil(b"\r\n\r\n")
                assert head.startswith(b"HTTP/1.1 200 Connection Established")

                writer.write(b"git-upload-pack")
                await writer.drain()
                writer.write_eof()
                reply = await reader.read(1024)
                assert reply == b"ACK:git-upload-pack"
                assert received_on_upstream == [b"git-upload-pack"]
            finally:
                writer.close()
                await writer.wait_closed()
    finally:
        upstream_srv.close()
        await upstream_srv.wait_closed()


@pytest.mark.asyncio
@pytest.mark.enable_socket
@pytest.mark.allow_hosts(["127.0.0.1"])
async def test_live_pinned_tcp_forwarder_relays_ssh_traffic() -> None:
    """Live _PinnedTcpForwarder forwards SSH bytes strictly to pinned_ip."""

    async def _ssh_banner(reader: asyncio.StreamReader, writer: asyncio.StreamWriter) -> None:
        try:
            writer.write(b"SSH-2.0-PinnedTest\r\n")
            await writer.drain()
            client_bytes = await reader.read(64)
            writer.write(client_bytes.upper())
            await writer.drain()
        finally:
            writer.close()
            await writer.wait_closed()

    upstream_srv = await asyncio.start_server(_ssh_banner, host="127.0.0.1", port=0)
    upstream_port = int(upstream_srv.sockets[0].getsockname()[1])

    try:
        target = _PinnedTunnelTarget(
            pinned_ip="127.0.0.1",
            target_port=upstream_port,
            allowed_git_cidrs=["127.0.0.1/32"],
            air_gap_mode=True,
        )
        async with _PinnedTcpForwarder(target, bind_socket=True) as forwarder:
            reader, writer = await asyncio.open_connection("127.0.0.1", forwarder.listen_port)
            try:
                banner = await reader.readline()
                assert banner == b"SSH-2.0-PinnedTest\r\n"
                writer.write(b"hello")
                await writer.drain()
                writer.write_eof()
                assert await reader.read(64) == b"HELLO"
            finally:
                writer.close()
                await writer.wait_closed()
    finally:
        upstream_srv.close()
        await upstream_srv.wait_closed()


@pytest.mark.asyncio
@pytest.mark.enable_socket
@pytest.mark.allow_hosts(["127.0.0.1"])
async def test_mirror_manager_binds_and_tears_down_live_proxy_for_real_runner(
    tmp_path: Path,
) -> None:
    """MirrorManager starts live 127.0.0.1 proxy for non-fake runners and tears it down."""
    runner = _RecordingAsyncTunnelRunner()
    manager = MirrorManager(base_dir=tmp_path, runner=runner, use_pinned_tunnel=True)
    binding = _make_binding(remote_url="https://github.com/org/repo.git")
    (tmp_path / str(binding.workspace_id) / f"{binding.id}.git").mkdir(parents=True)

    await manager.clone_or_fetch(binding, resolver=lambda _h: ["140.82.121.3"])

    assert runner.proxy_reachable is True
    clone_argv = runner.calls[1]
    assert not any(arg.startswith("http.curloptResolve=") for arg in clone_argv)
    proxy_arg = next(a for a in clone_argv if a.startswith("http.proxy="))
    port = int(proxy_arg.rsplit(":", 1)[1])

    # Proxy socket must be closed once clone_or_fetch returns
    with pytest.raises(ConnectionRefusedError):
        await asyncio.open_connection("127.0.0.1", port)


# ---------------------------------------------------------------------------
# Category 2: Exploit / Bypass Closure
# ---------------------------------------------------------------------------


@pytest.mark.parametrize(
    ("ip_str", "expected_reason"),
    [
        ("100.64.0.1", "DISALLOWED_IP_RANGE"),
        ("100.100.50.1", "DISALLOWED_IP_RANGE"),
        ("100.127.255.254", "DISALLOWED_IP_RANGE"),
        ("::ffff:100.64.0.1", "DISALLOWED_IP_RANGE"),
        ("64:ff9b::127.0.0.1", "LOOPBACK_ADDRESS_FORBIDDEN"),
        ("64:ff9b::169.254.169.254", "METADATA_OR_LINK_LOCAL_ADDRESS"),
        ("64:ff9b::10.0.0.1", "RFC1918_ADDRESS_FORBIDDEN"),
        ("64:ff9b::100.64.0.1", "DISALLOWED_IP_RANGE"),
        ("64:ff9b::8.8.8.8", "DISALLOWED_IP_RANGE"),
        ("64:ff9b:1::10.0.0.1", "DISALLOWED_IP_RANGE"),
        ("2001::1", "DISALLOWED_IP_RANGE"),
        ("198.18.0.1", "DISALLOWED_IP_RANGE"),
    ],
)
@pytest.mark.asyncio
async def test_cgnat_and_nat64_ssrf_bypasses_are_blocked(
    ip_str: str,
    expected_reason: str,
) -> None:
    """CGNAT (100.64.0.0/10), NAT64 (64:ff9b::/96), and Teredo bypasses are rejected."""
    with pytest.raises(RepoUrlRejectedError) as sync_exc:
        validate_remote_url("https://attacker.example.com/repo.git", resolver=lambda _h: [ip_str])
    assert sync_exc.value.reason == expected_reason

    with pytest.raises(RepoUrlRejectedError) as async_exc:
        await async_validate_remote_url(
            "https://attacker.example.com/repo.git",
            resolver=lambda _h: [ip_str],
        )
    assert async_exc.value.reason == expected_reason


@pytest.mark.asyncio
async def test_mixed_dns_record_with_cgnat_or_nat64_is_rejected() -> None:
    """Mixed public + CGNAT/NAT64 DNS responses must fail closed."""
    with pytest.raises(RepoUrlRejectedError) as exc_info:
        await async_validate_remote_url(
            "https://rebind.example.com/repo.git",
            resolver=lambda _h: ["140.82.121.3", "100.64.10.20"],
        )
    assert exc_info.value.reason == "DISALLOWED_IP_RANGE"

    with pytest.raises(RepoUrlRejectedError) as nat64_exc:
        await async_validate_remote_url(
            "https://rebind.example.com/repo.git",
            resolver=lambda _h: ["140.82.121.3", "64:ff9b::169.254.169.254"],
        )
    assert nat64_exc.value.reason == "METADATA_OR_LINK_LOCAL_ADDRESS"


@pytest.mark.asyncio
async def test_mirror_manager_never_uses_curlopt_resolve_and_pins_unkeyed_ssh(
    tmp_path: Path,
) -> None:
    """MirrorManager never emits http.curloptResolve and pins SSH even without deploy key."""
    fake_runner = FakeGitCommandRunner(
        responses=[
            GitResult(returncode=0, stdout="", stderr=""),
            GitResult(returncode=0, stdout="", stderr=""),
            GitResult(returncode=0, stdout="b" * 40 + "\n", stderr=""),
        ]
    )
    manager = MirrorManager(base_dir=tmp_path, runner=fake_runner)
    binding = _make_binding(
        remote_url="git@github.com:org/public.git",
        ssh_known_hosts="github.com ssh-ed25519 AAAAC3NzaC1lZDI1NTE5AAAAIMockKey",
    )

    await manager.clone_or_fetch(binding, resolver=lambda _h: ["140.82.121.4"])

    clone_argv, _env = fake_runner.calls[1]
    assert not any("curloptResolve" in arg for arg in clone_argv)
    ssh_flag = next((arg for arg in clone_argv if arg.startswith("core.sshCommand=")), None)
    assert ssh_flag is not None
    assert "-F /dev/null" in ssh_flag
    assert "-o HostName=127.0.0.1" in ssh_flag
    assert "-o Port=" in ssh_flag
    assert "-o HostKeyAlias=github.com" in ssh_flag
    assert "-o ProxyCommand=none" in ssh_flag
    assert "-o StrictHostKeyChecking=yes" in ssh_flag


@pytest.mark.asyncio
@pytest.mark.parametrize(
    ("request_bytes", "expected_status"),
    [
        (b"GET http://140.82.121.3/ HTTP/1.1\r\nHost: x\r\n\r\n", b"405 Method Not Allowed"),
        (b"CONNECT evil.attacker.com:443 HTTP/1.1\r\n\r\n", b"403 Forbidden"),
        (b"CONNECT github.com:8443 HTTP/1.1\r\n\r\n", b"403 Forbidden"),
        (b"BROKEN\r\n\r\n", b"400 Bad Request"),
        (b"CONNECT invalidport:abc HTTP/1.1\r\n\r\n", b"400 Bad Request"),
        (b"CONNECT github.com:0 HTTP/1.1\r\n\r\n", b"400 Bad Request"),
        (b"CONNECT [unclosed:443 HTTP/1.1\r\n\r\n", b"400 Bad Request"),
        (b"CONNECT " + b"a" * 9000 + b":443 HTTP/1.1\r\n\r\n", b"431 Request Header Fields"),
    ],
)
async def test_connect_proxy_rejects_smuggling_mismatch_and_malformed_requests(
    request_bytes: bytes,
    expected_status: bytes,
) -> None:
    """CONNECT proxy rejects non-CONNECT, host/port mismatch, and malformed/oversized heads."""
    target = _PinnedTunnelTarget(
        pinned_ip="140.82.121.3",
        target_port=443,
        allowed_git_cidrs=None,
        air_gap_mode=False,
    )
    proxy = _PinnedHttpConnectProxy(
        target,
        expected_host="github.com",
        bind_socket=False,
    )
    reader = asyncio.StreamReader()
    reader.feed_data(request_bytes)
    reader.feed_eof()
    writer = _MemoryStreamWriter()

    await proxy.handle_client(reader, writer)  # type: ignore[arg-type]
    assert expected_status in bytes(writer.buffer)
    assert writer.closed is True


@pytest.mark.asyncio
async def test_connect_proxy_and_forwarder_fail_closed_on_disallowed_or_mutated_ip() -> None:
    """Relays fail closed if pinned_ip is invalid/forbidden initially or mutated mid-flight."""
    bad_target = _PinnedTunnelTarget(
        pinned_ip="100.64.0.1",
        target_port=443,
        allowed_git_cidrs=None,
        air_gap_mode=False,
    )
    with pytest.raises(RepoUrlRejectedError) as exc_info:
        async with _PinnedHttpConnectProxy(
            bad_target,
            expected_host="github.com",
            bind_socket=False,
        ):
            pass
    assert exc_info.value.reason == "DISALLOWED_IP_RANGE"

    with pytest.raises(RepoUrlRejectedError):
        _ensure_pinned_ip_allowed("not-an-ip", allowed_git_cidrs=None, air_gap_mode=False)

    # Runtime re-check inside handle_client catches mid-flight forbidden IP mutation
    ok_target = _PinnedTunnelTarget(
        pinned_ip="140.82.121.3",
        target_port=443,
        allowed_git_cidrs=None,
        air_gap_mode=False,
    )
    proxy = _PinnedHttpConnectProxy(ok_target, expected_host="github.com", bind_socket=False)
    proxy.pinned_ip = "169.254.169.254"

    reader = asyncio.StreamReader()
    reader.feed_data(b"CONNECT github.com:443 HTTP/1.1\r\n\r\n")
    reader.feed_eof()
    writer = _MemoryStreamWriter()
    await proxy.handle_client(reader, writer)  # type: ignore[arg-type]
    assert b"403 Forbidden" in bytes(writer.buffer)

    fwd = _PinnedTcpForwarder(ok_target, bind_socket=False)
    fwd.pinned_ip = "100.64.0.1"
    fwd_writer = _MemoryStreamWriter()
    await fwd.handle_client(asyncio.StreamReader(), fwd_writer)  # type: ignore[arg-type]
    assert fwd_writer.closed is True


@pytest.mark.asyncio
async def test_connect_proxy_returns_502_when_upstream_connect_fails(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """CONNECT proxy sends 502 Bad Gateway when pinned upstream TCP connection fails."""
    target = _PinnedTunnelTarget(
        pinned_ip="140.82.121.3",
        target_port=443,
        allowed_git_cidrs=None,
        air_gap_mode=False,
    )
    proxy = _PinnedHttpConnectProxy(target, expected_host="github.com", bind_socket=False)

    async def _fail_open_connection(*_args: object, **_kwargs: object) -> object:
        raise ConnectionRefusedError

    monkeypatch.setattr(asyncio, "open_connection", _fail_open_connection)

    reader = asyncio.StreamReader()
    reader.feed_data(b"CONNECT github.com:443 HTTP/1.1\r\n\r\n")
    reader.feed_eof()
    writer = _MemoryStreamWriter()
    await proxy.handle_client(reader, writer)  # type: ignore[arg-type]
    assert b"502 Bad Gateway" in bytes(writer.buffer)


@pytest.mark.asyncio
async def test_connect_proxy_handles_eof_before_headers_complete() -> None:
    """Truncated CONNECT headers return 400 Bad Request cleanly."""
    target = _PinnedTunnelTarget(
        pinned_ip="140.82.121.3",
        target_port=443,
        allowed_git_cidrs=None,
        air_gap_mode=False,
    )
    proxy = _PinnedHttpConnectProxy(target, expected_host="github.com", bind_socket=False)
    reader = asyncio.StreamReader()
    reader.feed_data(b"CONNECT github.com:443")
    reader.feed_eof()
    writer = _MemoryStreamWriter()
    await proxy.handle_client(reader, writer)  # type: ignore[arg-type]
    assert b"400 Bad Request" in bytes(writer.buffer)


# ---------------------------------------------------------------------------
# Category 3: Mode & Environment Parity
# ---------------------------------------------------------------------------


@pytest.mark.asyncio
async def test_cgnat_cidr_override_works_in_air_gap_mode_while_other_ips_blocked() -> None:
    """Self-hosted CGNAT git mirror works when explicitly in allowed_git_cidrs."""
    res = await async_validate_remote_url(
        "https://git.internal.corp/repo.git",
        allowed_git_cidrs=["100.64.0.0/10"],
        air_gap_mode=True,
        resolver=lambda _h: ["100.64.12.34"],
    )
    assert res.pinned_ip == "100.64.12.34"

    with pytest.raises(RepoUrlRejectedError) as exc_info:
        await async_validate_remote_url(
            "https://github.com/org/repo.git",
            allowed_git_cidrs=["100.64.0.0/10"],
            air_gap_mode=True,
            resolver=lambda _h: ["140.82.121.3"],
        )
    assert exc_info.value.reason == "AIR_GAP_HOST_NOT_ALLOWED"

    with pytest.raises(RepoUrlRejectedError) as relay_exc:
        _ensure_pinned_ip_allowed(
            "140.82.121.3",
            allowed_git_cidrs=["100.64.0.0/10"],
            air_gap_mode=True,
        )
    assert relay_exc.value.reason == "AIR_GAP_HOST_NOT_ALLOWED"


@pytest.mark.asyncio
async def test_allow_file_protocol_parity_skips_network_proxy(tmp_path: Path) -> None:
    """When allow_file_protocol=True, file:// URLs run without proxy/SSH injection."""
    fake_runner = FakeGitCommandRunner(
        responses=[
            GitResult(returncode=0, stdout="", stderr=""),
            GitResult(returncode=0, stdout="c" * 40 + "\n", stderr=""),
        ]
    )
    manager = MirrorManager(
        base_dir=tmp_path,
        policy=MirrorPolicy(allow_file_protocol=True),
        runner=fake_runner,
    )
    binding = _make_binding(remote_url="file:///srv/local-mirror.git")
    await manager.clone_or_fetch(binding)

    clone_argv, _ = fake_runner.calls[0]
    assert not any("http.proxy=" in arg for arg in clone_argv)
    assert not any("core.sshCommand=" in arg for arg in clone_argv)
    assert "protocol.file.allow=always" in clone_argv


# ---------------------------------------------------------------------------
# Category 4: Resource, Concurrency & Timeout Boundaries
# ---------------------------------------------------------------------------


@pytest.mark.asyncio
async def test_async_dns_timeout_and_sync_dns_timeout_fail_bounded() -> None:
    """DNS resolution enforces bounded timeout in both async and sync validation paths."""
    assert DNS_RESOLVE_TIMEOUT_SECONDS == 2.0

    async def _hanging_async_resolver(_host: str) -> list[str]:
        await asyncio.sleep(5.0)
        return ["140.82.121.3"]  # pragma: no cover

    t0 = time.monotonic()
    with pytest.raises(RepoUrlRejectedError) as async_exc:
        await async_validate_remote_url(
            "https://slow-dns.example.com/repo.git",
            resolver=_hanging_async_resolver,
            dns_timeout=0.05,
        )
    elapsed_async = time.monotonic() - t0
    assert async_exc.value.reason == "HOST_RESOLUTION_FAILED"
    assert "timed out" in (async_exc.value.detail or "")
    assert elapsed_async < 1.0

    def _hanging_getaddrinfo(*_args: object, **_kwargs: object) -> list[object]:
        time.sleep(2.0)
        return []  # pragma: no cover

    orig_getaddrinfo = socket.getaddrinfo
    socket.getaddrinfo = _hanging_getaddrinfo  # type: ignore[assignment]
    try:
        t1 = time.monotonic()
        with pytest.raises(RepoUrlRejectedError) as sync_exc:
            validate_remote_url("https://slow-sync.example.com/repo.git", dns_timeout=0.05)
        elapsed_sync = time.monotonic() - t1
        assert sync_exc.value.reason == "HOST_RESOLUTION_FAILED"
        assert "timed out" in (sync_exc.value.detail or "")
        assert elapsed_sync < 1.0
    finally:
        socket.getaddrinfo = orig_getaddrinfo


@pytest.mark.asyncio
async def test_async_resolve_host_ips_literal_and_gaierror(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """async_resolve_host_ips fast-paths literal IPs, dedups results, and handles gaierror."""
    assert await async_resolve_host_ips("140.82.121.3") == ["140.82.121.3"]
    assert await async_resolve_host_ips("2606:50c0:8000::154") == ["2606:50c0:8000::154"]

    loop = asyncio.get_running_loop()

    async def _fake_getaddrinfo(*_args: object, **_kwargs: object) -> list[tuple[object, ...]]:
        return [
            (socket.AF_INET, socket.SOCK_STREAM, 6, "", ("140.82.121.3", 0)),
            (socket.AF_INET, socket.SOCK_STREAM, 6, "", ("140.82.121.3", 0)),
            (socket.AF_INET6, socket.SOCK_STREAM, 6, "", ("2606:50c0:8000::154", 0, 0, 0)),
        ]

    monkeypatch.setattr(loop, "getaddrinfo", _fake_getaddrinfo)
    assert await async_resolve_host_ips("github.com") == [
        "140.82.121.3",
        "2606:50c0:8000::154",
    ]

    async def _fail_getaddrinfo(*_args: object, **_kwargs: object) -> list[object]:
        raise socket.gaierror

    monkeypatch.setattr(loop, "getaddrinfo", _fail_getaddrinfo)
    assert await async_resolve_host_ips("nonexistent.invalid") == []


def test_connect_authority_and_classify_helpers_edge_cases() -> None:
    """Verify edge cases in authority parsing, IPv6 brackets, and classify_ip_address."""
    assert _parse_connect_authority("github.com:443") == ("github.com", 443)
    assert _parse_connect_authority("[2606:50c0:8000::154]:443") == ("2606:50c0:8000::154", 443)
    assert _parse_connect_authority("github.com") is None
    assert _parse_connect_authority("[2606:50c0:8000::154]") is None
    assert _parse_connect_authority("[2606:50c0:8000::154]443") is None
    assert _parse_connect_authority("[]:443") is None
    assert _parse_connect_authority("github.com:65536") is None
    assert _parse_connect_authority("github.com:0") is None

    head_ok = b"CONNECT [2606:50c0:8000::154]:443 HTTP/1.1\r\nHost: x\r\n\r\n"
    assert _validate_connect_head(head_ok, "2606:50c0:8000::154", 443) is None

    assert classify_ip_address(ipaddress.ip_address("100.64.0.1")) == "DISALLOWED_IP_RANGE"
    assert classify_ip_address(ipaddress.ip_address("140.82.121.3")) is None
