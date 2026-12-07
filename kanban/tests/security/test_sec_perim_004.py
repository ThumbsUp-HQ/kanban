# Copyright 2026 Kanban Platform Contributors
# Apache-2.0 License. See LICENSE for details.
"""Regression & security boundary tests for KAN-727 / SEC-PERIM-004 (CWE-59)."""

from __future__ import annotations

import asyncio
import gzip
from pathlib import Path
from unittest.mock import patch

import httpx
import pytest

from kanban.web_static import PrecompressedSPAStaticApp


def _build_dist(tmp_path: Path) -> Path:
    """Create a populated SPA distribution directory under tmp_path."""
    dist_dir = tmp_path / "dist"
    assets_dir = dist_dir / "assets"
    assets_dir.mkdir(parents=True)
    (dist_dir / "index.html").write_bytes(b"<!doctype html><html><body>SPA</body></html>")
    (assets_dir / "app.js").write_bytes(b"console.log('identity');")
    (assets_dir / "app.js.br").write_bytes(b"BR_VALID_ASSET")
    (assets_dir / "app.js.gz").write_bytes(gzip.compress(b"console.log('identity');", mtime=0))
    return dist_dir


# ---------------------------------------------------------------------------
# Test 1: Authorized Happy-Path Non-Regression (Positive)
# ---------------------------------------------------------------------------


@pytest.mark.asyncio
async def test_sec_perim_004_happy_path_and_chunked_large_asset(tmp_path: Path) -> None:
    """Valid .br/.gz, large >64 KiB chunked streaming, HEAD, and 304 preserve contracts."""
    dist_dir = _build_dist(tmp_path)
    large_payload = b"ABCD1234" * 20_000  # 160,000 bytes (> 64 KiB _CHUNK_SIZE)
    (dist_dir / "assets" / "bundle.js").write_bytes(large_payload)

    app = PrecompressedSPAStaticApp(dist_dir=dist_dir)
    transport = httpx.ASGITransport(app=app)
    async with httpx.AsyncClient(transport=transport, base_url="https://kanban.example") as client:
        r_br = await client.get("/assets/app.js", headers={"Accept-Encoding": "br"})
        assert r_br.status_code == 200
        assert r_br.content == b"BR_VALID_ASSET"
        assert r_br.headers["content-encoding"] == "br"

        r_head = await client.head("/assets/bundle.js")
        assert r_head.status_code == 200
        assert r_head.headers["content-length"] == str(len(large_payload))
        assert len(r_head.content) == 0
        etag = r_head.headers["etag"]

        r_304 = await client.get("/assets/bundle.js", headers={"If-None-Match": etag})
        assert r_304.status_code == 304
        assert r_304.headers["etag"] == etag

        r_large = await client.get("/assets/bundle.js")
        assert r_large.status_code == 200
        assert r_large.content == large_payload
        assert r_large.headers["etag"] == etag


# ---------------------------------------------------------------------------
# Test 2: Exploit / Bypass Closure (SEC-PERIM-004 CWE-59)
# ---------------------------------------------------------------------------


@pytest.mark.asyncio
async def test_sec_perim_004_variant_symlink_escape_and_size_cap_blocked(tmp_path: Path) -> None:
    """Symlinked .br/.gz outside dist_dir and oversized variants are blocked fail-closed."""
    outside = tmp_path / "outside"
    outside.mkdir()
    secret_file = outside / "keyring.json"
    secret_file.write_bytes(b'{"master_kek":"SUPER_SECRET_KEK_VALUE"}')

    dist_dir = tmp_path / "dist"
    assets_dir = dist_dir / "assets"
    assets_dir.mkdir(parents=True)
    (dist_dir / "index.html").write_bytes(b"<!doctype html><html><body>SPA</body></html>")
    identity_bytes = b"safe-js"
    (assets_dir / "app.js").write_bytes(identity_bytes)
    (assets_dir / "app.js.br").symlink_to(secret_file)
    (assets_dir / "app.js.gz").symlink_to(secret_file)

    # Also test fallback from escaping .br symlink to valid in-dist .gz
    (assets_dir / "fallback.js").write_bytes(identity_bytes)
    (assets_dir / "fallback.js.br").symlink_to(secret_file)
    gz_valid = gzip.compress(identity_bytes, mtime=0)
    (assets_dir / "fallback.js.gz").write_bytes(gz_valid)

    # Oversized .br/.gz variants relative to identity under patched _MAX_FILE_SIZE
    (assets_dir / "tiny.js").write_bytes(b"ok")
    (assets_dir / "tiny.js.br").write_bytes(b"OVERSIZED_VARIANT_PAYLOAD")
    (assets_dir / "tiny.js.gz").write_bytes(b"OVERSIZED_GZIP_PAYLOAD")

    app = PrecompressedSPAStaticApp(dist_dir=dist_dir)
    transport = httpx.ASGITransport(app=app)
    async with httpx.AsyncClient(transport=transport, base_url="https://kanban.example") as client:
        r_leak = await client.get("/assets/app.js", headers={"Accept-Encoding": "br, gzip"})
        assert r_leak.status_code == 200
        assert r_leak.content == identity_bytes
        assert b"SUPER_SECRET_KEK_VALUE" not in r_leak.content
        assert "content-encoding" not in r_leak.headers

        r_fb = await client.get("/assets/fallback.js", headers={"Accept-Encoding": "br, gzip"})
        assert r_fb.status_code == 200
        assert r_fb.content == identity_bytes
        assert r_fb.headers["content-encoding"] == "gzip"

        with patch("kanban.web_static._MAX_FILE_SIZE", 5):
            r_cap = await client.get("/assets/tiny.js", headers={"Accept-Encoding": "br, gzip"})
            assert r_cap.status_code == 200
            assert r_cap.content == b"ok"
            assert "content-encoding" not in r_cap.headers


@pytest.mark.asyncio
async def test_sec_perim_004_percent_encoded_reserved_prefixes_rejected(tmp_path: Path) -> None:
    """Percent-encoded reserved prefixes must return 404, never index.html SPA fallback."""
    dist_dir = _build_dist(tmp_path)
    app = PrecompressedSPAStaticApp(dist_dir=dist_dir)
    transport = httpx.ASGITransport(app=app)

    blocked_paths = [
        "/%61pi/v1/secrets",
        "/%61pi",
        "/%6dcp/agent",
        "/%77s/board",
        "/%73se/stream",
        "/%6fauth/token",
        "/%69nternal/mcp",
        "/%2ewell-known/openid-configuration",
        "/%6clms.txt",
    ]
    async with httpx.AsyncClient(transport=transport, base_url="https://kanban.example") as client:
        for path in blocked_paths:
            resp = await client.get(path)
            assert resp.status_code == 404, f"Expected 404 for {path}, got {resp.status_code}"

        # Legitimate percent-encoded /oauth/device SPA fallback continues to work
        resp_oauth = await client.get("/%6fauth/device/pair")
        assert resp_oauth.status_code == 200
        assert b"SPA" in resp_oauth.content


# ---------------------------------------------------------------------------
# Test 3: Environment, Caching Parity, and Mtime Invalidation
# ---------------------------------------------------------------------------


@pytest.mark.asyncio
async def test_sec_perim_004_etag_cache_zero_reread_and_eviction(tmp_path: Path) -> None:
    """HEAD/304 reuse cached ETag with zero disk reads and invalidate cleanly on mtime/size."""
    dist_dir = _build_dist(tmp_path)
    target = dist_dir / "assets" / "app.js"
    (dist_dir / "assets" / "a.js").write_bytes(b"asset-a")
    (dist_dir / "assets" / "b.js").write_bytes(b"asset-b")
    (dist_dir / "assets" / "c.js").write_bytes(b"asset-c")

    app = PrecompressedSPAStaticApp(dist_dir=dist_dir)
    transport = httpx.ASGITransport(app=app)
    async with httpx.AsyncClient(transport=transport, base_url="https://kanban.example") as client:
        r1 = await client.head("/assets/app.js", headers={"Accept-Encoding": "identity"})
        assert r1.status_code == 200
        etag1 = r1.headers["etag"]

        with (
            patch.object(Path, "read_bytes", side_effect=AssertionError("unexpected read_bytes")),
            patch.object(Path, "open", side_effect=AssertionError("unexpected open")),
        ):
            r2 = await client.head("/assets/app.js", headers={"Accept-Encoding": "identity"})
            assert r2.status_code == 200
            assert r2.headers["etag"] == etag1

            r3 = await client.get(
                "/assets/app.js",
                headers={"Accept-Encoding": "identity", "If-None-Match": etag1},
            )
            assert r3.status_code == 304

        # Mutate file content + size -> cache invalidates automatically
        target.write_bytes(b"console.log('updated identity payload');")
        r4 = await client.head("/assets/app.js", headers={"Accept-Encoding": "identity"})
        assert r4.status_code == 200
        assert r4.headers["etag"] != etag1

        # Bounded ETag cache eviction works cleanly
        with patch("kanban.web_static._MAX_ETAG_CACHE_ENTRIES", 2):
            for name in ("a.js", "b.js", "c.js"):
                res = await client.head(f"/assets/{name}")
                assert res.status_code == 200
            assert len(app._etag_cache) <= 2  # noqa: SLF001


# ---------------------------------------------------------------------------
# Test 4: Concurrency, Boundary TOCTOU, and Error Handling
# ---------------------------------------------------------------------------


@pytest.mark.asyncio
async def test_sec_perim_004_concurrency_and_toctou_fail_closed(tmp_path: Path) -> None:
    """Concurrent chunked reads succeed cleanly and mid-request TOCTOU I/O fails closed (404)."""
    dist_dir = _build_dist(tmp_path)
    large_file = dist_dir / "assets" / "concurrent.js"
    large_bytes = b"0123456789ABCDEF" * 10_000  # 160,000 bytes
    large_file.write_bytes(large_bytes)

    app = PrecompressedSPAStaticApp(dist_dir=dist_dir)
    transport = httpx.ASGITransport(app=app)
    async with httpx.AsyncClient(transport=transport, base_url="https://kanban.example") as client:
        responses = await asyncio.gather(
            *(client.get("/assets/concurrent.js") for _ in range(16)),
            *(client.head("/assets/concurrent.js") for _ in range(8)),
        )
        assert all(r.status_code == 200 for r in responses)
        assert all(r.content == large_bytes for r in responses[:16])
        assert all(len(r.content) == 0 for r in responses[16:])

        # Variant _resolve failure in _select_encoding falls back gracefully
        with patch.object(Path, "resolve", side_effect=OSError("resolve fail")):
            path_out, enc_out = app._select_encoding(large_file, {"br": 1.0})  # noqa: SLF001
            assert path_out == large_file
            assert enc_out is None

        # Pre-stream open failure returns clean 404
        with patch.object(Path, "open", side_effect=OSError("open failed")):
            r_open_err = await client.get("/assets/concurrent.js")
            assert r_open_err.status_code == 404

        # First-chunk read failure before header commit returns clean 404
        # (Prime cache first with HEAD so only the streaming open/read triggers OSError)
        await client.head("/assets/concurrent.js")
        real_open = Path.open

        class _FailReadHandle:
            def read(self, _n: int) -> bytes:
                err_msg = "disk read IO fail"
                raise OSError(err_msg)

            def close(self) -> None:
                return None

        with patch.object(
            Path,
            "open",
            lambda p, *a, **kw: (
                _FailReadHandle() if p.name == "concurrent.js" else real_open(p, *a, **kw)
            ),
        ):
            r_chunk_err = await client.get("/assets/concurrent.js")
            assert r_chunk_err.status_code == 404

        # Stat error inside _serve_file returns 404
        with (
            patch.object(
                PrecompressedSPAStaticApp,
                "_resolve_file",
                return_value=(large_file, False),
            ),
            patch.object(Path, "stat", side_effect=OSError("stat vanished")),
        ):
            r_stat = await client.get("/assets/concurrent.js")
            assert r_stat.status_code == 404
