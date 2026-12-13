# ruff: noqa: SLF001
# Copyright 2026 Kanban Platform Contributors
# Apache-2.0 License. See LICENSE for details.
"""Regression and security hardening tests for KAN-673 (SEC-CNTWEB-017).

Covers:
1. Authorized Happy-Path Non-Regression (valid PDFs, Flate/ASCIIHex/ASCII85/RLE/LZW
   streams, safe https/mailto/tel URIs, pre-stream comments, and safe indirect URIs).
2. Exploit / Bypass Closure (SEC-CNTWEB-017 / CWE-434):
   - Pre-stream `%comment` between `>>` and `stream` hiding active content.
   - Non-Flate filters (/ASCIIHexDecode, /ASCII85Decode, /RunLengthDecode,
     /LZWDecode, abbreviated names, filter chains, indirect /Filter) and
     fail-closed rejection of unsupported/unknown filters (/Crypt, /DCTDecode).
   - Indirect `/URI N M R` resolution across direct objects, /ObjStm streams,
     chained references, comments, and incremental-update shadowing.
   - Absence of thread-unsafe `preexec_fn` in `subprocess.run` and Semaphore(4)
     concurrency bounding in `sanitize_and_validate_pdf`.
3. Environment & Mode Compatibility Parity (async subprocess, sync in-process,
   and `python -m kanban.attachments.pdf` CLI worker + POSIX limits/failures).
4. Resource, Concurrency & Boundary Limits (decompression bombs across decoded
   filters, filter chain depth cap, decode step limits, object cap, cycle guards,
   and >=95% coverage on `kanban/attachments/pdf.py`).
"""

from __future__ import annotations

import asyncio
import base64
import io
import json
import signal
import subprocess
import sys
import zlib
from unittest.mock import MagicMock, patch

import pytest

import kanban.attachments.pdf as pdf_mod
from kanban.api.problems import ProblemException
from kanban.attachments.pdf import (
    MAX_CONCURRENT_PDF_VALIDATIONS,
    MAX_DECOMPRESSED_STREAM_BYTES,
    MAX_DECOMPRESSED_TOTAL_BYTES,
    MAX_FILTER_CHAIN_DEPTH,
    MAX_INDIRECT_REF_DEPTH,
    MAX_PDF_BYTES,
    _check_filter_bounds,
    _check_flate_bounds,
    _execute_subprocess,
    _find_balanced_bracket_end,
    _find_balanced_delim_end,
    _find_stream_blocks,
    _parse_pdf_literal_string,
    _run_subprocess_worker,
    _set_posix_limits,
    _strip_pdf_comments,
    _unescape_pdf_literal_string,
    check_uri_destination,
    decode_pdf_name,
    extract_and_scan_streams,
    extract_page_count,
    sanitize_and_validate_pdf,
    scan_and_validate_pdf_in_process,
    scan_buffer_for_active_content,
)

SAMPLE_VALID_PDF = b"""%PDF-1.7
1 0 obj
<< /Type /Catalog /Pages 2 0 R >>
endobj
2 0 obj
<< /Type /Pages /Kids [3 0 R] /Count 1 >>
endobj
3 0 obj
<< /Type /Page /Parent 2 0 R /MediaBox [0 0 612 792] >>
endobj
xref
0 4
0000000000 65535 f
0000000009 00000 n
0000000058 00000 n
0000000115 00000 n
trailer
<< /Size 4 /Root 1 0 R >>
startxref
190
%%EOF"""


def _wrap_pdf_objects(objects_body: bytes, version: bytes = b"%PDF-1.7") -> bytes:
    """Wrap raw object definitions inside a valid minimal PDF skeleton."""
    return (
        version
        + b"\n"
        + b"1 0 obj\n<< /Type /Catalog /Pages 2 0 R >>\nendobj\n"
        + b"2 0 obj\n<< /Type /Pages /Kids [3 0 R] /Count 2 >>\nendobj\n"
        + b"3 0 obj\n<< /Type /Page /Parent 2 0 R >>\nendobj\n"
        + objects_body
        + b"\nxref\n0 4\ntrailer\n<< /Size 4 /Root 1 0 R >>\nstartxref\n100\n%%EOF"
    )


def _encode_ascii_hex(data: bytes) -> bytes:
    """Encode bytes as PDF ASCIIHexDecode stream payload."""
    return data.hex().encode("ascii") + b">"


def _encode_ascii85(data: bytes) -> bytes:
    """Encode bytes as PDF ASCII85Decode stream payload (no <~ prefix, ~> EOD)."""
    return base64.a85encode(data, adobe=False) + b"~>"


def _encode_rle_literals(data: bytes) -> bytes:
    """Encode bytes using PDF RunLengthDecode literal runs + EOD (128)."""
    out = bytearray()
    for offset in range(0, len(data), 128):
        chunk = data[offset : offset + 128]
        out.append(len(chunk) - 1)
        out.extend(chunk)
    out.append(128)
    return bytes(out)


def _encode_rle_repeat(byte_val: int, count: int) -> bytes:
    """Encode repeated byte using PDF RunLengthDecode repeat runs + EOD."""
    out = bytearray()
    remaining = count
    while remaining > 0:
        run = min(128, remaining)
        if run == 1:
            out.append(0)
            out.append(byte_val)
        else:
            out.append(257 - run)
            out.append(byte_val)
        remaining -= run
    out.append(128)
    return bytes(out)


def _encode_lzw(data: bytes, *, early_change: int = 1) -> bytes:
    """Encode bytes using MSB-first PDF LZW specification."""
    table: dict[bytes, int] = {bytes([i]): i for i in range(256)}
    next_code = 258
    code_bits = 9
    bit_buf = 0
    bit_count = 0
    out = bytearray()

    def _emit(code: int, bits: int) -> None:
        nonlocal bit_buf, bit_count
        bit_buf = (bit_buf << bits) | code
        bit_count += bits
        while bit_count >= 8:
            bit_count -= 8
            out.append((bit_buf >> bit_count) & 0xFF)
            bit_buf &= (1 << bit_count) - 1

    _emit(256, code_bits)  # Clear-table
    w = b""
    for byte_int in data:
        c = bytes([byte_int])
        wc = w + c
        if wc in table:
            w = wc
        else:
            _emit(table[w], code_bits)
            if next_code < 4096:
                table[wc] = next_code
                next_code += 1
                threshold = {9: 512, 10: 1024, 11: 2048}.get(code_bits, 4096) - early_change
                if next_code == threshold and code_bits < 12:
                    code_bits += 1
            else:
                _emit(256, code_bits)
                table = {bytes([i]): i for i in range(256)}
                next_code = 258
                code_bits = 9
            w = c
    if w:
        _emit(table[w], code_bits)
    _emit(257, code_bits)  # EOD
    if bit_count > 0:
        out.append((bit_buf << (8 - bit_count)) & 0xFF)
    return bytes(out)


def _build_objstm(objects: list[tuple[int, bytes]]) -> tuple[bytes, int, int]:
    """Build raw /ObjStm payload returning (payload_bytes, n, first_offset)."""
    header_parts: list[bytes] = []
    body_parts: list[bytes] = []
    rel_offset = 0
    for obj_num, obj_body in objects:
        header_parts.append(f"{obj_num} {rel_offset} ".encode("ascii"))
        body_parts.append(obj_body)
        rel_offset += len(obj_body)
    header = b"".join(header_parts)
    return header + b"".join(body_parts), len(objects), len(header)


# ---------------------------------------------------------------------------
# 1. Authorized Happy-Path Non-Regression (Positive)
# ---------------------------------------------------------------------------


@pytest.mark.asyncio
async def test_happy_path_valid_pdfs_streams_comments_and_safe_uris() -> None:
    """Valid PDFs with Flate/non-Flate filters, comments, and safe URIs pass."""
    clean_stream = b"BT /F1 12 Tf (Hello 100% clean) Tj ET"
    flate_bytes = zlib.compress(clean_stream)
    hex_bytes = _encode_ascii_hex(clean_stream)
    a85_bytes = _encode_ascii85(clean_stream)
    rle_bytes = _encode_rle_literals(clean_stream)
    lzw_bytes = _encode_lzw(clean_stream, early_change=1)
    lzw_late_bytes = _encode_lzw(clean_stream, early_change=0)
    chained_bytes = _encode_ascii_hex(zlib.compress(clean_stream))

    objstm_raw, objstm_n, objstm_first = _build_objstm(
        [(20, b"(https://safe-objstm.example.com/spec)")]
    )
    objstm_compressed = zlib.compress(objstm_raw)

    body = (
        b"4 0 obj\n<< /Filter /FlateDecode /Length "
        + str(len(flate_bytes)).encode()
        + b" >> % pre-stream comment\nstream\n"
        + flate_bytes
        + b"\nendstream\nendobj\n"
        + b"5 0 obj\n<< /Producer (100% /Filter /Crypt) /Filter /AHx >>\nstream\n"
        + hex_bytes
        + b"\nendstream\nendobj\n"
        + b"6 0 obj\n<< /Filter /ASCII85Decode >>\nstream\n"
        + a85_bytes
        + b"\nendstream\nendobj\n"
        + b"7 0 obj\n<< /Filter /RunLengthDecode >>\nstream\n"
        + rle_bytes
        + b"\nendstream\nendobj\n"
        + b"8 0 obj\n<< /Filter /LZWDecode >>\nstream\n"
        + lzw_bytes
        + b"\nendstream\nendobj\n"
        + b"9 0 obj\n<< /Filter [/LZW] /DecodeParms [<< /EarlyChange 0 >>] >>\nstream\n"
        + lzw_late_bytes
        + b"\nendstream\nendobj\n"
        + b"10 0 obj\n<< /Filter [/ASCIIHexDecode /FlateDecode] >>\nstream\n"
        + chained_bytes
        + b"\nendstream\nendobj\n"
        + b"11 0 obj\n<< /Type /Action /S /URI /URI (https://example.com/ok) >>\nendobj\n"
        + b"12 0 obj\n<< /URI <68747470733a2f2f6578616d706c652e6f7267> >>\nendobj\n"
        + b"13 0 obj\n<< /URI << /Base (https://example.com/) >> >>\nendobj\n"
        + b"14 0 obj\n<< /Type /Action /S /URI /URI 15 0 R >>\nendobj\n"
        + b"15 0 obj\n% comment before safe indirect URI\n16 0 R\nendobj\n"
        + b"16 0 obj\n(mailto:security@example.com)\nendobj\n"
        + b"17 0 obj\n<< /Type /Action /S /URI /URI 20 0 R >>\nendobj\n"
        + b"18 0 obj\n<< /Type /ObjStm /N "
        + str(objstm_n).encode()
        + b" /First "
        + str(objstm_first).encode()
        + b" /Filter /FlateDecode >>\nstream\n"
        + objstm_compressed
        + b"\nendstream\nendobj\n"
    )
    pdf_doc = _wrap_pdf_objects(body)

    res = await sanitize_and_validate_pdf(pdf_doc)
    assert res.content_type == "application/pdf"
    assert res.byte_size == len(pdf_doc)
    assert res.page_count == 2
    assert len(res.blob_sha256) == 32
    assert res.clean_bytes == pdf_doc
    inproc_pages, inproc_digest = scan_and_validate_pdf_in_process(pdf_doc)
    assert inproc_pages == 2
    assert inproc_digest == res.blob_sha256


def test_happy_path_helpers_names_strings_and_page_count() -> None:
    """Verify helper utilities handle hex names, string escapes, comments, and page counts."""
    assert decode_pdf_name(b"#4a#53") == b"JS"
    assert (
        _unescape_pdf_literal_string(b"\\101\\n\\r\\t\\b\\f\\(\\)\\\\\\999")[:6] == b"A\n\r\t\b\f"
    )
    assert _parse_pdf_literal_string(b"(abc(def)ghi) tail", 0) == (b"(abc(def)ghi)", 13)
    assert _parse_pdf_literal_string(b"(unclosed", 0) == (b"(unclosed", 9)
    assert _strip_pdf_comments(b"<< /A (100% ok) % hidden\n/B 1 >>") == b"<< /A (100% ok) \n/B 1 >>"
    assert _strip_pdf_comments(b"(unclosed % comment") == b"(unclosed "
    assert _find_balanced_delim_end(b"<< (>>) <41> >> rest", 0, b"<<", b">>") == 15
    assert _find_balanced_delim_end(b"<< unclosed", 0, b"<<", b">>") == 11
    assert _find_balanced_bracket_end(b"[a (]) [b]] rest", 0) == 11
    assert _find_balanced_bracket_end(b"[unclosed", 0) == 9
    assert extract_page_count(b"%PDF-1.4\n1 0 obj << /Type /Pages /Count 4 >> endobj") == 4
    assert extract_page_count(b"%PDF-1.4\n1 0 obj << /Type /Page >> endobj") == 1
    assert extract_page_count(b"%PDF-1.4\nempty") == 1
    check_uri_destination(b"(https://example.com)")
    check_uri_destination(b"<68747470733a2f2f6578616d706c652e636f6d>")
    check_uri_destination(b"tel:+15551234567")


# ---------------------------------------------------------------------------
# 2. Exploit / Bypass Closure (SEC-CNTWEB-017 Negative Security Invariant)
# ---------------------------------------------------------------------------


@pytest.mark.parametrize(
    "comment_bridge",
    [
        b" %comment\n",
        b"%comment\r\n",
        b"\n% first comment\n% second fake << >> comment\n",
        b" % comment with >> and stream\n  \t",
    ],
)
@pytest.mark.asyncio
async def test_bypass_pre_stream_comments_never_skip_stream_scanning(
    comment_bridge: bytes,
) -> None:
    """Comments between `>>` and `stream` cannot hide /JS or /JavaScript in streams."""
    evil_payload = zlib.compress(b"1 0 obj << /JS (app.alert('xss')) >> endobj")
    doc = _wrap_pdf_objects(
        b"4 0 obj\n<< /Filter /FlateDecode /Length "
        + str(len(evil_payload)).encode()
        + b" >>"
        + comment_bridge
        + b"stream\n"
        + evil_payload
        + b"\nendstream\nendobj\n"
    )
    with pytest.raises(ProblemException) as exc_info:
        await sanitize_and_validate_pdf(doc)
    assert exc_info.value.status == 422
    assert exc_info.value.code == "UNSAFE_PDF_CONTENT"
    assert "/JS" in str(exc_info.value.detail)


@pytest.mark.parametrize(
    ("filter_header", "encoded_payload"),
    [
        (b"/ASCIIHexDecode", _encode_ascii_hex(b"<< /JS (alert(1)) >>")),
        (b"/AHx", _encode_ascii_hex(b"<< /JavaScript (evil()) >>")),
        (b"/ASCII85Decode", _encode_ascii85(b"<< /OpenAction << /Launch (cmd) >> >>")),
        (b"/A85", _encode_ascii85(b"<< /URI (http://evil.example) >>")),
        (b"/RunLengthDecode", _encode_rle_literals(b"<< /JS (rle_evil()) >>")),
        (b"/RL", _encode_rle_literals(b"<< /AA << /O 1 >> >>")),
        (b"/LZWDecode", _encode_lzw(b"<< /JavaScript (lzw_evil()) >>", early_change=1)),
        (b"/LZW", _encode_lzw(b"<< /EmbeddedFiles << >> >>", early_change=0)),
        (
            b"[/ASCIIHexDecode /FlateDecode]",
            _encode_ascii_hex(zlib.compress(b"<< /JS (chained()) >>")),
        ),
        (
            b"[/ASCII85Decode /FlateDecode]",
            _encode_ascii85(zlib.compress(b"<< /RichMedia << >> >>")),
        ),
        (
            b"[/#41SCIIHexDecode /#46lateDecode]",
            _encode_ascii_hex(zlib.compress(b"<< /SubmitForm << >> >>")),
        ),
    ],
)
@pytest.mark.asyncio
async def test_bypass_non_flate_filters_and_chains_catch_active_content(
    filter_header: bytes,
    encoded_payload: bytes,
) -> None:
    """All supported non-Flate filters and filter chains are decoded and scanned."""
    doc = _wrap_pdf_objects(
        b"4 0 obj\n<< /Filter "
        + filter_header
        + b" >>\nstream\n"
        + encoded_payload
        + b"\nendstream\nendobj\n"
    )
    with pytest.raises(ProblemException) as exc_info:
        await sanitize_and_validate_pdf(doc)
    assert exc_info.value.status == 422
    assert exc_info.value.code == "UNSAFE_PDF_CONTENT"
    with pytest.raises(ProblemException) as exc_inproc:
        scan_and_validate_pdf_in_process(doc)
    assert exc_inproc.value.code == "UNSAFE_PDF_CONTENT"


def test_bypass_lzw_kwkwk_and_early_change_zero_decode_accurately() -> None:
    """LZW decoder handles KwKwK sequence and /DecodeParms /EarlyChange 0."""
    # "ABABABAB" triggers KwKwK-style repeated patterns cleanly
    payload = b"ABABABAB /JS (kwkwk)"
    encoded_ec0 = _encode_lzw(payload, early_change=0)
    doc = _wrap_pdf_objects(
        b"4 0 obj\n<< /Filter /LZWDecode /DecodeParms << /EarlyChange 0 >> >>\nstream\n"
        + encoded_ec0
        + b"\nendstream\nendobj\n"
    )
    with pytest.raises(ProblemException) as exc_info:
        scan_and_validate_pdf_in_process(doc)
    assert exc_info.value.code == "UNSAFE_PDF_CONTENT"
    assert "/JS" in str(exc_info.value.detail)

    # Indirect /Filter pointing to object 7
    doc_indirect_flt = _wrap_pdf_objects(
        b"7 0 obj\n[/ASCIIHexDecode /FlateDecode]\nendobj\n"
        b"4 0 obj\n<< /Filter 7 0 R >>\nstream\n"
        + _encode_ascii_hex(zlib.compress(b"<< /JS (ind_flt) >>"))
        + b"\nendstream\nendobj\n"
    )
    with pytest.raises(ProblemException) as exc_ind:
        scan_and_validate_pdf_in_process(doc_indirect_flt)
    assert exc_ind.value.code == "UNSAFE_PDF_CONTENT"
    assert "/JS" in str(exc_ind.value.detail)


@pytest.mark.parametrize(
    "bad_filter_decl",
    [
        b"/Filter /Crypt",
        b"/Filter /DCTDecode",
        b"/Filter /JBIG2Decode",
        b"/Filter /UnknownCustomFilter",
        b"/Filter [/FlateDecode /Crypt]",
        b"/Filter [/ASCIIHexDecode /UnknownFilter]",
        b"/Filter 12345",
        b"/Filter [/FlateDecode 123]",
    ],
)
@pytest.mark.asyncio
async def test_bypass_unsupported_unknown_and_malformed_filters_fail_closed(
    bad_filter_decl: bytes,
) -> None:
    """Unsupported filters (/Crypt, unknown) and malformed /Filter entries fail closed."""
    doc = _wrap_pdf_objects(
        b"4 0 obj\n<< " + bad_filter_decl + b" >>\nstream\nDATA\nendstream\nendobj\n"
    )
    with pytest.raises(ProblemException) as exc_info:
        await sanitize_and_validate_pdf(doc)
    assert exc_info.value.status == 422
    assert exc_info.value.code == "UNSAFE_PDF_CONTENT"
    with pytest.raises(ProblemException) as exc_inproc:
        scan_and_validate_pdf_in_process(doc)
    assert exc_inproc.value.code == "UNSAFE_PDF_CONTENT"


@pytest.mark.parametrize(
    "unsafe_target",
    [
        b"(javascript:alert(1))",
        b"(file:///etc/passwd)",
        b"(data:text/html,<script>alert(1)</script>)",
        b"(http://plain-http.example.com)",
        b"<6a6176617363726970743a616c657274283129>",  # hex javascript:alert(1)
        b"(\\\\attacker-unc\\share)",
    ],
)
@pytest.mark.asyncio
async def test_bypass_indirect_uri_references_rejected_fail_closed(
    unsafe_target: bytes,
) -> None:
    """Indirect /URI 5 0 R resolving to unsafe schemes is rejected fail-closed."""
    doc = _wrap_pdf_objects(
        b"4 0 obj\n<< /Type /Action /S /URI /URI 5 0 R >>\nendobj\n"
        b"5 0 obj\n" + unsafe_target + b"\nendobj\n"
    )
    with pytest.raises(ProblemException) as exc_info:
        await sanitize_and_validate_pdf(doc)
    assert exc_info.value.status == 422
    assert exc_info.value.code == "UNSAFE_PDF_CONTENT"


@pytest.mark.asyncio
async def test_bypass_indirect_uri_in_objstm_chained_comments_and_shadowing() -> None:
    """Indirect /URI inside /ObjStm, via comments, chained refs, and shadowing is caught."""
    # 1. Target inside Flate-compressed /ObjStm, /URI inside another object
    objstm_payload, count_n, first_off = _build_objstm(
        [(5, b"(javascript:alert(document.cookie))")]
    )
    compressed_objstm = zlib.compress(objstm_payload)
    doc_objstm_target = _wrap_pdf_objects(
        b"4 0 obj\n<< /Type /Action /S /URI /#55#52#49 % comment\n5 0 R >>\nendobj\n"
        b"6 0 obj\n<< /Type /ObjStm /N "
        + str(count_n).encode()
        + b" /First "
        + str(first_off).encode()
        + b" /Filter /FlateDecode >>\nstream\n"
        + compressed_objstm
        + b"\nendstream\nendobj\n"
    )
    with pytest.raises(ProblemException) as exc_1:
        await sanitize_and_validate_pdf(doc_objstm_target)
    assert exc_1.value.status == 422
    assert exc_1.value.code == "UNSAFE_PDF_CONTENT"

    # 2. Both /URI 5 0 R action and target 5 inside ASCIIHex-encoded /ObjStm
    both_raw, n2, f2 = _build_objstm(
        [
            (5, b"(file:///etc/shadow)"),
            (6, b"<< /Type /Action /S /URI /URI 5 0 R >>"),
        ]
    )
    doc_both_objstm = _wrap_pdf_objects(
        b"7 0 obj\n<< /Type /ObjStm /N "
        + str(n2).encode()
        + b" /First "
        + str(f2).encode()
        + b" /Filter /ASCIIHexDecode >>\nstream\n"
        + _encode_ascii_hex(both_raw)
        + b"\nendstream\nendobj\n"
    )
    with pytest.raises(ProblemException) as exc_2:
        await sanitize_and_validate_pdf(doc_both_objstm)
    assert exc_2.value.status == 422
    assert exc_2.value.code == "UNSAFE_PDF_CONTENT"

    # 3. Incremental update shadowing: safe 5 0 obj shadowed by evil 5 0 obj
    doc_shadowed = _wrap_pdf_objects(
        b"4 0 obj\n<< /URI 5 0 R >>\nendobj\n"
        b"5 0 obj\n(https://safe.example.com)\nendobj\n"
        b"5 0 obj\n(javascript:alert(1))\nendobj\n"
    )
    with pytest.raises(ProblemException) as exc_3:
        scan_and_validate_pdf_in_process(doc_shadowed)
    assert exc_3.value.status == 422
    assert exc_3.value.code == "UNSAFE_PDF_CONTENT"

    # 4. Comment between /URI and literal string
    doc_comment_uri = _wrap_pdf_objects(
        b"4 0 obj\n<< /URI % comment hiding payload\n(javascript:alert(1)) >>\nendobj\n"
    )
    with pytest.raises(ProblemException) as exc_4:
        scan_and_validate_pdf_in_process(doc_comment_uri)
    assert exc_4.value.status == 422


def test_bypass_malformed_indirect_uri_refs_and_malformed_streams_fail_closed() -> None:
    """Dangling, circular, deep, non-string indirect /URI and malformed streams fail closed."""
    # Dangling 99 0 R
    with pytest.raises(ProblemException):
        scan_and_validate_pdf_in_process(_wrap_pdf_objects(b"4 0 obj << /URI 99 0 R >> endobj"))

    # Circular 5 0 R <-> 6 0 R
    with pytest.raises(ProblemException, match="Circular indirect"):
        scan_and_validate_pdf_in_process(
            _wrap_pdf_objects(
                b"4 0 obj << /URI 5 0 R >> endobj\n5 0 obj 6 0 R endobj\n6 0 obj 5 0 R endobj"
            )
        )

    # Exceeds MAX_INDIRECT_REF_DEPTH
    chain = [b"4 0 obj << /URI 10 0 R >> endobj"]
    chain.extend(
        f"{idx} 0 obj {idx + 1} 0 R endobj".encode()
        for idx in range(10, 10 + MAX_INDIRECT_REF_DEPTH + 2)
    )
    chain.append(f"{10 + MAX_INDIRECT_REF_DEPTH + 2} 0 obj (https://safe.com) endobj".encode())
    with pytest.raises(ProblemException, match="exceeded depth"):
        scan_and_validate_pdf_in_process(_wrap_pdf_objects(b"\n".join(chain)))

    # Empty indirect object
    with pytest.raises(ProblemException, match="empty value"):
        scan_and_validate_pdf_in_process(
            _wrap_pdf_objects(b"4 0 obj << /URI 5 0 R >> endobj\n5 0 obj   endobj")
        )

    # Non-string indirect object
    with pytest.raises(ProblemException, match="did not resolve to a URI string"):
        scan_and_validate_pdf_in_process(
            _wrap_pdf_objects(b"4 0 obj << /URI 5 0 R >> endobj\n5 0 obj << /Foo 1 >> endobj")
        )

    # Unclosed hex string in indirect object and direct /URI
    with pytest.raises(ProblemException, match="unclosed hex"):
        scan_and_validate_pdf_in_process(
            _wrap_pdf_objects(b"4 0 obj << /URI 5 0 R >> endobj\n5 0 obj <68747470 endobj")
        )
    with pytest.raises(ProblemException, match="unclosed hex"):
        scan_buffer_for_active_content(b"<< /URI <68747470")

    # Malformed filter payloads (ASCIIHex, ASCII85, RLE, LZW)
    for bad_flt, bad_data in [
        (b"/ASCIIHexDecode", b"ZZZZ>"),
        (b"/ASCII85Decode", b"~~~bad~~~>"),
        (b"/RunLengthDecode", b"\x05AB"),  # truncated literal
        (b"/RunLengthDecode", b"\xff"),  # truncated repeat
        (b"/LZWDecode", b"\xff\xff\xff"),  # invalid code
    ]:
        bad_doc = _wrap_pdf_objects(
            b"4 0 obj << /Filter " + bad_flt + b" >>\nstream\n" + bad_data + b"\nendstream\nendobj"
        )
        with pytest.raises(ProblemException) as exc_flt:
            scan_and_validate_pdf_in_process(bad_doc)
        assert exc_flt.value.code == "UNSAFE_PDF_CONTENT"


def test_bypass_malformed_objstm_headers_fail_closed() -> None:
    """Malformed /ObjStm dictionaries and headers are rejected fail-closed."""
    cases = [
        b"<< /Type /ObjStm /N 1 /Filter /ASCIIHexDecode >>",  # missing /First
        b"<< /Type /ObjStm /N 1 /First 9999 /Filter /ASCIIHexDecode >>",  # /First > len
        b"<< /Type /ObjStm /N 2 /First 4 /Filter /ASCIIHexDecode >>",  # header too few pairs
        b"<< /Type /ObjStm /N 1 /First 5 /Filter /ASCIIHexDecode >>",  # non-digit header
        b"<< /Type /ObjStm /N 1 /First 6 /Filter /ASCIIHexDecode >>",  # abs_off > len
    ]
    payloads = [
        _encode_ascii_hex(b"5 0 (x)"),
        _encode_ascii_hex(b"5 0 (x)"),
        _encode_ascii_hex(b"5 0 "),
        _encode_ascii_hex(b"a b  (x)"),
        _encode_ascii_hex(b"5 999 (x)"),
    ]
    for hdr, pay in zip(cases, payloads, strict=True):
        doc = _wrap_pdf_objects(b"4 0 obj " + hdr + b"\nstream\n" + pay + b"\nendstream\nendobj")
        with pytest.raises(ProblemException) as exc_info:
            scan_and_validate_pdf_in_process(doc)
        assert exc_info.value.code == "UNSAFE_PDF_CONTENT"


def test_subprocess_does_not_pass_preexec_fn() -> None:
    """Verify thread-unsafe `preexec_fn` is never passed to `subprocess.run`."""
    mock_proc = MagicMock(
        returncode=0,
        stdout=json.dumps({"status": "ok", "page_count": 1, "sha256": "aa" * 32}).encode(),
        stderr=b"",
    )
    with patch("kanban.attachments.pdf.subprocess.run", return_value=mock_proc) as mock_run:
        res = _execute_subprocess(SAMPLE_VALID_PDF)
        assert res["status"] == "ok"
        mock_run.assert_called_once()
        _, kwargs = mock_run.call_args
        assert "preexec_fn" not in kwargs

        res2 = _execute_subprocess(SAMPLE_VALID_PDF, preexec_fn=lambda: None)
        assert res2["status"] == "ok"
        _, kwargs2 = mock_run.call_args
        assert "preexec_fn" not in kwargs2


@pytest.mark.asyncio
async def test_sanitize_and_validate_pdf_concurrency_bounded_by_semaphore_4() -> None:
    """Verify sanitize_and_validate_pdf bounds concurrent subprocesses via Semaphore(4)."""
    assert isinstance(pdf_mod._PDF_SEMAPHORE, asyncio.Semaphore)
    assert MAX_CONCURRENT_PDF_VALIDATIONS == 4

    active = 0
    max_observed = 0
    lock = asyncio.Lock()

    async def _fake_run_sync(fn: object, _raw_bytes: bytes) -> dict[str, object]:
        nonlocal active, max_observed
        assert fn is _execute_subprocess
        async with lock:
            active += 1
            max_observed = max(max_observed, active)
        await asyncio.sleep(0.03)
        async with lock:
            active -= 1
        return {"status": "ok", "page_count": 1, "sha256": "bb" * 32}

    with patch("kanban.attachments.pdf.anyio.to_thread.run_sync", side_effect=_fake_run_sync):
        results = await asyncio.gather(
            *(sanitize_and_validate_pdf(SAMPLE_VALID_PDF) for _ in range(10))
        )

    assert len(results) == 10
    assert max_observed == MAX_CONCURRENT_PDF_VALIDATIONS


# ---------------------------------------------------------------------------
# 3. Environment & Mode Compatibility Parity
# ---------------------------------------------------------------------------


@pytest.mark.asyncio
async def test_mode_parity_async_inprocess_and_cli_worker() -> None:
    """Async subprocess, in-process scanner, and CLI worker produce identical verdicts."""
    clean_hex = _encode_ascii_hex(b"BT (parity ok) Tj ET")
    valid_doc = _wrap_pdf_objects(
        b"4 0 obj << /Filter /ASCIIHexDecode >> stream\n" + clean_hex + b"\nendstream endobj"
    )
    evil_hex = _encode_ascii_hex(b"<< /JS (parity_evil()) >>")
    evil_doc = _wrap_pdf_objects(
        b"4 0 obj << /Filter /ASCIIHexDecode >> stream\n" + evil_hex + b"\nendstream endobj"
    )

    async_res = await sanitize_and_validate_pdf(valid_doc)
    sync_pages, sync_digest = scan_and_validate_pdf_in_process(valid_doc)
    cli_ok = await asyncio.to_thread(
        subprocess.run,
        [sys.executable, "-S", pdf_mod.__file__],
        input=valid_doc,
        capture_output=True,
        check=False,
    )
    assert cli_ok.returncode == 0
    cli_ok_json = json.loads(cli_ok.stdout.decode("utf-8"))
    assert async_res.page_count == sync_pages == cli_ok_json["page_count"] == 2
    assert async_res.blob_sha256 == sync_digest
    assert sync_digest.hex() == cli_ok_json["sha256"]

    with pytest.raises(ProblemException) as exc_async:
        await sanitize_and_validate_pdf(evil_doc)
    with pytest.raises(ProblemException) as exc_sync:
        scan_and_validate_pdf_in_process(evil_doc)
    cli_err = await asyncio.to_thread(
        subprocess.run,
        [sys.executable, "-S", pdf_mod.__file__],
        input=evil_doc,
        capture_output=True,
        check=False,
    )
    assert cli_err.returncode == 2
    cli_err_json = json.loads(cli_err.stdout.decode("utf-8"))
    assert (
        exc_async.value.code == exc_sync.value.code == cli_err_json["code"] == "UNSAFE_PDF_CONTENT"
    )


def test_subprocess_worker_and_posix_limits_error_paths() -> None:
    """Exercise _set_posix_limits, _run_subprocess_worker, and _execute_subprocess errors."""
    with patch("kanban.attachments.pdf.resource", None):
        _set_posix_limits()

    res_mod = getattr(pdf_mod, "resource", None)
    if res_mod is not None:
        with patch.object(res_mod, "setrlimit", side_effect=OSError("denied")):
            _set_posix_limits()

    # Worker success, ProblemException, and unexpected RuntimeError
    for stdin_bytes, patch_scan, expected_code in [
        (SAMPLE_VALID_PDF, False, 0),
        (_wrap_pdf_objects(b"4 0 obj << /JS (1) >> endobj"), False, 2),
        (SAMPLE_VALID_PDF, True, 2),
    ]:
        stdin_mock = io.BytesIO(stdin_bytes)
        stdout_mock = io.StringIO()
        with (
            patch("kanban.attachments.pdf._set_posix_limits") as mock_limits,
            patch("sys.stdin", io.TextIOWrapper(stdin_mock)),
            patch("sys.stdout", stdout_mock),
            patch(
                "kanban.attachments.pdf.scan_and_validate_pdf_in_process",
                side_effect=RuntimeError("boom")
                if patch_scan
                else scan_and_validate_pdf_in_process,
            ),
            pytest.raises(SystemExit) as exit_exc,
        ):
            _run_subprocess_worker()
        mock_limits.assert_called_once()
        assert exit_exc.value.code == expected_code

    # _execute_subprocess failure modes
    with (
        patch(
            "kanban.attachments.pdf.subprocess.run",
            side_effect=subprocess.TimeoutExpired(cmd=["pdf"], timeout=3.0),
        ),
        pytest.raises(ProblemException, match="timed out"),
    ):
        _execute_subprocess(SAMPLE_VALID_PDF)

    for retcode, out_b, err_b, msg in [
        (-int(signal.SIGKILL), b"", b"", "signal"),
        (1, b"", b"crash", "terminated unexpectedly"),
        (0, b"not-json", b"", "Failed to parse"),
        (0, b"[1, 2]", b"", "not a dictionary"),
    ]:
        mock_proc = MagicMock(returncode=retcode, stdout=out_b, stderr=err_b)
        with (
            patch("kanban.attachments.pdf.subprocess.run", return_value=mock_proc),
            pytest.raises(ProblemException, match=msg),
        ):
            _execute_subprocess(SAMPLE_VALID_PDF)


# ---------------------------------------------------------------------------
# 4. Resource, Concurrency & Boundary Limits
# ---------------------------------------------------------------------------


@pytest.mark.asyncio
async def test_resource_filter_chain_depth_and_payload_boundaries() -> None:
    """Verify exact filter chain depth limit, payload size cap, and magic bytes."""
    assert MAX_FILTER_CHAIN_DEPTH == 4
    # Exact MAX_FILTER_CHAIN_DEPTH (4) clean stream passes
    payload = b"BT (depth 4 ok) Tj ET"
    encoded_4 = _encode_ascii_hex(_encode_ascii85(_encode_rle_literals(zlib.compress(payload))))
    doc_depth_4 = _wrap_pdf_objects(
        b"4 0 obj << /Filter [/ASCIIHexDecode /ASCII85Decode /RunLengthDecode /FlateDecode] >>\n"
        b"stream\n" + encoded_4 + b"\nendstream\nendobj\n"
    )
    res = await sanitize_and_validate_pdf(doc_depth_4)
    assert res.page_count == 2

    # MAX_FILTER_CHAIN_DEPTH + 1 (5) fails closed
    doc_depth_5 = _wrap_pdf_objects(
        b"4 0 obj << /Filter [/ASCIIHexDecode /ASCIIHexDecode /ASCII85Decode "
        b"/RunLengthDecode /FlateDecode] >>\nstream\n41>\nendstream\nendobj\n"
    )
    with pytest.raises(ProblemException, match="filter chain depth"):
        await sanitize_and_validate_pdf(doc_depth_5)

    # Empty, bad magic, and > MAX_PDF_BYTES
    with pytest.raises(ProblemException) as exc_empty:
        scan_and_validate_pdf_in_process(b"")
    assert exc_empty.value.status == 422

    with pytest.raises(ProblemException) as exc_magic:
        await sanitize_and_validate_pdf(b"<html>" + SAMPLE_VALID_PDF)
    assert exc_magic.value.status == 422

    oversized = b"%PDF-1.4\n" + b"X" * (MAX_PDF_BYTES + 1)
    with pytest.raises(ProblemException) as exc_big:
        await sanitize_and_validate_pdf(oversized)
    assert exc_big.value.status == 413
    assert exc_big.value.code == "PAYLOAD_TOO_LARGE"


def test_resource_decompression_bombs_across_filters_and_step_caps() -> None:
    """Verify decompression bomb bounds across Flate, LZW, RLE, and chained filters."""
    # 1. Direct bounds checks
    with pytest.raises(ProblemException, match="50 MiB"):
        _check_flate_bounds(MAX_DECOMPRESSED_STREAM_BYTES + 1, 100, 100)
    with pytest.raises(ProblemException, match="100 MiB"):
        _check_flate_bounds(100, MAX_DECOMPRESSED_TOTAL_BYTES + 1, 100)
    with pytest.raises(ProblemException, match="50 MiB"):
        _check_filter_bounds(MAX_DECOMPRESSED_STREAM_BYTES + 1, 100, 100, 100, "LZW")
    with pytest.raises(ProblemException, match="100 MiB"):
        _check_filter_bounds(100, MAX_DECOMPRESSED_TOTAL_BYTES + 1, 100, 100, "LZW")

    # 2. LZW decompression bomb (>100x ratio)
    lzw_bomb = _encode_lzw(b"A" * 50_000)
    doc_lzw_bomb = _wrap_pdf_objects(
        b"4 0 obj << /Filter /LZWDecode >>\nstream\n" + lzw_bomb + b"\nendstream\nendobj\n"
    )
    with pytest.raises(ProblemException, match="ratio"):
        scan_and_validate_pdf_in_process(doc_lzw_bomb)

    # 3. Chained Flate + RunLengthDecode amplification bomb (>100x overall ratio)
    rle_repeated = _encode_rle_repeat(ord("B"), 20_000)
    chained_bomb = zlib.compress(rle_repeated, level=9)
    doc_chained_bomb = _wrap_pdf_objects(
        b"4 0 obj << /Filter [/FlateDecode /RunLengthDecode] >>\nstream\n"
        + chained_bomb
        + b"\nendstream\nendobj\n"
    )
    with pytest.raises(ProblemException, match="ratio"):
        scan_and_validate_pdf_in_process(doc_chained_bomb)

    # 4. Step limit cap on RunLengthDecode and LZWDecode
    with patch("kanban.attachments.pdf.MAX_DECODE_STEPS", 3):
        rle_many_steps = _encode_rle_literals(b"ABCD") + b""
        # 5 single-byte literal runs: 0 'a' 0 'b' 0 'c' 0 'd' 128
        rle_steps_payload = b"\x00a\x00b\x00c\x00d\x80"
        assert rle_many_steps  # silence unused check
        with pytest.raises(ProblemException, match="step limit"):
            scan_and_validate_pdf_in_process(
                _wrap_pdf_objects(
                    b"4 0 obj << /Filter /RunLengthDecode >>\nstream\n"
                    + rle_steps_payload
                    + b"\nendstream\nendobj\n"
                )
            )
        lzw_steps_payload = _encode_lzw(b"ABCDEFGH")
        with pytest.raises(ProblemException, match="step limit"):
            scan_and_validate_pdf_in_process(
                _wrap_pdf_objects(
                    b"4 0 obj << /Filter /LZWDecode >>\nstream\n"
                    + lzw_steps_payload
                    + b"\nendstream\nendobj\n"
                )
            )


def test_resource_object_limits_cycles_and_broken_streams() -> None:
    """Verify object cap, /Kids and /Parent cycle rejection, and broken stream parsing."""
    # Unclosed '(' recovery before real stream still catches evil stream
    doc_unclosed_paren = _wrap_pdf_objects(
        b"4 0 obj (unclosed paren\nendobj\n"
        b"5 0 obj << /Filter /ASCIIHexDecode >> stream\n"
        + _encode_ascii_hex(b"<< /JS (escaped_paren_bypass) >>")
        + b"\nendstream endobj\n"
    )
    with pytest.raises(ProblemException) as exc_paren:
        scan_and_validate_pdf_in_process(doc_unclosed_paren)
    assert exc_paren.value.code == "UNSAFE_PDF_CONTENT"

    # Broken stream blocks return []
    assert _find_stream_blocks(b"stream\nABC\nendstream") == []
    assert _find_stream_blocks(b"<< /Length 5 >> stream\nABCDE without end") == []

    # Circular /Kids and /Parent cycles
    kids_cycle = b"""%PDF-1.4
1 0 obj << /Type /Catalog /Pages 2 0 R >> endobj
2 0 obj << /Type /Pages /Kids [3 0 R] /Count 1 >> endobj
3 0 obj << /Type /Pages /Kids [2 0 R] /Count 1 >> endobj
%%EOF"""
    with pytest.raises(ProblemException, match="Circular reference cycle"):
        scan_and_validate_pdf_in_process(kids_cycle)

    parent_cycle = b"""%PDF-1.4
1 0 obj << /Type /Catalog /Pages 2 0 R >> endobj
2 0 obj << /Type /Pages /Parent 3 0 R >> endobj
3 0 obj << /Type /Pages /Parent 2 0 R >> endobj
%%EOF"""
    with pytest.raises(ProblemException, match="Circular reference cycle"):
        scan_and_validate_pdf_in_process(parent_cycle)

    # MAX_PDF_OBJECTS cap
    with (
        patch("kanban.attachments.pdf.MAX_PDF_OBJECTS", 2),
        pytest.raises(ProblemException, match="maximum allowed object count"),
    ):
        extract_and_scan_streams(
            b"%PDF-1.4\n"
            b"1 0 obj << >> stream\nA\nendstream endobj\n"
            b"2 0 obj << >> stream\nB\nendstream endobj\n"
            b"3 0 obj << >> stream\nC\nendstream endobj\n"
        )


def test_coverage_edge_cases_decoders_and_filters() -> None:
    """Cover remaining edge branches across decoders and filter parsing."""
    # 1. _decompress_and_scan_single_flate_stream direct + flush error
    assert pdf_mod._decompress_and_scan_single_flate_stream(zlib.compress(b"clean"), 0) == 5
    mock_decomp = MagicMock()
    mock_decomp.decompress.return_value = b""
    mock_decomp.flush.side_effect = zlib.error("bad flush")
    with (
        patch("zlib.decompressobj", return_value=mock_decomp),
        pytest.raises(ProblemException, match="flush error"),
    ):
        pdf_mod._decompress_and_scan_single_flate_stream(b"x", 0)

    mock_decomp_flush_data = MagicMock()
    mock_decomp_flush_data.decompress.return_value = b""
    mock_decomp_flush_data.flush.return_value = b"tail_data"
    with patch("zlib.decompressobj", return_value=mock_decomp_flush_data):
        assert pdf_mod._decode_flate_bytes(b"x", 0, 1)[0] == b"tail_data"

    with pytest.raises(ProblemException, match="Flate decompression error"):
        scan_and_validate_pdf_in_process(
            _wrap_pdf_objects(
                b"4 0 obj << /Filter /FlateDecode >> stream\n\x00\x00\x00\nendstream endobj\n"
            )
        )

    # 2. _check_flate_bounds ratio and odd-length ASCIIHexDecode
    with pytest.raises(ProblemException, match="ratio"):
        _check_flate_bounds(1000, 1000, 5)
    assert pdf_mod._decode_ascii_hex_bytes(b"414>", 0, 4)[0] == b"A@"

    # 3. LZW 10/11/12-bit round-trip (EarlyChange=1 and 0), empty, and Clear-table
    long_data = (b"ABCD0123456789abcdefghijklmnopqrstuvwxyz" * 300)[:9000]
    for ec in (1, 0):
        enc = _encode_lzw(long_data, early_change=ec)
        dec, _ = pdf_mod._decode_lzw_bytes(enc, 0, len(enc), early_change=ec)
        assert dec == long_data
    assert pdf_mod._decode_lzw_bytes(b"", 0, 0)[0] == b""

    # 4. Empty stream / empty filter chain / indirect filter inside array / ambiguous filter
    assert pdf_mod._decode_stream_filter_chain(b"raw", [], {}, 0) == (b"raw", 0)
    assert pdf_mod._decode_stream_filter_chain(b"", [b"FlateDecode"], {}, 0) == (b"", 0)
    doc_empty_arr = _wrap_pdf_objects(
        b"4 0 obj << /Filter [] /DecodeParms [ null << /EarlyChange 0 >> ] >> "
        b"stream\nABC\nendstream endobj\n"
    )
    assert scan_and_validate_pdf_in_process(doc_empty_arr)[0] == 2

    doc_arr_ind_flt = _wrap_pdf_objects(
        b"8 0 obj /LZWDecode endobj\n"
        b"4 0 obj << /Filter [/ASCIIHexDecode 8 0 R] /DecodeParms [null << /EarlyChange 0 >> ] >>\n"
        b"stream\n"
        + _encode_ascii_hex(_encode_lzw(b"BT (ok) Tj ET", early_change=0))
        + b"\nendstream endobj\n"
    )
    assert scan_and_validate_pdf_in_process(doc_arr_ind_flt)[0] == 2
    assert extract_and_scan_streams(doc_arr_ind_flt) == 1

    with pytest.raises(ProblemException, match="filter chain depth"):
        scan_and_validate_pdf_in_process(
            _wrap_pdf_objects(
                b"4 0 obj << /Filter [/Fl /Fl /Fl /Fl /Fl] >> stream\nA\nendstream endobj\n"
            )
        )


def test_coverage_edge_cases_objstm_and_helpers() -> None:
    """Cover remaining edge branches for /ObjStm, URI checks, page count, and tokenizers."""
    doc_ambig_flt = _wrap_pdf_objects(
        b"8 0 obj /FlateDecode endobj\n8 0 obj /ASCIIHexDecode endobj\n"
        b"4 0 obj << /Filter 8 0 R >> stream\n41>\nendstream endobj\n"
    )
    with pytest.raises(ProblemException, match="Ambiguous indirect /Filter"):
        scan_and_validate_pdf_in_process(doc_ambig_flt)

    # 5. /ObjStm with /N 0 and without /N+/First and object count overflow
    doc_objstm_zero = _wrap_pdf_objects(
        b"4 0 obj << /Type /ObjStm /N 0 /First 0 /Filter /ASCIIHexDecode >>\n"
        b"stream\n" + _encode_ascii_hex(b" ") + b"\nendstream endobj\n"
    )
    assert scan_and_validate_pdf_in_process(doc_objstm_zero)[0] == 2

    doc_objstm_synth = _wrap_pdf_objects(
        b"4 0 obj << /Type /ObjStm /Filter /FlateDecode >>\n"
        b"stream\n" + zlib.compress(b"1 0 obj << /Type /Page >> endobj") + b"\nendstream endobj\n"
    )
    assert scan_and_validate_pdf_in_process(doc_objstm_synth)[0] == 2

    objstm_3, n3, f3 = _build_objstm([(10, b"1"), (11, b"2"), (12, b"3")])
    doc_objstm_overflow = _wrap_pdf_objects(
        b"4 0 obj << /Type /ObjStm /N "
        + str(n3).encode()
        + b" /First "
        + str(f3).encode()
        + b" /Filter /ASCIIHexDecode >> stream\n"
        + _encode_ascii_hex(objstm_3)
        + b"\nendstream endobj\n"
    )
    with (
        patch("kanban.attachments.pdf.MAX_PDF_OBJECTS", 5),
        pytest.raises(ProblemException, match="maximum allowed object count"),
    ):
        scan_and_validate_pdf_in_process(doc_objstm_overflow)

    # 6. check_uri_destination + page count + tokenizer edge cases
    with pytest.raises(ProblemException, match="Malformed hex"):
        check_uri_destination(b"<zzzz>")
    with pytest.raises(ProblemException, match="unsafe or non-https"):
        check_uri_destination(b"ftp://example.com")
    assert (
        extract_page_count(
            b"%PDF-1.4\n1 0 obj << /Type /Pages >> endobj\n"
            b"2 0 obj << /Type /Page >> endobj\n3 0 obj << /Type /Page >> endobj"
        )
        == 2
    )
    assert pdf_mod._skip_ws_and_comments(b"  % eof comment", 0) == 15
    assert pdf_mod._tokenize_dict_body(b"/A <unclosed % c\n/B (x)")[0] == ("name", b"A")
    assert pdf_mod._find_endobj_outside_streams(b"no terminator here", 0, []) == -1
    assert pdf_mod._find_endobj_outside_streams(b"endobj real endobj", 0, [(0, 6)]) == 12
    assert pdf_mod._find_stream_blocks(b"<< /A 1 >> % comment\nstream\nXYZ") == []  # no endstream
    scan_buffer_for_active_content(b"/URI")
    scan_buffer_for_active_content(b"/URI 1 0 R\n1 0 obj (https://safe.example) endobj")
