# Copyright 2026 Kanban Platform Contributors
# Apache-2.0 License. See LICENSE for details.
"""SQLAlchemy 2.0 ORM model for multi-preset public project share links (KAN-604)."""

from __future__ import annotations

import uuid  # noqa: TC003
from datetime import datetime  # noqa: TC003
from typing import Any

from sqlalchemy import (
    CheckConstraint,
    DateTime,
    ForeignKey,
    Index,
    LargeBinary,
    String,
    text,
)
from sqlalchemy.dialects.postgresql import JSONB
from sqlalchemy.orm import Mapped, mapped_column

from database.models.base import Base


class ProjectPublicShare(Base):
    """Hardened multi-preset unauthenticated public project share link configuration."""

    __tablename__ = "project_public_shares"
    __table_args__ = (
        CheckConstraint(
            "char_length(trim(name)) BETWEEN 1 AND 80",
            name="chk_project_public_shares_name",
        ),
        CheckConstraint(
            "description IS NULL OR char_length(description) <= 280",
            name="chk_project_public_shares_description",
        ),
        CheckConstraint(
            "octet_length(token_sha256) = 32",
            name="chk_project_public_shares_token_sha256",
        ),
        CheckConstraint(
            "jsonb_typeof(shared_views_json) = 'array' "
            "AND jsonb_array_length(shared_views_json) >= 1 "
            "AND shared_views_json @> to_jsonb(default_view)",
            name="chk_project_public_shares_views_default",
        ),
        CheckConstraint(
            "jsonb_typeof(metadata_policy_json) = 'object' "
            "AND ("
            "COALESCE((metadata_policy_json ->> 'show_reactions')::boolean, false) = false "
            "OR COALESCE((metadata_policy_json ->> 'show_comments')::boolean, false) = true"
            ")",
            name="chk_project_public_shares_metadata_policy",
        ),
        CheckConstraint(
            "(revoked_at IS NULL AND revoked_by_id IS NULL) "
            "OR (revoked_at IS NOT NULL AND revoked_by_id IS NOT NULL)",
            name="chk_project_public_shares_revoked_pair",
        ),
        Index("idx_project_public_shares_workspace_id", "workspace_id"),
        Index("idx_project_public_shares_project_id", "project_id"),
        Index(
            "uq_project_public_shares_active_name",
            "project_id",
            text("lower(name)"),
            unique=True,
            postgresql_where=text("revoked_at IS NULL"),
        ),
    )

    id: Mapped[uuid.UUID] = mapped_column(primary_key=True, server_default=text("uuidv7()"))
    workspace_id: Mapped[uuid.UUID] = mapped_column(
        ForeignKey("workspaces.id", ondelete="CASCADE"), nullable=False
    )
    project_id: Mapped[uuid.UUID] = mapped_column(
        ForeignKey("projects.id", ondelete="CASCADE"), nullable=False
    )
    name: Mapped[str] = mapped_column(String, nullable=False)
    description: Mapped[str | None] = mapped_column(String, nullable=True)
    token_sha256: Mapped[bytes] = mapped_column(LargeBinary, nullable=False, unique=True)
    token_sealed: Mapped[bytes] = mapped_column(LargeBinary, nullable=False)
    wrapped_dek: Mapped[bytes] = mapped_column(LargeBinary, nullable=False)
    dek_kid: Mapped[str] = mapped_column(String, nullable=False)
    share_principal_id: Mapped[uuid.UUID] = mapped_column(
        ForeignKey("principals.id", ondelete="RESTRICT"), nullable=False
    )
    shared_views_json: Mapped[list[str]] = mapped_column(JSONB, nullable=False)
    default_view: Mapped[str] = mapped_column(String, nullable=False)
    metadata_policy_json: Mapped[dict[str, Any]] = mapped_column(JSONB, nullable=False)
    created_by_id: Mapped[uuid.UUID] = mapped_column(
        ForeignKey("principals.id", ondelete="RESTRICT"), nullable=False
    )
    acknowledged_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False)
    acknowledged_by_id: Mapped[uuid.UUID] = mapped_column(
        ForeignKey("principals.id", ondelete="RESTRICT"), nullable=False
    )
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, server_default=text("clock_timestamp()")
    )
    updated_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, server_default=text("clock_timestamp()")
    )
    revoked_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    revoked_by_id: Mapped[uuid.UUID | None] = mapped_column(
        ForeignKey("principals.id", ondelete="RESTRICT"), nullable=True
    )
