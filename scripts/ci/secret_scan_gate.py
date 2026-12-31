#!/usr/bin/env python3
"""Zero-dependency Git secret-history and check-in gate for ThumbsUp-HQ/kanban.

Modes:
  --staged        Scan staged index changes (fast local pre-commit hook).
  --full-history  Scan every unique blob across the entire git history
                  (Forgejo CI gate; fails the build if any un-allowlisted secret
                  exists anywhere in history).
  --pre-receive   Read Git pre-receive hook lines (`oldrev newrev refname`) from
                  stdin and reject pushes introducing any un-allowlisted secret.
  --write-baseline
                  Record SHA-256 fingerprints of verified-synthetic historical
                  matches into `.secret-scan-baseline.json` (never writes raw
                  secret text; refuses to overwrite reviewed entries).
"""

from __future__ import annotations

import argparse
import hashlib
import json
import os
import re
import shutil
import stat
import subprocess
import sys
import threading
from collections import defaultdict
from dataclasses import dataclass
from datetime import UTC, date, datetime
from pathlib import Path
from typing import IO, Any

ZERO_OID = "0" * 40
ZERO_OID_SHA256 = "0" * 64
ZERO_OIDS: frozenset[str] = frozenset({ZERO_OID, ZERO_OID_SHA256})
MAX_STREAM_BLOB_BYTES = 100_000_000
STREAM_CHUNK_BYTES = 2_097_152
MAX_PEM_BODY_BYTES = 65_536
STREAM_OVERLAP_BYTES = 131_072
DEFAULT_BASELINE_NAME = ".secret-scan-baseline.json"
DEFAULT_EXPIRY_DATE = "2027-12-31"
MIN_PREVIEW_LEN = 12
BATCH_FIELD_COUNT = 3
PRE_RECEIVE_FIELD_COUNT = 3
OID_PATH_PAIR_LEN = 2
RAW_META_MIN_FIELDS = 5
BASELINE_SCHEMA_VERSION = 1

HEX_OID_RE = re.compile(r"^(?:[0-9a-f]{40}|[0-9a-f]{64})$")
SHA256_HEX_RE = re.compile(r"^[0-9a-f]{64}$")
RULE_ID_RE = re.compile(r"^[A-Z][A-Z0-9_]*$")
ISO_DATE_RE = re.compile(r"^\d{4}-\d{2}-\d{2}$")

_PEM_BEGIN = rb"-----BEGIN (?:RSA |EC |OPENSSH |DSA |PGP |ENCRYPTED )?PRIVATE KEY-----"
_PEM_END = rb"-----END (?:RSA |EC |OPENSSH |DSA |PGP |ENCRYPTED )?PRIVATE KEY-----"
_PEM_FULL_PATTERN = re.compile(
    _PEM_BEGIN
    + rb"(?:[\s\S]{0,"
    + str(MAX_PEM_BODY_BYTES).encode("ascii")
    + rb"}?"
    + _PEM_END
    + rb"|[\s\S]{0,"
    + str(MAX_PEM_BODY_BYTES).encode("ascii")
    + rb"})"
)

_PLACEHOLDER_PASSWORDS: frozenset[bytes] = frozenset(
    {
        b"pass",
        b"password",
        b"passwd",
        b"pwd",
        b"pw",
        b"secret",
        b"token",
        b"changeme",
        b"redacted",
        b"placeholder",
        b"example",
        b"dummy",
        b"fake",
        b"xxx",
        b"xxxx",
        b"none",
        b"null",
        b"your_password",
        b"your-password",
    }
)
_MASK_CHAR_RE = re.compile(rb"^[xX*._-]+$")
_TEMPLATE_PREFIXES: tuple[bytes, ...] = (b"<", b"${", b"{", b"[", b"%")

_URI_CANDIDATE_RE = re.compile(
    rb"(?:https?|ftp|postgres(?:ql)?|redis|rediss|mongodb(?:\+srv)?|mysql|mariadb|"
    rb"amqp|amqps|ldap|ldaps|ssh|git|ws|wss|sftp)://"
    rb"([^\s/'\"<>\\),;`]+)",
    re.IGNORECASE,
)

# Fast C-level substring prefilters checked before running regexes on large or binary blobs.
_FAST_TRIGGERS: tuple[bytes, ...] = (
    b"AIza",
    b"sk-",
    b"sk_live_",
    b"sk_test_",
    b"rk_live_",
    b"rk_test_",
    b"ghp_",
    b"gho_",
    b"ghu_",
    b"ghs_",
    b"ghr_",
    b"github_pat_",
    b"glpat-",
    b"AKIA",
    b"ASIA",
    b"xox",
    b"-----BEGIN ",
    b"kb_",
    b"dckr_pat_",
    b"squ_",
    b"://",
)

OVERSIZED_BLOB_RULE = "OVERSIZED_BLOB"


class SecretGateError(RuntimeError):
    """Fail-closed configuration, baseline, or git-transport error."""


@dataclass(frozen=True)
class SecretRule:
    """High-precision credential signature rule."""

    rule_id: str
    pattern: re.Pattern[bytes]
    triggers: tuple[bytes, ...]


SECRET_RULES: tuple[SecretRule, ...] = (
    SecretRule("GOOGLE_API_KEY", re.compile(rb"AIza[0-9A-Za-z_-]{35}"), (b"AIza",)),
    SecretRule(
        "OPENAI_API_KEY",
        re.compile(
            rb"sk-(?:proj|svcacct|admin|live|test)-[A-Za-z0-9_-]{16,}"
            rb"|sk-[A-Za-z0-9]{20,}T3BlbkFJ[A-Za-z0-9]{20,}"
        ),
        (b"sk-",),
    ),
    SecretRule(
        "ANTHROPIC_API_KEY",
        re.compile(rb"sk-ant-api[0-9]{2}-[A-Za-z0-9_-]{20,}"),
        (b"sk-ant-api",),
    ),
    SecretRule(
        "STRIPE_SECRET_KEY",
        re.compile(rb"(?:sk|rk)_(?:live|test)_[0-9A-Za-z]{24,}"),
        (b"sk_live_", b"sk_test_", b"rk_live_", b"rk_test_"),
    ),
    SecretRule(
        "GITHUB_TOKEN",
        re.compile(rb"(?:ghp|gho|ghu|ghs|ghr)_[A-Za-z0-9]{36}|github_pat_[A-Za-z0-9_]{22,}"),
        (b"ghp_", b"gho_", b"ghu_", b"ghs_", b"ghr_", b"github_pat_"),
    ),
    SecretRule("GITLAB_TOKEN", re.compile(rb"glpat-[A-Za-z0-9_-]{20,}"), (b"glpat-",)),
    SecretRule(
        "AWS_ACCESS_KEY",
        re.compile(rb"(?:AKIA|ASIA)[0-9A-Z]{16}"),
        (b"AKIA", b"ASIA"),
    ),
    SecretRule("SLACK_TOKEN", re.compile(rb"xox[baprs]-[0-9A-Za-z-]{10,}"), (b"xox",)),
    SecretRule("PRIVATE_KEY_BLOCK", _PEM_FULL_PATTERN, (b"-----BEGIN ",)),
    SecretRule(
        "KANBAN_INTERNAL_KEY",
        re.compile(rb"kb_(?:pat|eat|agt|runner|adm|doc|setup|del|rnr_enroll)_[A-Za-z0-9_-]{20,}"),
        (b"kb_",),
    ),
    SecretRule("DOCKER_PAT", re.compile(rb"dckr_pat_[A-Za-z0-9_-]{20,}"), (b"dckr_pat_",)),
    SecretRule("SONAR_TOKEN", re.compile(rb"squ_[A-Za-z0-9]{20,}"), (b"squ_",)),
    SecretRule("URI_CREDENTIALS", _URI_CANDIDATE_RE, (b"://",)),
)


@dataclass(frozen=True)
class SecretFinding:
    """A single unredacted match location (secret value is never printed raw)."""

    rule_id: str
    fingerprint: str
    masked_preview: str
    location: str
    commit: str = ""
    path: str = ""


@dataclass(frozen=True)
class BaselineEntry:
    """Scoped, expiring, reviewed baseline allowance entry."""

    rule_id: str
    sha256: str
    preview: str
    reason: str
    paths: frozenset[str]
    commits: frozenset[str]
    expires_at: date
    reviewer: str

    def allows(
        self,
        rule_id: str,
        sha256: str,
        *,
        commit: str,
        path: str,
        today: date,
    ) -> bool:
        """Return True iff this entry strictly covers the exact occurrence and is unexpired."""
        if self.rule_id != rule_id or self.sha256 != sha256:
            return False
        if today > self.expires_at:
            return False
        if not commit or not path:
            return False
        return path in self.paths and commit in self.commits


@dataclass(frozen=True)
class BaselineAllowlist:
    """Indexed collection of validated BaselineEntry records."""

    by_key: dict[tuple[str, str], tuple[BaselineEntry, ...]]

    @classmethod
    def empty(cls) -> BaselineAllowlist:
        """Return an empty allowlist with zero entries."""
        return cls(by_key={})

    @classmethod
    def from_entries(cls, entries: list[BaselineEntry]) -> BaselineAllowlist:
        """Index validated baseline entries by `(rule_id, sha256)`."""
        grouped: dict[tuple[str, str], list[BaselineEntry]] = defaultdict(list)
        for entry in entries:
            grouped[(entry.rule_id, entry.sha256)].append(entry)
        return cls(by_key={key: tuple(vals) for key, vals in grouped.items()})

    def allows(
        self,
        rule_id: str,
        sha256: str,
        *,
        commit: str,
        path: str,
        today: date | None = None,
    ) -> bool:
        """Check whether any unexpired baseline entry covers `(rule_id, sha256, commit, path)`."""
        candidates = self.by_key.get((rule_id, sha256))
        if not candidates:
            return False
        check_date = today if today is not None else datetime.now(tz=UTC).date()
        return any(
            entry.allows(rule_id, sha256, commit=commit, path=path, today=check_date)
            for entry in candidates
        )


def _git_bin() -> str:
    return shutil.which("git") or "/usr/bin/git"


def _git_cmd(*args: str) -> list[str]:
    return [_git_bin(), "-c", "core.hooksPath=/dev/null", "-c", "core.fsmonitor=false", *args]


def _git_env() -> dict[str, str]:
    env = dict(os.environ)
    env["GIT_NO_REPLACE_OBJECTS"] = "1"
    env["LC_ALL"] = "C"
    return env


def _normalize_repo_path(path: str) -> str:
    return path.replace("\\", "/").removeprefix("./")


def _validate_no_symlink_components(path: Path) -> None:
    """Reject any symlink along `path` or its parent directories via lstat."""
    candidate = path if path.is_absolute() else (Path.cwd() / path)
    parts = candidate.parts
    current = Path(parts[0])
    for segment in parts[1:]:
        if segment == "..":
            msg = f"Parent traversal '..' rejected in baseline path: {path}"
            raise SecretGateError(msg)
        if segment == ".":
            continue
        current = current / segment
        try:
            st = os.lstat(current)
        except FileNotFoundError:
            return
        if stat.S_ISLNK(st.st_mode):
            msg = f"Symlink component rejected in baseline path: {current}"
            raise SecretGateError(msg)


def _read_regular_file_nofollow(path: Path) -> bytes:
    """Open and read a regular file rejecting symlinks on the target and every parent."""
    _validate_no_symlink_components(path)
    flags = os.O_RDONLY | getattr(os, "O_NOFOLLOW", 0)
    try:
        fd = os.open(path, flags)
    except OSError as exc:
        msg = f"Unable to open baseline file safely ({path}): {exc}"
        raise SecretGateError(msg) from exc
    try:
        st = os.fstat(fd)
        if not stat.S_ISREG(st.st_mode):
            msg = f"Baseline path must be a regular file: {path}"
            raise SecretGateError(msg)
        chunks: list[bytes] = []
        while True:
            chunk = os.read(fd, 65_536)
            if not chunk:
                break
            chunks.append(chunk)
        return b"".join(chunks)
    finally:
        os.close(fd)


def fingerprint_secret(rule_id: str, raw_secret: bytes) -> str:
    """Compute a deterministic SHA-256 fingerprint without exposing the raw secret."""
    h = hashlib.sha256()
    h.update(rule_id.encode("utf-8"))
    h.update(b":")
    h.update(raw_secret)
    return h.hexdigest()


def mask_secret(raw_secret: bytes, *, rule_id: str = "") -> str:
    """Return a safe redacted preview (short prefix + length only)."""
    text = raw_secret.decode("utf-8", errors="replace")
    if rule_id == "URI_CREDENTIALS":
        scheme = text.split("://", 1)[0][:12]
        return f"{scheme}://...<len={len(text)}>"
    prefix = text[:6] if len(text) >= MIN_PREVIEW_LEN else text[:3]
    return f"{prefix}...<len={len(text)}>"


def _is_placeholder_uri_credentials(raw_match: bytes) -> bool:
    """Return True iff a matched URI authority uses placeholder/template credentials."""
    sep = raw_match.find(b"://")
    authority = raw_match[sep + 3 :] if sep >= 0 else b""
    at_idx = authority.rfind(b"@")
    userinfo = authority[:at_idx] if at_idx > 0 else b""
    host = authority[at_idx + 1 :] if at_idx > 0 else b""
    if not host or b":" not in userinfo:
        return True
    user, password = userinfo.split(b":", 1)
    if not user or not password:
        return True
    if user.startswith(_TEMPLATE_PREFIXES) or password.startswith(_TEMPLATE_PREFIXES):
        return True
    return password.lower() in _PLACEHOLDER_PASSWORDS or bool(_MASK_CHAR_RE.fullmatch(password))


def _scan_raw_matches(data: bytes) -> list[tuple[str, str, str]]:
    """Scan bytes without allowlist filtering, returning `(rule_id, sha256, masked_preview)`."""
    if not data or not any(tok in data for tok in _FAST_TRIGGERS):
        return []
    matches: list[tuple[str, str, str]] = []
    seen: set[tuple[str, str]] = set()
    for rule in SECRET_RULES:
        if not any(tok in data for tok in rule.triggers):
            continue
        for match in rule.pattern.finditer(data):
            raw = match.group(0)
            if rule.rule_id == "URI_CREDENTIALS" and _is_placeholder_uri_credentials(raw):
                continue
            fp = fingerprint_secret(rule.rule_id, raw)
            key = (rule.rule_id, fp)
            if key in seen:
                continue
            seen.add(key)
            matches.append((rule.rule_id, fp, mask_secret(raw, rule_id=rule.rule_id)))
    return matches


def scan_bytes(
    data: bytes,
    location: str,
    allowlist: BaselineAllowlist | set[str],
    *,
    commit: str = "",
    path: str = "",
) -> list[SecretFinding]:
    """Scan a byte payload and return findings not suppressed by `allowlist`."""
    raw_matches = _scan_raw_matches(data)
    findings: list[SecretFinding] = []
    norm_path = _normalize_repo_path(path) if path else ""
    for rule_id, fp, preview in raw_matches:
        if isinstance(allowlist, set):
            if fp in allowlist:
                continue
        elif allowlist.allows(rule_id, fp, commit=commit, path=norm_path):
            continue
        findings.append(
            SecretFinding(
                rule_id=rule_id,
                fingerprint=fp,
                masked_preview=preview,
                location=location,
                commit=commit,
                path=norm_path,
            )
        )
    return findings


def _parse_iso_date(raw: object, idx: int) -> date:
    if not isinstance(raw, str) or not ISO_DATE_RE.fullmatch(raw):
        msg = f"Baseline entry {idx}: expires_at must be ISO date YYYY-MM-DD"
        raise SecretGateError(msg)
    try:
        return date.fromisoformat(raw)
    except ValueError as exc:
        msg = f"Baseline entry {idx}: invalid expires_at date {raw!r}"
        raise SecretGateError(msg) from exc


def _parse_paths(raw: object, idx: int) -> frozenset[str]:
    if not isinstance(raw, list) or not raw:
        msg = f"Baseline entry {idx}: paths must be a non-empty list of repo-relative paths"
        raise SecretGateError(msg)
    paths: set[str] = set()
    for p in raw:
        if not isinstance(p, str) or not p.strip():
            msg = f"Baseline entry {idx}: paths must contain non-empty strings"
            raise SecretGateError(msg)
        norm = _normalize_repo_path(p)
        if norm.startswith("/") or ".." in norm.split("/") or "*" in norm or "?" in norm:
            msg = f"Baseline entry {idx}: invalid scoped path {p!r}"
            raise SecretGateError(msg)
        paths.add(norm)
    return frozenset(paths)


def _parse_commits(raw: object, idx: int) -> frozenset[str]:
    if not isinstance(raw, list) or not raw:
        msg = f"Baseline entry {idx}: commits must be a non-empty list of hex commit OIDs"
        raise SecretGateError(msg)
    commits: set[str] = set()
    for c in raw:
        if not isinstance(c, str) or not HEX_OID_RE.fullmatch(c):
            msg = f"Baseline entry {idx}: invalid commit OID {c!r}"
            raise SecretGateError(msg)
        commits.add(c)
    return frozenset(commits)


def _parse_baseline_entry(item: object, idx: int) -> BaselineEntry:
    if not isinstance(item, dict):
        msg = f"Baseline entry {idx} must be a JSON object"
        raise SecretGateError(msg)
    rule_id = item.get("rule_id")
    sha256 = item.get("sha256")
    preview = item.get("preview")
    reason = item.get("reason")
    reviewer = item.get("reviewer")

    if not isinstance(rule_id, str) or not RULE_ID_RE.fullmatch(rule_id):
        msg = f"Baseline entry {idx}: invalid rule_id {rule_id!r}"
        raise SecretGateError(msg)
    if not isinstance(sha256, str) or not SHA256_HEX_RE.fullmatch(sha256):
        msg = f"Baseline entry {idx}: sha256 must be a 64-character lowercase hex digest"
        raise SecretGateError(msg)
    if not isinstance(preview, str) or "...<len=" not in preview:
        msg = f"Baseline entry {idx}: preview must be redacted with '...<len='"
        raise SecretGateError(msg)
    if not isinstance(reason, str) or not reason.strip():
        msg = f"Baseline entry {idx}: reason must be a non-empty string"
        raise SecretGateError(msg)
    if not isinstance(reviewer, str) or not reviewer.strip():
        msg = f"Baseline entry {idx}: reviewer must be a non-empty string"
        raise SecretGateError(msg)

    return BaselineEntry(
        rule_id=rule_id,
        sha256=sha256,
        preview=preview,
        reason=reason,
        paths=_parse_paths(item.get("paths"), idx),
        commits=_parse_commits(item.get("commits"), idx),
        expires_at=_parse_iso_date(item.get("expires_at"), idx),
        reviewer=reviewer,
    )


def load_baseline(baseline_path: Path | None, *, required: bool = False) -> BaselineAllowlist:
    """Load and strictly validate scoped SHA-256 entries from `.secret-scan-baseline.json`."""
    if baseline_path is None:
        return BaselineAllowlist.empty()
    _validate_no_symlink_components(baseline_path)
    if not baseline_path.exists():
        if required:
            msg = f"Required baseline file does not exist: {baseline_path}"
            raise SecretGateError(msg)
        return BaselineAllowlist.empty()

    raw_bytes = _read_regular_file_nofollow(baseline_path)
    try:
        payload = json.loads(raw_bytes.decode("utf-8"))
    except (UnicodeDecodeError, json.JSONDecodeError) as exc:
        msg = f"Invalid baseline JSON ({baseline_path}): {exc}"
        raise SecretGateError(msg) from exc

    if not isinstance(payload, dict):
        msg = f"Baseline root must be a JSON object: {baseline_path}"
        raise SecretGateError(msg)

    schema_version = payload.get("schema_version")
    if type(schema_version) is not int or schema_version != BASELINE_SCHEMA_VERSION:
        msg = f"Unsupported baseline schema_version: {schema_version!r} (expected 1)"
        raise SecretGateError(msg)

    raw_entries = payload.get("fingerprints")
    if not isinstance(raw_entries, list):
        msg = "Baseline 'fingerprints' must be a list"
        raise SecretGateError(msg)

    entries = [_parse_baseline_entry(item, idx) for idx, item in enumerate(raw_entries)]
    return BaselineAllowlist.from_entries(entries)


def _run_git(args: list[str], cwd: Path) -> bytes:
    proc = subprocess.run(  # noqa: S603
        _git_cmd(*args),
        cwd=cwd,
        env=_git_env(),
        capture_output=True,
        check=False,
    )
    if proc.returncode != 0:
        err = proc.stderr.decode("utf-8", errors="replace").strip()
        msg = f"git {' '.join(args)} failed (exit {proc.returncode}): {err}"
        raise SecretGateError(msg)
    return proc.stdout


def _read_exact(stream: IO[bytes], length: int, context: str) -> bytes:
    """Read exactly `length` bytes from `stream`, failing closed on EOF/short read."""
    remaining = length
    chunks: list[bytes] = []
    while remaining > 0:
        chunk = stream.read(remaining)
        if not chunk:
            msg = f"Truncated git cat-file stream for {context} ({length - remaining}/{length})"
            raise SecretGateError(msg)
        chunks.append(chunk)
        remaining -= len(chunk)
    return b"".join(chunks)


def _scan_blob_stream(stream: IO[bytes], size: int, oid: str) -> list[tuple[str, str, str]]:
    """Stream a git blob in overlapping chunks so large blobs are never silently skipped."""
    if size > MAX_STREAM_BLOB_BYTES:
        # Drain the exact blob bytes so subsequent batch entries stay aligned.
        remaining = size
        while remaining > 0:
            to_read = min(remaining, STREAM_CHUNK_BYTES)
            _read_exact(stream, to_read, f"oversized blob {oid}")
            remaining -= to_read
        return [(OVERSIZED_BLOB_RULE, oid, f"size={size}...<len={size}>")]

    if size <= STREAM_CHUNK_BYTES:
        data = _read_exact(stream, size, oid)
        return _scan_raw_matches(data)

    # Chunk-stream with overlap so multi-line PEM blocks and tokens across boundaries are caught.
    matches: list[tuple[str, str, str]] = []
    seen: set[tuple[str, str]] = set()
    remaining = size
    tail = b""
    while remaining > 0:
        to_read = min(remaining, STREAM_CHUNK_BYTES)
        chunk = _read_exact(stream, to_read, oid)
        remaining -= to_read
        window = tail + chunk
        for item in _scan_raw_matches(window):
            key = (item[0], item[1])
            if key not in seen:
                seen.add(key)
                matches.append(item)
        tail = window[-STREAM_OVERLAP_BYTES:] if remaining > 0 else b""
    return matches


def _filter_blob_oids(oids: list[str], cwd: Path) -> list[str]:
    """Return OIDs that are git blobs via `cat-file --batch-check`, failing closed on errors."""
    if not oids:
        return []
    proc = subprocess.Popen(  # noqa: S603
        _git_cmd("cat-file", "--batch-check=%(objecttype) %(objectsize) %(objectname)"),
        cwd=cwd,
        env=_git_env(),
        stdin=subprocess.PIPE,
        stdout=subprocess.PIPE,
        stderr=subprocess.PIPE,
    )
    out_bytes, err_bytes = proc.communicate(("\n".join(oids) + "\n").encode("ascii"))
    if proc.returncode != 0:
        err = err_bytes.decode("utf-8", errors="replace").strip()
        msg = f"git cat-file --batch-check failed (exit {proc.returncode}): {err}"
        raise SecretGateError(msg)

    lines = out_bytes.decode("ascii", errors="replace").splitlines()
    if len(lines) != len(oids):
        msg = f"git cat-file --batch-check returned {len(lines)} lines for {len(oids)} OIDs"
        raise SecretGateError(msg)

    blob_oids: list[str] = []
    for line in lines:
        parts = line.split(" ")
        if len(parts) == BATCH_FIELD_COUNT and parts[0] == "blob":
            blob_oids.append(parts[2])
    return blob_oids


def _collect_commit_occurrences(rev_args: list[str], cwd: Path) -> dict[str, set[tuple[str, str]]]:
    """Collect exact `oid -> {(commit, path)}` occurrences via `git log --cc --raw`.

    Uses `--cc` (combined diff) so clean merges carrying untouched files from a parent do not
    spuriously invalidate commit-scoped baselines, while evil merges introducing new blobs or
    conflict resolutions are still recorded and evaluated.
    """
    raw_log = _run_git(
        [
            "log",
            "--root",
            "--cc",
            "--raw",
            "--no-abbrev",
            "--no-renames",
            "--format=%x1e%H",
            *rev_args,
        ],
        cwd=cwd,
    )
    oid_occs: dict[str, set[tuple[str, str]]] = defaultdict(set)
    current_commit = ""
    for line in raw_log.splitlines():
        if not line:
            continue
        if line.startswith(b"\x1e"):
            current_commit = line[1:].decode("ascii", errors="strict")
            continue
        if not line.startswith(b":") or not current_commit:
            continue
        meta, sep, path_bytes = line.partition(b"\t")
        if not sep:
            continue
        parts = meta.lstrip(b":").split()
        if len(parts) < RAW_META_MIN_FIELDS or (len(parts) - 3) % 2 != 0:
            continue
        status = parts[-1]
        if all(ch == ord("D") for ch in status):
            continue
        n_parents = (len(parts) - 3) // 2
        new_mode = parts[n_parents].decode("ascii", errors="replace")
        new_oid = parts[-2].decode("ascii", errors="replace")
        if new_mode in {"040000", "160000"} or new_oid in ZERO_OIDS:
            continue
        path = _normalize_repo_path(path_bytes.decode("utf-8", errors="replace"))
        oid_occs[new_oid].add((current_commit, path))
    return oid_occs


def _parse_rev_list_lines(rev_out: bytes) -> list[tuple[str, str]]:
    result: list[tuple[str, str]] = []
    for line in rev_out.decode("utf-8", errors="replace").splitlines():
        parts = line.split(" ", 1)
        path_hint = _normalize_repo_path(parts[1]) if len(parts) == OID_PATH_PAIR_LEN else ""
        result.append((parts[0], path_hint))
    return result


def _evaluate_blob_findings(
    expected_oid: str,
    raw_matches: list[tuple[str, str, str]],
    occurrences: set[tuple[str, str]],
    allowlist: BaselineAllowlist,
    today: date,
) -> list[SecretFinding]:
    """Filter raw blob matches against allowlist for every `(commit, path)` occurrence."""
    results: list[SecretFinding] = []
    for commit, path in sorted(occurrences):
        for rule_id, fp, preview in raw_matches:
            if allowlist.allows(rule_id, fp, commit=commit, path=path, today=today):
                continue
            loc = f"blob:{expected_oid[:12]} ({path}@{commit[:12] or 'uncommitted'})"
            results.append(
                SecretFinding(
                    rule_id=rule_id,
                    fingerprint=fp,
                    masked_preview=preview,
                    location=loc,
                    commit=commit,
                    path=path,
                )
            )
    return results


def _read_batch_blobs(
    stdout_pipe: IO[bytes],
    blob_oids: list[str],
    oid_occs: dict[str, set[tuple[str, str]]],
    allowlist: BaselineAllowlist,
) -> list[SecretFinding]:
    """Read and evaluate every expected blob from `git cat-file --batch` stdout."""
    findings: list[SecretFinding] = []
    today = datetime.now(tz=UTC).date()
    for expected_oid in blob_oids:
        header = stdout_pipe.readline()
        if not header:
            msg = f"Unexpected EOF from git cat-file --batch waiting for {expected_oid}"
            raise SecretGateError(msg)
        parts = header.decode("ascii", errors="replace").split()
        if len(parts) != BATCH_FIELD_COUNT or parts[0] != expected_oid or parts[1] != "blob":
            msg = f"Malformed git cat-file --batch header for {expected_oid}: {header!r}"
            raise SecretGateError(msg)
        raw_matches = _scan_blob_stream(stdout_pipe, int(parts[2]), expected_oid)
        if _read_exact(stdout_pipe, 1, f"trailer for {expected_oid}") != b"\n":
            msg = f"Missing newline trailer after blob {expected_oid}"
            raise SecretGateError(msg)
        if raw_matches:
            findings.extend(
                _evaluate_blob_findings(
                    expected_oid, raw_matches, oid_occs[expected_oid], allowlist, today
                )
            )
    return findings


def _scan_occurrences(
    oid_occs: dict[str, set[tuple[str, str]]],
    cwd: Path,
    allowlist: BaselineAllowlist,
) -> list[SecretFinding]:
    """Scan every unique blob once and evaluate allowlist against EVERY `(commit, path, oid)`."""
    if not oid_occs:
        return []
    blob_oids = _filter_blob_oids(sorted(oid_occs), cwd)
    if not blob_oids:
        return []

    batch_proc = subprocess.Popen(  # noqa: S603
        _git_cmd("cat-file", "--batch"),
        cwd=cwd,
        env=_git_env(),
        stdin=subprocess.PIPE,
        stdout=subprocess.PIPE,
        stderr=subprocess.PIPE,
    )
    stdin_pipe, stdout_pipe, stderr_pipe = batch_proc.stdin, batch_proc.stdout, batch_proc.stderr
    if stdin_pipe is None or stdout_pipe is None or stderr_pipe is None:
        msg = "Failed to open git cat-file --batch pipes"
        raise SecretGateError(msg)

    def _feed() -> None:
        try:
            stdin_pipe.write(("\n".join(blob_oids) + "\n").encode("ascii"))
        finally:
            stdin_pipe.close()

    feeder = threading.Thread(target=_feed, daemon=True)
    feeder.start()
    try:
        findings = _read_batch_blobs(stdout_pipe, blob_oids, oid_occs, allowlist)
        feeder.join()
        err_bytes = stderr_pipe.read()
        rc = batch_proc.wait()
    finally:
        stdout_pipe.close()
        stderr_pipe.close()
        if not stdin_pipe.closed:
            stdin_pipe.close()
        feeder.join(timeout=1.0)
        if batch_proc.poll() is None:
            batch_proc.kill()
            batch_proc.wait()
    if rc != 0:
        err = err_bytes.decode("utf-8", errors="replace").strip()
        msg = f"git cat-file --batch failed (exit {rc}): {err}"
        raise SecretGateError(msg)
    return findings


def _collect_all_history_occurrences(cwd: Path) -> dict[str, set[tuple[str, str]]]:
    oid_occs = _collect_commit_occurrences(["--all"], cwd=cwd)
    rev_out = _run_git(["rev-list", "--all", "--objects"], cwd=cwd)
    for oid, path_hint in _parse_rev_list_lines(rev_out):
        if oid not in oid_occs:
            oid_occs[oid].add(("", path_hint or oid[:12]))
    return oid_occs


def scan_full_history(cwd: Path, allowlist: BaselineAllowlist | set[str]) -> list[SecretFinding]:
    """Scan every unique blob reachable from all refs and evaluate every `(commit, path, oid)`."""
    if isinstance(allowlist, set):
        # Legacy test-caller compatibility wrapper (no path/commit scoping possible).
        return _scan_legacy_full_history(cwd, allowlist)
    oid_occs = _collect_all_history_occurrences(cwd)
    return _scan_occurrences(oid_occs, cwd=cwd, allowlist=allowlist)


def _scan_legacy_full_history(cwd: Path, allowlist: set[str]) -> list[SecretFinding]:
    oid_occs = _collect_all_history_occurrences(cwd)
    all_findings = _scan_occurrences(oid_occs, cwd=cwd, allowlist=BaselineAllowlist.empty())
    return [f for f in all_findings if f.fingerprint not in allowlist]


def scan_staged(cwd: Path, allowlist: BaselineAllowlist | set[str]) -> list[SecretFinding]:
    """Scan added content in the Git index (pre-commit check)."""
    diff_bytes = _run_git(
        [
            "diff",
            "--cached",
            "--no-color",
            "--no-textconv",
            "--no-ext-diff",
            "--text",
            "--unified=0",
        ],
        cwd=cwd,
    )
    findings: list[SecretFinding] = []
    current_file = "<staged>"
    hunk_lines: list[bytes] = []

    def _flush() -> None:
        if not hunk_lines:
            return
        payload = b"\n".join(hunk_lines)
        findings.extend(
            scan_bytes(
                payload,
                f"staged:{current_file}",
                allowlist,
                commit="",
                path=current_file,
            )
        )
        hunk_lines.clear()

    for raw_line in diff_bytes.splitlines():
        if raw_line.startswith(b"+++ b/"):
            _flush()
            current_file = _normalize_repo_path(raw_line[6:].decode("utf-8", errors="replace"))
            continue
        if raw_line.startswith(b"@@"):
            _flush()
            continue
        if raw_line.startswith(b"+") and not raw_line.startswith(b"+++"):
            hunk_lines.append(raw_line[1:])
    _flush()
    return findings


def _validate_pre_receive_line(raw: str) -> tuple[str, str, str]:
    parts = raw.strip().split()
    if len(parts) != PRE_RECEIVE_FIELD_COUNT:
        msg = f"Malformed pre-receive input line (expected 3 fields): {raw!r}"
        raise SecretGateError(msg)
    oldrev, newrev, refname = parts
    if not HEX_OID_RE.fullmatch(oldrev) or not HEX_OID_RE.fullmatch(newrev):
        msg = f"Invalid hex OID in pre-receive input: {oldrev!r} {newrev!r}"
        raise SecretGateError(msg)
    if len(oldrev) != len(newrev):
        msg = f"Mismatched OID lengths in pre-receive input: {len(oldrev)} vs {len(newrev)}"
        raise SecretGateError(msg)
    if not refname or refname.startswith("-") or "\x00" in refname:
        msg = f"Invalid refname in pre-receive input: {refname!r}"
        raise SecretGateError(msg)
    return oldrev, newrev, refname


def scan_pre_receive(
    cwd: Path,
    stdin_lines: list[str],
    allowlist: BaselineAllowlist | set[str],
) -> list[SecretFinding]:
    """Scan all new blobs introduced by a Git push (Forgejo pre-receive hook)."""
    oid_occs: dict[str, set[tuple[str, str]]] = defaultdict(set)
    for raw in stdin_lines:
        if not raw.strip():
            continue
        oldrev, newrev, _refname = _validate_pre_receive_line(raw)
        if newrev in ZERO_OIDS:
            continue  # branch/tag deletion
        if oldrev in ZERO_OIDS:
            log_args = [newrev, "--not", "--all", "--"]
            rev_args = ["rev-list", "--objects", newrev, "--not", "--all", "--"]
        else:
            log_args = [f"{oldrev}..{newrev}", "--"]
            rev_args = ["rev-list", "--objects", f"{oldrev}..{newrev}", "--"]
        for oid, occs in _collect_commit_occurrences(log_args, cwd=cwd).items():
            oid_occs[oid].update(occs)
        for oid, path_hint in _parse_rev_list_lines(_run_git(rev_args, cwd=cwd)):
            if oid not in oid_occs:
                oid_occs[oid].add(("", path_hint or oid[:12]))

    if isinstance(allowlist, set):
        all_findings = _scan_occurrences(oid_occs, cwd=cwd, allowlist=BaselineAllowlist.empty())
        return [f for f in all_findings if f.fingerprint not in allowlist]
    return _scan_occurrences(oid_occs, cwd=cwd, allowlist=allowlist)


def _existing_baseline_has_reviewed_entries(baseline_path: Path) -> bool:
    if not baseline_path.exists():
        return False
    raw_bytes = _read_regular_file_nofollow(baseline_path)
    try:
        payload = json.loads(raw_bytes.decode("utf-8"))
    except (UnicodeDecodeError, json.JSONDecodeError):
        return True
    entries = payload.get("fingerprints") if isinstance(payload, dict) else None
    if not isinstance(entries, list):
        return True
    return any(isinstance(e, dict) and bool(e.get("reviewer")) for e in entries)


def write_baseline(
    cwd: Path,
    baseline_path: Path,
    *,
    reviewer: str = "unreviewed-operator",
    expires_at: str = DEFAULT_EXPIRY_DATE,
) -> int:
    """Generate a scoped `.secret-scan-baseline.json`, refusing to overwrite reviewed entries."""
    _validate_no_symlink_components(baseline_path)
    if _existing_baseline_has_reviewed_entries(baseline_path):
        msg = (
            f"Refusing to silently overwrite reviewed baseline entries in {baseline_path}. "
            "Review and merge new scoped entries manually."
        )
        raise SecretGateError(msg)

    _parse_iso_date(expires_at, 0)
    findings = scan_full_history(cwd=cwd, allowlist=BaselineAllowlist.empty())
    grouped: dict[tuple[str, str], dict[str, Any]] = {}
    for f in findings:
        key = (f.rule_id, f.fingerprint)
        entry = grouped.setdefault(
            key,
            {
                "rule_id": f.rule_id,
                "sha256": f.fingerprint,
                "preview": f.masked_preview,
                "reason": "verified synthetic historical test fixture",
                "paths": set(),
                "commits": set(),
                "expires_at": expires_at,
                "reviewer": reviewer,
            },
        )
        if f.path:
            entry["paths"].add(f.path)
        if f.commit:
            entry["commits"].add(f.commit)

    ordered: list[dict[str, Any]] = []
    for key in sorted(grouped):
        item = grouped[key]
        item["paths"] = sorted(item["paths"])
        item["commits"] = sorted(item["commits"])
        ordered.append(item)

    doc = {
        "schema_version": BASELINE_SCHEMA_VERSION,
        "policy": (
            "Path-, commit-, and expiry-scoped SHA-256 fingerprints of verified-synthetic "
            "historical test fixtures only. Never add real credentials here; purge real "
            "credentials with git filter-repo and rotate immediately."
        ),
        "fingerprints": ordered,
    }
    flags = os.O_WRONLY | os.O_CREAT | os.O_TRUNC | getattr(os, "O_NOFOLLOW", 0)
    fd = os.open(baseline_path, flags, 0o644)
    try:
        os.write(fd, (json.dumps(doc, indent=2) + "\n").encode("utf-8"))
    finally:
        os.close(fd)
    return len(ordered)


def main(argv: list[str] | None = None) -> int:
    """CLI entrypoint."""
    parser = argparse.ArgumentParser(description="Git secret-history and check-in gate.")
    mode = parser.add_mutually_exclusive_group(required=True)
    mode.add_argument("--staged", action="store_true", help="Scan staged index changes.")
    mode.add_argument(
        "--full-history",
        action="store_true",
        help="Scan every unique blob across all refs in git history.",
    )
    mode.add_argument(
        "--pre-receive",
        action="store_true",
        help="Scan incoming commits from Git pre-receive hook stdin.",
    )
    mode.add_argument(
        "--write-baseline",
        action="store_true",
        help="Write SHA-256 baseline file for verified-synthetic historical matches.",
    )
    parser.add_argument(
        "--repo",
        type=Path,
        default=Path.cwd(),
        help="Repository working directory (or bare git dir for --pre-receive).",
    )
    parser.add_argument(
        "--baseline",
        type=Path,
        default=None,
        help="Path to baseline JSON file (defaults to <repo>/.secret-scan-baseline.json).",
    )
    args = parser.parse_args(argv)

    repo_dir: Path = args.repo.resolve()
    explicit_baseline = args.baseline is not None
    baseline_path: Path = (
        args.baseline if args.baseline is not None else (repo_dir / DEFAULT_BASELINE_NAME)
    )

    try:
        if args.write_baseline:
            count = write_baseline(repo_dir, baseline_path)
            sys.stdout.write(f"Wrote {count} SHA-256 fingerprints to {baseline_path}\n")
            return 0

        allowlist = load_baseline(baseline_path, required=explicit_baseline)

        if args.staged:
            findings = scan_staged(repo_dir, allowlist)
            label = "staged diff"
        elif args.full_history:
            findings = scan_full_history(repo_dir, allowlist)
            label = "full git history"
        else:
            findings = scan_pre_receive(repo_dir, sys.stdin.read().splitlines(), allowlist)
            label = "pre-receive push"
    except SecretGateError as exc:
        sys.stderr.write(f"SECRET GATE ERROR: {exc}\n")
        return 2

    if findings:
        seen: set[tuple[str, str, str]] = set()
        sys.stderr.write(f"SECRET GATE BLOCKED ({label}): un-allowlisted credential(s) detected!\n")
        for f in findings:
            key = (f.rule_id, f.fingerprint, f.path)
            if key in seen:
                continue
            seen.add(key)
            sys.stderr.write(
                f"  - [{f.rule_id}] {f.masked_preview} "
                f"sha256={f.fingerprint[:16]} at {f.location}\n"
            )
        sys.stderr.write(
            "Remediation: remove the secret from all commits (git filter-repo if committed) "
            "and rotate the credential immediately. For unit tests, construct synthetic tokens "
            'via string concatenation (e.g. "AIza" + "Sy...").\n'
        )
        return 1

    sys.stdout.write(f"SECRET GATE PASSED ({label}): 0 un-allowlisted secrets detected.\n")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
