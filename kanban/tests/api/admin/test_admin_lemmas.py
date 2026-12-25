# Copyright 2026 Kanban Platform Contributors
# Apache-2.0 License. See LICENSE for details.
"""Tests for LemmaProofReceipt, Admin Security Lemma REST API, Diagnostics & AccessManifest."""

# ruff: noqa: E501, PLR0915

from __future__ import annotations

import asyncio
import json
import time
import uuid
from typing import TYPE_CHECKING

import httpx
import pytest
from fastapi import FastAPI
from sqlalchemy import text

from database.session import RLSContext, RLSSessionFactory
from kanban.api.problems import ProblemException, problem_exception_handler
from kanban.api.request_id import RequestIdMiddleware
from kanban.api.v1 import build_v1_router
from kanban.api.v1.admin import lemmas as admin_lemmas_mod
from kanban.auth.sessions.cookies import SESSION_COOKIE_NAME
from kanban.auth.sessions.csrf import CSRF_COOKIE_NAME, CSRF_HEADER_NAME, CsrfMiddleware
from kanban.auth.sessions.resolver import SessionCookieResolver
from kanban.auth.sessions.service import SessionService
from kanban.security.keys import KeyMaterial
from kanban.security.lemmas.catalog import build_canonical_lemma_dag
from kanban.security.lemmas.receipts import (
    MAX_RECEIPT_BYTES,
    LemmaProofReceiptOut,
    ReceiptValidationError,
    build_lemma_proof_receipt,
    get_cached_catalog_digest_meta,
    redact_sensitive_payload,
    verify_lemma_proof_receipt,
)
from kanban.security.lemmas.rls_prover import (
    RlsEquivalenceReport,
    RlsTableProof,
    RlsVerdict,
)
from kanban.security.lemmas.types import (
    ComplexityMetrics,
    CounterexampleModel,
    LemmaDomain,
    LemmaProofResult,
    LemmaTier,
    ProofVerdict,
)
from kanban.services.activity import ActivityEventType, record_lemma_receipt
from kanban.services.lemma_receipts import list_workspace_lemma_receipts
from kanban.settings import Settings
from kanban.tests.security.helpers import create_project, create_registered_object

if TYPE_CHECKING:
    from sqlalchemy.ext.asyncio import AsyncEngine, AsyncSession


def _syn(*parts: str) -> str:
    """Dynamically construct synthetic test strings so secret scanners never see raw literals."""
    return "".join(parts)


@pytest.fixture
def key_material() -> KeyMaterial:
    """Provide deterministic synthetic KeyMaterial for tests."""
    return KeyMaterial(
        master_kek=bytes(range(32)),
        master_kek_kid="kek-test-v1",
        auth_pepper=bytes(range(32, 64)),
        session_hmac_key=bytes(range(64, 96)),
    )


async def _seed_admin_test_env(
    session: AsyncSession,
) -> dict[str, uuid.UUID]:
    """Seed workspace, project, issue, SERVER_ADMIN, WORKSPACE_ADMIN, PROJECT_ADMIN, MEMBER."""
    ws_id = uuid.uuid4()
    other_ws_id = uuid.uuid4()
    await session.execute(
        text("INSERT INTO workspaces (id, slug, name) VALUES (:id, :slug, :name)"),
        {"id": ws_id, "slug": f"ws-lem-{ws_id.hex[:8]}", "name": "Lemma Test WS"},
    )
    await session.execute(
        text("INSERT INTO workspaces (id, slug, name) VALUES (:id, :slug, :name)"),
        {"id": other_ws_id, "slug": f"ws-oth-{other_ws_id.hex[:8]}", "name": "Other WS"},
    )

    ids: dict[str, uuid.UUID] = {"ws_id": ws_id, "other_ws_id": other_ws_id}

    async def _make_user(
        key: str, target_ws: uuid.UUID, role: str, scope: str, proj_id: uuid.UUID | None = None
    ) -> uuid.UUID:
        uid = uuid.uuid4()
        await session.execute(
            text(
                "SELECT register_object('user'::object_kind, :ws_id, NULL, :ckey, :title, :u_id, :u_id)"
            ),
            {
                "ws_id": target_ws,
                "ckey": f"usr-{uid.hex}",
                "title": key,
                "u_id": uid,
            },
        )
        await session.execute(
            text(
                "INSERT INTO principals (id, principal_type, workspace_id, display_name, status) "
                "VALUES (:id, 'USER', :ws_id, :name, 'ACTIVE')"
            ),
            {"id": uid, "ws_id": target_ws, "name": f"User {key}"},
        )
        await session.execute(
            text(
                "INSERT INTO users (id, object_type, principal_type, workspace_id, email) "
                "VALUES (:id, 'user', 'USER', :ws_id, :email)"
            ),
            {"id": uid, "ws_id": target_ws, "email": f"{key}-{uid.hex[:6]}@example.test"},
        )
        await session.execute(
            text(
                "INSERT INTO role_bindings (id, workspace_id, principal_id, role, scope_type, project_id) "
                "VALUES (:id, :ws_id, :p_id, :role, :scope, :proj_id)"
            ),
            {
                "id": uuid.uuid4(),
                "ws_id": target_ws,
                "p_id": uid,
                "role": role,
                "scope": scope,
                "proj_id": proj_id,
            },
        )
        await session.execute(
            text("SELECT kb_auth.totp_enroll(:p_id, :blob, :dek, 'kek-v1')"),
            {"p_id": uid, "blob": b"\x01" + b"\x00" * 28, "dek": b"\x02" * 32},
        )
        tid = (
            await session.execute(
                text("SELECT id FROM totp_factors WHERE principal_id = :p_id"),
                {"p_id": uid},
            )
        ).scalar_one()
        await session.execute(
            text("SELECT kb_auth.totp_confirm(:f_id, 100)"),
            {"f_id": tid},
        )
        ids[key] = uid
        return uid

    sa_id = await _make_user("sa", ws_id, "SERVER_ADMIN", "server")
    await _make_user("wa", ws_id, "WORKSPACE_ADMIN", "workspace")
    await _make_user("member", ws_id, "WORKSPACE_MEMBER", "workspace")
    await _make_user("outsider", other_ws_id, "WORKSPACE_MEMBER", "workspace")

    # Project and registered issue object in ws_id
    proj_ident = f"LP{uuid.uuid4().hex[:4].upper()}"
    proj_id = await create_project(
        session,
        ws_id,
        identifier=proj_ident,
        name="Lemma Proj",
        created_by_id=sa_id,
    )
    ids["proj_id"] = proj_id

    await _make_user("pa", ws_id, "PROJECT_ADMIN", "project", proj_id=proj_id)

    issue_id = await create_registered_object(
        session,
        ws_id,
        kind="issue",
        key=f"{proj_ident}-1",
        title="Lemma Issue",
        project_id=proj_id,
        created_by_id=sa_id,
    )
    ids["issue_id"] = issue_id
    await session.execute(
        text("SELECT rebuild_effective_access_for_workspace(:ws_id)"),
        {"ws_id": ws_id},
    )
    return ids


def _build_test_app(
    pg_worker_db: AsyncEngine,
    key_material: KeyMaterial,
) -> tuple[FastAPI, RLSSessionFactory, SessionService]:
    factory = RLSSessionFactory(pg_worker_db)
    app = FastAPI()
    app.add_middleware(RequestIdMiddleware)
    app.add_middleware(CsrfMiddleware, session_hmac_key=key_material.session_hmac_key)
    app.add_exception_handler(ProblemException, problem_exception_handler)  # type: ignore[arg-type]
    app.include_router(build_v1_router(), prefix="/api/v1")

    session_service = SessionService(key_material.session_hmac_key)
    app.state.session_factory = factory
    app.state.principal_resolver = SessionCookieResolver(session_service, factory)
    app.state.session_service = session_service
    app.state.key_material = key_material
    app.state.settings = Settings(
        deployment_mode="production",
        public_base_url="https://kanban.example",
    )
    app.state.engine = pg_worker_db
    return app, factory, session_service


async def _set_session_cookies(  # noqa: PLR0913
    client: httpx.AsyncClient,
    factory: RLSSessionFactory,
    session_service: SessionService,
    *,
    principal_id: uuid.UUID,
    workspace_id: uuid.UUID,
    aal_level: int = 2,
) -> None:
    anon_ctx = RLSContext(principal_id=uuid.UUID(int=0), workspace_id=uuid.UUID(int=0), aal_level=1)
    async with factory.session(anon_ctx) as sess:
        created = await session_service.create_after_login(
            sess,
            principal_id=principal_id,
            workspace_id=workspace_id,
            aal_level=aal_level,
            mfa_pending=False,
        )
        await sess.commit()
    client.cookies.set(SESSION_COOKIE_NAME, created.cookie_val)
    client.cookies.set(CSRF_COOKIE_NAME, created.csrf_token)
    client.headers[CSRF_HEADER_NAME] = created.csrf_token


def test_lemma_receipt_scrubbing_surrogates_hmac_size_and_perf() -> None:
    """Verify deep lone-surrogate rejection, dict-key redaction, residual scan, HMAC, and <=4096B."""
    root_sha, _const_sha, _spec_hashes = get_cached_catalog_digest_meta()
    ws_id = uuid.uuid4()
    other_ws_id = uuid.uuid4()
    kek = bytes(range(32))

    # 1. Positive receipt build + offline verification + CRYP-01 HMAC + latency
    t0 = time.perf_counter()
    receipt = build_lemma_proof_receipt(
        theorem_id="THM_ZERO_CROSS_TENANT_AND_ENUMERATION_LEAK",
        discharged_lemmas=("LEM_RLS_RESTRICTIVE_ISOLATION_AND_SYMMETRY",),
        spec_tree_sha256=root_sha,
        verdict="PROVEN",
        request_id="req-12345678",
        principal_id=uuid.uuid4(),
        workspace_id=ws_id,
        object_id=uuid.uuid4(),
        capability_mask=31,
        capabilities=("VIEW", "COMMENT", "EDIT", "TRANSITION", "LINK"),
        fencing_token=7,
        delegation_depth=1,
        credential_fingerprint_12="abcdef012345",
        master_kek=kek,
        master_kek_kid="kek-v1",
    )
    elapsed_ms = (time.perf_counter() - t0) * 1000.0
    assert elapsed_ms < 25.0  # Generous CI headroom for single call
    r_dict = receipt.to_dict()
    assert (
        len(json.dumps(r_dict, sort_keys=True, separators=(",", ":")).encode("utf-8"))
        <= MAX_RECEIPT_BYTES
    )
    assert verify_lemma_proof_receipt(r_dict) is True
    assert verify_lemma_proof_receipt(r_dict, master_kek=kek, expected_workspace_id=ws_id) is True
    assert (
        verify_lemma_proof_receipt(r_dict, master_kek=kek, expected_workspace_id=other_ws_id)
        is False
    )
    tampered = dict(r_dict)
    tampered["capability_mask"] = 255
    assert verify_lemma_proof_receipt(tampered) is False
    assert verify_lemma_proof_receipt(tampered, master_kek=kek) is False

    # 2. Dict-key split bypass redaction + scrubber tests (dynamically assembled secrets)
    adm_tok = _syn("kb_", "adm_", "A1b2C3d4E5f6G7h8I9j0K1l2")
    eph_tok = _syn("kb_", "agt_eph_", "Z9y8X7w6V5u4T3s2R1q0P9o8")
    shr_tok = _syn("shr_", "a" * 36)
    jwt_tok = _syn(
        "eyJhbGci",
        "OiJIUzI1NiJ9",
        ".",
        "eyJzdWIi",
        "OiIxMjM0NTY3ODkwIn0",
        ".",
        "SflKxwRJSMeKKF2QT4fwpMeJf36POk6yJV_adQssw5c",
    )
    cookie_val = _syn("__Host-kb_session=", "x" * 24)
    pem_tok = _syn("-----BEGIN ", "RSA PRIVATE KEY-----\nMIIE\n-----END ", "RSA PRIVATE KEY-----")

    dirty_dict = {
        "cookie": _syn("opaque-", "cookie-value-123"),
        "__Host-kb_session": _syn("raw-", "session-value"),
        "nested": [
            adm_tok,
            eph_tok,
            shr_tok,
            jwt_tok,
            cookie_val,
            pem_tok,
            {"s": frozenset({"ok"})},
        ],
    }
    cleaned = redact_sensitive_payload(dirty_dict, verdict_nonce="n123")
    cleaned_str = json.dumps(cleaned)
    assert cleaned["cookie"] == "[REDACTED:SENSITIVE_KEY]"
    assert cleaned["__Host-kb_session"] == "[REDACTED:SENSITIVE_KEY]"
    for raw_sec in (adm_tok, eph_tok, shr_tok, jwt_tok, pem_tok, "opaque-cookie-value-123"):
        assert raw_sec not in cleaned_str

    # 3. Short (<6 char) verdict_nonce rejected fail-closed by post-scrub scan
    with pytest.raises(ReceiptValidationError) as exc_short:
        build_lemma_proof_receipt(
            theorem_id="THM_TEST",
            discharged_lemmas=("abc",),
            spec_tree_sha256=root_sha,
            verdict="PROVEN",
            verdict_nonce="abc",
        )
    assert exc_short.value.code == "RECEIPT_SECRET_FORBIDDEN"

    # 4. Lone UTF-16 surrogates rejected BEFORE scrubbing (values, dict keys, sets)
    for bad_input in ("\ud800", {"\ud800": "v"}, {"k": "\udfff"}, frozenset({"\ud800"})):
        with pytest.raises(ReceiptValidationError) as exc_surr:
            redact_sensitive_payload(bad_input)
        assert exc_surr.value.code == "INVALID_UTF8_SURROGATE"

    with pytest.raises(ReceiptValidationError) as exc_surr2:
        build_lemma_proof_receipt(
            theorem_id="THM_\ud800",
            discharged_lemmas=(),
            spec_tree_sha256=root_sha,
            verdict="PROVEN",
        )
    assert exc_surr2.value.code == "INVALID_UTF8_SURROGATE"

    # 5. Scalar validation guards
    with pytest.raises(ReceiptValidationError):
        build_lemma_proof_receipt(
            theorem_id="T", discharged_lemmas=(), spec_tree_sha256=root_sha, verdict="BOGUS"
        )
    with pytest.raises(ReceiptValidationError):
        build_lemma_proof_receipt(
            theorem_id="T",
            discharged_lemmas=(),
            spec_tree_sha256=root_sha,
            verdict="PROVEN",
            capability_mask=-1,
        )
    with pytest.raises(ReceiptValidationError):
        build_lemma_proof_receipt(
            theorem_id="T",
            discharged_lemmas=(),
            spec_tree_sha256=root_sha,
            verdict="PROVEN",
            delegation_depth=True,
        )
    with pytest.raises(ReceiptValidationError):
        build_lemma_proof_receipt(
            theorem_id="T",
            discharged_lemmas=(),
            spec_tree_sha256=root_sha,
            verdict="PROVEN",
            fencing_token=True,
        )
    with pytest.raises(ReceiptValidationError):
        build_lemma_proof_receipt(
            theorem_id="T",
            discharged_lemmas=(),
            spec_tree_sha256=root_sha,
            verdict="PROVEN",
            duration_us=-5,
        )
    with pytest.raises(ReceiptValidationError):
        build_lemma_proof_receipt(
            theorem_id="T",
            discharged_lemmas=(),
            spec_tree_sha256=root_sha,
            verdict="PROVEN",
            credential_fingerprint_12="NOTHEX",
        )

    # 6. >4096 byte cap fails closed without truncating JSON
    with pytest.raises(ReceiptValidationError) as exc_big:
        build_lemma_proof_receipt(
            theorem_id="THM_BIG",
            discharged_lemmas=tuple(f"LEMMA_{i:04d}_{'X' * 40}" for i in range(100)),
            spec_tree_sha256=root_sha,
            verdict="PROVEN",
        )
    assert exc_big.value.code == "RECEIPT_TOO_LARGE"

    # 7. verify_lemma_proof_receipt rejects malformed inputs
    assert verify_lemma_proof_receipt("not-a-dict") is False
    assert verify_lemma_proof_receipt({"schema_version": "bad"}) is False
    assert verify_lemma_proof_receipt({**r_dict, "theorem_id": "\ud800"}) is False
    assert verify_lemma_proof_receipt({**r_dict, "receipt_sha256": "bad"}) is False
    assert verify_lemma_proof_receipt({**r_dict, "credential_fingerprint_12": "BAD"}) is False
    assert (
        verify_lemma_proof_receipt({**r_dict, "receipt_hmac_sha256": "bad"}, master_kek=kek)
        is False
    )
    assert verify_lemma_proof_receipt({**r_dict, "workspace_id": 123}, master_kek=kek) is False
    assert verify_lemma_proof_receipt({**r_dict, "theorem_id": "X" * 5000}) is False
    # Forged scalars or non-ASCII workspace_id with recomputed receipt_sha256 must return False
    from kanban.security.lemmas.receipts import _compute_receipt_sha256  # noqa: PLC0415

    for forged_patch in (
        {"verdict": "BOGUS"},
        {"capability_mask": -1},
        {"spec_tree_sha256": "not-hex"},
        {"workspace_id": "ws-cafe-\u00e9"},
    ):
        forged_dict = {**r_dict, **forged_patch}
        forged_dict["receipt_sha256"] = _compute_receipt_sha256(forged_dict)
        assert verify_lemma_proof_receipt(forged_dict, master_kek=kek) is False
    # Post-scrub residual secret check on un-scrubbed tampered dictionary
    assert (
        verify_lemma_proof_receipt({**r_dict, "theorem_id": _syn("kb_", "val_", "1234567890")})
        is False
    )
    assert LemmaProofReceiptOut.from_receipt(receipt).receipt_sha256 == receipt.receipt_sha256


@pytest.mark.asyncio
async def test_admin_lemmas_api_aal2_rbac_redaction_ledger_and_manifest(
    pg_worker_db: AsyncEngine,
    key_material: KeyMaterial,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Test GET/POST lemmas, receipts, diagnostics lemma_security, and AccessManifest proof_receipt."""
    app, factory, session_service = _build_test_app(pg_worker_db, key_material)
    anon_ctx = RLSContext(principal_id=uuid.UUID(int=0), workspace_id=uuid.UUID(int=0), aal_level=1)

    async with factory.session(anon_ctx) as sess:
        ids = await _seed_admin_test_env(sess)
        await sess.commit()

    ws_id = ids["ws_id"]
    transport = httpx.ASGITransport(app=app)
    async with httpx.AsyncClient(transport=transport, base_url="http://test") as client:
        # 1. Unauthenticated -> 401
        assert (await client.get("/api/v1/admin/security/lemmas")).status_code == 401

        # 2. AAL1 SERVER_ADMIN -> 403 AAL2_REQUIRED
        await _set_session_cookies(
            client,
            factory,
            session_service,
            principal_id=ids["sa"],
            workspace_id=ws_id,
            aal_level=1,
        )
        res_aal1 = await client.get("/api/v1/admin/security/lemmas")
        assert res_aal1.status_code == 403
        assert res_aal1.json()["code"] in ("AAL2_REQUIRED", "MFA_ENROLLMENT_REQUIRED")

        # 3. AAL2 MEMBER -> 403
        await _set_session_cookies(
            client,
            factory,
            session_service,
            principal_id=ids["member"],
            workspace_id=ws_id,
            aal_level=2,
        )
        assert (await client.get("/api/v1/admin/security/lemmas")).status_code == 403

        # 4. AAL2 PROJECT_ADMIN -> 403 (blocked by require_workspace_or_server_admin_aal2)
        await _set_session_cookies(
            client,
            factory,
            session_service,
            principal_id=ids["pa"],
            workspace_id=ws_id,
            aal_level=2,
        )
        assert (await client.get("/api/v1/admin/security/lemmas")).status_code == 403
        assert (
            await client.post("/api/v1/admin/security/lemmas/verify", json={})
        ).status_code == 403
        assert (await client.get("/api/v1/admin/security/lemmas/receipts")).status_code == 403

        # 5. AAL2 WORKSPACE_ADMIN -> 200 GET (caller_can_reverify=False), 403 POST /verify
        await _set_session_cookies(
            client,
            factory,
            session_service,
            principal_id=ids["wa"],
            workspace_id=ws_id,
            aal_level=2,
        )
        res_wa_get = await client.get("/api/v1/admin/security/lemmas")
        assert res_wa_get.status_code == 200
        assert res_wa_get.headers.get("cache-control") == "no-store"
        wa_data = res_wa_get.json()
        assert wa_data["schema_version"] == "kb-lemma-report/v1"
        assert wa_data["verification_mode"] == "cached"
        assert wa_data["caller_can_reverify"] is False
        assert wa_data["summary"]["total_lemmas"] >= 20
        assert (
            await client.post("/api/v1/admin/security/lemmas/verify", json={})
        ).status_code == 403

        # 6. AAL2 SERVER_ADMIN -> 200 GET + POST /verify + hash-chained verify_activity_chain
        await _set_session_cookies(
            client,
            factory,
            session_service,
            principal_id=ids["sa"],
            workspace_id=ws_id,
            aal_level=2,
        )
        res_sa_get = await client.get("/api/v1/admin/security/lemmas")
        assert res_sa_get.status_code == 200
        sa_data = res_sa_get.json()
        assert sa_data["caller_can_reverify"] is True
        assert sa_data["all_proven"] is True
        assert sa_data["rls_equivalence_summary"]["executed"] is True

        # Unknown lemma_id -> 422 UNKNOWN_SECURITY_LEMMA
        res_unknown = await client.post(
            "/api/v1/admin/security/lemmas/verify",
            json={"lemma_ids": ["NON_EXISTENT_LEMMA_ID"]},
        )
        assert res_unknown.status_code == 422
        assert res_unknown.json()["code"] == "UNKNOWN_SECURITY_LEMMA"

        # Subset verify with SMT2 export
        res_verify = await client.post(
            "/api/v1/admin/security/lemmas/verify",
            json={
                "lemma_ids": ["THM_ZERO_CROSS_TENANT_AND_ENUMERATION_LEAK"],
                "drt_samples_per_lemma": 32,
                "complexity_permutations": 2,
                "include_rls": True,
                "include_smt2": True,
            },
        )
        assert res_verify.status_code == 200
        assert res_verify.headers.get("cache-control") == "no-store"
        v_data = res_verify.json()
        assert v_data["verification_mode"] == "live"
        assert v_data["receipt"]["theorem_id"] == "ADMIN_SECURITY_LEMMA_SUITE"
        assert v_data["receipt"]["receipt_hmac_sha256"] is not None
        assert "THM_ZERO_CROSS_TENANT_AND_ENUMERATION_LEAK" in v_data["smt2_bundle"]
        assert (
            "(set-logic QF_BV)"
            in v_data["smt2_bundle"]["THM_ZERO_CROSS_TENANT_AND_ENUMERATION_LEAK"]
        )

        # Full verify without SMT2
        res_verify_full = await client.post(
            "/api/v1/admin/security/lemmas/verify",
            json={"drt_samples_per_lemma": 16, "complexity_permutations": 1, "include_rls": False},
        )
        assert res_verify_full.status_code == 200
        assert res_verify_full.json()["smt2_bundle"] is None

        # Verify activity hash chain remains valid
        async with factory.session(
            RLSContext(principal_id=ids["sa"], workspace_id=ws_id, aal_level=2)
        ) as sess:
            chain_row = (
                (
                    await sess.execute(
                        text("SELECT is_valid, checked_rows FROM verify_activity_chain(:ws_id)"),
                        {"ws_id": ws_id},
                    )
                )
                .mappings()
                .one()
            )
            assert chain_row["is_valid"] is True
            assert chain_row["checked_rows"] >= 2

        # Receipts listing + bad verdict filter
        res_bad_verdict = await client.get("/api/v1/admin/security/lemmas/receipts?verdict=BOGUS")
        assert res_bad_verdict.status_code == 422
        assert res_bad_verdict.json()["code"] == "INVALID_PROOF_RECEIPT"

        res_receipts = await client.get(
            "/api/v1/admin/security/lemmas/receipts?limit=10&verdict=PROVEN"
        )
        assert res_receipts.status_code == 200
        rec_data = res_receipts.json()
        assert rec_data["schema_version"] == "kb-lemma-receipts/v1"
        assert rec_data["count"] >= 2
        assert all(item["integrity_verified"] is True for item in rec_data["items"])
        # Ensure SMT2 was never persisted inside activity_records payloads
        assert "(set-logic QF_BV)" not in json.dumps(rec_data)

        # 7. Diagnostics lemma_security subsystem uses flat scalars only
        res_diag = await client.get("/api/v1/admin/diagnostics")
        assert res_diag.status_code == 200
        diag_sub = res_diag.json()["subsystems"]["lemma_security"]
        assert diag_sub["subsystem"] == "lemma_security"
        assert diag_sub["status"] in ("healthy", "degraded", "unhealthy")
        for val in diag_sub["details"].values():
            assert isinstance(val, (bool, int, float, str))

        # 8. AccessManifest.proof_receipt on authorized object + 25.0ms 404 anti-enumeration
        res_acc = await client.get(f"/api/v1/objects/{ids['issue_id']}/access")
        assert res_acc.status_code == 200
        acc_data = res_acc.json()
        pr = acc_data["proof_receipt"]
        assert pr is not None
        assert pr["verdict"] == "PROVEN"
        assert pr["theorem_id"] == "THM_ZERO_CROSS_TENANT_AND_ENUMERATION_LEAK"
        assert pr["fencing_token"] is None
        assert pr["receipt_hmac_sha256"] is None
        assert pr["principal_id"] is None
        assert pr["duration_us"] == 0
        assert pr["request_id"] == res_acc.headers["x-request-id"]
        assert pr["complete_sharing_verified"] is True
        assert verify_lemma_proof_receipt(pr) is True

        await _set_session_cookies(
            client,
            factory,
            session_service,
            principal_id=ids["outsider"],
            workspace_id=ids["other_ws_id"],
            aal_level=1,
        )
        t_start = time.perf_counter()
        res_404 = await client.get(f"/api/v1/objects/{ids['issue_id']}/access")
        elapsed_ms = (time.perf_counter() - t_start) * 1000.0
        assert res_404.status_code == 404
        assert elapsed_ms >= 23.0

        # 9. Verify WORKSPACE_ADMIN redaction when RLS / counterexample findings exist
        await _set_session_cookies(
            client,
            factory,
            session_service,
            principal_id=ids["wa"],
            workspace_id=ws_id,
            aal_level=2,
        )
        fake_rls = RlsEquivalenceReport(
            overall_verdict=RlsVerdict.LEAK,
            all_proven=False,
            counts={"PROVEN": 1, "LEAK": 1},
            role_violations=("secret_role_bypass",),
            secdef_violations=("kb_auth.secret_fn()",),
            exposed_view_violations=("public.secret_view",),
            tables=(
                RlsTableProof(
                    table_name="secret_tbl",
                    verdict=RlsVerdict.LEAK,
                    is_partition=False,
                    parent_table=None,
                    is_isolated_owner_table=False,
                    row_security_enabled=False,
                    force_row_security=False,
                    has_restrictive_workspace_guard=False,
                    permissive_or_widening_detected=True,
                    update_using_with_check_symmetric=False,
                    unbound_workspace_leak_detected=True,
                    reasons=("leak_reason",),
                ),
            ),
            equivalence_probes_executed=False,
            equivalence_probes=(),
        )

        async def _fake_rls(*_a: object, **_kw: object) -> RlsEquivalenceReport:
            return fake_rls

        monkeypatch.setattr(admin_lemmas_mod, "verify_rls_catalog_equivalence", _fake_rls)
        res_wa_redacted = await client.get("/api/v1/admin/security/lemmas")
        assert res_wa_redacted.status_code == 200
        rls_wa = res_wa_redacted.json()["rls_equivalence_summary"]
        assert rls_wa["redacted"] is True
        assert rls_wa["violation_count"] == 4
        assert rls_wa["violations"] == []
        assert rls_wa["role_violations"] == []
        assert rls_wa["table_findings"] == []

        # Also test serialize_report counterexample redaction & DRT mismatch redaction
        dag = build_canonical_lemma_dag()
        p_rep, d_rep, v_at = admin_lemmas_mod.get_cached_lemma_proof_snapshot()
        first_spec = dag.topological_specs()[0]
        fake_p_res = LemmaProofResult(
            lemma_id=first_spec.lemma_id,
            tier=LemmaTier.SOURCES,
            domain=LemmaDomain.AUTH_AAL2,
            spec_sha256=first_spec.spec_sha256,
            merkle_sha256=dag.merkle_hash_for(first_spec.lemma_id),
            verdict=ProofVerdict.COUNTEREXAMPLE,
            non_vacuous_witness=None,
            counterexample=CounterexampleModel(assignments={"x": 1}, decoded_summary="leak"),
            complexity=ComplexityMetrics(
                permutations_checked=1,
                seed_node_counts=(1,),
                max_bdd_nodes=1,
                mean_bdd_nodes=1.0,
                node_count_cv=0.0,
                solve_time_ms=0.1,
                stable=True,
            ),
            canaries_killed=0,
            canaries_total=0,
        )
        fake_report = type(p_rep)(
            schema_version=p_rep.schema_version,
            catalog_merkle_root=p_rep.catalog_merkle_root,
            reflected_constants_sha256=p_rep.reflected_constants_sha256,
            all_proven=False,
            total_duration_ms=1.0,
            results=(fake_p_res, *p_rep.results[1:]),
            summary_counts=p_rep.summary_counts,
        )
        wa_serialized = admin_lemmas_mod._serialize_report(  # noqa: SLF001
            dag=dag,
            proof_report=fake_report,
            drt_report=d_rep,
            rls_report=fake_rls,
            verified_at=v_at,
            verification_mode="cached",
            is_server_admin=False,
        )
        first_node = next(n for n in wa_serialized.lemmas if n.lemma_id == first_spec.lemma_id)
        assert first_node.counterexample_redacted is True
        assert first_node.counterexample is None

        # 10. Test direct record_lemma_receipt validations and object_id filtering
        async with factory.session(
            RLSContext(principal_id=ids["sa"], workspace_id=ws_id, aal_level=2)
        ) as sess:
            root_sha, _, _ = get_cached_catalog_digest_meta()
            rec_obj = build_lemma_proof_receipt(
                theorem_id="THM_UNIT",
                discharged_lemmas=("LEM_A",),
                spec_tree_sha256=root_sha,
                verdict="PROVEN",
                workspace_id=ws_id,
                object_id=ids["issue_id"],
                principal_id=ids["sa"],
            )
            await record_lemma_receipt(
                sess,
                receipt=rec_obj,
                event_type=ActivityEventType.LEMMA_POLICY_DENIED,
                workspace_id=ws_id,
                object_id=ids["issue_id"],
                actor_principal_id=ids["sa"],
            )
            listed = await list_workspace_lemma_receipts(
                sess,
                workspace_id=ws_id,
                object_id=ids["issue_id"],
                is_server_admin=False,
            )
            assert any(row.object_id == ids["issue_id"] for row in listed)
            with pytest.raises(ValueError, match="Unsupported lemma activity event type"):
                await record_lemma_receipt(
                    sess, receipt=rec_obj, event_type=ActivityEventType.ISSUE_CREATED
                )
            with pytest.raises(TypeError, match="LemmaProofReceipt"):
                await record_lemma_receipt(sess, receipt="bad")

            # Cover lemma_receipts.py fallback/guard branches (workspace/actor/non-object/tamper/size)
            from dataclasses import replace as dc_replace  # noqa: PLC0415

            from kanban.services.lemma_receipts import (  # noqa: PLC0415
                record_lemma_receipt as svc_record_receipt,
            )

            await svc_record_receipt(
                sess,
                receipt=rec_obj,
                event_type=ActivityEventType.LEMMA_WITNESS_VIOLATION,
                workspace_id=None,
                object_id=uuid.uuid4(),
                actor_principal_id=None,
            )
            tampered_rec = dc_replace(rec_obj, capability_mask=999)
            with pytest.raises(ReceiptValidationError) as exc_inv:
                await svc_record_receipt(sess, receipt=tampered_rec, workspace_id=ws_id)
            assert exc_inv.value.code == "INVALID_PROOF_RECEIPT"
            oversized_rec = dc_replace(
                rec_obj,
                discharged_lemmas=tuple(f"L_{i:04d}_{'X' * 40}" for i in range(100)),
            )
            with pytest.raises(ReceiptValidationError) as exc_big:
                await svc_record_receipt(sess, receipt=oversized_rec, workspace_id=ws_id)
            assert exc_big.value.code == "RECEIPT_TOO_LARGE"
            no_ws_rec = build_lemma_proof_receipt(
                theorem_id="THM_NO_WS",
                discharged_lemmas=("LEM_A",),
                spec_tree_sha256=root_sha,
                verdict="PROVEN",
                workspace_id=None,
            )
            with pytest.raises(ValueError, match="workspace_id"):
                await svc_record_receipt(sess, receipt=no_ws_rec, workspace_id=None)

            # Cross-workspace actor redaction for WORKSPACE_ADMIN & encrypted payload safety
            cross_rec = build_lemma_proof_receipt(
                theorem_id="THM_CROSS",
                discharged_lemmas=("LEM_A",),
                spec_tree_sha256=root_sha,
                verdict="PROVEN",
                workspace_id=ws_id,
                principal_id=ids["outsider"],
            )
            await svc_record_receipt(
                sess,
                receipt=cross_rec,
                event_type=ActivityEventType.LEMMA_VERIFICATION_EXECUTED,
                workspace_id=ws_id,
                actor_principal_id=ids["outsider"],
            )
            ws_rows = await list_workspace_lemma_receipts(
                sess,
                workspace_id=ws_id,
                is_server_admin=False,
            )
            restricted_rows = [r for r in ws_rows if r.actor_display_name == "Restricted Principal"]
            assert restricted_rows
            assert all(r.actor_principal_id is None for r in restricted_rows)

            # Direct check: RLS-hidden actor (actor_ws is None) also redacts actor UUID & label
            from unittest.mock import AsyncMock, MagicMock  # noqa: PLC0415

            hidden_actor_id = uuid.uuid4()
            fake_exec_res = MagicMock()
            fake_exec_res.mappings.return_value.all.return_value = [
                {
                    "activity_id": uuid.uuid4(),
                    "created_at": ws_rows[0].created_at,
                    "event_type": "LEMMA_VERIFICATION_EXECUTED",
                    "workspace_id": ws_id,
                    "object_id": None,
                    "object_type": None,
                    "canonical_key": None,
                    "actor_principal_id": hidden_actor_id,
                    "actor_display_name": None,
                    "actor_workspace_id": None,
                    "payload": cross_rec.to_dict(),
                    "encryption_ver": 0,
                }
            ]
            fake_sess = AsyncMock()
            fake_sess.execute.return_value = fake_exec_res
            hidden_rows = await list_workspace_lemma_receipts(
                fake_sess, workspace_id=ws_id, is_server_admin=False
            )
            assert hidden_rows[0].actor_display_name == "Restricted Principal"
            assert hidden_rows[0].actor_principal_id is None

            # Verify subset _serialize_report honors upstream DRT failure (BLOCKING-3)
            from kanban.security.lemmas.drt import DrtSuiteReport  # noqa: PLC0415

            bad_drt = DrtSuiteReport(
                seed_hex=d_rep.seed_hex,
                samples_per_lemma=d_rep.samples_per_lemma,
                all_passed=False,
                total_samples_checked=d_rep.total_samples_checked,
                duration_ms=d_rep.duration_ms,
                results=d_rep.results,
            )
            subset_serialized = admin_lemmas_mod._serialize_report(  # noqa: SLF001
                dag=dag,
                proof_report=p_rep,
                drt_report=bad_drt,
                rls_report=None,
                verified_at=v_at,
                verification_mode="live",
                is_server_admin=True,
                filter_ids={"THM_ZERO_CROSS_TENANT_AND_ENUMERATION_LEAK"},
            )
            assert subset_serialized.all_proven is False

            # Explicit bound & draft attachment AccessManifest.proof_receipt check (NB-3)
            from database.models.attachments import Attachment  # noqa: PLC0415
            from database.models.base import ObjectKind  # noqa: PLC0415
            from kanban.api.deps import PrincipalContext  # noqa: PLC0415
            from kanban.security.access_manifest import (  # noqa: PLC0415
                build_access_manifest,
                build_attachment_access_manifest,
            )

            sa_ctx = PrincipalContext(
                principal_id=ids["sa"],
                workspace_id=ws_id,
                token_scopes=("session",),
            )
            draft_att = Attachment(
                id=uuid.uuid4(),
                workspace_id=ws_id,
                project_id=ids["proj_id"],
                owner_object_id=None,
                owner_object_type=None,
                uploaded_by_id=ids["sa"],
                original_filename="draft.png",
                content_type="image/png",
                byte_size=12,
                blob_sha256=b"\x01" * 32,
                storage_key="sha256/01/01/" + ("01" * 32),
            )
            draft_man = await build_attachment_access_manifest(sess, sa_ctx, draft_att)
            assert draft_man.proof_receipt is not None
            assert draft_man.proof_receipt.object_id == str(draft_att.id)
            assert (
                "INV_ACTIVITY_HASH_CHAIN_AND_UOG_CONSERVATION"
                in draft_man.proof_receipt.discharged_lemmas
            )
            bound_att = Attachment(
                id=uuid.uuid4(),
                workspace_id=ws_id,
                project_id=ids["proj_id"],
                owner_object_id=ids["proj_id"],
                owner_object_type=ObjectKind.PROJECT,
                uploaded_by_id=ids["sa"],
                original_filename="bound.png",
                content_type="image/png",
                byte_size=12,
                blob_sha256=b"\x02" * 32,
                storage_key="sha256/02/02/" + ("02" * 32),
            )
            bound_man = await build_attachment_access_manifest(sess, sa_ctx, bound_att)
            assert bound_man.proof_receipt is not None
            assert bound_man.proof_receipt.object_id == str(bound_att.id)
            assert (
                "INV_ACTIVITY_HASH_CHAIN_AND_UOG_CONSERVATION"
                in bound_man.proof_receipt.discharged_lemmas
            )
            # Embedded AccessManifest.proof_receipt without explicit request_id is deterministic
            # across repeated calls (batch/single and multi-GET parity).
            man_a = await build_access_manifest(sess, sa_ctx, ids["issue_id"])
            man_b = await build_access_manifest(sess, sa_ctx, ids["issue_id"])
            assert man_a.proof_receipt is not None
            assert man_b.proof_receipt is not None
            assert man_a.proof_receipt.request_id is None
            assert man_a.proof_receipt.duration_us == 0
            assert man_a.proof_receipt.model_dump() == man_b.proof_receipt.model_dump()
            enc_id = uuid.uuid4()
            await sess.execute(
                text(
                    "SELECT append_activity("
                    "  :ws, NULL, NULL, :actor, 'LEMMA_POLICY_DENIED',"
                    "  CAST(:payload AS jsonb), CAST(1 AS smallint),"
                    "  :ct, :nonce, :aad_sha, :act_id"
                    ")"
                ),
                {
                    "ws": ws_id,
                    "actor": ids["sa"],
                    "payload": json.dumps({"encrypted": True, "v": 1}),
                    "ct": b"\x01\x02",
                    "nonce": b"\x00" * 12,
                    "aad_sha": b"\x00" * 32,
                    "act_id": enc_id,
                },
            )
            enc_rows = await list_workspace_lemma_receipts(sess, workspace_id=ws_id, limit=50)
            enc_match = next(r for r in enc_rows if r.activity_id == enc_id)
            assert enc_match.integrity_verified is False
            assert enc_match.receipt == {}

        # 11. Concurrency semaphore 429 guard check
        sem = admin_lemmas_mod._get_verify_semaphore(app.state)  # noqa: SLF001
        await sem.acquire()
        await sem.acquire()
        try:
            await _set_session_cookies(
                client,
                factory,
                session_service,
                principal_id=ids["sa"],
                workspace_id=ws_id,
                aal_level=2,
            )
            res_429 = await client.post("/api/v1/admin/security/lemmas/verify", json={})
            assert res_429.status_code == 429
            assert res_429.json()["code"] == "PROBE_CONCURRENCY_LIMIT"
        finally:
            sem.release()
            sem.release()
            await asyncio.sleep(0)
