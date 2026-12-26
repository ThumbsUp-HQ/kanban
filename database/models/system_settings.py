# Copyright 2026 Kanban Platform Contributors
# Apache-2.0 License. See LICENSE for details.
"""System-level governance and WebAuthn multi-origin policy singleton model."""

import uuid
from datetime import datetime
from typing import Any

from sqlalchemy import Boolean, CheckConstraint, DateTime, ForeignKey, SmallInteger, String, text
from sqlalchemy.dialects.postgresql import JSONB
from sqlalchemy.orm import Mapped, mapped_column

from database.models.base import Base


class SystemSettings(Base):
    """Singleton server-wide system settings and WebAuthn origin policy."""

    __tablename__ = "system_settings"
    __table_args__ = (
        CheckConstraint("id = 1", name="system_settings_id_check"),
        CheckConstraint(
            "webauthn_multi_origin_policy IN ('allow', 'deny')",
            name="system_settings_webauthn_multi_origin_policy_check",
        ),
        CheckConstraint(
            "jsonb_typeof(extra_public_origins) = 'array'",
            name="system_settings_extra_public_origins_check",
        ),
    )

    id: Mapped[int] = mapped_column(
        SmallInteger,
        primary_key=True,
        default=1,
        server_default=text("1"),
    )
    enable_issue_export: Mapped[bool] = mapped_column(
        Boolean,
        nullable=False,
        default=True,
        server_default=text("true"),
    )
    enable_issue_import: Mapped[bool] = mapped_column(
        Boolean,
        nullable=False,
        default=True,
        server_default=text("true"),
    )
    webauthn_multi_origin_policy: Mapped[str] = mapped_column(
        String(16),
        nullable=False,
    )
    extra_public_origins: Mapped[list[Any]] = mapped_column(
        JSONB,
        nullable=False,
        default=list,
        server_default=text("'[]'::jsonb"),
    )
    fake_env_decoy_enabled: Mapped[bool] = mapped_column(
        Boolean,
        nullable=False,
        default=False,
        server_default=text("false"),
    )
    fake_env_decoy_salt: Mapped[str] = mapped_column(
        String(64),
        nullable=False,
        default="",
        server_default=text("''"),
    )
    updated_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True),
        nullable=False,
        server_default=text("now()"),
    )
    updated_by_principal_id: Mapped[uuid.UUID | None] = mapped_column(
        ForeignKey("principals.id", ondelete="SET NULL"),
        nullable=True,
    )

    def __repr__(self) -> str:
        """Sanitized string representation of SystemSettings singleton."""
        return (
            f"<SystemSettings id={self.id} "
            f"webauthn_multi_origin_policy={self.webauthn_multi_origin_policy!r} "
            f"extra_origins_count={len(self.extra_public_origins or [])}>"
        )
