# Copyright 2026 Kanban Platform Contributors
# Apache-2.0 License. See LICENSE for details.
"""Build, commit, and OpenAPI/frontend bundle fingerprinting (KAN-57, KAN-312)."""

from __future__ import annotations

import hashlib
import json
import os
import re
import shutil
import subprocess
from dataclasses import dataclass
from pathlib import Path
from typing import Any

CURRENT_RELEASE_VERSION = os.environ.get("KB_RELEASE_VERSION", "2").strip() or "2"
MAX_SEMVER_LEN = 64
_ASCII_SPACE_ORD = 0x20
_ASCII_DEL_ORD = 0x7F
_C1_MIN_ORD = 0x80
_C1_MAX_ORD = 0x9F
_SURROGATE_MIN_ORD = 0xD800
_SURROGATE_MAX_ORD = 0xDFFF

_STRICT_SEMVER_RE = re.compile(
    r"^(0|[1-9][0-9]*)\.(0|[1-9][0-9]*)\.(0|[1-9][0-9]*)"
    r"(?:-[0-9A-Za-z.-]+)?(?:\+[0-9A-Za-z.-]+)?\Z",
    re.ASCII,
)
_GIT_RELEASE_TAG_RE = re.compile(
    r"^v?(0|[1-9][0-9]*)\.(0|[1-9][0-9]*)\.(0|[1-9][0-9]*)(?:-rc\.[1-9][0-9]*)?\Z",
    re.ASCII,
)


@dataclass(frozen=True)
class BuildInfo:
    """Runtime build metadata and cryptographic bundle signatures."""

    git_commit: str
    build_timestamp: str | None
    openapi_version: str
    version: str
    git_commit_count: int
    openapi_bundle_hash: str | None = None
    frontend_bundle_hash: str | None = None


def resolve_git_commit(cwd: Path | None = None) -> str:
    """Resolve git commit SHA from environment variables or git CLI fallback."""
    env_commit = os.environ.get("KB_GIT_COMMIT") or os.environ.get("GIT_SHA")
    if env_commit and env_commit.strip():
        return env_commit.strip()

    git_bin = shutil.which("git") or "/usr/bin/git"
    try:
        res = subprocess.run(  # noqa: S603
            [git_bin, "rev-parse", "--short=12", "HEAD"],
            cwd=cwd or Path(__file__).resolve().parents[2],
            capture_output=True,
            text=True,
            check=False,
            timeout=5,
        )
        if res.returncode == 0 and res.stdout.strip():
            return res.stdout.strip()
    except (subprocess.SubprocessError, OSError):
        return "unknown"

    return "unknown"


def resolve_git_commit_count(cwd: Path | None = None) -> int:
    """Resolve git commit count from environment variables or git CLI fallback."""
    env_count = os.environ.get("KB_GIT_COMMIT_COUNT")
    if env_count is not None and env_count.strip().isdigit():
        return int(env_count.strip())

    git_bin = shutil.which("git") or "/usr/bin/git"
    try:
        res = subprocess.run(  # noqa: S603
            [git_bin, "rev-list", "--count", "HEAD"],
            cwd=cwd or Path(__file__).resolve().parents[2],
            capture_output=True,
            text=True,
            check=False,
            timeout=5,
        )
        if res.returncode == 0 and res.stdout.strip().isdigit():
            return int(res.stdout.strip())
    except (subprocess.SubprocessError, OSError):
        return 0

    return 0


def _has_control_or_surrogate(value: str) -> bool:
    """Return True when value contains control characters or UTF-16 surrogates."""
    return any(
        ord(ch) < _ASCII_SPACE_ORD
        or ord(ch) == _ASCII_DEL_ORD
        or _C1_MIN_ORD <= ord(ch) <= _C1_MAX_ORD
        or _SURROGATE_MIN_ORD <= ord(ch) <= _SURROGATE_MAX_ORD
        for ch in value
    )


def normalize_semver_tag(raw: str) -> str:
    """Validate and normalize a SemVer tag or version string without a leading 'v'.

    Raises ValueError if the input exceeds 64 characters, contains control or
    UTF-16 surrogate characters, or fails strict SemVer 2.0.0 validation.
    """
    if len(raw) > MAX_SEMVER_LEN:
        msg = f"Version string exceeds maximum length of {MAX_SEMVER_LEN} characters"
        raise ValueError(msg)
    if _has_control_or_surrogate(raw):
        msg = "Version string contains control or UTF-16 surrogate characters"
        raise ValueError(msg)

    candidate = raw.strip().removeprefix("v")
    if not _STRICT_SEMVER_RE.fullmatch(candidate):
        msg = f"Invalid SemVer version string: {candidate!r}"
        raise ValueError(msg)
    return candidate


def _resolve_exact_git_tag(cwd: Path | None = None) -> str | None:
    """Resolve an exact SemVer release tag on HEAD, or None if untagged or non-SemVer."""
    git_bin = shutil.which("git") or "/usr/bin/git"
    try:
        res = subprocess.run(  # noqa: S603
            [git_bin, "describe", "--tags", "--exact-match", "HEAD"],
            cwd=cwd or Path(__file__).resolve().parents[2],
            capture_output=True,
            text=True,
            check=False,
            timeout=5,
        )
    except (subprocess.SubprocessError, OSError):
        return None

    if res.returncode != 0:
        return None

    raw_tag = res.stdout.rstrip("\r\n")
    if (
        not raw_tag
        or len(raw_tag) > MAX_SEMVER_LEN
        or _has_control_or_surrogate(raw_tag)
        or not _GIT_RELEASE_TAG_RE.fullmatch(raw_tag)
    ):
        return None
    return normalize_semver_tag(raw_tag)


def resolve_platform_version(cwd: Path | None = None) -> str:
    """Resolve platform version from KB_VERSION, exact Git tag, or dev fallback."""
    env_ver = os.environ.get("KB_VERSION")
    if env_ver:
        return normalize_semver_tag(env_ver)

    git_tag_ver = _resolve_exact_git_tag(cwd=cwd)
    if git_tag_ver is not None:
        return git_tag_ver

    release_ver = (
        os.environ.get("KB_RELEASE_VERSION", CURRENT_RELEASE_VERSION).strip()
        or CURRENT_RELEASE_VERSION
    )
    commit_count = resolve_git_commit_count(cwd=cwd)
    return f"0.{release_ver}.{commit_count}"


def resolve_build_timestamp() -> str | None:
    """Resolve build timestamp from environment variable or None."""
    ts = os.environ.get("KB_BUILD_TIMESTAMP")
    if ts and ts.strip():
        return ts.strip()
    return None


def compute_openapi_bundle_hash(openapi_doc: dict[str, Any]) -> str:
    """Compute deterministic SHA-256 fingerprint over OpenAPI paths and components."""
    subset = {
        "paths": openapi_doc.get("paths", {}),
        "components": openapi_doc.get("components", {}),
    }
    raw = json.dumps(subset, sort_keys=True, separators=(",", ":"))
    return hashlib.sha256(raw.encode("utf-8")).hexdigest()


def resolve_frontend_bundle_hash(repo_root: Path | None = None) -> str | None:
    """Resolve frontend bundle hash from sri-manifest.json or built index bundle."""
    root = repo_root or Path(__file__).resolve().parents[2]
    dist_dir = root / "kanban" / "web" / "dist"
    if not dist_dir.exists():
        env_dist = os.environ.get("KB_WEB_DIST")
        if env_dist:
            dist_dir = Path(env_dist)

    if not dist_dir.exists():
        return None

    manifest_file = dist_dir / "sri-manifest.json"
    if manifest_file.is_file():
        try:
            content = manifest_file.read_bytes()
            return hashlib.sha256(content).hexdigest()
        except OSError:
            pass

    assets_dir = dist_dir / "assets"
    if assets_dir.is_dir():
        for asset in sorted(assets_dir.glob("index-*.js")):
            try:
                content = asset.read_bytes()
                return hashlib.sha256(content).hexdigest()
            except OSError:
                continue

    return None


def get_build_info(openapi_doc: dict[str, Any] | None = None) -> BuildInfo:
    """Return consolidated BuildInfo snapshot."""
    bundle_hash = compute_openapi_bundle_hash(openapi_doc) if openapi_doc else None
    version = resolve_platform_version()
    commit_count = resolve_git_commit_count()
    return BuildInfo(
        git_commit=resolve_git_commit(),
        build_timestamp=resolve_build_timestamp(),
        openapi_version=version,
        version=version,
        git_commit_count=commit_count,
        openapi_bundle_hash=bundle_hash,
        frontend_bundle_hash=resolve_frontend_bundle_hash(),
    )
