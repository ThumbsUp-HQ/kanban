# Copyright 2026 Kanban Platform Contributors
# Apache-2.0 License. See LICENSE for details.
"""REST API router for inbound SCM webhooks (KB-DEVSECOPS-BUS-01)."""

from __future__ import annotations

import hashlib
import hmac
import json
import logging
import re
import urllib.parse
import uuid
from dataclasses import dataclass
from typing import TYPE_CHECKING, Any, Final, NoReturn

from fastapi import APIRouter, Depends, Request, status
from sqlalchemy import text

from database.session import RLSContext, RLSSessionFactory
from kanban.api.problems import ProblemException
from kanban.api.timing import timing_floor
from kanban.content.html_to_gfm import is_safe_url
from kanban.content.normalize import ContentNormalizeError, normalize_plain_text
from kanban.security.client_ip import resolve_client_ip
from kanban.security.envelope import KekProvider, SealedSecret, StaticKekProvider, open_bound
from kanban.security.ratelimit import RateLimitPolicy, rate_limited

if TYPE_CHECKING:
    from collections.abc import Sequence

    from sqlalchemy.ext.asyncio import AsyncSession

logger = logging.getLogger(__name__)

router = APIRouter(prefix="/webhooks/git", tags=["webhooks-scm"])

MAX_PAYLOAD_BYTES: Final[int] = 1_048_576  # 1 MiB limit
ENVELOPE_HEADER_SIZE: Final[int] = 2
MAX_COMMITS_PER_DELIVERY: Final[int] = 50
MAX_KEYS_PER_ARTIFACT: Final[int] = 20
MAX_UNIQUE_KEYS_PER_DELIVERY: Final[int] = 100
MAX_ARTIFACT_TITLE_LEN: Final[int] = 255
MAX_COMMIT_TITLE_LEN: Final[int] = 200
MAX_STATE_LEN: Final[int] = 64
MAX_SHA_LEN: Final[int] = 128
MAX_EXTERNAL_ID_LEN: Final[int] = 255
_CTL_OR_SPACE_MAX: Final[int] = 32
_DEL_CODE_POINT: Final[int] = 127
KEY_RE: Final[re.Pattern[str]] = re.compile(r"\b([A-Z][A-Z0-9_]{1,15}-\d+)\b")

SCM_WEBHOOK_IP: Final[RateLimitPolicy] = RateLimitPolicy(
    name="scm_webhook_ip",
    limit=120,
    window_seconds=60,
    fail_mode="closed",
)


def _resolve_webhook_ip_key(request: Request) -> Sequence[str]:
    """Resolve spoof-resistant client IP key for inbound SCM webhook rate limiting."""
    return [resolve_client_ip(request)]


@dataclass(frozen=True)
class _WebhookProcessingContext:
    """Context holding tenant and binding identifiers for webhook execution."""

    workspace_id: uuid.UUID
    project_id: uuid.UUID
    binding_id: uuid.UUID
    creator_id: uuid.UUID


def _get_kek(request: Request) -> KekProvider:
    """Retrieve KEK provider from app state or return fallback."""
    kek: KekProvider | None = getattr(request.app.state, "kek_provider", None)
    if kek is not None:
        return kek
    key_material = getattr(request.app.state, "key_material", None)
    if key_material is not None:
        fallback = StaticKekProvider(
            {key_material.master_kek_kid: key_material.master_kek},
            current=key_material.master_kek_kid,
        )
    else:
        fallback = StaticKekProvider({"kek-v1": b"k" * 32}, current="kek-v1")
    request.app.state.kek_provider = fallback
    return fallback


def _extract_delivery_id(provider: str, request: Request, raw_body: bytes) -> str:
    """Extract or derive unique delivery identifier from provider request headers."""
    headers = request.headers
    if provider == "github":
        delivery_id = headers.get("x-github-delivery")
    elif provider == "gitlab":
        delivery_id = headers.get("x-gitlab-event-uuid") or headers.get("x-gitlab-delivery")
    elif provider in ("forgejo", "gitea"):
        delivery_id = headers.get("x-forgejo-delivery") or headers.get("x-gitea-delivery")
    else:
        delivery_id = None

    if not delivery_id:
        delivery_id = headers.get("x-delivery-id")

    if not delivery_id:
        delivery_id = hashlib.sha256(raw_body).hexdigest()[:32]

    return delivery_id


def _extract_event_type(provider: str, request: Request) -> str:
    """Extract event type name from provider headers."""
    headers = request.headers
    if provider == "github":
        return headers.get("x-github-event", "unknown")
    if provider == "gitlab":
        return headers.get("x-gitlab-event", "unknown")
    if provider in ("forgejo", "gitea"):
        return headers.get("x-forgejo-event") or headers.get("x-gitea-event", "unknown")
    return "unknown"


_HOST_PROVIDER_HINTS: Final[tuple[tuple[str, str], ...]] = (
    ("github", "github"),
    ("gitlab", "gitlab"),
    ("forgejo", "forgejo"),
    ("gitea", "forgejo"),
    ("codeberg.org", "forgejo"),
)


def _raise_invalid_signature() -> NoReturn:
    """Raise uniform HTTP 401 INVALID_SIGNATURE to prevent binding/secret enumeration."""
    msg = "Webhook authentication failed"
    raise ProblemException(
        code="INVALID_SIGNATURE",
        status=401,
        title="Invalid Signature",
        detail=msg,
    )


def _extract_remote_host(remote_url: str) -> str:
    """Extract lowercase hostname from HTTPS, SSH, or SCP-style repository remote URLs."""
    trimmed = remote_url.strip()
    if not trimmed:
        return ""
    if "://" in trimmed:
        return (urllib.parse.urlsplit(trimmed).hostname or "").lower()
    if ":" in trimmed:
        user_host = trimmed.split(":", 1)[0]
        if "@" in user_host:
            return user_host.split("@", 1)[1].lower()
    return ""


def _resolve_binding_provider(binding_row: dict[str, Any]) -> str | None:
    """Infer canonical SCM forge provider configured for a repository binding."""
    explicit = binding_row.get("provider")
    if isinstance(explicit, str) and explicit.strip():
        norm = explicit.strip().lower()
        return "forgejo" if norm == "gitea" else norm

    remote_url = binding_row.get("remote_url")
    if isinstance(remote_url, str):
        host = _extract_remote_host(remote_url)
        for needle, provider_name in _HOST_PROVIDER_HINTS:
            if needle in host:
                return provider_name

    slug = binding_row.get("slug")
    if isinstance(slug, str):
        slug_lower = slug.lower()
        for needle, provider_name in _HOST_PROVIDER_HINTS:
            if needle in slug_lower:
                return provider_name

    return None


def _verify_binding_provider(canonical_provider: str, binding_row: dict[str, Any]) -> None:
    """Reject cross-provider webhook calls against a binding for a different forge."""
    configured_provider = _resolve_binding_provider(binding_row)
    if configured_provider is not None and canonical_provider != configured_provider:
        _raise_invalid_signature()


def _verify_hmac_sha256(
    secret_bytes: bytes,
    raw_body: bytes,
    header_sig: str | None,
    *,
    require_sha256_prefix: bool,
) -> None:
    """Verify HMAC-SHA256 webhook signature in constant time, failing closed 401."""
    if not header_sig:
        _raise_invalid_signature()
    computed = hmac.new(secret_bytes, raw_body, hashlib.sha256).hexdigest()
    expected = f"sha256={computed}" if require_sha256_prefix else computed
    candidate = header_sig if require_sha256_prefix else header_sig.removeprefix("sha256=")
    if not hmac.compare_digest(expected, candidate):
        _raise_invalid_signature()


def _verify_signature(
    provider: str,
    request: Request,
    raw_body: bytes,
    secret_bytes: bytes,
) -> None:
    """Verify cryptographic HMAC signature or exact token from Git forge provider."""
    if not secret_bytes or not secret_bytes.strip():
        _raise_invalid_signature()

    headers = request.headers
    if provider == "github":
        _verify_hmac_sha256(
            secret_bytes,
            raw_body,
            headers.get("x-hub-signature-256"),
            require_sha256_prefix=True,
        )
    elif provider in ("forgejo", "gitea"):
        header_sig = headers.get("x-forgejo-signature") or headers.get("x-gitea-signature")
        _verify_hmac_sha256(secret_bytes, raw_body, header_sig, require_sha256_prefix=False)
    elif provider == "gitlab":
        header_token = headers.get("x-gitlab-token")
        if not header_token or not header_token.strip():
            _raise_invalid_signature()
        secret_str = secret_bytes.decode("utf-8", errors="replace")
        if not hmac.compare_digest(secret_str, header_token):
            _raise_invalid_signature()
    else:
        _raise_invalid_signature()


def _extract_repo_patterns(request: Request, payload: dict[str, Any]) -> list[str]:
    """Extract candidate repo URL patterns from query parameters and webhook payload."""
    repo_dict = payload.get("repository", {}) if isinstance(payload.get("repository"), dict) else {}
    patterns: list[str] = []
    repo_url_param = request.query_params.get("repo_url")
    if repo_url_param:
        patterns.append(repo_url_param)
    for field in ("clone_url", "html_url", "ssh_url", "full_name"):
        val = repo_dict.get(field)
        if val and isinstance(val, str):
            patterns.append(val)
    return patterns


async def _lookup_repo_binding(
    request: Request,
    payload: dict[str, Any],
    session_factory: RLSSessionFactory,
) -> dict[str, Any]:
    """Lookup repository binding row by binding_id or repository URL."""
    binding_id_str = request.query_params.get("binding_id")
    binding_row: dict[str, Any] | None = None

    anon_ctx = RLSContext(
        principal_id=uuid.UUID(int=0),
        workspace_id=uuid.UUID(int=0),
        token_scopes=("system",),
    )

    async with session_factory.session(anon_ctx) as lookup_session:
        if binding_id_str:
            try:
                b_uuid = uuid.UUID(binding_id_str)
                res = await lookup_session.execute(
                    text("SELECT * FROM get_repo_binding_for_webhook(:id)"),
                    {"id": b_uuid},
                )
                m_row = res.mappings().one_or_none()
                if m_row is not None:
                    binding_row = dict(m_row)
            except ValueError:
                pass

        if binding_row is None:
            patterns = _extract_repo_patterns(request, payload)
            for pattern in patterns:
                res = await lookup_session.execute(
                    text("SELECT * FROM find_repo_binding_by_url_for_webhook(:url)"),
                    {"url": pattern},
                )
                row = res.mappings().one_or_none()
                if row is not None:
                    binding_row = dict(row)
                    break

    if binding_row is None:
        _raise_invalid_signature()
    return dict(binding_row)


def _unseal_webhook_secret(binding_row: dict[str, Any], request: Request) -> bytes:
    """Unseal envelope-encrypted webhook secret for repository binding fail-closed."""
    wrapped_secret = binding_row.get("wrapped_webhook_secret")
    secret_dek_kid = binding_row.get("webhook_secret_dek_kid")
    if wrapped_secret is None or secret_dek_kid is None:
        _raise_invalid_signature()

    kek = _get_kek(request)
    binding_id = binding_row["id"]
    project_id = binding_row["project_id"]
    aad = f"kanban/repo-binding/v1|{binding_id}|{project_id}".encode()
    raw_s = bytes(wrapped_secret)
    if len(raw_s) <= ENVELOPE_HEADER_SIZE:
        logger.error("Malformed webhook secret envelope header for binding %s", binding_id)
        err_msg = "Unable to unseal webhook verification secret"
        raise ProblemException(
            code="WEBHOOK_SECRET_UNSEAL_FAILED",
            status=500,
            title="Webhook Secret Error",
            detail=err_msg,
        )

    w_len = int.from_bytes(raw_s[:ENVELOPE_HEADER_SIZE], "big")
    if w_len <= 0 or ENVELOPE_HEADER_SIZE + w_len >= len(raw_s):
        logger.error("Corrupted webhook secret envelope length for binding %s", binding_id)
        err_msg = "Unable to unseal webhook verification secret"
        raise ProblemException(
            code="WEBHOOK_SECRET_UNSEAL_FAILED",
            status=500,
            title="Webhook Secret Error",
            detail=err_msg,
        )

    w_dek = raw_s[ENVELOPE_HEADER_SIZE : ENVELOPE_HEADER_SIZE + w_len]
    s_blob = raw_s[ENVELOPE_HEADER_SIZE + w_len :]
    sealed = SealedSecret(
        encrypted_secret_blob=s_blob,
        wrapped_dek=w_dek,
        dek_kid=str(secret_dek_kid),
    )
    try:
        ba = open_bound(sealed, aad, kek)
        secret_bytes = bytes(ba)
    except Exception as exc:
        logger.exception("Failed to open webhook secret for binding %s", binding_id)
        err_msg = "Unable to unseal webhook verification secret"
        raise ProblemException(
            code="WEBHOOK_SECRET_UNSEAL_FAILED",
            status=500,
            title="Webhook Secret Error",
            detail=err_msg,
        ) from exc

    if not secret_bytes or not secret_bytes.strip():
        _raise_invalid_signature()
    return secret_bytes


def _extract_issue_keys(*texts: str, limit: int = MAX_KEYS_PER_ARTIFACT) -> list[str]:
    """Extract deduplicated candidate issue keys up to ``limit`` without unbounded allocation."""
    keys: list[str] = []
    seen: set[str] = set()
    for text_val in texts:
        if not text_val:
            continue
        for match in KEY_RE.finditer(text_val):
            key = match.group(1)
            if key not in seen:
                seen.add(key)
                keys.append(key)
                if len(keys) >= limit:
                    return keys
    return keys


def _sanitize_artifact_url(raw_url: object) -> str:
    """Validate an SCM artifact URL as strictly HTTPS-only and safe, returning '' if disallowed."""
    if not isinstance(raw_url, str):
        return ""
    candidate = raw_url.strip()
    if not candidate:
        return ""
    if any(ord(ch) <= _CTL_OR_SPACE_MAX or ord(ch) == _DEL_CODE_POINT for ch in candidate):
        return ""
    if not is_safe_url(candidate):
        return ""
    parsed = urllib.parse.urlsplit(candidate)
    if parsed.scheme.lower() != "https" or not parsed.netloc:
        return ""
    return candidate


def _normalize_artifact_title(
    raw_title: object,
    fallback: str,
    *,
    max_len: int = MAX_ARTIFACT_TITLE_LEN,
) -> str:
    """Normalize an untrusted SCM artifact title via ``normalize_plain_text``."""
    raw_str = raw_title if isinstance(raw_title, str) else ""
    bounded_raw = raw_str[: max_len * 4]
    try:
        cleaned = normalize_plain_text(bounded_raw)[:max_len].strip()
    except ContentNormalizeError as exc:
        raise ProblemException(
            code=exc.code,
            status=422,
            title="Invalid Artifact Title",
            detail="Artifact title failed text normalization",
        ) from exc
    if cleaned:
        return cleaned
    return normalize_plain_text(fallback)[:max_len].strip()


def _extract_non_empty_id(
    obj: dict[str, Any],
    *fields: str,
    allow_int: bool = False,
) -> str:
    """Extract a non-empty bounded external identifier from candidate fields."""
    for field in fields:
        val = obj.get(field)
        if isinstance(val, str):
            stripped = val.strip()
            if stripped:
                return stripped[:MAX_EXTERNAL_ID_LEN]
        elif allow_int and isinstance(val, int) and not isinstance(val, bool) and val > 0:
            return str(val)[:MAX_EXTERNAL_ID_LEN]
    return ""


def _bounded_optional_str(val: object, max_len: int) -> str | None:
    """Return bounded string or None when input is absent or non-string."""
    if isinstance(val, str):
        stripped = val.strip()
        return stripped[:max_len] if stripped else None
    return None


def _extract_pr_artifacts(payload: dict[str, Any]) -> list[dict[str, Any]]:
    """Extract PR/MR artifacts from webhook payload."""
    pr_obj = payload.get("pull_request") or payload.get("merge_request")
    if not (pr_obj and isinstance(pr_obj, dict)):
        return []
    ext_id = _extract_non_empty_id(pr_obj, "id", "number", "iid", allow_int=True)
    if not ext_id:
        return []
    raw_title = pr_obj.get("title")
    pr_title = raw_title if isinstance(raw_title, str) else ""
    raw_body = pr_obj.get("body") or pr_obj.get("description")
    pr_body = raw_body if isinstance(raw_body, str) else ""
    pr_head = pr_obj.get("head", {}) if isinstance(pr_obj.get("head"), dict) else {}
    raw_ref = pr_head.get("ref") or pr_obj.get("source_branch")
    pr_head_ref = raw_ref if isinstance(raw_ref, str) else ""
    keys = _extract_issue_keys(pr_title, pr_body, pr_head_ref, limit=MAX_KEYS_PER_ARTIFACT)
    if not keys:
        return []
    raw_num = pr_obj.get("number") or pr_obj.get("iid")
    is_valid_num = isinstance(raw_num, (int, str)) and not isinstance(raw_num, bool)
    safe_num = raw_num if is_valid_num else None
    return [
        {
            "kind": "pull_request",
            "external_id": ext_id,
            "title": _normalize_artifact_title(pr_title, f"PR #{ext_id}"),
            "url": _sanitize_artifact_url(pr_obj.get("html_url") or pr_obj.get("url")),
            "state": _bounded_optional_str(pr_obj.get("state"), MAX_STATE_LEN),
            "head_sha": _bounded_optional_str(
                pr_head.get("sha") or pr_obj.get("sha"),
                MAX_SHA_LEN,
            ),
            "keys": keys,
            "link_kind": "IMPLEMENTED_IN_PR",
            "metadata": {"number": safe_num},
        }
    ]


def _extract_commit_artifacts(payload: dict[str, Any]) -> list[dict[str, Any]]:
    """Extract commit artifacts from webhook payload up to ``MAX_COMMITS_PER_DELIVERY``."""
    commits = payload.get("commits", [])
    if not isinstance(commits, list):
        return []
    artifacts: list[dict[str, Any]] = []
    for c in commits[:MAX_COMMITS_PER_DELIVERY]:
        if not isinstance(c, dict):
            continue
        c_id = _extract_non_empty_id(c, "id", "sha")
        if not c_id:
            continue
        raw_msg = c.get("message")
        msg = raw_msg if isinstance(raw_msg, str) else ""
        keys = _extract_issue_keys(msg, limit=MAX_KEYS_PER_ARTIFACT)
        if not keys:
            continue
        first_line = msg.split("\n", 1)[0][:MAX_COMMIT_TITLE_LEN]
        artifacts.append(
            {
                "kind": "commit",
                "external_id": c_id,
                "title": _normalize_artifact_title(
                    first_line,
                    f"Commit {c_id[:8]}",
                    max_len=MAX_COMMIT_TITLE_LEN,
                ),
                "url": _sanitize_artifact_url(c.get("url")),
                "state": "committed",
                "head_sha": c_id[:MAX_SHA_LEN],
                "keys": keys,
                "link_kind": "REFERENCED_BY_COMMIT",
                "metadata": {"author": c.get("author")},
            }
        )
    return artifacts


def _extract_branch_artifacts(payload: dict[str, Any]) -> list[dict[str, Any]]:
    """Extract branch ref artifacts from webhook payload."""
    ref = payload.get("ref", "")
    if not (ref and isinstance(ref, str) and ref.startswith("refs/heads/")):
        return []
    branch_name = ref.removeprefix("refs/heads/").strip()
    if not branch_name:
        return []
    branch_keys = _extract_issue_keys(branch_name, limit=MAX_KEYS_PER_ARTIFACT)
    if not branch_keys:
        return []
    repo_dict = payload.get("repository", {}) if isinstance(payload.get("repository"), dict) else {}
    raw_repo_url = repo_dict.get("html_url")
    candidate_url = (
        f"{raw_repo_url.strip().rstrip('/')}/tree/{branch_name}"
        if isinstance(raw_repo_url, str) and raw_repo_url.strip()
        else ""
    )
    return [
        {
            "kind": "branch",
            "external_id": branch_name[:MAX_EXTERNAL_ID_LEN],
            "title": _normalize_artifact_title(branch_name, "branch"),
            "url": _sanitize_artifact_url(candidate_url),
            "state": "active",
            "head_sha": _bounded_optional_str(payload.get("after"), MAX_SHA_LEN),
            "keys": branch_keys,
            "link_kind": "TRACKED_ON_BRANCH",
            "metadata": {"ref": ref[:MAX_ARTIFACT_TITLE_LEN]},
        }
    ]


def _extract_artifacts(payload: dict[str, Any]) -> list[dict[str, Any]]:
    """Extract all relevant Git artifacts referencing issue keys within delivery bounds."""
    raw_artifacts: list[dict[str, Any]] = []
    raw_artifacts.extend(_extract_pr_artifacts(payload))
    raw_artifacts.extend(_extract_commit_artifacts(payload))
    raw_artifacts.extend(_extract_branch_artifacts(payload))

    bounded: list[dict[str, Any]] = []
    seen_keys: set[str] = set()
    for art in raw_artifacts:
        kept_keys: list[str] = []
        for key in art["keys"]:
            if key in seen_keys:
                kept_keys.append(key)
            elif len(seen_keys) < MAX_UNIQUE_KEYS_PER_DELIVERY:
                seen_keys.add(key)
                kept_keys.append(key)
        if kept_keys:
            art["keys"] = kept_keys
            bounded.append(art)
    return bounded


async def _upsert_scm_artifact(
    session: AsyncSession,
    ctx: _WebhookProcessingContext,
    art: dict[str, Any],
    *,
    existing_entry: tuple[uuid.UUID, uuid.UUID] | None = None,
    skip_lookup: bool = False,
) -> tuple[uuid.UUID, uuid.UUID]:
    """Upsert SCM artifact record and return ``(artifact_id, object_id)``."""
    ext_id = str(art.get("external_id") or "").strip()
    if not ext_id:
        msg = "SCM artifact external_id must be non-empty"
        raise ProblemException(
            code="INVALID_ARTIFACT",
            status=422,
            title="Invalid Artifact",
            detail=msg,
        )

    art_row_pair = existing_entry
    if art_row_pair is None and not skip_lookup:
        art_res = await session.execute(
            text(
                "SELECT id, object_id FROM scm_artifacts "
                "WHERE repo_binding_id = :repo_id "
                "  AND artifact_kind = :kind "
                "  AND external_id = :ext_id"
            ),
            {
                "repo_id": ctx.binding_id,
                "kind": art["kind"],
                "ext_id": ext_id,
            },
        )
        art_row = art_res.mappings().one_or_none()
        if art_row is not None:
            r_id = uuid.UUID(str(art_row["id"]))
            r_obj = uuid.UUID(str(art_row["object_id"])) if art_row["object_id"] else r_id
            art_row_pair = (r_id, r_obj)

    meta_json = json.dumps(art["metadata"])

    if art_row_pair is not None:
        art_id, art_obj_id = art_row_pair
        await session.execute(
            text(
                "UPDATE scm_artifacts SET "
                "  title = :title, url = :url, state = :state, "
                "  head_sha = :sha, metadata_json = CAST(:meta AS jsonb) "
                "WHERE id = :id"
            ),
            {
                "id": art_id,
                "title": art["title"],
                "url": art["url"],
                "state": art.get("state"),
                "sha": art.get("head_sha"),
                "meta": meta_json,
            },
        )
        return art_id, art_obj_id

    art_id = uuid.uuid4()
    art_ckey = f"scm:{ctx.binding_id}:{art['kind']}:{ext_id}"
    await session.execute(
        text(
            "SELECT register_object("
            "  CAST('scm_artifact' AS object_kind), :ws, :proj, :ckey, :title, :creator, :id"
            ")"
        ),
        {
            "ws": ctx.workspace_id,
            "proj": ctx.project_id,
            "ckey": art_ckey,
            "title": art["title"][:MAX_ARTIFACT_TITLE_LEN],
            "creator": ctx.creator_id,
            "id": art_id,
        },
    )
    await session.execute(
        text(
            "INSERT INTO scm_artifacts ("
            "  id, object_id, workspace_id, project_id, repo_binding_id, "
            "  artifact_kind, external_id, title, url, state, head_sha, metadata_json"
            ") VALUES ("
            "  :id, :obj_id, :ws, :proj, :repo, :kind, :ext, :title, :url, :state, "
            "  :sha, CAST(:meta AS jsonb)"
            ")"
        ),
        {
            "id": art_id,
            "obj_id": art_id,
            "ws": ctx.workspace_id,
            "proj": ctx.project_id,
            "repo": ctx.binding_id,
            "kind": art["kind"],
            "ext": ext_id,
            "title": art["title"],
            "url": art["url"],
            "state": art.get("state"),
            "sha": art.get("head_sha"),
            "meta": meta_json,
        },
    )
    return art_id, art_id


async def _resolve_matching_issues(
    session: AsyncSession,
    project_id: uuid.UUID,
    candidate_keys: list[str],
) -> dict[str, tuple[uuid.UUID, str]]:
    """Resolve candidate canonical issue keys belonging strictly to ``project_id``."""
    if not candidate_keys:
        return {}
    issue_res = await session.execute(
        text(
            "SELECT i.id, o.canonical_key "
            "FROM issues i "
            "JOIN objects o ON o.id = i.id "
            "JOIN projects p ON p.id = i.project_id "
            "WHERE i.project_id = :proj_id "
            "  AND split_part(o.canonical_key, '-', 1) = p.identifier "
            "  AND o.canonical_key = ANY(:keys)"
        ),
        {"proj_id": project_id, "keys": candidate_keys},
    )
    return {
        str(row["canonical_key"]): (uuid.UUID(str(row["id"])), str(row["canonical_key"]))
        for row in issue_res.mappings()
    }


async def _fetch_existing_scm_artifacts(
    session: AsyncSession,
    binding_id: uuid.UUID,
    matched_artifacts: list[tuple[dict[str, Any], list[tuple[uuid.UUID, str]]]],
) -> dict[tuple[str, str], tuple[uuid.UUID, uuid.UUID]]:
    """Fetch existing ``scm_artifacts`` rows for candidate kind/external_id pairs."""
    kind_ext_pairs = list(
        dict.fromkeys(f"{art['kind']}:{art['external_id']}" for art, _ in matched_artifacts)
    )
    existing_res = await session.execute(
        text(
            "SELECT id, object_id, artifact_kind, external_id "
            "FROM scm_artifacts "
            "WHERE repo_binding_id = :repo_id "
            "  AND (artifact_kind || ':' || external_id) = ANY(:pairs)"
        ),
        {"repo_id": binding_id, "pairs": kind_ext_pairs},
    )
    existing_map: dict[tuple[str, str], tuple[uuid.UUID, uuid.UUID]] = {}
    for row in existing_res.mappings():
        r_id = uuid.UUID(str(row["id"]))
        r_obj = uuid.UUID(str(row["object_id"])) if row["object_id"] else r_id
        existing_map[(str(row["artifact_kind"]), str(row["external_id"]))] = (r_id, r_obj)
    return existing_map


async def _batch_insert_object_links(
    session: AsyncSession,
    ctx: _WebhookProcessingContext,
    pending_links: list[tuple[uuid.UUID, uuid.UUID, str, str, str]],
) -> tuple[int, list[str]]:
    """Batch-insert missing ``object_links`` rows and return count and linked issue keys."""
    res_links = await session.execute(
        text(
            "INSERT INTO object_links ("
            "  id, workspace_id, source_id, source_type, target_id, target_type, "
            "  link_type, link_state, source_key_snapshot, target_key_snapshot, created_by_id"
            ") "
            "SELECT "
            "  uuidv7(), :ws, v.src_id, CAST('issue' AS object_kind), v.tgt_id, "
            "  CAST('scm_artifact' AS object_kind), CAST(v.ltype AS link_kind), "
            "  'ACTIVE', v.s_key, v.t_key, :creator "
            "FROM unnest("
            "  CAST(:src_ids AS uuid[]), "
            "  CAST(:tgt_ids AS uuid[]), "
            "  CAST(:ltypes AS text[]), "
            "  CAST(:s_keys AS text[]), "
            "  CAST(:t_keys AS text[])"
            ") AS v(src_id, tgt_id, ltype, s_key, t_key) "
            "ON CONFLICT (source_id, target_id, link_type) DO NOTHING "
            "RETURNING source_key_snapshot"
        ),
        {
            "ws": ctx.workspace_id,
            "creator": ctx.creator_id,
            "src_ids": [p[0] for p in pending_links],
            "tgt_ids": [p[1] for p in pending_links],
            "ltypes": [p[2] for p in pending_links],
            "s_keys": [p[3] for p in pending_links],
            "t_keys": [p[4] for p in pending_links],
        },
    )
    created_keys = [str(row[0]) for row in res_links.all()]
    return len(created_keys), created_keys


async def _process_artifacts_and_links(
    session: AsyncSession,
    ctx: _WebhookProcessingContext,
    artifacts: list[dict[str, Any]],
) -> tuple[int, list[str]]:
    """Process extracted artifacts and batch-link them to matching project issues."""
    if not artifacts:
        return 0, []

    candidate_keys = list(dict.fromkeys(k for art in artifacts for k in art["keys"]))
    issue_map = await _resolve_matching_issues(session, ctx.project_id, candidate_keys)
    if not issue_map:
        return 0, []

    matched_artifacts: list[tuple[dict[str, Any], list[tuple[uuid.UUID, str]]]] = []
    for art in artifacts:
        matched_issues = [issue_map[k] for k in art["keys"] if k in issue_map]
        if matched_issues:
            matched_artifacts.append((art, matched_issues))

    existing_map = await _fetch_existing_scm_artifacts(
        session,
        ctx.binding_id,
        matched_artifacts,
    )

    pending_links: list[tuple[uuid.UUID, uuid.UUID, str, str, str]] = []
    seen_link_tuples: set[tuple[uuid.UUID, uuid.UUID, str]] = set()
    for art, matched_issues in matched_artifacts:
        pair_key = (str(art["kind"]), str(art["external_id"]))
        art_id, art_obj_id = await _upsert_scm_artifact(
            session,
            ctx,
            art,
            existing_entry=existing_map.get(pair_key),
            skip_lookup=True,
        )
        existing_map[pair_key] = (art_id, art_obj_id)

        link_kind = str(art["link_kind"])
        art_title = str(art["title"])[:MAX_ARTIFACT_TITLE_LEN]
        for issue_id, issue_key in matched_issues:
            dedup_key = (issue_id, art_obj_id, link_kind)
            if dedup_key not in seen_link_tuples:
                seen_link_tuples.add(dedup_key)
                pending_links.append((issue_id, art_obj_id, link_kind, issue_key, art_title))

    return await _batch_insert_object_links(session, ctx, pending_links)


async def _read_bounded_body(
    request: Request,
    *,
    max_bytes: int = MAX_PAYLOAD_BYTES,
) -> bytes:
    """Stream request body incrementally and abort immediately if size exceeds ``max_bytes``."""
    cl_header = request.headers.get("content-length")
    if cl_header:
        try:
            if int(cl_header) > max_bytes:
                msg = f"Payload exceeds limit of {max_bytes} bytes"
                raise ProblemException(
                    code="PAYLOAD_TOO_LARGE",
                    status=413,
                    title="Payload Too Large",
                    detail=msg,
                )
        except ValueError:
            pass

    chunks: list[bytes] = []
    total_bytes = 0
    async for chunk in request.stream():
        total_bytes += len(chunk)
        if total_bytes > max_bytes:
            msg = f"Payload exceeds limit of {max_bytes} bytes"
            raise ProblemException(
                code="PAYLOAD_TOO_LARGE",
                status=413,
                title="Payload Too Large",
                detail=msg,
            )
        chunks.append(chunk)

    return b"".join(chunks)


@router.post(
    "/{provider}",
    status_code=status.HTTP_200_OK,
    summary="Receive inbound Git forge webhook",
    dependencies=[
        Depends(rate_limited(SCM_WEBHOOK_IP, key_func=_resolve_webhook_ip_key)),
    ],
)
async def receive_scm_webhook(
    provider: str,
    request: Request,
) -> dict[str, Any]:
    """Process inbound webhook from GitHub, GitLab, or Forgejo."""
    async with timing_floor(floor_ms=25.0):
        provider_norm = provider.lower()
        if provider_norm not in ("github", "gitlab", "forgejo", "gitea"):
            msg = f"Unsupported SCM webhook provider: {provider}"
            raise ProblemException(
                code="UNSUPPORTED_PROVIDER",
                status=400,
                title="Unsupported Provider",
                detail=msg,
            )
        canonical_provider = "forgejo" if provider_norm == "gitea" else provider_norm

        raw_body = await _read_bounded_body(request, max_bytes=MAX_PAYLOAD_BYTES)

        delivery_id = _extract_delivery_id(canonical_provider, request, raw_body)
        event_type = _extract_event_type(canonical_provider, request)

        try:
            parsed: Any = json.loads(raw_body.decode("utf-8")) if raw_body else {}
        except Exception as exc:
            msg = "Failed to parse request JSON payload"
            raise ProblemException(
                code="INVALID_JSON",
                status=400,
                title="Invalid JSON",
                detail=msg,
            ) from exc

        if not isinstance(parsed, dict):
            msg = "Webhook JSON payload must be a JSON object"
            raise ProblemException(
                code="INVALID_JSON",
                status=400,
                title="Invalid JSON",
                detail=msg,
            )
        payload: dict[str, Any] = parsed

        session_factory: RLSSessionFactory | None = getattr(
            request.app.state, "session_factory", None
        )
        if session_factory is None:
            err_msg = "RLSSessionFactory not configured on app.state"
            raise RuntimeError(err_msg)

        # 1. Lookup binding, verify provider, unseal secret, & verify signature
        binding_row = await _lookup_repo_binding(request, payload, session_factory)
        binding_id = uuid.UUID(str(binding_row["id"]))
        workspace_id = uuid.UUID(str(binding_row["workspace_id"]))
        project_id = uuid.UUID(str(binding_row["project_id"]))
        creator_id = uuid.UUID(str(binding_row["created_by"]))

        _verify_binding_provider(canonical_provider, binding_row)
        secret_bytes = _unseal_webhook_secret(binding_row, request)
        _verify_signature(canonical_provider, request, raw_body, secret_bytes)

        # 2. Extract artifacts & perform atomic deduplication + DB mutation in a single transaction
        artifacts = _extract_artifacts(payload)
        sha256_hash = hashlib.sha256(raw_body).hexdigest()
        proc_ctx = RLSContext(
            principal_id=creator_id,
            workspace_id=workspace_id,
            token_scopes=("system", "webhook"),
        )

        async with session_factory.session(proc_ctx) as proc_session:
            await proc_session.execute(
                text("SELECT pg_advisory_xact_lock(hashtext(:lock_key))"),
                {"lock_key": f"scm-webhook:{binding_id}"},
            )
            dup_hash_res = await proc_session.execute(
                text(
                    "SELECT 1 FROM scm_webhook_deliveries "
                    "WHERE repo_binding_id = :repo_id AND payload_sha256 = :sha "
                    "LIMIT 1"
                ),
                {"repo_id": binding_id, "sha": sha256_hash},
            )
            if dup_hash_res.scalar_one_or_none() is not None:
                return {
                    "status": "duplicate_ignored",
                    "delivery_id": delivery_id,
                    "message": "Delivery already processed",
                }

            ins_res = await proc_session.execute(
                text(
                    "INSERT INTO scm_webhook_deliveries ("
                    "  id, workspace_id, repo_binding_id, provider, "
                    "  delivery_id, event_type, payload_sha256"
                    ") VALUES (:id, :ws, :repo, :prov, :del_id, :event, :sha) "
                    "ON CONFLICT (repo_binding_id, delivery_id) DO NOTHING "
                    "RETURNING id"
                ),
                {
                    "id": uuid.uuid4(),
                    "ws": workspace_id,
                    "repo": binding_id,
                    "prov": canonical_provider,
                    "del_id": delivery_id,
                    "event": event_type,
                    "sha": sha256_hash,
                },
            )
            if ins_res.scalar_one_or_none() is None:
                return {
                    "status": "duplicate_ignored",
                    "delivery_id": delivery_id,
                    "message": "Delivery already processed",
                }

            proc_ctx_obj = _WebhookProcessingContext(
                workspace_id=workspace_id,
                project_id=project_id,
                binding_id=binding_id,
                creator_id=creator_id,
            )
            links_count, linked_keys = await _process_artifacts_and_links(
                proc_session,
                proc_ctx_obj,
                artifacts,
            )

        return {
            "status": "ok",
            "provider": canonical_provider,
            "delivery_id": delivery_id,
            "links_created": links_count,
            "issues_linked": linked_keys,
        }
