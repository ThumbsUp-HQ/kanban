# Copyright 2026 Kanban Platform Contributors
# Apache-2.0 License. See LICENSE for details.
"""CI/release cutover hygiene auditor, live endpoint prober, and Dash pruner (KAN-851)."""

from __future__ import annotations

import argparse
import json
import os
import re
import sys
import urllib.error
import urllib.parse
import urllib.request
from dataclasses import asdict, dataclass
from datetime import UTC, datetime
from pathlib import Path
from typing import IO, TYPE_CHECKING, Any, Final, Protocol, override

if TYPE_CHECKING:
    from collections.abc import Iterable, Sequence
    from http.client import HTTPMessage

_STALE_OWNER: Final[str] = "AI"
_STALE_REPO: Final[str] = "thumbs-up-kanban"
DEFAULT_STALE_DASH_SLUG: Final[str] = f"{_STALE_OWNER}/{_STALE_REPO}"

ALLOWED_HOSTS: Final[frozenset[str]] = frozenset(
    {
        "dash.hackedyour.info",
        "hub.docker.com",
        "sonarcloud.io",
        "api.github.com",
    }
)
DASH_BASE_URL: Final[str] = "https://dash.hackedyour.info"
DOCKERHUB_REPO_URL: Final[str] = (
    "https://hub.docker.com/v2/repositories/adamoutler/thumbs-up-kanban/"
)
SONARCLOUD_STATUS_URL: Final[str] = (
    "https://sonarcloud.io/api/qualitygates/project_status?projectKey=ThumbsUp-HQ_kanban"
)
GITHUB_RELEASES_URL: Final[str] = (
    "https://api.github.com/repos/ThumbsUp-HQ/kanban/releases?per_page=3"
)

PROTECTED_CANONICAL_SLUGS: Final[frozenset[str]] = frozenset(
    {
        "thumbsup-hq/kanban",
        "thumbsup-hq/kanban.wiki",
        "updates/thumbs-up-kanban/main",
        "updates/thumbs-up-kanban",
    }
)

REQUIRED_FORGEJO_SECRETS: Final[tuple[str, ...]] = (
    "DASH_TOKEN",
    "SONAR_TOKEN",
    "DOCKERHUB_TOKEN",
    "DOCKERHUB_README_TOKEN",
    "COSIGN_PRIVATE_KEY",
    "COSIGN_PASSWORD",
    "GITHUB_RELEASE_TOKEN",
)

SECRET_ENV_VARS: Final[tuple[str, ...]] = (
    *REQUIRED_FORGEJO_SECRETS,
    "GITHUB_TOKEN",
)

DEFAULT_TIMEOUT_SECONDS: Final[float] = 15.0
_ASCII_SPACE_ORD: Final[int] = 0x20
_ASCII_DEL_ORD: Final[int] = 0x7F
_PRUNE_SLUG_RE: Final[re.Pattern[str]] = re.compile(
    r"^[A-Za-z0-9._-]+/[A-Za-z0-9._-]+$",
    re.ASCII,
)

_PEM_BEGIN_PREFIX: Final[str] = "-----BEGIN "
_PEM_END_PREFIX: Final[str] = "-----END "
_PEM_KEY_LABEL: Final[str] = "PRIVATE KEY" + "-----"
_PEM_PRIVATE_KEY_RE: Final[re.Pattern[str]] = re.compile(
    _PEM_BEGIN_PREFIX
    + r"[A-Z0-9 ]*"
    + _PEM_KEY_LABEL
    + r"[\s\S]*?"
    + _PEM_END_PREFIX
    + r"[A-Z0-9 ]*"
    + _PEM_KEY_LABEL,
    re.MULTILINE,
)
_BEARER_HEADER_RE: Final[re.Pattern[str]] = re.compile(
    r"((?:Authorization:\s*)?(?:Bearer|token)\s+)[A-Za-z0-9._~+/=-]+",
    re.IGNORECASE,
)
_TOKEN_PREFIX_RE: Final[re.Pattern[str]] = re.compile(
    r"\b(?:ghp|gho|ghu|ghs|ghr)_[A-Za-z0-9_]{8,}\b"
    r"|\bgithub_pat_[A-Za-z0-9_]{8,}\b"
    r"|\bdckr_pat_[A-Za-z0-9_-]{8,}\b"
    r"|\bsqu_[A-Za-z0-9_-]{8,}\b"
    r"|\bkb_(?:pat|eat|agt|runner)_[A-Za-z0-9_-]{8,}\b"
)

_RETIRED_URL_RE: Final[re.Pattern[str]] = re.compile(
    rf"(?:https?://|ssh://|git@)[^\s\"'`<>()]+[:/]{re.escape(_STALE_OWNER)}/"
    rf"{re.escape(_STALE_REPO)}(?:\.wiki)?(?:\.git)?(?:/[^\s\"'`<>()]*)?",
    re.IGNORECASE,
)
_RETIRED_DASH_QUERY_RE: Final[re.Pattern[str]] = re.compile(
    rf"(?:owner={re.escape(_STALE_OWNER)}\b[^\n\"'`]*\brepo={re.escape(_STALE_REPO)}\b"
    rf"|repo={re.escape(_STALE_REPO)}\b[^\n\"'`]*\bowner={re.escape(_STALE_OWNER)}\b)",
    re.IGNORECASE,
)
_RETIRED_SLUG_RE: Final[re.Pattern[str]] = re.compile(
    rf"(?<![A-Za-z0-9._/-]){re.escape(_STALE_OWNER)}/{re.escape(_STALE_REPO)}"
    r"(?![A-Za-z0-9._/-])",
    re.IGNORECASE,
)

_REMEDIATION_DOC_PATHS: Final[frozenset[str]] = frozenset(
    {
        "docs/CI.md",
        "docs/ENGINEERING_AND_RELEASE_PROCESS.md",
        "scripts/ci/audit_ci_cutover.py",
    }
)
_REMEDIATION_CONTEXT_TOKENS: Final[tuple[str, ...]] = (
    "--prune-stale-dash-repo",
    "--fail-on-stale",
    "audit_ci_cutover",
    "stale",
    "retired",
    "remediation",
)


class CutoverSecurityError(ValueError):
    """Raised when URL allowlist, redirect, path containment, or slug guards fail."""


class CutoverAuditError(RuntimeError):
    """Raised when a remote probe or Dash prune operation fails."""

    def __init__(self, message: str, *, status_code: int | None = None) -> None:
        """Initialize error with optional HTTP status code."""
        super().__init__(message)
        self.status_code = status_code


class HttpTransport(Protocol):
    """Protocol for HTTP transport execution (injectable for deterministic unit tests)."""

    def __call__(
        self,
        url: str,
        *,
        method: str,
        headers: dict[str, str],
        body: bytes | None,
        timeout: float,
    ) -> tuple[int, str]:
        """Execute an HTTP request and return (status_code, response_text)."""


@dataclass(frozen=True, slots=True)
class CutoverLeak:
    """Single retired slug or query reference detected during offline scanning."""

    file: str
    line: int
    kind: str
    excerpt: str


@dataclass(frozen=True, slots=True)
class OfflineAuditResult:
    """Structured result of the offline repository cutover scan."""

    status: str
    scanned_files: tuple[str, ...]
    leaks: tuple[CutoverLeak, ...]
    canonical_checks: dict[str, bool]

    @property
    def leak_count(self) -> int:
        """Return total number of active retired-slug leaks."""
        return len(self.leaks)

    def to_dict(self) -> dict[str, Any]:
        """Serialize offline audit results into JSON-compatible dict."""
        return {
            "status": self.status,
            "scanned_file_count": len(self.scanned_files),
            "scanned_files": list(self.scanned_files),
            "leak_count": self.leak_count,
            "leaks": [asdict(leak) for leak in self.leaks],
            "canonical_checks": dict(self.canonical_checks),
        }


@dataclass(frozen=True, slots=True)
class DashEntrySummary:
    """Normalized Dash `/api/status` entry metadata."""

    provider: str
    owner: str
    repo: str
    slug: str
    status: str
    workflow_id: str | None
    is_stale: bool
    is_canonical: bool


def _collect_env_secrets(extra_secrets: Iterable[str] = ()) -> list[str]:
    candidates: list[str] = []
    for var in SECRET_ENV_VARS:
        raw = os.environ.get(var, "")
        if raw:
            candidates.append(raw)
            stripped = raw.strip()
            if stripped:
                candidates.append(stripped)
            lf_norm = raw.replace("\r\n", "\n")
            if lf_norm != raw:
                candidates.append(lf_norm)
            escaped = lf_norm.replace("\n", "\\n")
            if escaped != lf_norm:
                candidates.append(escaped)
    candidates.extend(item for item in extra_secrets if item)
    return sorted(set(candidates), key=len, reverse=True)


def scrub_secrets(text: str, *, extra_secrets: Iterable[str] = ()) -> str:
    """Redact all 7 Forgejo secrets, PEM private keys, Bearer headers, and token prefixes."""
    cleaned = _PEM_PRIVATE_KEY_RE.sub("[REDACTED]", text)
    cleaned = _BEARER_HEADER_RE.sub(r"\1[REDACTED]", cleaned)
    cleaned = _TOKEN_PREFIX_RE.sub("[REDACTED]", cleaned)
    for secret in _collect_env_secrets(extra_secrets):
        cleaned = "[REDACTED]".join(cleaned.split(secret))
    return cleaned


def validate_https_url(url: str) -> str:
    """Enforce HTTPS-only, no userinfo, no custom port, and strict 4-host allowlist."""
    if not url.strip():
        msg = "URL must not be empty."
        raise CutoverSecurityError(msg)
    if any(ord(ch) <= _ASCII_SPACE_ORD or ord(ch) == _ASCII_DEL_ORD for ch in url):
        msg = "URL contains whitespace or control characters."
        raise CutoverSecurityError(msg)

    parsed = urllib.parse.urlsplit(url)
    if parsed.scheme != "https":
        msg = f"Refusing non-HTTPS URL scheme: {parsed.scheme!r}"
        raise CutoverSecurityError(msg)
    if parsed.username is not None or parsed.password is not None:
        msg = "Refusing URL with embedded userinfo credentials."
        raise CutoverSecurityError(msg)
    if parsed.port is not None:
        msg = f"Refusing URL with explicit non-default port: {parsed.port}"
        raise CutoverSecurityError(msg)
    hostname = (parsed.hostname or "").lower()
    if hostname not in ALLOWED_HOSTS:
        msg = f"Refusing non-allowlisted host {hostname!r}; allowed={sorted(ALLOWED_HOSTS)}"
        raise CutoverSecurityError(msg)
    return url


class _StrictHTTPSRedirectHandler(urllib.request.HTTPRedirectHandler):
    """Redirect handler blocking cross-host/http redirects and stripping Authorization."""

    @override
    def redirect_request(
        self,
        req: urllib.request.Request,
        fp: IO[bytes],
        code: int,
        msg: str,
        headers: HTTPMessage,
        newurl: str,
    ) -> urllib.request.Request | None:
        """Validate redirect target against HTTPS + same-host invariants."""
        target_url = urllib.parse.urljoin(req.full_url, newurl)
        orig_host = (urllib.parse.urlsplit(req.full_url).hostname or "").lower()
        validate_https_url(target_url)
        new_host = (urllib.parse.urlsplit(target_url).hostname or "").lower()

        if new_host != orig_host:
            req.headers.pop("Authorization", None)
            req.unredirected_hdrs.pop("Authorization", None)
            err = f"Blocked cross-host redirect from {orig_host!r} to {new_host!r}"
            raise CutoverSecurityError(err)

        return super().redirect_request(req, fp, code, msg, headers, target_url)


def _default_http_transport(
    url: str,
    *,
    method: str,
    headers: dict[str, str],
    body: bytes | None,
    timeout: float,
) -> tuple[int, str]:
    validate_https_url(url)
    req_headers = {"Accept": "application/json", **headers}
    if body is not None:
        req_headers.setdefault("Content-Type", "application/json")
    req = urllib.request.Request(  # noqa: S310
        url,
        data=body,
        method=method,
        headers=req_headers,
    )
    opener = urllib.request.build_opener(_StrictHTTPSRedirectHandler())
    try:
        with opener.open(req, timeout=timeout) as resp:
            status = int(getattr(resp, "status", 200))
            payload = resp.read().decode("utf-8", errors="replace")
    except urllib.error.HTTPError as exc:
        err_body = ""
        try:
            err_body = exc.read().decode("utf-8", errors="replace")
        except OSError:
            err_body = ""
        scrubbed = scrub_secrets(err_body)[:400]
        msg = f"HTTP {method} {url} failed with status {exc.code}: {scrubbed}"
        raise CutoverAuditError(msg, status_code=exc.code) from None
    except urllib.error.URLError as exc:
        reason = scrub_secrets(str(exc.reason))
        msg = f"Network error during {method} {url}: {reason}"
        raise CutoverAuditError(msg) from None
    return status, payload


def _reject_symlink_chain(repo_base: Path, rel_obj: Path) -> None:
    current = repo_base
    for part in rel_obj.parts:
        if part == ".":
            continue
        current = current / part
        if current.is_symlink():
            msg = f"Symlink refused in --json-out path: {current}"
            raise CutoverSecurityError(msg)


def validate_json_out_path(raw_path: str, repo_root: Path) -> Path:
    """Validate `--json-out` path containment, rejecting symlinks, `.git/*`, and `.env*`."""
    if not raw_path.strip():
        msg = "Empty path supplied for --json-out."
        raise CutoverSecurityError(msg)
    if any(ord(ch) < _ASCII_SPACE_ORD or ord(ch) == _ASCII_DEL_ORD for ch in raw_path):
        msg = "Control character rejected in --json-out."
        raise CutoverSecurityError(msg)

    rel_obj = Path(raw_path)
    if rel_obj.is_absolute() or ".." in rel_obj.parts:
        msg = f"--json-out must be a repo-relative path without traversal: {raw_path!r}"
        raise CutoverSecurityError(msg)

    repo_base = repo_root.resolve(strict=True)
    _reject_symlink_chain(repo_base, rel_obj)

    resolved = (repo_base / rel_obj).resolve()
    if not resolved.is_relative_to(repo_base) or resolved == repo_base:
        msg = f"--json-out escapes repository root: {raw_path!r}"
        raise CutoverSecurityError(msg)

    rel_parts = resolved.relative_to(repo_base).parts
    if ".git" in rel_parts or any(part.startswith(".env") for part in rel_parts):
        msg = f"Refusing --json-out targeting sensitive path: {raw_path!r}"
        raise CutoverSecurityError(msg)
    if resolved.exists() and resolved.is_dir():
        msg = f"--json-out path points to a directory: {raw_path!r}"
        raise CutoverSecurityError(msg)

    return resolved


def normalize_and_validate_prune_slug(raw_slug: str) -> tuple[str, str]:
    """Normalize a repository slug and fail closed on protected canonical slugs."""
    if not raw_slug.strip():
        msg = "Repository slug must not be empty."
        raise CutoverSecurityError(msg)
    if any(ord(ch) <= _ASCII_SPACE_ORD or ord(ch) == _ASCII_DEL_ORD for ch in raw_slug):
        msg = "Repository slug contains whitespace or control characters."
        raise CutoverSecurityError(msg)
    if any(bad in raw_slug for bad in ("?", "#", "\\", "..")):
        msg = f"Repository slug contains forbidden path characters: {raw_slug!r}"
        raise CutoverSecurityError(msg)

    normalized = raw_slug.strip().strip("/")
    while normalized.lower().endswith(".git"):
        normalized = normalized[:-4].rstrip("/")

    if normalized.lower() in PROTECTED_CANONICAL_SLUGS:
        msg = f"Refusing to prune protected canonical slug: {raw_slug!r}"
        raise CutoverSecurityError(msg)

    if not _PRUNE_SLUG_RE.fullmatch(normalized):
        msg = (
            f"Invalid repository slug {raw_slug!r}; "
            "expected <owner>/<repo> matching ^[A-Za-z0-9._-]+/[A-Za-z0-9._-]+$."
        )
        raise CutoverSecurityError(msg)

    owner, repo = normalized.split("/", 1)
    return owner, repo


def collect_offline_scan_files(repo_root: Path) -> list[Path]:
    """Collect the exact repository file set audited by `--offline`."""
    candidates: list[Path] = []
    workflows_dir = repo_root / ".forgejo" / "workflows"
    if workflows_dir.is_dir():
        candidates.extend(sorted(workflows_dir.glob("*.yml")))

    for script_dir in (repo_root / "scripts" / "ci", repo_root / "scripts" / "release"):
        if script_dir.is_dir():
            candidates.extend(
                sorted(
                    p
                    for p in script_dir.iterdir()
                    if p.is_file() and p.suffix != ".pyc" and "__pycache__" not in p.parts
                )
            )

    candidates.extend(
        p
        for p in (repo_root / "README.md", repo_root / "deploy" / "dockerhub" / "README.md")
        if p.is_file()
    )

    docs_dir = repo_root / "docs"
    if docs_dir.is_dir():
        candidates.extend(sorted(docs_dir.glob("*.md")))

    seen: set[Path] = set()
    ordered: list[Path] = []
    for path in candidates:
        resolved = path.resolve()
        if resolved not in seen:
            seen.add(resolved)
            ordered.append(path)
    return ordered


def _is_documented_remediation_line(rel_path: str, line: str) -> bool:
    if rel_path not in _REMEDIATION_DOC_PATHS:
        return False
    if _RETIRED_URL_RE.search(line) or _RETIRED_DASH_QUERY_RE.search(line):
        return False
    lowered = line.lower()
    return any(token in lowered for token in _REMEDIATION_CONTEXT_TOKENS)


def scan_file_for_leaks(file_path: Path, repo_root: Path) -> list[CutoverLeak]:
    """Scan a single file for retired Forgejo URLs, Dash queries, and active slug leaks."""
    rel_path = file_path.resolve().relative_to(repo_root.resolve()).as_posix()
    text = file_path.read_text(encoding="utf-8", errors="replace")
    leaks: list[CutoverLeak] = []

    for line_no, line in enumerate(text.splitlines(), start=1):
        if _RETIRED_URL_RE.search(line):
            leaks.append(
                CutoverLeak(
                    file=rel_path,
                    line=line_no,
                    kind="retired_url",
                    excerpt=scrub_secrets(line.strip())[:160],
                )
            )
            continue
        if _RETIRED_DASH_QUERY_RE.search(line):
            leaks.append(
                CutoverLeak(
                    file=rel_path,
                    line=line_no,
                    kind="retired_dash_query",
                    excerpt=scrub_secrets(line.strip())[:160],
                )
            )
            continue
        if _RETIRED_SLUG_RE.search(line) and not _is_documented_remediation_line(rel_path, line):
            leaks.append(
                CutoverLeak(
                    file=rel_path,
                    line=line_no,
                    kind="retired_slug",
                    excerpt=scrub_secrets(line.strip())[:160],
                )
            )

    return leaks


def _run_canonical_file_checks(repo_root: Path) -> dict[str, bool]:
    checks: dict[str, bool] = {}

    upload_script = repo_root / "scripts" / "ci" / "upload_dash_log.sh"
    if upload_script.is_file():
        upload_text = upload_script.read_text(encoding="utf-8")
        checks["upload_dash_log_canonical"] = (
            "owner=ThumbsUp-HQ&repo=kanban" in upload_text
            and DASH_BASE_URL in upload_text
            and f"owner={_STALE_OWNER}" not in upload_text
            and f"repo={_STALE_REPO}" not in upload_text
        )
    else:
        checks["upload_dash_log_canonical"] = False

    ci_yml = repo_root / ".forgejo" / "workflows" / "ci.yml"
    release_yml = repo_root / ".forgejo" / "workflows" / "release.yml"
    checks["forgejo_workflows_present"] = ci_yml.is_file() and release_yml.is_file()

    sonar_props = repo_root / "sonar-project.properties"
    if sonar_props.is_file():
        sonar_text = sonar_props.read_text(encoding="utf-8")
        checks["sonar_project_canonical"] = (
            "sonar.projectKey=ThumbsUp-HQ_kanban" in sonar_text
            and "sonar.host.url=https://sonarcloud.io" in sonar_text
        )
    else:
        checks["sonar_project_canonical"] = True

    return checks


def run_offline_audit(repo_root: Path) -> OfflineAuditResult:
    """Execute offline cutover hygiene audit across workflows, scripts, README, and docs."""
    resolved_root = repo_root.resolve(strict=True)
    files = collect_offline_scan_files(resolved_root)
    scanned_relpaths = tuple(p.resolve().relative_to(resolved_root).as_posix() for p in files)

    leaks: list[CutoverLeak] = []
    for file_path in files:
        leaks.extend(scan_file_for_leaks(file_path, resolved_root))

    canonical_checks = _run_canonical_file_checks(resolved_root)
    all_ok = not leaks and all(canonical_checks.values())
    return OfflineAuditResult(
        status="passed" if all_ok else "failed",
        scanned_files=scanned_relpaths,
        leaks=tuple(leaks),
        canonical_checks=canonical_checks,
    )


def _normalize_dash_entries(raw_payload: str) -> list[DashEntrySummary]:
    try:
        parsed = json.loads(raw_payload)
    except json.JSONDecodeError as exc:
        msg = f"Dash /api/status returned invalid JSON: {exc}"
        raise CutoverAuditError(msg) from None

    if isinstance(parsed, dict):
        raw_items = parsed.get("statuses") or parsed.get("repos") or []
    elif isinstance(parsed, list):
        raw_items = parsed
    else:
        msg = "Unexpected JSON payload type from Dash /api/status."
        raise CutoverAuditError(msg)

    if not isinstance(raw_items, list):
        msg = "Unexpected entries field type in Dash /api/status."
        raise CutoverAuditError(msg)

    entries: list[DashEntrySummary] = []
    for item in raw_items:
        if not isinstance(item, dict):
            continue
        provider = str(item.get("provider") or "")
        owner = str(item.get("owner") or "")
        repo = str(item.get("repo") or "")
        slug = f"{owner}/{repo}" if owner else repo
        lowered_slug = slug.lower()
        is_stale = lowered_slug == DEFAULT_STALE_DASH_SLUG.lower() or (
            owner.lower() == _STALE_OWNER.lower() and repo.lower() == _STALE_REPO.lower()
        )
        is_canonical = lowered_slug in {"thumbsup-hq/kanban", "updates/thumbs-up-kanban/main"}
        entries.append(
            DashEntrySummary(
                provider=provider,
                owner=owner,
                repo=repo,
                slug=slug,
                status=str(item.get("status") or ""),
                workflow_id=(
                    str(item["workflow_id"]) if item.get("workflow_id") is not None else None
                ),
                is_stale=is_stale,
                is_canonical=is_canonical,
            )
        )
    return entries


def probe_dash(
    *,
    transport: HttpTransport = _default_http_transport,
    timeout: float = DEFAULT_TIMEOUT_SECONDS,
) -> dict[str, Any]:
    """Query Dash `/api/status` and report canonical vs stale repository entries."""
    dash_token = os.environ.get("DASH_TOKEN", "").strip()
    headers: dict[str, str] = {}
    if dash_token:
        headers["Authorization"] = f"Bearer {dash_token}"

    status_code, body = transport(
        f"{DASH_BASE_URL}/api/status",
        method="GET",
        headers=headers,
        body=None,
        timeout=timeout,
    )
    entries = _normalize_dash_entries(body)
    stale_entries = [asdict(entry) for entry in entries if entry.is_stale]
    canonical_entries = [asdict(entry) for entry in entries if entry.is_canonical]
    return {
        "http_status": status_code,
        "total_entries": len(entries),
        "stale_count": len(stale_entries),
        "stale_entries": stale_entries,
        "canonical_entries": canonical_entries,
    }


def probe_all_endpoints(
    *,
    transport: HttpTransport = _default_http_transport,
    timeout: float = DEFAULT_TIMEOUT_SECONDS,
) -> dict[str, Any]:
    """Probe Dash, Docker Hub, SonarQube Cloud, and GitHub Releases over HTTPS allowlist."""
    results: dict[str, Any] = {"dash": probe_dash(transport=transport, timeout=timeout)}

    docker_headers: dict[str, str] = {}
    docker_status, docker_body = transport(
        DOCKERHUB_REPO_URL,
        method="GET",
        headers=docker_headers,
        body=None,
        timeout=timeout,
    )
    docker_data = json.loads(docker_body) if docker_body.strip() else {}
    results["dockerhub"] = {
        "http_status": docker_status,
        "has_full_description": bool(
            isinstance(docker_data, dict)
            and isinstance(docker_data.get("full_description"), str)
            and docker_data["full_description"].strip()
        ),
    }

    sonar_token = os.environ.get("SONAR_TOKEN", "").strip()
    sonar_headers = {"Authorization": f"Bearer {sonar_token}"} if sonar_token else {}
    sonar_status, sonar_body = transport(
        SONARCLOUD_STATUS_URL,
        method="GET",
        headers=sonar_headers,
        body=None,
        timeout=timeout,
    )
    sonar_data = json.loads(sonar_body) if sonar_body.strip() else {}
    project_status = sonar_data.get("projectStatus", {}) if isinstance(sonar_data, dict) else {}
    results["sonarcloud"] = {
        "http_status": sonar_status,
        "quality_gate": (
            project_status.get("status") if isinstance(project_status, dict) else None
        ),
    }

    gh_token = (
        os.environ.get("GITHUB_RELEASE_TOKEN", "").strip()
        or os.environ.get("GITHUB_TOKEN", "").strip()
    )
    gh_headers: dict[str, str] = {
        "Accept": "application/vnd.github+json",
        "User-Agent": "thumbs-up-kanban-cutover-audit",
    }
    if gh_token:
        gh_headers["Authorization"] = f"Bearer {gh_token}"
    gh_status, gh_body = transport(
        GITHUB_RELEASES_URL,
        method="GET",
        headers=gh_headers,
        body=None,
        timeout=timeout,
    )
    gh_data = json.loads(gh_body) if gh_body.strip() else []
    results["github"] = {
        "http_status": gh_status,
        "release_count": len(gh_data) if isinstance(gh_data, list) else 0,
    }
    return results


def prune_stale_dash_repo(
    slug: str,
    *,
    confirm_prune: bool,
    provider: str = "forgejo",
    transport: HttpTransport = _default_http_transport,
    timeout: float = DEFAULT_TIMEOUT_SECONDS,
) -> dict[str, Any]:
    """Delete a stale Dash repository entry after protected-slug and confirmation checks."""
    owner, repo = normalize_and_validate_prune_slug(slug)
    if not confirm_prune:
        msg = f"Refusing destructive Dash prune for {owner}/{repo} without --confirm-prune."
        raise CutoverSecurityError(msg)

    dash_token = os.environ.get("DASH_TOKEN", "").strip()
    if not dash_token:
        msg = "DASH_TOKEN environment variable is required to prune Dash repositories."
        raise CutoverAuditError(msg)

    clean_provider = provider.strip().lower()
    if not re.fullmatch(r"[a-z0-9_-]{1,32}", clean_provider):
        msg = f"Invalid Dash provider identifier: {provider!r}"
        raise CutoverSecurityError(msg)

    query = urllib.parse.urlencode({"provider": clean_provider, "owner": owner, "repo": repo})
    delete_url = f"{DASH_BASE_URL}/api/repos?{query}"
    payload = json.dumps({"provider": clean_provider, "owner": owner, "repo": repo}).encode("utf-8")
    headers = {"Authorization": f"Bearer {dash_token}"}

    delete_status, _ = transport(
        delete_url,
        method="DELETE",
        headers=headers,
        body=payload,
        timeout=timeout,
    )

    readback = probe_dash(transport=transport, timeout=timeout)
    remaining = [
        entry
        for entry in readback["stale_entries"]
        if entry["owner"].lower() == owner.lower() and entry["repo"].lower() == repo.lower()
    ]
    if remaining:
        msg = f"Post-delete Dash readback still shows {owner}/{repo} in /api/status."
        raise CutoverAuditError(msg)

    return {
        "pruned_slug": f"{owner}/{repo}",
        "provider": clean_provider,
        "delete_http_status": delete_status,
        "readback_verified_absent": True,
        "remaining_stale_count": readback["stale_count"],
    }


def _build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        description=(
            "Audit CI/release cutover hygiene, probe Dash/external endpoints over strict HTTPS, "
            "and safely prune retired Dash repository entries."
        ),
        epilog=(
            "Example remediation: uv run python -m scripts.ci.audit_ci_cutover "
            f"--prune-stale-dash-repo {DEFAULT_STALE_DASH_SLUG} --confirm-prune"
        ),
    )
    parser.add_argument(
        "--repo-root",
        type=Path,
        default=Path.cwd(),
        help="Repository root directory (default: current working directory).",
    )
    parser.add_argument(
        "--offline",
        "--check-workflows",
        dest="offline",
        action="store_true",
        help="Run offline cutover leak and canonical configuration audit.",
    )
    parser.add_argument(
        "--probe-dash",
        action="store_true",
        help="Probe https://dash.hackedyour.info/api/status for canonical and stale entries.",
    )
    parser.add_argument(
        "--probe-all",
        action="store_true",
        help="Run offline checks plus read-only HTTPS probes across all 4 allowlisted hosts.",
    )
    parser.add_argument(
        "--fail-on-stale",
        action="store_true",
        help="Exit non-zero if Dash /api/status reports any stale retired repository entry.",
    )
    parser.add_argument(
        "--prune-stale-dash-repo",
        default=None,
        metavar="OWNER/REPO",
        help="Stale Dash repository slug to prune (requires --confirm-prune).",
    )
    parser.add_argument(
        "--confirm-prune",
        action="store_true",
        help="Explicit second-step confirmation required by --prune-stale-dash-repo.",
    )
    parser.add_argument(
        "--provider",
        default="forgejo",
        help="CI provider name for --prune-stale-dash-repo (default: forgejo).",
    )
    parser.add_argument(
        "--json-out",
        default=None,
        metavar="REPO_REL_PATH",
        help="Write scrubbed JSON audit report to a repo-relative path.",
    )
    return parser


def _write_json_report(report: dict[str, Any], json_out: str, repo_root: Path) -> Path:
    dest = validate_json_out_path(json_out, repo_root)
    dest.parent.mkdir(parents=True, exist_ok=True)
    serialized = scrub_secrets(json.dumps(report, indent=2, sort_keys=True) + "\n")
    dest.write_text(serialized, encoding="utf-8")
    return dest


def _execute_cli_actions(
    args: argparse.Namespace,
    repo_root: Path,
    *,
    transport: HttpTransport,
) -> tuple[dict[str, Any], int]:
    report: dict[str, Any] = {
        "checked_at": datetime.now(UTC).isoformat(),
        "status": "passed",
    }
    exit_code = 0

    if args.offline or args.probe_all:
        offline_res = run_offline_audit(repo_root)
        report["offline"] = offline_res.to_dict()
        if offline_res.status != "passed":
            exit_code = 1

    if args.probe_all:
        probes = probe_all_endpoints(transport=transport)
        report["probes"] = probes
        if args.fail_on_stale and probes["dash"]["stale_count"] > 0:
            exit_code = 1
    elif args.probe_dash:
        dash_probe = probe_dash(transport=transport)
        report["probes"] = {"dash": dash_probe}
        if args.fail_on_stale and dash_probe["stale_count"] > 0:
            exit_code = 1

    if args.prune_stale_dash_repo is not None:
        report["prune"] = prune_stale_dash_repo(
            args.prune_stale_dash_repo,
            confirm_prune=args.confirm_prune,
            provider=args.provider,
            transport=transport,
        )

    if exit_code != 0:
        report["status"] = "failed"
    return report, exit_code


def main(
    argv: Sequence[str] | None = None,
    *,
    transport: HttpTransport = _default_http_transport,
) -> int:
    """CLI entrypoint for CI cutover audit, endpoint probing, and Dash pruning."""
    parser = _build_parser()
    args = parser.parse_args(list(argv) if argv is not None else None)

    if not any(
        [
            args.offline,
            args.probe_dash,
            args.probe_all,
            args.prune_stale_dash_repo is not None,
        ]
    ):
        args.offline = True

    repo_root = args.repo_root.resolve()
    try:
        report, exit_code = _execute_cli_actions(args, repo_root, transport=transport)
        if args.json_out is not None:
            out_path = _write_json_report(report, args.json_out, repo_root)
            report["json_out"] = out_path.relative_to(repo_root).as_posix()
        sys.stdout.write(scrub_secrets(json.dumps(report, indent=2, sort_keys=True) + "\n"))
    except (CutoverSecurityError, CutoverAuditError, OSError) as exc:
        sys.stderr.write(scrub_secrets(f"audit_ci_cutover error: {exc}\n"))
        return 1

    return exit_code


if __name__ == "__main__":
    raise SystemExit(main())
