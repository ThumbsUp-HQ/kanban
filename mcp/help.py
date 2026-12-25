# Copyright 2026 Kanban Platform Contributors
"""JIT (Just-In-Time) progressive disclosure help builder (S11.1)."""

from __future__ import annotations

import logging
from typing import TYPE_CHECKING, Any

from mcp.errors import KbMcpError, McpErrorCode
from mcp.internal_client import encode_path_segment

if TYPE_CHECKING:
    from mcp.internal_client import KanbanApiClient

__all__ = [
    "build_help",
]

_logger = logging.getLogger(__name__)

_TOOL_PARAM_DEFAULTS: dict[str, dict[str, str]] = {
    "update_ticket": {"identifier": "KAN-142 | uuid", "description_mode": "append | replace"},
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
    "search_tickets": {"query": "str", "project": "KAN", "lod": "summary | standard | full"},
    "begin_work": {"identifier": "KAN-142 | uuid"},
    "transition_ticket": {"identifier": "KAN-142 | uuid", "to_state": "str"},
    "complete_work": {
        "identifier": "KAN-142 | uuid",
        "summary_markdown": "str",
        "verification_proof": "object",
    },
    "add_comment": {"identifier": "KAN-142 | uuid", "body_markdown": "str", "ack_mentions": "bool"},
    "link_objects": {
        "source": "KAN-142 | uuid",
        "target": "KAN-150 | uuid",
        "link_type": "blocks | blocked_by | relates_to | duplicates | duplicated_by",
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


async def _resolve_live_metadata(
    client: KanbanApiClient,
    project: str,
    subject_token: str | None,
    mcp_session_id: str | None,
) -> tuple[str, dict[str, Any]]:
    """Resolve project key and query live project metadata if available."""
    encode_path_segment(project, field_name="project", allow_slash=False)
    proj_key = project
    meta: dict[str, Any] = {}
    try:
        resolved = await client.request(
            "GET",
            "/api/v1/resolve",
            params={"kind": "project", "ref": project},
            subject_token=subject_token,
            mcp_session_id=mcp_session_id,
        )
        if isinstance(resolved, dict) and "key" in resolved:
            proj_key = str(resolved["key"])
    except KbMcpError as exc:
        if exc.code == McpErrorCode.VALIDATION_FAILED:
            raise
        _logger.debug("Failed to resolve project key for JIT help: %s", exc)
    except (RuntimeError, ValueError, OSError, TimeoutError, KeyError) as exc:
        _logger.debug("Failed to resolve project key for JIT help: %s", exc)

    try:
        encoded_proj_key = encode_path_segment(proj_key, field_name="project", allow_slash=False)
        fetched = await client.request(
            "GET",
            f"/api/v1/projects/{encoded_proj_key}",
            subject_token=subject_token,
            mcp_session_id=mcp_session_id,
        )
        if isinstance(fetched, dict):
            meta = fetched
    except KbMcpError as exc:
        if exc.code == McpErrorCode.VALIDATION_FAILED:
            raise
        _logger.debug("Upstream project metadata unavailable for %s: %s", proj_key, exc)
    except (RuntimeError, ValueError, OSError, TimeoutError, KeyError) as exc:
        _logger.debug("Upstream project metadata unavailable for %s: %s", proj_key, exc)

    return proj_key, meta


def _populate_project_attributes(doc: dict[str, Any], meta: dict[str, Any]) -> None:
    """Populate live workflow attributes into help document without inventing values."""
    for field in ("states", "priorities", "labels", "cycles"):
        if field in meta and meta[field] is not None:
            doc[field] = meta[field]

    modules_enabled = meta.get("modules_enabled", True)
    if modules_enabled is not False and "modules" in meta and meta["modules"] is not None:
        doc["modules"] = meta["modules"]

    doc["custom_fields"] = meta.get("custom_fields", [])
    doc["agents"] = meta.get("agents", [])


async def build_help(  # noqa: PLR0913
    tool_name: str,
    *,
    project: str | None = None,
    client: KanbanApiClient | None = None,
    subject_token: str | None = None,
    mcp_session_id: str | None = None,
    project_metadata: dict[str, Any] | None = None,
    params_summary: dict[str, str] | None = None,
) -> dict[str, Any]:
    """Build live project data and parameter summary dictionary for JIT help."""
    help_doc: dict[str, Any] = {"tool": tool_name}
    meta: dict[str, Any] = {}

    if project:
        encode_path_segment(project, field_name="project", allow_slash=False)

    if project_metadata is not None:
        meta = project_metadata
        help_doc["project"] = project or str(meta.get("key") or "KAN")
    elif project:
        if client is not None:
            proj_key, meta = await _resolve_live_metadata(
                client, project, subject_token, mcp_session_id
            )
            help_doc["project"] = proj_key
        else:
            help_doc["project"] = project

    _populate_project_attributes(help_doc, meta)

    params = params_summary or _TOOL_PARAM_DEFAULTS.get(tool_name)
    if params:
        help_doc["params"] = params

    return help_doc
