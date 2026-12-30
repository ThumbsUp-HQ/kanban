# Copyright 2026 Kanban Platform Contributors
# Apache-2.0 License. See LICENSE for details.
"""Regression & exploit suite for KAN-742 (SEC-RBAC-009, CWE-639).

Closes the X-KB-Scope-Workspace split-brain where RLS role checks evaluated against
target_ws_id (app.workspace_id) while downstream admin handlers used unupdated
caller.workspace_id:
1. Positive non-regression: same-workspace and authorized cross-workspace SERVER_ADMIN/dual-admin.
2. Exploit closure: WS-A MEMBER / WS-B WORKSPACE_ADMIN cannot audit/purge/edit WS-A via
   X-KB-Scope-Workspace: <ws_b>; direct mismatch rejects 403 WORKSPACE_SCOPE_MISMATCH.
3. Mode parity: slug vs UUID header resolution, CredentialBoundary, seed-session fallback.
4. Boundaries: control-byte/oversized header bounds, whitespace fallback, session.info cleanup.
"""

from __future__ import annotations

import base64
import json
import os
import uuid
from dataclasses import replace
from pathlib import Path
from typing import TYPE_CHECKING
from unittest.mock import AsyncMock, MagicMock

import pytest
from sqlalchemy import text
from starlette.requests import Request

from database.session import RLSContext
from kanban.api.deps import (
    DenyAllResolver,
    PrincipalContext,
    _resolve_session_rls_workspace_id,
    ensure_verified_workspace_id,
    get_optional_principal,
    get_principal,
    get_rls_session,
    require_verified_workspace_admin,
)
from kanban.api.problems import ProblemException
from kanban.api.v1.admin.link_auditor import (
    get_object_link_audits,
    post_audit_object_links,
    post_purge_object_links,
)
from kanban.api.v1.admin.workspace_settings import (
    WorkspaceSettingsUpdate,
    get_workspace_settings,
    update_workspace_settings,
)
from kanban.api.v1.schemas.link_auditor import LinkPurgeRequest
from kanban.security.boundary import CredentialBoundary
from kanban.tests.security.helpers import (
    add_role_binding,
    create_project,
    create_user,
    create_workspace,
)

if TYPE_CHECKING:
    from collections.abc import Awaitable, Callable

    import httpx
    from sqlalchemy.ext.asyncio import AsyncSession

    from kanban.tests.api.conftest import ApiEnv, SeededUser

pytestmark = pytest.mark.committed_db


def _b64(raw: bytes) -> str:
    return base64.urlsafe_b64encode(raw).decode("ascii").rstrip("=")


@pytest.fixture(autouse=True)
def _setup_env_keys(monkeypatch: pytest.MonkeyPatch) -> None:
    """Configure deterministic local key material for AAL2 checks."""
    monkeypatch.delenv("KANBAN_KEYRING_FILE", raising=False)
    monkeypatch.setenv("KANBAN_MASTER_KEK", _b64(b"k" * 32))
    monkeypatch.setenv("KANBAN_AUTH_PEPPER", _b64(b"p" * 32))
    monkeypatch.setenv("KANBAN_SESSION_HMAC_KEY", _b64(b"s" * 32))
    monkeypatch.setenv("KANBAN_MASTER_KEK_KID", "test-kid-1")


async def _enroll_confirmed_totp(session: AsyncSession, user_id: uuid.UUID) -> None:
    """Enroll and confirm a TOTP factor so require_admin_aal2 accepts AAL2."""
    await session.execute(
        text("SELECT kb_auth.totp_enroll(:p_id, :blob, :dek, 'test-kid-1')"),
        {"p_id": user_id, "blob": b"\x01" + b"\x00" * 28, "dek": b"\x01" + b"\x00" * 44},
    )
    fid = (
        await session.execute(
            text("SELECT id FROM kb_auth.totp_get_pending(:p_id)"),
            {"p_id": user_id},
        )
    ).scalar_one()
    await session.execute(text("SELECT kb_auth.totp_confirm(:p_fid, 100)"), {"p_fid": fid})


async def _seed_broken_object_link(
    session: AsyncSession,
    workspace_id: uuid.UUID,
    created_by: uuid.UUID,
) -> uuid.UUID:
    """Seed an archived issue link in target workspace for audit detection."""
    ident = f"L{uuid.uuid4().hex[:4].upper()}"
    proj_id = await create_project(
        session, workspace_id, identifier=ident, name="Audit Proj", created_by_id=created_by
    )
    st_id = await session.scalar(
        text(
            "SELECT id FROM workflow_states WHERE project_id = :pid AND is_default = true LIMIT 1"
        ),
        {"pid": proj_id},
    )
    prio_id = await session.scalar(
        text(
            "SELECT id FROM project_priorities "
            "WHERE project_id = :pid AND is_default = true LIMIT 1"
        ),
        {"pid": proj_id},
    )
    ids: list[uuid.UUID] = []
    for _ in range(2):
        seq = await session.scalar(text("SELECT allocate_issue_sequence(:pid)"), {"pid": proj_id})
        iss_id = await session.scalar(
            text(
                "SELECT register_object("
                "'issue'::object_kind, :ws, :proj, :ckey, 'Audit Issue', :uid)"
            ),
            {"ws": workspace_id, "proj": proj_id, "ckey": f"{ident}-{seq}", "uid": created_by},
        )
        assert isinstance(iss_id, uuid.UUID)
        await session.execute(
            text(
                "INSERT INTO issues ("
                "  id, workspace_id, project_id, sequence_id, summary, "
                "  state_id, priority_id, created_by_id, original_created_by_id, board_rank"
                ") VALUES (:id, :ws, :proj, :seq, 'Audit Issue', :st, :pr, :uid, :uid, '0|hzzzzz:')"
            ),
            {
                "id": iss_id,
                "ws": workspace_id,
                "proj": proj_id,
                "seq": seq,
                "st": st_id,
                "pr": prio_id,
                "uid": created_by,
            },
        )
        ids.append(iss_id)
    await session.execute(
        text(
            "INSERT INTO object_links ("
            "  workspace_id, source_id, source_type, target_id, target_type, "
            "  link_type, created_by_id"
            ") VALUES (:ws, :s_id, 'issue', :t_id, 'issue', 'BLOCKS', :uid)"
        ),
        {"ws": workspace_id, "s_id": ids[0], "t_id": ids[1], "uid": created_by},
    )
    await session.execute(
        text("UPDATE objects SET archived_at = clock_timestamp() WHERE id = :id"),
        {"id": ids[0]},
    )
    return ids[0]


@pytest.mark.asyncio
async def test_cat1_positive_authorized_same_and_cross_workspace_admin_flows(
    api_env: ApiEnv,
    make_user: Callable[..., Awaitable[SeededUser]],
    as_principal: Callable[..., httpx.AsyncClient],
) -> None:
    """Category 1 (Positive): same-ws WORKSPACE_ADMIN & cross-ws SERVER_ADMIN target scoped ws."""
    ws_a_id = api_env.workspace_id
    ws_b_slug = f"ws-pos-b-{uuid.uuid4().hex[:6]}"
    ws_b_id = await create_workspace(api_env.seed, slug=ws_b_slug, name="Positive WS B")

    ws_admin_a = await make_user("ws_admin_pos_742", workspace_role="WORKSPACE_ADMIN")
    srv_admin = await make_user("srv_admin_pos_742", workspace_role="SERVER_ADMIN")
    ws_b_seed_user = await create_user(
        api_env.seed, ws_b_id, handle=f"@seed_b_{uuid.uuid4().hex[:4]}", display_name="Seed B"
    )
    await _enroll_confirmed_totp(api_env.seed, ws_admin_a.id)
    await _enroll_confirmed_totp(api_env.seed, srv_admin.id)
    await _seed_broken_object_link(api_env.seed, ws_a_id, ws_admin_a.id)
    await _seed_broken_object_link(api_env.seed, ws_b_id, ws_b_seed_user)
    await api_env.seed.commit()

    # 1. Same-workspace WORKSPACE_ADMIN manages WS-A settings and link auditor cleanly
    client_a = as_principal(ws_admin_a, aal_level=2)
    ws_a_get = await client_a.get("/api/v1/admin/workspace-settings")
    assert ws_a_get.status_code == 200
    assert ws_a_get.json()["workspace_id"] == str(ws_a_id)

    ws_a_patch = await client_a.patch(
        "/api/v1/admin/workspace-settings",
        json={
            "name": "WS A Hardened",
            "icon_type": "emoji",
            "icon_emoji": "\U0001f6e1\ufe0f",
            "features": {"cycles": False},
        },
    )
    assert ws_a_patch.status_code == 200
    assert ws_a_patch.json()["name"] == "WS A Hardened"
    assert ws_a_patch.json()["icon_type"] == "emoji"

    audit_a = await client_a.post("/api/v1/admin/object-links:audit")
    assert audit_a.status_code == 200
    assert audit_a.json()["flagged_total"] >= 1

    audits_list_a = await client_a.get("/api/v1/admin/object-links/audits")
    assert audits_list_a.status_code == 200
    assert len(audits_list_a.json()["items"]) >= 1

    # 2. Cross-workspace SERVER_ADMIN with X-KB-Scope-Workspace: <ws_b> audits ONLY WS-B
    client_srv = as_principal(srv_admin, aal_level=2)
    hdrs_b = {"X-KB-Scope-Workspace": str(ws_b_id)}
    audit_b = await client_srv.post("/api/v1/admin/object-links:audit", headers=hdrs_b)
    assert audit_b.status_code == 200
    assert audit_b.json()["flagged_total"] >= 1
    list_b = await client_srv.get("/api/v1/admin/object-links/audits", headers=hdrs_b)
    assert list_b.status_code == 200
    assert len(list_b.json()["items"]) >= 1

    # 3. Cross-workspace WS-B WORKSPACE_ADMIN manages ONLY WS-B workspace-settings
    await add_role_binding(
        api_env.seed, ws_b_id, ws_b_seed_user, role="WORKSPACE_ADMIN", scope_type="workspace"
    )
    await _enroll_confirmed_totp(api_env.seed, ws_b_seed_user)
    await api_env.seed.commit()
    api_env.resolver.principal = PrincipalContext(
        principal_id=ws_b_seed_user,
        workspace_id=ws_a_id,
        aal_level=2,
    )
    ws_b_get = await api_env.client.get("/api/v1/admin/workspace-settings", headers=hdrs_b)
    assert ws_b_get.status_code == 200
    assert ws_b_get.json()["workspace_id"] == str(ws_b_id)

    ws_b_patch = await api_env.client.patch(
        "/api/v1/admin/workspace-settings",
        headers=hdrs_b,
        json={"name": "WS B Managed"},
    )
    assert ws_b_patch.status_code == 200
    assert ws_b_patch.json()["workspace_id"] == str(ws_b_id)
    assert ws_b_patch.json()["name"] == "WS B Managed"

    # Confirm WS-A name remained unchanged
    ws_a_recheck = await as_principal(ws_admin_a, aal_level=2).get(
        "/api/v1/admin/workspace-settings"
    )
    assert ws_a_recheck.status_code == 200
    assert ws_a_recheck.json()["name"] == "WS A Hardened"


@pytest.mark.asyncio
async def test_cat2_exploit_split_brain_cross_tenant_admin_blocked(
    api_env: ApiEnv,
    make_user: Callable[..., Awaitable[SeededUser]],
    as_principal: Callable[..., httpx.AsyncClient],
) -> None:
    """Category 2 (Exploit): WS-A MEMBER + WS-B ADMIN split-brain cannot touch WS-A."""
    ws_a_id = api_env.workspace_id
    ws_b_slug = f"ws-exp-b-{uuid.uuid4().hex[:6]}"
    ws_b_id = await create_workspace(api_env.seed, slug=ws_b_slug, name="Attacker Owned WS B")

    ws_admin_a = await make_user("ws_admin_victim_742", workspace_role="WORKSPACE_ADMIN")
    atk_uid = await create_user(
        api_env.seed, ws_b_id, handle=f"@atk_b_{uuid.uuid4().hex[:4]}", display_name="Attacker B"
    )
    await add_role_binding(
        api_env.seed, ws_b_id, atk_uid, role="WORKSPACE_ADMIN", scope_type="workspace"
    )
    await _enroll_confirmed_totp(api_env.seed, ws_admin_a.id)
    await _enroll_confirmed_totp(api_env.seed, atk_uid)
    await _seed_broken_object_link(api_env.seed, ws_a_id, ws_admin_a.id)
    await api_env.seed.commit()

    # Baseline WS-A name and unpurged audits before attack
    baseline_a = await as_principal(ws_admin_a, aal_level=2).get("/api/v1/admin/workspace-settings")
    assert baseline_a.status_code == 200
    baseline_name_a = baseline_a.json()["name"]

    pre_audits_a = await api_env.seed.scalar(
        text("SELECT count(*) FROM invalid_object_link_audits WHERE workspace_id = :ws"),
        {"ws": ws_a_id},
    )
    assert pre_audits_a is not None
    assert pre_audits_a >= 1

    # Exploit 2a: Attacker presents PrincipalContext(workspace_id=ws_a_id) while admin only in WS-B,
    # sending X-KB-Scope-Workspace: <ws_b>. Handlers run strictly on WS-B -> ZERO WS-A leak/impact!
    api_env.resolver.principal = PrincipalContext(
        principal_id=atk_uid,
        workspace_id=ws_a_id,
        aal_level=2,
    )
    atk_client = api_env.client
    for scope_hdr in (str(ws_b_id), ws_b_slug):
        hdrs = {"X-KB-Scope-Workspace": scope_hdr}
        audit_resp = await atk_client.post("/api/v1/admin/object-links:audit", headers=hdrs)
        assert audit_resp.status_code == 200
        assert audit_resp.json()["flagged_total"] == 0

        list_resp = await atk_client.get("/api/v1/admin/object-links/audits", headers=hdrs)
        assert list_resp.status_code == 200
        assert list_resp.json()["items"] == []

        get_resp = await atk_client.get("/api/v1/admin/workspace-settings", headers=hdrs)
        assert get_resp.status_code == 200
        assert get_resp.json()["workspace_id"] == str(ws_b_id)

        patch_resp = await atk_client.patch(
            "/api/v1/admin/workspace-settings",
            headers=hdrs,
            json={"name": "WS B Only Edit"},
        )
        assert patch_resp.status_code == 200
        assert patch_resp.json()["workspace_id"] == str(ws_b_id)

    # Confirm WS-A was NEVER modified or leaked!
    post_audits_a = await api_env.seed.scalar(
        text("SELECT count(*) FROM invalid_object_link_audits WHERE workspace_id = :ws"),
        {"ws": ws_a_id},
    )
    assert post_audits_a == pre_audits_a
    recheck_a = await as_principal(ws_admin_a, aal_level=2).get("/api/v1/admin/workspace-settings")
    assert recheck_a.json()["name"] == baseline_name_a

    # Exploit 2b: Reverse vector - WS-A ADMIN targeting foreign WS-B fails 403
    rejected_resp = await as_principal(ws_admin_a, aal_level=2).post(
        "/api/v1/admin/object-links:audit",
        headers={"X-KB-Scope-Workspace": str(ws_b_id)},
    )
    assert rejected_resp.status_code == 403
    assert rejected_resp.json()["code"] == "INSUFFICIENT_CAPABILITY"

    # Exploit 2c: Direct split-brain calls where caller.workspace_id != session RLS scope fail 403
    app = api_env.client._transport.app  # type: ignore[attr-defined]  # noqa: SLF001
    await _assert_direct_split_brain_rejected(app.state.session_factory, atk_uid, ws_a_id, ws_b_id)

    contract_path = os.environ.get("KANBAN_CONTRACT_OUTPUT")
    if contract_path:
        _write_contract_sample(
            contract_path,
            {
                "ticket": "KAN-742",
                "authorized_cross_ws_settings": ws_b_get_sample(ws_b_id),
                "rejected_split_brain_error": {
                    "status": rejected_resp.status_code,
                    "code": rejected_resp.json()["code"],
                },
            },
        )


def _write_contract_sample(path: str, payload: dict[str, object]) -> None:
    """Write formatted contract proof JSON synchronously."""
    Path(path).write_text(json.dumps(payload, indent=2), encoding="utf-8")


async def _assert_direct_split_brain_rejected(
    factory: object,
    attacker_id: uuid.UUID,
    ws_a_id: uuid.UUID,
    ws_b_id: uuid.UUID,
) -> None:
    """Assert direct handler and dependency invocations reject workspace split-brain."""
    split_caller = PrincipalContext(principal_id=attacker_id, workspace_id=ws_a_id, aal_level=2)
    rls_ctx_b = RLSContext(principal_id=attacker_id, workspace_id=ws_b_id, aal_level=2)
    async with factory.session(rls_ctx_b) as sess_b:  # type: ignore[attr-defined]
        sess_b.info["scoped_workspace_id"] = ws_b_id
        with pytest.raises(ProblemException) as exc_split:
            ensure_verified_workspace_id(split_caller, sess_b)
        assert exc_split.value.status == 403
        assert exc_split.value.code == "WORKSPACE_SCOPE_MISMATCH"

        for coro in (
            get_workspace_settings(split_caller, sess_b),
            update_workspace_settings(WorkspaceSettingsUpdate(name="Hijack"), split_caller, sess_b),
            post_audit_object_links(split_caller, sess_b),
            get_object_link_audits(split_caller, sess_b),
            post_purge_object_links(
                LinkPurgeRequest(audit_ids=[uuid.uuid4()], reason="Valid purge audit reason"),
                split_caller,
                sess_b,
            ),
        ):
            with pytest.raises(ProblemException) as exc_handler:
                await coro
            assert exc_handler.value.status == 403
            assert exc_handler.value.code == "WORKSPACE_SCOPE_MISMATCH"

        sess_b.info["scoped_workspace_id"] = ws_a_id
        with pytest.raises(ProblemException) as exc_meta:
            ensure_verified_workspace_id(split_caller, sess_b)
        assert exc_meta.value.code == "WORKSPACE_SCOPE_MISMATCH"
        with pytest.raises(ProblemException) as exc_meta_async:
            await require_verified_workspace_admin(split_caller, sess_b)
        assert exc_meta_async.value.code == "WORKSPACE_SCOPE_MISMATCH"


def ws_b_get_sample(ws_b_id: uuid.UUID) -> dict[str, str]:
    """Return representative authorized response sample for contract artifact."""
    return {"workspace_id": str(ws_b_id), "status": "200"}


@pytest.mark.asyncio
async def test_cat3_mode_parity_slug_boundary_and_seed_fallback(
    api_env: ApiEnv,
    make_user: Callable[..., Awaitable[SeededUser]],
) -> None:
    """Category 3 (Parity): slug resolution, CredentialBoundary, and raw seed fallback."""
    ws_a_id = api_env.workspace_id
    ws_b_slug = f"ws-par-b-{uuid.uuid4().hex[:6]}"
    ws_b_id = await create_workspace(api_env.seed, slug=ws_b_slug, name="Parity WS B")
    srv_admin = await make_user("srv_par_742", workspace_role="SERVER_ADMIN")
    await api_env.seed.commit()

    app = api_env.client._transport.app  # type: ignore[attr-defined]  # noqa: SLF001
    factory = app.state.session_factory

    # 1. CredentialBoundary disallowing WS-B blocks X-KB-Scope-Workspace: <ws_b> with 403
    boundary = CredentialBoundary(workspace_allowlist=frozenset({ws_a_id}))
    bounded_principal = PrincipalContext(
        principal_id=srv_admin.id,
        workspace_id=ws_a_id,
        aal_level=2,
        credential_boundary=boundary,
    )
    req_b = Request(
        {
            "type": "http",
            "method": "POST",
            "path": "/api/v1/admin/object-links:audit",
            "headers": [(b"x-kb-scope-workspace", ws_b_slug.encode("ascii"))],
            "app": app,
        }
    )
    with pytest.raises(ProblemException) as exc_cred:
        async for _sess in get_rls_session(req_b, bounded_principal):
            pass
    assert exc_cred.value.status == 403
    assert exc_cred.value.code == "CREDENTIAL_SCOPE_VIOLATION"

    # 2. Authorized cross-workspace admin syncs caller.workspace_id cleanly via dependency
    synced_ctx = RLSContext(principal_id=srv_admin.id, workspace_id=ws_b_id, aal_level=2)
    async with factory.session(synced_ctx) as sess:
        sess.info["scoped_workspace_id"] = ws_b_id
        synced_caller = await require_verified_workspace_admin(
            PrincipalContext(principal_id=srv_admin.id, workspace_id=ws_a_id, aal_level=2),
            sess,
        )
        assert synced_caller.workspace_id == ws_b_id
        assert ensure_verified_workspace_id(synced_caller, sess) == ws_b_id

    # 3. Direct non-RLS seed session fallback rejects non-admin cleanly with 403
    member_ctx = PrincipalContext(principal_id=uuid.uuid4(), workspace_id=ws_a_id, aal_level=2)
    assert ensure_verified_workspace_id(member_ctx, api_env.seed) == ws_a_id
    with pytest.raises(ProblemException) as exc_seed:
        await require_verified_workspace_admin(member_ctx, api_env.seed)
    assert exc_seed.value.status == 403
    assert exc_seed.value.code == "INSUFFICIENT_CAPABILITY"


@pytest.mark.asyncio
async def test_cat4_boundaries_headers_pg_drift_and_session_cleanup(
    api_env: ApiEnv,
    make_user: Callable[..., Awaitable[SeededUser]],
) -> None:
    """Category 4 (Boundary): header bounds, PG GUC drift rejection, session.info cleanup."""
    ws_a_id = api_env.workspace_id
    ws_b_id = await create_workspace(
        api_env.seed, slug=f"ws-bnd-b-{uuid.uuid4().hex[:6]}", name="Bnd"
    )
    admin = await make_user("bnd_admin_742", workspace_role="WORKSPACE_ADMIN")
    await api_env.seed.commit()

    app = api_env.client._transport.app  # type: ignore[attr-defined]  # noqa: SLF001
    principal = PrincipalContext(
        principal_id=admin.id,
        workspace_id=ws_a_id,
        token_scopes=("session",),
        aal_level=2,
    )

    # 1. Control byte and oversized X-KB-Scope-Workspace rejected 400 VALIDATION_FAILED
    for bad_hdr in (b"ws\x00evil", b"a" * 129):
        bad_req = Request(
            {
                "type": "http",
                "method": "GET",
                "path": "/api/v1/admin/workspace-settings",
                "headers": [(b"x-kb-scope-workspace", bad_hdr)],
                "app": app,
            }
        )
        with pytest.raises(ProblemException) as exc_hdr:
            async for _sess in get_rls_session(bad_req, principal):
                pass
        assert exc_hdr.value.status == 400
        assert exc_hdr.value.code == "VALIDATION_FAILED"

    # 2. Whitespace header falls back cleanly to ws_a_id and session.info cleans up on exit
    ws_req = Request(
        {
            "type": "http",
            "method": "GET",
            "path": "/api/v1/admin/workspace-settings",
            "headers": [(b"x-kb-scope-workspace", b"   ")],
            "app": app,
        }
    )
    seen_session = None
    async for sess in get_rls_session(ws_req, principal):
        seen_session = sess
        assert sess.info.get("scoped_workspace_id") == ws_a_id
        verified = await require_verified_workspace_admin(principal, sess)
        assert verified.workspace_id == ws_a_id
    assert seen_session is not None
    assert "scoped_workspace_id" not in seen_session.info
    assert "principal_context" not in seen_session.info

    # 3. PG app_current_workspace_id() drifting from session.info metadata fails 403
    mock_sess = MagicMock()
    mock_sess.info = {"scoped_workspace_id": ws_b_id}
    mock_res = MagicMock()
    mock_res.scalar_one_or_none.return_value = ws_a_id
    mock_sess.execute = AsyncMock(return_value=mock_res)
    with pytest.raises(ProblemException) as exc_drift:
        await require_verified_workspace_admin(replace(principal, workspace_id=ws_b_id), mock_sess)
    assert exc_drift.value.status == 403
    assert exc_drift.value.code == "WORKSPACE_SCOPE_MISMATCH"


@pytest.mark.asyncio
async def test_cat5_deps_optional_principal_and_bound_workspace_fallback() -> None:  # noqa: PLR0915
    """Cover _resolve_session_rls_workspace_id bound_ws fallback and deps principal branches."""
    ws_id = uuid.uuid4()
    pid = uuid.uuid4()

    # 1. _resolve_session_rls_workspace_id returns bound_ws when app_current_workspace_id() is None
    mock_sess = MagicMock()
    mock_sess.info = {"scoped_workspace_id": ws_id}
    mock_res = MagicMock()
    mock_res.scalar_one_or_none.return_value = None
    mock_sess.execute = AsyncMock(return_value=mock_res)
    caller = PrincipalContext(principal_id=pid, workspace_id=uuid.uuid4(), aal_level=2)
    assert await _resolve_session_rls_workspace_id(caller, mock_sess) == ws_id

    # 2. PrincipalContext actor_channel & is_agent_or_mcp_caller branches
    bot = PrincipalContext(
        principal_id=pid,
        workspace_id=ws_id,
        owner_kind="service_bot",
        is_mcp_credential=True,
    )
    assert bot.actor_channel == "human"
    assert bot.is_agent_or_mcp_caller is True
    oauth_caller = PrincipalContext(
        principal_id=pid,
        workspace_id=ws_id,
        token_kind="oauth",  # noqa: S106
    )
    assert oauth_caller.actor_channel == "agent_delegated"
    mcp_caller = PrincipalContext(principal_id=pid, workspace_id=ws_id, is_mcp_credential=True)
    assert mcp_caller.actor_channel == "agent_delegated"
    delegated = PrincipalContext(
        principal_id=pid,
        workspace_id=ws_id,
        agent_principal_id=uuid.uuid4(),
        owner_kind="human",
    )
    assert delegated.actor_channel == "agent_delegated"
    assert delegated.is_agent_or_mcp_caller is True

    # 3. DenyAllResolver + get_optional_principal & get_principal branches
    class _StubResolver:
        def __init__(self, ctx: PrincipalContext | None) -> None:
            self._ctx = ctx

        async def resolve(self, request: Request) -> PrincipalContext | None:
            del request
            return self._ctx

    def _make_req(
        path: str,
        resolver: object,
        *,
        endpoint: object | None = None,
    ) -> MagicMock:
        req = MagicMock()
        req.state = MagicMock()
        req.state.optional_principal_resolved = False
        req.state.allow_mfa_pending = False
        req.scope = (
            {"method": "GET", "endpoint": endpoint} if endpoint is not None else {"method": "GET"}
        )
        req.url.path = path
        req.app.state.principal_resolver = resolver
        return req

    # DenyAllResolver returns None -> get_optional_principal caches None
    empty_req = _make_req("/api/v1/workspaces", DenyAllResolver())
    assert await get_optional_principal(empty_req) is None
    empty_req.state.optional_principal_resolved = True
    empty_req.state.caller_principal = None
    assert await get_optional_principal(empty_req) is None

    # mfa_pending without allow_mfa_pending fails closed in get_optional_principal & get_principal
    mfa_ctx = PrincipalContext(principal_id=pid, workspace_id=ws_id, mfa_pending=True)
    mfa_req = _make_req("/api/v1/issues", _StubResolver(mfa_ctx))
    assert await get_optional_principal(mfa_req) is None
    with pytest.raises(ProblemException) as exc_mfa:
        await get_principal(mfa_req)
    assert exc_mfa.value.status == 401
    assert exc_mfa.value.code == "MFA_REQUIRED"

    # endpoint.allow_mfa_pending=True + credential_boundary passes both deps cleanly
    boundary = MagicMock()
    bounded_mfa_ctx = replace(mfa_ctx, credential_boundary=boundary)

    def _mfa_ep() -> None:
        return None

    _mfa_ep.allow_mfa_pending = True  # type: ignore[attr-defined]
    ep_req = _make_req("/api/v1/custom-mfa", _StubResolver(bounded_mfa_ctx), endpoint=_mfa_ep)
    assert await get_optional_principal(ep_req) is bounded_mfa_ctx
    assert await get_principal(ep_req) is bounded_mfa_ctx
    assert boundary.validate_request.call_count == 2

    # /api/v1/auth/session allows mfa_pending via path allowlist
    sess_req = _make_req("/api/v1/auth/session", _StubResolver(mfa_ctx))
    assert await get_principal(sess_req) is mfa_ctx

    # 4. PrincipalContext validation, agent/scope classification, and get_principal 401
    from kanban.api.deps import _extract_scope_workspace_header, get_settings  # noqa: PLC0415
    from kanban.settings import Settings  # noqa: PLC0415

    with pytest.raises(ValueError, match="Invalid aal_level"):
        PrincipalContext(principal_id=pid, workspace_id=ws_id, aal_level=9)
    with pytest.raises(TypeError, match="Token scopes must be an iterable"):
        PrincipalContext(principal_id=pid, workspace_id=ws_id, token_scopes=42)  # type: ignore[arg-type]
    list_scoped = PrincipalContext(
        principal_id=pid,
        workspace_id=ws_id,
        token_scopes=["agent:read"],  # type: ignore[arg-type]
    )
    assert list_scoped.token_scopes == ("agent:read",)
    assert list_scoped.is_agent_or_mcp_caller is True
    human_only = PrincipalContext(principal_id=pid, workspace_id=ws_id)
    assert human_only.is_agent_or_mcp_caller is False
    agent_typed = PrincipalContext(principal_id=pid, workspace_id=ws_id, principal_type="AGENT")
    assert agent_typed.is_agent_or_mcp_caller is True

    with pytest.raises(ProblemException) as exc_401:
        await get_principal(empty_req)
    assert exc_401.value.status == 401
    assert exc_401.value.code == "AUTHENTICATION_REQUIRED"

    # Unbounded optional principal branch (213->216) + _extract_scope_workspace_header edge cases
    unbounded_req = _make_req("/api/v1/issues", _StubResolver(human_only))
    assert await get_optional_principal(unbounded_req) is human_only

    no_hdr_scope_req = MagicMock()
    no_hdr_scope_req.scope = {"type": "http"}
    assert _extract_scope_workspace_header(no_hdr_scope_req) is None
    none_headers_req = MagicMock()
    none_headers_req.scope = {"headers": []}
    none_headers_req.headers = None
    assert _extract_scope_workspace_header(none_headers_req) is None

    # get_rls_session without session_factory raises RuntimeError, and get_settings branches
    bare_app_req = MagicMock()
    bare_app_req.app.state = MagicMock(spec=[])
    with pytest.raises(RuntimeError, match="RLS session factory is not configured"):
        async for _ in get_rls_session(bare_app_req, human_only):
            pass

    default_settings = get_settings(bare_app_req)
    assert isinstance(default_settings, Settings)
    custom_settings = Settings()
    bare_app_req.app.state = MagicMock(settings=custom_settings)
    assert get_settings(bare_app_req) is custom_settings
