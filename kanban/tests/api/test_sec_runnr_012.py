# Copyright 2026 Kanban Platform Contributors
# Apache-2.0 License. See LICENSE for details.
"""Feature security tests for KAN-800 / SEC-RUNNR-012 (Enrollment Bounds & DoS)."""

from __future__ import annotations

import uuid
from typing import TYPE_CHECKING

import pytest
from cryptography import x509
from cryptography.hazmat.primitives import hashes, serialization
from cryptography.hazmat.primitives.asymmetric import ec, rsa
from cryptography.x509.oid import NameOID
from pydantic import ValidationError

from kanban.api.v1.remote_runners import (
    _MAX_CAPABILITIES_BYTES,
    _MAX_CSR_PEM_CHARS,
    _MAX_ENROLL_TOKEN_CHARS,
    EnrollRunnerRequest,
)
from kanban.runners.pki import (
    _MAX_CSR_PEM_BYTES,
    _MAX_RSA_KEY_SIZE,
    _MIN_RSA_KEY_SIZE,
    CsrValidationError,
    validate_and_sign_csr,
)
from kanban.security.keys import KeyMaterial
from kanban.tests.api.test_sec_runnr_013 import _enroll_totp

if TYPE_CHECKING:
    from collections.abc import Awaitable, Callable

    import httpx

    from kanban.tests.api.conftest import ApiEnv, SeededUser


@pytest.fixture(autouse=True)
def _setup_test_keys(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.delenv("KANBAN_KEYRING_FILE", raising=False)
    monkeypatch.setenv("KANBAN_MASTER_KEK", "QUFBQUFBQUFBQUFBQUFBQUFBQUFBQUFBQUFBQUFBQUE")
    monkeypatch.setenv("KANBAN_AUTH_PEPPER", "QkJCQkJCQkJCQkJCQkJCQkJCQkJCQkJCQkJCQkJCQkI")
    monkeypatch.setenv("KANBAN_SESSION_HMAC_KEY", "Q0NDQ0NDQ0NDQ0NDQ0NDQ0NDQ0NDQ0NDQ0NDQ0NDQ0M")


def _km() -> KeyMaterial:
    return KeyMaterial(
        master_kek=b"\x41" * 32,
        auth_pepper=b"\x42" * 32,
        session_hmac_key=b"\x43" * 32,
    )


def _csr_for_key(
    key: ec.EllipticCurvePrivateKey | rsa.RSAPrivateKey,
    cn: str = "runner-012",
) -> str:
    csr = (
        x509.CertificateSigningRequestBuilder()
        .subject_name(x509.Name([x509.NameAttribute(NameOID.COMMON_NAME, cn)]))
        .sign(key, hashes.SHA256())
    )
    return csr.public_bytes(serialization.Encoding.PEM).decode("ascii")


@pytest.mark.committed_db
@pytest.mark.asyncio
async def test_sec_runnr_012_case_1_positive_4096_rsa_and_bounded_enrollment(
    api_env: ApiEnv,
    make_user: Callable[..., Awaitable[SeededUser]],
    as_principal: Callable[..., httpx.AsyncClient],
) -> None:
    """Case 1: Authorized 4096-bit RSA & normal capabilities enroll with 201 and burn token."""
    admin = await make_user("rnr012-admin-1", workspace_role="WORKSPACE_ADMIN")
    await _enroll_totp(api_env, admin.id)
    admin_client = as_principal(admin, aal_level=2)
    mint = await admin_client.post(
        "/api/v1/admin/agent-runners/enrollment-tokens",
        json={"pool_slug": "rnr012-pool", "ttl_seconds": 300},
    )
    assert mint.status_code == 201
    token = mint.json()["enrollment_token"]

    rsa_4096 = rsa.generate_private_key(public_exponent=65537, key_size=_MAX_RSA_KEY_SIZE)
    csr_4096 = _csr_for_key(rsa_4096, cn="rsa-4096-ok")

    api_env.resolver.principal = None
    enroll = await api_env.client.post(
        "/api/v1/agent-runners/enroll",
        json={
            "enrollment_token": token,
            "csr_pem": csr_4096,
            "hostname": "rsa-4096-node",
            "capabilities": {"os": "linux", "arch": "x86_64", "slots": 4},
        },
    )
    assert enroll.status_code == 201
    body = enroll.json()
    assert body["wss_url"] == "/api/v1/agent-runners/ws"
    assert "BEGIN CERTIFICATE" in body["client_cert_pem"]

    # Token is single-use and burned after successful enrollment
    replay = await api_env.client.post(
        "/api/v1/agent-runners/enroll",
        json={"enrollment_token": token, "csr_pem": csr_4096, "hostname": "replay"},
    )
    assert replay.status_code == 401
    assert replay.json()["code"] == "ENROLLMENT_TOKEN_INVALID"


@pytest.mark.committed_db
@pytest.mark.asyncio
async def test_sec_runnr_012_case_2_exploit_closure_non_ascii_oversized_and_rsa_cap(
    api_env: ApiEnv,
    make_user: Callable[..., Awaitable[SeededUser]],
    as_principal: Callable[..., httpx.AsyncClient],
) -> None:
    """Case 2: Reject non-ASCII/blank tokens (401), oversized fields (422), and RSA>4096 bits."""
    ec_key = ec.generate_private_key(ec.SECP256R1())
    valid_csr = _csr_for_key(ec_key)

    api_env.resolver.principal = None

    # 1. Non-ASCII and whitespace-only tokens fail cleanly with 401 (never 500 UnicodeEncodeError)
    for bad_token in ("kb_rnr_enroll_\u2603\u2764", "   \t\n  "):
        resp = await api_env.client.post(
            "/api/v1/agent-runners/enroll",
            json={"enrollment_token": bad_token, "csr_pem": valid_csr, "hostname": "node-a"},
        )
        assert resp.status_code == 401
        assert resp.json()["code"] == "ENROLLMENT_TOKEN_INVALID"

    # 2. Oversized enrollment_token (>128), csr_pem (>16384), and capabilities (>16384B) -> 422
    resp_tok_big = await api_env.client.post(
        "/api/v1/agent-runners/enroll",
        json={
            "enrollment_token": "a" * (_MAX_ENROLL_TOKEN_CHARS + 1),
            "csr_pem": valid_csr,
            "hostname": "node-b",
        },
    )
    assert resp_tok_big.status_code == 422

    resp_csr_big = await api_env.client.post(
        "/api/v1/agent-runners/enroll",
        json={
            "enrollment_token": "kb_rnr_enroll_abc",
            "csr_pem": "X" * (_MAX_CSR_PEM_CHARS + 1),
            "hostname": "node-c",
        },
    )
    assert resp_csr_big.status_code == 422

    resp_caps_big = await api_env.client.post(
        "/api/v1/agent-runners/enroll",
        json={
            "enrollment_token": "kb_rnr_enroll_abc",
            "csr_pem": valid_csr,
            "hostname": "node-d",
            "capabilities": {"blob": "B" * (_MAX_CAPABILITIES_BYTES + 1)},
        },
    )
    assert resp_caps_big.status_code == 422

    # 3. Direct unit checks: oversized RSA > 4096 bits, lone surrogate, and oversized CSR PEM
    rsa_4608 = rsa.generate_private_key(public_exponent=65537, key_size=4608)
    csr_4608 = _csr_for_key(rsa_4608, cn="rsa-too-big")
    with pytest.raises(CsrValidationError) as exc_rsa:
        validate_and_sign_csr(
            csr_4608,
            workspace_id=uuid.uuid4(),
            pool_slug="pool-a",
            runner_id=uuid.uuid4(),
            key_material=_km(),
        )
    assert exc_rsa.value.code == "CSR_INVALID"
    assert str(_MAX_RSA_KEY_SIZE) in exc_rsa.value.detail

    # Over endpoint limit with valid admin token returns 422 CSR_INVALID
    admin = await make_user("rnr012-admin-2", workspace_role="WORKSPACE_ADMIN")
    await _enroll_totp(api_env, admin.id)
    mint = await as_principal(admin, aal_level=2).post(
        "/api/v1/admin/agent-runners/enrollment-tokens",
        json={"pool_slug": "rnr012-rsa-pool", "ttl_seconds": 300},
    )
    assert mint.status_code == 201
    api_env.resolver.principal = None
    resp_rsa_4608 = await api_env.client.post(
        "/api/v1/agent-runners/enroll",
        json={
            "enrollment_token": mint.json()["enrollment_token"],
            "csr_pem": csr_4608,
            "hostname": "rsa-4608-node",
        },
    )
    assert resp_rsa_4608.status_code == 422
    assert resp_rsa_4608.json()["code"] == "CSR_INVALID"

    replay_after_4608 = await api_env.client.post(
        "/api/v1/agent-runners/enroll",
        json={
            "enrollment_token": mint.json()["enrollment_token"],
            "csr_pem": valid_csr,
            "hostname": "replay-after-4608",
        },
    )
    assert replay_after_4608.status_code == 401
    assert replay_after_4608.json()["code"] == "ENROLLMENT_TOKEN_INVALID"


@pytest.mark.committed_db
@pytest.mark.asyncio
async def test_sec_runnr_012_failed_csr_burns_single_use_token_irreversibly(
    api_env: ApiEnv,
    make_user: Callable[..., Awaitable[SeededUser]],
    as_principal: Callable[..., httpx.AsyncClient],
) -> None:
    """Failed CSR validation burns the single-use enrollment token in an independent tx."""
    admin = await make_user("rnr012-admin-burn", workspace_role="WORKSPACE_ADMIN")
    await _enroll_totp(api_env, admin.id)
    mint = await as_principal(admin, aal_level=2).post(
        "/api/v1/admin/agent-runners/enrollment-tokens",
        json={"pool_slug": "rnr012-burn-pool", "ttl_seconds": 300},
    )
    assert mint.status_code == 201
    token = mint.json()["enrollment_token"]

    ec_key = ec.generate_private_key(ec.SECP256R1())
    ca_csr = (
        x509.CertificateSigningRequestBuilder()
        .subject_name(x509.Name([x509.NameAttribute(NameOID.COMMON_NAME, "fake-ca-012")]))
        .add_extension(x509.BasicConstraints(ca=True, path_length=None), critical=True)
        .sign(ec_key, hashes.SHA256())
        .public_bytes(serialization.Encoding.PEM)
        .decode("ascii")
    )

    api_env.resolver.principal = None
    resp_bad = await api_env.client.post(
        "/api/v1/agent-runners/enroll",
        json={
            "enrollment_token": token,
            "csr_pem": ca_csr,
            "hostname": "bad-ca-node",
        },
    )
    assert resp_bad.status_code == 422
    assert resp_bad.json()["code"] == "CSR_INVALID"

    valid_csr = _csr_for_key(ec_key, cn="valid-replay-node")
    resp_replay = await api_env.client.post(
        "/api/v1/agent-runners/enroll",
        json={
            "enrollment_token": token,
            "csr_pem": valid_csr,
            "hostname": "valid-replay-node",
        },
    )
    assert resp_replay.status_code == 401
    assert resp_replay.json()["code"] == "ENROLLMENT_TOKEN_INVALID"


def test_sec_runnr_012_case_3_and_4_schema_and_csr_boundary_limits() -> None:
    """Case 3 & 4: Exact Pydantic schema limits, NaN rejection, lone surrogates, and CSR size."""
    ec_key = ec.generate_private_key(ec.SECP256R1())
    valid_csr = _csr_for_key(ec_key)

    # Exact max_length bounds succeed at schema validation level
    exact_caps = {"pad": "x" * (_MAX_CAPABILITIES_BYTES - len('{"pad":""}'))}
    req_ok = EnrollRunnerRequest(
        enrollment_token="t" * _MAX_ENROLL_TOKEN_CHARS,
        csr_pem=valid_csr,
        hostname="h" * 253,
        capabilities=exact_caps,
    )
    assert len(req_ok.enrollment_token) == _MAX_ENROLL_TOKEN_CHARS

    sample_tok = "t" * 8
    # Exceeding capabilities serialized JSON by 1 byte fails ValidationError
    with pytest.raises(ValidationError):
        EnrollRunnerRequest(
            enrollment_token=sample_tok,
            csr_pem=valid_csr,
            hostname="host",
            capabilities={"pad": "x" * (_MAX_CAPABILITIES_BYTES - len('{"pad":""}') + 1)},
        )

    # Non-JSON / NaN values inside capabilities fail ValidationError fail-closed
    with pytest.raises(ValidationError):
        EnrollRunnerRequest(
            enrollment_token=sample_tok,
            csr_pem=valid_csr,
            hostname="host",
            capabilities={"bad": float("nan")},
        )

    # Direct pki CSR bounds: empty, lone surrogate, >16 KiB, and RSA <3072
    for bad_csr in ("", "-----BEGIN-----\ud800", "A" * (_MAX_CSR_PEM_BYTES + 1)):
        with pytest.raises(CsrValidationError) as exc_csr:
            validate_and_sign_csr(
                bad_csr,
                workspace_id=uuid.uuid4(),
                pool_slug="pool-a",
                runner_id=uuid.uuid4(),
                key_material=_km(),
            )
        assert exc_csr.value.code == "CSR_INVALID"

    rsa_2048 = rsa.generate_private_key(public_exponent=65537, key_size=2048)
    with pytest.raises(CsrValidationError) as exc_small:
        validate_and_sign_csr(
            _csr_for_key(rsa_2048),
            workspace_id=uuid.uuid4(),
            pool_slug="pool-a",
            runner_id=uuid.uuid4(),
            key_material=_km(),
        )
    assert exc_small.value.code == "CSR_INVALID"
    assert str(_MIN_RSA_KEY_SIZE) in exc_small.value.detail
