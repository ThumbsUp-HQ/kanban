# Copyright 2026 Kanban Platform Contributors
# Apache-2.0 License. See LICENSE for details.
"""Forgejo Python dependency supply-chain and OSV-Scanner vulnerability gate."""

from __future__ import annotations

import argparse
import json
import os
import re
import socket
import subprocess
import sys
import tomllib
from dataclasses import dataclass
from datetime import UTC, datetime
from pathlib import Path
from typing import TYPE_CHECKING, Any, Final

_REPO_ROOT_ANCHOR: Final[Path] = Path(__file__).resolve().parents[2]
if str(_REPO_ROOT_ANCHOR) not in sys.path:
    sys.path.insert(0, str(_REPO_ROOT_ANCHOR))

from scripts.ci.run_trivy_gate import (  # noqa: E402
    DOCKERENV_PATH,
    OpenVexValidationError,
    SubprocessRunner,
    TrivyGateError,
    is_ci_environment,
    load_trusted_pr_openvex_bytes,
    norm_abs_path,
    read_file_no_symlinks,
    resolve_sandbox_mode,
    validate_openvex_document,
    validate_openvex_file,
)

if TYPE_CHECKING:
    from collections.abc import Mapping, Sequence
    from collections.abc import Set as AbstractSet

# Verified from ghcr.io/v2/google/osv-scanner/manifests/latest (== v2.8.1, Apache-2.0).
OSV_SCANNER_IMAGE: Final[str] = (
    "ghcr.io/google/osv-scanner@sha256:"
    "d643fe87a1690564aad3675d994a2b602b03ac8284f54ee832b2222d0c0c2612"
)

DEFAULT_OPENVEX_REL: Final[Path] = Path("security/openvex.json")
DEFAULT_LOCKFILE_REL: Final[Path] = Path("uv.lock")
DEFAULT_REQUIREMENTS_REL: Final[Path] = Path(".ci-tmp/py-dep-audit/requirements.txt")
PYPI_SIMPLE_REGISTRY: Final[str] = "https://pypi.org/simple"
CONTAINER_WORKSPACE_DIR: Final[str] = "/workspace"
CONTAINER_TMPFS_SPEC: Final[str] = "/tmp:rw,noexec,nosuid,nodev,size=64m"  # noqa: S108
CONTAINER_HOME_ENV: Final[str] = "HOME=/tmp"
CONTAINER_PIDS_LIMIT: Final[str] = "512"
MAX_INPUT_BYTES: Final[int] = 16 * 1024 * 1024
DEFAULT_SUBPROCESS_TIMEOUT_SECONDS: Final[int] = 300

_SURROGATE_LOW: Final[int] = 0xD800
_SURROGATE_HIGH: Final[int] = 0xDFFF
_ASCII_CTRL_LIMIT: Final[int] = 0x20
_ASCII_DEL: Final[int] = 0x7F
_C1_LOW: Final[int] = 0x80
_C1_HIGH: Final[int] = 0x9F
_UNICODE_LINE_SEPARATORS: Final[frozenset[int]] = frozenset({0x2028, 0x2029})

_SHA256_PINNED_IMAGE_RE: Final[re.Pattern[str]] = re.compile(
    r"^ghcr\.io/google/osv-scanner@sha256:[0-9a-f]{64}$"
)
_SAFE_VULN_ID_RE: Final[re.Pattern[str]] = re.compile(r"^[A-Za-z0-9][A-Za-z0-9._-]{2,127}$")
_SHA256_HASH_RE: Final[re.Pattern[str]] = re.compile(r"^sha256:[0-9a-f]{64}$")
_PEP508_NAME_RE: Final[re.Pattern[str]] = re.compile(
    r"^[A-Za-z0-9](?:[A-Za-z0-9._-]*[A-Za-z0-9])?$"
)
_PINNED_REQ_RE: Final[re.Pattern[str]] = re.compile(
    r"^([A-Za-z0-9](?:[A-Za-z0-9._-]*[A-Za-z0-9])?)==([A-Za-z0-9._+-]+)$"
)
_VCS_OR_URL_RE: Final[re.Pattern[str]] = re.compile(
    r"(?:^|\s|[=@])(?:git|hg|svn|bzr)\+|://|\bfile:",
    re.IGNORECASE,
)
_DIRECT_URL_REQ_RE: Final[re.Pattern[str]] = re.compile(r"^[A-Za-z0-9._-]+\s*@")
_HASH_OPTION_RE: Final[re.Pattern[str]] = re.compile(r"(?:^|\s)--hash=(\S+)")


class PythonDepAuditError(RuntimeError):
    """Raised when uv.lock, requirements.txt, OpenVEX, or OSV-Scanner audit fails."""


@dataclass(frozen=True, slots=True)
class UvLockPackage:
    """Validated package entry parsed from uv.lock."""

    name: str
    normalized_name: str
    version: str
    is_workspace: bool
    hashes: frozenset[str]


@dataclass(frozen=True, slots=True)
class UvLockData:
    """Validated representation of uv.lock v1."""

    version: int
    workspace_members: frozenset[str]
    packages: dict[str, UvLockPackage]
    required_non_dev: frozenset[str]


@dataclass(frozen=True, slots=True)
class RequirementEntry:
    """Validated exact-pinned requirement entry with SHA256 hashes."""

    name: str
    normalized_name: str
    version: str
    hashes: frozenset[str]
    marker: str = ""


@dataclass(frozen=True, slots=True)
class OsvFinding:
    """Single vulnerability finding extracted from OSV-Scanner JSON output."""

    vuln_id: str
    aliases: tuple[str, ...]
    package: str
    normalized_package: str
    version: str
    ecosystem: str


@dataclass(frozen=True, slots=True)
class PythonDepAuditConfig:
    """Validated runtime configuration for a Python dependency audit run."""

    repo_root: Path
    lock_path: Path
    requirements_path: Path | None
    openvex_path: Path
    osv_image: str
    sandbox_mode: str
    offline_json: Path | None = None
    validate_lock_only: bool = False
    use_volumes_from: bool | None = None


def normalize_package_name(name: str) -> str:
    """Normalize a Python package name per PEP 503."""
    return re.sub(r"[-_.]+", "-", name).lower()


def validate_clean_string(value: str, *, label: str, allow_newlines: bool = False) -> str:
    """Reject UTF-16 lone surrogates and control characters in text inputs."""
    for ch in value:
        code = ord(ch)
        if _SURROGATE_LOW <= code <= _SURROGATE_HIGH:
            msg = f"{label} contains forbidden UTF-16 lone surrogate U+{code:04X}."
            raise PythonDepAuditError(msg)
        if code == _ASCII_DEL or _C1_LOW <= code <= _C1_HIGH:
            msg = f"{label} contains forbidden control character U+{code:04X}."
            raise PythonDepAuditError(msg)
        if code in _UNICODE_LINE_SEPARATORS:
            msg = f"{label} contains forbidden Unicode line separator U+{code:04X}."
            raise PythonDepAuditError(msg)
        if code < _ASCII_CTRL_LIMIT:
            if allow_newlines and ch in {"\n", "\r", "\t"}:
                continue
            msg = f"{label} contains forbidden control character U+{code:04X}."
            raise PythonDepAuditError(msg)
    return value


def _read_clean_text(path: Path, *, label: str, repo_root: Path | None = None) -> str:
    try:
        raw_bytes = read_file_no_symlinks(
            path,
            repo_root=repo_root,
            label=label,
            max_bytes=MAX_INPUT_BYTES,
        )
        raw = raw_bytes.decode("utf-8", errors="strict")
    except FileNotFoundError as exc:
        msg = f"{label} not found: {path}"
        raise PythonDepAuditError(msg) from exc
    except (OSError, UnicodeDecodeError) as exc:
        msg = f"Failed to read UTF-8 {label} {path}: {exc}"
        raise PythonDepAuditError(msg) from exc
    except ValueError as exc:
        msg = f"Rejected unsafe {label} {path}: {exc}"
        raise PythonDepAuditError(msg) from exc
    return validate_clean_string(raw, label=label, allow_newlines=True)


def validate_pinned_osv_image(
    image: str,
    *,
    env: Mapping[str, str] | None = None,
) -> str:
    """Verify OSV-Scanner image is pinned to ghcr.io/google/osv-scanner@sha256:<64-hex>."""
    normalized = image.strip()
    if not _SHA256_PINNED_IMAGE_RE.fullmatch(normalized):
        msg = (
            "OSV-Scanner image must be SHA256-pinned "
            f"(ghcr.io/google/osv-scanner@sha256:<64-hex>); got {image!r}"
        )
        raise PythonDepAuditError(msg)
    if env is not None and is_ci_environment(env) and normalized != OSV_SCANNER_IMAGE:
        msg = "Overriding --osv-image is forbidden in CI."
        raise PythonDepAuditError(msg)
    return normalized


def _validate_sha256_hash(value: object, *, label: str) -> str:
    if not isinstance(value, str):
        msg = f"{label} hash must be a string; got {type(value).__name__}."
        raise PythonDepAuditError(msg)
    normalized = value.strip()
    if not _SHA256_HASH_RE.fullmatch(normalized):
        msg = f"{label} must use sha256:<64-hex>; got {value!r}."
        raise PythonDepAuditError(msg)
    return normalized


def _extract_uv_lock_hashes(pkg: Mapping[str, Any], *, pkg_name: str) -> frozenset[str]:
    hashes: set[str] = set()
    sdist = pkg.get("sdist")
    if sdist is not None:
        if not isinstance(sdist, dict) or "hash" not in sdist:
            msg = f"uv.lock package {pkg_name!r} sdist is missing required 'hash'."
            raise PythonDepAuditError(msg)
        hashes.add(
            _validate_sha256_hash(sdist["hash"], label=f"uv.lock package {pkg_name!r} sdist")
        )

    wheels = pkg.get("wheels", [])
    if not isinstance(wheels, list):
        msg = f"uv.lock package {pkg_name!r} 'wheels' must be a list."
        raise PythonDepAuditError(msg)
    for idx, wheel in enumerate(wheels):
        if not isinstance(wheel, dict) or "hash" not in wheel:
            msg = f"uv.lock package {pkg_name!r} wheels[{idx}] is missing required 'hash'."
            raise PythonDepAuditError(msg)
        hashes.add(
            _validate_sha256_hash(
                wheel["hash"], label=f"uv.lock package {pkg_name!r} wheels[{idx}]"
            )
        )

    if not hashes:
        msg = f"uv.lock package {pkg_name!r} has no sdist or wheel sha256 hashes."
        raise PythonDepAuditError(msg)
    return frozenset(hashes)


def _validate_uv_lock_source(
    pkg: Mapping[str, Any],
    *,
    raw_name: str,
    is_member: bool,
) -> frozenset[str]:
    source = pkg.get("source")
    if not isinstance(source, dict) or not source:
        msg = f"uv.lock package {raw_name!r} is missing required 'source' table."
        raise PythonDepAuditError(msg)

    if is_member:
        allowed_keys = {"virtual", "editable"}
        if not any(k in source for k in allowed_keys) or any(k not in allowed_keys for k in source):
            msg = (
                f"uv.lock workspace member {raw_name!r} must use virtual/editable source; "
                f"got {source!r}."
            )
            raise PythonDepAuditError(msg)
        return frozenset()

    registry = source.get("registry")
    if len(source) != 1 or registry != PYPI_SIMPLE_REGISTRY:
        msg = (
            f"uv.lock package {raw_name!r} must originate from {PYPI_SIMPLE_REGISTRY!r}; "
            f"got source {source!r}."
        )
        raise PythonDepAuditError(msg)
    return _extract_uv_lock_hashes(pkg, pkg_name=raw_name)


def _validate_dep_list(
    deps_raw: object,
    *,
    label: str,
) -> tuple[tuple[str, tuple[str, ...]], ...]:
    if not isinstance(deps_raw, list):
        msg = f"{label} must be a list."
        raise PythonDepAuditError(msg)
    edges: list[tuple[str, tuple[str, ...]]] = []
    for idx, dep in enumerate(deps_raw):
        if not isinstance(dep, dict):
            msg = f"{label}[{idx}] must be a TOML table."
            raise PythonDepAuditError(msg)
        dep_name = dep.get("name")
        if not isinstance(dep_name, str) or not _PEP508_NAME_RE.fullmatch(dep_name):
            msg = f"{label}[{idx}] has invalid 'name': {dep_name!r}."
            raise PythonDepAuditError(msg)
        validate_clean_string(dep_name, label=f"{label}[{idx}].name")
        extras: tuple[str, ...] = ()
        if "extra" in dep:
            extra_raw = dep["extra"]
            if not isinstance(extra_raw, list):
                msg = f"{label}[{idx}].extra must be a list of strings."
                raise PythonDepAuditError(msg)
            cleaned_extras: list[str] = []
            for eidx, extra_item in enumerate(extra_raw):
                if not isinstance(extra_item, str) or not extra_item.strip():
                    msg = f"{label}[{idx}].extra[{eidx}] must be a non-empty string."
                    raise PythonDepAuditError(msg)
                cleaned = validate_clean_string(
                    extra_item.strip(), label=f"{label}[{idx}].extra[{eidx}]"
                )
                cleaned_extras.append(normalize_package_name(cleaned))
            extras = tuple(cleaned_extras)
        edges.append((normalize_package_name(dep_name), extras))
    return tuple(edges)


def _validate_optional_dependencies(
    pkg: Mapping[str, Any],
    *,
    raw_name: str,
) -> dict[str, tuple[tuple[str, tuple[str, ...]], ...]]:
    if "optional-dependencies" not in pkg:
        return {}
    opt_raw = pkg["optional-dependencies"]
    if not isinstance(opt_raw, dict):
        msg = f"uv.lock package {raw_name!r} 'optional-dependencies' must be a table."
        raise PythonDepAuditError(msg)
    opt_map: dict[str, tuple[tuple[str, tuple[str, ...]], ...]] = {}
    for extra_key, extra_deps in opt_raw.items():
        if not isinstance(extra_key, str) or not extra_key.strip():
            msg = f"uv.lock package {raw_name!r} optional-dependencies key must be non-empty str."
            raise PythonDepAuditError(msg)
        clean_key = validate_clean_string(
            extra_key.strip(),
            label=f"uv.lock package {raw_name!r} optional-dependencies key",
        )
        norm_key = normalize_package_name(clean_key)
        if norm_key in opt_map:
            msg = (
                f"uv.lock package {raw_name!r} has duplicate optional-dependencies key "
                f"after PEP 503 normalization: {norm_key!r}."
            )
            raise PythonDepAuditError(msg)
        opt_map[norm_key] = _validate_dep_list(
            extra_deps,
            label=f"uv.lock package {raw_name!r} optional-dependencies.{clean_key!r}",
        )
    return opt_map


def _validate_uv_lock_package(
    pkg: object,
    *,
    index: int,
    workspace_members: AbstractSet[str],
) -> tuple[
    UvLockPackage,
    tuple[tuple[str, tuple[str, ...]], ...],
    dict[str, tuple[tuple[str, tuple[str, ...]], ...]],
]:
    if not isinstance(pkg, dict):
        msg = f"uv.lock package[{index}] must be a TOML table."
        raise PythonDepAuditError(msg)

    raw_name = pkg.get("name")
    raw_version = pkg.get("version")
    if not isinstance(raw_name, str) or not _PEP508_NAME_RE.fullmatch(raw_name):
        msg = f"uv.lock package[{index}] has invalid 'name': {raw_name!r}."
        raise PythonDepAuditError(msg)
    if not isinstance(raw_version, str) or not raw_version.strip():
        msg = f"uv.lock package {raw_name!r} is missing non-empty 'version'."
        raise PythonDepAuditError(msg)

    validate_clean_string(raw_name, label=f"uv.lock package[{index}].name")
    validate_clean_string(raw_version, label=f"uv.lock package {raw_name!r}.version")
    norm_name = normalize_package_name(raw_name)
    is_member = norm_name in workspace_members
    hashes = _validate_uv_lock_source(pkg, raw_name=raw_name, is_member=is_member)

    dep_edges = _validate_dep_list(
        pkg.get("dependencies", []),
        label=f"uv.lock package {raw_name!r} 'dependencies'",
    )
    opt_dep_map = _validate_optional_dependencies(pkg, raw_name=raw_name)

    entry = UvLockPackage(
        name=raw_name,
        normalized_name=norm_name,
        version=raw_version.strip(),
        is_workspace=is_member,
        hashes=hashes,
    )
    return (entry, dep_edges, opt_dep_map)


def _extract_workspace_members(parsed: Mapping[str, Any]) -> frozenset[str]:
    manifest = parsed.get("manifest")
    if not isinstance(manifest, dict):
        msg = "uv.lock is missing [manifest] table."
        raise PythonDepAuditError(msg)
    members_raw = manifest.get("members")
    if not isinstance(members_raw, list) or not members_raw:
        msg = "uv.lock [manifest].members must be a non-empty list of workspace members."
        raise PythonDepAuditError(msg)

    members: set[str] = set()
    for member in members_raw:
        if not isinstance(member, str) or not _PEP508_NAME_RE.fullmatch(member):
            msg = f"Invalid workspace member in uv.lock [manifest].members: {member!r}."
            raise PythonDepAuditError(msg)
        members.add(normalize_package_name(member))
    return frozenset(members)


def _collect_required_non_dev(
    workspace_members: AbstractSet[str],
    dep_graph: Mapping[str, tuple[tuple[str, tuple[str, ...]], ...]],
    opt_dep_graph: Mapping[str, Mapping[str, tuple[tuple[str, tuple[str, ...]], ...]]],
    packages: Mapping[str, UvLockPackage],
) -> frozenset[str]:
    seen_pkgs: set[str] = set()
    seen_extras: set[tuple[str, str]] = set()
    stack: list[tuple[str, str | None]] = [(member, None) for member in workspace_members]
    while stack:
        cur, extra = stack.pop()
        if extra is None:
            if cur in seen_pkgs:
                continue
            seen_pkgs.add(cur)
            edges = dep_graph.get(cur, ())
        else:
            if (cur, extra) in seen_extras:
                continue
            seen_extras.add((cur, extra))
            edges = opt_dep_graph.get(cur, {}).get(extra, ())
        for dep_name, dep_extras in edges:
            if dep_name not in packages:
                continue
            if dep_name not in seen_pkgs:
                stack.append((dep_name, None))
            stack.extend(
                (dep_name, req_extra)
                for req_extra in dep_extras
                if (dep_name, req_extra) not in seen_extras
            )
    return frozenset(seen_pkgs - workspace_members)


def parse_and_validate_uv_lock(lock_path: Path, *, repo_root: Path | None = None) -> UvLockData:
    """Parse and strictly validate uv.lock v1, PyPI origins, hashes, and workspace members."""
    raw_text = _read_clean_text(lock_path, label="uv.lock", repo_root=repo_root)
    try:
        parsed = tomllib.loads(raw_text)
    except tomllib.TOMLDecodeError as exc:
        msg = f"Invalid TOML in uv.lock {lock_path}: {exc}"
        raise PythonDepAuditError(msg) from exc

    version = parsed.get("version")
    if isinstance(version, bool) or version != 1:
        msg = f"uv.lock 'version' must equal 1; got {version!r}."
        raise PythonDepAuditError(msg)

    workspace_members = _extract_workspace_members(parsed)
    packages_raw = parsed.get("package")
    if not isinstance(packages_raw, list) or not packages_raw:
        msg = "uv.lock must contain a non-empty [[package]] list."
        raise PythonDepAuditError(msg)

    packages: dict[str, UvLockPackage] = {}
    dep_graph: dict[str, tuple[tuple[str, tuple[str, ...]], ...]] = {}
    opt_dep_graph: dict[str, dict[str, tuple[tuple[str, tuple[str, ...]], ...]]] = {}
    for idx, pkg in enumerate(packages_raw):
        entry, dep_edges, opt_dep_map = _validate_uv_lock_package(
            pkg, index=idx, workspace_members=workspace_members
        )
        if entry.normalized_name in packages:
            msg = f"Duplicate package entry in uv.lock: {entry.normalized_name!r}."
            raise PythonDepAuditError(msg)
        packages[entry.normalized_name] = entry
        dep_graph[entry.normalized_name] = dep_edges
        opt_dep_graph[entry.normalized_name] = opt_dep_map

    missing_members = sorted(workspace_members - packages.keys())
    if missing_members:
        msg = f"uv.lock [manifest].members missing from [[package]]: {missing_members}"
        raise PythonDepAuditError(msg)

    required_non_dev = _collect_required_non_dev(
        workspace_members, dep_graph, opt_dep_graph, packages
    )
    return UvLockData(
        version=1,
        workspace_members=workspace_members,
        packages=packages,
        required_non_dev=required_non_dev,
    )


def _join_continuation_lines(raw_text: str) -> list[str]:
    logical_lines: list[str] = []
    buffer: list[str] = []
    for line_no, raw_line in enumerate(raw_text.splitlines(), start=1):
        line = raw_line.rstrip("\r")
        if line.endswith("\\"):
            if line.lstrip().startswith("#") or re.search(r"\s+#", line):
                msg = (
                    f"requirements.txt line {line_no} contains a forbidden "
                    "comment line continuation '\\'."
                )
                raise PythonDepAuditError(msg)
            buffer.append(line[:-1])
            continue
        if buffer:
            buffer.append(line)
            logical_lines.append(" ".join(buffer))
            buffer.clear()
        else:
            logical_lines.append(line)
    if buffer:
        msg = "requirements.txt ends with an unterminated line continuation '\\'."
        raise PythonDepAuditError(msg)
    return logical_lines


def _validate_requirement_line(line: str, *, line_no: int) -> RequirementEntry:
    if _VCS_OR_URL_RE.search(line) or _DIRECT_URL_REQ_RE.match(line):
        msg = f"requirements.txt entry {line_no} contains forbidden VCS or direct URL: {line!r}"
        raise PythonDepAuditError(msg)

    cleaned = re.split(r"\s+#", line, maxsplit=1)[0].strip()
    hashes: set[str] = set()

    def _consume_hash(match: re.Match[str]) -> str:
        hashes.add(
            _validate_sha256_hash(match.group(1), label=f"requirements.txt entry {line_no} --hash")
        )
        return " "

    remainder = _HASH_OPTION_RE.sub(_consume_hash, cleaned).strip()
    for token in remainder.split():
        if token.startswith("-"):
            msg = f"requirements.txt entry {line_no} contains forbidden pip option: {token!r}"
            raise PythonDepAuditError(msg)

    if not hashes:
        msg = f"requirements.txt entry {line_no} is missing required --hash=sha256:... pin."
        raise PythonDepAuditError(msg)

    spec_part, sep, marker_part = remainder.partition(";")
    spec = spec_part.strip()
    marker = marker_part.strip() if sep else ""

    pin_match = _PINNED_REQ_RE.fullmatch(spec)
    if not pin_match:
        msg = (
            f"requirements.txt entry {line_no} must be strictly pinned (name==version); "
            f"got {spec!r}."
        )
        raise PythonDepAuditError(msg)

    name, version = pin_match.group(1), pin_match.group(2)
    return RequirementEntry(
        name=name,
        normalized_name=normalize_package_name(name),
        version=version,
        hashes=frozenset(hashes),
        marker=marker,
    )


def parse_and_validate_requirements(
    req_path: Path,
    *,
    repo_root: Path | None = None,
) -> list[RequirementEntry]:
    """Parse and strictly validate pinned requirements.txt exported from uv.lock."""
    raw_text = _read_clean_text(req_path, label="requirements.txt", repo_root=repo_root)
    entries: list[RequirementEntry] = []
    seen_names: set[str] = set()

    for idx, logical in enumerate(_join_continuation_lines(raw_text), start=1):
        stripped = logical.strip()
        if not stripped or stripped.startswith("#"):
            continue
        entry = _validate_requirement_line(stripped, line_no=idx)
        if entry.normalized_name in seen_names:
            msg = f"Duplicate package requirement in requirements.txt: {entry.normalized_name!r}."
            raise PythonDepAuditError(msg)
        seen_names.add(entry.normalized_name)
        entries.append(entry)

    if not entries:
        msg = f"requirements.txt contains zero pinned package entries: {req_path}"
        raise PythonDepAuditError(msg)
    return entries


def cross_check_lock_and_requirements(
    lock_data: UvLockData,
    requirements: Sequence[RequirementEntry],
) -> None:
    """Verify exported requirements match uv.lock packages, versions, and SHA256 hashes."""
    req_by_name: dict[str, RequirementEntry] = {}
    for req in requirements:
        req_by_name[req.normalized_name] = req
        lock_pkg = lock_data.packages.get(req.normalized_name)
        if lock_pkg is None:
            msg = f"requirements.txt package {req.name!r} is missing from uv.lock."
            raise PythonDepAuditError(msg)
        if lock_pkg.is_workspace:
            msg = f"Workspace member {req.name!r} must not appear in exported requirements.txt."
            raise PythonDepAuditError(msg)
        if req.version != lock_pkg.version:
            msg = (
                f"Version drift for {req.name!r}: requirements.txt has {req.version!r}, "
                f"uv.lock has {lock_pkg.version!r}."
            )
            raise PythonDepAuditError(msg)
        if req.hashes != lock_pkg.hashes:
            msg = (
                f"SHA256 hash drift for {req.name!r}=={req.version}: "
                "requirements.txt hashes do not match uv.lock."
            )
            raise PythonDepAuditError(msg)

    missing_required = sorted(lock_data.required_non_dev - req_by_name.keys())
    if missing_required:
        msg = f"uv.lock runtime dependencies missing from requirements.txt: {missing_required}"
        raise PythonDepAuditError(msg)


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


def _resolve_contained_path(path: Path, *, repo_root: Path, label: str) -> Path:
    abs_root = norm_abs_path(repo_root)
    abs_target = norm_abs_path(path)
    if not abs_target.is_relative_to(abs_root):
        msg = f"{label} {path} must live inside repository root {repo_root}."
        raise PythonDepAuditError(msg)
    real_root = abs_root.resolve()
    real_target = abs_target.resolve()
    if not real_target.is_relative_to(real_root):
        msg = f"{label} {path} must live inside repository root {repo_root}."
        raise PythonDepAuditError(msg)
    return abs_target


def build_osv_scan_cmd(
    *,
    repo_root: Path,
    requirements_path: Path,
    osv_image: str,
    use_volumes_from: bool = False,
    container_workspace_dir: str = CONTAINER_WORKSPACE_DIR,
) -> list[str]:
    """Build the hardened Docker command to run OSV-Scanner against requirements.txt."""
    pinned_image = validate_pinned_osv_image(osv_image)
    resolved_root = repo_root.resolve()
    resolved_req = _resolve_contained_path(
        requirements_path, repo_root=resolved_root, label="requirements_path"
    )
    rel_req = resolved_req.relative_to(resolved_root).as_posix()

    cmd = [
        "docker",
        "run",
        "--rm",
        "--security-opt=no-new-privileges:true",
        "--cap-drop=ALL",
        f"--pids-limit={CONTAINER_PIDS_LIMIT}",
        "--read-only",
        "--tmpfs",
        CONTAINER_TMPFS_SPEC,
        "-e",
        CONTAINER_HOME_ENV,
    ]
    if use_volumes_from:
        workdir = str(resolved_root)
        container_req = str(resolved_req)
        cmd.extend(["--volumes-from", f"{socket.gethostname()}:ro", "-w", workdir])
    else:
        cmd.extend(
            [
                "-v",
                f"{resolved_root}:{container_workspace_dir}:ro",
                "-w",
                container_workspace_dir,
            ]
        )
        container_req = f"{container_workspace_dir}/{rel_req}"

    cmd.extend(
        [
            pinned_image,
            "scan",
            "source",
            "--format",
            "json",
            "--lockfile",
            f"requirements.txt:{container_req}",
        ]
    )
    return cmd


def _parse_pypi_purl(purl: str) -> tuple[str, str] | None:
    stripped = purl.strip()
    if not stripped.startswith("pkg:pypi/") or "*" in stripped:
        return None
    body = stripped.removeprefix("pkg:pypi/").split("?", 1)[0].split("#", 1)[0]
    if "@" not in body:
        return None
    raw_pkg, raw_ver = body.split("@", 1)
    pkg_name = raw_pkg.strip()
    pkg_ver = raw_ver.strip()
    if not pkg_name or not pkg_ver or any(ch.isspace() for ch in body):
        return None
    return (normalize_package_name(pkg_name), pkg_ver)


def _statement_vuln_ids(vuln: Mapping[str, Any]) -> set[str]:
    vuln_ids: set[str] = set()
    vuln_name = vuln.get("name")
    if isinstance(vuln_name, str) and _SAFE_VULN_ID_RE.fullmatch(vuln_name.strip()):
        vuln_ids.add(vuln_name.strip())
    aliases = vuln.get("aliases", [])
    if isinstance(aliases, list):
        vuln_ids.update(
            alias.strip()
            for alias in aliases
            if isinstance(alias, str) and _SAFE_VULN_ID_RE.fullmatch(alias.strip())
        )
    return vuln_ids


def _product_pypi_targets(prod: Mapping[str, Any]) -> list[tuple[str, str]]:
    prod_id = prod.get("@id")
    identifiers = prod.get("identifiers")
    purl = identifiers.get("purl") if isinstance(identifiers, dict) else None
    if not isinstance(prod_id, str) or not isinstance(purl, str):
        return []
    prod_id_clean = prod_id.strip()
    purl_clean = purl.strip()
    if not prod_id_clean or prod_id_clean != purl_clean:
        return []
    parsed = _parse_pypi_purl(purl_clean)
    return [parsed] if parsed is not None else []


def _is_future_expiration(value: object, *, now: datetime) -> bool:
    if not isinstance(value, str) or not value.strip():
        return False
    try:
        parsed = datetime.fromisoformat(value.strip())
    except ValueError:
        return False
    if parsed.tzinfo is None:
        return False
    return parsed > now


def extract_not_affected_waivers(
    openvex_doc: Mapping[str, Any],
    *,
    now: datetime | None = None,
) -> set[tuple[str, str, str]]:
    """Extract exact (vuln_id, normalized_package, version) tuples for unexpired waivers."""
    ref_now = datetime.now(UTC) if now is None else now
    waivers: set[tuple[str, str, str]] = set()
    statements = openvex_doc.get("statements", [])
    if not isinstance(statements, list):
        return waivers

    for stmt in statements:
        if not isinstance(stmt, dict) or stmt.get("status") != "not_affected":
            continue
        if not _is_future_expiration(stmt.get("expiration"), now=ref_now):
            continue
        vuln = stmt.get("vulnerability")
        products = stmt.get("products")
        if not isinstance(vuln, dict) or not isinstance(products, list):
            continue
        vuln_ids = _statement_vuln_ids(vuln)
        for prod in products:
            if not isinstance(prod, dict):
                continue
            for norm_pkg, ver in _product_pypi_targets(prod):
                waivers.update((vid, norm_pkg, ver) for vid in vuln_ids)
    return waivers


def _require_non_empty_str(value: object, *, label: str) -> str:
    if not isinstance(value, str) or not value.strip():
        msg = f"{label} must be a non-empty string."
        raise PythonDepAuditError(msg)
    return validate_clean_string(value.strip(), label=label)


def _require_str_list(value: object, *, label: str) -> tuple[str, ...]:
    if not isinstance(value, list):
        msg = f"{label} must be a list of non-empty strings."
        raise PythonDepAuditError(msg)
    return tuple(
        _require_non_empty_str(item, label=f"{label}[{idx}]") for idx, item in enumerate(value)
    )


def _validate_affected_entries(affected_raw: object, *, label: str) -> None:
    if not isinstance(affected_raw, list):
        msg = f"{label} must be a list."
        raise PythonDepAuditError(msg)
    for idx, item in enumerate(affected_raw):
        if not isinstance(item, dict):
            msg = f"{label}[{idx}] must be an object."
            raise PythonDepAuditError(msg)
        if "package" in item:
            affected_pkg = item["package"]
            if not isinstance(affected_pkg, dict):
                msg = f"{label}[{idx}].package must be an object."
                raise PythonDepAuditError(msg)
            _require_non_empty_str(
                affected_pkg.get("name"),
                label=f"{label}[{idx}].package.name",
            )
            _require_non_empty_str(
                affected_pkg.get("ecosystem"),
                label=f"{label}[{idx}].package.ecosystem",
            )


def _extract_group_findings(
    groups_raw: object,
    *,
    pkg_identity: tuple[str, str, str],
    seen_ids: set[str],
    label: str,
) -> list[OsvFinding]:
    pkg_name, pkg_ver, ecosystem = pkg_identity
    if not isinstance(groups_raw, list):
        msg = f"{label}.groups must be a list."
        raise PythonDepAuditError(msg)
    extra_findings: list[OsvFinding] = []
    norm_pkg = normalize_package_name(pkg_name)
    for gidx, group in enumerate(groups_raw):
        if not isinstance(group, dict):
            msg = f"{label}.groups[{gidx}] must be an object."
            raise PythonDepAuditError(msg)
        group_ids = _require_str_list(group.get("ids"), label=f"{label}.groups[{gidx}].ids")
        if not group_ids:
            msg = f"{label}.groups[{gidx}].ids must be non-empty."
            raise PythonDepAuditError(msg)
        group_aliases = (
            _require_str_list(group["aliases"], label=f"{label}.groups[{gidx}].aliases")
            if "aliases" in group
            else ()
        )
        for gid in group_ids:
            if gid in seen_ids:
                continue
            seen_ids.add(gid)
            seen_ids.update(group_aliases)
            extra_findings.append(
                OsvFinding(
                    vuln_id=gid,
                    aliases=tuple(a for a in group_aliases if a != gid),
                    package=pkg_name,
                    normalized_package=norm_pkg,
                    version=pkg_ver,
                    ecosystem=ecosystem,
                )
            )
    return extra_findings


def _extract_pkg_findings(pkg_entry: Mapping[str, Any]) -> list[OsvFinding]:
    pkg_meta = pkg_entry.get("package")
    if not isinstance(pkg_meta, dict):
        msg = "OSV-Scanner package entry is missing valid 'package' object."
        raise PythonDepAuditError(msg)
    pkg_name = _require_non_empty_str(pkg_meta.get("name"), label="OSV-Scanner package.name")
    pkg_ver = _require_non_empty_str(pkg_meta.get("version"), label="OSV-Scanner package.version")
    ecosystem = _require_non_empty_str(
        pkg_meta.get("ecosystem"), label="OSV-Scanner package.ecosystem"
    )
    vulns = pkg_entry.get("vulnerabilities", [])
    if not isinstance(vulns, list):
        msg = f"OSV-Scanner package {pkg_name!r} 'vulnerabilities' must be a list."
        raise PythonDepAuditError(msg)

    norm_pkg = normalize_package_name(pkg_name)
    extracted: list[OsvFinding] = []
    seen_ids: set[str] = set()
    for vidx, vuln in enumerate(vulns):
        if not isinstance(vuln, dict):
            msg = f"OSV-Scanner package {pkg_name!r} vulnerabilities[{vidx}] must be an object."
            raise PythonDepAuditError(msg)
        vuln_id = _require_non_empty_str(
            vuln.get("id"),
            label=f"OSV-Scanner package {pkg_name!r} vulnerabilities[{vidx}].id",
        )
        aliases = (
            _require_str_list(
                vuln["aliases"],
                label=f"OSV-Scanner package {pkg_name!r} vulnerabilities[{vidx}].aliases",
            )
            if "aliases" in vuln
            else ()
        )
        if "affected" in vuln:
            _validate_affected_entries(
                vuln["affected"],
                label=f"OSV-Scanner package {pkg_name!r} vulnerabilities[{vidx}].affected",
            )
        seen_ids.add(vuln_id)
        seen_ids.update(aliases)
        extracted.append(
            OsvFinding(
                vuln_id=vuln_id,
                aliases=aliases,
                package=pkg_name,
                normalized_package=norm_pkg,
                version=pkg_ver,
                ecosystem=ecosystem,
            )
        )
    if "groups" in pkg_entry:
        extracted.extend(
            _extract_group_findings(
                pkg_entry["groups"],
                pkg_identity=(pkg_name, pkg_ver, ecosystem),
                seen_ids=seen_ids,
                label=f"OSV-Scanner package {pkg_name!r}",
            )
        )
    return extracted


def parse_osv_json_findings(raw_json: str) -> list[OsvFinding]:
    """Parse OSV-Scanner JSON output strictly into flat OsvFinding items."""
    try:
        payload = json.loads(raw_json)
    except json.JSONDecodeError as exc:
        msg = f"Failed to parse OSV-Scanner JSON output: {exc}"
        raise PythonDepAuditError(msg) from exc

    if not isinstance(payload, dict) or not isinstance(payload.get("results"), list):
        msg = "OSV-Scanner JSON output must be an object containing a 'results' list."
        raise PythonDepAuditError(msg)

    findings: list[OsvFinding] = []
    for ridx, result in enumerate(payload["results"]):
        if not isinstance(result, dict):
            msg = f"OSV-Scanner results[{ridx}] must be an object."
            raise PythonDepAuditError(msg)
        packages = result.get("packages", [])
        if not isinstance(packages, list):
            msg = f"OSV-Scanner results[{ridx}].packages must be a list."
            raise PythonDepAuditError(msg)
        for pidx, pkg_entry in enumerate(packages):
            if not isinstance(pkg_entry, dict):
                msg = f"OSV-Scanner results[{ridx}].packages[{pidx}] must be an object."
                raise PythonDepAuditError(msg)
            findings.extend(_extract_pkg_findings(pkg_entry))
    return findings


def filter_findings_with_openvex(
    findings: Sequence[OsvFinding],
    waivers: AbstractSet[tuple[str, str, str]],
) -> list[OsvFinding]:
    """Return findings NOT waived by an exact (vuln_id, package, version) OpenVEX rule."""
    unwaived: list[OsvFinding] = []
    for finding in findings:
        if finding.ecosystem.lower() != "pypi":
            unwaived.append(finding)
            continue
        if (finding.vuln_id, finding.normalized_package, finding.version) not in waivers:
            unwaived.append(finding)
    return unwaived


def _default_runner(
    cmd: Sequence[str],
    *,
    cwd: Path,
    env: Mapping[str, str],
    check: bool = False,
) -> subprocess.CompletedProcess[Any]:
    prog = cmd[0] if cmd else "<empty>"
    try:
        return subprocess.run(  # noqa: S603
            list(cmd),
            cwd=cwd,
            env=dict(env),
            capture_output=True,
            text=True,
            timeout=DEFAULT_SUBPROCESS_TIMEOUT_SECONDS,
            check=check,
        )
    except subprocess.TimeoutExpired as exc:
        msg = f"Subprocess {prog!r} timed out after {DEFAULT_SUBPROCESS_TIMEOUT_SECONDS}s: {exc}"
        raise PythonDepAuditError(msg) from exc
    except OSError as exc:
        msg = f"Failed to execute subprocess {prog!r}: {exc}"
        raise PythonDepAuditError(msg) from exc


def _evaluate_findings(
    findings: Sequence[OsvFinding],
    *,
    openvex_doc: Mapping[str, Any],
) -> int:
    waivers = extract_not_affected_waivers(openvex_doc)
    unwaived = filter_findings_with_openvex(findings, waivers)
    waived_count = len(findings) - len(unwaived)
    if unwaived:
        for finding in unwaived:
            alias_str = f" (aliases: {', '.join(finding.aliases)})" if finding.aliases else ""
            sys.stderr.write(
                f"VULNERABILITY: {finding.vuln_id}{alias_str} in "
                f"{finding.package}=={finding.version} ({finding.ecosystem or 'PyPI'})\n"
            )
        return 1
    sys.stdout.write(
        f"OSV-Scanner Python dependency audit passed "
        f"(0 unwaived, {waived_count} waived via OpenVEX)\n"
    )
    return 0


def _handle_scanner_process(
    proc: subprocess.CompletedProcess[Any],
    *,
    openvex_doc: Mapping[str, Any],
) -> int:
    stdout_text = proc.stdout if isinstance(proc.stdout, str) else ""
    stderr_text = proc.stderr if isinstance(proc.stderr, str) else ""

    if proc.returncode == 0:
        if not stdout_text.strip():
            msg = f"OSV-Scanner exited 0 with empty JSON output. stderr={stderr_text!r}"
            raise PythonDepAuditError(msg)
        findings = parse_osv_json_findings(stdout_text)
        return _evaluate_findings(findings, openvex_doc=openvex_doc)

    if proc.returncode == 1:
        if not stdout_text.strip():
            msg = f"OSV-Scanner exited 1 with empty JSON output. stderr={stderr_text!r}"
            raise PythonDepAuditError(msg)
        findings = parse_osv_json_findings(stdout_text)
        if not findings:
            msg = "OSV-Scanner exited 1 but reported zero parseable findings; failing closed."
            raise PythonDepAuditError(msg)
        return _evaluate_findings(findings, openvex_doc=openvex_doc)

    if stderr_text.strip():
        sys.stderr.write(f"{stderr_text.rstrip()}\n")
    msg = f"OSV-Scanner failed with unexpected exit code {proc.returncode}."
    raise PythonDepAuditError(msg)


def run_python_dep_audit(
    config: PythonDepAuditConfig,
    *,
    env: Mapping[str, str] | None = None,
    runner: SubprocessRunner | None = None,
    openvex_doc_override: Mapping[str, Any] | None = None,
) -> int:
    """Validate lockfile/requirements/OpenVEX and execute OSV-Scanner vulnerability audit."""
    active_env = dict(os.environ if env is None else env)
    resolved_mode = resolve_sandbox_mode(active_env)
    if config.sandbox_mode != resolved_mode:
        msg = (
            f"config.sandbox_mode {config.sandbox_mode!r} does not match "
            f"resolved environment sandbox mode {resolved_mode!r}."
        )
        raise TrivyGateError(msg)

    resolved_root = norm_abs_path(config.repo_root)
    if not resolved_root.is_dir():
        msg = f"Repository root directory not found: {config.repo_root}"
        raise PythonDepAuditError(msg)

    lock_path = _resolve_contained_path(
        config.lock_path, repo_root=resolved_root, label="lock_path"
    )
    if openvex_doc_override is not None:
        openvex_doc: dict[str, Any] = validate_openvex_document(dict(openvex_doc_override))
    else:
        openvex_path = _resolve_contained_path(
            config.openvex_path, repo_root=resolved_root, label="openvex_path"
        )
        openvex_doc = validate_openvex_file(openvex_path, repo_root=resolved_root)
    osv_image = validate_pinned_osv_image(config.osv_image, env=active_env)
    lock_data = parse_and_validate_uv_lock(lock_path, repo_root=resolved_root)

    req_path: Path | None = None
    if config.requirements_path is not None:
        req_path = _resolve_contained_path(
            config.requirements_path, repo_root=resolved_root, label="requirements_path"
        )
        requirements = parse_and_validate_requirements(req_path, repo_root=resolved_root)
        cross_check_lock_and_requirements(lock_data, requirements)

    if config.validate_lock_only:
        pkg_count = len(lock_data.packages) - len(lock_data.workspace_members)
        sys.stdout.write(f"uv.lock and OpenVEX validation passed ({pkg_count} external packages)\n")
        return 0

    if req_path is None:
        msg = "requirements_path is required unless validate_lock_only is enabled."
        raise PythonDepAuditError(msg)

    if config.offline_json is not None:
        raw_json = _read_clean_text(config.offline_json, label="offline_json")
        findings = parse_osv_json_findings(raw_json)
        return _evaluate_findings(findings, openvex_doc=openvex_doc)

    use_volumes_from = _should_use_volumes_from(
        active_env,
        override=config.use_volumes_from,
        sandbox_mode=config.sandbox_mode,
    )
    cmd = build_osv_scan_cmd(
        repo_root=resolved_root,
        requirements_path=req_path,
        osv_image=osv_image,
        use_volumes_from=use_volumes_from,
    )
    active_runner = _default_runner if runner is None else runner
    try:
        proc = active_runner(cmd, cwd=resolved_root, env=active_env)
    except subprocess.TimeoutExpired as exc:
        msg = f"OSV-Scanner subprocess timed out after {DEFAULT_SUBPROCESS_TIMEOUT_SECONDS}s: {exc}"
        raise PythonDepAuditError(msg) from exc
    except OSError as exc:
        msg = f"Failed to execute OSV-Scanner subprocess: {exc}"
        raise PythonDepAuditError(msg) from exc
    return _handle_scanner_process(proc, openvex_doc=openvex_doc)


def parse_args(argv: Sequence[str] | None = None) -> argparse.Namespace:
    """Parse CLI arguments for scripts/ci/python_dep_audit.py."""
    parser = argparse.ArgumentParser(
        description="Run SHA256-pinned OSV-Scanner audit over uv.lock-verified requirements.txt.",
    )
    parser.add_argument(
        "--repo-root",
        type=Path,
        default=Path.cwd(),
        help="Repository root directory (defaults to current working directory).",
    )
    parser.add_argument(
        "--lockfile",
        type=Path,
        default=None,
        help="Path to uv.lock (defaults to <repo-root>/uv.lock).",
    )
    parser.add_argument(
        "--requirements",
        type=Path,
        default=None,
        help=(
            "Path to exported requirements.txt (defaults to .ci-tmp/py-dep-audit/requirements.txt)."
        ),
    )
    parser.add_argument(
        "--openvex",
        type=Path,
        default=None,
        help="Path to OpenVEX JSON-LD document (defaults to <repo-root>/security/openvex.json).",
    )
    parser.add_argument(
        "--osv-image",
        default=OSV_SCANNER_IMAGE,
        help="SHA256-pinned OSV-Scanner container image reference.",
    )
    parser.add_argument(
        "--offline-json",
        type=Path,
        default=None,
        help="Evaluate a pre-generated OSV-Scanner JSON output file offline with OpenVEX.",
    )
    parser.add_argument(
        "--validate-lock-only",
        action="store_true",
        help="Validate uv.lock, OpenVEX, and optional requirements.txt without OSV-Scanner.",
    )
    return parser.parse_args(list(argv) if argv is not None else None)


def _resolve_cli_openvex(
    *,
    args: argparse.Namespace,
    repo_root: Path,
    active_env: Mapping[str, str],
) -> tuple[Path, dict[str, Any] | None]:
    if args.openvex is not None:
        return (norm_abs_path(args.openvex), None)
    trusted_bytes = load_trusted_pr_openvex_bytes(repo_root=repo_root, env=active_env)
    if trusted_bytes is not None:
        try:
            parsed_vex = json.loads(trusted_bytes.decode("utf-8"))
        except (UnicodeDecodeError, json.JSONDecodeError) as exc:
            msg = f"Failed to parse trusted PR OpenVEX JSON: {exc}"
            raise OpenVexValidationError(msg) from exc
        return (
            norm_abs_path(repo_root / DEFAULT_OPENVEX_REL),
            validate_openvex_document(parsed_vex),
        )
    if (
        active_env.get("GITHUB_EVENT_NAME", "").strip() == "pull_request"
        and is_ci_environment(active_env)
        and not args.validate_lock_only
    ):
        msg = "PR mode in CI requires explicit --openvex or PR_BASE_SHA."
        raise PythonDepAuditError(msg)
    return (norm_abs_path(repo_root / DEFAULT_OPENVEX_REL), None)


def main(
    argv: Sequence[str] | None = None,
    *,
    env: Mapping[str, str] | None = None,
    runner: SubprocessRunner | None = None,
) -> int:
    """CLI entrypoint for Forgejo Python dependency vulnerability audit gate."""
    args = parse_args(argv)
    repo_root = norm_abs_path(args.repo_root)
    lock_target = args.lockfile if args.lockfile is not None else repo_root / DEFAULT_LOCKFILE_REL
    lock_path = norm_abs_path(lock_target)
    if args.requirements is not None:
        requirements_path: Path | None = norm_abs_path(args.requirements)
    elif args.validate_lock_only:
        requirements_path = None
    else:
        requirements_path = norm_abs_path(repo_root / DEFAULT_REQUIREMENTS_REL)

    offline_json = norm_abs_path(args.offline_json) if args.offline_json is not None else None

    try:
        active_env = dict(os.environ if env is None else env)
        sandbox_mode = resolve_sandbox_mode(active_env)
        validate_pinned_osv_image(args.osv_image, env=active_env)
        openvex_path, openvex_doc_override = _resolve_cli_openvex(
            args=args,
            repo_root=repo_root,
            active_env=active_env,
        )
        config = PythonDepAuditConfig(
            repo_root=repo_root,
            lock_path=lock_path,
            requirements_path=requirements_path,
            openvex_path=openvex_path,
            osv_image=args.osv_image,
            sandbox_mode=sandbox_mode,
            offline_json=offline_json,
            validate_lock_only=bool(args.validate_lock_only),
        )
        return run_python_dep_audit(
            config,
            env=active_env,
            runner=runner,
            openvex_doc_override=openvex_doc_override,
        )
    except (OpenVexValidationError, TrivyGateError, PythonDepAuditError) as exc:
        sys.stderr.write(f"python_dep_audit: {exc}\n")
        return 1


if __name__ == "__main__":
    raise SystemExit(main())
