"""Unit tests for the canonical Kanban ASGI application factory."""

import inspect
from pathlib import Path
from typing import TYPE_CHECKING
from unittest.mock import AsyncMock, MagicMock, patch

import httpx
import pytest
from starlette.requests import Request
from starlette.routing import Mount
from starlette.testclient import TestClient
from starlette.websockets import WebSocketDisconnect

from database.dsn import SecretFileError
from database.session import RLSRoleViolationError, RLSSessionFactory
from kanban.api.v1.oauth import OAuth2Error
from kanban.app import (
    _bootstrap_agent_runtime_state,
    _bootstrap_runtime_state,
    _mount_mcp_surfaces,
    _run_startup_checks,
    create_app,
    lifespan,
)
from kanban.security.keys import KeyMaterialError
from kanban.settings import Settings

if TYPE_CHECKING:
    from starlette.types import Receive, Scope, Send


@pytest.fixture
def test_settings(tmp_path: Path) -> Settings:
    """Fixture providing isolated settings with dummy web_dist directory."""
    dist_dir = tmp_path / "web_dist"
    dist_dir.mkdir()
    index_file = dist_dir / "index.html"
    index_file.write_text("<!doctype html><html><body>Test</body></html>", encoding="utf-8")
    return Settings(
        web_dist=dist_dir,
        deployment_mode="production",
    )


@pytest.mark.asyncio
async def test_health_check_endpoint(test_settings: Settings) -> None:
    """Test GET /api/v1/health returns 200 with status ok."""
    app = create_app(test_settings)
    transport = httpx.ASGITransport(app=app)
    async with httpx.AsyncClient(transport=transport, base_url="http://localhost") as client:
        response = await client.get("/api/v1/health")
        assert response.status_code == 200
        assert response.json() == {"status": "ok"}


@pytest.mark.asyncio
async def test_api_not_found_problem_json(test_settings: Settings) -> None:
    """Test unknown /api/* endpoints return RFC 9457 Problem Details 404."""
    app = create_app(test_settings)
    transport = httpx.ASGITransport(app=app)
    async with httpx.AsyncClient(transport=transport, base_url="http://localhost") as client:
        # Subpath
        response = await client.get("/api/nope")
        assert response.status_code == 404
        assert response.headers.get("content-type") == "application/problem+json"
        data = response.json()
        assert data["type"] == "about:blank"
        assert data["title"] == "Not Found"
        assert data["status"] == 404

        # Non-GET method on unknown API path with valid CSRF tokens
        sess_resp = await client.get("/api/v1/auth/session")
        csrf_token = sess_resp.json()["csrf_token"]
        client.cookies.set("__Host-kb_csrf", csrf_token)
        post_resp = await client.post(
            "/api/v2/nonexistent",
            headers={"X-CSRF-Token": csrf_token},
        )
        assert post_resp.status_code == 404
        assert post_resp.headers.get("content-type") == "application/problem+json"


@pytest.mark.asyncio
async def test_sse_unauthenticated_401(test_settings: Settings) -> None:
    """Test GET /sse returns 401 Unauthorized problem JSON when unauthenticated."""
    app = create_app(test_settings)
    transport = httpx.ASGITransport(app=app)
    async with httpx.AsyncClient(transport=transport, base_url="http://localhost") as client:
        response = await client.get("/sse")
        assert response.status_code == 401
        assert response.headers.get("content-type") == "application/problem+json"
        data = response.json()
        assert data["title"] == "Unauthorized"
        assert data["status"] == 401


@pytest.mark.asyncio
async def test_mcp_surfaces_live_auth_challenge(test_settings: Settings) -> None:
    """Test /mcp/* routes are live and return 401 challenge with WWW-Authenticate metadata."""
    app = create_app(test_settings)
    transport = httpx.ASGITransport(app=app)
    async with httpx.AsyncClient(transport=transport, base_url="http://localhost") as client:
        for path in ("/mcp/agent", "/mcp/docs", "/mcp/admin"):
            response = await client.get(path)
            assert response.status_code == 401
            assert "www-authenticate" in response.headers
            assert "resource_metadata=" in response.headers["www-authenticate"]


def test_websocket_close_4401(test_settings: Settings) -> None:
    """Test unauthenticated WebSocket connection to /ws is closed with 4401."""
    app = create_app(test_settings)
    client = TestClient(app)
    origin = test_settings.public_origin or test_settings.public_base_url
    with (
        pytest.raises(WebSocketDisconnect) as exc_info,
        client.websocket_connect("/ws", headers={"Origin": origin}),
    ):
        pass
    assert exc_info.value.code == 4401


@pytest.mark.asyncio
async def test_openapi_and_docs_routing(test_settings: Settings) -> None:
    """Test OpenAPI schema (gated in production, 200 when enabled), docs, and SPA at /docs."""
    default_prod_app = create_app(test_settings)
    async with httpx.AsyncClient(
        transport=httpx.ASGITransport(app=default_prod_app), base_url="http://localhost"
    ) as prod_client:
        assert (await prod_client.get("/api/openapi.json")).status_code == 404
        assert (await prod_client.get("/api/docs")).status_code == 404
        assert (await prod_client.get("/api/redoc")).status_code == 404

    docs_enabled_settings = Settings(
        web_dist=test_settings.web_dist,
        deployment_mode="production",
        expose_openapi_docs=True,
    )
    app = create_app(docs_enabled_settings)
    transport = httpx.ASGITransport(app=app)
    async with httpx.AsyncClient(transport=transport, base_url="http://localhost") as client:
        openapi_resp = await client.get("/api/openapi.json")
        assert openapi_resp.status_code == 200
        assert "openapi" in openapi_resp.json()

        # Workspace /docs falls back to SPA index.html (200) rather than Swagger UI
        docs_resp = await client.get("/docs")
        assert "Swagger UI" not in docs_resp.text

        # Interactive API documentation served at /api/docs and /api/redoc
        api_docs_resp = await client.get("/api/docs")
        assert api_docs_resp.status_code == 200
        assert "Swagger UI" in api_docs_resp.text

        redoc_resp = await client.get("/api/redoc")
        assert redoc_resp.status_code == 200
        assert "ReDoc" in redoc_resp.text


def _make_mock_session_factory() -> MagicMock:
    """Create a MagicMock session factory whose async sessions return sync mock results."""
    mock_result = MagicMock()
    mock_result.scalar.return_value = None
    mock_result.first.return_value = None
    mock_result.fetchall.return_value = []
    mock_result.scalars.return_value.all.return_value = []
    mock_db_session = MagicMock()
    mock_db_session.execute = AsyncMock(return_value=mock_result)
    mock_db_cm = MagicMock()
    mock_db_cm.__aenter__ = AsyncMock(return_value=mock_db_session)
    mock_db_cm.__aexit__ = AsyncMock(return_value=False)
    mock_session_target = MagicMock()
    mock_session_target.engine = None
    mock_session_target._engine = None  # noqa: SLF001
    mock_session_target.admin_session.return_value = mock_db_cm
    mock_session_target.system_session.return_value = mock_db_cm
    mock_session_target.session.return_value = mock_db_cm
    return mock_session_target


@pytest.mark.asyncio
async def test_app_lifespan_and_bootstrap_coverage(
    test_settings: Settings, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Test application lifespan context and bootstrap state coverage."""
    monkeypatch.setattr(
        "kanban.app.load_key_material",
        lambda _s: MagicMock(
            master_kek_kid="kid1", master_kek=b"0" * 32, session_hmac_key=b"1" * 32
        ),
    )
    app = create_app(test_settings)

    # Lifespan startup with realtime hub, owned engine, and background jobs enabled
    mock_hub = AsyncMock()
    mock_session_target = _make_mock_session_factory()
    mock_owned_engine = AsyncMock()
    app.state.realtime_hub = mock_hub
    app.state.enable_background_jobs = True
    app.state.session_factory = mock_session_target
    app.state.key_material = MagicMock()

    with (
        patch("kanban.app._bootstrap_runtime_state", return_value=mock_owned_engine),
        patch("kanban.app.mint_setup_token_if_uninitialized", new_callable=AsyncMock),
    ):
        async with lifespan(app):
            assert app.state.job_scheduler is not None
            mock_hub.start.assert_awaited_once()

    mock_hub.drain.assert_awaited_once()
    mock_owned_engine.dispose.assert_awaited_once()

    # Lifespan default (hub=None, should_run=False, owned_engine=None)
    app_default = create_app(test_settings)
    async with lifespan(app_default):
        pass

    # Lifespan setup token check failure branch
    app_mint_err = create_app(test_settings)
    app_mint_err.state.session_factory = mock_session_target
    with patch(
        "kanban.app.mint_setup_token_if_uninitialized",
        side_effect=RuntimeError("Mint fail"),
    ):
        async with lifespan(app_mint_err):
            pass

    # Bootstrap with no database URL returns None
    app_no_db = create_app(test_settings)
    assert _bootstrap_runtime_state(app_no_db) is None

    # Bootstrap with pre-set session_factory returns None
    app_no_db.state.session_factory = object()
    assert _bootstrap_runtime_state(app_no_db) is None

    # Bootstrap with simulated database_url and pre-set providers
    app_with_db = create_app(test_settings)
    app_with_db.state.settings = MagicMock(
        database_url="postgresql+asyncpg://user:pass@localhost/db"
    )
    app_with_db.state.kek_provider = object()
    app_with_db.state.session_service = object()
    app_with_db.state.principal_resolver = object()
    mock_km = MagicMock()
    mock_km.master_kek_kid = "kid1"
    mock_km.master_kek = b"0" * 32
    mock_km.session_hmac_key = b"1" * 32
    mock_engine = AsyncMock()

    with (
        patch("kanban.app.create_async_engine", return_value=mock_engine),
        patch("kanban.app.load_key_material", return_value=mock_km),
        patch("kanban.app.RLSSessionFactory"),
    ):
        res = _bootstrap_runtime_state(app_with_db)
        assert res is mock_engine
        assert app_with_db.state.engine is mock_engine

    # Bootstrap error handling branch
    app_fail = create_app(test_settings)
    app_fail.state.settings = MagicMock(database_url="postgresql+asyncpg://user:pass@localhost/db")
    with patch("kanban.app.create_async_engine", side_effect=RuntimeError("Engine fail")):
        assert _bootstrap_runtime_state(app_fail) is None

    # MCP surface mounting error handling branch
    app_err = create_app(test_settings)
    app_err.state.mcp_app = None
    with patch("importlib.import_module", side_effect=ImportError("No module")):
        _mount_mcp_surfaces(app_err)


def test_bootstrap_runtime_state_fails_closed_on_secret_errors(test_settings: Settings) -> None:
    """_bootstrap_runtime_state fails closed loudly on KeyMaterialError and SecretFileError."""
    for secret_err in (
        KeyMaterialError("Key file for KANBAN_MASTER_KEK_FILE has unsafe permissions"),
        SecretFileError("KANBAN_DB_PASSWORD_FILE: cannot open secret file (EACCES)"),
    ):
        app_secret_fail = create_app(test_settings)
        app_secret_fail.state.settings = MagicMock(database_url="postgresql+asyncpg://localhost/db")
        with (
            patch("kanban.app.load_key_material", side_effect=secret_err),
            pytest.raises(type(secret_err)),
        ):
            _bootstrap_runtime_state(app_secret_fail)


@pytest.mark.asyncio
async def test_oauth2_error_handler_and_endpoints(
    test_settings: Settings,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Test OAuth2Error handler, favicon, and oauth-protected-resource endpoints."""
    monkeypatch.setenv("KB_ALLOWED_HOSTS", "localhost")
    app = create_app(test_settings)
    handler = app.exception_handlers.get(OAuth2Error)
    assert handler is not None

    scope: Scope = {
        "type": "http",
        "method": "GET",
        "path": "/oauth/token",
        "headers": [],
    }
    req = Request(scope)
    raw_resp = handler(
        req, OAuth2Error(error="invalid_grant", description="Invalid authorization code")
    )
    resp = await raw_resp if inspect.isawaitable(raw_resp) else raw_resp
    assert resp.status_code == 400
    expected_body = b'{"error":"invalid_grant","error_description":"Invalid authorization code"}'
    assert resp.body == expected_body

    # Test favicon and oauth-protected-resource endpoints via HTTP client
    transport = httpx.ASGITransport(app=app)
    async with httpx.AsyncClient(transport=transport, base_url="http://localhost") as client:
        fav_resp = await client.get("/favicon.ico")
        assert fav_resp.status_code == 200
        assert fav_resp.headers["content-type"] == "image/svg+xml"
        assert fav_resp.headers["cache-control"] == "public, max-age=86400"

        oauth_meta_resp = await client.get("/.well-known/oauth-protected-resource")
        assert oauth_meta_resp.status_code == 200
        oauth_sub_resp = await client.get("/.well-known/oauth-protected-resource/mcp/agent")
        assert oauth_sub_resp.status_code == 200


@pytest.mark.asyncio
async def test_mcp_proxy_app_branches(test_settings: Settings) -> None:
    """Test _McpProxyApp HTTP path root_path prefixing and non-HTTP scope delegation."""
    app = create_app(test_settings)
    mock_mcp = AsyncMock()
    app.state.mcp_app = mock_mcp

    # Access the mounted MCP proxy app
    routes = [r for r in app.routes if isinstance(r, Mount) and r.path == "/mcp"]
    assert routes, "MCP route must be mounted at /mcp"
    mcp_proxy = routes[0].app

    dummy_receive: Receive = AsyncMock()
    dummy_send: Send = AsyncMock()

    # HTTP scope with root_path not in path
    http_scope: Scope = {
        "type": "http",
        "method": "GET",
        "path": "/agent",
        "root_path": "/mcp",
        "headers": [],
    }
    await mcp_proxy(http_scope, dummy_receive, dummy_send)
    assert mock_mcp.await_count == 1

    # Non-HTTP scope (e.g. websocket)
    ws_scope: Scope = {
        "type": "websocket",
        "path": "/ws",
        "headers": [],
    }
    await mcp_proxy(ws_scope, dummy_receive, dummy_send)
    assert mock_mcp.await_count == 2


def test_default_settings_and_hosts_parsing() -> None:
    """Test default settings initialization and standalone_cleartext_hosts validator formats."""
    # Default factory invocation without settings
    app = create_app()
    assert app is not None

    # Test standalone_cleartext_hosts with comma-separated string
    s_str = Settings(standalone_cleartext_hosts="example.org, custom.internal")  # type: ignore[arg-type]
    assert any(h == "example.org" for h in s_str.standalone_cleartext_hosts)
    assert "custom.internal" in s_str.standalone_cleartext_hosts
    assert "localhost" in s_str.standalone_cleartext_hosts

    # Test standalone_cleartext_hosts with None
    s_none = Settings(standalone_cleartext_hosts=None)  # type: ignore[arg-type]
    assert "localhost" in s_none.standalone_cleartext_hosts

    # Test standalone_cleartext_hosts with unsupported type fallback
    s_fallback = Settings(standalone_cleartext_hosts=12345)  # type: ignore[arg-type]
    assert "localhost" in s_fallback.standalone_cleartext_hosts


@pytest.mark.asyncio
async def test_startup_checks_verify_non_bypass_role(test_settings: Settings) -> None:
    """Verify _run_startup_checks invokes verify_non_bypass_role on real RLSSessionFactory."""
    app = create_app(test_settings)

    def _factory_with_rows(rows: list[tuple[str, bool, bool, bool]]) -> RLSSessionFactory:
        mock_result = MagicMock()
        mock_result.all.return_value = rows
        mock_conn = AsyncMock()
        mock_conn.execute.return_value = mock_result
        mock_cm = AsyncMock()
        mock_cm.__aenter__.return_value = mock_conn
        mock_engine = MagicMock()
        mock_engine.connect.return_value = mock_cm
        return RLSSessionFactory(mock_engine)

    ok_factory = _factory_with_rows([("kanban_app", False, False, False)])
    with (
        patch("kanban.app.verify_schema_head", new_callable=AsyncMock),
        patch("kanban.app._seed_achievement_catalog_on_startup", new_callable=AsyncMock),
        patch("kanban.app.mint_setup_token_if_uninitialized", new_callable=AsyncMock),
    ):
        await _run_startup_checks(app, ok_factory)

    bad_factory = _factory_with_rows(
        [("kanban_app", False, False, False), ("agent-runtime", False, False, False)]
    )
    with pytest.raises(RLSRoleViolationError):
        await _run_startup_checks(app, bad_factory)


@pytest.mark.asyncio
async def test_valkey_realtime_broker_wiring_and_no_competing_inprocess_relay(
    test_settings: Settings,
) -> None:
    """Multi-container valkey_url wires ValkeyBroker, skips in-process relay, and closes cleanly."""
    from database.outbox.pg_broker import PgNotifyBroker  # noqa: PLC0415
    from database.outbox.valkey_broker import RespValkeyStreamClient, ValkeyBroker  # noqa: PLC0415
    from kanban.app import (  # noqa: PLC0415
        _bootstrap_realtime_state,
        _start_outbox_relay,
        lifespan,
    )

    # 1. Multi-container mode with valkey_url set: subscribes via ValkeyBroker and skips relay
    app_vk = create_app(test_settings)
    app_vk.state.settings = MagicMock(
        database_url="postgresql+asyncpg://kanban_app@postgres:5432/kanban",
        valkey_url="redis://valkey:6379/0",
    )
    mock_sf = MagicMock()
    _bootstrap_realtime_state(app_vk, app_vk.state.settings, mock_sf)
    assert isinstance(app_vk.state.broker, ValkeyBroker)
    assert isinstance(app_vk.state.valkey_stream_client, RespValkeyStreamClient)

    relay_task, _stop_ev = _start_outbox_relay(app_vk, mock_sf)
    assert relay_task is None
    assert getattr(app_vk.state, "outbox_relay", None) is None
    await app_vk.state.broker.close()
    await app_vk.state.valkey_stream_client.close()

    # 2. Invalid valkey_url degrades cleanly in _bootstrap_realtime_state
    app_vk_bad = create_app(test_settings)
    app_vk_bad.state.settings = MagicMock(
        database_url="postgresql+asyncpg://kanban_app@postgres:5432/kanban",
        valkey_url="http://not-a-valkey-scheme:6379/0",
    )
    _bootstrap_realtime_state(app_vk_bad, app_vk_bad.state.settings, mock_sf)
    assert app_vk_bad.state.broker is None

    # 3. Standalone mode (valkey_url unset) preserves PgNotifyBroker
    app_sa = create_app(test_settings)
    app_sa.state.settings = MagicMock(
        database_url="postgresql+asyncpg://kanban_app@localhost:5432/kanban",
        valkey_url=None,
    )
    _bootstrap_realtime_state(app_sa, app_sa.state.settings, mock_sf)
    assert isinstance(app_sa.state.broker, PgNotifyBroker)
    await app_sa.state.broker.close()

    # 4. Lifespan closes owned valkey_stream_client on teardown
    app_life = create_app(test_settings)
    mock_vk_client = MagicMock()
    mock_vk_client.close = AsyncMock()
    app_life.state.valkey_stream_client = mock_vk_client
    async with lifespan(app_life):
        assert app_life.state.valkey_stream_client is mock_vk_client
    mock_vk_client.close.assert_awaited_once()
    assert app_life.state.valkey_stream_client is None


def test_resolve_valkey_url_and_dedicated_relay_engine(test_settings: Settings) -> None:
    """Verify _resolve_valkey_url(None) and _resolve_relay_engine dedicated branches."""
    from kanban.app import _resolve_relay_engine, _resolve_valkey_url  # noqa: PLC0415

    assert _resolve_valkey_url(None) == ""
    mock_sf = MagicMock()
    app_ded = create_app(test_settings)
    fake_eng = MagicMock()
    with patch("kanban.app.create_async_engine", return_value=fake_eng):
        assert (
            _resolve_relay_engine(
                app_ded,
                mock_sf,
                "postgresql+asyncpg://kanban_relay@localhost/db",
                uses_dedicated_relay=True,
            )
            is fake_eng
        )
        assert app_ded.state.relay_engine is fake_eng
    with patch("kanban.app.create_async_engine", side_effect=RuntimeError("bad relay dsn")):
        assert (
            _resolve_relay_engine(
                app_ded,
                mock_sf,
                "postgresql+asyncpg://kanban_relay@localhost/db",
                uses_dedicated_relay=True,
            )
            is None
        )
        assert "RuntimeError" in (app_ded.state.outbox_relay_error or "")


def test_settings_agent_runtime_database_url(
    test_settings: Settings, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Verify Settings loads agent_runtime_database_url and masks secrets in repr()."""
    monkeypatch.setenv(
        "KB_AGENT_RUNTIME_DATABASE_URL",
        "postgresql+asyncpg://kanban_agent_runtime:secretpw922@pg:5432/kanban",
    )
    s_env = Settings(web_dist=test_settings.web_dist, deployment_mode="production")
    assert (
        s_env.agent_runtime_database_url
        == "postgresql+asyncpg://kanban_agent_runtime:secretpw922@pg:5432/kanban"
    )
    assert "secretpw922" not in repr(s_env)

    monkeypatch.delenv("KB_AGENT_RUNTIME_DATABASE_URL", raising=False)
    pw_file = tmp_path / "rt_pw.txt"
    pw_file.write_text("filepw922\n", encoding="utf-8")
    pw_file.chmod(0o600)
    monkeypatch.setenv("KANBAN_DB_HOST", "pg")
    monkeypatch.setenv("KANBAN_AGENT_RUNTIME_PASSWORD_FILE", str(pw_file))
    s_file = Settings(web_dist=test_settings.web_dist, deployment_mode="production")
    assert s_file.agent_runtime_database_url is not None
    assert "filepw922" in s_file.agent_runtime_database_url
    assert "filepw922" not in repr(s_file)


@pytest.mark.asyncio
async def test_bootstrap_agent_runtime_state_and_startup_role_check(
    test_settings: Settings, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Verify isolated agent_runtime pool bootstrap, startup role check, and lifespan dispose."""
    # 1. Unconfigured agent_runtime_database_url -> stays None
    s_none = Settings(
        web_dist=test_settings.web_dist,
        deployment_mode="production",
        database_url=None,
        agent_runtime_database_url=None,
    )
    app_none = create_app(s_none)
    _bootstrap_agent_runtime_state(app_none)
    assert app_none.state.agent_runtime_engine is None
    assert app_none.state.agent_runtime_session_factory is None

    # 2. Configured agent_runtime_database_url -> builds engine + session_factory + checks role
    monkeypatch.setenv("MASTER_KEK", "00" * 32)
    monkeypatch.setenv("SESSION_HMAC_KEY", "11" * 32)
    monkeypatch.setenv("KB_AUTH_PEPPER", "22" * 32)
    s_rt = Settings(
        web_dist=test_settings.web_dist,
        deployment_mode="production",
        database_url="postgresql+asyncpg://kanban_app:pw@localhost/kanban",
        agent_runtime_database_url="postgresql+asyncpg://kanban_agent_runtime:pw@localhost/kanban",
    )
    app_rt = create_app(s_rt)

    app_sf = _make_mock_session_factory()
    app_sf.verify_non_bypass_role = AsyncMock()
    app_rt.state.session_factory = app_sf

    fake_rt_conn = AsyncMock()
    fake_rt_res = MagicMock()
    fake_rt_res.scalar_one.return_value = "kanban_agent_runtime"
    fake_rt_conn.execute = AsyncMock(return_value=fake_rt_res)

    class _RtConnCtx:
        async def __aenter__(self) -> AsyncMock:
            return fake_rt_conn

        async def __aexit__(self, *args: object) -> None:
            pass

    fake_rt_engine = MagicMock()
    fake_rt_engine.connect.return_value = _RtConnCtx()
    fake_rt_engine.dispose = AsyncMock()
    fake_rt_sf = MagicMock(spec=RLSSessionFactory)
    fake_rt_sf.engine = fake_rt_engine
    fake_rt_sf.verify_non_bypass_role = AsyncMock()

    with patch("kanban.app.create_async_engine", return_value=fake_rt_engine) as mock_cae:
        _bootstrap_agent_runtime_state(app_rt)
        assert app_rt.state.agent_runtime_engine is fake_rt_engine
        assert isinstance(app_rt.state.agent_runtime_session_factory, RLSSessionFactory)
        assert mock_cae.call_args.kwargs["pool_size"] == 2
        assert mock_cae.call_args.kwargs["max_overflow"] == 2
        assert _bootstrap_agent_runtime_state(app_rt) is None

    app_rt.state.agent_runtime_session_factory = fake_rt_sf
    with (
        patch("kanban.app.verify_schema_head", new_callable=AsyncMock),
        patch("kanban.app._seed_achievement_catalog_on_startup", new_callable=AsyncMock),
        patch("kanban.app.mint_setup_token_if_uninitialized", new_callable=AsyncMock),
    ):
        await _run_startup_checks(app_rt, app_sf)
        fake_rt_sf.verify_non_bypass_role.assert_awaited_once()
        fake_rt_conn.execute.assert_awaited()

        # Wrong role triggers RLSRoleViolationError
        fake_rt_res.scalar_one.return_value = "kanban_app"
        with pytest.raises(
            RLSRoleViolationError, match="must connect strictly as 'kanban_agent_runtime'"
        ):
            await _run_startup_checks(app_rt, app_sf)

    # Lifespan disposes agent_runtime_engine on exit
    fake_rt_res.scalar_one.return_value = "kanban_agent_runtime"
    with (
        patch("kanban.app._bootstrap_runtime_state", return_value=None),
        patch("kanban.app._bootstrap_agent_runtime_state", return_value=None),
        patch("kanban.app._run_startup_checks", new=AsyncMock()),
    ):
        app_life = create_app(s_rt)
        app_life.state._owned_agent_runtime_engine = fake_rt_engine  # noqa: SLF001
        async with lifespan(app_life):
            pass
    fake_rt_engine.dispose.assert_awaited_once()


@pytest.mark.asyncio
async def test_verify_schema_head_and_bootstrap_fallback_branches(tmp_path: Path) -> None:
    """Cover verify_schema_head early returns/errors and bootstrap fallback guards."""
    from fastapi import FastAPI  # noqa: PLC0415

    from kanban.api.deps import DenyAllResolver  # noqa: PLC0415
    from kanban.app import (  # noqa: PLC0415
        _bootstrap_realtime_state,
        _dispose_lifespan_resources,
        verify_schema_head,
    )

    # Missing alembic.ini returns early (L267)
    with patch("kanban.app.Path") as mock_path:
        mock_path.return_value.is_file.return_value = False
        await verify_schema_head(MagicMock(_engine=MagicMock()))

    # Empty code heads returns early (L274) and generic exception is logged (L295-296)
    dummy_ini = tmp_path / "alembic.ini"
    dummy_ini.write_text("[alembic]\n", encoding="utf-8")
    with (
        patch("kanban.app.Path", return_value=dummy_ini),
        patch("kanban.app.Config"),
        patch("kanban.app.ScriptDirectory.from_config") as mock_sd,
    ):
        mock_sd.return_value.get_heads.return_value = []
        await verify_schema_head(MagicMock(_engine=MagicMock()))
        mock_sd.side_effect = RuntimeError("broken script dir")
        await verify_schema_head(MagicMock(_engine=MagicMock()))

    # _bootstrap_runtime_state wires kek/session/resolver and skips cleanly on generic error
    app_ok = FastAPI()
    app_ok.state.settings = Settings(database_url="postgresql+asyncpg://u:p@localhost/db")
    app_ok.state.session_factory = None
    app_ok.state.key_material = MagicMock(
        master_kek_kid="kid-1",
        master_kek=b"\x01" * 32,
        session_hmac_key=b"\x02" * 32,
    )
    app_ok.state.kek_provider = None
    app_ok.state.session_service = None
    app_ok.state.principal_resolver = DenyAllResolver()
    app_ok.state.enable_background_jobs = None
    with (
        patch("kanban.app.create_async_engine", return_value=MagicMock()),
        patch("kanban.app._bootstrap_realtime_state"),
        patch("kanban.app._bootstrap_agent_runtime_state"),
    ):
        assert _bootstrap_runtime_state(app_ok) is not None
        assert app_ok.state.enable_background_jobs is True

    app_err = FastAPI()
    app_err.state.settings = Settings(database_url="postgresql+asyncpg://u:p@localhost/db")
    app_err.state.session_factory = None
    app_err.state.key_material = app_ok.state.key_material
    with patch("kanban.app.create_async_engine", side_effect=RuntimeError("boom")):
        assert _bootstrap_runtime_state(app_err) is None

    # _bootstrap_realtime_state Valkey, PgNotify, and RealtimeHub exception fallbacks
    rt_app = FastAPI()
    rt_app.state.broker = None
    rt_app.state.realtime_hub = None
    rt_app.state.session_service = None
    valkey_settings = Settings(
        database_url="postgresql+asyncpg://u:p@localhost/db",
        valkey_url="redis://localhost:6379/0",
    )
    with (
        patch("kanban.app.RespValkeyStreamClient", side_effect=RuntimeError("vk down")),
        patch("kanban.app.RealtimeHub", side_effect=RuntimeError("hub down")),
    ):
        _bootstrap_realtime_state(rt_app, valkey_settings, MagicMock())
    pg_settings = Settings(database_url="postgresql+asyncpg://u:p@localhost/db")
    with patch("kanban.app.build_realtime_broker", side_effect=RuntimeError("pg down")):
        _bootstrap_realtime_state(rt_app, pg_settings, None)
    assert rt_app.state.broker is None
    assert rt_app.state.realtime_hub is None
    rt_app.state.valkey_stream_client = MagicMock(close=AsyncMock())
    await _dispose_lifespan_resources(rt_app, owned_engine=None, owned_rate_limiter=None)


@pytest.mark.asyncio
async def test_startup_relay_and_gate_error_paths() -> None:
    """Cover _start_outbox_relay, _run_startup_checks, and _start_gate_worker_if_enabled."""
    import asyncio  # noqa: PLC0415

    from fastapi import FastAPI  # noqa: PLC0415

    from kanban.app import _start_gate_worker_if_enabled, _start_outbox_relay  # noqa: PLC0415

    app_r = FastAPI()
    app_r.state.settings = Settings(database_url="postgresql+asyncpg://u:p@localhost/db")
    app_r.state.broker = MagicMock()
    with patch("kanban.app._resolve_relay_engine", return_value=None):
        t_none, _ = _start_outbox_relay(app_r, MagicMock())
        assert t_none is None

    fake_relay_cancel = MagicMock()
    fake_relay_cancel.run_until_stopped = AsyncMock(side_effect=asyncio.CancelledError())
    with (
        patch("kanban.app._resolve_relay_engine", return_value=MagicMock()),
        patch("kanban.app.OutboxRelay", return_value=fake_relay_cancel),
    ):
        task_c, _ = _start_outbox_relay(app_r, MagicMock())
        assert task_c is not None
        with pytest.raises(asyncio.CancelledError):
            await task_c

    fake_relay_err = MagicMock()
    fake_relay_err.run_until_stopped = AsyncMock(side_effect=RuntimeError("relay crashed"))
    with (
        patch("kanban.app._resolve_relay_engine", return_value=MagicMock()),
        patch("kanban.app.OutboxRelay", return_value=fake_relay_err),
    ):
        task_e, _ = _start_outbox_relay(app_r, MagicMock())
        assert task_e is not None
        await task_e
        assert "relay crashed" in str(app_r.state.outbox_relay_error)

    with (
        patch("kanban.app.verify_schema_head", new=AsyncMock()),
        patch(
            "kanban.app._seed_achievement_catalog_on_startup",
            new=AsyncMock(side_effect=RuntimeError("seed err")),
        ),
        patch(
            "kanban.app.mint_setup_token_if_uninitialized",
            new=AsyncMock(side_effect=RuntimeError("setup err")),
        ),
    ):
        await _run_startup_checks(app_r, MagicMock())

    with patch("kanban.app.importlib.import_module", side_effect=RuntimeError("no gate")):
        gate_res = await _start_gate_worker_if_enabled(
            app_r, should_run=True, session_target=object()
        )
        assert gate_res == (None, None)


@pytest.mark.asyncio
async def test_warmup_fake_env_dispatcher_and_mcp_proxy_edges() -> None:
    """Cover warmup fallback, fake_env thread, internal dispatcher, sparkle, and mcp proxy."""
    from fastapi import FastAPI  # noqa: PLC0415

    from kanban.app import (  # noqa: PLC0415
        _build_internal_and_api_dispatcher,
        _dispose_lifespan_resources,
        _mount_sparkle_router,
        _start_fake_env_generator_thread,
        _warmup_origin_policy_cache,
    )

    app_w = FastAPI()
    app_w.state.settings = Settings()
    app_w.state.session_factory = MagicMock()
    app_w.state.session_factory.session.side_effect = RuntimeError("warmup db fail")
    with (
        patch.dict("os.environ", {"KANBAN_MIGRATOR_DATABASE_URL": "postgresql://u:p@h/db"}),
        patch("kanban.app.create_async_engine", side_effect=RuntimeError("boot fail")),
    ):
        await _warmup_origin_policy_cache(app_w)

    fake_snap = MagicMock(
        persisted=True,
        fake_env_decoy_salt="aa" * 32,
        fake_env_decoy_enabled=True,
    )
    app_f = FastAPI()
    app_f.state.settings = Settings()
    app_f.state.fake_env_payload = None
    with (
        patch("kanban.app.get_origin_policy_snapshot", return_value=fake_snap),
        patch("kanban.app.generate_fake_env_payload", side_effect=RuntimeError("gen fail")),
        patch("kanban.app.threading.Thread") as mock_thread,
    ):
        _start_fake_env_generator_thread(app_f)
        mock_thread.call_args.kwargs["target"]()
    assert app_f.state.fake_env_decoy_enabled is True

    pub_calls: list[str] = []
    int_calls: list[str] = []

    async def _pub(scope: object, _r: object, _s: object) -> None:
        pub_calls.append(str(scope["path"]))  # type: ignore[index]

    async def _int(scope: object, _r: object, _s: object) -> None:
        int_calls.append(str(scope["path"]))  # type: ignore[index]

    dispatcher = _build_internal_and_api_dispatcher(_pub, _int)  # type: ignore[arg-type]
    await dispatcher({"type": "http", "path": "/internal/mcp/introspect"}, None, None)  # type: ignore[arg-type]
    await dispatcher({"type": "http", "path": "/api/v1/issues"}, None, None)  # type: ignore[arg-type]
    assert int_calls == ["/internal/mcp/introspect"]
    assert pub_calls == ["/api/v1/issues"]

    with patch("kanban.app.importlib.import_module", side_effect=RuntimeError("no sparkle")):
        _mount_sparkle_router(FastAPI())

    app = FastAPI()
    mcp_calls: list[str] = []

    async def _fake_mcp(scope: object, _r: object, _s: object) -> None:
        mcp_calls.append(str(scope["type"]))  # type: ignore[index]

    app.state.mcp_app = _fake_mcp
    _mount_mcp_surfaces(app)
    mcp_route = next(r for r in app.router.routes if getattr(r, "path", None) == "/mcp")
    await mcp_route.app({"type": "websocket", "path": "/mcp"}, None, None)  # type: ignore[attr-defined]
    assert mcp_calls == ["websocket"]

    fake_rl = MagicMock(close=AsyncMock())
    app.state.valkey_stream_client = MagicMock(close=AsyncMock())
    app.state.relay_engine = MagicMock(dispose=AsyncMock())
    owned_engine = MagicMock(dispose=AsyncMock())
    await _dispose_lifespan_resources(app, owned_engine=owned_engine, owned_rate_limiter=fake_rl)
    fake_rl.close.assert_awaited_once()
    owned_engine.dispose.assert_awaited_once()
