# Copyright 2026 Kanban Platform Contributors
# Apache-2.0 License. See LICENSE for details.
# ruff: noqa: E501
"""LLM agent instructions (/llms.txt, /llms-full.txt), skill catalog, and onboarding interview.

Provides zero-DB, in-memory cached, zero-Host-header-injection templates and HTTP endpoints
for Claude Code, OpenAI Codex, Gemini CLI / Antigravity, and Cursor (KB-LLMS-SKILLS-01 / KAN-80).
"""

from __future__ import annotations

import base64
import functools
import hashlib
import os
import secrets
import stat
import sys
import threading
from collections import OrderedDict
from collections.abc import Mapping
from dataclasses import dataclass
from pathlib import Path
from typing import TYPE_CHECKING, Any, Final, Literal

from cryptography.exceptions import InvalidSignature
from cryptography.hazmat.primitives import serialization
from cryptography.hazmat.primitives.asymmetric.ed25519 import (
    Ed25519PrivateKey,
    Ed25519PublicKey,
)
from fastapi import APIRouter, FastAPI, Request, Response
from pydantic import BaseModel, ConfigDict, Field, ValidationError, model_validator

from kanban.agents.reality_checker_persona import CANONICAL_REALITY_CHECKER_SUBAGENT_MD
from kanban.api.problems import ProblemException
from kanban.auth.sessions.cookies import is_trusted_proxy_peer
from kanban.origin_utils import normalize_public_origin
from kanban.security.keys import KeyMaterial, KeyMaterialError, derive_subkey, load_key_material
from kanban.storage_contracts import resolve_keyring_path

if TYPE_CHECKING:
    from kanban.settings import Settings

__all__ = [
    "ALLOWED_CAST_QUERY_PARAMS",
    "ALLOWED_EXECUTION_TOPOLOGIES",
    "ALLOWED_ONBOARDING_LEVELS",
    "ALLOWED_PERSISTENCE_SCOPES",
    "ALLOWED_PLANNING_SUBAGENTS",
    "ALLOWED_SETUP_STAGE_SLUGS",
    "ALLOWED_SKILL_SLUGS",
    "MAX_LEVEL_1_LLMS_TXT_BYTES",
    "MAX_LLMS_FULL_BYTES",
    "MAX_LLMS_SETUP_BYTES",
    "MAX_LLMS_SETUP_STAGE_BYTES",
    "MAX_LLMS_TXT_BYTES",
    "MAX_SKILL_BYTES",
    "ONBOARDING_PROMPT_TEMPLATE",
    "RECONFIGURE_HANDOFF_NOTICE",
    "SKILL_SIGNING_ALG",
    "SKILL_SIGNING_DOMAIN_PREFIX",
    "SKILL_SIGNING_HKDF_PURPOSE",
    "ExecutionTopology",
    "LlmsSkillDescriptor",
    "LlmsSkillsCatalogResponse",
    "OnboardingCastConfig",
    "OnboardingLevel",
    "PersistenceScope",
    "PlanningSubagentsMode",
    "SkillAsset",
    "SkillSignature",
    "build_cast_query_string",
    "build_skill_signing_frame",
    "clear_skill_signature_cache",
    "get_llms_full_txt_content",
    "get_llms_setup_stage_content",
    "get_llms_setup_txt_content",
    "get_llms_skills_catalog",
    "get_llms_skills_index_content",
    "get_llms_txt_content",
    "get_skill_assets",
    "mount_llms_routes",
    "parse_onboarding_cast_config",
    "resolve_skill_signing_public_metadata",
    "resolve_validated_llms_origin",
    "sign_skill_asset",
    "verify_skill_signature",
]

MAX_LLMS_TXT_BYTES: Final[int] = 12 * 1024  # 12,288 bytes
MAX_LEVEL_1_LLMS_TXT_BYTES: Final[int] = 2048
MAX_LLMS_SETUP_BYTES: Final[int] = 2048
MAX_LLMS_SETUP_STAGE_BYTES: Final[int] = 2400
MAX_SKILL_BYTES: Final[int] = 24 * 1024  # 24,576 bytes
MAX_LLMS_FULL_BYTES: Final[int] = 64 * 1024  # 65,536 bytes

OnboardingLevel = Literal[
    "level_1_manual",
    "level_2_exec",
    "level_3_plan_exec",
    "level_4_factory",
]
PlanningSubagentsMode = Literal["none", "single", "multi"]
ExecutionTopology = Literal["single_thread", "teamwork", "swarm"]
PersistenceScope = Literal["local_only", "global_allowed"]

ALLOWED_ONBOARDING_LEVELS: Final[tuple[OnboardingLevel, ...]] = (
    "level_1_manual",
    "level_2_exec",
    "level_3_plan_exec",
    "level_4_factory",
)
ALLOWED_PLANNING_SUBAGENTS: Final[frozenset[str]] = frozenset({"none", "single", "multi"})
ALLOWED_EXECUTION_TOPOLOGIES: Final[frozenset[str]] = frozenset(
    {"single_thread", "teamwork", "swarm"}
)
ALLOWED_PERSISTENCE_SCOPES: Final[frozenset[str]] = frozenset({"local_only", "global_allowed"})
ALLOWED_CAST_QUERY_PARAMS: Final[frozenset[str]] = frozenset(
    {
        "level",
        "install_ticket_skill",
        "install_manager_skill",
        "planning_subagents",
        "enable_closing_gates",
        "execution_topology",
        "persistence_scope",
    }
)

RECONFIGURE_HANDOFF_NOTICE: Final[str] = (
    "Point me at `/llms.txt` at any time to reconfigure your automation level (Levels 1-4), "
    "skills, planning specialists, or closing gates."
)

_LEVEL_DEFAULTS: Final[dict[OnboardingLevel, dict[str, Any]]] = {
    "level_1_manual": {
        "install_ticket_skill": False,
        "install_manager_skill": False,
        "planning_subagents": "none",
        "enable_closing_gates": False,
        "execution_topology": "single_thread",
        "persistence_scope": "local_only",
    },
    "level_2_exec": {
        "install_ticket_skill": False,
        "install_manager_skill": True,
        "planning_subagents": "none",
        "enable_closing_gates": False,
        "execution_topology": "single_thread",
        "persistence_scope": "local_only",
    },
    "level_3_plan_exec": {
        "install_ticket_skill": True,
        "install_manager_skill": True,
        "planning_subagents": "single",
        "enable_closing_gates": False,
        "execution_topology": "teamwork",
        "persistence_scope": "local_only",
    },
    "level_4_factory": {
        "install_ticket_skill": True,
        "install_manager_skill": True,
        "planning_subagents": "multi",
        "enable_closing_gates": True,
        "execution_topology": "swarm",
        "persistence_scope": "local_only",
    },
}


class OnboardingCastConfig(BaseModel):
    """Frozen 4-level onboarding and skill-casting configuration."""

    model_config = ConfigDict(frozen=True, extra="forbid")

    level: OnboardingLevel = Field(default="level_4_factory")
    install_ticket_skill: bool = Field(default=True)
    install_manager_skill: bool = Field(default=True)
    planning_subagents: PlanningSubagentsMode = Field(default="multi")
    enable_closing_gates: bool = Field(default=True)
    execution_topology: ExecutionTopology = Field(default="swarm")
    persistence_scope: PersistenceScope = Field(default="local_only")

    @model_validator(mode="before")
    @classmethod
    def _apply_level_defaults(cls, data: Any) -> Any:  # noqa: ANN401
        """Fill omitted override fields from the selected onboarding level's defaults."""
        if not isinstance(data, Mapping):
            return data
        raw_level = data.get("level", "level_4_factory")
        if not isinstance(raw_level, str) or raw_level not in _LEVEL_DEFAULTS:
            return data
        merged = dict(data)
        defaults = _LEVEL_DEFAULTS[raw_level]
        for key, default_val in defaults.items():
            if key not in merged:
                merged[key] = default_val
        return merged


_ASCII_CTRL_MAX: Final[int] = 0x20
_ASCII_DEL: Final[int] = 0x7F
_SURROGATE_MIN: Final[int] = 0xD800
_SURROGATE_MAX: Final[int] = 0xDFFF


def _has_control_or_surrogate(value: str) -> bool:
    """Return True if string contains ASCII control characters or UTF-16 lone surrogates."""
    for ch in value:
        code = ord(ch)
        if (
            code < _ASCII_CTRL_MAX
            or code == _ASCII_DEL
            or (_SURROGATE_MIN <= code <= _SURROGATE_MAX)
        ):
            return True
    return False


def _parse_bool_query_value(raw_val: str) -> bool:
    """Strictly parse a boolean query parameter value without echoing raw input."""
    if raw_val != raw_val.strip():
        raise ProblemException(
            code="BAD_REQUEST",
            status=400,
            title="Bad Request",
            detail="Invalid boolean onboarding query parameter value.",
        )
    lowered = raw_val.lower()
    if lowered == "true":
        return True
    if lowered == "false":
        return False
    raise ProblemException(
        code="BAD_REQUEST",
        status=400,
        title="Bad Request",
        detail="Invalid boolean onboarding query parameter value.",
    )


def _validate_enum_query_value(raw_key: str, raw_val: str) -> str:
    """Strictly validate an enum onboarding query value without echoing raw input."""
    allowed_map: dict[str, frozenset[str] | tuple[str, ...]] = {
        "level": ALLOWED_ONBOARDING_LEVELS,
        "planning_subagents": ALLOWED_PLANNING_SUBAGENTS,
        "execution_topology": ALLOWED_EXECUTION_TOPOLOGIES,
        "persistence_scope": ALLOWED_PERSISTENCE_SCOPES,
    }
    if raw_val not in allowed_map[raw_key]:
        raise ProblemException(
            code="BAD_REQUEST",
            status=400,
            title="Bad Request",
            detail="Invalid onboarding query parameter value.",
        )
    return raw_val


def parse_onboarding_cast_config(request: Request) -> OnboardingCastConfig:
    """Parse and strictly validate onboarding cast query parameters from an HTTP request.

    Rejects unknown keys, duplicate keys, control characters, lone surrogates, and invalid
    enum or boolean values with HTTP 400 BAD_REQUEST without echoing raw input.
    """
    seen_keys: set[str] = set()
    parsed: dict[str, Any] = {}
    for raw_key, raw_val in request.query_params.multi_items():
        if _has_control_or_surrogate(raw_key) or _has_control_or_surrogate(raw_val):
            raise ProblemException(
                code="BAD_REQUEST",
                status=400,
                title="Bad Request",
                detail="Invalid onboarding query parameter.",
            )
        if raw_key not in ALLOWED_CAST_QUERY_PARAMS:
            raise ProblemException(
                code="BAD_REQUEST",
                status=400,
                title="Bad Request",
                detail="Unsupported onboarding query parameter.",
            )
        if raw_key in seen_keys:
            raise ProblemException(
                code="BAD_REQUEST",
                status=400,
                title="Bad Request",
                detail="Duplicate onboarding query parameter.",
            )
        seen_keys.add(raw_key)
        if raw_key in {"install_ticket_skill", "install_manager_skill", "enable_closing_gates"}:
            parsed[raw_key] = _parse_bool_query_value(raw_val)
        else:
            parsed[raw_key] = _validate_enum_query_value(raw_key, raw_val)

    try:
        return OnboardingCastConfig(**parsed)
    except ValidationError as err:
        raise ProblemException(
            code="BAD_REQUEST",
            status=400,
            title="Bad Request",
            detail="Invalid onboarding query parameters.",
        ) from err


def build_cast_query_string(cast_config: OnboardingCastConfig | None) -> str:
    """Return canonical query string for non-default cast config, or '' for default Level 4."""
    if cast_config is None:
        return ""
    default_cfg = OnboardingCastConfig()
    if cast_config == default_cfg:
        return ""
    parts: list[str] = [f"level={cast_config.level}"]
    level_defaults = _LEVEL_DEFAULTS[cast_config.level]
    ordered_overrides = (
        "install_ticket_skill",
        "install_manager_skill",
        "planning_subagents",
        "enable_closing_gates",
        "execution_topology",
        "persistence_scope",
    )
    for field_name in ordered_overrides:
        val = getattr(cast_config, field_name)
        if val != level_defaults[field_name]:
            rendered = ("true" if val else "false") if isinstance(val, bool) else str(val)
            parts.append(f"{field_name}={rendered}")
    return "?" + "&".join(parts)


ALLOWED_SETUP_STAGE_SLUGS: Final[tuple[str, ...]] = (
    "stage-2-admin",
    "stage-3-skills",
    "stage-4-handoff",
)

SKILL_SIGNING_ALG: Final = "Ed25519"
# CASCADING CONTRACT [CRYP-01]: Frozen MASTER_KEK HKDF purpose for deterministic skill signatures.
SKILL_SIGNING_HKDF_PURPOSE: Final[str] = "llms-skills-ed25519-v1"
SKILL_SIGNING_DOMAIN_PREFIX: Final[bytes] = b"thumbs-up-kanban-skill-v1\x00"
_MAX_SIGNATURE_CACHE_ENTRIES: Final[int] = 64
_MAX_KEY_ID_CACHE_ENTRIES: Final[int] = 16
_FAIL_CLOSED_DEPLOYMENT_MODES: Final[frozenset[str]] = frozenset(
    {"production", "standalone", "standalone_embedded_pg"}
)

ALLOWED_SKILL_SLUGS: Final[frozenset[str]] = frozenset(
    {
        "kanban-workflow-setup",
        "kanban-ticket",
        "kanban-agent-manager",
        "reality-checker",
    }
)

ONBOARDING_PROMPT_TEMPLATE: Final[str] = (
    "Read {origin}/llms.txt, learn 👍kanban's ticket workflow, "
    "interview me on Execution Mode (Single-Thread, Teamwork, or Swarm), "
    "Model/Quota Strategy (Quota-Sipping Gemini 4 Hydrogen, Hybrid, or Unconstrained Sol MAX / Claude Ultra), "
    "and QA Rigor, and save my preferences strictly to the local project folder (.agents/skills/ and AGENTS.md) - "
    "do NOT modify global home/system directories (~/.claude, ~/.codex, ~/.gemini, ~/.agents) "
    "unless I explicitly request global installation."
)


@dataclass(frozen=True)
class SkillAsset:
    """Immutable in-memory descriptor and canonical markdown content for an agent skill."""

    slug: str
    title: str
    summary: str
    install_path: str
    content: str

    @property
    def bytes(self) -> int:
        """Byte length of canonical markdown content."""
        return len(self.content.encode("utf-8"))

    @property
    def sha256(self) -> str:
        """SHA-256 fingerprint of canonical markdown content."""
        return hashlib.sha256(self.content.encode("utf-8")).hexdigest()

    @property
    def estimated_tokens(self) -> int:
        """Estimated token count (~4 characters per token)."""
        return max(1, len(self.content) // 4)


@dataclass(frozen=True, slots=True)
class SkillSignature:
    """Public Ed25519 signature bundle for a skill asset (never holds private key bytes)."""

    signing_alg: Literal["Ed25519"]
    key_id: str
    public_key_ed25519: str
    signature_ed25519: str


# Bounded public signature & source-fingerprint->key_id caches; never store private seeds.
_SKILL_SIGNATURE_CACHE_LOCK = threading.RLock()
_SKILL_SIGNATURE_CACHE: OrderedDict[tuple[str, str, str], SkillSignature] = OrderedDict()
_SOURCE_KEY_ID_CACHE: OrderedDict[tuple[str, str], str] = OrderedDict()
_PUBLIC_KEY_META_CACHE: OrderedDict[str, str] = OrderedDict()


def clear_skill_signature_cache() -> None:
    """Clear the cached public Ed25519 skill signatures and source key_id fingerprints."""
    with _SKILL_SIGNATURE_CACHE_LOCK:
        _SKILL_SIGNATURE_CACHE.clear()
        _SOURCE_KEY_ID_CACHE.clear()
        _PUBLIC_KEY_META_CACHE.clear()


@functools.lru_cache(maxsize=1)
def _get_ephemeral_test_kek() -> bytes:
    """Generate an ephemeral process-local CSPRNG 32-byte fallback key for unconfigured unit tests."""
    return secrets.token_bytes(32)


def _b64url_encode(raw: bytes) -> str:
    """Encode raw bytes to unpadded URL-safe base64 ASCII string."""
    return base64.urlsafe_b64encode(raw).decode("ascii").rstrip("=")


_MAX_B64_PADDING_CHARS: Final[int] = 2


def _b64url_decode(encoded: str) -> bytes:
    """Decode an unpadded or padded URL-safe base64 ASCII string strictly."""
    if not encoded or any(ch.isspace() for ch in encoded) or _has_control_or_surrogate(encoded):
        msg = "Invalid base64url encoding"
        raise ValueError(msg)
    stripped = encoded.rstrip("=")
    if (
        "=" in stripped
        or (len(encoded) - len(stripped)) > _MAX_B64_PADDING_CHARS
        or len(stripped) % 4 == 1
    ):
        msg = "Invalid base64url padding"
        raise ValueError(msg)
    padding = "=" * (-len(stripped) % 4)
    return base64.b64decode(stripped + padding, altchars=b"-_", validate=True)


def build_skill_signing_frame(slug: str, body: str | bytes) -> bytes:
    """Build the length-prefixed domain-separated canonical frame for Ed25519 skill signing."""
    slug_b = slug.encode("utf-8")
    body_b = body.encode("utf-8") if isinstance(body, str) else body
    return (
        SKILL_SIGNING_DOMAIN_PREFIX
        + len(slug_b).to_bytes(2, "big")
        + slug_b
        + len(body_b).to_bytes(4, "big")
        + body_b
    )


def _is_production_fail_closed(settings: Settings | None) -> bool:
    """Return True when missing MASTER_KEK must fail closed instead of using test fallback."""
    mode = (
        getattr(settings, "deployment_mode", None)
        or os.environ.get("KB_DEPLOYMENT_MODE")
        or os.environ.get("KANBAN_DEPLOYMENT_MODE")
        or "production"
    )
    return str(mode).strip().lower() in _FAIL_CLOSED_DEPLOYMENT_MODES


def _kek_fingerprint(raw: bytes) -> str:
    """Return a non-secret domain-separated SHA-256 fingerprint prefix (never leaks key bytes)."""
    return hashlib.sha256(b"kanban/llms-kek-fp/v1|" + raw).hexdigest()[:32]


def _safe_path_exists(path: Path) -> bool:
    """Return True if path exists and is stat-accessible; return False on OSError."""
    try:
        return path.exists()
    except OSError:
        return False


_MAX_SECRET_KEY_FILE_BYTES: Final[int] = 4096
_SECRET_KEY_FILE_DEFAULTS: Final[tuple[tuple[str, str], ...]] = (
    ("KANBAN_MASTER_KEK_FILE", "/run/secrets/master_kek"),
    ("KANBAN_AUTH_PEPPER_FILE", "/run/secrets/auth_pepper"),
    ("KANBAN_SESSION_HMAC_KEY_FILE", "/run/secrets/session_hmac_key"),
)


def _is_valid_stat_uid(st: os.stat_result) -> bool:
    """Verify file UID matches current effective UID or root (UID 0 only when running as root)."""
    if sys.platform == "win32" or not hasattr(os, "geteuid"):
        return True
    euid = os.geteuid()
    if euid == 0:
        return st.st_uid == 0
    return st.st_uid in (euid, 0)


def _stat_keyring_descriptor(target_path: Path) -> tuple[str, str] | None:
    """Return a stat-only keyring descriptor if path is a safe non-symlink 0600/0400 file."""
    try:
        st = target_path.lstat()
    except OSError:
        return None
    if stat.S_ISLNK(st.st_mode) or not stat.S_ISREG(st.st_mode):
        return None
    if bool(st.st_mode & 0o177) or not _is_valid_stat_uid(st):
        return None
    resolved = str(target_path.resolve())
    return (
        "file",
        f"{resolved}|{st.st_dev}:{st.st_ino}:{st.st_mtime_ns}:{st.st_size}:{st.st_mode}",
    )


def _stat_secret_file_descriptor(target_path: Path) -> str | None:
    """Return stat fingerprint for a secret key file without reading secret bytes."""
    try:
        st = target_path.lstat()
    except OSError:
        return None
    if stat.S_ISLNK(st.st_mode) or not stat.S_ISREG(st.st_mode):
        return None
    if (
        bool(st.st_mode & 0o133)
        or st.st_size > _MAX_SECRET_KEY_FILE_BYTES
        or not _is_valid_stat_uid(st)
    ):
        return None
    resolved = str(target_path.resolve())
    return f"{resolved}|{st.st_dev}:{st.st_ino}:{st.st_mtime_ns}:{st.st_size}:{st.st_mode}"


def _has_env_secret_file_source() -> bool:
    """Return True when *_FILE secret pointers or /run/secrets/master_kek are present."""
    if any(os.environ.get(env_name, "").strip() for env_name, _ in _SECRET_KEY_FILE_DEFAULTS):
        return True
    return _safe_path_exists(Path("/run/secrets/master_kek"))


def _resolve_env_kek_descriptor() -> tuple[str, str] | None:
    """Return lightweight fingerprint for env-based key config without decoding secrets."""
    env_file = os.environ.get("KANBAN_KEYRING_FILE") or os.environ.get("KB_KEYRING_PATH")
    if env_file:
        return _stat_keyring_descriptor(Path(env_file))

    env_master = os.environ.get("KANBAN_MASTER_KEK") or os.environ.get("KB_MASTER_KEK_B64")
    if env_master:
        env_pepper = os.environ.get("KANBAN_AUTH_PEPPER") or os.environ.get("KB_AUTH_PEPPER_B64")
        env_session = os.environ.get("KANBAN_SESSION_HMAC_KEY") or os.environ.get(
            "KB_SESSION_HMAC_KEY_B64"
        )
        if env_pepper and env_session:
            kid = os.environ.get("KANBAN_MASTER_KEK_KID", "kek-v1")
            payload = f"{env_master}|{env_pepper}|{env_session}|{kid}".encode()
            return ("env", _kek_fingerprint(payload))

    if _has_env_secret_file_source():
        file_descs: list[str] = []
        for env_name, default_path in _SECRET_KEY_FILE_DEFAULTS:
            raw_ptr = os.environ.get(env_name, "").strip()
            desc = _stat_secret_file_descriptor(Path(raw_ptr or default_path))
            if desc is None:
                return None
            file_descs.append(desc)
        kid = os.environ.get("KANBAN_MASTER_KEK_KID", "kek-v1")
        joined = "|".join([*file_descs, kid]).encode()
        return ("secret_files", _kek_fingerprint(joined))

    return None


def _resolve_source_descriptor(
    *,
    settings: Settings | None = None,
    key_material: KeyMaterial | None = None,
) -> tuple[str, str] | None:
    """Compute lightweight non-secret source fingerprint BEFORE any file reads or HKDF."""
    if key_material is not None:
        return ("km", _kek_fingerprint(key_material.master_kek))

    if (
        os.environ.get("KANBAN_KEYRING_FILE")
        or os.environ.get("KB_KEYRING_PATH")
        or os.environ.get("KANBAN_MASTER_KEK")
        or os.environ.get("KB_MASTER_KEK_B64")
        or _has_env_secret_file_source()
    ):
        return _resolve_env_kek_descriptor()

    keyring_path = resolve_keyring_path(settings=settings)
    explicit_keyring = bool(
        settings is not None and "keyring_path" in getattr(settings, "model_fields_set", set())
    )
    if explicit_keyring or _safe_path_exists(keyring_path):
        return _stat_keyring_descriptor(keyring_path)

    if _is_production_fail_closed(settings):
        return None

    return ("ephemeral", _kek_fingerprint(_get_ephemeral_test_kek()))


def _resolve_signing_root_kek(
    *,
    settings: Settings | None = None,
    key_material: KeyMaterial | None = None,
) -> bytes:
    """Resolve 32-byte MASTER_KEK for Ed25519 skill signing with fail-closed production policy."""
    if key_material is not None:
        return key_material.master_kek

    has_env_source = bool(
        os.environ.get("KANBAN_KEYRING_FILE")
        or os.environ.get("KB_KEYRING_PATH")
        or os.environ.get("KANBAN_MASTER_KEK")
        or os.environ.get("KB_MASTER_KEK_B64")
        or _has_env_secret_file_source()
    )
    if has_env_source:
        return load_key_material().master_kek

    keyring_path = resolve_keyring_path(settings=settings)
    explicit_keyring = bool(
        settings is not None and "keyring_path" in getattr(settings, "model_fields_set", set())
    )
    if explicit_keyring or _safe_path_exists(keyring_path):
        return load_key_material(keyring_path).master_kek

    if _is_production_fail_closed(settings):
        msg = (
            "MASTER_KEK is required for Ed25519 skill signing in production/standalone mode; "
            "configure KANBAN_KEYRING_FILE / KB_KEYRING_PATH or KANBAN_MASTER_KEK."
        )
        raise KeyMaterialError(msg)

    return _get_ephemeral_test_kek()


def _cache_public_key_meta_locked(
    source_desc: tuple[str, str] | None,
    key_id: str,
    pub_b64: str,
) -> None:
    """Record bounded source->key_id and key_id->public_key mappings under cache lock."""
    if source_desc is not None:
        _SOURCE_KEY_ID_CACHE[source_desc] = key_id
        _SOURCE_KEY_ID_CACHE.move_to_end(source_desc)
        while len(_SOURCE_KEY_ID_CACHE) > _MAX_KEY_ID_CACHE_ENTRIES:
            _SOURCE_KEY_ID_CACHE.popitem(last=False)
    _PUBLIC_KEY_META_CACHE[key_id] = pub_b64
    _PUBLIC_KEY_META_CACHE.move_to_end(key_id)
    while len(_PUBLIC_KEY_META_CACHE) > _MAX_KEY_ID_CACHE_ENTRIES:
        _PUBLIC_KEY_META_CACHE.popitem(last=False)


def resolve_skill_signing_public_metadata(
    *,
    settings: Settings | None = None,
    key_material: KeyMaterial | None = None,
) -> tuple[str, str]:
    """Resolve public (key_id, public_key_ed25519) without caching private seed bytes."""
    source_desc = _resolve_source_descriptor(settings=settings, key_material=key_material)
    with _SKILL_SIGNATURE_CACHE_LOCK:
        if source_desc is not None:
            cached_key_id = _SOURCE_KEY_ID_CACHE.get(source_desc)
            if cached_key_id is not None:
                cached_pub = _PUBLIC_KEY_META_CACHE.get(cached_key_id)
                if cached_pub is not None:
                    _SOURCE_KEY_ID_CACHE.move_to_end(source_desc)
                    _PUBLIC_KEY_META_CACHE.move_to_end(cached_key_id)
                    return cached_key_id, cached_pub

    root_kek = _resolve_signing_root_kek(settings=settings, key_material=key_material)
    # CASCADING CONTRACT [CRYP-01]: Derive ephemeral 32-byte Ed25519 seed; never cache seed bytes.
    seed = derive_subkey(root_kek, SKILL_SIGNING_HKDF_PURPOSE)
    private_key = Ed25519PrivateKey.from_private_bytes(seed)
    pub_bytes = private_key.public_key().public_bytes(
        encoding=serialization.Encoding.Raw,
        format=serialization.PublicFormat.Raw,
    )
    key_id = f"ed25519-{hashlib.sha256(pub_bytes).hexdigest()[:16]}"
    pub_b64 = _b64url_encode(pub_bytes)

    with _SKILL_SIGNATURE_CACHE_LOCK:
        _cache_public_key_meta_locked(source_desc, key_id, pub_b64)

    return key_id, pub_b64


def sign_skill_asset(
    asset: SkillAsset,
    *,
    settings: Settings | None = None,
    key_material: KeyMaterial | None = None,
) -> SkillSignature:
    """Deterministically sign a SkillAsset using Ed25519 derived from MASTER_KEK via HKDF."""
    asset_sha = asset.sha256
    # Check pre-cache source fingerprint -> key_id -> public signature before disk reads or HKDF.
    source_desc = _resolve_source_descriptor(settings=settings, key_material=key_material)
    with _SKILL_SIGNATURE_CACHE_LOCK:
        if source_desc is not None:
            cached_key_id = _SOURCE_KEY_ID_CACHE.get(source_desc)
            if cached_key_id is not None:
                cached_sig = _SKILL_SIGNATURE_CACHE.get((cached_key_id, asset.slug, asset_sha))
                if cached_sig is not None:
                    _SOURCE_KEY_ID_CACHE.move_to_end(source_desc)
                    _SKILL_SIGNATURE_CACHE.move_to_end((cached_key_id, asset.slug, asset_sha))
                    return cached_sig

    root_kek = _resolve_signing_root_kek(settings=settings, key_material=key_material)
    # CASCADING CONTRACT [CRYP-01]: Derive ephemeral 32-byte Ed25519 seed; never cache seed bytes.
    seed = derive_subkey(root_kek, SKILL_SIGNING_HKDF_PURPOSE)
    private_key = Ed25519PrivateKey.from_private_bytes(seed)
    pub_bytes = private_key.public_key().public_bytes(
        encoding=serialization.Encoding.Raw,
        format=serialization.PublicFormat.Raw,
    )
    key_id = f"ed25519-{hashlib.sha256(pub_bytes).hexdigest()[:16]}"
    pub_b64 = _b64url_encode(pub_bytes)
    cache_key = (key_id, asset.slug, asset_sha)

    with _SKILL_SIGNATURE_CACHE_LOCK:
        _cache_public_key_meta_locked(source_desc, key_id, pub_b64)
        cached = _SKILL_SIGNATURE_CACHE.get(cache_key)
        if cached is not None:
            _SKILL_SIGNATURE_CACHE.move_to_end(cache_key)
            return cached

    frame = build_skill_signing_frame(asset.slug, asset.content)
    sig_bytes = private_key.sign(frame)
    result = SkillSignature(
        signing_alg=SKILL_SIGNING_ALG,
        key_id=key_id,
        public_key_ed25519=pub_b64,
        signature_ed25519=_b64url_encode(sig_bytes),
    )
    with _SKILL_SIGNATURE_CACHE_LOCK:
        _SKILL_SIGNATURE_CACHE[cache_key] = result
        _SKILL_SIGNATURE_CACHE.move_to_end(cache_key)
        while len(_SKILL_SIGNATURE_CACHE) > _MAX_SIGNATURE_CACHE_ENTRIES:
            _SKILL_SIGNATURE_CACHE.popitem(last=False)
    return result


def verify_skill_signature(
    slug: str,
    body: str | bytes,
    signature_ed25519: str,
    public_key_ed25519: str,
) -> bool:
    """Verify a base64url Ed25519 signature over the canonical length-prefixed skill frame."""
    try:
        pub_bytes = _b64url_decode(public_key_ed25519)
        sig_bytes = _b64url_decode(signature_ed25519)
        pub_key = Ed25519PublicKey.from_public_bytes(pub_bytes)
        frame = build_skill_signing_frame(slug, body)
        pub_key.verify(sig_bytes, frame)
    except (InvalidSignature, ValueError):
        return False
    return True


class LlmsSkillDescriptor(BaseModel):
    """Public metadata model for a single recommended agent skill."""

    model_config = ConfigDict(extra="forbid")

    slug: str = Field(description="Unique skill slug identifier")
    title: str = Field(description="Human-readable skill title")
    summary: str = Field(description="One-line functional summary")
    install_path: str = Field(description="Recommended local workspace install path")
    url: str = Field(description="HTTP endpoint serving canonical markdown")
    sha256: str = Field(description="SHA-256 fingerprint of canonical markdown content")
    bytes: int = Field(description="Exact byte size of canonical markdown content")
    estimated_tokens: int = Field(description="Rough token count estimate (~4 chars per token)")
    signing_alg: Literal["Ed25519"] = Field(
        default="Ed25519",
        description="Asymmetric signature algorithm over canonical skill frame",
    )
    key_id: str = Field(description="Deterministic fingerprint of the Ed25519 signing public key")
    public_key_ed25519: str = Field(description="Base64url-encoded raw 32-byte Ed25519 public key")
    signature_ed25519: str = Field(
        description="Base64url-encoded 64-byte Ed25519 signature over canonical skill frame"
    )


class LlmsSkillsCatalogResponse(BaseModel):
    """Public catalog response listing recommended skills and onboarding prompt."""

    model_config = ConfigDict(extra="forbid")

    llms_txt_url: str = Field(default="/llms.txt", description="URL to compact /llms.txt map")
    llms_full_url: str = Field(
        default="/llms-full.txt", description="URL to bundled /llms-full.txt"
    )
    signing_alg: Literal["Ed25519"] = Field(
        default="Ed25519",
        description="Asymmetric signature algorithm for all skill assets",
    )
    key_id: str = Field(description="Deterministic fingerprint of the Ed25519 signing public key")
    public_key_ed25519: str = Field(description="Base64url-encoded raw 32-byte Ed25519 public key")
    onboarding_prompt: str = Field(description="Canonical 1-click agent onboarding prompt")
    skills: list[LlmsSkillDescriptor] = Field(description="List of recommended skill descriptors")


_SKILL_WORKFLOW_SETUP_MD: Final[str] = """---
name: kanban-workflow-setup
description: System and workstation onboarding skill for connecting AI coding harnesses (Claude Code, OpenAI Codex, Gemini CLI / Antigravity) to 👍kanban, conducting an interactive 4-axis interview with explicit Pros and Cons, and persisting user preferences to .agents/skills/ and AGENTS.md.
---

# Kanban Workflow Setup Skill

## Overview

This skill guides any AI coding harness (Claude Code, OpenAI Codex / ChatGPT, or Gemini CLI / Antigravity) through onboarding a developer workstation or project with 👍kanban.

## MANDATORY RULE: Interview Before Writing Skills

NEVER apply configurations, modify dot-directories (~/.claude, ~/.codex, ~/.gemini, ~/.agents), install Git hooks, or create skills without completing Phases 1 and 2 first.

### Phase 1: Read-Only Discovery
Inspect current local repository state:
1. Check existing workspace rules and skills (AGENTS.md, CLAUDE.md, .agents/skills/).
2. Check available MCP endpoints (/mcp/agent, /mcp/docs, /mcp/admin).
Do NOT inspect or modify global home/system directories (~/.claude, ~/.codex, ~/.gemini, ~/.agents) unless the user explicitly requests global workstation inspection.

### Phase 2: Interactive 4-Axis Preference Interview
Present the 4 preference axes to the user with explicit Pros, Cons, Speed, and Token-Cost tradeoffs:

#### Axis 1 - Execution Topology
- [1A] Single-Threaded Agent (Solo Execution): One agent executes the entire ticket sequentially (read -> design -> code -> test -> proof -> self/clean-room QA check). Pros: Zero orchestration overhead, simplest linear context, ideal for 1-file fixes or single-thread CLI sessions. Cons: Context window bloats on multi-file features, slower wall-clock on multi-ticket backlogs, higher confirmation bias without an independent QA sub-agent.
- [1B] Teamwork (Coordinator + Specialized Sub-Agents) [Recommended]: Coordinator delegates discrete phases (specialist consultation -> implementation builder sub-agent -> passive read-only reality-checker sub-agent) and reuses persistent conversationIds (~1/100th cached input token cost). Pros: Clean coordinator context, independent clean-room QA, 2x-3x faster on multi-part tickets. Cons: Moderate handoff overhead via docs/qa/<TICKET_ID>/.
- [1C] Multi-Agent Swarm (Parallel Worktree Builders + Persistent Roster): Coordinator acts purely as a state machine on the shared board with parallel worktree builders (b-<ticket>, workspace: "share"), persistent waiting reviewers (api-spec, ui-spec, merge-ci, monitor costing 0 tokens while asleep), reusable live full-stack verifiers, and clean-room reality-checker auditors. Pros: Maximum wave velocity across 5-50+ tickets, strict branch isolation. Cons: Highest coordination and merge-gate surface; overkill for a single small fix.

#### Axis 2 - Token Budget & Model Tier Strategy
- [2A] Quota-Sipping / Cost-Optimized Tier [Recommended]: Flagship Coordinator (Gemini 4 Carbon/Pro, Claude Opus/Sonnet, Codex) + fast/lightweight workers (Gemini 4 Hydrogen, Claude Haiku, GPT-4o-mini / Codex fast tier) + persistent context-cached conversations. Pros: 2x-4x+ effective quota runway, fastest per-turn latency. Cons: Requires literal, tightly scoped kanban-ticket definitions.
- [2B] Balanced Hybrid Tier: Mid/flagship coding models (Claude Sonnet, Gemini 4 Carbon, GPT-4o) for architecture and complex implementation diffs + fast models (Gemini 4 Hydrogen, Haiku, Codex fast) for unit test expansion, linting, and reality-checker audits. Pros: Strong zero-shot depth on complex refactors while saving 50-70% of QA/test tokens. Cons: Moderate token burn on large implementation diffs.
- [2C] Unconstrained / Max-Compute Tier ("Spare No Expense"): User has abundant token budget and wants frontier flagship models (OpenAI Sol MAX, Claude Ultra / Opus, or Gemini Carbon / Neon) to execute all planning, coding, testing, and verification end-to-end (either single-threaded or across every sub-agent/swarm worker). Pros: Maximum reasoning depth on novel cryptography, concurrency, or ambiguous greenfield architecture without model-tier handoffs. Cons: Highest token consumption (4x-5x+ vs. fast tier), slower per-turn generation latency, and faster rate-limit/quota depletion.

#### Axis 3 - QA, Coverage & CI Rigor
- [3A] Pragmatic Baseline (>=80% Unit Coverage + Lightweight QA Check): Feature unit tests (>=80% target) + single verification pass before complete_work.
- [3B] Clean-Room Forensic reality-checker + Specialist Gates + >=95% Coverage [Recommended]: Mandatory UI Specialist Gate (ui-specialist-review.md), Dual API+UI Specialist Gate (api-specialist-review.md + ui-specialist-review.md), passive Clean-Room reality-checker Grade-A READY certification posted verbatim in complete_work, >=95% per-module unit coverage, zero-mock local container verification, and green Dash CI/CD verification.

#### Axis 4 - Persistence Scope
- [4A] Local Project Folder Only (.agents/skills/ and AGENTS.md) [Default / Recommended]: Restrict skills and workspace configuration strictly to the local repository (.agents/skills/ and AGENTS.md with local symlinks like CLAUDE.md -> AGENTS.md). Zero global home/system dot-directory modification.
- [4B] Global User Workstation (~/.agents/skills/ linked into ~/.claude/skills/, ~/.codex/skills/, ~/.gemini/skills/, ~/.gemini/config/skills/): Only if explicitly requested by the user.
- [4C] Both Project & Global: Dual persistence, only if explicitly requested by the user.

### Phase 3: Persistence After Confirmation
Once the user confirms choices:
1. Write chosen settings into AGENTS.md and .agents/skills/.
2. Create cross-harness symlinks in local project (refuse unexpected symlinks and verify repo-root containment first):
   - Project: verify `AGENTS.md` and `.claude` are non-symlinks and contained in the repo root, then link `CLAUDE.md -> AGENTS.md` and `.claude/skills -> ../.agents/skills`
   - Global: Only if user explicitly selected [4B] or [4C], link ~/.agents/skills to active harness skill dirs.
3. Verify with scripts.check_no_dashes (zero em-dashes or en-dashes).
"""

_SKILL_KANBAN_TICKET_MD: Final[str] = """---
name: kanban-ticket
description: System-level standard for authoring and refining tightly scoped Kanban tickets with mandatory feature unit testing, literal Definitions of Done, and passive forensic Verification Proof packets for reality-checker.
---

# Kanban Ticket Skill

## Overview

This skill defines the mandatory structure and scoping rules for creating and updating Kanban tickets across Claude Code, OpenAI Codex, and Gemini CLI / Antigravity. Every ticket must be atomic, tightly scoped, unit-tested, and forensically auditable by the reality-checker sub-agent running on a fast, lightweight model without requiring reality-checker to run commands, execute tests, or visit live websites.

## Core Principles for Scoped Tickets

0. Deduplicate & Consult Specialists Before Creating Tickets:
   - Search First (search_tickets): Always search Backlog, Todo, and In Progress before creating a new ticket. If an existing ticket already covers the target area, update that ticket in-place (update_ticket).
   - Consult Domain Specialists in Parallel: Consult relevant specialists (UX/Frontend, Backend, Security) on fast models before finalizing ticket specifications.
   - Do Not Auto-Start Implementation: When asked to create or update tickets, stop once the tickets are created/updated and wait for explicit instruction before calling begin_work.
1. Single-Ticket Boundary (No Cross-Ticket Bleed):
   - A ticket's Definition of Done and Verification Proof must only test artifacts, files, and behaviors that exist after completing that specific ticket.
2. Literal, Non-Rhetorical Specifications:
   - Avoid figures of speech or ambiguous marketing adjectives. Specify exact file paths, functions, status codes, and byte limits.
3. Mandatory Feature Unit Testing (>=95% Project Coverage Standard):
   - Every feature or code ticket must require unit tests specifically exercising the new/modified logic introduced in that ticket, running against clean isolated database state per test (SAVEPOINT / template DB).
4. Passive Forensic Verification Proof (docs/qa/<TICKET_ID>/):
   - reality-checker does not run commands or visit URLs.
   - The Verification Proof section must mandate a self-contained forensic proof directory at docs/qa/<TICKET_ID>/ containing raw outputs (diffs, test results, build checks, specialist sign-offs, and screenshots).
5. State Machine Guard (begin_work Sort-Order Guard):
   - If calling begin_work transitions a ticket to a custom state that has sort_order=0, immediately call transition_ticket to move it to "In Progress".
6. Protected Pre-Production Instance Invariant:
   - Never modify or treat the operator's protected pre-production or production instance (e.g., kanban.example.com) as a destructive test bed. Only non-destructive validation is permitted.

## Standard 5-Section Ticket Template

1. User Story: As a <role>, I need <capability> so that <benefit>.
2. Scoped Technical Actions: Exact target files, architectural boundaries, and implementation steps.
3. Mandatory Feature Unit Tests: Required positive, negative, and boundary test cases.
4. Scoped Definition of Done: Explicit checklist of completion criteria.
5. Forensic Verification Proof: Mandatory proof artifact bundle in docs/qa/<TICKET_ID>/.
"""

_SKILL_AGENT_MANAGER_MD: Final[str] = """---
name: kanban-agent-manager
description: System-level Agent Manager workflow for orchestrating Kanban ticket execution across sub-agents, enforcing the reality-checker forensic QA gate on a fast model, managing ticket comments/states, delegating 95% unit test coverage, and opening tickets for discovered gaps.
---

# Kanban Agent Manager Skill

## Overview

This skill defines the Agent Manager orchestration workflow for coordinating ticket execution across sub-agents, managing ticket state lifecycles, and enforcing quality gates in 👍kanban.

## Workflow Rules

1. Ticket Ownership & In Progress State:
   - The Agent Manager (or builder) marks the ticket In Progress via begin_work (or transition_ticket to In Progress if begin_work lands on sort_order=0).
   - Post an initial execution plan comment to the ticket.
2. Parallel Specialist Consultation:
   - Consult domain specialists in parallel (UX/Frontend, Backend, Security) before writing implementation code.
3. Sub-Agent Delegation & Context Isolation:
   - Delegate implementation to builder sub-agents with dedicated workspace shares or branches.
   - Maintain clean coordinator context; reuse conversationIds where supported.
4. Passive Forensic Reality-Checker Gate:
   - When implementation is complete and docs/qa/<TICKET_ID>/ is fully populated, invoke the reality-checker sub-agent on a fast model (Gemini 4 Hydrogen, Claude Haiku, Codex fast).
   - reality-checker operates strictly in Passive Forensic Verification Mode: zero test execution, zero shell commands, zero browser actions.
   - Only a Grade-A READY certification permits closing the ticket.
5. Closing Work (complete_work):
   - Post the full reality-checker certification report and specialist sign-offs into ticket comments.
   - Call complete_work to transition ticket to Done.
6. Post-Completion Coverage & Gap Creation:
   - Delegate >=95% unit test coverage verification to a fast tester sub-agent.
   - Open atomic tickets for any gaps or edge cases discovered during execution.
"""

_SKILL_REALITY_CHECKER_MD: Final[str] = CANONICAL_REALITY_CHECKER_SUBAGENT_MD

_LLMS_SETUP_TXT_TEMPLATE: Final[str] = """# 👍kanban Stage 1: Local Docker Boot

> Progressive first-boot setup for AI coding agents. Execute sequentially; verify health.

## 1. Check Docker
Verify `docker info` and `docker ps -a --filter name=^thumbs-up-kanban$`.
- If healthy on `http://localhost:8080/api/v1/healthz`, skip to Step 4.
- Bind strictly to loopback `127.0.0.1:8080:8080` unless user overrides.

## 2. Start Hardened Container
Set `KB_IMAGE` to a digest-pinned `ThumbsUp-HQ/kanban` release verified via `cosign verify --key cosign.pub` (never `:latest`):
```bash
KB_IMAGE="ghcr.io/thumbsup-hq/thumbs-up-kanban@sha256:<RELEASE_DIGEST>"
docker run -d \\
  --name thumbs-up-kanban \\
  --restart unless-stopped \\
  --security-opt no-new-privileges:true \\
  --cap-drop=ALL \\
  --pids-limit 512 \\
  --memory 2g \\
  -p 127.0.0.1:8080:8080 \\
  -e KB_PUBLIC_ORIGIN=http://localhost:8080 \\
  -v kanban_data:/var/lib/kanban/data \\
  --tmpfs /run/kanban:rw,noexec,nosuid,nodev,size=16m \\
  "$KB_IMAGE"
```

## 3. Wait for HTTP 200 & Verify Storage
```bash
for i in $(seq 1 45); do
  code=$(python3 -c "import urllib.request; print(urllib.request.urlopen('http://localhost:8080/api/v1/healthz', timeout=2).status)" 2>/dev/null || echo 0)
  [ "$code" = "200" ] && break
  sleep 2
done
[ "$code" = "200" ] || { docker logs --tail 50 thumbs-up-kanban; exit 1; }
docker exec thumbs-up-kanban kanban-ctl verify-install --strict-storage
```

## 4. Next Step
Read `http://localhost:8080/llms.txt` and follow `### 0. First-Time Local Setup (Progressive Discovery)`.
"""

_LLMS_SETUP_STAGES: Final[dict[str, str]] = {
    "stage-2-admin": """# 👍kanban Stage 2: Autonomous Persona Bootstrap & Cleanup

Act autonomously. Do NOT pause for a multi-question setup interview.

## 1. Validate Project Name, Key, and Persona Preset
Inspect repo manifests (`package.json`, `pyproject.toml`, `Cargo.toml`, `go.mod`, dir name):
- `KB_PROJECT_NAME`: printable repo name without control chars (fallback `General`).
- `KB_PROJECT_KEY`: strict `^[A-Z][A-Z0-9]{1,9}$` (fallback `GEN`).
- `KB_PRESET`: pass `--preset security` (seeds `cve-id`, `impact`, `likelihood`) for AppSec/pentest repos (`SECURITY.md` advisories, `semgrep`, `trivy`, `codeql`); else `--preset developer`.

## 2. Run Non-Interactive CLI Bootstrap (Secrets Outside Agent Context)
Write credentials to an operator-only `0600` file (or human TTY prompt). NEVER print admin secrets to stdout or agent chat context:
```bash
# Validate KB_PROJECT_KEY matches ^[A-Z][A-Z0-9]{1,9}$ and KB_PRESET is developer|security
docker exec -e KB_PROJECT_NAME -e KB_PROJECT_KEY -e KB_PRESET thumbs-up-kanban \\
  sh -eu -c 'umask 077; kanban-ctl auth bootstrap --project-name "$KB_PROJECT_NAME" --project-key "$KB_PROJECT_KEY" --preset "$KB_PRESET" --json-out /run/kanban/bootstrap.json'
```
Do NOT read `temp_password` or `bootstrap_api_key` into agent context. Instruct the human operator to read/rotate them directly from the `0600` file (or TTY).

## 3. Optional Local Ollama (Explicit User Confirmation Required)
Probe `http://localhost:11434/api/tags`. Before configuring `provider_kind: "ollama"`, `base_url: "http://host.docker.internal:11434"` (note SSRF policy / allowlist), or discovered models, obtain **explicit user confirmation** and let the human apply it via Admin UI or an operator-side script.

## 4. Revoke Ephemeral Bootstrap Key & Advance
```bash
docker exec thumbs-up-kanban kanban-ctl auth revoke-bootstrap
```
Advance immediately to `http://localhost:8080/llms-setup/stage-3-skills.txt`.
""",
    "stage-3-skills": """# 👍kanban Stage 3: Repo-Local Skills

Install strictly inside repo (`.agents/skills/`, `AGENTS.md`). Never touch `~/` dotfiles unless asked.

## 1. Download & Verify Skills
Verify `X-Kanban-Skill-Signature`/`sha256` against pinned upstream Ed25519 key or Cosign-verified `SHA256SUMS.txt` (`cosign.pub`) before writing files. Never trust same-response `public_key_ed25519` (TOFU):
- `/llms-skills/kanban-ticket.md` -> `.agents/skills/kanban-ticket/SKILL.md`
- `/llms-skills/kanban-agent-manager.md` -> `.agents/skills/kanban-agent-manager/SKILL.md`
- `/llms-skills/reality-checker.md` (verbatim) -> `.agents/skills/kanban-agent-manager/references/reality-checker.md`

## 2. Safe Cross-Harness Symlinks
```bash
r=$(pwd -P); [ ! -L AGENTS.md ] && [ ! -L .agents ] && [ ! -L .claude ] || exit 1
case "$(realpath -m AGENTS.md)" in "$r"/*) ;; *) exit 1;; esac
case "$(realpath -m .claude)" in "$r"/*) ;; *) exit 1;; esac
[ ! -e CLAUDE.md ] || [ -L CLAUDE.md ] || exit 1
ln -sf AGENTS.md CLAUDE.md && mkdir -p .claude
[ ! -e .claude/skills ] || [ -L .claude/skills ] || exit 1
ln -sfn ../.agents/skills .claude/skills
```

## 3. Add Trigger Block to `AGENTS.md`
```markdown
<!-- BEGIN THUMBS-UP-KANBAN WORKFLOW -->
## 👍kanban Triggers
- **Plan:** Follow `.agents/skills/kanban-ticket/SKILL.md`; stop until commanded.
- **Exec:** Follow `.agents/skills/kanban-agent-manager/SKILL.md` (worktrees, >=95% tests, `docs/qa/<ID>/`, `reality-checker`).
<!-- END THUMBS-UP-KANBAN WORKFLOW -->
```

## 4. Advance
Advance to `http://localhost:8080/llms-setup/stage-4-handoff.txt`.
""",
    "stage-4-handoff": """# 👍kanban Stage 4: Two-Tab Custody Handoff

Your local instance is bootstrapped and repo-local skills are verified. Hand custody back to the human with zero secrets in URLs, files, or agent chat.

## 1. Open Two Secret-Free Browser Tabs
Pass `KB_PROJECT_KEY` via environment (never interpolate `<KEY>` into `python3 -c`):
```bash
KB_PROJECT_KEY="$KB_PROJECT_KEY" python3 - <<'PY'
import os, re, urllib.parse, webbrowser
key = os.environ["KB_PROJECT_KEY"]
if not re.fullmatch(r"[A-Z][A-Z0-9]{1,9}", key):
    raise SystemExit("Invalid project key")
webbrowser.open("http://localhost:8080/settings/profile?onboarding=password#change-password")
query = urllib.parse.urlencode({"scope": "project", "project": key, "onboarding": "token"})
webbrowser.open(f"http://localhost:8080/settings/mcp?{query}")
PY
```
If headless, print both URLs directly (substituting validated `KB_PROJECT_KEY`):
- Tab 1: `http://localhost:8080/settings/profile?onboarding=password#change-password`
- Tab 2: `http://localhost:8080/settings/mcp?scope=project&project=<KEY>&onboarding=token`

## 2. Final Handoff Summary (No Secrets in Chat)
Report concisely to the user (NEVER read or paste `temp_password` into chat):
1. Project name, validated key (`KB_PROJECT_KEY`), and preset (`security` or `developer`).
2. Local Ollama confirmation status (only configure after explicit user approval).
3. Direct the human to read username `admin` and one-time `temp_password` from the operator-only `0600` file (`/run/kanban/bootstrap.json`) or human TTY, then delete the file after rotation.
4. Next human steps:
   - **Tab 1:** Sign in, enroll MFA (TOTP/Passkey), and set a permanent password.
   - **Tab 2:** Mint your scoped `kb_agt_*` key for this project.
""",
}

_LLMS_TXT_TEMPLATE: Final[str] = """# 👍kanban - Agent-First, Security-First Kanban Platform

> Open-source (Apache-2.0), Security-First (Priority #0), Agent-First (Priority #1) Kanban, Ticketing, and Knowledge Platform. Embedded PostgreSQL 16 with FORCE RLS, 24 low-token MCP tools across 3 isolated surfaces, canonical Markdown only, and zero SaaS AI paywalls.

## Key Links

- [First-Boot Setup Guide](/llms-setup.txt): Progressive local container bootstrap instructions.
- [Official Agent Skills Index](/llms-skills): Signed skill catalog (verify against pinned upstream key or Cosign-verified manifest; never trust same-response key / TOFU).
- [Getting Started Documentation](/docs/getting-started): Operator and developer quickstart guide.
- [Feature Comparison Matrix](/docs/feature-comparison): Technical architecture and zero-telemetry comparison.
- [Source Repository](https://github.com/ThumbsUp-HQ/kanban): Apache-2.0 open-source repository.

## Humans

If you are a human developer configuring your workspace, either:
- Copy and paste the contents of `/llms.txt` into your AI coding agent (Claude Code, OpenAI Codex, Gemini CLI / Antigravity, Cursor), or
- Deliver this `/llms.txt` URL directly to your agent (e.g., *"Read `<this-url>` and onboard this workspace to 👍kanban"*).

## Agents

### 0. First-Time Local Setup (Progressive Discovery)

Check instance initialization immediately via `GET /api/v1/setup/status`:
- If `{"initialized": false}` (fresh first boot): execute these 3 stages strictly in order without pausing for questionnaires:
  1. `GET /llms-setup/stage-2-admin.txt` - Autonomous persona detection (`developer` vs `security`), validated project naming, `kanban-ctl auth bootstrap` writing credentials to an operator-only `0600` file or human TTY (never stdout/chat), user-confirmed Ollama wiring, and `kanban-ctl auth revoke-bootstrap`.
  2. `GET /llms-setup/stage-3-skills.txt` - Verify skill signatures against pinned upstream key or Cosign-verified manifest (never same-response TOFU), then install repo-local `.agents/skills/` and safe `AGENTS.md` triggers.
  3. `GET /llms-setup/stage-4-handoff.txt` - Cross-platform 2-tab browser handoff (env-passed key, secret-free URLs); human reads `temp_password` from the `0600` file or TTY (never agent chat).
- If `{"initialized": true}`: skip Stage 2 bootstrap; run `GET /llms-setup/stage-3-skills.txt` if local `.agents/skills/` are not yet installed, then use Section `1.`..`4.` below.

### 1. Platform & 3-Surface MCP Quick-Map

Access 👍kanban programmatically via Model Context Protocol (MCP) or REST APIs:
- Agent Surface (/mcp/agent): 9 tools for ticket workflow (search_tickets, read_ticket, create_ticket, update_ticket, begin_work, transition_ticket, complete_work, add_comment, link_objects).
- Docs Surface (/mcp/docs): 3 knowledge tools (search, create, update).
- Admin Surface (/mcp/admin): 12 governance tools with 2-stage destructive confirmation.
- Authentication: OAuth 2.1 with PKCE (S256) or scoped MCP API tokens (kb_agt_* / kb_doc_* / kb_adm_*).
- Level of Detail (LOD) Tiers: summary (strict 1,000-token cap), standard, and full.

### 1b. Low-Context Agent Workflow

search_tickets(query="project:KEY") [started -> unstarted -> backlog] -> read_ticket(KEY) -> begin_work -> transition_ticket(KEY, "Done") or complete_work(identifier)

- Triage boards in 2 steps: scan open items with search_tickets(query="project:KEY") (defaults to open stages ordered started -> unstarted -> backlog), then inspect one ticket at a time via read_ticket(identifier="KEY-N"); avoid bulk standard searches.

- Transition -> Clean-Room Agent Gate -> Done. When a transition agent is attached, REST returns 202 pending_agent_gate asynchronously; MCP complete_work waits inline (concurrency=1 per ticket) and returns {grade, passed, status, verdict, comment, findings, execution_id} or pending_agent_gate/timeout.
- The gate posts its full review comment and records audit_comment_id, plain-text reason_preview (<= 280 chars), and grade on gate activity events. Do not write self-attestation boilerplate.
- Submit one ticket at a time (concurrency=1) when a gate is attached; complete_work also accepts a batch list where each ticket gets its own receipt.
- Gate Wiring Map (4 Steps -> [Automating Workflows and QA Gates](/docs/automating-workflows-and-qa-gates)):
  1. AI Provider (/admin/ai): probe models, timeout_ms up to 3600000 ms (60m ceiling + 5m / 300000 ms final verdict reserve), Ollama num_ctx 2048..262144 (default 65536).
  2. Git Binding (/projects/<KEY>/settings/workflows): bind :ro bare mirror under STOR-03 (git_mirrors_data) + refresh.
  3. Agent Definition (/admin/agents): select repo_access_mode + read tools (including repo_view_image for raster screenshots), run :validate.
  4. Workflow Hook: attach * Any State -> Done agent_interceptor (fail_closed); inspect ✅🤖 / ⏳🤖 / 🛑🤖 Gate Transaction Transcripts in the 🤖 Gates tab.
- Platform Contracts & UI Navigation:
  - Storage (STOR-01..08): KB_DATA_DIR=/var/lib/kanban/data/* (attachments_data, git_mirrors_data, backups_data, imports_data, zero /tmp production defaults; preserve MASTER_KEK/KB_AUTH_PEPPER on DB restore).
  - Media Proxy: /api/v1/media-proxy supports Dual-Auth (signed sig/exp OR authenticated session), <= 3 SSRF-pinned redirects, KANBAN_MEDIA_PROXY_ALLOWED_HOSTS, and <MediaViewport> fallback.
  - UI & Settings: Ctrl+K/Cmd+K palette, Shift+W workspace switcher, Shift+P project switcher, ? shortcuts, General (👍) workspace, custom icons, card flip/reverse-flip, 44x44px touch reorder pill, 10-tab Project Settings, and custom workflow state emojis (e.g. 💡 Crazy_Ideas).
- Self-guiding error codes:
  - LEASE_STALE: your begin_work lease expired; call begin_work again, then retry.
  - GATE_REJECTED: genuine QA veto (🛑🤖, increments rework_rejection_streak); read comment, fix work, retry.
  - REWORK_LOOP_LIMIT_EXCEEDED: 3 consecutive 🛑🤖 vetoes tripped breaker; requires human transition or reset-rework-breaker.
  - GATE_TIMEOUT: gate exceeded deadline (decision="timed_out", outcome_kind="timeout", system_error=false, posts 🛑🤖 timeout header, fails closed, rework_rejection_streak unchanged); retry same call.
  - GATE_REJECTED with system_error=true (⚠️🤖): non-timeout runtime/harness fault (decision="error", outcome_kind="system_error", rework_rejection_streak unchanged; never emits GATE_ERROR); inspect comment and retry.
  - CAPABILITY_MISSING: your token lacks the required scope; ask an admin to grant it.

### 2. How to Create & Approach Tickets (kanban-ticket Rules)

When authoring or executing tickets:
1. Search First: Always call search_tickets to deduplicate before creating.
2. Parallel Specialist Consultation: Consult UX, Backend, and Security specialists before drafting or coding.
3. Stop After Creation: Do not auto-start begin_work when asked to create tickets. Wait for explicit instruction.
4. Literal Specifications: Exact file paths, HTTP codes, byte budgets, and non-rhetorical criteria.
5. Mandatory Feature Unit Tests: Unit tests specifically covering new logic with clean-DB isolation (>=95% target).
6. 5-Section Ticket Template: User Story, Scoped Technical Actions, Mandatory Feature Unit Tests, Scoped Definition of Done, and Forensic Verification Proof in docs/qa/<TICKET_ID>/.
7. State Machine Guard: If begin_work lands on a custom state with sort_order=0, transition ticket to "In Progress".
8. Protected Instance Invariant: Never treat the operator's protected pre-production or production instance (e.g., kanban.example.com) as a destructive test bed.

### 3. Mandatory Interactive Onboarding Directive ("Interview Before Writing Skills")

Before writing any agent skills or changing project configs, you MUST complete:
- Phase 1: Read-only inspection of the local repository (AGENTS.md and .agents/skills/) unless the user explicitly requests global workstation inspection.
- Phase 2: Interactive user interview across the 4 core preference axes:
  - Axis 1 (Execution Topology): [1A] Single-Threaded Agent (Solo Execution), [1B] Teamwork (Coordinator + Sub-Agents) [Recommended], [1C] Multi-Agent Swarm (Parallel Worktree Builders).
  - Axis 2 (Token Budget & Model Tier): [2A] Quota-Sipping Gemini 4 Hydrogen / Haiku [Recommended], [2B] Balanced Hybrid (Sonnet / Carbon + Gemini 4 Hydrogen / Haiku), [2C] Unconstrained Sol MAX / Claude Ultra / Gemini Carbon.
  - Axis 3 (QA, Coverage & CI Rigor): [3A] Pragmatic Baseline (>=80%), [3B] Clean-Room Forensic reality-checker + >=95% Coverage [Recommended].
  - Axis 4 (Persistence Scope): [4A] Local Project Folder Only (.agents/skills/ and AGENTS.md) [Default / Recommended], [4B] Global User Workstation, [4C] Both Project & Global.
- Phase 3: Persist confirmed selections to .agents/skills/ and AGENTS.md with cross-harness symlinks.

### 4. Recommended Skills Catalog

Install the official 👍kanban skills:
- [Workflow Setup](/llms-skills/kanban-workflow-setup.md)
- [Ticket Authoring](/llms-skills/kanban-ticket.md)
- [Agent Manager](/llms-skills/kanban-agent-manager.md)
- [Reality-Checker QA Gate](/llms-skills/reality-checker.md)
- [Full Bundle](/llms-full.txt)
"""


_DIAL_DOWN_RULE_BULLET: Final[str] = (
    "- Reconfiguration & Idempotent Dial-Down: If switching down levels or disabling skills, "
    "refuse symlinks and verify repo-root containment before deleting unselected "
    "`.agents/skills/kanban-*` folders or pruning the "
    "`<!-- BEGIN THUMBS-UP-KANBAN WORKFLOW -->` block in `AGENTS.md`."
)


def _build_workflow_setup_skill_md(cfg: OnboardingCastConfig) -> str:
    """Build deterministic kanban-workflow-setup skill markdown for cast_config."""
    base = _SKILL_WORKFLOW_SETUP_MD.strip()
    if cfg == OnboardingCastConfig():
        return base + "\n"
    return (
        f"{base}\n\n## Active Cast Configuration\n"
        f"- level: `{cfg.level}`\n"
        f"- execution_topology: `{cfg.execution_topology}`\n"
        f"- planning_subagents: `{cfg.planning_subagents}`\n"
        f"- enable_closing_gates: `{str(cfg.enable_closing_gates).lower()}`\n"
        f"- persistence_scope: `{cfg.persistence_scope}`\n"
    )


def _build_kanban_ticket_skill_md(cfg: OnboardingCastConfig) -> str:
    """Build deterministic kanban-ticket skill markdown from composable blocks."""
    if cfg == OnboardingCastConfig():
        return _SKILL_KANBAN_TICKET_MD.strip() + "\n"

    if cfg.enable_closing_gates:
        overview_tail = (
            " and forensically auditable by the reality-checker sub-agent running on a fast, "
            "lightweight model without requiring reality-checker to run commands, execute tests, "
            "or visit live websites."
        )
    else:
        overview_tail = (
            " with concise verification evidence (unit test results and git diff) without "
            "automated closing gates."
        )

    if cfg.planning_subagents == "none":
        planning_line = (
            "   - Solo Scoping (No Planning Sub-Agents): Author the ticket directly without "
            "spawning specialist planning sub-agents or producing specialist review files."
        )
    elif cfg.planning_subagents == "single":
        planning_line = (
            "   - Single-Specialist Consultation: Consult one primary domain specialist on a "
            "fast model when boundaries are ambiguous before finalizing ticket specifications."
        )
    else:
        planning_line = (
            "   - Consult Domain Specialists in Parallel: Consult relevant specialists "
            "(UX/Frontend, Backend, Security) on fast models before finalizing ticket "
            "specifications."
        )

    coverage_target = (
        ">=95%" if (cfg.enable_closing_gates or cfg.level == "level_4_factory") else ">=80%"
    )

    if cfg.enable_closing_gates:
        specialist_note = (
            "specialist sign-offs, and screenshots"
            if cfg.planning_subagents != "none"
            else "and screenshots"
        )
        proof_block = (
            "4. Passive Forensic Verification Proof (docs/qa/<TICKET_ID>/):\n"
            "   - reality-checker does not run commands or visit URLs.\n"
            "   - The Verification Proof section must mandate a self-contained forensic proof "
            "directory at docs/qa/<TICKET_ID>/ containing raw outputs (diffs, test results, "
            f"build checks, {specialist_note})."
        )
        template_proof = (
            "5. Forensic Verification Proof: Mandatory proof artifact bundle in "
            "docs/qa/<TICKET_ID>/."
        )
    else:
        proof_block = (
            "4. Verification Evidence (docs/qa/<TICKET_ID>/):\n"
            "   - Record unit test results, lint/type checks, and diff summary in "
            "docs/qa/<TICKET_ID>/ without automated closing gates."
        )
        template_proof = "5. Verification Evidence: Unit test output and diff summary."

    return "\n".join(
        [
            "---",
            "name: kanban-ticket",
            (
                "description: System-level standard for authoring and refining tightly scoped "
                "Kanban tickets with mandatory feature unit testing and literal Definitions of Done."
            ),
            "---",
            "",
            "# Kanban Ticket Skill",
            "",
            "## Overview",
            "",
            (
                "This skill defines the mandatory structure and scoping rules for creating and "
                "updating Kanban tickets across Claude Code, OpenAI Codex, and Gemini CLI / "
                "Antigravity. Every ticket must be atomic, tightly scoped, unit-tested"
                + overview_tail
            ),
            "",
            "## Core Principles for Scoped Tickets",
            "",
            "0. Deduplicate & Scope Before Creating Tickets:",
            (
                "   - Search First (search_tickets): Always search Backlog, Todo, and In Progress "
                "before creating a new ticket. If an existing ticket already covers the target "
                "area, update that ticket in-place (update_ticket)."
            ),
            planning_line,
            (
                "   - Do Not Auto-Start Implementation: When asked to create or update tickets, "
                "stop once the tickets are created/updated and wait for explicit instruction "
                "before calling begin_work."
            ),
            "1. Single-Ticket Boundary (No Cross-Ticket Bleed):",
            (
                "   - A ticket's Definition of Done and Verification Proof must only test "
                "artifacts, files, and behaviors that exist after completing that specific ticket."
            ),
            "2. Literal, Non-Rhetorical Specifications:",
            (
                "   - Avoid figures of speech or ambiguous marketing adjectives. Specify exact "
                "file paths, functions, status codes, and byte limits."
            ),
            f"3. Mandatory Feature Unit Testing ({coverage_target} Project Coverage Standard):",
            (
                "   - Every feature or code ticket must require unit tests specifically "
                "exercising the new/modified logic introduced in that ticket, running against "
                "clean isolated database state per test (SAVEPOINT / template DB)."
            ),
            proof_block,
            "5. State Machine Guard (begin_work Sort-Order Guard):",
            (
                "   - If calling begin_work transitions a ticket to a custom state that has "
                'sort_order=0, immediately call transition_ticket to move it to "In Progress".'
            ),
            "6. Protected Pre-Production Instance Invariant:",
            (
                "   - Never modify or treat the operator's protected pre-production or production "
                "instance (e.g., kanban.example.com) as a destructive test bed. Only "
                "non-destructive validation is permitted."
            ),
            "",
            "## Standard 5-Section Ticket Template",
            "",
            "1. User Story: As a <role>, I need <capability> so that <benefit>.",
            (
                "2. Scoped Technical Actions: Exact target files, architectural boundaries, "
                "and implementation steps."
            ),
            "3. Mandatory Feature Unit Tests: Required positive, negative, and boundary test cases.",
            "4. Scoped Definition of Done: Explicit checklist of completion criteria.",
            template_proof,
            "",
        ]
    )


def _build_agent_manager_skill_md(cfg: OnboardingCastConfig) -> str:
    """Build deterministic kanban-agent-manager skill markdown from composable blocks."""
    if cfg == OnboardingCastConfig():
        return _SKILL_AGENT_MANAGER_MD.strip() + "\n"

    if cfg.planning_subagents == "none":
        planning_rule = (
            "2. Direct Execution (No Planning Committee):\n"
            "   - Proceed directly from ticket read to implementation without spawning "
            "planning specialist sub-agents."
        )
    elif cfg.planning_subagents == "single":
        planning_rule = (
            "2. Single-Specialist Consultation:\n"
            "   - Consult one primary domain specialist before writing complex implementation "
            "code."
        )
    else:
        planning_rule = (
            "2. Parallel Specialist Consultation:\n"
            "   - Consult domain specialists in parallel (UX/Frontend, Backend, Security) "
            "before writing implementation code."
        )

    if cfg.execution_topology == "single_thread":
        topology_rule = (
            "3. Single-Worker Sequential Execution:\n"
            "   - Execute read -> implement -> test sequentially in a single agent context "
            "with zero sub-agent fanout."
        )
    elif cfg.execution_topology == "teamwork":
        topology_rule = (
            "3. Teamwork Delegation & Context Isolation:\n"
            "   - Delegate discrete subtasks to bounded sub-agents and reuse conversationIds "
            "where supported."
        )
    else:
        topology_rule = (
            "3. Sub-Agent Delegation & Context Isolation:\n"
            "   - Delegate implementation to builder sub-agents with dedicated workspace shares "
            "or branches.\n"
            "   - Maintain clean coordinator context; reuse conversationIds where supported."
        )

    if cfg.enable_closing_gates:
        gate_rules = (
            "4. Passive Forensic Reality-Checker Gate:\n"
            "   - When implementation is complete and docs/qa/<TICKET_ID>/ is fully populated, "
            "invoke the reality-checker sub-agent on a fast model (Gemini 4 Hydrogen, Claude "
            "Haiku, Codex fast).\n"
            "   - reality-checker operates strictly in Passive Forensic Verification Mode: zero "
            "test execution, zero shell commands, zero browser actions.\n"
            "   - Only a Grade-A READY certification permits closing the ticket.\n"
            "5. Closing Work (complete_work):\n"
            "   - Post the full reality-checker certification report into ticket comments.\n"
            "   - Call complete_work to transition ticket to Done."
        )
    else:
        gate_rules = (
            "4. Local Verification Before Closure (No Automated Closing Gates):\n"
            "   - Run local unit tests and static checks directly before closing.\n"
            "5. Closing Work (transition_ticket / complete_work):\n"
            "   - Post a concise implementation and test summary comment and transition the "
            "ticket to Done directly without automated closing gates."
        )

    cov_target = (
        ">=95%" if (cfg.enable_closing_gates or cfg.level == "level_4_factory") else ">=80%"
    )
    scope_rule = (
        "Local Project Folder Only (.agents/skills/ and AGENTS.md)."
        if cfg.persistence_scope == "local_only"
        else "Local project folder and user-approved global agent directories."
    )

    return "\n".join(
        [
            "---",
            "name: kanban-agent-manager",
            (
                "description: System-level Agent Manager workflow for executing Kanban tickets "
                "and managing ticket lifecycle transitions in 👍kanban."
            ),
            "---",
            "",
            "# Kanban Agent Manager Skill",
            "",
            "## Overview",
            "",
            (
                "This skill defines the execution workflow for managing ticket state lifecycles "
                f"in 👍kanban (`level={cfg.level}`, `topology={cfg.execution_topology}`)."
            ),
            "",
            "## Workflow Rules",
            "",
            "1. Ticket Ownership & In Progress State:",
            (
                "   - Mark the ticket In Progress via begin_work (or transition_ticket to In "
                "Progress if begin_work lands on sort_order=0)."
            ),
            "   - Post an initial execution plan comment to the ticket.",
            planning_rule,
            topology_rule,
            gate_rules,
            f"6. Coverage ({cov_target}) & Persistence Scope:",
            f"   - Maintain {cov_target} automated unit test coverage on touched modules.",
            f"   - Persistence Scope: {scope_rule}",
            "   - Open atomic tickets for any gaps or edge cases discovered during execution.",
            "",
        ]
    )


@functools.lru_cache(maxsize=64)
def get_skill_assets(
    cast_config: OnboardingCastConfig | None = None,
) -> dict[str, SkillAsset]:
    """Retrieve frozen map of recommended agent skill assets tailored for cast_config."""
    cfg = cast_config or OnboardingCastConfig()
    assets: dict[str, SkillAsset] = {}

    if cfg.level == "level_4_factory":
        assets["kanban-workflow-setup"] = SkillAsset(
            slug="kanban-workflow-setup",
            title="Kanban Workflow Setup & Interactive 4-Axis Agent Onboarding",
            summary=(
                "Workstation onboarding skill for connecting Claude Code, OpenAI Codex, and "
                "Gemini CLI / Antigravity to 👍kanban via a 4-axis preference interview."
            ),
            install_path=".agents/skills/kanban-workflow-setup/SKILL.md",
            content=_build_workflow_setup_skill_md(cfg),
        )

    if cfg.install_ticket_skill:
        assets["kanban-ticket"] = SkillAsset(
            slug="kanban-ticket",
            title="Kanban Ticket Authoring & Scoping Standard",
            summary=(
                "Standard for authoring atomic, tightly scoped Kanban tickets with mandatory "
                "feature unit testing and verification evidence."
            ),
            install_path=".agents/skills/kanban-ticket/SKILL.md",
            content=_build_kanban_ticket_skill_md(cfg),
        )

    if cfg.install_manager_skill:
        assets["kanban-agent-manager"] = SkillAsset(
            slug="kanban-agent-manager",
            title="Kanban Sub-Agent Manager & Fast-Model QA Orchestration",
            summary=(
                "Workflow for coordinating ticket execution, lifecycle transitions, and "
                "verification gates in 👍kanban."
            ),
            install_path=".agents/skills/kanban-agent-manager/SKILL.md",
            content=_build_agent_manager_skill_md(cfg),
        )

    if cfg.enable_closing_gates:
        assets["reality-checker"] = SkillAsset(
            slug="reality-checker",
            title="Reality-Checker Passive Forensic QA Gate Auditor",
            summary=(
                "Evidence-based passive forensic auditor personality that stops fantasy approvals "
                "and requires overwhelming proof for production certification."
            ),
            install_path=".agents/skills/kanban-agent-manager/references/reality-checker.md",
            content=_SKILL_REALITY_CHECKER_MD,
        )

    # Invariant: Each individual skill markdown file must not exceed byte ceiling
    for slug, asset in assets.items():
        if asset.bytes > MAX_SKILL_BYTES:
            msg = f"Skill asset '{slug}' exceeds {MAX_SKILL_BYTES} bytes ({asset.bytes} bytes)"
            raise RuntimeError(msg)

    return assets


@functools.lru_cache(maxsize=64)
def get_llms_setup_txt_content(cast_config: OnboardingCastConfig | None = None) -> str:
    """Retrieve in-memory cached content of Stage 1 /llms-setup.txt."""
    cfg = cast_config or OnboardingCastConfig()
    qs = build_cast_query_string(cfg)
    content = _LLMS_SETUP_TXT_TEMPLATE.strip()
    if qs:
        content = content.replace(
            "http://localhost:8080/llms.txt",
            f"http://localhost:8080/llms.txt{qs}",
        )
    content = f"{content}\n\n{RECONFIGURE_HANDOFF_NOTICE}\n"
    content_bytes = len(content.encode("utf-8"))
    if content_bytes > MAX_LLMS_SETUP_BYTES:
        msg = f"/llms-setup.txt exceeds {MAX_LLMS_SETUP_BYTES} bytes ({content_bytes} bytes)"
        raise RuntimeError(msg)
    return content


def _build_stage_3_skills_content(cfg: OnboardingCastConfig, qs: str) -> str:
    """Build deterministic Stage 3 repo-local skills installation or dial-down skip text."""
    assets = get_skill_assets(cfg)
    installable_slugs = [
        slug
        for slug in ("kanban-ticket", "kanban-agent-manager", "reality-checker")
        if slug in assets
    ]
    handoff_url = f"http://localhost:8080/llms-setup/stage-4-handoff.txt{qs}"

    if not installable_slugs:
        return "\n".join(
            [
                "# 👍kanban Stage 3: Skip Repo-Local Skills (Level 1 Manual MCP-Only)",
                "",
                "Zero repo-local skills are enabled for this onboarding profile (`0` skills).",
                "Do NOT create `.agents/skills/` files or add workflow triggers to `AGENTS.md`.",
                "",
                "## 1. Idempotent Dial-Down Cleanup",
                "If switching down from a higher level (refuse symlinks and verify repo-root containment first):",
                "- Remove only non-symlink `.agents/skills/kanban-*` directories strictly inside repo root.",
                "- Verify `AGENTS.md` is not a symlink and remove any `<!-- BEGIN THUMBS-UP-KANBAN WORKFLOW -->` ... `<!-- END THUMBS-UP-KANBAN WORKFLOW -->` block.",
                "",
                "## 2. Advance",
                f"Skip skill installation and advance immediately to `{handoff_url}`.",
                "",
            ]
        )

    download_lines: list[str] = []
    for slug in installable_slugs:
        asset = assets[slug]
        if slug == "reality-checker":
            download_lines.append(
                f"- `/llms-skills/{slug}.md{qs}` (verbatim, do NOT edit or paraphrase) -> `{asset.install_path}`"
            )
        else:
            download_lines.append(f"- `/llms-skills/{slug}.md{qs}` -> `{asset.install_path}`")

    removed_slugs = [
        slug
        for slug in ("kanban-ticket", "kanban-agent-manager", "reality-checker")
        if slug not in assets
    ]
    prune_note = (
        f"Refuse symlinks and verify repo containment before removing unselected skill files ({', '.join(removed_slugs)})."
        if removed_slugs
        else ""
    )

    if cfg == OnboardingCastConfig():
        trigger_block = """```markdown
<!-- BEGIN THUMBS-UP-KANBAN WORKFLOW -->
## 👍kanban Triggers
- **Plan:** Follow `.agents/skills/kanban-ticket/SKILL.md`; stop until commanded.
- **Exec:** Follow `.agents/skills/kanban-agent-manager/SKILL.md` (worktrees, >=95% tests, `docs/qa/<ID>/`, `reality-checker`).
<!-- END THUMBS-UP-KANBAN WORKFLOW -->
```"""
    else:
        trigger_lines = [
            "```markdown",
            "<!-- BEGIN THUMBS-UP-KANBAN WORKFLOW -->",
            "## 👍kanban Autonomous Workflow Triggers",
        ]
        if "kanban-ticket" in assets:
            trigger_lines.append(
                "- **Trigger 1 (Planning / tickets):** Follow `.agents/skills/kanban-ticket/SKILL.md` "
                "(search first, literal scope, stop until commanded to begin work)."
            )
        if "kanban-agent-manager" in assets:
            gate_note = "reality-checker gate" if cfg.enable_closing_gates else "local test checks"
            trigger_lines.append(
                "- **Trigger 2 (Executing tickets):** Follow `.agents/skills/kanban-agent-manager/SKILL.md` "
                f"(`{cfg.execution_topology}`, {gate_note})."
            )
        trigger_lines.extend(["<!-- END THUMBS-UP-KANBAN WORKFLOW -->", "```"])
        trigger_block = "\n".join(trigger_lines)

    lines: list[str] = [
        "# 👍kanban Stage 3: Repo-Local Skills",
        "",
        "Install strictly inside repo (`.agents/skills/`, `AGENTS.md`). Never touch `~/` dotfiles unless asked.",
        "",
        "## 1. Download & Verify Skills",
        "Verify `X-Kanban-Skill-Signature`/`sha256` against pinned upstream Ed25519 key or Cosign-verified `SHA256SUMS.txt` (`cosign.pub`) before writing files. Never trust same-response `public_key_ed25519` (TOFU):",
        *download_lines,
    ]
    if prune_note:
        lines.extend(["", prune_note])
    lines.extend(
        [
            "",
            "## 2. Safe Cross-Harness Symlinks",
            "```bash",
            "r=$(pwd -P); [ ! -L AGENTS.md ] && [ ! -L .agents ] && [ ! -L .claude ] || exit 1",
            'case "$(realpath -m AGENTS.md)" in "$r"/*) ;; *) exit 1;; esac',
            'case "$(realpath -m .claude)" in "$r"/*) ;; *) exit 1;; esac',
            "[ ! -e CLAUDE.md ] || [ -L CLAUDE.md ] || exit 1",
            "ln -sf AGENTS.md CLAUDE.md && mkdir -p .claude",
            "[ ! -e .claude/skills ] || [ -L .claude/skills ] || exit 1",
            "ln -sfn ../.agents/skills .claude/skills",
            "```",
            "",
            "## 3. Add Trigger Block to `AGENTS.md`",
            trigger_block,
            "",
            "## 4. Advance",
            f"Advance to `{handoff_url}`.",
            "",
        ]
    )
    return "\n".join(lines)


@functools.lru_cache(maxsize=64)
def get_llms_setup_stage_content(
    stage_slug: str,
    cast_config: OnboardingCastConfig | None = None,
) -> str:
    """Retrieve in-memory cached content of a progressive setup stage instruction file."""
    if stage_slug not in ALLOWED_SETUP_STAGE_SLUGS:
        msg = f"Unknown setup stage slug: {stage_slug!r}"
        raise KeyError(msg)
    cfg = cast_config or OnboardingCastConfig()
    qs = build_cast_query_string(cfg)
    if stage_slug == "stage-2-admin":
        content = _LLMS_SETUP_STAGES[stage_slug].strip()
        if qs:
            content = content.replace(
                "/llms-setup/stage-3-skills.txt",
                f"/llms-setup/stage-3-skills.txt{qs}",
            )
        content += "\n"
    elif stage_slug == "stage-3-skills":
        content = _build_stage_3_skills_content(cfg, qs)
    else:
        content = f"{_LLMS_SETUP_STAGES[stage_slug].strip()}\n\n{RECONFIGURE_HANDOFF_NOTICE}\n"

    content_bytes = len(content.encode("utf-8"))
    if content_bytes > MAX_LLMS_SETUP_STAGE_BYTES:
        msg = (
            f"/llms-setup/{stage_slug}.txt exceeds {MAX_LLMS_SETUP_STAGE_BYTES} bytes "
            f"({content_bytes} bytes)"
        )
        raise RuntimeError(msg)
    return content


def _render_key_links_section(qs: str, *, compact: bool = False) -> str:
    """Render llmstxt.org-compatible Markdown link directory for /llms.txt."""
    if compact:
        return "\n".join(
            [
                "## Key Links",
                "",
                f"- [First-Boot Setup](/llms-setup.txt{qs}): Container bootstrap.",
                f"- [Skills Index](/llms-skills{qs}): Signed skill catalog.",
                "- [Getting Started](/docs/getting-started): Operator quickstart.",
                "- [Feature Comparison](/docs/feature-comparison): Capability matrix.",
            ]
        )
    return "\n".join(
        [
            "## Key Links",
            "",
            f"- [First-Boot Setup Guide](/llms-setup.txt{qs}): Progressive local container bootstrap instructions.",
            f"- [Official Agent Skills Index](/llms-skills{qs}): Signed skill catalog (verify against pinned upstream key or Cosign-verified manifest; never trust same-response key / TOFU).",
            "- [Getting Started Documentation](/docs/getting-started): Operator and developer quickstart guide.",
            "- [Feature Comparison Matrix](/docs/feature-comparison): Technical architecture and zero-telemetry comparison.",
            "- [Source Repository](https://github.com/ThumbsUp-HQ/kanban): Apache-2.0 open-source repository.",
        ]
    )


def _build_llms_txt_level_1(cfg: OnboardingCastConfig, qs: str) -> str:
    """Build compact <=2048-byte MCP-only /llms.txt for level_1_manual."""
    assets = get_skill_assets(cfg)
    if not assets:
        guardrail = (
            "### 2. No-Skills & No-Gates Guardrail\n\n"
            "- Installed Skills: `0` (`/llms-skills"
            + qs
            + "` returns `0` skills; do NOT install `.agents/skills/`).\n"
            "- Planning Sub-Agents: `none` (direct single-agent execution).\n"
            "- Closing Gates: `disabled` (no automated closing gates; transition tickets directly via MCP).\n"
        )
    else:
        skill_bullets = "\n".join(
            f"- [{slug}](/llms-skills/{slug}.md{qs})" for slug in sorted(assets.keys())
        )
        guardrail = (
            "### 2. Cast Override Skills\n\n"
            f"- Planning Sub-Agents: `{cfg.planning_subagents}` | Closing Gates: `{str(cfg.enable_closing_gates).lower()}`\n"
            f"{skill_bullets}\n"
        )

    return "\n".join(
        [
            "# 👍kanban - Level 1 Manual MCP-Only Map",
            "",
            "> Open-source (Apache-2.0), Security-First Kanban. MCP map, zero repo skills.",
            "",
            _render_key_links_section(qs, compact=True),
            "",
            "### 0. First-Time Local Setup & Dial-Down Rule",
            "",
            '- Check `GET /api/v1/setup/status`: if `{"initialized": false}`, run `stage-2-admin.txt` -> `stage-3-skills.txt` (skip) -> `stage-4-handoff.txt` (append `'
            + (qs or "?level=level_1_manual")
            + "`). If `true`, skip setup.",
            "- Dial-Down Rule (Idempotent): Refuse symlinks and verify repo containment before deleting `.agents/skills/kanban-*` or pruning `<!-- BEGIN THUMBS-UP-KANBAN WORKFLOW -->` in `AGENTS.md`.",
            f"- {RECONFIGURE_HANDOFF_NOTICE}",
            "",
            "### 1. 3-Surface MCP Quick-Map",
            "",
            "- Agent (`/mcp/agent`): 9 ticket tools (`search_tickets`, `read_ticket`, `create_ticket`, `update_ticket`, `begin_work`, `transition_ticket`, `complete_work`, `add_comment`, `link_objects`).",
            "- Docs (`/mcp/docs`): 3 knowledge tools (`search`, `create`, `update`).",
            "- Admin (`/mcp/admin`): 12 governance tools (2-stage destructive confirmation).",
            "- Auth: OAuth 2.1 PKCE (`S256`) or scoped tokens (`kb_agt_*` / `kb_doc_*` / `kb_adm_*`); `summary` LOD (1,000-token cap).",
            '- Flow: `search_tickets(query="project:KEY")` -> `read_ticket(KEY)` -> `begin_work` -> `transition_ticket(KEY, "Done")` / `complete_work`.',
            "",
            guardrail.rstrip(),
            "",
        ]
    )


def _render_skills_catalog_section(cfg: OnboardingCastConfig, qs: str) -> str:
    """Render ### 4. Recommended Skills Catalog deterministically for active skills."""
    assets = get_skill_assets(cfg)
    label_map = {
        "kanban-workflow-setup": "Workflow Setup",
        "kanban-ticket": "Ticket Authoring",
        "kanban-agent-manager": "Agent Manager",
        "reality-checker": "Reality-Checker QA Gate",
    }
    ordered = ("kanban-workflow-setup", "kanban-ticket", "kanban-agent-manager", "reality-checker")
    lines: list[str] = [
        "### 4. Recommended Skills Catalog",
        "",
    ]
    if not assets:
        lines.append(
            f"No skills are enabled for this profile (`/llms-skills{qs}` returns `0` skills)."
        )
    else:
        lines.append("Install the official 👍kanban skills:")
        lines.extend(
            f"- [{label_map[slug]}](/llms-skills/{slug}.md{qs})"
            for slug in ordered
            if slug in assets
        )
    lines.append(f"- [Full Bundle](/llms-full.txt{qs})")
    return "\n".join(lines)


def _build_llms_txt_level_2_or_3(cfg: OnboardingCastConfig, qs: str) -> str:
    """Build deterministic /llms.txt for level_2_exec and level_3_plan_exec."""
    stage_2_url = f"/llms-setup/stage-2-admin.txt{qs}"
    stage_3_url = f"/llms-setup/stage-3-skills.txt{qs}"
    stage_4_url = f"/llms-setup/stage-4-handoff.txt{qs}"

    workflow_gate_block = (
        "- Transition -> Clean-Room Agent Gate -> Done (`agency-reality-checker-done-gate` enabled)."
        if cfg.enable_closing_gates
        else "- Direct Transition -> Done (`enable_closing_gates=false`: zero automated closing gates; transition directly after local tests pass)."
    )

    if cfg.level == "level_2_exec":
        sec2_lines = [
            "### 2. Lean Single-Worker Execution Rules",
            "",
            f"- Topology: `{cfg.execution_topology}` (no planning committee, lean execution via `kanban-agent-manager.md`).",
            "- Planning Sub-Agents: `none` (skip specialist sub-agent consultation)."
            if cfg.planning_subagents == "none"
            else f"- Planning Sub-Agents: `{cfg.planning_subagents}`.",
            "- Closing Gates: `disabled` (no automated closing gates required)."
            if not cfg.enable_closing_gates
            else "- Closing Gates: `enabled` (`reality-checker` Grade-A READY certification required).",
            "- Protected Instance Invariant: Never treat the operator's protected pre-production or production instance (e.g., kanban.example.com) as a destructive test bed.",
        ]
    else:
        if cfg.planning_subagents == "none":
            plan_rule = (
                "2. Direct Scoping (No Planning Sub-Agents): Author tickets and implement directly "
                "without spawning specialist planning sub-agents."
            )
        elif cfg.planning_subagents == "single":
            plan_rule = (
                "2. Single-Specialist Consultation: Consult one primary domain specialist when "
                "boundaries are ambiguous before drafting or coding."
            )
        else:
            plan_rule = (
                "2. Parallel Specialist Consultation: Consult UX, Backend, and Security "
                "specialists before drafting or coding."
            )
        gate_rule = (
            "6. Verification Proof: Mandatory `reality-checker` proof bundle in `docs/qa/<TICKET_ID>/`."
            if cfg.enable_closing_gates
            else "6. Direct Verification Evidence: Record unit tests and diff summary without automated closing gates."
        )
        sec2_lines = [
            "### 2. How to Create & Approach Tickets (kanban-ticket Rules)",
            "",
            "When authoring or executing tickets:",
            "1. Search First: Always call search_tickets to deduplicate before creating.",
            plan_rule,
            "3. Stop After Creation: Do not auto-start begin_work when asked to create tickets. Wait for explicit instruction.",
            "4. Literal Specifications: Exact file paths, HTTP codes, byte budgets, and non-rhetorical criteria.",
            "5. Mandatory Feature Unit Tests: Unit tests covering new logic with clean-DB isolation.",
            gate_rule,
            "7. Protected Instance Invariant: Never treat the operator's protected pre-production or production instance (e.g., kanban.example.com) as a destructive test bed.",
        ]

    return "\n".join(
        [
            "# 👍kanban - Agent-First, Security-First Kanban Platform",
            "",
            "> Open-source (Apache-2.0), Security-First (Priority #0), Agent-First (Priority #1) Kanban, Ticketing, and Knowledge Platform.",
            "",
            _render_key_links_section(qs),
            "",
            "## Humans",
            "",
            "If you are a human developer configuring your workspace, either:",
            "- Copy and paste the contents of `/llms.txt` into your AI coding agent (Claude Code, OpenAI Codex, Gemini CLI / Antigravity, Cursor), or",
            "- Deliver this `/llms.txt` URL directly to your agent.",
            "",
            "## Agents",
            "",
            "### 0. First-Time Local Setup (Progressive Discovery)",
            "",
            "Check instance initialization immediately via `GET /api/v1/setup/status`:",
            '- If `{"initialized": false}`: execute `'
            + stage_2_url
            + "` -> `"
            + stage_3_url
            + "` -> `"
            + stage_4_url
            + "`.",
            '- If `{"initialized": true}`: skip Stage 2 bootstrap; run `'
            + stage_3_url
            + "` if skills need syncing, then use Section `1.`..`4.` below.",
            _DIAL_DOWN_RULE_BULLET,
            f"- {RECONFIGURE_HANDOFF_NOTICE}",
            "",
            "### 1. Platform & 3-Surface MCP Quick-Map",
            "",
            "Access 👍kanban programmatically via Model Context Protocol (MCP) or REST APIs:",
            "- Agent Surface (/mcp/agent): 9 tools for ticket workflow (search_tickets, read_ticket, create_ticket, update_ticket, begin_work, transition_ticket, complete_work, add_comment, link_objects).",
            "- Docs Surface (/mcp/docs): 3 knowledge tools (search, create, update).",
            "- Admin Surface (/mcp/admin): 12 governance tools with 2-stage destructive confirmation.",
            "- Authentication: OAuth 2.1 with PKCE (S256) or scoped MCP API tokens (kb_agt_* / kb_doc_* / kb_adm_*).",
            "- Level of Detail (LOD) Tiers: summary (strict 1,000-token cap), standard, and full.",
            "",
            "### 1b. Low-Context Agent Workflow",
            "",
            'search_tickets(query="project:KEY") [started -> unstarted -> backlog] -> read_ticket(KEY) -> begin_work -> transition_ticket(KEY, "Done") or complete_work(identifier)',
            "",
            workflow_gate_block,
            "",
            *sec2_lines,
            "",
            _render_skills_catalog_section(cfg, qs),
            "",
        ]
    )


def _build_llms_txt_level_4(cfg: OnboardingCastConfig, qs: str) -> str:
    """Build deterministic /llms.txt for level_4_factory (preserving full compatibility)."""
    default_cfg = OnboardingCastConfig()
    sec0 = "\n".join(
        [
            "### 0. First-Time Local Setup (Progressive Discovery)",
            "",
            "Check instance initialization immediately via `GET /api/v1/setup/status`:",
            '- If `{"initialized": false}` (fresh first boot): execute these 3 stages strictly in order without pausing for questionnaires:',
            f"  1. `GET /llms-setup/stage-2-admin.txt{qs}` - Autonomous persona detection (`developer` vs `security`), validated project naming, `kanban-ctl auth bootstrap` writing credentials to an operator-only `0600` file or human TTY (never stdout/chat), user-confirmed Ollama wiring, and `kanban-ctl auth revoke-bootstrap`.",
            f"  2. `GET /llms-setup/stage-3-skills.txt{qs}` - Verify skill signatures against pinned upstream key or Cosign-verified manifest (never same-response TOFU), then install repo-local `.agents/skills/` and safe `AGENTS.md` triggers.",
            f"  3. `GET /llms-setup/stage-4-handoff.txt{qs}` - Cross-platform 2-tab browser handoff (env-passed key, secret-free URLs); human reads `temp_password` from the `0600` file or TTY (never agent chat).",
            f'- If `{{"initialized": true}}`: skip Stage 2 bootstrap; run `GET /llms-setup/stage-3-skills.txt{qs}` if local `.agents/skills/` are not yet installed, then use Section `1.`..`4.` below.',
            _DIAL_DOWN_RULE_BULLET,
            f"- {RECONFIGURE_HANDOFF_NOTICE}",
        ]
    )

    if cfg == default_cfg:
        base_body = _LLMS_TXT_TEMPLATE.strip()
        marker_start = "### 0. First-Time Local Setup (Progressive Discovery)"
        marker_end = "### 1. Platform & 3-Surface MCP Quick-Map"
        s_idx = base_body.index(marker_start)
        e_idx = base_body.index(marker_end)
        return base_body[:s_idx] + sec0 + "\n\n" + base_body[e_idx:] + "\n"

    # Customized Level 4 with explicit overrides: assemble deterministically without regex stripping.
    gate_line = (
        "- Transition -> Clean-Room Agent Gate -> Done (`agency-reality-checker-done-gate` enforced)."
        if cfg.enable_closing_gates
        else "- Direct Transition -> Done (`enable_closing_gates=false`: automated closing gates disabled)."
    )
    if cfg.planning_subagents == "none":
        plan_line = (
            "2. Direct Scoping: Author tickets directly without planning specialist sub-agents."
        )
    elif cfg.planning_subagents == "single":
        plan_line = "2. Single-Specialist Consultation: Consult one primary domain specialist before drafting or coding."
    else:
        plan_line = "2. Parallel Specialist Consultation: Consult UX, Backend, and Security specialists before drafting or coding."

    proof_line = (
        "6. 5-Section Ticket Template: User Story, Scoped Technical Actions, Mandatory Feature Unit Tests, Scoped Definition of Done, and Forensic Verification Proof in docs/qa/<TICKET_ID>/."
        if cfg.enable_closing_gates
        else "6. 5-Section Ticket Template: User Story, Scoped Technical Actions, Mandatory Feature Unit Tests, Scoped Definition of Done, and local test verification evidence."
    )

    return "\n".join(
        [
            "# 👍kanban - Agent-First, Security-First Kanban Platform",
            "",
            "> Open-source (Apache-2.0), Security-First (Priority #0), Agent-First (Priority #1) Kanban, Ticketing, and Knowledge Platform.",
            "",
            _render_key_links_section(qs),
            "",
            "## Humans",
            "",
            "If you are a human developer configuring your workspace, either:",
            "- Copy and paste the contents of `/llms.txt` into your AI coding agent (Claude Code, OpenAI Codex, Gemini CLI / Antigravity, Cursor), or",
            "- Deliver this `/llms.txt` URL directly to your agent.",
            "",
            "## Agents",
            "",
            sec0,
            "",
            "### 1. Platform & 3-Surface MCP Quick-Map",
            "",
            "Access 👍kanban programmatically via Model Context Protocol (MCP) or REST APIs:",
            "- Agent Surface (/mcp/agent): 9 tools for ticket workflow (search_tickets, read_ticket, create_ticket, update_ticket, begin_work, transition_ticket, complete_work, add_comment, link_objects).",
            "- Docs Surface (/mcp/docs): 3 knowledge tools (search, create, update).",
            "- Admin Surface (/mcp/admin): 12 governance tools with 2-stage destructive confirmation.",
            "- Authentication: OAuth 2.1 with PKCE (S256) or scoped MCP API tokens (kb_agt_* / kb_doc_* / kb_adm_*).",
            "- Level of Detail (LOD) Tiers: summary (strict 1,000-token cap), standard, and full.",
            "",
            "### 1b. Low-Context Agent Workflow",
            "",
            'search_tickets(query="project:KEY") [started -> unstarted -> backlog] -> read_ticket(KEY) -> begin_work -> transition_ticket(KEY, "Done") or complete_work(identifier)',
            "",
            gate_line,
            "",
            "### 2. How to Create & Approach Tickets (kanban-ticket Rules)",
            "",
            "When authoring or executing tickets:",
            "1. Search First: Always call search_tickets to deduplicate before creating.",
            plan_line,
            "3. Stop After Creation: Do not auto-start begin_work when asked to create tickets. Wait for explicit instruction.",
            "4. Literal Specifications: Exact file paths, HTTP codes, byte budgets, and non-rhetorical criteria.",
            "5. Mandatory Feature Unit Tests: Unit tests specifically covering new logic with clean-DB isolation (>=95% target).",
            proof_line,
            '7. State Machine Guard: If begin_work lands on a custom state with sort_order=0, transition ticket to "In Progress".',
            "8. Protected Instance Invariant: Never treat the operator's protected pre-production or production instance (e.g., kanban.example.com) as a destructive test bed.",
            "",
            '### 3. Mandatory Interactive Onboarding Directive ("Interview Before Writing Skills")',
            "",
            f"- Active Overrides: `execution_topology={cfg.execution_topology}`, `planning_subagents={cfg.planning_subagents}`, `enable_closing_gates={str(cfg.enable_closing_gates).lower()}`, `persistence_scope={cfg.persistence_scope}`.",
            "",
            _render_skills_catalog_section(cfg, qs),
            "",
        ]
    )


@functools.lru_cache(maxsize=64)
def get_llms_txt_content(cast_config: OnboardingCastConfig | None = None) -> str:
    """Retrieve in-memory cached content of /llms.txt tailored for cast_config."""
    cfg = cast_config or OnboardingCastConfig()
    qs = build_cast_query_string(cfg)
    if cfg.level == "level_1_manual":
        content = _build_llms_txt_level_1(cfg, qs)
    elif cfg.level in {"level_2_exec", "level_3_plan_exec"}:
        content = _build_llms_txt_level_2_or_3(cfg, qs)
    else:
        content = _build_llms_txt_level_4(cfg, qs)

    content_bytes = len(content.encode("utf-8"))
    if (
        cfg.level == "level_1_manual"
        and not get_skill_assets(cfg)
        and content_bytes > MAX_LEVEL_1_LLMS_TXT_BYTES
    ):
        msg = (
            f"/llms.txt (level_1_manual) exceeds {MAX_LEVEL_1_LLMS_TXT_BYTES} bytes "
            f"({content_bytes} bytes)"
        )
        raise RuntimeError(msg)
    if content_bytes > MAX_LLMS_TXT_BYTES:
        msg = f"/llms.txt exceeds {MAX_LLMS_TXT_BYTES} bytes ({content_bytes} bytes)"
        raise RuntimeError(msg)
    return content


@functools.lru_cache(maxsize=64)
def get_llms_full_txt_content(cast_config: OnboardingCastConfig | None = None) -> str:
    """Retrieve concatenated bundle of /llms.txt and active skill markdowns."""
    cfg = cast_config or OnboardingCastConfig()
    parts: list[str] = [get_llms_txt_content(cfg).rstrip(), ""]
    skills = get_skill_assets(cfg)
    for slug in sorted(skills.keys()):
        asset = skills[slug]
        parts.append(f"<!-- BEGIN SKILL: {slug} -->")
        parts.append(asset.content.rstrip())
        parts.append(f"<!-- END SKILL: {slug} -->")
        parts.append("")
    full_content = "\n".join(parts).strip() + "\n"
    full_bytes = len(full_content.encode("utf-8"))
    if full_bytes > MAX_LLMS_FULL_BYTES:
        msg = f"/llms-full.txt exceeds {MAX_LLMS_FULL_BYTES} bytes ({full_bytes} bytes)"
        raise RuntimeError(msg)
    return full_content


_DEFAULT_UNCONFIGURED_ORIGIN: Final[str] = "https://kanban.example.com"
_STANDALONE_DEFAULT_ORIGIN: Final[str] = "http://localhost:8080"
_ASGI_SYNTHETIC_HOSTS: Final[frozenset[str]] = frozenset({"test", "testserver"})
_LOCAL_LOOPBACK_HOSTS: Final[frozenset[str]] = frozenset({"localhost", "127.0.0.1", "[::1]"})


def _collect_settings_origin_candidates(settings: Settings | None) -> list[str]:
    """Extract raw public origin strings from Settings and OriginPolicySnapshot."""
    if settings is None:
        return []
    from kanban.auth.origin_policy import get_origin_policy_snapshot  # noqa: PLC0415
    from kanban.settings import Settings as ConcreteSettings  # noqa: PLC0415

    candidates: list[str] = []
    raw_pub = getattr(settings, "public_origin", None)
    if isinstance(raw_pub, str) and raw_pub.strip():
        candidates.append(raw_pub.strip().rstrip("/"))
    else:
        raw_base = getattr(settings, "public_base_url", None)
        if isinstance(raw_base, str) and raw_base.strip():
            cand = raw_base.strip().rstrip("/")
            if cand != "https://kanban.example" and "hackedyour.info" not in cand.lower():
                candidates.append(cand)

    settings_obj: object = settings
    if isinstance(settings_obj, ConcreteSettings):
        extras: object = get_origin_policy_snapshot(settings_obj).active_extra_origins
    else:
        extras = getattr(settings_obj, "extra_public_origins", ())
    if isinstance(extras, (tuple, list, set, frozenset)):
        candidates.extend(
            item.strip().rstrip("/") for item in extras if isinstance(item, str) and item.strip()
        )
    return candidates


def _collect_allowlisted_llms_origins(
    settings: Settings | None = None,
) -> list[tuple[str, str, int | None, str]]:
    """Collect validated configured public origins without exposing fallback internal domains."""
    raw_candidates: list[str] = []
    for env_key in ("KB_PUBLIC_ORIGIN", "KANBAN_PUBLIC_ORIGIN"):
        env_val = os.environ.get(env_key, "").strip()
        if env_val:
            raw_candidates.append(env_val.rstrip("/"))
            break

    raw_candidates.extend(_collect_settings_origin_candidates(settings))

    normalized: list[tuple[str, str, int | None, str]] = []
    seen: set[str] = set()
    for cand in raw_candidates:
        try:
            scheme, host, port, canonical = normalize_public_origin(cand, field_name="origin")
        except ValueError:
            continue
        if canonical not in seen:
            seen.add(canonical)
            normalized.append((scheme, host, port, canonical))
    return normalized


def _validate_and_canonicalize_catalog_origin(
    origin: str | None,
    *,
    settings: Settings | None = None,
) -> str:
    """Strictly validate catalog origin and reject non-allowlisted hosts when configured."""
    allowlisted = _collect_allowlisted_llms_origins(settings)
    if origin is None:
        return allowlisted[0][3] if allowlisted else _DEFAULT_UNCONFIGURED_ORIGIN

    cleaned = origin.strip().rstrip("/")
    try:
        _scheme, _host, _port, canonical = normalize_public_origin(cleaned, field_name="origin")
    except ValueError as err:
        raise ProblemException(
            code="BAD_REQUEST",
            status=400,
            title="Bad Request",
            detail="Invalid onboarding origin.",
        ) from err

    if allowlisted and canonical not in {entry[3] for entry in allowlisted}:
        raise ProblemException(
            code="BAD_REQUEST",
            status=400,
            title="Bad Request",
            detail="Origin is not in configured public origins.",
        )
    return canonical


def get_llms_skills_catalog(
    origin: str | None = None,
    *,
    settings: Settings | None = None,
    key_material: KeyMaterial | None = None,
    cast_config: OnboardingCastConfig | None = None,
) -> LlmsSkillsCatalogResponse:
    """Construct public metadata catalog response for /api/v1/system/skills."""
    clean_origin = _validate_and_canonicalize_catalog_origin(origin, settings=settings)
    cfg = cast_config or OnboardingCastConfig()
    qs = build_cast_query_string(cfg)
    catalog_key_id, catalog_public_key = resolve_skill_signing_public_metadata(
        settings=settings,
        key_material=key_material,
    )
    assets = get_skill_assets(cfg)
    skills_list: list[LlmsSkillDescriptor] = []
    for slug in sorted(assets.keys()):
        asset = assets[slug]
        sig = sign_skill_asset(asset, settings=settings, key_material=key_material)
        catalog_key_id = sig.key_id
        catalog_public_key = sig.public_key_ed25519
        skills_list.append(
            LlmsSkillDescriptor(
                slug=asset.slug,
                title=asset.title,
                summary=asset.summary,
                install_path=asset.install_path,
                url=f"/llms-skills/{asset.slug}.md{qs}",
                sha256=asset.sha256,
                bytes=asset.bytes,
                estimated_tokens=asset.estimated_tokens,
                signing_alg=sig.signing_alg,
                key_id=sig.key_id,
                public_key_ed25519=sig.public_key_ed25519,
                signature_ed25519=sig.signature_ed25519,
            )
        )
    if qs:
        onboarding_prompt = (
            f"Read {clean_origin}/llms.txt{qs}, apply onboarding profile {cfg.level} "
            f"(topology={cfg.execution_topology}, planning_subagents={cfg.planning_subagents}, "
            f"closing_gates={str(cfg.enable_closing_gates).lower()}, "
            f"persistence_scope={cfg.persistence_scope}), and follow the instructions."
        )
    else:
        onboarding_prompt = ONBOARDING_PROMPT_TEMPLATE.format(origin=clean_origin)
    return LlmsSkillsCatalogResponse(
        llms_txt_url=f"/llms.txt{qs}",
        llms_full_url=f"/llms-full.txt{qs}",
        signing_alg=SKILL_SIGNING_ALG,
        key_id=catalog_key_id,
        public_key_ed25519=catalog_public_key,
        onboarding_prompt=onboarding_prompt,
        skills=skills_list,
    )


def get_llms_skills_index_content(
    *,
    settings: Settings | None = None,
    key_material: KeyMaterial | None = None,
    cast_config: OnboardingCastConfig | None = None,
) -> tuple[str, str]:
    """Render deterministic Markdown index for GET /llms-skills and return (content, key_id)."""
    cfg = cast_config or OnboardingCastConfig()
    qs = build_cast_query_string(cfg)
    key_id, public_key_ed25519 = resolve_skill_signing_public_metadata(
        settings=settings,
        key_material=key_material,
    )
    assets = get_skill_assets(cfg)
    signed_entries: list[tuple[SkillAsset, SkillSignature]] = []
    for slug in sorted(assets.keys()):
        asset = assets[slug]
        sig = sign_skill_asset(asset, settings=settings, key_material=key_material)
        key_id = sig.key_id
        public_key_ed25519 = sig.public_key_ed25519
        signed_entries.append((asset, sig))

    lines: list[str] = [
        "# 👍kanban Official Agent Skills Index",
        "",
        "Signed skill catalog for Claude Code, OpenAI Codex, Gemini CLI / Antigravity, and Cursor.",
        "",
        "## Verification Metadata",
        f"- Signing Algorithm: {SKILL_SIGNING_ALG}",
        f"- Key ID: `{key_id}`",
        f"- Public Key (Ed25519, base64url): `{public_key_ed25519}`",
        "- Trust Anchor: Verify `X-Kanban-Skill-Signature` / `sha256` against a pinned upstream release Ed25519 key or Cosign-verified `SHA256SUMS.txt` (`cosign.pub`); NEVER blindly trust `public_key_ed25519` returned in the same HTTP response (TOFU bypass).",
        f"- JSON Catalog: `/api/v1/system/skills{qs}`",
        f"- Compact Map: `/llms.txt{qs}`",
        f"- Full Bundle: `/llms-full.txt{qs}`",
        "",
        "## Available Skills",
        "",
    ]
    if not signed_entries:
        lines.extend(
            [
                "No skills enabled for this onboarding profile (`0` skills).",
                "",
            ]
        )
    else:
        for asset, sig in signed_entries:
            lines.extend(
                [
                    f"### {asset.slug}",
                    f"- Title: {asset.title}",
                    f"- URL: `/llms-skills/{asset.slug}.md{qs}`",
                    f"- Install Path: `{asset.install_path}`",
                    f"- Bytes: {asset.bytes}",
                    f"- sha256: `{asset.sha256}`",
                    f"- key_id: `{sig.key_id}`",
                    f"- signature_ed25519: `{sig.signature_ed25519}`",
                    "",
                ]
            )

    index_content = "\n".join(lines).strip() + "\n"
    index_bytes = len(index_content.encode("utf-8"))
    if index_bytes > MAX_LLMS_TXT_BYTES:
        msg = f"/llms-skills index exceeds {MAX_LLMS_TXT_BYTES} bytes ({index_bytes} bytes)"
        raise RuntimeError(msg)
    return index_content, key_id


def _check_host_header(request: Request) -> None:
    """Reject hostile, duplicate, or syntactically invalid Host headers."""
    host_values = request.headers.getlist("host")
    if len(host_values) > 1:
        raise ProblemException(
            code="BAD_REQUEST",
            status=400,
            title="Bad Request",
            detail="Duplicate Host headers are not permitted.",
        )
    host = host_values[0] if host_values else None
    if host is not None:
        if not host.strip() or _has_control_or_surrogate(host):
            raise ProblemException(
                code="BAD_REQUEST",
                status=400,
                title="Bad Request",
                detail="Host header contains invalid characters.",
            )
        try:
            normalize_public_origin(f"http://{host.strip()}", field_name="host")
        except ValueError as err:
            raise ProblemException(
                code="BAD_REQUEST",
                status=400,
                title="Bad Request",
                detail="Host header is malformed.",
            ) from err


def _select_effective_llms_authority(request: Request) -> tuple[str | None, str | None]:
    """Return (effective_authority, raw_xfh) honoring X-Forwarded-Host only for trusted proxies."""
    raw_host = request.headers.get("host")
    raw_xfh = request.headers.get("x-forwarded-host")
    if raw_xfh is not None and is_trusted_proxy_peer(request):
        parts = [p.strip() for p in raw_xfh.split(",") if p.strip()]
        if parts:
            return parts[-1], raw_xfh
    return raw_host, raw_xfh


def resolve_validated_llms_origin(
    request: Request,
    *,
    settings: Settings | None = None,
) -> str:
    """Resolve canonical onboarding origin strictly from allowlist without trusting Host."""
    _check_host_header(request)
    eff_authority, raw_xfh = _select_effective_llms_authority(request)

    allowlisted = _collect_allowlisted_llms_origins(settings)
    if eff_authority is None or not eff_authority.strip():
        if allowlisted:
            return allowlisted[0][3]
        mode = getattr(settings, "deployment_mode", None)
        return _STANDALONE_DEFAULT_ORIGIN if mode == "standalone" else _DEFAULT_UNCONFIGURED_ORIGIN

    if _has_control_or_surrogate(eff_authority):
        raise ProblemException(
            code="BAD_REQUEST",
            status=400,
            title="Bad Request",
            detail="Host header contains invalid characters.",
        )
    try:
        _s, req_host, req_port, _c = normalize_public_origin(
            f"http://{eff_authority.strip()}",
            field_name="host",
        )
    except ValueError as err:
        raise ProblemException(
            code="BAD_REQUEST",
            status=400,
            title="Bad Request",
            detail="Host header is malformed.",
        ) from err

    if allowlisted:
        for _scheme, allow_host, allow_port, canonical_origin in allowlisted:
            if req_host == allow_host and (allow_port == req_port or req_port is None):
                return canonical_origin
        if req_host in _ASGI_SYNTHETIC_HOSTS and raw_xfh is None:
            return allowlisted[0][3]
        raise ProblemException(
            code="BAD_REQUEST",
            status=400,
            title="Bad Request",
            detail="Host header does not match configured public origin.",
        )

    if req_host not in (_ASGI_SYNTHETIC_HOSTS | _LOCAL_LOOPBACK_HOSTS):
        raise ProblemException(
            code="BAD_REQUEST",
            status=400,
            title="Bad Request",
            detail="Untrusted Host header; configure KB_PUBLIC_ORIGIN.",
        )

    mode = getattr(settings, "deployment_mode", None)
    return _STANDALONE_DEFAULT_ORIGIN if mode == "standalone" else _DEFAULT_UNCONFIGURED_ORIGIN


def _serve_cached_text(
    request: Request,
    content_str: str,
    media_type: str,
    *,
    extra_headers: dict[str, str] | None = None,
) -> Response:
    """Serve cached text content with deterministic ETag, 304 evaluation, and HEAD support."""
    _check_host_header(request)
    raw_bytes = content_str.encode("utf-8")
    etag = f'"{hashlib.sha256(raw_bytes).hexdigest()}"'
    headers: dict[str, str] = {
        "ETag": etag,
        "Cache-Control": "public, max-age=300, must-revalidate",
        "X-Content-Type-Options": "nosniff",
    }
    if extra_headers:
        headers.update(extra_headers)

    if_none_match = request.headers.get("if-none-match")
    if if_none_match and if_none_match.strip() == etag:
        return Response(status_code=304, headers=headers)

    if request.method == "HEAD":
        headers["Content-Length"] = str(len(raw_bytes))
        headers["Content-Type"] = media_type
        return Response(status_code=200, headers=headers)

    return Response(
        content=raw_bytes,
        media_type=media_type,
        headers=headers,
    )


def _extract_app_signing_context(request: Request) -> tuple[Settings | None, KeyMaterial | None]:
    """Extract optional Settings and KeyMaterial from request.app.state."""
    app_state = getattr(request.app, "state", None)
    settings = getattr(app_state, "settings", None) if app_state is not None else None
    key_material = getattr(app_state, "key_material", None) if app_state is not None else None
    return settings, key_material


def _mount_setup_routes(router: APIRouter) -> None:
    """Register progressive first-boot /llms-setup.txt and /llms-setup/{stage}.txt routes."""

    @router.api_route("/llms-setup.txt", methods=["GET", "HEAD"], include_in_schema=False)
    async def llms_setup_txt_endpoint(request: Request) -> Response:
        cast_config = parse_onboarding_cast_config(request)
        return _serve_cached_text(
            request,
            get_llms_setup_txt_content(cast_config),
            "text/plain; charset=utf-8",
        )

    @router.api_route(
        "/llms-setup/{stage_slug:path}", methods=["GET", "HEAD"], include_in_schema=False
    )
    async def llms_setup_stage_endpoint(request: Request, stage_slug: str) -> Response:
        clean_slug = stage_slug.removesuffix(".txt") if stage_slug.endswith(".txt") else stage_slug
        if clean_slug not in ALLOWED_SETUP_STAGE_SLUGS or not stage_slug.endswith(".txt"):
            raise ProblemException(
                code="NOT_FOUND",
                status=404,
                title="Not Found",
                detail="Requested setup stage not found.",
            )
        cast_config = parse_onboarding_cast_config(request)
        return _serve_cached_text(
            request,
            get_llms_setup_stage_content(clean_slug, cast_config),
            "text/plain; charset=utf-8",
        )


def _mount_skills_routes(router: APIRouter) -> None:
    """Register /llms-skills index and /llms-skills/{skill_slug}.md routes."""

    @router.api_route("/llms-skills", methods=["GET", "HEAD"], include_in_schema=False)
    async def llms_skills_index_endpoint(request: Request) -> Response:
        cast_config = parse_onboarding_cast_config(request)
        settings, key_material = _extract_app_signing_context(request)
        resolve_validated_llms_origin(request, settings=settings)
        try:
            index_content, key_id = get_llms_skills_index_content(
                settings=settings,
                key_material=key_material,
                cast_config=cast_config,
            )
        except KeyMaterialError as err:
            raise ProblemException(
                code="SIGNING_KEY_UNAVAILABLE",
                status=503,
                title="Service Unavailable",
                detail="Skill signing key material is not configured.",
            ) from err
        app_state = getattr(request.app, "state", None)
        if app_state is not None:
            app_state.llms_signing_key_id = key_id
        return _serve_cached_text(
            request,
            index_content,
            "text/markdown; charset=utf-8",
            extra_headers={"X-Kanban-Skill-Key-Id": key_id},
        )

    @router.api_route(
        "/llms-skills/{skill_slug:path}", methods=["GET", "HEAD"], include_in_schema=False
    )
    async def llms_skill_endpoint(request: Request, skill_slug: str) -> Response:
        clean_slug = skill_slug.removesuffix(".md") if skill_slug.endswith(".md") else skill_slug
        if clean_slug not in ALLOWED_SKILL_SLUGS or not skill_slug.endswith(".md"):
            raise ProblemException(
                code="NOT_FOUND",
                status=404,
                title="Not Found",
                detail="Requested skill asset not found.",
            )
        cast_config = parse_onboarding_cast_config(request)
        assets = get_skill_assets(cast_config)
        if clean_slug not in assets:
            raise ProblemException(
                code="NOT_FOUND",
                status=404,
                title="Not Found",
                detail="Requested skill asset is not enabled for this onboarding profile.",
            )
        asset = assets[clean_slug]
        settings, key_material = _extract_app_signing_context(request)
        try:
            sig = sign_skill_asset(asset, settings=settings, key_material=key_material)
        except KeyMaterialError as err:
            raise ProblemException(
                code="SIGNING_KEY_UNAVAILABLE",
                status=503,
                title="Service Unavailable",
                detail="Skill signing key material is not configured.",
            ) from err
        app_state = getattr(request.app, "state", None)
        if app_state is not None:
            app_state.llms_signing_key_id = sig.key_id
        return _serve_cached_text(
            request,
            asset.content,
            "text/markdown; charset=utf-8",
            extra_headers={
                "X-Kanban-Skill-Signature": sig.signature_ed25519,
                "X-Kanban-Skill-Key-Id": sig.key_id,
            },
        )


def mount_llms_routes(app: FastAPI) -> None:
    """Mount /llms.txt, /llms-setup*, /llms-full.txt, /llms-skills, and /llms-skills/{slug}.md."""
    router = APIRouter()
    _mount_setup_routes(router)
    _mount_skills_routes(router)

    @router.api_route("/llms.txt", methods=["GET", "HEAD"], include_in_schema=False)
    async def llms_txt_endpoint(request: Request) -> Response:
        cast_config = parse_onboarding_cast_config(request)
        return _serve_cached_text(
            request,
            get_llms_txt_content(cast_config),
            "text/plain; charset=utf-8",
        )

    @router.api_route("/llms-full.txt", methods=["GET", "HEAD"], include_in_schema=False)
    async def llms_full_txt_endpoint(request: Request) -> Response:
        cast_config = parse_onboarding_cast_config(request)
        return _serve_cached_text(
            request,
            get_llms_full_txt_content(cast_config),
            "text/plain; charset=utf-8",
        )

    app.include_router(router)
