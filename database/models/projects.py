"""Project and planning models: projects, states, priorities, labels, cycles, modules, views."""

import uuid
from datetime import date
from typing import Any

from sqlalchemy import (
    BigInteger,
    Boolean,
    CheckConstraint,
    Computed,
    Date,
    ForeignKey,
    ForeignKeyConstraint,
    Integer,
    LargeBinary,
    SmallInteger,
    String,
    UniqueConstraint,
    text,
)
from sqlalchemy.dialects.postgresql import JSONB
from sqlalchemy.orm import Mapped, mapped_column

from database.models.base import (
    Base,
    ObjectKind,
    ViewLayout,
    object_kind_pg_enum,
    view_layout_pg_enum,
)


class Project(Base):
    """Project entity scoping workflow states, cycles, modules, and issues."""

    __tablename__ = "projects"
    __table_args__ = (
        ForeignKeyConstraint(
            ["id", "object_type"],
            ["objects.id", "objects.object_type"],
            ondelete="RESTRICT",
        ),
        UniqueConstraint("workspace_id", "identifier", name="projects_workspace_id_identifier_key"),
        CheckConstraint(
            "default_gate_timeout_ms IS NULL OR default_gate_timeout_ms BETWEEN 1000 AND 3600000",
            name="chk_projects_default_gate_timeout_ms",
        ),
        CheckConstraint(
            "default_max_rework_attempts BETWEEN 0 AND 20",
            name="chk_projects_default_max_rework_attempts",
        ),
        CheckConstraint(
            "icon_type IN ('letters', 'emoji', 'image')",
            name="chk_projects_icon_type",
        ),
        CheckConstraint(
            "icon_emoji IS NULL OR octet_length(icon_emoji) BETWEEN 1 AND 32",
            name="chk_projects_icon_emoji_len",
        ),
        # CASCADING CONTRACT [URI-01]: Content-addressed SHA-256 icon storage key check constraint.
        CheckConstraint(
            "icon_storage_key IS NULL "
            "OR icon_storage_key ~ '^sha256/[0-9a-f]{2}/[0-9a-f]{2}/[0-9a-f]{64}$'",
            name="chk_projects_icon_storage_key",
        ),
        CheckConstraint(
            "icon_content_type IS NULL "
            "OR icon_content_type IN ('image/png', 'image/jpeg', 'image/webp', 'image/svg+xml')",
            name="chk_projects_icon_content_type",
        ),
        CheckConstraint(
            "icon_sha256 IS NULL OR octet_length(icon_sha256) = 32",
            name="chk_projects_icon_sha256_len",
        ),
        CheckConstraint(
            "(icon_type = 'letters' AND icon_emoji IS NULL AND icon_storage_key IS NULL "
            "AND icon_content_type IS NULL AND icon_sha256 IS NULL) "
            "OR (icon_type = 'emoji' AND icon_emoji IS NOT NULL AND icon_storage_key IS NULL "
            "AND icon_content_type IS NULL AND icon_sha256 IS NULL) "
            "OR (icon_type = 'image' AND icon_emoji IS NULL AND icon_storage_key IS NOT NULL "
            "AND icon_content_type IS NOT NULL AND icon_sha256 IS NOT NULL)",
            name="chk_projects_icon_invariants",
        ),
        CheckConstraint(
            "jsonb_typeof(feature_overrides_json) = 'object' "
            "AND NOT (feature_overrides_json ? 'issues')",
            name="chk_projects_feature_overrides_json",
        ),
    )

    id: Mapped[uuid.UUID] = mapped_column(primary_key=True)
    object_type: Mapped[ObjectKind] = mapped_column(
        object_kind_pg_enum, nullable=False, server_default=text("'project'")
    )
    workspace_id: Mapped[uuid.UUID] = mapped_column(
        ForeignKey("workspaces.id", ondelete="RESTRICT"), nullable=False
    )
    identifier: Mapped[str] = mapped_column(String, nullable=False)
    name: Mapped[str] = mapped_column(String, nullable=False)
    description_markdown: Mapped[str] = mapped_column(
        String, nullable=False, server_default=text("''")
    )
    modules_enabled: Mapped[bool] = mapped_column(
        Boolean, nullable=False, server_default=text("false")
    )
    feature_overrides_json: Mapped[dict[str, bool]] = mapped_column(
        JSONB, nullable=False, server_default=text("'{}'::jsonb")
    )
    issue_seq_counter: Mapped[int] = mapped_column(
        BigInteger, nullable=False, server_default=text("0")
    )
    skip_loaded_sequence_numbers: Mapped[bool] = mapped_column(
        Boolean, nullable=False, server_default=text("false")
    )
    is_benchmark_fixture: Mapped[bool] = mapped_column(
        Boolean, nullable=False, server_default=text("false")
    )
    auto_archive_days: Mapped[int | None] = mapped_column(Integer, nullable=True)
    default_gate_timeout_ms: Mapped[int | None] = mapped_column(Integer, nullable=True)
    default_max_rework_attempts: Mapped[int] = mapped_column(
        SmallInteger, nullable=False, default=3, server_default=text("3")
    )
    icon_type: Mapped[str] = mapped_column(String, nullable=False, server_default=text("'letters'"))
    icon_emoji: Mapped[str | None] = mapped_column(String, nullable=True)
    icon_storage_key: Mapped[str | None] = mapped_column(String, nullable=True)
    icon_content_type: Mapped[str | None] = mapped_column(String, nullable=True)
    icon_sha256: Mapped[bytes | None] = mapped_column(LargeBinary, nullable=True)

    @property
    def cycles_enabled(self) -> bool:
        """Dynamic toggle for cycles feature (defaults to True)."""
        return getattr(self, "_cycles_enabled", True)

    @cycles_enabled.setter
    def cycles_enabled(self, val: bool) -> None:
        self._cycles_enabled = val


class WorkflowState(Base):
    """Configurable project lifecycle workflow state."""

    __tablename__ = "workflow_states"
    __table_args__ = (
        UniqueConstraint("project_id", "name", name="workflow_states_project_id_name_key"),
        CheckConstraint(
            "emoji IS NULL OR ("
            "octet_length(emoji) BETWEEN 1 AND 32 AND emoji !~ '[[:cntrl:][:space:]<>]'"
            ")",
            name="chk_workflow_states_emoji",
        ),
    )

    id: Mapped[uuid.UUID] = mapped_column(primary_key=True, server_default=text("uuidv7()"))
    workspace_id: Mapped[uuid.UUID] = mapped_column(
        ForeignKey("workspaces.id", ondelete="RESTRICT"), nullable=False
    )
    project_id: Mapped[uuid.UUID] = mapped_column(
        ForeignKey("projects.id", ondelete="RESTRICT"), nullable=False
    )
    name: Mapped[str] = mapped_column(String, nullable=False)
    state_group: Mapped[str] = mapped_column(String, nullable=False)
    emoji: Mapped[str | None] = mapped_column(String, nullable=True)
    color_hex: Mapped[str] = mapped_column(String, nullable=False)
    sort_order: Mapped[int] = mapped_column(Integer, nullable=False, server_default=text("0"))
    is_default: Mapped[bool] = mapped_column(Boolean, nullable=False, server_default=text("false"))
    wip_soft_limit: Mapped[int | None] = mapped_column(Integer, nullable=True)
    wip_hard_limit: Mapped[int | None] = mapped_column(Integer, nullable=True)


class ProjectPriority(Base):
    """Custom project priority level and ordering token."""

    __tablename__ = "project_priorities"
    __table_args__ = (
        UniqueConstraint("project_id", "slug", name="project_priorities_project_id_slug_key"),
    )

    id: Mapped[uuid.UUID] = mapped_column(primary_key=True, server_default=text("uuidv7()"))
    workspace_id: Mapped[uuid.UUID] = mapped_column(
        ForeignKey("workspaces.id", ondelete="RESTRICT"), nullable=False
    )
    project_id: Mapped[uuid.UUID] = mapped_column(
        ForeignKey("projects.id", ondelete="RESTRICT"), nullable=False
    )
    slug: Mapped[str] = mapped_column(String, nullable=False)
    label: Mapped[str] = mapped_column(String, nullable=False)
    emoji: Mapped[str | None] = mapped_column(String, nullable=True)
    color_hex: Mapped[str] = mapped_column(String, nullable=False)
    sort_order: Mapped[int] = mapped_column(Integer, nullable=False)
    is_default: Mapped[bool] = mapped_column(Boolean, nullable=False, server_default=text("false"))


class ProjectLabel(Base):
    """Categorization label bound to a project."""

    __tablename__ = "project_labels"
    __table_args__ = (
        UniqueConstraint("project_id", "name", name="project_labels_project_id_name_key"),
    )

    id: Mapped[uuid.UUID] = mapped_column(primary_key=True, server_default=text("uuidv7()"))
    workspace_id: Mapped[uuid.UUID] = mapped_column(
        ForeignKey("workspaces.id", ondelete="RESTRICT"), nullable=False
    )
    project_id: Mapped[uuid.UUID] = mapped_column(
        ForeignKey("projects.id", ondelete="RESTRICT"), nullable=False
    )
    name: Mapped[str] = mapped_column(String, nullable=False)
    color_hex: Mapped[str] = mapped_column(String, nullable=False)
    exclusive_group: Mapped[str | None] = mapped_column(String, nullable=True)


class Cycle(Base):
    """Timeboxed development sprint/iteration."""

    __tablename__ = "cycles"
    __table_args__ = (
        ForeignKeyConstraint(
            ["id", "object_type"],
            ["objects.id", "objects.object_type"],
            ondelete="RESTRICT",
        ),
    )

    id: Mapped[uuid.UUID] = mapped_column(primary_key=True)
    object_type: Mapped[ObjectKind] = mapped_column(
        object_kind_pg_enum, nullable=False, server_default=text("'cycle'")
    )
    workspace_id: Mapped[uuid.UUID] = mapped_column(
        ForeignKey("workspaces.id", ondelete="RESTRICT"), nullable=False
    )
    project_id: Mapped[uuid.UUID] = mapped_column(
        ForeignKey("projects.id", ondelete="RESTRICT"), nullable=False
    )
    name: Mapped[str] = mapped_column(String, nullable=False)
    status: Mapped[str] = mapped_column(String, nullable=False, server_default=text("'upcoming'"))
    start_date: Mapped[date | None] = mapped_column(Date, nullable=True)
    end_date: Mapped[date | None] = mapped_column(Date, nullable=True)


class Module(Base):
    """Feature or initiative grouping within a project."""

    __tablename__ = "modules"
    __table_args__ = (
        ForeignKeyConstraint(
            ["id", "object_type"],
            ["objects.id", "objects.object_type"],
            ondelete="RESTRICT",
        ),
        UniqueConstraint("project_id", "name", name="modules_project_id_name_key"),
    )

    id: Mapped[uuid.UUID] = mapped_column(primary_key=True)
    object_type: Mapped[ObjectKind] = mapped_column(
        object_kind_pg_enum, nullable=False, server_default=text("'module'")
    )
    workspace_id: Mapped[uuid.UUID] = mapped_column(
        ForeignKey("workspaces.id", ondelete="RESTRICT"), nullable=False
    )
    project_id: Mapped[uuid.UUID] = mapped_column(
        ForeignKey("projects.id", ondelete="RESTRICT"), nullable=False
    )
    name: Mapped[str] = mapped_column(String, nullable=False)
    description_markdown: Mapped[str] = mapped_column(
        String, nullable=False, server_default=text("''")
    )
    lead_principal_id: Mapped[uuid.UUID | None] = mapped_column(
        ForeignKey("principals.id", ondelete="SET NULL"), nullable=True
    )
    status: Mapped[str] = mapped_column(String, nullable=False, server_default=text("'planned'"))
    start_date: Mapped[date | None] = mapped_column(Date, nullable=True)
    target_date: Mapped[date | None] = mapped_column(Date, nullable=True)


class ProjectModuleDefault(Base):
    """Default module assignments configured per project."""

    __tablename__ = "project_module_defaults"

    project_id: Mapped[uuid.UUID] = mapped_column(
        ForeignKey("projects.id", ondelete="RESTRICT"), primary_key=True
    )
    module_id: Mapped[uuid.UUID] = mapped_column(
        ForeignKey("modules.id", ondelete="CASCADE"), primary_key=True
    )
    workspace_id: Mapped[uuid.UUID] = mapped_column(
        ForeignKey("workspaces.id", ondelete="RESTRICT"), nullable=False
    )


class View(Base):
    """Saved query layout view (board, list, calendar, timeline, table)."""

    __tablename__ = "views"
    __table_args__ = (
        ForeignKeyConstraint(
            ["id", "object_type"],
            ["objects.id", "objects.object_type"],
            ondelete="RESTRICT",
        ),
    )

    id: Mapped[uuid.UUID] = mapped_column(primary_key=True)
    object_type: Mapped[ObjectKind] = mapped_column(
        object_kind_pg_enum, nullable=False, server_default=text("'view'")
    )
    workspace_id: Mapped[uuid.UUID] = mapped_column(
        ForeignKey("workspaces.id", ondelete="RESTRICT"), nullable=False
    )
    project_id: Mapped[uuid.UUID | None] = mapped_column(
        ForeignKey("projects.id", ondelete="RESTRICT"), nullable=True
    )
    owner_principal_id: Mapped[uuid.UUID] = mapped_column(
        ForeignKey("principals.id", ondelete="RESTRICT"), nullable=False
    )
    visibility: Mapped[str] = mapped_column(
        String, nullable=False, server_default=text("'project'")
    )
    name: Mapped[str] = mapped_column(String, nullable=False)
    summary_markdown: Mapped[str] = mapped_column(String, nullable=False, server_default=text("''"))
    summary_sha256: Mapped[bytes | None] = mapped_column(
        LargeBinary,
        Computed("digest(summary_markdown, 'sha256'::text)", persisted=True),
        nullable=True,
    )
    layout: Mapped[ViewLayout] = mapped_column(
        view_layout_pg_enum, nullable=False, server_default=text("'board'")
    )
    group_by: Mapped[str | None] = mapped_column(String, nullable=True)
    sub_group_by: Mapped[str | None] = mapped_column(String, nullable=True)
    filters_json: Mapped[dict[str, Any]] = mapped_column(
        JSONB, nullable=False, server_default=text("'{}'")
    )
    display_props_json: Mapped[dict[str, Any]] = mapped_column(
        JSONB, nullable=False, server_default=text("'{}'")
    )
    wip_limits_json: Mapped[dict[str, Any]] = mapped_column(
        JSONB, nullable=False, server_default=text("'{}'")
    )
    sort_rank: Mapped[str] = mapped_column(String, nullable=False, server_default=text("'a0'"))
