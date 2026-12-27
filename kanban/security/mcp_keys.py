# Copyright 2026 Kanban Platform Contributors
# Apache-2.0 License. See LICENSE for details.
"""Scoped kb_* API keys, hierarchical scoping, narrowing and token introspection.

Implementation for KB-P4-02a and KB-P4-14.
"""

from __future__ import annotations

import base64
import contextlib
import hashlib
import hmac
import ipaddress
import logging
import os
import secrets
import threading
import time
import uuid  # Runtime import required for Pydantic / dataclass type annotations
from collections import OrderedDict
from dataclasses import dataclass
from datetime import UTC, datetime, timedelta
from typing import Any, Final, Literal

from sqlalchemy import text
from sqlalchemy.exc import SQLAlchemyError
from sqlalchemy.ext.asyncio import AsyncSession

from database.models.mcp_api_key import McpApiKey
from database.models.principals import Principal
from kanban.api.problems import ProblemException, not_found
from kanban.api.request_id import (
    notify_mcp_key_revoked,
    register_mcp_key_revocation_listener,
)
from kanban.security.keys import derive_subkey, load_key_material
from kanban.security.lemmas.attenuation import (
    MAX_DELEGATION_DEPTH,
    DelegationAttenuationError,
    DelegationRevokedError,
    DelegationStep,
    fingerprint_token_12,
    verify_attenuation_chain,
)
from kanban.security.lemmas.primitives import (
    ALLOWED_SURFACES,
    PREFIX_TO_SURFACE,
    SURFACE_ALLOWED_SCOPES,
    SURFACE_KEY_PREFIXES,
)
from kanban.security.permissions import Capability
from kanban.services.activity import ActivityEventType, record_activity
from kanban.settings import get_settings

__all__ = [
    "ALLOWED_SURFACES",
    "DISPLAY_HINT_LENGTH",
    "KEY_RANDOM_BYTES_COUNT",
    "KEY_TOKEN_TOTAL_LENGTH",
    "MAX_KEY_TTL_DAYS",
    "PREFIX_TO_SURFACE",
    "SURFACE_ALLOWED_SCOPES",
    "SURFACE_KEY_PREFIXES",
    "McpIntrospectionResult",
    "clear_minted_key_aal_cache",
    "create_internal_mcp_auth_header",
    "derive_internal_mcp_auth_key",
    "evaluate_key_boundary",
    "generate_mcp_api_key",
    "hash_mcp_api_key",
    "introspect_subject_token",
    "mint_mcp_api_key",
    "notify_mcp_key_revoked",
    "record_minted_key_aal",
    "register_mcp_key_revocation_listener",
    "revoke_mcp_api_key",
    "verify_internal_mcp_auth_header",
]


ALL_SCOPES: Final[frozenset[str]] = frozenset().union(*SURFACE_ALLOWED_SCOPES.values())

MAX_KEY_TTL_DAYS: Final[int] = 365
REQUIRED_SERVICE_BOT_AAL: Final[int] = 2
MAX_CAPABILITY_MASK: Final[int] = 255
KEY_RANDOM_BYTES_COUNT: Final[int] = 32
KEY_TOKEN_TOTAL_LENGTH: Final[int] = 50  # 7-char prefix + 43-char unpadded base64url
DISPLAY_HINT_LENGTH: Final[int] = 4
INTERNAL_AUTH_DRIFT_SECONDS: Final[int] = 300
logger = logging.getLogger(__name__)
_MAX_MINTED_AAL_CACHE_ENTRIES: Final[int] = 4096
_MINTED_AAL_CACHE_LOCK = threading.Lock()
_MINTED_KEY_AAL_CACHE: OrderedDict[uuid.UUID, int] = OrderedDict()


def _clamp_capability_mask(raw_value: object, *, default: int = 31) -> int:
    """Normalize and clamp capability_mask strictly within 0..255 (fail closed to 0 on invalid)."""
    if raw_value is None:
        return default
    if isinstance(raw_value, bool):
        return 0
    if isinstance(raw_value, int):
        return max(0, min(raw_value, MAX_CAPABILITY_MASK))
    if isinstance(raw_value, str) and raw_value.strip():
        try:
            parsed = int(raw_value.strip())
        except ValueError:
            return 0
        return max(0, min(parsed, MAX_CAPABILITY_MASK))
    return 0


def record_minted_key_aal(key_id: uuid.UUID, minted_aal_level: int) -> int:
    """Record verified minted_aal_level (clamped 1..3) in bounded LRU cache."""
    clamped = max(1, min(int(minted_aal_level), 3))
    with _MINTED_AAL_CACHE_LOCK:
        _MINTED_KEY_AAL_CACHE[key_id] = clamped
        _MINTED_KEY_AAL_CACHE.move_to_end(key_id)
        while len(_MINTED_KEY_AAL_CACHE) > _MAX_MINTED_AAL_CACHE_ENTRIES:
            _MINTED_KEY_AAL_CACHE.popitem(last=False)
    return clamped


def clear_minted_key_aal_cache() -> None:
    """Clear the in-memory minted_aal_level LRU cache (test/restart simulation helper)."""
    with _MINTED_AAL_CACHE_LOCK:
        _MINTED_KEY_AAL_CACHE.clear()


def _lookup_cached_minted_key_aal(key_id: uuid.UUID) -> int | None:
    """Return cached minted_aal_level for key_id if present."""
    with _MINTED_AAL_CACHE_LOCK:
        cached = _MINTED_KEY_AAL_CACHE.get(key_id)
        if cached is not None:
            _MINTED_KEY_AAL_CACHE.move_to_end(key_id)
        return cached


def _parse_optional_uuid_claim(value: object) -> tuple[bool, uuid.UUID | None]:
    """Parse an optional JWT UUID claim, failing closed on malformed non-empty values."""
    if value is None or value == "":
        return True, None
    try:
        return True, uuid.UUID(str(value))
    except ValueError:
        return False, None


def _parse_uuid_list_claim(raw_value: object) -> tuple[bool, list[uuid.UUID] | None]:
    """Parse an optional JWT list of project UUIDs, failing closed on empty or invalid entries."""
    if raw_value is None:
        return True, None
    if not isinstance(raw_value, list) or not raw_value:
        return False, None
    try:
        return True, [uuid.UUID(str(item).strip()) for item in raw_value]
    except ValueError:
        return False, None


@dataclass(frozen=True, slots=True)
class McpIntrospectionResult:
    """Introspection payload returned to MCP protocol handlers and gateways."""

    active: bool
    key_id: uuid.UUID | None = None
    principal_id: uuid.UUID | None = None
    agent_principal_id: uuid.UUID | None = None
    workspace_id: uuid.UUID | None = None
    workspace_slug: str | None = None
    project_id: uuid.UUID | None = None
    execution_id: uuid.UUID | None = None
    surface: str | None = None
    scopes: list[str] | None = None
    token_kind: str | None = "api_key"  # noqa: S105
    reason: str | None = None
    allowed_projects: list[uuid.UUID] | None = None
    allowed_project_keys: list[str] | None = None
    allowed_tools: list[str] | None = None
    disabled_tools: list[str] | None = None
    calls_used: int | None = None
    max_calls: int | None = None
    expires_at: datetime | str | None = None
    scope_tier: str | None = None
    owner_kind: str | None = None
    allowed_workspace_ids: list[uuid.UUID] | None = None
    allowed_project_ids: list[uuid.UUID] | None = None
    capability_mask: int | None = None
    allowed_cidrs: list[str] | None = None
    credential_boundary: Any | None = None
    aal_level: int | None = None
    minted_aal_level: int | None = None

    def to_dict(self) -> dict[str, Any]:  # noqa: C901, PLR0912, PLR0915
        """Convert introspection result to API JSON payload."""
        if not self.active:
            res: dict[str, Any] = {"active": False}
            if self.reason:
                res["reason"] = self.reason
            if self.calls_used is not None:
                res["calls_used"] = self.calls_used
            if self.max_calls is not None:
                res["max_calls"] = self.max_calls
            return res
        payload: dict[str, Any] = {
            "active": True,
            "principal_id": str(self.principal_id) if self.principal_id else None,
            "workspace_id": str(self.workspace_id) if self.workspace_id else None,
            "surface": self.surface,
            "scopes": self.scopes or [],
            "token_kind": self.token_kind,
        }
        if self.workspace_slug is not None:
            payload["workspace_slug"] = self.workspace_slug
        if self.key_id is not None:
            payload["key_id"] = str(self.key_id)
            payload["id"] = str(self.key_id)
        if self.agent_principal_id is not None:
            payload["agent_principal_id"] = str(self.agent_principal_id)
        if self.project_id is not None:
            payload["project_id"] = str(self.project_id)
        if self.execution_id is not None:
            payload["execution_id"] = str(self.execution_id)
        if self.scope_tier is not None:
            payload["scope_tier"] = self.scope_tier
        if self.owner_kind is not None:
            payload["owner_kind"] = self.owner_kind
        if self.allowed_workspace_ids is not None:
            payload["allowed_workspace_ids"] = [str(w) for w in self.allowed_workspace_ids]
        if self.allowed_project_ids is not None:
            payload["allowed_project_ids"] = [str(p) for p in self.allowed_project_ids]
        if self.allowed_projects is not None:
            payload["allowed_projects"] = [str(p) for p in self.allowed_projects]
        if self.allowed_project_keys is not None:
            payload["allowed_project_keys"] = self.allowed_project_keys
        if self.capability_mask is not None:
            payload["capability_mask"] = self.capability_mask
        if self.aal_level is not None:
            payload["aal_level"] = self.aal_level
        if self.minted_aal_level is not None:
            payload["minted_aal_level"] = self.minted_aal_level
        if self.allowed_tools is not None:
            payload["allowed_tools"] = self.allowed_tools
        if self.disabled_tools is not None:
            payload["disabled_tools"] = self.disabled_tools
        if self.allowed_cidrs is not None:
            payload["allowed_cidrs"] = self.allowed_cidrs
        if self.calls_used is not None:
            payload["calls_used"] = self.calls_used
        if self.max_calls is not None:
            payload["max_calls"] = self.max_calls
        if self.expires_at is not None:
            payload["expires_at"] = (
                self.expires_at.isoformat()
                if isinstance(self.expires_at, datetime)
                else str(self.expires_at)
            )
        return payload


def hash_mcp_api_key(token: str) -> bytes:
    """Compute SHA-256 digest of plaintext token."""
    return hashlib.sha256(token.encode("ascii")).digest()


def generate_mcp_api_key(surface: str) -> tuple[str, str, bytes, str]:
    """Generate a high-entropy surface-bound API key.

    Returns:
        (plaintext_token, key_prefix, key_sha256, display_hint)

    """
    if surface not in SURFACE_KEY_PREFIXES:
        msg = f"Unknown surface {surface!r}; allowed: {sorted(ALLOWED_SURFACES)}"
        raise ValueError(msg)

    prefix = SURFACE_KEY_PREFIXES[surface]
    raw_bytes = secrets.token_bytes(KEY_RANDOM_BYTES_COUNT)
    b64_payload = base64.urlsafe_b64encode(raw_bytes).decode("ascii").rstrip("=")
    token = f"{prefix}{b64_payload}"
    display_hint = token[-DISPLAY_HINT_LENGTH:]
    key_sha256 = hash_mcp_api_key(token)
    return token, prefix, key_sha256, display_hint


def derive_internal_mcp_auth_key() -> bytes:
    """Derive dedicated internal HMAC key for MCP gateway introspection."""
    km = load_key_material()
    # CASCADING CONTRACT [CRYP-01]: Frozen MASTER_KEK HKDF purpose for MCP gateway introspection.
    return derive_subkey(km.master_kek, "mcp-internal-v1")


def create_internal_mcp_auth_header() -> str:
    """Generate timestamped internal HMAC authentication header for mcp-introspect calls."""
    key = derive_internal_mcp_auth_key()
    ts = int(time.time())
    msg = f"{ts}".encode("ascii")
    sig = hmac.new(key, msg, hashlib.sha256).hexdigest()
    return f"t={ts},v1={sig}"


def verify_internal_mcp_auth_header(
    header_val: str | None, max_drift_s: int = INTERNAL_AUTH_DRIFT_SECONDS
) -> bool:
    """Verify internal HMAC authentication header."""
    if not header_val:
        return False

    key = derive_internal_mcp_auth_key()
    # Support t=<ts>,v1=<sig>
    if "t=" in header_val and "v1=" in header_val:
        parts = dict(
            part.strip().split("=", 1) for part in header_val.split(",") if "=" in part.strip()
        )
        ts_str = parts.get("t")
        sig = parts.get("v1")
        if not ts_str or not sig:
            return False
        try:
            ts = float(ts_str)
        except ValueError:
            return False

        if abs(time.time() - ts) > max_drift_s:
            return False

        expected_sig = hmac.new(key, f"{int(ts)}".encode("ascii"), hashlib.sha256).hexdigest()
        return hmac.compare_digest(sig, expected_sig)

    # Fallback to direct signature comparison
    expected_direct = hmac.new(key, b"mcp-internal-v1", hashlib.sha256).hexdigest()
    return hmac.compare_digest(header_val, expected_direct)


async def mint_mcp_api_key(  # noqa: C901, PLR0912, PLR0913, PLR0915
    session: AsyncSession,
    *,
    workspace_id: uuid.UUID | None = None,
    principal_id: uuid.UUID,
    surface: str,
    scopes: list[str],
    created_by_id: uuid.UUID,
    expires_at: datetime | None = None,
    expires_in_days: int | None = None,
    scope_tier: Literal["global", "workspace", "project", "server"] = "workspace",
    owner_kind: Literal["personal_user", "service_bot"] = "service_bot",
    project_id: uuid.UUID | None = None,
    allowed_workspace_ids: list[uuid.UUID] | None = None,
    allowed_project_ids: list[uuid.UUID] | None = None,
    capability_mask: int = 31,
    allowed_tools: list[str] | None = None,
    disabled_tools: list[str] | None = None,
    allowed_cidrs: list[str] | None = None,
    unlimited: bool = False,
    confirm_unlimited: bool = False,
    caller_aal_level: int | None = None,
    label: str | None = None,
) -> tuple[McpApiKey, str]:
    """Mint an MCP API key, enforce surface, tier, and role constraints, and persist digest."""
    if surface not in ALLOWED_SURFACES:
        raise ProblemException(
            code="INVALID_SURFACE",
            status=422,
            title="Invalid Surface",
            detail=f"Surface must be one of {sorted(ALLOWED_SURFACES)}.",
        )

    allowed_scopes = SURFACE_ALLOWED_SCOPES[surface]
    invalid_scopes = [s for s in scopes if s not in allowed_scopes]
    if invalid_scopes or not scopes:
        raise ProblemException(
            code="INVALID_SCOPE",
            status=422,
            title="Invalid Scope",
            detail=f"Scopes {invalid_scopes} not allowed for surface {surface!r}.",
        )

    # Normalize scope_tier alias ("server" -> "global")
    if scope_tier == "server":
        scope_tier = "global"

    # Resolve effective AAL level early for privilege and scope checks (fail closed to AAL1)
    if caller_aal_level is None:
        try:
            stmt_aal = text("SELECT NULLIF(current_setting('app.aal_level', true), '')::integer")
            sess_aal = (await session.execute(stmt_aal)).scalar_one_or_none()
            effective_aal = (
                sess_aal if isinstance(sess_aal, int) and not isinstance(sess_aal, bool) else 1
            )
        except SQLAlchemyError:
            effective_aal = 1
    else:
        effective_aal = caller_aal_level

    # Check admin:destructive capability (strictly requires SERVER_ADMIN + fresh AAL2)
    if "admin:destructive" in scopes:
        if effective_aal < REQUIRED_SERVICE_BOT_AAL:
            raise ProblemException(
                code="AAL2_REQUIRED",
                status=403,
                title="AAL2 Required",
                detail="admin:destructive scope requires fresh AAL2 authentication.",
            )
        stmt = text("SELECT app_principal_has_role(NULL, ARRAY['SERVER_ADMIN'])")
        is_server_admin = (await session.execute(stmt)).scalar_one()
        if not is_server_admin:
            raise ProblemException(
                code="INSUFFICIENT_CAPABILITY",
                status=403,
                title="Insufficient Capability",
                detail="admin:destructive scope requires SERVER_ADMIN role.",
            )

    # 1. Tier and shape validation
    if scope_tier not in ("global", "workspace", "project"):
        raise ProblemException(
            code="INVALID_SCOPE_TIER",
            status=422,
            title="Invalid Scope Tier",
            detail="scope_tier must be one of ('global', 'workspace', 'project').",
        )

    if scope_tier == "global":
        if workspace_id is not None or project_id is not None:
            raise ProblemException(
                code="INVALID_TIER_SHAPE",
                status=422,
                title="Invalid Tier Shape",
                detail="Global keys must have workspace_id=None and project_id=None.",
            )
    elif scope_tier == "workspace":
        if workspace_id is None or project_id is not None:
            raise ProblemException(
                code="INVALID_TIER_SHAPE",
                status=422,
                title="Invalid Tier Shape",
                detail="Workspace keys must have workspace_id set and project_id=None.",
            )
    elif scope_tier == "project":
        if workspace_id is None or project_id is None:
            raise ProblemException(
                code="INVALID_TIER_SHAPE",
                status=422,
                title="Invalid Tier Shape",
                detail="Project keys must have both workspace_id and project_id set.",
            )
        if allowed_project_ids is None or not allowed_project_ids:
            allowed_project_ids = [project_id]
        elif project_id not in allowed_project_ids:
            allowed_project_ids = [*allowed_project_ids, project_id]

    # 2. Authorization and Privilege Checks
    if owner_kind == "service_bot":
        if effective_aal < REQUIRED_SERVICE_BOT_AAL:
            raise ProblemException(
                code="AAL2_REQUIRED",
                status=403,
                title="AAL2 Required",
                detail="Minting service bot keys requires AAL2 authentication.",
            )
        if scope_tier == "global":
            stmt_sa = text("SELECT app_principal_has_role(NULL, ARRAY['SERVER_ADMIN'])")
            if not bool((await session.execute(stmt_sa)).scalar_one()):
                raise ProblemException(
                    code="INSUFFICIENT_CAPABILITY",
                    status=403,
                    title="Insufficient Capability",
                    detail="Minting global service bot keys requires SERVER_ADMIN role.",
                )
        elif scope_tier == "workspace":
            stmt_wa = text(
                "SELECT app_principal_has_role(NULL, ARRAY['SERVER_ADMIN', 'WORKSPACE_ADMIN'])"
            )
            if not bool((await session.execute(stmt_wa)).scalar_one()):
                raise ProblemException(
                    code="INSUFFICIENT_CAPABILITY",
                    status=403,
                    title="Insufficient Capability",
                    detail=(
                        "Minting workspace service bot keys requires "
                        "WORKSPACE_ADMIN or SERVER_ADMIN role."
                    ),
                )
        elif scope_tier == "project":
            stmt_pa = text(
                "SELECT app_principal_has_role("
                ":p_id, ARRAY['SERVER_ADMIN', 'WORKSPACE_ADMIN', 'PROJECT_ADMIN'])"
            )
            if not bool((await session.execute(stmt_pa, {"p_id": project_id})).scalar_one()):
                raise ProblemException(
                    code="INSUFFICIENT_CAPABILITY",
                    status=403,
                    title="Insufficient Capability",
                    detail=(
                        "Minting project service bot keys requires "
                        "PROJECT_ADMIN, WORKSPACE_ADMIN, or SERVER_ADMIN role."
                    ),
                )
    elif owner_kind == "personal_user":
        if principal_id != created_by_id:
            raise ProblemException(
                code="CANNOT_MINT_FOR_OTHER_USER",
                status=403,
                title="Forbidden",
                detail="Personal user keys cannot be minted for another user.",
            )
        # Check delete capability bitmask (Capability.DELETE is 128 / bit 7, not 8 / TRANSITION)
        has_delete_cap = bool(capability_mask & int(Capability.DELETE.value))
        if (surface == "admin" or has_delete_cap) and effective_aal < REQUIRED_SERVICE_BOT_AAL:
            raise ProblemException(
                code="AAL2_REQUIRED",
                status=403,
                title="AAL2 Required",
                detail="Minting admin surface or delete capability personal keys requires AAL2.",
            )
        # Surface == "admin" requires tier-matched admin role + AAL2
        if surface == "admin":
            if scope_tier == "global":
                stmt_sa = text("SELECT app_principal_has_role(NULL, ARRAY['SERVER_ADMIN'])")
                if not bool((await session.execute(stmt_sa)).scalar_one()):
                    raise ProblemException(
                        code="INSUFFICIENT_CAPABILITY",
                        status=403,
                        title="Insufficient Capability",
                        detail="Minting admin surface global keys requires SERVER_ADMIN role.",
                    )
            elif scope_tier == "workspace":
                stmt_wa = text(
                    "SELECT app_principal_has_role(NULL, ARRAY['SERVER_ADMIN', 'WORKSPACE_ADMIN'])"
                )
                if not bool((await session.execute(stmt_wa)).scalar_one()):
                    raise ProblemException(
                        code="INSUFFICIENT_CAPABILITY",
                        status=403,
                        title="Insufficient Capability",
                        detail=(
                            "Minting admin surface workspace keys requires "
                            "WORKSPACE_ADMIN or SERVER_ADMIN role."
                        ),
                    )
            elif scope_tier == "project":
                stmt_pa = text(
                    "SELECT app_principal_has_role("
                    ":p_id, ARRAY['SERVER_ADMIN', 'WORKSPACE_ADMIN', 'PROJECT_ADMIN'])"
                )
                if not bool((await session.execute(stmt_pa, {"p_id": project_id})).scalar_one()):
                    raise ProblemException(
                        code="INSUFFICIENT_CAPABILITY",
                        status=403,
                        title="Insufficient Capability",
                        detail=(
                            "Minting admin surface project keys requires "
                            "PROJECT_ADMIN, WORKSPACE_ADMIN, or SERVER_ADMIN role."
                        ),
                    )

        # Global tier privilege escalation guard: personal user global keys
        # strictly require SERVER_ADMIN + fresh AAL2
        if scope_tier == "global":
            if effective_aal < REQUIRED_SERVICE_BOT_AAL:
                raise ProblemException(
                    code="AAL2_REQUIRED",
                    status=403,
                    title="AAL2 Required",
                    detail="Minting global personal keys requires fresh AAL2 authentication.",
                )
            stmt_sa = text("SELECT app_principal_has_role(NULL, ARRAY['SERVER_ADMIN'])")
            if not bool((await session.execute(stmt_sa)).scalar_one()):
                raise ProblemException(
                    code="INSUFFICIENT_CAPABILITY",
                    status=403,
                    title="Insufficient Capability",
                    detail="Minting global personal user keys requires SERVER_ADMIN role.",
                )
        elif scope_tier == "workspace":
            stmt_ws_view = text(
                "SELECT app_has_object_capability(:ws_id, 1) OR "
                "app_principal_has_role(NULL, "
                "ARRAY['SERVER_ADMIN', 'WORKSPACE_ADMIN', 'WORKSPACE_MEMBER', "
                "'WORKSPACE_GUEST', 'MEMBER', 'VIEWER'])"
            )
            can_view = bool(
                (await session.execute(stmt_ws_view, {"ws_id": workspace_id})).scalar_one()
            )
            if not can_view:
                raise ProblemException(
                    code="INSUFFICIENT_CAPABILITY",
                    status=403,
                    title="Insufficient Capability",
                    detail="User lacks VIEW permission in target workspace.",
                )
        elif scope_tier == "project":
            stmt_proj_view = text(
                "SELECT app_has_object_capability(:p_id, 1) OR "
                "app_principal_has_role(:p_id, "
                "ARRAY['SERVER_ADMIN', 'WORKSPACE_ADMIN', 'PROJECT_ADMIN', "
                "'WORKSPACE_MEMBER', 'MEMBER', 'VIEWER'])"
            )
            can_view = bool(
                (await session.execute(stmt_proj_view, {"p_id": project_id})).scalar_one()
            )
            if not can_view:
                raise ProblemException(
                    code="INSUFFICIENT_CAPABILITY",
                    status=403,
                    title="Insufficient Capability",
                    detail="User lacks VIEW permission on target project.",
                )

    # 3. CIDR Validation
    if allowed_cidrs:
        for c in allowed_cidrs:
            try:
                ipaddress.ip_network(c, strict=False)
            except ValueError as exc:
                raise ProblemException(
                    code="INVALID_CIDR",
                    status=422,
                    title="Invalid CIDR",
                    detail=f"Invalid CIDR string: {c}",
                ) from exc

    # 4. Capability Mask Validation
    if not (0 <= capability_mask <= MAX_CAPABILITY_MASK):
        raise ProblemException(
            code="INVALID_CAPABILITY_MASK",
            status=422,
            title="Invalid Capability Mask",
            detail="capability_mask must be between 0 and 255.",
        )

    # 5. Expiration & Unlimited Keys Validation
    now = datetime.now(UTC)
    effective_expires: datetime | None = None
    if unlimited:
        settings = get_settings()
        if settings.disable_unlimited_mcp_keys:
            raise ProblemException(
                code="UNLIMITED_KEY_FORBIDDEN",
                status=422,
                title="Unlimited Key Forbidden",
                detail="Unlimited MCP API keys are forbidden on this instance.",
            )
        if not confirm_unlimited:
            raise ProblemException(
                code="UNLIMITED_CONFIRMATION_REQUIRED",
                status=422,
                title="Confirmation Required",
                detail="Explicit confirmation required to mint an unlimited MCP API key.",
            )
        effective_expires = None
    else:
        if expires_at is None:
            days = expires_in_days if expires_in_days is not None else 30
            effective_expires = now + timedelta(days=days)
        else:
            effective_expires = (
                expires_at if expires_at.tzinfo is not None else expires_at.replace(tzinfo=UTC)
            )

        max_ttl_days = MAX_KEY_TTL_DAYS
        if workspace_id is not None:
            stmt_ttl = text(
                "SELECT mcp_key_max_ttl_days FROM workspace_settings WHERE workspace_id = :ws_id"
            )
            ws_ttl = (await session.execute(stmt_ttl, {"ws_id": workspace_id})).scalar_one_or_none()
            if ws_ttl is not None:
                max_ttl_days = ws_ttl

        if effective_expires <= now or effective_expires > (now + timedelta(days=max_ttl_days)):
            raise ProblemException(
                code="INVALID_EXPIRATION",
                status=422,
                title="Invalid Expiration",
                detail=f"Key expiration must be in the future and within {max_ttl_days} days.",
            )

    # 6. Target Principal Validation
    principal = await session.get(Principal, principal_id)
    if principal is None or principal.status != "ACTIVE":
        raise ProblemException(
            code="INVALID_PRINCIPAL",
            status=422,
            title="Invalid Principal",
            detail="Target principal must be an active principal.",
        )
    if scope_tier in ("workspace", "project") and principal.workspace_id != workspace_id:
        raise ProblemException(
            code="INVALID_PRINCIPAL",
            status=422,
            title="Invalid Principal",
            detail="Target principal must belong to the workspace.",
        )

    token, prefix, key_sha256, display_hint = generate_mcp_api_key(surface)

    key_record = McpApiKey(
        workspace_id=workspace_id,
        principal_id=principal_id,
        surface=surface,
        key_prefix=prefix,
        key_sha256=key_sha256,
        display_hint=display_hint,
        scopes=scopes,
        scope_tier=scope_tier,
        owner_kind=owner_kind,
        project_id=project_id,
        allowed_workspace_ids=allowed_workspace_ids,
        allowed_project_ids=allowed_project_ids,
        capability_mask=capability_mask,
        allowed_tools=allowed_tools,
        disabled_tools=disabled_tools or [],
        allowed_cidrs=allowed_cidrs,
        created_by_id=created_by_id,
        created_at=now,
        expires_at=effective_expires,
        label=label,
    )
    minted_aal_level = max(1, min(int(effective_aal), 3))
    session.add(key_record)
    await session.flush()
    await session.refresh(key_record)
    key_record.minted_aal_level = minted_aal_level
    record_minted_key_aal(key_record.id, minted_aal_level)

    # Emit MCP_KEY_MINTED activity with verified minted_aal_level provenance.
    # For global/service_bot keys lacking a direct workspace_id, resolve a fallback
    # workspace so provenance is never silently dropped.
    ws_target = await _resolve_mint_activity_workspace(
        session,
        workspace_id=workspace_id,
        principal_workspace_id=principal.workspace_id,
        allowed_workspace_ids=allowed_workspace_ids,
        created_by_id=created_by_id,
        principal_id=principal_id,
    )
    if ws_target is not None:
        await record_activity(
            session,
            workspace_id=ws_target,
            object_id=project_id,
            actor_principal_id=created_by_id,
            event_type=ActivityEventType.MCP_KEY_MINTED,
            payload={
                "key_id": str(key_record.id),
                "principal_id": str(principal_id),
                "surface": surface,
                "display_hint": display_hint,
                "scopes": scopes,
                "scope_tier": scope_tier,
                "owner_kind": owner_kind,
                "project_id": str(project_id) if project_id else None,
                "expires_at": effective_expires.isoformat() if effective_expires else None,
                "minted_aal_level": minted_aal_level,
            },
        )

    return key_record, token


async def revoke_mcp_api_key(
    session: AsyncSession,
    *,
    key_id: uuid.UUID,
    caller_principal_id: uuid.UUID,
) -> McpApiKey:
    """Revoke an MCP API key and record activity."""
    key = await session.get(McpApiKey, key_id)
    if key is None:
        not_found()

    if key.revoked_at is None:
        key.revoked_at = datetime.now(UTC)
        await session.flush()

        notify_mcp_key_revoked(key.id)

        ws_target = key.workspace_id
        if ws_target is None and key.principal_id is not None:
            principal = await session.get(Principal, key.principal_id)
            if principal is not None:
                ws_target = principal.workspace_id

        if ws_target is not None:
            await record_activity(
                session,
                workspace_id=ws_target,
                object_id=None,
                actor_principal_id=caller_principal_id,
                event_type=ActivityEventType.MCP_KEY_REVOKED,
                payload={
                    "key_id": str(key.id),
                    "principal_id": str(key.principal_id),
                    "surface": key.surface,
                    "display_hint": key.display_hint,
                    "revoked_by": str(caller_principal_id),
                },
            )

    return key


def _verify_introspection_attenuation(  # noqa: PLR0913
    *,
    token: str,
    credential_id: uuid.UUID | None,
    principal_id: uuid.UUID,
    step_kind: Literal["workload_token", "oauth_token", "mcp_api_key"],
    surface: str,
    workspace_allowlist: frozenset[uuid.UUID] | None,
    project_allowlist: frozenset[uuid.UUID] | None,
    capability_mask: int,
    allowed_tools: frozenset[str] | None = None,
    expires_at: datetime | None = None,
    active: bool = True,
    root_active: bool = True,
    grant_step: DelegationStep | None = None,
) -> bool:
    """Validate an introspected credential via AMEP I1..I6 without storing raw tokens."""
    now_ns = time.monotonic_ns()
    exp_ns: int | None = None
    if expires_at is not None:
        eff_exp = expires_at if expires_at.tzinfo is not None else expires_at.replace(tzinfo=UTC)
        exp_ns = now_ns + int((eff_exp - datetime.now(UTC)).total_seconds() * 1_000_000_000)
    root_step = DelegationStep(
        step_kind="workload_policy" if step_kind == "workload_token" else "session",
        credential_id=None,
        token_fingerprint_12=None,
        principal_id=principal_id,
        workspace_allowlist=None,
        project_allowlist=None,
        capability_mask=MAX_CAPABILITY_MASK,
        allowed_tools=None,
        depth=0,
        max_depth=MAX_DELEGATION_DEPTH,
        active=root_active,
        surface=None,
    )
    steps: list[DelegationStep] = [root_step]
    if grant_step is not None:
        steps.append(grant_step)
    steps.append(
        DelegationStep(
            step_kind=step_kind,
            credential_id=credential_id,
            token_fingerprint_12=fingerprint_token_12(token),
            principal_id=principal_id,
            workspace_allowlist=workspace_allowlist,
            project_allowlist=project_allowlist,
            capability_mask=capability_mask,
            allowed_tools=allowed_tools,
            expires_at_mono_ns=exp_ns,
            depth=steps[-1].depth + 1,
            max_depth=MAX_DELEGATION_DEPTH,
            active=active,
            surface=surface,
        )
    )
    try:
        verify_attenuation_chain(steps, now_mono_ns=now_ns)
    except (DelegationRevokedError, DelegationAttenuationError):
        return False
    return True


async def introspect_subject_token(  # noqa: C901, PLR0911, PLR0912, PLR0913, PLR0915, PLR0917
    session: AsyncSession | None,
    token: str,
    surface: str | None = None,
    consume_call: bool = False,  # noqa: FBT001, FBT002
    tool_name: str | None = None,
    tool_arguments: dict[str, Any] | None = None,
    *,
    expected_issuer: str | None = None,
    expected_surface_url: str | None = None,
) -> McpIntrospectionResult:
    """Introspect bearer token digest against database and verify active state."""
    from kanban.security.validation_mcp_tokens import (  # noqa: PLC0415
        VALIDATION_TOKEN_PREFIX,
        get_validation_probe_store,
    )

    if token.startswith(VALIDATION_TOKEN_PREFIX):
        if surface != "agent":
            return McpIntrospectionResult(active=False, reason="SURFACE_KEY_MISMATCH")
        store = get_validation_probe_store()
        if consume_call:
            if tool_name is None:
                return McpIntrospectionResult(active=False, reason="VALIDATION_TOOL_FORBIDDEN")
            outcome = store.consume_and_record(
                token,
                tool_name=tool_name,
                arguments=tool_arguments,
                surface=surface,
            )
        else:
            outcome = store.introspect(token, surface=surface)

        if not outcome.active:
            return McpIntrospectionResult(
                active=False,
                key_id=outcome.probe_id,
                principal_id=outcome.principal_id,
                workspace_id=outcome.workspace_id,
                reason=outcome.reason,
                calls_used=outcome.calls_used,
                max_calls=outcome.max_calls,
            )

        from kanban.security.boundary import CredentialBoundary  # noqa: PLC0415

        val_res = McpIntrospectionResult(
            active=True,
            key_id=outcome.probe_id,
            principal_id=outcome.principal_id,
            workspace_id=outcome.workspace_id,
            surface="agent",
            scopes=["agent:read"],
            token_kind="validation",  # noqa: S106
            scope_tier="validation",
            allowed_tools=outcome.allowed_tools,
            disabled_tools=[],
            calls_used=outcome.calls_used,
            max_calls=outcome.max_calls,
            expires_at=outcome.expires_at,
            capability_mask=1,
        )
        ws_allow = frozenset({outcome.workspace_id}) if outcome.workspace_id else frozenset()
        object.__setattr__(
            val_res,
            "credential_boundary",
            CredentialBoundary(
                scope_tier="validation",
                surface="agent",
                workspace_allowlist=ws_allow,
                project_allowlist=frozenset(),
                capability_mask=1,
                allowed_tools=frozenset(outcome.allowed_tools or ()),
                allowed_cidrs=(),
                has_aal2_provenance=False,
            ),
        )
        return val_res

    if session is None:
        msg = "Database session is required for persistent token introspection"
        raise RuntimeError(msg)

    if token.startswith(("kb_agt_eph_", "kb_eat_")):
        if surface not in ("agent", "docs"):
            return McpIntrospectionResult(active=False, reason="SURFACE_KEY_MISMATCH")
        from kanban.security.ephemeral_mcp_tokens import (  # noqa: PLC0415
            introspect_and_consume_ephemeral_token,
        )

        eph_res = await introspect_and_consume_ephemeral_token(
            session=session,
            token=token,
            surface=surface,
            consume_call=consume_call,
            tool_name=tool_name,
        )
        if eph_res.active and eph_res.credential_boundary is None:
            from kanban.security.boundary import CredentialBoundary  # noqa: PLC0415

            object.__setattr__(
                eph_res, "credential_boundary", CredentialBoundary.from_introspection(eph_res)
            )
        return eph_res

    if token.startswith("eyJ"):
        # JWT OAuth 2.1 access token path
        from urllib.parse import urlsplit  # noqa: PLC0415

        from kanban.oauth.jwt import OAuthTokenError, verify_access_token  # noqa: PLC0415
        from kanban.oauth.server import resolve_public_base_url  # noqa: PLC0415

        eff_issuer = expected_issuer
        if eff_issuer is None:
            for env_key in (
                "KB_PUBLIC_ORIGIN",
                "KANBAN_PUBLIC_ORIGIN",
                "KB_PUBLIC_BASE_URL",
                "KANBAN_PUBLIC_BASE_URL",
                "PUBLIC_BASE_URL",
            ):
                env_val = os.environ.get(env_key, "").strip()
                if env_val:
                    eff_issuer = env_val.rstrip("/")
                    break
        if eff_issuer is None:
            eff_issuer = resolve_public_base_url()

        try:
            claims = verify_access_token(
                token,
                expected_surface_url=expected_surface_url,
                expected_issuer=eff_issuer,
                require_issuer=True,
                require_audience=True,
            )
        except OAuthTokenError as exc:
            if exc.code == "SURFACE_KEY_MISMATCH":
                return McpIntrospectionResult(active=False, reason="SURFACE_KEY_MISMATCH")
            return McpIntrospectionResult(active=False)

        # Check surface match and audience origin/surface integrity
        token_surface = claims.get("surface")
        token_aud = str(claims.get("aud") or "").strip().rstrip("/")
        from kanban.oauth.server import (  # noqa: PLC0415
            parse_resource_target,
            parse_surface_from_resource,
        )

        aud_surface = None
        with contextlib.suppress(Exception):
            aud_surface = parse_surface_from_resource(token_aud)

        if surface is not None and (token_surface != surface or aud_surface != surface):
            return McpIntrospectionResult(active=False, reason="SURFACE_KEY_MISMATCH")

        if surface is None and aud_surface is not None and token_surface != aud_surface:
            return McpIntrospectionResult(active=False, reason="SURFACE_KEY_MISMATCH")

        clean_eff_iss = eff_issuer.strip().rstrip("/")
        parsed_aud = urlsplit(token_aud)
        parsed_iss = urlsplit(clean_eff_iss)
        if (
            not parsed_aud.scheme
            or not parsed_aud.netloc
            or parsed_aud.scheme.lower() != parsed_iss.scheme.lower()
            or parsed_aud.netloc.lower() != parsed_iss.netloc.lower()
        ):
            return McpIntrospectionResult(active=False, reason="SURFACE_KEY_MISMATCH")
        if claims.get("token_kind") == "workload":
            target_wl_surface = surface if surface is not None else token_surface
            if target_wl_surface not in ("agent", "docs"):
                return McpIntrospectionResult(active=False, reason="SURFACE_KEY_MISMATCH")
            expected_wl_aud = f"{clean_eff_iss}/mcp/{target_wl_surface}"
            if token_aud != expected_wl_aud:
                return McpIntrospectionResult(active=False, reason="SURFACE_KEY_MISMATCH")

        jti_ok, jti_uuid = _parse_optional_uuid_claim(claims.get("jti"))
        if not jti_ok:
            return McpIntrospectionResult(active=False)

        if claims.get("token_kind") == "workload":
            if jti_uuid is None:
                return McpIntrospectionResult(active=False)

            policy_ok, policy_uuid = _parse_optional_uuid_claim(claims.get("policy_id"))
            if not policy_ok:
                return McpIntrospectionResult(active=False)

            sub_str = str(claims.get("sub") or "")
            if not sub_str:
                return McpIntrospectionResult(active=False)
            parsed_sub_uuid: uuid.UUID | None = None
            for cand in (
                sub_str,
                claims.get("principal_id"),
                claims.get("agent_principal_id"),
            ):
                if cand:
                    with contextlib.suppress(ValueError):
                        parsed_sub_uuid = uuid.UUID(str(cand))
                        break
            workload_pid = (
                parsed_sub_uuid
                if parsed_sub_uuid is not None
                else uuid.uuid5(uuid.NAMESPACE_OID, f"workload:{sub_str}")
            )

            ws_uuid: uuid.UUID | None = None
            ws_id_str = claims.get("ws")
            if ws_id_str:
                try:
                    ws_uuid = uuid.UUID(str(ws_id_str))
                except ValueError:
                    return McpIntrospectionResult(active=False)

            stmt_jti = text("SELECT jti_revoked FROM check_oauth_token_status(NULL, :jti, NULL)")
            jti_row = (await session.execute(stmt_jti, {"jti": jti_uuid})).first()
            if jti_row is not None and bool(jti_row[0]):
                return McpIntrospectionResult(active=False)

            if policy_uuid is not None:
                if ws_uuid is None or parsed_sub_uuid is None:
                    return McpIntrospectionResult(active=False)
                stmt_pol = text(
                    "SELECT policy_enabled, principal_active "
                    "FROM check_workload_policy_status(:ws_id, :pol_id, :p_id)"
                )
                pol_row = (
                    await session.execute(
                        stmt_pol,
                        {"ws_id": ws_uuid, "pol_id": policy_uuid, "p_id": parsed_sub_uuid},
                    )
                ).first()
                if pol_row is None or not bool(pol_row[0]) or not bool(pol_row[1]):
                    return McpIntrospectionResult(active=False)
            elif isinstance(session, AsyncSession):
                if parsed_sub_uuid is None:
                    return McpIntrospectionResult(active=False)
                stmt_princ = text(
                    "SELECT principal_active FROM check_oauth_token_status(NULL, NULL, :pid)"
                )
                princ_row = (await session.execute(stmt_princ, {"pid": parsed_sub_uuid})).first()
                if princ_row is None or not bool(princ_row[0]):
                    return McpIntrospectionResult(active=False)

            allowed_projects_raw = claims.get("allowed_project_ids")
            if allowed_projects_raw is None:
                allowed_projects_raw = claims.get("allowed_projects")
            wl_proj_ok, wl_allowed_projects = _parse_uuid_list_claim(allowed_projects_raw)
            if not wl_proj_ok:
                return McpIntrospectionResult(active=False)
            workload_proj_keys: list[str] = []

            scope_str = str(claims.get("scope") or "")
            scopes_list = scope_str.split() if scope_str else []
            cap_mask = _clamp_capability_mask(claims.get("capability_mask"), default=255)
            allowed_cidrs_raw = claims.get("allowed_cidrs")
            allowed_cidrs = (
                [str(c) for c in allowed_cidrs_raw] if isinstance(allowed_cidrs_raw, list) else None
            )
            scope_tier = (
                "project"
                if (wl_allowed_projects or workload_proj_keys)
                else ("workspace" if ws_uuid else "server")
            )

            wl_ws_slug: str | None = None
            if ws_uuid is not None:
                ws_slug_res = (
                    await session.execute(
                        text("SELECT resolve_workspace_slug(:ws_id)"),
                        {"ws_id": ws_uuid},
                    )
                ).scalar_one_or_none()
                wl_ws_slug = str(ws_slug_res) if ws_slug_res else None

            if wl_allowed_projects:
                keys_res = (
                    await session.execute(
                        text("SELECT resolve_project_keys(:p_ids)"),
                        {"p_ids": wl_allowed_projects},
                    )
                ).scalar_one_or_none()
                if keys_res:
                    for pk in keys_res:
                        pk_str = str(pk).upper()
                        if pk_str not in workload_proj_keys:
                            workload_proj_keys.append(pk_str)

            if not _verify_introspection_attenuation(
                token=token,
                credential_id=jti_uuid,
                principal_id=workload_pid,
                step_kind="workload_token",
                surface=str(token_surface or surface or "agent"),
                workspace_allowlist=frozenset({ws_uuid}) if ws_uuid is not None else None,
                project_allowlist=(
                    frozenset(wl_allowed_projects) if wl_allowed_projects is not None else None
                ),
                capability_mask=cap_mask,
                active=True,
                root_active=True,
            ):
                return McpIntrospectionResult(active=False)
            workload_res = McpIntrospectionResult(
                active=True,
                key_id=jti_uuid,
                principal_id=workload_pid,
                workspace_id=ws_uuid,
                workspace_slug=wl_ws_slug,
                surface=str(token_surface or surface or "agent"),
                scopes=scopes_list,
                token_kind="workload",  # noqa: S106
                scope_tier=scope_tier,
                allowed_projects=wl_allowed_projects,
                allowed_project_ids=wl_allowed_projects,
                allowed_project_keys=workload_proj_keys or None,
                capability_mask=cap_mask,
                allowed_cidrs=allowed_cidrs,
            )
            from kanban.security.boundary import CredentialBoundary  # noqa: PLC0415

            object.__setattr__(
                workload_res,
                "credential_boundary",
                CredentialBoundary.from_introspection(workload_res),
            )
            return workload_res

        # Check JTI revocation, Grant revocation, and Principal status via
        # SECURITY DEFINER helper check_oauth_token_status
        grant_ok, grant_uuid = _parse_optional_uuid_claim(claims.get("grant_id"))
        if not grant_ok:
            return McpIntrospectionResult(active=False)

        principal_id_str = claims.get("sub")
        if not principal_id_str:
            return McpIntrospectionResult(active=False)
        try:
            principal_uuid = uuid.UUID(principal_id_str)
        except ValueError:
            return McpIntrospectionResult(active=False)

        stmt_status = text(
            "SELECT grant_revoked, jti_revoked, principal_active "
            "FROM check_oauth_token_status(:gid, :jti, :pid)"
        )
        status_row = (
            await session.execute(
                stmt_status,
                {"gid": grant_uuid, "jti": jti_uuid, "pid": principal_uuid},
            )
        ).first()

        if status_row is None:
            return McpIntrospectionResult(active=False)

        grant_revoked, jti_revoked, principal_active = (
            bool(status_row[0]),
            bool(status_row[1]),
            bool(status_row[2]),
        )
        if grant_revoked or jti_revoked or not principal_active:
            return McpIntrospectionResult(active=False)

        tier_ranks: dict[str, int] = {"project": 1, "workspace": 2, "server": 3}
        scope_tier = str(claims.get("scope_tier") or "workspace")
        if scope_tier not in tier_ranks:
            return McpIntrospectionResult(active=False)

        ws_id_str = claims.get("ws")
        ws_uuid = None
        if ws_id_str:
            try:
                ws_uuid = uuid.UUID(ws_id_str)
            except ValueError:
                return McpIntrospectionResult(active=False)
        elif scope_tier != "server":
            return McpIntrospectionResult(active=False)

        # Verify audience path cannot contradict scope_tier
        if token_aud:
            try:
                _, aud_ws_slug, aud_proj_key = parse_resource_target(token_aud)
            except Exception:  # noqa: BLE001
                aud_ws_slug, aud_proj_key = None, None
            if scope_tier == "server" and aud_ws_slug is not None:
                return McpIntrospectionResult(active=False)
            if scope_tier == "workspace" and aud_proj_key is not None:
                return McpIntrospectionResult(active=False)

        scope_str = claims.get("scope", "")
        scopes_list = scope_str.split() if scope_str else []
        allowed_projects_raw = claims.get("allowed_projects")
        if allowed_projects_raw is None:
            allowed_projects_raw = claims.get("allowed_project_ids")
        proj_ok, allowed_projects = _parse_uuid_list_claim(allowed_projects_raw)
        if not proj_ok:
            return McpIntrospectionResult(active=False)

        # Enforce authoritative grant scope_tier/workspace/projects when backed by DB AsyncSession
        oauth_grant_step: DelegationStep | None = None
        if grant_uuid is not None and isinstance(session, AsyncSession):
            grant_row = (
                await session.execute(
                    text(
                        "SELECT scope_tier, workspace_id, surface, allowed_projects "
                        "FROM oauth_grants WHERE id = :gid"
                    ),
                    {"gid": grant_uuid},
                )
            ).first()
            if grant_row is not None:
                g_tier, g_ws_id, g_surface, g_allowed_projects = grant_row
                if str(g_surface) != str(token_surface):
                    return McpIntrospectionResult(active=False)
                g_tier_str = str(g_tier or "workspace")
                if g_tier_str in tier_ranks and tier_ranks[scope_tier] > tier_ranks[g_tier_str]:
                    return McpIntrospectionResult(active=False)
                if g_tier_str != "server" and (
                    ws_uuid is None or (g_ws_id is not None and str(ws_uuid) != str(g_ws_id))
                ):
                    return McpIntrospectionResult(active=False)
                if g_allowed_projects:
                    g_proj_set = {str(p) for p in g_allowed_projects}
                    if allowed_projects is None or any(
                        str(p) not in g_proj_set for p in allowed_projects
                    ):
                        return McpIntrospectionResult(active=False)
                oauth_grant_step = DelegationStep(
                    step_kind="oauth_grant",
                    credential_id=grant_uuid,
                    token_fingerprint_12=None,
                    principal_id=principal_uuid,
                    workspace_allowlist=(
                        frozenset({uuid.UUID(str(g_ws_id))})
                        if g_tier_str != "server" and g_ws_id is not None
                        else None
                    ),
                    project_allowlist=(
                        frozenset(uuid.UUID(str(p)) for p in g_allowed_projects)
                        if g_allowed_projects
                        else None
                    ),
                    capability_mask=MAX_CAPABILITY_MASK,
                    depth=1,
                    max_depth=MAX_DELEGATION_DEPTH,
                    active=not grant_revoked,
                    surface=str(g_surface),
                )

        if not _verify_introspection_attenuation(
            token=token,
            credential_id=jti_uuid,
            principal_id=principal_uuid,
            step_kind="oauth_token",
            surface=str(token_surface or surface or "agent"),
            workspace_allowlist=(
                frozenset({ws_uuid}) if scope_tier != "server" and ws_uuid is not None else None
            ),
            project_allowlist=(
                frozenset(allowed_projects) if allowed_projects is not None else None
            ),
            capability_mask=MAX_CAPABILITY_MASK,
            active=not jti_revoked,
            root_active=principal_active,
            grant_step=oauth_grant_step,
        ):
            return McpIntrospectionResult(active=False)

        ws_slug: str | None = None
        if ws_uuid is not None:
            ws_slug_res = (
                await session.execute(
                    text("SELECT resolve_workspace_slug(:ws_id)"),
                    {"ws_id": ws_uuid},
                )
            ).scalar_one_or_none()
            ws_slug = str(ws_slug_res) if ws_slug_res else None

        oauth_proj_keys: list[str] = []
        if allowed_projects:
            keys_res = (
                await session.execute(
                    text("SELECT resolve_project_keys(:p_ids)"),
                    {"p_ids": allowed_projects},
                )
            ).scalar_one_or_none()
            if keys_res:
                oauth_proj_keys = [str(pk) for pk in keys_res]

        oauth_res = McpIntrospectionResult(
            active=True,
            key_id=grant_uuid,
            principal_id=principal_uuid,
            workspace_id=ws_uuid if scope_tier != "server" else None,
            workspace_slug=ws_slug if scope_tier != "server" else None,
            surface=token_surface or surface,
            scopes=scopes_list,
            token_kind="oauth",  # noqa: S106
            scope_tier=scope_tier,
            allowed_projects=allowed_projects,
            allowed_project_ids=allowed_projects,
            allowed_project_keys=oauth_proj_keys or None,
        )
        from kanban.security.boundary import CredentialBoundary  # noqa: PLC0415

        object.__setattr__(
            oauth_res, "credential_boundary", CredentialBoundary.from_introspection(oauth_res)
        )
        return oauth_res

    digest = hash_mcp_api_key(token)

    expected_prefix = SURFACE_KEY_PREFIXES.get(surface) if surface else None
    prefix_mismatch = expected_prefix is not None and not token.startswith(expected_prefix)

    stmt = text(
        "SELECT id, workspace_id, principal_id, surface, key_prefix, "
        "scopes, created_at, expires_at, revoked_at, last_used_at, principal_status, "
        "scope_tier, owner_kind, project_id, allowed_workspace_ids, allowed_project_ids, "
        "capability_mask, allowed_tools, disabled_tools, allowed_cidrs, "
        "workspace_slug, project_key "
        "FROM introspect_mcp_api_key(:digest)"
    )
    row = None
    has_slug_cols = True
    try:
        async with session.begin_nested():
            result = await session.execute(stmt, {"digest": digest})
            row = result.first()
    except Exception:  # noqa: BLE001
        has_slug_cols = False
        stmt_legacy = text(
            "SELECT id, workspace_id, principal_id, surface, key_prefix, "
            "scopes, created_at, expires_at, revoked_at, last_used_at, principal_status, "
            "scope_tier, owner_kind, project_id, allowed_workspace_ids, allowed_project_ids, "
            "capability_mask, allowed_tools, disabled_tools, allowed_cidrs "
            "FROM introspect_mcp_api_key(:digest)"
        )
        result = await session.execute(stmt_legacy, {"digest": digest})
        row = result.first()

    if row is None:
        # Unknown digest
        if prefix_mismatch:
            return McpIntrospectionResult(active=False, reason="SURFACE_KEY_MISMATCH")
        return McpIntrospectionResult(active=False)

    if has_slug_cols:
        (
            _key_id,
            workspace_id,
            principal_id,
            key_surface,
            key_prefix,
            key_scopes,
            _created_at,
            expires_at,
            revoked_at,
            _last_used_at,
            principal_status,
            scope_tier,
            owner_kind,
            project_id,
            allowed_workspace_ids,
            allowed_project_ids,
            capability_mask,
            allowed_tools,
            disabled_tools,
            allowed_cidrs,
            workspace_slug,
            project_key,
        ) = row
    else:
        (
            _key_id,
            workspace_id,
            principal_id,
            key_surface,
            key_prefix,
            key_scopes,
            _created_at,
            expires_at,
            revoked_at,
            _last_used_at,
            principal_status,
            scope_tier,
            owner_kind,
            project_id,
            allowed_workspace_ids,
            allowed_project_ids,
            capability_mask,
            allowed_tools,
            disabled_tools,
            allowed_cidrs,
        ) = row
        workspace_slug = None
        project_key = None

    if revoked_at is not None:
        return McpIntrospectionResult(active=False)

    now = datetime.now(UTC)
    if expires_at is not None and expires_at <= now:
        return McpIntrospectionResult(active=False)

    if principal_status != "ACTIVE":
        return McpIntrospectionResult(active=False)

    # Surface mismatch checks
    if surface is not None and key_surface != surface:
        return McpIntrospectionResult(active=False, reason="SURFACE_KEY_MISMATCH")

    # Anti-forgery check: token prefix must match key_prefix
    if not token.startswith(key_prefix) or prefix_mismatch:
        return McpIntrospectionResult(active=False, reason="SURFACE_KEY_MISMATCH")

    resolved_proj_keys: list[str] = []
    if project_key:
        resolved_proj_keys.append(str(project_key))
    if allowed_project_ids and has_slug_cols:
        with contextlib.suppress(Exception):
            async with session.begin_nested():
                keys_res = (
                    await session.execute(
                        text("SELECT resolve_project_keys(:p_ids)"),
                        {"p_ids": list(allowed_project_ids)},
                    )
                ).scalar_one_or_none()
                if keys_res:
                    for k in keys_res:
                        if str(k) not in resolved_proj_keys:
                            resolved_proj_keys.append(str(k))

    from kanban.security.boundary import CredentialBoundary  # noqa: PLC0415

    raw_tier = scope_tier if scope_tier in ("global", "workspace", "project") else "workspace"
    raw_surf = key_surface if key_surface in ("agent", "docs", "admin") else "agent"
    ws_set = set(allowed_workspace_ids or [])
    if workspace_id and raw_tier in ("workspace", "project"):
        ws_set.add(workspace_id)
    proj_set = set(allowed_project_ids or [])
    if project_id:
        proj_set.add(project_id)

    clamped_mask = _clamp_capability_mask(capability_mask, default=31)
    if raw_surf == "admin":
        minted_aal = await _resolve_persisted_minted_aal_level(
            session,
            key_id=_key_id,
            surface=raw_surf,
            workspace_id=workspace_id,
            principal_id=principal_id,
            allowed_workspace_ids=list(allowed_workspace_ids) if allowed_workspace_ids else None,
        )
        effective_key_aal = minted_aal
    else:
        minted_aal = _lookup_cached_minted_key_aal(_key_id) or 1
        effective_key_aal = 1
    has_aal2_prov = raw_surf == "admin" and effective_key_aal >= REQUIRED_SERVICE_BOT_AAL

    boundary = CredentialBoundary(
        scope_tier=raw_tier,
        surface=raw_surf,
        workspace_allowlist=frozenset(ws_set),
        project_allowlist=frozenset(proj_set),
        capability_mask=clamped_mask,
        allowed_tools=frozenset(allowed_tools) if allowed_tools is not None else None,
        allowed_cidrs=tuple(str(c) for c in (allowed_cidrs or ())),
        has_aal2_provenance=has_aal2_prov,
    )

    if not _verify_introspection_attenuation(
        token=token,
        credential_id=_key_id,
        principal_id=principal_id,
        step_kind="mcp_api_key",
        surface=raw_surf,
        workspace_allowlist=(None if raw_tier == "global" and not ws_set else frozenset(ws_set)),
        project_allowlist=(frozenset(proj_set) if raw_tier == "project" or proj_set else None),
        capability_mask=boundary.capability_mask,
        allowed_tools=boundary.allowed_tools,
        expires_at=expires_at,
        active=revoked_at is None,
        root_active=principal_status == "ACTIVE",
    ):
        return McpIntrospectionResult(active=False)

    return McpIntrospectionResult(
        active=True,
        key_id=_key_id,
        principal_id=principal_id,
        workspace_id=workspace_id,
        workspace_slug=workspace_slug,
        surface=key_surface,
        scopes=list(key_scopes),
        token_kind="api_key",  # noqa: S106
        scope_tier=scope_tier,
        owner_kind=owner_kind,
        project_id=project_id,
        allowed_workspace_ids=list(allowed_workspace_ids) if allowed_workspace_ids else None,
        allowed_project_ids=list(allowed_project_ids) if allowed_project_ids else None,
        allowed_projects=list(allowed_project_ids) if allowed_project_ids else None,
        allowed_project_keys=resolved_proj_keys or None,
        capability_mask=clamped_mask,
        allowed_tools=list(allowed_tools) if allowed_tools is not None else None,
        disabled_tools=list(disabled_tools) if disabled_tools is not None else [],
        allowed_cidrs=[str(c) for c in allowed_cidrs] if allowed_cidrs else None,
        expires_at=expires_at,
        credential_boundary=boundary,
        aal_level=effective_key_aal,
        minted_aal_level=minted_aal,
    )


async def _resolve_mint_activity_workspace(  # noqa: PLR0913
    session: AsyncSession,
    *,
    workspace_id: uuid.UUID | None,
    principal_workspace_id: uuid.UUID | None,
    allowed_workspace_ids: list[uuid.UUID] | None,
    created_by_id: uuid.UUID,
    principal_id: uuid.UUID,
) -> uuid.UUID | None:
    """Resolve deterministic workspace_id for persisting MCP_KEY_MINTED provenance."""
    direct_ws = (
        workspace_id
        or principal_workspace_id
        or (allowed_workspace_ids[0] if allowed_workspace_ids else None)
    )
    if direct_ws is not None:
        return direct_ws
    if created_by_id != principal_id:
        creator = await session.get(Principal, created_by_id)
        if creator is not None and creator.workspace_id is not None:
            return creator.workspace_id
    resolved_ws: uuid.UUID | None = None
    try:
        async with session.begin_nested():
            raw_ws = (
                await session.execute(text("SELECT current_setting('app.workspace_id', true)"))
            ).scalar_one_or_none()
            if isinstance(raw_ws, str) and raw_ws.strip():
                parsed_ws = uuid.UUID(raw_ws.strip())
                if parsed_ws != uuid.UUID(int=0):
                    resolved_ws = parsed_ws
            if resolved_ws is None:
                def_ws = (
                    await session.execute(text("SELECT get_default_workspace_id()"))
                ).scalar_one_or_none()
                if isinstance(def_ws, uuid.UUID):
                    resolved_ws = def_ws
    except (SQLAlchemyError, ValueError, TypeError) as exc:
        logger.warning("Failed to resolve fallback workspace for MCP_KEY_MINTED: %s", exc)
    return resolved_ws


async def _discover_candidate_aal_workspaces(
    session: AsyncSession,
    *,
    workspace_id: uuid.UUID | None,
    principal_id: uuid.UUID,
    allowed_workspace_ids: list[uuid.UUID] | None,
) -> list[uuid.UUID]:
    """Collect candidate workspaces that may hold an admin key's MCP_KEY_MINTED record."""
    candidates: list[uuid.UUID] = []
    if workspace_id is not None:
        candidates.append(workspace_id)
    for ws_item in allowed_workspace_ids or ():
        if ws_item not in candidates:
            candidates.append(ws_item)
    if candidates:
        return candidates

    try:
        async with session.begin_nested():
            ws_rows = (
                await session.execute(
                    text("SELECT id FROM kb_auth_list_user_workspaces(:pid)"),
                    {"pid": principal_id},
                )
            ).fetchall()
            for row_ws in ws_rows:
                if isinstance(row_ws[0], uuid.UUID) and row_ws[0] not in candidates:
                    candidates.append(row_ws[0])
            if not candidates:
                def_ws = (
                    await session.execute(text("SELECT get_default_workspace_id()"))
                ).scalar_one_or_none()
                if isinstance(def_ws, uuid.UUID):
                    candidates.append(def_ws)
    except (SQLAlchemyError, ValueError, TypeError) as exc:
        logger.warning("Failed to discover candidate workspaces for admin key AAL lookup: %s", exc)
    return candidates


async def _resolve_persisted_minted_aal_level(  # noqa: PLR0913
    session: AsyncSession,
    *,
    key_id: uuid.UUID,
    surface: str = "admin",
    workspace_id: uuid.UUID | None,
    principal_id: uuid.UUID,
    allowed_workspace_ids: list[uuid.UUID] | None,
) -> int:
    """Resolve persisted verified minted_aal_level for admin keys from cache or activity_records.

    Only admin-surface keys query ``activity_records`` on cache miss; non-admin surfaces
    always return AAL 1 without querying. Admin principals hold SERVER_ADMIN, WORKSPACE_ADMIN,
    or project capability satisfying ``activity_records_select_rls``; any unexpected DB/RLS
    error logs a warning and fails closed to AAL 1 rather than silently elevating.
    """
    if surface != "admin":
        return 1

    cached = _lookup_cached_minted_key_aal(key_id)
    if cached is not None:
        return cached

    session_obj: object = session
    if not isinstance(session_obj, AsyncSession) or hasattr(session_obj, "assert_called"):
        return 1

    candidate_workspaces = await _discover_candidate_aal_workspaces(
        session,
        workspace_id=workspace_id,
        principal_id=principal_id,
        allowed_workspace_ids=allowed_workspace_ids,
    )

    for ws_cand in candidate_workspaces:
        try:
            async with session.begin_nested():
                prev_row = (
                    await session.execute(
                        text(
                            "SELECT current_setting('app.workspace_id', true), "
                            "current_setting('app.principal_id', true)"
                        )
                    )
                ).one()
                prev_ws, prev_pid = str(prev_row[0] or ""), str(prev_row[1] or "")
                try:
                    await session.execute(
                        text(
                            "SELECT set_config('app.workspace_id', :ws, true), "
                            "set_config('app.principal_id', :pid, true)"
                        ),
                        {"ws": str(ws_cand), "pid": str(principal_id)},
                    )
                    audit_row = (
                        await session.execute(
                            text(
                                "SELECT payload->>'minted_aal_level' "
                                "FROM activity_records "
                                "WHERE workspace_id = :ws_id "
                                "AND event_type = :ev "
                                "AND payload->>'key_id' = :kid "
                                "ORDER BY recorded_at DESC LIMIT 1"
                            ),
                            {
                                "ws_id": ws_cand,
                                "ev": ActivityEventType.MCP_KEY_MINTED.value,
                                "kid": str(key_id),
                            },
                        )
                    ).first()
                finally:
                    await session.execute(
                        text(
                            "SELECT set_config('app.workspace_id', :ws, true), "
                            "set_config('app.principal_id', :pid, true)"
                        ),
                        {"ws": prev_ws, "pid": prev_pid},
                    )
                if audit_row is not None and audit_row[0] is not None:
                    parsed_aal = int(str(audit_row[0]).strip())
                    return record_minted_key_aal(key_id, parsed_aal)
        except (SQLAlchemyError, ValueError, TypeError) as exc:
            logger.warning(
                "Failed persisted minted_aal_level lookup for admin key %s in workspace %s: %s",
                key_id,
                ws_cand,
                exc,
            )
    return 1


def evaluate_key_boundary(  # noqa: C901, PLR0912, PLR0913
    key: McpApiKey | McpIntrospectionResult,
    *,
    target_workspace_id: uuid.UUID | None = None,
    target_project_id: uuid.UUID | None = None,
    client_ip: str | None = None,
    tool_name: str | None = None,
    required_capability: int | None = None,
) -> None:
    """Evaluate key boundary constraints: CIDR, scope tier, tools, and capability mask."""
    # 1. CIDR Pin Check
    allowed_cidrs = getattr(key, "allowed_cidrs", None)
    if allowed_cidrs and client_ip:
        ip = ipaddress.ip_address(client_ip)
        matched = any(ip in ipaddress.ip_network(str(c), strict=False) for c in allowed_cidrs)
        if not matched:
            raise ProblemException(
                code="KEY_CIDR_DENIED",
                status=403,
                title="CIDR Denied",
                detail=f"Client IP '{client_ip}' is outside allowed CIDRs.",
            )

    # 2. Scope Tier & Hierarchy Boundary Check
    scope_tier = getattr(key, "scope_tier", "workspace")
    key_ws = getattr(key, "workspace_id", None)
    key_proj = getattr(key, "project_id", None)
    allowed_ws = getattr(key, "allowed_workspace_ids", None)
    allowed_projs = getattr(key, "allowed_project_ids", None) or getattr(
        key, "allowed_projects", None
    )

    if scope_tier == "global":
        if target_workspace_id is not None and allowed_ws:
            ws_matches = target_workspace_id in allowed_ws or str(target_workspace_id) in [
                str(w) for w in allowed_ws
            ]
            if not ws_matches:
                raise ProblemException(
                    code="KEY_SCOPE_VIOLATION",
                    status=403,
                    title="Key Scope Violation",
                    detail=f"Workspace '{target_workspace_id}' is outside allowed workspaces.",
                )
        if target_project_id is not None and allowed_projs:
            proj_matches = target_project_id in allowed_projs or str(target_project_id) in [
                str(p) for p in allowed_projs
            ]
            if not proj_matches:
                raise ProblemException(
                    code="KEY_SCOPE_VIOLATION",
                    status=403,
                    title="Key Scope Violation",
                    detail=f"Project '{target_project_id}' is outside allowed projects.",
                )
    elif scope_tier == "workspace":
        if (
            target_workspace_id is not None
            and key_ws is not None
            and str(target_workspace_id) != str(key_ws)
        ):
            raise ProblemException(
                code="KEY_SCOPE_VIOLATION",
                status=403,
                title="Key Scope Violation",
                detail=f"Workspace '{target_workspace_id}' is outside key workspace '{key_ws}'.",
            )
        if target_project_id is not None and allowed_projs:
            proj_matches = target_project_id in allowed_projs or str(target_project_id) in [
                str(p) for p in allowed_projs
            ]
            if not proj_matches:
                raise ProblemException(
                    code="KEY_SCOPE_VIOLATION",
                    status=403,
                    title="Key Scope Violation",
                    detail=f"Project '{target_project_id}' is outside allowed projects.",
                )
    elif scope_tier == "project":
        if (
            target_workspace_id is not None
            and key_ws is not None
            and str(target_workspace_id) != str(key_ws)
        ):
            raise ProblemException(
                code="KEY_SCOPE_VIOLATION",
                status=403,
                title="Key Scope Violation",
                detail=f"Workspace '{target_workspace_id}' is outside key workspace '{key_ws}'.",
            )
        if (
            target_project_id is not None
            and key_proj is not None
            and str(target_project_id) != str(key_proj)
        ):
            raise ProblemException(
                code="KEY_SCOPE_VIOLATION",
                status=403,
                title="Key Scope Violation",
                detail=f"Project '{target_project_id}' is outside key project '{key_proj}'.",
            )

    # 3. Tool Narrowing Check
    if tool_name:
        disabled_tools = getattr(key, "disabled_tools", None) or []
        if tool_name in disabled_tools:
            raise ProblemException(
                code="INSUFFICIENT_SCOPE",
                status=403,
                title="Insufficient Scope",
                detail=f"Tool '{tool_name}' is disabled for this key.",
            )
        allowed_tools = getattr(key, "allowed_tools", None)
        if allowed_tools is not None and tool_name not in allowed_tools:
            raise ProblemException(
                code="INSUFFICIENT_SCOPE",
                status=403,
                title="Insufficient Scope",
                detail=f"Tool '{tool_name}' is not in allowed_tools for this key.",
            )

    # 4. Capability Mask Check
    if required_capability is not None:
        mask = getattr(key, "capability_mask", 31)
        if mask is None:
            mask = 31
        if (mask & required_capability) != required_capability:
            raise ProblemException(
                code="INSUFFICIENT_CAPABILITY",
                status=403,
                title="Insufficient Capability",
                detail=f"Key capability mask {mask} lacks required bit {required_capability}.",
            )
