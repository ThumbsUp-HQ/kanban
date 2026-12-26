# Copyright 2026 Kanban Platform Contributors
# Apache-2.0 License. See LICENSE for details.
"""Sync and verify Docker Hub repository overview README and tags via Hub API v2."""

from __future__ import annotations

import argparse
import json
import os
import re
import sys
import urllib.error
import urllib.parse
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
_HTTP_FORBIDDEN: Final[int] = 403
_HTTP_NOT_FOUND: Final[int] = 404
DOCKERHUB_LOGIN_URL: Final[str] = "https://hub.docker.com/v2/users/login/"
DOCKERHUB_REPO_URL_TEMPLATE: Final[str] = (
    "https://hub.docker.com/v2/repositories/{namespace}/{repository}/"
)
_SLUG_RE: Final[re.Pattern[str]] = re.compile(r"^[a-z0-9][a-z0-9._-]{0,127}$")
_TAG_SLUG_RE: Final[re.Pattern[str]] = re.compile(r"^[A-Za-z0-9_][A-Za-z0-9._-]{0,127}$")
_BEARER_RE: Final[re.Pattern[str]] = re.compile(r"(Bearer\s+)[A-Za-z0-9._~+/=-]+", re.IGNORECASE)


class DockerHubValidationError(ValueError):
    """Raised when local Docker Hub README or identifier validation fails."""


class DockerHubSyncError(RuntimeError):
    """Raised when Docker Hub API authentication, metadata update, or verification fails."""

    def __init__(self, message: str, *, status_code: int | None = None, body: str = "") -> None:
        """Initialize sync error with optional HTTP status code and scrubbed body."""
        super().__init__(message)
        self.status_code = status_code
        self.body = body


@dataclass(frozen=True, slots=True)
class SyncClientOptions:
    """Shared timeout and secret-scrubbing configuration for Docker Hub API calls."""

    timeout: float = DEFAULT_TIMEOUT_SECONDS
    secrets: tuple[str, ...] = ()


@dataclass(frozen=True, slots=True)
class _HttpRequestSpec:
    url: str
    method: str
    payload: dict[str, str] | None
    headers: dict[str, str]
    timeout: float
    secrets: tuple[str, ...]


@dataclass(frozen=True, slots=True)
class _SyncRunContext:
    args: argparse.Namespace
    readme_text: str
    readme_bytes: int
    namespace: str
    repository: str
    required_tags: tuple[str, ...]
    username: str
    token: str
    all_tokens: tuple[str, ...]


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


def _parse_required_tags(raw_tags: str | None) -> tuple[str, ...]:
    if raw_tags is None:
        return ()
    parsed: list[str] = []
    for item in raw_tags.split(","):
        cleaned = item.strip()
        if not cleaned:
            continue
        if not _TAG_SLUG_RE.fullmatch(cleaned):
            msg = f"Invalid Docker Hub tag name {cleaned!r}: must match {_TAG_SLUG_RE.pattern}."
            raise DockerHubValidationError(msg)
        if cleaned not in parsed:
            parsed.append(cleaned)
    if not parsed:
        msg = "--require-tags must specify at least one valid tag name."
        raise DockerHubValidationError(msg)
    return tuple(parsed)


def _http_json(spec: _HttpRequestSpec) -> dict[str, object]:
    """Execute a JSON HTTP request via urllib.request with strict timeout and scrubbing."""
    parsed_url = urllib.parse.urlsplit(spec.url)
    if parsed_url.scheme != "https" or (parsed_url.hostname or "").lower() != "hub.docker.com":
        msg = "Refusing non-Docker-Hub HTTPS URL."
        raise DockerHubSyncError(msg)

    headers: dict[str, str] = {"Accept": "application/json", **spec.headers}
    body: bytes | None = None
    if spec.payload is not None:
        body = json.dumps(spec.payload).encode("utf-8")
        headers = {"Content-Type": "application/json", **headers}

    req = urllib.request.Request(  # noqa: S310
        spec.url,
        data=body,
        method=spec.method,
        headers=headers,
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
    options: SyncClientOptions | None = None,
) -> str:
    """Authenticate to Docker Hub API v2 and return a short-lived JWT."""
    opts = options or SyncClientOptions()
    all_secrets = tuple(s for s in (token, *opts.secrets) if s)
    data = _http_json(
        _HttpRequestSpec(
            url=DOCKERHUB_LOGIN_URL,
            method="POST",
            payload={"username": username, "password": token},
            headers={},
            timeout=opts.timeout,
            secrets=all_secrets,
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
    options: SyncClientOptions | None = None,
) -> None:
    """Update repository description and full_description on Docker Hub."""
    opts = options or SyncClientOptions()
    namespace, repository = repo_slug.split("/", 1)
    url = DOCKERHUB_REPO_URL_TEMPLATE.format(namespace=namespace, repository=repository)
    all_secrets = tuple(s for s in (jwt, *opts.secrets) if s)
    _http_json(
        _HttpRequestSpec(
            url=url,
            method="PATCH",
            payload={
                "description": short_description,
                "full_description": readme_text,
            },
            headers={"Authorization": f"Bearer {jwt}"},
            timeout=opts.timeout,
            secrets=all_secrets,
        )
    )


def verify_repository_overview(
    *,
    repo_slug: str,
    jwt: str | None = None,
    expected_readme_text: str | None = None,
    required_tags: Sequence[str] = (),
    options: SyncClientOptions | None = None,
) -> dict[str, object]:
    """Read back Docker Hub repository overview and required tags, failing closed if missing."""
    opts = options or SyncClientOptions()
    namespace, repository = repo_slug.split("/", 1)
    repo_url = DOCKERHUB_REPO_URL_TEMPLATE.format(namespace=namespace, repository=repository)
    headers = {"Authorization": f"Bearer {jwt}"} if jwt else {}
    all_secrets = tuple(s for s in (jwt or "", *opts.secrets) if s)

    repo_data = _http_json(
        _HttpRequestSpec(
            url=repo_url,
            method="GET",
            payload=None,
            headers=headers,
            timeout=opts.timeout,
            secrets=all_secrets,
        )
    )
    full_desc = repo_data.get("full_description")
    if not isinstance(full_desc, str) or not full_desc.strip():
        msg = f"Docker Hub repository {repo_slug} has an empty full_description."
        raise DockerHubSyncError(msg)
    if expected_readme_text is not None and full_desc.strip() != expected_readme_text.strip():
        msg = (
            f"Docker Hub repository {repo_slug} full_description readback did not match "
            "synced README."
        )
        raise DockerHubSyncError(msg)

    missing_tags: list[str] = []
    for tag in required_tags:
        encoded_tag = urllib.parse.quote(tag, safe="")
        tag_url = f"{repo_url}tags/{encoded_tag}/"
        try:
            _http_json(
                _HttpRequestSpec(
                    url=tag_url,
                    method="GET",
                    payload=None,
                    headers=headers,
                    timeout=opts.timeout,
                    secrets=all_secrets,
                )
            )
        except DockerHubSyncError as exc:
            if exc.status_code == _HTTP_NOT_FOUND:
                missing_tags.append(tag)
            else:
                raise

    if missing_tags:
        msg = (
            f"Docker Hub repository {repo_slug} is missing required tag(s): "
            f"{', '.join(missing_tags)}."
        )
        raise DockerHubSyncError(msg)

    return repo_data


def _build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        description="Validate, sync, and verify Docker Hub repository overview via Hub API v2."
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
        "--verify-remote",
        action="store_true",
        help=(
            "Read back remote Docker Hub overview and optional --require-tags without patching; "
            "fails closed if full_description is empty or any required tag is missing."
        ),
    )
    parser.add_argument(
        "--require-tags",
        default=None,
        help="Comma-separated list of Docker Hub tags required to exist on the remote repo.",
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


def _validate_cli_inputs(
    args: argparse.Namespace,
    *,
    require_readme: bool,
) -> tuple[str, int, str, tuple[str, ...]]:
    if args.timeout <= 0:
        msg = "--timeout must be positive."
        raise DockerHubValidationError(msg)
    repository = _validate_slug(args.repository, "repository")
    required_tags = _parse_required_tags(args.require_tags)
    if not require_readme:
        return "", 0, repository, required_tags
    if not args.readme.is_file():
        msg = f"README file not found: {args.readme}"
        raise DockerHubValidationError(msg)
    readme_text = args.readme.read_text(encoding="utf-8")
    readme_bytes = validate_payload(readme_text, args.short_description)
    return readme_text, readme_bytes, repository, required_tags


def _handle_sync_exception(
    exc: DockerHubValidationError | DockerHubSyncError,
    *,
    args: argparse.Namespace,
    readme_bytes: int,
    username: str,
    secrets: tuple[str, ...],
) -> int:
    if (
        isinstance(exc, DockerHubSyncError)
        and args.allow_insufficient_scope
        and exc.status_code == _HTTP_FORBIDDEN
        and "insufficient scope" in exc.body.lower()
    ):
        sys.stderr.write(
            f"Warning: Validated {args.readme} ({readme_bytes}/{MAX_README_BYTES} UTF-8 bytes) "
            f"and authenticated to Docker Hub as '{username}', but token lacks repository "
            "metadata edit scope (HTTP 403 insufficient scope). Grant Read+Write+Delete on "
            "DOCKERHUB_README_TOKEN (or DOCKERHUB_TOKEN) to enable automatic overview sync.\n"
        )
        return 0
    sys.stderr.write(f"Error: {scrub_secrets(str(exc), secrets)}\n")
    return 1


def _resolve_tokens() -> tuple[str, str, tuple[str, ...]]:
    username = os.environ.get("DOCKERHUB_USERNAME", "").strip()
    readme_token = os.environ.get("DOCKERHUB_README_TOKEN", "").strip()
    hub_token = os.environ.get("DOCKERHUB_TOKEN", "").strip()
    token = readme_token or hub_token
    all_tokens = tuple(t for t in (readme_token, hub_token) if t)
    return username, token, all_tokens


def _run_verify_remote(ctx: _SyncRunContext) -> int:
    if not ctx.namespace:
        sys.stderr.write(
            "Error: --namespace, DOCKERHUB_NAMESPACE, or DOCKERHUB_USERNAME must be set.\n"
        )
        return 2
    jwt = ""
    opts = SyncClientOptions(timeout=ctx.args.timeout, secrets=ctx.all_tokens)
    try:
        clean_ns = _validate_slug(ctx.namespace, "namespace")
        if ctx.username and ctx.token:
            jwt = login_dockerhub(username=ctx.username, token=ctx.token, options=opts)
        verify_repository_overview(
            repo_slug=f"{clean_ns}/{ctx.repository}",
            jwt=jwt or None,
            expected_readme_text=None,
            required_tags=ctx.required_tags,
            options=opts,
        )
    except (DockerHubValidationError, DockerHubSyncError) as exc:
        return _handle_sync_exception(
            exc,
            args=ctx.args,
            readme_bytes=0,
            username=ctx.username,
            secrets=(*ctx.all_tokens, jwt),
        )
    tags_note = f", verified tags: {', '.join(ctx.required_tags)}" if ctx.required_tags else ""
    sys.stdout.write(
        f"Verified Docker Hub overview for {clean_ns}/{ctx.repository} "
        f"(full_description non-empty{tags_note}).\n"
    )
    return 0


def _run_patch_and_verify(ctx: _SyncRunContext) -> int:
    if not ctx.username or not ctx.token:
        sys.stderr.write(
            "Error: DOCKERHUB_USERNAME and DOCKERHUB_README_TOKEN (or DOCKERHUB_TOKEN) "
            "must be set in environment.\n"
        )
        return 2

    jwt = ""
    opts = SyncClientOptions(timeout=ctx.args.timeout, secrets=ctx.all_tokens)
    try:
        namespace = _validate_slug(ctx.namespace, "namespace")
        jwt = login_dockerhub(username=ctx.username, token=ctx.token, options=opts)
        patch_repository_readme(
            repo_slug=f"{namespace}/{ctx.repository}",
            jwt=jwt,
            short_description=ctx.args.short_description,
            readme_text=ctx.readme_text,
            options=opts,
        )
        verify_repository_overview(
            repo_slug=f"{namespace}/{ctx.repository}",
            jwt=jwt,
            expected_readme_text=ctx.readme_text,
            required_tags=ctx.required_tags,
            options=opts,
        )
    except (DockerHubValidationError, DockerHubSyncError) as exc:
        return _handle_sync_exception(
            exc,
            args=ctx.args,
            readme_bytes=ctx.readme_bytes,
            username=ctx.username,
            secrets=(*ctx.all_tokens, jwt),
        )

    short_len = len(ctx.args.short_description)
    sys.stdout.write(
        f"Synced and verified Docker Hub overview for {namespace}/{ctx.repository} "
        f"({ctx.readme_bytes} UTF-8 bytes, short description {short_len} chars).\n"
    )
    return 0


def _execute_sync(args: argparse.Namespace) -> int:
    try:
        readme_text, readme_bytes, repository, required_tags = _validate_cli_inputs(
            args,
            require_readme=not args.verify_remote,
        )
    except DockerHubValidationError as exc:
        sys.stderr.write(f"Error: {exc}\n")
        return 2

    username, token, all_tokens = _resolve_tokens()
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

    ctx = _SyncRunContext(
        args=args,
        readme_text=readme_text,
        readme_bytes=readme_bytes,
        namespace=raw_namespace,
        repository=repository,
        required_tags=required_tags,
        username=username,
        token=token,
        all_tokens=all_tokens,
    )
    return _run_verify_remote(ctx) if args.verify_remote else _run_patch_and_verify(ctx)


def main(argv: Sequence[str] | None = None) -> int:
    """CLI entrypoint for Docker Hub README validation, sync, and remote verification."""
    args = _build_parser().parse_args(list(argv) if argv is not None else None)
    return _execute_sync(args)


if __name__ == "__main__":  # pragma: no cover
    raise SystemExit(main())
