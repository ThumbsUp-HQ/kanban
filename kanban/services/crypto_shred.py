# Copyright 2026 Kanban Platform Contributors
# Apache-2.0 License. See LICENSE for details.
"""Envelope encryption, DEK sealing, and AAL2 two-stage crypto-shredding (KB-SEC-SHRED-01)."""

from __future__ import annotations

import hashlib
import hmac
import json
import secrets
from dataclasses import dataclass
from datetime import UTC, datetime, timedelta
from typing import TYPE_CHECKING, Any, Final, Literal, cast

from sqlalchemy import select, text, update

from database.models.activity_key import ActivityRecordKey
from database.models.shred_token import ShredConfirmationTokenRecord
from kanban.api.problems import ProblemException
from kanban.security.envelope import (
    BLOB_VERSION,
    NONCE_LENGTH_BYTES,
    KekProvider,
    SealedSecret,
    StaticKekProvider,
    open_bound,
    seal_bound,
)

if TYPE_CHECKING:
    import uuid
    from collections.abc import Sequence

    from sqlalchemy.ext.asyncio import AsyncSession

    from database.models.activity import ActivityRecord
    from kanban.api.deps import PrincipalContext

__all__ = [
    "DEFAULT_KEK_KID",
    "ShredExecuteOut",
    "ShredRequestOut",
    "crypto_shred_keys_for_objects",
    "execute_crypto_shred",
    "request_crypto_shred",
    "resolve_kek_provider",
    "seal_activity_payload",
    "unwrap_activity_payload",
]

DEFAULT_KEK_KID: Final[str] = "kek-v1"
_DEFAULT_KEK_BYTES: Final[bytes] = b"k" * 32
_DEFAULT_KEK_FALLBACK: Final[StaticKekProvider] = StaticKekProvider(
    keys={DEFAULT_KEK_KID: _DEFAULT_KEK_BYTES},
    current=DEFAULT_KEK_KID,
)

_TOKEN_TTL_SECONDS: Final[int] = 300
_REQUIRED_AAL: Final[int] = 2
_REASON_MIN_LEN: Final[int] = 5
_REASON_MAX_LEN: Final[int] = 500

TargetType = Literal["activity_id", "object_id", "subject_principal_id"]


def resolve_kek_provider(
    app_state: object | None = None,
    kek_provider: KekProvider | None = None,
) -> KekProvider:
    """Resolve active KekProvider from parameter, app state, or fallback."""
    if kek_provider is not None:
        return kek_provider
    if app_state is not None:
        provider = getattr(app_state, "kek_provider", None)
        if provider is not None:
            return cast("KekProvider", provider)
    return _DEFAULT_KEK_FALLBACK


def seal_activity_payload(
    payload_bytes: bytes,
    workspace_id: uuid.UUID,
    activity_id: uuid.UUID,
    event_type: str,
    kek_provider: KekProvider | None = None,
) -> tuple[int, bytes, bytes, bytes, bytes, bytes, str]:
    """Seal an activity payload using AES-256-GCM envelope encryption with bound AAD.

    Returns:
        (encryption_ver, payload_ciphertext, payload_nonce, payload_aad_sha256,
         wrapped_dek, dek_nonce, dek_kid)

    """
    kek = resolve_kek_provider(kek_provider=kek_provider)
    # CASCADING CONTRACT [CRYP-04]: Frozen AES-GCM AAD for crypto-shreddable activity payloads.
    aad = f"{workspace_id}|{activity_id}|{event_type}".encode()
    aad_sha256 = hashlib.sha256(aad).digest()

    sealed = seal_bound(payload_bytes, aad, kek)
    blob = sealed.encrypted_secret_blob
    payload_nonce = blob[1 : 1 + NONCE_LENGTH_BYTES]
    payload_ciphertext = blob[1 + NONCE_LENGTH_BYTES :]

    wrapped_dek = sealed.wrapped_dek
    dek_nonce = wrapped_dek[1 : 1 + NONCE_LENGTH_BYTES]
    dek_kid = sealed.dek_kid

    return (
        1,
        payload_ciphertext,
        payload_nonce,
        aad_sha256,
        wrapped_dek,
        dek_nonce,
        dek_kid,
    )


def unwrap_activity_payload(
    record: ActivityRecord,
    key: ActivityRecordKey | None,
    kek_provider: KekProvider | None = None,
) -> dict[str, Any]:
    """Unwrap an encrypted activity payload or return a CRYPTO_SHREDDED tombstone.

    Returns a tombstone dict if key is missing or shredded, without raising.
    """
    if key is None or key.wrapped_dek is None or key.shredded_at is not None:
        shredded_at_str = key.shredded_at.isoformat() if (key and key.shredded_at) else None
        return {
            "redacted": True,
            "reason": "CRYPTO_SHREDDED",
            "shredded_at": shredded_at_str,
        }

    if record.payload_ciphertext is None or record.payload_nonce is None:
        return dict(record.payload)

    kek = resolve_kek_provider(kek_provider=kek_provider)
    aad = f"{record.workspace_id}|{record.id}|{record.event_type}".encode()
    encrypted_blob = bytes([BLOB_VERSION]) + record.payload_nonce + record.payload_ciphertext
    sealed = SealedSecret(
        encrypted_secret_blob=encrypted_blob,
        wrapped_dek=key.wrapped_dek,
        dek_kid=key.dek_kid,
    )

    try:
        decrypted_bytes = open_bound(sealed, aad, kek)
        return cast("dict[str, Any]", json.loads(decrypted_bytes.decode("utf-8")))
    except Exception:  # noqa: BLE001
        return {
            "redacted": True,
            "reason": "CRYPTO_SHREDDED",
            "shredded_at": None,
        }


@dataclass(frozen=True)
class ShredRequestOut:
    """Stage 1 response for crypto-shredding request."""

    stage: str
    target_type: str
    target_id: str
    records_matched: int
    records_to_shred: int
    blast_hash: str
    confirmation_token: str
    confirm_phrase: str
    expires_in_sec: int


@dataclass(frozen=True)
class ShredExecuteOut:
    """Stage 2 response for crypto-shredding execution."""

    status: str
    target_type: str
    target_id: str
    records_shredded: int
    shredded_at: datetime
    shred_audit_id: str


async def _assert_server_admin(
    session: AsyncSession,
    caller: PrincipalContext,
) -> None:
    """Fail-closed service-layer guard enforcing AAL2 and SERVER_ADMIN role."""
    if caller.aal_level < _REQUIRED_AAL:
        raise ProblemException(
            code="AAL2_REQUIRED",
            status=403,
            title="AAL2 Required",
            detail="Audit ledger crypto-shredding requires AAL2 authentication.",
        )
    is_server_admin = bool(
        (
            await session.execute(
                text("SELECT app_principal_has_role(NULL, ARRAY['SERVER_ADMIN'])")
            )
        ).scalar_one()
    )
    if not is_server_admin:
        raise ProblemException(
            code="INSUFFICIENT_CAPABILITY",
            status=403,
            title="Insufficient Capability",
            detail="Operation requires SERVER_ADMIN role.",
        )


def _validate_reason(reason: str) -> str:
    """Validate audit shred reason bounds."""
    clean = reason.strip()
    if len(clean) < _REASON_MIN_LEN or len(clean) > _REASON_MAX_LEN:
        raise ProblemException(
            code="VALIDATION_FAILED",
            status=422,
            title="Validation Failed",
            detail=f"reason must be between {_REASON_MIN_LEN} and {_REASON_MAX_LEN} characters",
        )
    return reason


def _extract_single_target(
    activity_id: uuid.UUID | None,
    object_id: uuid.UUID | None,
    subject_principal_id: uuid.UUID | None,
    *,
    allow_none: bool = False,
) -> tuple[TargetType, uuid.UUID] | None:
    """Extract at most one target selector or raise 422 INVALID_TARGET."""
    targets: list[tuple[TargetType, uuid.UUID | None]] = [
        ("activity_id", activity_id),
        ("object_id", object_id),
        ("subject_principal_id", subject_principal_id),
    ]
    provided: list[tuple[TargetType, uuid.UUID]] = [
        (name, val) for name, val in targets if val is not None
    ]
    if allow_none and not provided:
        return None
    if len(provided) != 1:
        msg = "Exactly one of activity_id, object_id, or subject_principal_id must be provided."
        raise ProblemException(
            code="INVALID_TARGET",
            status=422,
            title="Invalid Shred Target",
            detail=msg,
        )
    return provided[0]


def _compute_blast_hash(
    *,
    workspace_id: uuid.UUID,
    target_type: TargetType,
    target_id: uuid.UUID,
    records_matched: int,
    records_to_shred: int,
) -> str:
    """Compute SHA-256 digest binding workspace, target selector, and matched key counts."""
    raw = f"{workspace_id}:{target_type}:{target_id}:{records_matched}:{records_to_shred}"
    return hashlib.sha256(raw.encode("utf-8")).hexdigest()


async def _query_blast_radius(
    session: AsyncSession,
    workspace_id: uuid.UUID,
    target_type: TargetType,
    target_id: uuid.UUID,
    *,
    for_update: bool,
) -> tuple[int, int]:
    """Count total matched and unshredded ActivityRecordKey rows, optionally locking FOR UPDATE."""
    stmt = select(ActivityRecordKey.shredded_at).where(
        ActivityRecordKey.workspace_id == workspace_id,
    )
    if target_type == "activity_id":
        stmt = stmt.where(ActivityRecordKey.activity_id == target_id)
    elif target_type == "object_id":
        stmt = stmt.where(ActivityRecordKey.object_id == target_id)
    else:
        stmt = stmt.where(ActivityRecordKey.actor_id == target_id)

    if for_update:
        stmt = stmt.with_for_update()

    rows = (await session.execute(stmt)).scalars().all()
    records_matched = len(rows)
    records_to_shred = sum(1 for shredded_at in rows if shredded_at is None)
    return records_matched, records_to_shred


async def request_crypto_shred(  # noqa: PLR0913
    session: AsyncSession,
    caller: PrincipalContext,
    *,
    activity_id: uuid.UUID | None = None,
    object_id: uuid.UUID | None = None,
    subject_principal_id: uuid.UUID | None = None,
    reason: str,
) -> ShredRequestOut:
    """Initiate Stage 1 of AAL2 two-stage crypto-shredding."""
    await _assert_server_admin(session, caller)
    _validate_reason(reason)

    extracted = _extract_single_target(activity_id, object_id, subject_principal_id)
    assert extracted is not None  # noqa: S101
    target_literal, target_id = extracted

    # Prune expired or consumed tokens for this workspace to prevent unbounded growth
    await session.execute(
        text(
            "DELETE FROM shred_confirmation_tokens "
            "WHERE workspace_id = :ws_id "
            "  AND (expires_at <= clock_timestamp() OR consumed_at IS NOT NULL)"
        ),
        {"ws_id": caller.workspace_id},
    )

    records_matched, records_to_shred = await _query_blast_radius(
        session,
        caller.workspace_id,
        target_literal,
        target_id,
        for_update=False,
    )

    confirm_phrase = f"SHRED {target_literal.upper()} {target_id}"
    blast_hash = _compute_blast_hash(
        workspace_id=caller.workspace_id,
        target_type=target_literal,
        target_id=target_id,
        records_matched=records_matched,
        records_to_shred=records_to_shred,
    )

    raw_token = f"kb_shred_{secrets.token_urlsafe(32)}"
    token_sha256 = hashlib.sha256(raw_token.encode("utf-8")).digest()
    expires_at = datetime.now(UTC) + timedelta(seconds=_TOKEN_TTL_SECONDS)

    db_token = ShredConfirmationTokenRecord(
        workspace_id=caller.workspace_id,
        token_sha256=token_sha256,
        caller_principal_id=caller.principal_id,
        target_type=target_literal,
        target_id=target_id,
        records_matched=records_matched,
        records_to_shred=records_to_shred,
        blast_hash=blast_hash,
        confirm_phrase=confirm_phrase,
        expires_at=expires_at,
    )
    session.add(db_token)
    await session.flush()

    return ShredRequestOut(
        stage="confirmation_required",
        target_type=target_literal,
        target_id=str(target_id),
        records_matched=records_matched,
        records_to_shred=records_to_shred,
        blast_hash=blast_hash,
        confirmation_token=raw_token,
        confirm_phrase=confirm_phrase,
        expires_in_sec=_TOKEN_TTL_SECONDS,
    )


async def execute_crypto_shred(  # noqa: PLR0913
    session: AsyncSession,
    caller: PrincipalContext,
    *,
    confirmation_token: str,
    confirm_phrase: str,
    reason: str,
    activity_id: uuid.UUID | None = None,
    object_id: uuid.UUID | None = None,
    subject_principal_id: uuid.UUID | None = None,
) -> ShredExecuteOut:
    """Execute Stage 2 of AAL2 two-stage crypto-shredding with atomic claim and blast check."""
    await _assert_server_admin(session, caller)
    _validate_reason(reason)

    expected_target = _extract_single_target(
        activity_id,
        object_id,
        subject_principal_id,
        allow_none=True,
    )

    token_sha256 = hashlib.sha256(confirmation_token.strip().encode("utf-8")).digest()

    claim_stmt = text(
        "UPDATE shred_confirmation_tokens "
        "SET consumed_at = clock_timestamp() "
        "WHERE token_sha256 = :token_digest "
        "  AND consumed_at IS NULL "
        "  AND expires_at > clock_timestamp() "
        "RETURNING id, workspace_id, caller_principal_id, target_type, target_id, "
        "          records_matched, records_to_shred, blast_hash, confirm_phrase"
    )
    claimed_row = (
        (await session.execute(claim_stmt, {"token_digest": token_sha256})).mappings().one_or_none()
    )

    if claimed_row is None:
        expired_row = (
            await session.execute(
                text(
                    "DELETE FROM shred_confirmation_tokens "
                    "WHERE token_sha256 = :token_digest "
                    "  AND consumed_at IS NULL "
                    "  AND expires_at <= clock_timestamp() "
                    "RETURNING id"
                ),
                {"token_digest": token_sha256},
            )
        ).one_or_none()
        if expired_row is not None:
            await session.commit()
            raise ProblemException(
                code="TOKEN_EXPIRED",
                status=409,
                title="Token Expired",
                detail="Confirmation token has expired; request a new shred token.",
            )
        raise ProblemException(
            code="INVALID_CONFIRMATION_TOKEN",
            status=409,
            title="Invalid Confirmation Token",
            detail="Confirmation token is invalid, expired, or already consumed.",
        )

    if (
        claimed_row["workspace_id"] != caller.workspace_id
        or claimed_row["caller_principal_id"] != caller.principal_id
    ):
        await session.commit()
        raise ProblemException(
            code="TOKEN_CALLER_MISMATCH",
            status=403,
            title="Token Caller Mismatch",
            detail="Confirmation token does not belong to the invoking principal context.",
        )

    shred_target_type = cast("TargetType", claimed_row["target_type"])
    shred_target_id: uuid.UUID = claimed_row["target_id"]

    if expected_target is not None and expected_target != (shred_target_type, shred_target_id):
        await session.commit()
        raise ProblemException(
            code="TOKEN_TARGET_MISMATCH",
            status=409,
            title="Token Target Mismatch",
            detail="Confirmation token target does not match execution request.",
        )

    if not hmac.compare_digest(
        str(claimed_row["confirm_phrase"]),
        confirm_phrase.strip(),
    ):
        await session.commit()
        raise ProblemException(
            code="CONFIRM_PHRASE_MISMATCH",
            status=409,
            title="Confirmation Phrase Mismatch",
            detail="Confirmation phrase does not match the shred request.",
        )

    # Recompute blast_hash under FOR UPDATE row locks to block TOCTOU over-shredding
    live_matched, live_to_shred = await _query_blast_radius(
        session,
        caller.workspace_id,
        shred_target_type,
        shred_target_id,
        for_update=True,
    )
    live_blast_hash = _compute_blast_hash(
        workspace_id=caller.workspace_id,
        target_type=shred_target_type,
        target_id=shred_target_id,
        records_matched=live_matched,
        records_to_shred=live_to_shred,
    )
    if not hmac.compare_digest(live_blast_hash, str(claimed_row["blast_hash"])):
        await session.commit()
        raise ProblemException(
            code="BLAST_RADIUS_DRIFT",
            status=412,
            title="Precondition Failed",
            detail=(
                "Target blast radius changed after the confirmation token was issued; "
                "request a new shred token."
            ),
        )

    now = datetime.now(UTC)
    stmt = (
        update(ActivityRecordKey)
        .where(
            ActivityRecordKey.workspace_id == caller.workspace_id,
            ActivityRecordKey.shredded_at.is_(None),
        )
        .values(
            wrapped_dek=None,
            dek_nonce=None,
            shredded_at=now,
            shredded_by_id=caller.principal_id,
            shred_reason=reason,
        )
    )

    if shred_target_type == "activity_id":
        stmt = stmt.where(ActivityRecordKey.activity_id == shred_target_id)
    elif shred_target_type == "object_id":
        stmt = stmt.where(ActivityRecordKey.object_id == shred_target_id)
    else:
        stmt = stmt.where(ActivityRecordKey.actor_id == shred_target_id)

    res = await session.execute(stmt)
    records_shredded = res.rowcount

    # Append immutable CRYPTO_SHRED_EXECUTED audit event
    from kanban.services.activity import (  # noqa: PLC0415
        ActivityEventType,
        record_activity,
    )

    audit_id = await record_activity(
        session=session,
        workspace_id=caller.workspace_id,
        object_id=shred_target_id if shred_target_type == "object_id" else None,
        actor_principal_id=caller.principal_id,
        event_type=ActivityEventType.CRYPTO_SHRED_EXECUTED,
        payload={
            "target_type": shred_target_type,
            "target_id": str(shred_target_id),
            "records_shredded": records_shredded,
            "reason": reason,
            "blast_hash": str(claimed_row["blast_hash"]),
        },
        encrypt_payload=False,
    )

    return ShredExecuteOut(
        status="shredded",
        target_type=shred_target_type,
        target_id=str(shred_target_id),
        records_shredded=records_shredded,
        shredded_at=now,
        shred_audit_id=str(audit_id),
    )


async def crypto_shred_keys_for_objects(
    session: AsyncSession,
    workspace_id: uuid.UUID,
    object_ids: Sequence[uuid.UUID],
    actor_id: uuid.UUID | None,
    reason: str,
) -> int:
    """Crypto-shred all activity keys associated with a set of purged object IDs."""
    if not object_ids:
        return 0

    now = datetime.now(UTC)
    stmt = (
        update(ActivityRecordKey)
        .where(
            ActivityRecordKey.workspace_id == workspace_id,
            ActivityRecordKey.object_id.in_(list(object_ids)),
            ActivityRecordKey.shredded_at.is_(None),
        )
        .values(
            wrapped_dek=None,
            dek_nonce=None,
            shredded_at=now,
            shredded_by_id=actor_id,
            shred_reason=reason,
        )
    )
    res = await session.execute(stmt)
    return res.rowcount
