# Copyright 2026 Kanban Platform Contributors
# Apache-2.0 License. See LICENSE for details.
"""Unified workspace principal resolution and canonical @handle formatting."""

from __future__ import annotations

import re
import uuid
from dataclasses import dataclass
from typing import TYPE_CHECKING, Any, Final

from sqlalchemy import func, select, text

from database.models.principals import Principal, User
from database.models.spine import ObjectRecord
from kanban.api.problems import ProblemException

if TYPE_CHECKING:
    from sqlalchemy.ext.asyncio import AsyncSession

__all__ = [
    "ResolvedPrincipal",
    "format_principal_handle",
    "resolve_single_workspace_principal",
    "resolve_workspace_principal",
]

_RFC4122_UUID_RE: Final[re.Pattern[str]] = re.compile(
    r"^[0-9a-fA-F]{8}-[0-9a-fA-F]{4}-[0-9a-fA-F]{4}-[0-9a-fA-F]{4}-[0-9a-fA-F]{12}$"
)
_SYNTHETIC_EMAIL_SUFFIXES: Final[tuple[str, ...]] = (
    ".local",
    ".invalid",
    "@synthetic.internal",
    "@kanban.invalid",
)


@dataclass(frozen=True, slots=True)
class ResolvedPrincipal:
    """Resolved active USER or AGENT principal with canonical @handle."""

    id: uuid.UUID
    principal_type: str
    display_name: str
    handle: str
    workspace_id: uuid.UUID


def _is_uuid_str(value: str) -> bool:
    return bool(_RFC4122_UUID_RE.match(value.strip()))


def _is_synthetic_email(email: str | None) -> bool:
    if not email:
        return True
    lower = email.strip().lower()
    return lower.endswith(_SYNTHETIC_EMAIL_SUFFIXES)


def format_principal_handle(
    *,
    canonical_key: str | None = None,
    display_name: str | None = None,
) -> str:
    """Emit a canonical single-'@' @handle, never @@handle, @email, or @<uuid>."""
    if canonical_key is not None:
        stripped = str(canonical_key).strip().lstrip("@")
        if stripped and not _is_uuid_str(stripped) and "@" not in stripped:
            return f"@{stripped}"

    if display_name is not None:
        compact = str(display_name).strip().lower().replace(" ", "").lstrip("@")
        if compact and not _is_uuid_str(compact) and "@" not in compact:
            return f"@{compact}"

    # Fallback when canonical_key or display_name is an email (e.g. alice@acme.test)
    for candidate in (canonical_key, display_name):
        if candidate is None:
            continue
        stripped_cand = str(candidate).strip().lstrip("@")
        if "@" in stripped_cand:
            local = stripped_cand.split("@", 1)[0].lower().replace(" ", "")
            if local and not _is_uuid_str(local):
                return f"@{local}"

    return ""


def _to_resolved_principal(
    principal: Principal,
    canonical_key: str | None,
) -> ResolvedPrincipal:
    return ResolvedPrincipal(
        id=principal.id,
        principal_type=principal.principal_type,
        display_name=principal.display_name,
        handle=format_principal_handle(
            canonical_key=canonical_key,
            display_name=principal.display_name,
        ),
        workspace_id=principal.workspace_id,
    )


def _raise_ambiguous_principal(raw_ref: str | uuid.UUID, matches: list[ResolvedPrincipal]) -> None:
    candidates = [{"key": m.handle or m.display_name, "title": m.display_name} for m in matches[:5]]
    raise ProblemException(
        code="AMBIGUOUS_IDENTIFIER",
        status=409,
        title="Ambiguous Identifier",
        detail=f"Reference '{raw_ref}' matched multiple principals",
        candidates=candidates,
    )


def _disambiguate_email_prefix(
    raw_ref: str | uuid.UUID,
    rows: list[Any],
) -> list[ResolvedPrincipal]:
    """Resolve tier-6 email local-part prefix, preferring non-synthetic USER or raising 409."""
    if not rows:
        return []
    if len(rows) == 1:
        p, ck, _email = rows[0]
        return [_to_resolved_principal(p, ck)]

    user_rows = [r for r in rows if r[0].principal_type == "USER"]
    candidates_rows = user_rows or list(rows)
    non_synthetic = [
        r for r in candidates_rows if r[1] is not None and not _is_synthetic_email(r[2])
    ]
    if len(non_synthetic) == 1:
        p, ck, _email = non_synthetic[0]
        return [_to_resolved_principal(p, ck)]

    resolved_candidates = [_to_resolved_principal(p, ck) for p, ck, _email in candidates_rows]
    _raise_ambiguous_principal(raw_ref, resolved_candidates)
    return []


async def _filter_rows_by_project_view(
    session: AsyncSession,
    project_id: uuid.UUID,
    rows: list[Any],
) -> list[Any]:
    """Filter candidate rows through filter_principals_with_object_view."""
    if not rows:
        return []
    candidate_ids = [r[0].id for r in rows]
    eligible_res = await session.execute(
        text(
            "SELECT pid FROM filter_principals_with_object_view("
            "  :project_id, CAST(:candidate_ids AS uuid[])"
            ") AS pid"
        ),
        {"project_id": project_id, "candidate_ids": candidate_ids},
    )
    eligible_ids = set(eligible_res.scalars().all())
    return [r for r in rows if r[0].id in eligible_ids]


async def resolve_workspace_principal(  # noqa: PLR0911
    session: AsyncSession,
    workspace_id: uuid.UUID | None,
    raw_ref: str | uuid.UUID,
    *,
    caller_principal_id: uuid.UUID | None = None,
    project_id: uuid.UUID | None = None,
) -> list[ResolvedPrincipal]:
    """Resolve an active USER or AGENT principal using 6-tier precedence.

    Tiers:
      1. ``me`` -> active ``caller_principal_id`` within ``workspace_id``.
      2. Valid UUID -> active ``Principal`` (``USER`` or ``AGENT``).
      3. ``ObjectRecord.canonical_key`` (leading ``@`` stripped, case-insensitive).
      4. ``User.email`` (case-insensitive, works with or without leading ``@``).
      5. ``Principal.display_name`` (exact or space-collapsed, case-insensitive).
      6. Unambiguous ``User.email`` local-part prefix, preferring non-synthetic ``USER``.
    """
    clean = (
        str(raw_ref).lower()
        if isinstance(raw_ref, uuid.UUID)
        else str(raw_ref).strip().lstrip("@").lower()
    )
    if not clean:
        return []

    base_stmt = (
        select(Principal, ObjectRecord.canonical_key, User.email)
        .outerjoin(User, User.id == Principal.id)
        .outerjoin(
            ObjectRecord,
            (ObjectRecord.id == Principal.id) & ObjectRecord.deleted_at.is_(None),
        )
        .where(
            Principal.status == "ACTIVE",
            Principal.principal_type.in_(("USER", "AGENT")),
        )
    )
    if workspace_id is not None:
        base_stmt = base_stmt.where(Principal.workspace_id == workspace_id)

    # Tier 1: "me"
    if clean == "me":
        if caller_principal_id is None:
            return []
        rows = (await session.execute(base_stmt.where(Principal.id == caller_principal_id))).all()
        return [_to_resolved_principal(p, ck) for p, ck, _email in rows]

    # Tier 2: valid UUID
    if _is_uuid_str(clean):
        uid = uuid.UUID(clean)
        rows = (await session.execute(base_stmt.where(Principal.id == uid))).all()
        return [_to_resolved_principal(p, ck) for p, ck, _email in rows]

    # Tier 3: @handle / @agent-slug via ObjectRecord.canonical_key
    rows = (
        await session.execute(
            base_stmt.where(func.lower(func.ltrim(ObjectRecord.canonical_key, "@")) == clean)
        )
    ).all()
    if rows:
        return [_to_resolved_principal(p, ck) for p, ck, _email in rows]

    # Tier 4: exact User.email (fixing @user@domain.tld)
    rows = (await session.execute(base_stmt.where(func.lower(User.email) == clean))).all()
    if rows:
        return [_to_resolved_principal(p, ck) for p, ck, _email in rows]

    # Tier 5: display_name exact or space-collapsed
    compact_clean = clean.replace(" ", "")
    rows = (
        await session.execute(
            base_stmt.where(
                (func.lower(Principal.display_name) == clean)
                | (func.lower(func.replace(Principal.display_name, " ", "")) == compact_clean)
            )
        )
    ).all()
    if rows:
        return [_to_resolved_principal(p, ck) for p, ck, _email in rows]

    # Tier 6: unambiguous email local-part prefix
    rows = (
        await session.execute(
            base_stmt.where(func.split_part(func.lower(User.email), "@", 1) == clean)
        )
    ).all()
    row_list = list(rows)
    if project_id is not None and row_list:
        row_list = await _filter_rows_by_project_view(session, project_id, row_list)
    return _disambiguate_email_prefix(raw_ref, row_list)


async def resolve_single_workspace_principal(
    session: AsyncSession,
    workspace_id: uuid.UUID | None,
    raw_ref: str | uuid.UUID,
    *,
    caller_principal_id: uuid.UUID | None = None,
    project_id: uuid.UUID | None = None,
) -> ResolvedPrincipal | None:
    """Resolve a single active principal or return None; raises 409 on ambiguity."""
    matches = await resolve_workspace_principal(
        session,
        workspace_id,
        raw_ref,
        caller_principal_id=caller_principal_id,
        project_id=project_id,
    )
    if not matches:
        return None
    if len(matches) > 1:
        _raise_ambiguous_principal(raw_ref, matches)
    return matches[0]
