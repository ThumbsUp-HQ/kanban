"""Outbound secret scrubber for credential redaction in outbound payloads.

Scans untrusted text strings to detect and redact API keys, GitHub tokens,
AWS credentials, PEM private keys, HTTP Bearer tokens, JWTs, and platform
keys before they leave process boundaries (e.g. to LLM APIs or agent pipes).
"""

from __future__ import annotations

import base64
import hashlib
import re
from collections import deque
from dataclasses import dataclass
from enum import StrEnum
from itertools import chain
from typing import TYPE_CHECKING, Any, Final, cast

from kanban.content.unicode_guard import (
    BIDI_ISOLATE_MAX,
    BIDI_ISOLATE_MIN,
    BIDI_OVERRIDE_MAX,
    BIDI_OVERRIDE_MIN,
    BOM_CHAR,
    C0_CTRL_MAX,
    C0_CTRL_MIN,
    C0_POST_LF,
    C0_PRE_TAB,
    C1_CTRL_MAX,
    C1_CTRL_MIN,
    MATH_INVISIBLE_MAX,
    MATH_INVISIBLE_MIN,
    PLANE_14_TAG_MAX,
    PLANE_14_TAG_MIN,
    SOFT_HYPHEN,
    SURROGATE_MAX,
    SURROGATE_MIN,
    ZW_MAX,
    ZW_MIN,
)

if TYPE_CHECKING:
    from collections.abc import Sequence

_MAX_PEM_SCAN_WINDOW: Final[int] = 16384
_MAX_PEM_HEADER_LEN: Final[int] = 128
_B64_CHARS: Final[set[str]] = set(
    "ABCDEFGHIJKLMNOPQRSTUVWXYZabcdefghijklmnopqrstuvwxyz0123456789+/="
)
_PEM_HEADER_CHARS: Final[set[str]] = set(
    "ABCDEFGHIJKLMNOPQRSTUVWXYZabcdefghijklmnopqrstuvwxyz0123456789-,: "
)

# Deterministic regular expressions compiled at module load time
_RE_KANBAN_KEY: Final[re.Pattern[str]] = re.compile(
    r"\bkb_(?:agt_eph|agt_val|agt|doc|adm|setup|pat|eat|runner|rnr_enroll)_[A-Za-z0-9_-]{16,128}(?![A-Za-z0-9_-])"
)
_RE_PUBLIC_SHARE_TOKEN: Final[re.Pattern[str]] = re.compile(
    r"(?<![A-Za-z0-9_-])shr_[A-Za-z0-9_-]{32,}(?![A-Za-z0-9_-])"
)
_RE_GITHUB_TOKEN: Final[re.Pattern[str]] = re.compile(
    r"\b(?:(?:ghp|gho|ghu|ghs|ghr)_[A-Za-z0-9]{36,255}|github_pat_[A-Za-z0-9_]{22,255})\b"
)
_RE_GITLAB_TOKEN: Final[re.Pattern[str]] = re.compile(r"\bglpat-[A-Za-z0-9_-]{20,255}\b")
_RE_AWS_ACCESS_KEY: Final[re.Pattern[str]] = re.compile(r"\b(?:AKIA|ASIA)[A-Z0-9]{16}\b")
_RE_SLACK_TOKEN: Final[re.Pattern[str]] = re.compile(r"\bxox[baprs]-[0-9a-zA-Z-]{10,72}\b")
_RE_GOOGLE_KEY: Final[re.Pattern[str]] = re.compile(r"\bAIza[0-9A-Za-z-_]{35}\b")
_RE_STRIPE_KEY: Final[re.Pattern[str]] = re.compile(
    r"\b(?:sk|rk)_(?:live|test)_[0-9a-zA-Z]{24,255}\b"
)
_RE_API_KEY: Final[re.Pattern[str]] = re.compile(
    r"(?<![A-Za-z0-9_-])sk-(?:proj-|ant-api\d{2}-|live-|test-)?([A-Za-z0-9_-]{20,256})(?![A-Za-z0-9_-])"
)
_RE_AQ_KEY: Final[re.Pattern[str]] = re.compile(r"\bAQ\.[A-Za-z0-9_-]{20,}\b")
_RE_BEARER_TOKEN: Final[re.Pattern[str]] = re.compile(
    r"(?i)\b(Bearer)(\s+)[A-Za-z0-9._~+/=-]{20,2048}(?![A-Za-z0-9._~+/=-])"
)
_RE_JWT: Final[re.Pattern[str]] = re.compile(
    r"\beyJ[A-Za-z0-9_-]{8,512}\.eyJ[A-Za-z0-9_-]{8,1024}\.[A-Za-z0-9_-]{16,1024}\b"
)
_RE_CONNECTION_URI_PASSWORD: Final[re.Pattern[str]] = re.compile(
    r"""(?i)\b([a-zA-Z][a-zA-Z0-9+.-]++://[^:\s@"',;}\])]*+:)"""
    r"""((?:[^/\s"',;}\])]|/(?!/))++)@"""
    r"""((?:localhost|[a-zA-Z0-9_-]++(?:\.[a-zA-Z0-9_-]++)*+|\d{1,3}(?:\.\d{1,3}){3})"""
    r"""(?::\d++)?(?![a-zA-Z0-9_.@-]|://)(?:/[^\s"',;}\])]*)?)"""
)
_RE_URI_USER_PASS_START: Final[re.Pattern[str]] = re.compile(
    r"""(?i)\b([a-zA-Z][a-zA-Z0-9+.-]++://[^:/?#\s@"',;}\])]*+:)"""
)
_RE_URI_HOST: Final[re.Pattern[str]] = re.compile(
    r"""(?i)(?:localhost|[a-zA-Z0-9_-]++(?:\.[a-zA-Z0-9_-]++)*+|\d{1,3}(?:\.\d{1,3}){3})(?::\d++)?"""
)
_RE_URI_TOKEN_STOP: Final[re.Pattern[str]] = re.compile(r"""[\s"',;}\])<>`]""")
_RE_URI_DELIM: Final[re.Pattern[str]] = re.compile(r"[/?#]")
_URI_HOST_TRIM_CHARS: Final[str] = ".!:"
_URI_SCHEME_CHARS: Final[frozenset[str]] = frozenset(
    "abcdefghijklmnopqrstuvwxyzABCDEFGHIJKLMNOPQRSTUVWXYZ0123456789+.-"
)
_WEB_SCHEMES: Final[frozenset[str]] = frozenset({"http", "https", "ws", "wss"})
_MAX_TCP_PORT: Final[int] = 65535


def _is_web_port_segment(scheme: str, seg: str) -> bool:
    """Return True if scheme is http/https/ws/wss and seg is a valid numeric TCP port."""
    if scheme not in _WEB_SCHEMES or not seg.isdigit():
        return False
    port = int(seg)
    return 1 <= port <= _MAX_TCP_PORT


def _probe_fallback_uri_at(text: str, pwd_start: int, search_pos: int, tok_end: int) -> int:
    """Probe up to 4 '@' candidates after the first delimiter (passwords containing '#' or '/')."""
    for _ in range(4):
        at_candidate = text.find("@", search_pos, tok_end)
        if at_candidate == -1 or at_candidate <= pwd_start:
            return -1
        # Do not cross into a query-string parameter (e.g. ?peer=readonly@db2)
        if "?" in text[pwd_start:at_candidate] and "=" in text[pwd_start:at_candidate]:
            q_idx = text.find("?", pwd_start, at_candidate)
            if "=" in text[q_idx:at_candidate]:
                return -1
        next_delim = _RE_URI_DELIM.search(text, at_candidate + 1, tok_end)
        cand_auth_end = next_delim.start() if next_delim else tok_end
        host_part = text[at_candidate + 1 : cand_auth_end]
        if cand_auth_end == tok_end:
            host_part = host_part.rstrip(_URI_HOST_TRIM_CHARS)
        if host_part and _RE_URI_HOST.fullmatch(host_part):
            return at_candidate
        search_pos = at_candidate + 1
    return -1


def _find_uri_password_span(
    text: str,
    pwd_start: int,
    tok_end: int,
    *,
    scheme: str = "",
) -> int:
    """Return index of the '@' terminating a URI password inside [pwd_start, tok_end), or -1."""
    delim_m = _RE_URI_DELIM.search(text, pwd_start, tok_end)
    auth_end = delim_m.start() if delim_m else tok_end
    at_pos = text.rfind("@", pwd_start, auth_end)
    if at_pos != -1:
        host_part = text[at_pos + 1 : auth_end]
        if auth_end == tok_end:
            host_part = host_part.rstrip(_URI_HOST_TRIM_CHARS)
        return (
            at_pos if at_pos > pwd_start and host_part and _RE_URI_HOST.fullmatch(host_part) else -1
        )
    # Do not cross '/' into path segments for http(s)/ws(s) host:port URLs
    if auth_end < tok_end and _is_web_port_segment(scheme, text[pwd_start:auth_end]):
        return -1
    return _probe_fallback_uri_at(text, pwd_start, auth_end, tok_end)


def _rewind_embedded_scheme_start(text: str, pwd_start: int, next_scheme: int) -> int:
    """Rewind from '://' back to the start of an embedded URI scheme (e.g. ?dsn=postgres://)."""
    scheme_start = next_scheme
    while scheme_start > pwd_start and text[scheme_start - 1] in _URI_SCHEME_CHARS:
        scheme_start -= 1
    while scheme_start < next_scheme and not text[scheme_start].isalpha():
        scheme_start += 1
    return scheme_start


def _skip_noop_uri_starts(text: str, match: re.Match[str], pwd_start: int) -> int | None:
    """Return the scan position that skips URI starts which cannot yield a password span.

    A span needs an '@' inside the segment before the next '://'. When no token delimiter
    separates this URI start from the first '@' ahead, every URI start before the last one
    preceding that '@' only advances the scan to the following URI start, so jump straight to
    that last start (identical spans; one C-speed regex pass instead of a Python loop per URI).
    Returns ``len(text)`` when no '@' remains and ``None`` when no skip applies.
    """
    first_at = text.find("@", pwd_start)
    if first_at == -1:
        return len(text)
    if _RE_URI_TOKEN_STOP.search(text, pwd_start, first_at) is not None:
        return None
    # finditer always yields `match` itself (it ends at pwd_start <= first_at)
    uri_starts = _RE_URI_USER_PASS_START.finditer(text, match.start(), first_at)
    last_start = deque(uri_starts, 1)[0].start()
    return last_start if last_start > match.start() else None


def _scan_connection_uris(text: str) -> list[tuple[int, int]]:
    """Locate (password_start, password_end) spans in connection URIs in strict O(N) time."""
    if "://" not in text or "@" not in text:
        return []
    spans: list[tuple[int, int]] = []
    pos = 0
    n = len(text)
    cached_tok_end = -1
    cached_has_at = False
    while pos < n:
        match = _RE_URI_USER_PASS_START.search(text, pos)
        if not match:
            break
        pwd_start = match.end()
        skip_to = _skip_noop_uri_starts(text, match, pwd_start)
        if skip_to is not None:
            pos = skip_to
            continue
        if pwd_start >= cached_tok_end:
            stop_m = _RE_URI_TOKEN_STOP.search(text, pwd_start)
            cached_tok_end = stop_m.start() if stop_m else n
            cached_has_at = text.find("@", pwd_start, cached_tok_end) != -1
        if not cached_has_at:
            pos = cached_tok_end if cached_tok_end > pwd_start else pwd_start + 1
            continue

        next_scheme = text.find("://", pwd_start, cached_tok_end)
        if next_scheme != -1:
            scheme_start = _rewind_embedded_scheme_start(text, pwd_start, next_scheme)
            next_pos = scheme_start if scheme_start > match.start() else next_scheme + 3
            tok_end = scheme_start if scheme_start > pwd_start else next_scheme
            if text.find("@", pwd_start, tok_end) == -1:
                pos = next_pos
                continue
        else:
            tok_end = cached_tok_end
            next_pos = tok_end if tok_end > pwd_start else pwd_start + 1

        scheme = match.group(1).split("://", 1)[0].lower()
        at_pos = _find_uri_password_span(text, pwd_start, tok_end, scheme=scheme)
        if at_pos > pwd_start:
            spans.append((pwd_start, at_pos))
            pos = at_pos + 1
            continue
        pos = next_pos
    return spans


class SecretKind(StrEnum):
    """Enumeration of secret classes recognized by the outbound scrubber."""

    API_KEY = "API_KEY"
    GITHUB_TOKEN = "GITHUB_TOKEN"  # noqa: S105  # Secret class identifier
    AWS_ACCESS_KEY = "AWS_ACCESS_KEY"
    PRIVATE_KEY = "PRIVATE_KEY"
    BEARER_TOKEN = "BEARER_TOKEN"  # noqa: S105  # Secret class identifier
    JWT = "JWT"
    KANBAN_KEY = "KANBAN_KEY"
    PUBLIC_SHARE_TOKEN = "PUBLIC_SHARE_TOKEN"  # noqa: S105  # Secret class identifier
    SLACK_TOKEN = "SLACK_TOKEN"  # noqa: S105  # Secret class identifier
    GOOGLE_KEY = "GOOGLE_KEY"
    STRIPE_KEY = "STRIPE_KEY"
    GITLAB_TOKEN = "GITLAB_TOKEN"  # noqa: S105  # Secret class identifier
    CONNECTION_URI = "CONNECTION_URI"
    BASIC_AUTH = "BASIC_AUTH"  # Secret class identifier
    COOKIE = "COOKIE"
    SIGNED_URL_SECRET = "SIGNED_URL_SECRET"  # noqa: S105  # Secret class identifier
    ENV_SECRET = "ENV_SECRET"  # noqa: S105  # Secret class identifier
    HIGH_ENTROPY_SECRET = "HIGH_ENTROPY_SECRET"  # noqa: S105  # Secret class identifier
    ASSIGNED_SECRET = "ASSIGNED_SECRET"  # noqa: S105  # Secret class identifier


@dataclass(frozen=True)
class ScrubFinding:
    """Location and metadata of a redacted secret.

    Raw secret substrings are intentionally omitted from this structure
    to prevent accidental credential exposure via logging, error reports,
    or serialization.
    """

    kind: SecretKind
    start: int
    end: int
    placeholder: str


@dataclass(frozen=True)
class ScrubResult:
    """Outcome of an outbound secret scrubbing pass."""

    text: str
    redacted: bool
    count: int
    findings: tuple[ScrubFinding, ...]


_MIN_FINGERPRINT_LEN: Final[int] = 8
KNOWN_SECRET_PREFIXES: Final[tuple[str, ...]] = (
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


def mask_fingerprint(secret: str) -> str:
    """Mask secret value retaining short prefix and suffix without revealing plaintext."""
    if not secret:
        return ""
    if len(secret) <= _MIN_FINGERPRINT_LEN:
        return "*" * len(secret)

    prefix_len = 4
    for p in KNOWN_SECRET_PREFIXES:
        if secret.startswith(p):
            prefix_len = len(p)
            break

    suffix_len = 4
    if len(secret) <= prefix_len + suffix_len:
        safe_p = min(prefix_len, 4)
        return f"{secret[:safe_p]}...{secret[-2:]}"
    return f"{secret[:prefix_len]}...{secret[-suffix_len:]}"


def _next_pem_delimiter(text: str, curr: int, cutoff: int) -> tuple[int, int]:
    """Return (position, length) of the earliest real or escaped newline before cutoff."""
    best_pos = cutoff
    best_len = 0
    for delim in ("\\r\\n", "\r\n", "\\n", "\\r", "\n", "\r"):
        idx = text.find(delim, curr, cutoff)
        if idx != -1 and (idx < best_pos or (idx == best_pos and len(delim) > best_len)):
            best_pos = idx
            best_len = len(delim)
    return best_pos, best_len


def _find_base64_body_end(text: str, start: int, cutoff: int) -> int:
    """Locate the terminal index of a PEM base64 body before cutoff."""
    curr = start
    last_valid = start
    while curr < cutoff:
        delim_pos, delim_len = _next_pem_delimiter(text, curr, cutoff)
        seg = text[curr:delim_pos].strip()
        if not seg:
            if delim_len == 0:
                break
            curr = delim_pos + delim_len
            continue
        if (":" in seg and set(seg).issubset(_PEM_HEADER_CHARS)) or set(seg).issubset(_B64_CHARS):
            last_valid = delim_pos
            if delim_len == 0:
                break
            curr = delim_pos + delim_len
            continue
        # If the header had no trailing newline and base64 followed inline
        if curr == start:
            while curr < cutoff and text[curr] in _B64_CHARS:
                curr += 1
            last_valid = curr
        break

    return last_valid


def _scan_pem_private_keys(
    text: str,
) -> list[tuple[int, int, SecretKind, str, int]]:
    """Scan text linearly for PEM private key blocks and unclosed headers."""
    findings: list[tuple[int, int, SecretKind, str, int]] = []
    text_len = len(text)
    idx = 0
    header_prefix = "-----BEGIN "

    while idx < text_len:
        pos = text.find(header_prefix, idx)
        if pos == -1:
            break

        header_close = text.find("-----", pos + len(header_prefix))
        if header_close == -1 or (header_close - pos) > _MAX_PEM_HEADER_LEN:
            idx = pos + len(header_prefix)
            continue

        header_end = header_close + 5
        label = text[pos + len(header_prefix) : header_close].strip()
        if not label.endswith(("PRIVATE KEY", "PRIVATE KEY BLOCK")):
            idx = header_end
            continue

        expected_footer = f"-----END {label}-----"
        search_limit = min(text_len, pos + _MAX_PEM_SCAN_WINDOW)
        footer_pos = text.find(expected_footer, header_end, search_limit)

        if footer_pos != -1:
            span_end = footer_pos + len(expected_footer)
            findings.append((pos, span_end, SecretKind.PRIVATE_KEY, "[REDACTED:PRIVATE_KEY]", 1))
            idx = span_end
        else:
            # Unclosed header within search window (e.g. truncated paste)
            next_begin = text.find(header_prefix, header_end, search_limit)
            cutoff = next_begin if next_begin != -1 else search_limit
            span_end = _find_base64_body_end(text, header_end, cutoff)
            findings.append((pos, span_end, SecretKind.PRIVATE_KEY, "[REDACTED:PRIVATE_KEY]", 1))
            idx = span_end

    return findings


def _collect_secret_candidates(  # noqa: C901, PLR0912  # Multi-secret detector branches
    text: str,
) -> list[tuple[int, int, SecretKind, str, int]]:
    """Collect candidate secret spans on evasion-stripped text."""
    # Candidate matches: (start, end, kind, placeholder, rule_priority)
    candidates: list[tuple[int, int, SecretKind, str, int]] = []

    # Rule 1: PEM Private Key Blocks
    if "-----BEGIN " in text:
        candidates.extend(_scan_pem_private_keys(text))

    # Rule 2: Kanban Platform Keys & Public Share Tokens
    if "kb_" in text:
        candidates.extend(
            (match.start(), match.end(), SecretKind.KANBAN_KEY, "[REDACTED:KANBAN_KEY]", 2)
            for match in _RE_KANBAN_KEY.finditer(text)
        )
    if "shr_" in text:
        candidates.extend(
            (
                match.start(),
                match.end(),
                SecretKind.PUBLIC_SHARE_TOKEN,
                "[REDACTED:PUBLIC_SHARE_TOKEN]",
                2,
            )
            for match in _RE_PUBLIC_SHARE_TOKEN.finditer(text)
        )

    # Rule 3: GitHub Tokens
    if "gh" in text or "git" in text:
        candidates.extend(
            (match.start(), match.end(), SecretKind.GITHUB_TOKEN, "[REDACTED:GITHUB_TOKEN]", 3)
            for match in _RE_GITHUB_TOKEN.finditer(text)
        )

    # Rule 3b: GitLab Personal Access Tokens
    if "glpat-" in text:
        candidates.extend(
            (match.start(), match.end(), SecretKind.GITLAB_TOKEN, "[REDACTED:GITLAB_TOKEN]", 3)
            for match in _RE_GITLAB_TOKEN.finditer(text)
        )

    # Rule 4: AWS Access Key IDs
    if "AKIA" in text or "ASIA" in text:
        candidates.extend(
            (match.start(), match.end(), SecretKind.AWS_ACCESS_KEY, "[REDACTED:AWS_ACCESS_KEY]", 4)
            for match in _RE_AWS_ACCESS_KEY.finditer(text)
        )

    # Rule 4b: Slack Tokens
    if "xox" in text:
        candidates.extend(
            (match.start(), match.end(), SecretKind.SLACK_TOKEN, "[REDACTED:SLACK_TOKEN]", 4)
            for match in _RE_SLACK_TOKEN.finditer(text)
        )

    # Rule 4c: Google API Keys
    if "AIza" in text:
        candidates.extend(
            (match.start(), match.end(), SecretKind.GOOGLE_KEY, "[REDACTED:GOOGLE_KEY]", 4)
            for match in _RE_GOOGLE_KEY.finditer(text)
        )

    # Rule 4d: Stripe Secret & Restricted Keys
    if "sk_" in text or "rk_" in text:
        candidates.extend(
            (match.start(), match.end(), SecretKind.STRIPE_KEY, "[REDACTED:STRIPE_KEY]", 4)
            for match in _RE_STRIPE_KEY.finditer(text)
        )

    # Rule 5: OpenAI / Anthropic / Provider sk-* Keys
    if "sk-" in text:
        for match in _RE_API_KEY.finditer(text):
            token_body = match.group(1)
            # Require at least one digit or mixed-case character
            has_digit = any(c.isdigit() for c in token_body)
            mixed_case = any(c.isupper() for c in token_body) and any(
                c.islower() for c in token_body
            )
            if has_digit or mixed_case:
                candidates.append(
                    (
                        match.start(),
                        match.end(),
                        SecretKind.API_KEY,
                        "[REDACTED:API_KEY]",
                        5,
                    )
                )

    # Rule 5b: Google Gemini / Vertex AQ.* Keys
    if "AQ." in text:
        candidates.extend(
            (match.start(), match.end(), SecretKind.API_KEY, "[REDACTED:API_KEY]", 5)
            for match in _RE_AQ_KEY.finditer(text)
        )

    lower_text = text.lower()

    # Rule 6: HTTP Bearer Authorization Tokens
    if "bearer" in lower_text:
        candidates.extend(
            (
                match.start(),
                match.end(),
                SecretKind.BEARER_TOKEN,
                f"{match.group(1)} [REDACTED:BEARER_TOKEN]",
                6,
            )
            for match in _RE_BEARER_TOKEN.finditer(text)
        )

    # Rule 6b: HTTP Basic Authorization Credentials
    if "basic" in lower_text:
        candidates.extend(
            (
                match.end(2),
                match.end(),
                SecretKind.BASIC_AUTH,
                "[REDACTED:BASIC_AUTH]",
                6,
            )
            for match in _RE_BASIC_AUTH.finditer(text)
            if _is_likely_basic_auth_credential(text, match)
        )

    # Rule 7: Standalone 3-Segment JWTs
    if "eyJ" in text:
        candidates.extend(
            (match.start(), match.end(), SecretKind.JWT, "[REDACTED:JWT]", 7)
            for match in _RE_JWT.finditer(text)
        )

    # Rule 8: Connection URI Credentials (linear scanner)
    if "://" in text and "@" in text:
        candidates.extend(
            (
                pwd_start,
                pwd_end,
                SecretKind.CONNECTION_URI,
                "[REDACTED:CONNECTION_URI]",
                8,
            )
            for pwd_start, pwd_end in _scan_connection_uris(text)
            if not _is_redacted_placeholder(text[pwd_start:pwd_end])
        )

    # Rule 9: Cookie / Set-Cookie headers and session cookie KV pairs
    if "cookie" in lower_text:
        candidates.extend(
            (
                match.start(2),
                match.end(2),
                SecretKind.COOKIE,
                "[REDACTED:COOKIE]",
                9,
            )
            for match in _RE_COOKIE_HEADER.finditer(text)
            if not _is_redacted_placeholder(match.group(2))
        )
    if "=" in text and (
        "__host-" in lower_text
        or "session" in lower_text
        or "csrftoken" in lower_text
        or "auth_token" in lower_text
    ):
        candidates.extend(
            (
                match.start(2),
                match.end(2),
                SecretKind.COOKIE,
                "[REDACTED:COOKIE]",
                9,
            )
            for match in _RE_COOKIE_KV.finditer(text)
            if _is_likely_standalone_cookie_value(text, match)
        )

    # Rule 10: Signed URL query secrets (outbound false-positive guarded)
    if "=" in text and ("?" in text or "&" in text):
        for match in _RE_SIGNED_URL_SECRET.finditer(text):
            val, _trailing = _split_signed_url_trailing(match.group(2))
            if val and not _is_exempt_signed_url_param(match.group(1), val):
                candidates.append(
                    (
                        match.start(2),
                        match.start(2) + len(val),
                        SecretKind.SIGNED_URL_SECRET,
                        "[REDACTED:SIGNED_URL_SECRET]",
                        10,
                    )
                )

    # Rule 11: Prefixed environment secret assignments (linear scan, false-positive guarded)
    if "=" in text:
        candidates.extend(
            (
                val_start,
                val_end,
                SecretKind.ENV_SECRET,
                "[REDACTED:ENV_SECRET]",
                11,
            )
            for val_start, val_end in _scan_env_secrets(text, outbound_safe=True)
        )

    return candidates


def _map_candidates_to_original(
    candidates: list[tuple[int, int, SecretKind, str, int]],
    orig_indices: list[int] | None,
    *,
    base_offset: int = 0,
) -> list[tuple[int, int, SecretKind, str, int]]:
    """Map candidate spans from stripped scan text back to original string coordinates."""
    mapped: list[tuple[int, int, SecretKind, str, int]] = []
    for start, end, kind, placeholder, priority in candidates:
        if end <= start:
            continue
        if orig_indices is not None:
            orig_start = base_offset + orig_indices[start]
            orig_end = base_offset + orig_indices[end - 1] + 1
        else:
            orig_start = base_offset + start
            orig_end = base_offset + end
        if orig_end > orig_start:
            mapped.append((orig_start, orig_end, kind, placeholder, priority))
    return mapped


def outbound_secret_scrubber(text: str) -> ScrubResult:
    """Scrub sensitive credentials from outbound text payloads.

    Strips ANSI (7-bit and 8-bit C1), BiDi, zero-width, Plane-14 tag, lone
    surrogate, and C0/C1 control characters during pre-scan so obfuscated
    secrets cannot bypass detection. Also scans interior payloads of terminated
    OSC sequences so secrets hidden inside OSC titles/OSC 8 links are redacted.
    """
    if not text:
        return ScrubResult(text=text, redacted=False, count=0, findings=())

    scan_text, orig_indices, osc_bodies = _strip_evasion_chars_and_osc_bodies(text)
    mapped_candidates = _map_candidates_to_original(
        _collect_secret_candidates(scan_text), orig_indices
    )
    for osc_start, osc_end in osc_bodies:
        osc_raw = text[osc_start:osc_end]
        osc_scan, osc_idx, _ = _strip_evasion_chars_and_osc_bodies(osc_raw)
        if osc_scan:
            mapped_candidates.extend(
                _map_candidates_to_original(
                    _collect_secret_candidates(osc_scan),
                    osc_idx,
                    base_offset=osc_start,
                )
            )
    if not mapped_candidates:
        return ScrubResult(text=text, redacted=False, count=0, findings=())

    # Non-overlapping left-to-right span resolution:
    # Sort primarily by start ascending, then span length descending (longest wins),
    # then rule priority ascending.
    mapped_candidates.sort(key=lambda c: (c[0], -(c[1] - c[0]), c[4]))

    resolved_findings: list[ScrubFinding] = []
    last_end = 0
    for orig_start, orig_end, kind, placeholder, _ in mapped_candidates:
        if orig_start >= last_end:
            resolved_findings.append(
                ScrubFinding(kind=kind, start=orig_start, end=orig_end, placeholder=placeholder)
            )
            last_end = orig_end

    # Reconstruct string with non-secret substrings preserved byte-for-byte
    pieces: list[str] = []
    last_pos = 0
    for f in resolved_findings:
        pieces.append(text[last_pos : f.start])
        pieces.append(f.placeholder)
        last_pos = f.end
    pieces.append(text[last_pos:])
    scrubbed_text = "".join(pieces)

    return ScrubResult(
        text=scrubbed_text,
        redacted=True,
        count=len(resolved_findings),
        findings=tuple(resolved_findings),
    )


def scrub_text(text: str) -> str:
    """Return redacted text from outbound_secret_scrubber."""
    return outbound_secret_scrubber(text).text


_RE_BASIC_AUTH: Final[re.Pattern[str]] = re.compile(
    r"(?i)\b(Basic)([ \t]++)([A-Za-z0-9+/=]{8,1024})(?![A-Za-z0-9+/=])"
)
_RE_AUTH_HEADER_PREFIX: Final[re.Pattern[str]] = re.compile(r"(?i)authorization[ \t]*+:[ \t]*+$")


def _is_valid_rfc7617_basic_b64(val: str) -> bool:
    """Return True if val cleanly base64-decodes to printable UTF-8 containing ':'."""
    padded = val + ("=" * ((4 - len(val) % 4) % 4))
    try:
        raw = base64.b64decode(padded.encode("ascii"), validate=True)
        decoded = raw.decode("utf-8")
    except (ValueError, UnicodeDecodeError):
        return False
    return ":" in decoded and all(ch.isprintable() and ch not in "\r\n" for ch in decoded)


def _is_likely_basic_auth_credential(text: str, match: re.Match[str]) -> bool:
    """Return True if a Basic match is likely RFC 7617 credentials rather than prose."""
    val = match.group(3)
    if _is_redacted_placeholder(val) or val.lower() in {"placeholder", "example", "changeme"}:
        return False
    prefix_window = text[max(0, match.start() - 32) : match.start()]
    if _RE_AUTH_HEADER_PREFIX.search(prefix_window):
        return True
    return _is_valid_rfc7617_basic_b64(val)


_RE_COOKIE_HEADER: Final[re.Pattern[str]] = re.compile(
    r"(?im)^([ \t]*+(?:Set-Cookie|Cookie)[ \t]*+:[ \t]*+)([^\r\n]+)$"
)
_RE_COOKIE_KV: Final[re.Pattern[str]] = re.compile(
    r"(?i)\b(__Host-[A-Za-z0-9_.-]++|session(?:_id)?|csrftoken|auth_token)=([^;\s\"'`,]{8,512})"
)
_RE_COOKIE_HEADER_ON_LINE: Final[re.Pattern[str]] = re.compile(
    r"(?i)\b(?:set-cookie|cookie)[ \t]*+:"
)
_RE_DOTTED_CODE_EXPR: Final[re.Pattern[str]] = re.compile(
    r"^[A-Za-z_][A-Za-z0-9_]*+(?:\.[A-Za-z_][A-Za-z0-9_]*+)++$"
)
_RE_PLAIN_SNAKE_IDENT: Final[re.Pattern[str]] = re.compile(r"^[a-z_][a-z0-9_]*$")
_RE_PLAIN_CAMEL_IDENT: Final[re.Pattern[str]] = re.compile(r"^[a-z]+(?:[A-Z][a-z]+)+$")
_MIN_STANDALONE_COOKIE_LEN: Final[int] = 16


def _is_likely_standalone_cookie_value(text: str, match: re.Match[str]) -> bool:
    """Return False for plain Python/JS identifiers/attrs when no Cookie header is present."""
    raw_val = match.group(2)
    val = raw_val.rstrip(",);]")
    if (
        not val
        or _is_redacted_placeholder(val)
        or val.lower() in _COMMON_EXEMPT_WORDS
        or _RE_PURE_NUMBER.fullmatch(val)
        or _RE_UUID_LIKE.fullmatch(val)
    ):
        return False
    line_start = text.rfind("\n", 0, match.start())
    line_prefix = text[0 if line_start == -1 else line_start + 1 : match.start()]
    if _RE_COOKIE_HEADER_ON_LINE.search(line_prefix):
        return True
    if (
        _RE_DOTTED_CODE_EXPR.fullmatch(val)
        or _RE_PLAIN_SNAKE_IDENT.fullmatch(val)
        or _RE_PLAIN_CAMEL_IDENT.fullmatch(val)
        or _RE_UPPER_SNAKE_ALPHA_CONST.fullmatch(val)
    ):
        return False
    if val.startswith(("eyJ", "kb_", "shr_", "ghp_", "gho_")):
        return True
    if len(val) < _MIN_STANDALONE_COOKIE_LEN:
        return False
    has_upper = any(c.isupper() for c in val)
    has_lower = any(c.islower() for c in val)
    has_digit = any(c.isdigit() for c in val)
    has_punct = any(not c.isalnum() for c in val)
    return (has_upper and has_lower) or (has_digit and (has_upper or has_lower or has_punct))


_RE_SIGNED_URL_SECRET: Final[re.Pattern[str]] = re.compile(
    r"(?i)([?&](?:X-Amz-Signature|X-Amz-Security-Token|X-Amz-Credential|"
    r"X-Goog-Signature|sig|signature|token|access_token|secret|api_key|apikey|"
    r"key|password|passwd|auth)=)([^&#\s\"'`<>]++)"
)


_RE_REDACTED_PLACEHOLDER: Final[re.Pattern[str]] = re.compile(r"\[REDACTED:[A-Z0-9_]+\]")


def _is_redacted_placeholder(val: str) -> bool:
    """Return True only for exact redacted placeholders (prevents '[REDACTED:' bypass)."""
    return bool(_RE_REDACTED_PLACEHOLDER.fullmatch(val.strip()))


_RE_TRAILING_PUNCT_RUN: Final[re.Pattern[str]] = re.compile(r"[.,;:]++")
_RE_CLOSE_PAREN_RUN: Final[re.Pattern[str]] = re.compile(r"\)++")
_RE_CLOSE_BRACKET_RUN: Final[re.Pattern[str]] = re.compile(r"\]++")


def _match_run_length(pattern: re.Pattern[str], text: str, start: int) -> int:
    """Return the length of the run matched by pattern at start (caller guarantees a match)."""
    return cast("re.Match[str]", pattern.match(text, start)).end() - start


def _split_signed_url_trailing(raw_val: str) -> tuple[str, str]:
    """Split a signed URL secret value from trailing punctuation/unmatched delimiters in O(N).

    Peels trailing runs in C-level regex steps (never fewer than one character is kept):
    sentence punctuation always, and closing ')' / ']' only while they outnumber openers.
    """
    total = len(raw_val)
    paren_excess = raw_val.count(")") - raw_val.count("(")
    bracket_excess = raw_val.count("]") - raw_val.count("[")
    reversed_val = raw_val[::-1]
    limit = total - 1
    peeled = 0
    while peeled < limit:
        last = reversed_val[peeled]
        if last in ".,;:":
            run_len = _match_run_length(_RE_TRAILING_PUNCT_RUN, reversed_val, peeled)
            take = min(run_len, limit - peeled)
        elif last == ")" and paren_excess > 0:
            run_len = _match_run_length(_RE_CLOSE_PAREN_RUN, reversed_val, peeled)
            take = min(run_len, limit - peeled, paren_excess)
            paren_excess -= take
        elif last == "]" and bracket_excess > 0:
            run_len = _match_run_length(_RE_CLOSE_BRACKET_RUN, reversed_val, peeled)
            take = min(run_len, limit - peeled, bracket_excess)
            bracket_excess -= take
        else:
            break
        peeled += take
    end = total - peeled
    return raw_val[:end], raw_val[end:]


def _replace_signed_url_secret(match: re.Match[str]) -> str:
    """Redact signed URL secret value while peeling trailing unmatched delimiters."""
    prefix = match.group(1)
    val, trailing = _split_signed_url_trailing(match.group(2))
    if _is_redacted_placeholder(val):
        return match.group(0)
    return f"{prefix}[REDACTED:SIGNED_URL_SECRET]{trailing}"


_ENV_SECRET_KEYWORDS: Final[tuple[str, ...]] = (
    "SECRET",
    "TOKEN",
    "PASSWORD",
    "PASSWD",
    "PWD",
    "API_KEY",
    "APIKEY",
    "PRIVATE_KEY",
    "ACCESS_KEY",
    "AUTH_KEY",
    "CLIENT_SECRET",
    "DATABASE_URL",
    "DB_URL",
    "REDIS_URL",
    "VALKEY_URL",
    "SIGNING_KEY",
    "ENCRYPTION_KEY",
    "WEBHOOK_SECRET",
    "OAUTH_SECRET",
    "JWT_SECRET",
)
_OUTBOUND_ENV_EXACT_KEYS: Final[frozenset[str]] = frozenset(
    {
        "PASSWORD",
        "PASSWD",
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
_OUTBOUND_ENV_SUFFIXES: Final[tuple[str, ...]] = tuple(f"_{k}" for k in _OUTBOUND_ENV_EXACT_KEYS)
_RE_SELF_ENUM_LITERAL: Final[re.Pattern[str]] = re.compile(r'^["\'][A-Z0-9_]+["\']')
_RE_PYTHON_EXPR: Final[re.Pattern[str]] = re.compile(
    r"^[A-Za-z_][A-Za-z0-9_]*+(?:(?:\.[A-Za-z_][A-Za-z0-9_]*+)|(?:\([^\r\n]*\))|(?:\[[^\r\n]*\]))"
)
_RE_PURE_NUMBER: Final[re.Pattern[str]] = re.compile(r"^-?\d+(?:\.\d+)?$")
_RE_UPPER_SNAKE_ALPHA_CONST: Final[re.Pattern[str]] = re.compile(r"^[A-Z]+(?:_[A-Z]+)+$")
_RE_UUID_LIKE: Final[re.Pattern[str]] = re.compile(
    r"^(?:[a-zA-Z]{2,12}[-_])?[0-9a-fA-F]{8}-[0-9a-fA-F]{4}-[0-9a-fA-F]{4}-[0-9a-fA-F]{4}-[0-9a-fA-F]{12}$"
)
_RE_TICKET_KEY_VALUE: Final[re.Pattern[str]] = re.compile(r"^[A-Z][A-Z0-9]{1,9}-[0-9]{1,18}$")
_COMMON_EXEMPT_WORDS: Final[frozenset[str]] = frozenset(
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
_GENERIC_SIGNED_URL_PARAMS: Final[frozenset[str]] = frozenset({"key", "auth"})
_MIN_GENERIC_URL_PARAM_LEN: Final[int] = 16


def _is_exempt_signed_url_param(param_prefix: str, val: str) -> bool:
    """Exempt placeholders, UUIDs, ticket keys, and benign generic key=/auth= URL params."""
    if not val or _is_redacted_placeholder(val) or val.lower() in _COMMON_EXEMPT_WORDS:
        return True
    if _RE_UUID_LIKE.fullmatch(val) or _RE_TICKET_KEY_VALUE.fullmatch(val):
        return True
    param_name = param_prefix[1:-1].lower()
    if param_name in _GENERIC_SIGNED_URL_PARAMS:
        if len(val) < _MIN_GENERIC_URL_PARAM_LEN:
            return True
        has_upper = any(c.isupper() for c in val)
        has_lower = any(c.islower() for c in val)
        has_digit = any(c.isdigit() for c in val)
        has_punct = any(not c.isalnum() for c in val)
        if not ((has_upper and has_lower) or (has_digit and (has_upper or has_lower or has_punct))):
            return True
    return False


_RE_ENV_LINE: Final[re.Pattern[str]] = re.compile(
    r"(?im)^([ \t]*+(?:export[ \t]++)?([A-Z0-9_]++)[ \t]*+=[ \t]*+)([^\r\n]+)$"
)
_RE_ENV_SECRET: Final[re.Pattern[str]] = _RE_ENV_LINE


def _is_sensitive_env_key(key: str) -> bool:
    """Return True if an env assignment key contains any sensitive credential keyword."""
    upper_key = key.upper()
    return any(kw in upper_key for kw in _ENV_SECRET_KEYWORDS)


def _is_outbound_sensitive_env_assignment(key: str, val: str) -> bool:
    """Strict uppercase exact/suffix env-secret filter for outbound_secret_scrubber."""
    is_sensitive_key = (
        key == key.upper()
        and any(c.isalpha() for c in key)
        and (key in _OUTBOUND_ENV_EXACT_KEYS or key.endswith(_OUTBOUND_ENV_SUFFIXES))
    )
    stripped = val.strip()
    if not is_sensitive_key or not stripped:
        return False
    is_quoted = (
        len(stripped) >= 2  # noqa: PLR2004
        and stripped[0] == stripped[-1]
        and stripped[0] in ("'", '"')
    )
    unquoted = stripped[1:-1].strip() if is_quoted else stripped
    if (
        not unquoted
        or unquoted.lower() in _COMMON_EXEMPT_WORDS
        or _RE_PURE_NUMBER.fullmatch(unquoted)
        or _RE_UUID_LIKE.fullmatch(unquoted)
        or _RE_UPPER_SNAKE_ALPHA_CONST.fullmatch(unquoted)
    ):
        return False
    if not is_quoted and "[REDACTED:" not in stripped and _RE_PYTHON_EXPR.match(stripped):
        return False
    m_enum = _RE_SELF_ENUM_LITERAL.match(stripped)
    return not (m_enum is not None and m_enum.group(0)[1:-1] == key)


def _scan_env_secrets(text: str, *, outbound_safe: bool = False) -> list[tuple[int, int]]:
    """Locate (value_start, value_end) spans for sensitive env assignments in O(N) time."""
    if "=" not in text:
        return []
    spans: list[tuple[int, int]] = []
    for match in _RE_ENV_LINE.finditer(text):
        key = match.group(2)
        val = match.group(3)
        if outbound_safe:
            if not _is_outbound_sensitive_env_assignment(key, val):
                continue
        elif not _is_sensitive_env_key(key):
            continue
        if _is_redacted_placeholder(val):
            continue
        spans.append((match.start(3), match.end(3)))
    return spans


def _redact_env_secrets(text: str) -> str:
    """Redact sensitive env assignment values in linear time without backtracking."""
    spans = _scan_env_secrets(text)
    if not spans:
        return text
    pieces: list[str] = []
    last_pos = 0
    for start, end in spans:
        pieces.append(text[last_pos:start])
        pieces.append("[REDACTED:ENV_SECRET]")
        last_pos = end
    pieces.append(text[last_pos:])
    return "".join(pieces)


_RE_DATA_IMAGE_BASE64: Final[re.Pattern[str]] = re.compile(
    r"data:(image/[a-zA-Z0-9+.-]++);base64,([A-Za-z0-9+/=\s]{16,})"
)
_RE_LONE_SURROGATE: Final[re.Pattern[str]] = re.compile(
    f"[{chr(SURROGATE_MIN)}-{chr(SURROGATE_MAX)}]"
)
_EVASION_CLASS: Final[str] = (
    f"{chr(C0_CTRL_MIN)}-{chr(C0_PRE_TAB)}"
    f"{chr(C0_POST_LF)}-{chr(C0_CTRL_MAX)}"
    f"{chr(C1_CTRL_MIN)}-{chr(C1_CTRL_MAX)}"
    f"{chr(SOFT_HYPHEN)}"
    f"{chr(ZW_MIN)}-{chr(ZW_MAX)}"
    f"{chr(BIDI_OVERRIDE_MIN)}-{chr(BIDI_OVERRIDE_MAX)}"
    f"{chr(MATH_INVISIBLE_MIN)}-{chr(MATH_INVISIBLE_MAX)}"
    f"{chr(BIDI_ISOLATE_MIN)}-{chr(BIDI_ISOLATE_MAX)}"
    f"{chr(SURROGATE_MIN)}-{chr(SURROGATE_MAX)}"
    f"{chr(BOM_CHAR)}"
    f"{chr(PLANE_14_TAG_MIN)}-{chr(PLANE_14_TAG_MAX)}"
)
_RE_EVASION_CHAR: Final[re.Pattern[str]] = re.compile(f"[{_EVASION_CLASS}]")

# ANSI building blocks. Every quantifier is possessive and every body class excludes the
# sequence openers/terminators, so each opener is scanned at most up to the next opener
# (linear total work) and the C regex engine replaces per-character Python loops.
# - 7-bit CSI (ESC [) and 8-bit CSI (0x9B): params, intermediates, final byte.
# - OSC (ESC ] or 0x9D): body terminated by BEL, ST (0x9C) or ESC \.
# - Two-byte ESC sequences: ESC followed by '@'-'Z' or '\\'-'_'.
_ANSI_CSI: Final[str] = r"(?:\x1b\[|\x9b)[0-9;?]*+[ -/]*+[@-~]"
_ANSI_OSC_STOPS: Final[str] = r"\x07\x1b\x9b\x9c\x9d"
_ANSI_OSC_OPEN: Final[str] = r"(?:\x1b\]|\x9d)"
_ANSI_OSC_TERM: Final[str] = r"(?:[\x07\x9c]|\x1b\\)"
_ANSI_ESC2: Final[str] = r"\x1b[@-Z\\-_]"

_RE_ANSI_SEQUENCE: Final[re.Pattern[str]] = re.compile(
    rf"\x1b\[[0-9;?]*+[ -/]*+[@-~]"
    rf"|\x9b(?:[0-9;?]*+[ -/]*+[@-~])?"
    rf"|{_ANSI_OSC_OPEN}(?:[^{_ANSI_OSC_STOPS}]*+{_ANSI_OSC_TERM})?"
    rf"|{_ANSI_ESC2}"
)

# Evasion tokenizer: a maximal run of strippable units. A strippable unit is a terminated OSC
# sequence, a complete CSI/two-byte ESC sequence, or a single evasion character (which also
# covers a lone/malformed ANSI opener). OSC is tried first so ``ESC ]`` never degrades to a
# two-byte sequence when a terminator exists. Terminated OSC interiors are located separately.
_RE_OSC_TERMINATED: Final[re.Pattern[str]] = re.compile(
    rf"{_ANSI_OSC_OPEN}(?P<body>[^{_ANSI_OSC_STOPS}]*+){_ANSI_OSC_TERM}"
)
_RE_EVASION_RUN: Final[re.Pattern[str]] = re.compile(
    rf"(?:{_ANSI_OSC_OPEN}[^{_ANSI_OSC_STOPS}]*+{_ANSI_OSC_TERM}"
    rf"|{_ANSI_CSI}|{_ANSI_ESC2}|[{_EVASION_CLASS}])+"
)


def _strip_ansi_escapes(text: str) -> str:
    """Strip 7-bit ESC and 8-bit C1 ANSI CSI/OSC sequences in O(N) time."""
    if "\x1b" not in text and "\x9b" not in text and "\x9d" not in text:
        return text
    return _RE_ANSI_SEQUENCE.sub("", text)


def _strip_evasion_chars_and_osc_bodies(
    text: str,
) -> tuple[str, list[int] | None, list[tuple[int, int]]]:
    """Strip ANSI (7-bit/C1), surrogates, invisible/BiDi/tag, and C0/C1 controls with index map.

    Also records interior ``(start, end)`` spans of terminated OSC payloads so
    scanners inspect embedded OSC titles/links without losing OSC-split reassembly.

    Runs entirely in C-level regex/itertools primitives (no per-character or per-sequence
    Python bytecode), so adversarial 100 KiB inputs stay linear and cheap even when line
    tracing (coverage) is active.
    """
    if not text or _RE_EVASION_CHAR.search(text) is None:
        return text, None, []

    # Dropped spans (s0, e0), (s1, e1), ... => kept runs (0, s0), (e0, s1), ..., (eN, len).
    bounds = [
        0,
        *chain.from_iterable(map(re.Match.span, _RE_EVASION_RUN.finditer(text))),
        len(text),
    ]
    kept_starts = bounds[0::2]
    kept_ends = bounds[1::2]
    cleaned = "".join(map(text.__getitem__, map(slice, kept_starts, kept_ends)))
    orig_indices = list(chain.from_iterable(map(range, kept_starts, kept_ends)))

    osc_bodies: list[tuple[int, int]] = []
    if "\x9d" in text or "\x1b]" in text:
        osc_bodies = [
            match.span("body")
            for match in _RE_OSC_TERMINATED.finditer(text)
            if match.end("body") > match.start("body")
        ]
    return cleaned, orig_indices, osc_bodies


def _strip_evasion_chars_with_map(text: str) -> tuple[str, list[int] | None]:
    """Strip ANSI (7-bit/C1), surrogates, invisible/BiDi/tag, and C0/C1 controls with index map.

    Returns ``(text, None)`` on the fast path when no evasion characters exist.
    """
    cleaned, orig_indices, _ = _strip_evasion_chars_and_osc_bodies(text)
    return cleaned, orig_indices


def _strip_evasion_chars(text: str) -> str:
    """Strip ANSI (7-bit/C1), surrogates, invisible/BiDi/tag, and C0/C1 controls."""
    cleaned, _ = _strip_evasion_chars_with_map(text)
    return cleaned


_DEFAULT_MAX_SCRUB_DEPTH: Final[int] = 64
_REDACTED_MAX_DEPTH: Final[str] = "[REDACTED:MAX_DEPTH_EXCEEDED]"
_REDACTED_CYCLE: Final[str] = "[REDACTED:CYCLE]"


def _container_has_lone_surrogates(
    value: dict[Any, Any] | list[Any] | tuple[Any, ...],
    max_depth: int,
    depth: int,
    seen: set[int] | None,
) -> bool:
    if depth >= max_depth:
        return True
    active_seen = seen if seen is not None else set()
    obj_id = id(value)
    if obj_id in active_seen:
        return False
    active_seen.add(obj_id)
    try:
        if isinstance(value, dict):
            return any(
                contains_lone_surrogates(
                    k, max_depth=max_depth, _depth=depth + 1, _seen=active_seen
                )
                or contains_lone_surrogates(
                    v, max_depth=max_depth, _depth=depth + 1, _seen=active_seen
                )
                for k, v in value.items()
            )
        return any(
            contains_lone_surrogates(item, max_depth=max_depth, _depth=depth + 1, _seen=active_seen)
            for item in value
        )
    finally:
        active_seen.discard(obj_id)


def contains_lone_surrogates(
    value: Any,  # noqa: ANN401
    *,
    max_depth: int = _DEFAULT_MAX_SCRUB_DEPTH,
    _depth: int = 0,
    _seen: set[int] | None = None,
) -> bool:
    """Return True if value contains lone surrogates, failing closed at max_depth."""
    if isinstance(value, str):
        return bool(_RE_LONE_SURROGATE.search(value))
    if isinstance(value, (dict, list, tuple)):
        return _container_has_lone_surrogates(value, max_depth, _depth, _seen)
    return False


def _image_metadata_from_base64(
    b64_data: str,
    *,
    mime_type: str = "image/png",
    path: str | None = None,
    width: int | None = None,
    height: int | None = None,
) -> dict[str, Any]:
    """Build safe metadata summary from a base64 image payload without storing raw pixels."""
    compact = "".join(b64_data.split())
    try:
        raw = base64.b64decode(compact, validate=False)
    except Exception:  # noqa: BLE001
        raw = compact.encode("ascii", errors="ignore")
    digest = hashlib.sha256(raw).hexdigest()
    meta: dict[str, Any] = {
        "mime_type": mime_type,
        "bytes": len(raw),
        "sha256": digest,
    }
    if path is not None:
        meta["path"] = path
    if width is not None:
        meta["width"] = width
    if height is not None:
        meta["height"] = height
    return meta


_MIN_EXTRA_SECRET_LEN: Final[int] = 6


def scrub_transcript_text(
    text: str,
    *,
    extra_secrets: Sequence[str] = (),
) -> str:
    """Scrub secrets, nonces, control chars, ANSI/BiDi sequences, and data-URL blobs from text."""
    if not text:
        return text

    # Strip ANSI (7-bit/C1), surrogates, zero-width, BiDi, Plane-14 tags, and C0/C1 controls
    cleaned = _strip_evasion_chars(text)

    # Redact caller-supplied ephemeral tokens and verdict nonces
    for secret in extra_secrets:
        if secret and len(secret) >= _MIN_EXTRA_SECRET_LEN:
            cleaned = cleaned.replace(secret, "[REDACTED:TRANSCRIPT_SECRET]")

    # Replace inline data:image/*;base64,... blobs with safe metadata summary
    def _replace_data_url(match: re.Match[str]) -> str:
        mime = match.group(1)
        b64_body = match.group(2)
        meta = _image_metadata_from_base64(b64_body, mime_type=mime)
        return (
            f"[REDACTED:IMAGE_BASE64 mime_type={meta['mime_type']} "
            f"bytes={meta['bytes']} sha256={meta['sha256']}]"
        )

    cleaned = _RE_DATA_IMAGE_BASE64.sub(_replace_data_url, cleaned)

    # Run core outbound secret scrubber (PEM, kb_*, shr_*, API keys, Bearer, Basic, JWT,
    # DSN passwords, Cookie headers/KV, signed URL secrets, and prefixed env secrets)
    cleaned = outbound_secret_scrubber(cleaned).text

    # Defense-in-depth pass for Basic auth headers, cookies, signed URLs, and env secrets
    cleaned = _RE_BASIC_AUTH.sub(
        lambda m: (
            f"{m.group(1)}{m.group(2)}[REDACTED:BASIC_AUTH]"
            if _is_likely_basic_auth_credential(m.string, m)
            else m.group(0)
        ),
        cleaned,
    )
    cleaned = _RE_COOKIE_HEADER.sub(r"\1[REDACTED:COOKIE]", cleaned)
    cleaned = _RE_COOKIE_KV.sub(r"\1=[REDACTED:COOKIE]", cleaned)
    cleaned = _RE_SIGNED_URL_SECRET.sub(_replace_signed_url_secret, cleaned)
    return _redact_env_secrets(cleaned)


def _decode_secret_arg(val: str | bytes | bytearray | None) -> str | None:
    if val is None or len(val) == 0:
        return None
    if isinstance(val, (bytes, bytearray)):
        return bytes(val).decode("utf-8", errors="ignore")
    return val


def scrub_transcript_payload(
    payload: Any,  # noqa: ANN401
    *,
    ephemeral_token: str | bytes | bytearray | None = None,
    verdict_nonce: str | None = None,
    extra_secrets: Sequence[str] = (),
    max_depth: int = _DEFAULT_MAX_SCRUB_DEPTH,
) -> Any:  # noqa: ANN401
    """Recursively scrub dict/list/tuple/str transcript payloads before DB persistence."""
    secrets_list: list[str] = [s for s in extra_secrets if s]
    tok = _decode_secret_arg(ephemeral_token)
    if tok:
        secrets_list.append(tok)
    if verdict_nonce:
        secrets_list.append(verdict_nonce)

    return _scrub_recursive(
        payload,
        tuple(secrets_list),
        depth=0,
        max_depth=max_depth,
        seen=set(),
    )


_IMAGE_BLOB_KEYS: Final[frozenset[str]] = frozenset(
    {"data_base64", "image_base64", "base64", "data_url"}
)


def _scrub_image_payload_dict(  # noqa: PLR0913
    value: dict[Any, Any],
    b64_data: str,
    raw_mime: str,
    extra_secrets: tuple[str, ...],
    *,
    depth: int,
    max_depth: int,
    seen: set[int],
) -> dict[str, Any]:
    """Scrub image payload keys, path, and mime metadata before replacing raw base64 pixels."""
    mime = scrub_transcript_text(raw_mime, extra_secrets=extra_secrets)
    raw_path_val = value.get("path")
    if raw_path_val is None:
        path: str | None = None
    elif isinstance(raw_path_val, bytes):
        path = scrub_transcript_text(
            raw_path_val.decode("utf-8", errors="replace"),
            extra_secrets=extra_secrets,
        )
    else:
        path = scrub_transcript_text(str(raw_path_val), extra_secrets=extra_secrets)

    raw_width = value.get("width")
    raw_height = value.get("height")
    width = raw_width if isinstance(raw_width, int) and not isinstance(raw_width, bool) else None
    height = (
        raw_height if isinstance(raw_height, int) and not isinstance(raw_height, bool) else None
    )

    meta = _image_metadata_from_base64(
        b64_data,
        mime_type=mime,
        path=path,
        width=width,
        height=height,
    )
    cleaned_dict: dict[str, Any] = {
        scrub_transcript_text(str(k), extra_secrets=extra_secrets): _scrub_recursive(
            v,
            extra_secrets,
            depth=depth,
            max_depth=max_depth,
            seen=seen,
        )
        for k, v in value.items()
        if k not in _IMAGE_BLOB_KEYS
    }
    if isinstance(raw_width, bool):
        cleaned_dict.pop("width", None)
    if isinstance(raw_height, bool):
        cleaned_dict.pop("height", None)
    cleaned_dict.update(meta)
    return cleaned_dict


def _scrub_dict(
    value: dict[Any, Any],
    extra_secrets: tuple[str, ...],
    *,
    depth: int,
    max_depth: int,
    seen: set[int],
) -> dict[str, Any]:
    """Scrub a dictionary, converting embedded base64 image payloads to metadata."""
    b64_key = next(
        (k for k in ("data_base64", "image_base64", "base64") if isinstance(value.get(k), str)),
        None,
    )
    if b64_key is not None:
        raw_mime = str(value.get("mime_type") or value.get("media_type") or "image/png")
        return _scrub_image_payload_dict(
            value,
            value[b64_key],
            raw_mime,
            extra_secrets,
            depth=depth,
            max_depth=max_depth,
            seen=seen,
        )

    data_url = value.get("data_url")
    if isinstance(data_url, str) and data_url.startswith("data:image/"):
        match = _RE_DATA_IMAGE_BASE64.search(data_url)
        if match:
            return _scrub_image_payload_dict(
                value,
                match.group(2),
                match.group(1),
                extra_secrets,
                depth=depth,
                max_depth=max_depth,
                seen=seen,
            )

    return {
        scrub_transcript_text(str(k), extra_secrets=extra_secrets): _scrub_recursive(
            v,
            extra_secrets,
            depth=depth,
            max_depth=max_depth,
            seen=seen,
        )
        for k, v in value.items()
    }


def _scrub_recursive(  # noqa: PLR0911
    value: Any,  # noqa: ANN401
    extra_secrets: tuple[str, ...],
    *,
    depth: int = 0,
    max_depth: int = _DEFAULT_MAX_SCRUB_DEPTH,
    seen: set[int] | None = None,
) -> Any:  # noqa: ANN401
    if value is None or isinstance(value, (bool, int, float)):
        return value
    if depth >= max_depth:
        return _REDACTED_MAX_DEPTH
    if isinstance(value, str):
        return scrub_transcript_text(value, extra_secrets=extra_secrets)
    if isinstance(value, bytes):
        return scrub_transcript_text(
            value.decode("utf-8", errors="replace"), extra_secrets=extra_secrets
        )
    if isinstance(value, (tuple, list, dict)):
        active_seen = seen if seen is not None else set()
        obj_id = id(value)
        if obj_id in active_seen:
            return _REDACTED_CYCLE
        active_seen.add(obj_id)
        try:
            if isinstance(value, (tuple, list)):
                return [
                    _scrub_recursive(
                        item,
                        extra_secrets,
                        depth=depth + 1,
                        max_depth=max_depth,
                        seen=active_seen,
                    )
                    for item in value
                ]
            return _scrub_dict(
                value,
                extra_secrets,
                depth=depth + 1,
                max_depth=max_depth,
                seen=active_seen,
            )
        finally:
            active_seen.discard(obj_id)
    return scrub_transcript_text(str(value), extra_secrets=extra_secrets)
