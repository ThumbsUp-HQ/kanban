# Copyright 2026 Kanban Platform Contributors
# Apache-2.0 License. See LICENSE for details.
# ruff: noqa: SLF001
"""Feature security tests for KAN-799 / SEC-RUNNR-011 (Runner PKI hardening)."""

from __future__ import annotations

import asyncio
import base64
import json
import uuid
from concurrent.futures import ThreadPoolExecutor
from datetime import UTC, datetime, timedelta
from typing import TYPE_CHECKING, Any, cast

import pytest
from cryptography import x509
from cryptography.hazmat.primitives import hashes, serialization
from cryptography.hazmat.primitives.asymmetric import ec
from cryptography.x509.oid import ExtendedKeyUsageOID, NameOID

from kanban.api.v1.remote_runners import (
    _resolve_runner_ca_version,
    remote_runner_websocket_endpoint,
)
from kanban.runners import pki
from kanban.runners.hub import ChallengeHelloFrame, ChallengeResponseFrame, HelloAckFrame
from kanban.runners.pki import (
    _CA_CACHE,
    _MAX_CA_CACHE_ENTRIES,
    _MAX_CA_VERSION,
    _SECP256R1_ORDER,
    CertVerificationError,
    clear_runner_ca_cache,
    derive_runner_ca,
    derive_runner_ca_pems,
    validate_and_sign_csr,
    verify_runner_client_cert_chain,
)
from kanban.security.keys import KeyMaterial, derive_subkey
from kanban.tests.api.test_sec_runnr_013 import _b64, _enroll_totp, _WsHarness

if TYPE_CHECKING:
    from collections.abc import Awaitable, Callable

    import httpx

    from kanban.tests.api.conftest import ApiEnv, SeededUser


def _make_km(seed_byte: int = 0x11, kid: str = "kek-v1") -> KeyMaterial:
    return KeyMaterial(
        master_kek=bytes([seed_byte]) * 32,
        auth_pepper=b"\x22" * 32,
        session_hmac_key=b"\x33" * 32,
        master_kek_kid=kid,
    )


def _generate_csr(private_key: ec.EllipticCurvePrivateKey, cn: str = "runner-node") -> str:
    csr = (
        x509.CertificateSigningRequestBuilder()
        .subject_name(x509.Name([x509.NameAttribute(NameOID.COMMON_NAME, cn)]))
        .sign(private_key, hashes.SHA256())
    )
    return csr.public_bytes(serialization.Encoding.PEM).decode("ascii")


def _build_leaf_with_sans(
    ca_cert: x509.Certificate,
    ca_key: ec.EllipticCurvePrivateKey,
    *,
    runner_id: uuid.UUID,
    san_uris: list[str] | None,
) -> x509.Certificate:
    leaf_key = ec.generate_private_key(ec.SECP256R1())
    now = datetime.now(UTC)
    builder = (
        x509.CertificateBuilder()
        .subject_name(x509.Name([x509.NameAttribute(NameOID.COMMON_NAME, f"runner:{runner_id}")]))
        .issuer_name(ca_cert.subject)
        .public_key(leaf_key.public_key())
        .serial_number(x509.random_serial_number())
        .not_valid_before(now - timedelta(minutes=5))
        .not_valid_after(now + timedelta(days=30))
        .add_extension(x509.BasicConstraints(ca=False, path_length=None), critical=True)
        .add_extension(
            x509.ExtendedKeyUsage([ExtendedKeyUsageOID.CLIENT_AUTH]),
            critical=False,
        )
    )
    if san_uris is not None:
        builder = builder.add_extension(
            x509.SubjectAlternativeName([x509.UniformResourceIdentifier(u) for u in san_uris]),
            critical=False,
        )
    return builder.sign(ca_key, hashes.SHA256())


def _assert_san_rejected(
    ca_cert: x509.Certificate,
    ca_key: ec.EllipticCurvePrivateKey,
    ca_pem: str,
    *,
    runner_id: uuid.UUID,
    ws_id: uuid.UUID,
) -> None:
    other_ws_id = uuid.uuid4()
    other_runner_id = uuid.uuid4()

    no_san_leaf = _build_leaf_with_sans(ca_cert, ca_key, runner_id=runner_id, san_uris=None)
    with pytest.raises(CertVerificationError) as exc_no_san:
        verify_runner_client_cert_chain(
            no_san_leaf.public_bytes(serialization.Encoding.PEM).decode("ascii"),
            active_ca_cert_pem=ca_pem,
            expected_runner_id=runner_id,
            expected_fingerprint_sha256=no_san_leaf.fingerprint(hashes.SHA256()),
            expected_workspace_id=ws_id,
            expected_pool_slug="pool-a",
        )
    assert exc_no_san.value.code == "SAN_MISSING"

    empty_san_leaf = _build_leaf_with_sans(ca_cert, ca_key, runner_id=runner_id, san_uris=[])
    with pytest.raises(CertVerificationError) as exc_empty_uri:
        verify_runner_client_cert_chain(
            empty_san_leaf.public_bytes(serialization.Encoding.PEM).decode("ascii"),
            active_ca_cert_pem=ca_pem,
            expected_runner_id=runner_id,
            expected_fingerprint_sha256=empty_san_leaf.fingerprint(hashes.SHA256()),
            expected_workspace_id=ws_id,
        )
    assert exc_empty_uri.value.code == "SAN_MISSING"

    multi_leaf = _build_leaf_with_sans(
        ca_cert,
        ca_key,
        runner_id=runner_id,
        san_uris=[
            f"spiffe://kanban.internal/ws/{ws_id}/pool/pool-a/runner/{runner_id}",
            f"spiffe://kanban.internal/ws/{other_ws_id}/pool/pool-b/runner/{runner_id}",
        ],
    )
    with pytest.raises(CertVerificationError) as exc_multi:
        verify_runner_client_cert_chain(
            multi_leaf.public_bytes(serialization.Encoding.PEM).decode("ascii"),
            active_ca_cert_pem=ca_pem,
            expected_runner_id=runner_id,
            expected_fingerprint_sha256=multi_leaf.fingerprint(hashes.SHA256()),
        )
    assert exc_multi.value.code == "SAN_MISMATCH"

    bad_dom_leaf = _build_leaf_with_sans(
        ca_cert,
        ca_key,
        runner_id=runner_id,
        san_uris=[f"spiffe://evil.internal/ws/{ws_id}/pool/pool-a/runner/{runner_id}"],
    )
    with pytest.raises(CertVerificationError) as exc_bad_dom:
        verify_runner_client_cert_chain(
            bad_dom_leaf.public_bytes(serialization.Encoding.PEM).decode("ascii"),
            active_ca_cert_pem=ca_pem,
            expected_runner_id=runner_id,
            expected_fingerprint_sha256=bad_dom_leaf.fingerprint(hashes.SHA256()),
        )
    assert exc_bad_dom.value.code == "SAN_MISMATCH"

    for bad_san in (
        f"spiffe://kanban.internal/ws/{ws_id}/pool/pool-a/runner/{other_runner_id}",
        f"spiffe://kanban.internal/ws/{other_ws_id}/pool/pool-a/runner/{runner_id}",
        f"spiffe://kanban.internal/ws/{ws_id}/pool/pool-wrong/runner/{runner_id}",
    ):
        leaf = _build_leaf_with_sans(ca_cert, ca_key, runner_id=runner_id, san_uris=[bad_san])
        with pytest.raises(CertVerificationError) as exc_mismatch:
            verify_runner_client_cert_chain(
                leaf.public_bytes(serialization.Encoding.PEM).decode("ascii"),
                active_ca_cert_pem=ca_pem,
                expected_runner_id=runner_id,
                expected_fingerprint_sha256=leaf.fingerprint(hashes.SHA256()),
                expected_workspace_id=ws_id,
                expected_pool_slug="pool-a",
            )
        assert exc_mismatch.value.code == "SAN_MISMATCH"


def test_sec_runnr_011_case_1_positive_ca_serial_san_and_grace_rotation() -> None:
    """Case 1: Happy-path CA derivation, CRYP-01 compatibility, SPIFFE SAN, and grace window."""
    clear_runner_ca_cache()
    km = _make_km(0x41)
    ws_id = uuid.uuid4()
    runner_id = uuid.uuid4()
    pool_slug = "gpu-pool-alpha"

    ca_v1, key_v1 = derive_runner_ca(km, ws_id)
    ca_v1_repeat, _ = derive_runner_ca(km, ws_id)
    assert ca_v1.fingerprint(hashes.SHA256()) == ca_v1_repeat.fingerprint(hashes.SHA256())

    # CRYP-01 private scalar compatibility on default ca_version=1
    expected_seed = derive_subkey(km.master_kek, f"runner-ca/{ws_id}")
    expected_scalar = (int.from_bytes(expected_seed, "big") % (_SECP256R1_ORDER - 1)) + 1
    assert key_v1.private_numbers().private_value == expected_scalar

    # Versioned rotation produces distinct CA & previous grace PEM
    active_v2_pem, prev_v1_pem = derive_runner_ca_pems(km, ws_id, ca_version=2)
    assert prev_v1_pem is not None
    assert active_v2_pem != prev_v1_pem

    # Leaf signed by v1 verifies cleanly with expected workspace/pool/runner during v2 grace window
    runner_key = ec.generate_private_key(ec.SECP256R1())
    issued_v1 = validate_and_sign_csr(
        _generate_csr(runner_key),
        workspace_id=ws_id,
        pool_slug=pool_slug,
        runner_id=runner_id,
        key_material=km,
        ca_version=1,
    )
    verified = verify_runner_client_cert_chain(
        issued_v1.client_cert_pem,
        active_ca_cert_pem=active_v2_pem,
        previous_ca_cert_pem=prev_v1_pem,
        expected_runner_id=runner_id,
        expected_fingerprint_sha256=issued_v1.client_cert_sha256,
        expected_workspace_id=ws_id,
        expected_pool_slug=pool_slug,
    )
    assert verified.fingerprint(hashes.SHA256()) == issued_v1.client_cert_sha256


def test_sec_runnr_011_case_2_exploit_closure_serial_cache_and_spiffe_san() -> None:
    """Case 2: Serial hides ca_seed, _CA_CACHE hides KEK bytes, and SPIFFE SAN rejects abuse."""
    clear_runner_ca_cache()
    secret_kek = b"\xa5" * 16 + b"\x5a" * 16
    km = KeyMaterial(
        master_kek=secret_kek,
        auth_pepper=b"\x22" * 32,
        session_hmac_key=b"\x33" * 32,
        master_kek_kid="kek-prod-1",
    )

    # 1. Serial never exposes upper 128 bits of ca_seed or private scalar
    for i in range(1, 6):
        ws_id = uuid.uuid4()
        ca_cert, ca_key = derive_runner_ca(km, ws_id, ca_version=i)
        purpose = f"runner-ca/{ws_id}" if i == 1 else f"runner-ca/v{i}/{ws_id}"
        ca_seed = derive_subkey(km.master_kek, purpose)
        scalar_upper_128 = ca_key.private_numbers().private_value >> 128
        seed_upper_128 = int.from_bytes(ca_seed[:16], "big")
        assert ca_cert.serial_number != seed_upper_128
        assert ca_cert.serial_number != scalar_upper_128
        assert 0 < ca_cert.serial_number < (1 << 127)

    # 2. _CA_CACHE keys contain zero raw master_kek bytes
    assert len(_CA_CACHE) == 5
    for cache_key in _CA_CACHE:
        raw_parts: tuple[object, ...] = cache_key
        for part in raw_parts:
            assert not isinstance(part, (bytes, bytearray))
            assert secret_kek.hex() not in str(part)

    # 3. SPIFFE SAN rejections, parse errors, and legacy fallback coverage
    ws_id = uuid.uuid4()
    runner_id = uuid.uuid4()
    ca_cert, ca_key = derive_runner_ca(km, ws_id)
    ca_pem = ca_cert.public_bytes(serialization.Encoding.PEM).decode("ascii")
    _assert_san_rejected(ca_cert, ca_key, ca_pem, runner_id=runner_id, ws_id=ws_id)

    for raw_bad in (
        "-----BEGIN CERTIFICATE-----\ninvalid\n-----END CERTIFICATE-----",
        "not-valid-base64!!!",
        b"-----BEGIN CERTIFICATE-----\ninvalid\n-----END CERTIFICATE-----",
        b"not-valid-der-bytes",
    ):
        with pytest.raises(CertVerificationError) as exc_parse:
            pki._load_x509_cert(raw_bad)
        assert exc_parse.value.code == "CERT_PARSE_ERROR"

    # Empty URI list passes without expected_workspace_id/pool, supports b64 fp & naive now
    empty_san_leaf = _build_leaf_with_sans(ca_cert, ca_key, runner_id=runner_id, san_uris=[])
    naive_now = datetime.now(UTC).replace(tzinfo=None)
    b64_fp = base64.b64encode(empty_san_leaf.fingerprint(hashes.SHA256())).decode("ascii")
    verified_empty_uri = verify_runner_client_cert_chain(
        empty_san_leaf.public_bytes(serialization.Encoding.PEM).decode("ascii"),
        active_ca_cert_pem=ca_pem,
        expected_runner_id=runner_id,
        expected_fingerprint_sha256=b64_fp,
        now=naive_now,
    )
    assert verified_empty_uri.serial_number == empty_san_leaf.serial_number

    no_cn_key = ec.generate_private_key(ec.SECP256R1())
    now_utc = datetime.now(UTC)
    no_cn_leaf = (
        x509.CertificateBuilder()
        .subject_name(x509.Name([x509.NameAttribute(NameOID.ORGANIZATION_NAME, "no-cn")]))
        .issuer_name(ca_cert.subject)
        .public_key(no_cn_key.public_key())
        .serial_number(x509.random_serial_number())
        .not_valid_before(now_utc - timedelta(minutes=1))
        .not_valid_after(now_utc + timedelta(days=1))
        .sign(ca_key, hashes.SHA256())
    )
    with pytest.raises(CertVerificationError) as exc_no_cn:
        verify_runner_client_cert_chain(
            no_cn_leaf.public_bytes(serialization.Encoding.PEM).decode("ascii"),
            active_ca_cert_pem=ca_pem,
            expected_runner_id=runner_id,
            expected_fingerprint_sha256=no_cn_leaf.fingerprint(hashes.SHA256()),
        )
    assert exc_no_cn.value.code == "SUBJECT_MISMATCH"


def _assert_resolve_ca_version_variants(monkeypatch: pytest.MonkeyPatch) -> None:
    class _DummyState:
        def __init__(self, ver: object) -> None:
            self.runner_ca_version = ver

    class _DummyApp:
        def __init__(self, ver: object) -> None:
            self.state = _DummyState(ver)

    monkeypatch.setenv("KANBAN_MASTER_KEK", _b64(b"\x41" * 32))
    monkeypatch.setenv("KANBAN_AUTH_PEPPER", _b64(b"\x42" * 32))
    monkeypatch.setenv("KANBAN_SESSION_HMAC_KEY", _b64(b"\x43" * 32))
    monkeypatch.delenv("KANBAN_KEYRING_FILE", raising=False)
    monkeypatch.delenv("KANBAN_RUNNER_CA_VERSION", raising=False)
    assert _resolve_runner_ca_version(_DummyApp(ver=None)) == 1
    monkeypatch.setenv("KANBAN_RUNNER_CA_VERSION", "3")
    assert _resolve_runner_ca_version(_DummyApp(ver=None)) == 3
    monkeypatch.setenv("KANBAN_RUNNER_CA_VERSION", "not-a-number")
    assert _resolve_runner_ca_version(_DummyApp(ver=None)) == 1
    monkeypatch.setenv("KANBAN_RUNNER_CA_VERSION", "0")
    assert _resolve_runner_ca_version(_DummyApp(ver=None)) == 1
    monkeypatch.delenv("KANBAN_RUNNER_CA_VERSION", raising=False)
    assert _resolve_runner_ca_version(_DummyApp(ver=2)) == 2
    assert _resolve_runner_ca_version(_DummyApp(ver=True)) == 1


@pytest.mark.committed_db
@pytest.mark.asyncio
async def test_sec_runnr_011_case_3_env_and_ws_ca_rotation_parity(
    api_env: ApiEnv,
    make_user: Callable[..., Awaitable[SeededUser]],
    as_principal: Callable[..., httpx.AsyncClient],
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Case 3: Endpoint wires ca_version & previous_ca_cert_pem grace window cleanly."""
    _assert_resolve_ca_version_variants(monkeypatch)

    admin = await make_user("runnr011-admin", workspace_role="WORKSPACE_ADMIN")
    await _enroll_totp(api_env, admin.id)
    admin_client = as_principal(admin, aal_level=2)
    mint = await admin_client.post(
        "/api/v1/admin/agent-runners/enrollment-tokens",
        json={"pool_slug": "rot-pool", "ttl_seconds": 300},
    )
    assert mint.status_code == 201

    runner_key = ec.generate_private_key(ec.SECP256R1())
    api_env.resolver.principal = None
    enroll = await api_env.client.post(
        "/api/v1/agent-runners/enroll",
        json={
            "enrollment_token": mint.json()["enrollment_token"],
            "csr_pem": _generate_csr(runner_key),
            "hostname": "rot-node",
        },
    )
    assert enroll.status_code == 201
    data = enroll.json()
    runner_id = uuid.UUID(data["runner_id"])
    leaf_pem = str(data["client_cert_pem"])
    fp_hex = (
        x509.load_pem_x509_certificate(leaf_pem.encode("ascii")).fingerprint(hashes.SHA256()).hex()
    )
    app = cast("Any", api_env.client._transport).app
    orig_ca_ver = getattr(app.state, "runner_ca_version", None)
    try:
        app.state.runner_ca_version = 2
        ws_grace = _WsHarness(app, client_cert=leaf_pem)
        task = asyncio.create_task(remote_runner_websocket_endpoint(ws_grace.ws))
        assert (await ws_grace.receive_msg())["type"] == "websocket.accept"
        ch = ChallengeHelloFrame.model_validate_json((await ws_grace.receive_msg())["text"])
        pop_msg = f"kb-runner-pop-v1:{runner_id}:{ch.nonce}:{fp_hex}".encode()
        sig = runner_key.sign(pop_msg, ec.ECDSA(hashes.SHA256()))
        await ws_grace.send_text(ChallengeResponseFrame(signature_b64=_b64(sig)).model_dump_json())
        hello = json.dumps(
            {
                "type": "hello",
                "schema": "kb-runner-ws/v1",
                "runner_id": str(runner_id),
                "max_concurrency": 1,
            }
        )
        await ws_grace.send_text(hello)
        HelloAckFrame.model_validate_json((await ws_grace.receive_msg())["text"])
        await ws_grace.disconnect()
        await task

        # Rotating to v3 puts v1 outside grace window -> fails closed with 4401
        app.state.runner_ca_version = 3
        ws_expired_grace = _WsHarness(app, client_cert=leaf_pem)
        await remote_runner_websocket_endpoint(ws_expired_grace.ws)
        assert (await ws_expired_grace.receive_msg())["code"] == 4401
    finally:
        app.state.runner_ca_version = orig_ca_ver


def test_sec_runnr_011_case_4_lru_bounds_version_bounds_and_concurrency() -> None:
    """Case 4: Bounded LRU eviction (_MAX_CA_CACHE_ENTRIES=128), version bounds, concurrency."""
    clear_runner_ca_cache()
    km = _make_km(0x77)

    with pytest.raises(ValueError, match="ca_version must be between"):
        derive_runner_ca(km, uuid.uuid4(), ca_version=0)
    with pytest.raises(ValueError, match="ca_version must be between"):
        derive_runner_ca(km, uuid.uuid4(), ca_version=_MAX_CA_VERSION + 1)

    _, no_prev = derive_runner_ca_pems(km, uuid.uuid4(), ca_version=1, include_previous=True)
    assert no_prev is None

    first_ws = uuid.uuid4()
    derive_runner_ca(km, first_ws)
    second_ws = uuid.uuid4()
    derive_runner_ca(km, second_ws)

    # Touch first_ws again so second_ws becomes the LRU entry, then overflow cache
    derive_runner_ca(km, first_ws)
    for _ in range(_MAX_CA_CACHE_ENTRIES + 10):
        derive_runner_ca(km, uuid.uuid4())

    assert len(_CA_CACHE) == _MAX_CA_CACHE_ENTRIES
    cached_workspaces = {key[3] for key in _CA_CACHE}
    assert second_ws not in cached_workspaces

    shared_ws = uuid.uuid4()
    with ThreadPoolExecutor(max_workers=8) as pool:
        results = list(
            pool.map(lambda _idx: derive_runner_ca(km, shared_ws)[0].serial_number, range(24))
        )
    assert len(set(results)) == 1
    assert len(pki._CA_CACHE) <= _MAX_CA_CACHE_ENTRIES
