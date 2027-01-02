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
    AsyncIterator,
    Mapping,
    Sequence,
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
from kanban.security.client_ip import resolve_client_ip
from kanban.security.lemmas.primitives import Capability
from kanban.security.ratelimit.base import RateLimitPolicy
from kanban.security.ratelimit.decorator import _derive_rate_limit_key, _resolve_request_limiter

__all__ = [
    "SPARKLE_COMPLETE_IP_POLICY",
    "SPARKLE_COMPLETE_PRINCIPAL_POLICY",
    "router",
    "verify_csrf",
]

_logger = logging.getLogger(__name__)

router = APIRouter(prefix="/api/v1/sparkle", tags=["sparkle"])

_MAX_BODY_BYTES: Final[int] = 16384  # 16 KiB
_AAL_LEVEL_MFA: Final[int] = 2

SPARKLE_COMPLETE_PRINCIPAL_POLICY: Final[RateLimitPolicy] = RateLimitPolicy(
    name="sparkle_complete_principal",
    limit=30,
    window_seconds=60,
    fail_mode="closed",
)
SPARKLE_COMPLETE_IP_POLICY: Final[RateLimitPolicy] = RateLimitPolicy(
    name="sparkle_complete_ip",
    limit=60,
    window_seconds=60,
    fail_mode="closed",
)


def _required_surface_capability(surface: str) -> tuple[int, str]:
    """Return required write capability bit and name strictly matched to req.surface."""
    if surface == "comment":
        return int(Capability.COMMENT), "COMMENT"
    return int(Capability.EDIT), "EDIT"


def _resolve_sparkle_client_ip(request: Request) -> str:
    """Resolve spoof-resistant client IP from ASGI scope for Sparkle rate limiting.

    Matches kanban/security/client_ip.py fail-closed contract: non-mapping or
    peerless scopes return "unknown" so callers share a single capped bucket
    instead of bypassing per-IP limits via unique keys or forwarding headers.
    """
    scope = getattr(request, "scope", None)
    if not isinstance(scope, Mapping):
        return "unknown"
    settings = getattr(getattr(request, "app", None), "state", None)
    app_settings = getattr(settings, "settings", None)
    trusted_proxies = getattr(app_settings, "trusted_proxies", None)
    return resolve_client_ip(scope, trusted_proxies=trusted_proxies)


async def _hit_rate_limit_fail_closed(
    request: Request,
    limiter: Any,  # noqa: ANN401
    policy: RateLimitPolicy,
    parts: list[str],
) -> None:
    """Execute one fail-closed rate-limit hit, raising 429 or 503 on denial or error."""
    key = _derive_rate_limit_key(request, policy, parts, None)
    try:
        decision = await limiter.hit(policy, key)
    except Exception as exc:
        _logger.warning(
            "Rate limit backend failure for policy %s; failing closed: %s",
            policy.name,
            exc,
        )
        raise ProblemException(
            code="RATE_LIMIT_UNAVAILABLE",
            status=503,
            title="Rate Limiter Unavailable",
            detail="Rate limiting backend is temporarily unavailable",
        ) from exc

    if not decision.allowed:
        raise ProblemException(
            code="RATE_LIMITED",
            status=429,
            title="Rate Limit Exceeded",
            detail=f"Rate limit exceeded for policy '{policy.name}'",
            headers={"Retry-After": str(decision.retry_after_seconds)},
        )


async def _enforce_sparkle_rate_limits(
    request: Request,
    principal: PrincipalContext,
) -> None:
    """Enforce fail-closed per-principal and per-IP rate limits on Sparkle completions."""
    limiter = _resolve_request_limiter(request, None)
    await _hit_rate_limit_fail_closed(
        request,
        limiter,
        SPARKLE_COMPLETE_PRINCIPAL_POLICY,
        [str(principal.workspace_id), str(principal.principal_id)],
    )
    client_ip = _resolve_sparkle_client_ip(request)
    await _hit_rate_limit_fail_closed(
        request,
        limiter,
        SPARKLE_COMPLETE_IP_POLICY,
        [client_ip],
    )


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
    """Enforce VIEW capability and surface-matched write capability (COMMENT or EDIT).

    - Unreadable or nonexistent resources return timing-equalized 404 Not Found
      to prevent resource enumeration.
    - Callers with VIEW access who lack the surface-matched write capability
      (COMMENT for surface='comment', EDIT for summary/description/sticky/doc)
      receive 403 Forbidden and never consume AI budgets.
    - Fails closed with 503 Service Unavailable if session_factory is None.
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
    required_cap, required_cap_name = _required_surface_capability(req.surface)
    view_bit = int(Capability.VIEW)

    async with timing_floor():
        if (
            rls_ctx.credential_workspaces
            and rls_ctx.workspace_id not in rls_ctx.credential_workspaces
        ):
            not_found()
        if rls_ctx.credential_capability_mask is not None and (
            rls_ctx.credential_capability_mask <= 0
            or (rls_ctx.credential_capability_mask & view_bit) != view_bit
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

                if target_proj_id is not None:
                    # Must have VIEW capability (bit 1) on target project
                    stmt_view_proj = text(
                        "SELECT 1 FROM effective_resource_access era "
                        "WHERE era.object_id = :proj_id "
                        "  AND era.principal_id = ANY (app_effective_principal_set()) "
                        "  AND (era.allow_mask & 1) = 1 "
                        "  AND (era.deny_mask & 1) = 0 "
                        "  AND app_has_object_capability(:proj_id, 1)"
                    )
                    res_view_proj = await session.execute(
                        stmt_view_proj, {"proj_id": target_proj_id}
                    )
                    if res_view_proj.scalar_one_or_none() is None:
                        not_found()

                if req.object_id is not None:
                    # Must have VIEW capability (bit 1) on target object (404 if unreadable)
                    stmt_view_obj = text(
                        "SELECT 1 FROM effective_resource_access era "
                        "WHERE era.object_id = :obj_id "
                        "  AND era.principal_id = ANY (app_effective_principal_set()) "
                        "  AND (era.allow_mask & 1) = 1 "
                        "  AND (era.deny_mask & 1) = 0 "
                        "  AND app_has_object_capability(:obj_id, 1)"
                    )
                    res_view_obj = await session.execute(stmt_view_obj, {"obj_id": req.object_id})
                    if res_view_obj.scalar_one_or_none() is None:
                        not_found()

                # Surface-matched write capability check (COMMENT=2 for comment, EDIT=4 otherwise)
                if (
                    rls_ctx.credential_capability_mask is not None
                    and (rls_ctx.credential_capability_mask & required_cap) != required_cap
                ):
                    raise ProblemException(
                        code="FORBIDDEN",
                        status=403,
                        title="Forbidden",
                        detail=(
                            f"Missing required {required_cap_name} capability "
                            f"for Sparkle surface '{req.surface}'"
                        ),
                    )

                write_target_id = req.object_id if req.object_id is not None else target_proj_id
                stmt_write = text(
                    "SELECT 1 FROM effective_resource_access era "
                    "WHERE era.object_id = :target_id "
                    "  AND era.principal_id = ANY (app_effective_principal_set()) "
                    "  AND (era.allow_mask & :cap_bit) = :cap_bit "
                    "  AND (era.deny_mask & :cap_bit) = 0 "
                    "  AND app_has_object_capability(:target_id, :cap_bit)"
                )
                res_write = await session.execute(
                    stmt_write,
                    {"target_id": write_target_id, "cap_bit": required_cap},
                )
                if res_write.scalar_one_or_none() is None:
                    raise ProblemException(
                        code="FORBIDDEN",
                        status=403,
                        title="Forbidden",
                        detail=(
                            f"Missing required {required_cap_name} capability "
                            f"for Sparkle surface '{req.surface}'"
                        ),
                    )

                return target_proj_id


async def _resolve_workspace_air_gap_mode(
    request: Request,
    principal: PrincipalContext,
    session_factory: Any,  # noqa: ANN401
) -> bool | None:
    """Resolve effective air-gap mode combining global state and WorkspaceSettings."""
    global_air_gap = getattr(request.app.state, "air_gap_mode", None)
    if global_air_gap is True:
        return True
    if session_factory is None:
        return True

    rls_ctx = _to_rls_context(principal)
    read_ctx = (
        rls_ctx
        if rls_ctx.read_only
        else RLSContext(
            principal_id=rls_ctx.principal_id,
            workspace_id=rls_ctx.workspace_id,
            token_scopes=rls_ctx.token_scopes,
            aal_level=rls_ctx.aal_level,
            user_access_hash=rls_ctx.user_access_hash,
            agent_principal_id=rls_ctx.agent_principal_id,
            ephemeral_project_id=rls_ctx.ephemeral_project_id,
            read_only=True,
            credential_workspaces=rls_ctx.credential_workspaces,
            credential_projects=rls_ctx.credential_projects,
            credential_capability_mask=rls_ctx.credential_capability_mask,
            credential_boundary=rls_ctx.credential_boundary,
        )
    )

    try:
        sessionmaker_method = getattr(session_factory, "sessionmaker", None)
        session_method = getattr(session_factory, "session", None)
        if callable(sessionmaker_method):
            session_cm = sessionmaker_method()
        elif callable(session_method):
            session_cm = session_method(read_ctx)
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
                await _bind_sparkle_rls_context(session, read_ctx)
                stmt = text(
                    "SELECT air_gap_mode FROM workspace_settings WHERE workspace_id = :ws_id"
                )
                res = await session.execute(stmt, {"ws_id": principal.workspace_id})
                ws_air_gap = res.scalar_one_or_none()
    except Exception as exc:  # noqa: BLE001
        _logger.warning(
            "Unable to read WorkspaceSettings.air_gap_mode for workspace %s; failing closed: %s",
            principal.workspace_id,
            exc,
        )
        return True

    if ws_air_gap is True:
        return True
    if ws_air_gap is False:
        return False
    return global_air_gap if isinstance(global_air_gap, bool) else None


def _resolve_provider_router(
    request: Request,
    workspace_id: UUID,
    *,
    air_gap_mode: bool | None = None,
) -> ProviderRouter:
    """Resolve or construct workspace ProviderRouter with effective air-gap mode."""
    app_router = getattr(request.app.state, "provider_router", None)
    if isinstance(app_router, ProviderRouter):
        effective_air_gap = (
            True
            if app_router.air_gap_mode is True or air_gap_mode is True
            else (air_gap_mode if air_gap_mode is not None else app_router.air_gap_mode)
        )
        if effective_air_gap == app_router.air_gap_mode and app_router.workspace_id == workspace_id:
            return app_router
        return ProviderRouter(
            workspace_id=workspace_id,
            candidates=list(app_router._candidates),  # noqa: SLF001
            air_gap_mode=effective_air_gap,
            required_residency_tier=app_router.required_residency_tier,
            breakers=app_router._breakers,  # noqa: SLF001
            clock=app_router._clock,  # noqa: SLF001
        )

    candidates: Sequence[RouteCandidate] = getattr(
        request.app.state, "sparkle_route_candidates", ()
    )
    global_air_gap = getattr(request.app.state, "air_gap_mode", None)
    effective_air_gap = (
        True
        if global_air_gap is True or air_gap_mode is True
        else (air_gap_mode if air_gap_mode is not None else global_air_gap)
    )
    return ProviderRouter(
        workspace_id=workspace_id,
        candidates=candidates,
        air_gap_mode=effective_air_gap,
    )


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
    # Enforce fail-closed per-principal and per-IP rate limits before body/DB/LLM work
    await _enforce_sparkle_rate_limits(request, principal)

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

    effective_air_gap = await _resolve_workspace_air_gap_mode(request, principal, session_factory)
    router_inst = _resolve_provider_router(
        request,
        principal.workspace_id,
        air_gap_mode=effective_air_gap,
    )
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
