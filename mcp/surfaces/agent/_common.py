# Copyright 2026 Kanban Platform Contributors
# Apache-2.0 License. See LICENSE for details.
"""Shared validation, alias-forwarding, and batch helpers for /mcp/agent tools."""

from __future__ import annotations

from typing import Any, Final

from kanban.security.push_protection import scan_text_for_secrets
from mcp.errors import KbMcpError, McpErrorCode

__all__ = [
    "ForwardedArgsDict",
    "apply_alias",
    "assert_no_surrogates",
    "merge_forwarded_args",
    "parse_batch_identifiers",
    "validate_text_field",
]

_SURROGATE_MIN: Final[int] = 0xD800
_SURROGATE_MAX: Final[int] = 0xDFFF


class ForwardedArgsDict(dict[str, Any]):
    """Dictionary carrying pruned legacy arguments through schema validation."""

    def __init__(self, canonical: dict[str, Any], forwarded: dict[str, Any]) -> None:
        """Initialize canonical dictionary alongside hidden forwarded legacy args."""
        super().__init__(canonical)
        self.forwarded_legacy: dict[str, Any] = forwarded


def merge_forwarded_args(arguments: dict[str, Any]) -> dict[str, Any]:
    """Merge any pre_validate-forwarded legacy keys back into a working dict."""
    if isinstance(arguments, ForwardedArgsDict) and arguments.forwarded_legacy:
        return {**arguments.forwarded_legacy, **arguments}
    return dict(arguments)


def assert_no_surrogates(text: str, *, field: str = "input") -> None:
    """Reject UTF-16 lone surrogates fail-closed before UTF-8 encoding."""
    for ch in text:
        cp = ord(ch)
        if _SURROGATE_MIN <= cp <= _SURROGATE_MAX:
            raise KbMcpError(
                McpErrorCode.VALIDATION_FAILED,
                "INVALID_UTF8_SURROGATE",
                field=field,
            )


def validate_text_field(
    value: object,
    *,
    field_name: str,
    max_bytes: int,
    allow_empty: bool = True,
    check_secrets: bool = True,
) -> str:
    """Validate string type, UTF-16 surrogates, byte bounds, and secrets."""
    if not isinstance(value, str):
        msg = f"{field_name} must be a string"
        raise KbMcpError(McpErrorCode.VALIDATION_FAILED, msg, field=field_name)
    assert_no_surrogates(value, field=field_name)
    if not allow_empty and not value.strip():
        msg = f"{field_name} must be a non-empty string"
        raise KbMcpError(McpErrorCode.VALIDATION_FAILED, msg, field=field_name)
    encoded_len = len(value.encode("utf-8"))
    if encoded_len > max_bytes:
        msg = f"{field_name} length ({encoded_len} bytes) exceeds maximum of {max_bytes} bytes"
        raise KbMcpError(McpErrorCode.VALIDATION_FAILED, msg, field=field_name)
    if check_secrets and value:
        findings = scan_text_for_secrets(value)
        if findings:
            f = findings[0]
            raise KbMcpError(
                McpErrorCode.SECRET_DETECTED_IN_PAYLOAD,
                f"Secret material detected in field '{field_name}' at line {f.line}",
                hint="Remove sensitive credentials, tokens, or private keys before submission.",
                field=field_name,
                extra={
                    "rule_id": f.rule_id,
                    "secret_kind": f.kind.value,
                    "line": f.line,
                    "fingerprint": f.fingerprint,
                },
            )
    return value


def apply_alias(
    data: dict[str, Any],
    alias_key: str,
    canonical_key: str,
    *,
    strip_compare: bool = False,
) -> None:
    """Normalize alias_key -> canonical_key, failing closed on conflicting existing keys."""
    if alias_key not in data:
        return
    alias_val = data.pop(alias_key)
    if canonical_key in data:
        canon_val = data[canonical_key]
        left = canon_val.strip() if strip_compare and isinstance(canon_val, str) else canon_val
        right = alias_val.strip() if strip_compare and isinstance(alias_val, str) else alias_val
        if canon_val is None or alias_val is None or left != right:
            msg = f"Conflicting values provided for '{canonical_key}' and '{alias_key}'"
            raise KbMcpError(McpErrorCode.VALIDATION_FAILED, msg, field=alias_key)
    else:
        data[canonical_key] = alias_val


def _validate_single_identifier(item: object, *, max_len: int, message: str) -> str:
    """Validate and trim a single non-empty identifier string within max_len."""
    if not isinstance(item, str) or not item.strip():
        raise KbMcpError(McpErrorCode.VALIDATION_FAILED, message, field="identifier")
    cleaned = item.strip()
    if len(cleaned) > max_len:
        msg = f"Argument 'identifier' exceeds maximum length of {max_len}"
        raise KbMcpError(McpErrorCode.VALIDATION_FAILED, msg, field="identifier")
    return cleaned


def parse_batch_identifiers(
    raw_identifier: object,
    *,
    max_batch: int = 25,
    max_len: int = 200,
) -> str | list[str]:
    """Validate identifier (single string or non-empty list of <= max_batch unique strings)."""
    if isinstance(raw_identifier, str):
        return _validate_single_identifier(
            raw_identifier,
            max_len=max_len,
            message="Argument 'identifier' must be a non-empty string",
        )

    if isinstance(raw_identifier, list):
        if not raw_identifier:
            raise KbMcpError(
                McpErrorCode.VALIDATION_FAILED,
                "Argument 'identifier' list must be non-empty",
                field="identifier",
                fix_hint="Pass 'identifier': 'KEY-1' or 'identifier': ['KEY-1', 'KEY-2'].",
            )
        out: list[str] = []
        for item in raw_identifier:
            cleaned_item = _validate_single_identifier(
                item,
                max_len=max_len,
                message="Each entry of 'identifier' list must be a non-empty string",
            )
            if cleaned_item not in out:
                out.append(cleaned_item)
        if len(out) > max_batch:
            msg = f"Batch 'identifier' accepts at most {max_batch} entries"
            raise KbMcpError(McpErrorCode.VALIDATION_FAILED, msg, field="identifier")
        return out

    raise KbMcpError(
        McpErrorCode.VALIDATION_FAILED,
        "Argument 'identifier' must be a non-empty string or list of strings",
        field="identifier",
    )
