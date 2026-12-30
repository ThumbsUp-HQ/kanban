# Copyright 2026 Kanban Platform Contributors
# Apache-2.0 License. See LICENSE for details.
# ruff: noqa: PLR0913
r"""Security regression and boundary tests for KAN-959 (SEC-GITSCM-001).

Covers:
1. GitHub sibling check-run evaluation (rejects first-passing short-circuit, requires
   status == "completed" and conclusion == "success" for all matching head_sha runs).
2. Forgejo status grouping/deduplication by context (latest by timestamp/id, rejects empty
   lists, rejects malformed entries, requires every latest context to equal "success").
3. Anchored URL regexes with \\Z, userinfo rejection, and invalid/unexpected port handling
   in both _resolve_ci_target and _extract_repo_identity.
4. Rejecting unverified Rekor integratedTime, ASCII-only epoch parsing with overflow guards.
5. Strict DER UTF8String bounds checking in _extract_fulcio_issuer / _decode_der_utf8_payload.
6. Leaf certificate KeyUsage.digital_signature and EKU CODE_SIGNING validation.
7. Fail-closed _matches_oidc_identities (empty oidc_rules, blank issuer or subject).
8. verify_slsa_provenance SHA regex, SHA-256/SHA-512 allowlist (rejects md5/sha1), and
   non-dict predicate / predicate.builder guards.
"""

from __future__ import annotations

import base64
import datetime as dt
import json
from typing import Any

from cryptography import x509
from cryptography.hazmat.primitives import hashes, serialization
from cryptography.hazmat.primitives.asymmetric import ec, ed25519
from cryptography.x509.oid import ExtendedKeyUsageOID, NameOID

from kanban.workflows.attestation_gate import (
    _decode_der_utf8_payload,
    _evaluate_forgejo_response,
    _evaluate_github_response,
    _extract_fulcio_issuer,
    _extract_repo_identity,
    _leaf_has_code_signing_usage,
    _matches_oidc_identities,
    _parse_rekor_integrated_time,
    _pre_authentication_encoding,
    _resolve_bundle_check_time,
    _resolve_ci_target,
    _validate_target_and_binding,
    verify_slsa_provenance,
)

_OID_FULCIO_V1 = x509.ObjectIdentifier("1.3.6.1.4.1.57264.1.1")
_OID_FULCIO_V2 = x509.ObjectIdentifier("1.3.6.1.4.1.57264.1.8")
_SHA40 = "a" * 40
_SHA256 = "b" * 64
_SHA512 = "c" * 128


def _der_utf8(text: str) -> bytes:
    raw = text.encode("utf-8")
    if len(raw) < 0x80:
        return bytes([0x0C, len(raw)]) + raw
    n_bytes = (len(raw).bit_length() + 7) // 8
    return bytes([0x0C, 0x80 | n_bytes]) + len(raw).to_bytes(n_bytes, "big") + raw


def _build_leaf(
    *,
    issuer_url: str = "https://token.actions.githubusercontent.com",
    subject_uri: str = "https://github.com/org/repo/.github/workflows/ci.yml@refs/heads/main",
    not_before: dt.datetime | None = None,
    not_after: dt.datetime | None = None,
    include_ku: bool = True,
    digital_signature: bool = True,
    include_eku: bool = True,
    eku_oids: list[x509.ObjectIdentifier] | None = None,
    raw_issuer_ext: tuple[x509.ObjectIdentifier, bytes] | None = None,
    include_san: bool = True,
) -> tuple[x509.Certificate, x509.Certificate, ec.EllipticCurvePrivateKey]:
    now = dt.datetime.now(dt.UTC)
    root_key = ec.generate_private_key(ec.SECP256R1())
    root_name = x509.Name([x509.NameAttribute(NameOID.COMMON_NAME, "KAN959 Root")])
    root_cert = (
        x509.CertificateBuilder()
        .subject_name(root_name)
        .issuer_name(root_name)
        .public_key(root_key.public_key())
        .serial_number(x509.random_serial_number())
        .not_valid_before(now - dt.timedelta(days=1))
        .not_valid_after(now + dt.timedelta(days=30))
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
    leaf_name = x509.Name([x509.NameAttribute(NameOID.COMMON_NAME, "KAN959 Leaf")])
    builder = (
        x509.CertificateBuilder()
        .subject_name(leaf_name)
        .issuer_name(root_name)
        .public_key(leaf_key.public_key())
        .serial_number(x509.random_serial_number())
        .not_valid_before(not_before or (now - dt.timedelta(minutes=5)))
        .not_valid_after(not_after or (now + dt.timedelta(minutes=5)))
        .add_extension(x509.BasicConstraints(ca=False, path_length=None), critical=True)
    )
    if include_ku:
        builder = builder.add_extension(
            x509.KeyUsage(
                digital_signature=digital_signature,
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
    if include_eku:
        builder = builder.add_extension(
            x509.ExtendedKeyUsage(
                eku_oids if eku_oids is not None else [ExtendedKeyUsageOID.CODE_SIGNING]
            ),
            critical=False,
        )
    if include_san:
        builder = builder.add_extension(
            x509.SubjectAlternativeName([x509.UniformResourceIdentifier(subject_uri)]),
            critical=False,
        )
    if raw_issuer_ext is not None:
        oid, val = raw_issuer_ext
        builder = builder.add_extension(x509.UnrecognizedExtension(oid, val), critical=False)
    else:
        builder = builder.add_extension(
            x509.UnrecognizedExtension(_OID_FULCIO_V2, _der_utf8(issuer_url)),
            critical=False,
        )
    return root_cert, builder.sign(root_key, hashes.SHA256()), leaf_key


def _sign_dsse(
    statement: dict[str, Any],
    signer: ed25519.Ed25519PrivateKey | ec.EllipticCurvePrivateKey,
) -> dict[str, Any]:
    payload_type = "application/vnd.in-toto+json"
    raw = json.dumps(statement).encode("utf-8")
    pae = _pre_authentication_encoding(payload_type, raw)
    if isinstance(signer, ed25519.Ed25519PrivateKey):
        sig = signer.sign(pae)
    else:
        sig = signer.sign(pae, ec.ECDSA(hashes.SHA256()))
    return {
        "payloadType": payload_type,
        "payload": base64.b64encode(raw).decode("ascii"),
        "signatures": [{"keyid": "k1", "sig": base64.b64encode(sig).decode("ascii")}],
    }


def _ed25519_pair() -> tuple[ed25519.Ed25519PrivateKey, str]:
    priv = ed25519.Ed25519PrivateKey.generate()
    pub_pem = (
        priv.public_key()
        .public_bytes(
            encoding=serialization.Encoding.PEM,
            format=serialization.PublicFormat.SubjectPublicKeyInfo,
        )
        .decode("ascii")
    )
    return priv, pub_pem


# ---------------------------------------------------------------------------
# 1. GitHub sibling check-runs
# ---------------------------------------------------------------------------


def test_github_evaluates_all_matching_siblings() -> None:
    """First-passing sibling must NOT short-circuit when another sibling fails or is pending."""
    mixed_fail = {
        "check_runs": [
            {"head_sha": _SHA40, "status": "completed", "conclusion": "success"},
            {"head_sha": _SHA40, "status": "completed", "conclusion": "failure"},
        ]
    }
    res_fail = _evaluate_github_response(mixed_fail, _SHA40, "101")
    assert res_fail.verified is False
    assert res_fail.conclusion == "failure"
    assert res_fail.error_code == "CI_CHECK_RUN_FAILED"

    mixed_in_progress = {
        "check_runs": [
            {"head_sha": _SHA40, "status": "completed", "conclusion": "success"},
            {"head_sha": _SHA40, "status": "in_progress", "conclusion": "success"},
        ]
    }
    res_pending = _evaluate_github_response(mixed_in_progress, _SHA40, "102")
    assert res_pending.verified is False
    assert res_pending.status == "in_progress"

    # Single-object run with conclusion == success but status != completed must fail
    single_incomplete = {"head_sha": _SHA40, "status": "queued", "conclusion": "success"}
    assert _evaluate_github_response(single_incomplete, _SHA40, "103").verified is False

    # Empty check_runs, non-dict entry, and no matching head_sha must fail
    assert _evaluate_github_response({"check_runs": []}, _SHA40, "104").verified is False
    assert _evaluate_github_response({"check_runs": ["bad"]}, _SHA40, "105").verified is False
    no_match = {
        "check_runs": [
            {"head_sha": "f" * 40, "status": "completed", "conclusion": "success"},
        ]
    }
    res_no_match = _evaluate_github_response(no_match, _SHA40, "106")
    assert res_no_match.verified is False
    assert res_no_match.status == "sha_mismatch"

    # Truncated pagination (total_count > len(check_runs)) must fail closed
    truncated = {
        "total_count": 2,
        "check_runs": [
            {"head_sha": _SHA40, "status": "completed", "conclusion": "success"},
        ],
    }
    res_trunc = _evaluate_github_response(truncated, _SHA40, "106b")
    assert res_trunc.verified is False
    assert res_trunc.error_code == "CI_CHECK_RUN_FAILED"

    # Mixed SHA sibling fails closed
    mixed_sha = {
        "check_runs": [
            {"head_sha": _SHA40, "status": "completed", "conclusion": "success"},
            {"head_sha": "f" * 40, "status": "completed", "conclusion": "success"},
        ]
    }
    res_mixed_sha = _evaluate_github_response(mixed_sha, _SHA40, "106c")
    assert res_mixed_sha.verified is False
    assert res_mixed_sha.status == "sha_mismatch"

    # All matching siblings completed + success passes
    all_ok = {
        "total_count": 2,
        "check_runs": [
            {"head_sha": _SHA40, "status": "completed", "conclusion": "success"},
            {"head_sha": _SHA40, "status": "completed", "conclusion": "success"},
        ],
    }
    assert _evaluate_github_response(all_ok, _SHA40, "107").verified is True


# ---------------------------------------------------------------------------
# 2. Forgejo status grouping by context (latest by timestamp/id)
# ---------------------------------------------------------------------------


def test_forgejo_groups_by_context_and_requires_all_latest_success() -> None:
    """Forgejo evaluator rejects empty lists, failing sibling contexts, and newer failures."""
    assert _evaluate_forgejo_response([], _SHA40, _SHA40).verified is False
    assert _evaluate_forgejo_response(["bad"], _SHA40, _SHA40).verified is False

    # Passing lint + failing test fails closed
    two_ctx_fail = [
        {"context": "ci/lint", "state": "success", "sha": _SHA40, "id": 1},
        {"context": "ci/test", "state": "failure", "sha": _SHA40, "id": 2},
    ]
    res_ctx_fail = _evaluate_forgejo_response(two_ctx_fail, _SHA40, _SHA40)
    assert res_ctx_fail.verified is False
    assert "ci/test" in str(res_ctx_fail.error_detail)

    # Older failure superseded by newer success passes (both ISO timestamp and numeric id)
    recovered_ts = [
        {
            "context": "ci/test",
            "state": "failure",
            "sha": _SHA40,
            "updated_at": "2026-12-29T10:00:00Z",
            "id": 1,
        },
        {
            "context": "ci/test",
            "state": "success",
            "sha": _SHA40,
            "updated_at": "2026-12-29T10:05:00Z",
            "id": 2,
        },
        {
            "context": "ci/lint",
            "state": "success",
            "sha": _SHA40,
            "updated_at": 1_700_000_000,
            "id": "3",
        },
    ]
    assert _evaluate_forgejo_response(recovered_ts, _SHA40, _SHA40).verified is True

    # Older success superseded by newer failure fails closed
    regressed_ts = [
        {
            "context": "ci/test",
            "state": "success",
            "sha": _SHA40,
            "updated_at": "2026-12-29T10:00:00Z",
            "id": 1,
        },
        {
            "context": "ci/test",
            "state": "failure",
            "sha": _SHA40,
            "updated_at": "2026-12-29T10:05:00Z",
            "id": 2,
        },
    ]
    assert _evaluate_forgejo_response(regressed_ts, _SHA40, _SHA40).verified is False

    # Same timestamp/id tie with conflicting states fails closed regardless of order
    tie_conflict = [
        {"context": "ci/test", "state": "success", "sha": _SHA40, "updated_at": "not-a-date"},
        {"context": "ci/test", "state": "pending", "sha": _SHA40, "updated_at": "not-a-date"},
    ]
    assert _evaluate_forgejo_response(tie_conflict, _SHA40, _SHA40).verified is False

    # Naive ISO timestamp parsed safely
    naive_ts = [
        {
            "context": "ci/test",
            "state": "success",
            "sha": _SHA40,
            "created_at": "2026-12-29T12:00:00",
        }
    ]
    assert _evaluate_forgejo_response(naive_ts, _SHA40, _SHA40).verified is True

    # Wrong SHA on any status entry fails closed
    mixed_sha = [
        {"context": "ci/lint", "state": "success", "sha": _SHA40},
        {"context": "ci/test", "state": "success", "sha": "e" * 40},
    ]
    res_sha = _evaluate_forgejo_response(mixed_sha, _SHA40, _SHA40)
    assert res_sha.verified is False
    assert res_sha.status == "sha_mismatch"


# ---------------------------------------------------------------------------
# 3. Anchored URL regexes, userinfo, and port parsing
# ---------------------------------------------------------------------------


def test_url_regex_anchoring_userinfo_and_port_bounds() -> None:
    """Reject trailing suffixes/newlines, SaaS fallthrough, userinfo, and invalid ports."""
    # Malformed SaaS GitHub/GitLab URLs must return None (NEVER fall through to Forgejo)
    for bad_saas_url in (
        "https://github.com/org/repo/actions/runs/123/evil",
        "https://github.com/org/repo/actions/runs/123\n",
        "https://github.com/org/repo/actions/runs/123?foo=bar",
        "https://github.com/org/repo/actions/runs/123#frag",
        "https://github.com:8443/org/repo/actions/runs/123",
        "https://www.github.com/org/repo/actions/runs/123",
        "https://gitlab.com/org/repo/-/pipelines/123/evil",
        "https://gitlab.com/org/repo/-/pipelines/123?ref=main",
        "https://gitlab.com:8443/org/repo/-/pipelines/123",
    ):
        assert _resolve_ci_target(bad_saas_url, _SHA40) is None

    # Valid GitHub check run & GitHub actions run
    gh_ok = _resolve_ci_target("https://github.com/org/repo/runs/456", _SHA40)
    assert gh_ok is not None
    assert gh_ok.provider == "github"

    # Malformed URL passed to _validate_target_and_binding returns structured failure (no crash)
    userinfo = "usr:tok"
    cred_url = f"https://{userinfo}@github.com/org/repo/actions/runs/1"
    bad_res = _validate_target_and_binding(
        cred_url,
        _SHA40,
        ["https://github.com/org/repo.git"],
    )
    assert not isinstance(bad_res, tuple)
    assert bad_res.verified is False
    assert bad_res.error_code == "CI_CHECK_RUN_FAILED"

    # Userinfo and invalid/out-of-range ports return None cleanly without ValueError
    for bad_url in (
        cred_url,
        "https://@forge.example.com/org/repo/commit/" + _SHA40,
        "https://forge.example.com:badport/org/repo/commit/" + _SHA40,
        "https://forge.example.com:0/org/repo/commit/" + _SHA40,
        "https://forge.example.com:99999/org/repo/commit/" + _SHA40,
    ):
        assert _resolve_ci_target(bad_url, _SHA40) is None
        assert _extract_repo_identity(bad_url) is None

    # Repo binding URLs with query or fragment must be rejected
    assert _extract_repo_identity("https://github.com/org/repo.git?ref=main") is None
    assert _extract_repo_identity("https://github.com/org/repo.git#frag") is None


# ---------------------------------------------------------------------------
# 4. Unverified Rekor integratedTime & strict epoch parser
# ---------------------------------------------------------------------------


def test_rekor_integrated_time_unverified_ignored_and_strict_parsing() -> None:
    """Unverified tlogEntries MUST NOT shift validation time backward into expired cert window."""
    now = dt.datetime.now(dt.UTC)
    past = now - dt.timedelta(days=30)
    vm = {"tlogEntries": [{"integratedTime": str(int(past.timestamp()))}]}

    # Unverified Rekor proof must return current UTC time (within seconds of now)
    resolved = _resolve_bundle_check_time(vm)
    assert abs((resolved - now).total_seconds()) < 10

    # Even with explicit rekor_proof_verified=True, invalid inputs fail closed to None / now
    for bad_ts in (True, False, "\u00b2", "\u0661\u0662", "-100", -1, 999_999_999_999_999):
        assert _parse_rekor_integrated_time(bad_ts) is None
    assert _parse_rekor_integrated_time("999999999999999999") is None
    assert _parse_rekor_integrated_time(12.34) is None
    assert _parse_rekor_integrated_time("") is None

    verified_ts = _resolve_bundle_check_time(vm, rekor_proof_verified=True)
    assert int(verified_ts.timestamp()) == int(past.timestamp())

    # End-to-end: expired leaf cert with forged unsigned tlogEntries integratedTime MUST FAIL
    root, exp_leaf, leaf_key = _build_leaf(
        not_before=now - dt.timedelta(days=40),
        not_after=now - dt.timedelta(days=20),
    )
    stmt = {
        "_type": "https://in-toto.io/Statement/v1",
        "predicateType": "https://slsa.dev/provenance/v1",
        "subject": [{"name": "pkg", "digest": {"sha256": _SHA256}}],
        "predicate": {"runDetails": {"builder": {"id": "b1"}}},
    }
    bundle = {
        "dsseEnvelope": _sign_dsse(stmt, leaf_key),
        "verificationMaterial": {
            "certificate": {
                "rawBytes": base64.b64encode(
                    exp_leaf.public_bytes(serialization.Encoding.DER)
                ).decode("ascii")
            },
            "tlogEntries": [{"integratedTime": str(int(past.timestamp()))}],
        },
    }
    res = verify_slsa_provenance(
        bundle,
        _SHA256,
        trusted_keys=[root.public_bytes(serialization.Encoding.PEM).decode("ascii")],
        trusted_identities=[
            {
                "issuer": "https://token.actions.githubusercontent.com",
                "subject": "https://github.com/org/repo/.github/workflows/ci.yml@refs/heads/main",
            }
        ],
    )
    assert res.verified is False
    assert res.error_code == "SLSA_SIGNATURE_INVALID"


# ---------------------------------------------------------------------------
# 5. Strict DER UTF8String bounds checking & leaf KeyUsage / EKU validation
# ---------------------------------------------------------------------------


def test_der_bounds_and_fulcio_issuer_strictness() -> None:
    """Reject truncated, indefinite, non-minimal, trailing-byte, and bad UTF-8 DER payloads."""
    assert _decode_der_utf8_payload(b"") is None
    assert _decode_der_utf8_payload(b"\x0c") is None
    assert _decode_der_utf8_payload(b"\x04\x02hi") is None  # wrong tag
    assert _decode_der_utf8_payload(b"\x0c\x05hi") is None  # short-form truncated
    assert _decode_der_utf8_payload(b"\x0c\x02hiEXTRA") is None  # short-form trailing bytes
    assert _decode_der_utf8_payload(b"\x0c\x80hi") is None  # indefinite length
    assert _decode_der_utf8_payload(b"\x0c\x82\x01") is None  # truncated length octets
    assert _decode_der_utf8_payload(b"\x0c\x82\x00\x80" + b"a" * 128) is None  # leading zero
    assert _decode_der_utf8_payload(b"\x0c\x81\x10" + b"a" * 16) is None  # non-minimal long form
    assert _decode_der_utf8_payload(b"\x0c\x81\x80" + b"a" * 5) is None  # long-form truncated
    assert _decode_der_utf8_payload(b"\x0c\x81\x80" + b"a" * 129) is None  # long-form trailing
    assert _decode_der_utf8_payload(b"\x0c\x85\x01\x00\x00\x00\x00") is None  # >4 length bytes
    assert _decode_der_utf8_payload(b"\x0c\x02ok") == b"ok"

    # Malformed V2 issuer extension & invalid UTF-8 V1 issuer extension yield ""
    _, bad_v2, _ = _build_leaf(raw_issuer_ext=(_OID_FULCIO_V2, b"\x0c\x81\x90short"))
    assert _extract_fulcio_issuer(bad_v2) == ""

    _, bad_v1_utf8, _ = _build_leaf(raw_issuer_ext=(_OID_FULCIO_V1, b"\xff\xfe"))
    assert _extract_fulcio_issuer(bad_v1_utf8) == ""

    # ASCII control characters (e.g. ESC, CR, NUL, DEL) inside issuer rejected
    for ctrl in ("\x00", "\x1b", "\x7f"):
        _, bad_ctrl, _ = _build_leaf(
            raw_issuer_ext=(_OID_FULCIO_V2, _der_utf8(f"https://issuer.example/{ctrl}x"))
        )
        assert _extract_fulcio_issuer(bad_ctrl) == ""


def test_leaf_key_usage_and_eku_required() -> None:
    """Leaf cert missing KeyUsage, digital_signature, EKU, or CODE_SIGNING is rejected."""
    _, no_ku, _ = _build_leaf(include_ku=False)
    assert _leaf_has_code_signing_usage(no_ku) is False

    _, no_ds, _ = _build_leaf(digital_signature=False)
    assert _leaf_has_code_signing_usage(no_ds) is False

    _, no_eku, _ = _build_leaf(include_eku=False)
    assert _leaf_has_code_signing_usage(no_eku) is False

    _, wrong_eku, _ = _build_leaf(eku_oids=[ExtendedKeyUsageOID.SERVER_AUTH])
    assert _leaf_has_code_signing_usage(wrong_eku) is False

    _, valid_leaf, _ = _build_leaf()
    assert _leaf_has_code_signing_usage(valid_leaf) is True


# ---------------------------------------------------------------------------
# 6. Fail-closed oidc_rules
# ---------------------------------------------------------------------------


def test_matches_oidc_identities_fails_closed() -> None:
    """Empty oidc_rules, missing issuer/subject, or blank rule fields all return False."""
    _, leaf, _ = _build_leaf()
    _, no_san_leaf, _ = _build_leaf(include_san=False)
    issuer = "https://token.actions.githubusercontent.com"
    subject = "https://github.com/org/repo/.github/workflows/ci.yml@refs/heads/main"

    assert _matches_oidc_identities(leaf, []) is False
    assert _matches_oidc_identities(leaf, [{"issuer": issuer, "subject": ""}]) is False
    assert _matches_oidc_identities(leaf, [{"issuer": "", "subject": subject}]) is False
    assert _matches_oidc_identities(no_san_leaf, [{"issuer": issuer, "subject": subject}]) is False
    assert _matches_oidc_identities(leaf, [{"issuer": issuer, "subject": subject}]) is True


# ---------------------------------------------------------------------------
# 7. SLSA SHA regex, digest allowlist, and non-dict predicate/builder guards
# ---------------------------------------------------------------------------


def test_verify_slsa_provenance_sha_digest_and_predicate_guards() -> None:
    """Enforce commit SHA regex, SHA-256/SHA-512 allowlist, and safe predicate/builder types."""
    priv, pub_pem = _ed25519_pair()

    # Invalid head_sha formats rejected
    for bad_sha in ("", "not-hex", "a" * 5, "a" * 65, "../etc"):
        res = verify_slsa_provenance({}, bad_sha)
        assert res.verified is False
        assert res.error_code == "SLSA_STATEMENT_INVALID"

    # md5 and sha1 digests rejected even when value equals head_sha
    for weak_algo in ("md5", "sha1"):
        weak_stmt = {
            "_type": "https://in-toto.io/Statement/v1",
            "predicateType": "https://slsa.dev/provenance/v1",
            "subject": [{"name": "pkg", "digest": {weak_algo: _SHA40}}],
            "predicate": {"runDetails": {"builder": {"id": "b"}}},
        }
        res_weak = verify_slsa_provenance(
            _sign_dsse(weak_stmt, priv), _SHA40, trusted_keys=[pub_pem]
        )
        assert res_weak.verified is False
        assert res_weak.error_code == "SLSA_DIGEST_MISMATCH"

    # Real 128-hex sha512 allowed
    sha512_stmt = {
        "_type": "https://in-toto.io/Statement/v1",
        "predicateType": "https://slsa.dev/provenance/v1",
        "subject": [{"name": "pkg", "digest": {"SHA512": _SHA512}}],
        "predicate": {"runDetails": {"builder": {"id": "builder-512"}}},
    }
    res_512 = verify_slsa_provenance(_sign_dsse(sha512_stmt, priv), _SHA512, trusted_keys=[pub_pem])
    assert res_512.verified is True
    assert res_512.builder_id == "builder-512"

    # 64-hex digest claimed under sha512 rejected (must be exactly 128 hex chars)
    short_512_stmt = {
        "_type": "https://in-toto.io/Statement/v1",
        "predicateType": "https://slsa.dev/provenance/v1",
        "subject": [{"name": "pkg", "digest": {"sha512": _SHA256}}],
        "predicate": {"runDetails": {"builder": {"id": "builder-512"}}},
    }
    res_short_512 = verify_slsa_provenance(
        _sign_dsse(short_512_stmt, priv), _SHA256, trusted_keys=[pub_pem]
    )
    assert res_short_512.verified is False
    assert res_short_512.error_code == "SLSA_DIGEST_MISMATCH"

    # Non-string digest value ignored safely without matching
    nonstr_stmt = {
        "_type": "https://in-toto.io/Statement/v1",
        "predicateType": "https://slsa.dev/provenance/v1",
        "subject": [{"name": "pkg", "digest": {"sha256": 12345}}],
        "predicate": {"runDetails": {"builder": {"id": "b"}}},
    }
    res_nonstr = verify_slsa_provenance(
        _sign_dsse(nonstr_stmt, priv), _SHA256, trusted_keys=[pub_pem]
    )
    assert res_nonstr.verified is False
    assert res_nonstr.error_code == "SLSA_DIGEST_MISMATCH"

    # Non-dict predicate fails closed cleanly
    bad_pred_stmt = {
        "_type": "https://in-toto.io/Statement/v1",
        "predicateType": "https://slsa.dev/provenance/v1",
        "subject": [{"name": "pkg", "digest": {"sha256": _SHA256}}],
        "predicate": "not-a-dict",
    }
    res_bad_pred = verify_slsa_provenance(
        _sign_dsse(bad_pred_stmt, priv), _SHA256, trusted_keys=[pub_pem]
    )
    assert res_bad_pred.verified is False
    assert res_bad_pred.error_code == "SLSA_STATEMENT_INVALID"

    # Non-dict predicate.builder does NOT raise AttributeError
    bad_builder_stmt = {
        "_type": "https://in-toto.io/Statement/v1",
        "predicateType": "https://slsa.dev/provenance/v0.2",
        "subject": [{"name": "pkg", "digest": {"sha256": _SHA256}}],
        "predicate": {"builder": "not-a-dict", "buildType": "https://slsa.dev/provenance/v0.2"},
    }
    res_bad_builder = verify_slsa_provenance(
        _sign_dsse(bad_builder_stmt, priv), _SHA256, trusted_keys=[pub_pem]
    )
    assert res_bad_builder.verified is True
    assert res_bad_builder.builder_id == ""
