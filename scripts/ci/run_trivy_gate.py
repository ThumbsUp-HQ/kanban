# Copyright 2026 Kanban Platform Contributors
# Apache-2.0 License. See LICENSE for details.
"""Forgejo Trivy lockfile and container vulnerability gate with OpenVEX validation."""

from __future__ import annotations

import argparse
import contextlib
import errno
import fcntl
import json
import os
import re
import shutil
import socket
import stat
import subprocess
import sys
import tempfile
import time
from dataclasses import dataclass, replace
from datetime import UTC, datetime
from pathlib import Path
from typing import TYPE_CHECKING, Any, Final, Protocol, cast

if TYPE_CHECKING:
    from collections.abc import Iterator, Mapping, Sequence

TRIVY_IMAGE: Final[str] = (
    "ghcr.io/aquasecurity/trivy@sha256:"
    "6c905f47039ccead7e05e9c452b9a880e02d5a410d7eb6b70fa71fd9f7f54a36"
)
LOCK_IMAGE: Final[str] = (
    "python:3.12-slim-bookworm@sha256:"
    "935c3c5b12357a7e10caa9c1e6ca5692344d97cf229832ef584be2cec9fc03df"
)
TRIVY_CACHE_VOLUME: Final[str] = "kanban-ci-trivy-cache"
TRIVY_LOCK_VOLUME: Final[str] = "kanban-ci-locks"
TRIVY_LOCK_DIR: Final[Path] = Path("/locks")
TRIVY_LOCK_FILENAME: Final[str] = "trivy-db.lock"
DOCKERENV_PATH: Path = Path("/.dockerenv")
DEFAULT_LOCK_TIMEOUT_SECONDS: Final[int] = 600
MAX_GATE_FILE_BYTES: Final[int] = 16 * 1024 * 1024
_O_NOFOLLOW: Final[int] = getattr(os, "O_NOFOLLOW", 0)

OPENVEX_CONTEXT: Final[str] = "https://openvex.dev/ns/v0.2.0"
OPENVEX_STATUSES: Final[frozenset[str]] = frozenset(
    {"not_affected", "affected", "fixed", "under_investigation"}
)
OPENVEX_JUSTIFICATIONS: Final[frozenset[str]] = frozenset(
    {
        "component_not_present",
        "vulnerable_code_not_present",
        "vulnerable_code_not_in_execute_path",
        "vulnerable_code_cannot_be_controlled_by_adversary",
        "inline_mitigations_already_exist",
    }
)

DEFAULT_OPENVEX_REL: Final[Path] = Path("security/openvex.json")
DEFAULT_LOCKFILES: Final[tuple[str, ...]] = ("uv.lock", "pnpm-lock.yaml")
CONTAINER_WORKSPACE_DIR: Final[str] = "/workspace"
CONTAINER_IMAGE_INPUT_DIR: Final[str] = "/scan-input"
CONTAINER_OPENVEX_PATH: Final[str] = "/workspace/security/openvex.json"
CONTAINER_TRIVY_CACHE_DIR: Final[str] = "/root/.cache/trivy"
HARDENED_CONTAINER_FLAGS: Final[tuple[str, ...]] = (
    "--cap-drop=ALL",
    "--security-opt=no-new-privileges:true",
    "--pids-limit=512",
    "--read-only",
    "--tmpfs",
    "/tmp:rw,noexec,nosuid,nodev",  # noqa: S108
)

_SHA256_PINNED_IMAGE_RE: Final[re.Pattern[str]] = re.compile(
    r"^ghcr\.io/aquasecurity/trivy@sha256:[0-9a-f]{64}$"
)
_SAFE_IMAGE_REF_RE: Final[re.Pattern[str]] = re.compile(
    r"^[A-Za-z0-9](?:[A-Za-z0-9._:/@-]{0,253}[A-Za-z0-9])?$"
)
_SAFE_LOCKFILE_REL_RE: Final[re.Pattern[str]] = re.compile(
    r"^[A-Za-z0-9](?:[A-Za-z0-9._/-]{0,253}[A-Za-z0-9])?$"
)
_SAFE_VULN_ID_RE: Final[re.Pattern[str]] = re.compile(r"^[A-Za-z0-9][A-Za-z0-9._-]{2,127}$")
_VERSIONED_PURL_RE: Final[re.Pattern[str]] = re.compile(
    r"^pkg:[a-z0-9.+-]+/[^@#?\s*]+@[^@#?\s*]+(?:[?#]\S*)?$"
)
_BASE_SHA_RE: Final[re.Pattern[str]] = re.compile(r"^[0-9a-f]{40}$")


class SubprocessRunner(Protocol):
    """Protocol for subprocess execution (injectable for unit tests)."""

    def __call__(
        self,
        cmd: Sequence[str],
        *,
        cwd: Path,
        env: Mapping[str, str],
        check: bool = False,
    ) -> subprocess.CompletedProcess[Any]:
        """Execute a command and return a CompletedProcess."""


class TrivyGateError(RuntimeError):
    """Raised when Trivy gate configuration, sandbox isolation, or execution fails."""


class OpenVexValidationError(ValueError):
    """Raised when an OpenVEX v0.2.0 document fails strict schema validation."""


@dataclass(frozen=True, slots=True)
class TrivyGateConfig:
    """Validated runtime configuration for a Trivy gate run."""

    repo_root: Path
    openvex_path: Path
    trivy_image: str
    sandbox_mode: str
    lockfiles: tuple[str, ...]
    images: tuple[str, ...]
    lock_dir: Path | None = None
    lock_timeout_seconds: int = DEFAULT_LOCK_TIMEOUT_SECONDS
    use_volumes_from: bool | None = None


@dataclass(frozen=True, slots=True)
class TrivyScanContext:
    """Shared Docker mount and Trivy flag context for fs and image scans."""

    repo_root: Path
    trivy_image: str
    cache_source: str
    openvex_container_path: str = CONTAINER_OPENVEX_PATH
    skip_db_update: bool = False
    use_volumes_from: bool = False
    container_workspace_dir: str = CONTAINER_WORKSPACE_DIR
    ephemeral_cache: bool = False


def _default_runner(
    cmd: Sequence[str],
    *,
    cwd: Path,
    env: Mapping[str, str],
    check: bool = False,
) -> subprocess.CompletedProcess[Any]:
    return subprocess.run(  # noqa: S603
        list(cmd),
        cwd=cwd,
        env=dict(env),
        check=check,
    )


def is_ci_environment(env: Mapping[str, str]) -> bool:
    """Return True when running inside CI (CI=true or GITHUB_ACTIONS=true)."""
    return (
        env.get("CI", "").strip().lower() == "true"
        or env.get("GITHUB_ACTIONS", "").strip().lower() == "true"
    )


def _walk_no_symlinks(
    start: Path,
    parts: tuple[str, ...],
    *,
    label: str,
    full_path: Path,
) -> None:
    current = start
    for part in parts:
        current = current / part
        try:
            st = os.lstat(current)
        except OSError as exc:
            msg = f"{label} not found: {full_path}"
            raise FileNotFoundError(msg) from exc
        if stat.S_ISLNK(st.st_mode):
            msg = f"{label} contains forbidden symlink segment: {current}"
            raise ValueError(msg)


def norm_abs_path(path: Path) -> Path:
    """Return a normalized absolute Path without resolving symlinks."""
    abs_p = path.absolute()
    anchor = abs_p.anchor
    raw_parts = abs_p.parts[1:] if anchor else abs_p.parts
    clean_parts: list[str] = []
    for part in raw_parts:
        if part in {"", "."}:
            continue
        if part == "..":
            if clean_parts:
                clean_parts.pop()
            continue
        clean_parts.append(part)
    return Path(anchor, *clean_parts)


def _assert_no_symlinks(
    path: Path,
    *,
    repo_root: Path | None,
    label: str,
) -> Path:
    abs_target = norm_abs_path(path)
    if repo_root is not None:
        abs_root = norm_abs_path(repo_root)
        if not abs_target.is_relative_to(abs_root):
            msg = f"{label} {path} must live inside repository root {repo_root}."
            raise ValueError(msg)
        rel_parts = abs_target.relative_to(abs_root).parts
        _walk_no_symlinks(abs_root, rel_parts, label=label, full_path=path)
        real_root = abs_root.resolve()
        real_target = abs_target.resolve()
        if not real_target.is_relative_to(real_root):
            msg = f"{label} {path} must live inside repository root {repo_root}."
            raise ValueError(msg)
    else:
        anchor = Path(abs_target.anchor)
        rel_parts = abs_target.relative_to(anchor).parts
        _walk_no_symlinks(anchor, rel_parts, label=label, full_path=path)
    return abs_target


def read_file_no_symlinks(
    path: Path,
    *,
    repo_root: Path | None = None,
    label: str = "file",
    max_bytes: int = MAX_GATE_FILE_BYTES,
) -> bytes:
    """Read a regular file without traversing symlinks, using O_NOFOLLOW and bounded size."""
    abs_target = _assert_no_symlinks(path, repo_root=repo_root, label=label)
    flags = os.O_RDONLY | _O_NOFOLLOW
    try:
        fd = os.open(abs_target, flags)
    except OSError as exc:
        if exc.errno == errno.ELOOP:
            msg = f"{label} contains forbidden symlink: {path}"
            raise ValueError(msg) from exc
        if exc.errno == errno.ENOENT:
            msg = f"{label} not found: {path}"
            raise FileNotFoundError(msg) from exc
        raise
    try:
        st = os.fstat(fd)
        if not stat.S_ISREG(st.st_mode):
            msg = f"{label} is not a regular file: {path}"
            raise ValueError(msg)
        if st.st_size > max_bytes:
            msg = f"{label} exceeds maximum allowed size ({max_bytes} bytes): {path}"
            raise ValueError(msg)
        chunks: list[bytes] = []
        total = 0
        while True:
            chunk = os.read(fd, 65536)
            if not chunk:
                break
            total += len(chunk)
            if total > max_bytes:
                msg = f"{label} exceeds maximum allowed size ({max_bytes} bytes): {path}"
                raise ValueError(msg)
            chunks.append(chunk)
        return b"".join(chunks)
    finally:
        os.close(fd)


def _parse_iso8601_timestamp(value: object, *, field: str) -> datetime:
    if not isinstance(value, str) or not value.strip():
        msg = f"OpenVEX {field} must be a non-empty RFC 3339 / ISO-8601 timestamp string."
        raise OpenVexValidationError(msg)
    normalized = value.strip()
    try:
        parsed = datetime.fromisoformat(normalized)
    except ValueError as exc:
        msg = f"OpenVEX {field} is not a valid ISO-8601 timestamp: {normalized!r}"
        raise OpenVexValidationError(msg) from exc
    if parsed.tzinfo is None:
        msg = f"OpenVEX {field} must include an explicit UTC or timezone offset: {normalized!r}"
        raise OpenVexValidationError(msg)
    return parsed


def _validate_future_expiration(value: object, *, field: str, now: datetime) -> None:
    parsed = _parse_iso8601_timestamp(value, field=field)
    if parsed <= now:
        msg = f"OpenVEX {field} has expired: {parsed.isoformat()} (now={now.isoformat()})."
        raise OpenVexValidationError(msg)


def _validate_vuln_identifier(value: object, *, field: str) -> None:
    if not isinstance(value, str) or not value.strip():
        msg = f"OpenVEX {field} must be a non-empty string."
        raise OpenVexValidationError(msg)
    cleaned = value.strip()
    if not _SAFE_VULN_ID_RE.fullmatch(cleaned):
        msg = f"OpenVEX {field} must be an exact non-wildcard identifier; got {value!r}."
        raise OpenVexValidationError(msg)


def _validate_openvex_product(product: object, *, stmt_idx: int, prod_idx: int) -> None:
    if not isinstance(product, dict):
        msg = f"OpenVEX statement[{stmt_idx}].products[{prod_idx}] must be a JSON object."
        raise OpenVexValidationError(msg)
    prod_id = product.get("@id")
    identifiers = product.get("identifiers")
    purl = identifiers.get("purl") if isinstance(identifiers, dict) else None
    if not isinstance(prod_id, str) or not prod_id.strip():
        msg = f"OpenVEX statement[{stmt_idx}].products[{prod_idx}] must declare non-empty '@id'."
        raise OpenVexValidationError(msg)
    if not isinstance(purl, str) or not purl.strip():
        msg = (
            f"OpenVEX statement[{stmt_idx}].products[{prod_idx}] must declare "
            "non-empty 'identifiers.purl'."
        )
        raise OpenVexValidationError(msg)
    prod_id_clean = prod_id.strip()
    purl_clean = purl.strip()
    if prod_id_clean != purl_clean:
        msg = (
            f"OpenVEX statement[{stmt_idx}].products[{prod_idx}] '@id' ({prod_id_clean!r}) "
            f"must equal 'identifiers.purl' ({purl_clean!r})."
        )
        raise OpenVexValidationError(msg)
    if not _VERSIONED_PURL_RE.fullmatch(purl_clean):
        msg = (
            f"OpenVEX statement[{stmt_idx}].products[{prod_idx}] must use a version-pinned "
            f"non-wildcard purl (pkg:<type>/<name>@<version>); got {purl_clean!r}."
        )
        raise OpenVexValidationError(msg)


def _validate_openvex_vulnerability(vuln: object, *, index: int) -> None:
    if not isinstance(vuln, dict):
        msg = f"OpenVEX statement[{index}].vulnerability.name must be a non-empty string."
        raise OpenVexValidationError(msg)
    _validate_vuln_identifier(
        vuln.get("name"),
        field=f"statement[{index}].vulnerability.name",
    )
    if "aliases" not in vuln:
        return
    aliases = vuln["aliases"]
    if not isinstance(aliases, list):
        msg = f"OpenVEX statement[{index}].vulnerability.aliases must be a JSON array."
        raise OpenVexValidationError(msg)
    for alias_idx, alias in enumerate(aliases):
        _validate_vuln_identifier(
            alias,
            field=f"statement[{index}].vulnerability.aliases[{alias_idx}]",
        )


def _validate_not_affected_fields(
    statement: Mapping[str, Any],
    *,
    index: int,
    now: datetime,
) -> None:
    _parse_iso8601_timestamp(
        statement.get("timestamp"),
        field=f"statement[{index}].timestamp",
    )
    _validate_future_expiration(
        statement.get("expiration"),
        field=f"statement[{index}].expiration",
        now=now,
    )
    justification = statement.get("justification")
    if not isinstance(justification, str) or justification not in OPENVEX_JUSTIFICATIONS:
        allowed_j = ", ".join(sorted(OPENVEX_JUSTIFICATIONS))
        msg = (
            f"OpenVEX statement[{index}] with status 'not_affected' must declare a valid "
            f"justification ({allowed_j}); got {justification!r}."
        )
        raise OpenVexValidationError(msg)

    impact_statement = statement.get("impact_statement")
    if not isinstance(impact_statement, str) or not impact_statement.strip():
        msg = (
            f"OpenVEX statement[{index}] with status 'not_affected' must include a "
            "non-empty 'impact_statement'."
        )
        raise OpenVexValidationError(msg)


def _validate_openvex_statement(statement: object, *, index: int, now: datetime) -> None:
    if not isinstance(statement, dict):
        msg = f"OpenVEX statement[{index}] must be a JSON object."
        raise OpenVexValidationError(msg)

    _validate_openvex_vulnerability(statement.get("vulnerability"), index=index)

    products = statement.get("products")
    if not isinstance(products, list) or not products:
        msg = f"OpenVEX statement[{index}].products must be a non-empty array."
        raise OpenVexValidationError(msg)
    for prod_idx, product in enumerate(products):
        _validate_openvex_product(product, stmt_idx=index, prod_idx=prod_idx)

    status = statement.get("status")
    if not isinstance(status, str) or status not in OPENVEX_STATUSES:
        allowed = ", ".join(sorted(OPENVEX_STATUSES))
        msg = f"OpenVEX statement[{index}].status must be one of ({allowed}); got {status!r}."
        raise OpenVexValidationError(msg)

    if status == "not_affected":
        _validate_not_affected_fields(statement, index=index, now=now)
        return
    if "timestamp" in statement:
        _parse_iso8601_timestamp(
            statement.get("timestamp"),
            field=f"statement[{index}].timestamp",
        )
    if "expiration" in statement:
        _validate_future_expiration(
            statement.get("expiration"),
            field=f"statement[{index}].expiration",
            now=now,
        )


def _validate_openvex_optional_header(data: Mapping[str, Any], *, now: datetime) -> None:
    if "@id" in data:
        doc_id = data["@id"]
        if not isinstance(doc_id, str) or not doc_id.strip():
            msg = "OpenVEX '@id' must be a non-empty string when present."
            raise OpenVexValidationError(msg)
    if "timestamp" in data:
        _parse_iso8601_timestamp(data["timestamp"], field="timestamp")
    if "expiration" in data:
        _validate_future_expiration(data["expiration"], field="expiration", now=now)


def validate_openvex_document(
    data: object,
    *,
    now: datetime | None = None,
) -> dict[str, Any]:
    """Validate an in-memory OpenVEX v0.2.0 JSON-LD document fail-closed."""
    ref_now = datetime.now(UTC) if now is None else now
    if not isinstance(data, dict):
        msg = "OpenVEX document root must be a JSON object."
        raise OpenVexValidationError(msg)

    context = data.get("@context")
    if context != OPENVEX_CONTEXT:
        msg = f"OpenVEX '@context' must equal {OPENVEX_CONTEXT!r}; got {context!r}."
        raise OpenVexValidationError(msg)

    author = data.get("author")
    if not isinstance(author, str) or not author.strip():
        msg = "OpenVEX 'author' must be a non-empty string."
        raise OpenVexValidationError(msg)

    version = data.get("version")
    if isinstance(version, bool) or not isinstance(version, int) or version < 1:
        msg = f"OpenVEX 'version' must be a positive integer >= 1; got {version!r}."
        raise OpenVexValidationError(msg)

    _validate_openvex_optional_header(data, now=ref_now)

    statements = data.get("statements")
    if not isinstance(statements, list):
        msg = "OpenVEX 'statements' must be a JSON array."
        raise OpenVexValidationError(msg)

    for idx, statement in enumerate(statements):
        _validate_openvex_statement(statement, index=idx, now=ref_now)

    return cast("dict[str, Any]", data)


def validate_openvex_file(
    path: Path,
    *,
    repo_root: Path | None = None,
    now: datetime | None = None,
) -> dict[str, Any]:
    """Read (rejecting symlinks) and strictly validate an OpenVEX v0.2.0 JSON-LD file."""
    try:
        raw_bytes = read_file_no_symlinks(path, repo_root=repo_root, label="OpenVEX document")
        parsed = json.loads(raw_bytes.decode("utf-8"))
    except FileNotFoundError as exc:
        msg = f"OpenVEX document not found: {path}"
        raise OpenVexValidationError(msg) from exc
    except (OSError, UnicodeDecodeError, json.JSONDecodeError, ValueError) as exc:
        msg = f"Failed to parse OpenVEX JSON document {path}: {exc}"
        raise OpenVexValidationError(msg) from exc
    return validate_openvex_document(parsed, now=now)


def load_trusted_pr_openvex_bytes(
    *,
    repo_root: Path,
    env: Mapping[str, str],
) -> bytes | None:
    """Load security/openvex.json from PR_BASE_SHA via git show when running a PR event."""
    if env.get("GITHUB_EVENT_NAME", "").strip() != "pull_request":
        return None
    base_sha = env.get("PR_BASE_SHA", "").strip()
    if not base_sha:
        return None
    if not _BASE_SHA_RE.fullmatch(base_sha):
        msg = f"Invalid PR_BASE_SHA for trusted OpenVEX load: {base_sha!r}"
        raise TrivyGateError(msg)
    git_bin = shutil.which("git")
    if git_bin is None:
        msg = "git executable is required to load OpenVEX from PR_BASE_SHA."
        raise TrivyGateError(msg)
    proc = subprocess.run(  # noqa: S603
        [git_bin, "show", f"{base_sha}:security/openvex.json"],
        cwd=repo_root,
        capture_output=True,
        timeout=30,
        check=False,
    )
    if proc.returncode != 0:
        msg = f"Failed to load security/openvex.json from PR_BASE_SHA {base_sha}."
        raise TrivyGateError(msg)
    return proc.stdout


@contextlib.contextmanager
def _materialize_trusted_openvex(repo_root: Path, raw_bytes: bytes) -> Iterator[Path]:
    ephemeral_parent = norm_abs_path(repo_root) / ".ci-tmp"
    ephemeral_parent.mkdir(parents=True, exist_ok=True)
    tmp_dir = Path(tempfile.mkdtemp(prefix="trusted-vex-", dir=ephemeral_parent))
    tmp_dir.chmod(0o700)
    vex_path = tmp_dir / "openvex.json"
    fd = os.open(vex_path, os.O_WRONLY | os.O_CREAT | os.O_EXCL | _O_NOFOLLOW, 0o600)
    try:
        os.fchmod(fd, 0o600)
        view = memoryview(raw_bytes)
        written = 0
        while written < len(view):
            written += os.write(fd, view[written:])
    finally:
        os.close(fd)
    try:
        yield vex_path
    finally:
        shutil.rmtree(tmp_dir, ignore_errors=True)
        with contextlib.suppress(OSError):
            ephemeral_parent.rmdir()


def validate_pinned_trivy_image(
    image: str,
    *,
    env: Mapping[str, str] | None = None,
) -> str:
    """Verify Trivy image is pinned to ghcr.io/aquasecurity/trivy@sha256:<64-hex>."""
    normalized = image.strip()
    if not _SHA256_PINNED_IMAGE_RE.fullmatch(normalized):
        msg = (
            "Trivy image must be SHA256-pinned "
            f"(ghcr.io/aquasecurity/trivy@sha256:<64-hex>); got {image!r}"
        )
        raise TrivyGateError(msg)
    if env is not None and is_ci_environment(env) and normalized != TRIVY_IMAGE:
        msg = "Overriding --trivy-image is forbidden in CI."
        raise TrivyGateError(msg)
    return normalized


def validate_target_image_ref(image: str) -> str:
    """Verify a built container image reference is non-empty and safe for argv passing."""
    normalized = image.strip()
    if not _SAFE_IMAGE_REF_RE.fullmatch(normalized) or ".." in normalized:
        msg = f"Invalid container image reference: {image!r}"
        raise TrivyGateError(msg)
    return normalized


def validate_lockfile_rel(rel_path: str, *, repo_root: Path) -> str:
    """Validate a relative lockfile path stays inside repo_root without symlinks."""
    normalized = rel_path.strip()
    if (
        not _SAFE_LOCKFILE_REL_RE.fullmatch(normalized)
        or normalized.startswith("/")
        or ".." in Path(normalized).parts
    ):
        msg = f"Unsafe lockfile relative path: {rel_path!r}"
        raise TrivyGateError(msg)
    abs_root = norm_abs_path(repo_root)
    candidate = abs_root / normalized
    try:
        abs_target = _assert_no_symlinks(candidate, repo_root=abs_root, label="Lockfile")
        fd = os.open(abs_target, os.O_RDONLY | _O_NOFOLLOW)
        try:
            if not stat.S_ISREG(os.fstat(fd).st_mode):
                msg = f"Lockfile is not a regular file: {normalized}"
                raise TrivyGateError(msg)
        finally:
            os.close(fd)
    except (FileNotFoundError, OSError, ValueError) as exc:
        msg = f"Lockfile not found inside repository root: {normalized}"
        raise TrivyGateError(msg) from exc
    return normalized


def resolve_sandbox_mode(env: Mapping[str, str]) -> str:
    """Determine cache isolation mode from CI_RUNNER_SANDBOX_MODE fail-closed."""
    mode = env.get("CI_RUNNER_SANDBOX_MODE", "").strip()
    event_name = env.get("GITHUB_EVENT_NAME", "").strip()
    if mode == "trusted-push":
        if event_name == "pull_request":
            msg = "Refusing trusted-push Trivy cache mode during a pull_request event."
            raise TrivyGateError(msg)
        return "trusted-push"
    if mode in {"", "ephemeral-pr"}:
        return "ephemeral-pr"
    msg = f"Unsupported CI_RUNNER_SANDBOX_MODE value: {mode!r}"
    raise TrivyGateError(msg)


def _should_use_volumes_from(
    env: Mapping[str, str],
    *,
    override: bool | None = None,
    sandbox_mode: str = "ephemeral-pr",
) -> bool:
    if sandbox_mode != "trusted-push":
        return False
    if override is not None:
        return override
    return DOCKERENV_PATH.is_file() and env.get("CI", "").strip() == "true"


def _container_openvex_flag(
    repo_root: Path,
    openvex_path: Path,
    *,
    workspace_dir: str = CONTAINER_WORKSPACE_DIR,
) -> str:
    try:
        abs_target = _assert_no_symlinks(openvex_path, repo_root=repo_root, label="OpenVEX path")
    except (FileNotFoundError, ValueError) as exc:
        msg = f"OpenVEX path {openvex_path} must live inside repo_root {repo_root}."
        raise TrivyGateError(msg) from exc
    abs_root = norm_abs_path(repo_root)
    rel_vex = abs_target.relative_to(abs_root).as_posix()
    return f"{workspace_dir}/{rel_vex}"


def build_trivy_db_refresh_cmd(
    *,
    trivy_image: str,
    cache_source: str,
) -> list[str]:
    """Build the hardened Docker command to refresh Trivy's vulnerability DB."""
    return [
        "docker",
        "run",
        "--rm",
        *HARDENED_CONTAINER_FLAGS,
        "-v",
        f"{cache_source}:{CONTAINER_TRIVY_CACHE_DIR}",
        trivy_image,
        "image",
        "--download-db-only",
    ]


def _build_trivy_scan_cmd(
    subcommand: str,
    target: str,
    *,
    ctx: TrivyScanContext,
    extra_volumes: Sequence[str] = (),
    extra_args: Sequence[str] = (),
) -> list[str]:
    cmd = [
        "docker",
        "run",
        "--rm",
        *HARDENED_CONTAINER_FLAGS,
    ]
    for volume in extra_volumes:
        cmd.extend(["-v", volume])
    if ctx.use_volumes_from:
        cmd.extend(
            ["--volumes-from", f"{socket.gethostname()}:ro", "-w", ctx.container_workspace_dir]
        )
    else:
        cmd.extend(["-v", f"{norm_abs_path(ctx.repo_root)}:{CONTAINER_WORKSPACE_DIR}:ro"])
    cmd.extend(["-v", f"{ctx.cache_source}:{CONTAINER_TRIVY_CACHE_DIR}"])
    cmd.extend(
        [
            ctx.trivy_image,
            subcommand,
            "--scanners",
            "vuln",
            "--severity",
            "CRITICAL,HIGH",
            "--ignore-unfixed",
            "--exit-code",
            "1",
            "--vex",
            ctx.openvex_container_path,
        ]
    )
    if ctx.skip_db_update:
        cmd.append("--skip-db-update")
    cmd.extend(extra_args)
    if target:
        cmd.append(target)
    return cmd


def build_trivy_fs_cmd(*, lockfile_rel: str, ctx: TrivyScanContext) -> list[str]:
    """Build the Docker command to scan a single lockfile with Trivy fs mode."""
    return _build_trivy_scan_cmd(
        "fs",
        f"{ctx.container_workspace_dir}/{lockfile_rel}",
        ctx=ctx,
    )


def build_trivy_image_cmd(
    *,
    target_image: str,
    ctx: TrivyScanContext,
    input_tar_path: Path | None = None,
) -> list[str]:
    """Build the Docker command to scan a container image or saved tarball with Trivy."""
    if input_tar_path is not None:
        if ctx.use_volumes_from:
            return _build_trivy_scan_cmd(
                "image",
                "",
                ctx=ctx,
                extra_args=("--input", str(input_tar_path)),
            )
        return _build_trivy_scan_cmd(
            "image",
            "",
            ctx=ctx,
            extra_volumes=(f"{input_tar_path.parent}:{CONTAINER_IMAGE_INPUT_DIR}:ro",),
            extra_args=("--input", f"{CONTAINER_IMAGE_INPUT_DIR}/{input_tar_path.name}"),
        )
    return _build_trivy_scan_cmd(
        "image",
        target_image,
        ctx=ctx,
        extra_volumes=("/var/run/docker.sock:/var/run/docker.sock:ro",),
    )


def _acquire_local_flock_with_timeout(
    handle_fd: int,
    *,
    lock_file: Path,
    timeout_seconds: int,
) -> None:
    if timeout_seconds < 1:
        msg = f"lock_timeout_seconds must be >= 1; got {timeout_seconds}"
        raise TrivyGateError(msg)
    deadline = time.monotonic() + timeout_seconds
    while True:
        try:
            fcntl.flock(handle_fd, fcntl.LOCK_EX | fcntl.LOCK_NB)
        except BlockingIOError:
            remaining = deadline - time.monotonic()
            if remaining <= 0:
                msg = f"Timed out acquiring {lock_file} after {timeout_seconds}s"
                raise TrivyGateError(msg) from None
            time.sleep(min(0.1, remaining))
        else:
            return


@contextlib.contextmanager
def _trusted_db_lock(
    *,
    lock_dir: Path | None,
    lock_timeout_seconds: int,
    cwd: Path,
    env: Mapping[str, str],
) -> Iterator[None]:
    """Serialize shared Trivy DB refresh and scans via flock on /locks/trivy-db.lock."""
    resolved_lock_dir: Path | None = None
    env_lock_dir = env.get("CI_LOCK_DIR", "").strip()
    if lock_dir is not None:
        resolved_lock_dir = lock_dir
    elif env_lock_dir:
        resolved_lock_dir = Path(env_lock_dir)
    elif TRIVY_LOCK_DIR.is_dir():
        resolved_lock_dir = TRIVY_LOCK_DIR

    if resolved_lock_dir is not None:
        resolved_lock_dir.mkdir(parents=True, exist_ok=True)
        lock_file = resolved_lock_dir / TRIVY_LOCK_FILENAME
        fd = os.open(lock_file, os.O_CREAT | os.O_RDWR | _O_NOFOLLOW, 0o600)
        try:
            os.fchmod(fd, 0o600)
            _acquire_local_flock_with_timeout(
                fd, lock_file=lock_file, timeout_seconds=lock_timeout_seconds
            )
            try:
                yield
            finally:
                fcntl.flock(fd, fcntl.LOCK_UN)
        finally:
            os.close(fd)
        return

    lock_cmd = [
        "docker",
        "run",
        "--rm",
        "-i",
        "--cap-drop=ALL",
        "--security-opt=no-new-privileges:true",
        "--pids-limit=64",
        "--read-only",
        "--tmpfs",
        "/tmp:rw,noexec,nosuid,nodev",  # noqa: S108
        "-v",
        f"{TRIVY_LOCK_VOLUME}:{TRIVY_LOCK_DIR}",
        LOCK_IMAGE,
        "bash",
        "-c",
        'exec 9>"/locks/$1" && flock -w "$2" 9 && printf "READY\\n" && read -r _',
        "_",
        TRIVY_LOCK_FILENAME,
        str(lock_timeout_seconds),
    ]
    with subprocess.Popen(  # noqa: S603
        lock_cmd,
        cwd=cwd,
        env=dict(env),
        stdin=subprocess.PIPE,
        stdout=subprocess.PIPE,
        text=True,
    ) as proc:
        if proc.stdout is None or proc.stdin is None:
            msg = "Failed to open lock container stdio pipes."
            raise TrivyGateError(msg)
        try:
            ready = proc.stdout.readline().strip()
            if ready != "READY":
                msg = f"Failed to acquire {TRIVY_LOCK_VOLUME}:/locks/{TRIVY_LOCK_FILENAME}"
                raise TrivyGateError(msg)
            yield
        finally:
            with contextlib.suppress(OSError, BrokenPipeError):
                proc.stdin.write("\n")
                proc.stdin.flush()
                proc.stdin.close()
            proc.wait(timeout=10)


@contextlib.contextmanager
def _ephemeral_workspace_cache(repo_root: Path) -> Iterator[str]:
    """Create and clean up an isolated PR Trivy cache directory inside the workspace."""
    ephemeral_parent = norm_abs_path(repo_root) / ".ci-tmp"
    ephemeral_parent.mkdir(parents=True, exist_ok=True)
    tmp_cache = tempfile.mkdtemp(prefix="trivy-cache-", dir=ephemeral_parent)
    try:
        yield tmp_cache
    finally:
        shutil.rmtree(tmp_cache, ignore_errors=True)
        with contextlib.suppress(OSError):
            ephemeral_parent.rmdir()


@contextlib.contextmanager
def _exported_image_tar(
    *,
    repo_root: Path,
    image_ref: str,
    index: int,
    env: Mapping[str, str],
    runner: SubprocessRunner,
) -> Iterator[tuple[int, Path | None]]:
    """Export a container image via docker save into a private temp tarball."""
    ephemeral_parent = norm_abs_path(repo_root) / ".ci-tmp"
    ephemeral_parent.mkdir(parents=True, exist_ok=True)
    tmp_dir = Path(tempfile.mkdtemp(prefix="trivy-image-", dir=ephemeral_parent))
    tmp_dir.chmod(0o700)
    tar_path = tmp_dir / f"image-{index}.tar"
    try:
        save_cmd = ["docker", "save", "-o", str(tar_path), image_ref]
        proc = runner(save_cmd, cwd=repo_root, env=env)
        if proc.returncode != 0:
            yield int(proc.returncode), None
            return
        yield 0, tar_path
    finally:
        shutil.rmtree(tmp_dir, ignore_errors=True)
        with contextlib.suppress(OSError):
            ephemeral_parent.rmdir()


def run_trivy_gate(
    config: TrivyGateConfig,
    *,
    env: Mapping[str, str] | None = None,
    runner: SubprocessRunner | None = None,
) -> int:
    """Validate OpenVEX and execute lockfile + container Trivy vulnerability scans."""
    active_env = dict(os.environ if env is None else env)
    trivy_image = validate_pinned_trivy_image(config.trivy_image, env=active_env)
    validate_openvex_file(config.openvex_path, repo_root=config.repo_root)
    use_volumes_from = _should_use_volumes_from(
        active_env,
        override=config.use_volumes_from,
        sandbox_mode=config.sandbox_mode,
    )
    ws_dir = str(norm_abs_path(config.repo_root)) if use_volumes_from else CONTAINER_WORKSPACE_DIR
    openvex_flag = _container_openvex_flag(
        config.repo_root,
        config.openvex_path,
        workspace_dir=ws_dir,
    )
    active_runner = _default_runner if runner is None else runner

    for lockfile_rel in config.lockfiles:
        validate_lockfile_rel(lockfile_rel, repo_root=config.repo_root)
    for image_ref in config.images:
        validate_target_image_ref(image_ref)

    if config.sandbox_mode == "trusted-push":
        with _trusted_db_lock(
            lock_dir=config.lock_dir,
            lock_timeout_seconds=config.lock_timeout_seconds,
            cwd=config.repo_root,
            env=active_env,
        ):
            refresh_cmd = build_trivy_db_refresh_cmd(
                trivy_image=trivy_image,
                cache_source=TRIVY_CACHE_VOLUME,
            )
            refresh_proc = active_runner(refresh_cmd, cwd=config.repo_root, env=active_env)
            if refresh_proc.returncode != 0:
                return int(refresh_proc.returncode)

            return _execute_scans(
                config=config,
                scan_ctx=TrivyScanContext(
                    repo_root=config.repo_root,
                    trivy_image=trivy_image,
                    cache_source=TRIVY_CACHE_VOLUME,
                    openvex_container_path=openvex_flag,
                    skip_db_update=True,
                    use_volumes_from=use_volumes_from,
                    container_workspace_dir=ws_dir,
                    ephemeral_cache=False,
                ),
                env=active_env,
                runner=active_runner,
            )

    with _ephemeral_workspace_cache(config.repo_root) as ephemeral_cache:
        return _execute_scans(
            config=config,
            scan_ctx=TrivyScanContext(
                repo_root=config.repo_root,
                trivy_image=trivy_image,
                cache_source=ephemeral_cache,
                openvex_container_path=openvex_flag,
                skip_db_update=False,
                use_volumes_from=use_volumes_from,
                container_workspace_dir=ws_dir,
                ephemeral_cache=True,
            ),
            env=active_env,
            runner=active_runner,
        )


def _execute_scans(
    *,
    config: TrivyGateConfig,
    scan_ctx: TrivyScanContext,
    env: Mapping[str, str],
    runner: SubprocessRunner,
) -> int:
    for idx, lockfile_rel in enumerate(config.lockfiles):
        step_ctx = replace(scan_ctx, skip_db_update=scan_ctx.skip_db_update or idx > 0)
        cmd = build_trivy_fs_cmd(lockfile_rel=lockfile_rel, ctx=step_ctx)
        proc = runner(cmd, cwd=config.repo_root, env=env)
        if proc.returncode != 0:
            return int(proc.returncode)

    for idx, target_image in enumerate(config.images):
        step_ctx = replace(
            scan_ctx,
            skip_db_update=scan_ctx.skip_db_update or bool(config.lockfiles) or idx > 0,
        )
        with _exported_image_tar(
            repo_root=config.repo_root,
            image_ref=target_image,
            index=idx,
            env=env,
            runner=runner,
        ) as (save_rc, tar_path):
            if save_rc != 0 or tar_path is None:
                return save_rc
            cmd = build_trivy_image_cmd(
                target_image=target_image,
                ctx=step_ctx,
                input_tar_path=tar_path,
            )
            proc = runner(cmd, cwd=config.repo_root, env=env)
            if proc.returncode != 0:
                return int(proc.returncode)

    return 0


def parse_args(argv: Sequence[str] | None = None) -> argparse.Namespace:
    """Parse CLI arguments for scripts/ci/run_trivy_gate.py."""
    parser = argparse.ArgumentParser(
        description="Run SHA256-pinned Trivy lockfile and container vulnerability gates.",
    )
    parser.add_argument(
        "--validate-openvex",
        action="store_true",
        help="Validate OpenVEX v0.2.0 schema offline and exit without running Trivy.",
    )
    parser.add_argument(
        "--repo-root",
        type=Path,
        default=Path.cwd(),
        help="Repository root directory (defaults to current working directory).",
    )
    parser.add_argument(
        "--openvex",
        type=Path,
        default=None,
        help="Path to OpenVEX JSON-LD document (defaults to <repo-root>/security/openvex.json).",
    )
    parser.add_argument(
        "--trivy-image",
        default=TRIVY_IMAGE,
        help="SHA256-pinned Trivy container image reference.",
    )
    parser.add_argument(
        "--runtime-image",
        default="",
        help="Built runtime-slim Docker image tag to scan.",
    )
    parser.add_argument(
        "--standalone-image",
        default="",
        help="Built standalone Docker image tag to scan.",
    )
    parser.add_argument(
        "--image",
        action="append",
        default=[],
        help="Additional container image tag to scan (repeatable).",
    )
    parser.add_argument(
        "--lockfile",
        action="append",
        default=[],
        help="Relative lockfile path to scan (defaults to uv.lock and pnpm-lock.yaml).",
    )
    return parser.parse_args(list(argv) if argv is not None else None)


def _run_with_openvex(
    args: argparse.Namespace,
    *,
    repo_root: Path,
    openvex_path: Path,
    active_env: Mapping[str, str],
    runner: SubprocessRunner | None,
) -> int:
    doc = validate_openvex_file(openvex_path, repo_root=repo_root)
    if args.validate_openvex:
        stmt_count = len(doc["statements"])
        sys.stdout.write(
            f"OpenVEX v0.2.0 validation passed: {openvex_path} ({stmt_count} statements)\n"
        )
        return 0

    sandbox_mode = resolve_sandbox_mode(active_env)
    validate_pinned_trivy_image(args.trivy_image, env=active_env)
    images: list[str] = []
    if args.runtime_image:
        images.append(args.runtime_image)
    if args.standalone_image:
        images.append(args.standalone_image)
    images.extend(args.image)
    lockfiles = tuple(args.lockfile) if args.lockfile else DEFAULT_LOCKFILES

    config = TrivyGateConfig(
        repo_root=repo_root,
        openvex_path=openvex_path,
        trivy_image=args.trivy_image,
        sandbox_mode=sandbox_mode,
        lockfiles=lockfiles,
        images=tuple(images),
    )
    return run_trivy_gate(config, env=active_env, runner=runner)


def _resolve_default_openvex_and_run(
    args: argparse.Namespace,
    *,
    repo_root: Path,
    active_env: Mapping[str, str],
    runner: SubprocessRunner | None,
) -> int:
    trusted_bytes = load_trusted_pr_openvex_bytes(repo_root=repo_root, env=active_env)
    if trusted_bytes is not None:
        with _materialize_trusted_openvex(repo_root, trusted_bytes) as trusted_vex:
            return _run_with_openvex(
                args,
                repo_root=repo_root,
                openvex_path=trusted_vex,
                active_env=active_env,
                runner=runner,
            )

    if (
        active_env.get("GITHUB_EVENT_NAME", "").strip() == "pull_request"
        and is_ci_environment(active_env)
        and not args.validate_openvex
    ):
        msg = "PR mode in CI requires explicit --openvex or PR_BASE_SHA."
        raise TrivyGateError(msg)

    openvex_path = norm_abs_path(repo_root / DEFAULT_OPENVEX_REL)
    return _run_with_openvex(
        args,
        repo_root=repo_root,
        openvex_path=openvex_path,
        active_env=active_env,
        runner=runner,
    )


def main(
    argv: Sequence[str] | None = None,
    *,
    env: Mapping[str, str] | None = None,
    runner: SubprocessRunner | None = None,
) -> int:
    """CLI entrypoint for Forgejo Trivy lockfile and container vulnerability gate."""
    args = parse_args(argv)
    repo_root = norm_abs_path(args.repo_root)
    active_env = dict(os.environ if env is None else env)

    try:
        if args.openvex is not None:
            return _run_with_openvex(
                args,
                repo_root=repo_root,
                openvex_path=norm_abs_path(args.openvex),
                active_env=active_env,
                runner=runner,
            )
        return _resolve_default_openvex_and_run(
            args,
            repo_root=repo_root,
            active_env=active_env,
            runner=runner,
        )
    except (OpenVexValidationError, TrivyGateError) as exc:
        sys.stderr.write(f"run_trivy_gate: {exc}\n")
        return 1


if __name__ == "__main__":  # pragma: no cover
    raise SystemExit(main())
