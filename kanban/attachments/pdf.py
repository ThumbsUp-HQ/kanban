# Copyright 2026 Kanban Platform Contributors
# Apache-2.0 License. See LICENSE for details.
"""Deterministic PDF validation and active-content rejection engine (KAN-81 / KAN-673).

Implements Method A: Quarantined CAS + Bounded Subprocess Structural Active-Content
Rejection + Forced-Download UX.

Guarantees:
- Zero new external runtime dependencies (Python 3.12 stdlib zlib, base64, hashlib).
- Offset 0 header validation (%PDF-1. or %PDF-2., len >= 8).
- Payload size cap <= 25 MiB.
- Decompression bomb defense: max 100x expansion ratio, max 50 MiB per stream,
  max 100 MiB total decompressed bytes, max 50,000 objects, max filter chain depth 4.
- Normalized #XX hex name resolution prior to forbidden key inspection.
- Pre-stream and inline PDF comment handling (%...) so comments never mask streams or URIs.
- Full stream filter chain decoding (/FlateDecode, /ASCIIHexDecode, /ASCII85Decode,
  /LZWDecode, /RunLengthDecode, and filter arrays) with fail-closed rejection of
  unsupported or unknown filters (e.g., /Crypt).
- Indirect /URI N M R object reference resolution across direct objects and /ObjStm streams.
- Rejection of active content: /JS, /JavaScript, /AA, /OpenAction, /Launch,
  /EmbeddedFiles, /RichMedia, /XFA, /GoToR, /SubmitForm, /ImportData, /Encrypt,
  and non-https / UNC /URI destinations with HTTP 422 UNSAFE_PDF_CONTENT.
- Extraction of verified document page_count.
- Bounded subprocess execution (timeout <= 3.0s, in-worker POSIX rlimits without
  thread-unsafe preexec_fn, and bounded concurrency via Semaphore(4)).
"""

from __future__ import annotations

import base64
import json
import logging
import re
import subprocess
import sys
import zlib
from dataclasses import dataclass
from hashlib import sha256
from typing import TYPE_CHECKING, Final, NoReturn

if TYPE_CHECKING:
    import asyncio
    import threading
    from collections.abc import Callable

    import anyio.to_thread

    from kanban.api.problems import ProblemException

    _PDF_SEMAPHORE: asyncio.Semaphore
    _SUBPROCESS_SEMAPHORE: threading.BoundedSemaphore
elif __name__ == "__main__":

    class ProblemException(Exception):  # noqa: N818
        """Lightweight stdlib error avoiding FastAPI/SQLAlchemy imports in child worker."""

        def __init__(self, *, code: str, status: int, title: str, detail: str) -> None:
            """Store RFC 7807 error metadata for JSON serialization to parent."""
            super().__init__(detail)
            self.code = code
            self.status = status
            self.title = title
            self.detail = detail
else:
    import asyncio
    import threading

    import anyio.to_thread

    from kanban.api.problems import ProblemException

try:
    import resource
except ImportError:  # pragma: no cover
    resource = None  # type: ignore[assignment]

logger = logging.getLogger(__name__)

MAX_PDF_BYTES: Final[int] = 26_214_400  # 25 MiB exact
MAX_DECOMPRESSED_STREAM_BYTES: Final[int] = 52_428_800  # 50 MiB
MAX_DECOMPRESSED_TOTAL_BYTES: Final[int] = 104_857_600  # 100 MiB
MAX_FLATE_EXPANSION_RATIO: Final[float] = 100.0
MAX_PDF_OBJECTS: Final[int] = 50_000
MAX_FILTER_CHAIN_DEPTH: Final[int] = 4
MAX_INDIRECT_REF_DEPTH: Final[int] = 8
MAX_DECODE_STEPS: Final[int] = 1_000_000
MAX_CONCURRENT_PDF_VALIDATIONS: Final[int] = 4
SUBPROCESS_TIMEOUT_SECONDS: Final[float] = 3.0
MIN_PDF_HEADER_LEN: Final[int] = 8
DEFAULT_AS_LIMIT_BYTES: Final[int] = 512 * 1024 * 1024
DEFAULT_CPU_LIMIT_SECONDS: Final[int] = 5
DEFAULT_FSIZE_LIMIT_BYTES: Final[int] = 0
DEFAULT_NOFILE_LIMIT: Final[int] = 64
DEFAULT_CORE_LIMIT_BYTES: Final[int] = 0

_HTTP_UNSAFE_STATUS: Final[int] = 422
_HTTP_TOO_LARGE_STATUS: Final[int] = 413
_FLATE_CHUNK_SIZE: Final[int] = 65_536
_RLE_EOD_MARKER: Final[int] = 128
_RLE_REPEAT_BASE: Final[int] = 257
_LZW_CLEAR_CODE: Final[int] = 256
_LZW_EOD_CODE: Final[int] = 257
_LZW_FIRST_NEW_CODE: Final[int] = 258
_LZW_MAX_TABLE_SIZE: Final[int] = 4096
_LZW_INITIAL_BITS: Final[int] = 9
_LZW_BITS_10: Final[int] = 10
_LZW_BITS_11: Final[int] = 11
_LZW_MAX_BITS: Final[int] = 12
_LZW_EARLY_510: Final[int] = 510
_LZW_EARLY_1022: Final[int] = 1022
_LZW_EARLY_2046: Final[int] = 2046
_LZW_LATE_511: Final[int] = 511
_LZW_LATE_1023: Final[int] = 1023
_LZW_LATE_2047: Final[int] = 2047
_MIN_HEX_DICT_LEN: Final[int] = 2
_PAIR_STEP: Final[int] = 2

_PDF_WS_BYTES: Final[bytes] = b" \t\r\n\x00\x0c"
_PDF_WS_STR_CHARS: Final[set[int]] = set(_PDF_WS_BYTES)

if __name__ != "__main__":
    _PDF_SEMAPHORE = asyncio.Semaphore(MAX_CONCURRENT_PDF_VALIDATIONS)
    _SUBPROCESS_SEMAPHORE = threading.BoundedSemaphore(MAX_CONCURRENT_PDF_VALIDATIONS)

FORBIDDEN_NAME_SET: Final[frozenset[bytes]] = frozenset(
    {
        b"JS",
        b"JavaScript",
        b"AA",
        b"OpenAction",
        b"Launch",
        b"EmbeddedFiles",
        b"RichMedia",
        b"XFA",
        b"GoToR",
        b"SubmitForm",
        b"ImportData",
        b"Encrypt",
    }
)

SUPPORTED_FILTER_SET: Final[frozenset[bytes]] = frozenset(
    {
        b"FlateDecode",
        b"Fl",
        b"ASCIIHexDecode",
        b"AHx",
        b"ASCII85Decode",
        b"A85",
        b"LZWDecode",
        b"LZW",
        b"RunLengthDecode",
        b"RL",
    }
)

_STREAM_SCAN_RE: Final[re.Pattern[bytes]] = re.compile(
    rb"%[^\r\n]*|<<|>>|\(|<(?![<])|\bstream[ \t]*(?:\r\n|\n|\r)"
)
_COMMENT_OR_PAREN_RE: Final[re.Pattern[bytes]] = re.compile(rb"\(|%[^\r\n]*")
_DICT_TOKEN_RE: Final[re.Pattern[bytes]] = re.compile(
    rb"%[^\r\n]*|<<|>>|\[|\]|\(|<(?![<])|/([^\s\x00()<>{}\[\]/%]+)|([^\s\x00()<>{}\[\]/%]+)"
)
_LENGTH_INT_RE: Final[re.Pattern[bytes]] = re.compile(rb"/Length\s+(\d+)\b(?!\s+\d+\s+R)")
_OBJ_START_RE: Final[re.Pattern[bytes]] = re.compile(rb"\b(\d+)\s+(\d+)\s+obj\b")
_ENDOBJ_RE: Final[re.Pattern[bytes]] = re.compile(rb"\bendobj\b")
_ENDSTREAM_RE: Final[re.Pattern[bytes]] = re.compile(rb"(?:\r\n|\n|\r)?endstream")
_ENDSTREAM_WITH_WS_RE: Final[re.Pattern[bytes]] = re.compile(rb"[ \t]*(?:\r\n|\n|\r)?endstream")
_NAME_RE: Final[re.Pattern[bytes]] = re.compile(rb"/([^\s\x00()<>{}\[\]/%]+)")


@dataclass(frozen=True, slots=True)
class PdfValidationResult:
    """Sanitized and verified PDF document metadata."""

    clean_bytes: bytes
    content_type: str
    byte_size: int
    blob_sha256: bytes
    page_count: int | None


def _raise_unsafe_pdf(detail: str) -> NoReturn:
    """Raise canonical HTTP 422 UNSAFE_PDF_CONTENT ProblemException."""
    raise ProblemException(
        code="UNSAFE_PDF_CONTENT",
        status=_HTTP_UNSAFE_STATUS,
        title="Unsafe PDF Content",
        detail=detail,
    )


def decode_pdf_name(name_bytes: bytes) -> bytes:
    """Decode PDF #XX hex-encoded bytes in a name token."""

    def _replace_hex(match: re.Match[bytes]) -> bytes:
        return bytes([int(match.group(1), 16)])

    return re.sub(rb"#([0-9a-fA-F]{2})", _replace_hex, name_bytes)


def _unescape_pdf_literal_string(s: bytes) -> bytes:
    r"""Unescape PDF literal string escape sequences (octal \ddd, \n, \r, \t, etc.)."""

    def repl(m: re.Match[bytes]) -> bytes:
        seq = m.group(0)
        tail = seq[1:]
        if tail.isdigit():
            try:
                return bytes([int(tail, 8)])
            except (ValueError, OverflowError):
                return seq
        escape_map = {
            b"n": b"\n",
            b"r": b"\r",
            b"t": b"\t",
            b"b": b"\b",
            b"f": b"\f",
            b"(": b"(",
            b")": b")",
            b"\\": b"\\",
        }
        return escape_map.get(tail, tail)

    return re.sub(rb"\\([0-7]{1,3}|[nrtbf()\\\/])", repl, s)


def _parse_pdf_literal_string(data: bytes, start_pos: int) -> tuple[bytes, int]:
    """Parse a balanced PDF literal string starting with '(' handling escapes."""
    depth = 0
    i = start_pos
    escaped = False
    while i < len(data):
        b = data[i]
        if escaped:
            escaped = False
            i += 1
            continue
        if b == ord("\\"):
            escaped = True
            i += 1
            continue
        if b == ord("("):
            depth += 1
        elif b == ord(")"):
            depth -= 1
            if depth == 0:
                return data[start_pos : i + 1], i + 1
        i += 1
    return data[start_pos:], len(data)


def _strip_pdf_comments(data: bytes) -> bytes:
    """Strip PDF %... comments outside literal strings."""
    out: list[bytes] = []
    pos = 0
    n = len(data)
    while pos < n:
        match = _COMMENT_OR_PAREN_RE.search(data, pos)
        if match is None:
            out.append(data[pos:])
            break
        out.append(data[pos : match.start()])
        if match.group(0) == b"(":
            lit, end_pos = _parse_pdf_literal_string(data, match.start())
            if end_pos == n and not lit.endswith(b")"):
                out.append(b"(")
                pos = match.start() + 1
            else:
                out.append(lit)
                pos = end_pos
        else:
            pos = match.end()
    return b"".join(out)


def _skip_ws_and_comments(data: bytes, pos: int) -> int:
    """Advance pos past PDF whitespace and %... comments."""
    n = len(data)
    while pos < n:
        while pos < n and data[pos] in _PDF_WS_STR_CHARS:
            pos += 1
        if pos < n and data[pos] == ord("%"):
            nl = data.find(b"\n", pos + 1)
            cr = data.find(b"\r", pos + 1)
            candidates = [idx for idx in (nl, cr) if idx != -1]
            if not candidates:
                return n
            pos = min(candidates) + 1
            continue
        break
    return pos


_ASCII_ZERO: Final[int] = ord("0")
_ASCII_NINE: Final[int] = ord("9")
_ASCII_UPPER_A: Final[int] = ord("A")
_ASCII_UPPER_Z: Final[int] = ord("Z")
_ASCII_LOWER_A: Final[int] = ord("a")
_ASCII_LOWER_Z: Final[int] = ord("z")
_ASCII_UNDERSCORE: Final[int] = ord("_")
_ASCII_UPPER_R: Final[int] = ord("R")


def _is_word_byte(byte_val: int) -> bool:
    return (
        _ASCII_ZERO <= byte_val <= _ASCII_NINE
        or _ASCII_UPPER_A <= byte_val <= _ASCII_UPPER_Z
        or _ASCII_LOWER_A <= byte_val <= _ASCII_LOWER_Z
        or byte_val == _ASCII_UNDERSCORE
    )


def _match_indirect_ref(data: bytes, pos: int = 0) -> tuple[int, int, int] | None:
    r"""Linear-time parser matching ``<obj> <gen> R\b`` with PDF whitespace/comments."""
    n = len(data)
    d1_start = pos
    while pos < n and _ASCII_ZERO <= data[pos] <= _ASCII_NINE:
        pos += 1
    if pos == d1_start:
        return None
    obj_num = int(data[d1_start:pos])

    after_ws1 = _skip_ws_and_comments(data, pos)
    if after_ws1 == pos:
        return None

    d2_start = after_ws1
    pos = d2_start
    while pos < n and _ASCII_ZERO <= data[pos] <= _ASCII_NINE:
        pos += 1
    if pos == d2_start:
        return None
    gen_num = int(data[d2_start:pos])

    after_ws2 = _skip_ws_and_comments(data, pos)
    if after_ws2 == pos or after_ws2 >= n or data[after_ws2] != _ASCII_UPPER_R:
        return None

    end_pos = after_ws2 + 1
    if end_pos < n and _is_word_byte(data[end_pos]):
        return None
    return (obj_num, gen_num, end_pos)


def _fullmatch_indirect_ref(data: bytes) -> tuple[int, int] | None:
    """Return ``(obj_num, gen_num)`` only if the entire buffer is an indirect ref."""
    matched = _match_indirect_ref(data, 0)
    if matched is not None and matched[2] == len(data):
        return (matched[0], matched[1])
    return None


def check_uri_destination(uri_payload: bytes) -> None:
    """Enforce safe URI destinations (https, mailto, tel).

    Rejects UNC, http, and protocol exploits.
    """
    trimmed = uri_payload.strip()
    if trimmed.startswith(b"<") and trimmed.endswith(b">"):
        hex_str = trimmed[1:-1].strip()
        try:
            url_bytes = bytes.fromhex(hex_str.decode("ascii"))
        except (UnicodeDecodeError, ValueError) as exc:
            raise ProblemException(
                code="UNSAFE_PDF_CONTENT",
                status=_HTTP_UNSAFE_STATUS,
                title="Unsafe PDF Content",
                detail="Malformed hex-encoded /URI target",
            ) from exc
    elif trimmed.startswith(b"(") and trimmed.endswith(b")"):
        url_bytes = _unescape_pdf_literal_string(trimmed[1:-1])
    else:
        url_bytes = _unescape_pdf_literal_string(trimmed)

    url_str = url_bytes.decode("latin-1", errors="replace").strip()
    lower_url = url_str.lower()

    # Reject dangerous protocols and non-safe schemes (allow only https, mailto, tel)
    # Strictly reject http, javascript, data, file, smb, UNC \\
    if (
        lower_url.startswith(("\\", "smb:", "http:", "file:", "javascript:", "data:"))
        or not lower_url.startswith(("https://", "mailto:", "tel:"))
        or "\\\\" in lower_url
    ):
        _raise_unsafe_pdf(f"PDF contains unsafe or non-https /URI destination: {url_str[:64]}")


def _span_containing(
    stream_spans: list[tuple[int, int]],
    offset: int,
) -> tuple[int, int] | None:
    """Return the stream byte span containing offset, if any."""
    for s_start, s_end in stream_spans:
        if s_start <= offset < s_end:
            return (s_start, s_end)
        if s_start > offset:
            break
    return None


def _find_endobj_outside_streams(
    pdf_bytes: bytes,
    search_pos: int,
    stream_spans: list[tuple[int, int]],
) -> int:
    """Locate matching `endobj` outside stream byte spans, or -1 if absent."""
    while True:
        end_m = _ENDOBJ_RE.search(pdf_bytes, search_pos)
        if end_m is None:
            return -1
        containing = _span_containing(stream_spans, end_m.start())
        if containing is None:
            return end_m.start()
        search_pos = containing[1]


def _extract_direct_objects(
    pdf_bytes: bytes,
    stream_spans: list[tuple[int, int]] | None = None,
) -> dict[tuple[int, int], list[bytes]]:
    """Index all direct `N M obj ... endobj` objects outside stream bodies."""
    if stream_spans is None:
        stream_spans = [(s_start, s_end) for _, _, s_start, s_end in _find_stream_spans(pdf_bytes)]

    object_map: dict[tuple[int, int], list[bytes]] = {}
    for m in _OBJ_START_RE.finditer(pdf_bytes):
        if _span_containing(stream_spans, m.start()) is not None:
            continue
        body_start = m.end()
        endobj_start = _find_endobj_outside_streams(pdf_bytes, body_start, stream_spans)
        if endobj_start != -1:
            key = (int(m.group(1)), int(m.group(2)))
            object_map.setdefault(key, []).append(pdf_bytes[body_start:endobj_start])
    return object_map


def _resolve_indirect_values(
    obj_num: int,
    gen_num: int,
    object_map: dict[tuple[int, int], list[bytes]],
    visited: frozenset[tuple[int, int]] = frozenset(),
    depth: int = 0,
) -> list[bytes]:
    """Resolve an indirect PDF object reference (following chained refs fail-closed)."""
    if depth > MAX_INDIRECT_REF_DEPTH:
        _raise_unsafe_pdf(
            f"Indirect object reference chain exceeded depth {MAX_INDIRECT_REF_DEPTH}"
        )
    ref = (obj_num, gen_num)
    if ref in visited:
        _raise_unsafe_pdf(f"Circular indirect object reference detected: {obj_num} {gen_num} R")
    candidates = object_map.get(ref)
    if not candidates:
        _raise_unsafe_pdf(f"PDF contains unresolvable indirect reference: {obj_num} {gen_num} R")

    next_visited = visited | {ref}
    resolved: list[bytes] = []
    for raw_body in candidates:
        cleaned = _strip_pdf_comments(raw_body).strip(_PDF_WS_BYTES)
        if not cleaned:
            _raise_unsafe_pdf(f"Indirect object {obj_num} {gen_num} resolved to empty value")
        ref_match = _fullmatch_indirect_ref(cleaned)
        if ref_match is not None:
            resolved.extend(
                _resolve_indirect_values(
                    ref_match[0],
                    ref_match[1],
                    object_map,
                    next_visited,
                    depth + 1,
                )
            )
        else:
            resolved.append(cleaned)
    return resolved


def _validate_indirect_uri_ref(
    obj_num: int,
    gen_num: int,
    object_map: dict[tuple[int, int], list[bytes]],
) -> None:
    """Resolve indirect /URI N M R target(s) and validate every destination URI."""
    targets = _resolve_indirect_values(obj_num, gen_num, object_map)
    for target in targets:
        if target.startswith(b"("):
            lit_payload, _ = _parse_pdf_literal_string(target, 0)
            check_uri_destination(lit_payload)
        elif target.startswith(b"<") and not target.startswith(b"<<"):
            hex_end = target.find(b">", 1)
            if hex_end == -1:
                _raise_unsafe_pdf("Malformed unclosed hex string in indirect /URI target")
            check_uri_destination(target[: hex_end + 1])
        else:
            _raise_unsafe_pdf(
                f"Indirect /URI reference {obj_num} {gen_num} R did not resolve to a URI string"
            )


def _inspect_uri_target_at(
    data: bytes,
    pos: int,
    lazy_map: dict[tuple[int, int], list[bytes]] | None,
    *,
    resolve_indirect_uris: bool,
) -> dict[tuple[int, int], list[bytes]] | None:
    """Inspect a /URI target starting at `pos` (literal, hex, or indirect N M R)."""
    ch = data[pos]
    if ch == ord("<"):
        if data[pos : pos + 2] == b"<<":
            return lazy_map
        hex_end = data.find(b">", pos + 1)
        if hex_end == -1:
            _raise_unsafe_pdf("Malformed unclosed hex string in /URI target")
        check_uri_destination(data[pos : hex_end + 1])
    elif ch == ord("("):
        literal_payload, _ = _parse_pdf_literal_string(data, pos)
        check_uri_destination(literal_payload)
    elif ch not in (ord("/"), ord(">"), ord("]"), ord(")")):
        ref_match = _match_indirect_ref(data, pos)
        if ref_match is not None and resolve_indirect_uris:
            if lazy_map is None:
                lazy_map = _extract_direct_objects(data)
            _validate_indirect_uri_ref(
                ref_match[0],
                ref_match[1],
                lazy_map,
            )
    return lazy_map


def _scan_buffer_core(
    data: bytes,
    *,
    object_map: dict[tuple[int, int], list[bytes]] | None,
    resolve_indirect_uris: bool,
) -> None:
    """Inspect byte buffer for forbidden keys, direct URIs, and optionally indirect URIs."""
    lazy_map: dict[tuple[int, int], list[bytes]] | None = object_map
    for m in _NAME_RE.finditer(data):
        decoded = decode_pdf_name(m.group(1))
        if decoded in FORBIDDEN_NAME_SET:
            key_name = decoded.decode("latin-1", errors="replace")
            _raise_unsafe_pdf(f"PDF contains forbidden active content dictionary key: /{key_name}")
        if decoded != b"URI":
            continue

        pos = _skip_ws_and_comments(data, m.end())
        if pos < len(data):
            lazy_map = _inspect_uri_target_at(
                data,
                pos,
                lazy_map,
                resolve_indirect_uris=resolve_indirect_uris,
            )


def scan_buffer_for_active_content(
    data: bytes,
    *,
    object_map: dict[tuple[int, int], list[bytes]] | None = None,
) -> None:
    """Inspect byte buffer for forbidden active content dictionary keys and dangerous URIs."""
    _scan_buffer_core(data, object_map=object_map, resolve_indirect_uris=True)


def _check_flate_bounds(stream_len: int, total_len: int, compressed_len: int) -> None:
    """Verify stream decompressed size, total payload size, and expansion ratio."""
    if stream_len > MAX_DECOMPRESSED_STREAM_BYTES:
        _raise_unsafe_pdf("PDF stream exceeds 50 MiB decompressed limit")
    if total_len > MAX_DECOMPRESSED_TOTAL_BYTES:
        _raise_unsafe_pdf("PDF decompressed payload exceeds 100 MiB limit")
    if compressed_len > 0 and (stream_len / compressed_len) > MAX_FLATE_EXPANSION_RATIO:
        ratio = stream_len / compressed_len
        _raise_unsafe_pdf(
            f"Flate decompression ratio {ratio:.1f}x "
            f"exceeds maximum allowed ratio ({MAX_FLATE_EXPANSION_RATIO}x)"
        )


def _check_filter_bounds(
    stream_len: int,
    total_len: int,
    step_input_len: int,
    orig_len: int,
    filter_label: str,
) -> None:
    """Enforce per-stream, total payload, and per-step/overall expansion ratio caps."""
    if stream_len > MAX_DECOMPRESSED_STREAM_BYTES:
        _raise_unsafe_pdf("PDF stream exceeds 50 MiB decompressed limit")
    if total_len > MAX_DECOMPRESSED_TOTAL_BYTES:
        _raise_unsafe_pdf("PDF decompressed payload exceeds 100 MiB limit")
    if step_input_len > 0 and (stream_len / step_input_len) > MAX_FLATE_EXPANSION_RATIO:
        ratio = stream_len / step_input_len
        _raise_unsafe_pdf(
            f"{filter_label} decompression ratio {ratio:.1f}x "
            f"exceeds maximum allowed ratio ({MAX_FLATE_EXPANSION_RATIO}x)"
        )
    if orig_len > 0 and (stream_len / orig_len) > MAX_FLATE_EXPANSION_RATIO:
        ratio = stream_len / orig_len
        _raise_unsafe_pdf(
            f"{filter_label} chained expansion ratio {ratio:.1f}x "
            f"exceeds maximum allowed ratio ({MAX_FLATE_EXPANSION_RATIO}x)"
        )


def _decode_flate_bytes(
    stream_data: bytes,
    total_decompressed: int,
    orig_len: int,
) -> tuple[bytes, int]:
    """Decompress FlateDecode stream bytes with chunked bomb guards."""
    compressed_len = len(stream_data)
    decomp = zlib.decompressobj()
    uncompressed_chunks: list[bytes] = []
    stream_uncompressed_len = 0

    for offset in range(0, compressed_len, _FLATE_CHUNK_SIZE):
        chunk = stream_data[offset : offset + _FLATE_CHUNK_SIZE]
        try:
            out = decomp.decompress(chunk)
        except (zlib.error, ValueError) as exc:
            raise ProblemException(
                code="UNSAFE_PDF_CONTENT",
                status=_HTTP_UNSAFE_STATUS,
                title="Unsafe PDF Content",
                detail=f"Flate decompression error: {exc}",
            ) from exc
        if out:
            stream_uncompressed_len += len(out)
            total_decompressed += len(out)
            _check_flate_bounds(stream_uncompressed_len, total_decompressed, compressed_len)
            _check_filter_bounds(
                stream_uncompressed_len,
                total_decompressed,
                compressed_len,
                orig_len,
                "Flate",
            )
            uncompressed_chunks.append(out)

    try:
        remaining = decomp.flush()
    except (zlib.error, ValueError) as exc:
        raise ProblemException(
            code="UNSAFE_PDF_CONTENT",
            status=_HTTP_UNSAFE_STATUS,
            title="Unsafe PDF Content",
            detail=f"Flate decompression flush error: {exc}",
        ) from exc
    if remaining:
        stream_uncompressed_len += len(remaining)
        total_decompressed += len(remaining)
        _check_flate_bounds(stream_uncompressed_len, total_decompressed, compressed_len)
        _check_filter_bounds(
            stream_uncompressed_len,
            total_decompressed,
            compressed_len,
            orig_len,
            "Flate",
        )
        uncompressed_chunks.append(remaining)

    return b"".join(uncompressed_chunks), total_decompressed


def _decompress_and_scan_single_flate_stream(stream_data: bytes, total_decompressed: int) -> int:
    """Decompress a single Flate stream with bounds checking and scan for active content."""
    decoded, total_decompressed = _decode_flate_bytes(
        stream_data,
        total_decompressed,
        len(stream_data),
    )
    scan_buffer_for_active_content(decoded)
    return total_decompressed


def _decode_ascii_hex_bytes(
    stream_data: bytes,
    total_decompressed: int,
    orig_len: int,
) -> tuple[bytes, int]:
    """Decode /ASCIIHexDecode (/AHx) stream data fail-closed."""
    eod_idx = stream_data.find(b">")
    body = stream_data[:eod_idx] if eod_idx != -1 else stream_data
    cleaned = body.translate(None, _PDF_WS_BYTES)
    if len(cleaned) % 2 == 1:
        cleaned += b"0"
    try:
        decoded = bytes.fromhex(cleaned.decode("ascii"))
    except (UnicodeDecodeError, ValueError) as exc:
        raise ProblemException(
            code="UNSAFE_PDF_CONTENT",
            status=_HTTP_UNSAFE_STATUS,
            title="Unsafe PDF Content",
            detail=f"ASCIIHexDecode error: {exc}",
        ) from exc

    total_decompressed += len(decoded)
    _check_filter_bounds(
        len(decoded),
        total_decompressed,
        len(stream_data),
        orig_len,
        "ASCIIHexDecode",
    )
    return decoded, total_decompressed


def _decode_ascii85_bytes(
    stream_data: bytes,
    total_decompressed: int,
    orig_len: int,
) -> tuple[bytes, int]:
    """Decode /ASCII85Decode (/A85) stream data fail-closed."""
    eod_idx = stream_data.find(b"~>")
    body = stream_data[:eod_idx] if eod_idx != -1 else stream_data
    try:
        decoded = base64.a85decode(body, adobe=False, ignorechars=_PDF_WS_BYTES)
    except ValueError as exc:
        raise ProblemException(
            code="UNSAFE_PDF_CONTENT",
            status=_HTTP_UNSAFE_STATUS,
            title="Unsafe PDF Content",
            detail=f"ASCII85Decode error: {exc}",
        ) from exc

    total_decompressed += len(decoded)
    _check_filter_bounds(
        len(decoded),
        total_decompressed,
        len(stream_data),
        orig_len,
        "ASCII85Decode",
    )
    return decoded, total_decompressed


def _decode_run_length_bytes(
    stream_data: bytes,
    total_decompressed: int,
    orig_len: int,
) -> tuple[bytes, int]:
    """Decode /RunLengthDecode (/RL) stream data with incremental bomb checks."""
    out = bytearray()
    pos = 0
    n = len(stream_data)
    step_count = 0

    while pos < n:
        step_count += 1
        if step_count > MAX_DECODE_STEPS:
            _raise_unsafe_pdf("RunLengthDecode exceeded maximum decode step limit")

        length_byte = stream_data[pos]
        pos += 1
        if length_byte == _RLE_EOD_MARKER:
            break
        if length_byte < _RLE_EOD_MARKER:
            literal_len = length_byte + 1
            if pos + literal_len > n:
                _raise_unsafe_pdf("Truncated RunLengthDecode literal run")
            chunk = stream_data[pos : pos + literal_len]
            pos += literal_len
        else:
            if pos >= n:
                _raise_unsafe_pdf("Truncated RunLengthDecode repeat run")
            repeat_len = _RLE_REPEAT_BASE - length_byte
            chunk = bytes([stream_data[pos]]) * repeat_len
            pos += 1

        total_decompressed += len(chunk)
        new_stream_len = len(out) + len(chunk)
        _check_filter_bounds(
            new_stream_len,
            total_decompressed,
            n,
            orig_len,
            "RunLengthDecode",
        )
        out.extend(chunk)

    return bytes(out), total_decompressed


_LZW_BIT_WIDTH_MAP: Final[dict[tuple[int, int], int]] = {
    (1, _LZW_EARLY_510): _LZW_BITS_10,
    (1, _LZW_EARLY_1022): _LZW_BITS_11,
    (1, _LZW_EARLY_2046): _LZW_MAX_BITS,
    (0, _LZW_LATE_511): _LZW_BITS_10,
    (0, _LZW_LATE_1023): _LZW_BITS_11,
    (0, _LZW_LATE_2047): _LZW_MAX_BITS,
}


def _lzw_next_bit_width(next_code: int, code_bits: int, early_change: int) -> int:
    """Compute updated LZW code bit width after emitting an entry."""
    return _LZW_BIT_WIDTH_MAP.get((early_change, next_code), code_bits)


def _lzw_reset_table() -> tuple[dict[int, bytes], int, int, bytes | None]:
    """Initialize LZW dictionary table for 9-bit PDF decoding."""
    table: dict[int, bytes] = {i: bytes([i]) for i in range(_LZW_CLEAR_CODE)}
    return table, _LZW_FIRST_NEW_CODE, _LZW_INITIAL_BITS, None


def _lzw_lookup_entry(
    code: int,
    table: dict[int, bytes],
    next_code: int,
    prev_entry: bytes | None,
) -> bytes:
    """Resolve an LZW code from table or KwKwK rule fail-closed."""
    if code in table:
        return table[code]
    if code == next_code and prev_entry is not None:
        return prev_entry + prev_entry[:1]
    _raise_unsafe_pdf(f"LZW decompression error: invalid code {code}")


def _decode_lzw_bytes(
    stream_data: bytes,
    total_decompressed: int,
    orig_len: int,
    *,
    early_change: int = 1,
) -> tuple[bytes, int]:
    """Decode MSB-first PDF /LZWDecode (/LZW) stream with incremental bomb bounds."""
    if not stream_data:
        return b"", total_decompressed

    table, next_code, code_bits, prev_entry = _lzw_reset_table()
    out = bytearray()
    bit_buf = 0
    bit_count = 0
    byte_idx = 0
    n = len(stream_data)
    step_count = 0

    while True:
        while bit_count < code_bits and byte_idx < n:
            bit_buf = (bit_buf << 8) | stream_data[byte_idx]
            bit_count += 8
            byte_idx += 1
        if bit_count < code_bits:
            break

        step_count += 1
        if step_count > MAX_DECODE_STEPS:
            _raise_unsafe_pdf("LZWDecode exceeded maximum decode step limit")

        shift = bit_count - code_bits
        code = (bit_buf >> shift) & ((1 << code_bits) - 1)
        bit_count = shift
        bit_buf &= (1 << shift) - 1

        if code == _LZW_CLEAR_CODE:
            table, next_code, code_bits, prev_entry = _lzw_reset_table()
            continue
        if code == _LZW_EOD_CODE:
            break

        entry = _lzw_lookup_entry(code, table, next_code, prev_entry)
        total_decompressed += len(entry)
        _check_filter_bounds(len(out) + len(entry), total_decompressed, n, orig_len, "LZWDecode")
        out.extend(entry)

        if prev_entry is not None and next_code < _LZW_MAX_TABLE_SIZE:
            table[next_code] = prev_entry + entry[:1]
            next_code += 1
            code_bits = _lzw_next_bit_width(next_code, code_bits, early_change)

        prev_entry = entry

    return bytes(out), total_decompressed


def _advance_non_stream_token(
    pdf_bytes: bytes,
    match: re.Match[bytes],
    dict_stack: list[int],
    last_dict: tuple[int, int] | None,
) -> tuple[int, tuple[int, int] | None]:
    """Update dict stack and cursor for non-stream tokens during stream discovery."""
    tok = match.group(0)
    n = len(pdf_bytes)
    if tok.startswith(b"%"):
        return match.end(), last_dict
    if tok == b"(":
        lit, end_pos = _parse_pdf_literal_string(pdf_bytes, match.start())
        pos = match.start() + 1 if (end_pos == n and not lit.endswith(b")")) else end_pos
        return pos, None
    if tok == b"<<":
        dict_stack.append(match.start())
        return match.end(), None
    if tok == b">>":
        next_dict = (dict_stack.pop(), match.end()) if dict_stack else None
        return match.end(), next_dict
    # Single '<' hex string
    gt_pos = pdf_bytes.find(b">", match.end())
    return (gt_pos + 1 if gt_pos != -1 else match.end()), None


def _find_stream_spans(pdf_bytes: bytes) -> list[tuple[bytes, bytes, int, int]]:
    """Locate stream dicts (handling comments and nested << >>) and stream byte spans."""
    spans: list[tuple[bytes, bytes, int, int]] = []
    pos = 0
    n = len(pdf_bytes)
    last_dict: tuple[int, int] | None = None
    dict_stack: list[int] = []

    while pos < n:
        match = _STREAM_SCAN_RE.search(pdf_bytes, pos)
        if match is None:
            break

        if pdf_bytes[pos : match.start()].strip(_PDF_WS_BYTES):
            last_dict = None

        tok = match.group(0)
        if not tok.startswith(b"stream"):
            pos, last_dict = _advance_non_stream_token(pdf_bytes, match, dict_stack, last_dict)
            continue

        if last_dict is None:
            pos = match.end()
            continue
        d_start, d_end = last_dict
        last_dict = None
        dict_header = pdf_bytes[d_start:d_end]
        stream_data_start = match.end()

        stream_data, stream_end = _extract_stream_body(pdf_bytes, dict_header, stream_data_start)
        if stream_data is None:
            pos = match.end()
            continue

        spans.append((dict_header, stream_data, stream_data_start, stream_end))
        pos = stream_end

    return spans


def _extract_stream_body(
    pdf_bytes: bytes,
    dict_header: bytes,
    stream_data_start: int,
) -> tuple[bytes | None, int]:
    """Extract stream bytes using direct /Length when verified by endstream, else endstream."""
    clean_dict = _strip_pdf_comments(dict_header)
    len_match = _LENGTH_INT_RE.search(clean_dict)
    if len_match is not None:
        declared_len = int(len_match.group(1))
        end_offset = stream_data_start + declared_len
        if declared_len >= 0 and end_offset <= len(pdf_bytes):
            end_check = _ENDSTREAM_WITH_WS_RE.match(pdf_bytes, end_offset)
            if end_check is not None:
                return pdf_bytes[stream_data_start:end_offset], end_check.end()

    end_match = _ENDSTREAM_RE.search(pdf_bytes, stream_data_start)
    if end_match is None:
        return None, stream_data_start
    return pdf_bytes[stream_data_start : end_match.start()], end_match.end()


def _find_stream_blocks(pdf_bytes: bytes) -> list[tuple[bytes, bytes]]:
    """Locate stream dictionary headers and matching stream bodies."""
    return [(d_hdr, s_data) for d_hdr, s_data, _, _ in _find_stream_spans(pdf_bytes)]


def _tokenize_dict_body(cleaned: bytes) -> list[tuple[str, bytes]]:
    """Tokenize top-level PDF dictionary tokens without descending into nested dicts/arrays."""
    tokens: list[tuple[str, bytes]] = []
    pos = 0
    n = len(cleaned)
    while pos < n:
        match = _DICT_TOKEN_RE.search(cleaned, pos)
        if match is None:
            break
        tok = match.group(0)
        if tok.startswith(b"%"):
            pos = match.end()
        elif tok == b"(":
            lit, pos = _parse_pdf_literal_string(cleaned, match.start())
            tokens.append(("val", lit))
        elif tok == b"<":
            gt_pos = cleaned.find(b">", match.end())
            tokens.append(("val", tok if gt_pos == -1 else cleaned[match.start() : gt_pos + 1]))
            pos = match.end() if gt_pos == -1 else gt_pos + 1
        elif tok == b"<<":
            pos = _find_balanced_delim_end(cleaned, match.start(), b"<<", b">>")
            tokens.append(("dict", cleaned[match.start() : pos]))
        elif tok == b"[":
            pos = _find_balanced_bracket_end(cleaned, match.start())
            tokens.append(("array", cleaned[match.start() : pos]))
        elif match.group(1) is not None:
            tokens.append(("name", decode_pdf_name(match.group(1))))
            pos = match.end()
        else:
            tokens.append(("atom", tok))
            pos = match.end()
    return tokens


_INDIRECT_REF_TOKEN_COUNT: Final[int] = 3


def _parse_top_level_dict_entries(dict_bytes: bytes) -> dict[bytes, bytes]:
    """Parse top-level `/Key Value` raw slices from a `<< ... >>` PDF dictionary."""
    cleaned = _strip_pdf_comments(dict_bytes).strip(_PDF_WS_BYTES)
    if cleaned.startswith(b"<<") and cleaned.endswith(b">>"):
        cleaned = cleaned[2:-2]

    tokens = _tokenize_dict_body(cleaned)
    entries: dict[bytes, bytes] = {}
    i = 0
    while i < len(tokens):
        kind, val = tokens[i]
        if kind != "name" or i + 1 >= len(tokens):
            i += 1
            continue
        if (
            i + _INDIRECT_REF_TOKEN_COUNT < len(tokens)
            and tokens[i + 1][0] == "atom"
            and tokens[i + 2][0] == "atom"
            and tokens[i + 3] == ("atom", b"R")
            and tokens[i + 1][1].isdigit()
            and tokens[i + 2][1].isdigit()
        ):
            entries[val] = tokens[i + 1][1] + b" " + tokens[i + 2][1] + b" R"
            i += 4
        else:
            n_kind, n_val = tokens[i + 1]
            entries[val] = b"/" + n_val if n_kind == "name" else n_val
            i += 2
    return entries


def _find_balanced_delim_end(data: bytes, start: int, open_d: bytes, close_d: bytes) -> int:
    """Return end index after balanced `<< ... >>` skipping literal/hex strings."""
    depth = 0
    i = start
    n = len(data)
    while i < n:
        if data[i] == ord("("):
            _, i = _parse_pdf_literal_string(data, i)
            continue
        if data[i : i + 2] == open_d:
            depth += 1
            i += 2
            continue
        if data[i : i + 2] == close_d:
            depth -= 1
            i += 2
            if depth == 0:
                return i
            continue
        if data[i] == ord("<"):
            gt = data.find(b">", i + 1)
            i = gt + 1 if gt != -1 else i + 1
            continue
        i += 1
    return n


def _find_balanced_bracket_end(data: bytes, start: int) -> int:
    """Return end index after balanced `[ ... ]` skipping literal strings."""
    depth = 0
    i = start
    n = len(data)
    while i < n:
        if data[i] == ord("("):
            _, i = _parse_pdf_literal_string(data, i)
            continue
        if data[i] == ord("["):
            depth += 1
        elif data[i] == ord("]"):
            depth -= 1
            if depth == 0:
                return i + 1
        i += 1
    return n


def _parse_filter_array_tokens(
    inner: bytes,
    object_map: dict[tuple[int, int], list[bytes]],
) -> list[bytes]:
    """Parse `/Filter [...]` array elements into decoded filter names."""
    filters: list[bytes] = []
    pos = 0
    while pos < len(inner):
        pos = _skip_ws_and_comments(inner, pos)
        if pos >= len(inner):
            break
        if inner[pos] == ord("/"):
            nm = _NAME_RE.match(inner, pos)
            if nm is None:
                _raise_unsafe_pdf("Malformed filter name inside /Filter array")
            filters.append(decode_pdf_name(nm.group(1)))
            pos = nm.end()
        else:
            rm = _match_indirect_ref(inner, pos)
            if rm is None:
                _raise_unsafe_pdf("Invalid token inside /Filter array")
            filters.extend(_parse_filter_value_tokens(inner[pos : rm[2]], object_map))
            pos = rm[2]
    return filters


def _parse_filter_value_tokens(
    raw_val: bytes,
    object_map: dict[tuple[int, int], list[bytes]],
) -> list[bytes]:
    """Parse a single /Filter name, array of names, or indirect reference fail-closed."""
    val = raw_val.strip(_PDF_WS_BYTES)
    ref_match = _fullmatch_indirect_ref(val)
    if ref_match is not None:
        resolved = _resolve_indirect_values(
            ref_match[0],
            ref_match[1],
            object_map,
        )
        if len(resolved) != 1:
            _raise_unsafe_pdf("Ambiguous indirect /Filter reference in stream dictionary")
        val = resolved[0]

    if val.startswith(b"/"):
        name_match = _NAME_RE.fullmatch(val)
        if name_match is None:
            _raise_unsafe_pdf("Malformed /Filter name in stream dictionary")
        return [decode_pdf_name(name_match.group(1))]

    if val.startswith(b"[") and val.endswith(b"]"):
        return _parse_filter_array_tokens(val[1:-1].strip(_PDF_WS_BYTES), object_map)

    _raise_unsafe_pdf("Unsupported or malformed /Filter value in stream dictionary")


def _extract_filter_chain(
    dict_entries: dict[bytes, bytes],
    object_map: dict[tuple[int, int], list[bytes]],
) -> list[bytes]:
    """Extract and validate stream filter chain (depth and allowlist fail-closed)."""
    raw_filter = dict_entries.get(b"Filter")
    if raw_filter is None:
        return []

    filters = _parse_filter_value_tokens(raw_filter, object_map)
    if len(filters) > MAX_FILTER_CHAIN_DEPTH:
        _raise_unsafe_pdf(
            f"PDF stream filter chain depth {len(filters)} "
            f"exceeds maximum allowed ({MAX_FILTER_CHAIN_DEPTH})"
        )
    for flt in filters:
        if flt not in SUPPORTED_FILTER_SET:
            flt_name = flt.decode("latin-1", errors="replace")
            _raise_unsafe_pdf(f"Unsupported or unsafe PDF stream filter: /{flt_name}")
    return filters


def _extract_lzw_early_change(dict_entries: dict[bytes, bytes], filter_index: int) -> int:
    """Extract /EarlyChange (default 1) for LZWDecode from /DecodeParms."""
    raw_parms = dict_entries.get(b"DecodeParms")
    if raw_parms is None:
        return 1
    trimmed = raw_parms.strip(_PDF_WS_BYTES)
    parm_dict_bytes: bytes | None = None
    if trimmed.startswith(b"<<"):
        parm_dict_bytes = trimmed
    elif trimmed.startswith(b"[") and trimmed.endswith(b"]"):
        # Extract each top-level dict/null element from array
        inner = trimmed[1:-1]
        elems: list[bytes] = []
        p = 0
        while p < len(inner):
            p = _skip_ws_and_comments(inner, p)
            if p >= len(inner):
                break
            if inner[p : p + 2] == b"<<":
                end_p = _find_balanced_delim_end(inner, p, b"<<", b">>")
                elems.append(inner[p:end_p])
                p = end_p
            else:
                sp = re.search(rb"\s", inner[p:])
                end_p = p + sp.start() if sp else len(inner)
                elems.append(inner[p:end_p])
                p = end_p
        if filter_index < len(elems) and elems[filter_index].startswith(b"<<"):
            parm_dict_bytes = elems[filter_index]

    if parm_dict_bytes is None:
        return 1
    parm_entries = _parse_top_level_dict_entries(parm_dict_bytes)
    raw_ec = parm_entries.get(b"EarlyChange")
    if raw_ec is not None and raw_ec.strip() == b"0":
        return 0
    return 1


def _decode_stream_filter_chain(
    stream_data: bytes,
    filters: list[bytes],
    dict_entries: dict[bytes, bytes],
    total_decompressed: int,
) -> tuple[bytes, int]:
    """Decode stream data through validated filter chain with cumulative bomb caps."""
    if not filters:
        return stream_data, total_decompressed
    if not stream_data:
        return b"", total_decompressed

    orig_len = len(stream_data)
    current = stream_data
    for idx, flt in enumerate(filters):
        if flt in (b"FlateDecode", b"Fl"):
            current, total_decompressed = _decode_flate_bytes(current, total_decompressed, orig_len)
        elif flt in (b"ASCIIHexDecode", b"AHx"):
            current, total_decompressed = _decode_ascii_hex_bytes(
                current, total_decompressed, orig_len
            )
        elif flt in (b"ASCII85Decode", b"A85"):
            current, total_decompressed = _decode_ascii85_bytes(
                current, total_decompressed, orig_len
            )
        elif flt in (b"RunLengthDecode", b"RL"):
            current, total_decompressed = _decode_run_length_bytes(
                current, total_decompressed, orig_len
            )
        elif flt in (b"LZWDecode", b"LZW"):
            early_change = _extract_lzw_early_change(dict_entries, idx)
            current, total_decompressed = _decode_lzw_bytes(
                current, total_decompressed, orig_len, early_change=early_change
            )
    return current, total_decompressed


def _parse_objstm_header_entries(
    header_bytes: bytes,
    count_n: int,
    first_offset: int,
    stream_len: int,
) -> list[tuple[int, int]]:
    """Parse and validate `/ObjStm` header `(abs_offset, obj_num)` pairs."""
    header = _strip_pdf_comments(header_bytes).strip(_PDF_WS_BYTES)
    header_tokens = header.split()
    if len(header_tokens) < _PAIR_STEP * count_n:
        _raise_unsafe_pdf("Malformed /ObjStm header contains fewer object pairs than /N")

    entries: list[tuple[int, int]] = []
    for i in range(count_n):
        obj_tok = header_tokens[_PAIR_STEP * i]
        off_tok = header_tokens[_PAIR_STEP * i + 1]
        if not obj_tok.isdigit() or not off_tok.isdigit():
            _raise_unsafe_pdf("Malformed non-integer token in /ObjStm header")
        abs_off = first_offset + int(off_tok)
        if abs_off > stream_len:
            _raise_unsafe_pdf("Malformed /ObjStm object offset exceeds decoded stream length")
        entries.append((abs_off, int(obj_tok)))
    return sorted(entries, key=lambda item: item[0])


def _unpack_objstm_into_map(
    dict_entries: dict[bytes, bytes],
    decoded_bytes: bytes,
    object_map: dict[tuple[int, int], list[bytes]],
    current_obj_count: int,
) -> int:
    """Unpack /ObjStm compressed objects into object_map and enforce object count cap."""
    if dict_entries.get(b"Type") != b"/ObjStm":
        return current_obj_count

    raw_n = dict_entries.get(b"N")
    raw_first = dict_entries.get(b"First")
    if raw_n is None and raw_first is None:
        return current_obj_count
    if raw_n is None or raw_first is None or not raw_n.isdigit() or not raw_first.isdigit():
        _raise_unsafe_pdf("Malformed /ObjStm missing valid /N or /First")

    count_n = int(raw_n)
    first_offset = int(raw_first)
    if count_n > MAX_PDF_OBJECTS or current_obj_count + count_n > MAX_PDF_OBJECTS:
        _raise_unsafe_pdf(f"PDF exceeds maximum allowed object count ({MAX_PDF_OBJECTS})")
    if first_offset > len(decoded_bytes):
        _raise_unsafe_pdf("Malformed /ObjStm /First offset exceeds decoded stream length")
    if count_n == 0:
        return current_obj_count

    sorted_entries = _parse_objstm_header_entries(
        decoded_bytes[:first_offset],
        count_n,
        first_offset,
        len(decoded_bytes),
    )
    for idx, (abs_off, obj_num) in enumerate(sorted_entries):
        next_off = (
            sorted_entries[idx + 1][0] if idx + 1 < len(sorted_entries) else len(decoded_bytes)
        )
        object_map.setdefault((obj_num, 0), []).append(decoded_bytes[abs_off:next_off])

    return current_obj_count + count_n


def _extract_and_decode_streams(
    pdf_bytes: bytes,
    object_map: dict[tuple[int, int], list[bytes]],
) -> tuple[int, list[bytes]]:
    """Decode all stream filter chains and unpack /ObjStm entries into object_map."""
    total_decompressed = 0
    stream_spans = _find_stream_spans(pdf_bytes)
    stream_count = len(stream_spans)

    if stream_count > MAX_PDF_OBJECTS:
        _raise_unsafe_pdf(f"PDF exceeds maximum allowed object count ({MAX_PDF_OBJECTS})")

    current_obj_count = sum(len(v) for v in object_map.values())
    decoded_buffers: list[bytes] = []

    for dict_header, stream_data, _, _ in stream_spans:
        dict_entries = _parse_top_level_dict_entries(dict_header)
        filters = _extract_filter_chain(dict_entries, object_map)
        if not filters:
            continue
        decoded, total_decompressed = _decode_stream_filter_chain(
            stream_data, filters, dict_entries, total_decompressed
        )
        if decoded:
            decoded_buffers.append(decoded)
            current_obj_count = _unpack_objstm_into_map(
                dict_entries, decoded, object_map, current_obj_count
            )

    return stream_count, decoded_buffers


def extract_and_scan_streams(
    pdf_bytes: bytes,
    *,
    object_map: dict[tuple[int, int], list[bytes]] | None = None,
) -> int:
    """Extract streams, decode filter chains with bounds, and scan for active content."""
    resolved_map = _extract_direct_objects(pdf_bytes) if object_map is None else object_map
    stream_count, decoded_buffers = _extract_and_decode_streams(pdf_bytes, resolved_map)
    for buf in decoded_buffers:
        scan_buffer_for_active_content(buf, object_map=resolved_map)
    return stream_count


def _count_pdf_objects(pdf_bytes: bytes) -> int:
    """Count indirect objects (direct + /ObjStm)."""
    direct_matches = list(_OBJ_START_RE.finditer(pdf_bytes))
    direct_count = len(direct_matches)

    objstm_count = 0
    stream_blocks = _find_stream_blocks(pdf_bytes)
    for dict_header, _ in stream_blocks:
        decoded_header = decode_pdf_name(_strip_pdf_comments(dict_header))
        if rb"/ObjStm" in decoded_header:
            m_n = re.search(rb"/N\s+(\d+)", decoded_header)
            if m_n:
                objstm_count += int(m_n.group(1))

    return direct_count + objstm_count


def _detect_kids_cycles(kids_graph: dict[int, list[int]]) -> None:
    """Detect cycles in /Kids graph using DFS."""
    visited_kids: dict[int, int] = {}

    def dfs_kids(node: int) -> None:
        visited_kids[node] = 1
        for child in kids_graph.get(node, []):
            st = visited_kids.get(child, 0)
            if st == 1:
                _raise_unsafe_pdf("Circular reference cycle detected in /Pages /Kids graph")
            if st == 0:
                dfs_kids(child)
        visited_kids[node] = 2

    for root_id in list(kids_graph.keys()):
        if visited_kids.get(root_id, 0) == 0:
            dfs_kids(root_id)


def _detect_parent_cycles(parent_graph: dict[int, int]) -> None:
    """Detect cycles in /Parent graph."""
    for start_node in parent_graph:
        path: set[int] = set()
        curr: int | None = start_node
        while curr is not None and curr in parent_graph:
            if curr in path:
                _raise_unsafe_pdf("Circular reference cycle detected in /Parent graph")
            path.add(curr)
            curr = parent_graph.get(curr)


def _check_object_count_and_cycles(pdf_bytes: bytes) -> None:
    """Count indirect objects and verify acyclicity of /Pages graph."""
    total_objects = _count_pdf_objects(pdf_bytes)
    if total_objects > MAX_PDF_OBJECTS:
        _raise_unsafe_pdf(f"PDF exceeds maximum allowed object count ({MAX_PDF_OBJECTS})")

    direct_matches = list(re.finditer(rb"\b(\d+)\s+(\d+)\s+obj\b([\s\S]*?)endobj", pdf_bytes))
    kids_graph: dict[int, list[int]] = {}
    parent_graph: dict[int, int] = {}

    for m in direct_matches:
        obj_id = int(m.group(1))
        body = m.group(3)

        kids_match = re.search(rb"/Kids\s*\[([^\]]*)\]", body)
        if kids_match:
            kids_raw = kids_match.group(1)
            child_refs = [int(k.group(1)) for k in re.finditer(rb"(\d+)\s+\d+\s+R", kids_raw)]
            kids_graph[obj_id] = child_refs

        parent_match = re.search(rb"/Parent\s+(\d+)\s+\d+\s+R", body)
        if parent_match:
            parent_id = int(parent_match.group(1))
            parent_graph[obj_id] = parent_id

    _detect_kids_cycles(kids_graph)
    _detect_parent_cycles(parent_graph)


def extract_page_count(pdf_bytes: bytes) -> int:
    """Extract page count from /Pages dictionaries or distinct /Type /Page objects."""
    # 1. Search for /Pages dictionary with /Count
    pages_dicts = re.findall(rb"<<[^\>]*?/Type\s*/Pages[^\>]*?>>", pdf_bytes)
    counts: list[int] = []
    for pd in pages_dicts:
        m = re.search(rb"/Count\s+(\d+)", pd)
        if m:
            counts.append(int(m.group(1)))
    if counts:
        return max(1, *counts)

    # 2. Fallback: count distinct /Type /Page (excluding /Type /Pages)
    page_objs = len(re.findall(rb"/Type\s*/Page\b(?![sS])", pdf_bytes))
    if page_objs > 0:
        return page_objs

    return 1


def scan_and_validate_pdf_in_process(raw_bytes: bytes) -> tuple[int, bytes]:
    """Execute complete in-process structural scan and return (page_count, sha256_digest)."""
    if not raw_bytes:
        _raise_unsafe_pdf("PDF payload is empty")

    if len(raw_bytes) > MAX_PDF_BYTES:
        raise ProblemException(
            code="PAYLOAD_TOO_LARGE",
            status=_HTTP_TOO_LARGE_STATUS,
            title="Payload Too Large",
            detail=f"PDF payload exceeds maximum limit of {MAX_PDF_BYTES} bytes",
        )

    # Offset 0 validation: strictly enforce %PDF-1. or %PDF-2.
    if len(raw_bytes) < MIN_PDF_HEADER_LEN or not raw_bytes.startswith((b"%PDF-1.", b"%PDF-2.")):
        _raise_unsafe_pdf("Invalid PDF header: magic bytes %PDF-1. or %PDF-2. required at offset 0")

    # 1. Verify object count limit and check for circular /Pages cycles
    _check_object_count_and_cycles(raw_bytes)

    # 2. Fast-fail on direct forbidden keys (e.g., /Encrypt, /JS) and direct unsafe URIs
    _scan_buffer_core(raw_bytes, object_map=None, resolve_indirect_uris=False)

    # 3. Extract direct objects, decode all filter chains, and unpack /ObjStm objects
    stream_spans = [(s_start, s_end) for _, _, s_start, s_end in _find_stream_spans(raw_bytes)]
    object_map = _extract_direct_objects(raw_bytes, stream_spans=stream_spans)
    _, decoded_buffers = _extract_and_decode_streams(raw_bytes, object_map)

    # 4. Scan raw PDF body (resolving indirect /URI N M R into direct + /ObjStm) and all streams
    scan_buffer_for_active_content(raw_bytes, object_map=object_map)
    for buf in decoded_buffers:
        scan_buffer_for_active_content(buf, object_map=object_map)

    # 5. Extract document page count
    page_count = extract_page_count(raw_bytes)

    # 6. Compute SHA-256 digest
    digest = sha256(raw_bytes).digest()

    return page_count, digest


def _apply_posix_rlimit(res_attr: str, limits: tuple[int, int]) -> None:
    """Safely apply a POSIX resource limit if available."""
    rlimit_const = getattr(resource, res_attr, None)
    setrlimit_fn = getattr(resource, "setrlimit", None)
    if rlimit_const is not None and setrlimit_fn is not None:
        try:
            setrlimit_fn(rlimit_const, limits)
        except (OSError, ValueError):
            logger.debug("Could not set %s", res_attr, exc_info=True)


def _set_posix_limits(
    as_limit_bytes: int = DEFAULT_AS_LIMIT_BYTES,
    cpu_limit_seconds: int = DEFAULT_CPU_LIMIT_SECONDS,
    fsize_limit_bytes: int = DEFAULT_FSIZE_LIMIT_BYTES,
    nofile_limit: int = DEFAULT_NOFILE_LIMIT,
) -> None:
    """Enforce strict POSIX resource limits on child worker subprocess."""
    _apply_posix_rlimit("RLIMIT_AS", (as_limit_bytes, as_limit_bytes))
    _apply_posix_rlimit("RLIMIT_CPU", (cpu_limit_seconds, cpu_limit_seconds))
    _apply_posix_rlimit("RLIMIT_FSIZE", (fsize_limit_bytes, fsize_limit_bytes))
    _apply_posix_rlimit("RLIMIT_NOFILE", (nofile_limit, nofile_limit))
    _apply_posix_rlimit("RLIMIT_CORE", (DEFAULT_CORE_LIMIT_BYTES, DEFAULT_CORE_LIMIT_BYTES))


def _run_subprocess_worker() -> None:
    """Run internal CLI worker executed inside bounded child subprocess."""
    _set_posix_limits()

    try:
        raw_input = sys.stdin.buffer.read()
        page_count, digest = scan_and_validate_pdf_in_process(raw_input)
        result = {
            "status": "ok",
            "page_count": page_count,
            "sha256": digest.hex(),
        }
        sys.stdout.write(json.dumps(result))
        sys.stdout.flush()
        sys.exit(0)
    except ProblemException as pe:
        error_result = {
            "status": "error",
            "code": pe.code,
            "status_code": pe.status,
            "title": pe.title,
            "detail": pe.detail,
        }
        sys.stdout.write(json.dumps(error_result))
        sys.stdout.flush()
        sys.exit(2)
    except Exception as exc:  # noqa: BLE001
        error_result = {
            "status": "error",
            "code": "UNSAFE_PDF_CONTENT",
            "status_code": _HTTP_UNSAFE_STATUS,
            "title": "Unsafe PDF Content",
            "detail": f"PDF structural scanning failed: {exc}",
        }
        sys.stdout.write(json.dumps(error_result))
        sys.stdout.flush()
        sys.exit(2)


def _execute_subprocess(
    raw_bytes: bytes,
    *,
    preexec_fn: Callable[[], None] | None = None,
) -> dict[str, object]:
    """Execute bounded child subprocess with strict timeout and concurrency semaphore."""
    # Ignored legacy kwarg; rlimits are set in-worker without thread-unsafe fork hooks.
    _ = preexec_fn
    cmd = [sys.executable, "-S", __file__]

    try:
        with _SUBPROCESS_SEMAPHORE:
            proc = subprocess.run(  # noqa: S603
                cmd,
                input=raw_bytes,
                capture_output=True,
                timeout=SUBPROCESS_TIMEOUT_SECONDS,
                check=False,
            )
    except subprocess.TimeoutExpired as exc:
        raise ProblemException(
            code="UNSAFE_PDF_CONTENT",
            status=_HTTP_UNSAFE_STATUS,
            title="Unsafe PDF Content",
            detail=f"PDF validation timed out after {SUBPROCESS_TIMEOUT_SECONDS}s",
        ) from exc

    retcode = getattr(proc, "returncode", 0)
    if retcode is not None and isinstance(retcode, int) and retcode < 0:
        sig = -retcode
        _raise_unsafe_pdf(
            f"PDF validator subprocess terminated by resource limit violation or signal {sig}"
        )

    stdout_text = proc.stdout.decode("utf-8", errors="replace").strip()
    if not stdout_text:
        stderr_text = proc.stderr.decode("utf-8", errors="replace").strip()
        _raise_unsafe_pdf(f"Subprocess terminated unexpectedly: {stderr_text or 'unknown error'}")

    try:
        raw_obj = json.loads(stdout_text)
    except json.JSONDecodeError as exc:
        raise ProblemException(
            code="UNSAFE_PDF_CONTENT",
            status=_HTTP_UNSAFE_STATUS,
            title="Unsafe PDF Content",
            detail="Failed to parse subprocess validation response",
        ) from exc

    if not isinstance(raw_obj, dict):
        _raise_unsafe_pdf("Subprocess validation response was not a dictionary")

    return {str(k): v for k, v in raw_obj.items()}


async def sanitize_and_validate_pdf(raw_bytes: bytes) -> PdfValidationResult:
    """Validate PDF document through bounded subprocess structural inspection.

    Raises:
        ProblemException(status=422, code='UNSAFE_PDF_CONTENT') on active content or format errors.
        ProblemException(status=413, code='PAYLOAD_TOO_LARGE') on size violation.

    """
    if len(raw_bytes) > MAX_PDF_BYTES:
        raise ProblemException(
            code="PAYLOAD_TOO_LARGE",
            status=_HTTP_TOO_LARGE_STATUS,
            title="Payload Too Large",
            detail=f"Attachment payload exceeds {MAX_PDF_BYTES} bytes",
        )

    # Offset 0 quick validation
    if len(raw_bytes) < MIN_PDF_HEADER_LEN or not raw_bytes.startswith((b"%PDF-1.", b"%PDF-2.")):
        _raise_unsafe_pdf("Invalid PDF header: magic bytes %PDF-1. or %PDF-2. required at offset 0")

    async with _PDF_SEMAPHORE:
        payload = await anyio.to_thread.run_sync(_execute_subprocess, raw_bytes)

    if payload.get("status") == "error":
        code = str(payload.get("code") or "UNSAFE_PDF_CONTENT")
        raw_status = payload.get("status_code")
        status_code = int(raw_status) if isinstance(raw_status, (int, str)) else _HTTP_UNSAFE_STATUS
        title = str(payload.get("title") or "Unsafe PDF Content")
        detail = str(payload.get("detail") or "PDF validation failed")
        raise ProblemException(code=code, status=status_code, title=title, detail=detail)

    page_count = payload.get("page_count")
    sha_hex = str(payload.get("sha256") or "")
    blob_sha256 = bytes.fromhex(sha_hex) if sha_hex else sha256(raw_bytes).digest()

    return PdfValidationResult(
        clean_bytes=raw_bytes,
        content_type="application/pdf",
        byte_size=len(raw_bytes),
        blob_sha256=blob_sha256,
        page_count=page_count if isinstance(page_count, int) else None,
    )


if __name__ == "__main__":
    _run_subprocess_worker()
