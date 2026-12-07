# Copyright 2026 Kanban Platform Contributors
# Apache-2.0 License. See LICENSE for details.
r"""Security regression and boundary tests for SEC-OPSIO-001 (KAN-647).

Verifies:
1. Authorized Happy-Path Non-Regression (Positive): valid public HTTPS endpoints (with
   DNS validation) and loopback MinIO endpoints sign/stream cleanly and PlaneDbExporter
   writes complete confined bundles without regression.
2. Exploit / Bypass Closure (SEC-OPSIO-001 Negative Security Invariant): object_key
   cross-bucket traversal ('..', '%2e%2e', '%252e%252e', '//', '\\', NUL, '?', '#'),
   endpoint SSRF (cloud metadata, link-local, IPv4-mapped/NAT64, RFC1918, cleartext HTTP,
   3xx redirects, DNS rebinding), hostile DB ws_slug/p_ident traversal, symlink escapes,
   '.'/'..'/'manifest.json' attachment filenames, and stream_object partial file unlinking.
3. Environment & Mode Compatibility Parity: allow_loopback_http=False, allow_private_cidr=True
   (still blocking link-local/metadata), ExporterConfig propagation, and bucket validation.
4. Resource, Concurrency & Boundary Limits: exact 25 MiB streaming boundary + cleanup,
   identifier length limits (63/64/128), and transaction rollback on security failure.
"""

from __future__ import annotations

import json
import socket
from typing import TYPE_CHECKING, Any, Self
from unittest.mock import AsyncMock, MagicMock, patch

import pytest

from kanban.importer.plane_db_exporter import (
    MAX_ATTACHMENT_BYTES,
    MinioSigV4Downloader,
    PlaneDbExporter,
    PlaneExportConfig,
    PlaneExportError,
    PlaneExportSecurityError,
    validate_minio_endpoint,
    validate_minio_object_key,
)

if TYPE_CHECKING:
    from collections.abc import AsyncIterator, Sequence
    from pathlib import Path

_FIXTURE_AK = "AK_FIXTURE"
_FIXTURE_SK = "SK_FIXTURE"


def _make_stream_client(
    *,
    status_code: int = 200,
    chunks: Sequence[bytes] = (b"ok",),
    raise_mid_stream: Exception | None = None,
) -> tuple[Any, list[tuple[str, str]]]:
    calls: list[tuple[str, str]] = []
    mock_resp = MagicMock(status_code=status_code)

    async def aiter_bytes() -> AsyncIterator[bytes]:
        for idx, chunk in enumerate(chunks):
            if raise_mid_stream is not None and idx > 0:
                raise raise_mid_stream
            yield chunk

    mock_resp.aiter_bytes = aiter_bytes

    class MockClient:
        async def __aenter__(self) -> Self:
            return self

        async def __aexit__(self, *_: object) -> None:
            pass

        def stream(self, method: str, url: str, **_: object) -> object:
            calls.append((method, url))

            class Ctx:
                async def __aenter__(self) -> MagicMock:
                    return mock_resp

                async def __aexit__(self, *_: object) -> None:
                    pass

            return Ctx()

    return MockClient(), calls


def _mock_db_connection(
    *,
    ws_slug: str = "safe-ws",
    p_ident: str = "SAFE",
    description_html: str = "",
    comment_html: str = "",
    file_assets: list[dict[str, Any]] | None = None,
) -> tuple[AsyncMock, AsyncMock]:
    mock_conn = AsyncMock()
    mock_tr = AsyncMock()
    mock_conn.transaction = MagicMock(return_value=mock_tr)
    ws_id = "11111111-1111-1111-1111-111111111111"
    proj_id = "22222222-2222-2222-2222-222222222222"

    async def fake_fetch(query: str, *_args: object) -> list[dict[str, Any]]:
        rows: list[dict[str, Any]] = []
        if "FROM workspaces" in query:
            rows = [{"id": ws_id, "slug": ws_slug, "name": "Workspace"}]
        elif "FROM projects" in query:
            rows = [
                {
                    "id": proj_id,
                    "identifier": p_ident,
                    "name": "Project",
                    "description": "",
                    "network": 2,
                }
            ]
        elif "FROM issues" in query:
            rows = [
                {
                    "id": "i-1",
                    "sequence_id": 1,
                    "name": "Issue 1",
                    "description_html": description_html,
                    "state_id": None,
                    "priority": "none",
                    "project_id": proj_id,
                }
            ]
        elif "FROM issue_comments" in query and comment_html:
            rows = [
                {
                    "id": "c-1",
                    "issue_id": "i-1",
                    "comment_html": comment_html,
                    "actor_id": "u-1",
                    "created_at": "2026-01-01T00:00:00Z",
                }
            ]
        elif "FROM file_assets" in query:
            rows = file_assets or []
        return rows

    mock_conn.fetch = fake_fetch
    return mock_conn, mock_tr


@pytest.mark.asyncio
async def test_case_1_authorized_happy_path_public_https_and_confined_export(
    tmp_path: Path,
) -> None:
    """Case 1: Authorized public HTTPS MinIO DNS validation and confined export succeed."""
    public_dns = [(socket.AF_INET, socket.SOCK_STREAM, 6, "", ("93.184.216.34", 443))]
    with patch("kanban.importer.plane_db_exporter.socket.getaddrinfo", return_value=public_dns):
        downloader = MinioSigV4Downloader(
            endpoint="https://minio.example.com",
            bucket="plane-assets",
            access_key=_FIXTURE_AK,
            secret_key=_FIXTURE_SK,
        )
        headers = downloader.build_auth_headers("GET", "/uploads/2026/diagram.png")
        assert headers["Authorization"].startswith("AWS4-HMAC-SHA256 Credential=AK_FIXTURE/")

        client, calls = _make_stream_client(status_code=200, chunks=(b"png-bytes",))
        dest = tmp_path / "downloaded.png"
        written = await downloader.stream_object("/uploads/2026/diagram.png", dest, client=client)
        assert written == 9
        assert dest.read_bytes() == b"png-bytes"
        assert calls == [("GET", "https://minio.example.com/plane-assets/uploads/2026/diagram.png")]

    out_dir = tmp_path / "export_out"
    cfg = PlaneExportConfig(
        database_url="postgresql://user:pass@127.0.0.1:5432/plane",
        minio_endpoint="http://127.0.0.1:9000",
        minio_bucket="plane",
        minio_access_key=_FIXTURE_AK,
        minio_secret_key=_FIXTURE_SK,
        out_dir=out_dir,
    )
    mock_conn, mock_tr = _mock_db_connection(
        ws_slug="acme.org",
        p_ident="CORE_1",
        description_html='<img src="/api/assets/v1/workspace/chart.png" />',
        file_assets=[{"id": "fa-1", "asset": "uploads/note.txt", "name": "note.txt"}],
    )
    with (
        patch("kanban.importer.plane_db_exporter.asyncpg.connect", return_value=mock_conn),
        patch.object(MinioSigV4Downloader, "download_object", return_value=b"data"),
    ):
        summary = await PlaneDbExporter(cfg).export()

    mock_tr.commit.assert_awaited_once()
    assert summary["attachments_exported"] == 2
    manifest = json.loads(
        (out_dir / "acme.org" / "CORE_1" / "attachments" / "manifest.json").read_text("utf-8")
    )
    assert [m["saved_filename"] for m in manifest] == ["note.txt", "chart.png"]


@pytest.mark.asyncio
@pytest.mark.parametrize(
    "hostile_key",
    [
        "../other-bucket/secret.txt",
        "uploads/../../other-bucket/secret.txt",
        "uploads/%2e%2e/other-bucket/secret.txt",
        "uploads/%252e%252e/other-bucket/secret.txt",
        "uploads/./file.png",
        "uploads//file.png",
        "//other-host/bucket/secret.txt",
        "uploads\\..\\secret.txt",
        "uploads/secret\x00.png",
        "uploads/secret\r\n.png",
        "uploads/secret.png?X-Amz-Other=1",
        "uploads/secret.png#frag",
        "",
        "/",
        "uploads/..",
    ],
)
async def test_case_2a_object_key_traversal_blocked_before_signing_and_http(
    tmp_path: Path, hostile_key: str
) -> None:
    """Case 2a: Cross-bucket traversal and URI delimiter keys fail before signing or HTTP GET."""
    downloader = MinioSigV4Downloader(
        endpoint="http://127.0.0.1:9000",
        bucket="plane-uploads",
        access_key=_FIXTURE_AK,
        secret_key=_FIXTURE_SK,
    )
    client, calls = _make_stream_client(status_code=200, chunks=(b"secret",))

    with pytest.raises(PlaneExportSecurityError):
        validate_minio_object_key(hostile_key)
    with pytest.raises(PlaneExportSecurityError):
        downloader.build_auth_headers("GET", hostile_key)
    with pytest.raises(PlaneExportSecurityError):
        await downloader.download_object(client, hostile_key)
    with pytest.raises(PlaneExportSecurityError):
        await downloader.stream_object(hostile_key, tmp_path / "never.bin", client=client)

    assert calls == []
    assert not (tmp_path / "never.bin").exists()


@pytest.mark.asyncio
async def test_case_2b_endpoint_ssrf_redirects_and_dns_rebinding_blocked(tmp_path: Path) -> None:
    """Case 2b: Cloud metadata, private CIDRs, remote HTTP, redirects, and rebinding fail."""
    blocked_endpoints = [
        "",
        "http://127.0.0.1:9000\n",
        "file:///etc/passwd",
        "ftp://minio.example.com",
        "gopher://127.0.0.1:6379",
        "https://user:pass@127.0.0.1:9000",
        "https://127.0.0.1:9000/bucket",
        "https://127.0.0.1:9000?x=1",
        "https://127.0.0.1:9000#frag",
        "https://",
        "http://169.254.169.254",
        "https://169.254.169.254",
        "http://[::ffff:169.254.169.254]",
        "http://[64:ff9b::169.254.169.254]",
        "http://[fe80::1]",
        "http://metadata.google.internal",
        "http://0.0.0.0:9000",
        "https://100.64.0.1:9000",
        "https://224.0.0.1:9000",
        "https://10.0.0.1:9000",
        "https://192.168.1.10:9000",
        "https://[fc00::1]:9000",
    ]
    for bad_ep in blocked_endpoints:
        with pytest.raises(PlaneExportSecurityError):
            MinioSigV4Downloader(
                endpoint=bad_ep,
                bucket="plane",
                access_key=_FIXTURE_AK,
                secret_key=_FIXTURE_SK,
            )

    public_dns = [(socket.AF_INET, socket.SOCK_STREAM, 6, "", ("93.184.216.34", 80))]
    with (
        patch("kanban.importer.plane_db_exporter.socket.getaddrinfo", return_value=public_dns),
        pytest.raises(PlaneExportSecurityError, match="HTTPS is required"),
    ):
        MinioSigV4Downloader(
            endpoint="http://minio.example.com",
            bucket="plane",
            access_key=_FIXTURE_AK,
            secret_key=_FIXTURE_SK,
        )

    with (
        patch("kanban.importer.plane_db_exporter.socket.getaddrinfo", return_value=[]),
        pytest.raises(PlaneExportSecurityError, match="zero records"),
    ):
        validate_minio_endpoint("https://empty.example.com")

    with (
        patch(
            "kanban.importer.plane_db_exporter.socket.getaddrinfo",
            side_effect=socket.gaierror("fail"),
        ),
        pytest.raises(PlaneExportSecurityError, match="DNS resolution failed"),
    ):
        validate_minio_endpoint("https://nx.example.com")

    downloader = MinioSigV4Downloader(
        endpoint="http://127.0.0.1:9000",
        bucket="plane",
        access_key=_FIXTURE_AK,
        secret_key=_FIXTURE_SK,
    )
    redirect_client, _ = _make_stream_client(status_code=302, chunks=(b"",))
    with pytest.raises(PlaneExportSecurityError, match="redirect rejected"):
        await downloader.download_object(redirect_client, "uploads/a.png")
    with pytest.raises(PlaneExportSecurityError, match="redirect rejected"):
        await downloader.stream_object(
            "uploads/a.png", tmp_path / "redir.png", client=redirect_client
        )
    assert not (tmp_path / "redir.png").exists()

    downloader.endpoint = "http://169.254.169.254"
    ok_client, calls = _make_stream_client(status_code=200, chunks=(b"x",))
    with pytest.raises(PlaneExportSecurityError):
        await downloader.download_object(ok_client, "uploads/a.png")
    assert calls == []

    rebind_seq = [
        [(socket.AF_INET, socket.SOCK_STREAM, 6, "", ("93.184.216.34", 443))],
        [(socket.AF_INET, socket.SOCK_STREAM, 6, "", ("169.254.169.254", 443))],
    ]
    with patch("kanban.importer.plane_db_exporter.socket.getaddrinfo", side_effect=rebind_seq):
        rebind_dl = MinioSigV4Downloader(
            endpoint="https://rebind.example.com",
            bucket="plane",
            access_key=_FIXTURE_AK,
            secret_key=_FIXTURE_SK,
        )
        with pytest.raises(PlaneExportSecurityError, match="link-local/metadata"):
            await rebind_dl.download_object(ok_client, "uploads/a.png")


@pytest.mark.asyncio
async def test_case_2c_hostile_db_identifiers_and_symlinks_blocked(tmp_path: Path) -> None:
    """Case 2c: Hostile DB ws_slug/p_ident and symlink bundle directories fail closed."""
    out_dir = tmp_path / "out"
    out_dir.mkdir()
    base_cfg = PlaneExportConfig(
        database_url="postgresql://user:pass@127.0.0.1:5432/plane",
        minio_endpoint="http://127.0.0.1:9000",
        minio_bucket="plane",
        minio_access_key=_FIXTURE_AK,
        minio_secret_key=_FIXTURE_SK,
        out_dir=out_dir,
    )

    for ws_slug, p_ident in [
        ("../../etc", "PROJ"),
        ("ws/sub", "PROJ"),
        ("..", "PROJ"),
        ("safe-ws", "../../escape"),
        ("safe-ws", "P/Q"),
        ("safe-ws", ".."),
    ]:
        mock_conn, mock_tr = _mock_db_connection(ws_slug=ws_slug, p_ident=p_ident)
        with (
            patch("kanban.importer.plane_db_exporter.asyncpg.connect", return_value=mock_conn),
            pytest.raises(PlaneExportSecurityError),
        ):
            await PlaneDbExporter(base_cfg).export()
        mock_tr.rollback.assert_awaited_once()

    outside = tmp_path / "outside"
    outside.mkdir()
    (out_dir / "sym-ws").symlink_to(outside)
    mock_conn, _ = _mock_db_connection(ws_slug="sym-ws", p_ident="SAFE")
    with (
        patch("kanban.importer.plane_db_exporter.asyncpg.connect", return_value=mock_conn),
        pytest.raises(PlaneExportSecurityError, match="symlink"),
    ):
        await PlaneDbExporter(base_cfg).export()

    (out_dir / "ws2").mkdir()
    (out_dir / "ws2" / "SYMPROJ").symlink_to(outside)
    mock_conn, _ = _mock_db_connection(ws_slug="ws2", p_ident="SYMPROJ")
    with (
        patch("kanban.importer.plane_db_exporter.asyncpg.connect", return_value=mock_conn),
        pytest.raises(PlaneExportSecurityError, match="symlink"),
    ):
        await PlaneDbExporter(base_cfg).export()

    (out_dir / "ws3" / "PROJ3").mkdir(parents=True)
    (out_dir / "ws3" / "PROJ3" / "attachments").symlink_to(outside)
    mock_conn, _ = _mock_db_connection(ws_slug="ws3", p_ident="PROJ3")
    with (
        patch("kanban.importer.plane_db_exporter.asyncpg.connect", return_value=mock_conn),
        pytest.raises(PlaneExportSecurityError, match="symlink"),
    ):
        await PlaneDbExporter(base_cfg).export()


@pytest.mark.asyncio
async def test_case_2d_safe_name_collision_symlinks_and_stream_partial_unlink(
    tmp_path: Path,
) -> None:
    """Case 2d: Reject '.', '..', 'manifest.json', attachment symlinks, and unlink partials."""
    out_dir = tmp_path / "out_att"
    outside = tmp_path / "outside_att"
    outside.mkdir()
    base_cfg = PlaneExportConfig(
        database_url="postgresql://user:pass@127.0.0.1:5432/plane",
        minio_endpoint="http://127.0.0.1:9000",
        minio_bucket="plane",
        minio_access_key=_FIXTURE_AK,
        minio_secret_key=_FIXTURE_SK,
        out_dir=out_dir,
    )

    for html, assets in [
        ('<img src="/api/assets/v1/workspace/../../other-bucket/secret.png"/>', None),
        ("", [{"id": "fa-1", "asset": "uploads/item.png", "name": ".."}]),
        ("", [{"id": "fa-2", "asset": "uploads/item.png", "name": "."}]),
        ("", [{"id": "fa-3", "asset": "uploads/item.png", "name": "MANIFEST.JSON"}]),
        ('<img src="/api/assets/v1/workspace/manifest.json"/>', None),
    ]:
        mock_conn, mock_tr = _mock_db_connection(
            ws_slug="ws4", p_ident="PROJ4", description_html=html, file_assets=assets
        )
        with patch("kanban.importer.plane_db_exporter.asyncpg.connect", return_value=mock_conn):
            with pytest.raises(PlaneExportSecurityError):
                await PlaneDbExporter(base_cfg).export()
            mock_tr.rollback.assert_awaited_once()

    att_sym_dir = out_dir / "ws_sym_f" / "PRJ" / "attachments"
    att_sym_dir.mkdir(parents=True)
    (att_sym_dir / "chart.png").symlink_to(outside / "pwn.txt")
    mock_conn, _ = _mock_db_connection(
        ws_slug="ws_sym_f",
        p_ident="PRJ",
        description_html='<img src="/api/assets/v1/workspace/chart.png"/>',
    )
    with (
        patch("kanban.importer.plane_db_exporter.asyncpg.connect", return_value=mock_conn),
        pytest.raises(PlaneExportSecurityError, match="symlink"),
    ):
        await PlaneDbExporter(base_cfg).export()

    att_sym_manifest = out_dir / "ws_sym_m" / "PRJ" / "attachments"
    att_sym_manifest.mkdir(parents=True)
    (att_sym_manifest / "manifest.json").symlink_to(outside / "m.json")
    mock_conn, _ = _mock_db_connection(
        ws_slug="ws_sym_m",
        p_ident="PRJ",
        description_html='<img src="/api/assets/v1/workspace/ok.png"/>',
    )
    with (
        patch("kanban.importer.plane_db_exporter.asyncpg.connect", return_value=mock_conn),
        patch.object(MinioSigV4Downloader, "download_object", return_value=b"bytes"),
        pytest.raises(PlaneExportSecurityError, match="symlink"),
    ):
        await PlaneDbExporter(base_cfg).export()

    dl = MinioSigV4Downloader(
        endpoint="http://127.0.0.1:9000",
        bucket="plane",
        access_key=_FIXTURE_AK,
        secret_key=_FIXTURE_SK,
    )
    sym_dest = tmp_path / "sym_dest.bin"
    sym_dest.symlink_to(outside / "dest.bin")
    with pytest.raises(PlaneExportSecurityError, match="symlink"):
        await dl.stream_object("uploads/ok.bin", sym_dest)

    partial_cap = tmp_path / "partial_cap.bin"
    cap_client, _ = _make_stream_client(
        status_code=200,
        chunks=(b"A" * (MAX_ATTACHMENT_BYTES // 2), b"B" * (MAX_ATTACHMENT_BYTES // 2 + 10)),
    )
    with pytest.raises(PlaneExportSecurityError, match="exceeds 25 MiB"):
        await dl.stream_object("uploads/big.bin", partial_cap, client=cap_client)
    assert not partial_cap.exists()

    partial_io = tmp_path / "partial_io.bin"
    err_client, _ = _make_stream_client(
        status_code=200,
        chunks=(b"partial-chunk", b"second-chunk"),
        raise_mid_stream=ConnectionResetError("stream aborted"),
    )
    with pytest.raises(ConnectionResetError):
        await dl.stream_object("uploads/aborted.bin", partial_io, client=err_client)
    assert not partial_io.exists()


@pytest.mark.asyncio
async def test_case_3_and_4_mode_parity_private_optin_bucket_and_size_boundaries(
    tmp_path: Path,
) -> None:
    """Cases 3 & 4: Loopback/private toggles, bucket checks, and exact 25 MiB boundary."""
    for ep in ("http://127.0.0.1:9000", "http://localhost:9000"):
        with pytest.raises(PlaneExportSecurityError, match="loopback"):
            MinioSigV4Downloader(
                endpoint=ep,
                bucket="plane",
                access_key=_FIXTURE_AK,
                secret_key=_FIXTURE_SK,
                allow_loopback_http=False,
            )

    priv_dl = MinioSigV4Downloader(
        endpoint="https://10.0.0.5:9000",
        bucket="b",
        access_key=_FIXTURE_AK,
        secret_key=_FIXTURE_SK,
        allow_private_cidr=True,
    )
    assert priv_dl.endpoint == "https://10.0.0.5:9000"
    with pytest.raises(PlaneExportSecurityError, match="link-local/metadata"):
        MinioSigV4Downloader(
            endpoint="http://169.254.169.254",
            bucket="plane",
            access_key=_FIXTURE_AK,
            secret_key=_FIXTURE_SK,
            allow_private_cidr=True,
        )

    for bad_bucket in ("", "../other", "a/b", "a" * 64):
        with pytest.raises(PlaneExportSecurityError, match="bucket"):
            MinioSigV4Downloader(
                endpoint="http://127.0.0.1:9000",
                bucket=bad_bucket,
                access_key=_FIXTURE_AK,
                secret_key=_FIXTURE_SK,
            )
    ok_bucket_dl = MinioSigV4Downloader(
        endpoint="http://127.0.0.1:9000",
        bucket="a" * 63,
        access_key=_FIXTURE_AK,
        secret_key=_FIXTURE_SK,
    )
    assert len(ok_bucket_dl.bucket) == 63

    exact_dest = tmp_path / "exact_25m.bin"
    exact_client, _ = _make_stream_client(status_code=200, chunks=(b"X" * MAX_ATTACHMENT_BYTES,))
    written = await ok_bucket_dl.stream_object("uploads/exact.bin", exact_dest, client=exact_client)
    assert written == MAX_ATTACHMENT_BYTES
    assert exact_dest.is_file()

    over_dest = tmp_path / "over_25m.bin"
    over_client, _ = _make_stream_client(
        status_code=200, chunks=(b"X" * (MAX_ATTACHMENT_BYTES + 1),)
    )
    with pytest.raises(PlaneExportSecurityError):
        await ok_bucket_dl.stream_object("uploads/over.bin", over_dest, client=over_client)
    assert not over_dest.exists()

    out_dir = tmp_path / "bounds"
    cfg_no_loop = PlaneExportConfig(
        database_url="postgresql://user:pass@127.0.0.1:5432/plane",
        minio_endpoint="http://127.0.0.1:9000",
        minio_bucket="plane",
        minio_access_key=_FIXTURE_AK,
        minio_secret_key=_FIXTURE_SK,
        out_dir=out_dir,
        minio_allow_loopback_http=False,
    )
    mock_conn, _ = _mock_db_connection(ws_slug="w" * 129, p_ident="P1")
    with (
        patch("kanban.importer.plane_db_exporter.asyncpg.connect", return_value=mock_conn),
        pytest.raises(PlaneExportSecurityError, match="loopback"),
    ):
        await PlaneDbExporter(cfg_no_loop).export()

    cfg_ok = PlaneExportConfig(
        database_url="postgresql://user:pass@127.0.0.1:5432/plane",
        minio_endpoint="http://127.0.0.1:9000",
        minio_bucket="plane",
        minio_access_key=_FIXTURE_AK,
        minio_secret_key=_FIXTURE_SK,
        out_dir=out_dir,
    )
    with (
        patch("kanban.importer.plane_db_exporter.asyncpg.connect", return_value=mock_conn),
        pytest.raises(PlaneExportSecurityError, match="Rejected unsafe Plane workspace slug"),
    ):
        await PlaneDbExporter(cfg_ok).export()

    err_502 = tmp_path / "http_err.bin"
    c502, _ = _make_stream_client(status_code=502, chunks=(b"",))
    with pytest.raises(PlaneExportError, match="status 502"):
        await ok_bucket_dl.stream_object("uploads/err.bin", err_502, client=c502)
    assert not err_502.exists()
