# Copyright 2026 Kanban Platform Contributors
# Apache-2.0 License. See LICENSE for details.
"""Serialized overnight drainer for [DONE]/[done] tickets staged in Cancelled.

This stdlib-only CLI drains Cancelled tickets containing a queue prefix
(default: ``[DONE]`` or ``[done]``) strictly one at a time against the local
``agency-reality-checker-done-gate`` via the Kanban MCP HTTP JSON-RPC endpoint.
"""

from __future__ import annotations

import argparse
import errno
import http.client
import json
import os
import re
import secrets
import stat
import sys
import time
import unicodedata
import urllib.error
import urllib.parse
import urllib.request
from dataclasses import dataclass, field
from pathlib import Path
from typing import TYPE_CHECKING, Any, Final, override

if TYPE_CHECKING:
    from collections.abc import Callable, Sequence

__all__ = [
    "CANONICAL_RC_H2_HEADERS",
    "DEFAULT_BASE_URL",
    "DEFAULT_MAX_RETRIES",
    "DEFAULT_POLL_SECONDS",
    "DEFAULT_PREFIXES",
    "DEFAULT_PROJECT",
    "DEFAULT_QA_ROOT",
    "DEFAULT_STATE_FILE",
    "DEFAULT_TOKEN_ENV",
    "MCP_PROTOCOL_VERSION",
    "ConfigValidationError",
    "CorruptStateError",
    "DrainConfig",
    "DrainPlanItem",
    "DrainQueueError",
    "DrainSummary",
    "McpHttpClient",
    "McpToolError",
    "McpTransportError",
    "NoRedirectHandler",
    "build_argument_parser",
    "discover_qa_artifacts",
    "drain_queue",
    "extract_sequence_number",
    "has_reality_checker_report",
    "is_valid_rc_report_body",
    "load_state_file",
    "main",
    "parse_inline_safe_yaml",
    "parse_ready_rc_report",
    "redact_secrets",
    "save_state_file_atomic",
    "strip_leading_prefix",
    "validate_base_url",
    "validate_bearer_token",
    "validate_limit",
    "validate_max_retries",
    "validate_poll_seconds",
    "validate_prefixes",
    "validate_project",
    "validate_qa_root",
    "validate_state_file_path",
    "validate_token_env",
]

DEFAULT_BASE_URL: Final[str] = "http://127.0.0.1:8080/mcp/agent"
DEFAULT_PROJECT: Final[str] = "KAN"
DEFAULT_PREFIXES: Final[tuple[str, ...]] = ("[DONE]", "[done]")
DEFAULT_MAX_RETRIES: Final[int] = 3
DEFAULT_STATE_FILE: Final[str] = ".local/gate-queue-state.json"
DEFAULT_TOKEN_ENV: Final[str] = "KANBAN_MCP_TOKEN"  # noqa: S105 - env var name, not a secret
DEFAULT_POLL_SECONDS: Final[int] = 30
DEFAULT_QA_ROOT: Final[str] = "docs/qa"
MCP_PROTOCOL_VERSION: Final[str] = "2025-06-18"
CLIENT_NAME: Final[str] = "drain-cancelled-gate-queue"
CLIENT_VERSION: Final[str] = "1.0"

MIN_POLL_SECONDS: Final[int] = 5
MAX_POLL_SECONDS: Final[int] = 300
HTTP_TIMEOUT_SECONDS: Final[float] = 60.0
MAX_RESPONSE_BYTES: Final[int] = 4 * 1024 * 1024
MAX_STATE_FILE_BYTES: Final[int] = 4 * 1024 * 1024
MAX_PROOF_READ_BYTES: Final[int] = 512 * 1024
MAX_RC_REPORT_BYTES: Final[int] = 65536
MAX_CI_RUN_URL_LEN: Final[int] = 2048
MAX_HTTP_RETRIES: Final[int] = 5
BACKOFF_BASE_SECONDS: Final[float] = 1.0
BACKOFF_CAP_SECONDS: Final[float] = 30.0
MAX_RETRY_AFTER_SECONDS: Final[float] = 60.0
MAX_ARTIFACTS: Final[int] = 50
MAX_SESSION_ID_LEN: Final[int] = 1024
SEARCH_PAGE_LIMIT: Final[int] = 50
MAX_SEARCH_PAGES: Final[int] = 100
STATE_FILE_MODE: Final[int] = 0o600
STATE_DIR_MODE: Final[int] = 0o700
HTTP_NOT_FOUND: Final[int] = 404
RETRYABLE_HTTP_CODES: Final[frozenset[int]] = frozenset({429, 503})
LOOPBACK_HOSTS: Final[frozenset[str]] = frozenset({"127.0.0.1", "localhost", "::1"})
PASSING_RC_GRADES: Final[frozenset[str]] = frozenset({"A", "A+", "A-"})
CANONICAL_RC_H1_TEXT: Final[str] = "Integration Agent Reality-Based Report"
CANONICAL_RC_H2_HEADERS: Final[tuple[str, ...]] = (
    "Reality Check Validation",
    "Complete System Evidence",
    "Integration Testing Results",
    "Comprehensive Issue Assessment",
    "Realistic Quality Certification",
    "Deployment Readiness Assessment",
)

_ASCII_SPACE: Final[int] = 0x20
_ASCII_DEL: Final[int] = 0x7F
_C1_CTRL_MAX: Final[int] = 0x9F
_SURROGATE_MIN: Final[int] = 0xD800
_SURROGATE_MAX: Final[int] = 0xDFFF
_UNICODE_LINE_SEPS: Final[frozenset[int]] = frozenset({0x2028, 0x2029})
_SEQ_NO_SORT_FALLBACK: Final[int] = 10**18
_KEY_SEQ_RE: Final[re.Pattern[str]] = re.compile(r"\A[A-Z][A-Z0-9]{1,9}-([0-9]{1,18})\Z")
_PROJECT_RE: Final[re.Pattern[str]] = re.compile(r"\A[A-Z][A-Z0-9]{1,9}\Z")
_ENV_NAME_RE: Final[re.Pattern[str]] = re.compile(r"\A[A-Za-z_][A-Za-z0-9_]{0,127}\Z")
_ARTIFACT_NAME_RE: Final[re.Pattern[str]] = re.compile(r"\A[A-Za-z0-9._/-]{1,200}\Z")
_CI_URL_RE: Final[re.Pattern[str]] = re.compile(r"\Ahttps://[A-Za-z0-9\-._~:/?#$!&*+,;=]{1,2040}\Z")
_CI_URL_SCAN_RE: Final[re.Pattern[str]] = re.compile(r"https://[^\s<>\"'`()\[\]|]+")
_CI_RUN_PATH_RE: Final[re.Pattern[str]] = re.compile(
    r"(?i)(?:/actions/runs/|/runs/|/jobs/|/builds/|/pipelines/|/checks/|/workflow)"
)
_RC_CONTRADICTION_RE: Final[re.Pattern[str]] = re.compile(
    r"(?i)\b(?:"
    r"NEEDS[\s_-]*WORK"
    r"|NOT[\s_-]*READY"
    r"|NOT[\s_-]*APPROVED"
    r"|FAIL(?:ED|URES?|ING)?(?!(?:-(?:closed|safe)(?![A-Za-z0-9_-])))"
    r"|ERROR(?:S)?"
    r"|BROKEN"
    r"|VETO(?:ED)?"
    r"|DENIED"
    r"|UNVERIFIED"
    r"|INCOMPLETE"
    r"|REJECT(?:ED|ING)?"
    r"|HOLD"
    r"|BLOCK(?:ED|ING)"
    r")\b"
)
_BENIGN_ZERO_METRIC_RE: Final[re.Pattern[str]] = re.compile(
    r"(?im)(?<!\bnot )(?<!\bnever )\b(?:no|zero|0)[ \t]+(?:blocking|errors?|failures?)\b"
)
_PROOF_GRADE_RE: Final[re.Pattern[str]] = re.compile(
    r"(?:(?i:grade|overall\s+quality\s+rating|rating)\*{0,2}\s*[:=]\s*\*{0,2}\s*"
    r"([A-F][+-]?)(?![A-Za-z0-9+-])"
    r"|^\s*[-*]?\s*\*{0,2}(?i:grade)\*{0,2}\s+([A-F][+-]?)(?![A-Za-z0-9+-]))",
    re.MULTILINE,
)
_EXTENDED_GRADE_RE: Final[re.Pattern[str]] = re.compile(
    r"(?:(?i:grade|overall[ \t]+quality[ \t]+rating|rating)"
    r"[\*_`]*[ \t]*(?:[:=]|\|)[\*_`\[\( \t]*([A-F][+-]?)(?![A-Za-z0-9+-])"
    r"|^[ \t]*(?:[-*][ \t]+)?[\*_`]*(?i:grade)[\*_`]*[ \t]+"
    r"(?:[\*_`\[\(]+[ \t]*)?([A-F][+-]?)(?![A-Za-z0-9+-]))",
    re.MULTILINE,
)
_STRUCTURED_READY_RE: Final[re.Pattern[str]] = re.compile(
    r"(?m)(?:^[ \t]*(?:[-*][ \t]+)?\*{0,2}"
    r"(?i:verdict|production[ \t]+readiness|deployment[ \t]+status|status)"
    r"\*{0,2}[ \t]*[:=][ \t]*\*{0,2}READY\*{0,2}[.!]*[ \t]*$"
    r"|^[ \t]*(?:[-*][ \t]+)?\*{0,2}READY\*{0,2}[.!]*[ \t]*$)"
)
_INT_RE: Final[re.Pattern[str]] = re.compile(r"\A-?(?:0|[1-9][0-9]*)\Z")
_FLOAT_RE: Final[re.Pattern[str]] = re.compile(r"\A-?(?:0|[1-9][0-9]*)\.[0-9]+\Z")
_PROOF_SCAN_ORDER: Final[tuple[str, ...]] = (
    "build-check.txt",
    "unit-test-results.txt",
    "message-to-reality-checker.md",
    "reality-checker-report.md",
)
_VALID_STATE_STATUSES: Final[frozenset[str]] = frozenset(
    {"done", "bounced", "skipped", "in_progress"}
)
_REJECTED_GATE_STATES: Final[frozenset[str]] = frozenset(
    {
        "reject",
        "rejected",
        "fail",
        "failed",
        "needs_work",
        "needs work",
        "cancelled",
        "timeout",
        "timed_out",
        "error",
        "block",
        "blocked",
        "hold",
    }
)
_PASSING_GATE_VERDICTS: Final[frozenset[str]] = frozenset({"approve", "approved", "ready", "pass"})
_MAX_PENDING_POLLS: Final[int] = 2880
_MAX_YAML_DEPTH: Final[int] = 32
_SYS_RANDOM: Final[secrets.SystemRandom] = secrets.SystemRandom()


class DrainQueueError(Exception):
    """Base error for the Cancelled gate-queue drainer."""


class ConfigValidationError(DrainQueueError, ValueError):
    """Raised when CLI flags, tokens, paths, or URLs fail security validation."""


class CorruptStateError(DrainQueueError):
    """Raised when the persisted state file is corrupt or fails schema checks."""


class McpTransportError(DrainQueueError):
    """Raised when the MCP HTTP transport fails or returns invalid framing."""


class McpToolError(DrainQueueError):
    """Raised when an MCP JSON-RPC tool call returns an error response."""


@dataclass(frozen=True, slots=True)
class DrainConfig:
    """Validated runtime configuration for a drain pass."""

    project: str
    prefixes: tuple[str, ...]
    dry_run: bool
    max_retries: int
    state_path: Path
    poll_seconds: int
    limit: int | None
    qa_root: Path
    allow_missing_rc_report: bool


@dataclass(frozen=True, slots=True)
class DrainPlanItem:
    """Single candidate ticket in the ordered drain plan."""

    key: str
    sequence: int
    summary: str
    stripped_summary: str
    has_rc_report: bool
    action: str
    reason: str = ""


@dataclass(slots=True)
class DrainSummary:
    """Aggregate result of a dry-run or live drain pass."""

    mode: str
    project: str
    total_candidates: int = 0
    done: int = 0
    bounced: int = 0
    skipped: int = 0
    plan: list[DrainPlanItem] = field(default_factory=list)


def redact_secrets(text: str, token: str | None) -> str:
    """Redact any occurrence of the bearer token from text."""
    if not token:
        return text
    return text.replace(token, "[REDACTED]")


def _is_forbidden_control_code(code: int) -> bool:
    """Return True for ASCII controls, DEL, C1 controls (0x80..0x9F), or Unicode line breaks."""
    return code < _ASCII_SPACE or (_ASCII_DEL <= code <= _C1_CTRL_MAX) or code in _UNICODE_LINE_SEPS


def _has_surrogates(text: str) -> bool:
    """Return True if text contains any UTF-16 lone surrogate code point."""
    return any(_SURROGATE_MIN <= ord(ch) <= _SURROGATE_MAX for ch in text)


def _validate_clean_text(raw: str, *, label: str) -> str:
    """Reject empty strings, ASCII/C1 control characters, and UTF-16 surrogates."""
    if not raw or not raw.strip():
        msg = f"Empty value supplied for {label}"
        raise ConfigValidationError(msg)
    for ch in raw:
        code = ord(ch)
        if _SURROGATE_MIN <= code <= _SURROGATE_MAX:
            msg = f"UTF-16 surrogate character rejected in {label}"
            raise ConfigValidationError(msg)
        if _is_forbidden_control_code(code):
            msg = f"Control character rejected in {label}"
            raise ConfigValidationError(msg)
    return raw


def validate_bearer_token(raw_token: str) -> str:
    """Validate HTTP bearer token without echoing secret material on error."""
    if not raw_token:
        msg = "Missing or empty bearer token"
        raise ConfigValidationError(msg)
    for ch in raw_token:
        code = ord(ch)
        if _SURROGATE_MIN <= code <= _SURROGATE_MAX:
            msg = "Invalid bearer token: UTF-16 surrogate rejected"
            raise ConfigValidationError(msg)
        if _is_forbidden_control_code(code) or ch.isspace():
            msg = "Invalid bearer token: control or whitespace character rejected"
            raise ConfigValidationError(msg)
    return raw_token


def _reject_symlink_components(path: Path, *, label: str) -> None:
    """Reject symlinks on the target path or any existing parent component."""
    if path.is_symlink():
        msg = f"Symlink refused for {label}: {path}"
        raise ConfigValidationError(msg)
    for parent in path.parents:
        if parent in {Path(), Path(parent.anchor)}:
            continue
        if parent.is_symlink():
            msg = f"Symlink parent directory refused for {label}: {parent}"
            raise ConfigValidationError(msg)


def validate_base_url(raw_url: str) -> str:
    """Validate MCP base URL, requiring HTTPS for non-loopback hosts."""
    clean = _validate_clean_text(raw_url, label="--base-url").strip()
    parsed = urllib.parse.urlsplit(clean)
    if parsed.scheme not in {"http", "https"}:
        msg = f"Unsupported scheme for --base-url: {parsed.scheme or '<empty>'}"
        raise ConfigValidationError(msg)
    if not parsed.netloc or not parsed.hostname:
        msg = "--base-url must include a valid hostname"
        raise ConfigValidationError(msg)
    if parsed.username is not None or parsed.password is not None or "@" in parsed.netloc:
        msg = "--base-url must not embed user credentials"
        raise ConfigValidationError(msg)
    host_lower = parsed.hostname.lower()
    if parsed.scheme == "http" and host_lower not in LOOPBACK_HOSTS:
        msg = (
            f"Insecure http:// --base-url is only allowed for loopback hosts "
            f"(127.0.0.1, localhost, ::1), got: {host_lower}"
        )
        raise ConfigValidationError(msg)
    return clean


def validate_project(raw_project: str) -> str:
    """Validate project key format."""
    clean = _validate_clean_text(raw_project, label="--project").strip()
    if not _PROJECT_RE.fullmatch(clean):
        msg = f"Invalid --project key: {clean!r}"
        raise ConfigValidationError(msg)
    return clean


def validate_prefixes(raw_prefixes: str) -> tuple[str, ...]:
    """Parse and validate comma-separated leading ticket prefixes."""
    clean = _validate_clean_text(raw_prefixes, label="--prefix")
    parts = tuple(p.strip() for p in clean.split(",") if p.strip())
    if not parts:
        msg = "--prefix must contain at least one non-empty prefix"
        raise ConfigValidationError(msg)
    return parts


def validate_poll_seconds(value: int) -> int:
    """Validate poll interval is bounded within [5, 300] seconds."""
    if value < MIN_POLL_SECONDS or value > MAX_POLL_SECONDS:
        msg = (
            f"--poll-seconds must be between {MIN_POLL_SECONDS} and {MAX_POLL_SECONDS}, got {value}"
        )
        raise ConfigValidationError(msg)
    return value


def validate_max_retries(value: int) -> int:
    """Validate --max-retries is non-negative."""
    if value < 0:
        msg = f"--max-retries must be >= 0, got {value}"
        raise ConfigValidationError(msg)
    return value


def validate_limit(value: int | None) -> int | None:
    """Validate --limit is >= 1 when provided."""
    if value is not None and value < 1:
        msg = f"--limit must be >= 1, got {value}"
        raise ConfigValidationError(msg)
    return value


def validate_token_env(raw_name: str) -> str:
    """Validate environment variable name used to load the bearer token."""
    clean = _validate_clean_text(raw_name, label="--token-env").strip()
    if not _ENV_NAME_RE.fullmatch(clean):
        msg = f"Invalid environment variable name for --token-env: {clean!r}"
        raise ConfigValidationError(msg)
    return clean


def _validate_contained_cli_path(
    raw_path: str,
    *,
    label: str,
    check_parent_for_containment: bool,
    cwd: Path | None = None,
) -> Path:
    """Validate a CLI path against traversal, symlinks, control chars, and escapes."""
    clean = _validate_clean_text(raw_path, label=label)
    path_obj = Path(clean)
    if ".." in path_obj.parts:
        msg = f"Directory traversal '..' rejected in {label}: {clean}"
        raise ConfigValidationError(msg)
    base_dir = cwd if cwd is not None else Path.cwd()
    candidate = path_obj if path_obj.is_absolute() else base_dir / path_obj
    _reject_symlink_components(candidate, label=label)
    real_base = Path(os.path.realpath(base_dir))
    allowed_roots: tuple[Path, ...] = (real_base,)
    if cwd is None:
        real_repo = Path(os.path.realpath(Path(__file__).resolve().parents[1]))
        if real_repo != real_base:
            allowed_roots = (real_base, real_repo)
    probe = candidate.parent if check_parent_for_containment else candidate
    real_probe = Path(os.path.realpath(probe))
    if not any(real_probe == root or root in real_probe.parents for root in allowed_roots):
        msg = f"{label} escapes allowed root directory: {clean}"
        raise ConfigValidationError(msg)
    return candidate


def validate_state_file_path(raw_path: str, *, cwd: Path | None = None) -> Path:
    """Validate --state-file path: no traversal, no symlinks, no control chars."""
    return _validate_contained_cli_path(
        raw_path,
        label="--state-file",
        check_parent_for_containment=True,
        cwd=cwd,
    )


def validate_qa_root(raw_path: str, *, cwd: Path | None = None) -> Path:
    """Validate --qa-root path: no traversal, no symlinks, no escapes."""
    return _validate_contained_cli_path(
        raw_path,
        label="--qa-root",
        check_parent_for_containment=False,
        cwd=cwd,
    )


def _resolve_ticket_qa_dir(qa_root: Path, ticket_key: str) -> Path | None:
    """Return validated QA directory for ticket_key, or None if missing/unsafe."""
    if not _KEY_SEQ_RE.fullmatch(ticket_key):
        return None
    ticket_dir = qa_root / ticket_key
    if ticket_dir.is_symlink() or not ticket_dir.is_dir():
        return None
    real_root = Path(os.path.realpath(qa_root))
    real_dir = Path(os.path.realpath(ticket_dir))
    if real_root not in real_dir.parents:
        return None
    return ticket_dir


def has_reality_checker_report(qa_root: Path, ticket_key: str) -> bool:
    """Check whether top-level docs/qa/<KEY>/reality-checker-report.md exists safely."""
    ticket_dir = _resolve_ticket_qa_dir(qa_root, ticket_key)
    if ticket_dir is None:
        return False
    report_path = ticket_dir / "reality-checker-report.md"
    if report_path.is_symlink() or not report_path.is_file():
        return False
    real_dir = Path(os.path.realpath(ticket_dir))
    real_report = Path(os.path.realpath(report_path))
    return real_report.parent == real_dir


def _normalize_h2_heading(h2_text: str) -> str:
    """Strip leading decorative symbols, emojis, variation selectors, and whitespace."""
    idx = 0
    while idx < len(h2_text):
        cat = unicodedata.category(h2_text[idx])
        if cat[0] in {"S", "C", "Z"} or h2_text[idx].isspace():
            idx += 1
            continue
        break
    return h2_text[idx:].strip()


def _opening_fence_token(text: str) -> str | None:
    """Return exact opening code-fence token (length >= 3) or None if not a block fence."""
    if not text.startswith(("```", "~~~")):
        return None
    fence_char = text[0]
    fence_len = len(text) - len(text.lstrip(fence_char))
    if fence_char == "`" and "`" in text[fence_len:]:
        return None
    return fence_char * fence_len


def _is_closing_fence(line: str, opening_fence: str) -> bool:
    """Return True if line closes an active fenced code block matching opening_fence."""
    stripped = line.strip()
    return stripped.startswith(opening_fence) and not stripped.lstrip(opening_fence[0]).strip()


def _strip_inline_html_comments(line: str) -> tuple[str, bool]:
    """Strip intra-line HTML comments; return (remaining_line, unclosed_comment)."""
    while "<!--" in line:
        start_idx = line.find("<!--")
        end_idx = line.find("-->", start_idx + 4)
        if end_idx != -1:
            line = line[:start_idx] + line[end_idx + 3 :]
        else:
            return (line[:start_idx], True)
    return (line, False)


def _extract_rc_sections(markdown: str) -> dict[str, list[str]] | None:  # noqa: C901, PLR0912
    """Parse RC markdown into canonical H2 section bodies with NFKD, fences, and comments."""
    in_code_block: str | None = None
    in_html_comment = False
    has_h1 = False
    sections_found: dict[str, list[str]] = {name: [] for name in CANONICAL_RC_H2_HEADERS}
    h2_order_seen: list[str] = []
    current_section: str | None = None

    for raw_line in markdown.splitlines():
        line = "".join(
            ch
            for ch in unicodedata.normalize("NFKD", raw_line)
            if unicodedata.category(ch) not in ("Cf", "Mn")
        )
        if in_code_block is not None:
            if _is_closing_fence(line, in_code_block):
                in_code_block = None
            continue

        if in_html_comment:
            end_comment = line.find("-->")
            if end_comment == -1:
                continue
            line = line[end_comment + 3 :]
            in_html_comment = False

        lead_fence = _opening_fence_token(line.lstrip())
        if lead_fence is not None:
            in_code_block = lead_fence
            continue

        line, in_html_comment = _strip_inline_html_comments(line)
        stripped = line.strip()
        if not stripped:
            continue

        post_comment_fence = _opening_fence_token(stripped)
        if post_comment_fence is not None:
            in_code_block = post_comment_fence
            continue

        if (
            stripped.startswith("# ")
            and not stripped.startswith("## ")
            and stripped[2:].strip() == CANONICAL_RC_H1_TEXT
        ):
            has_h1 = True
            current_section = None
            continue

        if stripped.startswith("## "):
            h2_norm = _normalize_h2_heading(stripped[3:].strip())
            current_section = h2_norm if h2_norm in sections_found else None
            if current_section is not None:
                h2_order_seen.append(current_section)
            continue

        if current_section is not None:
            sections_found[current_section].append(stripped)

    if (
        not has_h1
        or h2_order_seen != list(CANONICAL_RC_H2_HEADERS)
        or not all(sections_found[name] for name in CANONICAL_RC_H2_HEADERS)
    ):
        return None
    return sections_found


def parse_ready_rc_report(markdown: str) -> dict[str, str] | None:
    """Validate RC report parity with proof.py (require_ready=True) and extract READY/grade."""
    if (
        not markdown
        or not markdown.strip()
        or _has_surrogates(markdown)
        or len(markdown.encode("utf-8")) > MAX_RC_REPORT_BYTES
    ):
        return None

    sections = _extract_rc_sections(markdown)
    if sections is None:
        return None

    all_sections_text = "\n".join(
        line for header in CANONICAL_RC_H2_HEADERS for line in sections[header]
    )
    sanitized_for_contradiction = _BENIGN_ZERO_METRIC_RE.sub("clean", all_sections_text)
    combined = "\n".join(
        [
            *sections["Realistic Quality Certification"],
            *sections["Deployment Readiness Assessment"],
        ]
    )
    if _RC_CONTRADICTION_RE.search(sanitized_for_contradiction) or not _STRUCTURED_READY_RE.search(
        combined
    ):
        return None

    proof_grades = [m.group(1) or m.group(2) for m in _PROOF_GRADE_RE.finditer(combined)]
    extended_grades = [m.group(1) or m.group(2) for m in _EXTENDED_GRADE_RE.finditer(combined)]
    all_grades = [*proof_grades, *extended_grades]
    if not proof_grades or any(g not in PASSING_RC_GRADES for g in all_grades):
        return None

    return {"verdict": "READY", "grade": proof_grades[0]}


def is_valid_rc_report_body(markdown: str) -> bool:
    """Verify RC report satisfies canonical proof.py READY + grade-A validation."""
    return parse_ready_rc_report(markdown) is not None


def _read_bounded_text(file_path: Path, max_bytes: int) -> str | None:
    """Read at most max_bytes from file_path as UTF-8, returning None on OSError."""
    try:
        with file_path.open("rb") as handle:
            raw = handle.read(max_bytes + 1)
    except OSError:
        return None
    if len(raw) > max_bytes:
        raw = raw[:max_bytes]
    return raw.decode("utf-8", errors="replace")


def _is_safe_artifact_relpath(rel: str) -> bool:
    """Validate packet-relative artifact path matches proof.py path invariants."""
    if not _ARTIFACT_NAME_RE.fullmatch(rel):
        return False
    if ".." in rel or "//" in rel or rel.startswith("/") or rel.endswith("/"):
        return False
    return all(seg not in {"", ".", ".."} for seg in rel.split("/"))


def _clean_ci_candidate_url(raw_match: str) -> str | None:
    """Clean trailing punctuation and accept only <=2048 HTTPS URLs matching CI run paths."""
    candidate = raw_match.rstrip(".,;:!?")
    if not candidate or len(candidate) > MAX_CI_RUN_URL_LEN:
        return None
    if not _CI_URL_RE.fullmatch(candidate):
        return None
    parsed = urllib.parse.urlsplit(candidate)
    if parsed.scheme != "https" or not parsed.netloc or not parsed.hostname:
        return None
    if parsed.username or parsed.password or "@" in parsed.netloc:
        return None
    if not _CI_RUN_PATH_RE.search(parsed.path):
        return None
    return candidate


def _select_best_ci_url(top_level_files: dict[str, Path]) -> str | None:
    """Select the first verified CI run URL across top-level proof files, or None."""
    for name in _PROOF_SCAN_ORDER:
        fpath = top_level_files.get(name)
        if fpath is None:
            continue
        content = _read_bounded_text(fpath, MAX_PROOF_READ_BYTES)
        if content is None:
            continue
        for match in _CI_URL_SCAN_RE.finditer(content):
            clean_url = _clean_ci_candidate_url(match.group(0))
            if clean_url is not None:
                return clean_url
    return None


def _collect_ticket_qa_files(
    ticket_dir: Path,
    ticket_key: str,
) -> tuple[list[str], dict[str, Path]]:
    """Walk ticket_dir without following symlinks; collect safe artifact paths & top files."""
    real_dir = Path(os.path.realpath(ticket_dir))
    top_level_artifacts: list[str] = []
    nested_artifacts: list[str] = []
    top_level_files: dict[str, Path] = {}

    for root, dirs, files in os.walk(ticket_dir, followlinks=False):
        root_path = Path(root)
        dirs[:] = sorted(d for d in dirs if not (root_path / d).is_symlink())
        for filename in sorted(files):
            file_path = root_path / filename
            if file_path.is_symlink() or not file_path.is_file():
                continue
            if real_dir not in Path(os.path.realpath(file_path)).parents:
                continue
            rel = file_path.relative_to(ticket_dir).as_posix()
            if not _is_safe_artifact_relpath(rel):
                continue
            artifact_entry = f"docs/qa/{ticket_key}/{rel}"
            if "/" not in rel:
                top_level_artifacts.append(artifact_entry)
                if rel in _PROOF_SCAN_ORDER:
                    top_level_files[rel] = file_path
            else:
                nested_artifacts.append(artifact_entry)
    artifacts = [*top_level_artifacts, *nested_artifacts][:MAX_ARTIFACTS]
    return (artifacts, top_level_files)


def discover_qa_artifacts(
    qa_root: Path,
    ticket_key: str,
) -> tuple[list[str], str | None, dict[str, str] | None, str | None]:
    """Discover safe QA artifacts, CI URL, and strictly top-level validated RC report."""
    ticket_dir = _resolve_ticket_qa_dir(qa_root, ticket_key)
    if ticket_dir is None:
        return ([], None, None, None)

    artifacts, top_level_files = _collect_ticket_qa_files(ticket_dir, ticket_key)
    ci_url = _select_best_ci_url(top_level_files)
    rc_info: dict[str, str] | None = None
    rc_body: str | None = None
    rc_file = top_level_files.get("reality-checker-report.md")
    if rc_file is not None:
        rc_content = _read_bounded_text(rc_file, MAX_PROOF_READ_BYTES)
        if rc_content is not None:
            parsed_rc = parse_ready_rc_report(rc_content)
            if parsed_rc is not None:
                rc_info = parsed_rc
                rc_body = rc_content

    return (artifacts, ci_url, rc_info, rc_body)


def extract_sequence_number(ticket_key: str) -> int:
    """Extract numeric sequence suffix from a ticket key like KAN-910."""
    match = _KEY_SEQ_RE.fullmatch(ticket_key)
    if match is None:
        return _SEQ_NO_SORT_FALLBACK
    return int(match.group(1))


def strip_leading_prefix(summary: str, prefixes: Sequence[str]) -> str:
    """Strip ONLY a single leading matching queue prefix and following whitespace."""
    for prefix in prefixes:
        if summary.startswith(prefix):
            stripped = summary[len(prefix) :].lstrip()
            return stripped or summary
    return summary


def _read_fd_bounded_regular(fd: int, state_path: Path) -> bytes:
    """Verify open fd refers to a bounded regular file and read its contents."""
    st = os.fstat(fd)
    if not stat.S_ISREG(st.st_mode):
        msg = f"State file is not a regular file: {state_path}"
        raise CorruptStateError(msg)
    chunks: list[bytes] = []
    total = 0
    while True:
        chunk = os.read(fd, 65536)
        if not chunk:
            break
        total += len(chunk)
        if total > MAX_STATE_FILE_BYTES:
            msg = f"State file {state_path} exceeds {MAX_STATE_FILE_BYTES} bytes"
            raise CorruptStateError(msg)
        chunks.append(chunk)
    return b"".join(chunks)


def _read_state_bytes_nofollow(state_path: Path) -> bytes | None:
    """Open state_path with O_NOFOLLOW, verify regular file, and read bounded bytes."""
    for parent in state_path.parents:
        if parent not in {Path(), Path(parent.anchor)} and parent.is_symlink():
            msg = f"Symlink parent directory refused for state file: {parent}"
            raise CorruptStateError(msg)
    open_flags = os.O_RDONLY | getattr(os, "O_NOFOLLOW", 0)
    try:
        fd = os.open(state_path, open_flags)
    except FileNotFoundError:
        return None
    except OSError as exc:
        if exc.errno == errno.ELOOP:
            msg = f"Symlink refused for state file: {state_path}"
            raise CorruptStateError(msg) from exc
        msg = f"Unreadable state file {state_path}: {exc}"
        raise CorruptStateError(msg) from exc

    try:
        return _read_fd_bounded_regular(fd, state_path)
    except OSError as exc:
        msg = f"Error reading state file {state_path}: {exc}"
        raise CorruptStateError(msg) from exc
    finally:
        os.close(fd)


def _validate_ticket_state_entry(ticket_key: object, entry: object, state_path: Path) -> None:
    """Validate a single persisted ticket entry inside state['tickets']."""
    if not isinstance(ticket_key, str) or not _KEY_SEQ_RE.fullmatch(ticket_key):
        msg = f"Corrupt state file {state_path}: invalid ticket key {ticket_key!r}"
        raise CorruptStateError(msg)
    if not isinstance(entry, dict):
        msg = f"Corrupt state file {state_path}: entry for {ticket_key} must be an object"
        raise CorruptStateError(msg)
    status = entry.get("status")
    if not isinstance(status, str) or status not in _VALID_STATE_STATUSES:
        msg = f"Corrupt state file {state_path}: invalid status for {ticket_key}"
        raise CorruptStateError(msg)
    retries = entry.get("retries")
    if isinstance(retries, bool) or not isinstance(retries, int) or retries < 0:
        msg = f"Corrupt state file {state_path}: invalid retries for {ticket_key}"
        raise CorruptStateError(msg)
    if "reason" in entry and not isinstance(entry["reason"], str):
        msg = f"Corrupt state file {state_path}: 'reason' for {ticket_key} must be a string"
        raise CorruptStateError(msg)
    if "last_error" in entry and not isinstance(entry["last_error"], str):
        msg = f"Corrupt state file {state_path}: 'last_error' for {ticket_key} must be a string"
        raise CorruptStateError(msg)


def load_state_file(state_path: Path, *, project: str) -> dict[str, Any]:
    """Load and validate the persisted state file, failing closed on corruption or mismatch."""
    raw_bytes = _read_state_bytes_nofollow(state_path)
    if raw_bytes is None:
        return {"version": 1, "project": project, "tickets": {}}
    try:
        data = json.loads(raw_bytes.decode("utf-8"))
    except (UnicodeDecodeError, json.JSONDecodeError) as exc:
        msg = f"Corrupt state file {state_path}: {exc}"
        raise CorruptStateError(msg) from exc

    if not isinstance(data, dict):
        msg = f"Corrupt state file {state_path}: top-level JSON must be an object"
        raise CorruptStateError(msg)
    version = data.get("version")
    if isinstance(version, bool) or not isinstance(version, int) or version != 1:
        msg = f"Corrupt state file {state_path}: unsupported or missing 'version'"
        raise CorruptStateError(msg)
    file_project = data.get("project")
    if not isinstance(file_project, str) or file_project != project:
        msg = (
            f"State file {state_path} project mismatch: expected {project!r}, got {file_project!r}"
        )
        raise CorruptStateError(msg)
    tickets = data.get("tickets")
    if not isinstance(tickets, dict):
        msg = f"Corrupt state file {state_path}: 'tickets' must be an object"
        raise CorruptStateError(msg)
    for t_key, entry in tickets.items():
        _validate_ticket_state_entry(t_key, entry, state_path)
    return data


def _replace_state_file_nosymlink(tmp_path: Path, state_path: Path) -> None:
    """Atomically replace state_path after re-verifying it is not a symlink."""
    _reject_symlink_components(state_path, label="--state-file")
    tmp_path.replace(state_path)


def save_state_file_atomic(state_path: Path, state: dict[str, Any]) -> None:
    """Atomically write state JSON with O_NOFOLLOW + os.fchmod(fd, 0o600)."""
    _reject_symlink_components(state_path, label="--state-file")
    state_path.parent.mkdir(parents=True, exist_ok=True, mode=STATE_DIR_MODE)
    parent_st = os.lstat(state_path.parent)
    if stat.S_ISLNK(parent_st.st_mode) or not stat.S_ISDIR(parent_st.st_mode):
        msg = f"Invalid state directory: {state_path.parent}"
        raise ConfigValidationError(msg)

    payload = json.dumps(state, indent=2, sort_keys=True) + "\n"
    tmp_path = state_path.parent / f".gate-queue-state-{secrets.token_hex(8)}.tmp"
    open_flags = os.O_WRONLY | os.O_CREAT | os.O_EXCL | getattr(os, "O_NOFOLLOW", 0)
    fd = os.open(tmp_path, open_flags, STATE_FILE_MODE)
    fd_owned = False
    try:
        os.fchmod(fd, STATE_FILE_MODE)
        handle = os.fdopen(fd, "w", encoding="utf-8")
        fd_owned = True
        with handle:
            handle.write(payload)
            handle.flush()
            os.fsync(handle.fileno())
        _replace_state_file_nosymlink(tmp_path, state_path)
    except BaseException:
        if not fd_owned:
            os.close(fd)
        tmp_path.unlink(missing_ok=True)
        raise


def _strip_yaml_comment(line: str) -> str:
    """Strip unquoted trailing YAML comments from a single structural YAML line."""
    in_single = False
    in_double = False
    escaped = False
    for idx, ch in enumerate(line):
        if escaped:
            escaped = False
            continue
        if ch == "\\" and in_double:
            escaped = True
            continue
        if ch == "'" and not in_double:
            in_single = not in_single
        elif ch == '"' and not in_single:
            in_double = not in_double
        elif ch == "#" and not in_single and not in_double and (idx == 0 or line[idx - 1] == " "):
            return line[:idx].rstrip()
    return line


def _advance_quote_state(
    ch: str,
    *,
    in_single: bool,
    in_double: bool,
    escaped: bool,
) -> tuple[bool, bool, bool, bool]:
    """Update quote/escape state for a single character; return (handled, s, d, esc)."""
    if escaped:
        return (True, in_single, in_double, False)
    if ch == "\\" and in_double:
        return (True, in_single, in_double, True)
    if ch == "'" and not in_double:
        return (True, not in_single, in_double, False)
    if ch == '"' and not in_single:
        return (True, in_single, not in_double, False)
    return (False, in_single, in_double, False)


def _split_flow_items(inner: str) -> list[str]:
    """Split comma-separated flow sequence/mapping items respecting nesting and quotes."""
    items: list[str] = []
    current: list[str] = []
    depth = 0
    in_single = False
    in_double = False
    escaped = False
    for ch in inner:
        handled, in_single, in_double, escaped = _advance_quote_state(
            ch, in_single=in_single, in_double=in_double, escaped=escaped
        )
        if not handled and not in_single and not in_double:
            if ch in {"[", "{"}:
                depth += 1
            elif ch in {"]", "}"}:
                depth -= 1
            elif ch == "," and depth == 0:
                items.append("".join(current).strip())
                current = []
                continue
        current.append(ch)
    tail = "".join(current).strip()
    if tail:
        items.append(tail)
    return items


def _find_unquoted_colon(text: str) -> int:
    """Return index of first unquoted ':' followed by space or end, or -1."""
    in_single = False
    in_double = False
    escaped = False
    for idx, ch in enumerate(text):
        handled, in_single, in_double, escaped = _advance_quote_state(
            ch, in_single=in_single, in_double=in_double, escaped=escaped
        )
        if (
            not handled
            and ch == ":"
            and not in_single
            and not in_double
            and (idx + 1 == len(text) or text[idx + 1] in {" ", "\t"})
        ):
            return idx
    return -1


_MIN_QUOTED_LEN: Final[int] = 2
_BLOCK_SCALAR_RE: Final[re.Pattern[str]] = re.compile(
    r"\A([|>])(?:([1-9])([-+])?|([-+])([1-9])|([-+]))?\Z"
)
_YamlToken = tuple[int, str, str | None]


def _parse_block_scalar_indicator(text: str) -> tuple[str, int | None, str] | None:
    """Parse YAML block scalar header (e.g. '|', '|-', '|2-', '>-2', '>+')."""
    match = _BLOCK_SCALAR_RE.fullmatch(text)
    if match is None:
        return None
    style = match.group(1)
    indent_raw = match.group(2) or match.group(5)
    chomp = match.group(3) or match.group(4) or match.group(6) or ""
    return (style, int(indent_raw) if indent_raw is not None else None, chomp)


def _detect_block_scalar_header(indent: int, stripped: str) -> tuple[int, str] | None:
    """Return (parent_indent, indicator) if stripped opens a | / > YAML block scalar."""
    if stripped.startswith("- "):
        rest = stripped[1:].lstrip()
        if _parse_block_scalar_indicator(rest) is not None:
            return (indent, rest)
        c_idx = _find_unquoted_colon(rest)
        if c_idx != -1:
            val_part = rest[c_idx + 1 :].strip()
            if _parse_block_scalar_indicator(val_part) is not None:
                key_indent = indent + (len(stripped) - len(rest))
                return (key_indent, val_part)
        return None

    c_idx = _find_unquoted_colon(stripped)
    if c_idx != -1:
        val_part = stripped[c_idx + 1 :].strip()
        if _parse_block_scalar_indicator(val_part) is not None:
            return (indent, val_part)
    return None


def _fold_block_lines(lines: list[str]) -> str:
    """Join folded ('>' / '>-' / '>+') YAML block scalar lines preserving blank paragraphs."""
    if not lines:
        return ""
    paragraphs: list[str] = []
    run: list[str] = []
    for item in lines:
        if item == "":
            if run:
                paragraphs.append(" ".join(run))
                run = []
            paragraphs.append("")
        else:
            run.append(item)
    if run:
        paragraphs.append(" ".join(run))
    out: list[str] = []
    for idx, part in enumerate(paragraphs):
        if idx > 0:
            out.append("\n")
        if part:
            out.append(part)
    return "".join(out)


def _find_block_scalar_indent(
    raw_lines: list[str],
    start_idx: int,
    parent_indent: int,
) -> tuple[int | None, int]:
    """Locate content indentation of the first non-blank line under a YAML block scalar."""
    probe = start_idx
    while probe < len(raw_lines):
        raw = raw_lines[probe]
        if raw.strip(" ") == "":
            probe += 1
            continue
        lead = len(raw) - len(raw.lstrip(" "))
        return (lead if lead > parent_indent else None, probe)
    return (None, probe)


def _resolve_block_scalar_spec(
    raw_lines: list[str],
    start_idx: int,
    parent_indent: int,
    indicator: str,
) -> tuple[str, str, int | None, int]:
    """Resolve (style, chomp, block_indent, probe_idx) for a YAML block scalar."""
    parsed_ind = _parse_block_scalar_indicator(indicator)
    style = parsed_ind[0] if parsed_ind is not None else indicator[0]
    explicit_indent = parsed_ind[1] if parsed_ind is not None else None
    chomp = parsed_ind[2] if parsed_ind is not None else ""
    if explicit_indent is not None:
        return (style, chomp, parent_indent + explicit_indent, start_idx)
    block_indent, probe = _find_block_scalar_indent(raw_lines, start_idx, parent_indent)
    return (style, chomp, block_indent, probe)


def _consume_raw_block_scalar(
    raw_lines: list[str],
    start_idx: int,
    parent_indent: int,
    indicator: str,
) -> tuple[str, int]:
    """Consume raw indented lines under a YAML block scalar before comment/blank stripping."""
    style, chomp, block_indent, probe = _resolve_block_scalar_spec(
        raw_lines, start_idx, parent_indent, indicator
    )
    if block_indent is None:
        return ("", probe)

    collected: list[str] = []
    idx = start_idx
    while idx < len(raw_lines):
        raw = raw_lines[idx]
        if raw.strip(" ") == "" and len(raw) <= block_indent:
            collected.append("")
            idx += 1
            continue
        lead = len(raw) - len(raw.lstrip(" "))
        if lead < block_indent:
            break
        collected.append(raw[block_indent:])
        idx += 1

    if chomp != "+":
        while collected and collected[-1] == "":
            collected.pop()

    if style == "|":
        text = "\n".join(collected)
        if chomp != "-" and collected:
            text += "\n"
        return (text, idx)
    folded = _fold_block_lines(collected)
    if chomp == "+" and collected:
        folded += "\n"
    return (folded, idx)


def _scan_flow_quote_state(
    text: str,
    *,
    depth: int = 0,
    in_single: bool = False,
    in_double: bool = False,
    escaped: bool = False,
) -> tuple[int, bool, bool, bool]:
    """Track YAML flow bracket depth and quote/escape state across a text segment."""
    for ch in text:
        handled, in_single, in_double, escaped = _advance_quote_state(
            ch, in_single=in_single, in_double=in_double, escaped=escaped
        )
        if not handled and not in_single and not in_double:
            if ch in {"[", "{"}:
                depth += 1
            elif ch in {"]", "}"}:
                depth -= 1
    return (depth, in_single, in_double, escaped)


def _extract_yaml_value_segment(stripped: str) -> str | None:
    """Return the value segment of a mapping/sequence line if it starts a flow/quote value."""
    if stripped.startswith("- "):
        rest = stripped[1:].lstrip()
        c_idx = _find_unquoted_colon(rest)
        return rest[c_idx + 1 :].lstrip() if c_idx != -1 else rest
    c_idx = _find_unquoted_colon(stripped)
    if c_idx != -1:
        return stripped[c_idx + 1 :].lstrip()
    if stripped.startswith(("[", "{", "'", '"')):
        return stripped
    return None


def _ends_with_unescaped_backslash(text: str) -> bool:
    """Return True if text ends with an odd number of trailing backslashes."""
    count = 0
    for ch in reversed(text):
        if ch == "\\":
            count += 1
        else:
            break
    return (count % 2) == 1


def _consume_continued_yaml_line(
    raw_lines: list[str],
    start_idx: int,
    first_no_comment: str,
    stripped: str,
) -> tuple[str, int]:
    """Join multi-line wrapped YAML flow collections and quoted scalars."""
    val_seg = _extract_yaml_value_segment(stripped)
    if val_seg is None or not val_seg.startswith(("[", "{", "'", '"')):
        return (stripped, start_idx)
    depth, in_single, in_double, escaped = _scan_flow_quote_state(val_seg)
    if depth <= 0 and not in_single and not in_double:
        return (stripped, start_idx)

    # Preserve exact unstripped prefix up to trailing whitespace if inside a quote.
    buf = first_no_comment.lstrip(" ").rstrip("\r\n")
    idx = start_idx
    pending_blanks = 0
    while idx < len(raw_lines) and (depth > 0 or in_single or in_double):
        nxt_raw = raw_lines[idx]
        idx += 1
        if nxt_raw.strip() == "":
            pending_blanks += 1
            continue
        nxt = nxt_raw if (in_single or in_double) else _strip_yaml_comment(nxt_raw)
        nxt_trim = nxt.lstrip(" \t")
        if in_double and _ends_with_unescaped_backslash(buf) and pending_blanks == 0:
            buf = buf[:-1] + nxt_trim
            escaped = False
        elif pending_blanks > 0:
            buf = buf.rstrip(" \t") + ("\n" * pending_blanks) + nxt_trim
            pending_blanks = 0
        else:
            buf = buf.rstrip(" \t") + " " + nxt_trim
        depth, in_single, in_double, escaped = _scan_flow_quote_state(
            nxt_trim,
            depth=depth,
            in_single=in_single,
            in_double=in_double,
            escaped=escaped,
        )
    if depth != 0 or in_single or in_double:
        msg = "Unterminated multi-line YAML flow collection or quoted scalar"
        raise McpTransportError(msg)
    return (_strip_yaml_comment(buf).strip(), idx)


def _tokenize_yaml_lines(text: str) -> list[_YamlToken]:
    """Tokenize YAML lines, preserving block scalars and joining wrapped flow/quoted values."""
    raw_lines = text.splitlines()
    tokens: list[_YamlToken] = []
    idx = 0
    while idx < len(raw_lines):
        no_comment = _strip_yaml_comment(raw_lines[idx])
        stripped = no_comment.strip()
        if not stripped or stripped in {"---", "..."}:
            idx += 1
            continue
        indent = len(no_comment) - len(no_comment.lstrip(" "))
        block_hdr = _detect_block_scalar_header(indent, stripped)
        if block_hdr is not None:
            parent_indent, indicator = block_hdr
            block_val, next_idx = _consume_raw_block_scalar(
                raw_lines, idx + 1, parent_indent, indicator
            )
            tokens.append((indent, stripped, block_val))
            idx = next_idx
        else:
            joined, next_idx = _consume_continued_yaml_line(
                raw_lines, idx + 1, no_comment, stripped
            )
            tokens.append((indent, joined, None))
            idx = next_idx
    return tokens


_YAML_DQ_ESCAPES: Final[dict[str, str]] = {
    '"': '"',
    "\\": "\\",
    "/": "/",
    " ": " ",
    "\t": "\t",
    "0": "\x00",
    "a": "\x07",
    "b": "\x08",
    "t": "\t",
    "n": "\n",
    "v": "\x0b",
    "f": "\x0c",
    "r": "\r",
    "e": "\x1b",
    "N": "\x85",
    "_": "\xa0",
    "L": "\u2028",
    "P": "\u2029",
}
_YAML_DQ_HEX_WIDTHS: Final[dict[str, int]] = {"x": 2, "u": 4, "U": 8}
_UNICODE_MAX_CODEPOINT: Final[int] = 0x10FFFF


def _decode_yaml_hex_escape(raw_hex: str) -> str:
    """Decode YAML hex escape, rejecting non-hex, >U+10FFFF, and lone surrogates."""
    if not re.fullmatch(r"[0-9A-Fa-f]+", raw_hex):
        msg = f"Invalid hex escape in YAML double-quoted scalar: {raw_hex!r}"
        raise McpTransportError(msg)
    code_point = int(raw_hex, 16)
    if (
        code_point < 0
        or code_point > _UNICODE_MAX_CODEPOINT
        or _SURROGATE_MIN <= code_point <= _SURROGATE_MAX
    ):
        msg = f"Invalid or surrogate Unicode code point in YAML scalar: U+{code_point:04X}"
        raise McpTransportError(msg)
    return chr(code_point)


def _decode_double_quoted_yaml(raw: str) -> str:
    """Decode double-quoted YAML scalar including PyYAML space and hex escapes."""
    try:
        decoded = json.loads(raw)
        if isinstance(decoded, str):
            if _has_surrogates(decoded):
                msg = "Invalid UTF-16 lone surrogate in YAML double-quoted scalar"
                raise McpTransportError(msg)
            return decoded
    except json.JSONDecodeError:
        pass
    inner = raw[1:-1]
    out: list[str] = []
    idx = 0
    length = len(inner)
    while idx < length:
        ch = inner[idx]
        if ch != "\\" or idx + 1 >= length:
            out.append(ch)
            idx += 1
            continue
        nxt = inner[idx + 1]
        if nxt in _YAML_DQ_ESCAPES:
            out.append(_YAML_DQ_ESCAPES[nxt])
            idx += 2
        elif nxt in _YAML_DQ_HEX_WIDTHS and idx + 2 + _YAML_DQ_HEX_WIDTHS[nxt] <= length:
            width = _YAML_DQ_HEX_WIDTHS[nxt]
            out.append(_decode_yaml_hex_escape(inner[idx + 2 : idx + 2 + width]))
            idx += 2 + width
        else:
            out.append(ch + nxt)
            idx += 2
    return "".join(out)


def _parse_yaml_scalar(raw: str, *, depth: int) -> Any:  # noqa: ANN401, C901, PLR0911
    """Parse a YAML scalar, flow list, or flow mapping."""
    if depth > _MAX_YAML_DEPTH:
        msg = "YAML nesting exceeded maximum depth"
        raise McpTransportError(msg)
    val = raw.strip()
    if not val or val in {"null", "Null", "NULL", "~"}:
        return None
    if val in {"true", "True", "TRUE"}:
        return True
    if val in {"false", "False", "FALSE"}:
        return False
    if val.startswith("'") and val.endswith("'") and len(val) >= _MIN_QUOTED_LEN:
        return val[1:-1].replace("''", "'")
    if val.startswith('"') and val.endswith('"') and len(val) >= _MIN_QUOTED_LEN:
        return _decode_double_quoted_yaml(val)
    if val.startswith("[") and val.endswith("]"):
        inner = val[1:-1].strip()
        return [_parse_yaml_scalar(part, depth=depth + 1) for part in _split_flow_items(inner)]
    if val.startswith("{") and val.endswith("}"):
        inner = val[1:-1].strip()
        out: dict[str, Any] = {}
        for part in _split_flow_items(inner):
            c_idx = _find_unquoted_colon(part)
            if c_idx == -1:
                msg = f"Invalid flow mapping entry in YAML: {part!r}"
                raise McpTransportError(msg)
            k = str(_parse_yaml_scalar(part[:c_idx], depth=depth + 1) or "")
            out[k] = _parse_yaml_scalar(part[c_idx + 1 :], depth=depth + 1)
        return out
    if _INT_RE.fullmatch(val):
        return int(val)
    if _FLOAT_RE.fullmatch(val):
        return float(val)
    return val


def _parse_yaml_block(
    tokens: list[_YamlToken],
    idx: int,
    indent: int,
    *,
    depth: int,
) -> tuple[Any, int]:
    """Parse an indented YAML block mapping or sequence."""
    if depth > _MAX_YAML_DEPTH:
        msg = "YAML block nesting exceeded maximum depth"
        raise McpTransportError(msg)
    if idx >= len(tokens):
        return ({}, idx)
    _, first_text, _ = tokens[idx]
    if first_text.startswith("- ") or first_text == "-":
        return _parse_yaml_seq(tokens, idx, indent, depth=depth)
    return _parse_yaml_map(tokens, idx, indent, depth=depth)


def _parse_yaml_seq_mapping_item(  # noqa: PLR0913
    tokens: list[_YamlToken],
    idx: int,
    line_indent: int,
    rest: str,
    block_val: str | None,
    *,
    depth: int,
) -> tuple[dict[str, Any], int]:
    """Parse a '- key: val' mapping item inside a YAML block sequence."""
    c_idx = _find_unquoted_colon(rest)
    key = str(_parse_yaml_scalar(rest[:c_idx], depth=depth + 1) or "")
    val_part = rest[c_idx + 1 :].strip()
    entry: dict[str, Any] = {}
    if block_val is not None:
        entry[key] = block_val
    elif val_part:
        entry[key] = _parse_yaml_scalar(val_part, depth=depth + 1)
    elif idx < len(tokens) and tokens[idx][0] > line_indent + 1:
        entry[key], idx = _parse_yaml_block(tokens, idx, tokens[idx][0], depth=depth + 1)
    else:
        entry[key] = None
    if idx < len(tokens) and tokens[idx][0] > line_indent:
        extra, idx = _parse_yaml_map(tokens, idx, tokens[idx][0], depth=depth + 1)
        entry.update(extra)
    return (entry, idx)


def _parse_yaml_seq(
    tokens: list[_YamlToken],
    idx: int,
    indent: int,
    *,
    depth: int,
) -> tuple[list[Any], int]:
    """Parse a YAML block sequence starting at (idx, indent)."""
    items: list[Any] = []
    while idx < len(tokens):
        line_indent, text, block_val = tokens[idx]
        if line_indent != indent or not (text.startswith("- ") or text == "-"):
            break
        rest = text[1:].lstrip()
        idx += 1
        if not rest:
            if idx < len(tokens) and tokens[idx][0] > line_indent:
                child, idx = _parse_yaml_block(tokens, idx, tokens[idx][0], depth=depth + 1)
                items.append(child)
            else:
                items.append(None)
            continue
        if _parse_block_scalar_indicator(rest) is not None and block_val is not None:
            items.append(block_val)
            continue
        c_idx = _find_unquoted_colon(rest)
        if c_idx != -1:
            entry, idx = _parse_yaml_seq_mapping_item(
                tokens, idx, line_indent, rest, block_val, depth=depth
            )
            items.append(entry)
        else:
            items.append(_parse_yaml_scalar(rest, depth=depth + 1))
    return (items, idx)


def _parse_yaml_map(
    tokens: list[_YamlToken],
    idx: int,
    indent: int,
    *,
    depth: int,
) -> tuple[dict[str, Any], int]:
    """Parse a YAML block mapping starting at (idx, indent)."""
    mapping: dict[str, Any] = {}
    while idx < len(tokens):
        line_indent, text, block_val = tokens[idx]
        if line_indent != indent or text.startswith("- ") or text == "-":
            break
        c_idx = _find_unquoted_colon(text)
        if c_idx == -1:
            msg = f"Expected YAML mapping entry, got: {text!r}"
            raise McpTransportError(msg)
        key = str(_parse_yaml_scalar(text[:c_idx], depth=depth + 1) or "")
        val_part = text[c_idx + 1 :].strip()
        idx += 1
        if block_val is not None:
            mapping[key] = block_val
        elif val_part:
            mapping[key] = _parse_yaml_scalar(val_part, depth=depth + 1)
        elif idx < len(tokens) and tokens[idx][0] > line_indent:
            mapping[key], idx = _parse_yaml_block(tokens, idx, tokens[idx][0], depth=depth + 1)
        elif (
            idx < len(tokens)
            and tokens[idx][0] == line_indent
            and (tokens[idx][1].startswith("- ") or tokens[idx][1] == "-")
        ):
            mapping[key], idx = _parse_yaml_seq(tokens, idx, line_indent, depth=depth + 1)
        else:
            mapping[key] = None
    return (mapping, idx)


def parse_inline_safe_yaml(text: str) -> Any:  # noqa: ANN401 - mirrors json.loads return
    """Parse bounded InlineSafeDumper YAML subset into Python dicts/lists/scalars."""
    tokens = _tokenize_yaml_lines(text)
    if not tokens:
        return {}
    parsed, _ = _parse_yaml_block(tokens, 0, tokens[0][0], depth=0)
    return parsed


class NoRedirectHandler(urllib.request.HTTPRedirectHandler):
    """Redirect handler that refuses all HTTP redirects to prevent header leaks."""

    @override
    def redirect_request(
        self,
        req: urllib.request.Request,
        fp: Any,
        code: int,
        msg: str,
        headers: http.client.HTTPMessage,
        newurl: str,
    ) -> urllib.request.Request | None:
        del req, fp, headers, newurl
        err_msg = f"HTTP redirect ({code} {msg}) refused for security"
        raise McpTransportError(err_msg)


def _parse_sse_jsonrpc(raw_body: str, request_id: int) -> dict[str, Any]:
    """Parse text/event-stream payload and extract matching JSON-RPC message."""
    normalized = raw_body.replace("\r\n", "\n")
    last_payload: dict[str, Any] | None = None
    for block in normalized.split("\n\n"):
        data_lines = [line[5:].lstrip() for line in block.split("\n") if line.startswith("data:")]
        if not data_lines:
            continue
        raw_json = "\n".join(data_lines).strip()
        if not raw_json or raw_json == "[DONE]":
            continue
        try:
            parsed = json.loads(raw_json)
        except json.JSONDecodeError as exc:
            msg = f"Invalid JSON inside SSE event: {exc}"
            raise McpTransportError(msg) from exc
        if isinstance(parsed, dict):
            last_payload = parsed
            if parsed.get("id") == request_id or "result" in parsed or "error" in parsed:
                return parsed
    if last_payload is not None:
        return last_payload
    msg = "Empty SSE response from MCP server"
    raise McpTransportError(msg)


def _extract_content_text_result(
    content: list[Any],
    *,
    is_error: bool,
    token: str | None,
) -> dict[str, Any]:
    """Parse MCP content[].text items (JSON or InlineSafeDumper YAML) into a dict."""
    texts = [
        str(item["text"])
        for item in content
        if isinstance(item, dict) and item.get("type") == "text" and "text" in item
    ]
    joined = "\n".join(texts).strip()
    if is_error:
        raise McpToolError(redact_secrets(joined or "MCP tool returned isError=true", token))
    if not joined:
        return {}
    try:
        decoded = json.loads(joined)
    except json.JSONDecodeError:
        try:
            yaml_decoded = parse_inline_safe_yaml(joined)
        except McpTransportError:
            return {"raw_text": joined}
        if isinstance(yaml_decoded, dict):
            return yaml_decoded
        return {"raw_text": joined}
    return decoded if isinstance(decoded, dict) else {"data": decoded}


def _extract_mcp_tool_result(rpc_payload: dict[str, Any], token: str | None) -> dict[str, Any]:
    """Extract tool result dict from a JSON-RPC 2.0 response envelope."""
    if "error" in rpc_payload and rpc_payload["error"] is not None:
        err_text = redact_secrets(json.dumps(rpc_payload["error"]), token)
        msg = f"MCP JSON-RPC error: {err_text}"
        raise McpToolError(msg)

    result = rpc_payload.get("result")
    if not isinstance(result, dict):
        msg = "MCP JSON-RPC response missing object 'result'"
        raise McpTransportError(msg)

    is_error = bool(result.get("isError", False))
    structured = result.get("structuredContent")
    if isinstance(structured, dict):
        if is_error:
            raise McpToolError(redact_secrets(json.dumps(structured), token))
        return structured

    content = result.get("content")
    if isinstance(content, list):
        return _extract_content_text_result(content, is_error=is_error, token=token)

    if is_error:
        raise McpToolError(redact_secrets(json.dumps(result), token))
    return result


class McpHttpClient:
    """Pure-stdlib HTTP JSON-RPC client for Kanban MCP tools."""

    def __init__(
        self,
        base_url: str,
        token: str,
        *,
        timeout: float = HTTP_TIMEOUT_SECONDS,
        max_response_bytes: int = MAX_RESPONSE_BYTES,
        sleep_fn: Callable[[float], None] = time.sleep,
    ) -> None:
        """Initialize the MCP HTTP client with validated URL and bearer token."""
        self.base_url = validate_base_url(base_url)
        self._token = validate_bearer_token(token)
        self.timeout = timeout
        self.max_response_bytes = max_response_bytes
        self._sleep_fn = sleep_fn
        self._request_id = 0
        self.session_id: str | None = None
        self.opener = urllib.request.build_opener(NoRedirectHandler())

    def redact(self, text: str) -> str:
        """Redact this client's bearer token from arbitrary text."""
        return redact_secrets(text, self._token)

    def _decode_response(
        self,
        raw_bytes: bytes,
        content_type: str,
        label: str,
        req_id: int | None,
    ) -> dict[str, Any]:
        """Decode bounded HTTP response body (JSON or SSE) into JSON-RPC envelope."""
        if len(raw_bytes) > self.max_response_bytes:
            msg = f"MCP response exceeded {self.max_response_bytes} bytes for {label}"
            raise McpTransportError(msg)
        raw_text = raw_bytes.decode("utf-8", errors="replace")
        if not raw_text.strip() and req_id is None:
            return {}
        if "text/event-stream" in content_type or raw_text.lstrip().startswith(("event:", "data:")):
            return _parse_sse_jsonrpc(raw_text, req_id or 0)
        try:
            parsed = json.loads(raw_text)
        except json.JSONDecodeError as exc:
            msg = self.redact(f"Invalid JSON from MCP server: {exc}")
            raise McpTransportError(msg) from exc
        if not isinstance(parsed, dict):
            msg = "MCP JSON-RPC response must be a JSON object"
            raise McpTransportError(msg)
        return parsed

    @staticmethod
    def _validate_session_id(sid_raw: object) -> str | None:
        """Validate server-returned Mcp-Session-Id header length and character set."""
        if sid_raw is None:
            return None
        if not isinstance(sid_raw, str):
            msg = "Invalid Mcp-Session-Id header: control or surrogate character rejected"
            raise McpTransportError(msg)
        if not sid_raw:
            return None
        if len(sid_raw) > MAX_SESSION_ID_LEN:
            msg = f"Invalid Mcp-Session-Id header: exceeds maximum length of {MAX_SESSION_ID_LEN}"
            raise McpTransportError(msg)
        if _has_surrogates(sid_raw) or any(_is_forbidden_control_code(ord(ch)) for ch in sid_raw):
            msg = "Invalid Mcp-Session-Id header: control or surrogate character rejected"
            raise McpTransportError(msg)
        return sid_raw

    def _send_rpc(self, payload: dict[str, Any], label: str) -> dict[str, Any]:
        """Send a JSON-RPC request or notification with 429/503 retries and redaction."""
        body = json.dumps(payload).encode("utf-8")
        req_id_raw = payload.get("id")
        req_id = int(req_id_raw) if isinstance(req_id_raw, int) else None

        attempt = 0
        while True:
            headers = {
                "Content-Type": "application/json",
                "Accept": "application/json, text/event-stream",
                "Authorization": f"Bearer {self._token}",
                "MCP-Protocol-Version": MCP_PROTOCOL_VERSION,
            }
            if self.session_id is not None:
                headers["Mcp-Session-Id"] = self.session_id

            req = urllib.request.Request(  # noqa: S310 - scheme validated in validate_base_url
                self.base_url,
                data=body,
                headers=headers,
                method="POST",
            )
            try:
                with self.opener.open(req, timeout=self.timeout) as resp:
                    validated_sid = self._validate_session_id(resp.headers.get("Mcp-Session-Id"))
                    if validated_sid is not None:
                        self.session_id = validated_sid
                    content_type = str(resp.headers.get("Content-Type", "")).lower()
                    raw_bytes = resp.read(self.max_response_bytes + 1)
            except urllib.error.HTTPError as exc:
                if exc.code in RETRYABLE_HTTP_CODES and attempt < MAX_HTTP_RETRIES:
                    retry_after = exc.headers.get("Retry-After") if exc.headers else None
                    exc.close()
                    delay = self._compute_backoff(attempt, retry_after)
                    self._sleep_fn(delay)
                    attempt += 1
                    continue
                raise
            except urllib.error.URLError as exc:
                err_msg = self.redact(f"Network error calling {label}: {exc.reason}")
                raise McpTransportError(err_msg) from exc
            except (TimeoutError, http.client.HTTPException, OSError, ValueError) as exc:
                err_msg = self.redact(f"Transport error calling {label}: {exc}")
                raise McpTransportError(err_msg) from exc

            return self._decode_response(raw_bytes, content_type, label, req_id)

    def _initialize_session(self) -> None:
        """Perform MCP initialize handshake and notifications/initialized."""
        self._request_id += 1
        init_payload: dict[str, Any] = {
            "jsonrpc": "2.0",
            "id": self._request_id,
            "method": "initialize",
            "params": {
                "protocolVersion": MCP_PROTOCOL_VERSION,
                "capabilities": {},
                "clientInfo": {"name": CLIENT_NAME, "version": CLIENT_VERSION},
            },
        }
        try:
            rpc_resp = self._send_rpc(init_payload, "initialize")
            if "error" in rpc_resp and rpc_resp["error"] is not None:
                err_msg = self.redact(f"MCP initialize error: {json.dumps(rpc_resp['error'])}")
                raise McpToolError(err_msg)
            self._send_rpc(
                {"jsonrpc": "2.0", "method": "notifications/initialized"},
                "notifications/initialized",
            )
        except urllib.error.HTTPError as exc:
            exc.close()
            err_msg = self.redact(f"HTTP {exc.code} during MCP initialize: {exc.reason}")
            raise McpTransportError(err_msg) from exc

    def call_tool(self, tool_name: str, arguments: dict[str, Any]) -> dict[str, Any]:
        """Invoke an MCP tool with auto-initialize, 404 re-init, and 429/503 retries."""
        if self.session_id is None:
            self._initialize_session()

        reinit_done = False
        while True:
            self._request_id += 1
            payload: dict[str, Any] = {
                "jsonrpc": "2.0",
                "id": self._request_id,
                "method": "tools/call",
                "params": {"name": tool_name, "arguments": arguments},
            }
            try:
                rpc_payload = self._send_rpc(payload, tool_name)
                return _extract_mcp_tool_result(rpc_payload, self._token)
            except urllib.error.HTTPError as exc:
                code = exc.code
                reason = exc.reason
                exc.close()
                if code == HTTP_NOT_FOUND and not reinit_done and self.session_id:
                    reinit_done = True
                    self.session_id = None
                    self._initialize_session()
                    continue
                err_msg = self.redact(f"HTTP {code} calling {tool_name}: {reason}")
                raise McpTransportError(err_msg) from exc

    @staticmethod
    def _compute_backoff(attempt: int, retry_after_header: str | None) -> float:
        """Compute bounded exponential backoff with jitter or bounded Retry-After."""
        if retry_after_header is not None:
            try:
                parsed = float(retry_after_header.strip())
            except ValueError:
                parsed = -1.0
            if 0.0 <= parsed <= MAX_RETRY_AFTER_SECONDS:
                return parsed
        base_delay = min(BACKOFF_CAP_SECONDS, BACKOFF_BASE_SECONDS * (2**attempt))
        jitter = _SYS_RANDOM.uniform(0.0, 0.5 * base_delay)
        return float(min(BACKOFF_CAP_SECONDS, base_delay + jitter))


def _assert_structured_response(res: dict[str, Any], tool_name: str) -> None:
    """Fail closed if an MCP tool response could not be parsed as structured data."""
    if "raw_text" in res and len(res) == 1:
        msg = f"Unparseable non-structured response from {tool_name}"
        raise McpTransportError(msg)


def _extract_state_name(issue: dict[str, Any]) -> str:
    """Normalize issue state field from string or nested dict."""
    state_val = issue.get("state")
    if isinstance(state_val, dict):
        return str(state_val.get("name", "")).strip()
    return str(state_val or "").strip()


def _extract_summary(issue: dict[str, Any]) -> str:
    """Extract summary/title string from ticket payload."""
    for key in ("summary", "title", "name"):
        val = issue.get(key)
        if isinstance(val, str) and val:
            return val
    return ""


def _collect_matching_page_items(
    items: list[Any],
    prefixes: Sequence[str],
    seen_keys: set[str],
    matches: list[dict[str, Any]],
) -> None:
    """Append unique prefix-matching ticket dicts from a single search_tickets page."""
    for raw_item in items:
        if not isinstance(raw_item, dict):
            continue
        key = str(raw_item.get("key", "")).strip()
        if not key or key in seen_keys:
            continue
        summary = _extract_summary(raw_item)
        if any(summary.startswith(prefix) for prefix in prefixes):
            seen_keys.add(key)
            matches.append(raw_item)


def _parse_search_items(res: dict[str, Any], *, context: str) -> tuple[int, list[Any]]:
    """Validate search_tickets response; allow missing 'items' ONLY when total == 0."""
    if "total" not in res:
        msg = f"Malformed search_tickets {context}response: missing 'total'"
        raise McpTransportError(msg)
    raw_total = res["total"]
    if isinstance(raw_total, bool) or not isinstance(raw_total, int) or raw_total < 0:
        msg = f"Malformed search_tickets {context}response: invalid 'total' {raw_total!r}"
        raise McpTransportError(msg)
    if "items" not in res:
        if raw_total == 0:
            return (0, [])
        msg = (
            f"Malformed search_tickets {context}response: "
            f"missing 'items' for non-zero 'total' ({raw_total})"
        )
        raise McpTransportError(msg)
    items = res["items"]
    if not isinstance(items, list):
        msg = f"Malformed search_tickets {context}response: 'items' must be a list"
        raise McpTransportError(msg)
    return (raw_total, items)


def _fetch_cancelled_candidates(
    client: McpHttpClient,
    *,
    project: str,
    prefixes: Sequence[str],
) -> list[dict[str, Any]]:
    """Fetch and sort Cancelled tickets matching any leading queue prefix."""
    matches: list[dict[str, Any]] = []
    seen_keys: set[str] = set()
    seen_cursors: set[str] = set()
    cursor: str | None = None
    pages = 0

    while True:
        pages += 1
        if pages > MAX_SEARCH_PAGES:
            msg = f"Pagination exceeded {MAX_SEARCH_PAGES} pages in search_tickets"
            raise McpTransportError(msg)
        args: dict[str, Any] = {
            "project": project,
            "states": ["Cancelled"],
            "include_closed": True,
            "lod": "summary",
            "limit": SEARCH_PAGE_LIMIT,
        }
        if cursor is not None:
            args["cursor"] = cursor
        res = client.call_tool("search_tickets", args)
        _assert_structured_response(res, "search_tickets")
        _raw_total, items = _parse_search_items(res, context="")
        _collect_matching_page_items(items, prefixes, seen_keys, matches)
        next_cursor = str(res.get("next_cursor") or res.get("cursor") or "").strip()
        if not next_cursor or not items:
            break
        if next_cursor in seen_cursors:
            msg = f"Pagination cursor loop detected in search_tickets: {client.redact(next_cursor)}"
            raise McpTransportError(msg)
        seen_cursors.add(next_cursor)
        cursor = next_cursor

    matches.sort(
        key=lambda item: (
            extract_sequence_number(str(item.get("key", ""))),
            str(item.get("key", "")),
        )
    )
    return matches


def _wait_for_no_pending_gates(
    client: McpHttpClient,
    *,
    project: str,
    poll_seconds: int,
    sleep_fn: Callable[[float], None],
) -> None:
    """Enforce concurrency = 1 by checking global pending gates first (project fallback)."""
    use_project_scope = False
    for _ in range(_MAX_PENDING_POLLS):
        args: dict[str, Any] = {
            "gate_status": "pending",
            "include_closed": True,
            "lod": "low",
            "limit": 10,
        }
        if use_project_scope:
            args["project"] = project
        try:
            res = client.call_tool("search_tickets", args)
        except McpToolError:
            if use_project_scope:
                raise
            use_project_scope = True
            args["project"] = project
            res = client.call_tool("search_tickets", args)
        _assert_structured_response(res, "search_tickets")
        raw_total, items = _parse_search_items(res, context="pending-gate ")
        if raw_total == 0 and len(items) == 0:
            return
        sleep_fn(float(poll_seconds))
    msg = f"Timed out waiting for pending gates in project {project} to clear"
    raise McpTransportError(msg)


def _is_ticket_pending_in_search(
    client: McpHttpClient,
    *,
    project: str,
    ticket_key: str,
) -> bool:
    """Return True if ticket_key appears in search_tickets(gate_status='pending')."""
    seen_cursors: set[str] = set()
    cursor: str | None = None
    pages = 0
    while True:
        pages += 1
        if pages > MAX_SEARCH_PAGES:
            msg = f"Pagination exceeded {MAX_SEARCH_PAGES} pages in search_tickets"
            raise McpTransportError(msg)
        args: dict[str, Any] = {
            "project": project,
            "gate_status": "pending",
            "include_closed": True,
            "lod": "low",
            "limit": SEARCH_PAGE_LIMIT,
        }
        if cursor is not None:
            args["cursor"] = cursor
        res = client.call_tool("search_tickets", args)
        _assert_structured_response(res, "search_tickets")
        raw_total, items = _parse_search_items(res, context="pending-gate ")
        if raw_total == 0 and len(items) == 0:
            return False
        for raw_item in items:
            if not isinstance(raw_item, dict):
                continue
            item_key = str(raw_item.get("key", "")).strip()
            if item_key == ticket_key or item_key.endswith(f"/{ticket_key}"):
                return True
        next_cursor = str(res.get("next_cursor") or res.get("cursor") or "").strip()
        if not next_cursor or not items:
            return False
        if next_cursor in seen_cursors:
            msg = f"Pagination cursor loop detected in search_tickets: {client.redact(next_cursor)}"
            raise McpTransportError(msg)
        seen_cursors.add(next_cursor)
        cursor = next_cursor


def _extract_execution_id(payload: dict[str, Any]) -> str | None:
    """Extract non-empty execution_id string from gate hold response payload."""
    raw = payload.get("execution_id")
    if isinstance(raw, str) and raw.strip():
        return raw.strip()
    return None


def _is_pending_gate_summary(obj: object) -> bool:
    """Return True if obj matches PendingGateSummary (execution_id + deadline_at)."""
    if not isinstance(obj, dict):
        return False
    exec_id = obj.get("execution_id")
    deadline = obj.get("deadline_at")
    return (
        isinstance(exec_id, str)
        and bool(exec_id.strip())
        and isinstance(deadline, str)
        and bool(deadline.strip())
    )


def _is_gate_pending_ticket(issue: dict[str, Any]) -> bool:
    """Return True if a ticket/complete_work payload indicates an active pending gate."""
    gate_status = str(issue.get("gate_status", "")).strip().lower()
    if gate_status == "pending":
        return True
    gate = issue.get("gate")
    if isinstance(gate, str) and gate.strip().lower() == "pending":
        return True
    if isinstance(gate, dict):
        status = str(gate.get("status", "")).strip().lower()
        if status == "pending" or _is_pending_gate_summary(gate):
            return True
    if _is_pending_gate_summary(issue.get("pending_gate")):
        return True
    return str(issue.get("status", "")).strip().lower() == "pending_gate"


def _is_non_passing_grade(raw_grade: object) -> bool:
    """Return True when a grade field is present, non-empty, and not in A+/A/A-."""
    if raw_grade is None:
        return False
    grade_norm = str(raw_grade).strip().upper()
    return bool(grade_norm) and grade_norm not in PASSING_RC_GRADES


def _is_non_passing_verdict(raw: object) -> bool:
    """Return True when a verdict/decision field is non-empty and not in passing allowlist."""
    if raw is None:
        return False
    norm = str(raw).strip().lower()
    return bool(norm) and norm not in _PASSING_GATE_VERDICTS


def _has_rejected_gate_verdict(
    payload: dict[str, Any],
    *,
    expected_execution_id: str | None = None,
) -> bool:
    """Fail closed if any verdict/decision is non-empty and outside _PASSING_GATE_VERDICTS."""
    top_verdict = str(payload.get("verdict") or "").strip().lower()
    has_feedback = "comment" in payload or "findings" in payload
    top_rejected = (
        _is_non_passing_verdict(payload.get("verdict"))
        or _is_non_passing_verdict(payload.get("decision"))
        or payload.get("passed") is False
        or _is_non_passing_grade(payload.get("grade"))
        or (has_feedback and top_verdict not in _PASSING_GATE_VERDICTS)
        or str(payload.get("gate_status") or "").strip().lower() in _REJECTED_GATE_STATES
    )
    if top_rejected:
        return True
    gate = payload.get("gate")
    if isinstance(gate, str):
        return gate.strip().lower() in _REJECTED_GATE_STATES
    if isinstance(gate, dict) and (
        _is_non_passing_verdict(gate.get("verdict"))
        or _is_non_passing_verdict(gate.get("decision"))
        or str(gate.get("status") or "").strip().lower() in _REJECTED_GATE_STATES
        or gate.get("passed") is False
        or _is_non_passing_grade(gate.get("grade"))
    ):
        return True
    latest = payload.get("latest_gate_verdict")
    if isinstance(latest, dict):
        if expected_execution_id:
            latest_exec_id = str(latest.get("execution_id") or "").strip()
            if latest_exec_id != expected_execution_id:
                return False
        if (
            _is_non_passing_verdict(latest.get("decision"))
            or _is_non_passing_verdict(latest.get("verdict"))
            or _is_non_passing_grade(latest.get("grade"))
        ):
            return True
    return False


@dataclass(frozen=True, slots=True)
class _PollTarget:
    """Target parameters for polling an async transition gate until settlement."""

    project: str
    ticket_key: str
    poll_seconds: int
    expected_execution_id: str | None = None
    target_state: str = "Done"


def _poll_until_gate_settles(  # noqa: PLR0913
    client: McpHttpClient,
    *,
    project: str,
    ticket_key: str,
    poll_seconds: int,
    sleep_fn: Callable[[float], None],
    expected_execution_id: str | None = None,
    target_state: str = "Done",
) -> str:
    """Wait for pending gate to clear, then read lod='full' and return 'done' or 'bounced'."""
    target = _PollTarget(
        project=project,
        ticket_key=ticket_key,
        poll_seconds=poll_seconds,
        expected_execution_id=expected_execution_id,
        target_state=target_state,
    )
    return _poll_target_until_settled(client, target, sleep_fn)


def _poll_target_until_settled(
    client: McpHttpClient,
    target: _PollTarget,
    sleep_fn: Callable[[float], None],
) -> str:
    """Poll search_tickets(gate_status='pending') then read_ticket(lod='full')."""
    target_norm = target.target_state.strip().lower()
    for _ in range(_MAX_PENDING_POLLS):
        sleep_fn(float(target.poll_seconds))
        if _is_ticket_pending_in_search(
            client, project=target.project, ticket_key=target.ticket_key
        ):
            continue
        ticket = client.call_tool("read_ticket", {"identifier": target.ticket_key, "lod": "full"})
        _assert_structured_response(ticket, "read_ticket")
        if _is_gate_pending_ticket(ticket):
            continue
        if _has_rejected_gate_verdict(ticket, expected_execution_id=target.expected_execution_id):
            return "bounced"
        state_name = _extract_state_name(ticket)
        return "done" if state_name.lower() == target_norm else "bounced"
    return "bounced"


def _build_complete_work_args(*, ticket_key: str, qa_root: Path) -> dict[str, Any]:
    """Build complete_work payload without RC report smuggling or fabricated CI URLs."""
    artifacts, ci_url, rc_info, rc_body = discover_qa_artifacts(qa_root, ticket_key)
    has_valid_rc = rc_info is not None and rc_body is not None
    filtered_artifacts = (
        artifacts
        if has_valid_rc
        else [item for item in artifacts if not item.lower().endswith("/reality-checker-report.md")]
    )
    summary_text = (
        f"Overnight gate-queue drain for {ticket_key}: validated Reality Checker report "
        f"(verdict={rc_info['verdict']}, grade={rc_info['grade']}; "
        f"artifacts: {len(filtered_artifacts)} under docs/qa/{ticket_key}/)."
        if has_valid_rc and rc_info is not None
        else (
            f"Overnight gate-queue drain for {ticket_key} "
            f"(artifacts: {len(filtered_artifacts)} under docs/qa/{ticket_key}/)."
        )
    )
    args: dict[str, Any] = {
        "identifier": ticket_key,
        "summary": summary_text,
    }
    if filtered_artifacts and ci_url is not None:
        proof: dict[str, Any] = {
            "ci_run_url": ci_url,
            "artifacts": filtered_artifacts,
        }
        if has_valid_rc:
            proof["reality_checker"] = rc_info
        args["verification_proof"] = proof
    return args


def _save_ticket_outcome(  # noqa: PLR0913
    state: dict[str, Any],
    state_path: Path,
    ticket_key: str,
    entry: dict[str, Any],
    *,
    status: str,
    retries: int,
    last_error: str | None = None,
) -> None:
    """Persist updated ticket lifecycle status and retry counter atomically."""
    entry["status"] = status
    entry["retries"] = retries
    if last_error is not None:
        entry["last_error"] = last_error
    state["tickets"][ticket_key] = entry
    save_state_file_atomic(state_path, state)


def _transition_ticket_to_in_progress(
    client: McpHttpClient,
    ticket_key: str,
    config: DrainConfig,
    state: dict[str, Any],
    sleep_fn: Callable[[float], None],
) -> bool:
    """Transition Cancelled -> In Progress and return True if ready to proceed."""
    entry = dict(state["tickets"].get(ticket_key, {}))
    retries = int(entry.get("retries", 0))
    try:
        trans_res = client.call_tool(
            "transition_ticket",
            {"identifier": ticket_key, "to_state": "In Progress"},
        )
    except McpToolError as exc:
        _save_ticket_outcome(
            state,
            config.state_path,
            ticket_key,
            entry,
            status="bounced",
            retries=retries + 1,
            last_error=client.redact(str(exc)),
        )
        return False
    _assert_structured_response(trans_res, "transition_ticket")
    _save_ticket_outcome(
        state, config.state_path, ticket_key, entry, status="in_progress", retries=retries
    )
    if _is_gate_pending_ticket(trans_res):
        target = _PollTarget(
            project=config.project,
            ticket_key=ticket_key,
            poll_seconds=config.poll_seconds,
            expected_execution_id=_extract_execution_id(trans_res),
            target_state="In Progress",
        )
        if _poll_target_until_settled(client, target, sleep_fn) != "done":
            _save_ticket_outcome(
                state,
                config.state_path,
                ticket_key,
                entry,
                status="bounced",
                retries=retries + 1,
                last_error="transition_gate_rejected",
            )
            return False
    elif _has_rejected_gate_verdict(trans_res):
        _save_ticket_outcome(
            state,
            config.state_path,
            ticket_key,
            entry,
            status="bounced",
            retries=retries + 1,
            last_error="transition_gate_rejected",
        )
        return False
    return True


def _process_single_ticket(
    client: McpHttpClient,
    ticket_key: str,
    config: DrainConfig,
    state: dict[str, Any],
    sleep_fn: Callable[[float], None],
) -> str:
    """Drain one ticket through transition -> strip prefix -> complete_work -> poll."""
    tickets_state: dict[str, Any] = state["tickets"]
    entry = dict(tickets_state.get(ticket_key, {}))
    retries = int(entry.get("retries", 0))

    _wait_for_no_pending_gates(
        client,
        project=config.project,
        poll_seconds=config.poll_seconds,
        sleep_fn=sleep_fn,
    )
    if not _transition_ticket_to_in_progress(client, ticket_key, config, state, sleep_fn):
        return "bounced"

    try:
        fresh = client.call_tool("read_ticket", {"identifier": ticket_key, "lod": "low"})
    except McpToolError as exc:
        _save_ticket_outcome(
            state,
            config.state_path,
            ticket_key,
            entry,
            status="bounced",
            retries=retries + 1,
            last_error=client.redact(str(exc)),
        )
        return "bounced"
    _assert_structured_response(fresh, "read_ticket")
    current_summary = _extract_summary(fresh)
    new_summary = strip_leading_prefix(current_summary, config.prefixes)
    if new_summary and new_summary != current_summary:
        try:
            update_res = client.call_tool(
                "update_ticket",
                {"identifier": ticket_key, "summary": new_summary},
            )
        except McpToolError as exc:
            _save_ticket_outcome(
                state,
                config.state_path,
                ticket_key,
                entry,
                status="bounced",
                retries=retries + 1,
                last_error=client.redact(str(exc)),
            )
            return "bounced"
        _assert_structured_response(update_res, "update_ticket")

    complete_args = _build_complete_work_args(ticket_key=ticket_key, qa_root=config.qa_root)
    try:
        res = client.call_tool("complete_work", complete_args)
    except McpToolError as exc:
        _save_ticket_outcome(
            state,
            config.state_path,
            ticket_key,
            entry,
            status="bounced",
            retries=retries + 1,
            last_error=client.redact(str(exc)),
        )
        return "bounced"

    outcome: str
    if _is_gate_pending_ticket(res):
        target = _PollTarget(
            project=config.project,
            ticket_key=ticket_key,
            poll_seconds=config.poll_seconds,
            expected_execution_id=_extract_execution_id(res),
        )
        outcome = _poll_target_until_settled(client, target, sleep_fn)
    elif _has_rejected_gate_verdict(res):
        outcome = "bounced"
    elif _extract_state_name(res).lower() == "done":
        outcome = "done"
    else:
        outcome = "bounced"

    _save_ticket_outcome(
        state,
        config.state_path,
        ticket_key,
        entry,
        status="done" if outcome == "done" else "bounced",
        retries=retries if outcome == "done" else retries + 1,
    )
    return outcome


def drain_queue(
    client: McpHttpClient,
    config: DrainConfig,
    *,
    sleep_fn: Callable[[float], None] = time.sleep,
) -> DrainSummary:
    """Execute dry-run planning or serialized live gate-queue draining."""
    state: dict[str, Any] = (
        {"version": 1, "project": config.project, "tickets": {}}
        if config.dry_run
        else load_state_file(config.state_path, project=config.project)
    )

    candidates = _fetch_cancelled_candidates(
        client,
        project=config.project,
        prefixes=config.prefixes,
    )

    summary = DrainSummary(
        mode="dry-run" if config.dry_run else "live",
        project=config.project,
        total_candidates=len(candidates),
    )

    processed = 0
    for candidate in candidates:
        key = str(candidate.get("key", "")).strip()
        raw_summary = _extract_summary(candidate)
        stripped = strip_leading_prefix(raw_summary, config.prefixes)
        has_rc = has_reality_checker_report(config.qa_root, key)
        seq = extract_sequence_number(key)

        if config.dry_run:
            if config.limit is not None and len(summary.plan) >= config.limit:
                break
            action = "drain" if (has_rc or config.allow_missing_rc_report) else "skip"
            reason = "" if action == "drain" else "missing_reality_checker_report"
            summary.plan.append(
                DrainPlanItem(
                    key=key,
                    sequence=seq,
                    summary=raw_summary,
                    stripped_summary=stripped,
                    has_rc_report=has_rc,
                    action=action,
                    reason=reason,
                )
            )
            if action == "skip":
                summary.skipped += 1
            continue

        tickets_state: dict[str, Any] = state["tickets"]
        existing = tickets_state.get(key, {})
        if isinstance(existing, dict) and existing.get("status") in {"done", "skipped"}:
            summary.skipped += 1
            continue
        if config.limit is not None and processed >= config.limit:
            break
        retries = int(existing.get("retries", 0)) if isinstance(existing, dict) else 0
        if retries >= config.max_retries:
            tickets_state[key] = {
                "status": "skipped",
                "retries": retries,
                "reason": "max_retries_exceeded",
            }
            save_state_file_atomic(config.state_path, state)
            summary.skipped += 1
            continue
        if not has_rc and not config.allow_missing_rc_report:
            tickets_state[key] = {
                "status": "skipped",
                "retries": retries,
                "reason": "missing_reality_checker_report",
            }
            save_state_file_atomic(config.state_path, state)
            summary.skipped += 1
            continue

        processed += 1
        outcome = _process_single_ticket(client, key, config, state, sleep_fn)
        if outcome == "done":
            summary.done += 1
        else:
            summary.bounced += 1

    return summary


def build_argument_parser() -> argparse.ArgumentParser:
    """Construct CLI argument parser."""
    parser = argparse.ArgumentParser(
        description="Serialized overnight drainer for [DONE]/[done] tickets in Cancelled.",
    )
    parser.add_argument("--base-url", default=DEFAULT_BASE_URL)
    parser.add_argument("--project", default=DEFAULT_PROJECT)
    parser.add_argument("--prefix", default=",".join(DEFAULT_PREFIXES))
    parser.add_argument("--dry-run", action="store_true")
    parser.add_argument("--max-retries", type=int, default=DEFAULT_MAX_RETRIES)
    parser.add_argument("--state-file", default=DEFAULT_STATE_FILE)
    parser.add_argument("--token-env", default=DEFAULT_TOKEN_ENV)
    parser.add_argument("--poll-seconds", type=int, default=DEFAULT_POLL_SECONDS)
    parser.add_argument("--limit", type=int, default=None)
    parser.add_argument("--qa-root", default=DEFAULT_QA_ROOT)
    parser.add_argument("--allow-missing-rc-report", action="store_true", default=False)
    return parser


def _summary_to_json(summary: DrainSummary) -> str:
    """Serialize DrainSummary to deterministic JSON output."""
    payload: dict[str, Any] = {
        "mode": summary.mode,
        "project": summary.project,
        "total_candidates": summary.total_candidates,
        "done": summary.done,
        "bounced": summary.bounced,
        "skipped": summary.skipped,
        "plan": [
            {
                "key": item.key,
                "sequence": item.sequence,
                "summary": item.summary,
                "stripped_summary": item.stripped_summary,
                "has_rc_report": item.has_rc_report,
                "action": item.action,
                "reason": item.reason,
            }
            for item in summary.plan
        ],
    }
    return json.dumps(payload, indent=2) + "\n"


def main(argv: Sequence[str] | None = None) -> int:
    """CLI entry point returning 0 on success and non-zero on error."""
    parser = build_argument_parser()
    args = parser.parse_args(list(argv) if argv is not None else None)

    try:
        base_url = validate_base_url(args.base_url)
        token_env = validate_token_env(args.token_env)
        config = DrainConfig(
            project=validate_project(args.project),
            prefixes=validate_prefixes(args.prefix),
            dry_run=bool(args.dry_run),
            max_retries=validate_max_retries(args.max_retries),
            state_path=validate_state_file_path(args.state_file),
            poll_seconds=validate_poll_seconds(args.poll_seconds),
            limit=validate_limit(args.limit),
            qa_root=validate_qa_root(args.qa_root),
            allow_missing_rc_report=bool(args.allow_missing_rc_report),
        )
    except ConfigValidationError as exc:
        sys.stderr.write(f"Configuration error: {exc}\n")
        return 2

    raw_token = os.environ.get(token_env, "")
    if not raw_token:
        sys.stderr.write(f"Missing bearer token in environment variable {token_env}\n")
        return 2

    try:
        token = validate_bearer_token(raw_token)
    except ConfigValidationError as exc:
        sys.stderr.write(f"Configuration error: {exc}\n")
        return 2

    client = McpHttpClient(base_url=base_url, token=token)
    try:
        summary = drain_queue(client, config)
    except DrainQueueError as exc:
        sys.stderr.write(f"Error: {client.redact(str(exc))}\n")
        return 1

    sys.stdout.write(_summary_to_json(summary))
    return 0


if __name__ == "__main__":  # pragma: no cover
    sys.exit(main())
