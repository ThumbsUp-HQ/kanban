# Copyright 2026 Kanban Platform Contributors
# Apache-2.0 License. See LICENSE for details.
"""Service layer for hardened multi-preset public project shares (KAN-604).

Security invariants:
- Share tokens (`shr_` + 43-char URL-safe random bytes) are stored as SHA-256 digests
  plus AES-256-GCM envelope ciphertext bound to CRYP-04 AAD
  `kanban/public-share/v1|{share_id}|{workspace_id}|{project_id}`.
- Unauthenticated resolution calls `kb_auth.resolve_public_share_token(BYTEA)`
  (`SECURITY DEFINER`, `kb_auth_owner`), returning rows ONLY when `revoked_at IS NULL`
  and the parent project is not soft-deleted.
- Public queries execute inside a read-only `kanban_app` session bound with
  `RLSContext(principal_id=share_principal_id, workspace_id=workspace_id,
  ephemeral_project_id=project_id, credential_projects=(project_id,),
  credential_capability_mask=1, read_only=True)`.
- All public outputs pass through strict Pydantic `extra="forbid"` allowlist DTOs.
"""

from __future__ import annotations

import hashlib
import html
import json
import math
import posixpath
import re
import secrets
import time
import uuid
from collections import OrderedDict
from contextlib import asynccontextmanager
from dataclasses import dataclass
from datetime import UTC, datetime
from typing import TYPE_CHECKING, Any, Final, Literal, NoReturn, cast
from urllib.parse import unquote, urlsplit

from sqlalchemy import func, or_, select, text
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import aliased

from database.models import (
    ActivityRecord,
    Attachment,
    AttachmentReference,
    CommentReaction,
    CustomFieldDefinition,
    Cycle,
    Doc,
    Issue,
    IssueAssignee,
    IssueComment,
    IssueCustomFieldValue,
    IssueLabel,
    IssueModule,
    Module,
    ObjectKind,
    ObjectRecord,
    Page,
    Principal,
    Project,
    ProjectLabel,
    ProjectPriority,
    ProjectPublicShare,
    RbacRole,
    RoleBinding,
    Sticky,
    View,
    WorkflowState,
)
from database.session import RLSContext
from kanban.api.problems import ProblemException, not_found
from kanban.api.v1.schemas.public_share import (
    ISSUE_BEARING_VIEW_KEYS,
    MAX_ACTIVE_SHARES_PER_PROJECT,
    MAX_PUBLIC_CUSTOM_FIELD_DICT_KEY_LEN,
    MAX_PUBLIC_CUSTOM_FIELD_DICT_KEYS,
    MAX_PUBLIC_CUSTOM_FIELD_LIST_ITEMS,
    MAX_PUBLIC_CUSTOM_FIELD_STRING_BYTES,
    MAX_PUBLIC_CUSTOM_FIELD_STRING_LEN,
    MAX_PUBLIC_CUSTOM_FIELD_VALUE_BYTES,
    MAX_PUBLIC_ISSUE_CUSTOM_FIELDS_BYTES,
    PUBLIC_DISPLAY_CF_DICT_KEYS,
    PUBLIC_USER_CF_DICT_KEYS,
    PublicCustomFieldPrimitive,
    PublicCustomFieldValueType,
    PublicShareAdminListResponse,
    PublicShareAdminResponse,
    PublicShareAgingWipIssue,
    PublicShareAgingWipMetrics,
    PublicShareAnalyticsResponse,
    PublicShareAssignee,
    PublicShareComment,
    PublicShareCommentListResponse,
    PublicShareCreateRequest,
    PublicShareCustomFieldValue,
    PublicShareCycle,
    PublicShareCycleLeadMetrics,
    PublicShareCycleLeadPoint,
    PublicShareCycleListResponse,
    PublicShareDoc,
    PublicShareDocListResponse,
    PublicShareHistoryItem,
    PublicShareHistoryListResponse,
    PublicShareIssueListResponse,
    PublicShareIssueSummary,
    PublicShareLabel,
    PublicShareManifestResponse,
    PublicShareMetadataPolicy,
    PublicShareModule,
    PublicShareModuleListResponse,
    PublicSharePage,
    PublicSharePriority,
    PublicShareProjectMeta,
    PublicShareReactionCount,
    PublicShareRevokeAllResponse,
    PublicShareSavedView,
    PublicShareSavedViewColumn,
    PublicShareSavedViewDisplayProps,
    PublicShareSavedViewFilters,
    PublicShareSavedViewListResponse,
    PublicShareStateGroup,
    PublicShareSticky,
    PublicShareStickyListResponse,
    PublicShareUpdateRequest,
    PublicShareViewKey,
    PublicShareWorkflowState,
    estimate_public_cf_utf8_bytes,
)
from kanban.attachments.reference_guard import extract_attachment_ids
from kanban.auth.mfa.policy import AAL2_LEVEL, require_aal2_freshness
from kanban.security.envelope import KekProvider, SealedSecret, open_bound, seal_bound
from kanban.security.permissions import Capability, require_capability
from kanban.security.scrubber import scrub_text
from kanban.services.activity import ActivityEventType, record_activity
from kanban.services.entity_icons import coerce_icon_type
from kanban.services.features import get_project_effective_features
from kanban.services.flow_metrics import compute_project_flow_metrics
from kanban.services.projects import get_project_or_404
from kanban.services.query_filter import escape_ilike_literal, reject_lone_surrogates

if TYPE_CHECKING:
    from collections.abc import AsyncIterator, Mapping

    from sqlalchemy.ext.asyncio import AsyncSession

    from database.session import RLSSessionFactory
    from kanban.api.deps import PrincipalContext
    from kanban.api.v1.schemas.features import ProjectEffectiveFeatures

PUBLIC_SHARE_TOKEN_PREFIX: Final[str] = "shr_"  # noqa: S105
_MIN_TOKEN_LENGTH: Final[int] = 36
_MAX_TOKEN_LENGTH: Final[int] = 128
_TOKEN_RE: Final[re.Pattern[str]] = re.compile(r"^shr_[A-Za-z0-9_-]{32,124}$")

REDACTED_ACTOR_NAME: Final[str] = "Team Member"

PUBLIC_SHARE_HEADERS: Final[dict[str, str]] = {
    "Referrer-Policy": "no-referrer",
    "Cache-Control": "no-store, max-age=0",
    "X-Robots-Tag": "noindex, nofollow, noarchive",
}

ADMIN_PUBLIC_SHARE_HEADERS: Final[dict[str, str]] = {
    "Cache-Control": "no-store, max-age=0",
    "Pragma": "no-cache",
}

# Bounded pagination, analytics, and short-lived server cache limits (SEC-PUBSHR-001)
PUBLIC_SHARE_LIST_DEFAULT_LIMIT: Final[int] = 200
PUBLIC_SHARE_LIST_MAX_LIMIT: Final[int] = 500
PUBLIC_SHARE_PER_LANE_MAX_LIMIT: Final[int] = 100
PUBLIC_SHARE_MAX_STATE_IDS_FILTER: Final[int] = 25
PUBLIC_SHARE_SEARCH_MAX_LEN: Final[int] = 128
PUBLIC_SHARE_DOCS_DEFAULT_LIMIT: Final[int] = 50
PUBLIC_SHARE_DOCS_MAX_LIMIT: Final[int] = 100
PUBLIC_SHARE_DOC_PAGES_MAX_PER_REQUEST: Final[int] = 500
PUBLIC_SHARE_LIST_MAX_OFFSET: Final[int] = 50_000

_ACTIONABLE_STATE_GROUPS: Final[frozenset[str]] = frozenset({"backlog", "unstarted", "started"})
_TERMINAL_STATE_GROUPS: Final[frozenset[str]] = frozenset({"completed", "cancelled"})
_ALLOWED_STATE_GROUP_TOKENS: Final[frozenset[str]] = frozenset(
    {"actionable", "backlog", "unstarted", "started", "completed", "cancelled"}
)
_ALLOWED_SORT_KEYS: Final[frozenset[str]] = frozenset(
    {"board_rank", "updated_desc", "sequence_desc", "priority"}
)

PUBLIC_SHARE_ANALYTICS_MIN_TRIALS: Final[int] = 10
PUBLIC_SHARE_ANALYTICS_MAX_TRIALS: Final[int] = 5000
PUBLIC_SHARE_ANALYTICS_DEFAULT_TRIALS: Final[int] = 2000
PUBLIC_SHARE_ANALYTICS_CACHE_TTL_SECONDS: Final[float] = 30.0
PUBLIC_SHARE_ANALYTICS_CACHE_MAX_ENTRIES: Final[int] = 256
PUBLIC_SHARE_ANALYTICS_CACHE_MAX_ENTRIES_PER_WORKSPACE: Final[int] = 64

_PUBLIC_ANALYTICS_CACHE: OrderedDict[
    tuple[Any, ...],
    tuple[float, PublicShareAnalyticsResponse],
] = OrderedDict()

# Positive event-type allowlist for public issue history
_BASE_PUBLIC_HISTORY_EVENTS: Final[frozenset[str]] = frozenset(
    {
        "ISSUE_CREATED",
        "ISSUE_STATE_CHANGED",
        "STATE_CHANGED",
        "PRIORITY_CHANGED",
        "LABEL_ADDED",
        "LABEL_REMOVED",
        "ISSUE_LABELS_CHANGED",
        "ISSUE_CYCLE_CHANGED",
        "ISSUE_FIELD_CHANGED",
    }
)
_ASSIGNEE_PUBLIC_HISTORY_EVENTS: Final[frozenset[str]] = frozenset(
    {
        "ASSIGNEE_ADDED",
        "ASSIGNEE_REMOVED",
    }
)
_ALLOWED_FIELD_CHANGE_KEYS: Final[frozenset[str]] = frozenset(
    {"priority_id", "priority", "state_id", "state"}
)

# Inline attachment stripping regexes when show_attachments=False
_ATTACHMENT_URL_ATTRS: Final[frozenset[str]] = frozenset(
    {"src", "href", "poster", "data", "data-src", "xlink:href", "background", "formaction"}
)
_MEDIA_ATTACHMENT_TAGS: Final[frozenset[str]] = frozenset(
    {
        "img",
        "source",
        "video",
        "audio",
        "iframe",
        "embed",
        "track",
        "object",
        "area",
        "link",
        "image",
        "use",
        "feimage",
    }
)
_MD_LINK_LOOKBACK_LIMIT: Final[int] = 2048
_MD_LINK_TARGET_LIMIT: Final[int] = 4096
_MAX_PERCENT_DECODE_PASSES: Final[int] = 3
_MAX_HTML_UNESCAPE_PASSES: Final[int] = 3

_RE_MD_ATTACHMENT_IMAGE: Final[re.Pattern[str]] = re.compile(
    r"!\[[^\]]*\]\(\s*(?:attachment://(?:att_)?[0-9a-fA-F-]{8,64}|/api/v1/attachments/(?:att_)?[0-9a-fA-F-]{8,64}[^)]*)\s*\)",
    re.IGNORECASE,
)
_RE_MD_ATTACHMENT_LINK: Final[re.Pattern[str]] = re.compile(
    r"\[([^\]]*)\]\(\s*(?:attachment://(?:att_)?[0-9a-fA-F-]{8,64}|/api/v1/attachments/(?:att_)?[0-9a-fA-F-]{8,64}[^)]*)\s*\)",
    re.IGNORECASE,
)
_RE_HTML_ATTACHMENT_TAG: Final[re.Pattern[str]] = re.compile(
    r"<(?:img|source|video|audio|iframe|embed|track|object|area|link|image)\b[^>]*\b(?:src|href|poster|data)=[\"']?(?:attachment://(?:att_)?[0-9a-fA-F-]{8,64}|/api/v1/attachments/(?:att_)?[0-9a-fA-F-]{8,64}[^\"'\s>]*)[\"']?[^>]*>",
    re.IGNORECASE,
)
_RE_BARE_ATTACHMENT_URI: Final[re.Pattern[str]] = re.compile(
    r"(?:attachment://(?:att_)?[0-9a-fA-F-]{8,64}|/api/v1/attachments/(?:att_)?[0-9a-fA-F-]{8,64}(?:/content)?)",
    re.IGNORECASE,
)

_RE_ASCII_CTRL: Final[re.Pattern[str]] = re.compile(r"[\x00-\x1f\x7f]")
_RE_MULTI_SLASH: Final[re.Pattern[str]] = re.compile(r"/+")
_RE_MD_LINK_TITLE_SPLIT: Final[re.Pattern[str]] = re.compile(r"""\s+(?=["'(])""")
_RE_NORMALIZED_ATTACHMENT_URI: Final[re.Pattern[str]] = re.compile(
    r"^(?:"
    r"attachment://(?:att_)?[0-9a-z_-]{3,128}(?:[/?#].*)?"
    r"|"
    r"/api/v1/(?:public/shares/[^/?#\s]+/)?attachments/(?:att_)?[0-9a-z_.-]{3,128}(?:[/?#].*)?"
    r")$",
    re.IGNORECASE,
)
_RE_HTML_TAG_TOKEN: Final[re.Pattern[str]] = re.compile(
    r"<(/?)([a-zA-Z][a-zA-Z0-9:-]{0,63})\b([^<>]{0,4096})>",
    re.IGNORECASE,
)
_RE_HTML_ATTR: Final[re.Pattern[str]] = re.compile(
    r"""([a-zA-Z_:][a-zA-Z0-9_.:-]*)\s*=\s*(?:"([^"]*)"|'([^']*)'|([^\s"'=<>`]+))""",
)
_RE_CSS_COMMENT: Final[re.Pattern[str]] = re.compile(r"/\*[^*]*\*+(?:[^/*][^*]*\*+)*/")
_RE_CSS_HEX_ESCAPE: Final[re.Pattern[str]] = re.compile(r"\\([0-9a-fA-F]{1,6})[ \t\r\n\f]?")
_RE_CSS_CHAR_ESCAPE: Final[re.Pattern[str]] = re.compile(r"\\([^\r\n\f0-9a-fA-F])")
_RE_CSS_URL: Final[re.Pattern[str]] = re.compile(
    r"""url\(\s*(?:"([^"]*)"|'([^']*)'|([^\s"')]+))\s*\)""",
    re.IGNORECASE,
)
_RE_CSS_QUOTED_STR: Final[re.Pattern[str]] = re.compile(r""""([^"]*)"|'([^']*)'""")
_RE_MD_REF_DEF: Final[re.Pattern[str]] = re.compile(r"^[ ]{0,3}\[([^\]]+)\]:[ \t]*(.*?)[ \t]*$")
_RE_MD_AUTOLINK: Final[re.Pattern[str]] = re.compile(r"<([^<>\s]{1,2048})>")
_RE_MD_REF_IMAGE_EXPLICIT: Final[re.Pattern[str]] = re.compile(r"!\[[^\]]*\]\[([^\]]*)\]")
_RE_MD_REF_LINK_EXPLICIT: Final[re.Pattern[str]] = re.compile(r"\[([^\]]+)\]\[([^\]]*)\]")
_RE_MD_REF_IMAGE_SHORTCUT: Final[re.Pattern[str]] = re.compile(r"!\[([^\]]+)\](?![(\[:])")
_RE_MD_REF_LINK_SHORTCUT: Final[re.Pattern[str]] = re.compile(r"\[([^\]]+)\](?![(\[:])")
_HTML_ENTITY_PATTERN: Final[str] = (
    r"&(?:#0*[0-9]{1,7}|#x0*[0-9a-fA-F]{1,6}|[a-zA-Z][a-zA-Z0-9]{1,15});?"
)
_RE_BARE_CANDIDATE_URI: Final[re.Pattern[str]] = re.compile(
    r"(?:"
    r"(?<![A-Za-z0-9_%&])(?:[a-zA-Z0-9%]|" + _HTML_ENTITY_PATTERN + r"){1,64}"
    r"(?::|%3a|&(?:#0*58|#x0*3a|colon);?)"
    r"(?://|%2f%2f|(?:&(?:#0*47|#x0*2f|sol);?){2})"
    r"[^\s<>\"')\]`]+"
    r"|"
    r"(?<![A-Za-z0-9_./:])//[^\s<>\"')\]`]+"
    r"|"
    r"(?<![A-Za-z0-9_./])(?:/|%2f|&(?:#0*47|#x0*2f|sol);?)"
    r"(?:[A-Za-z0-9_.%?=/#+-]|" + _HTML_ENTITY_PATTERN + r"|&){8,2048}"
    r")",
    re.IGNORECASE,
)


def public_not_found() -> NoReturn:
    """Raise anti-enumeration 404 carrying mandatory public share response headers."""
    raise ProblemException(
        code="NOT_FOUND",
        status=404,
        title="Not Found",
        detail=None,
        headers=dict(PUBLIC_SHARE_HEADERS),
    )


def invalidate_public_analytics_cache(
    *,
    workspace_id: uuid.UUID | None = None,
    project_id: uuid.UUID | None = None,
    share_id: uuid.UUID | None = None,
) -> int:
    """Remove cached public analytics entries matching the supplied tenant/share scope."""
    if workspace_id is None and project_id is None and share_id is None:
        count = len(_PUBLIC_ANALYTICS_CACHE)
        _PUBLIC_ANALYTICS_CACHE.clear()
        return count
    to_drop: list[tuple[Any, ...]] = []
    for key in _PUBLIC_ANALYTICS_CACHE:
        if len(key) < 3:  # noqa: PLR2004
            continue
        if workspace_id is not None and key[0] != workspace_id:
            continue
        if project_id is not None and key[1] != project_id:
            continue
        if share_id is not None and key[2] != share_id:
            continue
        to_drop.append(key)
    for key in to_drop:
        _PUBLIC_ANALYTICS_CACHE.pop(key, None)
    return len(to_drop)


def clear_public_analytics_cache() -> None:
    """Clear the short-lived server-side public analytics response cache."""
    invalidate_public_analytics_cache()


def _validate_list_pagination(
    limit: int,
    offset: int,
    *,
    max_limit: int = PUBLIC_SHARE_LIST_MAX_LIMIT,
) -> tuple[int, int]:
    """Validate bounded list pagination arguments fail-closed (SEC-PUBSHR-001)."""
    limit_obj: object = limit
    if (
        isinstance(limit_obj, bool)
        or not isinstance(limit_obj, int)
        or not (1 <= limit_obj <= max_limit)
    ):
        raise ProblemException(
            code="INVALID_PARAMETER",
            status=422,
            title="Invalid Parameter",
            detail=f"limit must be between 1 and {max_limit}",
            headers=dict(PUBLIC_SHARE_HEADERS),
        )
    offset_obj: object = offset
    if (
        isinstance(offset_obj, bool)
        or not isinstance(offset_obj, int)
        or not (0 <= offset_obj <= PUBLIC_SHARE_LIST_MAX_OFFSET)
    ):
        raise ProblemException(
            code="INVALID_PARAMETER",
            status=422,
            title="Invalid Parameter",
            detail=f"offset must be between 0 and {PUBLIC_SHARE_LIST_MAX_OFFSET}",
            headers=dict(PUBLIC_SHARE_HEADERS),
        )
    return limit_obj, offset_obj


def build_public_share_aad(
    share_id: uuid.UUID,
    workspace_id: uuid.UUID,
    project_id: uuid.UUID,
) -> bytes:
    """Build canonical CRYP-04 AES-256-GCM AAD for a project_public_shares sealed token."""
    # CASCADING CONTRACT [CRYP-04]: Frozen AES-GCM AAD for project_public_shares.token_sealed.
    return f"kanban/public-share/v1|{share_id}|{workspace_id}|{project_id}".encode()


def generate_public_share_token() -> tuple[str, bytes]:
    """Generate a high-entropy public share token (`shr_` + 43 chars) and its SHA-256 digest."""
    token = f"{PUBLIC_SHARE_TOKEN_PREFIX}{secrets.token_urlsafe(32)}"
    digest = hashlib.sha256(token.encode("utf-8")).digest()
    return token, digest


def seal_public_share_token(
    *,
    share_id: uuid.UUID,
    workspace_id: uuid.UUID,
    project_id: uuid.UUID,
    token: str,
    kek: KekProvider,
) -> SealedSecret:
    """Envelope-encrypt a public share token bound to its share/workspace/project AAD."""
    aad = build_public_share_aad(share_id, workspace_id, project_id)
    return seal_bound(token.encode("utf-8"), aad, kek)


def unseal_public_share_token(row: ProjectPublicShare, kek: KekProvider) -> str:
    """Unseal an active public share token and zeroize intermediate mutable bytes."""
    aad = build_public_share_aad(row.id, row.workspace_id, row.project_id)
    sealed = SealedSecret(
        encrypted_secret_blob=bytes(row.token_sealed),
        wrapped_dek=bytes(row.wrapped_dek),
        dek_kid=row.dek_kid,
    )
    buf = open_bound(sealed, aad, kek)
    try:
        return bytes(buf).decode("utf-8")
    finally:
        for i in range(len(buf)):
            buf[i] = 0


def parse_metadata_policy(raw: Mapping[str, Any] | None) -> PublicShareMetadataPolicy:
    """Parse persisted JSONB metadata policy into validated PublicShareMetadataPolicy."""
    data = dict(raw) if isinstance(raw, dict) else {}
    return PublicShareMetadataPolicy(
        show_descriptions=bool(data.get("show_descriptions", True)),
        show_fields=bool(data.get("show_fields", True)),
        show_assignees=bool(data.get("show_assignees", False)),
        show_comments=bool(data.get("show_comments", False)),
        show_reactions=bool(data.get("show_reactions", False)),
        show_history=bool(data.get("show_history", False)),
        show_attachments=bool(data.get("show_attachments", False)),
    )


def _decode_bounded_html_and_percent(raw_uri: str) -> str:
    """Apply interleaved bounded HTML-entity and percent decoding, removing control chars."""
    candidate = raw_uri
    for _ in range(max(_MAX_HTML_UNESCAPE_PASSES, _MAX_PERCENT_DECODE_PASSES)):
        nxt = _RE_ASCII_CTRL.sub("", unquote(html.unescape(candidate)))
        if nxt == candidate:
            break
        candidate = nxt
    return _RE_ASCII_CTRL.sub("", candidate).strip()


def _normalize_path_for_attachment_check(path: str, suffix: str) -> bool:
    """Collapse slashes, resolve dot-segments via posixpath.normpath, and match URI-02."""
    collapsed = _RE_MULTI_SLASH.sub("/", path.replace("\\", "/"))
    normalized_path = posixpath.normpath(collapsed)
    return bool(_RE_NORMALIZED_ATTACHMENT_URI.match(normalized_path + suffix))


def _is_attachment_uri(raw_uri: str) -> bool:
    """Return True if raw_uri resolves to an attachment:// or /api/v1/attachments/ URI."""
    candidate = _decode_bounded_html_and_percent(raw_uri)
    if not candidate:
        return False

    lower = candidate.lower()
    if lower.startswith("attachment://"):
        split_indices = [idx for idx in (candidate.find("?"), candidate.find("#")) if idx != -1]
        cut_idx = min(split_indices) if split_indices else len(candidate)
        base, suffix = candidate[:cut_idx], candidate[cut_idx:]
        return bool(_RE_NORMALIZED_ATTACHMENT_URI.match(base + suffix))

    # Absolute http(s) URLs and protocol-relative URLs (//host/path)
    if lower.startswith(("http://", "https://")) or (
        candidate.startswith("//") and not candidate.startswith("///")
    ):
        parsed = urlsplit(candidate)
        if parsed.path:
            suffix = ""
            if parsed.query:
                suffix += f"?{parsed.query}"
            if parsed.fragment:
                suffix += f"#{parsed.fragment}"
            path = _decode_bounded_html_and_percent(parsed.path)
            if path.startswith("/") and _normalize_path_for_attachment_check(path, suffix):
                return True
        return False

    split_indices = [idx for idx in (candidate.find("?"), candidate.find("#")) if idx != -1]
    cut_idx = min(split_indices) if split_indices else len(candidate)
    base, suffix = candidate[:cut_idx], candidate[cut_idx:]

    if base.startswith("/") and (not base.startswith("//") or base.startswith("///")):
        return _normalize_path_for_attachment_check(base, suffix)

    return False


def _extract_markdown_link_url(raw_target: str) -> str:
    """Extract the URL destination from a Markdown link or image target."""
    stripped = raw_target.strip()
    if not stripped:
        return ""
    if stripped.startswith("<"):
        gt_idx = stripped.find(">")
        if gt_idx != -1:
            return stripped[1:gt_idx].strip()
    without_title = _RE_MD_LINK_TITLE_SPLIT.split(stripped, maxsplit=1)[0]
    if " " not in without_title:
        return without_title
    return without_title.split(maxsplit=1)[0]


def _find_angle_target_close(text: str, start: int, limit: int) -> int | None:
    """Return closing ')' index when a Markdown link target starts with '<...>', else None."""
    first_non_ws = start
    while first_non_ws < limit and text[first_non_ws] in " \t":
        first_non_ws += 1
    if first_non_ws >= limit or text[first_non_ws] != "<":
        return None
    gt_idx = text.find(">", first_non_ws + 1, limit)
    if gt_idx == -1:
        return -1
    close_after_gt = text.find(")", gt_idx + 1, limit)
    if close_after_gt != -1 and text.find("\n\n", start, close_after_gt) == -1:
        return close_after_gt
    return -1


def _find_closing_paren(text: str, start: int) -> int:
    """Find matching closing ')' for a Markdown link target, or -1 if unmatched."""
    limit = min(len(text), start + _MD_LINK_TARGET_LIMIT)
    angle_close = _find_angle_target_close(text, start, limit)
    if angle_close is not None:
        return angle_close
    first_close = text.find(")", start, limit)
    if first_close == -1 or text.find("\n\n", start, first_close) != -1:
        return -1
    if text.find("(", start, first_close) == -1:
        return first_close
    if text.find(")", first_close + 1, limit) == -1:
        return -1
    depth = 1
    idx = start
    result = -1
    while idx < limit:
        ch = text[idx]
        if ch == "(":
            depth += 1
        elif ch == ")":
            depth -= 1
            if depth == 0:
                result = idx
                break
        elif ch == "\n" and idx + 1 < limit and text[idx + 1] == "\n":
            break
        idx += 1
    return result


def _is_unescaped_char(buf: str, idx: int) -> bool:
    """Return True if buf[idx] is not preceded by an odd number of backslashes."""
    backslashes = 0
    pos = idx - 1
    while pos >= 0 and buf[pos] == "\\":
        backslashes += 1
        pos -= 1
    return (backslashes % 2) == 0


def _find_opening_bracket(tail: str) -> int:
    """Find matching unescaped '[' in tail for a ']' at the end of tail, or -1."""
    stop = max(0, len(tail) - _MD_LINK_LOOKBACK_LIMIT)
    last_open = tail.rfind("[", stop)
    if last_open == -1:
        return -1
    if (
        tail.find("]", last_open + 1) == -1
        and tail.find("\n\n", last_open + 1) == -1
        and _is_unescaped_char(tail, last_open)
    ):
        return last_open
    depth = 1
    idx = len(tail) - 1
    while idx >= stop:
        ch = tail[idx]
        if ch == "]" and _is_unescaped_char(tail, idx):
            depth += 1
        elif ch == "[" and _is_unescaped_char(tail, idx):
            depth -= 1
            if depth == 0:
                return idx
        elif ch == "\n" and idx > stop and tail[idx - 1] == "\n":
            return -1
        idx -= 1
    return -1


def _strip_markdown_attachment_links(text: str) -> str:
    """Strip Markdown image/link constructs targeting attachment URIs in linear time."""
    if "](" not in text:
        return text
    last_close_paren = text.rfind(")")
    if last_close_paren == -1:
        return text
    flushed: list[str] = []
    tail = ""
    cursor = 0
    while cursor < len(text):
        mid = text.find("](", cursor)
        if mid == -1 or mid + 2 > last_close_paren:
            tail += text[cursor:]
            break
        tail += text[cursor:mid]
        if len(tail) > _MD_LINK_TARGET_LIMIT * 2:
            flushed.append(tail[:-_MD_LINK_TARGET_LIMIT])
            tail = tail[-_MD_LINK_TARGET_LIMIT:]

        end = _find_closing_paren(text, mid + 2)
        if end == -1 or not _is_attachment_uri(_extract_markdown_link_url(text[mid + 2 : end])):
            tail += "]("
            cursor = mid + 2
            continue

        open_idx = _find_opening_bracket(tail)
        if open_idx == -1:
            tail += "]("
            cursor = mid + 2
            continue

        is_image = (
            open_idx > 0 and tail[open_idx - 1] == "!" and _is_unescaped_char(tail, open_idx - 1)
        )
        tail = tail[: open_idx - 1] if is_image else tail[:open_idx] + tail[open_idx + 1 :]
        cursor = end + 1

    return "".join(flushed) + tail


def _normalize_md_ref_label(label: str) -> str:
    """Normalize a Markdown link reference label per CommonMark folding rules."""
    return " ".join(label.strip().lower().split())


def _replace_stripped_md_refs(text: str, stripped_labels: set[str]) -> str:
    """Drop image refs and unwrap link refs targeting stripped attachment labels."""

    def _replace_ref_image(m: re.Match[str]) -> str:
        raw_lbl = m.group(1)
        label = raw_lbl or m.group(0)[2:-3]
        return "" if _normalize_md_ref_label(label) in stripped_labels else m.group(0)

    def _replace_ref_link(m: re.Match[str]) -> str:
        link_text, raw_lbl = m.group(1), m.group(2)
        lookup = raw_lbl or link_text
        return link_text if _normalize_md_ref_label(lookup) in stripped_labels else m.group(0)

    def _replace_shortcut_image(m: re.Match[str]) -> str:
        return "" if _normalize_md_ref_label(m.group(1)) in stripped_labels else m.group(0)

    def _replace_shortcut_link(m: re.Match[str]) -> str:
        return m.group(1) if _normalize_md_ref_label(m.group(1)) in stripped_labels else m.group(0)

    cleaned = _RE_MD_REF_IMAGE_EXPLICIT.sub(_replace_ref_image, text)
    cleaned = _RE_MD_REF_LINK_EXPLICIT.sub(_replace_ref_link, cleaned)
    cleaned = _RE_MD_REF_IMAGE_SHORTCUT.sub(_replace_shortcut_image, cleaned)
    return _RE_MD_REF_LINK_SHORTCUT.sub(_replace_shortcut_link, cleaned)


def _strip_markdown_reference_links(text: str) -> str:
    """Strip Markdown reference link definitions targeting attachments and unwrap usages."""
    if "]:" not in text:
        return text
    lines = text.splitlines(keepends=True)
    kept_lines: list[str] = []
    stripped_labels: set[str] = set()
    idx = 0
    while idx < len(lines):
        line = lines[idx]
        match = _RE_MD_REF_DEF.match(line.rstrip("\r\n"))
        if match is not None:
            rhs = match.group(2)
            consumed_next = False
            if not rhs and idx + 1 < len(lines) and lines[idx + 1].strip():
                rhs = lines[idx + 1].strip()
                consumed_next = True
            target_url = _extract_markdown_link_url(rhs)
            if target_url and _is_attachment_uri(target_url):
                stripped_labels.add(_normalize_md_ref_label(match.group(1)))
                idx += 2 if consumed_next else 1
                continue
        kept_lines.append(line)
        idx += 1

    if not stripped_labels:
        return text
    return _replace_stripped_md_refs("".join(kept_lines), stripped_labels)


def _strip_markdown_autolinks(text: str) -> str:
    """Strip Markdown autolinks like <attachment://...> or <https://host/api/v1/attachments/...>."""
    if "<" not in text:
        return text

    def _replace_autolink(match: re.Match[str]) -> str:
        if _is_attachment_uri(match.group(1)):
            return ""
        return match.group(0)

    return _RE_MD_AUTOLINK.sub(_replace_autolink, text)


def _unescape_css_escapes(value: str) -> str:
    r"""Strip CSS comments and decode hex/non-hex backslash escapes such as \2f and \/."""
    if "\\" not in value and "/*" not in value:
        return value
    cleaned = _RE_CSS_COMMENT.sub("", value)

    def _repl(match: re.Match[str]) -> str:
        codepoint = int(match.group(1), 16)
        if 0 < codepoint <= 0x10FFFF and not (0xD800 <= codepoint <= 0xDFFF):  # noqa: PLR2004
            return chr(codepoint)
        return ""

    cleaned = _RE_CSS_HEX_ESCAPE.sub(_repl, cleaned)
    return _RE_CSS_CHAR_ESCAPE.sub(r"\1", cleaned)


def _style_attr_has_attachment_uri(style_val: str) -> bool:
    """Return True if a CSS style attribute contains url()/image-set() referencing an attachment."""
    decoded = _unescape_css_escapes(_decode_bounded_html_and_percent(style_val))
    decoded_lower = decoded.lower()
    if "url(" not in decoded_lower and "image-set(" not in decoded_lower:
        return False
    if "url(" in decoded_lower:
        for match in _RE_CSS_URL.finditer(decoded):
            url_val = (
                match.group(1)
                if match.group(1) is not None
                else (match.group(2) if match.group(2) is not None else (match.group(3) or ""))
            )
            if _is_attachment_uri(url_val):
                return True
    if "image-set(" in decoded_lower:
        for match in _RE_CSS_QUOTED_STR.finditer(decoded):
            quoted_val = match.group(1) if match.group(1) is not None else (match.group(2) or "")
            if _is_attachment_uri(quoted_val):
                return True
    return False


def _attr_value_has_attachment_uri(attr_name: str, attr_val: str) -> bool:
    """Return True if a single HTML attribute value references a URI-02 attachment."""
    if attr_name in _ATTACHMENT_URL_ATTRS:
        return _is_attachment_uri(attr_val)
    if attr_name in {"srcset", "imagesrcset", "data-srcset"}:
        # Bounded HTML-entity unescape (no percent-decoding before comma split so %2C stays intact).
        decoded_srcset = attr_val
        for _ in range(_MAX_HTML_UNESCAPE_PASSES):
            nxt = html.unescape(decoded_srcset)
            if nxt == decoded_srcset:
                break
            decoded_srcset = nxt
        for entry in decoded_srcset.split(","):
            parts = entry.strip().split()
            if parts and _is_attachment_uri(parts[0]):
                return True
        return False
    if attr_name == "style":
        return _style_attr_has_attachment_uri(attr_val)
    return False


def _html_tag_has_attachment_uri(attrs_text: str) -> bool:
    """Return True if an HTML tag's URL/srcset/style attributes reference an attachment."""
    for match in _RE_HTML_ATTR.finditer(attrs_text):
        attr_name = match.group(1).lower()
        attr_val = (
            match.group(2)
            if match.group(2) is not None
            else (match.group(3) if match.group(3) is not None else (match.group(4) or ""))
        )
        if _attr_value_has_attachment_uri(attr_name, attr_val):
            return True
    return False


def _strip_attachment_attrs_from_tag(tag_name: str, attrs_text: str) -> str:
    """Remove only offending URL/srcset/style attributes from a non-media HTML tag."""
    pieces: list[str] = []
    pos = 0
    for match in _RE_HTML_ATTR.finditer(attrs_text):
        attr_name = match.group(1).lower()
        attr_val = (
            match.group(2)
            if match.group(2) is not None
            else (match.group(3) if match.group(3) is not None else (match.group(4) or ""))
        )
        if _attr_value_has_attachment_uri(attr_name, attr_val):
            pieces.append(attrs_text[pos : match.start()])
            pos = match.end()
    pieces.append(attrs_text[pos:])
    cleaned_attrs = "".join(pieces).strip()
    if cleaned_attrs:
        return f"<{tag_name} {cleaned_attrs}>"
    return f"<{tag_name}>"


def _strip_html_attachment_tags(text: str) -> str:
    """Strip HTML media/embed tags, unwrap anchors, and prune offending attrs on other tags."""
    if "<" not in text:
        return text
    parts: list[str] = []
    last_idx = 0
    a_stack: list[bool] = []
    for match in _RE_HTML_TAG_TOKEN.finditer(text):
        start, end = match.span()
        is_closing = bool(match.group(1))
        tag_name = match.group(2).lower()
        attrs_text = match.group(3)
        if tag_name == "a":
            if is_closing:
                if a_stack and a_stack.pop():
                    parts.append(text[last_idx:start])
                    last_idx = end
                continue
            has_att = _html_tag_has_attachment_uri(attrs_text)
            if has_att:
                parts.append(text[last_idx:start])
                last_idx = end
            if not attrs_text.rstrip().endswith("/"):
                a_stack.append(has_att)
            continue
        if not is_closing and _html_tag_has_attachment_uri(attrs_text):
            parts.append(text[last_idx:start])
            if tag_name not in _MEDIA_ATTACHMENT_TAGS:
                parts.append(_strip_attachment_attrs_from_tag(match.group(2), attrs_text))
            last_idx = end
    return text if last_idx == 0 else "".join(parts) + text[last_idx:]


def _strip_bare_attachment_uris(text: str) -> str:
    """Strip bare attachment://, absolute http(s), protocol-relative, and encoded URIs."""

    def _replace_bare(match: re.Match[str]) -> str:
        token = match.group(0)
        uri_part = token.rstrip(".,;:!?")
        trailing = token[len(uri_part) :]
        if _is_attachment_uri(uri_part):
            return trailing
        return token

    return _RE_BARE_CANDIDATE_URI.sub(_replace_bare, text)


def strip_inline_attachments(markdown: str) -> str:
    """Strip all URI-02 attachment references across Markdown and HTML when disabled."""
    if not markdown:
        return markdown
    cleaned = _strip_markdown_reference_links(markdown)
    cleaned = _strip_markdown_attachment_links(cleaned)
    cleaned = _strip_markdown_autolinks(cleaned)
    cleaned = _strip_html_attachment_tags(cleaned)
    return _strip_bare_attachment_uris(cleaned)


def _format_public_markdown(markdown: str, policy: PublicShareMetadataPolicy) -> str:
    """Format markdown according to show_attachments policy."""
    if not policy.show_attachments:
        return strip_inline_attachments(markdown)
    return markdown


_USER_CUSTOM_FIELD_FORMATS: Final[frozenset[str]] = frozenset(
    {
        "user",
        "users",
        "member",
        "members",
        "person",
        "persons",
        "principal",
        "principals",
        "assignee",
        "assignees",
    }
)
_PRINCIPAL_DICT_MARKERS: Final[frozenset[str]] = frozenset(
    {
        "email",
        "user_email",
        "mail",
        "principal_id",
        "user_id",
        "assignee_id",
        "member_id",
        "assignee",
        "member",
        "person",
        "principal",
        "oauth_subject",
        "sub",
        "password_hash",
        "hashed_password",
        "ldap_dn",
        "totp_secret",
        "recovery_codes",
        "display_name",
        "avatar_url",
        "username",
        "handle",
    }
)
_PRINCIPAL_KIND_VALUES: Final[frozenset[str]] = frozenset(
    {"member", "external", "user", "principal", "assignee"}
)
_PUBLIC_USER_DICT_KEYS: Final[frozenset[str]] = PUBLIC_USER_CF_DICT_KEYS
_PUBLIC_DISPLAY_DICT_KEYS: Final[frozenset[str]] = PUBLIC_DISPLAY_CF_DICT_KEYS
_RE_HTTP_ATTACHMENT_URL: Final[re.Pattern[str]] = re.compile(
    r"https?://[^\s<>\"')\]`]+", re.IGNORECASE
)
_RE_EMAIL_ADDR: Final[re.Pattern[str]] = re.compile(
    r"\b[A-Za-z0-9._%+-]+@[A-Za-z0-9.-]+\.[A-Za-z]{2,}\b"
)
_OMIT_CUSTOM_FIELD: Final[object] = object()


def _truncate_utf8_bytes(text: str, max_bytes: int) -> str:
    """Truncate text to at most max_bytes in UTF-8 without splitting multibyte codepoints."""
    encoded = text.encode("utf-8", errors="replace")
    if len(encoded) <= max_bytes:
        return text
    return encoded[:max_bytes].decode("utf-8", errors="ignore")


def _strip_http_attachment_urls(text: str) -> str:
    """Strip http(s) URLs whose path targets /api/v1/attachments/... when show_attachments=False."""
    if "http" not in text.lower():
        return text

    def _replace_url(match: re.Match[str]) -> str:
        token = match.group(0)
        uri_part = token.rstrip(".,;:!?")
        trailing = token[len(uri_part) :]
        parsed = urlsplit(uri_part)
        candidate_path = parsed.path
        if parsed.query:
            candidate_path = f"{candidate_path}?{parsed.query}"
        if candidate_path.startswith("/") and _is_attachment_uri(candidate_path):
            return trailing
        return token

    return _RE_HTTP_ATTACHMENT_URL.sub(_replace_url, text)


def _scrub_public_cf_string(text: str, policy: PublicShareMetadataPolicy) -> str:
    """Scrub secrets, emails, and (when show_attachments=False) attachment URIs from strings."""
    cleaned = scrub_text(text) if text else text
    if cleaned:
        cleaned = _RE_EMAIL_ADDR.sub("[REDACTED:EMAIL]", cleaned)
    if not policy.show_attachments and cleaned:
        cleaned = strip_inline_attachments(cleaned)
        cleaned = _strip_http_attachment_urls(cleaned)
    if len(cleaned) > MAX_PUBLIC_CUSTOM_FIELD_STRING_LEN:
        cleaned = cleaned[:MAX_PUBLIC_CUSTOM_FIELD_STRING_LEN]
    return _truncate_utf8_bytes(cleaned, MAX_PUBLIC_CUSTOM_FIELD_STRING_BYTES)


def _is_principal_dict(raw: Mapping[object, object]) -> bool:
    """Return True if a mapping represents or embeds a user/principal/assignee record."""
    lowered_keys = {str(k).strip().lower() for k in raw}
    if lowered_keys & _PRINCIPAL_DICT_MARKERS:
        return True
    kind_val = raw.get("kind")
    return (
        isinstance(kind_val, str)
        and kind_val.strip().lower() in _PRINCIPAL_KIND_VALUES
        and ("name" in lowered_keys or "id" in lowered_keys)
    )


def _sanitize_cf_primitive(
    val: object,
    *,
    policy: PublicShareMetadataPolicy,
) -> PublicCustomFieldPrimitive:
    """Coerce and scrub a scalar custom field value into safe display form."""
    if val is None or isinstance(val, bool):
        return val
    if isinstance(val, int):
        return val
    if isinstance(val, float):
        return val if math.isfinite(val) else None
    if isinstance(val, str):
        return _scrub_public_cf_string(val, policy)
    return None


def _sanitize_cf_dict(
    raw: Mapping[object, object],
    *,
    policy: PublicShareMetadataPolicy,
    is_user_field: bool,
) -> dict[str, PublicCustomFieldPrimitive] | object:
    """Normalize and scrub a custom field mapping using strict positive key allowlists."""
    is_principal = is_user_field or _is_principal_dict(raw)
    if is_principal and not policy.show_assignees:
        return _OMIT_CUSTOM_FIELD

    allowed_keys = _PUBLIC_USER_DICT_KEYS if is_principal else _PUBLIC_DISPLAY_DICT_KEYS
    cleaned: dict[str, PublicCustomFieldPrimitive] = {}
    used_bytes = 2
    for k, v in raw.items():
        if len(cleaned) >= MAX_PUBLIC_CUSTOM_FIELD_DICT_KEYS:
            break
        if not isinstance(k, str):
            continue
        raw_key = k.strip()
        if not raw_key:
            continue
        scrubbed_key = _truncate_utf8_bytes(
            _scrub_public_cf_string(raw_key, policy),
            MAX_PUBLIC_CUSTOM_FIELD_DICT_KEY_LEN,
        )
        if not scrubbed_key or scrubbed_key.lower() not in allowed_keys:
            continue
        if isinstance(v, (dict, list)):
            continue
        safe_val = _sanitize_cf_primitive(v, policy=policy)
        entry_bytes = (
            len(scrubbed_key.encode("utf-8", errors="replace"))
            + 5
            + estimate_public_cf_utf8_bytes(safe_val)
        )
        if used_bytes + entry_bytes > MAX_PUBLIC_CUSTOM_FIELD_VALUE_BYTES:
            break
        cleaned[scrubbed_key] = safe_val
        used_bytes += entry_bytes

    if is_principal and not cleaned:
        return _OMIT_CUSTOM_FIELD
    return cleaned


def _sanitize_cf_list(
    raw_value: list[object],
    *,
    policy: PublicShareMetadataPolicy,
    is_user_field: bool,
) -> list[PublicCustomFieldPrimitive | dict[str, PublicCustomFieldPrimitive]] | object:
    """Normalize and byte-bound a custom field list value."""
    items: list[PublicCustomFieldPrimitive | dict[str, PublicCustomFieldPrimitive]] = []
    omitted_principal = False
    used_bytes = 2
    for item in raw_value:
        if len(items) >= MAX_PUBLIC_CUSTOM_FIELD_LIST_ITEMS:
            break
        safe_item: PublicCustomFieldPrimitive | dict[str, PublicCustomFieldPrimitive]
        if isinstance(item, dict):
            clean_dict = _sanitize_cf_dict(item, policy=policy, is_user_field=is_user_field)
            if clean_dict is _OMIT_CUSTOM_FIELD:
                omitted_principal = True
                continue
            safe_item = cast("dict[str, PublicCustomFieldPrimitive]", clean_dict)
        elif isinstance(item, list):
            continue
        else:
            safe_item = _sanitize_cf_primitive(item, policy=policy)
        item_bytes = estimate_public_cf_utf8_bytes(safe_item) + (1 if items else 0)
        if used_bytes + item_bytes > MAX_PUBLIC_CUSTOM_FIELD_VALUE_BYTES:
            break
        items.append(safe_item)
        used_bytes += item_bytes
    if omitted_principal and not items:
        return _OMIT_CUSTOM_FIELD
    return items


def _sanitize_public_custom_field_value(
    raw_value: object,
    *,
    output_format: str,
    policy: PublicShareMetadataPolicy,
) -> PublicCustomFieldValueType | object:
    """Scrub, filter, and normalize custom field values for unauthenticated public shares."""
    is_user_field = output_format.strip().lower() in _USER_CUSTOM_FIELD_FORMATS
    if is_user_field and not policy.show_assignees:
        return _OMIT_CUSTOM_FIELD
    if isinstance(raw_value, dict):
        return _sanitize_cf_dict(raw_value, policy=policy, is_user_field=is_user_field)
    if isinstance(raw_value, list):
        return _sanitize_cf_list(raw_value, policy=policy, is_user_field=is_user_field)
    return _sanitize_cf_primitive(raw_value, policy=policy)


def is_view_effectively_enabled(
    view_key: str,
    effective_features: ProjectEffectiveFeatures,
) -> bool:
    """Return True if a public share view key is permitted under effective project features."""
    if view_key == "list":
        return True
    return bool(getattr(effective_features, view_key, False))


async def _require_workspace_or_server_admin_in_session(session: AsyncSession) -> None:
    """Verify caller holds WORKSPACE_ADMIN or SERVER_ADMIN in the active RLS session."""
    is_ws_admin = bool(
        (
            await session.execute(
                text(
                    "SELECT app_principal_has_role(NULL, ARRAY['SERVER_ADMIN', 'WORKSPACE_ADMIN'])"
                )
            )
        ).scalar_one()
    )
    if not is_ws_admin:
        raise ProblemException(
            code="INSUFFICIENT_CAPABILITY",
            status=403,
            title="Insufficient Capability",
            detail="Operation requires WORKSPACE_ADMIN or SERVER_ADMIN role.",
        )


async def _ensure_project_share_principal(
    session: AsyncSession,
    workspace_id: uuid.UUID,
    project_id: uuid.UUID,
) -> uuid.UUID:
    """Lazily provision or reactivate the per-project read-only public-share SERVICE_PRINCIPAL."""
    sp_name = f"public-share:{project_id}"
    existing_sp = (
        await session.execute(
            select(Principal)
            .where(
                Principal.workspace_id == workspace_id,
                Principal.principal_type == "SERVICE_PRINCIPAL",
                Principal.display_name == sp_name,
            )
            .order_by(Principal.created_at.asc(), Principal.id.asc())
            .limit(1)
            .with_for_update()
        )
    ).scalar_one_or_none()

    if existing_sp is None:
        sp = Principal(
            workspace_id=workspace_id,
            principal_type="SERVICE_PRINCIPAL",
            status="ACTIVE",
            display_name=sp_name,
        )
        session.add(sp)
        await session.flush()
        sp_id = sp.id
    else:
        sp_id = existing_sp.id
        if existing_sp.status != "ACTIVE":
            existing_sp.status = "ACTIVE"
            await session.flush()

    existing_rb = (
        await session.execute(
            select(RoleBinding.id).where(
                RoleBinding.workspace_id == workspace_id,
                RoleBinding.principal_id == sp_id,
                RoleBinding.role == RbacRole.VIEWER,
                RoleBinding.scope_type == "project",
                RoleBinding.project_id == project_id,
            )
        )
    ).scalar_one_or_none()

    if existing_rb is None:
        rb = RoleBinding(
            workspace_id=workspace_id,
            principal_id=sp_id,
            role=RbacRole.VIEWER,
            scope_type="project",
            project_id=project_id,
        )
        session.add(rb)
        await session.flush()

    return sp_id


async def _sync_project_share_principal_liveness(
    session: AsyncSession,
    workspace_id: uuid.UUID,
    project_id: uuid.UUID,
) -> None:
    """Disable public-share:<project_id> and purge ERA when active project shares drop to 0."""
    sp_name = f"public-share:{project_id}"
    sp_rows = list(
        (
            await session.execute(
                select(Principal)
                .where(
                    Principal.workspace_id == workspace_id,
                    Principal.principal_type == "SERVICE_PRINCIPAL",
                    Principal.display_name == sp_name,
                )
                .with_for_update()
            )
        )
        .scalars()
        .all()
    )
    if not sp_rows:
        return

    active_count = int(
        (
            await session.execute(
                select(func.count(ProjectPublicShare.id)).where(
                    ProjectPublicShare.project_id == project_id,
                    ProjectPublicShare.revoked_at.is_(None),
                )
            )
        ).scalar_one()
    )
    target_status = "ACTIVE" if active_count > 0 else "DISABLED"
    changed = False
    for sp in sp_rows:
        if sp.status != target_status:
            sp.status = target_status
            changed = True
    if changed:
        await session.flush()
    if changed or target_status == "DISABLED":
        await session.execute(
            text("SELECT public.rebuild_effective_access_for_workspace(:ws_id)"),
            {"ws_id": workspace_id},
        )


async def _caller_has_verified_fresh_aal2(
    session: AsyncSession,
    caller: PrincipalContext,
) -> bool:
    """Return True ONLY when caller holds verified, fresh AAL2 (fail closed).

    Used to gate live bearer token unsealing on admin read endpoints so AAL1,
    stale AAL2, un-enrolled MFA, or non-admin-AAL2 credentials receive metadata
    only with ``share_url=None`` and ``share_path=None``.
    """
    if caller.mfa_pending or caller.aal_level < AAL2_LEVEL:
        return False

    is_verified_admin_key = False
    if caller.is_mcp_credential or caller.credential_boundary is not None:
        boundary = caller.credential_boundary
        if (
            boundary is None
            or boundary.surface != "admin"
            or not getattr(boundary, "has_aal2_provenance", False)
        ):
            return False
        is_verified_admin_key = True

    if not is_verified_admin_key:
        status_res = await session.execute(
            text("SELECT * FROM kb_auth.mfa_status(:p_id)"),
            {"p_id": caller.principal_id},
        )
        status_row = status_res.mappings().first()
        has_active_totp = bool(status_row["has_active_totp"]) if status_row else False
        unused_codes = int(status_row["unused_recovery_codes"]) if status_row else 0
        has_webauthn = (
            int(status_row["webauthn_credential_count"]) > 0
            if status_row and "webauthn_credential_count" in status_row
            else False
        )
        if not has_active_totp and unused_codes == 0 and not has_webauthn:
            return False

    try:
        await require_aal2_freshness(session, caller)
    except ProblemException:
        return False
    return True


def _serialize_admin_share(
    row: ProjectPublicShare,
    *,
    kek: KekProvider | None,
    base_url: str,
    known_token: str | None = None,
    unseal: bool = True,
) -> PublicShareAdminResponse:
    """Serialize a ProjectPublicShare row for admin endpoints (active AAL2 only)."""
    is_revoked = row.revoked_at is not None
    share_url: str | None = None
    share_path: str | None = None
    if not is_revoked and unseal:
        token = known_token
        if token is None and kek is not None:
            token = unseal_public_share_token(row, kek)
        if token is not None:
            share_path = f"/share/{token}"
            share_url = f"{base_url.rstrip('/')}{share_path}"

    return PublicShareAdminResponse(
        id=row.id,
        project_id=row.project_id,
        name=row.name,
        description=row.description,
        shared_views=cast("list[PublicShareViewKey]", list(row.shared_views_json)),
        default_view=cast("PublicShareViewKey", row.default_view),
        metadata_policy=parse_metadata_policy(row.metadata_policy_json),
        share_url=share_url,
        share_path=share_path,
        is_revoked=is_revoked,
        created_by_id=row.created_by_id,
        acknowledged_at=row.acknowledged_at,
        acknowledged_by_id=row.acknowledged_by_id,
        created_at=row.created_at,
        updated_at=row.updated_at,
        revoked_at=row.revoked_at,
        revoked_by_id=row.revoked_by_id,
    )


async def list_project_public_shares(  # noqa: PLR0913
    session: AsyncSession,
    caller: PrincipalContext,
    project_ref: str,
    *,
    include_revoked: bool,
    kek: KekProvider,
    base_url: str,
) -> PublicShareAdminListResponse:
    """List public shares for a project; unseal tokens ONLY for verified fresh AAL2 callers."""
    project = await get_project_or_404(session, caller, project_ref)
    await require_capability(session, caller, project.id, Capability.ADMIN)
    can_unseal = await _caller_has_verified_fresh_aal2(session, caller)

    stmt = select(ProjectPublicShare).where(ProjectPublicShare.project_id == project.id)
    if not include_revoked:
        stmt = stmt.where(ProjectPublicShare.revoked_at.is_(None))
    stmt = stmt.order_by(ProjectPublicShare.created_at.desc(), ProjectPublicShare.id.desc())

    rows = list((await session.execute(stmt)).scalars().all())
    active_count = int(
        (
            await session.execute(
                select(func.count(ProjectPublicShare.id)).where(
                    ProjectPublicShare.project_id == project.id,
                    ProjectPublicShare.revoked_at.is_(None),
                )
            )
        ).scalar_one()
    )

    return PublicShareAdminListResponse(
        items=[
            _serialize_admin_share(
                r,
                kek=kek if can_unseal else None,
                base_url=base_url,
                unseal=can_unseal,
            )
            for r in rows
        ],
        active_count=active_count,
        max_active_shares=MAX_ACTIVE_SHARES_PER_PROJECT,
    )


async def get_project_public_share(  # noqa: PLR0913
    session: AsyncSession,
    caller: PrincipalContext,
    project_ref: str,
    share_id: uuid.UUID,
    *,
    kek: KekProvider,
    base_url: str,
) -> PublicShareAdminResponse:
    """Fetch one public share preset; unseal token ONLY for verified fresh AAL2 callers."""
    project = await get_project_or_404(session, caller, project_ref)
    await require_capability(session, caller, project.id, Capability.ADMIN)
    can_unseal = await _caller_has_verified_fresh_aal2(session, caller)

    row = (
        await session.execute(
            select(ProjectPublicShare).where(
                ProjectPublicShare.id == share_id,
                ProjectPublicShare.project_id == project.id,
            )
        )
    ).scalar_one_or_none()
    if row is None:
        not_found()

    return _serialize_admin_share(
        row,
        kek=kek if can_unseal else None,
        base_url=base_url,
        unseal=can_unseal,
    )


async def create_project_public_share(  # noqa: PLR0913
    session: AsyncSession,
    caller: PrincipalContext,
    project_ref: str,
    body: PublicShareCreateRequest,
    *,
    kek: KekProvider,
    base_url: str,
) -> PublicShareAdminResponse:
    """Create a new public share preset (WORKSPACE_ADMIN/SERVER_ADMIN + AAL2 required)."""
    await require_aal2_freshness(session, caller)
    await _require_workspace_or_server_admin_in_session(session)
    project = await get_project_or_404(session, caller, project_ref)

    active_count = int(
        (
            await session.execute(
                select(func.count(ProjectPublicShare.id)).where(
                    ProjectPublicShare.project_id == project.id,
                    ProjectPublicShare.revoked_at.is_(None),
                )
            )
        ).scalar_one()
    )
    if active_count >= MAX_ACTIVE_SHARES_PER_PROJECT:
        raise ProblemException(
            code="SHARE_LIMIT_REACHED",
            status=409,
            title="Share Limit Reached",
            detail=(
                f"Project already has the maximum of {MAX_ACTIVE_SHARES_PER_PROJECT} "
                "active public shares. Revoke an existing share first."
            ),
        )

    dup_exists = (
        await session.execute(
            select(ProjectPublicShare.id).where(
                ProjectPublicShare.project_id == project.id,
                ProjectPublicShare.revoked_at.is_(None),
                func.lower(ProjectPublicShare.name) == body.name.lower(),
            )
        )
    ).scalar_one_or_none()
    if dup_exists is not None:
        raise ProblemException(
            code="SHARE_NAME_CONFLICT",
            status=409,
            title="Share Name Conflict",
            detail="An active public share with this name already exists on the project.",
        )

    share_principal_id = await _ensure_project_share_principal(
        session,
        project.workspace_id,
        project.id,
    )

    now = datetime.now(UTC)
    share_id = uuid.uuid4()
    token, token_sha256 = generate_public_share_token()
    sealed = seal_public_share_token(
        share_id=share_id,
        workspace_id=project.workspace_id,
        project_id=project.id,
        token=token,
        kek=kek,
    )

    policy_dict = body.metadata_policy.model_dump()
    row = ProjectPublicShare(
        id=share_id,
        workspace_id=project.workspace_id,
        project_id=project.id,
        name=body.name,
        description=body.description,
        token_sha256=token_sha256,
        token_sealed=sealed.encrypted_secret_blob,
        wrapped_dek=sealed.wrapped_dek,
        dek_kid=sealed.dek_kid,
        share_principal_id=share_principal_id,
        shared_views_json=list(body.shared_views),
        default_view=body.default_view,
        metadata_policy_json=policy_dict,
        created_by_id=caller.principal_id,
        acknowledged_at=now,
        acknowledged_by_id=caller.principal_id,
        created_at=now,
        updated_at=now,
    )
    session.add(row)
    try:
        await session.flush()
    except IntegrityError as exc:
        raise ProblemException(
            code="SHARE_NAME_CONFLICT",
            status=409,
            title="Share Name Conflict",
            detail="An active public share with this name already exists on the project.",
        ) from exc

    await record_activity(
        session,
        workspace_id=project.workspace_id,
        object_id=project.id,
        actor_principal_id=caller.principal_id,
        event_type=ActivityEventType.PROJECT_PUBLIC_SHARE_CREATED,
        payload={
            "share_id": str(row.id),
            "name": row.name,
            "default_view": row.default_view,
            "shared_views": list(body.shared_views),
            "metadata_policy": policy_dict,
        },
    )

    return _serialize_admin_share(row, kek=kek, base_url=base_url, known_token=token)


async def update_project_public_share(  # noqa: C901, PLR0913
    session: AsyncSession,
    caller: PrincipalContext,
    project_ref: str,
    share_id: uuid.UUID,
    body: PublicShareUpdateRequest,
    *,
    kek: KekProvider,
    base_url: str,
) -> PublicShareAdminResponse:
    """Update an active public share preset (WORKSPACE_ADMIN/SERVER_ADMIN + AAL2 required)."""
    await require_aal2_freshness(session, caller)
    await _require_workspace_or_server_admin_in_session(session)
    project = await get_project_or_404(session, caller, project_ref)

    row = (
        await session.execute(
            select(ProjectPublicShare)
            .where(
                ProjectPublicShare.id == share_id,
                ProjectPublicShare.project_id == project.id,
            )
            .with_for_update()
        )
    ).scalar_one_or_none()
    if row is None:
        not_found()

    if row.revoked_at is not None:
        raise ProblemException(
            code="SHARE_REVOKED",
            status=409,
            title="Share Revoked",
            detail="Revoked public shares are immutable and cannot be modified.",
        )

    new_name = body.name if "name" in body.model_fields_set and body.name is not None else row.name
    if new_name.lower() != row.name.lower():
        dup = (
            await session.execute(
                select(ProjectPublicShare.id).where(
                    ProjectPublicShare.project_id == project.id,
                    ProjectPublicShare.revoked_at.is_(None),
                    ProjectPublicShare.id != row.id,
                    func.lower(ProjectPublicShare.name) == new_name.lower(),
                )
            )
        ).scalar_one_or_none()
        if dup is not None:
            raise ProblemException(
                code="SHARE_NAME_CONFLICT",
                status=409,
                title="Share Name Conflict",
                detail="An active public share with this name already exists on the project.",
            )

    new_description = (
        body.description if "description" in body.model_fields_set else row.description
    )
    new_views: list[str] = (
        [str(v) for v in body.shared_views]
        if body.shared_views is not None
        else list(row.shared_views_json)
    )
    new_default = body.default_view if body.default_view is not None else row.default_view
    if new_default not in new_views:
        raise ProblemException(
            code="VALIDATION_FAILED",
            status=422,
            title="Validation Failed",
            detail="default_view must be included in shared_views.",
        )

    current_policy = parse_metadata_policy(row.metadata_policy_json).model_dump()
    if body.metadata_policy is not None:
        for field_name in body.metadata_policy.model_fields_set:
            val = getattr(body.metadata_policy, field_name)
            if isinstance(val, bool):
                current_policy[field_name] = val

    try:
        validated_policy = PublicShareMetadataPolicy(**current_policy)
    except ValueError as exc:
        raise ProblemException(
            code="VALIDATION_FAILED",
            status=422,
            title="Validation Failed",
            detail=str(exc),
        ) from exc

    row.name = new_name
    row.description = new_description
    row.shared_views_json = new_views
    row.default_view = new_default
    row.metadata_policy_json = validated_policy.model_dump()
    row.updated_at = datetime.now(UTC)

    try:
        await session.flush()
    except IntegrityError as exc:
        raise ProblemException(
            code="SHARE_NAME_CONFLICT",
            status=409,
            title="Share Name Conflict",
            detail="An active public share with this name already exists on the project.",
        ) from exc

    await record_activity(
        session,
        workspace_id=project.workspace_id,
        object_id=project.id,
        actor_principal_id=caller.principal_id,
        event_type=ActivityEventType.PROJECT_PUBLIC_SHARE_UPDATED,
        payload={
            "share_id": str(row.id),
            "name": row.name,
            "default_view": row.default_view,
            "shared_views": new_views,
            "metadata_policy": row.metadata_policy_json,
        },
    )
    invalidate_public_analytics_cache(
        workspace_id=project.workspace_id,
        project_id=project.id,
        share_id=row.id,
    )

    return _serialize_admin_share(row, kek=kek, base_url=base_url)


async def rotate_project_public_share(  # noqa: PLR0913
    session: AsyncSession,
    caller: PrincipalContext,
    project_ref: str,
    share_id: uuid.UUID,
    *,
    kek: KekProvider,
    base_url: str,
) -> PublicShareAdminResponse:
    """Rotate token on an active public share (WORKSPACE_ADMIN/SERVER_ADMIN + AAL2 required)."""
    await require_aal2_freshness(session, caller)
    await _require_workspace_or_server_admin_in_session(session)
    project = await get_project_or_404(session, caller, project_ref)

    row = (
        await session.execute(
            select(ProjectPublicShare)
            .where(
                ProjectPublicShare.id == share_id,
                ProjectPublicShare.project_id == project.id,
            )
            .with_for_update()
        )
    ).scalar_one_or_none()
    if row is None:
        not_found()

    if row.revoked_at is not None:
        raise ProblemException(
            code="SHARE_REVOKED",
            status=409,
            title="Share Revoked",
            detail="Revoked public shares cannot be rotated.",
        )

    new_token, new_digest = generate_public_share_token()
    sealed = seal_public_share_token(
        share_id=row.id,
        workspace_id=project.workspace_id,
        project_id=project.id,
        token=new_token,
        kek=kek,
    )

    row.token_sha256 = new_digest
    row.token_sealed = sealed.encrypted_secret_blob
    row.wrapped_dek = sealed.wrapped_dek
    row.dek_kid = sealed.dek_kid
    row.updated_at = datetime.now(UTC)
    await session.flush()

    await record_activity(
        session,
        workspace_id=project.workspace_id,
        object_id=project.id,
        actor_principal_id=caller.principal_id,
        event_type=ActivityEventType.PROJECT_PUBLIC_SHARE_ROTATED,
        payload={
            "share_id": str(row.id),
            "name": row.name,
        },
    )
    invalidate_public_analytics_cache(
        workspace_id=project.workspace_id,
        project_id=project.id,
        share_id=row.id,
    )

    return _serialize_admin_share(row, kek=kek, base_url=base_url, known_token=new_token)


async def revoke_project_public_share(
    session: AsyncSession,
    caller: PrincipalContext,
    project_ref: str,
    share_id: uuid.UUID,
) -> PublicShareAdminResponse:
    """Permanently revoke one public share (PROJECT_ADMIN or WORKSPACE/SERVER_ADMIN at AAL1)."""
    project = await get_project_or_404(session, caller, project_ref)
    await require_capability(session, caller, project.id, Capability.ADMIN)

    row = (
        await session.execute(
            select(ProjectPublicShare)
            .where(
                ProjectPublicShare.id == share_id,
                ProjectPublicShare.project_id == project.id,
            )
            .with_for_update()
        )
    ).scalar_one_or_none()
    if row is None:
        not_found()

    if row.revoked_at is None:
        now = datetime.now(UTC)
        row.revoked_at = now
        row.revoked_by_id = caller.principal_id
        row.updated_at = now
        await session.flush()
        await _sync_project_share_principal_liveness(session, project.workspace_id, project.id)

        await record_activity(
            session,
            workspace_id=project.workspace_id,
            object_id=project.id,
            actor_principal_id=caller.principal_id,
            event_type=ActivityEventType.PROJECT_PUBLIC_SHARE_REVOKED,
            payload={
                "share_id": str(row.id),
                "name": row.name,
            },
        )
        invalidate_public_analytics_cache(
            workspace_id=project.workspace_id,
            project_id=project.id,
            share_id=row.id,
        )

    return _serialize_admin_share(row, kek=None, base_url="")


async def revoke_all_project_public_shares(
    session: AsyncSession,
    caller: PrincipalContext,
    project_ref: str,
) -> PublicShareRevokeAllResponse:
    """Permanently revoke all active public shares for a project (PROJECT_ADMIN+ at AAL1)."""
    project = await get_project_or_404(session, caller, project_ref)
    await require_capability(session, caller, project.id, Capability.ADMIN)

    rows = list(
        (
            await session.execute(
                select(ProjectPublicShare)
                .where(
                    ProjectPublicShare.project_id == project.id,
                    ProjectPublicShare.revoked_at.is_(None),
                )
                .with_for_update()
            )
        )
        .scalars()
        .all()
    )

    now = datetime.now(UTC)
    for row in rows:
        row.revoked_at = now
        row.revoked_by_id = caller.principal_id
        row.updated_at = now

    if rows:
        await session.flush()
        await _sync_project_share_principal_liveness(session, project.workspace_id, project.id)
        for row in rows:
            await record_activity(
                session,
                workspace_id=project.workspace_id,
                object_id=project.id,
                actor_principal_id=caller.principal_id,
                event_type=ActivityEventType.PROJECT_PUBLIC_SHARE_REVOKED,
                payload={
                    "share_id": str(row.id),
                    "name": row.name,
                    "bulk_revoke": True,
                },
            )
        invalidate_public_analytics_cache(
            workspace_id=project.workspace_id,
            project_id=project.id,
        )

    return PublicShareRevokeAllResponse(revoked_count=len(rows))


# ---------------------------------------------------------------------------
# Unauthenticated Public Share Resolution & Contained Read-Only Queries
# ---------------------------------------------------------------------------


@dataclass(frozen=True, slots=True)
class ResolvedPublicShare:
    """Verified active public share record returned by kb_auth.resolve_public_share_token."""

    id: uuid.UUID
    workspace_id: uuid.UUID
    project_id: uuid.UUID
    share_name: str
    share_principal_id: uuid.UUID
    raw_shared_views: tuple[str, ...]
    raw_default_view: str
    metadata_policy: PublicShareMetadataPolicy
    token: str


@dataclass(frozen=True, slots=True)
class PublicShareSessionBundle:
    """Active read-only RLS session and computed effective views for a public share request."""

    session: AsyncSession
    share: ResolvedPublicShare
    project: Project
    effective_views: tuple[PublicShareViewKey, ...]
    effective_default_view: PublicShareViewKey


async def resolve_public_share_or_404(
    session_factory: RLSSessionFactory,
    raw_token: str,
) -> ResolvedPublicShare:
    """Resolve raw `shr_*` token via SECURITY DEFINER lookup or raise 404."""
    if (
        not raw_token
        or not (_MIN_TOKEN_LENGTH <= len(raw_token) <= _MAX_TOKEN_LENGTH)
        or not _TOKEN_RE.fullmatch(raw_token)
    ):
        public_not_found()

    digest = hashlib.sha256(raw_token.encode("utf-8")).digest()
    lookup_ctx = RLSContext(
        principal_id=uuid.UUID(int=0),
        workspace_id=uuid.UUID(int=0),
        token_scopes=("auth",),
        aal_level=1,
        read_only=True,
    )
    async with session_factory.session(lookup_ctx) as lookup_session:
        res = await lookup_session.execute(
            text("SELECT * FROM kb_auth.resolve_public_share_token(:digest)"),
            {"digest": digest},
        )
        row = res.mappings().first()

    if row is None:
        public_not_found()

    raw_views = tuple(str(v) for v in (row["shared_views_json"] or ()))
    return ResolvedPublicShare(
        id=row["id"],
        workspace_id=row["workspace_id"],
        project_id=row["project_id"],
        share_name=str(row["name"]),
        share_principal_id=row["share_principal_id"],
        raw_shared_views=raw_views,
        raw_default_view=str(row["default_view"]),
        metadata_policy=parse_metadata_policy(row["metadata_policy_json"]),
        token=raw_token,
    )


@asynccontextmanager
async def open_public_share_session(
    session_factory: RLSSessionFactory,
    raw_token: str,
) -> AsyncIterator[PublicShareSessionBundle]:
    """Resolve token and yield a read-only FORCE-RLS session contained to one project."""
    share = await resolve_public_share_or_404(session_factory, raw_token)
    rls_ctx = RLSContext(
        principal_id=share.share_principal_id,
        workspace_id=share.workspace_id,
        token_scopes=("read",),
        aal_level=1,
        ephemeral_project_id=share.project_id,
        credential_projects=(share.project_id,),
        credential_capability_mask=1,
        read_only=True,
    )
    async with session_factory.session(rls_ctx) as session:
        proj_row = (
            await session.execute(
                select(Project)
                .join(ObjectRecord, ObjectRecord.id == Project.id)
                .where(
                    Project.id == share.project_id,
                    ObjectRecord.deleted_at.is_(None),
                    ObjectRecord.archived_at.is_(None),
                )
            )
        ).scalar_one_or_none()
        if proj_row is None:
            public_not_found()

        effective_features = await get_project_effective_features(session, proj_row)
        effective_views = tuple(
            cast("PublicShareViewKey", v)
            for v in share.raw_shared_views
            if is_view_effectively_enabled(v, effective_features)
        )
        if not effective_views:
            public_not_found()

        effective_default: PublicShareViewKey = (
            share.raw_default_view
            if share.raw_default_view in effective_views
            else effective_views[0]
        )

        yield PublicShareSessionBundle(
            session=session,
            share=share,
            project=proj_row,
            effective_views=effective_views,
            effective_default_view=effective_default,
        )


def _require_view_enabled(bundle: PublicShareSessionBundle, view_key: str) -> None:
    """Require a specific view key to be in effective_views, else 404."""
    if view_key not in bundle.effective_views:
        public_not_found()


def _require_issues_access(bundle: PublicShareSessionBundle) -> None:
    """Require at least one issue-bearing view to be enabled, else 404."""
    if not (ISSUE_BEARING_VIEW_KEYS & set(bundle.effective_views)):
        public_not_found()


async def _load_project_taxonomies(
    session: AsyncSession,
    project_id: uuid.UUID,
) -> tuple[
    list[PublicShareWorkflowState],
    list[PublicSharePriority],
    list[PublicShareLabel],
]:
    """Load workflow states, priorities, and labels for a project under RLS."""
    states = list(
        (
            await session.execute(
                select(WorkflowState)
                .where(WorkflowState.project_id == project_id)
                .order_by(WorkflowState.sort_order.asc(), WorkflowState.name.asc())
            )
        )
        .scalars()
        .all()
    )
    priorities = list(
        (
            await session.execute(
                select(ProjectPriority)
                .where(ProjectPriority.project_id == project_id)
                .order_by(ProjectPriority.sort_order.asc(), ProjectPriority.label.asc())
            )
        )
        .scalars()
        .all()
    )
    labels = list(
        (
            await session.execute(
                select(ProjectLabel)
                .where(ProjectLabel.project_id == project_id)
                .order_by(ProjectLabel.name.asc())
            )
        )
        .scalars()
        .all()
    )

    state_dtos = [
        PublicShareWorkflowState(
            id=s.id,
            name=s.name,
            state_group=s.state_group,
            emoji=s.emoji,
            color_hex=s.color_hex,
            sort_order=s.sort_order,
            is_default=s.is_default,
        )
        for s in states
    ]
    priority_dtos = [
        PublicSharePriority(
            id=p.id,
            slug=p.slug,
            label=p.label,
            emoji=p.emoji,
            color_hex=p.color_hex,
            sort_order=p.sort_order,
            is_default=p.is_default,
        )
        for p in priorities
    ]
    label_dtos = [
        PublicShareLabel(
            id=lbl.id,
            name=lbl.name,
            color_hex=lbl.color_hex,
            exclusive_group=lbl.exclusive_group,
        )
        for lbl in labels
    ]
    return state_dtos, priority_dtos, label_dtos


async def build_public_manifest(
    bundle: PublicShareSessionBundle,
) -> PublicShareManifestResponse:
    """Assemble the unauthenticated bootstrap manifest for GET /api/v1/public/shares/{token}."""
    project = bundle.project
    policy = bundle.share.metadata_policy
    state_dtos, priority_dtos, label_dtos = await _load_project_taxonomies(
        bundle.session, project.id
    )

    icon_type = coerce_icon_type(project.icon_type)
    icon_url: str | None = None
    if icon_type == "image" and project.icon_storage_key:
        if project.icon_sha256 is not None:
            sha12 = bytes(project.icon_sha256).hex()[:12]
            icon_url = f"/api/v1/public/shares/{bundle.share.token}/icon?v={sha12}"
        else:
            icon_url = f"/api/v1/public/shares/{bundle.share.token}/icon"

    desc: str | None = None
    if policy.show_descriptions:
        desc = _format_public_markdown(project.description_markdown or "", policy)

    return PublicShareManifestResponse(
        project=PublicShareProjectMeta(
            identifier=project.identifier,
            name=project.name,
            description_markdown=desc,
            icon_type=icon_type,
            icon_emoji=project.icon_emoji if icon_type == "emoji" else None,
            icon_url=icon_url,
            workflow_states=state_dtos,
            priorities=priority_dtos,
            labels=label_dtos,
        ),
        share_name=bundle.share.share_name,
        default_view=bundle.effective_default_view,
        shared_views=list(bundle.effective_views),
        metadata_policy=policy,
    )


async def _hydrate_public_issues(  # noqa: C901, PLR0912, PLR0915
    bundle: PublicShareSessionBundle,
    rows: list[tuple[Issue, ObjectRecord]],
) -> list[PublicShareIssueSummary]:
    """Hydrate a batch of RLS-filtered active issues into strict PublicShareIssueSummary DTOs."""
    if not rows:
        return []

    session = bundle.session
    project = bundle.project
    policy = bundle.share.metadata_policy
    issue_ids = [iss.id for iss, _ in rows]

    state_dtos, priority_dtos, label_dtos = await _load_project_taxonomies(session, project.id)
    state_by_id = {s.id: s for s in state_dtos}
    priority_by_id = {p.id: p for p in priority_dtos}
    label_by_id = {lbl.id: lbl for lbl in label_dtos}

    # Labels per issue
    label_rows = (
        await session.execute(
            select(IssueLabel.issue_id, IssueLabel.label_id).where(
                IssueLabel.issue_id.in_(issue_ids)
            )
        )
    ).all()
    labels_by_issue: dict[uuid.UUID, list[PublicShareLabel]] = {}
    for iid, lid in label_rows:
        if lid in label_by_id:
            labels_by_issue.setdefault(iid, []).append(label_by_id[lid])

    # Parent keys (restricted to active RLS-visible issues in same project)
    parent_ids = {iss.parent_issue_id for iss, _ in rows if iss.parent_issue_id is not None}
    parent_key_by_id: dict[uuid.UUID, str] = {}
    if parent_ids:
        p_rows = (
            await session.execute(
                select(ObjectRecord.id, ObjectRecord.canonical_key).where(
                    ObjectRecord.id.in_(parent_ids),
                    ObjectRecord.project_id == project.id,
                    ObjectRecord.deleted_at.is_(None),
                    ObjectRecord.archived_at.is_(None),
                )
            )
        ).all()
        parent_key_by_id = {pid: str(ckey) for pid, ckey in p_rows}

    # Cycles (only if cycles view enabled)
    cycles_enabled = "cycles" in bundle.effective_views
    cycle_name_by_id: dict[uuid.UUID, str] = {}
    if cycles_enabled:
        cycle_ids = {iss.cycle_id for iss, _ in rows if iss.cycle_id is not None}
        if cycle_ids:
            c_rows = (
                await session.execute(
                    select(Cycle.id, Cycle.name)
                    .join(ObjectRecord, ObjectRecord.id == Cycle.id)
                    .where(
                        Cycle.id.in_(cycle_ids),
                        ObjectRecord.deleted_at.is_(None),
                        ObjectRecord.archived_at.is_(None),
                    )
                )
            ).all()
            cycle_name_by_id = {cid: str(cname) for cid, cname in c_rows}

    # Modules (only if modules view enabled)
    modules_enabled = "modules" in bundle.effective_views
    modules_by_issue: dict[uuid.UUID, list[tuple[uuid.UUID, str]]] = {}
    if modules_enabled:
        m_rows = (
            await session.execute(
                select(IssueModule.issue_id, Module.id, Module.name)
                .join(Module, Module.id == IssueModule.module_id)
                .join(ObjectRecord, ObjectRecord.id == Module.id)
                .where(
                    IssueModule.issue_id.in_(issue_ids),
                    ObjectRecord.deleted_at.is_(None),
                    ObjectRecord.archived_at.is_(None),
                )
                .order_by(Module.name.asc())
            )
        ).all()
        for iid, mid, mname in m_rows:
            modules_by_issue.setdefault(iid, []).append((mid, str(mname)))

    # Assignees (ONLY if show_assignees=True; display_name only, never email/UUID)
    assignees_by_issue: dict[uuid.UUID, list[PublicShareAssignee]] = {}
    if policy.show_assignees:
        a_rows = (
            await session.execute(
                select(
                    IssueAssignee.issue_id,
                    IssueAssignee.principal_id,
                    IssueAssignee.free_text_assignee,
                    Principal.display_name,
                )
                .outerjoin(Principal, Principal.id == IssueAssignee.principal_id)
                .where(IssueAssignee.issue_id.in_(issue_ids))
                .order_by(IssueAssignee.created_at.asc())
            )
        ).all()
        for iid, pid, free_text, disp_name in a_rows:
            if pid is not None and disp_name:
                clean_disp = _scrub_history_str(str(disp_name), policy=policy)
                if clean_disp:
                    assignees_by_issue.setdefault(iid, []).append(
                        PublicShareAssignee(display_name=clean_disp, kind="member")
                    )
            elif free_text:
                clean_ext = _scrub_history_str(str(free_text), policy=policy)
                if clean_ext:
                    assignees_by_issue.setdefault(iid, []).append(
                        PublicShareAssignee(display_name=clean_ext, kind="external")
                    )

    # Static editable custom fields ONLY (NEVER scripted CustomFieldValue!)
    cf_by_issue: dict[uuid.UUID, list[PublicShareCustomFieldValue]] = {}
    cf_bytes_by_issue: dict[uuid.UUID, int] = {}
    if policy.show_fields:
        cf_rows = (
            await session.execute(
                select(
                    IssueCustomFieldValue.issue_id,
                    CustomFieldDefinition.slug,
                    CustomFieldDefinition.name,
                    CustomFieldDefinition.output_format,
                    IssueCustomFieldValue.value_json,
                )
                .join(
                    CustomFieldDefinition,
                    CustomFieldDefinition.id == IssueCustomFieldValue.field_id,
                )
                .where(
                    IssueCustomFieldValue.issue_id.in_(issue_ids),
                    CustomFieldDefinition.field_kind == "editable",
                    CustomFieldDefinition.is_enabled.is_(True),
                )
                .order_by(CustomFieldDefinition.sort_order.asc(), CustomFieldDefinition.name.asc())
            )
        ).all()
        for iid, slug, fname, out_fmt, val_json in cf_rows:
            sanitized_val = _sanitize_public_custom_field_value(
                val_json,
                output_format=str(out_fmt),
                policy=policy,
            )
            if sanitized_val is _OMIT_CUSTOM_FIELD:
                continue
            slug_str = str(slug)
            name_str = str(fname)
            fmt_str = str(out_fmt)
            entry_bytes = (
                len(slug_str.encode("utf-8", errors="replace"))
                + len(name_str.encode("utf-8", errors="replace"))
                + len(fmt_str.encode("utf-8", errors="replace"))
                + estimate_public_cf_utf8_bytes(sanitized_val)
            )
            used_issue_bytes = cf_bytes_by_issue.get(iid, 0)
            if used_issue_bytes + entry_bytes > MAX_PUBLIC_ISSUE_CUSTOM_FIELDS_BYTES:
                continue
            cf_bytes_by_issue[iid] = used_issue_bytes + entry_bytes
            cf_by_issue.setdefault(iid, []).append(
                PublicShareCustomFieldValue(
                    slug=slug_str,
                    name=name_str,
                    output_format=fmt_str,
                    value=cast("PublicCustomFieldValueType", sanitized_val),
                )
            )

    items: list[PublicShareIssueSummary] = []
    for iss, obj in rows:
        st = state_by_id.get(iss.state_id)
        pr = priority_by_id.get(iss.priority_id)
        if st is None or pr is None:
            continue

        desc: str | None = None
        if policy.show_descriptions:
            desc = _format_public_markdown(iss.description_markdown or "", policy)

        cycle_id = iss.cycle_id if cycles_enabled and iss.cycle_id in cycle_name_by_id else None
        cycle_name = cycle_name_by_id.get(cycle_id) if cycle_id is not None else None

        iss_mods = modules_by_issue.get(iss.id, [])
        items.append(
            PublicShareIssueSummary(
                key=obj.canonical_key,
                sequence_id=iss.sequence_id,
                summary=iss.summary,
                description_markdown=desc,
                state=st,
                priority=pr,
                labels=labels_by_issue.get(iss.id, []),
                assignees=assignees_by_issue.get(iss.id, []),
                cycle_id=cycle_id,
                cycle_name=cycle_name,
                module_ids=[mid for mid, _ in iss_mods],
                module_names=[mname for _, mname in iss_mods],
                parent_issue_key=(
                    parent_key_by_id.get(iss.parent_issue_id)
                    if iss.parent_issue_id is not None
                    else None
                ),
                start_date=iss.start_date,
                due_date=iss.due_date,
                board_rank=iss.board_rank,
                custom_fields=cf_by_issue.get(iss.id, []),
                created_at=obj.created_at,
                updated_at=obj.updated_at,
            )
        )
    return items


def _parse_public_state_groups(
    state_groups: str | None,
) -> tuple[frozenset[str] | None, frozenset[str] | None]:
    """Parse state_groups filter ('actionable' or comma-separated group names).

    Returns (excluded_groups, explicit_groups). When 'actionable' is present alongside
    terminal groups (e.g. 'actionable,completed'), excludes only remaining terminal
    groups so custom non-terminal state_group values are preserved.
    """
    if state_groups is None:
        return None, None
    tokens = [tok.strip().lower() for tok in state_groups.split(",") if tok.strip()]
    if not tokens:
        return None, None
    for tok in tokens:
        if tok not in _ALLOWED_STATE_GROUP_TOKENS:
            raise ProblemException(
                code="INVALID_PARAMETER",
                status=422,
                title="Invalid Parameter",
                detail=f"Unsupported state_groups value: {tok}",
                headers=dict(PUBLIC_SHARE_HEADERS),
            )
    token_set = frozenset(tokens)
    if "actionable" in token_set:
        excluded = _TERMINAL_STATE_GROUPS - token_set
        return (excluded or None), None
    return None, token_set


def _parse_public_state_ids(state_ids: str | None) -> tuple[uuid.UUID, ...] | None:
    """Parse comma-separated workflow state UUIDs (max 25)."""
    if state_ids is None:
        return None
    parts = [part.strip() for part in state_ids.split(",") if part.strip()]
    if not parts:
        return None
    if len(parts) > PUBLIC_SHARE_MAX_STATE_IDS_FILTER:
        raise ProblemException(
            code="INVALID_PARAMETER",
            status=422,
            title="Invalid Parameter",
            detail=f"state_ids cannot exceed {PUBLIC_SHARE_MAX_STATE_IDS_FILTER} entries",
            headers=dict(PUBLIC_SHARE_HEADERS),
        )
    parsed: list[uuid.UUID] = []
    for raw in parts:
        try:
            parsed.append(uuid.UUID(raw))
        except ValueError:
            raise ProblemException(
                code="INVALID_PARAMETER",
                status=422,
                title="Invalid Parameter",
                detail="state_ids must contain valid UUIDs",
                headers=dict(PUBLIC_SHARE_HEADERS),
            ) from None
    return tuple(dict.fromkeys(parsed))


def _build_public_search_pattern(q: str | None) -> str | None:
    """Validate raw q length (<=128) and lone surrogates, returning escaped ILIKE pattern."""
    if q is None:
        return None
    if len(q) > PUBLIC_SHARE_SEARCH_MAX_LEN:
        raise ProblemException(
            code="INVALID_PARAMETER",
            status=422,
            title="Invalid Parameter",
            detail=f"q must not exceed {PUBLIC_SHARE_SEARCH_MAX_LEN} characters",
            headers=dict(PUBLIC_SHARE_HEADERS),
        )
    try:
        reject_lone_surrogates(q)
    except ProblemException as exc:
        exc.headers = dict(PUBLIC_SHARE_HEADERS)
        raise
    clean_q = _RE_ASCII_CTRL.sub("", q).strip()
    if not clean_q:
        return None
    escaped = escape_ilike_literal(clean_q)
    return f"%{escaped}%"


def _validate_per_lane_limit(per_lane_limit: int | None) -> int | None:
    """Validate optional per_lane_limit (1..100)."""
    if per_lane_limit is None:
        return None
    val_obj: object = per_lane_limit
    if (
        isinstance(val_obj, bool)
        or not isinstance(val_obj, int)
        or not (1 <= val_obj <= PUBLIC_SHARE_PER_LANE_MAX_LIMIT)
    ):
        raise ProblemException(
            code="INVALID_PARAMETER",
            status=422,
            title="Invalid Parameter",
            detail=f"per_lane_limit must be between 1 and {PUBLIC_SHARE_PER_LANE_MAX_LIMIT}",
            headers=dict(PUBLIC_SHARE_HEADERS),
        )
    return val_obj


async def list_public_issues(  # noqa: C901, PLR0912, PLR0913, PLR0915
    bundle: PublicShareSessionBundle,
    *,
    state_id: uuid.UUID | None = None,
    state_groups: str | None = None,
    state_ids: str | None = None,
    q: str | None = None,
    sort: str = "board_rank",
    per_lane_limit: int | None = None,
    cycle_id: uuid.UUID | None = None,
    module_id: uuid.UUID | None = None,
    limit: int = PUBLIC_SHARE_LIST_DEFAULT_LIMIT,
    offset: int = 0,
) -> PublicShareIssueListResponse:
    """List RLS-visible, non-deleted, non-archived issues with filtering & pagination."""
    _require_issues_access(bundle)
    limit, offset = _validate_list_pagination(limit, offset)
    per_lane_limit = _validate_per_lane_limit(per_lane_limit)
    excluded_groups, explicit_groups = _parse_public_state_groups(state_groups)
    parsed_state_ids = _parse_public_state_ids(state_ids)
    search_pattern = _build_public_search_pattern(q)
    if sort not in _ALLOWED_SORT_KEYS:
        raise ProblemException(
            code="INVALID_PARAMETER",
            status=422,
            title="Invalid Parameter",
            detail=f"Unsupported sort value: {sort}",
            headers=dict(PUBLIC_SHARE_HEADERS),
        )

    # Seed state_counts to 0 for every project WorkflowState so UI always has complete state keys.
    state_dtos, _, _ = await _load_project_taxonomies(bundle.session, bundle.project.id)
    state_counts: dict[str, int] = {str(st.id): 0 for st in state_dtos}

    count_rows = (
        await bundle.session.execute(
            select(Issue.state_id, func.count(Issue.id))
            .join(ObjectRecord, ObjectRecord.id == Issue.id)
            .where(
                Issue.project_id == bundle.project.id,
                ObjectRecord.deleted_at.is_(None),
                ObjectRecord.archived_at.is_(None),
            )
            .group_by(Issue.state_id)
        )
    ).all()
    for st_id, cnt in count_rows:
        state_counts[str(st_id)] = int(cnt)
    total_project = sum(state_counts.values())

    non_state_filters: list[Any] = [
        Issue.project_id == bundle.project.id,
        ObjectRecord.deleted_at.is_(None),
        ObjectRecord.archived_at.is_(None),
    ]
    if cycle_id is not None:
        if "cycles" not in bundle.effective_views:
            public_not_found()
        non_state_filters.append(Issue.cycle_id == cycle_id)
    if module_id is not None:
        if "modules" not in bundle.effective_views:
            public_not_found()
        non_state_filters.append(
            Issue.id.in_(select(IssueModule.issue_id).where(IssueModule.module_id == module_id))
        )
    if search_pattern is not None:
        non_state_filters.append(
            or_(
                ObjectRecord.canonical_key.ilike(search_pattern, escape="\\"),
                Issue.summary.ilike(search_pattern, escape="\\"),
            )
        )

    if search_pattern is None and cycle_id is None and module_id is None:
        filtered_state_counts = dict(state_counts)
    else:
        filtered_state_counts = {str(st.id): 0 for st in state_dtos}
        filtered_count_rows = (
            await bundle.session.execute(
                select(Issue.state_id, func.count(Issue.id))
                .join(ObjectRecord, ObjectRecord.id == Issue.id)
                .where(*non_state_filters)
                .group_by(Issue.state_id)
            )
        ).all()
        for st_id, cnt in filtered_count_rows:
            filtered_state_counts[str(st_id)] = int(cnt)

    base_filters: list[Any] = list(non_state_filters)
    if state_id is not None:
        base_filters.append(Issue.state_id == state_id)
    if parsed_state_ids is not None:
        base_filters.append(Issue.state_id.in_(parsed_state_ids))
    if excluded_groups:
        base_filters.append(WorkflowState.state_group.notin_(excluded_groups))
    elif explicit_groups is not None:
        base_filters.append(WorkflowState.state_group.in_(explicit_groups))

    total_stmt = (
        select(func.count(Issue.id))
        .join(ObjectRecord, ObjectRecord.id == Issue.id)
        .join(WorkflowState, WorkflowState.id == Issue.state_id)
        .where(*base_filters)
    )
    total = int((await bundle.session.execute(total_stmt)).scalar_one())

    if sort == "updated_desc":
        order_clauses: tuple[Any, ...] = (
            ObjectRecord.updated_at.desc(),
            Issue.sequence_id.desc(),
        )
    elif sort == "sequence_desc":
        order_clauses = (Issue.sequence_id.desc(),)
    elif sort == "priority":
        order_clauses = (ProjectPriority.sort_order.asc(), Issue.sequence_id.asc())
    else:
        order_clauses = (Issue.board_rank.asc(), Issue.sequence_id.asc())

    stmt = (
        select(Issue, ObjectRecord)
        .join(ObjectRecord, ObjectRecord.id == Issue.id)
        .join(WorkflowState, WorkflowState.id == Issue.state_id)
    )
    if sort == "priority":
        stmt = stmt.join(ProjectPriority, ProjectPriority.id == Issue.priority_id)
    stmt = stmt.where(*base_filters)

    if per_lane_limit is not None:
        lane_rn = (
            func.row_number()
            .over(
                partition_by=Issue.state_id,
                order_by=order_clauses,
            )
            .label("lane_rn")
        )
        ranked_base = (
            select(Issue.id.label("issue_id"), lane_rn)
            .join(ObjectRecord, ObjectRecord.id == Issue.id)
            .join(WorkflowState, WorkflowState.id == Issue.state_id)
        )
        if sort == "priority":
            ranked_base = ranked_base.join(ProjectPriority, ProjectPriority.id == Issue.priority_id)
        ranked_subq = ranked_base.where(*base_filters).subquery()
        stmt = stmt.join(ranked_subq, ranked_subq.c.issue_id == Issue.id).where(
            ranked_subq.c.lane_rn <= per_lane_limit
        )

    stmt = stmt.order_by(*order_clauses).limit(limit).offset(offset)
    rows = [(r[0], r[1]) for r in (await bundle.session.execute(stmt)).all()]
    items = await _hydrate_public_issues(bundle, rows)
    has_more = (offset + len(items)) < total
    next_offset = (
        None if per_lane_limit is not None else ((offset + len(items)) if has_more else None)
    )
    return PublicShareIssueListResponse(
        items=items,
        total=total,
        total_project=total_project,
        state_counts=state_counts,
        filtered_state_counts=filtered_state_counts,
        has_more=has_more,
        next_offset=next_offset,
    )


async def _resolve_public_issue_or_404(
    bundle: PublicShareSessionBundle,
    issue_key: str,
) -> tuple[Issue, ObjectRecord]:
    """Resolve an active, RLS-visible issue in the shared project by canonical key."""
    clean_key = issue_key.strip().upper()
    if not clean_key or len(clean_key) > 64:  # noqa: PLR2004
        public_not_found()

    row = (
        await bundle.session.execute(
            select(Issue, ObjectRecord)
            .join(ObjectRecord, ObjectRecord.id == Issue.id)
            .where(
                Issue.project_id == bundle.project.id,
                ObjectRecord.canonical_key == clean_key,
                ObjectRecord.deleted_at.is_(None),
                ObjectRecord.archived_at.is_(None),
            )
        )
    ).first()
    if row is None:
        public_not_found()
    return row[0], row[1]


async def get_public_issue(
    bundle: PublicShareSessionBundle,
    issue_key: str,
) -> PublicShareIssueSummary:
    """Retrieve a single allowlisted public issue by key."""
    _require_issues_access(bundle)
    iss, obj = await _resolve_public_issue_or_404(bundle, issue_key)
    items = await _hydrate_public_issues(bundle, [(iss, obj)])
    if not items:
        public_not_found()
    return items[0]


async def list_public_issue_comments(
    bundle: PublicShareSessionBundle,
    issue_key: str,
    *,
    limit: int = PUBLIC_SHARE_LIST_DEFAULT_LIMIT,
    offset: int = 0,
) -> PublicShareCommentListResponse:
    """List allowlisted comments for a public issue (404 when show_comments=False)."""
    _require_issues_access(bundle)
    limit, offset = _validate_list_pagination(limit, offset)
    policy = bundle.share.metadata_policy
    if not policy.show_comments:
        public_not_found()

    iss, _obj = await _resolve_public_issue_or_404(bundle, issue_key)

    comment_rows = (
        await bundle.session.execute(
            select(IssueComment, Principal.display_name)
            .outerjoin(Principal, Principal.id == IssueComment.author_id)
            .where(
                IssueComment.issue_id == iss.id,
                IssueComment.deleted_at.is_(None),
            )
            .order_by(IssueComment.created_at.asc(), IssueComment.id.asc())
            .limit(limit)
            .offset(offset)
        )
    ).all()

    reactions_by_comment: dict[uuid.UUID, list[PublicShareReactionCount]] = {}
    if policy.show_reactions and comment_rows:
        comment_ids = [r[0].id for r in comment_rows]
        rx_rows = (
            await bundle.session.execute(
                select(
                    CommentReaction.comment_id,
                    CommentReaction.emoji,
                    func.count(CommentReaction.principal_id),
                )
                .where(CommentReaction.comment_id.in_(comment_ids))
                .group_by(CommentReaction.comment_id, CommentReaction.emoji)
                .order_by(CommentReaction.emoji.asc())
            )
        ).all()
        for cid, emoji, cnt in rx_rows:
            reactions_by_comment.setdefault(cid, []).append(
                PublicShareReactionCount(emoji=str(emoji), count=int(cnt))
            )

    items: list[PublicShareComment] = []
    for comment, disp_name in comment_rows:
        author_name = (
            (_scrub_history_str(str(disp_name), policy=policy) or REDACTED_ACTOR_NAME)
            if (policy.show_assignees and disp_name)
            else REDACTED_ACTOR_NAME
        )
        items.append(
            PublicShareComment(
                id=comment.id,
                parent_comment_id=comment.parent_comment_id,
                author_display_name=author_name,
                body_markdown=_format_public_markdown(comment.body_markdown, policy),
                reactions=reactions_by_comment.get(comment.id, []),
                created_at=comment.created_at,
                edited_at=comment.edited_at,
            )
        )

    return PublicShareCommentListResponse(items=items)


def _lookup_name_by_uuid_str(mapping: Mapping[str, str], raw_val: object) -> str | None:
    if raw_val is None:
        return None
    s = str(raw_val)
    return mapping.get(s)


def _scrub_history_str(
    val: object,
    *,
    policy: PublicShareMetadataPolicy,
) -> str | None:
    """Scrub secrets, emails, and disabled attachment URIs from a history string value."""
    if val is None or not isinstance(val, str):
        return None
    cleaned = scrub_text(val) if val else val
    if cleaned:
        cleaned = _RE_EMAIL_ADDR.sub("[REDACTED:EMAIL]", cleaned)
    if not policy.show_attachments and cleaned:
        cleaned = strip_inline_attachments(cleaned)
        cleaned = _strip_http_attachment_urls(cleaned)
    return cleaned


def _scrub_history_payload(
    summary_fields: dict[str, Any],
    *,
    policy: PublicShareMetadataPolicy,
) -> dict[str, str | list[str] | None]:
    """Run scrub_text, email redaction, and attachment stripping across history payloads."""
    out: dict[str, str | list[str] | None] = {}
    for k, v in summary_fields.items():
        if v is None:
            out[k] = None
        elif isinstance(v, str):
            out[k] = _scrub_history_str(v, policy=policy)
        elif isinstance(v, list):
            out[k] = [
                cleaned
                for item in v
                if (cleaned := _scrub_history_str(item, policy=policy)) is not None
            ]
    return out


def _sanitize_history_record(  # noqa: C901, PLR0911, PLR0912, PLR0913
    rec: ActivityRecord,
    *,
    issue_key: str,
    policy: PublicShareMetadataPolicy,
    cycles_enabled: bool,
    state_names: Mapping[str, str],
    priority_names: Mapping[str, str],
    label_names: Mapping[str, str],
    cycle_names: Mapping[str, str],
    principal_names: Mapping[str, str],
) -> tuple[str, dict[str, str | list[str] | None]] | None:
    """Filter and scrub an ActivityRecord against the positive public allowlist."""
    ev = rec.event_type
    payload: dict[str, Any] = dict(rec.payload) if rec.payload else {}

    def _finish(
        event_type: str, fields: dict[str, Any]
    ) -> tuple[str, dict[str, str | list[str] | None]]:
        return event_type, _scrub_history_payload(fields, policy=policy)

    if ev == "ISSUE_CREATED":
        return _finish("ISSUE_CREATED", {"key": issue_key})

    if ev in ("ISSUE_STATE_CHANGED", "STATE_CHANGED"):
        from_name = (
            (
                payload.get("from_state_name")
                if isinstance(payload.get("from_state_name"), str)
                else None
            )
            or _lookup_name_by_uuid_str(state_names, payload.get("from_state_id"))
            or _lookup_name_by_uuid_str(state_names, payload.get("old"))
        )
        to_name = (
            (
                payload.get("to_state_name")
                if isinstance(payload.get("to_state_name"), str)
                else None
            )
            or _lookup_name_by_uuid_str(state_names, payload.get("to_state_id"))
            or _lookup_name_by_uuid_str(state_names, payload.get("new"))
        )
        return _finish("STATE_CHANGED", {"from_state": from_name, "to_state": to_name})

    if ev == "PRIORITY_CHANGED":
        from_p = (
            (
                payload.get("from_priority")
                if isinstance(payload.get("from_priority"), str)
                else None
            )
            or _lookup_name_by_uuid_str(priority_names, payload.get("from_priority_id"))
            or _lookup_name_by_uuid_str(priority_names, payload.get("old"))
        )
        to_p = (
            (payload.get("to_priority") if isinstance(payload.get("to_priority"), str) else None)
            or _lookup_name_by_uuid_str(priority_names, payload.get("to_priority_id"))
            or _lookup_name_by_uuid_str(priority_names, payload.get("new"))
        )
        return _finish("PRIORITY_CHANGED", {"from_priority": from_p, "to_priority": to_p})

    if ev == "ISSUE_FIELD_CHANGED":
        field = str(payload.get("field", ""))
        if field not in _ALLOWED_FIELD_CHANGE_KEYS:
            return None
        if field in ("priority_id", "priority"):
            from_p = _lookup_name_by_uuid_str(priority_names, payload.get("old"))
            to_p = _lookup_name_by_uuid_str(priority_names, payload.get("new"))
            return _finish("PRIORITY_CHANGED", {"from_priority": from_p, "to_priority": to_p})
        from_s = _lookup_name_by_uuid_str(state_names, payload.get("old"))
        to_s = _lookup_name_by_uuid_str(state_names, payload.get("new"))
        return _finish("STATE_CHANGED", {"from_state": from_s, "to_state": to_s})

    if ev in ("ISSUE_LABELS_CHANGED", "LABEL_ADDED", "LABEL_REMOVED"):
        added_raw = payload.get("added")
        removed_raw = payload.get("removed")
        added = [
            label_names[str(x)]
            for x in (added_raw if isinstance(added_raw, list) else [])
            if str(x) in label_names
        ]
        removed = [
            label_names[str(x)]
            for x in (removed_raw if isinstance(removed_raw, list) else [])
            if str(x) in label_names
        ]
        if ev == "LABEL_ADDED":
            single = _lookup_name_by_uuid_str(label_names, payload.get("label_id"))
            if single and single not in added:
                added.append(single)
            return _finish("LABEL_ADDED", {"added": added})
        if ev == "LABEL_REMOVED":
            single = _lookup_name_by_uuid_str(label_names, payload.get("label_id"))
            if single and single not in removed:
                removed.append(single)
            return _finish("LABEL_REMOVED", {"removed": removed})
        if added and not removed:
            return _finish("LABEL_ADDED", {"added": added})
        if removed and not added:
            return _finish("LABEL_REMOVED", {"removed": removed})
        return _finish("LABEL_ADDED", {"added": added, "removed": removed})

    if ev == "ISSUE_CYCLE_CHANGED":
        if not cycles_enabled:
            return None
        from_c = _lookup_name_by_uuid_str(
            cycle_names, payload.get("from_cycle_id") or payload.get("old")
        )
        to_c = _lookup_name_by_uuid_str(
            cycle_names, payload.get("to_cycle_id") or payload.get("new")
        )
        return _finish("ISSUE_CYCLE_CHANGED", {"from_cycle": from_c, "to_cycle": to_c})

    if ev in ("ASSIGNEE_ADDED", "ASSIGNEE_REMOVED"):
        if not policy.show_assignees:
            return None
        free_text = payload.get("free_text_assignee")
        disp_val = payload.get("display_name")
        assignee_name = (
            _lookup_name_by_uuid_str(principal_names, payload.get("principal_id"))
            or (free_text if isinstance(free_text, str) else None)
            or (disp_val if isinstance(disp_val, str) else None)
        )
        return _finish(ev, {"assignee_display_name": assignee_name})

    return None


async def _load_history_cycle_names(
    bundle: PublicShareSessionBundle,
    act_rows: list[ActivityRecord],
) -> dict[str, str]:
    """Resolve non-deleted cycle names referenced by issue history rows."""
    needed_cids: set[uuid.UUID] = set()
    for rec in act_rows:
        if rec.event_type != "ISSUE_CYCLE_CHANGED" or not rec.payload:
            continue
        for key in ("from_cycle_id", "to_cycle_id", "old", "new"):
            raw_cid = rec.payload.get(key)
            if not raw_cid:
                continue
            try:
                needed_cids.add(uuid.UUID(str(raw_cid)))
            except ValueError:
                continue
    if not needed_cids:
        return {}
    c_rows = (
        await bundle.session.execute(
            select(Cycle.id, Cycle.name)
            .join(ObjectRecord, ObjectRecord.id == Cycle.id)
            .where(
                Cycle.project_id == bundle.project.id,
                Cycle.id.in_(needed_cids),
                ObjectRecord.deleted_at.is_(None),
                ObjectRecord.archived_at.is_(None),
            )
        )
    ).all()
    return {str(cid): str(cname) for cid, cname in c_rows}


async def _load_history_principal_names(
    bundle: PublicShareSessionBundle,
    act_rows: list[ActivityRecord],
) -> dict[str, str]:
    """Resolve display names for principals referenced in public issue history."""
    needed_pids: set[uuid.UUID] = {r.actor_id for r in act_rows if r.actor_id is not None}
    for rec in act_rows:
        if rec.payload and rec.payload.get("principal_id"):
            try:
                needed_pids.add(uuid.UUID(str(rec.payload["principal_id"])))
            except ValueError:
                continue
    if not needed_pids:
        return {}
    p_rows = (
        await bundle.session.execute(
            select(Principal.id, Principal.display_name).where(Principal.id.in_(needed_pids))
        )
    ).all()
    return {str(pid): str(dname) for pid, dname in p_rows}


async def list_public_issue_history(
    bundle: PublicShareSessionBundle,
    issue_key: str,
    *,
    limit: int = PUBLIC_SHARE_LIST_DEFAULT_LIMIT,
    offset: int = 0,
) -> PublicShareHistoryListResponse:
    """List allowlisted scrubbed history events for a public issue (404 if show_history=False)."""
    _require_issues_access(bundle)
    limit, offset = _validate_list_pagination(limit, offset)
    policy = bundle.share.metadata_policy
    if not policy.show_history:
        public_not_found()

    iss, obj = await _resolve_public_issue_or_404(bundle, issue_key)
    allowed_types = set(_BASE_PUBLIC_HISTORY_EVENTS)
    if policy.show_assignees:
        allowed_types |= _ASSIGNEE_PUBLIC_HISTORY_EVENTS

    act_rows = list(
        (
            await bundle.session.execute(
                select(ActivityRecord)
                .where(
                    ActivityRecord.object_id == iss.id,
                    ActivityRecord.event_type.in_(allowed_types),
                    ActivityRecord.encryption_ver == 0,
                )
                .order_by(ActivityRecord.recorded_at.asc(), ActivityRecord.chain_seq.asc())
                .limit(limit)
                .offset(offset)
            )
        )
        .scalars()
        .all()
    )

    state_dtos, priority_dtos, label_dtos = await _load_project_taxonomies(
        bundle.session, bundle.project.id
    )
    state_names = {str(s.id): s.name for s in state_dtos}
    priority_names = {str(p.id): p.label for p in priority_dtos}
    label_names = {str(lbl.id): lbl.name for lbl in label_dtos}

    cycles_enabled = "cycles" in bundle.effective_views
    cycle_names = (
        await _load_history_cycle_names(bundle, act_rows) if cycles_enabled and act_rows else {}
    )

    principal_names = (
        await _load_history_principal_names(bundle, act_rows)
        if policy.show_assignees and act_rows
        else {}
    )

    items: list[PublicShareHistoryItem] = []
    for rec in act_rows:
        sanitized = _sanitize_history_record(
            rec,
            issue_key=obj.canonical_key,
            policy=policy,
            cycles_enabled=cycles_enabled,
            state_names=state_names,
            priority_names=priority_names,
            label_names=label_names,
            cycle_names=cycle_names,
            principal_names=principal_names,
        )
        if sanitized is None:
            continue
        norm_event_type, summary_fields = sanitized
        actor_name = REDACTED_ACTOR_NAME
        if policy.show_assignees and rec.actor_id is not None:
            raw_actor = principal_names.get(str(rec.actor_id), REDACTED_ACTOR_NAME)
            actor_name = _scrub_history_str(raw_actor, policy=policy) or REDACTED_ACTOR_NAME

        items.append(
            PublicShareHistoryItem(
                id=rec.id,
                event_type=norm_event_type,
                actor_display_name=actor_name,
                summary_fields=summary_fields,
                recorded_at=rec.recorded_at,
            )
        )

    return PublicShareHistoryListResponse(items=items)


async def list_public_cycles(
    bundle: PublicShareSessionBundle,
    *,
    limit: int = PUBLIC_SHARE_LIST_DEFAULT_LIMIT,
    offset: int = 0,
) -> PublicShareCycleListResponse:
    """List RLS-visible, non-deleted project cycles when cycles view is enabled."""
    _require_view_enabled(bundle, "cycles")
    limit, offset = _validate_list_pagination(limit, offset)

    cycles = list(
        (
            await bundle.session.execute(
                select(Cycle)
                .join(ObjectRecord, ObjectRecord.id == Cycle.id)
                .where(
                    Cycle.project_id == bundle.project.id,
                    ObjectRecord.deleted_at.is_(None),
                    ObjectRecord.archived_at.is_(None),
                )
                .order_by(Cycle.start_date.asc().nulls_last(), Cycle.name.asc(), Cycle.id.asc())
                .limit(limit)
                .offset(offset)
            )
        )
        .scalars()
        .all()
    )

    counts: dict[uuid.UUID, tuple[int, int]] = {}
    if cycles:
        cycle_ids = [c.id for c in cycles]
        count_rows = (
            await bundle.session.execute(
                select(
                    Issue.cycle_id,
                    func.count(Issue.id),
                    func.count(Issue.id).filter(WorkflowState.state_group == "completed"),
                )
                .join(ObjectRecord, ObjectRecord.id == Issue.id)
                .join(WorkflowState, WorkflowState.id == Issue.state_id)
                .where(
                    Issue.cycle_id.in_(cycle_ids),
                    ObjectRecord.deleted_at.is_(None),
                    ObjectRecord.archived_at.is_(None),
                )
                .group_by(Issue.cycle_id)
            )
        ).all()
        counts = {
            cid: (int(total_cnt), int(done_cnt))
            for cid, total_cnt, done_cnt in count_rows
            if cid is not None
        }

    return PublicShareCycleListResponse(
        items=[
            PublicShareCycle(
                id=c.id,
                name=c.name,
                status=c.status,
                start_date=c.start_date,
                end_date=c.end_date,
                issue_count=counts.get(c.id, (0, 0))[0],
                completed_count=counts.get(c.id, (0, 0))[1],
            )
            for c in cycles
        ]
    )


async def list_public_modules(
    bundle: PublicShareSessionBundle,
    *,
    limit: int = PUBLIC_SHARE_LIST_DEFAULT_LIMIT,
    offset: int = 0,
) -> PublicShareModuleListResponse:
    """List RLS-visible, non-deleted project modules when modules view is enabled."""
    _require_view_enabled(bundle, "modules")
    limit, offset = _validate_list_pagination(limit, offset)
    policy = bundle.share.metadata_policy

    mod_rows = (
        await bundle.session.execute(
            select(Module, Principal.display_name)
            .join(ObjectRecord, ObjectRecord.id == Module.id)
            .outerjoin(Principal, Principal.id == Module.lead_principal_id)
            .where(
                Module.project_id == bundle.project.id,
                ObjectRecord.deleted_at.is_(None),
                ObjectRecord.archived_at.is_(None),
            )
            .order_by(Module.name.asc(), Module.id.asc())
            .limit(limit)
            .offset(offset)
        )
    ).all()

    counts: dict[uuid.UUID, tuple[int, int]] = {}
    if mod_rows:
        mod_ids = [r[0].id for r in mod_rows]
        count_rows = (
            await bundle.session.execute(
                select(
                    IssueModule.module_id,
                    func.count(IssueModule.issue_id),
                    func.count(IssueModule.issue_id).filter(
                        WorkflowState.state_group == "completed"
                    ),
                )
                .join(Issue, Issue.id == IssueModule.issue_id)
                .join(ObjectRecord, ObjectRecord.id == Issue.id)
                .join(WorkflowState, WorkflowState.id == Issue.state_id)
                .where(
                    IssueModule.module_id.in_(mod_ids),
                    ObjectRecord.deleted_at.is_(None),
                    ObjectRecord.archived_at.is_(None),
                )
                .group_by(IssueModule.module_id)
            )
        ).all()
        counts = {mid: (int(total_cnt), int(done_cnt)) for mid, total_cnt, done_cnt in count_rows}

    items: list[PublicShareModule] = []
    for mod, lead_disp in mod_rows:
        desc: str | None = None
        if policy.show_descriptions:
            desc = _format_public_markdown(mod.description_markdown or "", policy)
        lead_name: str | None = None
        if mod.lead_principal_id is not None:
            lead_name = (
                (_scrub_history_str(str(lead_disp), policy=policy) or REDACTED_ACTOR_NAME)
                if (policy.show_assignees and lead_disp)
                else REDACTED_ACTOR_NAME
            )
        items.append(
            PublicShareModule(
                id=mod.id,
                name=mod.name,
                status=mod.status,
                description_markdown=desc,
                lead_display_name=lead_name,
                start_date=mod.start_date,
                target_date=mod.target_date,
                issue_count=counts.get(mod.id, (0, 0))[0],
                completed_count=counts.get(mod.id, (0, 0))[1],
            )
        )

    return PublicShareModuleListResponse(items=items)


async def list_public_docs(
    bundle: PublicShareSessionBundle,
    *,
    limit: int = PUBLIC_SHARE_DOCS_DEFAULT_LIMIT,
    offset: int = 0,
) -> PublicShareDocListResponse:
    """List RLS-visible, non-deleted project docs and their pages when project_docs is enabled."""
    _require_view_enabled(bundle, "project_docs")
    limit, offset = _validate_list_pagination(limit, offset, max_limit=PUBLIC_SHARE_DOCS_MAX_LIMIT)
    policy = bundle.share.metadata_policy

    doc_rows = (
        await bundle.session.execute(
            select(Doc, ObjectRecord.updated_at)
            .join(ObjectRecord, ObjectRecord.id == Doc.id)
            .where(
                Doc.project_id == bundle.project.id,
                ObjectRecord.deleted_at.is_(None),
                ObjectRecord.archived_at.is_(None),
            )
            .order_by(Doc.title.asc(), Doc.id.asc())
            .limit(limit)
            .offset(offset)
        )
    ).all()

    pages_by_doc: dict[uuid.UUID, list[PublicSharePage]] = {}
    if doc_rows:
        doc_ids = [r[0].id for r in doc_rows]
        page_rows = (
            await bundle.session.execute(
                select(Page, ObjectRecord.updated_at)
                .join(ObjectRecord, ObjectRecord.id == Page.id)
                .where(
                    Page.doc_id.in_(doc_ids),
                    ObjectRecord.deleted_at.is_(None),
                    ObjectRecord.archived_at.is_(None),
                )
                .order_by(Page.sort_rank.asc(), Page.title.asc(), Page.id.asc())
                .limit(PUBLIC_SHARE_DOC_PAGES_MAX_PER_REQUEST)
            )
        ).all()
        for pg, pg_updated in page_rows:
            pages_by_doc.setdefault(pg.doc_id, []).append(
                PublicSharePage(
                    id=pg.id,
                    parent_page_id=pg.parent_page_id,
                    title=pg.title,
                    body_markdown=_format_public_markdown(pg.body_markdown or "", policy),
                    sort_rank=pg.sort_rank,
                    updated_at=pg_updated,
                )
            )

    return PublicShareDocListResponse(
        items=[
            PublicShareDoc(
                id=doc.id,
                title=doc.title,
                body_markdown=_format_public_markdown(doc.body_markdown or "", policy),
                pages=pages_by_doc.get(doc.id, []),
                updated_at=doc_updated,
            )
            for doc, doc_updated in doc_rows
        ]
    )


async def list_public_stickies(
    bundle: PublicShareSessionBundle,
    *,
    limit: int = PUBLIC_SHARE_LIST_DEFAULT_LIMIT,
    offset: int = 0,
) -> PublicShareStickyListResponse:
    """List RLS-visible, non-deleted project stickies when project_stickies is enabled."""
    _require_view_enabled(bundle, "project_stickies")
    limit, offset = _validate_list_pagination(limit, offset)
    policy = bundle.share.metadata_policy

    sticky_rows = (
        await bundle.session.execute(
            select(Sticky, ObjectRecord.display_title, ObjectRecord.updated_at)
            .join(ObjectRecord, ObjectRecord.id == Sticky.id)
            .where(
                Sticky.project_id == bundle.project.id,
                ObjectRecord.deleted_at.is_(None),
                ObjectRecord.archived_at.is_(None),
            )
            .order_by(Sticky.sort_rank.asc(), ObjectRecord.created_at.asc(), Sticky.id.asc())
            .limit(limit)
            .offset(offset)
        )
    ).all()

    return PublicShareStickyListResponse(
        items=[
            PublicShareSticky(
                id=stk.id,
                title=str(disp_title),
                body_markdown=_format_public_markdown(stk.body_markdown or "", policy),
                color_token=stk.color_token,
                sort_rank=stk.sort_rank,
                updated_at=stk_updated,
            )
            for stk, disp_title, stk_updated in sticky_rows
        ]
    )


_ALLOWED_PUBLIC_VIEW_VISIBILITIES: Final[tuple[str, ...]] = ("project",)
_ALLOWED_PUBLIC_STATE_GROUPS: Final[frozenset[PublicShareStateGroup]] = frozenset(
    {"backlog", "unstarted", "started", "completed", "cancelled"}
)
_BASE_PUBLIC_GROUP_AXES: Final[frozenset[str]] = frozenset(
    {"none", "state", "priority", "label", "project"}
)
_BASE_PUBLIC_DISPLAY_COLUMNS: Final[frozenset[PublicShareSavedViewColumn]] = frozenset(
    {
        "key",
        "summary",
        "state",
        "priority",
        "labels",
        "start_date",
        "due_date",
        "created_at",
        "updated_at",
    }
)


def _coerce_uuid_list(raw: object, *, max_items: int = 50) -> list[uuid.UUID]:
    """Safely extract valid UUID values from untrusted filter array payloads."""
    if not isinstance(raw, list):
        return []
    out: list[uuid.UUID] = []
    for item in raw[:max_items]:
        try:
            out.append(uuid.UUID(str(item)))
        except (ValueError, TypeError):
            continue
    return out


def _coerce_str_bound(raw: object, *, max_len: int) -> str | None:
    """Safely extract a bounded string value or return None."""
    if not isinstance(raw, str):
        return None
    stripped = raw[:max_len]
    return stripped or None


def _sanitize_public_group_axis(
    axis: str | None,
    *,
    policy: PublicShareMetadataPolicy,
    effective_views: tuple[PublicShareViewKey, ...],
) -> str | None:
    """Allowlist grouping axes according to share metadata policy and enabled views."""
    if not isinstance(axis, str):
        return None
    allowed = set(_BASE_PUBLIC_GROUP_AXES)
    if policy.show_assignees:
        allowed.add("assignee")
    if "cycles" in effective_views:
        allowed.add("cycle")
    if "modules" in effective_views:
        allowed.add("module")
    return axis if axis in allowed else None


def _sanitize_public_view_filters(  # noqa: PLR0913
    raw_filters: object,
    raw_display: object,
    *,
    effective_views: tuple[PublicShareViewKey, ...],
    policy: PublicShareMetadataPolicy | None = None,
    allowed_state_ids: frozenset[uuid.UUID] = frozenset(),
    allowed_priority_ids: frozenset[uuid.UUID] = frozenset(),
    allowed_label_ids: frozenset[uuid.UUID] = frozenset(),
    allowed_cycle_ids: frozenset[uuid.UUID] = frozenset(),
    allowed_module_ids: frozenset[uuid.UUID] = frozenset(),
) -> PublicShareSavedViewFilters:
    """Scrub saved-view filters against strict positive allowlists and project UUID sets."""
    merged: dict[str, Any] = {}
    if isinstance(raw_display, dict) and isinstance(raw_display.get("full_filters"), dict):
        merged.update(raw_display["full_filters"])
    if isinstance(raw_filters, dict):
        merged.update(raw_filters)

    raw_groups = merged.get("state_groups")
    state_groups: list[PublicShareStateGroup] = (
        [g for g in raw_groups[:50] if isinstance(g, str) and g in _ALLOWED_PUBLIC_STATE_GROUPS]
        if isinstance(raw_groups, list)
        else []
    )

    raw_label_match = merged.get("label_match")
    label_match: Literal["any", "all"] | None = (
        cast("Literal['any', 'all']", raw_label_match)
        if raw_label_match in ("any", "all")
        else None
    )
    overdue_val = merged.get("overdue_only")
    blocked_val = merged.get("blocked")
    raw_search = _coerce_str_bound(merged.get("search_query"), max_len=200)
    search_query: str | None = raw_search
    if raw_search is not None:
        cleaned_q = scrub_text(raw_search)
        cleaned_q = _RE_EMAIL_ADDR.sub("[REDACTED:EMAIL]", cleaned_q)
        if policy is not None and not policy.show_attachments:
            cleaned_q = strip_inline_attachments(cleaned_q)
        search_query = cleaned_q[:200] or None

    return PublicShareSavedViewFilters(
        state_ids=[u for u in _coerce_uuid_list(merged.get("state_ids")) if u in allowed_state_ids],
        state_groups=state_groups,
        priority_ids=[
            u for u in _coerce_uuid_list(merged.get("priority_ids")) if u in allowed_priority_ids
        ],
        label_ids=[u for u in _coerce_uuid_list(merged.get("label_ids")) if u in allowed_label_ids],
        label_match=label_match,
        cycle_ids=(
            [u for u in _coerce_uuid_list(merged.get("cycle_ids")) if u in allowed_cycle_ids]
            if "cycles" in effective_views
            else []
        ),
        module_ids=(
            [u for u in _coerce_uuid_list(merged.get("module_ids")) if u in allowed_module_ids]
            if "modules" in effective_views
            else []
        ),
        start_date=_coerce_str_bound(merged.get("start_date"), max_len=64),
        due_date=_coerce_str_bound(merged.get("due_date"), max_len=64),
        start_date_from=_coerce_str_bound(merged.get("start_date_from"), max_len=64),
        start_date_to=_coerce_str_bound(merged.get("start_date_to"), max_len=64),
        due_date_from=_coerce_str_bound(merged.get("due_date_from"), max_len=64),
        due_date_to=_coerce_str_bound(merged.get("due_date_to"), max_len=64),
        overdue_only=overdue_val if isinstance(overdue_val, bool) else None,
        blocked=blocked_val if isinstance(blocked_val, bool) else None,
        search_query=search_query,
    )


def _sanitize_public_view_display_props(
    raw_display: object,
    *,
    policy: PublicShareMetadataPolicy,
    effective_views: tuple[PublicShareViewKey, ...],
) -> PublicShareSavedViewDisplayProps:
    """Scrub saved-view display properties against strict positive UI allowlist."""
    if not isinstance(raw_display, dict):
        return PublicShareSavedViewDisplayProps()

    def _opt_bool(key: str) -> bool | None:
        val = raw_display.get(key)
        return val if isinstance(val, bool) else None

    allowed_cols: set[PublicShareSavedViewColumn] = set(_BASE_PUBLIC_DISPLAY_COLUMNS)
    if "cycles" in effective_views:
        allowed_cols.add("cycle")
    if "modules" in effective_views:
        allowed_cols.add("modules")
    if policy.show_assignees:
        allowed_cols.add("assignees")

    visible_cols: list[PublicShareSavedViewColumn] | None = None
    raw_cols = raw_display.get("visible_columns")
    if isinstance(raw_cols, list):
        visible_cols = [
            col for col in raw_cols[:32] if isinstance(col, str) and col in allowed_cols
        ]

    return PublicShareSavedViewDisplayProps(
        show_empty_groups=_opt_bool("show_empty_groups"),
        compact_mode=_opt_bool("compact_mode"),
        show_labels=_opt_bool("show_labels"),
        show_priority=_opt_bool("show_priority"),
        show_due_date=_opt_bool("show_due_date"),
        show_start_date=_opt_bool("show_start_date"),
        show_cycle=_opt_bool("show_cycle") if "cycles" in effective_views else None,
        show_module=_opt_bool("show_module") if "modules" in effective_views else None,
        show_assignees=_opt_bool("show_assignees") if policy.show_assignees else None,
        show_sub_issues=_opt_bool("show_sub_issues"),
        visible_columns=visible_cols,
    )


async def list_public_views(
    bundle: PublicShareSessionBundle,
    *,
    limit: int = PUBLIC_SHARE_LIST_DEFAULT_LIMIT,
    offset: int = 0,
) -> PublicShareSavedViewListResponse:
    """List RLS-visible, non-deleted, non-archived project-scoped saved views."""
    _require_view_enabled(bundle, "saved_views")
    limit, offset = _validate_list_pagination(limit, offset)
    policy = bundle.share.metadata_policy

    view_rows = list(
        (
            await bundle.session.execute(
                select(View)
                .join(ObjectRecord, ObjectRecord.id == View.id)
                .where(
                    View.workspace_id == bundle.share.workspace_id,
                    View.project_id == bundle.project.id,
                    ObjectRecord.project_id == bundle.project.id,
                    View.visibility.in_(_ALLOWED_PUBLIC_VIEW_VISIBILITIES),
                    ObjectRecord.deleted_at.is_(None),
                    ObjectRecord.archived_at.is_(None),
                )
                .order_by(View.sort_rank.asc(), View.name.asc(), View.id.asc())
                .limit(limit)
                .offset(offset)
            )
        )
        .scalars()
        .all()
    )

    state_dtos, priority_dtos, label_dtos = await _load_project_taxonomies(
        bundle.session, bundle.project.id
    )
    allowed_state_ids = frozenset(s.id for s in state_dtos)
    allowed_priority_ids = frozenset(p.id for p in priority_dtos)
    allowed_label_ids = frozenset(lbl.id for lbl in label_dtos)

    allowed_cycle_ids: frozenset[uuid.UUID] = frozenset()
    if view_rows and "cycles" in bundle.effective_views:
        cycle_id_rows = (
            await bundle.session.execute(
                select(Cycle.id)
                .join(ObjectRecord, ObjectRecord.id == Cycle.id)
                .where(
                    Cycle.project_id == bundle.project.id,
                    ObjectRecord.project_id == bundle.project.id,
                    ObjectRecord.deleted_at.is_(None),
                    ObjectRecord.archived_at.is_(None),
                )
            )
        ).scalars()
        allowed_cycle_ids = frozenset(cycle_id_rows)

    allowed_module_ids: frozenset[uuid.UUID] = frozenset()
    if view_rows and "modules" in bundle.effective_views:
        module_id_rows = (
            await bundle.session.execute(
                select(Module.id)
                .join(ObjectRecord, ObjectRecord.id == Module.id)
                .where(
                    Module.project_id == bundle.project.id,
                    ObjectRecord.project_id == bundle.project.id,
                    ObjectRecord.deleted_at.is_(None),
                    ObjectRecord.archived_at.is_(None),
                )
            )
        ).scalars()
        allowed_module_ids = frozenset(module_id_rows)

    items: list[PublicShareSavedView] = []
    for vw in view_rows:
        summary_md: str | None = None
        if policy.show_descriptions and vw.summary_markdown:
            summary_md = _format_public_markdown(vw.summary_markdown, policy)
        items.append(
            PublicShareSavedView(
                id=vw.id,
                name=vw.name,
                summary_markdown=summary_md,
                layout=str(vw.layout.value if hasattr(vw.layout, "value") else vw.layout),
                group_by=_sanitize_public_group_axis(
                    vw.group_by, policy=policy, effective_views=bundle.effective_views
                ),
                sub_group_by=_sanitize_public_group_axis(
                    vw.sub_group_by, policy=policy, effective_views=bundle.effective_views
                ),
                filters=_sanitize_public_view_filters(
                    vw.filters_json,
                    vw.display_props_json,
                    effective_views=bundle.effective_views,
                    policy=policy,
                    allowed_state_ids=allowed_state_ids,
                    allowed_priority_ids=allowed_priority_ids,
                    allowed_label_ids=allowed_label_ids,
                    allowed_cycle_ids=allowed_cycle_ids,
                    allowed_module_ids=allowed_module_ids,
                ),
                display_props=_sanitize_public_view_display_props(
                    vw.display_props_json,
                    policy=policy,
                    effective_views=bundle.effective_views,
                ),
                sort_rank=vw.sort_rank,
            )
        )

    return PublicShareSavedViewListResponse(items=items)


def _validate_public_analytics_params(
    *,
    window_days: int,
    horizon_days: int,
    target_items: int,
    trials: int,
) -> None:
    """Validate public analytics simulation parameters fail-closed (SEC-PUBSHR-001)."""
    checks = (
        ("window_days", window_days, 1, 366),
        ("horizon_days", horizon_days, 1, 366),
        ("target_items", target_items, 1, 10_000),
        (
            "trials",
            trials,
            PUBLIC_SHARE_ANALYTICS_MIN_TRIALS,
            PUBLIC_SHARE_ANALYTICS_MAX_TRIALS,
        ),
    )
    for name, val, lo, hi in checks:
        val_obj: object = val
        if isinstance(val_obj, bool) or not isinstance(val_obj, int) or not (lo <= val_obj <= hi):
            raise ProblemException(
                code="INVALID_PARAMETER",
                status=422,
                title="Invalid Parameter",
                detail=f"{name} must be between {lo} and {hi}",
                headers=dict(PUBLIC_SHARE_HEADERS),
            )


_REDACTED_ANALYTICS_TITLE: Final[str] = "Redacted"


def _build_public_analytics_policy_hash(
    *,
    policy: PublicShareMetadataPolicy,
    effective_views: tuple[PublicShareViewKey, ...],
    issue_views_enabled: bool,
) -> str:
    """Compute deterministic SHA-256 digest of share metadata policy and effective views."""
    canonical = json.dumps(
        {
            "metadata_policy": policy.model_dump(),
            "effective_views": sorted(effective_views),
            "issue_views_enabled": issue_views_enabled,
        },
        sort_keys=True,
        separators=(",", ":"),
    )
    return hashlib.sha256(canonical.encode("utf-8")).hexdigest()


def _prune_public_analytics_cache(now_mono: float) -> None:
    """Evict expired entries from the bounded public analytics cache."""
    expired_keys = [
        k for k, (expires_at, _payload) in _PUBLIC_ANALYTICS_CACHE.items() if expires_at <= now_mono
    ]
    for k in expired_keys:
        _PUBLIC_ANALYTICS_CACHE.pop(k, None)


def _evict_public_analytics_cache_for_insert(workspace_id: Any) -> None:  # noqa: ANN401
    """Enforce per-workspace and global LRU bounds so noisy tenants cannot evict others."""
    ws_keys = [k for k in _PUBLIC_ANALYTICS_CACHE if k and k[0] == workspace_id]
    while len(ws_keys) >= PUBLIC_SHARE_ANALYTICS_CACHE_MAX_ENTRIES_PER_WORKSPACE:
        oldest_ws_key = ws_keys.pop(0)
        _PUBLIC_ANALYTICS_CACHE.pop(oldest_ws_key, None)

    while len(_PUBLIC_ANALYTICS_CACHE) >= PUBLIC_SHARE_ANALYTICS_CACHE_MAX_ENTRIES:
        counts_by_ws: dict[Any, int] = {}
        for k in _PUBLIC_ANALYTICS_CACHE:
            tenant = k[0] if k else k
            counts_by_ws[tenant] = counts_by_ws.get(tenant, 0) + 1
        heaviest_tenant = max(counts_by_ws, key=lambda t: counts_by_ws[t])
        evict_key = next(
            k for k in _PUBLIC_ANALYTICS_CACHE if (k[0] if k else k) == heaviest_tenant
        )
        _PUBLIC_ANALYTICS_CACHE.pop(evict_key, None)


def _build_public_analytics_items(
    *,
    points: list[Any],
    active_issues: list[Any],
    active_keys: set[str],
    issue_views_enabled: bool,
) -> tuple[list[PublicShareCycleLeadPoint], list[PublicShareAgingWipIssue]]:
    """Build allowlisted analytics points and WIP items, redacting IDs if issue views are off."""
    filtered_points = [pt for pt in points if pt.issue_key in active_keys]
    filtered_wip = [item for item in active_issues if item.issue_key in active_keys]

    if not issue_views_enabled:
        filtered_points.sort(
            key=lambda pt: (pt.completed_at, pt.cycle_time_days, pt.lead_time_days)
        )
        filtered_wip.sort(
            key=lambda item: (
                item.state_name,
                item.age_in_current_state_hours,
                item.total_wip_hours,
                item.state_entered_at,
                item.first_started_at,
            )
        )

    safe_points = [
        PublicShareCycleLeadPoint(
            issue_key=pt.issue_key if issue_views_enabled else f"Completed #{idx}",
            title=pt.title if issue_views_enabled else _REDACTED_ANALYTICS_TITLE,
            completed_at=pt.completed_at,
            cycle_time_days=pt.cycle_time_days,
            lead_time_days=pt.lead_time_days,
        )
        for idx, pt in enumerate(filtered_points, start=1)
    ]
    safe_wip = [
        PublicShareAgingWipIssue(
            issue_key=item.issue_key if issue_views_enabled else f"WIP #{idx}",
            title=item.title if issue_views_enabled else _REDACTED_ANALYTICS_TITLE,
            state_name=item.state_name,
            state_color_hex=item.state_color_hex,
            age_in_current_state_hours=item.age_in_current_state_hours,
            total_wip_hours=item.total_wip_hours,
            state_entered_at=item.state_entered_at,
            first_started_at=item.first_started_at,
        )
        for idx, item in enumerate(filtered_wip, start=1)
    ]
    return safe_points, safe_wip


async def get_public_analytics(  # noqa: PLR0913
    bundle: PublicShareSessionBundle,
    *,
    window_days: int = 90,
    horizon_days: int = 14,
    target_items: int = 20,
    trials: int = PUBLIC_SHARE_ANALYTICS_DEFAULT_TRIALS,
    seed: int | None = None,
) -> PublicShareAnalyticsResponse:
    """Compute allowlisted flow telemetry metrics when analytics view is enabled."""
    _require_view_enabled(bundle, "analytics")
    _validate_public_analytics_params(
        window_days=window_days,
        horizon_days=horizon_days,
        target_items=target_items,
        trials=trials,
    )
    # Only expose per-issue identifiers when an issue-bearing view is also effective.
    issue_views_enabled = bool(ISSUE_BEARING_VIEW_KEYS & set(bundle.effective_views))

    now_mono = time.monotonic()
    _prune_public_analytics_cache(now_mono)
    policy_hash = _build_public_analytics_policy_hash(
        policy=bundle.share.metadata_policy,
        effective_views=bundle.effective_views,
        issue_views_enabled=issue_views_enabled,
    )
    query_params = (window_days, horizon_days, target_items, trials, seed)
    cache_key = (
        bundle.share.workspace_id,
        bundle.project.id,
        bundle.share.id,
        policy_hash,
        query_params,
    )
    cached = _PUBLIC_ANALYTICS_CACHE.get(cache_key)
    if cached is not None and cached[0] > now_mono:
        _PUBLIC_ANALYTICS_CACHE.move_to_end(cache_key)
        return cached[1].model_copy(deep=True)

    metrics = await compute_project_flow_metrics(
        session=bundle.session,
        project_id=bundle.project.id,
        window_days=window_days,
        horizon_days=horizon_days,
        target_items=target_items,
        seed=seed,
        trials=trials,
    )

    candidate_keys = {pt.issue_key for pt in metrics.cycle_lead_time.points} | {
        ai.issue_key for ai in metrics.aging_wip.active_issues
    }
    active_keys: set[str] = set()
    if candidate_keys:
        active_keys = {
            str(k)
            for (k,) in (
                await bundle.session.execute(
                    select(ObjectRecord.canonical_key)
                    .join(Issue, Issue.id == ObjectRecord.id)
                    .where(
                        Issue.project_id == bundle.project.id,
                        ObjectRecord.deleted_at.is_(None),
                        ObjectRecord.archived_at.is_(None),
                        ObjectRecord.canonical_key.in_(candidate_keys),
                    )
                )
            ).all()
        }

    safe_points, safe_wip = _build_public_analytics_items(
        points=metrics.cycle_lead_time.points,
        active_issues=metrics.aging_wip.active_issues,
        active_keys=active_keys,
        issue_views_enabled=issue_views_enabled,
    )

    result = PublicShareAnalyticsResponse(
        project_key=metrics.project_key,
        window_days=metrics.window_days,
        cfd=metrics.cfd,
        cycle_lead_time=PublicShareCycleLeadMetrics(
            points=safe_points,
            cycle_time_percentiles=metrics.cycle_lead_time.cycle_time_percentiles,
            lead_time_percentiles=metrics.cycle_lead_time.lead_time_percentiles,
            total_completed_in_window=len(safe_points),
        ),
        aging_wip=PublicShareAgingWipMetrics(
            active_issues=safe_wip,
            column_thresholds=metrics.aging_wip.column_thresholds,
            total_active_wip=len(safe_wip),
        ),
        monte_carlo=metrics.monte_carlo,
    )
    _evict_public_analytics_cache_for_insert(bundle.share.workspace_id)
    _PUBLIC_ANALYTICS_CACHE[cache_key] = (
        time.monotonic() + PUBLIC_SHARE_ANALYTICS_CACHE_TTL_SECONDS,
        result.model_copy(deep=True),
    )
    return result


async def _has_live_attachment_source(
    session: AsyncSession,
    project_id: uuid.UUID,
    refs_by_type: Mapping[str, list[uuid.UUID]],
) -> bool:
    """Confirm at least one referenced entity ID in refs_by_type is live and readable."""
    surface_queries: dict[str, Any] = {}
    if "issue" in refs_by_type:
        surface_queries["issue"] = (
            select(Issue.id)
            .join(ObjectRecord, ObjectRecord.id == Issue.id)
            .where(
                Issue.id.in_(refs_by_type["issue"]),
                Issue.project_id == project_id,
                ObjectRecord.deleted_at.is_(None),
                ObjectRecord.archived_at.is_(None),
                func.app_has_object_capability(Issue.id, 1).is_(True),
            )
            .limit(1)
        )
    if "issue_comment" in refs_by_type:
        surface_queries["issue_comment"] = (
            select(IssueComment.id)
            .join(Issue, Issue.id == IssueComment.issue_id)
            .join(ObjectRecord, ObjectRecord.id == Issue.id)
            .where(
                IssueComment.id.in_(refs_by_type["issue_comment"]),
                Issue.project_id == project_id,
                ObjectRecord.deleted_at.is_(None),
                ObjectRecord.archived_at.is_(None),
                IssueComment.deleted_at.is_(None),
                func.app_has_object_capability(Issue.id, 1).is_(True),
            )
            .limit(1)
        )
    if "doc" in refs_by_type:
        surface_queries["doc"] = (
            select(Doc.id)
            .join(ObjectRecord, ObjectRecord.id == Doc.id)
            .where(
                Doc.id.in_(refs_by_type["doc"]),
                Doc.project_id == project_id,
                ObjectRecord.deleted_at.is_(None),
                ObjectRecord.archived_at.is_(None),
                func.app_has_object_capability(Doc.id, 1).is_(True),
            )
            .limit(1)
        )
    if "page" in refs_by_type:
        doc_obj = aliased(ObjectRecord)
        page_obj = aliased(ObjectRecord)
        surface_queries["page"] = (
            select(Page.id)
            .join(Doc, Doc.id == Page.doc_id)
            .join(doc_obj, doc_obj.id == Doc.id)
            .join(page_obj, page_obj.id == Page.id)
            .where(
                Page.id.in_(refs_by_type["page"]),
                Doc.project_id == project_id,
                doc_obj.deleted_at.is_(None),
                doc_obj.archived_at.is_(None),
                page_obj.deleted_at.is_(None),
                page_obj.archived_at.is_(None),
                func.app_has_object_capability(Doc.id, 1).is_(True),
                func.app_has_object_capability(Page.id, 1).is_(True),
            )
            .limit(1)
        )
    if "sticky" in refs_by_type:
        surface_queries["sticky"] = (
            select(Sticky.id)
            .join(ObjectRecord, ObjectRecord.id == Sticky.id)
            .where(
                Sticky.id.in_(refs_by_type["sticky"]),
                Sticky.project_id == project_id,
                ObjectRecord.deleted_at.is_(None),
                ObjectRecord.archived_at.is_(None),
                func.app_has_object_capability(Sticky.id, 1).is_(True),
            )
            .limit(1)
        )

    for stmt in surface_queries.values():
        if (await session.execute(stmt)).scalar_one_or_none() is not None:
            return True
    return False


def _text_references_attachment(text_val: str | None, attachment_id: uuid.UUID) -> bool:
    """Return True if text_val holds a normalized reference targeting attachment_id."""
    if not text_val:
        return False
    return attachment_id in extract_attachment_ids(text_val)


def _value_references_attachment(val: object, attachment_id: uuid.UUID) -> bool:
    """Return True if a sanitized custom field value references attachment_id."""
    return attachment_id in extract_attachment_ids(val)


def _any_cf_row_references_attachment(
    cf_rows: Any,  # noqa: ANN401
    policy: PublicShareMetadataPolicy,
    attachment_id: uuid.UUID,
) -> bool:
    """Return True if any non-omitted editable custom field row references attachment_id."""
    for out_fmt, val_json in cf_rows:
        sanitized_val = _sanitize_public_custom_field_value(
            val_json,
            output_format=str(out_fmt),
            policy=policy,
        )
        if sanitized_val is not _OMIT_CUSTOM_FIELD and _value_references_attachment(
            sanitized_val, attachment_id
        ):
            return True
    return False


async def _issue_desc_references_attachment(
    session: AsyncSession,
    project_id: uuid.UUID,
    issue_id: uuid.UUID,
    description_markdown: str | None,
    attachment_id: uuid.UUID,
) -> bool:
    """Return True if an issue's description or indexed issue ref targets attachment_id."""
    if _text_references_attachment(description_markdown, attachment_id):
        return True
    desc_ref = (
        await session.execute(
            select(AttachmentReference.attachment_id)
            .where(
                AttachmentReference.project_id == project_id,
                AttachmentReference.attachment_id == attachment_id,
                AttachmentReference.source_type == "issue",
                AttachmentReference.source_id == issue_id,
            )
            .limit(1)
        )
    ).scalar_one_or_none()
    return desc_ref is not None


async def _issue_comment_references_attachment(
    session: AsyncSession,
    project_id: uuid.UUID,
    issue_id: uuid.UUID,
    attachment_id: uuid.UUID,
) -> bool:
    """Return True if any non-deleted comment on issue_id references attachment_id."""
    comment_ref = (
        await session.execute(
            select(IssueComment.id)
            .join(
                AttachmentReference,
                (AttachmentReference.source_type == "issue_comment")
                & (AttachmentReference.source_id == IssueComment.id),
            )
            .where(
                IssueComment.issue_id == issue_id,
                IssueComment.deleted_at.is_(None),
                AttachmentReference.project_id == project_id,
                AttachmentReference.attachment_id == attachment_id,
            )
            .limit(1)
        )
    ).scalar_one_or_none()
    if comment_ref is not None:
        return True

    comment_bodies = (
        await session.execute(
            select(IssueComment.body_markdown).where(
                IssueComment.issue_id == issue_id,
                IssueComment.deleted_at.is_(None),
            )
        )
    ).scalars()
    return any(_text_references_attachment(body, attachment_id) for body in comment_bodies)


async def _is_issue_bound_attachment_referenced(
    bundle: PublicShareSessionBundle,
    attachment: Attachment,
) -> bool:
    """Verify issue-bound attachment is referenced on an enabled, non-deleted issue surface."""
    session = bundle.session
    project_id = bundle.project.id
    policy = bundle.share.metadata_policy
    issue_id = attachment.issue_id
    if issue_id is None or not (
        policy.show_descriptions or policy.show_comments or policy.show_fields
    ):
        return False

    issue_row = (
        await session.execute(
            select(Issue.id, Issue.description_markdown)
            .join(ObjectRecord, ObjectRecord.id == Issue.id)
            .where(
                Issue.id == issue_id,
                Issue.project_id == project_id,
                ObjectRecord.deleted_at.is_(None),
                ObjectRecord.archived_at.is_(None),
            )
        )
    ).first()
    if issue_row is None:
        return False

    if policy.show_descriptions and await _issue_desc_references_attachment(
        session, project_id, issue_id, issue_row.description_markdown, attachment.id
    ):
        return True

    if policy.show_comments and await _issue_comment_references_attachment(
        session, project_id, issue_id, attachment.id
    ):
        return True

    if not policy.show_fields:
        return False

    cf_rows = (
        await session.execute(
            select(
                CustomFieldDefinition.output_format,
                IssueCustomFieldValue.value_json,
            )
            .join(
                CustomFieldDefinition,
                CustomFieldDefinition.id == IssueCustomFieldValue.field_id,
            )
            .where(
                IssueCustomFieldValue.issue_id == issue_id,
                CustomFieldDefinition.project_id == project_id,
                CustomFieldDefinition.field_kind == "editable",
                CustomFieldDefinition.is_enabled.is_(True),
            )
        )
    ).all()
    return _any_cf_row_references_attachment(cf_rows, policy, attachment.id)


async def _is_unattached_custom_field_referenced(
    session: AsyncSession,
    project_id: uuid.UUID,
    policy: PublicShareMetadataPolicy,
    attachment_id: uuid.UUID,
) -> bool:
    """Verify whether an unattached attachment is referenced in an active issue editable field."""
    cf_rows = (
        await session.execute(
            select(
                CustomFieldDefinition.output_format,
                IssueCustomFieldValue.value_json,
            )
            .join(
                CustomFieldDefinition,
                CustomFieldDefinition.id == IssueCustomFieldValue.field_id,
            )
            .join(Issue, Issue.id == IssueCustomFieldValue.issue_id)
            .join(ObjectRecord, ObjectRecord.id == Issue.id)
            .where(
                Issue.project_id == project_id,
                ObjectRecord.deleted_at.is_(None),
                ObjectRecord.archived_at.is_(None),
                CustomFieldDefinition.project_id == project_id,
                CustomFieldDefinition.field_kind == "editable",
                CustomFieldDefinition.is_enabled.is_(True),
            )
        )
    ).all()
    return _any_cf_row_references_attachment(cf_rows, policy, attachment_id)


def _allowed_unattached_reference_sources(
    bundle: PublicShareSessionBundle,
    *,
    issues_enabled: bool,
) -> list[str]:
    """Build allowlist of AttachmentReference source_types permitted by share views & policy."""
    policy = bundle.share.metadata_policy
    allowed: list[str] = []
    if issues_enabled and policy.show_descriptions:
        allowed.append("issue")
    if issues_enabled and policy.show_comments:
        allowed.append("issue_comment")
    if "project_docs" in bundle.effective_views:
        allowed.extend(("doc", "page"))
    if "project_stickies" in bundle.effective_views:
        allowed.append("sticky")
    return allowed


async def _owner_permitted_on_public_share(
    bundle: PublicShareSessionBundle,
    attachment: Attachment,
    *,
    issues_enabled: bool,
) -> bool:
    """Verify attachment owner is bound, live, unarchived, on an enabled view, and readable."""
    owner_id = attachment.owner_object_id
    owner_type = attachment.owner_object_type
    if owner_id is None or owner_type is None:
        return False

    session = bundle.session
    project_id = bundle.project.id
    effective_views = set(bundle.effective_views)

    if owner_type == ObjectKind.PAGE:
        doc_obj = aliased(ObjectRecord)
        page_obj = aliased(ObjectRecord)
        return bool(
            "project_docs" in effective_views
            and (
                await session.execute(
                    select(Page.id)
                    .join(Doc, Doc.id == Page.doc_id)
                    .join(doc_obj, doc_obj.id == Doc.id)
                    .join(page_obj, page_obj.id == Page.id)
                    .where(
                        Page.id == owner_id,
                        Doc.project_id == project_id,
                        doc_obj.deleted_at.is_(None),
                        doc_obj.archived_at.is_(None),
                        page_obj.deleted_at.is_(None),
                        page_obj.archived_at.is_(None),
                        func.app_has_object_capability(Doc.id, 1).is_(True),
                        func.app_has_object_capability(Page.id, 1).is_(True),
                    )
                    .limit(1)
                )
            ).scalar_one_or_none()
            is not None
        )

    stmt_by_kind: dict[ObjectKind, tuple[bool, Any]] = {
        ObjectKind.ISSUE: (
            issues_enabled,
            select(Issue.id)
            .join(ObjectRecord, ObjectRecord.id == Issue.id)
            .where(
                Issue.id == owner_id,
                Issue.project_id == project_id,
                ObjectRecord.deleted_at.is_(None),
                ObjectRecord.archived_at.is_(None),
                func.app_has_object_capability(Issue.id, 1).is_(True),
            )
            .limit(1),
        ),
        ObjectKind.DOC: (
            "project_docs" in effective_views,
            select(Doc.id)
            .join(ObjectRecord, ObjectRecord.id == Doc.id)
            .where(
                Doc.id == owner_id,
                Doc.project_id == project_id,
                ObjectRecord.deleted_at.is_(None),
                ObjectRecord.archived_at.is_(None),
                func.app_has_object_capability(Doc.id, 1).is_(True),
            )
            .limit(1),
        ),
        ObjectKind.STICKY: (
            "project_stickies" in effective_views,
            select(Sticky.id)
            .join(ObjectRecord, ObjectRecord.id == Sticky.id)
            .where(
                Sticky.id == owner_id,
                Sticky.project_id == project_id,
                ObjectRecord.deleted_at.is_(None),
                ObjectRecord.archived_at.is_(None),
                func.app_has_object_capability(Sticky.id, 1).is_(True),
            )
            .limit(1),
        ),
        ObjectKind.PROJECT: (
            owner_id == project_id,
            select(Project.id)
            .join(ObjectRecord, ObjectRecord.id == Project.id)
            .where(
                Project.id == project_id,
                ObjectRecord.deleted_at.is_(None),
                ObjectRecord.archived_at.is_(None),
                func.app_has_object_capability(Project.id, 1).is_(True),
            )
            .limit(1),
        ),
    }
    entry = stmt_by_kind.get(owner_type)
    if entry is None or not entry[0]:
        return False
    return (await session.execute(entry[1])).scalar_one_or_none() is not None


async def _is_attachment_actively_referenced(
    bundle: PublicShareSessionBundle,
    attachment: Attachment,
) -> bool:
    """Verify attachment owner is bound, readable, unarchived, and actively referenced."""
    session = bundle.session
    project_id = bundle.project.id
    policy = bundle.share.metadata_policy
    issues_enabled = bool(ISSUE_BEARING_VIEW_KEYS & set(bundle.effective_views))

    if not await _owner_permitted_on_public_share(
        bundle, attachment, issues_enabled=issues_enabled
    ):
        return False

    if attachment.owner_object_type == ObjectKind.ISSUE:
        return await _is_issue_bound_attachment_referenced(bundle, attachment)

    # Non-issue bound attachments (doc, page, sticky, legacy project) must be actively referenced
    # on an enabled, live, unarchived, public-share-readable surface.
    allowed_sources = _allowed_unattached_reference_sources(bundle, issues_enabled=issues_enabled)
    if allowed_sources:
        ref_rows = (
            await session.execute(
                select(AttachmentReference.source_type, AttachmentReference.source_id)
                .where(
                    AttachmentReference.project_id == project_id,
                    AttachmentReference.attachment_id == attachment.id,
                    AttachmentReference.source_type.in_(allowed_sources),
                )
                .limit(500)
            )
        ).all()
        if ref_rows:
            refs_by_type: dict[str, list[uuid.UUID]] = {}
            for stype, sid in ref_rows:
                refs_by_type.setdefault(str(stype), []).append(sid)
            if await _has_live_attachment_source(session, project_id, refs_by_type):
                return True

    if issues_enabled and policy.show_fields:
        return await _is_unattached_custom_field_referenced(
            session, project_id, policy, attachment.id
        )

    return False


async def get_public_attachment_or_404(
    bundle: PublicShareSessionBundle,
    attachment_id: uuid.UUID,
) -> Attachment:
    """Resolve an active, project-scoped, actively-referenced attachment or raise 404."""
    if not bundle.share.metadata_policy.show_attachments:
        public_not_found()

    attachment = (
        await bundle.session.execute(
            select(Attachment).where(
                Attachment.id == attachment_id,
                Attachment.project_id == bundle.project.id,
            )
        )
    ).scalar_one_or_none()
    if attachment is None:
        public_not_found()

    if not await _is_attachment_actively_referenced(bundle, attachment):
        public_not_found()

    return attachment
