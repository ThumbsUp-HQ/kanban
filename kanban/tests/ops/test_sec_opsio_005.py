# Copyright 2026 Kanban Platform Contributors
# Apache-2.0 License. See LICENSE for details.
"""Security regression and boundary tests for SEC-OPSIO-005 (KAN-804).

Verifies closure of CWE-755 silent zero-row scheduled backups under kanban_app
(NOBYPASSRLS + FORCE ROW LEVEL SECURITY) followed by destructive snapshot pruning:
1. Authorized Happy-Path Non-Regression (Positive): KANBAN_BACKUP_DATABASE_URL ->
   KANBAN_MIGRATOR_DATABASE_URL -> settings.migrator_database_url preference
   resolves BYPASSRLS role over kanban_app DATABASE_URL, dumps all workspaces,
   verifies parity, restores cleanly, and prunes snapshots past retention_count.
2. Exploit / Bypass Closure (SEC-OPSIO-005 Negative Security Invariant):
   - kanban_app (NOBYPASSRLS) fails closed with BackupError BEFORE pg_dump or
     prune_old_backups() in both run_scheduled_backup_pass() and create_backup().
   - Zero-row or partial-row pg_dump when live workspaces > 0 fails closed with
     BackupError BEFORE writing archive or calling prune_old_backups().
   - Empty/missing dump, truncated COPY stream, pg_restore failures, and empty
     BackupSummary outputs fail closed without pruning prior valid backups.
3. Environment & Mode Compatibility Parity: standalone superuser (kanban_test)
   fallback, freshly initialized 0-workspace DB under BYPASSRLS, KB_* env aliases,
   legacy BackupManifest without workspaces_count, and async scheduler resilience.
4. Resource, Concurrency & Boundary Limits: SAVEPOINT-isolated kanban_app +
   FORCE ROW LEVEL SECURITY verification, exact retention_count boundary
   (retention - 1 vs retention), and clean temp staging cleanup on abort.
"""

from __future__ import annotations

import asyncio
import base64
import hashlib
import os
import subprocess
import uuid
from datetime import UTC, datetime, timedelta
from pathlib import Path
from types import SimpleNamespace
from typing import TYPE_CHECKING, Any
from unittest.mock import MagicMock, patch

import pytest
from sqlalchemy import text
from sqlalchemy.ext.asyncio import AsyncConnection, create_async_engine

from database.testing.pg_harness import build_dsn
from kanban.jobs.scheduled_backup import (
    list_backups,
    resolve_scheduled_backup_db_url,
    run_scheduled_backup,
    run_scheduled_backup_pass,
    update_backup_schedule,
)
from kanban.ops.backup_crypto import RawKeySource
from kanban.ops.backup_service import (
    BackupError,
    BackupManifest,
    BackupSummary,
    _assert_backup_role_bypass_rls,
    _count_dumped_workspaces,
    _count_dumped_workspaces_sql,
    _verify_dumped_workspace_parity,
    create_backup,
    resolve_pg_dump_bin,
    restore_backup,
    verify_backup,
)
from kanban.settings import get_settings

if TYPE_CHECKING:
    from collections.abc import AsyncGenerator


def _clear_backup_env(monkeypatch: pytest.MonkeyPatch) -> None:
    """Remove DB URL and backup key overrides for deterministic test isolation."""
    for var in (
        "KANBAN_BACKUP_DATABASE_URL",
        "KB_BACKUP_DATABASE_URL",
        "KANBAN_MIGRATOR_DATABASE_URL",
        "KB_MIGRATOR_DATABASE_URL",
        "KANBAN_DATABASE_URL",
        "KB_DATABASE_URL",
        "DATABASE_URL",
        "KB_MASTER_KEK_B64",
        "KANBAN_MASTER_KEK",
        "KB_AUTH_PEPPER_B64",
        "KANBAN_AUTH_PEPPER",
        "KB_KEYRING_PATH",
        "KANBAN_KEYRING_FILE",
    ):
        monkeypatch.delenv(var, raising=False)
    get_settings.cache_clear()


def _find_pg_test_container() -> str:
    """Return running pgvector/pg16 container name for Docker-backed pg_dump/pg_restore shims."""
    filters = (
        "ancestor=pgvector/pgvector:pg16",
        "label=com.docker.compose.service=pg-test",
    )
    for filter_arg in filters:
        out = subprocess.run(
            ["docker", "ps", "--filter", filter_arg, "--format", "{{.Names}}"],
            capture_output=True,
            text=True,
            check=True,
        )
        names = [line.strip() for line in out.stdout.splitlines() if line.strip()]
        if names:
            return names[0]
    msg = "No running pgvector/pg16 test container found"
    raise AssertionError(msg)


def _ensure_pg_client_bins(monkeypatch: pytest.MonkeyPatch, tmp_path: Path) -> None:
    """Provide Docker-backed pg_dump/pg_restore shims forwarding stdout when host lacks PG16."""
    if Path(resolve_pg_dump_bin()).is_file():
        return
    container_name = _find_pg_test_container()
    bin_dir = tmp_path / "pg_bin"
    bin_dir.mkdir(parents=True, exist_ok=True)

    dump_shim = bin_dir / "pg_dump"
    dump_shim.write_text(
        "#!/usr/bin/env python3\n"
        "import subprocess, sys\n"
        "args, out_file = [], None\n"
        "it = iter(sys.argv[1:])\n"
        "for a in it:\n"
        "    if a == '-f': out_file = next(it)\n"
        "    elif a == '-h': next(it); args.extend(['-h', '/var/run/postgresql'])\n"
        "    else: args.append(a)\n"
        f"cmd = ['docker', 'exec', {container_name!r}, 'pg_dump', *args]\n"
        "p = subprocess.run(cmd, capture_output=True)\n"
        "if p.returncode != 0: sys.stderr.buffer.write(p.stderr); sys.exit(p.returncode)\n"
        "open(out_file, 'wb').write(p.stdout)\n",
        encoding="utf-8",
    )
    dump_shim.chmod(0o755)

    restore_shim = bin_dir / "pg_restore"
    restore_shim.write_text(
        "#!/usr/bin/env python3\n"
        "import subprocess, sys\n"
        "raw = sys.argv[1:]\n"
        "dump_path = raw[-1]\n"
        "args = []\n"
        "it = iter(raw[:-1])\n"
        "for a in it:\n"
        "    if a == '-h': next(it); args.extend(['-h', '/var/run/postgresql'])\n"
        "    else: args.append(a)\n"
        f"cmd = ['docker', 'exec', '-i', {container_name!r}, 'pg_restore', *args]\n"
        "with open(dump_path, 'rb') as f:\n"
        "    p = subprocess.run(cmd, stdin=f, capture_output=True)\n"
        "if p.stdout: sys.stdout.buffer.write(p.stdout)\n"
        "if p.returncode != 0: sys.stderr.buffer.write(p.stderr); sys.exit(p.returncode)\n",
        encoding="utf-8",
    )
    restore_shim.chmod(0o755)

    monkeypatch.setenv("KB_PG_DUMP_BIN", str(dump_shim))
    monkeypatch.setenv("KB_PG_RESTORE_BIN", str(restore_shim))


def _seed_existing_backups(backup_dir: Path, count: int) -> list[Path]:
    """Create `count` synthetic valid-named .kbbak snapshots with staggered mtimes."""
    backup_dir.mkdir(parents=True, exist_ok=True)
    now = datetime.now(UTC) - timedelta(hours=count + 1)
    created: list[Path] = []
    for idx in range(count):
        snap = backup_dir / f"kanban-backup-prior-{idx:02d}.kbbak"
        snap.write_bytes(f"VALID_PRIOR_BACKUP_{idx:02d}".encode("ascii"))
        mtime = (now + timedelta(minutes=idx * 10)).timestamp()
        os.utime(snap, (mtime, mtime))
        created.append(snap)
    return created


def _write_test_keyring(path: Path) -> tuple[str, bytes]:
    """Write a valid 0600 keyring file and return (kek_b64, kek_bytes)."""
    kek_bytes = b"\x21" * 32
    pepper_bytes = b"\x32" * 32
    hmac_bytes = b"\x43" * 32
    kek_b64 = base64.urlsafe_b64encode(kek_bytes).decode("ascii").rstrip("=")
    pepper_b64 = base64.urlsafe_b64encode(pepper_bytes).decode("ascii").rstrip("=")
    hmac_b64 = base64.urlsafe_b64encode(hmac_bytes).decode("ascii").rstrip("=")

    path.parent.mkdir(parents=True, exist_ok=True)
    path.parent.chmod(0o700)
    path.write_text(
        (
            "{\n"
            '  "version": 1,\n'
            '  "created_at": "2026-12-14T00:00:00+00:00",\n'
            f'  "MASTER_KEK": "{kek_b64}",\n'
            f'  "KB_AUTH_PEPPER": "{pepper_b64}",\n'
            f'  "SESSION_HMAC_KEY": "{hmac_b64}",\n'
            f'  "db_roles": {{"kanban_app": "{hmac_b64}", "kanban_migrator": "{hmac_b64}"}}\n'
            "}\n"
        ),
        encoding="utf-8",
    )
    path.chmod(0o600)
    return kek_b64, kek_bytes


async def _create_db(db_name: str, *, from_template: bool) -> str:
    """Create isolated database on Unix socket, optionally from kanban_template."""
    sock = os.environ.get("KB_TEST_PGHOST", "/tmp/kb-pgsock")
    admin_dsn = build_dsn("template1", host=sock, user="kanban_test")
    engine = create_async_engine(admin_dsn, isolation_level="AUTOCOMMIT")
    try:
        async with engine.connect() as conn:
            await conn.execute(text(f'DROP DATABASE IF EXISTS "{db_name}" WITH (FORCE);'))
            if from_template:
                await conn.execute(text(f'CREATE DATABASE "{db_name}" TEMPLATE kanban_template;'))
            else:
                await conn.execute(text(f'CREATE DATABASE "{db_name}";'))
    finally:
        await engine.dispose()
    db_url = build_dsn(db_name, host=sock, user="kanban_test")
    if from_template:
        # Remove test-harness-only schema owned by kanban_test so non-superuser BYPASSRLS
        # roles (kanban_migrator) match production schema ownership during pg_dump.
        cleanup_engine = create_async_engine(db_url, isolation_level="AUTOCOMMIT")
        try:
            async with cleanup_engine.connect() as conn:
                await conn.execute(text("DROP SCHEMA IF EXISTS kb_harness CASCADE;"))
        finally:
            await cleanup_engine.dispose()
    return db_url


async def _drop_db(db_name: str) -> None:
    """Drop isolated test database cleanly."""
    sock = os.environ.get("KB_TEST_PGHOST", "/tmp/kb-pgsock")
    admin_dsn = build_dsn("template1", host=sock, user="kanban_test")
    engine = create_async_engine(admin_dsn, isolation_level="AUTOCOMMIT")
    try:
        async with engine.connect() as conn:
            await conn.execute(text(f'DROP DATABASE IF EXISTS "{db_name}" WITH (FORCE);'))
    finally:
        await engine.dispose()


async def _seed_workspaces(db_url: str, count: int) -> list[uuid.UUID]:
    """Insert `count` workspaces into `public.workspaces` and return their IDs."""
    ws_ids: list[uuid.UUID] = []
    engine = create_async_engine(db_url)
    try:
        async with engine.begin() as conn:
            for idx in range(count):
                ws_id = uuid.uuid4()
                ws_ids.append(ws_id)
                await conn.execute(
                    text("INSERT INTO workspaces (id, slug, name) VALUES (:id, :slug, :name);"),
                    {
                        "id": ws_id,
                        "slug": f"ws-{idx}-{ws_id.hex[:8]}",
                        "name": f"Tenant Workspace {idx}",
                    },
                )
    finally:
        await engine.dispose()
    return ws_ids


@pytest.fixture
async def pg_backup_dbs() -> AsyncGenerator[dict[str, str], None]:
    """Provision source (kanban_template) and empty destination PostgreSQL 16 databases."""
    src_db = f"kb_804_src_{uuid.uuid4().hex[:8]}"
    dst_db = f"kb_804_dst_{uuid.uuid4().hex[:8]}"
    sock = os.environ.get("KB_TEST_PGHOST", "/tmp/kb-pgsock")
    await _create_db(src_db, from_template=True)
    await _create_db(dst_db, from_template=False)
    try:
        yield {
            "src_db": src_db,
            "dst_db": dst_db,
            "superuser_url": build_dsn(src_db, host=sock, user="kanban_test"),
            "migrator_url": build_dsn(src_db, host=sock, user="kanban_migrator"),
            "app_url": build_dsn(src_db, host=sock, user="kanban_app"),
            "dst_url": build_dsn(dst_db, host=sock, user="kanban_test"),
        }
    finally:
        await _drop_db(src_db)
        await _drop_db(dst_db)


# ---------------------------------------------------------------------------
# 1. Authorized Happy-Path Non-Regression (Positive)
# ---------------------------------------------------------------------------


@pytest.mark.asyncio
async def test_case_1_scheduled_backup_prefers_backup_url_dumps_tenants_and_prunes(
    pg_backup_dbs: dict[str, str],
    monkeypatch: pytest.MonkeyPatch,
    tmp_path: Path,
) -> None:
    """KANBAN_BACKUP_DATABASE_URL (BYPASSRLS) overrides app DATABASE_URL and prunes cleanly."""
    _clear_backup_env(monkeypatch)
    _ensure_pg_client_bins(monkeypatch, tmp_path)

    ws_ids = await _seed_workspaces(pg_backup_dbs["superuser_url"], 2)
    data_dir = tmp_path / "data"
    backup_dir = data_dir / "backups"
    att_dir = data_dir / "attachments"
    att_dir.mkdir(parents=True, exist_ok=True)
    keyring_path = data_dir / "secrets" / "keyring.json"
    kek_b64, kek_bytes = _write_test_keyring(keyring_path)

    prior_snaps = _seed_existing_backups(backup_dir, 4)
    sched_path = data_dir / "backup_schedule.json"
    update_backup_schedule(
        enabled=True,
        interval_hours=24,
        retention_count=3,
        config_path=sched_path,
    )

    # Configure app URL as DATABASE_URL, but dedicated BYPASSRLS URL in KANBAN_BACKUP_DATABASE_URL
    monkeypatch.setenv("DATABASE_URL", pg_backup_dbs["app_url"])
    monkeypatch.setenv("KANBAN_BACKUP_DATABASE_URL", pg_backup_dbs["migrator_url"])
    monkeypatch.setenv("KANBAN_MIGRATOR_DATABASE_URL", pg_backup_dbs["app_url"])
    monkeypatch.setenv("KB_MASTER_KEK_B64", kek_b64)

    summary = run_scheduled_backup_pass(
        backup_dir=backup_dir,
        config_path=sched_path,
        attachments_dir=att_dir,
        keyring_path=keyring_path,
    )
    assert summary is not None
    assert summary.archive_path.is_file()
    assert summary.manifest.workspaces_count == 2

    verified = verify_backup(summary.archive_path, RawKeySource(kek_bytes))
    assert verified.workspaces_count == 2

    # Oldest 2 of 4 prior snapshots must be pruned (keeping 3 total: 2 newest prior + new)
    remaining = list_backups(backup_dir)
    remaining_names = {item["filename"] for item in remaining}
    assert len(remaining) == 3
    assert summary.archive_path.name in remaining_names
    assert prior_snaps[0].name not in remaining_names
    assert prior_snaps[1].name not in remaining_names
    assert prior_snaps[2].name in remaining_names
    assert prior_snaps[3].name in remaining_names

    # Full restore into clean target DB preserves both workspaces
    report = restore_backup(
        archive_path=summary.archive_path,
        target_db_url=pg_backup_dbs["dst_url"],
        key_source=RawKeySource(kek_bytes),
        confirm_overwrite=True,
    )
    assert report.workspaces_verified == 2
    dst_engine = create_async_engine(pg_backup_dbs["dst_url"])
    try:
        async with dst_engine.connect() as conn:
            restored_ids = set(
                (await conn.execute(text("SELECT id FROM workspaces;"))).scalars().all()
            )
        assert restored_ids == set(ws_ids)
    finally:
        await dst_engine.dispose()


def test_case_1_resolve_db_url_precedence(monkeypatch: pytest.MonkeyPatch) -> None:
    """Verify exact DB URL preference order across explicit, env, settings.migrator, fallback."""
    _clear_backup_env(monkeypatch)
    fake_settings = SimpleNamespace(
        migrator_database_url="postgresql://kanban_migrator@db/from_settings_migrator",
        database_url="postgresql://kanban_app@db/from_settings_app",
    )

    with patch("kanban.jobs.scheduled_backup.get_settings", return_value=fake_settings):
        assert (
            resolve_scheduled_backup_db_url("postgresql://explicit@db/one")
            == "postgresql://explicit@db/one"
        )
        assert (
            resolve_scheduled_backup_db_url()
            == "postgresql://kanban_migrator@db/from_settings_migrator"
        )

        monkeypatch.setenv("KANBAN_MIGRATOR_DATABASE_URL", "postgresql://migrator@db/env_mig")
        assert resolve_scheduled_backup_db_url() == "postgresql://migrator@db/env_mig"

        monkeypatch.setenv("KANBAN_BACKUP_DATABASE_URL", "postgresql://backup@db/env_bak")
        assert resolve_scheduled_backup_db_url() == "postgresql://backup@db/env_bak"

        monkeypatch.delenv("KANBAN_BACKUP_DATABASE_URL")
        monkeypatch.delenv("KANBAN_MIGRATOR_DATABASE_URL")
        fake_settings_no_mig = SimpleNamespace(
            migrator_database_url=None,
            database_url="postgresql://kanban_app@db/from_settings_app",
        )
        with patch("kanban.jobs.scheduled_backup.get_settings", return_value=fake_settings_no_mig):
            assert (
                resolve_scheduled_backup_db_url() == "postgresql://kanban_app@db/from_settings_app"
            )


# ---------------------------------------------------------------------------
# 2. Exploit / Bypass Closure (SEC-OPSIO-005 Negative Security Invariant)
# ---------------------------------------------------------------------------


@pytest.mark.asyncio
async def test_case_2_kanban_app_nobypassrls_aborts_before_pg_dump_and_pruning(
    pg_backup_dbs: dict[str, str],
    monkeypatch: pytest.MonkeyPatch,
    tmp_path: Path,
) -> None:
    """kanban_app (NOBYPASSRLS) fails closed with BackupError before pg_dump or pruning."""
    _clear_backup_env(monkeypatch)
    _ensure_pg_client_bins(monkeypatch, tmp_path)

    await _seed_workspaces(pg_backup_dbs["superuser_url"], 2)
    data_dir = tmp_path / "data"
    backup_dir = data_dir / "backups"
    att_dir = data_dir / "attachments"
    att_dir.mkdir(parents=True, exist_ok=True)
    keyring_path = data_dir / "secrets" / "keyring.json"
    kek_b64, kek_bytes = _write_test_keyring(keyring_path)

    prior_snaps = _seed_existing_backups(backup_dir, 4)
    sched_path = data_dir / "backup_schedule.json"
    update_backup_schedule(
        enabled=True,
        interval_hours=24,
        retention_count=2,
        config_path=sched_path,
    )

    # Simulate production misconfiguration: only kanban_app DATABASE_URL is set
    monkeypatch.setenv("DATABASE_URL", pg_backup_dbs["app_url"])
    monkeypatch.setenv("KB_MASTER_KEK_B64", kek_b64)

    with (
        patch("kanban.ops.backup_service._execute_pg_dump") as spy_dump,
        patch("kanban.jobs.scheduled_backup.prune_old_backups") as spy_prune,
    ):
        with pytest.raises(BackupError, match="BYPASSRLS or SUPERUSER"):
            run_scheduled_backup_pass(
                backup_dir=backup_dir,
                config_path=sched_path,
                attachments_dir=att_dir,
                keyring_path=keyring_path,
            )
        spy_dump.assert_not_called()
        spy_prune.assert_not_called()

        # Direct create_backup() with kanban_app must also fail closed before pg_dump
        with pytest.raises(BackupError, match="BYPASSRLS or SUPERUSER"):
            create_backup(
                db_url=pg_backup_dbs["app_url"],
                out_path=tmp_path / "should_not_exist.kbbak",
                key_source=RawKeySource(kek_bytes),
            )
        spy_dump.assert_not_called()

    # All 4 prior valid backups remain intact, zero new archives created, last_run_at untouched
    assert {p.name for p in backup_dir.glob("*.kbbak")} == {p.name for p in prior_snaps}
    assert not (tmp_path / "should_not_exist.kbbak").exists()


def _generate_zero_row_pgdump(
    db_name: str,
    out_path: Path,
    pg_dump_bin: str,
    sock: str,
) -> bytes:
    """Run pg_dump synchronously on an empty DB to produce a real 0-row custom dump."""
    subprocess.run(
        [
            pg_dump_bin,
            "--format=custom",
            "--no-owner",
            "--enable-row-security",
            "-f",
            str(out_path),
            "-d",
            db_name,
            "-U",
            "kanban_migrator",
            "-h",
            sock,
        ],
        check=True,
        capture_output=True,
    )
    return out_path.read_bytes()


@pytest.mark.asyncio
async def test_case_2_zero_row_and_mismatched_pgdump_refuse_archive_and_pruning(
    pg_backup_dbs: dict[str, str],
    monkeypatch: pytest.MonkeyPatch,
    tmp_path: Path,
) -> None:
    """Zero-row or partial pg_dump when live workspaces > 0 aborts and preserves all backups."""
    _clear_backup_env(monkeypatch)
    _ensure_pg_client_bins(monkeypatch, tmp_path)

    # 1. Produce a real 0-row pg_dump before seeding workspaces (simulates RLS-filtered 0-row dump)
    zero_row_dump = tmp_path / "zero_row.pgdump"
    pg_dump_bin = resolve_pg_dump_bin()
    sock = os.environ.get("KB_TEST_PGHOST", "/tmp/kb-pgsock")
    zero_row_bytes = await asyncio.to_thread(
        _generate_zero_row_pgdump,
        pg_backup_dbs["src_db"],
        zero_row_dump,
        pg_dump_bin,
        sock,
    )
    await _seed_workspaces(pg_backup_dbs["superuser_url"], 2)

    data_dir = tmp_path / "data"
    backup_dir = data_dir / "backups"
    att_dir = data_dir / "attachments"
    att_dir.mkdir(parents=True, exist_ok=True)
    keyring_path = data_dir / "secrets" / "keyring.json"
    kek_b64, _ = _write_test_keyring(keyring_path)
    prior_snaps = _seed_existing_backups(backup_dir, 5)
    sched_path = data_dir / "backup_schedule.json"
    update_backup_schedule(
        enabled=True,
        interval_hours=24,
        retention_count=2,
        config_path=sched_path,
    )

    monkeypatch.setenv("KANBAN_BACKUP_DATABASE_URL", pg_backup_dbs["migrator_url"])
    monkeypatch.setenv("KB_MASTER_KEK_B64", kek_b64)

    def _inject_zero_row_dump(_bin: str, _db_url: str, pgdump_file: Path) -> str:
        pgdump_file.write_bytes(zero_row_bytes)
        return hashlib.sha256(zero_row_bytes).hexdigest()

    with (
        patch("kanban.ops.backup_service._execute_pg_dump", side_effect=_inject_zero_row_dump),
        patch("kanban.jobs.scheduled_backup.prune_old_backups") as spy_prune,
    ):
        with pytest.raises(BackupError, match="tenant row parity check failed"):
            run_scheduled_backup_pass(
                backup_dir=backup_dir,
                config_path=sched_path,
                attachments_dir=att_dir,
                keyring_path=keyring_path,
            )
        spy_prune.assert_not_called()

    assert {p.name for p in backup_dir.glob("*.kbbak")} == {p.name for p in prior_snaps}

    # 2. Partial/mismatched dump (1 row dumped when live DB has 2 workspaces) also fails closed
    with (
        patch("kanban.ops.backup_service._count_dumped_workspaces", return_value=1),
        patch("kanban.jobs.scheduled_backup.prune_old_backups") as spy_prune,
    ):
        with pytest.raises(
            BackupError,
            match=r"live database has 2 workspace\(s\).*contains 1",
        ):
            run_scheduled_backup_pass(
                backup_dir=backup_dir,
                config_path=sched_path,
                attachments_dir=att_dir,
                keyring_path=keyring_path,
            )
        spy_prune.assert_not_called()

    assert {p.name for p in backup_dir.glob("*.kbbak")} == {p.name for p in prior_snaps}


def test_case_2_parity_and_scheduled_fail_closed_error_branches(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Missing/empty dump, truncated COPY stream, pg_restore errors, and empty summary abort."""
    _clear_backup_env(monkeypatch)

    missing_dump = tmp_path / "missing.pgdump"
    with pytest.raises(BackupError, match="missing or empty dump file"):
        _count_dumped_workspaces(missing_dump)

    empty_dump = tmp_path / "empty.pgdump"
    empty_dump.write_bytes(b"")
    with pytest.raises(BackupError, match="missing or empty dump file"):
        _count_dumped_workspaces(empty_dump)

    valid_dump = tmp_path / "valid.pgdump"
    valid_dump.write_bytes(b"PGDMP_HEADER")

    with pytest.raises(BackupError, match="Truncated COPY block"):
        _count_dumped_workspaces_sql(
            "COPY public.workspaces (id, slug, name) FROM stdin;\n1\talpha\tAlpha\n"
        )

    assert _count_dumped_workspaces_sql("-- no COPY block at all\n") == 0
    assert (
        _count_dumped_workspaces_sql("COPY public.workspaces (id, slug, name) FROM stdin;\n\\.\n")
        == 0
    )
    assert (
        _count_dumped_workspaces_sql(
            "COPY public.workspaces (id, slug, name) FROM stdin;\n1\ta\tA\n2\tb\tB\n\\.\n"
        )
        == 2
    )

    with (
        patch(
            "kanban.ops.backup_service.resolve_pg_restore_bin",
            return_value="/usr/bin/pg_restore",
        ),
        patch(
            "subprocess.run",
            side_effect=subprocess.CalledProcessError(1, ["pg_restore"], stderr=b"bad dump"),
        ),
        pytest.raises(BackupError, match="Failed to verify dumped workspace rows"),
    ):
        _count_dumped_workspaces(valid_dump)

    with (
        patch("kanban.ops.backup_service.resolve_pg_restore_bin", return_value="/no/pg_restore"),
        patch("subprocess.run", side_effect=FileNotFoundError("no such file")),
        pytest.raises(BackupError, match="pg_restore executable not found"),
    ):
        _count_dumped_workspaces(valid_dump)

    with (
        patch("kanban.ops.backup_service.resolve_pg_restore_bin", return_value="/no/pg_restore"),
        patch("subprocess.run", side_effect=OSError("exec format error")),
        pytest.raises(BackupError, match="pg_restore executable failed to launch"),
    ):
        _count_dumped_workspaces(valid_dump)

    # Empty / None summary in run_scheduled_backup_pass never triggers prune_old_backups()
    backup_dir = tmp_path / "backups"
    _seed_existing_backups(backup_dir, 3)
    sched_path = tmp_path / "sched.json"
    update_backup_schedule(
        enabled=True,
        interval_hours=24,
        retention_count=1,
        config_path=sched_path,
    )
    monkeypatch.setenv("KB_MASTER_KEK_B64", base64.urlsafe_b64encode(b"\x99" * 32).decode("ascii"))

    with (
        patch("kanban.jobs.scheduled_backup.create_backup", side_effect=BackupError("aborted")),
        patch("kanban.jobs.scheduled_backup.prune_old_backups") as spy_prune,
    ):
        with pytest.raises(BackupError, match="aborted"):
            run_scheduled_backup_pass(
                db_url="postgresql://kanban_migrator@localhost/kb",
                backup_dir=backup_dir,
                config_path=sched_path,
            )
        spy_prune.assert_not_called()

    fake_empty_archive = tmp_path / "empty.kbbak"
    fake_empty_archive.write_bytes(b"")
    empty_summary = BackupSummary(
        archive_path=fake_empty_archive,
        manifest=BackupManifest(
            format_version=1,
            created_at="2026-12-14T00:00:00+00:00",
            alembic_revision="rev1",
            pg_server_version="16",
            sha256_pgdump="a" * 64,
            sha256_attachments_index="b" * 64,
            includes_keyring_secrets=True,
            attachments_count=0,
            workspaces_count=0,
        ),
        size_bytes=0,
        plain_bytes=0,
        duration_seconds=0.1,
    )
    with (
        patch("kanban.jobs.scheduled_backup.create_backup", return_value=empty_summary),
        patch("kanban.jobs.scheduled_backup.prune_old_backups") as spy_prune,
    ):
        with pytest.raises(BackupError, match="missing or empty archive"):
            run_scheduled_backup_pass(
                db_url="postgresql://kanban_migrator@localhost/kb",
                backup_dir=backup_dir,
                config_path=sched_path,
            )
        spy_prune.assert_not_called()


# ---------------------------------------------------------------------------
# 3. Environment & Mode Compatibility Parity
# ---------------------------------------------------------------------------


@pytest.mark.asyncio
async def test_case_3_empty_zero_workspace_db_and_standalone_superuser_parity(
    pg_backup_dbs: dict[str, str],
    monkeypatch: pytest.MonkeyPatch,
    tmp_path: Path,
) -> None:
    """Freshly initialized 0-workspace DB under BYPASSRLS & superuser fallback both succeed."""
    _clear_backup_env(monkeypatch)
    _ensure_pg_client_bins(monkeypatch, tmp_path)

    data_dir = tmp_path / "data"
    backup_dir = data_dir / "backups"
    att_dir = data_dir / "attachments"
    att_dir.mkdir(parents=True, exist_ok=True)
    keyring_path = data_dir / "secrets" / "keyring.json"
    kek_b64, kek_bytes = _write_test_keyring(keyring_path)
    sched_path = data_dir / "backup_schedule.json"
    update_backup_schedule(
        enabled=True,
        interval_hours=24,
        retention_count=3,
        config_path=sched_path,
    )

    # 1. Empty 0-workspace instance under non-superuser BYPASSRLS role (KB_MIGRATOR_DATABASE_URL)
    monkeypatch.setenv("KB_MIGRATOR_DATABASE_URL", pg_backup_dbs["migrator_url"])
    monkeypatch.setenv("KB_MASTER_KEK_B64", kek_b64)
    summary_empty = run_scheduled_backup_pass(
        backup_dir=backup_dir,
        config_path=sched_path,
        attachments_dir=att_dir,
        keyring_path=keyring_path,
    )
    assert summary_empty is not None
    assert summary_empty.manifest.workspaces_count == 0
    assert verify_backup(summary_empty.archive_path, RawKeySource(kek_bytes)).workspaces_count == 0

    # 2. Standalone superuser fallback via DATABASE_URL when backup/migrator env vars are unset
    monkeypatch.delenv("KB_MIGRATOR_DATABASE_URL")
    monkeypatch.setenv("DATABASE_URL", pg_backup_dbs["superuser_url"])
    get_settings.cache_clear()
    await _seed_workspaces(pg_backup_dbs["superuser_url"], 1)
    summary_super = run_scheduled_backup_pass(
        backup_dir=backup_dir,
        config_path=sched_path,
        attachments_dir=att_dir,
        keyring_path=keyring_path,
    )
    assert summary_super is not None
    assert summary_super.manifest.workspaces_count == 1

    # 3. Legacy BackupManifest.from_dict without workspaces_count remains compatible
    legacy_dict = summary_super.manifest.to_dict()
    legacy_dict.pop("workspaces_count", None)
    parsed_legacy = BackupManifest.from_dict(legacy_dict)
    assert parsed_legacy.workspaces_count is None

    # 4. Async run_scheduled_backup() catches BackupError without crashing background loop
    monkeypatch.setenv("DATABASE_URL", pg_backup_dbs["app_url"])
    get_settings.cache_clear()
    with (
        patch("kanban.jobs.scheduled_backup.resolve_schedule_path", return_value=sched_path),
        patch(
            "kanban.jobs.scheduled_backup.get_backup_schedule",
            return_value={"enabled": True, "next_run_at": "2000-01-01T00:00:00+00:00"},
        ),
        patch("kanban.jobs.scheduled_backup.resolve_backup_dir", return_value=backup_dir),
        patch("kanban.jobs.scheduled_backup.resolve_attachments_dir", return_value=att_dir),
        patch("kanban.jobs.scheduled_backup.resolve_keyring_path", return_value=keyring_path),
    ):
        await run_scheduled_backup(None)

    # Disabled and future-scheduled runs exit early without triggering backup pass
    with patch(
        "kanban.jobs.scheduled_backup.get_backup_schedule",
        return_value={"enabled": False, "next_run_at": None},
    ):
        await run_scheduled_backup(None)

    future_ts = (datetime.now(UTC) + timedelta(hours=2)).isoformat()
    with (
        patch(
            "kanban.jobs.scheduled_backup.get_backup_schedule",
            return_value={"enabled": True, "next_run_at": future_ts},
        ),
        patch("kanban.jobs.scheduled_backup.run_scheduled_backup_pass") as spy_pass,
    ):
        await run_scheduled_backup(None)
        spy_pass.assert_not_called()


# ---------------------------------------------------------------------------
# 4. Resource, Concurrency & Boundary Limits
# ---------------------------------------------------------------------------


@pytest.mark.asyncio
async def test_case_4_savepoint_force_rls_role_verification_and_retention_boundaries(
    db_conn: AsyncConnection,
    pg_backup_dbs: dict[str, str],
    monkeypatch: pytest.MonkeyPatch,
    tmp_path: Path,
) -> None:
    """SAVEPOINT-isolated FORCE RLS check, exact retention_count boundary, and temp cleanup."""
    # 1. Verify SAVEPOINT-isolated kanban_app vs kanban_migrator visibility & role check
    ws_id = uuid.uuid4()
    await db_conn.execute(
        text("INSERT INTO workspaces (id, slug, name) VALUES (:id, :slug, :name);"),
        {"id": ws_id, "slug": f"sp-{ws_id.hex[:8]}", "name": "Savepoint Tenant"},
    )
    # Confirm migrator (BYPASSRLS) passes role assertion & sees row
    await db_conn.execute(text("SET LOCAL ROLE kanban_migrator;"))
    assert await _assert_backup_role_bypass_rls(db_conn) == "kanban_migrator"
    mig_count = (await db_conn.execute(text("SELECT count(*) FROM workspaces;"))).scalar_one()
    assert mig_count >= 1
    await db_conn.execute(text("RESET ROLE;"))

    # Confirm kanban_app (NOBYPASSRLS + FORCE RLS) sees 0 rows and fails role assertion
    await db_conn.execute(text("SET LOCAL ROLE kanban_app;"))
    app_count = (await db_conn.execute(text("SELECT count(*) FROM workspaces;"))).scalar_one()
    assert app_count == 0
    with pytest.raises(BackupError, match="BYPASSRLS or SUPERUSER"):
        await _assert_backup_role_bypass_rls(db_conn)
    await db_conn.execute(text("RESET ROLE;"))

    # 2. Exact retention_count boundary (retention - 1 -> 0 pruned; retention -> 1 pruned)
    _clear_backup_env(monkeypatch)
    _ensure_pg_client_bins(monkeypatch, tmp_path)
    await _seed_workspaces(pg_backup_dbs["superuser_url"], 1)

    data_dir = tmp_path / "boundary_data"
    backup_dir = data_dir / "backups"
    att_dir = data_dir / "attachments"
    att_dir.mkdir(parents=True, exist_ok=True)
    keyring_path = data_dir / "secrets" / "keyring.json"
    kek_b64, _ = _write_test_keyring(keyring_path)
    sched_path = data_dir / "backup_schedule.json"
    update_backup_schedule(
        enabled=True,
        interval_hours=24,
        retention_count=3,
        config_path=sched_path,
    )

    monkeypatch.setenv("KANBAN_BACKUP_DATABASE_URL", pg_backup_dbs["migrator_url"])
    monkeypatch.setenv("KB_MASTER_KEK_B64", kek_b64)

    _seed_existing_backups(backup_dir, 2)  # 2 existing + 1 new = 3 == retention_count -> 0 pruned
    s1 = run_scheduled_backup_pass(
        backup_dir=backup_dir,
        config_path=sched_path,
        attachments_dir=att_dir,
        keyring_path=keyring_path,
    )
    assert s1 is not None
    assert len(list_backups(backup_dir)) == 3

    # Adding 1 more makes 4 > 3 -> prunes exactly 1
    await asyncio.sleep(1.05)  # ensure distinct second-level timestamp filename
    s2 = run_scheduled_backup_pass(
        backup_dir=backup_dir,
        config_path=sched_path,
        attachments_dir=att_dir,
        keyring_path=keyring_path,
    )
    assert s2 is not None
    assert s2.archive_path.name != s1.archive_path.name
    assert len(list_backups(backup_dir)) == 3

    # 3. Clean temp directory cleanup on parity abort
    temp_stage_parent = tmp_path / "stage_parent"
    temp_stage_parent.mkdir()
    monkeypatch.setenv("TMPDIR", str(temp_stage_parent))
    with (
        patch("kanban.ops.backup_service._count_dumped_workspaces", return_value=0),
        pytest.raises(BackupError, match="tenant row parity check failed"),
    ):
        create_backup(
            db_url=pg_backup_dbs["migrator_url"],
            out_path=tmp_path / "aborted.kbbak",
            key_source=RawKeySource(b"\x77" * 32),
        )
    assert not (tmp_path / "aborted.kbbak").exists()
    assert list(temp_stage_parent.glob("kb_backup_work_*")) == []
    assert _verify_dumped_workspace_parity(tmp_path / "nonexistent", None) is None
    assert _verify_dumped_workspace_parity(tmp_path / "nonexistent", 0) == 0


@pytest.mark.asyncio
async def test_case_4_missing_pg_roles_row_fails_closed() -> None:
    """_assert_backup_role_bypass_rls fails closed when pg_roles returns None/False."""
    mock_conn = MagicMock()
    mock_result = MagicMock()
    mock_result.mappings.return_value.one.return_value = {
        "role_name": "ghost_role",
        "can_bypass": None,
    }

    async def _fake_execute(*_args: Any, **_kwargs: Any) -> Any:  # noqa: ANN401
        return mock_result

    mock_conn.execute = _fake_execute
    with pytest.raises(BackupError, match="ghost_role"):
        await _assert_backup_role_bypass_rls(mock_conn)
