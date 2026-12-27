# Copyright 2026 Kanban Platform Contributors
# Apache-2.0 License. See LICENSE for details.
"""FastAPI Depends() witness guards preserving S3.4 25.0ms anti-enumeration (KB-LEMMA-SEC-03).

NOTE: This module has zero direct `database` imports (it transitively reaches
`database` via `kanban.api.deps`) and MUST NOT be imported or re-exported from
`kanban.security.lemmas.__init__` (preserving import-linter contract:
`mcp -/-> database`).
"""

from __future__ import annotations

import re
import uuid
from typing import TYPE_CHECKING, Annotated, Any, Final, Literal, overload

from fastapi import Depends
from sqlalchemy.ext.asyncio import AsyncSession  # noqa: TC002  # Required at runtime for FastAPI
from starlette.requests import Request  # noqa: TC002  # Required at runtime for FastAPI

from kanban.api.deps import (
    PrincipalContext,
    UnboundRLSSessionError,
    _extract_scope_workspace_header,
    get_principal,
    get_rls_session,
    resolve_active_workspace_id,
    resolve_scoped_workspace_id,
)
from kanban.api.problems import ProblemException, not_found
from kanban.api.request_id import _REQUEST_ID_CTX
from kanban.api.timing import timing_floor
from kanban.auth.mfa.policy import require_admin_aal2
from kanban.security.lemmas.primitives import (
    ORDERED_CAPABILITIES,
    Capability,
    parse_token_scope_mask,
)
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

_NON_NEG_INT_RE: Final[re.Pattern[str]] = re.compile(r"\A[0-9]{1,20}\Z")
_FENCING_HEADER_NAMES: Final[tuple[str, ...]] = (
    "x-kanban-fencing-token",
    "x-kb-fencing-token",
)
_JSON_BODY_METHODS: Final[frozenset[str]] = frozenset({"POST", "PUT", "PATCH", "DELETE"})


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


def _enforce_boundary_workspace(principal: PrincipalContext, workspace_id: uuid.UUID) -> None:
    """Verify principal.credential_boundary permits target workspace_id when present."""
    if (
        principal.credential_boundary is not None
        and not principal.credential_boundary.allows_workspace(workspace_id)
    ):
        raise ProblemException(
            code="CREDENTIAL_SCOPE_VIOLATION",
            status=403,
            title="Credential Scope Violation",
            detail=f"Workspace '{workspace_id}' is outside allowed workspaces.",
        )


def _compute_admin_witness_capability_mask(principal: PrincipalContext) -> int:
    """Compute ambient admin witness mask clamped by token_scopes and credential_boundary."""
    cap_mask = int(Capability.ALL) & int(parse_token_scope_mask(principal.token_scopes))
    if principal.credential_boundary is not None:
        cap_mask &= int(principal.credential_boundary.capability_mask)
    return cap_mask


async def _resolve_admin_witness_workspace_id(
    request: Request | None,
    principal: PrincipalContext,
) -> uuid.UUID:
    """Resolve active workspace_id for ambient admin witnesses without trusting raw headers."""
    app_state = getattr(getattr(request, "app", None), "state", None) if request else None
    session_factory = getattr(app_state, "session_factory", None)
    if request is not None and session_factory is not None:
        resolved = await resolve_scoped_workspace_id(request, principal, session_factory)
        _enforce_boundary_workspace(principal, resolved)
        return resolved

    resolved_ws = principal.workspace_id
    req_state = getattr(request, "state", None) if request is not None else None
    scoped_ws = getattr(req_state, "scoped_workspace_id", None)
    if isinstance(scoped_ws, uuid.UUID):
        resolved_ws = scoped_ws
    if request is not None:
        raw_hdr = _extract_scope_workspace_header(request)
        if raw_hdr is not None:
            try:
                header_ws = uuid.UUID(raw_hdr)
            except ValueError as exc:
                raise ProblemException(
                    code="VALIDATION_FAILED",
                    status=400,
                    title="Invalid Workspace Scope Header",
                    detail="X-KB-Scope-Workspace header must be a valid workspace UUID.",
                ) from exc
            _enforce_boundary_workspace(principal, header_ws)
            if header_ws != principal.workspace_id:
                raise ProblemException(
                    code="INSUFFICIENT_CAPABILITY",
                    status=403,
                    title="Workspace Access Denied",
                    detail=(
                        f"Cannot switch to workspace '{header_ws}' without an active "
                        "database session to verify membership."
                    ),
                )

    _enforce_boundary_workspace(principal, resolved_ws)
    return resolved_ws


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


def _has_json_mutation_content_type(request: Request) -> bool:
    """Return True when request is a mutating HTTP method carrying application/json."""
    headers = getattr(request, "headers", None)
    if headers is None:
        return False
    ctype = str(headers.get("content-type", "")).lower()
    method = str(getattr(request, "method", "GET")).upper()
    return method in _JSON_BODY_METHODS and "application/json" in ctype


async def _read_optional_json_dict(request: Request | None) -> dict[str, Any] | None:
    """Read request JSON body as a dictionary when present and parseable."""
    if request is None:
        return None
    req_state = getattr(request, "state", None)
    if req_state is not None and hasattr(req_state, "_witness_cached_json"):
        cached: object = req_state._witness_cached_json  # noqa: SLF001
        return cached if isinstance(cached, dict) else None
    json_fn = getattr(request, "json", None)
    if not callable(json_fn):
        return None
    try:
        body = await json_fn()
    except Exception:  # noqa: BLE001
        parsed: dict[str, Any] | None = None
    else:
        parsed = body if isinstance(body, dict) else None
    if req_state is not None:
        req_state._witness_cached_json = parsed  # noqa: SLF001
    return parsed


def _collect_query_values(query_params: object, key: str) -> list[object]:
    """Extract all non-empty values for key from Starlette QueryParams or a plain dict."""
    if query_params is None:
        return []
    getlist_fn = getattr(query_params, "getlist", None)
    if callable(getlist_fn):
        return [v for v in getlist_fn(key) if v is not None and v != ""]
    if isinstance(query_params, dict):
        val = query_params.get(key)
        return [val] if val is not None and val != "" else []
    get_fn = getattr(query_params, "get", None)
    if callable(get_fn):
        val = get_fn(key)
        return [val] if val is not None and val != "" else []
    return []


async def _collect_object_id_candidates(
    request: Request,
    *,
    object_param: str,
    body_attr: str | None,
) -> list[object]:
    """Gather all non-empty target object ID inputs across path, query, and JSON body."""
    candidates: list[object] = []
    path_params = getattr(request, "path_params", None)
    if isinstance(path_params, dict):
        path_val = path_params.get(object_param)
        if path_val is not None and path_val != "":
            candidates.append(path_val)

    candidates.extend(_collect_query_values(getattr(request, "query_params", None), object_param))

    if body_attr is not None or _has_json_mutation_content_type(request):
        body = await _read_optional_json_dict(request)
        if body is not None:
            attr_keys = (
                (body_attr, object_param)
                if body_attr is not None and body_attr != object_param
                else ((body_attr or object_param),)
            )
            for key in attr_keys:
                b_val = body.get(key)
                if b_val is not None and b_val != "":
                    candidates.append(b_val)
    return candidates


def _parse_single_object_uuid(raw_val: object) -> uuid.UUID | None:
    """Parse one candidate UUID value, returning None if malformed."""
    if isinstance(raw_val, uuid.UUID):
        return raw_val if type(raw_val) is uuid.UUID else uuid.UUID(bytes=raw_val.bytes)
    if isinstance(raw_val, bool) or not isinstance(raw_val, str) or not raw_val.strip():
        return None
    try:
        return uuid.UUID(raw_val.strip())
    except ValueError:
        return None


async def _extract_target_object_id(
    request: Request,
    *,
    object_param: str,
    body_attr: str | None,
) -> uuid.UUID:
    """Extract target object UUID across path, query, and JSON body, rejecting conflicts."""
    candidates = await _collect_object_id_candidates(
        request,
        object_param=object_param,
        body_attr=body_attr,
    )
    if not candidates:
        not_found()

    parsed = [_parse_single_object_uuid(c) for c in candidates]
    valid_uuids = [u for u in parsed if u is not None]
    had_error = len(valid_uuids) != len(candidates)

    if len(candidates) > 1 and (had_error or len(set(valid_uuids)) > 1):
        raise ProblemException(
            code="VALIDATION_FAILED",
            status=422,
            title="Validation Failed",
            detail="Conflicting target object identifiers supplied across path, query, or body.",
            field=body_attr or object_param,
        )
    if had_error or not valid_uuids:
        not_found()
    return valid_uuids[0]


def _parse_fencing_scalar(raw: object) -> int:
    """Parse a single non-negative integer fencing_token value or raise 422 VALIDATION_FAILED."""
    if isinstance(raw, int) and not isinstance(raw, bool) and raw >= 0:
        return raw
    if isinstance(raw, str):
        cleaned = raw.strip()
        if _NON_NEG_INT_RE.fullmatch(cleaned) is not None:
            return int(cleaned)
    raise ProblemException(
        code="VALIDATION_FAILED",
        status=422,
        title="Validation Failed",
        detail="fencing_token must be a non-negative integer.",
        field="fencing_token",
    )


def _collect_header_fencing_tokens(headers: object) -> list[int]:
    """Extract and parse fencing_token header values from Starlette Headers or a mapping."""
    if headers is None:
        return []
    out: list[int] = []
    getlist_hdr = getattr(headers, "getlist", None)
    if callable(getlist_hdr):
        for hdr_name in _FENCING_HEADER_NAMES:
            out.extend(
                _parse_fencing_scalar(raw_h)
                for raw_h in getlist_hdr(hdr_name)
                if raw_h is not None and str(raw_h).strip() != ""
            )
        return out
    get_hdr = getattr(headers, "get", None)
    if callable(get_hdr):
        for hdr_name in _FENCING_HEADER_NAMES:
            raw_h = get_hdr(hdr_name)
            if raw_h is not None and str(raw_h).strip() != "":
                out.append(_parse_fencing_scalar(raw_h))
    return out


async def _extract_fencing_token(
    request: Request | None,
    *,
    fencing_param: str = "fencing_token",
    inspect_body: bool = False,
) -> int | None:
    """Extract and reconcile optional fencing_token across headers, query, state, and JSON body."""
    if request is None:
        return None
    tokens: list[int] = []

    req_state = getattr(request, "state", None)
    state_tok = getattr(req_state, "fencing_token", None) if req_state is not None else None
    if state_tok is not None:
        tokens.append(_parse_fencing_scalar(state_tok))

    tokens.extend(_collect_header_fencing_tokens(getattr(request, "headers", None)))
    tokens.extend(
        _parse_fencing_scalar(q_val)
        for q_val in _collect_query_values(getattr(request, "query_params", None), fencing_param)
    )

    if inspect_body or _has_json_mutation_content_type(request):
        body = await _read_optional_json_dict(request)
        if body is not None and body.get(fencing_param) is not None:
            tokens.append(_parse_fencing_scalar(body[fencing_param]))

    if not tokens:
        return None
    first = tokens[0]
    if any(t != first for t in tokens[1:]):
        raise ProblemException(
            code="VALIDATION_FAILED",
            status=422,
            title="Validation Failed",
            detail="Conflicting fencing_token values provided across request inputs.",
            field="fencing_token",
        )
    return first


async def require_admin_aal2_witness(
    request: Request,
    principal: Annotated[PrincipalContext, Depends(require_admin_aal2)],
) -> LemmaWitness[AdminAal2Proven]:
    """Mint an ambient LemmaWitness[AdminAal2Proven] after require_admin_aal2 passes.

    Declares Depends(require_admin_aal2) directly so assert_admin_routes_protected(app)
    recognizes every route guarded by this dependency and WebSudo step-up contracts hold.
    """
    async with timing_floor(floor_ms=25.0):
        active_ws_id = await _resolve_admin_witness_workspace_id(request, principal)
        fencing_tok = await _extract_fencing_token(request)
        cap_mask = _compute_admin_witness_capability_mask(principal)
        return _mint_witness(
            lemma_id="LEM_ADMIN_ROUTE_AAL2_TOTALITY",
            principal_id=principal.principal_id,
            agent_principal_id=principal.agent_principal_id,
            workspace_id=active_ws_id,
            object_id=None,
            capability_mask=cap_mask,
            fencing_token=fencing_tok,
            rls_tx_epoch=None,
            request_id=_resolve_witness_request_id(None, request=request),
        )


async def require_admin_aal2_tx_witness(
    request: Request,
    principal: Annotated[PrincipalContext, Depends(require_admin_aal2)],
    session: Annotated[AsyncSession, Depends(get_rls_session)],
) -> LemmaWitness[AdminAal2Proven]:
    """Mint an rls_tx_epoch-bound LemmaWitness[AdminAal2Proven] after require_admin_aal2 passes."""
    async with timing_floor(floor_ms=25.0):
        tx_epoch = session.info.get("rls_tx_epoch")
        if isinstance(tx_epoch, bool) or tx_epoch is None:
            msg = "Active RLS transaction is missing rls_tx_epoch binding."
            raise UnboundRLSSessionError(msg)
        active_ws_id = resolve_active_workspace_id(session, principal)
        _enforce_boundary_workspace(principal, active_ws_id)
        fencing_tok = await _extract_fencing_token(request)
        cap_mask = _compute_admin_witness_capability_mask(principal)
        return _mint_witness(
            lemma_id="LEM_ADMIN_ROUTE_AAL2_TOTALITY",
            principal_id=principal.principal_id,
            agent_principal_id=principal.agent_principal_id,
            workspace_id=active_ws_id,
            object_id=None,
            capability_mask=cap_mask,
            fencing_token=fencing_tok,
            rls_tx_epoch=tx_epoch,
            request_id=_resolve_witness_request_id(session, request=request),
        )


@overload
def require_capability_witness(
    required: Literal[Capability.VIEW],
    *,
    object_param: str = "object_id",
    body_attr: str | None = None,
    fencing_param: str = "fencing_token",
) -> Callable[..., Coroutine[Any, Any, LemmaWitness[ViewProven]]]: ...


@overload
def require_capability_witness(
    required: Literal[Capability.COMMENT],
    *,
    object_param: str = "object_id",
    body_attr: str | None = None,
    fencing_param: str = "fencing_token",
) -> Callable[..., Coroutine[Any, Any, LemmaWitness[CommentProven]]]: ...


@overload
def require_capability_witness(
    required: Literal[Capability.EDIT],
    *,
    object_param: str = "object_id",
    body_attr: str | None = None,
    fencing_param: str = "fencing_token",
) -> Callable[..., Coroutine[Any, Any, LemmaWitness[EditProven]]]: ...


@overload
def require_capability_witness(
    required: Literal[Capability.TRANSITION],
    *,
    object_param: str = "object_id",
    body_attr: str | None = None,
    fencing_param: str = "fencing_token",
) -> Callable[..., Coroutine[Any, Any, LemmaWitness[TransitionProven]]]: ...


@overload
def require_capability_witness(
    required: Literal[Capability.LINK],
    *,
    object_param: str = "object_id",
    body_attr: str | None = None,
    fencing_param: str = "fencing_token",
) -> Callable[..., Coroutine[Any, Any, LemmaWitness[LinkProven]]]: ...


@overload
def require_capability_witness(
    required: Literal[Capability.SHARE],
    *,
    object_param: str = "object_id",
    body_attr: str | None = None,
    fencing_param: str = "fencing_token",
) -> Callable[..., Coroutine[Any, Any, LemmaWitness[ShareProven]]]: ...


@overload
def require_capability_witness(
    required: Literal[Capability.ADMIN],
    *,
    object_param: str = "object_id",
    body_attr: str | None = None,
    fencing_param: str = "fencing_token",
) -> Callable[..., Coroutine[Any, Any, LemmaWitness[AdminProven]]]: ...


@overload
def require_capability_witness(
    required: Literal[Capability.DELETE],
    *,
    object_param: str = "object_id",
    body_attr: str | None = None,
    fencing_param: str = "fencing_token",
) -> Callable[..., Coroutine[Any, Any, LemmaWitness[DeleteProven]]]: ...


@overload
def require_capability_witness(
    required: Capability,
    *,
    object_param: str = "object_id",
    body_attr: str | None = None,
    fencing_param: str = "fencing_token",
) -> Callable[..., Coroutine[Any, Any, LemmaWitness[ProofTag]]]: ...


def require_capability_witness(
    required: Capability,
    *,
    object_param: str = "object_id",
    body_attr: str | None = None,
    fencing_param: str = "fencing_token",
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
            fencing_tok = await _extract_fencing_token(
                request,
                fencing_param=fencing_param,
                inspect_body=body_attr is not None,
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
                fencing_token=fencing_tok,
                rls_tx_epoch=tx_epoch,
                request_id=_resolve_witness_request_id(session, request=request),
            )

    return _dependency
