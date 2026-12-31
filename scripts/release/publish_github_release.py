# Copyright 2026 Kanban Platform Contributors
# Apache-2.0 License. See LICENSE for details.
"""Deterministic release asset builder and GitHub Releases API publisher (KAN-835)."""

from __future__ import annotations

import argparse
import gzip
import hashlib
import hmac
import json
import os
import re
import shutil
import subprocess
import sys
import tarfile
import tempfile
import urllib.error
import urllib.parse
import urllib.request
import uuid
from dataclasses import dataclass
from pathlib import Path
from typing import TYPE_CHECKING, Any, Final

from scripts.release.compute_release_tags import (
    DEFAULT_DOCKERHUB_NAMESPACE,
    DEFAULT_REPOSITORY_NAME,
    DOCKERFILE_STAGES,
    ReleaseTagPlan,
    SemVerTag,
    compute_release_tags,
    list_existing_semver_tags,
    parse_semver_tag,
    strip_tag_ref_prefix,
)

if TYPE_CHECKING:
    from collections.abc import Callable, Iterable, Sequence

DEFAULT_GITHUB_OWNER: Final[str] = "ThumbsUp-HQ"
DEFAULT_GITHUB_REPO: Final[str] = "kanban"
DEFAULT_RELEASES_API_URL: Final[str] = (
    f"https://api.github.com/repos/{DEFAULT_GITHUB_OWNER}/{DEFAULT_GITHUB_REPO}/releases"
)
ALLOWED_GITHUB_API_HOSTS: Final[frozenset[str]] = frozenset(
    {"api.github.com", "uploads.github.com"}
)
ALLOWED_REDIRECT_HOSTS: Final[frozenset[str]] = ALLOWED_GITHUB_API_HOSTS | frozenset(
    {"objects.githubusercontent.com", "release-assets.githubusercontent.com"}
)
DEFAULT_TIMEOUT_SECONDS: Final[float] = 30.0
MAX_RESPONSE_BYTES: Final[int] = 16 * 1024 * 1024
COSIGN_IMAGE: Final[str] = (
    "ghcr.io/sigstore/cosign/cosign:v2.4.1"
    "@sha256:b03690aa52bfe94054187142fba24dc54137650682810633901767d8a3e15b31"
)
DEFAULT_PUB_KEY_PATH: Final[Path] = Path("cosign.pub")
_FORBIDDEN_SECRET_SUFFIXES: Final[tuple[str, ...]] = (".pem", ".key", ".p12", ".pfx")
_FORBIDDEN_SECRET_NAMES: Final[frozenset[str]] = frozenset({"keyring.json"})
_ASCII_SPACE_ORD: Final[int] = 0x20
_ASCII_DEL_ORD: Final[int] = 0x7F
_SHA256SUMS_PARTS: Final[int] = 2
_HTTP_NOT_FOUND: Final[int] = 404
_REPO_SLUG_RE: Final[re.Pattern[str]] = re.compile(r"^[A-Za-z0-9][A-Za-z0-9._-]{0,127}\Z", re.ASCII)
_BEARER_RE: Final[re.Pattern[str]] = re.compile(
    r"((?:Bearer|token)\s+)[A-Za-z0-9._~+/=-]+", re.IGNORECASE
)
_COMMIT_TYPE_BUCKETS: Final[tuple[tuple[str, tuple[str, ...]], ...]] = (
    ("Features", ("feat",)),
    ("Bug Fixes", ("fix",)),
    ("Security", ("security", "sec")),
    ("Performance", ("perf",)),
    ("Documentation", ("docs",)),
    ("CI, Build & Maintenance", ("ci", "build", "chore", "refactor", "test")),
)
_CONVENTIONAL_PREFIX_RE: Final[re.Pattern[str]] = re.compile(
    r"^([a-zA-Z]+)(?:\([^)]+\))?(!)?:\s*(.+)\Z"
)


class ReleaseBundleError(RuntimeError):
    """Raised when deterministic release bundle generation fails validation."""


class ReleasePublishError(RuntimeError):
    """Raised when GitHub Releases API validation, safety checks, or HTTP calls fail."""

    def __init__(self, message: str, *, status_code: int | None = None, body: str = "") -> None:
        """Initialize release publish error with optional HTTP status and scrubbed body."""
        super().__init__(message)
        self.status_code = status_code
        self.body = body


@dataclass(frozen=True, slots=True)
class ReleaseArtifacts:
    """Paths and cryptographic metadata for a staged release asset bundle."""

    tag: str
    version: str
    output_dir: Path
    sbom_path: Path
    openapi_path: Path
    compose_bundle_path: Path
    checksums_path: Path
    notes_path: Path
    openapi_bundle_hash: str
    alembic_head: str
    checksums: dict[str, str]
    release_notes: str
    sigstore_bundle_path: Path | None = None

    @property
    def upload_paths(self) -> tuple[Path, ...]:
        """Return the deterministic release assets uploaded to GitHub Releases."""
        base = (
            self.sbom_path,
            self.openapi_path,
            self.compose_bundle_path,
            self.checksums_path,
        )
        if self.sigstore_bundle_path is not None:
            return (*base, self.sigstore_bundle_path)
        return base


@dataclass(frozen=True, slots=True)
class _HttpRequestOptions:
    """Internal HTTP request specification for GitHub API calls."""

    url: str
    method: str
    token: str
    data: bytes | None = None
    headers: dict[str, str] | None = None
    timeout: float = DEFAULT_TIMEOUT_SECONDS


@dataclass(frozen=True, slots=True)
class _ReleasePublishContext:
    """Internal validated context for publishing or reconciling a GitHub Release."""

    artifacts: ReleaseArtifacts
    prerelease: bool
    token: str
    owner: str
    repo: str
    base_releases_url: str
    target_commitish: str | None
    allow_idempotent_retry: bool
    timeout: float


def scrub_secrets(text: str, secrets: Iterable[str] = ()) -> str:
    """Redact GITHUB_RELEASE_TOKEN, Bearer headers, and token strings from output."""
    cleaned = _BEARER_RE.sub(r"\1[REDACTED]", text)
    for secret in secrets:
        if secret:
            cleaned = "[REDACTED]".join(cleaned.split(secret))
    return cleaned


def _sanitize_ascii_dashes(text: str) -> str:
    """Replace Unicode em-dashes and en-dashes with plain ASCII hyphens."""
    return text.replace("\u2014", "-").replace("\u2013", "-")


def _sanitize_commit_subject(subject: str) -> str:
    """Sanitize commit subject lines for safe Markdown release notes rendering."""
    cleaned = _sanitize_ascii_dashes(subject)
    cleaned = "".join(
        " " if ord(ch) < _ASCII_SPACE_ORD or ord(ch) == _ASCII_DEL_ORD else ch for ch in cleaned
    )
    cleaned = " ".join(cleaned.split())
    return cleaned.replace("<", "&lt;").replace(">", "&gt;").replace("`", "'")


def _is_forbidden_secret_filename(filename: str) -> bool:
    """Return True if a filename matches sensitive credential or key patterns."""
    lower = filename.lower()
    if lower.startswith(".env") or lower in _FORBIDDEN_SECRET_NAMES:
        return True
    return lower.endswith(_FORBIDDEN_SECRET_SUFFIXES)


def validate_github_api_url(url: str) -> str:
    """Validate that a GitHub API/upload URL uses HTTPS on an allowlisted GitHub host."""
    if not url.strip():
        msg = "GitHub API URL must be a non-empty string."
        raise ReleasePublishError(msg)
    if any(ord(ch) <= _ASCII_SPACE_ORD or ord(ch) == _ASCII_DEL_ORD for ch in url):
        msg = "GitHub API URL contains control characters or whitespace."
        raise ReleasePublishError(msg)

    parsed = urllib.parse.urlsplit(url)
    if parsed.scheme != "https":
        msg = f"Refusing non-HTTPS GitHub API URL: {url!r}"
        raise ReleasePublishError(msg)
    if parsed.username is not None or parsed.password is not None:
        msg = "Refusing GitHub API URL with embedded userinfo."
        raise ReleasePublishError(msg)
    if parsed.port is not None:
        msg = "Refusing GitHub API URL with non-standard port."
        raise ReleasePublishError(msg)
    hostname = (parsed.hostname or "").lower()
    if hostname not in ALLOWED_GITHUB_API_HOSTS:
        msg = (
            f"Refusing non-GitHub API host {hostname!r}; "
            f"allowed hosts: {sorted(ALLOWED_GITHUB_API_HOSTS)}"
        )
        raise ReleasePublishError(msg)
    return url


def _validate_repo_slug(value: str, label: str) -> str:
    cleaned = value.strip()
    if not _REPO_SLUG_RE.fullmatch(cleaned):
        msg = f"Invalid GitHub {label} {value!r}."
        raise ReleasePublishError(msg)
    return cleaned


def _resolve_git_commit_timestamp(repo_root: Path) -> str | None:
    env_ts = os.environ.get("KB_BUILD_TIMESTAMP", "").strip()
    if env_ts:
        return env_ts
    git_bin = shutil.which("git") or "/usr/bin/git"
    try:
        proc = subprocess.run(  # noqa: S603
            [git_bin, "show", "-s", "--format=%cI", "HEAD"],
            cwd=repo_root,
            capture_output=True,
            text=True,
            check=False,
            timeout=5,
        )
        if proc.returncode == 0 and proc.stdout.strip():
            return proc.stdout.strip()
    except (subprocess.SubprocessError, OSError):
        return None
    return None


def _resolve_git_head_sha(repo_root: Path) -> str | None:
    git_bin = shutil.which("git") or "/usr/bin/git"
    try:
        proc = subprocess.run(  # noqa: S603
            [git_bin, "rev-parse", "HEAD"],
            cwd=repo_root,
            capture_output=True,
            text=True,
            check=False,
            timeout=5,
        )
        if proc.returncode == 0 and proc.stdout.strip():
            return proc.stdout.strip()
    except (subprocess.SubprocessError, OSError):
        return None
    return None


def resolve_alembic_head(repo_root: Path) -> str:
    """Resolve the single Alembic head migration revision ID offline."""
    # Lazy import keeps --from-dir upload mode zero-dependency stdlib-only.
    from alembic.config import Config  # noqa: PLC0415
    from alembic.script import ScriptDirectory  # noqa: PLC0415

    ini_candidates = (repo_root / "database" / "alembic.ini", repo_root / "alembic.ini")
    ini_path = next((p for p in ini_candidates if p.is_file()), None)
    if ini_path is None:
        msg = f"Alembic configuration not found under {repo_root}."
        raise ReleaseBundleError(msg)

    cfg = Config(str(ini_path))
    if ini_path == repo_root / "alembic.ini":
        cfg.set_main_option("script_location", str(repo_root / "database" / "migrations"))
    script_dir = ScriptDirectory.from_config(cfg)
    heads = list(script_dir.get_heads())
    if len(heads) != 1:
        msg = f"Expected exactly 1 Alembic head revision, found {heads}."
        raise ReleaseBundleError(msg)
    return str(heads[0])


def _write_deterministic_sbom(
    parsed_tag: SemVerTag,
    repo_root: Path,
    dest_path: Path,
) -> None:
    # Lazy import keeps --from-dir upload mode zero-dependency stdlib-only.
    from kanban.ops.sbom import PLATFORM_SLUG, generate_cyclonedx_1_5  # noqa: PLC0415

    serial_uuid = uuid.uuid5(
        uuid.NAMESPACE_URL,
        (
            f"https://github.com/{DEFAULT_GITHUB_OWNER}/{DEFAULT_GITHUB_REPO}"
            f"/releases/tag/{parsed_tag.raw}"
        ),
    )
    prev_version = os.environ.get("KB_VERSION")
    os.environ["KB_VERSION"] = parsed_tag.version
    try:
        sbom_doc = generate_cyclonedx_1_5(serial_number=f"urn:uuid:{serial_uuid}")
    finally:
        if prev_version is None:
            os.environ.pop("KB_VERSION", None)
        else:
            os.environ["KB_VERSION"] = prev_version

    metadata = sbom_doc.setdefault("metadata", {})
    commit_ts = _resolve_git_commit_timestamp(repo_root)
    if commit_ts is not None:
        metadata["timestamp"] = commit_ts
    tools = metadata.get("tools")
    if isinstance(tools, list):
        for tool in tools:
            if isinstance(tool, dict):
                tool["version"] = parsed_tag.version
    component = metadata.get("component")
    if isinstance(component, dict):
        component["version"] = parsed_tag.version
        component["purl"] = f"pkg:generic/{PLATFORM_SLUG}@{parsed_tag.version}"

    dest_path.write_text(
        json.dumps(sbom_doc, indent=2, sort_keys=True) + "\n",
        encoding="utf-8",
    )


def _write_deterministic_openapi(
    parsed_tag: SemVerTag,
    dest_path: Path,
) -> str:
    # Lazy import keeps --from-dir upload mode zero-dependency stdlib-only.
    from kanban.ops.build_info import compute_openapi_bundle_hash  # noqa: PLC0415
    from kanban.tools.export_openapi import export_openapi  # noqa: PLC0415

    prev_version = os.environ.get("KB_VERSION")
    os.environ["KB_VERSION"] = parsed_tag.version
    try:
        raw_json = export_openapi()
    finally:
        if prev_version is None:
            os.environ.pop("KB_VERSION", None)
        else:
            os.environ["KB_VERSION"] = prev_version

    doc = json.loads(raw_json)
    if not isinstance(doc, dict):
        msg = "Exported OpenAPI schema must be a JSON object."
        raise ReleaseBundleError(msg)
    info = doc.setdefault("info", {})
    if isinstance(info, dict):
        info["version"] = parsed_tag.version
        bundle_hash = str(info.get("x-openapi-bundle-hash") or compute_openapi_bundle_hash(doc))
        info["x-openapi-bundle-hash"] = bundle_hash
    else:
        bundle_hash = compute_openapi_bundle_hash(doc)

    dest_path.write_text(
        json.dumps(doc, indent=2, sort_keys=True) + "\n",
        encoding="utf-8",
    )
    return bundle_hash


def _assert_safe_repo_path(path: Path, resolved_root: Path, *, kind: str = "file") -> None:
    """Reject symlinks and paths escaping the repository root."""
    if path.is_symlink():
        msg = f"Refusing symlink {kind} in compose bundle: {path}"
        raise ReleaseBundleError(msg)
    if path.exists() and not path.resolve().is_relative_to(resolved_root):
        msg = f"Refusing path escaping repository root: {path}"
        raise ReleaseBundleError(msg)


def _collect_caddy_files(repo_root: Path, resolved_root: Path) -> list[Path]:
    found: list[Path] = []
    for caddy_path in (
        repo_root / "deploy" / "compose" / "Caddyfile",
        repo_root / "deploy" / "caddy" / "Caddyfile",
    ):
        _assert_safe_repo_path(caddy_path, resolved_root)
        if caddy_path.is_file():
            found.append(caddy_path)
    if not found:
        msg = "Missing Caddyfile under deploy/compose/Caddyfile or deploy/caddy/Caddyfile."
        raise ReleaseBundleError(msg)
    return found


def _collect_seccomp_files(repo_root: Path, resolved_root: Path) -> list[Path]:
    seccomp_dir = repo_root / "deploy" / "seccomp"
    _assert_safe_repo_path(seccomp_dir, resolved_root, kind="directory")
    if not seccomp_dir.is_dir():
        msg = f"Missing required seccomp directory: {seccomp_dir}"
        raise ReleaseBundleError(msg)

    seccomp_files: list[Path] = []
    for root_str, dirnames, filenames in os.walk(seccomp_dir, followlinks=False):
        root_path = Path(root_str)
        for dirname in dirnames:
            _assert_safe_repo_path(root_path / dirname, resolved_root, kind="directory")
        for fname in filenames:
            fpath = root_path / fname
            _assert_safe_repo_path(fpath, resolved_root)
            if _is_forbidden_secret_filename(fname):
                rel_posix = fpath.relative_to(repo_root).as_posix()
                msg = f"Refusing secret material in compose bundle: {rel_posix}"
                raise ReleaseBundleError(msg)
            if fpath.is_file():
                seccomp_files.append(fpath)
    if not seccomp_files:
        msg = f"No regular files found under {seccomp_dir}."
        raise ReleaseBundleError(msg)
    return seccomp_files


def collect_compose_bundle_files(repo_root: Path) -> list[tuple[Path, str]]:
    """Collect and validate files for the deterministic production Compose tarball."""
    resolved_root = repo_root.resolve()
    candidates: list[Path] = []

    for req in (
        repo_root / "deploy" / "compose" / "docker-compose.yml",
        repo_root / "docs" / "PROMOTION_AND_BACKUP.md",
    ):
        _assert_safe_repo_path(req, resolved_root)
        if not req.is_file():
            msg = f"Missing required compose bundle file: {req}"
            raise ReleaseBundleError(msg)
        candidates.append(req)

    init_db = repo_root / "deploy" / "compose" / "init-db-roles.sh"
    _assert_safe_repo_path(init_db, resolved_root)
    if init_db.is_file():
        candidates.append(init_db)

    candidates.extend(_collect_caddy_files(repo_root, resolved_root))
    candidates.extend(_collect_seccomp_files(repo_root, resolved_root))

    entries: list[tuple[Path, str]] = []
    seen_arcnames: set[str] = set()
    for src in candidates:
        rel = src.relative_to(repo_root)
        arcname = rel.as_posix()
        if (
            "secrets" in rel.parts
            or arcname.startswith("deploy/secrets")
            or _is_forbidden_secret_filename(src.name)
        ):
            msg = f"Refusing secret material in compose bundle: {arcname}"
            raise ReleaseBundleError(msg)
        if arcname not in seen_arcnames:
            seen_arcnames.add(arcname)
            entries.append((src, arcname))

    entries.sort(key=lambda item: item[1])
    return entries


def write_deterministic_compose_bundle(*, repo_root: Path, dest_path: Path) -> None:
    """Write a normalized (`mtime=0`, `uid=0`, `gid=0`) deterministic compose tarball."""
    entries = collect_compose_bundle_files(repo_root)
    with (
        dest_path.open("wb") as raw_fh,
        gzip.GzipFile(filename="", fileobj=raw_fh, mode="wb", mtime=0, compresslevel=9) as gz_fh,
        tarfile.open(fileobj=gz_fh, mode="w", dereference=False) as tf,
    ):
        for src_path, arcname in entries:
            data = src_path.read_bytes()
            info = tarfile.TarInfo(name=arcname)
            info.size = len(data)
            info.mtime = 0
            info.uid = 0
            info.gid = 0
            info.uname = "root"
            info.gname = "root"
            info.mode = 0o755 if arcname.endswith(".sh") else 0o644
            with src_path.open("rb") as src_fh:
                tf.addfile(info, fileobj=src_fh)


def _sha256_file(path: Path) -> str:
    digest = hashlib.sha256()
    with path.open("rb") as fh:
        for chunk in iter(lambda: fh.read(65536), b""):
            digest.update(chunk)
    return digest.hexdigest()


def _find_previous_semver_tag(
    target: SemVerTag,
    history: Sequence[SemVerTag],
) -> SemVerTag | None:
    if not target.prerelease:
        earlier_stable = [t for t in history if not t.prerelease and t < target]
        if earlier_stable:
            return max(earlier_stable)
    earlier_any = [t for t in history if t < target]
    return max(earlier_any) if earlier_any else None


def _collect_commits_since_tag(
    repo_root: Path,
    previous_tag: SemVerTag | None,
) -> list[tuple[str, str]]:
    git_bin = shutil.which("git") or "/usr/bin/git"
    rev_range = f"{previous_tag.raw}..HEAD" if previous_tag is not None else "HEAD"
    try:
        proc = subprocess.run(  # noqa: S603
            [git_bin, "log", "--no-merges", "--max-count=200", "--format=%h%x00%s", rev_range],
            cwd=repo_root,
            capture_output=True,
            text=True,
            check=False,
            timeout=10,
        )
    except (subprocess.SubprocessError, OSError):
        return []
    if proc.returncode != 0:
        return []

    commits: list[tuple[str, str]] = []
    for line in proc.stdout.splitlines():
        if "\x00" not in line:
            continue
        short_sha, subject = line.split("\x00", 1)
        clean_subject = _sanitize_commit_subject(subject)
        if short_sha.strip() and clean_subject:
            commits.append((short_sha.strip(), clean_subject))
    return commits


def _categorize_commits(commits: Sequence[tuple[str, str]]) -> dict[str, list[str]]:
    buckets: dict[str, list[str]] = {label: [] for label, _ in _COMMIT_TYPE_BUCKETS}
    buckets["Other Changes"] = []

    for short_sha, raw_subject in commits:
        subject = _sanitize_commit_subject(raw_subject)
        if not subject:
            continue
        match = _CONVENTIONAL_PREFIX_RE.fullmatch(subject)
        assigned = "Other Changes"
        if match is not None:
            ctype = match.group(1).lower()
            for label, prefixes in _COMMIT_TYPE_BUCKETS:
                if ctype in prefixes:
                    assigned = label
                    break
        buckets[assigned].append(f"- `{short_sha}` {subject}")
    return {label: items for label, items in buckets.items() if items}


@dataclass(frozen=True, slots=True)
class ReleaseNotesContext:
    """Inputs for rendering ASCII-only Markdown release notes."""

    plan: ReleaseTagPlan
    commits: Sequence[tuple[str, str]]
    previous_tag: SemVerTag | None
    alembic_head: str
    openapi_bundle_hash: str
    checksums: dict[str, str]


def render_release_notes(ctx: ReleaseNotesContext) -> str:
    """Render ASCII-hyphen-only Markdown release notes."""
    lines: list[str] = [f"# 👍kanban {ctx.plan.tag}", ""]
    if ctx.plan.prerelease:
        lines.extend(
            [
                (
                    "> **Pre-release Candidate:** This tag is a release candidate (`-rc.N`). "
                    "Floating `:latest` container tags are not updated."
                ),
                "",
            ]
        )

    lines.extend(
        [
            "## Release Provenance",
            f"- **Version (`KB_VERSION`):** `{ctx.plan.version}`",
            f"- **Alembic Head Revision:** `{ctx.alembic_head}`",
            (
                "- **OpenAPI 3.1 Bundle Hash (`x-openapi-bundle-hash`):** "
                f"`{ctx.openapi_bundle_hash}`"
            ),
            "",
            "## Multi-Target Docker Hub Images",
            "```bash",
        ]
    )
    lines.extend(f"docker pull {ctx.plan.stage_tags[stage][0]}" for stage in DOCKERFILE_STAGES)
    lines.extend(["```", ""])

    since_label = f"`{ctx.previous_tag.raw}`" if ctx.previous_tag is not None else "initial commit"
    lines.append(f"## Changes Since {since_label}")
    categorized = _categorize_commits(ctx.commits)
    if categorized:
        for heading, items in categorized.items():
            lines.append(f"### {heading}")
            lines.extend(items)
            lines.append("")
    else:
        lines.extend(["- No new commits recorded in range.", ""])

    lines.extend(
        [
            "## Cryptographic Verification",
            "Download all release assets and `SHA256SUMS.txt`, then verify checksums:",
            "```bash",
            "sha256sum -c SHA256SUMS.txt",
            f"tar -tzf thumbs-up-kanban-{ctx.plan.tag}-compose-bundle.tar.gz",
            "```",
            "",
            "| Asset | SHA-256 |",
            "| :--- | :--- |",
        ]
    )
    lines.extend(
        f"| `{filename}` | `{ctx.checksums[filename]}` |" for filename in sorted(ctx.checksums)
    )
    lines.append("")

    rendered = _sanitize_ascii_dashes("\n".join(lines))
    if "\u2014" in rendered or "\u2013" in rendered:  # pragma: no cover
        msg = "Release notes contained forbidden Unicode dash characters."
        raise ReleaseBundleError(msg)
    return rendered


def build_release_artifacts(  # noqa: PLR0913
    raw_tag: str,
    *,
    output_dir: Path,
    namespace: str = DEFAULT_DOCKERHUB_NAMESPACE,
    repository: str = DEFAULT_REPOSITORY_NAME,
    repo_root: Path | None = None,
    existing_tags: Iterable[str | SemVerTag] | None = None,
) -> ReleaseArtifacts:
    """Build deterministic SBOM, OpenAPI, Compose bundle, SHA256SUMS.txt, and notes."""
    parsed_tag = parse_semver_tag(raw_tag)
    root = (repo_root or Path(__file__).resolve().parents[2]).resolve()
    plan = compute_release_tags(
        parsed_tag.raw,
        namespace=namespace,
        repository=repository,
        existing_tags=existing_tags,
        cwd=root,
    )

    output_dir.mkdir(parents=True, exist_ok=True)
    sbom_path = output_dir / f"thumbs-up-kanban-{parsed_tag.raw}-sbom.cdx.json"
    openapi_path = output_dir / f"thumbs-up-kanban-{parsed_tag.raw}-openapi.json"
    compose_bundle_path = output_dir / f"thumbs-up-kanban-{parsed_tag.raw}-compose-bundle.tar.gz"
    checksums_path = output_dir / "SHA256SUMS.txt"
    notes_path = output_dir / "release-notes.md"

    _write_deterministic_sbom(parsed_tag, root, sbom_path)
    openapi_bundle_hash = _write_deterministic_openapi(parsed_tag, openapi_path)
    write_deterministic_compose_bundle(repo_root=root, dest_path=compose_bundle_path)
    alembic_head = resolve_alembic_head(root)

    asset_paths = sorted(
        [sbom_path, openapi_path, compose_bundle_path],
        key=lambda p: p.name,
    )
    checksums: dict[str, str] = {}
    sum_lines: list[str] = []
    for asset in asset_paths:
        digest = _sha256_file(asset)
        checksums[asset.name] = digest
        sum_lines.append(f"{digest}  {asset.name}")
    checksums_path.write_text("\n".join(sum_lines) + "\n", encoding="utf-8")

    history = (
        [t if isinstance(t, SemVerTag) else parse_semver_tag(t) for t in existing_tags]
        if existing_tags is not None
        else list_existing_semver_tags(cwd=root)
    )
    previous_tag = _find_previous_semver_tag(parsed_tag, history)
    commits = _collect_commits_since_tag(root, previous_tag)
    release_notes = render_release_notes(
        ReleaseNotesContext(
            plan=plan,
            commits=commits,
            previous_tag=previous_tag,
            alembic_head=alembic_head,
            openapi_bundle_hash=openapi_bundle_hash,
            checksums=checksums,
        )
    )
    notes_path.write_text(release_notes, encoding="utf-8")

    return ReleaseArtifacts(
        tag=parsed_tag.raw,
        version=parsed_tag.version,
        output_dir=output_dir,
        sbom_path=sbom_path,
        openapi_path=openapi_path,
        compose_bundle_path=compose_bundle_path,
        checksums_path=checksums_path,
        notes_path=notes_path,
        openapi_bundle_hash=openapi_bundle_hash,
        alembic_head=alembic_head,
        checksums=checksums,
        release_notes=release_notes,
    )


def _load_required_sigstore_bundle(staging_dir: Path) -> Path:
    """Validate and return required SHA256SUMS.txt.sigstore.json from staging_dir."""
    sigstore_bundle_path = staging_dir / "SHA256SUMS.txt.sigstore.json"
    if sigstore_bundle_path.is_symlink():
        msg = f"Refusing symlink Sigstore bundle: {sigstore_bundle_path}"
        raise ReleaseBundleError(msg)
    if not sigstore_bundle_path.is_file():
        msg = f"Missing required staged Sigstore bundle: {sigstore_bundle_path}"
        raise ReleaseBundleError(msg)
    try:
        parsed_bundle = json.loads(sigstore_bundle_path.read_text(encoding="utf-8"))
    except (OSError, UnicodeDecodeError, json.JSONDecodeError) as exc:
        msg = f"Invalid Sigstore bundle JSON in {sigstore_bundle_path}: {exc}"
        raise ReleaseBundleError(msg) from exc
    if not isinstance(parsed_bundle, dict) or not parsed_bundle:
        msg = f"Sigstore bundle must be a non-empty JSON object: {sigstore_bundle_path}"
        raise ReleaseBundleError(msg)
    return sigstore_bundle_path


def load_staged_artifacts(raw_tag: str, *, staging_dir: Path) -> ReleaseArtifacts:
    """Load and verify previously staged release artifacts from disk."""
    parsed_tag = parse_semver_tag(raw_tag)
    sbom_path = staging_dir / f"thumbs-up-kanban-{parsed_tag.raw}-sbom.cdx.json"
    openapi_path = staging_dir / f"thumbs-up-kanban-{parsed_tag.raw}-openapi.json"
    compose_bundle_path = staging_dir / f"thumbs-up-kanban-{parsed_tag.raw}-compose-bundle.tar.gz"
    checksums_path = staging_dir / "SHA256SUMS.txt"
    notes_path = staging_dir / "release-notes.md"
    sigstore_path = staging_dir / "SHA256SUMS.txt.sigstore.json"

    for required in (
        sbom_path,
        openapi_path,
        compose_bundle_path,
        checksums_path,
        notes_path,
        sigstore_path,
    ):
        if required.is_symlink():
            msg = f"Refusing symlink staged release artifact: {required}"
            raise ReleaseBundleError(msg)
        if not required.is_file():
            msg = f"Missing staged release artifact: {required}"
            raise ReleaseBundleError(msg)

    checksums: dict[str, str] = {}
    for line in checksums_path.read_text(encoding="utf-8").splitlines():
        stripped = line.strip()
        if not stripped:
            continue
        parts = stripped.split("  ", 1)
        if len(parts) != _SHA256SUMS_PARTS:
            msg = f"Malformed SHA256SUMS.txt line: {line!r}"
            raise ReleaseBundleError(msg)
        checksums[parts[1]] = parts[0]

    for asset in (sbom_path, openapi_path, compose_bundle_path):
        actual = _sha256_file(asset)
        expected = checksums.get(asset.name)
        if expected != actual:
            msg = f"Checksum mismatch for staged artifact {asset.name}: {actual} != {expected}"
            raise ReleaseBundleError(msg)

    openapi_doc = json.loads(openapi_path.read_text(encoding="utf-8"))
    info = openapi_doc.get("info", {}) if isinstance(openapi_doc, dict) else {}
    openapi_bundle_hash = str(info.get("x-openapi-bundle-hash", ""))
    notes_text = _sanitize_ascii_dashes(notes_path.read_text(encoding="utf-8"))

    resolved_sigstore = _load_required_sigstore_bundle(staging_dir)

    return ReleaseArtifacts(
        tag=parsed_tag.raw,
        version=parsed_tag.version,
        output_dir=staging_dir,
        sbom_path=sbom_path,
        openapi_path=openapi_path,
        compose_bundle_path=compose_bundle_path,
        checksums_path=checksums_path,
        notes_path=notes_path,
        openapi_bundle_hash=openapi_bundle_hash,
        alembic_head="staged",
        checksums=checksums,
        release_notes=notes_text,
        sigstore_bundle_path=resolved_sigstore,
    )


class NoRedirectHandler(urllib.request.HTTPRedirectHandler):
    """Validate redirects strictly and strip Authorization cross-origin."""

    def redirect_request(  # noqa: PLR0913, PLR0917
        self,
        req: urllib.request.Request,
        fp: object,
        code: int,
        msg: str,
        headers: object,
        newurl: str,
    ) -> urllib.request.Request | None:
        """Allow only HTTPS redirects to GitHub hosts and strip Authorization cross-origin."""
        _ = (fp, code, msg, headers)
        if not newurl.strip() or any(
            ord(ch) <= _ASCII_SPACE_ORD or ord(ch) == _ASCII_DEL_ORD for ch in newurl
        ):
            err_msg = "Refusing malformed HTTP redirect URL."
            raise ReleasePublishError(err_msg)
        parsed = urllib.parse.urlsplit(newurl)
        new_host = (parsed.hostname or "").lower()
        if (
            parsed.scheme != "https"
            or parsed.username is not None
            or parsed.password is not None
            or parsed.port is not None
            or new_host not in ALLOWED_REDIRECT_HOSTS
        ):
            err_msg = (
                f"Refusing HTTP redirect to untrusted target {parsed.scheme}://{new_host!r}."
            )
            raise ReleasePublishError(err_msg)
        orig_host = (urllib.parse.urlsplit(req.full_url).hostname or "").lower()
        new_headers = dict(req.header_items())
        if new_host != orig_host:
            new_headers = {k: v for k, v in new_headers.items() if k.lower() != "authorization"}
        return urllib.request.Request(  # noqa: S310
            newurl,
            data=req.data,
            method=req.get_method(),
            headers=new_headers,
        )


def _request_bytes(opts: _HttpRequestOptions) -> tuple[int, bytes]:
    validated_url = validate_github_api_url(opts.url)
    req_headers: dict[str, str] = {
        "Accept": "application/vnd.github+json",
        "Authorization": f"Bearer {opts.token}",
        "X-GitHub-Api-Version": "2022-11-28",
        "User-Agent": "thumbs-up-kanban-release-publisher/1.0",
    }
    if opts.headers:
        req_headers.update(opts.headers)

    req = urllib.request.Request(  # noqa: S310
        validated_url,
        data=opts.data,
        method=opts.method,
        headers=req_headers,
    )
    secrets = (opts.token,)
    opener = urllib.request.build_opener(NoRedirectHandler())
    try:
        with opener.open(req, timeout=opts.timeout) as resp:
            data = bytes(resp.read(MAX_RESPONSE_BYTES + 1))
            if len(data) > MAX_RESPONSE_BYTES:
                msg = f"GitHub API response exceeded {MAX_RESPONSE_BYTES} bytes."
                raise ReleasePublishError(msg)
            return int(resp.status), data
    except urllib.error.HTTPError as exc:
        err_body = ""
        try:
            err_body = exc.read(MAX_RESPONSE_BYTES).decode("utf-8", errors="replace")
        except OSError:
            err_body = ""
        scrubbed_body = scrub_secrets(err_body, secrets)[:500]
        scrubbed_reason = scrub_secrets(str(exc), secrets)
        msg = (
            f"GitHub API {opts.method} {validated_url} failed with HTTP {exc.code}: "
            f"{scrubbed_reason} {scrubbed_body}".strip()
        )
        raise ReleasePublishError(msg, status_code=int(exc.code), body=scrubbed_body) from None
    except urllib.error.URLError as exc:
        reason = scrub_secrets(str(exc.reason), secrets)
        msg = f"GitHub API {opts.method} {validated_url} network error: {reason}"
        raise ReleasePublishError(msg) from None


def _request_json(
    opts: _HttpRequestOptions,
    *,
    payload: dict[str, Any] | None = None,
) -> dict[str, Any]:
    raw_data = json.dumps(payload).encode("utf-8") if payload is not None else None
    headers = {"Content-Type": "application/json"} if payload is not None else None
    _status, body = _request_bytes(
        _HttpRequestOptions(
            url=opts.url,
            method=opts.method,
            token=opts.token,
            data=raw_data,
            headers=headers,
            timeout=opts.timeout,
        )
    )
    if not body.strip():
        return {}
    parsed = json.loads(body.decode("utf-8"))
    if not isinstance(parsed, dict):
        msg = f"Unexpected non-object JSON response from {opts.url}."
        raise ReleasePublishError(msg)
    return parsed


def _content_type_for_asset(path: Path) -> str:
    if path.name.endswith(".json"):
        return "application/json"
    if path.name.endswith(".tar.gz"):
        return "application/gzip"
    return "text/plain; charset=utf-8"


def _upload_asset(
    upload_url_template: str,
    asset_path: Path,
    *,
    token: str,
    timeout: float,
) -> dict[str, Any]:
    base_upload_url = upload_url_template.split("{", 1)[0]
    encoded_name = urllib.parse.quote(asset_path.name, safe="")
    separator = "&" if "?" in base_upload_url else "?"
    upload_url = f"{base_upload_url}{separator}name={encoded_name}"
    validate_github_api_url(upload_url)
    _status, body = _request_bytes(
        _HttpRequestOptions(
            url=upload_url,
            method="POST",
            token=token,
            data=asset_path.read_bytes(),
            headers={"Content-Type": _content_type_for_asset(asset_path)},
            timeout=timeout,
        )
    )
    if not body.strip():
        return {}
    parsed = json.loads(body.decode("utf-8"))
    return parsed if isinstance(parsed, dict) else {}


def verify_sigstore_bundle(
    checksums_path: Path,
    sigstore_bundle_path: Path,
    *,
    pub_key_path: Path | None = None,
    timeout: float = 60.0,
    runner: Callable[..., subprocess.CompletedProcess[str]] | None = None,
) -> None:
    """Verify SHA256SUMS.txt.sigstore.json offline/online via SHA256-pinned Cosign container."""
    resolved_key = pub_key_path or (Path(__file__).resolve().parents[2] / DEFAULT_PUB_KEY_PATH)
    if (
        checksums_path.is_symlink()
        or sigstore_bundle_path.is_symlink()
        or resolved_key.is_symlink()
    ):
        msg = "Refusing symlink input to cosign verify-blob."
        raise ReleasePublishError(msg)
    if not resolved_key.is_file():
        msg = f"Cosign public key not found: {resolved_key}"
        raise ReleasePublishError(msg)
    work_dir = checksums_path.resolve().parent
    bundle_dir = sigstore_bundle_path.resolve().parent
    key_abs = resolved_key.resolve()
    cmd = [
        "docker",
        "run",
        "--rm",
        "--security-opt=no-new-privileges:true",
        "--cap-drop=ALL",
        "--pids-limit=128",
        "--read-only",
        "--tmpfs",
        "/tmp:rw,noexec,nosuid,nodev,size=64m",  # noqa: S108  # Isolated container tmpfs
        "-v",
        f"{work_dir}:/work:ro",
        "-v",
        f"{bundle_dir}:/bundle:ro",
        "-v",
        f"{key_abs.parent}:/key:ro",
        COSIGN_IMAGE,
        "verify-blob",
        "--key",
        f"/key/{key_abs.name}",
        "--bundle",
        f"/bundle/{sigstore_bundle_path.name}",
        f"/work/{checksums_path.name}",
    ]
    exec_fn = runner or subprocess.run
    try:
        proc = exec_fn(
            cmd,
            capture_output=True,
            text=True,
            timeout=timeout,
            check=False,
        )
    except (subprocess.SubprocessError, OSError) as exc:
        msg = f"Failed to execute cosign verify-blob: {exc}"
        raise ReleasePublishError(msg) from exc
    if proc.returncode != 0:
        detail = (proc.stderr or proc.stdout or "").strip()[:300]
        msg = f"cosign verify-blob failed (exit {proc.returncode}): {detail}"
        raise ReleasePublishError(msg)


def _asset_download_url(asset: dict[str, Any], ctx: _ReleasePublishContext, name: str) -> str:
    asset_url = str(asset.get("url") or "")
    if asset_url:
        return asset_url
    asset_id = asset.get("id")
    if asset_id is None:
        msg = f"Existing {name} asset is missing both url and id."
        raise ReleasePublishError(msg)
    return f"https://api.github.com/repos/{ctx.owner}/{ctx.repo}/releases/assets/{int(asset_id)}"


def _verify_existing_release_checksums(
    existing_release: dict[str, Any],
    ctx: _ReleasePublishContext,
) -> set[str]:
    raw_assets = existing_release.get("assets")
    assets: list[object] = raw_assets if isinstance(raw_assets, list) else []
    by_name: dict[str, dict[str, Any]] = {
        str(a["name"]): a for a in assets if isinstance(a, dict) and "name" in a
    }
    sums_asset = by_name.get("SHA256SUMS.txt")
    if sums_asset is None:
        msg = (
            f"Non-draft release {ctx.artifacts.tag} exists without SHA256SUMS.txt; "
            "refusing idempotent retry."
        )
        raise ReleasePublishError(msg)

    _status, remote_sums_bytes = _request_bytes(
        _HttpRequestOptions(
            url=_asset_download_url(sums_asset, ctx, "SHA256SUMS.txt"),
            method="GET",
            token=ctx.token,
            headers={"Accept": "application/octet-stream"},
            timeout=ctx.timeout,
        )
    )
    local_sums_bytes = ctx.artifacts.checksums_path.read_bytes()
    if not hmac.compare_digest(remote_sums_bytes, local_sums_bytes):
        msg = (
            f"Fail-closed: existing non-draft release {ctx.artifacts.tag} has divergent "
            "SHA256SUMS.txt checksums."
        )
        raise ReleasePublishError(msg)

    # Verify SHA-256 digests of every other local asset that already exists remotely.
    for local_path in ctx.artifacts.upload_paths:
        if local_path.name == "SHA256SUMS.txt":
            continue
        remote_asset = by_name.get(local_path.name)
        if remote_asset is None:
            continue
        _status, remote_bytes = _request_bytes(
            _HttpRequestOptions(
                url=_asset_download_url(remote_asset, ctx, local_path.name),
                method="GET",
                token=ctx.token,
                headers={"Accept": "application/octet-stream"},
                timeout=ctx.timeout,
            )
        )
        remote_digest = hashlib.sha256(remote_bytes).hexdigest()
        local_digest = _sha256_file(local_path)
        if not hmac.compare_digest(remote_digest, local_digest):
            msg = (
                f"Fail-closed: existing non-draft release {ctx.artifacts.tag} has divergent "
                f"digest for {local_path.name}."
            )
            raise ReleasePublishError(msg)

    return set(by_name)


def _reconcile_draft_release(
    existing: dict[str, Any],
    ctx: _ReleasePublishContext,
) -> dict[str, Any]:
    release_id = int(existing["id"])
    patch_url = f"{ctx.base_releases_url.rstrip('/')}/{release_id}"
    release_obj = _request_json(
        _HttpRequestOptions(
            url=patch_url,
            method="PATCH",
            token=ctx.token,
            timeout=ctx.timeout,
        ),
        payload={
            "tag_name": ctx.artifacts.tag,
            "name": ctx.artifacts.tag,
            "body": ctx.artifacts.release_notes,
            "draft": True,
            "prerelease": ctx.prerelease,
        },
    )
    raw_assets = release_obj.get("assets")
    if isinstance(raw_assets, list):
        upload_names = {p.name for p in ctx.artifacts.upload_paths}
        for item in raw_assets:
            if isinstance(item, dict) and item.get("name") in upload_names:
                asset_id = int(item["id"])
                del_url = (
                    f"https://api.github.com/repos/{ctx.owner}/{ctx.repo}"
                    f"/releases/assets/{asset_id}"
                )
                _request_bytes(
                    _HttpRequestOptions(
                        url=del_url,
                        method="DELETE",
                        token=ctx.token,
                        timeout=ctx.timeout,
                    )
                )
    return release_obj


def _create_new_release(ctx: _ReleasePublishContext) -> dict[str, Any]:
    create_payload: dict[str, Any] = {
        "tag_name": ctx.artifacts.tag,
        "name": ctx.artifacts.tag,
        "body": ctx.artifacts.release_notes,
        "draft": True,
        "prerelease": ctx.prerelease,
    }
    if ctx.target_commitish:
        create_payload["target_commitish"] = ctx.target_commitish
    return _request_json(
        _HttpRequestOptions(
            url=ctx.base_releases_url,
            method="POST",
            token=ctx.token,
            timeout=ctx.timeout,
        ),
        payload=create_payload,
    )


def _finalize_draft_publication(
    release_obj: dict[str, Any],
    ctx: _ReleasePublishContext,
) -> dict[str, Any]:
    release_id = release_obj.get("id")
    if release_id is None:
        msg = "GitHub Release draft response did not include an id."
        raise ReleasePublishError(msg)
    patch_url = f"{ctx.base_releases_url.rstrip('/')}/{int(release_id)}"
    return _request_json(
        _HttpRequestOptions(
            url=patch_url,
            method="PATCH",
            token=ctx.token,
            timeout=ctx.timeout,
        ),
        payload={"draft": False},
    )


def _resolve_or_create_release(ctx: _ReleasePublishContext) -> tuple[dict[str, Any], set[str]]:
    encoded_tag = urllib.parse.quote(ctx.artifacts.tag, safe="")
    tag_lookup_url = f"{ctx.base_releases_url.rstrip('/')}/tags/{encoded_tag}"
    validate_github_api_url(tag_lookup_url)

    existing: dict[str, Any] | None = None
    try:
        existing = _request_json(
            _HttpRequestOptions(
                url=tag_lookup_url,
                method="GET",
                token=ctx.token,
                timeout=ctx.timeout,
            )
        )
    except ReleasePublishError as exc:
        if exc.status_code != _HTTP_NOT_FOUND:
            raise

    if existing is None:
        return _create_new_release(ctx), set()

    if bool(existing.get("draft", False)):
        return _reconcile_draft_release(existing, ctx), set()

    if not ctx.allow_idempotent_retry:
        msg = (
            f"Fail-closed: non-draft GitHub Release already exists for {ctx.artifacts.tag}. "
            "Pass --allow-idempotent-retry only when SHA256SUMS.txt matches."
        )
        raise ReleasePublishError(msg)

    existing_asset_names = _verify_existing_release_checksums(existing, ctx)
    return existing, existing_asset_names


def publish_release(  # noqa: PLR0913
    artifacts: ReleaseArtifacts,
    *,
    prerelease: bool,
    token: str,
    owner: str = DEFAULT_GITHUB_OWNER,
    repo: str = DEFAULT_GITHUB_REPO,
    releases_api_url: str | None = None,
    target_commitish: str | None = None,
    allow_idempotent_retry: bool = False,
    timeout: float = DEFAULT_TIMEOUT_SECONDS,
    verify_sigstore: bool = True,
    cosign_runner: Callable[..., subprocess.CompletedProcess[str]] | None = None,
) -> dict[str, Any]:
    """Create draft-first or safely reconcile a GitHub Release and upload all 5 assets."""
    if not token or not token.strip():
        msg = "GITHUB_RELEASE_TOKEN environment variable is required for release publishing."
        raise ReleasePublishError(msg)
    if any(ord(ch) < _ASCII_SPACE_ORD or ord(ch) == _ASCII_DEL_ORD for ch in token):
        msg = "GITHUB_RELEASE_TOKEN contains invalid control characters."
        raise ReleasePublishError(msg)

    if artifacts.sigstore_bundle_path is None:
        msg = "SHA256SUMS.txt.sigstore.json is required for release publication."
        raise ReleasePublishError(msg)
    if verify_sigstore:
        verify_sigstore_bundle(
            artifacts.checksums_path,
            artifacts.sigstore_bundle_path,
            timeout=timeout,
            runner=cosign_runner,
        )

    clean_owner = _validate_repo_slug(owner, "owner")
    clean_repo = _validate_repo_slug(repo, "repo")
    base_releases_url = releases_api_url or (
        f"https://api.github.com/repos/{clean_owner}/{clean_repo}/releases"
    )
    validate_github_api_url(base_releases_url)

    ctx = _ReleasePublishContext(
        artifacts=artifacts,
        prerelease=prerelease,
        token=token,
        owner=clean_owner,
        repo=clean_repo,
        base_releases_url=base_releases_url,
        target_commitish=target_commitish,
        allow_idempotent_retry=allow_idempotent_retry,
        timeout=timeout,
    )
    release_obj, existing_asset_names = _resolve_or_create_release(ctx)

    upload_url = str(release_obj.get("upload_url") or "")
    if not upload_url:
        msg = "GitHub Release response did not include an upload_url."
        raise ReleasePublishError(msg)

    uploaded_assets: list[str] = []
    for asset_path in artifacts.upload_paths:
        if asset_path.name in existing_asset_names:
            continue
        _upload_asset(upload_url, asset_path, token=token, timeout=timeout)
        uploaded_assets.append(asset_path.name)

    if bool(release_obj.get("draft", False)):
        release_obj = _finalize_draft_publication(release_obj, ctx)

    return {
        "tag": artifacts.tag,
        "release_id": release_obj.get("id"),
        "html_url": release_obj.get("html_url"),
        "prerelease": prerelease,
        "uploaded_assets": uploaded_assets,
        "skipped_existing_assets": sorted(existing_asset_names),
    }


def build_parser() -> argparse.ArgumentParser:
    """Build CLI argument parser for deterministic release bundling and publication."""
    parser = argparse.ArgumentParser(
        prog="scripts.release.publish_github_release",
        description="Build deterministic release assets and publish an immutable GitHub Release.",
    )
    parser.add_argument(
        "--tag",
        required=True,
        help="Strict SemVer tag (vX.Y.Z or vX.Y.Z-rc.N).",
    )
    parser.add_argument(
        "--namespace",
        default=os.environ.get("DOCKERHUB_NAMESPACE")
        or os.environ.get("DOCKERHUB_USERNAME")
        or DEFAULT_DOCKERHUB_NAMESPACE,
        help=f"Docker Hub namespace for pull commands (default: {DEFAULT_DOCKERHUB_NAMESPACE}).",
    )
    parser.add_argument(
        "--owner",
        default=DEFAULT_GITHUB_OWNER,
        help=f"GitHub repository owner (default: {DEFAULT_GITHUB_OWNER}).",
    )
    parser.add_argument(
        "--repo",
        default=DEFAULT_GITHUB_REPO,
        help=f"GitHub repository name (default: {DEFAULT_GITHUB_REPO}).",
    )
    parser.add_argument(
        "--api-url",
        default=None,
        help=f"GitHub Releases API endpoint (default: {DEFAULT_RELEASES_API_URL}).",
    )
    parser.add_argument(
        "--output-dir",
        default=None,
        help="Staging directory to write deterministic release artifacts.",
    )
    parser.add_argument(
        "--from-dir",
        default=None,
        help="Publish pre-staged release artifacts from an existing directory without rebuilding.",
    )
    parser.add_argument(
        "--dry-run",
        action="store_true",
        help="Build deterministic release artifacts locally without calling GitHub API.",
    )
    parser.add_argument(
        "--allow-idempotent-retry",
        action="store_true",
        help="Allow re-running against an existing release only if SHA256SUMS.txt matches.",
    )
    parser.add_argument(
        "--target-commitish",
        default=None,
        help="Optional commit SHA for tag creation if tag does not yet exist on GitHub.",
    )
    parser.add_argument(
        "--timeout",
        type=float,
        default=DEFAULT_TIMEOUT_SECONDS,
        help="HTTP request timeout in seconds (default: 30).",
    )
    return parser


def _finalize_release_run(
    artifacts: ReleaseArtifacts,
    *,
    args: argparse.Namespace,
    parsed_tag: SemVerTag,
    repo_root: Path,
    dry_run_mode: str,
) -> int:
    if args.dry_run:
        summary: dict[str, Any] = {
            "mode": dry_run_mode,
            "tag": artifacts.tag,
            "version": artifacts.version,
            "prerelease": parsed_tag.prerelease,
            "output_dir": str(artifacts.output_dir),
            "assets": [p.name for p in artifacts.upload_paths],
            "alembic_head": artifacts.alembic_head,
            "openapi_bundle_hash": artifacts.openapi_bundle_hash,
            "checksums": artifacts.checksums,
        }
        sys.stdout.write(json.dumps(summary, indent=2, sort_keys=True) + "\n")
        return 0

    token = os.environ.get("GITHUB_RELEASE_TOKEN", "")
    result = publish_release(
        artifacts,
        prerelease=parsed_tag.prerelease,
        token=token,
        owner=args.owner,
        repo=args.repo,
        releases_api_url=args.api_url,
        target_commitish=args.target_commitish or _resolve_git_head_sha(repo_root),
        allow_idempotent_retry=bool(args.allow_idempotent_retry),
        timeout=float(args.timeout),
    )
    sys.stdout.write(json.dumps(result, indent=2, sort_keys=True) + "\n")
    return 0


def _check_raw_dir_text(raw_path: str, *, label: str) -> None:
    if not raw_path.strip() or any(ord(ch) < 32 or ord(ch) == 127 for ch in raw_path):  # noqa: PLR2004
        msg = f"Invalid {label} directory path: {raw_path!r}"
        raise ReleaseBundleError(msg)


def _resolve_allowed_dir(raw_path: str, *, repo_root: Path, label: str) -> Path:
    _check_raw_dir_text(raw_path, label=label)
    if Path(raw_path).is_symlink():
        msg = f"Refusing symlink {label} directory: {raw_path}"
        raise ReleaseBundleError(msg)
    real_target = os.path.realpath(raw_path)
    repo_dir = os.path.realpath(repo_root)
    if real_target == repo_dir or real_target.startswith(repo_dir + os.sep):
        return Path(real_target)
    cwd_dir = os.path.realpath(Path.cwd())
    if real_target == cwd_dir or real_target.startswith(cwd_dir + os.sep):
        return Path(real_target)
    msg = f"{label} escapes allowed roots: {raw_path}"
    raise ReleaseBundleError(msg)


def main(argv: Sequence[str] | None = None) -> int:
    """Execute CLI entrypoint for release bundling and GitHub Release publication."""
    parser = build_parser()
    args = parser.parse_args(argv)

    repo_root = Path(__file__).resolve().parents[2]
    try:
        raw_tag = strip_tag_ref_prefix(str(args.tag))
        parsed_tag = parse_semver_tag(raw_tag)
        if args.api_url is not None:
            validate_github_api_url(str(args.api_url))

        if args.from_dir is not None:
            safe_from_dir = _resolve_allowed_dir(
                str(args.from_dir), repo_root=repo_root, label="--from-dir"
            )
            artifacts = load_staged_artifacts(
                parsed_tag.raw,
                staging_dir=safe_from_dir,
            )
            return _finalize_release_run(
                artifacts,
                args=args,
                parsed_tag=parsed_tag,
                repo_root=repo_root,
                dry_run_mode="dry-run-staged",
            )

        if args.output_dir is not None:
            safe_output_dir = _resolve_allowed_dir(
                str(args.output_dir), repo_root=repo_root, label="--output-dir"
            )
            artifacts = build_release_artifacts(
                parsed_tag.raw,
                output_dir=safe_output_dir,
                namespace=args.namespace,
                repo_root=repo_root,
            )
            return _finalize_release_run(
                artifacts,
                args=args,
                parsed_tag=parsed_tag,
                repo_root=repo_root,
                dry_run_mode="dry-run",
            )

        with tempfile.TemporaryDirectory(prefix="kb-release-") as tmp_dir:
            artifacts = build_release_artifacts(
                parsed_tag.raw,
                output_dir=Path(tmp_dir),
                namespace=args.namespace,
                repo_root=repo_root,
            )
            return _finalize_release_run(
                artifacts,
                args=args,
                parsed_tag=parsed_tag,
                repo_root=repo_root,
                dry_run_mode="dry-run",
            )
    except (ValueError, ReleaseBundleError, ReleasePublishError) as exc:
        token = os.environ.get("GITHUB_RELEASE_TOKEN", "")
        sys.stderr.write(f"Error: {scrub_secrets(str(exc), (token,))}\n")
        return 2


if __name__ == "__main__":
    sys.exit(main())
