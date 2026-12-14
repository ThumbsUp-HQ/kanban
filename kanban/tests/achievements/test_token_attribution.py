# Copyright 2026 Kanban Platform Contributors
# Apache-2.0 License. See LICENSE for details.
"""Tests for PrincipalContext token attribution, SessionCookieResolver, and MCP/OAuth delegation."""

from __future__ import annotations

import base64
import uuid
from typing import TYPE_CHECKING
from unittest.mock import MagicMock

import pytest
from sqlalchemy import select, text
from starlette.requests import Request

from database.models import AchievementDefinition, UserAchievement, UserMetricCounter
from database.session import RLSContext, RLSSessionFactory, bind_rls_context
from kanban.achievements.evaluator import clear_achievement_listener, register_achievement_listener
from kanban.api.deps import PrincipalContext
from kanban.auth.sessions.resolver import SessionCookieResolver
from kanban.oauth.jwt import mint_access_token
from kanban.security.mcp_keys import mint_mcp_api_key
from kanban.services.activity import clear_activity_listeners
from kanban.tests.security.helpers import (
    add_role_binding,
    create_user,
    create_workspace,
    rebuild_era,
)

if TYPE_CHECKING:
    from collections.abc import Awaitable, Callable

    from sqlalchemy.ext.asyncio import AsyncEngine, AsyncSession

    from kanban.tests.api.conftest import ApiEnv, SeededUser

pytestmark = pytest.mark.committed_db


def _b64(b: bytes) -> str:
    return base64.urlsafe_b64encode(b).decode("ascii").rstrip("=")


@pytest.fixture(autouse=True)
def setup_test_key_material(monkeypatch: pytest.MonkeyPatch) -> None:
    """Provide deterministic test key material for OAuth JWT signing."""
    monkeypatch.delenv("KANBAN_KEYRING_FILE", raising=False)
    monkeypatch.setenv("KANBAN_MASTER_KEK", _b64(b"k" * 32))
    monkeypatch.setenv("KANBAN_AUTH_PEPPER", _b64(b"p" * 32))
    monkeypatch.setenv("KANBAN_SESSION_HMAC_KEY", _b64(b"s" * 32))
    monkeypatch.setenv("KANBAN_MASTER_KEK_KID", "test-kid-1")
    monkeypatch.setenv("KB_PUBLIC_ORIGIN", "https://kanban.local")


def test_principal_context_actor_channel_resolution() -> None:
    """Verify PrincipalContext.actor_channel across session, personal_user, oauth, and bots."""
    uid = uuid.uuid4()
    ws = uuid.uuid4()

    sess_ctx = PrincipalContext(
        principal_id=uid,
        workspace_id=ws,
        token_scopes=("session",),
        principal_type="USER",
        is_mcp_credential=False,
        token_kind="session",  # noqa: S106
        owner_kind="user",
    )
    assert sess_ctx.actor_channel == "human"

    personal_mcp = PrincipalContext(
        principal_id=uid,
        workspace_id=ws,
        token_scopes=("agent:write",),
        is_mcp_credential=True,
        credential_id=uuid.uuid4(),
        token_kind="api_key",  # noqa: S106
        owner_kind="personal_user",
    )
    assert personal_mcp.actor_channel == "agent_delegated"

    oauth_ctx = PrincipalContext(
        principal_id=uid,
        workspace_id=ws,
        token_scopes=("mcp:agent",),
        is_mcp_credential=True,
        credential_id=uuid.uuid4(),
        token_kind="oauth",  # noqa: S106
        owner_kind="user",
    )
    assert oauth_ctx.actor_channel == "agent_delegated"

    eph_ctx = PrincipalContext(
        principal_id=uid,
        workspace_id=ws,
        agent_principal_id=uuid.uuid4(),
        is_mcp_credential=True,
        token_kind="ephemeral",  # noqa: S106
    )
    assert eph_ctx.actor_channel == "agent_delegated"

    bot_ctx = PrincipalContext(
        principal_id=uid,
        workspace_id=ws,
        is_mcp_credential=True,
        token_kind="api_key",  # noqa: S106
        owner_kind="service_bot",
    )
    assert bot_ctx.actor_channel == "human"

    wl_ctx = PrincipalContext(
        principal_id=uid,
        workspace_id=ws,
        is_mcp_credential=True,
        token_kind="workload",  # noqa: S106
        owner_kind="service_bot",
    )
    assert wl_ctx.actor_channel == "human"


@pytest.mark.asyncio
async def test_resolver_populates_credential_metadata_for_personal_mcp_and_oauth(
    committed_db_session: AsyncSession,
    pg_worker_db: AsyncEngine,
) -> None:
    """Verify _resolve_subject_token populates credential_id, token_kind, owner_kind."""
    ws_id = await create_workspace(committed_db_session, name="TokenAttrWS")
    alice_id = await create_user(
        committed_db_session, ws_id, handle="@alice_attr", display_name="Alice Attr"
    )
    await add_role_binding(
        committed_db_session, ws_id, alice_id, role="WORKSPACE_ADMIN", scope_type="workspace"
    )
    await rebuild_era(committed_db_session, ws_id)
    await bind_rls_context(
        committed_db_session,
        RLSContext(principal_id=alice_id, workspace_id=ws_id, aal_level=2),
    )

    personal_key, personal_raw = await mint_mcp_api_key(
        committed_db_session,
        principal_id=alice_id,
        created_by_id=alice_id,
        surface="agent",
        scopes=["agent:read", "agent:write"],
        workspace_id=ws_id,
        scope_tier="workspace",
        owner_kind="personal_user",
        caller_aal_level=2,
        label="Personal Agent Key",
    )

    client_row_id = uuid.uuid4()
    client_slug = f"cli-{client_row_id.hex[:8]}"
    grant_id = uuid.uuid4()
    await committed_db_session.execute(
        text(
            "INSERT INTO oauth_clients "
            "(id, workspace_id, client_id, client_name, client_type, redirect_uris, "
            " pkce_enforce, status) "
            "VALUES (:id, :ws, :cid, 'CLI PKCE', 'public', ARRAY['http://127.0.0.1/cb'], "
            " true, 'active')"
        ),
        {"id": client_row_id, "ws": ws_id, "cid": client_slug},
    )
    await committed_db_session.execute(
        text(
            "INSERT INTO oauth_grants "
            "(id, workspace_id, client_id, principal_id, surface, scopes, scope_tier) "
            "VALUES (:id, :ws, :cid, :pid, 'agent', "
            " ARRAY['agent:read', 'agent:write'], 'workspace')"
        ),
        {"id": grant_id, "ws": ws_id, "cid": client_row_id, "pid": alice_id},
    )
    await committed_db_session.commit()

    oauth_jwt = mint_access_token(
        issuer="https://kanban.local",
        subject=alice_id,
        audience="https://kanban.local/mcp/agent",
        surface="agent",
        scopes=["agent:read", "agent:write"],
        client_id=client_slug,
        grant_id=grant_id,
        workspace_id=ws_id,
        ttl_seconds=300,
    )

    factory = RLSSessionFactory(pg_worker_db)
    mock_session_svc = MagicMock()
    mock_session_svc.session_hmac_key = b"\x00" * 32
    resolver = SessionCookieResolver(mock_session_svc, factory)

    req_mcp = Request(
        {
            "type": "http",
            "method": "GET",
            "path": "/api/v1/projects",
            "headers": [(b"authorization", f"Bearer {personal_raw}".encode("ascii"))],
        }
    )
    ctx_mcp = await resolver.resolve(req_mcp)
    assert ctx_mcp is not None
    assert ctx_mcp.principal_id == alice_id
    assert ctx_mcp.credential_id == personal_key.id
    assert ctx_mcp.token_kind == "api_key"
    assert ctx_mcp.owner_kind == "personal_user"
    assert ctx_mcp.actor_channel == "agent_delegated"

    req_oauth = Request(
        {
            "type": "http",
            "method": "GET",
            "path": "/api/v1/projects",
            "headers": [(b"authorization", f"Bearer {oauth_jwt}".encode("ascii"))],
        }
    )
    ctx_oauth = await resolver.resolve(req_oauth)
    assert ctx_oauth is not None
    assert ctx_oauth.principal_id == alice_id
    assert ctx_oauth.credential_id == grant_id
    assert ctx_oauth.token_kind == "oauth"
    assert ctx_oauth.actor_channel == "agent_delegated"


@pytest.mark.asyncio
async def test_delegated_api_actions_credit_human_owner_under_agent_delegated_channel(
    api_env: ApiEnv,
    make_user: Callable[..., Awaitable[SeededUser]],
    make_project: Callable[..., Awaitable[uuid.UUID]],
) -> None:
    """Verify personal_user MCP key & OAuth PKCE actions credit owner's agent_delegated."""
    clear_activity_listeners()
    clear_achievement_listener()
    register_achievement_listener()

    alice = await make_user("alice_del", workspace_role="WORKSPACE_ADMIN")
    proj_id = await make_project("DEL", created_by=alice, roles={alice: "PROJECT_ADMIN"})

    for slug, mkey, ch in (
        ("human-create-1", "create.object.human", "human"),
        ("agent-create-1", "agent.delegated.create", "agent_delegated"),
        ("agent-trans-1", "agent.delegated.transition_and_audit", "agent_delegated"),
    ):
        api_env.seed.add(
            AchievementDefinition(
                id=uuid.uuid4(),
                slug=slug,
                series_slug=None,
                tier=None,
                title=slug,
                description=slug,
                category="delegation",
                rarity="common",
                icon_asset_path="/assets/meatloaf/06-puppy-wrangler-commander.webp",
                metric_key=mkey,
                actor_channel=ch,
                threshold_value=1,
            )
        )
    await api_env.seed.commit()

    api_env.resolver.principal = PrincipalContext(
        principal_id=alice.id,
        workspace_id=alice.workspace_id,
        token_scopes=("agent:write",),
        aal_level=1,
        is_mcp_credential=True,
        credential_id=uuid.uuid4(),
        token_kind="api_key",  # noqa: S106
        owner_kind="personal_user",
    )
    resp = await api_env.client.post(
        "/api/v1/projects/DEL/issues",
        json={"summary": "Agent Created Ticket", "description_markdown": "via personal key"},
    )
    assert resp.status_code == 201
    issue_id = resp.json()["id"]

    started_state_id = (
        await api_env.seed.execute(
            text(
                "SELECT id FROM workflow_states "
                "WHERE project_id = :p AND state_group = 'started' LIMIT 1"
            ),
            {"p": proj_id},
        )
    ).scalar_one()

    api_env.resolver.principal = PrincipalContext(
        principal_id=alice.id,
        workspace_id=alice.workspace_id,
        token_scopes=("agent:write",),
        aal_level=1,
        is_mcp_credential=True,
        credential_id=uuid.uuid4(),
        token_kind="oauth",  # noqa: S106
        owner_kind="user",
    )
    patch_resp = await api_env.client.patch(
        f"/api/v1/issues/{issue_id}",
        json={"state_id": str(started_state_id)},
    )
    assert patch_resp.status_code == 200

    # service_bot MCP key creating an issue must NOT credit Alice's human or delegated counters
    api_env.resolver.principal = PrincipalContext(
        principal_id=alice.id,
        workspace_id=alice.workspace_id,
        token_scopes=("agent:write",),
        aal_level=2,
        is_mcp_credential=True,
        credential_id=uuid.uuid4(),
        token_kind="api_key",  # noqa: S106
        owner_kind="service_bot",
    )
    bot_resp = await api_env.client.post(
        "/api/v1/projects/DEL/issues",
        json={"summary": "Bot Ticket", "description_markdown": "via service_bot"},
    )
    assert bot_resp.status_code == 201

    counters = (
        (
            await api_env.seed.execute(
                select(UserMetricCounter).where(
                    UserMetricCounter.workspace_id == alice.workspace_id,
                    UserMetricCounter.principal_id == alice.id,
                )
            )
        )
        .scalars()
        .all()
    )
    by_key = {(c.metric_key, c.actor_channel): c.value for c in counters}
    assert by_key.get(("agent.delegated.create", "agent_delegated")) == 1
    assert by_key.get(("agent.delegated.transition_and_audit", "agent_delegated")) == 1
    assert ("create.object.human", "human") not in by_key

    unlocked = (
        (
            await api_env.seed.execute(
                select(AchievementDefinition.slug)
                .join(UserAchievement, UserAchievement.achievement_id == AchievementDefinition.id)
                .where(UserAchievement.principal_id == alice.id)
            )
        )
        .scalars()
        .all()
    )
    assert set(unlocked) == {"agent-create-1", "agent-trans-1"}
