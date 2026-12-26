"""ASGI application for serving pre-compressed single page applications.

Implements encoding negotiation (Brotli, Gzip, Identity), strict path traversal
defense, SPA fallback routing, asset caching headers, and ETag revalidation.
"""

from __future__ import annotations

import asyncio
import hashlib
import mimetypes
import urllib.parse
from dataclasses import dataclass
from pathlib import Path
from typing import TYPE_CHECKING, BinaryIO, Final

from starlette.datastructures import Headers

if TYPE_CHECKING:
    from starlette.types import Receive, Scope, Send

_CHUNK_SIZE: Final[int] = 64 * 1024
_MAX_FILE_SIZE: Final[int] = 50 * 1024 * 1024
_MAX_ETAG_CACHE_ENTRIES: Final[int] = 2048

_EXPLICIT_MIME_TYPES: Final[dict[str, str]] = {
    ".js": "text/javascript; charset=utf-8",
    ".css": "text/css; charset=utf-8",
    ".html": "text/html; charset=utf-8",
    ".svg": "image/svg+xml",
    ".json": "application/json",
    ".wasm": "application/wasm",
    ".woff2": "font/woff2",
    ".webmanifest": "application/manifest+json",
}


def _parse_accept_encoding(header: str) -> dict[str, float]:
    """Parse Accept-Encoding header into encoding name to q-value mapping."""
    result: dict[str, float] = {}
    for raw_part in header.split(","):
        part = raw_part.strip()
        if not part:
            continue
        if ";" in part:
            enc, q_part = part.split(";", 1)
            enc = enc.strip().lower()
            q_val = 1.0
            for raw_item in q_part.split(";"):
                item = raw_item.strip()
                if item.startswith("q="):
                    try:
                        q_val = float(item[2:])
                    except ValueError:
                        q_val = 0.0
            result[enc] = q_val
        else:
            result[part.lower()] = 1.0
    return result


@dataclass(frozen=True, slots=True)
class _AssetResponseMeta:
    """Resolved response metadata shared between header builder and body sender."""

    file_size: int
    etag: str
    cache_control: str
    content_encoding: str | None


def _compute_sha16_chunked(file_path: Path) -> str:
    """Compute truncated SHA-256 hex digest over file contents in bounded chunks."""
    digest = hashlib.sha256()
    with file_path.open("rb") as fh:
        while chunk := fh.read(_CHUNK_SIZE):
            digest.update(chunk)
    return digest.hexdigest()[:16]


class PrecompressedSPAStaticApp:
    """Pure ASGI application serving pre-compressed static assets and SPA fallback."""

    def __init__(self, dist_dir: Path) -> None:
        """Initialize static application with root distribution directory."""
        self.dist_dir = dist_dir
        self._etag_cache: dict[tuple[Path, str], tuple[int, int, str]] = {}

    _FORBIDDEN_ENCODED_TRAVERSAL: Final[tuple[str, ...]] = ("%2e", "%2f", "%5c", "%00")

    def _is_safe_path(self, unquoted_path: str, raw_path: str = "") -> bool:
        """Verify path lacks null bytes, backslashes, encoded traversal, or dot segments."""
        candidates = [unquoted_path]
        if raw_path and raw_path != unquoted_path:
            candidates.append(raw_path)

        seeds = list(candidates)
        for seed in seeds:
            cur = seed
            if any(tok in cur.lower() for tok in self._FORBIDDEN_ENCODED_TRAVERSAL):
                return False
            for _ in range(4):
                nxt = urllib.parse.unquote(cur)
                if nxt == cur:
                    break
                if any(tok in nxt.lower() for tok in self._FORBIDDEN_ENCODED_TRAVERSAL):
                    return False
                candidates.append(nxt)
                cur = nxt

        for candidate in candidates:
            if "\x00" in candidate or "\\" in candidate:
                return False
            segments = [seg for seg in candidate.split("/") if seg]
            if any(seg == ".." or seg.startswith(".") for seg in segments):
                return False
        return True

    def _resolve_file(self, unquoted_path: str, raw_path: str) -> tuple[Path | None, bool]:
        """Resolve requested file safely within dist_dir or resolve SPA fallback index.html."""
        clean_path = unquoted_path.lstrip("/")
        target_path = (self.dist_dir / clean_path) if clean_path else (self.dist_dir / "index.html")

        if target_path.is_file():
            try:
                resolved = target_path.resolve(strict=True)
            except (OSError, RuntimeError):
                return None, False
            else:
                if resolved.is_relative_to(self.dist_dir.resolve()):
                    return resolved, False
                return None, False

        fallback = self._resolve_spa_fallback(unquoted_path, raw_path)
        if fallback is not None:
            return fallback, True
        return None, False

    def _resolve_spa_fallback(self, unquoted_path: str, raw_path: str) -> Path | None:
        """Resolve index.html fallback for extensionless non-reserved paths."""
        segments = [s for s in unquoted_path.split("/") if s]
        last_segment = segments[-1] if segments else ""
        disallowed_prefixes = (
            "/api",
            "/ws",
            "/sse",
            "/mcp",
            "/.well-known",
            "/oauth",
            "/internal",
            "/llms.txt",
            "/llms-full.txt",
            "/llms-skills",
            "/llms-setup.txt",
            "/llms-setup",
            "/robots.txt",
        )
        is_oauth_device_spa = (
            raw_path == "/oauth/device"
            or raw_path.startswith("/oauth/device/")
            or unquoted_path == "/oauth/device"
            or unquoted_path.startswith("/oauth/device/")
        )
        is_reserved = not is_oauth_device_spa and any(
            candidate == p or candidate.startswith(p + "/")
            for candidate in (unquoted_path, raw_path)
            for p in disallowed_prefixes
        )

        if "." in last_segment or any(seg.startswith(".") for seg in segments) or is_reserved:
            return None

        index_path = self.dist_dir / "index.html"
        if not index_path.is_file():
            return None

        try:
            resolved_index = index_path.resolve(strict=True)
        except (OSError, RuntimeError):
            return None
        else:
            if resolved_index.is_relative_to(self.dist_dir.resolve()):
                return resolved_index
            return None

    def _validate_variant(self, candidate: Path, dist_root: Path) -> Path | None:
        """Verify compressed variant is a regular file within dist_root and _MAX_FILE_SIZE."""
        if not candidate.is_file():
            return None
        try:
            resolved = candidate.resolve(strict=True)
            if not resolved.is_relative_to(dist_root):
                return None
            if resolved.stat().st_size > _MAX_FILE_SIZE:
                return None
        except (OSError, RuntimeError):
            return None
        return resolved

    def _select_encoding(
        self, file_path: Path, encodings: dict[str, float]
    ) -> tuple[Path, str | None]:
        """Select best pre-compressed variant according to accepted encodings."""
        try:
            dist_root = self.dist_dir.resolve()
        except (OSError, RuntimeError):
            return file_path, None

        if encodings.get("br", 0.0) > 0:
            resolved_br = self._validate_variant(Path(str(file_path) + ".br"), dist_root)
            if resolved_br is not None:
                return resolved_br, "br"
        if encodings.get("gzip", 0.0) > 0:
            resolved_gz = self._validate_variant(Path(str(file_path) + ".gz"), dist_root)
            if resolved_gz is not None:
                return resolved_gz, "gzip"
        return file_path, None

    def _get_cache_control(
        self, file_path: Path, unquoted_path: str, *, is_spa_fallback: bool
    ) -> str:
        """Determine Cache-Control header based on file type and path."""
        if is_spa_fallback or file_path.name == "index.html":
            return "no-cache"
        if unquoted_path in ("/manifest.json", "/manifest.webmanifest") or file_path.name in (
            "manifest.json",
            "manifest.webmanifest",
        ):
            return "public, max-age=86400"
        if unquoted_path.startswith("/assets/"):
            return "public, max-age=31536000, immutable"
        return "no-cache"

    def _is_not_modified(self, if_none_match: str | None, etag: str) -> bool:
        """Check whether If-None-Match matches the current ETag."""
        if not if_none_match:
            return False
        candidate = if_none_match.strip()
        if candidate in (etag, "*"):
            return True
        return etag in [item.strip() for item in candidate.split(",")]

    async def _send_response(
        self,
        send: Send,
        status: int,
        headers: list[tuple[bytes, bytes]],
        body: bytes = b"",
    ) -> None:
        """Send complete single-chunk HTTP response."""
        await send(
            {
                "type": "http.response.start",
                "status": status,
                "headers": headers,
            }
        )
        await send({"type": "http.response.body", "body": body})

    async def _send_404(self, send: Send) -> None:
        """Send 404 Not Found plain text response."""
        await self._send_response(
            send,
            status=404,
            headers=[(b"content-type", b"text/plain; charset=utf-8")],
            body=b"Not Found",
        )

    async def _send_method_not_allowed(self, send: Send) -> None:
        """Send 405 Method Not Allowed response with Allow header."""
        await self._send_response(
            send,
            status=405,
            headers=[
                (b"content-type", b"text/plain; charset=utf-8"),
                (b"allow", b"GET, HEAD"),
            ],
            body=b"Method Not Allowed",
        )

    async def _send_304(self, send: Send, etag: str, cache_control: str) -> None:
        """Send 304 Not Modified response."""
        await send(
            {
                "type": "http.response.start",
                "status": 304,
                "headers": [
                    (b"etag", etag.encode("ascii")),
                    (b"vary", b"Accept-Encoding"),
                    (b"cache-control", cache_control.encode("ascii")),
                ],
            }
        )
        await send({"type": "http.response.body", "body": b""})

    async def _send_200(
        self,
        send: Send,
        file_bytes: bytes,
        headers: list[tuple[bytes, bytes]],
        *,
        is_head: bool,
    ) -> None:
        """Send 200 OK response with chunked body streaming."""
        await send(
            {
                "type": "http.response.start",
                "status": 200,
                "headers": headers,
            }
        )
        if is_head:
            await send({"type": "http.response.body", "body": b""})
            return

        for offset in range(0, len(file_bytes), _CHUNK_SIZE):
            chunk = file_bytes[offset : offset + _CHUNK_SIZE]
            more_body = (offset + _CHUNK_SIZE) < len(file_bytes)
            await send(
                {
                    "type": "http.response.body",
                    "body": chunk,
                    "more_body": more_body,
                }
            )
        if not file_bytes:
            await send({"type": "http.response.body", "body": b""})

    async def _stream_200_from_handle(
        self,
        send: Send,
        fh: BinaryIO,
        first_chunk: bytes,
        file_size: int,
        headers: list[tuple[bytes, bytes]],
    ) -> None:
        """Stream an already-opened file over ASGI in bounded chunks via worker thread."""
        await send(
            {
                "type": "http.response.start",
                "status": 200,
                "headers": headers,
            }
        )
        bytes_sent = len(first_chunk)
        next_chunk = await asyncio.to_thread(fh.read, _CHUNK_SIZE)
        await send(
            {
                "type": "http.response.body",
                "body": first_chunk,
                "more_body": bool(next_chunk) and bytes_sent < file_size,
            }
        )
        current_chunk = next_chunk
        while current_chunk:
            bytes_sent += len(current_chunk)
            upcoming = await asyncio.to_thread(fh.read, _CHUNK_SIZE)
            await send(
                {
                    "type": "http.response.body",
                    "body": current_chunk,
                    "more_body": bool(upcoming) and bytes_sent < file_size,
                }
            )
            current_chunk = upcoming

    def _store_etag_cache(
        self, cache_key: tuple[Path, str], mtime_ns: int, file_size: int, etag: str
    ) -> None:
        """Record ETag entry with bounded FIFO eviction."""
        if cache_key not in self._etag_cache and len(self._etag_cache) >= _MAX_ETAG_CACHE_ENTRIES:
            oldest_key = next(iter(self._etag_cache))
            self._etag_cache.pop(oldest_key, None)
        self._etag_cache[cache_key] = (mtime_ns, file_size, etag)

    def _build_metadata_headers(
        self,
        file_to_serve: Path,
        unquoted_path: str,
        meta: _AssetResponseMeta,
    ) -> list[tuple[bytes, bytes]]:
        """Assemble HTTP 200 response headers for static assets."""
        suffix = file_to_serve.suffix.lower()
        if unquoted_path in ("/manifest.json", "/manifest.webmanifest") or file_to_serve.name in (
            "manifest.json",
            "manifest.webmanifest",
        ):
            content_type = "application/manifest+json"
        else:
            content_type = _EXPLICIT_MIME_TYPES.get(
                suffix, mimetypes.guess_type(file_to_serve.name)[0] or "application/octet-stream"
            )

        response_headers: list[tuple[bytes, bytes]] = [
            (b"content-type", content_type.encode("ascii")),
            (b"content-length", str(meta.file_size).encode("ascii")),
            (b"etag", meta.etag.encode("ascii")),
            (b"vary", b"Accept-Encoding"),
            (b"cache-control", meta.cache_control.encode("ascii")),
        ]
        if meta.content_encoding:
            response_headers.append((b"content-encoding", meta.content_encoding.encode("ascii")))
        return response_headers

    async def _resolve_etag_and_small_body(
        self,
        actual_file: Path,
        encoding_tag: str,
        mtime_ns: int,
        file_size: int,
        *,
        is_head: bool,
    ) -> tuple[str, bytes | None]:
        """Return cached or freshly hashed ETag, plus buffered body for small GETs."""
        cache_key = (actual_file, encoding_tag)
        cached = self._etag_cache.get(cache_key)
        if cached is not None and cached[0] == mtime_ns and cached[1] == file_size:
            return cached[2], None

        if not is_head and file_size <= _CHUNK_SIZE:
            small_body = await asyncio.to_thread(actual_file.read_bytes)
            sha16 = hashlib.sha256(small_body).hexdigest()[:16]
            etag = f'"{sha16}-{encoding_tag}"'
            self._store_etag_cache(cache_key, mtime_ns, file_size, etag)
            return etag, small_body

        sha16 = await asyncio.to_thread(_compute_sha16_chunked, actual_file)
        etag = f'"{sha16}-{encoding_tag}"'
        self._store_etag_cache(cache_key, mtime_ns, file_size, etag)
        return etag, None

    async def _serve_large_file(
        self,
        send: Send,
        actual_file: Path,
        file_size: int,
        response_headers: list[tuple[bytes, bytes]],
    ) -> None:
        """Stream a file exceeding _CHUNK_SIZE off the event loop with pre-header open check."""
        try:
            fh = await asyncio.to_thread(actual_file.open, "rb")
        except OSError:
            await self._send_404(send)
            return

        try:
            first_chunk = await asyncio.to_thread(fh.read, _CHUNK_SIZE)
        except OSError:
            await asyncio.to_thread(fh.close)
            await self._send_404(send)
            return

        try:
            await self._stream_200_from_handle(send, fh, first_chunk, file_size, response_headers)
        finally:
            await asyncio.to_thread(fh.close)

    async def _send_body_response(
        self,
        send: Send,
        actual_file: Path,
        small_body: bytes | None,
        file_size: int,
        response_headers: list[tuple[bytes, bytes]],
    ) -> None:
        """Send buffered small GET or stream large GET response off the event loop."""
        if file_size <= _CHUNK_SIZE:
            try:
                body = (
                    small_body
                    if small_body is not None
                    else await asyncio.to_thread(actual_file.read_bytes)
                )
            except OSError:
                await self._send_404(send)
                return
            await self._send_200(send, body, response_headers, is_head=False)
            return

        await self._serve_large_file(send, actual_file, file_size, response_headers)

    async def _serve_file(
        self,
        scope: Scope,
        send: Send,
        file_to_serve: Path,
        unquoted_path: str,
        *,
        is_spa_fallback: bool,
    ) -> None:
        """Read and stream file content with content negotiation and ETag headers."""
        headers = Headers(scope=scope)
        encodings = _parse_accept_encoding(headers.get("accept-encoding", ""))
        actual_file, content_encoding = self._select_encoding(file_to_serve, encodings)

        try:
            st = await asyncio.to_thread(actual_file.stat)
        except OSError:
            await self._send_404(send)
            return

        file_size = st.st_size
        if file_size > _MAX_FILE_SIZE:
            await self._send_404(send)
            return

        encoding_tag = content_encoding or "identity"
        is_head = scope.get("method") == "HEAD"

        try:
            etag, small_body = await self._resolve_etag_and_small_body(
                actual_file,
                encoding_tag,
                st.st_mtime_ns,
                file_size,
                is_head=is_head,
            )
        except OSError:
            await self._send_404(send)
            return

        cache_control = self._get_cache_control(
            file_to_serve, unquoted_path, is_spa_fallback=is_spa_fallback
        )
        if self._is_not_modified(headers.get("if-none-match"), etag):
            await self._send_304(send, etag, cache_control)
            return

        meta = _AssetResponseMeta(
            file_size=file_size,
            etag=etag,
            cache_control=cache_control,
            content_encoding=content_encoding,
        )
        response_headers = self._build_metadata_headers(file_to_serve, unquoted_path, meta)
        if is_head:
            await self._send_200(send, b"", response_headers, is_head=True)
            return

        await self._send_body_response(
            send,
            actual_file,
            small_body,
            file_size,
            response_headers,
        )

    async def __call__(self, scope: Scope, receive: Receive, send: Send) -> None:
        """Process incoming ASGI request, serving pre-compressed assets or SPA fallback."""
        del receive
        if scope["type"] != "http":
            return

        method = scope.get("method", "GET")
        if method not in ("GET", "HEAD"):
            await self._send_method_not_allowed(send)
            return

        raw_path = scope.get("path", "/")
        unquoted_path = urllib.parse.unquote(raw_path)

        if not self._is_safe_path(unquoted_path, raw_path=raw_path):
            await self._send_404(send)
            return

        file_to_serve, is_spa_fallback = self._resolve_file(unquoted_path, raw_path)
        if file_to_serve is None:
            await self._send_404(send)
            return

        try:
            if file_to_serve.stat().st_size > _MAX_FILE_SIZE:
                await self._send_404(send)
                return
        except OSError:
            await self._send_404(send)
            return

        await self._serve_file(
            scope,
            send,
            file_to_serve,
            unquoted_path,
            is_spa_fallback=is_spa_fallback,
        )
