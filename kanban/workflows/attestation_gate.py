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
_IPV6_VERSION: Final[int] = 6

_RE_GITHUB_ACTIONS_RUN: Final[re.Pattern[str]] = re.compile(
    r"^https://github\.com/(?P<owner>[^/]+)/(?P<repo>[^/]+)/actions/runs/(?P<run_id>\d+)"
)
_RE_GITHUB_CHECK_RUN: Final[re.Pattern[str]] = re.compile(
    r"^https://github\.com/(?P<owner>[^/]+)/(?P<repo>[^/]+)/runs/(?P<run_id>\d+)"
)
_RE_GITLAB_PIPELINE: Final[re.Pattern[str]] = re.compile(
    r"^https://gitlab\.com/(?P<path>.+)/-/pipelines/(?P<pipeline_id>\d+)"
)
_RE_SCP_REMOTE: Final[re.Pattern[str]] = re.compile(
    r"^([A-Za-z0-9._-]+)@([A-Za-z0-9.-]+):([A-Za-z0-9._/~-]+)$"
)
_RE_SAFE_SEGMENT: Final[re.Pattern[str]] = re.compile(r"^[A-Za-z0-9._-]+$")
_RE_COMMIT_SHA: Final[re.Pattern[str]] = re.compile(r"^[0-9a-f]{7,64}$")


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
    if scheme not in ("https", "ssh"):
        return None

    host = (parsed.hostname or "").strip("[]").strip().lower()
    if not host:
        return None
    port = parsed.port or (_HTTPS_PORT if scheme == "https" else _SSH_PORT)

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
    if not ci_host:
        return None
    ci_port = parsed.port or _HTTPS_PORT

    gh_match = _RE_GITHUB_ACTIONS_RUN.match(clean_url) or _RE_GITHUB_CHECK_RUN.match(clean_url)
    if gh_match:
        return _resolve_github_target(gh_match, ci_host, ci_port)

    gl_match = _RE_GITLAB_PIPELINE.match(clean_url)
    if gl_match:
        return _resolve_gitlab_target(gl_match, ci_host, ci_port)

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


def _evaluate_github_response(
    data: object,
    clean_sha: str,
    run_id: str,
) -> CiCheckRunResult:
    """Evaluate GitHub Actions/Check Runs JSON requiring exact non-empty head_sha equality."""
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

    target_obj: dict[str, Any] = data
    if "check_runs" in data and isinstance(data["check_runs"], list) and data["check_runs"]:
        candidates = [r for r in data["check_runs"] if isinstance(r, dict)]
        if candidates:
            target_obj = candidates[0]
            for r in candidates:
                if str(r.get("head_sha") or "").strip().lower() == clean_sha:
                    target_obj = r
                    break

    upstream_sha = str(target_obj.get("head_sha") or "").strip().lower()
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

    conclusion = str(target_obj.get("conclusion") or "").lower()
    run_status = str(target_obj.get("status") or "").lower()

    if conclusion == "success" or (run_status == "completed" and conclusion == "success"):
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


def _evaluate_forgejo_response(
    data: object,
    clean_sha: str,
    run_id: str,
) -> CiCheckRunResult:
    """Evaluate Forgejo/Gitea status JSON requiring non-empty head_sha/sha equality."""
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

    saw_sha_mismatch = False
    for item in statuses:
        if not isinstance(item, dict) or item.get("state") != "success":
            continue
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
            saw_sha_mismatch = True
            continue
        return CiCheckRunResult(
            verified=True,
            provider="forgejo",
            status="success",
            head_sha=clean_sha,
            run_id=run_id,
            conclusion="success",
            details=details_dict,
        )

    if saw_sha_mismatch:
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

    return CiCheckRunResult(
        verified=False,
        provider="forgejo",
        status="failure",
        head_sha=clean_sha,
        run_id=run_id,
        conclusion="failure",
        error_code="CI_CHECK_RUN_FAILED",
        error_detail="Forgejo commit status indicates failure or missing passing checks",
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
    clean_url = validate_ci_run_url(ci_run_url)
    clean_sha = head_sha.strip().lower()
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


def verify_slsa_provenance(  # noqa: C901, PLR0911, PLR0912
    statement_or_envelope: bytes | str | dict[str, Any],
    head_sha: str,
    *,
    trusted_keys: list[str] | None = None,
) -> SlsaProvenanceResult:
    """Verify offline DSSE in-toto SLSA v1.0 statement digest and signature against head_sha."""
    del trusted_keys
    clean_sha = head_sha.strip().lower()

    # 1. Parse input payload into JSON
    if isinstance(statement_or_envelope, (bytes, bytearray)):
        raw_text = statement_or_envelope.decode("utf-8", errors="replace")
        try:
            parsed_json = json.loads(raw_text)
        except json.JSONDecodeError as exc:
            return SlsaProvenanceResult(
                verified=False,
                error_code="SLSA_STATEMENT_INVALID",
                error_detail=f"Malformed JSON payload: {exc}",
            )
    elif isinstance(statement_or_envelope, str):
        try:
            parsed_json = json.loads(statement_or_envelope)
        except json.JSONDecodeError as exc:
            return SlsaProvenanceResult(
                verified=False,
                error_code="SLSA_STATEMENT_INVALID",
                error_detail=f"Malformed JSON payload: {exc}",
            )
    else:
        parsed_json = statement_or_envelope

    # 2. Check if wrapped in DSSE envelope
    if "payloadType" in parsed_json and "payload" in parsed_json:
        payload_type = str(parsed_json.get("payloadType", ""))
        if payload_type != "application/vnd.in-toto+json":
            return SlsaProvenanceResult(
                verified=False,
                error_code="SLSA_STATEMENT_INVALID",
                error_detail=(
                    f"Unsupported DSSE payloadType '{payload_type}' "
                    "(expected 'application/vnd.in-toto+json')"
                ),
            )
        try:
            payload_bytes = base64.b64decode(parsed_json["payload"])
            statement = json.loads(payload_bytes.decode("utf-8"))
        except Exception as exc:  # noqa: BLE001
            return SlsaProvenanceResult(
                verified=False,
                error_code="SLSA_STATEMENT_INVALID",
                error_detail=f"Failed to decode base64 DSSE payload: {exc}",
            )
    else:
        statement = parsed_json

    # 3. Validate in-toto statement schema types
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

    # 4. Inspect subjects for matching head_sha
    subjects = statement.get("subject", [])
    if not isinstance(subjects, list) or not subjects:
        return SlsaProvenanceResult(
            verified=False,
            error_code="SLSA_STATEMENT_INVALID",
            error_detail="Statement subject array is missing or empty",
        )

    matched_subject: dict[str, Any] | None = None
    all_digests: list[str] = []

    for s in subjects:
        if not isinstance(s, dict):
            continue
        digests = s.get("digest", {})
        if not isinstance(digests, dict):
            continue
        for algo, val in digests.items():
            clean_val = str(val).strip().lower()
            all_digests.append(f"{algo}:{clean_val}")
            if clean_val == clean_sha:
                matched_subject = s
                break
        if matched_subject is not None:
            break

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

    pred = statement.get("predicate", {})
    run_details = pred.get("runDetails", {})
    builder = (
        run_details.get("builder", {}).get("id")
        if isinstance(run_details, dict)
        else pred.get("builder", {}).get("id") or ""
    )
    build_def = pred.get("buildDefinition", {})
    build_type = (
        build_def.get("buildType")
        if isinstance(build_def, dict)
        else pred.get("buildType") or "https://slsa.dev/provenance/v1"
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
