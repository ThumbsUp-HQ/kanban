"""ASGI application factory for the Kanban platform.

Mounts API routes, WebSocket rejection gates, SSE/MCP placeholder endpoints,
pre-compressed single page application static assets, and security middleware.
"""

from __future__ import annotations

import asyncio
import contextlib
import importlib
import logging
import math
import os
import threading
import time
import uuid
from collections import OrderedDict, deque
from contextlib import asynccontextmanager
from pathlib import Path
from typing import TYPE_CHECKING, Final

from alembic.config import Config
from alembic.script import ScriptDirectory
from fastapi import APIRouter, FastAPI, Request, Response, WebSocket
from fastapi.exceptions import RequestValidationError
from fastapi.responses import JSONResponse, PlainTextResponse
from sqlalchemy import text
from sqlalchemy.ext.asyncio import AsyncEngine, AsyncSession, create_async_engine
from starlette.exceptions import HTTPException as StarletteHTTPException
from starlette.responses import HTMLResponse, RedirectResponse

from database.dsn import SecretFileError
from database.outbox.broker import build_realtime_broker, sanitize_relay_error
from database.outbox.relay import OutboxRelay, resolve_relay_database_dsn
from database.outbox.valkey_broker import RespValkeyStreamClient
from database.seeds.achievement_catalog import (
    seed_achievement_definitions,
    seed_achievement_definitions_from_url,
)
from database.session import RLSRoleViolationError, RLSSessionFactory
from kanban.achievements.evaluator import AchievementEvaluatorWorker
from kanban.api.deps import DenyAllResolver
from kanban.api.internal.mcp_ephemeral import router as mcp_ephemeral_router
from kanban.api.internal.mcp_introspect import router as mcp_introspect_router
from kanban.api.middleware.json_limits import JsonLimitsMiddleware
from kanban.api.middleware.script_depth import ScriptDepthGuardMiddleware
from kanban.api.problems import (
    ProblemException,
    not_found,
    problem_exception_handler,
    starlette_http_exception_handler,
    unhandled_exception_handler,
    validation_exception_handler,
)
from kanban.api.request_id import RequestIdMiddleware, get_request_id
from kanban.api.sse import handle_sse_endpoint
from kanban.api.v1 import build_v1_router
from kanban.api.v1.oauth import OAuth2Error, oauth_root_router
from kanban.api.ws import handle_ws_connection
from kanban.api_docs import (
    DOCS_CSS,
    MANIFEST_BYTES,
    get_redoc_html,
    get_swagger_ui_html,
)
from kanban.auth.identity_service import DatabaseIdentityResolver
from kanban.auth.origin_policy import get_origin_policy_snapshot
from kanban.auth.sessions.csrf import CsrfMiddleware
from kanban.auth.sessions.resolver import SessionCookieResolver
from kanban.auth.sessions.service import SessionService
from kanban.auth.setup import mint_setup_token_if_uninitialized
from kanban.jobs import JobScheduler
from kanban.jobs import registry as jobs_registry
from kanban.logging import configure_logging, sanitize_log_text
from kanban.ops.fake_env_decoy import generate_fake_env_payload
from kanban.ops.openapi_builder import setup_custom_openapi
from kanban.ops.sbom import PLATFORM_VERSION
from kanban.ops.storage_audit import run_startup_storage_audit
from kanban.realtime.hub import RealtimeHub
from kanban.sandbox.nsjail_runner import TierBNsjailRunner
from kanban.sandbox.remote_client import RemoteSandboxTierBRunner
from kanban.security.client_ip import resolve_client_ip
from kanban.security.envelope import StaticKekProvider
from kanban.security.headers import SecurityHeadersMiddleware
from kanban.security.keys import KeyMaterialError, load_key_material
from kanban.services.notifications import register_notifications_listener
from kanban.services.realtime_outbox import register_realtime_outbox_listener
from kanban.settings import Settings
from kanban.standalone.export_service import get_standalone_status
from kanban.web_static import PrecompressedSPAStaticApp

logger = logging.getLogger(__name__)

if TYPE_CHECKING:
    from collections.abc import AsyncIterator

    from starlette.types import ASGIApp, Message, Receive, Scope, Send

    from mcp.settings import McpSettings

_FAVICON_SVG: Final[str] = (
    '<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 100 100">'
    '<text y=".9em" font-size="90">👍</text></svg>'
)
_ROBOTS_TXT_BYTES: Final[bytes] = (
    b"User-agent: *\nDisallow: /api/\nDisallow: /internal/\nDisallow: /oauth/\nDisallow: /mcp/\n"
)
_API_OAUTH_ROBOTS_TAG: Final[bytes] = b"noindex, nofollow"
_FAKE_ENV_LIMIT: Final[int] = 30
_FAKE_ENV_WINDOW_SECONDS: Final[float] = 60.0
_FAKE_ENV_MAX_TRACKED_IPS: Final[int] = 4096


class _FakeEnvSlidingWindowLimiter:
    """Bounded LRU per-IP sliding-window rate limiter and 429 log throttler for /.env probes."""

    def __init__(
        self,
        *,
        limit: int = _FAKE_ENV_LIMIT,
        window_seconds: float = _FAKE_ENV_WINDOW_SECONDS,
        max_clients: int = _FAKE_ENV_MAX_TRACKED_IPS,
    ) -> None:
        self._limit = limit
        self._window_seconds = window_seconds
        self._max_clients = max(1, max_clients)
        self._buckets: OrderedDict[str, deque[float]] = OrderedDict()
        self._last_warn_at: OrderedDict[str, float] = OrderedDict()
        self._lock = threading.Lock()

    def _prune_expired_locked(self, cutoff: float) -> None:
        """Evict expired LRU buckets from the front before dropping active clients."""
        while self._buckets:
            oldest_key, oldest_bucket = next(iter(self._buckets.items()))
            while oldest_bucket and oldest_bucket[0] <= cutoff:
                oldest_bucket.popleft()
            if oldest_bucket:
                break
            self._buckets.pop(oldest_key, None)
            self._last_warn_at.pop(oldest_key, None)

    def check(self, client_ip: str, now: float | None = None) -> tuple[bool, int]:
        """Record a probe for ``client_ip`` and return ``(allowed, retry_after_seconds)``."""
        current = time.monotonic() if now is None else now
        cutoff = current - self._window_seconds
        with self._lock:
            bucket = self._buckets.get(client_ip)
            if bucket is not None:
                self._buckets.move_to_end(client_ip)
            else:
                if len(self._buckets) >= self._max_clients:
                    self._prune_expired_locked(cutoff)
                if len(self._buckets) >= self._max_clients:
                    evicted_key, _ = self._buckets.popitem(last=False)
                    self._last_warn_at.pop(evicted_key, None)
                bucket = deque()
                self._buckets[client_ip] = bucket
            while bucket and bucket[0] <= cutoff:
                bucket.popleft()
            if len(bucket) >= self._limit:
                retry_after = max(1, math.ceil(self._window_seconds - (current - bucket[0])))
                return False, retry_after
            bucket.append(current)
            return True, 0

    def should_log_rate_limited(self, client_ip: str, now: float | None = None) -> bool:
        """Return True at most once per sliding window per IP for 429 warning logs."""
        current = time.monotonic() if now is None else now
        with self._lock:
            last_ts = self._last_warn_at.get(client_ip)
            if last_ts is not None and (current - last_ts) < self._window_seconds:
                self._last_warn_at.move_to_end(client_ip)
                return False
            if client_ip not in self._last_warn_at and len(self._last_warn_at) >= self._max_clients:
                self._last_warn_at.popitem(last=False)
            self._last_warn_at[client_ip] = current
            self._last_warn_at.move_to_end(client_ip)
            return True


def _require_openapi_docs_exposed(request: Request) -> None:
    """Raise canonical 404 ProblemException when OpenAPI/interactive docs are disabled."""
    app_state = getattr(request.app, "state", None)
    app_settings = getattr(app_state, "settings", None) if app_state is not None else None
    if not bool(getattr(app_settings, "expose_openapi_docs", False)):
        not_found()


def _mount_api_docs_and_manifest(app: FastAPI) -> None:
    """Mount gated OpenAPI JSON, web manifest, robots.txt, and interactive API doc routes."""

    @app.api_route("/robots.txt", methods=["GET", "HEAD"], include_in_schema=False)
    async def robots_txt_endpoint(request: Request) -> Response:
        headers = {
            "Cache-Control": "public, max-age=3600",
            "Content-Length": str(len(_ROBOTS_TXT_BYTES)),
            "X-Content-Type-Options": "nosniff",
        }
        return Response(
            content=b"" if request.method == "HEAD" else _ROBOTS_TXT_BYTES,
            status_code=200,
            media_type="text/plain; charset=utf-8",
            headers=headers,
        )

    @app.api_route("/api/openapi.json", methods=["GET", "HEAD"], include_in_schema=False)
    async def api_openapi_json_endpoint(request: Request) -> Response:
        _require_openapi_docs_exposed(request)
        schema_resp = JSONResponse(content=request.app.openapi())
        if request.method == "HEAD":
            return Response(
                content=b"",
                status_code=200,
                media_type="application/json",
                headers={"Content-Length": str(len(schema_resp.body))},
            )
        return schema_resp

    @app.api_route("/openapi.json", methods=["GET", "HEAD"], include_in_schema=False)
    async def openapi_redirect(request: Request) -> RedirectResponse:
        _require_openapi_docs_exposed(request)
        return RedirectResponse(url="/api/openapi.json", status_code=307)

    @app.get("/manifest.json", include_in_schema=False)
    @app.get("/manifest.webmanifest", include_in_schema=False)
    async def manifest_endpoint() -> Response:
        return Response(
            content=MANIFEST_BYTES,
            media_type="application/manifest+json",
            headers={"Cache-Control": "public, max-age=86400"},
        )

    @app.get("/api/docs/docs.css", include_in_schema=False)
    async def api_docs_css_endpoint(request: Request) -> Response:
        _require_openapi_docs_exposed(request)
        return Response(
            content=DOCS_CSS.encode("utf-8"),
            media_type="text/css; charset=utf-8",
            headers={"Cache-Control": "public, max-age=86400"},
        )

    @app.get("/api/docs", include_in_schema=False)
    async def swagger_ui_endpoint(request: Request) -> HTMLResponse:
        _require_openapi_docs_exposed(request)
        return HTMLResponse(
            content=get_swagger_ui_html(request.app.openapi()),
            status_code=200,
            headers={"Cache-Control": "public, max-age=3600"},
        )

    @app.get("/api/redoc", include_in_schema=False)
    async def redoc_endpoint(request: Request) -> HTMLResponse:
        _require_openapi_docs_exposed(request)
        return HTMLResponse(
            content=get_redoc_html(request.app.openapi()),
            status_code=200,
            headers={"Cache-Control": "public, max-age=3600"},
        )


async def verify_schema_head(session_factory: RLSSessionFactory) -> None:
    """Verify that database schema head matches code Alembic migration head."""
    ini_candidates = [Path("alembic.ini"), Path("database/alembic.ini")]
    ini_file = next((p for p in ini_candidates if p.is_file()), None)
    if not ini_file:
        return

    try:
        cfg = Config(str(ini_file))
        script = ScriptDirectory.from_config(cfg)
        code_heads = set(script.get_heads())
        if not code_heads:
            return

        engine = getattr(session_factory, "_engine", None)
        if engine is None:
            return

        db_heads: set[str] = set()
        async with engine.connect() as conn:
            res = await conn.execute(text("SELECT version_num FROM alembic_version"))
            rows = res.fetchall()
            db_heads = {str(row[0]) for row in rows}

        if not code_heads.issubset(db_heads):
            logger.error(
                "❌ Database schema is out of date: database head %s is behind code head %s. "
                "Run migrations before starting the application.",
                db_heads or "none",
                code_heads,
            )
        else:
            logger.info("Database schema head verified: %s", db_heads)
    except Exception as exc:  # noqa: BLE001
        logger.debug("Database schema head check skipped or failed: %s", exc)


def _bootstrap_agent_runtime_state(app: FastAPI) -> AsyncEngine | None:
    """Initialize bounded kanban_agent_runtime AsyncEngine and RLSSessionFactory when configured."""
    if getattr(app.state, "agent_runtime_session_factory", None) is not None:
        return None
    app_settings = getattr(app.state, "settings", None)
    rt_url = (getattr(app_settings, "agent_runtime_database_url", None) or "").strip()
    if not rt_url:
        return None
    rt_engine = create_async_engine(
        rt_url,
        pool_size=2,
        max_overflow=2,
        pool_pre_ping=True,
    )
    app.state.agent_runtime_engine = rt_engine
    app.state.agent_runtime_session_factory = RLSSessionFactory(rt_engine)
    app.state._owned_agent_runtime_engine = rt_engine  # noqa: SLF001
    return rt_engine


def _bootstrap_runtime_state(app: FastAPI) -> AsyncEngine | None:
    """Initialize RLSSessionFactory and auth state from settings when not pre-configured."""
    app_settings = getattr(app.state, "settings", None)
    if app_settings is None or not app_settings.database_url:
        return None

    owned_engine: AsyncEngine | None = None
    if getattr(app.state, "session_factory", None) is None:
        try:
            km = getattr(app.state, "key_material", None) or load_key_material()
            engine = create_async_engine(
                app_settings.database_url,
                pool_size=10,
                max_overflow=10,
            )
            session_factory = RLSSessionFactory(engine)
            app.state.engine = engine
            app.state.session_factory = session_factory
            app.state.key_material = km
            if getattr(app.state, "kek_provider", None) is None:
                app.state.kek_provider = StaticKekProvider(
                    {km.master_kek_kid: km.master_kek},
                    km.master_kek_kid,
                )
            if getattr(app.state, "session_service", None) is None:
                app.state.session_service = SessionService(session_hmac_key=km.session_hmac_key)
            if isinstance(getattr(app.state, "principal_resolver", None), DenyAllResolver):
                app.state.principal_resolver = SessionCookieResolver(
                    app.state.session_service,
                    session_factory,
                )
            owned_engine = engine
            if getattr(app.state, "enable_background_jobs", None) is None:
                app.state.enable_background_jobs = True
        except (KeyMaterialError, SecretFileError):
            # Fail closed loudly on unreadable, malformed, or mis-owned *_FILE secrets.
            # database.dsn enforces strict mode 0600/0400 and UID matching (65532:65532
            # for app services, 999:999 for postgres/valkey via per-consumer secret mounts).
            logger.critical(
                "Startup aborted: failed to load platform key material or secret file",
                exc_info=True,
            )
            raise
        except Exception:
            logger.debug("Automatic runtime database/auth wiring skipped", exc_info=True)
            return None

    session_target = getattr(app.state, "session_factory", None)
    _bootstrap_realtime_state(app, app_settings, session_target)
    _bootstrap_agent_runtime_state(app)
    return owned_engine


def _resolve_valkey_url(app_settings: Settings | None) -> str:
    """Return stripped Valkey URL when configured on settings, else empty string."""
    if app_settings is None:
        return ""
    return (getattr(app_settings, "valkey_url", None) or "").strip()


def _bootstrap_realtime_state(
    app: FastAPI,
    app_settings: Settings | None,
    session_target: RLSSessionFactory | None,
) -> None:
    """Wire RealtimeBroker (Valkey in multi-container, PgNotify standalone) and RealtimeHub."""
    db_url = getattr(app_settings, "database_url", "") or "" if app_settings else ""
    valkey_url = _resolve_valkey_url(app_settings)
    if getattr(app.state, "broker", None) is None:
        if valkey_url:
            try:
                valkey_client = RespValkeyStreamClient(valkey_url)
                app.state.valkey_stream_client = valkey_client
                app.state.broker = build_realtime_broker(
                    "production",
                    pg_dsn=db_url,
                    valkey_client=valkey_client,
                    require_valkey=True,
                )
            except Exception:
                logger.debug("Automatic Valkey realtime broker wiring skipped", exc_info=True)
        elif db_url.startswith("postgresql"):
            try:
                app.state.broker = build_realtime_broker("standalone", pg_dsn=db_url)
            except Exception:
                logger.debug("Automatic realtime broker wiring skipped", exc_info=True)

    if getattr(app.state, "realtime_hub", None) is None and session_target is not None:
        try:
            app.state.realtime_hub = RealtimeHub(
                broker=getattr(app.state, "broker", None),
                session_factory=session_target,
                session_service=getattr(app.state, "session_service", None),
            )
        except Exception:
            logger.debug("Automatic realtime hub wiring skipped", exc_info=True)


def _resolve_relay_database_url(app_settings: Settings | None) -> tuple[str | None, bool]:
    """Resolve OutboxRelay DSN, returning (dsn, uses_dedicated_relay_credentials)."""
    explicit = os.environ.get("KANBAN_RELAY_DATABASE_URL", "").strip()
    if explicit:
        return explicit, True

    db_host = os.environ.get("KANBAN_DB_HOST", "").strip()
    relay_pw_file = os.environ.get("KANBAN_RELAY_PASSWORD_FILE", "").strip()
    if db_host and relay_pw_file and Path(relay_pw_file).is_file():
        return resolve_relay_database_dsn(), True

    db_url = getattr(app_settings, "database_url", None) if app_settings else None
    if db_url and db_url.startswith("postgresql"):
        return db_url, False
    return None, False


def _resolve_relay_engine(
    app: FastAPI,
    session_target: RLSSessionFactory,
    relay_dsn: str,
    *,
    uses_dedicated_relay: bool,
) -> AsyncEngine | None:
    """Return dedicated or shared AsyncEngine for in-process OutboxRelay."""
    if uses_dedicated_relay:
        try:
            owned_relay_engine = create_async_engine(
                relay_dsn,
                pool_size=3,
                max_overflow=2,
            )
            app.state.relay_engine = owned_relay_engine
        except Exception as exc:
            err_msg = sanitize_relay_error(f"{type(exc).__name__}: {exc}")
            app.state.outbox_relay_error = err_msg
            logger.exception("In-process OutboxRelay engine creation failed: %s", err_msg)
            return None
        return owned_relay_engine
    return getattr(app.state, "engine", None) or getattr(session_target, "_engine", None)


def _start_outbox_relay(
    app: FastAPI, session_target: RLSSessionFactory | None
) -> tuple[asyncio.Task[None] | None, asyncio.Event]:
    """Start in-process OutboxRelay only when not using external Valkey relay topology."""
    relay_stop_event = asyncio.Event()
    app_settings = getattr(app.state, "settings", None)
    if _resolve_valkey_url(app_settings):
        logger.info("External Valkey realtime broker configured; skipping in-process OutboxRelay")
        return None, relay_stop_event

    relay_dsn, uses_dedicated_relay = _resolve_relay_database_url(app_settings)
    broker = getattr(app.state, "broker", None)

    if not (
        relay_dsn
        and relay_dsn.startswith("postgresql")
        and broker is not None
        and session_target is not None
    ):
        return None, relay_stop_event

    engine = _resolve_relay_engine(
        app, session_target, relay_dsn, uses_dedicated_relay=uses_dedicated_relay
    )
    if engine is None:
        return None, relay_stop_event

    try:
        app.state.outbox_relay_error = None
        relay = OutboxRelay(engine=engine, listen_dsn=relay_dsn, broker=broker)
        app.state.outbox_relay = relay

        async def _run_relay_safely() -> None:
            try:
                await relay.run_until_stopped(relay_stop_event)
            except asyncio.CancelledError:
                raise
            except Exception as exc:
                err_msg = sanitize_relay_error(f"{type(exc).__name__}: {exc}")
                app.state.outbox_relay_error = err_msg
                logger.exception("In-process OutboxRelay worker stopped: %s", err_msg)

        task = asyncio.create_task(_run_relay_safely())
        app.state.outbox_relay_task = task
    except Exception as exc:
        err_msg = sanitize_relay_error(f"{type(exc).__name__}: {exc}")
        app.state.outbox_relay_error = err_msg
        logger.exception("In-process OutboxRelay startup failed: %s", err_msg)
        return None, relay_stop_event
    else:
        return task, relay_stop_event


async def _seed_achievement_catalog_on_startup(session_target: object) -> None:
    """Idempotently upsert all 76 Meatloaf achievement definitions in PostgreSQL."""
    engine = getattr(session_target, "_engine", None)
    if not isinstance(engine, AsyncEngine):
        return

    migrator_url = os.environ.get("KANBAN_MIGRATOR_DATABASE_URL")
    if migrator_url:
        seeded = await seed_achievement_definitions_from_url(migrator_url)
        logger.info("Seeded %d Meatloaf achievement definitions via migrator URL", seeded)
        return

    async with AsyncSession(engine) as session:
        seeded = await seed_achievement_definitions(session)
        await session.commit()
        logger.info("Seeded %d Meatloaf achievement definitions on startup", seeded)


async def _run_startup_checks(app: FastAPI, session_target: object | None) -> None:
    agent_runtime_sf = getattr(app.state, "agent_runtime_session_factory", None)
    if type(RLSSessionFactory) is type and isinstance(agent_runtime_sf, RLSSessionFactory):
        await agent_runtime_sf.verify_non_bypass_role()
        rt_engine = getattr(agent_runtime_sf, "engine", None) or getattr(
            agent_runtime_sf, "_engine", None
        )
        if rt_engine is not None:
            async with rt_engine.connect() as rt_conn:
                cur_user = (await rt_conn.execute(text("SELECT current_user"))).scalar_one()
                if str(cur_user) != "kanban_agent_runtime":
                    msg = (
                        f"agent_runtime_engine connected as {str(cur_user)!r}; "
                        "must connect strictly as 'kanban_agent_runtime'"
                    )
                    raise RLSRoleViolationError(msg)
    if session_target is None:
        return
    if type(RLSSessionFactory) is type and isinstance(session_target, RLSSessionFactory):
        await session_target.verify_non_bypass_role()
    try:
        await verify_schema_head(session_target)  # type: ignore[arg-type]
    except Exception:
        logger.debug("Startup schema-head check skipped or failed", exc_info=True)
    try:
        await _seed_achievement_catalog_on_startup(session_target)
    except Exception:
        logger.debug("Startup Meatloaf achievement catalog seed skipped or failed", exc_info=True)
    try:
        key_material = getattr(app.state, "key_material", None)
        app_settings = getattr(app.state, "settings", None)
        await mint_setup_token_if_uninitialized(
            session_target,  # type: ignore[arg-type]
            key_material=key_material,
            settings=app_settings,
        )
    except Exception:
        logger.debug("First-boot setup token check bypassed or failed", exc_info=True)


async def _start_gate_worker_if_enabled(
    app: FastAPI,
    *,
    should_run: bool,
    session_target: object | None,
) -> tuple[asyncio.Task[None] | None, asyncio.Event | None]:
    if not (should_run and session_target is not None):
        return None, None
    try:
        gate_runner_mod = importlib.import_module("agent.gates.runner")
        start_gate_worker = getattr(gate_runner_mod, "start_gate_worker", None)
        if start_gate_worker is not None:
            return await start_gate_worker(app, session_target)  # type: ignore[no-any-return]
    except Exception:
        logger.debug("Gate worker runner startup skipped or failed", exc_info=True)
    return None, None


async def _stop_background_task(
    task: asyncio.Task[None] | None, stop_event: asyncio.Event | None
) -> None:
    if task is None:
        return
    if stop_event is not None:
        stop_event.set()
    task.cancel()
    with contextlib.suppress(asyncio.CancelledError, Exception):
        await task


async def _warmup_origin_policy_cache(app: FastAPI) -> None:
    """Best-effort initial hydration of the live WebAuthn origin policy & decoy salt cache.

    Under p6_69, ``kb_auth.system_settings_get()`` redacts ``fake_env_decoy_salt`` to ``''``
    for non-admin / AAL1 ``kanban_app`` sessions. When a privileged bootstrap DSN
    (``KANBAN_MIGRATOR_DATABASE_URL``) is present at startup, hydrate through a short-lived
    privileged session first so cold boot recovers the persisted 64-hex decoy salt; then
    fall back to ``app.state.session_factory`` (``kanban_app``, ``aal_level=1``) while
    preserving any cached persisted salt.
    """
    app_settings = getattr(app.state, "settings", None)
    from kanban.auth.origin_policy import load_origin_policy_snapshot  # noqa: PLC0415

    migrator_url = os.environ.get("KANBAN_MIGRATOR_DATABASE_URL", "").strip()
    if migrator_url.startswith("postgresql"):
        boot_engine: AsyncEngine | None = None
        try:
            boot_engine = create_async_engine(migrator_url, pool_size=1, max_overflow=0)
            async with AsyncSession(boot_engine) as boot_session:
                snap = await load_origin_policy_snapshot(
                    boot_session,
                    app_settings,
                    force_refresh=True,
                )
            if snap.persisted:
                return
        except Exception:
            logger.debug(
                "Privileged origin policy cache warmup skipped; falling back to app session",
                exc_info=True,
            )
        finally:
            if boot_engine is not None:
                with contextlib.suppress(Exception):
                    await boot_engine.dispose()

    session_target = getattr(app.state, "session_factory", None)
    if session_target is None:
        return
    from database.session import RLSContext  # noqa: PLC0415

    try:
        async with session_target.session(
            RLSContext(
                principal_id=uuid.UUID(int=0),
                workspace_id=uuid.UUID(int=0),
                token_scopes=("auth",),
                aal_level=1,
            )
        ) as warmup_session:
            await load_origin_policy_snapshot(
                warmup_session,
                app_settings,
                force_refresh=True,
            )
    except Exception:
        logger.debug("Initial origin policy cache warmup skipped", exc_info=True)


def _ensure_rate_limiter(app: FastAPI) -> object | None:
    """Create and attach a default rate limiter to app.state if not already supplied."""
    if getattr(app.state, "rate_limiter", None) is not None:
        return None
    from kanban.security.ratelimit.decorator import build_rate_limiter  # noqa: PLC0415

    sf = getattr(app.state, "session_factory", None)
    sf_engine = (
        getattr(sf, "engine", None) or getattr(sf, "_engine", None) if sf is not None else None
    )
    shared_engine = getattr(app.state, "engine", None) or sf_engine
    owned_rate_limiter = build_rate_limiter(
        getattr(app.state, "settings", None),
        engine=shared_engine,
    )
    app.state.rate_limiter = owned_rate_limiter
    return owned_rate_limiter


def _start_fake_env_generator_thread(app: FastAPI) -> None:
    """Spawn non-blocking daemon thread populating ``app.state.fake_env_payload``."""
    decoy_snapshot = get_origin_policy_snapshot(getattr(app.state, "settings", None))
    decoy_salt = decoy_snapshot.fake_env_decoy_salt if decoy_snapshot.persisted else ""
    if decoy_snapshot.persisted:
        app.state.fake_env_decoy_enabled = decoy_snapshot.fake_env_decoy_enabled

    def _populate_fake_env_payload() -> None:
        try:
            payload = generate_fake_env_payload(decoy_salt)
            if getattr(app.state, "fake_env_payload", None) is None:
                app.state.fake_env_payload = payload
        except Exception:
            logger.debug("Background fake /.env decoy generation skipped", exc_info=True)

    threading.Thread(
        target=_populate_fake_env_payload,
        daemon=True,
        name="fake-env-generator",
    ).start()


def _mount_fake_env_decoy_route(app: FastAPI) -> None:
    """Mount optional synthetic /.env decoy endpoint ahead of SPA static catch-all."""

    @app.api_route("/.env", methods=["GET", "HEAD"], include_in_schema=False)
    async def fake_env_decoy_endpoint(request: Request) -> Response:
        limiter = getattr(request.app.state, "fake_env_rate_limiter", None)
        if not isinstance(limiter, _FakeEnvSlidingWindowLimiter):
            limiter = _FakeEnvSlidingWindowLimiter()
            request.app.state.fake_env_rate_limiter = limiter

        app_settings = getattr(request.app.state, "settings", None)
        trusted_proxies = getattr(app_settings, "trusted_proxies", None)
        client_ip = resolve_client_ip(request.scope, trusted_proxies=trusted_proxies)
        allowed, retry_after = limiter.check(client_ip)
        req_id = get_request_id()
        ua = sanitize_log_text((request.headers.get("user-agent") or "")[:128])
        if not allowed:
            if limiter.should_log_rate_limited(client_ip):
                logger.warning(
                    "Scanner probe to /.env rate-limited [req=%s] ip=%s method=%s ua=%s",
                    req_id,
                    client_ip,
                    request.method,
                    ua or "-",
                )
            raise ProblemException(
                code="RATE_LIMITED",
                status=429,
                title="Rate Limit Exceeded",
                detail="Rate limit exceeded for /.env",
                headers={"Retry-After": str(retry_after), "Cache-Control": "no-store"},
            )

        enabled = bool(getattr(request.app.state, "fake_env_decoy_enabled", False))
        payload = getattr(request.app.state, "fake_env_payload", None)
        logger.warning(
            "Scanner probe to /.env [req=%s] ip=%s method=%s decoy_enabled=%s ua=%s",
            req_id,
            client_ip,
            request.method,
            enabled,
            ua or "-",
        )
        if not enabled or payload is None:
            return PlainTextResponse("Not Found", status_code=404)

        payload_bytes = payload.encode("utf-8") if isinstance(payload, str) else bytes(payload)
        headers = {
            "Content-Length": str(len(payload_bytes)),
            "Cache-Control": "no-store",
            "X-Robots-Tag": "noindex, nofollow",
            "X-Content-Type-Options": "nosniff",
        }
        return Response(
            content=b"" if request.method == "HEAD" else payload_bytes,
            status_code=200,
            media_type="text/plain; charset=utf-8",
            headers=headers,
        )


async def _dispose_lifespan_resources(
    app: FastAPI,
    *,
    owned_engine: AsyncEngine | None,
    owned_rate_limiter: object | None,
) -> None:
    """Close owned stream, rate-limiter, and database engine resources on shutdown."""
    owned_valkey_client = getattr(app.state, "valkey_stream_client", None)
    if owned_valkey_client is not None:
        app.state.valkey_stream_client = None
        with contextlib.suppress(Exception):
            await owned_valkey_client.close()
    close_rl = getattr(owned_rate_limiter, "close", None)
    if callable(close_rl):
        with contextlib.suppress(Exception):
            await close_rl()
    if owned_engine is not None:
        await owned_engine.dispose()
    owned_relay_engine = getattr(app.state, "relay_engine", None)
    if owned_relay_engine is not None:
        app.state.relay_engine = None
        await owned_relay_engine.dispose()
    owned_agent_runtime_engine = getattr(app.state, "_owned_agent_runtime_engine", None)
    if owned_agent_runtime_engine is not None:
        app.state._owned_agent_runtime_engine = None  # noqa: SLF001
        app.state.agent_runtime_engine = None
        app.state.agent_runtime_session_factory = None
        await owned_agent_runtime_engine.dispose()


@asynccontextmanager
async def lifespan(app: FastAPI) -> AsyncIterator[None]:
    """Manage application lifespan, starting background workers and draining on shutdown."""
    scheduler = JobScheduler(jobs_registry)
    app.state.job_scheduler = scheduler
    app.state.job_registry = jobs_registry

    owned_engine = _bootstrap_runtime_state(app)
    await _warmup_origin_policy_cache(app)
    owned_rate_limiter = _ensure_rate_limiter(app)
    run_startup_storage_audit(app)
    session_target = getattr(app.state, "session_factory", None)
    should_run = getattr(app.state, "enable_background_jobs", False)

    hub = getattr(app.state, "realtime_hub", None)
    if hub is not None:
        await hub.start()

    await _run_startup_checks(app, session_target)

    if should_run and session_target is not None:
        await scheduler.start(session_target)

    gate_runner_task, gate_runner_stop_event = await _start_gate_worker_if_enabled(
        app, should_run=should_run, session_target=session_target
    )
    relay_task, relay_stop_event = _start_outbox_relay(app, session_target)
    evaluator_worker = AchievementEvaluatorWorker()
    app.state.achievement_evaluator_worker = evaluator_worker
    if should_run and session_target is not None:
        evaluator_worker.start(session_target)

    _start_fake_env_generator_thread(app)

    try:
        yield
    finally:
        await evaluator_worker.stop()
        await _stop_background_task(gate_runner_task, gate_runner_stop_event)
        await _stop_background_task(relay_task, relay_stop_event)
        if should_run and session_target is not None:
            await scheduler.stop()
        hub = getattr(app.state, "realtime_hub", None)
        if hub is not None:
            await hub.drain(timeout_seconds=3.0)
        await _dispose_lifespan_resources(
            app,
            owned_engine=owned_engine,
            owned_rate_limiter=owned_rate_limiter,
        )


def create_internal_app(owner_app: FastAPI | None = None) -> FastAPI:
    """Create isolated internal ASGI FastAPI application for service-to-service MCP routes."""
    internal_app = FastAPI(
        title="👍kanban Internal Service API",
        version=PLATFORM_VERSION,
        docs_url=None,
        redoc_url=None,
        openapi_url=None,
    )
    if owner_app is not None:
        internal_app.state = owner_app.state
        owner_app.state.internal_app = internal_app
    else:
        internal_app.state.settings = Settings()
        internal_app.state.session_factory = None

    internal_app.add_exception_handler(ProblemException, problem_exception_handler)  # type: ignore[arg-type]
    internal_app.add_exception_handler(RequestValidationError, validation_exception_handler)  # type: ignore[arg-type]
    internal_app.add_exception_handler(StarletteHTTPException, starlette_http_exception_handler)  # type: ignore[arg-type]
    internal_app.add_exception_handler(Exception, unhandled_exception_handler)

    internal_app.include_router(mcp_introspect_router)
    internal_app.include_router(mcp_ephemeral_router)

    # Starlette add_middleware is LIFO: add RequestIdMiddleware after JsonLimitsMiddleware
    # so RequestIdMiddleware wraps outside and stamps X-Request-ID on early 400/413/422 responses.
    internal_app.add_middleware(JsonLimitsMiddleware)
    internal_app.add_middleware(RequestIdMiddleware)

    return internal_app


def _build_internal_and_api_dispatcher(
    public_app: FastAPI, target_internal_app: FastAPI
) -> ASGIApp:
    """Create composite ASGI dispatcher forwarding /internal/* to internal_app and /api/* to app."""

    class _InternalAndApiDispatcher:
        def __init__(self, pub: FastAPI, internal: FastAPI) -> None:
            self._public_app = pub
            self._internal_app = internal

        async def __call__(self, scope: Scope, receive: Receive, send: Send) -> None:
            if scope["type"] == "http":
                path = scope.get("path", "")
                if path == "/internal" or path.startswith("/internal/"):
                    await self._internal_app(scope, receive, send)
                    return
            await self._public_app(scope, receive, send)

    return _InternalAndApiDispatcher(public_app, target_internal_app)


def _mount_mcp_surfaces(  # noqa: C901
    app: FastAPI, mcp_settings: McpSettings | None = None
) -> None:
    """Mount live MCP surfaces and RFC 9728 protected-resource metadata endpoints."""
    internal_app: FastAPI = getattr(app.state, "internal_app", None) or create_internal_app(app)
    dispatcher = _build_internal_and_api_dispatcher(app, internal_app)
    app.state.internal_dispatcher = dispatcher

    mcp_app = getattr(app.state, "mcp_app", None)
    if mcp_app is None:
        try:
            mcp_app_mod = importlib.import_module("mcp.app")
            mcp_settings_mod = importlib.import_module("mcp.settings")
            create_mcp_app = mcp_app_mod.create_mcp_app
            mcp_settings_cls = mcp_settings_mod.McpSettings

            active_settings = (
                mcp_settings
                if mcp_settings is not None
                else mcp_settings_cls(mode="standalone_inprocess", auth_enabled=True)
            )
            mcp_app = create_mcp_app(active_settings, kanban_app=dispatcher)
            app.state.mcp_app = mcp_app
        except Exception:
            logger.debug("Automatic live MCP application mounting skipped", exc_info=True)
            return

    class _McpProxyApp:
        """ASGI proxy forwarding requests to the live MCP Starlette application."""

        def __init__(self, owner_app: FastAPI, default_target: ASGIApp) -> None:
            self._owner_app = owner_app
            self._default_target = default_target

        async def __call__(self, scope: Scope, receive: Receive, send: Send) -> None:
            target = getattr(self._owner_app.state, "mcp_app", None) or self._default_target
            if scope["type"] == "http":
                scope_copy = dict(scope)
                path = scope.get("path", "")
                root_path = scope.get("root_path", "")
                if root_path and not path.startswith(root_path):
                    path = root_path + path
                scope_copy["path"] = path.rstrip("/") if path.startswith("/mcp/") else path
                scope_copy["root_path"] = ""
                await target(scope_copy, receive, send)
            else:
                await target(scope, receive, send)

    from starlette.routing import BaseRoute, Match  # noqa: PLC0415

    class _ExactPathAsgiRoute(BaseRoute):
        """Exact-path ASGI route so POST /mcp never falls through to SPA 405."""

        def __init__(self, exact_path: str, target_app: ASGIApp) -> None:
            self.path = exact_path
            self.app = target_app
            self.name = None
            self.include_in_schema = False

        def matches(self, scope: Scope) -> tuple[Match, Scope]:
            if scope["type"] == "http" and scope.get("path") == self.path:
                return Match.FULL, {}
            return Match.NONE, {}

        async def handle(self, scope: Scope, receive: Receive, send: Send) -> None:
            await self.app(scope, receive, send)

    proxy = _McpProxyApp(app, mcp_app)
    app.mount("/.well-known/oauth-protected-resource", proxy)
    app.router.routes.append(_ExactPathAsgiRoute("/mcp", proxy))
    app.mount("/mcp", proxy)


def _mount_sparkle_router(app: FastAPI) -> None:
    """Mount the agent Sparkle FIM completion router if available."""
    try:
        sparkle_mod = importlib.import_module("agent.sparkle.router")
        sparkle_router = getattr(sparkle_mod, "router", None)
        if sparkle_router is not None and not any(
            getattr(route, "path", "").startswith("/api/v1/sparkle") for route in app.routes
        ):
            app.include_router(sparkle_router)
    except Exception:
        logger.debug("Automatic live sparkle router mounting skipped", exc_info=True)


def _setup_custom_openapi(app: FastAPI) -> None:
    """Register custom OpenAPI enricher for security schemes, 401/412/429 problem schemas."""
    setup_custom_openapi(app)


def _probe_remote_sandbox_reachable(endpoint: object, *, timeout_s: float = 0.25) -> bool:
    """Return True only when the configured remote Tier B sandbox endpoint accepts connections."""
    import socket  # noqa: PLC0415

    kind = getattr(endpoint, "kind", None)
    try:
        if kind == "unix":
            sock_path = getattr(endpoint, "path", None)
            if not isinstance(sock_path, str) or not sock_path:
                return False
            with socket.socket(socket.AF_UNIX, socket.SOCK_STREAM) as sock:
                sock.settimeout(timeout_s)
                sock.connect(sock_path)
            return True
        if kind == "tcp":
            host = getattr(endpoint, "host", None)
            port = getattr(endpoint, "port", None)
            if not isinstance(host, str) or not isinstance(port, int):
                return False
            with socket.create_connection((host, port), timeout=timeout_s):
                return True
    except (OSError, RuntimeError):
        return False
    return False


def _wire_remote_tier_b_runner(app: FastAPI) -> None:
    """Route Tier B to the isolated sandbox worker when KANBAN_SANDBOX_ADDR is set (KAN-868).

    The remote runner fails closed with 503 SANDBOX_UNAVAILABLE; there is zero local fallback.
    ``tier_b_sandbox_available`` reflects actual endpoint reachability so default Compose
    without ``--profile sandbox`` accurately reports Tier B unavailable.
    """
    remote_runner = RemoteSandboxTierBRunner.from_env()
    if remote_runner is not None:
        app.state.tier_b_runner = remote_runner
        reachable = _probe_remote_sandbox_reachable(remote_runner.endpoint)
        app.state.tier_b_sandbox_available = reachable
        if not reachable:
            logger.warning(
                "Remote Tier B sandbox endpoint (%s) is unreachable; "
                "tier_b_sandbox_available=False",
                remote_runner.endpoint.kind,
            )


class _ApiOauthRobotsTagMiddleware:
    """ASGI middleware stamping X-Robots-Tag: noindex, nofollow on /api/* and /oauth/*."""

    def __init__(self, app: ASGIApp) -> None:
        self.app = app

    async def __call__(self, scope: Scope, receive: Receive, send: Send) -> None:
        if scope["type"] != "http":
            await self.app(scope, receive, send)
            return

        path = str(scope.get("path", ""))
        needs_robots_tag = path in ("/api", "/oauth", "/openapi.json") or path.startswith(
            ("/api/", "/oauth/")
        )
        if not needs_robots_tag:
            await self.app(scope, receive, send)
            return

        async def send_wrapper(message: Message) -> None:
            if message["type"] == "http.response.start":
                headers = list(message.get("headers", []))
                if not any(name.lower() == b"x-robots-tag" for name, _ in headers):
                    headers.append((b"x-robots-tag", _API_OAUTH_ROBOTS_TAG))
                    message["headers"] = headers
            await send(message)

        await self.app(scope, receive, send_wrapper)


def create_app(  # noqa: PLR0915
    settings: Settings | None = None,
    mcp_settings: McpSettings | None = None,
) -> FastAPI:
    """Create and configure the canonical Kanban ASGI FastAPI application."""
    configure_logging()
    if settings is None:
        settings = Settings()

    app = FastAPI(
        title="👍kanban API",
        version=PLATFORM_VERSION,
        docs_url=None,
        redoc_url=None,
        openapi_url=None,
        redirect_slashes=False,
        lifespan=lifespan,
    )

    # Initialize default state dependencies
    app.state.settings = settings
    app.state.principal_resolver = DenyAllResolver()
    app.state.identity_resolver = DatabaseIdentityResolver()
    app.state.session_factory = None
    app.state.agent_runtime_engine = None
    app.state.agent_runtime_session_factory = None
    app.state.session_service = None
    app.state.broker = None
    app.state.realtime_hub = None
    app.state.tier_b_runner = TierBNsjailRunner()
    standalone_status = get_standalone_status(settings=settings)
    app.state.tier_b_sandbox_available = bool(
        standalone_status.get("tier_b_sandbox_available", True)
    )
    _wire_remote_tier_b_runner(app)
    app.state.fake_env_payload = None
    app.state.fake_env_decoy_enabled = False
    app.state.fake_env_rate_limiter = _FakeEnvSlidingWindowLimiter()

    # Register RFC 7807 problem exception handlers
    app.add_exception_handler(ProblemException, problem_exception_handler)  # type: ignore[arg-type]
    app.add_exception_handler(RequestValidationError, validation_exception_handler)  # type: ignore[arg-type]
    app.add_exception_handler(StarletteHTTPException, starlette_http_exception_handler)  # type: ignore[arg-type]
    app.add_exception_handler(Exception, unhandled_exception_handler)

    @app.exception_handler(OAuth2Error)
    async def oauth2_error_handler(request: Request, exc: OAuth2Error) -> JSONResponse:
        from kanban.api.request_id import get_log_user, get_request_id  # noqa: PLC0415

        req_id = get_request_id()
        actor = get_log_user()
        logger.warning(
            "OAuth2Error [%s / %d] on %s %s: %s",
            sanitize_log_text(exc.error),
            exc.status_code,
            request.method,
            sanitize_log_text(str(request.url.path)),
            sanitize_log_text(exc.description),
            extra={"request_id": req_id, "log_user": actor, "status_code": exc.status_code},
        )
        resp_headers = dict(exc.headers or {})
        unauthorized_status = 401
        if exc.status_code == unauthorized_status and exc.error == "invalid_client":
            resp_headers.setdefault("WWW-Authenticate", 'Basic realm="kanban-oauth"')
        return JSONResponse(
            {"error": exc.error, "error_description": exc.description},
            status_code=exc.status_code,
            headers=resp_headers,
        )

    # Mount canonical /api/v1 router tree and isolated internal app
    app.include_router(build_v1_router(), prefix="/api/v1")
    app.include_router(oauth_root_router)
    create_internal_app(app)

    # Register activity listeners for notifications and realtime domain outbox
    register_notifications_listener()
    register_realtime_outbox_listener()

    # Mount OpenAPI redirect, web manifest, and interactive API documentation routes
    _mount_api_docs_and_manifest(app)

    # Mount agent sparkle FIM completion router if available
    _mount_sparkle_router(app)

    # Fallback API and /internal routers returning 404 on the public application surface
    api_router = APIRouter(prefix="/api")

    @api_router.api_route(
        "/{full_path:path}",
        methods=["GET", "POST", "PUT", "DELETE", "PATCH", "HEAD", "OPTIONS"],
        include_in_schema=False,
    )
    async def api_not_found(full_path: str) -> JSONResponse:
        del full_path
        return JSONResponse(
            status_code=404,
            content={
                "type": "about:blank",
                "title": "Not Found",
                "status": 404,
            },
            media_type="application/problem+json",
        )

    app.include_router(api_router)

    internal_router = APIRouter(prefix="/internal")

    @internal_router.api_route(
        "",
        methods=["GET", "POST", "PUT", "DELETE", "PATCH", "HEAD", "OPTIONS"],
        include_in_schema=False,
    )
    @internal_router.api_route(
        "/{full_path:path}",
        methods=["GET", "POST", "PUT", "DELETE", "PATCH", "HEAD", "OPTIONS"],
        include_in_schema=False,
    )
    async def internal_not_found(full_path: str = "") -> JSONResponse:
        del full_path
        return JSONResponse(
            status_code=404,
            content={
                "type": "about:blank",
                "title": "Not Found",
                "status": 404,
            },
            media_type="application/problem+json",
        )

    app.include_router(internal_router)

    # Authenticated WebSocket realtime endpoint (/ws, /api/v1/ws)
    @app.websocket("/api/v1/ws")
    @app.websocket("/ws")
    async def ws_endpoint(websocket: WebSocket) -> None:
        await handle_ws_connection(websocket)

    # Authenticated Server-Sent Events endpoint (/sse)
    @app.get("/sse", include_in_schema=False)
    async def sse_endpoint(request: Request) -> Response:
        return await handle_sse_endpoint(request)

    # RFC 9728 Protected-Resource Metadata
    @app.api_route(
        "/.well-known/oauth-protected-resource",
        methods=["GET", "OPTIONS"],
        include_in_schema=False,
    )
    @app.api_route(
        "/.well-known/oauth-protected-resource/{subpath:path}",
        methods=["GET", "OPTIONS"],
        include_in_schema=False,
    )
    async def oauth_protected_resource_endpoint(
        request: Request, subpath: str | None = None
    ) -> Response:
        del subpath
        mcp_meta = importlib.import_module("mcp.metadata")
        resp: Response = await mcp_meta.protected_resource_metadata_endpoint(request)
        return resp

    # Serve favicon.ico with 200 OK and Cache-Control
    @app.get("/favicon.ico", include_in_schema=False)
    async def favicon_endpoint() -> Response:
        return Response(
            content=_FAVICON_SVG.encode("utf-8"),
            media_type="image/svg+xml",
            headers={"Cache-Control": "public, max-age=86400"},
        )

    # Mount live MCP surfaces and RFC 9728 metadata endpoints
    _mount_mcp_surfaces(app, mcp_settings)

    # Mount /llms.txt, /llms-setup.txt, /llms-setup/*, /llms-full.txt, and /llms-skills routes
    from kanban.ops.llms_txt import mount_llms_routes  # noqa: PLC0415

    mount_llms_routes(app)

    # Mount /.well-known/security.txt RFC 9116 disclosure route (KAN-841)
    from kanban.ops.security_txt import mount_security_txt_route  # noqa: PLC0415

    mount_security_txt_route(app)

    # Optional synthetic /.env decoy endpoint (disabled by default; KAN-866)
    _mount_fake_env_decoy_route(app)

    # SPA Static assets mounted at root
    app.mount("/", PrecompressedSPAStaticApp(dist_dir=settings.web_dist))

    # Add CSRF protection middleware for unsafe API methods
    app.add_middleware(CsrfMiddleware)

    # Add script recursion depth guard middleware
    app.add_middleware(ScriptDepthGuardMiddleware)

    # Add global JSON size, depth, and surrogate guard middleware
    app.add_middleware(JsonLimitsMiddleware)

    # Starlette add_middleware is LIFO: add RequestIdMiddleware after JsonLimitsMiddleware
    # so it wraps outside and stamps X-Request-ID on early 400/413/422 responses and all routes.
    app.add_middleware(RequestIdMiddleware)

    # Stamp X-Robots-Tag: noindex, nofollow on /api/* and /oauth/* endpoints
    app.add_middleware(_ApiOauthRobotsTagMiddleware)

    # Add security headers and host protection middleware
    app.add_middleware(SecurityHeadersMiddleware, settings=settings)

    # Setup OpenAPI enricher for security schemes, problem schemas, and bundle hashes
    _setup_custom_openapi(app)

    return app
