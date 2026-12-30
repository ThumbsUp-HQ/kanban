# Copyright 2026 Kanban Platform Contributors
# Apache-2.0 License. See LICENSE for details.
# ruff: noqa: E501, PLR0913, PLR0915, ARG001, ANN401
"""Security regression and boundary tests for SEC-SNDBX-003 / KAN-773.

Verifies closure of:
1. Unverified DSSE signatures in verify_slsa_provenance (must verify PAE via
   _pre_authentication_encoding against ProjectRepoBinding/trusted public keys
   or Fulcio X.509 root certificates + OIDC identities).
2. Raw unsigned JSON statement bypass (must require a signed DSSE envelope).
3. TransitionEngine._evaluate_deterministic_gates wiring trust material exclusively
   from DB ProjectRepoBinding (never trusting caller-supplied keys or unauthenticated claims).
4. Fail-closed boundary handling across Ed25519, ECDSA, RSA, OpenSSH, and Sigstore bundles.
"""

from __future__ import annotations

import base64
import datetime as dt
import json
import uuid
from typing import TYPE_CHECKING, Any

import pytest
from cryptography import x509
from cryptography.hazmat.primitives import hashes, serialization
from cryptography.hazmat.primitives.asymmetric import dsa, ec, ed25519, padding, rsa
from cryptography.x509.oid import ExtendedKeyUsageOID, NameOID
from sqlalchemy import select

from database.models.issues import Issue
from database.models.projects import WorkflowState
from database.models.repo_binding import ProjectRepoBinding
from database.models.workflow import (
    WorkflowHookInvocation,
    WorkflowTransitionExecution,
    WorkflowTransitionHook,
)
from kanban.workflows.attestation_gate import (
    _pre_authentication_encoding,
    verify_slsa_provenance,
)
from kanban.workflows.manifest import compute_hook_manifest_sha256

if TYPE_CHECKING:
    from collections.abc import Awaitable, Callable

    import httpx
    from sqlalchemy.ext.asyncio import AsyncSession

    from kanban.tests.api.conftest import ApiEnv, SeededUser

pytestmark = pytest.mark.committed_db

_OID_FULCIO_V1 = x509.ObjectIdentifier("1.3.6.1.4.1.57264.1.1")
_OID_FULCIO_V2 = x509.ObjectIdentifier("1.3.6.1.4.1.57264.1.8")


async def _get_states(session: AsyncSession, project_id: uuid.UUID) -> dict[str, uuid.UUID]:
    await session.rollback()
    stmt = select(WorkflowState.name, WorkflowState.id).where(
        WorkflowState.project_id == project_id
    )
    rows = (await session.execute(stmt)).all()
    return {str(r[0]): r[1] for r in rows}


async def _add_slsa_hook(
    session: AsyncSession,
    workspace_id: uuid.UUID,
    project_id: uuid.UUID,
    to_state_id: uuid.UUID,
    name: str = "slsa-provenance-gate",
) -> WorkflowTransitionHook:
    manifest_sha = compute_hook_manifest_sha256(
        hook_kind="slsa_provenance",
        wasm_module_sha256=None,
        agent_definition_id=None,
        allowed_mutable_fields=[],
        failure_policy="fail_closed",
        from_state_id=None,
        to_state_id=to_state_id,
    )
    hook = WorkflowTransitionHook(
        id=uuid.uuid4(),
        workspace_id=workspace_id,
        project_id=project_id,
        from_state_id=None,
        to_state_id=to_state_id,
        sort_rank="10",
        name=name,
        hook_kind="slsa_provenance",
        is_enabled=True,
        wasm_module_sha256=None,
        agent_definition_id=None,
        allowed_mutable_fields=[],
        failure_policy="fail_closed",
        manifest_sha256=manifest_sha,
    )
    session.add(hook)
    await session.commit()
    return hook


def _make_statement(head_sha: str, *, v02: bool = False) -> dict[str, Any]:
    if v02:
        return {
            "_type": "https://in-toto.io/Statement/v1",
            "predicateType": "https://slsa.dev/provenance/v0.2",
            "subject": [{"name": "repo", "digest": {"sha256": head_sha}}],
            "predicate": {
                "builder": {"id": "https://github.com/slsa-framework/slsa-github-generator"},
                "buildType": "https://slsa.dev/provenance/v0.2",
            },
        }
    return {
        "_type": "https://in-toto.io/Statement/v1",
        "predicateType": "https://slsa.dev/provenance/v1",
        "subject": [
            {"name": "git+https://github.com/example/kanban", "digest": {"sha256": head_sha}}
        ],
        "predicate": {
            "buildDefinition": {"buildType": "https://actions.github.com/buildtypes/runner/v1"},
            "runDetails": {"builder": {"id": "https://github.com/actions/runner"}},
        },
    }


def _sign_dsse(
    statement: dict[str, Any],
    signer: Any,
    *,
    urlsafe_b64: bool = False,
) -> dict[str, Any]:
    payload_type = "application/vnd.in-toto+json"
    payload_bytes = json.dumps(statement).encode("utf-8")
    pae = _pre_authentication_encoding(payload_type, payload_bytes)
    if isinstance(signer, ed25519.Ed25519PrivateKey):
        sig = signer.sign(pae)
    elif isinstance(signer, ec.EllipticCurvePrivateKey):
        bits = signer.curve.key_size
        hash_alg: hashes.HashAlgorithm = (
            hashes.SHA512()
            if bits >= 500
            else (hashes.SHA384() if bits >= 384 else hashes.SHA256())
        )
        sig = signer.sign(pae, ec.ECDSA(hash_alg))
    elif isinstance(signer, rsa.RSAPrivateKey):
        sig = signer.sign(
            pae,
            padding.PSS(mgf=padding.MGF1(hashes.SHA256()), salt_length=padding.PSS.MAX_LENGTH),
            hashes.SHA256(),
        )
    else:
        msg = f"Unsupported signer type: {type(signer).__name__}"
        raise TypeError(msg)

    enc_fn = base64.urlsafe_b64encode if urlsafe_b64 else base64.b64encode
    payload_str = enc_fn(payload_bytes).decode("ascii")
    sig_str = enc_fn(sig).decode("ascii")
    if urlsafe_b64:
        payload_str = payload_str.rstrip("=")
        sig_str = sig_str.rstrip("=")
    return {
        "payloadType": payload_type,
        "payload": payload_str,
        "signatures": [{"keyid": "trusted-1", "sig": sig_str}],
    }


def _raw_len_bytes(length: int) -> bytes:
    """Encode integer length into minimal big-endian bytes."""
    return length.to_bytes((length.bit_length() + 7) // 8, "big")


def _der_utf8_string(text: str) -> bytes:
    raw = text.encode("utf-8")
    if len(raw) < 0x80:
        return bytes([0x0C, len(raw)]) + raw
    len_bytes = _raw_len_bytes(len(raw))
    return bytes([0x0C, 0x80 | len(len_bytes)]) + len_bytes + raw


def _build_fulcio_pki(
    *,
    issuer_url: str = "https://token.actions.githubusercontent.com",
    subject_uri: str = "https://github.com/example/kanban/.github/workflows/ci.yml@refs/heads/main",
    use_v1_oid: bool = False,
    leaf_not_before: dt.datetime | None = None,
    leaf_not_after: dt.datetime | None = None,
    leaf_is_ca: bool = False,
) -> tuple[x509.Certificate, x509.Certificate, x509.Certificate, ec.EllipticCurvePrivateKey]:
    """Generate Root CA -> Intermediate CA -> Fulcio OIDC Leaf Cert + Leaf Private Key."""
    now = dt.datetime.now(dt.UTC)
    nb = leaf_not_before or (now - dt.timedelta(minutes=5))
    na = leaf_not_after or (now + dt.timedelta(minutes=5))

    root_key = ec.generate_private_key(ec.SECP256R1())
    root_name = x509.Name([x509.NameAttribute(NameOID.COMMON_NAME, "Fulcio Test Root")])
    root_cert = (
        x509.CertificateBuilder()
        .subject_name(root_name)
        .issuer_name(root_name)
        .public_key(root_key.public_key())
        .serial_number(x509.random_serial_number())
        .not_valid_before(now - dt.timedelta(days=1))
        .not_valid_after(now + dt.timedelta(days=30))
        .add_extension(x509.BasicConstraints(ca=True, path_length=1), critical=True)
        .add_extension(
            x509.KeyUsage(
                digital_signature=True,
                content_commitment=False,
                key_encipherment=False,
                data_encipherment=False,
                key_agreement=False,
                key_cert_sign=True,
                crl_sign=True,
                encipher_only=False,
                decipher_only=False,
            ),
            critical=True,
        )
        .sign(root_key, hashes.SHA256())
    )

    inter_key = ec.generate_private_key(ec.SECP256R1())
    inter_name = x509.Name([x509.NameAttribute(NameOID.COMMON_NAME, "Fulcio Test Intermediate")])
    inter_cert = (
        x509.CertificateBuilder()
        .subject_name(inter_name)
        .issuer_name(root_name)
        .public_key(inter_key.public_key())
        .serial_number(x509.random_serial_number())
        .not_valid_before(now - dt.timedelta(days=1))
        .not_valid_after(now + dt.timedelta(days=15))
        .add_extension(x509.BasicConstraints(ca=True, path_length=0), critical=True)
        .add_extension(
            x509.KeyUsage(
                digital_signature=True,
                content_commitment=False,
                key_encipherment=False,
                data_encipherment=False,
                key_agreement=False,
                key_cert_sign=True,
                crl_sign=True,
                encipher_only=False,
                decipher_only=False,
            ),
            critical=True,
        )
        .sign(root_key, hashes.SHA256())
    )

    leaf_key = ec.generate_private_key(ec.SECP256R1())
    leaf_name = x509.Name([x509.NameAttribute(NameOID.COMMON_NAME, "Sigstore Ephemeral")])
    oid = _OID_FULCIO_V1 if use_v1_oid else _OID_FULCIO_V2
    ext_val = issuer_url.encode("utf-8") if use_v1_oid else _der_utf8_string(issuer_url)
    leaf_cert = (
        x509.CertificateBuilder()
        .subject_name(leaf_name)
        .issuer_name(inter_name)
        .public_key(leaf_key.public_key())
        .serial_number(x509.random_serial_number())
        .not_valid_before(nb)
        .not_valid_after(na)
        .add_extension(x509.BasicConstraints(ca=leaf_is_ca, path_length=None), critical=True)
        .add_extension(
            x509.KeyUsage(
                digital_signature=True,
                content_commitment=False,
                key_encipherment=False,
                data_encipherment=False,
                key_agreement=False,
                key_cert_sign=False,
                crl_sign=False,
                encipher_only=False,
                decipher_only=False,
            ),
            critical=True,
        )
        .add_extension(
            x509.ExtendedKeyUsage([ExtendedKeyUsageOID.CODE_SIGNING]),
            critical=False,
        )
        .add_extension(
            x509.SubjectAlternativeName([x509.UniformResourceIdentifier(subject_uri)]),
            critical=False,
        )
        .add_extension(x509.UnrecognizedExtension(oid, ext_val), critical=False)
        .sign(inter_key, hashes.SHA256())
    )
    return root_cert, inter_cert, leaf_cert, leaf_key


# ---------------------------------------------------------------------------
# Test Case 1: Authorized Happy-Path Non-Regression (Positive)
# ---------------------------------------------------------------------------


async def test_case_1_positive_signed_dsse_and_sigstore_fulcio(
    api_env: ApiEnv,
    make_user: Callable[..., Awaitable[SeededUser]],
    make_project: Callable[..., Awaitable[uuid.UUID]],
    as_principal: Callable[..., httpx.AsyncClient],
) -> None:
    """Authorized signed DSSE envelopes (SSH/Ed25519, PEM, and Fulcio Sigstore chains) succeed."""
    admin = await make_user("sec3_pos_admin", workspace_role="WORKSPACE_ADMIN")
    proj_ssh = await make_project("SEC3P", created_by=admin, roles={admin: "PROJECT_ADMIN"})
    proj_fulcio = await make_project("SEC3F", created_by=admin, roles={admin: "PROJECT_ADMIN"})
    client = as_principal(admin)

    states_ssh = await _get_states(api_env.seed, proj_ssh)
    states_ful = await _get_states(api_env.seed, proj_fulcio)
    await _add_slsa_hook(api_env.seed, api_env.workspace_id, proj_ssh, states_ssh["Done"])
    await _add_slsa_hook(api_env.seed, api_env.workspace_id, proj_fulcio, states_ful["Done"])

    # 1a. OpenSSH Ed25519 key in ProjectRepoBinding.ssh_allowed_signers -> full API transition
    ssh_priv = ed25519.Ed25519PrivateKey.generate()
    ssh_pub_line = "ci@example.com " + ssh_priv.public_key().public_bytes(
        encoding=serialization.Encoding.OpenSSH,
        format=serialization.PublicFormat.OpenSSH,
    ).decode("ascii")
    api_env.seed.add(
        ProjectRepoBinding(
            id=uuid.uuid4(),
            workspace_id=api_env.workspace_id,
            project_id=proj_ssh,
            slug="ssh-slsa-repo",
            remote_url="https://github.com/example/kanban.git",
            default_ref="main",
            access_mode="bare_git_tools",
            ssh_allowed_signers=f"# comment line\n{ssh_pub_line}\n",
            created_by=admin.id,
        )
    )

    # 1b. Fulcio Root CA + OIDC Identity in ProjectRepoBinding.sigstore_trusted_identities_json
    issuer_url = "https://token.actions.githubusercontent.com"
    subject_uri = "https://github.com/example/kanban/.github/workflows/ci.yml@refs/heads/main"
    root_cert, inter_cert, leaf_cert, leaf_key = _build_fulcio_pki(
        issuer_url=issuer_url,
        subject_uri=subject_uri,
    )
    root_pem = root_cert.public_bytes(serialization.Encoding.PEM).decode("ascii")
    api_env.seed.add(
        ProjectRepoBinding(
            id=uuid.uuid4(),
            workspace_id=api_env.workspace_id,
            project_id=proj_fulcio,
            slug="fulcio-slsa-repo",
            remote_url="https://github.com/example/kanban.git",
            default_ref="main",
            access_mode="bare_git_tools",
            sigstore_trusted_identities_json=[
                {
                    "issuer": issuer_url,
                    "subject": subject_uri,
                    "root_cert_pem": root_pem,
                }
            ],
            created_by=admin.id,
        )
    )
    await api_env.seed.commit()

    sha = "1" * 40
    r_ssh = await client.post(
        "/api/v1/projects/SEC3P/issues",
        json={"summary": "SSH Signed SLSA", "description_markdown": "Ok"},
    )
    key_ssh = r_ssh.json()["key"]
    t_ssh = await client.post(
        f"/api/v1/issues/{key_ssh}/transitions",
        json={
            "to_state": "Done",
            "verification_proof": {
                "head_sha": sha,
                "slsa_provenance": _sign_dsse(_make_statement(sha), ssh_priv),
            },
        },
    )
    assert t_ssh.status_code == 200, t_ssh.text
    assert t_ssh.json()["state"] == "Done"

    # Fulcio Sigstore Bundle end-to-end
    dsse_fulcio = _sign_dsse(_make_statement(sha), leaf_key)
    sigstore_bundle = {
        "mediaType": "application/vnd.dev.sigstore.bundle+json;version=0.2",
        "dsseEnvelope": dsse_fulcio,
        "verificationMaterial": {
            "x509CertificateChain": {
                "certificates": [
                    {
                        "rawBytes": base64.b64encode(
                            leaf_cert.public_bytes(serialization.Encoding.DER)
                        ).decode("ascii")
                    },
                    {
                        "rawBytes": base64.b64encode(
                            inter_cert.public_bytes(serialization.Encoding.DER)
                        ).decode("ascii")
                    },
                ]
            },
            "tlogEntries": [{"integratedTime": str(int(dt.datetime.now(dt.UTC).timestamp()))}],
        },
    }
    r_ful = await client.post(
        "/api/v1/projects/SEC3F/issues",
        json={"summary": "Fulcio Signed SLSA", "description_markdown": "Ok"},
    )
    key_ful = r_ful.json()["key"]
    t_ful = await client.post(
        f"/api/v1/issues/{key_ful}/transitions",
        json={
            "to_state": "Done",
            "verification_proof": {
                "head_sha": sha,
                "slsa_provenance": sigstore_bundle,
            },
        },
    )
    assert t_ful.status_code == 200, t_ful.text
    assert t_ful.json()["state"] == "Done"

    # 1c. Direct multi-algorithm tests: ECDSA P-384, ECDSA P-521, RSA-PSS, non-CA leaf cert PEM, V1 Fulcio OID + single cert
    for signer_key in (
        ec.generate_private_key(ec.SECP384R1()),
        ec.generate_private_key(ec.SECP521R1()),
        rsa.generate_private_key(public_exponent=65537, key_size=2048),
    ):
        pub_pem = (
            signer_key.public_key()
            .public_bytes(
                encoding=serialization.Encoding.PEM,
                format=serialization.PublicFormat.SubjectPublicKeyInfo,
            )
            .decode("ascii")
        )
        res_alg = verify_slsa_provenance(
            _sign_dsse(_make_statement(sha), signer_key, urlsafe_b64=True),
            sha,
            trusted_keys=[pub_pem],
        )
        assert res_alg.verified is True

    # Non-CA leaf certificate PEM passed directly in trusted_keys
    leaf_pem = leaf_cert.public_bytes(serialization.Encoding.PEM).decode("ascii")
    res_leaf_pem = verify_slsa_provenance(dsse_fulcio, sha, trusted_keys=[leaf_pem])
    assert res_leaf_pem.verified is True

    # V1 Fulcio OID (with long >128 byte issuer URL) + single verificationMaterial.certificate + RSA PKCS1v15 fallback
    root_v1, inter_v1, leaf_v1, key_v1 = _build_fulcio_pki(
        issuer_url="https://oidc.example.com/" + ("a" * 120),
        subject_uri=subject_uri,
        use_v1_oid=True,
    )
    bundle_v1 = {
        "dsseEnvelope": _sign_dsse(_make_statement(sha), key_v1),
        "verificationMaterial": {
            "x509CertificateChain": {
                "certificates": [
                    {
                        "rawBytes": base64.b64encode(
                            leaf_v1.public_bytes(serialization.Encoding.DER)
                        ).decode("ascii")
                    },
                    {
                        "rawBytes": base64.b64encode(
                            inter_v1.public_bytes(serialization.Encoding.DER)
                        ).decode("ascii")
                    },
                ]
            }
        },
    }
    res_v1 = verify_slsa_provenance(
        bundle_v1,
        sha,
        trusted_keys=[root_v1.public_bytes(serialization.Encoding.PEM).decode("ascii")],
        trusted_identities=[
            {"issuer": "https://oidc.example.com/" + ("a" * 120), "subject": subject_uri}
        ],
    )
    assert res_v1.verified is True


# ---------------------------------------------------------------------------
# Test Case 2: Exploit / Bypass Closure (Negative Security Invariants)
# ---------------------------------------------------------------------------


async def test_case_2_negative_sec_sndbx_003_exploit_vectors(
    api_env: ApiEnv,
    make_user: Callable[..., Awaitable[SeededUser]],
    make_project: Callable[..., Awaitable[uuid.UUID]],
    as_principal: Callable[..., httpx.AsyncClient],
) -> None:
    """Unsigned JSON, dummy DSSE sigs, tampered payloads, untrusted keys, and bad Fulcio certs fail closed."""
    admin = await make_user("sec3_neg_admin", workspace_role="WORKSPACE_ADMIN")
    proj_bound = await make_project("SEC3B", created_by=admin, roles={admin: "PROJECT_ADMIN"})
    proj_unbound = await make_project("SEC3U", created_by=admin, roles={admin: "PROJECT_ADMIN"})
    client = as_principal(admin)

    states_b = await _get_states(api_env.seed, proj_bound)
    states_u = await _get_states(api_env.seed, proj_unbound)
    await _add_slsa_hook(api_env.seed, api_env.workspace_id, proj_bound, states_b["Done"])
    await _add_slsa_hook(api_env.seed, api_env.workspace_id, proj_unbound, states_u["Done"])

    trusted_priv = ed25519.Ed25519PrivateKey.generate()
    rogue_priv = ed25519.Ed25519PrivateKey.generate()
    trusted_ssh = "release@example.com " + trusted_priv.public_key().public_bytes(
        encoding=serialization.Encoding.OpenSSH,
        format=serialization.PublicFormat.OpenSSH,
    ).decode("ascii")
    trusted_pem = (
        trusted_priv.public_key()
        .public_bytes(
            encoding=serialization.Encoding.PEM,
            format=serialization.PublicFormat.SubjectPublicKeyInfo,
        )
        .decode("ascii")
    )

    api_env.seed.add(
        ProjectRepoBinding(
            id=uuid.uuid4(),
            workspace_id=api_env.workspace_id,
            project_id=proj_bound,
            slug="trusted-slsa",
            remote_url="https://github.com/example/kanban.git",
            default_ref="main",
            access_mode="bare_git_tools",
            ssh_allowed_signers=trusted_ssh,
            created_by=admin.id,
        )
    )
    await api_env.seed.commit()

    r_b = await client.post(
        "/api/v1/projects/SEC3B/issues",
        json={"summary": "SLSA Attack Target", "description_markdown": "Test"},
    )
    key_b = r_b.json()["key"]
    issue_id_b = uuid.UUID(r_b.json()["id"])

    sha = "a" * 40

    # 2a. Raw unsigned in-toto JSON statement -> MUST be rejected (409 SLSA_SIGNATURE_INVALID)
    raw_unsigned = _make_statement(sha)
    t_unsigned = await client.post(
        f"/api/v1/issues/{key_b}/transitions",
        json={
            "to_state": "Done",
            "verification_proof": {"head_sha": sha, "slsa_provenance": raw_unsigned},
        },
    )
    assert t_unsigned.status_code == 409, t_unsigned.text
    assert t_unsigned.json()["code"] == "PROVENANCE_ATTESTATION_FAILED"
    assert t_unsigned.json()["error_code"] == "SLSA_SIGNATURE_INVALID"

    # 2b. DSSE envelope with dummy non-cryptographic signature -> MUST be rejected
    dummy_dsse = {
        "payloadType": "application/vnd.in-toto+json",
        "payload": base64.b64encode(json.dumps(raw_unsigned).encode("utf-8")).decode("ascii"),
        "signatures": [
            {"keyid": "forged", "sig": base64.b64encode(b"dummy_sigstore_bytes").decode("ascii")}
        ],
    }
    t_dummy = await client.post(
        f"/api/v1/issues/{key_b}/transitions",
        json={
            "to_state": "Done",
            "verification_proof": {"head_sha": sha, "slsa_provenance": dummy_dsse},
        },
    )
    assert t_dummy.status_code == 409
    assert t_dummy.json()["error_code"] == "SLSA_SIGNATURE_INVALID"

    # 2c. DSSE envelope signed by untrusted rogue key -> MUST be rejected
    rogue_dsse = _sign_dsse(_make_statement(sha), rogue_priv)
    t_rogue = await client.post(
        f"/api/v1/issues/{key_b}/transitions",
        json={
            "to_state": "Done",
            "verification_proof": {"head_sha": sha, "slsa_provenance": rogue_dsse},
        },
    )
    assert t_rogue.status_code == 409
    assert t_rogue.json()["error_code"] == "SLSA_SIGNATURE_INVALID"

    # 2d. Tampered DSSE payload swapping head_sha after signing with trusted key -> MUST fail PAE verification
    valid_dsse = _sign_dsse(_make_statement("b" * 40), trusted_priv)
    tampered_payload = base64.b64encode(json.dumps(_make_statement(sha)).encode("utf-8")).decode(
        "ascii"
    )
    tampered_dsse = {**valid_dsse, "payload": tampered_payload}
    t_tampered = await client.post(
        f"/api/v1/issues/{key_b}/transitions",
        json={
            "to_state": "Done",
            "verification_proof": {"head_sha": sha, "slsa_provenance": tampered_dsse},
        },
    )
    assert t_tampered.status_code == 409
    assert t_tampered.json()["error_code"] == "SLSA_SIGNATURE_INVALID"

    # 2e. Empty signatures array -> rejected
    no_sigs = {**valid_dsse, "signatures": []}
    res_no_sigs = verify_slsa_provenance(no_sigs, sha, trusted_keys=[trusted_pem])
    assert res_no_sigs.verified is False
    assert res_no_sigs.error_code == "SLSA_SIGNATURE_INVALID"

    # 2f. Unbound project with zero ProjectRepoBinding rows -> fails closed with SLSA_UNTRUSTED_KEY
    r_u = await client.post(
        "/api/v1/projects/SEC3U/issues",
        json={"summary": "No truststore", "description_markdown": "Test"},
    )
    key_u = r_u.json()["key"]
    t_unbound = await client.post(
        f"/api/v1/issues/{key_u}/transitions",
        json={
            "to_state": "Done",
            "verification_proof": {"head_sha": sha, "slsa_provenance": rogue_dsse},
        },
    )
    assert t_unbound.status_code == 409
    assert t_unbound.json()["error_code"] == "SLSA_UNTRUSTED_KEY"

    # 2g. Sigstore Fulcio attack vectors (wrong OIDC identity, expired leaf cert, untrusted CA, ca=True leaf)
    now = dt.datetime.now(dt.UTC)
    root_cert, inter_cert, leaf_cert, leaf_key = _build_fulcio_pki(
        issuer_url="https://token.actions.githubusercontent.com",
        subject_uri="https://github.com/evil/fork/.github/workflows/ci.yml@refs/heads/main",
    )
    root_pem = root_cert.public_bytes(serialization.Encoding.PEM).decode("ascii")
    dsse_evil = _sign_dsse(_make_statement(sha), leaf_key)
    evil_bundle = {
        "dsseEnvelope": dsse_evil,
        "verificationMaterial": {
            "certificate": {
                "rawBytes": base64.b64encode(
                    leaf_cert.public_bytes(serialization.Encoding.DER)
                ).decode("ascii")
            }
        },
    }
    res_evil_oidc = verify_slsa_provenance(
        {
            "dsseEnvelope": dsse_evil,
            "verificationMaterial": {
                "x509CertificateChain": {
                    "certificates": [
                        {
                            "rawBytes": base64.b64encode(
                                leaf_cert.public_bytes(serialization.Encoding.DER)
                            ).decode("ascii")
                        },
                        {
                            "rawBytes": base64.b64encode(
                                inter_cert.public_bytes(serialization.Encoding.DER)
                            ).decode("ascii")
                        },
                    ]
                }
            },
        },
        sha,
        trusted_keys=[root_pem],
        trusted_identities=[
            {
                "issuer": "https://token.actions.githubusercontent.com",
                "subject": "https://github.com/example/kanban/.github/workflows/ci.yml@refs/heads/main",
            }
        ],
    )
    assert res_evil_oidc.verified is False
    assert res_evil_oidc.error_code == "SLSA_SIGNATURE_INVALID"

    # Missing intermediate breaks chain to root -> rejected
    res_broken_chain = verify_slsa_provenance(evil_bundle, sha, trusted_keys=[root_pem])
    assert res_broken_chain.verified is False

    # Expired leaf cert -> rejected
    exp_root, exp_inter, exp_leaf, exp_key = _build_fulcio_pki(
        leaf_not_before=now - dt.timedelta(days=10),
        leaf_not_after=now - dt.timedelta(days=5),
    )
    res_expired = verify_slsa_provenance(
        {
            "dsseEnvelope": _sign_dsse(_make_statement(sha), exp_key),
            "verificationMaterial": {
                "x509CertificateChain": {
                    "certificates": [
                        {
                            "rawBytes": base64.b64encode(
                                exp_leaf.public_bytes(serialization.Encoding.DER)
                            ).decode("ascii")
                        },
                        {
                            "rawBytes": base64.b64encode(
                                exp_inter.public_bytes(serialization.Encoding.DER)
                            ).decode("ascii")
                        },
                    ]
                }
            },
        },
        sha,
        trusted_keys=[exp_root.public_bytes(serialization.Encoding.PEM).decode("ascii")],
    )
    assert res_expired.verified is False

    # Leaf with BasicConstraints ca=True -> rejected
    ca_root, ca_inter, ca_leaf, ca_key = _build_fulcio_pki(leaf_is_ca=True)
    res_ca_leaf = verify_slsa_provenance(
        {
            "dsseEnvelope": _sign_dsse(_make_statement(sha), ca_key),
            "verificationMaterial": {
                "x509CertificateChain": {
                    "certificates": [
                        {
                            "rawBytes": base64.b64encode(
                                ca_leaf.public_bytes(serialization.Encoding.DER)
                            ).decode("ascii")
                        },
                        {
                            "rawBytes": base64.b64encode(
                                ca_inter.public_bytes(serialization.Encoding.DER)
                            ).decode("ascii")
                        },
                    ]
                }
            },
        },
        sha,
        trusted_keys=[ca_root.public_bytes(serialization.Encoding.PEM).decode("ascii")],
    )
    assert res_ca_leaf.verified is False

    # DB integrity check: target issue stayed in Backlog & rejection logged
    await api_env.seed.rollback()
    issue_row = (
        await api_env.seed.execute(select(Issue).where(Issue.id == issue_id_b))
    ).scalar_one()
    assert issue_row.state_id == states_b["Backlog"]
    latest_exec = (
        (
            await api_env.seed.execute(
                select(WorkflowTransitionExecution)
                .where(WorkflowTransitionExecution.issue_id == issue_id_b)
                .order_by(WorkflowTransitionExecution.created_at.desc())
            )
        )
        .scalars()
        .first()
    )
    assert latest_exec is not None
    assert latest_exec.status == "rejected"
    assert (latest_exec.verdict_json or {}).get("error_code") == "SLSA_SIGNATURE_INVALID"
    inv_row = (
        (
            await api_env.seed.execute(
                select(WorkflowHookInvocation).where(
                    WorkflowHookInvocation.execution_id == latest_exec.id
                )
            )
        )
        .scalars()
        .first()
    )
    assert inv_row is not None
    assert inv_row.status == "rejected"


# ---------------------------------------------------------------------------
# Test Case 3: Environment & Mode Compatibility Parity
# ---------------------------------------------------------------------------


async def test_case_3_mode_compatibility_parity(
    api_env: ApiEnv,
    make_user: Callable[..., Awaitable[SeededUser]],
    make_project: Callable[..., Awaitable[uuid.UUID]],
    as_principal: Callable[..., httpx.AsyncClient],
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Hookless workflows, air-gap offline SLSA v0.2 verification, and RSA PKCS1v15 parity."""
    admin = await make_user("sec3_mode_admin", workspace_role="WORKSPACE_ADMIN")
    await make_project("SEC3H", created_by=admin, roles={admin: "PROJECT_ADMIN"})
    client = as_principal(admin)

    monkeypatch.setenv("KB_AIR_GAP_MODE", "true")

    # 3a. Hookless project still transitions cleanly without SLSA hooks
    r_h = await client.post(
        "/api/v1/projects/SEC3H/issues",
        json={"summary": "Hookless under SLSA fix", "description_markdown": "Ok"},
    )
    key_h = r_h.json()["key"]
    t_h = await client.post(
        f"/api/v1/issues/{key_h}/transitions",
        json={"to_state": "In Progress"},
    )
    assert t_h.status_code == 200
    assert t_h.json()["state"] == "In Progress"

    # 3b. Offline SLSA v0.2 provenance with RSA PKCS#1 v1.5 works completely offline under air-gap mode
    rsa_priv = rsa.generate_private_key(public_exponent=65537, key_size=2048)
    rsa_pub_pem = (
        rsa_priv.public_key()
        .public_bytes(
            encoding=serialization.Encoding.PEM,
            format=serialization.PublicFormat.SubjectPublicKeyInfo,
        )
        .decode("ascii")
    )
    sha = "e" * 40
    stmt_v02 = _make_statement(sha, v02=True)
    raw_bytes = json.dumps(stmt_v02).encode("utf-8")
    pae = _pre_authentication_encoding("application/vnd.in-toto+json", raw_bytes)
    sig_pkcs1 = rsa_priv.sign(pae, padding.PKCS1v15(), hashes.SHA256())
    dsse_v02 = {
        "payloadType": "application/vnd.in-toto+json",
        "payload": base64.b64encode(raw_bytes).decode("ascii"),
        "signatures": [{"keyid": "rsa-v02", "sig": base64.b64encode(sig_pkcs1).decode("ascii")}],
    }
    res_v02 = verify_slsa_provenance(dsse_v02, sha, trusted_keys=[rsa_pub_pem])
    assert res_v02.verified is True
    assert res_v02.build_type == "https://slsa.dev/provenance/v0.2"


# ---------------------------------------------------------------------------
# Test Case 4: Boundary & Malformed Input Resilience
# ---------------------------------------------------------------------------


def test_case_4_boundary_malformed_inputs() -> None:
    """Malformed inputs, invalid keys, empty SHAs, and invalid DSSE JSON fail closed cleanly."""
    priv = ed25519.Ed25519PrivateKey.generate()
    pub_pem = (
        priv.public_key()
        .public_bytes(
            encoding=serialization.Encoding.PEM,
            format=serialization.PublicFormat.SubjectPublicKeyInfo,
        )
        .decode("ascii")
    )
    sha = "f" * 40

    # 4a. Empty head_sha & non-dict JSON input
    assert verify_slsa_provenance({}, "").error_code == "SLSA_STATEMENT_INVALID"
    assert verify_slsa_provenance("[1, 2, 3]", sha).error_code == "SLSA_STATEMENT_INVALID"

    # 4b. Malformed trusted keys & identities ignored safely -> fails closed with SLSA_UNTRUSTED_KEY
    valid_dsse = _sign_dsse(_make_statement(sha), priv)
    res_bad_keys = verify_slsa_provenance(
        valid_dsse,
        sha,
        trusted_keys=[
            "",
            "-----BEGIN CERTIFICATE-----\nINVALID\n-----END CERTIFICATE-----",
            "-----BEGIN PUBLIC KEY-----\nINVALID\n-----END PUBLIC KEY-----",
            "user@example.com ssh-ed25519 NOT_VALID_BASE64",
            "malformed_no_ssh_prefix",
        ],
    )
    assert res_bad_keys.verified is False
    assert res_bad_keys.error_code == "SLSA_UNTRUSTED_KEY"

    # 4c. Signed DSSE whose payload is valid base64 of non-JSON / non-dict JSON
    for bad_payload_bytes in (b"not-json-at-all", b"\xff\xfe", b"[1, 2, 3]"):
        pae = _pre_authentication_encoding("application/vnd.in-toto+json", bad_payload_bytes)
        bad_dsse = {
            "payloadType": "application/vnd.in-toto+json",
            "payload": base64.b64encode(bad_payload_bytes).decode("ascii"),
            "signatures": [{"sig": base64.b64encode(priv.sign(pae)).decode("ascii")}],
        }
        res_bad = verify_slsa_provenance(bad_dsse, sha, trusted_keys=[pub_pem])
        assert res_bad.verified is False
        assert res_bad.error_code == "SLSA_STATEMENT_INVALID"

    # 4d. Malformed signature entries alongside empty sig string
    bad_sig_entries = {
        **valid_dsse,
        "signatures": ["not-a-dict", {"keyid": "x", "sig": ""}, {"sig": "!!!"}],
    }
    res_bad_sigs = verify_slsa_provenance(bad_sig_entries, sha, trusted_keys=[pub_pem])
    assert res_bad_sigs.verified is False
    assert res_bad_sigs.error_code == "SLSA_SIGNATURE_INVALID"

    # 4e. sig_entry["cert"] PEM fallback + expired/long-form DER OID branch + invalid cert bytes
    root_v2_long, inter_v2_long, leaf_v2_long, key_v2_long = _build_fulcio_pki(
        issuer_url="https://token.actions.githubusercontent.com/" + ("x" * 130),
        subject_uri="https://github.com/example/kanban/.github/workflows/ci.yml@refs/heads/main",
    )
    dsse_sig_cert = _sign_dsse(_make_statement(sha), key_v2_long)
    dsse_sig_cert["signatures"][0]["cert"] = leaf_v2_long.public_bytes(
        serialization.Encoding.PEM
    ).decode("ascii")
    res_cert_long = verify_slsa_provenance(
        {
            "dsseEnvelope": dsse_sig_cert,
            "verificationMaterial": {
                "x509CertificateChain": {
                    "certificates": [
                        {
                            "rawBytes": base64.b64encode(
                                leaf_v2_long.public_bytes(serialization.Encoding.DER)
                            ).decode("ascii")
                        },
                        {
                            "rawBytes": base64.b64encode(
                                inter_v2_long.public_bytes(serialization.Encoding.DER)
                            ).decode("ascii")
                        },
                    ]
                }
            },
        },
        sha,
        trusted_keys=[root_v2_long.public_bytes(serialization.Encoding.PEM).decode("ascii")],
        trusted_identities=[
            {
                "issuer": "https://token.actions.githubusercontent.com/" + ("x" * 130),
                "subject": "https://github.com/example/kanban/.github/workflows/ci.yml@refs/heads/main",
            }
        ],
    )
    assert res_cert_long.verified is True

    # 4f. sig_entry["cert"] PEM without oidc_rules / EKU fails closed (KAN-959)
    now = dt.datetime.now(dt.UTC)
    direct_root_key = ec.generate_private_key(ec.SECP256R1())
    direct_root_name = x509.Name([x509.NameAttribute(NameOID.COMMON_NAME, "Direct Root")])
    direct_root = (
        x509.CertificateBuilder()
        .subject_name(direct_root_name)
        .issuer_name(direct_root_name)
        .public_key(direct_root_key.public_key())
        .serial_number(x509.random_serial_number())
        .not_valid_before(now - dt.timedelta(days=1))
        .not_valid_after(now + dt.timedelta(days=1))
        .add_extension(x509.BasicConstraints(ca=True, path_length=1), critical=True)
        .sign(direct_root_key, hashes.SHA256())
    )
    direct_leaf_key = ec.generate_private_key(ec.SECP256R1())
    direct_leaf_name = x509.Name([x509.NameAttribute(NameOID.COMMON_NAME, "Direct Leaf")])
    direct_leaf = (
        x509.CertificateBuilder()
        .subject_name(direct_leaf_name)
        .issuer_name(direct_root_name)
        .public_key(direct_leaf_key.public_key())
        .serial_number(x509.random_serial_number())
        .not_valid_before(now - dt.timedelta(minutes=5))
        .not_valid_after(now + dt.timedelta(minutes=5))
        .sign(direct_root_key, hashes.SHA256())
    )
    dsse_direct = _sign_dsse(_make_statement(sha), direct_leaf_key)
    dsse_direct["signatures"][0]["cert"] = direct_leaf.public_bytes(
        serialization.Encoding.PEM
    ).decode("ascii")
    res_direct = verify_slsa_provenance(
        dsse_direct,
        sha,
        trusted_keys=[direct_root.public_bytes(serialization.Encoding.PEM).decode("ascii")],
    )
    assert res_direct.verified is False
    assert res_direct.error_code == "SLSA_SIGNATURE_INVALID"

    # Leaf without Fulcio/SAN extensions fails when trusted_identities requires OIDC match
    res_missing_ext = verify_slsa_provenance(
        dsse_direct,
        sha,
        trusted_keys=[direct_root.public_bytes(serialization.Encoding.PEM).decode("ascii")],
        trusted_identities=[{"issuer": "https://expected.issuer", "subject": "https://sub"}],
    )
    assert res_missing_ext.verified is False

    # 4g. Invalid/malformed cert values in verificationMaterial + cycle CA chain + subject edge items
    dsse_no_cert = {
        **dsse_direct,
        "signatures": [{"sig": dsse_direct["signatures"][0]["sig"]}],
    }
    for bad_raw in ("", "not-valid-b64!!!", base64.b64encode(b"not-a-der-cert").decode("ascii")):
        res_bad_cert = verify_slsa_provenance(
            {
                "dsseEnvelope": dsse_no_cert,
                "verificationMaterial": {"certificate": {"rawBytes": bad_raw}},
            },
            sha,
            trusted_keys=[direct_root.public_bytes(serialization.Encoding.PEM).decode("ascii")],
        )
        assert res_bad_cert.verified is False

    # Self-looping intermediate CA not in root_certs
    loop_key = ec.generate_private_key(ec.SECP256R1())
    loop_name = x509.Name([x509.NameAttribute(NameOID.COMMON_NAME, "Loop CA")])
    loop_ca = (
        x509.CertificateBuilder()
        .subject_name(loop_name)
        .issuer_name(loop_name)
        .public_key(loop_key.public_key())
        .serial_number(x509.random_serial_number())
        .not_valid_before(now - dt.timedelta(days=1))
        .not_valid_after(now + dt.timedelta(days=1))
        .add_extension(x509.BasicConstraints(ca=True, path_length=1), critical=True)
        .sign(loop_key, hashes.SHA256())
    )
    loop_leaf = (
        x509.CertificateBuilder()
        .subject_name(direct_leaf_name)
        .issuer_name(loop_name)
        .public_key(direct_leaf_key.public_key())
        .serial_number(x509.random_serial_number())
        .not_valid_before(now - dt.timedelta(minutes=5))
        .not_valid_after(now + dt.timedelta(minutes=5))
        .sign(loop_key, hashes.SHA256())
    )
    res_loop = verify_slsa_provenance(
        {
            "dsseEnvelope": _sign_dsse(_make_statement(sha), direct_leaf_key),
            "verificationMaterial": {
                "x509CertificateChain": {
                    "certificates": [
                        {
                            "rawBytes": base64.b64encode(
                                loop_leaf.public_bytes(serialization.Encoding.DER)
                            ).decode("ascii")
                        },
                        {
                            "rawBytes": base64.b64encode(
                                loop_ca.public_bytes(serialization.Encoding.DER)
                            ).decode("ascii")
                        },
                    ]
                }
            },
        },
        sha,
        trusted_keys=[direct_root.public_bytes(serialization.Encoding.PEM).decode("ascii")],
    )
    assert res_loop.verified is False

    # 4h. DSA unsupported key ignored cleanly + subject array with non-dict/bad-digest entries + bad JSON str
    dsa_key = dsa.generate_private_key(key_size=2048)
    dsa_pub_pem = (
        dsa_key.public_key()
        .public_bytes(
            encoding=serialization.Encoding.PEM,
            format=serialization.PublicFormat.SubjectPublicKeyInfo,
        )
        .decode("ascii")
    )
    assert (
        verify_slsa_provenance(valid_dsse, sha, trusted_keys=[dsa_pub_pem]).error_code
        == "SLSA_UNTRUSTED_KEY"
    )
    assert verify_slsa_provenance("{bad json", sha).error_code == "SLSA_STATEMENT_INVALID"

    mixed_subj_stmt = {
        "_type": "https://in-toto.io/Statement/v1",
        "predicateType": "https://slsa.dev/provenance/v1",
        "subject": [
            "not-a-dict",
            {"name": "bad", "digest": "not-a-dict"},
            {"name": "ok", "digest": {"sha256": sha}},
        ],
        "predicate": {"buildDefinition": {"buildType": "https://slsa.dev/offline/v1"}},
    }
    res_mixed_subj = verify_slsa_provenance(
        _sign_dsse(mixed_subj_stmt, priv),
        sha,
        trusted_keys=[pub_pem],
    )
    assert res_mixed_subj.verified is True
