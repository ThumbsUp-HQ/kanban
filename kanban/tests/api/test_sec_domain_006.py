# Copyright 2026 Kanban Platform Contributors
# Apache-2.0 License. See LICENSE for details.
"""Security regression and non-regression tests for KAN-820 (SEC-DOMAIN-006).

Covers:
1. Authorized Happy-Path Non-Regression (Positive): CSV and WinZip AES-256 import/export
   succeed with multipart zip_password, X-ZIP-Password header, and stored/deflated entries.
2. Exploit / Bypass Closure (CWE-409):
   - Deflate & WinZip AES zip-bombs stop at max_length + 1 in RAM and enforce cumulative
     MAX_UNCOMPRESSED_SIZE across multiple archive entries.
   - WinZip AES entries shorter than 28 bytes fail closed with CorruptZipError.
   - Oversized upload bodies fail closed with 413 PAYLOAD_TOO_LARGE via Content-Length and
     streaming reader without buffering arbitrary payloads.
   - CSV imports exceeding MAX_CSV_IMPORT_ROWS fail atomically with 422 CSV_ROW_LIMIT_EXCEEDED.
   - zip_password in query parameters is rejected (422 VALIDATION_FAILED).
   - Export ILIKE wildcards (%, _) are escaped and SQL rows are bounded by LIMIT.
3. Environment & Mode Compatibility Parity: standalone/production parity, corrupt deflate
   streams, and non-numeric Content-Length fallback.
4. Resource, Concurrency & Boundary Limits: exact byte/row/28-byte boundaries and atomic
   zero-mutation guarantees on rejected imports under kanban_app FORCE RLS.
"""

from __future__ import annotations

import csv
import hmac
import io
import os
import struct
import uuid
import zlib
from typing import TYPE_CHECKING
from urllib.parse import quote

import httpx
import pytest
from sqlalchemy import select
from sqlalchemy.ext.asyncio import create_async_engine

from database.models import Issue
from database.session import RLSSessionFactory
from database.testing.pg_harness import build_dsn
from kanban.api.deps import PrincipalContext
from kanban.api.v1 import issue_csv as issue_csv_api
from kanban.app import create_app
from kanban.auth.sessions.csrf import (
    CSRF_COOKIE_NAME,
    CSRF_HEADER_NAME,
    PRE_SESSION_ID,
    generate_csrf_token,
)
from kanban.csv import aes_zip
from kanban.security.ratelimit.decorator import build_rate_limiter
from kanban.settings import Settings

if TYPE_CHECKING:
    from collections.abc import AsyncIterator, Awaitable, Callable

    from sqlalchemy.ext.asyncio import AsyncEngine

    from kanban.tests.api.conftest import ApiEnv, SeededUser

pytestmark = pytest.mark.committed_db


def _build_raw_zip(entries: list[tuple[str, bytes, int, int]]) -> bytes:
    """Assemble minimal ZIP archive from (filename, raw_entry_bytes, method, flags) tuples."""
    local_parts: list[bytes] = []
    cd_parts: list[bytes] = []
    offset = 0

    for fname, data, method, flags in entries:
        fn_bytes = fname.encode("utf-8")
        crc = 0 if (flags & 1) else zlib.crc32(data)
        comp_data = (
            _raw_deflate(data)
            if (not (flags & 1) and method == aes_zip.COMPRESSION_DEFLATED)
            else data
        )
        uncomp_len = len(data) if not (flags & 1) else 0
        lh = struct.pack(
            "<IHHHHHIIIHH",
            aes_zip.LOCAL_HEADER_MAGIC,
            20,
            flags,
            method,
            0,
            0,
            crc,
            len(comp_data),
            uncomp_len,
            len(fn_bytes),
            0,
        )
        local_rec = lh + fn_bytes + comp_data
        cd = (
            struct.pack(
                "<IHHHHHHIIIHHHHHII",
                aes_zip.CENTRAL_DIR_MAGIC,
                20,
                20,
                flags,
                method,
                0,
                0,
                crc,
                len(comp_data),
                uncomp_len,
                len(fn_bytes),
                0,
                0,
                0,
                0,
                0,
                offset,
            )
            + fn_bytes
        )
        local_parts.append(local_rec)
        cd_parts.append(cd)
        offset += len(local_rec)

    cd_blob = b"".join(cd_parts)
    eocd = struct.pack(
        "<IHHHHIIH",
        aes_zip.EOCD_MAGIC,
        0,
        0,
        len(entries),
        len(entries),
        len(cd_blob),
        offset,
        0,
    )
    return b"".join(local_parts) + cd_blob + eocd


def _raw_deflate(data: bytes) -> bytes:
    """Compress payload with raw RFC 1951 deflate stream (no zlib header)."""
    comp = zlib.compressobj(level=9, wbits=-15)
    return comp.compress(data) + comp.flush()


def _build_stored_aes_zip(filename: str, payload: bytes, password: str) -> bytes:
    """Build a minimal single-entry WinZip AE-2 encrypted STORED ZIP archive."""
    salt = os.urandom(16)
    ak, hk, pv = aes_zip._derive_keys(password, salt, use_sha256=True)  # noqa: SLF001
    ct = aes_zip._ctr_crypt(payload, bytes(ak))  # noqa: SLF001
    tag = hmac.new(bytes(hk), ct, "sha256").digest()[:10]
    aes_zip.zeroize(ak, hk)
    payload_aes = salt + pv + ct + tag
    fn_b = filename.encode("utf-8")
    extra_stored = struct.pack(
        "<HHH2sBH",
        aes_zip.EXTRA_FIELD_WINZIP_AES,
        7,
        aes_zip.WINZIP_AE_VERSION_2,
        aes_zip.VENDOR_ID_AE,
        aes_zip.ENCRYPTION_STRENGTH_256,
        aes_zip.COMPRESSION_STORED,
    )
    lh_s = (
        struct.pack(
            "<IHHHHHIIIHH",
            aes_zip.LOCAL_HEADER_MAGIC,
            51,
            1,
            aes_zip.COMPRESSION_METHOD_WINZIP_AES,
            0,
            0,
            0,
            len(payload_aes),
            len(payload),
            len(fn_b),
            len(extra_stored),
        )
        + fn_b
        + extra_stored
        + payload_aes
    )
    cd_s = (
        struct.pack(
            "<IHHHHHHIIIHHHHHII",
            aes_zip.CENTRAL_DIR_MAGIC,
            51,
            51,
            1,
            aes_zip.COMPRESSION_METHOD_WINZIP_AES,
            0,
            0,
            0,
            len(payload_aes),
            len(payload),
            len(fn_b),
            len(extra_stored),
            0,
            0,
            0,
            0,
            0,
        )
        + fn_b
        + extra_stored
    )
    eocd_s = struct.pack("<IHHHHIIH", aes_zip.EOCD_MAGIC, 0, 0, 1, 1, len(cd_s), len(lh_s), 0)
    return lh_s + cd_s + eocd_s


async def test_sec_domain_006_authorized_happy_path_zip_csv_export_import(
    make_user: Callable[..., Awaitable[SeededUser]],
    make_project: Callable[..., Awaitable[uuid.UUID]],
    as_principal: Callable[..., httpx.AsyncClient],
) -> None:
    """Case 1: Authorized CSV/ZIP import (form & X-ZIP-Password header) and export succeed."""
    user = await make_user("dom6_happy_admin", workspace_role="WORKSPACE_ADMIN")
    await make_project("D6P", created_by=user, roles={user: "PROJECT_ADMIN"})
    client = as_principal(user)

    password = "ValidLongZipSecret!234"
    csv_hdr = b"key,summary\n,Header Password Issue\n"
    zip_hdr = aes_zip.create_winzip_aes256_zip({"issues.csv": csv_hdr}, password)

    # 1. X-ZIP-Password header works cleanly
    r_hdr = await client.post(
        "/api/v1/projects/D6P/issues/import?dry_run=false",
        files={"file": ("issues.zip", zip_hdr, "application/zip")},
        headers={"X-ZIP-Password": password},
    )
    assert r_hdr.status_code == 200, r_hdr.text
    assert r_hdr.json()["creates_count"] == 1

    # 2. Multipart zip_password works cleanly
    csv_form = b"key,summary\n,Form Password Issue\n"
    zip_form = aes_zip.create_winzip_aes256_zip({"issues.csv": csv_form}, password)
    r_form = await client.post(
        "/api/v1/projects/D6P/issues/import?dry_run=false",
        files={"file": ("issues.zip", zip_form, "application/zip")},
        data={"zip_password": password},
    )
    assert r_form.status_code == 200, r_form.text
    assert r_form.json()["creates_count"] == 1

    # 3. Unencrypted stored + deflated ZIP extraction via extract_winzip_aes256_zip
    plain_zip = _build_raw_zip(
        [
            ("a.csv", b"key,summary\n,Stored\n", aes_zip.COMPRESSION_STORED, 0),
            ("b.txt", b"deflated ok", aes_zip.COMPRESSION_DEFLATED, 0),
        ]
    )
    extracted = aes_zip.extract_winzip_aes256_zip(plain_zip)
    assert extracted["a.csv"] == b"key,summary\n,Stored\n"
    assert extracted["b.txt"] == b"deflated ok"

    # 4. Authorized export with filter and workspace export endpoints preserve contracts
    r_exp = await client.post(
        "/api/v1/projects/D6P/issues/export",
        json={"q": "Header Password", "format": "csv", "sort_by": "board_rank"},
    )
    assert r_exp.status_code == 200
    assert "Header Password Issue" in r_exp.text

    r_ws_csv = await client.post(
        f"/api/v1/workspaces/{user.workspace_id}/issues/export",
        json={"q": "Form Password", "format": "csv", "sort_by": "sequence_id", "sort_dir": "asc"},
    )
    assert r_ws_csv.status_code == 200
    assert "Form Password Issue" in r_ws_csv.text

    r_ws_zip = await client.post(
        f"/api/v1/workspaces/{user.workspace_id}/issues/export",
        json={"format": "zip_csv", "zip_password": password},
    )
    assert r_ws_zip.status_code == 200
    assert r_ws_zip.headers["content-type"] == "application/zip"

    r_ws_missing_pw = await client.post(
        f"/api/v1/workspaces/{user.workspace_id}/issues/export",
        json={"format": "zip_csv"},
    )
    assert r_ws_missing_pw.status_code == 422

    r_ws_short_pw = await client.post(
        f"/api/v1/workspaces/{user.workspace_id}/issues/export",
        json={"format": "zip_csv", "zip_password": "short"},
    )
    assert r_ws_short_pw.status_code == 422

    r_ws_404 = await client.post(
        "/api/v1/workspaces/nonexistent-ws-slug/issues/export",
        json={"format": "csv"},
    )
    assert r_ws_404.status_code == 404


def _assert_zip_bomb_guards(monkeypatch: pytest.MonkeyPatch) -> None:
    """Verify deflate/AES zip-bomb OOM guards, cumulative size, and <28B AES slice rejection."""
    zip_pw = "TestArchiveKey1234!"
    monkeypatch.setattr(aes_zip, "MAX_UNCOMPRESSED_SIZE", 4096)
    bomb_payload = b"A" * 16384  # > 4096 bytes
    bomb_zip = _build_raw_zip([("bomb.csv", bomb_payload, aes_zip.COMPRESSION_DEFLATED, 0)])
    with pytest.raises(aes_zip.ZipBombError, match="exceeds 4096"):
        aes_zip.extract_winzip_aes256_zip(bomb_zip)

    enc_bomb = aes_zip.create_winzip_aes256_zip({"enc.csv": bomb_payload}, zip_pw)
    with pytest.raises(aes_zip.ZipBombError, match="exceeds 4096"):
        aes_zip.extract_winzip_aes256_zip(enc_bomb, password=zip_pw)

    multi_zip = _build_raw_zip(
        [
            ("p1.csv", b"B" * 3000, aes_zip.COMPRESSION_STORED, 0),
            ("p2.csv", b"C" * 3000, aes_zip.COMPRESSION_STORED, 0),
        ]
    )
    with pytest.raises(aes_zip.ZipBombError):
        aes_zip.extract_winzip_aes256_zip(multi_zip)

    trunc_zip = _build_raw_zip(
        [("short.csv", b"0123456789abcdef", aes_zip.COMPRESSION_METHOD_WINZIP_AES, 1)]
    )
    with pytest.raises(aes_zip.CorruptZipError, match="minimum 28 bytes"):
        aes_zip.extract_winzip_aes256_zip(trunc_zip, password=zip_pw)


async def test_sec_domain_006_exploit_closure_zip_bomb_upload_cap_query_pw_export_bounds(
    api_env: ApiEnv,
    make_user: Callable[..., Awaitable[SeededUser]],
    make_project: Callable[..., Awaitable[uuid.UUID]],
    as_principal: Callable[..., httpx.AsyncClient],
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Case 2: Close zip-bomb OOM, <28B AES slice, upload/row caps, query password, & ILIKE DoS."""
    user = await make_user("dom6_sec_admin", workspace_role="WORKSPACE_ADMIN")
    proj_id = await make_project("D6S", created_by=user, roles={user: "PROJECT_ADMIN"})
    client = as_principal(user)

    # 1-2. Zip-bomb OOM guards & truncated WinZip AES (<28 bytes) rejection
    _assert_zip_bomb_guards(monkeypatch)

    # 3. zip_password in query parameters MUST be rejected with 422 VALIDATION_FAILED
    zip_pw = "TestArchiveKey1234!"
    valid_zip = aes_zip.create_winzip_aes256_zip({"issues.csv": b"key,summary\n,NoLeak\n"}, zip_pw)
    r_qpw = await client.post(
        f"/api/v1/projects/D6S/issues/import?dry_run=false&zip_password={quote('SecretPass123!')}",
        files={"file": ("issues.zip", valid_zip, "application/zip")},
    )
    assert r_qpw.status_code == 422
    assert r_qpw.json()["code"] == "VALIDATION_FAILED"

    # 4. Streaming upload size cap (413 PAYLOAD_TOO_LARGE via Content-Length and streaming chunks)
    monkeypatch.setattr(issue_csv_api, "MAX_CSV_UPLOAD_BYTES", 512)
    oversized_csv = b"key,summary\n" + (b",RowSummaryText\n" * 60)
    r_big_cl = await client.post(
        "/api/v1/projects/D6S/issues/import?dry_run=false",
        content=oversized_csv,
        headers={"Content-Type": "text/csv", "Content-Length": "999999"},
    )
    assert r_big_cl.status_code == 413
    assert r_big_cl.json()["code"] == "PAYLOAD_TOO_LARGE"

    async def _chunked_oversized() -> AsyncIterator[bytes]:
        yield oversized_csv[:300]
        yield oversized_csv[300:]

    r_big_stream = await client.post(
        "/api/v1/projects/D6S/issues/import?dry_run=false",
        content=_chunked_oversized(),
        headers={"Content-Type": "text/csv"},
    )
    assert r_big_stream.status_code == 413
    assert r_big_stream.json()["code"] == "PAYLOAD_TOO_LARGE"

    # 5. CSV max row cap (422 CSV_ROW_LIMIT_EXCEEDED) with zero partial DB mutations
    monkeypatch.setattr(issue_csv_api, "MAX_CSV_UPLOAD_BYTES", 10 * 1024 * 1024)
    monkeypatch.setattr(issue_csv_api, "MAX_CSV_IMPORT_ROWS", 2)
    three_rows_csv = b"key,summary\n,Row 1\n,Row 2\n,Row 3\n"
    r_rows = await client.post(
        "/api/v1/projects/D6S/issues/import?dry_run=false",
        files={"file": ("many.csv", three_rows_csv, "text/csv")},
    )
    assert r_rows.status_code == 422
    assert r_rows.json()["code"] == "CSV_ROW_LIMIT_EXCEEDED"
    created_after_err = (
        (await api_env.seed.execute(select(Issue).where(Issue.project_id == proj_id)))
        .scalars()
        .all()
    )
    assert created_after_err == []

    # 6. Export ILIKE wildcard escaping (%, _) and hard SQL LIMIT
    monkeypatch.setattr(issue_csv_api, "MAX_CSV_IMPORT_ROWS", 5000)
    seed_csv = b"key,summary\n,Target 100% Exact\n,Target 1000 Wildcard\n,Target 100X Underscore\n"
    r_seed = await client.post(
        "/api/v1/projects/D6S/issues/import?dry_run=false",
        files={"file": ("seed.csv", seed_csv, "text/csv")},
    )
    assert r_seed.status_code == 200

    r_pct = await client.post(
        "/api/v1/projects/D6S/issues/export",
        json={"q": "100%", "format": "csv"},
    )
    assert r_pct.status_code == 200
    parsed_pct = list(csv.DictReader(io.StringIO(r_pct.text)))
    assert [row["summary"] for row in parsed_pct] == ["Target 100% Exact"]

    r_under = await client.post(
        "/api/v1/projects/D6S/issues/export",
        json={"q": "100_", "format": "csv"},
    )
    assert r_under.status_code == 200
    assert list(csv.DictReader(io.StringIO(r_under.text))) == []

    monkeypatch.setattr(issue_csv_api, "MAX_CSV_EXPORT_ROWS", 2)
    r_lim = await client.post(
        "/api/v1/projects/D6S/issues/export",
        json={"format": "csv"},
    )
    assert r_lim.status_code == 200
    assert len(list(csv.DictReader(io.StringIO(r_lim.text)))) == 2


async def test_sec_domain_006_mode_parity_standalone_production_and_corrupt_streams(
    pg_worker_db: AsyncEngine,
    make_user: Callable[..., Awaitable[SeededUser]],
    make_project: Callable[..., Awaitable[uuid.UUID]],
) -> None:
    """Case 3: Standalone/production ASGI parity, corrupt deflate, and invalid Content-Length."""
    user = await make_user("dom6_mode_admin", workspace_role="WORKSPACE_ADMIN")
    await make_project("D6M", created_by=user, roles={user: "PROJECT_ADMIN"})

    class _StaticResolver:
        def __init__(self, principal: PrincipalContext) -> None:
            self.principal = principal

        async def resolve(self, request: object) -> PrincipalContext:
            del request
            return self.principal

    db_name = pg_worker_db.url.database or "kanban_test_master"
    socket_dir = os.environ.get("KB_TEST_PGHOST", "/tmp/kb-pgsock")
    app_engine = create_async_engine(
        build_dsn(database=db_name, host=socket_dir, user="kanban_app"),
        pool_size=2,
        max_overflow=0,
    )
    try:
        for mode in ("standalone", "production"):
            settings = Settings(
                deployment_mode=mode,
                public_base_url="https://kanban.example",
                standalone_cleartext_hosts=frozenset({"localhost", "127.0.0.1", "testserver"}),
            )
            app = create_app(settings)
            app.state.session_factory = RLSSessionFactory(app_engine)
            app.state.rate_limiter = build_rate_limiter(engine=app_engine)
            app.state.principal_resolver = _StaticResolver(
                PrincipalContext(
                    principal_id=user.id,
                    workspace_id=user.workspace_id,
                    token_scopes=("session",),
                )
            )
            csrf = generate_csrf_token(PRE_SESSION_ID, b"\x00" * 32)
            async with httpx.AsyncClient(
                transport=httpx.ASGITransport(app=app),
                base_url="http://testserver",
                headers={CSRF_HEADER_NAME: csrf},
                cookies={CSRF_COOKIE_NAME: csrf},
            ) as client:
                r_bad = await client.post(
                    "/api/v1/projects/D6M/issues/import?zip_password=LeakInUrl123!",
                    content=b"key,summary\n,One\n",
                    headers={"Content-Type": "text/csv"},
                )
                assert r_bad.status_code == 422

                # JsonLimitsMiddleware rejects non-integer Content-Length with 400 Bad Request.
                r_bad_cl = await client.post(
                    "/api/v1/projects/D6M/issues/import?dry_run=true",
                    content=b"key,summary\n,Mode Parity CSV\n",
                    headers={"Content-Type": "text/csv", "Content-Length": "not-an-int"},
                )
                assert r_bad_cl.status_code == 400

                r_good = await client.post(
                    "/api/v1/projects/D6M/issues/import?dry_run=true",
                    content=b"key,summary\n,Mode Parity CSV\n",
                    headers={"Content-Type": "text/csv"},
                )
                assert r_good.status_code == 200
                assert r_good.json()["creates_count"] == 1
    finally:
        await app_engine.dispose()

    # Corrupt deflate stream -> CorruptZipError
    bad_deflate_zip = _build_raw_zip(
        [("bad.csv", b"\xff\xff\xff\xff\x00", aes_zip.COMPRESSION_DEFLATED, 0)]
    )
    # Bypass _raw_deflate by inserting malformed bytes directly
    lh_fn = b"bad.csv"
    lh = struct.pack(
        "<IHHHHHIIIHH",
        aes_zip.LOCAL_HEADER_MAGIC,
        20,
        0,
        aes_zip.COMPRESSION_DEFLATED,
        0,
        0,
        0,
        5,
        5,
        len(lh_fn),
        0,
    )
    cd = (
        struct.pack(
            "<IHHHHHHIIIHHHHHII",
            aes_zip.CENTRAL_DIR_MAGIC,
            20,
            20,
            0,
            aes_zip.COMPRESSION_DEFLATED,
            0,
            0,
            0,
            5,
            5,
            len(lh_fn),
            0,
            0,
            0,
            0,
            0,
            0,
        )
        + lh_fn
    )
    local = lh + lh_fn + b"\xff\xff\xff\xff\x00"
    eocd = struct.pack("<IHHHHIIH", aes_zip.EOCD_MAGIC, 0, 0, 1, 1, len(cd), len(local), 0)
    del bad_deflate_zip
    with pytest.raises(aes_zip.CorruptZipError, match="Corrupt deflate"):
        aes_zip.extract_winzip_aes256_zip(local + cd + eocd)


async def test_sec_domain_006_boundaries_exact_limits_and_rls_rollback(
    api_env: ApiEnv,
    make_user: Callable[..., Awaitable[SeededUser]],
    make_project: Callable[..., Awaitable[uuid.UUID]],
    as_principal: Callable[..., httpx.AsyncClient],
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Case 4: Exact threshold boundaries on ZIP size, 28B AES entry, and CSV row limit."""
    user = await make_user("dom6_bnd_admin", workspace_role="WORKSPACE_ADMIN")
    proj_id = await make_project("D6B", created_by=user, roles={user: "PROJECT_ADMIN"})
    client = as_principal(user)

    # 1. Exact MAX_UNCOMPRESSED_SIZE boundary (4096 ok, 4097 ZipBombError)
    monkeypatch.setattr(aes_zip, "MAX_UNCOMPRESSED_SIZE", 4096)
    monkeypatch.setattr(aes_zip, "MAX_COMPRESSION_RATIO", 10000.0)
    ok_exact_zip = _build_raw_zip([("ok.txt", b"X" * 4096, aes_zip.COMPRESSION_DEFLATED, 0)])
    assert aes_zip.extract_winzip_aes256_zip(ok_exact_zip)["ok.txt"] == b"X" * 4096

    over_by_one_zip = _build_raw_zip([("over.txt", b"X" * 4097, aes_zip.COMPRESSION_DEFLATED, 0)])
    with pytest.raises(aes_zip.ZipBombError):
        aes_zip.extract_winzip_aes256_zip(over_by_one_zip)

    # Stored boundary (2048 + 2048 == 4096 ok; 2048 + 2049 == 4097 ZipBombError)
    cum_ok = _build_raw_zip(
        [
            ("1.txt", b"A" * 2048, aes_zip.COMPRESSION_STORED, 0),
            ("2.txt", b"B" * 2048, aes_zip.COMPRESSION_STORED, 0),
        ]
    )
    assert len(aes_zip.extract_winzip_aes256_zip(cum_ok)) == 2
    cum_over = _build_raw_zip(
        [
            ("1.txt", b"A" * 2048, aes_zip.COMPRESSION_STORED, 0),
            ("2.txt", b"B" * 2049, aes_zip.COMPRESSION_STORED, 0),
        ]
    )
    with pytest.raises(aes_zip.ZipBombError):
        aes_zip.extract_winzip_aes256_zip(cum_over)

    # 2. Exact 27B vs 28B WinZip AES entry boundary
    zip_pw = "TestArchiveKey1234!"
    zip_27 = _build_raw_zip([("27.csv", b"Z" * 27, aes_zip.COMPRESSION_METHOD_WINZIP_AES, 1)])
    with pytest.raises(aes_zip.CorruptZipError):
        aes_zip.extract_winzip_aes256_zip(zip_27, password=zip_pw)
    zip_28 = _build_raw_zip([("28.csv", b"Z" * 28, aes_zip.COMPRESSION_METHOD_WINZIP_AES, 1)])
    with pytest.raises(aes_zip.InvalidPasswordError):
        aes_zip.extract_winzip_aes256_zip(zip_28, password=zip_pw)

    # 3. Exact MAX_CSV_IMPORT_ROWS boundary (3 ok, 4 rejected atomically under FORCE RLS)
    monkeypatch.setattr(issue_csv_api, "MAX_CSV_IMPORT_ROWS", 3)
    csv_3 = b"key,summary\n,One\n,Two\n,Three\n"
    r_3 = await client.post(
        "/api/v1/projects/D6B/issues/import?dry_run=false",
        files={"file": ("three.csv", csv_3, "text/csv")},
    )
    assert r_3.status_code == 200
    assert r_3.json()["creates_count"] == 3

    csv_4 = b"key,summary\n,Four\n,Five\n,Six\n,Seven\n"
    r_4 = await client.post(
        "/api/v1/projects/D6B/issues/import?dry_run=false",
        files={"file": ("four.csv", csv_4, "text/csv")},
    )
    assert r_4.status_code == 422
    assert r_4.json()["code"] == "CSV_ROW_LIMIT_EXCEEDED"
    issues_in_db = (
        (await api_env.seed.execute(select(Issue).where(Issue.project_id == proj_id)))
        .scalars()
        .all()
    )
    assert len(issues_in_db) == 3

    # 4. Compression ratio ceiling, encrypted stored budget, and export filter branches
    monkeypatch.setattr(aes_zip, "MAX_UNCOMPRESSED_SIZE", 50 * 1024 * 1024)
    monkeypatch.setattr(aes_zip, "MAX_COMPRESSION_RATIO", 2.0)
    high_ratio_zip = _build_raw_zip([("ratio.txt", b"R" * 512, aes_zip.COMPRESSION_DEFLATED, 0)])
    with pytest.raises(aes_zip.ZipBombError, match="Compression ratio"):
        aes_zip.extract_winzip_aes256_zip(high_ratio_zip)

    monkeypatch.setattr(aes_zip, "MAX_UNCOMPRESSED_SIZE", 64)
    monkeypatch.setattr(aes_zip, "MAX_COMPRESSION_RATIO", 100.0)
    stored_aes_over = _build_stored_aes_zip("big.txt", b"Q" * 128, zip_pw)
    with pytest.raises(aes_zip.ZipBombError):
        aes_zip.extract_winzip_aes256_zip(stored_aes_over, password=zip_pw)

    monkeypatch.setattr(aes_zip, "MAX_UNCOMPRESSED_SIZE", 50 * 1024 * 1024)
    r_filt = await client.post(
        "/api/v1/projects/D6B/issues/export",
        json={
            "state_ids": [str(issues_in_db[0].state_id)],
            "priorities": ["none"],
            "issue_ids": ["D6B-1"],
            "sort_by": "other_col",
            "format": "csv",
        },
    )
    assert r_filt.status_code == 200
    assert "One" in r_filt.text
    await _assert_upload_and_export_edge_branches(client, zip_pw)


async def _assert_upload_and_export_edge_branches(
    client: httpx.AsyncClient,
    zip_pw: str,
) -> None:
    """Exercise remaining CSV/ZIP validation, template 404, and export filter branches."""
    r_tmpl_404 = await client.get("/api/v1/workspaces/nonexistent-ws-slug/issues/import-template")
    assert r_tmpl_404.status_code == 404

    r_proj_missing_pw = await client.post(
        "/api/v1/projects/D6B/issues/export",
        json={"format": "zip_csv"},
    )
    assert r_proj_missing_pw.status_code == 422

    dummy_id = str(uuid.uuid4())
    r_extra_filt = await client.post(
        "/api/v1/projects/D6B/issues/export",
        json={
            "cycle_id": dummy_id,
            "module_id": dummy_id,
            "label_ids": [dummy_id],
            "q": "   ",
            "format": "csv",
        },
    )
    assert r_extra_filt.status_code == 200

    r_empty = await client.post(
        "/api/v1/projects/D6B/issues/import?dry_run=true",
        content=b"",
        headers={"Content-Type": "text/csv"},
    )
    assert r_empty.status_code == 422

    no_csv_zip = aes_zip.create_winzip_aes256_zip({"readme.txt": b"not csv"}, zip_pw)
    r_no_csv = await client.post(
        "/api/v1/projects/D6B/issues/import?dry_run=true",
        files={"file": ("archive.zip", no_csv_zip, "application/zip")},
        data={"zip_password": zip_pw},
    )
    assert r_no_csv.status_code == 422
    assert r_no_csv.json()["code"] == "CSV_NOT_FOUND_IN_ZIP"

    r_bad_utf8 = await client.post(
        "/api/v1/projects/D6B/issues/import?dry_run=true",
        content=b"\xff\xfe\xfd",
        headers={"Content-Type": "text/csv"},
    )
    assert r_bad_utf8.status_code == 422
    assert r_bad_utf8.json()["code"] == "INVALID_ENCODING"
