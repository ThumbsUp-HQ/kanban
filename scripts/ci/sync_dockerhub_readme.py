# Copyright 2026 Kanban Platform Contributors
# Apache-2.0 License. See LICENSE for details.
"""Sync Docker Hub repository short description and overview README via Hub API v2."""

from __future__ import annotations

import argparse
import json
import os
import re
import sys
import urllib.error
import urllib.request
from dataclasses import dataclass
from pathlib import Path
from typing import TYPE_CHECKING, Final

if TYPE_CHECKING:
    from collections.abc import Iterable, Sequence

DEFAULT_README_PATH: Final[Path] = Path("deploy/dockerhub/README.md")
DEFAULT_SHORT_DESCRIPTION: Final[str] = (
    "Apache-2.0 Zero-Trust Kanban with PostgreSQL FORCE RLS, 25-tool MCP, and AI Transition Gates."
)
DEFAULT_REPOSITORY_NAME: Final[str] = "thumbs-up-kanban"
MAX_README_BYTES: Final[int] = 24_000
MAX_SHORT_DESCRIPTION_CHARS: Final[int] = 100
DEFAULT_TIMEOUT_SECONDS: Final[float] = 30.0
DOCKERHUB_LOGIN_URL: Final[str] = "https://hub.docker.com/v2/users/login/"
DOCKERHUB_REPO_URL_TEMPLATE: Final[str] = (
    "https://hub.docker.com/v2/repositories/{namespace}/{repository}/"
)
_SLUG_RE: Final[re.Pattern[str]] = re.compile(r"^[a-z0-9][a-z0-9._-]{0,127}$")
_BEARER_RE: Final[re.Pattern[str]] = re.compile(r"(Bearer\s+)[A-Za-z0-9._~+/=-]+", re.IGNORECASE)


class DockerHubValidationError(ValueError):
    """Raised when local Docker Hub README or identifier validation fails."""


class DockerHubSyncError(RuntimeError):
    """Raised when Docker Hub API authentication or metadata update fails."""

    def __init__(self, message: str, *, status_code: int | None = None, body: str = "") -> None:
        """Initialize sync error with optional HTTP status code and scrubbed body."""
        super().__init__(message)
        self.status_code = status_code
        self.body = body


@dataclass(frozen=True, slots=True)
class _HttpRequestSpec:
    url: str
    method: str
    payload: dict[str, str]
    headers: dict[str, str]
    timeout: float
    secrets: tuple[str, ...]


def scrub_secrets(text: str, secrets: Iterable[str]) -> str:
    """Redact any secret tokens, JWTs, or Bearer headers from error output."""
    cleaned = _BEARER_RE.sub(r"\1[REDACTED]", text)
    for secret in secrets:
        if secret:
            cleaned = "[REDACTED]".join(cleaned.split(secret))
    return cleaned


def validate_payload(readme_text: str, short_description: str) -> int:
    """Validate README UTF-8 byte budget and short description length locally."""
    if not readme_text.strip():
        msg = "Docker Hub README content must not be empty."
        raise DockerHubValidationError(msg)
    readme_bytes = len(readme_text.encode("utf-8"))
    if readme_bytes > MAX_README_BYTES:
        msg = (
            f"Docker Hub README exceeds {MAX_README_BYTES} UTF-8 bytes (got {readme_bytes} bytes)."
        )
        raise DockerHubValidationError(msg)
    if not short_description.strip():
        msg = "Docker Hub short description must not be empty."
        raise DockerHubValidationError(msg)
    if len(short_description) > MAX_SHORT_DESCRIPTION_CHARS:
        msg = (
            f"Docker Hub short description exceeds {MAX_SHORT_DESCRIPTION_CHARS} characters "
            f"(got {len(short_description)})."
        )
        raise DockerHubValidationError(msg)
    return readme_bytes


def _validate_slug(value: str, label: str) -> str:
    normalized = value.strip()
    if not _SLUG_RE.match(normalized):
        msg = f"Invalid Docker Hub {label}: must match {_SLUG_RE.pattern}."
        raise DockerHubValidationError(msg)
    return normalized


def _http_json(spec: _HttpRequestSpec) -> dict[str, object]:
    """Execute a JSON HTTP request via urllib.request with strict timeout and scrubbing."""
    if not spec.url.startswith("https://hub.docker.com/"):
        msg = "Refusing non-Docker-Hub HTTPS URL."
        raise DockerHubSyncError(msg)
    body = json.dumps(spec.payload).encode("utf-8")
    req = urllib.request.Request(  # noqa: S310
        spec.url,
        data=body,
        method=spec.method,
        headers={
            "Content-Type": "application/json",
            "Accept": "application/json",
            **spec.headers,
        },
    )
    try:
        with urllib.request.urlopen(req, timeout=spec.timeout) as resp:  # noqa: S310
            raw = resp.read().decode("utf-8", errors="replace")
            if not raw.strip():
                return {}
            parsed = json.loads(raw)
    except urllib.error.HTTPError as exc:
        err_body = ""
        try:
            err_body = exc.read().decode("utf-8", errors="replace")
        except OSError:
            err_body = ""
        scrubbed = scrub_secrets(err_body, spec.secrets)[:400]
        msg = f"Docker Hub API {spec.method} {spec.url} failed with HTTP {exc.code}: {scrubbed}"
        raise DockerHubSyncError(msg, status_code=exc.code, body=scrubbed) from None
    except urllib.error.URLError as exc:
        reason = scrub_secrets(str(exc.reason), spec.secrets)
        msg = f"Docker Hub API {spec.method} {spec.url} network error: {reason}"
        raise DockerHubSyncError(msg) from None
    if not isinstance(parsed, dict):
        msg = f"Unexpected JSON response type from {spec.url}."
        raise DockerHubSyncError(msg)
    return parsed


def login_dockerhub(
    *,
    username: str,
    token: str,
    timeout: float = DEFAULT_TIMEOUT_SECONDS,
) -> str:
    """Authenticate to Docker Hub API v2 and return a short-lived JWT."""
    data = _http_json(
        _HttpRequestSpec(
            url=DOCKERHUB_LOGIN_URL,
            method="POST",
            payload={"username": username, "password": token},
            headers={},
            timeout=timeout,
            secrets=(token,),
        )
    )
    jwt = data.get("token")
    if not isinstance(jwt, str) or not jwt.strip():
        msg = "Docker Hub login response did not contain a valid JWT."
        raise DockerHubSyncError(msg)
    return jwt


def patch_repository_readme(
    *,
    repo_slug: str,
    jwt: str,
    short_description: str,
    readme_text: str,
    timeout: float = DEFAULT_TIMEOUT_SECONDS,
) -> None:
    """Update repository description and full_description on Docker Hub."""
    namespace, repository = repo_slug.split("/", 1)
    url = DOCKERHUB_REPO_URL_TEMPLATE.format(namespace=namespace, repository=repository)
    _http_json(
        _HttpRequestSpec(
            url=url,
            method="PATCH",
            payload={
                "description": short_description,
                "full_description": readme_text,
            },
            headers={"Authorization": f"Bearer {jwt}"},
            timeout=timeout,
            secrets=(jwt,),
        )
    )


def _build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        description="Validate and sync Docker Hub repository overview README via Hub API v2."
    )
    parser.add_argument(
        "--readme",
        type=Path,
        default=DEFAULT_README_PATH,
        help=f"Path to Docker Hub README markdown (default: {DEFAULT_README_PATH}).",
    )
    parser.add_argument(
        "--short-description",
        default=DEFAULT_SHORT_DESCRIPTION,
        help=f"Docker Hub short description (<= {MAX_SHORT_DESCRIPTION_CHARS} chars).",
    )
    parser.add_argument(
        "--namespace",
        default="",
        help="Docker Hub namespace (defaults to DOCKERHUB_NAMESPACE or DOCKERHUB_USERNAME).",
    )
    parser.add_argument(
        "--repository",
        default=DEFAULT_REPOSITORY_NAME,
        help=f"Docker Hub repository slug (default: {DEFAULT_REPOSITORY_NAME}).",
    )
    parser.add_argument(
        "--timeout",
        type=float,
        default=DEFAULT_TIMEOUT_SECONDS,
        help=f"HTTP request timeout in seconds (default: {DEFAULT_TIMEOUT_SECONDS}).",
    )
    parser.add_argument(
        "--dry-run",
        action="store_true",
        help="Validate README and short description locally without calling Docker Hub.",
    )
    parser.add_argument(
        "--allow-insufficient-scope",
        action="store_true",
        help=(
            "Warn and exit 0 if login succeeds with a least-privilege Read/Write image-push PAT "
            "that lacks Hub API v2 repository metadata edit scope (HTTP 403 insufficient scope)."
        ),
    )
    return parser


def _validate_cli_inputs(args: argparse.Namespace) -> tuple[str, int, str]:
    if args.timeout <= 0:
        msg = "--timeout must be positive."
        raise DockerHubValidationError(msg)
    if not args.readme.is_file():
        msg = f"README file not found: {args.readme}"
        raise DockerHubValidationError(msg)
    readme_text = args.readme.read_text(encoding="utf-8")
    readme_bytes = validate_payload(readme_text, args.short_description)
    repository = _validate_slug(args.repository, "repository")
    return readme_text, readme_bytes, repository


def _handle_sync_exception(
    exc: DockerHubValidationError | DockerHubSyncError,
    *,
    args: argparse.Namespace,
    readme_bytes: int,
    username: str,
    token: str,
) -> int:
    if (
        isinstance(exc, DockerHubSyncError)
        and args.allow_insufficient_scope
        and exc.status_code == 403  # noqa: PLR2004
        and "insufficient scope" in exc.body.lower()
    ):
        sys.stderr.write(
            f"Warning: Validated {args.readme} ({readme_bytes}/{MAX_README_BYTES} UTF-8 bytes) "
            f"and authenticated to Docker Hub as '{username}', but token lacks repository "
            "metadata edit scope (HTTP 403 insufficient scope). Grant Read+Write+Delete on "
            "DOCKERHUB_TOKEN to enable automatic overview sync.\n"
        )
        return 0
    sys.stderr.write(f"Error: {scrub_secrets(str(exc), (token,))}\n")
    return 1


def _execute_sync(args: argparse.Namespace) -> int:
    try:
        readme_text, readme_bytes, repository = _validate_cli_inputs(args)
    except DockerHubValidationError as exc:
        sys.stderr.write(f"Error: {exc}\n")
        return 2

    username = os.environ.get("DOCKERHUB_USERNAME", "").strip()
    token = os.environ.get("DOCKERHUB_TOKEN", "").strip()
    raw_namespace = (
        args.namespace.strip() or os.environ.get("DOCKERHUB_NAMESPACE", "").strip() or username
    )

    if args.dry_run:
        ns_display = raw_namespace or "<unset>"
        sys.stdout.write(
            f"[dry-run] Validated {args.readme} ({readme_bytes}/{MAX_README_BYTES} UTF-8 bytes) "
            f"and short description ({len(args.short_description)}/{MAX_SHORT_DESCRIPTION_CHARS} "
            f"chars) for {ns_display}/{repository}.\n"
        )
        return 0

    if not username or not token:
        sys.stderr.write(
            "Error: DOCKERHUB_USERNAME and DOCKERHUB_TOKEN must be set in environment.\n"
        )
        return 2

    try:
        namespace = _validate_slug(raw_namespace, "namespace")
        jwt = login_dockerhub(username=username, token=token, timeout=args.timeout)
        patch_repository_readme(
            repo_slug=f"{namespace}/{repository}",
            jwt=jwt,
            short_description=args.short_description,
            readme_text=readme_text,
            timeout=args.timeout,
        )
    except (DockerHubValidationError, DockerHubSyncError) as exc:
        return _handle_sync_exception(
            exc,
            args=args,
            readme_bytes=readme_bytes,
            username=username,
            token=token,
        )

    sys.stdout.write(
        f"Synced Docker Hub overview for {namespace}/{repository} "
        f"({readme_bytes} UTF-8 bytes, short description {len(args.short_description)} chars).\n"
    )
    return 0


def main(argv: Sequence[str] | None = None) -> int:
    """CLI entrypoint for Docker Hub README validation and synchronization."""
    args = _build_parser().parse_args(list(argv) if argv is not None else None)
    return _execute_sync(args)


if __name__ == "__main__":  # pragma: no cover
    raise SystemExit(main())
