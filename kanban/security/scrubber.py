"""Outbound secret scrubber for credential redaction in outbound payloads.

Scans untrusted text strings to detect and redact API keys, GitHub tokens,
AWS credentials, PEM private keys, HTTP Bearer tokens, JWTs, and platform
keys before they leave process boundaries (e.g. to LLM APIs or agent pipes).
"""

from __future__ import annotations

import base64
import hashlib
import re
from dataclasses import dataclass
from enum import StrEnum
from typing import TYPE_CHECKING, Any, Final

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
    r"""((?:[^/\s"',;}\])]|/(?!/))+)@"""
    r"""((?:localhost|[a-zA-Z0-9_-]+(?:\.[a-zA-Z0-9_-]+)*|\d{1,3}(?:\.\d{1,3}){3})"""
    r"""(?::\d+)?(?![a-zA-Z0-9_.@-]|://)(?:/[^\s"',;}\])]*)?)"""
)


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


def outbound_secret_scrubber(text: str) -> ScrubResult:  # noqa: C901, PLR0912  # Multi-secret detector branches
    """Scrub sensitive credentials from outbound text payloads.

    Detects API keys, GitHub tokens, AWS keys, PEM private key blocks,
    Bearer authorization tokens, JWTs, and Kanban platform keys. Redacts
    matched spans using non-overlapping left-to-right span resolution where
    longest-span wins on ties.

    Returns:
        ScrubResult containing the sanitized text, a redacted boolean flag,
        the count of redacted secrets, and a tuple of ScrubFinding instances.

    """
    if not text:
        return ScrubResult(text=text, redacted=False, count=0, findings=())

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

    # Rule 6: HTTP Bearer Authorization Tokens
    if "bearer" in text.lower():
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

    # Rule 7: Standalone 3-Segment JWTs
    if "eyJ" in text:
        candidates.extend(
            (match.start(), match.end(), SecretKind.JWT, "[REDACTED:JWT]", 7)
            for match in _RE_JWT.finditer(text)
        )

    # Rule 8: Connection URI Credentials
    if "://" in text and "@" in text:
        candidates.extend(
            (
                match.start(2),
                match.end(2),
                SecretKind.CONNECTION_URI,
                "[REDACTED:CONNECTION_URI]",
                8,
            )
            for match in _RE_CONNECTION_URI_PASSWORD.finditer(text)
            if not match.group(2).startswith("[REDACTED:")
        )

    if not candidates:
        return ScrubResult(text=text, redacted=False, count=0, findings=())

    # Non-overlapping left-to-right span resolution:
    # Sort primarily by start ascending, then span length descending (longest wins),
    # then rule priority ascending.
    candidates.sort(key=lambda c: (c[0], -(c[1] - c[0]), c[4]))

    resolved_findings: list[ScrubFinding] = []
    last_end = 0
    for start, end, kind, placeholder, _ in candidates:
        if start >= last_end:
            resolved_findings.append(
                ScrubFinding(kind=kind, start=start, end=end, placeholder=placeholder)
            )
            last_end = end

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
    r"(?i)\b(Basic)(\s+)[A-Za-z0-9+/=]{8,1024}(?![A-Za-z0-9+/=])"
)
_RE_COOKIE_HEADER: Final[re.Pattern[str]] = re.compile(
    r"(?im)^(\s*(?:Set-Cookie|Cookie)\s*:\s*)(.+)$"
)
_RE_COOKIE_KV: Final[re.Pattern[str]] = re.compile(
    r"(?i)\b(__Host-[A-Za-z0-9_.-]+|session(?:_id)?|csrftoken|auth_token)=([^;\s\"']{8,512})"
)
_RE_SIGNED_URL_SECRET: Final[re.Pattern[str]] = re.compile(
    r"(?i)([?&](?:X-Amz-Signature|X-Amz-Security-Token|X-Amz-Credential|"
    r"X-Goog-Signature|sig|signature|token|access_token|secret|api_key|apikey|"
    r"key|password|passwd|auth)=)([^&#\s\"'`<>]+)"
)


def _replace_signed_url_secret(match: re.Match[str]) -> str:
    """Redact signed URL secret value while peeling trailing unmatched delimiters."""
    prefix = match.group(1)
    val = match.group(2)
    trailing_chars: list[str] = []
    while len(val) > 1:
        last = val[-1]
        if (
            last in ".,;:"
            or (last == ")" and val.count(")") > val.count("("))
            or (last == "]" and val.count("]") > val.count("["))
        ):
            trailing_chars.append(last)
            val = val[:-1]
        else:
            break
    trailing = "".join(reversed(trailing_chars))
    return f"{prefix}[REDACTED:SIGNED_URL_SECRET]{trailing}"


_RE_ENV_SECRET: Final[re.Pattern[str]] = re.compile(
    r"(?im)^(\s*(?:export\s+)?[A-Z0-9_]*(?:SECRET|TOKEN|PASSWORD|PASSWD|PWD|"
    r"API_KEY|APIKEY|PRIVATE_KEY|ACCESS_KEY|AUTH_KEY|CLIENT_SECRET|"
    r"DATABASE_URL|DB_URL|REDIS_URL|VALKEY_URL|SIGNING_KEY|ENCRYPTION_KEY|"
    r"WEBHOOK_SECRET|OAUTH_SECRET|JWT_SECRET)[A-Z0-9_]*\s*=\s*)(.+)$"
)
_RE_DATA_IMAGE_BASE64: Final[re.Pattern[str]] = re.compile(
    r"data:(image/[a-zA-Z0-9+.-]+);base64,([A-Za-z0-9+/=\s]{16,})"
)
_RE_BIDI_OVERRIDE: Final[re.Pattern[str]] = re.compile(r"[\u200e\u200f\u202a-\u202e\u2066-\u2069]")
_RE_LONE_SURROGATE: Final[re.Pattern[str]] = re.compile(r"[\ud800-\udfff]")


def _consume_ansi_csi(text: str, esc: int, n: int) -> int | None:
    """Return end index after a CSI sequence starting at esc, or None if malformed."""
    j = esc + 2
    while j < n and text[j] in "0123456789;?":
        j += 1
    while j < n and " " <= text[j] <= "/":
        j += 1
    if j < n and "@" <= text[j] <= "~":
        return j + 1
    return None


def _consume_ansi_osc(text: str, esc: int, n: int) -> int:
    """Return end index after an OSC sequence starting at esc (falling back to 2-byte ESC])."""
    next_esc = text.find("\x1b", esc + 2)
    limit = next_esc if next_esc != -1 else n
    bel = text.find("\x07", esc + 2, limit)
    if bel != -1:
        return bel + 1
    if next_esc != -1 and next_esc + 1 < n and text[next_esc + 1] == "\\":
        return next_esc + 2
    # Match 2-byte ESC ']' fallback behavior when OSC is unterminated
    return esc + 2


def _strip_ansi_escapes(text: str) -> str:
    """Strip ANSI CSI, OSC, and 2-byte ESC sequences in O(N) time without regex backtracking."""
    if "\x1b" not in text:
        return text
    out: list[str] = []
    pos = 0
    n = len(text)
    while pos < n:
        esc = text.find("\x1b", pos)
        if esc == -1:
            out.append(text[pos:])
            break
        if esc > pos:
            out.append(text[pos:esc])
        if esc + 1 >= n:
            out.append("\x1b")
            break
        nxt = text[esc + 1]
        if nxt == "[":
            csi_end = _consume_ansi_csi(text, esc, n)
            if csi_end is not None:
                pos = csi_end
                continue
            out.append("\x1b")
            pos = esc + 1
        elif nxt == "]":
            pos = _consume_ansi_osc(text, esc, n)
        elif ("@" <= nxt <= "Z") or ("\\" <= nxt <= "_"):
            pos = esc + 2
        else:
            out.append("\x1b")
            pos = esc + 1
    return "".join(out)


def contains_lone_surrogates(value: Any) -> bool:  # noqa: ANN401
    """Return True if value recursively contains any UTF-16 lone surrogate code point."""
    if isinstance(value, str):
        return bool(_RE_LONE_SURROGATE.search(value))
    if isinstance(value, dict):
        return any(
            contains_lone_surrogates(k) or contains_lone_surrogates(v) for k, v in value.items()
        )
    if isinstance(value, (list, tuple)):
        return any(contains_lone_surrogates(item) for item in value)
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

    # Strip NUL bytes, lone UTF-16 surrogates, ANSI escapes, and BiDi overrides
    cleaned = text.replace("\x00", "")
    cleaned = _RE_LONE_SURROGATE.sub("", cleaned)
    cleaned = _strip_ansi_escapes(cleaned)
    cleaned = _RE_BIDI_OVERRIDE.sub("", cleaned)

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

    # Run core outbound secret scrubber (PEM, kb_*, API keys, Bearer, JWT, DSN passwords)
    cleaned = outbound_secret_scrubber(cleaned).text

    # Redact Basic auth headers, cookies, signed URL query secrets, and .env secrets
    cleaned = _RE_BASIC_AUTH.sub(r"\1 [REDACTED:BASIC_AUTH]", cleaned)
    cleaned = _RE_COOKIE_HEADER.sub(r"\1[REDACTED:COOKIE]", cleaned)
    cleaned = _RE_COOKIE_KV.sub(r"\1=[REDACTED:COOKIE]", cleaned)
    cleaned = _RE_SIGNED_URL_SECRET.sub(_replace_signed_url_secret, cleaned)
    return _RE_ENV_SECRET.sub(r"\1[REDACTED:ENV_SECRET]", cleaned)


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
) -> Any:  # noqa: ANN401
    """Recursively scrub dict/list/tuple/str transcript payloads before DB persistence."""
    secrets_list: list[str] = [s for s in extra_secrets if s]
    tok = _decode_secret_arg(ephemeral_token)
    if tok:
        secrets_list.append(tok)
    if verdict_nonce:
        secrets_list.append(verdict_nonce)

    return _scrub_recursive(payload, tuple(secrets_list))


_IMAGE_BLOB_KEYS: Final[frozenset[str]] = frozenset(
    {"data_base64", "image_base64", "base64", "data_url"}
)


def _scrub_image_payload_dict(
    value: dict[Any, Any],
    b64_data: str,
    raw_mime: str,
    extra_secrets: tuple[str, ...],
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
        _scrub_recursive(str(k), extra_secrets): _scrub_recursive(v, extra_secrets)
        for k, v in value.items()
        if k not in _IMAGE_BLOB_KEYS
    }
    if isinstance(raw_width, bool):
        cleaned_dict.pop("width", None)
    if isinstance(raw_height, bool):
        cleaned_dict.pop("height", None)
    cleaned_dict.update(meta)
    return cleaned_dict


def _scrub_recursive(value: Any, extra_secrets: tuple[str, ...]) -> Any:  # noqa: ANN401, PLR0911
    if value is None or isinstance(value, (bool, int, float)):
        return value
    if isinstance(value, str):
        return scrub_transcript_text(value, extra_secrets=extra_secrets)
    if isinstance(value, bytes):
        return scrub_transcript_text(
            value.decode("utf-8", errors="replace"), extra_secrets=extra_secrets
        )
    if isinstance(value, tuple):
        return [_scrub_recursive(item, extra_secrets) for item in value]
    if isinstance(value, list):
        return [_scrub_recursive(item, extra_secrets) for item in value]
    if isinstance(value, dict):
        # Detect image/base64 blob payloads (e.g. repo_view_image results) and replace with metadata
        b64_key = next(
            (k for k in ("data_base64", "image_base64", "base64") if isinstance(value.get(k), str)),
            None,
        )
        if b64_key is not None:
            raw_mime = str(value.get("mime_type") or value.get("media_type") or "image/png")
            return _scrub_image_payload_dict(value, value[b64_key], raw_mime, extra_secrets)

        data_url = value.get("data_url")
        if isinstance(data_url, str) and data_url.startswith("data:image/"):
            match = _RE_DATA_IMAGE_BASE64.search(data_url)
            if match:
                return _scrub_image_payload_dict(
                    value, match.group(2), match.group(1), extra_secrets
                )

        return {
            _scrub_recursive(str(k), extra_secrets): _scrub_recursive(v, extra_secrets)
            for k, v in value.items()
        }
    return scrub_transcript_text(str(value), extra_secrets=extra_secrets)
