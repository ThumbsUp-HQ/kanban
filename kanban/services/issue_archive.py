"""Archive and unarchive service operations for kanban issues (S7.2 8p)."""

from __future__ import annotations

import logging
from datetime import UTC, datetime
from typing import TYPE_CHECKING, Final

from sqlalchemy import select, text

from database.models import Issue as IssueModel
from database.models import ObjectRecord, Project, WorkflowState
from kanban.api.problems import ProblemException, not_found
from kanban.content.normalize import ContentNormalizeError, normalize_plain_text
from kanban.issues.lease_service import validate_caller_lease_and_fencing
from kanban.security.granular_permissions import GranularPermission, require_permissions
from kanban.security.permissions import Capability, evaluate_capabilities, require_capability
from kanban.services.activity import ActivityEventType, JSONValue, record_activity
from kanban.services.issue_keys import resolve_issue_ref
from kanban.services.issues import serialize_issue

if TYPE_CHECKING:
    from sqlalchemy.ext.asyncio import AsyncSession

    from kanban.api.deps import PrincipalContext
    from kanban.api.v1.schemas.issues import IssueResponse

logger = logging.getLogger(__name__)

ARCHIVE_TERMINAL_GROUPS: Final[frozenset[str]] = frozenset({"completed", "cancelled"})
ARCHIVE_NOT_ALLOWED_DETAIL: Final[str] = "Only completed or canceled work items can be archived"
MAX_UNARCHIVE_REASON_LEN: Final[int] = 500


def _normalize_unarchive_reason(reason: str | None) -> str | None:
    """Normalize optional unarchive reason via plain-text guard and enforce 500-char cap."""
    if reason is None:
        return None
    try:
        clean_reason = normalize_plain_text(reason).strip()
    except (ContentNormalizeError, UnicodeEncodeError) as exc:
        raise ProblemException(
            code="INVALID_CONTENT",
            status=422,
            title="Invalid Content",
            detail="Unarchive reason contains invalid characters or exceeds size limit",
            field="reason",
        ) from exc
    if len(clean_reason) > MAX_UNARCHIVE_REASON_LEN:
        raise ProblemException(
            code="REASON_TOO_LONG",
            status=422,
            title="Unprocessable Entity",
            detail=f"Reason must not exceed {MAX_UNARCHIVE_REASON_LEN} characters",
            field="reason",
        )
    return clean_reason or None


async def archive_issue(
    session: AsyncSession,
    caller: PrincipalContext,
    issue_ref: str,
    *,
    fencing_token: int | None = None,
) -> IssueResponse:
    """Archive an issue enforcing completion rules and checking for open sub-issues.

    Enforces:
    1. Issue resolution through RLS (404 on non-existent, cross-workspace, deleted, unreadable).
    2. Capability.EDIT required on the issue (403 on insufficient capability).
    3. Issue must not already be archived (409 ALREADY_ARCHIVED).
    4. Issue workflow state group must be 'completed' or 'cancelled' (409 ARCHIVE_NOT_ALLOWED).
    5. Issue must not have any open sub-issues (409 ARCHIVE_OPEN_SUBISSUES).
    6. Sets objects.archived_at = clock_timestamp().
    7. Emits ISSUE_ARCHIVED activity event with mode="manual".
    """
    issue = await resolve_issue_ref(session, caller, issue_ref)
    await require_capability(session, caller, issue.id, Capability.EDIT)
    await require_permissions(
        session,
        caller,
        issue.workspace_id,
        {GranularPermission.ISSUE_ARCHIVE.value},
        project_id=issue.project_id,
        object_readable=True,
    )
    await validate_caller_lease_and_fencing(session, caller, issue, fencing_token=fencing_token)

    obj = await session.get(ObjectRecord, issue.id)
    if obj is None:  # pragma: no cover
        not_found()

    if obj.archived_at is not None:
        raise ProblemException(
            code="ALREADY_ARCHIVED",
            status=409,
            title="Already Archived",
            detail="Issue is already archived",
        )

    state = await session.get(WorkflowState, issue.state_id)
    state_group = state.state_group if state else "unknown"
    if state is None or state_group not in ARCHIVE_TERMINAL_GROUPS:
        raise ProblemException(
            code="ARCHIVE_NOT_ALLOWED",
            status=409,
            title="Archive not allowed",
            detail=ARCHIVE_NOT_ALLOWED_DETAIL,
            state_group=state_group,
        )

    # Check for open sub-issues
    sub_stmt = (
        select(IssueModel.id, IssueModel.sequence_id, Project.identifier)
        .join(WorkflowState, WorkflowState.id == IssueModel.state_id)
        .join(ObjectRecord, ObjectRecord.id == IssueModel.id)
        .join(Project, Project.id == IssueModel.project_id)
        .where(
            IssueModel.parent_issue_id == issue.id,
            ObjectRecord.deleted_at.is_(None),
            ObjectRecord.archived_at.is_(None),
            WorkflowState.state_group.notin_(ARCHIVE_TERMINAL_GROUPS),
        )
        .order_by(IssueModel.sequence_id)
    )
    open_subs = (await session.execute(sub_stmt)).all()
    if open_subs:
        open_subissue_keys: list[str] = []
        hidden_open_count = 0
        for sub_id, sub_seq, proj_ident in open_subs:
            caps = await evaluate_capabilities(session, caller, sub_id)
            if Capability.VIEW in caps:
                open_subissue_keys.append(f"{proj_ident}-{sub_seq}")
            else:
                hidden_open_count += 1
        raise ProblemException(
            code="ARCHIVE_OPEN_SUBISSUES",
            status=409,
            title="Open sub-issues exist",
            detail="Cannot archive issue with open sub-issues",
            open_subissue_keys=open_subissue_keys,
            hidden_open_count=hidden_open_count,
        )

    now_ts = datetime.now(UTC)
    obj.archived_at = now_ts
    await session.flush()

    await record_activity(
        session=session,
        workspace_id=issue.workspace_id,
        object_id=issue.id,
        actor_principal_id=caller.principal_id,
        event_type=ActivityEventType.ISSUE_ARCHIVED,
        payload={"mode": "manual", "source": "manual"},
    )

    return await serialize_issue(session, caller, issue)


async def unarchive_issue(  # noqa: PLR0913
    session: AsyncSession,
    caller: PrincipalContext,
    issue_ref: str,
    *,
    reason: str | None = None,
    admin_override: bool = False,
    fencing_token: int | None = None,
) -> IssueResponse:
    """Unarchive an issue.

    Enforces:
    1. Issue resolution through RLS (404 on non-existent, cross-workspace, deleted, unreadable).
    2. Capability.EDIT and ISSUE_ARCHIVE required on the issue (403 on insufficient capability).
    3. If admin_override=True, caller must hold PROJECT_ADMIN, WORKSPACE_ADMIN, or SERVER_ADMIN
       role on issue.project_id (403 INSUFFICIENT_CAPABILITY).
    4. Issue must currently be archived (409 NOT_ARCHIVED).
    5. Sets objects.archived_at = NULL.
    6. Emits ISSUE_UNARCHIVED activity event (setting admin_override=True only after role check).
    """
    issue = await resolve_issue_ref(session, caller, issue_ref)
    await require_capability(session, caller, issue.id, Capability.EDIT)
    await require_permissions(
        session,
        caller,
        issue.workspace_id,
        {GranularPermission.ISSUE_ARCHIVE.value},
        project_id=issue.project_id,
        object_readable=True,
    )
    has_admin_role = False
    if admin_override:
        has_admin_role = bool(
            (
                await session.execute(
                    text(
                        "SELECT app_principal_has_role(:project_id, "
                        "ARRAY['PROJECT_ADMIN', 'WORKSPACE_ADMIN', 'SERVER_ADMIN'])"
                    ),
                    {"project_id": issue.project_id},
                )
            ).scalar_one()
        )
        if not has_admin_role:
            raise ProblemException(
                code="INSUFFICIENT_CAPABILITY",
                status=403,
                title="Forbidden",
                detail=(
                    "admin_override requires PROJECT_ADMIN, WORKSPACE_ADMIN, or SERVER_ADMIN role"
                ),
            )
    await validate_caller_lease_and_fencing(session, caller, issue, fencing_token=fencing_token)
    clean_reason = _normalize_unarchive_reason(reason)

    obj = await session.get(ObjectRecord, issue.id)
    if obj is None or obj.archived_at is None:
        raise ProblemException(
            code="NOT_ARCHIVED",
            status=409,
            title="Not Archived",
            detail="Issue is not archived",
        )

    obj.archived_at = None
    await session.flush()

    payload: dict[str, JSONValue] = {}
    if clean_reason is not None:
        payload["reason"] = clean_reason
    if admin_override and has_admin_role:
        payload["admin_override"] = True

    await record_activity(
        session=session,
        workspace_id=issue.workspace_id,
        object_id=issue.id,
        actor_principal_id=caller.principal_id,
        event_type=ActivityEventType.ISSUE_UNARCHIVED,
        payload=payload,
    )

    return await serialize_issue(session, caller, issue)
