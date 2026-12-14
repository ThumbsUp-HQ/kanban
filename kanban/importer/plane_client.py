# Copyright 2026 Kanban Platform Contributors
# Apache-2.0 License. See LICENSE for details.
"""Plane snapshot & API client with hardened SSRF defenses (KB-P6-01, S1.3, S15.5)."""

from __future__ import annotations

import asyncio
import ipaddress
import json
import logging
import math
import os
import re
import socket
from dataclasses import dataclass, field
from ipaddress import IPv4Address, IPv4Network, IPv6Address, IPv6Network
from pathlib import Path
from typing import TYPE_CHECKING, Any, Final, TypeVar
from urllib.parse import quote, urlparse

import httpx
from pydantic import BaseModel, ConfigDict, Field, ValidationError

from kanban.api.problems import ProblemException
from kanban.security.ssrf import (
    DefaultAsyncHostResolver,
    SSRFBlockedError,
    is_public_global_ip,
    resolve_and_select_pinned_ip,
    validate_not_redirect,
)

if TYPE_CHECKING:
    from collections.abc import Awaitable, Callable, Sequence

logger = logging.getLogger(__name__)

MAX_PAGE_BYTES: int = 25 * 1024 * 1024  # 25 MiB limit per page / attachment
DEFAULT_TIMEOUT_SECONDS: float = 15.0

_STREAM_CHUNK_SIZE: Final[int] = 65536
_MAX_PORT: Final[int] = 65535
_MAX_RETRY_DELAY_SECONDS: Final[float] = 10.0
_ERROR_SNIPPET_BYTES: Final[int] = 200
_HTTP_DEFAULT_PORT: Final[int] = 80
_HTTPS_DEFAULT_PORT: Final[int] = 443
_ASCII_CONTROL_UPPER: Final[int] = 0x20
_ASCII_DEL: Final[int] = 0x7F

_LOOPBACK_HOSTNAMES: Final[frozenset[str]] = frozenset({"localhost", "127.0.0.1", "::1"})
_BLOCKED_METADATA_HOSTS: Final[frozenset[str]] = frozenset(
    {"metadata.google.internal", "metadata.azure.internal", "metadata"}
)
_RFC1918_AND_ULA_NETWORKS: Final[tuple[IPv4Network | IPv6Network, ...]] = (
    ipaddress.ip_network("10.0.0.0/8"),
    ipaddress.ip_network("172.16.0.0/12"),
    ipaddress.ip_network("192.168.0.0/16"),
    ipaddress.ip_network("fc00::/7"),
)
_SAFE_PATH_SEGMENT_RE: Final[re.Pattern[str]] = re.compile(r"^[A-Za-z0-9][A-Za-z0-9._-]{0,127}$")


class PlaneClientError(Exception):
    """Base exception for Plane client and bundle reading failures."""


class PlaneSecurityError(PlaneClientError):
    """Raised when an SSRF, invalid scheme, or unsafe network condition is detected."""


class PlaneProject(BaseModel):
    """Pydantic model representing a Plane Project."""

    model_config = ConfigDict(extra="ignore")

    id: str
    identifier: str
    name: str
    description: str | None = None
    network: int | str | None = None


class PlaneState(BaseModel):
    """Pydantic model representing a Plane Workflow State."""

    model_config = ConfigDict(extra="ignore")

    id: str
    name: str
    color: str | None = None
    group: str = "unstarted"  # backlog, unstarted, started, completed, cancelled
    sequence: int | None = 0
    project: str | None = None


class PlaneLabel(BaseModel):
    """Pydantic model representing a Plane Label."""

    model_config = ConfigDict(extra="ignore")

    id: str
    name: str
    color: str | None = None
    project: str | None = None


class PlaneCycle(BaseModel):
    """Pydantic model representing a Plane Cycle."""

    model_config = ConfigDict(extra="ignore")

    id: str
    name: str
    description: str | None = None
    start_date: str | None = None
    end_date: str | None = None
    status: str = "upcoming"  # upcoming, active, completed
    project: str | None = None


class PlaneModule(BaseModel):
    """Pydantic model representing a Plane Module."""

    model_config = ConfigDict(extra="ignore")

    id: str
    name: str
    description: str | None = None
    status: str | None = None
    lead: str | None = None
    start_date: str | None = None
    target_date: str | None = None
    archived_at: str | None = None
    project: str | None = None


class PlaneIssue(BaseModel):
    """Pydantic model representing a Plane Issue."""

    model_config = ConfigDict(extra="ignore")

    id: str
    sequence_id: int
    name: str
    description_html: str | None = None
    description_stripped: str | None = None
    state_id: str | None = None
    state: str | None = None
    priority: str | None = "none"  # urgent, high, medium, low, none
    parent: str | None = None
    parent_id: str | None = None
    cycle_id: str | None = None
    cycle: str | None = None
    module_id: str | None = None
    module: str | None = None
    labels: list[str] = Field(default_factory=list)
    assignees: list[str] = Field(default_factory=list)
    created_by: str | None = None
    created_at: str | None = None
    updated_at: str | None = None
    start_date: str | None = None
    target_date: str | None = None
    archived_at: str | None = None
    project: str | None = None


class PlaneComment(BaseModel):
    """Pydantic model representing a Plane Comment."""

    model_config = ConfigDict(extra="ignore")

    id: str
    issue_id: str | None = None
    issue: str | None = None
    comment_html: str | None = None
    comment_json: Any | None = None
    actor: str | None = None
    created_by: str | None = None
    parent_comment: str | None = None
    created_at: str | None = None


class PlaneRelation(BaseModel):
    """Pydantic model representing a Plane Issue Relation/Link."""

    model_config = ConfigDict(extra="ignore")

    id: str
    issue: str | None = None
    issue_id: str | None = None
    related_issue: str | None = None
    related_issue_id: str | None = None
    relation_type: str = "relates_to"  # blocking, blocked_by, relates_to, duplicate


class PlaneMember(BaseModel):
    """Pydantic model representing a Plane Workspace/Project Member."""

    model_config = ConfigDict(extra="ignore")

    id: str
    email: str | None = None
    first_name: str | None = None
    last_name: str | None = None
    display_name: str | None = None
    role: Any | None = None


@dataclass
class PlaneBundle:
    """In-memory bundle of parsed Plane export artifacts."""

    projects: list[PlaneProject] = field(default_factory=list)
    states: list[PlaneState] = field(default_factory=list)
    labels: list[PlaneLabel] = field(default_factory=list)
    cycles: list[PlaneCycle] = field(default_factory=list)
    modules: list[PlaneModule] = field(default_factory=list)
    issues: list[PlaneIssue] = field(default_factory=list)
    comments: list[PlaneComment] = field(default_factory=list)
    relations: list[PlaneRelation] = field(default_factory=list)
    members: list[PlaneMember] = field(default_factory=list)
    attachments: dict[str, bytes] = field(default_factory=dict)


T = TypeVar("T", bound=BaseModel)

type PlaneHostResolver = Callable[
    [str],
    (
        Sequence[str | IPv4Address | IPv6Address]
        | Awaitable[Sequence[str | IPv4Address | IPv6Address]]
    ),
]


def _has_control_or_whitespace(value: str) -> bool:
    return any(
        ch.isspace() or ord(ch) < _ASCII_CONTROL_UPPER or ord(ch) == _ASCII_DEL for ch in value
    )


def validate_path_segment(value: str, field_name: str = "segment") -> str:
    """Validate a Plane workspace, identifier, or ID token for safe URL path interpolation."""
    if not value:
        msg = f"Invalid {field_name}: must be a non-empty path-safe token."
        raise PlaneSecurityError(msg)
    if (
        _has_control_or_whitespace(value)
        or any(ch in value for ch in ("/", "\\", "%", "?", "#"))
        or ".." in value
    ):
        msg = f"Invalid {field_name} {value!r}: path traversal or delimiter injection rejected."
        raise PlaneSecurityError(msg)
    if not _SAFE_PATH_SEGMENT_RE.fullmatch(value):
        msg = f"Invalid {field_name} {value!r}: contains disallowed characters or exceeds length."
        raise PlaneSecurityError(msg)
    return value


def _is_ip_literal(host: str) -> bool:
    try:
        ipaddress.ip_address(host.strip("[]"))
    except ValueError:
        return False
    return True


def _validate_scheme(
    scheme: str,
    url: str,
    *,
    allow_loopback_http: bool,
    is_loopback_host: bool,
) -> None:
    if scheme == "http":
        if not (allow_loopback_http and is_loopback_host):
            msg = f"HTTP scheme forbidden for remote Plane target: {url!r}. HTTPS is required."
            raise PlaneSecurityError(msg)
    elif scheme != "https":
        msg = f"Unsupported URL scheme: {scheme!r}. Must be HTTPS."
        raise PlaneSecurityError(msg)


def _check_ip_security(
    ip_obj: IPv4Address | IPv6Address,
    *,
    allow_loopback_http: bool,
    is_loopback_host: bool,
    allow_private_cidr: bool = False,
) -> None:
    if is_public_global_ip(ip_obj):
        return

    ip_str = str(ip_obj)
    if ip_obj.is_loopback:
        if allow_loopback_http and is_loopback_host:
            return
        msg = f"Target resolved to loopback IP {ip_str}, which is blocked."
        raise PlaneSecurityError(msg)

    if allow_private_cidr and any(ip_obj in net for net in _RFC1918_AND_ULA_NETWORKS):
        return

    msg = f"Target resolved to blocked private/reserved IP {ip_str}."
    raise PlaneSecurityError(msg)


def _parse_and_validate_url_parts(
    url: str,
    *,
    allow_loopback_http: bool,
    allow_query_or_fragment: bool = True,
) -> tuple[str, str, int, int | None, bool]:
    if not url or _has_control_or_whitespace(url):
        msg = f"Invalid URL: empty or contains control/whitespace characters in {url!r}"
        raise PlaneSecurityError(msg)

    parsed = urlparse(url)
    scheme = parsed.scheme.lower()
    hostname = parsed.hostname

    if not hostname:
        msg = f"Invalid URL: missing hostname in {url!r}"
        raise PlaneSecurityError(msg)

    if parsed.username is not None or parsed.password is not None:
        msg = f"Invalid URL: embedded credentials are forbidden in {url!r}"
        raise PlaneSecurityError(msg)

    if not allow_query_or_fragment and (parsed.query or parsed.fragment):
        msg = f"Invalid base URL: query and fragment are forbidden in {url!r}"
        raise PlaneSecurityError(msg)

    try:
        explicit_port = parsed.port
    except ValueError as exc:
        msg = f"Invalid port in URL {url!r}: {exc}"
        raise PlaneSecurityError(msg) from exc

    if explicit_port is not None and (explicit_port < 1 or explicit_port > _MAX_PORT):
        msg = f"Invalid out-of-range port {explicit_port} in URL {url!r}"
        raise PlaneSecurityError(msg)

    clean_host = hostname.strip("[]").rstrip(".").lower()
    if not clean_host or clean_host in _BLOCKED_METADATA_HOSTS:
        msg = f"Blocked or invalid hostname {hostname!r} in URL {url!r}"
        raise PlaneSecurityError(msg)

    is_loopback_host = clean_host in _LOOPBACK_HOSTNAMES
    _validate_scheme(
        scheme,
        url,
        allow_loopback_http=allow_loopback_http,
        is_loopback_host=is_loopback_host,
    )

    default_port = _HTTPS_DEFAULT_PORT if scheme == "https" else _HTTP_DEFAULT_PORT
    effective_port = explicit_port if explicit_port is not None else default_port
    return scheme, clean_host, effective_port, explicit_port, is_loopback_host


def _coerce_ip_records(
    raw_records: Sequence[str | IPv4Address | IPv6Address],
    hostname: str,
) -> list[IPv4Address | IPv6Address]:
    records: list[IPv4Address | IPv6Address] = []
    for rec in raw_records:
        if isinstance(rec, (IPv4Address, IPv6Address)):
            records.append(rec)
        else:
            cleaned = str(rec).strip().strip("[]").split("%")[0]
            try:
                records.append(ipaddress.ip_address(cleaned))
            except ValueError as exc:
                msg = f"Invalid IP record {rec!r} returned for hostname {hostname!r}"
                raise PlaneSecurityError(msg) from exc
    return records


def validate_target_url(
    url: str,
    *,
    allow_loopback_http: bool = False,
    allow_private_cidr: bool = False,
) -> tuple[str, list[str]]:
    """Validate URL scheme and resolve target hostname with strict SSRF defenses."""
    _scheme, clean_host, port, _explicit_port, is_loopback_host = _parse_and_validate_url_parts(
        url,
        allow_loopback_http=allow_loopback_http,
    )

    try:
        ip_obj = ipaddress.ip_address(clean_host)
        ip_list: list[IPv4Address | IPv6Address] = [ip_obj]
    except ValueError:
        if clean_host == "localhost":
            ip_list = [ipaddress.ip_address("127.0.0.1")]
        else:
            try:
                addr_infos = socket.getaddrinfo(clean_host, port, proto=socket.IPPROTO_TCP)
                ip_list = _coerce_ip_records(
                    [str(info[4][0]) for info in addr_infos],
                    clean_host,
                )
            except OSError as exc:
                msg = f"DNS resolution failed for hostname {clean_host!r}: {exc}"
                raise PlaneSecurityError(msg) from exc

    if not ip_list:
        msg = f"DNS resolution returned zero records for hostname {clean_host!r}"
        raise PlaneSecurityError(msg)

    resolved_ips: list[str] = []
    for ip_item in ip_list:
        _check_ip_security(
            ip_item,
            allow_loopback_http=allow_loopback_http,
            is_loopback_host=is_loopback_host,
            allow_private_cidr=allow_private_cidr,
        )
        resolved_ips.append(str(ip_item))

    return clean_host, resolved_ips


async def _run_async_resolver(
    active_resolver: object,
    host: str,
) -> list[IPv4Address | IPv6Address]:
    if hasattr(active_resolver, "resolve"):
        raw_res = active_resolver.resolve(host)
    elif callable(active_resolver):
        raw_res = active_resolver(host)
    else:
        msg = f"Invalid DNS resolver: {active_resolver!r}"
        raise PlaneSecurityError(msg)

    if asyncio.iscoroutine(raw_res) or hasattr(raw_res, "__await__"):
        raw_records = await raw_res
    else:
        raw_records = raw_res
    return _coerce_ip_records(raw_records, host)


async def _resolve_override_records(
    clean_host: str,
    port: int,
    resolver: object | None,
) -> list[IPv4Address | IPv6Address]:
    """Resolve hostname records when operator SSRF override flags are enabled."""
    if resolver is not None:
        return await _run_async_resolver(resolver, clean_host)
    if _is_ip_literal(clean_host):
        return [ipaddress.ip_address(clean_host)]
    if clean_host == "localhost":
        return [ipaddress.ip_address("127.0.0.1")]
    try:
        default_records = await DefaultAsyncHostResolver(port=port).resolve(clean_host)
    except ProblemException as exc:
        raise PlaneSecurityError(exc.detail) from exc
    return list(default_records)


async def _resolve_target_pinned_ip(
    url: str,
    *,
    allow_loopback_http: bool = False,
    allow_private_cidr: bool = False,
    resolver: object | None = None,
    allow_query_or_fragment: bool = True,
) -> tuple[IPv4Address | IPv6Address, str, str]:
    """Validate URL, resolve all DNS records once, and return a pinned IP."""
    scheme, clean_host, port, _explicit_port, is_loopback_host = _parse_and_validate_url_parts(
        url,
        allow_loopback_http=allow_loopback_http,
        allow_query_or_fragment=allow_query_or_fragment,
    )

    if not allow_loopback_http and not allow_private_cidr:
        effective_resolver: object
        if resolver is not None:
            effective_resolver = resolver
        elif _is_ip_literal(clean_host):
            literal_ip = ipaddress.ip_address(clean_host)
            effective_resolver = lambda _h: [literal_ip]  # noqa: E731
        else:
            effective_resolver = DefaultAsyncHostResolver(port=port)

        try:
            pinned_ip = await resolve_and_select_pinned_ip(
                clean_host,
                resolver=effective_resolver,  # type: ignore[arg-type]
            )
        except (SSRFBlockedError, ProblemException) as exc:
            raise PlaneSecurityError(exc.detail) from exc
        return pinned_ip, scheme, clean_host

    records = await _resolve_override_records(clean_host, port, resolver)
    if not records:
        msg = f"DNS resolution returned zero records for hostname {clean_host!r}"
        raise PlaneSecurityError(msg)

    for ip_item in records:
        _check_ip_security(
            ip_item,
            allow_loopback_http=allow_loopback_http,
            is_loopback_host=is_loopback_host,
            allow_private_cidr=allow_private_cidr,
        )

    return records[0], scheme, clean_host


def _build_pinned_request_parts(
    request_url: httpx.URL,
    headers: httpx.Headers,
    extensions: dict[str, Any],
    *,
    pinned_ip: IPv4Address | IPv6Address,
    orig_host: str,
) -> tuple[httpx.URL, httpx.Headers, dict[str, Any]]:
    scheme = request_url.scheme.lower()
    host_in_header = f"[{orig_host}]" if ":" in orig_host else orig_host
    host_header = (
        f"{host_in_header}:{request_url.port}" if request_url.port is not None else host_in_header
    )
    pinned_headers = httpx.Headers(headers)
    pinned_headers["host"] = host_header

    pinned_extensions = dict(extensions)
    if scheme == "https" and not _is_ip_literal(orig_host):
        pinned_extensions["sni_hostname"] = orig_host

    pinned_url = request_url.copy_with(host=str(pinned_ip))
    return pinned_url, pinned_headers, pinned_extensions


@dataclass(frozen=True, slots=True)
class PinnedTargetPolicy:
    """Validated target pinning policy for PinnedPlaneTransport."""

    pinned_ip: IPv4Address | IPv6Address
    expected_host: str
    expected_scheme: str = "https"
    allow_loopback_http: bool = False
    allow_private_cidr: bool = False


class PinnedPlaneTransport(httpx.AsyncBaseTransport):
    """HTTPX transport pinning requests to a validated IP literal with Host and SNI preserved."""

    def __init__(
        self,
        policy: PinnedTargetPolicy,
        *,
        inner_transport: httpx.AsyncBaseTransport | None = None,
    ) -> None:
        """Initialize pinned transport with target policy and optional inner transport."""
        self.pinned_ip = policy.pinned_ip
        self.expected_host = policy.expected_host.strip("[]").rstrip(".").lower()
        self.expected_scheme = policy.expected_scheme.lower()
        self.allow_loopback_http = policy.allow_loopback_http
        self.allow_private_cidr = policy.allow_private_cidr
        self._inner: httpx.AsyncBaseTransport = (
            inner_transport if inner_transport is not None else httpx.AsyncHTTPTransport()
        )

    async def handle_async_request(self, request: httpx.Request) -> httpx.Response:
        """Pin outbound HTTP request to self.pinned_ip without re-resolving DNS."""
        scheme = request.url.scheme.lower()
        if scheme != self.expected_scheme:
            msg = f"Scheme mismatch in pinned transport: {scheme!r} != {self.expected_scheme!r}"
            raise PlaneSecurityError(msg)

        if request.url.username or request.url.password:
            msg = "Target URL must not embed credentials."
            raise PlaneSecurityError(msg)

        req_host = (request.url.host or "").strip("[]").rstrip(".").lower()
        if req_host != self.expected_host:
            msg = f"Host mismatch in pinned transport: {req_host!r} != {self.expected_host!r}"
            raise PlaneSecurityError(msg)

        is_loopback_host = req_host in _LOOPBACK_HOSTNAMES
        _validate_scheme(
            scheme,
            str(request.url),
            allow_loopback_http=self.allow_loopback_http,
            is_loopback_host=is_loopback_host,
        )
        _check_ip_security(
            self.pinned_ip,
            allow_loopback_http=self.allow_loopback_http,
            is_loopback_host=is_loopback_host,
            allow_private_cidr=self.allow_private_cidr,
        )

        pinned_url, pinned_headers, pinned_extensions = _build_pinned_request_parts(
            request.url,
            request.headers,
            dict(request.extensions),
            pinned_ip=self.pinned_ip,
            orig_host=req_host,
        )
        pinned_request = httpx.Request(
            method=request.method,
            url=pinned_url,
            headers=pinned_headers,
            stream=request.stream,
            extensions=pinned_extensions,
        )
        return await self._inner.handle_async_request(pinned_request)

    async def aclose(self) -> None:
        """Close the wrapped HTTPX transport."""
        await self._inner.aclose()


class PlaneClient:
    """Client for reading exported Plane bundles or fetching snapshots via live API."""

    def __init__(
        self,
        *,
        allow_loopback_http: bool = False,
        allow_private_cidr: bool = False,
        timeout_seconds: float = DEFAULT_TIMEOUT_SECONDS,
        transport: httpx.AsyncBaseTransport | None = None,
        resolver: object | None = None,
    ) -> None:
        """Initialize PlaneClient with security flags, timeout, and optional transport/resolver."""
        self.allow_loopback_http = allow_loopback_http
        self.allow_private_cidr = allow_private_cidr
        self.timeout_seconds = timeout_seconds
        self._transport = transport
        self._resolver = resolver

    def _load_entities(self, dir_path: Path, filename: str, model_cls: type[T]) -> list[T]:
        f = dir_path / filename
        if not f.is_file():
            return []
        data = self._read_json_file(f)
        items = data if isinstance(data, list) else [data]
        return [model_cls.model_validate(item) for item in items]

    def _load_flexible_entities(
        self, dir_path: Path, base_name: str, model_cls: type[T]
    ) -> list[T]:
        single_file = dir_path / f"{base_name}.json"
        multi_dir = dir_path / base_name
        results: list[T] = []
        if single_file.is_file():
            data = self._read_json_file(single_file)
            items = data if isinstance(data, list) else [data]
            results.extend(model_cls.model_validate(item) for item in items)
        elif multi_dir.is_dir():
            for p in sorted(multi_dir.glob("*.json")):
                data = self._read_json_file(p)
                items = data if isinstance(data, list) else [data]
                results.extend(model_cls.model_validate(item) for item in items)
        return results

    def _load_attachments(self, dir_path: Path) -> dict[str, bytes]:
        attachments_dir = dir_path / "attachments"
        att_dict: dict[str, bytes] = {}
        if not attachments_dir.is_dir():
            return att_dict
        for att_file in sorted(attachments_dir.glob("*")):
            if att_file.is_file() and att_file.name != "manifest.json":
                if att_file.stat().st_size > MAX_PAGE_BYTES:
                    msg = f"Attachment {att_file.name} exceeds maximum allowable size of 25 MiB."
                    raise PlaneClientError(msg)
                att_dict[att_file.name] = att_file.read_bytes()
        return att_dict

    def load_bundle_from_dir(self, bundle_dir: Path | str) -> PlaneBundle:
        """Load and validate all Plane JSON entities and attachments from an export directory."""
        dir_path = Path(bundle_dir).resolve()
        if not dir_path.is_dir():
            msg = f"Bundle directory does not exist or is not a directory: {dir_path}"
            raise PlaneClientError(msg)

        proj_file = "project.json" if (dir_path / "project.json").is_file() else "projects.json"
        link_file = "links.json" if (dir_path / "links.json").is_file() else "relations.json"

        return PlaneBundle(
            projects=self._load_entities(dir_path, proj_file, PlaneProject),
            states=self._load_entities(dir_path, "states.json", PlaneState),
            labels=self._load_entities(dir_path, "labels.json", PlaneLabel),
            cycles=self._load_entities(dir_path, "cycles.json", PlaneCycle),
            modules=self._load_entities(dir_path, "modules.json", PlaneModule),
            issues=self._load_flexible_entities(dir_path, "issues", PlaneIssue),
            comments=self._load_flexible_entities(dir_path, "comments", PlaneComment),
            relations=self._load_entities(dir_path, link_file, PlaneRelation),
            members=self._load_entities(dir_path, "members.json", PlaneMember),
            attachments=self._load_attachments(dir_path),
        )

    def load_bundle_from_dict(self, data: object) -> PlaneBundle:
        """Load and validate all Plane JSON entities from in-memory dictionary or upload."""
        if not isinstance(data, dict):
            msg = "Plane bundle data must be a JSON object dictionary"
            raise PlaneClientError(msg)

        def _parse_list(key: str, model_cls: type[T]) -> list[T]:
            raw = data.get(key) or []
            if isinstance(raw, dict):
                raw = list(raw.values())
            if not isinstance(raw, list):
                return []
            return [model_cls.model_validate(item) for item in raw if isinstance(item, dict)]

        proj_list = _parse_list("projects", PlaneProject) or _parse_list("project", PlaneProject)
        link_list = _parse_list("relations", PlaneRelation) or _parse_list("links", PlaneRelation)

        return PlaneBundle(
            projects=proj_list,
            states=_parse_list("states", PlaneState),
            labels=_parse_list("labels", PlaneLabel),
            cycles=_parse_list("cycles", PlaneCycle),
            modules=_parse_list("modules", PlaneModule),
            issues=_parse_list("issues", PlaneIssue),
            comments=_parse_list("comments", PlaneComment),
            relations=link_list,
            members=_parse_list("members", PlaneMember),
            attachments={},
        )

    def _read_json_file(self, file_path: Path) -> object:
        """Read and decode JSON from file enforcing size limits."""
        if file_path.stat().st_size > MAX_PAGE_BYTES:
            msg = f"File {file_path.name} exceeds maximum allowable size of 25 MiB."
            raise PlaneClientError(msg)
        try:
            content = file_path.read_text(encoding="utf-8")
            return json.loads(content)
        except Exception as exc:
            msg = f"Failed to parse JSON file {file_path}: {exc}"
            raise PlaneClientError(msg) from exc

    async def fetch_snapshot(  # noqa: PLR0913
        self,
        *,
        base_url: str,
        workspace_slug: str,
        project_identifier: str,
        out_dir: Path | str,
        api_key: str | None = None,
        transport: httpx.AsyncBaseTransport | None = None,
        resolver: object | None = None,
    ) -> Path:
        """Fetch project snapshot from a live Plane instance and save as bundle directory."""
        effective_api_key = api_key or os.environ.get("PLANE_API_KEY")
        if not effective_api_key:
            msg = "PLANE_API_KEY environment variable or api_key parameter is required."
            raise PlaneClientError(msg)

        valid_workspace_slug = validate_path_segment(workspace_slug, "workspace_slug")
        valid_project_identifier = validate_path_segment(project_identifier, "project_identifier")

        normalized_base = base_url.rstrip("/")
        effective_resolver = resolver if resolver is not None else self._resolver
        pinned_ip, scheme, clean_host = await _resolve_target_pinned_ip(
            normalized_base,
            allow_loopback_http=self.allow_loopback_http,
            allow_private_cidr=self.allow_private_cidr,
            resolver=effective_resolver,
            allow_query_or_fragment=False,
        )

        out_path = await asyncio.to_thread(self._prepare_snapshot_dir, out_dir)

        headers = {
            "X-API-Key": effective_api_key,
            "Accept": "application/json",
            "User-Agent": "thumbs-up-kanban-importer/1.0",
        }

        timeout = httpx.Timeout(
            self.timeout_seconds,
            connect=self.timeout_seconds,
            read=self.timeout_seconds,
        )

        effective_transport = transport if transport is not None else self._transport
        pinned_transport = PinnedPlaneTransport(
            PinnedTargetPolicy(
                pinned_ip=pinned_ip,
                expected_host=clean_host,
                expected_scheme=scheme,
                allow_loopback_http=self.allow_loopback_http,
                allow_private_cidr=self.allow_private_cidr,
            ),
            inner_transport=effective_transport,
        )

        ws_seg = quote(valid_workspace_slug, safe="")
        ident_seg = quote(valid_project_identifier, safe="")

        async with httpx.AsyncClient(
            headers=headers,
            timeout=timeout,
            follow_redirects=False,
            trust_env=False,
            transport=pinned_transport,
        ) as client:
            proj_url = f"/api/v1/workspaces/{ws_seg}/projects/{ident_seg}/"
            proj_data = await self._get_endpoint(
                client,
                normalized_base,
                proj_url,
                pinned_ip=pinned_ip,
                orig_host=clean_host,
            )
            try:
                project_obj = PlaneProject.model_validate(json.loads(proj_data))
            except (json.JSONDecodeError, ValidationError) as exc:
                msg = f"Invalid project payload returned from {proj_url}: {exc}"
                raise PlaneClientError(msg) from exc

            valid_project_id = validate_path_segment(project_obj.id, "project_obj.id")
            (out_path / "project.json").write_bytes(proj_data)

            proj_id_seg = quote(valid_project_id, safe="")
            proj_prefix = f"/api/v1/workspaces/{ws_seg}/projects/{proj_id_seg}"
            endpoints = [
                (f"{proj_prefix}/states/", "states.json"),
                (f"{proj_prefix}/issue-labels/", "labels.json"),
                (f"{proj_prefix}/cycles/", "cycles.json"),
                (f"{proj_prefix}/modules/", "modules.json"),
                (f"{proj_prefix}/issues/", "issues.json"),
                (f"/api/v1/workspaces/{ws_seg}/members/", "members.json"),
            ]
            for ep_url, ep_file in endpoints:
                ep_data = await self._get_endpoint(
                    client,
                    normalized_base,
                    ep_url,
                    pinned_ip=pinned_ip,
                    orig_host=clean_host,
                )
                (out_path / ep_file).write_bytes(ep_data)

            # Optional links endpoint
            links_url = f"{proj_prefix}/links/"
            try:
                links_data = await self._get_endpoint(
                    client,
                    normalized_base,
                    links_url,
                    pinned_ip=pinned_ip,
                    orig_host=clean_host,
                )
                (out_path / "links.json").write_bytes(links_data)
            except PlaneSecurityError:
                raise
            except PlaneClientError:
                (out_path / "links.json").write_text("[]", encoding="utf-8")

            (out_path / "comments.json").write_text("[]", encoding="utf-8")

        return out_path

    @staticmethod
    def _prepare_snapshot_dir(out_dir: Path | str) -> Path:
        out_path = Path(out_dir).resolve()
        out_path.mkdir(parents=True, exist_ok=True)
        (out_path / "attachments").mkdir(parents=True, exist_ok=True)
        return out_path

    @staticmethod
    def _compute_retry_delay(retry_after_hdr: str | None, attempt: int) -> float:
        default_delay = min(float(2**attempt), _MAX_RETRY_DELAY_SECONDS)
        if not retry_after_hdr:
            return default_delay
        try:
            parsed = float(retry_after_hdr)
        except ValueError:
            return default_delay
        if not math.isfinite(parsed) or parsed < 0.0:
            return default_delay
        return min(parsed, _MAX_RETRY_DELAY_SECONDS)

    @staticmethod
    def _validate_content_length(raw_cl: str | None, rel_url: str) -> None:
        if raw_cl is None:
            return
        try:
            content_length = int(raw_cl)
        except ValueError as exc:
            msg = f"Invalid Content-Length header from {rel_url}: {raw_cl!r}"
            raise PlaneClientError(msg) from exc
        if content_length < 0:
            msg = f"Invalid negative Content-Length header from {rel_url}: {raw_cl!r}"
            raise PlaneClientError(msg)
        if content_length > MAX_PAGE_BYTES:
            msg = f"Response from {rel_url} exceeded 25 MiB limit."
            raise PlaneClientError(msg)

    @staticmethod
    async def _read_bounded_stream(resp: httpx.Response, rel_url: str) -> bytes:
        buf = bytearray()
        async for chunk in resp.aiter_bytes(chunk_size=_STREAM_CHUNK_SIZE):
            if len(buf) + len(chunk) > MAX_PAGE_BYTES:
                msg = f"Response from {rel_url} exceeded 25 MiB limit."
                raise PlaneClientError(msg)
            buf.extend(chunk)
        return bytes(buf)

    @staticmethod
    async def _read_error_snippet(resp: httpx.Response) -> str:
        err_buf = bytearray()
        async for chunk in resp.aiter_bytes(chunk_size=_STREAM_CHUNK_SIZE):
            remaining = _ERROR_SNIPPET_BYTES - len(err_buf)
            err_buf.extend(chunk[:remaining])
            if len(err_buf) >= _ERROR_SNIPPET_BYTES:
                break
        return bytes(err_buf).decode("utf-8", errors="replace")

    async def _get_endpoint(
        self,
        client: httpx.AsyncClient,
        base_url: str,
        rel_url: str,
        *,
        pinned_ip: IPv4Address | IPv6Address | None = None,
        orig_host: str | None = None,
    ) -> bytes:
        http_ok = 200
        http_rate_limit = 429
        max_retries = 3

        if not rel_url.startswith("/") or _has_control_or_whitespace(rel_url):
            msg = f"Invalid relative endpoint path: {rel_url!r}"
            raise PlaneSecurityError(msg)

        url = f"{base_url}{rel_url}"
        resolved_ip = pinned_ip
        resolved_host = orig_host
        if resolved_ip is None:
            resolved_ip, _scheme, resolved_host = await _resolve_target_pinned_ip(
                url,
                allow_loopback_http=self.allow_loopback_http,
                allow_private_cidr=self.allow_private_cidr,
                resolver=self._resolver,
            )

        host_for_msg = resolved_host or urlparse(url).hostname or ""
        uses_pinned_transport = isinstance(
            getattr(client, "_transport", None), PinnedPlaneTransport
        )
        stream_kwargs: dict[str, Any] = {}
        target_url = url
        if not uses_pinned_transport:
            parsed_httpx = httpx.URL(url)
            pinned_url, pinned_headers, pinned_extensions = _build_pinned_request_parts(
                parsed_httpx,
                client.headers,
                {},
                pinned_ip=resolved_ip,
                orig_host=host_for_msg,
            )
            target_url = str(pinned_url)
            stream_kwargs = {"headers": pinned_headers, "extensions": pinned_extensions}

        for attempt in range(max_retries):
            async with client.stream("GET", target_url, **stream_kwargs) as resp:
                try:
                    validate_not_redirect(resp.status_code, original_host=host_for_msg)
                except SSRFBlockedError as exc:
                    msg = f"Redirect rejected for {url}: received status {resp.status_code}"
                    raise PlaneSecurityError(msg) from exc

                if resp.status_code == http_rate_limit:
                    delay = self._compute_retry_delay(resp.headers.get("Retry-After"), attempt)
                    await asyncio.sleep(delay)
                    continue

                if resp.status_code != http_ok:
                    snippet = await self._read_error_snippet(resp)
                    msg = (
                        f"HTTP request to {rel_url} failed with status "
                        f"{resp.status_code}: {snippet}"
                    )
                    raise PlaneClientError(msg)

                self._validate_content_length(resp.headers.get("content-length"), rel_url)
                return await self._read_bounded_stream(resp, rel_url)

        msg = f"Exceeded max retries for {rel_url} due to rate limiting (429)."
        raise PlaneClientError(msg)
