# Copyright 2026 Kanban Platform Contributors
"""JIT (Just-In-Time) progressive disclosure help builder (S11.1)."""

from __future__ import annotations

import asyncio
import copy
import hashlib
import logging
import time
from collections import OrderedDict
from threading import Lock
from typing import TYPE_CHECKING, Any, Final

from mcp.errors import KbMcpError, McpErrorCode
from mcp.internal_client import encode_path_segment

if TYPE_CHECKING:
    from collections.abc import Callable

    from mcp.internal_client import KanbanApiClient

__all__ = [
    "WorkspaceHelpCache",
    "build_help",
]

_logger = logging.getLogger(__name__)

_DEFAULT_PRIORITIES: Final[list[str]] = ["urgent", "high", "medium", "low", "none"]
_MAX_DETAIL_PROJECTS: Final[int] = 8

_TOOL_PARAM_DEFAULTS: dict[str, dict[str, str]] = {
    "update_ticket": {
        "identifier": "KAN-142 | uuid",
        "original_text": "str (snippet replace, no etag)",
        "replacement_text": "str",
        "append": "str (append, no etag)",
        "workpad": "str ('' clears)",
        "etag": "12..64 hex (for full description replace)",
    },
    "read_ticket": {"identifier": "KAN-142 | uuid", "lod": "summary | standard | full"},
    "create_ticket": {
        "project": "KAN",
        "summary": "str",
        "priority": "urgent | high | medium | low | none",
        "parent": "KAN-142 | uuid (root only)",
        "children": (
            "array of child objects "
            "(require summary; omit project and parent; max 49/node, <=50 total, depth <=6)"
        ),
    },
    "search_tickets": {
        "query": "DSL str (e.g. project:KAN state:Todo)",
        "limit": "1..50",
        "cursor": "str",
    },
    "begin_work": {"identifier": "KAN-142 | ['KAN-1', 'KAN-2']", "plan": "str (optional)"},
    "transition_ticket": {
        "identifier": "KAN-142 | uuid",
        "to_state": "str",
        "comment": "str (optional)",
    },
    "complete_work": {
        "identifier": "KAN-142 | ['KAN-1', 'KAN-2']",
        "summary": "str (optional)",
        "verification_proof": "object (optional)",
    },
    "add_comment": {"identifier": "KAN-142 | uuid", "body": "str"},
    "link_objects": {
        "source": "KAN-142 | uuid",
        "target": "KAN-150 | uuid",
        "link_type": (
            "blocks | blocked_by | relates_to | duplicates | duplicated_by | verified_by_doc"
        ),
        "action": "add | remove",
    },
    "ping_agent": {"action": "ping | help | echo", "message": "str"},
    "configure_workspace": {"action": "get | update | help", "settings": "object"},
    "manage_auth_cards": {
        "action": (
            "list | get | create | update | enable | disable | reorder | "
            "test_handshake | delete | help"
        ),
        "card": "slug | uuid",
    },
    "destructive_lifecycle": {
        "action": "request_delete | execute_delete | restore | help",
        "target_kind": "issue | project | doc | page | sticky | cycle | module | view",
        "target": "identifier | uuid",
        "mode": "trash | permanent_purge",
        "confirmation_token": "str",
        "confirm_phrase": "str",
        "reason": "str",
    },
    "architect_project": {
        "action": "get | plan | apply | help",
        "project": "str",
        "blueprint": "object",
        "plan_sha256": "str",
    },
    "manage_cycles_and_modules": {
        "action": (
            "list_cycles | create_cycle | update_cycle | start_cycle | "
            "complete_cycle | rollover | list_modules | create_module | "
            "update_module | list_views | create_view | update_view | help"
        ),
        "project": "str",
    },
    "manage_principals_and_groups": {
        "action": (
            "list | get | provision_user | provision_group | provision_agent | "
            "deactivate | reactivate | add_member | remove_member | bind_role | "
            "unbind_role | help"
        ),
        "principal": "@handle | group | agent | uuid",
    },
    "manage_access_policies": {
        "action": (
            "inspect | grant | revoke | lemma_status | verify_lemmas | "
            "inspect_proof_receipts | help"
        ),
        "object": "KAN-142 | uuid | path",
        "principal": "@handle | group | agent | uuid",
        "effect": "ALLOW | DENY",
        "capabilities": "[VIEW, COMMENT, EDIT, TRANSITION, LINK, SHARE, ADMIN, DELETE]",
        "lod": "summary | standard | full",
        "lemma_ids": "[LEMMA_ID, ...] (max 64, for verify_lemmas)",
        "drt_samples": "16..2000 (for verify_lemmas)",
        "include_rls": "bool (for verify_lemmas)",
        "limit": "1..50 (for inspect_proof_receipts)",
    },
    "manage_workflow_interceptors": {
        "action": "help | list | attach | update | reorder | enable | disable | detach | dry_run",
        "project": "KAN | uuid",
    },
}


class WorkspaceHelpCache:
    """Thread-safe in-memory LRU + TTL cache for live JIT help metadata."""

    def __init__(
        self,
        *,
        max_entries: int = 256,
        ttl_s: float = 300.0,
        clock: Callable[[], float] = time.monotonic,
    ) -> None:
        """Initialize LRU + TTL cache with injectable monotonic clock."""
        self._max_entries = max(1, max_entries)
        self._ttl_s = max(0.0, ttl_s)
        self._clock = clock
        self._lock = Lock()
        self._entries: OrderedDict[tuple[str, str, str], tuple[float, dict[str, Any]]] = (
            OrderedDict()
        )

    @staticmethod
    def make_key(
        workspace_scope: str | None,
        project: str | None,
        subject_token: str,
    ) -> tuple[str, str, str]:
        """Compute cache key scoped by workspace, normalized project, and token hash."""
        token_hash = hashlib.sha256(subject_token.encode("utf-8")).hexdigest()[:16]
        ws_key = workspace_scope or "global"
        proj_key = (project or "*").strip().upper() or "*"
        return (ws_key, proj_key, token_hash)

    def get(self, key: tuple[str, str, str]) -> dict[str, Any] | None:
        """Return a deep copy of cached help payload if present and unexpired."""
        with self._lock:
            entry = self._entries.get(key)
            if entry is None:
                return None
            expires_at, payload = entry
            if self._clock() >= expires_at:
                del self._entries[key]
                return None
            self._entries.move_to_end(key)
            return copy.deepcopy(payload)

    def set(self, key: tuple[str, str, str], value: dict[str, Any]) -> None:
        """Store a deep copy of help payload with TTL and LRU eviction."""
        with self._lock:
            if key in self._entries:
                self._entries.move_to_end(key)
            self._entries[key] = (self._clock() + self._ttl_s, copy.deepcopy(value))
            while len(self._entries) > self._max_entries:
                self._entries.popitem(last=False)

    def clear(self) -> None:
        """Evict all cached entries."""
        with self._lock:
            self._entries.clear()


_DEFAULT_HELP_CACHE = WorkspaceHelpCache()


def _extract_list(raw: Any) -> list[Any]:  # noqa: ANN401
    if isinstance(raw, list):
        return raw
    if isinstance(raw, dict):
        for key in ("items", "projects", "results", "data"):
            val = raw.get(key)
            if isinstance(val, list):
                return val
    return []


def _extract_names(items: list[Any]) -> list[str]:
    out: list[str] = []
    for item in items:
        if isinstance(item, str) and item:
            out.append(item)
        elif isinstance(item, dict):
            name = item.get("name") or item.get("key") or item.get("slug") or item.get("label")
            if name:
                out.append(str(name))
    return out


def _extract_cycles(items: list[Any], *, active_only: bool = False) -> list[str]:
    out: list[str] = []
    for item in items:
        if isinstance(item, dict):
            status = str(item.get("status") or "").lower()
            if active_only and status and status != "active":
                continue
            name = item.get("name") or item.get("key") or item.get("slug")
            if name:
                out.append(str(name))
        elif isinstance(item, str) and item:
            out.append(item)
    return out


async def _safe_request(  # noqa: PLR0913
    client: KanbanApiClient,
    method: str,
    path: str,
    *,
    params: dict[str, str] | None = None,
    subject_token: str | None = None,
    mcp_session_id: str | None = None,
) -> tuple[Any, bool]:
    """Execute client.request, returning (data, had_error); re-raises VALIDATION_FAILED."""
    try:
        res = await client.request(
            method,
            path,
            params=params,
            subject_token=subject_token,
            mcp_session_id=mcp_session_id,
        )
    except KbMcpError as exc:
        if exc.code == McpErrorCode.VALIDATION_FAILED:
            raise
        _logger.debug("JIT help upstream error on %s: %s", path, exc)
        return None, True
    except (RuntimeError, ValueError, OSError, TimeoutError, KeyError, StopAsyncIteration) as exc:
        _logger.debug("JIT help upstream failure on %s: %s", path, exc)
        return None, True
    return res, False


def _cycles_feature_enabled(meta: dict[str, Any]) -> bool:
    eff_features = meta.get("effective_features")
    if isinstance(eff_features, dict) and eff_features.get("cycles") is False:
        return False
    return meta.get("cycles_enabled") is not False


async def _fetch_project_detail(
    client: KanbanApiClient,
    project: str,
    subject_token: str | None,
    mcp_session_id: str | None,
) -> tuple[dict[str, Any], bool]:
    """Resolve project key and concurrently fetch project metadata and sub-endpoints."""
    encode_path_segment(project, field_name="project", allow_slash=False)
    proj_key = project
    had_error = False

    resolved, resolve_err = await _safe_request(
        client,
        "GET",
        "/api/v1/resolve",
        params={"kind": "project", "ref": project},
        subject_token=subject_token,
        mcp_session_id=mcp_session_id,
    )
    if resolve_err:
        had_error = True
    elif isinstance(resolved, dict) and "key" in resolved:
        proj_key = str(resolved["key"])

    encoded_key = encode_path_segment(proj_key, field_name="project", allow_slash=False)
    paths = (
        f"/api/v1/projects/{encoded_key}",
        f"/api/v1/projects/{encoded_key}/states",
        f"/api/v1/projects/{encoded_key}/priorities",
        f"/api/v1/projects/{encoded_key}/labels",
        f"/api/v1/projects/{encoded_key}/cycles",
        f"/api/v1/projects/{encoded_key}/modules",
    )
    responses = await asyncio.gather(
        *(
            _safe_request(
                client,
                "GET",
                p,
                subject_token=subject_token,
                mcp_session_id=mcp_session_id,
            )
            for p in paths
        )
    )
    meta_raw, _meta_err = responses[0]
    had_error = had_error or any(err for _, err in responses)

    meta: dict[str, Any] = dict(meta_raw) if isinstance(meta_raw, dict) else {}
    modules_enabled = meta.get("modules_enabled", True)
    cycles_enabled = _cycles_feature_enabled(meta)

    states_raw = _extract_list(responses[1][0])
    priorities_raw = _extract_list(responses[2][0])
    labels_raw = _extract_list(responses[3][0])
    cycles_raw = _extract_list(responses[4][0])
    modules_raw = _extract_list(responses[5][0])

    doc: dict[str, Any] = {"project": proj_key}

    states = _extract_names(states_raw) or (
        list(meta["states"]) if isinstance(meta.get("states"), list) else []
    )
    priorities = _extract_names(priorities_raw) or (
        list(meta["priorities"]) if isinstance(meta.get("priorities"), list) else []
    )
    labels = _extract_names(labels_raw) or (
        list(meta["labels"]) if isinstance(meta.get("labels"), list) else []
    )
    cycles: list[Any] = _extract_cycles(cycles_raw) or (
        list(meta["cycles"]) if isinstance(meta.get("cycles"), list) else []
    )
    modules: list[Any] = _extract_cycles(modules_raw) or (
        list(meta["modules"]) if isinstance(meta.get("modules"), list) else []
    )

    if states:
        doc["states"] = states
    if priorities:
        doc["priorities"] = priorities
    if labels:
        doc["labels"] = labels
    if cycles_enabled is not False and cycles:
        doc["cycles"] = cycles
    if modules_enabled is not False and modules:
        doc["modules"] = modules
    if isinstance(meta.get("custom_fields"), list) and meta["custom_fields"]:
        doc["custom_fields"] = list(meta["custom_fields"])
    if isinstance(meta.get("agents"), list) and meta["agents"]:
        doc["agents"] = list(meta["agents"])

    return doc, had_error


async def _fetch_project_summary_entry(
    client: KanbanApiClient,
    proj: dict[str, Any],
    subject_token: str | None,
    mcp_session_id: str | None,
) -> tuple[dict[str, Any], list[str], bool]:
    pkey = str(proj.get("identifier") or proj.get("key") or "")
    pname = str(proj.get("name") or pkey)
    entry: dict[str, Any] = {"key": pkey, "name": pname}
    if not pkey:
        return entry, [], False

    encoded_key = encode_path_segment(pkey, field_name="project", allow_slash=False)
    responses = await asyncio.gather(
        _safe_request(
            client,
            "GET",
            f"/api/v1/projects/{encoded_key}/states",
            subject_token=subject_token,
            mcp_session_id=mcp_session_id,
        ),
        _safe_request(
            client,
            "GET",
            f"/api/v1/projects/{encoded_key}/priorities",
            subject_token=subject_token,
            mcp_session_id=mcp_session_id,
        ),
        _safe_request(
            client,
            "GET",
            f"/api/v1/projects/{encoded_key}/labels",
            subject_token=subject_token,
            mcp_session_id=mcp_session_id,
        ),
        _safe_request(
            client,
            "GET",
            f"/api/v1/projects/{encoded_key}/cycles",
            subject_token=subject_token,
            mcp_session_id=mcp_session_id,
        ),
    )
    had_error = any(err for _, err in responses)
    states = _extract_names(_extract_list(responses[0][0]))
    priorities = _extract_names(_extract_list(responses[1][0]))
    labels = _extract_names(_extract_list(responses[2][0]))
    cycles = _extract_cycles(_extract_list(responses[3][0]), active_only=True)

    if states:
        entry["states"] = states
    if labels:
        entry["labels"] = labels
    if cycles:
        entry["cycles"] = cycles
    return entry, priorities, had_error


async def _fetch_workspace_overview(
    client: KanbanApiClient,
    subject_token: str | None,
    mcp_session_id: str | None,
) -> tuple[dict[str, Any], bool]:
    res, list_err = await _safe_request(
        client,
        "GET",
        "/api/v1/projects",
        params={"limit": "50"},
        subject_token=subject_token,
        mcp_session_id=mcp_session_id,
    )
    if list_err:
        return {}, True

    projects_raw = [p for p in _extract_list(res) if isinstance(p, dict)]
    if len(projects_raw) > _MAX_DETAIL_PROJECTS:
        compact_projects = [
            {
                "key": str(p.get("identifier") or p.get("key") or ""),
                "name": str(p.get("name") or p.get("identifier") or p.get("key") or ""),
            }
            for p in projects_raw
        ]
        return {
            "projects": compact_projects,
            "priorities": list(_DEFAULT_PRIORITIES),
            "hint": "Pass project='<KEY>' for states and labels",
        }, False

    if not projects_raw:
        return {
            "projects": [],
            "priorities": list(_DEFAULT_PRIORITIES),
        }, False

    results = await asyncio.gather(
        *(
            _fetch_project_summary_entry(client, p, subject_token, mcp_session_id)
            for p in projects_raw
        )
    )
    entries = [r[0] for r in results]
    priorities = next((r[1] for r in results if r[1]), list(_DEFAULT_PRIORITIES))
    had_error = any(r[2] for r in results)

    return {
        "projects": entries,
        "priorities": priorities,
    }, had_error


def _populate_project_attributes(doc: dict[str, Any], meta: dict[str, Any]) -> None:
    """Populate live workflow attributes into help document without inventing values."""
    for field in ("states", "priorities", "labels", "cycles"):
        val = meta.get(field)
        if isinstance(val, list) and val:
            doc[field] = val

    modules_enabled = meta.get("modules_enabled", True)
    modules_val = meta.get("modules")
    if modules_enabled is not False and isinstance(modules_val, list) and modules_val:
        doc["modules"] = modules_val

    for opt_field in ("custom_fields", "agents"):
        opt_val = meta.get(opt_field)
        if isinstance(opt_val, list) and opt_val:
            doc[opt_field] = opt_val


def _apply_tool_overlay(
    doc: dict[str, Any],
    tool_name: str,
    params_summary: dict[str, str] | None,
) -> dict[str, Any]:
    out = copy.deepcopy(doc)
    ordered: dict[str, Any] = {
        "tool": tool_name,
        **{k: v for k, v in out.items() if k not in ("tool", "params")},
    }
    params = params_summary or _TOOL_PARAM_DEFAULTS.get(tool_name)
    if params:
        ordered["params"] = copy.deepcopy(params)
    return ordered


async def build_help(  # noqa: PLR0913
    tool_name: str,
    *,
    project: str | None = None,
    client: KanbanApiClient | None = None,
    subject_token: str | None = None,
    mcp_session_id: str | None = None,
    project_metadata: dict[str, Any] | None = None,
    params_summary: dict[str, str] | None = None,
    workspace_scope: str | None = None,
    cache: WorkspaceHelpCache | None = None,
) -> dict[str, Any]:
    """Build live project data and parameter summary dictionary for JIT help."""
    if project:
        encode_path_segment(project, field_name="project", allow_slash=False)

    is_overview = project is None or project.strip().lower() == "help"

    if project_metadata is not None:
        doc: dict[str, Any] = {"project": project or str(project_metadata.get("key") or "KAN")}
        _populate_project_attributes(doc, project_metadata)
        return _apply_tool_overlay(doc, tool_name, params_summary)

    if client is None:
        base: dict[str, Any] = {}
        if not is_overview and project is not None:
            base["project"] = project
        return _apply_tool_overlay(base, tool_name, params_summary)

    active_cache = cache if cache is not None else _DEFAULT_HELP_CACHE
    cache_key: tuple[str, str, str] | None = None
    if subject_token is not None:
        eff_ws = (
            workspace_scope
            or getattr(client, "workspace_scope", None)
            or getattr(client, "workspace_slug", None)
        )
        cache_key = active_cache.make_key(
            eff_ws if isinstance(eff_ws, str) else None,
            None if is_overview else project,
            subject_token,
        )
        cached = active_cache.get(cache_key)
        if cached is not None:
            return _apply_tool_overlay(cached, tool_name, params_summary)

    if is_overview or project is None:
        doc, had_error = await _fetch_workspace_overview(client, subject_token, mcp_session_id)
        if project is not None and project.strip().lower() == "help":
            doc = {"project": project, **doc}
    else:
        doc, had_error = await _fetch_project_detail(client, project, subject_token, mcp_session_id)

    if cache_key is not None and not had_error:
        active_cache.set(cache_key, doc)

    return _apply_tool_overlay(doc, tool_name, params_summary)
