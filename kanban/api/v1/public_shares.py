# Copyright 2026 Kanban Platform Contributors
# Apache-2.0 License. See LICENSE for details.
"""REST endpoints for hardened multi-preset project public shares (KAN-604).

Mounts:
- Authenticated Admin Governance:
    GET    /api/v1/projects/{project_ref}/public-shares
    POST   /api/v1/projects/{project_ref}/public-shares
    POST   /api/v1/projects/{project_ref}/public-shares/revoke-all
    GET    /api/v1/projects/{project_ref}/public-shares/{share_id}
    PATCH  /api/v1/projects/{project_ref}/public-shares/{share_id}
    POST   /api/v1/projects/{project_ref}/public-shares/{share_id}/rotate
    POST   /api/v1/projects/{project_ref}/public-shares/{share_id}/revoke
- Unauthenticated Hardened Public Share Views:
    GET    /api/v1/public/shares/{token}
    GET    /api/v1/public/shares/{token}/issues
    GET    /api/v1/public/shares/{token}/issues/{issue_key}
    GET    /api/v1/public/shares/{token}/issues/{issue_key}/comments
    GET    /api/v1/public/shares/{token}/issues/{issue_key}/history
    GET    /api/v1/public/shares/{token}/cycles
    GET    /api/v1/public/shares/{token}/modules
    GET    /api/v1/public/shares/{token}/docs
    GET    /api/v1/public/shares/{token}/stickies
    GET    /api/v1/public/shares/{token}/analytics
    GET    /api/v1/public/shares/{token}/views
    GET    /api/v1/public/shares/{token}/attachments/{attachment_id}
    GET    /api/v1/public/shares/{token}/icon
"""

from __future__ import annotations

import hashlib
import os
import re
import secrets
import uuid  # noqa: TC003  # Runtime FastAPI path/query parameter resolution
from typing import TYPE_CHECKING, Annotated, Final

from fastapi import APIRouter, Depends, Query, Request, Response
from fastapi.exceptions import RequestValidationError
from fastapi.routing import APIRoute
from sqlalchemy.ext.asyncio import AsyncSession

from kanban.api.deps import PrincipalContext, get_principal, get_rls_session
from kanban.api.problems import FieldError, ProblemException
from kanban.api.timing import timing_floor
from kanban.api.v1.schemas.public_share import (
    PublicShareAdminListResponse,
    PublicShareAdminResponse,
    PublicShareAnalyticsResponse,
    PublicShareCommentListResponse,
    PublicShareCreateRequest,
    PublicShareCycleListResponse,
    PublicShareDocListResponse,
    PublicShareHistoryListResponse,
    PublicShareIssueListResponse,
    PublicShareIssueSummary,
    PublicShareManifestResponse,
    PublicShareModuleListResponse,
    PublicShareRevokeAllResponse,
    PublicShareSavedViewListResponse,
    PublicShareSortKey,
    PublicShareStickyListResponse,
    PublicShareUpdateRequest,
)
from kanban.attachments.sniff import sanitize_content_disposition_filename
from kanban.attachments.storage import BlobStorageError
from kanban.auth.mfa.policy import require_admin_aal2
from kanban.oauth.server import resolve_public_base_url
from kanban.security.client_ip import resolve_client_ip
from kanban.security.envelope import KekProvider, StaticKekProvider
from kanban.security.ratelimit import (
    PUBLIC_SHARE_READ_IP,
    RateLimitDecision,
    RateLimitPolicy,
)
from kanban.security.ratelimit.decorator import rate_limited
from kanban.services import public_share_service as svc
from kanban.services.entity_icons import get_blob_store

if TYPE_CHECKING:
    from collections.abc import Awaitable, Callable, Coroutine
    from typing import Any

    from database.session import RLSSessionFactory

CallerAal1 = Annotated[PrincipalContext, Depends(get_principal)]
CallerAal2 = Annotated[PrincipalContext, Depends(require_admin_aal2)]
Session = Annotated[AsyncSession, Depends(get_rls_session)]


def _get_kek_provider(request: Request) -> KekProvider:
    """Resolve KEK provider from application state or key material."""
    existing: KekProvider | None = getattr(request.app.state, "kek_provider", None)
    if existing is not None:
        return existing

    km = getattr(request.app.state, "key_material", None)
    if km is not None:
        resolved = StaticKekProvider.from_key_material(km)
        request.app.state.kek_provider = resolved
        return resolved

    try:
        from kanban.security.keys import load_key_material  # noqa: PLC0415

        loaded_km = load_key_material()
        resolved = StaticKekProvider.from_key_material(loaded_km)
        request.app.state.kek_provider = resolved
    except Exception:  # noqa: BLE001
        if os.environ.get("PYTEST_CURRENT_TEST"):
            fallback = StaticKekProvider({"kek-v1": secrets.token_bytes(32)}, current="kek-v1")
            request.app.state.kek_provider = fallback
            return fallback
        raise ProblemException(
            code="KEY_MATERIAL_UNAVAILABLE",
            status=500,
            title="Server Configuration Error",
            detail="Platform KEK material is not configured.",
        ) from None
    else:
        return resolved


def _get_session_factory(request: Request) -> RLSSessionFactory:
    """Retrieve configured RLSSessionFactory from application state."""
    sf: RLSSessionFactory | None = getattr(request.app.state, "session_factory", None)
    if sf is None:
        msg = "RLS session factory is not configured on app.state.session_factory"
        raise RuntimeError(msg)
    return sf


def _apply_admin_share_headers(headers: dict[str, str] | Any) -> None:  # noqa: ANN401
    """Enforce mandatory non-caching headers on all admin public-share responses."""
    for key, val in svc.ADMIN_PUBLIC_SHARE_HEADERS.items():
        headers[key] = val


def _apply_public_share_headers(headers: dict[str, str] | Any) -> None:  # noqa: ANN401
    """Enforce mandatory non-caching, non-indexing, no-referrer headers on public responses."""
    for key, val in svc.PUBLIC_SHARE_HEADERS.items():
        headers[key] = val


PUBLIC_SHARE_READ_TOKEN = RateLimitPolicy(
    name="public_share_read_token",
    limit=300,
    window_seconds=60,
    fail_mode="closed",
)

PUBLIC_SHARE_ANALYTICS_IP = RateLimitPolicy(
    name="public_share_analytics_ip",
    limit=15,
    window_seconds=60,
    fail_mode="closed",
)

PUBLIC_SHARE_ANALYTICS_TOKEN = RateLimitPolicy(
    name="public_share_analytics_token",
    limit=30,
    window_seconds=60,
    fail_mode="closed",
)


def _token_rl_parts(req: Request) -> list[str]:
    """Extract normalized SHA-256 token digest for per-token rate-limit bucketing."""
    raw = str(req.path_params.get("token", "")).strip()
    digest = hashlib.sha256(raw.encode("utf-8", errors="replace")).hexdigest()
    return [digest]


_base_public_ip_limiter = rate_limited(
    PUBLIC_SHARE_READ_IP,
    key_func=lambda req: [resolve_client_ip(req.scope)],
)
_base_public_token_limiter = rate_limited(
    PUBLIC_SHARE_READ_TOKEN,
    key_func=_token_rl_parts,
)
_analytics_ip_limiter = rate_limited(
    PUBLIC_SHARE_ANALYTICS_IP,
    key_func=lambda req: [resolve_client_ip(req.scope)],
)
_analytics_token_limiter = rate_limited(
    PUBLIC_SHARE_ANALYTICS_TOKEN,
    key_func=_token_rl_parts,
)


async def _run_rate_limiters(
    request: Request,
    limiters: tuple[Callable[[Request], Awaitable[RateLimitDecision]], ...],
) -> RateLimitDecision:
    """Execute one or more rate limiters and preserve mandatory public share headers on 429/503."""
    last_decision: RateLimitDecision | None = None
    try:
        for limiter in limiters:
            last_decision = await limiter(request)
    except ProblemException as exc:
        merged = dict(svc.PUBLIC_SHARE_HEADERS)
        if exc.headers:
            merged.update(exc.headers)
        exc.headers = merged
        raise
    if last_decision is None:
        msg = "At least one rate limiter is required"
        raise RuntimeError(msg)
    return last_decision


async def _public_share_rate_limit(request: Request) -> RateLimitDecision:
    """Apply IP and token sliding-window rate limits preserving public share headers on 429."""
    return await _run_rate_limiters(
        request,
        (_base_public_ip_limiter, _base_public_token_limiter),
    )


async def _public_share_analytics_rate_limit(request: Request) -> RateLimitDecision:
    """Apply stricter per-IP and per-token rate limits for heavy analytics requests."""
    return await _run_rate_limiters(
        request,
        (_analytics_ip_limiter, _analytics_token_limiter),
    )


_PYDANTIC_URL_RE = re.compile(r"\s*\[URL:\s*https://errors\.pydantic\.dev/[^\]]+\]")


def _validation_error_to_problem(
    exc: RequestValidationError,
    *,
    headers: dict[str, str] | None = None,
) -> ProblemException:
    """Convert a FastAPI RequestValidationError into a 422 ProblemException with headers."""
    field_errors: list[FieldError] = []
    for err in exc.errors():
        loc = err.get("loc", ())
        path_segments = [str(elem) for elem in loc if elem != "body"]
        path_str = ".".join(path_segments) if path_segments else "body"
        msg = _PYDANTIC_URL_RE.sub("", str(err.get("msg", "Invalid value"))).strip()
        field_errors.append(FieldError(path=path_str, message=msg))

    return ProblemException(
        code="VALIDATION_FAILED",
        status=422,
        title="Validation Failed",
        detail="Request validation failed",
        errors=field_errors or None,
        headers=dict(svc.PUBLIC_SHARE_HEADERS if headers is None else headers),
    )


class AdminPublicShareRoute(APIRoute):
    """Custom APIRoute guaranteeing non-caching headers on all admin public-share responses."""

    def get_route_handler(
        self,
    ) -> Callable[[Request], Coroutine[Any, Any, Response]]:
        """Wrap endpoint handler to stamp Cache-Control and Pragma headers on all responses."""
        original_handler = super().get_route_handler()

        async def _wrapped(request: Request) -> Response:
            try:
                response = await original_handler(request)
            except RequestValidationError as exc:
                raise _validation_error_to_problem(
                    exc,
                    headers=dict(svc.ADMIN_PUBLIC_SHARE_HEADERS),
                ) from exc
            except ProblemException as exc:
                merged = dict(svc.ADMIN_PUBLIC_SHARE_HEADERS)
                if exc.headers:
                    merged.update(exc.headers)
                exc.headers = merged
                raise
            _apply_admin_share_headers(response.headers)
            return response

        return _wrapped


class PublicShareRoute(APIRoute):
    """Custom APIRoute guaranteeing public share security headers and timing floor."""

    def get_route_handler(
        self,
    ) -> Callable[[Request], Coroutine[Any, Any, Response]]:
        """Wrap endpoint handler to stamp mandatory public share headers and timing floor."""
        original_handler = super().get_route_handler()

        async def _wrapped(request: Request) -> Response:
            try:
                async with timing_floor(floor_ms=25.0):
                    response = await original_handler(request)
            except RequestValidationError as exc:
                raise _validation_error_to_problem(exc) from exc
            except ProblemException as exc:
                merged = dict(svc.PUBLIC_SHARE_HEADERS)
                if exc.headers:
                    merged.update(exc.headers)
                exc.headers = merged
                raise
            _apply_public_share_headers(response.headers)
            return response

        return _wrapped


admin_router = APIRouter(
    prefix="/projects/{project_ref}/public-shares",
    tags=["project-public-shares"],
    route_class=AdminPublicShareRoute,
)

public_router = APIRouter(
    prefix="/public/shares/{token}",
    tags=["public-shares"],
    route_class=PublicShareRoute,
    dependencies=[Depends(_public_share_rate_limit)],
)


# ---------------------------------------------------------------------------
# Authenticated Admin Governance Endpoints
# ---------------------------------------------------------------------------


@admin_router.get(
    "",
    response_model=PublicShareAdminListResponse,
    summary="List project public share presets",
)
async def list_public_shares(
    project_ref: str,
    request: Request,
    caller: CallerAal1,
    session: Session,
    *,
    include_revoked: Annotated[
        bool,
        Query(description="Include permanently revoked shares"),
    ] = False,
) -> PublicShareAdminListResponse:
    """List public share presets (metadata at AAL1; live token unsealing requires verified AAL2)."""
    async with timing_floor(floor_ms=25.0):
        kek = _get_kek_provider(request)
        base_url = resolve_public_base_url(request)
        return await svc.list_project_public_shares(
            session,
            caller,
            project_ref,
            include_revoked=include_revoked,
            kek=kek,
            base_url=base_url,
        )


@admin_router.post(
    "",
    status_code=201,
    response_model=PublicShareAdminResponse,
    summary="Create a public project share preset",
)
async def create_public_share(
    project_ref: str,
    body: PublicShareCreateRequest,
    request: Request,
    caller: CallerAal2,
    session: Session,
) -> PublicShareAdminResponse:
    """Create a hardened public share link (WORKSPACE_ADMIN or SERVER_ADMIN + AAL2 required)."""
    async with timing_floor(floor_ms=25.0):
        kek = _get_kek_provider(request)
        base_url = resolve_public_base_url(request)
        result = await svc.create_project_public_share(
            session,
            caller,
            project_ref,
            body,
            kek=kek,
            base_url=base_url,
        )
        await session.commit()
        return result


@admin_router.post(
    "/revoke-all",
    response_model=PublicShareRevokeAllResponse,
    summary="Revoke all active public shares on a project",
)
async def revoke_all_public_shares(
    project_ref: str,
    caller: CallerAal1,
    session: Session,
) -> PublicShareRevokeAllResponse:
    """Permanently revoke every active public share on a project (PROJECT_ADMIN+ at AAL1)."""
    async with timing_floor(floor_ms=25.0):
        result = await svc.revoke_all_project_public_shares(session, caller, project_ref)
        await session.commit()
        return result


@admin_router.get(
    "/{share_id}",
    response_model=PublicShareAdminResponse,
    summary="Get a project public share preset",
)
async def get_public_share(
    project_ref: str,
    share_id: uuid.UUID,
    request: Request,
    caller: CallerAal1,
    session: Session,
) -> PublicShareAdminResponse:
    """Retrieve one public share preset (metadata at AAL1; live token unsealing requires AAL2)."""
    async with timing_floor(floor_ms=25.0):
        kek = _get_kek_provider(request)
        base_url = resolve_public_base_url(request)
        return await svc.get_project_public_share(
            session,
            caller,
            project_ref,
            share_id,
            kek=kek,
            base_url=base_url,
        )


@admin_router.patch(
    "/{share_id}",
    response_model=PublicShareAdminResponse,
    summary="Update an active project public share preset",
)
async def update_public_share(  # noqa: PLR0913, PLR0917
    project_ref: str,
    share_id: uuid.UUID,
    body: PublicShareUpdateRequest,
    request: Request,
    caller: CallerAal2,
    session: Session,
) -> PublicShareAdminResponse:
    """Update an active public share preset (WORKSPACE_ADMIN or SERVER_ADMIN + AAL2 required)."""
    async with timing_floor(floor_ms=25.0):
        kek = _get_kek_provider(request)
        base_url = resolve_public_base_url(request)
        result = await svc.update_project_public_share(
            session,
            caller,
            project_ref,
            share_id,
            body,
            kek=kek,
            base_url=base_url,
        )
        await session.commit()
        return result


@admin_router.post(
    "/{share_id}/rotate",
    response_model=PublicShareAdminResponse,
    summary="Rotate the bearer token on an active public share",
)
async def rotate_public_share(
    project_ref: str,
    share_id: uuid.UUID,
    request: Request,
    caller: CallerAal2,
    session: Session,
) -> PublicShareAdminResponse:
    """Rotate token on an active public share (WORKSPACE_ADMIN or SERVER_ADMIN + AAL2 required)."""
    async with timing_floor(floor_ms=25.0):
        kek = _get_kek_provider(request)
        base_url = resolve_public_base_url(request)
        result = await svc.rotate_project_public_share(
            session,
            caller,
            project_ref,
            share_id,
            kek=kek,
            base_url=base_url,
        )
        await session.commit()
        return result


@admin_router.post(
    "/{share_id}/revoke",
    response_model=PublicShareAdminResponse,
    summary="Permanently revoke a project public share",
)
async def revoke_public_share(
    project_ref: str,
    share_id: uuid.UUID,
    caller: CallerAal1,
    session: Session,
) -> PublicShareAdminResponse:
    """Permanently revoke a public share preset (PROJECT_ADMIN+ at AAL1)."""
    async with timing_floor(floor_ms=25.0):
        result = await svc.revoke_project_public_share(session, caller, project_ref, share_id)
        await session.commit()
        return result


# ---------------------------------------------------------------------------
# Unauthenticated Read-Only Public Share Endpoints (FORCE RLS Contained)
# ---------------------------------------------------------------------------


@public_router.get(
    "",
    response_model=PublicShareManifestResponse,
    summary="Get public project share bootstrap manifest",
)
async def get_public_share_manifest(
    token: str,
    request: Request,
) -> PublicShareManifestResponse:
    """Return unauthenticated bootstrap manifest intersected with live project feature toggles."""
    async with (
        timing_floor(floor_ms=25.0),
        svc.open_public_share_session(_get_session_factory(request), token) as bundle,
    ):
        return await svc.build_public_manifest(bundle)


@public_router.get(
    "/issues",
    response_model=PublicShareIssueListResponse,
    summary="List public shared project issues",
)
async def list_public_share_issues(  # noqa: PLR0913, PLR0917
    token: str,
    request: Request,
    state_id: Annotated[uuid.UUID | None, Query()] = None,
    state_groups: Annotated[str | None, Query(max_length=128)] = None,
    state_ids: Annotated[str | None, Query(max_length=1200)] = None,
    q: Annotated[str | None, Query()] = None,
    sort: Annotated[PublicShareSortKey, Query()] = "board_rank",
    per_lane_limit: Annotated[
        int | None,
        Query(ge=1, le=svc.PUBLIC_SHARE_PER_LANE_MAX_LIMIT),
    ] = None,
    cycle_id: Annotated[uuid.UUID | None, Query()] = None,
    module_id: Annotated[uuid.UUID | None, Query()] = None,
    limit: Annotated[int, Query(ge=1, le=svc.PUBLIC_SHARE_LIST_MAX_LIMIT)] = (
        svc.PUBLIC_SHARE_LIST_DEFAULT_LIMIT
    ),
    offset: Annotated[int, Query(ge=0, le=svc.PUBLIC_SHARE_LIST_MAX_OFFSET)] = 0,
) -> PublicShareIssueListResponse:
    """List allowlisted active issues under FORCE RLS containment."""
    async with (
        timing_floor(floor_ms=25.0),
        svc.open_public_share_session(_get_session_factory(request), token) as bundle,
    ):
        return await svc.list_public_issues(
            bundle,
            state_id=state_id,
            state_groups=state_groups,
            state_ids=state_ids,
            q=q,
            sort=sort,
            per_lane_limit=per_lane_limit,
            cycle_id=cycle_id,
            module_id=module_id,
            limit=limit,
            offset=offset,
        )


@public_router.get(
    "/issues/{issue_key}",
    response_model=PublicShareIssueSummary,
    summary="Get one public shared project issue",
)
async def get_public_share_issue(
    token: str,
    issue_key: str,
    request: Request,
) -> PublicShareIssueSummary:
    """Retrieve one allowlisted issue by key under FORCE RLS containment."""
    async with (
        timing_floor(floor_ms=25.0),
        svc.open_public_share_session(_get_session_factory(request), token) as bundle,
    ):
        return await svc.get_public_issue(bundle, issue_key)


@public_router.get(
    "/issues/{issue_key}/comments",
    response_model=PublicShareCommentListResponse,
    summary="List comments on a public shared issue",
)
async def list_public_share_issue_comments(
    token: str,
    issue_key: str,
    request: Request,
    limit: Annotated[int, Query(ge=1, le=svc.PUBLIC_SHARE_LIST_MAX_LIMIT)] = (
        svc.PUBLIC_SHARE_LIST_DEFAULT_LIMIT
    ),
    offset: Annotated[int, Query(ge=0, le=svc.PUBLIC_SHARE_LIST_MAX_OFFSET)] = 0,
) -> PublicShareCommentListResponse:
    """List allowlisted comments (returns 404 if show_comments=False)."""
    async with (
        timing_floor(floor_ms=25.0),
        svc.open_public_share_session(_get_session_factory(request), token) as bundle,
    ):
        return await svc.list_public_issue_comments(
            bundle,
            issue_key,
            limit=limit,
            offset=offset,
        )


@public_router.get(
    "/issues/{issue_key}/history",
    response_model=PublicShareHistoryListResponse,
    summary="List allowlisted history events on a public shared issue",
)
async def list_public_share_issue_history(
    token: str,
    issue_key: str,
    request: Request,
    limit: Annotated[int, Query(ge=1, le=svc.PUBLIC_SHARE_LIST_MAX_LIMIT)] = (
        svc.PUBLIC_SHARE_LIST_DEFAULT_LIMIT
    ),
    offset: Annotated[int, Query(ge=0, le=svc.PUBLIC_SHARE_LIST_MAX_OFFSET)] = 0,
) -> PublicShareHistoryListResponse:
    """List positive-allowlisted scrubbed issue history (returns 404 if show_history=False)."""
    async with (
        timing_floor(floor_ms=25.0),
        svc.open_public_share_session(_get_session_factory(request), token) as bundle,
    ):
        return await svc.list_public_issue_history(
            bundle,
            issue_key,
            limit=limit,
            offset=offset,
        )


@public_router.get(
    "/cycles",
    response_model=PublicShareCycleListResponse,
    summary="List cycles on a public shared project",
)
async def list_public_share_cycles(
    token: str,
    request: Request,
    limit: Annotated[int, Query(ge=1, le=svc.PUBLIC_SHARE_LIST_MAX_LIMIT)] = (
        svc.PUBLIC_SHARE_LIST_DEFAULT_LIMIT
    ),
    offset: Annotated[int, Query(ge=0, le=svc.PUBLIC_SHARE_LIST_MAX_OFFSET)] = 0,
) -> PublicShareCycleListResponse:
    """List allowlisted project cycles (returns 404 if cycles view is disabled)."""
    async with (
        timing_floor(floor_ms=25.0),
        svc.open_public_share_session(_get_session_factory(request), token) as bundle,
    ):
        return await svc.list_public_cycles(bundle, limit=limit, offset=offset)


@public_router.get(
    "/modules",
    response_model=PublicShareModuleListResponse,
    summary="List modules on a public shared project",
)
async def list_public_share_modules(
    token: str,
    request: Request,
    limit: Annotated[int, Query(ge=1, le=svc.PUBLIC_SHARE_LIST_MAX_LIMIT)] = (
        svc.PUBLIC_SHARE_LIST_DEFAULT_LIMIT
    ),
    offset: Annotated[int, Query(ge=0, le=svc.PUBLIC_SHARE_LIST_MAX_OFFSET)] = 0,
) -> PublicShareModuleListResponse:
    """List allowlisted project modules (returns 404 if modules view is disabled)."""
    async with (
        timing_floor(floor_ms=25.0),
        svc.open_public_share_session(_get_session_factory(request), token) as bundle,
    ):
        return await svc.list_public_modules(bundle, limit=limit, offset=offset)


@public_router.get(
    "/docs",
    response_model=PublicShareDocListResponse,
    summary="List docs and pages on a public shared project",
)
async def list_public_share_docs(
    token: str,
    request: Request,
    limit: Annotated[int, Query(ge=1, le=svc.PUBLIC_SHARE_DOCS_MAX_LIMIT)] = (
        svc.PUBLIC_SHARE_DOCS_DEFAULT_LIMIT
    ),
    offset: Annotated[int, Query(ge=0, le=svc.PUBLIC_SHARE_LIST_MAX_OFFSET)] = 0,
) -> PublicShareDocListResponse:
    """List allowlisted project docs (returns 404 if project_docs view is disabled)."""
    async with (
        timing_floor(floor_ms=25.0),
        svc.open_public_share_session(_get_session_factory(request), token) as bundle,
    ):
        return await svc.list_public_docs(bundle, limit=limit, offset=offset)


@public_router.get(
    "/stickies",
    response_model=PublicShareStickyListResponse,
    summary="List stickies on a public shared project",
)
async def list_public_share_stickies(
    token: str,
    request: Request,
    limit: Annotated[int, Query(ge=1, le=svc.PUBLIC_SHARE_LIST_MAX_LIMIT)] = (
        svc.PUBLIC_SHARE_LIST_DEFAULT_LIMIT
    ),
    offset: Annotated[int, Query(ge=0, le=svc.PUBLIC_SHARE_LIST_MAX_OFFSET)] = 0,
) -> PublicShareStickyListResponse:
    """List allowlisted project stickies (returns 404 if project_stickies view is disabled)."""
    async with (
        timing_floor(floor_ms=25.0),
        svc.open_public_share_session(_get_session_factory(request), token) as bundle,
    ):
        return await svc.list_public_stickies(bundle, limit=limit, offset=offset)


@public_router.get(
    "/analytics",
    response_model=PublicShareAnalyticsResponse,
    summary="Compute flow analytics on a public shared project",
    dependencies=[Depends(_public_share_analytics_rate_limit)],
)
async def get_public_share_analytics(  # noqa: PLR0913, PLR0917
    token: str,
    request: Request,
    window_days: Annotated[int, Query(ge=1, le=366)] = 90,
    horizon_days: Annotated[int, Query(ge=1, le=366)] = 14,
    target_items: Annotated[int, Query(ge=1, le=10000)] = 20,
    trials: Annotated[
        int,
        Query(
            ge=svc.PUBLIC_SHARE_ANALYTICS_MIN_TRIALS,
            le=svc.PUBLIC_SHARE_ANALYTICS_MAX_TRIALS,
        ),
    ] = svc.PUBLIC_SHARE_ANALYTICS_DEFAULT_TRIALS,
    seed: Annotated[int | None, Query()] = None,
) -> PublicShareAnalyticsResponse:
    """Compute allowlisted flow telemetry (returns 404 if analytics view is disabled)."""
    async with (
        timing_floor(floor_ms=25.0),
        svc.open_public_share_session(_get_session_factory(request), token) as bundle,
    ):
        return await svc.get_public_analytics(
            bundle,
            window_days=window_days,
            horizon_days=horizon_days,
            target_items=target_items,
            trials=trials,
            seed=seed,
        )


@public_router.get(
    "/views",
    response_model=PublicShareSavedViewListResponse,
    summary="List non-private saved views on a public shared project",
)
async def list_public_share_views(
    token: str,
    request: Request,
    limit: Annotated[int, Query(ge=1, le=svc.PUBLIC_SHARE_LIST_MAX_LIMIT)] = (
        svc.PUBLIC_SHARE_LIST_DEFAULT_LIMIT
    ),
    offset: Annotated[int, Query(ge=0, le=svc.PUBLIC_SHARE_LIST_MAX_OFFSET)] = 0,
) -> PublicShareSavedViewListResponse:
    """List allowlisted non-private saved views (returns 404 if saved_views is disabled)."""
    async with (
        timing_floor(floor_ms=25.0),
        svc.open_public_share_session(_get_session_factory(request), token) as bundle,
    ):
        return await svc.list_public_views(bundle, limit=limit, offset=offset)


_SAFE_MEDIA_TYPES: Final[dict[str, str]] = {
    "image/png": "image/png",
    "image/jpeg": "image/jpeg",
    "image/webp": "image/webp",
    "image/avif": "image/avif",
    "image/gif": "image/gif",
    "image/svg+xml": "image/svg+xml",
    "application/pdf": "application/pdf",
}


def _build_raster_blob_response(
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


def _build_blob_response(
    content: bytes,
    raw_media_type: str | None,
    headers: dict[str, str],
) -> Response:
    safe_media_type = _SAFE_MEDIA_TYPES.get(raw_media_type or "", "application/octet-stream")
    if safe_media_type in ("image/png", "image/jpeg", "image/webp", "image/avif", "image/gif"):
        return _build_raster_blob_response(content, safe_media_type, headers)
    if safe_media_type == "image/svg+xml":
        return Response(content=content, media_type="image/svg+xml", headers=headers)
    if safe_media_type == "application/pdf":
        return Response(content=content, media_type="application/pdf", headers=headers)
    return Response(content=content, media_type="application/octet-stream", headers=headers)


@public_router.get(
    "/attachments/{attachment_id}",
    summary="Retrieve an active project attachment via public share",
)
async def get_public_share_attachment(
    token: str,
    attachment_id: uuid.UUID,
    request: Request,
) -> Response:
    """Serve active project attachment with strict sandbox CSP when show_attachments=True."""
    async with (
        timing_floor(floor_ms=25.0),
        svc.open_public_share_session(_get_session_factory(request), token) as bundle,
    ):
        attachment = await svc.get_public_attachment_or_404(bundle, attachment_id)
        blob_store = get_blob_store(request)
        try:
            blob_bytes = blob_store.read(attachment.storage_key)
        except BlobStorageError:
            svc.public_not_found()

    safe_media_type = _SAFE_MEDIA_TYPES.get(
        attachment.content_type or "",
        "application/octet-stream",
    )
    safe_filename = sanitize_content_disposition_filename(
        attachment.original_filename,
        safe_media_type,
    )
    is_download = request.query_params.get("download") == "1"
    if (
        safe_media_type in ("image/svg+xml", "application/pdf", "application/octet-stream")
        or is_download
    ):
        disposition = f'attachment; filename="{safe_filename}"'
    else:
        disposition = f'inline; filename="{safe_filename}"'

    headers = {
        **svc.PUBLIC_SHARE_HEADERS,
        "Content-Security-Policy": "default-src 'none'; sandbox",
        "X-Content-Type-Options": "nosniff",
        "Cross-Origin-Resource-Policy": "same-origin",
        "Content-Disposition": disposition,
    }
    return _build_blob_response(blob_bytes, safe_media_type, headers)


@public_router.get(
    "/icon",
    summary="Retrieve shared project icon image bytes",
)
async def get_public_share_icon(
    token: str,
    request: Request,
    v: str | None = None,  # noqa: ARG001
) -> Response:
    """Serve sanitized project icon bytes under public share containment."""
    async with (
        timing_floor(floor_ms=25.0),
        svc.open_public_share_session(_get_session_factory(request), token) as bundle,
    ):
        project = bundle.project
        if project.icon_type != "image" or not project.icon_storage_key:
            svc.public_not_found()
        blob_store = get_blob_store(request)
        try:
            data = blob_store.read(project.icon_storage_key)
        except BlobStorageError:
            svc.public_not_found()
        content_type = _SAFE_MEDIA_TYPES.get(
            project.icon_content_type or "image/png",
            "application/octet-stream",
        )

    if content_type == "image/svg+xml":
        disposition = 'attachment; filename="icon.svg"'
    elif content_type == "application/octet-stream":
        disposition = 'attachment; filename="icon"'
    else:
        disposition = 'inline; filename="icon"'
    headers = {
        **svc.PUBLIC_SHARE_HEADERS,
        "Content-Security-Policy": "default-src 'none'; sandbox",
        "X-Content-Type-Options": "nosniff",
        "Cross-Origin-Resource-Policy": "same-origin",
        "Content-Disposition": disposition,
    }
    return _build_blob_response(data, content_type, headers)


router = APIRouter()
router.include_router(admin_router)
router.include_router(public_router)
