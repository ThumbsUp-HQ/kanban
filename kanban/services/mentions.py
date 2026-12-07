# Copyright 2026 Kanban Platform Contributors
# Apache-2.0 License. See LICENSE for details.
"""Mention extraction and access-checked mention resolution service (S7.2 8k, S3.4)."""

from __future__ import annotations

import re
import uuid  # noqa: TC003  # Runtime import required for Pydantic / type annotations
from collections import defaultdict
from dataclasses import dataclass
from typing import TYPE_CHECKING, Final

from sqlalchemy import select

from database.models.principals import (
    EffectiveResourceAccess,
    Principal,
    PrincipalGroupClosure,
    RoleBinding,
    User,
)
from database.models.spine import ObjectRecord
from kanban.api.deps import PrincipalContext
from kanban.api.problems import ProblemException
from kanban.security.permissions import Capability, evaluate_capabilities
from kanban.security.scrubber import contains_lone_surrogates

if TYPE_CHECKING:
    from collections.abc import Sequence

    from sqlalchemy.ext.asyncio import AsyncSession

__all__ = [
    "MAX_DISTINCT_MENTIONS",
    "ResolvedMention",
    "extract_mentions",
    "resolve_mentions",
]

MAX_DISTINCT_MENTIONS: Final[int] = 50
_WORKSPACE_INTERNAL_ROLES: Final[frozenset[str]] = frozenset(
    {"SERVER_ADMIN", "WORKSPACE_ADMIN", "WORKSPACE_MEMBER"}
)
_WORKSPACE_ADMIN_ROLES: Final[frozenset[str]] = frozenset({"SERVER_ADMIN", "WORKSPACE_ADMIN"})

_MENTION_RE: Final[re.Pattern[str]] = re.compile(
    r"(?<![\w@])@([a-z0-9][a-z0-9_.-]{0,38})", re.IGNORECASE
)
_FENCE_RE: Final[re.Pattern[str]] = re.compile(r"(```[\s\S]*?```|~~~[\s\S]*?~~~)")
_INLINE_CODE_RE: Final[re.Pattern[str]] = re.compile(r"(`+[\s\S]*?`+)")
_MD_LINK_URL_RE: Final[re.Pattern[str]] = re.compile(r"\[([^\]]*)\]\(([^)]*)\)")
_URL_RE: Final[re.Pattern[str]] = re.compile(r"https?://[^\s)\]]+")


@dataclass(frozen=True, slots=True)
class ResolvedMention:
    """Resolved mention entry with access capability verification."""

    handle: str
    principal_id: uuid.UUID
    has_access: bool


@dataclass(frozen=True, slots=True)
class _CallerVisibility:
    """Spec S3.4 caller visibility boundary computed for a target issue."""

    visible_principal_ids: frozenset[uuid.UUID] | None
    excluded_principal_ids: frozenset[uuid.UUID]
    allow_unauthorized_warning: bool


def extract_mentions(markdown: str) -> list[str]:
    """Extract distinct mention handles outside code fences, inline spans, and link URLs.

    Enforces maximum of 50 distinct handles per comment, raising 422 TOO_MANY_MENTIONS
    if the threshold is exceeded.
    """
    # 1. Strip fenced code blocks (``` and ~~~)
    text = _FENCE_RE.sub(" ", markdown)
    # 2. Strip inline code spans (`...`)
    text = _INLINE_CODE_RE.sub(" ", text)
    # 3. Strip markdown link URLs [text](url) -> keep [text], drop url
    text = _MD_LINK_URL_RE.sub(r"[\1]", text)
    # 4. Strip raw and autolink URLs
    text = _URL_RE.sub(" ", text)

    seen: set[str] = set()
    distinct_handles: list[str] = []

    for match in _MENTION_RE.finditer(text):
        handle = match.group(1).rstrip(".-").lower()
        if not handle:
            continue
        if handle not in seen:
            seen.add(handle)
            distinct_handles.append(handle)

    if len(distinct_handles) > MAX_DISTINCT_MENTIONS:
        raise ProblemException(
            code="TOO_MANY_MENTIONS",
            status=422,
            title="Too Many Mentions",
            detail=f"A comment may not mention more than {MAX_DISTINCT_MENTIONS} distinct handles.",
        )

    return distinct_handles


def _build_candidate_map(
    rows: Sequence[tuple[Principal, str | None]],
) -> dict[str, tuple[uuid.UUID, str]]:
    """Index deterministically ordered principals by handle and display name (never email)."""
    candidates_by_handle: dict[str, tuple[uuid.UUID, str]] = {}
    for p, ckey in rows:
        canonical_handle = (
            ckey.lstrip("@").lower() if ckey else p.display_name.lower().replace(" ", "")
        )
        p_id = p.id
        if ckey:
            candidates_by_handle.setdefault(ckey.lstrip("@").lower(), (p_id, canonical_handle))
        display_clean = p.display_name.lower().replace(" ", "")
        if display_clean:
            candidates_by_handle.setdefault(display_clean, (p_id, canonical_handle))
    return candidates_by_handle


async def _fetch_group_members_map(
    session: AsyncSession,
    workspace_id: uuid.UUID,
) -> dict[uuid.UUID, set[uuid.UUID]]:
    """Return mapping of group_id -> expanded member principal_ids within workspace."""
    closure_rows = (
        await session.execute(
            select(
                PrincipalGroupClosure.ancestor_group_id,
                PrincipalGroupClosure.member_id,
            ).where(PrincipalGroupClosure.workspace_id == workspace_id)
        )
    ).all()
    members_by_group: dict[uuid.UUID, set[uuid.UUID]] = defaultdict(set)
    for group_id, member_id in closure_rows:
        members_by_group[group_id].add(member_id)
    return members_by_group


async def _fetch_view_capable_principals(
    session: AsyncSession,
    workspace_id: uuid.UUID,
    object_id: uuid.UUID,
    members_by_group: dict[uuid.UUID, set[uuid.UUID]],
) -> set[uuid.UUID]:
    """Return principals with VIEW capability on object_id honoring group & explicit DENY."""
    era_rows = (
        await session.execute(
            select(
                EffectiveResourceAccess.principal_id,
                EffectiveResourceAccess.allow_mask,
                EffectiveResourceAccess.deny_mask,
            ).where(
                EffectiveResourceAccess.workspace_id == workspace_id,
                EffectiveResourceAccess.object_id == object_id,
            )
        )
    ).all()

    allow_by_pid: dict[uuid.UUID, int] = defaultdict(int)
    deny_by_pid: dict[uuid.UUID, int] = defaultdict(int)
    for p_id, allow_mask, deny_mask in era_rows:
        targets = members_by_group.get(p_id)
        if targets:
            for member_id in targets:
                allow_by_pid[member_id] |= int(allow_mask)
                deny_by_pid[member_id] |= int(deny_mask)
        else:
            allow_by_pid[p_id] |= int(allow_mask)
            deny_by_pid[p_id] |= int(deny_mask)

    view_bit = int(Capability.VIEW)
    return {
        pid
        for pid, allow_mask in allow_by_pid.items()
        if ((allow_mask & ~deny_by_pid.get(pid, 0)) & view_bit) == view_bit
    }


async def _compute_caller_visibility(
    session: AsyncSession,
    caller: PrincipalContext,
    issue_id: uuid.UUID,
) -> _CallerVisibility:
    """Compute Spec S3.4 caller visibility boundary for mention candidate filtering."""
    issue_obj = await session.get(ObjectRecord, issue_id)
    if issue_obj is None or issue_obj.workspace_id != caller.workspace_id:
        return _CallerVisibility(
            visible_principal_ids=frozenset(),
            excluded_principal_ids=frozenset(),
            allow_unauthorized_warning=False,
        )

    project_id = issue_obj.project_id
    members_by_group = await _fetch_group_members_map(session, caller.workspace_id)

    rb_rows = (
        await session.execute(
            select(
                RoleBinding.principal_id,
                RoleBinding.role,
                RoleBinding.scope_type,
                RoleBinding.project_id,
            ).where(RoleBinding.workspace_id == caller.workspace_id)
        )
    ).all()

    ws_roles_by_pid: dict[uuid.UUID, set[str]] = defaultdict(set)
    proj_roles_by_pid: dict[uuid.UUID, set[str]] = defaultdict(set)
    for rb_pid, raw_role, scope_type, rb_proj_id in rb_rows:
        role_name = str(getattr(raw_role, "value", raw_role))
        expanded = members_by_group.get(rb_pid) or {rb_pid}
        if scope_type in ("workspace", "server"):
            for pid in expanded:
                ws_roles_by_pid[pid].add(role_name)
        elif scope_type == "project" and project_id is not None and rb_proj_id == project_id:
            for pid in expanded:
                proj_roles_by_pid[pid].add(role_name)

    guest_pids: set[uuid.UUID] = {
        pid
        for pid in set(ws_roles_by_pid) | set(proj_roles_by_pid)
        if "WORKSPACE_GUEST" in ws_roles_by_pid.get(pid, set())
        or "WORKSPACE_GUEST" in proj_roles_by_pid.get(pid, set())
    }
    ws_internal_pids: set[uuid.UUID] = {
        pid
        for pid, roles in ws_roles_by_pid.items()
        if (roles & _WORKSPACE_INTERNAL_ROLES) and pid not in guest_pids
    }

    caller_ws_roles = ws_roles_by_pid.get(caller.principal_id, set())
    caller_proj_roles = proj_roles_by_pid.get(caller.principal_id, set())
    caller_is_guest = caller.principal_id in guest_pids
    caller_is_ws_admin = (not caller_is_guest) and (
        caller.is_server_admin or bool(caller_ws_roles & _WORKSPACE_ADMIN_ROLES)
    )
    caller_is_ws_member = (
        (not caller_is_guest)
        and (not caller_is_ws_admin)
        and ("WORKSPACE_MEMBER" in caller_ws_roles)
    )

    issue_view_pids = await _fetch_view_capable_principals(
        session, caller.workspace_id, issue_id, members_by_group
    )
    proj_view_pids = (
        await _fetch_view_capable_principals(
            session, caller.workspace_id, project_id, members_by_group
        )
        if project_id is not None
        else set()
    )

    if caller_is_ws_admin:
        # Workspace/Server admins see all non-guest workspace users plus collaborators
        # actively sharing this project or issue.
        excluded_guests = frozenset(guest_pids - issue_view_pids - proj_view_pids)
        return _CallerVisibility(
            visible_principal_ids=None,
            excluded_principal_ids=excluded_guests,
            allow_unauthorized_warning=True,
        )

    if caller_is_ws_member:
        allowed_pids = (ws_internal_pids | proj_view_pids | issue_view_pids) - guest_pids
        allowed_pids.add(caller.principal_id)
        return _CallerVisibility(
            visible_principal_ids=frozenset(allowed_pids),
            excluded_principal_ids=frozenset(),
            allow_unauthorized_warning=True,
        )

    caller_is_proj_collaborator = (
        (not caller_is_guest)
        and (project_id is not None)
        and (caller.principal_id in proj_view_pids or bool(caller_proj_roles - {"WORKSPACE_GUEST"}))
    )
    if caller_is_proj_collaborator:
        allowed_pids = (proj_view_pids | issue_view_pids) - guest_pids
        allowed_pids.add(caller.principal_id)
        return _CallerVisibility(
            visible_principal_ids=frozenset(allowed_pids),
            excluded_principal_ids=frozenset(),
            allow_unauthorized_warning=True,
        )

    # Restricted external collaborator / WORKSPACE_GUEST / single-issue ACL user:
    # only active non-guest principals already holding VIEW on this issue are visible.
    allowed_pids = set(issue_view_pids) - guest_pids
    allowed_pids.add(caller.principal_id)
    return _CallerVisibility(
        visible_principal_ids=frozenset(allowed_pids),
        excluded_principal_ids=frozenset(),
        allow_unauthorized_warning=False,
    )


def _normalize_distinct_handles(handles: Sequence[str]) -> list[str]:
    """Normalize and deduplicate requested handles while enforcing MAX_DISTINCT_MENTIONS."""
    normalized: list[str] = []
    seen: set[str] = set()
    for raw_handle in handles:
        raw_obj: object = raw_handle
        if not isinstance(raw_obj, str) or contains_lone_surrogates(raw_obj):
            continue
        lookup_key = raw_obj.lstrip("@").strip().lower()
        if not lookup_key or lookup_key in seen:
            continue
        seen.add(lookup_key)
        normalized.append(lookup_key)

    if len(normalized) > MAX_DISTINCT_MENTIONS:
        raise ProblemException(
            code="TOO_MANY_MENTIONS",
            status=422,
            title="Too Many Mentions",
            detail=f"A comment may not mention more than {MAX_DISTINCT_MENTIONS} distinct handles.",
        )
    return normalized


async def _load_visible_candidates(
    session: AsyncSession,
    caller: PrincipalContext,
    visibility: _CallerVisibility,
) -> dict[str, tuple[uuid.UUID, str]]:
    """Query active USER principals inside caller's S3.4 boundary ordered by Principal.id."""
    if visibility.visible_principal_ids is not None and not visibility.visible_principal_ids:
        return {}

    stmt = (
        select(Principal, ObjectRecord.canonical_key)
        .join(User, Principal.id == User.id)
        .outerjoin(ObjectRecord, ObjectRecord.id == Principal.id)
        .where(
            Principal.workspace_id == caller.workspace_id,
            Principal.status == "ACTIVE",
            Principal.principal_type == "USER",
        )
        .order_by(Principal.id.asc())
    )
    if visibility.visible_principal_ids is not None:
        stmt = stmt.where(Principal.id.in_(visibility.visible_principal_ids))
    elif visibility.excluded_principal_ids:
        stmt = stmt.where(Principal.id.notin_(visibility.excluded_principal_ids))

    rows = (await session.execute(stmt)).all()
    return _build_candidate_map(rows)  # type: ignore[arg-type]


async def resolve_mentions(
    session: AsyncSession,
    caller: PrincipalContext,
    issue_id: uuid.UUID,
    handles: Sequence[str],
    acknowledge_mentions: Sequence[uuid.UUID] = (),
) -> tuple[list[ResolvedMention], list[ResolvedMention], list[uuid.UUID]]:
    """Resolve handles within caller's workspace visibility boundary and enforce access gate.

    - Handles outside caller's Spec S3.4 visibility boundary or nonexistent are ignored
      with zero enumeration signal and zero raw principal_id UUID disclosure.
    - Private email prefixes are never indexed for mention resolution.
    - In-boundary principals visible to non-guest callers lacking VIEW on the issue trigger
      409 MENTION_ACCESS_WARNING unless acknowledged in acknowledge_mentions.
    - Mentions never modify resource_acl_entries.

    Returns:
        (authorized_mentions, unnotified_mentions, newly_acknowledged_principal_ids)

    """
    normalized_handles = _normalize_distinct_handles(handles)
    if not normalized_handles:
        return [], [], []

    visibility = await _compute_caller_visibility(session, caller, issue_id)
    candidates_by_handle = await _load_visible_candidates(session, caller, visibility)
    if not candidates_by_handle:
        return [], [], []

    ack_set: set[uuid.UUID] = set(acknowledge_mentions)
    unauthorized_list: list[dict[str, str]] = []
    authorized_mentions: list[ResolvedMention] = []
    unnotified_mentions: list[ResolvedMention] = []
    newly_acknowledged_pids: list[uuid.UUID] = []

    seen_resolved_pids: set[uuid.UUID] = set()

    for lookup_key in normalized_handles:
        match = candidates_by_handle.get(lookup_key)
        if match is None:
            # Handle not found in caller's S3.4 visibility boundary: leave as plain text
            continue

        p_id, canonical_handle = match
        if p_id in seen_resolved_pids:
            continue
        seen_resolved_pids.add(p_id)

        user_ctx = PrincipalContext(
            principal_id=p_id,
            workspace_id=caller.workspace_id,
            token_scopes=("session",),
            aal_level=1,
        )
        caps = await evaluate_capabilities(session, user_ctx, issue_id)
        has_view = Capability.VIEW in caps

        if has_view:
            authorized_mentions.append(
                ResolvedMention(handle=canonical_handle, principal_id=p_id, has_access=True)
            )
        elif not visibility.allow_unauthorized_warning:
            # Out-of-boundary / guest callers must never trigger 409 enumeration or receive UUIDs
            continue
        elif p_id in ack_set:
            unnotified_mentions.append(
                ResolvedMention(handle=canonical_handle, principal_id=p_id, has_access=False)
            )
            newly_acknowledged_pids.append(p_id)
        else:
            unauthorized_list.append({"handle": canonical_handle, "principal_id": str(p_id)})

    if unauthorized_list:
        raise ProblemException(
            type_uri="https://kanban/problems/mention-access-warning",
            code="MENTION_ACCESS_WARNING",
            status=409,
            title="Mentioned users cannot see this issue",
            detail="Resubmit with acknowledge_mentions to post without granting access.",
            unauthorized_mentions=unauthorized_list,
        )

    return authorized_mentions, unnotified_mentions, newly_acknowledged_pids
