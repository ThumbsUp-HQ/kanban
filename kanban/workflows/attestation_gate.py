# Copyright 2026 Kanban Platform Contributors
# Apache-2.0 License. See LICENSE for details.
"""Live CI check-run and DSSE / in-toto SLSA v1.0 provenance attestation verifiers.

KB-DEVSECOPS-ATTEST-01.

Implements:
- Live CI check-run status query for GitHub, GitLab, and Forgejo via DNS-pinned SSRF transport.
- Air-gap mode enforcement failing closed with AIR_GAP_EGRESS_BLOCKED on external HTTP egress.
- Offline DSSE / in-toto SLSA v1.0 statement digest and signature verification against head_sha.
"""

from __future__ import annotations

import base64
import datetime as dt
import ipaddress
import json
import logging
import re
import urllib.parse
from dataclasses import dataclass, field
from typing import TYPE_CHECKING, Any, Final

if TYPE_CHECKING:
    from collections.abc import Sequence

import httpx
from cryptography import x509
from cryptography.exceptions import InvalidSignature
from cryptography.hazmat.primitives import hashes, serialization
from cryptography.hazmat.primitives.asymmetric import ec, ed25519, padding, rsa
from cryptography.x509.oid import ExtendedKeyUsageOID, ExtensionOID

from kanban.api.problems import ProblemException
from kanban.issues.proof import validate_ci_run_url
from kanban.security.ssrf import (
    SSRFBlockedError,
    is_public_global_ip,
    resolve_and_select_pinned_ip,
    validate_not_redirect,
)
from kanban.settings import get_settings, resolve_air_gap_mode

__all__ = [
    "CiCheckRunResult",
    "SlsaProvenanceResult",
    "verify_live_ci_check_run",
    "verify_slsa_provenance",
]

logger = logging.getLogger(__name__)

_HTTP_OK: Final[int] = 200
_MIN_URL_PARTS: Final[int] = 2
_HTTPS_PORT: Final[int] = 443
_SSH_PORT: Final[int] = 22
_MIN_PORT: Final[int] = 1
_MAX_PORT: Final[int] = 65535
_IPV6_VERSION: Final[int] = 6
_SAAS_GITHUB_HOSTS: Final[frozenset[str]] = frozenset(
    {"github.com", "www.github.com", "api.github.com"}
)
_SAAS_GITLAB_HOSTS: Final[frozenset[str]] = frozenset({"gitlab.com", "www.gitlab.com"})
_MAX_EPOCH_SECONDS: Final[int] = 253_402_300_799
_ALLOWED_SLSA_DIGEST_ALGOS: Final[frozenset[str]] = frozenset({"sha256", "sha512"})

_RE_GITHUB_ACTIONS_RUN: Final[re.Pattern[str]] = re.compile(
    r"\Ahttps://github\.com/(?P<owner>[^/]+)/(?P<repo>[^/]+)/actions/runs/(?P<run_id>\d+)\Z"
)
_RE_GITHUB_CHECK_RUN: Final[re.Pattern[str]] = re.compile(
    r"\Ahttps://github\.com/(?P<owner>[^/]+)/(?P<repo>[^/]+)/runs/(?P<run_id>\d+)\Z"
)
_RE_GITLAB_PIPELINE: Final[re.Pattern[str]] = re.compile(
    r"\Ahttps://gitlab\.com/(?P<path>.+)/-/pipelines/(?P<pipeline_id>\d+)\Z"
)
_RE_SCP_REMOTE: Final[re.Pattern[str]] = re.compile(
    r"\A([A-Za-z0-9._-]+)@([A-Za-z0-9.-]+):([A-Za-z0-9._/~-]+)\Z"
)
_RE_SAFE_SEGMENT: Final[re.Pattern[str]] = re.compile(r"\A[A-Za-z0-9._-]+\Z")
_RE_COMMIT_SHA: Final[re.Pattern[str]] = re.compile(r"\A[0-9a-f]{7,64}\Z")
_RE_SLSA_DIGEST: Final[re.Pattern[str]] = re.compile(r"\A(?:[0-9a-f]{7,64}|[0-9a-f]{128})\Z")
_RE_B64_URLSAFE: Final[re.Pattern[str]] = re.compile(r"\A[A-Za-z0-9_-]+={0,2}\Z")
_SHA512_HEX_LEN: Final[int] = 128
_ASCII_CTRL_MAX: Final[int] = 0x20
_ASCII_DEL: Final[int] = 0x7F
_SSH_KEY_PREFIXES: Final[tuple[str, ...]] = ("ssh-", "ecdsa-sha2-", "sk-")
_ECDSA_P384_BITS: Final[int] = 384
_ECDSA_P521_BITS: Final[int] = 500
_DER_UTF8_TAG: Final[int] = 0x0C
_DER_HEADER_MIN_BYTES: Final[int] = 2
_DER_LONG_FORM_FLAG: Final[int] = 0x80
_DER_MAX_LEN_BYTES: Final[int] = 4
_FULCIO_ISSUER_OID_V1: Final[x509.ObjectIdentifier] = x509.ObjectIdentifier("1.3.6.1.4.1.57264.1.1")
_FULCIO_ISSUER_OID_V2: Final[x509.ObjectIdentifier] = x509.ObjectIdentifier("1.3.6.1.4.1.57264.1.8")
type _TrustedPubKey = ed25519.Ed25519PublicKey | ec.EllipticCurvePublicKey | rsa.RSAPublicKey


@dataclass(frozen=True, slots=True)
class CiCheckRunResult:
    """Outcome of live CI check-run status verification."""

    verified: bool
    provider: str
    status: str
    head_sha: str
    run_id: str = ""
    conclusion: str = ""
    error_code: str | None = None
    error_detail: str | None = None
    details: dict[str, Any] = field(default_factory=dict)


@dataclass(frozen=True, slots=True)
class SlsaProvenanceResult:
    """Outcome of offline DSSE / in-toto SLSA v1.0 statement verification."""

    verified: bool
    builder_id: str = ""
    build_type: str = ""
    subject_name: str = ""
    matched_digest: str = ""
    error_code: str | None = None
    error_detail: str | None = None
    details: dict[str, Any] = field(default_factory=dict)


def _pre_authentication_encoding(payload_type: str, payload_bytes: bytes) -> bytes:
    """Compute DSSE Pre-Authentication Encoding (PAE) over payload_type and payload_bytes."""
    pt_bytes = payload_type.encode("utf-8")
    return b" ".join(
        [
            b"DSSEv1",
            str(len(pt_bytes)).encode("ascii"),
            pt_bytes,
            str(len(payload_bytes)).encode("ascii"),
            payload_bytes,
        ]
    )


@dataclass(frozen=True, slots=True)
class _RepoIdentity:
    """Normalized SCM host, port, and owner/repo path extracted from a git remote URL."""

    scheme: str
    port: int
    host: str
    owner_repo: str


@dataclass(frozen=True, slots=True)
class _CiTarget:
    """Resolved CI target endpoint and repository ownership metadata."""

    provider: str
    host: str
    port: int
    owner_repo: str
    run_id: str
    api_host: str
    api_port: int
    api_path: str


def _is_valid_segment(seg: str) -> bool:
    """Return True if path segment is safe and contains no dot-traversal."""
    return bool(seg) and seg not in (".", "..") and bool(_RE_SAFE_SEGMENT.fullmatch(seg))


def _parse_validated_port(
    parsed: urllib.parse.SplitResult,
    default_port: int,
    *,
    allow_username: bool = False,
) -> int | None:
    """Reject unexpected userinfo and invalid/out-of-range ports, returning port or None."""
    if parsed.password is not None or "%40" in parsed.netloc.lower():
        return None
    if not allow_username and (parsed.username is not None or "@" in parsed.netloc):
        return None
    try:
        raw_port = parsed.port
    except ValueError:
        return None
    if raw_port is not None and not (_MIN_PORT <= raw_port <= _MAX_PORT):
        return None
    return raw_port if raw_port is not None else default_port


def _extract_repo_identity(repo_url: str) -> _RepoIdentity | None:
    """Normalize a ProjectRepoBinding remote_url into (_RepoIdentity) or None if malformed."""
    raw = repo_url.strip()
    if not raw:
        return None
    scp_match = _RE_SCP_REMOTE.match(raw)
    if scp_match:
        user, host, path = scp_match.groups()
        normalized = f"ssh://{user}@{host}/{path}"
    else:
        normalized = raw

    parsed = urllib.parse.urlsplit(normalized)
    scheme = parsed.scheme.lower()
    host = (parsed.hostname or "").strip("[]").strip().lower()
    if scheme not in ("https", "ssh") or not host or parsed.query or parsed.fragment:
        return None
    port = _parse_validated_port(
        parsed,
        _HTTPS_PORT if scheme == "https" else _SSH_PORT,
        allow_username=(scheme == "ssh"),
    )
    if port is None:
        return None

    raw_path = parsed.path.strip("/")
    if raw_path.lower().endswith(".git"):
        raw_path = raw_path[:-4]
    parts = [p for p in raw_path.strip("/").split("/") if p]
    if len(parts) < _MIN_URL_PARTS or not all(_is_valid_segment(p) for p in parts):
        return None

    return _RepoIdentity(
        scheme=scheme,
        port=port,
        host=host,
        owner_repo="/".join(parts).lower(),
    )


def _resolve_ci_target(clean_url: str, clean_sha: str) -> _CiTarget | None:
    """Parse validated ci_run_url into provider, repo ownership, and canonical API endpoint."""
    parsed = urllib.parse.urlsplit(clean_url)
    ci_host = (parsed.hostname or "").strip("[]").strip().lower()
    ci_port = _parse_validated_port(parsed, _HTTPS_PORT) if ci_host else None
    if ci_port is None:
        return None

    if ci_host in _SAAS_GITHUB_HOSTS:
        if ci_port != _HTTPS_PORT or parsed.query or parsed.fragment:
            return None
        gh_match = _RE_GITHUB_ACTIONS_RUN.fullmatch(clean_url) or _RE_GITHUB_CHECK_RUN.fullmatch(
            clean_url
        )
        return _resolve_github_target(gh_match, ci_host, ci_port) if gh_match else None

    if ci_host in _SAAS_GITLAB_HOSTS:
        if ci_port != _HTTPS_PORT or parsed.query or parsed.fragment:
            return None
        gl_match = _RE_GITLAB_PIPELINE.fullmatch(clean_url)
        return _resolve_gitlab_target(gl_match, ci_host, ci_port) if gl_match else None

    return _resolve_forgejo_target(parsed.path, clean_sha, ci_host, ci_port)


def _resolve_github_target(
    gh_match: re.Match[str],
    ci_host: str,
    ci_port: int,
) -> _CiTarget | None:
    """Build _CiTarget from matched GitHub Actions/Check Run URL."""
    owner = gh_match.group("owner")
    repo = gh_match.group("repo")
    run_id = gh_match.group("run_id")
    if not _is_valid_segment(owner) or not _is_valid_segment(repo):
        return None
    return _CiTarget(
        provider="github",
        host=ci_host,
        port=ci_port,
        owner_repo=f"{owner}/{repo}".lower(),
        run_id=run_id,
        api_host="api.github.com",
        api_port=_HTTPS_PORT,
        api_path=f"/repos/{owner}/{repo}/actions/runs/{run_id}",
    )


def _resolve_gitlab_target(
    gl_match: re.Match[str],
    ci_host: str,
    ci_port: int,
) -> _CiTarget | None:
    """Build _CiTarget from matched GitLab pipeline URL."""
    raw_proj_path = gl_match.group("path").strip("/")
    segments = [seg for seg in raw_proj_path.split("/") if seg]
    if len(segments) < _MIN_URL_PARTS or not all(_is_valid_segment(s) for s in segments):
        return None
    proj_path = urllib.parse.quote("/".join(segments), safe="")
    run_id = gl_match.group("pipeline_id")
    return _CiTarget(
        provider="gitlab",
        host=ci_host,
        port=ci_port,
        owner_repo="/".join(segments).lower(),
        run_id=run_id,
        api_host="gitlab.com",
        api_port=_HTTPS_PORT,
        api_path=f"/api/v4/projects/{proj_path}/pipelines/{run_id}",
    )


def _resolve_forgejo_target(
    url_path: str,
    clean_sha: str,
    ci_host: str,
    ci_port: int,
) -> _CiTarget | None:
    """Build _CiTarget from Forgejo/Gitea commit or status URL."""
    parts = [p for p in url_path.strip("/").split("/") if p]
    if len(parts) < _MIN_URL_PARTS or any(p in (".", "..") for p in parts):
        return None
    owner, repo = parts[0], parts[1]
    if not _is_valid_segment(owner) or not _is_valid_segment(repo):
        return None
    return _CiTarget(
        provider="forgejo",
        host=ci_host,
        port=ci_port,
        owner_repo=f"{owner}/{repo}".lower(),
        run_id=clean_sha,
        api_host=ci_host,
        api_port=ci_port,
        api_path=f"/api/v1/repos/{owner}/{repo}/statuses/{clean_sha}",
    )


def _repo_binding_matches(target: _CiTarget, allowed_repo_urls: Sequence[str] | None) -> bool:
    """Return True strictly when target host, port, and owner/repo match a ProjectRepoBinding."""
    if not allowed_repo_urls:
        return False
    for repo_url in allowed_repo_urls:
        ident = _extract_repo_identity(repo_url)
        if ident is None:
            continue
        expected_https_port = ident.port if ident.scheme == "https" else _HTTPS_PORT
        if (
            ident.host == target.host
            and ident.owner_repo == target.owner_repo
            and target.port == expected_https_port
        ):
            return True
    return False


def _evaluate_github_check_runs(
    raw_runs: object,
    data: dict[str, Any],
    clean_sha: str,
    run_id: str,
) -> CiCheckRunResult:
    """Evaluate GitHub check_runs list requiring all matching head_sha siblings to succeed."""
    if not isinstance(raw_runs, list) or not raw_runs:
        return CiCheckRunResult(
            verified=False,
            provider="github",
            status="error",
            head_sha=clean_sha,
            run_id=run_id,
            error_code="CI_CHECK_RUN_FAILED",
            error_detail="GitHub check_runs list is missing or empty",
            details=data,
        )
    if not all(isinstance(r, dict) for r in raw_runs):
        return CiCheckRunResult(
            verified=False,
            provider="github",
            status="error",
            head_sha=clean_sha,
            run_id=run_id,
            error_code="CI_CHECK_RUN_FAILED",
            error_detail="Invalid entry in GitHub check_runs list",
            details=data,
        )
    total_count = data.get("total_count")
    if (
        isinstance(total_count, int)
        and not isinstance(total_count, bool)
        and total_count > len(raw_runs)
    ):
        return CiCheckRunResult(
            verified=False,
            provider="github",
            status="error",
            head_sha=clean_sha,
            run_id=run_id,
            error_code="CI_CHECK_RUN_FAILED",
            error_detail=(
                f"GitHub check_runs response truncated ({len(raw_runs)} of {total_count})"
            ),
            details=data,
        )
    if any(str(r.get("head_sha") or "").strip().lower() != clean_sha for r in raw_runs):
        return CiCheckRunResult(
            verified=False,
            provider="github",
            status="sha_mismatch",
            head_sha=clean_sha,
            run_id=run_id,
            error_code="CI_CHECK_RUN_FAILED",
            error_detail=f"GitHub check_run head_sha mismatch for expected '{clean_sha}'",
            details=data,
        )
    for run_obj in raw_runs:
        run_status = str(run_obj.get("status") or "").strip().lower()
        conclusion = str(run_obj.get("conclusion") or "").strip().lower()
        if run_status != "completed" or conclusion != "success":
            return CiCheckRunResult(
                verified=False,
                provider="github",
                status=run_status,
                head_sha=clean_sha,
                run_id=run_id,
                conclusion=conclusion,
                error_code="CI_CHECK_RUN_FAILED",
                error_detail=(
                    f"GitHub check run concluded with '{conclusion}' (status '{run_status}')"
                ),
                details=data,
            )
    return CiCheckRunResult(
        verified=True,
        provider="github",
        status="completed",
        head_sha=clean_sha,
        run_id=run_id,
        conclusion="success",
        details=data,
    )


def _evaluate_github_response(
    data: object,
    clean_sha: str,
    run_id: str,
) -> CiCheckRunResult:
    """Evaluate GitHub Actions/Check Runs JSON requiring all matching siblings to succeed."""
    if not isinstance(data, dict):
        return CiCheckRunResult(
            verified=False,
            provider="github",
            status="error",
            head_sha=clean_sha,
            run_id=run_id,
            error_code="CI_CHECK_RUN_FAILED",
            error_detail="Invalid GitHub CI response payload",
        )

    if "check_runs" in data:
        return _evaluate_github_check_runs(data["check_runs"], data, clean_sha, run_id)

    upstream_sha = str(data.get("head_sha") or "").strip().lower()
    if not upstream_sha or upstream_sha != clean_sha:
        return CiCheckRunResult(
            verified=False,
            provider="github",
            status="sha_mismatch",
            head_sha=clean_sha,
            run_id=run_id,
            error_code="CI_CHECK_RUN_FAILED",
            error_detail=(
                f"CI run head_sha '{upstream_sha}' does not match expected '{clean_sha}'"
            ),
            details=data,
        )

    conclusion = str(data.get("conclusion") or "").strip().lower()
    run_status = str(data.get("status") or "").strip().lower()

    if run_status == "completed" and conclusion == "success":
        return CiCheckRunResult(
            verified=True,
            provider="github",
            status="completed",
            head_sha=clean_sha,
            run_id=run_id,
            conclusion=conclusion,
            details=data,
        )

    return CiCheckRunResult(
        verified=False,
        provider="github",
        status=run_status,
        head_sha=clean_sha,
        run_id=run_id,
        conclusion=conclusion,
        error_code="CI_CHECK_RUN_FAILED",
        error_detail=f"GitHub action run concluded with '{conclusion}' (status '{run_status}')",
        details=data,
    )


def _evaluate_gitlab_response(
    data: object,
    clean_sha: str,
    run_id: str,
) -> CiCheckRunResult:
    """Evaluate GitLab pipeline JSON requiring exact non-empty sha equality."""
    if not isinstance(data, dict):
        return CiCheckRunResult(
            verified=False,
            provider="gitlab",
            status="error",
            head_sha=clean_sha,
            run_id=run_id,
            error_code="CI_CHECK_RUN_FAILED",
            error_detail="Invalid GitLab pipeline response payload",
        )

    upstream_sha = str(data.get("sha") or "").strip().lower()
    pipeline_status = str(data.get("status") or "").lower()
    if not upstream_sha or upstream_sha != clean_sha:
        return CiCheckRunResult(
            verified=False,
            provider="gitlab",
            status="sha_mismatch",
            head_sha=clean_sha,
            run_id=run_id,
            error_code="CI_CHECK_RUN_FAILED",
            error_detail=f"GitLab pipeline sha '{upstream_sha}' does not match '{clean_sha}'",
            details=data,
        )
    if pipeline_status == "success":
        return CiCheckRunResult(
            verified=True,
            provider="gitlab",
            status=pipeline_status,
            head_sha=clean_sha,
            run_id=run_id,
            conclusion="success",
            details=data,
        )
    return CiCheckRunResult(
        verified=False,
        provider="gitlab",
        status=pipeline_status,
        head_sha=clean_sha,
        run_id=run_id,
        conclusion=pipeline_status,
        error_code="CI_CHECK_RUN_FAILED",
        error_detail=f"GitLab pipeline status is '{pipeline_status}'",
        details=data,
    )


def _parse_forgejo_status_sort_key(item: dict[str, Any]) -> tuple[float, int]:
    """Extract comparable (timestamp, id) ordering key for Forgejo status deduplication."""
    ts_val = float("-inf")
    for ts_field in ("updated_at", "created_at"):
        raw_ts = item.get(ts_field)
        if isinstance(raw_ts, str) and raw_ts.strip():
            iso_candidate = raw_ts.strip()
            if iso_candidate.endswith("Z"):
                iso_candidate = f"{iso_candidate[:-1]}+00:00"
            try:
                parsed_dt = dt.datetime.fromisoformat(iso_candidate)
                if parsed_dt.tzinfo is None:
                    parsed_dt = parsed_dt.replace(tzinfo=dt.UTC)
                ts_val = parsed_dt.timestamp()
                break
            except (ValueError, OverflowError, OSError):
                continue
        if isinstance(raw_ts, (int, float)) and not isinstance(raw_ts, bool):
            ts_val = float(raw_ts)
            break

    id_val = -1
    raw_id = item.get("id")
    if isinstance(raw_id, int) and not isinstance(raw_id, bool):
        id_val = raw_id
    elif isinstance(raw_id, str) and raw_id.isascii() and raw_id.isdigit():
        id_val = int(raw_id)

    return (ts_val, id_val)


def _evaluate_forgejo_response(
    data: object,
    clean_sha: str,
    run_id: str,
) -> CiCheckRunResult:
    """Evaluate Forgejo/Gitea statuses requiring every latest context to succeed for clean_sha."""
    if isinstance(data, list):
        statuses = data
        parent_sha = ""
        details_dict: dict[str, Any] = {"statuses": statuses}
    elif isinstance(data, dict):
        raw_statuses = data.get("statuses", [data])
        statuses = raw_statuses if isinstance(raw_statuses, list) else []
        parent_sha = str(data.get("head_sha") or data.get("sha") or "").strip().lower()
        details_dict = data
    else:
        return CiCheckRunResult(
            verified=False,
            provider="forgejo",
            status="error",
            head_sha=clean_sha,
            run_id=run_id,
            error_code="CI_CHECK_RUN_FAILED",
            error_detail="Invalid Forgejo commit status response payload",
        )

    if not statuses:
        return CiCheckRunResult(
            verified=False,
            provider="forgejo",
            status="failure",
            head_sha=clean_sha,
            run_id=run_id,
            conclusion="failure",
            error_code="CI_CHECK_RUN_FAILED",
            error_detail="Forgejo commit status list is empty",
            details=details_dict,
        )

    latest_by_context: dict[str, tuple[tuple[float, int], str]] = {}
    for item in statuses:
        if not isinstance(item, dict):
            return CiCheckRunResult(
                verified=False,
                provider="forgejo",
                status="error",
                head_sha=clean_sha,
                run_id=run_id,
                error_code="CI_CHECK_RUN_FAILED",
                error_detail="Invalid entry in Forgejo commit status list",
                details=details_dict,
            )
        item_sha = (
            str(
                item.get("head_sha")
                or item.get("sha")
                or item.get("commit_sha")
                or parent_sha
                or ""
            )
            .strip()
            .lower()
        )
        if not item_sha or item_sha != clean_sha:
            return CiCheckRunResult(
                verified=False,
                provider="forgejo",
                status="sha_mismatch",
                head_sha=clean_sha,
                run_id=run_id,
                conclusion="failure",
                error_code="CI_CHECK_RUN_FAILED",
                error_detail=(
                    f"Forgejo commit status missing or mismatched head_sha for '{clean_sha}'"
                ),
                details=details_dict,
            )
        ctx = str(item.get("context") or "").strip()
        state = str(item.get("state") or "").strip().lower()
        sort_key = _parse_forgejo_status_sort_key(item)
        existing = latest_by_context.get(ctx)
        if (
            existing is None
            or sort_key > existing[0]
            or (sort_key == existing[0] and state != "success")
        ):
            latest_by_context[ctx] = (sort_key, state)

    for ctx, (_, state) in latest_by_context.items():
        if state != "success":
            ctx_label = ctx or "<default>"
            return CiCheckRunResult(
                verified=False,
                provider="forgejo",
                status=state or "failure",
                head_sha=clean_sha,
                run_id=run_id,
                conclusion=state or "failure",
                error_code="CI_CHECK_RUN_FAILED",
                error_detail=(
                    f"Forgejo commit status context '{ctx_label}' is '{state or 'missing'}'"
                ),
                details=details_dict,
            )

    return CiCheckRunResult(
        verified=True,
        provider="forgejo",
        status="success",
        head_sha=clean_sha,
        run_id=run_id,
        conclusion="success",
        details=details_dict,
    )


async def _resolve_and_build_pinned_request(
    target: _CiTarget,
    clean_sha: str,
    auth_token: str | None,
) -> tuple[str, dict[str, str], dict[str, Any]] | CiCheckRunResult:
    """Resolve target API host, enforce global IP check, and build pinned IP request params."""
    try:
        pinned_ip = await resolve_and_select_pinned_ip(target.api_host)
    except (SSRFBlockedError, ProblemException) as exc:
        return CiCheckRunResult(
            verified=False,
            provider=target.provider,
            status="error",
            head_sha=clean_sha,
            run_id=target.run_id,
            error_code="SSRF_TARGET_BLOCKED",
            error_detail=exc.detail,
        )

    if not is_public_global_ip(pinned_ip):
        return CiCheckRunResult(
            verified=False,
            provider=target.provider,
            status="error",
            head_sha=clean_sha,
            run_id=target.run_id,
            error_code="SSRF_TARGET_BLOCKED",
            error_detail=f"Resolved host IP '{pinned_ip}' is not a publicly routable global IP",
        )

    try:
        ip_obj = ipaddress.ip_address(str(pinned_ip).strip("[]"))
    except ValueError:
        return CiCheckRunResult(
            verified=False,
            provider=target.provider,
            status="error",
            head_sha=clean_sha,
            run_id=target.run_id,
            error_code="SSRF_TARGET_BLOCKED",
            error_detail=f"Resolved host IP '{pinned_ip}' is invalid",
        )

    ip_host_repr = f"[{ip_obj}]" if ip_obj.version == _IPV6_VERSION else str(ip_obj)
    port_suffix = f":{target.api_port}" if target.api_port != _HTTPS_PORT else ""
    pinned_api_url = f"https://{ip_host_repr}{port_suffix}{target.api_path}"

    host_in_header = (
        f"[{target.api_host}]"
        if ":" in target.api_host and not target.api_host.startswith("[")
        else target.api_host
    )
    host_header = (
        f"{host_in_header}:{target.api_port}" if target.api_port != _HTTPS_PORT else host_in_header
    )
    headers = {
        "Accept": "application/json",
        "Host": host_header,
        "User-Agent": "kanban-attestation-gate/1.0",
    }
    if auth_token:
        headers["Authorization"] = f"Bearer {auth_token}"
    return pinned_api_url, headers, {"sni_hostname": target.api_host}


async def _fetch_ci_json(
    pinned_req: tuple[str, dict[str, str], dict[str, Any]],
    target: _CiTarget,
    clean_sha: str,
    http_client: httpx.AsyncClient | None,
) -> tuple[object, None] | tuple[None, CiCheckRunResult]:
    """Execute pinned HTTP GET against CI API and decode JSON, failing closed on error."""
    pinned_api_url, headers, extensions = pinned_req
    client = http_client or httpx.AsyncClient(
        timeout=10.0,
        follow_redirects=False,
        trust_env=False,
    )
    try:
        resp = await client.get(pinned_api_url, headers=headers, extensions=extensions)
        validate_not_redirect(resp.status_code, original_host=target.api_host)

        if resp.status_code != _HTTP_OK:
            return None, CiCheckRunResult(
                verified=False,
                provider=target.provider,
                status="http_error",
                head_sha=clean_sha,
                run_id=target.run_id,
                error_code="CI_CHECK_RUN_FAILED",
                error_detail=f"Upstream CI returned HTTP {resp.status_code}",
                details={"http_status": resp.status_code},
            )

        return resp.json(), None
    except Exception as exc:  # noqa: BLE001
        return None, CiCheckRunResult(
            verified=False,
            provider=target.provider,
            status="error",
            head_sha=clean_sha,
            run_id=target.run_id,
            error_code="CI_CHECK_RUN_FAILED",
            error_detail=f"Failed to query CI check run: {exc}",
        )
    finally:
        if http_client is None:
            await client.aclose()


def _validate_target_and_binding(
    ci_run_url: str,
    head_sha: str,
    allowed_repo_urls: Sequence[str] | None,
) -> tuple[str, _CiTarget] | CiCheckRunResult:
    """Validate URL, commit SHA format, and strict ProjectRepoBinding ownership."""
    clean_sha = head_sha.strip().lower()
    try:
        clean_url = validate_ci_run_url(ci_run_url)
    except ValueError as exc:
        return CiCheckRunResult(
            verified=False,
            provider="unknown",
            status="error",
            head_sha=clean_sha,
            error_code="CI_CHECK_RUN_FAILED",
            error_detail=str(exc),
        )
    if not _RE_COMMIT_SHA.fullmatch(clean_sha):
        return CiCheckRunResult(
            verified=False,
            provider="unknown",
            status="error",
            head_sha=clean_sha,
            error_code="CI_CHECK_RUN_FAILED",
            error_detail="head_sha must be a 7-to-64 character hexadecimal commit SHA",
        )

    target = _resolve_ci_target(clean_url, clean_sha)
    if target is None:
        return CiCheckRunResult(
            verified=False,
            provider="unknown",
            status="error",
            head_sha=clean_sha,
            error_code="CI_CHECK_RUN_FAILED",
            error_detail="Malformed CI run URL path",
        )

    if not _repo_binding_matches(target, allowed_repo_urls):
        return CiCheckRunResult(
            verified=False,
            provider=target.provider,
            status="repo_mismatch",
            head_sha=clean_sha,
            run_id=target.run_id,
            error_code="CI_REPO_BINDING_MISMATCH",
            error_detail=(
                f"CI run URL '{clean_url}' is not bound to an allowed ProjectRepoBinding"
            ),
        )

    return clean_sha, target


async def verify_live_ci_check_run(  # noqa: PLR0913
    ci_run_url: str,
    head_sha: str,
    *,
    air_gap_mode: bool | None = None,
    auth_token: str | None = None,
    http_client: httpx.AsyncClient | None = None,
    allowed_repo_urls: Sequence[str] | None = None,
) -> CiCheckRunResult:
    """Query live CI check-run with repo binding, pinned TLS/SNI, and air-gap enforcement."""
    if bool(air_gap_mode) or resolve_air_gap_mode(get_settings()):
        raise ProblemException(
            code="AIR_GAP_EGRESS_BLOCKED",
            status=403,
            title="Air Gap Egress Blocked",
            detail=(
                "Outbound network access for live CI check-run verification "
                "is blocked under air-gap mode"
            ),
        )

    validated = _validate_target_and_binding(ci_run_url, head_sha, allowed_repo_urls)
    if isinstance(validated, CiCheckRunResult):
        return validated
    clean_sha, target = validated

    pinned_req = await _resolve_and_build_pinned_request(target, clean_sha, auth_token)
    if isinstance(pinned_req, CiCheckRunResult):
        return pinned_req
    data, err_res = await _fetch_ci_json(
        pinned_req,
        target,
        clean_sha,
        http_client,
    )
    if err_res is not None:
        return err_res

    if target.provider == "github":
        return _evaluate_github_response(data, clean_sha, target.run_id)
    if target.provider == "gitlab":
        return _evaluate_gitlab_response(data, clean_sha, target.run_id)
    return _evaluate_forgejo_response(data, clean_sha, target.run_id)


def _decode_base64_strict(value: object) -> bytes | None:
    """Strictly decode standard or URL-safe base64 strings, rejecting invalid characters."""
    if not isinstance(value, str) or not value.strip():
        return None
    raw = "".join(value.split())
    try:
        return base64.b64decode(raw, validate=True)
    except ValueError:
        if _RE_B64_URLSAFE.fullmatch(raw):
            padded = raw + "=" * ((4 - len(raw) % 4) % 4)
            try:
                return base64.urlsafe_b64decode(padded)
            except ValueError:
                return None
        return None


def _is_ca_cert(cert: x509.Certificate) -> bool:
    """Return True if X.509 certificate asserts BasicConstraints ca=True."""
    try:
        bc = cert.extensions.get_extension_for_class(x509.BasicConstraints)
    except x509.ExtensionNotFound:
        return False
    return bool(bc.value.ca)


def _ingest_ssh_lines(spec: str, pubkeys: list[_TrustedPubKey]) -> None:
    """Parse one or more OpenSSH or allowed_signers public key lines."""
    for line in spec.splitlines():
        clean_line = line.strip()
        if not clean_line or clean_line.startswith("#"):
            continue
        tokens = clean_line.split()
        ssh_idx = next(
            (i for i, tok in enumerate(tokens) if tok.startswith(_SSH_KEY_PREFIXES)),
            None,
        )
        if ssh_idx is None or ssh_idx + 1 >= len(tokens):
            continue
        ssh_blob = f"{tokens[ssh_idx]} {tokens[ssh_idx + 1]}".encode()
        try:
            loaded_ssh = serialization.load_ssh_public_key(ssh_blob)
        except ValueError:
            continue
        if isinstance(
            loaded_ssh,
            (ed25519.Ed25519PublicKey, ec.EllipticCurvePublicKey, rsa.RSAPublicKey),
        ):
            pubkeys.append(loaded_ssh)


def _ingest_pem_or_ssh_spec(
    raw_spec: str,
    pubkeys: list[_TrustedPubKey],
    root_certs: list[x509.Certificate],
) -> None:
    """Parse PEM public key, X.509 certificate, or OpenSSH/allowed_signers lines."""
    spec = raw_spec.strip()
    if not spec:
        return

    if "-----BEGIN CERTIFICATE-----" in spec:
        try:
            cert = x509.load_pem_x509_certificate(spec.encode())
        except ValueError:
            return
        if _is_ca_cert(cert):
            root_certs.append(cert)
        elif isinstance(
            cert.public_key(),
            (ed25519.Ed25519PublicKey, ec.EllipticCurvePublicKey, rsa.RSAPublicKey),
        ):
            pubkeys.append(cert.public_key())  # type: ignore[arg-type]
        return

    if "-----BEGIN " in spec:
        try:
            loaded = serialization.load_pem_public_key(spec.encode())
        except ValueError:
            return
        if isinstance(
            loaded,
            (ed25519.Ed25519PublicKey, ec.EllipticCurvePublicKey, rsa.RSAPublicKey),
        ):
            pubkeys.append(loaded)
        return

    _ingest_ssh_lines(spec, pubkeys)


def _parse_trust_material(
    trusted_keys: Sequence[str] | None,
    trusted_identities: Sequence[dict[str, Any]] | None,
) -> tuple[list[_TrustedPubKey], list[x509.Certificate], list[dict[str, str]]]:
    """Load public keys, X.509 CA root certs, and OIDC identity matchers from trust config."""
    pubkeys: list[_TrustedPubKey] = []
    root_certs: list[x509.Certificate] = []
    oidc_rules: list[dict[str, str]] = []

    for spec in trusted_keys or ():
        if isinstance(spec, str):
            _ingest_pem_or_ssh_spec(spec, pubkeys, root_certs)

    for ident in trusted_identities or ():
        for key_field in (
            "public_key",
            "public_key_pem",
            "root_cert_pem",
            "certificate_pem",
            "fulcio_root_pem",
        ):
            val = ident.get(key_field)
            if isinstance(val, str):
                _ingest_pem_or_ssh_spec(val, pubkeys, root_certs)
        issuer = str(ident.get("issuer") or "").strip()
        subject = str(ident.get("subject") or "").strip()
        if issuer and subject:
            oidc_rules.append({"issuer": issuer, "subject": subject})

    return pubkeys, root_certs, oidc_rules


def _select_ecdsa_hash(pubkey: ec.EllipticCurvePublicKey) -> hashes.HashAlgorithm:
    """Pick default SHA-2 digest algorithm matching ECDSA curve bit strength."""
    bits = pubkey.curve.key_size
    if bits >= _ECDSA_P521_BITS:
        return hashes.SHA512()
    if bits >= _ECDSA_P384_BITS:
        return hashes.SHA384()
    return hashes.SHA256()


def _verify_rsa_signature(
    pubkey: rsa.RSAPublicKey,
    signature: bytes,
    message: bytes,
    hash_alg: hashes.HashAlgorithm | None,
) -> bool:
    """Verify RSA signature under PSS or PKCS#1 v1.5 padding."""
    chosen_hash = hash_alg or hashes.SHA256()
    for rsa_pad in (
        padding.PSS(mgf=padding.MGF1(chosen_hash), salt_length=padding.PSS.MAX_LENGTH),
        padding.PKCS1v15(),
    ):
        try:
            pubkey.verify(signature, message, rsa_pad, chosen_hash)
        except (InvalidSignature, ValueError):
            continue
        return True
    return False


def _verify_signature_with_pubkey(
    pubkey: object,
    signature: bytes,
    message: bytes,
    hash_alg: hashes.HashAlgorithm | None = None,
) -> bool:
    """Verify cryptographic signature over message using Ed25519, ECDSA, or RSA public key."""
    if isinstance(pubkey, ed25519.Ed25519PublicKey):
        try:
            pubkey.verify(signature, message)
        except InvalidSignature:
            return False
        return True

    if isinstance(pubkey, ec.EllipticCurvePublicKey):
        chosen_ec_hash = hash_alg or _select_ecdsa_hash(pubkey)
        try:
            pubkey.verify(signature, message, ec.ECDSA(chosen_ec_hash))
        except InvalidSignature:
            return False
        return True

    if isinstance(pubkey, rsa.RSAPublicKey):
        return _verify_rsa_signature(pubkey, signature, message, hash_alg)

    return False


def _load_cert_value(raw_val: object) -> x509.Certificate | None:
    """Load an X.509 certificate from PEM text or base64-encoded DER bytes."""
    if not isinstance(raw_val, str) or not raw_val.strip():
        return None
    if "-----BEGIN CERTIFICATE-----" in raw_val:
        try:
            return x509.load_pem_x509_certificate(raw_val.encode("utf-8"))
        except ValueError:
            return None
    der_bytes = _decode_base64_strict(raw_val)
    if der_bytes is None:
        return None
    try:
        return x509.load_der_x509_certificate(der_bytes)
    except ValueError:
        return None


def _extract_bundle_cert_chain(
    sig_entry: dict[str, Any],
    verification_material: dict[str, Any] | None,
) -> list[x509.Certificate]:
    """Extract ordered cert chain [leaf, ...] from Sigstore verificationMaterial or signature."""
    certs: list[x509.Certificate] = []
    if verification_material:
        chain_obj = verification_material.get("x509CertificateChain")
        if isinstance(chain_obj, dict) and isinstance(chain_obj.get("certificates"), list):
            for entry in chain_obj["certificates"]:
                if isinstance(entry, dict):
                    loaded = _load_cert_value(entry.get("rawBytes"))
                    if loaded is not None:
                        certs.append(loaded)
        single_cert = verification_material.get("certificate")
        if not certs and isinstance(single_cert, dict):
            loaded_single = _load_cert_value(single_cert.get("rawBytes"))
            if loaded_single is not None:
                certs.append(loaded_single)

    if not certs and "cert" in sig_entry:
        loaded_sig_cert = _load_cert_value(sig_entry.get("cert"))
        if loaded_sig_cert is not None:
            certs.append(loaded_sig_cert)
    return certs


def _decode_der_utf8_payload(raw: bytes | bytearray) -> bytes | None:
    """Strictly decode a DER UTF8String TLV with full length-bounds validation."""
    if len(raw) < _DER_HEADER_MIN_BYTES or raw[0] != _DER_UTF8_TAG:
        return None
    length_byte = raw[1]
    if length_byte < _DER_LONG_FORM_FLAG:
        start_idx, payload_len = 2, length_byte
    else:
        num_len_bytes = length_byte & 0x7F
        start_idx = 2 + num_len_bytes
        if (
            num_len_bytes == 0
            or num_len_bytes > _DER_MAX_LEN_BYTES
            or start_idx > len(raw)
            or raw[2] == 0
        ):
            return None
        payload_len = int.from_bytes(raw[2:start_idx], "big")
        if payload_len < _DER_LONG_FORM_FLAG:
            return None
    end_idx = start_idx + payload_len
    if end_idx != len(raw):
        return None
    return bytes(raw[start_idx:end_idx])


def _extract_fulcio_issuer(cert: x509.Certificate) -> str:
    """Extract Fulcio OIDC issuer string (V2 or V1 OID) with strict DER and UTF-8 checks."""
    for oid in (_FULCIO_ISSUER_OID_V2, _FULCIO_ISSUER_OID_V1):
        try:
            ext = cert.extensions.get_extension_for_oid(oid)
        except x509.ExtensionNotFound:
            continue
        raw = getattr(ext.value, "value", b"")
        if not isinstance(raw, (bytes, bytearray)) or not raw:
            continue
        if oid == _FULCIO_ISSUER_OID_V2:
            payload = _decode_der_utf8_payload(raw)
            if payload is None:
                continue
        else:
            payload = bytes(raw)
        try:
            issuer = payload.decode("utf-8", errors="strict").strip()
        except UnicodeDecodeError:
            continue
        if issuer and not any(ord(ch) < _ASCII_CTRL_MAX or ord(ch) == _ASCII_DEL for ch in issuer):
            return issuer
    return ""


def _ca_has_cert_sign_usage(cert: x509.Certificate) -> bool:
    """Return True if CA certificate asserts BasicConstraints ca=True and KeyUsage.key_cert_sign."""
    if not _is_ca_cert(cert):
        return False
    try:
        ku = cert.extensions.get_extension_for_oid(ExtensionOID.KEY_USAGE).value
    except x509.ExtensionNotFound:
        return False
    return isinstance(ku, x509.KeyUsage) and bool(ku.key_cert_sign)


def _leaf_has_code_signing_usage(leaf: x509.Certificate) -> bool:
    """Require leaf KeyUsage.digital_signature (not key_cert_sign) and EKU CODE_SIGNING."""
    try:
        ku = leaf.extensions.get_extension_for_oid(ExtensionOID.KEY_USAGE).value
    except x509.ExtensionNotFound:
        return False
    if not isinstance(ku, x509.KeyUsage) or not ku.digital_signature or ku.key_cert_sign:
        return False
    try:
        eku = leaf.extensions.get_extension_for_oid(ExtensionOID.EXTENDED_KEY_USAGE).value
    except x509.ExtensionNotFound:
        return False
    return isinstance(eku, x509.ExtendedKeyUsage) and ExtendedKeyUsageOID.CODE_SIGNING in eku


def _extract_cert_san_subjects(cert: x509.Certificate) -> list[str]:
    """Extract SAN URIs and RFC822 emails from X.509 certificate."""
    try:
        san = cert.extensions.get_extension_for_oid(ExtensionOID.SUBJECT_ALTERNATIVE_NAME).value
    except x509.ExtensionNotFound:
        return []
    if not isinstance(san, x509.SubjectAlternativeName):
        return []
    uris = san.get_values_for_type(x509.UniformResourceIdentifier)
    emails = san.get_values_for_type(x509.RFC822Name)
    return [*uris, *emails]


def _parse_rekor_integrated_time(raw_ts: object) -> dt.datetime | None:
    """Strictly parse a POSIX epoch timestamp using ASCII digits and safe datetime bounds."""
    if isinstance(raw_ts, bool):
        return None
    if isinstance(raw_ts, str):
        if not raw_ts or not raw_ts.isascii() or not raw_ts.isdigit():
            return None
        epoch = int(raw_ts)
    elif isinstance(raw_ts, int):
        epoch = raw_ts
    else:
        return None
    if epoch < 0 or epoch > _MAX_EPOCH_SECONDS:
        return None
    try:
        return dt.datetime.fromtimestamp(epoch, tz=dt.UTC)
    except (ValueError, OverflowError, OSError):
        return None


def _resolve_bundle_check_time(
    verification_material: dict[str, Any] | None,
    *,
    rekor_proof_verified: bool = False,
) -> dt.datetime:
    """Return current UTC time unless a cryptographically verified Rekor proof supplies time."""
    if rekor_proof_verified and verification_material:
        entries = verification_material.get("tlogEntries")
        if isinstance(entries, list) and entries and isinstance(entries[0], dict):
            parsed_ts = _parse_rekor_integrated_time(entries[0].get("integratedTime"))
            if parsed_ts is not None:
                return parsed_ts
    return dt.datetime.now(dt.UTC)


def _matches_oidc_identities(
    leaf: x509.Certificate,
    oidc_rules: list[dict[str, str]],
) -> bool:
    """Return True strictly if leaf matches both non-empty issuer and subject of an OIDC rule."""
    if not oidc_rules:
        return False
    cert_issuer = _extract_fulcio_issuer(leaf)
    cert_subjects = _extract_cert_san_subjects(leaf)
    if not cert_issuer or not cert_subjects:
        return False
    for rule in oidc_rules:
        exp_issuer = str(rule.get("issuer") or "").strip()
        exp_subject = str(rule.get("subject") or "").strip()
        if not exp_issuer or not exp_subject:
            continue
        if cert_issuer == exp_issuer and exp_subject in cert_subjects:
            return True
    return False


def _verify_cert_chain_to_root(
    leaf: x509.Certificate,
    pool: list[x509.Certificate],
    root_certs: list[x509.Certificate],
    check_time: dt.datetime,
) -> bool:
    """Verify cryptographic signature chain and validity from leaf to a trusted root CA."""
    current = leaf
    visited: set[bytes] = set()
    root_fps = {c.tbs_certificate_bytes for c in root_certs}

    while True:
        if not (current.not_valid_before_utc <= check_time <= current.not_valid_after_utc):
            return False
        if current.tbs_certificate_bytes in root_fps:
            return True
        if current.tbs_certificate_bytes in visited:
            return False
        visited.add(current.tbs_certificate_bytes)

        next_issuer = next(
            (
                candidate
                for candidate in pool
                if candidate.subject == current.issuer
                and _ca_has_cert_sign_usage(candidate)
                and _verify_signature_with_pubkey(
                    candidate.public_key(),
                    current.signature,
                    current.tbs_certificate_bytes,
                    current.signature_hash_algorithm,
                )
            ),
            None,
        )
        if next_issuer is None:
            return False
        current = next_issuer


def _verify_fulcio_chain_and_identity(
    cert_chain: list[x509.Certificate],
    root_certs: list[x509.Certificate],
    oidc_rules: list[dict[str, str]],
    check_time: dt.datetime,
) -> bool:
    """Verify leaf X.509 certificate chain against trusted CA roots and OIDC identity rules."""
    if not cert_chain or not root_certs:
        return False
    leaf = cert_chain[0]
    if _is_ca_cert(leaf) or not _leaf_has_code_signing_usage(leaf):
        return False
    pool = [*cert_chain[1:], *root_certs]
    if not _verify_cert_chain_to_root(leaf, pool, root_certs, check_time):
        return False
    return _matches_oidc_identities(leaf, oidc_rules)


def _verify_dsse_envelope_signatures(
    envelope: dict[str, Any],
    verification_material: dict[str, Any] | None,
    pae: bytes,
    trusted_keys: Sequence[str] | None,
    trusted_identities: Sequence[dict[str, Any]] | None,
) -> SlsaProvenanceResult | None:
    """Cryptographically verify at least one DSSE signature over PAE against trusted material."""
    signatures = envelope.get("signatures")
    if not isinstance(signatures, list) or not signatures:
        return SlsaProvenanceResult(
            verified=False,
            error_code="SLSA_SIGNATURE_INVALID",
            error_detail="DSSE envelope missing non-empty signatures array",
        )

    pubkeys, root_certs, oidc_rules = _parse_trust_material(trusted_keys, trusted_identities)
    if not pubkeys and not root_certs:
        return SlsaProvenanceResult(
            verified=False,
            error_code="SLSA_UNTRUSTED_KEY",
            error_detail=(
                "No trusted public keys or Fulcio root certificates configured "
                "for SLSA DSSE verification"
            ),
        )

    check_time = _resolve_bundle_check_time(verification_material)
    for sig_entry in signatures:
        if not isinstance(sig_entry, dict):
            continue
        sig_bytes = _decode_base64_strict(sig_entry.get("sig"))
        if not sig_bytes:
            continue

        if any(_verify_signature_with_pubkey(pk, sig_bytes, pae) for pk in pubkeys):
            return None

        if root_certs:
            cert_chain = _extract_bundle_cert_chain(sig_entry, verification_material)
            if (
                cert_chain
                and _verify_fulcio_chain_and_identity(
                    cert_chain, root_certs, oidc_rules, check_time
                )
                and _verify_signature_with_pubkey(cert_chain[0].public_key(), sig_bytes, pae)
            ):
                return None

    return SlsaProvenanceResult(
        verified=False,
        error_code="SLSA_SIGNATURE_INVALID",
        error_detail="DSSE signature verification failed against configured trusted keys",
    )


def _parse_json_envelope(
    statement_or_envelope: bytes | str | dict[str, Any],
) -> dict[str, Any] | SlsaProvenanceResult:
    """Parse bytes, JSON string, or dict into a top-level JSON object."""
    if isinstance(statement_or_envelope, (bytes, bytearray)):
        try:
            raw_text = bytes(statement_or_envelope).decode("utf-8")
            parsed = json.loads(raw_text)
        except (UnicodeDecodeError, json.JSONDecodeError) as exc:
            return SlsaProvenanceResult(
                verified=False,
                error_code="SLSA_STATEMENT_INVALID",
                error_detail=f"Malformed JSON payload: {exc}",
            )
    elif isinstance(statement_or_envelope, str):
        try:
            parsed = json.loads(statement_or_envelope)
        except json.JSONDecodeError as exc:
            return SlsaProvenanceResult(
                verified=False,
                error_code="SLSA_STATEMENT_INVALID",
                error_detail=f"Malformed JSON payload: {exc}",
            )
    else:
        parsed = statement_or_envelope

    if not isinstance(parsed, dict):
        return SlsaProvenanceResult(
            verified=False,
            error_code="SLSA_STATEMENT_INVALID",
            error_detail="SLSA provenance payload must be a JSON object",
        )
    return parsed


def _find_matching_subject(
    subjects: list[Any],
    clean_sha: str,
) -> tuple[dict[str, Any] | None, list[str]]:
    """Return matching in-toto subject dict for clean_sha using SHA-256/SHA-512 digests only."""
    all_digests: list[str] = []
    for s in subjects:
        if not isinstance(s, dict):
            continue
        digests = s.get("digest", {})
        if not isinstance(digests, dict):
            continue
        for algo, val in digests.items():
            if not isinstance(algo, str) or not isinstance(val, str):
                continue
            clean_algo = algo.strip().lower()
            clean_val = val.strip().lower()
            all_digests.append(f"{clean_algo}:{clean_val}")
            if clean_algo not in _ALLOWED_SLSA_DIGEST_ALGOS:
                continue
            if clean_algo == "sha512" and len(clean_val) != _SHA512_HEX_LEN:
                continue
            if clean_val and clean_val == clean_sha:
                return s, all_digests
    return None, all_digests


def _validate_in_toto_statement(
    statement: dict[str, Any],
    clean_sha: str,
) -> SlsaProvenanceResult:
    """Validate in-toto v1 SLSA provenance fields and subject digest match against clean_sha."""
    stmt_type = statement.get("_type")
    if stmt_type != "https://in-toto.io/Statement/v1":
        return SlsaProvenanceResult(
            verified=False,
            error_code="SLSA_STATEMENT_INVALID",
            error_detail=(
                f"Statement _type must be 'https://in-toto.io/Statement/v1', got '{stmt_type}'"
            ),
        )

    pred_type = statement.get("predicateType")
    if pred_type not in (
        "https://slsa.dev/provenance/v1",
        "https://slsa.dev/provenance/v0.2",
    ):
        return SlsaProvenanceResult(
            verified=False,
            error_code="SLSA_STATEMENT_INVALID",
            error_detail=f"Unsupported predicateType '{pred_type}'",
        )

    subjects = statement.get("subject", [])
    if not isinstance(subjects, list) or not subjects:
        return SlsaProvenanceResult(
            verified=False,
            error_code="SLSA_STATEMENT_INVALID",
            error_detail="Statement subject array is missing or empty",
        )

    matched_subject, all_digests = _find_matching_subject(subjects, clean_sha)
    if matched_subject is None:
        return SlsaProvenanceResult(
            verified=False,
            error_code="SLSA_DIGEST_MISMATCH",
            error_detail=(
                f"No subject digest matches head_sha '{clean_sha}' "
                f"(found digests: {', '.join(all_digests)})"
            ),
            details=statement,
        )

    raw_pred = statement.get("predicate", {})
    if not isinstance(raw_pred, dict):
        return SlsaProvenanceResult(
            verified=False,
            error_code="SLSA_STATEMENT_INVALID",
            error_detail="Statement predicate must be a JSON object",
        )
    pred = raw_pred
    raw_run_details = pred.get("runDetails")
    run_details = raw_run_details if isinstance(raw_run_details, dict) else {}
    raw_rd_builder = run_details.get("builder")
    raw_pred_builder = pred.get("builder")
    if isinstance(raw_rd_builder, dict):
        builder = raw_rd_builder.get("id") or ""
    elif isinstance(raw_pred_builder, dict):
        builder = raw_pred_builder.get("id") or ""
    else:
        builder = ""
    raw_build_def = pred.get("buildDefinition")
    build_def = raw_build_def if isinstance(raw_build_def, dict) else {}
    build_type = (
        build_def.get("buildType") or pred.get("buildType") or "https://slsa.dev/provenance/v1"
    )
    subj_name = str(matched_subject.get("name", ""))

    return SlsaProvenanceResult(
        verified=True,
        builder_id=str(builder or ""),
        build_type=str(build_type or ""),
        subject_name=subj_name,
        matched_digest=clean_sha,
        details=statement,
    )


def _decode_dsse_payload_json(payload_bytes: bytes) -> dict[str, Any] | SlsaProvenanceResult:
    """Decode UTF-8 DSSE payload bytes into a JSON object statement."""
    try:
        statement = json.loads(payload_bytes.decode("utf-8"))
    except (UnicodeDecodeError, json.JSONDecodeError) as exc:
        return SlsaProvenanceResult(
            verified=False,
            error_code="SLSA_STATEMENT_INVALID",
            error_detail=f"Failed to decode DSSE payload JSON: {exc}",
        )
    if not isinstance(statement, dict):
        return SlsaProvenanceResult(
            verified=False,
            error_code="SLSA_STATEMENT_INVALID",
            error_detail="DSSE payload JSON must be an object",
        )
    return statement


def _decode_signed_dsse_statement(
    parsed_json: dict[str, Any],
    trusted_keys: Sequence[str] | None,
    trusted_identities: Sequence[dict[str, Any]] | None,
) -> dict[str, Any] | SlsaProvenanceResult:
    """Validate DSSE envelope wrapper, compute PAE, verify signatures, and decode payload."""
    if isinstance(parsed_json.get("dsseEnvelope"), dict):
        envelope = parsed_json["dsseEnvelope"]
        raw_vm = parsed_json.get("verificationMaterial")
        verification_material = raw_vm if isinstance(raw_vm, dict) else None
    else:
        envelope = parsed_json
        verification_material = None

    if "payloadType" not in envelope or "payload" not in envelope:
        return SlsaProvenanceResult(
            verified=False,
            error_code="SLSA_SIGNATURE_INVALID",
            error_detail=(
                "Unsigned raw JSON statements are rejected; a signed DSSE envelope is required"
            ),
        )

    payload_type = str(envelope.get("payloadType", ""))
    if payload_type != "application/vnd.in-toto+json":
        return SlsaProvenanceResult(
            verified=False,
            error_code="SLSA_STATEMENT_INVALID",
            error_detail=(
                f"Unsupported DSSE payloadType '{payload_type}' "
                "(expected 'application/vnd.in-toto+json')"
            ),
        )

    payload_bytes = _decode_base64_strict(envelope.get("payload"))
    if payload_bytes is None:
        return SlsaProvenanceResult(
            verified=False,
            error_code="SLSA_STATEMENT_INVALID",
            error_detail="Failed to decode base64 DSSE payload",
        )

    pae = _pre_authentication_encoding(payload_type, payload_bytes)
    sig_err = _verify_dsse_envelope_signatures(
        envelope,
        verification_material,
        pae,
        trusted_keys,
        trusted_identities,
    )
    if sig_err is not None:
        return sig_err

    return _decode_dsse_payload_json(payload_bytes)


def verify_slsa_provenance(
    statement_or_envelope: bytes | str | dict[str, Any],
    head_sha: str,
    *,
    trusted_keys: Sequence[str] | None = None,
    trusted_identities: Sequence[dict[str, Any]] | None = None,
) -> SlsaProvenanceResult:
    """Verify signed DSSE / Sigstore in-toto SLSA v1.0 provenance and digest against head_sha."""
    clean_sha = head_sha.strip().lower()
    if not _RE_SLSA_DIGEST.fullmatch(clean_sha):
        return SlsaProvenanceResult(
            verified=False,
            error_code="SLSA_STATEMENT_INVALID",
            error_detail="head_sha must be a 7-to-64 or 128 character hexadecimal digest",
        )

    parsed_or_err = _parse_json_envelope(statement_or_envelope)
    if isinstance(parsed_or_err, SlsaProvenanceResult):
        return parsed_or_err

    statement_or_err = _decode_signed_dsse_statement(
        parsed_or_err,
        trusted_keys,
        trusted_identities,
    )
    if isinstance(statement_or_err, SlsaProvenanceResult):
        return statement_or_err

    return _validate_in_toto_statement(statement_or_err, clean_sha)
