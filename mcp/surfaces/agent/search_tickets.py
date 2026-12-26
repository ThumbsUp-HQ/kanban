# Copyright 2026 Kanban Platform Contributors
# Apache-2.0 License. See LICENSE for details.
"""Implementation of the search_tickets MCP tool with 3-param Query DSL (KAN-880)."""

from __future__ import annotations

import re
from typing import TYPE_CHECKING, Any, Final

from mcp.context import get_current_mcp_context
from mcp.errors import KbMcpError, McpErrorCode
from mcp.help import build_help
from mcp.query_dsl import (
    SearchQueryAst,
    normalize_search_tickets_args,
    parse_search_query_dsl,
)
from mcp.resolver import EntityResolver

if TYPE_CHECKING:
    from mcp.context import McpRequestContext

__all__ = [
    "SEARCH_TICKETS_SCHEMA",
    "normalize_search_tickets_args",
    "search_tickets",
]

_OPEN_STAGES: Final[tuple[str, ...]] = ("started", "unstarted", "backlog")
_UUID_RE: Final[re.Pattern[str]] = re.compile(
    r"^[0-9a-fA-F]{8}-[0-9a-fA-F]{4}-[0-9a-fA-F]{4}-[0-9a-fA-F]{4}-[0-9a-fA-F]{12}$"
)

SEARCH_TICKETS_SCHEMA: Final[dict[str, Any]] = {
    "type": "object",
    "properties": {
        "query": {
            "type": "string",
            "maxLength": 500,
            "description": (
                "Text & qualifiers: project:/p:, state:, -state:, stage:, priority:/pri:, "
                "assignee:, label:, cycle:, module:, gate:, parent:, "
                "is:closed|open|blocked|unblocked|fixture, mode:lexical|hybrid, help"
            ),
        },
        "limit": {"type": "integer", "minimum": 1, "maximum": 50, "default": 20},
        "cursor": {"type": "string", "maxLength": 200},
    },
    "additionalProperties": False,
}


def _empty_result(*, note: str | None = None) -> dict[str, Any]:
    """Return canonical empty stripped search response."""
    out: dict[str, Any] = {"total": 0, "items": []}
    if note:
        out["note"] = note
    return out


async def _resolve_project_key(
    resolver: EntityResolver,
    project_ref: str | None,
    *,
    workspace: str | None = None,
) -> tuple[bool, str | None]:
    """Resolve project reference, returning (found, project_key)."""
    if project_ref is None:
        return True, None
    try:
        resolved_proj = await resolver.resolve("project", project_ref, workspace=workspace)
    except KbMcpError as err:
        if err.code == McpErrorCode.NOT_FOUND:
            return False, None
        raise
    else:
        return True, resolved_proj.key


async def _resolve_assignees(
    resolver: EntityResolver, assignees_raw: tuple[str, ...]
) -> tuple[bool, list[str]]:
    """Resolve assignee handles/UUIDs, returning (any_found, assignee_ids)."""
    assignee_ids: list[str] = []
    for a in assignees_raw:
        low = a.strip().lower()
        if low in ("me", "@me"):
            assignee_ids.append("me")
        elif low == "unassigned":
            assignee_ids.append("unassigned")
        else:
            try:
                resolved_user = await resolver.resolve("user", a)
            except KbMcpError as err:
                if err.code == McpErrorCode.NOT_FOUND:
                    continue
                raise
            assignee_ids.append(str(resolved_user.id))
    return bool(assignee_ids), assignee_ids


async def _resolve_cycles(
    resolver: EntityResolver,
    cycles_raw: tuple[str, ...],
    project_key: str | None,
) -> tuple[bool, list[str]]:
    """Resolve cycle references cleanly, returning (any_found, cycle_ids)."""
    cycle_ids: list[str] = []
    for c in cycles_raw:
        clean = c.strip()
        low = clean.lower()
        if low in ("none", "active") or _UUID_RE.match(clean):
            cycle_ids.append(low)
            continue
        if project_key is None:
            msg = (
                "Qualifier 'cycle:<name>' requires 'project:<KEY>' "
                "(or use 'cycle:active' / 'cycle:none')"
            )
            raise KbMcpError(McpErrorCode.VALIDATION_FAILED, msg, field="query")
        try:
            resolved_cycle = await resolver.resolve("cycle", clean, project=project_key)
        except KbMcpError as err:
            if err.code == McpErrorCode.NOT_FOUND:
                continue
            raise
        cycle_ids.append(str(resolved_cycle.id))
    return bool(cycle_ids), cycle_ids


async def _resolve_modules(
    resolver: EntityResolver,
    modules_raw: tuple[str, ...],
    project_key: str | None,
) -> tuple[bool, list[str]]:
    """Resolve module references cleanly, returning (any_found, module_ids)."""
    module_ids: list[str] = []
    for m in modules_raw:
        clean = m.strip()
        low = clean.lower()
        if low == "none" or _UUID_RE.match(clean):
            module_ids.append(low)
            continue
        if project_key is None:
            msg = "Qualifier 'module:<name>' requires 'project:<KEY>' (or use 'module:none')"
            raise KbMcpError(McpErrorCode.VALIDATION_FAILED, msg, field="query")
        try:
            resolved_mod = await resolver.resolve("module", clean, project=project_key)
        except KbMcpError as err:
            if err.code == McpErrorCode.NOT_FOUND:
                continue
            raise
        module_ids.append(str(resolved_mod.id))
    return bool(module_ids), module_ids


async def _resolve_parent_ref(
    resolver: EntityResolver,
    parent_ref: str,
    workspace: str | None,
) -> tuple[bool, str | None]:
    """Resolve parent issue reference, returning (found, uuid_or_none)."""
    if parent_ref == "none":
        return True, "none"
    if _UUID_RE.match(parent_ref):
        return True, parent_ref.lower()
    try:
        resolved_parent = await resolver.resolve("issue", parent_ref, workspace=workspace)
    except KbMcpError as err:
        if err.code == McpErrorCode.NOT_FOUND:
            return False, None
        raise
    return True, str(resolved_parent.id)


async def _resolve_entity_filters(
    resolver: EntityResolver,
    ast: SearchQueryAst,
    project_key: str | None,
    filters: dict[str, Any],
) -> bool:
    """Resolve entity-backed filter references, returning False on NOT_FOUND."""
    for attr_name, fn, extra in (
        ("assignees", _resolve_assignees, ()),
        ("cycles", _resolve_cycles, (project_key,)),
        ("modules", _resolve_modules, (project_key,)),
    ):
        raw_vals = getattr(ast, attr_name)
        if not raw_vals:
            continue
        ok, resolved_ids = await fn(resolver, raw_vals, *extra)
        if not ok:
            return False
        target_key = {"assignees": "assignee_ids", "cycles": "cycle_ids", "modules": "module_ids"}[
            attr_name
        ]
        filters[target_key] = resolved_ids

    if ast.parent is not None:
        found_p, parent_id = await _resolve_parent_ref(resolver, ast.parent, ast.workspace)
        if not found_p:
            return False
        filters["parent_issue_id"] = parent_id
    return True


async def _compose_search_filters(
    resolver: EntityResolver,
    ast: SearchQueryAst,
    project_key: str | None,
) -> tuple[bool, dict[str, Any]]:
    """Resolve DSL AST filters into backend FilterSpec mappings."""
    filters: dict[str, Any] = {}
    for attr_name, filter_key in (
        ("states", "state_names"),
        ("exclude_states", "exclude_state_names"),
        ("priorities", "priority_slugs"),
        ("labels", "label_names"),
    ):
        vals = getattr(ast, attr_name)
        if vals:
            filters[filter_key] = list(vals)

    if not await _resolve_entity_filters(resolver, ast, project_key, filters):
        return False, {}

    if ast.blocked is not None:
        filters["blocked"] = ast.blocked
    if ast.gate_status == "pending":
        filters["gate_status"] = "pending"
    return True, filters


def _attach_scope_metadata(
    out: dict[str, Any],
    res: dict[str, Any],
    *,
    project_scoped: bool,
) -> None:
    """Attach projects_matched and scope_hint immediately after total when unscoped."""
    if project_scoped:
        return
    raw_pm = res.get("projects_matched")
    if isinstance(raw_pm, dict) and raw_pm:
        out["projects_matched"] = raw_pm
    raw_hint = res.get("scope_hint")
    if isinstance(raw_hint, str) and raw_hint.strip():
        out["scope_hint"] = raw_hint.strip()


def _extract_named_field(val: object, *dict_keys: str) -> str | None:
    """Extract scalar string from dict[first_matching_key] or raw scalar."""
    if isinstance(val, dict):
        for k in dict_keys:
            inner = val.get(k)
            if inner is not None:
                return str(inner)
        return None
    return str(val) if val is not None else None


def _project_stripped_row(it: dict[str, Any], colliding_keys: set[str]) -> dict[str, Any]:
    """Project one raw search item into stripped {key, summary, state, priority, assignees?}."""
    raw_key = str(it.get("key") or it.get("issue_key") or "").strip()
    ws = str(it.get("workspace") or "").strip()
    display_key = f"{ws}/{raw_key}" if raw_key.upper() in colliding_keys and ws else raw_key

    row: dict[str, Any] = {"key": display_key}
    summary = it.get("summary") if it.get("summary") is not None else it.get("title")
    if summary is not None:
        row["summary"] = str(summary)

    state_str = _extract_named_field(it.get("state"), "name")
    if state_str is not None:
        row["state"] = state_str

    pri_str = _extract_named_field(it.get("priority"), "slug", "label", "name")
    if pri_str is not None:
        row["priority"] = pri_str

    assignees = it.get("assignees")
    if isinstance(assignees, list) and assignees:
        row["assignees"] = assignees
    return row


def _project_stripped_rows(raw_list: list[Any]) -> list[dict[str, Any]]:
    """Project issue search hits into stripped {key, summary, state, priority, assignees?} rows."""
    ws_by_key: dict[str, set[str]] = {}
    for it in raw_list:
        if not isinstance(it, dict):
            continue
        raw_key = str(it.get("key") or it.get("issue_key") or "").strip()
        ws = str(it.get("workspace") or "").strip()
        if raw_key and ws:
            ws_by_key.setdefault(raw_key.upper(), set()).add(ws)
    colliding_keys = {k for k, wss in ws_by_key.items() if len(wss) > 1}
    return [_project_stripped_row(it, colliding_keys) for it in raw_list if isinstance(it, dict)]


async def _execute_search_request(
    ctx: McpRequestContext,
    payload: dict[str, Any],
    *,
    project_scoped: bool = False,
) -> dict[str, Any]:
    """Invoke search API endpoint and return stripped YAML-ready response dict."""
    if ctx.client is None:
        msg = "Internal API client unavailable"
        raise KbMcpError(McpErrorCode.INTERNAL, msg)
    res = await ctx.client.request(
        "POST",
        "/api/v1/search/issues",
        json_data=payload,
        subject_token=ctx.subject_token,
        mcp_session_id=ctx.session_id,
    )

    if not isinstance(res, dict):
        msg = f"Unexpected response from search API: {res!r}"
        raise KbMcpError(McpErrorCode.UPSTREAM_ERROR, msg)

    raw_items = res.get("items", [])
    total = int(res.get("total", 0))
    next_cursor = res.get("next_cursor")
    raw_list = raw_items if isinstance(raw_items, list) else []

    out: dict[str, Any] = {"total": total}
    _attach_scope_metadata(out, res, project_scoped=project_scoped)
    out["items"] = _project_stripped_rows(raw_list)
    if next_cursor:
        out["next_cursor"] = next_cursor
    return out


def _get_pinned_scope_project(ctx: McpRequestContext) -> str | None:
    """Return connection-pinned project key/id when operating in ScopeMode.PROJECT."""
    conn_scope = getattr(ctx, "connection_scope", None)
    if conn_scope is not None and getattr(conn_scope, "is_project", False):
        raw_pinned = getattr(conn_scope, "project_key", None) or getattr(
            conn_scope, "project_id", None
        )
        if isinstance(raw_pinned, str) and raw_pinned.strip():
            return raw_pinned.strip()
    return None


def _expand_state_groups(stages: tuple[str, ...]) -> list[str] | str:
    if stages == ("open",):
        return "open"
    expanded: list[str] = []
    for st in stages:
        items = _OPEN_STAGES if st == "open" else (st,)
        for item in items:
            if item not in expanded:
                expanded.append(item)
    return expanded


def _build_search_payload(
    norm_args: dict[str, Any],
    ast: SearchQueryAst,
    pinned_project: str | None,
    resolved_project_key: str | None,
    filters: dict[str, Any],
) -> dict[str, Any]:
    """Assemble POST /api/v1/search/issues payload from parsed DSL AST."""
    payload: dict[str, Any] = {
        "query": ast.text,
        "limit": norm_args.get("limit", 20),
        "mode": ast.mode,
    }
    if ast.workspace:
        payload["workspace"] = ast.workspace
    effective_proj = pinned_project if pinned_project is not None else resolved_project_key
    if effective_proj is not None:
        payload["project"] = effective_proj
    if filters:
        payload["filters"] = filters
    if ast.stages:
        payload["state_groups"] = _expand_state_groups(ast.stages)
    if ast.include_closed is not None:
        payload["include_closed"] = ast.include_closed
    if ast.include_fixtures:
        payload["include_fixtures"] = True
    if norm_args.get("cursor"):
        payload["cursor"] = norm_args["cursor"]
    return payload


async def search_tickets(arguments: dict[str, Any]) -> dict[str, Any]:
    """Execute search_tickets tool with 3-param Query DSL under caller permissions."""
    norm_args = normalize_search_tickets_args(arguments)
    ast = parse_search_query_dsl(norm_args.get("query"))

    ctx = get_current_mcp_context()
    if ctx is None or ctx.client is None:
        msg = "MCP request context unavailable"
        raise KbMcpError(McpErrorCode.INTERNAL, msg)

    pinned_project = _get_pinned_scope_project(ctx)
    if ast.is_help:
        return await build_help(
            tool_name="search_tickets",
            project=pinned_project or ast.project,
            client=ctx.client,
            subject_token=ctx.subject_token,
            mcp_session_id=ctx.session_id,
        )

    if ast.gate_status in ("approved", "rejected"):
        return _empty_result(note="gate history available in Phase 5")

    effective_project = pinned_project if pinned_project is not None else ast.project
    project_scoped = effective_project is not None

    resolver = EntityResolver(
        ctx.client,
        subject_token=ctx.subject_token,
        mcp_session_id=ctx.session_id,
    )

    proj_found, resolved_project_key = await _resolve_project_key(
        resolver, effective_project, workspace=ast.workspace
    )
    if not proj_found:
        return _empty_result()

    filters_ok, filters = await _compose_search_filters(resolver, ast, resolved_project_key)
    if not filters_ok:
        return _empty_result()

    payload = _build_search_payload(norm_args, ast, pinned_project, resolved_project_key, filters)
    return await _execute_search_request(ctx, payload, project_scoped=project_scoped)
