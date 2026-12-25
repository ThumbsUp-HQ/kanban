"""Attachment REST endpoints: upload, signed-url minting, and content serving (S5.4)."""

from __future__ import annotations

import contextlib
import email
import os
import re
import uuid
from dataclasses import replace
from typing import Annotated, Final

from fastapi import APIRouter, Depends, Query, Request, Response
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from database.models import Issue, ObjectRecord
from kanban.api.deps import (
    PrincipalContext,
    get_principal,
    get_rls_session,
    resolve_active_workspace_id,
)
from kanban.api.problems import ProblemException, not_found
from kanban.api.request_id import get_request_id
from kanban.api.timing import timing_floor
from kanban.api.v1.schemas.attachments import (
    AttachmentMetaResponse,
    AttachmentResponse,
    SignedUrlResponse,
)
from kanban.attachments.service import AttachmentService
from kanban.attachments.signing import verify_attachment_url
from kanban.attachments.sniff import (
    MAX_ATTACHMENT_BYTES,
    sanitize_content_disposition_filename,
)
from kanban.attachments.storage import LocalFilesystemBlobStore
from kanban.security.access_manifest import AccessManifest, build_attachment_access_manifest
from kanban.security.granular_permissions import (
    GranularPermission,
    evaluate_granular_permissions,
    require_permissions,
)
from kanban.security.permissions import Capability, evaluate_capabilities
from kanban.security.ratelimit import ATTACHMENT_UPLOAD_PRINCIPAL
from kanban.security.ratelimit.decorator import rate_limited
from kanban.services.projects import get_project_or_404
from kanban.storage_contracts import resolve_attachments_dir

router = APIRouter(tags=["attachments"])

Caller = Annotated[PrincipalContext, Depends(get_principal)]
Session = Annotated[AsyncSession, Depends(get_rls_session)]


async def _principal_rate_key(request: Request) -> list[str]:
    """Extract authenticated principal ID for upload rate limiting."""
    caller = await get_principal(request)
    return [str(caller.principal_id)]


def get_attachment_service(request: Request) -> AttachmentService:
    """Resolve or construct AttachmentService from application state."""
    service: AttachmentService | None = getattr(request.app.state, "attachment_service", None)
    if service is not None:
        return service

    blob_store: LocalFilesystemBlobStore | None = getattr(
        request.app.state, "attachment_blob_store", None
    )
    if blob_store is None:
        # CASCADING CONTRACT [STOR-02]: Unified canonical attachments directory (zero /tmp default).
        root_dir = resolve_attachments_dir(settings=getattr(request.app.state, "settings", None))
        blob_store = LocalFilesystemBlobStore(root_dir)
        request.app.state.attachment_blob_store = blob_store

    km = getattr(request.app.state, "key_material", None)
    if km is None:
        try:
            from kanban.security.keys import load_key_material  # noqa: PLC0415

            km = load_key_material()
        except Exception:  # noqa: BLE001
            km = None
    if km is not None:
        session_hmac_key = km.session_hmac_key
    elif os.environ.get("PYTEST_CURRENT_TEST"):
        session_hmac_key = b"\x00" * 32
    else:
        raise ProblemException(
            code="KEY_MATERIAL_UNAVAILABLE",
            status=500,
            title="Server Configuration Error",
            detail="Session HMAC key material is not configured",
        )

    service = AttachmentService(blob_store, session_hmac_key)
    request.app.state.attachment_service = service
    return service


def _parse_multipart_body(
    content_type_header: str,
    body_bytes: bytes,
) -> tuple[str, str | None, uuid.UUID | None, bytes]:
    """Parse multipart form-data payload using standard MIME parser."""
    raw_filename = "attachment"
    declared_content_type: str | None = None
    target_issue_id: uuid.UUID | None = None
    raw_file_bytes = body_bytes

    msg_bytes = b"Content-Type: " + content_type_header.encode("latin-1") + b"\r\n\r\n" + body_bytes
    parsed_msg = email.message_from_bytes(msg_bytes)
    if parsed_msg.is_multipart():
        parts = parsed_msg.get_payload()
        if isinstance(parts, list):
            for part in parts:
                if not isinstance(part, email.message.Message):
                    continue
                name = part.get_param("name", header="content-disposition")
                payload_raw = part.get_payload(decode=True)
                if not isinstance(payload_raw, bytes):
                    continue
                if name == "issue_id":
                    issue_val = payload_raw.decode("utf-8", errors="replace").strip()
                    if issue_val:
                        with contextlib.suppress(ValueError):
                            target_issue_id = uuid.UUID(issue_val)
                elif name in ("file", "attachment") or part.get_filename():
                    raw_filename = part.get_filename() or raw_filename
                    declared_content_type = part.get_content_type()
                    raw_file_bytes = payload_raw

    return raw_filename, declared_content_type, target_issue_id, raw_file_bytes


def _parse_raw_upload_request(
    request: Request,
    body_bytes: bytes,
) -> tuple[str, str | None, uuid.UUID | None, bytes]:
    """Parse raw binary upload stream extracting headers and query params."""
    content_type_header = request.headers.get("content-type", "")
    declared_content_type = content_type_header.split(";")[0].strip() or None
    raw_filename = "attachment"
    target_issue_id: uuid.UUID | None = None

    if "x-filename" in request.headers:
        raw_filename = request.headers["x-filename"]
    elif "content-disposition" in request.headers:
        cd = request.headers["content-disposition"]
        match = re.search(r'filename\*?=(?:UTF-8\'\')?"?([^";]+)"?', cd, re.IGNORECASE)
        if match:
            raw_filename = match.group(1)
    elif "filename" in request.query_params:
        raw_filename = request.query_params["filename"]

    if "issue_id" in request.query_params:
        with contextlib.suppress(ValueError):
            target_issue_id = uuid.UUID(request.query_params["issue_id"])

    return raw_filename, declared_content_type, target_issue_id, body_bytes


def _parse_upload_body(
    request: Request,
    body_bytes: bytes,
) -> tuple[str, str | None, uuid.UUID | None, bytes]:
    """Dispatch payload parsing based on content-type header."""
    content_type_header = request.headers.get("content-type", "")
    if "multipart/form-data" in content_type_header.lower():
        raw_fn, decl_ct, target_id, raw_bytes = _parse_multipart_body(
            content_type_header, body_bytes
        )
    else:
        raw_fn, decl_ct, target_id, raw_bytes = _parse_raw_upload_request(request, body_bytes)

    if len(raw_bytes) > MAX_ATTACHMENT_BYTES:
        raise ProblemException(
            code="PAYLOAD_TOO_LARGE",
            status=413,
            title="Payload Too Large",
            detail=f"Attachment payload exceeds {MAX_ATTACHMENT_BYTES} bytes",
        )
    return raw_fn, decl_ct, target_id, raw_bytes


async def _read_stream_payload(request: Request) -> bytes:
    """Stream request body enforcing MAX_ATTACHMENT_BYTES limit."""
    chunks: list[bytes] = []
    total_bytes = 0
    async for chunk in request.stream():
        total_bytes += len(chunk)
        if total_bytes > MAX_ATTACHMENT_BYTES:
            raise ProblemException(
                code="PAYLOAD_TOO_LARGE",
                status=413,
                title="Payload Too Large",
                detail=f"Attachment exceeds maximum allowed size of {MAX_ATTACHMENT_BYTES} bytes",
            )
        chunks.append(chunk)

    body_bytes = b"".join(chunks)
    if not body_bytes:
        raise ProblemException(
            code="MIME_MISMATCH_OR_UNSUPPORTED",
            status=415,
            title="Unsupported Media Type",
            detail="Attachment payload is empty",
        )
    return body_bytes


async def _verify_project_upload_precheck(
    session: AsyncSession,
    caller: PrincipalContext,
    project_id: uuid.UUID,
) -> None:
    """Enforce project-level upload capability/permission pre-stream before buffering body."""
    caps = await evaluate_capabilities(session, caller, project_id)
    if not (caps & (Capability.COMMENT | Capability.EDIT)):
        raise ProblemException(
            code="INSUFFICIENT_CAPABILITY",
            status=403,
            title="Insufficient Capability",
            detail="Uploading attachments requires COMMENT or EDIT capability on target project",
        )
    active_ws_id = resolve_active_workspace_id(session, caller)
    perms = await evaluate_granular_permissions(
        session,
        caller,
        active_ws_id,
        project_id=project_id,
    )
    allowed_precheck = {
        GranularPermission.ISSUE_COMMENT.value,
        GranularPermission.FIELD_ATTACH_FILES.value,
    }
    if not (perms & allowed_precheck):
        missing = sorted(allowed_precheck)
        raise ProblemException(
            code="INSUFFICIENT_PERMISSION",
            status=403,
            title="Insufficient Permission",
            detail=f"Missing required permission(s): {', '.join(missing)}",
            extra={"missing_permissions": missing},
        )


async def _verify_upload_permissions(
    session: AsyncSession,
    caller: PrincipalContext,
    project_id: uuid.UUID,
    target_issue_id: uuid.UUID | None,
) -> None:
    """Enforce upload permissions on project and optional issue."""
    active_ws_id = resolve_active_workspace_id(session, caller)
    if target_issue_id is not None:
        row = (
            await session.execute(
                select(Issue, ObjectRecord)
                .join(ObjectRecord, ObjectRecord.id == Issue.id)
                .where(
                    Issue.id == target_issue_id,
                    Issue.project_id == project_id,
                    Issue.workspace_id == active_ws_id,
                    ObjectRecord.deleted_at.is_(None),
                )
            )
        ).first()
        if row is None:
            not_found()
        _issue, obj = row
        issue_caps = await evaluate_capabilities(session, caller, target_issue_id)
        if Capability.VIEW not in issue_caps:
            not_found()
        if obj.archived_at is not None:
            raise ProblemException(
                code="ISSUE_ARCHIVED",
                status=409,
                title="Issue Archived",
                detail="Archived issues are read-only and cannot accept attachments",
            )
        issue_perms = await evaluate_granular_permissions(
            session,
            caller,
            active_ws_id,
            project_id=project_id,
            object_id=target_issue_id,
        )
        can_comment = (
            Capability.COMMENT in issue_caps
            and GranularPermission.ISSUE_COMMENT.value in issue_perms
        )
        can_edit_attach = (
            Capability.EDIT in issue_caps
            and GranularPermission.FIELD_ATTACH_FILES.value in issue_perms
        )
        if not (can_comment or can_edit_attach):
            if not (issue_caps & (Capability.COMMENT | Capability.EDIT)):
                raise ProblemException(
                    code="INSUFFICIENT_CAPABILITY",
                    status=403,
                    title="Insufficient Capability",
                    detail=(
                        "Uploading attachments requires COMMENT or EDIT capability on target issue"
                    ),
                )
            missing_issue = sorted(
                {
                    GranularPermission.ISSUE_COMMENT.value,
                    GranularPermission.FIELD_ATTACH_FILES.value,
                }
            )
            raise ProblemException(
                code="INSUFFICIENT_PERMISSION",
                status=403,
                title="Insufficient Permission",
                detail=f"Missing required permission(s): {', '.join(missing_issue)}",
                extra={"missing_permissions": missing_issue},
            )
        return

    await require_permissions(
        session,
        caller,
        active_ws_id,
        {GranularPermission.FIELD_ATTACH_FILES.value},
        project_id=project_id,
        object_readable=True,
    )
    proj_caps = await evaluate_capabilities(session, caller, project_id)
    if Capability.EDIT not in proj_caps:
        raise ProblemException(
            code="INSUFFICIENT_CAPABILITY",
            status=403,
            title="Insufficient Capability",
            detail="Uploading project attachments requires EDIT capability",
        )


_SAFE_ATTACHMENT_MEDIA_TYPES: Final[dict[str, str]] = {
    "image/png": "image/png",
    "image/jpeg": "image/jpeg",
    "image/webp": "image/webp",
    "image/avif": "image/avif",
    "image/gif": "image/gif",
    "image/svg+xml": "image/svg+xml",
    "application/pdf": "application/pdf",
}


def _build_raster_attachment_response(
    content: bytes,
    safe_media_type: str,
    headers: dict[str, str],
) -> Response:
    if safe_media_type == "image/png":
        return Response(content=content, media_type="image/png", headers=headers)
    if safe_media_type == "image/jpeg":
        return Response(content=content, media_type="image/jpeg", headers=headers)
    if safe_media_type == "image/webp":
        return Response(content=content, media_type="image/webp", headers=headers)
    if safe_media_type == "image/avif":
        return Response(content=content, media_type="image/avif", headers=headers)
    return Response(content=content, media_type="image/gif", headers=headers)


def _build_attachment_response(
    *,
    content: bytes,
    raw_content_type: str | None,
    original_filename: str,
    request: Request,
    headers: dict[str, str],
) -> Response:
    safe_media_type = _SAFE_ATTACHMENT_MEDIA_TYPES.get(
        raw_content_type or "", "application/octet-stream"
    )
    safe_filename = sanitize_content_disposition_filename(original_filename, safe_media_type)
    is_download_requested = request.query_params.get("download") == "1"

    if safe_media_type == "image/svg+xml":
        headers["Content-Security-Policy"] = "default-src 'none'; sandbox"
        headers["Vary"] = "Sec-Fetch-Dest"
        sec_dest = (request.headers.get("sec-fetch-dest") or "").strip().lower()
        disposition = (
            f'inline; filename="{safe_filename}"'
            if sec_dest == "image" and not is_download_requested
            else f'attachment; filename="{safe_filename}"'
        )
    elif safe_media_type == "application/pdf":
        headers["Content-Security-Policy"] = "default-src 'none'; sandbox"
        disposition = f'attachment; filename="{safe_filename}"'
    elif safe_media_type == "application/octet-stream" or is_download_requested:
        disposition = f'attachment; filename="{safe_filename}"'
    else:
        disposition = f'inline; filename="{safe_filename}"'
    headers["Content-Disposition"] = disposition

    if safe_media_type in ("image/png", "image/jpeg", "image/webp", "image/avif", "image/gif"):
        return _build_raster_attachment_response(content, safe_media_type, headers)
    if safe_media_type == "image/svg+xml":
        return Response(content=content, media_type="image/svg+xml", headers=headers)
    if safe_media_type == "application/pdf":
        return Response(content=content, media_type="application/pdf", headers=headers)
    return Response(content=content, media_type="application/octet-stream", headers=headers)


@router.post(
    "/projects/{project_ref}/attachments",
    status_code=201,
    response_model=AttachmentResponse,
    summary="Upload media attachment",
    dependencies=[Depends(rate_limited(ATTACHMENT_UPLOAD_PRINCIPAL, key_func=_principal_rate_key))],
)
async def upload_attachment(
    project_ref: str,
    request: Request,
    caller: Caller,
    session: Session,
) -> AttachmentResponse:
    """Stream and validate attachment upload with decompression-bomb guards and metadata strip."""
    active_ws_id = resolve_active_workspace_id(session, caller)
    scoped_caller = (
        replace(caller, workspace_id=active_ws_id)
        if caller.workspace_id != active_ws_id
        else caller
    )
    project = await get_project_or_404(session, scoped_caller, project_ref)
    await _verify_project_upload_precheck(session, scoped_caller, project.id)
    body_bytes = await _read_stream_payload(request)
    raw_fn, decl_ct, target_issue_id, raw_bytes = _parse_upload_body(request, body_bytes)
    await _verify_upload_permissions(session, scoped_caller, project.id, target_issue_id)

    service = get_attachment_service(request)
    result = await service.upload_attachment(
        session=session,
        caller=scoped_caller,
        project_id=project.id,
        workspace_id=active_ws_id,
        issue_id=target_issue_id,
        raw_filename=raw_fn,
        raw_bytes=raw_bytes,
        declared_content_type=decl_ct,
    )

    return AttachmentResponse(**result)


@router.post(
    "/attachments/{attachment_id}/signed-url",
    response_model=SignedUrlResponse,
    summary="Mint signed URL for attachment",
)
async def create_signed_url(
    attachment_id: uuid.UUID,
    caller: Caller,
    session: Session,
    request: Request,
) -> SignedUrlResponse:
    """Verify Capability.VIEW on owning resource and mint 300s signed URL."""
    async with timing_floor(floor_ms=25.0):
        service = get_attachment_service(request)
        attachment = await service.get_attachment_or_404(session, attachment_id)
        await service.require_attachment_view(session, caller, attachment)
        url = service.mint_signed_url(attachment.id, caller.principal_id)
        return SignedUrlResponse(signed_url=url, expires_in=300)


@router.get(
    "/attachments/{attachment_id}/access",
    response_model=AccessManifest,
    summary="Retrieve anti-enumeration access manifest for an attachment",
)
async def get_attachment_access(
    attachment_id: uuid.UUID,
    request: Request,
    caller: Caller,
    session: Session,
) -> AccessManifest:
    """Retrieve AccessManifest for an attachment enforcing live owner VIEW and timing floor."""
    async with timing_floor(floor_ms=25.0):
        service = get_attachment_service(request)
        attachment = await service.get_attachment_or_404(session, attachment_id)
        await service.require_attachment_view(session, caller, attachment)
        return await build_attachment_access_manifest(
            session, caller, attachment, request_id=get_request_id()
        )


@router.get(
    "/attachments/{attachment_id}/meta",
    response_model=AttachmentMetaResponse,
    summary="Retrieve attachment metadata",
)
async def get_attachment_meta(
    attachment_id: uuid.UUID,
    request: Request,
    caller: Caller,
    session: Session,
) -> AttachmentMetaResponse:
    """Retrieve attachment metadata enforcing caller VIEW capability."""
    async with timing_floor(floor_ms=25.0):
        service = get_attachment_service(request)
        attachment = await service.get_attachment_or_404(session, attachment_id)
        await service.require_attachment_view(session, caller, attachment)
        sha_hex = attachment.blob_sha256.hex() if attachment.blob_sha256 else ""
        return AttachmentMetaResponse(
            id=attachment.id,
            original_filename=attachment.original_filename,
            content_type=attachment.content_type,
            byte_size=attachment.byte_size,
            page_count=attachment.page_count,
            blob_sha256=sha_hex,
        )


@router.get(
    "/attachments/{attachment_id}",
    summary="Retrieve attachment blob directly for authenticated caller",
)
async def get_attachment_direct(
    attachment_id: uuid.UUID,
    request: Request,
    caller: Caller,
    session: Session,
) -> Response:
    """Retrieve attachment content blob enforcing caller capability and .svg sandbox shield."""
    async with timing_floor(floor_ms=25.0):
        service = get_attachment_service(request)
        attachment = await service.get_attachment_or_404(session, attachment_id)
        await service.require_attachment_view(session, caller, attachment)
        blob_bytes = service.blob_store.read(attachment.storage_key)

    headers: dict[str, str] = {
        "X-Content-Type-Options": "nosniff",
        "Cross-Origin-Resource-Policy": "same-origin",
        "Cache-Control": "private, max-age=300",
    }

    return _build_attachment_response(
        content=blob_bytes,
        raw_content_type=attachment.content_type,
        original_filename=attachment.original_filename,
        request=request,
        headers=headers,
    )


@router.get(
    "/attachments/{attachment_id}/content",
    summary="Retrieve attachment blob content",
)
async def get_attachment_content(  # noqa: PLR0913, PLR0917
    attachment_id: uuid.UUID,
    exp: Annotated[int, Query(description="Signature expiration timestamp")],
    p: Annotated[str, Query(description="Authorized principal ID")],
    sig: Annotated[str, Query(description="HMAC-SHA256 signature")],
    request: Request,
    caller: Caller,
    session: Session,
) -> Response:
    """Retrieve attachment content blob enforcing signature, live RLS, and .svg sandbox shield."""
    # 1. Reject expired or invalid signature BEFORE any DB or disk access
    service = get_attachment_service(request)
    if not verify_attachment_url(
        attachment_id=attachment_id,
        principal_id=p,
        exp=exp,
        sig=sig,
        session_hmac_key=service.session_hmac_key,
    ):
        raise ProblemException(
            code="INVALID_SIGNED_URL",
            status=403,
            title="Invalid Signed URL",
            detail="Signed URL has expired or has an invalid signature",
        )

    # 2. Verify active authenticated principal matches p
    if str(caller.principal_id) != str(p):
        raise ProblemException(
            code="INVALID_SIGNED_URL",
            status=403,
            title="Forbidden",
            detail="Signed URL principal does not match authenticated caller",
        )

    # 3. Live RLS re-verification inside timing floor
    async with timing_floor(floor_ms=25.0):
        attachment = await service.get_attachment_or_404(session, attachment_id)
        await service.require_attachment_view(session, caller, attachment)
        blob_bytes = service.blob_store.read(attachment.storage_key)

    # 4. Mandatory HTTP response headers
    headers: dict[str, str] = {
        "X-Content-Type-Options": "nosniff",
        "Cross-Origin-Resource-Policy": "same-origin",
        "Cache-Control": "private, max-age=300",
    }

    return _build_attachment_response(
        content=blob_bytes,
        raw_content_type=attachment.content_type,
        original_filename=attachment.original_filename,
        request=request,
        headers=headers,
    )
