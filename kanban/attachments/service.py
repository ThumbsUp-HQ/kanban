"""Attachment domain service orchestrating validation, storage, and activity recording."""

from __future__ import annotations

from typing import TYPE_CHECKING, Any

from sqlalchemy import select, text

from database.models import Attachment, ObjectKind, ObjectRecord, Page
from kanban.api.problems import ProblemException, not_found
from kanban.attachments.pdf import sanitize_and_validate_pdf
from kanban.attachments.raster import sanitize_and_reencode_raster
from kanban.attachments.signing import sign_attachment_url
from kanban.attachments.sniff import (
    sanitize_original_filename,
    sniff_media_type,
)
from kanban.attachments.storage import (
    LocalFilesystemBlobStore,
    acquire_cas_storage_key_lock,
    compute_storage_key,
)
from kanban.security.permissions import Capability, evaluate_capabilities
from kanban.services.activity import ActivityEventType, record_activity

if TYPE_CHECKING:
    import uuid

    from sqlalchemy.ext.asyncio import AsyncSession

    from kanban.api.deps import PrincipalContext

_ALLOWED_OWNER_KINDS = frozenset(
    {
        ObjectKind.ISSUE,
        ObjectKind.DOC,
        ObjectKind.PAGE,
        ObjectKind.STICKY,
        ObjectKind.PROJECT,
    }
)


async def _resolve_owner_project_id(
    session: AsyncSession,
    owner_obj: ObjectRecord,
) -> uuid.UUID | None:
    """Resolve the owning project_id for an ObjectRecord (following Page -> Doc)."""
    if owner_obj.object_type == ObjectKind.PROJECT:
        return owner_obj.id
    if owner_obj.object_type == ObjectKind.PAGE and owner_obj.project_id is None:
        return (
            await session.execute(
                text(
                    "SELECT d.project_id FROM pages pg "
                    "JOIN docs d ON d.id = pg.doc_id WHERE pg.id = :id"
                ),
                {"id": owner_obj.id},
            )
        ).scalar_one_or_none()
    return owner_obj.project_id


async def _query_active_viewer_ids(
    session: AsyncSession,
    object_id: uuid.UUID,
) -> set[uuid.UUID]:
    """Return active principal IDs holding VIEW (bit 1) in PostgreSQL ERA."""
    rows = (
        await session.execute(
            text(
                "SELECT principal_id FROM list_object_effective_access(:obj_id) "
                "WHERE (effective_mask & 1) = 1"
            ),
            {"obj_id": object_id},
        )
    ).scalars()
    return set(rows.all())


async def _check_widens_public_exposure(
    session: AsyncSession,
    widened_ids: set[uuid.UUID],
) -> bool:
    """Return True if any newly added active viewer is a public-share service principal."""
    if not widened_ids:
        return False
    found = (
        await session.execute(
            text(
                "SELECT 1 FROM principals "
                "WHERE id = ANY(CAST(:pids AS uuid[])) "
                "  AND principal_type = 'SERVICE_PRINCIPAL' "
                "  AND status = 'ACTIVE' "
                "  AND display_name LIKE 'public-share:%' "
                "LIMIT 1"
            ),
            {"pids": list(widened_ids)},
        )
    ).scalar_one_or_none()
    return found is not None


async def _require_live_object_view(
    session: AsyncSession,
    caller: PrincipalContext,
    object_id: uuid.UUID,
) -> None:
    """Raise 404 unless object_id exists, is not soft-deleted, and caller has VIEW."""
    obj_rec = (
        await session.execute(select(ObjectRecord).where(ObjectRecord.id == object_id))
    ).scalar_one_or_none()
    if obj_rec is None or obj_rec.deleted_at is not None:
        not_found()
    if Capability.VIEW not in await evaluate_capabilities(session, caller, object_id):
        not_found()


async def require_attachment_view(
    session: AsyncSession,
    caller: PrincipalContext,
    attachment: Attachment,
) -> None:
    """Enforce live non-deleted owner (and parent Doc for pages) VIEW, else raise 404."""
    if attachment.owner_object_id is not None:
        if attachment.owner_object_type == ObjectKind.PAGE:
            page_doc_id = (
                await session.execute(
                    select(Page.doc_id).where(Page.id == attachment.owner_object_id)
                )
            ).scalar_one_or_none()
            if page_doc_id is None:
                not_found()
            await _require_live_object_view(session, caller, page_doc_id)
        await _require_live_object_view(session, caller, attachment.owner_object_id)
        return

    await _require_live_object_view(session, caller, attachment.project_id)
    if attachment.uploaded_by_id == caller.principal_id:
        return

    is_admin = (
        await session.execute(
            text(
                "SELECT app_principal_has_role(:proj_id, "
                "ARRAY['PROJECT_ADMIN', 'WORKSPACE_ADMIN', 'SERVER_ADMIN'])"
            ),
            {"proj_id": attachment.project_id},
        )
    ).scalar_one()
    if not is_admin:
        not_found()


async def _fetch_page_doc_id_if_page(
    session: AsyncSession,
    object_id: uuid.UUID,
    object_kind: ObjectKind,
) -> uuid.UUID | None:
    """Return parent Doc UUID when object_kind is PAGE, otherwise None."""
    if object_kind != ObjectKind.PAGE:
        return None
    return (
        await session.execute(select(Page.doc_id).where(Page.id == object_id))
    ).scalar_one_or_none()


async def _verify_reparent_caps(  # noqa: PLR0913
    session: AsyncSession,
    caller: PrincipalContext,
    owner_pair: tuple[uuid.UUID, uuid.UUID],
    doc_ids: tuple[uuid.UUID | None, uuid.UUID | None],
    locked_objs: dict[uuid.UUID, ObjectRecord],
    *,
    new_owner_kind: ObjectKind = ObjectKind.ISSUE,
) -> None:
    """Verify VIEW on parent docs, EDIT on source, and EDIT/COMMENT on target."""
    current_owner_id, new_owner_id = owner_pair
    for doc_id in doc_ids:
        if doc_id is None:
            continue
        d_obj = locked_objs.get(doc_id)
        if d_obj is None or d_obj.deleted_at is not None:
            not_found()
        if Capability.VIEW not in await evaluate_capabilities(session, caller, doc_id):
            not_found()

    cur_caps = await evaluate_capabilities(session, caller, current_owner_id)
    if Capability.VIEW not in cur_caps:
        not_found()
    if Capability.EDIT not in cur_caps:
        raise ProblemException(
            code="INSUFFICIENT_CAPABILITY",
            status=403,
            title="Insufficient Capability",
            detail="Re-parenting requires EDIT capability on the source resource.",
        )

    new_caps = await evaluate_capabilities(session, caller, new_owner_id)
    if Capability.VIEW not in new_caps:
        not_found()
    required_target_write = (
        Capability.EDIT | Capability.COMMENT
        if new_owner_kind == ObjectKind.ISSUE
        else Capability.EDIT
    )
    if not (new_caps & required_target_write):
        detail = (
            "Re-parenting requires EDIT or COMMENT capability on the target resource."
            if new_owner_kind == ObjectKind.ISSUE
            else "Re-parenting to a non-issue target requires EDIT capability."
        )
        raise ProblemException(
            code="INSUFFICIENT_CAPABILITY",
            status=403,
            title="Insufficient Capability",
            detail=detail,
        )


async def _validate_reparent_target_locks(
    session: AsyncSession,
    caller: PrincipalContext,
    att: Attachment,
    new_owner_id: uuid.UUID,
    new_owner_kind: ObjectKind,
) -> tuple[uuid.UUID, uuid.UUID | None, uuid.UUID | None, uuid.UUID]:
    """Lock owner and parent Doc records in sorted UUID order and verify caller permissions."""
    current_owner_id = att.owner_object_id
    if current_owner_id is None:
        raise ProblemException(
            code="ATTACHMENT_NOT_BOUND",
            status=422,
            title="Attachment Not Bound",
            detail="Unbound draft attachments must be bound on save rather than re-parented.",
        )

    current_doc_id = await _fetch_page_doc_id_if_page(
        session, current_owner_id, att.owner_object_type or ObjectKind.PROJECT
    )
    new_doc_id = await _fetch_page_doc_id_if_page(session, new_owner_id, new_owner_kind)
    lock_ids = sorted(
        {
            uid
            for uid in (current_owner_id, new_owner_id, current_doc_id, new_doc_id)
            if uid is not None
        },
        key=str,
    )
    locked_objs = {
        o.id: o
        for o in (
            await session.execute(
                select(ObjectRecord)
                .where(ObjectRecord.id.in_(lock_ids))
                .order_by(ObjectRecord.id.asc())
                .with_for_update(read=True)
            )
        )
        .scalars()
        .all()
    }

    cur_obj = locked_objs.get(current_owner_id)
    new_obj = locked_objs.get(new_owner_id)
    if (
        cur_obj is None
        or new_obj is None
        or cur_obj.deleted_at is not None
        or new_obj.deleted_at is not None
        or cur_obj.workspace_id != att.workspace_id
        or new_obj.workspace_id != att.workspace_id
        or new_obj.object_type != new_owner_kind
    ):
        not_found()

    if cur_obj.archived_at is not None or new_obj.archived_at is not None:
        raise ProblemException(
            code="OBJECT_ARCHIVED",
            status=409,
            title="Object Archived",
            detail="Cannot re-parent attachments to or from an archived resource.",
        )

    await _verify_reparent_caps(
        session,
        caller,
        (current_owner_id, new_owner_id),
        (current_doc_id, new_doc_id),
        locked_objs,
        new_owner_kind=new_owner_kind,
    )

    new_project_id = await _resolve_owner_project_id(session, new_obj)
    if new_project_id is None:
        raise ProblemException(
            code="CROSS_SCOPE_REPARENT_FORBIDDEN",
            status=422,
            title="Cross Scope Reparent Forbidden",
            detail="Cannot re-parent a project attachment onto a workspace-scoped resource.",
        )

    return current_owner_id, current_doc_id, new_doc_id, new_project_id


async def reparent_attachment(  # noqa: PLR0913
    session: AsyncSession,
    caller: PrincipalContext,
    attachment_id: uuid.UUID,
    *,
    new_owner_id: uuid.UUID,
    new_owner_type: ObjectKind | str,
    allow_access_widening: bool = False,
) -> Attachment:
    """Re-parent a bound attachment after SAVEPOINT ERA non-widening verification."""
    try:
        new_owner_kind = (
            new_owner_type
            if isinstance(new_owner_type, ObjectKind)
            else ObjectKind(str(new_owner_type))
        )
    except ValueError as exc:
        raise ProblemException(
            code="INVALID_OWNER_TYPE",
            status=422,
            title="Invalid Owner Type",
            detail="Target owner type cannot own attachments.",
        ) from exc

    if new_owner_kind not in _ALLOWED_OWNER_KINDS:
        raise ProblemException(
            code="INVALID_OWNER_TYPE",
            status=422,
            title="Invalid Owner Type",
            detail="Target owner type cannot own attachments.",
        )

    att = (
        await session.execute(
            select(Attachment).where(Attachment.id == attachment_id).with_for_update()
        )
    ).scalar_one_or_none()
    if att is None:
        not_found()

    (
        current_owner_id,
        current_doc_id,
        new_doc_id,
        new_project_id,
    ) = await _validate_reparent_target_locks(session, caller, att, new_owner_id, new_owner_kind)

    if current_owner_id == new_owner_id and att.owner_object_type == new_owner_kind:
        return att

    async with session.begin_nested():
        current_viewers = await _query_active_viewer_ids(session, current_owner_id)
        if current_doc_id is not None:
            current_viewers &= await _query_active_viewer_ids(session, current_doc_id)

        new_viewers = await _query_active_viewer_ids(session, new_owner_id)
        if new_doc_id is not None:
            new_viewers &= await _query_active_viewer_ids(session, new_doc_id)

        widened = new_viewers - current_viewers
        if widened:
            cur_caps = await evaluate_capabilities(session, caller, current_owner_id)
            if current_doc_id is not None:
                cur_caps = Capability(
                    cur_caps & await evaluate_capabilities(session, caller, current_doc_id)
                )
            can_widen = bool(cur_caps & (Capability.SHARE | Capability.ADMIN))
            if not allow_access_widening or not can_widen:
                widens_public = await _check_widens_public_exposure(session, widened)
                raise ProblemException(
                    code="ATTACHMENT_REPARENT_WIDENS_ACCESS",
                    status=409,
                    title="Attachment Re-Parenting Widens Access",
                    detail=(
                        "Binding referenced attachment(s) to the target resource would grant "
                        "read access to additional principals. Explicit SHARE or ADMIN capability "
                        "on the source resource is required to widen attachment access."
                    ),
                    extra={
                        "attachment_refs": [f"att_{att.id}"],
                        "widened_principal_count": len(widened),
                        "widens_public_exposure": widens_public,
                        "requires_capability": "SHARE",
                    },
                )

        from_owner_id = att.owner_object_id
        from_owner_type = (
            att.owner_object_type.value
            if isinstance(att.owner_object_type, ObjectKind)
            else str(att.owner_object_type)
        )
        att.owner_object_id = new_owner_id
        att.owner_object_type = new_owner_kind
        att.project_id = new_project_id
        att.issue_id = new_owner_id if new_owner_kind == ObjectKind.ISSUE else None
        await session.flush()

        await record_activity(
            session,
            workspace_id=att.workspace_id,
            object_id=new_owner_id,
            actor_principal_id=caller.principal_id,
            event_type=ActivityEventType.ATTACHMENT_REPARENTED,
            payload={
                "attachment_id": str(att.id),
                "from_owner_id": str(from_owner_id),
                "from_owner_type": from_owner_type,
                "to_owner_id": str(new_owner_id),
                "to_owner_type": new_owner_kind.value,
                "widened_principal_count": len(widened),
                "allow_access_widening": bool(allow_access_widening),
            },
        )

    return att


class AttachmentService:
    """Service orchestrating attachment upload, RLS verification, and signed URL generation."""

    def __init__(
        self,
        blob_store: LocalFilesystemBlobStore,
        session_hmac_key: bytes,
    ) -> None:
        """Initialize attachment service with storage backend and HMAC key."""
        self.blob_store = blob_store
        self.session_hmac_key = session_hmac_key

    async def require_attachment_view(
        self,
        session: AsyncSession,
        caller: PrincipalContext,
        attachment: Attachment,
    ) -> None:
        """Verify caller VIEW on attachment owner (and parent Doc) or draft uploader/admin."""
        await require_attachment_view(session, caller, attachment)

    async def upload_attachment(  # noqa: PLR0913, PLR0917
        self,
        session: AsyncSession,
        caller: PrincipalContext,
        project_id: uuid.UUID,
        workspace_id: uuid.UUID,
        issue_id: uuid.UUID | None,
        raw_filename: str,
        raw_bytes: bytes,
        declared_content_type: str | None,
    ) -> dict[str, Any]:
        """Validate, sanitize, persist, and record an attachment upload."""
        # 1. Magic-byte verification and content-type negotiation
        detected_type = sniff_media_type(
            raw_bytes[:4096],
            declared_content_type,
            raw_filename,
        )

        # 2. Decompression-bomb inspection and content-specific validation/re-encoding
        page_count: int | None = None
        if detected_type == "application/pdf":
            pdf_result = await sanitize_and_validate_pdf(raw_bytes)
            clean_bytes = pdf_result.clean_bytes
            blob_sha256 = pdf_result.blob_sha256
            byte_size = pdf_result.byte_size
            pixel_width = None
            pixel_height = None
            page_count = pdf_result.page_count
        else:
            processed = await sanitize_and_reencode_raster(raw_bytes, detected_type)
            clean_bytes = processed.clean_bytes
            blob_sha256 = processed.blob_sha256
            byte_size = processed.byte_size
            pixel_width = processed.pixel_width
            pixel_height = processed.pixel_height

        # 3. Content-addressed atomic filesystem storage under CAS advisory lock
        storage_key, _ = compute_storage_key(clean_bytes)
        await acquire_cas_storage_key_lock(session, storage_key)
        storage_key, _ = self.blob_store.store(clean_bytes)

        # 4. Safe filename handling for metadata row
        safe_db_filename = sanitize_original_filename(raw_filename)

        # 5. Database metadata persistence under RLS
        # Issue uploads bind immediately; project-scoped editor uploads start as unbound drafts.
        owner_id = issue_id if issue_id is not None else None
        owner_type = ObjectKind.ISSUE if issue_id is not None else None
        attachment = Attachment(
            workspace_id=workspace_id,
            project_id=project_id,
            issue_id=issue_id,
            owner_object_id=owner_id,
            owner_object_type=owner_type,
            uploaded_by_id=caller.principal_id,
            original_filename=safe_db_filename,
            content_type=detected_type,
            byte_size=byte_size,
            pixel_width=pixel_width,
            pixel_height=pixel_height,
            page_count=page_count,
            blob_sha256=blob_sha256,
            storage_key=storage_key,
        )
        session.add(attachment)
        await session.flush()

        # 6. Immutable Activity Ledger recording
        target_object_id = issue_id if issue_id is not None else project_id
        await record_activity(
            session,
            workspace_id=workspace_id,
            object_id=target_object_id,
            actor_principal_id=caller.principal_id,
            event_type=ActivityEventType.ATTACHMENT_UPLOADED,
            payload={
                "attachment_id": str(attachment.id),
                "original_filename": attachment.original_filename,
                "content_type": attachment.content_type,
                "byte_size": attachment.byte_size,
                "storage_key": attachment.storage_key,
            },
        )

        # 7. Mint initial 300s signed URL
        signed_url = sign_attachment_url(
            attachment.id,
            caller.principal_id,
            self.session_hmac_key,
            ttl_seconds=300,
        )

        # CASCADING CONTRACT [URI-02]: Canonical Markdown attachment URI (attachment://att_<uuid>).
        return {
            "id": attachment.id,
            "markdown_uri": f"attachment://att_{attachment.id}",
            "content_type": attachment.content_type,
            "byte_size": attachment.byte_size,
            "pixel_width": attachment.pixel_width,
            "pixel_height": attachment.pixel_height,
            "page_count": attachment.page_count,
            "signed_url": signed_url,
            "expires_in": 300,
        }

    async def get_attachment_or_404(
        self,
        session: AsyncSession,
        attachment_id: uuid.UUID,
    ) -> Attachment:
        """Fetch attachment row by ID or raise canonical 404."""
        stmt = select(Attachment).where(Attachment.id == attachment_id)
        attachment = (await session.execute(stmt)).scalar_one_or_none()
        if attachment is None:
            not_found()
        return attachment

    def mint_signed_url(
        self,
        attachment_id: uuid.UUID,
        principal_id: uuid.UUID,
    ) -> str:
        """Mint a 300s signed URL for an attachment and principal."""
        return sign_attachment_url(
            attachment_id,
            principal_id,
            self.session_hmac_key,
            ttl_seconds=300,
        )
