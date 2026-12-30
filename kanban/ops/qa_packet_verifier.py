# Copyright 2026 Kanban Platform Contributors
# Apache-2.0 License. See LICENSE for details.
"""Deterministic QA proof-packet verifier and atomic manifest refresh primitives.

Shared by ``kanban-ctl verify-qa-packets`` and ``agent.qa_validator.bundle_inspector``
so containment, symlink-walk, bounded file reading, PNG IHDR checks, specialist review
verdicts, and zero-echo secret scanning share a single audited implementation.
"""

from __future__ import annotations

import errno
import fnmatch
import hashlib
import os
import re
import shutil
import stat
import struct
import subprocess
import tempfile
from dataclasses import asdict, dataclass
from pathlib import Path, PurePosixPath
from typing import TYPE_CHECKING, Any, Final

from kanban.security.scrubber import outbound_secret_scrubber

if TYPE_CHECKING:
    from collections.abc import Sequence

__all__ = [
    "CODE_BUNDLE_TOO_LARGE",
    "CODE_INVALID_ENTRY",
    "CODE_PATH_ESCAPE",
    "CODE_SECRET_PATH_DENIED",
    "CODE_SYMLINK_ESCAPE",
    "DEFAULT_MAX_FILE_BYTES",
    "FORBIDDEN_DASHES",
    "FORBIDDEN_PLACEHOLDER_PHRASES",
    "MAX_REPO_PATH_BYTES",
    "MIN_UI_SCREENSHOTS",
    "PNG_HEADER",
    "SECRET_PATH_PATTERNS",
    "TICKET_KEY_RE",
    "PacketCheckResult",
    "PacketVerificationReport",
    "PlaceholderFinding",
    "PrimarySourceEntry",
    "QAPacketContainmentError",
    "QAPacketUsageError",
    "WaveVerificationReport",
    "ZeroEchoSecretFinding",
    "build_manifest_text",
    "check_build_output",
    "check_core_artifacts_entries",
    "check_no_symlink_segments",
    "check_unit_tests_output",
    "collect_packet_files",
    "discover_all_ticket_keys",
    "discover_changed_ticket_keys",
    "inspect_png_bytes",
    "inspect_png_file",
    "is_secret_repo_path",
    "is_specialist_approved",
    "open_regular_file_nofollow",
    "parse_turn1_primary_source_files",
    "read_regular_bytes_bounded",
    "read_regular_text_bounded",
    "refresh_manifest_atomically",
    "resolve_contained_repo_path",
    "scan_placeholders",
    "scan_text_for_zero_echo_secrets",
    "validate_ticket_key",
    "verify_wave_packets",
]

DEFAULT_MAX_FILE_BYTES: Final[int] = 16_777_216  # 16 MiB
READ_CHUNK_BYTES: Final[int] = 65_536
MAX_REPO_PATH_BYTES: Final[int] = 512
MIN_UI_SCREENSHOTS: Final[int] = 3

PNG_HEADER: Final[bytes] = b"\x89PNG\r\n\x1a\n"
_PNG_SIGNATURE_BYTES: Final[int] = 8
_CHUNK_LEN_BYTES: Final[int] = 12
_IHDR_START: Final[int] = 12
_IHDR_END: Final[int] = 16
_DIMS_START: Final[int] = 16
_DIMS_END: Final[int] = 24

_ASCII_CTRL_LIMIT: Final[int] = 0x20
_ASCII_DEL: Final[int] = 0x7F
_SURROGATE_LO: Final[int] = 0xD800
_SURROGATE_HI: Final[int] = 0xDFFF
_SHA256_PREFIX_LEN: Final[int] = 8
_MIN_PORT_GIT_STATUS_LEN: Final[int] = 4

CODE_SYMLINK_ESCAPE: Final[str] = "PROOF_SYMLINK_ESCAPE"
CODE_PATH_ESCAPE: Final[str] = "PROOF_PATH_ESCAPE"
CODE_INVALID_ENTRY: Final[str] = "PROOF_INVALID_ENTRY"
CODE_BUNDLE_TOO_LARGE: Final[str] = "PROOF_BUNDLE_TOO_LARGE"
CODE_SECRET_PATH_DENIED: Final[str] = "PROOF_SECRET_PATH_DENIED"  # noqa: S105

TICKET_KEY_RE: Final[re.Pattern[str]] = re.compile(r"^[A-Z][A-Z0-9]{1,9}-[0-9]{1,18}$")

FORBIDDEN_DASHES: Final[dict[str, str]] = {
    "\u2014": "U+2014",
    "\u2013": "U+2013",
}

FORBIDDEN_PLACEHOLDER_PHRASES: Final[tuple[str, ...]] = (
    "to be " + "attached",
    "will be " + "attached",
    "pending " + "coordinator",
    "todo: " + "attach",
)

SECRET_PATH_PATTERNS: Final[tuple[str, ...]] = (
    ".env",
    ".env.*",
    ".env_*",
    ".env-*",
    ".envrc",
    "*.env",
    ".direnv",
    ".direnv/*",
    "*/.direnv/*",
    "*.pem",
    "*.key",
    "*.p12",
    "*.pfx",
    "*.jks",
    "*id_rsa*",
    "*id_ed25519*",
    "*id_ecdsa*",
    ".git",
    ".git/*",
    ".netrc",
    ".npmrc",
    ".pypirc",
    ".ssh",
    ".ssh/*",
    "*/.ssh/*",
    ".aws",
    ".aws/*",
    "*/.aws/*",
    ".kube",
    ".kube/*",
    "*/.kube/*",
    "*.tfvars",
    "*.tfstate*",
    "*credentials*",
    "*.keystore",
    "secrets.*",
)

_RE_NEGATED_APPROVAL_VERDICT: Final[re.Pattern[str]] = re.compile(
    r"(?im)(?:^|[\s*>|])(?:\*{1,2})?(?:verdict|status|decision|sign[- ]?off)(?:\*{1,2})?\s*:\s*"
    r"(?:\*{1,2}|`)?(?:not\s+approved|unapproved|never\s+approved|disapproved|"
    r"needs[_ ]work|rejected)\b"
)
_RE_NEGATED_APPROVAL_STANDALONE: Final[re.Pattern[str]] = re.compile(
    r"(?im)^\s*(?:[-*]\s*)?(?:\*{1,2}|`)?(?:not\s+approved|unapproved|never\s+approved|"
    r"disapproved|needs[_ ]work|rejected)(?:\*{1,2}|`)?\s*$"
)
_RE_EXPLICIT_NOT_APPROVED: Final[re.Pattern[str]] = re.compile(
    r"(?i)\b(?:not|never|no\s+longer)\s+approved\b|\bdisapproved\b"
)
_RE_NEGATION_PREFIX: Final[re.Pattern[str]] = re.compile(
    r"(?:^|[\s(>\"'`:/\-*_])(?:not|never|no(?:\s+longer)?|non)\s*[-*_` ]?\s*$",
    re.IGNORECASE,
)
_RE_POSITIVE_APPROVED: Final[re.Pattern[str]] = re.compile(
    r"(?i)(?<!not\s)(?<!non\s)(?<!non-)\b(?<!un)(?<!dis)approved\b"
)
_RE_NA_NON_UI: Final[re.Pattern[str]] = re.compile(r"(?i)\bN/A\s*-\s*Non-UI\b")
_RE_NA_GENERIC: Final[re.Pattern[str]] = re.compile(r"(?i)\bN/A\b")

_RE_HEADING_TURN1: Final[re.Pattern[str]] = re.compile(
    r"^##\s+Turn-1\s+Primary\s+Source\s+Files\b", re.IGNORECASE
)
_RE_ANY_TOP_HEADING: Final[re.Pattern[str]] = re.compile(r"^#{1,2}\s+\S")
_RE_LINE_RANGE: Final[re.Pattern[str]] = re.compile(r"\bL(\d+)-L(\d+)\b")
_RE_MANIFEST_LINE: Final[re.Pattern[str]] = re.compile(r"^([0-9a-f]{64})  (.+)$")
_RE_DIFF_FILE_HEADER: Final[re.Pattern[str]] = re.compile(
    r"^(?:diff --git a/(.+?) b/(.+)|(?:\+\+\+|---) [ab]/(.+))$"
)


# Secret regexes assembled via concatenation so this file never self-triggers GH013/scrubber
def _compile_split(*parts: str) -> re.Pattern[str]:
    """Compile regex from split parts so source diffs never self-trigger secret detectors."""
    return re.compile("".join(parts))


_PEM_BEGIN_MARKER: Final[str] = "-" * 5 + "BEGIN "
_PEM_END_MARKER: Final[str] = "-" * 5
_RE_PEM_HEADER: Final[re.Pattern[str]] = _compile_split(
    _PEM_BEGIN_MARKER,
    r"(?:[A-Z0-9 -]{0,32})?",
    "PRIVATE ",
    "KEY",
    r"(?: BLOCK)?",
    _PEM_END_MARKER,
)
_RE_EXPLICIT_GITHUB: Final[re.Pattern[str]] = _compile_split(
    r"\b(?:(?:",
    "gh",
    "p|",
    "gh",
    "o|",
    "gh",
    "u|",
    "gh",
    "s|",
    "gh",
    "r)_[A-Za-z0-9]{36,255}|",
    "github_",
    r"pat_[A-Za-z0-9_]{22,255})\b",
)
_RE_EXPLICIT_GITLAB: Final[re.Pattern[str]] = _compile_split(
    r"\b", "gl", r"pat-[A-Za-z0-9_-]{20,255}\b"
)
_RE_EXPLICIT_AWS: Final[re.Pattern[str]] = _compile_split(
    r"\b(?:", "AK", "IA|", "AS", r"IA)[A-Z0-9]{16}\b"
)
_RE_EXPLICIT_GOOGLE: Final[re.Pattern[str]] = _compile_split(r"\b", "AI", r"za[0-9A-Za-z_-]{35}\b")
_RE_EXPLICIT_STRIPE: Final[re.Pattern[str]] = _compile_split(
    r"\b(?:", "sk", "|", "rk", r")_(?:live|test)_[0-9A-Za-z]{24,255}\b"
)
_RE_EXPLICIT_API_KEY: Final[re.Pattern[str]] = _compile_split(
    r"(?<![A-Za-z0-9_-])",
    "sk",
    r"-(?:proj-|ant-api\d{2}-|live-|test-)?([A-Za-z0-9_-]{20,256})(?![A-Za-z0-9_-])",
)
_RE_EXPLICIT_SLACK: Final[re.Pattern[str]] = _compile_split(
    r"\b", "xo", r"x[baprs]-[0-9a-zA-Z-]{10,72}\b"
)
_RE_EXPLICIT_KANBAN: Final[re.Pattern[str]] = _compile_split(
    r"\b",
    "kb_",
    r"(?:agt_eph|agt_val|agt|adm|doc|pat|setup|eat|runner|rnr_enroll)_",
    r"[A-Za-z0-9_-]{16,128}(?![A-Za-z0-9_-])",
)
_RE_EXPLICIT_AGE: Final[re.Pattern[str]] = _compile_split(
    r"\b", "AGE-SECRET-", r"KEY-1[A-Z0-9]{50,70}\b"
)

_UNIT_FAIL_PATTERNS: Final[tuple[str, ...]] = (
    r"\b[1-9]\d*\s+failed\b",
    r"\b[1-9]\d*\s+failures\b",
    r"= FAILURES =",
    r"= ERRORS =",
    r"\bFAIL:\s+",
    r"exit\s*=\s*[1-9]\d*",
    r"exit code:\s*[1-9]\d*",
    r"exit status\s*[1-9]\d*",
)
_UNIT_PASS_PATTERNS: Final[tuple[str, ...]] = (
    r"\b\d+\s+passed\b",
    r"\bpassed in\b",
    r"\btests passed\b",
    r"\bOK\b",
)
_BUILD_ERROR_PATTERNS: Final[tuple[str, ...]] = (
    r"exit\s*=\s*[1-9]\d*",
    r"exit code:\s*[1-9]\d*",
    r"exit status\s*[1-9]\d*",
    r"Traceback \(most recent call last\):",
    r"\bSyntaxError\b",
    r"\bTypeError\b",
    r"\bImportError\b",
    r"\bModuleNotFoundError\b",
    r"\bFAILED\b",
    r"\bFailed:\s*[1-9]\d*",
)


class QAPacketContainmentError(Exception):
    """Raised when proof verification encounters a symlink, escape, or invalid file entry."""

    def __init__(self, code: str, detail: str) -> None:
        """Initialize containment error with machine-readable code and detail."""
        super().__init__(f"{code}: {detail}")
        self.code = code
        self.detail = detail


class QAPacketUsageError(Exception):
    """Raised when CLI arguments, ticket selection, or repository context are invalid."""

    def __init__(self, detail: str) -> None:
        """Initialize usage error with actionable operator detail."""
        super().__init__(detail)
        self.detail = detail


@dataclass(frozen=True, slots=True)
class PacketCheckResult:
    """Deterministic verification outcome for a single packet rule."""

    check_id: str
    passed: bool
    detail: str


@dataclass(frozen=True, slots=True)
class ZeroEchoSecretFinding:
    """Zero-echo secret finding containing only location, rule, and 8-hex digest prefix."""

    rel_path: str
    line_number: int
    rule_id: str
    sha256_prefix_8: str


@dataclass(frozen=True, slots=True)
class PlaceholderFinding:
    """Placeholder text match inside a non-diff proof artifact."""

    rel_path: str
    line_number: int
    phrase: str


@dataclass(frozen=True, slots=True)
class PrimarySourceEntry:
    """Parsed entry from ``## Turn-1 Primary Source Files``."""

    rel_path: str
    line_ranges: tuple[tuple[int, int], ...] = ()


@dataclass(frozen=True, slots=True)
class PacketVerificationReport:
    """Verification report for one ``docs/qa/<TICKET>/`` proof packet."""

    ticket: str
    packet_dir: str
    ok: bool
    manifest_refreshed: bool
    primary_source_files: tuple[str, ...]
    checks: tuple[PacketCheckResult, ...]
    failures: tuple[str, ...]
    secret_findings: tuple[ZeroEchoSecretFinding, ...]
    placeholder_findings: tuple[PlaceholderFinding, ...]

    def to_dict(self) -> dict[str, Any]:
        """Serialize packet verification report to a JSON-compatible dictionary."""
        return {
            "ticket": self.ticket,
            "packet_dir": self.packet_dir,
            "ok": self.ok,
            "manifest_refreshed": self.manifest_refreshed,
            "primary_source_files": list(self.primary_source_files),
            "checks": [asdict(c) for c in self.checks],
            "failures": list(self.failures),
            "secret_findings": [asdict(s) for s in self.secret_findings],
            "placeholder_findings": [asdict(p) for p in self.placeholder_findings],
        }


@dataclass(frozen=True, slots=True)
class WaveVerificationReport:
    """Aggregated verification report across all selected QA proof packets."""

    schema_version: int
    ok: bool
    summary: dict[str, int]
    packets: tuple[PacketVerificationReport, ...]

    def to_dict(self) -> dict[str, Any]:
        """Serialize wave verification report to a JSON-compatible dictionary."""
        return {
            "schema_version": self.schema_version,
            "ok": self.ok,
            "summary": dict(self.summary),
            "packets": [p.to_dict() for p in self.packets],
        }


def validate_ticket_key(ticket: str) -> str:
    """Validate and return a ticket key matching ``^[A-Z][A-Z0-9]{1,9}-[0-9]{1,18}$``."""
    stripped = ticket.strip()
    if not TICKET_KEY_RE.fullmatch(stripped):
        msg = f"Invalid ticket key {ticket!r}: must match ^[A-Z][A-Z0-9]{{1,9}}-[0-9]{{1,18}}$"
        raise QAPacketUsageError(msg)
    return stripped


def is_secret_repo_path(relpath: str) -> bool:
    """Check whether a repository path references sensitive configuration or keys.

    Mirrors ``agent.tools.repo_path_guard.is_secret_repo_path`` without importing ``agent``.
    """
    if not relpath:
        return False

    lowered = relpath.strip().lower()
    if lowered == ".git" or lowered.startswith((".git/", ".git\\")):
        return True

    segments = lowered.replace("\\", "/").split("/")
    basename = segments[-1] if segments else ""

    for pattern in SECRET_PATH_PATTERNS:
        pat_lower = pattern.lower()
        if fnmatch.fnmatchcase(lowered, pat_lower):
            return True
        if basename and fnmatch.fnmatchcase(basename, pat_lower):
            return True
        for segment in segments:
            if segment and fnmatch.fnmatchcase(segment, pat_lower):
                return True

    return False


def _validate_raw_path_text(raw: str | Path, *, label: str = "path") -> str:
    text = str(raw)
    if not text.strip():
        msg = f"Empty path supplied for {label}"
        raise QAPacketContainmentError(CODE_PATH_ESCAPE, msg)
    for ch in text:
        code = ord(ch)
        if code < _ASCII_CTRL_LIMIT or code == _ASCII_DEL:
            msg = f"Control character rejected in {label}"
            raise QAPacketContainmentError(CODE_PATH_ESCAPE, msg)
        if _SURROGATE_LO <= code <= _SURROGATE_HI:
            msg = f"UTF-16 lone surrogate rejected in {label}"
            raise QAPacketContainmentError(CODE_PATH_ESCAPE, msg)
    if "\\" in text:
        msg = f"Backslash path separators are forbidden in {label}"
        raise QAPacketContainmentError(CODE_PATH_ESCAPE, msg)
    return text


def _validate_base_dir(base_dir: Path, *, label: str) -> None:
    try:
        base_stat = os.lstat(base_dir)
    except FileNotFoundError:
        msg = f"Base directory does not exist ({label}): {base_dir}"
        raise QAPacketContainmentError(CODE_PATH_ESCAPE, msg) from None
    if stat.S_ISLNK(base_stat.st_mode):
        msg = f"Base directory must not be a symlink ({label}): {base_dir}"
        raise QAPacketContainmentError(CODE_SYMLINK_ESCAPE, msg)
    if not stat.S_ISDIR(base_stat.st_mode):
        msg = f"Base path is not a directory ({label}): {base_dir}"
        raise QAPacketContainmentError(CODE_INVALID_ENTRY, msg)


def check_no_symlink_segments(
    target: Path,
    *,
    base_dir: Path | None = None,
    require_directory_parents: bool = True,
    label: str = "path",
) -> None:
    """Verify via ``os.lstat()`` that neither ``target`` nor intermediate segments are symlinks."""
    if base_dir is None:
        try:
            st = os.lstat(target)
        except FileNotFoundError:
            return
        if stat.S_ISLNK(st.st_mode):
            msg = f"Path must not be a symlink ({label}): {target}"
            raise QAPacketContainmentError(CODE_SYMLINK_ESCAPE, msg)
        return

    _validate_base_dir(base_dir, label=label)
    try:
        rel_parts = target.relative_to(base_dir).parts
    except ValueError as err:
        msg = f"Path escapes base directory ({label}): {target}"
        raise QAPacketContainmentError(CODE_PATH_ESCAPE, msg) from err

    cur = base_dir
    for idx, part in enumerate(rel_parts):
        cur = cur / part
        try:
            st = os.lstat(cur)
        except FileNotFoundError:
            break
        if stat.S_ISLNK(st.st_mode):
            msg = f"Symlink refused at segment {cur} ({label})"
            raise QAPacketContainmentError(CODE_SYMLINK_ESCAPE, msg)
        is_intermediate = idx < len(rel_parts) - 1
        if is_intermediate and require_directory_parents and not stat.S_ISDIR(st.st_mode):
            msg = f"Intermediate segment is not a directory ({label}): {cur}"
            raise QAPacketContainmentError(CODE_INVALID_ENTRY, msg)


def _validate_repo_root(repo_root: Path) -> Path:
    try:
        root_lstat = os.lstat(repo_root)
    except FileNotFoundError as err:
        msg = f"Repository root does not exist: {repo_root}"
        raise QAPacketContainmentError(CODE_PATH_ESCAPE, msg) from err
    if stat.S_ISLNK(root_lstat.st_mode):
        msg = f"Repository root must not be a symlink: {repo_root}"
        raise QAPacketContainmentError(CODE_SYMLINK_ESCAPE, msg)
    if not stat.S_ISDIR(root_lstat.st_mode):
        msg = f"Repository root is not a directory: {repo_root}"
        raise QAPacketContainmentError(CODE_INVALID_ENTRY, msg)
    return repo_root.resolve(strict=True)


def _extract_rel_parts_within_root(
    repo_root: Path,
    resolved_root: Path,
    raw_text: str,
    *,
    allow_root: bool,
    label: str,
) -> list[str]:
    raw_obj = Path(raw_text)
    if ".." in raw_obj.parts:
        msg = f"Parent traversal '..' rejected in {label}: {raw_text}"
        raise QAPacketContainmentError(CODE_PATH_ESCAPE, msg)

    if raw_obj.is_absolute():
        if raw_obj.is_relative_to(repo_root):
            rel_obj = raw_obj.relative_to(repo_root)
        elif raw_obj.is_relative_to(resolved_root):
            rel_obj = raw_obj.relative_to(resolved_root)
        else:
            msg = f"{label} escapes repository root {repo_root}: {raw_text}"
            raise QAPacketContainmentError(CODE_PATH_ESCAPE, msg)
    else:
        rel_obj = raw_obj

    clean_parts = [part for part in rel_obj.parts if part not in ("", ".")]
    if not clean_parts and not allow_root:
        msg = f"{label} cannot refer to repository root directly"
        raise QAPacketContainmentError(CODE_PATH_ESCAPE, msg)
    return clean_parts


def resolve_contained_repo_path(  # noqa: PLR0913
    repo_root: Path,
    raw_path: str | Path,
    *,
    allow_root: bool = False,
    must_exist: bool = True,
    reject_secret_path: bool = True,
    label: str = "path",
) -> tuple[Path, str]:
    """Resolve a path strictly inside ``repo_root`` with full intermediate ``lstat`` walk."""
    text = _validate_raw_path_text(raw_path, label=label)
    resolved_root = _validate_repo_root(repo_root)
    clean_parts = _extract_rel_parts_within_root(
        repo_root,
        resolved_root,
        text,
        allow_root=allow_root,
        label=label,
    )

    lexical_target = resolved_root.joinpath(*clean_parts) if clean_parts else resolved_root
    check_no_symlink_segments(lexical_target, base_dir=resolved_root, label=label)

    try:
        resolved_target = lexical_target.resolve(strict=must_exist)
    except FileNotFoundError:
        raise
    except (OSError, RuntimeError) as err:
        msg = f"Failed to resolve {label} {text}: {err}"
        raise QAPacketContainmentError(CODE_PATH_ESCAPE, msg) from err

    if not resolved_target.is_relative_to(resolved_root):
        msg = f"{label} escapes repository root {resolved_root}: {text}"
        raise QAPacketContainmentError(CODE_SYMLINK_ESCAPE, msg)
    if not allow_root and resolved_target == resolved_root:
        msg = f"{label} cannot refer to repository root directly"
        raise QAPacketContainmentError(CODE_PATH_ESCAPE, msg)

    rel_posix = resolved_target.relative_to(resolved_root).as_posix()
    rel_posix = "" if rel_posix == "." else rel_posix
    if reject_secret_path and rel_posix and is_secret_repo_path(rel_posix):
        msg = f"Secret repository path rejected ({label}): {rel_posix}"
        raise QAPacketContainmentError(CODE_SECRET_PATH_DENIED, msg)

    return resolved_target, rel_posix


def open_regular_file_nofollow(file_path: Path) -> int:
    """Validate non-symlink regular file via ``lstat`` and open with ``O_NOFOLLOW | O_NONBLOCK``."""
    try:
        lstat_res = os.lstat(file_path)
    except FileNotFoundError:
        msg = f"File does not exist: {file_path}"
        raise FileNotFoundError(msg) from None

    if stat.S_ISLNK(lstat_res.st_mode):
        msg = f"Path must not be a symlink: {file_path}"
        raise QAPacketContainmentError(CODE_SYMLINK_ESCAPE, msg)
    if stat.S_ISDIR(lstat_res.st_mode):
        msg = f"Path is a directory, expected regular file: {file_path}"
        raise IsADirectoryError(msg)
    if not stat.S_ISREG(lstat_res.st_mode):
        msg = f"Path is not a regular file: {file_path}"
        raise QAPacketContainmentError(CODE_INVALID_ENTRY, msg)

    open_flags = os.O_RDONLY | getattr(os, "O_NOFOLLOW", 0) | getattr(os, "O_NONBLOCK", 0)
    try:
        return os.open(file_path, open_flags)
    except OSError as err:
        if err.errno == errno.ELOOP:
            msg = f"Path must not be a symlink: {file_path}"
            raise QAPacketContainmentError(CODE_SYMLINK_ESCAPE, msg) from err
        if err.errno == errno.EISDIR:
            msg = f"Path is a directory, expected regular file: {file_path}"
            raise IsADirectoryError(msg) from err
        if err.errno == errno.ENOENT:
            msg = f"File does not exist: {file_path}"
            raise FileNotFoundError(msg) from err
        msg = f"Failed to open regular file safely: {file_path} ({err})"
        raise QAPacketContainmentError(CODE_INVALID_ENTRY, msg) from err


def read_regular_bytes_bounded(
    file_path: Path,
    max_bytes: int = DEFAULT_MAX_FILE_BYTES,
    *,
    chunk_bytes: int = READ_CHUNK_BYTES,
) -> bytes:
    """Safely open a regular file with ``O_NOFOLLOW``, verify ``fstat``, and read bounded bytes."""
    fd = open_regular_file_nofollow(file_path)
    try:
        st = os.fstat(fd)
        if stat.S_ISDIR(st.st_mode):
            msg = f"Path is a directory, expected regular file: {file_path}"
            raise IsADirectoryError(msg)
        if not stat.S_ISREG(st.st_mode):
            msg = f"Path is not a regular file: {file_path}"
            raise QAPacketContainmentError(CODE_INVALID_ENTRY, msg)
        if st.st_size > max_bytes:
            msg = f"File {file_path.name} size {st.st_size} exceeds {max_bytes} bytes"
            raise QAPacketContainmentError(CODE_BUNDLE_TOO_LARGE, msg)

        chunks: list[bytes] = []
        total_read = 0
        while True:
            to_read = min(chunk_bytes, max_bytes + 1 - total_read)
            chunk = os.read(fd, to_read)
            if not chunk:
                break
            chunks.append(chunk)
            total_read += len(chunk)
            if total_read > max_bytes:
                msg = f"File {file_path.name} size {total_read} exceeds {max_bytes} bytes"
                raise QAPacketContainmentError(CODE_BUNDLE_TOO_LARGE, msg)
    finally:
        os.close(fd)

    return b"".join(chunks)


def read_regular_text_bounded(
    file_path: Path,
    max_bytes: int = DEFAULT_MAX_FILE_BYTES,
    *,
    errors: str = "strict",
    chunk_bytes: int = READ_CHUNK_BYTES,
) -> str:
    """Read UTF-8 text from a regular file using ``O_NOFOLLOW`` and bounded size enforcement."""
    return read_regular_bytes_bounded(
        file_path, max_bytes=max_bytes, chunk_bytes=chunk_bytes
    ).decode("utf-8", errors=errors)


def inspect_png_bytes(raw: bytes, name: str = "image.png") -> tuple[int, int]:
    """Validate PNG signature and IHDR header bytes and return ``(width, height)``."""
    if len(raw) < _PNG_SIGNATURE_BYTES or not raw.startswith(PNG_HEADER):
        msg = f"Invalid PNG signature in {name}"
        raise ValueError(msg)
    if len(raw) < _CHUNK_LEN_BYTES:
        msg = f"Truncated PNG chunk length in {name}"
        raise ValueError(msg)
    chunk_type = raw[_IHDR_START:_IHDR_END]
    if chunk_type != b"IHDR":
        msg = f"Expected IHDR chunk in {name}, got {chunk_type!r}"
        raise ValueError(msg)
    if len(raw) < _DIMS_END:
        msg = f"Truncated IHDR data in {name}"
        raise ValueError(msg)
    width, height = struct.unpack(">II", raw[_DIMS_START:_DIMS_END])
    return int(width), int(height)


def inspect_png_file(
    path: Path,
    max_bytes: int = DEFAULT_MAX_FILE_BYTES,
) -> tuple[int, int]:
    """Inspect PNG file safely without following symlinks and return ``(width, height)``."""
    try:
        raw = read_regular_bytes_bounded(path, max_bytes=max_bytes)
    except OSError as err:
        msg = f"Failed to read PNG file {path.name}: {err}"
        raise ValueError(msg) from err
    return inspect_png_bytes(raw, name=path.name)


def _verify_collected_regular_entry(
    entry_path: Path,
    *,
    resolved_packet_dir: Path,
    resolved_repo_root: Path | None,
) -> tuple[str, Path]:
    resolved_entry = entry_path.resolve(strict=True)
    if not resolved_entry.is_relative_to(resolved_packet_dir):
        msg = f"Entry escapes packet directory: {entry_path.name}"
        raise QAPacketContainmentError(CODE_SYMLINK_ESCAPE, msg)
    if resolved_repo_root is not None:
        if not resolved_entry.is_relative_to(resolved_repo_root):
            msg = f"Entry escapes repository root: {entry_path.name}"
            raise QAPacketContainmentError(CODE_SYMLINK_ESCAPE, msg)
        repo_rel = resolved_entry.relative_to(resolved_repo_root).as_posix()
        if is_secret_repo_path(repo_rel):
            msg = f"Secret repository path refused inside packet: {repo_rel}"
            raise QAPacketContainmentError(CODE_SECRET_PATH_DENIED, msg)
    packet_rel = resolved_entry.relative_to(resolved_packet_dir).as_posix()
    if is_secret_repo_path(packet_rel):
        msg = f"Secret file rejected inside packet: {packet_rel}"
        raise QAPacketContainmentError(CODE_SECRET_PATH_DENIED, msg)
    return packet_rel, resolved_entry


def collect_packet_files(
    packet_dir: Path,
    *,
    resolved_repo_root: Path | None = None,
) -> dict[str, Path]:
    """Walk ``packet_dir`` without following symlinks and map packet-relative paths."""
    check_no_symlink_segments(
        packet_dir,
        base_dir=resolved_repo_root,
        label="packet_dir",
    )
    resolved_packet_dir = packet_dir.resolve(strict=True)
    if not resolved_packet_dir.is_dir():
        msg = f"Packet path is not a directory: {packet_dir}"
        raise QAPacketContainmentError(CODE_INVALID_ENTRY, msg)

    collected: dict[str, Path] = {}

    def _walk(current_dir: Path) -> None:
        with os.scandir(current_dir) as it:
            entries = sorted(it, key=lambda e: e.name)
        for entry in entries:
            entry_path = Path(entry.path)
            st = os.lstat(entry_path)
            if stat.S_ISLNK(st.st_mode):
                msg = f"Symlink refused inside packet directory: {entry_path}"
                raise QAPacketContainmentError(CODE_SYMLINK_ESCAPE, msg)
            if stat.S_ISDIR(st.st_mode):
                dir_rel = entry_path.relative_to(resolved_packet_dir).as_posix()
                if is_secret_repo_path(dir_rel):
                    msg = f"Secret directory rejected inside packet: {dir_rel}"
                    raise QAPacketContainmentError(CODE_SECRET_PATH_DENIED, msg)
                _walk(entry_path)
                continue
            if not stat.S_ISREG(st.st_mode):
                msg = f"Forbidden special device entry: {entry.name}"
                raise QAPacketContainmentError(CODE_INVALID_ENTRY, msg)
            rel_key, resolved_entry = _verify_collected_regular_entry(
                entry_path,
                resolved_packet_dir=resolved_packet_dir,
                resolved_repo_root=resolved_repo_root,
            )
            collected[rel_key] = resolved_entry

    _walk(resolved_packet_dir)
    return collected


def is_specialist_approved(review_text: str) -> bool:
    """Return True only when ``review_text`` grants unambiguous non-negated approval."""
    if (
        _RE_NEGATED_APPROVAL_VERDICT.search(review_text)
        or _RE_NEGATED_APPROVAL_STANDALONE.search(review_text)
        or _RE_EXPLICIT_NOT_APPROVED.search(review_text)
    ):
        return False

    for match in _RE_POSITIVE_APPROVED.finditer(review_text):
        prefix = review_text[max(0, match.start() - 24) : match.start()]
        if _RE_NEGATION_PREFIX.search(prefix):
            continue
        return True
    return False


def has_negated_specialist_verdict(review_text: str) -> bool:
    """Return True if review contains an explicit rejection or negated approval."""
    return bool(
        _RE_NEGATED_APPROVAL_VERDICT.search(review_text)
        or _RE_NEGATED_APPROVAL_STANDALONE.search(review_text)
        or _RE_EXPLICIT_NOT_APPROVED.search(review_text)
    )


def check_core_artifacts_entries(
    file_sizes: dict[str, int],
    *,
    require_manifest_and_message: bool = False,
) -> PacketCheckResult:
    """Check presence and non-zero size of core QA proof bundle artifacts."""
    missing: list[str] = []
    if file_sizes.get("git-diff.patch", 0) <= 0:
        missing.append("git-diff.patch")
    if file_sizes.get("unit-test-results.txt", 0) <= 0:
        missing.append("unit-test-results.txt")
    has_build = (
        file_sizes.get("build-check.txt", 0) > 0 or file_sizes.get("build-or-typecheck.txt", 0) > 0
    )
    if not has_build:
        missing.append("build-check.txt (or build-or-typecheck.txt)")
    if require_manifest_and_message:
        if file_sizes.get("message-to-reality-checker.md", 0) <= 0:
            missing.append("message-to-reality-checker.md")
        if file_sizes.get("changed-files-manifest.txt", 0) <= 0:
            missing.append("changed-files-manifest.txt")
        if file_sizes.get("api-specialist-review.md", 0) <= 0:
            missing.append("api-specialist-review.md")
        if file_sizes.get("ui-specialist-review.md", 0) <= 0:
            missing.append("ui-specialist-review.md")

    if missing:
        return PacketCheckResult(
            check_id="CORE_ARTIFACTS_PRESENT",
            passed=False,
            detail=f"Missing or empty core artifacts: {', '.join(missing)}",
        )
    return PacketCheckResult(
        check_id="CORE_ARTIFACTS_PRESENT",
        passed=True,
        detail="Core artifacts git-diff.patch, unit-test-results.txt, and build-check.txt present.",
    )


def check_unit_tests_output(content: str | None) -> PacketCheckResult:
    """Check ``unit-test-results.txt`` contains passing summary and zero failure markers."""
    if not content:
        return PacketCheckResult(
            check_id="UNIT_TESTS_EXIT_ZERO",
            passed=False,
            detail="unit-test-results.txt is missing or empty.",
        )

    for pat in _UNIT_FAIL_PATTERNS:
        match = re.search(pat, content, re.IGNORECASE)
        if match:
            return PacketCheckResult(
                check_id="UNIT_TESTS_EXIT_ZERO",
                passed=False,
                detail=f"Unit test output contains failure marker: '{match.group(0)}'",
            )

    if not any(re.search(pat, content, re.IGNORECASE) for pat in _UNIT_PASS_PATTERNS):
        return PacketCheckResult(
            check_id="UNIT_TESTS_EXIT_ZERO",
            passed=False,
            detail="unit-test-results.txt does not contain a recognized passing summary marker.",
        )

    return PacketCheckResult(
        check_id="UNIT_TESTS_EXIT_ZERO",
        passed=True,
        detail="Unit tests executed cleanly with zero failures and verified passing summary.",
    )


def check_build_output(content: str | None) -> PacketCheckResult:
    """Check ``build-check.txt`` / ``build-or-typecheck.txt`` has zero error markers."""
    if not content:
        return PacketCheckResult(
            check_id="BUILD_CHECK_CLEAN",
            passed=False,
            detail="build-check.txt (or build-or-typecheck.txt) is missing or empty.",
        )

    for pat in _BUILD_ERROR_PATTERNS:
        match = re.search(pat, content)
        if match:
            return PacketCheckResult(
                check_id="BUILD_CHECK_CLEAN",
                passed=False,
                detail=f"Build check output contains error marker: '{match.group(0)}'",
            )

    return PacketCheckResult(
        check_id="BUILD_CHECK_CLEAN",
        passed=True,
        detail="Build, typecheck, and linter checks executed cleanly with zero error exit markers.",
    )


def _strip_dot_slash_prefix(raw: str) -> str:
    """Strip leading './' or '/' prefixes without stripping leading '.' from dotfiles."""
    cleaned = raw.strip()
    while cleaned.startswith("./"):
        cleaned = cleaned[2:]
    return cleaned.lstrip("/")


def _extract_primary_path_from_table_row(line: str) -> str | None:
    cells = [cell.strip() for cell in line.strip().strip("|").split("|")]
    if not cells:
        return None
    first = cells[0].strip("` ").strip()
    if not first or first.lower() in {"file", "file path", "path"}:
        return None
    if set(first) <= {"-", ":"}:
        return None
    return first


def _extract_primary_path_from_list_item(line: str) -> str | None:
    stripped = line.lstrip()
    if not (stripped.startswith(("- ", "* "))):
        return None
    body = stripped[2:].strip()
    if body.startswith("`"):
        end_bt = body.find("`", 1)
        if end_bt > 1:
            return body[1:end_bt].strip()
    token = body.split()[0].rstrip(":,)") if body else ""
    return token or None


def parse_turn1_primary_source_files(message_markdown: str) -> list[PrimarySourceEntry]:
    """Parse non-``docs/qa/`` paths and ``L<start>-L<end>`` ranges from Turn-1 section."""
    lines = message_markdown.splitlines()
    in_section = False
    entries_by_path: dict[str, list[tuple[int, int]]] = {}

    for line in lines:
        if not in_section:
            if _RE_HEADING_TURN1.match(line.strip()):
                in_section = True
            continue
        if _RE_ANY_TOP_HEADING.match(line.strip()):
            break

        stripped = line.strip()
        if not stripped:
            continue

        raw_path: str | None = None
        if stripped.startswith("|"):
            raw_path = _extract_primary_path_from_table_row(stripped)
        elif stripped.startswith(("- ", "* ")):
            raw_path = _extract_primary_path_from_list_item(stripped)

        if not raw_path:
            continue

        # Strip optional trailing ':L1-L10' suffix if written inline
        path_only = re.sub(r":L\d+-L\d+.*$", "", raw_path).strip()
        norm_path = _strip_dot_slash_prefix(path_only)
        if not norm_path or norm_path.startswith("docs/qa/"):
            continue

        ranges = [(int(m.group(1)), int(m.group(2))) for m in _RE_LINE_RANGE.finditer(stripped)]
        bucket = entries_by_path.setdefault(norm_path, [])
        bucket.extend(ranges)

    return [
        PrimarySourceEntry(rel_path=path, line_ranges=tuple(ranges))
        for path, ranges in entries_by_path.items()
    ]


def scan_placeholders(
    text_files: dict[str, str],
) -> list[PlaceholderFinding]:
    """Scan proof artifacts (excluding ``git-diff.patch``) for forbidden placeholder text."""
    findings: list[PlaceholderFinding] = []
    for rel_path, content in sorted(text_files.items()):
        if rel_path == "git-diff.patch":
            continue
        is_target = rel_path in {
            "message-to-reality-checker.md",
            "unit-test-results.txt",
            "build-check.txt",
            "build-or-typecheck.txt",
        } or rel_path.endswith("-specialist-review.md")
        if not is_target:
            continue

        for line_idx, line in enumerate(content.splitlines(), start=1):
            lowered = line.lower()
            findings.extend(
                PlaceholderFinding(
                    rel_path=rel_path,
                    line_number=line_idx,
                    phrase=phrase,
                )
                for phrase in FORBIDDEN_PLACEHOLDER_PHRASES
                if phrase in lowered
            )
    return findings


def _digest8(secret_value: str) -> str:
    return hashlib.sha256(secret_value.encode("utf-8", errors="replace")).hexdigest()[
        :_SHA256_PREFIX_LEN
    ]


def _scan_explicit_regexes(
    rel_path: str,
    text: str,
    covered_spans: list[tuple[int, int]],
) -> list[ZeroEchoSecretFinding]:
    findings: list[ZeroEchoSecretFinding] = []
    seen_keys: set[tuple[int, str]] = set()

    detectors: tuple[tuple[str, re.Pattern[str]], ...] = (
        ("GITHUB_TOKEN", _RE_EXPLICIT_GITHUB),
        ("GITLAB_TOKEN", _RE_EXPLICIT_GITLAB),
        ("AWS_ACCESS_KEY", _RE_EXPLICIT_AWS),
        ("GOOGLE_KEY", _RE_EXPLICIT_GOOGLE),
        ("STRIPE_KEY", _RE_EXPLICIT_STRIPE),
        ("SLACK_TOKEN", _RE_EXPLICIT_SLACK),
        ("KANBAN_KEY", _RE_EXPLICIT_KANBAN),
        ("AGE_SECRET_KEY", _RE_EXPLICIT_AGE),
        ("PRIVATE_KEY", _RE_PEM_HEADER),
    )

    def _is_covered(start: int, end: int) -> bool:
        return any(not (end <= cov_s or start >= cov_e) for cov_s, cov_e in covered_spans)

    for rule_id, pattern in detectors:
        for match in pattern.finditer(text):
            if _is_covered(match.start(), match.end()):
                continue
            digest8 = _digest8(match.group(0))
            line_num = text.count("\n", 0, match.start()) + 1
            dedup = (line_num, digest8)
            if dedup not in seen_keys:
                seen_keys.add(dedup)
                covered_spans.append((match.start(), match.end()))
                findings.append(
                    ZeroEchoSecretFinding(
                        rel_path=rel_path,
                        line_number=line_num,
                        rule_id=rule_id,
                        sha256_prefix_8=digest8,
                    )
                )

    for match in _RE_EXPLICIT_API_KEY.finditer(text):
        if _is_covered(match.start(), match.end()):
            continue
        body = match.group(1)
        has_digit = any(ch.isdigit() for ch in body)
        mixed_case = any(ch.isupper() for ch in body) and any(ch.islower() for ch in body)
        if not (has_digit or mixed_case):
            continue
        digest8 = _digest8(match.group(0))
        line_num = text.count("\n", 0, match.start()) + 1
        dedup = (line_num, digest8)
        if dedup not in seen_keys:
            seen_keys.add(dedup)
            covered_spans.append((match.start(), match.end()))
            findings.append(
                ZeroEchoSecretFinding(
                    rel_path=rel_path,
                    line_number=line_num,
                    rule_id="API_KEY",
                    sha256_prefix_8=digest8,
                )
            )

    return findings


def scan_text_for_zero_echo_secrets(
    rel_path: str,
    text: str,
) -> list[ZeroEchoSecretFinding]:
    """Scan ``text`` with ``outbound_secret_scrubber`` and regexes without echoing secrets."""
    if not text:
        return []

    findings: list[ZeroEchoSecretFinding] = []
    covered_spans: list[tuple[int, int]] = []
    seen_line_digest: set[tuple[int, str]] = set()

    scrub_res = outbound_secret_scrubber(text)
    if scrub_res.redacted:
        for f in scrub_res.findings:
            line_num = text.count("\n", 0, f.start) + 1
            digest8 = _digest8(text[f.start : f.end])
            covered_spans.append((f.start, f.end))
            dedup = (line_num, digest8)
            if dedup not in seen_line_digest:
                seen_line_digest.add(dedup)
                findings.append(
                    ZeroEchoSecretFinding(
                        rel_path=rel_path,
                        line_number=line_num,
                        rule_id=f.kind.value,
                        sha256_prefix_8=digest8,
                    )
                )

    explicit = _scan_explicit_regexes(rel_path, text, covered_spans)
    for ef in explicit:
        dedup = (ef.line_number, ef.sha256_prefix_8)
        if dedup not in seen_line_digest:
            seen_line_digest.add(dedup)
            findings.append(ef)

    findings.sort(key=lambda item: (item.line_number, item.rule_id, item.sha256_prefix_8))
    return findings


def build_manifest_text(
    repo_root: Path,
    file_paths: Sequence[Path],
    *,
    max_file_bytes: int = DEFAULT_MAX_FILE_BYTES,
) -> tuple[str, dict[str, str]]:
    """Compute canonical ``<64-hex-sha256>  <repo_relpath>`` lines across ``file_paths``."""
    resolved_root = repo_root.resolve(strict=True)
    hashes_by_rel: dict[str, str] = {}

    for target in file_paths:
        resolved_target, rel_posix = resolve_contained_repo_path(
            resolved_root,
            target,
            must_exist=True,
            reject_secret_path=True,
            label="manifest_entry",
        )
        raw = read_regular_bytes_bounded(resolved_target, max_bytes=max_file_bytes)
        hashes_by_rel[rel_posix] = hashlib.sha256(raw).hexdigest()

    ordered = sorted(hashes_by_rel.items(), key=lambda kv: kv[0])
    lines = [f"{digest}  {relpath}" for relpath, digest in ordered]
    return ("\n".join(lines) + "\n") if lines else "", hashes_by_rel


def refresh_manifest_atomically(
    packet_dir: Path,
    manifest_text: str,
) -> Path:
    """Write ``changed-files-manifest.txt`` atomically via temp file + ``chmod 0o644`` + replace."""
    manifest_path = packet_dir / "changed-files-manifest.txt"
    check_no_symlink_segments(manifest_path, base_dir=packet_dir, label="changed-files-manifest")

    tmp_path: Path | None = None
    try:
        with tempfile.NamedTemporaryFile(
            mode="w",
            encoding="utf-8",
            dir=packet_dir,
            prefix=".changed-files-manifest.",
            suffix=".tmp",
            delete=False,
        ) as tmp_fh:
            tmp_path = Path(tmp_fh.name)
            tmp_fh.write(manifest_text)
            tmp_fh.flush()
            os.fsync(tmp_fh.fileno())
        tmp_path.chmod(0o644)
        tmp_path.replace(manifest_path)
    finally:
        if tmp_path is not None and tmp_path.exists():
            tmp_path.unlink(missing_ok=True)

    return manifest_path


def _parse_manifest_entries(manifest_text: str) -> tuple[dict[str, str] | None, str | None]:
    parsed: dict[str, str] = {}
    for line_no, raw_line in enumerate(manifest_text.splitlines(), start=1):
        if not raw_line.strip():
            continue
        match = _RE_MANIFEST_LINE.fullmatch(raw_line)
        if not match:
            return None, f"Malformed manifest line {line_no}"
        digest, relpath = match.group(1), match.group(2)
        if relpath in parsed:
            return None, f"Duplicate manifest entry {relpath!r} on line {line_no}"
        parsed[relpath] = digest
    return parsed, None


_NON_UI_MANIFEST_BASENAMES: Final[frozenset[str]] = frozenset(
    {"AGENTS.md", "CLAUDE.md", "README.md"}
)


def _is_frontend_ui_path(rel_path: str) -> bool:
    norm = _strip_dot_slash_prefix(rel_path)
    if PurePosixPath(norm).name in _NON_UI_MANIFEST_BASENAMES:
        return False
    return norm.startswith("kanban/web/") or norm.endswith((".tsx", ".css"))


def _is_api_or_mcp_path(rel_path: str) -> bool:
    norm = _strip_dot_slash_prefix(rel_path)
    return norm.startswith(("kanban/api/", "mcp/"))


def _extract_diff_touched_paths(patch_text: str) -> set[str]:
    touched: set[str] = set()
    for line in patch_text.splitlines():
        m = _RE_DIFF_FILE_HEADER.match(line)
        if not m:
            continue
        for grp in m.groups():
            if grp and grp != "/dev/null":
                touched.add(_strip_dot_slash_prefix(grp))
    return touched


def _check_markdown_no_dashes(md_files: dict[str, str]) -> PacketCheckResult:
    violations: list[str] = []
    for rel_path, content in sorted(md_files.items()):
        for line_no, line in enumerate(content.splitlines(), start=1):
            for ch in line:
                if ch in FORBIDDEN_DASHES:
                    violations.append(f"{rel_path}:{line_no} ({FORBIDDEN_DASHES[ch]})")
                    break
    if violations:
        return PacketCheckResult(
            check_id="UNICODE_DASH_FREE",
            passed=False,
            detail=f"Unicode em/en-dashes forbidden in markdown: {', '.join(violations[:5])}",
        )
    return PacketCheckResult(
        check_id="UNICODE_DASH_FREE",
        passed=True,
        detail="Zero Unicode em/en-dashes found in packet markdown files.",
    )


def _validate_screenshot_pngs(
    png_paths: dict[str, Path],
    *,
    max_file_bytes: int,
) -> PacketCheckResult:
    screenshot_pngs = {
        k: p for k, p in png_paths.items() if k.startswith("screenshots/") or "/screenshots/" in k
    }
    valid_count = 0
    invalid_reasons: list[str] = []
    for rel_key, png_path in sorted(screenshot_pngs.items()):
        try:
            w, h = inspect_png_file(png_path, max_bytes=max_file_bytes)
        except ValueError as err:
            invalid_reasons.append(f"{rel_key}: {err}")
        else:
            if w > 0 and h > 0:
                valid_count += 1
            else:
                invalid_reasons.append(f"{rel_key}: zero PNG dimensions ({w}x{h})")

    if invalid_reasons:
        return PacketCheckResult(
            check_id="UI_SPECIALIST_GATE",
            passed=False,
            detail=f"Invalid PNG screenshot(s): {'; '.join(invalid_reasons[:3])}",
        )
    if valid_count < MIN_UI_SCREENSHOTS:
        return PacketCheckResult(
            check_id="UI_SPECIALIST_GATE",
            passed=False,
            detail=(
                f"Frontend UI files touched; requires >= {MIN_UI_SCREENSHOTS} "
                f"valid IHDR PNG screenshots, found {valid_count}."
            ),
        )
    return PacketCheckResult(
        check_id="UI_SPECIALIST_GATE",
        passed=True,
        detail=f"UI specialist review APPROVED with {valid_count} valid IHDR PNG screenshots.",
    )


def _check_ui_review_and_screenshots(
    ui_review_text: str | None,
    png_paths: dict[str, Path],
    *,
    frontend_touched: bool,
    max_file_bytes: int,
) -> PacketCheckResult:
    if not ui_review_text:
        return PacketCheckResult(
            check_id="UI_SPECIALIST_GATE",
            passed=False,
            detail="ui-specialist-review.md is missing or empty.",
        )

    if has_negated_specialist_verdict(ui_review_text):
        return PacketCheckResult(
            check_id="UI_SPECIALIST_GATE",
            passed=False,
            detail="ui-specialist-review.md contains negated or rejected verdict.",
        )

    approved = is_specialist_approved(ui_review_text)
    has_na = bool(_RE_NA_NON_UI.search(ui_review_text))

    if not frontend_touched:
        if approved or has_na:
            return PacketCheckResult(
                check_id="UI_SPECIALIST_GATE",
                passed=True,
                detail=(
                    "UI specialist review satisfied "
                    "(APPROVED or N/A - Non-UI with zero frontend files touched)."
                ),
            )
        return PacketCheckResult(
            check_id="UI_SPECIALIST_GATE",
            passed=False,
            detail="ui-specialist-review.md must declare APPROVED or N/A - Non-UI.",
        )

    if not approved:
        return PacketCheckResult(
            check_id="UI_SPECIALIST_GATE",
            passed=False,
            detail=(
                "Frontend UI files touched; "
                "ui-specialist-review.md lacks explicit APPROVED verdict."
            ),
        )

    return _validate_screenshot_pngs(png_paths, max_file_bytes=max_file_bytes)


def _check_api_review(
    api_review_text: str | None,
    *,
    api_touched: bool,
) -> PacketCheckResult:
    if not api_review_text:
        return PacketCheckResult(
            check_id="API_SPECIALIST_GATE",
            passed=False,
            detail="api-specialist-review.md is missing or empty.",
        )

    if has_negated_specialist_verdict(api_review_text):
        return PacketCheckResult(
            check_id="API_SPECIALIST_GATE",
            passed=False,
            detail="api-specialist-review.md contains negated or rejected verdict.",
        )

    approved = is_specialist_approved(api_review_text)
    has_na = bool(_RE_NA_GENERIC.search(api_review_text))
    if api_touched and not approved:
        return PacketCheckResult(
            check_id="API_SPECIALIST_GATE",
            passed=False,
            detail=(
                "API/MCP files touched; api-specialist-review.md lacks explicit APPROVED verdict."
            ),
        )
    if not (approved or has_na):
        return PacketCheckResult(
            check_id="API_SPECIALIST_GATE",
            passed=False,
            detail="api-specialist-review.md lacks APPROVED verdict or N/A declaration.",
        )

    return PacketCheckResult(
        check_id="API_SPECIALIST_GATE",
        passed=True,
        detail="API specialist review satisfied.",
    )


def _check_single_primary_source(
    repo_root: Path,
    entry: PrimarySourceEntry,
    *,
    check_line_ranges: bool,
    max_file_bytes: int,
) -> tuple[Path | None, str | None, list[str]]:
    try:
        target, _rel = resolve_contained_repo_path(
            repo_root,
            entry.rel_path,
            must_exist=True,
            reject_secret_path=True,
            label="primary_source_file",
        )
        text = read_regular_text_bounded(target, max_bytes=max_file_bytes, errors="replace")
    except FileNotFoundError:
        return None, entry.rel_path, []
    except IsADirectoryError:
        return None, f"{entry.rel_path} (is a directory)", []

    stale_ranges: list[str] = []
    if check_line_ranges and entry.line_ranges:
        actual_lines = len(text.splitlines())
        stale_ranges.extend(
            f"{entry.rel_path}:L{start}-L{end} (actual lines={actual_lines})"
            for start, end in entry.line_ranges
            if start < 1 or start > end or end > actual_lines
        )
    return target, None, stale_ranges


def _validate_primary_sources(
    repo_root: Path,
    entries: list[PrimarySourceEntry],
    *,
    check_line_ranges: bool,
    max_file_bytes: int,
) -> tuple[list[Path], PacketCheckResult, PacketCheckResult]:
    if not entries:
        missing_res = PacketCheckResult(
            check_id="MISSING_PRIMARY_SOURCE_FILE",
            passed=False,
            detail="## Turn-1 Primary Source Files must list >= 1 non-docs/qa/ repository file.",
        )
        range_res = PacketCheckResult(
            check_id="STALE_LINE_RANGE",
            passed=True,
            detail="Skipped line-range verification (no primary source files listed).",
        )
        return [], missing_res, range_res

    resolved_paths: list[Path] = []
    missing_files: list[str] = []
    stale_ranges: list[str] = []

    for entry in entries:
        target, missing, entry_stale = _check_single_primary_source(
            repo_root,
            entry,
            check_line_ranges=check_line_ranges,
            max_file_bytes=max_file_bytes,
        )
        if missing is not None:
            missing_files.append(missing)
        elif target is not None:
            resolved_paths.append(target)
        stale_ranges.extend(entry_stale)

    missing_res = (
        PacketCheckResult(
            check_id="MISSING_PRIMARY_SOURCE_FILE",
            passed=False,
            detail=f"Missing primary source file(s): {', '.join(missing_files)}",
        )
        if missing_files
        else PacketCheckResult(
            check_id="MISSING_PRIMARY_SOURCE_FILE",
            passed=True,
            detail=f"Verified {len(resolved_paths)} primary source file(s) exist.",
        )
    )

    if stale_ranges:
        range_res = PacketCheckResult(
            check_id="STALE_LINE_RANGE",
            passed=False,
            detail=f"Stale or invalid line range(s): {', '.join(stale_ranges)}",
        )
    else:
        detail = (
            "All Turn-1 primary source line ranges verified within bounds."
            if check_line_ranges
            else "Line-range verification disabled (--no-check-line-ranges)."
        )
        range_res = PacketCheckResult(
            check_id="STALE_LINE_RANGE",
            passed=True,
            detail=detail,
        )

    return resolved_paths, missing_res, range_res


def _diff_manifest_maps(
    parsed: dict[str, str],
    expected: dict[str, str],
) -> list[str]:
    drifts: list[str] = []
    for relpath, digest in sorted(expected.items()):
        actual_digest = parsed.get(relpath)
        if actual_digest is None:
            drifts.append(f"missing:{relpath}")
        elif actual_digest != digest:
            drifts.append(f"hash_mismatch:{relpath}")
    drifts.extend(f"unexpected:{relpath}" for relpath in sorted(parsed) if relpath not in expected)
    return drifts


def _verify_or_refresh_manifest(  # noqa: PLR0913
    *,
    resolved_root: Path,
    packet_dir: Path,
    packet_files: dict[str, Path],
    primary_paths: list[Path],
    primary_ok: bool,
    refresh_manifests: bool,
    max_file_bytes: int,
) -> tuple[bool, PacketCheckResult]:
    manifest_target_paths: list[Path] = list(primary_paths) + [
        p for rel, p in sorted(packet_files.items()) if rel != "changed-files-manifest.txt"
    ]

    if refresh_manifests:
        if not primary_ok:
            return False, PacketCheckResult(
                check_id="MANIFEST_SHA256_MISMATCH",
                passed=False,
                detail=(
                    "Cannot refresh changed-files-manifest.txt "
                    "while primary source files are missing."
                ),
            )
        manifest_text, _ = build_manifest_text(
            resolved_root,
            manifest_target_paths,
            max_file_bytes=max_file_bytes,
        )
        refresh_manifest_atomically(packet_dir, manifest_text)
        packet_files["changed-files-manifest.txt"] = packet_dir / "changed-files-manifest.txt"
        return True, PacketCheckResult(
            check_id="MANIFEST_SHA256_MISMATCH",
            passed=True,
            detail=(
                "Atomically refreshed changed-files-manifest.txt "
                f"({len(manifest_target_paths)} entries)."
            ),
        )

    manifest_path = packet_files.get("changed-files-manifest.txt")
    if manifest_path is None:
        return False, PacketCheckResult(
            check_id="MANIFEST_SHA256_MISMATCH",
            passed=False,
            detail="changed-files-manifest.txt is missing.",
        )

    manifest_raw = read_regular_text_bounded(
        manifest_path, max_bytes=max_file_bytes, errors="replace"
    )
    parsed, parse_err = _parse_manifest_entries(manifest_raw)
    if parsed is None:
        return False, PacketCheckResult(
            check_id="MANIFEST_SHA256_MISMATCH",
            passed=False,
            detail=f"changed-files-manifest.txt parse error: {parse_err}",
        )

    _, expected = build_manifest_text(
        resolved_root,
        manifest_target_paths,
        max_file_bytes=max_file_bytes,
    )
    drifts = _diff_manifest_maps(parsed, expected)
    if drifts:
        return False, PacketCheckResult(
            check_id="MANIFEST_SHA256_MISMATCH",
            passed=False,
            detail=f"Manifest SHA-256 drift detected: {', '.join(drifts[:5])}",
        )

    return False, PacketCheckResult(
        check_id="MANIFEST_SHA256_MISMATCH",
        passed=True,
        detail=f"Verified {len(expected)} SHA-256 entries in changed-files-manifest.txt.",
    )


def _load_packet_contents(
    packet_files: dict[str, Path],
    *,
    max_file_bytes: int,
) -> tuple[dict[str, int], dict[str, str], dict[str, Path]]:
    file_sizes: dict[str, int] = {}
    text_contents: dict[str, str] = {}
    png_paths: dict[str, Path] = {}
    for rel_key, fpath in packet_files.items():
        if rel_key.lower().endswith(".png"):
            raw_bytes = read_regular_bytes_bounded(fpath, max_bytes=max_file_bytes)
            file_sizes[rel_key] = len(raw_bytes)
            png_paths[rel_key] = fpath
        else:
            txt = read_regular_text_bounded(fpath, max_bytes=max_file_bytes, errors="replace")
            file_sizes[rel_key] = len(txt.encode("utf-8", errors="replace"))
            text_contents[rel_key] = txt
    return file_sizes, text_contents, png_paths


def _evaluate_packet_contents(  # noqa: PLR0913
    *,
    resolved_root: Path,
    resolved_packet_dir: Path,
    packet_files: dict[str, Path],
    refresh_manifests: bool,
    check_line_ranges: bool,
    max_file_bytes: int,
) -> tuple[
    bool,
    list[PrimarySourceEntry],
    tuple[PacketCheckResult, ...],
    tuple[ZeroEchoSecretFinding, ...],
    tuple[PlaceholderFinding, ...],
]:
    file_sizes, text_contents, png_paths = _load_packet_contents(
        packet_files, max_file_bytes=max_file_bytes
    )

    msg_text = text_contents.get("message-to-reality-checker.md", "")
    primary_entries = parse_turn1_primary_source_files(msg_text) if msg_text else []
    primary_paths, primary_exists_check, line_range_check = _validate_primary_sources(
        resolved_root,
        primary_entries,
        check_line_ranges=check_line_ranges,
        max_file_bytes=max_file_bytes,
    )

    manifest_refreshed, manifest_check = _verify_or_refresh_manifest(
        resolved_root=resolved_root,
        packet_dir=resolved_packet_dir,
        packet_files=packet_files,
        primary_paths=primary_paths,
        primary_ok=primary_exists_check.passed,
        refresh_manifests=refresh_manifests,
        max_file_bytes=max_file_bytes,
    )
    if manifest_refreshed:
        refreshed_manifest = read_regular_text_bounded(
            packet_files["changed-files-manifest.txt"],
            max_bytes=max_file_bytes,
            errors="replace",
        )
        file_sizes["changed-files-manifest.txt"] = len(refreshed_manifest.encode("utf-8"))
        text_contents["changed-files-manifest.txt"] = refreshed_manifest

    diff_text = text_contents.get("git-diff.patch", "")
    all_touched = {e.rel_path for e in primary_entries} | _extract_diff_touched_paths(diff_text)
    frontend_touched = any(_is_frontend_ui_path(p) for p in all_touched)
    api_touched = any(_is_api_or_mcp_path(p) for p in all_touched)

    md_files = {k: v for k, v in text_contents.items() if k.lower().endswith(".md")}
    placeholder_findings = scan_placeholders(text_contents)
    placeholder_check = _build_placeholder_check(placeholder_findings)

    secret_findings: list[ZeroEchoSecretFinding] = []
    for rel_key, content in sorted(text_contents.items()):
        secret_findings.extend(scan_text_for_zero_echo_secrets(rel_key, content))
    secret_check = _build_secret_check(secret_findings)

    checks = (
        check_core_artifacts_entries(file_sizes, require_manifest_and_message=True),
        check_unit_tests_output(text_contents.get("unit-test-results.txt")),
        check_build_output(
            text_contents.get("build-check.txt") or text_contents.get("build-or-typecheck.txt")
        ),
        _check_markdown_no_dashes(md_files),
        _check_api_review(text_contents.get("api-specialist-review.md"), api_touched=api_touched),
        _check_ui_review_and_screenshots(
            text_contents.get("ui-specialist-review.md"),
            png_paths,
            frontend_touched=frontend_touched,
            max_file_bytes=max_file_bytes,
        ),
        primary_exists_check,
        line_range_check,
        placeholder_check,
        secret_check,
        manifest_check,
    )
    return (
        manifest_refreshed,
        primary_entries,
        checks,
        tuple(secret_findings),
        tuple(placeholder_findings),
    )


def _build_placeholder_check(findings: list[PlaceholderFinding]) -> PacketCheckResult:
    if not findings:
        return PacketCheckResult(
            check_id="PLACEHOLDER_TEXT_FOUND",
            passed=True,
            detail="Zero forbidden placeholder strings detected.",
        )
    first_ph = findings[0]
    return PacketCheckResult(
        check_id="PLACEHOLDER_TEXT_FOUND",
        passed=False,
        detail=(
            f"Placeholder text found in {len(findings)} location(s), "
            f"e.g. {first_ph.rel_path}:{first_ph.line_number} ({first_ph.phrase!r})"
        ),
    )


def _build_secret_check(findings: list[ZeroEchoSecretFinding]) -> PacketCheckResult:
    if not findings:
        return PacketCheckResult(
            check_id="SECRET_TOKEN_DETECTED",
            passed=True,
            detail="Zero secrets or tokens detected across packet text files.",
        )
    summary_refs = ", ".join(
        f"{sf.rel_path}:{sf.line_number}[{sf.rule_id}:{sf.sha256_prefix_8}]" for sf in findings[:5]
    )
    return PacketCheckResult(
        check_id="SECRET_TOKEN_DETECTED",
        passed=False,
        detail=f"Detected {len(findings)} potential secret(s): {summary_refs}",
    )


def verify_single_packet(  # noqa: PLR0913
    *,
    repo_root: Path,
    qa_root: Path,
    ticket: str,
    refresh_manifests: bool = False,
    check_line_ranges: bool = True,
    max_file_bytes: int = DEFAULT_MAX_FILE_BYTES,
) -> PacketVerificationReport:
    """Verify a single ``docs/qa/<TICKET>/`` proof packet against all deterministic rules."""
    ticket_key = validate_ticket_key(ticket)
    resolved_root, _ = resolve_contained_repo_path(
        repo_root,
        repo_root,
        allow_root=True,
        must_exist=True,
        reject_secret_path=False,
        label="repo_root",
    )
    resolved_qa_root, _ = resolve_contained_repo_path(
        resolved_root,
        qa_root,
        allow_root=False,
        must_exist=False,
        reject_secret_path=True,
        label="qa_root",
    )

    if resolved_qa_root.exists() and not resolved_qa_root.is_dir():
        msg = f"QA root path is not a directory: {resolved_qa_root}"
        raise QAPacketContainmentError(CODE_INVALID_ENTRY, msg)

    packet_rel_from_root = (resolved_qa_root / ticket_key).relative_to(resolved_root)
    if not resolved_qa_root.exists():
        missing_check = PacketCheckResult(
            check_id="CORE_ARTIFACTS_PRESENT",
            passed=False,
            detail=f"Proof packet directory does not exist: {packet_rel_from_root.as_posix()}",
        )
        return PacketVerificationReport(
            ticket=ticket_key,
            packet_dir=packet_rel_from_root.as_posix(),
            ok=False,
            manifest_refreshed=False,
            primary_source_files=(),
            checks=(missing_check,),
            failures=(missing_check.check_id,),
            secret_findings=(),
            placeholder_findings=(),
        )

    try:
        resolved_packet_dir, packet_rel_posix = resolve_contained_repo_path(
            resolved_root,
            packet_rel_from_root,
            must_exist=True,
            reject_secret_path=True,
            label="packet_dir",
        )
    except FileNotFoundError:
        missing_check = PacketCheckResult(
            check_id="CORE_ARTIFACTS_PRESENT",
            passed=False,
            detail=f"Proof packet directory does not exist: {packet_rel_from_root.as_posix()}",
        )
        return PacketVerificationReport(
            ticket=ticket_key,
            packet_dir=packet_rel_from_root.as_posix(),
            ok=False,
            manifest_refreshed=False,
            primary_source_files=(),
            checks=(missing_check,),
            failures=(missing_check.check_id,),
            secret_findings=(),
            placeholder_findings=(),
        )

    packet_files = collect_packet_files(resolved_packet_dir, resolved_repo_root=resolved_root)
    (
        manifest_refreshed,
        primary_entries,
        checks,
        secret_findings,
        placeholder_findings,
    ) = _evaluate_packet_contents(
        resolved_root=resolved_root,
        resolved_packet_dir=resolved_packet_dir,
        packet_files=packet_files,
        refresh_manifests=refresh_manifests,
        check_line_ranges=check_line_ranges,
        max_file_bytes=max_file_bytes,
    )
    failures = tuple(c.check_id for c in checks if not c.passed)
    return PacketVerificationReport(
        ticket=ticket_key,
        packet_dir=packet_rel_posix,
        ok=len(failures) == 0,
        manifest_refreshed=manifest_refreshed,
        primary_source_files=tuple(e.rel_path for e in primary_entries),
        checks=checks,
        failures=failures,
        secret_findings=secret_findings,
        placeholder_findings=placeholder_findings,
    )


def _extract_keys_from_git_porcelain(
    stdout_bytes: bytes,
    *,
    resolved_qa_root: Path,
    qa_rel: str,
) -> list[str]:
    tokens = stdout_bytes.split(b"\x00")
    keys: list[str] = []
    seen: set[str] = set()
    qa_prefix = f"{qa_rel.rstrip('/')}/"
    idx = 0
    while idx < len(tokens):
        raw_entry = tokens[idx]
        idx += 1
        if not raw_entry:
            continue
        entry = raw_entry.decode("utf-8", errors="replace")
        if len(entry) < _MIN_PORT_GIT_STATUS_LEN:
            continue
        xy = entry[:2]
        path_str = entry[3:]
        if "R" in xy or "C" in xy:
            idx += 1
        if not path_str.startswith(qa_prefix):
            continue
        key = path_str[len(qa_prefix) :].split("/", 1)[0].strip()
        if not TICKET_KEY_RE.fullmatch(key):
            continue
        candidate_dir = resolved_qa_root / key
        if candidate_dir.is_symlink():
            msg = f"Symlink refused for QA packet directory: {candidate_dir}"
            raise QAPacketContainmentError(CODE_SYMLINK_ESCAPE, msg)
        if not candidate_dir.exists() and "D" in xy:
            continue
        if key not in seen:
            seen.add(key)
            keys.append(key)
    return keys


def discover_changed_ticket_keys(
    repo_root: Path,
    qa_root: Path,
) -> list[str]:
    """Auto-discover modified or untracked ``docs/qa/<KEY>/`` ticket keys via ``git status``."""
    resolved_root, _ = resolve_contained_repo_path(
        repo_root,
        repo_root,
        allow_root=True,
        must_exist=True,
        reject_secret_path=False,
        label="repo_root",
    )
    try:
        resolved_qa_root, qa_rel = resolve_contained_repo_path(
            resolved_root,
            qa_root,
            allow_root=False,
            must_exist=True,
            reject_secret_path=True,
            label="qa_root",
        )
    except FileNotFoundError:
        return []

    git_bin = shutil.which("git")
    if not git_bin:
        msg = "git executable not found in PATH for --changed discovery"
        raise QAPacketUsageError(msg)

    proc = subprocess.run(  # noqa: S603
        [git_bin, "-C", str(resolved_root), "status", "--porcelain=v1", "-z", "--", qa_rel],
        capture_output=True,
        check=False,
        timeout=15,
    )
    if proc.returncode != 0:
        err_text = proc.stderr.decode("utf-8", errors="replace").strip()
        msg = f"git status failed in {resolved_root}: {err_text or f'exit {proc.returncode}'}"
        raise QAPacketUsageError(msg)

    return _extract_keys_from_git_porcelain(
        proc.stdout,
        resolved_qa_root=resolved_qa_root,
        qa_rel=qa_rel,
    )


def discover_all_ticket_keys(
    repo_root: Path,
    qa_root: Path,
) -> list[str]:
    """Discover all ``<KEY>`` packet directories inside ``qa_root``."""
    resolved_root, _ = resolve_contained_repo_path(
        repo_root,
        repo_root,
        allow_root=True,
        must_exist=True,
        reject_secret_path=False,
        label="repo_root",
    )
    try:
        resolved_qa_root, _ = resolve_contained_repo_path(
            resolved_root,
            qa_root,
            allow_root=False,
            must_exist=True,
            reject_secret_path=True,
            label="qa_root",
        )
    except FileNotFoundError:
        return []

    keys: list[str] = []
    with os.scandir(resolved_qa_root) as it:
        entries = sorted(it, key=lambda e: e.name)
    for entry in entries:
        if not TICKET_KEY_RE.fullmatch(entry.name):
            continue
        entry_path = Path(entry.path)
        st = os.lstat(entry_path)
        if stat.S_ISLNK(st.st_mode):
            msg = f"Symlink refused for QA packet directory: {entry_path}"
            raise QAPacketContainmentError(CODE_SYMLINK_ESCAPE, msg)
        if stat.S_ISDIR(st.st_mode):
            keys.append(entry.name)
    return keys


def verify_wave_packets(  # noqa: PLR0913
    *,
    repo_root: Path,
    qa_root: Path,
    tickets: Sequence[str],
    refresh_manifests: bool = False,
    check_line_ranges: bool = True,
    max_file_bytes: int = DEFAULT_MAX_FILE_BYTES,
) -> WaveVerificationReport:
    """Verify a list of ticket keys and return an aggregated ``WaveVerificationReport``."""
    validated_keys: list[str] = []
    seen: set[str] = set()
    for raw_ticket in tickets:
        key = validate_ticket_key(raw_ticket)
        if key not in seen:
            seen.add(key)
            validated_keys.append(key)

    packets = tuple(
        verify_single_packet(
            repo_root=repo_root,
            qa_root=qa_root,
            ticket=key,
            refresh_manifests=refresh_manifests,
            check_line_ranges=check_line_ranges,
            max_file_bytes=max_file_bytes,
        )
        for key in validated_keys
    )
    passed_count = sum(1 for p in packets if p.ok)
    failed_count = len(packets) - passed_count
    refreshed_count = sum(1 for p in packets if p.manifest_refreshed)
    return WaveVerificationReport(
        schema_version=1,
        ok=failed_count == 0,
        summary={
            "total": len(packets),
            "passed": passed_count,
            "failed": failed_count,
            "refreshed_manifests": refreshed_count,
        },
        packets=packets,
    )
