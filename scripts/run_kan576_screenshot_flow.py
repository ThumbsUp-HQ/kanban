# Copyright 2026 Kanban Platform Contributors
# Apache-2.0 License. See LICENSE for details.
"""Zero-Mock Screenshot Orchestrator for KAN-576.

Runs a real uvicorn ASGI server on 127.0.0.1:18576 against real Postgres with the built
frontend and captures the Workspace Switcher for a WORKSPACE_ADMIN (multi-binding, no
``workspace:create``) and a SERVER_ADMIN.
"""

from __future__ import annotations

import asyncio
import base64
import os
import subprocess
import sys
import time
import uuid
from typing import Any

import asyncpg
import httpx
from sqlalchemy import text
from sqlalchemy.ext.asyncio import AsyncSession, create_async_engine
from sqlalchemy.orm import sessionmaker

from kanban.auth.sessions.service import SessionService

SOCKET_DIR = os.environ.get("KB_TEST_PGHOST", "/tmp/kb-pgsock")
PORT = 18576
DB_NAME = "kanban_live576"
MIGRATOR_URL = f"postgresql+asyncpg://kanban_migrator@/{DB_NAME}?host={SOCKET_DIR}"
APP_URL = f"postgresql+asyncpg://kanban_app@/{DB_NAME}?host={SOCKET_DIR}"
SESSION_HMAC_KEY = b"s" * 32
MASTER_KEK = b"k" * 32
AUTH_PEPPER = b"p" * 32


def _b64(b: bytes) -> str:
    return base64.urlsafe_b64encode(b).decode("ascii").rstrip("=")


async def _add_user(s: AsyncSession, ws_id: uuid.UUID, key: str, name: str, email: str) -> uuid.UUID:
    p_id = uuid.uuid4()
    await s.execute(
        text(
            "INSERT INTO principals (id, workspace_id, principal_type, status, display_name) "
            "VALUES (:id, :ws, 'USER', 'ACTIVE', :n)"
        ),
        {"id": p_id, "ws": ws_id, "n": name},
    )
    await s.execute(
        text("SELECT register_object('user'::object_kind, :ws, NULL, :k, :n, :p, :p)"),
        {"ws": ws_id, "k": key, "n": name, "p": p_id},
    )
    await s.execute(
        text(
            "INSERT INTO users (id, object_type, principal_type, workspace_id, email) "
            "VALUES (:id, 'user', 'USER', :ws, :e)"
        ),
        {"id": p_id, "ws": ws_id, "e": email},
    )
    return p_id


async def prepare_database() -> dict[str, Any]:
    """Create hermetic DB and seed one workspace admin and one server admin."""
    conn = await asyncpg.connect(user="kanban_test", database="postgres", host=SOCKET_DIR)
    try:
        await conn.execute(f'DROP DATABASE IF EXISTS "{DB_NAME}" WITH (FORCE)')
        await conn.execute(f'CREATE DATABASE "{DB_NAME}" TEMPLATE kanban_template')
    finally:
        await conn.close()

    subprocess.run(  # noqa: S603
        [sys.executable, "-m", "alembic", "-c", "database/alembic.ini", "upgrade", "head"],
        env={**os.environ, "KANBAN_MIGRATOR_DATABASE_URL": MIGRATOR_URL},
        check=True,
    )

    engine = create_async_engine(MIGRATOR_URL)
    maker = sessionmaker(engine, expire_on_commit=False, class_=AsyncSession)
    async with maker() as s:
        ws_id = uuid.uuid4()
        await s.execute(
            text("INSERT INTO workspaces (id, slug, name) VALUES (:id, 'engineering', 'Engineering')"),
            {"id": ws_id},
        )
        ws2 = uuid.uuid4()
        await s.execute(
            text("INSERT INTO workspaces (id, slug, name) VALUES (:id, 'design', 'Design')"),
            {"id": ws2},
        )
        for w, n in ((ws_id, "Engineering"), (ws2, "Design")):
            await s.execute(
                text(
                    "INSERT INTO workspace_settings (workspace_id, display_name, air_gap_mode) "
                    "VALUES (:w, :n, false) ON CONFLICT (workspace_id) DO NOTHING"
                ),
                {"w": w, "n": n},
            )
        sa = await _add_user(s, ws_id, "server_admin", "Server Admin", "sa@kanban.local")
        wa = await _add_user(s, ws_id, "ws_admin", "Workspace Admin", "wa@kanban.local")
        await s.execute(
            text(
                "INSERT INTO role_bindings (workspace_id, principal_id, role, scope_type) VALUES "
                "(:w, :sa, 'SERVER_ADMIN', 'server'), (:w, :sa, 'WORKSPACE_ADMIN', 'workspace'), "
                "(:w, :wa, 'WORKSPACE_ADMIN', 'workspace'), "
                "(:w, :wa, 'WORKSPACE_MEMBER', 'workspace'), "
                "(:w, :wa, 'WORKSPACE_GUEST', 'workspace')"
            ),
            {"w": ws_id, "sa": sa, "wa": wa},
        )
        svc = SessionService(session_hmac_key=SESSION_HMAC_KEY)
        out: dict[str, Any] = {}
        for label, pid in (("wa", wa), ("sa", sa)):
            issued = await svc.create_after_login(
                s, principal_id=pid, workspace_id=ws_id, aal_level=2, remember_me=True
            )
            out[f"{label}_cookie"] = issued.cookie_val
            out[f"{label}_csrf"] = issued.csrf_token
        await s.commit()
    await engine.dispose()
    return out


def main() -> None:
    """Start uvicorn, run Playwright capture, clean up."""
    seed = asyncio.run(prepare_database())
    env = os.environ.copy()
    env.update(
        {
            "KANBAN_DEPLOYMENT_MODE": "standalone",
            "KB_BIND_HOST": "127.0.0.1",
            "KB_BIND_PORT": str(PORT),
            "KB_PUBLIC_ORIGIN": f"http://127.0.0.1:{PORT}",
            "KANBAN_DATABASE_URL": APP_URL,
            "KANBAN_MASTER_KEK": _b64(MASTER_KEK),
            "KANBAN_AUTH_PEPPER": _b64(AUTH_PEPPER),
            "KANBAN_SESSION_HMAC_KEY": _b64(SESSION_HMAC_KEY),
            "KANBAN_MASTER_KEK_KID": "test-kid-1",
            "KAN576_PORT": str(PORT),
            "KAN576_WA_COOKIE": seed["wa_cookie"],
            "KAN576_WA_CSRF": seed["wa_csrf"],
            "KAN576_SA_COOKIE": seed["sa_cookie"],
            "KAN576_SA_CSRF": seed["sa_csrf"],
        }
    )
    with open("/tmp/uvicorn_kan576.log", "w", encoding="utf-8") as uv_log:
        proc = subprocess.Popen(  # noqa: S603
            [sys.executable, "-m", "uvicorn", "kanban.app:create_app", "--factory",
             "--host", "127.0.0.1", "--port", str(PORT)],
            env=env,
            stdout=uv_log,
            stderr=uv_log,
        )
        try:
            for _ in range(60):
                try:
                    if httpx.get(f"http://127.0.0.1:{PORT}/api/v1/health", timeout=1.0).status_code == 200:
                        break
                except Exception:  # noqa: BLE001
                    time.sleep(0.5)
            else:
                raise RuntimeError("Kanban server failed to become healthy")
            subprocess.run(["node", "scripts/capture_kan576_screenshots.mjs"], env=env, check=True)  # noqa: S603, S607
        finally:
            proc.terminate()
            try:
                proc.wait(timeout=5)
            except subprocess.TimeoutExpired:
                proc.kill()


if __name__ == "__main__":
    main()
