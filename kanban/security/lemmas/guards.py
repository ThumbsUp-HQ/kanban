# Copyright 2026 Kanban Platform Contributors
# Apache-2.0 License. See LICENSE for details.
"""FastAPI Depends() witness guards preserving S3.4 25.0ms anti-enumeration (KB-LEMMA-SEC-03).

NOTE: This module has zero direct `database` imports (it transitively reaches
`database` via `kanban.api.deps`) and MUST NOT be imported or re-exported from
`kanban.security.lemmas.__init__` (preserving import-linter contract:
`mcp -/-> database`).
"""

from __future__ import annotations

import uuid
from typing import TYPE_CHECKING, Annotated, Any, Literal, overload

from fastapi import Depends
from sqlalchemy.ext.asyncio import AsyncSession  # noqa: TC002  # Required at runtime for FastAPI
from starlette.requests import Request  # noqa: TC002  # Required at runtime for FastAPI

from kanban.api.deps import (
    PrincipalContext,
    UnboundRLSSessionError,
    get_principal,
    get_rls_session,
    resolve_active_workspace_id,
    resolve_scoped_workspace_id,
)
from kanban.api.problems import ProblemException, not_found
from kanban.api.request_id import _REQUEST_ID_CTX
from kanban.api.timing import timing_floor
from kanban.auth.mfa.policy import require_admin_aal2
from kanban.security.lemmas.primitives import ORDERED_CAPABILITIES, Capability
from kanban.security.lemmas.witness import (
    AdminAal2Proven,
    AdminProven,
    CommentProven,
    DeleteProven,
    EditProven,
    LemmaWitness,
    LinkProven,
    ProofTag,
    ShareProven,
    SupportsSessionInfo,
    TransitionProven,
    ViewProven,
    _mint_witness,
    combine_witnesses,
)
from kanban.security.permissions import evaluate_capabilities

if TYPE_CHECKING:
    from collections.abc import Callable, Coroutine

__all__ = [
    "combine_witnesses",
    "require_admin_aal2_tx_witness",
    "require_admin_aal2_witness",
    "require_capability_witness",
]


def _resolve_witness_request_id(
    session: SupportsSessionInfo | None = None,
    *,
    request: Request | None = None,
) -> str:
    """Resolve active request_id coherently across Request and session without drift."""
    ctx_req_id = _REQUEST_ID_CTX.get()
    req_state = getattr(request, "state", None) if request is not None else None
    if ctx_req_id:
        if req_state is not None:
            req_state.witness_request_id = ctx_req_id
        return ctx_req_id
    state_req_id = getattr(req_state, "witness_request_id", None) if req_state is not None else None
    if isinstance(state_req_id, str) and state_req_id:
        return state_req_id
    if session is not None and isinstance(session.info, dict):
        req_id = str(session.info.setdefault("witness_request_id", uuid.uuid4().hex))
    else:
        req_id = uuid.uuid4().hex
    if req_state is not None:
        req_state.witness_request_id = req_id
    return req_id


async def _resolve_admin_witness_workspace_id(
    request: Request,
    principal: PrincipalContext,
) -> uuid.UUID:
    """Resolve active workspace_id for ambient admin witnesses, honoring X-KB-Scope-Workspace."""
    app_state = getattr(getattr(request, "app", None), "state", None)
    session_factory = getattr(app_state, "session_factory", None)
    if session_factory is not None:
        return await resolve_scoped_workspace_id(request, principal, session_factory)
    req_state = getattr(request, "state", None)
    scoped_ws = getattr(req_state, "scoped_workspace_id", None)
    if isinstance(scoped_ws, uuid.UUID):
        return scoped_ws
    return principal.workspace_id


def _format_missing_capability_detail(missing_mask: Capability) -> str:
    """Format canonical S3.4 403 detail matching kanban.security.permissions."""
    missing_caps = [name for cap, name in ORDERED_CAPABILITIES if cap in missing_mask]
    cap_names = ", ".join(missing_caps) if missing_caps else str(int(missing_mask))
    if missing_mask & (Capability.ADMIN | Capability.DELETE | Capability.SHARE):
        role_hint = "requires Project Admin, Workspace Admin, or Server Admin role"
    elif missing_mask & (
        Capability.EDIT | Capability.COMMENT | Capability.TRANSITION | Capability.LINK
    ):
        role_hint = "requires Project Member, Project Admin, Workspace Admin, or Server Admin role"
    else:
        role_hint = (
            "requires Project Viewer, Project Member, Project Admin, "
            "Workspace Admin, or Server Admin role"
        )
    return f"Missing required capability: {cap_names} ({role_hint})."


async def _extract_target_object_id(
    request: Request,
    *,
    object_param: str,
    body_attr: str | None,
) -> uuid.UUID:
    """Extract and parse target object UUID from path, query, or JSON body (404 on miss)."""
    raw_val: object = request.path_params.get(object_param)
    if raw_val is None or raw_val == "":
        raw_val = request.query_params.get(object_param)
    if (raw_val is None or raw_val == "") and body_attr is not None:
        try:
            body = await request.json()
        except Exception:  # noqa: BLE001
            raw_val = None
        else:
            if isinstance(body, dict):
                raw_val = body.get(body_attr)
    if raw_val is None or not str(raw_val).strip():
        not_found()
    try:
        return uuid.UUID(str(raw_val).strip())
    except ValueError:
        not_found()


async def require_admin_aal2_witness(
    request: Request,
    principal: Annotated[PrincipalContext, Depends(require_admin_aal2)],
) -> LemmaWitness[AdminAal2Proven]:
    """Mint an ambient LemmaWitness[AdminAal2Proven] after require_admin_aal2 passes.

    Declares Depends(require_admin_aal2) directly so assert_admin_routes_protected(app)
    recognizes every route guarded by this dependency and WebSudo step-up contracts hold.
    """
    active_ws_id = await _resolve_admin_witness_workspace_id(request, principal)
    cap_mask = int(Capability.ALL)
    if principal.credential_boundary is not None:
        cap_mask &= int(principal.credential_boundary.capability_mask)
    return _mint_witness(
        lemma_id="LEM_ADMIN_ROUTE_AAL2_TOTALITY",
        principal_id=principal.principal_id,
        agent_principal_id=principal.agent_principal_id,
        workspace_id=active_ws_id,
        object_id=None,
        capability_mask=cap_mask,
        rls_tx_epoch=None,
        request_id=_resolve_witness_request_id(None, request=request),
    )


async def require_admin_aal2_tx_witness(
    request: Request,
    principal: Annotated[PrincipalContext, Depends(require_admin_aal2)],
    session: Annotated[AsyncSession, Depends(get_rls_session)],
) -> LemmaWitness[AdminAal2Proven]:
    """Mint an rls_tx_epoch-bound LemmaWitness[AdminAal2Proven] after require_admin_aal2 passes."""
    tx_epoch = session.info.get("rls_tx_epoch")
    if isinstance(tx_epoch, bool) or tx_epoch is None:
        msg = "Active RLS transaction is missing rls_tx_epoch binding."
        raise UnboundRLSSessionError(msg)
    cap_mask = int(Capability.ALL)
    if principal.credential_boundary is not None:
        cap_mask &= int(principal.credential_boundary.capability_mask)
    active_ws_id = resolve_active_workspace_id(session, principal)
    return _mint_witness(
        lemma_id="LEM_ADMIN_ROUTE_AAL2_TOTALITY",
        principal_id=principal.principal_id,
        agent_principal_id=principal.agent_principal_id,
        workspace_id=active_ws_id,
        object_id=None,
        capability_mask=cap_mask,
        rls_tx_epoch=tx_epoch,
        request_id=_resolve_witness_request_id(session, request=request),
    )


@overload
def require_capability_witness(
    required: Literal[Capability.VIEW],
    *,
    object_param: str = "object_id",
    body_attr: str | None = None,
) -> Callable[..., Coroutine[Any, Any, LemmaWitness[ViewProven]]]: ...


@overload
def require_capability_witness(
    required: Literal[Capability.COMMENT],
    *,
    object_param: str = "object_id",
    body_attr: str | None = None,
) -> Callable[..., Coroutine[Any, Any, LemmaWitness[CommentProven]]]: ...


@overload
def require_capability_witness(
    required: Literal[Capability.EDIT],
    *,
    object_param: str = "object_id",
    body_attr: str | None = None,
) -> Callable[..., Coroutine[Any, Any, LemmaWitness[EditProven]]]: ...


@overload
def require_capability_witness(
    required: Literal[Capability.TRANSITION],
    *,
    object_param: str = "object_id",
    body_attr: str | None = None,
) -> Callable[..., Coroutine[Any, Any, LemmaWitness[TransitionProven]]]: ...


@overload
def require_capability_witness(
    required: Literal[Capability.LINK],
    *,
    object_param: str = "object_id",
    body_attr: str | None = None,
) -> Callable[..., Coroutine[Any, Any, LemmaWitness[LinkProven]]]: ...


@overload
def require_capability_witness(
    required: Literal[Capability.SHARE],
    *,
    object_param: str = "object_id",
    body_attr: str | None = None,
) -> Callable[..., Coroutine[Any, Any, LemmaWitness[ShareProven]]]: ...


@overload
def require_capability_witness(
    required: Literal[Capability.ADMIN],
    *,
    object_param: str = "object_id",
    body_attr: str | None = None,
) -> Callable[..., Coroutine[Any, Any, LemmaWitness[AdminProven]]]: ...


@overload
def require_capability_witness(
    required: Literal[Capability.DELETE],
    *,
    object_param: str = "object_id",
    body_attr: str | None = None,
) -> Callable[..., Coroutine[Any, Any, LemmaWitness[DeleteProven]]]: ...


@overload
def require_capability_witness(
    required: Capability,
    *,
    object_param: str = "object_id",
    body_attr: str | None = None,
) -> Callable[..., Coroutine[Any, Any, LemmaWitness[ProofTag]]]: ...


def require_capability_witness(
    required: Capability,
    *,
    object_param: str = "object_id",
    body_attr: str | None = None,
) -> Callable[..., Coroutine[Any, Any, LemmaWitness[Any]]]:
    """Return a FastAPI Depends() callable enforcing S3.4 25.0ms 404/403 and minting a witness."""

    async def _dependency(
        request: Request,
        principal: Annotated[PrincipalContext, Depends(get_principal)],
        session: Annotated[AsyncSession, Depends(get_rls_session)],
    ) -> LemmaWitness[Any]:
        async with timing_floor(floor_ms=25.0):
            target_id = await _extract_target_object_id(
                request,
                object_param=object_param,
                body_attr=body_attr,
            )
            caps = await evaluate_capabilities(session, principal, target_id)
            if Capability.VIEW not in caps:
                not_found()
            if (caps & required) != required:
                missing_mask = Capability(required & ~caps)
                raise ProblemException(
                    code="INSUFFICIENT_CAPABILITY",
                    status=403,
                    title="Insufficient Capability",
                    detail=_format_missing_capability_detail(missing_mask),
                )
            tx_epoch = session.info.get("rls_tx_epoch")
            if isinstance(tx_epoch, bool) or tx_epoch is None:
                msg = "Active RLS transaction is missing rls_tx_epoch binding."
                raise UnboundRLSSessionError(msg)
            active_ws_id = resolve_active_workspace_id(session, principal)
            return _mint_witness(
                lemma_id="LEM_OBO_AND_BOUNDARY_MONOTONIC_CLAMP",
                principal_id=principal.principal_id,
                agent_principal_id=principal.agent_principal_id,
                workspace_id=active_ws_id,
                object_id=target_id,
                capability_mask=int(caps),
                rls_tx_epoch=tx_epoch,
                request_id=_resolve_witness_request_id(session, request=request),
            )

    return _dependency
