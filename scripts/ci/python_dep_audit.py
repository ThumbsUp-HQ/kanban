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
    resolve_sandbox_mode,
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
CONTAINER_TMPFS_SPEC: Final[str] = "/tmp:rw,noexec,nosuid,size=64m"  # noqa: S108
CONTAINER_HOME_ENV: Final[str] = "HOME=/tmp"
MAX_INPUT_BYTES: Final[int] = 16 * 1024 * 1024
DEFAULT_SUBPROCESS_TIMEOUT_SECONDS: Final[int] = 300

_SURROGATE_LOW: Final[int] = 0xD800
_SURROGATE_HIGH: Final[int] = 0xDFFF
_ASCII_CTRL_LIMIT: Final[int] = 0x20
_ASCII_DEL: Final[int] = 0x7F
_C1_LOW: Final[int] = 0x80
_C1_HIGH: Final[int] = 0x9F

_SHA256_PINNED_IMAGE_RE: Final[re.Pattern[str]] = re.compile(
    r"^[a-z0-9][a-z0-9./_-]*@sha256:[0-9a-f]{64}$"
)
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
        if code < _ASCII_CTRL_LIMIT:
            if allow_newlines and ch in {"\n", "\r", "\t"}:
                continue
            msg = f"{label} contains forbidden control character U+{code:04X}."
            raise PythonDepAuditError(msg)
    return value


def _read_clean_text(path: Path, *, label: str) -> str:
    if not path.is_file():
        msg = f"{label} not found: {path}"
        raise PythonDepAuditError(msg)
    try:
        size = path.stat().st_size
    except OSError as exc:
        msg = f"Failed to stat {label} {path}: {exc}"
        raise PythonDepAuditError(msg) from exc
    if size > MAX_INPUT_BYTES:
        msg = f"{label} exceeds maximum allowed size ({MAX_INPUT_BYTES} bytes): {path}"
        raise PythonDepAuditError(msg)
    try:
        raw = path.read_bytes().decode("utf-8", errors="strict")
    except (OSError, UnicodeDecodeError) as exc:
        msg = f"Failed to read UTF-8 {label} {path}: {exc}"
        raise PythonDepAuditError(msg) from exc
    return validate_clean_string(raw, label=label, allow_newlines=True)


def validate_pinned_osv_image(image: str) -> str:
    """Verify the OSV-Scanner image reference is pinned to a 64-char SHA256 digest."""
    normalized = image.strip()
    if not _SHA256_PINNED_IMAGE_RE.fullmatch(normalized):
        msg = (
            "OSV-Scanner image must be SHA256-pinned "
            f"(<registry>/<repo>@sha256:<64-hex>); got {image!r}"
        )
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


def _validate_uv_lock_package(
    pkg: object,
    *,
    index: int,
    workspace_members: AbstractSet[str],
) -> tuple[UvLockPackage, tuple[str, ...]]:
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

    deps_raw = pkg.get("dependencies", [])
    if not isinstance(deps_raw, list):
        msg = f"uv.lock package {raw_name!r} 'dependencies' must be a list."
        raise PythonDepAuditError(msg)
    dep_names = tuple(
        normalize_package_name(dep["name"])
        for dep in deps_raw
        if isinstance(dep, dict) and isinstance(dep.get("name"), str)
    )

    entry = UvLockPackage(
        name=raw_name,
        normalized_name=norm_name,
        version=raw_version.strip(),
        is_workspace=is_member,
        hashes=hashes,
    )
    return (entry, dep_names)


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
    dep_graph: Mapping[str, tuple[str, ...]],
    packages: Mapping[str, UvLockPackage],
) -> frozenset[str]:
    seen: set[str] = set()
    stack = list(workspace_members)
    while stack:
        cur = stack.pop()
        if cur in seen:
            continue
        seen.add(cur)
        stack.extend(dep for dep in dep_graph.get(cur, ()) if dep not in seen and dep in packages)
    return frozenset(seen - workspace_members)


def parse_and_validate_uv_lock(lock_path: Path) -> UvLockData:
    """Parse and strictly validate uv.lock v1, PyPI origins, hashes, and workspace members."""
    raw_text = _read_clean_text(lock_path, label="uv.lock")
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
    dep_graph: dict[str, tuple[str, ...]] = {}
    for idx, pkg in enumerate(packages_raw):
        entry, dep_names = _validate_uv_lock_package(
            pkg, index=idx, workspace_members=workspace_members
        )
        if entry.normalized_name in packages:
            msg = f"Duplicate package entry in uv.lock: {entry.normalized_name!r}."
            raise PythonDepAuditError(msg)
        packages[entry.normalized_name] = entry
        dep_graph[entry.normalized_name] = dep_names

    missing_members = sorted(workspace_members - packages.keys())
    if missing_members:
        msg = f"uv.lock [manifest].members missing from [[package]]: {missing_members}"
        raise PythonDepAuditError(msg)

    required_non_dev = _collect_required_non_dev(workspace_members, dep_graph, packages)
    return UvLockData(
        version=1,
        workspace_members=workspace_members,
        packages=packages,
        required_non_dev=required_non_dev,
    )


def _join_continuation_lines(raw_text: str) -> list[str]:
    logical_lines: list[str] = []
    buffer: list[str] = []
    for raw_line in raw_text.splitlines():
        line = raw_line.rstrip("\r")
        if line.endswith("\\"):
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


def parse_and_validate_requirements(req_path: Path) -> list[RequirementEntry]:
    """Parse and strictly validate pinned requirements.txt exported from uv.lock."""
    raw_text = _read_clean_text(req_path, label="requirements.txt")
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


def _should_use_volumes_from(env: Mapping[str, str], *, override: bool | None = None) -> bool:
    if override is not None:
        return override
    return DOCKERENV_PATH.is_file() and env.get("CI", "").strip() == "true"


def _resolve_contained_path(path: Path, *, repo_root: Path, label: str) -> Path:
    resolved_root = repo_root.resolve()
    resolved_target = path.resolve()
    if not resolved_target.is_relative_to(resolved_root):
        msg = f"{label} {path} must live inside repository root {repo_root}."
        raise PythonDepAuditError(msg)
    return resolved_target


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
    if not stripped.startswith("pkg:pypi/"):
        return None
    body = stripped.removeprefix("pkg:pypi/").split("?", 1)[0].split("#", 1)[0]
    if "@" not in body:
        return None
    raw_pkg, raw_ver = body.split("@", 1)
    pkg_name = raw_pkg.strip()
    pkg_ver = raw_ver.strip()
    if not pkg_name or not pkg_ver:
        return None
    return (normalize_package_name(pkg_name), pkg_ver)


def _statement_vuln_ids(vuln: Mapping[str, Any]) -> set[str]:
    vuln_ids: set[str] = set()
    vuln_name = vuln.get("name")
    if isinstance(vuln_name, str) and vuln_name.strip():
        vuln_ids.add(vuln_name.strip())
    aliases = vuln.get("aliases", [])
    if isinstance(aliases, list):
        vuln_ids.update(
            alias.strip() for alias in aliases if isinstance(alias, str) and alias.strip()
        )
    return vuln_ids


def _product_pypi_targets(prod: Mapping[str, Any]) -> list[tuple[str, str]]:
    candidates: list[str] = []
    if isinstance(prod.get("@id"), str):
        candidates.append(prod["@id"])
    identifiers = prod.get("identifiers")
    if isinstance(identifiers, dict) and isinstance(identifiers.get("purl"), str):
        candidates.append(identifiers["purl"])
    targets: list[tuple[str, str]] = []
    for cand in candidates:
        parsed = _parse_pypi_purl(cand)
        if parsed is not None:
            targets.append(parsed)
    return targets


def extract_not_affected_waivers(openvex_doc: Mapping[str, Any]) -> set[tuple[str, str, str]]:
    """Extract exact (vuln_id, normalized_package, version) tuples for not_affected statements."""
    waivers: set[tuple[str, str, str]] = set()
    statements = openvex_doc.get("statements", [])
    if not isinstance(statements, list):
        return waivers

    for stmt in statements:
        if not isinstance(stmt, dict) or stmt.get("status") != "not_affected":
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


def _extract_pkg_findings(pkg_entry: Mapping[str, Any]) -> list[OsvFinding]:
    pkg_meta = pkg_entry.get("package")
    vulns = pkg_entry.get("vulnerabilities", [])
    if not isinstance(pkg_meta, dict) or not isinstance(vulns, list):
        return []
    raw_name = pkg_meta.get("name")
    raw_ver = pkg_meta.get("version")
    raw_eco = pkg_meta.get("ecosystem")
    ecosystem = raw_eco.strip() if isinstance(raw_eco, str) else ""
    pkg_name = raw_name.strip() if isinstance(raw_name, str) else ""
    pkg_ver = raw_ver.strip() if isinstance(raw_ver, str) else ""
    extracted: list[OsvFinding] = []
    for vuln in vulns:
        if not isinstance(vuln, dict):
            continue
        raw_id = vuln.get("id")
        vuln_id = raw_id.strip() if isinstance(raw_id, str) else ""
        if not vuln_id or not pkg_name or not pkg_ver:
            msg = "OSV-Scanner finding is missing required id, package.name, or package.version."
            raise PythonDepAuditError(msg)
        aliases_raw = vuln.get("aliases", [])
        aliases = (
            tuple(a.strip() for a in aliases_raw if isinstance(a, str) and a.strip())
            if isinstance(aliases_raw, list)
            else ()
        )
        extracted.append(
            OsvFinding(
                vuln_id=vuln_id,
                aliases=aliases,
                package=pkg_name,
                normalized_package=normalize_package_name(pkg_name),
                version=pkg_ver,
                ecosystem=ecosystem,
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
    for result in payload["results"]:
        if not isinstance(result, dict):
            continue
        packages = result.get("packages", [])
        if not isinstance(packages, list):
            continue
        for pkg_entry in packages:
            if isinstance(pkg_entry, dict):
                findings.extend(_extract_pkg_findings(pkg_entry))
    return findings


def filter_findings_with_openvex(
    findings: Sequence[OsvFinding],
    waivers: AbstractSet[tuple[str, str, str]],
) -> list[OsvFinding]:
    """Return findings NOT waived by an exact (ID, package, version) OpenVEX not_affected rule."""
    unwaived: list[OsvFinding] = []
    for finding in findings:
        candidate_ids = (finding.vuln_id, *finding.aliases)
        is_waived = any(
            (vid, finding.normalized_package, finding.version) in waivers for vid in candidate_ids
        )
        if not is_waived:
            unwaived.append(finding)
    return unwaived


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
        capture_output=True,
        text=True,
        timeout=DEFAULT_SUBPROCESS_TIMEOUT_SECONDS,
        check=check,
    )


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
        findings = parse_osv_json_findings(stdout_text) if stdout_text.strip() else []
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
) -> int:
    """Validate lockfile/requirements/OpenVEX and execute OSV-Scanner vulnerability audit."""
    openvex_doc = validate_openvex_file(config.openvex_path)
    osv_image = validate_pinned_osv_image(config.osv_image)
    lock_data = parse_and_validate_uv_lock(config.lock_path)

    if config.requirements_path is not None:
        requirements = parse_and_validate_requirements(config.requirements_path)
        cross_check_lock_and_requirements(lock_data, requirements)
    elif not config.validate_lock_only:
        msg = "requirements_path is required unless validate_lock_only is enabled."
        raise PythonDepAuditError(msg)

    if config.validate_lock_only:
        pkg_count = len(lock_data.packages) - len(lock_data.workspace_members)
        sys.stdout.write(f"uv.lock and OpenVEX validation passed ({pkg_count} external packages)\n")
        return 0

    if config.offline_json is not None:
        raw_json = _read_clean_text(config.offline_json, label="offline_json")
        findings = parse_osv_json_findings(raw_json)
        return _evaluate_findings(findings, openvex_doc=openvex_doc)

    if config.requirements_path is None:
        msg = "requirements_path is required for live OSV-Scanner execution."
        raise PythonDepAuditError(msg)

    active_env = dict(os.environ if env is None else env)
    use_volumes_from = _should_use_volumes_from(active_env, override=config.use_volumes_from)
    cmd = build_osv_scan_cmd(
        repo_root=config.repo_root,
        requirements_path=config.requirements_path,
        osv_image=osv_image,
        use_volumes_from=use_volumes_from,
    )
    active_runner = _default_runner if runner is None else runner
    proc = active_runner(cmd, cwd=config.repo_root, env=active_env)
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


def main(
    argv: Sequence[str] | None = None,
    *,
    env: Mapping[str, str] | None = None,
    runner: SubprocessRunner | None = None,
) -> int:
    """CLI entrypoint for Forgejo Python dependency vulnerability audit gate."""
    args = parse_args(argv)
    repo_root = args.repo_root.resolve()
    lock_path = (
        args.lockfile if args.lockfile is not None else repo_root / DEFAULT_LOCKFILE_REL
    ).resolve()
    openvex_path = (
        args.openvex if args.openvex is not None else repo_root / DEFAULT_OPENVEX_REL
    ).resolve()
    if args.requirements is not None:
        requirements_path: Path | None = args.requirements.resolve()
    elif args.validate_lock_only:
        requirements_path = None
    else:
        requirements_path = (repo_root / DEFAULT_REQUIREMENTS_REL).resolve()

    offline_json = args.offline_json.resolve() if args.offline_json is not None else None

    try:
        active_env = dict(os.environ if env is None else env)
        sandbox_mode = resolve_sandbox_mode(active_env)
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
        return run_python_dep_audit(config, env=active_env, runner=runner)
    except (OpenVexValidationError, TrivyGateError, PythonDepAuditError) as exc:
        sys.stderr.write(f"python_dep_audit: {exc}\n")
        return 1


if __name__ == "__main__":
    raise SystemExit(main())
