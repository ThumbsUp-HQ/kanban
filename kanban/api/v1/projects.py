"""Project endpoints: CRUD, list and module defaults (S7.2 8c/8f/8p, S3.4)."""

from __future__ import annotations

import uuid  # noqa: TC003  # FastAPI runtime type
from typing import Annotated

from fastapi import APIRouter, Depends, Query, Request, Response
from sqlalchemy.ext.asyncio import AsyncSession  # Required by FastAPI at runtime

from kanban.api.deps import PrincipalContext, get_principal, get_rls_session
from kanban.api.problems import not_found
from kanban.api.timing import timing_floor
from kanban.api.v1.schemas.projects import (
    ModuleDefaultsPut,
    ProjectAutocompleteResponse,
    ProjectCreate,
    ProjectList,
    ProjectMemberAdd,
    ProjectMemberResponse,
    ProjectPatch,
    ProjectResponse,
)
from kanban.attachments.storage import BlobStorageError
from kanban.security.permissions import Capability, require_capability
from kanban.security.ratelimit import ATTACHMENT_UPLOAD_PRINCIPAL
from kanban.security.ratelimit.decorator import rate_limited
from kanban.services import projects as svc
from kanban.services.activity import ActivityEventType, record_activity
from kanban.services.entity_icons import (
    build_icon_response,
    get_blob_store,
    parse_icon_upload,
    process_and_store_icon,
    read_icon_stream,
)

router = APIRouter(prefix="/projects", tags=["projects"])

Caller = Annotated[PrincipalContext, Depends(get_principal)]
Session = Annotated[AsyncSession, Depends(get_rls_session)]


@router.post("", status_code=201, response_model=ProjectResponse, summary="Create a project")
async def create_project(
    body: ProjectCreate, caller: Caller, session: Session, response: Response
) -> ProjectResponse:
    """Create a new project with unique identifier slug and workflow defaults.

    Requires workspace admin or server admin role.
    """
    result = await svc.create_project(session, caller, body)
    await session.commit()
    response.headers["Location"] = f"/api/v1/projects/{result.identifier}"
    return result


@router.get("", response_model=ProjectList, summary="List readable projects")
async def list_projects(
    caller: Caller,
    session: Session,
    cursor: Annotated[str | None, Query(max_length=64)] = None,
    limit: Annotated[int, Query(ge=1, le=100)] = 50,
) -> ProjectList:
    """List all projects visible to the calling principal under row-level security.

    Uses keyset cursor pagination.
    """
    return await svc.list_projects(session, caller, cursor=cursor, limit=limit)


@router.get(
    "/autocomplete",
    response_model=ProjectAutocompleteResponse,
    summary="Autocomplete readable projects",
)
async def autocomplete_projects(
    caller: Caller,
    session: Session,
    q: Annotated[str | None, Query(max_length=120)] = None,
    limit: Annotated[int, Query(ge=1, le=500)] = 200,
) -> ProjectAutocompleteResponse:
    """Return lightweight RLS-visible projects matching optional substring ``q``."""
    return await svc.autocomplete_projects(session, caller, q=q, limit=limit)


@router.get("/{project_ref}", response_model=ProjectResponse, summary="Get a project")
async def get_project(project_ref: str, caller: Caller, session: Session) -> ProjectResponse:
    """Return detailed project metadata.

    Returns jitter-equalized 404 response when absent or unreadable to prevent enumeration.
    """
    async with timing_floor(floor_ms=25.0):
        project = await svc.get_project_or_404(session, caller, project_ref)
        return await svc.serialize_project(session, caller, project)


@router.patch("/{project_ref}", response_model=ProjectResponse, summary="Update a project")
async def patch_project(
    project_ref: str, body: ProjectPatch, caller: Caller, session: Session
) -> ProjectResponse:
    """Update mutable project fields such as name and description markdown.

    Requires project ADMIN role.
    """
    async with timing_floor(floor_ms=25.0):
        result = await svc.update_project(session, caller, project_ref, body)
        await session.commit()
        return result


@router.put(
    "/{project_ref}/module-defaults",
    response_model=ProjectResponse,
    summary="Replace default modules",
)
async def put_module_defaults(
    project_ref: str, body: ModuleDefaultsPut, caller: Caller, session: Session
) -> ProjectResponse:
    """Replace the project's default module assignment list for newly created issues.

    Requires project ADMIN role.
    """
    async with timing_floor(floor_ms=25.0):
        result = await svc.replace_module_defaults(session, caller, project_ref, body.module_ids)
        await session.commit()
        return result


@router.get(
    "/{project_ref}/members",
    response_model=list[ProjectMemberResponse],
    summary="List project members",
)
async def list_project_members(
    project_ref: str, caller: Caller, session: Session
) -> list[ProjectMemberResponse]:
    """List role bindings for principals on this project."""
    async with timing_floor(floor_ms=25.0):
        return await svc.list_project_members(session, caller, project_ref)


@router.post(
    "/{project_ref}/members",
    response_model=ProjectMemberResponse,
    status_code=201,
    summary="Add project member",
)
async def add_project_member(
    project_ref: str, body: ProjectMemberAdd, caller: Caller, session: Session
) -> ProjectMemberResponse:
    """Bind a principal to a project role (PROJECT_ADMIN, MEMBER, VIEWER).

    Requires project ADMIN role.
    """
    async with timing_floor(floor_ms=25.0):
        result = await svc.add_project_member(session, caller, project_ref, body)
        await session.commit()
        return result


@router.delete(
    "/{project_ref}/members/{principal_id}",
    status_code=204,
    summary="Remove project member",
)
async def delete_project_member(
    project_ref: str, principal_id: uuid.UUID, caller: Caller, session: Session
) -> Response:
    """Remove a principal role binding from this project.

    Requires project ADMIN role.
    """
    async with timing_floor(floor_ms=25.0):
        await svc.delete_project_member(session, caller, project_ref, principal_id)
        await session.commit()
        return Response(status_code=204)


async def _principal_icon_rate_key(request: Request) -> list[str]:
    """Extract authenticated principal ID for icon upload/delete rate limiting."""
    caller = await get_principal(request)
    return [str(caller.principal_id)]


@router.put(
    "/{project_ref}/icon",
    response_model=ProjectResponse,
    summary="Upload and set project icon image",
    dependencies=[
        Depends(rate_limited(ATTACHMENT_UPLOAD_PRINCIPAL, key_func=_principal_icon_rate_key))
    ],
)
async def put_project_icon(
    project_ref: str,
    request: Request,
    caller: Caller,
    session: Session,
) -> ProjectResponse:
    """Upload, sanitize/re-encode (PNG/JPEG/WebP <=512px or SVG), and set project icon."""
    async with timing_floor(floor_ms=25.0):
        project = await svc.get_project_or_404(session, caller, project_ref)
        await require_capability(session, caller, project.id, Capability.ADMIN)

        body_bytes = await read_icon_stream(request)
        filename, declared_ct, raw_bytes = parse_icon_upload(request, body_bytes)
        storage_key, content_type, sha_bytes = await process_and_store_icon(
            request,
            filename=filename,
            declared_ct=declared_ct,
            raw_bytes=raw_bytes,
            session=session,
        )

        project.icon_type = "image"
        project.icon_emoji = None
        project.icon_storage_key = storage_key
        project.icon_content_type = content_type
        project.icon_sha256 = sha_bytes
        await session.flush()

        await record_activity(
            session,
            workspace_id=caller.workspace_id,
            object_id=project.id,
            actor_principal_id=caller.principal_id,
            event_type=ActivityEventType.PROJECT_ICON_UPDATED,
            payload={
                "icon_type": "image",
                "content_type": content_type,
                "sha256": sha_bytes.hex(),
            },
        )
        await session.commit()
        return await svc.serialize_project(session, caller, project)


@router.delete(
    "/{project_ref}/icon",
    response_model=ProjectResponse,
    summary="Remove project icon and reset to letters",
    dependencies=[
        Depends(rate_limited(ATTACHMENT_UPLOAD_PRINCIPAL, key_func=_principal_icon_rate_key))
    ],
)
async def delete_project_icon(
    project_ref: str,
    caller: Caller,
    session: Session,
) -> ProjectResponse:
    """Clear project icon and reset ``icon_type`` to ``'letters'``."""
    async with timing_floor(floor_ms=25.0):
        project = await svc.get_project_or_404(session, caller, project_ref)
        await require_capability(session, caller, project.id, Capability.ADMIN)

        project.icon_type = "letters"
        project.icon_emoji = None
        project.icon_storage_key = None
        project.icon_content_type = None
        project.icon_sha256 = None
        await session.flush()

        await record_activity(
            session,
            workspace_id=caller.workspace_id,
            object_id=project.id,
            actor_principal_id=caller.principal_id,
            event_type=ActivityEventType.PROJECT_ICON_REMOVED,
            payload={"icon_type": "letters"},
        )
        await session.commit()
        return await svc.serialize_project(session, caller, project)


@router.get(
    "/{project_ref}/icon",
    summary="Retrieve project icon image bytes",
)
async def get_project_icon(
    project_ref: str,
    request: Request,
    caller: Caller,
    session: Session,
    v: str | None = None,  # noqa: ARG001
) -> Response:
    """Serve sanitized project icon bytes enforcing project VIEW capability."""
    async with timing_floor(floor_ms=25.0):
        project = await svc.get_project_or_404(session, caller, project_ref)
        await require_capability(session, caller, project.id, Capability.VIEW)

        if project.icon_type != "image" or not project.icon_storage_key:
            not_found()

        blob_store = get_blob_store(request)
        try:
            data = blob_store.read(project.icon_storage_key)
        except BlobStorageError:
            not_found()

        return build_icon_response(
            request,
            data=data,
            content_type=project.icon_content_type or "image/png",
            sha256_bytes=project.icon_sha256,
        )
