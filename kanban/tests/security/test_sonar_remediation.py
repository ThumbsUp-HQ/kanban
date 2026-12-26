# Copyright 2026 Kanban Platform Contributors
# Apache-2.0 License. See LICENSE for details.
"""Regression unit tests covering SonarQube Cloud security remediations across kanban.*."""

from __future__ import annotations

import logging
import os
import stat
import struct
import time
from pathlib import Path
from types import SimpleNamespace
from typing import Any
from unittest.mock import AsyncMock

import pytest
from starlette.requests import Request

from kanban.api.problems import ProblemException
from kanban.api.v1 import auth_cards_public, system_status
from kanban.api.v1.attachments import _build_attachment_response
from kanban.api.v1.oauth import _redirect_with_params
from kanban.api.v1.public_shares import _build_blob_response, _build_raster_blob_response
from kanban.attachments.pdf import _fullmatch_indirect_ref, _match_indirect_ref
from kanban.auth.oidc.discovery import OidcError
from kanban.auth.sessions.csrf import (
    CSRF_COOKIE_NAME,
    CSRF_HEADER_NAME,
    FALLBACK_CSRF_COOKIE_NAME,
    _get_allowed_origins,
    extract_csrf_cookie,
)
from kanban.csv.aes_zip import InvalidPasswordError, extract_winzip_aes256_zip
from kanban.oauth.server import OAuth2Error, resolve_registered_redirect_uri
from kanban.reports.zip_packaging import (
    MAX_UNCOMPRESSED_SIZE,
    _validate_zip_entry_name,
    create_aes256_zip,
    read_aes256_zip,
)
from kanban.sandbox.probe import probe_nsjail_userns
from kanban.sandbox.worker import _ALLOWED_NSJAIL_BINS, _build_arg_parser
from kanban.security.paths import make_private_runtime_dir, resolve_contained_path


def _make_starlette_request(
    *,
    scheme: str = "https",
    headers: list[tuple[bytes, bytes]] | None = None,
    query_string: bytes = b"",
) -> Request:
    scope: dict[str, Any] = {
        "type": "http",
        "asgi": {"version": "3.0"},
        "http_version": "1.1",
        "method": "GET",
        "scheme": scheme,
        "path": "/test",
        "raw_path": b"/test",
        "query_string": query_string,
        "headers": headers or [],
        "client": ("127.0.0.1", 12345),
        "server": ("kanban.example.com", 443 if scheme == "https" else 80),
    }
    return Request(scope)


def test_resolve_contained_path_enforces_boundaries(tmp_path: Path) -> None:
    """Reject traversal, empty inputs, control chars, base equality, and disallowed symlinks."""
    base = tmp_path / "base"
    base.mkdir()
    outside = tmp_path / "outside.txt"
    outside.write_text("x", encoding="utf-8")

    inside = base / "nested" / "file.txt"
    inside.parent.mkdir()
    inside.write_text("ok", encoding="utf-8")

    inside_link = base / "link.txt"
    inside_link.symlink_to(inside)
    escape_link = base / "escape.txt"
    escape_link.symlink_to(outside)

    assert resolve_contained_path(base, "nested/file.txt") == inside.resolve()
    assert resolve_contained_path(base, ".", allow_base=True) == base.resolve()
    assert resolve_contained_path(base, "link.txt", allow_symlinks=True) == inside.resolve()

    with pytest.raises(ValueError, match="Invalid empty"):
        resolve_contained_path(base, "  ")
    with pytest.raises(ValueError, match="Forbidden control character"):
        resolve_contained_path(base, "bad\x00name")
    with pytest.raises(ValueError, match="escapes base directory"):
        resolve_contained_path(base, "../outside.txt")
    with pytest.raises(ValueError, match="Symlink refused"):
        resolve_contained_path(base, "link.txt")
    with pytest.raises(ValueError, match="escapes base directory"):
        resolve_contained_path(base, "escape.txt", allow_symlinks=True)
    with pytest.raises(ValueError, match="must refer to an entry inside base directory"):
        resolve_contained_path(base, ".")


def test_make_private_runtime_dir_preferred_and_fallback(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Use preferred 0o700 dir when writable, else private mkdtemp fallback."""
    with pytest.raises(ValueError, match="Invalid leaf_subdir"):
        make_private_runtime_dir(tmp_path / "p", "kb-test-", leaf_subdir="../bad")
    with pytest.raises(ValueError, match="Invalid leaf_subdir"):
        make_private_runtime_dir(tmp_path / "p", "kb-test-", leaf_subdir="a/b")

    preferred = tmp_path / "preferred"
    chosen, cleanup_root = make_private_runtime_dir(preferred, "kb-test-")
    assert chosen == preferred
    assert cleanup_root is None
    assert preferred.is_dir()

    # Force preferred creation to fail via symlink so fallback mkdtemp runs
    symlink_pref = tmp_path / "sym-pref"
    symlink_pref.symlink_to(preferred)
    fallback_dir, temp_root = make_private_runtime_dir(
        symlink_pref,
        "kb-test-",
        leaf_subdir="sock",
    )
    assert temp_root is not None
    assert fallback_dir == temp_root / "sock"
    assert fallback_dir.is_dir()
    assert (temp_root.stat().st_mode & 0o777) == 0o700
    assert (fallback_dir.stat().st_mode & 0o777) == 0o700
    fallback_dir.rmdir()
    temp_root.rmdir()

    def raise_os_error(*_args: object, **_kwargs: object) -> None:
        msg = "read-only"
        raise PermissionError(msg)

    monkeypatch.setattr(Path, "mkdir", raise_os_error)
    # Verify OSError during preferred.mkdir cleanly triggers private mkdtemp fallback.
    fallback_plain, plain_root = make_private_runtime_dir(
        tmp_path / "uncreatable",
        "kb-test-",
        leaf_subdir=None,
    )
    assert plain_root is not None
    assert fallback_plain == plain_root
    plain_root.rmdir()


def test_resolve_server_backup_file_enumerates_and_blocks_symlinks(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Allow only enumerated regular non-symlink backup files under backup root."""
    backup_dir = tmp_path / "backups"
    monkeypatch.setattr(system_status, "resolve_backup_dir", lambda: backup_dir)

    with pytest.raises(ProblemException) as missing_dir_exc:
        system_status._resolve_server_backup_file("valid_backup.dump")  # noqa: SLF001
    assert missing_dir_exc.value.status == 404

    backup_dir.mkdir()
    valid_file = backup_dir / "valid_backup.dump"
    valid_file.write_bytes(b"PGDMP")

    outside = tmp_path / "outside.dump"
    outside.write_bytes(b"secret")
    symlink_file = backup_dir / "sym_backup.dump"
    symlink_file.symlink_to(outside)

    subdir_named = backup_dir / "dir_backup.dump"
    subdir_named.mkdir()

    resolved = system_status._resolve_server_backup_file("valid_backup.dump")  # noqa: SLF001
    assert resolved == valid_file.resolve()
    assert resolved.name == "valid_backup.dump"

    for bad_name in ("../outside.dump", "sub/file.dump", "bad\x00.dump"):
        with pytest.raises(ProblemException) as invalid_exc:
            system_status._resolve_server_backup_file(bad_name)  # noqa: SLF001
        assert invalid_exc.value.status == 400

    with pytest.raises(ProblemException) as not_found_exc:
        system_status._resolve_server_backup_file("absent.dump")  # noqa: SLF001
    assert not_found_exc.value.status == 404

    for non_reg in ("sym_backup.dump", "dir_backup.dump"):
        with pytest.raises(ProblemException) as rej_exc:
            system_status._resolve_server_backup_file(non_reg)  # noqa: SLF001
        assert rej_exc.value.status == 400


def test_public_shares_and_attachments_allowlisted_media_types() -> None:
    """Force unrecognized or hostile media types to application/octet-stream."""
    for mime in ("image/png", "image/jpeg", "image/webp", "image/avif", "image/gif"):
        resp = _build_raster_blob_response(b"img", mime, {"Cache-Control": "no-store"})
        assert resp.media_type == mime

    svg_resp = _build_blob_response(b"<svg/>", "image/svg+xml", {})
    assert svg_resp.media_type == "image/svg+xml"

    pdf_resp = _build_blob_response(b"%PDF-1.4", "application/pdf", {})
    assert pdf_resp.media_type == "application/pdf"

    for hostile in ("text/html", "application/xhtml+xml", "text/javascript", "", None):
        fallback_resp = _build_blob_response(b"<script>1</script>", hostile, {})
        assert fallback_resp.media_type == "application/octet-stream"

    req_inline_img = _make_starlette_request(headers=[(b"sec-fetch-dest", b"image")])
    att_svg_inline = _build_attachment_response(
        content=b"<svg/>",
        raw_content_type="image/svg+xml",
        original_filename="logo.svg",
        request=req_inline_img,
        headers={},
    )
    assert att_svg_inline.media_type == "image/svg+xml"
    assert att_svg_inline.headers["Content-Security-Policy"] == "default-src 'none'; sandbox"
    assert att_svg_inline.headers["Content-Disposition"].startswith("inline;")

    req_dl = _make_starlette_request(query_string=b"download=1")
    att_html = _build_attachment_response(
        content=b"<b>hi</b>",
        raw_content_type="text/html",
        original_filename="evil.html",
        request=req_dl,
        headers={},
    )
    assert att_html.media_type == "application/octet-stream"
    assert att_html.headers["Content-Disposition"].startswith("attachment;")


def test_oauth_registered_redirect_resolution_and_redirect_params() -> None:
    """Preserve server-stored redirect URI and reject CRLF/non-loopback HTTP/fragments."""
    registered = [
        "https://app.example.com/callback?env=prod",
        "http://127.0.0.1:8080/cb",
        "http://[::1]:8080/cb",
        "http://evil.example.com/cb",
        "https://app.example.com/cb#frag",
    ]
    matched = resolve_registered_redirect_uri(
        "https://app.example.com/callback?env=prod",
        registered,
    )
    assert matched == "https://app.example.com/callback?env=prod"
    assert resolve_registered_redirect_uri("https://attacker.example/cb", registered) is None
    assert resolve_registered_redirect_uri("http://evil.example.com/cb", registered) is None
    assert resolve_registered_redirect_uri("https://app.example.com/cb#frag", registered) is None

    redirect_resp = _redirect_with_params(
        "https://app.example.com/callback?env=prod",
        {"code": "abc", "state": "xyz"},
    )
    assert redirect_resp.status_code == 302
    location = redirect_resp.headers["location"]
    assert location == "https://app.example.com/callback?env=prod&code=abc&state=xyz"
    assert "#" not in location

    assert _redirect_with_params("http://127.0.0.1:8080/cb", {"code": "1"}).status_code == 302
    assert _redirect_with_params("http://[::1]:8080/cb", {"code": "1"}).status_code == 302

    for bad_uri in (
        "https://app.example.com/cb\r\nX-Injected: 1",
        "javascript:alert(1)",
        "http://remote.example.com/cb",
    ):
        with pytest.raises(OAuth2Error):
            _redirect_with_params(bad_uri, {"code": "1"})


async def test_auth_cards_public_strips_crlf_from_logs(
    monkeypatch: pytest.MonkeyPatch,
    caplog: pytest.LogCaptureFixture,
) -> None:
    """Strip CR/LF characters from untrusted slug and downstream exception details in logs."""
    caplog.set_level(logging.WARNING, logger="kanban.api.v1.auth_cards_public")
    req = _make_starlette_request()
    fake_session = AsyncMock()

    monkeypatch.setattr(auth_cards_public, "get_for_login", AsyncMock(return_value=None))
    with pytest.raises(ProblemException):
        await auth_cards_public.start_card_login(
            slug="bad\r\nFORGED_ENTRY",
            request=req,
            session=fake_session,
        )

    fake_card = SimpleNamespace(slug="oidc-card", is_enabled=True, provider_kind="OIDC")
    monkeypatch.setattr(auth_cards_public, "get_for_login", AsyncMock(return_value=fake_card))
    fake_flow = SimpleNamespace(
        start=AsyncMock(side_effect=OidcError("DISCOVERY_FAILED", "bad\r\nline2"))
    )
    monkeypatch.setattr(auth_cards_public, "get_oidc_flow", lambda _req: fake_flow)

    with pytest.raises(ProblemException):
        await auth_cards_public.start_card_login(
            slug="oidc-card",
            request=req,
            session=fake_session,
        )

    assert len(caplog.records) >= 2
    for record in caplog.records:
        rendered = record.getMessage()
        assert "\r" not in rendered
        assert "\n" not in rendered
        assert "FORGED_ENTRY" in rendered or "line2" in rendered


def test_pdf_indirect_ref_parser_linear_on_adversarial_comments() -> None:
    """Parse PDF indirect references in O(n) time without catastrophic regex backtracking."""
    assert _fullmatch_indirect_ref(b"12 0 R") == (12, 0)
    assert _fullmatch_indirect_ref(b"12 % comment\r\n 0\tR") == (12, 0)
    assert _match_indirect_ref(b"4 1 R /Type") == (4, 1, 5)
    assert _fullmatch_indirect_ref(b"12 0 Rextra") is None
    assert _fullmatch_indirect_ref(b"12 0 R trailing") is None

    payload_a = b"1" + b"%a" * 50_000
    payload_b = b"1 " + b"%x\n" * 25_000 + b"2"

    start = time.monotonic()
    assert _fullmatch_indirect_ref(payload_a) is None
    assert _fullmatch_indirect_ref(payload_b) is None
    elapsed = time.monotonic() - start
    assert elapsed < 0.5


def test_csrf_rejects_fallback_cookie_and_http_origin_over_https(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Deny kb_csrf fallback and http:// origin downgrade on HTTPS requests."""
    monkeypatch.delenv("KANBAN_PUBLIC_ORIGIN", raising=False)
    monkeypatch.delenv("KB_PUBLIC_ORIGIN", raising=False)
    monkeypatch.setattr("kanban.auth.sessions.cookies._is_https_public_origin", lambda _req: False)

    https_req = _make_starlette_request(
        scheme="https",
        headers=[
            (b"host", b"kanban.example.com"),
            (b"cookie", f"{FALLBACK_CSRF_COOKIE_NAME}=tok123".encode("ascii")),
            (CSRF_HEADER_NAME.lower().encode("ascii"), b"tok123"),
        ],
    )
    assert extract_csrf_cookie(https_req) is None
    allowed_https = _get_allowed_origins(https_req, None)
    assert any(o == "https://kanban.example.com" for o in allowed_https)
    assert "http://kanban.example.com" not in allowed_https

    https_host_cookie_req = _make_starlette_request(
        scheme="https",
        headers=[
            (b"host", b"kanban.example.com"),
            (b"cookie", f"{CSRF_COOKIE_NAME}=hosttok".encode("ascii")),
        ],
    )
    assert extract_csrf_cookie(https_host_cookie_req) == "hosttok"

    http_req = _make_starlette_request(
        scheme="http",
        headers=[
            (b"host", b"localhost:8000"),
            (b"cookie", f"{FALLBACK_CSRF_COOKIE_NAME}=localtok".encode("ascii")),
            (CSRF_HEADER_NAME.lower().encode("ascii"), b"localtok"),
        ],
    )
    assert extract_csrf_cookie(http_req) == "localtok"
    allowed_http = _get_allowed_origins(http_req, None)
    assert "http://localhost:8000" in allowed_http


def test_sandbox_nsjail_bin_allowlist_and_probe_symlink_or_fifo(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Restrict --nsjail-bin CLI choices and reject symlink or non-regular binary targets."""
    parser = _build_arg_parser()
    for allowed_bin in _ALLOWED_NSJAIL_BINS:
        parsed = parser.parse_args(["--nsjail-bin", allowed_bin])
        assert parsed.nsjail_bin == allowed_bin

    with pytest.raises(SystemExit):
        parser.parse_args(["--nsjail-bin", "/tmp/evil-nsjail"])

    real_bin = tmp_path / "nsjail"
    real_bin.write_text("#!/bin/sh\n", encoding="utf-8")
    symlink_bin = tmp_path / "nsjail-link"
    symlink_bin.symlink_to(real_bin)

    sym_result = probe_nsjail_userns(nsjail_bin=symlink_bin)
    assert not sym_result.available
    assert sym_result.message is not None
    assert "must not be a symlink" in sym_result.message

    fake_fifo_stat = os.stat_result((stat.S_IFIFO | 0o755, 0, 0, 1, 0, 0, 0, 0, 0, 0))
    monkeypatch.setattr(Path, "stat", lambda _self, **_kw: fake_fifo_stat)
    fifo_result = probe_nsjail_userns(nsjail_bin=real_bin)
    assert not fifo_result.available
    assert fifo_result.message is not None
    assert "must be a regular file" in fifo_result.message


def test_zip_packaging_round_trip_and_security_guards() -> None:
    """Validate AE-2 archive round-trip plus traversal, duplicate, tamper, and bomb checks."""
    archive = create_aes256_zip(
        [("dir/a.txt", b"alpha"), ("b.txt", b"beta")],
        "StrongPass!23",
    )
    extracted = read_aes256_zip(archive, "StrongPass!23")
    assert extracted == {"dir/a.txt": b"alpha", "b.txt": b"beta"}

    # Single-file legacy call signature + wrong password check
    single = create_aes256_zip("single.csv", "hello", "StrongPass!23")
    assert read_aes256_zip(single, "StrongPass!23") == {"single.csv": b"hello"}
    with pytest.raises(ValueError, match="Incorrect password"):
        read_aes256_zip(single, "WrongPass!99")

    with pytest.raises(ValueError, match="Password cannot be empty"):
        create_aes256_zip("single.csv", b"data", "")

    with pytest.raises(ValueError, match="Duplicate ZIP entry filename"):
        create_aes256_zip([("a.txt", b"1"), ("a.txt", b"2")], "StrongPass!23")

    bad_entries = (
        "",
        "../escape.txt",
        "/abs.txt",
        "a\\b.txt",
        "C:drive.txt",
        "a/./b",
        "x\x00y",
    )
    for bad_entry in bad_entries:
        with pytest.raises(ValueError, match="ZIP entry filename"):
            _validate_zip_entry_name(bad_entry)

    # Corrupt HMAC tag (last 10 bytes before central directory -> flip byte near payload end)
    eocd_idx = single.rfind(b"\x50\x4b\x05\x06")
    cd_offset = struct.unpack("<I", single[eocd_idx + 16 : eocd_idx + 20])[0]
    tampered = bytearray(single)
    tampered[cd_offset - 1] ^= 0xFF
    with pytest.raises(ValueError, match="Authentication code verification failed"):
        read_aes256_zip(bytes(tampered), "StrongPass!23")

    # Truncated archive
    with pytest.raises(ValueError, match="header too short"):
        read_aes256_zip(b"short", "StrongPass!23")

    # Inflated CD uncomp_size exceeding MAX_UNCOMPRESSED_SIZE must fail before decryption
    bomb_cd = bytearray(single)
    struct.pack_into("<I", bomb_cd, cd_offset + 24, MAX_UNCOMPRESSED_SIZE + 1)
    with pytest.raises(ValueError, match="uncompressed size exceeds limit"):
        read_aes256_zip(bytes(bomb_cd), "StrongPass!23")


def test_csv_aes_zip_sha1_fallback_compatibility() -> None:
    """Decrypt legacy SHA-1 WinZip AE-2 archives cleanly and reject wrong password."""
    pw = "StrongLegacyPass!123"
    legacy_sha1_zip = create_aes256_zip("export.csv", b"id,title\n1,hello\n", pw)
    decrypted = extract_winzip_aes256_zip(legacy_sha1_zip, pw)
    assert decrypted == {"export.csv": b"id,title\n1,hello\n"}

    with pytest.raises(InvalidPasswordError):
        extract_winzip_aes256_zip(legacy_sha1_zip, "WrongLegacyPass!123")


def test_zip_packaging_corrupt_headers_and_size_mismatch() -> None:
    """Exercise corrupt central directory, local header, payload bounds, and size checks."""
    archive = create_aes256_zip([("a.txt", b"hello"), ("b.txt", b"world")], "StrongPass!23")
    eocd_idx = archive.rfind(b"\x50\x4b\x05\x06")
    cd_offset = struct.unpack("<I", archive[eocd_idx + 16 : eocd_idx + 20])[0]

    # Truncated central directory entry (claim 3 entries)
    trunc_cd = bytearray(archive)
    struct.pack_into("<H", trunc_cd, eocd_idx + 10, 3)
    with pytest.raises(ValueError, match="truncated central directory entry"):
        read_aes256_zip(bytes(trunc_cd), "StrongPass!23")

    # Invalid central directory signature
    bad_sig = bytearray(archive)
    struct.pack_into("<I", bad_sig, cd_offset, 0xDEADBEEF)
    with pytest.raises(ValueError, match="invalid central directory signature"):
        read_aes256_zip(bytes(bad_sig), "StrongPass!23")

    # CD entry filename/extra/comment bounds overflow
    bad_fn_len = bytearray(archive)
    struct.pack_into("<H", bad_fn_len, cd_offset + 28, 9999)
    with pytest.raises(ValueError, match="central directory entry exceeds archive bounds"):
        read_aes256_zip(bytes(bad_fn_len), "StrongPass!23")

    # Duplicate ZIP entry filename in CD
    dup_cd = bytearray(archive)
    b_idx = dup_cd.rfind(b"b.txt")
    dup_cd[b_idx : b_idx + 5] = b"a.txt"
    with pytest.raises(ValueError, match="Duplicate ZIP entry filename"):
        read_aes256_zip(bytes(dup_cd), "StrongPass!23")

    # Local header offset out of bounds
    bad_loc_off = bytearray(archive)
    struct.pack_into("<I", bad_loc_off, cd_offset + 42, len(archive) - 5)
    with pytest.raises(ValueError, match="local header out of bounds"):
        read_aes256_zip(bytes(bad_loc_off), "StrongPass!23")

    # Payload extends beyond archive bounds
    bad_comp_big = bytearray(archive)
    struct.pack_into("<I", bad_comp_big, cd_offset + 20, len(archive))
    with pytest.raises(ValueError, match="payload extends beyond archive bounds"):
        read_aes256_zip(bytes(bad_comp_big), "StrongPass!23")

    # Payload too short (< AE2 header+tag bytes)
    bad_comp_short = bytearray(archive)
    struct.pack_into("<I", bad_comp_short, cd_offset + 20, 4)
    with pytest.raises(ValueError, match="Payload too short"):
        read_aes256_zip(bytes(bad_comp_short), "StrongPass!23")

    # Decrypted payload size mismatch (HMAC valid, uncomp_size tampered)
    single = create_aes256_zip("only.txt", b"hello", "StrongPass!23")
    s_eocd = single.rfind(b"\x50\x4b\x05\x06")
    s_cd = struct.unpack("<I", single[s_eocd + 16 : s_eocd + 20])[0]
    size_mismatch = bytearray(single)
    struct.pack_into("<I", size_mismatch, s_cd + 24, 99)
    with pytest.raises(ValueError, match="Decrypted payload size mismatch"):
        read_aes256_zip(bytes(size_mismatch), "StrongPass!23")
