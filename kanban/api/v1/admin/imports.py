# Copyright 2026 Kanban Platform Contributors
# Apache-2.0 License. See LICENSE for details.
"""REST API router for Plane and external imports administration (KB-P6-01, S1.3, S15.5)."""

from __future__ import annotations

import errno
import json
import logging
import os
import re
import stat
from pathlib import Path
from typing import Annotated, Any, Final, NoReturn

from fastapi import APIRouter, Depends, status
from pydantic import BaseModel, Field
from sqlalchemy import text
from sqlalchemy.ext.asyncio import AsyncSession  # noqa: TC002  # Runtime dependency for FastAPI

from kanban.api.deps import PrincipalContext, get_rls_session
from kanban.api.problems import ProblemException
from kanban.api.v1.admin.auth_cards import require_server_admin
from kanban.auth.mfa.policy import require_admin_aal2
from kanban.importer.github_importer import GitHubIssuesImporter
from kanban.importer.jira_importer import JiraImporter
from kanban.importer.linear_importer import LinearImporter
from kanban.importer.plane_client import PlaneClient, PlaneClientError
from kanban.importer.plane_importer import ImportDiffReport, ImportIntegrityError, PlaneImporter
from kanban.storage_contracts import resolve_attachments_dir, resolve_imports_dir

logger = logging.getLogger(__name__)

SAFE_BUNDLE_NAME_RE = re.compile(r"^[a-zA-Z0-9_-]{1,128}\Z")
MAX_IMPORT_BUNDLE_FILE_BYTES: int = 50 * 1024 * 1024  # 50 MiB hard cap per staged import file
_GENERIC_BUNDLE_CANDIDATES: Final[tuple[str, ...]] = (
    "issues.json",
    "export.json",
    "bundle.json",
    "jira.json",
    "github.json",
    "linear.json",
)

router = APIRouter(
    prefix="/admin",
    tags=["Admin Imports"],
    dependencies=[Depends(require_admin_aal2)],
)


class AdminPlaneImportRequest(BaseModel):
    """Payload requesting execution or preview of a Plane export import."""

    bundle_name: str | None = Field(
        default=None,
        description="Name of bundle folder in imports storage (alphanumeric/dash/underscore)",
    )
    bundle_data: dict[str, Any] | None = Field(
        default=None,
        description="Direct JSON bundle payload for upload/paste import",
    )
    dry_run: bool = Field(
        default=False,
        description="Simulate import and return diff report without persisting database changes",
    )
    user_map: dict[str, str] = Field(
        default_factory=dict,
        description="Mapping from Plane user IDs to Kanban handles",
    )
    workspace_slug: str | None = Field(
        default=None,
        description="Target workspace slug (defaults to caller's active workspace)",
    )


def _raise_traversal(detail: str) -> NoReturn:
    """Raise a canonical RFC 7807 path traversal error."""
    raise ProblemException(
        code="PATH_TRAVERSAL_DETECTED",
        status=status.HTTP_422_UNPROCESSABLE_CONTENT,
        title="Path Traversal Detected",
        detail=detail,
    )


def _raise_payload_too_large(name: str, limit: int) -> NoReturn:
    """Raise a canonical RFC 7807 payload size cap error."""
    raise ProblemException(
        code="PAYLOAD_TOO_LARGE",
        status=413,
        title="Payload Too Large",
        detail=f"Import file '{name}' exceeds maximum allowed size of {limit} bytes.",
    )


def _resolve_imports_root_realpath() -> str:
    """Return canonical realpath of the imports directory, rejecting symlinked roots."""
    # CASCADING CONTRACT [STOR-05]: Resolve import bundles under unified canonical imports root.
    imports_dir = resolve_imports_dir()
    if imports_dir.is_symlink():
        _raise_traversal("Imports root directory must not be a symlink.")
    return os.path.realpath(imports_dir)


def _scan_bundle_entry(real_base: str, bundle_name: str) -> tuple[str, bool]:
    """Locate bundle_name inside real_base via os.scandir without path concatenation."""
    with os.scandir(real_base) as entries:
        for entry in entries:
            if entry.name == bundle_name:
                return entry.path, entry.is_symlink()
    raise ProblemException(
        code="BUNDLE_NOT_FOUND",
        status=status.HTTP_404_NOT_FOUND,
        title="Bundle Not Found",
        detail=f"Import bundle directory '{bundle_name}' not found under imports storage.",
    )


def _resolve_bundle_path(bundle_name: str) -> Path:
    """Validate bundle name preventing traversal and resolve in imports root."""
    if (
        not SAFE_BUNDLE_NAME_RE.fullmatch(bundle_name)
        or ".." in bundle_name
        or "/" in bundle_name
        or "\\" in bundle_name
    ):
        _raise_traversal("Bundle name must be a simple alphanumeric token without path separators.")

    real_base = _resolve_imports_root_realpath()
    if not Path(real_base).is_dir():
        raise ProblemException(
            code="BUNDLE_NOT_FOUND",
            status=status.HTTP_404_NOT_FOUND,
            title="Bundle Not Found",
            detail=f"Import bundle directory '{bundle_name}' not found under imports storage.",
        )

    matched_entry_path, matched_is_symlink = _scan_bundle_entry(real_base, bundle_name)
    if matched_is_symlink:
        _raise_traversal("Symlinked import bundles are not permitted.")

    real_target = os.path.realpath(matched_entry_path)
    if not real_target.startswith(real_base + os.sep):
        _raise_traversal("Resolved path escapes allowed imports directory.")

    try:
        st = os.lstat(real_target)
    except FileNotFoundError as exc:
        raise ProblemException(
            code="BUNDLE_NOT_FOUND",
            status=status.HTTP_404_NOT_FOUND,
            title="Bundle Not Found",
            detail=f"Import bundle directory '{bundle_name}' not found under imports storage.",
        ) from exc

    if not stat.S_ISDIR(st.st_mode) and not stat.S_ISREG(st.st_mode):
        raise ProblemException(
            code="BUNDLE_INVALID",
            status=status.HTTP_422_UNPROCESSABLE_CONTENT,
            title="Bundle Invalid",
            detail=f"Import bundle '{bundle_name}' must be a regular file or directory.",
        )

    return Path(real_target)


def _open_regular_import_fd(file_path: Path) -> int:
    """Open file_path read-only without following symlinks or blocking on FIFOs."""
    flags = os.O_RDONLY | getattr(os, "O_NOFOLLOW", 0) | getattr(os, "O_NONBLOCK", 0)
    try:
        return os.open(file_path, flags)
    except OSError as exc:
        if exc.errno == errno.ELOOP:
            _raise_traversal(f"Symlinked import file '{file_path.name}' is not permitted.")
        if exc.errno == errno.ENOENT:
            raise ProblemException(
                code="BUNDLE_NOT_FOUND",
                status=status.HTTP_404_NOT_FOUND,
                title="Bundle Not Found",
                detail=f"Import file '{file_path.name}' not found.",
            ) from exc
        raise ProblemException(
            code="BUNDLE_INVALID",
            status=status.HTTP_422_UNPROCESSABLE_CONTENT,
            title="Bundle Invalid",
            detail=f"Unable to open import file '{file_path.name}'.",
        ) from exc


def _read_fd_bounded(fd: int, *, name: str, limit: int) -> bytes:
    """Read an open regular file descriptor up to limit bytes, failing closed on overflow."""
    st = os.fstat(fd)
    if not stat.S_ISREG(st.st_mode):
        raise ProblemException(
            code="BUNDLE_INVALID",
            status=status.HTTP_422_UNPROCESSABLE_CONTENT,
            title="Bundle Invalid",
            detail=f"Import file '{name}' must be a regular file.",
        )
    if st.st_size > limit:
        _raise_payload_too_large(name, limit)

    chunks: list[bytes] = []
    total_read = 0
    chunk_size = 65_536
    while True:
        remaining = (limit - total_read) + 1
        chunk = os.read(fd, min(chunk_size, remaining))
        if not chunk:
            break
        total_read += len(chunk)
        if total_read > limit:
            _raise_payload_too_large(name, limit)
        chunks.append(chunk)
    return b"".join(chunks)


def _read_bounded_import_file(
    file_path: Path,
    *,
    base_dir: Path,
    max_bytes: int | None = None,
) -> bytes:
    """Open and read a regular import file inside base_dir without following symlinks."""
    limit = MAX_IMPORT_BUNDLE_FILE_BYTES if max_bytes is None else max_bytes
    if limit < 0:
        raise ProblemException(
            code="BUNDLE_INVALID",
            status=status.HTTP_422_UNPROCESSABLE_CONTENT,
            title="Bundle Invalid",
            detail="Configured import bundle size limit must be non-negative.",
        )

    real_base = os.path.realpath(base_dir)
    if file_path.is_symlink():
        _raise_traversal(f"Symlinked import file '{file_path.name}' is not permitted.")

    real_file = os.path.realpath(file_path)
    if not real_file.startswith(real_base + os.sep):
        _raise_traversal("Resolved import file path escapes allowed imports directory.")

    resolved_file = Path(real_file)
    fd = _open_regular_import_fd(resolved_file)
    try:
        return _read_fd_bounded(fd, name=resolved_file.name, limit=limit)
    finally:
        os.close(fd)


def _validate_plane_bundle_tree(bundle_dir: Path, *, base_dir: Path) -> None:
    """Verify a Plane bundle tree has no symlinks, special files, or oversized files."""
    real_base = os.path.realpath(base_dir)
    real_bundle = os.path.realpath(bundle_dir)
    if not real_bundle.startswith(real_base + os.sep):
        _raise_traversal("Resolved import bundle directory escapes allowed imports directory.")
    if not Path(real_bundle).is_dir():
        return
    stack = [real_bundle]
    while stack:
        current = stack.pop()
        with os.scandir(current) as it:
            for entry in it:
                if entry.is_symlink():
                    _raise_traversal(
                        f"Symlinked entry '{entry.name}' is not permitted in import bundle."
                    )
                real_entry = os.path.realpath(entry.path)
                if not real_entry.startswith(real_base + os.sep) or not Path(
                    real_entry
                ).resolve().is_relative_to(base_dir):
                    _raise_traversal(
                        "Resolved import bundle entry escapes allowed imports directory."
                    )
                if entry.is_dir(follow_symlinks=False):
                    stack.append(real_entry)
                elif entry.is_file(follow_symlinks=False):
                    if entry.stat(follow_symlinks=False).st_size > MAX_IMPORT_BUNDLE_FILE_BYTES:
                        _raise_payload_too_large(entry.name, MAX_IMPORT_BUNDLE_FILE_BYTES)
                else:
                    raise ProblemException(
                        code="BUNDLE_INVALID",
                        status=status.HTTP_422_UNPROCESSABLE_CONTENT,
                        title="Bundle Invalid",
                        detail=(
                            f"Import bundle entry '{entry.name}' must be a regular file "
                            "or directory."
                        ),
                    )


async def _resolve_target_context(
    session: AsyncSession,
    caller: PrincipalContext,
    workspace_slug: str | None,
) -> PrincipalContext:
    """Resolve target workspace and principal context for the import operation."""
    effective_workspace_id = caller.workspace_id
    if workspace_slug:
        ws_res = await session.execute(
            text("SELECT id FROM workspaces WHERE slug = :slug"),
            {"slug": workspace_slug},
        )
        found_ws = ws_res.scalar_one_or_none()
        if not found_ws:
            raise ProblemException(
                code="WORKSPACE_NOT_FOUND",
                status=status.HTTP_404_NOT_FOUND,
                title="Workspace Not Found",
                detail=f"Workspace '{workspace_slug}' does not exist.",
            )
        effective_workspace_id = found_ws

    target_principal_id = caller.principal_id
    if effective_workspace_id != caller.workspace_id:
        p_res = await session.execute(
            text(
                "SELECT principal_id FROM role_bindings "
                "WHERE workspace_id = :ws AND role::text IN ('WORKSPACE_ADMIN', 'SERVER_ADMIN') "
                "LIMIT 1"
            ),
            {"ws": effective_workspace_id},
        )
        found_p = p_res.scalar_one_or_none()
        if not found_p:
            p_fallback = await session.execute(
                text(
                    "SELECT id FROM principals "
                    "WHERE workspace_id = :ws AND principal_type = 'USER' LIMIT 1"
                ),
                {"ws": effective_workspace_id},
            )
            found_p = p_fallback.scalar_one_or_none()
        if found_p:
            target_principal_id = found_p

    return PrincipalContext(
        principal_id=target_principal_id,
        workspace_id=effective_workspace_id,
        aal_level=2,
    )


@router.post(
    "/imports/plane",
    response_model=ImportDiffReport,
    summary="Import or preview Plane export bundle (Server Admin + AAL2)",
)
@router.post(
    "/import/plane/preview",
    response_model=ImportDiffReport,
    include_in_schema=False,
)
@router.post(
    "/import/plane/execute",
    response_model=ImportDiffReport,
    include_in_schema=False,
)
async def import_plane_bundle(
    req: AdminPlaneImportRequest,
    caller: Annotated[PrincipalContext, Depends(require_server_admin)],
    session: Annotated[AsyncSession, Depends(get_rls_session)],
) -> ImportDiffReport:
    """Import a validated Plane bundle into the workspace with sequence continuity."""
    client = PlaneClient()
    try:
        if req.bundle_data is not None:
            bundle = client.load_bundle_from_dict(req.bundle_data)
        elif req.bundle_name is not None:
            bundle_dir = _resolve_bundle_path(req.bundle_name)
            real_base = _resolve_imports_root_realpath()
            _validate_plane_bundle_tree(bundle_dir, base_dir=Path(real_base))
            bundle = client.load_bundle_from_dir(bundle_dir)
        else:
            raise ProblemException(
                code="BUNDLE_REQUIRED",
                status=status.HTTP_422_UNPROCESSABLE_CONTENT,
                title="Bundle Required",
                detail="Either bundle_name or bundle_data must be provided.",
            )
    except PlaneClientError as exc:
        raise ProblemException(
            code="BUNDLE_INVALID",
            status=status.HTTP_422_UNPROCESSABLE_CONTENT,
            title="Bundle Invalid",
            detail=str(exc),
        ) from exc

    importer_caller = await _resolve_target_context(session, caller, req.workspace_slug)

    # CASCADING CONTRACT [STOR-02]: Persist imported Plane blobs in canonical attachments_dir.
    importer = PlaneImporter(
        session=session,
        caller=importer_caller,
        blob_store_root=resolve_attachments_dir(),
        user_map=req.user_map,
    )

    try:
        report = await importer.run_import(bundle, dry_run=req.dry_run)
        if not req.dry_run:
            await session.commit()
    except ImportIntegrityError as exc:
        await session.rollback()
        raise ProblemException(
            code="IMPORT_INTEGRITY_FAILED",
            status=status.HTTP_422_UNPROCESSABLE_CONTENT,
            title="Import Integrity Failed",
            detail=str(exc),
        ) from exc
    except Exception as exc:
        await session.rollback()
        logger.exception("Unexpected error during Plane import")
        raise ProblemException(
            code="IMPORT_EXECUTION_ERROR",
            status=status.HTTP_500_INTERNAL_SERVER_ERROR,
            title="Import Execution Error",
            detail=str(exc),
        ) from exc
    else:
        return report


class AdminGenericImportRequest(BaseModel):
    """Payload requesting execution or preview of Jira, GitHub, or Linear imports."""

    bundle_name: str | None = Field(
        default=None,
        description="Bundle file or folder name in imports storage",
    )
    bundle_data: Any | None = Field(
        default=None,
        description="Direct JSON or CSV data payload for upload/paste import",
    )
    project_key: str | None = Field(
        default=None,
        description="Target project key (e.g. JIRA, GH, LIN)",
    )
    dry_run: bool = Field(
        default=False,
        description="Simulate import and return diff report without persisting database changes",
    )
    user_map: dict[str, str] = Field(
        default_factory=dict,
        description="Mapping from source user identifiers to Kanban handles",
    )
    workspace_slug: str | None = Field(
        default=None,
        description="Target workspace slug (defaults to caller active workspace)",
    )


def _load_generic_file(target: Path, *, bundle_name: str, base_dir: Path) -> Any:  # noqa: ANN401
    """Load JSON or CSV text from a single staged import file."""
    raw_bytes = _read_bounded_import_file(target, base_dir=base_dir)
    try:
        content = raw_bytes.decode("utf-8")
    except UnicodeDecodeError as exc:
        raise ProblemException(
            code="BUNDLE_INVALID",
            status=status.HTTP_422_UNPROCESSABLE_CONTENT,
            title="Bundle Invalid",
            detail=f"Import bundle '{bundle_name}' is not valid UTF-8.",
        ) from exc
    try:
        return json.loads(content)
    except json.JSONDecodeError:
        return content


def _load_generic_dir(target: Path, *, bundle_name: str, base_dir: Path) -> Any:  # noqa: ANN401
    """Load JSON data from the first matching candidate inside a staged bundle directory."""
    real_base = os.path.realpath(base_dir)
    real_target = os.path.realpath(target)
    if not real_target.startswith(real_base + os.sep):
        _raise_traversal("Resolved bundle directory escapes allowed imports directory.")

    with os.scandir(real_target) as entries:
        dir_entries = {entry.name: entry for entry in entries}

    for cand in _GENERIC_BUNDLE_CANDIDATES:
        entry = dir_entries.get(cand)
        if entry is None:
            continue
        if entry.is_symlink():
            _raise_traversal(f"Symlinked import file '{cand}' is not permitted.")
        real_cand = os.path.realpath(entry.path)
        if not real_cand.startswith(real_base + os.sep):
            _raise_traversal("Resolved import file path escapes allowed imports directory.")
        raw_bytes = _read_bounded_import_file(Path(real_cand), base_dir=Path(real_base))
        try:
            return json.loads(raw_bytes.decode("utf-8"))
        except (json.JSONDecodeError, UnicodeDecodeError) as exc:
            raise ProblemException(
                code="BUNDLE_INVALID",
                status=status.HTTP_422_UNPROCESSABLE_CONTENT,
                title="Bundle Invalid",
                detail=f"Invalid JSON in import bundle file '{cand}'.",
            ) from exc
    raise ProblemException(
        code="BUNDLE_INVALID",
        status=status.HTTP_422_UNPROCESSABLE_CONTENT,
        title="Bundle Invalid",
        detail=f"No JSON export file found in bundle directory '{bundle_name}'.",
    )


def _load_generic_data(bundle_name: str | None, bundle_data: Any | None) -> Any:  # noqa: ANN401
    """Extract import data from either in-memory payload or storage path."""
    if bundle_data is not None:
        return bundle_data
    if bundle_name is None:
        raise ProblemException(
            code="BUNDLE_REQUIRED",
            status=status.HTTP_422_UNPROCESSABLE_CONTENT,
            title="Bundle Required",
            detail="Either bundle_name or bundle_data must be provided.",
        )
    real_base = _resolve_imports_root_realpath()
    target = _resolve_bundle_path(bundle_name)
    if target.is_symlink():
        _raise_traversal("Symlinked import bundles are not permitted.")
    real_target = os.path.realpath(target)
    if not real_target.startswith(real_base + os.sep):
        _raise_traversal("Resolved path escapes allowed imports directory.")
    resolved_target = Path(real_target)
    resolved_base = Path(real_base)
    if resolved_target.is_file():
        return _load_generic_file(resolved_target, bundle_name=bundle_name, base_dir=resolved_base)
    if resolved_target.is_dir():
        return _load_generic_dir(resolved_target, bundle_name=bundle_name, base_dir=resolved_base)
    raise ProblemException(
        code="BUNDLE_INVALID",
        status=status.HTTP_422_UNPROCESSABLE_CONTENT,
        title="Bundle Invalid",
        detail=f"Import bundle '{bundle_name}' must be a regular file or directory.",
    )


@router.post(
    "/imports/jira",
    response_model=ImportDiffReport,
    summary="Import or preview Jira export bundle (Server Admin + AAL2)",
)
async def import_jira_bundle(
    req: AdminGenericImportRequest,
    caller: Annotated[PrincipalContext, Depends(require_server_admin)],
    session: Annotated[AsyncSession, Depends(get_rls_session)],
) -> ImportDiffReport:
    """Import a validated Jira JSON export into the workspace."""
    data = _load_generic_data(req.bundle_name, req.bundle_data)
    importer_caller = await _resolve_target_context(session, caller, req.workspace_slug)
    importer = JiraImporter(
        session=session,
        caller=importer_caller,
        user_map=req.user_map,
    )
    target_key = req.project_key or "JIRA"
    try:
        report = await importer.run_import(data, target_project_key=target_key, dry_run=req.dry_run)
        if not req.dry_run:
            await session.commit()
    except ImportIntegrityError as exc:
        await session.rollback()
        raise ProblemException(
            code="IMPORT_INTEGRITY_FAILED",
            status=status.HTTP_422_UNPROCESSABLE_CONTENT,
            title="Import Integrity Failed",
            detail=str(exc),
        ) from exc
    except Exception as exc:
        await session.rollback()
        logger.exception("Unexpected error during Jira import")
        raise ProblemException(
            code="IMPORT_EXECUTION_ERROR",
            status=status.HTTP_500_INTERNAL_SERVER_ERROR,
            title="Import Execution Error",
            detail=str(exc),
        ) from exc
    else:
        return report


@router.post(
    "/imports/github",
    response_model=ImportDiffReport,
    summary="Import or preview GitHub issues bundle (Server Admin + AAL2)",
)
async def import_github_bundle(
    req: AdminGenericImportRequest,
    caller: Annotated[PrincipalContext, Depends(require_server_admin)],
    session: Annotated[AsyncSession, Depends(get_rls_session)],
) -> ImportDiffReport:
    """Import a validated GitHub issues JSON export into the workspace."""
    data = _load_generic_data(req.bundle_name, req.bundle_data)
    importer_caller = await _resolve_target_context(session, caller, req.workspace_slug)
    importer = GitHubIssuesImporter(
        session=session,
        caller=importer_caller,
        user_map=req.user_map,
    )
    target_key = req.project_key or "GH"
    try:
        report = await importer.run_import(data, target_project_key=target_key, dry_run=req.dry_run)
        if not req.dry_run:
            await session.commit()
    except ImportIntegrityError as exc:
        await session.rollback()
        raise ProblemException(
            code="IMPORT_INTEGRITY_FAILED",
            status=status.HTTP_422_UNPROCESSABLE_CONTENT,
            title="Import Integrity Failed",
            detail=str(exc),
        ) from exc
    except Exception as exc:
        await session.rollback()
        logger.exception("Unexpected error during GitHub import")
        raise ProblemException(
            code="IMPORT_EXECUTION_ERROR",
            status=status.HTTP_500_INTERNAL_SERVER_ERROR,
            title="Import Execution Error",
            detail=str(exc),
        ) from exc
    else:
        return report


@router.post(
    "/imports/linear",
    response_model=ImportDiffReport,
    summary="Import or preview Linear JSON/CSV export bundle (Server Admin + AAL2)",
)
async def import_linear_bundle(
    req: AdminGenericImportRequest,
    caller: Annotated[PrincipalContext, Depends(require_server_admin)],
    session: Annotated[AsyncSession, Depends(get_rls_session)],
) -> ImportDiffReport:
    """Import a validated Linear JSON or CSV export into the workspace."""
    data = _load_generic_data(req.bundle_name, req.bundle_data)
    importer_caller = await _resolve_target_context(session, caller, req.workspace_slug)
    importer = LinearImporter(
        session=session,
        caller=importer_caller,
        user_map=req.user_map,
    )
    target_key = req.project_key or "LIN"
    try:
        report = await importer.run_import(data, target_project_key=target_key, dry_run=req.dry_run)
        if not req.dry_run:
            await session.commit()
    except ImportIntegrityError as exc:
        await session.rollback()
        raise ProblemException(
            code="IMPORT_INTEGRITY_FAILED",
            status=status.HTTP_422_UNPROCESSABLE_CONTENT,
            title="Import Integrity Failed",
            detail=str(exc),
        ) from exc
    except Exception as exc:
        await session.rollback()
        logger.exception("Unexpected error during Linear import")
        raise ProblemException(
            code="IMPORT_EXECUTION_ERROR",
            status=status.HTTP_500_INTERNAL_SERVER_ERROR,
            title="Import Execution Error",
            detail=str(exc),
        ) from exc
    else:
        return report
