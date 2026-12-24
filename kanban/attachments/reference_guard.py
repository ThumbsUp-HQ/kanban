# Copyright 2026 Kanban Platform Contributors
# Apache-2.0 License. See LICENSE for details.
"""Write-time attachment reference guard and first-save draft auto-binding (KAN-862).

Security invariants:
- URI extraction runs on the exact normalized Markdown or JSON payload being persisted
  and intentionally scans code fences and inline backticks so Python stays in strict
  parity with PostgreSQL's `p6_42` `attachment_references` trigger regex.
- Newly introduced attachment IDs (`Refs(new) - Refs(old)`) must be accessible to the
  caller (`VIEW` on the attachment's owner and parent Doc for pages, or caller-uploaded
  / project-admin draft in the same project).
- All inaccessible states (nonexistent, cross-workspace, soft-deleted, denied, foreign
  draft, or draft bound from a workspace-scoped object) collapse to a single uniform
  `422 ATTACHMENT_NOT_ACCESSIBLE` response inside a 25ms timing floor (zero oracle).
"""

from __future__ import annotations

import html
import posixpath
import re
import uuid
from typing import TYPE_CHECKING, Final
from urllib.parse import unquote, urlsplit

from sqlalchemy import select, text

from database.models import Attachment, ObjectKind, ObjectRecord, Page
from kanban.api.problems import ProblemException
from kanban.api.timing import timing_floor
from kanban.security.permissions import Capability, evaluate_capabilities

if TYPE_CHECKING:
    from sqlalchemy.ext.asyncio import AsyncSession

    from kanban.api.deps import PrincipalContext

__all__ = [
    "extract_attachment_ids",
    "guard_and_bind_attachment_references",
]

_MAX_PERCENT_DECODE_PASSES: Final[int] = 3
_MAX_EXTRACT_DEPTH: Final[int] = 32
_RE_ASCII_CTRL: Final[re.Pattern[str]] = re.compile(r"[\x00-\x1f\x7f]")
_RE_MULTI_SLASH: Final[re.Pattern[str]] = re.compile(r"/+")
_UUID_PATTERN: Final[str] = (
    r"([0-9a-fA-F]{8}-[0-9a-fA-F]{4}-[0-9a-fA-F]{4}-[0-9a-fA-F]{4}-[0-9a-fA-F]{12})"
)
_RE_DIRECT_URI_REF: Final[re.Pattern[str]] = re.compile(
    rf"(?:attachment://(?:att_)?|/api/v1/(?:public/shares/[^/\s\"'<>`)\]]+/)?attachments/(?:att_)?)"
    rf"{_UUID_PATTERN}",
    re.IGNORECASE,
)
_RE_HTTP_URL: Final[re.Pattern[str]] = re.compile(
    r"https?://[^\s<>\"')\]`]+",
    re.IGNORECASE,
)
_RE_REL_PATH_CANDIDATE: Final[re.Pattern[str]] = re.compile(
    r"(?<![A-Za-z0-9_./])/+[A-Za-z0-9_.%?=&/#+-]{12,2048}",
    re.IGNORECASE,
)
_RE_NORMALIZED_API_ATTACHMENT_PATH: Final[re.Pattern[str]] = re.compile(
    rf"^/api/v1/(?:public/shares/[^/]+/)?attachments/(?:att_)?{_UUID_PATTERN}(?:/.*)?$",
    re.IGNORECASE,
)


def _normalize_text_for_scan(raw: str) -> str:
    """Apply bounded HTML-unescape, control stripping, and percent-decoding passes."""
    candidate = _RE_ASCII_CTRL.sub("", html.unescape(raw))
    for _ in range(_MAX_PERCENT_DECODE_PASSES):
        decoded = unquote(candidate)
        if decoded == candidate:
            break
        candidate = decoded
    return _RE_ASCII_CTRL.sub("", candidate)


def _extract_from_normalized_path(raw_path: str, out: set[uuid.UUID]) -> None:
    """Normalize slash/dot segments on an API path candidate and record attachment UUIDs."""
    collapsed = _RE_MULTI_SLASH.sub("/", raw_path)
    normalized = posixpath.normpath(collapsed)
    match = _RE_NORMALIZED_API_ATTACHMENT_PATH.match(normalized)
    if match:
        out.add(uuid.UUID(match.group(1).lower()))


def _extract_ids_from_string(raw: str, out: set[uuid.UUID]) -> None:
    """Extract all URI-02 / REST / public-share / absolute attachment UUIDs from a string."""
    if not raw:
        return
    variants = (raw, _normalize_text_for_scan(raw))
    seen_variants: set[str] = set()
    for text_val in variants:
        if text_val in seen_variants:
            continue
        seen_variants.add(text_val)
        lowered = text_val.lower()
        if "attachment" not in lowered:
            continue

        for match in _RE_DIRECT_URI_REF.finditer(text_val):
            out.add(uuid.UUID(match.group(1).lower()))

        for url_match in _RE_HTTP_URL.finditer(text_val):
            token = url_match.group(0).rstrip(".,;:!?")
            parsed = urlsplit(token)
            if parsed.path:
                _extract_from_normalized_path(parsed.path, out)

        for path_match in _RE_REL_PATH_CANDIDATE.finditer(text_val):
            token = path_match.group(0).rstrip(".,;:!?")
            normalized_token = "/" + token.lstrip("/") if token.startswith("//") else token
            base = urlsplit(normalized_token).path
            if base:
                _extract_from_normalized_path(base, out)


def extract_attachment_ids(
    payload: object,
    *,
    max_depth: int = _MAX_EXTRACT_DEPTH,
) -> set[uuid.UUID]:
    """Extract all referenced attachment UUIDs from strings or nested JSON payloads.

    Traverses strings, sequences, sets, and both mapping keys and mapping values up to
    ``max_depth`` using an explicit stack (zero recursion depth risk).
    """
    found: set[uuid.UUID] = set()
    if payload is None:
        return found

    stack: list[tuple[object, int]] = [(payload, 0)]
    while stack:
        current, depth = stack.pop()
        if depth > max_depth or current is None:
            continue
        if isinstance(current, str):
            _extract_ids_from_string(current, found)
        elif isinstance(current, dict):
            for key, val in current.items():
                if isinstance(key, str):
                    _extract_ids_from_string(key, found)
                else:
                    stack.append((key, depth + 1))
                stack.append((val, depth + 1))
        elif isinstance(current, (list, tuple, set, frozenset)):
            stack.extend((item, depth + 1) for item in current)
    return found


def _raise_not_accessible() -> None:
    """Raise uniform non-leaking 422 ATTACHMENT_NOT_ACCESSIBLE error."""
    raise ProblemException(
        code="ATTACHMENT_NOT_ACCESSIBLE",
        status=422,
        title="Attachment Not Accessible",
        detail="One or more referenced attachments are not accessible.",
    )


async def _verify_bound_attachment_view(
    session: AsyncSession,
    caller: PrincipalContext,
    att: Attachment,
) -> bool:
    """Return True iff caller holds live VIEW on a bound attachment owner (and parent Doc)."""
    owner_id = att.owner_object_id
    if owner_id is None:
        return False

    owner_obj = (
        await session.execute(select(ObjectRecord).where(ObjectRecord.id == owner_id))
    ).scalar_one_or_none()
    if owner_obj is None or owner_obj.deleted_at is not None:
        return False

    if att.owner_object_type == ObjectKind.PAGE:
        page_doc_id = (
            await session.execute(select(Page.doc_id).where(Page.id == owner_id))
        ).scalar_one_or_none()
        if page_doc_id is None:
            return False
        doc_obj = (
            await session.execute(select(ObjectRecord).where(ObjectRecord.id == page_doc_id))
        ).scalar_one_or_none()
        if doc_obj is None or doc_obj.deleted_at is not None:
            return False
        doc_caps = await evaluate_capabilities(session, caller, page_doc_id)
        if Capability.VIEW not in doc_caps:
            return False

    owner_caps = await evaluate_capabilities(session, caller, owner_id)
    return Capability.VIEW in owner_caps


async def _can_bind_draft(
    session: AsyncSession,
    caller: PrincipalContext,
    att: Attachment,
    project_id: uuid.UUID | None,
) -> bool:
    """Return True iff caller may auto-bind an unbound draft onto target project scope."""
    # Workspace-scoped surfaces (project_id IS NULL) cannot claim a project-scoped draft.
    if project_id is None or att.project_id != project_id:
        return False
    if att.uploaded_by_id == caller.principal_id:
        return True
    is_admin = (
        await session.execute(
            text(
                "SELECT app_principal_has_role(:proj_id, "
                "ARRAY['PROJECT_ADMIN', 'WORKSPACE_ADMIN', 'SERVER_ADMIN'])"
            ),
            {"proj_id": att.project_id},
        )
    ).scalar_one()
    return bool(is_admin)


async def guard_and_bind_attachment_references(  # noqa: PLR0913
    session: AsyncSession,
    caller: PrincipalContext,
    *,
    workspace_id: uuid.UUID,
    project_id: uuid.UUID | None,
    target_owner_id: uuid.UUID,
    target_owner_type: ObjectKind,
    new_payload: object,
    old_payload: object = None,
) -> list[uuid.UUID]:
    """Verify caller VIEW on newly added attachment refs and auto-bind caller drafts.

    Locks candidate rows ``FOR UPDATE`` in deterministic UUID order to prevent concurrent
    draft hijacking. Fails closed with uniform ``422 ATTACHMENT_NOT_ACCESSIBLE`` inside a
    25ms timing floor when any newly introduced ID is missing, denied, trashed, cross-tenant,
    or a draft the caller is not authorized to bind.
    """
    new_ids = extract_attachment_ids(new_payload)
    if not new_ids:
        return []
    old_ids = extract_attachment_ids(old_payload) if old_payload is not None else set()
    newly_added = sorted(new_ids - old_ids, key=str)
    if not newly_added:
        return []

    bound_ids: list[uuid.UUID] = []
    async with timing_floor(floor_ms=25.0):
        rows = list(
            (
                await session.execute(
                    select(Attachment)
                    .where(
                        Attachment.id.in_(newly_added),
                        Attachment.workspace_id == workspace_id,
                    )
                    .order_by(Attachment.id.asc())
                    .with_for_update()
                )
            )
            .scalars()
            .all()
        )
        if len(rows) != len(newly_added):
            _raise_not_accessible()

        to_bind: list[Attachment] = []
        for att in rows:
            if att.owner_object_id is None:
                if not await _can_bind_draft(session, caller, att, project_id):
                    _raise_not_accessible()
                to_bind.append(att)
            elif not await _verify_bound_attachment_view(session, caller, att):
                _raise_not_accessible()

        for att in to_bind:
            att.owner_object_id = target_owner_id
            att.owner_object_type = target_owner_type
            att.issue_id = target_owner_id if target_owner_type == ObjectKind.ISSUE else None
            bound_ids.append(att.id)

        if to_bind:
            await session.flush()

    return bound_ids
