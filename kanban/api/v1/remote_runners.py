# Copyright 2026 Kanban Platform Contributors
# Apache-2.0 License. See LICENSE for details.
"""REST & WebSocket endpoints for remote runner registry and hub (KB-P5-22a, S14.2, S11.4)."""

from __future__ import annotations

import asyncio
import base64
import binascii
import contextlib
import hashlib
import ipaddress
import json
import logging
import os
import re
import secrets
import urllib.parse
import uuid
from datetime import UTC, datetime, timedelta
from typing import Annotated, Any, Final

from cryptography import x509
from cryptography.exceptions import InvalidSignature
from cryptography.hazmat.primitives import hashes
from cryptography.hazmat.primitives.asymmetric import ec, ed25519, padding, rsa
from fastapi import APIRouter, Depends, Query, Request, status
from pydantic import BaseModel, ConfigDict, Field, field_validator
from sqlalchemy import select, text
from sqlalchemy.ext.asyncio import AsyncSession
from starlette.websockets import WebSocket, WebSocketDisconnect, WebSocketState

from database.models.remote_runner import RemoteRunner, RemoteRunnerEnrollmentToken
from database.session import RLSContext, RLSSessionFactory
from kanban.api.deps import PrincipalContext, get_rls_session
from kanban.api.problems import ProblemException, not_found
from kanban.auth.mfa.policy import require_admin_aal2
from kanban.logging import sanitize_log_arg
from kanban.runners.hub import (
    MAX_FRAME_BYTES,
    REVOKED_CLOSE_CODE,
    RUNNER_REVOCATION_CHANNEL,
    ChallengeHelloFrame,
    ChallengeResponseFrame,
    CrossRunnerJobForgeryError,
    HelloAckFrame,
    HelloFrame,
    RemoteRunnerExecutionError,
    RunnerAlreadyConnectedError,
    RunnerWssHub,
    extract_pg_dsn_from_session_factory,
    get_global_hub,
)
from kanban.runners.pki import (
    CertVerificationError,
    CsrValidationError,
    derive_runner_ca_pems,
    validate_and_sign_csr,
    verify_runner_client_cert_chain,
)
from kanban.security.client_ip import _is_trusted, _parse_trusted_networks
from kanban.security.keys import KeyMaterial, load_key_material

logger = logging.getLogger(__name__)

_POOL_SLUG_REGEX: Final[re.Pattern[str]] = re.compile(r"^[a-z0-9][a-z0-9-]{1,62}$")
_ENROLL_TOKEN_PREFIX: Final[str] = "kb_rnr_enroll_"  # noqa: S105
_MAX_ENROLL_TOKEN_CHARS: Final[int] = 128
_MAX_CSR_PEM_CHARS: Final[int] = 16_384
_MAX_CAPABILITIES_BYTES: Final[int] = 16_384
_DEFAULT_PROXY_CERT_HEADER: Final[str] = "x-client-cert-der-b64"
_ALLOWED_PROXY_CERT_HEADERS: Final[frozenset[str]] = frozenset(
    {"x-client-cert-der-b64", "x-client-cert-pem"}
)
_WS_RECHECK_INTERVAL_S: Final[float] = 30.0

router = APIRouter(tags=["remote-runners"])
admin_router = APIRouter(
    prefix="/admin/agent-runners",
    tags=["admin-agent-runners"],
    dependencies=[Depends(require_admin_aal2)],
)

Caller = Annotated[PrincipalContext, Depends(require_admin_aal2)]
Session = Annotated[AsyncSession, Depends(get_rls_session)]


# --- Schemas ---


class MintEnrollmentTokenRequest(BaseModel):
    """Payload to mint a new runner enrollment token."""

    model_config = ConfigDict(extra="forbid")

    pool_slug: str = Field(min_length=2, max_length=63)
    ttl_seconds: int = Field(default=900, ge=60, le=900)


class EnrollmentTokenResponse(BaseModel):
    """Single-use enrollment token response returned only once at creation."""

    id: uuid.UUID
    pool_slug: str
    enrollment_token: str
    expires_at: datetime
    created_at: datetime


class RemoteRunnerResponse(BaseModel):
    """Public representation of registered remote runner."""

    id: uuid.UUID
    workspace_id: uuid.UUID
    pool_slug: str
    hostname: str
    client_cert_sha256_hex: str
    cert_expires_at: datetime
    capabilities: dict[str, Any]
    status: str
    last_heartbeat_at: datetime | None
    revoked_at: datetime | None
    created_at: datetime


class EnrollRunnerRequest(BaseModel):
    """Payload for runner CSR exchange."""

    model_config = ConfigDict(extra="forbid")

    enrollment_token: str = Field(min_length=1, max_length=_MAX_ENROLL_TOKEN_CHARS)
    csr_pem: str = Field(min_length=1, max_length=_MAX_CSR_PEM_CHARS)
    hostname: str = Field(min_length=1, max_length=253)
    capabilities: dict[str, Any] = Field(default_factory=dict)

    @field_validator("capabilities")
    @classmethod
    def _validate_capabilities_bounds(cls, value: dict[str, Any]) -> dict[str, Any]:
        try:
            serialized = json.dumps(value, allow_nan=False, separators=(",", ":"))
        except (TypeError, ValueError) as exc:
            msg = f"capabilities must be valid JSON without NaN/Infinity: {exc}"
            raise ValueError(msg) from exc
        if len(serialized.encode("utf-8")) > _MAX_CAPABILITIES_BYTES:
            msg = f"capabilities serialized JSON exceeds {_MAX_CAPABILITIES_BYTES} bytes"
            raise ValueError(msg)
        return value


class EnrollRunnerResponse(BaseModel):
    """Issued client certificates and WSS connection URL for runner."""

    runner_id: uuid.UUID
    client_cert_pem: str
    ca_cert_pem: str
    wss_url: str


# --- Admin Routes (require_admin_aal2) ---


@admin_router.post(
    "/enrollment-tokens",
    status_code=status.HTTP_201_CREATED,
    response_model=EnrollmentTokenResponse,
    summary="Mint a single-use mTLS runner enrollment token",
)
async def mint_enrollment_token(
    body: MintEnrollmentTokenRequest,
    caller: Caller,
    session: Session,
) -> EnrollmentTokenResponse:
    """Mint single-use runner enrollment token valid for 60..900s."""
    if not _POOL_SLUG_REGEX.match(body.pool_slug):
        msg = f"Invalid pool slug '{body.pool_slug}': must match ^[a-z0-9][a-z0-9-]{{1,62}}$"
        code = "POOL_SLUG_INVALID"
        title = "Invalid Pool Slug"
        raise ProblemException(
            status=status.HTTP_422_UNPROCESSABLE_CONTENT,
            code=code,
            title=title,
            detail=msg,
        )

    b64_raw = secrets.token_urlsafe(32)
    plaintext_token = f"{_ENROLL_TOKEN_PREFIX}{b64_raw}"
    token_sha256 = hashlib.sha256(plaintext_token.encode("ascii")).digest()

    now = datetime.now(UTC)
    expires_at = now + timedelta(seconds=body.ttl_seconds)

    record = RemoteRunnerEnrollmentToken(
        workspace_id=caller.workspace_id,
        pool_slug=body.pool_slug,
        token_sha256=token_sha256,
        created_by_id=caller.principal_id,
        expires_at=expires_at,
        created_at=now,
    )
    session.add(record)
    await session.flush()

    return EnrollmentTokenResponse(
        id=record.id,
        pool_slug=record.pool_slug,
        enrollment_token=plaintext_token,
        expires_at=record.expires_at,
        created_at=record.created_at,
    )


@admin_router.get(
    "",
    response_model=list[RemoteRunnerResponse],
    summary="List registered remote runners in workspace",
)
async def list_remote_runners(
    caller: Caller,
    session: Session,
    pool_slug: Annotated[str | None, Query()] = None,
    runner_status: Annotated[str | None, Query(alias="status")] = None,
) -> list[RemoteRunnerResponse]:
    """List registered runners with optional pool_slug and status filtering."""
    stmt = (
        select(RemoteRunner)
        .where(RemoteRunner.workspace_id == caller.workspace_id)
        .order_by(RemoteRunner.created_at.desc())
    )
    if pool_slug is not None:
        stmt = stmt.where(RemoteRunner.pool_slug == pool_slug)
    if runner_status is not None:
        stmt = stmt.where(RemoteRunner.status == runner_status)

    runners = (await session.execute(stmt)).scalars().all()
    return [
        RemoteRunnerResponse(
            id=r.id,
            workspace_id=r.workspace_id,
            pool_slug=r.pool_slug,
            hostname=r.hostname,
            client_cert_sha256_hex=r.client_cert_sha256.hex(),
            cert_expires_at=r.cert_expires_at,
            capabilities=r.capabilities_json,
            status=r.status,
            last_heartbeat_at=r.last_heartbeat_at,
            revoked_at=r.revoked_at,
            created_at=r.created_at,
        )
        for r in runners
    ]


async def publish_runner_revocation(
    session: AsyncSession,
    runner_id: uuid.UUID,
) -> None:
    """Broadcast committed runner revocation across workers via PostgreSQL NOTIFY."""
    try:
        await session.execute(
            text("SELECT pg_notify(:channel, :payload)"),
            {"channel": RUNNER_REVOCATION_CHANNEL, "payload": str(runner_id)},
        )
        await session.commit()
    except Exception:
        logger.warning(
            "Failed to broadcast runner revocation notification for %s",
            sanitize_log_arg(runner_id),
            exc_info=True,
        )


async def _check_runner_session_validity(
    session_factory: RLSSessionFactory,
    anon_ctx: RLSContext,
    *,
    runner_id: uuid.UUID,
    cert_sha256: bytes,
    update_heartbeat: bool = False,
) -> tuple[tuple[int, str] | None, datetime | None]:
    """Re-verify runner status and certificate expiration against PostgreSQL."""
    try:
        async with session_factory.session(anon_ctx) as session:
            lookup_stmt = text(
                "SELECT runner_id, status, cert_expires_at "
                "FROM get_runner_by_cert_sha256(:cert_sha256)"
            )
            res = await session.execute(lookup_stmt, {"cert_sha256": cert_sha256})
            row = res.first()
            if row is None:
                return (4401, "unregistered certificate"), None
            db_status = row[1]
            db_expires_at: datetime = row[2]
            if db_status == "revoked":
                return (4003, "runner revoked"), db_expires_at
            if db_expires_at <= datetime.now(UTC):
                return (4401, "certificate expired"), db_expires_at
            if update_heartbeat:
                await session.execute(
                    text("SELECT touch_runner_heartbeat(:runner_id)"),
                    {"runner_id": runner_id},
                )
            return None, db_expires_at
    except Exception:
        logger.warning(
            "Failed to re-verify active runner session %s; closing fail-closed",
            runner_id,
            exc_info=True,
        )
        return (1011, "internal server error"), None


async def _close_invalid_session(
    hub: RunnerWssHub,
    websocket: WebSocket,
    runner_id: uuid.UUID,
    close_info: tuple[int, str],
) -> None:
    """Close an invalidated runner session via hub revocation or direct WebSocket close."""
    close_code, close_reason = close_info
    if close_code == REVOKED_CLOSE_CODE:
        await hub.revoke_runner(runner_id)
    elif websocket.application_state != WebSocketState.DISCONNECTED:
        await websocket.close(code=close_code, reason=close_reason)


async def _verify_active_runner_or_close(  # noqa: PLR0913
    hub: RunnerWssHub,
    websocket: WebSocket,
    session_factory: RLSSessionFactory,
    anon_ctx: RLSContext,
    *,
    runner_id: uuid.UUID,
    cert_sha256: bytes,
    cert_expires_at: datetime,
    update_heartbeat: bool = False,
) -> tuple[bool, datetime]:
    """Re-verify runner DB state and close socket if revoked, expired, or removed."""
    close_info, refreshed_expiry = await _check_runner_session_validity(
        session_factory,
        anon_ctx,
        runner_id=runner_id,
        cert_sha256=cert_sha256,
        update_heartbeat=update_heartbeat,
    )
    if close_info is not None:
        await _close_invalid_session(hub, websocket, runner_id, close_info)
        return False, cert_expires_at
    next_expiry = refreshed_expiry if refreshed_expiry is not None else cert_expires_at
    if next_expiry <= datetime.now(UTC):
        await _close_invalid_session(hub, websocket, runner_id, (4401, "certificate expired"))
        return False, next_expiry
    return True, next_expiry


def _resolve_runner_pg_dsn(
    websocket: WebSocket,
    session_factory: RLSSessionFactory,
) -> str | None:
    """Resolve asyncpg-compatible PostgreSQL DSN from session_factory or app settings."""
    pg_dsn = extract_pg_dsn_from_session_factory(session_factory)
    if pg_dsn is not None:
        return pg_dsn
    app_settings = getattr(websocket.app.state, "settings", None)
    raw_db_url = getattr(app_settings, "database_url", None) if app_settings else None
    if isinstance(raw_db_url, str) and raw_db_url.startswith("postgresql"):
        return raw_db_url.replace("postgresql+asyncpg://", "postgresql://")
    return None


@admin_router.post(
    "/{runner_id}:revoke",
    response_model=dict[str, Any],
    summary="Revoke remote runner certificate and disconnect active session",
)
async def revoke_remote_runner(
    runner_id: uuid.UUID,
    caller: Caller,
    session: Session,
) -> dict[str, Any]:
    """Revoke runner credentials, disconnect active WebSocket, and cancel in-flight jobs."""
    stmt = select(RemoteRunner).where(
        RemoteRunner.id == runner_id,
        RemoteRunner.workspace_id == caller.workspace_id,
    )
    runner = (await session.execute(stmt)).scalar_one_or_none()
    if runner is None:
        raise not_found()

    now = datetime.now(UTC)
    runner.status = "revoked"
    runner.revoked_at = now
    runner.revoked_by_id = caller.principal_id
    runner_id_str = str(runner.id)
    revoked_at_iso = now.isoformat()
    await session.commit()

    await publish_runner_revocation(session, runner_id)

    hub = get_global_hub()
    await hub.revoke_runner(runner_id)

    return {
        "id": runner_id_str,
        "status": "revoked",
        "revoked_at": revoked_at_iso,
    }


# --- Public / Runner Routes ---


def _resolve_runner_ca_version(app: object) -> int:
    """Resolve active workspace Runner CA derivation version (default 1, v>1 rotates CA)."""
    raw_ver = getattr(getattr(app, "state", None), "runner_ca_version", None)
    if raw_ver is None:
        env_ver = os.environ.get("KANBAN_RUNNER_CA_VERSION", "1").strip()
        try:
            parsed = int(env_ver or "1")
        except ValueError:
            return 1
        return max(parsed, 1)
    if isinstance(raw_ver, int) and not isinstance(raw_ver, bool) and raw_ver >= 1:
        return raw_ver
    return 1


@router.post(
    "/agent-runners/enroll",
    status_code=status.HTTP_201_CREATED,
    response_model=EnrollRunnerResponse,
    summary="Exchange enrollment token and CSR for mTLS leaf certificate",
)
async def enroll_remote_runner_endpoint(
    body: EnrollRunnerRequest,
    request: Request,
) -> EnrollRunnerResponse:
    """Consume single-use token, validate CSR, sign leaf cert, and register runner."""
    raw_token = body.enrollment_token.strip()
    if not raw_token:
        code = "ENROLLMENT_TOKEN_INVALID"
        title = "Enrollment Token Invalid"
        detail = "Enrollment token is expired, already consumed, or invalid."
        raise ProblemException(
            status=status.HTTP_401_UNAUTHORIZED,
            code=code,
            title=title,
            detail=detail,
        )
    try:
        token_bytes = raw_token.encode("ascii")
    except UnicodeEncodeError as exc:
        code = "ENROLLMENT_TOKEN_INVALID"
        title = "Enrollment Token Invalid"
        detail = "Enrollment token contains invalid non-ASCII characters."
        raise ProblemException(
            status=status.HTTP_401_UNAUTHORIZED,
            code=code,
            title=title,
            detail=detail,
        ) from exc
    token_sha256 = hashlib.sha256(token_bytes).digest()

    session_factory: RLSSessionFactory | None = getattr(request.app.state, "session_factory", None)
    if session_factory is None:
        msg = "RLS session factory not configured on app.state.session_factory"
        raise RuntimeError(msg)

    key_material: KeyMaterial | None = getattr(request.app.state, "key_material", None)
    if key_material is None:
        key_material = load_key_material()

    anon_ctx = RLSContext(principal_id=uuid.UUID(int=0), workspace_id=uuid.UUID(int=0))
    # 1. Non-destructively validate token via SECURITY DEFINER peek helper in an
    # independent read-only transaction before any CSR CPU work.
    async with session_factory.session(anon_ctx) as peek_session:
        peek_stmt = text(
            "SELECT token_id, workspace_id, pool_slug "
            "FROM peek_runner_enrollment_token(:token_sha256)"
        )
        res = await peek_session.execute(peek_stmt, {"token_sha256": token_sha256})
        row = res.first()
    if row is None:
        code = "ENROLLMENT_TOKEN_INVALID"
        title = "Enrollment Token Invalid"
        detail = "Enrollment token is expired, already consumed, or invalid."
        raise ProblemException(
            status=status.HTTP_401_UNAUTHORIZED,
            code=code,
            title=title,
            detail=detail,
        )

    _token_id, workspace_id, pool_slug = row[0], row[1], row[2]
    runner_id = uuid.uuid4()

    # 2. Validate PKCS#10 CSR and sign leaf certificate; burn token in an
    # independent committed transaction if CSR validation fails so rollback cannot
    # leave a single-use token reusable.
    try:
        cert_bundle = validate_and_sign_csr(
            body.csr_pem,
            workspace_id=workspace_id,
            pool_slug=pool_slug,
            runner_id=runner_id,
            key_material=key_material,
            ca_version=_resolve_runner_ca_version(request.app),
        )
    except CsrValidationError as exc:
        async with session_factory.session(anon_ctx) as burn_session:
            await burn_session.execute(
                text("SELECT token_id FROM consume_runner_enrollment_token(:token_sha256)"),
                {"token_sha256": token_sha256},
            )
        title = "CSR Validation Failed"
        raise ProblemException(
            status=status.HTTP_422_UNPROCESSABLE_CONTENT,
            code=exc.code,
            title=title,
            detail=exc.detail,
        ) from exc

    # 3. Atomically consume token and register runner via guarded RPC in a committed tx.
    async with session_factory.session(anon_ctx) as enroll_session:
        reg_stmt = text(
            "SELECT runner_id, workspace_id, pool_slug "
            "FROM enroll_remote_runner_with_id("
            ":token_sha256, :runner_id, :hostname, "
            ":client_cert_sha256, :cert_expires_at, :capabilities_json"
            ")"
        )
        reg_res = await enroll_session.execute(
            reg_stmt,
            {
                "token_sha256": token_sha256,
                "runner_id": runner_id,
                "hostname": body.hostname.strip(),
                "client_cert_sha256": cert_bundle.client_cert_sha256,
                "cert_expires_at": cert_bundle.cert_expires_at,
                "capabilities_json": json.dumps(body.capabilities),
            },
        )
        reg_row = reg_res.first()
    if reg_row is None:
        raise ProblemException(
            code="RUNNER_TOKEN_INVALID",
            status=401,
            title="Invalid Enrollment Token",
            detail="Enrollment token is invalid, expired, or already used.",
        )

    return EnrollRunnerResponse(
        runner_id=runner_id,
        client_cert_pem=cert_bundle.client_cert_pem,
        ca_cert_pem=cert_bundle.ca_cert_pem,
        wss_url="/api/v1/agent-runners/ws",
    )


def _parse_peer_x509_cert(raw: str | bytes) -> tuple[str | bytes, bytes] | None:
    """Parse PEM or DER (or base64-DER) into a verified X.509 certificate and SHA-256 digest."""
    try:
        if isinstance(raw, str):
            cleaned = urllib.parse.unquote(raw) if "%" in raw else raw
            stripped = cleaned.strip()
            if not stripped:
                return None
            if stripped.startswith("-----BEGIN"):
                cert = x509.load_pem_x509_certificate(stripped.encode("utf-8"))
            else:
                cert = x509.load_der_x509_certificate(base64.b64decode(stripped, validate=True))
            return stripped, cert.fingerprint(hashes.SHA256())

        stripped_b = raw.strip()
        if not stripped_b:
            return None
        if stripped_b.startswith(b"-----BEGIN"):
            cert = x509.load_pem_x509_certificate(stripped_b)
            return stripped_b, cert.fingerprint(hashes.SHA256())
        cert = x509.load_der_x509_certificate(raw)
    except (ValueError, binascii.Error, TypeError):
        return None
    return raw, cert.fingerprint(hashes.SHA256())


def _get_configured_proxy_cert_header(websocket: WebSocket) -> str | None:
    """Return the single explicitly configured proxy client-cert header name, or None."""
    app_state = getattr(getattr(websocket, "app", None), "state", None)
    configured = getattr(app_state, "trusted_proxy_cert_header", None)
    if not isinstance(configured, str) or not configured.strip():
        configured = (
            os.environ.get("KB_TRUSTED_PROXY_CERT_HEADER")
            or os.environ.get("KANBAN_TRUSTED_PROXY_CERT_HEADER")
            or _DEFAULT_PROXY_CERT_HEADER
        )
    header_name = configured.strip().lower()
    if header_name not in _ALLOWED_PROXY_CERT_HEADERS:
        return None
    return header_name


def _is_trusted_proxy_peer(websocket: WebSocket) -> bool:
    """Return True only when immediate TCP peer IP falls within configured trusted_proxies."""
    client_info = websocket.scope.get("client")
    if not client_info or not client_info[0]:
        return False
    direct_peer_str = str(client_info[0]).strip().strip("[]")
    if not direct_peer_str:
        return False
    try:
        peer_ip = ipaddress.ip_address(direct_peer_str)
    except ValueError:
        return False
    if isinstance(peer_ip, ipaddress.IPv6Address) and peer_ip.ipv4_mapped is not None:
        peer_ip = peer_ip.ipv4_mapped

    app_state = getattr(getattr(websocket, "app", None), "state", None)
    app_settings = getattr(app_state, "settings", None)
    raw_trusted = getattr(app_settings, "trusted_proxies", None)
    trusted_arg = raw_trusted if isinstance(raw_trusted, str) and raw_trusted.strip() else None
    trusted_nets = _parse_trusted_networks(trusted_arg)
    if not trusted_nets:
        return False
    return _is_trusted(peer_ip, trusted_nets)


def _extract_transport_ssl_cert(websocket: WebSocket) -> tuple[str | bytes, bytes] | None:
    """Extract binary peer cert from ASGI transport ssl_object when available."""
    transport = websocket.scope.get("transport")
    if transport is None:
        return None
    ssl_obj = getattr(transport, "get_extra_info", lambda _: None)("ssl_object")
    if ssl_obj is None:
        return None
    with contextlib.suppress(Exception):
        der = ssl_obj.getpeercert(binary_form=True)
        if isinstance(der, (bytes, bytearray)) and der:
            return _parse_peer_x509_cert(bytes(der))
    return None


def _extract_peer_cert_and_fingerprint(
    websocket: WebSocket,
) -> tuple[str | bytes | None, bytes | None]:
    """Extract full X.509 peer certificate and SHA-256 fingerprint.

    Precedence:
    1. Native ASGI TLS transport ssl_object peer certificate.
    2. Native ASGI TLS scope['client_cert'] / scope['tls_client_cert'].
    3. Single explicitly configured proxy cert header ONLY when immediate TCP peer IP
       is inside the configured trusted_proxies CIDR allowlist.
    Fingerprint-only headers are never accepted.
    """
    if (parsed := _extract_transport_ssl_cert(websocket)) is not None:
        return parsed

    client_cert = websocket.scope.get("client_cert") or websocket.scope.get("tls_client_cert")
    if (
        isinstance(client_cert, (str, bytes))
        and (parsed := _parse_peer_x509_cert(client_cert)) is not None
    ):
        return parsed

    if _is_trusted_proxy_peer(websocket):
        header_name = _get_configured_proxy_cert_header(websocket)
        if (
            header_name is not None
            and (val := websocket.headers.get(header_name))
            and (parsed := _parse_peer_x509_cert(val)) is not None
        ):
            return parsed

    return None, None


def _extract_peer_cert_fingerprint(websocket: WebSocket) -> bytes | None:
    """Extract SHA-256 certificate fingerprint from verified TLS scope or trusted proxy."""
    _, fp = _extract_peer_cert_and_fingerprint(websocket)
    return fp


def _verify_pop_signature(
    pubkey: object,
    signature: bytes,
    message: bytes,
) -> None:
    """Verify Proof-of-Possession signature against ECDSA, Ed25519, or RSA public key."""
    if isinstance(pubkey, ec.EllipticCurvePublicKey):
        pubkey.verify(signature, message, ec.ECDSA(hashes.SHA256()))
    elif isinstance(pubkey, ed25519.Ed25519PublicKey):
        pubkey.verify(signature, message)
    elif isinstance(pubkey, rsa.RSAPublicKey):
        try:
            pubkey.verify(
                signature,
                message,
                padding.PSS(
                    mgf=padding.MGF1(hashes.SHA256()),
                    salt_length=padding.PSS.MAX_LENGTH,
                ),
                hashes.SHA256(),
            )
        except (InvalidSignature, ValueError):
            pubkey.verify(signature, message, padding.PKCS1v15(), hashes.SHA256())
    else:
        msg = f"Unsupported public key type: {type(pubkey).__name__}"
        raise TypeError(msg)


async def _perform_pop_handshake(
    websocket: WebSocket,
    leaf_cert: x509.Certificate,
    runner_id: uuid.UUID,
    cert_sha256: bytes,
) -> tuple[bool, str | None]:
    """Execute mandatory Proof-of-Possession challenge-response over WebSocket."""
    nonce = secrets.token_hex(32)
    challenge = ChallengeHelloFrame(nonce=nonce, runner_id=runner_id)
    await websocket.send_text(challenge.model_dump_json())

    stashed_hello: str | None = None
    try:
        async with asyncio.timeout(5.0):
            while True:
                incoming = await websocket.receive_text()
                if len(incoming.encode("utf-8")) > MAX_FRAME_BYTES:
                    await websocket.close(code=1009, reason="frame too large")
                    return False, None
                data = json.loads(incoming)
                if isinstance(data, dict):
                    msg_type = data.get("type")
                    if msg_type == "challenge_response":
                        pop_resp = ChallengeResponseFrame.model_validate(data)
                        sig_bytes = base64.b64decode(pop_resp.signature_b64)
                        expected_msg = (
                            f"kb-runner-pop-v1:{runner_id}:{nonce}:{cert_sha256.hex()}".encode()
                        )
                        _verify_pop_signature(leaf_cert.public_key(), sig_bytes, expected_msg)
                        return True, stashed_hello
                    if msg_type == "hello":
                        stashed_hello = incoming
                        continue
                await websocket.close(code=4401, reason="unexpected frame during challenge")
                return False, None
    except TimeoutError:
        await websocket.close(code=4408, reason="challenge response timeout")
        return False, None
    except WebSocketDisconnect:
        return False, None
    except Exception:  # noqa: BLE001
        await websocket.close(code=4401, reason="proof of possession failed")
        return False, None


@router.websocket("/agent-runners/ws")
async def remote_runner_websocket_endpoint(  # noqa: C901, PLR0911, PLR0912, PLR0915
    websocket: WebSocket,
) -> None:
    """WebSocket control hub connection endpoint authenticated via mTLS peer certificate."""
    raw_cert, cert_sha256 = _extract_peer_cert_and_fingerprint(websocket)
    if raw_cert is None or cert_sha256 is None:
        await websocket.close(code=4401, reason="peer certificate required")
        return

    session_factory: RLSSessionFactory | None = getattr(
        websocket.app.state, "session_factory", None
    )
    if session_factory is None:
        await websocket.close(code=1011, reason="internal server error")
        return

    anon_ctx = RLSContext(principal_id=uuid.UUID(int=0), workspace_id=uuid.UUID(int=0))
    async with session_factory.session(anon_ctx) as session:
        lookup_stmt = text(
            "SELECT runner_id, workspace_id, pool_slug, hostname, "
            "status, cert_expires_at, capabilities_json "
            "FROM get_runner_by_cert_sha256(:cert_sha256)"
        )
        res = await session.execute(lookup_stmt, {"cert_sha256": cert_sha256})
        row = res.first()

    if row is None:
        await websocket.close(code=4401, reason="unregistered certificate")
        return

    runner_id, workspace_id, pool_slug, hostname, runner_status, cert_expires_at, capabilities = (
        row[0],
        row[1],
        row[2],
        row[3],
        row[4],
        row[5],
        row[6],
    )

    if runner_status == "revoked":
        await websocket.close(code=4003, reason="runner revoked")
        return

    if cert_expires_at <= datetime.now(UTC):
        await websocket.close(code=4401, reason="certificate expired")
        return

    key_material: KeyMaterial | None = getattr(websocket.app.state, "key_material", None)
    if key_material is None:
        key_material = load_key_material()
    ca_version = _resolve_runner_ca_version(websocket.app)
    active_ca_pem, derived_prev_pem = derive_runner_ca_pems(
        key_material, workspace_id, ca_version=ca_version
    )
    explicit_prev = getattr(websocket.app.state, "previous_runner_ca_pem", None)
    previous_ca_pem = explicit_prev if isinstance(explicit_prev, (str, bytes)) else derived_prev_pem

    try:
        leaf_cert = verify_runner_client_cert_chain(
            raw_cert,
            active_ca_cert_pem=active_ca_pem,
            previous_ca_cert_pem=previous_ca_pem,
            expected_runner_id=runner_id,
            expected_fingerprint_sha256=cert_sha256,
            expected_workspace_id=workspace_id,
            expected_pool_slug=pool_slug,
        )
    except CertVerificationError as exc:
        await websocket.close(code=4401, reason=f"certificate verification failed: {exc.code}")
        return

    await websocket.accept()

    pop_ok, stashed_hello = await _perform_pop_handshake(
        websocket, leaf_cert, runner_id, cert_sha256
    )
    if not pop_ok:
        return

    if stashed_hello is not None:
        raw_hello = stashed_hello
    else:
        try:
            async with asyncio.timeout(5.0):
                raw_hello = await websocket.receive_text()
        except TimeoutError:
            await websocket.close(code=4408, reason="handshake timeout")
            return
        except WebSocketDisconnect:
            return

    if len(raw_hello.encode("utf-8")) > MAX_FRAME_BYTES:
        await websocket.close(code=1009, reason="frame too large")
        return

    try:
        hello_data = json.loads(raw_hello)
    except json.JSONDecodeError:
        await websocket.close(code=4401, reason="invalid handshake frame")
        return

    if not isinstance(hello_data, dict):
        await websocket.close(code=4401, reason="invalid handshake frame")
        return

    try:
        hello = HelloFrame.model_validate(hello_data)
    except (ValueError, KeyError):
        await websocket.close(code=4401, reason="invalid handshake frame")
        return

    if hello.runner_id != runner_id:
        await websocket.close(code=4401, reason="runner_id mismatch")
        return

    hub = get_global_hub()
    try:
        registered_runner = hub.register_runner(
            runner_id=runner_id,
            workspace_id=workspace_id,
            pool_slug=pool_slug,
            hostname=hostname,
            websocket=websocket,
            max_concurrency=hello.max_concurrency,
            capabilities=capabilities,
        )
    except RunnerAlreadyConnectedError:
        await websocket.close(code=4409, reason="ALREADY_CONNECTED")
        return

    listener_acquired = False
    try:
        pg_dsn = _resolve_runner_pg_dsn(websocket, session_factory)
        if pg_dsn is not None:
            listener = await hub.acquire_revocation_listener(pg_dsn)
            listener_acquired = listener is not None

        # Re-check DB state right after subscribing to LISTEN to close any commit-window race.
        still_valid, cert_expires_at = await _verify_active_runner_or_close(
            hub,
            websocket,
            session_factory,
            anon_ctx,
            runner_id=runner_id,
            cert_sha256=cert_sha256,
            cert_expires_at=cert_expires_at,
            update_heartbeat=False,
        )
        if not still_valid:
            return

        with contextlib.suppress(Exception):
            async with session_factory.session(anon_ctx) as session:
                await session.execute(
                    text("SELECT touch_runner_heartbeat(:runner_id, 'online')"),
                    {"runner_id": runner_id},
                )

        ack = HelloAckFrame()
        await websocket.send_text(ack.model_dump_json())

        closed_event = registered_runner.closed_event
        while True:
            if websocket.application_state == WebSocketState.DISCONNECTED or closed_event.is_set():
                break

            remaining_cert_s = (cert_expires_at - datetime.now(UTC)).total_seconds()
            if remaining_cert_s <= 0:
                still_valid, cert_expires_at = await _verify_active_runner_or_close(
                    hub,
                    websocket,
                    session_factory,
                    anon_ctx,
                    runner_id=runner_id,
                    cert_sha256=cert_sha256,
                    cert_expires_at=cert_expires_at,
                    update_heartbeat=False,
                )
                if not still_valid:
                    break
                continue

            wait_timeout_s = min(_WS_RECHECK_INTERVAL_S, max(0.05, remaining_cert_s))
            recv_task = asyncio.create_task(websocket.receive_text())
            closed_wait_task = asyncio.create_task(closed_event.wait())
            done, pending = await asyncio.wait(
                {recv_task, closed_wait_task},
                timeout=wait_timeout_s,
                return_when=asyncio.FIRST_COMPLETED,
            )
            for pending_task in pending:
                pending_task.cancel()
                with contextlib.suppress(asyncio.CancelledError, WebSocketDisconnect, Exception):
                    await pending_task

            if closed_wait_task in done or closed_event.is_set():
                break

            if recv_task not in done:
                still_valid, cert_expires_at = await _verify_active_runner_or_close(
                    hub,
                    websocket,
                    session_factory,
                    anon_ctx,
                    runner_id=runner_id,
                    cert_sha256=cert_sha256,
                    cert_expires_at=cert_expires_at,
                    update_heartbeat=False,
                )
                if not still_valid:
                    break
                continue

            raw_msg = recv_task.result()
            if len(raw_msg.encode("utf-8")) > MAX_FRAME_BYTES:
                await websocket.close(code=1009, reason="frame too large")
                break
            try:
                frame_data = json.loads(raw_msg)
            except json.JSONDecodeError:
                continue
            if not isinstance(frame_data, dict):
                await websocket.close(code=4401, reason="invalid frame payload")
                break

            try:
                hub.handle_frame(runner_id, frame_data)
            except CrossRunnerJobForgeryError:
                await websocket.close(code=4401, reason="cross-runner job forgery detected")
                break
            except RemoteRunnerExecutionError as exc:
                logger.warning(
                    "Closing runner %s WebSocket after invalid job frame: %s",
                    sanitize_log_arg(runner_id),
                    sanitize_log_arg(exc.code),
                )
                await websocket.close(code=4401, reason="invalid frame payload")
                break
            except (ProblemException, TypeError, ValueError):
                await websocket.close(code=4401, reason="invalid frame payload")
                break

            if frame_data.get("type") == "heartbeat":
                still_valid, cert_expires_at = await _verify_active_runner_or_close(
                    hub,
                    websocket,
                    session_factory,
                    anon_ctx,
                    runner_id=runner_id,
                    cert_sha256=cert_sha256,
                    cert_expires_at=cert_expires_at,
                    update_heartbeat=True,
                )
                if not still_valid:
                    break
    except WebSocketDisconnect:
        pass
    finally:
        hub.unregister_runner(runner_id, websocket=websocket)
        if not hub.has_active_runner(runner_id):
            with contextlib.suppress(Exception):
                async with session_factory.session(anon_ctx) as session:
                    await session.execute(
                        text("SELECT touch_runner_heartbeat(:runner_id, 'offline')"),
                        {"runner_id": runner_id},
                    )
                    if hub.has_active_runner(runner_id):
                        await session.rollback()
        if listener_acquired:
            with contextlib.suppress(Exception):
                await hub.release_revocation_listener()


router.include_router(admin_router)
