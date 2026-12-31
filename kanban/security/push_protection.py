# Copyright 2026 Kanban Platform Contributors
# Apache-2.0 License. See LICENSE for details.
"""Synchronous pre-persistence secret push-protection and Shannon entropy scanner (KB-SEC-SCRUB-01).

Scans untrusted prose and entity write payloads synchronously before PostgreSQL persistence,
search_tsv indexing, vector embedding, or activity ledger commits. Detects deterministic
cloud credentials, private keys, PATs, DSN passwords, and high-entropy secret assignments
while strictly exempting UUIDs, Git commit SHAs, SHA digests, base-62 ranks, and code identifiers.
"""

from __future__ import annotations

import logging
import math
import re
from dataclasses import dataclass
from enum import StrEnum
from functools import lru_cache
from typing import TYPE_CHECKING, Final

from kanban.api.problems import ProblemException
from kanban.security.scrubber import (
    _RE_API_KEY,
    _RE_AQ_KEY,
    _RE_AWS_ACCESS_KEY,
    _RE_BASIC_AUTH,
    _RE_BEARER_TOKEN,
    _RE_COOKIE_HEADER,
    _RE_COOKIE_KV,
    _RE_GITHUB_TOKEN,
    _RE_GITLAB_TOKEN,
    _RE_GOOGLE_KEY,
    _RE_JWT,
    _RE_KANBAN_KEY,
    _RE_PUBLIC_SHARE_TOKEN,
    _RE_REDACTED_PLACEHOLDER,
    _RE_SIGNED_URL_SECRET,
    _RE_SLACK_TOKEN,
    _RE_STRIPE_KEY,
    SecretKind,
    _is_exempt_signed_url_param,
    _is_likely_basic_auth_credential,
    _is_likely_standalone_cookie_value,
    _is_redacted_placeholder,
    _scan_connection_uris,
    _scan_pem_private_keys,
    _split_signed_url_trailing,
    _strip_evasion_chars_and_osc_bodies,
)

if TYPE_CHECKING:
    import uuid
    from collections.abc import Sequence

logger = logging.getLogger(__name__)

__all__ = [
    "DEFAULT_PUSH_PROTECTION_CODE",
    "PushProtectionMode",
    "SecretFinding",
    "calculate_shannon_entropy",
    "enforce_secret_push_protection",
    "is_exempt_token",
    "mask_fingerprint",
    "redact_text_findings",
    "scan_text_for_secrets",
]

DEFAULT_PUSH_PROTECTION_CODE: Final[str] = "SECRET_DETECTED_IN_PAYLOAD"
PUSH_PROTECTION_CODE_ALIAS: Final[str] = "SECRET_DETECTED_PUSH_PROTECTION"

# Linear-time possessive regex for structured key-value assignment scanning.
# Keyword filtering runs in Python so prefixed *_PASSWORD/*_SECRET/*_TOKEN keys
# are caught without quadratic backtracking.
_RE_KEY_VALUE_ASSIGNMENT: Final[re.Pattern[str]] = re.compile(
    r"(?i)(?<![A-Za-z0-9_])(?P<key>[A-Za-z0-9_]++)[\"']?[ \t]*+[:=][ \t]*+"
    r"[\"']?(?P<val>[^\s\"';,}\]]{8,256})[\"']?"
)

_SENSITIVE_EXACT_KEYS: Final[frozenset[str]] = frozenset(
    {
        "PASSWORD",
        "PASSWD",
        "PASS",
        "SECRET",
        "SECRET_KEY",
        "TOKEN",
        "API_KEY",
        "APIKEY",
        "API_SECRET",
        "AUTH_TOKEN",
        "PRIVATE_KEY",
        "ACCESS_TOKEN",
        "REFRESH_TOKEN",
        "ACCESS_KEY",
        "AUTH_KEY",
        "CLIENT_SECRET",
        "STRIPE_SECRET_KEY",
        "WEBHOOK_SECRET",
        "OAUTH_SECRET",
        "JWT_SECRET",
        "SIGNING_KEY",
        "ENCRYPTION_KEY",
        "DATABASE_URL",
        "DB_URL",
        "REDIS_URL",
        "VALKEY_URL",
    }
)
_SENSITIVE_KEY_SUFFIXES: Final[tuple[str, ...]] = (
    "_PASSWORD",
    "_PASSWD",
    "_PASS",
    "_SECRET",
    "_SECRET_KEY",
    "_TOKEN",
    "_API_KEY",
    "_APIKEY",
    "_API_SECRET",
    "_PRIVATE_KEY",
    "_ACCESS_KEY",
    "_AUTH_KEY",
    "_SIGNING_KEY",
    "_ENCRYPTION_KEY",
    "_DATABASE_URL",
    "_DB_URL",
    "_REDIS_URL",
    "_VALKEY_URL",
)

_RULE14_PREFILTER_KEYWORDS: Final[tuple[str, ...]] = (
    "PASSWORD",
    "PASSWD",
    "PASS",
    "SECRET",
    "TOKEN",
    "API_KEY",
    "APIKEY",
    "API_SECRET",
    "PRIVATE_KEY",
    "ACCESS_KEY",
    "AUTH_KEY",
    "SIGNING_KEY",
    "ENCRYPTION_KEY",
    "DATABASE_URL",
    "DB_URL",
    "REDIS_URL",
    "VALKEY_URL",
)


def _is_sensitive_kv_key(key: str) -> bool:
    """Return True if a key-value assignment key denotes secret material."""
    upper_key = key.upper()
    return upper_key in _SENSITIVE_EXACT_KEYS or upper_key.endswith(_SENSITIVE_KEY_SUFFIXES)


# Exemption matchers
_RE_UUID: Final[re.Pattern[str]] = re.compile(
    r"^[0-9a-fA-F]{8}-[0-9a-fA-F]{4}-[0-9a-fA-F]{4}-[0-9a-fA-F]{4}-[0-9a-fA-F]{12}$"
)
_RE_PREFIXED_UUID: Final[re.Pattern[str]] = re.compile(
    r"^[a-zA-Z]{2,12}[-_][0-9a-fA-F]{8}-[0-9a-fA-F]{4}-[0-9a-fA-F]{4}-[0-9a-fA-F]{4}-[0-9a-fA-F]{12}$"
)
_RE_HEX_DIGEST: Final[re.Pattern[str]] = re.compile(r"^[0-9a-fA-F]{32,128}$")
_RE_BASE62_RANK: Final[re.Pattern[str]] = re.compile(r"^0\|[0-9a-zA-Z:]+$")
_RE_CANDIDATE_TOKEN: Final[re.Pattern[str]] = re.compile(r"\b[A-Za-z0-9+/=_-]{16,256}\b")

_MIN_SECRET_LENGTH: Final[int] = 8
_MIN_ENTROPY_ASSIGNMENT: Final[float] = 3.2
_MIN_CANDIDATE_TOKEN_LENGTH: Final[int] = 20
_MIN_SHANNON_ENTROPY: Final[float] = 4.5

_EXEMPT_WORDS: Final[frozenset[str]] = frozenset(
    {
        "placeholder",
        "changeme",
        "change_me",
        "example",
        "none",
        "null",
        "true",
        "false",
        "undefined",
        "dummy",
        "test",
        "todo",
        "password",
        "secret",
        "token",
        "value",
        "string",
    }
)


class PushProtectionMode(StrEnum):
    """Enforcement policy mode for secret push protection."""

    BLOCK = "block"
    REDACT_ON_WRITE = "redact_on_write"


@dataclass(frozen=True, slots=True)
class SecretFinding:
    """Diagnostic location and fingerprint of detected secret material."""

    rule_id: str
    kind: SecretKind
    start: int
    end: int
    line: int
    fingerprint: str
    secret_value: str = ""  # Retained ephemerally for redaction; never echoed


def calculate_shannon_entropy(s: str) -> float:
    """Calculate Shannon entropy of a string in bits per character."""
    if not s:
        return 0.0
    counts: dict[str, int] = {}
    for c in s:
        counts[c] = counts.get(c, 0) + 1
    length = len(s)
    entropy = 0.0
    for count in counts.values():
        p = count / length
        entropy -= p * math.log2(p)
    return entropy


def mask_fingerprint(secret: str) -> str:
    """Mask secret value retaining short prefix and suffix without revealing plaintext."""
    if not secret:
        return ""
    if len(secret) <= _MIN_SECRET_LENGTH:
        return "*" * len(secret)

    known_prefixes = (
        "ghp_",
        "gho_",
        "ghu_",
        "ghs_",
        "ghr_",
        "github_pat_",
        "glpat-",
        "xoxb-",
        "xoxp-",
        "xoxa-",
        "xoxr-",
        "xoxs-",
        "AIza",
        "sk-proj-",
        "sk-ant-api",
        "sk-live-",
        "sk-test-",
        "sk-",
        "rk_live_",
        "rk_test_",
        "kb_pat_",
        "kb_eat_",
        "kb_agt_eph_",
        "kb_agt_val_",
        "kb_agt_",
        "kb_adm_",
        "kb_doc_",
        "kb_setup_",
        "kb_rnr_enroll_",
        "kb_runner_",
        "kb_",
        "shr_",
        "AKIA",
        "ASIA",
    )
    prefix_len = 4
    for p in known_prefixes:
        if secret.startswith(p):
            prefix_len = len(p)
            break

    suffix_len = 4
    if len(secret) <= prefix_len + suffix_len:
        safe_p = min(prefix_len, 4)
        return f"{secret[:safe_p]}...{secret[-2:]}"
    return f"{secret[:prefix_len]}...{secret[-suffix_len:]}"


_SAFE_EXTENSIONS: Final[tuple[str, ...]] = (
    ".png", ".jpg", ".svg", ".md", ".txt", ".py", ".ts", ".tsx", ".css", ".json",
    ".yaml", ".yml", ".sql", ".sh", ".patch", ".log", ".html",
)  # fmt: skip
_RE_ISSUE_KEY: Final[re.Pattern[str]] = re.compile(r"^[A-Z]{2,10}-\d{1,6}$")
_RE_VIEWPORT: Final[re.Pattern[str]] = re.compile(r"^(?:[a-z]+-)?\d{2,5}x\d{2,5}$")
_MIN_CHUNK_LENGTH: Final[int] = 6
_MIN_CHUNK_TOTAL: Final[int] = 24
_MIN_CHUNK_ENTROPY: Final[float] = 4.3
_MIN_SEGMENTS_CHUNKED: Final[int] = 2
_MAX_BENIGN_DIGITS: Final[int] = 1
_MIN_SLASH_SEGMENT_SECRET: Final[int] = 16
_SLASH_SEGMENT_ENTROPY: Final[float] = 3.5


_MIN_SINGLE_CLASS_SEGMENT_ENTROPY: Final[float] = 3.8
# Path segments and slash tokens recur heavily across writes (repo paths, URLs, file names).
# Both classifiers are pure functions of a <=256-char string, so a bounded LRU keeps repeat
# scans of the same technical vocabulary off the hot path (cache misses only recompute).
_SEGMENT_CACHE_SIZE: Final[int] = 4096
_RE_TRAILING_VIEWPORT: Final[re.Pattern[str]] = re.compile(r"-\d{2,5}x\d{2,5}$")
_RE_SHORT_HEX_SUFFIX: Final[re.Pattern[str]] = re.compile(r"^[0-9a-f]{6,12}$")


_RE_WORD_SPLIT: Final[re.Pattern[str]] = re.compile(r"[-_]")
_RE_SHORT_NUM_TAG: Final[re.Pattern[str]] = re.compile(r"(?i)^(?:[a-z]+\d{1,4}[a-z]?|\d{1,4})$")
_RE_DIGIT_RUN: Final[re.Pattern[str]] = re.compile(r"\d+")


def _is_benign_kebab_segment(seg: str) -> bool:
    """Return True for kebab/snake-case filename segments like 'p2_03_auth_provider_cards'."""
    if "-" not in seg and "_" not in seg:
        return False
    stripped = _RE_TRAILING_VIEWPORT.sub("", seg)
    parts = [p for p in _RE_WORD_SPLIT.split(stripped) if p]
    if len(parts) < 2:  # noqa: PLR2004
        return False
    alpha_parts = sum(1 for p in parts if p.isalpha())
    if alpha_parts == 0:
        return False
    for p in parts:
        if p.isalpha() or _RE_VIEWPORT.match(p) or _RE_SHORT_NUM_TAG.match(p):
            continue
        if p.isalnum() and (
            sum(c.isdigit() for c in p) <= _MAX_BENIGN_DIGITS
            or (_RE_SHORT_HEX_SUFFIX.match(p) and len(p) <= 12)  # noqa: PLR2004
            or (p.islower() and len(p) <= 8)  # noqa: PLR2004
        ):
            continue
        return False
    return True


@lru_cache(maxsize=_SEGMENT_CACHE_SIZE)
def _is_benign_segment(seg: str) -> bool:
    """Return True when a path segment is individually exempt or looks like a normal name."""
    if (
        not seg
        or _RE_UUID.match(seg)
        or _RE_HEX_DIGEST.match(seg)
        or seg.lower() in _EXEMPT_WORDS
        or _RE_ISSUE_KEY.match(seg)
        or _RE_VIEWPORT.match(seg)
        or seg.lower().endswith(_SAFE_EXTENSIONS)
    ):
        return True
    if seg.isalpha() or seg.replace("-", "").replace("_", "").isalpha():
        return True
    if _is_benign_kebab_segment(seg):
        return True
    return sum(c.isdigit() for c in seg) <= _MAX_BENIGN_DIGITS and seg.isalnum()


def _is_mixed_class(seg: str) -> bool:
    return (
        any(c.isupper() for c in seg)
        and any(c.islower() for c in seg)
        and any(c.isdigit() for c in seg)
    )


def _is_alpha_digit_secret_segment(seg: str) -> bool:
    """Detect mixed-class or high-entropy lower/upper+digit segments."""
    if (
        len(_RE_DIGIT_RUN.findall(seg)) < _MIN_SEGMENTS_CHUNKED
        and len(seg) < _MIN_CANDIDATE_TOKEN_LENGTH
    ):
        return False
    if _is_mixed_class(seg) and calculate_shannon_entropy(seg) >= _SLASH_SEGMENT_ENTROPY:
        return True
    has_alpha = any(c.isalpha() for c in seg)
    digit_count = sum(c.isdigit() for c in seg)
    return (
        has_alpha
        and digit_count >= _MIN_SEGMENTS_CHUNKED
        and calculate_shannon_entropy(seg) >= _MIN_SINGLE_CLASS_SEGMENT_ENTROPY
    )


def _is_chunked_slash_secret(parts: list[str], full_token: str) -> bool:
    """Detect a secret split by slashes into several mixed-class chunks."""
    del full_token
    sus = [p for p in parts if not _is_benign_segment(p) and len(p) >= _MIN_CHUNK_LENGTH]
    sus = [
        p
        for p in sus
        if _is_mixed_class(p)
        or (any(c.isalpha() for c in p) and sum(c.isdigit() for c in p) >= _MIN_SEGMENTS_CHUNKED)
    ]
    if len(sus) < _MIN_SEGMENTS_CHUNKED:
        return False
    joined = "".join(sus)
    return len(joined) >= _MIN_CHUNK_TOTAL and (
        calculate_shannon_entropy(joined) >= _MIN_CHUNK_ENTROPY
    )


@lru_cache(maxsize=_SEGMENT_CACHE_SIZE)
def _slash_token_has_secret(token: str) -> bool:
    """Return True when any slash segment is secret-like or segments form a chunked secret."""
    parts = [p for p in token.split("/") if p]
    for seg in parts:
        if _is_benign_segment(seg) or len(seg) < _MIN_SLASH_SEGMENT_SECRET:
            continue
        if _is_alpha_digit_secret_segment(seg):
            return True
    return _is_chunked_slash_secret(parts, token)


def _is_exempt_assigned_value(val: str) -> bool:
    """Exempt technical values in Rule 13/14 WITHOUT ever exempting '/' path characters."""
    if not val or len(val) < _MIN_SECRET_LENGTH:
        return True
    if _is_redacted_placeholder(val):
        return True
    if (
        _RE_UUID.match(val)
        or _RE_PREFIXED_UUID.match(val)
        or _RE_HEX_DIGEST.match(val)
        or _RE_BASE62_RANK.match(val)
    ):
        return True
    if val.startswith(("http://", "https://")) and "@" not in val:
        return True
    return val.lower() in _EXEMPT_WORDS


def is_exempt_token(token: str) -> bool:
    """Determine whether a candidate string is an exempt technical value."""
    if not token or len(token) < _MIN_SECRET_LENGTH:
        return True
    if (
        _RE_UUID.match(token)
        or _RE_PREFIXED_UUID.match(token)
        or _RE_HEX_DIGEST.match(token)
        or _RE_BASE62_RANK.match(token)
    ):
        return True
    if token.startswith(("http://", "https://")) and "@" not in token:
        return True
    if "/" in token and "@" not in token:
        return not _slash_token_has_secret(token)
    return token.lower() in _EXEMPT_WORDS


_RE_PATH_SEGMENT: Final[re.Pattern[str]] = re.compile(r"[A-Za-z0-9._-]+")


_RE_RELATIVE_PATH_TOKEN: Final[re.Pattern[str]] = re.compile(
    r"[A-Za-z0-9._-]++(?:/[A-Za-z0-9._-]++)++"
)


def _is_relative_path_token(token: str) -> bool:
    """Return True for normalized relative path tokens (no traversal or secret punctuation)."""
    return ".." not in token and _RE_RELATIVE_PATH_TOKEN.fullmatch(token) is not None


@lru_cache(maxsize=_SEGMENT_CACHE_SIZE)
def _is_secret_candidate_token(token: str) -> bool:
    """Classify a standalone candidate token (relative path -> slash rule, else entropy rule)."""
    if _is_relative_path_token(token):
        return _slash_token_has_secret(token)
    return _is_high_entropy_secret(token)


def _is_high_entropy_secret(token: str) -> bool:
    """Shannon entropy rule on a single token: long, high entropy, letters and digits."""
    if len(token) < _MIN_CANDIDATE_TOKEN_LENGTH or is_exempt_token(token):
        return False
    if calculate_shannon_entropy(token) < _MIN_SHANNON_ENTROPY:
        return False
    return any(c.isdigit() for c in token) and any(c.isalpha() for c in token)


def _get_line_number(text: str, index: int) -> int:
    """Compute 1-based line number for a character offset."""
    return text.count("\n", 0, index) + 1


def _is_line_allowlisted(text: str, start: int, end: int) -> bool:
    """Check if a single-line finding carries an explicit test allowlist marker."""
    span = text[start:end]
    if "\n" in span or "\r" in span:
        return False
    line_start = text.rfind("\n", 0, start)
    line_start = 0 if line_start == -1 else line_start + 1
    line_end = text.find("\n", end)
    line_end = len(text) if line_end == -1 else line_end
    line_text = text[line_start:line_end]
    return "kb-allow-secret" in line_text


def _map_finding_to_original(
    original_text: str,
    finding: SecretFinding,
    orig_indices: list[int] | None,
    *,
    base_offset: int = 0,
) -> SecretFinding:
    """Map finding offsets from evasion-stripped scan text back onto original_text."""
    if finding.end <= finding.start:
        return finding
    if orig_indices is not None:
        orig_start = base_offset + orig_indices[finding.start]
        orig_end = base_offset + orig_indices[finding.end - 1] + 1
    else:
        orig_start = base_offset + finding.start
        orig_end = base_offset + finding.end
    return SecretFinding(
        rule_id=finding.rule_id,
        kind=finding.kind,
        start=orig_start,
        end=orig_end,
        line=_get_line_number(original_text, orig_start),
        fingerprint=finding.fingerprint,
        secret_value=finding.secret_value,
    )


def _collect_push_protection_candidates(  # noqa: C901, PLR0912, PLR0915
    scan_text: str,
) -> list[SecretFinding]:
    """Collect candidate secret findings on a single evasion-stripped text segment."""
    candidates: list[SecretFinding] = []

    # 1. PEM Private Key Blocks
    if "-----BEGIN " in scan_text:
        for p_start, p_end, p_kind, _, _ in _scan_pem_private_keys(scan_text):
            val = scan_text[p_start:p_end]
            candidates.append(
                SecretFinding(
                    rule_id="PEM_PRIVATE_KEY",
                    kind=p_kind,
                    start=p_start,
                    end=p_end,
                    line=_get_line_number(scan_text, p_start),
                    fingerprint=mask_fingerprint(val),
                    secret_value=val,
                )
            )

    # 2. Kanban Platform Tokens & Public Share Tokens
    if "kb_" in scan_text:
        for match in _RE_KANBAN_KEY.finditer(scan_text):
            val = match.group(0)
            candidates.append(
                SecretFinding(
                    rule_id="KANBAN_TOKEN",
                    kind=SecretKind.KANBAN_KEY,
                    start=match.start(),
                    end=match.end(),
                    line=_get_line_number(scan_text, match.start()),
                    fingerprint=mask_fingerprint(val),
                    secret_value=val,
                )
            )
    if "shr_" in scan_text:
        for match in _RE_PUBLIC_SHARE_TOKEN.finditer(scan_text):
            val = match.group(0)
            candidates.append(
                SecretFinding(
                    rule_id="PUBLIC_SHARE_TOKEN",
                    kind=SecretKind.PUBLIC_SHARE_TOKEN,
                    start=match.start(),
                    end=match.end(),
                    line=_get_line_number(scan_text, match.start()),
                    fingerprint=mask_fingerprint(val),
                    secret_value=val,
                )
            )

    # 3. GitHub Tokens
    if "gh" in scan_text or "git" in scan_text:
        for match in _RE_GITHUB_TOKEN.finditer(scan_text):
            val = match.group(0)
            candidates.append(
                SecretFinding(
                    rule_id="GITHUB_TOKEN",
                    kind=SecretKind.GITHUB_TOKEN,
                    start=match.start(),
                    end=match.end(),
                    line=_get_line_number(scan_text, match.start()),
                    fingerprint=mask_fingerprint(val),
                    secret_value=val,
                )
            )

    # 4. GitLab Personal Access Tokens
    if "glpat-" in scan_text:
        for match in _RE_GITLAB_TOKEN.finditer(scan_text):
            val = match.group(0)
            candidates.append(
                SecretFinding(
                    rule_id="GITLAB_TOKEN",
                    kind=SecretKind.GITLAB_TOKEN,
                    start=match.start(),
                    end=match.end(),
                    line=_get_line_number(scan_text, match.start()),
                    fingerprint=mask_fingerprint(val),
                    secret_value=val,
                )
            )

    # 5. AWS Access Keys
    if "AKIA" in scan_text or "ASIA" in scan_text:
        for match in _RE_AWS_ACCESS_KEY.finditer(scan_text):
            val = match.group(0)
            candidates.append(
                SecretFinding(
                    rule_id="AWS_ACCESS_KEY",
                    kind=SecretKind.AWS_ACCESS_KEY,
                    start=match.start(),
                    end=match.end(),
                    line=_get_line_number(scan_text, match.start()),
                    fingerprint=mask_fingerprint(val),
                    secret_value=val,
                )
            )

    # 6. Slack Tokens
    if "xox" in scan_text:
        for match in _RE_SLACK_TOKEN.finditer(scan_text):
            val = match.group(0)
            candidates.append(
                SecretFinding(
                    rule_id="SLACK_TOKEN",
                    kind=SecretKind.SLACK_TOKEN,
                    start=match.start(),
                    end=match.end(),
                    line=_get_line_number(scan_text, match.start()),
                    fingerprint=mask_fingerprint(val),
                    secret_value=val,
                )
            )

    # 7. Google API Keys
    if "AIza" in scan_text:
        for match in _RE_GOOGLE_KEY.finditer(scan_text):
            val = match.group(0)
            candidates.append(
                SecretFinding(
                    rule_id="GOOGLE_API_KEY",
                    kind=SecretKind.GOOGLE_KEY,
                    start=match.start(),
                    end=match.end(),
                    line=_get_line_number(scan_text, match.start()),
                    fingerprint=mask_fingerprint(val),
                    secret_value=val,
                )
            )

    # 8. Stripe Secret & Restricted Keys
    if "sk_" in scan_text or "rk_" in scan_text:
        for match in _RE_STRIPE_KEY.finditer(scan_text):
            val = match.group(0)
            candidates.append(
                SecretFinding(
                    rule_id="STRIPE_KEY",
                    kind=SecretKind.STRIPE_KEY,
                    start=match.start(),
                    end=match.end(),
                    line=_get_line_number(scan_text, match.start()),
                    fingerprint=mask_fingerprint(val),
                    secret_value=val,
                )
            )

    # 9. OpenAI / Anthropic Provider sk-* Keys
    if "sk-" in scan_text:
        for match in _RE_API_KEY.finditer(scan_text):
            token_body = match.group(1)
            has_digit = any(c.isdigit() for c in token_body)
            mixed_case = any(c.isupper() for c in token_body) and any(
                c.islower() for c in token_body
            )
            if has_digit or mixed_case:
                val = match.group(0)
                candidates.append(
                    SecretFinding(
                        rule_id="OPENAI_ANTHROPIC_KEY",
                        kind=SecretKind.API_KEY,
                        start=match.start(),
                        end=match.end(),
                        line=_get_line_number(scan_text, match.start()),
                        fingerprint=mask_fingerprint(val),
                        secret_value=val,
                    )
                )

    # 10. Google Gemini / Vertex AQ.* Keys
    if "AQ." in scan_text:
        for match in _RE_AQ_KEY.finditer(scan_text):
            val = match.group(0)
            candidates.append(
                SecretFinding(
                    rule_id="GEMINI_VERTEX_KEY",
                    kind=SecretKind.API_KEY,
                    start=match.start(),
                    end=match.end(),
                    line=_get_line_number(scan_text, match.start()),
                    fingerprint=mask_fingerprint(val),
                    secret_value=val,
                )
            )

    lower_text = scan_text.lower()

    # 11. Bearer Authorization Tokens
    if "bearer" in lower_text:
        for match in _RE_BEARER_TOKEN.finditer(scan_text):
            val = match.group(0)
            candidates.append(
                SecretFinding(
                    rule_id="BEARER_TOKEN",
                    kind=SecretKind.BEARER_TOKEN,
                    start=match.start(),
                    end=match.end(),
                    line=_get_line_number(scan_text, match.start()),
                    fingerprint=mask_fingerprint(val),
                    secret_value=val,
                )
            )

    # 11b. HTTP Basic Authorization Credentials
    if "basic" in lower_text:
        for match in _RE_BASIC_AUTH.finditer(scan_text):
            if _is_likely_basic_auth_credential(scan_text, match):
                val_start = match.end(2)
                val_end = match.end()
                val = scan_text[val_start:val_end]
                candidates.append(
                    SecretFinding(
                        rule_id="BASIC_AUTH",
                        kind=SecretKind.BASIC_AUTH,
                        start=val_start,
                        end=val_end,
                        line=_get_line_number(scan_text, val_start),
                        fingerprint=mask_fingerprint(val),
                        secret_value=val,
                    )
                )

    # 11c. Cookie / Set-Cookie headers & session cookie KV pairs
    if "cookie" in lower_text:
        for match in _RE_COOKIE_HEADER.finditer(scan_text):
            val = match.group(2).strip()
            if val and not _is_redacted_placeholder(val) and val.lower() not in _EXEMPT_WORDS:
                candidates.append(
                    SecretFinding(
                        rule_id="COOKIE_HEADER",
                        kind=SecretKind.COOKIE,
                        start=match.start(2),
                        end=match.end(2),
                        line=_get_line_number(scan_text, match.start(2)),
                        fingerprint=mask_fingerprint(val),
                        secret_value=val,
                    )
                )
    if "=" in scan_text and (
        "__host-" in lower_text
        or "session" in lower_text
        or "csrftoken" in lower_text
        or "auth_token" in lower_text
    ):
        for match in _RE_COOKIE_KV.finditer(scan_text):
            val = match.group(2)
            if _is_likely_standalone_cookie_value(scan_text, match):
                cleaned_val = val.rstrip(",);]")
                candidates.append(
                    SecretFinding(
                        rule_id="COOKIE_VALUE",
                        kind=SecretKind.COOKIE,
                        start=match.start(2),
                        end=match.start(2) + len(cleaned_val),
                        line=_get_line_number(scan_text, match.start(2)),
                        fingerprint=mask_fingerprint(cleaned_val),
                        secret_value=cleaned_val,
                    )
                )

    # 11d. Signed URL query secrets (never exempt hex digests: AWS SigV4 is hex)
    if "=" in scan_text and ("?" in scan_text or "&" in scan_text):
        for match in _RE_SIGNED_URL_SECRET.finditer(scan_text):
            val, _trailing = _split_signed_url_trailing(match.group(2))
            if len(val) >= _MIN_SECRET_LENGTH and not _is_exempt_signed_url_param(
                match.group(1), val
            ):
                candidates.append(
                    SecretFinding(
                        rule_id="SIGNED_URL_SECRET",
                        kind=SecretKind.SIGNED_URL_SECRET,
                        start=match.start(2),
                        end=match.start(2) + len(val),
                        line=_get_line_number(scan_text, match.start(2)),
                        fingerprint=mask_fingerprint(val),
                        secret_value=val,
                    )
                )

    # 12. Standalone 3-Segment JWTs
    if "eyJ" in scan_text:
        for match in _RE_JWT.finditer(scan_text):
            val = match.group(0)
            candidates.append(
                SecretFinding(
                    rule_id="JWT_TOKEN",
                    kind=SecretKind.JWT,
                    start=match.start(),
                    end=match.end(),
                    line=_get_line_number(scan_text, match.start()),
                    fingerprint=mask_fingerprint(val),
                    secret_value=val,
                )
            )

    # 13. Connection URIs with Passwords (DSNs) - linear scanner, never '/' exempt
    if "://" in scan_text and "@" in scan_text:
        for pwd_start, pwd_end in _scan_connection_uris(scan_text):
            pwd = scan_text[pwd_start:pwd_end]
            if not _is_exempt_assigned_value(pwd):
                candidates.append(
                    SecretFinding(
                        rule_id="CONNECTION_URI_PASSWORD",
                        kind=SecretKind.CONNECTION_URI,
                        start=pwd_start,
                        end=pwd_end,
                        line=_get_line_number(scan_text, pwd_start),
                        fingerprint=mask_fingerprint(pwd),
                        secret_value=pwd,
                    )
                )

    # 14. Key-Value Secret Assignments (prefixed keys allowed, never '/' exempt)
    upper_text = scan_text.upper()
    if (":" in scan_text or "=" in scan_text) and any(
        map(upper_text.__contains__, _RULE14_PREFILTER_KEYWORDS)
    ):
        for match in _RE_KEY_VALUE_ASSIGNMENT.finditer(scan_text):
            key = match.group("key")
            if not _is_sensitive_kv_key(key):
                continue
            val_start = match.start("val")
            m_red = _RE_REDACTED_PLACEHOLDER.match(scan_text, val_start)
            if m_red is not None and (
                m_red.end() == len(scan_text) or scan_text[m_red.end()] in " \t\r\n\"';,}]"
            ):
                continue
            val = match.group("val")
            if not _is_exempt_assigned_value(val):
                entropy = calculate_shannon_entropy(val)
                has_mixed = any(c.isupper() for c in val) and any(c.islower() for c in val)
                has_num = any(c.isdigit() for c in val)
                has_punct = any(not c.isalnum() for c in val)
                # Avoid flagging QA status prose like "PASS: QuickFieldPopover"
                if (
                    key.upper() == "PASS"
                    and ":" in scan_text[match.end("key") : match.start("val")]
                    and val.isalpha()
                ):
                    continue
                if entropy >= _MIN_ENTROPY_ASSIGNMENT or (has_num and (has_mixed or has_punct)):
                    candidates.append(
                        SecretFinding(
                            rule_id="ASSIGNED_SECRET",
                            kind=SecretKind.ASSIGNED_SECRET,
                            start=match.start("val"),
                            end=match.end("val"),
                            line=_get_line_number(scan_text, match.start("val")),
                            fingerprint=mask_fingerprint(val),
                            secret_value=val,
                        )
                    )

    # 15. Standalone High Shannon Entropy Tokens (H >= 4.5 bits/char)
    # C-level pre-pass: classify every candidate token (cached) with zero per-token Python
    # bytecode, and only walk match positions when at least one token is actually a secret.
    candidate_tokens = _RE_CANDIDATE_TOKEN.findall(scan_text)
    for match in (
        _RE_CANDIDATE_TOKEN.finditer(scan_text)
        if any(map(_is_secret_candidate_token, candidate_tokens))
        else ()
    ):
        token = match.group(0)
        if _is_secret_candidate_token(token):
            candidates.append(
                SecretFinding(
                    rule_id="SHANNON_ENTROPY_SECRET",
                    kind=SecretKind.HIGH_ENTROPY_SECRET,
                    start=match.start(),
                    end=match.end(),
                    line=_get_line_number(scan_text, match.start()),
                    fingerprint=mask_fingerprint(token),
                    secret_value=token,
                )
            )

    return candidates


def scan_text_for_secrets(
    text: str,
    *,
    allow_markers: bool = False,
) -> list[SecretFinding]:
    """Scan untrusted text synchronously for secrets using signatures and Shannon entropy.

    Strips ANSI (7-bit and C1), BiDi overrides, zero-width, Plane-14 tag, lone
    surrogates, and C0/C1 control characters prior to scanning so obfuscated
    secrets cannot bypass detection. Also scans interior payloads of terminated
    OSC sequences so secrets hidden inside OSC titles/OSC 8 links are caught.
    """
    if not text:
        return []

    scan_text, orig_indices, osc_bodies = _strip_evasion_chars_and_osc_bodies(text)
    mapped: list[SecretFinding] = []
    if scan_text:
        mapped.extend(
            _map_finding_to_original(text, c, orig_indices)
            for c in _collect_push_protection_candidates(scan_text)
            if c.end > c.start
        )
    for osc_start, osc_end in osc_bodies:
        osc_raw = text[osc_start:osc_end]
        osc_scan, osc_idx, _ = _strip_evasion_chars_and_osc_bodies(osc_raw)
        if osc_scan:
            mapped.extend(
                _map_finding_to_original(text, c, osc_idx, base_offset=osc_start)
                for c in _collect_push_protection_candidates(osc_scan)
                if c.end > c.start
            )

    if not mapped:
        return []

    # Filter out single-line findings on allowlisted lines only when markers are permitted
    if allow_markers:
        mapped = [c for c in mapped if not _is_line_allowlisted(text, c.start, c.end)]

    # Deterministic findings always take precedence over generic Shannon-entropy
    # spans that overlap them (e.g. "__Host-kb_session=<tok>" keeps COOKIE_VALUE).
    deterministic = [c for c in mapped if c.rule_id != "SHANNON_ENTROPY_SECRET"]
    if deterministic:
        kept_entropy = [
            c
            for c in mapped
            if c.rule_id == "SHANNON_ENTROPY_SECRET"
            and not any(c.start < d.end and c.end > d.start for d in deterministic)
        ]
        mapped = deterministic + kept_entropy

    # Non-overlapping left-to-right span resolution (longest span wins on ties;
    # ASSIGNED_SECRET takes precedence over COOKIE_VALUE on identical spans).
    mapped.sort(
        key=lambda c: (
            c.start,
            -(c.end - c.start),
            1 if c.rule_id == "COOKIE_VALUE" else 0,
        )
    )

    resolved: list[SecretFinding] = []
    last_end = 0
    for finding in mapped:
        if finding.start >= last_end:
            resolved.append(finding)
            last_end = finding.end

    return resolved


def redact_text_findings(text: str, findings: Sequence[SecretFinding]) -> str:
    """Redact secret spans from text using non-overlapping findings."""
    if not findings:
        return text

    pieces: list[str] = []
    last_pos = 0
    for f in findings:
        pieces.append(text[last_pos : f.start])
        placeholder = f"[REDACTED:{f.kind.value}]"
        pieces.append(placeholder)
        last_pos = f.end
    pieces.append(text[last_pos:])
    return "".join(pieces)


def enforce_secret_push_protection(  # noqa: PLR0913
    text: str | None,
    field: str,
    *,
    mode: PushProtectionMode | str = PushProtectionMode.BLOCK,
    allow_markers: bool = False,
    code: str = DEFAULT_PUSH_PROTECTION_CODE,
    workspace_id: uuid.UUID | None = None,  # noqa: ARG001  # Reserved for workspace policy lookup
) -> str | None:
    """Enforce pre-persistence secret push-protection synchronously.

    In BLOCK mode, raises RFC 7807 422 ProblemException without echoing the raw secret value.
    In REDACT_ON_WRITE mode, returns sanitized text with spans replaced and logs a warning.
    """
    if not text:
        return text

    findings = scan_text_for_secrets(text, allow_markers=allow_markers)
    if not findings:
        return text

    resolved_mode = PushProtectionMode(mode)
    if resolved_mode == PushProtectionMode.BLOCK:
        first = findings[0]
        logger.warning(
            "Secret push-protection blocked write in field '%s' at line %d (rule: %s, kind: %s)",
            field,
            first.line,
            first.rule_id,
            first.kind.value,
        )
        raise ProblemException(
            code=code,
            status=422,
            title="Secret Detected In Payload",
            detail=f"Secret material detected in field '{field}' at line {first.line}",
            field=field,
            extra={
                "rule_id": first.rule_id,
                "secret_kind": first.kind.value,
                "line": first.line,
                "fingerprint": first.fingerprint,
            },
        )

    # REDACT_ON_WRITE mode
    logger.warning(
        "SECRET_REDACTED_ON_WRITE: field '%s' had %d secret finding(s) redacted",
        field,
        len(findings),
    )
    return redact_text_findings(text, findings)
