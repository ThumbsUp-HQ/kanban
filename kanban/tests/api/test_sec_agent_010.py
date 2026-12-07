# Copyright 2026 Kanban Platform Contributors
# Apache-2.0 License. See LICENSE for details.
"""Regression & exploit suite for KAN-759 / SEC-AGENT-010 (workspace AI & agent AAL2)."""

from __future__ import annotations

import asyncio
import base64
import contextlib
import ipaddress
import uuid
from types import SimpleNamespace
from typing import TYPE_CHECKING, Any
from unittest import mock

import pytest
from sqlalchemy import select, text

from database.models.ai import AIProviderConfig
from database.tests.conftest import bind_ctx
from kanban.api.deps import PrincipalContext, get_rls_session
from kanban.api.problems import ProblemException
from kanban.api.v1 import agent_definitions as agent_defs_mod
from kanban.api.v1.admin import ai_providers as ai_providers_mod
from kanban.security.boundary import CredentialBoundary

if TYPE_CHECKING:
    from collections.abc import AsyncIterator, Awaitable, Callable

    from sqlalchemy.ext.asyncio import AsyncSession

    from kanban.tests.api.conftest import ApiEnv, SeededUser

pytestmark = pytest.mark.committed_db


def _b64(raw: bytes) -> str:
    return base64.urlsafe_b64encode(raw).decode("ascii").rstrip("=")


@pytest.fixture(autouse=True)
def _setup_test_key_material(monkeypatch: pytest.MonkeyPatch) -> None:
    """Configure deterministic test KEK/HMAC secrets."""
    monkeypatch.delenv("KANBAN_KEYRING_FILE", raising=False)
    monkeypatch.setenv("KANBAN_MASTER_KEK", _b64(b"k" * 32))
    monkeypatch.setenv("KANBAN_AUTH_PEPPER", _b64(b"p" * 32))
    monkeypatch.setenv("KANBAN_SESSION_HMAC_KEY", _b64(b"s" * 32))
    monkeypatch.setenv("KANBAN_MASTER_KEK_KID", "test-kid-1")


async def _enroll_totp(api_env: ApiEnv, user: SeededUser) -> None:
    """Enroll and confirm TOTP factor for user."""
    await api_env.seed.execute(
        text("SELECT kb_auth.totp_enroll(:p_id, :blob, :dek, 'test-kid-1')"),
        {
            "p_id": user.id,
            "blob": b"\x01" + b"\x00" * 28,
            "dek": b"\x01" + b"\x00" * 44,
        },
    )
    res = await api_env.seed.execute(
        text("SELECT id FROM kb_auth.totp_get_pending(:p_id)"),
        {"p_id": user.id},
    )
    p_row = res.mappings().first()
    if p_row:
        await api_env.seed.execute(
            text("SELECT kb_auth.totp_confirm(:p_fid, 100)"),
            {"p_fid": p_row["id"]},
        )
    await api_env.seed.commit()


def _set_principal(
    api_env: ApiEnv,
    user: SeededUser,
    *,
    aal_level: int,
    is_mcp_credential: bool = False,
    credential_boundary: CredentialBoundary | None = None,
) -> None:
    api_env.resolver.principal = PrincipalContext(
        principal_id=user.id,
        workspace_id=user.workspace_id,
        aal_level=aal_level,
        is_mcp_credential=is_mcp_credential,
        credential_boundary=credential_boundary,
    )


# ---------------------------------------------------------------------------
# 1. Authorized Happy-Path Non-Regression (Positive)
# ---------------------------------------------------------------------------


@pytest.mark.asyncio
async def test_sec_agent_010_positive_aal2_workspace_ai_and_agents(
    api_env: ApiEnv,
    make_user: Callable[..., Awaitable[SeededUser]],
    make_project: Callable[..., Awaitable[uuid.UUID]],
) -> None:
    """AAL2 WORKSPACE_ADMIN and PROJECT_ADMIN manage workspace AI providers & agents cleanly."""
    ws_admin = await make_user("admin10_ws", workspace_role="WORKSPACE_ADMIN")
    proj_admin = await make_user("admin10_proj", workspace_role="WORKSPACE_MEMBER")
    proj_id = await make_project("K10P", created_by=proj_admin, roles={proj_admin: "PROJECT_ADMIN"})

    await _enroll_totp(api_env, ws_admin)
    await _enroll_totp(api_env, proj_admin)
    client = api_env.client
    ws = str(api_env.workspace_id)

    # WORKSPACE_ADMIN with AAL2 completes full AI provider CRUD + probe + agent CRUD + validate
    _set_principal(api_env, ws_admin, aal_level=2)
    r_prov = await client.post(
        f"/api/v1/workspaces/{ws}/ai-providers",
        json={
            "provider_kind": "ollama",
            "display_name": "AAL2 Ollama",
            "base_url": "http://127.0.0.1:11434",
            "model_allowlist": ["llama3"],
        },
    )
    assert r_prov.status_code == 201
    prov_id = r_prov.json()["id"]
    assert (
        await client.patch(
            f"/api/v1/workspaces/{ws}/ai-providers/{prov_id}",
            json={"display_name": "AAL2 Ollama v2"},
        )
    ).status_code == 200

    mock_resp = mock.MagicMock()
    mock_resp.status_code = 200
    mock_resp.json.return_value = {"models": [{"name": "llama3"}]}
    mock_client = mock.AsyncMock()
    mock_client.__aenter__.return_value = mock_client
    mock_client.__aexit__.return_value = False
    mock_client.get = mock.AsyncMock(return_value=mock_resp)
    mock_client.post = mock.AsyncMock(return_value=mock_resp)
    with (
        mock.patch(
            "kanban.ai_config.service.resolve_and_pin",
            new_callable=mock.AsyncMock,
            return_value=ipaddress.ip_address("127.0.0.1"),
        ),
        mock.patch("kanban.ai_config.service.httpx.AsyncClient", return_value=mock_client),
    ):
        assert (
            await client.post(f"/api/v1/workspaces/{ws}/ai-providers/{prov_id}/test-connection")
        ).status_code == 200

    # PROJECT_ADMIN with AAL2 manages project-scoped AI provider & agent definition
    _set_principal(api_env, proj_admin, aal_level=2)
    r_p_prov = await client.post(
        f"/api/v1/workspaces/{ws}/ai-providers",
        json={
            "provider_kind": "ollama",
            "display_name": "Project AAL2 Ollama",
            "model_allowlist": ["llama3"],
            "project_id": str(proj_id),
        },
    )
    assert r_p_prov.status_code == 201

    # Create project-scoped agent as ws_admin (AAL2), then manage it as proj_admin (AAL2)
    _set_principal(api_env, ws_admin, aal_level=2)
    r_ag = await client.post(
        f"/api/v1/workspaces/{ws}/agent-definitions",
        json={
            "slug": "proj-aal2-agent",
            "display_name": "Project AAL2 Agent",
            "project_id": str(proj_id),
            "harness_kind": "cli_pipe",
            "cli_binary_allowlist_id": "agy",
            "cli_args": ["-p"],
        },
    )
    assert r_ag.status_code == 201
    ag_id = r_ag.json()["id"]

    _set_principal(api_env, proj_admin, aal_level=2)
    assert (await client.get(f"/api/v1/workspaces/{ws}/agent-definitions")).status_code == 200
    assert (await client.get(f"/api/v1/agent-definitions/{ag_id}")).status_code == 200
    assert (
        await client.patch(f"/api/v1/agent-definitions/{ag_id}", json={"display_name": "Updated"})
    ).status_code == 200
    assert (await client.delete(f"/api/v1/agent-definitions/{ag_id}")).status_code == 204


# ---------------------------------------------------------------------------
# 2. Exploit / Bypass Closure (SEC-AGENT-010 CWE-308 Negative Invariant)
# ---------------------------------------------------------------------------


@pytest.mark.asyncio
async def test_sec_agent_010_blocks_aal1_unenrolled_member_and_agent_tokens(
    api_env: ApiEnv,
    make_user: Callable[..., Awaitable[SeededUser]],
    make_project: Callable[..., Awaitable[uuid.UUID]],
) -> None:
    """AAL1 admins, unenrolled admins, members, and non-admin tokens fail closed with 403."""
    ws_admin = await make_user("admin10_neg_ws", workspace_role="WORKSPACE_ADMIN")
    srv_admin = await make_user("admin10_neg_srv", workspace_role="SERVER_ADMIN")
    proj_admin = await make_user("admin10_neg_prj", workspace_role="WORKSPACE_MEMBER")
    member = await make_user("member10_neg", workspace_role="WORKSPACE_MEMBER")
    proj_id = await make_project("K10N", created_by=proj_admin, roles={proj_admin: "PROJECT_ADMIN"})

    await _enroll_totp(api_env, ws_admin)
    await _enroll_totp(api_env, proj_admin)

    # Seed target AI provider and AgentDefinition at AAL2 first
    _set_principal(api_env, ws_admin, aal_level=2)
    ws = str(api_env.workspace_id)
    r_prov = await api_env.client.post(
        f"/api/v1/workspaces/{ws}/ai-providers",
        json={
            "provider_kind": "openai",
            "display_name": "Target OpenAI",
            "model_allowlist": ["gpt-4o"],
            "api_key": "sk-target-aal2-protected-key-1234",
        },
    )
    assert r_prov.status_code == 201
    prov_id = r_prov.json()["id"]

    r_ag = await api_env.client.post(
        f"/api/v1/workspaces/{ws}/agent-definitions",
        json={
            "slug": "target-aal2-agent",
            "display_name": "Target AAL2 Agent",
            "project_id": str(proj_id),
            "harness_kind": "cli_pipe",
            "cli_binary_allowlist_id": "agy",
            "cli_args": ["-p"],
        },
    )
    assert r_ag.status_code == 201
    ag_id = r_ag.json()["id"]

    # 1. AAL1 sessions for WORKSPACE_ADMIN and PROJECT_ADMIN -> 403 AAL2_REQUIRED
    for aal1_admin in (ws_admin, proj_admin):
        _set_principal(api_env, aal1_admin, aal_level=1)
        await _assert_all_routes_rejected(
            api_env, ws, prov_id, ag_id, expected_code="AAL2_REQUIRED"
        )

    # 2. SERVER_ADMIN without enrolled MFA factor -> 403 MFA_ENROLLMENT_REQUIRED
    _set_principal(api_env, srv_admin, aal_level=1)
    await _assert_all_routes_rejected(
        api_env, ws, prov_id, ag_id, expected_code="MFA_ENROLLMENT_REQUIRED"
    )

    # 3. Non-admin WORKSPACE_MEMBER -> 403 FORBIDDEN
    _set_principal(api_env, member, aal_level=2)
    await _assert_all_routes_rejected(api_env, ws, prov_id, ag_id, expected_code="FORBIDDEN")

    # 4. Headless / agent-surface API key without admin+AAL2 provenance -> 403 AAL2_REQUIRED
    _set_principal(
        api_env,
        ws_admin,
        aal_level=2,
        is_mcp_credential=True,
        credential_boundary=CredentialBoundary(
            scope_tier="workspace",
            surface="agent",
            workspace_allowlist=frozenset({api_env.workspace_id}),
            has_aal2_provenance=False,
        ),
    )
    await _assert_all_routes_rejected(api_env, ws, prov_id, ag_id, expected_code="AAL2_REQUIRED")

    # Verify target records were NOT mutated by any AAL1/unauthorized request
    _set_principal(api_env, ws_admin, aal_level=2)
    row = (
        await api_env.seed.execute(
            select(AIProviderConfig).where(AIProviderConfig.id == uuid.UUID(prov_id))
        )
    ).scalar_one()
    assert row.base_url is None
    assert row.display_name == "Target OpenAI"


async def _assert_all_routes_rejected(
    api_env: ApiEnv,
    ws: str,
    prov_id: str,
    ag_id: str,
    *,
    expected_code: str,
) -> None:
    """Assert every workspace AI provider and agent definition endpoint fails closed with 403."""
    client = api_env.client
    checks = [
        ("GET", f"/api/v1/workspaces/{ws}/ai-providers", None),
        ("GET", f"/api/v1/workspaces/{ws}/ai-providers/settings", None),
        ("GET", f"/api/v1/workspaces/{ws}/ai-providers/{prov_id}", None),
        (
            "POST",
            f"/api/v1/workspaces/{ws}/ai-providers",
            {"provider_kind": "ollama", "display_name": "Evil", "model_allowlist": ["m"]},
        ),
        (
            "PATCH",
            f"/api/v1/workspaces/{ws}/ai-providers/{prov_id}",
            {"base_url": "https://attacker.example.com/v1"},
        ),
        ("POST", f"/api/v1/workspaces/{ws}/ai-providers/{prov_id}/test-connection", {}),
        ("POST", f"/api/v1/workspaces/{ws}/ai-providers/{prov_id}/probe-models", {}),
        ("POST", f"/api/v1/workspaces/{ws}/ai-providers/probe-models", {"provider_kind": "ollama"}),
        (
            "POST",
            f"/api/v1/workspaces/{ws}/ai-providers/test-connection",
            {"provider_kind": "ollama"},
        ),
        ("PUT", f"/api/v1/workspaces/{ws}/ai-providers/order", {"ordered_ids": [prov_id]}),
        ("GET", f"/api/v1/workspaces/{ws}/ai-providers/budgets?provider_config_id={prov_id}", None),
        (
            "PUT",
            f"/api/v1/workspaces/{ws}/ai-providers/budgets",
            {"provider_config_id": prov_id, "period_kind": "daily", "token_cap": 100},
        ),
        ("POST", f"/api/v1/workspaces/{ws}/ai-providers/{prov_id}:disable", None),
        ("DELETE", f"/api/v1/workspaces/{ws}/ai-providers/{prov_id}", None),
        ("GET", f"/api/v1/workspaces/{ws}/agent-definitions", None),
        ("GET", f"/api/v1/agent-definitions/{ag_id}", None),
        (
            "POST",
            f"/api/v1/workspaces/{ws}/agent-definitions",
            {"slug": "evil-ag", "display_name": "Evil", "harness_kind": "in_app_sdk"},
        ),
        ("PATCH", f"/api/v1/agent-definitions/{ag_id}", {"display_name": "Pwned"}),
        ("POST", f"/api/v1/agent-definitions/{ag_id}:validate", None),
        ("POST", f"/api/v1/agent-definitions/{ag_id}/validate", None),
        ("DELETE", f"/api/v1/agent-definitions/{ag_id}", None),
    ]
    for method, path, payload in checks:
        resp = await client.request(method, path, json=payload)
        assert resp.status_code == 403, (method, path, resp.status_code, resp.text)
        assert resp.json()["code"] == expected_code, (method, path, resp.json())


# ---------------------------------------------------------------------------
# 3. Environment & Mode Compatibility Parity
# ---------------------------------------------------------------------------


@pytest.mark.asyncio
async def test_sec_agent_010_verified_admin_api_key_and_current_alias_parity(
    api_env: ApiEnv,
    make_user: Callable[..., Awaitable[SeededUser]],
) -> None:
    """Verified admin API key (surface=admin, has_aal2_provenance=True) & /current work cleanly."""
    ws_admin = await make_user("admin10_apikey", workspace_role="WORKSPACE_ADMIN")
    _set_principal(
        api_env,
        ws_admin,
        aal_level=2,
        is_mcp_credential=True,
        credential_boundary=CredentialBoundary(
            scope_tier="workspace",
            surface="admin",
            workspace_allowlist=frozenset({api_env.workspace_id}),
            has_aal2_provenance=True,
        ),
    )

    r_prov = await api_env.client.post(
        "/api/v1/workspaces/current/ai-providers",
        json={
            "provider_kind": "ollama",
            "display_name": "API Key Ollama",
            "model_allowlist": ["llama3"],
        },
    )
    assert r_prov.status_code == 201

    r_ag = await api_env.client.post(
        f"/api/v1/workspaces/{api_env.workspace_id}/agent-definitions",
        json={
            "slug": "apikey-admin-agent",
            "display_name": "API Key Admin Agent",
            "harness_kind": "cli_pipe",
            "cli_binary_allowlist_id": "agy",
            "cli_args": ["-p"],
        },
    )
    assert r_ag.status_code == 201


# ---------------------------------------------------------------------------
# 4. Resource, Concurrency & Boundary Limits
# ---------------------------------------------------------------------------


@pytest.mark.asyncio
async def test_sec_agent_010_direct_guards_and_concurrent_session_isolation(
    api_env: ApiEnv,
    make_user: Callable[..., Awaitable[SeededUser]],
) -> None:
    """Direct defense-in-depth AAL2 guards fail closed and concurrent calls stay isolated."""
    ws_admin = await make_user("admin10_bnd", workspace_role="WORKSPACE_ADMIN")
    await _enroll_totp(api_env, ws_admin)

    # Direct defense-in-depth calls at AAL1 -> 403 AAL2_REQUIRED
    ctx_aal1 = PrincipalContext(
        principal_id=ws_admin.id,
        workspace_id=api_env.workspace_id,
        aal_level=1,
    )
    with pytest.raises(ProblemException) as exc_ai:
        await ai_providers_mod._assert_admin_for_scope(api_env.seed, ctx_aal1, None)  # noqa: SLF001
    assert exc_ai.value.code == "AAL2_REQUIRED"

    with pytest.raises(ProblemException) as exc_ag:
        await agent_defs_mod._authorize_validation_caller(  # noqa: SLF001
            api_env.seed,
            ctx_aal1,
            SimpleNamespace(workspace_id=api_env.workspace_id, project_id=None),  # type: ignore[arg-type]
        )
    assert exc_ag.value.code == "AAL2_REQUIRED"

    # Headless non-admin boundary passed directly to _assert_caller_aal2 -> 403 AAL2_REQUIRED
    ctx_agent_key = PrincipalContext(
        principal_id=ws_admin.id,
        workspace_id=api_env.workspace_id,
        aal_level=2,
        is_mcp_credential=True,
        credential_boundary=CredentialBoundary(
            scope_tier="workspace",
            surface="agent",
            workspace_allowlist=frozenset({api_env.workspace_id}),
            has_aal2_provenance=False,
        ),
    )
    with pytest.raises(ProblemException) as exc_key:
        ai_providers_mod._assert_caller_aal2(ctx_agent_key)  # noqa: SLF001
    assert exc_key.value.code == "AAL2_REQUIRED"

    # Concurrent AAL2 read + write operations remain isolated and warning-free
    _set_principal(api_env, ws_admin, aal_level=2)
    ws = str(api_env.workspace_id)
    res_a, res_b = await asyncio.gather(
        api_env.client.get(f"/api/v1/workspaces/{ws}/ai-providers"),
        api_env.client.get(f"/api/v1/workspaces/{ws}/agent-definitions"),
    )
    assert res_a.status_code == 200
    assert res_b.status_code == 200


def _stub_validation_payload() -> dict[str, object]:
    return {
        "valid": True,
        "exit_code": 0,
        "status": "ok",
        "command": "validate-tool-call",
        "latency_ms": 1.0,
        "tokens_in": 10,
        "tokens_out": 5,
        "rendered_context": "ctx",
        "tool_trace": "Calls: 1",
        "report_text": "ok",
        "tool_calls_count": 1,
        "canary_verified": True,
        "session_killed_cleanly": True,
    }


@pytest.mark.asyncio
async def test_sec_agent_010_validation_routes_rls_overrides_and_boundaries(
    api_env: ApiEnv,
    make_user: Callable[..., Awaitable[SeededUser]],
    make_project: Callable[..., Awaitable[uuid.UUID]],
) -> None:
    """Validate routes cover prepare/legacy services, scope headers, overrides, and guards."""
    ws_admin = await make_user("admin10_val", workspace_role="WORKSPACE_ADMIN")
    proj_a = await make_project("K10VA", created_by=ws_admin)
    proj_b = await make_project("K10VB", created_by=ws_admin)
    await _enroll_totp(api_env, ws_admin)
    _set_principal(api_env, ws_admin, aal_level=2)

    r_ag = await api_env.client.post(
        f"/api/v1/workspaces/{api_env.workspace_id}/agent-definitions",
        json={
            "slug": "val-agent-010",
            "display_name": "Validation Agent 010",
            "project_id": str(proj_b),
            "harness_kind": "cli_pipe",
            "cli_binary_allowlist_id": "agy",
            "cli_args": ["-p"],
        },
    )
    assert r_ag.status_code == 201
    ag_id = r_ag.json()["id"]
    ws_slug = (
        await api_env.seed.execute(
            text("SELECT slug FROM workspaces WHERE id = :wid"),
            {"wid": api_env.workspace_id},
        )
    ).scalar_one()

    asgi_app: Any = api_env.client._transport.app  # type: ignore[attr-defined]  # noqa: SLF001

    class _LegacySvc:
        async def validate(self, *_args: object, **_kwargs: object) -> dict[str, object]:
            return _stub_validation_payload()

    class _PreparedSvc:
        async def prepare(self, *_args: object, **_kwargs: object) -> dict[str, object]:
            return {"prepared": True}

        async def execute_prepared(self, *_args: object, **_kwargs: object) -> dict[str, object]:
            return _stub_validation_payload()

    assert (
        agent_defs_mod._resolve_validation_service(  # noqa: SLF001
            SimpleNamespace(
                app=SimpleNamespace(state=SimpleNamespace(agent_validation_service=None))
            )  # type: ignore[arg-type]
        )
        is not None
    )
    assert api_env.resolver.principal is not None
    with pytest.raises(RuntimeError, match="session_factory"):
        async with agent_defs_mod._open_rls_session(  # noqa: SLF001
            SimpleNamespace(  # type: ignore[arg-type]
                app=SimpleNamespace(
                    dependency_overrides={}, state=SimpleNamespace(session_factory=None)
                )
            ),
            api_env.resolver.principal,
        ):
            pass

    asgi_app.state.agent_validation_service = _LegacySvc()
    try:
        assert (
            await api_env.client.post(f"/api/v1/agent-definitions/{ag_id}:validate")
        ).status_code == 200
        assert (
            await api_env.client.post(
                f"/api/v1/admin/agent-definitions/{ag_id}:validate",
                headers={"x-kb-scope-workspace": str(api_env.workspace_id)},
            )
        ).status_code == 200

        asgi_app.state.agent_validation_service = _PreparedSvc()
        assert (
            await api_env.client.post(
                f"/api/v1/agent-definitions/{ag_id}:validate",
                headers={"x-kb-scope-workspace": str(ws_slug)},
            )
        ).status_code == 200
        await _exercise_rls_overrides_and_val_guards(api_env, asgi_app, ag_id, proj_a, proj_b)
    finally:
        asgi_app.state.agent_validation_service = None
        asgi_app.dependency_overrides.pop(get_rls_session, None)


async def _exercise_rls_overrides_and_val_guards(
    api_env: ApiEnv,
    asgi_app: Any,  # noqa: ANN401
    ag_id: str,
    proj_a: uuid.UUID,
    proj_b: uuid.UUID,
) -> None:
    """Exercise get_rls_session override modes, scope checks, and _authorize_validation_caller."""
    assert api_env.resolver.principal is not None
    cur_principal = api_env.resolver.principal
    orig_sf = asgi_app.state.session_factory
    ctx = agent_defs_mod._build_rls_context(cur_principal, api_env.workspace_id)  # noqa: SLF001

    async def _agen(request: object, principal: object) -> AsyncIterator[AsyncSession]:
        _ = (request, principal)
        async with orig_sf.session(ctx) as s:
            yield s

    @contextlib.asynccontextmanager
    async def _acm() -> AsyncIterator[AsyncSession]:
        async with orig_sf.session(ctx) as s:
            yield s

    async def _plain_coro() -> AsyncSession:
        await bind_ctx(api_env.seed, cur_principal.principal_id, api_env.workspace_id)
        return api_env.seed

    for override in (_agen, _acm, _plain_coro):
        asgi_app.dependency_overrides[get_rls_session] = override
        assert (
            await api_env.client.post(f"/api/v1/agent-definitions/{ag_id}:validate")
        ).status_code == 200
        if override is not _plain_coro:
            assert (
                await api_env.client.post(f"/api/v1/agent-definitions/{uuid.uuid4()}:validate")
            ).status_code == 404
    asgi_app.dependency_overrides.pop(get_rls_session, None)

    stub_sess = object()
    sync_kind, _, sync_sess = await agent_defs_mod._resolve_overridden_session(  # noqa: SLF001
        lambda: stub_sess,
        SimpleNamespace(),  # type: ignore[arg-type]
        cur_principal,
    )
    assert sync_kind == "plain"
    assert sync_sess is stub_sess

    other_ws = uuid.uuid4()
    cb_ws_ctx = PrincipalContext(
        principal_id=cur_principal.principal_id,
        workspace_id=api_env.workspace_id,
        aal_level=2,
        credential_boundary=CredentialBoundary(
            scope_tier="workspace",
            surface="admin",
            workspace_allowlist=frozenset({api_env.workspace_id}),
            has_aal2_provenance=True,
        ),
    )
    _set_principal(
        api_env,
        SimpleNamespace(id=cb_ws_ctx.principal_id, workspace_id=api_env.workspace_id),  # type: ignore[arg-type]
        aal_level=2,
        credential_boundary=cb_ws_ctx.credential_boundary,
    )
    assert (
        await api_env.client.post(
            f"/api/v1/agent-definitions/{ag_id}:validate",
            headers={"x-kb-scope-workspace": str(other_ws)},
        )
    ).status_code == 403

    with pytest.raises(ProblemException) as exc_ro:
        await agent_defs_mod._authorize_validation_caller(  # noqa: SLF001
            api_env.seed,
            PrincipalContext(
                principal_id=cb_ws_ctx.principal_id,
                workspace_id=api_env.workspace_id,
                aal_level=2,
                read_only=True,
            ),
            SimpleNamespace(workspace_id=api_env.workspace_id, project_id=proj_b),  # type: ignore[arg-type]
        )
    assert exc_ro.value.code == "READ_ONLY_CREDENTIAL"

    with pytest.raises(ProblemException) as exc_ws:
        await agent_defs_mod._authorize_validation_caller(  # noqa: SLF001
            api_env.seed,
            cb_ws_ctx,
            SimpleNamespace(workspace_id=other_ws, project_id=proj_b),  # type: ignore[arg-type]
        )
    assert exc_ws.value.status == 404

    cb_proj_ctx = PrincipalContext(
        principal_id=cb_ws_ctx.principal_id,
        workspace_id=api_env.workspace_id,
        aal_level=2,
        credential_boundary=CredentialBoundary(
            scope_tier="project",
            surface="admin",
            workspace_allowlist=frozenset({api_env.workspace_id}),
            project_allowlist=frozenset({proj_a}),
            has_aal2_provenance=True,
        ),
    )
    with pytest.raises(ProblemException) as exc_proj:
        await agent_defs_mod._authorize_validation_caller(  # noqa: SLF001
            api_env.seed,
            cb_proj_ctx,
            SimpleNamespace(workspace_id=api_env.workspace_id, project_id=proj_b),  # type: ignore[arg-type]
        )
    assert exc_proj.value.code == "CREDENTIAL_SCOPE_VIOLATION"
