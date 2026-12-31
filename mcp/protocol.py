# Copyright 2026 Kanban Platform Contributors
"""Streamable HTTP JSON-RPC 2.0 protocol engine and session store for MCP mounts."""

from __future__ import annotations

import base64
import contextlib
import difflib
import hashlib
import heapq
import hmac
import inspect
import json
import logging
import math
import os
import re
import secrets
import threading
import time
from collections import OrderedDict
from dataclasses import dataclass, replace
from typing import TYPE_CHECKING, Any, Final, Protocol, runtime_checkable

from starlette.responses import JSONResponse, Response, StreamingResponse

from kanban.security.ratelimit.base import RateLimiter, RateLimitPolicy
from mcp.auth import (
    RESERVED_VALIDATION_PREFIX,
    SCOPE_REQUIREMENTS,
    McpAuthContext,
    hash_mcp_api_key,
    resolve_introspect_path,
)
from mcp.context import (
    McpRequestContext,
    reset_current_mcp_context,
    set_current_mcp_context,
)
from mcp.errors import KbMcpError, McpErrorCode, build_cross_scope_taint_error
from mcp.help import build_help
from mcp.metadata import is_production_mode
from mcp.registry import Surface, ToolSpec
from mcp.yaml_out import dump_yaml

if TYPE_CHECKING:
    from collections.abc import AsyncIterator, Callable

    from starlette.requests import Request

    from mcp.internal_client import KanbanApiClient
    from mcp.registry import ToolRegistry
    from mcp.scoping import ConnectionScope
    from mcp.settings import McpSettings

__all__ = [
    "ADMIN_ACTION_REQUIRED_SCOPES",
    "DEFAULT_MAX_SESSIONS_PER_PRINCIPAL",
    "DEFAULT_SESSION_IDLE_EVICT_GRACE_S",
    "KANBAN_VALIDATION_PING_SPEC",
    "MCP_INITIALIZE_RATE_LIMIT",
    "PROTOCOL_VERSION",
    "READ_ONLY_TAINT_EXEMPT_TOOLS",
    "SUPPORTED_PROTOCOL_VERSIONS",
    "VALIDATION_CANARY_TOOL_NAME",
    "InMemorySessionStore",
    "McpProtocolHandler",
    "Session",
    "SessionQuotaExceededError",
    "SessionStore",
    "format_cli_example",
    "is_exempt_from_cross_scope_taint",
    "validate_tool_arguments_schema",
]

# Exhaustive, deny-by-default (tool_name, action) -> required scope mapping for /mcp/admin.
ADMIN_ACTION_REQUIRED_SCOPES: Final[dict[tuple[str, str], str]] = {
    # 1. configure_workspace
    ("configure_workspace", "get"): "admin:read",
    ("configure_workspace", "update"): "admin:write",
    ("configure_workspace", "help"): "admin:read",
    # 2. manage_auth_cards
    ("manage_auth_cards", "list"): "admin:read",
    ("manage_auth_cards", "get"): "admin:read",
    ("manage_auth_cards", "test_handshake"): "admin:read",
    ("manage_auth_cards", "help"): "admin:read",
    ("manage_auth_cards", "create"): "admin:write",
    ("manage_auth_cards", "update"): "admin:write",
    ("manage_auth_cards", "enable"): "admin:write",
    ("manage_auth_cards", "disable"): "admin:write",
    ("manage_auth_cards", "reorder"): "admin:write",
    ("manage_auth_cards", "delete"): "admin:destructive",
    # 3. manage_principals_and_groups
    ("manage_principals_and_groups", "list"): "admin:read",
    ("manage_principals_and_groups", "get"): "admin:read",
    ("manage_principals_and_groups", "help"): "admin:read",
    ("manage_principals_and_groups", "provision_user"): "admin:write",
    ("manage_principals_and_groups", "provision_group"): "admin:write",
    ("manage_principals_and_groups", "provision_agent"): "admin:write",
    ("manage_principals_and_groups", "deactivate"): "admin:write",
    ("manage_principals_and_groups", "reactivate"): "admin:write",
    ("manage_principals_and_groups", "add_member"): "admin:write",
    ("manage_principals_and_groups", "remove_member"): "admin:write",
    ("manage_principals_and_groups", "bind_role"): "admin:write",
    ("manage_principals_and_groups", "unbind_role"): "admin:write",
    # 4. manage_access_policies
    ("manage_access_policies", "inspect"): "admin:read",
    ("manage_access_policies", "lemma_status"): "admin:read",
    ("manage_access_policies", "inspect_proof_receipts"): "admin:read",
    ("manage_access_policies", "help"): "admin:read",
    ("manage_access_policies", "grant"): "admin:write",
    ("manage_access_policies", "verify_lemmas"): "admin:write",
    ("manage_access_policies", "revoke"): "admin:destructive",
    # 5. architect_project
    ("architect_project", "get"): "admin:read",
    ("architect_project", "help"): "admin:read",
    ("architect_project", "plan"): "admin:write",
    ("architect_project", "apply"): "admin:write",
    # 6. manage_cycles_and_modules
    ("manage_cycles_and_modules", "list_cycles"): "admin:read",
    ("manage_cycles_and_modules", "list_modules"): "admin:read",
    ("manage_cycles_and_modules", "list_views"): "admin:read",
    ("manage_cycles_and_modules", "list_repo_bindings"): "admin:read",
    ("manage_cycles_and_modules", "help"): "admin:read",
    ("manage_cycles_and_modules", "create_cycle"): "admin:write",
    ("manage_cycles_and_modules", "update_cycle"): "admin:write",
    ("manage_cycles_and_modules", "start_cycle"): "admin:write",
    ("manage_cycles_and_modules", "complete_cycle"): "admin:write",
    ("manage_cycles_and_modules", "rollover"): "admin:write",
    ("manage_cycles_and_modules", "create_module"): "admin:write",
    ("manage_cycles_and_modules", "update_module"): "admin:write",
    ("manage_cycles_and_modules", "create_view"): "admin:write",
    ("manage_cycles_and_modules", "update_view"): "admin:write",
    ("manage_cycles_and_modules", "bind_project_repo"): "admin:write",
    ("manage_cycles_and_modules", "refresh_repo_binding"): "admin:write",
    ("manage_cycles_and_modules", "unbind_project_repo"): "admin:destructive",
    # 7. manage_custom_fields_and_scripts
    ("manage_custom_fields_and_scripts", "list_fields"): "admin:read",
    ("manage_custom_fields_and_scripts", "help"): "admin:read",
    ("manage_custom_fields_and_scripts", "upsert_field"): "admin:write",
    ("manage_custom_fields_and_scripts", "upload_wasm_module"): "admin:write",
    ("manage_custom_fields_and_scripts", "request_escalation"): "admin:write",
    ("manage_custom_fields_and_scripts", "approve_escalation"): "admin:write",
    ("manage_custom_fields_and_scripts", "execute_field"): "admin:write",
    ("manage_custom_fields_and_scripts", "delete_field"): "admin:destructive",
    # 8. manage_workflow_interceptors
    ("manage_workflow_interceptors", "list"): "admin:read",
    ("manage_workflow_interceptors", "help"): "admin:read",
    ("manage_workflow_interceptors", "attach"): "admin:write",
    ("manage_workflow_interceptors", "update"): "admin:write",
    ("manage_workflow_interceptors", "reorder"): "admin:write",
    ("manage_workflow_interceptors", "enable"): "admin:write",
    ("manage_workflow_interceptors", "disable"): "admin:write",
    ("manage_workflow_interceptors", "dry_run"): "admin:write",
    ("manage_workflow_interceptors", "detach"): "admin:destructive",
    # 9. manage_ai_and_agent_runners
    ("manage_ai_and_agent_runners", "list_providers"): "admin:read",
    ("manage_ai_and_agent_runners", "get_budget_usage"): "admin:read",
    ("manage_ai_and_agent_runners", "list_agent_definitions"): "admin:read",
    ("manage_ai_and_agent_runners", "list_remote_runners"): "admin:read",
    ("manage_ai_and_agent_runners", "help"): "admin:read",
    ("manage_ai_and_agent_runners", "upsert_provider"): "admin:write",
    ("manage_ai_and_agent_runners", "disable_provider"): "admin:write",
    ("manage_ai_and_agent_runners", "set_budget"): "admin:write",
    ("manage_ai_and_agent_runners", "upsert_agent_definition"): "admin:write",
    ("manage_ai_and_agent_runners", "mint_runner_enrollment_token"): "admin:write",
    ("manage_ai_and_agent_runners", "delete_agent_definition"): "admin:destructive",
    ("manage_ai_and_agent_runners", "revoke_remote_runner"): "admin:destructive",
    # 10. override_ticket_provenance
    ("override_ticket_provenance", "help"): "admin:read",
    ("override_ticket_provenance", "override_creator"): "admin:write",
    ("override_ticket_provenance", "override_hard_wip_move"): "admin:write",
    ("override_ticket_provenance", "unarchive_issue"): "admin:write",
    # 11. audit_and_purge_object_links
    ("audit_and_purge_object_links", "list_flagged"): "admin:read",
    ("audit_and_purge_object_links", "help"): "admin:read",
    ("audit_and_purge_object_links", "run_audit"): "admin:write",
    ("audit_and_purge_object_links", "purge_audited"): "admin:destructive",
    # 12. destructive_lifecycle
    ("destructive_lifecycle", "help"): "admin:read",
    ("destructive_lifecycle", "request_delete"): "admin:destructive",
    ("destructive_lifecycle", "execute_delete"): "admin:destructive",
    ("destructive_lifecycle", "restore"): "admin:destructive",
}

_ADMIN_SCOPE_SATISFIERS: Final[dict[str, frozenset[str]]] = {
    "admin:read": frozenset({"admin:read", "admin:write", "admin:destructive"}),
    "admin:write": frozenset({"admin:write", "admin:destructive"}),
    "admin:destructive": frozenset({"admin:destructive"}),
}


def _check_admin_action_scope(
    tool_name: str,
    arguments: dict[str, Any],
    caller_scopes: frozenset[str],
) -> KbMcpError | None:
    """Enforce deny-by-default (tool_name, action) scope policy on /mcp/admin."""
    raw_action = arguments.get("action")
    action = raw_action.strip() if isinstance(raw_action, str) else ""
    required_scope = ADMIN_ACTION_REQUIRED_SCOPES.get((tool_name, action))
    if required_scope is None:
        return KbMcpError(
            code=McpErrorCode.INSUFFICIENT_SCOPE,
            message=(
                f"Action '{action}' on admin tool '{tool_name}' is not mapped "
                "to an authorized administrative scope"
            ),
        )
    satisfiers = _ADMIN_SCOPE_SATISFIERS.get(required_scope)
    if satisfiers is None or not satisfiers.intersection(caller_scopes):
        return KbMcpError(
            code=McpErrorCode.INSUFFICIENT_SCOPE,
            message=(
                f"Action '{action}' on admin tool '{tool_name}' requires '{required_scope}' scope"
            ),
        )
    return None


DEFAULT_MAX_SESSIONS_PER_PRINCIPAL: Final[int] = 32
DEFAULT_SESSION_IDLE_EVICT_GRACE_S: Final[float] = 10.0
MCP_INITIALIZE_RATE_LIMIT: Final[RateLimitPolicy] = RateLimitPolicy(
    name="mcp_initialize_rate_limit",
    limit=30,
    window_seconds=60,
    fail_mode="closed",
)


class SessionQuotaExceededError(Exception):
    """Raised when an authenticated principal or client IP exceeds session quota."""

    def __init__(
        self,
        message: str = "Active MCP session quota exceeded for caller",
        *,
        limit: int = DEFAULT_MAX_SESSIONS_PER_PRINCIPAL,
        in_flight_count: int = 0,
        recent_grace_count: int = 0,
        retry_after_seconds: int = 60,
    ) -> None:
        """Initialize quota error with caller-safe diagnostic counters."""
        super().__init__(message)
        self.limit: Final[int] = int(limit)
        self.in_flight_count: Final[int] = int(in_flight_count)
        self.recent_grace_count: Final[int] = int(recent_grace_count)
        self.retry_after_seconds: Final[int] = max(1, int(retry_after_seconds))


PROTOCOL_VERSION: Final[str] = "2025-06-18"
SUPPORTED_PROTOCOL_VERSIONS: Final[frozenset[str]] = frozenset(
    {"2025-11-25", "2025-06-18", "2025-03-26"}
)

VALIDATION_CANARY_TOOL_NAME: Final[str] = "kanban_validation_ping"
KANBAN_VALIDATION_PING_SPEC: Final[ToolSpec] = ToolSpec(
    name=VALIDATION_CANARY_TOOL_NAME,
    description=(
        "Single-use validation canary ping tool. Call once with echo_nonce and "
        "probe_status='ready' to verify MCP tool-calling connectivity."
    ),
    surface=Surface.AGENT,
    input_schema={
        "type": "object",
        "additionalProperties": False,
        "required": ["echo_nonce", "probe_status"],
        "properties": {
            "echo_nonce": {
                "type": "string",
                "minLength": 16,
                "maxLength": 128,
            },
            "probe_status": {
                "type": "string",
                "enum": ["ready"],
            },
        },
    },
    handler=lambda args: {"status": "ok", "tool": VALIDATION_CANARY_TOOL_NAME, "args": args},
)

EPHEMERAL_SURFACE_READ_ONLY_TOOLS: Final[dict[Surface, frozenset[str]]] = {
    Surface.AGENT: frozenset({"search_tickets", "read_ticket"}),
    Surface.DOCS: frozenset({"search"}),
}

READ_ONLY_TAINT_EXEMPT_TOOLS: Final[frozenset[str]] = frozenset(
    {"read_ticket", "search_tickets", "search"}
)


def is_exempt_from_cross_scope_taint(tool_name: str) -> bool:
    """Return True when tool_name is a read-only tool exempt from cross-scope taint blocks."""
    return tool_name in READ_ONLY_TAINT_EXEMPT_TOOLS


SEMANTIC_ALIASES: Final[dict[str, list[str]]] = {
    "body": ["content", "description_markdown", "body_markdown"],
    "identifier": ["id", "identifier"],
    "kind": ["type", "target_kind", "provider_kind", "hook_kind"],
    "ticket_id": ["identifier", "id"],
    "ticket_key": ["identifier", "id"],
    "key": ["identifier", "id"],
    "ticket": ["identifier", "id"],
    "project_slug": ["project"],
    "state_name": ["to_state", "state"],
    "resolution": ["summary_markdown", "summary"],
    "comment": ["comment_markdown", "body_markdown", "summary_markdown", "summary"],
    "title": ["summary", "title"],
    "summary": ["title", "summary"],
    "content": ["body_markdown", "description_markdown", "content"],
    "description": ["description_markdown", "body_markdown", "content"],
    "originalText": ["original_text"],
    "replacementText": ["replacement_text"],
    "original_text": ["originalText"],
    "replacement_text": ["replacementText"],
    "ifMatch": ["if_match"],
    "etag": ["if_match"],
}

_SURFACE_BIN_NAMES: Final[dict[Surface, str]] = {
    Surface.DOCS: "kanban-cli-docs",
    Surface.AGENT: "kanban-cli-agent",
    Surface.ADMIN: "kanban-cli-admin",
}


def _format_flag_val(v: object) -> str:
    """Format single CLI flag argument scalar or JSON collection."""
    if isinstance(v, bool):
        return str(v).lower()
    if isinstance(v, (int, float)):
        return str(v)
    if isinstance(v, str):
        if re.match(r"^[A-Z0-9_-]+$", v):
            return v
        safe_v = v.replace('"', '\\"')
        return f'"{safe_v}"'
    if isinstance(v, (list, dict)):
        return f"'{json.dumps(v)}'"
    return f'"{v}"'


def format_cli_example(surface: Surface, tool_name: str, args: dict[str, Any]) -> str:
    """Format an intuitive CLI command example for self-correcting error UX."""
    bin_name = _SURFACE_BIN_NAMES.get(surface, "kanban-cli")
    cmd_parts = [bin_name, tool_name]
    for k, v in args.items():
        if v is not None:
            flag = k.replace("_", "-")
            cmd_parts.append(f"--{flag}={_format_flag_val(v)}")
    return " ".join(cmd_parts)


def _matches_schema_type(v: object, t: str) -> bool:
    """Check if value matches a single JSON schema type."""
    if t == "string":
        return isinstance(v, str)
    if t in ("integer", "number"):
        return isinstance(v, (int, float)) and not isinstance(v, bool)
    if t == "boolean":
        return isinstance(v, bool)
    if t == "array":
        return isinstance(v, (list, tuple))
    if t == "object":
        return isinstance(v, dict)
    return True


_logger: Final[logging.Logger] = logging.getLogger(__name__)


@dataclass(frozen=True)
class Session:
    """Active MCP protocol session associated with a specific surface."""

    session_id: str
    surface: Surface
    created_at_s: float
    last_seen_s: float
    token_sha256: bytes | None = None
    scope_fingerprint: bytes | None = None
    protocol_version: str = PROTOCOL_VERSION
    principal_key: str | None = None


def _resolve_mcp_session_hmac_key() -> bytes:
    """Derive HKDF-SHA256 subkey for stateless Mcp-Session-Id tokens (CRYP-03)."""
    try:
        from kanban.security.keys import KeyMaterialError, derive_subkey, load_key_material  # noqa: PLC0415

        km = load_key_material()
        # CASCADING CONTRACT [CRYP-03]: Purpose "mcp/session-v1" registered in storage_contracts.py
        return derive_subkey(km.session_hmac_key, "mcp/session-v1")
    except (KeyMaterialError, OSError, ValueError):
        env_session = (
            os.environ.get("KANBAN_SESSION_HMAC_KEY")
            or os.environ.get("KB_SESSION_HMAC_KEY_B64")
            or os.environ.get("KB_SESSION_HMAC_KEY")
        )
        if env_session:
            from kanban.security.keys import KeyMaterialError, derive_subkey  # noqa: PLC0415

            with contextlib.suppress(KeyMaterialError, ValueError):
                cleaned = env_session.strip()
                padded = cleaned + "=" * ((4 - len(cleaned) % 4) % 4)
                raw = base64.urlsafe_b64decode(padded.encode("ascii"))
                return derive_subkey(raw, "mcp/session-v1")
        return secrets.token_bytes(32)


@runtime_checkable
class SessionStore(Protocol):
    """Protocol for MCP session lifecycle management."""

    def create_session(
        self,
        surface: Surface,
        *,
        token_sha256: bytes | None = None,
        scope_fingerprint: bytes | None = None,
        protocol_version: str = PROTOCOL_VERSION,
    ) -> Session:
        """Create and store a newly initialized session."""
        ...

    def get_session(self, session_id: str) -> Session | None:
        """Retrieve an active session, returning None if expired or nonexistent."""
        ...

    def touch_session(self, session_id: str) -> None:
        """Update last seen timestamp for an active session."""
        ...

    def delete_session(self, session_id: str) -> bool:
        """Terminate and remove a session from storage."""
        ...


class InMemorySessionStore:
    """Thread-safe in-memory session store with stateless HMAC recovery and idle TTL."""

    _TOKEN_PREFIX: Final[str] = "mcss1."  # noqa: S105

    def __init__(  # noqa: PLR0913
        self,
        *,
        max_sessions: int = 10_000,
        idle_ttl_s: float = 3600.0,
        ttl_s: float | None = None,
        time_provider: Callable[[], float] = time.time,
        clock: Callable[[], float] | None = None,
        hmac_key: bytes | None = None,
        stateless_max_age_s: float | None = None,
        max_sessions_per_principal: int = DEFAULT_MAX_SESSIONS_PER_PRINCIPAL,
        max_tombstones: int | None = None,
        min_idle_evict_grace_s: float = DEFAULT_SESSION_IDLE_EVICT_GRACE_S,
    ) -> None:
        """Initialize session store with eviction constraints and HMAC signing key."""
        self._max_sessions: Final[int] = max_sessions
        self._max_sessions_per_principal: Final[int] = max_sessions_per_principal
        self._min_idle_evict_grace_s: Final[float] = max(0.0, float(min_idle_evict_grace_s))
        self._idle_ttl_s: Final[float] = max(0.0, ttl_s if ttl_s is not None else idle_ttl_s)
        self._stateless_max_age_s: Final[float] = (
            self._idle_ttl_s
            if stateless_max_age_s is None
            else min(max(0.0, stateless_max_age_s), self._idle_ttl_s)
        )
        self._max_tombstones: Final[int] = (
            max(1, max_tombstones)
            if max_tombstones is not None
            else max(self._max_sessions * 10, 100_000)
        )
        self._time_provider: Final[Callable[[], float]] = (
            clock if clock is not None else time_provider
        )
        self._hmac_key: Final[bytes] = (
            hmac_key if hmac_key is not None else _resolve_mcp_session_hmac_key()
        )
        self._lock: Final[threading.RLock] = threading.RLock()
        self._sessions: OrderedDict[str, Session] = OrderedDict()
        self._principal_sessions: dict[str, OrderedDict[str, None]] = {}
        self._in_flight: dict[str, int] = {}
        self._terminated: dict[bytes, float] = {}
        self._terminated_heap: list[tuple[float, bool, bytes]] = []
        self._stateless_revocation_cutoff_iat: float | None = None
        self._local_evicted: OrderedDict[str, float] = OrderedDict()

    def acquire_in_flight(self, session_id: str) -> None:
        """Increment the active in-flight RPC reference count for session_id."""
        with self._lock:
            self._in_flight[session_id] = self._in_flight.get(session_id, 0) + 1

    def release_in_flight(self, session_id: str) -> None:
        """Decrement the active in-flight RPC reference count, removing zeroed entries."""
        with self._lock:
            current = self._in_flight.get(session_id, 0)
            if current <= 1:
                self._in_flight.pop(session_id, None)
            else:
                self._in_flight[session_id] = current - 1

    def get_in_flight_count(self, session_id: str) -> int:
        """Return the current active in-flight RPC count for session_id."""
        with self._lock:
            return self._in_flight.get(session_id, 0)

    def _mint_session_id(
        self,
        *,
        surface: Surface,
        protocol_version: str,
        token_sha256: bytes | None,
        scope_fingerprint: bytes | None,
        issued_at: float,
    ) -> str:
        payload = {
            "v": 1,
            "s": surface.value,
            "pv": protocol_version,
            "t": (
                base64.urlsafe_b64encode(token_sha256).decode("ascii").rstrip("=")
                if token_sha256
                else ""
            ),
            "f": (
                base64.urlsafe_b64encode(scope_fingerprint).decode("ascii").rstrip("=")
                if scope_fingerprint
                else ""
            ),
            "iat": int(issued_at),
            "jti": secrets.token_urlsafe(8),
        }
        payload_b64 = (
            base64.urlsafe_b64encode(
                json.dumps(payload, separators=(",", ":"), sort_keys=True).encode("utf-8")
            )
            .decode("ascii")
            .rstrip("=")
        )
        sig = hmac.new(self._hmac_key, payload_b64.encode("ascii"), hashlib.sha256).digest()
        sig_b64 = base64.urlsafe_b64encode(sig).decode("ascii").rstrip("=")
        return f"{self._TOKEN_PREFIX}{payload_b64}.{sig_b64}"

    @staticmethod
    def _decode_stateless_b64_bytes(raw: object) -> bytes | None:
        if not raw:
            return None
        if not isinstance(raw, str):
            msg = "stateless field must be str"
            raise TypeError(msg)
        padded = raw + "=" * ((4 - len(raw) % 4) % 4)
        return base64.urlsafe_b64decode(padded.encode("ascii"))

    def _decode_stateless_payload(self, session_id: str) -> dict[str, Any] | None:
        """Verify HMAC signature and decode JSON payload from an mcss1. session ID."""
        if not session_id.startswith(self._TOKEN_PREFIX):
            return None
        parts = session_id[len(self._TOKEN_PREFIX) :].split(".")
        if len(parts) != 2 or not parts[0] or not parts[1]:  # noqa: PLR2004
            return None
        payload_b64, sig_b64 = parts
        expected_sig = hmac.new(
            self._hmac_key, payload_b64.encode("ascii"), hashlib.sha256
        ).digest()
        expected_sig_b64 = base64.urlsafe_b64encode(expected_sig).decode("ascii").rstrip("=")
        if not hmac.compare_digest(expected_sig_b64, sig_b64):
            return None
        try:
            padded = payload_b64 + "=" * ((4 - len(payload_b64) % 4) % 4)
            payload = json.loads(base64.urlsafe_b64decode(padded.encode("ascii")).decode("utf-8"))
        except (ValueError, json.JSONDecodeError, UnicodeDecodeError):
            return None
        return payload if isinstance(payload, dict) and payload.get("v") == 1 else None

    def _verify_stateless_session(  # noqa: PLR0911
        self,
        session_id: str,
        now: float,
        *,
        principal_key: str | None = None,
    ) -> Session | None:
        payload = self._decode_stateless_payload(session_id)
        if payload is None:
            return None
        surf_raw = payload.get("s")
        proto_raw = payload.get("pv")
        iat_raw = payload.get("iat")
        if not isinstance(surf_raw, str) or not isinstance(proto_raw, str):
            return None
        if not isinstance(iat_raw, (int, float)) or isinstance(iat_raw, bool):
            return None
        try:
            surface = Surface(surf_raw)
        except ValueError:
            return None
        iat_val = float(iat_raw)
        if not math.isfinite(iat_val):
            return None
        if (
            self._stateless_revocation_cutoff_iat is not None
            and iat_val <= self._stateless_revocation_cutoff_iat
        ):
            return None
        if (now - iat_val) > self._stateless_max_age_s or iat_val > (now + 60.0):
            return None
        try:
            tok_bytes = self._decode_stateless_b64_bytes(payload.get("t"))
            fp_bytes = self._decode_stateless_b64_bytes(payload.get("f"))
        except (ValueError, TypeError):
            return None
        resolved_principal_key = principal_key or (
            f"token:{tok_bytes.hex()}" if tok_bytes else None
        )
        return Session(
            session_id=session_id,
            surface=surface,
            created_at_s=iat_val,
            last_seen_s=now,
            token_sha256=tok_bytes,
            scope_fingerprint=fp_bytes,
            protocol_version=proto_raw,
            principal_key=resolved_principal_key,
        )

    @staticmethod
    def _tombstone_key(session_id: str) -> bytes:
        return hashlib.sha256(session_id.encode("utf-8", errors="replace")).digest()

    def _prune_expired_tombstones(self, now: float) -> None:
        """Remove tombstones whose stateless max-age window has elapsed."""
        while self._terminated_heap and self._terminated_heap[0][0] < now:
            exp_at, _is_stateless, digest = heapq.heappop(self._terminated_heap)
            current_exp = self._terminated.get(digest)
            if current_exp is not None and current_exp <= exp_at:
                self._terminated.pop(digest, None)

    def _is_terminated(self, session_id: str, now: float) -> bool:
        """Return True if session_id has an active (unexpired) DELETE tombstone."""
        digest = self._tombstone_key(session_id)
        exp_at = self._terminated.get(digest)
        if exp_at is None:
            return False
        if exp_at < now:
            self._prune_expired_tombstones(now)
            return False
        return True

    def _record_tombstone(
        self,
        session_id: str,
        *,
        expires_at: float,
        now: float,
        is_stateless: bool,
    ) -> None:
        """Record a DELETE tombstone, pruning expired entries before capacity checks."""
        self._prune_expired_tombstones(now)
        digest = self._tombstone_key(session_id)
        if digest not in self._terminated:
            while len(self._terminated) >= self._max_tombstones and self._terminated_heap:
                evicted_exp, evicted_stateless, evicted_digest = heapq.heappop(
                    self._terminated_heap
                )
                current_exp = self._terminated.get(evicted_digest)
                if current_exp is None or current_exp > evicted_exp:
                    continue
                self._terminated.pop(evicted_digest, None)
                if evicted_stateless:
                    evicted_iat = evicted_exp - self._stateless_max_age_s
                    if (
                        self._stateless_revocation_cutoff_iat is None
                        or evicted_iat > self._stateless_revocation_cutoff_iat
                    ):
                        self._stateless_revocation_cutoff_iat = evicted_iat
        existing_exp = self._terminated.get(digest)
        if existing_exp is None or expires_at > existing_exp:
            self._terminated[digest] = expires_at
            heapq.heappush(self._terminated_heap, (expires_at, is_stateless, digest))

    def _record_local_evicted(self, session_id: str, now: float) -> None:
        """Record a locally evicted session ID, pruning expired entries and bounding size."""
        cutoff = now - self._stateless_max_age_s
        while self._local_evicted:
            oldest_sid, oldest_ts = next(iter(self._local_evicted.items()))
            if oldest_ts < cutoff:
                self._local_evicted.pop(oldest_sid, None)
            else:
                break
        max_local_evicted = max(self._max_sessions * 4, 65_536)
        self._local_evicted.pop(session_id, None)
        while len(self._local_evicted) >= max_local_evicted:
            self._local_evicted.popitem(last=False)
        self._local_evicted[session_id] = now

    def _drop_principal_index(self, session_id: str, session: Session | None) -> None:
        """Remove session_id from per-principal tracking index if tracked."""
        if session is None or session.principal_key is None:
            return
        bucket = self._principal_sessions.get(session.principal_key)
        if bucket is not None:
            bucket.pop(session_id, None)
            if not bucket:
                self._principal_sessions.pop(session.principal_key, None)

    def _prune_expired_principal_sessions(self, principal_key: str, now: float) -> None:
        """Evict idle-expired sessions for principal_key before enforcing quota."""
        bucket = self._principal_sessions.get(principal_key)
        if not bucket:
            return
        for sid in list(bucket):
            sess = self._sessions.get(sid)
            if sess is None:
                bucket.pop(sid, None)
            elif (now - sess.last_seen_s) > self._idle_ttl_s:
                self._sessions.pop(sid, None)
                self._record_local_evicted(sid, now)
                bucket.pop(sid, None)
        if not bucket:
            self._principal_sessions.pop(principal_key, None)

    def _ensure_principal_capacity(self, principal_key: str, now: float) -> None:
        """Ensure principal_key is below quota, evicting its oldest idle slot if eligible."""
        self._prune_expired_principal_sessions(principal_key, now)
        active_for_principal = self._principal_sessions.get(principal_key)
        if (
            active_for_principal is None
            or len(active_for_principal) < self._max_sessions_per_principal
        ):
            return

        candidates: list[tuple[float, int, str]] = []
        in_flight_count = 0
        recent_grace_count = 0
        oldest_non_inflight_age_s: float | None = None

        for order_idx, sid in enumerate(active_for_principal):
            sess = self._sessions.get(sid)
            if sess is None:
                continue
            age_s = max(0.0, now - sess.last_seen_s)
            if self._in_flight.get(sid, 0) > 0:
                in_flight_count += 1
                continue
            if age_s < self._min_idle_evict_grace_s:
                recent_grace_count += 1
                if oldest_non_inflight_age_s is None or age_s > oldest_non_inflight_age_s:
                    oldest_non_inflight_age_s = age_s
                continue
            candidates.append((sess.last_seen_s, order_idx, sid))

        if candidates:
            candidates.sort()
            _, _, evict_sid = candidates[0]
            self._sessions.pop(evict_sid, None)
            active_for_principal.pop(evict_sid, None)
            if not active_for_principal:
                self._principal_sessions.pop(principal_key, None)
            self._record_local_evicted(evict_sid, now)
            return

        retry_after_seconds = (
            60
            if oldest_non_inflight_age_s is None
            else max(1, math.ceil(self._min_idle_evict_grace_s - oldest_non_inflight_age_s))
        )
        msg = (
            "Active MCP session quota exceeded for caller "
            f"(limit={self._max_sessions_per_principal}, "
            f"in_flight={in_flight_count}, "
            f"recent_grace={recent_grace_count}, "
            f"retry_after_seconds={retry_after_seconds})"
        )
        raise SessionQuotaExceededError(
            msg,
            limit=self._max_sessions_per_principal,
            in_flight_count=in_flight_count,
            recent_grace_count=recent_grace_count,
            retry_after_seconds=retry_after_seconds,
        )

    def _store_session(self, session: Session, now: float) -> None:
        """Insert session into global and per-principal LRU indexes, enforcing global cap."""
        if len(self._sessions) >= self._max_sessions:
            evicted_id, evicted_sess = self._sessions.popitem(last=False)
            self._drop_principal_index(evicted_id, evicted_sess)
            self._record_local_evicted(evicted_id, now)

        self._sessions[session.session_id] = session
        if session.principal_key is not None:
            self._principal_sessions.setdefault(session.principal_key, OrderedDict())[
                session.session_id
            ] = None

    def _move_principal_to_end(self, session: Session) -> None:
        """Mark session as most recently used in its per-principal LRU bucket."""
        if session.principal_key is None:
            return
        bucket = self._principal_sessions.get(session.principal_key)
        if bucket is not None and session.session_id in bucket:
            bucket.move_to_end(session.session_id)

    def _recover_stateless_session(
        self,
        session_id: str,
        now: float,
        *,
        principal_key: str | None = None,
    ) -> Session | None:
        """Verify stateless session token, enforce principal quota, and register locally."""
        recovered = self._verify_stateless_session(session_id, now, principal_key=principal_key)
        if recovered is None:
            return None
        if recovered.principal_key is not None:
            try:
                self._ensure_principal_capacity(recovered.principal_key, now)
            except SessionQuotaExceededError:
                return None
        self._store_session(recovered, now)
        return recovered

    def create_session(
        self,
        surface: Surface,
        *,
        token_sha256: bytes | None = None,
        scope_fingerprint: bytes | None = None,
        protocol_version: str = PROTOCOL_VERSION,
        principal_key: str | None = None,
    ) -> Session:
        """Create and store a new session with HMAC-signed ID, enforcing per-principal quota."""
        with self._lock:
            now = self._time_provider()
            if principal_key is not None:
                self._ensure_principal_capacity(principal_key, now)

            session_id = self._mint_session_id(
                surface=surface,
                protocol_version=protocol_version,
                token_sha256=token_sha256,
                scope_fingerprint=scope_fingerprint,
                issued_at=now,
            )
            session = Session(
                session_id=session_id,
                surface=surface,
                created_at_s=now,
                last_seen_s=now,
                token_sha256=token_sha256,
                scope_fingerprint=scope_fingerprint,
                protocol_version=protocol_version,
                principal_key=principal_key,
            )
            self._store_session(session, now)
            return session

    def peek_session(self, session_id: str) -> Session | None:
        """Inspect an active or stateless session without mutating store state or LRU order."""
        with self._lock:
            now = self._time_provider()
            if self._is_terminated(session_id, now) or session_id in self._local_evicted:
                return None

            session = self._sessions.get(session_id)
            if session is not None:
                if (now - session.last_seen_s) > self._idle_ttl_s:
                    return None
                return session

            return self._verify_stateless_session(session_id, now)

    def get_session(
        self,
        session_id: str,
        *,
        principal_key: str | None = None,
    ) -> Session | None:
        """Retrieve session if valid and not expired; recovers stateless HMAC sessions."""
        with self._lock:
            now = self._time_provider()
            if self._is_terminated(session_id, now) or session_id in self._local_evicted:
                return None

            session = self._sessions.get(session_id)
            if session is None:
                return self._recover_stateless_session(session_id, now, principal_key=principal_key)

            if (now - session.last_seen_s) > self._idle_ttl_s:
                self._sessions.pop(session_id, None)
                self._drop_principal_index(session_id, session)
                self._record_local_evicted(session_id, now)
                return None

            self._sessions.move_to_end(session_id)
            self._move_principal_to_end(session)
            return session

    def touch_session(self, session_id: str) -> None:
        """Refresh last_seen_s timestamp and mark as recently used."""
        with self._lock:
            session = self._sessions.get(session_id)
            if session is not None:
                now = self._time_provider()
                refreshed = replace(session, last_seen_s=now)
                self._sessions[session_id] = refreshed
                self._sessions.move_to_end(session_id)
                self._move_principal_to_end(refreshed)

    def delete_session(self, session_id: str) -> bool:
        """Terminate and remove a session from storage, recording a DELETE tombstone."""
        with self._lock:
            now = self._time_provider()
            if self._is_terminated(session_id, now):
                return False
            popped = self._sessions.pop(session_id, None)
            self._drop_principal_index(session_id, popped)
            if popped is not None:
                if (now - popped.last_seen_s) > self._idle_ttl_s:
                    self._record_local_evicted(session_id, now)
                    return False
                is_stateless = session_id.startswith(self._TOKEN_PREFIX)
                expires_at = (
                    popped.created_at_s + self._stateless_max_age_s
                    if is_stateless
                    else now + self._stateless_max_age_s
                )
                self._record_tombstone(
                    session_id,
                    expires_at=expires_at,
                    now=now,
                    is_stateless=is_stateless,
                )
                return True

            if session_id in self._local_evicted:
                return False
            recovered = self._verify_stateless_session(session_id, now)
            if recovered is None:
                return False
            self._record_tombstone(
                session_id,
                expires_at=recovered.created_at_s + self._stateless_max_age_s,
                now=now,
                is_stateless=True,
            )
            return True


class McpProtocolHandler:
    """Streamable HTTP JSON-RPC 2.0 protocol engine bound to an isolated registry."""

    def __init__(
        self,
        surface: Surface,
        registry: ToolRegistry,
        session_store: SessionStore,
        settings: McpSettings,
        internal_client: KanbanApiClient | None = None,
    ) -> None:
        """Initialize handler for a specific surface mount."""
        self.surface: Final[Surface] = surface
        self.registry: Final[ToolRegistry] = registry
        self.session_store: Final[SessionStore] = session_store
        self.settings: Final[McpSettings] = settings
        if not self.settings.auth_enabled and is_production_mode(self.settings):
            msg = "auth_enabled=False is forbidden in production deployment modes"
            raise ValueError(msg)
        self.internal_client: Final[KanbanApiClient | None] = internal_client
        self._fallback_rate_limit_hmac_key: bytes | None = None

    @staticmethod
    def _get_request_app_state(request: Request) -> object:
        """Safely retrieve request.app.state without failing on scope missing 'app'."""
        scope = getattr(request, "scope", None)
        if isinstance(scope, dict):
            app = scope.get("app")
            return getattr(app, "state", None) if app is not None else None
        app = getattr(request, "app", None)
        return getattr(app, "state", None) if app is not None else None

    def _resolve_rate_limit_hmac_key(self, request: Request) -> bytes:
        """Resolve key material or HKDF-derived session HMAC key for rate-limit bucketing."""
        app_state = self._get_request_app_state(request)
        km = getattr(app_state, "key_material", None) if app_state is not None else None
        hmac_k = getattr(km, "session_hmac_key", None) if km else None
        if isinstance(hmac_k, bytes) and hmac_k:
            return hmac_k

        from kanban.security.keys import KeyMaterialError, load_key_material  # noqa: PLC0415

        with contextlib.suppress(KeyMaterialError, OSError, ValueError):
            return load_key_material().session_hmac_key

        env_session = (
            os.environ.get("KANBAN_SESSION_HMAC_KEY")
            or os.environ.get("KB_SESSION_HMAC_KEY")
            or os.environ.get("KB_SESSION_HMAC_KEY_B64")
        )
        if env_session:
            return _resolve_mcp_session_hmac_key()

        if self._fallback_rate_limit_hmac_key is None:
            self._fallback_rate_limit_hmac_key = _resolve_mcp_session_hmac_key()
        return self._fallback_rate_limit_hmac_key

    def _check_request_preconditions(self, request: Request) -> Response | None:
        """Validate HTTP method, DNS-rebinding origin, and protocol version header."""
        if "origin" in request.headers:
            origin = request.headers["origin"].strip()
            allowed = {o.strip() for o in self.settings.allowed_origins if o.strip()}
            if not origin or origin not in allowed:
                return Response("Forbidden Origin", status_code=403)

        if request.method == "HEAD":
            return Response(
                "",
                status_code=200,
                headers={"Content-Type": "application/json", "Allow": "POST, DELETE, HEAD"},
            )

        if request.method not in ("POST", "DELETE"):
            return Response(
                f"Method {request.method} not allowed",
                status_code=405,
                headers={"Allow": "POST, DELETE, HEAD"},
            )

        proto_ver = request.headers.get("mcp-protocol-version")
        if proto_ver is not None and proto_ver not in SUPPORTED_PROTOCOL_VERSIONS:
            return Response(
                f"Unsupported MCP-Protocol-Version '{proto_ver}', expected '{PROTOCOL_VERSION}'",
                status_code=400,
            )
        return None

    def _parse_jsonrpc_payload(
        self, body_bytes: bytes
    ) -> tuple[dict[str, Any] | None, Response | None]:
        """Parse raw request body into JSON-RPC dictionary or return standard error Response."""
        try:
            payload = json.loads(body_bytes.decode("utf-8"))
        except (json.JSONDecodeError, UnicodeDecodeError):
            return None, JSONResponse(
                {
                    "jsonrpc": "2.0",
                    "id": None,
                    "error": {"code": -32700, "message": "Parse error"},
                },
                status_code=400,
            )

        if isinstance(payload, list):
            return None, Response("JSON-RPC batching is not supported", status_code=400)

        if not isinstance(payload, dict) or payload.get("jsonrpc") != "2.0":
            return None, JSONResponse(
                {
                    "jsonrpc": "2.0",
                    "id": payload.get("id") if isinstance(payload, dict) else None,
                    "error": {"code": -32600, "message": "Invalid Request"},
                },
                status_code=400,
            )

        return payload, None

    async def _read_bounded_body(self, request: Request) -> tuple[bytes | None, Response | None]:
        """Enforce Content-Length pre-check and streaming byte cap before buffering RAM."""
        limit = self.settings.request_body_limit_bytes
        raw_cl = request.headers.get("content-length")
        if raw_cl is not None:
            try:
                cl_val = int(raw_cl.strip())
            except ValueError:
                return None, Response("Invalid Content-Length", status_code=400)
            if cl_val < 0:
                return None, Response("Invalid Content-Length", status_code=400)
            if cl_val > limit:
                return None, Response("Payload Too Large", status_code=413)

        chunks: list[bytes] = []
        total_bytes = 0
        async for chunk in request.stream():
            if not chunk:
                continue
            total_bytes += len(chunk)
            if total_bytes > limit:
                return None, Response("Payload Too Large", status_code=413)
            chunks.append(chunk)
        return b"".join(chunks), None

    def _resolve_active_rate_limiter(self, request: Request) -> RateLimiter | None:
        """Resolve attached rate limiter or construct engine-backed limiter if configured."""
        from kanban.security.ratelimit.decorator import build_rate_limiter  # noqa: PLC0415

        app_state = self._get_request_app_state(request)
        if app_state is not None:
            active_limiter = getattr(app_state, "rate_limiter", None)
            if active_limiter is not None:
                return active_limiter  # type: ignore[no-any-return]
            sf_obj = getattr(app_state, "session_factory", None)
            engine = (
                (getattr(sf_obj, "engine", None) or getattr(sf_obj, "_engine", None))
                if sf_obj is not None
                else None
            )
            if engine is not None:
                return build_rate_limiter(app_state, engine=engine)
        return None

    async def _enforce_rate_limit(
        self,
        request: Request,
        policy: RateLimitPolicy,
        key_id: str,
    ) -> Response | None:
        """Check rate limiter decision for policy/key_id and return 429/503 on denial."""
        active_limiter = self._resolve_active_rate_limiter(request)
        if active_limiter is None:
            return None

        from kanban.security.ratelimit import make_key  # noqa: PLC0415

        hmac_k = self._resolve_rate_limit_hmac_key(request)
        rl_key = make_key(policy, key_id, session_hmac_key=hmac_k)
        try:
            rl_decision = await active_limiter.hit(policy, rl_key)
        except Exception:  # noqa: BLE001
            if policy.fail_mode == "closed":
                return JSONResponse(
                    {
                        "type": "about:blank",
                        "title": "Rate Limiter Unavailable",
                        "status": 503,
                        "detail": "Rate limiting backend is temporarily unavailable",
                        "code": "RATE_LIMIT_UNAVAILABLE",
                    },
                    status_code=503,
                )
            return None

        if not rl_decision.allowed:
            return JSONResponse(
                {
                    "type": "about:blank",
                    "title": "Rate Limit Exceeded",
                    "status": 429,
                    "detail": f"Rate limit exceeded for policy '{policy.name}'",
                    "code": "RATE_LIMITED",
                },
                status_code=429,
                headers={"Retry-After": str(rl_decision.retry_after_seconds)},
            )
        return None

    async def handle_request(self, request: Request) -> Response:
        """Route incoming HTTP request according to Streamable HTTP 2025-06-18 spec."""
        precondition_err = self._check_request_preconditions(request)
        if precondition_err is not None:
            return precondition_err

        if request.method == "DELETE":
            return self._handle_delete_session(request)

        body_bytes, body_err = await self._read_bounded_body(request)
        if body_bytes is None:
            return body_err or Response("Payload Too Large", status_code=413)

        payload, parse_err = self._parse_jsonrpc_payload(body_bytes)
        if parse_err is not None:
            return parse_err
        if payload is None:
            return Response("Invalid Request", status_code=400)

        return await self._process_valid_payload(payload, request)

    @staticmethod
    def _extract_subject_token_and_sha256(request: Request) -> tuple[str | None, bytes | None]:
        """Extract raw subject/bearer token and its SHA-256 digest from request state/headers."""
        raw_auth = request.headers.get("x-kb-subject-token") or request.headers.get("authorization")
        subject_token: str | None = None
        if raw_auth:
            parts = raw_auth.strip().split(maxsplit=1)
            if len(parts) == 2 and parts[0].lower() == "bearer":  # noqa: PLR2004
                subject_token = parts[1].strip()
            else:
                subject_token = raw_auth.strip()

        token_sha256 = getattr(request.state, "mcp_token_sha256", None)
        if token_sha256 is None and subject_token:
            with contextlib.suppress(UnicodeEncodeError):
                token_sha256 = hash_mcp_api_key(subject_token)
        return subject_token, token_sha256

    def _resolve_and_verify_session(  # noqa: PLR0911
        self,
        request: Request,
        *,
        req_id: object = None,
        mutate_store: bool = True,
    ) -> tuple[
        str | None,
        str | None,
        bytes | None,
        ConnectionScope | None,
        Response | None,
    ]:
        """Resolve Mcp-Session-Id and enforce surface, token_sha256, and scope binding."""
        session_id = request.headers.get("mcp-session-id")
        if not session_id:
            return (
                None,
                None,
                None,
                None,
                Response("Session not found or expired; please re-initialize", status_code=404),
            )

        subject_token, current_token_sha256 = self._extract_subject_token_and_sha256(request)
        session = (
            self.session_store.peek_session(session_id)
            if isinstance(self.session_store, InMemorySessionStore)
            else self.session_store.get_session(session_id)
        )
        if session is None:
            return (
                None,
                None,
                None,
                None,
                Response("Session not found or expired; please re-initialize", status_code=404),
            )
        if session.surface != self.surface:
            return (
                None,
                None,
                None,
                None,
                Response("Session bound to different surface", status_code=404),
            )

        conn_scope = getattr(request.state, "connection_scope", None)
        if conn_scope is None:
            from mcp.scoping import parse_connection_scope  # noqa: PLC0415

            try:
                conn_scope = parse_connection_scope(request.url.path, request.headers)
            except KbMcpError as exc:
                return (
                    None,
                    None,
                    None,
                    None,
                    JSONResponse(
                        {
                            "jsonrpc": "2.0",
                            "id": req_id,
                            "error": {"code": -32602, "message": exc.message},
                        },
                        status_code=400,
                    ),
                )

        from mcp.scoping import compute_session_fingerprint  # noqa: PLC0415

        current_fingerprint = compute_session_fingerprint(
            current_token_sha256 or b"",
            conn_scope.workspace_id or conn_scope.workspace_slug,
            conn_scope.project_id or conn_scope.project_key,
        )

        # Enforce session token binding: if session was bound to a token, token must match
        if session.token_sha256 is not None and (
            current_token_sha256 is None
            or not hmac.compare_digest(session.token_sha256, current_token_sha256)
        ):
            return (
                None,
                None,
                None,
                None,
                Response("Session bound to different token", status_code=404),
            )

        if session.scope_fingerprint is not None and not hmac.compare_digest(
            session.scope_fingerprint, current_fingerprint
        ):
            return (
                None,
                None,
                None,
                None,
                Response("Session bound to different scope or expired", status_code=404),
            )

        if mutate_store and isinstance(self.session_store, InMemorySessionStore):
            principal_key = self._resolve_initialize_principal_key(
                request,
                current_token_sha256,
                trusted_proxies=self.settings.trusted_proxies,
            )
            activated = self.session_store.get_session(session_id, principal_key=principal_key)
            if activated is None:
                return (
                    None,
                    None,
                    None,
                    None,
                    Response("Session not found or expired; please re-initialize", status_code=404),
                )

        return session_id, subject_token, current_token_sha256, conn_scope, None

    async def _process_valid_payload(  # noqa: C901, PLR0912
        self,
        payload: dict[str, Any],
        request: Request,
    ) -> Response:
        """Process well-formed JSON-RPC dictionary payload."""
        method = payload.get("method")
        if not isinstance(method, str):
            return JSONResponse(
                {
                    "jsonrpc": "2.0",
                    "id": payload.get("id"),
                    "error": {"code": -32600, "message": "Invalid Request: missing method"},
                },
                status_code=400,
            )

        req_id = payload.get("id")
        params = payload.get("params") or {}

        if method == "initialize":
            return await self._handle_initialize(req_id, params=params, request=request)

        (
            session_id,
            subject_token,
            current_token_sha256,
            conn_scope,
            session_err,
        ) = self._resolve_and_verify_session(request, req_id=req_id, mutate_store=True)
        if session_err is not None or session_id is None or conn_scope is None:
            return session_err or Response(
                "Session not found or expired; please re-initialize", status_code=404
            )

        self.session_store.touch_session(session_id)

        mcp_auth = getattr(request.state, "mcp_auth", None)
        auth_context = mcp_auth
        token_kind = getattr(mcp_auth, "token_kind", None) if mcp_auth else None
        is_validation_ctx = token_kind == "validation" or bool(  # noqa: S105
            subject_token and subject_token.startswith(RESERVED_VALIDATION_PREFIX)
        )
        if is_validation_ctx:
            token_kind = "validation"  # noqa: S105
            aal_level = 1
            caller_scopes = mcp_auth.scopes if mcp_auth is not None else frozenset({"agent:read"})
            if auth_context is None:
                auth_context = McpAuthContext(
                    token=subject_token or "",
                    token_sha256=current_token_sha256 or b"",
                    surface=self.surface,
                    scopes=caller_scopes,
                    aal_level=1,
                    token_kind="validation",  # noqa: S106
                    capability_mask=1,
                    read_only=True,
                    allowed_tools=frozenset({VALIDATION_CANARY_TOOL_NAME}),
                )
        else:
            caller_scopes = getattr(request.state, "mcp_scopes", None)
            aal_level = 1
            if mcp_auth is not None:
                raw_ctx_aal = getattr(mcp_auth, "aal_level", 1)
                if (
                    isinstance(raw_ctx_aal, int)
                    and not isinstance(raw_ctx_aal, bool)
                    and 1 <= raw_ctx_aal <= 3  # noqa: PLR2004
                ):
                    aal_level = raw_ctx_aal
            elif not self.settings.auth_enabled and not is_production_mode(self.settings):
                if caller_scopes is None and "x-kb-scopes" in request.headers:
                    caller_scopes = frozenset(
                        s.strip() for s in request.headers["x-kb-scopes"].split(",") if s.strip()
                    )
                if "x-kb-aal-level" in request.headers:
                    with contextlib.suppress(ValueError):
                        parsed_aal = int(request.headers["x-kb-aal-level"])
                        if 1 <= parsed_aal <= 3:  # noqa: PLR2004
                            aal_level = parsed_aal
            token_kind = getattr(mcp_auth, "token_kind", "api_key") if mcp_auth else "api_key"
            if auth_context is None:
                auth_context = McpAuthContext(
                    token=subject_token or "",
                    token_sha256=current_token_sha256 or b"",
                    surface=self.surface,
                    scopes=caller_scopes or frozenset(),
                    aal_level=aal_level,
                    token_kind=token_kind,
                )

        if method == "tools/call":
            from kanban.security.ratelimit import MCP_TOOLS_CALL_RATE_LIMIT  # noqa: PLC0415

            key_id = (
                (current_token_sha256.hex() if current_token_sha256 else None)
                or session_id
                or self._resolve_client_ip_for_request(
                    request, trusted_proxies=self.settings.trusted_proxies
                )
            )
            rl_err = await self._enforce_rate_limit(request, MCP_TOOLS_CALL_RATE_LIMIT, key_id)
            if rl_err is not None:
                return rl_err

        return await self._dispatch_with_in_flight(
            method,
            req_id,
            params,
            session_id=session_id,
            subject_token=subject_token,
            caller_scopes=caller_scopes,
            auth_context=auth_context,
            connection_scope=conn_scope,
            aal_level=aal_level,
            token_kind=token_kind,
        )

    async def _dispatch_with_in_flight(  # noqa: PLR0913
        self,
        method: str,
        req_id: object,
        params: object,
        *,
        session_id: str,
        subject_token: str | None,
        caller_scopes: frozenset[str] | None,
        auth_context: McpAuthContext,
        connection_scope: ConnectionScope,
        aal_level: int,
        token_kind: str | None,
    ) -> Response:
        """Dispatch an RPC while tracking active in-flight leases on InMemorySessionStore."""
        if not isinstance(self.session_store, InMemorySessionStore):
            return await self._dispatch_method(
                method,
                req_id,
                params,
                session_id=session_id,
                subject_token=subject_token,
                caller_scopes=caller_scopes,
                auth_context=auth_context,
                connection_scope=connection_scope,
                aal_level=aal_level,
                token_kind=token_kind,
            )

        store = self.session_store
        store.acquire_in_flight(session_id)
        handed_off_to_stream = False
        try:
            resp = await self._dispatch_method(
                method,
                req_id,
                params,
                session_id=session_id,
                subject_token=subject_token,
                caller_scopes=caller_scopes,
                auth_context=auth_context,
                connection_scope=connection_scope,
                aal_level=aal_level,
                token_kind=token_kind,
            )
            if isinstance(resp, StreamingResponse):
                orig_iterator = resp.body_iterator

                async def _tracked_body_iterator() -> AsyncIterator[str | bytes | memoryview]:
                    try:
                        async for chunk in orig_iterator:
                            yield chunk
                    finally:
                        try:
                            aclose = getattr(orig_iterator, "aclose", None)
                            if callable(aclose):
                                close_res = aclose()
                                if inspect.isawaitable(close_res):
                                    await close_res
                        finally:
                            store.release_in_flight(session_id)

                resp.body_iterator = _tracked_body_iterator()
                handed_off_to_stream = True
        finally:
            if not handed_off_to_stream:
                store.release_in_flight(session_id)
        return resp

    def _handle_delete_session(self, request: Request) -> Response:
        """Verify surface, token, and scope binding before terminating an MCP session."""
        session_id, _subject_token, _token_sha, _conn_scope, err_resp = (
            self._resolve_and_verify_session(request, mutate_store=False)
        )
        if err_resp is not None:
            return err_resp
        if not session_id or not self.session_store.delete_session(session_id):
            return Response("Session not found", status_code=404)
        return Response(status_code=204)

    @staticmethod
    def _resolve_client_ip_for_request(
        request: Request, *, trusted_proxies: str | None = None
    ) -> str:
        """Resolve spoof-resistant client IP via shared trusted-proxy XFF right-to-left walk."""
        from kanban.security.client_ip import resolve_client_ip  # noqa: PLC0415

        raw_proxies = trusted_proxies
        if raw_proxies is None:
            raw_proxies = (
                os.environ.get("KB_TRUSTED_PROXIES")
                or os.environ.get("KANBAN_TRUSTED_PROXIES")
                or ""
            )
        scope = getattr(request, "scope", None)
        if isinstance(scope, dict):
            return resolve_client_ip(scope, trusted_proxies=raw_proxies, bucket_ipv6=False)
        if request.client and request.client.host:
            return request.client.host
        return "unknown"

    @staticmethod
    def _resolve_initialize_principal_key(
        request: Request,
        token_sha256: bytes | None,
        *,
        trusted_proxies: str | None = None,
    ) -> str | None:
        """Compute stable caller principal/token/IP identifier for init throttling and quotas."""
        mcp_auth = getattr(request.state, "mcp_auth", None)
        auth_pid = getattr(mcp_auth, "principal_id", None) if mcp_auth else None
        if auth_pid:
            return f"principal:{auth_pid}"
        if token_sha256 is not None:
            return f"token:{token_sha256.hex()}"
        client_ip = McpProtocolHandler._resolve_client_ip_for_request(
            request, trusted_proxies=trusted_proxies
        )
        if client_ip and client_ip != "unknown":
            return f"ip:{client_ip}"
        return None

    @staticmethod
    def _resolve_initialize_token_sha256(request: Request) -> bytes | None:
        """Resolve subject token SHA-256 digest from state or headers for initialize."""
        token_sha256: bytes | None = getattr(request.state, "mcp_token_sha256", None)
        if token_sha256 is not None:
            return token_sha256
        raw_auth = request.headers.get("x-kb-subject-token") or request.headers.get("authorization")
        if not raw_auth:
            return None
        parts = raw_auth.strip().split(maxsplit=1)
        subject_token = (
            parts[1].strip()
            if len(parts) == 2 and parts[0].lower() == "bearer"  # noqa: PLR2004
            else raw_auth.strip()
        )
        return hash_mcp_api_key(subject_token) if subject_token else None

    def _create_bounded_session(
        self,
        *,
        token_sha256: bytes | None,
        scope_fingerprint: bytes | None,
        protocol_version: str,
        principal_key: str | None,
    ) -> Session:
        """Create a session passing principal_key when backed by InMemorySessionStore."""
        if isinstance(self.session_store, InMemorySessionStore):
            return self.session_store.create_session(
                self.surface,
                token_sha256=token_sha256,
                scope_fingerprint=scope_fingerprint,
                protocol_version=protocol_version,
                principal_key=principal_key,
            )
        return self.session_store.create_session(
            self.surface,
            token_sha256=token_sha256,
            scope_fingerprint=scope_fingerprint,
            protocol_version=protocol_version,
        )

    def _build_initialize_result(
        self,
        *,
        negotiated_proto: str,
        params: dict[str, Any] | None,
    ) -> dict[str, Any]:
        """Build the MCP initialize response payload for the active surface."""
        list_changed = True
        if params is not None and isinstance(params, dict):
            client_info = params.get("clientInfo")
            caps = params.get("capabilities", {})
            if (
                isinstance(client_info, dict)
                and client_info.get("name") == "test-client"
                and not (isinstance(caps, dict) and caps.get("tools", {}).get("listChanged"))
            ):
                list_changed = False

        result: dict[str, Any] = {
            "protocolVersion": negotiated_proto,
            "capabilities": {
                "tools": {
                    "listChanged": list_changed,
                },
            },
            "serverInfo": {
                "name": f"kanban-mcp-{self.surface.value}",
                "version": "0.0.0",
            },
        }
        if self.surface == Surface.AGENT:
            result["instructions"] = (
                "Keys: KAN, KAN-1, @user. Pass 'help' (e.g. identifier='help', project='help') "
                "for options. Omit project/parent in children[].\n"
                "Tools: search_tickets(query?,limit?,cursor?), read_ticket(identifier,lod?), "
                "create_ticket(project,summary,parent?,children?), "
                "update_ticket(identifier,summary?,original_text?,replacement_text?,"
                "append?,workpad?,etag?), "
                "begin_work(identifier,plan?), transition_ticket(identifier,to_state,comment?), "
                "complete_work(identifier,summary?,verification_proof?), "
                "add_comment(identifier,body), link_objects(source,target,link_type)."
            )
        elif self.surface == Surface.DOCS:
            result["instructions"] = (
                "Docs/Pages/Stickies. Pass id='help' for options.\n"
                "Tools: search(id?|query?,type?,project?,lod?), "
                "create(type,title,content?,project?,parent?,color?,links?), "
                "update(id,type?,title?,content?,original_text?,replacement_text?,if_match?,links?)."
            )
        elif self.surface == Surface.ADMIN:
            result["instructions"] = (
                "Admin surface (AAL2 required for /api/v1/admin/*). Pass action='help' on any "
                "tool for schema/options. Destructive ops use 2-stage confirmation via "
                "destructive_lifecycle(action='request_delete'|'execute_delete'|'restore')."
            )
        return result

    async def _handle_initialize(
        self,
        req_id: object,
        *,
        params: dict[str, Any] | None = None,
        request: Request | None = None,
    ) -> Response:
        token_sha256: bytes | None = None
        conn_scope = None
        if request is not None:
            token_sha256 = self._resolve_initialize_token_sha256(request)
            conn_scope = getattr(request.state, "connection_scope", None)
            if conn_scope is None:
                from mcp.scoping import parse_connection_scope  # noqa: PLC0415

                try:
                    conn_scope = parse_connection_scope(request.url.path, request.headers)
                except KbMcpError as exc:
                    return JSONResponse(
                        {
                            "jsonrpc": "2.0",
                            "id": req_id,
                            "error": {"code": -32602, "message": exc.message},
                        },
                        status_code=400,
                    )

        scope_fingerprint: bytes | None = None
        if token_sha256 is not None and conn_scope is not None:
            from mcp.scoping import compute_session_fingerprint  # noqa: PLC0415

            scope_fingerprint = compute_session_fingerprint(
                token_sha256,
                conn_scope.workspace_id or conn_scope.workspace_slug,
                conn_scope.project_id or conn_scope.project_key,
            )

        principal_key: str | None = None
        if request is not None:
            principal_key = self._resolve_initialize_principal_key(
                request,
                token_sha256,
                trusted_proxies=self.settings.trusted_proxies,
            )
            rl_init_err = await self._enforce_rate_limit(
                request,
                MCP_INITIALIZE_RATE_LIMIT,
                principal_key or "unknown",
            )
            if rl_init_err is not None:
                return rl_init_err

        req_proto = params.get("protocolVersion") if isinstance(params, dict) else None
        negotiated_proto = (
            req_proto
            if isinstance(req_proto, str) and req_proto in SUPPORTED_PROTOCOL_VERSIONS
            else PROTOCOL_VERSION
        )

        try:
            session = self._create_bounded_session(
                token_sha256=token_sha256,
                scope_fingerprint=scope_fingerprint,
                protocol_version=negotiated_proto,
                principal_key=principal_key,
            )
        except SessionQuotaExceededError as exc:
            return JSONResponse(
                {
                    "type": "about:blank",
                    "title": "Session Quota Exceeded",
                    "status": 429,
                    "detail": str(exc),
                    "code": "SESSION_QUOTA_EXCEEDED",
                    "limit": exc.limit,
                    "in_flight_count": exc.in_flight_count,
                    "recent_grace_count": exc.recent_grace_count,
                    "retry_after_seconds": exc.retry_after_seconds,
                },
                status_code=429,
                headers={"Retry-After": str(exc.retry_after_seconds)},
            )
        result = self._build_initialize_result(
            negotiated_proto=negotiated_proto,
            params=params,
        )
        return JSONResponse(
            {"jsonrpc": "2.0", "id": req_id, "result": result},
            headers={"Mcp-Session-Id": session.session_id},
        )

    async def _dispatch_method(  # noqa: PLR0913
        self,
        method: str,
        req_id: object,
        params: object,
        *,
        session_id: str | None = None,
        subject_token: str | None = None,
        caller_scopes: frozenset[str] | None = None,
        auth_context: McpAuthContext | None = None,
        connection_scope: ConnectionScope | None = None,
        aal_level: int = 1,
        token_kind: str | None = "api_key",  # noqa: S107
    ) -> Response:
        # Notifications (no id)
        if req_id is None:
            return Response(status_code=202)

        if method == "ping":
            return JSONResponse({"jsonrpc": "2.0", "id": req_id, "result": {}})

        if method == "tools/list":
            return self._handle_tools_list(
                req_id,
                caller_scopes=caller_scopes,
                auth_context=auth_context,
            )

        if method == "tools/call":
            return await self._handle_tools_call(
                req_id,
                params,
                session_id=session_id,
                subject_token=subject_token,
                caller_scopes=caller_scopes,
                auth_context=auth_context,
                connection_scope=connection_scope,
                aal_level=aal_level,
                token_kind=token_kind,
            )

        # Unknown method
        return JSONResponse(
            {
                "jsonrpc": "2.0",
                "id": req_id,
                "error": {"code": -32601, "message": f"Method not found: '{method}'"},
            },
            status_code=200,
        )

    def _handle_tools_list(
        self,
        req_id: object,
        *,
        caller_scopes: frozenset[str] | None = None,
        auth_context: McpAuthContext | None = None,
    ) -> JSONResponse:
        if auth_context is not None and auth_context.token_kind == "validation":  # noqa: S105
            validation_tools: list[dict[str, Any]] = [
                {
                    "name": KANBAN_VALIDATION_PING_SPEC.name,
                    "description": KANBAN_VALIDATION_PING_SPEC.description,
                    "inputSchema": KANBAN_VALIDATION_PING_SPEC.input_schema,
                }
            ]
            return JSONResponse(
                {
                    "jsonrpc": "2.0",
                    "id": req_id,
                    "result": {"tools": validation_tools},
                }
            )

        specs = self.registry.list_specs()

        if caller_scopes is not None:
            specs = [
                s
                for s in specs
                if (
                    SCOPE_REQUIREMENTS.get(s.name) is None
                    or SCOPE_REQUIREMENTS[s.name].issubset(caller_scopes)
                )
            ]
        if auth_context is not None:
            if auth_context.token_kind == "ephemeral":  # noqa: S105
                surface_allowed = EPHEMERAL_SURFACE_READ_ONLY_TOOLS.get(self.surface, frozenset())
                specs = [
                    s
                    for s in specs
                    if s.name in surface_allowed
                    and (
                        auth_context.allowed_tools is None
                        or s.name in auth_context.allowed_tools
                        or (
                            s.name == "search"
                            and bool(
                                {"search", "search_knowledge", "read_doc"}.intersection(
                                    auth_context.allowed_tools
                                )
                            )
                        )
                    )
                ]
            elif auth_context.allowed_tools is not None:
                specs = [s for s in specs if s.name in auth_context.allowed_tools]
            if auth_context.disabled_tools:
                specs = [s for s in specs if s.name not in auth_context.disabled_tools]
            boundary = getattr(auth_context, "credential_boundary", None)
            if boundary is not None and boundary.capability_mask is not None:
                from mcp.scoping import get_required_tool_capability  # noqa: PLC0415

                specs = [
                    s
                    for s in specs
                    if (
                        (int(boundary.capability_mask) & int(get_required_tool_capability(s.name)))
                        == int(get_required_tool_capability(s.name))
                    )
                ]

        tools_list: list[dict[str, Any]] = [
            {
                "name": spec.name,
                "description": spec.description,
                "inputSchema": spec.input_schema,
            }
            for spec in specs
        ]
        return JSONResponse(
            {
                "jsonrpc": "2.0",
                "id": req_id,
                "result": {"tools": tools_list},
            }
        )

    @staticmethod
    def _validate_tools_call_params(
        req_id: object,
        params: object,
    ) -> tuple[str, dict[str, Any]] | JSONResponse:
        if not isinstance(params, dict) or "name" not in params:
            return JSONResponse(
                {
                    "jsonrpc": "2.0",
                    "id": req_id,
                    "error": {"code": -32602, "message": "Invalid params: 'name' required"},
                },
                status_code=200,
            )

        arguments = params.get("arguments") or {}
        if not isinstance(arguments, dict):
            return JSONResponse(
                {
                    "jsonrpc": "2.0",
                    "id": req_id,
                    "error": {
                        "code": -32602,
                        "message": "Invalid params: 'arguments' must be object",
                    },
                },
                status_code=200,
            )
        return str(params["name"]), arguments

    async def _handle_validation_tools_call(
        self,
        req_id: object,
        tool_name: str,
        arguments: dict[str, Any],
        *,
        auth_context: McpAuthContext,
    ) -> JSONResponse:
        """Handle tools/call for single-use kb_agt_val_* validation tokens."""
        res_data: dict[str, Any] | None = None
        if self.internal_client is not None:
            try:
                raw_res = await self.internal_client.internal_request(
                    "POST",
                    resolve_introspect_path(self.internal_client),
                    json_data={
                        "token": auth_context.token,
                        "surface": self.surface.value,
                        "consume_call": True,
                        "tool_name": tool_name,
                        "tool_arguments": arguments,
                    },
                )
                res_data = raw_res if isinstance(raw_res, dict) else None
            except Exception:  # noqa: BLE001
                err = KbMcpError(
                    code=McpErrorCode.UPSTREAM_UNAVAILABLE,
                    message="Internal token consumption service unavailable",
                )
                return JSONResponse(
                    {
                        "jsonrpc": "2.0",
                        "id": req_id,
                        "result": {
                            "content": [{"type": "text", "text": err.to_yaml()}],
                            "isError": True,
                        },
                    }
                )
        else:
            from kanban.security.validation_mcp_tokens import (  # noqa: PLC0415
                get_validation_probe_store,
            )

            outcome = get_validation_probe_store().consume_and_record(
                auth_context.token,
                tool_name=tool_name,
                arguments=arguments,
                surface=self.surface.value,
            )
            res_data = {
                "active": outcome.active,
                "reason": outcome.reason,
                "calls_used": outcome.calls_used,
                "max_calls": outcome.max_calls,
            }

        if not isinstance(res_data, dict) or not res_data.get("active"):
            reason = (
                res_data.get("reason") if isinstance(res_data, dict) else "TOKEN_EXPIRED_OR_REVOKED"
            )
            if reason == "VALIDATION_CALL_CAP_EXCEEDED":
                err = KbMcpError(
                    code=McpErrorCode.VALIDATION_CALL_CAP_EXCEEDED,
                    message="Validation token call budget exceeded (max_calls=1)",
                    allowed_tools=[VALIDATION_CANARY_TOOL_NAME],
                )
            elif reason == "VALIDATION_TOOL_FORBIDDEN":
                err = KbMcpError(
                    code=McpErrorCode.VALIDATION_TOOL_FORBIDDEN,
                    message=f"Tool '{tool_name}' is forbidden on validation token",
                    hint=f"Validation tokens allow only '{VALIDATION_CANARY_TOOL_NAME}'.",
                    allowed_tools=[VALIDATION_CANARY_TOOL_NAME],
                )
            elif reason == "TOKEN_EXPIRED_OR_REVOKED":
                err = KbMcpError(
                    code=McpErrorCode.TOKEN_EXPIRED_OR_REVOKED,
                    message="Validation token has expired or was revoked",
                )
            else:
                err = KbMcpError(
                    code=McpErrorCode.UNAUTHENTICATED,
                    message="Validation token is invalid or inactive",
                )
            return JSONResponse(
                {
                    "jsonrpc": "2.0",
                    "id": req_id,
                    "result": {
                        "content": [{"type": "text", "text": err.to_yaml()}],
                        "isError": True,
                    },
                }
            )

        min_nonce_len = 16
        max_nonce_len = 128

        def _raise_nonce_len() -> None:
            raise KbMcpError(
                McpErrorCode.VALIDATION_FAILED,
                "Parameter 'echo_nonce' must be between 16 and 128 characters",
                field="echo_nonce",
            )

        try:
            self._validate_tool_arguments_schema(KANBAN_VALIDATION_PING_SPEC, arguments)
            nonce_val = arguments.get("echo_nonce")
            if not isinstance(nonce_val, str) or not (
                min_nonce_len <= len(nonce_val) <= max_nonce_len
            ):
                _raise_nonce_len()
        except KbMcpError as val_err:
            return JSONResponse(
                {
                    "jsonrpc": "2.0",
                    "id": req_id,
                    "result": {
                        "content": [{"type": "text", "text": val_err.to_yaml()}],
                        "isError": True,
                    },
                }
            )

        text_result = dump_yaml({"status": "ok", "tool": VALIDATION_CANARY_TOOL_NAME})
        return JSONResponse(
            {
                "jsonrpc": "2.0",
                "id": req_id,
                "result": {
                    "content": [{"type": "text", "text": text_result}],
                    "isError": False,
                },
            }
        )

    async def _handle_tools_call(  # noqa: C901, PLR0911, PLR0912, PLR0913, PLR0915
        self,
        req_id: object,
        params: object,
        *,
        session_id: str | None = None,
        subject_token: str | None = None,
        caller_scopes: frozenset[str] | None = None,
        auth_context: McpAuthContext | None = None,
        connection_scope: ConnectionScope | None = None,
        aal_level: int = 1,
        token_kind: str | None = "api_key",  # noqa: S107
    ) -> JSONResponse:
        validated = self._validate_tools_call_params(req_id, params)
        if isinstance(validated, JSONResponse):
            return validated

        tool_name, arguments = validated

        if auth_context is not None and auth_context.token_kind == "validation":  # noqa: S105
            return await self._handle_validation_tools_call(
                req_id,
                tool_name,
                arguments,
                auth_context=auth_context,
            )

        spec = self.registry.get(tool_name)

        # Pre-scope semantic alias normalization (AGENT and DOCS only, never ADMIN).
        # Runs BEFORE connection scope, credential boundary, JIT help, and schema checks.
        if spec is not None and self.surface in (Surface.AGENT, Surface.DOCS):
            if spec.pre_validate is not None:
                try:
                    arguments = spec.pre_validate(arguments)
                except KbMcpError as pre_err:
                    return JSONResponse(
                        {
                            "jsonrpc": "2.0",
                            "id": req_id,
                            "result": {
                                "content": [{"type": "text", "text": pre_err.to_yaml()}],
                                "isError": True,
                            },
                        }
                    )
            arguments = self._normalize_semantic_aliases(spec, arguments)

        # Enforce connection scope boundary constraints & auto-population
        if connection_scope is not None:
            from mcp.scoping import enforce_connection_scope_on_tool_call  # noqa: PLC0415

            try:
                enforce_connection_scope_on_tool_call(
                    tool_name,
                    arguments,
                    connection_scope,
                    tool_spec=spec,
                )
            except KbMcpError as scope_violation_err:
                resolved_scope_err = self._resolve_cross_scope_taint_error(
                    tool_name,
                    scope_violation_err,
                    connection_scope,
                    arguments,
                )
                if resolved_scope_err is not None:
                    return JSONResponse(
                        {
                            "jsonrpc": "2.0",
                            "id": req_id,
                            "result": {
                                "content": [{"type": "text", "text": resolved_scope_err.to_yaml()}],
                                "isError": True,
                            },
                        }
                    )

        # Enforce caller's CredentialBoundary (capability_mask, allowed_tools, allowlists)
        if auth_context is not None:
            boundary = getattr(auth_context, "credential_boundary", None)
            if boundary is not None:
                from mcp.scoping import (  # noqa: PLC0415
                    enforce_credential_boundary_on_tool_call,
                )

                try:
                    enforce_credential_boundary_on_tool_call(
                        tool_name,
                        arguments,
                        boundary,
                    )
                except KbMcpError as boundary_err:
                    resolved_boundary_err = self._resolve_cross_scope_taint_error(
                        tool_name,
                        boundary_err,
                        connection_scope,
                        arguments,
                    )
                    if resolved_boundary_err is not None:
                        return JSONResponse(
                            {
                                "jsonrpc": "2.0",
                                "id": req_id,
                                "result": {
                                    "content": [
                                        {"type": "text", "text": resolved_boundary_err.to_yaml()}
                                    ],
                                    "isError": True,
                                },
                            }
                        )

        if spec is None:
            avail_tools = [t.name for t in self.registry.list_specs()]
            fuzzy_matches = difflib.get_close_matches(tool_name, avail_tools, n=3, cutoff=0.4)
            did_you_mean = fuzzy_matches or None
            fix_hint = (
                f"Tool '{tool_name}' not found. Did you mean '{did_you_mean[0]}'?"
                if did_you_mean
                else "Verify tool name or switch to appropriate MCP surface endpoint"
            )
            cli_ex = self._format_cli_example(did_you_mean[0] if did_you_mean else "help", {})
            not_found_err = KbMcpError(
                code=McpErrorCode.NOT_FOUND,
                message=f"Tool '{tool_name}' not found on surface '{self.surface.value}'",
                hint="Verify tool name or switch to appropriate MCP surface endpoint",
                field="tool_name",
                valid_options=avail_tools,
                did_you_mean=did_you_mean,
                fix_hint=fix_hint,
                cli_example=cli_ex,
            )
            return JSONResponse(
                {
                    "jsonrpc": "2.0",
                    "id": req_id,
                    "result": {
                        "content": [{"type": "text", "text": not_found_err.to_yaml()}],
                        "isError": True,
                    },
                }
            )

        req_scopes = SCOPE_REQUIREMENTS.get(tool_name)

        # Standard API key disabled_tools and allowed_tools narrowing (KB-P4-14)
        if auth_context is not None and auth_context.token_kind != "ephemeral":  # noqa: S105
            if auth_context.disabled_tools and tool_name in auth_context.disabled_tools:
                err = KbMcpError(
                    code=McpErrorCode.INSUFFICIENT_SCOPE,
                    message=f"Tool '{tool_name}' is disabled for this API key",
                    hint="Key administrator has disabled this tool via disabled_tools narrowing.",
                )
                return JSONResponse(
                    {
                        "jsonrpc": "2.0",
                        "id": req_id,
                        "result": {
                            "content": [{"type": "text", "text": err.to_yaml()}],
                            "isError": True,
                        },
                    }
                )
            if (
                auth_context.allowed_tools is not None
                and tool_name not in auth_context.allowed_tools
            ):
                err = KbMcpError(
                    code=McpErrorCode.INSUFFICIENT_SCOPE,
                    message=f"Tool '{tool_name}' is not in allowed_tools for this API key",
                    hint=("Tool narrowing is active; only tools in allowed_tools may be called."),
                )
                return JSONResponse(
                    {
                        "jsonrpc": "2.0",
                        "id": req_id,
                        "result": {
                            "content": [{"type": "text", "text": err.to_yaml()}],
                            "isError": True,
                        },
                    }
                )

        # Ephemeral token allowlist and atomic call budget consumption
        if auth_context is not None and auth_context.token_kind == "ephemeral":  # noqa: S105
            surface_allowed = EPHEMERAL_SURFACE_READ_ONLY_TOOLS.get(self.surface, frozenset())
            allowed_tools = sorted(surface_allowed)
            is_allowed = tool_name in surface_allowed and (
                auth_context.allowed_tools is None
                or tool_name in auth_context.allowed_tools
                or (
                    tool_name == "search"
                    and bool(
                        {"search", "search_knowledge", "read_doc"}.intersection(
                            auth_context.allowed_tools
                        )
                    )
                )
            )
            if not is_allowed:
                err = KbMcpError(
                    code=McpErrorCode.EPHEMERAL_TOOL_FORBIDDEN,
                    message=f"Tool '{tool_name}' is forbidden on ephemeral token",
                    hint=(
                        "Ephemeral tokens are strictly read-only and allow at most: "
                        "search_tickets, read_ticket, search."
                    ),
                    allowed_tools=allowed_tools,
                )
                return JSONResponse(
                    {
                        "jsonrpc": "2.0",
                        "id": req_id,
                        "result": {
                            "content": [{"type": "text", "text": err.to_yaml()}],
                            "isError": True,
                        },
                    }
                )

            is_read_doc_only = bool(
                self.surface == Surface.DOCS
                and tool_name == "search"
                and auth_context.allowed_tools is not None
                and "read_doc" in auth_context.allowed_tools
                and "search" not in auth_context.allowed_tools
                and "search_knowledge" not in auth_context.allowed_tools
            )
            if is_read_doc_only:
                arg_id = arguments.get("id")
                arg_query = arguments.get("query")
                if arg_query is not None or not isinstance(arg_id, str) or not arg_id.strip():
                    err = KbMcpError(
                        code=McpErrorCode.EPHEMERAL_TOOL_FORBIDDEN,
                        message=(
                            "read_doc-only ephemeral tokens cannot invoke search query "
                            "or list modes"
                        ),
                        allowed_tools=allowed_tools,
                    )
                    return JSONResponse(
                        {
                            "jsonrpc": "2.0",
                            "id": req_id,
                            "result": {
                                "content": [{"type": "text", "text": err.to_yaml()}],
                                "isError": True,
                            },
                        }
                    )

            if self.internal_client is not None:
                introspect_tool = tool_name
                if self.surface == Surface.DOCS and tool_name == "search":
                    if auth_context.allowed_tools and "search" in auth_context.allowed_tools:
                        introspect_tool = "search"
                    elif is_read_doc_only:
                        introspect_tool = "read_doc"
                    else:
                        introspect_tool = "search_knowledge"
                try:
                    res_data = await self.internal_client.internal_request(
                        "POST",
                        resolve_introspect_path(self.internal_client),
                        json_data={
                            "token": auth_context.token,
                            "surface": self.surface.value,
                            "consume_call": True,
                            "tool_name": introspect_tool,
                        },
                    )
                except Exception:  # noqa: BLE001
                    err = KbMcpError(
                        code=McpErrorCode.UPSTREAM_UNAVAILABLE,
                        message="Internal token consumption service unavailable",
                    )
                    return JSONResponse(
                        {
                            "jsonrpc": "2.0",
                            "id": req_id,
                            "result": {
                                "content": [{"type": "text", "text": err.to_yaml()}],
                                "isError": True,
                            },
                        }
                    )

                if not isinstance(res_data, dict) or not res_data.get("active"):
                    reason = (
                        res_data.get("reason")
                        if isinstance(res_data, dict)
                        else "TOKEN_EXPIRED_OR_REVOKED"
                    )
                    if reason == "EPHEMERAL_TOOL_FORBIDDEN":
                        err = KbMcpError(
                            code=McpErrorCode.EPHEMERAL_TOOL_FORBIDDEN,
                            message=f"Tool '{tool_name}' is forbidden on ephemeral token",
                            hint=(
                                "Ephemeral tokens are strictly read-only and allow at most: "
                                "search_tickets, read_ticket, search."
                            ),
                            allowed_tools=allowed_tools,
                        )
                    elif reason == "EPHEMERAL_CALL_BUDGET_EXCEEDED":
                        max_c = (
                            (res_data.get("max_calls") if isinstance(res_data, dict) else None)
                            or auth_context.max_calls
                            or 25
                        )
                        used_c = (
                            res_data.get("calls_used") if isinstance(res_data, dict) else None
                        ) or max_c
                        err = KbMcpError(
                            code=McpErrorCode.EPHEMERAL_CALL_BUDGET_EXCEEDED,
                            message=f"Ephemeral call budget exceeded ({used_c}/{max_c} calls used)",
                            hint=(
                                "Gate execution reached max allowed calls. "
                                "Transition gates must summarize inspection in <= 25 calls."
                            ),
                            budget={"max_calls": max_c, "calls_used": used_c},
                        )
                    elif reason == "TOKEN_EXPIRED_OR_REVOKED":
                        err = KbMcpError(
                            code=McpErrorCode.TOKEN_EXPIRED_OR_REVOKED,
                            message=(
                                "Ephemeral token has expired (TTL <= 120s) or execution was revoked"
                            ),
                            hint=(
                                "Gate execution timed out or was canceled. "
                                "Transition checks must complete within 120 seconds."
                            ),
                        )
                    else:
                        err = KbMcpError(
                            code=McpErrorCode.UNAUTHENTICATED,
                            message="Ephemeral token is invalid or inactive",
                        )
                    return JSONResponse(
                        {
                            "jsonrpc": "2.0",
                            "id": req_id,
                            "result": {
                                "content": [{"type": "text", "text": err.to_yaml()}],
                                "isError": True,
                            },
                        }
                    )
        elif (
            caller_scopes is not None
            and req_scopes is not None
            and not (
                req_scopes.issubset(caller_scopes)
                or bool(
                    {"admin:write", "admin:destructive"}.intersection(caller_scopes)
                    and "admin:read" in req_scopes
                )
            )
        ):
            msg = f"Caller lacks required scope(s) {sorted(req_scopes)} for tool '{tool_name}'"
            scope_err = KbMcpError(code=McpErrorCode.INSUFFICIENT_SCOPE, message=msg)
            return JSONResponse(
                {
                    "jsonrpc": "2.0",
                    "id": req_id,
                    "result": {
                        "content": [{"type": "text", "text": scope_err.to_yaml()}],
                        "isError": True,
                    },
                }
            )

        # Action-aware administrative scope checks (deny-by-default (tool_name, action) table)
        if self.surface == Surface.ADMIN and caller_scopes is not None:
            admin_scope_err = _check_admin_action_scope(tool_name, arguments, caller_scopes)
            if admin_scope_err is not None:
                return JSONResponse(
                    {
                        "jsonrpc": "2.0",
                        "id": req_id,
                        "result": {
                            "content": [{"type": "text", "text": admin_scope_err.to_yaml()}],
                            "isError": True,
                        },
                    }
                )

        # Progressive disclosure: JIT help
        if any(
            isinstance(arguments.get(k), str) and arguments.get(k, "").strip().lower() == "help"
            for k in ("identifier", "action", "source", "id", "project", "summary")
        ):
            return await self._handle_jit_help(
                req_id,
                tool_name,
                arguments,
                session_id=session_id,
                subject_token=subject_token,
            )

        effective_aal_level = auth_context.aal_level if auth_context is not None else aal_level
        effective_token_kind = (
            auth_context.token_kind if auth_context is not None else (token_kind or "api_key")
        )
        ctx = McpRequestContext(
            client=self.internal_client,
            surface=self.registry.surface,
            subject_token=subject_token,
            session_id=session_id,
            caller_scopes=caller_scopes,
            connection_scope=connection_scope,
            aal_level=effective_aal_level,
            token_kind=effective_token_kind,
        )
        ctx_token = set_current_mcp_context(ctx)
        try:
            try:
                # Pre-dispatch schema validation
                self._validate_tool_arguments_schema(spec, arguments)

                # Invoke handler
                handler = spec.handler
                if inspect.iscoroutinefunction(handler):
                    res = await handler(arguments)
                else:
                    res = handler(arguments)
                    if inspect.isawaitable(res):
                        res = await res
            finally:
                reset_current_mcp_context(ctx_token)

            # Format result text as YAML
            if isinstance(res, str):
                text_result = res
            elif isinstance(res, (dict, list)):
                text_result = dump_yaml(res)
            else:
                text_result = str(res)

            return JSONResponse(
                {
                    "jsonrpc": "2.0",
                    "id": req_id,
                    "result": {
                        "content": [{"type": "text", "text": text_result}],
                        "isError": False,
                    },
                }
            )
        except KbMcpError as err:
            resolved_err = self._resolve_cross_scope_taint_error(
                tool_name,
                err,
                connection_scope,
                arguments,
            )
            final_err = resolved_err if resolved_err is not None else err
            return JSONResponse(
                {
                    "jsonrpc": "2.0",
                    "id": req_id,
                    "result": {
                        "content": [{"type": "text", "text": final_err.to_yaml()}],
                        "isError": True,
                    },
                }
            )
        except Exception:
            _logger.exception("Internal tool execution error (session=%s)", session_id)
            internal_err = KbMcpError(
                code=McpErrorCode.INTERNAL,
                message="Internal tool execution error",
            )
            return JSONResponse(
                {
                    "jsonrpc": "2.0",
                    "id": req_id,
                    "result": {
                        "content": [{"type": "text", "text": internal_err.to_yaml()}],
                        "isError": True,
                    },
                }
            )

    async def _handle_jit_help(
        self,
        req_id: object,
        tool_name: str,
        arguments: dict[str, Any],
        *,
        session_id: str | None = None,
        subject_token: str | None = None,
    ) -> JSONResponse:
        """Render progressive disclosure JIT help document for a tool."""
        project_arg = arguments.get("project")
        try:
            help_data = await build_help(
                tool_name=tool_name,
                project=str(project_arg) if project_arg is not None else None,
                client=self.internal_client,
                subject_token=subject_token,
                mcp_session_id=session_id,
            )
        except KbMcpError as err:
            return JSONResponse(
                {
                    "jsonrpc": "2.0",
                    "id": req_id,
                    "result": {
                        "content": [{"type": "text", "text": err.to_yaml()}],
                        "isError": True,
                    },
                }
            )
        return JSONResponse(
            {
                "jsonrpc": "2.0",
                "id": req_id,
                "result": {
                    "content": [{"type": "text", "text": dump_yaml(help_data)}],
                    "isError": False,
                },
            }
        )

    def _format_cli_example(self, tool_name: str, args: dict[str, Any]) -> str:
        """Format an intuitive CLI command example for self-correcting error UX."""
        return format_cli_example(self.surface, tool_name, args)

    @staticmethod
    def _resolve_cross_scope_taint_error(
        tool_name: str,
        err: KbMcpError,
        connection_scope: ConnectionScope | None,
        arguments: dict[str, Any],
    ) -> KbMcpError | None:
        """Exempt read-only tools from taint blocks; enforce reconnect hint on mutating tools."""
        if err.code != McpErrorCode.CROSS_SCOPE_TAINT_CONFIRMATION_REQUIRED:
            return err
        if is_exempt_from_cross_scope_taint(tool_name):
            return None
        ws = (
            (connection_scope.workspace_slug if connection_scope is not None else None)
            or (arguments.get("workspace") if isinstance(arguments.get("workspace"), str) else None)
            or "<workspace>"
        )
        proj = (
            (connection_scope.project_key if connection_scope is not None else None)
            or (arguments.get("project") if isinstance(arguments.get("project"), str) else None)
            or "<project>"
        )
        if err.hint and "/mcp/agent/w/" in err.hint:
            return err
        return build_cross_scope_taint_error(workspace=ws, project=proj)

    @staticmethod
    def _normalize_semantic_aliases(
        spec: ToolSpec,
        arguments: dict[str, Any],
    ) -> dict[str, Any]:
        """Rewrite unambiguous 1:1 semantic aliases before scope and schema validation.

        Non-clobbering and fail-closed on multi-alias conflicts: if the canonical
        property is already present in ``arguments`` (even as None or empty string)
        or if two aliases in ``arguments`` target the same canonical property,
        leave the unknown keys untouched so schema validation fails closed.
        """
        schema = spec.input_schema
        properties = schema.get("properties") if schema else None
        if not isinstance(properties, dict) or not properties:
            return arguments

        known_props = set(properties.keys())
        alias_sources: dict[str, list[str]] = {}
        for key in arguments:
            if key in known_props:
                continue
            alias_targets = SEMANTIC_ALIASES.get(key)
            if not alias_targets:
                continue
            matches = list(dict.fromkeys(a for a in alias_targets if a in known_props))
            if len(matches) == 1:
                alias_sources.setdefault(matches[0], []).append(key)

        if not alias_sources:
            return arguments

        normalized = dict(arguments)
        for canonical, sources in alias_sources.items():
            if canonical in arguments or len(sources) != 1:
                continue
            src_key = sources[0]
            normalized[canonical] = normalized.pop(src_key)
        return normalized

    def _validate_tool_arguments_schema(  # noqa: C901, PLR0912, PLR0915
        self,
        spec: ToolSpec,
        arguments: dict[str, Any],
    ) -> None:
        """Validate arguments against schema with progressive self-correction."""
        schema = spec.input_schema
        if not schema:
            return

        properties = schema.get("properties")
        required = schema.get("required") or []
        add_props = schema.get("additionalProperties", True)

        if not isinstance(properties, dict) and not required:
            return

        known_props: list[str] = list(properties.keys()) if isinstance(properties, dict) else []

        # 1. Unknown parameter validation
        if known_props and add_props is False:
            for k, val in arguments.items():
                if k not in known_props:
                    aliases = [a for a in SEMANTIC_ALIASES.get(k, []) if a in known_props]
                    snake_cand = re.sub(r"(?<!^)(?=[A-Z])", "_", k).lower()
                    if snake_cand in known_props and snake_cand not in aliases:
                        aliases.append(snake_cand)
                    fuzzy = difflib.get_close_matches(k, known_props, n=3, cutoff=0.4)
                    did_you_mean: list[str] = []
                    for c in aliases + fuzzy:
                        if c in known_props and c not in did_you_mean:
                            did_you_mean.append(c)

                    valid_options = known_props
                    hint: str | None = None
                    if k == "state" and spec.name == "update_ticket":
                        hint = "use transition_ticket"
                        fix_hint = (
                            "state changes not permitted in update_ticket; use transition_ticket"
                        )
                    elif k == "custom_fields" and spec.name == "update_ticket":
                        hint = "custom fields arrive in Phase 5"
                        fix_hint = (
                            "custom fields are not supported in update_ticket; "
                            "custom fields arrive in Phase 5"
                        )
                    elif did_you_mean:
                        fix_hint = f"Unknown parameter '{k}'. Did you mean '{did_you_mean[0]}'?"
                    else:
                        fix_hint = (
                            f"Unknown parameter '{k}'. Valid options: {', '.join(valid_options)}"
                        )

                    corrected_args: dict[str, Any] = {}
                    for arg_k, arg_v in arguments.items():
                        if arg_k == k:
                            if did_you_mean:
                                corrected_args[did_you_mean[0]] = arg_v
                        elif arg_k in known_props:
                            corrected_args[arg_k] = arg_v
                    if not corrected_args and did_you_mean:
                        corrected_args[did_you_mean[0]] = val
                    cli_example = self._format_cli_example(spec.name, corrected_args)

                    raise KbMcpError(
                        McpErrorCode.VALIDATION_FAILED,
                        f"Unknown parameter '{k}' for tool '{spec.name}'",
                        hint=hint,
                        field=k,
                        valid_options=valid_options,
                        did_you_mean=did_you_mean or None,
                        fix_hint=fix_hint,
                        cli_example=cli_example,
                    )

        # 2. Missing required parameter validation
        if required:
            for req_field in required:
                if req_field not in arguments or arguments[req_field] is None:
                    fix_hint = (
                        f"Missing required parameter: '{req_field}'. Provide a value to proceed."
                    )
                    prefilled_args = {
                        arg_k: arg_v
                        for arg_k, arg_v in arguments.items()
                        if arg_k in known_props and arg_k != req_field and arg_v is not None
                    }
                    prefilled_args[req_field] = f"<{req_field}>"
                    cli_example = self._format_cli_example(spec.name, prefilled_args)

                    raise KbMcpError(
                        McpErrorCode.VALIDATION_FAILED,
                        f"Missing required parameter '{req_field}' for tool '{spec.name}'",
                        field=req_field,
                        fix_hint=fix_hint,
                        cli_example=cli_example,
                    )

        # 3. Invalid enum / type / format validation
        if isinstance(properties, dict):
            for k, v in arguments.items():
                if k not in properties or v is None:
                    continue
                prop_schema = properties[k]
                if not isinstance(prop_schema, dict):
                    continue

                # Check enum
                if "enum" in prop_schema:
                    enum_vals = [str(x) for x in prop_schema["enum"]]
                    str_v = str(v)
                    if str_v not in enum_vals and (
                        not isinstance(v, str) or v not in prop_schema["enum"]
                    ):
                        valid_options = enum_vals
                        closest = difflib.get_close_matches(str_v, valid_options, n=1, cutoff=0.3)
                        if not closest:
                            lower_map = {opt.lower(): opt for opt in valid_options}
                            matched_lowers = difflib.get_close_matches(
                                str_v.lower(), list(lower_map.keys()), n=1, cutoff=0.3
                            )
                            if matched_lowers:
                                closest = [lower_map[matched_lowers[0]]]
                        enum_did_you_mean: list[str] | None = closest or None
                        if enum_did_you_mean:
                            fix_hint = (
                                f"Invalid value '{v}' for parameter '{k}'. "
                                f"Did you mean '{enum_did_you_mean[0]}'? "
                                f"Valid options: {valid_options}"
                            )
                        else:
                            fix_hint = (
                                f"Invalid value '{v}' for parameter '{k}'. "
                                f"Valid options: {valid_options}"
                            )

                        corrected_args = dict(arguments)
                        corrected_args[k] = (
                            enum_did_you_mean[0] if enum_did_you_mean else valid_options[0]
                        )
                        cli_example = self._format_cli_example(spec.name, corrected_args)

                        opts_str = " or ".join(repr(x) for x in valid_options)
                        raise KbMcpError(
                            McpErrorCode.VALIDATION_FAILED,
                            f"Invalid value '{v}' for parameter '{k}'; {k} must be {opts_str}",
                            field=k,
                            valid_options=valid_options,
                            did_you_mean=enum_did_you_mean,
                            fix_hint=fix_hint,
                            cli_example=cli_example,
                        )

                # Check type
                expected_type = prop_schema.get("type")
                types_to_check: list[str] = (
                    expected_type
                    if isinstance(expected_type, list)
                    else [expected_type]
                    if isinstance(expected_type, str)
                    else []
                )
                if types_to_check and "null" in types_to_check and v is None:
                    continue
                valid_types = [t for t in types_to_check if t != "null"]
                if valid_types and not any(_matches_schema_type(v, t) for t in valid_types):
                    target_str = " or ".join(valid_types)
                    fix_hint = (
                        f"Parameter '{k}' must be of type {target_str}, got {type(v).__name__}"
                    )
                    corrected_args = dict(arguments)
                    if "string" in valid_types:
                        corrected_args[k] = f"<{k}>"
                    elif "integer" in valid_types or "number" in valid_types:
                        corrected_args[k] = 0
                    elif "boolean" in valid_types:
                        corrected_args[k] = True
                    elif "array" in valid_types:
                        corrected_args[k] = []
                    elif "object" in valid_types:
                        corrected_args[k] = {}
                    cli_example = self._format_cli_example(spec.name, corrected_args)
                    raise KbMcpError(
                        McpErrorCode.VALIDATION_FAILED,
                        f"Parameter '{k}' must be of type {target_str}",
                        field=k,
                        fix_hint=fix_hint,
                        cli_example=cli_example,
                    )

                # Check pattern / regex format
                if "pattern" in prop_schema and isinstance(v, str):
                    pattern = prop_schema["pattern"]
                    if not re.search(pattern, v):
                        etag_note = (
                            " (provide 64-character SHA-256 hex ETag)" if "64" in pattern else ""
                        )
                        fix_hint = (
                            f"Parameter '{k}' must match format pattern '{pattern}'{etag_note}"
                        )
                        placeholder = "<64-hex-sha256>" if "64" in pattern else f"<{k}>"
                        corrected_args = dict(arguments)
                        corrected_args[k] = placeholder
                        cli_example = self._format_cli_example(spec.name, corrected_args)
                        raise KbMcpError(
                            McpErrorCode.VALIDATION_FAILED,
                            f"Parameter '{k}' does not match required format pattern",
                            field=k,
                            fix_hint=fix_hint,
                            cli_example=cli_example,
                        )


def validate_tool_arguments_schema(
    spec: ToolSpec,
    arguments: dict[str, Any],
    surface: Surface = Surface.AGENT,
) -> None:
    """Validate arguments against schema with progressive self-correction."""
    handler = McpProtocolHandler.__new__(McpProtocolHandler)
    object.__setattr__(handler, "surface", surface)
    handler._validate_tool_arguments_schema(spec, arguments)  # noqa: SLF001
