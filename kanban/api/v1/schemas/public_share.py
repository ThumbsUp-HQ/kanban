# Copyright 2026 Kanban Platform Contributors
# Apache-2.0 License. See LICENSE for details.
"""Pydantic v2 schemas for multi-preset public project shares (KAN-604).

All public wire DTOs enforce ``ConfigDict(extra="forbid")`` as strict allowlists:
no emails, principal UUIDs, OAuth subjects, internal admin descriptions, scripted
custom fields, private views, workflow gate transcripts, or raw audit hashes may
cross the unauthenticated response boundary.
"""

from __future__ import annotations

import math
import uuid  # noqa: TC003  # Runtime Pydantic field resolution
from datetime import date, datetime  # noqa: TC003  # Runtime Pydantic field resolution
from typing import Annotated, Final, Literal, Self

from pydantic import BaseModel, ConfigDict, Field, field_validator, model_validator

from kanban.api.v1.schemas.flow_metrics import (  # noqa: TC001  # Runtime Pydantic field resolution
    CfdSeries,
    ColumnAgingThresholds,
    MonteCarloForecast,
    PercentileValues,
)

PUBLIC_SHARE_VIEW_KEYS: Final[tuple[str, ...]] = (
    "list",
    "board",
    "table",
    "calendar",
    "timeline",
    "cycles",
    "modules",
    "project_docs",
    "project_stickies",
    "analytics",
    "saved_views",
)

ISSUE_BEARING_VIEW_KEYS: Final[frozenset[str]] = frozenset(
    {
        "list",
        "board",
        "table",
        "calendar",
        "timeline",
        "cycles",
        "modules",
        "saved_views",
    }
)

MAX_ACTIVE_SHARES_PER_PROJECT: Final[int] = 25
MAX_SHARE_NAME_LENGTH: Final[int] = 80
MAX_SHARE_DESCRIPTION_LENGTH: Final[int] = 280

PublicShareViewKey = Literal[
    "list",
    "board",
    "table",
    "calendar",
    "timeline",
    "cycles",
    "modules",
    "project_docs",
    "project_stickies",
    "analytics",
    "saved_views",
]


class PublicShareMetadataPolicy(BaseModel):
    """Granular metadata disclosure toggles for a public project share link."""

    model_config = ConfigDict(extra="forbid")

    show_descriptions: bool = Field(
        default=True,
        description="Expose canonical Markdown descriptions on project, issues, and modules.",
    )
    show_fields: bool = Field(
        default=True,
        description="Expose static editable custom field values (never scripted fields).",
    )
    show_assignees: bool = Field(
        default=False,
        description="Expose display names of assignees and actors (never emails or UUIDs).",
    )
    show_comments: bool = Field(
        default=False,
        description="Expose read-only issue comments endpoint.",
    )
    show_reactions: bool = Field(
        default=False,
        description="Expose aggregate emoji reaction counts on comments (requires show_comments).",
    )
    show_history: bool = Field(
        default=False,
        description="Expose allowlisted issue history events (never gates or system events).",
    )
    show_attachments: bool = Field(
        default=False,
        description="Allow serving active project attachments and retain inline attachment URIs.",
    )

    @model_validator(mode="after")
    def _validate_reactions_require_comments(self) -> Self:
        if self.show_reactions and not self.show_comments:
            msg = "show_reactions=true requires show_comments=true"
            raise ValueError(msg)
        return self


class PublicShareMetadataPolicyPatch(BaseModel):
    """Partial update payload for public share metadata disclosure toggles."""

    model_config = ConfigDict(extra="forbid")

    show_descriptions: bool | None = None
    show_fields: bool | None = None
    show_assignees: bool | None = None
    show_comments: bool | None = None
    show_reactions: bool | None = None
    show_history: bool | None = None
    show_attachments: bool | None = None


class PublicShareCreateRequest(BaseModel):
    """Workspace-Admin AAL2 payload to create a new public project share preset."""

    model_config = ConfigDict(extra="forbid")

    name: str = Field(
        min_length=1,
        max_length=MAX_SHARE_NAME_LENGTH,
        description="Unique active share preset label (1-80 chars).",
    )
    description: str | None = Field(
        default=None,
        max_length=MAX_SHARE_DESCRIPTION_LENGTH,
        description="Optional internal admin note (never exposed on public endpoints).",
    )
    shared_views: list[PublicShareViewKey] = Field(
        min_length=1,
        description="Non-empty list of project views enabled for this share preset.",
    )
    default_view: PublicShareViewKey = Field(
        description="Initial landing view; must be included in shared_views.",
    )
    metadata_policy: PublicShareMetadataPolicy = Field(
        default_factory=PublicShareMetadataPolicy,
        description="Metadata disclosure policy toggles.",
    )
    acknowledged_public_exposure: Literal[True] = Field(
        description="Explicit administrator acknowledgement of unauthenticated public access.",
    )

    @field_validator("name")
    @classmethod
    def _validate_name(cls, val: str) -> str:
        clean = val.strip()
        if not (1 <= len(clean) <= MAX_SHARE_NAME_LENGTH):
            msg = f"Share name must be between 1 and {MAX_SHARE_NAME_LENGTH} characters"
            raise ValueError(msg)
        return clean

    @field_validator("description")
    @classmethod
    def _validate_description(cls, val: str | None) -> str | None:
        if val is None:
            return None
        clean = val.strip()
        if not clean:
            return None
        if len(clean) > MAX_SHARE_DESCRIPTION_LENGTH:
            msg = f"Description cannot exceed {MAX_SHARE_DESCRIPTION_LENGTH} characters"
            raise ValueError(msg)
        return clean

    @field_validator("shared_views")
    @classmethod
    def _dedupe_views(cls, views: list[PublicShareViewKey]) -> list[PublicShareViewKey]:
        deduped: list[PublicShareViewKey] = []
        seen: set[str] = set()
        for view in views:
            if view not in seen:
                seen.add(view)
                deduped.append(view)
        if not deduped:
            msg = "shared_views must contain at least one view"
            raise ValueError(msg)
        return deduped

    @model_validator(mode="after")
    def _validate_default_in_shared(self) -> Self:
        if self.default_view not in self.shared_views:
            msg = "default_view must be included in shared_views"
            raise ValueError(msg)
        return self


class PublicShareUpdateRequest(BaseModel):
    """Workspace-Admin AAL2 payload to update an active public project share preset."""

    model_config = ConfigDict(extra="forbid")

    name: str | None = Field(default=None, min_length=1, max_length=MAX_SHARE_NAME_LENGTH)
    description: str | None = Field(default=None, max_length=MAX_SHARE_DESCRIPTION_LENGTH)
    shared_views: list[PublicShareViewKey] | None = Field(default=None, min_length=1)
    default_view: PublicShareViewKey | None = None
    metadata_policy: PublicShareMetadataPolicyPatch | None = None

    @field_validator("name")
    @classmethod
    def _validate_name(cls, val: str | None) -> str | None:
        if val is None:
            return None
        clean = val.strip()
        if not (1 <= len(clean) <= MAX_SHARE_NAME_LENGTH):
            msg = f"Share name must be between 1 and {MAX_SHARE_NAME_LENGTH} characters"
            raise ValueError(msg)
        return clean

    @field_validator("description")
    @classmethod
    def _validate_description(cls, val: str | None) -> str | None:
        if val is None:
            return None
        clean = val.strip()
        if not clean:
            return None
        if len(clean) > MAX_SHARE_DESCRIPTION_LENGTH:
            msg = f"Description cannot exceed {MAX_SHARE_DESCRIPTION_LENGTH} characters"
            raise ValueError(msg)
        return clean

    @field_validator("shared_views")
    @classmethod
    def _dedupe_views(
        cls, views: list[PublicShareViewKey] | None
    ) -> list[PublicShareViewKey] | None:
        if views is None:
            return None
        deduped: list[PublicShareViewKey] = []
        seen: set[str] = set()
        for view in views:
            if view not in seen:
                seen.add(view)
                deduped.append(view)
        if not deduped:
            msg = "shared_views must contain at least one view"
            raise ValueError(msg)
        return deduped


class PublicShareAdminResponse(BaseModel):
    """Administrative representation of a project public share preset."""

    model_config = ConfigDict(extra="forbid")

    id: uuid.UUID
    project_id: uuid.UUID
    name: str
    description: str | None = None
    shared_views: list[PublicShareViewKey]
    default_view: PublicShareViewKey
    metadata_policy: PublicShareMetadataPolicy
    share_url: str | None = Field(
        default=None,
        description="Unsealed public share URL (populated ONLY for active shares).",
    )
    share_path: str | None = Field(
        default=None,
        description="Relative public share path (populated ONLY for active shares).",
    )
    is_revoked: bool
    created_by_id: uuid.UUID
    acknowledged_at: datetime
    acknowledged_by_id: uuid.UUID
    created_at: datetime
    updated_at: datetime
    revoked_at: datetime | None = None
    revoked_by_id: uuid.UUID | None = None


class PublicShareAdminListResponse(BaseModel):
    """List response for project public shares returned to authorized admins."""

    model_config = ConfigDict(extra="forbid")

    items: list[PublicShareAdminResponse]
    active_count: int
    max_active_shares: int = MAX_ACTIVE_SHARES_PER_PROJECT


class PublicShareRevokeAllResponse(BaseModel):
    """Summary returned after bulk revoking active public shares on a project."""

    model_config = ConfigDict(extra="forbid")

    revoked_count: int


# ---------------------------------------------------------------------------
# Strict Unauthenticated Public Wire Allowlist DTOs (Zero PII / Zero Leaks)
# ---------------------------------------------------------------------------


class PublicShareWorkflowState(BaseModel):
    """Allowlisted workflow state metadata exposed on a public share."""

    model_config = ConfigDict(extra="forbid")

    id: uuid.UUID
    name: str
    state_group: str
    emoji: str | None = None
    color_hex: str
    sort_order: int
    is_default: bool


class PublicSharePriority(BaseModel):
    """Allowlisted priority metadata exposed on a public share."""

    model_config = ConfigDict(extra="forbid")

    id: uuid.UUID
    slug: str
    label: str
    emoji: str | None = None
    color_hex: str
    sort_order: int
    is_default: bool


class PublicShareLabel(BaseModel):
    """Allowlisted label metadata exposed on a public share."""

    model_config = ConfigDict(extra="forbid")

    id: uuid.UUID
    name: str
    color_hex: str
    exclusive_group: str | None = None


class PublicShareProjectMeta(BaseModel):
    """Allowlisted project metadata exposed in the public bootstrap manifest."""

    model_config = ConfigDict(extra="forbid")

    identifier: str
    name: str
    description_markdown: str | None = None
    icon_type: Literal["letters", "emoji", "image"]
    icon_emoji: str | None = None
    icon_url: str | None = None
    workflow_states: list[PublicShareWorkflowState]
    priorities: list[PublicSharePriority]
    labels: list[PublicShareLabel]


class PublicShareManifestResponse(BaseModel):
    """Bootstrap manifest returned by GET /api/v1/public/shares/{token}."""

    model_config = ConfigDict(extra="forbid")

    project: PublicShareProjectMeta
    share_name: str
    default_view: PublicShareViewKey
    shared_views: list[PublicShareViewKey]
    metadata_policy: PublicShareMetadataPolicy


class PublicShareAssignee(BaseModel):
    """Allowlisted assignee summary without principal UUIDs, emails, or OAuth subjects."""

    model_config = ConfigDict(extra="forbid")

    display_name: str
    kind: Literal["member", "external"]


MAX_PUBLIC_CUSTOM_FIELD_LIST_ITEMS: Final[int] = 64
MAX_PUBLIC_CUSTOM_FIELD_DICT_KEYS: Final[int] = 32
MAX_PUBLIC_CUSTOM_FIELD_STRING_LEN: Final[int] = 16384
MAX_PUBLIC_CUSTOM_FIELD_STRING_BYTES: Final[int] = 16384
MAX_PUBLIC_CUSTOM_FIELD_VALUE_BYTES: Final[int] = 32768
MAX_PUBLIC_ISSUE_CUSTOM_FIELDS_BYTES: Final[int] = 65536
MAX_PUBLIC_CUSTOM_FIELD_DICT_KEY_LEN: Final[int] = 128

PUBLIC_USER_CF_DICT_KEYS: Final[frozenset[str]] = frozenset(
    {"display_name", "name", "kind", "initials", "color_token"}
)
PUBLIC_DISPLAY_CF_DICT_KEYS: Final[frozenset[str]] = frozenset(
    {
        "value",
        "label",
        "color_token",
        "color_hex",
        "color",
        "name",
        "title",
        "href",
        "url",
        "text",
        "status",
        "kind",
        "emoji",
        "icon",
        "display_name",
        "initials",
    }
)
ALLOWED_PUBLIC_CF_DICT_KEYS: Final[frozenset[str]] = (
    PUBLIC_USER_CF_DICT_KEYS | PUBLIC_DISPLAY_CF_DICT_KEYS
)
_ALLOWED_PUBLIC_HISTORY_SUMMARY_KEYS: Final[frozenset[str]] = frozenset(
    {
        "key",
        "from_state",
        "to_state",
        "from_priority",
        "to_priority",
        "added",
        "removed",
        "from_cycle",
        "to_cycle",
        "assignee_display_name",
    }
)

PublicCustomFieldPrimitive = str | int | float | bool | None
PublicCustomFieldSafeDict = Annotated[
    dict[str, PublicCustomFieldPrimitive],
    Field(max_length=MAX_PUBLIC_CUSTOM_FIELD_DICT_KEYS),
]
PublicCustomFieldValueType = (
    PublicCustomFieldPrimitive
    | PublicCustomFieldSafeDict
    | Annotated[
        list[PublicCustomFieldPrimitive | PublicCustomFieldSafeDict],
        Field(max_length=MAX_PUBLIC_CUSTOM_FIELD_LIST_ITEMS),
    ]
)


def estimate_public_cf_utf8_bytes(val: object) -> int:
    """Estimate compact JSON-serialized UTF-8 byte length of a custom field value."""
    result: int
    if val is None or isinstance(val, bool):
        result = 5 if val is False else 4
    elif isinstance(val, (int, float)):
        result = len(str(val))
    elif isinstance(val, str):
        result = len(val.encode("utf-8", errors="replace")) + 2
    elif isinstance(val, list):
        result = (
            2 if not val else 2 + sum(estimate_public_cf_utf8_bytes(item) + 1 for item in val) - 1
        )
    elif isinstance(val, dict):
        result = (
            2
            if not val
            else 2
            + sum(
                len(str(k).encode("utf-8", errors="replace")) + 4 + estimate_public_cf_utf8_bytes(v)
                for k, v in val.items()
            )
            + max(0, len(val) - 1)
        )
    else:
        result = len(str(val).encode("utf-8", errors="replace"))
    return result


def _validate_public_cf_primitive(val: object) -> PublicCustomFieldPrimitive:
    """Validate an allowlisted custom field scalar primitive."""
    if val is None or isinstance(val, bool):
        return val
    if isinstance(val, int):
        return val
    if isinstance(val, float):
        if not math.isfinite(val):
            msg = "Custom field float values must be finite"
            raise ValueError(msg)
        return val
    if isinstance(val, str):
        if len(val) > MAX_PUBLIC_CUSTOM_FIELD_STRING_LEN:
            msg = (
                f"Custom field string exceeds maximum length ({MAX_PUBLIC_CUSTOM_FIELD_STRING_LEN})"
            )
            raise ValueError(msg)
        if len(val.encode("utf-8", errors="replace")) > MAX_PUBLIC_CUSTOM_FIELD_STRING_BYTES:
            msg = (
                "Custom field string exceeds maximum UTF-8 byte length "
                f"({MAX_PUBLIC_CUSTOM_FIELD_STRING_BYTES})"
            )
            raise ValueError(msg)
        return val
    msg = f"Unsupported custom field primitive type: {type(val).__name__}"
    raise ValueError(msg)


def _validate_public_cf_dict(
    val: dict[object, object],
) -> dict[str, PublicCustomFieldPrimitive]:
    """Validate a bounded flat custom field display dictionary of primitives."""
    if len(val) > MAX_PUBLIC_CUSTOM_FIELD_DICT_KEYS:
        msg = f"Custom field dict exceeds maximum keys ({MAX_PUBLIC_CUSTOM_FIELD_DICT_KEYS})"
        raise ValueError(msg)
    out: dict[str, PublicCustomFieldPrimitive] = {}
    for k, v in val.items():
        if not isinstance(k, str) or not (1 <= len(k) <= MAX_PUBLIC_CUSTOM_FIELD_DICT_KEY_LEN):
            msg = (
                "Custom field dict keys must be non-empty strings of at most "
                f"{MAX_PUBLIC_CUSTOM_FIELD_DICT_KEY_LEN} characters"
            )
            raise ValueError(msg)
        if k.strip().lower() not in ALLOWED_PUBLIC_CF_DICT_KEYS:
            msg = f"Custom field dict key '{k}' is not allowlisted on public shares"
            raise ValueError(msg)
        out[k] = _validate_public_cf_primitive(v)
    return out


class PublicShareCustomFieldValue(BaseModel):
    """Static editable custom field value exposed when show_fields=True."""

    model_config = ConfigDict(extra="forbid")

    slug: str
    name: str
    output_format: str
    value: PublicCustomFieldValueType

    @field_validator("value", mode="before")
    @classmethod
    def _validate_allowlisted_value(cls, val: object) -> PublicCustomFieldValueType:
        """Enforce strict allowlisted display primitives/containers and bounded UTF-8 bytes."""
        result: PublicCustomFieldValueType
        if isinstance(val, list):
            if len(val) > MAX_PUBLIC_CUSTOM_FIELD_LIST_ITEMS:
                msg = (
                    "Custom field list exceeds maximum items "
                    f"({MAX_PUBLIC_CUSTOM_FIELD_LIST_ITEMS})"
                )
                raise ValueError(msg)
            items: list[PublicCustomFieldPrimitive | dict[str, PublicCustomFieldPrimitive]] = []
            for item in val:
                if isinstance(item, dict):
                    items.append(_validate_public_cf_dict(item))
                else:
                    items.append(_validate_public_cf_primitive(item))
            result = items
        elif isinstance(val, dict):
            result = _validate_public_cf_dict(val)
        else:
            result = _validate_public_cf_primitive(val)
        if estimate_public_cf_utf8_bytes(result) > MAX_PUBLIC_CUSTOM_FIELD_VALUE_BYTES:
            msg = (
                "Custom field value exceeds maximum UTF-8 byte length "
                f"({MAX_PUBLIC_CUSTOM_FIELD_VALUE_BYTES})"
            )
            raise ValueError(msg)
        return result


class PublicShareIssueSummary(BaseModel):
    """Allowlisted issue representation for public list/board/table/calendar/timeline views."""

    model_config = ConfigDict(extra="forbid")

    key: str
    sequence_id: int
    summary: str
    description_markdown: str | None = None
    state: PublicShareWorkflowState
    priority: PublicSharePriority
    labels: list[PublicShareLabel] = Field(default_factory=list)
    assignees: list[PublicShareAssignee] = Field(default_factory=list)
    cycle_id: uuid.UUID | None = None
    cycle_name: str | None = None
    module_ids: list[uuid.UUID] = Field(default_factory=list)
    module_names: list[str] = Field(default_factory=list)
    parent_issue_key: str | None = None
    start_date: date | None = None
    due_date: date | None = None
    board_rank: str
    custom_fields: list[PublicShareCustomFieldValue] = Field(default_factory=list)
    created_at: datetime
    updated_at: datetime

    @model_validator(mode="after")
    def _validate_aggregate_custom_field_bytes(self) -> Self:
        total_bytes = 0
        for cf in self.custom_fields:
            total_bytes += (
                len(cf.slug.encode("utf-8", errors="replace"))
                + len(cf.name.encode("utf-8", errors="replace"))
                + len(cf.output_format.encode("utf-8", errors="replace"))
                + estimate_public_cf_utf8_bytes(cf.value)
            )
            if total_bytes > MAX_PUBLIC_ISSUE_CUSTOM_FIELDS_BYTES:
                msg = (
                    "Aggregate custom fields exceed maximum UTF-8 byte budget "
                    f"({MAX_PUBLIC_ISSUE_CUSTOM_FIELDS_BYTES})"
                )
                raise ValueError(msg)
        return self


PublicShareSortKey = Literal["board_rank", "updated_desc", "sequence_desc", "priority"]


class PublicShareIssueListResponse(BaseModel):
    """Allowlisted paginated list of issues returned by GET /api/v1/public/shares/{token}/issues."""

    model_config = ConfigDict(extra="forbid")

    items: list[PublicShareIssueSummary]
    total: int
    total_project: int = 0
    state_counts: dict[str, int] = Field(default_factory=dict)
    filtered_state_counts: dict[str, int] = Field(default_factory=dict)
    has_more: bool = False
    next_offset: int | None = None


class PublicShareReactionCount(BaseModel):
    """Aggregated reaction count without disclosing individual reacting principals."""

    model_config = ConfigDict(extra="forbid")

    emoji: str
    count: int


class PublicShareComment(BaseModel):
    """Allowlisted public issue comment."""

    model_config = ConfigDict(extra="forbid")

    id: uuid.UUID
    parent_comment_id: uuid.UUID | None = None
    author_display_name: str
    body_markdown: str
    reactions: list[PublicShareReactionCount] = Field(default_factory=list)
    created_at: datetime
    edited_at: datetime | None = None


class PublicShareCommentListResponse(BaseModel):
    """List of allowlisted comments for a public shared issue."""

    model_config = ConfigDict(extra="forbid")

    items: list[PublicShareComment]


class PublicShareHistoryItem(BaseModel):
    """Allowlisted, scrubbed issue history event."""

    model_config = ConfigDict(extra="forbid")

    id: uuid.UUID
    event_type: str
    actor_display_name: str
    summary_fields: dict[str, str | list[str] | None] = Field(default_factory=dict)
    recorded_at: datetime

    @field_validator("summary_fields")
    @classmethod
    def _validate_summary_fields(
        cls, val: dict[str, str | list[str] | None]
    ) -> dict[str, str | list[str] | None]:
        for key in val:
            if key not in _ALLOWED_PUBLIC_HISTORY_SUMMARY_KEYS:
                msg = f"History summary field '{key}' is not allowlisted on public shares"
                raise ValueError(msg)
        return val


class PublicShareHistoryListResponse(BaseModel):
    """List of allowlisted history events for a public shared issue."""

    model_config = ConfigDict(extra="forbid")

    items: list[PublicShareHistoryItem]


class PublicShareCycle(BaseModel):
    """Allowlisted cycle summary for public share view."""

    model_config = ConfigDict(extra="forbid")

    id: uuid.UUID
    name: str
    status: str
    start_date: date | None = None
    end_date: date | None = None
    issue_count: int = 0
    completed_count: int = 0


class PublicShareCycleListResponse(BaseModel):
    """List of allowlisted project cycles."""

    model_config = ConfigDict(extra="forbid")

    items: list[PublicShareCycle]


class PublicShareModule(BaseModel):
    """Allowlisted module summary for public share view."""

    model_config = ConfigDict(extra="forbid")

    id: uuid.UUID
    name: str
    status: str
    description_markdown: str | None = None
    lead_display_name: str | None = None
    start_date: date | None = None
    target_date: date | None = None
    issue_count: int = 0
    completed_count: int = 0


class PublicShareModuleListResponse(BaseModel):
    """List of allowlisted project modules."""

    model_config = ConfigDict(extra="forbid")

    items: list[PublicShareModule]


class PublicSharePage(BaseModel):
    """Allowlisted page inside a public project doc."""

    model_config = ConfigDict(extra="forbid")

    id: uuid.UUID
    parent_page_id: uuid.UUID | None = None
    title: str
    body_markdown: str
    sort_rank: str
    updated_at: datetime


class PublicShareDoc(BaseModel):
    """Allowlisted project document with its non-deleted pages."""

    model_config = ConfigDict(extra="forbid")

    id: uuid.UUID
    title: str
    body_markdown: str
    pages: list[PublicSharePage] = Field(default_factory=list)
    updated_at: datetime


class PublicShareDocListResponse(BaseModel):
    """List of allowlisted project docs."""

    model_config = ConfigDict(extra="forbid")

    items: list[PublicShareDoc]


class PublicShareSticky(BaseModel):
    """Allowlisted project sticky note."""

    model_config = ConfigDict(extra="forbid")

    id: uuid.UUID
    title: str
    body_markdown: str
    color_token: str
    sort_rank: str
    updated_at: datetime


class PublicShareStickyListResponse(BaseModel):
    """List of allowlisted project stickies."""

    model_config = ConfigDict(extra="forbid")

    items: list[PublicShareSticky]


PublicShareStateGroup = Literal["backlog", "unstarted", "started", "completed", "cancelled"]
PublicShareSavedViewColumn = Literal[
    "key",
    "summary",
    "state",
    "priority",
    "labels",
    "start_date",
    "due_date",
    "created_at",
    "updated_at",
    "cycle",
    "modules",
    "assignees",
]


class PublicShareSavedViewFilters(BaseModel):
    """Strict positive-allowlist saved-view filters (zero principal UUIDs)."""

    model_config = ConfigDict(extra="forbid")

    state_ids: list[uuid.UUID] = Field(default_factory=list, max_length=50)
    state_groups: list[PublicShareStateGroup] = Field(default_factory=list, max_length=50)
    priority_ids: list[uuid.UUID] = Field(default_factory=list, max_length=50)
    label_ids: list[uuid.UUID] = Field(default_factory=list, max_length=50)
    label_match: Literal["any", "all"] | None = None
    cycle_ids: list[uuid.UUID] = Field(default_factory=list, max_length=50)
    module_ids: list[uuid.UUID] = Field(default_factory=list, max_length=50)
    start_date: str | None = Field(default=None, max_length=64)
    due_date: str | None = Field(default=None, max_length=64)
    start_date_from: str | None = Field(default=None, max_length=64)
    start_date_to: str | None = Field(default=None, max_length=64)
    due_date_from: str | None = Field(default=None, max_length=64)
    due_date_to: str | None = Field(default=None, max_length=64)
    overdue_only: bool | None = None
    blocked: bool | None = None
    search_query: str | None = Field(default=None, max_length=200)


class PublicShareSavedViewDisplayProps(BaseModel):
    """Strict positive-allowlist saved-view UI display properties."""

    model_config = ConfigDict(extra="forbid")

    show_empty_groups: bool | None = None
    compact_mode: bool | None = None
    show_labels: bool | None = None
    show_priority: bool | None = None
    show_due_date: bool | None = None
    show_start_date: bool | None = None
    show_cycle: bool | None = None
    show_module: bool | None = None
    show_assignees: bool | None = None
    show_sub_issues: bool | None = None
    visible_columns: list[PublicShareSavedViewColumn] | None = Field(default=None, max_length=32)


class PublicShareSavedView(BaseModel):
    """Allowlisted project-scoped saved view definition."""

    model_config = ConfigDict(extra="forbid")

    id: uuid.UUID
    name: str
    summary_markdown: str | None = None
    layout: str
    group_by: str | None = None
    sub_group_by: str | None = None
    filters: PublicShareSavedViewFilters = Field(default_factory=PublicShareSavedViewFilters)
    display_props: PublicShareSavedViewDisplayProps = Field(
        default_factory=PublicShareSavedViewDisplayProps
    )
    sort_rank: str


class PublicShareSavedViewListResponse(BaseModel):
    """List of allowlisted project saved views."""

    model_config = ConfigDict(extra="forbid")

    items: list[PublicShareSavedView]


class PublicShareCycleLeadPoint(BaseModel):
    """Allowlisted cycle/lead time scatterplot point without internal UUIDs."""

    model_config = ConfigDict(extra="forbid")

    issue_key: str
    title: str
    completed_at: str
    cycle_time_days: float
    lead_time_days: float


class PublicShareCycleLeadMetrics(BaseModel):
    """Allowlisted cycle/lead time metrics."""

    model_config = ConfigDict(extra="forbid")

    points: list[PublicShareCycleLeadPoint]
    cycle_time_percentiles: PercentileValues
    lead_time_percentiles: PercentileValues
    total_completed_in_window: int


class PublicShareAgingWipIssue(BaseModel):
    """Allowlisted aging WIP item without internal issue UUID."""

    model_config = ConfigDict(extra="forbid")

    issue_key: str
    title: str
    state_name: str
    state_color_hex: str
    age_in_current_state_hours: float
    total_wip_hours: float
    state_entered_at: str
    first_started_at: str


class PublicShareAgingWipMetrics(BaseModel):
    """Allowlisted aging WIP metrics."""

    model_config = ConfigDict(extra="forbid")

    active_issues: list[PublicShareAgingWipIssue]
    column_thresholds: dict[str, ColumnAgingThresholds]
    total_active_wip: int


class PublicShareAnalyticsResponse(BaseModel):
    """Allowlisted flow telemetry response for public analytics view."""

    model_config = ConfigDict(extra="forbid")

    project_key: str
    window_days: int
    cfd: CfdSeries
    cycle_lead_time: PublicShareCycleLeadMetrics
    aging_wip: PublicShareAgingWipMetrics
    monte_carlo: MonteCarloForecast
