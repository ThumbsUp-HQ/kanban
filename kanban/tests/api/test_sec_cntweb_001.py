# Copyright 2026 Kanban Platform Contributors
# Apache-2.0 License. See LICENSE for details.
"""Regression and security tests for SEC-CNTWEB-001 (KAN-733).

Covers:
1. Authorized happy-path non-regression for GitHub, GitLab, and Forgejo/Gitea webhooks.
2. Exploit / bypass closure:
   - Streaming pre-size-check abort (413) on chunked payloads without Content-Length.
   - IP-based rate limiting (429 RATE_LIMITED) on /api/v1/webhooks/git/{provider}.
   - Exact project canonical_key prefix matching (preventing CVE-1/OTHER-1 collisions).
   - Strict HTTPS-only artifact URL sanitization (blocking javascript:, data:, http:, etc.).
   - Plain-text normalization of artifact titles (stripping HTML, ZWSP, surrogates).
   - Non-empty external_id enforcement (preventing cross-PR overwrites).
   - Fail-closed handling of non-object JSON payloads and empty external_id upserts.
3. Environment & mode compatibility parity (Gitea alias, Valkey/Pg rate limiter, KEK fallback).
4. Resource, concurrency & boundary limits (exact 1 MiB threshold, commit/key caps, query count).
"""

from __future__ import annotations

import hashlib
import hmac
import json
import uuid
from types import SimpleNamespace
from typing import TYPE_CHECKING

import pytest
from sqlalchemy import event, select

from database.models.repo_binding import ProjectRepoBinding
from database.models.spine import ObjectLink
from database.models.webhooks import ScmArtifact
from database.session import RLSContext
from kanban.api.problems import ProblemException
from kanban.api.v1.webhooks_scm import (
    MAX_COMMITS_PER_DELIVERY,
    MAX_KEYS_PER_ARTIFACT,
    MAX_PAYLOAD_BYTES,
    MAX_UNIQUE_KEYS_PER_DELIVERY,
    SCM_WEBHOOK_IP,
    _extract_artifacts,
    _extract_branch_artifacts,
    _extract_commit_artifacts,
    _extract_issue_keys,
    _extract_pr_artifacts,
    _get_kek,
    _normalize_artifact_title,
    _process_artifacts_and_links,
    _read_bounded_body,
    _sanitize_artifact_url,
    _unseal_webhook_secret,
    _upsert_scm_artifact,
    _WebhookProcessingContext,
    receive_scm_webhook,
)
from kanban.security.envelope import StaticKekProvider, seal_bound
from kanban.security.ratelimit.base import RateLimitDecision, RateLimitPolicy
from kanban.security.ratelimit.valkey import ValkeyRateLimiter

if TYPE_CHECKING:
    from collections.abc import AsyncIterator, Awaitable, Callable

    import httpx

    from kanban.tests.api.conftest import ApiEnv, SeededUser

pytestmark = pytest.mark.committed_db


def _make_kek() -> StaticKekProvider:
    return StaticKekProvider({"kek-v1": b"k" * 32}, current="kek-v1")


async def _create_issue(client: httpx.AsyncClient, project_key: str, summary: str) -> str:
    """Create an issue via API and return its canonical key."""
    resp = await client.post(
        f"/api/v1/projects/{project_key}/issues",
        json={"summary": summary, "description_markdown": f"Body for {summary}"},
    )
    assert resp.status_code == 201, resp.text
    key = resp.json()["key"]
    assert isinstance(key, str)
    return key


async def _create_binding(  # noqa: PLR0913
    api_env: ApiEnv,
    admin: SeededUser,
    project_id: uuid.UUID,
    *,
    slug: str,
    remote_url: str,
    secret_str: str,
) -> uuid.UUID:
    """Create a project repo binding with an envelope-encrypted webhook secret."""
    app = api_env.client._transport.app  # type: ignore[attr-defined] # noqa: SLF001
    kek = _make_kek()
    binding_id = uuid.uuid4()
    aad = f"kanban/repo-binding/v1|{binding_id}|{project_id}".encode()
    sealed = seal_bound(secret_str.encode("utf-8"), aad, kek)
    wrapped_len = len(sealed.wrapped_dek).to_bytes(2, "big")
    wrapped_secret = wrapped_len + sealed.wrapped_dek + sealed.encrypted_secret_blob

    binding = ProjectRepoBinding(
        id=binding_id,
        workspace_id=admin.workspace_id,
        project_id=project_id,
        slug=slug,
        remote_url=remote_url,
        default_ref="main",
        access_mode="bare_git_tools",
        wrapped_webhook_secret=wrapped_secret,
        webhook_secret_dek_kid=sealed.dek_kid,
        created_by=admin.id,
    )
    ctx = RLSContext(principal_id=admin.id, workspace_id=admin.workspace_id)
    async with app.state.session_factory.session(ctx) as session:
        session.add(binding)
        await session.flush()
    return binding_id


def _sign_github(secret: str, raw_body: bytes) -> str:
    digest = hmac.new(secret.encode("utf-8"), raw_body, hashlib.sha256).hexdigest()
    return f"sha256={digest}"


class _FakeValkey:
    """Minimal in-memory Valkey stub for testing ValkeyRateLimiter parity."""

    def __init__(self, *, allow_limit: int = 120) -> None:
        self.counts: dict[str, int] = {}
        self.allow_limit = allow_limit

    async def eval(self, _script: str, _numkeys: int, *args: object) -> list[int]:
        bucket_key = str(args[0])
        current = self.counts.get(bucket_key, 0) + 1
        self.counts[bucket_key] = current
        raw_lim = args[3] if len(args) > 3 else None
        limit = int(raw_lim) if isinstance(raw_lim, (int, str)) else self.allow_limit
        allowed = 1 if current <= limit else 0
        remaining = max(0, limit - current)
        retry_after = 0 if allowed else 60
        return [allowed, remaining, retry_after]


class _DenyLimiter:
    """Rate limiter stub that denies every request."""

    async def hit(self, policy: RateLimitPolicy, key: bytes) -> RateLimitDecision:
        del policy, key
        return RateLimitDecision(allowed=False, remaining=0, retry_after_seconds=42)

    async def reset(self, policy: RateLimitPolicy, key: bytes) -> None:
        del policy, key


class _StreamingChunkRequest:
    """Minimal Starlette-compatible request double tracking streamed chunks."""

    def __init__(
        self,
        chunks: list[bytes],
        *,
        headers: dict[str, str] | None = None,
    ) -> None:
        self._chunks = chunks
        self.headers = headers or {}
        self.chunks_read = 0
        self.bytes_read = 0
        self.body_called = False

    async def body(self) -> bytes:
        self.body_called = True
        msg = "receive_scm_webhook must stream via request.stream(), never request.body()"
        raise AssertionError(msg)

    async def stream(self) -> AsyncIterator[bytes]:
        for chunk in self._chunks:
            self.chunks_read += 1
            self.bytes_read += len(chunk)
            yield chunk


# ---------------------------------------------------------------------------
# 1. Authorized Happy-Path Non-Regression (Positive)
# ---------------------------------------------------------------------------


async def test_1_authorized_happy_path_non_regression(
    api_env: ApiEnv,
    make_user: Callable[..., Awaitable[SeededUser]],
    make_project: Callable[..., Awaitable[uuid.UUID]],
    as_principal: Callable[..., httpx.AsyncClient],
) -> None:
    """Valid GitHub PR and push webhooks persist sanitized HTTPS URLs and links."""
    admin = await make_user("cnt_admin_1", workspace_role="WORKSPACE_ADMIN")
    project_id = await make_project("CNT", created_by=admin)
    client = as_principal(admin, aal_level=2)

    issue_key = await _create_issue(client, "CNT", "Legitimate webhook feature")
    secret_str = "cntweb-valid-secret-1"
    binding_id = await _create_binding(
        api_env,
        admin,
        project_id,
        slug="cnt-repo",
        remote_url="https://github.com/example/cnt-repo.git",
        secret_str=secret_str,
    )

    pr_payload = {
        "action": "opened",
        "number": 77,
        "pull_request": {
            "id": 990077,
            "number": 77,
            "title": f"feat: Implement {issue_key} cleanly",
            "body": f"Closes {issue_key}.",
            "state": "open",
            "html_url": "https://github.com/example/cnt-repo/pull/77",
            "head": {
                "ref": f"feat/{issue_key}",
                "sha": "1111222233334444555566667777888899990000",
            },
        },
        "repository": {
            "clone_url": "https://github.com/example/cnt-repo.git",
            "html_url": "https://github.com/example/cnt-repo",
        },
    }
    raw_body = json.dumps(pr_payload).encode("utf-8")
    resp = await api_env.client.post(
        f"/api/v1/webhooks/git/github?binding_id={binding_id}",
        content=raw_body,
        headers={
            "Content-Type": "application/json",
            "X-GitHub-Delivery": "cnt-happy-1",
            "X-GitHub-Event": "pull_request",
            "X-Hub-Signature-256": _sign_github(secret_str, raw_body),
        },
    )
    assert resp.status_code == 200, resp.text
    body = resp.json()
    assert body == {
        "status": "ok",
        "provider": "github",
        "delivery_id": "cnt-happy-1",
        "links_created": 1,
        "issues_linked": [issue_key],
    }

    app = api_env.client._transport.app  # type: ignore[attr-defined] # noqa: SLF001
    ctx = RLSContext(principal_id=admin.id, workspace_id=admin.workspace_id)
    async with app.state.session_factory.session(ctx) as session:
        art = (
            await session.execute(
                select(ScmArtifact).where(
                    ScmArtifact.repo_binding_id == binding_id,
                    ScmArtifact.artifact_kind == "pull_request",
                )
            )
        ).scalar_one()
        assert art.external_id == "990077"
        assert art.url == "https://github.com/example/cnt-repo/pull/77"
        assert art.title == f"feat: Implement {issue_key} cleanly"

        link = (
            await session.execute(
                select(ObjectLink).where(
                    ObjectLink.target_id == art.object_id,
                    ObjectLink.link_type == "IMPLEMENTED_IN_PR",
                )
            )
        ).scalar_one()
        assert link.source_key_snapshot == issue_key

    # Replay remains idempotent
    resp_dup = await api_env.client.post(
        f"/api/v1/webhooks/git/github?binding_id={binding_id}",
        content=raw_body,
        headers={
            "Content-Type": "application/json",
            "X-GitHub-Delivery": "cnt-happy-1",
            "X-GitHub-Event": "pull_request",
            "X-Hub-Signature-256": _sign_github(secret_str, raw_body),
        },
    )
    assert resp_dup.status_code == 200
    assert resp_dup.json()["status"] == "duplicate_ignored"


# ---------------------------------------------------------------------------
# 2. Exploit / Bypass Closure (SEC-CNTWEB-001 Negative Security Invariant)
# ---------------------------------------------------------------------------


async def test_2a_streaming_pre_size_check_aborts_chunked_dos_before_buffering() -> None:
    """Chunked request without Content-Length aborts at 413 as soon as bytes > MAX_PAYLOAD_BYTES."""
    chunk_size = 256 * 1024  # 256 KiB per chunk
    # 10 chunks = 2.5 MiB total; 5th chunk pushes total to 1.25 MiB (> 1 MiB)
    chunks = [b"a" * chunk_size for _ in range(10)]
    fake_req = _StreamingChunkRequest(chunks, headers={"content-type": "application/json"})

    with pytest.raises(ProblemException) as exc_info:
        await receive_scm_webhook("github", fake_req)  # type: ignore[arg-type]

    assert exc_info.value.status == 413
    assert exc_info.value.code == "PAYLOAD_TOO_LARGE"
    assert not fake_req.body_called
    # Aborted on the 5th chunk (1.25 MiB), never reading chunks 6..10
    assert fake_req.chunks_read == 5
    assert fake_req.bytes_read == 5 * chunk_size


async def test_2b_oversized_chunked_payload_rejected_over_http(
    api_env: ApiEnv,
    make_user: Callable[..., Awaitable[SeededUser]],
    make_project: Callable[..., Awaitable[uuid.UUID]],
) -> None:
    """End-to-end ASGI route rejects >1 MiB non-JSON chunked body via streaming cap."""
    admin = await make_user("cnt_dos", workspace_role="WORKSPACE_ADMIN")
    project_id = await make_project("DOS", created_by=admin)
    binding_id = await _create_binding(
        api_env,
        admin,
        project_id,
        slug="dos-repo",
        remote_url="https://github.com/example/dos-repo.git",
        secret_str="dos-secret",  # noqa: S106
    )

    async def _chunked_stream() -> AsyncIterator[bytes]:
        block = b"x" * (256 * 1024)
        for _ in range(5):
            yield block

    resp = await api_env.client.post(
        f"/api/v1/webhooks/git/github?binding_id={binding_id}",
        content=_chunked_stream(),
        headers={"Content-Type": "text/plain"},
    )
    assert resp.status_code == 413
    assert resp.json()["code"] == "PAYLOAD_TOO_LARGE"


async def test_2c_webhook_ip_rate_limiting_enforced(
    api_env: ApiEnv,
    make_user: Callable[..., Awaitable[SeededUser]],
    make_project: Callable[..., Awaitable[uuid.UUID]],
) -> None:
    """POST /webhooks/git/{provider} enforces IP-based rate limiting and returns 429."""
    admin = await make_user("cnt_rl", workspace_role="WORKSPACE_ADMIN")
    project_id = await make_project("RLP", created_by=admin)
    binding_id = await _create_binding(
        api_env,
        admin,
        project_id,
        slug="rl-repo",
        remote_url="https://github.com/example/rl-repo.git",
        secret_str="rl-secret",  # noqa: S106
    )

    app = api_env.client._transport.app  # type: ignore[attr-defined] # noqa: SLF001
    orig_limiter = app.state.rate_limiter
    app.state.rate_limiter = _DenyLimiter()
    try:
        resp = await api_env.client.post(
            f"/api/v1/webhooks/git/github?binding_id={binding_id}",
            content=b"{}",
            headers={"Content-Type": "application/json"},
        )
    finally:
        app.state.rate_limiter = orig_limiter

    assert resp.status_code == 429
    assert resp.json()["code"] == "RATE_LIMITED"
    assert resp.headers["retry-after"] == "42"


async def test_2d_cross_project_prefix_collision_blocked(
    api_env: ApiEnv,
    make_user: Callable[..., Awaitable[SeededUser]],
    make_project: Callable[..., Awaitable[uuid.UUID]],
    as_principal: Callable[..., httpx.AsyncClient],
) -> None:
    """Tokens like CVE-1 or OTHER-1 never collide with local project issue PRFX-1."""
    admin = await make_user("cnt_pfx", workspace_role="WORKSPACE_ADMIN")
    project_id = await make_project("PRFX", created_by=admin)
    client = as_principal(admin, aal_level=2)

    local_key = await _create_issue(client, "PRFX", "Local issue #1")
    assert local_key == "PRFX-1"

    secret_str = "pfx-secret"
    binding_id = await _create_binding(
        api_env,
        admin,
        project_id,
        slug="pfx-repo",
        remote_url="https://github.com/example/pfx-repo.git",
        secret_str=secret_str,
    )

    # 1. Foreign prefixes ONLY (CVE-1, OTHER-1, KAN-1) -> 0 links, 0 artifacts
    foreign_payload = json.dumps(
        {
            "pull_request": {
                "id": 2001,
                "number": 2001,
                "title": "Fix CVE-1 and OTHER-1 and KAN-1",
                "html_url": "https://github.com/example/pfx-repo/pull/2001",
            },
            "commits": [
                {
                    "id": "c0ffee01",
                    "message": "Mitigate CVE-1 and OTHER-1",
                    "url": "https://github.com/example/pfx-repo/commit/c0ffee01",
                }
            ],
            "ref": "refs/heads/fix/CVE-1",
        }
    ).encode("utf-8")

    resp_foreign = await api_env.client.post(
        f"/api/v1/webhooks/git/github?binding_id={binding_id}",
        content=foreign_payload,
        headers={
            "Content-Type": "application/json",
            "X-GitHub-Delivery": "pfx-foreign-1",
            "X-Hub-Signature-256": _sign_github(secret_str, foreign_payload),
        },
    )
    assert resp_foreign.status_code == 200, resp_foreign.text
    assert resp_foreign.json()["links_created"] == 0
    assert resp_foreign.json()["issues_linked"] == []

    # 2. Mixed foreign + local PRFX-1 -> links ONLY PRFX-1
    mixed_payload = json.dumps(
        {
            "commits": [
                {
                    "id": "c0ffee02",
                    "message": "Address CVE-1, OTHER-1, and PRFX-1",
                    "url": "https://github.com/example/pfx-repo/commit/c0ffee02",
                }
            ]
        }
    ).encode("utf-8")
    resp_mixed = await api_env.client.post(
        f"/api/v1/webhooks/git/github?binding_id={binding_id}",
        content=mixed_payload,
        headers={
            "Content-Type": "application/json",
            "X-GitHub-Delivery": "pfx-mixed-1",
            "X-Hub-Signature-256": _sign_github(secret_str, mixed_payload),
        },
    )
    assert resp_mixed.status_code == 200, resp_mixed.text
    assert resp_mixed.json()["links_created"] == 1
    assert resp_mixed.json()["issues_linked"] == ["PRFX-1"]


async def test_2e_unsanitized_urls_titles_and_empty_external_id_closed(
    api_env: ApiEnv,
    make_user: Callable[..., Awaitable[SeededUser]],
    make_project: Callable[..., Awaitable[uuid.UUID]],
    as_principal: Callable[..., httpx.AsyncClient],
) -> None:
    """Dangerous URLs, XSS/control-char titles, and missing external_id are sanitized/rejected."""
    admin = await make_user("cnt_san", workspace_role="WORKSPACE_ADMIN")
    project_id = await make_project("SAN", created_by=admin)
    client = as_principal(admin, aal_level=2)
    issue_key = await _create_issue(client, "SAN", "Sanitization check")

    secret_str = "san-secret"
    binding_id = await _create_binding(
        api_env,
        admin,
        project_id,
        slug="san-repo",
        remote_url="https://github.com/example/san-repo.git",
        secret_str=secret_str,
    )

    hostile_payload = json.dumps(
        {
            # Valid PR ID with hostile URL + hostile HTML/ZWSP title
            "pull_request": {
                "id": 3001,
                "title": f"<script>alert(1)</script>Fix\u200b {issue_key}\nwith <b>tags</b>",
                "html_url": "javascript:alert(document.cookie)",
                "head": {"ref": f"feat/{issue_key}"},
            },
            # Commits with diverse hostile URLs + script-only title fallback + missing id
            "commits": [
                {
                    "id": "deadbeef01",
                    "message": f"<img src=x onerror=alert(1)>Patch {issue_key}",
                    "url": "data:text/html,<script>alert(1)</script>",
                },
                {
                    "id": "deadbeef02",
                    "message": f"http://insecure.example/c/2 {issue_key}",
                    "url": "http://insecure.example/c/2",
                },
                {
                    "id": "deadbeef03",
                    "message": f"<script>x</script> {issue_key}",
                    "url": "mailto:attacker@example.com",
                },
                {
                    # Missing id/sha -> must NOT be persisted as external_id=''
                    "message": f"Missing id for {issue_key}",
                    "url": "https://github.com/example/san-repo/commit/none",
                },
            ],
            "ref": f"refs/heads/fix/{issue_key}",
            "repository": {
                "clone_url": "https://github.com/example/san-repo.git",
                "html_url": "javascript:alert(1)",
            },
        }
    ).encode("utf-8")

    resp = await api_env.client.post(
        f"/api/v1/webhooks/git/github?binding_id={binding_id}",
        content=hostile_payload,
        headers={
            "Content-Type": "application/json",
            "X-GitHub-Delivery": "san-hostile-1",
            "X-Hub-Signature-256": _sign_github(secret_str, hostile_payload),
        },
    )
    assert resp.status_code == 200, resp.text
    # 1 PR + 3 valid commits + 1 branch = 5 links (commit without id skipped)
    assert resp.json()["links_created"] == 5

    app = api_env.client._transport.app  # type: ignore[attr-defined] # noqa: SLF001
    ctx = RLSContext(principal_id=admin.id, workspace_id=admin.workspace_id)
    async with app.state.session_factory.session(ctx) as session:
        rows = (
            (
                await session.execute(
                    select(ScmArtifact).where(ScmArtifact.repo_binding_id == binding_id)
                )
            )
            .scalars()
            .all()
        )
        assert len(rows) == 5
        for row in rows:
            assert row.external_id != ""
            assert row.url == ""
            assert "<script>" not in row.title
            assert "<img" not in row.title
            assert "\u200b" not in row.title
            assert "\n" not in row.title

    # Missing id/number/iid PRs do NOT collide or overwrite at external_id=''
    missing_pr_1 = json.dumps(
        {
            "pull_request": {
                "title": f"PR A without id {issue_key}",
                "html_url": "https://github.com/example/san-repo/pull/a",
            }
        }
    ).encode("utf-8")
    resp_missing = await api_env.client.post(
        f"/api/v1/webhooks/git/github?binding_id={binding_id}",
        content=missing_pr_1,
        headers={
            "Content-Type": "application/json",
            "X-GitHub-Delivery": "san-missing-pr-1",
            "X-Hub-Signature-256": _sign_github(secret_str, missing_pr_1),
        },
    )
    assert resp_missing.status_code == 200
    assert resp_missing.json()["links_created"] == 0

    # Non-object JSON payload returns deterministic 400 INVALID_JSON (never 500)
    non_obj_payload = b"[1, 2, 3]"
    resp_arr = await api_env.client.post(
        f"/api/v1/webhooks/git/github?binding_id={binding_id}",
        content=non_obj_payload,
        headers={
            "Content-Type": "application/json",
            "X-GitHub-Delivery": "san-array-1",
            "X-Hub-Signature-256": _sign_github(secret_str, non_obj_payload),
        },
    )
    assert resp_arr.status_code == 400
    assert resp_arr.json()["code"] == "INVALID_JSON"

    # Direct URL / title / empty external_id helper defenses
    assert _sanitize_artifact_url("https://github.com/org/repo/pull/1") != ""
    assert _sanitize_artifact_url("java&#x09;script:alert(1)") == ""
    assert _sanitize_artifact_url("https://github.com/a\nb") == ""
    assert _sanitize_artifact_url("/relative/path") == ""
    assert _sanitize_artifact_url("//evil.example/path") == ""
    assert _sanitize_artifact_url("https:///no-host") == ""
    assert _sanitize_artifact_url(12345) == ""
    assert _sanitize_artifact_url("   ") == ""
    assert _normalize_artifact_title("<script>only</script>", "Fallback Title") == "Fallback Title"
    assert _normalize_artifact_title(None, "Fallback None") == "Fallback None"

    with pytest.raises(ProblemException) as surr_exc:
        _normalize_artifact_title("Bad \ud800 title", "Fallback")
    assert surr_exc.value.status == 422
    assert surr_exc.value.code == "INVALID_UTF8_SURROGATE"


# ---------------------------------------------------------------------------
# 3. Environment & Mode Compatibility Parity
# ---------------------------------------------------------------------------


async def test_3_mode_compatibility_parity_gitea_valkey_and_key_material(
    api_env: ApiEnv,
    make_user: Callable[..., Awaitable[SeededUser]],
    make_project: Callable[..., Awaitable[uuid.UUID]],
    as_principal: Callable[..., httpx.AsyncClient],
) -> None:
    """Gitea provider alias, ValkeyRateLimiter backend, and key_material fallback retain parity."""
    admin = await make_user("cnt_par", workspace_role="WORKSPACE_ADMIN")
    project_id = await make_project("PAR", created_by=admin)
    client = as_principal(admin, aal_level=2)
    issue_key = await _create_issue(client, "PAR", "Parity test issue")

    secret_str = "parity-secret"
    binding_id = await _create_binding(
        api_env,
        admin,
        project_id,
        slug="par-repo",
        remote_url="https://gitea.example/team/par-repo.git",
        secret_str=secret_str,
    )

    app = api_env.client._transport.app  # type: ignore[attr-defined] # noqa: SLF001
    orig_limiter = app.state.rate_limiter
    fake_valkey = _FakeValkey(allow_limit=2)
    app.state.rate_limiter = ValkeyRateLimiter(fake_valkey)
    try:
        # 1. Gitea provider canonicalizes to forgejo and works under ValkeyRateLimiter
        gitea_body = json.dumps(
            {
                "commits": [
                    {
                        "id": "gt123456",
                        "message": f"Gitea commit for {issue_key}",
                        "url": "https://gitea.example/team/par-repo/commit/gt123456",
                    }
                ]
            }
        ).encode("utf-8")
        sig = hmac.new(secret_str.encode("utf-8"), gitea_body, hashlib.sha256).hexdigest()
        resp = await api_env.client.post(
            f"/api/v1/webhooks/git/gitea?binding_id={binding_id}",
            content=gitea_body,
            headers={
                "Content-Type": "application/json",
                "X-Gitea-Signature": sig,
                "X-Gitea-Event": "push",
                "X-Gitea-Delivery": "par-gitea-1",
            },
        )
        assert resp.status_code == 200, resp.text
        assert resp.json()["provider"] == "forgejo"
        assert resp.json()["issues_linked"] == [issue_key]
    finally:
        app.state.rate_limiter = orig_limiter

    # 2. Verify _get_kek reads key_material when kek_provider is absent, and raw fallback on error
    fake_app = SimpleNamespace(
        state=SimpleNamespace(
            key_material=SimpleNamespace(master_kek_kid="km-v1", master_kek=b"m" * 32)
        )
    )
    fake_req = SimpleNamespace(app=fake_app)
    kek = _get_kek(fake_req)  # type: ignore[arg-type]
    assert isinstance(kek, StaticKekProvider)

    # Unsealing invalid/truncated ciphertext fails closed (HTTP 500, never raw ciphertext)
    bad_binding = {
        "id": binding_id,
        "project_id": project_id,
        "wrapped_webhook_secret": b"\x00\x04ABCDbroken",
        "webhook_secret_dek_kid": "km-v1",
    }
    with pytest.raises(ProblemException) as bad_unseal_exc:
        _unseal_webhook_secret(bad_binding, fake_req)  # type: ignore[arg-type]
    assert bad_unseal_exc.value.status == 500
    assert bad_unseal_exc.value.code == "WEBHOOK_SECRET_UNSEAL_FAILED"

    short_binding = {
        "id": binding_id,
        "project_id": project_id,
        "wrapped_webhook_secret": b"ab",
        "webhook_secret_dek_kid": "km-v1",
    }
    with pytest.raises(ProblemException) as short_unseal_exc:
        _unseal_webhook_secret(short_binding, fake_req)  # type: ignore[arg-type]
    assert short_unseal_exc.value.status == 500
    assert short_unseal_exc.value.code == "WEBHOOK_SECRET_UNSEAL_FAILED"


# ---------------------------------------------------------------------------
# 4. Resource, Concurrency & Boundary Limits
# ---------------------------------------------------------------------------


async def test_4a_exact_payload_size_boundary() -> None:
    """Exact MAX_PAYLOAD_BYTES passes streaming cap while MAX_PAYLOAD_BYTES+1 aborts 413."""
    exact_req = _StreamingChunkRequest([b"a" * 524_288, b"b" * 524_288])
    body = await _read_bounded_body(exact_req, max_bytes=MAX_PAYLOAD_BYTES)  # type: ignore[arg-type]
    assert len(body) == MAX_PAYLOAD_BYTES

    over_req = _StreamingChunkRequest([b"a" * 524_288, b"b" * 524_289])
    with pytest.raises(ProblemException) as exc_info:
        await _read_bounded_body(over_req, max_bytes=MAX_PAYLOAD_BYTES)  # type: ignore[arg-type]
    assert exc_info.value.status == 413


async def test_4b_commit_and_key_caps_and_bounded_sql_queries(
    api_env: ApiEnv,
    make_user: Callable[..., Awaitable[SeededUser]],
    make_project: Callable[..., Awaitable[uuid.UUID]],
    as_principal: Callable[..., httpx.AsyncClient],
) -> None:
    """Amplification caps bound commits/keys and batch SQL queries to O(1) link insert."""
    # Unit-level verification of commit, per-artifact key, and delivery key caps
    many_keys_msg = " ".join(f"CAP-{idx}" for idx in range(1, 50))
    assert len(_extract_issue_keys(many_keys_msg)) == MAX_KEYS_PER_ARTIFACT

    many_commits_payload = {
        "commits": [
            {
                "id": f"sha-{idx:04d}",
                "message": " ".join(f"CAP-{idx * 10 + j}" for j in range(1, 15)),
                "url": f"https://github.com/org/repo/commit/sha-{idx:04d}",
            }
            for idx in range(MAX_COMMITS_PER_DELIVERY + 40)
        ]
    }
    extracted = _extract_artifacts(many_commits_payload)
    assert len(extracted) <= MAX_COMMITS_PER_DELIVERY
    unique_keys = {k for art in extracted for k in art["keys"]}
    assert len(unique_keys) <= MAX_UNIQUE_KEYS_PER_DELIVERY

    # End-to-end DB verification: 50 commits x 20 keys causes bounded queries (not O(commits*keys))
    admin = await make_user("cnt_cap", workspace_role="WORKSPACE_ADMIN")
    project_id = await make_project("CAP", created_by=admin)
    client = as_principal(admin, aal_level=2)
    issue_key = await _create_issue(client, "CAP", "Amplification target")

    secret_str = "cap-secret"
    binding_id = await _create_binding(
        api_env,
        admin,
        project_id,
        slug="cap-repo",
        remote_url="https://github.com/example/cap-repo.git",
        secret_str=secret_str,
    )

    # 60 commits (capped at 50), each containing CAP-1 + 25 fake keys (capped at 20)
    fake_keys = " ".join(f"FAKE-{j}" for j in range(1, 26))
    amp_payload = json.dumps(
        {
            "commits": [
                {
                    "id": f"amp-{idx:04d}",
                    "message": f"Fix {issue_key} {fake_keys}",
                    "url": f"https://github.com/example/cap-repo/commit/amp-{idx:04d}",
                }
                for idx in range(60)
            ]
        }
    ).encode("utf-8")

    app = api_env.client._transport.app  # type: ignore[attr-defined] # noqa: SLF001
    app_engine = app.state.session_factory._engine  # noqa: SLF001
    query_count = 0

    def _count_queries(*_args: object) -> None:
        nonlocal query_count
        query_count += 1

    event.listen(app_engine.sync_engine, "before_cursor_execute", _count_queries)
    try:
        resp = await api_env.client.post(
            f"/api/v1/webhooks/git/github?binding_id={binding_id}",
            content=amp_payload,
            headers={
                "Content-Type": "application/json",
                "X-GitHub-Delivery": "cap-amp-1",
                "X-Hub-Signature-256": _sign_github(secret_str, amp_payload),
            },
        )
    finally:
        event.remove(app_engine.sync_engine, "before_cursor_execute", _count_queries)

    assert resp.status_code == 200, resp.text
    # Exactly 50 commits linked (60 capped to 50)
    assert resp.json()["links_created"] == MAX_COMMITS_PER_DELIVERY
    # Without batching: 50 * 20 = 1000+ issue queries alone; with batching: 1 issue + 1 art + 1 link
    # + 50*(register_object+insert) + binding/dedup/ratelimit < 120 total queries.
    assert query_count < 120

    # Verify duplicate external_id inside same delivery & empty external_id upsert guard
    ctx = RLSContext(principal_id=admin.id, workspace_id=admin.workspace_id)
    async with app.state.session_factory.session(ctx) as session:
        proc_ctx = _WebhookProcessingContext(
            workspace_id=admin.workspace_id,
            project_id=project_id,
            binding_id=binding_id,
            creator_id=admin.id,
        )
        with pytest.raises(ProblemException) as ext_exc:
            await _upsert_scm_artifact(
                session,
                proc_ctx,
                {
                    "kind": "pull_request",
                    "external_id": "   ",
                    "title": "Bad",
                    "url": "",
                    "metadata": {},
                },
            )
        assert ext_exc.value.status == 422
        assert ext_exc.value.code == "INVALID_ARTIFACT"

        # Direct _upsert_scm_artifact lookup hit & empty _process_artifacts_and_links
        art_id, _ = await _upsert_scm_artifact(
            session,
            proc_ctx,
            {
                "kind": "commit",
                "external_id": "amp-0000",
                "title": "Updated directly",
                "url": "https://github.com/example/cap-repo/commit/amp-0000",
                "metadata": {},
            },
        )
        assert isinstance(art_id, uuid.UUID)
        assert await _process_artifacts_and_links(session, proc_ctx, []) == (0, [])

    # Also cover branch empty name, branch without repo_url, and policy attributes
    assert _extract_branch_artifacts({"ref": "refs/heads/   "}) == []
    no_url_branch = _extract_branch_artifacts({"ref": "refs/heads/feat/CAP-1"})
    assert len(no_url_branch) == 1
    assert no_url_branch[0]["url"] == ""
    assert _extract_pr_artifacts({"pull_request": {"id": True, "title": "CAP-1"}}) == []
    assert _extract_commit_artifacts({"commits": [{"id": "x", "message": 123}]}) == []
    assert SCM_WEBHOOK_IP.name == "scm_webhook_ip"
