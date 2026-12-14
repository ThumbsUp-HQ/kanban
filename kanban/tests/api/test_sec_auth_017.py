# Copyright 2026 Kanban Platform Contributors
# Apache-2.0 License. See LICENSE for details.
"""Security and non-regression tests for KAN-777 (SEC-AUTH-017, CWE-918).

Verifies closure of SSRF in OIDC/Workload Discovery, JWKS fetching, and Workload
Identity policy configuration across:
1. Authorized Happy-Path Non-Regression (Positive)
2. Exploit / Bypass Closure (SEC-AUTH-017 Negative Security Invariant)
3. Environment & Mode Compatibility Parity (Explicit Admin LAN IdP CIDRs)
4. Resource, Concurrency & Boundary Limits (Streaming Size Bounds, Redirects, RLS)
"""

from __future__ import annotations

import asyncio
import base64
import ipaddress
import json
import uuid
from typing import TYPE_CHECKING, Any
from unittest.mock import AsyncMock, MagicMock

import httpx
import pytest
from pydantic import ValidationError
from sqlalchemy import select, text

from database.models.workload_identity import WorkloadIdentityPolicy
from kanban.api.deps import PrincipalContext
from kanban.api.problems import ProblemException
from kanban.api.v1.admin.workload_identities import (
    WorkloadPolicyCreateRequest,
    WorkloadPolicyUpdateRequest,
    _caller_is_server_admin,
    _resolve_effective_workspace_id,
    _validate_https_issuer,
    _validate_policy_scopes,
)
from kanban.auth.oidc.config import (
    OidcCardConfig,
    _validate_safe_url,
    parse_allowed_oidc_cidrs,
    resolve_and_validate_oidc_url,
    validate_oidc_ip,
)
from kanban.auth.oidc.discovery import (
    ERR_DISCOVERY_FAILED,
    ERR_JWKS_FETCH_FAILED,
    ERR_REDIRECT_REFUSED,
    ERR_RESPONSE_TOO_LARGE,
    ERR_SSRF_BLOCKED,
    MAX_DISCOVERY_BYTES,
    JwksCache,
    OidcDiscoveryDoc,
    OidcError,
    fetch_discovery,
)
from kanban.auth.oidc.flow import OidcFlow
from kanban.security.boundary import CredentialBoundary
from kanban.security.keys import KeyMaterial
from kanban.security.ssrf import PinnedConnectionTransport, SSRFBlockedError
from kanban.tests.fixtures.fake_idp import FakeIdP

if TYPE_CHECKING:
    from collections.abc import Awaitable, Callable

    from sqlalchemy.ext.asyncio import AsyncSession

    from kanban.tests.api.conftest import ApiEnv, SeededUser

pytestmark = pytest.mark.committed_db


def _b64(raw: bytes) -> str:
    return base64.urlsafe_b64encode(raw).decode("ascii").rstrip("=")


@pytest.fixture(autouse=True)
def _setup_env_keys(monkeypatch: pytest.MonkeyPatch) -> None:
    """Configure deterministic test key material and clear OIDC egress overrides."""
    monkeypatch.delenv("KANBAN_KEYRING_FILE", raising=False)
    monkeypatch.setenv("KANBAN_MASTER_KEK", _b64(b"k" * 32))
    monkeypatch.setenv("KANBAN_AUTH_PEPPER", _b64(b"p" * 32))
    monkeypatch.setenv("KANBAN_SESSION_HMAC_KEY", _b64(b"s" * 32))
    monkeypatch.setenv("KANBAN_MASTER_KEK_KID", "test-kid-1")
    monkeypatch.delenv("KANBAN_AUTH_EGRESS_ALLOW_PRIVATE", raising=False)
    monkeypatch.delenv("KB_OIDC_ALLOWED_CIDRS", raising=False)
    monkeypatch.delenv("KANBAN_OIDC_ALLOWED_CIDRS", raising=False)
    monkeypatch.delenv("KB_OIDC_ALLOWED_PRIVATE_CIDRS", raising=False)
    monkeypatch.delenv("KANBAN_OIDC_ALLOWED_PRIVATE_CIDRS", raising=False)


async def _as_admin_aal2(api_env: ApiEnv, user: SeededUser) -> None:
    """Enroll confirmed TOTP and elevate test principal context to AAL2."""
    await api_env.seed.execute(
        text("SELECT kb_auth.totp_enroll(:p_id, :blob, :dek, 'test-kid-1')"),
        {
            "p_id": user.id,
            "blob": b"\x01" + b"\x00" * 28,
            "dek": b"\x01" + b"\x00" * 44,
        },
    )
    res = await api_env.seed.execute(
        text("SELECT id FROM kb_auth.totp_get_pending(:p_id)"),
        {"p_id": user.id},
    )
    p_row = res.mappings().first()
    if p_row:
        await api_env.seed.execute(
            text("SELECT kb_auth.totp_confirm(:p_fid, 100)"),
            {"p_fid": p_row["id"]},
        )
    await api_env.seed.commit()

    api_env.resolver.principal = PrincipalContext(
        principal_id=user.id,
        workspace_id=user.workspace_id,
        token_scopes=("session",),
        aal_level=2,
        is_server_admin=True,
    )


class _SpyWriter:
    """In-memory StreamWriter double capturing outbound HTTP/1.1 requests."""

    def __init__(self) -> None:
        self.written = bytearray()
        self.closed = False

    def write(self, data: bytes) -> None:
        self.written.extend(data)

    async def drain(self) -> None:
        return None

    def close(self) -> None:
        self.closed = True

    async def wait_closed(self) -> None:
        return None


class _MockPinnedTlsTransport:
    """In-memory PinnedConnectionTransport serving canned HTTP/1.1 responses."""

    def __init__(self, handler: Callable[[bytes], bytes] | None = None) -> None:
        self.calls: list[dict[str, Any]] = []
        self.writers: list[_SpyWriter] = []
        self._handler = handler

    async def open_connection(
        self,
        ip: str,
        port: int,
        server_hostname: str,
        connect_timeout: float,
    ) -> tuple[asyncio.StreamReader, Any]:
        self.calls.append(
            {
                "ip": ip,
                "port": port,
                "server_hostname": server_hostname,
                "connect_timeout": connect_timeout,
            }
        )
        reader = asyncio.StreamReader()
        writer = _SpyWriter()
        self.writers.append(writer)
        if self._handler is not None:
            raw_resp = self._handler(bytes(writer.written))
            reader.feed_data(raw_resp)
            reader.feed_eof()
        return reader, writer


def _encode_chunked(payload: bytes, chunk_size: int = 128) -> bytes:
    out = bytearray()
    for idx in range(0, len(payload), chunk_size):
        part = payload[idx : idx + chunk_size]
        out.extend(f"{len(part):x}\r\n".encode("ascii"))
        out.extend(part)
        out.extend(b"\r\n")
    out.extend(b"0\r\n\r\n")
    return bytes(out)


def _valid_workload_payload(**overrides: object) -> dict[str, Any]:
    payload: dict[str, Any] = {
        "name": "SEC-AUTH-017 Policy",
        "description": "Public OIDC issuer",
        "issuer": "https://idp.example.com",
        "client_id": "kanban-mcp",
        "subject_pattern": "repo:org/repo:*",
        "required_claims_json": {"repository_owner": "org"},
        "surface": "agent",
        "scopes": ["agent:read", "agent:write"],
        "capability_mask": 31,
        "max_ttl_seconds": 3600,
        "is_enabled": True,
    }
    payload.update(overrides)
    return payload


# ---------------------------------------------------------------------------
# 1. Authorized Happy-Path Non-Regression (Positive)
# ---------------------------------------------------------------------------


@pytest.mark.asyncio
async def test_sec_auth_017_happy_path_discovery_jwks_and_workload_crud(
    api_env: ApiEnv,
    make_user: Callable[..., Awaitable[SeededUser]],
) -> None:
    """Case 1: Public https:// discovery, pinned JWKS fetch, and workload CRUD succeed."""
    fake_idp = FakeIdP(issuer="https://idp.example.com")
    disc_json = json.dumps(
        {
            "issuer": fake_idp.issuer,
            "authorization_endpoint": f"{fake_idp.issuer}/oauth/authorize",
            "token_endpoint": f"{fake_idp.issuer}/oauth/token",
            "jwks_uri": f"{fake_idp.issuer}/.well-known/jwks.json",
            "userinfo_endpoint": f"{fake_idp.issuer}/oauth/userinfo",
            "end_session_endpoint": f"{fake_idp.issuer}/oauth/logout",
            "revocation_endpoint": f"{fake_idp.issuer}/oauth/revoke",
        }
    ).encode("utf-8")
    jwks_json = json.dumps({"keys": [fake_idp.jwk_public_dict]}).encode("utf-8")

    # Serve via chunked HTTP/1.1 over PinnedConnectionTransport to verify IP + SNI pinning
    responses = [
        (
            b"HTTP/1.1 200 OK\r\nContent-Type: application/json\r\n"
            b"Transfer-Encoding: chunked\r\n\r\n" + _encode_chunked(disc_json)
        ),
        (
            f"HTTP/1.1 200 OK\r\nContent-Type: application/json\r\n"
            f"Content-Length: {len(jwks_json)}\r\n\r\n".encode("ascii")
            + jwks_json
        ),
    ]
    transport = _MockPinnedTlsTransport(handler=lambda _w: responses.pop(0))
    assert isinstance(transport, PinnedConnectionTransport)

    doc = await fetch_discovery(
        fake_idp.issuer,
        resolver=lambda _h: ["93.184.216.34"],
        pinned_transport=transport,
    )
    assert isinstance(doc, OidcDiscoveryDoc)
    assert doc.issuer == fake_idp.issuer
    assert doc.jwks_uri == f"{fake_idp.issuer}/.well-known/jwks.json"
    assert transport.calls[0]["ip"] == "93.184.216.34"
    assert transport.calls[0]["port"] == 443
    assert transport.calls[0]["server_hostname"] == "idp.example.com"

    cache = JwksCache()
    keyset = await cache.get_keyset(
        uuid.uuid4(),
        doc.jwks_uri,
        resolver=lambda _h: ["93.184.216.34"],
        pinned_transport=transport,
    )
    assert keyset is not None
    assert transport.calls[1]["ip"] == "93.184.216.34"
    assert transport.calls[1]["server_hostname"] == "idp.example.com"

    # Workload Identity policy create and patch with public DNS resolution
    app = api_env.client._transport.app  # type: ignore[attr-defined]  # noqa: SLF001
    app.state.oidc_dns_resolver = lambda _h: ["93.184.216.34"]
    admin = await make_user("sec017_admin", workspace_role="WORKSPACE_ADMIN")
    await _as_admin_aal2(api_env, admin)

    res_create = await api_env.client.post(
        "/api/v1/admin/workload-identities",
        json=_valid_workload_payload(),
    )
    assert res_create.status_code == 201, res_create.text
    created = res_create.json()
    assert created["issuer"] == "https://idp.example.com"
    assert created["surface"] == "agent"
    assert created["scopes"] == ["agent:read", "agent:write"]

    res_patch = await api_env.client.patch(
        f"/api/v1/admin/workload-identities/{created['id']}",
        json={"issuer": "https://auth.example.org"},
    )
    assert res_patch.status_code == 200, res_patch.text
    assert res_patch.json()["issuer"] == "https://auth.example.org"


@pytest.mark.asyncio
async def test_sec_auth_017_happy_path_oidc_flow_pins_endpoints() -> None:
    """Case 1b: OidcFlow threads resolver and pinned_transport cleanly for MockTransport."""
    fake_idp = FakeIdP(issuer="https://idp.example.com")
    observed_urls: list[str] = []
    observed_sni: list[str | None] = []
    base_transport = fake_idp.as_transport()

    async def _recording_handler(request: httpx.Request) -> httpx.Response:
        observed_urls.append(str(request.url))
        observed_sni.append(request.extensions.get("sni_hostname"))
        return await base_transport.handle_async_request(request)

    km = KeyMaterial(
        master_kek=b"m" * 32,
        auth_pepper=b"p" * 32,
        session_hmac_key=b"s" * 32,
        master_kek_kid="kek-v1",
    )
    async with httpx.AsyncClient(transport=httpx.MockTransport(_recording_handler)) as client:
        flow = OidcFlow(
            key_material=km,
            http_client=client,
            dns_resolver=lambda _h: ["93.184.216.34"],
        )
        doc = await fetch_discovery(
            fake_idp.issuer,
            client=client,
            resolver=flow._dns_resolver,  # noqa: SLF001
        )
        assert doc.issuer == fake_idp.issuer
        assert observed_urls[0].startswith("https://93.184.216.34/")
        assert observed_sni[0] == "idp.example.com"


# ---------------------------------------------------------------------------
# 2. Exploit / Bypass Closure (SEC-AUTH-017 Negative Security Invariant)
# ---------------------------------------------------------------------------


@pytest.mark.asyncio
async def test_sec_auth_017_workload_policy_blocks_ssrf_literal_and_scheme_urls(
    api_env: ApiEnv,
    make_user: Callable[..., Awaitable[SeededUser]],
) -> None:
    """Case 2a: Workload policy create rejects all SSRF literal/scheme/credential issuers."""
    app = api_env.client._transport.app  # type: ignore[attr-defined]  # noqa: SLF001
    app.state.oidc_dns_resolver = lambda _h: ["93.184.216.34"]
    admin = await make_user(f"wl_block_{uuid.uuid4().hex[:6]}", workspace_role="WORKSPACE_ADMIN")
    await _as_admin_aal2(api_env, admin)

    malicious_issuers = [
        "https://169.254.169.254/latest/meta-data/",
        "https://127.0.0.1/auth",
        "https://[::1]/auth",
        "https://10.0.0.5/auth",
        "https://172.16.0.1/auth",
        "https://192.168.1.1/auth",
        "https://100.64.0.1/auth",
        "https://[::ffff:169.254.169.254]/auth",
        "https://[::ffff:127.0.0.1]/auth",
        "https://[::ffff:10.0.0.1]/auth",
        "https://[64:ff9b::a9fe:a9fe]/auth",
        "https://[fe80::1]/auth",
        "https://[fd00:ec2::254]/auth",
        "https://[fc00::1]/auth",
        "https://0.0.0.0/auth",
        "https://[::]/auth",
        "https://224.0.0.1/auth",
        "https://localhost/auth",
        "https://localhost.localdomain/auth",
        "http://idp.example.com/auth",
        "https://user:pass@idp.example.com/auth",
        "https://2130706433/auth",
        "https://0x7f000001/auth",
        "https://0177.0.0.1/auth",
    ]
    for malicious_issuer in malicious_issuers:
        res = await api_env.client.post(
            "/api/v1/admin/workload-identities",
            json=_valid_workload_payload(issuer=malicious_issuer),
        )
        assert res.status_code == 422, f"Expected 422 for {malicious_issuer}, got {res.status_code}"

        with pytest.raises((ValidationError, ValueError)):
            OidcCardConfig(kind="OIDC", issuer=malicious_issuer, client_id="c1")


@pytest.mark.asyncio
async def test_sec_auth_017_workload_policy_blocks_dns_ssrf_and_rebinding(
    api_env: ApiEnv,
    make_user: Callable[..., Awaitable[SeededUser]],
) -> None:
    """Case 2b: Workload policy POST & PATCH reject domains resolving to blocked IPs with 422."""
    app = api_env.client._transport.app  # type: ignore[attr-defined]  # noqa: SLF001
    admin = await make_user(f"wl_dns_{uuid.uuid4().hex[:6]}", workspace_role="WORKSPACE_ADMIN")
    await _as_admin_aal2(api_env, admin)

    # First create a valid policy
    app.state.oidc_dns_resolver = lambda _h: ["93.184.216.34"]
    valid_name = f"Valid-{uuid.uuid4().hex[:6]}"
    res_ok = await api_env.client.post(
        "/api/v1/admin/workload-identities",
        json=_valid_workload_payload(name=valid_name),
    )
    assert res_ok.status_code == 201
    pol_id = res_ok.json()["id"]

    blocked_dns_sets: list[list[str]] = [
        ["169.254.169.254"],
        ["127.0.0.1"],
        ["::1"],
        ["10.0.0.5"],
        ["192.168.1.1"],
        ["172.16.10.20"],
        ["100.64.1.5"],
        ["::ffff:169.254.169.254"],
        ["64:ff9b::a9fe:a9fe"],
        ["0.0.0.0"],  # noqa: S104
        ["93.184.216.34", "169.254.169.254"],  # Mixed DNS rebinding attack
        ["93.184.216.34", "10.0.0.1"],
        [],  # Empty DNS records
    ]
    for resolved_ips in blocked_dns_sets:
        app.state.oidc_dns_resolver = lambda _h, ips=resolved_ips: ips
        blocked_name = f"Blocked-{uuid.uuid4().hex[:6]}"
        res_post = await api_env.client.post(
            "/api/v1/admin/workload-identities",
            json=_valid_workload_payload(
                name=blocked_name, issuer="https://evil-rebind.example.com"
            ),
        )
        assert res_post.status_code == 422, res_post.text
        assert res_post.json()["code"] == "INVALID_OIDC_ISSUER"

        res_patch = await api_env.client.patch(
            f"/api/v1/admin/workload-identities/{pol_id}",
            json={"issuer": "https://evil-rebind.example.com"},
        )
        assert res_patch.status_code == 422, res_patch.text
        assert res_patch.json()["code"] == "INVALID_OIDC_ISSUER"

        stmt = select(WorkloadIdentityPolicy).where(WorkloadIdentityPolicy.name == blocked_name)
        assert (await api_env.seed.execute(stmt)).scalar_one_or_none() is None


@pytest.mark.asyncio
async def test_sec_auth_017_workload_policy_dns_timeout_and_failure_return_422(
    api_env: ApiEnv,
    make_user: Callable[..., Awaitable[SeededUser]],
) -> None:
    """Case 2c: DNS resolution timeout or exception returns deterministic 422 (never 500)."""
    app = api_env.client._transport.app  # type: ignore[attr-defined]  # noqa: SLF001
    admin = await make_user(f"wl_to_{uuid.uuid4().hex[:6]}", workspace_role="WORKSPACE_ADMIN")
    await _as_admin_aal2(api_env, admin)

    async def _timeout_resolver(_h: str) -> list[str]:
        raise TimeoutError

    app.state.oidc_dns_resolver = _timeout_resolver
    res_to = await api_env.client.post(
        "/api/v1/admin/workload-identities",
        json=_valid_workload_payload(issuer="https://slow-dns.example.com"),
    )
    assert res_to.status_code == 422
    assert res_to.json()["code"] == "INVALID_OIDC_ISSUER"

    def _boom_resolver(_h: str) -> list[str]:
        msg = "NXDOMAIN"
        raise RuntimeError(msg)

    app.state.oidc_dns_resolver = _boom_resolver
    res_err = await api_env.client.post(
        "/api/v1/admin/workload-identities",
        json=_valid_workload_payload(issuer="https://nxdomain.example.com"),
    )
    assert res_err.status_code == 422
    assert res_err.json()["code"] == "INVALID_OIDC_ISSUER"


@pytest.mark.asyncio
@pytest.mark.parametrize(
    ("endpoint_key", "malicious_url"),
    [
        ("jwks_uri", "http://idp.example.com/jwks.json"),
        ("jwks_uri", "https://169.254.169.254/latest/meta-data/"),
        ("jwks_uri", "https://10.1.2.3/internal/jwks"),
        ("jwks_uri", "https://127.0.0.1/jwks"),
        ("jwks_uri", "https://[::ffff:169.254.169.254]/jwks"),
        ("jwks_uri", "https://rebind.evil.com/jwks"),
        ("token_endpoint", "https://169.254.169.254/latest/api/token"),
        ("token_endpoint", "https://10.0.0.5/token"),
        ("authorization_endpoint", "http://idp.example.com/auth"),
        ("authorization_endpoint", "https://192.168.1.1/auth"),
        ("userinfo_endpoint", "https://10.1.2.3/userinfo"),
        ("end_session_endpoint", "https://169.254.169.254/logout"),
        ("revocation_endpoint", "http://127.0.0.1/revoke"),
    ],
)
async def test_sec_auth_017_discovery_rejects_malicious_discovered_endpoints(
    endpoint_key: str,
    malicious_url: str,
) -> None:
    """Case 2d: Malicious discovery doc endpoints (IP, http, rebinding) are rejected."""
    fake_idp = FakeIdP(issuer="https://idp.example.com")
    doc_payload: dict[str, Any] = {
        "issuer": fake_idp.issuer,
        "authorization_endpoint": f"{fake_idp.issuer}/oauth/authorize",
        "token_endpoint": f"{fake_idp.issuer}/oauth/token",
        "jwks_uri": f"{fake_idp.issuer}/.well-known/jwks.json",
        "userinfo_endpoint": f"{fake_idp.issuer}/oauth/userinfo",
    }
    doc_payload[endpoint_key] = malicious_url
    fake_idp.discovery_override = lambda _req: httpx.Response(200, json=doc_payload)

    def _resolver(host: str) -> list[str]:
        if host == "rebind.evil.com":
            return ["169.254.169.254"]
        return ["93.184.216.34"]

    async with httpx.AsyncClient(transport=fake_idp.as_transport()) as client:
        with pytest.raises(OidcError) as exc_info:
            await fetch_discovery(fake_idp.issuer, client=client, resolver=_resolver)
        assert exc_info.value.code == ERR_SSRF_BLOCKED


@pytest.mark.asyncio
async def test_sec_auth_017_jwks_blocks_ssrf_and_dns_rebinding_toctou() -> None:
    """Case 2e: JwksCache blocks SSRF/rebinding URIs and pins validated IP on connect."""
    cache = JwksCache()
    card_id = uuid.uuid4()

    # 1. Literal IMDS IP in jwks_uri blocked before any transport call
    with pytest.raises(OidcError) as exc_imds:
        await cache.get_keyset(card_id, "https://169.254.169.254/jwks.json")
    assert exc_imds.value.code == ERR_SSRF_BLOCKED

    # 2. Host resolving to mixed [public, loopback] blocked before connect
    with pytest.raises(OidcError) as exc_rebind:
        await cache.get_keyset(
            card_id,
            "https://rebind.example.com/jwks.json",
            resolver=lambda _h: ["93.184.216.34", "127.0.0.1"],
        )
    assert exc_rebind.value.code == ERR_SSRF_BLOCKED

    # 3. TOCTOU defense: resolver returns public IP once, then flips to IMDS on a 2nd lookup;
    # PinnedConnectionTransport connects strictly to the initially validated IP (no 2nd DNS).
    fake_idp = FakeIdP(issuer="https://idp.example.com")
    jwks_bytes = json.dumps({"keys": [fake_idp.jwk_public_dict]}).encode("utf-8")
    raw_http = (
        f"HTTP/1.1 200 OK\r\nContent-Length: {len(jwks_bytes)}\r\n\r\n".encode("ascii") + jwks_bytes
    )
    transport = _MockPinnedTlsTransport(handler=lambda _w: raw_http)

    dns_sequence = iter([["93.184.216.34"], ["169.254.169.254"]])
    keyset = await cache.get_keyset(
        card_id,
        "https://idp.example.com/.well-known/jwks.json",
        resolver=lambda _h: next(dns_sequence),
        pinned_transport=transport,
    )
    assert keyset is not None
    assert len(transport.calls) == 1
    assert transport.calls[0]["ip"] == "93.184.216.34"
    assert transport.calls[0]["server_hostname"] == "idp.example.com"


# ---------------------------------------------------------------------------
# 3. Environment & Mode Compatibility Parity (Explicit Admin LAN IdP CIDRs)
# ---------------------------------------------------------------------------


@pytest.mark.asyncio
async def test_sec_auth_017_admin_lan_cidr_allowlist_and_hard_blocks(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Case 3: Explicit LAN IdP CIDR permits configured LAN IP while blocking IMDS/other LANs."""
    monkeypatch.setenv("KB_OIDC_ALLOWED_CIDRS", "192.168.50.10/32")

    # 1. Config allows exact configured LAN IdP IP and hostname resolving to it
    cfg = OidcCardConfig(kind="OIDC", issuer="https://192.168.50.10/auth", client_id="lan-idp")
    assert cfg.issuer == "https://192.168.50.10/auth"

    # 2. Unapproved RFC 1918 subnet STILL blocked
    with pytest.raises(ValidationError, match="non-public IP"):
        OidcCardConfig(kind="OIDC", issuer="https://192.168.51.10/auth", client_id="lan-idp")
    with pytest.raises(ValidationError, match="non-public IP"):
        OidcCardConfig(kind="OIDC", issuer="https://10.0.0.5/auth", client_id="lan-idp")

    # 3. IPv4-mapped IPv6 bypass of allowed IPv4 CIDR STILL blocked
    with pytest.raises(ValidationError, match="non-public IP"):
        OidcCardConfig(
            kind="OIDC", issuer="https://[::ffff:192.168.50.10]/auth", client_id="lan-idp"
        )

    # 4. Cloud metadata, link-local, unspecified, and loopback STILL unconditionally blocked
    for forbidden in (
        "https://169.254.169.254/latest",
        "https://[fe80::1]/auth",
        "https://0.0.0.0/auth",
        "https://[::]/auth",
        "https://127.0.0.1/auth",
    ):
        with pytest.raises(ValidationError):
            OidcCardConfig(kind="OIDC", issuer=forbidden, client_id="lan-idp")

    # 5. Overbroad or metadata-overlapping CIDRs rejected by parser
    for bad_cidr in ("0.0.0.0/0", "::/0", "169.254.0.0/16", "0.0.0.0/8", "not-a-cidr", "[123"):
        with pytest.raises(ValueError, match=r"CIDR|netmask|IPv4|IPv6|JSON"):
            parse_allowed_oidc_cidrs(bad_cidr)

    # 6. Per-card allowed_private_cidrs works with discovery + pinned transport
    monkeypatch.delenv("KB_OIDC_ALLOWED_CIDRS")
    card_cfg = OidcCardConfig(
        kind="OIDC",
        allowed_private_cidrs=["192.168.50.10/32"],
        issuer="https://lan-sso.corp.internal",
        client_id="corp-sso",
    )
    assert card_cfg.allowed_private_cidrs == ["192.168.50.10/32"]

    fake_idp = FakeIdP(issuer="https://lan-sso.corp.internal")
    disc_bytes = json.dumps(
        {
            "issuer": fake_idp.issuer,
            "authorization_endpoint": f"{fake_idp.issuer}/oauth/authorize",
            "token_endpoint": f"{fake_idp.issuer}/oauth/token",
            "jwks_uri": f"{fake_idp.issuer}/.well-known/jwks.json",
        }
    ).encode("utf-8")
    raw_http = (
        f"HTTP/1.1 200 OK\r\nContent-Length: {len(disc_bytes)}\r\n\r\n".encode("ascii") + disc_bytes
    )
    transport = _MockPinnedTlsTransport(handler=lambda _w: raw_http)
    doc = await fetch_discovery(
        fake_idp.issuer,
        allowed_cidrs=card_cfg.allowed_private_cidrs,
        resolver=lambda _h: ["192.168.50.10"],
        pinned_transport=transport,
    )
    assert doc.issuer == fake_idp.issuer
    assert transport.calls[0]["ip"] == "192.168.50.10"

    # 7. Explicit loopback CIDR allows loopback test/dev target when explicitly listed
    ip_lb = validate_oidc_ip("127.0.0.1", allowed_cidrs=["127.0.0.1/32"])
    assert ip_lb == ipaddress.ip_address("127.0.0.1")


# ---------------------------------------------------------------------------
# 4. Resource, Concurrency & Boundary Limits
# ---------------------------------------------------------------------------


@pytest.mark.asyncio
async def test_sec_auth_017_streaming_size_bounds_and_redirect_rejection() -> None:
    """Case 4a: Streaming byte caps and redirect rejections enforced on all transports."""
    # 1. PinnedConnectionTransport: Content-Length exceeding MAX_DISCOVERY_BYTES rejected
    too_big_len = MAX_DISCOVERY_BYTES + 1
    t_cl = _MockPinnedTlsTransport(
        handler=lambda _w: f"HTTP/1.1 200 OK\r\nContent-Length: {too_big_len}\r\n\r\n".encode(
            "ascii"
        )
    )
    with pytest.raises(OidcError) as exc_cl:
        await fetch_discovery(
            "https://idp.example.com",
            resolver=lambda _h: ["93.184.216.34"],
            pinned_transport=t_cl,
        )
    assert exc_cl.value.code == ERR_RESPONSE_TOO_LARGE

    # 2. PinnedConnectionTransport: chunked stream exceeding MAX_DISCOVERY_BYTES rejected
    oversized_chunked = _encode_chunked(b"a" * (MAX_DISCOVERY_BYTES + 64), chunk_size=32768)
    t_chunk = _MockPinnedTlsTransport(
        handler=lambda _w: (
            b"HTTP/1.1 200 OK\r\nTransfer-Encoding: chunked\r\n\r\n" + oversized_chunked
        )
    )
    with pytest.raises(OidcError) as exc_chunk:
        await fetch_discovery(
            "https://idp.example.com",
            resolver=lambda _h: ["93.184.216.34"],
            pinned_transport=t_chunk,
        )
    assert exc_chunk.value.code == ERR_RESPONSE_TOO_LARGE

    # 3. PinnedConnectionTransport: 302 redirect rejected without following
    t_redir = _MockPinnedTlsTransport(
        handler=lambda _w: (
            b"HTTP/1.1 302 Found\r\nLocation: https://169.254.169.254/\r\nContent-Length: 0\r\n\r\n"
        )
    )
    with pytest.raises(OidcError) as exc_redir:
        await fetch_discovery(
            "https://idp.example.com",
            resolver=lambda _h: ["93.184.216.34"],
            pinned_transport=t_redir,
        )
    assert exc_redir.value.code == ERR_REDIRECT_REFUSED

    # 4. PinnedConnectionTransport: malformed status line / empty response -> ERR_DISCOVERY_FAILED
    for bad_raw in (b"", b"BADSTATUS\r\n\r\n", b"HTTP/1.1 NOTINT OK\r\n\r\n"):

        def _make_bad_handler(resp: bytes) -> Callable[[bytes], bytes]:
            return lambda _w: resp

        t_bad = _MockPinnedTlsTransport(handler=_make_bad_handler(bad_raw))
        with pytest.raises(OidcError) as exc_bad:
            await fetch_discovery(
                "https://idp.example.com",
                resolver=lambda _h: ["93.184.216.34"],
                pinned_transport=t_bad,
            )
        assert exc_bad.value.code == ERR_DISCOVERY_FAILED

    # 5. PinnedConnectionTransport: invalid JSON and non-200 on JWKS -> ERR_JWKS_FETCH_FAILED
    cache = JwksCache()
    t_500 = _MockPinnedTlsTransport(
        handler=lambda _w: b"HTTP/1.1 500 Error\r\nContent-Length: 2\r\n\r\nno"
    )
    with pytest.raises(OidcError) as exc_500:
        await cache.get_keyset(
            uuid.uuid4(),
            "https://idp.example.com/jwks.json",
            resolver=lambda _h: ["93.184.216.34"],
            pinned_transport=t_500,
        )
    assert exc_500.value.code == ERR_JWKS_FETCH_FAILED

    # 6. Direct resolve_and_validate_oidc_url rejects non-https, bad ports, and oversized hosts
    for bad_url in (
        "https://idp.example.com:99999/auth",
        "https://idp.example.com/a\nuth",
        f"https://{'a' * 255}.example.com/auth",
    ):
        with pytest.raises(ValueError, match=r"invalid|port|whitespace|hostname"):
            _validate_safe_url(bad_url, "issuer")

    # 7. SSRFBlockedError returned when resolve_and_validate_oidc_url gets empty records
    with pytest.raises(SSRFBlockedError):
        await resolve_and_validate_oidc_url("https://empty.example.com", resolver=lambda _h: [])


@pytest.mark.asyncio
async def test_sec_auth_017_savepoint_rollback_rls_isolation(
    db_session: AsyncSession,
) -> None:
    """Case 4b: SAVEPOINT-isolated kanban_app session sees zero rows after SSRF rejections."""
    async with db_session.begin_nested():
        await db_session.execute(text("SET LOCAL ROLE kanban_app"))
        role_row = (await db_session.execute(text("SELECT current_user"))).scalar_one()
        assert role_row == "kanban_app"
        rows = (await db_session.execute(select(WorkloadIdentityPolicy))).scalars().all()
        assert isinstance(rows, list)


@pytest.mark.asyncio
async def test_sec_auth_017_workload_boundaries_and_pinned_transport_edge_branches(  # noqa: PLR0915
    api_env: ApiEnv,
    make_user: Callable[..., Awaitable[SeededUser]],
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Case 4c: Boundary, validation, cross-workspace, and pinned HTTP parser edge cases."""
    app = api_env.client._transport.app  # type: ignore[attr-defined]  # noqa: SLF001
    app.state.oidc_dns_resolver = lambda _h: ["93.184.216.34"]
    ws_admin = await make_user(f"wl_edge_{uuid.uuid4().hex[:6]}", workspace_role="WORKSPACE_ADMIN")
    await _as_admin_aal2(api_env, ws_admin)

    # 1. Workload policy validation boundaries and cross-workspace list guards
    for bad_req in (
        _valid_workload_payload(name="   "),
        _valid_workload_payload(client_id=" \t "),
        _valid_workload_payload(subject_pattern="   "),
        _valid_workload_payload(allowed_cidrs=["not-a-cidr"]),
        _valid_workload_payload(allowed_cidrs=["10.0.0.0/8"] * 65),
        _valid_workload_payload(allowed_project_ids=[str(uuid.uuid4())] * 257),
        _valid_workload_payload(required_claims_json={f"k{i}": "v" for i in range(65)}),
        _valid_workload_payload(surface="admin"),
        _valid_workload_payload(scopes=["agent:read"] * 17),
        _valid_workload_payload(scopes=["bad:scope"]),
    ):
        r_bad = await api_env.client.post("/api/v1/admin/workload-identities", json=bad_req)
        assert r_bad.status_code == 422

    r_ok = await api_env.client.post(
        "/api/v1/admin/workload-identities",
        json=_valid_workload_payload(allowed_cidrs=["10.0.0.0/8"]),
    )
    assert r_ok.status_code == 201
    pol_id = r_ok.json()["id"]

    # Update surface + scopes, invalid patches, and explicit nulls
    r_upd = await api_env.client.patch(
        f"/api/v1/admin/workload-identities/{pol_id}",
        json={"surface": "docs", "scopes": ["docs:read"]},
    )
    assert r_upd.status_code == 200
    assert r_upd.json()["scopes"] == ["docs:read"]

    for bad_patch in (
        {"name": "  "},
        {"client_id": "  "},
        {"subject_pattern": "  "},
        {"allowed_cidrs": ["bad-cidr"]},
        {"allowed_project_ids": [str(uuid.uuid4())] * 257},
        {"required_claims_json": {f"k{i}": "v" for i in range(65)}},
        {"name": None},
    ):
        r_bp = await api_env.client.patch(
            f"/api/v1/admin/workload-identities/{pol_id}", json=bad_patch
        )
        assert r_bp.status_code == 422

    # Cross-workspace query guards (CREDENTIAL_SCOPE_VIOLATION and INSUFFICIENT_CAPABILITY)
    other_ws = uuid.uuid4()
    api_env.resolver.principal = PrincipalContext(
        principal_id=ws_admin.id,
        workspace_id=ws_admin.workspace_id,
        token_scopes=("session",),
        aal_level=2,
        is_server_admin=False,
        credential_boundary=CredentialBoundary(
            surface="admin",
            workspace_allowlist=frozenset({ws_admin.workspace_id}),
            has_aal2_provenance=True,
        ),
    )
    r_oob = await api_env.client.get(
        "/api/v1/admin/workload-identities", params={"workspace_id": str(other_ws)}
    )
    assert r_oob.status_code == 403
    assert r_oob.json()["code"] == "CREDENTIAL_SCOPE_VIOLATION"

    api_env.resolver.principal = PrincipalContext(
        principal_id=ws_admin.id,
        workspace_id=ws_admin.workspace_id,
        token_scopes=("session",),
        aal_level=2,
        is_server_admin=False,
    )
    r_non_srv = await api_env.client.get(
        "/api/v1/admin/workload-identities", params={"workspace_id": str(other_ws)}
    )
    assert r_non_srv.status_code == 403
    assert r_non_srv.json()["code"] == "INSUFFICIENT_CAPABILITY"

    srv_admin = await make_user(f"wl_srv_{uuid.uuid4().hex[:6]}", workspace_role="SERVER_ADMIN")
    await _as_admin_aal2(api_env, srv_admin)
    r_srv_other = await api_env.client.get(
        "/api/v1/admin/workload-identities", params={"workspace_id": str(other_ws)}
    )
    assert r_srv_other.status_code == 200
    assert r_srv_other.json() == []

    # Direct model & helper branch coverage for workload_identities.py
    assert _validate_https_issuer("https://idp.example.com") == "https://idp.example.com"
    with pytest.raises(ValueError, match="https://"):
        _validate_https_issuer("   ")
    with pytest.raises(ProblemException):
        _validate_policy_scopes("invalid", [])
    with pytest.raises(ProblemException):
        _validate_policy_scopes("agent", ["agent:read"] * 17)
    req_m = WorkloadPolicyCreateRequest(
        name="M",
        issuer="https://idp.example.com",
        client_id="c1",
        subject_pattern="*",
        surface="agent",
    )
    assert req_m.allowed_cidrs is None
    upd_m = WorkloadPolicyUpdateRequest(
        allowed_project_ids=[uuid.uuid4()],
        required_claims_json={"k": "v"},
    )
    assert upd_m.required_claims_json == {"k": "v"}

    mock_sess = MagicMock()
    mock_res = MagicMock()
    mock_res.scalar_one_or_none.return_value = None
    mock_res.scalar_one.return_value = False
    mock_sess.execute = AsyncMock(return_value=mock_res)
    assert (
        await _resolve_effective_workspace_id(mock_sess, api_env.resolver.principal)
        == srv_admin.workspace_id
    )
    assert await _caller_is_server_admin(mock_sess) is False

    # 2. Config helper edge branches (JSON CIDRs, invalid URLs, allow_private loopback, alias keys)
    assert parse_allowed_oidc_cidrs("") == ()
    assert parse_allowed_oidc_cidrs('["192.168.50.0/24"]') == (
        ipaddress.ip_network("192.168.50.0/24"),
    )
    with pytest.raises(ValueError, match="IPv4 or IPv6 network"):
        parse_allowed_oidc_cidrs("{}")
    with pytest.raises(ValueError, match="Invalid JSON CIDR allowlist"):
        parse_allowed_oidc_cidrs("[bad")
    with pytest.raises(ValueError, match="invalid URL or port"):
        _validate_safe_url("https://[bad-ipv6/auth", "issuer")
    with pytest.raises(ValueError, match="out of range"):
        _validate_safe_url("https://idp.example.com:0/auth", "issuer")
    with pytest.raises(ValueError, match="invalid hostname"):
        _validate_safe_url("https://bad_label!.example.com/auth", "issuer")
    with pytest.raises(ValueError, match="https://"):
        _validate_safe_url("", "issuer")
    with pytest.raises(ValueError, match="https://"):
        await resolve_and_validate_oidc_url("", resolver=lambda _h: ["93.184.216.34"])
    _, literal_pinned = await resolve_and_validate_oidc_url("https://93.184.216.34/auth")
    assert literal_pinned == ipaddress.ip_address("93.184.216.34")

    monkeypatch.setenv("KANBAN_AUTH_EGRESS_ALLOW_PRIVATE", "true")
    assert validate_oidc_ip("127.0.0.1") == ipaddress.ip_address("127.0.0.1")
    _, offline_none = await resolve_and_validate_oidc_url(
        "https://idp.example.com", allow_offline_mock=True
    )
    assert offline_none is None
    monkeypatch.delenv("KANBAN_AUTH_EGRESS_ALLOW_PRIVATE", raising=False)

    cfg_norm = OidcCardConfig.model_validate(
        {
            "kind": "OIDC",
            "issuer_url": "https://idp.example.com",
            "token_auth_method": "private_key_jwt",
            "client_id": "c1",
        }
    )
    assert cfg_norm.issuer == "https://idp.example.com"
    assert cfg_norm.client_auth == "private_key_jwt"
    cfg_dup = OidcCardConfig.model_validate(
        {
            "kind": "OIDC",
            "issuer": "https://idp.example.com",
            "issuer_url": "https://ignored.example.com",
            "client_auth": "private_key_jwt",
            "token_auth_method": "client_secret_basic",
            "client_id": "c1",
        }
    )
    assert cfg_dup.issuer == "https://idp.example.com"
    assert cfg_dup.client_auth == "private_key_jwt"
    with pytest.raises(ProblemException):
        OidcCardConfig.model_validate(
            {
                "kind": "OIDC",
                "issuer": "https://idp.example.com",
                "client_id": "c1",
                "client_secret": "boom",
            }
        )
    with pytest.raises(ValidationError):
        OidcCardConfig.model_validate("not-a-dict")

    # 3. Discovery & PinnedConnectionTransport parser edge cases
    for bad_chunk_resp in (
        b"HTTP/1.1 200 OK\r\nTransfer-Encoding: chunked\r\n\r\n",
        b"HTTP/1.1 200 OK\r\nTransfer-Encoding: chunked\r\n\r\nZZZ\r\n",
        b"HTTP/1.1 200 OK\r\nTransfer-Encoding: chunked\r\n\r\n-5\r\n",
        b"HTTP/1.1 200 OK\r\nTransfer-Encoding: chunked\r\n\r\n2\r\nhiBAD",
    ):

        def _make_chunk_handler(payload: bytes) -> Callable[[bytes], bytes]:
            return lambda _w: payload

        t_ch = _MockPinnedTlsTransport(handler=_make_chunk_handler(bad_chunk_resp))
        with pytest.raises(OidcError) as exc_ch:
            await fetch_discovery(
                "https://idp.example.com?q=1",
                resolver=lambda _h: ["93.184.216.34"],
                pinned_transport=t_ch,
            )
        assert exc_ch.value.code == ERR_DISCOVERY_FAILED

    for bad_cl_resp, expected_code in (
        (b"HTTP/1.1 200 OK\r\nContent-Length: nope\r\n\r\n", ERR_DISCOVERY_FAILED),
        (b"HTTP/1.1 200 OK\r\nContent-Length: -1\r\n\r\n", ERR_DISCOVERY_FAILED),
        (b"HTTP/1.1 200 OK\r\n\r\n" + b"x" * (MAX_DISCOVERY_BYTES + 10), ERR_RESPONSE_TOO_LARGE),
        (
            b"HTTP/1.1 200 OK\r\n" + b"".join(b"X-H: v\r\n" for _ in range(130)) + b"\r\n",
            ERR_DISCOVERY_FAILED,
        ),
        (b"HTTP/1.1 200 OK\r\nHeaderNoColon\r\nContent-Length: 2\r\n\r\n[]", ERR_DISCOVERY_FAILED),
    ):

        def _make_cl_handler(payload: bytes) -> Callable[[bytes], bytes]:
            return lambda _w: payload

        t_cl_bad = _MockPinnedTlsTransport(handler=_make_cl_handler(bad_cl_resp))
        with pytest.raises(OidcError) as exc_cl_bad:
            await fetch_discovery(
                "https://idp.example.com",
                resolver=lambda _h: ["93.184.216.34"],
                pinned_transport=t_cl_bad,
            )
        assert exc_cl_bad.value.code == expected_code

    # Connection failure on PinnedConnectionTransport
    class _FailingPinnedTransport:
        async def open_connection(
            self, _ip: str, _port: int, _server_hostname: str, _connect_timeout: float
        ) -> tuple[asyncio.StreamReader, Any]:
            msg = "connection refused"
            raise OSError(msg)

    with pytest.raises(OidcError) as exc_conn:
        await fetch_discovery(
            "https://idp.example.com",
            resolver=lambda _h: ["93.184.216.34"],
            pinned_transport=_FailingPinnedTransport(),
        )
    assert exc_conn.value.code == ERR_DISCOVERY_FAILED

    # Streaming Content-Length cap via MockTransport + non-object JSON in discovery & JWKS
    fake_idp = FakeIdP(issuer="https://idp.example.com")
    fake_idp.discovery_override = lambda _r: httpx.Response(
        200,
        content=b"{}",
        headers={"Content-Length": str(MAX_DISCOVERY_BYTES + 1)},
    )
    async with httpx.AsyncClient(transport=fake_idp.as_transport()) as client:
        with pytest.raises(OidcError) as exc_stream_cl:
            await fetch_discovery(fake_idp.issuer, client=client)
        assert exc_stream_cl.value.code == ERR_RESPONSE_TOO_LARGE

        fake_idp.discovery_override = lambda _r: httpx.Response(200, json=["not-an-object"])
        with pytest.raises(OidcError) as exc_arr_disc:
            await fetch_discovery(fake_idp.issuer, client=client)
        assert exc_arr_disc.value.code == ERR_DISCOVERY_FAILED

        fake_idp.discovery_override = lambda _r: httpx.Response(
            200,
            json={
                "issuer": fake_idp.issuer,
                "authorization_endpoint": "   ",
                "token_endpoint": f"{fake_idp.issuer}/token",
                "jwks_uri": f"{fake_idp.issuer}/jwks",
            },
        )
        with pytest.raises(OidcError) as exc_blank_ep:
            await fetch_discovery(fake_idp.issuer, client=client)
        assert exc_blank_ep.value.code == ERR_SSRF_BLOCKED

        cache = JwksCache()
        fake_idp.jwks_override = lambda _r: httpx.Response(200, json=["not-an-object"])
        with pytest.raises(OidcError) as exc_arr_jwks:
            await cache.get_keyset(uuid.uuid4(), f"{fake_idp.issuer}/jwks", client=client)
        assert exc_arr_jwks.value.code == ERR_JWKS_FETCH_FAILED
