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
  2. Sensitive mapping-key pre-redaction (closing dict key/value Cookie/Auth split bypasses)
     plus scrub_transcript_payload() with extra_secrets/verdict_nonce.
  3. Post-scrub residual secret detector forbidding kb_*, shr_*, JWT, PEM, Cookie, __Host-*,
     and caller-supplied secrets (including short <6-char tokens).
  4. Canonical deterministic receipt_sha256 with domain prefix b"kanban/lemma-receipt/v1\\x00"
     and optional CRYP-01 keyed HMAC binding workspace_id.
  5. Strict <= 4096 UTF-8 byte cap enforced after scrubbing (never truncates JSON).
"""

from __future__ import annotations

import hashlib
import hmac
import json
import re
import time
import uuid
from collections.abc import Mapping, Sequence
from dataclasses import dataclass
from functools import lru_cache
from typing import Any, Final, Literal

from pydantic import BaseModel, ConfigDict, Field

from kanban.security.keys import derive_subkey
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
RECEIPT_HMAC_DOMAIN: Final[bytes] = b"kb-lemma-receipt-hmac/v1\x00"
_RECEIPT_HASH_PREFIX: Final[bytes] = LEMMA_RECEIPT_HKDF_INFO + b"\x00"
FINGERPRINT_12_RE: Final[re.Pattern[str]] = re.compile(r"^[0-9a-f]{12}$")

_SENSITIVE_KEY_NAMES: Final[frozenset[str]] = frozenset(
    {
        "cookie",
        "set-cookie",
        "authorization",
        "proxy-authorization",
        "__host-kb_session",
        "kb_session",
        "session_token",
        "access_token",
        "refresh_token",
        "client_secret",
        "api_key",
        "verdict_nonce",
        "ephemeral_token",
        "password",
        "secret",
        "private_key",
    }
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

    def to_dict(self) -> dict[str, Any]:
        """Serialize receipt to a deterministic JSON-compatible dictionary."""
        return {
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


def _pre_redact_sensitive_keys(value: Any) -> Any:  # noqa: ANN401
    """Pre-redact mapping values under sensitive key names before string scrubbing."""
    if isinstance(value, Mapping):
        out: dict[str, Any] = {}
        for k, v in value.items():
            key_str = str(k)
            if key_str.strip().lower() in _SENSITIVE_KEY_NAMES:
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
    for raw in (*extra_secrets, verdict_nonce or ""):
        if raw and raw in serialized_json:
            msg = "Receipt payload rejected due to residual caller secret substring"
            raise ReceiptValidationError(_CODE_SECRET, msg)


def redact_sensitive_payload(
    value: Any,  # noqa: ANN401
    *,
    verdict_nonce: str | None = None,
    extra_secrets: Sequence[str] = (),
) -> Any:  # noqa: ANN401
    """Reject lone surrogates, pre-redact sensitive dict keys, and scrub payload values."""
    if _has_lone_surrogates_deep(value):
        msg = "Receipt input contains forbidden UTF-16 lone surrogate code point"
        raise ReceiptValidationError(_CODE_SURROGATE, msg)
    pre_redacted = _pre_redact_sensitive_keys(value)
    return scrub_transcript_payload(
        pre_redacted,
        verdict_nonce=verdict_nonce,
        extra_secrets=extra_secrets,
    )


def _canonical_body_bytes(receipt_dict: Mapping[str, Any]) -> bytes:
    """Encode receipt payload deterministically excluding derived hash/MAC fields."""
    excluded = {"receipt_sha256", "receipt_hmac_sha256", "receipt_key_id"}
    body = {k: v for k, v in receipt_dict.items() if k not in excluded}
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
    """Compute CRYP-01 HKDF-derived HMAC-SHA256 binding workspace scope, key ID, and digest."""
    # CASCADING CONTRACT [CRYP-01]: Frozen MASTER_KEK HKDF purpose "lemma-receipt/v1"
    # (info = b"kanban/lemma-receipt/v1").
    subkey = derive_subkey(master_kek, LEMMA_RECEIPT_HKDF_PURPOSE)
    ws_bytes = (workspace_id or "").encode("utf-8", errors="strict")
    kid_bytes = (receipt_key_id or "").encode("utf-8", errors="strict")
    msg = (
        RECEIPT_HMAC_DOMAIN
        + ws_bytes
        + b"\x00"
        + kid_bytes
        + b"\x00"
        + bytes.fromhex(receipt_sha256)
    )
    return hmac.new(subkey, msg, hashlib.sha256).hexdigest()


def _normalize_optional_uuid_str(val: uuid.UUID | str | None) -> str | None:
    if val is None:
        return None
    return str(val)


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


def _validate_receipt_scalars(  # noqa: PLR0913
    *,
    verdict: object,
    capability_mask: object,
    delegation_depth: object,
    fencing_token: object,
    duration_us: object,
    credential_fingerprint_12: object,
) -> None:
    if not isinstance(verdict, str) or verdict not in _VALID_VERDICTS:
        msg = f"Unsupported receipt verdict: {verdict!r}"
        raise ReceiptValidationError(_CODE_INVALID_FIELD, msg)
    if (
        not isinstance(capability_mask, int)
        or isinstance(capability_mask, bool)
        or capability_mask < 0
    ):
        msg = "capability_mask must be a non-negative integer"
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
    verdict_nonce: str | None = None,
    extra_secrets: Sequence[str] = (),
) -> LemmaProofReceipt:
    """Build a scrubbed, bounded (<= 4096B), hash-verified LemmaProofReceipt."""
    t0 = time.perf_counter_ns()
    if _HEX64_RE.fullmatch(spec_tree_sha256) is None:
        msg = "spec_tree_sha256 must be a 64-character lowercase hex digest"
        raise ReceiptValidationError(_CODE_INVALID_FIELD, msg)
    _validate_receipt_scalars(
        verdict=verdict,
        capability_mask=capability_mask,
        delegation_depth=delegation_depth,
        fencing_token=fencing_token,
        duration_us=0 if duration_us is None else duration_us,
        credential_fingerprint_12=credential_fingerprint_12,
    )

    raw_fields: dict[str, Any] = {
        "schema_version": RECEIPT_SCHEMA_VERSION,
        "receipt_id": str(receipt_id) if receipt_id is not None else str(uuid.uuid4()),
        "request_id": request_id,
        "theorem_id": theorem_id,
        "discharged_lemmas": [str(item) for item in discharged_lemmas],
        "failed_lemma": failed_lemma,
        "spec_tree_sha256": spec_tree_sha256,
        "principal_id": _normalize_optional_uuid_str(principal_id),
        "agent_principal_id": _normalize_optional_uuid_str(agent_principal_id),
        "workspace_id": _normalize_optional_uuid_str(workspace_id),
        "object_id": _normalize_optional_uuid_str(object_id),
        "capability_mask": capability_mask,
        "capabilities": [str(cap) for cap in capabilities],
        "fencing_token": fencing_token,
        "delegation_depth": delegation_depth,
        "credential_fingerprint_12": credential_fingerprint_12,
        "verdict": verdict,
        "complete_sharing_verified": complete_sharing_verified,
        "public_share_active": public_share_active,
    }
    if _has_lone_surrogates_deep((verdict_nonce, extra_secrets)):
        msg = "Receipt input contains forbidden UTF-16 lone surrogate code point"
        raise ReceiptValidationError(_CODE_SURROGATE, msg)

    scrubbed = redact_sensitive_payload(
        raw_fields,
        verdict_nonce=verdict_nonce,
        extra_secrets=extra_secrets,
    )
    if not isinstance(scrubbed, dict):
        msg = "Scrubbed receipt payload must be a JSON object"
        raise ReceiptValidationError(_CODE_INVALID_FIELD, msg)

    elapsed_us = (
        duration_us if duration_us is not None else max(0, (time.perf_counter_ns() - t0) // 1000)
    )
    scrubbed["duration_us"] = elapsed_us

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
    if ws_val is not None and not isinstance(ws_val, str):
        return False
    if kid_val is not None and not isinstance(kid_val, str):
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
        *_REQUIRED_RECEIPT_KEYS,
        *_OPTIONAL_STR_KEYS,
        *_OPTIONAL_BOOL_KEYS,
    }
)


def _has_valid_receipt_envelope(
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
    receipt_id = receipt_data.get("receipt_id")
    theorem_id = receipt_data.get("theorem_id")
    discharged = receipt_data.get("discharged_lemmas")
    caps = receipt_data.get("capabilities")
    fp12 = receipt_data.get("credential_fingerprint_12")
    fp_ok = fp12 is None or (
        isinstance(fp12, str) and FINGERPRINT_12_RE.fullmatch(fp12) is not None
    )
    ws_ok = expected_workspace_id is None or receipt_data.get("workspace_id") == str(
        expected_workspace_id
    )
    opt_types_ok = all(
        receipt_data.get(k) is None or isinstance(receipt_data.get(k), str)
        for k in _OPTIONAL_STR_KEYS
    ) and all(
        receipt_data.get(k) is None or isinstance(receipt_data.get(k), bool)
        for k in _OPTIONAL_BOOL_KEYS
    )
    strings_ok = (
        isinstance(receipt_id, str)
        and bool(receipt_id)
        and isinstance(theorem_id, str)
        and bool(theorem_id)
        and isinstance(discharged, (list, tuple))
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
        and strings_ok
    )
    if not valid_meta or not isinstance(raw_sha, str):
        return None
    try:
        _validate_receipt_scalars(
            verdict=receipt_data.get("verdict"),
            capability_mask=receipt_data.get("capability_mask"),
            delegation_depth=receipt_data.get("delegation_depth"),
            fencing_token=receipt_data.get("fencing_token"),
            duration_us=receipt_data.get("duration_us"),
            credential_fingerprint_12=fp12,
        )
    except ReceiptValidationError:
        return None
    return receipt_data, raw_sha


def verify_lemma_proof_receipt(
    receipt_data: object,
    *,
    master_kek: bytes | None = None,
    expected_workspace_id: uuid.UUID | str | None = None,
) -> bool:
    """Verify schema, size cap, secret hygiene, SHA-256 integrity, and optional CRYP-01 HMAC."""
    envelope = _has_valid_receipt_envelope(receipt_data, expected_workspace_id)
    if envelope is None:
        return False
    mapping_data, raw_sha = envelope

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
        _assert_no_residual_secrets(serialized)
        expected_sha = _compute_receipt_sha256(mapping_data)
        if not hmac.compare_digest(raw_sha, expected_sha):
            return False
        if master_kek is not None:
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
