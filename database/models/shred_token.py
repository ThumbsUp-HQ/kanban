# Copyright 2026 Kanban Platform Contributors
# Apache-2.0 License. See LICENSE for details.
"""SQLAlchemy 2.0 ORM model for audit crypto-shred confirmation tokens (SEC-RBAC-002)."""

from __future__ import annotations

import uuid  # noqa: TC003
from datetime import datetime  # noqa: TC003

from sqlalchemy import (
    CheckConstraint,
    DateTime,
    ForeignKey,
    Index,
    Integer,
    LargeBinary,
    String,
    text,
)
from sqlalchemy.orm import Mapped, mapped_column

from database.models.base import Base


class ShredConfirmationTokenRecord(Base):
    """Single-use PostgreSQL confirmation token for two-stage audit crypto-shredding."""

    __tablename__ = "shred_confirmation_tokens"
    __table_args__ = (
        CheckConstraint(
            "octet_length(token_sha256) = 32",
            name="shred_confirmation_tokens_token_sha256_check",
        ),
        CheckConstraint(
            "target_type IN ('activity_id', 'object_id', 'subject_principal_id')",
            name="shred_confirmation_tokens_target_type_check",
        ),
        CheckConstraint(
            "records_matched >= 0",
            name="shred_confirmation_tokens_records_matched_check",
        ),
        CheckConstraint(
            "records_to_shred >= 0",
            name="shred_confirmation_tokens_records_to_shred_check",
        ),
        CheckConstraint(
            "char_length(blast_hash) = 64",
            name="shred_confirmation_tokens_blast_hash_check",
        ),
        CheckConstraint(
            "expires_at <= created_at + interval '300 seconds'",
            name="shred_confirmation_tokens_expires_check",
        ),
        Index(
            "idx_shred_confirmation_tokens_lookup",
            "token_sha256",
            postgresql_where=text("consumed_at IS NULL"),
        ),
        Index(
            "idx_shred_confirmation_tokens_workspace_id",
            "workspace_id",
        ),
    )

    id: Mapped[uuid.UUID] = mapped_column(
        primary_key=True,
        server_default=text("uuidv7()"),
    )
    workspace_id: Mapped[uuid.UUID] = mapped_column(
        ForeignKey("workspaces.id", ondelete="CASCADE"),
        nullable=False,
    )
    token_sha256: Mapped[bytes] = mapped_column(
        LargeBinary(32),
        unique=True,
        nullable=False,
    )
    caller_principal_id: Mapped[uuid.UUID] = mapped_column(
        ForeignKey("principals.id", ondelete="CASCADE"),
        nullable=False,
    )
    target_type: Mapped[str] = mapped_column(
        String,
        nullable=False,
    )
    target_id: Mapped[uuid.UUID] = mapped_column(
        nullable=False,
    )
    records_matched: Mapped[int] = mapped_column(
        Integer,
        nullable=False,
    )
    records_to_shred: Mapped[int] = mapped_column(
        Integer,
        nullable=False,
    )
    blast_hash: Mapped[str] = mapped_column(
        String(64),
        nullable=False,
    )
    confirm_phrase: Mapped[str] = mapped_column(
        String,
        nullable=False,
    )
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True),
        server_default=text("clock_timestamp()"),
        nullable=False,
    )
    expires_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True),
        nullable=False,
    )
    consumed_at: Mapped[datetime | None] = mapped_column(
        DateTime(timezone=True),
        nullable=True,
    )
