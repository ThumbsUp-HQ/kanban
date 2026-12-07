# Copyright 2026 Kanban Platform Contributors
# Apache-2.0 License. See LICENSE for details.
"""Regression & security boundary tests for KAN-725 / SEC-PERIM-002 (CWE-400)."""

from __future__ import annotations

import asyncio
import binascii
import contextlib
import datetime as dt
import ipaddress
import math
import ssl
from pathlib import Path
from typing import TYPE_CHECKING
from unittest.mock import MagicMock, patch

import pytest
from cryptography import x509
from cryptography.hazmat.primitives import hashes, serialization
from cryptography.hazmat.primitives.asymmetric import rsa
from cryptography.x509.oid import NameOID
from fastapi import Depends, FastAPI
from httpx import ASGITransport, AsyncClient
from sqlalchemy.ext.asyncio import create_async_engine

if TYPE_CHECKING:
    from sqlalchemy.ext.asyncio import AsyncEngine

from kanban.api.problems import ProblemException, problem_exception_handler
from kanban.app import lifespan
from kanban.security.ratelimit.base import RateLimitPolicy, make_key
from kanban.security.ratelimit.decorator import build_rate_limiter, rate_limited
from kanban.security.ratelimit.pg import PgRateLimiter
from kanban.security.ratelimit.valkey import (
    AsyncRespValkeyClient,
    ValkeyClientError,
    ValkeyRateLimiter,
    ValkeyResponseError,
    build_valkey_client,
    valkey_hash_slot,
)
from kanban.settings import Settings
from kanban.tests.security.fakes import FakeValkey


def _compute_redis_crc16(key: str) -> int:
    """Compute reference Redis/Valkey CRC16-CCITT cluster hash slot."""
    s = key.find("{")
    if s != -1:
        e = key.find("}", s + 1)
        if e != -1 and e != s + 1:
            key = key[s + 1 : e]
    return binascii.crc_hqx(key.encode("utf-8"), 0) % 16384


def _write_self_signed_cert(cert_dir: Path) -> tuple[Path, Path]:
    """Generate a throwaway localhost TLS cert/key pair inside tmp_path for testing."""
    private_key = rsa.generate_private_key(public_exponent=65537, key_size=2048)
    subject = issuer = x509.Name([x509.NameAttribute(NameOID.COMMON_NAME, "127.0.0.1")])
    now = dt.datetime.now(dt.UTC)
    cert = (
        x509.CertificateBuilder()
        .subject_name(subject)
        .issuer_name(issuer)
        .public_key(private_key.public_key())
        .serial_number(x509.random_serial_number())
        .not_valid_before(now - dt.timedelta(minutes=5))
        .not_valid_after(now + dt.timedelta(hours=1))
        .add_extension(
            x509.SubjectAlternativeName([x509.IPAddress(ipaddress.ip_address("127.0.0.1"))]),
            critical=False,
        )
        .sign(private_key, hashes.SHA256())
    )
    cert_path = cert_dir / "valkey.crt"
    key_path = cert_dir / "valkey.key"
    cert_path.write_bytes(cert.public_bytes(serialization.Encoding.PEM))
    key_path.write_bytes(
        private_key.private_bytes(
            encoding=serialization.Encoding.PEM,
            format=serialization.PrivateFormat.TraditionalOpenSSL,
            encryption_algorithm=serialization.NoEncryption(),
        )
    )
    return cert_path, key_path


class _MiniRespValkeyServer:
    """In-process async RESP2 server enforcing Cluster hash slots, AUTH, SELECT, and EVAL."""

    def __init__(
        self,
        *,
        expected_auth: tuple[str, ...] | None = None,
        ssl_context: ssl.SSLContext | None = None,
    ) -> None:
        self.expected_auth = expected_auth
        self.ssl_context = ssl_context
        self.server: asyncio.AbstractServer | None = None
        self.port: int = 0
        self.eval_calls: list[tuple[str, list[str], list[str]]] = []
        self.auth_calls: list[tuple[str, ...]] = []
        self.selected_dbs: list[int] = []
        self.counts: dict[int, dict[str, int]] = {}
        self.drop_next_eval = False
        self.raw_override: bytes | None = None

    async def start(self) -> int:
        self.server = await asyncio.start_server(
            self._handle_client,
            host="127.0.0.1",
            port=0,
            ssl=self.ssl_context,
        )
        sockets = self.server.sockets
        assert sockets
        self.port = int(sockets[0].getsockname()[1])
        return self.port

    async def stop(self) -> None:
        if self.server is not None:
            self.server.close()
            await self.server.wait_closed()
            self.server = None

    @staticmethod
    async def _read_command(reader: asyncio.StreamReader) -> list[str] | None:
        header = await reader.readline()
        if not header:
            return None
        assert header.startswith(b"*")
        argc = int(header[1:-2].decode("ascii"))
        args: list[str] = []
        for _ in range(argc):
            bulk_hdr = await reader.readline()
            assert bulk_hdr.startswith(b"$")
            length = int(bulk_hdr[1:-2].decode("ascii"))
            data = await reader.readexactly(length)
            crlf = await reader.readexactly(2)
            assert crlf == b"\r\n"
            args.append(data.decode("utf-8"))
        return args

    def _execute_eval(self, cmd: list[str], current_db: int) -> bytes | None:
        if self.drop_next_eval:
            self.drop_next_eval = False
            return None

        script = cmd[1]
        numkeys = int(cmd[2])
        keys = cmd[3 : 3 + numkeys]
        argv = cmd[3 + numkeys :]
        self.eval_calls.append((script, keys, argv))

        slots = {_compute_redis_crc16(k) for k in keys}
        if len(slots) > 1:
            return b"-CROSSSLOT Keys in request don't hash to the same slot\r\n"

        db_map = self.counts.setdefault(current_db, {})
        if "DEL" in script and "INCR" not in script:
            for k in keys:
                db_map.pop(k, None)
            return b"*3\r\n:1\r\n:0\r\n:0\r\n"

        curr_key, prev_key = keys[0], keys[1]
        limit = int(argv[0])
        window_s = int(argv[1])
        now_sec = float(argv[2])
        window_idx = math.floor(now_sec / window_s)
        elapsed = now_sec - (window_idx * window_s)
        weight = max(0.0, min(1.0, (window_s - elapsed) / window_s))

        curr_count = db_map.get(curr_key, 0)
        prev_count = db_map.get(prev_key, 0)
        if math.floor((prev_count * weight) + curr_count) >= limit:
            retry_after = max(1, math.ceil(window_s - elapsed))
            return f"*3\r\n:0\r\n:0\r\n:{retry_after}\r\n".encode("ascii")

        curr_count += 1
        db_map[curr_key] = curr_count
        new_est = math.floor((prev_count * weight) + curr_count)
        rem = max(0, limit - new_est)
        return f"*3\r\n:1\r\n:{rem}\r\n:0\r\n".encode("ascii")

    def _dispatch_command(self, cmd: list[str], current_db: int) -> tuple[bytes | None, int]:
        if self.raw_override is not None:
            raw = self.raw_override
            self.raw_override = None
            return raw, current_db

        op = cmd[0].upper()
        reply: bytes | None
        if op == "PING":
            reply = b"+PONG\r\n"
        elif op == "AUTH":
            creds = tuple(cmd[1:])
            self.auth_calls.append(creds)
            bad_auth = self.expected_auth is not None and creds != self.expected_auth
            reply = b"-WRONGPASS invalid username-password pair\r\n" if bad_auth else b"+OK\r\n"
        elif op == "SELECT":
            current_db = int(cmd[1])
            self.selected_dbs.append(current_db)
            reply = b"+OK\r\n"
        elif op == "EVAL":
            reply = self._execute_eval(cmd, current_db)
        else:
            reply = f"-ERR unsupported command {op}\r\n".encode("ascii")
        return reply, current_db

    async def _handle_client(
        self, reader: asyncio.StreamReader, writer: asyncio.StreamWriter
    ) -> None:
        current_db = 0
        try:
            with contextlib.suppress(OSError, asyncio.IncompleteReadError, AssertionError):
                while True:
                    cmd = await self._read_command(reader)
                    if cmd is None:
                        break
                    resp, current_db = self._dispatch_command(cmd, current_db)
                    if resp is None:
                        writer.close()
                        break
                    writer.write(resp)
                    await writer.drain()
        finally:
            writer.close()
            with contextlib.suppress(Exception):
                await writer.wait_closed()


# ---------------------------------------------------------------------------
# Test 1: Authorized Happy-Path Non-Regression (Live RESP2 + Lifespan Singleton)
# ---------------------------------------------------------------------------


@pytest.mark.enable_socket
@pytest.mark.asyncio
async def test_sec_perim_002_happy_path_live_valkey_and_lifespan_singleton(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Authorized requests work end-to-end with concrete Valkey client and lifespan singleton."""
    server = _MiniRespValkeyServer(expected_auth=("ratelimit-user", "p@ss#123"))
    port = await server.start()
    try:
        monkeypatch.setenv("KANBAN_DEPLOYMENT_MODE", "production")
        monkeypatch.delenv("KANBAN_VALKEY_URL", raising=False)
        monkeypatch.delenv("KB_VALKEY_URL", raising=False)
        monkeypatch.setenv(
            "VALKEY_URL",
            f"valkey://ratelimit-user:p%40ss%23123@127.0.0.1:{port}/2",
        )

        app = FastAPI(lifespan=lifespan)
        app.add_exception_handler(ProblemException, problem_exception_handler)  # type: ignore[arg-type]
        app.state.settings = Settings(
            deployment_mode="production",
            database_url="",
            valkey_url=f"valkey://ratelimit-user:p%40ss%23123@127.0.0.1:{port}/2",
        )

        policy = RateLimitPolicy(name="sec_perim_happy", limit=3, window_seconds=60)
        dep = rate_limited(
            policy=policy,
            key_func=lambda _req: ["happy_principal"],
            session_hmac_key=b"h" * 32,
        )

        @app.get("/api/v1/happy-rl", dependencies=[Depends(dep)])
        async def happy_route() -> dict[str, str]:
            return {"ok": "yes"}

        async with lifespan(app):
            rl = app.state.rate_limiter
            assert isinstance(rl, ValkeyRateLimiter)
            assert isinstance(rl._client, AsyncRespValkeyClient)  # noqa: SLF001

            async with AsyncClient(
                transport=ASGITransport(app=app),
                base_url="https://kanban.example",
            ) as client:
                for _ in range(3):
                    resp = await client.get("/api/v1/happy-rl")
                    assert resp.status_code == 200
                denied = await client.get("/api/v1/happy-rl")
                assert denied.status_code == 429
                assert int(denied.headers["Retry-After"]) >= 1

            # Verify AUTH and DB 2 SELECT happened over the wire
            assert server.auth_calls == [("ratelimit-user", "p@ss#123")]
            assert server.selected_dbs == [2]

            # Reset clears buckets cleanly
            key = make_key(policy, "happy_principal", session_hmac_key=b"h" * 32)
            await rl.reset(policy, key)
            after_reset = await rl.hit(policy, key)
            assert after_reset.allowed is True
            assert after_reset.remaining == 2
    finally:
        await server.stop()


@pytest.mark.asyncio
async def test_sec_perim_002_lifespan_reuses_shared_pg_engine(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Standalone lifespan wires PgRateLimiter reusing pre-existing app.state.engine."""
    monkeypatch.setenv("KANBAN_DEPLOYMENT_MODE", "standalone")
    monkeypatch.delenv("VALKEY_URL", raising=False)
    monkeypatch.delenv("KANBAN_VALKEY_URL", raising=False)
    monkeypatch.delenv("KB_VALKEY_URL", raising=False)

    shared_engine = create_async_engine("postgresql+asyncpg://kanban_test@/postgres?host=/tmp")
    app = FastAPI(lifespan=lifespan)
    app.state.settings = Settings(deployment_mode="standalone", database_url="")
    app.state.engine = shared_engine

    try:
        async with lifespan(app):
            rl = app.state.rate_limiter
            assert isinstance(rl, PgRateLimiter)
            assert rl._engine is shared_engine  # noqa: SLF001
            assert rl._owns_engine is False  # noqa: SLF001
    finally:
        await shared_engine.dispose()


# ---------------------------------------------------------------------------
# Test 2: Exploit / Security Boundary Validation (CROSSSLOT, DoS, /tmp/kb-pgsock)
# ---------------------------------------------------------------------------


@pytest.mark.enable_socket
@pytest.mark.asyncio
async def test_sec_perim_002_cluster_hash_tags_and_no_503_deferred_dos(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Verify hash-tagged KEYS eliminate Cluster CROSSSLOT and production URL never 503-stub."""
    server = _MiniRespValkeyServer()
    port = await server.start()
    try:
        monkeypatch.setenv("KANBAN_DEPLOYMENT_MODE", "production")
        monkeypatch.setenv("VALKEY_URL", f"redis://127.0.0.1:{port}/0")

        limiter = build_rate_limiter()
        assert isinstance(limiter, ValkeyRateLimiter)
        policy = RateLimitPolicy(name="cluster_slot_pol", limit=5, window_seconds=60)
        key = make_key(policy, "cluster_subject", session_hmac_key=b"x" * 32)

        # Cross window boundary explicitly: window N and window N+1
        t_w1 = 1794480010.0
        t_w2 = 1794480070.0
        dec1 = await limiter.hit(policy, key, now=t_w1)
        dec2 = await limiter.hit(policy, key, now=t_w2)
        assert dec1.allowed is True
        assert dec2.allowed is True

        assert len(server.eval_calls) == 2
        for _script, keys, _argv in server.eval_calls:
            assert len(keys) == 2
            curr_k, prev_k = keys
            assert f"{{{policy.name}:{key.hex()}}}" in curr_k
            assert f"{{{policy.name}:{key.hex()}}}" in prev_k
            assert valkey_hash_slot(curr_k) == valkey_hash_slot(prev_k)

        await limiter.reset(policy, key, now=t_w2)
        reset_script, reset_keys, _ = server.eval_calls[-1]
        assert "DEL" in reset_script
        assert len(reset_keys) == 3
        assert len({valkey_hash_slot(k) for k in reset_keys}) == 1
        assert valkey_hash_slot("kb:rl:{}:{empty}") == _compute_redis_crc16("kb:rl:{}:{empty}")
        assert valkey_hash_slot("kb:rl:no_tag:123") == _compute_redis_crc16("kb:rl:no_tag:123")

        await limiter.close()
    finally:
        await server.stop()


def test_sec_perim_002_pg_kb_database_url_and_no_tmp_pgsock_in_production(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Verify KB_DATABASE_URL resolution and zero /tmp/kb-pgsock fallback in production."""
    pg_source = Path(
        "kanban/security/ratelimit/pg.py",
    ).read_text(encoding="utf-8")
    assert "/tmp/kb-pgsock" not in pg_source.replace(
        "implicit /tmp/kb-pgsock fallback is disabled", ""
    )

    monkeypatch.delenv("KANBAN_DATABASE_URL", raising=False)
    monkeypatch.delenv("DATABASE_URL", raising=False)
    monkeypatch.setenv("KB_DATABASE_URL", "postgresql+asyncpg://kb_user:pw@localhost/kb_db")
    monkeypatch.setenv("KANBAN_DEPLOYMENT_MODE", "production")

    limiter = PgRateLimiter()
    engine = limiter._get_engine()  # noqa: SLF001
    assert engine.url.database == "kb_db"
    assert engine.url.username == "kb_user"

    # Production without DB URL MUST fail closed even if KB_TEST_PGHOST is set
    monkeypatch.delenv("KB_DATABASE_URL", raising=False)
    monkeypatch.setenv("KB_TEST_PGHOST", "/tmp/custom-pg-sock")
    prod_limiter = PgRateLimiter()
    with pytest.raises(RuntimeError, match="implicit /tmp/kb-pgsock fallback is disabled"):
        prod_limiter._get_engine()  # noqa: SLF001

    # Standalone without KB_TEST_PGHOST also fails closed cleanly (no /tmp/kb-pgsock invention)
    monkeypatch.setenv("KANBAN_DEPLOYMENT_MODE", "standalone")
    monkeypatch.delenv("KB_TEST_PGHOST", raising=False)
    standalone_no_env = PgRateLimiter()
    with pytest.raises(RuntimeError, match="implicit /tmp/kb-pgsock fallback is disabled"):
        standalone_no_env._get_engine()  # noqa: SLF001

    # Standalone WITH explicit KB_TEST_PGHOST uses that explicit socket dir
    monkeypatch.setenv("KB_TEST_PGHOST", "/run/kanban-test-pg")
    standalone_with_sock = PgRateLimiter()
    sock_engine = standalone_with_sock._get_engine()  # noqa: SLF001
    assert sock_engine.url.query.get("host") == "/run/kanban-test-pg"


@pytest.mark.enable_socket
@pytest.mark.asyncio
async def test_sec_perim_002_unreachable_valkey_fail_closed_and_open() -> None:
    """Unreachable Valkey endpoint fails closed (503) or open (200) according to policy."""
    # Bind and close an ephemeral port so connection refuses immediately
    srv = await asyncio.start_server(lambda _r, _w: None, host="127.0.0.1", port=0)
    dead_port = int(srv.sockets[0].getsockname()[1])
    srv.close()
    await srv.wait_closed()

    closed_policy = RateLimitPolicy(
        name="vk_closed", limit=5, window_seconds=60, fail_mode="closed"
    )
    open_policy = RateLimitPolicy(name="vk_open", limit=5, window_seconds=60, fail_mode="open")
    limiter = ValkeyRateLimiter(
        build_valkey_client(f"valkey://127.0.0.1:{dead_port}", connect_timeout=0.3)
    )

    app = FastAPI()
    app.add_exception_handler(ProblemException, problem_exception_handler)  # type: ignore[arg-type]
    app.state.rate_limiter = limiter

    dep_closed = rate_limited(closed_policy, lambda _r: ["sub"], session_hmac_key=b"f" * 32)
    dep_open = rate_limited(open_policy, lambda _r: ["sub"], session_hmac_key=b"f" * 32)

    @app.get("/closed", dependencies=[Depends(dep_closed)])
    async def closed_ep() -> dict[str, str]:
        return {"ok": "closed"}

    @app.get("/open", dependencies=[Depends(dep_open)])
    async def open_ep() -> dict[str, str]:
        return {"ok": "open"}

    async with AsyncClient(transport=ASGITransport(app=app), base_url="http://test") as client:
        r_closed = await client.get("/closed")
        assert r_closed.status_code == 503
        r_open = await client.get("/open")
        assert r_open.status_code == 200


# ---------------------------------------------------------------------------
# Test 3: Environment, Mode Parity, TLS (valkeys://), and RESP Error Handling
# ---------------------------------------------------------------------------


@pytest.mark.enable_socket
@pytest.mark.asyncio
async def test_sec_perim_002_tls_and_resp_protocol_validation(tmp_path: Path) -> None:
    """Verify valkeys:// TLS round-trip, URL validation errors, and RESP parser guards."""
    cert_path, key_path = _write_self_signed_cert(tmp_path)
    srv_ctx = ssl.SSLContext(ssl.PROTOCOL_TLS_SERVER)
    srv_ctx.load_cert_chain(certfile=str(cert_path), keyfile=str(key_path))

    cli_ctx = ssl.create_default_context(cafile=str(cert_path))

    server = _MiniRespValkeyServer(expected_auth=("tls_pw",), ssl_context=srv_ctx)
    port = await server.start()
    try:
        client = build_valkey_client(
            f"valkeys://:tls_pw@127.0.0.1:{port}",
            ssl_context=cli_ctx,
        )
        assert await client.ping() == "PONG"
        assert "tls_pw" not in repr(client)
        assert "valkeys://" in repr(client)

        limiter = ValkeyRateLimiter(client)
        policy = RateLimitPolicy(name="tls_pol", limit=2, window_seconds=60)
        key = make_key(policy, "tls_user", session_hmac_key=b"t" * 32)
        dec = await limiter.hit(policy, key)
        assert dec.allowed is True
        assert dec.remaining == 1

        # Simulate server returning non-list RESP or protocol error
        server.raw_override = b"+UNEXPECTED_STR\r\n"
        with pytest.raises(ValkeyClientError, match="Unexpected EVAL response"):
            await client.eval("return {}", 0)

        server.raw_override = b"-ERR simulated failure\r\n"
        with pytest.raises(ValkeyResponseError, match="simulated failure"):
            await client.ping()

        await client.aclose()
    finally:
        await server.stop()

    # URL validation checks
    with pytest.raises(ValueError, match="Unsupported Valkey URL scheme"):
        build_valkey_client("http://127.0.0.1:6379")
    with pytest.raises(ValueError, match="hostname"):
        build_valkey_client("valkey://")
    with pytest.raises(ValueError, match="port out of range"):
        build_valkey_client("valkey://127.0.0.1:0")
    with pytest.raises(ValueError, match="database index"):
        build_valkey_client("valkey://127.0.0.1:6379/notanumber")

    # Default TLS context creation when ssl_context not explicitly provided
    tls_default_client = build_valkey_client("rediss://cache.example.internal:6380/0")
    assert tls_default_client._ssl_context is not None  # noqa: SLF001

    # Stale key validation on ValkeyRateLimiter
    vk_fake = ValkeyRateLimiter(FakeValkey())
    with pytest.raises(ValueError, match="must be exactly 32 bytes"):
        vk_fake.build_window_keys(RateLimitPolicy(name="badk", limit=1, window_seconds=60), b"1", 0)
    await vk_fake.close()  # safe no-op on client without close()


@pytest.mark.asyncio
async def test_sec_perim_002_resp_reader_edge_cases() -> None:
    """Exercise RESP2 parser scalar, array, null, and malformed-frame rejection paths."""

    async def _parse_bytes(raw: bytes) -> object:
        reader = asyncio.StreamReader()
        reader.feed_data(raw)
        reader.feed_eof()
        return await AsyncRespValkeyClient._read_resp(reader)  # noqa: SLF001

    assert await _parse_bytes(b"$5\r\nhello\r\n") == "hello"
    assert await _parse_bytes(b"$-1\r\n") is None
    assert await _parse_bytes(b"*-1\r\n") is None
    assert await _parse_bytes(b":42\r\n") == 42

    with pytest.raises(ValkeyClientError, match="closed unexpectedly"):
        await _parse_bytes(b"+TRUNCATED")
    with pytest.raises(ValkeyClientError, match="Empty RESP frame"):
        await _parse_bytes(b"\r\n")
    with pytest.raises(ValkeyClientError, match="Invalid RESP bulk string length"):
        await _parse_bytes(b"$-5\r\n")
    with pytest.raises(ValkeyClientError, match="Malformed RESP bulk string terminator"):
        await _parse_bytes(b"$2\r\nok!!")
    with pytest.raises(ValkeyClientError, match="Invalid RESP array length"):
        await _parse_bytes(b"*-5\r\n")
    with pytest.raises(ValkeyClientError, match="Unsupported RESP frame prefix"):
        await _parse_bytes(b"%1\r\n")
    with pytest.raises(ValkeyClientError, match="Exceeded maximum RESP nesting depth"):
        await _parse_bytes(b"*1\r\n" * 10 + b":1\r\n")


def test_sec_perim_002_settings_and_env_parity(monkeypatch: pytest.MonkeyPatch) -> None:
    """Verify Settings.valkey_url and build_rate_limiter mode selection parity."""
    monkeypatch.setenv("VALKEY_URL", "valkey://env-valkey:6379/1")
    settings = Settings(deployment_mode="production")
    assert settings.valkey_url == "valkey://env-valkey:6379/1"

    lim_prod = build_rate_limiter(settings)
    assert isinstance(lim_prod, ValkeyRateLimiter)

    monkeypatch.setenv("KANBAN_DEPLOYMENT_MODE", "standalone")
    lim_standalone = build_rate_limiter("standalone")
    assert isinstance(lim_standalone, PgRateLimiter)


# ---------------------------------------------------------------------------
# Test 4: Concurrency, Singleton Caching, Stale-EOF Retry, and Resource Disposal
# ---------------------------------------------------------------------------


@pytest.mark.asyncio
async def test_sec_perim_002_decorator_singleton_caching(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Verify rate_limited caches singleton rate limiter per app with zero engine leaks."""
    monkeypatch.setenv("KANBAN_DEPLOYMENT_MODE", "standalone")
    monkeypatch.setenv("KB_DATABASE_URL", "postgresql+asyncpg://kb@/kb?host=/tmp")
    monkeypatch.delenv("KANBAN_DATABASE_URL", raising=False)
    monkeypatch.delenv("DATABASE_URL", raising=False)
    monkeypatch.delenv("VALKEY_URL", raising=False)
    monkeypatch.delenv("KANBAN_VALKEY_URL", raising=False)
    monkeypatch.delenv("KB_VALKEY_URL", raising=False)

    created_engines: list[AsyncEngine] = []
    real_create_engine = create_async_engine

    def _tracking_create_engine(*args: object, **kwargs: object) -> AsyncEngine:
        eng = real_create_engine(*args, **kwargs)  # type: ignore[arg-type]
        created_engines.append(eng)
        return eng

    app = FastAPI()
    policy = RateLimitPolicy(name="singleton_cache", limit=100, window_seconds=60, fail_mode="open")
    dep = rate_limited(policy, lambda _req: ["same"], session_hmac_key=b"c" * 32)

    @app.get("/cached-rl", dependencies=[Depends(dep)])
    async def cached_route() -> dict[str, str]:
        return {"ok": "cached"}

    try:
        with patch(
            "kanban.security.ratelimit.pg.create_async_engine",
            side_effect=_tracking_create_engine,
        ):
            async with AsyncClient(
                transport=ASGITransport(app=app),
                base_url="http://testserver",
            ) as client:
                responses = await asyncio.gather(*(client.get("/cached-rl") for _ in range(25)))
                assert all(r.status_code == 200 for r in responses)
                assert app.state.rate_limiter is not None
                assert len(created_engines) <= 1
    finally:
        rl = getattr(app.state, "rate_limiter", None)
        if isinstance(rl, PgRateLimiter):
            await rl.close()

    # Verify singleton reuse when session_factory is pre-set and session_hmac_key is absent
    monkeypatch.delenv("KANBAN_SESSION_HMAC_KEY", raising=False)
    monkeypatch.delenv("KB_SESSION_HMAC_KEY", raising=False)
    monkeypatch.delenv("KANBAN_KEYRING_FILE", raising=False)
    monkeypatch.delenv("KANBAN_MASTER_KEK", raising=False)
    sf_engine = create_async_engine("postgresql+asyncpg://kb@/kb?host=/tmp")
    sf_app = FastAPI()
    sf_app.state.settings = Settings(deployment_mode="standalone", database_url="")
    sf_app.state.session_factory = MagicMock(engine=sf_engine)
    sf_dep = rate_limited(
        RateLimitPolicy(name="sf_cache", limit=10, window_seconds=60, fail_mode="open"),
        lambda _req: ["sf_sub"],
    )

    @sf_app.get("/sf-cached", dependencies=[Depends(sf_dep)])
    async def sf_route() -> dict[str, str]:
        return {"ok": "sf"}

    try:
        async with AsyncClient(transport=ASGITransport(app=sf_app), base_url="http://t") as client:
            r = await client.get("/sf-cached")
            assert r.status_code == 200
            assert isinstance(sf_app.state.rate_limiter, PgRateLimiter)
            assert sf_app.state.rate_limiter._engine is sf_engine  # noqa: SLF001
    finally:
        await sf_engine.dispose()


@pytest.mark.enable_socket
@pytest.mark.asyncio
async def test_sec_perim_002_valkey_concurrency_and_reconnect() -> None:
    """Verify concurrent RESP2 lock serialization and stale-EOF reconnect recovery."""
    server = _MiniRespValkeyServer()
    port = await server.start()
    try:
        vk_client = build_valkey_client(f"valkey://127.0.0.1:{port}")
        vk_limiter = ValkeyRateLimiter(vk_client)
        burst_policy = RateLimitPolicy(name="burst_resp", limit=5, window_seconds=60)
        key = make_key(burst_policy, "burst_user", session_hmac_key=b"b" * 32)
        fixed_ts = 1794480015.0

        decisions = await asyncio.gather(
            *(vk_limiter.hit(burst_policy, key, now=fixed_ts) for _ in range(20))
        )
        assert sum(1 for d in decisions if d.allowed) == 5
        assert sum(1 for d in decisions if not d.allowed) == 15

        server.drop_next_eval = True
        dec_after_eof = await vk_limiter.hit(burst_policy, key, now=fixed_ts + 120.0)
        assert dec_after_eof.allowed is True
        await vk_limiter.close()
    finally:
        await server.stop()
