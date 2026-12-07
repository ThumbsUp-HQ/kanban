# Copyright 2026 Kanban Platform Contributors
# Apache-2.0 License. See LICENSE for details.
"""Security and regression tests for SEC-RUNNR-004 (KAN-699).

Covers removal of fingerprint-only WebSocket auth headers, trusted-proxy CIDR
gating on the single configured proxy client-cert header, native ASGI TLS
precedence, and mandatory X.509 + Proof-of-Possession verification.
"""

from __future__ import annotations

import asyncio
import base64
import json
import urllib.parse
import uuid
from types import SimpleNamespace
from typing import TYPE_CHECKING, Any, cast

import pytest
from cryptography import x509
from cryptography.exceptions import InvalidSignature
from cryptography.hazmat.primitives import hashes, serialization
from cryptography.hazmat.primitives.asymmetric import ec, ed25519, padding, rsa
from cryptography.x509.oid import NameOID
from sqlalchemy import text
from starlette.websockets import WebSocket

from kanban.api.v1.remote_runners import (
    _extract_peer_cert_and_fingerprint,
    _get_configured_proxy_cert_header,
    _is_trusted_proxy_peer,
    _parse_peer_x509_cert,
    _verify_pop_signature,
    remote_runner_websocket_endpoint,
)
from kanban.runners.hub import (
    MAX_FRAME_BYTES,
    ChallengeHelloFrame,
    ChallengeResponseFrame,
    HelloAckFrame,
    HelloFrame,
    get_global_hub,
)
from kanban.runners.pki import CertVerificationError

if TYPE_CHECKING:
    from collections.abc import Awaitable, Callable

    import httpx

    from kanban.tests.api.conftest import ApiEnv, SeededUser

pytestmark = pytest.mark.committed_db


def _b64(raw: bytes) -> str:
    return base64.b64encode(raw).decode("ascii")


@pytest.fixture(autouse=True)
def _setup_test_keys(monkeypatch: pytest.MonkeyPatch) -> None:
    """Ensure deterministic key material and clean trusted_proxies env per test."""
    monkeypatch.delenv("KANBAN_KEYRING_FILE", raising=False)
    monkeypatch.setenv("KANBAN_MASTER_KEK", _b64(b"k" * 32))
    monkeypatch.setenv("KANBAN_AUTH_PEPPER", _b64(b"p" * 32))
    monkeypatch.setenv("KANBAN_SESSION_HMAC_KEY", _b64(b"s" * 32))
    monkeypatch.setenv("KANBAN_MASTER_KEK_KID", "test-kid-sec-004")
    monkeypatch.delenv("KB_TRUSTED_PROXIES", raising=False)
    monkeypatch.delenv("KANBAN_TRUSTED_PROXIES", raising=False)
    monkeypatch.delenv("KB_TRUSTED_PROXY_CERT_HEADER", raising=False)
    monkeypatch.delenv("KANBAN_TRUSTED_PROXY_CERT_HEADER", raising=False)


class _WsHarness:
    """In-memory ASGI WebSocket simulator with configurable client IP, transport, and scope."""

    def __init__(
        self,
        app: Any,  # noqa: ANN401
        *,
        headers: dict[str, str] | None = None,
        client: tuple[str, int] | None = ("203.0.113.10", 54321),
        client_cert: str | bytes | None = None,
        transport: object | None = None,
    ) -> None:
        self.scope: dict[str, Any] = {
            "type": "websocket",
            "asgi": {"version": "3.0"},
            "http_version": "1.1",
            "server": ("127.0.0.1", 8000),
            "scheme": "wss",
            "path": "/api/v1/agent-runners/ws",
            "raw_path": b"/api/v1/agent-runners/ws",
            "query_string": b"",
            "headers": [
                (k.lower().encode("latin-1"), v.encode("latin-1"))
                for k, v in (headers or {}).items()
            ],
            "app": app,
        }
        if client is not None:
            self.scope["client"] = client
        if client_cert is not None:
            self.scope["client_cert"] = client_cert
        if transport is not None:
            self.scope["transport"] = transport

        self.inbound: asyncio.Queue[dict[str, Any]] = asyncio.Queue()
        self.inbound.put_nowait({"type": "websocket.connect"})
        self.outbound: asyncio.Queue[dict[str, Any]] = asyncio.Queue()
        self.ws = WebSocket(
            self.scope,
            receive=self.inbound.get,
            send=self.outbound.put,  # type: ignore[arg-type]
        )

    async def send_text(self, text: str) -> None:
        await self.inbound.put({"type": "websocket.receive", "text": text})

    async def disconnect(self, code: int = 1000) -> None:
        await self.inbound.put({"type": "websocket.disconnect", "code": code})

    async def receive_msg(self) -> dict[str, Any]:
        return await self.outbound.get()


class _FakeSslObject:
    """Stub ssl.SSLObject returning DER peer cert bytes."""

    def __init__(self, der_bytes: bytes) -> None:
        self._der_bytes = der_bytes

    def getpeercert(self, *, binary_form: bool = False) -> bytes | dict[str, Any]:
        if binary_form:
            return self._der_bytes
        return {}


class _FakeTransport:
    """Stub asyncio.Transport exposing ssl_object via get_extra_info."""

    def __init__(self, der_bytes: bytes) -> None:
        self._ssl_obj = _FakeSslObject(der_bytes)

    def get_extra_info(self, name: str, default: object = None) -> object:
        if name == "ssl_object":
            return self._ssl_obj
        return default


async def _enroll_totp(api_env: ApiEnv, principal_id: uuid.UUID) -> None:
    """Enroll and confirm active TOTP factor to satisfy require_admin_aal2."""
    await api_env.seed.execute(
        text("SELECT kb_auth.totp_enroll(:p_id, :blob, :dek, 'kek-v1')"),
        {
            "p_id": principal_id,
            "blob": b"\x01" + b"\x00" * 28,
            "dek": b"\x01" + b"\x00" * 44,
        },
    )
    res = await api_env.seed.execute(
        text("SELECT id FROM kb_auth.totp_get_pending(:p_id)"),
        {"p_id": principal_id},
    )
    p_row = res.mappings().first()
    if p_row:
        await api_env.seed.execute(
            text("SELECT kb_auth.totp_confirm(:p_fid, 100)"),
            {"p_fid": p_row["id"]},
        )
    await api_env.seed.commit()


async def _enroll_test_runner(
    api_env: ApiEnv,
    make_user: Callable[..., Awaitable[SeededUser]],
    as_principal: Callable[..., httpx.AsyncClient],
    *,
    hostname: str = "sec-004-node",
) -> tuple[uuid.UUID, str, bytes, str, ec.EllipticCurvePrivateKey, Any]:
    """Mint enrollment token, enroll runner, and return PKI/app artifacts."""
    admin = await make_user(f"rnr004-{uuid.uuid4().hex[:6]}", workspace_role="WORKSPACE_ADMIN")
    await _enroll_totp(api_env, admin.id)
    admin_client = as_principal(admin, aal_level=2)
    mint_resp = await admin_client.post(
        "/api/v1/admin/agent-runners/enrollment-tokens",
        json={"pool_slug": "sec004-pool", "ttl_seconds": 300},
    )
    assert mint_resp.status_code == 201
    token = mint_resp.json()["enrollment_token"]

    runner_key = ec.generate_private_key(ec.SECP256R1())
    csr_pem = (
        x509.CertificateSigningRequestBuilder()
        .subject_name(x509.Name([x509.NameAttribute(NameOID.COMMON_NAME, hostname)]))
        .sign(runner_key, hashes.SHA256())
        .public_bytes(serialization.Encoding.PEM)
        .decode("ascii")
    )

    api_env.resolver.principal = None
    enroll_resp = await api_env.client.post(
        "/api/v1/agent-runners/enroll",
        json={"enrollment_token": token, "csr_pem": csr_pem, "hostname": hostname},
    )
    assert enroll_resp.status_code == 201
    data = enroll_resp.json()
    runner_uuid = uuid.UUID(data["runner_id"])
    leaf_pem: str = data["client_cert_pem"]
    leaf_cert = x509.load_pem_x509_certificate(leaf_pem.encode("ascii"))
    leaf_der = leaf_cert.public_bytes(serialization.Encoding.DER)
    fp_hex = leaf_cert.fingerprint(hashes.SHA256()).hex()
    transport = cast("Any", api_env.client._transport)  # noqa: SLF001
    return runner_uuid, leaf_pem, leaf_der, fp_hex, runner_key, transport.app


async def _complete_full_handshake(
    session: _WsHarness,
    runner_uuid: uuid.UUID,
    fp_hex: str,
    runner_key: ec.EllipticCurvePrivateKey,
) -> None:
    """Verify WebSocket accept, ChallengeHelloFrame PoP, HelloFrame, and HelloAckFrame."""
    accept_msg = await session.receive_msg()
    assert accept_msg["type"] == "websocket.accept"

    ch_msg = await session.receive_msg()
    assert ch_msg["type"] == "websocket.send"
    challenge = ChallengeHelloFrame.model_validate(json.loads(ch_msg["text"]))
    assert challenge.runner_id == runner_uuid

    pop_payload = f"kb-runner-pop-v1:{runner_uuid}:{challenge.nonce}:{fp_hex}".encode()
    sig = runner_key.sign(pop_payload, ec.ECDSA(hashes.SHA256()))
    await session.send_text(ChallengeResponseFrame(signature_b64=_b64(sig)).model_dump_json())

    hello = HelloFrame(schema="kb-runner-ws/v1", runner_id=runner_uuid, max_concurrency=2)
    await session.send_text(hello.model_dump_json(by_alias=True))

    ack_msg = await session.receive_msg()
    assert ack_msg["type"] == "websocket.send"
    ack = HelloAckFrame.model_validate(json.loads(ack_msg["text"]))
    assert ack.type == "hello_ack"


# ---------------------------------------------------------------------------
# 1. Authorized Happy-Path Non-Regression (Positive)
# ---------------------------------------------------------------------------


@pytest.mark.asyncio
async def test_sec_runnr_004_positive_native_tls_and_trusted_proxy_der_b64(
    api_env: ApiEnv,
    make_user: Callable[..., Awaitable[SeededUser]],
    as_principal: Callable[..., httpx.AsyncClient],
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Native ASGI TLS transport, scope client_cert, and trusted-proxy DER-B64 succeed + PoP."""
    runner_uuid, leaf_pem, leaf_der, fp_hex, runner_key, app = await _enroll_test_runner(
        api_env, make_user, as_principal
    )

    # 1a. Native ASGI TLS ssl_object transport
    ws_tls = _WsHarness(app, transport=_FakeTransport(leaf_der))
    t1 = asyncio.create_task(remote_runner_websocket_endpoint(ws_tls.ws))
    await _complete_full_handshake(ws_tls, runner_uuid, fp_hex, runner_key)
    assert runner_uuid in get_global_hub()._connections  # noqa: SLF001
    await ws_tls.disconnect()
    await t1

    # 1b. Native ASGI scope["client_cert"] (PEM bytes)
    ws_scope = _WsHarness(app, client_cert=leaf_pem.encode("ascii"))
    t2 = asyncio.create_task(remote_runner_websocket_endpoint(ws_scope.ws))
    await _complete_full_handshake(ws_scope, runner_uuid, fp_hex, runner_key)
    await ws_scope.disconnect()
    await t2

    # 1c. Trusted proxy CIDR with default X-Client-Cert-Der-B64 header
    monkeypatch.setenv("KB_TRUSTED_PROXIES", "172.28.0.0/16")
    ws_proxy = _WsHarness(
        app,
        headers={"x-client-cert-der-b64": _b64(leaf_der)},
        client=("172.28.0.10", 8444),
    )
    t3 = asyncio.create_task(remote_runner_websocket_endpoint(ws_proxy.ws))
    await _complete_full_handshake(ws_proxy, runner_uuid, fp_hex, runner_key)
    await ws_proxy.disconnect()
    await t3


# ---------------------------------------------------------------------------
# 2. Exploit / Bypass Closure (SEC-RUNNR-004 Negative Security Invariants)
# ---------------------------------------------------------------------------


@pytest.mark.asyncio
@pytest.mark.parametrize(
    "header_name",
    [
        "x-client-cert-sha256",
        "ssl-client-cert-sha256",
        "x-forwarded-tls-client-cert-sha256",
        "x-ssl-client-sha256",
    ],
)
async def test_sec_runnr_004_fingerprint_only_headers_always_rejected(
    api_env: ApiEnv,
    make_user: Callable[..., Awaitable[SeededUser]],
    as_principal: Callable[..., httpx.AsyncClient],
    monkeypatch: pytest.MonkeyPatch,
    header_name: str,
) -> None:
    """All 4 fingerprint-only headers are rejected (4401) even from a trusted proxy IP."""
    runner_uuid, _pem, _der, fp_hex, _key, app = await _enroll_test_runner(
        api_env, make_user, as_principal
    )
    monkeypatch.setenv("KB_TRUSTED_PROXIES", "172.28.0.0/16")

    ws_attack = _WsHarness(
        app,
        headers={header_name: fp_hex},
        client=("172.28.0.10", 8444),
    )
    await remote_runner_websocket_endpoint(ws_attack.ws)
    msg = await ws_attack.receive_msg()
    assert msg["type"] == "websocket.close"
    assert msg["code"] == 4401
    assert runner_uuid not in get_global_hub()._connections  # noqa: SLF001


@pytest.mark.asyncio
@pytest.mark.parametrize(
    "spoofed_header",
    [
        "x-client-cert-pem",
        "x-client-cert",
        "ssl-client-cert",
        "x-ssl-cert",
        "x-forwarded-tls-client-cert",
    ],
)
async def test_sec_runnr_004_unconfigured_vendor_cert_headers_rejected(
    api_env: ApiEnv,
    make_user: Callable[..., Awaitable[SeededUser]],
    as_principal: Callable[..., httpx.AsyncClient],
    monkeypatch: pytest.MonkeyPatch,
    spoofed_header: str,
) -> None:
    """Vendor cert headers outside the single configured header are rejected even from proxy."""
    runner_uuid, leaf_pem, _der, _fp_hex, _key, app = await _enroll_test_runner(
        api_env, make_user, as_principal
    )
    monkeypatch.setenv("KB_TRUSTED_PROXIES", "172.28.0.0/16")

    ws_attack = _WsHarness(
        app,
        headers={spoofed_header: urllib.parse.quote(leaf_pem)},
        client=("172.28.0.10", 8444),
    )
    await remote_runner_websocket_endpoint(ws_attack.ws)
    msg = await ws_attack.receive_msg()
    assert msg["type"] == "websocket.close"
    assert msg["code"] == 4401
    assert runner_uuid not in get_global_hub()._connections  # noqa: SLF001


@pytest.mark.asyncio
async def test_sec_runnr_004_untrusted_peer_and_non_x509_payloads_rejected(
    api_env: ApiEnv,
    make_user: Callable[..., Awaitable[SeededUser]],
    as_principal: Callable[..., httpx.AsyncClient],
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Untrusted direct peer, empty trusted_proxies, missing client, and raw hash fail closed."""
    runner_uuid, _leaf_pem, leaf_der, fp_hex, _key, app = await _enroll_test_runner(
        api_env, make_user, as_principal
    )

    # 2a. Default empty KB_TRUSTED_PROXIES rejects X-Client-Cert-Der-B64 even from 127.0.0.1
    ws_no_trusted = _WsHarness(
        app,
        headers={"x-client-cert-der-b64": _b64(leaf_der)},
        client=("127.0.0.1", 8444),
    )
    await remote_runner_websocket_endpoint(ws_no_trusted.ws)
    msg_a = await ws_no_trusted.receive_msg()
    assert msg_a["type"] == "websocket.close"
    assert msg_a["code"] == 4401

    # 2b. Configured trusted proxy rejects spoofed X-Client-Cert-Der-B64 from untrusted peer IP
    monkeypatch.setenv("KB_TRUSTED_PROXIES", "172.28.0.0/16")
    ws_untrusted_ip = _WsHarness(
        app,
        headers={"x-client-cert-der-b64": _b64(leaf_der)},
        client=("198.51.100.77", 443),
    )
    await remote_runner_websocket_endpoint(ws_untrusted_ip.ws)
    msg_b = await ws_untrusted_ip.receive_msg()
    assert msg_b["type"] == "websocket.close"
    assert msg_b["code"] == 4401

    # 2c. Missing client scope fails closed (never defaults to 127.0.0.1)
    ws_no_client = _WsHarness(
        app,
        headers={"x-client-cert-der-b64": _b64(leaf_der)},
        client=None,
    )
    assert not _is_trusted_proxy_peer(ws_no_client.ws)
    await remote_runner_websocket_endpoint(ws_no_client.ws)
    msg_c = await ws_no_client.receive_msg()
    assert msg_c["type"] == "websocket.close"
    assert msg_c["code"] == 4401

    # 2d. Raw 32-byte digest or 64-hex smuggled in X-Client-Cert-Der-B64 from trusted proxy fails
    for smuggled in (_b64(bytes.fromhex(fp_hex)), fp_hex, "   ", "not-base64!"):
        ws_smuggled = _WsHarness(
            app,
            headers={"x-client-cert-der-b64": smuggled},
            client=("172.28.0.10", 8444),
        )
        await remote_runner_websocket_endpoint(ws_smuggled.ws)
        msg_d = await ws_smuggled.receive_msg()
        assert msg_d["type"] == "websocket.close"
        assert msg_d["code"] == 4401

    # 2e. Misconfigured fingerprint header name in KB_TRUSTED_PROXY_CERT_HEADER fails closed
    monkeypatch.setenv("KB_TRUSTED_PROXY_CERT_HEADER", "x-client-cert-sha256")
    ws_bad_hdr_cfg = _WsHarness(
        app,
        headers={"x-client-cert-sha256": fp_hex},
        client=("172.28.0.10", 8444),
    )
    assert _get_configured_proxy_cert_header(ws_bad_hdr_cfg.ws) is None
    await remote_runner_websocket_endpoint(ws_bad_hdr_cfg.ws)
    msg_e = await ws_bad_hdr_cfg.receive_msg()
    assert msg_e["type"] == "websocket.close"
    assert msg_e["code"] == 4401
    assert runner_uuid not in get_global_hub()._connections  # noqa: SLF001


@pytest.mark.asyncio
async def test_sec_runnr_004_native_tls_takes_precedence_over_spoofed_proxy_header(
    api_env: ApiEnv,
    make_user: Callable[..., Awaitable[SeededUser]],
    as_principal: Callable[..., httpx.AsyncClient],
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Native ASGI TLS ssl_object peer cert overrides any spoofed proxy header."""
    r1_uuid, _pem1, der1, _fp1, _k1, app = await _enroll_test_runner(
        api_env, make_user, as_principal, hostname="runner-one"
    )
    r2_uuid, _pem2, der2, fp2, k2, _app2 = await _enroll_test_runner(
        api_env, make_user, as_principal, hostname="runner-two"
    )
    monkeypatch.setenv("KB_TRUSTED_PROXIES", "172.28.0.0/16")

    # Peer TLS presents runner-two cert, while header attempts to spoof runner-one cert
    ws_prec = _WsHarness(
        app,
        headers={"x-client-cert-der-b64": _b64(der1)},
        client=("172.28.0.10", 8444),
        transport=_FakeTransport(der2),
    )
    raw, fp = _extract_peer_cert_and_fingerprint(ws_prec.ws)
    assert raw == der2
    assert fp == bytes.fromhex(fp2)

    task = asyncio.create_task(remote_runner_websocket_endpoint(ws_prec.ws))
    await _complete_full_handshake(ws_prec, r2_uuid, fp2, k2)
    assert r2_uuid in get_global_hub()._connections  # noqa: SLF001
    assert r1_uuid not in get_global_hub()._connections  # noqa: SLF001
    await ws_prec.disconnect()
    await task


# ---------------------------------------------------------------------------
# 3. Environment & Mode Compatibility Parity
# ---------------------------------------------------------------------------


@pytest.mark.asyncio
async def test_sec_runnr_004_ipv6_mapped_peer_app_settings_and_configured_pem_header(
    api_env: ApiEnv,
    make_user: Callable[..., Awaitable[SeededUser]],
    as_principal: Callable[..., httpx.AsyncClient],
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """IPv4-mapped IPv6 peer, app.state.settings.trusted_proxies, and URL-encoded PEM work."""
    runner_uuid, leaf_pem, _der, fp_hex, runner_key, app = await _enroll_test_runner(
        api_env, make_user, as_principal
    )
    monkeypatch.setenv("KB_TRUSTED_PROXY_CERT_HEADER", "X-Client-Cert-Pem")
    app.state.settings = SimpleNamespace(trusted_proxies="172.28.0.0/16")
    try:
        ws_v6 = _WsHarness(
            app,
            headers={"x-client-cert-pem": urllib.parse.quote(leaf_pem)},
            client=("::ffff:172.28.0.25", 8444),
        )
        task = asyncio.create_task(remote_runner_websocket_endpoint(ws_v6.ws))
        await _complete_full_handshake(ws_v6, runner_uuid, fp_hex, runner_key)
        await ws_v6.disconnect()
        await task
    finally:
        if hasattr(app.state, "settings"):
            delattr(app.state, "settings")


# ---------------------------------------------------------------------------
# 4. Resource, Concurrency & Boundary Limits
# ---------------------------------------------------------------------------


@pytest.mark.asyncio
async def test_sec_runnr_004_pop_edge_frames_and_cert_parser_boundaries(
    api_env: ApiEnv,
    make_user: Callable[..., Awaitable[SeededUser]],
    as_principal: Callable[..., httpx.AsyncClient],
) -> None:
    """Oversize PoP frame (1009), unexpected frame (4401), disconnect, and parser bounds."""
    assert _parse_peer_x509_cert(b"") is None
    assert _parse_peer_x509_cert(b"not-a-der-cert") is None
    assert (
        _parse_peer_x509_cert("-----BEGIN CERTIFICATE-----\nbad\n-----END CERTIFICATE-----") is None
    )

    runner_uuid, leaf_pem, _der, fp_hex, runner_key, app = await _enroll_test_runner(
        api_env, make_user, as_principal
    )

    # 4a. Unparseable peer IP fails closed
    ws_bad_ip = _WsHarness(app, client=("not-an-ip", 80))
    assert not _is_trusted_proxy_peer(ws_bad_ip.ws)

    # 4b. Oversize frame during PoP challenge closes with 1009
    ws_big = _WsHarness(app, client_cert=leaf_pem)
    t_big = asyncio.create_task(remote_runner_websocket_endpoint(ws_big.ws))
    await ws_big.receive_msg()  # accept
    await ws_big.receive_msg()  # challenge
    await ws_big.send_text("A" * (MAX_FRAME_BYTES + 1))
    close_big = await ws_big.receive_msg()
    assert close_big["code"] == 1009
    await t_big

    # 4c. Unexpected frame type during PoP closes with 4401
    ws_unexp = _WsHarness(app, client_cert=leaf_pem)
    t_unexp = asyncio.create_task(remote_runner_websocket_endpoint(ws_unexp.ws))
    await ws_unexp.receive_msg()  # accept
    await ws_unexp.receive_msg()  # challenge
    await ws_unexp.send_text(json.dumps({"type": "heartbeat"}))
    close_unexp = await ws_unexp.receive_msg()
    assert close_unexp["code"] == 4401
    await t_unexp

    # 4d. Stashed hello frame sent before challenge_response succeeds cleanly
    ws_stash = _WsHarness(app, client_cert=leaf_pem)
    t_stash = asyncio.create_task(remote_runner_websocket_endpoint(ws_stash.ws))
    await ws_stash.receive_msg()  # accept
    ch_msg = await ws_stash.receive_msg()
    nonce = json.loads(ch_msg["text"])["nonce"]
    hello = HelloFrame(schema="kb-runner-ws/v1", runner_id=runner_uuid, max_concurrency=1)
    await ws_stash.send_text(hello.model_dump_json(by_alias=True))
    pop_payload = f"kb-runner-pop-v1:{runner_uuid}:{nonce}:{fp_hex}".encode()
    sig = runner_key.sign(pop_payload, ec.ECDSA(hashes.SHA256()))
    await ws_stash.send_text(ChallengeResponseFrame(signature_b64=_b64(sig)).model_dump_json())
    ack_msg = await ws_stash.receive_msg()
    assert json.loads(ack_msg["text"])["type"] == "hello_ack"
    await ws_stash.disconnect()
    await t_stash


@pytest.mark.asyncio
async def test_sec_runnr_004_pop_signature_algorithms_and_extraction_edges(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Verify Ed25519/RSA PSS/RSA PKCS1v15 PoP crypto and extractor/config edge guards."""
    msg = b"kb-runner-pop-v1:test:nonce:fp"

    ed_key = ed25519.Ed25519PrivateKey.generate()
    ed_sig = ed_key.sign(msg)
    _verify_pop_signature(ed_key.public_key(), ed_sig, msg)
    with pytest.raises(InvalidSignature):
        _verify_pop_signature(ed_key.public_key(), b"\x00" * 64, msg)

    rsa_key = rsa.generate_private_key(public_exponent=65537, key_size=2048)
    pss_sig = rsa_key.sign(
        msg,
        padding.PSS(mgf=padding.MGF1(hashes.SHA256()), salt_length=padding.PSS.MAX_LENGTH),
        hashes.SHA256(),
    )
    _verify_pop_signature(rsa_key.public_key(), pss_sig, msg)

    pkcs_sig = rsa_key.sign(msg, padding.PKCS1v15(), hashes.SHA256())
    _verify_pop_signature(rsa_key.public_key(), pkcs_sig, msg)

    with pytest.raises(TypeError, match="Unsupported public key type"):
        _verify_pop_signature(object(), b"sig", msg)

    # Extractor edge branches: blank client, transport without ssl_object, raising ssl_object
    app_stub = SimpleNamespace(state=SimpleNamespace(trusted_proxy_cert_header="x-client-cert-pem"))
    ws_blank_client = _WsHarness(app_stub, client=("   ", 80))
    assert not _is_trusted_proxy_peer(ws_blank_client.ws)
    assert _get_configured_proxy_cert_header(ws_blank_client.ws) == "x-client-cert-pem"

    app_stub.state.trusted_proxy_cert_header = "x-client-cert-sha256"
    assert _get_configured_proxy_cert_header(ws_blank_client.ws) is None

    no_ssl_transport = SimpleNamespace(get_extra_info=lambda _name: None)
    assert _extract_peer_cert_and_fingerprint(
        _WsHarness(app_stub, transport=no_ssl_transport).ws
    ) == (
        None,
        None,
    )

    class _RaisingSsl:
        def getpeercert(self, *, binary_form: bool = False) -> bytes:
            del binary_form
            raise OSError

    raising_transport = SimpleNamespace(
        get_extra_info=lambda name: _RaisingSsl() if name == "ssl_object" else None
    )
    assert _extract_peer_cert_and_fingerprint(
        _WsHarness(app_stub, transport=raising_transport).ws
    ) == (None, None)

    monkeypatch.setenv("KB_TRUSTED_PROXIES", "172.28.0.0/16")
    app_stub.state.trusted_proxy_cert_header = "x-client-cert-der-b64"
    # Missing or unparseable configured header on trusted peer fails closed
    assert _extract_peer_cert_and_fingerprint(
        _WsHarness(app_stub, client=("172.28.0.5", 443)).ws
    ) == (None, None)
    assert _extract_peer_cert_and_fingerprint(
        _WsHarness(
            app_stub,
            headers={"x-client-cert-der-b64": "not-valid-base64!"},
            client=("172.28.0.5", 443),
        ).ws
    ) == (None, None)


@pytest.mark.asyncio
async def test_sec_runnr_004_endpoint_timeout_disconnect_cert_error_and_loop_bounds(
    api_env: ApiEnv,
    make_user: Callable[..., Awaitable[SeededUser]],
    as_principal: Callable[..., httpx.AsyncClient],
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Cover PoP timeout (4408), post-PoP disconnect, cert error (4401), and loop bounds."""
    runner_uuid, leaf_pem, _der, fp_hex, runner_key, app = await _enroll_test_runner(
        api_env, make_user, as_principal
    )

    # 1. Invalid JSON and oversized frame inside active loop -> continues then closes 1009
    ws_loop = _WsHarness(app, client_cert=leaf_pem)
    t_loop = asyncio.create_task(remote_runner_websocket_endpoint(ws_loop.ws))
    await _complete_full_handshake(ws_loop, runner_uuid, fp_hex, runner_key)
    await ws_loop.send_text("not-json-ignored")
    await ws_loop.send_text("Z" * (MAX_FRAME_BYTES + 1))
    close_loop = await ws_loop.receive_msg()
    assert close_loop["code"] == 1009
    await t_loop

    # 2. Disconnect right after PoP before sending HelloFrame
    ws_dc = _WsHarness(app, client_cert=leaf_pem)
    t_dc = asyncio.create_task(remote_runner_websocket_endpoint(ws_dc.ws))
    await ws_dc.receive_msg()  # accept
    ch_msg = await ws_dc.receive_msg()
    nonce = json.loads(ch_msg["text"])["nonce"]
    pop_payload = f"kb-runner-pop-v1:{runner_uuid}:{nonce}:{fp_hex}".encode()
    sig = runner_key.sign(pop_payload, ec.ECDSA(hashes.SHA256()))
    await ws_dc.send_text(ChallengeResponseFrame(signature_b64=_b64(sig)).model_dump_json())
    await ws_dc.disconnect()
    await t_dc

    # 3. PoP timeout closes with 4408
    orig_timeout = asyncio.timeout
    monkeypatch.setattr(asyncio, "timeout", lambda _secs: orig_timeout(0.01))
    ws_to = _WsHarness(app, client_cert=leaf_pem)
    t_to = asyncio.create_task(remote_runner_websocket_endpoint(ws_to.ws))
    await ws_to.receive_msg()  # accept
    await ws_to.receive_msg()  # challenge
    close_to = await ws_to.receive_msg()
    assert close_to["code"] == 4408
    await t_to
    monkeypatch.setattr(asyncio, "timeout", orig_timeout)

    # 4. CertVerificationError during chain validation closes with 4401
    def _raise_cert_err(*_args: object, **_kwargs: object) -> object:
        err_code = "CERT_UNTRUSTED"
        err_detail = "synthetic ca mismatch"
        raise CertVerificationError(err_code, err_detail)

    monkeypatch.setattr(
        "kanban.api.v1.remote_runners.verify_runner_client_cert_chain",
        _raise_cert_err,
    )
    ws_bad_ca = _WsHarness(app, client_cert=leaf_pem)
    await remote_runner_websocket_endpoint(ws_bad_ca.ws)
    close_ca = await ws_bad_ca.receive_msg()
    assert close_ca["code"] == 4401
