# Copyright 2026 Kanban Platform Contributors
# Apache-2.0 License. See LICENSE for details.
"""Regression and security tests for SEC-CNTWEB-004 (KAN-830).

Covers:
1. Authorized happy-path non-regression across GitHub, GitLab, and Forgejo.
2. Exploit / bypass closure:
   - Fail-closed HTTP 500 WEBHOOK_SECRET_UNSEAL_FAILED when open_bound() or envelope parsing fails.
   - Uniform HTTP 401 INVALID_SIGNATURE across missing binding, no secret, wrong provider, bad sig.
   - Cross-provider confusion rejection (/webhooks/git/gitlab on GitHub binding, etc.).
   - Rejection of whitespace-only X-Gitlab-Token and empty/whitespace sealed secrets.
   - Header-mutated replay protection (payload_sha256) and single-tx atomic deduplication.
3. Environment & mode compatibility parity (SCP SSH remote_url, gitea alias, custom domain).
4. Resource, concurrency & boundary limits (concurrent asyncio.gather race, envelope boundaries).
"""

from __future__ import annotations

import asyncio
import hashlib
import hmac
import json
import uuid
from types import SimpleNamespace
from typing import TYPE_CHECKING

import pytest
from sqlalchemy import func, select

from database.models.repo_binding import ProjectRepoBinding
from database.models.webhooks import ScmWebhookDelivery
from database.session import RLSContext
from kanban.api.problems import ProblemException
from kanban.api.v1.kek_deps import get_kek_provider
from kanban.api.v1.webhooks_scm import (
    _extract_remote_host,
    _resolve_binding_provider,
    _unseal_webhook_secret,
    _verify_signature,
)
from kanban.security.envelope import seal_bound

if TYPE_CHECKING:
    from collections.abc import Awaitable, Callable

    import httpx

    from kanban.tests.api.conftest import ApiEnv, SeededUser

pytestmark = pytest.mark.committed_db

UNIFORM_ERROR_STATUS = 401
UNSEAL_ERROR_STATUS = 500
CONCURRENT_REPLAY_COUNT = 5


async def _create_issue(client: httpx.AsyncClient, project_key: str, summary: str) -> str:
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
    secret_str: str | None,
) -> uuid.UUID:
    app = api_env.client._transport.app  # type: ignore[attr-defined] # noqa: SLF001
    binding_id = uuid.uuid4()
    wrapped_secret: bytes | None = None
    dek_kid: str | None = None
    if secret_str is not None:
        kek = get_kek_provider(SimpleNamespace(app=app))  # type: ignore[arg-type]
        aad = f"kanban/repo-binding/v1|{binding_id}|{project_id}".encode()
        sealed = seal_bound(secret_str.encode("utf-8"), aad, kek)
        wrapped_len = len(sealed.wrapped_dek).to_bytes(2, "big")
        wrapped_secret = wrapped_len + sealed.wrapped_dek + sealed.encrypted_secret_blob
        dek_kid = sealed.dek_kid

    binding = ProjectRepoBinding(
        id=binding_id,
        workspace_id=admin.workspace_id,
        project_id=project_id,
        slug=slug,
        remote_url=remote_url,
        default_ref="main",
        access_mode="bare_git_tools",
        wrapped_webhook_secret=wrapped_secret,
        webhook_secret_dek_kid=dek_kid,
        created_by=admin.id,
    )
    ctx = RLSContext(principal_id=admin.id, workspace_id=admin.workspace_id)
    async with app.state.session_factory.session(ctx) as session:
        session.add(binding)
        await session.flush()
    return binding_id


def _sign_hmac(secret: str, raw_body: bytes, *, prefix: str = "") -> str:
    digest = hmac.new(secret.encode("utf-8"), raw_body, hashlib.sha256).hexdigest()
    return f"{prefix}{digest}"


# ---------------------------------------------------------------------------
# 1. Authorized Happy-Path Non-Regression (Positive)
# ---------------------------------------------------------------------------


async def test_1_authorized_happy_path_per_provider(
    api_env: ApiEnv,
    make_user: Callable[..., Awaitable[SeededUser]],
    make_project: Callable[..., Awaitable[uuid.UUID]],
    as_principal: Callable[..., httpx.AsyncClient],
) -> None:
    """Authorized GitHub, GitLab, and Forgejo webhooks succeed against matching bindings."""
    admin = await make_user("cnt04_admin", workspace_role="WORKSPACE_ADMIN")
    project_id = await make_project("CNTF", created_by=admin)
    client = as_principal(admin, aal_level=2)
    issue_key = await _create_issue(client, "CNTF", "Happy webhook verification")

    gh_sec = "valid-gh-secret-04"
    gl_sec = "valid-gl-secret-04"
    fj_sec = "valid-fj-secret-04"

    gh_id = await _create_binding(
        api_env,
        admin,
        project_id,
        slug="gh-happy",
        remote_url="https://github.com/org/gh-happy.git",
        secret_str=gh_sec,
    )
    gl_id = await _create_binding(
        api_env,
        admin,
        project_id,
        slug="gl-happy",
        remote_url="https://gitlab.com/org/gl-happy.git",
        secret_str=gl_sec,
    )
    fj_id = await _create_binding(
        api_env,
        admin,
        project_id,
        slug="fj-happy",
        remote_url="https://forgejo.org/org/fj-happy.git",
        secret_str=fj_sec,
    )

    gh_body = json.dumps({"commits": [{"id": "aa1100", "message": f"Fix {issue_key}"}]}).encode(
        "utf-8"
    )
    r_gh = await api_env.client.post(
        f"/api/v1/webhooks/git/github?binding_id={gh_id}",
        content=gh_body,
        headers={
            "Content-Type": "application/json",
            "X-GitHub-Delivery": "happy-gh-1",
            "X-Hub-Signature-256": _sign_hmac(gh_sec, gh_body, prefix="sha256="),
        },
    )
    assert r_gh.status_code == 200, r_gh.text
    assert r_gh.json()["status"] == "ok"

    gl_body = json.dumps({"commits": [{"id": "bb2200", "message": f"Part 2 {issue_key}"}]}).encode(
        "utf-8"
    )
    r_gl = await api_env.client.post(
        f"/api/v1/webhooks/git/gitlab?binding_id={gl_id}",
        content=gl_body,
        headers={
            "Content-Type": "application/json",
            "X-Gitlab-Event-UUID": "happy-gl-1",
            "X-Gitlab-Token": gl_sec,
        },
    )
    assert r_gl.status_code == 200, r_gl.text
    assert r_gl.json()["status"] == "ok"

    fj_body = json.dumps({"commits": [{"id": "cc3300", "message": f"Part 3 {issue_key}"}]}).encode(
        "utf-8"
    )
    r_fj = await api_env.client.post(
        f"/api/v1/webhooks/git/forgejo?binding_id={fj_id}",
        content=fj_body,
        headers={
            "Content-Type": "application/json",
            "X-Forgejo-Delivery": "happy-fj-1",
            "X-Forgejo-Signature": _sign_hmac(fj_sec, fj_body),
        },
    )
    assert r_fj.status_code == 200, r_fj.text
    assert r_fj.json()["status"] == "ok"


# ---------------------------------------------------------------------------
# 2. Exploit / Bypass Closure (SEC-CNTWEB-004 Negative Security Invariant)
# ---------------------------------------------------------------------------


async def test_2a_fail_closed_unseal_never_accepts_raw_ciphertext(
    api_env: ApiEnv,
    make_user: Callable[..., Awaitable[SeededUser]],
    make_project: Callable[..., Awaitable[uuid.UUID]],
) -> None:
    """KEK mismatch or corrupted envelope fails closed 500 even if signed with raw ciphertext."""
    admin = await make_user("cnt04_unseal", workspace_role="WORKSPACE_ADMIN")
    project_id = await make_project("UNSL", created_by=admin)
    app = api_env.client._transport.app  # type: ignore[attr-defined] # noqa: SLF001

    bad_ciphertext = b"\x00\x04ABCD" + b"corrupted-envelope-bytes"
    binding_id = uuid.uuid4()
    dek_kid = "kek-v1"
    bad_binding = ProjectRepoBinding(
        id=binding_id,
        workspace_id=admin.workspace_id,
        project_id=project_id,
        slug="corrupt-env",
        remote_url="https://github.com/org/corrupt.git",
        default_ref="main",
        access_mode="bare_git_tools",
        wrapped_webhook_secret=bad_ciphertext,
        webhook_secret_dek_kid=dek_kid,
        created_by=admin.id,
    )
    ctx = RLSContext(principal_id=admin.id, workspace_id=admin.workspace_id)
    async with app.state.session_factory.session(ctx) as session:
        session.add(bad_binding)
        await session.flush()

    body = json.dumps({"action": "ping"}).encode("utf-8")
    # Attacker tries signing with the raw ciphertext bytes themselves
    forged_sig = "sha256=" + hmac.new(bad_ciphertext, body, hashlib.sha256).hexdigest()
    resp = await api_env.client.post(
        f"/api/v1/webhooks/git/github?binding_id={binding_id}",
        content=body,
        headers={
            "Content-Type": "application/json",
            "X-GitHub-Delivery": "unseal-fail-1",
            "X-Hub-Signature-256": forged_sig,
        },
    )
    assert resp.status_code == UNSEAL_ERROR_STATUS
    assert resp.json()["code"] == "WEBHOOK_SECRET_UNSEAL_FAILED"

    # Malformed zero-length or truncated envelope headers also fail closed
    req_stub = type("Req", (), {"app": app})()
    for bad_blob in (b"x", b"\x00\x00rest", b"\x00\x20short"):
        with pytest.raises(ProblemException) as exc_info:
            _unseal_webhook_secret(
                {
                    "id": binding_id,
                    "project_id": project_id,
                    "wrapped_webhook_secret": bad_blob,
                    "webhook_secret_dek_kid": "kek-v1",
                },
                req_stub,
            )
        assert exc_info.value.status == UNSEAL_ERROR_STATUS
        assert exc_info.value.code == "WEBHOOK_SECRET_UNSEAL_FAILED"


async def test_2b_uniform_401_prevents_binding_and_secret_enumeration(
    api_env: ApiEnv,
    make_user: Callable[..., Awaitable[SeededUser]],
    make_project: Callable[..., Awaitable[uuid.UUID]],
) -> None:
    """Missing bindings, unconfigured secrets, and bad signatures return identical 401."""
    admin = await make_user("cnt04_enum", workspace_role="WORKSPACE_ADMIN")
    project_id = await make_project("ENUM", created_by=admin)

    no_sec_id = await _create_binding(
        api_env,
        admin,
        project_id,
        slug="enum-no-sec",
        remote_url="https://github.com/org/enum-nosec.git",
        secret_str=None,
    )
    enum_secret = "real-secret-enum"
    with_sec_id = await _create_binding(
        api_env,
        admin,
        project_id,
        slug="enum-with-sec",
        remote_url="https://github.com/org/enum-sec.git",
        secret_str=enum_secret,
    )

    body = json.dumps({"action": "ping"}).encode("utf-8")
    headers = {
        "Content-Type": "application/json",
        "X-Hub-Signature-256": "sha256=" + ("0" * 64),
    }

    r_missing = await api_env.client.post(
        f"/api/v1/webhooks/git/github?binding_id={uuid.uuid4()}",
        content=body,
        headers=headers,
    )
    r_bad_uuid = await api_env.client.post(
        "/api/v1/webhooks/git/github?binding_id=not-a-uuid",
        content=body,
        headers=headers,
    )
    r_no_sec = await api_env.client.post(
        f"/api/v1/webhooks/git/github?binding_id={no_sec_id}",
        content=body,
        headers=headers,
    )
    r_bad_sig = await api_env.client.post(
        f"/api/v1/webhooks/git/github?binding_id={with_sec_id}",
        content=body,
        headers=headers,
    )

    expected_tuple: set[tuple[int, str, str, str]] = set()
    for resp in (r_missing, r_bad_uuid, r_no_sec, r_bad_sig):
        assert resp.status_code == UNIFORM_ERROR_STATUS
        data = resp.json()
        expected_tuple.add((resp.status_code, data["code"], data["title"], data["detail"]))
    assert expected_tuple == {
        (401, "INVALID_SIGNATURE", "Invalid Signature", "Webhook authentication failed")
    }


async def test_2c_cross_provider_confusion_and_whitespace_secret_rejected(
    api_env: ApiEnv,
    make_user: Callable[..., Awaitable[SeededUser]],
    make_project: Callable[..., Awaitable[uuid.UUID]],
) -> None:
    """Cross-provider endpoints, whitespace tokens, and whitespace secrets are rejected 401."""
    admin = await make_user("cnt04_prov", workspace_role="WORKSPACE_ADMIN")
    project_id = await make_project("PROV", created_by=admin)

    secret = "shared-cross-secret"
    gh_id = await _create_binding(
        api_env,
        admin,
        project_id,
        slug="prov-gh",
        remote_url="https://github.com/org/prov-gh.git",
        secret_str=secret,
    )
    gl_id = await _create_binding(
        api_env,
        admin,
        project_id,
        slug="prov-gl",
        remote_url="https://gitlab.com/org/prov-gl.git",
        secret_str=secret,
    )
    whitespace_secret = "   "
    ws_sec_gl_id = await _create_binding(
        api_env,
        admin,
        project_id,
        slug="prov-ws-gl",
        remote_url="https://gitlab.com/org/prov-ws-gl.git",
        secret_str=whitespace_secret,
    )

    body = json.dumps({"action": "ping"}).encode("utf-8")

    # 1. GitHub binding attacked via /webhooks/git/gitlab with valid secret as X-Gitlab-Token
    r_gh_as_gl = await api_env.client.post(
        f"/api/v1/webhooks/git/gitlab?binding_id={gh_id}",
        content=body,
        headers={"Content-Type": "application/json", "X-Gitlab-Token": secret},
    )
    assert r_gh_as_gl.status_code == UNIFORM_ERROR_STATUS
    assert r_gh_as_gl.json()["code"] == "INVALID_SIGNATURE"

    # 2. GitHub binding attacked via /webhooks/git/forgejo with Forgejo HMAC
    r_gh_as_fj = await api_env.client.post(
        f"/api/v1/webhooks/git/forgejo?binding_id={gh_id}",
        content=body,
        headers={
            "Content-Type": "application/json",
            "X-Forgejo-Signature": _sign_hmac(secret, body),
        },
    )
    assert r_gh_as_fj.status_code == UNIFORM_ERROR_STATUS

    # 3. GitLab binding attacked via /webhooks/git/github
    r_gl_as_gh = await api_env.client.post(
        f"/api/v1/webhooks/git/github?binding_id={gl_id}",
        content=body,
        headers={
            "Content-Type": "application/json",
            "X-Hub-Signature-256": _sign_hmac(secret, body, prefix="sha256="),
        },
    )
    assert r_gl_as_gh.status_code == UNIFORM_ERROR_STATUS

    # 4. Whitespace-padded and whitespace-only X-Gitlab-Token rejected
    for tok in ("   ", f" {secret} "):
        r_ws = await api_env.client.post(
            f"/api/v1/webhooks/git/gitlab?binding_id={gl_id}",
            content=body,
            headers={"Content-Type": "application/json", "X-Gitlab-Token": tok},
        )
        assert r_ws.status_code == UNIFORM_ERROR_STATUS

    # 5. Binding with whitespace-only unsealed secret rejected
    r_empty_sec = await api_env.client.post(
        f"/api/v1/webhooks/git/gitlab?binding_id={ws_sec_gl_id}",
        content=body,
        headers={"Content-Type": "application/json", "X-Gitlab-Token": "   "},
    )
    assert r_empty_sec.status_code == UNIFORM_ERROR_STATUS


async def test_2d_header_mutated_replay_and_single_tx_deduplication(
    api_env: ApiEnv,
    make_user: Callable[..., Awaitable[SeededUser]],
    make_project: Callable[..., Awaitable[uuid.UUID]],
    as_principal: Callable[..., httpx.AsyncClient],
) -> None:
    """Replaying signed body with mutated X-GitHub-Delivery is deduplicated by payload hash."""
    admin = await make_user("cnt04_rep", workspace_role="WORKSPACE_ADMIN")
    project_id = await make_project("REPY", created_by=admin)
    client = as_principal(admin, aal_level=2)
    issue_key = await _create_issue(client, "REPY", "Replay guard issue")

    secret = "replay-secret-04"
    binding_id = await _create_binding(
        api_env,
        admin,
        project_id,
        slug="repy-repo",
        remote_url="https://github.com/org/repy-repo.git",
        secret_str=secret,
    )

    body = json.dumps({"commits": [{"id": "dead1234", "message": f"Fix {issue_key}"}]}).encode(
        "utf-8"
    )
    sig = _sign_hmac(secret, body, prefix="sha256=")

    r1 = await api_env.client.post(
        f"/api/v1/webhooks/git/github?binding_id={binding_id}",
        content=body,
        headers={
            "Content-Type": "application/json",
            "X-GitHub-Delivery": "orig-delivery-1",
            "X-Hub-Signature-256": sig,
        },
    )
    assert r1.status_code == 200, r1.text
    assert r1.json()["status"] == "ok"
    assert r1.json()["links_created"] == 1

    # Attacker mutates unsigned X-GitHub-Delivery header on the exact signed payload
    r2 = await api_env.client.post(
        f"/api/v1/webhooks/git/github?binding_id={binding_id}",
        content=body,
        headers={
            "Content-Type": "application/json",
            "X-GitHub-Delivery": "mutated-delivery-999",
            "X-Hub-Signature-256": sig,
        },
    )
    assert r2.status_code == 200, r2.text
    assert r2.json()["status"] == "duplicate_ignored"

    app = api_env.client._transport.app  # type: ignore[attr-defined] # noqa: SLF001
    ctx = RLSContext(principal_id=admin.id, workspace_id=admin.workspace_id)
    async with app.state.session_factory.session(ctx) as session:
        deliv_count = await session.scalar(
            select(func.count())
            .select_from(ScmWebhookDelivery)
            .where(ScmWebhookDelivery.repo_binding_id == binding_id)
        )
        assert deliv_count == 1


# ---------------------------------------------------------------------------
# 3. Environment & Mode Compatibility Parity
# ---------------------------------------------------------------------------


async def test_3_mode_compatibility_ssh_scp_and_custom_self_hosted_hosts(
    api_env: ApiEnv,
    make_user: Callable[..., Awaitable[SeededUser]],
    make_project: Callable[..., Awaitable[uuid.UUID]],
    as_principal: Callable[..., httpx.AsyncClient],
) -> None:
    """SCP SSH URLs, slug provider hints, and custom self-hosted domains preserve parity."""
    admin = await make_user("cnt04_par", workspace_role="WORKSPACE_ADMIN")
    project_id = await make_project("PRTY", created_by=admin)
    client = as_principal(admin, aal_level=2)
    issue_key = await _create_issue(client, "PRTY", "SSH and custom host parity")

    secret = "parity-ssh-secret"
    scp_gh_id = await _create_binding(
        api_env,
        admin,
        project_id,
        slug="ssh-repo",
        remote_url="git@github.com:org/ssh-repo.git",
        secret_str=secret,
    )
    custom_id = await _create_binding(
        api_env,
        admin,
        project_id,
        slug="custom-git",
        remote_url="https://git.corp.internal/team/custom.git",
        secret_str=secret,
    )

    body1 = json.dumps({"commits": [{"id": "scp111", "message": f"Refs {issue_key}"}]}).encode(
        "utf-8"
    )
    r_ssh_ok = await api_env.client.post(
        f"/api/v1/webhooks/git/github?binding_id={scp_gh_id}",
        content=body1,
        headers={
            "Content-Type": "application/json",
            "X-GitHub-Delivery": "scp-1",
            "X-Hub-Signature-256": _sign_hmac(secret, body1, prefix="sha256="),
        },
    )
    assert r_ssh_ok.status_code == 200
    assert r_ssh_ok.json()["status"] == "ok"

    # SCP git@github.com rejects gitlab caller
    r_ssh_wrong = await api_env.client.post(
        f"/api/v1/webhooks/git/gitlab?binding_id={scp_gh_id}",
        content=body1,
        headers={"Content-Type": "application/json", "X-Gitlab-Token": secret},
    )
    assert r_ssh_wrong.status_code == UNIFORM_ERROR_STATUS

    # Custom domain with no forge hint works under valid Gitea/Forgejo signature
    body2 = json.dumps({"commits": [{"id": "cust222", "message": f"Custom {issue_key}"}]}).encode(
        "utf-8"
    )
    r_custom = await api_env.client.post(
        f"/api/v1/webhooks/git/gitea?binding_id={custom_id}",
        content=body2,
        headers={
            "Content-Type": "application/json",
            "X-Gitea-Delivery": "custom-1",
            "X-Gitea-Signature": _sign_hmac(secret, body2),
        },
    )
    assert r_custom.status_code == 200
    assert r_custom.json()["provider"] == "forgejo"


# ---------------------------------------------------------------------------
# 4. Resource, Concurrency & Boundary Limits
# ---------------------------------------------------------------------------


async def test_4_concurrent_atomic_dedup_and_helper_boundaries(
    api_env: ApiEnv,
    make_user: Callable[..., Awaitable[SeededUser]],
    make_project: Callable[..., Awaitable[uuid.UUID]],
    as_principal: Callable[..., httpx.AsyncClient],
) -> None:
    """Concurrent identical webhook races yield strictly 1 ok and N-1 duplicate_ignored."""
    admin = await make_user("cnt04_race", workspace_role="WORKSPACE_ADMIN")
    project_id = await make_project("RACE", created_by=admin)
    client = as_principal(admin, aal_level=2)
    issue_key = await _create_issue(client, "RACE", "Concurrent webhook race")

    secret = "race-secret-04"
    binding_id = await _create_binding(
        api_env,
        admin,
        project_id,
        slug="race-repo",
        remote_url="https://github.com/org/race-repo.git",
        secret_str=secret,
    )

    body = json.dumps({"commits": [{"id": "race999", "message": f"Race {issue_key}"}]}).encode(
        "utf-8"
    )
    sig = _sign_hmac(secret, body, prefix="sha256=")

    async def _send_one(idx: int) -> dict[str, object]:
        resp = await api_env.client.post(
            f"/api/v1/webhooks/git/github?binding_id={binding_id}",
            content=body,
            headers={
                "Content-Type": "application/json",
                "X-GitHub-Delivery": f"race-deliv-{idx % 2}",
                "X-Hub-Signature-256": sig,
            },
        )
        assert resp.status_code == 200, resp.text
        return dict(resp.json())

    results = await asyncio.gather(*(_send_one(i) for i in range(CONCURRENT_REPLAY_COUNT)))
    statuses = [r["status"] for r in results]
    assert statuses.count("ok") == 1
    assert statuses.count("duplicate_ignored") == CONCURRENT_REPLAY_COUNT - 1

    # Direct helper coverage for host extraction, provider resolution, and unknown provider guard
    assert _extract_remote_host("") == ""
    assert _extract_remote_host("invalid-path-without-host") == ""
    assert _extract_remote_host("git@github.com:org/repo.git") == "github.com"
    assert _resolve_binding_provider({"provider": "gitea"}) == "forgejo"
    assert _resolve_binding_provider({"slug": "gitlab-mirror", "remote_url": "bare"}) == "gitlab"
    assert _resolve_binding_provider({"slug": "plain", "remote_url": "bare"}) is None

    req_headers = type("ReqStub", (), {"headers": {}})()
    with pytest.raises(ProblemException) as unk_exc:
        _verify_signature("bitbucket", req_headers, b"{}", b"secret")
    assert unk_exc.value.status == UNIFORM_ERROR_STATUS
