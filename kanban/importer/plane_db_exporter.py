# Copyright 2026 Kanban Platform Contributors
# Apache-2.0 License. See LICENSE for details.
"""Plane database direct exporter and MinIO SigV4 asset streamer (KB-MIGRATION-PLANE-DB-01, S1.3)."""
# ruff: noqa: E501, C901, PLR0912, PLR0913, PLR0917, S105, S110, TRY300, D107, ANN401, ICN001, SIM108, SIM401, PLR2004, BLE001

from __future__ import annotations

import contextlib
import datetime
import hashlib
import hmac
import ipaddress
import json
import logging
import os
import re
import socket
import uuid
from dataclasses import dataclass, field
from pathlib import Path
from typing import TYPE_CHECKING, Any, Final
from urllib.parse import quote, unquote, urlparse

import anyio
import asyncpg  # type: ignore[import-untyped]
import httpx

from kanban.security.ssrf import is_public_global_ip

if TYPE_CHECKING:
    from collections.abc import Sequence

logger = logging.getLogger(__name__)

MAX_ATTACHMENT_BYTES: int = 25 * 1024 * 1024  # 25 MiB hard cap per attachment
SECRET_IN_ARGV_FORBIDDEN_MSG: str = (
    "Error: SECRET_IN_ARGV_FORBIDDEN: Passing database or MinIO secrets as command-line arguments "
    "is strictly forbidden. Use environment variables (e.g. PLANE_DATABASE_URL) or mode 0600 secret files."
)


class PlaneExportError(Exception):
    """Base exception for Plane export failures."""


class PlaneExportSecurityError(PlaneExportError):
    """Raised when insecure permissions or secret arguments are detected."""


def check_forbidden_exporter_args(argv: Sequence[str]) -> bool:
    """Return True if any forbidden secret parameter is found in argv."""
    forbidden_prefixes = (
        "--password",
        "--secret",
        "--key",
        "--passphrase",
        "--database-url",
        "--db-url",
        "--plane-database-url",
        "--access-key",
        "--secret-key",
        "--minio-secret",
    )
    for arg in argv:
        clean = arg.lower()
        if clean in forbidden_prefixes or any(
            clean.startswith(f"{p}=") for p in forbidden_prefixes
        ):
            return True
    return False


def read_secret_source(
    env_var_name: str,
    file_source: str | Path | None = None,
) -> str | None:
    """Read secret value strictly from environment variable or 0600 file path."""
    val = os.environ.get(env_var_name)
    if val:
        return val.strip()

    if file_source is None:
        file_path_str = os.environ.get(f"{env_var_name}_FILE")
        if not file_path_str:
            return None
        path = Path(file_path_str).resolve()
    elif isinstance(file_source, Path):
        path = file_source.resolve()
    else:
        file_env_val = os.environ.get(file_source)
        if file_env_val:
            path = Path(file_env_val).resolve()
        else:
            path = Path(file_source).resolve()

    if not path.is_file():
        msg = f"Secret file for {env_var_name} does not exist: {path}"
        raise PlaneExportError(msg)

    # Enforce strict 0600 permissions: no permissions for group or others
    st = path.stat()
    mode = st.st_mode & 0o777
    if mode & 0o077 != 0:
        msg = (
            f"Secret file {path} for {env_var_name} has insecure permissions {oct(mode)}: "
            "must be 0600 (owner read/write only)."
        )
        raise PlaneExportSecurityError(msg)

    content = path.read_text(encoding="utf-8").strip()
    return content or None


def _raise_attachment_cap_exceeded(key: str) -> None:
    """Raise fail-closed security error when an attachment exceeds MAX_ATTACHMENT_BYTES."""
    logger.error(
        "Attachment %s exceeds %d bytes; rejecting fail-closed.",
        key,
        MAX_ATTACHMENT_BYTES,
    )
    msg = f"Attachment '{key}' exceeds maximum permitted size of {MAX_ATTACHMENT_BYTES} bytes."
    raise PlaneExportSecurityError(msg)


_NAT64_PREFIX: Final[ipaddress.IPv6Network] = ipaddress.IPv6Network("64:ff9b::/96")
_CGNAT_NETWORK: Final[ipaddress.IPv4Network] = ipaddress.IPv4Network("100.64.0.0/10")
_BLOCKED_METADATA_HOSTS: Final[frozenset[str]] = frozenset(
    {"metadata.google.internal", "metadata.azure.internal", "metadata"}
)
_SAFE_MINIO_BUCKET_RE: Final[re.Pattern[str]] = re.compile(r"^[A-Za-z0-9][A-Za-z0-9._-]{0,62}$")
_SAFE_WORKSPACE_SLUG_RE: Final[re.Pattern[str]] = re.compile(r"^[A-Za-z0-9][A-Za-z0-9._-]{0,127}$")
_SAFE_PROJECT_IDENT_RE: Final[re.Pattern[str]] = re.compile(r"^[A-Za-z0-9][A-Za-z0-9._-]{0,63}$")
_MAX_UNQUOTE_PASSES: Final[int] = 3


def _has_disallowed_key_chars(text: str) -> bool:
    """Return True if text contains control chars, NUL, backslash, query, fragment, or '//'."""
    if any(ch in text for ch in ("\x00", "\\", "?", "#")) or "//" in text:
        return True
    return any(ord(ch) < 0x20 or ord(ch) == 0x7F for ch in text)


def validate_minio_object_key(object_key: str) -> str:
    """Validate MinIO object_key against cross-bucket traversal and URI delimiter injection.

    Rejects NUL/control bytes, backslashes, '//', '?', '#', '..', '.' path segments, and
    percent-encoded equivalents (up to 3 URL-decode passes) before SigV4 signing or dispatch.
    """
    if not object_key or _has_disallowed_key_chars(object_key):
        msg = f"Rejected unsafe MinIO object_key: {object_key!r}"
        raise PlaneExportSecurityError(msg)

    decoded = object_key
    for _ in range(_MAX_UNQUOTE_PASSES):
        next_decoded = unquote(decoded)
        if _has_disallowed_key_chars(next_decoded) or ".." in next_decoded:
            msg = f"Rejected unsafe MinIO object_key traversal/delimiter: {object_key!r}"
            raise PlaneExportSecurityError(msg)
        normalized = next_decoded.lstrip("/")
        if any(seg in ("", ".", "..") for seg in normalized.split("/")):
            msg = f"Rejected unsafe MinIO object_key path segment: {object_key!r}"
            raise PlaneExportSecurityError(msg)
        if next_decoded == decoded:
            break
        decoded = next_decoded

    clean_key = object_key.lstrip("/")
    if (
        not clean_key
        or ".." in clean_key
        or any(seg in ("", ".", "..") for seg in clean_key.split("/"))
    ):
        msg = f"Rejected unsafe MinIO object_key: {object_key!r}"
        raise PlaneExportSecurityError(msg)
    return clean_key


def _validate_minio_bucket(bucket: str) -> str:
    """Validate MinIO bucket name against strict S3 bucket allowlist without traversal."""
    if not bucket or ".." in bucket or not _SAFE_MINIO_BUCKET_RE.fullmatch(bucket):
        msg = f"Invalid MinIO bucket name: {bucket!r}"
        raise PlaneExportSecurityError(msg)
    return bucket


def _unwrap_ip_address(
    ip_obj: ipaddress.IPv4Address | ipaddress.IPv6Address,
) -> ipaddress.IPv4Address | ipaddress.IPv6Address:
    """Unwrap IPv4-mapped IPv6 or NAT64 addresses to their underlying IPv4 address."""
    if isinstance(ip_obj, ipaddress.IPv6Address):
        if ip_obj.ipv4_mapped is not None:
            return ip_obj.ipv4_mapped
        if ip_obj in _NAT64_PREFIX:
            return ipaddress.IPv4Address(ip_obj.packed[-4:])
    return ip_obj


def _resolve_endpoint_ips(
    hostname: str,
    port: int,
) -> list[ipaddress.IPv4Address | ipaddress.IPv6Address]:
    """Resolve MinIO endpoint hostname or IP literal into IP objects fail-closed."""
    lower_host = hostname.rstrip(".").lower()
    if lower_host in _BLOCKED_METADATA_HOSTS:
        msg = f"Blocked cloud metadata host in MinIO endpoint: {hostname!r}"
        raise PlaneExportSecurityError(msg)

    if lower_host == "localhost" or lower_host.endswith(".localhost"):
        return [ipaddress.ip_address("127.0.0.1")]

    try:
        return [ipaddress.ip_address(hostname.strip("[]"))]
    except ValueError:
        try:
            addr_infos = socket.getaddrinfo(hostname, port, proto=socket.IPPROTO_TCP)
            ip_list = [ipaddress.ip_address(str(info[4][0]).split("%")[0]) for info in addr_infos]
        except OSError as exc:
            msg = f"DNS resolution failed for MinIO endpoint host {hostname!r}: {exc}"
            raise PlaneExportSecurityError(msg) from exc

    if not ip_list:
        msg = f"DNS resolution returned zero records for MinIO endpoint host {hostname!r}"
        raise PlaneExportSecurityError(msg)
    return ip_list


def _validate_resolved_endpoint_ip(
    raw_ip: ipaddress.IPv4Address | ipaddress.IPv6Address,
    *,
    scheme: str,
    endpoint: str,
    allow_loopback_http: bool,
    allow_private_cidr: bool,
) -> None:
    """Validate a single resolved MinIO endpoint IP against SSRF egress rules."""
    ip = _unwrap_ip_address(raw_ip)
    if is_public_global_ip(ip):
        if scheme != "https":
            msg = (
                f"HTTP scheme forbidden for non-loopback MinIO endpoint {endpoint!r}. "
                "HTTPS is required."
            )
            raise PlaneExportSecurityError(msg)
        return

    if (
        ip.is_link_local
        or ip.is_unspecified
        or ip.is_multicast
        or ip.is_reserved
        or ip in _CGNAT_NETWORK
    ):
        msg = f"MinIO endpoint resolved to blocked link-local/metadata/reserved IP {ip}."
        raise PlaneExportSecurityError(msg)

    if ip.is_loopback:
        if not allow_loopback_http:
            msg = f"MinIO endpoint resolved to loopback IP {ip}, which is blocked."
            raise PlaneExportSecurityError(msg)
        return

    if not allow_private_cidr:
        msg = f"MinIO endpoint resolved to blocked private IP {ip}."
        raise PlaneExportSecurityError(msg)


def validate_minio_endpoint(
    endpoint: str,
    *,
    allow_loopback_http: bool = True,
    allow_private_cidr: bool = False,
) -> str:
    """Validate MinIO endpoint URL with fail-closed scheme, metadata, and SSRF IP guards."""
    if not endpoint or not endpoint.strip():
        msg = "Invalid MinIO endpoint: empty URL."
        raise PlaneExportSecurityError(msg)

    if any(ch.isspace() or ord(ch) < 0x20 or ord(ch) == 0x7F for ch in endpoint):
        msg = f"Invalid MinIO endpoint: control/whitespace characters in {endpoint!r}"
        raise PlaneExportSecurityError(msg)

    parsed = urlparse(endpoint)
    scheme = parsed.scheme.lower()
    if scheme not in ("http", "https"):
        msg = f"Unsupported MinIO endpoint scheme: {scheme!r}. Must be http or https."
        raise PlaneExportSecurityError(msg)
    if parsed.username is not None or parsed.password is not None:
        msg = "MinIO endpoint URL must not embed credentials."
        raise PlaneExportSecurityError(msg)
    if parsed.query or parsed.fragment or parsed.path.strip("/"):
        msg = f"MinIO endpoint must not include path, query, or fragment: {endpoint!r}"
        raise PlaneExportSecurityError(msg)

    hostname = parsed.hostname
    if not hostname:
        msg = f"Invalid MinIO endpoint: missing hostname in {endpoint!r}"
        raise PlaneExportSecurityError(msg)

    port = parsed.port or (443 if scheme == "https" else 80)
    for raw_ip in _resolve_endpoint_ips(hostname, port):
        _validate_resolved_endpoint_ip(
            raw_ip,
            scheme=scheme,
            endpoint=endpoint,
            allow_loopback_http=allow_loopback_http,
            allow_private_cidr=allow_private_cidr,
        )

    return endpoint.rstrip("/")


def _ensure_safe_dest_path(dest_file: Path) -> None:
    """Ensure stream destination is not a symlink and prepare parent directory."""
    if dest_file.is_symlink():
        msg = f"Refusing to stream MinIO object into symlink destination: {dest_file}"
        raise PlaneExportSecurityError(msg)
    dest_file.parent.mkdir(parents=True, exist_ok=True)


def _unlink_partial_file(dest_file: Path) -> None:
    """Best-effort unlink of partially streamed attachment file on error."""
    with contextlib.suppress(OSError):
        dest_file.unlink(missing_ok=True)


def _raise_redirect_rejected(url: str, status_code: int) -> None:
    """Raise fail-closed SSRF error when MinIO returns an HTTP redirect."""
    msg = f"MinIO redirect rejected for {url} (status {status_code})"
    raise PlaneExportSecurityError(msg)


def _raise_stream_limit_exceeded(object_key: str, total_bytes: int) -> None:
    """Raise fail-closed error when streamed attachment exceeds 25 MiB."""
    msg = f"Attachment {object_key} exceeds 25 MiB limit ({total_bytes} bytes)"
    raise PlaneExportSecurityError(msg)


def _prepare_confined_bundle_dirs(
    out_dir: Path,
    ws_slug: str,
    p_ident: str,
) -> tuple[Path, Path]:
    """Validate and create confined workspace/project/attachments directories under out_dir."""
    resolved_out_dir = out_dir.resolve()
    ws_dir = out_dir / ws_slug
    if ws_dir.is_symlink():
        msg = f"Refusing symlink workspace bundle directory: {ws_dir}"
        raise PlaneExportSecurityError(msg)
    resolved_ws_dir = ws_dir.resolve()
    if not resolved_ws_dir.is_relative_to(resolved_out_dir) or resolved_ws_dir == resolved_out_dir:
        msg = f"Workspace bundle directory escapes out_dir: {ws_dir}"
        raise PlaneExportSecurityError(msg)

    proj_bundle_dir = ws_dir / p_ident
    if proj_bundle_dir.is_symlink():
        msg = f"Refusing symlink project bundle directory: {proj_bundle_dir}"
        raise PlaneExportSecurityError(msg)
    resolved_proj_dir = proj_bundle_dir.resolve()
    if (
        not resolved_proj_dir.is_relative_to(resolved_out_dir)
        or not resolved_proj_dir.is_relative_to(resolved_ws_dir)
        or resolved_proj_dir == resolved_ws_dir
    ):
        msg = f"Project bundle directory escapes out_dir: {proj_bundle_dir}"
        raise PlaneExportSecurityError(msg)

    proj_bundle_dir.mkdir(parents=True, exist_ok=True)
    att_dir = proj_bundle_dir / "attachments"
    if att_dir.is_symlink():
        msg = f"Refusing symlink attachments directory: {att_dir}"
        raise PlaneExportSecurityError(msg)
    if not att_dir.resolve().is_relative_to(resolved_proj_dir):
        msg = f"Attachments directory escapes project bundle: {att_dir}"
        raise PlaneExportSecurityError(msg)
    att_dir.mkdir(parents=True, exist_ok=True)
    return proj_bundle_dir, att_dir


def _validate_bundle_identifier(
    value: object,
    *,
    kind: str,
    pattern: re.Pattern[str],
) -> str:
    """Validate remote workspace/project identifier against strict path-safe allowlist."""
    if (
        not isinstance(value, str)
        or value in (".", "..")
        or ".." in value
        or any(ch in value for ch in ("/", "\\", "\x00"))
        or not pattern.fullmatch(value)
    ):
        msg = f"Rejected unsafe Plane {kind} identifier for bundle path: {value!r}"
        raise PlaneExportSecurityError(msg)
    return value


def _derive_safe_attachment_path(
    orig_fn: str,
    att_dir: Path,
    obj_key: str,
) -> tuple[str, Path]:
    """Derive safe attachment filename under att_dir, blocking '.', '..', 'manifest.json', and symlinks."""
    resolved_att_dir = att_dir.resolve()
    safe_name = re.sub(r"[^a-zA-Z0-9_.-]", "_", orig_fn)
    if not safe_name:
        safe_name = f"attachment-{uuid.uuid4().hex[:8]}"

    if (
        safe_name in (".", "..")
        or all(ch == "." for ch in safe_name)
        or safe_name.lower() == "manifest.json"
    ):
        msg = f"Rejected unsafe attachment filename: {orig_fn!r}"
        raise PlaneExportSecurityError(msg)

    dest_file = att_dir / safe_name
    if dest_file.is_symlink():
        msg = f"Refusing attachment destination symlink: {dest_file}"
        raise PlaneExportSecurityError(msg)

    if dest_file.exists():
        prefix = hashlib.sha256(obj_key.encode("utf-8")).hexdigest()[:8]
        safe_name = f"{prefix}_{safe_name}"
        dest_file = att_dir / safe_name
        if dest_file.is_symlink():
            msg = f"Refusing attachment destination symlink: {dest_file}"
            raise PlaneExportSecurityError(msg)

    if not dest_file.resolve().is_relative_to(resolved_att_dir):
        msg = f"Attachment path escapes attachments directory: {dest_file}"
        raise PlaneExportSecurityError(msg)

    return safe_name, dest_file


class MinioSigV4Downloader:
    """Zero-new-dependency pure-stdlib AWS S3 SigV4 streamer for MinIO object downloads."""

    def __init__(
        self,
        endpoint: str,
        bucket: str,
        access_key: str | None,
        secret_key: str | None,
        region: str = "us-east-1",
        timeout: float = 30.0,
        *,
        allow_loopback_http: bool = True,
        allow_private_cidr: bool = False,
    ) -> None:
        self.allow_loopback_http = allow_loopback_http
        self.allow_private_cidr = allow_private_cidr
        self.endpoint = validate_minio_endpoint(
            endpoint,
            allow_loopback_http=allow_loopback_http,
            allow_private_cidr=allow_private_cidr,
        )
        self.bucket = _validate_minio_bucket(bucket)
        self.access_key = access_key
        self.secret_key = secret_key
        self.region = region
        self.timeout = timeout

    def _sign(self, key: bytes, msg: str) -> bytes:
        return hmac.new(key, msg.encode("utf-8"), hashlib.sha256).digest()

    def _get_signature_key(
        self, key: str, date_stamp: str, region_name: str, service_name: str
    ) -> bytes:
        k_date = self._sign(("AWS4" + key).encode("utf-8"), date_stamp)
        k_region = self._sign(k_date, region_name)
        k_service = self._sign(k_region, service_name)
        return self._sign(k_service, "aws4_request")

    def build_auth_headers(self, method: str, object_key: str) -> dict[str, str]:
        """Compute AWS SigV4 authorization headers after validating target endpoint and key."""
        validated_endpoint = validate_minio_endpoint(
            self.endpoint,
            allow_loopback_http=self.allow_loopback_http,
            allow_private_cidr=self.allow_private_cidr,
        )
        validated_bucket = _validate_minio_bucket(self.bucket)
        clean_key = validate_minio_object_key(object_key)

        if not self.access_key or not self.secret_key:
            return {}

        now = datetime.datetime.now(datetime.UTC)
        amz_date = now.strftime("%Y%m%dT%H%M%SZ")
        date_stamp = now.strftime("%Y%m%d")

        parsed = urlparse(validated_endpoint)
        host = parsed.netloc

        canonical_uri = f"/{validated_bucket}/{quote(clean_key, safe='/-_.~')}"
        payload_hash = "e3b0c44298fc1c149afbf4c8996fb92427ae41e4649b934ca495991b7852b855"

        canonical_headers = (
            f"host:{host}\nx-amz-content-sha256:{payload_hash}\nx-amz-date:{amz_date}\n"
        )
        signed_headers = "host;x-amz-content-sha256;x-amz-date"
        canonical_request = (
            f"{method}\n{canonical_uri}\n\n{canonical_headers}\n{signed_headers}\n{payload_hash}"
        )

        algorithm = "AWS4-HMAC-SHA256"
        credential_scope = f"{date_stamp}/{self.region}/s3/aws4_request"
        hashed_canonical_request = hashlib.sha256(canonical_request.encode("utf-8")).hexdigest()
        string_to_sign = f"{algorithm}\n{amz_date}\n{credential_scope}\n{hashed_canonical_request}"

        signing_key = self._get_signature_key(self.secret_key, date_stamp, self.region, "s3")
        signature = hmac.new(
            signing_key, string_to_sign.encode("utf-8"), hashlib.sha256
        ).hexdigest()

        auth_header = (
            f"{algorithm} Credential={self.access_key}/{credential_scope}, "
            f"SignedHeaders={signed_headers}, Signature={signature}"
        )
        return {
            "x-amz-date": amz_date,
            "x-amz-content-sha256": payload_hash,
            "Authorization": auth_header,
        }

    generate_sigv4_headers = build_auth_headers

    async def stream_object(
        self,
        object_key: str,
        dest_file: Path,
        client: httpx.AsyncClient | None = None,
    ) -> int:
        """Stream object from MinIO to dest_file, strictly capped at 25 MiB."""
        validated_endpoint = validate_minio_endpoint(
            self.endpoint,
            allow_loopback_http=self.allow_loopback_http,
            allow_private_cidr=self.allow_private_cidr,
        )
        validated_bucket = _validate_minio_bucket(self.bucket)
        clean_key = validate_minio_object_key(object_key)
        _ensure_safe_dest_path(dest_file)
        url = f"{validated_endpoint}/{validated_bucket}/{quote(clean_key, safe='/-_.~')}"
        headers = self.build_auth_headers("GET", clean_key)

        async def _do_stream(c: httpx.AsyncClient) -> int:
            async with c.stream("GET", url, headers=headers, timeout=self.timeout) as resp:
                if 300 <= resp.status_code <= 399:
                    _raise_redirect_rejected(url, resp.status_code)
                if resp.status_code != 200:
                    msg = f"MinIO GET {url} failed with status {resp.status_code}"
                    raise PlaneExportError(msg)
                total_bytes = 0
                try:
                    async with await anyio.open_file(dest_file, "wb") as f:
                        async for chunk in resp.aiter_bytes():
                            total_bytes += len(chunk)
                            if total_bytes > MAX_ATTACHMENT_BYTES:
                                _raise_stream_limit_exceeded(object_key, total_bytes)
                            await f.write(chunk)
                except BaseException:
                    _unlink_partial_file(dest_file)
                    raise
                return total_bytes

        if client is not None:
            return await _do_stream(client)
        async with httpx.AsyncClient(follow_redirects=False) as c:
            return await _do_stream(c)

    async def download_object(self, client: httpx.AsyncClient, object_key: str) -> bytes | None:
        """Download object from MinIO with streaming cap at 25 MiB."""
        validated_endpoint = validate_minio_endpoint(
            self.endpoint,
            allow_loopback_http=self.allow_loopback_http,
            allow_private_cidr=self.allow_private_cidr,
        )
        validated_bucket = _validate_minio_bucket(self.bucket)
        clean_key = validate_minio_object_key(object_key)

        url = f"{validated_endpoint}/{validated_bucket}/{quote(clean_key, safe='/-_.~')}"
        headers = self.build_auth_headers("GET", clean_key)

        try:
            async with client.stream("GET", url, headers=headers, timeout=self.timeout) as response:
                if 300 <= response.status_code <= 399:
                    _raise_redirect_rejected(url, response.status_code)
                if response.status_code != 200:
                    logger.warning("MinIO GET %s returned status %d", url, response.status_code)
                    return None

                chunks: list[bytes] = []
                total_bytes = 0
                async for chunk in response.aiter_bytes():
                    total_bytes += len(chunk)
                    if total_bytes > MAX_ATTACHMENT_BYTES:
                        _raise_attachment_cap_exceeded(object_key)
                    chunks.append(chunk)

                return b"".join(chunks)
        except PlaneExportSecurityError:
            raise
        except Exception as exc:
            logger.warning("MinIO stream error downloading %s: %s", object_key, exc)
            return None


@dataclass
class ExporterConfig:
    """Configuration credentials and parameters for PlaneDbExporter."""

    database_url: str
    out_dir: Path
    workspace_slug: str | None = None
    exclude_project_identifiers: set[str] | list[str] | None = field(
        default_factory=lambda: {"TEST"}
    )
    minio_endpoint: str | None = None
    minio_bucket: str = "plane"
    minio_access_key: str | None = None
    minio_secret_key: str | None = None
    minio_allow_loopback_http: bool = True
    minio_allow_private_cidr: bool = False

    def __post_init__(self) -> None:
        """Initialize ExporterConfig defaults and normalize excluded identifiers."""
        if self.exclude_project_identifiers is None:
            self.exclude_project_identifiers = set()
        else:
            self.exclude_project_identifiers = {
                str(x).strip().upper() for x in self.exclude_project_identifiers if str(x).strip()
            }


PlaneExportConfig = ExporterConfig


def resolve_exporter_config(
    out_dir: Path | str,
    workspace_slug: str | None = None,
    exclude_project_identifiers: set[str] | list[str] | str | None = None,
) -> ExporterConfig:
    """Resolve exporter configuration from environment variables or 0600 secret files."""
    db_url = read_secret_source("PLANE_DATABASE_URL")
    if not db_url:
        msg = (
            "PLANE_DATABASE_URL (or PLANE_DATABASE_URL_FILE) must be set in environment "
            "to execute dump-db."
        )
        raise PlaneExportError(msg)

    minio_ep = read_secret_source("PLANE_MINIO_ENDPOINT")
    if not minio_ep:
        msg = (
            "PLANE_MINIO_ENDPOINT (or PLANE_MINIO_ENDPOINT_FILE) must be set in environment "
            "to execute dump-db."
        )
        raise PlaneExportError(msg)
    minio_bkt = read_secret_source("PLANE_MINIO_BUCKET") or "plane"
    minio_ak = read_secret_source("PLANE_MINIO_ACCESS_KEY")
    minio_sk = read_secret_source("PLANE_MINIO_SECRET_KEY")

    if isinstance(exclude_project_identifiers, str):
        excludes = {x.strip().upper() for x in exclude_project_identifiers.split(",") if x.strip()}
    elif isinstance(exclude_project_identifiers, (set, list)):
        excludes = {str(x).strip().upper() for x in exclude_project_identifiers if str(x).strip()}
    else:
        excludes = {"TEST"}

    return ExporterConfig(
        database_url=db_url,
        out_dir=Path(out_dir).resolve(),
        workspace_slug=workspace_slug,
        exclude_project_identifiers=excludes,
        minio_endpoint=minio_ep,
        minio_bucket=minio_bkt,
        minio_access_key=minio_ak,
        minio_secret_key=minio_sk,
    )


class PlaneDbExporter:
    """Direct PostgreSQL and MinIO exporter extracting lossless Plane snapshot bundles."""

    def __init__(self, config: ExporterConfig) -> None:
        self.config = config

    async def export(self) -> dict[str, Any]:
        """Execute extraction inside Repeatable Read Read-Only transaction."""
        self.config.out_dir.mkdir(parents=True, exist_ok=True)

        minio_downloader: MinioSigV4Downloader | None = None
        if self.config.minio_endpoint:
            minio_downloader = MinioSigV4Downloader(
                endpoint=self.config.minio_endpoint,
                bucket=self.config.minio_bucket,
                access_key=self.config.minio_access_key,
                secret_key=self.config.minio_secret_key,
                allow_loopback_http=self.config.minio_allow_loopback_http,
                allow_private_cidr=self.config.minio_allow_private_cidr,
            )

        # Normalize asyncpg URL (strip postgresql+asyncpg:// if present)
        pg_dsn = self.config.database_url
        if "+asyncpg" in pg_dsn:
            pg_dsn = pg_dsn.replace("+asyncpg", "")

        conn = await asyncpg.connect(pg_dsn)
        try:
            # Begin REPEATABLE READ READ ONLY transaction
            tr = conn.transaction(isolation="repeatable_read", readonly=True)
            await tr.start()
            try:
                summary = await self._export_transactional(conn, minio_downloader)
                await tr.commit()
                return summary
            except Exception:
                await tr.rollback()
                raise
        finally:
            await conn.close()

    async def _export_transactional(
        self,
        conn: asyncpg.Connection,
        minio_downloader: MinioSigV4Downloader | None,
    ) -> dict[str, Any]:
        # 1. Resolve Workspaces
        if self.config.workspace_slug:
            ws_rows = await conn.fetch(
                "SELECT id, name, slug FROM workspaces WHERE slug = $1 AND deleted_at IS NULL",
                self.config.workspace_slug,
            )
        else:
            ws_rows = await conn.fetch(
                "SELECT id, name, slug FROM workspaces WHERE deleted_at IS NULL ORDER BY created_at ASC"
            )

        if not ws_rows:
            msg = f"No active Plane workspaces found (slug filter: {self.config.workspace_slug})."
            raise PlaneExportError(msg)

        total_projects = 0
        total_issues = 0
        total_comments = 0
        total_attachments = 0

        async with httpx.AsyncClient(timeout=30.0, follow_redirects=False) as http_client:
            for ws in ws_rows:
                ws_id = ws["id"]
                ws_slug = _validate_bundle_identifier(
                    ws["slug"], kind="workspace slug", pattern=_SAFE_WORKSPACE_SLUG_RE
                )

                # 2. Resolve Projects in Workspace
                proj_rows = await conn.fetch(
                    "SELECT id, identifier, name, description, network "
                    "FROM projects WHERE workspace_id = $1 AND deleted_at IS NULL "
                    "ORDER BY identifier ASC",
                    ws_id,
                )

                excludes = set(self.config.exclude_project_identifiers or ())
                filtered_projects = [
                    p for p in proj_rows if p["identifier"].upper() not in excludes
                ]

                if not filtered_projects:
                    continue

                # 3. Workspace Members
                members_data = await self._export_members(conn, ws_id)

                for proj in filtered_projects:
                    p_id = proj["id"]
                    p_ident = _validate_bundle_identifier(
                        proj["identifier"], kind="project", pattern=_SAFE_PROJECT_IDENT_RE
                    )

                    # Export per-workspace/per-project PlaneBundle directory
                    proj_bundle_dir, att_dir = _prepare_confined_bundle_dirs(
                        self.config.out_dir, ws_slug, p_ident
                    )

                    # Export Project metadata
                    project_dict = {
                        "id": str(p_id),
                        "identifier": p_ident,
                        "name": proj["name"],
                        "description": proj["description"] or "",
                        "network": proj["network"]
                        if "network" in proj and proj["network"] is not None
                        else 2,
                    }
                    (proj_bundle_dir / "project.json").write_text(
                        json.dumps([project_dict], indent=2), encoding="utf-8"
                    )

                    # Export States
                    states_data = await self._export_states(conn, p_id)
                    (proj_bundle_dir / "states.json").write_text(
                        json.dumps(states_data, indent=2), encoding="utf-8"
                    )

                    # Export Labels
                    labels_data = await self._export_labels(conn, p_id)
                    (proj_bundle_dir / "labels.json").write_text(
                        json.dumps(labels_data, indent=2), encoding="utf-8"
                    )

                    # Export Cycles
                    cycles_data = await self._export_cycles(conn, p_id)
                    (proj_bundle_dir / "cycles.json").write_text(
                        json.dumps(cycles_data, indent=2), encoding="utf-8"
                    )

                    # Export Modules
                    modules_data = await self._export_modules(conn, p_id)
                    (proj_bundle_dir / "modules.json").write_text(
                        json.dumps(modules_data, indent=2), encoding="utf-8"
                    )

                    # Export Issues with joined relations
                    issues_data, issue_ids = await self._export_issues(conn, p_id)
                    (proj_bundle_dir / "issues.json").write_text(
                        json.dumps(issues_data, indent=2), encoding="utf-8"
                    )

                    # Export Comments
                    comments_data = await self._export_comments(conn, issue_ids)
                    (proj_bundle_dir / "comments.json").write_text(
                        json.dumps(comments_data, indent=2), encoding="utf-8"
                    )

                    # Export Relations
                    relations_data = await self._export_relations(conn, issue_ids)
                    (proj_bundle_dir / "relations.json").write_text(
                        json.dumps(relations_data, indent=2), encoding="utf-8"
                    )

                    # Export Members
                    (proj_bundle_dir / "members.json").write_text(
                        json.dumps(members_data, indent=2), encoding="utf-8"
                    )

                    # Export Attachments from MinIO
                    downloaded_cnt = await self._export_attachments(
                        conn=conn,
                        http_client=http_client,
                        minio_downloader=minio_downloader,
                        p_id=p_id,
                        issues_data=issues_data,
                        comments_data=comments_data,
                        att_dir=att_dir,
                    )

                    total_projects += 1
                    total_issues += len(issues_data)
                    total_comments += len(comments_data)
                    total_attachments += downloaded_cnt

        return {
            "projects_exported": total_projects,
            "issues_exported": total_issues,
            "comments_exported": total_comments,
            "attachments_exported": total_attachments,
            "out_dir": str(self.config.out_dir),
        }

    async def _export_members(self, conn: asyncpg.Connection, ws_id: Any) -> list[dict[str, Any]]:
        # Omit password, token, and secret columns strictly
        query = """
        SELECT u.id, u.email, u.first_name, u.last_name, u.display_name, wm.role
        FROM users u
        JOIN workspace_members wm ON u.id = wm.member_id
        WHERE wm.workspace_id = $1 AND wm.deleted_at IS NULL
        ORDER BY u.email ASC
        """
        rows = await conn.fetch(query, ws_id)
        result: list[dict[str, Any]] = []
        for r in rows:
            first = r["first_name"] if r.get("first_name") else ""
            last = r["last_name"] if r.get("last_name") else ""
            disp = r["display_name"] if r.get("display_name") else ""
            if not disp:
                disp = f"{first} {last}".strip() or r["email"]
            result.append(
                {
                    "id": str(r["id"]),
                    "email": r["email"],
                    "first_name": first,
                    "last_name": last,
                    "display_name": disp,
                    "role": r["role"] if "role" in r else 20,
                }
            )
        return result

    async def _export_states(self, conn: asyncpg.Connection, p_id: Any) -> list[dict[str, Any]]:
        query = """
        SELECT id, name, color, "group", sequence, project_id
        FROM states
        WHERE project_id = $1 AND deleted_at IS NULL
        ORDER BY sequence ASC, name ASC
        """
        rows = await conn.fetch(query, p_id)
        return [
            {
                "id": str(r["id"]),
                "name": r["name"],
                "color": r["color"] if r.get("color") else "#A3A3A3",
                "group": (r["group"] or "unstarted").lower() if r.get("group") else "unstarted",
                "sequence": r["sequence"] if "sequence" in r and r["sequence"] is not None else 0,
                "project": str(r["project_id"]) if r.get("project_id") else str(p_id),
            }
            for r in rows
        ]

    async def _export_labels(self, conn: asyncpg.Connection, p_id: Any) -> list[dict[str, Any]]:
        query = """
        SELECT id, name, color, project_id
        FROM labels
        WHERE project_id = $1 AND deleted_at IS NULL
        ORDER BY name ASC
        """
        rows = await conn.fetch(query, p_id)
        return [
            {
                "id": str(r["id"]),
                "name": r["name"],
                "color": r["color"] if r.get("color") else "#3B82F6",
                "project": str(r["project_id"]) if r.get("project_id") else str(p_id),
            }
            for r in rows
        ]

    async def _export_cycles(self, conn: asyncpg.Connection, p_id: Any) -> list[dict[str, Any]]:
        query = """
        SELECT id, name, description, start_date, end_date, project_id
        FROM cycles
        WHERE project_id = $1 AND deleted_at IS NULL
        ORDER BY start_date ASC NULLS LAST, name ASC
        """
        rows = await conn.fetch(query, p_id)
        now = datetime.datetime.now(datetime.UTC).date()
        result: list[dict[str, Any]] = []
        for r in rows:
            status = "upcoming"
            sd = r.get("start_date")
            ed = r.get("end_date")
            if sd and ed:
                if isinstance(sd, str):
                    with contextlib.suppress(ValueError):
                        sd = datetime.date.fromisoformat(sd)
                if isinstance(ed, str):
                    with contextlib.suppress(ValueError):
                        ed = datetime.date.fromisoformat(ed)
                sd_val = sd.date() if isinstance(sd, datetime.datetime) else sd
                ed_val = ed.date() if isinstance(ed, datetime.datetime) else ed
                if isinstance(sd_val, datetime.date) and isinstance(ed_val, datetime.date):
                    if sd_val <= now <= ed_val:
                        status = "active"
                    elif now > ed_val:
                        status = "completed"
            if r.get("status"):
                status = str(r["status"]).lower()
            result.append(
                {
                    "id": str(r["id"]),
                    "name": r["name"],
                    "description": r["description"] if r.get("description") else "",
                    "start_date": str(r["start_date"]) if r.get("start_date") else None,
                    "end_date": str(r["end_date"]) if r.get("end_date") else None,
                    "status": status,
                    "project": str(r["project_id"]) if r.get("project_id") else str(p_id),
                }
            )
        return result

    async def _export_modules(self, conn: asyncpg.Connection, p_id: Any) -> list[dict[str, Any]]:
        query = """
        SELECT id, name, description, status, lead_id, start_date, target_date, project_id
        FROM modules
        WHERE project_id = $1 AND deleted_at IS NULL
        ORDER BY name ASC
        """
        rows = await conn.fetch(query, p_id)
        return [
            {
                "id": str(r["id"]),
                "name": r["name"],
                "description": r["description"] if r.get("description") else "",
                "status": r["status"] if r.get("status") else "planned",
                "lead": str(r["lead_id"]) if r.get("lead_id") else None,
                "start_date": str(r["start_date"]) if r.get("start_date") else None,
                "target_date": str(r["target_date"]) if r.get("target_date") else None,
                "project": str(r["project_id"]) if r.get("project_id") else str(p_id),
            }
            for r in rows
        ]

    async def _export_issues(
        self, conn: asyncpg.Connection, p_id: Any
    ) -> tuple[list[dict[str, Any]], list[Any]]:
        query = """
        SELECT id, sequence_id, name, description_html, description_stripped, state_id,
               priority, parent_id, project_id, created_by_id, created_at, updated_at,
               start_date, target_date, archived_at
        FROM issues
        WHERE project_id = $1 AND deleted_at IS NULL
        ORDER BY sequence_id ASC
        """
        rows = await conn.fetch(query, p_id)
        issue_ids = [r["id"] for r in rows]

        if not issue_ids:
            return [], []

        # Join sub-tables: cycle_issues, module_issues, issue_labels, issue_assignees
        cycle_map: dict[str, str] = {}
        try:
            c_rows = await conn.fetch(
                "SELECT issue_id, cycle_id FROM cycle_issues WHERE issue_id = ANY($1) AND deleted_at IS NULL",
                issue_ids,
            )
            for cr in c_rows:
                cycle_map[str(cr["issue_id"])] = str(cr["cycle_id"])
        except Exception:
            pass

        module_map: dict[str, str] = {}
        try:
            m_rows = await conn.fetch(
                "SELECT issue_id, module_id FROM module_issues WHERE issue_id = ANY($1) AND deleted_at IS NULL",
                issue_ids,
            )
            for mr in m_rows:
                module_map[str(mr["issue_id"])] = str(mr["module_id"])
        except Exception:
            pass

        label_map: dict[str, list[str]] = {}
        try:
            lbl_rows = await conn.fetch(
                "SELECT issue_id, label_id FROM issue_labels WHERE issue_id = ANY($1) AND deleted_at IS NULL",
                issue_ids,
            )
            for lr in lbl_rows:
                label_map.setdefault(str(lr["issue_id"]), []).append(str(lr["label_id"]))
        except Exception:
            pass

        assignee_map: dict[str, list[str]] = {}
        try:
            ass_rows = await conn.fetch(
                "SELECT issue_id, assignee_id FROM issue_assignees WHERE issue_id = ANY($1) AND deleted_at IS NULL",
                issue_ids,
            )
            for ar in ass_rows:
                assignee_map.setdefault(str(ar["issue_id"]), []).append(str(ar["assignee_id"]))
        except Exception:
            pass

        issues_data: list[dict[str, Any]] = []
        for r in rows:
            i_id_str = str(r["id"])
            c_at = (
                r.get("created_at")
                if hasattr(r, "get")
                else (r["created_at"] if "created_at" in r else None)
            )
            u_at = (
                r.get("updated_at")
                if hasattr(r, "get")
                else (r["updated_at"] if "updated_at" in r else None)
            )
            a_at = (
                r.get("archived_at")
                if hasattr(r, "get")
                else (r["archived_at"] if "archived_at" in r else None)
            )
            c_at_str = (
                c_at.isoformat()
                if c_at is not None and hasattr(c_at, "isoformat")
                else (str(c_at) if c_at else None)
            )
            u_at_str = (
                u_at.isoformat()
                if u_at is not None and hasattr(u_at, "isoformat")
                else (str(u_at) if u_at else None)
            )
            a_at_str = (
                a_at.isoformat()
                if a_at is not None and hasattr(a_at, "isoformat")
                else (str(a_at) if a_at else None)
            )

            issues_data.append(
                {
                    "id": i_id_str,
                    "sequence_id": r["sequence_id"],
                    "name": r["name"],
                    "description_html": r["description_html"] if "description_html" in r else "",
                    "description_stripped": r["description_stripped"]
                    if "description_stripped" in r
                    else "",
                    "state_id": str(r["state_id"]) if r.get("state_id") else None,
                    "priority": (r["priority"] or "none").lower() if r.get("priority") else "none",
                    "parent_id": str(r["parent_id"]) if r.get("parent_id") else None,
                    "cycle_id": cycle_map.get(i_id_str),
                    "module_id": module_map.get(i_id_str),
                    "labels": label_map.get(i_id_str, []),
                    "assignees": assignee_map.get(i_id_str, []),
                    "created_by": str(r["created_by_id"]) if r.get("created_by_id") else None,
                    "created_at": c_at_str,
                    "updated_at": u_at_str,
                    "archived_at": a_at_str,
                    "start_date": str(r["start_date"]) if r.get("start_date") else None,
                    "target_date": str(r["target_date"]) if r.get("target_date") else None,
                    "project": str(r["project_id"]) if r.get("project_id") else str(p_id),
                }
            )

        return issues_data, issue_ids

    async def _export_comments(
        self, conn: asyncpg.Connection, issue_ids: list[Any]
    ) -> list[dict[str, Any]]:
        if not issue_ids:
            return []
        query = """
        SELECT id, issue_id, comment_html, comment_json, actor_id, parent_id, created_at
        FROM issue_comments
        WHERE issue_id = ANY($1) AND deleted_at IS NULL
        ORDER BY created_at ASC
        """
        rows = await conn.fetch(query, issue_ids)
        result: list[dict[str, Any]] = []
        for r in rows:
            c_at = (
                r.get("created_at")
                if hasattr(r, "get")
                else (r["created_at"] if "created_at" in r else None)
            )
            c_at_str = (
                c_at.isoformat()
                if c_at is not None and hasattr(c_at, "isoformat")
                else (str(c_at) if c_at else None)
            )
            parent_comment = r.get("parent_id") or r.get("parent_comment_id")
            result.append(
                {
                    "id": str(r["id"]),
                    "issue_id": str(r["issue_id"]),
                    "comment_html": r["comment_html"] if "comment_html" in r else "",
                    "comment_json": r["comment_json"] if r.get("comment_json") else None,
                    "actor": str(r["actor_id"]) if r.get("actor_id") else None,
                    "created_by": str(r["actor_id"]) if r.get("actor_id") else None,
                    "parent_comment": str(parent_comment) if parent_comment else None,
                    "created_at": c_at_str,
                }
            )
        return result

    async def _export_relations(
        self, conn: asyncpg.Connection, issue_ids: list[Any]
    ) -> list[dict[str, Any]]:
        if not issue_ids:
            return []
        query = """
        SELECT id, issue_id, related_issue_id, relation_type
        FROM issue_relations
        WHERE issue_id = ANY($1) AND deleted_at IS NULL
        """
        rows = await conn.fetch(query, issue_ids)
        return [
            {
                "id": str(r["id"]),
                "issue_id": str(r["issue_id"]),
                "related_issue_id": str(r["related_issue_id"]),
                "relation_type": r["relation_type"] or "relates_to",
            }
            for r in rows
        ]

    async def _export_attachments(
        self,
        conn: asyncpg.Connection,
        http_client: httpx.AsyncClient,
        minio_downloader: MinioSigV4Downloader | None,
        p_id: Any,
        issues_data: list[dict[str, Any]],
        comments_data: list[dict[str, Any]],
        att_dir: Path,
    ) -> int:
        asset_keys: dict[str, str] = {}  # key -> filename

        # 1. Inspect file_assets table if it exists in Plane DB
        try:
            asset_rows = await conn.fetch(
                "SELECT * FROM file_assets WHERE project_id = $1 AND deleted_at IS NULL",
                p_id,
            )
            for ar in asset_rows:
                k = ar.get("asset") or ar.get("key")
                if not k:
                    continue
                fn = ""
                raw_attrs = ar.get("attributes")
                if isinstance(raw_attrs, str):
                    try:
                        attrs = json.loads(raw_attrs)
                        fn = attrs.get("name") or ""
                    except Exception:
                        pass
                elif isinstance(raw_attrs, dict):
                    fn = raw_attrs.get("name") or ""
                if not fn:
                    fn = ar.get("name") or Path(k).name
                asset_keys[k] = fn
        except Exception:
            # file_assets table might not exist
            pass

        # 2. Extract asset references from HTML bodies
        asset_pattern = re.compile(
            r"""(?:href|src)=['"]([^'"]*(?:/api/assets/v1/workspace/|uploads/)[^'"]+)['"]""",
            re.IGNORECASE,
        )
        for iss in issues_data:
            desc = iss.get("description_html") or ""
            for match in asset_pattern.finditer(desc):
                full_url = match.group(1)
                fn = Path(full_url.split("?")[0]).name
                if fn and full_url not in asset_keys:
                    asset_keys[full_url] = fn

        for comm in comments_data:
            c_html = comm.get("comment_html") or ""
            for match in asset_pattern.finditer(c_html):
                full_url = match.group(1)
                fn = Path(full_url.split("?")[0]).name
                if fn and full_url not in asset_keys:
                    asset_keys[full_url] = fn

        if not asset_keys or not minio_downloader:
            return 0

        manifest: list[dict[str, Any]] = []
        downloaded_count = 0

        for obj_key, orig_fn in asset_keys.items():
            validate_minio_object_key(obj_key)
            safe_name, dest_file = _derive_safe_attachment_path(orig_fn, att_dir, obj_key)

            raw_bytes = await minio_downloader.download_object(http_client, obj_key)
            if raw_bytes is not None:
                dest_file.write_bytes(raw_bytes)
                downloaded_count += 1
                manifest.append(
                    {
                        "original_key": obj_key,
                        "original_filename": orig_fn,
                        "saved_filename": safe_name,
                        "byte_size": len(raw_bytes),
                        "sha256": hashlib.sha256(raw_bytes).hexdigest(),
                    }
                )

        if manifest:
            manifest_path = att_dir / "manifest.json"
            if manifest_path.is_symlink():
                msg = f"Refusing symlink manifest path: {manifest_path}"
                raise PlaneExportSecurityError(msg)
            manifest_path.write_text(json.dumps(manifest, indent=2), encoding="utf-8")

        return downloaded_count
