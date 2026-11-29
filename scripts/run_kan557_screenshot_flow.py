# Copyright 2026 Kanban Platform Contributors
# Apache-2.0 License. See LICENSE for details.
"""Zero-Mock Screenshot Orchestrator for KAN-557.

Binds temporary Kanban ASGI server strictly to 127.0.0.1:18557 and a local loopback
Ollama-compatible NDJSON streaming server on 127.0.0.1:18558 so AgentValidationService
runs end-to-end against real Postgres, real SSRF pinning, real HTTP streaming, and
real built frontend assets.
"""

from __future__ import annotations

import asyncio
import base64
import contextlib
import http.server
import json
import os
import re
import subprocess
import sys
import threading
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
PORT = 18557
OLLAMA_PORT = 18558
DB_NAME = "kanban_live557"
MIGRATOR_URL = f"postgresql+asyncpg://kanban_migrator@/{DB_NAME}?host={SOCKET_DIR}"
APP_URL = f"postgresql+asyncpg://kanban_app@/{DB_NAME}?host={SOCKET_DIR}"

SESSION_HMAC_KEY = b"s" * 32
MASTER_KEK = b"k" * 32
AUTH_PEPPER = b"p" * 32


def _b64(b: bytes) -> str:
    return base64.urlsafe_b64encode(b).decode("ascii").rstrip("=")


class _LoopbackOllamaHandler(http.server.BaseHTTPRequestHandler):
    """Minimal loopback Ollama /api/chat server for deterministic pass/fail canary screenshots."""

    def log_message(self, format: str, *args: object) -> None:  # noqa: A002
        del format, args

    def do_POST(self) -> None:  # noqa: N802
        length = int(self.headers.get("Content-Length", "0"))
        body = self.rfile.read(length).decode("utf-8", errors="replace")
        payload = json.loads(body) if body else {}
        model = str(payload.get("model", ""))
        messages = payload.get("messages", [])
        prompt_text = "\n".join(str(m.get("content", "")) for m in messages if isinstance(m, dict))
        nonce_match = re.search(r"echo_nonce=([A-Za-z0-9_-]+)", prompt_text)
        nonce = nonce_match.group(1) if nonce_match else "fallback-nonce-123456"

        if "fail" in model:
            chunk = {
                "model": model,
                "message": {
                    "role": "assistant",
                    "content": "I am unable to invoke structured tools in this response.",
                },
                "done": True,
                "done_reason": "stop",
                "prompt_eval_count": 42,
                "eval_count": 14,
            }
        else:
            chunk = {
                "model": model,
                "message": {
                    "role": "assistant",
                    "content": "",
                    "tool_calls": [
                        {
                            "function": {
                                "name": "kanban_validation_ping",
                                "arguments": {
                                    "echo_nonce": nonce,
                                    "probe_status": "ready",
                                },
                            }
                        }
                    ],
                },
                "done": False,
                "prompt_eval_count": 56,
                "eval_count": 21,
            }

        line = (json.dumps(chunk) + "\n").encode("utf-8")
        self.send_response(200)
        self.send_header("Content-Type", "application/x-ndjson")
        self.send_header("Content-Length", str(len(line)))
        self.end_headers()
        self.wfile.write(line)


async def prepare_database() -> dict[str, Any]:
    """Create hermetic test database and seed workspace, AAL2 admin, Ollama config, and agents."""
    print("[KAN-557 Prep] Creating database from kanban_template...")
    conn = await asyncpg.connect(user="kanban_test", database="postgres", host=SOCKET_DIR)
    try:
        await conn.execute(f'DROP DATABASE IF EXISTS "{DB_NAME}" WITH (FORCE)')
        await conn.execute(f'CREATE DATABASE "{DB_NAME}" TEMPLATE kanban_template')
    finally:
        await conn.close()

    engine = create_async_engine(MIGRATOR_URL)
    async_session = sessionmaker(engine, expire_on_commit=False, class_=AsyncSession)

    async with async_session() as s:
        ws_id = uuid.uuid4()
        await s.execute(
            text(
                "INSERT INTO workspaces (id, slug, name) VALUES (:id, 'engineering', 'Engineering')"
            ),
            {"id": ws_id},
        )
        await s.execute(
            text(
                "INSERT INTO workspace_settings (workspace_id, display_name, air_gap_mode) "
                "VALUES (:ws_id, 'Engineering', false) "
                "ON CONFLICT (workspace_id) DO NOTHING"
            ),
            {"ws_id": ws_id},
        )

        p_id = uuid.uuid4()
        await s.execute(
            text(
                "INSERT INTO principals (id, workspace_id, principal_type, status, display_name) "
                "VALUES (:id, :ws_id, 'USER', 'ACTIVE', 'Admin User')"
            ),
            {"id": p_id, "ws_id": ws_id},
        )
        await s.execute(
            text(
                "SELECT register_object('user'::object_kind, :ws_id, NULL, "
                "'server_admin', 'Admin User', :p_id, :p_id)"
            ),
            {"ws_id": ws_id, "p_id": p_id},
        )
        await s.execute(
            text(
                "INSERT INTO users (id, object_type, principal_type, workspace_id, email) "
                "VALUES (:id, 'user', 'USER', :ws_id, 'admin@kanban.local')"
            ),
            {"id": p_id, "ws_id": ws_id},
        )
        await s.execute(
            text(
                "INSERT INTO role_bindings (workspace_id, principal_id, role, scope_type) "
                "VALUES (:ws_id, :p_id, 'SERVER_ADMIN', 'server'), "
                "(:ws_id, :p_id, 'WORKSPACE_ADMIN', 'workspace')"
            ),
            {"ws_id": ws_id, "p_id": p_id},
        )

        with contextlib.suppress(Exception):
            await s.execute(
                text("SELECT kb_auth.totp_enroll(:p_id, :blob, :dek, 'test-kid-1')"),
                {"p_id": p_id, "blob": b"\x01" + b"\x00" * 28, "dek": b"\x01" + b"\x00" * 44},
            )
            res_totp = await s.execute(
                text("SELECT id FROM kb_auth.totp_get_pending(:p_id)"),
                {"p_id": p_id},
            )
            totp_row = res_totp.first()
            if totp_row:
                await s.execute(
                    text("SELECT kb_auth.totp_confirm(:p_fid, 100)"),
                    {"p_fid": totp_row[0]},
                )

        # Seed local Ollama AIProviderConfig
        prov_id = uuid.uuid4()
        await s.execute(
            text(
                "INSERT INTO ai_provider_configs "
                "(id, workspace_id, project_id, provider_kind, display_name, base_url, "
                "model_allowlist, residency_tier, priority, settings_json, is_enabled) "
                "VALUES (:id, :ws_id, NULL, 'ollama', 'Local Ollama Canary', :base_url, "
                "ARRAY['canary-pass-model', 'canary-fail-model']::text[], 'local', 10, "
                "'{}'::jsonb, true)"
            ),
            {
                "id": prov_id,
                "ws_id": ws_id,
                "base_url": f"http://127.0.0.1:{OLLAMA_PORT}",
            },
        )

        # Seed PASS and FAIL agent definitions
        pass_agent_id = uuid.uuid4()
        pass_prin_id = uuid.uuid4()
        fail_agent_id = uuid.uuid4()
        fail_prin_id = uuid.uuid4()
        for pid, name in (
            (pass_prin_id, "Canary Verified Reviewer"),
            (fail_prin_id, "Broken No-Tool Agent"),
        ):
            await s.execute(
                text(
                    "INSERT INTO principals (id, workspace_id, principal_type, status, display_name) "
                    "VALUES (:id, :ws_id, 'AGENT', 'ACTIVE', :name)"
                ),
                {"id": pid, "ws_id": ws_id, "name": name},
            )

        await s.execute(
            text(
                "INSERT INTO agent_definitions "
                "(id, workspace_id, project_id, principal_id, slug, display_name, harness_kind, "
                "provider_kind, model_id, cli_args_json, repo_access_mode, mcp_allowed_tools, "
                "system_instructions_md, timeout_ms) "
                "VALUES (:id, :ws_id, NULL, :prin_id, :slug, :name, 'in_app_sdk', "
                "'ollama', :model, '[]'::jsonb, 'none', ARRAY['search_tickets','read_ticket']::text[], "
                "'Verify tool calling.', 15000)"
            ),
            {
                "id": pass_agent_id,
                "ws_id": ws_id,
                "prin_id": pass_prin_id,
                "slug": "canary-pass-agent",
                "name": "Canary Verified Reviewer",
                "model": "canary-pass-model",
            },
        )
        await s.execute(
            text(
                "INSERT INTO agent_definitions "
                "(id, workspace_id, project_id, principal_id, slug, display_name, harness_kind, "
                "provider_kind, model_id, cli_args_json, repo_access_mode, mcp_allowed_tools, "
                "system_instructions_md, timeout_ms) "
                "VALUES (:id, :ws_id, NULL, :prin_id, :slug, :name, 'in_app_sdk', "
                "'ollama', :model, '[]'::jsonb, 'none', ARRAY['search_tickets','read_ticket']::text[], "
                "'Verify tool calling.', 15000)"
            ),
            {
                "id": fail_agent_id,
                "ws_id": ws_id,
                "prin_id": fail_prin_id,
                "slug": "canary-fail-agent",
                "name": "Broken No-Tool Agent",
                "model": "canary-fail-model",
            },
        )

        svc = SessionService(session_hmac_key=SESSION_HMAC_KEY)
        issued = await svc.create_after_login(
            s,
            principal_id=p_id,
            workspace_id=ws_id,
            aal_level=2,
            remember_me=True,
        )
        await s.commit()

    await engine.dispose()
    return {
        "cookie_val": issued.cookie_val,
        "csrf_token": issued.csrf_token,
        "pass_agent_id": str(pass_agent_id),
        "fail_agent_id": str(fail_agent_id),
    }


def main() -> None:
    """Start loopback Ollama + Kanban uvicorn servers, run Playwright capture, and clean up."""
    ollama_server = http.server.ThreadingHTTPServer(
        ("127.0.0.1", OLLAMA_PORT), _LoopbackOllamaHandler
    )
    ollama_thread = threading.Thread(target=ollama_server.serve_forever, daemon=True)
    ollama_thread.start()

    try:
        seed_info = asyncio.run(prepare_database())
        env = os.environ.copy()
        env["KANBAN_DEPLOYMENT_MODE"] = "standalone"
        env["KB_BIND_HOST"] = "127.0.0.1"
        env["KB_BIND_PORT"] = str(PORT)
        env["KB_PUBLIC_ORIGIN"] = f"http://127.0.0.1:{PORT}"
        env["KANBAN_DATABASE_URL"] = APP_URL
        env["KANBAN_MASTER_KEK"] = _b64(MASTER_KEK)
        env["KANBAN_AUTH_PEPPER"] = _b64(AUTH_PEPPER)
        env["KANBAN_SESSION_HMAC_KEY"] = _b64(SESSION_HMAC_KEY)
        env["KANBAN_MASTER_KEK_KID"] = "test-kid-1"
        env["KAN557_PORT"] = str(PORT)
        env["KAN557_COOKIE"] = seed_info["cookie_val"]
        env["KAN557_CSRF"] = seed_info["csrf_token"]
        env["KAN557_PASS_AGENT_ID"] = seed_info["pass_agent_id"]
        env["KAN557_FAIL_AGENT_ID"] = seed_info["fail_agent_id"]

        with open("/tmp/uvicorn_kan557.log", "w", encoding="utf-8") as uv_log:
            print(f"[KAN-557] Spawning temporary Kanban server on 127.0.0.1:{PORT}...")
            proc = subprocess.Popen(
                [
                    sys.executable,
                    "-m",
                    "uvicorn",
                    "kanban.app:create_app",
                    "--factory",
                    "--host",
                    "127.0.0.1",
                    "--port",
                    str(PORT),
                    "--log-level",
                    "info",
                ],
                env=env,
                stdout=uv_log,
                stderr=uv_log,
            )

            try:
                healthy = False
                for _ in range(60):
                    try:
                        resp = httpx.get(f"http://127.0.0.1:{PORT}/api/v1/health", timeout=1.0)
                        if resp.status_code == 200:
                            healthy = True
                            break
                    except Exception:
                        time.sleep(0.5)

                if not healthy:
                    with open("/tmp/uvicorn_kan557.log", encoding="utf-8") as f:
                        print(f.read())
                    raise RuntimeError("Kanban server failed to become healthy")

                print("[KAN-557] Server is healthy! Executing Playwright capture...")
                subprocess.run(
                    ["node", "scripts/capture_kan557_screenshots.mjs"],
                    env=env,
                    check=True,
                )
                print("[KAN-557] Screenshots captured successfully!")
            finally:
                proc.terminate()
                try:
                    proc.wait(timeout=5)
                except subprocess.TimeoutExpired:
                    proc.kill()
    finally:
        ollama_server.shutdown()
        ollama_server.server_close()


if __name__ == "__main__":
    main()
