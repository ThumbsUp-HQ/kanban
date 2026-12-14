# Copyright 2026 Kanban Platform Contributors
# Apache-2.0 License. See LICENSE for details.
r"""Security regression and boundary tests for SEC-OPSIO-004 (KAN-803).

Covers:
1. Authorized Happy-Path Non-Regression (Positive): full PlaneClient.fetch_snapshot
   with valid workspace slug, project identifier, UUID project_obj.id, pinned public
   IPv4/IPv6 TLS SNI + Host preservation, and bundle loading parity.
2. Exploit / Bypass Closure (SEC-OPSIO-004 Negative Security Invariant):
   - DNS-rebinding TOCTOU prevention via single-resolution PinnedPlaneTransport.
   - Fail-closed rejection of IPv4-mapped IPv6 (::ffff:...), NAT64 (64:ff9b::/96),
     CGNAT (100.64.0.0/10), unspecified (0.0.0.0, ::), loopback, link-local/IMDS,
     multicast, reserved, metadata hostnames, embedded credentials, and mixed DNS.
   - Hostile remote project_obj.id (../admin, /../../secrets, %2e%2e) rejected
     fail-closed before any follow-up X-API-Key request is sent.
   - Hostile workspace_slug and project_identifier traversal rejected pre-network.
3. Environment & Mode Compatibility Parity: custom MockTransport injection,
   operator allow_private_cidr / allow_loopback_http modes (still blocking IMDS,
   CGNAT, NAT64, IPv4-mapped), redirect rejection (301/302/303/307/308), and
   standalone _get_endpoint pinning.
4. Resource, Concurrency & Boundary Limits: upfront Content-Length > MAX_PAGE_BYTES
   abort (0 chunks read), mid-stream abort after MAX_PAGE_BYTES + 1 without reading
   trailing chunks into RAM, exact MAX_PAGE_BYTES success, and bounded 500 error body.
"""

from __future__ import annotations

import ipaddress
import json
from typing import TYPE_CHECKING
from unittest.mock import patch

import httpx
import pytest

from kanban.importer.plane_client import (
    MAX_PAGE_BYTES,
    PinnedPlaneTransport,
    PinnedTargetPolicy,
    PlaneClient,
    PlaneClientError,
    PlaneSecurityError,
    validate_path_segment,
    validate_target_url,
)

if TYPE_CHECKING:
    from collections.abc import AsyncIterator, Callable, Sequence
    from pathlib import Path

_PUBLIC_IPV4 = "93.184.216.34"
_PUBLIC_IPV6 = "2001:4860:4860::8888"
_VALID_UUID = "550e8400-e29b-41d4-a716-446655440000"


class _ChunkedAsyncStream(httpx.AsyncByteStream):
    """Async byte stream tracking yielded chunk count for mid-stream abort assertions."""

    def __init__(self, chunks: Sequence[bytes], on_yield: Callable[[], None] | None = None) -> None:
        self._chunks = chunks
        self._on_yield = on_yield

    async def __aiter__(self) -> AsyncIterator[bytes]:
        for chunk in self._chunks:
            if self._on_yield is not None:
                self._on_yield()
            yield chunk


def _make_snapshot_handler(
    *,
    project_id: str = _VALID_UUID,
    recorded_requests: list[httpx.Request] | None = None,
    links_status: int = 200,
) -> httpx.MockTransport:
    """Create a MockTransport serving valid Plane snapshot endpoints."""
    payloads: dict[str, object] = {
        "/projects/KANBA/": {
            "id": project_id,
            "identifier": "KANBA",
            "name": "Kanban Platform",
            "description": "Core project",
        },
        "/issues/": [
            {
                "id": "iss-1",
                "sequence_id": 1,
                "name": "Harden PlaneClient SSRF",
                "project": project_id,
            }
        ],
        "/states/": [{"id": "st-1", "name": "Todo", "group": "unstarted", "project": project_id}],
        "/issue-labels/": [{"id": "lbl-1", "name": "security"}],
        "/cycles/": [{"id": "cyc-1", "name": "Cycle 1"}],
        "/modules/": [{"id": "mod-1", "name": "Importer"}],
        "/members/": [{"id": "mem-1", "email": "sec@example.com"}],
        "/links/": [{"id": "rel-1", "issue": "iss-1"}],
    }

    async def _handler(request: httpx.Request) -> httpx.Response:
        if recorded_requests is not None:
            recorded_requests.append(request)

        path = request.url.path
        if path.endswith("/links/") and links_status != 200:
            return httpx.Response(links_status, text="links redirect or missing")
        for suffix, body in payloads.items():
            if path.endswith(suffix):
                return httpx.Response(200, json=body)
        return httpx.Response(404, text=f"Unexpected path: {path}")

    return httpx.MockTransport(_handler)


# ---------------------------------------------------------------------------
# 1. Authorized Happy-Path Non-Regression (Positive)
# ---------------------------------------------------------------------------


@pytest.mark.asyncio
async def test_fetch_snapshot_happy_path_pinned_public_ipv4(tmp_path: Path) -> None:
    """Valid snapshot fetches cleanly over HTTPS with pinned IP, Host header, and TLS SNI."""
    recorded: list[httpx.Request] = []
    resolve_calls: list[str] = []

    async def _resolver(host: str) -> list[ipaddress.IPv4Address | ipaddress.IPv6Address]:
        resolve_calls.append(host)
        return [ipaddress.ip_address(_PUBLIC_IPV4)]

    transport = _make_snapshot_handler(recorded_requests=recorded)
    client = PlaneClient(transport=transport, resolver=_resolver)

    out_dir = tmp_path / "snapshot"
    res = await client.fetch_snapshot(
        base_url="https://plane.example.com",
        workspace_slug="ws-alpha",
        project_identifier="KANBA",
        out_dir=out_dir,
        api_key="plane_api_test_token",
    )

    assert res == out_dir.resolve()
    assert resolve_calls == ["plane.example.com"]
    assert len(recorded) == 8

    for req in recorded:
        assert req.url.host == _PUBLIC_IPV4
        assert req.headers["host"] == "plane.example.com"
        assert req.headers["x-api-key"] == "plane_api_test_token"
        assert req.extensions.get("sni_hostname") == "plane.example.com"

    bundle = client.load_bundle_from_dir(out_dir)
    assert len(bundle.projects) == 1
    assert bundle.projects[0].id == _VALID_UUID
    assert len(bundle.issues) == 1
    assert len(bundle.states) == 1
    assert len(bundle.labels) == 1
    assert len(bundle.cycles) == 1
    assert len(bundle.modules) == 1
    assert len(bundle.members) == 1
    assert len(bundle.relations) == 1


@pytest.mark.asyncio
async def test_fetch_snapshot_happy_path_pinned_public_ipv6_and_optional_links_404(
    tmp_path: Path,
) -> None:
    """Public IPv6 pinned IP preserves Host/port/SNI and 404 links falls back to []."""
    recorded: list[httpx.Request] = []

    async def _resolver(_host: str) -> list[ipaddress.IPv4Address | ipaddress.IPv6Address]:
        return [ipaddress.ip_address(_PUBLIC_IPV6)]

    transport = _make_snapshot_handler(recorded_requests=recorded, links_status=404)
    client = PlaneClient()

    out_dir = await client.fetch_snapshot(
        base_url="https://plane.example.com:8443",
        workspace_slug="ws-v6",
        project_identifier="KANBA",
        out_dir=tmp_path / "snap-v6",
        api_key="key-v6",
        transport=transport,
        resolver=_resolver,
    )

    assert len(recorded) == 8
    assert recorded[0].url.host == _PUBLIC_IPV6
    assert recorded[0].url.port == 8443
    assert recorded[0].headers["host"] == "plane.example.com:8443"
    assert recorded[0].extensions.get("sni_hostname") == "plane.example.com"
    assert (out_dir / "links.json").read_text(encoding="utf-8") == "[]"


def test_load_bundle_from_dict_and_error_branches(tmp_path: Path) -> None:
    """Verify load_bundle_from_dict and invalid JSON/bundle error branches."""
    client = PlaneClient()
    with pytest.raises(PlaneClientError, match="must be a JSON object dictionary"):
        client.load_bundle_from_dict(["not", "a", "dict"])

    bundle = client.load_bundle_from_dict(
        {
            "project": {"0": {"id": _VALID_UUID, "identifier": "KAN", "name": "Kanban"}},
            "issues": "invalid-not-list",
            "links": [{"id": "l-1", "issue": "i-1"}],
        }
    )
    assert len(bundle.projects) == 1
    assert bundle.issues == []
    assert len(bundle.relations) == 1

    bad_json = tmp_path / "projects.json"
    bad_json.write_text("{corrupt", encoding="utf-8")
    with pytest.raises(PlaneClientError, match="Failed to parse JSON file"):
        client.load_bundle_from_dir(tmp_path)


# ---------------------------------------------------------------------------
# 2. Exploit / Bypass Closure (SEC-OPSIO-004 Negative Security Invariant)
# ---------------------------------------------------------------------------


@pytest.mark.asyncio
async def test_dns_rebinding_toctou_prevented_by_single_pinned_resolution(tmp_path: Path) -> None:
    """DNS returning public IP then rebinding to 169.254.169.254/127.0.0.1 cannot hijack fetch."""
    dns_answers = [
        [ipaddress.ip_address(_PUBLIC_IPV4)],
        [ipaddress.ip_address("169.254.169.254")],
        [ipaddress.ip_address("127.0.0.1")],
    ]
    call_idx = 0

    async def _rebinding_resolver(
        _host: str,
    ) -> list[ipaddress.IPv4Address | ipaddress.IPv6Address]:
        nonlocal call_idx
        idx = min(call_idx, len(dns_answers) - 1)
        call_idx += 1
        return dns_answers[idx]

    recorded: list[httpx.Request] = []
    transport = _make_snapshot_handler(recorded_requests=recorded)
    client = PlaneClient(transport=transport, resolver=_rebinding_resolver)

    await client.fetch_snapshot(
        base_url="https://rebind.attacker.example",
        workspace_slug="ws",
        project_identifier="KANBA",
        out_dir=tmp_path / "rebind",
        api_key="secret-token",
    )

    assert call_idx == 1
    assert len(recorded) == 8
    assert all(req.url.host == _PUBLIC_IPV4 for req in recorded)


@pytest.mark.asyncio
@pytest.mark.parametrize(
    "blocked_ips",
    [
        ["93.184.216.34", "127.0.0.1"],
        ["93.184.216.34", "169.254.169.254"],
        ["93.184.216.34", "::ffff:127.0.0.1"],
        ["93.184.216.34", "::ffff:169.254.169.254"],
        ["64:ff9b::a9fe:a9fe"],
        ["100.64.0.1"],
        [],
    ],
)
async def test_mixed_or_empty_dns_responses_rejected_before_http(
    tmp_path: Path,
    blocked_ips: list[str],
) -> None:
    """Any non-public or empty DNS answer fails closed before any HTTP request is issued."""
    recorded: list[httpx.Request] = []
    transport = _make_snapshot_handler(recorded_requests=recorded)

    async def _resolver(_host: str) -> list[str]:
        return blocked_ips

    client = PlaneClient(transport=transport, resolver=_resolver)
    with pytest.raises(PlaneSecurityError):
        await client.fetch_snapshot(
            base_url="https://mixed-dns.example",
            workspace_slug="ws",
            project_identifier="KANBA",
            out_dir=tmp_path / "mixed",
            api_key="secret-token",
        )

    assert recorded == []


@pytest.mark.asyncio
@pytest.mark.parametrize(
    "host_literal",
    [
        "[::ffff:127.0.0.1]",
        "[::ffff:169.254.169.254]",
        "[::ffff:10.0.0.1]",
        "[::ffff:100.64.0.1]",
        "[::ffff:0.0.0.0]",
        "[64:ff9b::a9fe:a9fe]",
        "[64:ff9b::7f00:1]",
        "[64:ff9b::0a00:0001]",
        "[64:ff9b::6440:0001]",
        "100.64.0.1",
        "100.127.255.254",
        "0.0.0.0",  # noqa: S104
        "[::]",
        "127.0.0.1",
        "[::1]",
        "169.254.169.254",
        "[fe80::1]",
        "224.0.0.1",
        "[ff02::1]",
        "240.0.0.1",
        "10.0.0.1",
        "172.16.0.1",
        "192.168.1.1",
        "[fc00::1]",
        "metadata.google.internal",
        "metadata.azure.internal",
        "metadata",
    ],
)
async def test_incomplete_ip_blocklist_and_metadata_hosts_blocked_fail_closed(
    tmp_path: Path,
    host_literal: str,
) -> None:
    """Verify IPv4-mapped, NAT64, CGNAT, unspecified, link-local, multicast, reserved blocked."""
    recorded: list[httpx.Request] = []
    client = PlaneClient(transport=_make_snapshot_handler(recorded_requests=recorded))
    target_url = f"https://{host_literal}"

    with pytest.raises(PlaneSecurityError):
        validate_target_url(target_url)

    with pytest.raises(PlaneSecurityError):
        await client.fetch_snapshot(
            base_url=target_url,
            workspace_slug="ws",
            project_identifier="KANBA",
            out_dir=tmp_path / "blocked",
            api_key="secret-token",
        )
    assert recorded == []


@pytest.mark.parametrize(
    "bad_url",
    [
        "",
        "https://user:pass@plane.example.com",
        "https://plane.example.com\n/evil",
        "https://plane.example.com:99999",
        "https://plane.example.com:0",
    ],
)
def test_validate_target_url_rejects_userinfo_control_chars_and_bad_ports(bad_url: str) -> None:
    """Reject embedded credentials, control chars, empty URL, and invalid ports."""
    with pytest.raises(PlaneSecurityError):
        validate_target_url(bad_url)


@pytest.mark.asyncio
@pytest.mark.parametrize(
    "evil_project_id",
    [
        "../admin",
        "/../../secrets",
        "../../users",
        "%2e%2e%2fadmin",
        "proj\\..\\admin",
        "proj id",
        "proj\x00id",
        "proj?admin=1",
        "proj#frag",
        "",
        ".",
        "..",
        "-leading-dash",
    ],
)
async def test_hostile_remote_project_id_rejected_before_followup_requests(
    tmp_path: Path,
    evil_project_id: str,
) -> None:
    """Hostile remote project_obj.id aborts fail-closed before any follow-up X-API-Key request."""
    recorded: list[httpx.Request] = []
    transport = _make_snapshot_handler(
        project_id=evil_project_id,
        recorded_requests=recorded,
    )

    async def _resolver(_host: str) -> list[ipaddress.IPv4Address | ipaddress.IPv6Address]:
        return [ipaddress.ip_address(_PUBLIC_IPV4)]

    client = PlaneClient(transport=transport, resolver=_resolver)
    with pytest.raises(PlaneSecurityError, match=r"project_obj\.id"):
        await client.fetch_snapshot(
            base_url="https://plane.example.com",
            workspace_slug="ws-alpha",
            project_identifier="KANBA",
            out_dir=tmp_path / "evil-proj-id",
            api_key="secret-token",
        )

    assert len(recorded) == 1
    assert recorded[0].url.path == "/api/v1/workspaces/ws-alpha/projects/KANBA/"
    assert not (tmp_path / "evil-proj-id" / "project.json").exists()


@pytest.mark.asyncio
@pytest.mark.parametrize(
    "evil_segment",
    [
        "",
        ".",
        "..",
        "../admin",
        "ws/../../admin",
        "ws\\..\\admin",
        "ws%2e%2e",
        "ws%2fadmin",
        "ws space",
        "ws\nnewline",
        "ws\x00nul",
        "ws?q=1",
        "ws#frag",
        "a" * 129,
    ],
)
async def test_hostile_workspace_slug_and_project_identifier_rejected_pre_network(
    tmp_path: Path,
    evil_segment: str,
) -> None:
    """Path traversal/injection in workspace_slug or project_identifier fails before DNS/HTTP."""
    recorded: list[httpx.Request] = []
    dns_called = False

    async def _resolver(_host: str) -> list[ipaddress.IPv4Address | ipaddress.IPv6Address]:
        nonlocal dns_called
        dns_called = True
        return [ipaddress.ip_address(_PUBLIC_IPV4)]

    client = PlaneClient(
        transport=_make_snapshot_handler(recorded_requests=recorded),
        resolver=_resolver,
    )

    with pytest.raises(PlaneSecurityError):
        validate_path_segment(evil_segment, "workspace_slug")

    with pytest.raises(PlaneSecurityError):
        await client.fetch_snapshot(
            base_url="https://plane.example.com",
            workspace_slug=evil_segment,
            project_identifier="KANBA",
            out_dir=tmp_path / "bad-ws",
            api_key="secret-token",
        )

    with pytest.raises(PlaneSecurityError):
        await client.fetch_snapshot(
            base_url="https://plane.example.com",
            workspace_slug="ws-ok",
            project_identifier=evil_segment,
            out_dir=tmp_path / "bad-ident",
            api_key="secret-token",
        )

    assert not dns_called
    assert recorded == []


@pytest.mark.asyncio
async def test_pinned_plane_transport_rejects_mismatched_host_scheme_and_userinfo() -> None:
    """PinnedPlaneTransport rejects scheme/host mismatch, userinfo, and blocked pinned IPs."""
    transport = PinnedPlaneTransport(
        PinnedTargetPolicy(
            pinned_ip=ipaddress.ip_address(_PUBLIC_IPV4),
            expected_host="plane.example.com",
            expected_scheme="https",
        ),
        inner_transport=httpx.MockTransport(lambda _r: httpx.Response(200)),
    )

    with pytest.raises(PlaneSecurityError, match="Scheme mismatch"):
        await transport.handle_async_request(httpx.Request("GET", "http://plane.example.com/"))

    with pytest.raises(PlaneSecurityError, match="Host mismatch"):
        await transport.handle_async_request(httpx.Request("GET", "https://other.example.com/"))

    with pytest.raises(PlaneSecurityError, match="credentials"):
        await transport.handle_async_request(httpx.Request("GET", "https://u:p@plane.example.com/"))

    bad_ip_transport = PinnedPlaneTransport(
        PinnedTargetPolicy(
            pinned_ip=ipaddress.ip_address("169.254.169.254"),
            expected_host="plane.example.com",
            expected_scheme="https",
        ),
        inner_transport=httpx.MockTransport(lambda _r: httpx.Response(200)),
    )
    with pytest.raises(PlaneSecurityError, match="blocked private/reserved IP"):
        await bad_ip_transport.handle_async_request(
            httpx.Request("GET", "https://plane.example.com/")
        )


# ---------------------------------------------------------------------------
# 3. Environment & Mode Compatibility Parity
# ---------------------------------------------------------------------------


@pytest.mark.asyncio
async def test_operator_allow_private_cidr_allows_rfc1918_and_ula_but_blocks_imds_cgnat_nat64(
    tmp_path: Path,
) -> None:
    """allow_private_cidr=True permits RFC1918/ULA HTTPS while still blocking IMDS/CGNAT/NAT64."""
    client = PlaneClient(allow_private_cidr=True)

    # RFC1918 & IPv6 ULA over HTTPS succeed
    recorded: list[httpx.Request] = []
    out_dir = await client.fetch_snapshot(
        base_url="https://10.20.30.40",
        workspace_slug="ws-lan",
        project_identifier="KANBA",
        out_dir=tmp_path / "lan",
        api_key="lan-key",
        transport=_make_snapshot_handler(recorded_requests=recorded),
    )
    assert (out_dir / "project.json").is_file()
    assert recorded[0].url.host == "10.20.30.40"
    assert "sni_hostname" not in recorded[0].extensions

    assert validate_target_url("https://[fd00::1]/api", allow_private_cidr=True)[0] == "fd00::1"

    # Plain HTTP to RFC1918 still blocked without allow_loopback_http
    with pytest.raises(PlaneSecurityError, match="HTTP scheme forbidden"):
        validate_target_url("http://10.20.30.40/api", allow_private_cidr=True)

    # IMDS, CGNAT, NAT64, IPv4-mapped IMDS, unspecified, multicast MUST remain blocked
    for forbidden in (
        "https://169.254.169.254",
        "https://[fe80::1]",
        "https://100.64.0.1",
        "https://[::ffff:169.254.169.254]",
        "https://[64:ff9b::a9fe:a9fe]",
        "https://0.0.0.0",
        "https://[::]",
        "https://224.0.0.1",
    ):
        with pytest.raises(PlaneSecurityError):
            await client.fetch_snapshot(
                base_url=forbidden,
                workspace_slug="ws-lan",
                project_identifier="KANBA",
                out_dir=tmp_path / "denied",
                api_key="lan-key",
                transport=_make_snapshot_handler(),
            )


@pytest.mark.asyncio
async def test_operator_allow_loopback_http_parity_blocks_external_domain_to_loopback(
    tmp_path: Path,
) -> None:
    """allow_loopback_http allows localhost/127.0.0.1/::1 but blocks external -> 127.0.0.1."""
    assert validate_target_url("http://localhost:8000/api", allow_loopback_http=True)[0] == (
        "localhost"
    )
    assert validate_target_url("http://[::1]:8000/api", allow_loopback_http=True)[0] == "::1"

    async def _evil_loopback_resolver(
        _host: str,
    ) -> list[ipaddress.IPv4Address | ipaddress.IPv6Address]:
        return [ipaddress.ip_address("127.0.0.1")]

    client = PlaneClient(
        allow_loopback_http=True,
        transport=_make_snapshot_handler(),
        resolver=_evil_loopback_resolver,
    )
    with pytest.raises(PlaneSecurityError, match="loopback IP"):
        await client.fetch_snapshot(
            base_url="https://evil.example.com",
            workspace_slug="ws",
            project_identifier="KANBA",
            out_dir=tmp_path / "evil-loop",
            api_key="token",
        )


@pytest.mark.asyncio
@pytest.mark.parametrize("redirect_code", [301, 302, 303, 307, 308])
async def test_redirect_rejection_across_all_3xx_codes_and_links_endpoint(
    tmp_path: Path,
    redirect_code: int,
) -> None:
    """All 3xx redirect codes fail closed on primary and optional links endpoints."""

    async def _resolver(_host: str) -> list[ipaddress.IPv4Address | ipaddress.IPv6Address]:
        return [ipaddress.ip_address(_PUBLIC_IPV4)]

    # 1. Primary endpoint redirect
    client = PlaneClient(
        transport=httpx.MockTransport(
            lambda _r: httpx.Response(
                redirect_code, headers={"Location": "https://169.254.169.254/"}
            )
        ),
        resolver=_resolver,
    )
    with pytest.raises(PlaneSecurityError, match="Redirect rejected"):
        await client.fetch_snapshot(
            base_url="https://plane.example.com",
            workspace_slug="ws",
            project_identifier="KANBA",
            out_dir=tmp_path / f"redir-{redirect_code}",
            api_key="token",
        )

    # 2. Optional links endpoint redirect must NOT be swallowed as PlaneClientError
    links_redir_client = PlaneClient(
        transport=_make_snapshot_handler(links_status=redirect_code),
        resolver=_resolver,
    )
    with pytest.raises(PlaneSecurityError, match="Redirect rejected"):
        await links_redir_client.fetch_snapshot(
            base_url="https://plane.example.com",
            workspace_slug="ws",
            project_identifier="KANBA",
            out_dir=tmp_path / f"links-redir-{redirect_code}",
            api_key="token",
        )


@pytest.mark.asyncio
async def test_standalone_get_endpoint_pins_raw_async_client() -> None:
    """Calling _get_endpoint directly with an unpinned AsyncClient resolves and pins IP."""
    seen: list[httpx.Request] = []

    async def _handler(req: httpx.Request) -> httpx.Response:
        seen.append(req)
        return httpx.Response(200, json={"ok": True})

    async def _resolver(_host: str) -> list[ipaddress.IPv4Address | ipaddress.IPv6Address]:
        return [ipaddress.ip_address(_PUBLIC_IPV4)]

    client = PlaneClient(resolver=_resolver)
    async with httpx.AsyncClient(transport=httpx.MockTransport(_handler)) as raw_client:
        data = await client._get_endpoint(  # noqa: SLF001
            raw_client,
            "https://plane.example.com",
            "/api/v1/health/",
        )

    assert json.loads(data) == {"ok": True}
    assert len(seen) == 1
    assert seen[0].url.host == _PUBLIC_IPV4
    assert seen[0].headers["host"] == "plane.example.com"
    assert seen[0].extensions.get("sni_hostname") == "plane.example.com"

    async with httpx.AsyncClient(transport=httpx.MockTransport(_handler)) as raw_client:
        with pytest.raises(PlaneSecurityError, match="Invalid relative endpoint path"):
            await client._get_endpoint(  # noqa: SLF001
                raw_client,
                "https://plane.example.com",
                "relative-no-slash",
            )


# ---------------------------------------------------------------------------
# 4. Resource, Concurrency & Boundary Limits
# ---------------------------------------------------------------------------


@pytest.mark.asyncio
async def test_streaming_aborts_mid_stream_at_max_page_bytes_plus_one(tmp_path: Path) -> None:
    """Streaming response exceeding MAX_PAGE_BYTES aborts immediately without draining stream."""
    chunks_yielded = 0
    one_mib = 1024 * 1024
    # 30 chunks * 1 MiB = 30 MiB > 25 MiB MAX_PAGE_BYTES
    chunks = [b"A" * one_mib for _ in range(30)]

    def _on_yield() -> None:
        nonlocal chunks_yielded
        chunks_yielded += 1

    def _handler(_req: httpx.Request) -> httpx.Response:
        return httpx.Response(200, stream=_ChunkedAsyncStream(chunks, on_yield=_on_yield))

    async def _resolver(_host: str) -> list[ipaddress.IPv4Address | ipaddress.IPv6Address]:
        return [ipaddress.ip_address(_PUBLIC_IPV4)]

    client = PlaneClient(transport=httpx.MockTransport(_handler), resolver=_resolver)
    with pytest.raises(PlaneClientError, match="exceeded 25 MiB limit"):
        await client.fetch_snapshot(
            base_url="https://plane.example.com",
            workspace_slug="ws",
            project_identifier="KANBA",
            out_dir=tmp_path / "stream-abort",
            api_key="token",
        )

    # Chunk 26 pushes accumulated bytes from 25 MiB to 26 MiB; remaining 4 chunks are never read
    assert chunks_yielded == 26


@pytest.mark.asyncio
async def test_streaming_aborts_upfront_on_oversized_content_length(tmp_path: Path) -> None:
    """Content-Length > MAX_PAGE_BYTES rejects before reading any stream chunks."""
    chunks_yielded = 0

    def _on_yield() -> None:
        nonlocal chunks_yielded
        chunks_yielded += 1

    def _handler(_req: httpx.Request) -> httpx.Response:
        return httpx.Response(
            200,
            headers={"Content-Length": str(MAX_PAGE_BYTES + 1)},
            stream=_ChunkedAsyncStream([b"should-not-read"], on_yield=_on_yield),
        )

    async def _resolver(_host: str) -> list[ipaddress.IPv4Address | ipaddress.IPv6Address]:
        return [ipaddress.ip_address(_PUBLIC_IPV4)]

    client = PlaneClient(transport=httpx.MockTransport(_handler), resolver=_resolver)
    with pytest.raises(PlaneClientError, match="exceeded 25 MiB limit"):
        await client.fetch_snapshot(
            base_url="https://plane.example.com",
            workspace_slug="ws",
            project_identifier="KANBA",
            out_dir=tmp_path / "cl-abort",
            api_key="token",
        )

    assert chunks_yielded == 0


@pytest.mark.asyncio
@pytest.mark.parametrize("bad_cl", ["not-an-int", "-5"])
async def test_invalid_content_length_headers_rejected(tmp_path: Path, bad_cl: str) -> None:
    """Non-numeric or negative Content-Length headers fail closed."""

    def _handler(_req: httpx.Request) -> httpx.Response:
        return httpx.Response(
            200,
            headers={"Content-Length": bad_cl},
            stream=_ChunkedAsyncStream([b"{}"]),
        )

    async def _resolver(_host: str) -> list[ipaddress.IPv4Address | ipaddress.IPv6Address]:
        return [ipaddress.ip_address(_PUBLIC_IPV4)]

    client = PlaneClient(transport=httpx.MockTransport(_handler), resolver=_resolver)
    with pytest.raises(PlaneClientError, match="Content-Length"):
        await client.fetch_snapshot(
            base_url="https://plane.example.com",
            workspace_slug="ws",
            project_identifier="KANBA",
            out_dir=tmp_path / "bad-cl",
            api_key="token",
        )


@pytest.mark.asyncio
async def test_exact_max_page_bytes_succeeds() -> None:
    """Streaming payload of exactly MAX_PAGE_BYTES (25 MiB) succeeds cleanly."""
    payload_prefix = b'{"id":"550e8400-e29b-41d4-a716-446655440000","identifier":"KANBA","name":"'
    payload_suffix = b'"}'
    pad_len = MAX_PAGE_BYTES - len(payload_prefix) - len(payload_suffix)
    chunks = [
        payload_prefix,
        b"X" * (pad_len // 2),
        b"Y" * (pad_len - (pad_len // 2)),
        payload_suffix,
    ]

    def _handler(_req: httpx.Request) -> httpx.Response:
        return httpx.Response(
            200,
            headers={"Content-Length": str(MAX_PAGE_BYTES)},
            stream=_ChunkedAsyncStream(chunks),
        )

    async def _resolver(_host: str) -> list[ipaddress.IPv4Address | ipaddress.IPv6Address]:
        return [ipaddress.ip_address(_PUBLIC_IPV4)]

    client = PlaneClient(transport=httpx.MockTransport(_handler), resolver=_resolver)
    async with httpx.AsyncClient(transport=httpx.MockTransport(_handler)) as raw_client:
        result = await client._get_endpoint(  # noqa: SLF001
            raw_client,
            "https://plane.example.com",
            "/api/v1/workspaces/ws/projects/KANBA/",
        )

    assert len(result) == MAX_PAGE_BYTES
    parsed = json.loads(result)
    assert parsed["identifier"] == "KANBA"


@pytest.mark.asyncio
async def test_missing_api_key_and_bounded_500_error_snippet(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Missing API key fails before network; HTTP 500 reads only bounded error snippet."""
    monkeypatch.delenv("PLANE_API_KEY", raising=False)
    client = PlaneClient()
    with pytest.raises(PlaneClientError, match="PLANE_API_KEY"):
        await client.fetch_snapshot(
            base_url="https://plane.example.com",
            workspace_slug="ws",
            project_identifier="KANBA",
            out_dir=tmp_path / "no-key",
        )

    chunks_yielded = 0

    def _on_yield() -> None:
        nonlocal chunks_yielded
        chunks_yielded += 1

    huge_err_chunks = [b"E" * 70_000, b"F" * 70_000, b"G" * 70_000]

    async def _resolver(_host: str) -> list[ipaddress.IPv4Address | ipaddress.IPv6Address]:
        return [ipaddress.ip_address(_PUBLIC_IPV4)]

    err_client = PlaneClient(
        transport=httpx.MockTransport(
            lambda _r: httpx.Response(
                500, stream=_ChunkedAsyncStream(huge_err_chunks, on_yield=_on_yield)
            )
        ),
        resolver=_resolver,
    )
    with pytest.raises(PlaneClientError, match="failed with status 500"):
        await err_client.fetch_snapshot(
            base_url="https://plane.example.com",
            workspace_slug="ws",
            project_identifier="KANBA",
            out_dir=tmp_path / "err-500",
            api_key="token",
        )
    assert chunks_yielded == 1


def test_retry_after_invalid_and_nan_values_bounded() -> None:
    """Invalid, negative, missing, and NaN Retry-After headers fall back to bounded backoff."""
    assert PlaneClient._compute_retry_delay(None, 0) == 1.0  # noqa: SLF001
    assert PlaneClient._compute_retry_delay("nan", 0) == 1.0  # noqa: SLF001
    assert PlaneClient._compute_retry_delay("-5", 1) == 2.0  # noqa: SLF001
    assert PlaneClient._compute_retry_delay("invalid", 2) == 4.0  # noqa: SLF001
    assert PlaneClient._compute_retry_delay("9999", 0) == 10.0  # noqa: SLF001
    assert PlaneClient._compute_retry_delay("0.01", 0) == 0.01  # noqa: SLF001


@pytest.mark.asyncio
async def test_additional_edge_cases_base_url_query_invalid_json_and_oversized_attachment(
    tmp_path: Path,
) -> None:
    """Cover query/fragment rejection in base_url, invalid JSON project payload, and attachments."""
    client = PlaneClient(
        transport=httpx.MockTransport(lambda _r: httpx.Response(200, content=b"{not-json")),
        resolver=lambda _h: [ipaddress.ip_address(_PUBLIC_IPV4)],
    )

    with pytest.raises(PlaneSecurityError, match="query and fragment are forbidden"):
        await client.fetch_snapshot(
            base_url="https://plane.example.com?foo=bar",
            workspace_slug="ws",
            project_identifier="KANBA",
            out_dir=tmp_path / "bad-q",
            api_key="token",
        )

    with pytest.raises(PlaneClientError, match="Invalid project payload"):
        await client.fetch_snapshot(
            base_url="https://plane.example.com",
            workspace_slug="ws",
            project_identifier="KANBA",
            out_dir=tmp_path / "bad-json",
            api_key="token",
        )

    # Empty getaddrinfo and invalid IP coercion in validate_target_url
    with (
        patch("socket.getaddrinfo", return_value=[]),
        pytest.raises(PlaneSecurityError, match="zero records"),
    ):
        validate_target_url("https://empty.example.com/api")

    with (
        patch(
            "socket.getaddrinfo",
            return_value=[(2, 1, 6, "", ("not-an-ip", 443))],
        ),
        pytest.raises(PlaneSecurityError, match="Invalid IP record"),
    ):
        validate_target_url("https://bad-rec.example.com/api")

    # Sync/object resolver in override mode + invalid/empty resolver
    class _ObjResolver:
        async def resolve(self, _host: str) -> list[str]:
            return ["10.0.0.5"]

    priv_client = PlaneClient(
        allow_private_cidr=True,
        transport=_make_snapshot_handler(),
        resolver=_ObjResolver(),
    )
    out_obj = await priv_client.fetch_snapshot(
        base_url="https://plane.internal",
        workspace_slug="ws",
        project_identifier="KANBA",
        out_dir=tmp_path / "obj-res",
        api_key="token",
    )
    assert (out_obj / "project.json").is_file()

    with pytest.raises(PlaneSecurityError, match="Invalid DNS resolver"):
        await PlaneClient(allow_private_cidr=True, resolver="bad").fetch_snapshot(
            base_url="https://plane.internal",
            workspace_slug="ws",
            project_identifier="KANBA",
            out_dir=tmp_path / "bad-res",
            api_key="token",
        )

    with pytest.raises(PlaneSecurityError, match="zero records"):
        await PlaneClient(allow_private_cidr=True, resolver=lambda _h: []).fetch_snapshot(
            base_url="https://plane.internal",
            workspace_slug="ws",
            project_identifier="KANBA",
            out_dir=tmp_path / "empty-res",
            api_key="token",
        )

    # Oversized attachment in local bundle directory
    att_bundle = tmp_path / "att_bundle"
    (att_bundle / "attachments").mkdir(parents=True)
    (att_bundle / "attachments" / "huge.bin").write_bytes(b"A" * (MAX_PAGE_BYTES + 1))
    with pytest.raises(PlaneClientError, match="exceeds maximum allowable size"):
        client.load_bundle_from_dir(att_bundle)
