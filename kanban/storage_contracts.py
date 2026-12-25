# Copyright 2026 Kanban Platform Contributors
# Apache-2.0 License. See LICENSE for details.
"""Authoritative registry of cascading storage, persisted URI, and key-derivation contracts.

Every persistent directory, database-stored URI format, and HKDF/AEAD domain-separation
string in the platform is registered here under a stable contract ID (STOR-*, URI-*, CRYP-*).
Modifying any contract path, URI pattern, HKDF purpose, or AES-GCM AAD format without an
explicit migration and backward-compatibility shim causes silent data loss or authentication
lockout.
"""

from __future__ import annotations

import os
from dataclasses import dataclass
from pathlib import Path
from typing import TYPE_CHECKING, Final, Literal

if TYPE_CHECKING:
    from kanban.settings import Settings

__all__ = [
    "ALL_CONTRACT_IDS",
    "ATTACHMENT_DIR_ENV_VARS",
    "AUTH_PEPPER_HKDF_PURPOSES",
    "BACKUPS_DIR_ENV_VARS",
    "CANONICAL_ATTACHMENTS_DIR",
    "CANONICAL_BACKUPS_DIR",
    "CANONICAL_DATA_DIR",
    "CANONICAL_GIT_MIRRORS_DIR",
    "CANONICAL_IMPORTS_DIR",
    "CANONICAL_KEYRING_PATH",
    "CANONICAL_RUNNER_STATE_DIR",
    "CANONICAL_RUN_DIR",
    "CRYPTO_DERIVATION_CONTRACTS",
    "DATA_DIR_ENV_VARS",
    "GIT_MIRRORS_DIR_ENV_VARS",
    "IMPORTS_DIR_ENV_VARS",
    "KEYRING_FILE_ENV_VARS",
    "LEMMA_RECEIPT_HKDF_INFO",
    "LEMMA_RECEIPT_HKDF_PURPOSE",
    "MASTER_KEK_HKDF_PURPOSES",
    "PERSISTED_URI_CONTRACTS",
    "RUNNER_STATE_DIR_ENV_VARS",
    "RUN_DIR_ENV_VARS",
    "SESSION_HMAC_HKDF_PURPOSES",
    "STANDALONE_KBKP_HKDF_INFO",
    "STORAGE_CONTRACTS",
    "CryptoDerivationContract",
    "PersistedUriContract",
    "StorageContract",
    "resolve_attachments_dir",
    "resolve_backups_dir",
    "resolve_data_dir",
    "resolve_git_mirrors_dir",
    "resolve_imports_dir",
    "resolve_keyring_path",
    "resolve_run_dir",
    "resolve_runner_state_dir",
]

# CASCADING CONTRACT [STOR-01]: Canonical persistent data root (/var/lib/kanban/data).
CANONICAL_DATA_DIR: Final[Path] = Path("/var/lib/kanban/data")
# CASCADING CONTRACT [STOR-02]: Canonical content-addressed attachments & entity icons root.
CANONICAL_ATTACHMENTS_DIR: Final[Path] = CANONICAL_DATA_DIR / "attachments"
# CASCADING CONTRACT [STOR-03]: Canonical shared bare git mirrors root.
CANONICAL_GIT_MIRRORS_DIR: Final[Path] = CANONICAL_DATA_DIR / "git-mirrors"
# CASCADING CONTRACT [STOR-04]: Canonical encrypted backups & schedule root.
CANONICAL_BACKUPS_DIR: Final[Path] = CANONICAL_DATA_DIR / "backups"
# CASCADING CONTRACT [STOR-05]: Canonical external import bundles root.
CANONICAL_IMPORTS_DIR: Final[Path] = CANONICAL_DATA_DIR / "imports"
# CASCADING CONTRACT [STOR-06]: Canonical platform keyring path (mode 0600).
CANONICAL_KEYRING_PATH: Final[Path] = CANONICAL_DATA_DIR / "secrets" / "keyring.json"
# CASCADING CONTRACT [STOR-07]: Canonical runtime tmpfs directory (/run/kanban).
CANONICAL_RUN_DIR: Final[Path] = Path("/run/kanban")
# CASCADING CONTRACT [STOR-08]: Canonical remote mTLS agent-runner enrollment state root.
CANONICAL_RUNNER_STATE_DIR: Final[Path] = Path("/var/lib/kanban-runner")

DATA_DIR_ENV_VARS: Final[tuple[str, ...]] = ("KB_DATA_DIR", "KANBAN_DATA_DIR")
ATTACHMENT_DIR_ENV_VARS: Final[tuple[str, ...]] = (
    "KANBAN_ATTACHMENT_DIR",
    "KANBAN_ATTACHMENTS_DIR",
    "KB_ATTACHMENT_DIR",
    "KB_ATTACHMENTS_DIR",
)
GIT_MIRRORS_DIR_ENV_VARS: Final[tuple[str, ...]] = (
    "KANBAN_REPO_MIRROR_DIR",
    "KANBAN_GIT_MIRRORS_DIR",
    "KB_GIT_MIRRORS_DIR",
    "KB_REPO_MIRROR_DIR",
)
BACKUPS_DIR_ENV_VARS: Final[tuple[str, ...]] = ("KB_BACKUP_DIR", "KANBAN_BACKUP_DIR")
IMPORTS_DIR_ENV_VARS: Final[tuple[str, ...]] = ("KANBAN_IMPORTS_DIR", "KB_IMPORTS_DIR")
KEYRING_FILE_ENV_VARS: Final[tuple[str, ...]] = ("KANBAN_KEYRING_FILE", "KB_KEYRING_PATH")
RUN_DIR_ENV_VARS: Final[tuple[str, ...]] = ("KB_RUN_DIR", "KANBAN_RUN_DIR")
RUNNER_STATE_DIR_ENV_VARS: Final[tuple[str, ...]] = (
    "KB_RUNNER_STATE_DIR",
    "KANBAN_RUNNER_STATE_DIR",
)


@dataclass(frozen=True, slots=True)
class StorageContract:
    """Specification for a filesystem directory or secret file path contract."""

    contract_id: str
    name: str
    canonical_path: Path
    subdir_of_data_dir: str | None
    env_vars: tuple[str, ...]
    persistence_kind: Literal["persistent", "ephemeral_runtime"]
    compose_volume: str | None
    backup_included: bool
    owner_uid_gid: str
    mode_octal: str
    cascade_impact: str


@dataclass(frozen=True, slots=True)
class PersistedUriContract:
    """Specification for a URI, storage key, or RP identifier persisted in DB/Markdown."""

    contract_id: str
    name: str
    canonical_pattern: str
    accepted_legacy_patterns: tuple[str, ...]
    persisted_locations: tuple[str, ...]
    cascade_impact: str


@dataclass(frozen=True, slots=True)
class CryptoDerivationContract:
    """Specification freezing HKDF purpose strings and AES-GCM AAD layouts."""

    contract_id: str
    root_key_name: Literal["MASTER_KEK", "KB_AUTH_PEPPER", "SESSION_HMAC_KEY", "AES_GCM_AAD"]
    kdf_info_prefix: bytes | None
    hkdf_purposes: tuple[str, ...]
    aad_formats: tuple[str, ...]
    cascade_impact: str


STORAGE_CONTRACTS: Final[dict[str, StorageContract]] = {
    "STOR-01": StorageContract(
        contract_id="STOR-01",
        name="Platform Data Root",
        canonical_path=CANONICAL_DATA_DIR,
        subdir_of_data_dir=None,
        env_vars=DATA_DIR_ENV_VARS,
        persistence_kind="persistent",
        compose_volume="kanban_data",
        backup_included=True,
        owner_uid_gid="65532:65532",
        mode_octal="0775",
        cascade_impact=(
            "Parent volume for standalone PostgreSQL pgdata, attachments, git-mirrors, "
            "backups, imports, and secrets/keyring.json. Ephemeral mount wipes entire instance."
        ),
    ),
    "STOR-02": StorageContract(
        contract_id="STOR-02",
        name="Attachments, Entity Icons & Avatars Blob Store",
        canonical_path=CANONICAL_ATTACHMENTS_DIR,
        subdir_of_data_dir="attachments",
        env_vars=ATTACHMENT_DIR_ENV_VARS,
        persistence_kind="persistent",
        compose_volume="attachments_data",
        backup_included=True,
        owner_uid_gid="65532:65532",
        mode_octal="0750",
        cascade_impact=(
            "Stores content-addressed sha256/aa/bb/<64hex> blobs for issue attachments, "
            "workspace/project custom icons, and user avatars. Path drift causes HTTP 404 "
            "reads and 0-byte portable bundle exports."
        ),
    ),
    "STOR-03": StorageContract(
        contract_id="STOR-03",
        name="Shared Bare Git Repository Mirrors",
        canonical_path=CANONICAL_GIT_MIRRORS_DIR,
        subdir_of_data_dir="git-mirrors",
        env_vars=GIT_MIRRORS_DIR_ENV_VARS,
        persistence_kind="persistent",
        compose_volume="git_mirrors_data",
        backup_included=False,
        owner_uid_gid="65532:65532",
        mode_octal="0750",
        cascade_impact=(
            "Shared bare git mirror cache (<workspace_id>/<binding_id>.git) mounted by both "
            "kanban-api and agent-runtime. Path drift breaks gate runner repository inspection."
        ),
    ),
    "STOR-04": StorageContract(
        contract_id="STOR-04",
        name="Encrypted Backups & Schedule Directory",
        canonical_path=CANONICAL_BACKUPS_DIR,
        subdir_of_data_dir="backups",
        env_vars=BACKUPS_DIR_ENV_VARS,
        persistence_kind="persistent",
        compose_volume="backups_data",
        backup_included=False,
        owner_uid_gid="65532:65532",
        mode_octal="0750",
        cascade_impact=(
            "Holds encrypted .kbbak/.kbkp snapshots and retention state. Ephemeral mount "
            "destroys disaster-recovery snapshots on container restart."
        ),
    ),
    "STOR-05": StorageContract(
        contract_id="STOR-05",
        name="External Import Bundles Staging",
        canonical_path=CANONICAL_IMPORTS_DIR,
        subdir_of_data_dir="imports",
        env_vars=IMPORTS_DIR_ENV_VARS,
        persistence_kind="persistent",
        compose_volume="imports_data",
        backup_included=False,
        owner_uid_gid="65532:65532",
        mode_octal="0750",
        cascade_impact=(
            "Holds staged Plane, Jira, GitHub, and Linear export bundles referenced by "
            "bundle_name in /api/v1/admin/imports/*."
        ),
    ),
    "STOR-06": StorageContract(
        contract_id="STOR-06",
        name="Platform Root Keyring File",
        canonical_path=CANONICAL_KEYRING_PATH,
        subdir_of_data_dir="secrets/keyring.json",
        env_vars=KEYRING_FILE_ENV_VARS,
        persistence_kind="persistent",
        compose_volume="kanban_data",
        backup_included=True,
        owner_uid_gid="0:0",
        mode_octal="0600",
        cascade_impact=(
            "Persists MASTER_KEK, KB_AUTH_PEPPER, and SESSION_HMAC_KEY. Losing or "
            "regenerating MASTER_KEK or KB_AUTH_PEPPER permanently bricks encrypted "
            "provider secrets and Argon2id Local Admin password hashes."
        ),
    ),
    "STOR-07": StorageContract(
        contract_id="STOR-07",
        name="Ephemeral Runtime Socket & Status Directory",
        canonical_path=CANONICAL_RUN_DIR,
        subdir_of_data_dir=None,
        env_vars=RUN_DIR_ENV_VARS,
        persistence_kind="ephemeral_runtime",
        compose_volume=None,
        backup_included=False,
        owner_uid_gid="65532:65532",
        mode_octal="0755",
        cascade_impact=(
            "Intentionally tmpfs-backed runtime directory for standalone_status.json, "
            "first-boot setup_token, and sandbox egress Unix sockets."
        ),
    ),
    "STOR-08": StorageContract(
        contract_id="STOR-08",
        name="Remote Agent Runner Enrollment State",
        canonical_path=CANONICAL_RUNNER_STATE_DIR,
        subdir_of_data_dir=None,
        env_vars=RUNNER_STATE_DIR_ENV_VARS,
        persistence_kind="persistent",
        compose_volume="runner_state_data",
        backup_included=False,
        owner_uid_gid="65532:65532",
        mode_octal="0700",
        cascade_impact=(
            "Holds mTLS client private key, certificate, CA bundle, and runner.toml for "
            "kanban-agent-runner (HOME=/nonexistent). Unmounted volume forces re-enrollment."
        ),
    ),
}

PERSISTED_URI_CONTRACTS: Final[dict[str, PersistedUriContract]] = {
    "URI-01": PersistedUriContract(
        contract_id="URI-01",
        name="Content-Addressed SHA-256 Storage Key",
        canonical_pattern=r"^sha256/[0-9a-f]{2}/[0-9a-f]{2}/[0-9a-f]{64}$",
        accepted_legacy_patterns=(),
        persisted_locations=(
            "attachments.storage_key",
            "workspaces.icon_storage_key",
            "projects.icon_storage_key",
            "user_preferences.avatar_storage_key",
            "portable_bundle.tar.gz:attachments/sha256/<64hex>",
        ),
        cascade_impact=(
            "Enforced by PostgreSQL CHECK constraints and LocalFilesystemBlobStore. "
            "Changing fan-out prefix or regex breaks every persisted blob lookup."
        ),
    ),
    "URI-02": PersistedUriContract(
        contract_id="URI-02",
        name="Markdown Embedded Attachment URI",
        canonical_pattern="attachment://att_<uuid>",
        accepted_legacy_patterns=(
            "attachment://<uuid>",
            "/api/v1/attachments/<uuid>",
        ),
        persisted_locations=(
            "issues.description_markdown",
            "issue_comments.body_markdown",
            "docs.body_markdown",
            "pages.body_markdown",
            "stickies.body_markdown",
        ),
        cascade_impact=(
            "New uploads and clipboard pastes emit canonical attachment://att_<uuid>, while "
            "nh3/ProseMirror sanitizers and mediaUrlResolver MUST preserve all 3 historical "
            "forms so imported Plane tickets and older comments never break."
        ),
    ),
    "URI-03": PersistedUriContract(
        contract_id="URI-03",
        name="Entity Icon & User Avatar API Routes",
        canonical_pattern="/api/v1/{workspaces|projects}/{id}/icon?v={sha256_prefix12}",
        accepted_legacy_patterns=(
            "/api/v1/workspaces/{id}/icon",
            "/api/v1/projects/{id}/icon",
            "/api/v1/users/{id}/avatar",
        ),
        persisted_locations=(
            "WorkspaceResponse.icon_url",
            "ProjectResponse.icon_url",
            "UserProfileResponse.avatar_url",
        ),
        cascade_impact=(
            "Changing route templates or stripping ?v= cache-buster breaks sidebar/topbar "
            "icons, browser caching invalidation, and sandboxed SVG CSP delivery."
        ),
    ),
    "URI-04": PersistedUriContract(
        contract_id="URI-04",
        name="WebAuthn Relying Party Identifier (rp_id)",
        canonical_pattern="<ascii-fqdn-suffix-of-effective-origin>",
        accepted_legacy_patterns=(),
        persisted_locations=(
            "webauthn_credentials",
            "hardware/platform authenticator passkey slots",
        ),
        cascade_impact=(
            "Changing KB_WEBAUTHN_RP_ID or effective_origin host suffix permanently "
            "invalidates all enrolled FIDO2/WebAuthn passkeys and AAL2 admin step-up."
        ),
    ),
}

# CASCADING CONTRACT [CRYP-01]: Frozen MASTER_KEK HKDF-SHA256 subkey purpose strings.
LEMMA_RECEIPT_HKDF_PURPOSE: Final[str] = "lemma-receipt/v1"
LEMMA_RECEIPT_HKDF_INFO: Final[bytes] = b"kanban/lemma-receipt/v1"
MASTER_KEK_HKDF_PURPOSES: Final[tuple[str, ...]] = (
    "internal-service-v2/{principal}",
    "mcp-internal-v1",
    "oidc/code-verifier",
    "oauth-jwt-signing-v1",
    "runner-ca/{workspace_id}",
    "llms-skills-ed25519-v1",
    LEMMA_RECEIPT_HKDF_PURPOSE,
)
STANDALONE_KBKP_HKDF_INFO: Final[bytes] = b"kanban-standalone-backup-v1"

# CASCADING CONTRACT [CRYP-02]: Frozen KB_AUTH_PEPPER HKDF-SHA256 subkey purpose strings.
AUTH_PEPPER_HKDF_PURPOSES: Final[tuple[str, ...]] = (
    "setup/claim-token",
    "mfa/recovery",
    "custom-field-approval/v1",
)

# CASCADING CONTRACT [CRYP-03]: Frozen SESSION_HMAC_KEY HKDF-SHA256 subkey purpose strings.
SESSION_HMAC_HKDF_PURPOSES: Final[tuple[str, ...]] = (
    "session/cookie",
    "session/csrf",
    "ratelimit/key",
    "media-proxy/url",
    "oauth/consent-csrf",
    "attachment/signed-url",
    "mcp/session-v1",
)

CRYPTO_DERIVATION_CONTRACTS: Final[dict[str, CryptoDerivationContract]] = {
    "CRYP-01": CryptoDerivationContract(
        contract_id="CRYP-01",
        root_key_name="MASTER_KEK",
        kdf_info_prefix=b"kanban/",
        hkdf_purposes=MASTER_KEK_HKDF_PURPOSES,
        aad_formats=("kanban-standalone-backup-v1 (HKDF info with 16B salt for .kbkp)",),
        cascade_impact=(
            "Altering MASTER_KEK or its HKDF info strings invalidates internal service HMACs, "
            "MCP gateway auth, OAuth JWT keys, OIDC PKCE state, runner mTLS CAs, and .kbkp backups."
        ),
    ),
    "CRYP-02": CryptoDerivationContract(
        contract_id="CRYP-02",
        root_key_name="KB_AUTH_PEPPER",
        kdf_info_prefix=b"kanban/",
        hkdf_purposes=AUTH_PEPPER_HKDF_PURPOSES,
        aad_formats=("Argon2id secret pepper on local_admin_credentials.password_hash",),
        cascade_impact=(
            "Altering KB_AUTH_PEPPER or its HKDF purposes invalidates all Local Admin Argon2id "
            "passwords, MFA recovery codes, first-boot setup tokens, and custom-field approvals."
        ),
    ),
    "CRYP-03": CryptoDerivationContract(
        contract_id="CRYP-03",
        root_key_name="SESSION_HMAC_KEY",
        kdf_info_prefix=b"kanban/",
        hkdf_purposes=SESSION_HMAC_HKDF_PURPOSES,
        aad_formats=(),
        cascade_impact=(
            "Rotating SESSION_HMAC_KEY intentionally logs out active sessions and invalidates "
            "ephemeral CSRF/signed URLs without harming persisted DB secrets."
        ),
    ),
    "CRYP-04": CryptoDerivationContract(
        contract_id="CRYP-04",
        root_key_name="AES_GCM_AAD",
        kdf_info_prefix=None,
        hkdf_purposes=(),
        aad_formats=(
            "b'kanban/card-secret/v1|' + card_id.bytes + b'|' + provider_kind.encode('utf-8')",
            "b'kanban/card-dek/v1|' + card_id.bytes + b'|' + kid.encode('utf-8')",
            "b'kanban/bound_dek/v1|' + kid.encode('ascii') + b'|' + aad",
            "b'kanban/totp/v1|' + principal_id.bytes",
            "f'kanban/repo-binding/v1|{binding_id}|{project_id}'.encode('utf-8')",
            "f'kanban/webhook-sub/v1|{sub_id}|{workspace_id}'.encode('utf-8')",
            "f'kanban/public-share/v1|{share_id}|{workspace_id}|{project_id}'.encode('utf-8')",
            "f'{config_id}|{workspace_id}|{provider_kind}'.encode('utf-8')",
            "f'{workspace_id}|{activity_id}|{event_type}'.encode('utf-8')",
            "req_card_id.bytes (OIDC PKCE code_verifier)",
            "b'KBBAK1:' + struct.pack('>Q', chunk_index) + (b'\\x01' if is_final else b'\\x00')",
            "b'KBKP' + bytes([version, kdf_mode]) + salt + nonce",
        ),
        cascade_impact=(
            "Single-byte AAD drift causes AESGCM InvalidTag / CODE_TAG_MISMATCH across "
            "persisted OAuth/OIDC/LDAP cards, TOTP factors, AI keys, repo bindings, "
            "webhooks, activity records, and encrypted backups."
        ),
    ),
}

ALL_CONTRACT_IDS: Final[frozenset[str]] = frozenset(
    set(STORAGE_CONTRACTS) | set(PERSISTED_URI_CONTRACTS) | set(CRYPTO_DERIVATION_CONTRACTS)
)


def _first_env_path(env_names: tuple[str, ...]) -> Path | None:
    """Return the first non-empty environment variable value as a Path, or None."""
    for name in env_names:
        raw = os.environ.get(name)
        if raw and raw.strip():
            return Path(raw.strip())
    return None


def _settings_explicit_path(settings: Settings | None, field_name: str) -> Path | None:
    """Return explicit Path field from Settings when explicitly set on that instance."""
    if settings is None:
        return None
    fields_set: set[str] = getattr(settings, "model_fields_set", set())
    if field_name in fields_set:
        val = getattr(settings, field_name, None)
        if isinstance(val, Path):
            return val
        if isinstance(val, str) and val.strip():
            return Path(val.strip())
    return None


def resolve_data_dir(
    override: Path | str | None = None,
    settings: Settings | None = None,
) -> Path:
    """Resolve canonical STOR-01 platform data root with zero /tmp defaults."""
    if override is not None and str(override).strip():
        return Path(override)
    explicit_settings = _settings_explicit_path(settings, "data_dir")
    if explicit_settings is not None:
        return explicit_settings
    env_path = _first_env_path(DATA_DIR_ENV_VARS)
    if env_path is not None:
        return env_path
    if settings is not None:
        val = getattr(settings, "data_dir", None)
        if isinstance(val, Path):
            return val
    return CANONICAL_DATA_DIR


def resolve_attachments_dir(
    override: Path | str | None = None,
    settings: Settings | None = None,
) -> Path:
    """Resolve canonical STOR-02 attachments & icons root accepting singular/plural aliases."""
    if override is not None and str(override).strip():
        return Path(override)
    explicit_settings = _settings_explicit_path(settings, "attachments_dir")
    if explicit_settings is not None:
        return explicit_settings
    env_path = _first_env_path(ATTACHMENT_DIR_ENV_VARS)
    if env_path is not None:
        return env_path
    return resolve_data_dir(settings=settings) / "attachments"


def resolve_git_mirrors_dir(
    override: Path | str | None = None,
    settings: Settings | None = None,
) -> Path:
    """Resolve canonical STOR-03 shared bare git mirrors root."""
    if override is not None and str(override).strip():
        return Path(override)
    explicit_settings = _settings_explicit_path(settings, "git_mirrors_dir")
    if explicit_settings is not None:
        return explicit_settings
    env_path = _first_env_path(GIT_MIRRORS_DIR_ENV_VARS)
    if env_path is not None:
        return env_path
    return resolve_data_dir(settings=settings) / "git-mirrors"


def resolve_backups_dir(
    override: Path | str | None = None,
    settings: Settings | None = None,
) -> Path:
    """Resolve canonical STOR-04 encrypted backups root."""
    if override is not None and str(override).strip():
        return Path(override)
    explicit_settings = _settings_explicit_path(settings, "backups_dir")
    if explicit_settings is not None:
        return explicit_settings
    env_path = _first_env_path(BACKUPS_DIR_ENV_VARS)
    if env_path is not None:
        return env_path
    return resolve_data_dir(settings=settings) / "backups"


def resolve_imports_dir(
    override: Path | str | None = None,
    settings: Settings | None = None,
) -> Path:
    """Resolve canonical STOR-05 external import bundles root."""
    if override is not None and str(override).strip():
        return Path(override)
    explicit_settings = _settings_explicit_path(settings, "imports_dir")
    if explicit_settings is not None:
        return explicit_settings
    env_path = _first_env_path(IMPORTS_DIR_ENV_VARS)
    if env_path is not None:
        return env_path
    return resolve_data_dir(settings=settings) / "imports"


def resolve_keyring_path(
    override: Path | str | None = None,
    settings: Settings | None = None,
) -> Path:
    """Resolve canonical STOR-06 platform keyring.json path."""
    if override is not None and str(override).strip():
        return Path(override)
    explicit_settings = _settings_explicit_path(settings, "keyring_path")
    if explicit_settings is not None:
        return explicit_settings
    env_path = _first_env_path(KEYRING_FILE_ENV_VARS)
    if env_path is not None:
        return env_path
    return resolve_data_dir(settings=settings) / "secrets" / "keyring.json"


def resolve_run_dir(
    override: Path | str | None = None,
    settings: Settings | None = None,
) -> Path:
    """Resolve canonical STOR-07 runtime tmpfs directory (/run/kanban)."""
    if override is not None and str(override).strip():
        return Path(override)
    explicit_settings = _settings_explicit_path(settings, "run_dir")
    if explicit_settings is not None:
        return explicit_settings
    env_path = _first_env_path(RUN_DIR_ENV_VARS)
    if env_path is not None:
        return env_path
    return CANONICAL_RUN_DIR


def resolve_runner_state_dir(
    override: Path | str | None = None,
    settings: Settings | None = None,
) -> Path:
    """Resolve canonical STOR-08 remote agent-runner mTLS enrollment state root."""
    if override is not None and str(override).strip():
        return Path(override)
    explicit_settings = _settings_explicit_path(settings, "runner_state_dir")
    if explicit_settings is not None:
        return explicit_settings
    env_path = _first_env_path(RUNNER_STATE_DIR_ENV_VARS)
    if env_path is not None:
        return env_path
    return CANONICAL_RUNNER_STATE_DIR
