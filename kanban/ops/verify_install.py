# Copyright 2026 Kanban Platform Contributors
# Apache-2.0 License. See LICENSE for details.
"""Post-deployment runtime security, FORCE RLS, keyring, and SRI self-audit CLI core.

Implements ``kanban-ctl verify-install`` checks (KAN-840 / TRUST-VERIFY-09):
1. PROC-UID-65532: UID 65532 privilege drop and NoNewPrivs: 1 verification.
2. KEYRING-0600: Root keyring file mode 0600/0400 + parent 0700 + 32-byte key check,
   or UID 65532 PermissionError isolation proof in standalone mode.
3. PG-FORCE-RLS: 100% public tenant table RLS/FORCE RLS and non-bypass role verification.
4. NET-ZERO-TCP-PG: Pure-Python /proc/net/tcp* scan for zero TCP 5432 listeners and
   listen_addresses='' verification in standalone mode.
5. BUNDLE-SRI-STOR: Frontend sri-manifest.json SHA-384 integrity and persistent storage audit.
6. LEMMA-DAG-PROVEN: Canonical QF_BV LemmaDAG proofs, mutation canaries, CV stability, and DRT.
"""

from __future__ import annotations

import asyncio
import base64
import hashlib
import hmac
import json
import os
import stat
from concurrent.futures import ThreadPoolExecutor
from dataclasses import asdict, dataclass
from pathlib import Path
from typing import TYPE_CHECKING, Any, Final, Literal

from sqlalchemy import text
from sqlalchemy.ext.asyncio import create_async_engine

from database.dsn import build_asyncpg_socket_dsn, build_asyncpg_tcp_dsn, resolve_socket_dir
from kanban.ops.build_info import get_build_info
from kanban.ops.storage_audit import EphemeralStorageFinding, audit_storage_persistence
from kanban.security.keys import (
    KEY_LENGTH_BYTES,
    KeyMaterialError,
    load_key_material,
    validate_keyring_file_permissions,
)
from kanban.standalone.export_service import redact_database_url
from kanban.storage_contracts import resolve_keyring_path

if TYPE_CHECKING:
    from collections.abc import Sequence

__all__ = [
    "EXEMPT_RLS_TABLES",
    "EXPECTED_KEY_BYTES",
    "EXPECTED_UID",
    "PG_TCP_PORT_HEX",
    "TCP_LISTEN_STATE",
    "CheckResult",
    "PgAuditSnapshot",
    "VerifyInstallReport",
    "resolve_install_mode",
    "run_install_verification",
]

EXPECTED_UID: Final[int] = 65532
EXPECTED_KEY_BYTES: Final[int] = KEY_LENGTH_BYTES
PG_TCP_PORT_HEX: Final[str] = "1538"
TCP_LISTEN_STATE: Final[str] = "0A"
EXEMPT_RLS_TABLES: Final[frozenset[str]] = frozenset({"alembic_version", "link_type_matrix"})
_STANDALONE_DEPLOYMENT_MODES: Final[frozenset[str]] = frozenset(
    {"standalone", "standalone_embedded_pg"}
)
_SLIM_DEPLOYMENT_MODES: Final[frozenset[str]] = frozenset(
    {"slim", "runtime-slim", "production", "production_multi_container"}
)
_MIN_PROC_NET_COLS: Final[int] = 4
_UID_LINE_COLS: Final[int] = 5
_NO_NEW_PRIVS_COLS: Final[int] = 2
_KEYRING_PARENT_MODE: Final[int] = 0o700
_EXPECTED_UID_TUPLE: Final[tuple[str, ...]] = ("65532", "65532", "65532", "65532")
_DEFAULT_PROC_ROOT: Path = Path("/proc")


def _effective_euid() -> int:
    """Return effective UID of the current process."""
    return os.geteuid()


_CATALOG_RLS_SQL: Final[str] = """
SELECT
    c.relname,
    c.relrowsecurity,
    c.relforcerowsecurity
FROM pg_class c
JOIN pg_namespace n ON n.oid = c.relnamespace
WHERE n.nspname = 'public'
  AND c.relkind IN ('r', 'p')
  AND c.relname NOT IN ('alembic_version', 'link_type_matrix')
ORDER BY c.relname
"""

_PG_ROLES_SQL: Final[str] = """
SELECT
    rolname,
    rolsuper,
    rolbypassrls,
    rolcanlogin
FROM pg_roles
WHERE rolname IN ('kanban_app', 'kanban_migrator')
ORDER BY rolname
"""


@dataclass(frozen=True, slots=True)
class CheckResult:
    """Single deterministic check result for verify-install."""

    id: str
    status: Literal["PASS", "FAIL", "SKIP"]
    detail: str

    def to_dict(self) -> dict[str, str]:
        """Serialize check result to a JSON-compatible dictionary."""
        return {
            "id": self.id,
            "status": self.status,
            "detail": self.detail,
        }


@dataclass(frozen=True, slots=True)
class PgAuditSnapshot:
    """PostgreSQL catalog and runtime settings snapshot for verification checks."""

    tables: tuple[tuple[str, bool, bool], ...]
    roles: dict[str, tuple[bool, bool, bool]]
    listen_addresses: str | None = None


@dataclass(frozen=True, slots=True)
class VerifyInstallReport:
    """Aggregated install verification report across all 6 security checks."""

    mode: Literal["standalone", "slim"]
    strict_storage: bool
    passed: bool
    exit_code: int
    checks: tuple[CheckResult, ...]
    build_info: dict[str, Any]
    storage_findings: tuple[dict[str, str], ...]

    def to_dict(self) -> dict[str, Any]:
        """Serialize full verification report to a JSON-compatible dictionary."""
        return {
            "mode": self.mode,
            "strict_storage": self.strict_storage,
            "passed": self.passed,
            "exit_code": self.exit_code,
            "checks": [chk.to_dict() for chk in self.checks],
            "build_info": self.build_info,
            "storage_findings": list(self.storage_findings),
        }

    def to_json(self, *, indent: int = 2) -> str:
        """Render verification report as formatted JSON string."""
        return json.dumps(self.to_dict(), indent=indent)

    def format_table(self) -> str:
        """Render concise ASCII pass/fail summary table for terminal output."""
        overall = "PASS" if self.passed else "FAIL"
        version = self.build_info.get("version", "unknown")
        commit = self.build_info.get("git_commit", "unknown")
        lines: list[str] = [
            f"Kanban Install Verification ({overall})",
            f"Mode: {self.mode} | Strict Storage: {self.strict_storage}",
            f"Version: {version} (commit {commit})",
            "-" * 78,
            f"{'CHECK ID':<18} | {'STATUS':<6} | DETAIL",
            "-" * 78,
        ]
        lines.extend(f"{chk.id:<18} | {chk.status:<6} | {chk.detail}" for chk in self.checks)
        lines.append("-" * 78)
        if self.storage_findings:
            lines.append(f"Ephemeral storage findings ({len(self.storage_findings)}):")
            lines.extend(
                f"  - [{finding['contract_id']}] {finding['warning']}"
                for finding in self.storage_findings
            )
        lines.append(f"Overall: {overall} (exit_code={self.exit_code})")
        return "\n".join(lines) + "\n"


def resolve_install_mode(
    mode: Literal["auto", "standalone", "slim"] = "auto",
    *,
    euid: int | None = None,
) -> Literal["standalone", "slim"]:
    """Resolve effective container deployment mode ('standalone' or 'slim')."""
    if mode in ("standalone", "slim"):
        return mode
    if mode != "auto":
        msg = f"Unsupported verify-install mode: {mode!r}"
        raise ValueError(msg)

    raw_env_mode = (
        (os.environ.get("KB_DEPLOYMENT_MODE") or os.environ.get("KANBAN_DEPLOYMENT_MODE") or "")
        .strip()
        .lower()
    )
    if raw_env_mode in _STANDALONE_DEPLOYMENT_MODES:
        return "standalone"
    if raw_env_mode in _SLIM_DEPLOYMENT_MODES:
        return "slim"

    status_path_env = os.environ.get("KB_STANDALONE_STATUS_PATH", "").strip()
    pgdata_dir = Path(os.environ.get("KB_PGDATA_DIR", "/var/lib/kanban/data/pgdata"))
    has_standalone_marker = (
        bool(status_path_env and Path(status_path_env).is_file())
        or Path("/run/kanban/standalone_status.json").is_file()
        or pgdata_dir.is_dir()
    )
    effective_uid = _effective_euid() if euid is None else euid
    return "standalone" if (has_standalone_marker or effective_uid == 0) else "slim"


def _parse_proc_status(status_text: str) -> tuple[tuple[str, ...] | None, str | None]:
    """Extract Uid 4-tuple and NoNewPrivs value from /proc/<pid>/status text."""
    uid_vals: tuple[str, ...] | None = None
    no_new_privs: str | None = None
    for raw_line in status_text.splitlines():
        if raw_line.startswith("Uid:"):
            parts = raw_line.split()
            if len(parts) >= _UID_LINE_COLS:
                uid_vals = tuple(parts[1:5])
        elif raw_line.startswith("NoNewPrivs:"):
            parts = raw_line.split()
            if len(parts) >= _NO_NEW_PRIVS_COLS:
                no_new_privs = parts[1]
    return uid_vals, no_new_privs


def _is_uvicorn_app_cmdline(cmdline_bytes: bytes) -> bool:
    """Return True if /proc/<pid>/cmdline belongs to uvicorn running kanban.app:create_app."""
    parts = [p.decode("utf-8", errors="replace") for p in cmdline_bytes.split(b"\x00") if p]
    if not parts:
        return False
    return any("uvicorn" in part for part in parts) and any(
        "kanban.app:create_app" in part for part in parts
    )


def _inspect_proc_uvicorn_pids(proc_root: Path) -> tuple[list[str], list[str]]:
    """Scan proc_root for uvicorn (kanban.app:create_app) PIDs and collect mismatches."""
    pid_dirs = sorted(
        (p for p in proc_root.iterdir() if p.name.isdigit() and p.is_dir()),
        key=lambda p: int(p.name),
    )
    matched_pids: list[str] = []
    failures: list[str] = []

    for pid_dir in pid_dirs:
        try:
            cmdline_bytes = (pid_dir / "cmdline").read_bytes()
        except OSError:
            continue
        if not _is_uvicorn_app_cmdline(cmdline_bytes):
            continue

        try:
            status_text = (pid_dir / "status").read_text(encoding="utf-8")
        except OSError as exc:
            failures.append(f"PID {pid_dir.name} status unreadable: {exc}")
            continue

        matched_pids.append(pid_dir.name)
        uid_vals, no_new_privs = _parse_proc_status(status_text)
        if uid_vals != _EXPECTED_UID_TUPLE or no_new_privs != "1":
            uid_desc = " ".join(uid_vals) if uid_vals else "missing"
            priv_desc = no_new_privs if no_new_privs is not None else "missing"
            failures.append(
                f"PID {pid_dir.name} has Uid={uid_desc} (expected 65532 65532 65532 65532) "
                f"and NoNewPrivs={priv_desc} (expected 1)"
            )

    return matched_pids, failures


def _check_proc_uid_65532(
    *,
    mode: Literal["standalone", "slim"],
    euid: int,
    proc_root: Path,
) -> CheckResult:
    """Verify PROC-UID-65532 privilege drop and NoNewPrivs=1."""
    if mode == "slim":
        if euid != EXPECTED_UID:
            return CheckResult(
                id="PROC-UID-65532",
                status="FAIL",
                detail=f"Expected effective UID {EXPECTED_UID} in runtime-slim mode, got {euid}",
            )
        return CheckResult(
            id="PROC-UID-65532",
            status="PASS",
            detail=f"Effective UID is {EXPECTED_UID} in runtime-slim mode",
        )

    if not proc_root.is_dir():
        return CheckResult(
            id="PROC-UID-65532",
            status="FAIL",
            detail=f"Proc filesystem directory {proc_root} not found",
        )

    matched_pids, failures = _inspect_proc_uvicorn_pids(proc_root)
    if failures:
        return CheckResult(id="PROC-UID-65532", status="FAIL", detail="; ".join(failures))
    if not matched_pids:
        return CheckResult(
            id="PROC-UID-65532",
            status="FAIL",
            detail=f"No live uvicorn (kanban.app:create_app) process found under {proc_root}",
        )
    return CheckResult(
        id="PROC-UID-65532",
        status="PASS",
        detail=(
            f"Verified uvicorn (kanban.app:create_app) PID(s) {', '.join(matched_pids)} "
            "running with Uid 65532 65532 65532 65532 and NoNewPrivs 1"
        ),
    )


def _check_keyring_isolated_nonroot(target: Path, euid: int) -> CheckResult:
    """Verify UID 65532 cannot open standalone keyring directly while load_key_material works."""
    try:
        with target.open("rb"):
            pass
    except PermissionError:
        pass
    except OSError as exc:
        return CheckResult(
            id="KEYRING-0600",
            status="FAIL",
            detail=(
                f"Direct open of {target} as UID {euid} raised {type(exc).__name__} "
                f"instead of PermissionError: {exc}"
            ),
        )
    else:
        return CheckResult(
            id="KEYRING-0600",
            status="FAIL",
            detail=(
                f"Direct open of {target} succeeded as UID {euid}; "
                "expected PermissionError (STOR-06 0:0 0700 isolation broken)"
            ),
        )

    try:
        load_key_material()
    except (KeyMaterialError, OSError) as exc:
        return CheckResult(
            id="KEYRING-0600",
            status="FAIL",
            detail=f"Direct open raised PermissionError, but load_key_material() failed: {exc}",
        )
    return CheckResult(
        id="KEYRING-0600",
        status="PASS",
        detail=(
            f"STOR-06 isolation verified for UID {euid}: direct open of {target} raised "
            "PermissionError while load_key_material() succeeded with 32-byte keys"
        ),
    )


def _check_keyring_file_mode(target: Path) -> CheckResult:
    """Verify keyring regular non-symlink 0600/0400 file, 0700 parent, and 32-byte keys."""
    try:
        validate_keyring_file_permissions(target)
        parent_stat = target.parent.lstat()
        if stat.S_ISLNK(parent_stat.st_mode):
            return CheckResult(
                id="KEYRING-0600",
                status="FAIL",
                detail=f"Keyring parent directory {target.parent} must not be a symlink",
            )
        parent_mode = stat.S_IMODE(parent_stat.st_mode)
        if parent_mode != _KEYRING_PARENT_MODE:
            return CheckResult(
                id="KEYRING-0600",
                status="FAIL",
                detail=(
                    f"Keyring parent directory {target.parent} has mode {oct(parent_mode)}; "
                    "expected 0o700"
                ),
            )
        load_key_material(target)
    except (KeyMaterialError, OSError) as exc:
        return CheckResult(
            id="KEYRING-0600",
            status="FAIL",
            detail=f"Keyring validation failed for {target}: {exc}",
        )

    return CheckResult(
        id="KEYRING-0600",
        status="PASS",
        detail=(
            f"Keyring {target} verified (regular non-symlink, mode 0600/0400, "
            "parent 0o700, valid 32-byte keys)"
        ),
    )


def _check_keyring_0600(
    *,
    mode: Literal["standalone", "slim"],
    euid: int,
    keyring_path: Path | None,
) -> CheckResult:
    """Verify KEYRING-0600 file permissions, parent isolation, and 32-byte key validity."""
    target = keyring_path if keyring_path is not None else resolve_keyring_path()
    has_keyring_env = bool(
        os.environ.get("KANBAN_KEYRING_FILE") or os.environ.get("KB_KEYRING_PATH")
    )

    if mode == "standalone" and euid != 0:
        return _check_keyring_isolated_nonroot(target, euid)

    if euid == 0 or (mode == "slim" and (has_keyring_env or keyring_path is not None)):
        return _check_keyring_file_mode(target)

    try:
        load_key_material()
    except (KeyMaterialError, OSError) as exc:
        return CheckResult(
            id="KEYRING-0600",
            status="FAIL",
            detail=f"Slim mode key material verification failed: {exc}",
        )
    return CheckResult(
        id="KEYRING-0600",
        status="PASS",
        detail=(
            "Key material verified from runtime environment (KANBAN_KEYRING_FILE unset "
            "in slim mode; valid 32-byte keys)"
        ),
    )


def _read_keyring_app_password(keyring_path: Path) -> str | None:
    """Safely extract standalone db_roles.kanban_app password if keyring is readable."""
    flags = os.O_RDONLY | getattr(os, "O_NOFOLLOW", 0) | getattr(os, "O_CLOEXEC", 0)
    try:
        fd = os.open(str(keyring_path), flags)
    except OSError:
        return None
    try:
        raw = os.read(fd, 65536)
    except OSError:
        return None
    finally:
        os.close(fd)

    try:
        parsed = json.loads(raw.decode("utf-8"))
    except (UnicodeDecodeError, json.JSONDecodeError):
        return None
    if not isinstance(parsed, dict):
        return None
    db_roles = parsed.get("db_roles")
    if isinstance(db_roles, dict):
        app_pw = db_roles.get("kanban_app")
        if isinstance(app_pw, str) and app_pw:
            return app_pw
    return None


def _resolve_db_url(
    *,
    mode: Literal["standalone", "slim"],
    euid: int,
    keyring_path: Path | None,
) -> str | None:
    """Resolve PostgreSQL asyncpg DSN from environment or standalone Unix socket."""
    for env_key in (
        "KANBAN_DATABASE_URL",
        "KB_DATABASE_URL",
        "DATABASE_URL",
        "KANBAN_ADMIN_DATABASE_URL",
    ):
        val = os.environ.get(env_key, "").strip()
        if val:
            return val

    db_host = os.environ.get("KANBAN_DB_HOST", "").strip()
    if db_host:
        raw_port = os.environ.get("KANBAN_DB_PORT", "5432").strip() or "5432"
        db_port = int(raw_port) if raw_port.isdigit() else 5432
        db_name = os.environ.get("KANBAN_DB_NAME", "kanban").strip() or "kanban"
        db_user = os.environ.get("KANBAN_DB_USER", "kanban_app").strip() or "kanban_app"
        pw = os.environ.get("KANBAN_DB_PASSWORD", "")
        pw_file = os.environ.get("KANBAN_DB_PASSWORD_FILE", "").strip()
        if not pw and pw_file:
            try:
                pw = Path(pw_file).read_text(encoding="utf-8").strip()
            except OSError:
                pw = ""
        return build_asyncpg_tcp_dsn(
            db_name,
            username=db_user,
            host=db_host,
            port=db_port,
            password=pw or None,
        )

    if mode == "standalone":
        run_dir = resolve_socket_dir(allow_test_env=False)
        dbname = os.environ.get("PGDATABASE") or os.environ.get("KB_DATABASE_NAME", "kanban")
        target_keyring = keyring_path if keyring_path is not None else resolve_keyring_path()
        app_pw = _read_keyring_app_password(target_keyring) if euid == 0 else None
        return build_asyncpg_socket_dsn(
            dbname,
            username="kanban_app",
            socket_dir=run_dir,
            password=app_pw or None,
        )

    return None


async def _fetch_pg_audit_snapshot(db_url: str) -> PgAuditSnapshot:
    """Connect to PostgreSQL and collect RLS catalog, role flags, and listen_addresses."""
    engine = create_async_engine(db_url, echo=False)
    try:
        async with engine.connect() as conn:
            tbl_res = await conn.execute(text(_CATALOG_RLS_SQL))
            tables = tuple((str(row[0]), bool(row[1]), bool(row[2])) for row in tbl_res.fetchall())
            role_res = await conn.execute(text(_PG_ROLES_SQL))
            roles = {
                str(row[0]): (bool(row[1]), bool(row[2]), bool(row[3]))
                for row in role_res.fetchall()
            }
            listen_res = await conn.execute(text("SHOW listen_addresses"))
            listen_scalar = listen_res.scalar()
            listen_addresses = "" if listen_scalar is None else str(listen_scalar)
            return PgAuditSnapshot(
                tables=tables,
                roles=roles,
                listen_addresses=listen_addresses,
            )
    finally:
        await engine.dispose()


def _load_pg_snapshot_sync(db_url: str) -> PgAuditSnapshot:
    """Execute async PostgreSQL audit query safely from sync CLI or active event loop."""
    try:
        asyncio.get_running_loop()
    except RuntimeError:
        return asyncio.run(_fetch_pg_audit_snapshot(db_url))

    with ThreadPoolExecutor(max_workers=1) as pool:
        future = pool.submit(asyncio.run, _fetch_pg_audit_snapshot(db_url))
        return future.result()


def _validate_pg_roles(
    mode: Literal["standalone", "slim"],
    snapshot: PgAuditSnapshot,
) -> str | None:
    """Validate kanban_app and standalone kanban_migrator role privilege flags."""
    if "kanban_app" not in snapshot.roles:
        return "Required database role kanban_app not found in pg_roles"
    app_super, app_bypassrls, _ = snapshot.roles["kanban_app"]
    if app_super or app_bypassrls:
        return (
            "Role kanban_app violates non-bypass invariant "
            f"(rolsuper={app_super}, rolbypassrls={app_bypassrls})"
        )

    if mode == "standalone":
        if "kanban_migrator" not in snapshot.roles:
            return "Required database role kanban_migrator not found in pg_roles"
        _, _, mig_can_login = snapshot.roles["kanban_migrator"]
        if mig_can_login:
            return "Role kanban_migrator has rolcanlogin=true in standalone mode (must be NOLOGIN)"
    return None


def _check_pg_force_rls(
    *,
    mode: Literal["standalone", "slim"],
    snapshot: PgAuditSnapshot | None,
    db_error: str | None,
) -> CheckResult:
    """Verify PG-FORCE-RLS on 100% of public tenant tables and role invariants."""
    if snapshot is None:
        return CheckResult(
            id="PG-FORCE-RLS",
            status="FAIL",
            detail=db_error or "Unable to query PostgreSQL catalog for FORCE RLS check",
        )

    if not snapshot.tables:
        return CheckResult(
            id="PG-FORCE-RLS",
            status="FAIL",
            detail="No public tenant tables found in pg_class (schema uninitialized)",
        )

    unprotected = [
        relname
        for relname, relrowsecurity, relforcerowsecurity in snapshot.tables
        if not relrowsecurity or not relforcerowsecurity
    ]
    if unprotected:
        return CheckResult(
            id="PG-FORCE-RLS",
            status="FAIL",
            detail=f"Tenant table(s) missing RLS or FORCE RLS: {', '.join(unprotected)}",
        )

    role_error = _validate_pg_roles(mode, snapshot)
    if role_error:
        return CheckResult(id="PG-FORCE-RLS", status="FAIL", detail=role_error)

    return CheckResult(
        id="PG-FORCE-RLS",
        status="PASS",
        detail=(
            f"Verified relrowsecurity=true and relforcerowsecurity=true across "
            f"{len(snapshot.tables)} public tenant table(s) and non-bypass role invariants"
        ),
    )


def _find_pg_tcp_listeners(proc_net_text: str, source_name: str) -> list[str]:
    """Parse /proc/net/tcp or /proc/net/tcp6 text and return any TCP_LISTEN :1538 endpoints."""
    listeners: list[str] = []
    for raw_line in proc_net_text.splitlines()[1:]:
        parts = raw_line.split()
        if len(parts) < _MIN_PROC_NET_COLS:
            continue
        local_addr = parts[1]
        state = parts[3].upper()
        _, _, port_hex = local_addr.rpartition(":")
        if state == TCP_LISTEN_STATE and port_hex.upper() == PG_TCP_PORT_HEX:
            listeners.append(f"{source_name}:{local_addr}")
    return listeners


def _check_net_zero_tcp_pg(
    *,
    mode: Literal["standalone", "slim"],
    proc_root: Path,
    snapshot: PgAuditSnapshot | None,
    db_error: str | None,
) -> CheckResult:
    """Verify NET-ZERO-TCP-PG zero TCP 5432 listeners and listen_addresses='' in standalone."""
    if mode == "slim":
        return CheckResult(
            id="NET-ZERO-TCP-PG",
            status="SKIP",
            detail="Skipped in slim mode (external PostgreSQL over network)",
        )

    tcp_path = proc_root / "net" / "tcp"
    tcp6_path = proc_root / "net" / "tcp6"
    if not tcp_path.is_file():
        return CheckResult(
            id="NET-ZERO-TCP-PG",
            status="FAIL",
            detail=f"Missing {tcp_path}; unable to audit TCP 5432 listeners",
        )

    listeners: list[str] = []
    try:
        listeners.extend(_find_pg_tcp_listeners(tcp_path.read_text(encoding="utf-8"), "tcp"))
        if tcp6_path.is_file():
            listeners.extend(_find_pg_tcp_listeners(tcp6_path.read_text(encoding="utf-8"), "tcp6"))
    except OSError as exc:
        return CheckResult(
            id="NET-ZERO-TCP-PG",
            status="FAIL",
            detail=f"Failed reading /proc/net/tcp*: {exc}",
        )

    if listeners:
        return CheckResult(
            id="NET-ZERO-TCP-PG",
            status="FAIL",
            detail=(
                f"Detected forbidden TCP 5432 (:{PG_TCP_PORT_HEX}) LISTEN socket(s): "
                f"{', '.join(listeners)}"
            ),
        )

    if snapshot is None or snapshot.listen_addresses != "":
        detail = (
            db_error or "Unable to query PostgreSQL SHOW listen_addresses"
            if snapshot is None
            else (
                f"PostgreSQL listen_addresses is {snapshot.listen_addresses!r}; "
                "expected '' for Unix-socket-only standalone mode"
            )
        )
        return CheckResult(id="NET-ZERO-TCP-PG", status="FAIL", detail=detail)

    return CheckResult(
        id="NET-ZERO-TCP-PG",
        status="PASS",
        detail=(
            f"Zero TCP 5432 (:{PG_TCP_PORT_HEX}) LISTEN sockets in /proc/net/tcp* and "
            "PostgreSQL listen_addresses=''"
        ),
    )


def _resolve_web_dist_dir(web_dist_dir: Path | None) -> Path:
    """Resolve static frontend bundle distribution directory."""
    if web_dist_dir is not None:
        return web_dist_dir
    env_dist = os.environ.get("KB_WEB_DIST", "").strip()
    if env_dist:
        return Path(env_dist)
    container_dist = Path("/opt/kanban/web/dist")
    if container_dist.is_dir():
        return container_dist
    return Path(__file__).resolve().parents[2] / "kanban" / "web" / "dist"


def _verify_single_sri_entry(
    dist_dir: Path,
    dist_resolved: Path,
    rel_path: object,
    expected_sri: object,
) -> str | None:
    """Validate a single sri-manifest.json entry against on-disk bytes; return error or None."""
    err: str | None = None
    if not isinstance(rel_path, str) or not isinstance(expected_sri, str):
        err = f"Invalid manifest entry ({rel_path!r})"
    elif not expected_sri.startswith("sha384-"):
        err = f"{rel_path}: unsupported SRI algorithm (expected sha384-)"
    else:
        rel_obj = Path(rel_path)
        asset_path = dist_dir / rel_obj
        if rel_obj.is_absolute() or ".." in rel_obj.parts:
            err = f"{rel_path}: path traversal outside dist directory rejected"
        elif asset_path.is_symlink() or not asset_path.is_file():
            err = f"{rel_path}: asset missing or symlink"
        else:
            try:
                resolved_asset = asset_path.resolve()
                if not resolved_asset.is_relative_to(dist_resolved):
                    err = f"{rel_path}: resolved outside {dist_dir}"
                else:
                    asset_bytes = asset_path.read_bytes()
                    actual_b64 = base64.b64encode(hashlib.sha384(asset_bytes).digest()).decode(
                        "ascii"
                    )
                    if not hmac.compare_digest(f"sha384-{actual_b64}", expected_sri):
                        err = f"{rel_path}: SHA-384 digest mismatch"
            except OSError as exc:
                err = f"{rel_path}: failed to read asset ({exc})"
    return err


def _verify_sri_manifest(dist_dir: Path) -> tuple[int, list[str]]:
    """Verify every SHA-384 entry in dist_dir/sri-manifest.json against on-disk bytes."""
    if not dist_dir.is_dir():
        return (0, [f"Frontend dist directory {dist_dir} not found"])

    manifest_path = dist_dir / "sri-manifest.json"
    if manifest_path.is_symlink() or not manifest_path.is_file():
        return (0, [f"SRI manifest {manifest_path} missing or invalid"])

    try:
        manifest_raw = json.loads(manifest_path.read_text(encoding="utf-8"))
    except (OSError, UnicodeDecodeError, json.JSONDecodeError) as exc:
        return (0, [f"Failed to parse {manifest_path}: {exc}"])

    if not isinstance(manifest_raw, dict) or not manifest_raw:
        return (0, [f"SRI manifest {manifest_path} must be a non-empty JSON object"])

    dist_resolved = dist_dir.resolve()
    errors: list[str] = []
    verified_count = 0

    for rel_path, expected_sri in sorted(manifest_raw.items()):
        err = _verify_single_sri_entry(dist_dir, dist_resolved, rel_path, expected_sri)
        if err is not None:
            errors.append(err)
        else:
            verified_count += 1

    return (verified_count, errors)


def _serialize_storage_finding(finding: EphemeralStorageFinding) -> dict[str, str]:
    """Serialize EphemeralStorageFinding to JSON-friendly dict with formatted warning."""
    return {
        "contract_id": finding.contract_id,
        "name": finding.name,
        "resolved_path": finding.resolved_path,
        "mount_point": finding.mount_point,
        "fstype": finding.fstype,
        "reason": finding.reason,
        "warning": finding.format_warning(),
    }


def _check_bundle_sri_stor(
    *,
    web_dist_dir: Path | None,
    strict_storage: bool,
    mounts_text: str | None,
    mountinfo_text: str | None,
) -> tuple[CheckResult, dict[str, Any], tuple[dict[str, str], ...]]:
    """Verify BUNDLE-SRI-STOR static asset SRI hashes and persistent storage mounts."""
    build_info_dict = asdict(get_build_info())
    dist_dir = _resolve_web_dist_dir(web_dist_dir)
    verified_count, sri_errors = _verify_sri_manifest(dist_dir)

    findings = audit_storage_persistence(
        force=True,
        mounts_text=mounts_text,
        mountinfo_text=mountinfo_text,
    )
    serialized_findings = tuple(_serialize_storage_finding(f) for f in findings)

    if sri_errors:
        return (
            CheckResult(
                id="BUNDLE-SRI-STOR",
                status="FAIL",
                detail=f"SRI verification failed: {'; '.join(sri_errors)}",
            ),
            build_info_dict,
            serialized_findings,
        )

    if strict_storage and serialized_findings:
        contract_ids = ", ".join(f["contract_id"] for f in serialized_findings)
        return (
            CheckResult(
                id="BUNDLE-SRI-STOR",
                status="FAIL",
                detail=(
                    f"Verified {verified_count} SRI asset(s), but --strict-storage failed "
                    f"on ephemeral storage finding(s): {contract_ids}"
                ),
            ),
            build_info_dict,
            serialized_findings,
        )

    finding_note = (
        f"; ephemeral storage warnings: {', '.join(f['contract_id'] for f in serialized_findings)}"
        if serialized_findings
        else "; storage persistence clean"
    )
    return (
        CheckResult(
            id="BUNDLE-SRI-STOR",
            status="PASS",
            detail=f"Verified {verified_count} SRI asset(s) under {dist_dir}{finding_note}",
        ),
        build_info_dict,
        serialized_findings,
    )


def _check_lemma_dag_proven() -> CheckResult:
    """Verify LEMMA-DAG-PROVEN canonical QF_BV proofs, mutation canaries, and DRT."""
    from kanban.security.lemmas.catalog import build_canonical_lemma_dag  # noqa: PLC0415
    from kanban.security.lemmas.drt import DEFAULT_DRT_SEED, run_drt_suite  # noqa: PLC0415
    from kanban.security.lemmas.prover import FiniteDomainProver  # noqa: PLC0415

    try:
        dag = build_canonical_lemma_dag()
        report = dag.prove_all(prover=FiniteDomainProver(permutations=4), verify_canaries=True)
        drt = run_drt_suite(dag, seed=DEFAULT_DRT_SEED, samples_per_lemma=64)
    except Exception as exc:  # noqa: BLE001
        return CheckResult(
            id="LEMMA-DAG-PROVEN",
            status="FAIL",
            detail=f"Security lemma verification raised error: {exc}",
        )

    total = len(report.results)
    proven = report.summary_counts.get("PROVEN", 0)
    mismatches = sum(1 for item in drt.results if not item.passed)
    if not report.all_proven or not drt.all_passed:
        return CheckResult(
            id="LEMMA-DAG-PROVEN",
            status="FAIL",
            detail=(
                f"Lemma DAG failed verification: {proven}/{total} PROVEN, "
                f"DRT mismatches={mismatches}, root={report.catalog_merkle_root[:12]}"
            ),
        )
    return CheckResult(
        id="LEMMA-DAG-PROVEN",
        status="PASS",
        detail=(
            f"Verified {proven}/{total} canonical lemmas PROVEN and "
            f"{drt.total_samples_checked} DRT samples (0 mismatches, "
            f"root={report.catalog_merkle_root[:12]})"
        ),
    )


def run_install_verification(  # noqa: PLR0913
    *,
    mode: Literal["auto", "standalone", "slim"] = "auto",
    strict_storage: bool = False,
    proc_root: Path | None = None,
    keyring_path: Path | None = None,
    web_dist_dir: Path | None = None,
    db_url: str | None = None,
    pg_snapshot: PgAuditSnapshot | None = None,
    euid: int | None = None,
    mounts_text: str | None = None,
    mountinfo_text: str | None = None,
) -> VerifyInstallReport:
    """Execute all 6 post-deployment runtime security, RLS, keyring, SRI, and lemma checks."""
    effective_uid = _effective_euid() if euid is None else euid
    effective_mode = resolve_install_mode(mode, euid=effective_uid)
    effective_proc = _DEFAULT_PROC_ROOT if proc_root is None else proc_root

    snapshot: PgAuditSnapshot | None = pg_snapshot
    db_error: str | None = None
    if snapshot is None:
        resolved_dsn = db_url or _resolve_db_url(
            mode=effective_mode,
            euid=effective_uid,
            keyring_path=keyring_path,
        )
        if not resolved_dsn:
            db_error = "No PostgreSQL DSN resolved from environment or standalone socket"
        else:
            try:
                snapshot = _load_pg_snapshot_sync(resolved_dsn)
            except Exception as exc:  # noqa: BLE001
                safe_dsn = redact_database_url(resolved_dsn)
                db_error = f"PostgreSQL audit query failed ({safe_dsn}): {exc}"

    c1 = _check_proc_uid_65532(
        mode=effective_mode,
        euid=effective_uid,
        proc_root=effective_proc,
    )
    c2 = _check_keyring_0600(
        mode=effective_mode,
        euid=effective_uid,
        keyring_path=keyring_path,
    )
    c3 = _check_pg_force_rls(
        mode=effective_mode,
        snapshot=snapshot,
        db_error=db_error,
    )
    c4 = _check_net_zero_tcp_pg(
        mode=effective_mode,
        proc_root=effective_proc,
        snapshot=snapshot,
        db_error=db_error,
    )
    c5, build_info, storage_findings = _check_bundle_sri_stor(
        web_dist_dir=web_dist_dir,
        strict_storage=strict_storage,
        mounts_text=mounts_text,
        mountinfo_text=mountinfo_text,
    )
    c6 = _check_lemma_dag_proven()

    checks: Sequence[CheckResult] = (c1, c2, c3, c4, c5, c6)
    passed = all(chk.status != "FAIL" for chk in checks)
    return VerifyInstallReport(
        mode=effective_mode,
        strict_storage=strict_storage,
        passed=passed,
        exit_code=0 if passed else 1,
        checks=tuple(checks),
        build_info=build_info,
        storage_findings=storage_findings,
    )
