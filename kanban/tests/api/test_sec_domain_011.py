# Copyright 2026 Kanban Platform Contributors
# Apache-2.0 License. See LICENSE for details.
# ruff: noqa: E501
"""Security regression and non-regression tests for KAN-636 (SEC-DOMAIN-011).

Covers:
1. Authorized Happy-Path Non-Regression (Positive): system status, standalone status,
   compose-export, backup export, backup schedule/snapshots, backup/verify (KBKP & KBBAK1),
   and restore (JSON, server filename, and streaming multipart upload) for SERVER_ADMIN AAL2.
2. Exploit / Bypass Closure (CWE-732):
   - Temporary backup archives are stored in a 0o700 directory with 0o600 file permissions
     and are always unlinked/cleaned up across ops_sock early returns, ops_sock errors,
     ops_sock fallbacks, and direct restore/verify successes or failures.
   - ops_sock I/O is offloaded off the asyncio event loop via asyncio.to_thread.
   - Missing MASTER_KEK fails closed with HTTP 500 MASTER_KEK_UNAVAILABLE in both
     verify_backup_endpoint and restore_backup_endpoint (never all-zero RawKeySource).
   - GET /api/v1/admin/standalone/compose-export enforces SERVER_ADMIN (403 for WORKSPACE_ADMIN
     and WORKSPACE_MEMBER, plus AAL2 requirement).
3. Environment & Mode Compatibility Parity: standalone vs production_multi_container mode,
   member anti-enumeration redaction, cached vs live ephemeral storage warnings, and
   use_master_kek precedence over passphrase.
4. Resource, Concurrency & Boundary Limits: exact MAX_RESTORE_UPLOAD_BYTES upload cap,
   chunked streaming enforcement, Content-Length fast-fail, empty upload cleanup, and
   bounded ops_sock RPC responses.
"""

from __future__ import annotations

import base64
import email
import json
import os
import stat
import tempfile
import threading
import time
import uuid
from pathlib import Path
from types import SimpleNamespace
from typing import TYPE_CHECKING, Any
from unittest.mock import AsyncMock, MagicMock, patch

import httpx
import pytest
from fastapi import FastAPI
from sqlalchemy import text

if TYPE_CHECKING:
    from collections.abc import AsyncIterator

    from sqlalchemy.ext.asyncio import AsyncSession

from database.session import RLSSessionFactory
from deploy.standalone import entrypoint as ep
from kanban.api.middleware.json_limits import (
    BACKUP_UPLOAD_MAX_BODY_BYTES,
    DEFAULT_MAX_BODY_BYTES,
    JsonLimitsMiddleware,
    is_backup_upload_path,
    max_body_bytes_for_path,
)
from kanban.api.problems import ProblemException, problem_exception_handler
from kanban.api.request_id import RequestIdMiddleware
from kanban.api.v1 import build_v1_router
from kanban.api.v1 import system_status as system_status_api
from kanban.auth.sessions.cookies import SESSION_COOKIE_NAME
from kanban.auth.sessions.csrf import CSRF_COOKIE_NAME, CSRF_HEADER_NAME, CsrfMiddleware
from kanban.auth.sessions.resolver import SessionCookieResolver
from kanban.auth.sessions.service import SessionService
from kanban.ops.backup_crypto import BackupIntegrityError, KeySource, RawKeySource
from kanban.ops.backup_service import TargetDatabaseNotEmptyError
from kanban.security.keys import KeyMaterial
from kanban.settings import Settings
from kanban.standalone.export_service import encrypt_backup


@pytest.fixture
def key_material() -> KeyMaterial:
    """Provide deterministic 256-bit test key material."""
    return KeyMaterial(
        master_kek=b"k" * 32,
        master_kek_kid="kek-v1",
        auth_pepper=b"p" * 32,
        session_hmac_key=b"s" * 32,
    )


async def _enroll_totp(session: AsyncSession, principal_id: uuid.UUID) -> None:
    """Enroll and confirm a TOTP factor so AAL2 sessions pass require_admin_aal2."""
    await session.execute(
        text("SELECT kb_auth.totp_enroll(:p_id, :blob, :dek, 'kek-v1')"),
        {
            "p_id": principal_id,
            "blob": b"\x01" + b"\x00" * 28,
            "dek": b"\x01" + b"\x00" * 44,
        },
    )
    res = await session.execute(
        text("SELECT id FROM kb_auth.totp_get_pending(:p_id)"),
        {"p_id": principal_id},
    )
    pending = res.mappings().first()
    if pending:
        await session.execute(
            text("SELECT kb_auth.totp_confirm(:p_fid, 100)"),
            {"p_fid": pending["id"]},
        )


async def _create_principal_with_role(
    session: AsyncSession,
    ws_id: uuid.UUID,
    *,
    role: str,
    scope_type: str,
    slug: str,
) -> uuid.UUID:
    """Provision a registered user principal and role binding in the test workspace."""
    principal_id = uuid.uuid4()
    display_name = slug.replace("-", " ").title()
    email = f"{slug}@example.com"
    await session.execute(
        text(
            "SELECT register_object('user'::object_kind, :ws_id, NULL, :ckey, :title, :u_id, :u_id)"
        ),
        {
            "ws_id": ws_id,
            "ckey": f"usr-{principal_id.hex}",
            "title": display_name,
            "u_id": principal_id,
        },
    )
    await session.execute(
        text(
            "INSERT INTO principals (id, principal_type, workspace_id, display_name, status) "
            "VALUES (:id, 'USER', :ws_id, :name, 'ACTIVE')"
        ),
        {"id": principal_id, "ws_id": ws_id, "name": display_name},
    )
    await session.execute(
        text(
            "INSERT INTO users (id, object_type, principal_type, workspace_id, email) "
            "VALUES (:id, 'user', 'USER', :ws_id, :email)"
        ),
        {"id": principal_id, "ws_id": ws_id, "email": email},
    )
    await session.execute(
        text(
            "INSERT INTO role_bindings "
            "(id, workspace_id, principal_id, role, scope_type, project_id) "
            "VALUES (:id, :ws_id, :p_id, :role, :scope_type, NULL)"
        ),
        {
            "id": uuid.uuid4(),
            "ws_id": ws_id,
            "p_id": principal_id,
            "role": role,
            "scope_type": scope_type,
        },
    )
    await _enroll_totp(session, principal_id)
    return principal_id


async def _setup_workspace_and_roles(
    session: AsyncSession,
) -> tuple[uuid.UUID, uuid.UUID, uuid.UUID, uuid.UUID]:
    """Create workspace with SERVER_ADMIN, WORKSPACE_ADMIN, and WORKSPACE_MEMBER principals."""
    ws_id = uuid.uuid4()
    await session.execute(
        text("INSERT INTO workspaces (id, slug, name) VALUES (:id, :slug, :name)"),
        {"id": ws_id, "slug": f"ws-{ws_id.hex[:10]}", "name": "SEC-DOMAIN-011 WS"},
    )
    server_admin_id = await _create_principal_with_role(
        session,
        ws_id,
        role="SERVER_ADMIN",
        scope_type="server",
        slug="sec11-server",
    )
    ws_admin_id = await _create_principal_with_role(
        session,
        ws_id,
        role="WORKSPACE_ADMIN",
        scope_type="workspace",
        slug="sec11-wsadmin",
    )
    member_id = await _create_principal_with_role(
        session,
        ws_id,
        role="WORKSPACE_MEMBER",
        scope_type="workspace",
        slug="sec11-member",
    )
    await session.execute(
        text(
            "SELECT set_config('app.principal_id', :p_id, true), "
            "set_config('app.workspace_id', :w_id, true), "
            "set_config('app.aal_level', '2', true)"
        ),
        {"p_id": str(server_admin_id), "w_id": str(ws_id)},
    )
    return ws_id, server_admin_id, ws_admin_id, member_id


def _create_test_app(
    factory: RLSSessionFactory,
    key_material: KeyMaterial | None,
    session_service: SessionService,
) -> FastAPI:
    """Create FastAPI app wired with system_status routes, CSRF, and problem handler."""
    app = FastAPI()
    app.state.session_factory = factory
    app.state.session_service = session_service
    app.state.key_material = key_material
    app.state.principal_resolver = SessionCookieResolver(
        session_service=session_service,
        session_factory=factory,
    )
    app.add_middleware(RequestIdMiddleware)
    app.add_middleware(CsrfMiddleware)
    app.add_exception_handler(ProblemException, problem_exception_handler)  # type: ignore[arg-type]
    app.include_router(build_v1_router(), prefix="/api/v1")
    return app


async def _login(
    client: httpx.AsyncClient,
    session_service: SessionService,
    db_session: AsyncSession,
    identity: tuple[uuid.UUID, uuid.UUID],
    *,
    aal_level: int = 2,
) -> str:
    """Authenticate client with session cookie and CSRF header token."""
    principal_id, workspace_id = identity
    client.cookies.clear()
    sess = await session_service.create_after_login(
        db_session,
        principal_id=principal_id,
        workspace_id=workspace_id,
        aal_level=aal_level,
    )
    client.cookies.set(SESSION_COOKIE_NAME, sess.cookie_val)
    client.cookies.set(CSRF_COOKIE_NAME, sess.csrf_token)
    return sess.csrf_token


def _list_private_restore_dirs() -> set[Path]:
    """Return all kb_restore_* / kb_verify_* directories currently in the temp root."""
    temp_root = Path(os.environ.get("TMPDIR", "/tmp"))
    return set(temp_root.glob("kb_restore_*")) | set(temp_root.glob("kb_verify_*"))


@pytest.mark.asyncio
async def test_cat1_authorized_happy_path_non_regression(  # noqa: PLR0915
    db_session: AsyncSession,
    key_material: KeyMaterial,
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Category 1: Authorized SERVER_ADMIN AAL2 workflows preserve all DTOs and behaviors."""
    status_file = tmp_path / "standalone_status.json"
    status_file.write_text(
        json.dumps(
            {
                "mode": "standalone_embedded_pg",
                "persistent_volume": True,
                "data_mount_point": "/var/lib/kanban/data",
                "data_mount_fstype": "ext4",
                "tier_b_sandbox_available": False,
                "local_llm_endpoint_host": "http://127.0.0.1:11434",
            }
        ),
        encoding="utf-8",
    )
    backup_dir = tmp_path / "backups"
    backup_dir.mkdir(parents=True, exist_ok=True)
    schedule_file = tmp_path / "backup_schedule.json"
    monkeypatch.setenv("KB_STANDALONE_STATUS_PATH", str(status_file))
    monkeypatch.setenv("KB_BACKUP_DIR", str(backup_dir))
    monkeypatch.setenv("KB_BACKUP_SCHEDULE_PATH", str(schedule_file))
    monkeypatch.setenv(
        "DATABASE_URL",
        "postgresql+asyncpg://kanban_test@/kanban_test?host=/tmp/kb-pgsock",
    )

    ws_id, server_admin_id, _, _ = await _setup_workspace_and_roles(db_session)
    factory = RLSSessionFactory(db_session.bind)  # type: ignore[arg-type]
    session_service = SessionService(key_material.session_hmac_key)
    app = _create_test_app(factory, key_material, session_service)

    transport = httpx.ASGITransport(app=app)
    async with httpx.AsyncClient(transport=transport, base_url="http://test") as client:
        csrf = await _login(client, session_service, db_session, (server_admin_id, ws_id))

        # 1. System status and standalone status
        resp_sys = await client.get("/api/v1/system/status")
        assert resp_sys.status_code == 200
        assert resp_sys.json()["is_server_admin"] is True
        assert resp_sys.json()["deployment_mode"] == "standalone_embedded_pg"

        resp_adm = await client.get("/api/v1/admin/standalone/status")
        assert resp_adm.status_code == 200
        assert resp_adm.json()["data_mount_point"] == "/var/lib/kanban/data"

        # 2. Compose export for SERVER_ADMIN
        resp_compose = await client.get("/api/v1/admin/standalone/compose-export")
        assert resp_compose.status_code == 200
        compose_body = resp_compose.json()
        assert compose_body["filename"] == "docker-compose.yml"
        assert "compose_yaml" in compose_body
        assert "env_template" in compose_body
        assert "migration_steps_markdown" in compose_body

        # 3. Backup export (passphrase & master_kek)
        passphrase = "strong-passphrase-16+"
        with patch(
            "kanban.api.v1.system_status.run_pg_dump",
            new_callable=AsyncMock,
            return_value=b"PGDMP_DUMMY_BYTES",
        ):
            resp_bak_pw = await client.post(
                "/api/v1/admin/standalone/backup",
                json={"passphrase": passphrase},
                headers={CSRF_HEADER_NAME: csrf},
            )
            assert resp_bak_pw.status_code == 200
            kbkp_pw_bytes = resp_bak_pw.content

            resp_bak_kek = await client.post(
                "/api/v1/admin/standalone/backup",
                json={"use_master_kek": True},
                headers={CSRF_HEADER_NAME: csrf},
            )
            assert resp_bak_kek.status_code == 200
            kbkp_kek_bytes = resp_bak_kek.content

        # 4. Backup schedule, listing, download, and run-now
        resp_sched = await client.get("/api/v1/admin/standalone/backup-schedule")
        assert resp_sched.status_code == 200
        resp_put = await client.put(
            "/api/v1/admin/standalone/backup-schedule",
            json={"enabled": True, "interval_hours": 12, "retention_count": 3},
            headers={CSRF_HEADER_NAME: csrf},
        )
        assert resp_put.status_code == 200
        assert resp_put.json()["enabled"] is True

        snap_file = backup_dir / "happy-snap.kbkp"
        snap_file.write_bytes(kbkp_pw_bytes)
        resp_list = await client.get("/api/v1/admin/standalone/backups")
        assert resp_list.status_code == 200
        assert len(resp_list.json()) == 1

        resp_dl = await client.get("/api/v1/admin/standalone/backups/happy-snap.kbkp")
        assert resp_dl.status_code == 200
        assert resp_dl.content == kbkp_pw_bytes

        with patch(
            "kanban.api.v1.system_status.run_scheduled_backup_pass",
            return_value=SimpleNamespace(
                archive_path=Path("happy-snap.kbbak"),
                size_bytes=256,
                manifest=SimpleNamespace(to_dict=lambda: {"format": "kbbak"}),
                duration_seconds=0.1,
            ),
        ):
            resp_run = await client.post(
                "/api/v1/admin/standalone/backups/run-now",
                headers={CSRF_HEADER_NAME: csrf},
            )
            assert resp_run.status_code == 200
            assert resp_run.json()["status"] == "success"

        # 5. Verify KBKP via real multipart upload and KBBAK via server filename
        resp_v_mp = await client.post(
            "/api/v1/admin/standalone/backup/verify",
            files={"file": ("happy.kbkp", kbkp_kek_bytes, "application/octet-stream")},
            data={"use_master_kek": "true"},
            headers={CSRF_HEADER_NAME: csrf},
        )
        assert resp_v_mp.status_code == 200
        assert resp_v_mp.json()["valid"] is True
        assert resp_v_mp.json()["format"] == "kbkp"

        (backup_dir / "happy.kbbak").write_bytes(b"MOCK_KBBAK_ARCHIVE")
        with patch("kanban.api.v1.system_status.verify_backup") as mock_verify:
            mock_verify.return_value = SimpleNamespace(to_dict=lambda: {"version": 1})
            resp_v_srv = await client.post(
                "/api/v1/admin/standalone/backup/verify",
                json={"filename": "happy.kbbak"},
                headers={CSRF_HEADER_NAME: csrf},
            )
            assert resp_v_srv.status_code == 200
            assert resp_v_srv.json()["format"] == "kbbak"

        # 6. Restore via real multipart upload, JSON file_base64, and server filename
        restore_report = SimpleNamespace(
            workspaces_verified=2,
            links_audited=5,
            duration_seconds=0.33,
        )
        with patch("kanban.api.v1.system_status.restore_backup", return_value=restore_report):
            resp_r_mp = await client.post(
                "/api/v1/admin/standalone/restore",
                files={"file": ("restore.kbbak", kbkp_pw_bytes, "application/octet-stream")},
                data={"confirm_overwrite": "RESTORE", "passphrase": passphrase},
                headers={CSRF_HEADER_NAME: csrf},
            )
            assert resp_r_mp.status_code == 200
            assert resp_r_mp.json()["workspaces_verified"] == 2

            resp_r_b64 = await client.post(
                "/api/v1/admin/standalone/restore",
                json={
                    "file_base64": base64.b64encode(kbkp_kek_bytes).decode("ascii"),
                    "confirm_overwrite": "RESTORE",
                    "use_master_kek": True,
                },
                headers={CSRF_HEADER_NAME: csrf},
            )
            assert resp_r_b64.status_code == 200
            assert resp_r_b64.json()["links_audited"] == 5

            resp_r_fn = await client.post(
                "/api/v1/admin/standalone/restore",
                json={
                    "filename": "happy-snap.kbkp",
                    "confirm_overwrite": "RESTORE",
                    "passphrase": passphrase,
                },
                headers={CSRF_HEADER_NAME: csrf},
            )
            assert resp_r_fn.status_code == 200
            assert resp_r_fn.json()["status"] == "success"


@pytest.mark.asyncio
async def test_cat2_temp_archive_perms_cleanup_and_ops_sock_thread_offload(  # noqa: PLR0915
    db_session: AsyncSession,
    key_material: KeyMaterial,
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Category 2: Enforce 0o700 dir + 0o600 file perms, guaranteed unlink, and thread offload."""
    monkeypatch.setenv("TMPDIR", str(tmp_path))
    monkeypatch.setattr(tempfile, "tempdir", str(tmp_path))
    monkeypatch.setenv(
        "DATABASE_URL",
        "postgresql+asyncpg://kanban_test@/kanban_test?host=/tmp/kb-pgsock",
    )
    ws_id, server_admin_id, _, _ = await _setup_workspace_and_roles(db_session)
    factory = RLSSessionFactory(db_session.bind)  # type: ignore[arg-type]
    session_service = SessionService(key_material.session_hmac_key)
    app = _create_test_app(factory, key_material, session_service)
    app.state.engine = AsyncMock()
    app.state.engine.dispose = AsyncMock()

    before_dirs = _list_private_restore_dirs()
    observed_paths: list[tuple[Path, int, int]] = []

    def _capture_restore(*, archive_path: Path, **_kwargs: object) -> SimpleNamespace:
        observed_paths.append(
            (
                archive_path,
                stat.S_IMODE(archive_path.parent.stat().st_mode),
                stat.S_IMODE(archive_path.stat().st_mode),
            )
        )
        return SimpleNamespace(workspaces_verified=1, links_audited=0, duration_seconds=0.1)

    transport = httpx.ASGITransport(app=app)
    async with httpx.AsyncClient(transport=transport, base_url="http://test") as client:
        csrf = await _login(client, session_service, db_session, (server_admin_id, ws_id))

        # 1. Direct restore success: 0o700 parent dir, 0o600 file, cleaned up afterward
        with patch("kanban.api.v1.system_status.restore_backup", side_effect=_capture_restore):
            r_ok = await client.post(
                "/api/v1/admin/standalone/restore",
                files={"file": ("restore.kbbak", b"ENCRYPTED_PAYLOAD", "application/octet-stream")},
                data={"confirm_overwrite": "RESTORE", "use_master_kek": "true"},
                headers={CSRF_HEADER_NAME: csrf},
            )
            assert r_ok.status_code == 200

        arc_path, dir_mode, file_mode = observed_paths[-1]
        assert dir_mode == 0o700
        assert file_mode == 0o600
        assert not arc_path.exists()
        assert not arc_path.parent.exists()

        # 2. Direct restore validation error (422) & execution error (500): cleaned up
        for exc in (
            BackupIntegrityError("bad tag"),
            TargetDatabaseNotEmptyError("not empty"),
            RuntimeError("boom"),
        ):
            captured_err_path: list[Path] = []

            def _fail_restore(
                *,
                archive_path: Path,
                err: Exception = exc,
                out_paths: list[Path] = captured_err_path,
                **_kwargs: object,
            ) -> None:
                out_paths.append(archive_path)
                raise err

            with patch("kanban.api.v1.system_status.restore_backup", side_effect=_fail_restore):
                r_err = await client.post(
                    "/api/v1/admin/standalone/restore",
                    json={
                        "file_base64": base64.b64encode(b"DATA").decode("ascii"),
                        "confirm_overwrite": "RESTORE",
                        "passphrase": "pass",
                    },
                    headers={CSRF_HEADER_NAME: csrf},
                )
                assert r_err.status_code in (422, 500)
                assert not captured_err_path[0].exists()
                assert not captured_err_path[0].parent.exists()

        # 3. ops_sock early return (ok), error (422 / 500), and thread offload verification
        fake_sock = tmp_path / "ops.sock"
        fake_sock.touch()
        monkeypatch.setenv("KB_OPS_SOCK", str(fake_sock))
        event_loop_tid = threading.get_ident()
        rpc_tids: list[int] = []
        ops_paths: list[Path] = []

        def _make_fake_socket(resp_obj: object) -> MagicMock:
            mock_client = MagicMock()
            sent_payloads: list[bytes] = []

            def _sendall(data: bytes) -> None:
                rpc_tids.append(threading.get_ident())
                sent_payloads.append(data)
                req_dict = json.loads(data.decode("utf-8"))
                p = Path(req_dict["archive_path"])
                assert stat.S_IMODE(p.parent.stat().st_mode) == 0o700
                assert stat.S_IMODE(p.stat().st_mode) == 0o600
                ops_paths.append(p)

            mock_client.sendall.side_effect = _sendall
            mock_client.recv.side_effect = [
                json.dumps(resp_obj).encode("utf-8") + b"\n",
                b"",
            ]
            return mock_client

        with (
            patch("pathlib.Path.is_socket", return_value=True),
            patch("socket.socket") as mock_sock_cls,
        ):
            # 3a. Early return on status == "ok" MUST unlink tmp_path and offload to thread
            mock_sock_cls.return_value.__enter__.return_value = _make_fake_socket(
                {"status": "ok", "report": {"workspaces_verified": 3, "links_audited": 1}}
            )
            r_ops_ok = await client.post(
                "/api/v1/admin/standalone/restore",
                json={
                    "file_base64": base64.b64encode(b"OPS_OK").decode("ascii"),
                    "confirm_overwrite": "RESTORE",
                    "use_master_kek": True,
                },
                headers={CSRF_HEADER_NAME: csrf},
            )
            assert r_ops_ok.status_code == 200
            assert rpc_tids[-1] != event_loop_tid
            assert not ops_paths[-1].exists()
            assert not ops_paths[-1].parent.exists()

            # 3b. ops_sock error responses (422 validation & 500 execution) MUST unlink tmp_path
            for err_payload, expected_status in (
                (
                    {"status": "error", "error_type": "BackupIntegrityError", "message": "tamper"},
                    422,
                ),
                (
                    {
                        "status": "error",
                        "error_type": "TargetDatabaseNotEmptyError",
                        "message": "full",
                    },
                    422,
                ),
                ({"status": "error", "error_type": "RuntimeError", "message": "crash"}, 500),
            ):
                mock_sock_cls.return_value.__enter__.return_value = _make_fake_socket(err_payload)
                r_ops_err = await client.post(
                    "/api/v1/admin/standalone/restore",
                    json={
                        "file_base64": base64.b64encode(b"OPS_ERR").decode("ascii"),
                        "confirm_overwrite": "RESTORE",
                        "passphrase": "pass",
                    },
                    headers={CSRF_HEADER_NAME: csrf},
                )
                assert r_ops_err.status_code == expected_status
                assert not ops_paths[-1].exists()
                assert not ops_paths[-1].parent.exists()

            # 3c. ops_sock non-dict JSON triggers TypeError fallback to direct restore_backup
            mock_sock_cls.return_value.__enter__.return_value = _make_fake_socket(["not-a-dict"])
            with patch("kanban.api.v1.system_status.restore_backup", side_effect=_capture_restore):
                r_fallback = await client.post(
                    "/api/v1/admin/standalone/restore",
                    json={
                        "file_base64": base64.b64encode(b"FALLBACK").decode("ascii"),
                        "confirm_overwrite": "RESTORE",
                        "passphrase": "pass",
                    },
                    headers={CSRF_HEADER_NAME: csrf},
                )
                assert r_fallback.status_code == 200
            assert not observed_paths[-1][0].exists()
            assert not observed_paths[-1][0].parent.exists()

        # 4. verify_backup_endpoint also uses 0o700 dir + 0o600 file and cleans up on error
        verify_paths: list[Path] = []

        def _capture_verify(path: Path, _ks: KeySource) -> SimpleNamespace:
            assert stat.S_IMODE(path.parent.stat().st_mode) == 0o700
            assert stat.S_IMODE(path.stat().st_mode) == 0o600
            verify_paths.append(path)
            msg = "corrupt"
            raise ValueError(msg)

        with patch("kanban.api.v1.system_status.verify_backup", side_effect=_capture_verify):
            r_ver_err = await client.post(
                "/api/v1/admin/standalone/backup/verify",
                json={
                    "file_base64": base64.b64encode(b"BAD_KBBAK").decode("ascii"),
                    "passphrase": "pass",
                },
                headers={CSRF_HEADER_NAME: csrf},
            )
            assert r_ver_err.status_code == 422
        assert not verify_paths[-1].exists()
        assert not verify_paths[-1].parent.exists()

    assert _list_private_restore_dirs() == before_dirs


@pytest.mark.asyncio
async def test_cat2_missing_master_kek_fails_closed_never_zero_key(
    db_session: AsyncSession,
    key_material: KeyMaterial,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Category 2: Missing master_kek fails closed with HTTP 500, never all-zero key."""
    monkeypatch.setenv(
        "DATABASE_URL",
        "postgresql+asyncpg://kanban_test@/kanban_test?host=/tmp/kb-pgsock",
    )
    ws_id, server_admin_id, _, _ = await _setup_workspace_and_roles(db_session)
    factory = RLSSessionFactory(db_session.bind)  # type: ignore[arg-type]
    session_service = SessionService(key_material.session_hmac_key)
    app = _create_test_app(factory, key_material, session_service)

    seen_raw_keys: list[str | bytes] = []
    orig_raw_init = RawKeySource.__init__

    def _spy_raw_init(self: RawKeySource, key: str | bytes) -> None:
        seen_raw_keys.append(key)
        orig_raw_init(self, key)

    transport = httpx.ASGITransport(app=app)
    async with httpx.AsyncClient(transport=transport, base_url="http://test") as client:
        csrf = await _login(client, session_service, db_session, (server_admin_id, ws_id))
        payload_b64 = base64.b64encode(b"DUMMY_ARCHIVE").decode("ascii")

        with patch.object(RawKeySource, "__init__", _spy_raw_init):
            app.state.key_material = SimpleNamespace(
                session_hmac_key=key_material.session_hmac_key,
                auth_pepper=key_material.auth_pepper,
                master_kek=None,
            )

            # Verify with explicit use_master_kek=True -> 500
            rv1 = await client.post(
                "/api/v1/admin/standalone/backup/verify",
                json={"file_base64": payload_b64, "use_master_kek": True},
                headers={CSRF_HEADER_NAME: csrf},
            )
            assert rv1.status_code == 500
            assert rv1.json()["code"] == "MASTER_KEK_UNAVAILABLE"

            # Verify with neither use_master_kek nor passphrase -> 500
            rv2 = await client.post(
                "/api/v1/admin/standalone/backup/verify",
                json={"file_base64": payload_b64},
                headers={CSRF_HEADER_NAME: csrf},
            )
            assert rv2.status_code == 500
            assert rv2.json()["code"] == "MASTER_KEK_UNAVAILABLE"

            # Restore with explicit use_master_kek=True -> 500
            rr1 = await client.post(
                "/api/v1/admin/standalone/restore",
                json={
                    "file_base64": payload_b64,
                    "confirm_overwrite": "RESTORE",
                    "use_master_kek": True,
                },
                headers={CSRF_HEADER_NAME: csrf},
            )
            assert rr1.status_code == 500
            assert rr1.json()["code"] == "MASTER_KEK_UNAVAILABLE"

            # Restore with neither use_master_kek nor passphrase -> 500
            rr2 = await client.post(
                "/api/v1/admin/standalone/restore",
                json={
                    "file_base64": payload_b64,
                    "confirm_overwrite": "RESTORE",
                },
                headers={CSRF_HEADER_NAME: csrf},
            )
            assert rr2.status_code == 500
            assert rr2.json()["code"] == "MASTER_KEK_UNAVAILABLE"

            # Also verify app.state.key_material = None fails closed with 500
            for use_kek in (True, False):
                mock_req = MagicMock()
                mock_req.headers = {"content-type": "application/json"}
                mock_req.json = AsyncMock(
                    return_value={
                        "file_base64": payload_b64,
                        "confirm_overwrite": "RESTORE",
                        "use_master_kek": use_kek,
                    }
                )
                mock_req.app.state.settings = Settings()
                mock_req.app.state.key_material = None
                with pytest.raises(ProblemException) as exc_v:
                    await system_status_api.verify_backup_endpoint(mock_req)
                assert exc_v.value.status == 500
                assert exc_v.value.code == "MASTER_KEK_UNAVAILABLE"

                with pytest.raises(ProblemException) as exc_r:
                    await system_status_api.restore_backup_endpoint(mock_req)
                assert exc_r.value.status == 500
                assert exc_r.value.code == "MASTER_KEK_UNAVAILABLE"

    assert b"\x00" * 32 not in seen_raw_keys


@pytest.mark.asyncio
async def test_cat2_compose_export_and_standalone_admin_rbac_guards(
    db_session: AsyncSession,
    key_material: KeyMaterial,
) -> None:
    """Category 2: Workspace admins, members, and AAL1 server admins are denied 403 on compose-export."""
    ws_id, server_admin_id, ws_admin_id, member_id = await _setup_workspace_and_roles(db_session)
    factory = RLSSessionFactory(db_session.bind)  # type: ignore[arg-type]
    session_service = SessionService(key_material.session_hmac_key)
    app = _create_test_app(factory, key_material, session_service)

    transport = httpx.ASGITransport(app=app)
    async with httpx.AsyncClient(transport=transport, base_url="http://test") as client:
        # 1. WORKSPACE_ADMIN with AAL2 denied 403 on /compose-export, /backup/verify, /restore
        ws_csrf = await _login(
            client, session_service, db_session, (ws_admin_id, ws_id), aal_level=2
        )
        r_ws_compose = await client.get("/api/v1/admin/standalone/compose-export")
        assert r_ws_compose.status_code == 403
        assert r_ws_compose.json()["code"] == "INSUFFICIENT_CAPABILITY"

        r_ws_verify = await client.post(
            "/api/v1/admin/standalone/backup/verify",
            json={"file_base64": base64.b64encode(b"x").decode("ascii")},
            headers={CSRF_HEADER_NAME: ws_csrf},
        )
        assert r_ws_verify.status_code == 403

        r_ws_restore = await client.post(
            "/api/v1/admin/standalone/restore",
            json={
                "file_base64": base64.b64encode(b"x").decode("ascii"),
                "confirm_overwrite": "RESTORE",
            },
            headers={CSRF_HEADER_NAME: ws_csrf},
        )
        assert r_ws_restore.status_code == 403

        # 2. WORKSPACE_MEMBER with AAL2 denied 403 on /compose-export
        await _login(client, session_service, db_session, (member_id, ws_id), aal_level=2)
        r_mem_compose = await client.get("/api/v1/admin/standalone/compose-export")
        assert r_mem_compose.status_code == 403

        # 3. SERVER_ADMIN with AAL1 denied 403 on /compose-export (require_admin_aal2)
        await _login(client, session_service, db_session, (server_admin_id, ws_id), aal_level=1)
        r_aal1 = await client.get("/api/v1/admin/standalone/compose-export")
        assert r_aal1.status_code == 403


@pytest.mark.asyncio
async def test_cat3_environment_and_mode_compatibility_parity(  # noqa: PLR0915
    db_session: AsyncSession,
    key_material: KeyMaterial,
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Category 3: Verify standalone/production parity, redaction, and error handling paths."""
    monkeypatch.setenv("KB_STANDALONE_STATUS_PATH", str(tmp_path / "missing_status.json"))
    backup_dir = tmp_path / "backups"
    backup_dir.mkdir(parents=True, exist_ok=True)
    monkeypatch.setenv("KB_BACKUP_DIR", str(backup_dir))
    monkeypatch.setenv("KB_BACKUP_SCHEDULE_PATH", str(tmp_path / "sched.json"))

    ws_id, server_admin_id, _, member_id = await _setup_workspace_and_roles(db_session)
    factory = RLSSessionFactory(db_session.bind)  # type: ignore[arg-type]
    session_service = SessionService(key_material.session_hmac_key)
    app = _create_test_app(factory, key_material, session_service)

    transport = httpx.ASGITransport(app=app)
    async with httpx.AsyncClient(transport=transport, base_url="http://test") as client:
        # 1. Production mode defaults & member redaction on /system/status
        await _login(client, session_service, db_session, (member_id, ws_id), aal_level=1)
        r_mem = await client.get("/api/v1/system/status")
        assert r_mem.status_code == 200
        mem_json = r_mem.json()
        assert mem_json["deployment_mode"] == "production_multi_container"
        assert mem_json["is_server_admin"] is False
        assert mem_json["data_mount_point"] is None
        assert mem_json["ephemeral_storage_warnings"] == []

        # 2. Cached ephemeral_storage_warnings on app.state surfaced only to SERVER_ADMIN
        app.state.ephemeral_storage_warnings = ["WARN: mock ephemeral storage"]
        csrf = await _login(
            client, session_service, db_session, (server_admin_id, ws_id), aal_level=2
        )
        r_sa = await client.get("/api/v1/admin/standalone/status")
        assert r_sa.status_code == 200
        assert r_sa.json()["ephemeral_storage_warnings"] == ["WARN: mock ephemeral storage"]

        # 3. Backup rejected in production mode (409) and short passphrase (422)
        r_not_standalone = await client.post(
            "/api/v1/admin/standalone/backup",
            json={"passphrase": "a-strong-passphrase-16+"},
            headers={CSRF_HEADER_NAME: csrf},
        )
        assert r_not_standalone.status_code == 409

        status_file = tmp_path / "standalone_status.json"
        status_file.write_text('{"mode": "standalone_embedded_pg"}', encoding="utf-8")
        monkeypatch.setenv("KB_STANDALONE_STATUS_PATH", str(status_file))
        r_short_pw = await client.post(
            "/api/v1/admin/standalone/backup",
            json={"passphrase": "short"},
            headers={CSRF_HEADER_NAME: csrf},
        )
        assert r_short_pw.status_code == 422

        with patch(
            "kanban.api.v1.system_status.run_pg_dump", side_effect=RuntimeError("dump fail")
        ):
            r_dump_err = await client.post(
                "/api/v1/admin/standalone/backup",
                json={"use_master_kek": True},
                headers={CSRF_HEADER_NAME: csrf},
            )
            assert r_dump_err.status_code == 500

        app.state.key_material = SimpleNamespace(
            session_hmac_key=key_material.session_hmac_key,
            auth_pepper=key_material.auth_pepper,
            master_kek=None,
        )
        r_bak_no_kek = await client.post(
            "/api/v1/admin/standalone/backup",
            json={"use_master_kek": True},
            headers={CSRF_HEADER_NAME: csrf},
        )
        assert r_bak_no_kek.status_code == 500
        assert r_bak_no_kek.json()["code"] == "MASTER_KEK_UNAVAILABLE"
        app.state.key_material = key_material

        # 4. Download / schedule / run-now / verify / restore parity edge cases
        assert (
            await client.get("/api/v1/admin/standalone/backups/..%2Fbad.kbbak")
        ).status_code in (400, 404)
        assert (
            await client.get("/api/v1/admin/standalone/backups/bad%20file.kbbak")
        ).status_code == 400
        assert (
            await client.get("/api/v1/admin/standalone/backups/absent.kbbak")
        ).status_code == 404

        with patch(
            "kanban.api.v1.system_status.update_backup_schedule", side_effect=ValueError("bad")
        ):
            r_sched_v = await client.put(
                "/api/v1/admin/standalone/backup-schedule",
                json={"enabled": True, "interval_hours": 1, "retention_count": 1},
                headers={CSRF_HEADER_NAME: csrf},
            )
            assert r_sched_v.status_code == 422

        with patch("kanban.api.v1.system_status.update_backup_schedule", side_effect=OSError("ro")):
            r_sched_os = await client.put(
                "/api/v1/admin/standalone/backup-schedule",
                json={"enabled": True, "interval_hours": 1, "retention_count": 1},
                headers={CSRF_HEADER_NAME: csrf},
            )
            assert r_sched_os.status_code == 500

        # run-now via ops_sock ok, ops_sock error, and direct fallback failure/None
        fake_sock = tmp_path / "run.sock"
        fake_sock.touch()
        monkeypatch.setenv("KB_OPS_SOCK", str(fake_sock))
        mock_client = MagicMock()
        mock_client.recv.side_effect = [
            json.dumps(
                {
                    "status": "ok",
                    "filename": "snap.kbbak",
                    "size_bytes": 42,
                    "duration_seconds": 0.2,
                }
            ).encode("utf-8")
            + b"\n",
            b"",
        ]
        with (
            patch("pathlib.Path.is_socket", return_value=True),
            patch("socket.socket") as mock_sock_cls,
        ):
            mock_sock_cls.return_value.__enter__.return_value = mock_client
            r_run_ops = await client.post(
                "/api/v1/admin/standalone/backups/run-now",
                headers={CSRF_HEADER_NAME: csrf},
            )
            assert r_run_ops.status_code == 200
            assert r_run_ops.json()["archive"] == "snap.kbbak"

            mock_client_err = MagicMock()
            mock_client_err.recv.side_effect = [
                json.dumps({"status": "error", "message": "ops fail"}).encode("utf-8") + b"\n",
                b"",
            ]
            mock_sock_cls.return_value.__enter__.return_value = mock_client_err
            r_run_ops_err = await client.post(
                "/api/v1/admin/standalone/backups/run-now",
                headers={CSRF_HEADER_NAME: csrf},
            )
            assert r_run_ops_err.status_code == 500

        with (
            patch("pathlib.Path.is_socket", return_value=True),
            patch("socket.socket", side_effect=OSError("connect failed")),
            patch(
                "kanban.api.v1.system_status.run_scheduled_backup_pass",
                return_value=SimpleNamespace(
                    archive_path=Path("fallback.kbbak"),
                    size_bytes=64,
                    manifest=SimpleNamespace(to_dict=lambda: {"format": "kbbak"}),
                    duration_seconds=0.1,
                ),
            ),
        ):
            r_run_fallback = await client.post(
                "/api/v1/admin/standalone/backups/run-now",
                headers={CSRF_HEADER_NAME: csrf},
            )
            assert r_run_fallback.status_code == 200
            assert r_run_fallback.json()["filename"] == "fallback.kbbak"

        monkeypatch.delenv("KB_OPS_SOCK", raising=False)
        with patch("kanban.api.v1.system_status.run_scheduled_backup_pass", return_value=None):
            assert (
                await client.post(
                    "/api/v1/admin/standalone/backups/run-now",
                    headers={CSRF_HEADER_NAME: csrf},
                )
            ).status_code == 500
        with patch(
            "kanban.api.v1.system_status.run_scheduled_backup_pass",
            side_effect=RuntimeError("fail"),
        ):
            assert (
                await client.post(
                    "/api/v1/admin/standalone/backups/run-now",
                    headers={CSRF_HEADER_NAME: csrf},
                )
            ).status_code == 500

        # use_master_kek=True takes precedence over passphrase even if both are provided
        kbkp_kek = encrypt_backup(b"PARITY_DUMP", master_kek=key_material.master_kek)
        r_prec = await client.post(
            "/api/v1/admin/standalone/backup/verify",
            json={
                "file_base64": base64.b64encode(kbkp_kek).decode("ascii"),
                "use_master_kek": True,
                "passphrase": "wrong-passphrase-ignored",
            },
            headers={CSRF_HEADER_NAME: csrf},
        )
        assert r_prec.status_code == 200
        assert r_prec.json()["format"] == "kbkp"

        # Restore missing DB URL, invalid confirm_overwrite, missing payload, traversal, 404
        monkeypatch.delenv("DATABASE_URL", raising=False)
        app.state.settings = None
        assert (
            await client.post(
                "/api/v1/admin/standalone/restore",
                json={"confirm_overwrite": "NOPE"},
                headers={CSRF_HEADER_NAME: csrf},
            )
        ).status_code == 422
        assert (
            await client.post(
                "/api/v1/admin/standalone/restore",
                json={"confirm_overwrite": "RESTORE", "filename": "../bad.kbbak"},
                headers={CSRF_HEADER_NAME: csrf},
            )
        ).status_code == 400
        assert (
            await client.post(
                "/api/v1/admin/standalone/restore",
                json={"confirm_overwrite": "RESTORE", "filename": "missing.kbbak"},
                headers={CSRF_HEADER_NAME: csrf},
            )
        ).status_code == 404
        assert (
            await client.post(
                "/api/v1/admin/standalone/restore",
                json={"confirm_overwrite": "RESTORE"},
                headers={CSRF_HEADER_NAME: csrf},
            )
        ).status_code == 422
        assert (
            await client.post(
                "/api/v1/admin/standalone/restore",
                json={
                    "confirm_overwrite": "RESTORE",
                    "file_base64": base64.b64encode(b"x").decode("ascii"),
                },
                headers={CSRF_HEADER_NAME: csrf},
            )
        ).status_code == 500

        # Verify missing payload / invalid base64 / invalid filename / 404
        assert (
            await client.post(
                "/api/v1/admin/standalone/backup/verify",
                json={"file_base64": "a"},
                headers={CSRF_HEADER_NAME: csrf},
            )
        ).status_code == 422
        assert (
            await client.post(
                "/api/v1/admin/standalone/backup/verify",
                json={"filename": "../evil.kbbak"},
                headers={CSRF_HEADER_NAME: csrf},
            )
        ).status_code == 400
        assert (
            await client.post(
                "/api/v1/admin/standalone/backup/verify",
                json={"filename": "absent.kbbak"},
                headers={CSRF_HEADER_NAME: csrf},
            )
        ).status_code == 404


@pytest.mark.asyncio
async def test_cat4_upload_size_cap_streaming_boundaries_and_cleanup(  # noqa: PLR0915
    db_session: AsyncSession,
    key_material: KeyMaterial,
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Category 4: Enforce hard upload size cap across multipart, streaming, JSON, and ops_sock."""
    monkeypatch.setenv("TMPDIR", str(tmp_path))
    monkeypatch.setattr(tempfile, "tempdir", str(tmp_path))
    monkeypatch.setenv(
        "DATABASE_URL",
        "postgresql+asyncpg://kanban_test@/kanban_test?host=/tmp/kb-pgsock",
    )
    ws_id, server_admin_id, _, _ = await _setup_workspace_and_roles(db_session)
    factory = RLSSessionFactory(db_session.bind)  # type: ignore[arg-type]
    session_service = SessionService(key_material.session_hmac_key)
    app = _create_test_app(factory, key_material, session_service)

    before_dirs = _list_private_restore_dirs()
    monkeypatch.setattr(system_status_api, "MAX_RESTORE_UPLOAD_BYTES", 1024)
    monkeypatch.setattr(system_status_api, "RESTORE_STREAM_CHUNK_BYTES", 256)

    transport = httpx.ASGITransport(app=app)
    async with httpx.AsyncClient(transport=transport, base_url="http://test") as client:
        csrf = await _login(client, session_service, db_session, (server_admin_id, ws_id))

        # 1. Exact boundary (1024 bytes) succeeds
        with patch(
            "kanban.api.v1.system_status.restore_backup",
            return_value=SimpleNamespace(
                workspaces_verified=1, links_audited=0, duration_seconds=0.1
            ),
        ):
            r_exact = await client.post(
                "/api/v1/admin/standalone/restore",
                files={"file": ("exact.kbbak", b"A" * 1024, "application/octet-stream")},
                data={"confirm_overwrite": "RESTORE", "passphrase": "pass"},
                headers={CSRF_HEADER_NAME: csrf},
            )
            assert r_exact.status_code == 200

        # 2. One byte over limit (1025 bytes) via multi-chunk UploadFile streaming fails 413 & cleans up
        r_over = await client.post(
            "/api/v1/admin/standalone/restore",
            files={"file": ("over.kbbak", b"B" * 1025, "application/octet-stream")},
            data={"confirm_overwrite": "RESTORE", "passphrase": "pass"},
            headers={CSRF_HEADER_NAME: csrf},
        )
        assert r_over.status_code == 413
        assert r_over.json()["code"] == "PAYLOAD_TOO_LARGE"
        assert _list_private_restore_dirs() == before_dirs

        # 3. Declared oversized Content-Length fails fast with 413
        r_cl = await client.post(
            "/api/v1/admin/standalone/restore",
            content=b"{}",
            headers={
                CSRF_HEADER_NAME: csrf,
                "Content-Type": "application/json",
                "Content-Length": "999999",
            },
        )
        assert r_cl.status_code == 413
        assert r_cl.json()["code"] == "PAYLOAD_TOO_LARGE"

        # 4. Chunked multipart stream without Content-Length exceeding raw limit fails 413 mid-stream
        async def _chunked_multipart() -> AsyncIterator[bytes]:
            yield b'--bound\r\nContent-Disposition: form-data; name="file"; filename="big.kbbak"\r\n\r\n'
            for _ in range(10):
                yield b"X" * 300
            yield b"\r\n--bound--\r\n"

        r_stream = await client.post(
            "/api/v1/admin/standalone/restore",
            content=_chunked_multipart(),
            headers={
                CSRF_HEADER_NAME: csrf,
                "Content-Type": "multipart/form-data; boundary=bound",
            },
        )
        assert r_stream.status_code == 413
        assert r_stream.json()["code"] == "PAYLOAD_TOO_LARGE"

        # 5. Non-numeric Content-Length falls through cleanly to payload validation
        r_bad_cl = await client.post(
            "/api/v1/admin/standalone/restore",
            json={"confirm_overwrite": "RESTORE", "file_base64": "a"},
            headers={CSRF_HEADER_NAME: csrf, "Content-Length": "not-a-number"},
        )
        assert r_bad_cl.status_code == 422

        # 6. JSON file_base64 exceeding decoded limit fails 413
        r_b64_over = await client.post(
            "/api/v1/admin/standalone/restore",
            json={
                "confirm_overwrite": "RESTORE",
                "passphrase": "pass",
                "file_base64": base64.b64encode(b"Z" * 1025).decode("ascii"),
            },
            headers={CSRF_HEADER_NAME: csrf},
        )
        assert r_b64_over.status_code == 413
        assert r_b64_over.json()["code"] == "PAYLOAD_TOO_LARGE"

        # 7. Empty 0-byte multipart upload fails 422 and cleans up temp dir
        r_empty_mp = await client.post(
            "/api/v1/admin/standalone/restore",
            files={"file": ("empty.kbbak", b"", "application/octet-stream")},
            data={"confirm_overwrite": "RESTORE", "passphrase": "pass"},
            headers={CSRF_HEADER_NAME: csrf},
        )
        assert r_empty_mp.status_code == 422
        assert r_empty_mp.json()["code"] == "MISSING_BACKUP_PAYLOAD"
        assert _list_private_restore_dirs() == before_dirs

        r_empty_ver = await client.post(
            "/api/v1/admin/standalone/backup/verify",
            files={"file": ("empty.kbbak", b"", "application/octet-stream")},
            data={"passphrase": "pass"},
            headers={CSRF_HEADER_NAME: csrf},
        )
        assert r_empty_ver.status_code == 422
        assert _list_private_restore_dirs() == before_dirs

        # 8. Single-return and chunked AsyncMock readers enforce cap and succeed within bounds
        mock_req = MagicMock()
        mock_req.headers = {"content-type": "multipart/form-data; boundary=b"}
        mock_req.form = AsyncMock(
            return_value={
                "file": SimpleNamespace(
                    read=AsyncMock(return_value=b"M" * 1025),
                    filename="mock.kbbak",
                ),
                "confirm_overwrite": "RESTORE",
                "passphrase": "pass",
            }
        )
        mock_req.app.state.settings = Settings()
        mock_req.app.state.key_material = key_material
        with pytest.raises(ProblemException) as exc_mock_cap:
            await system_status_api.restore_backup_endpoint(mock_req)
        assert exc_mock_cap.value.status == 413

        mock_req_ok = MagicMock()
        mock_req_ok.headers = {"content-type": "multipart/form-data; boundary=b"}
        mock_req_ok.form = AsyncMock(
            return_value={
                "file": SimpleNamespace(
                    read=AsyncMock(return_value=b"M" * 64),
                    filename="mock.kbbak",
                ),
                "confirm_overwrite": "RESTORE",
                "use_master_kek": "true",
                "passphrase": "ignored-when-kek-true",
            }
        )
        mock_req_ok.app.state.settings = Settings()
        mock_req_ok.app.state.key_material = key_material
        with patch(
            "kanban.api.v1.system_status.restore_backup",
            return_value=SimpleNamespace(
                workspaces_verified=1, links_audited=0, duration_seconds=0.1
            ),
        ):
            res_mock_ok = await system_status_api.restore_backup_endpoint(mock_req_ok)
            assert res_mock_ok["status"] == "success"

        mock_req_chunks_ok = MagicMock()
        mock_req_chunks_ok.headers = {"content-type": "multipart/form-data; boundary=b"}
        mock_req_chunks_ok.form = AsyncMock(
            return_value={
                "file": SimpleNamespace(
                    read=AsyncMock(side_effect=[b"A" * 256, b"B" * 256, b""]),
                    filename="chunked.kbbak",
                ),
                "confirm_overwrite": "RESTORE",
                "passphrase": "pass",
            }
        )
        mock_req_chunks_ok.app.state.settings = Settings()
        mock_req_chunks_ok.app.state.key_material = key_material
        with patch(
            "kanban.api.v1.system_status.restore_backup",
            return_value=SimpleNamespace(
                workspaces_verified=1, links_audited=0, duration_seconds=0.1
            ),
        ):
            res_chunks_ok = await system_status_api.restore_backup_endpoint(mock_req_chunks_ok)
            assert res_chunks_ok["status"] == "success"

        mock_req_chunks_over = MagicMock()
        mock_req_chunks_over.headers = {"content-type": "multipart/form-data; boundary=b"}
        mock_req_chunks_over.form = AsyncMock(
            return_value={
                "file": SimpleNamespace(
                    read=AsyncMock(
                        side_effect=[b"A" * 256, b"B" * 256, b"C" * 256, b"D" * 256, b"E", b""]
                    ),
                    filename="chunked_over.kbbak",
                ),
                "confirm_overwrite": "RESTORE",
                "passphrase": "pass",
            }
        )
        mock_req_chunks_over.app.state.settings = Settings()
        mock_req_chunks_over.app.state.key_material = key_material
        with pytest.raises(ProblemException) as exc_chunks_over:
            await system_status_api.restore_backup_endpoint(mock_req_chunks_over)
        assert exc_chunks_over.value.status == 413

        # 8b. Multipart request missing 'file' field fails 422 cleanly
        r_no_file_mp = await client.post(
            "/api/v1/admin/standalone/restore",
            headers={
                CSRF_HEADER_NAME: csrf,
                "Content-Type": "multipart/form-data; boundary=missingfile",
            },
            content=(
                b'--missingfile\r\nContent-Disposition: form-data; name="confirm_overwrite"'
                b"\r\n\r\nRESTORE\r\n--missingfile--\r\n"
            ),
        )
        assert r_no_file_mp.status_code == 422

    # 9. Ops socket response size cap prevents unbounded memory allocation
    monkeypatch.setattr(system_status_api, "MAX_OPS_RPC_RESPONSE_BYTES", 64)
    fake_sock = tmp_path / "bounded.sock"
    fake_sock.touch()
    mock_sock_client = MagicMock()
    mock_sock_client.recv.return_value = b"{" + b"a" * 128
    with patch("socket.socket") as mock_sock_cls:
        mock_sock_cls.return_value.__enter__.return_value = mock_sock_client
        with pytest.raises(OSError, match="exceeded maximum allowed size"):
            system_status_api._send_ops_socket_rpc(fake_sock, {"op": "ping"}, timeout=5.0)  # noqa: SLF001

    assert _list_private_restore_dirs() == before_dirs


def test_cat2_ops_socket_dispatch_restore_stages_for_postgres_and_cleans_up(  # noqa: PLR0915
    tmp_path: Path,
) -> None:
    """Category 2 (KAN-636-rc2 Finding 1): PID-1 stages 0o700/0o600 postgres copy & cleans up."""
    src_dir = tmp_path / "uvicorn_restore"
    src_dir.mkdir(mode=0o700)
    src_dir.chmod(0o700)
    src_archive = src_dir / "restore_target.kbbak"
    payload_bytes = b"KBBAK_CROSS_UID_TEST_PAYLOAD_" + (b"Z" * 1024)
    src_archive.write_bytes(payload_bytes)
    src_archive.chmod(0o600)

    mock_kr = SimpleNamespace(
        master_kek=b"k" * 32,
        master_kek_b64=base64.b64encode(b"k" * 32).decode("ascii"),
        auth_pepper_b64=base64.b64encode(b"p" * 32).decode("ascii"),
        kanban_app_password_str="app-pw",  # noqa: S106
    )
    server = ep.OpsSocketServer(run_dir=str(tmp_path), keyring=mock_kr)  # type: ignore[arg-type]
    req_json = json.dumps(
        {
            "op": "restore_backup",
            "archive_path": str(src_archive),
            "passphrase": "strong-passphrase-16+",
            "confirm_overwrite": True,
            "run_dir": str(tmp_path),
        }
    )

    pg_pw = SimpleNamespace(pw_uid=109, pw_gid=114)
    before_pg_dirs = set(Path("/tmp").glob("kb_pg_restore_*"))

    # 1. returncode == 0: staged copy is postgres-owned 0o700/0o600, root restores files, finally cleans up
    observed_staged: list[tuple[Path, Path]] = []
    chown_calls: list[tuple[Path, int, int]] = []

    def _spy_chown(path: os.PathLike[str] | str, uid: int, gid: int, **_kwargs: object) -> None:
        chown_calls.append((Path(path), uid, gid))

    def _run_pg_ok(
        _cmd: list[str],
        *,
        input_data: str | None = None,
        **_kwargs: object,
    ) -> SimpleNamespace:
        assert input_data is not None
        pg_req = json.loads(input_data)
        assert pg_req["_db_only"] is True
        staged_file = Path(pg_req["archive_path"])
        staged_dir = staged_file.parent
        assert staged_file != src_archive
        assert staged_file.read_bytes() == payload_bytes
        assert stat.S_IMODE(staged_dir.stat().st_mode) == 0o700
        assert stat.S_IMODE(staged_file.stat().st_mode) == 0o600
        observed_staged.append((staged_dir, staged_file))
        return SimpleNamespace(
            returncode=0,
            stdout=json.dumps({"status": "ok", "report": {"workspaces_verified": 2}}),
            stderr="",
        )

    def _fake_restore_files(req: dict[str, Any]) -> tuple[bool, int]:
        assert req["archive_path"] == str(src_archive)
        return True, 4

    with (
        patch("deploy.standalone.entrypoint.os.geteuid", return_value=0),
        patch("deploy.standalone.entrypoint.pwd.getpwnam", return_value=pg_pw),
        patch("deploy.standalone.entrypoint.os.chown", side_effect=_spy_chown),
        patch("deploy.standalone.entrypoint.run_as_postgres", side_effect=_run_pg_ok),
        patch(
            "deploy.standalone.entrypoint._restore_files_as_root",
            side_effect=_fake_restore_files,
        ),
        patch("deploy.standalone.entrypoint.load_or_create_keyring", return_value=mock_kr),
    ):
        resp_ok = json.loads(server._dispatch_privileged_op(req_json))  # noqa: SLF001

    assert resp_ok["status"] == "ok"
    assert resp_ok["report"]["secrets_restored"] is True
    assert resp_ok["report"]["attachments_restored"] == 4
    staged_dir_ok, staged_file_ok = observed_staged[-1]
    assert (staged_file_ok, 109, 114) in chown_calls
    assert (staged_dir_ok, 109, 114) in chown_calls
    assert not staged_file_ok.exists()
    assert not staged_dir_ok.exists()
    assert set(Path("/tmp").glob("kb_pg_restore_*")) == before_pg_dirs

    # 2. returncode != 0: finally block STILL unconditionally deletes staged dir/file
    def _run_pg_fail(
        _cmd: list[str],
        *,
        input_data: str | None = None,
        **_kwargs: object,
    ) -> SimpleNamespace:
        assert input_data is not None
        pg_req = json.loads(input_data)
        staged_file = Path(pg_req["archive_path"])
        observed_staged.append((staged_file.parent, staged_file))
        return SimpleNamespace(
            returncode=1,
            stdout=json.dumps(
                {"status": "error", "error_type": "RestoreError", "message": "pg_restore failed"}
            ),
            stderr="",
        )

    with (
        patch("deploy.standalone.entrypoint.os.geteuid", return_value=0),
        patch("deploy.standalone.entrypoint.pwd.getpwnam", return_value=pg_pw),
        patch("deploy.standalone.entrypoint.os.chown", side_effect=_spy_chown),
        patch("deploy.standalone.entrypoint.run_as_postgres", side_effect=_run_pg_fail),
        patch("deploy.standalone.entrypoint._restore_files_as_root") as mock_root_files,
    ):
        resp_fail = json.loads(server._dispatch_privileged_op(req_json))  # noqa: SLF001

    assert resp_fail["status"] == "error"
    mock_root_files.assert_not_called()
    staged_dir_fail, staged_file_fail = observed_staged[-1]
    assert not staged_file_fail.exists()
    assert not staged_dir_fail.exists()
    assert set(Path("/tmp").glob("kb_pg_restore_*")) == before_pg_dirs

    # 3. Exception raised by run_as_postgres: finally block STILL deletes staged dir/file
    def _run_pg_raises(
        _cmd: list[str],
        *,
        input_data: str | None = None,
        **_kwargs: object,
    ) -> SimpleNamespace:
        assert input_data is not None
        pg_req = json.loads(input_data)
        staged_file = Path(pg_req["archive_path"])
        observed_staged.append((staged_file.parent, staged_file))
        msg = "setpriv crashed"
        raise RuntimeError(msg)

    with (
        patch("deploy.standalone.entrypoint.os.geteuid", return_value=0),
        patch("deploy.standalone.entrypoint.pwd.getpwnam", return_value=pg_pw),
        patch("deploy.standalone.entrypoint.os.chown", side_effect=_spy_chown),
        patch("deploy.standalone.entrypoint.run_as_postgres", side_effect=_run_pg_raises),
        pytest.raises(RuntimeError, match="setpriv crashed"),
    ):
        server._dispatch_privileged_op(req_json)  # noqa: SLF001

    staged_dir_exc, staged_file_exc = observed_staged[-1]
    assert not staged_file_exc.exists()
    assert not staged_dir_exc.exists()
    assert set(Path("/tmp").glob("kb_pg_restore_*")) == before_pg_dirs

    # 4. Error during staging itself (e.g. chown failure) cleans up temp dir cleanly
    with (
        patch("deploy.standalone.entrypoint.pwd.getpwnam", return_value=pg_pw),
        patch("deploy.standalone.entrypoint.os.chown", side_effect=PermissionError("eperm")),
        pytest.raises(PermissionError, match="eperm"),
    ):
        ep._stage_archive_for_postgres(src_archive)  # noqa: SLF001
    assert set(Path("/tmp").glob("kb_pg_restore_*")) == before_pg_dirs

    # 5. returncode == 0 with secrets_restored=False skips keyring reload and returns att_restored
    with (
        patch("deploy.standalone.entrypoint.os.geteuid", return_value=0),
        patch("deploy.standalone.entrypoint.pwd.getpwnam", return_value=pg_pw),
        patch("deploy.standalone.entrypoint.os.chown", side_effect=_spy_chown),
        patch("deploy.standalone.entrypoint.run_as_postgres", side_effect=_run_pg_ok),
        patch(
            "deploy.standalone.entrypoint._restore_files_as_root",
            return_value=(False, 2),
        ),
        patch("deploy.standalone.entrypoint.load_or_create_keyring") as mock_reload_kr,
    ):
        resp_no_sec = json.loads(server._dispatch_privileged_op(req_json))  # noqa: SLF001
    assert resp_no_sec["status"] == "ok"
    assert resp_no_sec["report"]["secrets_restored"] is False
    assert resp_no_sec["report"]["attachments_restored"] == 2
    mock_reload_kr.assert_not_called()
    assert set(Path("/tmp").glob("kb_pg_restore_*")) == before_pg_dirs

    # 6. Symlinked archive_path is rejected before staging
    sym_archive = tmp_path / "sym_archive.kbbak"
    sym_archive.symlink_to(src_archive)
    sym_req_json = json.dumps(
        {
            "op": "restore_backup",
            "archive_path": str(sym_archive),
            "passphrase": "strong-passphrase-16+",
            "confirm_overwrite": True,
            "run_dir": str(tmp_path),
        }
    )
    with (
        patch("deploy.standalone.entrypoint.os.geteuid", return_value=0),
        pytest.raises(ValueError, match="must not be a symlink"),
    ):
        server._dispatch_privileged_op(sym_req_json)  # noqa: SLF001
    assert set(Path("/tmp").glob("kb_pg_restore_*")) == before_pg_dirs


@pytest.mark.asyncio
async def test_cat4_asgi_multipart_streams_to_disk_without_email_buffering(  # noqa: PLR0915
    db_session: AsyncSession,
    key_material: KeyMaterial,
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Category 4 (KAN-636-rc2 Finding 2): ASGI multipart streams to disk without RAM buffering."""
    monkeypatch.setenv("TMPDIR", str(tmp_path))
    monkeypatch.setattr(tempfile, "tempdir", str(tmp_path))
    monkeypatch.setenv(
        "DATABASE_URL",
        "postgresql+asyncpg://kanban_test@/kanban_test?host=/tmp/kb-pgsock",
    )
    ws_id, server_admin_id, _, _ = await _setup_workspace_and_roles(db_session)
    factory = RLSSessionFactory(db_session.bind)  # type: ignore[arg-type]
    session_service = SessionService(key_material.session_hmac_key)
    app = _create_test_app(factory, key_material, session_service)

    before_dirs = _list_private_restore_dirs()
    monkeypatch.setattr(system_status_api, "MAX_RESTORE_UPLOAD_BYTES", 1024)
    monkeypatch.setattr(system_status_api, "RESTORE_STREAM_CHUNK_BYTES", 256)

    # Ensure email.message_from_bytes is never called on real ASGI multipart requests
    monkeypatch.setattr(
        email,
        "message_from_bytes",
        MagicMock(side_effect=AssertionError("must not buffer via email.message_from_bytes")),
        raising=False,
    )

    transport = httpx.ASGITransport(app=app)
    async with httpx.AsyncClient(transport=transport, base_url="http://test") as client:
        csrf = await _login(client, session_service, db_session, (server_admin_id, ws_id))

        # 1. Streamed multipart with preamble, quoted boundary, split boundary, false-boundary bytes,
        # part without Content-Disposition, and trailing form fields after the file part
        binary_payload = (b"HDR\x00\x01" + b"\r\n--myboundX_false_match\r\n" + b"Z" * 800)[:960]

        async def _stream_valid() -> AsyncIterator[bytes]:
            yield b"ignored preamble"
            yield b"ignored\r\n--my"
            yield b"bound\r\nContent-Type: text/plain\r\n\r\nignored-part"
            yield b"\r\n--mybound\r\nContent-Disposition: form-data;\r\n"
            yield b' name="file"; filename="streamed.kbbak"\r\n'
            yield b"Content-Type: application/octet-stream\r\n\r\n"
            for i in range(0, len(binary_payload), 170):
                yield binary_payload[i : i + 170]
            yield b"\r\n--mybound"
            yield b'\r\nContent-Disposition: form-data; name="confirm_overwrite"\r\n\r\nRESTORE'
            yield b'\r\n--mybound\r\nContent-Disposition: form-data; name="use_master_kek"\r\n\r\ntrue'
            yield b"\r\n--mybound--\r\n"

        disk_snapshots: list[tuple[bytes, int, int]] = []

        def _capture_streamed(*, archive_path: Path, **_kwargs: object) -> SimpleNamespace:
            disk_snapshots.append(
                (
                    archive_path.read_bytes(),
                    stat.S_IMODE(archive_path.parent.stat().st_mode),
                    stat.S_IMODE(archive_path.stat().st_mode),
                )
            )
            return SimpleNamespace(workspaces_verified=1, links_audited=2, duration_seconds=0.1)

        with patch("kanban.api.v1.system_status.restore_backup", side_effect=_capture_streamed):
            r_ok = await client.post(
                "/api/v1/admin/standalone/restore",
                content=_stream_valid(),
                headers={
                    CSRF_HEADER_NAME: csrf,
                    "Content-Type": 'multipart/form-data; boundary="mybound"',
                },
            )
        assert r_ok.status_code == 200
        assert r_ok.json()["links_audited"] == 2
        assert disk_snapshots[-1] == (binary_payload, 0o700, 0o600)
        assert _list_private_restore_dirs() == before_dirs

        # 2. Oversized file stream (> MAX_RESTORE_UPLOAD_BYTES) aborts mid-stream with 413 and removes tmp_dir
        chunks_yielded = 0

        async def _stream_over_cap() -> AsyncIterator[bytes]:
            nonlocal chunks_yielded
            yield b'--capbound\r\nContent-Disposition: form-data; name="file"; filename="big.kbbak"\r\n\r\n'
            for _ in range(10):
                chunks_yielded += 1
                yield b"Q" * 300
            yield b"\r\n--capbound--\r\n"

        r_over = await client.post(
            "/api/v1/admin/standalone/restore",
            content=_stream_over_cap(),
            headers={
                CSRF_HEADER_NAME: csrf,
                "Content-Type": "multipart/form-data; boundary=capbound",
            },
        )
        assert r_over.status_code == 413
        assert r_over.json()["code"] == "PAYLOAD_TOO_LARGE"
        assert _list_private_restore_dirs() == before_dirs

        # 3. Multipart edge/error cases: missing/empty boundary, truncated body, oversized field/headers/preamble
        r_no_boundary = await client.post(
            "/api/v1/admin/standalone/restore",
            content=b"--abc\r\n",
            headers={
                CSRF_HEADER_NAME: csrf,
                "Content-Type": "multipart/form-data; charset=utf-8; boundary=",
            },
        )
        assert r_no_boundary.status_code == 400
        assert r_no_boundary.json()["code"] == "INVALID_MULTIPART_REQUEST"
        assert _list_private_restore_dirs() == before_dirs

        r_truncated = await client.post(
            "/api/v1/admin/standalone/restore",
            content=b'--trunc\r\nContent-Disposition: form-data; name="file"\r\n\r\nPARTIAL',
            headers={
                CSRF_HEADER_NAME: csrf,
                "Content-Type": "multipart/form-data; boundary=trunc",
            },
        )
        assert r_truncated.status_code == 400
        assert r_truncated.json()["code"] == "INVALID_MULTIPART_REQUEST"
        assert _list_private_restore_dirs() == before_dirs

        # Oversized non-file field (> MAX_MULTIPART_FIELD_BYTES)
        monkeypatch.setattr(system_status_api, "MAX_MULTIPART_FIELD_BYTES", 32)
        r_big_field = await client.post(
            "/api/v1/admin/standalone/restore",
            content=(
                b'--fld\r\nContent-Disposition: form-data; name="passphrase"\r\n\r\n'
                + b"P" * 128
                + b"\r\n--fld--\r\n"
            ),
            headers={
                CSRF_HEADER_NAME: csrf,
                "Content-Type": "multipart/form-data; boundary=fld",
            },
        )
        assert r_big_field.status_code == 413
        assert _list_private_restore_dirs() == before_dirs

        # Oversized part headers (> MAX_MULTIPART_HEADER_BYTES), both single-chunk and streaming
        monkeypatch.setattr(system_status_api, "MAX_MULTIPART_HEADER_BYTES", 32)
        r_big_hdr = await client.post(
            "/api/v1/admin/standalone/restore",
            content=(
                b'--hdr\r\nContent-Disposition: form-data; name="passphrase"; extra="'
                + b"H" * 64
                + b'"\r\n\r\nval\r\n--hdr--\r\n'
            ),
            headers={
                CSRF_HEADER_NAME: csrf,
                "Content-Type": "multipart/form-data; boundary=hdr",
            },
        )
        assert r_big_hdr.status_code == 400
        assert _list_private_restore_dirs() == before_dirs

        async def _stream_big_hdr() -> AsyncIterator[bytes]:
            yield b'--hdr\r\nContent-Disposition: form-data; name="passphrase"; extra="'
            yield b"H" * 64

        r_big_hdr_stream = await client.post(
            "/api/v1/admin/standalone/restore",
            content=_stream_big_hdr(),
            headers={
                CSRF_HEADER_NAME: csrf,
                "Content-Type": "multipart/form-data; boundary=hdr",
            },
        )
        assert r_big_hdr_stream.status_code == 400
        assert _list_private_restore_dirs() == before_dirs

        # Oversized preamble (> MAX_MULTIPART_PREAMBLE_BYTES), both single-chunk and streaming
        monkeypatch.setattr(system_status_api, "MAX_MULTIPART_PREAMBLE_BYTES", 32)
        r_big_pre = await client.post(
            "/api/v1/admin/standalone/restore",
            content=(b"X" * 128) + b"\r\n--pre--\r\n",
            headers={
                CSRF_HEADER_NAME: csrf,
                "Content-Type": "multipart/form-data; boundary=pre",
            },
        )
        assert r_big_pre.status_code == 400
        assert _list_private_restore_dirs() == before_dirs

        async def _stream_big_pre() -> AsyncIterator[bytes]:
            for _ in range(4):
                yield b"X" * 24

        r_big_pre_stream = await client.post(
            "/api/v1/admin/standalone/restore",
            content=_stream_big_pre(),
            headers={
                CSRF_HEADER_NAME: csrf,
                "Content-Type": "multipart/form-data; boundary=pre",
            },
        )
        assert r_big_pre_stream.status_code == 400
        assert _list_private_restore_dirs() == before_dirs

        # Immediate closing boundary (--empty--) yields 422 missing payload
        r_close_only = await client.post(
            "/api/v1/admin/standalone/restore",
            content=b"--empty--\r\n",
            headers={
                CSRF_HEADER_NAME: csrf,
                "Content-Type": "multipart/form-data; boundary=empty",
            },
        )
        assert r_close_only.status_code == 422
        assert _list_private_restore_dirs() == before_dirs


@pytest.mark.asyncio
async def test_cat4_json_limits_middleware_allows_large_multipart_and_caps_json(  # noqa: PLR0915
    db_session: AsyncSession,
    key_material: KeyMaterial,
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Category 4 (KAN-636-rc3 Finding 1): JsonLimitsMiddleware allows >2 MiB multipart only."""
    assert is_backup_upload_path("/api/v1/admin/standalone/restore") is True
    assert is_backup_upload_path("/api/v1/admin/standalone/backup/verify") is True
    assert is_backup_upload_path("/api/v1/admin/standalone/../restore") is False
    assert is_backup_upload_path("/api/v1/admin/standalone/other") is False
    assert (
        max_body_bytes_for_path(
            "/api/v1/admin/standalone/restore", media_type="multipart/form-data"
        )
        == BACKUP_UPLOAD_MAX_BODY_BYTES
    )
    assert (
        max_body_bytes_for_path(
            "/api/v1/admin/standalone/backup/verify", media_type="multipart/form-data"
        )
        == BACKUP_UPLOAD_MAX_BODY_BYTES
    )
    assert (
        max_body_bytes_for_path("/api/v1/admin/standalone/restore", media_type="application/json")
        == DEFAULT_MAX_BODY_BYTES
    )
    assert max_body_bytes_for_path("/api/v1/admin/standalone/restore") == DEFAULT_MAX_BODY_BYTES

    backup_dir = tmp_path / "backups"
    backup_dir.mkdir(parents=True, exist_ok=True)
    monkeypatch.setenv("KB_BACKUP_DIR", str(backup_dir))
    monkeypatch.setenv(
        "DATABASE_URL",
        "postgresql+asyncpg://kanban_test@/kanban_test?host=/tmp/kb-pgsock",
    )

    ws_id, server_admin_id, _, _ = await _setup_workspace_and_roles(db_session)
    factory = RLSSessionFactory(db_session.bind)  # type: ignore[arg-type]
    session_service = SessionService(key_material.session_hmac_key)
    app = _create_test_app(factory, key_material, session_service)
    app.add_middleware(JsonLimitsMiddleware)

    three_mib = 3 * 1024 * 1024
    three_mib_payload = b"K" * three_mib
    observed_verify_sizes: list[int] = []
    observed_restore_sizes: list[int] = []

    def _spy_verify(path: Path, _ks: KeySource) -> SimpleNamespace:
        observed_verify_sizes.append(path.stat().st_size)
        return SimpleNamespace(to_dict=lambda: {"version": 1})

    def _spy_restore(*, archive_path: Path, **_kwargs: object) -> SimpleNamespace:
        observed_restore_sizes.append(archive_path.stat().st_size)
        return SimpleNamespace(workspaces_verified=1, links_audited=0, duration_seconds=0.1)

    transport = httpx.ASGITransport(app=app)
    async with httpx.AsyncClient(transport=transport, base_url="http://test") as client:
        csrf = await _login(client, session_service, db_session, (server_admin_id, ws_id))

        async def _stream_3mib(extra_fields: dict[str, str]) -> AsyncIterator[bytes]:
            yield (
                b'--r3mp\r\nContent-Disposition: form-data; name="file"; filename="big.kbbak"\r\n'
                b"Content-Type: application/octet-stream\r\n\r\n"
            )
            chunk_sz = 256 * 1024
            for offset in range(0, len(three_mib_payload), chunk_sz):
                yield three_mib_payload[offset : offset + chunk_sz]
            for name, val in extra_fields.items():
                yield (
                    f'\r\n--r3mp\r\nContent-Disposition: form-data; name="{name}"\r\n\r\n{val}'
                ).encode()
            yield b"\r\n--r3mp--\r\n"

        # 1. > 2 MiB (3 MiB) streaming multipart upload succeeds on both /backup/verify and /restore
        with patch("kanban.api.v1.system_status.verify_backup", side_effect=_spy_verify):
            r_v = await client.post(
                "/api/v1/admin/standalone/backup/verify",
                content=_stream_3mib({"passphrase": "strong-passphrase-16+"}),
                headers={
                    CSRF_HEADER_NAME: csrf,
                    "Content-Type": "multipart/form-data; boundary=r3mp",
                },
            )
        assert r_v.status_code == 200
        assert r_v.json()["size_bytes"] == three_mib
        assert observed_verify_sizes == [three_mib]

        with patch("kanban.api.v1.system_status.restore_backup", side_effect=_spy_restore):
            r_r = await client.post(
                "/api/v1/admin/standalone/restore",
                content=_stream_3mib(
                    {"confirm_overwrite": "RESTORE", "passphrase": "strong-passphrase-16+"}
                ),
                headers={
                    CSRF_HEADER_NAME: csrf,
                    "Content-Type": "multipart/form-data; boundary=r3mp",
                },
            )
        assert r_r.status_code == 200
        assert r_r.json()["status"] == "success"
        assert observed_restore_sizes == [three_mib]

        # 2. Buffered application/json > 2 MiB MUST STILL fail 413 at JsonLimitsMiddleware
        oversized_json = b'{"file_base64":"' + (b"A" * (DEFAULT_MAX_BODY_BYTES + 1024)) + b'"}'
        for endpoint in (
            "/api/v1/admin/standalone/backup/verify",
            "/api/v1/admin/standalone/restore",
        ):
            r_json_over = await client.post(
                endpoint,
                content=oversized_json,
                headers={CSRF_HEADER_NAME: csrf, "Content-Type": "application/json"},
            )
            assert r_json_over.status_code == 413
            assert r_json_over.json()["code"] == "PAYLOAD_TOO_LARGE"

        # 3. Non-multipart binary stream > 2 MiB also blocked at 2 MiB
        r_octet_over = await client.post(
            "/api/v1/admin/standalone/restore",
            content=b"X" * (DEFAULT_MAX_BODY_BYTES + 64),
            headers={CSRF_HEADER_NAME: csrf, "Content-Type": "application/octet-stream"},
        )
        assert r_octet_over.status_code == 413
        assert r_octet_over.json()["code"] == "PAYLOAD_TOO_LARGE"

        # 4. Multipart Content-Length exceeding BACKUP_UPLOAD_MAX_BODY_BYTES rejected 413
        r_mp_over_cl = await client.post(
            "/api/v1/admin/standalone/restore",
            content=b"--x--\r\n",
            headers={
                CSRF_HEADER_NAME: csrf,
                "Content-Type": "multipart/form-data; boundary=x",
                "Content-Length": str(BACKUP_UPLOAD_MAX_BODY_BYTES + 1),
            },
        )
        assert r_mp_over_cl.status_code == 413
        assert r_mp_over_cl.json()["code"] == "PAYLOAD_TOO_LARGE"


def test_cat3_disk_backed_staging_and_stale_dir_sweep(  # noqa: PLR0915
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Category 3 (KAN-636-rc3 Finding 2): Disk-backed staging under backup_dir & stale sweep."""
    # 1. system_status._create_private_temp_dir anchors inside backup_dir/.staging when configured
    backup_dir = tmp_path / "backups"
    backup_dir.mkdir()
    monkeypatch.setenv("KB_BACKUP_DIR", str(backup_dir))
    created = system_status_api._create_private_temp_dir("kb_verify_")  # noqa: SLF001
    try:
        assert created.parent == backup_dir / ".staging"
        assert stat.S_IMODE(created.parent.stat().st_mode) == 0o700
        assert stat.S_IMODE(created.stat().st_mode) == 0o700
    finally:
        created.rmdir()

    # 2. Fallback to tempfile.gettempdir() when backup_dir is a symlink or unwritable
    sym_backup = tmp_path / "sym_backups"
    sym_backup.symlink_to(backup_dir)
    monkeypatch.setenv("KB_BACKUP_DIR", str(sym_backup))
    monkeypatch.setattr(tempfile, "tempdir", str(tmp_path))
    fallback_dir = system_status_api._create_private_temp_dir("kb_restore_")  # noqa: SLF001
    try:
        assert fallback_dir.parent == tmp_path
    finally:
        fallback_dir.rmdir()

    ro_backup = tmp_path / "ro_backups"
    ro_backup.mkdir()
    ro_backup.chmod(0o500)
    monkeypatch.setenv("KB_BACKUP_DIR", str(ro_backup))
    try:
        with patch("kanban.api.v1.system_status.os.access", return_value=False):
            fallback_ro = system_status_api._create_private_temp_dir("kb_verify_")  # noqa: SLF001
            try:
                assert fallback_ro.parent == tmp_path
            finally:
                fallback_ro.rmdir()
    finally:
        ro_backup.chmod(0o700)

    # 3. system_status.sweep_stale_staging_dirs removes only stale kb_verify_*/kb_restore_* dirs
    staging_root = backup_dir / ".staging"
    staging_root.mkdir(exist_ok=True)
    stale_v = staging_root / "kb_verify_stale1"
    stale_r = staging_root / "kb_restore_stale2"
    fresh_v = staging_root / "kb_verify_fresh1"
    unrelated = staging_root / "keep_me"
    symlink_dir = staging_root / "kb_verify_sym"
    for d in (stale_v, stale_r, fresh_v, unrelated):
        d.mkdir()
    symlink_dir.symlink_to(fresh_v)
    old_ts = time.time() - 7200.0
    os.utime(stale_v, (old_ts, old_ts))
    os.utime(stale_r, (old_ts, old_ts))

    removed_sys = system_status_api.sweep_stale_staging_dirs(staging_root)
    assert removed_sys == 2
    assert not stale_v.exists()
    assert not stale_r.exists()
    assert fresh_v.exists()
    assert unrelated.exists()
    assert symlink_dir.is_symlink()
    assert system_status_api.sweep_stale_staging_dirs(tmp_path / "nonexistent") == 0
    monkeypatch.setenv("KB_BACKUP_DIR", str(backup_dir))
    assert system_status_api.sweep_stale_staging_dirs() == 0
    with patch.object(Path, "iterdir", side_effect=OSError("io")):
        assert system_status_api.sweep_stale_staging_dirs(staging_root) == 0
    orig_path_stat = Path.stat
    stat_calls = 0

    def _stat_err_on_mtime(self: Path, *, follow_symlinks: bool = True) -> os.stat_result:
        nonlocal stat_calls
        if self == fresh_v and follow_symlinks:
            stat_calls += 1
            if stat_calls >= 2:
                err_msg = "stat"
                raise OSError(err_msg)
        return orig_path_stat(self, follow_symlinks=follow_symlinks)

    with patch.object(Path, "stat", _stat_err_on_mtime):
        assert system_status_api.sweep_stale_staging_dirs(staging_root) == 0
    sym_staging_bk = tmp_path / "sym_staging_bk"
    sym_staging_bk.mkdir()
    (sym_staging_bk / ".staging").symlink_to(backup_dir)
    monkeypatch.setenv("KB_BACKUP_DIR", str(sym_staging_bk))
    assert system_status_api._resolve_staging_parent() == tmp_path  # noqa: SLF001

    # 4. entrypoint._stage_archive_for_postgres anchors on KB_DATA_DIR/backups and handles KeyError
    data_dir = tmp_path / "ep_data"
    (data_dir / "backups").mkdir(parents=True)
    monkeypatch.setenv("KB_DATA_DIR", str(data_dir))
    monkeypatch.delenv("KB_BACKUP_DIR", raising=False)
    src_arc = data_dir / "backups" / "src.kbbak"
    src_arc.write_bytes(b"ARCHIVE_BYTES")
    with patch("deploy.standalone.entrypoint.pwd.getpwnam", side_effect=KeyError("postgres")):
        staged_dir, staged_file = ep._stage_archive_for_postgres(src_arc)  # noqa: SLF001
    try:
        assert staged_dir.parent == data_dir / "backups"
        assert staged_dir.name.startswith("kb_pg_restore_")
        assert staged_file.read_bytes() == b"ARCHIVE_BYTES"
        assert stat.S_IMODE(staged_dir.stat().st_mode) == 0o700
        assert stat.S_IMODE(staged_file.stat().st_mode) == 0o600
    finally:
        staged_file.unlink(missing_ok=True)
        staged_dir.rmdir()

    # Auto-create backups subdir when KB_DATA_DIR is newly pointed, and fallback on OSError/symlink
    fresh_ep_data = tmp_path / "fresh_ep_data"
    monkeypatch.setenv("KB_DATA_DIR", str(fresh_ep_data))
    assert ep._resolve_pg_staging_dir() == fresh_ep_data / "backups"  # noqa: SLF001
    sym_ep_data = tmp_path / "sym_ep_data"
    sym_ep_data.mkdir()
    (sym_ep_data / "backups").symlink_to(backup_dir)
    monkeypatch.setenv("KB_DATA_DIR", str(sym_ep_data))
    assert ep._resolve_pg_staging_dir() == tmp_path  # noqa: SLF001
    with patch.object(Path, "mkdir", side_effect=OSError("ro")):
        monkeypatch.setenv("KB_DATA_DIR", str(tmp_path / "ro_ep_data"))
        assert ep._resolve_pg_staging_dir() == tmp_path  # noqa: SLF001
    monkeypatch.setenv("KB_DATA_DIR", str(data_dir))

    # 5. entrypoint.sweep_stale_staging_dirs sweeps stale pg/root/verify/restore staging dirs
    stale_pg = data_dir / "backups" / "kb_pg_restore_old"
    stale_root = data_dir / "backups" / "kb_restore_root_old"
    fresh_pg = data_dir / "backups" / "kb_pg_restore_fresh"
    sym_pg = data_dir / "backups" / "kb_pg_restore_sym"
    for d in (stale_pg, stale_root, fresh_pg):
        d.mkdir()
    sym_pg.symlink_to(fresh_pg)
    os.utime(stale_pg, (old_ts, old_ts))
    os.utime(stale_root, (old_ts, old_ts))
    removed_ep = ep.sweep_stale_staging_dirs(
        [data_dir / "backups", data_dir / "backups", tmp_path / "absent"]
    )
    assert removed_ep == 2
    assert not stale_pg.exists()
    assert not stale_root.exists()
    assert fresh_pg.exists()
    assert sym_pg.is_symlink()
    assert ep.sweep_stale_staging_dirs() >= 0
    with patch.object(Path, "iterdir", side_effect=OSError("io")):
        assert ep.sweep_stale_staging_dirs([data_dir / "backups"]) == 0


@pytest.mark.asyncio
async def test_cat2_backup_request_rejects_non_json_invalid_json_and_non_dict_with_422(
    db_session: AsyncSession,
    key_material: KeyMaterial,
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Category 2 (KAN-636-rc3 Finding 3): Non-JSON/malformed/non-dict payloads return 422."""
    monkeypatch.setenv("KB_BACKUP_DIR", str(tmp_path / "backups"))
    ws_id, server_admin_id, _, _ = await _setup_workspace_and_roles(db_session)
    factory = RLSSessionFactory(db_session.bind)  # type: ignore[arg-type]
    session_service = SessionService(key_material.session_hmac_key)
    app = _create_test_app(factory, key_material, session_service)
    app.add_middleware(JsonLimitsMiddleware)

    transport = httpx.ASGITransport(app=app)
    async with httpx.AsyncClient(transport=transport, base_url="http://test") as client:
        csrf = await _login(client, session_service, db_session, (server_admin_id, ws_id))

        for endpoint in (
            "/api/v1/admin/standalone/backup/verify",
            "/api/v1/admin/standalone/restore",
        ):
            # 1. Unsupported Content-Type -> 422 INVALID_CONTENT_TYPE
            for bad_ct in ("text/plain", "application/x-www-form-urlencoded"):
                r_ct = await client.post(
                    endpoint,
                    content=b"filename=test.kbbak",
                    headers={CSRF_HEADER_NAME: csrf, "Content-Type": bad_ct},
                )
                assert r_ct.status_code == 422
                assert r_ct.json()["code"] == "INVALID_CONTENT_TYPE"

            # Missing Content-Type -> 422 INVALID_CONTENT_TYPE
            r_no_ct = await client.post(
                endpoint,
                content=b"not-json-plain-text",
                headers={CSRF_HEADER_NAME: csrf},
            )
            assert r_no_ct.status_code == 422
            assert r_no_ct.json()["code"] == "INVALID_CONTENT_TYPE"

            # 2. Malformed JSON -> 422 INVALID_JSON
            r_bad_json = await client.post(
                endpoint,
                content=b"{broken-json",
                headers={CSRF_HEADER_NAME: csrf, "Content-Type": "application/json"},
            )
            assert r_bad_json.status_code == 422
            assert r_bad_json.json()["code"] == "INVALID_JSON"

            # 3. Non-dict JSON body (array, string, number) -> 422 VALIDATION_FAILED
            for non_dict_body in (b"[]", b'"just-a-string"', b"123"):
                r_non_dict = await client.post(
                    endpoint,
                    content=non_dict_body,
                    headers={CSRF_HEADER_NAME: csrf, "Content-Type": "application/json"},
                )
                assert r_non_dict.status_code == 422
                assert r_non_dict.json()["code"] == "VALIDATION_FAILED"

    # Also verify _parse_backup_request directly catches invalid JSON decode errors as 422
    mock_req = MagicMock()
    mock_req.headers = {"content-type": "application/json"}
    mock_req.json = AsyncMock(side_effect=json.JSONDecodeError("Expecting value", "{", 1))
    with (
        tempfile.NamedTemporaryFile() as tmp_f,
        pytest.raises(ProblemException) as exc_json,
    ):
        await system_status_api._parse_backup_request(  # noqa: SLF001
            mock_req, default_filename="b.kbbak", dest=tmp_f
        )
    assert exc_json.value.status == 422
    assert exc_json.value.code == "INVALID_JSON"
