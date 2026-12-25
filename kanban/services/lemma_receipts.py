# Copyright 2026 Kanban Platform Contributors
# Apache-2.0 License. See LICENSE for details.
"""Persistence and RLS-scoped query helpers for scrubbed LemmaProofReceipt ledger rows (KAN-857).

Kept separate from `kanban.security.lemmas.receipts` so the `kanban.security.lemmas` package
maintains zero direct `database.*` / `sqlalchemy` / `kanban.services.*` imports
(`mcp -/-> database`).
"""

from __future__ import annotations

import json
import uuid
from typing import TYPE_CHECKING, Any, Final

from sqlalchemy import text

from kanban.security.lemmas.receipts import (
    MAX_RECEIPT_BYTES,
    LemmaProofReceipt,
    ReceiptValidationError,
    verify_lemma_proof_receipt,
)
from kanban.services.activity import ActivityEventType, record_activity

if TYPE_CHECKING:
    from datetime import datetime

    from sqlalchemy.ext.asyncio import AsyncSession

__all__ = [
    "LEMMA_ACTIVITY_EVENT_TYPES",
    "StoredLemmaReceiptRow",
    "list_workspace_lemma_receipts",
    "record_lemma_receipt",
]

LEMMA_ACTIVITY_EVENT_TYPES: Final[frozenset[ActivityEventType]] = frozenset(
    {
        ActivityEventType.LEMMA_VERIFICATION_EXECUTED,
        ActivityEventType.LEMMA_POLICY_DENIED,
        ActivityEventType.LEMMA_WITNESS_VIOLATION,
    }
)
_LEMMA_EVENT_TYPE_VALUES: Final[tuple[str, ...]] = tuple(
    sorted(evt.value for evt in LEMMA_ACTIVITY_EVENT_TYPES)
)


class StoredLemmaReceiptRow:
    """Hydrated activity_records row carrying a LemmaProofReceipt payload."""

    __slots__ = (
        "activity_id",
        "actor_display_name",
        "actor_principal_id",
        "canonical_key",
        "created_at",
        "event_type",
        "integrity_verified",
        "object_id",
        "object_type",
        "receipt",
        "workspace_id",
    )

    def __init__(  # noqa: PLR0913
        self,
        *,
        activity_id: uuid.UUID,
        created_at: datetime,
        event_type: str,
        workspace_id: uuid.UUID,
        object_id: uuid.UUID | None,
        object_type: str | None,
        canonical_key: str | None,
        actor_principal_id: uuid.UUID | None,
        actor_display_name: str | None,
        receipt: dict[str, Any],
        integrity_verified: bool,
    ) -> None:
        """Initialize hydrated receipt ledger row."""
        self.activity_id = activity_id
        self.created_at = created_at
        self.event_type = event_type
        self.workspace_id = workspace_id
        self.object_id = object_id
        self.object_type = object_type
        self.canonical_key = canonical_key
        self.actor_principal_id = actor_principal_id
        self.actor_display_name = actor_display_name
        self.receipt = receipt
        self.integrity_verified = integrity_verified


_CODE_TOO_LARGE: Final[str] = "RECEIPT_TOO_LARGE"
_CODE_INVALID_RECEIPT: Final[str] = "INVALID_PROOF_RECEIPT"


async def record_lemma_receipt(  # noqa: PLR0913
    session: AsyncSession,
    *,
    receipt: LemmaProofReceipt,
    event_type: ActivityEventType = ActivityEventType.LEMMA_VERIFICATION_EXECUTED,
    workspace_id: uuid.UUID | None = None,
    object_id: uuid.UUID | None = None,
    actor_principal_id: uuid.UUID | None = None,
    master_kek: bytes | None = None,
) -> uuid.UUID:
    """Append a scrubbed, hash-verified LemmaProofReceipt into hash-chained activity_records."""
    if event_type not in LEMMA_ACTIVITY_EVENT_TYPES:
        msg = f"Unsupported lemma activity event type: {event_type.value!r}"
        raise ValueError(msg)

    receipt_dict = receipt.to_dict()
    serialized_bytes = json.dumps(
        receipt_dict, sort_keys=True, separators=(",", ":"), ensure_ascii=False, allow_nan=False
    ).encode("utf-8")
    if len(serialized_bytes) > MAX_RECEIPT_BYTES:
        msg = (
            f"Serialized LemmaProofReceipt ({len(serialized_bytes)} bytes) exceeds "
            f"{MAX_RECEIPT_BYTES} bytes"
        )
        raise ReceiptValidationError(_CODE_TOO_LARGE, msg)
    if not verify_lemma_proof_receipt(receipt_dict, master_kek=master_kek):
        msg = "Refusing to persist LemmaProofReceipt that fails integrity or secret checks"
        raise ReceiptValidationError(_CODE_INVALID_RECEIPT, msg)

    resolved_ws_id = workspace_id
    if resolved_ws_id is None and receipt.workspace_id is not None:
        resolved_ws_id = uuid.UUID(receipt.workspace_id)
    if resolved_ws_id is None:
        msg = "record_lemma_receipt requires an explicit workspace_id"
        raise ValueError(msg)
    if receipt.workspace_id is not None and receipt.workspace_id != str(resolved_ws_id):
        msg = "Receipt workspace_id does not match target workspace_id"
        raise ReceiptValidationError(_CODE_INVALID_RECEIPT, msg)

    resolved_actor_id = actor_principal_id
    if resolved_actor_id is None and receipt.principal_id is not None:
        resolved_actor_id = uuid.UUID(receipt.principal_id)

    # Guard against ActivityObjectNotFound when object_id is not in objects (e.g. attachments)
    resolved_object_id: uuid.UUID | None = None
    if object_id is not None:
        exists_in_objects = (
            await session.execute(
                text("SELECT 1 FROM objects WHERE id = :oid"),
                {"oid": object_id},
            )
        ).scalar_one_or_none()
        if exists_in_objects is not None:
            resolved_object_id = object_id

    return await record_activity(
        session,
        workspace_id=resolved_ws_id,
        object_id=resolved_object_id,
        actor_principal_id=resolved_actor_id,
        event_type=event_type,
        payload=receipt_dict,
        encrypt_payload=False,
    )


def _redact_row_actor_fields(  # noqa: PLR0913
    *,
    actor_id: uuid.UUID | None,
    actor_name: str | None,
    actor_ws: uuid.UUID | None,
    payload_pid_ws: uuid.UUID | None,
    payload_aid_ws: uuid.UUID | None,
    payload_dict: dict[str, Any],
    workspace_id: uuid.UUID,
    is_server_admin: bool,
) -> tuple[uuid.UUID | None, str | None]:
    """Redact cross-workspace or RLS-hidden actor and embedded receipt principal UUIDs."""
    if is_server_admin:
        return actor_id, actor_name
    cross_ws_actor = actor_id is not None and (actor_ws is None or actor_ws != workspace_id)
    embedded_actor_only = actor_id is None and (
        payload_dict.get("principal_id") is not None
        or payload_dict.get("agent_principal_id") is not None
    )
    if cross_ws_actor or embedded_actor_only:
        if payload_dict:
            payload_dict["principal_id"] = None
            payload_dict["agent_principal_id"] = None
        return None, "Restricted Principal"
    if payload_dict:
        if payload_dict.get("principal_id") is not None and payload_pid_ws != workspace_id:
            payload_dict["principal_id"] = None
        if payload_dict.get("agent_principal_id") is not None and payload_aid_ws != workspace_id:
            payload_dict["agent_principal_id"] = None
    return actor_id, actor_name


async def list_workspace_lemma_receipts(  # noqa: PLR0913
    session: AsyncSession,
    *,
    workspace_id: uuid.UUID,
    limit: int = 50,
    verdict: str | None = None,
    object_id: uuid.UUID | None = None,
    is_server_admin: bool = False,
    master_kek: bytes | None = None,
) -> list[StoredLemmaReceiptRow]:
    """List workspace-visible LemmaProofReceipt activity entries under FORCE RLS."""
    bounded_limit = max(1, min(100, limit))
    sql_parts = [
        "SELECT",
        "  a.id AS activity_id,",
        "  a.recorded_at AS created_at,",
        "  a.event_type,",
        "  a.workspace_id,",
        "  a.object_id,",
        "  o.object_type::text AS object_type,",
        "  o.canonical_key,",
        "  a.actor_id AS actor_principal_id,",
        "  p.display_name AS actor_display_name,",
        "  p.workspace_id AS actor_workspace_id,",
        "  pp.workspace_id AS payload_principal_workspace_id,",
        "  pa.workspace_id AS payload_agent_workspace_id,",
        "  a.payload,",
        "  a.encryption_ver",
        "FROM activity_records a",
        "LEFT JOIN objects o ON o.id = a.object_id",
        "LEFT JOIN principals p ON p.id = a.actor_id",
        "LEFT JOIN principals pp ON pp.id = CASE",
        "  WHEN a.encryption_ver = 0",
        (
            "    AND (a.payload->>'principal_id') ~ "
            "'^[0-9a-fA-F]{8}-[0-9a-fA-F]{4}-[0-9a-fA-F]{4}-[0-9a-fA-F]{4}-[0-9a-fA-F]{12}$'"
        ),
        "  THEN (a.payload->>'principal_id')::uuid",
        "  ELSE NULL",
        "END",
        "LEFT JOIN principals pa ON pa.id = CASE",
        "  WHEN a.encryption_ver = 0",
        (
            "    AND (a.payload->>'agent_principal_id') ~ "
            "'^[0-9a-fA-F]{8}-[0-9a-fA-F]{4}-[0-9a-fA-F]{4}-[0-9a-fA-F]{4}-[0-9a-fA-F]{12}$'"
        ),
        "  THEN (a.payload->>'agent_principal_id')::uuid",
        "  ELSE NULL",
        "END",
        "WHERE a.workspace_id = :ws_id",
        "  AND a.event_type = ANY(:event_types)",
    ]
    params: dict[str, Any] = {
        "ws_id": workspace_id,
        "event_types": list(_LEMMA_EVENT_TYPE_VALUES),
        "limit": bounded_limit,
    }
    if verdict is not None:
        sql_parts.append("  AND a.payload->>'verdict' = :verdict")
        params["verdict"] = verdict
    if object_id is not None:
        sql_parts.append("  AND (a.object_id = :oid OR a.payload->>'object_id' = :oid_str)")
        params["oid"] = object_id
        params["oid_str"] = str(object_id)

    sql_parts.append("ORDER BY a.recorded_at DESC, a.id DESC LIMIT :limit")
    rows = (await session.execute(text("\n".join(sql_parts)), params)).mappings().all()

    results: list[StoredLemmaReceiptRow] = []
    for row in rows:
        raw_payload = row["payload"]
        if row["encryption_ver"] != 0 or not isinstance(raw_payload, dict):
            payload_dict: dict[str, Any] = {}
            verified = False
        else:
            payload_dict = dict(raw_payload)
            # Fail closed when master_kek is configured so stripping HMAC fields
            # and recomputing an unkeyed receipt_sha256 never verifies as intact.
            verified = verify_lemma_proof_receipt(
                payload_dict,
                master_kek=master_kek,
                expected_workspace_id=row["workspace_id"],
            )

        actor_id, actor_name = _redact_row_actor_fields(
            actor_id=row["actor_principal_id"],
            actor_name=row["actor_display_name"],
            actor_ws=row["actor_workspace_id"],
            payload_pid_ws=row.get("payload_principal_workspace_id"),
            payload_aid_ws=row.get("payload_agent_workspace_id"),
            payload_dict=payload_dict,
            workspace_id=workspace_id,
            is_server_admin=is_server_admin,
        )

        results.append(
            StoredLemmaReceiptRow(
                activity_id=row["activity_id"],
                created_at=row["created_at"],
                event_type=str(row["event_type"]),
                workspace_id=row["workspace_id"],
                object_id=row["object_id"],
                object_type=row["object_type"],
                canonical_key=row["canonical_key"],
                actor_principal_id=actor_id,
                actor_display_name=actor_name,
                receipt=payload_dict,
                integrity_verified=verified,
            )
        )
    return results
