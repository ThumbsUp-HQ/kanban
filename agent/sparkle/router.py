# Copyright 2026 Kanban Platform Contributors
#
# Licensed under the Apache License, Version 2.0 (the "License");
# you may not use this file except in compliance with the License.
# You may obtain a copy of the License at
#
#     http://www.apache.org/licenses/LICENSE-2.0
#
# Unless required by applicable law or agreed to in writing, software
# distributed under the License is distributed on an "AS IS" BASIS,
# WITHOUT WARRANTIES OR CONDITIONS OF ANY KIND, either express or implied.
# See the License for the specific language governing permissions and
# limitations under the License.
"""FastAPI router for Sparkle FIM completion SSE streaming."""

from __future__ import annotations

import asyncio
import contextlib
import hashlib
import hmac
import json
import logging
from collections.abc import (
    AsyncIterator,  # noqa: TC003  # Runtime annotation for SSE stream generator
    Sequence,  # noqa: TC003  # Runtime annotation for route candidates
)
from typing import Annotated, Any, Final, Literal
from uuid import UUID, uuid4

from fastapi import APIRouter, Cookie, Depends, Header, Request
from fastapi.responses import StreamingResponse
from sqlalchemy import text
from sqlalchemy.exc import SQLAlchemyError

from agent.providers.router import ProviderRouter, RouteCandidate
from agent.sparkle.pipeline import SparkleRequest, SparkleResult, run_sparkle_pipeline
from database.rls.context import _build_rls_bind_stmt_and_params, bind_rls_context
from database.session import RLSContext
from kanban.achievements.evaluator import mint_sparkle_nonce
from kanban.api.deps import PrincipalContext, get_principal
from kanban.api.problems import ProblemException, not_found
from kanban.api.timing import timing_floor

__all__ = ["router", "verify_csrf"]

_logger = logging.getLogger(__name__)

router = APIRouter(prefix="/api/v1/sparkle", tags=["sparkle"])

_MAX_BODY_BYTES: Final[int] = 16384  # 16 KiB
_AAL_LEVEL_MFA: Final[int] = 2


def _to_rls_context(principal: PrincipalContext) -> RLSContext:
    """Build canonical RLSContext preserving all scoped credential and OBO attributes."""
    user_access_hash = principal.user_access_hash
    if user_access_hash is None:
        scopes_str = ",".join(sorted(principal.token_scopes))
        raw = f"{principal.workspace_id}:{principal.principal_id}:{scopes_str}".encode()
        user_access_hash = hashlib.sha256(raw).digest()

    boundary = getattr(principal, "credential_boundary", None)
    scoped_proj = getattr(principal, "scoped_project_id", None)
    cred_projects: tuple[UUID, ...] = ()
    if boundary is None and scoped_proj is not None:
        cred_projects = (scoped_proj,)

    aal: Literal[1, 2] = 2 if principal.aal_level == _AAL_LEVEL_MFA else 1
    return RLSContext(
        principal_id=principal.principal_id,
        workspace_id=principal.workspace_id,
        token_scopes=principal.token_scopes,
        aal_level=aal,
        user_access_hash=user_access_hash,
        agent_principal_id=principal.agent_principal_id,
        ephemeral_project_id=principal.ephemeral_project_id,
        read_only=principal.read_only or (principal.ephemeral_project_id is not None),
        credential_projects=cred_projects,
        credential_boundary=boundary,
    )


async def _bind_sparkle_rls_context(session: Any, rls_ctx: RLSContext) -> None:  # noqa: ANN401
    """Bind canonical RLS context via bind_rls_context (or mock-compatible GUC query)."""
    if hasattr(session, "in_transaction"):
        await bind_rls_context(session, rls_ctx)
        return
    session.info["_binding_in_progress"] = True
    try:
        stmt, params = _build_rls_bind_stmt_and_params(rls_ctx)
        await session.execute(stmt, params)
        if rls_ctx.read_only:
            await session.execute(text("SET LOCAL TRANSACTION READ ONLY"))
        session.info["rls_bound"] = True
        session.info["rls_context"] = rls_ctx
    finally:
        session.info.pop("_binding_in_progress", None)


async def _read_bounded_body(request: Request, max_bytes: int = _MAX_BODY_BYTES) -> bytes:
    """Stream request body chunks up to max_bytes without unbounded memory buffering."""
    content_length = request.headers.get("content-length")
    if (
        content_length is not None
        and content_length.strip().isdigit()
        and int(content_length.strip()) > max_bytes
    ):
        raise ProblemException(
            code="PAYLOAD_TOO_LARGE",
            status=413,
            title="Payload Too Large",
            detail="Request body exceeds 16 KiB limit",
        )

    chunks: list[bytes] = []
    total_bytes = 0
    async for chunk in request.stream():
        total_bytes += len(chunk)
        if total_bytes > max_bytes:
            raise ProblemException(
                code="PAYLOAD_TOO_LARGE",
                status=413,
                title="Payload Too Large",
                detail="Request body exceeds 16 KiB limit",
            )
        chunks.append(chunk)
    return b"".join(chunks)


async def verify_csrf(
    request: Request,
    x_csrf_token: Annotated[str | None, Header(alias="X-CSRF-Token")] = None,
    cookie_token: Annotated[str | None, Cookie(alias="__Host-kb_csrf")] = None,
) -> None:
    """Verify inbound request CSRF token using constant-time __Host-kb_csrf comparison."""
    state_token = getattr(request.state, "csrf_token", None)
    expected = cookie_token or (state_token if isinstance(state_token, str) else None)

    if not x_csrf_token or not expected:
        raise ProblemException(
            code="CSRF_TOKEN_MISSING",
            status=403,
            title="Forbidden",
            detail="CSRF token missing or not provided",
        )

    if not hmac.compare_digest(x_csrf_token, expected):
        raise ProblemException(
            code="CSRF_TOKEN_INVALID",
            status=403,
            title="Forbidden",
            detail="CSRF token mismatch",
        )


async def verify_sparkle_access(  # noqa: C901, PLR0912, PLR0915
    req: SparkleRequest,
    principal: PrincipalContext,
    session_factory: Any,  # noqa: ANN401
) -> UUID | None:
    """Enforce EDIT capability on object_id AND VIEW capability on project_id.

    Rejections use timing-equalized 404 Not Found to prevent resource enumeration.
    Fails closed with 503 Service Unavailable if session_factory is None.
    Returns the resolved canonical project UUID if identified.
    """
    if session_factory is None:
        raise ProblemException(
            code="SERVICE_UNAVAILABLE",
            status=503,
            title="Service Unavailable",
            detail="Authorization backend is not configured",
        )

    rls_ctx = _to_rls_context(principal)

    async with timing_floor():
        if (
            rls_ctx.credential_workspaces
            and rls_ctx.workspace_id not in rls_ctx.credential_workspaces
        ):
            not_found()
        if (
            rls_ctx.credential_capability_mask is not None
            and rls_ctx.credential_capability_mask <= 0
        ):
            not_found()

        sessionmaker_method = getattr(session_factory, "sessionmaker", None)
        session_method = getattr(session_factory, "session", None)
        if callable(sessionmaker_method):
            session_cm = sessionmaker_method()
        elif callable(session_method):
            session_cm = session_method(rls_ctx)
        elif callable(session_factory):
            session_cm = session_factory()
        else:
            session_cm = session_factory

        async with session_cm as session:
            in_tx = hasattr(session, "in_transaction") and session.in_transaction()
            trans_cm = (
                contextlib.nullcontext()
                if in_tx or not hasattr(session, "begin")
                else session.begin()
            )
            async with trans_cm:
                await _bind_sparkle_rls_context(session, rls_ctx)

                target_proj_id: UUID | None = None
                if req.project_id is not None:
                    if isinstance(req.project_id, UUID):
                        target_proj_id = req.project_id
                    else:
                        # req.project_id is str
                        try:
                            target_proj_id = UUID(req.project_id)
                        except ValueError:
                            # Project key/identifier string (e.g. "KAN", "KANBA")
                            # Look up by identifier in caller workspace
                            stmt_key = text(
                                "SELECT id FROM projects "
                                "WHERE identifier = upper(:ident) AND workspace_id = :ws_id"
                            )
                            res_key = await session.execute(
                                stmt_key,
                                {"ident": req.project_id.strip(), "ws_id": principal.workspace_id},
                            )
                            target_proj_id = res_key.scalar_one_or_none()
                            if target_proj_id is None:
                                # Stored function fallback if available
                                try:
                                    func_stmt = text(
                                        "SELECT resolve_project_id_by_key_or_id(:ws_id, :ident)"
                                    )
                                    res_func = await session.execute(
                                        func_stmt,
                                        {
                                            "ws_id": principal.workspace_id,
                                            "ident": req.project_id.strip(),
                                        },
                                    )
                                    target_proj_id = res_func.scalar_one_or_none()
                                except (SQLAlchemyError, OSError, RuntimeError):
                                    target_proj_id = None

                            if target_proj_id is None:
                                not_found()

                if req.object_id is not None:
                    stmt_obj = text(
                        "SELECT project_id FROM issues WHERE id = :obj_id "
                        "UNION ALL SELECT project_id FROM docs WHERE id = :obj_id "
                        "UNION ALL SELECT project_id FROM stickies WHERE id = :obj_id "
                        "UNION ALL SELECT d.project_id FROM pages p "
                        "JOIN docs d ON d.id = p.doc_id WHERE p.id = :obj_id"
                    )
                    res_obj = await session.execute(stmt_obj, {"obj_id": req.object_id})
                    object_proj_id = res_obj.scalar_one_or_none()
                    if target_proj_id is not None and object_proj_id != target_proj_id:
                        not_found()
                    if target_proj_id is None:
                        target_proj_id = object_proj_id

                if req.object_id is None and target_proj_id is None:
                    not_found()

                if rls_ctx.ephemeral_project_id is not None and (
                    target_proj_id is None or target_proj_id != rls_ctx.ephemeral_project_id
                ):
                    not_found()

                if rls_ctx.credential_projects and (
                    target_proj_id is None or target_proj_id not in rls_ctx.credential_projects
                ):
                    not_found()

                if req.object_id is not None:
                    # Must have EDIT capability (bit 4) on target object
                    stmt_edit = text(
                        "SELECT 1 FROM effective_resource_access era "
                        "WHERE era.object_id = :obj_id "
                        "  AND era.principal_id = ANY (app_effective_principal_set()) "
                        "  AND (era.allow_mask & 4) = 4 "
                        "  AND (era.deny_mask & 4) = 0 "
                        "  AND app_has_object_capability(:obj_id, 4)"
                    )
                    res_edit = await session.execute(stmt_edit, {"obj_id": req.object_id})
                    if res_edit.scalar_one_or_none() is None:
                        not_found()

                if target_proj_id is not None:
                    # Must have VIEW capability (bit 1) on target project
                    stmt_view = text(
                        "SELECT 1 FROM effective_resource_access era "
                        "WHERE era.object_id = :proj_id "
                        "  AND era.principal_id = ANY (app_effective_principal_set()) "
                        "  AND (era.allow_mask & 1) = 1 "
                        "  AND (era.deny_mask & 1) = 0 "
                        "  AND app_has_object_capability(:proj_id, 1)"
                    )
                    res_view = await session.execute(stmt_view, {"proj_id": target_proj_id})
                    if res_view.scalar_one_or_none() is None:
                        not_found()

                return target_proj_id


def _resolve_provider_router(request: Request, workspace_id: UUID) -> ProviderRouter:
    """Resolve or construct workspace ProviderRouter from application state."""
    app_router = getattr(request.app.state, "provider_router", None)
    if isinstance(app_router, ProviderRouter):
        return app_router

    candidates: Sequence[RouteCandidate] = getattr(
        request.app.state, "sparkle_route_candidates", ()
    )
    air_gap = getattr(request.app.state, "air_gap_mode", None)
    return ProviderRouter(workspace_id=workspace_id, candidates=candidates, air_gap_mode=air_gap)


async def _mint_completion_nonce(
    session_factory: Any,  # noqa: ANN401
    principal: PrincipalContext,
    completion_id: str,
) -> None:
    """Best-effort persistence of a single-use 5m Sparkle completion nonce."""
    if session_factory is None or not callable(getattr(session_factory, "session", None)):
        return
    try:
        nonce_ctx = _to_rls_context(principal)
        async with session_factory.session(nonce_ctx) as nonce_session:
            await mint_sparkle_nonce(nonce_session, principal.principal_id, completion_id)
    except Exception:
        _logger.debug("Unable to persist Sparkle completion_id nonce", exc_info=True)


@router.post("/complete")
async def complete_sparkle(
    request: Request,
    principal: Annotated[PrincipalContext, Depends(get_principal)],
    _: Annotated[None, Depends(verify_csrf)],
) -> StreamingResponse:
    """Stream Sparkle FIM suggestion via Server-Sent Events."""
    # Enforce streaming request payload size budget (16 KiB)
    raw_body = await _read_bounded_body(request, _MAX_BODY_BYTES)

    try:
        req = SparkleRequest.model_validate_json(raw_body)
    except Exception as exc:
        raise ProblemException(
            code="VALIDATION_FAILED",
            status=422,
            title="Validation Failed",
            detail=str(exc),
        ) from exc

    session_factory = getattr(request.app.state, "session_factory", None)
    resolved_proj_id = await verify_sparkle_access(req, principal, session_factory)
    if resolved_proj_id is not None and req.project_id != resolved_proj_id:
        req = req.model_copy(update={"project_id": resolved_proj_id})

    router_inst = _resolve_provider_router(request, principal.workspace_id)
    embedder_inst = getattr(request.app.state, "embedder", None)

    # Launch pipeline task to support disconnect cancellation
    pipeline_task = asyncio.create_task(
        run_sparkle_pipeline(
            req,
            principal_ctx=principal,
            router=router_inst,
            embedder=embedder_inst,
            session_factory=session_factory,
        )
    )

    async def sse_event_stream() -> AsyncIterator[str]:
        try:
            result: SparkleResult = await pipeline_task
        except asyncio.CancelledError:
            pipeline_task.cancel()
            raise

        _logger.info(
            "sparkle_complete request_id=%s status=%s ttft_ms=%.1f total_ms=%.1f tokens=%d",
            req.client_request_id,
            result.status,
            result.ttft_ms,
            result.total_ms,
            result.tokens,
        )

        if await request.is_disconnected():
            return

        if result.status == "ok":
            completion_id = str(uuid4())
            await _mint_completion_nonce(session_factory, principal, completion_id)
            payload = json.dumps(
                {
                    "text": result.text,
                    "tokens": result.tokens,
                    "completion_id": completion_id,
                }
            )
            yield f"event: completion\ndata: {payload}\n\n"

        if await request.is_disconnected():
            return

        done_payload = json.dumps(
            {
                "status": result.status,
                "ttft_ms": round(result.ttft_ms, 2),
                "total_ms": round(result.total_ms, 2),
            }
        )
        yield f"event: done\ndata: {done_payload}\n\n"

    return StreamingResponse(
        sse_event_stream(),
        media_type="text/event-stream",
        headers={
            "Cache-Control": "no-store",
            "X-Accel-Buffering": "no",
        },
    )
