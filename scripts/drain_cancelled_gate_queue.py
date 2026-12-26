# Copyright 2026 Kanban Platform Contributors
# Apache-2.0 License. See LICENSE for details.
"""Serialized overnight drainer for [DONE]/[done] tickets staged in Cancelled.

This stdlib-only CLI drains Cancelled tickets containing a queue prefix
(default: ``[DONE]`` or ``[done]``) strictly one at a time against the local
``agency-reality-checker-done-gate`` via the Kanban MCP HTTP JSON-RPC endpoint.
"""

from __future__ import annotations

import argparse
import json
import os
import re
import secrets
import sys
import tempfile
import time
import urllib.error
import urllib.parse
import urllib.request
from dataclasses import dataclass, field
from pathlib import Path
from typing import TYPE_CHECKING, Any, Final, override

if TYPE_CHECKING:
    import http.client
    from collections.abc import Callable, Sequence

__all__ = [
    "DEFAULT_BASE_URL",
    "DEFAULT_MAX_RETRIES",
    "DEFAULT_POLL_SECONDS",
    "DEFAULT_PREFIXES",
    "DEFAULT_PROJECT",
    "DEFAULT_QA_ROOT",
    "DEFAULT_STATE_FILE",
    "DEFAULT_TOKEN_ENV",
    "DrainConfig",
    "DrainPlanItem",
    "DrainSummary",
    "McpHttpClient",
    "McpToolError",
    "McpTransportError",
    "NoRedirectHandler",
    "build_argument_parser",
    "discover_qa_artifacts",
    "drain_queue",
    "extract_sequence_number",
    "load_state_file",
    "main",
    "redact_secrets",
    "save_state_file_atomic",
    "strip_leading_prefix",
    "validate_base_url",
    "validate_poll_seconds",
    "validate_qa_root",
    "validate_state_file_path",
]

DEFAULT_BASE_URL: Final[str] = "https://k.hackedyour.info/mcp/agent"
DEFAULT_PROJECT: Final[str] = "KAN"
DEFAULT_PREFIXES: Final[tuple[str, ...]] = ("[DONE]", "[done]")
DEFAULT_MAX_RETRIES: Final[int] = 3
DEFAULT_STATE_FILE: Final[str] = ".local/gate-queue-state.json"
DEFAULT_TOKEN_ENV: Final[str] = "KANBAN_MCP_TOKEN"  # noqa: S105 - env var name, not a secret
DEFAULT_POLL_SECONDS: Final[int] = 30
DEFAULT_QA_ROOT: Final[str] = "docs/qa"

MIN_POLL_SECONDS: Final[int] = 5
MAX_POLL_SECONDS: Final[int] = 300
HTTP_TIMEOUT_SECONDS: Final[float] = 60.0
MAX_RESPONSE_BYTES: Final[int] = 4 * 1024 * 1024
MAX_HTTP_RETRIES: Final[int] = 5
BACKOFF_BASE_SECONDS: Final[float] = 1.0
BACKOFF_CAP_SECONDS: Final[float] = 30.0
MAX_RETRY_AFTER_SECONDS: Final[float] = 60.0
MAX_ARTIFACTS: Final[int] = 50
SEARCH_PAGE_LIMIT: Final[int] = 50
STATE_FILE_MODE: Final[int] = 0o600
STATE_DIR_MODE: Final[int] = 0o700
RETRYABLE_HTTP_CODES: Final[frozenset[int]] = frozenset({429, 503})
LOOPBACK_HOSTS: Final[frozenset[str]] = frozenset({"127.0.0.1", "localhost", "::1"})

_ASCII_SPACE: Final[int] = 32
_ASCII_DEL: Final[int] = 127
_SURROGATE_MIN: Final[int] = 0xD800
_SURROGATE_MAX: Final[int] = 0xDFFF
_SEQ_NO_SORT_FALLBACK: Final[int] = 10**18
_KEY_SEQ_RE: Final[re.Pattern[str]] = re.compile(r"^[A-Z][A-Z0-9]{1,9}-([0-9]+)$")
_PROJECT_RE: Final[re.Pattern[str]] = re.compile(r"^[A-Z][A-Z0-9]{1,9}$")
_ENV_NAME_RE: Final[re.Pattern[str]] = re.compile(r"^[A-Za-z_][A-Za-z0-9_]*$")
_ARTIFACT_NAME_RE: Final[re.Pattern[str]] = re.compile(r"^[A-Za-z0-9._/-]{1,200}$")
_CI_URL_RE: Final[re.Pattern[str]] = re.compile(
    r"https://[A-Za-z0-9\-._~:/?#$!&*+,;=]{1,2048}"
)
_RC_VERDICT_RE: Final[re.Pattern[str]] = re.compile(
    r"\bverdict\b\s*[:=]\s*(READY|NEEDS_WORK)\b", re.IGNORECASE
)
_RC_GRADE_RE: Final[re.Pattern[str]] = re.compile(
    r"\bgrade\b\s*[:=]\s*([A-F][+-]?)\b", re.IGNORECASE
)
_PROOF_SCAN_FILES: Final[frozenset[str]] = frozenset(
    {
        "build-check.txt",
        "unit-test-results.txt",
        "message-to-reality-checker.md",
        "reality-checker-report.md",
    }
)
_DEFAULT_CI_RUN_URL: Final[str] = "https://dash.hackedyour.info/"
_MAX_PENDING_POLLS: Final[int] = 2880
_SYS_RANDOM: Final[secrets.SystemRandom] = secrets.SystemRandom()


class DrainQueueError(Exception):
    """Base error for the Cancelled gate-queue drainer."""


class ConfigValidationError(DrainQueueError, ValueError):
    """Raised when CLI flags, paths, or URLs fail security validation."""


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


def _validate_clean_text(raw: str, *, label: str) -> str:
    """Reject empty strings, ASCII control characters, and UTF-16 surrogates."""
    if not raw or not raw.strip():
        msg = f"Empty value supplied for {label}"
        raise ConfigValidationError(msg)
    for ch in raw:
        code = ord(ch)
        if _SURROGATE_MIN <= code <= _SURROGATE_MAX:
            msg = f"UTF-16 surrogate character rejected in {label}"
            raise ConfigValidationError(msg)
        if code < _ASCII_SPACE or code == _ASCII_DEL:
            msg = f"Control character rejected in {label}"
            raise ConfigValidationError(msg)
    return raw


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
    if not _PROJECT_RE.match(clean):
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
            f"--poll-seconds must be between {MIN_POLL_SECONDS} and "
            f"{MAX_POLL_SECONDS}, got {value}"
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
    if not _ENV_NAME_RE.match(clean):
        msg = f"Invalid environment variable name for --token-env: {clean!r}"
        raise ConfigValidationError(msg)
    return clean


def validate_state_file_path(raw_path: str, *, cwd: Path | None = None) -> Path:
    """Validate --state-file path: no traversal, no symlinks, no control chars."""
    clean = _validate_clean_text(raw_path, label="--state-file")
    path_obj = Path(clean)
    if ".." in path_obj.parts:
        msg = f"Directory traversal '..' rejected in --state-file: {clean}"
        raise ConfigValidationError(msg)
    base_dir = cwd if cwd is not None else Path.cwd()
    candidate = path_obj if path_obj.is_absolute() else base_dir / path_obj
    _reject_symlink_components(candidate, label="--state-file")
    if not path_obj.is_absolute():
        real_base = Path(os.path.realpath(base_dir))
        real_parent = Path(os.path.realpath(candidate.parent))
        if real_parent != real_base and real_base not in real_parent.parents:
            msg = f"--state-file escapes working directory: {clean}"
            raise ConfigValidationError(msg)
    return candidate


def validate_qa_root(raw_path: str, *, cwd: Path | None = None) -> Path:
    """Validate --qa-root path: no traversal, no symlinks, no escapes."""
    clean = _validate_clean_text(raw_path, label="--qa-root")
    path_obj = Path(clean)
    if ".." in path_obj.parts:
        msg = f"Directory traversal '..' rejected in --qa-root: {clean}"
        raise ConfigValidationError(msg)
    base_dir = cwd if cwd is not None else Path.cwd()
    candidate = path_obj if path_obj.is_absolute() else base_dir / path_obj
    _reject_symlink_components(candidate, label="--qa-root")
    if not path_obj.is_absolute():
        real_base = Path(os.path.realpath(base_dir))
        real_target = Path(os.path.realpath(candidate))
        if real_target != real_base and real_base not in real_target.parents:
            msg = f"--qa-root escapes working directory: {clean}"
            raise ConfigValidationError(msg)
    return candidate


def _resolve_ticket_qa_dir(qa_root: Path, ticket_key: str) -> Path | None:
    """Return validated QA directory for ticket_key, or None if missing/unsafe."""
    if not _KEY_SEQ_RE.match(ticket_key):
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
    """Check whether docs/qa/<KEY>/reality-checker-report.md exists safely."""
    ticket_dir = _resolve_ticket_qa_dir(qa_root, ticket_key)
    if ticket_dir is None:
        return False
    report_path = ticket_dir / "reality-checker-report.md"
    if report_path.is_symlink() or not report_path.is_file():
        return False
    real_dir = Path(os.path.realpath(ticket_dir))
    real_report = Path(os.path.realpath(report_path))
    return real_report.parent == real_dir


def _scan_proof_metadata(
    file_path: Path,
    ci_url: str | None,
    rc_info: dict[str, str] | None,
) -> tuple[str | None, dict[str, str] | None]:
    """Extract CI run URL and Reality Checker verdict/grade from QA proof files."""
    if file_path.name not in _PROOF_SCAN_FILES:
        return (ci_url, rc_info)
    try:
        content = file_path.read_text(encoding="utf-8", errors="replace")
    except OSError:
        return (ci_url, rc_info)
    if ci_url is None:
        url_match = _CI_URL_RE.search(content)
        if url_match is not None:
            ci_url = url_match.group(0)
    if file_path.name == "reality-checker-report.md" and rc_info is None:
        v_match = _RC_VERDICT_RE.search(content)
        g_match = _RC_GRADE_RE.search(content)
        if v_match and g_match:
            rc_info = {
                "verdict": v_match.group(1).upper(),
                "grade": g_match.group(1).upper(),
            }
    return (ci_url, rc_info)


def discover_qa_artifacts(
    qa_root: Path,
    ticket_key: str,
) -> tuple[list[str], str | None, dict[str, str] | None]:
    """Discover safe QA artifact paths, optional CI run URL, and RC verdict/grade."""
    ticket_dir = _resolve_ticket_qa_dir(qa_root, ticket_key)
    if ticket_dir is None:
        return ([], None, None)

    real_dir = Path(os.path.realpath(ticket_dir))
    artifacts: list[str] = []
    ci_url: str | None = None
    rc_info: dict[str, str] | None = None

    for root, dirs, files in os.walk(ticket_dir, followlinks=False):
        root_path = Path(root)
        dirs[:] = sorted(d for d in dirs if not (root_path / d).is_symlink())
        for filename in sorted(files):
            file_path = root_path / filename
            if file_path.is_symlink() or not file_path.is_file():
                continue
            real_file = Path(os.path.realpath(file_path))
            if real_dir not in real_file.parents:
                continue
            rel = file_path.relative_to(ticket_dir).as_posix()
            if not _ARTIFACT_NAME_RE.match(rel):
                continue
            if len(artifacts) < MAX_ARTIFACTS:
                artifacts.append(f"docs/qa/{ticket_key}/{rel}")
            ci_url, rc_info = _scan_proof_metadata(file_path, ci_url, rc_info)

    return (artifacts, ci_url, rc_info)


def extract_sequence_number(ticket_key: str) -> int:
    """Extract numeric sequence suffix from a ticket key like KAN-910."""
    match = _KEY_SEQ_RE.match(ticket_key.strip())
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


def load_state_file(state_path: Path, *, project: str) -> dict[str, Any]:
    """Load and validate the persisted state file, failing closed on corruption."""
    if not state_path.exists():
        return {"version": 1, "project": project, "tickets": {}}
    try:
        raw_text = state_path.read_text(encoding="utf-8")
        data = json.loads(raw_text)
    except (OSError, UnicodeDecodeError, json.JSONDecodeError) as exc:
        msg = f"Corrupt or unreadable state file {state_path}: {exc}"
        raise CorruptStateError(msg) from exc

    if not isinstance(data, dict):
        msg = f"Corrupt state file {state_path}: top-level JSON must be an object"
        raise CorruptStateError(msg)
    tickets = data.get("tickets")
    if not isinstance(tickets, dict):
        msg = f"Corrupt state file {state_path}: 'tickets' must be an object"
        raise CorruptStateError(msg)
    return data


def save_state_file_atomic(state_path: Path, state: dict[str, Any]) -> None:
    """Atomically write state JSON to disk with 0600 permissions."""
    state_path.parent.mkdir(parents=True, exist_ok=True, mode=STATE_DIR_MODE)
    payload = json.dumps(state, indent=2, sort_keys=True) + "\n"
    fd, tmp_name = tempfile.mkstemp(
        prefix=".gate-queue-state-",
        suffix=".tmp",
        dir=str(state_path.parent),
    )
    tmp_path = Path(tmp_name)
    try:
        tmp_path.chmod(STATE_FILE_MODE)
        with os.fdopen(fd, "w", encoding="utf-8") as handle:
            handle.write(payload)
            handle.flush()
            os.fsync(handle.fileno())
        tmp_path.replace(state_path)
        state_path.chmod(STATE_FILE_MODE)
    except BaseException:
        tmp_path.unlink(missing_ok=True)
        raise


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
        data_lines = [
            line[5:].lstrip() for line in block.split("\n") if line.startswith("data:")
        ]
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
    """Parse MCP content[].text items into a result dictionary."""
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
        self._token = token
        self.timeout = timeout
        self.max_response_bytes = max_response_bytes
        self._sleep_fn = sleep_fn
        self._request_id = 0
        self.session_id: str | None = None
        self.opener = urllib.request.build_opener(NoRedirectHandler())

    def _decode_response(
        self,
        raw_bytes: bytes,
        content_type: str,
        tool_name: str,
        req_id: int,
    ) -> dict[str, Any]:
        """Decode bounded HTTP response body (JSON or SSE) into tool result."""
        if len(raw_bytes) > self.max_response_bytes:
            msg = f"MCP response exceeded {self.max_response_bytes} bytes for {tool_name}"
            raise McpTransportError(msg)
        raw_text = raw_bytes.decode("utf-8", errors="replace")
        if "text/event-stream" in content_type or raw_text.lstrip().startswith(("event:", "data:")):
            rpc_payload = _parse_sse_jsonrpc(raw_text, req_id)
        else:
            try:
                parsed = json.loads(raw_text)
            except json.JSONDecodeError as exc:
                msg = f"Invalid JSON from MCP server: {exc}"
                raise McpTransportError(msg) from exc
            if not isinstance(parsed, dict):
                msg = "MCP JSON-RPC response must be a JSON object"
                raise McpTransportError(msg)
            rpc_payload = parsed
        return _extract_mcp_tool_result(rpc_payload, self._token)

    def _send_once(self, body: bytes, tool_name: str, req_id: int) -> dict[str, Any]:
        """Execute a single HTTP POST request to the MCP endpoint."""
        headers = {
            "Content-Type": "application/json",
            "Accept": "application/json, text/event-stream",
            "Authorization": f"Bearer {self._token}",
        }
        if self.session_id is not None:
            headers["Mcp-Session-Id"] = self.session_id

        req = urllib.request.Request(  # noqa: S310 - scheme validated in validate_base_url
            self.base_url,
            data=body,
            headers=headers,
            method="POST",
        )
        with self.opener.open(req, timeout=self.timeout) as resp:
            sid = resp.headers.get("Mcp-Session-Id")
            if sid:
                self.session_id = sid
            content_type = str(resp.headers.get("Content-Type", "")).lower()
            raw_bytes = resp.read(self.max_response_bytes + 1)
            return self._decode_response(raw_bytes, content_type, tool_name, req_id)

    def call_tool(self, tool_name: str, arguments: dict[str, Any]) -> dict[str, Any]:
        """Invoke an MCP tool with bounded 429/503 exponential backoff and jitter."""
        self._request_id += 1
        req_id = self._request_id
        body = json.dumps(
            {
                "jsonrpc": "2.0",
                "id": req_id,
                "method": "tools/call",
                "params": {"name": tool_name, "arguments": arguments},
            }
        ).encode("utf-8")

        for attempt in range(MAX_HTTP_RETRIES + 1):
            try:
                return self._send_once(body, tool_name, req_id)
            except urllib.error.HTTPError as exc:
                if exc.code in RETRYABLE_HTTP_CODES and attempt < MAX_HTTP_RETRIES:
                    delay = self._compute_backoff(attempt, exc.headers.get("Retry-After"))
                    self._sleep_fn(delay)
                    continue
                err_msg = redact_secrets(
                    f"HTTP {exc.code} calling {tool_name}: {exc.reason}",
                    self._token,
                )
                raise McpTransportError(err_msg) from exc
            except urllib.error.URLError as exc:
                err_msg = redact_secrets(
                    f"Network error calling {tool_name}: {exc.reason}",
                    self._token,
                )
                raise McpTransportError(err_msg) from exc

        msg = f"Exhausted {MAX_HTTP_RETRIES} retries calling {tool_name}"
        raise McpTransportError(msg)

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


def _fetch_cancelled_candidates(
    client: McpHttpClient,
    *,
    project: str,
    prefixes: Sequence[str],
) -> list[dict[str, Any]]:
    """Fetch and sort Cancelled tickets matching any leading queue prefix."""
    matches: list[dict[str, Any]] = []
    seen_keys: set[str] = set()
    cursor: str | None = None

    while True:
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
        items = res.get("items", [])
        if not isinstance(items, list):
            break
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
        next_cursor = res.get("next_cursor") or res.get("cursor")
        if not next_cursor or not items:
            break
        cursor = str(next_cursor)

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
    """Enforce concurrency = 1 by waiting until gate_status='pending' total == 0."""
    for _ in range(_MAX_PENDING_POLLS):
        res = client.call_tool(
            "search_tickets",
            {
                "project": project,
                "gate_status": "pending",
                "lod": "low",
                "limit": 10,
            },
        )
        total = int(res.get("total", 0) or 0)
        items = res.get("items", [])
        has_items = isinstance(items, list) and len(items) > 0
        if total == 0 and not has_items:
            return
        sleep_fn(float(poll_seconds))
    msg = f"Timed out waiting for pending gates in project {project} to clear"
    raise McpTransportError(msg)


def _is_gate_pending_ticket(issue: dict[str, Any]) -> bool:
    """Return True if a read_ticket payload indicates an active pending gate."""
    gate_status = str(issue.get("gate_status", "")).strip().lower()
    if gate_status == "pending":
        return True
    gate = issue.get("gate")
    if isinstance(gate, dict):
        status = str(gate.get("status", "")).strip().lower()
        if status == "pending":
            return True
    return str(issue.get("status", "")).strip().lower() == "pending_gate"


def _poll_until_gate_settles(
    client: McpHttpClient,
    *,
    ticket_key: str,
    poll_seconds: int,
    sleep_fn: Callable[[float], None],
) -> str:
    """Poll read_ticket until gate settles; return 'done' or 'bounced'."""
    for _ in range(_MAX_PENDING_POLLS):
        sleep_fn(float(poll_seconds))
        ticket = client.call_tool("read_ticket", {"identifier": ticket_key, "lod": "low"})
        if _is_gate_pending_ticket(ticket):
            continue
        state_name = _extract_state_name(ticket)
        return "done" if state_name.lower() == "done" else "bounced"
    return "bounced"


def _build_complete_work_args(*, ticket_key: str, qa_root: Path) -> dict[str, Any]:
    """Build complete_work payload with hydrated verification_proof if artifacts exist."""
    artifacts, ci_url, rc_info = discover_qa_artifacts(qa_root, ticket_key)
    args: dict[str, Any] = {
        "identifier": ticket_key,
        "summary": (
            f"Overnight gate-queue drain for {ticket_key} "
            f"(artifacts: {len(artifacts)} under docs/qa/{ticket_key}/)."
        ),
    }
    if artifacts:
        proof: dict[str, Any] = {
            "ci_run_url": ci_url or _DEFAULT_CI_RUN_URL,
            "artifacts": artifacts,
        }
        if rc_info is not None:
            proof["reality_checker"] = rc_info
        args["verification_proof"] = proof
    return args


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

    client.call_tool(
        "transition_ticket",
        {"identifier": ticket_key, "to_state": "In Progress"},
    )
    entry["status"] = "in_progress"
    entry["retries"] = retries
    tickets_state[ticket_key] = entry
    save_state_file_atomic(config.state_path, state)

    fresh = client.call_tool("read_ticket", {"identifier": ticket_key, "lod": "low"})
    current_summary = _extract_summary(fresh)
    new_summary = strip_leading_prefix(current_summary, config.prefixes)
    if new_summary and new_summary != current_summary:
        client.call_tool(
            "update_ticket",
            {"identifier": ticket_key, "summary": new_summary},
        )

    complete_args = _build_complete_work_args(ticket_key=ticket_key, qa_root=config.qa_root)
    try:
        res = client.call_tool("complete_work", complete_args)
    except McpToolError as exc:
        entry["status"] = "bounced"
        entry["retries"] = retries + 1
        entry["last_error"] = str(exc)
        tickets_state[ticket_key] = entry
        save_state_file_atomic(config.state_path, state)
        return "bounced"

    outcome: str
    if str(res.get("status", "")).lower() == "pending_gate":
        outcome = _poll_until_gate_settles(
            client,
            ticket_key=ticket_key,
            poll_seconds=config.poll_seconds,
            sleep_fn=sleep_fn,
        )
    elif _extract_state_name(res).lower() == "done":
        outcome = "done"
    else:
        outcome = "bounced"

    if outcome == "done":
        entry["status"] = "done"
        entry["retries"] = retries
    else:
        entry["status"] = "bounced"
        entry["retries"] = retries + 1
    tickets_state[ticket_key] = entry
    save_state_file_atomic(config.state_path, state)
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
    if config.limit is not None:
        candidates = candidates[: config.limit]

    summary = DrainSummary(
        mode="dry-run" if config.dry_run else "live",
        project=config.project,
        total_candidates=len(candidates),
    )

    for candidate in candidates:
        key = str(candidate.get("key", "")).strip()
        raw_summary = _extract_summary(candidate)
        stripped = strip_leading_prefix(raw_summary, config.prefixes)
        has_rc = has_reality_checker_report(config.qa_root, key)
        seq = extract_sequence_number(key)

        if config.dry_run:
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

    token = os.environ.get(token_env, "").strip()
    if not token:
        sys.stderr.write(f"Missing bearer token in environment variable {token_env}\n")
        return 2

    client = McpHttpClient(base_url=base_url, token=token)
    try:
        summary = drain_queue(client, config)
    except DrainQueueError as exc:
        sys.stderr.write(f"Error: {redact_secrets(str(exc), token)}\n")
        return 1

    sys.stdout.write(_summary_to_json(summary))
    return 0


if __name__ == "__main__":
    sys.exit(main())
