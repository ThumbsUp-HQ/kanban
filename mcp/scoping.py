# Copyright 2026 Kanban Platform Contributors
# Apache-2.0 License. See LICENSE for details.
"""Dynamic MCP Connection Scoping: Global, Workspace, and Project (KB-P4-15, S11.1)."""

from __future__ import annotations

import contextlib
import hashlib
import re
from dataclasses import dataclass
from enum import StrEnum
from typing import TYPE_CHECKING, Any, Final, NoReturn

from kanban.security.lemmas.primitives import (
    MUTATING_SCOPED_TOOLS as _MUTATING_SCOPED_TOOLS,
)
from kanban.security.lemmas.primitives import (
    TOOL_REQUIRED_CAPABILITIES,
    Capability,
    CredentialBoundary,
    get_required_tool_capability,
)
from kanban.security.lemmas.primitives import (
    as_uuid_or_none as _as_uuid,
)
from mcp.errors import KbMcpError, McpErrorCode
from mcp.query_dsl import parse_search_query_dsl

if TYPE_CHECKING:
    from collections.abc import Mapping

    from mcp.auth import McpAuthContext

__all__ = [
    "TOOL_REQUIRED_CAPABILITIES",
    "Capability",
    "ConnectionScope",
    "CredentialBoundary",
    "ScopeMode",
    "compute_session_fingerprint",
    "enforce_connection_scope_on_tool_call",
    "enforce_credential_boundary_on_tool_call",
    "get_required_tool_capability",
    "intersect_key_and_connection_scope",
    "parse_connection_scope",
]

_WORKSPACE_SLUG_RE: Final[re.Pattern[str]] = re.compile(r"\A[a-zA-Z0-9_-]{1,63}\Z")
_PROJECT_KEY_RE: Final[re.Pattern[str]] = re.compile(r"\A[A-Z][A-Z0-9]{0,9}\Z")
_PATH_WORKSPACE_RE: Final[re.Pattern[str]] = re.compile(
    r"/w/(?P<workspace>[^/]*)(?:/p/(?P<project>[^/]*))?(?:/|$)"
)
_ISSUE_KEY_REGEX: Final[re.Pattern[str]] = re.compile(r"^([A-Z][A-Z0-9]{0,9})-([0-9]+)$")
_READ_SCOPED_TOOLS: Final[frozenset[str]] = frozenset({"read_ticket", "read_doc"})
_SURROGATE_MIN: Final[int] = 0xD800
_SURROGATE_MAX: Final[int] = 0xDFFF
_ASCII_CTRL_MAX: Final[int] = 0x20
_ASCII_DEL: Final[int] = 0x7F
_C1_CTRL_MIN: Final[int] = 0x80
_C1_CTRL_MAX: Final[int] = 0x9F


def _has_header_control_or_surrogate(value: str) -> bool:
    """Return True if header value contains ASCII/C1 controls, DEL, or UTF-16 surrogates."""
    for ch in value:
        cp = ord(ch)
        if (
            cp < _ASCII_CTRL_MAX
            or cp == _ASCII_DEL
            or _C1_CTRL_MIN <= cp <= _C1_CTRL_MAX
            or _SURROGATE_MIN <= cp <= _SURROGATE_MAX
        ):
            return True
    return False


class ScopeMode(StrEnum):
    """Connection scoping mode."""

    GLOBAL = "GLOBAL"
    WORKSPACE = "WORKSPACE"
    PROJECT = "PROJECT"


@dataclass(frozen=True, slots=True)
class ConnectionScope:
    """Resolved MCP connection scope governing authorization and tool defaults."""

    mode: ScopeMode
    workspace_slug: str | None = None
    project_key: str | None = None
    workspace_id: str | None = None
    project_id: str | None = None

    @property
    def is_global(self) -> bool:
        """Return True if connection operates in global mode."""
        return self.mode == ScopeMode.GLOBAL

    @property
    def is_workspace(self) -> bool:
        """Return True if connection operates in workspace mode."""
        return self.mode == ScopeMode.WORKSPACE

    @property
    def is_project(self) -> bool:
        """Return True if connection operates in project mode."""
        return self.mode == ScopeMode.PROJECT


def _validate_scope_header_value(raw_val: str, *, header_label: str, upper: bool) -> str:
    """Validate X-Workspace-Slug or X-Project-Key header against controls and charset."""
    if _has_header_control_or_surrogate(raw_val):
        msg = f"Invalid {header_label} header: contains forbidden control characters"
        raise KbMcpError(McpErrorCode.VALIDATION_FAILED, msg)
    cleaned = raw_val.strip().upper() if upper else raw_val.strip()
    pat = _PROJECT_KEY_RE if upper else _WORKSPACE_SLUG_RE
    pat_desc = "^[A-Z][A-Z0-9]{0,9}$" if upper else "^[a-zA-Z0-9_-]{1,63}$"
    if not cleaned or not pat.fullmatch(cleaned):
        msg = f"Invalid {header_label} header: must match {pat_desc}"
        raise KbMcpError(McpErrorCode.VALIDATION_FAILED, msg)
    return cleaned


def _parse_scope_headers(
    headers: Mapping[str, str] | None,
) -> tuple[str | None, str | None]:
    """Extract and validate X-Workspace-Slug and X-Project-Key from HTTP headers."""
    header_ws: str | None = None
    header_proj: str | None = None
    if not headers:
        return None, None
    for k, v in headers.items():
        if not v:
            continue
        k_lower = k.lower()
        if k_lower == "x-workspace-slug":
            header_ws = _validate_scope_header_value(
                v, header_label="X-Workspace-Slug", upper=False
            )
        elif k_lower == "x-project-key":
            header_proj = _validate_scope_header_value(v, header_label="X-Project-Key", upper=True)
    return header_ws, header_proj


def parse_connection_scope(
    path: str,
    headers: Mapping[str, str] | None = None,
) -> ConnectionScope:
    """Parse URL path and HTTP request headers into a candidate ConnectionScope.

    Raises:
        KbMcpError: CONFLICTING_SCOPE_HEADERS (400) if path and header disagree.
        KbMcpError: VALIDATION_FAILED (400) if project key is supplied without workspace.

    """
    path_ws: str | None = None
    path_proj: str | None = None

    match = _PATH_WORKSPACE_RE.search(path)
    if match:
        path_ws = match.group("workspace")
        if not _WORKSPACE_SLUG_RE.fullmatch(path_ws):
            msg = "Invalid workspace slug in URL path: must match ^[a-zA-Z0-9_-]{1,63}$"
            raise KbMcpError(McpErrorCode.VALIDATION_FAILED, msg)
        path_proj = match.group("project")
        if path_proj is not None and not _PROJECT_KEY_RE.fullmatch(path_proj):
            msg = "Invalid project key in URL path: must match ^[A-Z][A-Z0-9]{0,9}$"
            raise KbMcpError(McpErrorCode.VALIDATION_FAILED, msg)

    header_ws, header_proj = _parse_scope_headers(headers)

    if path_ws and header_ws and path_ws != header_ws:
        msg = f"Conflicting workspace in URL path '{path_ws}' and header '{header_ws}'"
        raise KbMcpError(McpErrorCode.CONFLICTING_SCOPE_HEADERS, msg)

    if path_proj and header_proj and path_proj != header_proj:
        msg = f"Conflicting project in URL path '{path_proj}' and header '{header_proj}'"
        raise KbMcpError(McpErrorCode.CONFLICTING_SCOPE_HEADERS, msg)

    effective_ws = path_ws or header_ws
    effective_proj = path_proj or header_proj

    if effective_proj and not effective_ws:
        msg = "X-Project-Key requires X-Workspace-Slug or /w/{slug}"
        raise KbMcpError(McpErrorCode.VALIDATION_FAILED, msg)

    if effective_proj and effective_ws:
        return ConnectionScope(
            mode=ScopeMode.PROJECT,
            workspace_slug=effective_ws,
            project_key=effective_proj,
        )

    if effective_ws:
        return ConnectionScope(
            mode=ScopeMode.WORKSPACE,
            workspace_slug=effective_ws,
        )

    return ConnectionScope(mode=ScopeMode.GLOBAL)


def _validate_boundary_workspace(
    boundary: CredentialBoundary | None,
    scope: ConnectionScope,
    auth_ctx: McpAuthContext,
    *,
    ws_match: bool,
) -> None:
    if boundary is None or not boundary.workspace_allowlist:
        return

    allowed_extra = [str(w) for w in boundary.workspace_allowlist]
    explicit_id = _as_uuid(scope.workspace_id)
    explicit_slug_uuid = _as_uuid(scope.workspace_slug)

    if scope.workspace_id is not None and explicit_id is None:
        msg = (
            f"Requested workspace '{scope.workspace_id}' is outside "
            "the scope boundary of this credential."
        )
        raise KbMcpError(
            McpErrorCode.KEY_SCOPE_VIOLATION,
            msg,
            extra={"allowed_workspaces": allowed_extra},
            hint="Use an API key with global or appropriate workspace permissions.",
        )

    if explicit_id is not None and not boundary.allows_workspace(explicit_id):
        msg = (
            f"Requested workspace '{scope.workspace_slug or explicit_id}' is outside "
            "the scope boundary of this credential."
        )
        raise KbMcpError(
            McpErrorCode.KEY_SCOPE_VIOLATION,
            msg,
            extra={"allowed_workspaces": allowed_extra},
            hint="Use an API key with global or appropriate workspace permissions.",
        )

    if explicit_slug_uuid is not None and not boundary.allows_workspace(explicit_slug_uuid):
        msg = (
            f"Requested workspace '{scope.workspace_slug}' is outside "
            "the scope boundary of this credential."
        )
        raise KbMcpError(
            McpErrorCode.KEY_SCOPE_VIOLATION,
            msg,
            extra={"allowed_workspaces": allowed_extra},
            hint="Use an API key with global or appropriate workspace permissions.",
        )

    if (
        explicit_id is not None
        and explicit_slug_uuid is not None
        and explicit_id != explicit_slug_uuid
    ):
        msg = (
            f"Conflicting workspace_slug '{scope.workspace_slug}' and "
            f"workspace_id '{scope.workspace_id}'."
        )
        raise KbMcpError(
            McpErrorCode.KEY_SCOPE_VIOLATION,
            msg,
            extra={"allowed_workspaces": allowed_extra},
            hint="Ensure workspace_slug and workspace_id refer to the same allowed workspace.",
        )

    ctx_ws_uuid = _as_uuid(auth_ctx.workspace_id)
    ctx_has_ws = bool(auth_ctx.workspace_slug or auth_ctx.workspace_id)
    if scope.workspace_slug is not None and explicit_slug_uuid is None:
        slug_verified = (
            ctx_has_ws
            and ws_match
            and ctx_ws_uuid is not None
            and (explicit_id is None or explicit_id == ctx_ws_uuid)
        )
        if not slug_verified:
            msg = (
                f"Requested workspace '{scope.workspace_slug}' is outside "
                "the scope boundary of this credential."
            )
            raise KbMcpError(
                McpErrorCode.KEY_SCOPE_VIOLATION,
                msg,
                extra={"allowed_workspaces": allowed_extra},
                hint="Use an API key with global or appropriate workspace permissions.",
            )

    ws_uuid = explicit_id or explicit_slug_uuid or (ctx_ws_uuid if ws_match else None)
    if ws_uuid is None or not boundary.allows_workspace(ws_uuid):
        msg = (
            f"Requested workspace '{scope.workspace_slug or scope.workspace_id}' is outside "
            "the scope boundary of this credential."
        )
        raise KbMcpError(
            McpErrorCode.KEY_SCOPE_VIOLATION,
            msg,
            extra={"allowed_workspaces": allowed_extra},
            hint="Use an API key with global or appropriate workspace permissions.",
        )


def _validate_boundary_project(
    boundary: CredentialBoundary | None,
    scope: ConnectionScope,
    auth_ctx: McpAuthContext,
) -> None:
    del auth_ctx
    if boundary is None:
        return
    has_proj_boundary = bool(
        boundary.project_allowlist
        or boundary.project_key_allowlist
        or boundary.scope_tier == "project"
    )
    if not has_proj_boundary:
        return

    allowed_extra = [str(p) for p in boundary.project_allowlist] + sorted(
        boundary.project_key_allowlist
    )
    if scope.is_workspace or (not scope.project_key and not scope.project_id):
        msg = "Token is pinned to specific project(s) and cannot connect in workspace-wide mode."
        raise KbMcpError(
            McpErrorCode.KEY_SCOPE_VIOLATION,
            msg,
            extra={"allowed_projects": allowed_extra},
            hint="Connect using /mcp/<surface>/w/<workspace>/p/<project> for an allowed project.",
        )

    explicit_proj_id = _as_uuid(scope.project_id)
    explicit_key_uuid = _as_uuid(scope.project_key)
    if (
        explicit_proj_id is not None
        and explicit_key_uuid is not None
        and explicit_proj_id != explicit_key_uuid
    ):
        msg = f"Conflicting project_key '{scope.project_key}' and project_id '{scope.project_id}'."
        raise KbMcpError(
            McpErrorCode.KEY_SCOPE_VIOLATION,
            msg,
            extra={"allowed_projects": allowed_extra},
            hint="Use an API key with permissions for this project.",
        )

    proj_uuid = explicit_proj_id or explicit_key_uuid
    if proj_uuid is not None:
        if boundary.project_allowlist and not boundary.allows_project(proj_uuid):
            msg = (
                f"Requested project '{scope.project_key or proj_uuid}' is outside "
                "the scope boundary of this credential."
            )
            raise KbMcpError(
                McpErrorCode.KEY_SCOPE_VIOLATION,
                msg,
                extra={"allowed_projects": allowed_extra},
                hint="Use an API key with permissions for this project.",
            )
        if (
            scope.project_key
            and explicit_key_uuid is None
            and boundary.project_key_allowlist
            and not boundary.allows_project_key(scope.project_key)
        ):
            msg = (
                f"Requested project '{scope.project_key}' is outside "
                "the scope boundary of this credential."
            )
            raise KbMcpError(
                McpErrorCode.KEY_SCOPE_VIOLATION,
                msg,
                extra={"allowed_projects": allowed_extra},
                hint="Use an API key with permissions for this project.",
            )
        if not boundary.project_allowlist and not (
            scope.project_key and boundary.allows_project_key(scope.project_key)
        ):
            msg = (
                f"Requested project '{scope.project_key or proj_uuid}' is outside "
                "the scope boundary of this credential."
            )
            raise KbMcpError(
                McpErrorCode.KEY_SCOPE_VIOLATION,
                msg,
                extra={"allowed_projects": allowed_extra},
                hint="Use an API key with permissions for this project.",
            )
        return

    if not scope.project_key or not boundary.allows_project_key(scope.project_key):
        msg = (
            f"Requested project '{scope.project_key}' is outside "
            "the scope boundary of this credential."
        )
        raise KbMcpError(
            McpErrorCode.KEY_SCOPE_VIOLATION,
            msg,
            extra={"allowed_projects": allowed_extra},
            hint="Use an API key with permissions for this project.",
        )


def _intersect_global_connection_scope(
    auth_ctx: McpAuthContext,
    scope: ConnectionScope,
) -> ConnectionScope:
    """Resolve global /mcp/{surface} connection scope without widening project-pinned keys."""
    token_ws = getattr(auth_ctx, "workspace_slug", None) or auth_ctx.workspace_id
    scope_tier = getattr(auth_ctx, "scope_tier", None)
    allowed_projects = getattr(auth_ctx, "allowed_projects", None)
    allowed_proj_keys = getattr(auth_ctx, "allowed_project_keys", None) or []

    if scope_tier in ("global", "server"):
        return scope
    if not token_ws and not allowed_projects and not allowed_proj_keys and scope_tier != "project":
        return scope

    if (allowed_projects and len(allowed_projects) > 1) or len(allowed_proj_keys) > 1:
        allowed_list = list(allowed_projects or allowed_proj_keys)
        msg = (
            "Multi-project API key cannot connect to global /mcp/{surface}; "
            "connect to a specific allowed project via /w/{workspace}/p/{project}."
        )
        raise KbMcpError(
            McpErrorCode.KEY_SCOPE_VIOLATION,
            msg,
            extra={"allowed_projects": allowed_list},
            hint="Connect using /mcp/<surface>/w/<workspace>/p/<project> for an allowed project.",
        )

    if (allowed_projects and len(allowed_projects) == 1) or len(allowed_proj_keys) == 1:
        single_id = str(allowed_projects[0]) if allowed_projects else None
        single_key = str(allowed_proj_keys[0]).upper() if allowed_proj_keys else str(single_id)
        return ConnectionScope(
            mode=ScopeMode.PROJECT,
            workspace_slug=str(token_ws) if token_ws else None,
            workspace_id=auth_ctx.workspace_id,
            project_key=single_key,
            project_id=single_id,
        )

    if scope_tier == "project" and auth_ctx.project_id:
        return ConnectionScope(
            mode=ScopeMode.PROJECT,
            workspace_slug=str(token_ws) if token_ws else None,
            workspace_id=auth_ctx.workspace_id,
            project_key=str(auth_ctx.project_id),
            project_id=str(auth_ctx.project_id),
        )

    return ConnectionScope(
        mode=ScopeMode.WORKSPACE,
        workspace_slug=str(token_ws),
        workspace_id=auth_ctx.workspace_id,
    )


def intersect_key_and_connection_scope(
    auth_ctx: McpAuthContext,
    scope: ConnectionScope,
) -> ConnectionScope:
    """Validate monotonic narrowing: connection scope may only narrow token scope, never widen."""
    # 1. Global connection mode
    if scope.is_global:
        return _intersect_global_connection_scope(auth_ctx, scope)

    auth_tier = getattr(auth_ctx, "scope_tier", None)
    allowed_projects = getattr(auth_ctx, "allowed_projects", None)
    allowed_proj_keys = getattr(auth_ctx, "allowed_project_keys", None) or []

    # 2. Workspace connection mode
    if scope.is_workspace:
        ws_match = (
            bool(auth_ctx.workspace_slug) and auth_ctx.workspace_slug == scope.workspace_slug
        ) or (bool(auth_ctx.workspace_id) and str(auth_ctx.workspace_id) == scope.workspace_slug)
        if (
            scope.workspace_id is not None
            and auth_ctx.workspace_id is not None
            and str(scope.workspace_id) != str(auth_ctx.workspace_id)
        ):
            ws_match = False
        boundary = getattr(auth_ctx, "credential_boundary", None)
        _validate_boundary_workspace(boundary, scope, auth_ctx, ws_match=ws_match)
        _validate_boundary_project(boundary, scope, auth_ctx)

        has_boundary = bool(auth_ctx.workspace_slug or auth_ctx.workspace_id)
        if auth_tier not in ("global", "server") and has_boundary and not ws_match:
            msg = (
                f"Requested workspace '{scope.workspace_slug}' is outside "
                f"the scope boundary of this API key."
            )
            allowed_ws = (
                [str(auth_ctx.workspace_slug)]
                if auth_ctx.workspace_slug
                else ([str(auth_ctx.workspace_id)] if auth_ctx.workspace_id else [])
            )
            raise KbMcpError(
                McpErrorCode.KEY_SCOPE_VIOLATION,
                msg,
                extra={"allowed_workspaces": allowed_ws},
                hint="Use an API key with global or appropriate workspace permissions.",
            )
        is_proj_token = bool(
            allowed_projects or allowed_proj_keys or auth_tier == "project" or auth_ctx.project_id
        )
        if is_proj_token:
            msg = (
                "Token is pinned to specific project(s) and cannot connect in workspace-wide mode."
            )
            raise KbMcpError(
                McpErrorCode.KEY_SCOPE_VIOLATION,
                msg,
                extra={
                    "allowed_projects": list(
                        allowed_projects
                        or allowed_proj_keys
                        or ([str(auth_ctx.project_id)] if auth_ctx.project_id else [])
                    )
                },
            )
        return ConnectionScope(
            mode=ScopeMode.WORKSPACE,
            workspace_slug=scope.workspace_slug,
            workspace_id=auth_ctx.workspace_id if ws_match else scope.workspace_id,
        )

    # 3. Project connection mode
    if scope.is_project:
        ws_match = (
            bool(auth_ctx.workspace_slug) and auth_ctx.workspace_slug == scope.workspace_slug
        ) or (bool(auth_ctx.workspace_id) and str(auth_ctx.workspace_id) == scope.workspace_slug)
        if (
            scope.workspace_id is not None
            and auth_ctx.workspace_id is not None
            and str(scope.workspace_id) != str(auth_ctx.workspace_id)
        ):
            ws_match = False
        boundary = getattr(auth_ctx, "credential_boundary", None)
        _validate_boundary_workspace(boundary, scope, auth_ctx, ws_match=ws_match)
        _validate_boundary_project(boundary, scope, auth_ctx)

        has_boundary = bool(auth_ctx.workspace_slug or auth_ctx.workspace_id)
        if auth_tier not in ("global", "server") and has_boundary and not ws_match:
            msg = (
                f"Requested workspace '{scope.workspace_slug}' is outside "
                f"the scope boundary of this API key."
            )
            allowed_ws = (
                [str(auth_ctx.workspace_slug)]
                if auth_ctx.workspace_slug
                else ([str(auth_ctx.workspace_id)] if auth_ctx.workspace_id else [])
            )
            raise KbMcpError(
                McpErrorCode.KEY_SCOPE_VIOLATION,
                msg,
                extra={"allowed_workspaces": allowed_ws},
                hint="Use an API key with global or appropriate workspace permissions.",
            )

        proj_str = str(auth_ctx.project_id) if auth_ctx.project_id is not None else None
        norm_proj_keys = {str(k).strip().upper() for k in allowed_proj_keys}
        scope_key_upper = scope.project_key.strip().upper() if scope.project_key else None
        has_proj_restriction = bool(allowed_projects or allowed_proj_keys)
        proj_match = (
            (
                (allowed_projects is not None and scope.project_key in allowed_projects)
                or (scope_key_upper is not None and scope_key_upper in norm_proj_keys)
                or (
                    allowed_projects is not None
                    and scope.project_id is not None
                    and scope.project_id in allowed_projects
                )
                or (proj_str is not None and proj_str in (scope.project_key, scope.project_id))
            )
            if has_proj_restriction
            else True
        )
        if has_proj_restriction and not proj_match:
            msg = (
                f"Requested project '{scope.project_key}' is outside "
                f"the scope boundary of this API key."
            )
            raise KbMcpError(
                McpErrorCode.KEY_SCOPE_VIOLATION,
                msg,
                extra={"allowed_projects": list(allowed_projects or allowed_proj_keys)},
                hint="Use an API key with permissions for this project.",
            )
        return ConnectionScope(
            mode=ScopeMode.PROJECT,
            workspace_slug=scope.workspace_slug,
            project_key=scope.project_key,
            workspace_id=auth_ctx.workspace_id if ws_match else scope.workspace_id,
            project_id=scope.project_id or auth_ctx.project_id,
        )

    return scope


def compute_session_fingerprint(
    token_sha256: bytes,
    workspace_id_or_slug: str | bytes | None = None,
    project_id_or_key: str | bytes | None = None,
) -> bytes:
    """Compute binding fingerprint for Mcp-Session-Id."""
    ws_bytes = (
        workspace_id_or_slug.encode("utf-8")
        if isinstance(workspace_id_or_slug, str)
        else (workspace_id_or_slug or b"")
    )
    proj_bytes = (
        project_id_or_key.encode("utf-8")
        if isinstance(project_id_or_key, str)
        else (project_id_or_key or b"")
    )
    return hashlib.sha256(token_sha256 + b"\x00" + ws_bytes + b"\x00" + proj_bytes).digest()


def _tool_accepts_project(
    tool_name: str,
    tool_spec: object | None,
    input_schema: dict[str, Any] | None,
) -> bool:
    schema = input_schema
    if schema is None and tool_spec is not None:
        schema = getattr(tool_spec, "input_schema", None)
    if schema is None:
        with contextlib.suppress(Exception):
            from mcp.surfaces.agent import create_agent_registry  # noqa: PLC0415

            t = create_agent_registry().get(tool_name)
            if t is not None:
                schema = t.input_schema

    if isinstance(schema, dict):
        properties = schema.get("properties", {})
        add_props = schema.get("additionalProperties", True)
        if "project" not in properties and add_props is False:
            return False
    return True


_TARGET_SCALAR_FIELDS: Final[tuple[str, ...]] = (
    "identifier",
    "parent",
    "ticket",
    "id",
    "source",
    "target",
    "issue",
    "issue_key",
)


def _raise_pinned_scope_violation(scope: ConnectionScope, attempted: str) -> NoReturn:
    """Raise canonical CONNECTION_SCOPE_VIOLATION for a cross-project mutation attempt."""
    msg = (
        f"Connection is strictly pinned to project '{scope.project_key}'. "
        f"Mutation targeting foreign project '{attempted}' was blocked."
    )
    raise KbMcpError(
        McpErrorCode.CONNECTION_SCOPE_VIOLATION,
        msg,
        extra={
            "pinned_scope": {
                "workspace": scope.workspace_slug,
                "project": scope.project_key,
            },
            "attempted_target": attempted,
        },
        hint=(
            f"Connect to /mcp/agent/w/{scope.workspace_slug}/p/{attempted} "
            "or run in Global mode (/mcp/agent) to operate across projects."
        ),
    )


def _split_ws_project_ref(raw_val: str) -> tuple[str | None, str]:
    """Split 'workspace/KEY' into (workspace, project), returning (raw, raw) on malformed '/'."""
    if "/" not in raw_val:
        return None, raw_val
    parts = raw_val.split("/")
    if len(parts) == 2 and parts[0].strip() and parts[1].strip():  # noqa: PLR2004
        return parts[0].strip(), parts[1].strip()
    return raw_val, raw_val


def _extract_target_kind_project(node: Mapping[str, Any]) -> str | None:
    """Extract target project ref when target_kind is 'project' (case-insensitive)."""
    raw_kind = node.get("target_kind")
    raw_target = node.get("target")
    if (
        isinstance(raw_kind, str)
        and raw_kind.strip().lower() == "project"
        and isinstance(raw_target, str)
    ):
        t_val = raw_target.strip()
        if t_val.lower().startswith("project:"):
            t_val = t_val[len("project:") :].strip()
        if t_val:
            return t_val
    return None


def _raise_pinned_workspace_violation(scope: ConnectionScope, attempted: str) -> NoReturn:
    """Raise canonical CONNECTION_SCOPE_VIOLATION for a cross-workspace attempt."""
    pinned_ws = scope.workspace_slug or scope.workspace_id or ""
    msg = (
        f"Connection is strictly pinned to workspace '{pinned_ws}'. "
        f"Request targeting foreign workspace '{attempted}' was blocked."
    )
    raise KbMcpError(
        McpErrorCode.CONNECTION_SCOPE_VIOLATION,
        msg,
        extra={
            "pinned_scope": {
                "workspace": scope.workspace_slug,
                "project": scope.project_key,
            },
            "attempted_target": attempted,
        },
        hint=(
            f"Connect to /mcp/agent/w/{attempted} "
            "or run in Global mode (/mcp/agent) to operate across workspaces."
        ),
    )


def _validate_pinned_workspace_value(raw_ws: object, scope: ConnectionScope) -> None:
    """Validate an explicit workspace slug/UUID against WORKSPACE or PROJECT connection scope."""
    if raw_ws is None or str(raw_ws).strip() == "":
        return
    ws_clean = str(raw_ws).strip()
    ws_uuid = _as_uuid(ws_clean)
    if ws_uuid is not None:
        scope_ws_uuid = _as_uuid(scope.workspace_id) or _as_uuid(scope.workspace_slug)
        if scope_ws_uuid is None or ws_uuid != scope_ws_uuid:
            if scope.is_project:
                _raise_pinned_scope_violation(scope, ws_clean)
            _raise_pinned_workspace_violation(scope, ws_clean)
        return
    if not scope.workspace_slug or ws_clean != scope.workspace_slug:
        if scope.is_project:
            _raise_pinned_scope_violation(scope, ws_clean)
        _raise_pinned_workspace_violation(scope, ws_clean)


def _validate_pinned_project_value(raw_proj: object, scope: ConnectionScope) -> None:
    """Validate an explicit project/project_slug/project_id value under ScopeMode.PROJECT."""
    if raw_proj is None or str(raw_proj).strip() == "" or not scope.project_key:
        return
    cleaned = str(raw_proj).strip()
    ws_part, proj_part = _split_ws_project_ref(cleaned)
    if ws_part is not None:
        _validate_pinned_workspace_value(ws_part, scope)
    proj_uuid = _as_uuid(proj_part)
    if proj_uuid is not None:
        scope_proj_uuid = _as_uuid(scope.project_id) or _as_uuid(scope.project_key)
        if scope_proj_uuid is None or proj_uuid != scope_proj_uuid:
            _raise_pinned_scope_violation(scope, proj_part)
        return
    if proj_part.upper() != scope.project_key:
        _raise_pinned_scope_violation(scope, proj_part)


def _validate_pinned_issue_ref(raw_ref: object, scope: ConnectionScope) -> None:
    """Validate that an issue key or prefixed reference belongs to scope.project_key."""
    if not isinstance(raw_ref, str) or not scope.project_key:
        return
    cleaned = raw_ref.strip()
    if not cleaned:
        return
    lowered = cleaned.lower()
    if lowered.startswith("project:"):
        proj_ref = cleaned[len("project:") :].strip()
        if proj_ref:
            _validate_pinned_project_value(proj_ref, scope)
        return
    if lowered.startswith("issue:"):
        cleaned = cleaned[len("issue:") :].strip()
    match = _ISSUE_KEY_REGEX.match(cleaned.upper())
    if match:
        target_proj = match.group(1).upper()
        if target_proj != scope.project_key:
            _raise_pinned_scope_violation(scope, target_proj)


def _extract_ws_part_from_project_ref(raw_ref: object) -> str | None:
    """Extract workspace part from a 'project:<ws>/<KEY>' reference if present."""
    if not isinstance(raw_ref, str):
        return None
    cleaned = raw_ref.strip()
    if not cleaned.lower().startswith("project:"):
        return None
    proj_ref = cleaned[len("project:") :].strip()
    if not proj_ref:
        return None
    ws_part, _ = _split_ws_project_ref(proj_ref)
    return ws_part


def _append_ws_part_from_target_kind(node: Mapping[str, Any], ws_targets: list[str]) -> None:
    """Extract ws_part from target_kind='project' target='ws/KEY' if present."""
    tk_proj = _extract_target_kind_project(node)
    if tk_proj is not None:
        ws_part, _ = _split_ws_project_ref(tk_proj)
        if ws_part is not None:
            ws_targets.append(ws_part)


def _collect_ref_and_link_ws_targets(node: Mapping[str, Any], ws_targets: list[str]) -> None:
    """Collect workspace parts from project:ws/KEY refs and inline links[]."""
    for ref_key in _BOUNDARY_TARGET_FIELDS:
        raw_ref = node.get(ref_key)
        items = raw_ref if isinstance(raw_ref, (list, tuple)) else (raw_ref,)
        for item in items:
            ws_part = _extract_ws_part_from_project_ref(item)
            if ws_part is not None:
                ws_targets.append(ws_part)
    _append_ws_part_from_target_kind(node, ws_targets)
    links = node.get("links")
    if isinstance(links, (list, tuple)):
        for link in links:
            if not isinstance(link, dict):
                continue
            _append_ws_part_from_target_kind(link, ws_targets)
            for link_ref_key in ("target", "source"):
                ws_part = _extract_ws_part_from_project_ref(link.get(link_ref_key))
                if ws_part is not None:
                    ws_targets.append(ws_part)


def _collect_single_node_ws_targets(node: Mapping[str, Any], ws_targets: list[str]) -> None:
    """Collect explicit workspace/workspace_id and ws/KEY prefixes from a single mapping."""
    for ws_key in ("workspace", "workspace_id"):
        ws_val = node.get(ws_key)
        if ws_val is not None and str(ws_val).strip() != "":
            ws_targets.append(str(ws_val).strip())
    for proj_key in ("project", "project_slug", "project_id"):
        proj_val = node.get(proj_key)
        if proj_val is not None and str(proj_val).strip() != "":
            ws_part, _ = _split_ws_project_ref(str(proj_val).strip())
            if ws_part is not None:
                ws_targets.append(ws_part)
    _collect_ref_and_link_ws_targets(node, ws_targets)


def _enforce_workspace_node_targets(
    node: Mapping[str, Any], scope: ConnectionScope, *, depth: int = 0
) -> None:
    """Validate workspace/workspace_id and ws/KEY overrides recursively with bounded depth."""
    if depth > _MAX_CHILDREN_EXTRACT_DEPTH:
        msg = f"Nested children depth exceeds maximum of {_MAX_CHILDREN_EXTRACT_DEPTH}"
        raise KbMcpError(McpErrorCode.CONNECTION_SCOPE_VIOLATION, msg)
    local_ws: list[str] = []
    _collect_single_node_ws_targets(node, local_ws)
    for ws_ref in local_ws:
        _validate_pinned_workspace_value(ws_ref, scope)
    children = node.get("children")
    if isinstance(children, (list, tuple)):
        for child in children:
            if isinstance(child, dict):
                _enforce_workspace_node_targets(child, scope, depth=depth + 1)


def _enforce_links_targets(links: object, scope: ConnectionScope) -> None:
    """Validate target references and target_kind='project' inside inline links[]."""
    if not isinstance(links, (list, tuple)):
        return
    for link in links:
        if not isinstance(link, dict):
            continue
        _validate_pinned_issue_ref(link.get("target"), scope)
        link_tk_proj = _extract_target_kind_project(link)
        if link_tk_proj is not None:
            _validate_pinned_project_value(link_tk_proj, scope)


def _enforce_children_targets(children: object, scope: ConnectionScope, *, depth: int = 0) -> None:
    """Validate project overrides and nested references inside create_ticket children."""
    if not isinstance(children, (list, tuple)):
        return
    if depth > _MAX_CHILDREN_EXTRACT_DEPTH:
        msg = f"Nested children depth exceeds maximum of {_MAX_CHILDREN_EXTRACT_DEPTH}"
        raise KbMcpError(McpErrorCode.CONNECTION_SCOPE_VIOLATION, msg)
    for child in children:
        if not isinstance(child, dict):
            continue
        for ws_key in ("workspace", "workspace_id"):
            if ws_key in child:
                _validate_pinned_workspace_value(child.get(ws_key), scope)
        for proj_field in ("project", "project_slug", "project_id"):
            if proj_field in child:
                _validate_pinned_project_value(child.get(proj_field), scope)
        _enforce_nested_targets(child, scope, depth=depth + 1)


def _enforce_nested_targets(
    arguments: dict[str, Any],
    scope: ConnectionScope,
    *,
    skip_fields: frozenset[str] = frozenset(),
    depth: int = 0,
) -> None:
    """Validate all target-bearing fields, batch lists, children, and link targets."""
    for field in _TARGET_SCALAR_FIELDS:
        if field in skip_fields or field not in arguments:
            continue
        val = arguments.get(field)
        items = val if isinstance(val, (list, tuple)) else (val,)
        for item in items:
            _validate_pinned_issue_ref(item, scope)

    tk_proj = _extract_target_kind_project(arguments)
    if tk_proj is not None:
        _validate_pinned_project_value(tk_proj, scope)

    identifiers = arguments.get("identifiers")
    if isinstance(identifiers, (list, tuple)):
        for item in identifiers:
            _validate_pinned_issue_ref(item, scope)

    _enforce_links_targets(arguments.get("links"), scope)
    _enforce_children_targets(arguments.get("children"), scope, depth=depth)


def _extract_search_tickets_dsl_targets(
    arguments: dict[str, Any],
) -> tuple[str | None, str | None, str | None]:
    """Extract (workspace, project, parent) from search_tickets query DSL."""
    raw_query = arguments.get("query")
    if not isinstance(raw_query, str) or not raw_query.strip():
        return None, None, None
    ast = parse_search_query_dsl(raw_query)
    return ast.workspace, ast.project, ast.parent


def _validate_search_tickets_pinned_scope(
    arguments: dict[str, Any], scope: ConnectionScope
) -> None:
    """Block foreign project:, workspace:, or parent: qualifiers inside search_tickets DSL."""
    dsl_ws, dsl_proj, dsl_parent = _extract_search_tickets_dsl_targets(arguments)
    if dsl_ws:
        _validate_pinned_workspace_value(dsl_ws, scope)
    if dsl_proj:
        ws_part, _ = _split_ws_project_ref(dsl_proj.strip())
        if ws_part is not None:
            _validate_pinned_workspace_value(ws_part, scope)
    if dsl_parent and dsl_parent.strip().lower() != "none":
        parent_ws = _extract_ws_part_from_project_ref(dsl_parent)
        if parent_ws is not None:
            _validate_pinned_workspace_value(parent_ws, scope)
    if not scope.is_project:
        return
    if dsl_proj:
        _validate_pinned_project_value(dsl_proj, scope)
    if dsl_parent and dsl_parent.strip().lower() != "none":
        _validate_pinned_issue_ref(dsl_parent, scope)


def _apply_pinned_project_arg(
    tool_name: str,
    arguments: dict[str, Any],
    scope: ConnectionScope,
    tool_spec: object | None,
    input_schema: dict[str, Any] | None,
) -> None:
    """Validate project/project_slug/project_id and auto-fill 'project' under ScopeMode.PROJECT."""
    for extra_proj_field in ("project_slug", "project_id"):
        raw_extra = arguments.get(extra_proj_field)
        if raw_extra is not None and str(raw_extra).strip() != "":
            _validate_pinned_project_value(raw_extra, scope)
            if extra_proj_field == "project_slug":
                arguments["project_slug"] = scope.project_key

    val = arguments.get("project")
    if val is not None and str(val).strip() != "":
        _validate_pinned_project_value(val, scope)
        if _tool_accepts_project(tool_name, tool_spec, input_schema):
            arguments["project"] = scope.project_key
    elif _tool_accepts_project(tool_name, tool_spec, input_schema):
        arguments["project"] = scope.project_key


def enforce_connection_scope_on_tool_call(
    tool_name: str,
    arguments: dict[str, Any],
    scope: ConnectionScope,
    tool_spec: object | None = None,
    input_schema: dict[str, Any] | None = None,
) -> None:
    """Enforce workspace/project connection pinning and reject cross-scope reads/mutations.

    Raises:
        KbMcpError: CONNECTION_SCOPE_VIOLATION if an explicit foreign scope is targeted.

    """
    if scope.is_global:
        return

    if scope.is_workspace:
        _enforce_workspace_node_targets(arguments, scope)
        if tool_name == "search_tickets":
            _validate_search_tickets_pinned_scope(arguments, scope)
        return

    if not scope.is_project or not scope.project_key:
        return

    for ws_key in ("workspace", "workspace_id"):
        if ws_key in arguments:
            _validate_pinned_workspace_value(arguments.get(ws_key), scope)

    _apply_pinned_project_arg(tool_name, arguments, scope, tool_spec, input_schema)

    if tool_name == "search_tickets":
        _validate_search_tickets_pinned_scope(arguments, scope)

    if tool_name in _MUTATING_SCOPED_TOOLS or tool_name in _READ_SCOPED_TOOLS:
        # link_knowledge.source is always a doc slug/UUID (e.g. 'doc-1'), never an issue key.
        skip = frozenset({"source"}) if tool_name == "link_knowledge" else frozenset()
        _enforce_nested_targets(arguments, scope, skip_fields=skip)


def _check_boundary_allowed_tools(boundary: CredentialBoundary, tool_name: str) -> None:
    allowed_tools = getattr(boundary, "allowed_tools", None)
    if allowed_tools is None:
        return

    is_allowed = tool_name in allowed_tools
    if not is_allowed and tool_name == "search":
        is_allowed = bool({"search", "search_knowledge", "read_doc"}.intersection(allowed_tools))

    if not is_allowed:
        is_ephemeral = (
            getattr(boundary, "scope_tier", None) == "ephemeral"
            or getattr(boundary, "execution_id", None) is not None
        )
        err_code = (
            McpErrorCode.EPHEMERAL_TOOL_FORBIDDEN
            if is_ephemeral
            else McpErrorCode.INSUFFICIENT_SCOPE
        )
        msg = (
            f"Tool '{tool_name}' is forbidden on ephemeral token"
            if is_ephemeral
            else f"Tool '{tool_name}' is not in allowed_tools for this credential"
        )
        hint = (
            "Ephemeral tokens are strictly read-only and allow at most: "
            "search_tickets, read_ticket, search."
            if is_ephemeral
            else "Tool narrowing is active; only tools in allowed_tools may be called."
        )
        raise KbMcpError(
            err_code,
            msg,
            allowed_tools=sorted(str(t) for t in allowed_tools),
            hint=hint,
        )


def _check_boundary_capability_mask(
    boundary: CredentialBoundary, tool_name: str, arguments: dict[str, Any]
) -> None:
    cap_mask = getattr(boundary, "capability_mask", None)
    if cap_mask is None:
        return

    action_arg = arguments.get("action")
    req_cap = get_required_tool_capability(
        tool_name, str(action_arg) if action_arg is not None else None
    )
    if (int(cap_mask) & int(req_cap)) != int(req_cap):
        msg = (
            f"Tool '{tool_name}' requires capability {req_cap.name} ({int(req_cap)}), "
            f"which is masked out by capability_mask ({cap_mask})"
        )
        raise KbMcpError(
            McpErrorCode.INSUFFICIENT_SCOPE,
            msg,
            extra={
                "reason": "INSUFFICIENT_CAPABILITY",
                "required_capability": req_cap.name,
                "required_bit": int(req_cap),
                "capability_mask": int(cap_mask),
            },
            hint=f"Request an API key or token with {req_cap.name} capability bit enabled.",
        )


_BOUNDARY_TARGET_FIELDS: Final[tuple[str, ...]] = (
    "identifier",
    "identifiers",
    "parent",
    "ticket",
    "id",
    "source",
    "target",
    "issue",
    "issue_key",
)
_MAX_CHILDREN_EXTRACT_DEPTH: Final[int] = 16


def _append_issue_project_prefix(raw_ref: object, targets: list[str]) -> None:
    """Append project target from project:/issue: prefixes or issue keys."""
    if not isinstance(raw_ref, str):
        return
    cleaned = raw_ref.strip()
    if not cleaned:
        return
    lowered = cleaned.lower()
    if lowered.startswith("project:"):
        proj_ref = cleaned[len("project:") :].strip()
        if proj_ref:
            _, proj_part = _split_ws_project_ref(proj_ref)
            targets.append(proj_part)
        return
    if lowered.startswith("issue:"):
        cleaned = cleaned[len("issue:") :].strip()
    match = _ISSUE_KEY_REGEX.match(cleaned.upper())
    if match:
        targets.append(match.group(1).upper())


def _extract_links_project_targets(links: object, targets: list[str]) -> None:
    """Extract issue-key project prefixes and target_kind='project' from inline links[]."""
    if not isinstance(links, (list, tuple)):
        return
    for link in links:
        if not isinstance(link, dict):
            continue
        _append_issue_project_prefix(link.get("target"), targets)
        link_tk_proj = _extract_target_kind_project(link)
        if link_tk_proj is not None:
            _, proj_part = _split_ws_project_ref(link_tk_proj)
            targets.append(proj_part)


def _extract_dict_node_targets(
    node: dict[str, Any], targets: list[str], *, skip_source: bool = False
) -> None:
    """Extract project fields, target refs, and inline link targets from a mapping."""
    for field_key in ("project", "project_id", "project_slug"):
        val = node.get(field_key)
        if val is not None and str(val).strip() != "":
            _, proj_part = _split_ws_project_ref(str(val).strip())
            targets.append(proj_part)
    tk_proj = _extract_target_kind_project(node)
    if tk_proj is not None:
        _, proj_part = _split_ws_project_ref(tk_proj)
        targets.append(proj_part)
    for ident_key in _BOUNDARY_TARGET_FIELDS:
        if skip_source and ident_key == "source":
            continue
        ident = node.get(ident_key)
        items = ident if isinstance(ident, (list, tuple)) else (ident,)
        for item in items:
            _append_issue_project_prefix(item, targets)
    _extract_links_project_targets(node.get("links"), targets)


def _extract_children_project_targets(
    children: object, targets: list[str], *, depth: int = 0
) -> None:
    """Collect project references and issue-key prefixes from nested children[] payloads."""
    if not isinstance(children, (list, tuple)):
        return
    if depth > _MAX_CHILDREN_EXTRACT_DEPTH:
        msg = f"Nested children depth exceeds maximum of {_MAX_CHILDREN_EXTRACT_DEPTH}"
        raise KbMcpError(McpErrorCode.KEY_SCOPE_VIOLATION, msg)
    for child in children:
        if not isinstance(child, dict):
            continue
        _extract_dict_node_targets(child, targets)
        _extract_children_project_targets(child.get("children"), targets, depth=depth + 1)


def _extract_project_targets(
    arguments: dict[str, Any], *, tool_name: str | None = None
) -> list[str]:
    """Collect explicit project references and issue-key project prefixes from tool arguments."""
    targets: list[str] = []
    _extract_dict_node_targets(arguments, targets, skip_source=(tool_name == "link_knowledge"))
    _extract_children_project_targets(arguments.get("children"), targets)
    if tool_name == "search_tickets":
        _dsl_ws, dsl_proj, dsl_parent = _extract_search_tickets_dsl_targets(arguments)
        if dsl_proj:
            _, proj_part = _split_ws_project_ref(dsl_proj.strip())
            targets.append(proj_part)
        if dsl_parent and dsl_parent.strip().lower() != "none":
            _append_issue_project_prefix(dsl_parent, targets)
    return targets


def _extract_node_ws_targets(
    node: Mapping[str, Any], ws_targets: list[str], *, depth: int = 0
) -> None:
    """Extract workspace/workspace_id and ws/KEY prefixes from a mapping and nested children."""
    if depth > _MAX_CHILDREN_EXTRACT_DEPTH:
        msg = f"Nested children depth exceeds maximum of {_MAX_CHILDREN_EXTRACT_DEPTH}"
        raise KbMcpError(McpErrorCode.KEY_SCOPE_VIOLATION, msg)
    _collect_single_node_ws_targets(node, ws_targets)
    children = node.get("children")
    if isinstance(children, (list, tuple)):
        for child in children:
            if isinstance(child, dict):
                _extract_node_ws_targets(child, ws_targets, depth=depth + 1)


def _extract_ws_targets(arguments: dict[str, Any], *, tool_name: str | None = None) -> list[str]:
    """Collect explicit workspace arguments, ws/KEY prefixes, children[], and DSL qualifiers."""
    ws_targets: list[str] = []
    _extract_node_ws_targets(arguments, ws_targets)
    if tool_name == "search_tickets":
        dsl_ws, dsl_proj, dsl_parent = _extract_search_tickets_dsl_targets(arguments)
        if dsl_ws and dsl_ws.strip():
            ws_targets.append(dsl_ws.strip())
        if dsl_proj and dsl_proj.strip():
            ws_part, _ = _split_ws_project_ref(dsl_proj.strip())
            if ws_part is not None:
                ws_targets.append(ws_part)
        if dsl_parent and dsl_parent.strip().lower() != "none":
            parent_ws = _extract_ws_part_from_project_ref(dsl_parent)
            if parent_ws is not None:
                ws_targets.append(parent_ws)
    return ws_targets


def _check_boundary_allowlists(
    boundary: CredentialBoundary,
    arguments: dict[str, Any],
    *,
    tool_name: str | None = None,
) -> None:
    ws_allow = getattr(boundary, "workspace_allowlist", None)
    if ws_allow:
        for raw_ws in _extract_ws_targets(arguments, tool_name=tool_name):
            if not boundary.allows_workspace(raw_ws):
                msg = (
                    f"Target workspace '{raw_ws}' is outside the allowed workspaces "
                    "for this credential."
                )
                hint_ws = (
                    "Connect to an allowed workspace or use a credential "
                    "with appropriate permissions."
                )
                raise KbMcpError(
                    McpErrorCode.KEY_SCOPE_VIOLATION,
                    msg,
                    extra={"allowed_workspaces": [str(w) for w in ws_allow]},
                    hint=hint_ws,
                )

    proj_allow = getattr(boundary, "project_allowlist", None) or frozenset()
    proj_key_allow = getattr(boundary, "project_key_allowlist", None) or frozenset()
    is_proj_restricted = bool(
        proj_allow or proj_key_allow or getattr(boundary, "scope_tier", None) == "project"
    )
    if not is_proj_restricted:
        return

    for raw_proj in _extract_project_targets(arguments, tool_name=tool_name):
        target_uuid = _as_uuid(raw_proj)
        allowed = (
            boundary.allows_project(target_uuid)
            if target_uuid is not None
            else boundary.allows_project_key(raw_proj)
        )
        if not allowed:
            msg = (
                f"Target project '{raw_proj}' is outside the allowed projects for this credential."
            )
            allowed_list = [str(p) for p in proj_allow] + sorted(proj_key_allow)
            raise KbMcpError(
                McpErrorCode.KEY_SCOPE_VIOLATION,
                msg,
                extra={"allowed_projects": allowed_list},
                hint="Target an allowed project or use a credential with appropriate permissions.",
            )


def enforce_credential_boundary_on_tool_call(
    tool_name: str,
    arguments: dict[str, Any],
    boundary: CredentialBoundary | None,
) -> None:
    """Enforce CredentialBoundary before executing an MCP tool call."""
    if boundary is None:
        return

    _check_boundary_allowed_tools(boundary, tool_name)
    _check_boundary_capability_mask(boundary, tool_name, arguments)
    _check_boundary_allowlists(boundary, arguments, tool_name=tool_name)
