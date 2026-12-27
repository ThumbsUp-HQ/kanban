# Copyright 2026 Kanban Platform Contributors
# Apache-2.0 License. See LICENSE for details.
r"""Scrubbed, size-bounded cryptographic LemmaProofReceipt builder and verifier (KAN-857).

Layering Contract:
- Zero runtime or type-checking imports from `database`, `mcp`, `sqlalchemy`, or
  `kanban.services`, keeping `kanban.security.lemmas` free of DB dependencies so
  `mcp -/-> database` holds under `import-linter` and the zero-DB AST gate passes.
- Order of operations is strictly fail-closed:
  1. Recursive lone-surrogate scan (extended to Mapping keys/values, Sequence, set/frozenset)
     BEFORE scrubbing (since scrub_transcript_text strips surrogates silently).
  2. Strict pre-scrub NUL/control-char validation on `workspace_id`, `receipt_key_id`, and
     `receipt_id` (since scrub_transcript_text strips NUL bytes silently).
  3. Sensitive mapping-key pre-redaction (closing dict key/value Cookie/Auth split bypasses)
     plus scrub_transcript_payload() with raw and URL/base64-encoded extra_secrets/verdict_nonce.
  4. Post-scrub residual secret detector forbidding kb_*, shr_*, JWT, PEM, Cookie, __Host-*,
     and raw, URL-encoded, or Base64/Base64URL-encoded caller-supplied secrets.
  5. Canonical deterministic receipt_sha256 with domain prefix b"kanban/lemma-receipt/v1\\x00"
     and length-prefixed CRYP-01 keyed HMAC binding workspace_id and receipt_key_id.
  6. Strict <= 4096 UTF-8 byte cap enforced after scrubbing (never truncates JSON).
"""

from __future__ import annotations

import base64
import binascii
import hashlib
import hmac
import json
import math
import re
import time
import unicodedata
import urllib.parse
import uuid
from collections.abc import Mapping, Sequence
from dataclasses import dataclass
from functools import lru_cache
from typing import Any, Final, Literal

from pydantic import BaseModel, ConfigDict, Field

from kanban.security.keys import derive_subkey
from kanban.security.lemmas.ast import length_prefixed_bytes
from kanban.security.scrubber import (
    contains_lone_surrogates,
    outbound_secret_scrubber,
    scrub_transcript_payload,
)
from kanban.storage_contracts import LEMMA_RECEIPT_HKDF_INFO, LEMMA_RECEIPT_HKDF_PURPOSE

__all__ = [
    "FINGERPRINT_12_RE",
    "MAX_RECEIPT_BYTES",
    "RECEIPT_HMAC_DOMAIN",
    "RECEIPT_SCHEMA_VERSION",
    "LemmaProofReceipt",
    "LemmaProofReceiptOut",
    "ReceiptValidationError",
    "build_lemma_proof_receipt",
    "get_cached_catalog_digest_meta",
    "redact_sensitive_payload",
    "verify_lemma_proof_receipt",
]

RECEIPT_SCHEMA_VERSION: Final[str] = "kb-lemma-receipt/v1"
MAX_RECEIPT_BYTES: Final[int] = 4096
_MAX_CAPABILITY_MASK: Final[int] = 255
_MIN_SCRUB_VARIANT_LEN: Final[int] = 6
RECEIPT_HMAC_DOMAIN: Final[bytes] = b"kb-lemma-receipt-hmac/v1\x00"
_RECEIPT_HASH_PREFIX: Final[bytes] = LEMMA_RECEIPT_HKDF_INFO + b"\x00"
FINGERPRINT_12_RE: Final[re.Pattern[str]] = re.compile(r"^[0-9a-f]{12}$")

_SAFE_RECEIPT_TOKEN_KEYS: Final[frozenset[str]] = frozenset(
    {
        "fencing_token",
        "credential_fingerprint_12",
        "token_fingerprint_12",
    }
)

_SENSITIVE_KEY_NAMES: Final[frozenset[str]] = frozenset(
    {
        "cookie",
        "cookies",
        "set-cookie",
        "set_cookie",
        "authorization",
        "proxy-authorization",
        "proxy_authorization",
        "www-authenticate",
        "www_authenticate",
        "__host-kb_session",
        "host_kb_session",
        "kb_session",
        "__host-kb_csrf",
        "host_kb_csrf",
        "kb_csrf",
        "session_id",
        "session_token",
        "csrf_token",
        "x_csrf_token",
        "xsrf_token",
        "x_xsrf_token",
        "access_token",
        "refresh_token",
        "id_token",
        "auth_token",
        "bearer_token",
        "bearer",
        "oauth_token",
        "workload_token",
        "subject_token",
        "x_kb_subject_token",
        "ephemeral_token",
        "setup_token",
        "share_token",
        "validation_token",
        "runner_token",
        "enroll_token",
        "token",
        "jwt",
        "pat",
        "client_secret",
        "webhook_secret",
        "shared_secret",
        "totp_secret",
        "hmac_secret",
        "signing_secret",
        "api_key",
        "x_api_key",
        "apikey",
        "x_apikey",
        "verdict_nonce",
        "nonce",
        "password",
        "passwd",
        "pwd",
        "passphrase",
        "secret",
        "private_key",
        "secret_key",
        "signing_key",
        "encryption_key",
        "hmac_key",
        "master_kek",
        "auth_pepper",
        "session_hmac_key",
        "pepper",
        "kek",
        "dek",
        "x_kb_internal_auth",
        "x_kanban_internal_signature",
        "recovery_code",
        "recovery_codes",
        "otp",
        "totp",
        "credentials",
    }
)

_SENSITIVE_KEY_SUFFIXES: Final[tuple[str, ...]] = (
    "_secret",
    "_password",
    "_passwd",
    "_passphrase",
    "_private_key",
    "_api_key",
    "_apikey",
    "_access_token",
    "_refresh_token",
    "_session_token",
    "_bearer_token",
    "_auth_token",
    "_cookie",
    "_kek",
    "_pepper",
)

_RESIDUAL_SECRET_PATTERNS: Final[tuple[tuple[str, re.Pattern[str]], ...]] = (
    ("kanban_key", re.compile(r"\bkb_[a-z0-9_]+_[A-Za-z0-9_-]{8,}")),
    ("share_token", re.compile(r"(?<![A-Za-z0-9_-])shr_[A-Za-z0-9_-]{8,}")),
    ("jwt", re.compile(r"\beyJ[A-Za-z0-9_-]{6,}\.[A-Za-z0-9_-]{6,}\.")),
    ("pem_private_key", re.compile(r"-----BEGIN [A-Z0-9 ]*PRIVATE KEY")),
    (
        "cookie_kv",
        re.compile(r"(?i)(?:__Host-[A-Za-z0-9_.-]+|kb_session)\s*=(?!\[REDACTED:)"),
    ),
    (
        "cookie_header",
        re.compile(r"(?i)\b(?:Cookie|Set-Cookie)\s*:\s*(?!\[REDACTED:)"),
    ),
    ("basic_auth", re.compile(r"(?i)\bBasic\s+[A-Za-z0-9+/=]{12,}")),
)

_HEX64_RE: Final[re.Pattern[str]] = re.compile(r"^[0-9a-f]{64}$")
_PCT_UPPER_RE: Final[re.Pattern[str]] = re.compile(r"%[0-9A-F]{2}")
_B64URL_SPAN_RE: Final[re.Pattern[str]] = re.compile(r"[A-Za-z0-9+/_-]{4,}={0,2}")
_B64STD_SPAN_RE: Final[re.Pattern[str]] = re.compile(r"[A-Za-z0-9+/]{4,}={0,2}")
_UUID_CANONICAL_RE: Final[re.Pattern[str]] = re.compile(
    r"^[0-9a-fA-F]{8}-[0-9a-fA-F]{4}-[0-9a-fA-F]{4}-[0-9a-fA-F]{4}-[0-9a-fA-F]{12}$"
)

ReceiptVerdict = Literal[
    "PROVEN",
    "COUNTEREXAMPLE",
    "STALE_DEPENDENCY",
    "VACUOUS_ASSUMPTIONS",
    "COMPLEXITY_BUDGET_EXCEEDED",
    "UNVERIFIED",
]
_VALID_VERDICTS: Final[frozenset[str]] = frozenset(
    {
        "PROVEN",
        "COUNTEREXAMPLE",
        "STALE_DEPENDENCY",
        "VACUOUS_ASSUMPTIONS",
        "COMPLEXITY_BUDGET_EXCEEDED",
        "UNVERIFIED",
    }
)


class ReceiptValidationError(ValueError):
    """Raised when a LemmaProofReceipt fails unicode, secret, size, or schema checks."""

    def __init__(self, code: str, message: str) -> None:
        """Store machine-readable RFC 7807 error code without echoing sensitive values."""
        super().__init__(message)
        self.code = code


@dataclass(frozen=True, slots=True)
class LemmaProofReceipt:
    """Immutable, scrubbed, hash-verifiable proof receipt (<= 4096 UTF-8 bytes)."""

    schema_version: str
    receipt_id: str
    receipt_sha256: str
    request_id: str | None
    theorem_id: str
    discharged_lemmas: tuple[str, ...]
    failed_lemma: str | None
    spec_tree_sha256: str
    principal_id: str | None
    agent_principal_id: str | None
    workspace_id: str | None
    object_id: str | None
    capability_mask: int
    capabilities: tuple[str, ...]
    fencing_token: int | None
    delegation_depth: int
    credential_fingerprint_12: str | None
    verdict: str
    duration_us: int
    receipt_hmac_sha256: str | None = None
    receipt_key_id: str | None = None
    complete_sharing_verified: bool | None = None
    public_share_active: bool | None = None
    issued_at_unix_s: int | None = None
    reflected_constants_sha256: str | None = None

    def to_dict(self) -> dict[str, Any]:
        """Serialize receipt to a deterministic JSON-compatible dictionary."""
        out: dict[str, Any] = {
            "schema_version": self.schema_version,
            "receipt_id": self.receipt_id,
            "receipt_sha256": self.receipt_sha256,
            "request_id": self.request_id,
            "theorem_id": self.theorem_id,
            "discharged_lemmas": list(self.discharged_lemmas),
            "failed_lemma": self.failed_lemma,
            "spec_tree_sha256": self.spec_tree_sha256,
            "principal_id": self.principal_id,
            "agent_principal_id": self.agent_principal_id,
            "workspace_id": self.workspace_id,
            "object_id": self.object_id,
            "capability_mask": self.capability_mask,
            "capabilities": list(self.capabilities),
            "fencing_token": self.fencing_token,
            "delegation_depth": self.delegation_depth,
            "credential_fingerprint_12": self.credential_fingerprint_12,
            "verdict": self.verdict,
            "duration_us": self.duration_us,
            "receipt_hmac_sha256": self.receipt_hmac_sha256,
            "receipt_key_id": self.receipt_key_id,
            "complete_sharing_verified": self.complete_sharing_verified,
            "public_share_active": self.public_share_active,
        }
        if self.issued_at_unix_s is not None:
            out["issued_at_unix_s"] = self.issued_at_unix_s
        if self.reflected_constants_sha256 is not None:
            out["reflected_constants_sha256"] = self.reflected_constants_sha256
        return out


class LemmaProofReceiptOut(BaseModel):
    """Pydantic API contract for serialized kb-lemma-receipt/v1 proof receipts."""

    model_config = ConfigDict(extra="forbid")

    schema_version: str = Field(default=RECEIPT_SCHEMA_VERSION)
    receipt_id: str
    receipt_sha256: str
    request_id: str | None = None
    theorem_id: str
    discharged_lemmas: list[str] = Field(default_factory=list)
    failed_lemma: str | None = None
    spec_tree_sha256: str
    principal_id: str | None = None
    agent_principal_id: str | None = None
    workspace_id: str | None = None
    object_id: str | None = None
    capability_mask: int = 0
    capabilities: list[str] = Field(default_factory=list)
    fencing_token: int | None = None
    delegation_depth: int = 0
    credential_fingerprint_12: str | None = None
    verdict: str
    duration_us: int = 0
    receipt_hmac_sha256: str | None = None
    receipt_key_id: str | None = None
    complete_sharing_verified: bool | None = None
    public_share_active: bool | None = None
    issued_at_unix_s: int | None = None
    reflected_constants_sha256: str | None = None

    @classmethod
    def from_receipt(cls, receipt: LemmaProofReceipt) -> LemmaProofReceiptOut:
        """Convert an immutable LemmaProofReceipt dataclass into its Pydantic output schema."""
        return cls(**receipt.to_dict())


def _has_lone_surrogates_deep(value: Any) -> bool:  # noqa: ANN401
    """Check recursively for UTF-16 lone surrogates across mappings, sequences, and sets."""
    if isinstance(value, str):
        return contains_lone_surrogates(value)
    if isinstance(value, Mapping):
        return any(
            _has_lone_surrogates_deep(k) or _has_lone_surrogates_deep(v) for k, v in value.items()
        )
    if isinstance(value, (set, frozenset)):
        return any(_has_lone_surrogates_deep(item) for item in value)
    if isinstance(value, Sequence) and not isinstance(value, (bytes, bytearray, memoryview)):
        return any(_has_lone_surrogates_deep(item) for item in value)
    return False


def _has_forbidden_control_chars(value: str) -> bool:
    """Return True if value contains NUL, ASCII C0/DEL, C1, or Unicode line/format controls."""
    for ch in value:
        code = ord(ch)
        if code < 0x20 or code == 0x7F or 0x80 <= code <= 0x9F:  # noqa: PLR2004
            return True
        if ch in ("\u2028", "\u2029") or unicodedata.category(ch) in ("Cc", "Cf"):
            return True
    return False


def _is_sensitive_key_name(raw_key: str) -> bool:
    """Return True when a dictionary key matches a known credential, cookie, or secret name."""
    lowered = raw_key.strip().lower()
    if lowered in _SENSITIVE_KEY_NAMES:
        return True
    normalized = re.sub(r"[-.\s]+", "_", lowered).lstrip("_")
    if normalized in _SAFE_RECEIPT_TOKEN_KEYS:
        return False
    if normalized in _SENSITIVE_KEY_NAMES:
        return True
    return normalized.endswith(_SENSITIVE_KEY_SUFFIXES)


def _pre_redact_sensitive_keys(value: Any) -> Any:  # noqa: ANN401
    """Pre-redact mapping values under sensitive key names before string scrubbing."""
    if isinstance(value, Mapping):
        out: dict[str, Any] = {}
        for k, v in value.items():
            key_str = str(k)
            if _is_sensitive_key_name(key_str):
                out[key_str] = "[REDACTED:SENSITIVE_KEY]"
            else:
                out[key_str] = _pre_redact_sensitive_keys(v)
        return out
    if isinstance(value, (list, tuple)):
        return [_pre_redact_sensitive_keys(item) for item in value]
    if isinstance(value, (set, frozenset)):
        return [_pre_redact_sensitive_keys(item) for item in sorted(value, key=str)]
    return value


_CODE_SURROGATE: Final[str] = "INVALID_UTF8_SURROGATE"
_CODE_SECRET: Final[str] = "RECEIPT_SECRET_FORBIDDEN"  # noqa: S105
_CODE_TOO_LARGE: Final[str] = "RECEIPT_TOO_LARGE"
_CODE_INVALID_FIELD: Final[str] = "INVALID_RECEIPT_FIELD"


def _add_url_encoded_variants(variants: dict[str, None], value: str) -> None:
    """Insert single-, double-, lowercase-, and plus-quoted URL variants of value."""
    quoted = urllib.parse.quote(value, safe="")
    variants[quoted] = None
    if "%" in quoted:
        variants[_PCT_UPPER_RE.sub(lambda m: m.group(0).lower(), quoted)] = None
        dbl = urllib.parse.quote(quoted, safe="")
        variants[dbl] = None
        variants[_PCT_UPPER_RE.sub(lambda m: m.group(0).lower(), dbl)] = None

    quoted_plus = urllib.parse.quote_plus(value, safe="")
    variants[quoted_plus] = None
    if "%" in quoted_plus:
        variants[_PCT_UPPER_RE.sub(lambda m: m.group(0).lower(), quoted_plus)] = None


def _encoded_secret_variants(raw_secret: str) -> tuple[str, ...]:
    """Generate deterministic URL-encoded and Base64/Base64URL variants for a caller secret."""
    variants: dict[str, None] = {raw_secret: None}

    quoted = urllib.parse.quote(raw_secret, safe="")
    _add_url_encoded_variants(variants, raw_secret)

    raw_bytes = raw_secret.encode("utf-8", errors="strict")
    pct_all_upper = "".join(f"%{b:02X}" for b in raw_bytes)
    variants[pct_all_upper] = None
    variants[pct_all_upper.lower()] = None

    for candidate_bytes in (raw_bytes, quoted.encode("ascii")):
        b64_std = base64.b64encode(candidate_bytes).decode("ascii")
        b64_url = base64.urlsafe_b64encode(candidate_bytes).decode("ascii")
        for b64_variant in (
            b64_std,
            b64_std.rstrip("="),
            b64_url,
            b64_url.rstrip("="),
        ):
            variants[b64_variant] = None
            _add_url_encoded_variants(variants, b64_variant)

    if len(raw_bytes) >= _MIN_SCRUB_VARIANT_LEN:
        for pad_len in (0, 1, 2):
            padded = (b"\x00" * pad_len) + raw_bytes
            start_chars = (pad_len + 1) if pad_len > 0 else 0
            rem = len(padded) % 3
            end_trim = 1 if rem != 0 else 0
            for enc_fn in (base64.b64encode, base64.urlsafe_b64encode):
                enc = enc_fn(padded).decode("ascii").rstrip("=")
                inner = enc[start_chars : len(enc) - end_trim if end_trim else len(enc)]
                if len(inner) >= _MIN_SCRUB_VARIANT_LEN:
                    variants[inner] = None
                    _add_url_encoded_variants(variants, inner)

    return tuple(variants.keys())


def _expand_scrub_secrets(
    extra_secrets: Sequence[str],
    verdict_nonce: str | None,
) -> tuple[str, ...]:
    """Expand caller secrets of scrub-eligible length (>= 6 chars) with encoded variants."""
    expanded: dict[str, None] = {}
    for raw in (*extra_secrets, verdict_nonce or ""):
        if raw and len(raw) >= _MIN_SCRUB_VARIANT_LEN:
            for variant in _encoded_secret_variants(raw):
                if len(variant) >= _MIN_SCRUB_VARIANT_LEN:
                    expanded[variant] = None
    return tuple(expanded.keys())


def _b64_slice_contains_secret(
    stripped_slice: str,
    caller_secrets: Sequence[str],
    secret_bytes_list: Sequence[bytes],
    *,
    urlsafe: bool,
) -> bool:
    """Decode one quantum-aligned base64 slice and check raw or percent-encoded secret bytes."""
    if len(stripped_slice) < 4 or len(stripped_slice) % 4 == 1:  # noqa: PLR2004
        return False
    padded = stripped_slice + ("=" * ((4 - (len(stripped_slice) % 4)) % 4))
    decoder = base64.urlsafe_b64decode if urlsafe else base64.b64decode
    try:
        decoded = decoder(padded.encode("ascii"))
    except (binascii.Error, ValueError):
        return False
    if any(sec_b in decoded for sec_b in secret_bytes_list):
        return True
    latin_text = decoded.decode("latin-1")
    if "%" in latin_text or "+" in latin_text:
        unq = urllib.parse.unquote(latin_text)
        unq_plus = urllib.parse.unquote_plus(latin_text)
        if any(sec in unq or sec in unq_plus for sec in caller_secrets):
            return True
    return False


def _b64_token_contains_secret(
    token: str,
    caller_secrets: Sequence[str],
    secret_bytes_list: Sequence[bytes],
    *,
    urlsafe: bool,
) -> bool:
    """Check all 4 Base64 quantum offsets across token so arbitrary prefixes cannot hide secrets."""
    if _HEX64_RE.fullmatch(token) is not None or _UUID_CANONICAL_RE.fullmatch(token) is not None:
        return False
    stripped = token.rstrip("=")
    return any(
        _b64_slice_contains_secret(
            stripped[offset:],
            caller_secrets,
            secret_bytes_list,
            urlsafe=urlsafe,
        )
        for offset in range(min(4, len(stripped)))
    )


def _assert_no_caller_secret_leak(
    serialized_json: str,
    caller_secrets: Sequence[str],
) -> None:
    """Reject raw, URL-encoded, or Base64/Base64URL-encoded caller secrets in serialized_json."""
    unquoted_1 = urllib.parse.unquote(serialized_json)
    unquoted_2 = urllib.parse.unquote(unquoted_1)
    unquoted_plus = urllib.parse.unquote_plus(serialized_json)

    secret_bytes_list = [s.encode("utf-8", errors="strict") for s in caller_secrets]
    for raw in caller_secrets:
        for variant in _encoded_secret_variants(raw):
            if variant in serialized_json:
                msg = "Receipt payload rejected due to residual caller secret substring"
                raise ReceiptValidationError(_CODE_SECRET, msg)
        if raw in unquoted_1 or raw in unquoted_2 or raw in unquoted_plus:
            msg = "Receipt payload rejected due to URL-encoded caller secret substring"
            raise ReceiptValidationError(_CODE_SECRET, msg)

    scan_views = tuple(dict.fromkeys((serialized_json, unquoted_1, unquoted_2, unquoted_plus)))
    for view in scan_views:
        for match in _B64URL_SPAN_RE.finditer(view):
            if _b64_token_contains_secret(
                match.group(0), caller_secrets, secret_bytes_list, urlsafe=True
            ):
                msg = "Receipt payload rejected due to Base64URL-encoded caller secret substring"
                raise ReceiptValidationError(_CODE_SECRET, msg)
        for match in _B64STD_SPAN_RE.finditer(view):
            if _b64_token_contains_secret(
                match.group(0), caller_secrets, secret_bytes_list, urlsafe=False
            ):
                msg = "Receipt payload rejected due to Base64-encoded caller secret substring"
                raise ReceiptValidationError(_CODE_SECRET, msg)


def _assert_no_residual_secrets(
    serialized_json: str,
    *,
    extra_secrets: Sequence[str] = (),
    verdict_nonce: str | None = None,
) -> None:
    """Reject serialized JSON if any residual secret pattern or caller secret survives."""
    for label, pattern in _RESIDUAL_SECRET_PATTERNS:
        if pattern.search(serialized_json) is not None:
            msg = f"Receipt payload rejected due to residual secret pattern ({label})"
            raise ReceiptValidationError(_CODE_SECRET, msg)
    if outbound_secret_scrubber(serialized_json).redacted:
        msg = "Receipt payload rejected due to residual outbound secret pattern"
        raise ReceiptValidationError(_CODE_SECRET, msg)
    caller_secrets = [s for s in (*extra_secrets, verdict_nonce or "") if s]
    if caller_secrets:
        _assert_no_caller_secret_leak(serialized_json, caller_secrets)


def redact_sensitive_payload(
    value: Any,  # noqa: ANN401
    *,
    verdict_nonce: str | None = None,
    extra_secrets: Sequence[str] = (),
) -> Any:  # noqa: ANN401
    """Reject lone surrogates, pre-redact sensitive dict keys, and scrub payload values."""
    if _has_lone_surrogates_deep(value) or _has_lone_surrogates_deep(
        (verdict_nonce, extra_secrets)
    ):
        msg = "Receipt input contains forbidden UTF-16 lone surrogate code point"
        raise ReceiptValidationError(_CODE_SURROGATE, msg)
    pre_redacted = _pre_redact_sensitive_keys(value)
    expanded_secrets = _expand_scrub_secrets(extra_secrets, verdict_nonce)
    return scrub_transcript_payload(
        pre_redacted,
        verdict_nonce=verdict_nonce,
        extra_secrets=expanded_secrets,
    )


def _canonical_body_bytes(receipt_dict: Mapping[str, Any]) -> bytes:
    """Encode receipt payload deterministically excluding derived hash/MAC fields."""
    excluded = {"receipt_sha256", "receipt_hmac_sha256", "receipt_key_id"}
    opt_none = {"issued_at_unix_s", "reflected_constants_sha256"}
    body = {
        k: v
        for k, v in receipt_dict.items()
        if k not in excluded and not (k in opt_none and v is None)
    }
    return json.dumps(
        body, sort_keys=True, separators=(",", ":"), ensure_ascii=False, allow_nan=False
    ).encode("utf-8")


def _compute_receipt_sha256(receipt_dict: Mapping[str, Any]) -> str:
    """Compute domain-separated SHA-256 over canonical scrubbed receipt body bytes."""
    return hashlib.sha256(_RECEIPT_HASH_PREFIX + _canonical_body_bytes(receipt_dict)).hexdigest()


def _compute_receipt_hmac(
    *,
    master_kek: bytes,
    receipt_sha256: str,
    workspace_id: str | None,
    receipt_key_id: str | None = None,
) -> str:
    """Compute CRYP-01 HKDF-derived HMAC-SHA256 using injective length-prefixed framing."""
    # CASCADING CONTRACT [CRYP-01]: Frozen MASTER_KEK HKDF purpose "lemma-receipt/v1"
    # (info = b"kanban/lemma-receipt/v1").
    subkey = derive_subkey(master_kek, LEMMA_RECEIPT_HKDF_PURPOSE)
    ws_tag = (
        b"\x00" if workspace_id is None else b"\x01" + workspace_id.encode("utf-8", errors="strict")
    )
    kid_tag = (
        b"\x00"
        if receipt_key_id is None
        else b"\x01" + receipt_key_id.encode("utf-8", errors="strict")
    )
    msg = length_prefixed_bytes(
        RECEIPT_HMAC_DOMAIN,
        ws_tag,
        kid_tag,
        bytes.fromhex(receipt_sha256),
    )
    return hmac.new(subkey, msg, hashlib.sha256).hexdigest()


def _validate_clean_identifier_str(val: object, field_name: str) -> None:
    """Reject empty/whitespace strings or NUL/control characters on critical receipt fields."""
    if not isinstance(val, str) or not val.strip() or _has_forbidden_control_chars(val):
        msg = f"{field_name} must be a non-empty string without NUL or control characters"
        raise ReceiptValidationError(_CODE_INVALID_FIELD, msg)


def _normalize_optional_uuid_str(val: object, *, field_name: str) -> str | None:
    if val is None:
        return None
    if isinstance(val, uuid.UUID):
        return str(val)
    if not isinstance(val, str):
        msg = f"{field_name} must be a UUID, string, or None"
        raise ReceiptValidationError(_CODE_INVALID_FIELD, msg)
    _validate_clean_identifier_str(val, field_name)
    return val


def _scrub_scalar_str(
    val: str | None,
    *,
    verdict_nonce: str | None,
    extra_secrets: Sequence[str],
) -> str | None:
    if val is None:
        return None
    cleaned = redact_sensitive_payload(
        val,
        verdict_nonce=verdict_nonce,
        extra_secrets=extra_secrets,
    )
    return str(cleaned)


def _validate_receipt_scalars(  # noqa: C901, PLR0913
    *,
    receipt_id: object,
    theorem_id: object,
    verdict: object,
    failed_lemma: object,
    capability_mask: object,
    delegation_depth: object,
    fencing_token: object,
    duration_us: object,
    credential_fingerprint_12: object,
    issued_at_unix_s: object = None,
    reflected_constants_sha256: object = None,
) -> None:
    _validate_clean_identifier_str(receipt_id, "receipt_id")
    if not isinstance(theorem_id, str) or not theorem_id.strip():
        msg = "theorem_id must be a non-empty string"
        raise ReceiptValidationError(_CODE_INVALID_FIELD, msg)
    if not isinstance(verdict, str) or verdict not in _VALID_VERDICTS:
        msg = f"Unsupported receipt verdict: {verdict!r}"
        raise ReceiptValidationError(_CODE_INVALID_FIELD, msg)
    if failed_lemma is not None and (not isinstance(failed_lemma, str) or not failed_lemma.strip()):
        msg = "failed_lemma must be a non-empty string or None"
        raise ReceiptValidationError(_CODE_INVALID_FIELD, msg)
    if (verdict == "PROVEN") != (failed_lemma is None):
        msg = "verdict == 'PROVEN' iff failed_lemma is None invariant violated"
        raise ReceiptValidationError(_CODE_INVALID_FIELD, msg)
    if (
        not isinstance(capability_mask, int)
        or isinstance(capability_mask, bool)
        or not (0 <= capability_mask <= _MAX_CAPABILITY_MASK)
    ):
        msg = "capability_mask must be an integer in [0, 255]"
        raise ReceiptValidationError(_CODE_INVALID_FIELD, msg)
    if (
        not isinstance(delegation_depth, int)
        or isinstance(delegation_depth, bool)
        or delegation_depth < 0
    ):
        msg = "delegation_depth must be a non-negative integer"
        raise ReceiptValidationError(_CODE_INVALID_FIELD, msg)
    if fencing_token is not None and (
        not isinstance(fencing_token, int) or isinstance(fencing_token, bool) or fencing_token < 0
    ):
        msg = "fencing_token must be a non-negative integer or None"
        raise ReceiptValidationError(_CODE_INVALID_FIELD, msg)
    if not isinstance(duration_us, int) or isinstance(duration_us, bool) or duration_us < 0:
        msg = "duration_us must be a non-negative integer"
        raise ReceiptValidationError(_CODE_INVALID_FIELD, msg)
    if credential_fingerprint_12 is not None and (
        not isinstance(credential_fingerprint_12, str)
        or FINGERPRINT_12_RE.fullmatch(credential_fingerprint_12) is None
    ):
        msg = "credential_fingerprint_12 must be exactly 12 lowercase hex characters"
        raise ReceiptValidationError(_CODE_INVALID_FIELD, msg)
    if issued_at_unix_s is not None and (
        not isinstance(issued_at_unix_s, int)
        or isinstance(issued_at_unix_s, bool)
        or issued_at_unix_s < 0
    ):
        msg = "issued_at_unix_s must be a non-negative integer or None"
        raise ReceiptValidationError(_CODE_INVALID_FIELD, msg)
    if reflected_constants_sha256 is not None and (
        not isinstance(reflected_constants_sha256, str)
        or _HEX64_RE.fullmatch(reflected_constants_sha256) is None
    ):
        msg = "reflected_constants_sha256 must be a 64-character lowercase hex digest or None"
        raise ReceiptValidationError(_CODE_INVALID_FIELD, msg)


def _resolve_validated_receipt_id(receipt_id: object) -> str:
    """Resolve explicit or generated receipt_id and validate against empty/control chars."""
    if receipt_id is None:
        return str(uuid.uuid4())
    if not isinstance(receipt_id, (uuid.UUID, str)):
        msg = "receipt_id must be a UUID, string, or None"
        raise ReceiptValidationError(_CODE_INVALID_FIELD, msg)
    resolved = str(receipt_id)
    _validate_clean_identifier_str(resolved, "receipt_id")
    return resolved


def build_lemma_proof_receipt(  # noqa: PLR0913
    *,
    theorem_id: str,
    discharged_lemmas: Sequence[str],
    spec_tree_sha256: str,
    verdict: str,
    request_id: str | None = None,
    failed_lemma: str | None = None,
    principal_id: uuid.UUID | str | None = None,
    agent_principal_id: uuid.UUID | str | None = None,
    workspace_id: uuid.UUID | str | None = None,
    object_id: uuid.UUID | str | None = None,
    capability_mask: int = 0,
    capabilities: Sequence[str] = (),
    fencing_token: int | None = None,
    delegation_depth: int = 0,
    credential_fingerprint_12: str | None = None,
    duration_us: int | None = None,
    receipt_id: uuid.UUID | str | None = None,
    master_kek: bytes | None = None,
    master_kek_kid: str | None = None,
    complete_sharing_verified: bool | None = None,
    public_share_active: bool | None = None,
    issued_at_unix_s: int | None = None,
    reflected_constants_sha256: str | None = None,
    verdict_nonce: str | None = None,
    extra_secrets: Sequence[str] = (),
) -> LemmaProofReceipt:
    """Build a scrubbed, bounded (<= 4096B), hash-verified LemmaProofReceipt."""
    t0 = time.perf_counter_ns()
    if _has_lone_surrogates_deep(
        (
            theorem_id,
            discharged_lemmas,
            spec_tree_sha256,
            verdict,
            request_id,
            failed_lemma,
            principal_id,
            agent_principal_id,
            workspace_id,
            object_id,
            capabilities,
            receipt_id,
            master_kek_kid,
            reflected_constants_sha256,
            verdict_nonce,
            extra_secrets,
        )
    ):
        msg = "Receipt input contains forbidden UTF-16 lone surrogate code point"
        raise ReceiptValidationError(_CODE_SURROGATE, msg)

    raw_spec: object = spec_tree_sha256
    if not isinstance(raw_spec, str) or _HEX64_RE.fullmatch(raw_spec) is None:
        msg = "spec_tree_sha256 must be a 64-character lowercase hex digest"
        raise ReceiptValidationError(_CODE_INVALID_FIELD, msg)

    resolved_receipt_id = _resolve_validated_receipt_id(receipt_id)
    norm_ws_id = _normalize_optional_uuid_str(workspace_id, field_name="workspace_id")
    if master_kek_kid is not None:
        _validate_clean_identifier_str(master_kek_kid, "receipt_key_id")

    _validate_receipt_scalars(
        receipt_id=resolved_receipt_id,
        theorem_id=theorem_id,
        verdict=verdict,
        failed_lemma=failed_lemma,
        capability_mask=capability_mask,
        delegation_depth=delegation_depth,
        fencing_token=fencing_token,
        duration_us=0 if duration_us is None else duration_us,
        credential_fingerprint_12=credential_fingerprint_12,
        issued_at_unix_s=issued_at_unix_s,
        reflected_constants_sha256=reflected_constants_sha256,
    )

    raw_fields: dict[str, Any] = {
        "schema_version": RECEIPT_SCHEMA_VERSION,
        "receipt_id": resolved_receipt_id,
        "request_id": request_id,
        "theorem_id": theorem_id,
        "discharged_lemmas": [str(item) for item in discharged_lemmas],
        "failed_lemma": failed_lemma,
        "spec_tree_sha256": raw_spec,
        "principal_id": _normalize_optional_uuid_str(principal_id, field_name="principal_id"),
        "agent_principal_id": _normalize_optional_uuid_str(
            agent_principal_id, field_name="agent_principal_id"
        ),
        "workspace_id": norm_ws_id,
        "object_id": _normalize_optional_uuid_str(object_id, field_name="object_id"),
        "capability_mask": capability_mask,
        "capabilities": [str(cap) for cap in capabilities],
        "fencing_token": fencing_token,
        "delegation_depth": delegation_depth,
        "credential_fingerprint_12": credential_fingerprint_12,
        "verdict": verdict,
        "complete_sharing_verified": complete_sharing_verified,
        "public_share_active": public_share_active,
    }
    if issued_at_unix_s is not None:
        raw_fields["issued_at_unix_s"] = issued_at_unix_s
    if reflected_constants_sha256 is not None:
        raw_fields["reflected_constants_sha256"] = reflected_constants_sha256

    scrubbed: dict[str, Any] = redact_sensitive_payload(
        raw_fields,
        verdict_nonce=verdict_nonce,
        extra_secrets=extra_secrets,
    )
    elapsed_us = (
        duration_us if duration_us is not None else max(0, (time.perf_counter_ns() - t0) // 1000)
    )
    scrubbed["duration_us"] = elapsed_us

    _validate_receipt_scalars(
        receipt_id=scrubbed.get("receipt_id"),
        theorem_id=scrubbed.get("theorem_id"),
        verdict=scrubbed.get("verdict"),
        failed_lemma=scrubbed.get("failed_lemma"),
        capability_mask=scrubbed.get("capability_mask"),
        delegation_depth=scrubbed.get("delegation_depth"),
        fencing_token=scrubbed.get("fencing_token"),
        duration_us=elapsed_us,
        credential_fingerprint_12=scrubbed.get("credential_fingerprint_12"),
        issued_at_unix_s=scrubbed.get("issued_at_unix_s"),
        reflected_constants_sha256=scrubbed.get("reflected_constants_sha256"),
    )

    receipt_sha256 = _compute_receipt_sha256(scrubbed)
    scrubbed["receipt_sha256"] = receipt_sha256

    receipt_hmac: str | None = None
    effective_kid: str | None = None
    if master_kek is not None:
        effective_kid = _scrub_scalar_str(
            master_kek_kid,
            verdict_nonce=verdict_nonce,
            extra_secrets=extra_secrets,
        )
        if effective_kid is not None:
            _validate_clean_identifier_str(effective_kid, "receipt_key_id")
        receipt_hmac = _compute_receipt_hmac(
            master_kek=master_kek,
            receipt_sha256=receipt_sha256,
            workspace_id=scrubbed["workspace_id"],
            receipt_key_id=effective_kid,
        )
    scrubbed["receipt_hmac_sha256"] = receipt_hmac
    scrubbed["receipt_key_id"] = effective_kid

    serialized = json.dumps(
        scrubbed, sort_keys=True, separators=(",", ":"), ensure_ascii=False, allow_nan=False
    )
    _assert_no_residual_secrets(
        serialized,
        extra_secrets=extra_secrets,
        verdict_nonce=verdict_nonce,
    )
    byte_len = len(serialized.encode("utf-8"))
    if byte_len > MAX_RECEIPT_BYTES:
        msg = f"Serialized LemmaProofReceipt ({byte_len} bytes) exceeds {MAX_RECEIPT_BYTES} bytes"
        raise ReceiptValidationError(_CODE_TOO_LARGE, msg)

    return LemmaProofReceipt(
        schema_version=str(scrubbed["schema_version"]),
        receipt_id=str(scrubbed["receipt_id"]),
        receipt_sha256=receipt_sha256,
        request_id=scrubbed["request_id"],
        theorem_id=str(scrubbed["theorem_id"]),
        discharged_lemmas=tuple(scrubbed["discharged_lemmas"]),
        failed_lemma=scrubbed["failed_lemma"],
        spec_tree_sha256=str(scrubbed["spec_tree_sha256"]),
        principal_id=scrubbed["principal_id"],
        agent_principal_id=scrubbed["agent_principal_id"],
        workspace_id=scrubbed["workspace_id"],
        object_id=scrubbed["object_id"],
        capability_mask=int(scrubbed["capability_mask"]),
        capabilities=tuple(scrubbed["capabilities"]),
        fencing_token=scrubbed["fencing_token"],
        delegation_depth=int(scrubbed["delegation_depth"]),
        credential_fingerprint_12=scrubbed["credential_fingerprint_12"],
        verdict=str(scrubbed["verdict"]),
        duration_us=int(scrubbed["duration_us"]),
        receipt_hmac_sha256=receipt_hmac,
        receipt_key_id=effective_kid,
        complete_sharing_verified=scrubbed["complete_sharing_verified"],
        public_share_active=scrubbed["public_share_active"],
        issued_at_unix_s=scrubbed.get("issued_at_unix_s"),
        reflected_constants_sha256=scrubbed.get("reflected_constants_sha256"),
    )


def _verify_receipt_hmac(
    receipt_data: Mapping[str, Any],
    *,
    raw_sha: str,
    master_kek: bytes,
) -> bool:
    raw_hmac = receipt_data.get("receipt_hmac_sha256")
    ws_val = receipt_data.get("workspace_id")
    kid_val = receipt_data.get("receipt_key_id")
    if not isinstance(raw_hmac, str) or _HEX64_RE.fullmatch(raw_hmac) is None:
        return False
    if ws_val is not None and (
        not isinstance(ws_val, str) or not ws_val.strip() or _has_forbidden_control_chars(ws_val)
    ):
        return False
    if kid_val is not None and (
        not isinstance(kid_val, str) or not kid_val.strip() or _has_forbidden_control_chars(kid_val)
    ):
        return False
    expected_hmac = _compute_receipt_hmac(
        master_kek=master_kek,
        receipt_sha256=raw_sha,
        workspace_id=ws_val,
        receipt_key_id=kid_val,
    )
    return hmac.compare_digest(raw_hmac, expected_hmac)


_REQUIRED_RECEIPT_KEYS: Final[tuple[str, ...]] = (
    "receipt_id",
    "theorem_id",
    "discharged_lemmas",
    "capability_mask",
    "delegation_depth",
    "capabilities",
    "duration_us",
    "verdict",
)
_OPTIONAL_STR_KEYS: Final[tuple[str, ...]] = (
    "request_id",
    "failed_lemma",
    "principal_id",
    "agent_principal_id",
    "workspace_id",
    "object_id",
    "receipt_hmac_sha256",
    "receipt_key_id",
    "reflected_constants_sha256",
)
_OPTIONAL_BOOL_KEYS: Final[tuple[str, ...]] = (
    "complete_sharing_verified",
    "public_share_active",
)
_ALLOWED_RECEIPT_KEYS: Final[frozenset[str]] = frozenset(
    {
        "schema_version",
        "receipt_sha256",
        "spec_tree_sha256",
        "fencing_token",
        "credential_fingerprint_12",
        "issued_at_unix_s",
        *_REQUIRED_RECEIPT_KEYS,
        *_OPTIONAL_STR_KEYS,
        *_OPTIONAL_BOOL_KEYS,
    }
)


def _has_valid_receipt_envelope(  # noqa: PLR0911
    receipt_data: object,
    expected_workspace_id: uuid.UUID | str | None,
) -> tuple[Mapping[str, Any], str] | None:
    if not isinstance(receipt_data, Mapping):
        return None
    keys = set(receipt_data.keys())
    if not keys.issubset(_ALLOWED_RECEIPT_KEYS) or any(
        k not in receipt_data for k in _REQUIRED_RECEIPT_KEYS
    ):
        return None
    raw_sha = receipt_data.get("receipt_sha256")
    spec_sha = receipt_data.get("spec_tree_sha256")
    discharged = receipt_data.get("discharged_lemmas")
    caps = receipt_data.get("capabilities")
    fp12 = receipt_data.get("credential_fingerprint_12")
    fp_ok = fp12 is None or (
        isinstance(fp12, str) and FINGERPRINT_12_RE.fullmatch(fp12) is not None
    )
    ws_val = receipt_data.get("workspace_id")
    kid_val = receipt_data.get("receipt_key_id")
    hmac_val = receipt_data.get("receipt_hmac_sha256")
    if ws_val is not None and (
        not isinstance(ws_val, str) or not ws_val.strip() or _has_forbidden_control_chars(ws_val)
    ):
        return None
    if kid_val is not None and (
        not isinstance(kid_val, str) or not kid_val.strip() or _has_forbidden_control_chars(kid_val)
    ):
        return None
    if kid_val is not None and hmac_val is None:
        return None
    if hmac_val is not None and (
        not isinstance(hmac_val, str) or _HEX64_RE.fullmatch(hmac_val) is None
    ):
        return None

    ws_ok = expected_workspace_id is None or ws_val == str(expected_workspace_id)
    opt_types_ok = all(
        receipt_data.get(k) is None or isinstance(receipt_data.get(k), str)
        for k in _OPTIONAL_STR_KEYS
    ) and all(
        receipt_data.get(k) is None or isinstance(receipt_data.get(k), bool)
        for k in _OPTIONAL_BOOL_KEYS
    )
    lists_ok = (
        isinstance(discharged, (list, tuple))
        and all(isinstance(x, str) for x in discharged)
        and isinstance(caps, (list, tuple))
        and all(isinstance(x, str) for x in caps)
    )
    valid_meta = (
        receipt_data.get("schema_version") == RECEIPT_SCHEMA_VERSION
        and not _has_lone_surrogates_deep(receipt_data)
        and isinstance(raw_sha, str)
        and _HEX64_RE.fullmatch(raw_sha) is not None
        and isinstance(spec_sha, str)
        and _HEX64_RE.fullmatch(spec_sha) is not None
        and fp_ok
        and ws_ok
        and opt_types_ok
        and lists_ok
    )
    if not valid_meta or not isinstance(raw_sha, str):
        return None
    try:
        _validate_receipt_scalars(
            receipt_id=receipt_data.get("receipt_id"),
            theorem_id=receipt_data.get("theorem_id"),
            verdict=receipt_data.get("verdict"),
            failed_lemma=receipt_data.get("failed_lemma"),
            capability_mask=receipt_data.get("capability_mask"),
            delegation_depth=receipt_data.get("delegation_depth"),
            fencing_token=receipt_data.get("fencing_token"),
            duration_us=receipt_data.get("duration_us"),
            credential_fingerprint_12=fp12,
            issued_at_unix_s=receipt_data.get("issued_at_unix_s"),
            reflected_constants_sha256=receipt_data.get("reflected_constants_sha256"),
        )
    except ReceiptValidationError:
        return None
    return receipt_data, raw_sha


def _is_valid_finite_non_neg_number(val: object) -> bool:
    """Return True when val is a finite non-boolean int or float >= 0."""
    return (
        not isinstance(val, bool)
        and isinstance(val, (int, float))
        and math.isfinite(val)
        and val >= 0
    )


def _verify_receipt_freshness(
    mapping_data: Mapping[str, Any],
    *,
    max_age_s: float | None,
    now_unix_s: float | None,
) -> bool:
    """Verify issued_at_unix_s falls within [now - max_age_s, now] when max_age_s is set."""
    if max_age_s is None:
        return True
    raw_max: object = max_age_s
    if not _is_valid_finite_non_neg_number(raw_max):
        return False
    issued_at = mapping_data.get("issued_at_unix_s")
    if isinstance(issued_at, bool) or not isinstance(issued_at, int) or issued_at < 0:
        return False
    if now_unix_s is None:
        eff_now = time.time()
    else:
        raw_now: object = now_unix_s
        if (
            isinstance(raw_now, bool)
            or not isinstance(raw_now, (int, float))
            or not math.isfinite(raw_now)
        ):
            return False
        eff_now = float(raw_now)
    age = eff_now - float(issued_at)
    return 0.0 <= age <= float(max_age_s)


def _verify_ttl_and_reflected_constants(
    mapping_data: Mapping[str, Any],
    *,
    max_age_s: float | None,
    now_unix_s: float | None,
    expected_reflected_constants_sha256: str | None,
    verify_reflected_constants: bool,
) -> bool:
    """Verify optional TTL freshness window and reflected_constants_sha256 catalog digest."""
    raw_verify_rc: object = verify_reflected_constants
    if not isinstance(raw_verify_rc, bool):
        return False
    if not _verify_receipt_freshness(
        mapping_data,
        max_age_s=max_age_s,
        now_unix_s=now_unix_s,
    ):
        return False

    target_rc: object = expected_reflected_constants_sha256
    if target_rc is None and raw_verify_rc:
        target_rc = get_cached_catalog_digest_meta()[1]
    if target_rc is not None:
        if not isinstance(target_rc, str) or _HEX64_RE.fullmatch(target_rc) is None:
            return False
        actual_rc = mapping_data.get("reflected_constants_sha256")
        if not isinstance(actual_rc, str) or not hmac.compare_digest(actual_rc, target_rc):
            return False
    return True


def _resolve_effective_hmac_requirement(
    mapping_data: Mapping[str, Any],
    *,
    master_kek: bytes | None,
    require_hmac: bool | None,
) -> bool | None:
    """Resolve effective HMAC enforcement flag, returning None on invalid/missing key config."""
    raw_req_hmac: object = require_hmac
    if raw_req_hmac is not None and not isinstance(raw_req_hmac, bool):
        return None
    has_hmac_fields = (
        mapping_data.get("receipt_hmac_sha256") is not None
        or mapping_data.get("receipt_key_id") is not None
    )
    if master_kek is not None:
        eff_require_hmac = True
    elif raw_req_hmac is None:
        eff_require_hmac = has_hmac_fields
    else:
        eff_require_hmac = raw_req_hmac
    if eff_require_hmac and master_kek is None:
        return None
    return eff_require_hmac


def verify_lemma_proof_receipt(  # noqa: PLR0911, PLR0913
    receipt_data: object,
    *,
    master_kek: bytes | None = None,
    expected_workspace_id: uuid.UUID | str | None = None,
    require_hmac: bool | None = None,
    max_age_s: float | None = None,
    now_unix_s: float | None = None,
    expected_reflected_constants_sha256: str | None = None,
    verify_reflected_constants: bool = False,
    extra_secrets: Sequence[str] = (),
    verdict_nonce: str | None = None,
) -> bool:
    """Verify schema, size cap, secret hygiene, SHA-256, TTL/constants, and CRYP-01 HMAC."""
    envelope = _has_valid_receipt_envelope(receipt_data, expected_workspace_id)
    if envelope is None:
        return False
    mapping_data, raw_sha = envelope
    eff_require_hmac = _resolve_effective_hmac_requirement(
        mapping_data,
        master_kek=master_kek,
        require_hmac=require_hmac,
    )
    if eff_require_hmac is None:
        return False

    if not _verify_ttl_and_reflected_constants(
        mapping_data,
        max_age_s=max_age_s,
        now_unix_s=now_unix_s,
        expected_reflected_constants_sha256=expected_reflected_constants_sha256,
        verify_reflected_constants=verify_reflected_constants,
    ):
        return False

    try:
        serialized = json.dumps(
            dict(mapping_data),
            sort_keys=True,
            separators=(",", ":"),
            ensure_ascii=False,
            allow_nan=False,
        )
        if len(serialized.encode("utf-8")) > MAX_RECEIPT_BYTES:
            return False
        _assert_no_residual_secrets(
            serialized,
            extra_secrets=extra_secrets,
            verdict_nonce=verdict_nonce,
        )
        expected_sha = _compute_receipt_sha256(mapping_data)
        if not hmac.compare_digest(raw_sha, expected_sha):
            return False
        if eff_require_hmac:
            assert master_kek is not None  # noqa: S101
            return _verify_receipt_hmac(mapping_data, raw_sha=raw_sha, master_kek=master_kek)
    except (TypeError, ValueError, ReceiptValidationError):
        return False
    return True


@lru_cache(maxsize=1)
def get_cached_catalog_digest_meta() -> tuple[str, str, dict[str, str]]:
    """Return cached (catalog_merkle_root, reflected_constants_sha256, spec_hashes)."""
    from kanban.security.lemmas.catalog import build_canonical_lemma_dag  # noqa: PLC0415

    dag = build_canonical_lemma_dag()
    spec_hashes = {spec.lemma_id: spec.spec_sha256 for spec in dag.topological_specs()}
    return (dag.catalog_merkle_root, dag.reflected_constants_sha256, spec_hashes)
