# Copyright 2026 Kanban Platform Contributors
# Apache-2.0 License. See LICENSE for details.
"""Security, hermeticity, rate-limiting, lifespan, and API tests for /.env decoy (KAN-866)."""

from __future__ import annotations

import ast
import asyncio
import ipaddress
import logging
import re
import secrets
import threading
import time
import uuid
from datetime import UTC, datetime, timedelta
from pathlib import Path
from typing import TYPE_CHECKING
from urllib.parse import urlsplit

import httpx
import pytest
from sqlalchemy import text

from kanban.api.deps import PrincipalContext
from kanban.app import (
    _FakeEnvSlidingWindowLimiter,
    _start_fake_env_generator_thread,
    _warmup_origin_policy_cache,
    create_app,
)
from kanban.auth.origin_policy import (
    get_origin_policy_snapshot,
    load_origin_policy_snapshot,
    reset_origin_policy_cache,
)
from kanban.auth.sessions.csrf import CSRF_COOKIE_NAME, CSRF_HEADER_NAME, generate_csrf_token
from kanban.ops.fake_env_decoy import MAX_FAKE_ENV_BYTES, generate_fake_env_payload
from kanban.settings import Settings

if TYPE_CHECKING:
    from collections.abc import Awaitable, Callable, Iterator

    from kanban.tests.api.conftest import ApiEnv, SeededUser

# Split patterns so test assertions never self-trigger secret_scan_gate.py
_AWS_RE = re.compile("AK" + "IA[0-9A-Z]{16}")
_GH_RE = re.compile("gh" + "p_[A-Za-z0-9]{36}")
_STRIPE_RE = re.compile("sk_" + "live_[A-Za-z0-9]{24}")
_OAI_RE = re.compile("sk-" + "proj-[A-Za-z0-9]{32}")
_IPV4_RE = re.compile(r"\b(?:\d{1,3}\.){3}\d{1,3}\b")

_TESTNET_192 = ipaddress.ip_network("192.0.2.0/24")
_TESTNET_198 = ipaddress.ip_network("198.51.100.0/24")


@pytest.fixture(autouse=True)
def _reset_policy_cache() -> Iterator[None]:
    reset_origin_policy_cache()
    yield
    reset_origin_policy_cache()


def test_fake_env_decoy_module_is_hermetic() -> None:
    """Verify kanban.ops.fake_env_decoy has zero os, pathlib, open, settings, or key imports."""
    module_path = Path(__file__).resolve().parents[2] / "ops" / "fake_env_decoy.py"
    tree = ast.parse(module_path.read_text(encoding="utf-8"))

    imported_names: set[str] = set()
    called_names: set[str] = set()
    for node in ast.walk(tree):
        if isinstance(node, ast.Import):
            for alias in node.names:
                imported_names.add(alias.name)
        elif isinstance(node, ast.ImportFrom) and node.module:
            imported_names.add(node.module)
        elif isinstance(node, ast.Call):
            if isinstance(node.func, ast.Name):
                called_names.add(node.func.id)
            elif isinstance(node.func, ast.Attribute):
                called_names.add(node.func.attr)

    forbidden_modules = {"os", "pathlib", "kanban.settings", "kanban.security.keys"}
    assert imported_names.isdisjoint(forbidden_modules)
    assert "open" not in called_names
    assert "get_settings" not in called_names
    assert "load_key_material" not in called_names


def test_generate_fake_env_payload_invariants() -> None:
    """Verify payload size cap, determinism, decoy markers, RFC 5737 IPs, and .invalid domains."""
    payload_a = generate_fake_env_payload("0" * 64)
    payload_b = generate_fake_env_payload("0" * 64)
    payload_c = generate_fake_env_payload("1" * 64)
    payload_bytes = generate_fake_env_payload(b"0" * 64)
    payload_empty_bytes = generate_fake_env_payload(b"")
    payload_rand = generate_fake_env_payload("")

    assert payload_a == payload_b
    assert payload_a == payload_bytes
    assert payload_a != payload_c
    assert len(payload_empty_bytes) > 0
    assert len(payload_rand) > 0
    assert len(payload_a.encode("utf-8")) <= MAX_FAKE_ENV_BYTES
    assert "# SYNTHETIC DECOY .env" in payload_a
    assert "DECOY_HONEYPOT=true" in payload_a

    # Verify synthetic tokens are well-formed via split regexes (never print raw payload)
    assert _AWS_RE.search(payload_a) is not None
    assert _GH_RE.search(payload_a) is not None
    assert _STRIPE_RE.search(payload_a) is not None
    assert _OAI_RE.search(payload_a) is not None

    # Every IPv4 address must belong strictly to RFC 5737 192.0.2.0/24 or 198.51.100.0/24
    ips = _IPV4_RE.findall(payload_a)
    assert len(ips) >= 2
    for ip_str in ips:
        addr = ipaddress.ip_address(ip_str)
        assert addr in _TESTNET_192 or addr in _TESTNET_198

    # Every hostname must be an RFC 5737 IP or RFC 2606 .invalid domain
    for line in payload_a.splitlines():
        if "://" in line:
            rhs = line.split("=", 1)[1]
            host = urlsplit(rhs).hostname or ""
            is_testnet = False
            try:
                ip_obj = ipaddress.ip_address(host)
                is_testnet = ip_obj in _TESTNET_192 or ip_obj in _TESTNET_198
            except ValueError:
                is_testnet = False
            assert is_testnet or host.endswith(".invalid")
        elif line.startswith("SMTP_HOST="):
            assert line.split("=", 1)[1].endswith(".invalid")


@pytest.mark.asyncio
async def test_fake_env_endpoint_disabled_not_ready_enabled_head_and_rate_limit(
    tmp_path: Path,
    caplog: pytest.LogCaptureFixture,
) -> None:
    """Verify /.env defaults to 404, serves 200 when ready, logs scrubbed req_id, and throttles."""
    dist_dir = tmp_path / "dist"
    dist_dir.mkdir()
    (dist_dir / "index.html").write_text("<html><body>SPA</body></html>", encoding="utf-8")

    app = create_app(Settings(web_dist=dist_dir))
    assert app.state.fake_env_decoy_enabled is False
    assert app.state.fake_env_payload is None

    transport = httpx.ASGITransport(app=app)
    async with httpx.AsyncClient(transport=transport, base_url="http://localhost") as client:
        # 1. Default disabled -> 404 even if payload exists
        app.state.fake_env_payload = generate_fake_env_payload("a" * 64)
        res_disabled = await client.get("/.env")
        assert res_disabled.status_code == 404
        assert res_disabled.text == "Not Found"

        # 2. Enabled but payload None -> 404
        app.state.fake_env_decoy_enabled = True
        app.state.fake_env_payload = None
        res_not_ready = await client.get("/.env")
        assert res_not_ready.status_code == 404

        # 3. Enabled and payload ready -> 200 with strict hardening headers + scrubbed log
        synthetic = generate_fake_env_payload("b" * 64)
        app.state.fake_env_payload = synthetic
        caplog.clear()
        with caplog.at_level(logging.WARNING, logger="kanban.app"):
            res_get = await client.get(
                "/.env",
                headers={
                    "X-Request-ID": "req-decoy-probe-1234",
                    "User-Agent": "ScannerBot/1.0\x1b[31m",
                },
            )
        assert res_get.status_code == 200
        assert res_get.headers.get("content-type") == "text/plain; charset=utf-8"
        assert res_get.headers.get("content-length") == str(len(synthetic.encode("utf-8")))
        assert res_get.headers.get("cache-control") == "no-store"
        assert res_get.headers.get("x-robots-tag") == "noindex, nofollow"
        assert res_get.headers.get("x-content-type-options") == "nosniff"
        assert res_get.text == synthetic

        assert any(
            "[req=req-decoy-probe-1234]" in rec.getMessage() and "\x1b" not in rec.getMessage()
            for rec in caplog.records
        )

        # 4. HEAD returns 200 with matching Content-Length and empty body
        res_head = await client.head("/.env")
        assert res_head.status_code == 200
        assert res_head.headers.get("content-length") == str(len(synthetic.encode("utf-8")))
        assert res_head.content == b""

        # 5. POST does not fall through to SPA
        res_post = await client.post("/.env")
        assert res_post.status_code == 405

        # 6. Rate limiting runs FIRST (429 + Retry-After) even when disabled
        app.state.fake_env_decoy_enabled = False
        app.state.fake_env_rate_limiter = _FakeEnvSlidingWindowLimiter(limit=2, window_seconds=60.0)
        assert (await client.get("/.env")).status_code == 404
        assert (await client.get("/.env")).status_code == 404
        res_rl = await client.get("/.env")
        assert res_rl.status_code == 429
        assert int(res_rl.headers.get("retry-after", "0")) >= 1


@pytest.mark.asyncio
async def test_lifespan_spawns_nonblocking_fake_env_generator_thread(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Verify lifespan yields immediately without joining the fake-env-generator daemon thread."""
    dist_dir = tmp_path / "dist"
    dist_dir.mkdir()
    (dist_dir / "index.html").write_text("<html></html>", encoding="utf-8")

    started_evt = threading.Event()
    release_evt = threading.Event()

    def _slow_generator(salt: str | bytes | None = None) -> str:
        del salt
        started_evt.set()
        release_evt.wait(timeout=2.0)
        return "# SYNTHETIC DECOY .env\nDECOY_HONEYPOT=true\n"

    monkeypatch.setattr("kanban.app.generate_fake_env_payload", _slow_generator)

    app = create_app(Settings(web_dist=dist_dir))
    t0 = time.monotonic()
    async with app.router.lifespan_context(app):
        startup_elapsed = time.monotonic() - t0
        # Lifespan must not block waiting on release_evt
        assert startup_elapsed < 1.0
        assert started_evt.wait(timeout=1.0)
        # While generator is still blocked, payload remains None
        assert app.state.fake_env_payload is None
        release_evt.set()
        loaded_payload: str | None = None
        for _ in range(50):
            candidate = getattr(app.state, "fake_env_payload", None)
            if isinstance(candidate, str):
                loaded_payload = candidate
                break
            await asyncio.sleep(0.02)
        assert loaded_payload is not None
        assert "DECOY_HONEYPOT=true" in loaded_payload


async def _elevate_server_admin(api_env: ApiEnv, user: SeededUser) -> None:
    """Enroll TOTP, insert an AAL2 session for ``user``, and attach CSRF headers."""
    await api_env.seed.execute(
        text("SELECT kb_auth.totp_enroll(:p_id, :blob, :dek, 'test-kid-1')"),
        {
            "p_id": user.id,
            "blob": b"\x01" + b"\x00" * 28,
            "dek": b"\x01" + b"\x00" * 44,
        },
    )
    res = await api_env.seed.execute(
        text("SELECT id FROM kb_auth.totp_get_pending(:p_id)"),
        {"p_id": user.id},
    )
    pending_row = res.mappings().first()
    if pending_row:
        await api_env.seed.execute(
            text("SELECT kb_auth.totp_confirm(:p_fid, 100)"),
            {"p_fid": pending_row["id"]},
        )

    sess_id = uuid.uuid4()
    await api_env.seed.execute(
        text(
            "INSERT INTO sessions ("
            "  id, token_sha256, principal_id, workspace_id, aal_level, "
            "  aal2_verified_at, aal2_last_active_at, last_seen_at, "
            "  idle_expires_at, absolute_expires_at"
            ") VALUES ("
            "  :id, :tok, :p_id, :ws_id, 2, "
            "  :now, :now, :now, :idle_exp, :abs_exp"
            ") ON CONFLICT (id) DO NOTHING"
        ),
        {
            "id": sess_id,
            "tok": secrets.token_bytes(32),
            "p_id": user.id,
            "ws_id": user.workspace_id,
            "now": datetime.now(UTC),
            "idle_exp": datetime.now(UTC) + timedelta(hours=1),
            "abs_exp": datetime.now(UTC) + timedelta(days=1),
        },
    )
    await api_env.seed.commit()
    api_env.resolver.principal = PrincipalContext(
        principal_id=user.id,
        workspace_id=user.workspace_id,
        token_scopes=("session",),
        aal_level=2,
        session_id=sess_id,
        aal2_verified_at=datetime.now(UTC),
        is_server_admin=True,
    )
    csrf = generate_csrf_token(sess_id, b"\x00" * 32)
    api_env.client.cookies.delete(CSRF_COOKIE_NAME)
    api_env.client.cookies.set(CSRF_COOKIE_NAME, csrf)
    api_env.client.headers[CSRF_HEADER_NAME] = csrf


@pytest.mark.committed_db
@pytest.mark.asyncio
async def test_system_settings_fake_env_decoy_toggle_and_salt_secrecy(
    api_env: ApiEnv,
    make_user: Callable[..., Awaitable[SeededUser]],
    as_principal: Callable[..., httpx.AsyncClient],
) -> None:
    """Verify AAL2 Server Admin toggle persists salt privately and refreshes app.state."""
    server_admin = await make_user("decoy_srv_admin", workspace_role="SERVER_ADMIN")
    ws_admin = await make_user("decoy_ws_admin", workspace_role="WORKSPACE_ADMIN")

    try:
        # Non-server admin cannot toggle decoy
        ws_client = as_principal(ws_admin)
        assert (
            await ws_client.patch(
                "/api/v1/admin/system-settings",
                json={"fake_env_decoy_enabled": True},
            )
        ).status_code == 403

        await _elevate_server_admin(api_env, server_admin)

        # Default GET returns False and never exposes salt
        get_initial = await api_env.client.get("/api/v1/admin/system-settings")
        assert get_initial.status_code == 200
        initial_json = get_initial.json()
        assert initial_json["fake_env_decoy_enabled"] is False
        assert "fake_env_decoy_salt" not in initial_json

        # Toggle ON mints 64-hex salt in DB, refreshes app.state, and serves 200 on /.env
        patch_on = await api_env.client.patch(
            "/api/v1/admin/system-settings",
            json={"fake_env_decoy_enabled": True},
        )
        assert patch_on.status_code == 200
        on_json = patch_on.json()
        assert on_json["fake_env_decoy_enabled"] is True
        assert "fake_env_decoy_salt" not in on_json

        db_row = (
            (await api_env.seed.execute(text("SELECT * FROM kb_auth.system_settings_get()")))
            .mappings()
            .first()
        )
        assert db_row is not None
        assert db_row["fake_env_decoy_enabled"] is True
        minted_salt = str(db_row["fake_env_decoy_salt"])
        assert len(minted_salt) == 64
        int(minted_salt, 16)

        # Diagnostics never leaks salt
        diag_res = await api_env.client.get("/api/v1/admin/diagnostics")
        assert diag_res.status_code == 200
        assert minted_salt not in diag_res.text
        assert diag_res.json()["origin_policy"]["fake_env_decoy_enabled"] is True

        # Audit payload never leaks salt
        audit_row = (
            (
                await api_env.seed.execute(
                    text(
                        "SELECT payload::text AS payload_text FROM activity_records "
                        "WHERE workspace_id = :ws_id AND event_type = 'SYSTEM_SETTINGS_UPDATED' "
                        "ORDER BY recorded_at DESC LIMIT 1"
                    ),
                    {"ws_id": server_admin.workspace_id},
                )
            )
            .mappings()
            .first()
        )
        assert audit_row is not None
        assert "fake_env_decoy_enabled" in audit_row["payload_text"]
        assert "fake_env_decoy_salt" not in audit_row["payload_text"]
        assert minted_salt not in audit_row["payload_text"]

        # /.env serves 200 now
        decoy_resp = await api_env.client.get("/.env")
        assert decoy_resp.status_code == 200
        assert "DECOY_HONEYPOT=true" in decoy_resp.text

        # Toggle OFF clears app.state and returns /.env to 404
        patch_off = await api_env.client.patch(
            "/api/v1/admin/system-settings",
            json={"fake_env_decoy_enabled": False},
        )
        assert patch_off.status_code == 200
        assert patch_off.json()["fake_env_decoy_enabled"] is False
        assert (await api_env.client.get("/.env")).status_code == 404
    finally:
        await api_env.seed.rollback()


async def _wait_for_fake_env_payload(app: object) -> str | None:
    app_state = getattr(app, "state", None)
    for _ in range(50):
        candidate = getattr(app_state, "fake_env_payload", None)
        if isinstance(candidate, str):
            return candidate
        await asyncio.sleep(0.02)
    return None


@pytest.mark.committed_db
@pytest.mark.asyncio
async def test_fake_env_decoy_salt_persists_across_warmup_and_aal1_ttl_refresh(
    api_env: ApiEnv,
    make_user: Callable[..., Awaitable[SeededUser]],
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Verify cold-boot warmup & kanban_app AAL1 5s TTL refresh preserve persisted decoy salt."""
    from fastapi import FastAPI  # noqa: PLC0415

    from database.session import RLSContext  # noqa: PLC0415

    transport = api_env.client._transport  # noqa: SLF001
    assert isinstance(transport, httpx.ASGITransport)
    app = transport.app
    assert isinstance(app, FastAPI)

    server_admin = await make_user("decoy_ttl_sa", workspace_role="SERVER_ADMIN")
    member = await make_user("decoy_ttl_member", workspace_role="WORKSPACE_MEMBER")

    try:
        await _elevate_server_admin(api_env, server_admin)
        patch_on = await api_env.client.patch(
            "/api/v1/admin/system-settings",
            json={"fake_env_decoy_enabled": True},
        )
        assert patch_on.status_code == 200

        db_row = (
            (await api_env.seed.execute(text("SELECT * FROM kb_auth.system_settings_get()")))
            .mappings()
            .first()
        )
        assert db_row is not None
        persisted_salt = str(db_row["fake_env_decoy_salt"])
        assert len(persisted_salt) == 64

        # 1. Simulate cold process restart with privileged bootstrap DSN -> hydrates persisted salt
        reset_origin_policy_cache()
        app.state.fake_env_payload = None
        app.state.fake_env_decoy_enabled = False
        migrator_dsn = api_env.seed.bind.url.render_as_string(hide_password=False)  # type: ignore[union-attr]
        monkeypatch.setenv("KANBAN_MIGRATOR_DATABASE_URL", migrator_dsn)
        await _warmup_origin_policy_cache(app)
        snap_after_boot = get_origin_policy_snapshot(app.state.settings)
        assert snap_after_boot.persisted is True
        assert snap_after_boot.fake_env_decoy_enabled is True
        assert snap_after_boot.fake_env_decoy_salt == persisted_salt

        _start_fake_env_generator_thread(app)
        assert await _wait_for_fake_env_payload(app) == generate_fake_env_payload(persisted_salt)
        assert app.state.fake_env_decoy_enabled is True

        # 2. Drop migrator DSN and force 5s TTL refresh + warmup under kanban_app (AAL1, non-admin):
        #    SQL redacts fake_env_decoy_salt to '', yet in-memory cache MUST preserve persisted_salt
        monkeypatch.delenv("KANBAN_MIGRATOR_DATABASE_URL", raising=False)
        session_factory = app.state.session_factory
        assert session_factory is not None
        async with session_factory.session(
            RLSContext(
                principal_id=member.id,
                workspace_id=member.workspace_id,
                token_scopes=("session",),
                aal_level=1,
            )
        ) as aal1_session:
            direct_row = (
                (await aal1_session.execute(text("SELECT * FROM kb_auth.system_settings_get()")))
                .mappings()
                .first()
            )
            assert direct_row is not None
            assert direct_row["fake_env_decoy_salt"] == ""

            refreshed = await load_origin_policy_snapshot(
                aal1_session,
                app.state.settings,
                force_refresh=True,
            )
            assert refreshed.fake_env_decoy_enabled is True
            assert refreshed.fake_env_decoy_salt == persisted_salt

        # 3. Re-running _warmup_origin_policy_cache under kanban_app (nil UUID, AAL1) preserves salt
        await _warmup_origin_policy_cache(app)
        snap_after_app_warmup = get_origin_policy_snapshot(app.state.settings)
        assert snap_after_app_warmup.fake_env_decoy_salt == persisted_salt
    finally:
        await api_env.seed.rollback()
