# Copyright 2026 Kanban Platform Contributors
# Apache-2.0 License. See LICENSE for details.
"""Security regression and non-regression tests for KAN-789 (SEC-DBRLS-009, CWE-639).

Covers all 4 mandatory test categories at the database, RLS, and scaffold layers:
1. Authorized Happy-Path Non-Regression (Positive)
2. Exploit / Bypass Closure (Cross-tenant app.workspace_id switch & low-priv writes)
3. Environment & Mode Compatibility Parity (scaffold TENANT_UP_TEMPLATE, SERVER_ADMIN, system hooks)
4. Resource, Concurrency & Boundary Limits (kb_auth_can_access_workspace, SAVEPOINT isolation)
"""

from __future__ import annotations

import hashlib
import uuid
from typing import TYPE_CHECKING, Any

import pytest
from sqlalchemy import text
from sqlalchemy.exc import DBAPIError

from database.migrations.scaffold import TENANT_UP_TEMPLATE
from database.rls.context import RLSContext, bind_rls_context
from database.tests.test_p1_14_rls_policies import (
    _create_project,
    _create_user,
    _create_workspace,
)

if TYPE_CHECKING:
    from sqlalchemy.ext.asyncio import AsyncSession
    from sqlalchemy.sql.elements import TextClause


async def _seed_tenant_bundle(session: AsyncSession, tag: str) -> dict[str, Any]:
    """Seed one workspace with admin, project admin, viewer, project, and target tables."""
    ws_id = await _create_workspace(session, f"dbrls009-{tag}-{uuid.uuid4().hex[:6]}")
    _, ws_admin = await _create_user(session, ws_id, f"wsadmin-{tag}")
    _, proj_admin = await _create_user(session, ws_id, f"projadmin-{tag}")
    _, viewer = await _create_user(session, ws_id, f"viewer-{tag}")

    await session.execute(
        text(
            "INSERT INTO role_bindings (workspace_id, principal_id, role, scope_type, project_id) "
            "VALUES (:ws, :pid, 'WORKSPACE_ADMIN', 'workspace', NULL)"
        ),
        {"ws": ws_id, "pid": ws_admin},
    )

    proj_ident = f"P9{uuid.uuid4().hex[:4].upper()}"
    proj_id, st_id, pr_id = await _create_project(session, ws_id, proj_admin, proj_ident)
    await session.execute(
        text(
            "INSERT INTO role_bindings (workspace_id, principal_id, role, scope_type, project_id) "
            "VALUES (:ws, :pid, 'PROJECT_ADMIN', 'project', :proj)"
        ),
        {"ws": ws_id, "pid": proj_admin, "proj": proj_id},
    )
    await session.execute(
        text(
            "INSERT INTO role_bindings (workspace_id, principal_id, role, scope_type, project_id) "
            "VALUES (:ws, :pid, 'VIEWER', 'project', :proj)"
        ),
        {"ws": ws_id, "pid": viewer, "proj": proj_id},
    )

    # Issue for destructive confirmation token + workflow hook invocation
    issue_id = uuid.uuid4()
    await session.execute(
        text("UPDATE projects SET issue_seq_counter = 1 WHERE id = :proj"),
        {"proj": proj_id},
    )
    await session.execute(
        text(
            "SELECT register_object("
            "  'issue'::object_kind, :ws, :proj, :key, 'Test issue', :pid, :oid"
            ")"
        ),
        {
            "ws": ws_id,
            "proj": proj_id,
            "key": f"{proj_ident}-1",
            "pid": proj_admin,
            "oid": issue_id,
        },
    )
    await session.execute(
        text(
            "INSERT INTO issues ("
            "  id, workspace_id, project_id, sequence_id, state_id, priority_id,"
            "  summary, created_by_id, board_rank"
            ") VALUES (:id, :ws, :proj, 1, :st, :pr, 'Test issue', :pid, '0|hzzzzz:')"
        ),
        {
            "id": issue_id,
            "ws": ws_id,
            "proj": proj_id,
            "st": st_id,
            "pr": pr_id,
            "pid": proj_admin,
        },
    )

    # 1. project_repo_binding + scm_webhook_deliveries + commit_attestations
    repo_id = uuid.uuid4()
    await session.execute(
        text(
            "INSERT INTO project_repo_bindings ("
            "  id, workspace_id, project_id, slug, remote_url, access_mode, created_by"
            ") VALUES ("
            "  :id, :ws, :proj, :slug, 'https://git.example.com/repo.git', 'bare_git_tools', :pid"
            ")"
        ),
        {
            "id": repo_id,
            "ws": ws_id,
            "proj": proj_id,
            "slug": f"repo-{repo_id.hex[:6]}",
            "pid": proj_admin,
        },
    )
    scm_deliv_id = uuid.uuid4()
    await session.execute(
        text(
            "INSERT INTO scm_webhook_deliveries ("
            "  id, workspace_id, repo_binding_id, provider, delivery_id, event_type, payload_sha256"
            ") VALUES (:id, :ws, :repo, 'github', :del_id, 'push', :sha)"
        ),
        {
            "id": scm_deliv_id,
            "ws": ws_id,
            "repo": repo_id,
            "del_id": f"del-{scm_deliv_id.hex[:8]}",
            "sha": hashlib.sha256(b"payload").hexdigest(),
        },
    )
    att_id = uuid.uuid4()
    await session.execute(
        text(
            "INSERT INTO commit_attestations ("
            "  id, workspace_id, repo_binding_id, commit_sha, sig_scheme,"
            "  signer_identity, key_fingerprint, verified"
            ") VALUES (:id, :ws, :repo, :sha, 'ssh', 'ci@example.com', 'SHA256:test', true)"
        ),
        {"id": att_id, "ws": ws_id, "repo": repo_id, "sha": "a" * 40},
    )

    # 2. webhook_subscriptions (workspace-wide + project-scoped) + webhook_deliveries
    ws_wh_id = uuid.uuid4()
    await session.execute(
        text(
            "INSERT INTO webhook_subscriptions ("
            "  id, workspace_id, project_id, target_url, events, secret_ciphertext, created_by"
            ") VALUES ("
            "  :id, :ws, NULL, 'https://hooks.example.com/ws', ARRAY['issue.*'], :ct, :pid"
            ")"
        ),
        {"id": ws_wh_id, "ws": ws_id, "ct": b"\x01\x02secret", "pid": ws_admin},
    )
    proj_wh_id = uuid.uuid4()
    await session.execute(
        text(
            "INSERT INTO webhook_subscriptions ("
            "  id, workspace_id, project_id, target_url, events, secret_ciphertext, created_by"
            ") VALUES ("
            "  :id, :ws, :proj, 'https://hooks.example.com/proj', ARRAY['issue.*'], :ct, :pid"
            ")"
        ),
        {
            "id": proj_wh_id,
            "ws": ws_id,
            "proj": proj_id,
            "ct": b"\x03\x04secret",
            "pid": proj_admin,
        },
    )
    wh_deliv_ws_id = uuid.uuid4()
    await session.execute(
        text(
            "INSERT INTO webhook_deliveries ("
            "  id, workspace_id, subscription_id, event_topic, status"
            ") VALUES (:id, :ws, :sub, 'issue.created', 'pending')"
        ),
        {"id": wh_deliv_ws_id, "ws": ws_id, "sub": ws_wh_id},
    )
    wh_deliv_proj_id = uuid.uuid4()
    await session.execute(
        text(
            "INSERT INTO webhook_deliveries ("
            "  id, workspace_id, subscription_id, event_topic, status"
            ") VALUES (:id, :ws, :sub, 'issue.created', 'pending')"
        ),
        {"id": wh_deliv_proj_id, "ws": ws_id, "sub": proj_wh_id},
    )

    # 3. destructive_confirmation_tokens
    dest_tok_id = uuid.uuid4()
    await session.execute(
        text(
            "INSERT INTO destructive_confirmation_tokens ("
            "  id, workspace_id, token_sha256, caller_principal_id, target_object_id,"
            "  target_object_type, mode, blast_hash, confirm_phrase, blast_summary_json,"
            "  expires_at"
            ") VALUES ("
            "  :id, :ws, :sha, :pid, :target, 'issue', 'trash', :bhash, 'DELETE',"
            "  '{\"count\": 1}'::jsonb, clock_timestamp() + interval '120 seconds'"
            ")"
        ),
        {
            "id": dest_tok_id,
            "ws": ws_id,
            "sha": hashlib.sha256(f"dtok-{ws_id}".encode()).digest(),
            "pid": proj_admin,
            "target": issue_id,
            "bhash": "b" * 64,
        },
    )

    # 4. import_entity_mappings
    imp_src = f"src-{uuid.uuid4().hex[:8]}"
    await session.execute(
        text(
            "INSERT INTO import_entity_mappings ("
            "  workspace_id, source_system, source_kind, source_id, target_id, source_sha256"
            ") VALUES (:ws, 'plane', 'issue', :sid, :tid, :sha)"
        ),
        {
            "ws": ws_id,
            "sid": imp_src,
            "tid": issue_id,
            "sha": hashlib.sha256(b"imp").digest(),
        },
    )

    # 5. default_workflow_hooks (workspace + system)
    ws_hook_id = uuid.uuid4()
    await session.execute(
        text(
            "INSERT INTO default_workflow_hooks ("
            "  id, scope_kind, workspace_id, name, to_state_name, hook_kind, created_by"
            ") VALUES (:id, 'workspace', :ws, :name, 'Done', 'builtin', :pid)"
        ),
        {"id": ws_hook_id, "ws": ws_id, "name": f"ws-hook-{ws_hook_id.hex[:6]}", "pid": ws_admin},
    )

    await session.execute(text("SELECT rebuild_effective_access_for_workspace(:ws)"), {"ws": ws_id})

    return {
        "ws_id": ws_id,
        "ws_admin": ws_admin,
        "proj_admin": proj_admin,
        "viewer": viewer,
        "proj_id": proj_id,
        "issue_id": issue_id,
        "repo_id": repo_id,
        "scm_deliv_id": scm_deliv_id,
        "att_id": att_id,
        "ws_wh_id": ws_wh_id,
        "proj_wh_id": proj_wh_id,
        "wh_deliv_ws_id": wh_deliv_ws_id,
        "wh_deliv_proj_id": wh_deliv_proj_id,
        "dest_tok_id": dest_tok_id,
        "imp_src": imp_src,
        "ws_hook_id": ws_hook_id,
    }


async def _expect_rls_denied(
    session: AsyncSession,
    stmt: TextClause,
    params: dict[str, Any],
) -> None:
    """Execute a write inside SAVEPOINT and assert PostgreSQL RLS rejects it (42501)."""
    sp = await session.begin_nested()
    with pytest.raises(DBAPIError) as exc_info:
        await session.execute(stmt, params)
    assert getattr(exc_info.value.orig, "sqlstate", None) == "42501"
    await sp.rollback()


# =============================================================================
# Category 1: Authorized Happy-Path Non-Regression (Positive)
# =============================================================================


async def test_positive_authorized_workspace_and_project_admin_workflows(
    db_session: AsyncSession,
) -> None:
    """Authorized workspace and project admins keep full CRUD on their own workspace tables."""
    a = await _seed_tenant_bundle(db_session, "pos")

    await db_session.execute(text("SET LOCAL SESSION AUTHORIZATION kanban_app"))

    # 1. WORKSPACE_ADMIN manages workspace-wide webhook_subscriptions & default_workflow_hooks
    await bind_rls_context(
        db_session,
        RLSContext(principal_id=a["ws_admin"], workspace_id=a["ws_id"], aal_level=2),
    )
    assert (await db_session.scalar(text("SELECT count(*) FROM webhook_subscriptions"))) == 2
    assert (await db_session.scalar(text("SELECT count(*) FROM webhook_deliveries"))) == 2
    assert (await db_session.scalar(text("SELECT count(*) FROM scm_webhook_deliveries"))) == 1
    assert (
        await db_session.scalar(text("SELECT count(*) FROM destructive_confirmation_tokens"))
    ) == 1
    assert (await db_session.scalar(text("SELECT count(*) FROM import_entity_mappings"))) == 1
    assert (
        await db_session.scalar(
            text("SELECT count(*) FROM default_workflow_hooks WHERE workspace_id = :ws"),
            {"ws": a["ws_id"]},
        )
    ) == 1

    new_wh = uuid.uuid4()
    await db_session.execute(
        text(
            "INSERT INTO webhook_subscriptions ("
            "  id, workspace_id, project_id, target_url, events, created_by"
            ") VALUES (:id, :ws, NULL, 'https://hooks.example.com/ws2', ARRAY['*'], :pid)"
        ),
        {"id": new_wh, "ws": a["ws_id"], "pid": a["ws_admin"]},
    )
    await db_session.execute(
        text("UPDATE webhook_subscriptions SET is_active = false WHERE id = :id"),
        {"id": new_wh},
    )
    await db_session.execute(
        text("DELETE FROM webhook_subscriptions WHERE id = :id"),
        {"id": new_wh},
    )

    new_hook = uuid.uuid4()
    await db_session.execute(
        text(
            "INSERT INTO default_workflow_hooks ("
            "  id, scope_kind, workspace_id, name, to_state_name, hook_kind, created_by"
            ") VALUES (:id, 'workspace', :ws, :name, 'Done', 'builtin', :pid)"
        ),
        {
            "id": new_hook,
            "ws": a["ws_id"],
            "name": f"pos-hook-{new_hook.hex[:6]}",
            "pid": a["ws_admin"],
        },
    )
    await db_session.execute(
        text("UPDATE default_workflow_hooks SET is_enabled = false WHERE id = :id"),
        {"id": new_hook},
    )
    await db_session.execute(
        text("DELETE FROM default_workflow_hooks WHERE id = :id"),
        {"id": new_hook},
    )

    # 2. PROJECT_ADMIN sees and writes ONLY their project-scoped webhook & deliveries
    await bind_rls_context(
        db_session,
        RLSContext(principal_id=a["proj_admin"], workspace_id=a["ws_id"], aal_level=2),
    )
    assert (
        await db_session.scalar(text("SELECT count(*) FROM webhook_subscriptions"))
    ) == 1  # only proj_wh_id, never ws_wh_id
    assert (await db_session.scalar(text("SELECT count(*) FROM webhook_deliveries"))) == 1
    assert (
        await db_session.scalar(text("SELECT count(*) FROM destructive_confirmation_tokens"))
    ) == 1

    # 3. list_webhook_dispatch_actors returns active subscription creators
    actors = (
        (
            await db_session.execute(
                text("SELECT list_webhook_dispatch_actors(:ws)"),
                {"ws": a["ws_id"]},
            )
        )
        .scalars()
        .all()
    )
    assert set(actors) == {a["ws_admin"], a["proj_admin"]}


# =============================================================================
# Category 2: Exploit / Bypass Closure (SEC-DBRLS-009 Negative Security)
# =============================================================================


async def test_exploit_cross_tenant_and_low_priv_mutations_blocked(
    db_session: AsyncSession,
) -> None:
    """Cross-tenant X-KB-Scope-Workspace & same-workspace low-priv callers fail closed."""
    a = await _seed_tenant_bundle(db_session, "exp-a")
    b = await _seed_tenant_bundle(db_session, "exp-b")

    await db_session.execute(text("SET LOCAL SESSION AUTHORIZATION kanban_app"))

    # --- Attack 1: Cross-tenant attacker in Workspace A binds app.workspace_id = ws_b ---
    await bind_rls_context(
        db_session,
        RLSContext(principal_id=a["ws_admin"], workspace_id=b["ws_id"], aal_level=2),
    )

    assert (await db_session.scalar(text("SELECT app_effective_principal_set()"))) == []
    assert (
        await db_session.scalar(
            text("SELECT kb_auth_can_access_workspace(:pid, :ws)"),
            {"pid": a["ws_admin"], "ws": b["ws_id"]},
        )
    ) is False

    # Cross-tenant reads return 0 rows across every Phase 4-6 table (and system hooks excluded)
    assert (await db_session.scalar(text("SELECT count(*) FROM webhook_subscriptions"))) == 0
    assert (await db_session.scalar(text("SELECT count(*) FROM webhook_deliveries"))) == 0
    assert (await db_session.scalar(text("SELECT count(*) FROM scm_webhook_deliveries"))) == 0
    assert (
        await db_session.scalar(text("SELECT count(*) FROM destructive_confirmation_tokens"))
    ) == 0
    assert (await db_session.scalar(text("SELECT count(*) FROM import_entity_mappings"))) == 0
    assert (await db_session.scalar(text("SELECT count(*) FROM commit_attestations"))) == 0
    assert (
        await db_session.scalar(
            text("SELECT count(*) FROM default_workflow_hooks WHERE scope_kind = 'workspace'")
        )
    ) == 0

    # Cross-tenant inserts/updates/deletes are rejected by FORCE RLS (42501) or match 0 rows
    await _expect_rls_denied(
        db_session,
        text(
            "INSERT INTO webhook_subscriptions ("
            "  id, workspace_id, project_id, target_url, events, created_by"
            ") VALUES (:id, :ws, NULL, 'https://evil.example/hook', ARRAY['*'], :pid)"
        ),
        {"id": uuid.uuid4(), "ws": b["ws_id"], "pid": a["ws_admin"]},
    )
    await _expect_rls_denied(
        db_session,
        text(
            "INSERT INTO default_workflow_hooks ("
            "  id, scope_kind, workspace_id, name, to_state_name, hook_kind, created_by"
            ") VALUES (:id, 'workspace', :ws, 'evil-hook', 'Done', 'builtin', :pid)"
        ),
        {"id": uuid.uuid4(), "ws": b["ws_id"], "pid": a["ws_admin"]},
    )
    await _expect_rls_denied(
        db_session,
        text(
            "INSERT INTO import_entity_mappings ("
            "  workspace_id, source_system, source_kind, source_id, target_id, source_sha256"
            ") VALUES (:ws, 'plane', 'issue', 'x1', :tid, :sha)"
        ),
        {"ws": b["ws_id"], "tid": b["issue_id"], "sha": hashlib.sha256(b"x").digest()},
    )
    await _expect_rls_denied(
        db_session,
        text(
            "INSERT INTO scm_webhook_deliveries ("
            "  id, workspace_id, repo_binding_id, provider, delivery_id, event_type, payload_sha256"
            ") VALUES (:id, :ws, :repo, 'github', 'evil-del', 'push', :sha)"
        ),
        {
            "id": uuid.uuid4(),
            "ws": b["ws_id"],
            "repo": b["repo_id"],
            "sha": hashlib.sha256(b"x").hexdigest(),
        },
    )
    await _expect_rls_denied(
        db_session,
        text(
            "INSERT INTO webhook_deliveries ("
            "  id, workspace_id, subscription_id, event_topic, status"
            ") VALUES (:id, :ws, :sub, 'issue.created', 'pending')"
        ),
        {"id": uuid.uuid4(), "ws": b["ws_id"], "sub": b["ws_wh_id"]},
    )
    await _expect_rls_denied(
        db_session,
        text(
            "INSERT INTO destructive_confirmation_tokens ("
            "  id, workspace_id, token_sha256, caller_principal_id, target_object_id,"
            "  target_object_type, mode, blast_hash, confirm_phrase, blast_summary_json,"
            "  expires_at"
            ") VALUES ("
            "  :id, :ws, :sha, :pid, :target, 'issue', 'trash', :bh, 'DELETE', '{}'::jsonb,"
            "  clock_timestamp() + interval '60 seconds'"
            ")"
        ),
        {
            "id": uuid.uuid4(),
            "ws": b["ws_id"],
            "sha": hashlib.sha256(b"evil-dtok").digest(),
            "pid": a["ws_admin"],
            "target": b["issue_id"],
            "bh": "c" * 64,
        },
    )

    # --- Attack 2: Same-workspace low-privilege VIEWER cannot exfiltrate or mutate ---
    await bind_rls_context(
        db_session,
        RLSContext(principal_id=a["viewer"], workspace_id=a["ws_id"], aal_level=2),
    )
    assert (await db_session.scalar(text("SELECT count(*) FROM webhook_subscriptions"))) == 0
    assert (await db_session.scalar(text("SELECT count(*) FROM webhook_deliveries"))) == 0
    assert (
        await db_session.scalar(text("SELECT count(*) FROM destructive_confirmation_tokens"))
    ) == 0

    await _expect_rls_denied(
        db_session,
        text(
            "INSERT INTO webhook_subscriptions ("
            "  id, workspace_id, project_id, target_url, events, created_by"
            ") VALUES (:id, :ws, NULL, 'https://viewer-evil.example/hook', ARRAY['*'], :pid)"
        ),
        {"id": uuid.uuid4(), "ws": a["ws_id"], "pid": a["viewer"]},
    )
    await _expect_rls_denied(
        db_session,
        text(
            "INSERT INTO default_workflow_hooks ("
            "  id, scope_kind, workspace_id, name, to_state_name, hook_kind, created_by"
            ") VALUES (:id, 'workspace', :ws, 'viewer-hook', 'Done', 'builtin', :pid)"
        ),
        {"id": uuid.uuid4(), "ws": a["ws_id"], "pid": a["viewer"]},
    )
    await _expect_rls_denied(
        db_session,
        text(
            "INSERT INTO import_entity_mappings ("
            "  workspace_id, source_system, source_kind, source_id, target_id, source_sha256"
            ") VALUES (:ws, 'plane', 'issue', 'viewer-imp', :tid, :sha)"
        ),
        {"ws": a["ws_id"], "tid": a["issue_id"], "sha": hashlib.sha256(b"v").digest()},
    )
    await _expect_rls_denied(
        db_session,
        text(
            "INSERT INTO destructive_confirmation_tokens ("
            "  id, workspace_id, token_sha256, caller_principal_id, target_object_id,"
            "  target_object_type, mode, blast_hash, confirm_phrase, blast_summary_json,"
            "  expires_at"
            ") VALUES ("
            "  :id, :ws, :sha, :pid, :target, 'issue', 'trash', :bh, 'DELETE', '{}'::jsonb,"
            "  clock_timestamp() + interval '60 seconds'"
            ")"
        ),
        {
            "id": uuid.uuid4(),
            "ws": a["ws_id"],
            "sha": hashlib.sha256(b"viewer-dtok").digest(),
            "pid": a["viewer"],
            "target": a["issue_id"],
            "bh": "d" * 64,
        },
    )

    # --- Attack 3: PROJECT_ADMIN cannot escalate project webhook to project_id IS NULL ---
    await bind_rls_context(
        db_session,
        RLSContext(principal_id=a["proj_admin"], workspace_id=a["ws_id"], aal_level=2),
    )
    await _expect_rls_denied(
        db_session,
        text("UPDATE webhook_subscriptions SET project_id = NULL WHERE id = :id"),
        {"id": a["proj_wh_id"]},
    )


# =============================================================================
# Category 3: Environment & Mode Compatibility Parity
# =============================================================================


async def test_parity_scaffold_template_and_cross_ws_server_admin(
    db_session: AsyncSession,
) -> None:
    """Scaffold template includes membership guard and SERVER_ADMIN cross-ws access works."""
    a = await _seed_tenant_bundle(db_session, "par-a")
    b = await _seed_tenant_bundle(db_session, "par-b")

    await db_session.execute(
        text(
            "INSERT INTO role_bindings (workspace_id, principal_id, role, scope_type, project_id) "
            "VALUES (:ws, :pid, 'SERVER_ADMIN', 'server', NULL)"
        ),
        {"ws": a["ws_id"], "pid": a["ws_admin"]},
    )

    # 1. Verify scaffold.py TENANT_UP_TEMPLATE emits membership & SERVER_ADMIN guards on all ops
    rendered = TENANT_UP_TEMPLATE.format(year=2026, table="sample_tenant_items")
    assert rendered.count("cardinality(app_effective_principal_set()) > 0") == 5
    assert rendered.count("app_principal_has_role(NULL, ARRAY['SERVER_ADMIN'])") == 5

    # 2. SERVER_ADMIN switching to Workspace B retains full access cleanly
    await db_session.execute(text("SET LOCAL SESSION AUTHORIZATION kanban_app"))
    assert (
        await db_session.scalar(
            text("SELECT kb_auth_can_access_workspace(:pid, :ws)"),
            {"pid": a["ws_admin"], "ws": b["ws_id"]},
        )
    ) is True

    await bind_rls_context(
        db_session,
        RLSContext(principal_id=a["ws_admin"], workspace_id=b["ws_id"], aal_level=2),
    )
    assert (await db_session.scalar(text("SELECT count(*) FROM webhook_subscriptions"))) == 2
    assert (await db_session.scalar(text("SELECT count(*) FROM import_entity_mappings"))) == 1
    assert (
        await db_session.scalar(
            text("SELECT count(*) FROM default_workflow_hooks WHERE workspace_id = :ws"),
            {"ws": b["ws_id"]},
        )
    ) == 1

    # 3. System default_workflow_hooks readable by workspace members, writable only by SERVER_ADMIN
    sys_hook = uuid.uuid4()
    await db_session.execute(
        text(
            "INSERT INTO default_workflow_hooks ("
            "  id, scope_kind, workspace_id, name, to_state_name, hook_kind, created_by"
            ") VALUES (:id, 'system', NULL, :name, 'Done', 'builtin', :pid)"
        ),
        {
            "id": sys_hook,
            "name": f"sys-hook-{sys_hook.hex[:6]}",
            "pid": a["ws_admin"],
        },
    )
    await bind_rls_context(
        db_session,
        RLSContext(principal_id=b["viewer"], workspace_id=b["ws_id"], aal_level=1),
    )
    assert (
        await db_session.scalar(
            text("SELECT count(*) FROM default_workflow_hooks WHERE id = :id"),
            {"id": sys_hook},
        )
    ) == 1
    del_res = await db_session.execute(
        text("DELETE FROM default_workflow_hooks WHERE id = :id"),
        {"id": sys_hook},
    )
    assert del_res.rowcount == 0  # type: ignore[attr-defined]


# =============================================================================
# Category 4: Resource, Concurrency & Boundary Limits
# =============================================================================


async def test_boundary_null_disabled_principals_and_savepoint_rollback(
    db_session: AsyncSession,
) -> None:
    """NULL/disabled principal checks fail closed and SAVEPOINT rollback restores cleanly."""
    a = await _seed_tenant_bundle(db_session, "bnd")
    _, disabled_id = await _create_user(db_session, a["ws_id"], "disabled-bnd")
    await db_session.execute(
        text("UPDATE principals SET status = 'DISABLED' WHERE id = :pid"),
        {"pid": disabled_id},
    )

    await db_session.execute(text("SET LOCAL SESSION AUTHORIZATION kanban_app"))

    # 1. NULL and disabled principal arguments return FALSE safely
    assert (
        await db_session.scalar(
            text("SELECT kb_auth_can_access_workspace(NULL, :ws)"), {"ws": a["ws_id"]}
        )
    ) is False
    assert (
        await db_session.scalar(
            text("SELECT kb_auth_can_access_workspace(:pid, NULL)"), {"pid": a["ws_admin"]}
        )
    ) is False
    assert (
        await db_session.scalar(
            text("SELECT kb_auth_can_access_workspace(:pid, :ws)"),
            {"pid": disabled_id, "ws": a["ws_id"]},
        )
    ) is False
    assert (
        await db_session.scalar(
            text("SELECT kb_auth_can_access_workspace(:pid, :ws)"),
            {"pid": a["ws_admin"], "ws": a["ws_id"]},
        )
    ) is True

    # 2. SAVEPOINT rollback on webhook subscription write leaves exact count intact
    await bind_rls_context(
        db_session,
        RLSContext(principal_id=a["ws_admin"], workspace_id=a["ws_id"], aal_level=2),
    )
    sp = await db_session.begin_nested()
    await db_session.execute(
        text(
            "INSERT INTO webhook_subscriptions ("
            "  id, workspace_id, project_id, target_url, events, created_by"
            ") VALUES (:id, :ws, NULL, 'https://hooks.example.com/sp', ARRAY['*'], :pid)"
        ),
        {"id": uuid.uuid4(), "ws": a["ws_id"], "pid": a["ws_admin"]},
    )
    assert (await db_session.scalar(text("SELECT count(*) FROM webhook_subscriptions"))) == 3
    await sp.rollback()
    assert (await db_session.scalar(text("SELECT count(*) FROM webhook_subscriptions"))) == 2
