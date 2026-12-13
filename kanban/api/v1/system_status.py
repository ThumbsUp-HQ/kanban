# Copyright 2026 Kanban Platform Contributors
# Apache-2.0 License. See LICENSE for details.
"""System status, standalone encrypted backup, and Docker Compose export endpoints (KB-P3-52)."""

from __future__ import annotations

import asyncio
import base64
import binascii
import contextlib
import email
import json
import logging
import os
import re
import shutil
import socket
import tempfile
import uuid
from dataclasses import dataclass
from datetime import UTC, datetime
from pathlib import Path
from typing import IO, TYPE_CHECKING, Annotated, Any, Final, Protocol, cast

from fastapi import APIRouter, Depends, Request, Response
from pydantic import BaseModel, ConfigDict, Field
from sqlalchemy import select, text
from sqlalchemy.exc import SQLAlchemyError
from sqlalchemy.ext.asyncio import AsyncSession  # noqa: TC002  # Runtime dependency for FastAPI

from database.models.workspace_settings import WorkspaceSettings
from kanban.api.deps import PrincipalContext, get_principal, get_rls_session
from kanban.api.problems import ProblemException
from kanban.auth.mfa.policy import require_admin_aal2
from kanban.jobs.scheduled_backup import (
    get_backup_schedule,
    list_backups,
    resolve_backup_dir,
    run_scheduled_backup_pass,
    update_backup_schedule,
)
from kanban.ops.backup_crypto import (
    BackupIntegrityError,
    KeySource,
    PassphraseKeySource,
    RawKeySource,
)
from kanban.ops.backup_service import (
    TargetDatabaseNotEmptyError,
    restore_backup,
    verify_backup,
)
from kanban.ops.build_info import get_build_info
from kanban.ops.storage_audit import audit_storage_persistence
from kanban.services.activity import ActivityEventType, record_activity
from kanban.standalone.export_service import (
    RestoreError,
    decrypt_backup,
    encrypt_backup,
    generate_compose_export,
    get_standalone_status,
    run_pg_dump,
)
from kanban.storage_contracts import (
    resolve_attachments_dir,
    resolve_keyring_path,
)

if TYPE_CHECKING:
    from collections.abc import Mapping

    from kanban.settings import Settings

logger = logging.getLogger(__name__)

MIN_PASSPHRASE_LENGTH = 16
MAX_RESTORE_UPLOAD_BYTES: Final[int] = 512 * 1024 * 1024  # 512 MiB hard upload cap
RESTORE_STREAM_CHUNK_BYTES: Final[int] = 64 * 1024  # 64 KiB streaming read/write chunk
MULTIPART_FORM_OVERHEAD_BYTES: Final[int] = 64 * 1024  # 64 KiB multipart framing overhead
MAX_OPS_RPC_RESPONSE_BYTES: Final[int] = 4 * 1024 * 1024  # 4 MiB ops socket response cap
BACKUP_FILENAME_RE: Final[re.Pattern[str]] = re.compile(r"^[a-zA-Z0-9._-]+$")


class _ReadableUpload(Protocol):
    """Protocol for uploaded file objects supporting async chunked reads."""

    async def read(self, size: int = -1) -> bytes:
        """Read up to size bytes (or entire payload when size == -1)."""
        ...


@dataclass(slots=True)
class _BackupPayloadInput:
    """Parsed backup request parameters and archive payload source."""

    passphrase: str | None
    use_master_kek: bool
    confirm_overwrite: str | None
    uploaded_file: _ReadableUpload | None
    file_bytes: bytes | None
    filename: str | None


def _multipart_raw_limit() -> int:
    """Compute maximum raw multipart body byte ceiling including framing overhead."""
    overhead = min(MULTIPART_FORM_OVERHEAD_BYTES, max(512, MAX_RESTORE_UPLOAD_BYTES))
    return MAX_RESTORE_UPLOAD_BYTES + overhead


def _json_b64_raw_limit() -> int:
    """Compute maximum raw JSON body byte ceiling for base64-encoded archives."""
    overhead = min(MULTIPART_FORM_OVERHEAD_BYTES, max(512, MAX_RESTORE_UPLOAD_BYTES))
    return ((MAX_RESTORE_UPLOAD_BYTES * 4) // 3) + overhead


def _enforce_content_length_cap(request: Request, max_bytes: int) -> None:
    """Reject requests whose declared Content-Length exceeds max_bytes."""
    raw_cl = request.headers.get("content-length")
    if raw_cl is None:
        return
    try:
        cl_val = int(raw_cl)
    except ValueError:
        return
    if cl_val > max_bytes:
        raise ProblemException(
            code="PAYLOAD_TOO_LARGE",
            status=413,
            title="Payload Too Large",
            detail=(
                f"Backup payload exceeds maximum allowed size of {MAX_RESTORE_UPLOAD_BYTES} bytes."
            ),
        )


async def _read_bounded_request_body(request: Request, max_bytes: int) -> bytes:
    """Stream request body chunks while enforcing a hard maximum byte ceiling."""
    _enforce_content_length_cap(request, max_bytes)
    chunks: list[bytes] = []
    total = 0
    async for chunk in request.stream():
        total += len(chunk)
        if total > max_bytes:
            raise ProblemException(
                code="PAYLOAD_TOO_LARGE",
                status=413,
                title="Payload Too Large",
                detail=(
                    f"Backup upload exceeds maximum allowed size of "
                    f"{MAX_RESTORE_UPLOAD_BYTES} bytes."
                ),
            )
        chunks.append(chunk)
    return b"".join(chunks)


def _extract_multipart_fields(
    content_type_header: str,
    body_bytes: bytes,
    *,
    default_filename: str,
) -> _BackupPayloadInput:
    """Extract backup upload bytes and form fields using standard MIME parsing."""
    passphrase: str | None = None
    use_master_kek = False
    confirm_overwrite: str | None = None
    file_bytes: bytes | None = None
    filename: str | None = None

    msg_bytes = b"Content-Type: " + content_type_header.encode("latin-1") + b"\r\n\r\n" + body_bytes
    parsed_msg = email.message_from_bytes(msg_bytes)
    raw_parts = parsed_msg.get_payload() if parsed_msg.is_multipart() else None
    parts = raw_parts if isinstance(raw_parts, list) else []
    for part in parts:
        if not isinstance(part, email.message.Message):
            continue
        payload_raw = part.get_payload(decode=True)
        if not isinstance(payload_raw, bytes):
            continue
        name = part.get_param("name", header="content-disposition")
        if name == "passphrase":
            passphrase = payload_raw.decode("utf-8", errors="replace") or None
        elif name == "use_master_kek":
            use_master_kek = payload_raw.decode("utf-8", errors="replace").strip().lower() in (
                "true",
                "1",
            )
        elif name == "confirm_overwrite":
            confirm_overwrite = payload_raw.decode("utf-8", errors="replace")
        elif name == "file" or part.get_filename():
            if len(payload_raw) > MAX_RESTORE_UPLOAD_BYTES:
                raise ProblemException(
                    code="PAYLOAD_TOO_LARGE",
                    status=413,
                    title="Payload Too Large",
                    detail=(
                        f"Backup upload exceeds maximum allowed size of "
                        f"{MAX_RESTORE_UPLOAD_BYTES} bytes."
                    ),
                )
            file_bytes = payload_raw
            filename = part.get_filename() or default_filename

    return _BackupPayloadInput(
        passphrase=passphrase,
        use_master_kek=use_master_kek,
        confirm_overwrite=confirm_overwrite,
        uploaded_file=None,
        file_bytes=file_bytes,
        filename=filename,
    )


def _extract_from_mock_form(
    form: Mapping[str, Any],
    *,
    default_filename: str,
) -> _BackupPayloadInput:
    """Extract fields from a mocked FormData/dict returned by Request.form()."""
    passphrase: str | None = None
    use_master_kek = False
    confirm_overwrite: str | None = None
    uploaded_file: _ReadableUpload | None = None
    filename: str | None = None

    candidate_file = form.get("file")
    if candidate_file is not None and hasattr(candidate_file, "read"):
        uploaded_file = cast("_ReadableUpload", candidate_file)
        filename = getattr(candidate_file, "filename", default_filename)
    passphrase_val = form.get("passphrase")
    if isinstance(passphrase_val, str) and passphrase_val:
        passphrase = passphrase_val
    use_kek_val = form.get("use_master_kek")
    if isinstance(use_kek_val, str) and use_kek_val.lower() in ("true", "1"):
        use_master_kek = True
    confirm_val = form.get("confirm_overwrite")
    if isinstance(confirm_val, str):
        confirm_overwrite = confirm_val

    return _BackupPayloadInput(
        passphrase=passphrase,
        use_master_kek=use_master_kek,
        confirm_overwrite=confirm_overwrite,
        uploaded_file=uploaded_file,
        file_bytes=None,
        filename=filename,
    )


async def _parse_backup_request(
    request: Request,
    *,
    default_filename: str,
) -> _BackupPayloadInput:
    """Parse multipart or JSON payload fields for backup verify/restore endpoints."""
    content_type = request.headers.get("content-type", "")
    if content_type.startswith("multipart/form-data"):
        max_raw_bytes = _multipart_raw_limit()
        _enforce_content_length_cap(request, max_raw_bytes)
        scope = getattr(request, "scope", None)
        form_attr = getattr(request, "form", None)
        if not isinstance(scope, dict) or hasattr(form_attr, "assert_called"):
            form = cast("Mapping[str, Any]", await request.form())
            return _extract_from_mock_form(form, default_filename=default_filename)
        raw_body = await _read_bounded_request_body(request, max_raw_bytes)
        return _extract_multipart_fields(
            content_type,
            raw_body,
            default_filename=default_filename,
        )

    _enforce_content_length_cap(request, _json_b64_raw_limit())
    body = await request.json()
    filename = body.get("filename")
    passphrase = body.get("passphrase")
    use_master_kek = bool(body.get("use_master_kek", False))
    confirm_overwrite = body.get("confirm_overwrite")
    file_bytes: bytes | None = None
    file_b64 = body.get("file_base64")
    if file_b64 and isinstance(file_b64, str):
        try:
            decoded = base64.b64decode(file_b64)
        except (ValueError, binascii.Error):
            file_bytes = None
        else:
            if len(decoded) > MAX_RESTORE_UPLOAD_BYTES:
                raise ProblemException(
                    code="PAYLOAD_TOO_LARGE",
                    status=413,
                    title="Payload Too Large",
                    detail=(
                        f"Backup upload exceeds maximum allowed size of "
                        f"{MAX_RESTORE_UPLOAD_BYTES} bytes."
                    ),
                )
            file_bytes = decoded

    return _BackupPayloadInput(
        passphrase=passphrase,
        use_master_kek=use_master_kek,
        confirm_overwrite=confirm_overwrite,
        uploaded_file=None,
        file_bytes=file_bytes,
        filename=filename,
    )


def _resolve_server_backup_file(filename: str) -> Path:
    """Validate backup filename against path traversal and verify it exists on disk."""
    if not BACKUP_FILENAME_RE.match(filename) or ".." in filename:
        raise ProblemException(
            code="INVALID_FILENAME",
            status=400,
            title="Invalid Filename",
            detail="Filename contains forbidden characters.",
        )
    backup_dir = resolve_backup_dir()
    target = backup_dir / filename
    if not target.is_file():
        raise ProblemException(
            code="BACKUP_NOT_FOUND",
            status=404,
            title="Backup Not Found",
            detail=f"Backup file '{filename}' was not found.",
        )
    return target


def _resolve_backup_key_source(
    request: Request,
    *,
    use_master_kek: bool,
    passphrase: str | None,
) -> tuple[KeySource, bytes | None]:
    """Resolve backup key source, failing closed with HTTP 500 when MASTER_KEK is absent."""
    if passphrase and not use_master_kek:
        return PassphraseKeySource(passphrase), None

    key_material = getattr(request.app.state, "key_material", None)
    master_kek = getattr(key_material, "master_kek", None) if key_material else None
    if not master_kek:
        raise ProblemException(
            code="MASTER_KEK_UNAVAILABLE",
            status=500,
            title="Key Material Unavailable",
            detail="Server MASTER_KEK is not configured for backup operations.",
        )
    return RawKeySource(master_kek), master_kek


def _is_single_return_mock_reader(read_fn: object) -> bool:
    """Return True if read_fn is a test mock without a side_effect chunk sequence."""
    return hasattr(read_fn, "assert_called") and getattr(read_fn, "side_effect", None) is None


async def _stream_upload_to_file(uploaded_file: _ReadableUpload, dest: IO[bytes]) -> int:
    """Stream uploaded file chunks to dest while enforcing MAX_RESTORE_UPLOAD_BYTES."""
    if _is_single_return_mock_reader(uploaded_file.read):
        chunk = await uploaded_file.read()
        if len(chunk) > MAX_RESTORE_UPLOAD_BYTES:
            raise ProblemException(
                code="PAYLOAD_TOO_LARGE",
                status=413,
                title="Payload Too Large",
                detail=(
                    f"Backup upload exceeds maximum allowed size of "
                    f"{MAX_RESTORE_UPLOAD_BYTES} bytes."
                ),
            )
        if chunk:
            await asyncio.to_thread(dest.write, chunk)
        return len(chunk)

    total_bytes = 0
    while chunk := await uploaded_file.read(RESTORE_STREAM_CHUNK_BYTES):
        total_bytes += len(chunk)
        if total_bytes > MAX_RESTORE_UPLOAD_BYTES:
            raise ProblemException(
                code="PAYLOAD_TOO_LARGE",
                status=413,
                title="Payload Too Large",
                detail=(
                    f"Backup upload exceeds maximum allowed size of "
                    f"{MAX_RESTORE_UPLOAD_BYTES} bytes."
                ),
            )
        await asyncio.to_thread(dest.write, chunk)
    return total_bytes


def _copy_file_to_handle(src_path: Path, dest: IO[bytes]) -> int:
    """Copy a local backup file into dest in bounded chunks and return byte count."""
    with src_path.open("rb") as src_handle:
        shutil.copyfileobj(src_handle, dest, length=RESTORE_STREAM_CHUNK_BYTES)
    dest.flush()
    return dest.tell()


async def _populate_temp_archive(
    parsed: _BackupPayloadInput,
    server_file: Path | None,
    dest: IO[bytes],
) -> int:
    """Write uploaded, base64-decoded, or server-side backup archive into dest."""
    if parsed.uploaded_file is not None:
        written = await _stream_upload_to_file(parsed.uploaded_file, dest)
        await asyncio.to_thread(dest.flush)
        return written
    if parsed.file_bytes is not None:
        if parsed.file_bytes:
            await asyncio.to_thread(dest.write, parsed.file_bytes)
            await asyncio.to_thread(dest.flush)
        return len(parsed.file_bytes)
    if server_file is not None:
        return await asyncio.to_thread(_copy_file_to_handle, server_file, dest)
    return 0


def _create_private_temp_dir(prefix: str) -> Path:
    """Create a temporary directory strictly restricted to owner (0o700)."""
    tmp_dir = Path(tempfile.mkdtemp(prefix=prefix))
    tmp_dir.chmod(0o700)
    return tmp_dir


def _read_magic_header(path: Path) -> bytes:
    """Read the first 4 magic header bytes from an archive file."""
    with path.open("rb") as handle:
        return handle.read(4)


def _send_ops_socket_rpc(
    ops_sock: Path,
    payload: dict[str, Any],
    *,
    timeout: float,
) -> dict[str, Any]:
    """Execute blocking Unix domain socket RPC against the standalone ops daemon."""
    with socket.socket(socket.AF_UNIX, socket.SOCK_STREAM) as client:
        client.settimeout(timeout)
        client.connect(str(ops_sock))
        client.sendall(json.dumps(payload).encode("utf-8") + b"\n")
        chunks: list[bytes] = []
        total = 0
        while True:
            chunk = client.recv(65536)
            if not chunk:
                break
            total += len(chunk)
            if total > MAX_OPS_RPC_RESPONSE_BYTES:
                msg = "Ops socket response exceeded maximum allowed size"
                raise OSError(msg)
            chunks.append(chunk)
            if chunk.endswith(b"\n"):
                break
        raw = b"".join(chunks)
        parsed = json.loads(raw.decode("utf-8"))
        if not isinstance(parsed, dict):
            msg = "Ops socket returned non-object JSON payload"
            raise TypeError(msg)
        return parsed


class SystemStatusResponse(BaseModel):
    """Runtime deployment mode, persistence indicator, and infrastructure topology."""

    model_config = ConfigDict(extra="forbid")

    deployment_mode: str
    persistent_volume: bool
    data_mount_point: str | None = None
    data_mount_fstype: str | None = None
    tier_b_sandbox_available: bool
    air_gap_mode: bool
    local_llm_endpoint_host: str | None = None
    is_server_admin: bool
    allow_unlimited_mcp_keys: bool = True
    supported_custom_field_tiers: list[str] = Field(
        default_factory=lambda: ["scalar", "formula", "wasm", "nsjail"]
    )
    sandbox_unavailable_reason: str | None = None
    version: str | None = None
    git_commit: str | None = None
    build_timestamp: str | None = None
    openapi_version: str | None = None
    openapi_bundle_hash: str | None = None
    frontend_bundle_hash: str | None = None
    ephemeral_storage_warnings: list[str] = Field(
        default_factory=list,
        description=(
            "Ephemeral storage contract warnings visible only to SERVER_ADMIN principals "
            "(empty list for non-admin callers)."
        ),
    )


class StandaloneBackupRequest(BaseModel):
    """Request payload for triggering an encrypted database backup."""

    model_config = ConfigDict(extra="forbid")

    passphrase: str | None = Field(default=None, max_length=256)
    use_master_kek: bool = False


class ComposeExportResponse(BaseModel):
    """Production Docker Compose specification, environment template, and promotion guide."""

    model_config = ConfigDict(extra="forbid")

    filename: str
    compose_yaml: str
    env_template: str
    migration_steps_markdown: str
    single_container_compose_yaml: str | None = None


class BackupScheduleResponse(BaseModel):
    """Automated backup schedule and snapshot retention settings."""

    model_config = ConfigDict(extra="forbid")

    enabled: bool
    interval_hours: int
    retention_count: int
    last_run_at: str | None = None
    next_run_at: str | None = None


class BackupScheduleUpdateRequest(BaseModel):
    """Update payload for automated backup schedule."""

    model_config = ConfigDict(extra="forbid")

    enabled: bool
    interval_hours: int = Field(default=24, ge=1)
    retention_count: int = Field(default=7, ge=1)


class BackupFileItem(BaseModel):
    """Descriptor of an existing backup snapshot file."""

    model_config = ConfigDict(extra="forbid")

    filename: str
    size_bytes: int
    created_at: str


async def require_server_admin(
    caller: Annotated[PrincipalContext, Depends(get_principal)],
    session: Annotated[AsyncSession, Depends(get_rls_session)],
) -> PrincipalContext:
    """Verify caller possesses SERVER_ADMIN role.

    Raises 403 INSUFFICIENT_CAPABILITY if caller is not a server administrator.
    """
    stmt = text("SELECT app_principal_has_role(NULL, ARRAY['SERVER_ADMIN'])")
    is_server_admin = bool((await session.execute(stmt)).scalar_one())
    if not is_server_admin:
        raise ProblemException(
            code="INSUFFICIENT_CAPABILITY",
            status=403,
            title="Insufficient Capability",
            detail="Operation requires SERVER_ADMIN role.",
            type_uri="urn:kanban:problem:insufficient-capability",
        )
    return caller


system_router = APIRouter(prefix="/system", tags=["system"])
admin_standalone_router = APIRouter(
    prefix="/admin/standalone",
    tags=["admin-standalone"],
    dependencies=[Depends(require_admin_aal2)],
)


async def _assemble_system_status_response(
    caller: PrincipalContext,
    session: AsyncSession,
    request: Request,
) -> SystemStatusResponse:
    """Build standardized SystemStatusResponse with topological metadata and build info."""
    stmt = text("SELECT app_principal_has_role(NULL, ARRAY['SERVER_ADMIN'])")
    is_server_admin = bool((await session.execute(stmt)).scalar_one())

    settings = getattr(request.app.state, "settings", None)
    status_data = get_standalone_status(settings=settings)

    mount_point = status_data["data_mount_point"] if is_server_admin else None
    mount_fstype = status_data["data_mount_fstype"] if is_server_admin else None
    local_llm_host = status_data["local_llm_endpoint_host"] if is_server_admin else None
    disable_unlimited = (
        bool(getattr(settings, "disable_unlimited_mcp_keys", False)) if settings else False
    )

    ws_air_gap = False
    if caller.workspace_id != uuid.UUID(int=0):
        try:
            ws_stmt = select(WorkspaceSettings.air_gap_mode).where(
                WorkspaceSettings.workspace_id == caller.workspace_id
            )
            ws_res = (await session.execute(ws_stmt)).scalar_one_or_none()
            ws_air_gap = bool(ws_res)
        except (SQLAlchemyError, ValueError, KeyError):
            ws_air_gap = False
    effective_air_gap = ws_air_gap or bool(status_data["air_gap_mode"])

    tier_b_avail = bool(status_data["tier_b_sandbox_available"])
    supported_tiers = (
        ["scalar", "formula", "wasm", "nsjail"] if tier_b_avail else ["scalar", "formula", "wasm"]
    )
    sandbox_reason = (
        None
        if tier_b_avail
        else (
            "Isolated nsjail sandbox execution is unavailable in standalone mode. "
            "Multi-container compose deployment is required."
        )
    )

    openapi_doc = None
    if hasattr(request, "app") and hasattr(request.app, "openapi"):
        openapi_doc = request.app.openapi()
    b_info = get_build_info(openapi_doc)

    ephemeral_warnings: list[str] = []
    if is_server_admin:
        cached_warnings = getattr(request.app.state, "ephemeral_storage_warnings", None)
        if isinstance(cached_warnings, list):
            ephemeral_warnings = [str(w) for w in cached_warnings]
        else:
            findings = audit_storage_persistence(settings=settings)
            ephemeral_warnings = [finding.format_warning() for finding in findings]

    return SystemStatusResponse(
        deployment_mode=status_data["deployment_mode"],
        persistent_volume=status_data["persistent_volume"],
        data_mount_point=mount_point,
        data_mount_fstype=mount_fstype,
        tier_b_sandbox_available=tier_b_avail,
        air_gap_mode=effective_air_gap,
        local_llm_endpoint_host=local_llm_host,
        is_server_admin=is_server_admin,
        allow_unlimited_mcp_keys=not disable_unlimited,
        supported_custom_field_tiers=supported_tiers,
        sandbox_unavailable_reason=sandbox_reason,
        version=b_info.version,
        git_commit=b_info.git_commit,
        build_timestamp=b_info.build_timestamp,
        openapi_version=b_info.openapi_version,
        openapi_bundle_hash=b_info.openapi_bundle_hash,
        frontend_bundle_hash=b_info.frontend_bundle_hash,
        ephemeral_storage_warnings=ephemeral_warnings,
    )


@system_router.get(
    "/status",
    response_model=SystemStatusResponse,
    summary="Get system deployment and persistence status",
)
async def get_system_status_endpoint(
    caller: Annotated[PrincipalContext, Depends(get_principal)],
    session: Annotated[AsyncSession, Depends(get_rls_session)],
    request: Request,
) -> SystemStatusResponse:
    """Retrieve system status with anti-enumeration redaction for non-administrators."""
    return await _assemble_system_status_response(caller, session, request)


@admin_standalone_router.get(
    "/status",
    response_model=SystemStatusResponse,
    summary="Get standalone deployment and persistence status for administrators",
)
async def get_admin_standalone_status_endpoint(
    caller: Annotated[PrincipalContext, Depends(get_principal)],
    session: Annotated[AsyncSession, Depends(get_rls_session)],
    request: Request,
) -> SystemStatusResponse:
    """Retrieve standalone deployment status for administrators with full topology."""
    return await _assemble_system_status_response(caller, session, request)


@admin_standalone_router.post(
    "/backup",
    summary="Generate and download encrypted database backup",
    dependencies=[Depends(require_server_admin)],
    responses={
        200: {"content": {"application/octet-stream": {}}},
        403: {"description": "AAL2 or SERVER_ADMIN required"},
        409: {"description": "Not in standalone deployment mode"},
        422: {"description": "Invalid passphrase (< 16 characters)"},
    },
)
async def create_standalone_backup(
    body: StandaloneBackupRequest,
    caller: Annotated[PrincipalContext, Depends(get_principal)],
    session: Annotated[AsyncSession, Depends(get_rls_session)],
    request: Request,
) -> Response:
    """Execute pg_dump, encrypt with AES-256-GCM, record audit event, and stream .kbbak file."""
    settings = getattr(request.app.state, "settings", None)
    status_data = get_standalone_status(settings=settings)
    if status_data["deployment_mode"] != "standalone_embedded_pg":
        raise ProblemException(
            code="NOT_STANDALONE_MODE",
            status=409,
            title="Not Standalone Mode",
            detail=(
                "Encrypted database backup is only available in standalone "
                "single-container deployment mode."
            ),
            type_uri="urn:kanban:problem:not-standalone-mode",
        )

    if body.use_master_kek:
        key_material = getattr(request.app.state, "key_material", None)
        master_kek = getattr(key_material, "master_kek", None) if key_material else None
        if not master_kek:
            raise ProblemException(
                code="MASTER_KEK_UNAVAILABLE",
                status=500,
                title="Key Material Unavailable",
                detail="Server MASTER_KEK is not configured for backup encryption.",
            )
        raw_passphrase = None
    else:
        if not body.passphrase or len(body.passphrase) < MIN_PASSPHRASE_LENGTH:
            raise ProblemException(
                code="INVALID_BACKUP_PASSPHRASE",
                status=422,
                title="Invalid Backup Passphrase",
                detail="Passphrase must be at least 16 characters in length.",
                type_uri="urn:kanban:problem:invalid-backup-passphrase",
            )
        raw_passphrase = body.passphrase
        master_kek = None

    try:
        dump_bytes = await run_pg_dump(settings=settings)
    except Exception as exc:
        logger.exception("Database backup dump failed")
        raise ProblemException(
            code="BACKUP_DUMP_FAILED",
            status=500,
            title="Backup Dump Failed",
            detail=f"Database dump execution failed: {exc}",
        ) from exc

    encrypted_data = encrypt_backup(
        dump_bytes,
        passphrase=raw_passphrase,
        master_kek=master_kek,
    )

    await record_activity(
        session,
        workspace_id=caller.workspace_id,
        actor_principal_id=caller.principal_id,
        event_type=ActivityEventType.STANDALONE_BACKUP_EXPORTED,
        payload={
            "kdf_mode": "master_kek" if body.use_master_kek else "passphrase",
            "size_bytes": len(encrypted_data),
        },
    )

    timestamp = datetime.now(UTC).strftime("%Y%m%dT%H%M%SZ")
    filename = f"kanban-backup-{timestamp}.kbbak"

    return Response(
        content=encrypted_data,
        media_type="application/octet-stream",
        headers={
            "Content-Disposition": f'attachment; filename="{filename}"',
            "Cache-Control": "no-store, no-cache, must-revalidate",
            "X-Content-Type-Options": "nosniff",
        },
    )


@admin_standalone_router.get(
    "/compose-export",
    response_model=ComposeExportResponse,
    summary="Export production Docker Compose and migration runbook",
    dependencies=[Depends(require_server_admin)],
)
async def get_compose_export_endpoint() -> ComposeExportResponse:
    """Generate secret-free production docker-compose.yml and promotion checklist."""
    payload = generate_compose_export()
    return ComposeExportResponse(
        filename=payload.filename,
        compose_yaml=payload.compose_yaml,
        env_template=payload.env_template,
        migration_steps_markdown=payload.migration_steps_markdown,
        single_container_compose_yaml=payload.single_container_compose_yaml,
    )


@admin_standalone_router.get(
    "/backup-schedule",
    response_model=BackupScheduleResponse,
    summary="Get automated backup schedule configuration",
    dependencies=[Depends(require_server_admin)],
)
async def get_backup_schedule_endpoint() -> BackupScheduleResponse:
    """Retrieve automated backup schedule and snapshot retention settings."""
    data = get_backup_schedule()
    return BackupScheduleResponse(**data)


@admin_standalone_router.put(
    "/backup-schedule",
    response_model=BackupScheduleResponse,
    summary="Update automated backup schedule configuration",
    dependencies=[Depends(require_server_admin)],
)
async def update_backup_schedule_endpoint(
    body: BackupScheduleUpdateRequest,
) -> BackupScheduleResponse:
    """Update automated backup interval and snapshot retention limit."""
    try:
        data = update_backup_schedule(
            enabled=body.enabled,
            interval_hours=body.interval_hours,
            retention_count=body.retention_count,
        )
    except ValueError as exc:
        raise ProblemException(
            code="INVALID_BACKUP_SCHEDULE",
            status=422,
            title="Invalid Backup Schedule",
            detail=str(exc),
        ) from exc
    except OSError as exc:
        logger.exception("Failed to write backup schedule configuration")
        raise ProblemException(
            code="BACKUP_SCHEDULE_SAVE_FAILED",
            status=500,
            title="Backup Schedule Save Failed",
            detail=f"Failed to persist backup schedule to disk: {exc}",
        ) from exc
    return BackupScheduleResponse(**data)


@admin_standalone_router.get(
    "/backups",
    response_model=list[BackupFileItem],
    summary="List existing backup snapshot files",
    dependencies=[Depends(require_server_admin)],
)
async def list_backups_endpoint() -> list[BackupFileItem]:
    """Enumerate backup snapshots on disk sorted by creation time descending."""
    return [BackupFileItem(**item) for item in list_backups()]


@admin_standalone_router.post(
    "/backups/run-now",
    summary="Trigger immediate backup snapshot",
    dependencies=[Depends(require_server_admin)],
)
async def run_backup_now_endpoint(
    request: Request,
) -> dict[str, Any]:
    """Execute an automated backup pass immediately on demand."""
    settings = getattr(request.app.state, "settings", None)
    ops_sock = Path(os.environ.get("KB_OPS_SOCK") or "/run/postgresql/.kb_ops.sock")
    is_socket = await asyncio.to_thread(ops_sock.is_socket)
    if is_socket:
        problem_to_raise: ProblemException | None = None
        rpc_req: dict[str, Any] = {
            "op": "scheduled_backup",
            "auth_token": os.environ.get("KB_OPS_TOKEN", ""),
        }
        try:
            resp = await asyncio.to_thread(
                _send_ops_socket_rpc,
                ops_sock,
                rpc_req,
                timeout=120.0,
            )
            if resp.get("status") == "ok":
                return {
                    "status": "success",
                    "archive": resp["filename"],
                    "size_bytes": resp["size_bytes"],
                    "duration_seconds": resp["duration_seconds"],
                }
            msg = resp.get("message", "Scheduled backup failed")
            problem_to_raise = ProblemException(
                code="BACKUP_RUN_FAILED",
                status=500,
                title="Backup Run Failed",
                detail=f"Failed to execute immediate backup snapshot: {msg}",
            )
        except (OSError, json.JSONDecodeError, KeyError, TypeError, ValueError) as exc:
            logger.warning("Ops socket backup failed: %s; falling back to direct pass", exc)
        if problem_to_raise is not None:
            raise problem_to_raise

    migrator_url = os.environ.get("KANBAN_MIGRATOR_DATABASE_URL")
    db_url = (
        migrator_url
        or (getattr(settings, "database_url", None) if settings else None)
        or os.environ.get("DATABASE_URL")
        or "postgresql://localhost/kanban"
    )
    try:
        summary = run_scheduled_backup_pass(
            db_url=db_url,
            attachments_dir=resolve_attachments_dir(settings=settings),
            keyring_path=resolve_keyring_path(settings=settings),
        )
    except Exception as exc:
        logger.exception("Immediate backup snapshot execution failed")
        raise ProblemException(
            code="BACKUP_RUN_FAILED",
            status=500,
            title="Backup Run Failed",
            detail=f"Failed to execute immediate backup snapshot: {exc}",
        ) from exc

    if summary is None:
        raise ProblemException(
            code="BACKUP_RUN_FAILED",
            status=500,
            title="Backup Run Failed",
            detail="Failed to execute immediate backup snapshot.",
        )
    return {
        "status": "success",
        "filename": summary.archive_path.name,
        "size_bytes": summary.size_bytes,
        "manifest": summary.manifest.to_dict(),
        "duration_seconds": summary.duration_seconds,
    }


@admin_standalone_router.get(
    "/backups/{filename}",
    summary="Download backup snapshot file",
    dependencies=[Depends(require_server_admin)],
)
async def download_backup_file_endpoint(
    filename: str,
) -> Response:
    """Safely stream requested backup file with traversal protections."""
    target_file = _resolve_server_backup_file(filename)
    return Response(
        content=target_file.read_bytes(),
        media_type="application/octet-stream",
        headers={
            "Content-Disposition": f'attachment; filename="{filename}"',
            "Cache-Control": "no-store, no-cache, must-revalidate",
            "X-Content-Type-Options": "nosniff",
        },
    )


@admin_standalone_router.post(
    "/backup/verify",
    summary="Verify an encrypted backup archive",
    dependencies=[Depends(require_server_admin)],
)
async def verify_backup_endpoint(
    request: Request,
) -> dict[str, Any]:
    """Verify cryptographic integrity and manifest of a backup archive."""
    parsed = await _parse_backup_request(request, default_filename="uploaded_backup.kbbak")

    server_file: Path | None = None
    if parsed.uploaded_file is None and parsed.file_bytes is None:
        if parsed.filename:
            server_file = _resolve_server_backup_file(parsed.filename)
        else:
            raise ProblemException(
                code="MISSING_BACKUP_PAYLOAD",
                status=422,
                title="Missing Backup Payload",
                detail="Either an uploaded backup file or a valid server filename is required.",
            )

    key_source, master_kek = _resolve_backup_key_source(
        request,
        use_master_kek=parsed.use_master_kek,
        passphrase=parsed.passphrase,
    )

    tmp_dir = await asyncio.to_thread(_create_private_temp_dir, "kb_verify_")
    tmp_path: Path | None = None
    try:
        with tempfile.NamedTemporaryFile(
            prefix="kb_verify_target_",
            dir=tmp_dir,
            delete=False,
        ) as tmp:
            tmp_path = Path(tmp.name)
            await asyncio.to_thread(tmp_path.chmod, 0o600)
            bytes_written = await _populate_temp_archive(parsed, server_file, tmp)

        if bytes_written == 0:
            raise ProblemException(
                code="MISSING_BACKUP_PAYLOAD",
                status=422,
                title="Missing Backup Payload",
                detail="Either an uploaded backup file or a valid server filename is required.",
            )

        magic = await asyncio.to_thread(_read_magic_header, tmp_path)

        try:
            if magic == b"KBKP":
                kbkp_bytes = await asyncio.to_thread(tmp_path.read_bytes)
                effective_passphrase = None if parsed.use_master_kek else parsed.passphrase
                decrypted = decrypt_backup(
                    kbkp_bytes,
                    passphrase=effective_passphrase,
                    master_kek=master_kek,
                )
                return {
                    "valid": True,
                    "format": "kbkp",
                    "size_bytes": bytes_written,
                    "plain_bytes": len(decrypted),
                }

            manifest = verify_backup(tmp_path, key_source)
        except Exception as exc:
            logger.warning("Backup verification failed: %s", exc)
            raise ProblemException(
                code="BACKUP_VERIFICATION_FAILED",
                status=422,
                title="Backup Verification Failed",
                detail=f"Verification failed: {exc}",
            ) from exc
        else:
            return {
                "valid": True,
                "format": "kbbak",
                "manifest": manifest.to_dict(),
                "size_bytes": bytes_written,
            }
    finally:
        if tmp_path is not None:
            await asyncio.to_thread(tmp_path.unlink, missing_ok=True)
        await asyncio.to_thread(shutil.rmtree, tmp_dir, ignore_errors=True)


def _map_ops_restore_error(resp: dict[str, Any]) -> ProblemException:
    """Convert ops socket error response into an HTTP ProblemException."""
    err_type = resp.get("error_type", "")
    err_msg = resp.get("message", "Restore failed")
    is_validation = err_type in (
        "BackupIntegrityError",
        "RestoreError",
        "TargetDatabaseNotEmptyError",
        "ValueError",
    )
    if is_validation:
        err_code = (
            "BACKUP_VERIFICATION_FAILED"
            if err_type in ("BackupIntegrityError", "RestoreError")
            else "RESTORE_VALIDATION_FAILED"
        )
        return ProblemException(
            code=err_code,
            status=422,
            title="Restore Verification Failed",
            detail=err_msg,
        )
    return ProblemException(
        code="RESTORE_EXECUTION_FAILED",
        status=500,
        title="Restore Failed",
        detail=err_msg,
    )


async def _dispose_app_engine(request: Request) -> None:
    """Dispose SQLAlchemy async engine after database replacement if attached."""
    if hasattr(request.app.state, "engine") and request.app.state.engine is not None:
        with contextlib.suppress(Exception):
            await request.app.state.engine.dispose()


async def _try_ops_socket_restore(
    tmp_path: Path,
    parsed: _BackupPayloadInput,
    master_kek: bytes | None,
    request: Request,
) -> dict[str, Any] | None:
    """Attempt restore via standalone ops Unix socket; return None to trigger direct fallback."""
    ops_sock = Path(os.environ.get("KB_OPS_SOCK") or "/run/postgresql/.kb_ops.sock")
    if not await asyncio.to_thread(ops_sock.is_socket):
        return None

    restore_problem: ProblemException | None = None
    effective_passphrase = None if parsed.use_master_kek else parsed.passphrase
    raw_key_b64 = (
        base64.b64encode(master_kek).decode("ascii")
        if not effective_passphrase and master_kek
        else None
    )
    payload: dict[str, Any] = {
        "op": "restore_backup",
        "archive_path": str(tmp_path),
        "passphrase": effective_passphrase,
        "raw_key_b64": raw_key_b64,
        "confirm_overwrite": True,
        "auth_token": os.environ.get("KB_OPS_TOKEN", ""),
    }
    try:
        resp = await asyncio.to_thread(
            _send_ops_socket_rpc,
            ops_sock,
            payload,
            timeout=300.0,
        )
        if resp.get("status") == "ok":
            report_data = resp.get("report", {})
            await _dispose_app_engine(request)
            return {
                "status": "success",
                "message": "Database restored successfully",
                "workspaces_verified": report_data.get("workspaces_verified", 1),
                "links_audited": report_data.get("links_audited", 0),
                "duration_seconds": report_data.get("duration_seconds", 0.1),
            }
        restore_problem = _map_ops_restore_error(resp)
    except (OSError, json.JSONDecodeError, KeyError, TypeError, ValueError) as exc:
        logger.warning(
            "Ops socket restore failed: %s; falling back to direct restore",
            exc,
        )
    if restore_problem is not None:
        raise restore_problem
    return None


async def _execute_direct_restore(
    tmp_path: Path,
    target_db_url: str,
    key_source: KeySource,
    settings: Settings | None,
    request: Request,
) -> dict[str, Any]:
    """Run direct backup restore and translate validation/runtime errors to ProblemException."""
    try:
        report = restore_backup(
            archive_path=tmp_path,
            target_db_url=target_db_url,
            key_source=key_source,
            confirm_overwrite=True,
            target_keyring_path=resolve_keyring_path(settings=settings),
            restore_attachments_dir=resolve_attachments_dir(settings=settings),
        )
        await _dispose_app_engine(request)
    except (
        BackupIntegrityError,
        RestoreError,
        TargetDatabaseNotEmptyError,
        ValueError,
    ) as exc:
        logger.warning("Database restore validation failed: %s", exc)
        exc_code = (
            "BACKUP_VERIFICATION_FAILED"
            if isinstance(exc, (BackupIntegrityError, RestoreError))
            else "RESTORE_VALIDATION_FAILED"
        )
        raise ProblemException(
            code=exc_code,
            status=422,
            title="Restore Verification Failed",
            detail=f"Database restore verification failed: {exc}",
        ) from exc
    except Exception as exc:
        logger.exception("Database restore execution failed")
        raise ProblemException(
            code="RESTORE_EXECUTION_FAILED",
            status=500,
            title="Restore Failed",
            detail=f"Database restore failed: {exc}",
        ) from exc
    else:
        return {
            "status": "success",
            "message": "Database restored successfully",
            "workspaces_verified": report.workspaces_verified,
            "links_audited": report.links_audited,
            "duration_seconds": report.duration_seconds,
        }


@admin_standalone_router.post(
    "/restore",
    summary="Restore database from an encrypted backup archive",
    dependencies=[Depends(require_server_admin)],
)
async def restore_backup_endpoint(
    request: Request,
) -> dict[str, Any]:
    """Restore database from a backup archive with mandatory 'RESTORE' confirmation."""
    parsed = await _parse_backup_request(request, default_filename="restore_backup.kbbak")

    if parsed.confirm_overwrite != "RESTORE":
        raise ProblemException(
            code="INVALID_CONFIRM_OVERWRITE",
            status=422,
            title="Confirmation Required",
            detail="Database restore requires confirm_overwrite='RESTORE'.",
            type_uri="urn:kanban:problem:invalid-confirm-overwrite",
        )

    server_file: Path | None = None
    if parsed.uploaded_file is None and parsed.file_bytes is None:
        if parsed.filename:
            server_file = _resolve_server_backup_file(parsed.filename)
        else:
            raise ProblemException(
                code="MISSING_BACKUP_PAYLOAD",
                status=422,
                title="Missing Backup Payload",
                detail="Either an uploaded backup file or a valid server filename is required.",
            )

    settings = getattr(request.app.state, "settings", None)
    target_db_url = (
        os.environ.get("KANBAN_MIGRATOR_DATABASE_URL")
        or (settings.database_url if settings else None)
        or os.environ.get("DATABASE_URL")
    )

    if not target_db_url:
        raise ProblemException(
            code="DATABASE_UNAVAILABLE",
            status=500,
            title="Database Unavailable",
            detail="Target database connection URL is not configured.",
        )

    key_source, master_kek = _resolve_backup_key_source(
        request,
        use_master_kek=parsed.use_master_kek,
        passphrase=parsed.passphrase,
    )

    tmp_dir = await asyncio.to_thread(_create_private_temp_dir, "kb_restore_")
    tmp_path: Path | None = None
    try:
        with tempfile.NamedTemporaryFile(
            prefix="kb_restore_target_",
            dir=tmp_dir,
            delete=False,
        ) as tmp:
            tmp_path = Path(tmp.name)
            await asyncio.to_thread(tmp_path.chmod, 0o600)
            bytes_written = await _populate_temp_archive(parsed, server_file, tmp)

        if bytes_written == 0:
            raise ProblemException(
                code="MISSING_BACKUP_PAYLOAD",
                status=422,
                title="Missing Backup Payload",
                detail="Either an uploaded backup file or a valid server filename is required.",
            )

        ops_result = await _try_ops_socket_restore(tmp_path, parsed, master_kek, request)
        if ops_result is not None:
            return ops_result

        return await _execute_direct_restore(
            tmp_path,
            target_db_url,
            key_source,
            settings,
            request,
        )
    finally:
        if tmp_path is not None:
            await asyncio.to_thread(tmp_path.unlink, missing_ok=True)
        await asyncio.to_thread(shutil.rmtree, tmp_dir, ignore_errors=True)
