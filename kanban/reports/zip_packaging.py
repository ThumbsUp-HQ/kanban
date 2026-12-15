# Copyright 2026 Kanban Platform Contributors
# Apache-2.0 License. See LICENSE for details.
"""WinZip AE-2 (AES-256) password-protected ZIP archive packaging engine (KAN-317 / KAN-316).

Implements the official WinZip AE-2 specification:
- Compression method 99 (AES encryption wrapper).
- Extra data field 0x9901 with vendor version 2 (AE-2).
- PBKDF2-HMAC-SHA1 1,000-iteration key derivation for 256-bit encryption key,
  256-bit HMAC authentication key, and 2-byte password verification code.
- AES in CTR mode with 128-bit little-endian counter starting at 1.
- HMAC-SHA1 10-byte authentication tag over ciphertext.
- Pure Python implementation with zero GPL/LGPL dependencies (uses cryptography).
"""

from __future__ import annotations

import hmac as std_hmac
import os
import struct
from typing import Final

from cryptography.hazmat.backends import default_backend
from cryptography.hazmat.primitives import hashes, hmac
from cryptography.hazmat.primitives.ciphers import Cipher, algorithms, modes
from cryptography.hazmat.primitives.kdf.pbkdf2 import PBKDF2HMAC

AE2_EXTRA_FIELD_ID: Final[int] = 0x9901
AE2_SALT_LEN: Final[int] = 16
AE2_PWD_VERIFY_LEN: Final[int] = 2
AE2_AUTH_CODE_LEN: Final[int] = 10
AE2_ITERATIONS: Final[int] = 1000
MAX_UNCOMPRESSED_SIZE: Final[int] = 256 * 1024 * 1024  # 256 MiB cumulative zip-bomb cap


def _zeroize_buffers(*buffers: bytearray | None) -> None:
    for buf in buffers:
        if buf is None:
            continue
        for idx in range(len(buf)):
            buf[idx] = 0


def _validate_zip_entry_name(name: str) -> str:
    if not name or any(ord(ch) < 32 or ord(ch) == 127 for ch in name):
        raise ValueError(f"Invalid ZIP entry filename: {name!r}")
    if "\\" in name or ":" in name or name.startswith("/"):
        raise ValueError(f"Unsafe ZIP entry filename (path traversal): {name!r}")
    parts = name.split("/")
    if any(part in ("", ".", "..") for part in parts):
        raise ValueError(f"Unsafe ZIP entry filename (path traversal): {name!r}")
    return name


def _derive_ae2_keys(
    pw_buf: bytearray,
    salt: bytes,
) -> tuple[bytearray, bytearray, bytes]:
    kdf = PBKDF2HMAC(
        algorithm=hashes.SHA1(),  # WinZip AES standard uses SHA-1 for PBKDF2
        length=66,
        salt=salt,
        iterations=AE2_ITERATIONS,
        backend=default_backend(),
    )
    derived: bytearray | None = None
    try:
        derived = bytearray(kdf.derive(bytes(pw_buf)))
        enc_key = bytearray(derived[:32])
        auth_key = bytearray(derived[32:64])
        pwd_verify = bytes(derived[64:66])
        return enc_key, auth_key, pwd_verify
    finally:
        _zeroize_buffers(derived)


def _ae2_ctr_crypt(data: bytes, enc_key: bytearray) -> bytearray:
    aes_ecb = Cipher(algorithms.AES(bytes(enc_key)), modes.ECB(), default_backend()).encryptor()
    out = bytearray()
    counter = 1
    try:
        for i in range(0, len(data), 16):
            block = data[i : i + 16]
            cnt_block = counter.to_bytes(16, byteorder="little")
            keystream = aes_ecb.update(cnt_block)
            out.extend(b ^ k for b, k in zip(block, keystream[: len(block)]))
            counter += 1
        aes_ecb.finalize()
    except Exception:
        _zeroize_buffers(out)
        raise
    return out


def _normalize_zip_inputs(
    files_or_filename: list[tuple[str, bytes]] | str,
    password_or_data: str | bytes,
    maybe_password: str | None,
) -> tuple[list[tuple[str, bytes]], str]:
    if isinstance(files_or_filename, str):
        fn = files_or_filename
        data = (
            password_or_data
            if isinstance(password_or_data, bytes)
            else str(password_or_data).encode("utf-8")
        )
        password = maybe_password or ""
        entries = [(fn, data)]
    else:
        entries = list(files_or_filename)
        password = str(password_or_data)

    if not password:
        raise ValueError("Password cannot be empty for AES-256 ZIP packaging.")

    seen_names: set[str] = set()
    validated_entries: list[tuple[str, bytes]] = []
    for raw_fn, data in entries:
        clean_fn = _validate_zip_entry_name(raw_fn)
        if clean_fn in seen_names:
            raise ValueError(f"Duplicate ZIP entry filename: {clean_fn!r}")
        seen_names.add(clean_fn)
        validated_entries.append((clean_fn, data))
    return validated_entries, password


def _pack_ae2_entry(
    fn: str,
    data: bytes,
    pw_buf: bytearray,
    local_offset: int,
) -> tuple[bytes, bytes, bytes]:
    salt = os.urandom(AE2_SALT_LEN)
    enc_key: bytearray | None = None
    auth_key: bytearray | None = None
    try:
        enc_key, auth_key, pwd_verify = _derive_ae2_keys(pw_buf, salt)
        ciphertext = _ae2_ctr_crypt(data, enc_key)
        h = hmac.HMAC(bytes(auth_key), hashes.SHA1(), default_backend())
        h.update(bytes(ciphertext))
        auth_code = h.finalize()[:AE2_AUTH_CODE_LEN]
    finally:
        _zeroize_buffers(enc_key, auth_key)

    payload = salt + pwd_verify + bytes(ciphertext) + auth_code
    comp_size = len(payload)
    uncomp_size = len(data)
    fn_bytes = fn.encode("utf-8")

    extra_field_data = struct.pack("<H2sBH", 2, b"AE", 3, 0)
    extra_field_hdr = struct.pack("<HH", AE2_EXTRA_FIELD_ID, len(extra_field_data))
    extra_field = extra_field_hdr + extra_field_data

    lfh = (
        struct.pack(
            "<IHHHHHIIIHH",
            0x04034B50,
            51,
            1,
            99,
            0,
            0,
            0,
            comp_size,
            uncomp_size,
            len(fn_bytes),
            len(extra_field),
        )
        + fn_bytes
        + extra_field
    )
    cdh = (
        struct.pack(
            "<IHHHHHHIIIHHHHHII",
            0x02014B50,
            0x0333,
            51,
            1,
            99,
            0,
            0,
            0,
            comp_size,
            uncomp_size,
            len(fn_bytes),
            len(extra_field),
            0,
            0,
            0,
            0o100644 << 16,
            local_offset,
        )
        + fn_bytes
        + extra_field
    )
    return lfh, payload, cdh


def create_aes256_zip(
    files_or_filename: list[tuple[str, bytes]] | str,
    password_or_data: str | bytes,
    maybe_password: str | None = None,
) -> bytes:
    """Create a WinZip AE-2 AES-256 password-protected ZIP archive."""
    validated_entries, password = _normalize_zip_inputs(
        files_or_filename, password_or_data, maybe_password
    )

    pw_buf = bytearray(password.encode("utf-8"))
    body = bytearray()
    cd_records = bytearray()
    try:
        for fn, data in validated_entries:
            lfh, payload, cdh = _pack_ae2_entry(fn, data, pw_buf, len(body))
            body.extend(lfh)
            body.extend(payload)
            cd_records.extend(cdh)
    finally:
        _zeroize_buffers(pw_buf)

    cd_offset = len(body)
    cd_size = len(cd_records)
    total_entries = len(validated_entries)
    eocd = struct.pack(
        "<IHHHHIIH",
        0x06054B50,
        0,
        0,
        total_entries,
        total_entries,
        cd_size,
        cd_offset,
        0,
    )
    return bytes(body + cd_records + eocd)


def _parse_cd_entry(
    zip_bytes: bytes,
    cd_ptr: int,
    seen_names: set[str],
) -> tuple[int, tuple[int, int, int, str]]:
    if cd_ptr + 46 > len(zip_bytes):
        raise ValueError("Corrupt ZIP: truncated central directory entry.")
    sig = struct.unpack("<I", zip_bytes[cd_ptr : cd_ptr + 4])[0]
    if sig != 0x02014B50:
        raise ValueError("Corrupt ZIP: invalid central directory signature.")

    (
        _cd_sig,
        _ver_made,
        _ver_need,
        flags,
        method,
        _time,
        _date,
        _crc,
        comp_size,
        uncomp_size,
        fn_len,
        extra_len,
        comment_len,
        _disk_start,
        _int_attr,
        _ext_attr,
        local_offset,
    ) = struct.unpack("<IHHHHHHIIIHHHHHII", zip_bytes[cd_ptr : cd_ptr + 46])

    if method != 99 or (flags & 1) == 0:
        raise ValueError(
            "Archive is not encrypted with AES-256 password-protected ZIP (method 99)."
        )

    fn_start = cd_ptr + 46
    if fn_start + fn_len + extra_len + comment_len > len(zip_bytes):
        raise ValueError("Corrupt ZIP: central directory entry exceeds archive bounds.")
    raw_filename = zip_bytes[fn_start : fn_start + fn_len].decode("utf-8")
    filename = _validate_zip_entry_name(raw_filename)
    if filename in seen_names:
        raise ValueError(f"Duplicate ZIP entry filename: {filename!r}")
    next_cd_ptr = fn_start + fn_len + extra_len + comment_len
    return next_cd_ptr, (local_offset, comp_size, uncomp_size, filename)


def read_aes256_zip(
    zip_bytes: bytes,
    password: str,
) -> dict[str, bytes]:
    """Parse and decrypt files from a WinZip AE-2 AES-256 ZIP archive."""
    if len(zip_bytes) < 22:
        raise ValueError("Invalid ZIP file: header too short.")

    eocd_idx = zip_bytes.rfind(b"\x50\x4b\x05\x06")
    if eocd_idx == -1 or len(zip_bytes) - eocd_idx < 22:
        raise ValueError("Invalid ZIP file: missing end of central directory signature.")

    (
        _sig,
        _disk,
        _cd_disk,
        _disk_entries,
        total_entries,
        cd_size,
        cd_offset,
        _comment_len,
    ) = struct.unpack("<IHHHHIIH", zip_bytes[eocd_idx : eocd_idx + 22])

    if cd_offset > eocd_idx or cd_offset + cd_size > len(zip_bytes):
        raise ValueError("Corrupt ZIP: central directory extends beyond archive bounds.")

    pw_buf = bytearray(password.encode("utf-8"))
    results: dict[str, bytes] = {}
    seen_names: set[str] = set()
    total_uncompressed = 0
    cd_ptr = cd_offset
    try:
        for _ in range(total_entries):
            cd_ptr, meta = _parse_cd_entry(zip_bytes, cd_ptr, seen_names)
            _local_offset, _comp_size, uncomp_size, filename = meta
            seen_names.add(filename)

            total_uncompressed += uncomp_size
            if total_uncompressed > MAX_UNCOMPRESSED_SIZE:
                raise ValueError(
                    f"Archive uncompressed size exceeds limit ({MAX_UNCOMPRESSED_SIZE} bytes)."
                )

            results[filename] = _decrypt_single_entry(zip_bytes, meta, pw_buf)
    finally:
        _zeroize_buffers(pw_buf)

    return results


def _decrypt_single_entry(
    zip_bytes: bytes,
    meta: tuple[int, int, int, str],
    pw_buf: bytearray,
) -> bytes:
    """Validate headers, verify HMAC auth code, and decrypt payload for one ZIP entry."""
    local_offset, comp_size, uncomp_size, filename = meta
    if local_offset + 30 > len(zip_bytes):
        raise ValueError(f"Corrupt ZIP: local header out of bounds for {filename}")

    loc_sig, _v, _f, _m, _t, _d, _c, _l_comp, _l_uncomp, l_fn_len, l_extra_len = struct.unpack(
        "<IHHHHHIIIHH", zip_bytes[local_offset : local_offset + 30]
    )
    if loc_sig != 0x04034B50:
        raise ValueError(f"Corrupt ZIP: invalid local header signature for {filename}")

    payload_start = local_offset + 30 + l_fn_len + l_extra_len
    payload_end = payload_start + comp_size
    if payload_start > len(zip_bytes) or payload_end > len(zip_bytes):
        raise ValueError(f"Corrupt ZIP: payload extends beyond archive bounds for {filename}")
    payload = zip_bytes[payload_start:payload_end]
    if len(payload) < AE2_SALT_LEN + AE2_PWD_VERIFY_LEN + AE2_AUTH_CODE_LEN:
        raise ValueError(f"Payload too short for {filename}")

    salt = payload[:AE2_SALT_LEN]
    pwd_verify_in = payload[AE2_SALT_LEN : AE2_SALT_LEN + AE2_PWD_VERIFY_LEN]
    ciphertext = payload[AE2_SALT_LEN + AE2_PWD_VERIFY_LEN : len(payload) - AE2_AUTH_CODE_LEN]
    auth_code_in = payload[len(payload) - AE2_AUTH_CODE_LEN :]

    enc_key: bytearray | None = None
    auth_key: bytearray | None = None
    plaintext: bytearray | None = None
    try:
        enc_key, auth_key, pwd_verify = _derive_ae2_keys(pw_buf, salt)
        if not std_hmac.compare_digest(pwd_verify, pwd_verify_in):
            raise ValueError("Incorrect password for AES-256 ZIP archive.")

        h = hmac.HMAC(bytes(auth_key), hashes.SHA1(), default_backend())
        h.update(ciphertext)
        auth_code_calc = h.finalize()[:AE2_AUTH_CODE_LEN]
        if not std_hmac.compare_digest(auth_code_calc, auth_code_in):
            raise ValueError(
                "Authentication code verification failed (data corrupted or tampered)."
            )

        plaintext = _ae2_ctr_crypt(ciphertext, enc_key)
        if len(plaintext) != uncomp_size:
            raise ValueError(
                f"Decrypted payload size mismatch for {filename}: "
                f"expected {uncomp_size}, got {len(plaintext)}"
            )
        return bytes(plaintext)
    finally:
        _zeroize_buffers(enc_key, auth_key, plaintext)
