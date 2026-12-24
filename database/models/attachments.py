"""Attachment model: attachments table."""

import uuid
from datetime import datetime

from sqlalchemy import (
    CheckConstraint,
    DateTime,
    FetchedValue,
    ForeignKey,
    ForeignKeyConstraint,
    Index,
    Integer,
    LargeBinary,
    String,
    text,
)
from sqlalchemy.dialects.postgresql import ENUM
from sqlalchemy.orm import Mapped, mapped_column

from database.models.base import Base, ObjectKind


class Attachment(Base):
    """Media and file attachment associated with a project or owning object."""

    __tablename__ = "attachments"
    __table_args__ = (
        ForeignKeyConstraint(
            ["owner_object_id", "owner_object_type"],
            ["objects.id", "objects.object_type"],
            name="attachments_owner_object_fk",
            ondelete="RESTRICT",
        ),
        CheckConstraint(
            "(owner_object_id IS NULL) = (owner_object_type IS NULL)",
            name="attachments_owner_pair_check",
        ),
        CheckConstraint(
            "owner_object_type IS NULL "
            "OR owner_object_type IN ('issue', 'doc', 'page', 'sticky', 'project')",
            name="attachments_owner_object_type_check",
        ),
        CheckConstraint(
            "(issue_id IS NULL AND owner_object_type IS DISTINCT FROM 'issue') "
            "OR (issue_id IS NOT NULL AND owner_object_id = issue_id "
            "AND owner_object_type = 'issue')",
            name="attachments_issue_owner_sync_check",
        ),
        CheckConstraint(
            "owner_object_type IS DISTINCT FROM 'project' OR owner_object_id = project_id",
            name="attachments_project_owner_sync_check",
        ),
        CheckConstraint(
            "char_length(btrim(original_filename)) BETWEEN 1 AND 255",
            name="attachments_original_filename_check",
        ),
        CheckConstraint(
            "content_type IN ("
            "'image/png','image/jpeg','image/webp','image/avif','image/gif','image/svg+xml','application/pdf'"
            ")",
            name="attachments_content_type_check",
        ),
        CheckConstraint(
            "byte_size BETWEEN 1 AND 26214400",
            name="attachments_byte_size_check",
        ),
        CheckConstraint(
            "pixel_width IS NULL OR pixel_width > 0",
            name="attachments_pixel_width_check",
        ),
        CheckConstraint(
            "pixel_height IS NULL OR pixel_height > 0",
            name="attachments_pixel_height_check",
        ),
        CheckConstraint(
            "page_count IS NULL OR page_count > 0",
            name="attachments_page_count_check",
        ),
        CheckConstraint(
            "octet_length(blob_sha256) = 32",
            name="attachments_blob_sha256_check",
        ),
        # CASCADING CONTRACT [URI-01]: Content-addressed SHA-256 storage key check constraint.
        CheckConstraint(
            "storage_key ~ '^sha256/[0-9a-f]{2}/[0-9a-f]{2}/[0-9a-f]{64}$'",
            name="attachments_storage_key_check",
        ),
        Index("attachments_workspace_project_idx", "workspace_id", "project_id"),
        Index("attachments_issue_id_idx", "issue_id"),
        Index(
            "attachments_owner_object_idx",
            "workspace_id",
            "owner_object_id",
            "owner_object_type",
            postgresql_where=text("owner_object_id IS NOT NULL"),
        ),
        Index("attachments_uploaded_by_idx", "uploaded_by_id"),
        Index("attachments_storage_key_idx", "storage_key"),
        Index("attachments_blob_sha256_idx", "blob_sha256"),
    )

    id: Mapped[uuid.UUID] = mapped_column(
        primary_key=True,
        server_default=text("uuidv7()"),
    )
    workspace_id: Mapped[uuid.UUID] = mapped_column(
        ForeignKey("workspaces.id", ondelete="RESTRICT"),
        nullable=False,
    )
    project_id: Mapped[uuid.UUID] = mapped_column(
        ForeignKey("projects.id", ondelete="RESTRICT"),
        nullable=False,
    )
    issue_id: Mapped[uuid.UUID | None] = mapped_column(
        ForeignKey("issues.id", ondelete="RESTRICT"),
        nullable=True,
    )
    owner_object_id: Mapped[uuid.UUID | None] = mapped_column(
        nullable=True,
        server_default=FetchedValue(),
    )
    owner_object_type: Mapped[ObjectKind | None] = mapped_column(
        ENUM(
            ObjectKind,
            name="object_kind",
            create_type=False,
            values_callable=lambda enum_cls: [e.value for e in enum_cls],
        ),
        nullable=True,
        server_default=FetchedValue(),
    )
    uploaded_by_id: Mapped[uuid.UUID] = mapped_column(
        ForeignKey("principals.id", ondelete="RESTRICT"),
        nullable=False,
    )
    original_filename: Mapped[str] = mapped_column(
        String,
        nullable=False,
    )
    content_type: Mapped[str] = mapped_column(
        String,
        nullable=False,
    )
    byte_size: Mapped[int] = mapped_column(
        Integer,
        nullable=False,
    )
    pixel_width: Mapped[int | None] = mapped_column(
        Integer,
        nullable=True,
    )
    pixel_height: Mapped[int | None] = mapped_column(
        Integer,
        nullable=True,
    )
    page_count: Mapped[int | None] = mapped_column(
        Integer,
        nullable=True,
    )
    blob_sha256: Mapped[bytes] = mapped_column(
        LargeBinary,
        nullable=False,
    )
    storage_key: Mapped[str] = mapped_column(
        String,
        nullable=False,
    )
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True),
        nullable=False,
        server_default=text("clock_timestamp()"),
    )


class AttachmentReference(Base):
    """Indexed reference tracking table linking attachments to markdown surfaces."""

    __tablename__ = "attachment_references"
    __table_args__ = (
        CheckConstraint(
            "source_type IN ('issue', 'issue_comment', 'doc', 'page', 'sticky')",
            name="attachment_references_source_type_check",
        ),
        Index(
            "attachment_references_project_att_idx",
            "project_id",
            "attachment_id",
            "source_type",
            postgresql_where=text("project_id IS NOT NULL"),
        ),
        Index("attachment_references_source_idx", "source_type", "source_id"),
        Index("attachment_references_workspace_idx", "workspace_id"),
    )

    attachment_id: Mapped[uuid.UUID] = mapped_column(
        primary_key=True,
    )
    source_type: Mapped[str] = mapped_column(
        String,
        primary_key=True,
    )
    source_id: Mapped[uuid.UUID] = mapped_column(
        primary_key=True,
    )
    workspace_id: Mapped[uuid.UUID] = mapped_column(
        ForeignKey("workspaces.id", ondelete="CASCADE"),
        nullable=False,
    )
    project_id: Mapped[uuid.UUID | None] = mapped_column(
        ForeignKey("projects.id", ondelete="CASCADE"),
        nullable=True,
    )
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True),
        nullable=False,
        server_default=text("clock_timestamp()"),
    )
