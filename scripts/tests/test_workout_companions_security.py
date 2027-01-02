# Copyright 2026 Kanban Platform Contributors
# Apache-2.0 License. See LICENSE for details.
"""Security unit tests for KAN-982: testdb scripts, demo SQL, and workout companions."""

from __future__ import annotations

import base64
import hashlib
import io
import json
import os
import shutil
import ssl
import stat
import subprocess
import tempfile
import urllib.error
import urllib.parse
import urllib.request
from pathlib import Path
from typing import TYPE_CHECKING, Any
from unittest.mock import MagicMock

import asyncpg  # type: ignore[import-untyped]
import httpx
import joserfc.jwk
import joserfc.jwt
import pytest
from cryptography.hazmat.primitives import serialization

from scripts import oidc_jwks_companion as oidc_comp
from scripts import slice1_live_companions as s1_comp

if TYPE_CHECKING:
    from sqlalchemy.ext.asyncio import AsyncEngine

REPO_ROOT = Path(__file__).resolve().parents[2]
SEED_SQL_PATH = REPO_ROOT / "examples" / "sparkle" / "seed_rls_demo.sql"
TESTDB_UP = REPO_ROOT / "scripts" / "testdb_up.sh"
TESTDB_DOWN = REPO_ROOT / "scripts" / "testdb_down.sh"
COMPOSE_TEST = REPO_ROOT / "docker-compose.test.yml"
CAPTURE_MJS = REPO_ROOT / "scripts" / "capture_kan413_screenshots.mjs"

DEMO_WS_ID = "00000000-0000-0000-0000-000000000001"
OTHER_WS_ID = "00000000-0000-0000-0000-000000000099"


# ---------------------------------------------------------------------------
# 1. Demo RLS SQL (examples/sparkle/seed_rls_demo.sql)
# ---------------------------------------------------------------------------


def test_seed_rls_demo_sql_static_hardening() -> None:
    """Verify mandatory demo warnings, workspace isolation, owner, and REVOKE."""
    sql = SEED_SQL_PATH.read_text(encoding="utf-8")
    assert "LOCAL HERMETIC DEMO ONLY" in sql
    assert "OR p_workspace_id IS NULL" not in sql
    assert "DROP FUNCTION IF EXISTS public.lookup_principal_by_handle(text);" in sql
    assert "lookup_principal_by_handle(p_workspace_id uuid, p_handle text)" in sql
    assert "ALTER FUNCTION public.lookup_principal_by_handle(uuid, text) OWNER TO kanban_migrator;" in sql
    assert "REVOKE ALL ON FUNCTION public.lookup_principal_by_handle(uuid, text) FROM PUBLIC;" in sql
    assert "ALTER FUNCTION public.lookup_project_by_identifier(uuid, text) OWNER TO kanban_migrator;" in sql
    assert "REVOKE ALL ON FUNCTION public.lookup_project_by_identifier(uuid, text) FROM PUBLIC;" in sql
    assert "NOT rolbypassrls" in sql


@pytest.mark.asyncio
async def test_seed_rls_demo_sql_live_isolation_and_grants(pg_worker_db: AsyncEngine) -> None:
    """Apply seed_rls_demo.sql and verify strict workspace isolation and privileges."""
    socket_dir = str(pg_worker_db.url.query.get("host", "/tmp/kb-pgsock"))
    db_name = str(pg_worker_db.url.database)
    raw_conn = await asyncpg.connect(user="kanban_test", database=db_name, host=socket_dir)
    try:
        # Execute seed in a transaction we inspect then leave clean via db rollback?
        # pg_worker_db is isolated per worker and we drop the demo rows via ROLLBACK below.
        seed_sql = SEED_SQL_PATH.read_text(encoding="utf-8")
        # Strip outer BEGIN;/COMMIT; so we can wrap cleanly in a rolled-back transaction.
        body_sql = "\n".join(
            line for line in seed_sql.splitlines() if line.strip() not in {"BEGIN;", "COMMIT;"}
        )
        tx = raw_conn.transaction()
        await tx.start()
        try:
            await raw_conn.execute(body_sql)

            # 1-arg legacy function must be removed.
            legacy = await raw_conn.fetchval(
                "SELECT count(*) FROM pg_proc p JOIN pg_namespace n ON n.oid = p.pronamespace "
                "WHERE n.nspname = 'public' AND p.proname = 'lookup_principal_by_handle' "
                "AND p.pronargs = 1"
            )
            assert legacy == 0

            # Function owners must be explicit (kanban_migrator) and PUBLIC revoked.
            for sig in (
                "public.lookup_principal_by_handle(uuid, text)",
                "public.lookup_project_by_identifier(uuid, text)",
            ):
                owner = await raw_conn.fetchval(
                    "SELECT pg_catalog.pg_get_userbyid(p.proowner) "
                    "FROM pg_proc p WHERE p.oid = $1::regprocedure",
                    sig,
                )
                assert owner == "kanban_migrator"
                pub_exec = await raw_conn.fetchval(
                    "SELECT has_function_privilege('public', $1::regprocedure, 'EXECUTE')",
                    sig,
                )
                assert pub_exec is False
                app_exec = await raw_conn.fetchval(
                    "SELECT has_function_privilege('kanban_app', $1::regprocedure, 'EXECUTE')",
                    sig,
                )
                assert app_exec is True

            # Verify app_rls_reader is non-privileged and NOBYPASSRLS.
            role_row = await raw_conn.fetchrow(
                "SELECT rolsuper, rolcreatedb, rolcreaterole, rolreplication, rolbypassrls "
                "FROM pg_roles WHERE rolname = 'app_rls_reader'"
            )
            assert role_row is not None
            assert not any(role_row.values())

            # Verify strict workspace isolation under kanban_app.
            await raw_conn.execute("SET LOCAL ROLE kanban_app")
            ok_user = await raw_conn.fetch(
                "SELECT id, workspace_id, display_name FROM public.lookup_principal_by_handle($1::uuid, '@adam')",
                DEMO_WS_ID,
            )
            assert len(ok_user) == 1
            assert ok_user[0]["display_name"] == "adam"

            null_user = await raw_conn.fetch(
                "SELECT * FROM public.lookup_principal_by_handle(NULL::uuid, '@adam')"
            )
            assert null_user == []

            other_user = await raw_conn.fetch(
                "SELECT * FROM public.lookup_principal_by_handle($1::uuid, '@adam')",
                OTHER_WS_ID,
            )
            assert other_user == []

            ok_proj = await raw_conn.fetch(
                "SELECT id, workspace_id, identifier FROM public.lookup_project_by_identifier($1::uuid, 'KAN')",
                DEMO_WS_ID,
            )
            assert len(ok_proj) == 1
            assert ok_proj[0]["identifier"] == "KAN"

            null_proj = await raw_conn.fetch(
                "SELECT * FROM public.lookup_project_by_identifier(NULL::uuid, 'KAN')"
            )
            assert null_proj == []

            other_proj = await raw_conn.fetch(
                "SELECT * FROM public.lookup_project_by_identifier($1::uuid, 'KAN')",
                OTHER_WS_ID,
            )
            assert other_proj == []
        finally:
            await tx.rollback()
    finally:
        await raw_conn.close()


# ---------------------------------------------------------------------------
# 2. testdb_up.sh, testdb_down.sh, and docker-compose.test.yml
# ---------------------------------------------------------------------------


def test_testdb_scripts_and_compose_static_hardening() -> None:
    """Verify insecure chmod/trust/--volumes-from patterns are eliminated."""
    up_src = TESTDB_UP.read_text(encoding="utf-8")
    down_src = TESTDB_DOWN.read_text(encoding="utf-8")
    compose_src = COMPOSE_TEST.read_text(encoding="utf-8")

    for name, src in (("testdb_up.sh", up_src), ("docker-compose.test.yml", compose_src)):
        code_lines = "\n".join(
            line for line in src.splitlines() if not line.lstrip().startswith("#")
        )
        assert "0777" not in code_lines, f"{name} still contains 0777"
        assert "POSTGRES_HOST_AUTH_METHOD=trust" not in code_lines, (
            f"{name} still uses trust auth"
        )
        assert "POSTGRES_HOST_AUTH_METHOD: trust" not in code_lines, (
            f"{name} still uses trust auth"
        )
        assert "--volumes-from" not in code_lines, f"{name} still uses --volumes-from"

    assert "--rm" in up_src
    assert "--cap-drop=ALL" in up_src
    assert "--security-opt=no-new-privileges:true" in up_src
    assert "--memory=" in up_src
    assert "--pids-limit=" in up_src
    assert "--cpus=" in up_src
    assert 'unix_socket_permissions=0${SOCK_MODE}' in up_src
    assert "KB_TEST_PG_SOCK_MODE" in up_src
    assert "listen_addresses=" in up_src
    assert "GITHUB_ENV" in up_src
    assert "KB_TEST_PGHOST" in up_src
    assert "KB_TEST_PGSOCKET_DIR" in up_src
    assert "|| [[ -d" not in up_src

    assert 'cap_drop: ["ALL"]' in compose_src
    assert 'no-new-privileges:true' in compose_src
    assert "mem_limit:" in compose_src
    assert "pids_limit:" in compose_src
    assert "cpus:" in compose_src
    assert "unix_socket_permissions=${KB_TEST_PG_SOCK_MODE:-0700}" in compose_src
    assert "listen_addresses=" in compose_src
    assert "scram-sha-256" in compose_src

    assert "^[a-z0-9-]+$" in down_src
    assert ".pg_container_name" in down_src
    assert ".pg_cfg_dir" in down_src


@pytest.mark.parametrize("bad_job", ["../evil", "UPPER", "job;id", "job_name", "a b"])
def test_testdb_rejects_invalid_ci_job_name(bad_job: str) -> None:
    """Both testdb_up.sh and testdb_down.sh reject invalid CI_JOB_NAME values."""
    env = os.environ.copy()
    env["CI_JOB_NAME"] = bad_job
    env.pop("CI", None)
    for script in (TESTDB_UP, TESTDB_DOWN):
        res = subprocess.run(["bash", str(script)], env=env, capture_output=True, text=True)
        assert res.returncode != 0
        assert "Invalid CI_JOB_NAME" in res.stderr


@pytest.mark.parametrize(
    "bad_dir",
    [
        "relative/path",
        "/tmp/bad/../traversal",
        "/tmp/bad:colon",
        "/tmp/bad space",
        "/tmp/bad;cmd",
    ],
)
def test_testdb_up_rejects_invalid_socket_dir(bad_dir: str) -> None:
    """testdb_up.sh rejects relative, traversal, and metacharacter socket paths."""
    env = os.environ.copy()
    env["CI_JOB_NAME"] = "sec-unit"
    env["KB_TEST_PGSOCKET_DIR"] = bad_dir
    env.pop("CI", None)
    res = subprocess.run(["bash", str(TESTDB_UP)], env=env, capture_output=True, text=True)
    assert res.returncode != 0
    assert "Invalid" in res.stderr


def test_testdb_up_rejects_symlink_and_loose_mode_socket_dir(tmp_path: Path) -> None:
    """testdb_up.sh refuses symlink socket dirs and directories looser than 0700."""
    target = tmp_path / "real"
    target.mkdir(mode=0o700)
    link = tmp_path / "sock-link"
    link.symlink_to(target)

    env = os.environ.copy()
    env["CI_JOB_NAME"] = "sec-unit"
    env["KB_TEST_PGSOCKET_DIR"] = str(link)
    env.pop("CI", None)
    res_link = subprocess.run(["bash", str(TESTDB_UP)], env=env, capture_output=True, text=True)
    assert res_link.returncode != 0
    assert "symlink" in res_link.stderr.lower()

    loose = tmp_path / "loose-sock"
    loose.mkdir(mode=0o755)
    os.chmod(loose, 0o755)
    env["KB_TEST_PGSOCKET_DIR"] = str(loose)
    res_loose = subprocess.run(["bash", str(TESTDB_UP)], env=env, capture_output=True, text=True)
    assert res_loose.returncode != 0
    assert "0700" in res_loose.stderr

    # Ancestor/parent symlink escape must also be rejected before any mkdir/chmod.
    parent_link = tmp_path / "parent-link"
    parent_link.symlink_to(target)
    nested_under_link = parent_link / "child-sock"
    env["KB_TEST_PGSOCKET_DIR"] = str(nested_under_link)
    res_parent = subprocess.run(["bash", str(TESTDB_UP)], env=env, capture_output=True, text=True)
    assert res_parent.returncode != 0
    assert "symlink" in res_parent.stderr.lower()
    assert not (target / "child-sock").exists()

    # testdb_down.sh must refuse to rm -rf a CFG_DIR behind an ancestor symlink.
    sock_dir = tmp_path / "clean-sock"
    sock_dir.mkdir(mode=0o700)
    victim_dir = target / "victim-cfg"
    victim_dir.mkdir(mode=0o700)
    (victim_dir / "keep.txt").write_text("do-not-delete", encoding="utf-8")
    (sock_dir / ".pg_cfg_dir").write_text(str(parent_link / "victim-cfg"), encoding="utf-8")
    fake_bin = tmp_path / "bin"
    fake_bin.mkdir(mode=0o700)
    fake_docker = fake_bin / "docker"
    fake_docker.write_text("#!/usr/bin/env bash\nexit 0\n", encoding="utf-8")
    fake_docker.chmod(0o755)
    down_env = os.environ.copy()
    for key in ("COMPOSE_PROJECT_NAME", "GITHUB_RUN_ID", "GITHUB_RUN_ATTEMPT", "KB_TEST_RUN_ID"):
        down_env.pop(key, None)
    down_env["CI_JOB_NAME"] = "sec-unit"
    down_env["KB_TEST_PGSOCKET_DIR"] = str(sock_dir)
    down_env["PATH"] = f"{fake_bin}:{down_env.get('PATH', '')}"
    res_down = subprocess.run(
        ["bash", str(TESTDB_DOWN)],
        cwd=tmp_path,
        env=down_env,
        capture_output=True,
        text=True,
    )
    assert res_down.returncode == 0
    assert (victim_dir / "keep.txt").exists()


def test_testdb_down_preserves_unrelated_local_sock_and_cfg_dirs(tmp_path: Path) -> None:
    """testdb_down.sh must not wipe cwd .kb-pgsock or other jobs' .kb-pgcfg-* dirs."""
    sock_dir = tmp_path / "isolated-sock"
    sock_dir.mkdir(mode=0o700)

    local_sock = tmp_path / ".kb-pgsock"
    local_sock.mkdir(mode=0o700)
    local_sock_sentinel = local_sock / "sentinel"
    local_sock_sentinel.write_text("keep-sock", encoding="utf-8")

    other_cfg = tmp_path / ".kb-pgcfg-kanban-pg-test-other"
    other_cfg.mkdir(mode=0o700)
    other_cfg_sentinel = other_cfg / "sentinel"
    other_cfg_sentinel.write_text("keep-cfg", encoding="utf-8")

    fake_bin = tmp_path / "bin"
    fake_bin.mkdir(mode=0o700)
    fake_docker = fake_bin / "docker"
    fake_docker.write_text("#!/usr/bin/env bash\nexit 0\n", encoding="utf-8")
    fake_docker.chmod(0o755)

    env = os.environ.copy()
    for key in ("COMPOSE_PROJECT_NAME", "GITHUB_RUN_ID", "GITHUB_RUN_ATTEMPT", "KB_TEST_RUN_ID"):
        env.pop(key, None)
    env["CI_JOB_NAME"] = "sec-unit"
    env["KB_TEST_PGSOCKET_DIR"] = str(sock_dir)
    env["PATH"] = f"{fake_bin}:{env.get('PATH', '')}"

    res = subprocess.run(
        ["bash", str(TESTDB_DOWN)],
        cwd=tmp_path,
        env=env,
        capture_output=True,
        text=True,
    )
    assert res.returncode == 0
    assert local_sock_sentinel.exists()
    assert other_cfg_sentinel.exists()


def test_testdb_up_rejects_invalid_run_id() -> None:
    """Both testdb scripts reject invalid KB_TEST_RUN_ID values."""
    env = os.environ.copy()
    env["CI_JOB_NAME"] = "sec-unit"
    env["KB_TEST_RUN_ID"] = "bad_run;id"
    for script in (TESTDB_UP, TESTDB_DOWN):
        res = subprocess.run(["bash", str(script)], env=env, capture_output=True, text=True)
        assert res.returncode != 0
        assert "KB_TEST_RUN_ID" in res.stderr


# ---------------------------------------------------------------------------
# 3. capture_kan413_screenshots.mjs
# ---------------------------------------------------------------------------


def test_capture_screenshots_rejects_argv_secrets_and_bad_inputs(tmp_path: Path) -> None:
    """Screenshot script rejects cookies in argv, bad URLs, and malformed stdin."""
    out1 = str(tmp_path / "o1")
    out2 = str(tmp_path / "o2")

    # Legacy 5-arg invocation with cookie/csrf in argv MUST be rejected.
    legacy = subprocess.run(
        ["node", str(CAPTURE_MJS), "http://127.0.0.1:18413", "secret-cookie", "secret-csrf", out1, out2],
        input="",
        capture_output=True,
        text=True,
    )
    assert legacy.returncode == 2
    assert "argv" in legacy.stderr.lower()

    # Flag-style secret in argv rejected.
    flagged = subprocess.run(
        ["node", str(CAPTURE_MJS), "http://127.0.0.1:18413", "--cookie=kb_session=abc", out2],
        input="",
        capture_output=True,
        text=True,
    )
    assert flagged.returncode == 2
    assert "kb_session=abc" not in flagged.stderr

    # Additional sensitive flags/key=value args in argv rejected without echoing values.
    for sensitive_arg in (
        "--admin-cookie=super-secret-cookie",
        "--admin-csrf=super-secret-csrf",
        "--token=super-secret-token",
        "--secret=super-secret-val",
        "--password=super-secret-pw",
        "cookie=super-secret-inline",
        "Authorization=Bearer super-secret-bearer",
        "-c",
        "out=with-equals",
    ):
        res = subprocess.run(
            ["node", str(CAPTURE_MJS), "http://127.0.0.1:18413", sensitive_arg, out2],
            input="",
            capture_output=True,
            text=True,
        )
        assert res.returncode == 2, f"Expected exit 2 for argv {sensitive_arg!r}"
        assert "super-secret" not in res.stderr

    # Non-loopback host rejected.
    bad_host = subprocess.run(
        ["node", str(CAPTURE_MJS), "https://evil.example.com", out1, out2],
        input=json.dumps({"admin_cookie": "c", "admin_csrf": "t"}),
        capture_output=True,
        text=True,
    )
    assert bad_host.returncode == 2
    assert "loopback" in bad_host.stderr.lower()

    # Invalid URL rejected.
    bad_url = subprocess.run(
        ["node", str(CAPTURE_MJS), "not-a-url", out1, out2],
        input=json.dumps({"admin_cookie": "c", "admin_csrf": "t"}),
        capture_output=True,
        text=True,
    )
    assert bad_url.returncode == 2

    # Empty stdin without env vars rejected.
    empty_in = subprocess.run(
        ["node", str(CAPTURE_MJS), "http://127.0.0.1:18413", out1, out2],
        input="",
        capture_output=True,
        text=True,
    )
    assert empty_in.returncode == 2
    assert "missing" in empty_in.stderr.lower()

    # Malformed JSON on stdin rejected without echoing secret.
    bad_json = subprocess.run(
        ["node", str(CAPTURE_MJS), "http://127.0.0.1:18413", out1, out2],
        input="{not-json-secret-value",
        capture_output=True,
        text=True,
    )
    assert bad_json.returncode == 2
    assert "not-json-secret-value" not in bad_json.stderr

    # Oversized stdin (> 64 KiB) rejected.
    huge = subprocess.run(
        ["node", str(CAPTURE_MJS), "http://127.0.0.1:18413", out1, out2],
        input="x" * (70 * 1024),
        capture_output=True,
        text=True,
    )
    assert huge.returncode == 2
    assert "exceeded" in huge.stderr.lower()


# ---------------------------------------------------------------------------
# 4. kan413_workout_runner.py helpers
# ---------------------------------------------------------------------------


def test_kan413_workout_runner_security_helpers(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Verify CSPRNG keys, 0o700 dirs, 0o600 O_NOFOLLOW log, argv-free cmd, kill fallback."""
    monkeypatch.delenv("KANBAN_MASTER_KEK", raising=False)
    monkeypatch.delenv("KANBAN_AUTH_PEPPER", raising=False)
    monkeypatch.delenv("KANBAN_SESSION_HMAC_KEY", raising=False)
    monkeypatch.delenv("KB_TEST_PGHOST", raising=False)

    import importlib

    from scripts import kan413_workout_runner as runner

    importlib.reload(runner)

    for env_name, forbidden_byte in (
        ("KANBAN_MASTER_KEK", b"m" * 32),
        ("KANBAN_AUTH_PEPPER", b"p" * 32),
        ("KANBAN_SESSION_HMAC_KEY", b"s" * 32),
    ):
        raw = base64.urlsafe_b64decode(os.environ[env_name])
        assert len(raw) == 32
        assert raw != forbidden_byte

    # Private temp dir is 0o700.
    priv_dir = runner.create_private_temp_dir("kan982-test-")
    try:
        assert stat.S_IMODE(priv_dir.stat().st_mode) == 0o700
    finally:
        shutil.rmtree(priv_dir, ignore_errors=True)

    # Private log file is 0o600 and refuses overwrite / symlink.
    log_path = tmp_path / "server.log"
    handle = runner.open_private_log_file(log_path)
    try:
        assert isinstance(handle, io.TextIOWrapper)
        handle.write("ok\n")
    finally:
        handle.close()
    assert stat.S_IMODE(log_path.stat().st_mode) == 0o600
    with pytest.raises(FileExistsError):
        runner.open_private_log_file(log_path)

    sym_log = tmp_path / "sym.log"
    sym_log.symlink_to(tmp_path / "target.log")
    with pytest.raises((FileExistsError, OSError)):
        runner.open_private_log_file(sym_log)

    # Screenshot command omits secrets; stdin payload contains JSON credentials.
    cmd = runner.build_screenshot_command("http://127.0.0.1:18413", "/o1", "/o2")
    assert len(cmd) == 5
    payload = json.loads(runner.build_screenshot_stdin_payload("tok-cookie", "tok-csrf"))
    assert payload == {"admin_cookie": "tok-cookie", "admin_csrf": "tok-csrf"}
    assert "tok-cookie" not in " ".join(cmd)
    assert "tok-csrf" not in " ".join(cmd)

    # resolve_pg_socket_dir creates 0o700 dir when unset, reuses when set.
    sock_str, owned = runner.resolve_pg_socket_dir()
    assert owned is not None
    try:
        assert stat.S_IMODE(owned.stat().st_mode) == 0o700
        reused_str, reused_owned = runner.resolve_pg_socket_dir()
        assert reused_str == sock_str
        assert reused_owned is None
    finally:
        shutil.rmtree(owned, ignore_errors=True)

    # terminate_process handles None, clean exit, and TimeoutExpired kill fallback.
    runner.terminate_process(None)
    clean_proc = MagicMock()
    runner.terminate_process(clean_proc, timeout=1.0)
    clean_proc.terminate.assert_called_once()
    clean_proc.wait.assert_called_once_with(timeout=1.0)
    clean_proc.kill.assert_not_called()

    stuck_proc = MagicMock()
    stuck_proc.wait.side_effect = [subprocess.TimeoutExpired("srv", 1.0), 0]
    runner.terminate_process(stuck_proc, timeout=1.0)
    stuck_proc.terminate.assert_called_once()
    stuck_proc.kill.assert_called_once()
    assert stuck_proc.wait.call_count == 2


@pytest.mark.asyncio
async def test_kan413_run_workouts_finally_cleans_owned_temp_dir_on_exception(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Verify run_workouts() finally block removes owned temp socket dir on exception."""
    from unittest.mock import AsyncMock, patch

    from scripts import kan413_workout_runner as runner

    monkeypatch.delenv("KB_TEST_PGHOST", raising=False)
    created_dirs: list[Path] = []
    real_resolve = runner.resolve_pg_socket_dir

    def _tracking_resolve() -> tuple[str, Path | None]:
        sock, owned = real_resolve()
        if owned is not None:
            assert stat.S_IMODE(owned.stat().st_mode) == 0o700
            created_dirs.append(owned)
        return sock, owned

    with (
        patch.object(runner, "resolve_pg_socket_dir", side_effect=_tracking_resolve),
        patch.object(
            runner,
            "setup_database",
            new=AsyncMock(side_effect=RuntimeError("simulated setup failure")),
        ),
        pytest.raises(RuntimeError, match="simulated setup failure"),
    ):
        await runner.run_workouts()

    assert len(created_dirs) == 1
    assert not created_dirs[0].exists()


@pytest.mark.asyncio
async def test_kan413_run_workouts_finally_closes_client_log_and_engine(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Verify run_workouts() finally closes client, server_log, and db engine on failure."""
    from unittest.mock import AsyncMock, patch

    from scripts import kan413_workout_runner as runner

    monkeypatch.delenv("KB_TEST_PGHOST", raising=False)
    mock_engine = MagicMock()
    mock_engine.dispose = AsyncMock()
    mock_client = MagicMock()
    mock_client.get.return_value = MagicMock(status_code=200)
    mock_client.post.side_effect = RuntimeError("post boom")
    created_log_dirs: list[Path] = []
    real_create_dir = runner.create_private_temp_dir

    def _track_dir(prefix: str) -> Path:
        p = real_create_dir(prefix)
        if prefix == "kan413-logs-":
            created_log_dirs.append(p)
        return p

    fake_db = {
        "engine": mock_engine,
        "workspace_id": "ws-1",
        "admin_cookie": "c",
        "admin_csrf": "t",
        "proj_cookie": "pc",
        "proj_csrf": "pt",
    }
    with (
        patch.object(runner, "setup_database", new=AsyncMock(return_value=fake_db)),
        patch.object(runner, "create_private_temp_dir", side_effect=_track_dir),
        patch.object(runner.subprocess, "Popen", return_value=MagicMock()),
        patch.object(runner.time, "sleep", return_value=None),
        patch.object(runner.httpx, "Client", return_value=mock_client),
        pytest.raises(RuntimeError, match="post boom"),
    ):
        await runner.run_workouts()

    mock_client.close.assert_called_once()
    mock_engine.dispose.assert_awaited_once()
    assert len(created_log_dirs) == 1
    assert not created_log_dirs[0].exists()


# ---------------------------------------------------------------------------
# 5. oidc_jwks_companion.py
# ---------------------------------------------------------------------------


def test_oidc_companion_cert_perms_and_symlink_protection(tmp_path: Path) -> None:
    """Cert generation enforces 0o700 dir, 0o600 keys, and refuses symlinks."""
    cert_dir = tmp_path / "certs"
    ca_crt, srv_key, srv_crt = oidc_comp.generate_ca_and_server_certs(cert_dir)
    assert stat.S_IMODE(cert_dir.stat().st_mode) == 0o700
    assert stat.S_IMODE((cert_dir / "ca.key").stat().st_mode) == 0o600
    assert stat.S_IMODE(srv_key.stat().st_mode) == 0o600
    assert stat.S_IMODE(ca_crt.stat().st_mode) == 0o644
    assert stat.S_IMODE(srv_crt.stat().st_mode) == 0o644

    # Symlink dir rejected.
    sym_dir = tmp_path / "sym-certs"
    sym_dir.symlink_to(cert_dir)
    with pytest.raises(ValueError, match="symlink"):
        oidc_comp.generate_ca_and_server_certs(sym_dir)

    # Non-directory path rejected.
    not_dir = tmp_path / "file"
    not_dir.write_text("x", encoding="utf-8")
    with pytest.raises(ValueError, match="not a directory"):
        oidc_comp._ensure_private_dir(not_dir)

    # Pre-write symlink rejected.
    sym_file = tmp_path / "server.key"
    sym_file.symlink_to(tmp_path / "target.key")
    with pytest.raises(ValueError, match="refusing to overwrite symlink"):
        oidc_comp._write_file_atomic(sym_file, b"secret", mode=0o600)

    # Atomic writer cleans up temp file when replace fails or symlink appears mid-write.
    fail_target = tmp_path / "fail.key"
    from unittest.mock import patch

    with (
        patch.object(oidc_comp.os, "replace", side_effect=OSError("disk full")),
        pytest.raises(OSError, match="disk full"),
    ):
        oidc_comp._write_file_atomic(fail_target, b"secret", mode=0o600)
    assert list(tmp_path.glob(".fail.key.*")) == []

    race_target = tmp_path / "race.key"
    real_is_symlink = oidc_comp.Path.is_symlink
    calls = {"n": 0}

    def _race_symlink(self: Path) -> bool:
        if self == race_target:
            calls["n"] += 1
            return calls["n"] >= 2
        return real_is_symlink(self)

    with (
        patch.object(oidc_comp.Path, "is_symlink", _race_symlink),
        pytest.raises(ValueError, match="symlink"),
    ):
        oidc_comp._write_file_atomic(race_target, b"secret", mode=0o600)
    assert list(tmp_path.glob(".race.key.*")) == []


def test_oidc_companion_validate_mint_payload_and_reserved_claims(tmp_path: Path) -> None:
    """Allowlist kwargs strictly and block reserved JWT claim overrides."""
    assert oidc_comp._validate_mint_payload(
        {"sub": "s1", "aud": "a1", "iss": "https://127.0.0.1:1", "exp_in": 120, "extra_claims": {"role": "ci"}}
    ) == {
        "sub": "s1",
        "aud": "a1",
        "iss": "https://127.0.0.1:1",
        "ttl_seconds": 120,
        "extra_claims": {"role": "ci"},
    }
    assert oidc_comp._validate_mint_payload({"extra_claims": None}) == {}

    for bad in (
        ["not-a-dict"],
        {"unknown_kwarg": "x"},
        {"sub": ""},
        {"sub": 123},
        {"sub": "a" * 600},
        {"ttl_seconds": 60, "exp_in": 60},
        {"ttl_seconds": True},
        {"ttl_seconds": "60"},
        {"ttl_seconds": 0},
        {"ttl_seconds": 999_999},
        {"extra_claims": "not-a-dict"},
        {"extra_claims": {"sub": "override"}},
        {"extra_claims": {"iss": "evil"}},
    ):
        with pytest.raises(ValueError):
            oidc_comp._validate_mint_payload(bad)

    state = oidc_comp.OidcCompanionState(tmp_path / "state-certs")
    with pytest.raises(ValueError, match="ttl_seconds"):
        state.mint_jwt(ttl_seconds=0)
    with pytest.raises(ValueError, match="ttl_seconds"):
        state.mint_jwt(ttl_seconds=True)
    with pytest.raises(ValueError, match="reserved claim"):
        state.mint_jwt(extra_claims={"aud": "spoofed"})

    tok = state.mint_jwt(extra_claims={"workflow": "ci"})
    rsa_pub = joserfc.jwk.RSAKey.import_key(
        state.signing_key.public_key().public_bytes(
            encoding=serialization.Encoding.PEM,
            format=serialization.PublicFormat.SubjectPublicKeyInfo,
        ),
        {"kid": oidc_comp.KEY_ID},
    )
    decoded = joserfc.jwt.decode(tok, rsa_pub)
    assert decoded.claims["workflow"] == "ci"
    assert state.verify_mint_auth(f"Bearer {state.mint_auth_token}", None) is True
    assert state.verify_mint_auth(None, state.mint_auth_token) is True
    assert state.verify_mint_auth("Bearer wrong", None) is False
    assert state.verify_mint_auth(None, None) is False


@pytest.mark.enable_socket
@pytest.mark.allow_hosts(["127.0.0.1"])
def test_oidc_companion_https_server_auth_bounds_and_cleanup(tmp_path: Path) -> None:
    """Exercise live HTTPS OidcCompanionServer endpoints and temp-dir cleanup."""
    server = oidc_comp.OidcCompanionServer(port=0)
    owned_dir = server.cert_dir
    actual_port = server.httpd.server_address[1]
    base_url = f"https://127.0.0.1:{actual_port}"
    ssl_ctx = ssl.create_default_context(cafile=str(server.state.ca_crt_path))
    server.start()
    try:
        def _req(
            method: str,
            path: str,
            *,
            data: bytes | None = None,
            headers: dict[str, str] | None = None,
        ) -> tuple[int, dict[str, Any]]:
            req = urllib.request.Request(
                f"{base_url}{path}",
                data=data,
                headers=headers or {},
                method=method,
            )
            try:
                with urllib.request.urlopen(req, context=ssl_ctx, timeout=5) as resp:
                    return resp.status, json.loads(resp.read().decode("utf-8"))
            except urllib.error.HTTPError as err:
                return err.code, json.loads(err.read().decode("utf-8"))

        st, doc = _req("GET", "/.well-known/openid-configuration")
        assert st == 200
        assert "jwks_uri" in doc

        st, jwks = _req("GET", "/.well-known/jwks.json")
        assert st == 200
        assert len(jwks["keys"]) == 1

        st, _ = _req("GET", "/nope")
        assert st == 404

        st, _ = _req("POST", "/nope")
        assert st == 404

        # Unauthenticated /mint-token rejected.
        st, body = _req("POST", "/mint-token", data=b"{}")
        assert st == 401
        assert body == {"error": "unauthorized"}

        auth_hdr = {"Authorization": f"Bearer {server.state.mint_auth_token}"}

        # Unknown kwarg rejected with generic error.
        st, body = _req(
            "POST",
            "/mint-token",
            data=json.dumps({"bogus": 1}).encode("utf-8"),
            headers=auth_hdr,
        )
        assert st == 400
        assert body == {"error": "invalid_request"}
        assert "bogus" not in json.dumps(body)

        # Oversized body rejected with 413.
        st, body = _req(
            "POST",
            "/mint-token",
            data=b"{" + b"a" * (oidc_comp.MAX_MINT_BODY_BYTES + 10) + b"}",
            headers=auth_hdr,
        )
        assert st == 413
        assert body == {"error": "payload_too_large"}

        # Negative and non-integer Content-Length rejected with 400.
        st, body = _req(
            "POST",
            "/mint-token",
            data=b"",
            headers={**auth_hdr, "Content-Length": "-5"},
        )
        assert st == 400
        assert body == {"error": "invalid_request"}

        st, body = _req(
            "POST",
            "/mint-token",
            data=b"",
            headers={**auth_hdr, "Content-Length": "abc"},
        )
        assert st == 400
        assert body == {"error": "invalid_request"}

        # Unexpected internal exception returns generic 500 without leaking details.
        from unittest.mock import patch

        with patch.object(server.state, "mint_jwt", side_effect=RuntimeError("boom-secret")):
            st, body = _req(
                "POST",
                "/mint-token",
                data=b"{}",
                headers=auth_hdr,
            )
        assert st == 500
        assert body == {"error": "internal_error"}
        assert "boom-secret" not in json.dumps(body)

        # Valid mint succeeds via X-Mint-Token as well.
        st, body = _req(
            "POST",
            "/mint-token",
            data=json.dumps({"sub": "custom-sub", "exp_in": 60}).encode("utf-8"),
            headers={"X-Mint-Token": server.state.mint_auth_token},
        )
        assert st == 200
        assert body["token"].count(".") == 2

        # Direct helper method works.
        assert server.mint_token(sub="helper-sub").count(".") == 2

        # Server unavailable when global state is cleared.
        saved_state = oidc_comp._GLOBAL_STATE
        try:
            oidc_comp._GLOBAL_STATE = None
            st, body = _req("GET", "/.well-known/jwks.json")
            assert st == 500
            assert body == {"error": "server_unavailable"}
            st, body = _req("POST", "/mint-token", data=b"{}")
            assert st == 500
            assert body == {"error": "server_unavailable"}
        finally:
            oidc_comp._GLOBAL_STATE = saved_state
    finally:
        server.stop()

    assert not owned_dir.exists()

    # Caller-provided cert_dir is NOT deleted on stop().
    caller_dir = tmp_path / "caller-certs"
    caller_srv = oidc_comp.OidcCompanionServer(cert_dir=caller_dir, port=0)
    caller_srv.start()
    caller_srv.stop()
    assert caller_dir.exists()


# ---------------------------------------------------------------------------
# 6. slice1_live_companions.py
# ---------------------------------------------------------------------------


def test_slice1_helpers_certs_redirect_and_auth(tmp_path: Path) -> None:
    """Verify atomic 0o600 cert writes, loopback redirect allowlist, and Basic auth parsing."""
    certs = s1_comp.generate_workout_certificates()
    try:
        assert Path(certs.tmp_dir).is_dir()
        assert stat.S_IMODE(Path(certs.tmp_dir).stat().st_mode) == 0o700
        assert stat.S_IMODE(Path(certs.server_key_file).stat().st_mode) == 0o600
        assert stat.S_IMODE(Path(certs.ca_file).stat().st_mode) == 0o644
        assert stat.S_IMODE(Path(certs.server_cert_file).stat().st_mode) == 0o644
    finally:
        shutil.rmtree(certs.tmp_dir, ignore_errors=True)

    target = tmp_path / "real.txt"
    target.write_text("x", encoding="ascii")
    sym = tmp_path / "sym.key"
    sym.symlink_to(target)
    with pytest.raises(ValueError, match="symlink"):
        s1_comp._write_private_text_atomic(str(sym), "secret")

    # Loopback redirect URI validation.
    assert s1_comp._is_valid_loopback_redirect_uri("http://127.0.0.1:8080/cb") is True
    assert s1_comp._is_valid_loopback_redirect_uri("https://localhost:9000/cb") is True
    assert s1_comp._is_valid_loopback_redirect_uri("http://[::1]:8080/cb") is True
    assert s1_comp._is_valid_loopback_redirect_uri("https://evil.example.com/cb") is False
    userinfo_uri = "http://" + "user" + ":" + "pw" + "@127.0.0.1:8080/cb"
    assert s1_comp._is_valid_loopback_redirect_uri(userinfo_uri) is False
    assert s1_comp._is_valid_loopback_redirect_uri("http://127.0.0.1:8080/cb#frag") is False
    assert s1_comp._is_valid_loopback_redirect_uri("http://127.0.0.1:8080/cb\\x") is False
    assert s1_comp._is_valid_loopback_redirect_uri("http://127.0.0.1:8080/cb\x00") is False
    assert s1_comp._is_valid_loopback_redirect_uri("http://127.0.0.1:8080/cb\x1f") is False
    assert s1_comp._is_valid_loopback_redirect_uri("http://127.0.0.1:8080/cb space") is False
    assert s1_comp._is_valid_loopback_redirect_uri("http://127.0.0.1:8080/cb\x7f") is False
    assert s1_comp._is_valid_loopback_redirect_uri("http://127.0.0.1@evil.com/cb") is False
    assert s1_comp._is_valid_loopback_redirect_uri("http://127.0.0.1:/cb") is False
    assert s1_comp._is_valid_loopback_redirect_uri("http://127.0.0.1:0/cb") is False
    assert s1_comp._is_valid_loopback_redirect_uri("http://127.0.0.1:65536/cb") is False
    assert s1_comp._is_valid_loopback_redirect_uri("javascript://127.0.0.1/cb") is False
    assert s1_comp._is_valid_loopback_redirect_uri("", None) is False
    assert (
        s1_comp._is_valid_loopback_redirect_uri(
            "http://127.0.0.1:8080/other",
            frozenset({"http://127.0.0.1:8080/cb"}),
        )
        is False
    )

    # URL-encoded query appending preserves existing query params.
    built = s1_comp._append_query_params(
        "http://127.0.0.1:8080/cb?foo=1",
        {"code": "c&x=2", "state": "s#1 bar"},
    )
    parsed = urllib.parse.urlsplit(built)
    qs = dict(urllib.parse.parse_qsl(parsed.query))
    assert qs == {"foo": "1", "code": "c&x=2", "state": "s#1 bar"}
    assert parsed.fragment == ""

    # Basic auth parsing.
    good_basic = base64.b64encode(b"cid:csec").decode("ascii")
    assert s1_comp._extract_client_credentials({"authorization": f"Basic {good_basic}"}, {}) == (
        "cid",
        "csec",
    )
    assert s1_comp._extract_client_credentials({"authorization": "Basic !!!"}, {}) == (None, None)
    no_colon = base64.b64encode(b"onlyid").decode("ascii")
    assert s1_comp._extract_client_credentials({"authorization": f"Basic {no_colon}"}, {}) == (
        None,
        None,
    )

    # Atomic writer handles mid-write symlink race and cleans temp file on failure.
    from unittest.mock import patch

    race_p = tmp_path / "race.key"
    with (
        patch.object(s1_comp.os.path, "islink", side_effect=[False, True]),
        pytest.raises(ValueError, match="refusing to replace symlink"),
    ):
        s1_comp._write_private_text_atomic(str(race_p), "secret")
    assert list(tmp_path.glob(".race.key.*")) == []

    fail_p = tmp_path / "fail.key"
    with (
        patch.object(s1_comp.os, "replace", side_effect=OSError("io fail")),
        pytest.raises(OSError, match="io fail"),
    ):
        s1_comp._write_private_text_atomic(str(fail_p), "secret")
    assert list(tmp_path.glob(".fail.key.*")) == []

    # Invalid redirect URI with control/IPv6 bracket error handled cleanly.
    assert s1_comp._is_valid_loopback_redirect_uri("http://127.0.0.1:notaport/cb") is False


@pytest.mark.asyncio
async def test_slice1_oidc_companion_oauth_and_set_verified_security() -> None:
    """Verify OIDC authorize/token PKCE, single-use codes, client auth, body cap, and POST-only set_verified."""
    certs = s1_comp.generate_workout_certificates()
    companion = s1_comp.LiveOidcCompanion(certs)
    tmp_dir = Path(certs.tmp_dir)
    verifier = "v" * 48
    challenge = (
        base64.urlsafe_b64encode(hashlib.sha256(verifier.encode("ascii")).digest())
        .rstrip(b"=")
        .decode("ascii")
    )
    redirect_uri = "http://127.0.0.1:18408/api/v1/auth/oidc/callback"

    transport = httpx.ASGITransport(app=companion.app)
    async with httpx.AsyncClient(transport=transport, base_url="https://127.0.0.1:18081") as client:
        assert (await client.get("/.well-known/openid-configuration")).status_code == 200
        assert (await client.get("/.well-known/jwks.json")).status_code == 200
        assert (await client.get("/oauth/userinfo")).status_code == 200

        # Invalid redirect_uri rejected.
        bad_redir = await client.get(
            "/oauth/authorize",
            params={
                "client_id": companion.client_id,
                "redirect_uri": "https://attacker.example/steal",
                "code_challenge": challenge,
                "code_challenge_method": "S256",
                "state": "st",
            },
        )
        assert bad_redir.status_code == 400

        # Missing/plain PKCE rejected.
        bad_pkce = await client.get(
            "/oauth/authorize",
            params={
                "client_id": companion.client_id,
                "redirect_uri": redirect_uri,
                "code_challenge": challenge,
                "code_challenge_method": "plain",
                "state": "st",
            },
        )
        assert bad_pkce.status_code == 400

        async def _get_code(state_val: str = "s&injected=1", cid: str | None = None) -> str:
            res = await client.get(
                "/oauth/authorize",
                params={
                    "client_id": cid or companion.client_id,
                    "redirect_uri": redirect_uri,
                    "code_challenge": challenge,
                    "code_challenge_method": "S256",
                    "state": state_val,
                    "nonce": "n-1",
                },
                follow_redirects=False,
            )
            assert res.status_code == 302
            loc = urllib.parse.urlsplit(res.headers["location"])
            qs = dict(urllib.parse.parse_qsl(loc.query))
            assert qs["state"] == state_val
            return qs["code"]

        # Valid authorize URL-encodes state properly.
        code1 = await _get_code("st&evil=1#frag")

        # Oversized body / spoofed Content-Length / bad Content-Length rejected.
        assert (
            await client.post(
                "/oauth/token",
                content=b"a" * (s1_comp.MAX_TOKEN_BODY_BYTES + 1),
            )
        ).status_code == 413
        assert (
            await client.post(
                "/oauth/token",
                content=b"a" * (s1_comp.MAX_TOKEN_BODY_BYTES + 1),
                headers={"Content-Length": "10"},
            )
        ).status_code == 413
        assert (
            await client.post(
                "/oauth/token",
                content=b"",
                headers={"Content-Length": "not-an-int"},
            )
        ).status_code == 400
        assert (
            await client.post(
                "/oauth/token",
                content=b"",
                headers={"Content-Length": "-1"},
            )
        ).status_code == 400

        # Invalid client creds rejected (401).
        assert (
            await client.post(
                "/oauth/token",
                data={
                    "client_id": companion.client_id,
                    "client_secret": "wrong",
                    "code": code1,
                    "redirect_uri": redirect_uri,
                    "code_verifier": verifier,
                },
            )
        ).status_code == 401

        # Unknown / missing code rejected (400).
        basic_hdr = {
            "Authorization": "Basic "
            + base64.b64encode(f"{companion.client_id}:{companion.client_secret}".encode()).decode(
                "ascii"
            )
        }
        assert (
            await client.post(
                "/oauth/token",
                data={"redirect_uri": redirect_uri, "code_verifier": verifier},
                headers=basic_hdr,
            )
        ).status_code == 400
        assert (
            await client.post(
                "/oauth/token",
                data={"code": "no-such-code", "redirect_uri": redirect_uri, "code_verifier": verifier},
                headers=basic_hdr,
            )
        ).status_code == 400

        # Client ID mismatch rejected (code consumed).
        code_cid = await _get_code(cid="other-client")
        assert (
            await client.post(
                "/oauth/token",
                data={"code": code_cid, "redirect_uri": redirect_uri, "code_verifier": verifier},
                headers=basic_hdr,
            )
        ).status_code == 400

        # redirect_uri mismatch rejected.
        code_redir = await _get_code()
        assert (
            await client.post(
                "/oauth/token",
                data={
                    "code": code_redir,
                    "redirect_uri": "http://127.0.0.1:9999/other",
                    "code_verifier": verifier,
                },
                headers=basic_hdr,
            )
        ).status_code == 400

        # Missing, wrong, and non-ASCII PKCE verifiers rejected.
        code_missing_pkce = await _get_code()
        assert (
            await client.post(
                "/oauth/token",
                data={"code": code_missing_pkce, "redirect_uri": redirect_uri},
                headers=basic_hdr,
            )
        ).status_code == 400
        code_pkce = await _get_code()
        assert (
            await client.post(
                "/oauth/token",
                data={"code": code_pkce, "redirect_uri": redirect_uri, "code_verifier": "wrong"},
                headers=basic_hdr,
            )
        ).status_code == 400
        code_na = await _get_code()
        assert (
            await client.post(
                "/oauth/token",
                data={"code": code_na, "redirect_uri": redirect_uri, "code_verifier": "é" * 44},
                headers=basic_hdr,
            )
        ).status_code == 400

        # Happy path succeeds AND code is single-use (replay rejected).
        ok = await client.post(
            "/oauth/token",
            data={"code": code1, "redirect_uri": redirect_uri, "code_verifier": verifier},
            headers=basic_hdr,
        )
        assert ok.status_code == 200
        id_token = ok.json()["id_token"]
        claims = joserfc.jwt.decode(id_token, companion._jwk).claims
        assert claims["email_verified"] is True
        assert claims["nonce"] == "n-1"

        replay = await client.post(
            "/oauth/token",
            data={"code": code1, "redirect_uri": redirect_uri, "code_verifier": verifier},
            headers=basic_hdr,
        )
        assert replay.status_code == 400

        # /set_verified: GET forbidden (405), unauthed POST rejected (401), authed POST succeeds.
        assert (await client.get("/set_verified?val=false")).status_code == 405
        assert (await client.post("/set_verified?val=false")).status_code == 401
        sv = await client.post(
            "/set_verified?val=false",
            headers={"Authorization": f"Bearer {companion.admin_token}"},
        )
        assert sv.status_code == 200
        assert sv.json() == {"email_verified": False}
        assert companion.email_verified is False

        code_unv = await _get_code()
        unv_tok = await client.post(
            "/oauth/token",
            data={
                "client_id": companion.client_id,
                "client_secret": companion.client_secret,
                "code": code_unv,
                "redirect_uri": redirect_uri,
                "code_verifier": verifier,
            },
        )
        assert unv_tok.status_code == 200
        unv_claims = joserfc.jwt.decode(unv_tok.json()["id_token"], companion._jwk).claims
        assert unv_claims["email_verified"] is False
        assert unv_claims["sub"] == "usr-bender-bending"

        sv_back = await client.post(
            "/set_verified?val=true",
            headers={"X-Companion-Admin-Token": companion.admin_token},
        )
        assert sv_back.status_code == 200
        assert sv_back.json() == {"email_verified": True}

    await companion.stop()
    assert not tmp_dir.exists()
