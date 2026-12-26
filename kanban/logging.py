# Copyright 2026 Kanban Platform Contributors
# Apache-2.0 License. See LICENSE for details.
"""Standardized semantic emoji logging system (👍 / ⛔ / ❌) for the Kanban platform.

Provides log-injection sanitization, credential scrubbing, request correlation,
and single-line log formatting across application, MCP, agent, database, and CLI runtimes.
"""

from __future__ import annotations

import logging
import os
import re
import sys
from typing import TYPE_CHECKING, Any, Final, cast

from kanban.api.request_id import (
    _LOG_USER_CTX,
    _REQUEST_ID_CTX,
    bind_request_log_user,
    format_log_actor,
    get_log_user,
    reset_log_user,
    set_log_user,
)
from kanban.security.scrubber import (
    _RE_BASIC_AUTH,
    _RE_COOKIE_HEADER,
    _RE_COOKIE_KV,
    _RE_SIGNED_URL_SECRET,
    _replace_signed_url_secret,
    _strip_ansi_escapes,
    scrub_text,
)

if TYPE_CHECKING:
    from typing import TextIO

__all__ = [
    "STATUS_BLOCKED",
    "STATUS_ERROR",
    "STATUS_OK",
    "KanbanLogFilter",
    "KanbanLogFormatter",
    "KanbanStreamHandler",
    "bind_request_log_user",
    "configure_logging",
    "extract_http_status_code",
    "format_log_actor",
    "get_log_user",
    "log_blocked",
    "log_error",
    "log_ok",
    "reset_log_user",
    "sanitize_log_arg",
    "sanitize_log_text",
    "scrub_log_secrets",
    "set_log_user",
    "status_symbol_for_http_status",
    "status_symbol_for_level",
    "summarize_exception_chain",
]

STATUS_OK: Final[str] = "👍"
STATUS_BLOCKED: Final[str] = "⛔"
STATUS_ERROR: Final[str] = "❌"

_STATUS_ICONS: Final[tuple[str, ...]] = (STATUS_OK, STATUS_BLOCKED, STATUS_ERROR)

# Sanitization regex patterns
_RE_SURROGATES: Final[re.Pattern[str]] = re.compile(r"[\ud800-\udfff]")
_RE_ANSI_CSI_2: Final[re.Pattern[str]] = re.compile(r"\x9b[0-?]*[ -/]*[@-~]")
_RE_BIDI_SPOOF: Final[re.Pattern[str]] = re.compile(r"[\u202a-\u202e\u2066-\u2069]")
_RE_NON_NEWLINE_CONTROL: Final[re.Pattern[str]] = re.compile(
    r"[\x00-\x08\x0b\x0c\x0e-\x1f\x7f-\x84\x86-\x9f]"
)
_RE_C0_C1_CONTROL: Final[re.Pattern[str]] = re.compile(r"[\x00-\x1f\x7f-\x9f]")

# Credential scrubbing patterns for log entries
_RE_SETUP_TOKEN: Final[re.Pattern[str]] = re.compile(
    r"\bkb_setup_[A-Za-z0-9_-]{16,128}(?![A-Za-z0-9_-])"
)
_RE_PUBLIC_SHARE_TOKEN: Final[re.Pattern[str]] = re.compile(
    r"(?<![A-Za-z0-9_-])shr_[A-Za-z0-9_-]{32,}(?![A-Za-z0-9_-])"
)
_RE_COOKIES: Final[re.Pattern[str]] = re.compile(
    r"\b(__Host-kb_session|kb_session|kb_csrf)=(?!\[REDACTED:)([^;\s&]+)"
)
_RE_COOKIE_HEADER_PAIRS: Final[re.Pattern[str]] = re.compile(
    r"(?i)\b((?:Set-Cookie|Cookie)\s*:\s*)([^;\r\n]+(?:\s*;\s*[A-Za-z0-9_.-]+(?:=[^;\s\r\n]+)?)*)"
)
_RE_COOKIE_PAIR_VALUE: Final[re.Pattern[str]] = re.compile(
    r"\b([A-Za-z0-9_!#$%&'*+.^`|~-]+)=(?!\[REDACTED:)([^;\s\"']+)"
)
_COOKIE_ATTR_NAMES: Final[frozenset[str]] = frozenset(
    {"path", "domain", "expires", "max-age", "samesite", "partitioned"}
)
_RE_DSN_PASSWORD: Final[re.Pattern[str]] = re.compile(
    r"(?i)\b(postgres(?:ql)?(?:\+[a-z0-9_]+)?://[^:\s@]+:)(?!\[REDACTED:)([^@\s]+)(@)"
)
_RE_KV_SECRETS: Final[re.Pattern[str]] = re.compile(
    r"(?i)\b([A-Za-z0-9_]*(?:password|passwd|secret|api_key|apikey|"
    r"access_token|refresh_token|auth_token|private_key))"
    r"((?:\\*['\"])?\s*[=:]\s*(?:\\*['\"])?)"
    r"(?!\[REDACTED:)([^;'\"\s,}]+)((?:\\*['\"])?)"
)
_RE_HTTP_STATUS_IN_ACCESS_LOG: Final[re.Pattern[str]] = re.compile(r'"\s+([1-5]\d\d)\b')

_PACKAGE_LOGGERS: Final[tuple[str, ...]] = (
    "kanban",
    "mcp",
    "database",
    "agent",
    "uvicorn",
    "uvicorn.error",
    "uvicorn.access",
    "alembic",
)


_HTTP_CLIENT_ERROR_MIN: Final = 400
_HTTP_SERVER_ERROR_MIN: Final = 500
_UVICORN_ACCESS_ARGS_LEN: Final = 5
_UVICORN_ACCESS_STATUS_IDX: Final = 4
_MAX_EXC_CHAIN_DEPTH: Final = 8
_MAX_MULTILINE_EXC_LINES: Final = 64
_MAX_EXC_LINE_CHARS: Final = 4096


def _coerce_int_status(val: object) -> int | None:
    if isinstance(val, int):
        return val
    if isinstance(val, str) and val.isdigit():
        return int(val)
    return None


def status_symbol_for_level(levelno: int) -> str:
    """Return the semantic status symbol for a numeric log level.

    - DEBUG and INFO: 👍
    - WARNING: ⛔
    - ERROR and CRITICAL: ❌
    """
    if levelno < logging.WARNING:
        return STATUS_OK
    if levelno < logging.ERROR:
        return STATUS_BLOCKED
    return STATUS_ERROR


def status_symbol_for_http_status(status_code: int) -> str:
    """Return the semantic status symbol for an HTTP status code.

    - 1xx, 2xx, 3xx: 👍
    - 4xx: ⛔
    - 5xx: ❌
    """
    if status_code < _HTTP_CLIENT_ERROR_MIN:
        return STATUS_OK
    if status_code < _HTTP_SERVER_ERROR_MIN:
        return STATUS_BLOCKED
    return STATUS_ERROR


def extract_http_status_code(record: logging.LogRecord) -> int | None:
    """Extract HTTP status code from LogRecord if present."""
    status = _coerce_int_status(getattr(record, "status_code", None))
    if status is not None:
        return status

    args = record.args
    if isinstance(args, tuple) and len(args) >= _UVICORN_ACCESS_ARGS_LEN:
        status = _coerce_int_status(args[_UVICORN_ACCESS_STATUS_IDX])
        if status is not None:
            return status

    if isinstance(args, dict):
        status = _coerce_int_status(args.get("status_code") or args.get("status"))
        if status is not None:
            return status

    name = record.name or ""
    if "access" in name or name.startswith("uvicorn"):
        msg = record.getMessage() if hasattr(record, "getMessage") else str(record.msg)
        match = _RE_HTTP_STATUS_IN_ACCESS_LOG.search(msg)
        if match:
            return int(match.group(1))

    return None


def _redact_cookie_header_pairs(match: re.Match[str]) -> str:
    """Redact cookie values in mid-line Cookie/Set-Cookie headers without eating attrs."""
    prefix = match.group(1)
    body = match.group(2)

    def _mask_pair(pair_match: re.Match[str]) -> str:
        name = pair_match.group(1)
        if name.lower() in _COOKIE_ATTR_NAMES:
            return pair_match.group(0)
        return f"{name}=[REDACTED:COOKIE]"

    return f"{prefix}{_RE_COOKIE_PAIR_VALUE.sub(_mask_pair, body)}"


def scrub_log_secrets(text: str) -> str:
    """Scrub sensitive credentials, tokens, session cookies, and database DSN passwords."""
    if not text:
        return text

    # Redact setup tokens to explicit [REDACTED:SETUP_TOKEN]
    text = _RE_SETUP_TOKEN.sub("[REDACTED:SETUP_TOKEN]", text)

    # Redact public project share tokens (shr_...)
    text = _RE_PUBLIC_SHARE_TOKEN.sub("[REDACTED:PUBLIC_SHARE_TOKEN]", text)

    # Redact PostgreSQL DSN credentials before generic URI scrubber
    text = _RE_DSN_PASSWORD.sub(r"\g<1>[REDACTED:PASSWORD]\g<3>", text)

    # Pass through primary secret scrubber (API keys, JWT, Bearer, kb_* keys, shr_*, PEM)
    text = scrub_text(text)

    # Redact HTTP Basic credentials and signed URL query secrets
    text = _RE_BASIC_AUTH.sub(r"\1 [REDACTED:BASIC_AUTH]", text)
    text = _RE_SIGNED_URL_SECRET.sub(_replace_signed_url_secret, text)

    # Redact session and generic HTTP Cookie / Set-Cookie values
    text = _RE_COOKIES.sub(r"\g<1>=[REDACTED:COOKIE]", text)
    text = _RE_COOKIE_KV.sub(r"\g<1>=[REDACTED:COOKIE]", text)
    text = _RE_COOKIE_HEADER.sub(r"\1[REDACTED:COOKIE]", text)
    text = _RE_COOKIE_HEADER_PAIRS.sub(_redact_cookie_header_pairs, text)

    # Redact key-value password and secret assignments (including compound snake_case keys)
    return _RE_KV_SECRETS.sub(r"\g<1>\g<2>[REDACTED:SECRET]\g<4>", text)


def sanitize_log_text(text: str) -> str:
    """Sanitize log text against injection, lone surrogates, ANSI, and secrets.

    Ensures no user input can forge a new log line or break terminal escape sequences,
    while running secret scrubbing prior to newline escaping so truncated multiline PEM
    private keys are redacted in full.
    """
    if not text:
        return text

    # 1. Replace UTF-16 lone surrogates with replacement character
    text = _RE_SURROGATES.sub("\ufffd", text)

    # 2. Strip ANSI OSC/CSI escape sequences in linear O(N) time
    text = _strip_ansi_escapes(text)
    text = _RE_ANSI_CSI_2.sub("", text)

    # 4. Strip BiDi and zero-width direction overrides
    text = _RE_BIDI_SPOOF.sub("", text)

    # 5. Strip non-newline control characters before scrubbing so PEM newlines stay intact
    text = _RE_NON_NEWLINE_CONTROL.sub("", text)

    # 6. Redact sensitive credentials while multiline structure (e.g. PEM bodies) is intact
    text = scrub_log_secrets(text)

    # 7. Escape raw line breaks and tabs to prevent multi-line log forging
    text = text.replace("\r", "\\r").replace("\n", "\\n").replace("\t", "\\t")
    text = text.replace("\u0085", "\\n").replace("\u2028", "\\n").replace("\u2029", "\\n")

    # 8. Strip remaining C0/C1 control characters and ensure idempotent scrubbing
    text = _RE_C0_C1_CONTROL.sub("", text)
    return scrub_log_secrets(text)


def sanitize_log_arg(value: object) -> str:
    """Return a single-line, CRLF-free, control-char-free string safe for logger arguments.

    Note: Secret redaction runs centrally in KanbanLogFormatter via sanitize_log_text().
    Keeping credential scrubbing out of this argument sanitizer prevents static taint
    analyzers from marking sanitized non-secret log arguments as secret-derived.
    """
    raw = "" if value is None else str(value)
    if not raw:
        return ""
    # Explicit .replace calls provide a direct CodeQL py/log-injection sanitizer barrier.
    cleaned = raw.replace("\r", "").replace("\n", "").replace("\t", " ")
    cleaned = cleaned.replace("\u0085", " ").replace("\u2028", " ").replace("\u2029", " ")
    cleaned = _RE_SURROGATES.sub("\ufffd", cleaned)
    cleaned = _strip_ansi_escapes(cleaned)
    cleaned = _RE_ANSI_CSI_2.sub("", cleaned)
    cleaned = _RE_BIDI_SPOOF.sub("", cleaned)
    return _RE_C0_C1_CONTROL.sub("", cleaned)


def summarize_exception_chain(
    exc: BaseException,
    *,
    max_depth: int = _MAX_EXC_CHAIN_DEPTH,
) -> str:
    """Summarize an exception and its causal chain (__cause__ / __context__) safely."""
    parts: list[str] = []
    seen: set[int] = set()
    cur: BaseException | None = exc

    while cur is not None and len(parts) < max_depth:
        obj_id = id(cur)
        if obj_id in seen:
            parts.append("[cycle detected]")
            break
        seen.add(obj_id)

        exc_type = type(cur).__name__
        raw_msg = str(cur).strip()
        clean_msg = sanitize_log_text(raw_msg) if raw_msg else ""
        parts.append(f"{exc_type}: {clean_msg}" if clean_msg else exc_type)

        if cur.__cause__ is not None:
            cur = cur.__cause__
        elif cur.__context__ is not None and not cur.__suppress_context__:
            cur = cur.__context__
        else:
            break

    return " <- ".join(parts)


def _extract_exception_chain_nodes(
    exc: BaseException,
    *,
    max_depth: int = _MAX_EXC_CHAIN_DEPTH,
) -> list[tuple[int, str, str]]:
    """Extract (index, exc_type, sanitized_message) nodes from an exception causal chain."""
    nodes: list[tuple[int, str, str]] = []
    seen: set[int] = set()
    cur: BaseException | None = exc

    while cur is not None and len(nodes) < max_depth:
        obj_id = id(cur)
        if obj_id in seen:
            break
        seen.add(obj_id)

        exc_type = type(cur).__name__
        raw_msg = str(cur).strip()
        clean_msg = sanitize_log_text(raw_msg) if raw_msg else "<no message>"
        for icon in _STATUS_ICONS:
            if clean_msg.startswith(icon):
                clean_msg = clean_msg[len(icon) :].lstrip()
                break
        nodes.append((len(nodes), exc_type, clean_msg[:_MAX_EXC_LINE_CHARS]))

        if cur.__cause__ is not None:
            cur = cur.__cause__
        elif cur.__context__ is not None and not cur.__suppress_context__:
            cur = cur.__context__
        else:
            break

    return nodes


def _format_multiline_exception_lines(
    exc_text: str,
    prefix: str,
    *,
    exc_obj: BaseException | None = None,
) -> list[str]:
    """Format an exception chain and traceback into sanitized per-line diagnostic entries."""
    lines: list[str] = []

    if exc_obj is not None:
        for idx, exc_type, clean_msg in _extract_exception_chain_nodes(exc_obj):
            label = "exception" if idx == 0 else f"cause[{idx}]"
            lines.append(f"{prefix} ↳ {label} {exc_type}: {clean_msg}")

    # Scrub multi-line secrets (such as PEM private keys) BEFORE splitting lines
    scrubbed_block = scrub_log_secrets(exc_text)
    raw_lines = [ln for ln in scrubbed_block.splitlines() if ln.strip()]

    for raw_ln in raw_lines[:_MAX_MULTILINE_EXC_LINES]:
        clean_ln = sanitize_log_text(raw_ln.strip())
        for icon in _STATUS_ICONS:
            if clean_ln.startswith(icon):
                clean_ln = clean_ln[len(icon) :].lstrip()
                break
        if clean_ln:
            lines.append(f"{prefix} ↳ {clean_ln[:_MAX_EXC_LINE_CHARS]}")

    if len(raw_lines) > _MAX_MULTILINE_EXC_LINES:
        omitted = len(raw_lines) - _MAX_MULTILINE_EXC_LINES
        lines.append(f"{prefix} ↳ ... ({omitted} more traceback lines truncated)")

    return lines


class KanbanLogFilter(logging.Filter):
    """Logging filter that attaches the semantic status icon, request_id, and log_user."""

    def filter(self, record: logging.LogRecord) -> bool:
        """Inject status_icon, request_id, and log_user attributes."""
        http_status = extract_http_status_code(record)
        if http_status is not None:
            record.status_icon = status_symbol_for_http_status(http_status)
            if http_status >= _HTTP_SERVER_ERROR_MIN:
                record.levelno = logging.ERROR
                record.levelname = "ERROR"
            elif http_status >= _HTTP_CLIENT_ERROR_MIN:
                record.levelno = logging.WARNING
                record.levelname = "WARNING"
            elif record.levelno < logging.WARNING:
                record.levelno = logging.INFO
                record.levelname = "INFO"
        else:
            record.status_icon = status_symbol_for_level(record.levelno)

        req_id = getattr(record, "request_id", None)
        if not req_id or req_id == "-":
            ctx_id = _REQUEST_ID_CTX.get()
            record.request_id = ctx_id or "-"

        log_user = getattr(record, "log_user", None)
        if not log_user or log_user == "-":
            ctx_user = _LOG_USER_CTX.get()
            record.log_user = ctx_user or "-"
        return True


def _resolve_record_status_icon(record: logging.LogRecord) -> str:
    status_icon = getattr(record, "status_icon", None)
    if status_icon is not None:
        return str(status_icon)

    http_status = extract_http_status_code(record)
    if http_status is None:
        return status_symbol_for_level(record.levelno)

    if http_status >= _HTTP_SERVER_ERROR_MIN and record.levelno < logging.ERROR:
        record.levelno = logging.ERROR
        record.levelname = "ERROR"
    elif http_status >= _HTTP_CLIENT_ERROR_MIN and record.levelno < logging.WARNING:
        record.levelno = logging.WARNING
        record.levelname = "WARNING"
    return status_symbol_for_http_status(http_status)


def _strip_leading_status_icon(text: str) -> str:
    """Remove any duplicate leading status icon from a sanitized log message."""
    for icon in _STATUS_ICONS:
        if text.startswith(icon):
            return text[len(icon) :].lstrip()
    return text


def _clean_bracket_token(raw_val: object) -> str:
    """Sanitize a bracketed header token (such as req_id or user) and strip brackets."""
    cleaned = sanitize_log_text(str(raw_val)).replace("[", "").replace("]", "").strip()
    return cleaned or "-"


def _resolve_record_correlation(record: logging.LogRecord) -> tuple[str, str]:
    """Resolve sanitized (req_id, log_user) pair from record attributes or active ContextVars."""
    req_id = getattr(record, "request_id", None)
    if not req_id or req_id == "-":
        req_id = _REQUEST_ID_CTX.get() or "-"
    raw_user = getattr(record, "log_user", None)
    if not raw_user or raw_user == "-":
        raw_user = _LOG_USER_CTX.get() or "-"
    return _clean_bracket_token(req_id), _clean_bracket_token(raw_user)


def _extract_exc_object(exc_info: object) -> BaseException | None:
    """Extract BaseException instance from record.exc_info tuple or exception object."""
    if isinstance(exc_info, tuple) and len(exc_info) >= 2:  # noqa: PLR2004
        maybe_exc = exc_info[1]
        return maybe_exc if isinstance(maybe_exc, BaseException) else None
    if isinstance(exc_info, BaseException):
        return exc_info
    return None


class KanbanLogFormatter(logging.Formatter):
    """Standardized log formatter with semantic status icons, user attribution, and DEBUG lines."""

    def __init__(
        self,
        fmt: str | None = None,
        datefmt: str | None = None,
        *,
        multiline_exceptions: bool | None = None,
    ) -> None:
        """Initialize formatter with optional explicit multiline exception expansion."""
        super().__init__(fmt=fmt, datefmt=datefmt)
        self._multiline_exceptions = multiline_exceptions

    def _is_multiline_enabled(self) -> bool:
        """Return True if per-exception diagnostic lines are active (e.g. in DEBUG mode)."""
        if self._multiline_exceptions is not None:
            return self._multiline_exceptions
        if os.environ.get("KB_LOG_LEVEL", "").upper() == "DEBUG":
            return True
        return logging.getLogger().getEffectiveLevel() <= logging.DEBUG

    def _ensure_exc_text(self, record: logging.LogRecord) -> str | None:
        """Populate and return record.exc_text when exc_info is present."""
        if record.exc_info and not record.exc_text and isinstance(record.exc_info, tuple):
            record.exc_text = self.formatException(record.exc_info)
        return record.exc_text

    def _format_exception_attachment(
        self,
        record: logging.LogRecord,
        *,
        status_icon: str,
        ts: str,
        clean_user: str,
        clean_req_id: str,
    ) -> str:
        """Format exception details as single-line | exc=... or multi-line DEBUG lines."""
        exc_text = self._ensure_exc_text(record)
        if not exc_text:
            return ""
        if not self._is_multiline_enabled():
            return f" | exc={sanitize_log_text(exc_text)}"

        exc_icon = (
            (STATUS_BLOCKED if record.levelno < logging.ERROR else STATUS_ERROR)
            if status_icon == STATUS_OK
            else status_icon
        )
        exc_prefix = (
            f"{exc_icon} {ts} [{record.levelname}] [user={clean_user}] "
            f"[{record.name}] [req={clean_req_id}]"
        )
        extra_lines = _format_multiline_exception_lines(
            exc_text,
            exc_prefix,
            exc_obj=_extract_exc_object(record.exc_info),
        )
        return ("\n" + "\n".join(extra_lines)) if extra_lines else ""

    def format(self, record: logging.LogRecord) -> str:
        """Format record with status icon, user attribution, and optional DEBUG exception lines."""
        record.message = record.getMessage()
        sanitized_msg = _strip_leading_status_icon(sanitize_log_text(record.message))
        status_icon = _resolve_record_status_icon(record)
        clean_req_id, clean_user = _resolve_record_correlation(record)

        ts = self.formatTime(record, self.datefmt)
        prefix = (
            f"{status_icon} {ts} [{record.levelname}] [user={clean_user}] "
            f"[{record.name}] [req={clean_req_id}]"
        )
        line = f"{prefix} {sanitized_msg}"

        reason_val = getattr(record, "problem_reason", None)
        if reason_val:
            line += f" | reason={sanitize_log_text(str(reason_val))}"

        line += self._format_exception_attachment(
            record,
            status_icon=status_icon,
            ts=ts,
            clean_user=clean_user,
            clean_req_id=clean_req_id,
        )

        if record.stack_info:
            sanitized_stack = sanitize_log_text(self.formatStack(record.stack_info))
            line += f" | stack={sanitized_stack}"

        return line


class KanbanStreamHandler(logging.StreamHandler[Any]):
    """Managed StreamHandler recognized by configure_logging."""

    is_kanban_managed: bool = True


def _resolve_log_level(level: str | int | None) -> int:
    """Resolve configured log level from argument or environment."""
    if level is None:
        level_name = os.environ.get("KB_LOG_LEVEL", "INFO").upper()
        return int(getattr(logging, level_name, logging.INFO))
    if isinstance(level, str):
        return int(getattr(logging, level.upper(), logging.INFO))
    return int(level)


def _find_or_create_handler(
    root_logger: logging.Logger,
    stream: TextIO | None,
) -> logging.StreamHandler[Any]:
    """Find existing managed handler or wrap pre-existing non-pytest stream handler."""
    for h in list(root_logger.handlers):
        if getattr(h, "is_kanban_managed", False):
            return cast("logging.StreamHandler[Any]", h)
        if type(h).__name__ == "LogCaptureHandler" or h.__class__.__module__.startswith("_pytest"):
            continue
        if isinstance(h, logging.StreamHandler):
            return h

    target_stream = stream if stream is not None else sys.stderr
    handler = KanbanStreamHandler(target_stream)
    root_logger.addHandler(handler)
    return handler


def configure_logging(
    *,
    level: str | int | None = None,
    stream: TextIO | None = None,
) -> None:
    """Configure unified semantic emoji logging across application and root loggers."""
    resolved_level = _resolve_log_level(level)

    root_logger = logging.getLogger()
    root_logger.setLevel(resolved_level)

    managed_handler = _find_or_create_handler(root_logger, stream)
    if stream is not None:
        managed_handler.setStream(stream)

    managed_handler.setLevel(resolved_level)
    managed_handler.setFormatter(
        KanbanLogFormatter(multiline_exceptions=(resolved_level <= logging.DEBUG))
    )
    if not any(isinstance(f, KanbanLogFilter) for f in managed_handler.filters):
        managed_handler.addFilter(KanbanLogFilter())

    # Standardize package loggers to propagate through root handler without duplicate handlers
    for pkg_name in _PACKAGE_LOGGERS:
        pkg_logger = logging.getLogger(pkg_name)
        pkg_logger.setLevel(resolved_level)
        pkg_logger.propagate = True
        for h in list(pkg_logger.handlers):
            if (
                not getattr(h, "is_kanban_managed", False)
                and type(h).__name__ != "LogCaptureHandler"
            ):
                pkg_logger.removeHandler(h)


def log_ok(
    logger_or_msg: logging.Logger | str,
    *args: object,
    **kwargs: Any,  # noqa: ANN401
) -> None:
    """Log an operational success or normal progress message (👍 / INFO)."""
    if isinstance(logger_or_msg, logging.Logger):
        msg = args[0] if args else ""
        rem_args = args[1:]
        logger_or_msg.info(msg, *rem_args, **kwargs)
    else:
        logging.getLogger("kanban").info(logger_or_msg, *args, **kwargs)


def log_blocked(
    logger_or_msg: logging.Logger | str,
    *args: object,
    **kwargs: Any,  # noqa: ANN401
) -> None:
    """Log a policy block, client rejection, rate limit, or degraded state (⛔ / WARNING)."""
    if isinstance(logger_or_msg, logging.Logger):
        msg = args[0] if args else ""
        rem_args = args[1:]
        logger_or_msg.warning(msg, *rem_args, **kwargs)
    else:
        logging.getLogger("kanban").warning(logger_or_msg, *args, **kwargs)


def log_error(
    logger_or_msg: logging.Logger | str,
    *args: object,
    **kwargs: Any,  # noqa: ANN401
) -> None:
    """Log a system error, unhandled exception, or fatal failure (❌ / ERROR)."""
    if isinstance(logger_or_msg, logging.Logger):
        msg = args[0] if args else ""
        rem_args = args[1:]
        logger_or_msg.error(msg, *rem_args, **kwargs)
    else:
        logging.getLogger("kanban").error(logger_or_msg, *args, **kwargs)
