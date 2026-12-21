# Copyright 2026 Kanban Platform Contributors
# Apache-2.0 License. See LICENSE for details.
"""CLI commands for auth operations, first-boot bootstrap, and break-glass unlock."""

from __future__ import annotations

import argparse
import asyncio
import concurrent.futures
import contextlib
import errno
import json
import os
import re
import secrets
import stat
import sys
import uuid
from datetime import UTC, datetime, timedelta
from pathlib import Path
from typing import TYPE_CHECKING, Any, Final

from sqlalchemy import select, text
from sqlalchemy.ext.asyncio import create_async_engine

from database.dsn import build_asyncpg_socket_dsn, resolve_cli_database_dsn, resolve_socket_dir
from database.models.mcp_api_key import McpApiKey
from database.session import RLSContext, RLSRoleViolationError, RLSSessionFactory, bind_rls_context
from deploy.standalone.keyring import KeyringError, load_or_create_keyring
from kanban.api.deps import PrincipalContext
from kanban.api.problems import ProblemException
from kanban.api.v1.schemas.custom_fields import CustomFieldCreateRequest
from kanban.auth.setup import (
    SETUP_TOKEN_REGEX,
    SetupBootstrapService,
    _resolve_setup_token_path,
    _write_secret_atomic,
)
from kanban.cli.ops import FORBIDDEN_ARGV_MSG
from kanban.custom_fields.service import CustomFieldDefinitionService
from kanban.security.keys import KeyMaterial, KeyMaterialError, load_key_material
from kanban.security.mcp_keys import mint_mcp_api_key, revoke_mcp_api_key
from kanban.storage_contracts import resolve_keyring_path, resolve_run_dir

if TYPE_CHECKING:
    from collections.abc import Coroutine, Sequence

_CONTROL_CHARS_RE = re.compile(r"[\x00-\x1F\x7F]")
_MAX_REASON_LENGTH = 256
_USERNAME_RE = re.compile(r"^[a-z0-9][a-z0-9._-]{2,62}$")
_WORKSPACE_SLUG_RE = re.compile(r"^[a-z0-9][a-z0-9-]{1,62}$")
_PROJECT_KEY_RE = re.compile(r"^[A-Z][A-Z0-9]{1,9}$")
_MIN_TTL_MINUTES: Final[int] = 5
_MAX_TTL_MINUTES: Final[int] = 60
_MAX_SETUP_TOKEN_BYTES: Final[int] = 4096
_BOOTSTRAP_KEY_LABEL: Final[str] = "first-boot-agent-bootstrap"
_BOOTSTRAP_KEY_SCOPES: Final[list[str]] = ["admin:read", "admin:write"]
_BOOTSTRAP_KEY_CAPABILITY_MASK: Final[int] = 127  # All capabilities excluding DELETE (128)
_BOOTSTRAP_CONTEXT_FILENAME: Final[str] = "bootstrap_context.json"


class _RejectSecretArgAction(argparse.Action):
    """Argparse action that rejects forbidden secret flags on argv (CWE-214)."""

    def __call__(
        self,
        parser: argparse.ArgumentParser,
        namespace: argparse.Namespace,
        values: str | Sequence[Any] | None,
        option_string: str | None = None,
    ) -> None:
        del namespace, values, option_string
        sys.stderr.write(FORBIDDEN_ARGV_MSG + "\n")
        parser.exit(2)


def _add_forbidden_secret_flags(parser: argparse.ArgumentParser) -> None:
    """Register suppressed secret flags to emit SECRET_IN_ARGV_FORBIDDEN with exit 2."""
    for flag in (
        "--password",
        "--temp-password",
        "--token",
        "--setup-token",
        "--secret",
        "--api-key",
        "--key",
        "--passphrase",
    ):
        parser.add_argument(
            flag,
            nargs="?",
            action=_RejectSecretArgAction,
            help=argparse.SUPPRESS,
        )


def _run_async(coro: Coroutine[Any, Any, int]) -> int:
    """Execute an async coroutine cleanly whether or not an event loop is already running."""
    try:
        loop = asyncio.get_running_loop()
    except RuntimeError:
        loop = None

    if loop and loop.is_running():
        with concurrent.futures.ThreadPoolExecutor(max_workers=1) as pool:
            return pool.submit(lambda: asyncio.run(coro)).result()

    return asyncio.run(coro)


def _get_admin_dsn() -> str:
    """Resolve administrative database connection DSN from environment."""
    return resolve_cli_database_dsn(
        env_keys=("KANBAN_ADMIN_DATABASE_URL", "KANBAN_DATABASE_URL", "DATABASE_URL"),
        default_user_env=("KB_ADMIN_PGUSER",),
        default_user="kanban_migrator",
        default_db_env=("PGDATABASE",),
        default_db="kanban",
    )


def _resolve_app_dsn_and_key_material() -> tuple[str, KeyMaterial]:
    """Resolve kanban_app DSN and KeyMaterial from env or standalone keyring.json."""
    explicit_dsn = (
        os.environ.get("KANBAN_DATABASE_URL", "").strip()
        or os.environ.get("DATABASE_URL", "").strip()
    )
    if explicit_dsn:
        km = load_key_material()
        return explicit_dsn, km

    keyring_path = resolve_keyring_path()
    if keyring_path.is_symlink() or not keyring_path.is_file():
        msg = f"Standalone keyring file is missing or unsafe: {keyring_path}"
        raise KeyringError(msg)

    kr = load_or_create_keyring(keyring_path)
    km = KeyMaterial(
        master_kek=kr.master_kek,
        auth_pepper=kr.auth_pepper,
        session_hmac_key=kr.session_hmac_key,
    )
    dsn = build_asyncpg_socket_dsn(
        os.environ.get("PGDATABASE", "").strip() or "kanban",
        username="kanban_app",
        socket_dir=resolve_socket_dir(),
        password=kr.kanban_app_password_str,
    )
    return dsn, km


def _read_setup_token_file(token_path: Path) -> str:
    """Read and validate the first-boot setup token file safely without following symlinks."""
    if token_path.is_symlink():
        msg = f"Setup token path must not be a symlink: {token_path}"
        raise ValueError(msg)

    flags = os.O_RDONLY | getattr(os, "O_NOFOLLOW", 0) | getattr(os, "O_CLOEXEC", 0)
    try:
        fd = os.open(str(token_path), flags)
    except OSError as exc:
        if exc.errno == errno.ELOOP:
            msg = f"Setup token path must not be a symlink: {token_path}"
            raise ValueError(msg) from exc
        msg = f"Setup token file is missing or unreadable ({token_path}): {exc}"
        raise FileNotFoundError(msg) from exc

    try:
        st = os.fstat(fd)
        if not stat.S_ISREG(st.st_mode):
            msg = f"Setup token path is not a regular file: {token_path}"
            raise ValueError(msg)
        if st.st_size == 0 or st.st_size > _MAX_SETUP_TOKEN_BYTES:
            msg = f"Setup token file has invalid size ({st.st_size} bytes)"
            raise ValueError(msg)
        raw_bytes = os.read(fd, _MAX_SETUP_TOKEN_BYTES)
    finally:
        os.close(fd)

    token = raw_bytes.decode("utf-8").strip()
    if not SETUP_TOKEN_REGEX.match(token):
        msg = "Setup token file content does not match expected token format"
        raise ValueError(msg)
    return token


def _security_preset_field_requests() -> list[CustomFieldCreateRequest]:
    """Return the 3 editable vulnerability-triage field specs for --preset security."""
    return [
        CustomFieldCreateRequest(
            slug="cve-id",
            name="CVE / Advisory ID",
            field_kind="editable",
            output_format="text",
            output_format_metadata={
                "format": "text",
                "max_length": 64,
                "monospace": True,
                "placeholder": "CVE-YYYY-NNNNN or CWE-NNN",
            },
            show_in_create_modal=True,
            sort_order=10,
        ),
        CustomFieldCreateRequest(
            slug="impact",
            name="Impact",
            field_kind="editable",
            output_format="select",
            output_format_metadata={
                "format": "select",
                "options": [
                    {"value": "Critical", "color_token": "danger"},
                    {"value": "High", "color_token": "warning"},
                    {"value": "Medium", "color_token": "accent"},
                    {"value": "Low", "color_token": "info"},
                    {"value": "Informational", "color_token": "neutral"},
                ],
            },
            show_in_create_modal=True,
            sort_order=20,
        ),
        CustomFieldCreateRequest(
            slug="likelihood",
            name="Likelihood",
            field_kind="editable",
            output_format="select",
            output_format_metadata={
                "format": "select",
                "options": [
                    {"value": "High", "color_token": "danger"},
                    {"value": "Medium", "color_token": "warning"},
                    {"value": "Low", "color_token": "info"},
                ],
            },
            show_in_create_modal=True,
            sort_order=30,
        ),
    ]


def _bootstrap_context_path() -> Path:
    """Return non-secret bootstrap context metadata file path under STOR-07 run dir."""
    return resolve_run_dir() / _BOOTSTRAP_CONTEXT_FILENAME


def _write_bootstrap_context(principal_id: uuid.UUID, workspace_id: uuid.UUID) -> None:
    """Persist non-secret bootstrap principal/workspace IDs for revoke-bootstrap."""
    payload = json.dumps(
        {"principal_id": str(principal_id), "workspace_id": str(workspace_id)},
        sort_keys=True,
    )
    with contextlib.suppress(OSError):
        _write_secret_atomic(_bootstrap_context_path(), payload + "\n")


def _read_bootstrap_context() -> tuple[uuid.UUID, uuid.UUID] | None:
    """Read non-secret bootstrap principal/workspace IDs if recorded."""
    ctx_path = _bootstrap_context_path()
    try:
        if ctx_path.is_symlink() or not ctx_path.is_file():
            return None
        data = json.loads(ctx_path.read_text(encoding="utf-8"))
        if not isinstance(data, dict):
            return None
        p_id = uuid.UUID(str(data["principal_id"]))
        w_id = uuid.UUID(str(data["workspace_id"]))
    except (OSError, ValueError, KeyError, TypeError):
        return None
    return p_id, w_id


def register_auth_subparsers(
    subparsers: argparse._SubParsersAction[argparse.ArgumentParser],
) -> None:
    """Register 'auth' subcommand and bootstrap / break-glass utilities."""
    auth_parser = subparsers.add_parser(
        "auth",
        help="Authentication and access control management",
        description="Administrative, bootstrap, and break-glass auth utilities",
    )
    auth_subparsers = auth_parser.add_subparsers(dest="auth_subcommand", required=True)

    unlock_parser = auth_subparsers.add_parser(
        "emergency-unlock",
        help="Host-shell emergency break-glass to re-enable local administrator card (S4.3)",
        description=(
            "Atomically enables LOCAL_ADMIN and records an indelible activity ledger audit entry."
        ),
    )
    unlock_parser.add_argument(
        "--enable-local-admin",
        action="store_true",
        default=False,
        help="Mandatory explicit confirmation flag to activate break-glass unlock",
    )
    unlock_parser.add_argument(
        "--workspace",
        type=str,
        default=None,
        help="Workspace slug or UUID (defaults to primary workspace if only one exists)",
    )
    unlock_parser.add_argument(
        "--reason",
        type=str,
        default="Host shell emergency unlock",
        help=("Mandatory administrative justification (max 256 chars, stripped of control chars)"),
    )
    unlock_parser.set_defaults(func=handle_emergency_unlock)

    bootstrap_parser = auth_subparsers.add_parser(
        "bootstrap",
        help="Non-interactive first-boot admin & workspace bootstrap with ephemeral kb_adm_* key",
        description=(
            "Atomically consumes /run/kanban/setup_token under kanban_app FORCE RLS, "
            "provisions the initial admin with 0 MFA factors and a 24-char CSPRNG "
            "temp_password, applies persona custom-field presets, and mints one "
            "ephemeral bootstrap kb_adm_* key."
        ),
    )
    bootstrap_parser.add_argument(
        "--username",
        type=str,
        default="admin",
        help="Initial administrator username (default: admin)",
    )
    bootstrap_parser.add_argument(
        "--display-name",
        type=str,
        default="Server Administrator",
        help="Initial administrator display name (default: Server Administrator)",
    )
    bootstrap_parser.add_argument(
        "--email",
        type=str,
        default=None,
        help="Optional administrator email (defaults to <username>@local.kanban)",
    )
    bootstrap_parser.add_argument(
        "--workspace-name",
        type=str,
        default="General",
        help="Initial workspace name (default: General)",
    )
    bootstrap_parser.add_argument(
        "--workspace-slug",
        type=str,
        default="general",
        help="Initial workspace slug (default: general)",
    )
    bootstrap_parser.add_argument(
        "--project-name",
        type=str,
        default="General",
        help="Initial project name (default: General)",
    )
    bootstrap_parser.add_argument(
        "--project-key",
        type=str,
        default="GEN",
        help="Initial uppercase project key (default: GEN)",
    )
    bootstrap_parser.add_argument(
        "--preset",
        choices=("developer", "security"),
        default="developer",
        help="Persona workflow preset: developer (default) or security",
    )
    bootstrap_parser.add_argument(
        "--ttl-minutes",
        type=int,
        default=30,
        help="Ephemeral bootstrap key TTL in minutes, bounded 5..60 (default: 30)",
    )
    bootstrap_parser.add_argument(
        "--json-out",
        type=str,
        default=None,
        help="Write structured JSON result to file path or '-' for stdout",
    )
    _add_forbidden_secret_flags(bootstrap_parser)
    bootstrap_parser.set_defaults(func=handle_bootstrap)

    revoke_parser = auth_subparsers.add_parser(
        "revoke-bootstrap",
        help="Revoke all active first-boot-agent-bootstrap MCP API keys",
        description=(
            "Immediately revokes all active MCP API keys labeled "
            "'first-boot-agent-bootstrap' under kanban_app FORCE RLS."
        ),
    )
    revoke_parser.add_argument(
        "--workspace",
        type=str,
        default=None,
        help="Optional workspace slug or UUID",
    )
    revoke_parser.add_argument(
        "--username",
        type=str,
        default="admin",
        help="Bootstrap administrator username (default: admin)",
    )
    revoke_parser.add_argument(
        "--json-out",
        type=str,
        default=None,
        help="Write structured JSON result to file path or '-' for stdout",
    )
    _add_forbidden_secret_flags(revoke_parser)
    revoke_parser.set_defaults(func=handle_revoke_bootstrap)


def handle_emergency_unlock(args: argparse.Namespace) -> int:
    """Dispatch emergency break-glass procedure synchronously."""
    # 1. Require explicit --enable-local-admin flag
    if not getattr(args, "enable_local_admin", False):
        sys.stderr.write(
            "Error: --enable-local-admin flag is required to perform break-glass unlock.\n"
        )
        return 2

    # 2. Validate reason length (max 256 chars per S4.3)
    default_reason = "Host shell emergency unlock"
    raw_reason = getattr(args, "reason", default_reason) or default_reason
    if len(raw_reason) > _MAX_REASON_LENGTH:
        sys.stderr.write(
            f"Error: --reason exceeds {_MAX_REASON_LENGTH} characters "
            f"({len(raw_reason)} > {_MAX_REASON_LENGTH}).\n"
        )
        return 2

    clean_reason = _CONTROL_CHARS_RE.sub("", raw_reason).strip()
    if not clean_reason:
        sys.stderr.write("Error: --reason cannot be empty or contain only control characters.\n")
        return 2

    return _run_async(_run_emergency_unlock(args.workspace, clean_reason))


def _validate_bootstrap_args(args: argparse.Namespace) -> tuple[dict[str, Any] | None, int]:
    """Validate non-secret bootstrap CLI arguments, returning normalized dict or exit code."""
    ttl_minutes = int(getattr(args, "ttl_minutes", 30))
    username = str(getattr(args, "username", "admin")).strip()
    display_name = str(getattr(args, "display_name", "Server Administrator")).strip()
    raw_email = getattr(args, "email", None)
    email = str(raw_email).strip() if raw_email else f"{username}@local.kanban"
    workspace_name = str(getattr(args, "workspace_name", "General")).strip()
    workspace_slug = str(getattr(args, "workspace_slug", "general")).strip()
    project_name = str(getattr(args, "project_name", "General")).strip()
    project_key = str(getattr(args, "project_key", "GEN")).strip().upper()
    preset = str(getattr(args, "preset", "developer")).strip()

    checks: tuple[tuple[bool, str], ...] = (
        (
            _MIN_TTL_MINUTES <= ttl_minutes <= _MAX_TTL_MINUTES,
            (
                f"Error: --ttl-minutes must be between {_MIN_TTL_MINUTES} and "
                f"{_MAX_TTL_MINUTES} (got {ttl_minutes})."
            ),
        ),
        (bool(_USERNAME_RE.match(username)), f"Error: Invalid --username '{username}'."),
        (1 <= len(display_name) <= 120, "Error: --display-name must be 1..120 characters."),  # noqa: PLR2004
        (3 <= len(email) <= 320, "Error: --email must be 3..320 characters."),  # noqa: PLR2004
        (1 <= len(workspace_name) <= 120, "Error: --workspace-name must be 1..120 characters."),  # noqa: PLR2004
        (
            bool(_WORKSPACE_SLUG_RE.match(workspace_slug)),
            f"Error: Invalid --workspace-slug '{workspace_slug}'.",
        ),
        (1 <= len(project_name) <= 120, "Error: --project-name must be 1..120 characters."),  # noqa: PLR2004
        (
            bool(_PROJECT_KEY_RE.match(project_key)),
            f"Error: Invalid --project-key '{project_key}' (must match ^[A-Z][A-Z0-9]{{1,9}}$).",
        ),
        (preset in ("developer", "security"), f"Error: Invalid --preset '{preset}'."),
    )
    for ok, msg in checks:
        if not ok:
            sys.stderr.write(msg + "\n")
            return None, 2

    return {
        "username": username,
        "display_name": display_name,
        "email": email,
        "workspace_name": workspace_name,
        "workspace_slug": workspace_slug,
        "project_name": project_name,
        "project_key": project_key,
        "preset": preset,
        "ttl_minutes": ttl_minutes,
        "json_out": getattr(args, "json_out", None),
    }, 0


def _emit_json_output(payload: dict[str, Any], json_out: str | None) -> None:
    """Emit structured JSON to stdout ('-') or a private 0o600 file path."""
    rendered = json.dumps(payload, indent=2) + "\n"
    if json_out == "-":
        sys.stdout.write(rendered)
        sys.stdout.flush()
    elif json_out:
        _write_secret_atomic(Path(json_out), rendered)


def handle_bootstrap(args: argparse.Namespace) -> int:
    """Dispatch first-boot non-interactive bootstrap synchronously."""
    params, code = _validate_bootstrap_args(args)
    if params is None:
        return code
    return _run_async(_run_bootstrap(params))


def handle_revoke_bootstrap(args: argparse.Namespace) -> int:
    """Dispatch revocation of active first-boot-agent-bootstrap MCP keys synchronously."""
    workspace_arg = getattr(args, "workspace", None)
    username = str(getattr(args, "username", "admin") or "admin").strip()
    json_out = getattr(args, "json_out", None)
    return _run_async(
        _run_revoke_bootstrap(
            workspace_arg=workspace_arg,
            username=username,
            json_out=json_out,
        )
    )


async def _execute_bootstrap_tx(
    session_factory: RLSSessionFactory,
    key_material: KeyMaterial,
    params: dict[str, Any],
) -> tuple[dict[str, Any] | None, int]:
    """Execute bootstrap claim, preset seeding, and key minting in one RLS transaction."""
    token_path = Path(_resolve_setup_token_path(None))
    setup_service = SetupBootstrapService(session_factory, key_material=key_material)
    anon_ctx = RLSContext(principal_id=uuid.UUID(int=0), workspace_id=uuid.UUID(int=0))

    async with session_factory.session(anon_ctx) as session:
        if await setup_service.is_initialized(session):
            sys.stderr.write("Error: Instance is already initialized; failing closed.\n")
            return None, 1

        try:
            setup_token = await asyncio.to_thread(_read_setup_token_file, token_path)
        except (FileNotFoundError, ValueError, OSError, UnicodeDecodeError) as exc:
            sys.stderr.write(f"Error reading setup token: {exc}\n")
            return None, 1

        # 24-char CSPRNG temp_password (0 MFA factors enrolled so no TOTP/recovery leaks).
        temp_password = secrets.token_urlsafe(18)

        try:
            (
                principal_id_str,
                workspace_id_str,
                _card_id_str,
            ) = await setup_service.claim_initial_admin(
                session,
                token=setup_token,
                username=params["username"],
                display_name=params["display_name"],
                email=params["email"],
                password=temp_password,
                workspace_name=params["workspace_name"],
                workspace_slug=params["workspace_slug"],
                project_name=params["project_name"],
                project_key=params["project_key"],
            )
        except ProblemException as exc:
            sys.stderr.write(f"Error: Setup token claim failed ({exc.code}): {exc.detail}\n")
            return None, 1

        admin_principal_id = uuid.UUID(principal_id_str)
        admin_workspace_id = uuid.UUID(workspace_id_str)

        await bind_rls_context(
            session,
            RLSContext(
                principal_id=admin_principal_id,
                workspace_id=admin_workspace_id,
                token_scopes=("session", "admin:read", "admin:write"),
                aal_level=2,
            ),
        )

        proj_id = (
            await session.execute(
                text("SELECT id FROM projects WHERE workspace_id = :ws_id AND identifier = :p_key"),
                {"ws_id": admin_workspace_id, "p_key": params["project_key"]},
            )
        ).scalar_one()

        applied_custom_fields: list[str] = []
        if params["preset"] == "security":
            caller = PrincipalContext(
                principal_id=admin_principal_id,
                workspace_id=admin_workspace_id,
                token_scopes=("session", "admin:read", "admin:write"),
                aal_level=2,
                is_server_admin=True,
            )
            for field_req in _security_preset_field_requests():
                created_field = await CustomFieldDefinitionService.create_definition(
                    session,
                    caller,
                    str(proj_id),
                    field_req,
                )
                applied_custom_fields.append(created_field.slug)

        expires_at = datetime.now(UTC) + timedelta(minutes=params["ttl_minutes"])
        key_record, plaintext_key = await mint_mcp_api_key(
            session,
            workspace_id=admin_workspace_id,
            principal_id=admin_principal_id,
            surface="admin",
            scopes=list(_BOOTSTRAP_KEY_SCOPES),
            created_by_id=admin_principal_id,
            expires_at=expires_at,
            scope_tier="workspace",
            owner_kind="service_bot",
            capability_mask=_BOOTSTRAP_KEY_CAPABILITY_MASK,
            caller_aal_level=2,
            label=_BOOTSTRAP_KEY_LABEL,
        )

    await asyncio.to_thread(
        _cleanup_setup_token_and_save_ctx, token_path, admin_principal_id, admin_workspace_id
    )
    return {
        "username": params["username"],
        "display_name": params["display_name"],
        "email": params["email"],
        "temp_password": temp_password,
        "mfa_factors_enrolled": 0,
        "principal_id": str(admin_principal_id),
        "workspace_id": str(admin_workspace_id),
        "workspace_name": params["workspace_name"],
        "workspace_slug": params["workspace_slug"],
        "project_id": str(proj_id),
        "project_name": params["project_name"],
        "project_key": params["project_key"],
        "applied_preset": params["preset"],
        "custom_fields": applied_custom_fields,
        "bootstrap_api_key": plaintext_key,
        "bootstrap_key_id": str(key_record.id),
        "bootstrap_key_label": _BOOTSTRAP_KEY_LABEL,
        "bootstrap_key_scopes": list(_BOOTSTRAP_KEY_SCOPES),
        "bootstrap_key_capability_mask": _BOOTSTRAP_KEY_CAPABILITY_MASK,
        "bootstrap_key_expires_at": (
            key_record.expires_at.isoformat() if key_record.expires_at else None
        ),
    }, 0


def _cleanup_setup_token_and_save_ctx(
    token_path: Path,
    admin_principal_id: uuid.UUID,
    admin_workspace_id: uuid.UUID,
) -> None:
    """Unlink consumed setup token file and persist non-secret bootstrap context."""
    with contextlib.suppress(OSError):
        token_path.unlink()
    _write_bootstrap_context(admin_principal_id, admin_workspace_id)


async def _run_bootstrap(params: dict[str, Any]) -> int:
    """Execute non-interactive bootstrap under kanban_app FORCE RLS."""
    try:
        dsn, key_material = _resolve_app_dsn_and_key_material()
    except (KeyringError, KeyMaterialError, OSError, ValueError) as exc:
        sys.stderr.write(f"Error resolving database/keyring configuration: {exc}\n")
        return 1

    engine = create_async_engine(dsn)
    session_factory = RLSSessionFactory(engine)

    try:
        try:
            await session_factory.verify_non_bypass_role()
        except RLSRoleViolationError as exc:
            sys.stderr.write(f"Error: Bootstrap must run under non-bypass kanban_app role: {exc}\n")
            return 1

        result_payload, tx_code = await _execute_bootstrap_tx(session_factory, key_material, params)
        if result_payload is None:
            return tx_code

        if params["json_out"]:
            _emit_json_output(result_payload, params["json_out"])
        else:
            applied_custom_fields = result_payload["custom_fields"]
            sys.stdout.write(
                f"BOOTSTRAP_SUCCESS workspace={result_payload['workspace_id']} "
                f"project={params['project_key']} preset={params['preset']} "
                f"custom_fields={','.join(applied_custom_fields) or 'none'} "
                f"bootstrap_key_id={result_payload['bootstrap_key_id']}\n"
            )
    except Exception as exc:  # noqa: BLE001
        sys.stderr.write(f"Error executing bootstrap: {exc}\n")
        return 1
    else:
        return 0
    finally:
        await engine.dispose()


async def _resolve_revoke_targets(
    session_factory: RLSSessionFactory,
    *,
    workspace_arg: str | None,
    username: str,
) -> list[tuple[uuid.UUID, uuid.UUID]]:
    """Resolve (principal_id, workspace_id) pairs eligible to revoke bootstrap keys under RLS."""
    targets: list[tuple[uuid.UUID, uuid.UUID]] = []
    seen: set[tuple[uuid.UUID, uuid.UUID]] = set()

    saved_ctx = _read_bootstrap_context()
    if saved_ctx is not None:
        targets.append(saved_ctx)
        seen.add(saved_ctx)

    anon_ctx = RLSContext(principal_id=uuid.UUID(int=0), workspace_id=uuid.UUID(int=0))
    async with session_factory.session(anon_ctx) as session:
        cred_row = (
            (
                await session.execute(
                    text("SELECT principal_id FROM kb_auth.local_get_credential(:uname)"),
                    {"uname": username},
                )
            )
            .mappings()
            .first()
        )
        if cred_row is None:
            return targets

        principal_id = uuid.UUID(str(cred_row["principal_id"]))
        ws_ids: list[uuid.UUID] = []
        if workspace_arg:
            ws_res = (
                await session.execute(
                    text("SELECT resolve_workspace_by_slug_or_id(:ident)"),
                    {"ident": workspace_arg},
                )
            ).scalar_one_or_none()
            if ws_res is not None:
                ws_ids.append(uuid.UUID(str(ws_res)))
        else:
            ws_rows = (
                await session.execute(
                    text("SELECT * FROM kb_auth_list_user_workspaces(:p_id)"),
                    {"p_id": principal_id},
                )
            ).all()
            ws_ids.extend(uuid.UUID(str(row[0])) for row in ws_rows)
            if not ws_ids:
                default_ws = (
                    await session.execute(text("SELECT get_default_workspace_id()"))
                ).scalar_one_or_none()
                if default_ws is not None:
                    ws_ids.append(uuid.UUID(str(default_ws)))

        for ws_id in ws_ids:
            pair = (principal_id, ws_id)
            if pair not in seen:
                targets.append(pair)
                seen.add(pair)

    return targets


async def _run_revoke_bootstrap(
    *,
    workspace_arg: str | None,
    username: str,
    json_out: str | None,
) -> int:
    """Revoke all active 'first-boot-agent-bootstrap' MCP API keys under kanban_app FORCE RLS."""
    try:
        dsn, _km = _resolve_app_dsn_and_key_material()
    except (KeyringError, KeyMaterialError, OSError, ValueError) as exc:
        sys.stderr.write(f"Error resolving database/keyring configuration: {exc}\n")
        return 1

    engine = create_async_engine(dsn)
    session_factory = RLSSessionFactory(engine)

    try:
        try:
            await session_factory.verify_non_bypass_role()
        except RLSRoleViolationError as exc:
            sys.stderr.write(
                f"Error: revoke-bootstrap must run under non-bypass kanban_app role: {exc}\n"
            )
            return 1

        targets = await _resolve_revoke_targets(
            session_factory,
            workspace_arg=workspace_arg,
            username=username,
        )
        revoked_ids: list[str] = []
        seen_keys: set[uuid.UUID] = set()

        for principal_id, ws_id in targets:
            ctx = RLSContext(
                principal_id=principal_id,
                workspace_id=ws_id,
                token_scopes=("session", "admin:read", "admin:write"),
                aal_level=2,
            )
            async with session_factory.session(ctx) as session:
                stmt = select(McpApiKey.id).where(
                    McpApiKey.label == _BOOTSTRAP_KEY_LABEL,
                    McpApiKey.revoked_at.is_(None),
                )
                key_ids = (await session.execute(stmt)).scalars().all()
                for kid in key_ids:
                    if kid in seen_keys:
                        continue
                    await revoke_mcp_api_key(
                        session,
                        key_id=kid,
                        caller_principal_id=principal_id,
                    )
                    seen_keys.add(kid)
                    revoked_ids.append(str(kid))

        with contextlib.suppress(OSError):
            _bootstrap_context_path().unlink()

        payload = {
            "label": _BOOTSTRAP_KEY_LABEL,
            "revoked_count": len(revoked_ids),
            "revoked_key_ids": revoked_ids,
        }
        if json_out:
            _emit_json_output(payload, json_out)
        else:
            sys.stdout.write(
                f"BOOTSTRAP_KEYS_REVOKED label={_BOOTSTRAP_KEY_LABEL} "
                f"revoked_count={len(revoked_ids)}\n"
            )
    except Exception as exc:  # noqa: BLE001
        sys.stderr.write(f"Error revoking bootstrap keys: {exc}\n")
        return 1
    else:
        return 0
    finally:
        await engine.dispose()


async def _run_emergency_unlock(workspace_arg: str | None, reason: str) -> int:
    """Execute emergency unlock in privileged database context."""
    dsn = _get_admin_dsn()
    engine = create_async_engine(dsn)

    try:
        async with engine.begin() as conn:
            # Resolve workspace ID
            ws_id: uuid.UUID | None = None
            if workspace_arg:
                try:
                    ws_id = uuid.UUID(workspace_arg)
                except ValueError:
                    # Look up slug
                    row = (
                        await conn.execute(
                            text("SELECT id FROM workspaces WHERE slug = :slug"),
                            {"slug": workspace_arg},
                        )
                    ).first()
                    if not row:
                        sys.stderr.write(
                            f"Error: Workspace not found with slug '{workspace_arg}'.\n"
                        )
                        return 1
                    ws_id = row[0]
            else:
                rows = (
                    await conn.execute(
                        text("SELECT id FROM workspaces ORDER BY created_at ASC LIMIT 2")
                    )
                ).all()
                if not rows:
                    sys.stderr.write("Error: No workspaces exist in database.\n")
                    return 1
                if len(rows) > 1:
                    sys.stderr.write(
                        "Error: Multiple workspaces exist. "
                        "Specify target workspace with --workspace <slug_or_uuid>.\n"
                    )
                    return 2
                ws_id = rows[0][0]

            os_uid = os.getuid()
            try:
                tty = os.ttyname(sys.stdin.fileno())
            except (OSError, ValueError):
                tty = os.environ.get("TTY", "unknown")

            # Invoke privileged security definer function
            stmt = text(
                "SELECT workspace_id, card_id, activity_id "
                "FROM kb_auth.emergency_enable_local_admin(:ws_id, :uid, :tty, :reason)"
            )
            result = (
                (
                    await conn.execute(
                        stmt,
                        {
                            "ws_id": ws_id,
                            "uid": os_uid,
                            "tty": tty,
                            "reason": reason,
                        },
                    )
                )
                .mappings()
                .first()
            )

            if not result:
                sys.stderr.write("Error: Emergency unlock failed to execute.\n")
                return 1

            # Print single-line structured confirmation to stdout
            sys.stdout.write(
                f"EMERGENCY_UNLOCK_SUCCESS workspace={result['workspace_id']} "
                f"card={result['card_id']} activity={result['activity_id']} "
                f"reason={reason!r}\n"
            )
            return 0

    except Exception as exc:  # noqa: BLE001
        msg = str(exc)
        if "42501" in msg or "insufficient_privilege" in msg:
            sys.stderr.write(
                f"Permission Denied: kanban_app cannot execute emergency unlock "
                f"(S4.3 privilege wall): {exc}\n"
            )
        else:
            sys.stderr.write(f"Error executing emergency unlock: {exc}\n")
        return 1
    finally:
        await engine.dispose()
