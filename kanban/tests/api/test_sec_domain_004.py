# Copyright 2026 Kanban Platform Contributors
# Apache-2.0 License. See LICENSE for details.
"""Security regression and non-regression tests for KAN-818 (SEC-DOMAIN-004).

Covers:
1. Authorized Happy-Path Non-Regression (Positive): hybrid search hydration, synaptic
   activation spreading, and HTTP GET /api/v1/search succeed cleanly with Group A
   ALLOW (no DENY) and preserved DTO shapes.
2. Exploit / Bypass Closure (CWE-863):
   - Group A ALLOW + Group B / direct DENY on issue/doc/sticky is denied across
     _hydrate_object_candidates, spread_synaptic_activation, and hybrid search_unified /
     search_issues / search_knowledge (BIT_OR explicit-deny precedence).
   - OBO agent_principal_id intersection rejects targets hidden from delegated agent.
   - CredentialBoundary project_allowlist / capability_mask & ephemeral_project_id enforce
     strict project/capability confinement in hybrid & synaptic results.
   - _execute_hybrid_search_core & spread_synaptic_activation preserve X-KB-Scope-Workspace
     active RLS app.workspace_id without overwriting it to caller.workspace_id.
3. Environment & Mode Compatibility Parity: standalone/production HTTP parity plus
   _resolve_active_workspace_id rls_context / GUC / invalid-UUID / zero-UUID fallbacks.
4. Resource, Concurrency & Boundary Limits: empty inputs, filter_authorized_object_ids
   deduplication, and multi-hop synaptic boundary where hop-1 allowed links to hop-2 denied.
"""

from __future__ import annotations

import base64
import hashlib
import json
import os
import uuid
from dataclasses import dataclass
from typing import TYPE_CHECKING
from unittest.mock import patch

import httpx
import pytest
from sqlalchemy import text
from sqlalchemy.ext.asyncio import create_async_engine

from database.session import RLSContext, RLSSessionFactory
from database.testing.pg_harness import build_dsn
from kanban.api.deps import PrincipalContext
from kanban.api.problems import ProblemException
from kanban.api.v1.schemas.search import IssueSearchRequest, KnowledgeSearchRequest
from kanban.app import create_app
from kanban.auth.sessions.csrf import (
    CSRF_COOKIE_NAME,
    CSRF_HEADER_NAME,
    PRE_SESSION_ID,
    generate_csrf_token,
)
from kanban.security.boundary import CredentialBoundary
from kanban.security.permissions import Capability
from kanban.security.ratelimit.decorator import build_rate_limiter
from kanban.services.search import (
    _decode_board_scan_cursor,
    _hydrate_object_candidates,
    _resolve_active_workspace_id,
    search_issues,
    search_knowledge,
    search_unified,
)
from kanban.services.synaptic_rescorer import (
    SynapticSeed,
    filter_authorized_object_ids,
    spread_synaptic_activation,
)
from kanban.settings import Settings
from kanban.tests.security.helpers import add_role_binding, create_group, rebuild_era

if TYPE_CHECKING:
    from collections.abc import Awaitable, Callable

    from sqlalchemy.ext.asyncio import AsyncEngine, AsyncSession

    from kanban.tests.api.conftest import ApiEnv, SeededUser

pytestmark = pytest.mark.committed_db


@dataclass(frozen=True, slots=True)
class _IssueSeedSpec:
    ws_id: uuid.UUID
    proj_id: uuid.UUID
    ident: str
    seq: int
    summary: str
    desc: str
    creator_id: uuid.UUID


async def _add_group_member(
    session: AsyncSession,
    ws_id: uuid.UUID,
    group_id: uuid.UUID,
    member_id: uuid.UUID,
) -> None:
    """Attach principal to group so principal_group_closure updates via trigger."""
    await session.execute(
        text(
            "INSERT INTO principal_group_edges (member_id, group_id, workspace_id) "
            "VALUES (:mid, :gid, :ws_id)"
        ),
        {"gid": group_id, "mid": member_id, "ws_id": ws_id},
    )


async def _add_acl(
    session: AsyncSession,
    ws_id: uuid.UUID,
    obj_id: uuid.UUID,
    principal_id: uuid.UUID,
    effect: str,
) -> None:
    """Insert ALLOW or DENY VIEW entry into resource_acl_entries."""
    await session.execute(
        text(
            "INSERT INTO resource_acl_entries "
            "(workspace_id, object_id, principal_id, effect, capability_mask) "
            "VALUES (:ws, :oid, :pid, :effect, :mask)"
        ),
        {
            "effect": effect,
            "mask": Capability.VIEW.value,
            "oid": obj_id,
            "pid": principal_id,
            "ws": ws_id,
        },
    )


async def _seed_issue(session: AsyncSession, spec: _IssueSeedSpec) -> uuid.UUID:
    """Register and insert an issue row using project default workflow state/priority."""
    st_id = (
        await session.execute(
            text("SELECT id FROM workflow_states WHERE project_id = :p AND is_default LIMIT 1"),
            {"p": spec.proj_id},
        )
    ).scalar_one()
    pri_id = (
        await session.execute(
            text("SELECT id FROM project_priorities WHERE project_id = :p AND is_default LIMIT 1"),
            {"p": spec.proj_id},
        )
    ).scalar_one()
    iss_id = uuid.uuid4()
    await session.execute(
        text(
            "UPDATE projects SET issue_seq_counter = GREATEST(issue_seq_counter, :seq) "
            "WHERE id = :p"
        ),
        {"p": spec.proj_id, "seq": spec.seq},
    )
    await session.execute(
        text("SELECT register_object('issue'::object_kind, :ws, :proj, :ckey, :title, :cr, :id)"),
        {
            "ckey": f"{spec.ident}-{spec.seq}",
            "cr": spec.creator_id,
            "id": iss_id,
            "proj": spec.proj_id,
            "title": spec.summary,
            "ws": spec.ws_id,
        },
    )
    await session.execute(
        text(
            "INSERT INTO issues (id, object_type, workspace_id, project_id, sequence_id, summary, "
            "description_markdown, state_id, priority_id, created_by_id, original_created_by_id, "
            "board_rank, ancestry_path) "
            "VALUES (:id, 'issue', :ws, :proj, :seq, :summary, :desc, :st, :pri, :cr, :cr, "
            "'a0', 'top')"
        ),
        {
            "cr": spec.creator_id,
            "desc": spec.desc,
            "id": iss_id,
            "pri": pri_id,
            "proj": spec.proj_id,
            "seq": spec.seq,
            "st": st_id,
            "summary": spec.summary,
            "ws": spec.ws_id,
        },
    )
    return iss_id


async def _seed_doc(
    session: AsyncSession,
    ws_proj: tuple[uuid.UUID, uuid.UUID],
    title_and_key: tuple[str, str],
    body: str,
    creator_id: uuid.UUID,
) -> uuid.UUID:
    """Register and insert a doc row."""
    ws_id, proj_id = ws_proj
    title, key = title_and_key
    doc_id = uuid.uuid4()
    await session.execute(
        text("SELECT register_object('doc'::object_kind, :ws, :proj, :ckey, :title, :cr, :id)"),
        {
            "ckey": key,
            "cr": creator_id,
            "id": doc_id,
            "proj": proj_id,
            "title": title,
            "ws": ws_id,
        },
    )
    await session.execute(
        text(
            "INSERT INTO docs (id, object_type, workspace_id, project_id, title, "
            "body_markdown, hierarchy_path) "
            "VALUES (:id, 'doc', :ws, :proj, :title, :body, 'top')"
        ),
        {"body": body, "id": doc_id, "proj": proj_id, "title": title, "ws": ws_id},
    )
    return doc_id


async def _seed_embedding(
    session: AsyncSession,
    ws_proj: tuple[uuid.UUID, uuid.UUID],
    obj: tuple[uuid.UUID, str],
    vec: list[float],
) -> None:
    """Insert an embedding row for hybrid vector recall."""
    ws_id, proj_id = ws_proj
    obj_id, obj_type = obj
    await session.execute(
        text(
            "INSERT INTO object_embeddings (object_id, object_type, chunk_index, "
            "workspace_id, project_id, content_sha256, model_id, embedding) "
            "VALUES (:oid, :otype, 0, :ws, :proj, :sha, 'fixture-bge-small-en-v1.5', :emb)"
        ),
        {
            "emb": str(vec),
            "oid": obj_id,
            "otype": obj_type,
            "proj": proj_id,
            "sha": hashlib.sha256(obj_id.bytes).digest(),
            "ws": ws_id,
        },
    )


async def _link_objects(
    session: AsyncSession,
    ws_id: uuid.UUID,
    endpoints: tuple[tuple[uuid.UUID, str], tuple[uuid.UUID, str]],
    creator_id: uuid.UUID,
    *,
    link_type: str = "VERIFIED_BY_DOC",
) -> None:
    """Create an ACTIVE link between two objects."""
    (src_id, src_type), (tgt_id, tgt_type) = endpoints
    await session.execute(
        text(
            "INSERT INTO object_links (id, workspace_id, source_id, source_type, "
            "target_id, target_type, link_type, link_state, source_key_snapshot, "
            "target_key_snapshot, created_by_id) "
            "VALUES (:id, :ws, :src, CAST(:st AS object_kind), :tgt, CAST(:tt AS object_kind), "
            "CAST(:lt AS link_kind), 'ACTIVE', '', '', :cr)"
        ),
        {
            "cr": creator_id,
            "id": uuid.uuid4(),
            "lt": link_type,
            "src": src_id,
            "st": src_type,
            "tgt": tgt_id,
            "tt": tgt_type,
            "ws": ws_id,
        },
    )


async def _seed_second_workspace_target(
    session: AsyncSession,
) -> tuple[uuid.UUID, str, uuid.UUID, uuid.UUID, uuid.UUID]:
    """Provision a second workspace with a local user, project, issue, linked doc, & embedding."""
    ws2_id = uuid.uuid4()
    ws2_slug = f"ws2-{ws2_id.hex[:8]}"
    u2_id = uuid.uuid4()
    proj2_id = uuid.uuid4()
    await session.execute(
        text("INSERT INTO workspaces (id, slug, name) VALUES (:id, :slug, 'Scoped Workspace')"),
        {"id": ws2_id, "slug": ws2_slug},
    )
    await session.execute(
        text(
            "INSERT INTO principals (id, principal_type, workspace_id, display_name, status) "
            "VALUES (:id, 'USER', :ws_id, 'WS2 Searcher', 'ACTIVE')"
        ),
        {"id": u2_id, "ws_id": ws2_id},
    )
    await session.execute(
        text(
            "SELECT register_object("
            "'user'::object_kind, :ws_id, NULL, :ckey, 'WS2 Searcher', :u, :u)"
        ),
        {"ckey": f"usr-{u2_id.hex}", "u": u2_id, "ws_id": ws2_id},
    )
    await session.execute(
        text(
            "INSERT INTO users (id, object_type, principal_type, workspace_id, email) "
            "VALUES (:id, 'user', 'USER', :ws_id, 'ws2searcher@example.com')"
        ),
        {"id": u2_id, "ws_id": ws2_id},
    )
    await add_role_binding(session, ws2_id, u2_id, role="WORKSPACE_ADMIN", scope_type="workspace")
    await session.execute(
        text(
            "SELECT register_object("
            "'project'::object_kind, :ws_id, NULL, 'WSC', 'WS2 Proj', :u, :pid)"
        ),
        {"pid": proj2_id, "u": u2_id, "ws_id": ws2_id},
    )
    await session.execute(
        text(
            "INSERT INTO projects (id, object_type, workspace_id, identifier, name) "
            "VALUES (:id, 'project', :ws_id, 'WSC', 'WS2 Proj')"
        ),
        {"id": proj2_id, "ws_id": ws2_id},
    )
    iss2_id = await _seed_issue(
        session,
        _IssueSeedSpec(
            ws_id=ws2_id,
            proj_id=proj2_id,
            ident="WSC",
            seq=1,
            summary="WorkspaceTwo Hybrid Target",
            desc="Scoped tenant issue vector hit",
            creator_id=u2_id,
        ),
    )
    doc2_id = await _seed_doc(
        session,
        (ws2_id, proj2_id),
        ("WorkspaceTwo Linked Doc", "docs/ws2/runbook"),
        "Scoped doc reachable via synaptic spreading",
        u2_id,
    )
    await _link_objects(session, ws2_id, ((iss2_id, "issue"), (doc2_id, "doc")), u2_id)
    vec = [0.0] * 384
    vec[0] = 1.0
    await _seed_embedding(session, (ws2_id, proj2_id), (iss2_id, "issue"), vec)
    await rebuild_era(session, ws2_id)
    return ws2_id, ws2_slug, u2_id, iss2_id, doc2_id


async def test_sec_domain_004_authorized_happy_path_hybrid_and_synaptic(
    api_env: ApiEnv,
    make_user: Callable[..., Awaitable[SeededUser]],
    make_project: Callable[..., Awaitable[uuid.UUID]],
    as_principal: Callable[..., httpx.AsyncClient],
) -> None:
    """Case 1: Authorized caller with Group ALLOW (no DENY) gets hybrid & synaptic hits."""
    admin = await make_user("dom4_admin_pos", workspace_role="WORKSPACE_ADMIN")
    reader = await make_user("dom4_reader_pos")
    proj_id = await make_project("DMP", created_by=admin, roles={admin: "PROJECT_ADMIN"})
    ws_id = api_env.workspace_id

    grp_allow = await create_group(api_env.seed, ws_id, name="dom4_pos_allow")
    await _add_group_member(api_env.seed, ws_id, grp_allow, reader.id)

    iss_id = await _seed_issue(
        api_env.seed,
        _IssueSeedSpec(
            ws_id=ws_id,
            proj_id=proj_id,
            ident="DMP",
            seq=1,
            summary="Group Allowed Feature Spec",
            desc="Authorized alpha signal content",
            creator_id=admin.id,
        ),
    )
    doc_id = await _seed_doc(
        api_env.seed,
        (ws_id, proj_id),
        ("Linked Architecture Runbook", "docs/dmp/runbook"),
        "Authorized neighbor document",
        admin.id,
    )
    await _add_acl(api_env.seed, ws_id, iss_id, grp_allow, "ALLOW")
    await _add_acl(api_env.seed, ws_id, doc_id, grp_allow, "ALLOW")
    await _link_objects(api_env.seed, ws_id, ((iss_id, "issue"), (doc_id, "doc")), admin.id)

    vec = [0.0] * 384
    vec[0] = 1.0
    await _seed_embedding(api_env.seed, (ws_id, proj_id), (iss_id, "issue"), vec)
    await rebuild_era(api_env.seed, ws_id)
    await api_env.seed.commit()

    caller = PrincipalContext(principal_id=reader.id, workspace_id=ws_id, token_scopes=("session",))
    with patch("kanban.services.search._get_query_embedding", return_value=vec):
        res = await search_unified(api_env.seed, caller, query="unrelatedvector", mode="hybrid")
        assert res.executed_mode == "hybrid"
        returned = {it.id for it in res.items}
        assert {iss_id, doc_id}.issubset(returned)

        client = as_principal(reader)
        http_res = await client.get(
            "/api/v1/search", params={"q": "unrelatedvector", "mode": "hybrid"}
        )
        assert http_res.status_code == 200
        http_ids = {uuid.UUID(item["id"]) for item in http_res.json()["items"]}
        assert {iss_id, doc_id}.issubset(http_ids)

    # Compatibility check: _hydrate_object_candidates without caller still succeeds under RLS
    await api_env.seed.execute(
        text("SELECT set_config('app.principal_id', :pid, true)"), {"pid": str(reader.id)}
    )
    hydrated_no_caller = await _hydrate_object_candidates(
        api_env.seed, ws_id, [iss_id, doc_id], ["issue", "doc"]
    )
    assert set(hydrated_no_caller.keys()) == {iss_id, doc_id}


async def _assert_ws2_scoped_search(
    pg_worker_db: AsyncEngine,
    caller_ws_id: uuid.UUID,
    ws2_target: tuple[uuid.UUID, uuid.UUID, uuid.UUID, uuid.UUID],
    vec: list[float],
) -> None:
    """Verify _execute_hybrid_search_core & spread_synaptic_activation keep app.workspace_id."""
    ws2_id, ws2_user_id, ws2_iss_id, ws2_doc_id = ws2_target
    db_name = pg_worker_db.url.database or "kanban_test_master"
    socket_dir = os.environ.get("KB_TEST_PGHOST", "/tmp/kb-pgsock")
    app_engine = create_async_engine(
        build_dsn(database=db_name, host=socket_dir, user="kanban_app"),
        pool_size=2,
        max_overflow=0,
    )
    try:
        rls_factory = RLSSessionFactory(app_engine)
        rls_ctx = RLSContext(
            principal_id=ws2_user_id, workspace_id=ws2_id, token_scopes=("session",)
        )
        caller_mismatched_ws = PrincipalContext(
            principal_id=ws2_user_id, workspace_id=caller_ws_id, token_scopes=("session",)
        )
        async with rls_factory.session(rls_ctx) as rls_session:
            with patch("kanban.services.search._get_query_embedding", return_value=vec):
                ws2_res = await search_unified(
                    rls_session, caller_mismatched_ws, query="WorkspaceTwo", mode="hybrid"
                )
            ws2_ids = {it.id for it in ws2_res.items}
            assert {ws2_iss_id, ws2_doc_id}.issubset(ws2_ids)
            current_ws_guc = await rls_session.scalar(
                text("SELECT current_setting('app.workspace_id', true)")
            )
            assert current_ws_guc == str(ws2_id)
    finally:
        await app_engine.dispose()


async def _assert_scoped_callers(
    session: AsyncSession,
    callers: tuple[PrincipalContext, ...],
    open_id: uuid.UUID,
    denied_ids: set[uuid.UUID],
    vec: list[float],
) -> None:
    """Assert OBO, CredentialBoundary, and ephemeral callers only retrieve open_id."""
    for scoped_caller in callers:
        with patch("kanban.services.search._get_query_embedding", return_value=vec):
            scoped_res = await search_unified(session, scoped_caller, query="Anchor", mode="hybrid")
        scoped_ids = {it.id for it in scoped_res.items}
        assert open_id in scoped_ids
        assert scoped_ids.isdisjoint(denied_ids)


async def test_sec_domain_004_exploit_closure_explicit_deny_obo_boundary_and_workspace(
    api_env: ApiEnv,
    pg_worker_db: AsyncEngine,
    make_user: Callable[..., Awaitable[SeededUser]],
    make_project: Callable[..., Awaitable[uuid.UUID]],
) -> None:
    """Case 2: Close Group A ALLOW + Group B DENY bypass, OBO/Boundary, and ws overwrite."""
    admin = await make_user("dom4_admin_sec", workspace_role="WORKSPACE_ADMIN")
    attacker = await make_user("dom4_attacker")
    agent_bot = await make_user("dom4_agent")

    proj_open = await make_project("OPN", created_by=admin, roles={admin: "PROJECT_ADMIN"})
    proj_priv = await make_project("PRV", created_by=admin, roles={admin: "PROJECT_ADMIN"})
    ws_id = api_env.workspace_id

    grp_allow = await create_group(api_env.seed, ws_id, name="grp_allow_view")
    grp_deny = await create_group(api_env.seed, ws_id, name="grp_deny_view")
    await _add_group_member(api_env.seed, ws_id, grp_allow, attacker.id)
    await _add_group_member(api_env.seed, ws_id, grp_deny, attacker.id)

    open_iss_id = await _seed_issue(
        api_env.seed,
        _IssueSeedSpec(
            ws_id=ws_id,
            proj_id=proj_open,
            ident="OPN",
            seq=1,
            summary="Open Anchor Issue",
            desc="Public anchor signal",
            creator_id=admin.id,
        ),
    )
    denied_iss_id = await _seed_issue(
        api_env.seed,
        _IssueSeedSpec(
            ws_id=ws_id,
            proj_id=proj_priv,
            ident="PRV",
            seq=1,
            summary="Classified Executive Brief",
            desc="TopSecretVectorPayload should never leak",
            creator_id=admin.id,
        ),
    )
    denied_doc_id = await _seed_doc(
        api_env.seed,
        (ws_id, proj_priv),
        ("Vault Root Key Material", "docs/prv/root-keys"),
        "Explicitly denied neighbor secret",
        admin.id,
    )

    # Attacker has ALLOW via grp_allow AND DENY via grp_deny / direct DENY
    await _add_acl(api_env.seed, ws_id, open_iss_id, attacker.id, "ALLOW")
    await _add_acl(api_env.seed, ws_id, open_iss_id, agent_bot.id, "ALLOW")
    await _add_acl(api_env.seed, ws_id, denied_iss_id, grp_allow, "ALLOW")
    await _add_acl(api_env.seed, ws_id, denied_iss_id, grp_deny, "DENY")
    await _add_acl(api_env.seed, ws_id, denied_doc_id, grp_allow, "ALLOW")
    await _add_acl(api_env.seed, ws_id, denied_doc_id, attacker.id, "DENY")

    # Link open_iss_id -> denied_doc_id for synaptic spread oracle test
    await _link_objects(
        api_env.seed, ws_id, ((open_iss_id, "issue"), (denied_doc_id, "doc")), admin.id
    )

    vec = [0.0] * 384
    vec[0] = 1.0
    await _seed_embedding(api_env.seed, (ws_id, proj_open), (open_iss_id, "issue"), vec)
    await _seed_embedding(api_env.seed, (ws_id, proj_priv), (denied_iss_id, "issue"), vec)
    await _seed_embedding(api_env.seed, (ws_id, proj_priv), (denied_doc_id, "doc"), vec)

    # Seed second workspace for X-KB-Scope-Workspace non-overwrite verification
    ws2_id, _, ws2_user_id, ws2_iss_id, ws2_doc_id = await _seed_second_workspace_target(
        api_env.seed
    )
    await api_env.seed.commit()

    caller_attacker = PrincipalContext(
        principal_id=attacker.id, workspace_id=ws_id, token_scopes=("session",)
    )

    # 1. Explicit-deny BIT_OR check on _hydrate_object_candidates & spread_synaptic_activation
    hydrated = await _hydrate_object_candidates(
        api_env.seed,
        ws_id,
        [open_iss_id, denied_iss_id, denied_doc_id],
        ["issue", "doc"],
        caller=caller_attacker,
    )
    assert set(hydrated.keys()) == {open_iss_id}

    seeds = [
        SynapticSeed(
            object_id=open_iss_id,
            object_type="issue",
            score=5.0,
            key="OPN-1",
            title="Open Anchor Issue",
            had_semantic_match=True,
            had_lexical_match=True,
        )
    ]
    syn = await spread_synaptic_activation(api_env.seed, caller_attacker, seeds, ws_id, max_hops=2)
    assert denied_doc_id not in syn

    with patch("kanban.services.search._get_query_embedding", return_value=vec):
        res_uni = await search_unified(
            api_env.seed, caller_attacker, query="TopSecretVectorPayload", mode="hybrid"
        )
        assert {it.id for it in res_uni.items}.isdisjoint({denied_iss_id, denied_doc_id})

        res_iss = await search_issues(
            api_env.seed,
            caller_attacker,
            IssueSearchRequest(query="Classified", mode="hybrid"),
        )
        assert {it.id for it in res_iss.items}.isdisjoint({denied_iss_id, denied_doc_id})

        res_know = await search_knowledge(
            api_env.seed,
            caller_attacker,
            KnowledgeSearchRequest(query="Vault", mode="hybrid"),
        )
        assert {it.id for it in res_know.items}.isdisjoint({denied_iss_id, denied_doc_id})

    # 2. OBO agent intersection & CredentialBoundary / ephemeral project confinement
    # Admin holds VIEW on both proj_open & proj_priv, while agent_bot only holds VIEW on open_iss_id
    caller_obo = PrincipalContext(
        principal_id=admin.id,
        workspace_id=ws_id,
        agent_principal_id=agent_bot.id,
        token_scopes=("session",),
    )
    assert await _hydrate_object_candidates(
        api_env.seed, ws_id, [open_iss_id, denied_iss_id], ["issue"], caller=caller_obo
    ) == {
        open_iss_id: (
            await _hydrate_object_candidates(
                api_env.seed, ws_id, [open_iss_id], ["issue"], caller=caller_obo
            )
        )[open_iss_id]
    }

    boundary = CredentialBoundary(
        scope_tier="project",
        surface="agent",
        workspace_allowlist=frozenset({ws_id}),
        project_allowlist=frozenset({proj_open}),
        capability_mask=Capability.VIEW.value,
    )
    caller_bounded = PrincipalContext(
        principal_id=admin.id,
        workspace_id=ws_id,
        token_scopes=("agent:read",),
        credential_boundary=boundary,
    )
    caller_ephemeral = PrincipalContext(
        principal_id=admin.id,
        workspace_id=ws_id,
        token_scopes=("write",),
        ephemeral_project_id=proj_open,
    )
    await _assert_scoped_callers(
        api_env.seed,
        (caller_obo, caller_bounded, caller_ephemeral),
        open_iss_id,
        {denied_iss_id, denied_doc_id},
        vec,
    )

    # 3. X-KB-Scope-Workspace: active RLS workspace_id is honored and NOT overwritten
    await _assert_ws2_scoped_search(
        pg_worker_db, ws_id, (ws2_id, ws2_user_id, ws2_iss_id, ws2_doc_id), vec
    )


async def test_sec_domain_004_mode_parity_standalone_production_and_guc_fallback(
    api_env: ApiEnv,
    pg_worker_db: AsyncEngine,
    make_user: Callable[..., Awaitable[SeededUser]],
    make_project: Callable[..., Awaitable[uuid.UUID]],
) -> None:
    """Case 3: Standalone/production HTTP hybrid parity and _resolve_active_workspace_id edges."""
    admin = await make_user("dom4_mode_admin", workspace_role="WORKSPACE_ADMIN")
    viewer = await make_user("dom4_mode_viewer")
    proj_id = await make_project("MOD", created_by=admin, roles={admin: "PROJECT_ADMIN"})
    ws_id = api_env.workspace_id

    grp_allow = await create_group(api_env.seed, ws_id, name="dom4_mode_allow")
    grp_deny = await create_group(api_env.seed, ws_id, name="dom4_mode_deny")
    await _add_group_member(api_env.seed, ws_id, grp_allow, viewer.id)
    await _add_group_member(api_env.seed, ws_id, grp_deny, viewer.id)

    ok_id = await _seed_issue(
        api_env.seed,
        _IssueSeedSpec(
            ws_id=ws_id,
            proj_id=proj_id,
            ident="MOD",
            seq=1,
            summary="ModeParityAllowedIssue",
            desc="Visible under standalone and production",
            creator_id=admin.id,
        ),
    )
    denied_id = await _seed_issue(
        api_env.seed,
        _IssueSeedSpec(
            ws_id=ws_id,
            proj_id=proj_id,
            ident="MOD",
            seq=2,
            summary="ModeParityDeniedIssue",
            desc="Hidden under standalone and production",
            creator_id=admin.id,
        ),
    )
    await _add_acl(api_env.seed, ws_id, ok_id, grp_allow, "ALLOW")
    await _add_acl(api_env.seed, ws_id, denied_id, grp_allow, "ALLOW")
    await _add_acl(api_env.seed, ws_id, denied_id, grp_deny, "DENY")

    vec = [0.0] * 384
    vec[0] = 1.0
    await _seed_embedding(api_env.seed, (ws_id, proj_id), (ok_id, "issue"), vec)
    await _seed_embedding(api_env.seed, (ws_id, proj_id), (denied_id, "issue"), vec)
    await rebuild_era(api_env.seed, ws_id)
    await api_env.seed.commit()

    class _StaticResolver:
        def __init__(self, principal: PrincipalContext) -> None:
            self.principal = principal

        async def resolve(self, request: object) -> PrincipalContext:
            del request
            return self.principal

    db_name = pg_worker_db.url.database or "kanban_test_master"
    socket_dir = os.environ.get("KB_TEST_PGHOST", "/tmp/kb-pgsock")
    app_engine = create_async_engine(
        build_dsn(database=db_name, host=socket_dir, user="kanban_app"),
        pool_size=2,
        max_overflow=0,
    )
    try:
        for mode in ("standalone", "production"):
            settings = Settings(
                deployment_mode=mode,
                public_base_url="https://kanban.example",
                standalone_cleartext_hosts=frozenset({"localhost", "127.0.0.1", "testserver"}),
            )
            app = create_app(settings)
            app.state.session_factory = RLSSessionFactory(app_engine)
            app.state.rate_limiter = build_rate_limiter(engine=app_engine)
            app.state.principal_resolver = _StaticResolver(
                PrincipalContext(principal_id=viewer.id, workspace_id=ws_id, token_scopes=("read",))
            )
            csrf = generate_csrf_token(PRE_SESSION_ID, b"\x00" * 32)
            async with httpx.AsyncClient(
                transport=httpx.ASGITransport(app=app),
                base_url="http://testserver",
                headers={CSRF_HEADER_NAME: csrf},
                cookies={CSRF_COOKIE_NAME: csrf},
            ) as client:
                with patch("kanban.services.search._get_query_embedding", return_value=vec):
                    resp = await client.get(
                        "/api/v1/search", params={"q": "ModeParity", "mode": "hybrid"}
                    )
                assert resp.status_code == 200
                ids = {uuid.UUID(item["id"]) for item in resp.json()["items"]}
                assert ok_id in ids
                assert denied_id not in ids
    finally:
        await app_engine.dispose()

    # _resolve_active_workspace_id GUC, invalid-UUID, and zero-UUID fallback paths
    dummy_caller = PrincipalContext(
        principal_id=viewer.id, workspace_id=uuid.uuid4(), token_scopes=("read",)
    )
    guc_ws = uuid.uuid4()
    await api_env.seed.execute(
        text("SELECT set_config('app.workspace_id', :ws, true)"), {"ws": str(guc_ws)}
    )
    assert await _resolve_active_workspace_id(api_env.seed, dummy_caller) == guc_ws

    await api_env.seed.execute(text("SELECT set_config('app.workspace_id', 'bad-uuid', true)"))
    assert (
        await _resolve_active_workspace_id(api_env.seed, dummy_caller) == dummy_caller.workspace_id
    )

    await api_env.seed.execute(
        text("SELECT set_config('app.workspace_id', :zero_ws, true)"),
        {"zero_ws": str(uuid.UUID(int=0))},
    )
    assert (
        await _resolve_active_workspace_id(api_env.seed, dummy_caller) == dummy_caller.workspace_id
    )


async def test_sec_domain_004_boundaries_multihop_empty_inputs_and_dedup(
    api_env: ApiEnv,
    make_user: Callable[..., Awaitable[SeededUser]],
    make_project: Callable[..., Awaitable[uuid.UUID]],
) -> None:
    """Case 4: Empty inputs, multi-hop deny isolation, and empty token_scopes fail-closed."""
    admin = await make_user("dom4_bnd_admin", workspace_role="WORKSPACE_ADMIN")
    member = await make_user("dom4_bnd_member")
    proj_id = await make_project("BND", created_by=admin, roles={admin: "PROJECT_ADMIN"})
    ws_id = api_env.workspace_id

    grp_allow = await create_group(api_env.seed, ws_id, name="dom4_bnd_allow")
    grp_deny = await create_group(api_env.seed, ws_id, name="dom4_bnd_deny")
    await _add_group_member(api_env.seed, ws_id, grp_allow, member.id)
    await _add_group_member(api_env.seed, ws_id, grp_deny, member.id)

    seed_iss = await _seed_issue(
        api_env.seed,
        _IssueSeedSpec(
            ws_id=ws_id,
            proj_id=proj_id,
            ident="BND",
            seq=1,
            summary="Hop0 Seed",
            desc="Allowed seed",
            creator_id=admin.id,
        ),
    )
    hop1_iss = await _seed_issue(
        api_env.seed,
        _IssueSeedSpec(
            ws_id=ws_id,
            proj_id=proj_id,
            ident="BND",
            seq=2,
            summary="Hop1 Allowed Issue",
            desc="Allowed hop1",
            creator_id=admin.id,
        ),
    )
    hop2_doc_denied = await _seed_doc(
        api_env.seed,
        (ws_id, proj_id),
        ("Hop2 Denied Doc", "docs/bnd/hop2"),
        "Denied hop2",
        admin.id,
    )

    await _add_acl(api_env.seed, ws_id, seed_iss, grp_allow, "ALLOW")
    await _add_acl(api_env.seed, ws_id, hop1_iss, grp_allow, "ALLOW")
    await _add_acl(api_env.seed, ws_id, hop2_doc_denied, grp_allow, "ALLOW")
    await _add_acl(api_env.seed, ws_id, hop2_doc_denied, grp_deny, "DENY")

    await _link_objects(
        api_env.seed,
        ws_id,
        ((seed_iss, "issue"), (hop1_iss, "issue")),
        admin.id,
        link_type="BLOCKS",
    )
    await _link_objects(
        api_env.seed, ws_id, ((hop1_iss, "issue"), (hop2_doc_denied, "doc")), admin.id
    )
    await rebuild_era(api_env.seed, ws_id)
    await api_env.seed.commit()

    caller_member = PrincipalContext(
        principal_id=member.id, workspace_id=ws_id, token_scopes=("read",)
    )
    assert await _hydrate_object_candidates(api_env.seed, ws_id, [], ["issue"]) == {}
    assert await filter_authorized_object_ids(api_env.seed, caller_member, []) == set()

    # Duplicate input IDs deduplicate cleanly and enforce explicit-deny on hop2_doc_denied
    allowed_set = await filter_authorized_object_ids(
        api_env.seed, caller_member, [seed_iss, seed_iss, hop1_iss, hop2_doc_denied]
    )
    assert allowed_set == {seed_iss, hop1_iss}

    # Empty token_scopes fail closed (Capability.NONE)
    no_scope_caller = PrincipalContext(principal_id=member.id, workspace_id=ws_id, token_scopes=())
    assert await filter_authorized_object_ids(api_env.seed, no_scope_caller, [seed_iss]) == set()

    # 2-hop synaptic activation includes hop1_iss but stops before hop2_doc_denied
    seeds = [
        SynapticSeed(
            object_id=seed_iss,
            object_type="issue",
            score=10.0,
            key="BND-1",
            title="Hop0 Seed",
            had_semantic_match=True,
            had_lexical_match=True,
        )
    ]
    syn = await spread_synaptic_activation(api_env.seed, caller_member, seeds, ws_id, max_hops=2)
    assert hop1_iss in syn
    assert hop2_doc_denied not in syn

    # Board triage empty-query pagination + cursor boundary checks
    caller_admin = PrincipalContext(
        principal_id=admin.id, workspace_id=ws_id, token_scopes=("session",)
    )
    p1 = await search_issues(
        api_env.seed, caller_admin, IssueSearchRequest(query="", project="BND", limit=1)
    )
    assert p1.next_cursor is not None
    p2 = await search_issues(
        api_env.seed,
        caller_admin,
        IssueSearchRequest(query="", project="BND", limit=1, cursor=p1.next_cursor),
    )
    assert len(p2.items) == 1
    assert p2.items[0].id != p1.items[0].id
    for bad_cur in ("not-base64!", "e30"):
        with pytest.raises(ProblemException):
            _decode_board_scan_cursor(bad_cur, "hash-a")
    for bad_pkt in (
        {"k": [1], "i": uuid.uuid4().hex, "q": "hash-a", "s": "sig"},
        {"k": [1, "bad", 0, "a", 1], "i": uuid.uuid4().hex, "q": "hash-a", "s": "sig"},
        {"k": [1, 0, 0, "a", 1], "i": uuid.uuid4().hex, "q": "hash-a", "s": "wrongsig"},
    ):
        raw_tok = base64.urlsafe_b64encode(json.dumps(bad_pkt).encode()).decode("ascii").rstrip("=")
        with pytest.raises(ProblemException):
            _decode_board_scan_cursor(raw_tok, "hash-a")
    with pytest.raises(ProblemException):
        _decode_board_scan_cursor(p1.next_cursor, "wrong-query-hash")
