# Copyright 2026 Kanban Platform Contributors
# Apache-2.0 License. See LICENSE for details.
"""Regression and security tests for SEC-CNTWEB-015 (KAN-671).

Covers:
1. Authorized Happy-Path Non-Regression (Positive) across repo_bindings,
   webhooks_scm, and admin/webhooks when kek_provider or key_material is configured.
2. Exploit / Bypass Closure (SEC-CNTWEB-015 Negative Security Invariant): when
   app.state.kek_provider and app.state.key_material are unset outside
   PYTEST_CURRENT_TEST (or monkeypatched off), all three routers fail closed with
   HTTP 500 KEY_MATERIAL_UNAVAILABLE instead of caching StaticKekProvider(b'k'*32).
3. Environment & Mode Compatibility Parity (app.state.key_material,
   load_key_material(), PYTEST_CURRENT_TEST isolation, and provider/URL parity).
4. Resource, Concurrency & Boundary Limits (concurrent gather fail-closed checks,
   boundary inputs, and >=95% coverage across touched modules).
"""

from __future__ import annotations

import asyncio
import base64
import hashlib
import hmac
import json
import uuid
from pathlib import Path
from types import SimpleNamespace
from typing import TYPE_CHECKING, Protocol, cast

import pytest
from sqlalchemy import select, text

from database.models.repo_binding import ProjectRepoBinding
from database.models.spine import ObjectLink
from database.models.webhooks import ScmWebhookDelivery, WebhookDelivery, WebhookSubscription
from database.models.workspace_settings import WorkspaceSettings
from database.session import RLSContext
from kanban.api.problems import ProblemException
from kanban.api.v1 import kek_deps, repo_bindings, webhooks_scm
from kanban.api.v1.admin import webhooks as admin_webhooks
from kanban.api.v1.kek_deps import get_kek_provider
from kanban.repos.mirror import FakeGitCommandRunner, GitResult, MirrorManager, MirrorPolicy
from kanban.security.envelope import SealedSecret, StaticKekProvider, open_bound, seal_bound
from kanban.security.keys import KeyMaterial, KeyMaterialError

if TYPE_CHECKING:
    from collections.abc import AsyncIterator, Awaitable, Callable

    import httpx
    from sqlalchemy.ext.asyncio import AsyncSession
    from starlette.requests import Request

    from kanban.tests.api.conftest import ApiEnv, SeededUser

pytestmark = pytest.mark.committed_db

_PROD_KEK_BYTES = b"p" * 32
_PROD_KEK_KID = "prod-kek-v1"
_ALT_KEK_BYTES = b"m" * 32
_ALT_KEK_KID = "alt-kek-v2"


_SEEDED_SECRET = "seeded-gh-secret"
_ENV_SECRET = "env-secret-15"
_BND_SECRET = "bnd-secret"
_TEST_CSRF_HMAC = b"\x00" * 32


def _make_prod_kek() -> StaticKekProvider:
    """Return an explicitly configured non-fallback KEK provider."""
    return StaticKekProvider({_PROD_KEK_KID: _PROD_KEK_BYTES}, current=_PROD_KEK_KID)


def _make_key_material(*, kid: str = _ALT_KEK_KID, kek: bytes = _ALT_KEK_BYTES) -> KeyMaterial:
    """Return a valid KeyMaterial instance for testing key_material resolution."""
    return KeyMaterial(
        master_kek=kek,
        auth_pepper=b"a" * 32,
        session_hmac_key=_TEST_CSRF_HMAC,
        master_kek_kid=kid,
    )


def _b64url(raw: bytes) -> str:
    """Encode 32-byte key in unpadded URL-safe base64 for KANBAN_* env vars."""
    return base64.urlsafe_b64encode(raw).decode("ascii").rstrip("=")


async def _enroll_totp(session: AsyncSession, principal_id: uuid.UUID) -> None:
    """Enroll and confirm active TOTP factor to satisfy require_admin_aal2."""
    fid = (
        await session.execute(
            text("SELECT kb_auth.totp_enroll(:p_id, :blob, :dek, 'kek-v1')"),
            {"p_id": principal_id, "blob": b"\x01" + b"\x00" * 28, "dek": b"\x01" + b"\x00" * 44},
        )
    ).scalar_one()
    await session.execute(
        text("SELECT kb_auth.totp_confirm(:p_fid, 100)"),
        {"p_fid": fid},
    )
    await session.commit()


def _sign_hmac(secret: str, raw_body: bytes, *, prefix: str = "") -> str:
    """Compute hex HMAC-SHA256 signature with optional prefix."""
    digest = hmac.new(secret.encode("utf-8"), raw_body, hashlib.sha256).hexdigest()
    return f"{prefix}{digest}"


def _make_mirror_manager(tmp_path: Path, count: int = 4) -> MirrorManager:
    """Create MirrorManager backed by FakeGitCommandRunner."""
    responses: list[GitResult] = []
    for _ in range(count):
        responses.append(GitResult(0, "ok", ""))
        responses.append(GitResult(0, "0123456789abcdef0123456789abcdef01234567\n", ""))
    return MirrorManager(
        base_dir=tmp_path / "git-mirrors",
        policy=MirrorPolicy(allow_file_protocol=False),
        runner=FakeGitCommandRunner(responses=responses),
    )


async def _create_issue(client: httpx.AsyncClient, project_key: str, summary: str) -> str:
    """Create a project issue via REST API and return its canonical key."""
    resp = await client.post(
        f"/api/v1/projects/{project_key}/issues",
        json={"summary": summary, "description_markdown": f"Body for {summary}"},
    )
    assert resp.status_code == 201, resp.text
    key = resp.json()["key"]
    assert isinstance(key, str)
    return key


async def _seed_binding_with_secret(  # noqa: PLR0913
    api_env: ApiEnv,
    admin: SeededUser,
    project_id: uuid.UUID,
    *,
    slug: str,
    remote_url: str,
    secret_str: str | None,
    kek: StaticKekProvider,
) -> uuid.UUID:
    """Insert a ProjectRepoBinding directly with optional sealed webhook secret."""
    app = api_env.client._transport.app  # type: ignore[attr-defined] # noqa: SLF001
    binding_id = uuid.uuid4()
    wrapped_secret: bytes | None = None
    dek_kid: str | None = None
    if secret_str is not None:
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


class _StateLike(Protocol):
    kek_provider: object | None
    key_material: object | None


def _disable_test_fallback_and_keys(
    app: object,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Clear app.state KEK/key_material, PYTEST_CURRENT_TEST, and load_key_material."""
    state = cast("_StateLike", getattr(app, "state", app))
    state.kek_provider = None
    state.key_material = None
    monkeypatch.delenv("PYTEST_CURRENT_TEST", raising=False)
    monkeypatch.delenv("KANBAN_MASTER_KEK", raising=False)
    monkeypatch.delenv("KANBAN_AUTH_PEPPER", raising=False)
    # Keep rate-limiter HMAC key available so RateLimitMiddleware passes through
    # to the target routers, which must fail closed 500 KEY_MATERIAL_UNAVAILABLE.
    monkeypatch.setenv("KANBAN_SESSION_HMAC_KEY", base64.b64encode(b"s" * 32).decode("ascii"))
    monkeypatch.delenv("KANBAN_KEYRING_FILE", raising=False)
    monkeypatch.delenv("KB_KEYRING_PATH", raising=False)
    monkeypatch.setattr(
        "kanban.security.keys.load_key_material",
        lambda *_a, **_kw: (_ for _ in ()).throw(KeyMaterialError("no key material")),
    )


# ---------------------------------------------------------------------------
# 1. Authorized Happy-Path Non-Regression (Positive)
# ---------------------------------------------------------------------------


async def test_1a_repo_bindings_happy_path_with_configured_kek(
    api_env: ApiEnv,
    make_user: Callable[..., Awaitable[SeededUser]],
    make_project: Callable[..., Awaitable[uuid.UUID]],
    as_principal: Callable[..., httpx.AsyncClient],
    tmp_path: Path,
) -> None:
    """Repo bindings create/list/refresh/delete succeed with configured app.state.kek_provider."""
    admin = await make_user("sec15_rb_admin", workspace_role="WORKSPACE_ADMIN")
    member = await make_user("sec15_rb_member")
    project_id = await make_project(
        "RB15",
        created_by=admin,
        roles={admin: "PROJECT_ADMIN", member: "VIEWER"},
    )

    app = api_env.client._transport.app  # type: ignore[attr-defined] # noqa: SLF001
    prod_kek = _make_prod_kek()
    app.state.kek_provider = prod_kek
    app.state.mirror_manager = _make_mirror_manager(tmp_path, count=6)
    app.state.git_dns_resolver = lambda _h: ["140.82.121.3"]
    app.state.allowed_git_cidrs = ["10.0.0.0/8"]

    admin_client = as_principal(admin, aal_level=2)
    create_resp = await admin_client.post(
        f"/api/v1/projects/{project_id}/repo-bindings",
        json={
            "slug": "prod-mirror",
            "remote_url": "https://github.com/octocat/Hello-World.git",
            "default_ref": "main",
            "access_mode": "bare_git_tools",
            "credential": "ghp_valid_deploy_token_15",
        },
    )
    assert create_resp.status_code == 201, create_resp.text
    binding_id = uuid.UUID(create_resp.json()["id"])

    # Verify DB sealed credential uses configured prod KEK kid, not fallback
    ctx = RLSContext(principal_id=admin.id, workspace_id=admin.workspace_id)
    async with app.state.session_factory.session(ctx) as session:
        row = (
            await session.execute(
                select(ProjectRepoBinding).where(ProjectRepoBinding.id == binding_id)
            )
        ).scalar_one()
        assert row.credential_dek_kid == _PROD_KEK_KID
        assert row.credential_ciphertext is not None
        w_len = int.from_bytes(row.credential_ciphertext[:2], "big")
        w_dek = row.credential_ciphertext[2 : 2 + w_len]
        s_blob = row.credential_ciphertext[2 + w_len :]
        aad = f"kanban/repo-binding/v1|{binding_id}|{project_id}".encode()
        opened = open_bound(
            SealedSecret(encrypted_secret_blob=s_blob, wrapped_dek=w_dek, dek_kid=_PROD_KEK_KID),
            aad,
            prod_kek,
        )
        assert bytes(opened) == b"ghp_valid_deploy_token_15"

    # List, refresh, and delete succeed
    list_resp = await admin_client.get(f"/api/v1/projects/{project_id}/repo-bindings")
    assert list_resp.status_code == 200
    assert len(list_resp.json()) == 1

    refresh_resp = await admin_client.post(f"/api/v1/repo-bindings/{binding_id}/refresh")
    assert refresh_resp.status_code == 200

    # Non-admin anti-enumeration returns 404
    member_client = as_principal(member, aal_level=2)
    assert (
        await member_client.get(f"/api/v1/projects/{project_id}/repo-bindings")
    ).status_code == 404
    assert (
        await member_client.post(
            f"/api/v1/projects/{project_id}/repo-bindings",
            json={
                "slug": "unauth-slug",
                "remote_url": "https://github.com/octocat/Hello-World.git",
                "access_mode": "ro_vfs_mount",
            },
        )
    ).status_code == 404
    assert (
        await member_client.post(f"/api/v1/repo-bindings/{binding_id}/refresh")
    ).status_code == 404
    assert (await member_client.delete(f"/api/v1/repo-bindings/{binding_id}")).status_code == 404

    # AAL1 admin rejected with 403 AAL2_REQUIRED
    aal1_client = as_principal(admin, aal_level=1)
    aal1_resp = await aal1_client.post(
        f"/api/v1/projects/{project_id}/repo-bindings",
        json={
            "slug": "aal1-slug",
            "remote_url": "https://github.com/octocat/Hello-World.git",
            "access_mode": "ro_vfs_mount",
        },
    )
    assert aal1_resp.status_code == 403
    assert aal1_resp.json()["code"] == "AAL2_REQUIRED"

    # Delete binding succeeds when not in use (including removing existing disk mirror dir)
    admin_client = as_principal(admin, aal_level=2)
    mirror_dir = app.state.mirror_manager.mirror_path(row)
    mirror_dir.mkdir(parents=True, exist_ok=True)
    del_resp = await admin_client.delete(f"/api/v1/repo-bindings/{binding_id}")
    assert del_resp.status_code == 204
    assert not mirror_dir.exists()


async def test_1b_webhooks_scm_happy_path_with_configured_kek(
    api_env: ApiEnv,
    make_user: Callable[..., Awaitable[SeededUser]],
    make_project: Callable[..., Awaitable[uuid.UUID]],
    as_principal: Callable[..., httpx.AsyncClient],
) -> None:
    """Inbound SCM webhooks unseal secrets with configured app.state.kek_provider."""
    admin = await make_user("sec15_scm_admin", workspace_role="WORKSPACE_ADMIN")
    project_id = await make_project("SCM15", created_by=admin)
    client = as_principal(admin, aal_level=2)
    issue_key = await _create_issue(client, "SCM15", "Verify SEC-CNTWEB-015 SCM")

    app = api_env.client._transport.app  # type: ignore[attr-defined] # noqa: SLF001
    prod_kek = _make_prod_kek()
    app.state.kek_provider = prod_kek

    gh_sec = "prod-gh-webhook-secret"
    gl_sec = "prod-gl-webhook-secret"
    fj_sec = "prod-fj-webhook-secret"

    gh_id = await _seed_binding_with_secret(
        api_env,
        admin,
        project_id,
        slug="gh-prod",
        remote_url="https://github.com/org/gh-prod.git",
        secret_str=gh_sec,
        kek=prod_kek,
    )
    gl_id = await _seed_binding_with_secret(
        api_env,
        admin,
        project_id,
        slug="gl-prod",
        remote_url="https://gitlab.com/org/gl-prod.git",
        secret_str=gl_sec,
        kek=prod_kek,
    )
    fj_id = await _seed_binding_with_secret(
        api_env,
        admin,
        project_id,
        slug="fj-prod",
        remote_url="https://forgejo.org/org/fj-prod.git",
        secret_str=fj_sec,
        kek=prod_kek,
    )

    # GitHub PR + commit + branch
    pr_payload = {
        "pull_request": {
            "id": 9001,
            "number": 42,
            "title": f"feat: link {issue_key}",
            "body": f"Closes {issue_key}",
            "state": "open",
            "html_url": "https://github.com/org/gh-prod/pull/42",
            "head": {"ref": f"feat/{issue_key}", "sha": "a" * 40},
        },
        "commits": [{"id": "b" * 40, "message": f"chore: update {issue_key}"}],
        "ref": f"refs/heads/feat/{issue_key}",
        "after": "c" * 40,
        "repository": {
            "clone_url": "https://github.com/org/gh-prod.git",
            "html_url": "https://github.com/org/gh-prod",
        },
    }
    gh_body = json.dumps(pr_payload).encode("utf-8")
    r_gh = await api_env.client.post(
        f"/api/v1/webhooks/git/github?binding_id={gh_id}",
        content=gh_body,
        headers={
            "Content-Type": "application/json",
            "X-GitHub-Delivery": "sec15-gh-1",
            "X-GitHub-Event": "pull_request",
            "X-Hub-Signature-256": _sign_hmac(gh_sec, gh_body, prefix="sha256="),
        },
    )
    assert r_gh.status_code == 200, r_gh.text
    assert r_gh.json()["status"] == "ok"
    assert r_gh.json()["links_created"] == 3

    # Duplicate delivery_id returns duplicate_ignored
    r_gh_dup = await api_env.client.post(
        f"/api/v1/webhooks/git/github?binding_id={gh_id}",
        content=gh_body,
        headers={
            "Content-Type": "application/json",
            "X-GitHub-Delivery": "sec15-gh-1",
            "X-Hub-Signature-256": _sign_hmac(gh_sec, gh_body, prefix="sha256="),
        },
    )
    assert r_gh_dup.status_code == 200
    assert r_gh_dup.json()["status"] == "duplicate_ignored"

    # GitLab commit via repo_url lookup
    gl_body = json.dumps(
        {
            "commits": [{"id": "d" * 40, "message": f"fix {issue_key}"}],
            "repository": {"clone_url": "https://gitlab.com/org/gl-prod.git"},
        }
    ).encode("utf-8")
    r_gl = await api_env.client.post(
        "/api/v1/webhooks/git/gitlab",
        content=gl_body,
        headers={
            "Content-Type": "application/json",
            "X-Gitlab-Event-UUID": "sec15-gl-1",
            "X-Gitlab-Event": "Push Hook",
            "X-Gitlab-Token": gl_sec,
        },
    )
    assert r_gl.status_code == 200, r_gl.text
    assert r_gl.json()["status"] == "ok"

    # Forgejo push
    fj_body = json.dumps({"commits": [{"id": "e" * 40, "message": f"ref {issue_key}"}]}).encode(
        "utf-8"
    )
    r_fj = await api_env.client.post(
        f"/api/v1/webhooks/git/forgejo?binding_id={fj_id}",
        content=fj_body,
        headers={
            "Content-Type": "application/json",
            "X-Forgejo-Delivery": "sec15-fj-1",
            "X-Forgejo-Event": "push",
            "X-Forgejo-Signature": _sign_hmac(fj_sec, fj_body),
        },
    )
    assert r_fj.status_code == 200, r_fj.text
    assert r_fj.json()["status"] == "ok"

    # Verify links exist in DB
    ctx = RLSContext(principal_id=admin.id, workspace_id=admin.workspace_id)
    async with app.state.session_factory.session(ctx) as session:
        links = (await session.execute(select(ObjectLink))).scalars().all()
        assert len(links) >= 3
        assert gh_id != gl_id


async def test_1c_admin_webhooks_happy_path_with_configured_kek(
    api_env: ApiEnv,
    make_user: Callable[..., Awaitable[SeededUser]],
    make_project: Callable[..., Awaitable[uuid.UUID]],
    as_principal: Callable[..., httpx.AsyncClient],
) -> None:
    """Admin outbound webhooks CRUD seals secrets with configured app.state.kek_provider."""
    admin = await make_user("sec15_adm_wh", workspace_role="WORKSPACE_ADMIN")
    project_id = await make_project("AW15", created_by=admin)
    await _enroll_totp(api_env.seed, admin.id)

    app = api_env.client._transport.app  # type: ignore[attr-defined] # noqa: SLF001
    prod_kek = _make_prod_kek()
    app.state.kek_provider = prod_kek
    app.state.git_dns_resolver = lambda _h: ["93.184.216.34"]

    admin_client = as_principal(admin, aal_level=2)

    # Create subscription with explicit secret
    r_create = await admin_client.post(
        "/api/v1/admin/webhooks",
        json={
            "target_url": "https://hooks.example.org/ingest",
            "events": ["issue.created"],
            "project_id": str(project_id),
            "secret": "explicit-signing-secret-15",
            "is_active": True,
        },
    )
    assert r_create.status_code == 201, r_create.text
    sub_id = uuid.UUID(r_create.json()["id"])
    assert r_create.json()["secret"] == "explicit-signing-secret-15"

    # Verify DB sealed secret uses prod KEK kid
    ctx = RLSContext(principal_id=admin.id, workspace_id=admin.workspace_id)
    async with app.state.session_factory.session(ctx) as session:
        sub = (
            await session.execute(
                select(WebhookSubscription).where(WebhookSubscription.id == sub_id)
            )
        ).scalar_one()
        assert sub.secret_dek_kid == _PROD_KEK_KID
        w_len = int.from_bytes(sub.secret_ciphertext[:2], "big")
        w_dek = sub.secret_ciphertext[2 : 2 + w_len]
        s_blob = sub.secret_ciphertext[2 + w_len :]
        aad = f"kanban/webhook-sub/v1|{sub_id}|{admin.workspace_id}".encode()
        opened = open_bound(
            SealedSecret(encrypted_secret_blob=s_blob, wrapped_dek=w_dek, dek_kid=_PROD_KEK_KID),
            aad,
            prod_kek,
        )
        assert bytes(opened) == b"explicit-signing-secret-15"

        # Seed a delivery row to exercise list_deliveries serialization
        session.add(
            WebhookDelivery(
                id=uuid.uuid4(),
                workspace_id=admin.workspace_id,
                subscription_id=sub_id,
                event_id=uuid.uuid4(),
                event_topic="issue.created",
                payload_json={"key": "AW15-1"},
                attempt_count=1,
                status="delivered",
                status_code=200,
            )
        )
        await session.flush()

    # List (unfiltered + project_id filtered), get, patch (including secret rotation), deliveries
    r_list = await admin_client.get("/api/v1/admin/webhooks")
    assert r_list.status_code == 200
    assert any(item["id"] == str(sub_id) for item in r_list.json())

    r_list_proj = await admin_client.get(f"/api/v1/admin/webhooks?project_id={project_id}")
    assert r_list_proj.status_code == 200
    assert len(r_list_proj.json()) == 1

    r_get = await admin_client.get(f"/api/v1/admin/webhooks/{sub_id}")
    assert r_get.status_code == 200
    assert r_get.json()["secret"] is None

    r_patch = await admin_client.patch(
        f"/api/v1/admin/webhooks/{sub_id}",
        json={
            "target_url": "https://hooks.example.org/v2",
            "events": ["issue.*"],
            "project_id": str(project_id),
            "is_active": True,
            "secret": "rotated-signing-secret-15",
        },
    )
    assert r_patch.status_code == 200, r_patch.text
    assert r_patch.json()["secret"] == "rotated-signing-secret-15"

    r_deliv = await admin_client.get(f"/api/v1/admin/webhooks/{sub_id}/deliveries")
    assert r_deliv.status_code == 200
    assert len(r_deliv.json()) == 1

    r_del = await admin_client.delete(f"/api/v1/admin/webhooks/{sub_id}")
    assert r_del.status_code == 204


# ---------------------------------------------------------------------------
# 2. Exploit / Bypass Closure (SEC-CNTWEB-015 Negative Security Invariant)
# ---------------------------------------------------------------------------


def test_2a_shared_helper_fails_closed_outside_pytest_and_does_not_cache_fallback(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """get_kek_provider fails closed 500 KEY_MATERIAL_UNAVAILABLE and never caches b'k'*32."""
    state = SimpleNamespace(kek_provider=None, key_material=None)
    fake_req = cast("Request", SimpleNamespace(app=SimpleNamespace(state=state)))

    # 1. Under PYTEST_CURRENT_TEST without keys: isolated test KEK without caching on app.state
    monkeypatch.setenv("PYTEST_CURRENT_TEST", "test_2a_isolated")
    monkeypatch.setattr(
        "kanban.security.keys.load_key_material",
        lambda *_a, **_kw: (_ for _ in ()).throw(KeyMaterialError("no keys")),
    )
    test_kek = get_kek_provider(fake_req)
    assert isinstance(test_kek, StaticKekProvider)
    assert state.kek_provider is None  # Must NOT pollute app.state with fallback

    # 2. Outside PYTEST_CURRENT_TEST on same app.state: fails closed 500 KEY_MATERIAL_UNAVAILABLE
    _disable_test_fallback_and_keys(fake_req.app, monkeypatch)
    with pytest.raises(ProblemException) as exc_info:
        get_kek_provider(fake_req)
    assert exc_info.value.status == 500
    assert exc_info.value.code == "KEY_MATERIAL_UNAVAILABLE"
    assert state.kek_provider is None


def test_2b_static_source_invariant_no_local_fallback_kek() -> None:
    """Target routers no longer define _get_kek locally or embed hardcoded b'k'*32 fallback."""
    root = Path(__file__).resolve().parents[3]
    targets = [
        root / "kanban" / "api" / "v1" / "repo_bindings.py",
        root / "kanban" / "api" / "v1" / "webhooks_scm.py",
        root / "kanban" / "api" / "v1" / "admin" / "webhooks.py",
    ]
    for path in targets:
        source = path.read_text(encoding="utf-8")
        assert "def _get_kek(" not in source, f"{path} still defines _get_kek locally"
        assert 'b"k" * 32' not in source, f'{path} still embeds b"k" * 32'
        assert "b'k' * 32" not in source, f"{path} still embeds b'k' * 32"
        assert "from kanban.api.v1.kek_deps import get_kek_provider" in source
    # All three aliases point to the centralized helper
    assert repo_bindings._get_kek is kek_deps.get_kek_provider  # noqa: SLF001
    assert webhooks_scm._get_kek is kek_deps.get_kek_provider  # noqa: SLF001
    assert admin_webhooks._get_kek is kek_deps.get_kek_provider  # noqa: SLF001


async def test_2c_all_three_routers_fail_closed_500_when_kek_unset_outside_pytest(  # noqa: PLR0913, PLR0915, PLR0917
    api_env: ApiEnv,
    make_user: Callable[..., Awaitable[SeededUser]],
    make_project: Callable[..., Awaitable[uuid.UUID]],
    as_principal: Callable[..., httpx.AsyncClient],
    monkeypatch: pytest.MonkeyPatch,
    tmp_path: Path,
) -> None:
    """All 3 routers return 500 KEY_MATERIAL_UNAVAILABLE and persist zero state when KEK unset."""
    admin = await make_user("sec15_fail_admin", workspace_role="WORKSPACE_ADMIN")
    project_id = await make_project("FC15", created_by=admin)
    await _enroll_totp(api_env.seed, admin.id)

    app = api_env.client._transport.app  # type: ignore[attr-defined] # noqa: SLF001
    app.state.mirror_manager = _make_mirror_manager(tmp_path, count=2)
    app.state.git_dns_resolver = lambda _h: ["140.82.121.3"]

    # Seed pre-existing repo binding (sealed with b'k'*32) and webhook subscription under prod KEK
    legacy_fallback_kek = StaticKekProvider({"kek-v1": b"k" * 32}, current="kek-v1")
    seeded_binding_id = await _seed_binding_with_secret(
        api_env,
        admin,
        project_id,
        slug="pre-seeded-gh",
        remote_url="https://github.com/org/pre-seeded.git",
        secret_str=_SEEDED_SECRET,
        kek=legacy_fallback_kek,
    )

    app.state.kek_provider = _make_prod_kek()
    admin_client = as_principal(admin, aal_level=2)
    sub_resp = await admin_client.post(
        "/api/v1/admin/webhooks",
        json={
            "target_url": "https://hooks.example.org/existing",
            "events": ["issue.created"],
            "secret": "initial-secret",
        },
    )
    assert sub_resp.status_code == 201
    existing_sub_id = uuid.UUID(sub_resp.json()["id"])

    ctx = RLSContext(principal_id=admin.id, workspace_id=admin.workspace_id)
    async with app.state.session_factory.session(ctx) as session:
        orig_sub = (
            await session.execute(
                select(WebhookSubscription).where(WebhookSubscription.id == existing_sub_id)
            )
        ).scalar_one()
        orig_ct = bytes(orig_sub.secret_ciphertext)

    # Clear kek_provider, key_material, PYTEST_CURRENT_TEST, and load_key_material
    _disable_test_fallback_and_keys(app, monkeypatch)

    # 1a. repo_bindings POST with credential -> 500 KEY_MATERIAL_UNAVAILABLE
    r_rb_create_cred = await admin_client.post(
        f"/api/v1/projects/{project_id}/repo-bindings",
        json={
            "slug": "fail-cred",
            "remote_url": "https://github.com/octocat/Hello-World.git",
            "access_mode": "bare_git_tools",
            "credential": "deploy-secret",
        },
    )
    assert r_rb_create_cred.status_code == 500, r_rb_create_cred.text
    assert r_rb_create_cred.json()["code"] == "KEY_MATERIAL_UNAVAILABLE"
    assert getattr(app.state, "kek_provider", None) is None

    # 1b. repo_bindings POST without credential -> 500 KEY_MATERIAL_UNAVAILABLE
    r_rb_create_nocred = await admin_client.post(
        f"/api/v1/projects/{project_id}/repo-bindings",
        json={
            "slug": "fail-nocred",
            "remote_url": "https://github.com/octocat/Hello-World.git",
            "access_mode": "ro_vfs_mount",
        },
    )
    assert r_rb_create_nocred.status_code == 500, r_rb_create_nocred.text
    assert r_rb_create_nocred.json()["code"] == "KEY_MATERIAL_UNAVAILABLE"
    assert getattr(app.state, "kek_provider", None) is None

    # 1c. repo_bindings POST refresh -> 500 KEY_MATERIAL_UNAVAILABLE
    r_rb_refresh = await admin_client.post(f"/api/v1/repo-bindings/{seeded_binding_id}/refresh")
    assert r_rb_refresh.status_code == 500, r_rb_refresh.text
    assert r_rb_refresh.json()["code"] == "KEY_MATERIAL_UNAVAILABLE"
    assert getattr(app.state, "kek_provider", None) is None

    # 2. webhooks_scm POST even with sig matching legacy b'k'*32 -> 500 KEY_MATERIAL_UNAVAILABLE
    wh_body = json.dumps({"commits": [{"id": "f" * 40, "message": "Fix FC15-1"}]}).encode("utf-8")
    r_scm = await api_env.client.post(
        f"/api/v1/webhooks/git/github?binding_id={seeded_binding_id}",
        content=wh_body,
        headers={
            "Content-Type": "application/json",
            "X-GitHub-Delivery": "sec15-fail-1",
            "X-Hub-Signature-256": _sign_hmac(_SEEDED_SECRET, wh_body, prefix="sha256="),
        },
    )
    assert r_scm.status_code == 500, r_scm.text
    assert r_scm.json()["code"] == "KEY_MATERIAL_UNAVAILABLE"
    assert getattr(app.state, "kek_provider", None) is None

    # 3a. admin/webhooks POST create -> 500 KEY_MATERIAL_UNAVAILABLE
    r_adm_create = await admin_client.post(
        "/api/v1/admin/webhooks",
        json={
            "target_url": "https://hooks.example.org/should-fail",
            "events": ["issue.created"],
            "secret": "should-not-seal",
        },
    )
    assert r_adm_create.status_code == 500, r_adm_create.text
    assert r_adm_create.json()["code"] == "KEY_MATERIAL_UNAVAILABLE"
    assert getattr(app.state, "kek_provider", None) is None

    # 3b. admin/webhooks PATCH secret -> 500 KEY_MATERIAL_UNAVAILABLE
    r_adm_patch = await admin_client.patch(
        f"/api/v1/admin/webhooks/{existing_sub_id}",
        json={"secret": "should-not-rotate"},
    )
    assert r_adm_patch.status_code == 500, r_adm_patch.text
    assert r_adm_patch.json()["code"] == "KEY_MATERIAL_UNAVAILABLE"
    assert getattr(app.state, "kek_provider", None) is None

    # Verify zero partial DB state mutations persisted on fail-closed requests
    async with app.state.session_factory.session(ctx) as session:
        bindings = (
            (
                await session.execute(
                    select(ProjectRepoBinding).where(ProjectRepoBinding.project_id == project_id)
                )
            )
            .scalars()
            .all()
        )
        assert [b.slug for b in bindings] == ["pre-seeded-gh"]

        deliveries = (await session.execute(select(ScmWebhookDelivery))).scalars().all()
        assert deliveries == []

        subs = (await session.execute(select(WebhookSubscription))).scalars().all()
        assert len(subs) == 1
        assert bytes(subs[0].secret_ciphertext) == orig_ct


# ---------------------------------------------------------------------------
# 3. Environment & Mode Compatibility Parity
# ---------------------------------------------------------------------------


async def test_3a_key_material_and_load_key_material_parity_outside_pytest(  # noqa: PLR0913, PLR0917
    api_env: ApiEnv,
    make_user: Callable[..., Awaitable[SeededUser]],
    make_project: Callable[..., Awaitable[uuid.UUID]],
    as_principal: Callable[..., httpx.AsyncClient],
    monkeypatch: pytest.MonkeyPatch,
    tmp_path: Path,
) -> None:
    """All 3 routers operate identically via app.state.key_material or load_key_material()."""
    admin = await make_user("sec15_par_admin", workspace_role="WORKSPACE_ADMIN")
    project_id = await make_project("PAR15", created_by=admin)
    await _enroll_totp(api_env.seed, admin.id)

    app = api_env.client._transport.app  # type: ignore[attr-defined] # noqa: SLF001
    app.state.mirror_manager = _make_mirror_manager(tmp_path, count=4)
    app.state.git_dns_resolver = lambda _h: ["140.82.121.3"]

    # Mode A: app.state.key_material set, kek_provider None, PYTEST_CURRENT_TEST deleted
    monkeypatch.delenv("PYTEST_CURRENT_TEST", raising=False)
    km = _make_key_material()
    app.state.kek_provider = None
    app.state.key_material = km

    admin_client = as_principal(admin, aal_level=2)
    r_rb = await admin_client.post(
        f"/api/v1/projects/{project_id}/repo-bindings",
        json={
            "slug": "km-binding",
            "remote_url": "https://github.com/octocat/Hello-World.git",
            "access_mode": "bare_git_tools",
            "credential": "km-token-15",
        },
    )
    assert r_rb.status_code == 201, r_rb.text
    assert isinstance(app.state.kek_provider, StaticKekProvider)
    assert app.state.kek_provider.current_kid() == _ALT_KEK_KID

    # Mode B: both kek_provider and key_material None, load_key_material() configured via env
    app.state.kek_provider = None
    app.state.key_material = None
    monkeypatch.setenv("KANBAN_MASTER_KEK", _b64url(_ALT_KEK_BYTES))
    monkeypatch.setenv("KANBAN_AUTH_PEPPER", _b64url(b"a" * 32))
    monkeypatch.setenv("KANBAN_SESSION_HMAC_KEY", _b64url(_TEST_CSRF_HMAC))
    monkeypatch.setenv("KANBAN_MASTER_KEK_KID", _ALT_KEK_KID)

    issue_key = await _create_issue(admin_client, "PAR15", "Env key material parity")
    alt_kek = StaticKekProvider({_ALT_KEK_KID: _ALT_KEK_BYTES}, current=_ALT_KEK_KID)
    binding_id = await _seed_binding_with_secret(
        api_env,
        admin,
        project_id,
        slug="env-gh",
        remote_url="https://github.com/org/env-gh.git",
        secret_str=_ENV_SECRET,
        kek=alt_kek,
    )

    body = json.dumps({"commits": [{"id": "1" * 40, "message": f"Fix {issue_key}"}]}).encode(
        "utf-8"
    )
    r_wh = await api_env.client.post(
        f"/api/v1/webhooks/git/gitea?binding_id={binding_id}",
        content=body,
        headers={
            "Content-Type": "application/json",
            "X-Gitea-Delivery": "env-gitea-1",
            "X-Gitea-Signature": _sign_hmac(_ENV_SECRET, body),
        },
    )
    assert r_wh.status_code == 401  # Cross-provider gitea rejected against github binding

    r_gh = await api_env.client.post(
        f"/api/v1/webhooks/git/github?binding_id={binding_id}",
        content=body,
        headers={
            "Content-Type": "application/json",
            "X-GitHub-Delivery": "env-gh-1",
            "X-Hub-Signature-256": _sign_hmac(_ENV_SECRET, body, prefix="sha256="),
        },
    )
    assert r_gh.status_code == 200, r_gh.text
    assert r_gh.json()["status"] == "ok"
    assert isinstance(app.state.kek_provider, StaticKekProvider)

    # Admin webhook subscription creation resolves via cached/env key material too
    r_adm = await admin_client.post(
        "/api/v1/admin/webhooks",
        json={
            "target_url": "https://hooks.example.org/env-mode",
            "events": ["issue.created"],
        },
    )
    assert r_adm.status_code == 201, r_adm.text


async def test_3b_repo_bindings_error_and_edge_parity(
    api_env: ApiEnv,
    make_user: Callable[..., Awaitable[SeededUser]],
    make_project: Callable[..., Awaitable[uuid.UUID]],
    as_principal: Callable[..., httpx.AsyncClient],
    tmp_path: Path,
) -> None:
    """Exercise repo_bindings schema validators, mirror error, 404, and 409 in-use branches."""
    admin = await make_user("sec15_edge_rb", workspace_role="WORKSPACE_ADMIN")
    project_id = await make_project("EDRB15", created_by=admin)

    app = api_env.client._transport.app  # type: ignore[attr-defined] # noqa: SLF001
    app.state.kek_provider = _make_prod_kek()
    app.state.git_dns_resolver = lambda _h: ["140.82.121.3"]
    failing_runner = FakeGitCommandRunner(
        responses=[GitResult(1, "", "network unreachable"), GitResult(1, "", "fetch failed")]
    )
    app.state.mirror_manager = MirrorManager(
        base_dir=tmp_path / "fail-mirrors",
        policy=MirrorPolicy(allow_file_protocol=False),
        runner=failing_runner,
    )

    admin_client = as_principal(admin, aal_level=2)

    with pytest.raises(ValueError, match="Invalid slug"):
        repo_bindings.RepoBindingCreateRequest(
            slug="-bad",
            remote_url="https://github.com/org/repo.git",
            access_mode="ro_vfs_mount",
        )
    with pytest.raises(ValueError, match="Invalid default_ref"):
        repo_bindings.RepoBindingCreateRequest(
            slug="good-slug",
            remote_url="https://github.com/org/repo.git",
            default_ref="a/../b",
            access_mode="ro_vfs_mount",
        )
    with pytest.raises(ValueError, match=r"newline|control|credential"):
        repo_bindings.RepoBindingCreateRequest(
            slug="good-slug",
            remote_url="https://github.com/org/repo.git",
            access_mode="bare_git_tools",
            credential="bad\ntoken",
        )

    r_create = await admin_client.post(
        f"/api/v1/projects/{project_id}/repo-bindings",
        json={
            "slug": "mirror-err",
            "remote_url": "https://github.com/org/repo.git",
            "access_mode": "ro_vfs_mount",
        },
    )
    assert r_create.status_code == 201
    rb_id = r_create.json()["id"]

    r_dup = await admin_client.post(
        f"/api/v1/projects/{project_id}/repo-bindings",
        json={
            "slug": "mirror-err",
            "remote_url": "https://github.com/org/repo.git",
            "access_mode": "ro_vfs_mount",
        },
    )
    assert r_dup.status_code == 409
    assert r_dup.json()["code"] == "SLUG_ALREADY_EXISTS"

    r_ref = await admin_client.post(f"/api/v1/repo-bindings/{rb_id}/refresh")
    assert r_ref.status_code == 200

    missing = uuid.uuid4()
    assert (await admin_client.post(f"/api/v1/repo-bindings/{missing}/refresh")).status_code == 404
    assert (await admin_client.delete(f"/api/v1/repo-bindings/{missing}")).status_code == 404

    state_id = (
        await api_env.seed.execute(
            text("SELECT id FROM workflow_states WHERE project_id = :pid LIMIT 1"),
            {"pid": project_id},
        )
    ).scalar_one()
    agent_id = uuid.uuid4()
    await api_env.seed.execute(
        text(
            "INSERT INTO agent_definitions ("
            "  id, workspace_id, principal_id, slug, display_name, "
            "  harness_kind, provider_kind, model_id, repo_access_mode"
            ") VALUES ("
            "  :id, :ws, :pid, 'ag15', 'Ag15', 'in_app_sdk', 'openai', 'gpt-4o', 'ro_vfs_mount'"
            ")"
        ),
        {"id": agent_id, "ws": admin.workspace_id, "pid": admin.id},
    )
    await api_env.seed.execute(
        text(
            "INSERT INTO workflow_transition_hooks ("
            "  workspace_id, project_id, name, to_state_id, hook_kind, "
            "  sort_rank, agent_definition_id, is_enabled, manifest_sha256"
            ") VALUES (:ws, :pid, 'h15', :stid, 'agent_interceptor', '10', :aid, TRUE, :sha)"
        ),
        {
            "ws": admin.workspace_id,
            "pid": project_id,
            "stid": state_id,
            "aid": agent_id,
            "sha": b"\x22" * 32,
        },
    )
    await api_env.seed.commit()
    r_in_use = await admin_client.delete(f"/api/v1/repo-bindings/{rb_id}")
    assert r_in_use.status_code == 409
    assert r_in_use.json()["code"] == "REPO_BINDING_IN_USE"


async def test_3c_admin_webhook_error_parity(
    api_env: ApiEnv,
    make_user: Callable[..., Awaitable[SeededUser]],
    as_principal: Callable[..., httpx.AsyncClient],
) -> None:
    """Exercise admin/webhooks validation, SSRF, air-gap, and 404 paths."""
    admin = await make_user("sec15_edge_admwh", workspace_role="WORKSPACE_ADMIN")
    await _enroll_totp(api_env.seed, admin.id)

    app = api_env.client._transport.app  # type: ignore[attr-defined] # noqa: SLF001
    app.state.kek_provider = _make_prod_kek()
    app.state.git_dns_resolver = lambda h: ["127.0.0.1"] if "internal" in h else ["140.82.121.3"]
    admin_client = as_principal(admin, aal_level=2)

    for bad_url in ("ftp://bad/hook", "https://bad:99999/hook", "https://bad:abc/hook"):
        r_bad = await admin_client.post(
            "/api/v1/admin/webhooks",
            json={"target_url": bad_url, "events": ["*"]},
        )
        assert r_bad.status_code == 400
        assert r_bad.json()["code"] == "INVALID_TARGET_URL"

    r_ssrf = await admin_client.post(
        "/api/v1/admin/webhooks",
        json={"target_url": "https://internal.corp/hook", "events": ["*"]},
    )
    assert r_ssrf.status_code == 400
    assert r_ssrf.json()["code"] == "SSRF_TARGET_BLOCKED"

    missing = uuid.uuid4()
    assert (await admin_client.get(f"/api/v1/admin/webhooks/{missing}")).status_code == 404
    assert (
        await admin_client.patch(f"/api/v1/admin/webhooks/{missing}", json={"is_active": False})
    ).status_code == 404
    assert (await admin_client.delete(f"/api/v1/admin/webhooks/{missing}")).status_code == 404
    assert (
        await admin_client.get(f"/api/v1/admin/webhooks/{missing}/deliveries")
    ).status_code == 404

    ctx = RLSContext(principal_id=admin.id, workspace_id=admin.workspace_id)
    async with app.state.session_factory.session(ctx) as s:
        ws = await s.get(WorkspaceSettings, admin.workspace_id)
        if ws is None:
            s.add(WorkspaceSettings(workspace_id=admin.workspace_id, air_gap_mode=True))
        else:
            ws.air_gap_mode = True
        await s.commit()

    r_ag = await admin_client.post(
        "/api/v1/admin/webhooks",
        json={"target_url": "https://hooks.example.org/ag", "events": ["*"]},
    )
    assert r_ag.status_code == 400
    assert r_ag.json()["code"] == "AIR_GAP_RESTRICTION"


async def test_3d_default_mirror_parity(  # noqa: PLR0913, PLR0917
    api_env: ApiEnv,
    make_user: Callable[..., Awaitable[SeededUser]],
    make_project: Callable[..., Awaitable[uuid.UUID]],
    as_principal: Callable[..., httpx.AsyncClient],
    monkeypatch: pytest.MonkeyPatch,
    tmp_path: Path,
) -> None:
    """Exercise repo_bindings default MirrorManager paths when mirror_manager is None."""
    admin = await make_user("sec15_edge_mm", workspace_role="WORKSPACE_ADMIN")
    project_id = await make_project("EDMM15", created_by=admin)
    app = api_env.client._transport.app  # type: ignore[attr-defined] # noqa: SLF001
    app.state.kek_provider = _make_prod_kek()
    app.state.git_dns_resolver = lambda _h: ["140.82.121.3"]
    admin_client = as_principal(admin, aal_level=2)

    app.state.mirror_manager = None

    async def _noop_clone(
        self: MirrorManager,
        binding: ProjectRepoBinding,
        **_kwargs: object,
    ) -> None:
        del self, binding

    monkeypatch.setattr(MirrorManager, "clone_or_fetch", _noop_clone)
    monkeypatch.setattr(
        MirrorManager,
        "mirror_path",
        lambda _self, b: tmp_path / str(b.id),
    )
    r_rb = await admin_client.post(
        f"/api/v1/projects/{project_id}/repo-bindings",
        json={
            "slug": "default-mm",
            "remote_url": "https://github.com/org/default-mm.git",
            "access_mode": "ro_vfs_mount",
        },
    )
    assert r_rb.status_code == 201
    rb_id = r_rb.json()["id"]
    assert (await admin_client.post(f"/api/v1/repo-bindings/{rb_id}/refresh")).status_code == 200
    assert (await admin_client.delete(f"/api/v1/repo-bindings/{rb_id}")).status_code == 204


async def test_3e_scm_webhook_error_and_sig_parity(
    api_env: ApiEnv,
    make_user: Callable[..., Awaitable[SeededUser]],
    make_project: Callable[..., Awaitable[uuid.UUID]],
) -> None:
    """Exercise webhooks_scm JSON, provider, binding lookup, and signature rejection paths."""
    admin = await make_user("sec15_edge_scm", workspace_role="WORKSPACE_ADMIN")
    project_id = await make_project("EDSC15", created_by=admin)
    app = api_env.client._transport.app  # type: ignore[attr-defined] # noqa: SLF001
    app.state.kek_provider = _make_prod_kek()

    r_unsup = await api_env.client.post("/api/v1/webhooks/git/bitbucket", content=b"{}")
    assert r_unsup.status_code == 400
    assert r_unsup.json()["code"] == "UNSUPPORTED_PROVIDER"

    async def _bad_json_stream() -> AsyncIterator[bytes]:
        yield b"{bad"

    req_bad = cast("Request", SimpleNamespace(headers={}, stream=_bad_json_stream, app=app))
    with pytest.raises(ProblemException) as exc_bad_json:
        await webhooks_scm.receive_scm_webhook("github", req_bad)
    assert exc_bad_json.value.status == 400
    assert exc_bad_json.value.code == "INVALID_JSON"

    async def _list_json_stream() -> AsyncIterator[bytes]:
        yield b"[]"

    req_list = cast("Request", SimpleNamespace(headers={}, stream=_list_json_stream, app=app))
    with pytest.raises(ProblemException) as exc_list_json:
        await webhooks_scm.receive_scm_webhook("github", req_list)
    assert exc_list_json.value.status == 400
    assert exc_list_json.value.code == "INVALID_JSON"

    no_sec_id = await _seed_binding_with_secret(
        api_env,
        admin,
        project_id,
        slug="no-sec-gh",
        remote_url="https://github.com/org/no-sec.git",
        secret_str=None,
        kek=_make_prod_kek(),
    )
    r_nosec = await api_env.client.post(
        f"/api/v1/webhooks/git/github?binding_id={no_sec_id}",
        content=b"{}",
    )
    assert r_nosec.status_code == 401
    assert r_nosec.json()["code"] == "INVALID_SIGNATURE"

    r_bad_bid = await api_env.client.post(
        "/api/v1/webhooks/git/github?binding_id=not-a-uuid&repo_url=https://github.com/nope/r.git",
        content=b"{}",
    )
    assert r_bad_bid.status_code == 401

    gh_id = await _seed_binding_with_secret(
        api_env,
        admin,
        project_id,
        slug="sig-gh",
        remote_url="https://github.com/org/sig-gh.git",
        secret_str=_ENV_SECRET,
        kek=_make_prod_kek(),
    )
    gl_id = await _seed_binding_with_secret(
        api_env,
        admin,
        project_id,
        slug="sig-gl",
        remote_url="https://gitlab.com/org/sig-gl.git",
        secret_str=_ENV_SECRET,
        kek=_make_prod_kek(),
    )
    assert (
        await api_env.client.post(f"/api/v1/webhooks/git/github?binding_id={gh_id}", content=b"{}")
    ).status_code == 401
    assert (
        await api_env.client.post(
            f"/api/v1/webhooks/git/github?binding_id={gh_id}",
            content=b"{}",
            headers={"X-Hub-Signature-256": "sha256=bad"},
        )
    ).status_code == 401
    assert (
        await api_env.client.post(
            f"/api/v1/webhooks/git/gitlab?binding_id={gl_id}",
            content=b"{}",
            headers={"X-Gitlab-Token": "   "},
        )
    ).status_code == 401
    assert (
        await api_env.client.post(
            f"/api/v1/webhooks/git/gitlab?binding_id={gl_id}",
            content=b"{}",
            headers={"X-Gitlab-Token": "wrong-token"},
        )
    ).status_code == 401
    with pytest.raises(ProblemException) as exc_sig_unk:
        webhooks_scm._verify_signature(  # noqa: SLF001
            "unknown",
            cast("Request", SimpleNamespace(headers={})),
            b"{}",
            b"secret",
        )
    assert exc_sig_unk.value.status == 401
    with pytest.raises(ProblemException) as exc_sig_ws:
        webhooks_scm._verify_signature(  # noqa: SLF001
            "github",
            cast("Request", SimpleNamespace(headers={})),
            b"{}",
            b"   ",
        )
    assert exc_sig_ws.value.status == 401


# ---------------------------------------------------------------------------
# 4. Resource, Concurrency & Boundary Limits
# ---------------------------------------------------------------------------


async def test_4a_concurrent_fail_closed_and_key_material_resolution(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Concurrent get_kek_provider calls fail closed and never race-cache fallback."""
    state = SimpleNamespace(kek_provider=None, key_material=None)
    fake_req = cast("Request", SimpleNamespace(app=SimpleNamespace(state=state)))
    _disable_test_fallback_and_keys(fake_req.app, monkeypatch)

    async def _invoke_fail() -> str:
        try:
            get_kek_provider(fake_req)
        except ProblemException as exc:
            return f"{exc.status}:{exc.code}"
        return "unexpected"

    results = await asyncio.gather(*[_invoke_fail() for _ in range(16)])
    assert results == ["500:KEY_MATERIAL_UNAVAILABLE"] * 16
    assert state.kek_provider is None

    # Concurrent resolution with key_material succeeds deterministically
    km = _make_key_material()
    state.key_material = km

    async def _invoke_ok() -> str:
        return get_kek_provider(fake_req).current_kid()

    ok_kids = await asyncio.gather(*[_invoke_ok() for _ in range(16)])
    assert ok_kids == [_ALT_KEK_KID] * 16
    assert isinstance(state.kek_provider, StaticKekProvider)


async def test_4b_webhooks_scm_stream_and_session_boundaries(api_env: ApiEnv) -> None:
    """Exercise webhooks_scm streaming and missing session_factory fail-closed boundaries."""
    app = api_env.client._transport.app  # type: ignore[attr-defined] # noqa: SLF001
    app.state.kek_provider = _make_prod_kek()

    async def _oversized_stream() -> AsyncIterator[bytes]:
        yield b"x" * (webhooks_scm.MAX_PAYLOAD_BYTES + 1)

    req_over = cast(
        "Request",
        SimpleNamespace(headers={}, stream=_oversized_stream, app=app),
    )
    with pytest.raises(ProblemException) as exc_over:
        await webhooks_scm._read_bounded_body(req_over)  # noqa: SLF001
    assert exc_over.value.status == 413
    assert exc_over.value.code == "PAYLOAD_TOO_LARGE"

    req_cl = cast(
        "Request",
        SimpleNamespace(
            headers={"content-length": str(webhooks_scm.MAX_PAYLOAD_BYTES + 1)},
            app=app,
        ),
    )
    with pytest.raises(ProblemException) as exc_cl:
        await webhooks_scm._read_bounded_body(req_cl)  # noqa: SLF001
    assert exc_cl.value.status == 413

    orig_sf = app.state.session_factory
    app.state.session_factory = None
    try:
        with pytest.raises(RuntimeError, match="RLSSessionFactory not configured"):
            await api_env.client.post("/api/v1/webhooks/git/github", content=b"{}")
    finally:
        app.state.session_factory = orig_sf


async def test_4c_webhooks_scm_unseal_and_helper_boundaries(api_env: ApiEnv) -> None:
    """Exercise webhooks_scm helper parsing and envelope unseal boundaries."""
    app = api_env.client._transport.app  # type: ignore[attr-defined] # noqa: SLF001
    app.state.kek_provider = _make_prod_kek()

    # Also cover invalid content-length header tolerance
    async def _valid_stream() -> AsyncIterator[bytes]:
        yield b"{}"

    req_bad_cl = cast(
        "Request",
        SimpleNamespace(headers={"content-length": "not-an-int"}, stream=_valid_stream, app=app),
    )
    assert await webhooks_scm._read_bounded_body(req_bad_cl) == b"{}"  # noqa: SLF001

    req_fb = cast("Request", SimpleNamespace(headers={"x-delivery-id": "fb-1"}))
    assert webhooks_scm._extract_delivery_id("github", req_fb, b"{}") == "fb-1"  # noqa: SLF001
    req_empty = cast("Request", SimpleNamespace(headers={}))
    assert len(webhooks_scm._extract_delivery_id("unknown", req_empty, b"{}")) == 32  # noqa: SLF001
    assert webhooks_scm._extract_event_type("unknown", req_empty) == "unknown"  # noqa: SLF001
    assert webhooks_scm._extract_issue_keys("", "AA-1", "AA-2", limit=1) == ["AA-1"]  # noqa: SLF001
    assert webhooks_scm._sanitize_artifact_url("https://github.com/a\x01b") == ""  # noqa: SLF001

    assert webhooks_scm._extract_remote_host("git@github.com:org/repo.git") == "github.com"  # noqa: SLF001
    assert webhooks_scm._extract_remote_host("   ") == ""  # noqa: SLF001
    assert webhooks_scm._extract_remote_host("plain-slug") == ""  # noqa: SLF001
    assert webhooks_scm._resolve_binding_provider({"provider": "gitea"}) == "forgejo"  # noqa: SLF001
    assert webhooks_scm._resolve_binding_provider({"slug": "my-gitlab-mirror"}) == "gitlab"  # noqa: SLF001
    assert webhooks_scm._resolve_binding_provider({"slug": "opaque"}) is None  # noqa: SLF001
    assert webhooks_scm._sanitize_artifact_url("javascript:alert(1)") == ""  # noqa: SLF001
    assert webhooks_scm._sanitize_artifact_url("http://insecure.example/1") == ""  # noqa: SLF001
    assert webhooks_scm._sanitize_artifact_url("https://github.com/a\nb") == ""  # noqa: SLF001
    assert webhooks_scm._sanitize_artifact_url(42) == ""  # noqa: SLF001
    assert webhooks_scm._bounded_optional_str("  abc  ", 2) == "ab"  # noqa: SLF001
    assert webhooks_scm._bounded_optional_str(123, 5) is None  # noqa: SLF001
    assert webhooks_scm._extract_non_empty_id({"id": 99}, "id", allow_int=True) == "99"  # noqa: SLF001
    assert webhooks_scm._extract_non_empty_id({"id": "  "}, "id") == ""  # noqa: SLF001

    with pytest.raises(ProblemException) as exc_norm:
        webhooks_scm._normalize_artifact_title("bad \ud800 title", "fallback")  # noqa: SLF001
    assert exc_norm.value.status == 422

    req_prod = cast("Request", SimpleNamespace(app=app))
    bad_rows = [
        {
            "id": uuid.uuid4(),
            "project_id": uuid.uuid4(),
            "wrapped_webhook_secret": b"a",
            "webhook_secret_dek_kid": _PROD_KEK_KID,
        },
        {
            "id": uuid.uuid4(),
            "project_id": uuid.uuid4(),
            "wrapped_webhook_secret": b"\x00\x50short",
            "webhook_secret_dek_kid": _PROD_KEK_KID,
        },
        {
            "id": uuid.uuid4(),
            "project_id": uuid.uuid4(),
            "wrapped_webhook_secret": b"\x00\x02ab" + b"\x00" * 20,
            "webhook_secret_dek_kid": _PROD_KEK_KID,
        },
    ]
    for bad_row in bad_rows:
        with pytest.raises(ProblemException) as exc_u:
            webhooks_scm._unseal_webhook_secret(bad_row, req_prod)  # noqa: SLF001
        assert exc_u.value.status == 500
        assert exc_u.value.code == "WEBHOOK_SECRET_UNSEAL_FAILED"

    b_id = uuid.uuid4()
    p_id = uuid.uuid4()
    aad = f"kanban/repo-binding/v1|{b_id}|{p_id}".encode()
    sealed_ws = seal_bound(b"   ", aad, _make_prod_kek())
    ws_blob = (
        len(sealed_ws.wrapped_dek).to_bytes(2, "big")
        + sealed_ws.wrapped_dek
        + sealed_ws.encrypted_secret_blob
    )
    with pytest.raises(ProblemException) as exc_ws:
        webhooks_scm._unseal_webhook_secret(  # noqa: SLF001
            {
                "id": b_id,
                "project_id": p_id,
                "wrapped_webhook_secret": ws_blob,
                "webhook_secret_dek_kid": sealed_ws.dek_kid,
            },
            req_prod,
        )
    assert exc_ws.value.status == 401
    assert exc_ws.value.code == "INVALID_SIGNATURE"


async def test_4d_webhooks_scm_dedup_and_artifact_boundaries(
    api_env: ApiEnv,
    make_user: Callable[..., Awaitable[SeededUser]],
    make_project: Callable[..., Awaitable[uuid.UUID]],
    as_principal: Callable[..., httpx.AsyncClient],
) -> None:
    """Empty external_id raises 422 INVALID_ARTIFACT and sha256 replay is deduplicated."""
    app = api_env.client._transport.app  # type: ignore[attr-defined] # noqa: SLF001
    app.state.kek_provider = _make_prod_kek()
    admin = await make_user("sec15_b_admin", workspace_role="WORKSPACE_ADMIN")
    proj_id = await make_project("BND15", created_by=admin)
    client = as_principal(admin, aal_level=2)
    issue_key = await _create_issue(client, "BND15", "Boundary issue")

    bind_id = await _seed_binding_with_secret(
        api_env,
        admin,
        proj_id,
        slug="bnd-gh",
        remote_url="https://github.com/org/bnd-gh.git",
        secret_str=_BND_SECRET,
        kek=_make_prod_kek(),
    )
    payload_bytes = json.dumps(
        {"commits": [{"id": "7" * 40, "message": f"Do {issue_key}"}]}
    ).encode("utf-8")
    headers_1 = {
        "Content-Type": "application/json",
        "X-GitHub-Delivery": "bnd-del-1",
        "X-Hub-Signature-256": _sign_hmac(_BND_SECRET, payload_bytes, prefix="sha256="),
    }
    r1 = await api_env.client.post(
        f"/api/v1/webhooks/git/github?binding_id={bind_id}",
        content=payload_bytes,
        headers=headers_1,
    )
    assert r1.status_code == 200
    assert r1.json()["status"] == "ok"

    headers_2 = {
        "Content-Type": "application/json",
        "X-GitHub-Delivery": "bnd-del-mutated",
        "X-Hub-Signature-256": _sign_hmac(_BND_SECRET, payload_bytes, prefix="sha256="),
    }
    r2 = await api_env.client.post(
        f"/api/v1/webhooks/git/github?binding_id={bind_id}",
        content=payload_bytes,
        headers=headers_2,
    )
    assert r2.status_code == 200
    assert r2.json()["status"] == "duplicate_ignored"

    # Empty artifacts & unmatched keys return 0 links
    empty_bytes = json.dumps({"commits": []}).encode("utf-8")
    r_empty = await api_env.client.post(
        f"/api/v1/webhooks/git/github?binding_id={bind_id}",
        content=empty_bytes,
        headers={
            "Content-Type": "application/json",
            "X-GitHub-Delivery": "bnd-empty-1",
            "X-Hub-Signature-256": _sign_hmac(_BND_SECRET, empty_bytes, prefix="sha256="),
        },
    )
    assert r_empty.status_code == 200
    assert r_empty.json()["links_created"] == 0

    unmatched_bytes = json.dumps(
        {"commits": [{"id": "9" * 40, "message": "Ref OTHER-999"}]}
    ).encode("utf-8")
    r_unmatched = await api_env.client.post(
        f"/api/v1/webhooks/git/github?binding_id={bind_id}",
        content=unmatched_bytes,
        headers={
            "Content-Type": "application/json",
            "X-GitHub-Delivery": "bnd-unmatched-1",
            "X-Hub-Signature-256": _sign_hmac(_BND_SECRET, unmatched_bytes, prefix="sha256="),
        },
    )
    assert r_unmatched.status_code == 200
    assert r_unmatched.json()["links_created"] == 0

    # Same commit external_id with new message & new delivery_id updates existing scm_artifact
    updated_bytes = json.dumps(
        {"commits": [{"id": "7" * 40, "message": f"Update {issue_key}"}]}
    ).encode("utf-8")
    r_upd = await api_env.client.post(
        f"/api/v1/webhooks/git/github?binding_id={bind_id}",
        content=updated_bytes,
        headers={
            "Content-Type": "application/json",
            "X-GitHub-Delivery": "bnd-del-upd",
            "X-Hub-Signature-256": _sign_hmac(_BND_SECRET, updated_bytes, prefix="sha256="),
        },
    )
    assert r_upd.status_code == 200

    # Different payload with already-used delivery_id -> duplicate_ignored via ON CONFLICT
    diff_bytes = json.dumps(
        {"commits": [{"id": "8" * 40, "message": f"Other {issue_key}"}]}
    ).encode("utf-8")
    r_del_dup = await api_env.client.post(
        f"/api/v1/webhooks/git/github?binding_id={bind_id}",
        content=diff_bytes,
        headers={
            "Content-Type": "application/json",
            "X-GitHub-Delivery": "bnd-del-1",
            "X-Hub-Signature-256": _sign_hmac(_BND_SECRET, diff_bytes, prefix="sha256="),
        },
    )
    assert r_del_dup.status_code == 200
    assert r_del_dup.json()["status"] == "duplicate_ignored"

    ctx = RLSContext(principal_id=admin.id, workspace_id=admin.workspace_id)
    async with app.state.session_factory.session(ctx) as session:
        proc_ctx = webhooks_scm._WebhookProcessingContext(  # noqa: SLF001
            workspace_id=admin.workspace_id,
            project_id=proj_id,
            binding_id=bind_id,
            creator_id=admin.id,
        )
        # skip_lookup=False hits existing scm_artifact UPDATE branch
        art_id, _ = await webhooks_scm._upsert_scm_artifact(  # noqa: SLF001
            session,
            proc_ctx,
            {
                "kind": "commit",
                "external_id": "7" * 40,
                "title": "Direct upsert",
                "url": "",
                "state": "committed",
                "head_sha": "7" * 40,
                "metadata": {},
            },
        )
        assert isinstance(art_id, uuid.UUID)
        with pytest.raises(ProblemException) as exc_art:
            await webhooks_scm._upsert_scm_artifact(  # noqa: SLF001
                session,
                proc_ctx,
                {"kind": "commit", "external_id": "  ", "metadata": {}},
            )
        assert exc_art.value.status == 422
        assert exc_art.value.code == "INVALID_ARTIFACT"
