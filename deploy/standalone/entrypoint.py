"""Standalone single-container entrypoint for embedded PostgreSQL and Uvicorn.

Initializes an embedded PostgreSQL 16 instance accessible strictly via Unix domain
sockets, applies migrations under a dedicated migration role, drops privileges to
UID 65532 to run Uvicorn, and coordinates graceful shutdown under tini.
"""

from __future__ import annotations

import base64
import contextlib
import hashlib
import hmac
import io
import json
import os
import pwd
import secrets
import shutil
import signal
import socket
import stat
import struct
import subprocess
import sys
import tempfile
import threading
import time
from concurrent.futures import ThreadPoolExecutor
from datetime import UTC, datetime
from pathlib import Path
from typing import TYPE_CHECKING, Any
from urllib.parse import quote

from deploy.standalone.keyring import (
    Keyring,
    KeyringError,
    compute_scram_sha256_verifier,
    load_or_create_keyring,
)
from deploy.standalone.pg_config import (
    configure_postgres,
    generate_role_passwords_sql,
)
from deploy.standalone.storage_probe import (
    DEFAULT_STATUS_PATH,
    emit_ephemeral_warning,
    probe,
    write_standalone_status,
)
from kanban.ops.backup_crypto import KeySource, PassphraseKeySource, RawKeySource
from kanban.ops.backup_service import (
    RestoreError,
    _restore_attachments,
    _restore_secrets,
    _unpack_archive_for_restore,
    create_backup,
    restore_backup,
)

if TYPE_CHECKING:
    from collections.abc import Sequence

# Binary paths
BIN_SETPRIV: str = "/usr/bin/setpriv"
BIN_INITDB: str = "/usr/lib/postgresql/16/bin/initdb"
BIN_PG_CTL: str = "/usr/lib/postgresql/16/bin/pg_ctl"
BIN_PG_ISREADY: str = "/usr/lib/postgresql/16/bin/pg_isready"
BIN_PSQL: str = "/usr/lib/postgresql/16/bin/psql"
BIN_ALEMBIC: str = "/opt/kanban/.venv/bin/alembic"
BIN_UVICORN: str = "/opt/kanban/.venv/bin/uvicorn"

DEFAULT_PGDATA: Path = Path("/var/lib/kanban/data/pgdata")
DEFAULT_RUN_DIR: str = "/run/postgresql"
DEFAULT_ALEMBIC_INI: Path = Path("/opt/kanban/alembic.ini")

PG_CHECK_INTERVAL_SEC: float = 2.0
SHUTDOWN_TIMEOUT_SEC: float = 10.0

START_TIME: float = time.monotonic()


def log_phase(phase: str, message: str, *, level: str = "INFO") -> None:
    """Log a phase transition with monotonic elapsed milliseconds."""
    elapsed_ms = int((time.monotonic() - START_TIME) * 1000)
    icon = (
        "⛔"
        if level.upper() == "WARNING"
        else ("❌" if level.upper() in ("ERROR", "CRITICAL") else "👍")
    )
    sys.stdout.write(f"{icon} [kanban-standalone] [{elapsed_ms:05d}ms] {phase}: {message}\n")
    sys.stdout.flush()


def run_as_postgres(
    cmd: list[str],
    *,
    timeout: float = 30.0,
    check: bool = True,
    env: dict[str, str] | None = None,
    input_data: str | None = None,
) -> subprocess.CompletedProcess[str]:
    """Execute a command as OS user 'postgres' via setpriv."""
    full_cmd = [
        BIN_SETPRIV,
        "--reuid=postgres",
        "--regid=postgres",
        "--init-groups",
        "--inh-caps=-all",
        "--no-new-privs",
        "--",
        *cmd,
    ]
    return subprocess.run(  # noqa: S603
        full_cmd,
        input=input_data,
        capture_output=True,
        text=True,
        timeout=timeout,
        check=check,
        env=env,
    )


def run_as_postgres_bytes(
    cmd: list[str],
    *,
    timeout: float = 60.0,
    check: bool = True,
    env: dict[str, str] | None = None,
) -> subprocess.CompletedProcess[bytes]:
    """Execute a command as OS user 'postgres' via setpriv returning binary stdout."""
    full_cmd = [
        BIN_SETPRIV,
        "--reuid=postgres",
        "--regid=postgres",
        "--init-groups",
        "--inh-caps=-all",
        "--no-new-privs",
        "--",
        *cmd,
    ]
    return subprocess.run(  # noqa: S603
        full_cmd,
        capture_output=True,
        timeout=timeout,
        check=check,
        env=env,
    )


def initialize_cluster(pgdata: Path) -> None:
    """Initialize a new PostgreSQL database cluster if PG_VERSION is absent."""
    if (pgdata / "PG_VERSION").is_file():
        log_phase("initdb", "existing cluster detected, skipping initdb")
        return

    log_phase("initdb", "initializing new database cluster")
    pgdata.mkdir(parents=True, exist_ok=True)
    cmd = [
        BIN_INITDB,
        "-D",
        str(pgdata),
        "--encoding=UTF8",
        "--locale=C.UTF-8",
        "--auth-local=peer",
        "--auth-host=reject",
        "--username=postgres",
    ]
    try:
        run_as_postgres(cmd, timeout=60.0)
    except subprocess.CalledProcessError as exc:
        sys.stderr.write(f"❌ INITDB_FAILED: {exc.stderr}\n")
        raise


def start_postgres(pgdata: Path, run_dir: str = DEFAULT_RUN_DIR) -> None:
    """Start PostgreSQL and wait for socket readiness."""
    log_phase("pg_start", "starting embedded PostgreSQL")
    cmd = [
        BIN_PG_CTL,
        "-D",
        str(pgdata),
        "-l",
        str(pgdata / "postgresql.log"),
        "-w",
        "-t",
        "10",
        "start",
        "-o",
        f"-c config_file={pgdata}/postgresql.conf",
    ]
    run_as_postgres(cmd, timeout=30.0)

    # Poll pg_isready until available or 10s deadline
    deadline = time.monotonic() + 10.0
    isready_cmd = [BIN_PG_ISREADY, "-h", run_dir]
    ready = False

    while time.monotonic() < deadline:
        res = run_as_postgres(isready_cmd, timeout=2.0, check=False)
        if res.returncode == 0:
            ready = True
            break
        time.sleep(0.05)

    if not ready:
        sys.stderr.write("❌ PG_START_TIMEOUT: postgres failed to start within 10s\n")
        stop_postgres(pgdata, mode="immediate")
        sys.exit(70)

    log_phase("pg_start", f"PostgreSQL is ready on {run_dir}")


def stop_postgres(pgdata: Path, mode: str = "fast") -> None:
    """Stop PostgreSQL via pg_ctl."""
    log_phase("pg_stop", f"stopping PostgreSQL (mode={mode})")
    cmd = [BIN_PG_CTL, "-D", str(pgdata), "stop", "-m", mode, "-t", "10"]
    run_as_postgres(cmd, timeout=15.0, check=False)


def run_psql_script(sql: str, dbname: str = "postgres", run_dir: str = DEFAULT_RUN_DIR) -> None:
    """Execute SQL commands via psql as postgres user."""
    cmd = [
        BIN_PSQL,
        "-h",
        run_dir,
        "-U",
        "postgres",
        "-v",
        "ON_ERROR_STOP=1",
        "-d",
        dbname,
        "-c",
        sql,
    ]
    run_as_postgres(cmd, timeout=30.0)


def bootstrap_database(
    run_dir: str = DEFAULT_RUN_DIR,
    keyring: Keyring | None = None,
) -> None:
    """Create roles, database, and extensions idempotently."""
    log_phase("bootstrap_sql", "creating roles and kanban database")

    # 1. Create roles if missing
    role_sql = """
    DO $$
    BEGIN
      IF NOT EXISTS (SELECT 1 FROM pg_roles WHERE rolname = 'kanban_migrator') THEN
        CREATE ROLE kanban_migrator LOGIN;
      END IF;
      IF NOT EXISTS (SELECT 1 FROM pg_roles WHERE rolname = 'kanban_app') THEN
        CREATE ROLE kanban_app LOGIN;
      END IF;
      IF NOT EXISTS (SELECT 1 FROM pg_roles WHERE rolname = 'app_rls_reader') THEN
        CREATE ROLE app_rls_reader LOGIN;
      END IF;
      IF NOT EXISTS (SELECT 1 FROM pg_roles WHERE rolname = 'kanban_relay') THEN
        CREATE ROLE kanban_relay LOGIN;
      END IF;
      IF NOT EXISTS (SELECT 1 FROM pg_roles WHERE rolname = 'kanban_agent_runtime') THEN
        CREATE ROLE kanban_agent_runtime LOGIN;
      END IF;
      IF NOT EXISTS (SELECT 1 FROM pg_roles WHERE rolname = 'kb_infra_owner') THEN
        CREATE ROLE kb_infra_owner NOLOGIN NOINHERIT NOBYPASSRLS;
      END IF;
    END
    $$;
    ALTER ROLE kanban_migrator NOSUPERUSER NOCREATEDB CREATEROLE NOREPLICATION BYPASSRLS;
    ALTER ROLE kanban_app      NOSUPERUSER NOCREATEDB NOCREATEROLE NOREPLICATION NOBYPASSRLS;
    ALTER ROLE app_rls_reader  NOSUPERUSER NOCREATEDB NOCREATEROLE NOREPLICATION NOBYPASSRLS;
    ALTER ROLE app_rls_reader  SET default_transaction_read_only = on;
    ALTER ROLE kanban_relay    NOSUPERUSER NOCREATEDB NOCREATEROLE NOREPLICATION NOBYPASSRLS;
    ALTER ROLE kanban_agent_runtime
        NOSUPERUSER NOCREATEDB NOCREATEROLE NOREPLICATION NOBYPASSRLS NOINHERIT;
    ALTER ROLE kanban_agent_runtime SET default_transaction_read_only = on;
    ALTER ROLE kb_infra_owner  NOSUPERUSER NOCREATEDB NOCREATEROLE NOREPLICATION NOBYPASSRLS;
    GRANT kb_infra_owner TO kanban_migrator WITH ADMIN OPTION, INHERIT TRUE, SET TRUE;
    GRANT USAGE, CREATE ON SCHEMA public TO kb_infra_owner;
    """
    run_psql_script(role_sql, dbname="postgres", run_dir=run_dir)

    # 2. Apply role passwords if keyring is provided
    if keyring is not None:
        app_scram = compute_scram_sha256_verifier(keyring.kanban_app_password_str)
        mig_scram = compute_scram_sha256_verifier(keyring.kanban_migrator_password_str)
        pw_sql = generate_role_passwords_sql(app_scram, mig_scram)
        run_psql_script(pw_sql, dbname="postgres", run_dir=run_dir)

    # 3. Create database kanban if missing
    db_check = run_as_postgres(
        [
            BIN_PSQL,
            "-h",
            run_dir,
            "-U",
            "postgres",
            "-tAc",
            "SELECT 1 FROM pg_database WHERE datname = 'kanban'",
            "postgres",
        ],
        timeout=10.0,
    )
    if "1" not in db_check.stdout:
        run_psql_script(
            "CREATE DATABASE kanban OWNER kanban_migrator ENCODING 'UTF8' TEMPLATE template0;",
            dbname="postgres",
            run_dir=run_dir,
        )

    # 3. Create extensions and enable migrator login on kanban db
    ext_sql = """
    CREATE EXTENSION IF NOT EXISTS pgcrypto;
    CREATE EXTENSION IF NOT EXISTS ltree;
    CREATE EXTENSION IF NOT EXISTS pg_trgm;
    CREATE EXTENSION IF NOT EXISTS btree_gist;
    CREATE EXTENSION IF NOT EXISTS vector;
    REVOKE CREATE ON SCHEMA public FROM PUBLIC;
    GRANT USAGE, CREATE ON SCHEMA public TO kanban_migrator WITH GRANT OPTION;
    GRANT USAGE, CREATE ON SCHEMA public TO kb_infra_owner;
    GRANT USAGE ON SCHEMA public TO kanban_app, app_rls_reader, kanban_relay, kanban_agent_runtime;
    GRANT CREATE, TEMPORARY ON DATABASE kanban TO kanban_migrator;
    GRANT CONNECT ON DATABASE kanban TO kanban_relay, kanban_agent_runtime;
    ALTER ROLE kanban_migrator LOGIN;
    DO $$
    DECLARE
        v_fn RECORD;
    BEGIN
        FOR v_fn IN
            SELECT
                n.nspname AS schema_name,
                p.proname AS func_name,
                pg_get_function_identity_arguments(p.oid) AS ident_args
            FROM pg_proc p
            JOIN pg_namespace n ON n.oid = p.pronamespace
            WHERE n.nspname IN ('public', 'kb_auth', 'kb_infra')
              AND pg_get_userbyid(p.proowner) = 'postgres'
              AND NOT EXISTS (
                  SELECT 1 FROM pg_depend d
                  WHERE d.objid = p.oid AND d.deptype = 'e'
              )
        LOOP
            EXECUTE format(
                'ALTER FUNCTION %I.%I(%s) OWNER TO kanban_migrator',
                v_fn.schema_name,
                v_fn.func_name,
                v_fn.ident_args
            );
        END LOOP;
    END $$;
    """
    run_psql_script(ext_sql, dbname="kanban", run_dir=run_dir)
    log_phase("bootstrap_sql", "roles, database, and extensions initialized")


def run_migrations(
    pgdata: Path,
    alembic_ini: Path,
    run_dir: str = DEFAULT_RUN_DIR,
) -> None:
    """Run Alembic migrations under kanban_migrator and revoke login privilege afterwards."""
    if not alembic_ini.is_file():
        log_phase("migrations", "MIGRATIONS_SKIPPED_NO_ALEMBIC_INI")
        return

    log_phase("migrations", "running alembic upgrade head")
    migrator_dsn = f"postgresql+asyncpg://kanban_migrator@/kanban?host={run_dir}"
    mig_env = {
        "PATH": "/opt/kanban/.venv/bin:/usr/local/bin:/usr/bin:/bin",
        "DATABASE_URL": migrator_dsn,
        "KANBAN_MIGRATOR_DATABASE_URL": migrator_dsn,
        "LANG": "C.UTF-8",
    }
    cmd = [BIN_ALEMBIC, "-c", str(alembic_ini), "upgrade", "head"]

    res = run_as_postgres(cmd, timeout=120.0, check=False, env=mig_env)
    if res.returncode != 0:
        sys.stderr.write(f"❌ MIGRATION_FAILED: {res.stderr}\n")
        stop_postgres(pgdata, mode="fast")
        sys.exit(70)

    log_phase("migrations", "schema migrations applied successfully")

    seed_python = str(Path(BIN_ALEMBIC).with_name("python"))
    seed_res = run_as_postgres(
        [seed_python, "-m", "database.seeds.achievement_catalog"],
        timeout=30.0,
        check=False,
        env=mig_env,
    )
    if seed_res.returncode == 0:
        log_phase("migrations", "meatloaf achievement catalog seeded")
    else:
        log_phase("migrations", f"Warning: achievement seed returned {seed_res.returncode}")

    # Ensure column-level SELECT (principal_id, username) + RLS policy for kanban_app,
    # grant SELECT on alembic_version for pg_dump backups,
    # then drop LOGIN privilege on kanban_migrator.
    post_mig_sql = """
    GRANT SELECT (principal_id, username) ON TABLE local_admin_credentials TO kanban_app;
    DO $$
    BEGIN
      IF NOT EXISTS (
        SELECT 1 FROM pg_policies
        WHERE schemaname = 'public'
          AND tablename = 'local_admin_credentials'
          AND policyname = 'kanban_app_select_own_local_admin'
      ) THEN
        CREATE POLICY kanban_app_select_own_local_admin ON local_admin_credentials
          FOR SELECT TO kanban_app
          USING (principal_id = ANY (app_effective_principal_set()));
      END IF;
    END
    $$;
    DO $$
    BEGIN
      IF EXISTS (
        SELECT 1 FROM information_schema.tables
        WHERE table_schema = 'public' AND table_name = 'alembic_version'
      ) THEN
        GRANT SELECT ON TABLE alembic_version TO kanban_app, app_rls_reader;
      END IF;
    END
    $$;
    """
    run_psql_script(post_mig_sql, dbname="kanban", run_dir=run_dir)
    run_psql_script("ALTER ROLE kanban_migrator NOLOGIN;", dbname="kanban", run_dir=run_dir)
    log_phase("migrations", "privilege dropped: kanban_migrator set to NOLOGIN")


def ensure_backup_grants(run_dir: str = DEFAULT_RUN_DIR) -> None:
    """Ensure kanban_app has SELECT on alembic_version so pg_dump succeeds."""
    grant_sql = """
    DO $$
    BEGIN
      IF EXISTS (
        SELECT 1 FROM information_schema.tables
        WHERE table_schema = 'public' AND table_name = 'alembic_version'
      ) THEN
        GRANT SELECT ON TABLE alembic_version TO kanban_app, app_rls_reader;
      END IF;
    END
    $$;
    """
    try:
        run_psql_script(grant_sql, dbname="kanban", run_dir=run_dir)
        log_phase("backup_grants", "granted SELECT on alembic_version to kanban_app")
    except Exception as exc:  # noqa: BLE001
        log_phase("backup_grants", f"Warning: grant SELECT on alembic_version failed: {exc}")


def generate_ephemeral_relay_password() -> str:
    """Mint an ephemeral per-boot 256-bit CSPRNG password for kanban_relay."""
    return base64.urlsafe_b64encode(os.urandom(32)).decode("ascii").rstrip("=")


def ensure_relay_pg_hba(pgdata: Path) -> bool:
    """Ensure pg_hba.conf permits local scram-sha-256 auth for kanban_relay on upgrade."""
    hba_conf = pgdata / "pg_hba.conf"
    if not hba_conf.is_file():
        return False
    existing = hba_conf.read_text(encoding="utf-8")
    if "kanban_relay" in existing:
        return False
    relay_line = "local  kanban  kanban_relay                     scram-sha-256"
    lines = existing.splitlines()
    insert_idx: int | None = None
    for idx, line in enumerate(lines):
        stripped = line.strip()
        if not stripped or stripped.startswith("#"):
            continue
        if "kanban_app" in stripped:
            insert_idx = idx + 1
            break
    if insert_idx is None:
        for idx, line in enumerate(lines):
            stripped = line.strip()
            if stripped and not stripped.startswith("#") and stripped.endswith("reject"):
                insert_idx = idx
                break
    if insert_idx is None:
        lines.append(relay_line)
    else:
        lines.insert(insert_idx, relay_line)
    hba_conf.write_text("\n".join(lines) + "\n", encoding="utf-8")
    log_phase("pg_hba", "updated pg_hba.conf to include kanban_relay scram-sha-256")
    return True


def ensure_relay_role_and_grants(
    run_dir: str = DEFAULT_RUN_DIR,
    *,
    relay_password: str | None = None,
) -> None:
    """Idempotently provision least-privilege kanban_relay role, password, and RPC grants."""
    pw_clause = (
        f" PASSWORD '{compute_scram_sha256_verifier(relay_password)}'" if relay_password else ""
    )
    alter_sql = (
        "ALTER ROLE kanban_relay LOGIN NOSUPERUSER NOCREATEDB NOCREATEROLE "
        f"NOREPLICATION NOBYPASSRLS{pw_clause};\n"
    )
    relay_sql = (
        "DO $$\n"
        "BEGIN\n"
        "  IF NOT EXISTS (SELECT 1 FROM pg_roles WHERE rolname = 'kanban_relay') THEN\n"
        "    CREATE ROLE kanban_relay LOGIN;\n"
        "  END IF;\n"
        "END\n"
        "$$;\n"
        "GRANT USAGE ON SCHEMA public TO kanban_relay;\n"
        "GRANT CONNECT ON DATABASE kanban TO kanban_relay;\n"
        "DO $$\n"
        "BEGIN\n"
        "  IF to_regprocedure('public.claim_outbox_batch(integer, timestamp with time zone)') "
        "IS NOT NULL THEN\n"
        "    GRANT EXECUTE ON FUNCTION "
        "public.claim_outbox_batch(integer, timestamp with time zone) TO kanban_relay;\n"
        "  END IF;\n"
        "  IF to_regprocedure('public.mark_outbox_published(uuid[], timestamp with time zone)') "
        "IS NOT NULL THEN\n"
        "    GRANT EXECUTE ON FUNCTION "
        "public.mark_outbox_published(uuid[], timestamp with time zone) TO kanban_relay;\n"
        "  END IF;\n"
        "  IF to_regprocedure("
        "'public.mark_outbox_failed(uuid, text, integer, timestamp with time zone)') "
        "IS NOT NULL THEN\n"
        "    GRANT EXECUTE ON FUNCTION "
        "public.mark_outbox_failed(uuid, text, integer, timestamp with time zone) "
        "TO kanban_relay;\n"
        "  END IF;\n"
        "  IF to_regprocedure('public.get_outbox_diagnostics_stats(uuid)') IS NOT NULL THEN\n"
        "    GRANT EXECUTE ON FUNCTION public.get_outbox_diagnostics_stats(uuid) "
        "TO kanban_relay;\n"
        "  END IF;\n"
        "END\n"
        "$$;\n"
    )
    try:
        run_psql_script(relay_sql, dbname="kanban", run_dir=run_dir)
        run_psql_script(alter_sql, dbname="kanban", run_dir=run_dir)
        log_phase("relay_role", "ensured least-privilege kanban_relay role and RPC grants")
    except Exception as exc:  # noqa: BLE001
        log_phase("relay_role", f"Warning: ensure_relay_role_and_grants failed: {exc}")


def generate_ephemeral_agent_runtime_password() -> str:
    """Mint an ephemeral per-boot 256-bit CSPRNG password for kanban_agent_runtime."""
    return base64.urlsafe_b64encode(os.urandom(32)).decode("ascii").rstrip("=")


def _find_pg_hba_insert_index(lines: list[str], target_role: str) -> tuple[bool, int | None]:
    """Return (already_present, insert_index) for a local kanban scram-sha-256 rule."""
    min_rule_tokens = 4
    min_anchor_tokens = 3
    insert_idx: int | None = None
    reject_idx: int | None = None
    for idx, line in enumerate(lines):
        stripped = line.strip()
        if not stripped or stripped.startswith("#"):
            continue
        tokens = stripped.split()
        if (
            len(tokens) >= min_rule_tokens
            and tokens[0] == "local"
            and tokens[1] == "kanban"
            and tokens[2] == target_role
            and tokens[3] == "scram-sha-256"
        ):
            return True, None
        if len(tokens) >= min_anchor_tokens and tokens[0] == "local":
            if tokens[2] in ("kanban_relay", "kanban_app"):
                insert_idx = idx + 1
            elif reject_idx is None and stripped.endswith("reject"):
                reject_idx = idx
    return False, insert_idx if insert_idx is not None else reject_idx


def ensure_agent_runtime_pg_hba(pgdata: Path) -> bool:
    """Ensure pg_hba.conf permits local scram-sha-256 auth for kanban_agent_runtime."""
    hba_conf = pgdata / "pg_hba.conf"
    if not hba_conf.is_file():
        return False
    lines = hba_conf.read_text(encoding="utf-8").splitlines()
    present, insert_idx = _find_pg_hba_insert_index(lines, "kanban_agent_runtime")
    if present:
        return False

    agent_rt_line = "local  kanban  kanban_agent_runtime             scram-sha-256"
    if insert_idx is None:
        lines.append(agent_rt_line)
    else:
        lines.insert(insert_idx, agent_rt_line)
    hba_conf.write_text("\n".join(lines) + "\n", encoding="utf-8")
    log_phase("pg_hba", "updated pg_hba.conf to include kanban_agent_runtime scram-sha-256")
    return True


def ensure_agent_runtime_role_and_grants(
    run_dir: str = DEFAULT_RUN_DIR,
    *,
    agent_runtime_password: str | None = None,
) -> None:
    """Idempotently provision least-privilege kanban_agent_runtime role, password, and grants."""
    pw_clause = (
        f" PASSWORD '{compute_scram_sha256_verifier(agent_runtime_password)}'"
        if agent_runtime_password
        else ""
    )
    alter_sql = (
        "ALTER ROLE kanban_agent_runtime LOGIN NOINHERIT NOSUPERUSER NOCREATEDB NOCREATEROLE "
        f"NOREPLICATION NOBYPASSRLS{pw_clause};\n"
        "ALTER ROLE kanban_agent_runtime SET default_transaction_read_only = on;\n"
    )
    agent_rt_sql = (
        "DO $$\n"
        "BEGIN\n"
        "  IF NOT EXISTS (SELECT 1 FROM pg_roles WHERE rolname = 'kanban_agent_runtime') THEN\n"
        "    CREATE ROLE kanban_agent_runtime LOGIN NOINHERIT;\n"
        "  END IF;\n"
        "END\n"
        "$$;\n"
        "GRANT USAGE ON SCHEMA public TO kanban_agent_runtime;\n"
        "GRANT CONNECT ON DATABASE kanban TO kanban_agent_runtime;\n"
        "DO $$\n"
        "BEGIN\n"
        "  IF to_regclass('public.ai_provider_configs') IS NOT NULL THEN\n"
        "    REVOKE ALL ON TABLE public.ai_provider_configs FROM kanban_agent_runtime;\n"
        "  END IF;\n"
        "  IF to_regprocedure('public.ai_provider_secret(uuid)') IS NOT NULL THEN\n"
        "    GRANT EXECUTE ON FUNCTION public.ai_provider_secret(uuid) "
        "TO kanban_agent_runtime;\n"
        "  END IF;\n"
        "END\n"
        "$$;\n"
    )
    try:
        run_psql_script(agent_rt_sql, dbname="kanban", run_dir=run_dir)
        run_psql_script(alter_sql, dbname="kanban", run_dir=run_dir)
        log_phase(
            "agent_runtime_role",
            "ensured least-privilege kanban_agent_runtime role and secret RPC grants",
        )
    except Exception as exc:
        log_phase(
            "agent_runtime_role",
            f"ensure_agent_runtime_role_and_grants failed: {exc}",
            level="ERROR",
        )
        raise


MAX_OPS_PAYLOAD_SIZE: int = 1_048_576
OPS_SOCKET_TIMEOUT_SEC: float = 30.0
OPS_MAX_WORKERS: int = 4
OPS_SOCKET_MODE: int = 0o660
_UNTRUSTED_RPC_PATH_KEYS: frozenset[str] = frozenset(
    {"backup_dir", "keyring_path", "attachments_dir"}
)
_ENV_LOCK = threading.Lock()
RESTORE_STAGE_CHUNK_BYTES: int = 65_536
STALE_STAGING_MAX_AGE_SECONDS: float = 3600.0


def _resolve_pg_staging_dir() -> Path:
    """Resolve disk-backed staging root on persistent volume, falling back to tempdir."""
    from kanban.storage_contracts import (  # noqa: PLC0415
        BACKUPS_DIR_ENV_VARS,
        CANONICAL_BACKUPS_DIR,
        DATA_DIR_ENV_VARS,
        resolve_backups_dir,
    )

    has_env = any(
        os.environ.get(name, "").strip() for name in (*DATA_DIR_ENV_VARS, *BACKUPS_DIR_ENV_VARS)
    )
    if has_env or CANONICAL_BACKUPS_DIR.is_dir():
        try:
            candidate = resolve_backups_dir()
            if has_env and not candidate.exists() and not candidate.is_symlink():
                candidate.mkdir(parents=True, exist_ok=True)
            if (
                not candidate.is_symlink()
                and candidate.is_dir()
                and os.access(candidate, os.W_OK | os.X_OK)
            ):
                return candidate
        except OSError:
            pass
    return Path(tempfile.gettempdir())


def _sweep_stale_root(
    root: Path,
    prefixes: tuple[str, ...],
    now: float,
    max_age_seconds: float,
) -> int:
    """Remove stale staging directories matching prefixes inside a single root."""
    if root.is_symlink() or not root.is_dir():
        return 0
    try:
        entries = list(root.iterdir())
    except OSError:
        return 0
    removed = 0
    for entry in entries:
        if not entry.name.startswith(prefixes) or entry.is_symlink() or not entry.is_dir():
            continue
        try:
            if (now - entry.stat().st_mtime) >= max_age_seconds:
                shutil.rmtree(entry, ignore_errors=True)
                if not entry.exists():
                    removed += 1
        except OSError:
            continue
    return removed


def sweep_stale_staging_dirs(
    staging_dirs: Sequence[Path] | None = None,
    *,
    max_age_seconds: float = STALE_STAGING_MAX_AGE_SECONDS,
) -> int:
    """Sweep stale kb_pg_restore_*, kb_restore_root_*, kb_verify_*, and kb_restore_* dirs."""
    if staging_dirs is not None:
        roots = list(staging_dirs)
    else:
        pg_root = _resolve_pg_staging_dir()
        roots = [pg_root, pg_root / ".staging", Path(tempfile.gettempdir())]
    now = time.time()
    removed = 0
    seen_roots: set[Path] = set()
    prefixes = ("kb_pg_restore_", "kb_restore_root_", "kb_verify_", "kb_restore_")
    for root in roots:
        if root in seen_roots:
            continue
        seen_roots.add(root)
        removed += _sweep_stale_root(root, prefixes, now, max_age_seconds)
    return removed


def _stage_archive_for_postgres(archive_path: Path) -> tuple[Path, Path]:
    """Copy a validated archive in bounded chunks into a postgres-owned 0o700/0o600 staging dir."""
    try:
        pg_entry = pwd.getpwnam("postgres")
    except KeyError:
        pg_uid: int | None = None
        pg_gid: int | None = None
    else:
        pg_uid = pg_entry.pw_uid
        pg_gid = pg_entry.pw_gid
    staging_root = _resolve_pg_staging_dir()
    with contextlib.suppress(Exception):
        sweep_stale_staging_dirs([staging_root])
    staged_dir = Path(tempfile.mkdtemp(prefix="kb_pg_restore_", dir=str(staging_root)))
    staged_file = staged_dir / "restore_archive.bin"
    try:
        staged_dir.chmod(0o700)
        fd = os.open(
            str(staged_file),
            os.O_WRONLY | os.O_CREAT | os.O_EXCL | getattr(os, "O_NOFOLLOW", 0),
            0o600,
        )
        with os.fdopen(fd, "wb") as dst_handle, archive_path.open("rb") as src_handle:
            shutil.copyfileobj(src_handle, dst_handle, length=RESTORE_STAGE_CHUNK_BYTES)
        staged_file.chmod(0o600)
        if pg_uid is not None and pg_gid is not None:
            os.chown(staged_file, pg_uid, pg_gid, follow_symlinks=False)
        staged_dir.chmod(0o700)
        if pg_uid is not None and pg_gid is not None:
            os.chown(staged_dir, pg_uid, pg_gid, follow_symlinks=False)
    except Exception:
        staged_file.unlink(missing_ok=True)
        shutil.rmtree(staged_dir, ignore_errors=True)
        raise
    return staged_dir, staged_file


def _resolve_validated_restore_params(
    req: dict[str, Any],
) -> tuple[Path, Path, Path, KeySource]:
    from kanban.storage_contracts import (  # noqa: PLC0415
        resolve_attachments_dir,
        resolve_keyring_path,
    )

    raw_archive = Path(req["archive_path"])
    if raw_archive.is_symlink():
        msg = f"Archive path must not be a symlink: {raw_archive}"
        raise ValueError(msg)
    archive_path = raw_archive.resolve()
    allowed = ("/var/lib/kanban/", "/tmp/")  # noqa: S108
    if not any(str(archive_path).startswith(p) for p in allowed):
        msg = f"Restricted archive path: {archive_path}"
        raise ValueError(msg)
    if not archive_path.is_file():
        msg = f"Archive not found: {archive_path}"
        raise FileNotFoundError(msg)

    # CASCADING CONTRACT [STOR-02, STOR-06]: Always resolve paths server-side.
    keyring_path = resolve_keyring_path()
    attachments_dir = resolve_attachments_dir()
    passphrase = req.get("passphrase")
    raw_key_b64 = req.get("raw_key_b64")
    key_source: KeySource
    if passphrase:
        key_source = PassphraseKeySource(passphrase)
    elif raw_key_b64:
        key_source = RawKeySource(base64.b64decode(raw_key_b64))
    else:
        keyring = load_or_create_keyring(keyring_path)
        key_source = RawKeySource(keyring.master_kek)

    return archive_path, keyring_path, attachments_dir, key_source


def _chown_attachments_tree(attachments_dir: Path) -> None:
    try:
        root_st = os.lstat(attachments_dir)
    except OSError:
        return
    if stat.S_ISLNK(root_st.st_mode) or not stat.S_ISDIR(root_st.st_mode):
        return
    with contextlib.suppress(OSError):
        os.chown(attachments_dir, 65532, 65532, follow_symlinks=False)
    for root_str, dirnames, filenames in os.walk(attachments_dir, followlinks=False):
        root_path = Path(root_str)
        safe_dirs: list[str] = []
        for name in dirnames:
            candidate = root_path / name
            try:
                st = os.lstat(candidate)
            except OSError:
                continue
            if stat.S_ISLNK(st.st_mode) or not stat.S_ISDIR(st.st_mode):
                continue
            safe_dirs.append(name)
            with contextlib.suppress(OSError):
                os.chown(candidate, 65532, 65532, follow_symlinks=False)
        dirnames[:] = safe_dirs
        for name in filenames:
            candidate = root_path / name
            try:
                st = os.lstat(candidate)
            except OSError:
                continue
            if stat.S_ISLNK(st.st_mode):
                continue
            with contextlib.suppress(OSError):
                os.chown(candidate, 65532, 65532, follow_symlinks=False)


def _restore_files_as_root(req: dict[str, Any]) -> tuple[bool, int]:
    """Restore root-owned keyring secrets and 65532-owned attachments in PID-1 (UID 0)."""
    archive_path, keyring_path, attachments_dir, key_source = _resolve_validated_restore_params(req)
    if keyring_path.is_symlink() or keyring_path.parent.is_symlink():
        msg = f"Refusing to restore keyring into symlinked path: {keyring_path}"
        raise RestoreError(msg)
    staging_root = _resolve_pg_staging_dir()
    with tempfile.TemporaryDirectory(
        prefix="kb_restore_root_", dir=str(staging_root)
    ) as tmp_dir_str:
        tmp_dir = Path(tmp_dir_str)
        tmp_dir.chmod(0o700)
        extract_dir, _manifest = _unpack_archive_for_restore(archive_path, key_source, tmp_dir)
        # Restore attachments first so symlink tampering inside attachments_dir fails closed
        # before secrets/keyring.json is modified.
        att_restored = _restore_attachments(extract_dir, attachments_dir)
        secrets_restored = _restore_secrets(extract_dir, keyring_path)
        if secrets_restored and os.geteuid() == 0:
            with contextlib.suppress(OSError):
                if not keyring_path.parent.is_symlink():
                    os.chown(keyring_path.parent, 0, 0, follow_symlinks=False)
                    keyring_path.parent.chmod(0o700)
                if not keyring_path.is_symlink():
                    os.chown(keyring_path, 0, 0, follow_symlinks=False)
                    keyring_path.chmod(0o600)
        _chown_attachments_tree(attachments_dir)
    return secrets_restored, att_restored


def _op_restore_backup(req: dict[str, Any], run_dir: str) -> dict[str, Any]:
    archive_path, keyring_path, attachments_dir, key_source = _resolve_validated_restore_params(req)
    db_only = bool(req.get("_db_only"))
    target_db_url = f"postgresql+asyncpg://postgres@/kanban?host={run_dir}"
    restore_report = restore_backup(
        archive_path=archive_path,
        target_db_url=target_db_url,
        key_source=key_source,
        confirm_overwrite=req.get("confirm_overwrite", True),
        target_keyring_path=None if db_only else keyring_path,
        restore_attachments_dir=None if db_only else attachments_dir,
    )
    if not db_only:
        _chown_attachments_tree(attachments_dir)
    raw_att_restored = getattr(restore_report, "attachments_restored", 0)
    att_restored = raw_att_restored if isinstance(raw_att_restored, int) else 0
    raw_sec_restored = getattr(restore_report, "secrets_restored", False)
    sec_restored = raw_sec_restored if isinstance(raw_sec_restored, bool) else False
    return {
        "status": "ok",
        "report": {
            "workspaces_verified": restore_report.workspaces_verified,
            "links_audited": restore_report.links_audited,
            "attachments_restored": att_restored,
            "secrets_restored": sec_restored,
            "duration_seconds": restore_report.duration_seconds,
        },
    }


def _op_scheduled_backup(req: dict[str, Any], run_dir: str) -> dict[str, Any]:
    from kanban.storage_contracts import (  # noqa: PLC0415
        resolve_attachments_dir,
        resolve_backups_dir,
        resolve_keyring_path,
    )

    # CASCADING CONTRACT [STOR-02, STOR-04, STOR-06]: Always resolve paths server-side.
    backup_dir = resolve_backups_dir()
    backup_dir.mkdir(parents=True, exist_ok=True)
    keyring_path = resolve_keyring_path()
    attachments_dir = resolve_attachments_dir()
    ts = datetime.now(UTC).strftime("%Y%m%dT%H%M%SZ")
    dest = backup_dir / f"kanban-backup-{ts}.kbbak"
    raw_key_b64 = req.get("raw_key_b64")
    backup_key_source: KeySource
    if raw_key_b64:
        backup_key_source = RawKeySource(base64.b64decode(raw_key_b64))
    else:
        keyring = load_or_create_keyring(keyring_path)
        backup_key_source = RawKeySource(keyring.master_kek)
    target_db_url = f"postgresql+asyncpg://postgres@/kanban?host={run_dir}"

    # CASCADING CONTRACT [STOR-02, STOR-04, STOR-06]: Archive attachments, icons & keyring.
    backup_summary = create_backup(
        db_url=target_db_url,
        out_path=dest,
        key_source=backup_key_source,
        include_secrets=True,
        keyring_path=keyring_path,
        attachments_dir=attachments_dir,
    )
    with contextlib.suppress(OSError):
        os.chown(dest, -1, 65532)
        dest.chmod(0o640)
    return {
        "status": "ok",
        "filename": dest.name,
        "size_bytes": backup_summary.size_bytes,
        "duration_seconds": backup_summary.duration_seconds,
    }


def _execute_op_inner(req: dict[str, Any]) -> dict[str, Any]:
    op = req.get("op")
    run_dir = req.get("run_dir", DEFAULT_RUN_DIR)

    if op == "pg_dump_raw":
        dump_bin = shutil.which("pg_dump") or "/usr/lib/postgresql/16/bin/pg_dump"
        cmd = [
            dump_bin,
            "-U",
            "kanban_app",
            "-d",
            "kanban",
            "-h",
            run_dir,
            "--no-password",
            "--format=custom",
            "--enable-row-security",
        ]
        dump_env = dict(os.environ)
        db_password = req.get("db_password")
        if isinstance(db_password, str) and db_password:
            dump_env["PGPASSWORD"] = db_password
        proc = subprocess.run(cmd, capture_output=True, check=True, timeout=120.0, env=dump_env)  # noqa: S603
        return {
            "status": "ok",
            "data_b64": base64.b64encode(proc.stdout).decode("ascii"),
            "size_bytes": len(proc.stdout),
        }

    if op == "restore_backup":
        return _op_restore_backup(req, run_dir)

    if op == "scheduled_backup":
        return _op_scheduled_backup(req, run_dir)

    msg = f"Unknown operation: {op}"
    raise ValueError(msg)


def _parse_ops_payload(raw_payload: str) -> dict[str, Any]:
    if len(raw_payload) > MAX_OPS_PAYLOAD_SIZE:
        msg = f"Ops payload exceeds maximum size of {MAX_OPS_PAYLOAD_SIZE} bytes"
        raise ValueError(msg)
    req = json.loads(raw_payload)
    if not isinstance(req, dict):
        msg = "Ops payload must be a JSON object"
        raise TypeError(msg)
    return req


def execute_privileged_op(req_json_str: str | None = None) -> int:
    """Execute a privileged database operation under OS user 'postgres'."""
    try:
        raw_payload = (
            sys.stdin.read(MAX_OPS_PAYLOAD_SIZE + 1) if req_json_str is None else req_json_str
        )
        req = _parse_ops_payload(raw_payload)
        out = _execute_op_inner(req)
        sys.stdout.write(json.dumps(out) + "\n")
    except Exception as exc:  # noqa: BLE001
        err_out = {
            "status": "error",
            "error_type": type(exc).__name__,
            "message": str(exc),
        }
        sys.stdout.write(json.dumps(err_out) + "\n")
        return 1
    else:
        return 0


class OpsSocketServer:
    """Fixed-op Unix-domain socket RPC listener for privileged operations."""

    def __init__(
        self,
        run_dir: str = DEFAULT_RUN_DIR,
        keyring: Keyring | None = None,
        *,
        auth_token: str | None = None,
        max_workers: int = OPS_MAX_WORKERS,
    ) -> None:
        """Initialize socket server for privileged operations."""
        self.run_dir = run_dir
        self.keyring = keyring
        self.auth_token: str = auth_token if auth_token is not None else secrets.token_urlsafe(32)
        self._max_workers = max(1, max_workers)
        self.sock_path = Path(run_dir) / ".kb_ops.sock"
        self._server_sock: socket.socket | None = None
        self._running = False
        self._thread: threading.Thread | None = None
        self._executor: ThreadPoolExecutor | None = None

    def _bind_and_secure_socket(self, sock: socket.socket) -> None:
        sock.bind(str(self.sock_path))
        sock.listen(10)
        os.chmod(self.sock_path, OPS_SOCKET_MODE)  # noqa: PTH101
        if os.geteuid() == 0:
            os.chown(self.sock_path, 0, 65532, follow_symlinks=False)
        mode = stat.S_IMODE(self.sock_path.lstat().st_mode)
        if mode != OPS_SOCKET_MODE:
            msg = f"Ops socket permissions must be 0660, got {oct(mode)}"
            raise OSError(msg)

    def start(self) -> None:
        """Start listening on the Unix domain socket with strict 0660 ownership."""
        self.sock_path.parent.mkdir(parents=True, exist_ok=True)
        if self.sock_path.is_symlink():
            msg = f"Ops socket path must not be a symlink: {self.sock_path}"
            raise OSError(msg)
        if self.sock_path.exists():
            self.sock_path.unlink(missing_ok=True)
        sock = socket.socket(socket.AF_UNIX, socket.SOCK_STREAM)
        try:
            self._bind_and_secure_socket(sock)
        except Exception:
            with contextlib.suppress(Exception):
                sock.close()
            with contextlib.suppress(OSError):
                if not self.sock_path.is_symlink():
                    self.sock_path.unlink(missing_ok=True)
            raise
        self._server_sock = sock
        self._executor = ThreadPoolExecutor(
            max_workers=self._max_workers,
            thread_name_prefix="kb-ops-worker",
        )
        self._running = True
        self._thread = threading.Thread(target=self._serve, daemon=True, name="kb-ops-rpc")
        self._thread.start()
        log_phase("ops_rpc", f"Ops RPC server listening on {self.sock_path}")

    def stop(self) -> None:
        """Stop the socket listener and bounded worker pool."""
        self._running = False
        if self._server_sock:
            with contextlib.suppress(Exception):
                self._server_sock.close()
        if self._executor is not None:
            with contextlib.suppress(Exception):
                self._executor.shutdown(wait=False, cancel_futures=True)
            self._executor = None
        with contextlib.suppress(OSError):
            if not self.sock_path.is_symlink():
                self.sock_path.unlink(missing_ok=True)

    def _serve(self) -> None:
        while self._running:
            if self._server_sock is None:
                break
            try:
                conn, _ = self._server_sock.accept()
            except OSError:
                break
            executor = self._executor
            if executor is None or not self._running:
                with contextlib.suppress(Exception):
                    conn.close()
                break
            try:
                executor.submit(self._handle_client, conn)
            except RuntimeError:
                with contextlib.suppress(Exception):
                    conn.close()
                break

    def _verify_peer_credentials(self, conn: socket.socket) -> None:
        if not hasattr(socket, "SO_PEERCRED"):
            return
        cred = conn.getsockopt(socket.SOL_SOCKET, socket.SO_PEERCRED, struct.calcsize("3i"))
        _pid, peer_uid, _peer_gid = struct.unpack("3i", cred)
        expected_uid = 65532 if os.geteuid() == 0 else os.geteuid()
        if peer_uid != expected_uid:
            msg = f"Unauthorized ops socket peer UID {peer_uid} (expected {expected_uid})"
            raise PermissionError(msg)

    def _read_bounded_request(self, conn: socket.socket) -> dict[str, Any] | None:
        data = b""
        while not data.endswith(b"\n"):
            if len(data) >= MAX_OPS_PAYLOAD_SIZE:
                msg = f"Ops RPC request exceeds maximum size of {MAX_OPS_PAYLOAD_SIZE} bytes"
                raise ValueError(msg)
            chunk = conn.recv(min(4096, MAX_OPS_PAYLOAD_SIZE - len(data)))
            if not chunk:
                break
            data += chunk
        if not data:
            return None
        req = json.loads(data.decode("utf-8"))
        if not isinstance(req, dict):
            msg = "Ops RPC request must be a JSON object"
            raise TypeError(msg)
        return req

    def _send_error(self, conn: socket.socket, exc: Exception) -> None:
        err_resp = json.dumps(
            {
                "status": "error",
                "error_type": type(exc).__name__,
                "message": str(exc),
            }
        )
        with contextlib.suppress(Exception):
            conn.sendall(err_resp.encode("utf-8") + b"\n")

    def _validate_and_prepare_request(self, req: dict[str, Any]) -> str:
        provided_token = req.pop("auth_token", None)
        if not isinstance(provided_token, str) or not hmac.compare_digest(
            provided_token, self.auth_token
        ):
            msg = "Invalid or missing ops socket authentication token"
            raise PermissionError(msg)

        for bad_key in _UNTRUSTED_RPC_PATH_KEYS:
            if bad_key in req:
                msg = f"Untrusted path parameter not permitted on ops socket: {bad_key}"
                raise ValueError(msg)

        req.pop("_db_only", None)
        req["run_dir"] = self.run_dir
        if self.keyring:
            if "raw_key_b64" not in req and not req.get("passphrase"):
                req["raw_key_b64"] = base64.b64encode(self.keyring.master_kek).decode("ascii")
            if req.get("op") == "pg_dump_raw":
                req["db_password"] = self.keyring.kanban_app_password_str
        return json.dumps(req)

    def _worker_secrets_env(self) -> dict[str, str]:
        secrets_env: dict[str, str] = {}
        if self.keyring is not None:
            kek_b64 = getattr(self.keyring, "master_kek_b64", None)
            pepper_b64 = getattr(self.keyring, "auth_pepper_b64", None)
            if isinstance(kek_b64, str) and kek_b64:
                secrets_env["KB_MASTER_KEK_B64"] = kek_b64
            if isinstance(pepper_b64, str) and pepper_b64:
                secrets_env["KB_AUTH_PEPPER_B64"] = pepper_b64
        return secrets_env

    def _dispatch_as_root(
        self,
        req_obj: dict[str, Any],
        req_json_str: str,
        secrets_env: dict[str, str],
    ) -> str:
        """Dispatch a privileged op from PID 1 root into an unprivileged postgres worker."""
        op_name = req_obj.get("op")
        python_bin = sys.executable or "/opt/kanban/.venv/bin/python3"
        cmd = [
            python_bin,
            "-c",
            (
                "import sys; "
                "from deploy.standalone.entrypoint import execute_privileged_op; "
                "sys.exit(execute_privileged_op())"
            ),
        ]
        pg_payload = req_json_str
        staged_pg_dir: Path | None = None
        staged_pg_archive: Path | None = None
        try:
            if op_name == "restore_backup":
                archive_path, _keyring_path, _attachments_dir, _key_source = (
                    _resolve_validated_restore_params(req_obj)
                )
                staged_pg_dir, staged_pg_archive = _stage_archive_for_postgres(archive_path)
                pg_req = dict(req_obj)
                pg_req["archive_path"] = str(staged_pg_archive)
                pg_req["_db_only"] = True
                pg_payload = json.dumps(pg_req)

            worker_env = dict(os.environ)
            worker_env.update(secrets_env)
            proc = run_as_postgres(
                cmd,
                timeout=300.0,
                check=False,
                env=worker_env,
                input_data=pg_payload,
            )
        finally:
            if staged_pg_archive is not None:
                staged_pg_archive.unlink(missing_ok=True)
            if staged_pg_dir is not None:
                shutil.rmtree(staged_pg_dir, ignore_errors=True)

        raw_stdout: str | bytes = proc.stdout or ""
        out_text = (
            raw_stdout.decode("utf-8", errors="replace").strip()
            if isinstance(raw_stdout, bytes)
            else raw_stdout.strip()
        )
        if not out_text:
            raw_stderr: str | bytes = proc.stderr or ""
            err_msg = (
                raw_stderr.decode("utf-8", errors="replace").strip()
                if isinstance(raw_stderr, bytes)
                else str(raw_stderr).strip()
            ) or "Empty response from privileged op"
            return json.dumps({"status": "error", "message": err_msg})

        if op_name == "restore_backup":
            out_obj = json.loads(out_text)
            if isinstance(out_obj, dict) and out_obj.get("status") == "ok":
                secrets_restored, att_restored = _restore_files_as_root(req_obj)
                report = out_obj.setdefault("report", {})
                if isinstance(report, dict):
                    report["secrets_restored"] = secrets_restored
                    report["attachments_restored"] = att_restored
                if secrets_restored:
                    from kanban.storage_contracts import resolve_keyring_path  # noqa: PLC0415

                    with contextlib.suppress(KeyringError, OSError):
                        self.keyring = load_or_create_keyring(resolve_keyring_path())
                return json.dumps(out_obj)
        return out_text

    def _dispatch_privileged_op(self, req_json_str: str) -> str:
        req_obj: dict[str, Any] = json.loads(req_json_str)
        secrets_env = self._worker_secrets_env()

        if os.geteuid() == 0:
            return self._dispatch_as_root(req_obj, req_json_str, secrets_env)

        with _ENV_LOCK:
            prev_env = {k: os.environ.get(k) for k in secrets_env}
            os.environ.update(secrets_env)
            old_stdout = sys.stdout
            try:
                buf = io.StringIO()
                sys.stdout = buf
                execute_privileged_op(req_json_str)
                return buf.getvalue().strip()
            finally:
                sys.stdout = old_stdout
                for k, prev_val in prev_env.items():
                    if prev_val is None:
                        os.environ.pop(k, None)
                    else:
                        os.environ[k] = prev_val

    def _handle_client(self, conn: socket.socket) -> None:
        with conn:
            try:
                conn.settimeout(OPS_SOCKET_TIMEOUT_SEC)
                self._verify_peer_credentials(conn)
                req = self._read_bounded_request(conn)
                if req is None:
                    return
                req_json_str = self._validate_and_prepare_request(req)
                out_text = self._dispatch_privileged_op(req_json_str)
                conn.sendall(out_text.encode("utf-8") + b"\n")
            except Exception as exc:  # noqa: BLE001
                self._send_error(conn, exc)


def build_uvicorn_command() -> list[str]:
    """Construct the setpriv argv list for spawning Uvicorn as UID 65532."""
    forwarded_allow_ips = os.environ.get(
        "KB_FORWARDED_ALLOW_IPS",
        os.environ.get("KB_TRUSTED_PROXIES", "") or os.environ.get("KANBAN_TRUSTED_PROXIES", ""),
    )
    return [
        BIN_SETPRIV,
        "--reuid=65532",
        "--regid=65532",
        "--clear-groups",
        "--inh-caps=-all",
        "--no-new-privs",
        "--",
        BIN_UVICORN,
        "kanban.app:create_app",
        "--factory",
        "--host",
        "0.0.0.0",  # noqa: S104
        "--port",
        "8080",
        "--proxy-headers",
        (
            f"--forwarded-allow-ips={forwarded_allow_ips}"
            if forwarded_allow_ips
            else "--forwarded-allow-ips="
        ),
        "--loop",
        "uvloop",
        "--http",
        "httptools",
    ]


def resolve_status_path() -> Path:
    """Resolve destination path for standalone_status.json."""
    if "KB_STANDALONE_STATUS_PATH" in os.environ:
        return Path(os.environ["KB_STANDALONE_STATUS_PATH"])
    if "KB_RUN_DIR" in os.environ:
        return Path(os.environ["KB_RUN_DIR"]) / "standalone_status.json"
    return DEFAULT_STATUS_PATH


_PASSTHROUGH_ENV_VARS: tuple[str, ...] = (
    "KB_BLOCK_CLEARTEXT_HTTP",
    "KANBAN_BLOCK_CLEARTEXT_HTTP",
    "KB_ENFORCE_HTTPS",
    "KANBAN_ENFORCE_HTTPS",
    "KB_STANDALONE_CLEARTEXT_HOSTS",
    "KB_FORWARDED_ALLOW_IPS",
    "KB_TRUSTED_PROXIES",
    "KANBAN_TRUSTED_PROXIES",
    "KB_PUBLIC_ORIGIN",
    "KANBAN_PUBLIC_ORIGIN",
    "KB_EXTRA_PUBLIC_ORIGINS",
    "KANBAN_EXTRA_PUBLIC_ORIGINS",
    "KB_ALLOWED_HOSTS",
    "KANBAN_ALLOWED_HOSTS",
    "KB_PUBLIC_BASE_URL",
    "KANBAN_PUBLIC_BASE_URL",
    "KB_WEBAUTHN_RP_ID",
    "KANBAN_WEBAUTHN_RP_ID",
    "KB_WEBAUTHN_RP_NAME",
    "KANBAN_WEBAUTHN_RP_NAME",
    "KB_AIR_GAP_MODE",
    "KB_TRASH_RETENTION_DAYS",
    "KB_LOG_LEVEL",
    "KB_SETUP_TOKEN_FILE",
    "KB_GIT_COMMIT",
    "GIT_SHA",
    "KB_BUILD_TIMESTAMP",
    "KANBAN_MEDIA_PROXY_ALLOWED_HOSTS",
    "KB_MEDIA_PROXY_ALLOWED_HOSTS",
    # CASCADING CONTRACT [STOR-01..STOR-08]: Preserve canonical & legacy storage path overrides.
    "KB_DATA_DIR",
    "KANBAN_DATA_DIR",
    "KANBAN_ATTACHMENT_DIR",
    "KANBAN_ATTACHMENTS_DIR",
    "KB_ATTACHMENT_DIR",
    "KB_ATTACHMENTS_DIR",
    "KANBAN_REPO_MIRROR_DIR",
    "KANBAN_GIT_MIRRORS_DIR",
    "KB_GIT_MIRRORS_DIR",
    "KB_REPO_MIRROR_DIR",
    "KB_BACKUP_DIR",
    "KANBAN_BACKUP_DIR",
    "KANBAN_IMPORTS_DIR",
    "KB_IMPORTS_DIR",
    "KANBAN_KEYRING_FILE",
    "KB_KEYRING_PATH",
    "KB_RUN_DIR",
    "KANBAN_RUN_DIR",
    "KANBAN_RELAY_DATABASE_URL",
    "KB_RELAY_DATABASE_URL",
    "KANBAN_AGENT_RUNTIME_DATABASE_URL",
    "KB_AGENT_RUNTIME_DATABASE_URL",
    "KANBAN_AGENT_RUNTIME_PASSWORD_FILE",
    "KANBAN_AGENT_RUNTIME_DB_USER",
)


def _resolve_role_socket_dsn(
    role: str,
    explicit_url: str | None,
    password: str | None,
    db_url: str | None,
    run_dir: str,
) -> str | None:
    if explicit_url:
        return explicit_url
    if password and not db_url:
        encoded_pw = quote(password, safe="")
        encoded_dir = quote(run_dir, safe="")
        return f"postgresql+asyncpg://{role}:{encoded_pw}@/kanban?host={encoded_dir}"
    return None


def build_child_env(  # noqa: PLR0913
    keyring: Keyring | None = None,
    db_url: str | None = None,
    run_dir: str = DEFAULT_RUN_DIR,
    *,
    ops_token: str | None = None,
    relay_password: str | None = None,
    relay_db_url: str | None = None,
    agent_runtime_password: str | None = None,
    agent_runtime_db_url: str | None = None,
) -> dict[str, str]:
    """Build the explicit allowlist child environment for Uvicorn."""
    from kanban.storage_contracts import resolve_attachments_dir  # noqa: PLC0415

    if db_url:
        effective_url = db_url
    elif keyring is not None:
        encoded_pw = quote(keyring.kanban_app_password_str, safe="")
        encoded_dir = quote(run_dir, safe="")
        effective_url = f"postgresql+asyncpg://kanban_app:{encoded_pw}@/kanban?host={encoded_dir}"
    else:
        encoded_dir = quote(run_dir, safe="")
        effective_url = f"postgresql+asyncpg://kanban_app@/kanban?host={encoded_dir}"

    env: dict[str, str] = {
        "PATH": "/opt/kanban/.venv/bin:/usr/local/bin:/usr/bin:/bin",
        "KB_WEB_DIST": os.environ.get("KB_WEB_DIST", "/opt/kanban/web/dist"),
        "KB_DEPLOYMENT_MODE": "standalone",
        "DATABASE_URL": effective_url,
        "LANG": "C.UTF-8",
        "KB_STANDALONE_STATUS_PATH": str(resolve_status_path()),
        "KANBAN_ATTACHMENT_DIR": str(resolve_attachments_dir()),
    }

    for var_name in _PASSTHROUGH_ENV_VARS:
        if var_name in os.environ:
            env[var_name] = os.environ[var_name]

    relay_url = _resolve_role_socket_dsn(
        "kanban_relay", relay_db_url, relay_password, db_url, run_dir
    )
    if relay_url:
        env["KANBAN_RELAY_DATABASE_URL"] = relay_url

    agent_rt_url = _resolve_role_socket_dsn(
        "kanban_agent_runtime", agent_runtime_db_url, agent_runtime_password, db_url, run_dir
    )
    if agent_rt_url:
        env["KANBAN_AGENT_RUNTIME_DATABASE_URL"] = agent_rt_url

    if keyring is not None:
        env["KB_MASTER_KEK_B64"] = keyring.master_kek_b64
        env["KB_AUTH_PEPPER_B64"] = keyring.auth_pepper_b64
        env["KB_SESSION_HMAC_KEY_B64"] = keyring.session_hmac_key_b64

    env["KB_OPS_SOCK"] = str(Path(run_dir) / ".kb_ops.sock")
    if ops_token:
        env["KB_OPS_TOKEN"] = ops_token

    return env


def _resolve_attachments_dir_for_init(data_dir: Path) -> Path:
    raw_override = (
        os.environ.get("KANBAN_ATTACHMENT_DIR")
        or os.environ.get("KANBAN_ATTACHMENTS_DIR")
        or os.environ.get("KB_ATTACHMENT_DIR")
    )
    return Path(raw_override) if raw_override else (data_dir / "attachments")


def ensure_attachments_dir(data_dir: Path) -> Path:
    """Ensure attachments directory exists with 65532:65532 ownership and 0750 permissions."""
    attachments_dir = _resolve_attachments_dir_for_init(data_dir)
    if attachments_dir.is_symlink():
        msg = f"Attachments directory {attachments_dir} must not be a symlink"
        raise OSError(msg)
    attachments_dir.mkdir(parents=True, exist_ok=True)
    if os.getuid() == 0:
        try:
            shutil.chown(str(attachments_dir), user=65532, group=65532)
            attachments_dir.chmod(0o750)
        except OSError as exc:
            log_phase("init_dirs", f"Warning: chown/chmod attachments_dir failed: {exc}")
    return attachments_dir


def supervisor_loop(
    uvicorn_proc: subprocess.Popen[str],
    pgdata: Path,
) -> int:
    """Supervise Uvicorn and PostgreSQL until termination."""
    last_pg_check = time.monotonic()

    while True:
        # Check Uvicorn process health
        ret = uvicorn_proc.poll()
        if ret is not None:
            log_phase("supervisor", f"uvicorn exited with code {ret}")
            stop_postgres(pgdata, mode="fast")
            return ret

        # Poll PostgreSQL postmaster every 2s
        now = time.monotonic()
        if now - last_pg_check >= PG_CHECK_INTERVAL_SEC:
            last_pg_check = now
            status_cmd = [BIN_PG_CTL, "-D", str(pgdata), "status"]
            res = run_as_postgres(status_cmd, timeout=5.0, check=False)
            if res.returncode != 0:
                sys.stderr.write("❌ PG_DIED: postgres postmaster process died\n")
                shutdown_uvicorn(uvicorn_proc)
                return 70

        time.sleep(0.5)


def shutdown_uvicorn(proc: subprocess.Popen[str]) -> None:
    """Gracefully terminate Uvicorn with SIGTERM, escalating to SIGKILL after 10s."""
    if proc.poll() is not None:
        return

    log_phase("shutdown", "sending SIGTERM to uvicorn")
    proc.send_signal(signal.SIGTERM)

    deadline = time.monotonic() + SHUTDOWN_TIMEOUT_SEC
    while time.monotonic() < deadline:
        if proc.poll() is not None:
            log_phase("shutdown", "uvicorn terminated cleanly")
            return
        time.sleep(0.2)

    log_phase("shutdown", "uvicorn did not terminate within 10s; sending SIGKILL")
    proc.kill()
    proc.wait()


def _compute_migrations_digest() -> str:
    """Compute SHA-256 digest of migration versions and SQL scripts."""
    candidates = [
        (
            Path("/opt/kanban/database/migrations/versions"),
            Path("/opt/kanban/database/migrations/sql"),
        ),
        (
            Path("database/migrations/versions"),
            Path("database/migrations/sql"),
        ),
    ]
    for versions_dir, sql_dir in candidates:
        if versions_dir.is_dir():
            hasher = hashlib.sha256()
            for f in sorted(versions_dir.glob("*.py")):
                hasher.update(f.name.encode("utf-8"))
                hasher.update(f.read_bytes())
            if sql_dir.is_dir():
                for f in sorted(sql_dir.glob("*.sql")):
                    hasher.update(f.name.encode("utf-8"))
                    hasher.update(f.read_bytes())
            return hasher.hexdigest()
    return ""


def _verify_root_dir_hardened(dir_path: Path, *, is_vault_dir: bool) -> bool:
    """Verify 0:0 ownership and non-65532-writable mode when running as effective root."""
    if os.geteuid() != 0:
        return True
    st = dir_path.lstat()
    mode = stat.S_IMODE(st.st_mode)
    if (
        stat.S_ISLNK(st.st_mode)
        or not stat.S_ISDIR(st.st_mode)
        or st.st_uid != 0
        or st.st_gid != 0
        or (mode & 0o022) != 0
        or (is_vault_dir and (mode & 0o077) != 0)
    ):
        sys.stderr.write(
            f"❌ KEYRING_INVALID: Directory {dir_path} failed 0:0 non-65532-writable check\n"
        )
        return False
    return True


def _harden_app_owned_dirs(
    data_dir: Path,
    backups_dir: Path,
    git_mirrors_dir: Path,
    imports_dir: Path,
    run_kanban_dir: Path,
) -> None:
    """Apply 65532:65532 ownership and modes on app-writable standalone directories."""
    try:
        for app_dir, app_mode in (
            (backups_dir, 0o775),
            (git_mirrors_dir, 0o750),
            (imports_dir, 0o750),
        ):
            shutil.chown(str(app_dir), user=65532, group=65532)
            app_dir.chmod(app_mode)
        schedule_file = data_dir / "backup_schedule.json"
        if not schedule_file.exists() and not schedule_file.is_symlink():
            sched_fd = os.open(
                str(schedule_file),
                os.O_WRONLY | os.O_CREAT | os.O_EXCL | getattr(os, "O_NOFOLLOW", 0),
                0o600,
            )
            try:
                os.write(sched_fd, b"{}\n")
            finally:
                os.close(sched_fd)
        if schedule_file.is_file() and not schedule_file.is_symlink():
            shutil.chown(str(schedule_file), user=65532, group=65532)
            schedule_file.chmod(0o600)
        if run_kanban_dir.is_dir() and not run_kanban_dir.is_symlink():
            shutil.chown(str(run_kanban_dir), user=65532, group=65532)
            run_kanban_dir.chmod(0o775)
    except OSError as exc:
        log_phase("init_dirs", f"Warning: chown failed: {exc}")


def _harden_root_dirs(data_dir: Path, vault_dir: Path, keyring_path: Path) -> bool:
    """Chown 0:0, chmod, and verify data_dir, vault_dir, and custom keyring parent."""
    root_dirs: list[tuple[Path, int, bool]] = [
        (data_dir, 0o755, False),
        (vault_dir, 0o700, True),
    ]
    if keyring_path.parent != vault_dir:
        root_dirs.append((keyring_path.parent, 0o700, True))
    for crit_dir, crit_mode, is_vault in root_dirs:
        try:
            shutil.chown(str(crit_dir), user=0, group=0)
        except OSError as exc:
            log_phase("init_dirs", f"Warning: chown failed: {exc}")
        try:
            crit_dir.chmod(crit_mode)
        except OSError as exc:
            log_phase("init_dirs", f"Warning: chmod failed: {exc}")
        if not _verify_root_dir_hardened(crit_dir, is_vault_dir=is_vault):
            return False
    return True


def _init_and_harden_standalone_dirs(data_dir: Path, keyring_path: Path) -> bool:
    """Create and harden standalone data, secrets, and runtime directories; False on error."""
    backups_dir = data_dir / "backups"
    git_mirrors_dir = data_dir / "git-mirrors"
    imports_dir = data_dir / "imports"
    attachments_dir = _resolve_attachments_dir_for_init(data_dir)
    run_kanban_dir = Path("/run/kanban")
    vault_dir = data_dir / "secrets"

    for candidate in (
        data_dir,
        backups_dir,
        git_mirrors_dir,
        imports_dir,
        attachments_dir,
        run_kanban_dir,
        vault_dir,
        keyring_path.parent,
        keyring_path,
    ):
        if candidate.is_symlink():
            sys.stderr.write(f"❌ KEYRING_INVALID: Path {candidate} must not be a symlink\n")
            return False

    for d in (data_dir, backups_dir, git_mirrors_dir, imports_dir):
        d.mkdir(parents=True, exist_ok=True)
    vault_dir.mkdir(mode=0o700, parents=True, exist_ok=True)
    if keyring_path.parent != vault_dir:
        keyring_path.parent.mkdir(mode=0o700, parents=True, exist_ok=True)
    ensure_attachments_dir(data_dir)
    try:
        run_kanban_dir.mkdir(parents=True, exist_ok=True)
    except OSError as exc:
        log_phase("init_dirs", f"Warning: mkdir /run/kanban failed: {exc}")

    if os.getuid() != 0:
        return True

    # CASCADING CONTRACT [STOR-01, STOR-06]: Keep data_dir non-writable by UID 65532
    # and isolate secrets/ as 0:0 mode 0700 to block unlink/directory-swap attacks.
    if not _harden_root_dirs(data_dir, vault_dir, keyring_path):
        return False

    _harden_app_owned_dirs(data_dir, backups_dir, git_mirrors_dir, imports_dir, run_kanban_dir)
    return True


def main(_argv: Sequence[str] | None = None) -> int:  # noqa: C901, PLR0915
    """Coordinate standalone single-container startup."""
    # 1. Mode selection
    database_url = os.environ.get("DATABASE_URL")
    if database_url:
        from kanban.storage_contracts import resolve_data_dir  # noqa: PLC0415

        log_phase("mode", "MODE=external_db")
        status = probe(resolve_data_dir(), mode="external_db")
        status_path = resolve_status_path()
        write_standalone_status(status, target_path=status_path)
        child_env = build_child_env(db_url=database_url)
        cmd = build_uvicorn_command()
        os.execve(cmd[0], cmd, child_env)  # noqa: S606

    log_phase("mode", "MODE=standalone_embedded_pg")

    # Check root UID
    if os.getuid() != 0:
        sys.stderr.write(
            "❌ STANDALONE_REQUIRES_ROOT_ENTRYPOINT: Standalone mode requires UID 0 entrypoint\n"
        )
        return 78

    pgdata = Path(os.environ.get("KB_PGDATA_DIR", str(DEFAULT_PGDATA)))
    run_dir = os.environ.get("KB_RUN_DIR", DEFAULT_RUN_DIR)
    alembic_ini = Path(os.environ.get("KB_ALEMBIC_INI", str(DEFAULT_ALEMBIC_INI)))

    data_dir = pgdata.parent
    keyring_path = Path(
        os.environ.get("KANBAN_KEYRING_FILE")
        or os.environ.get("KB_KEYRING_PATH")
        or str(data_dir / "secrets" / "keyring.json")
    )
    if not _init_and_harden_standalone_dirs(data_dir, keyring_path):
        return 78
    with contextlib.suppress(Exception):
        sweep_stale_staging_dirs(
            [data_dir / "backups", data_dir / "backups" / ".staging", Path(tempfile.gettempdir())]
        )

    current_digest = _compute_migrations_digest()
    mig_digest_file = pgdata / ".alembic_head"
    stored_digest = (
        mig_digest_file.read_text(encoding="utf-8").strip() if mig_digest_file.is_file() else ""
    )
    migrations_current = bool(
        mig_digest_file.is_file() and (not current_digest or stored_digest == current_digest)
    )
    is_warm = (pgdata / "PG_VERSION").is_file() and migrations_current and keyring_path.is_file()
    ops_token = secrets.token_urlsafe(32)
    relay_password = generate_ephemeral_relay_password()
    agent_runtime_password = generate_ephemeral_agent_runtime_password()

    if is_warm:
        # Storage probe & status write before spawning Uvicorn to avoid race condition
        status = probe(pgdata.parent, mode="standalone_embedded_pg")
        status_path = resolve_status_path()
        write_standalone_status(status, target_path=status_path)
        if not status.persistent_volume:
            emit_ephemeral_warning()

        try:
            keyring = load_or_create_keyring(keyring_path)
            log_phase("keyring", f"keyring loaded from {keyring_path}")
        except KeyringError as err:
            sys.stderr.write(f"❌ KEYRING_INVALID: {err}\n")
            return 78

        log_phase("initdb", "existing cluster detected, skipping initdb")
        log_phase("bootstrap_sql", "existing cluster detected, skipping bootstrap_sql")
        log_phase("migrations", "migrations up to date, skipping alembic upgrade")

        # Update pg_hba.conf before starting PostgreSQL on warm upgrades, then start PostgreSQL
        # and ensure kanban_relay & kanban_agent_runtime exist with fresh SCRAM credentials.
        if not (pgdata / "conf.d" / "kanban.conf").is_file():
            configure_postgres(pgdata, run_dir=run_dir)
        ensure_relay_pg_hba(pgdata)
        ensure_agent_runtime_pg_hba(pgdata)
        start_postgres(pgdata, run_dir=run_dir)
        ensure_backup_grants(run_dir=run_dir)
        ensure_relay_role_and_grants(run_dir=run_dir, relay_password=relay_password)
        ensure_agent_runtime_role_and_grants(
            run_dir=run_dir, agent_runtime_password=agent_runtime_password
        )

        log_phase("uvicorn_spawn", "spawning uvicorn as UID 65532")
        uvicorn_cmd = build_uvicorn_command()
        child_env = build_child_env(
            keyring=keyring,
            run_dir=run_dir,
            ops_token=ops_token,
            relay_password=relay_password,
            agent_runtime_password=agent_runtime_password,
        )
        uvicorn_proc = subprocess.Popen(  # noqa: S603
            uvicorn_cmd,
            env=child_env,
            shell=False,
            text=True,
        )

        ops_server = OpsSocketServer(run_dir=run_dir, keyring=keyring, auth_token=ops_token)
        ops_server.start()
    else:
        # Storage probe & ephemeral warning
        status = probe(pgdata.parent, mode="standalone_embedded_pg")
        status_path = resolve_status_path()
        write_standalone_status(status, target_path=status_path)
        if not status.persistent_volume:
            emit_ephemeral_warning()

        try:
            keyring = load_or_create_keyring(keyring_path)
            log_phase("keyring", f"keyring loaded from {keyring_path}")
        except KeyringError as err:
            sys.stderr.write(f"❌ KEYRING_INVALID: {err}\n")
            return 78

        # Cold Cluster Init
        initialize_cluster(pgdata)

        # Write configuration
        configure_postgres(pgdata, run_dir=run_dir)
        ensure_relay_pg_hba(pgdata)
        ensure_agent_runtime_pg_hba(pgdata)

        # Start PostgreSQL
        start_postgres(pgdata, run_dir=run_dir)

        # Bootstrap SQL & Migrations
        bootstrap_database(run_dir=run_dir, keyring=keyring)
        run_migrations(pgdata, alembic_ini, run_dir=run_dir)
        ensure_backup_grants(run_dir=run_dir)
        ensure_relay_role_and_grants(run_dir=run_dir, relay_password=relay_password)
        ensure_agent_runtime_role_and_grants(
            run_dir=run_dir, agent_runtime_password=agent_runtime_password
        )
        ops_server = OpsSocketServer(run_dir=run_dir, keyring=keyring, auth_token=ops_token)
        ops_server.start()
        if current_digest:
            mig_digest_file.parent.mkdir(parents=True, exist_ok=True)
            mig_digest_file.write_text(current_digest, encoding="utf-8")

        # Spawn Uvicorn as UID 65532
        log_phase("uvicorn_spawn", "spawning uvicorn as UID 65532")
        uvicorn_cmd = build_uvicorn_command()
        child_env = build_child_env(
            keyring=keyring,
            run_dir=run_dir,
            ops_token=ops_token,
            relay_password=relay_password,
            agent_runtime_password=agent_runtime_password,
        )
        uvicorn_proc = subprocess.Popen(  # noqa: S603
            uvicorn_cmd,
            env=child_env,
            shell=False,
            text=True,
        )

    # Install signal handlers
    def handle_signal(_signum: int, _frame: object) -> None:
        log_phase("shutdown", "shutdown signal received; terminating services")
        ops_server.stop()
        shutdown_uvicorn(uvicorn_proc)
        stop_postgres(pgdata, mode="fast")
        sys.exit(0)

    signal.signal(signal.SIGTERM, handle_signal)
    signal.signal(signal.SIGINT, handle_signal)

    # 8. Enter supervisor loop
    try:
        return supervisor_loop(uvicorn_proc, pgdata)
    finally:
        ops_server.stop()


if __name__ == "__main__":
    sys.exit(main())
