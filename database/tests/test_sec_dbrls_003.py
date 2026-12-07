# Copyright 2026 Kanban Platform Contributors
# Apache-2.0 License. See LICENSE for details.
"""Security regression and non-regression tests for KAN-746 (SEC-DBRLS-003).

Covers all 4 mandatory test categories under non-superuser roles (kanban_app,
kanban_relay, app_rls_reader) with FORCE RLS:
1. Authorized Happy-Path Non-Regression (Positive)
2. Exploit / Bypass Closure (SEC-DBRLS-003 Negative Security Invariant)
3. Environment & Mode Compatibility Parity (CredentialBoundary GUCs, kanban_relay)
4. Resource, Concurrency & Boundary Limits (Runner tokens, SAVEPOINT, malformed GUCs)
"""

from __future__ import annotations

import hashlib
import uuid
from datetime import UTC, datetime, timedelta
from typing import TYPE_CHECKING, Literal

import pytest
from sqlalchemy import text
from sqlalchemy.exc import SQLAlchemyError

from database.rls.context import RLSContext, bind_rls_context
from database.tests.test_p1_14_rls_policies import (
    _create_project,
    _create_user,
    _create_workspace,
)

if TYPE_CHECKING:
    from sqlalchemy.ext.asyncio import AsyncSession

ZERO_UUID = uuid.UUID(int=0)
_HASH_PREFIX = "$argon2id$v=19$m=65536,t=3,p=4$"


def _fake_hash(suffix: str) -> str:
    """Build deterministic synthetic Argon2-shaped digest marker for tests."""
    return f"{_HASH_PREFIX}{suffix}"


async def _bind_clean(
    session: AsyncSession,
    *,
    principal_id: uuid.UUID,
    workspace_id: uuid.UUID,
    aal_level: int = 1,
) -> None:
    """Bind clean RLS GUCs clearing optional credential boundary overrides."""
    aal_val: Literal[1, 2] = 2 if aal_level == 2 else 1
    await bind_rls_context(
        session,
        RLSContext(
            principal_id=principal_id,
            workspace_id=workspace_id,
            aal_level=aal_val,
        ),
    )
    await session.execute(
        text(
            "SELECT set_config('app.ephemeral_project_id', '', true), "
            "set_config('app.credential_workspaces', '', true), "
            "set_config('app.credential_projects', '', true), "
            "set_config('app.credential_capability_mask', '', true)"
        )
    )


async def _seed_user_with_role(
    session: AsyncSession,
    ws_id: uuid.UUID,
    *,
    role: str,
    display_name: str = "User",
) -> uuid.UUID:
    """Create user and principal in ws_id and grant a single role_binding."""
    uid, _ = await _create_user(session, ws_id, display_name=display_name)
    scope_type = "server" if role == "SERVER_ADMIN" else "workspace"
    await session.execute(
        text(
            "INSERT INTO role_bindings "
            "(id, workspace_id, principal_id, role, scope_type, project_id) "
            "VALUES (:id, :ws, :pid, :role, :scope, NULL)"
        ),
        {
            "id": uuid.uuid4(),
            "ws": ws_id,
            "pid": uid,
            "role": role,
            "scope": scope_type,
        },
    )
    return uid


async def _seed_local_cred(
    session: AsyncSession,
    *,
    principal_id: uuid.UUID,
    username: str,
    digest_value: str,
) -> None:
    """Insert a local_admin_credentials row as superuser."""
    await session.execute(
        text(
            "INSERT INTO local_admin_credentials (principal_id, username, password_hash) "
            "VALUES (:pid, :uname, :phash)"
        ),
        {"pid": principal_id, "uname": username, "phash": digest_value},
    )


# ---------------------------------------------------------------------------
# 1. Authorized Happy-Path Non-Regression (Positive)
# ---------------------------------------------------------------------------
@pytest.mark.asyncio
async def test_01a_authorized_workspace_password_and_activity(
    db_session: AsyncSession,
) -> None:
    """Verify workspace, password, and activity RPCs work for authorized callers."""
    ws_a = await _create_workspace(db_session, slug=f"sec003-a-{uuid.uuid4().hex[:6]}")
    ws_b = await _create_workspace(db_session, slug=f"sec003-b-{uuid.uuid4().hex[:6]}")
    server_admin = await _seed_user_with_role(
        db_session, ws_a, role="SERVER_ADMIN", display_name="SA"
    )
    ws_admin = await _seed_user_with_role(
        db_session, ws_a, role="WORKSPACE_ADMIN", display_name="WA"
    )
    member = await _seed_user_with_role(
        db_session, ws_a, role="WORKSPACE_MEMBER", display_name="Mem"
    )
    await _seed_local_cred(
        db_session,
        principal_id=server_admin,
        username=f"sa_{uuid.uuid4().hex[:6]}",
        digest_value=_fake_hash("sa_init"),
    )
    await _seed_local_cred(
        db_session,
        principal_id=member,
        username=f"mem_{uuid.uuid4().hex[:6]}",
        digest_value=_fake_hash("mem_init"),
    )
    await db_session.flush()

    await db_session.execute(text("SET LOCAL SESSION AUTHORIZATION kanban_app"))
    await _bind_clean(db_session, principal_id=ws_admin, workspace_id=ws_a, aal_level=2)

    assert (
        await db_session.scalar(
            text("SELECT kb_auth.workspace_is_admin(:ws, :pid)"),
            {"ws": ws_a, "pid": ws_admin},
        )
    ) is True

    icon_row = (
        await db_session.execute(
            text("SELECT * FROM kb_auth.workspace_set_icon(:ws, :pid, 'emoji', '🚀')"),
            {"ws": ws_a, "pid": ws_admin},
        )
    ).first()
    assert icon_row is not None
    assert icon_row[4] == "🚀"

    got_icon = (
        await db_session.execute(
            text("SELECT * FROM kb_auth.workspace_get_icon(:ws, :pid)"),
            {"ws": ws_a, "pid": ws_admin},
        )
    ).first()
    assert got_icon is not None
    assert got_icon[2] == "🚀"

    created_ws = (
        await db_session.execute(
            text(
                "SELECT * FROM kb_auth_create_workspace('Created WS', :slug, :pid, 'letters', NULL)"
            ),
            {"slug": f"created-{uuid.uuid4().hex[:6]}", "pid": ws_admin},
        )
    ).first()
    assert created_ws is not None

    # WORKSPACE_ADMIN+AAL2 resets non-server-admin member password in same workspace
    await db_session.execute(
        text("SELECT kb_auth.local_set_password_hash(:pid, :h)"),
        {"pid": member, "h": _fake_hash("wa_reset")},
    )

    # SERVER_ADMIN+AAL2 switches workspace and resets member password
    await _bind_clean(db_session, principal_id=server_admin, workspace_id=ws_a, aal_level=2)
    sw = (
        await db_session.execute(
            text("SELECT * FROM kb_auth_switch_workspace(:ws, :pid)"),
            {"ws": ws_b, "pid": server_admin},
        )
    ).first()
    assert sw is not None
    assert sw[0] == ws_b

    await db_session.execute(
        text("SELECT kb_auth.local_set_password_hash(:pid, :h)"),
        {"pid": member, "h": _fake_hash("sa_reset")},
    )

    # Member updates own password ONLY with matching p_expected_current_hash
    await _bind_clean(db_session, principal_id=member, workspace_id=ws_a, aal_level=1)
    await db_session.execute(
        text("SELECT kb_auth.local_set_password_hash(:pid, :h, :exp)"),
        {"pid": member, "h": _fake_hash("mem_self"), "exp": _fake_hash("sa_reset")},
    )

    act_id = await db_session.scalar(
        text("SELECT append_activity(:ws, NULL, NULL, :actor, 'HAPPY_EVENT', '{}'::jsonb)"),
        {"ws": ws_a, "actor": member},
    )
    assert act_id is not None


@pytest.mark.asyncio
async def test_01b_authorized_webhook_runner_and_outbox(
    db_session: AsyncSession,
) -> None:
    """Verify normalized webhook match, runner enrollment, and kanban_relay outbox RPCs."""
    ws_a = await _create_workspace(db_session, slug=f"sec003-w-{uuid.uuid4().hex[:6]}")
    ws_admin = await _seed_user_with_role(
        db_session, ws_a, role="WORKSPACE_ADMIN", display_name="WA2"
    )
    proj_a, _, _ = await _create_project(db_session, ws_a, ws_admin, identifier="SECW")

    binding_id = uuid.uuid4()
    await db_session.execute(
        text(
            "INSERT INTO project_repo_bindings "
            "(id, workspace_id, project_id, slug, remote_url, default_ref, "
            " access_mode, wrapped_webhook_secret, webhook_secret_dek_kid, created_by) "
            "VALUES (:id, :ws, :proj, :slug, 'https://github.com/AcmeOrg/App-Repo.git', "
            " 'main', 'bare_git_tools', :sec, 'kek-v1', :cby)"
        ),
        {
            "id": binding_id,
            "ws": ws_a,
            "proj": proj_a,
            "slug": f"repo-{uuid.uuid4().hex[:6]}",
            "sec": b"\x00\x04testsecret",
            "cby": ws_admin,
        },
    )

    token_sha = hashlib.sha256(b"runner-tok-happy").digest()
    await db_session.execute(
        text(
            "INSERT INTO remote_runner_enrollment_tokens "
            "(id, workspace_id, pool_slug, token_sha256, expires_at, created_by_id) "
            "VALUES (:id, :ws, 'linux-amd64', :sha, :exp, :cby)"
        ),
        {
            "id": uuid.uuid4(),
            "ws": ws_a,
            "sha": token_sha,
            "exp": datetime.now(UTC) + timedelta(minutes=15),
            "cby": ws_admin,
        },
    )

    outbox_id = uuid.uuid4()
    await db_session.execute(
        text(
            "INSERT INTO outbox_events (id, workspace_id, topic, payload) "
            "VALUES (:id, :ws, 'issue.created', '{}'::jsonb)"
        ),
        {"id": outbox_id, "ws": ws_a},
    )
    await db_session.flush()

    await db_session.execute(text("SET LOCAL SESSION AUTHORIZATION kanban_app"))
    await _bind_clean(db_session, principal_id=ws_admin, workspace_id=ws_a, aal_level=1)

    for url_variant in (
        "https://github.com/AcmeOrg/App-Repo.git",
        "https://GITHUB.COM/acmeorg/app-repo/",
        "git@github.com:AcmeOrg/App-Repo.git",
        "ssh://git@github.com/AcmeOrg/App-Repo.git",
    ):
        found = (
            await db_session.execute(
                text("SELECT id, workspace_id FROM find_repo_binding_by_url_for_webhook(:u)"),
                {"u": url_variant},
            )
        ).first()
        assert found is not None, f"Expected normalized match for {url_variant}"
        assert found[0] == binding_id

    peeked = (
        await db_session.execute(
            text("SELECT * FROM peek_runner_enrollment_token(:sha)"),
            {"sha": token_sha},
        )
    ).first()
    assert peeked is not None
    assert peeked[1] == ws_a

    runner_id = uuid.uuid4()
    enrolled = (
        await db_session.execute(
            text(
                "SELECT * FROM enroll_remote_runner_with_id("
                ":sha, :rid, 'runner-01.local', :cert, :exp, '{}'::jsonb)"
            ),
            {
                "sha": token_sha,
                "rid": runner_id,
                "cert": hashlib.sha256(b"cert1").digest(),
                "exp": datetime.now(UTC) + timedelta(days=30),
            },
        )
    ).first()
    assert enrolled is not None
    assert enrolled[0] == runner_id

    await db_session.execute(text("RESET SESSION AUTHORIZATION"))
    await db_session.execute(text("SET LOCAL SESSION AUTHORIZATION kanban_relay"))
    claimed = (await db_session.execute(text("SELECT id FROM claim_outbox_batch(10)"))).all()
    assert any(r[0] == outbox_id for r in claimed)
    pub_count = await db_session.scalar(
        text("SELECT mark_outbox_published(ARRAY[:oid]::uuid[])"),
        {"oid": outbox_id},
    )
    assert pub_count == 1
    dlq_res = await db_session.scalar(
        text("SELECT mark_outbox_failed(:oid, 'transient err', 5)"),
        {"oid": outbox_id},
    )
    assert dlq_res is False


# ---------------------------------------------------------------------------
# 2. Exploit / Bypass Closure (SEC-DBRLS-003 Negative Security Invariant)
# ---------------------------------------------------------------------------
@pytest.mark.asyncio
async def test_02a_exploit_closure_revokes_and_workspace_spoofing(
    db_session: AsyncSession,
) -> None:
    """Prove internal RPC revokes, workspace principal checks, and webhook exact match."""
    ws_a = await _create_workspace(db_session, slug=f"exp003-a-{uuid.uuid4().hex[:6]}")
    ws_b = await _create_workspace(db_session, slug=f"exp003-b-{uuid.uuid4().hex[:6]}")
    server_admin = await _seed_user_with_role(
        db_session, ws_a, role="SERVER_ADMIN", display_name="SA2"
    )
    ws_admin_a = await _seed_user_with_role(
        db_session, ws_a, role="WORKSPACE_ADMIN", display_name="WA2"
    )
    member_a = await _seed_user_with_role(
        db_session, ws_a, role="WORKSPACE_MEMBER", display_name="M2A"
    )
    member_b = await _seed_user_with_role(
        db_session, ws_b, role="WORKSPACE_MEMBER", display_name="M2B"
    )
    proj_b, _, _ = await _create_project(db_session, ws_b, member_b, identifier="EXPB")
    await db_session.execute(
        text(
            "INSERT INTO project_repo_bindings "
            "(id, workspace_id, project_id, slug, remote_url, default_ref, "
            " access_mode, wrapped_webhook_secret, webhook_secret_dek_kid, created_by) "
            "VALUES (:id, :ws, :proj, :slug, 'https://github.com/VictimOrg/SecretRepo.git', "
            " 'main', 'bare_git_tools', :sec, 'kek-v1', :cby)"
        ),
        {
            "id": uuid.uuid4(),
            "ws": ws_b,
            "proj": proj_b,
            "slug": f"victim-{uuid.uuid4().hex[:6]}",
            "sec": b"\x00\x06victim",
            "cby": member_b,
        },
    )
    await db_session.flush()

    await db_session.execute(text("SET LOCAL SESSION AUTHORIZATION kanban_app"))
    await _bind_clean(db_session, principal_id=member_a, workspace_id=ws_a, aal_level=1)

    with pytest.raises(SQLAlchemyError):
        async with db_session.begin_nested():
            await db_session.execute(
                text("SELECT kb_auth_ensure_server_admin_role(:ws, :pid)"),
                {"ws": ws_a, "pid": member_a},
            )

    with pytest.raises(SQLAlchemyError):
        async with db_session.begin_nested():
            await db_session.execute(
                text(
                    "SELECT register_remote_runner("
                    ":rid, :ws, 'default', 'evil.host', :cert, :exp, '{}'::jsonb, NULL)"
                ),
                {
                    "rid": uuid.uuid4(),
                    "ws": ws_b,
                    "cert": b"\x01" * 32,
                    "exp": datetime.now(UTC) + timedelta(days=1),
                },
            )

    mismatch_cases: list[tuple[str, dict[str, object]]] = [
        ("SELECT * FROM kb_auth_switch_workspace(:ws, :pid)", {"ws": ws_b, "pid": server_admin}),
        ("SELECT * FROM kb_auth_switch_workspace(:ws, :pid)", {"ws": ws_a, "pid": ZERO_UUID}),
        (
            "SELECT * FROM kb_auth_create_workspace('Evil', :slug, :pid)",
            {"slug": f"evil-{uuid.uuid4().hex[:6]}", "pid": server_admin},
        ),
        ("SELECT * FROM kb_auth.workspace_get_icon(:ws, :pid)", {"ws": ws_b, "pid": member_b}),
        ("SELECT kb_auth.workspace_is_admin(:ws, :pid)", {"ws": ws_b, "pid": server_admin}),
        (
            "SELECT * FROM kb_auth.workspace_set_icon(:ws, :pid, 'letters')",
            {"ws": ws_a, "pid": ws_admin_a},
        ),
    ]
    for sql, params in mismatch_cases:
        with pytest.raises(SQLAlchemyError, match="CALLER_PRINCIPAL_MISMATCH"):
            async with db_session.begin_nested():
                await db_session.execute(text(sql), params)

    for probe in (
        "%",
        "%%",
        "",
        "https://",
        "github.com",
        "VictimOrg/SecretRepo",
        "SecretRepo",
        "https://github.com/VictimOrg/%",
        "https://github.com/VictimOrg/SecretRepo/extra",
    ):
        rows = (
            await db_session.execute(
                text("SELECT id FROM find_repo_binding_by_url_for_webhook(:p)"),
                {"p": probe},
            )
        ).all()
        assert rows == [], f"Probe {probe!r} unexpectedly leaked repo binding rows"


@pytest.mark.asyncio
async def test_02b_exploit_closure_passwords_activity_and_outbox(
    db_session: AsyncSession,
) -> None:
    """Prove password, activity, and outbox isolation close privilege escalation paths."""
    ws_a = await _create_workspace(db_session, slug=f"exp003b-a-{uuid.uuid4().hex[:6]}")
    ws_b = await _create_workspace(db_session, slug=f"exp003b-b-{uuid.uuid4().hex[:6]}")
    server_admin = await _seed_user_with_role(
        db_session, ws_a, role="SERVER_ADMIN", display_name="SA3"
    )
    ws_admin_a = await _seed_user_with_role(
        db_session, ws_a, role="WORKSPACE_ADMIN", display_name="WA3"
    )
    member_a = await _seed_user_with_role(
        db_session, ws_a, role="WORKSPACE_MEMBER", display_name="M3A"
    )
    member_b = await _seed_user_with_role(
        db_session, ws_b, role="WORKSPACE_MEMBER", display_name="M3B"
    )
    await _seed_local_cred(
        db_session,
        principal_id=server_admin,
        username=f"sa3_{uuid.uuid4().hex[:6]}",
        digest_value=_fake_hash("sa3_hash"),
    )
    await _seed_local_cred(
        db_session,
        principal_id=member_a,
        username=f"m3a_{uuid.uuid4().hex[:6]}",
        digest_value=_fake_hash("m3a_hash"),
    )
    await db_session.flush()

    await db_session.execute(text("SET LOCAL SESSION AUTHORIZATION kanban_app"))
    await _bind_clean(db_session, principal_id=member_a, workspace_id=ws_a, aal_level=1)

    for sql, params in [
        ("SELECT kb_auth.local_set_password_hash(:pid, 'x')", {"pid": server_admin}),
        ("SELECT kb_auth.local_set_password_hash(:pid, 'x')", {"pid": member_a}),
        ("SELECT kb_auth.local_set_password_hash(:pid, 'x', 'bad')", {"pid": member_a}),
    ]:
        with pytest.raises(SQLAlchemyError, match="PASSWORD_UPDATE_FORBIDDEN"):
            async with db_session.begin_nested():
                await db_session.execute(text(sql), params)

    await _bind_clean(db_session, principal_id=server_admin, workspace_id=ws_a, aal_level=1)
    with pytest.raises(SQLAlchemyError, match="PASSWORD_UPDATE_FORBIDDEN"):
        async with db_session.begin_nested():
            await db_session.execute(
                text("SELECT kb_auth.local_set_password_hash(:pid, 'x')"),
                {"pid": member_a},
            )

    await _bind_clean(db_session, principal_id=ws_admin_a, workspace_id=ws_a, aal_level=2)
    for forbidden_target in (server_admin, member_b):
        with pytest.raises(SQLAlchemyError, match="PASSWORD_UPDATE_FORBIDDEN"):
            async with db_session.begin_nested():
                await db_session.execute(
                    text("SELECT kb_auth.local_set_password_hash(:pid, 'x')"),
                    {"pid": forbidden_target},
                )

    await _bind_clean(db_session, principal_id=member_a, workspace_id=ws_a, aal_level=1)
    with pytest.raises(SQLAlchemyError, match="ACTIVITY_WORKSPACE_MISMATCH"):
        async with db_session.begin_nested():
            await db_session.execute(
                text("SELECT append_activity(:ws, NULL, NULL, NULL, 'FORGED_WS')"),
                {"ws": ws_b},
            )
    with pytest.raises(SQLAlchemyError, match="ACTIVITY_ACTOR_MISMATCH"):
        async with db_session.begin_nested():
            await db_session.execute(
                text("SELECT append_activity(:ws, NULL, NULL, :actor, 'FORGED_ACTOR')"),
                {"ws": ws_a, "actor": ws_admin_a},
            )
    with pytest.raises(SQLAlchemyError, match="ACTIVITY_ACTOR_MISMATCH"):
        async with db_session.begin_nested():
            await db_session.execute(
                text("SELECT append_activity(:ws, NULL, NULL, :actor, 'ZERO_ACTOR')"),
                {"ws": ws_a, "actor": ZERO_UUID},
            )

    await _bind_clean(db_session, principal_id=ZERO_UUID, workspace_id=ZERO_UUID, aal_level=1)
    with pytest.raises(SQLAlchemyError, match="ACTIVITY_WORKSPACE_MISMATCH"):
        async with db_session.begin_nested():
            await db_session.execute(
                text("SELECT append_activity(:ws, NULL, NULL, NULL, 'ANON_FORGED_WS')"),
                {"ws": ws_a},
            )

    outbox_calls: list[tuple[str, dict[str, object]]] = [
        ("SELECT * FROM claim_outbox_batch(10)", {}),
        ("SELECT mark_outbox_published(ARRAY[:oid]::uuid[])", {"oid": uuid.uuid4()}),
        ("SELECT mark_outbox_failed(:oid, 'x', 5)", {"oid": uuid.uuid4()}),
    ]
    for ob_sql, ob_params in outbox_calls:
        with pytest.raises(SQLAlchemyError):
            async with db_session.begin_nested():
                await db_session.execute(text(ob_sql), ob_params)

    await db_session.execute(text("RESET SESSION AUTHORIZATION"))
    await db_session.execute(text("SET LOCAL SESSION AUTHORIZATION app_rls_reader"))
    with pytest.raises(SQLAlchemyError):
        async with db_session.begin_nested():
            await db_session.execute(text("SELECT * FROM claim_outbox_batch(10)"))


# ---------------------------------------------------------------------------
# 3. Environment & Mode Compatibility Parity
# ---------------------------------------------------------------------------
@pytest.mark.asyncio
async def test_03_mode_and_credential_boundary_parity(db_session: AsyncSession) -> None:
    """Verify CredentialBoundary GUCs & dedicated kanban_relay role isolation."""
    ws_a = await _create_workspace(db_session, slug=f"par003-a-{uuid.uuid4().hex[:6]}")
    ws_b = await _create_workspace(db_session, slug=f"par003-b-{uuid.uuid4().hex[:6]}")
    server_admin = await _seed_user_with_role(
        db_session, ws_a, role="SERVER_ADMIN", display_name="PSA"
    )
    proj_a, _, _ = await _create_project(db_session, ws_a, server_admin, identifier="PAR3")
    await _seed_local_cred(
        db_session,
        principal_id=server_admin,
        username=f"psa_{uuid.uuid4().hex[:6]}",
        digest_value=_fake_hash("psa_hash"),
    )
    await db_session.flush()

    relay_attrs = (
        (
            await db_session.execute(
                text(
                    "SELECT rolsuper, rolbypassrls, rolcreatedb, rolcreaterole "
                    "FROM pg_roles WHERE rolname = 'kanban_relay'"
                )
            )
        )
        .mappings()
        .one()
    )
    assert relay_attrs["rolsuper"] is False
    assert relay_attrs["rolbypassrls"] is False
    assert relay_attrs["rolcreatedb"] is False
    assert relay_attrs["rolcreaterole"] is False

    await db_session.execute(text("SET LOCAL SESSION AUTHORIZATION kanban_relay"))
    with pytest.raises(SQLAlchemyError):
        async with db_session.begin_nested():
            await db_session.execute(text("SELECT COUNT(*) FROM users"))
    await db_session.execute(text("RESET SESSION AUTHORIZATION"))

    await db_session.execute(text("SET LOCAL SESSION AUTHORIZATION kanban_app"))
    await _bind_clean(db_session, principal_id=server_admin, workspace_id=ws_a, aal_level=2)
    await db_session.execute(
        text(
            "SELECT set_config('app.credential_capability_mask', '15', true), "
            "set_config('app.credential_projects', :proj, true)"
        ),
        {"proj": str(proj_a)},
    )

    is_admin_ws_b = await db_session.scalar(
        text("SELECT kb_auth.workspace_is_admin(:ws, :pid)"),
        {"ws": ws_b, "pid": server_admin},
    )
    assert is_admin_ws_b is False

    with pytest.raises(SQLAlchemyError, match="FORBIDDEN_WORKSPACE_SWITCH"):
        async with db_session.begin_nested():
            await db_session.execute(
                text("SELECT * FROM kb_auth_switch_workspace(:ws, :pid)"),
                {"ws": ws_b, "pid": server_admin},
            )

    with pytest.raises(SQLAlchemyError, match="PASSWORD_UPDATE_FORBIDDEN"):
        async with db_session.begin_nested():
            await db_session.execute(
                text("SELECT kb_auth.local_set_password_hash(:pid, :h, :exp)"),
                {
                    "pid": server_admin,
                    "h": _fake_hash("scoped_pw"),
                    "exp": _fake_hash("psa_hash"),
                },
            )

    await db_session.execute(
        text("SELECT set_config('app.ephemeral_project_id', :proj, true)"),
        {"proj": str(proj_a)},
    )
    with pytest.raises(SQLAlchemyError, match="FORBIDDEN_WORKSPACE_CREATE"):
        async with db_session.begin_nested():
            await db_session.execute(
                text("SELECT * FROM kb_auth_create_workspace('Eph', :slug, :pid)"),
                {"slug": f"eph-{uuid.uuid4().hex[:6]}", "pid": server_admin},
            )


# ---------------------------------------------------------------------------
# 4. Resource, Concurrency & Boundary Limits
# ---------------------------------------------------------------------------
@pytest.mark.asyncio
async def test_04_boundaries_and_savepoint_isolation(db_session: AsyncSession) -> None:
    """Verify runner token single-consume boundary, malformed GUCs, and SAVEPOINT cleanup."""
    ws_a = await _create_workspace(db_session, slug=f"bnd003-a-{uuid.uuid4().hex[:6]}")
    ws_admin = await _seed_user_with_role(
        db_session, ws_a, role="WORKSPACE_ADMIN", display_name="BA"
    )
    valid_sha = hashlib.sha256(b"single-use-tok").digest()
    expired_sha = hashlib.sha256(b"expired-tok").digest()
    await db_session.execute(
        text(
            "INSERT INTO remote_runner_enrollment_tokens "
            "(id, workspace_id, pool_slug, token_sha256, expires_at, created_by_id) "
            "VALUES (:id1, :ws, 'pool-1', :sha1, :exp_ok, :cby), "
            "       (:id2, :ws, 'pool-1', :sha2, :exp_bad, :cby)"
        ),
        {
            "id1": uuid.uuid4(),
            "id2": uuid.uuid4(),
            "ws": ws_a,
            "sha1": valid_sha,
            "sha2": expired_sha,
            "exp_ok": datetime.now(UTC) + timedelta(minutes=10),
            "exp_bad": datetime.now(UTC) - timedelta(minutes=1),
            "cby": ws_admin,
        },
    )
    await db_session.flush()

    await db_session.execute(text("SET LOCAL SESSION AUTHORIZATION kanban_app"))
    await _bind_clean(db_session, principal_id=ws_admin, workspace_id=ws_a, aal_level=1)

    assert (
        await db_session.execute(
            text("SELECT * FROM peek_runner_enrollment_token(:s)"),
            {"s": b"short"},
        )
    ).all() == []
    assert (
        await db_session.execute(
            text("SELECT * FROM peek_runner_enrollment_token(:s)"),
            {"s": expired_sha},
        )
    ).all() == []

    for _ in range(2):
        assert (
            len(
                (
                    await db_session.execute(
                        text("SELECT * FROM peek_runner_enrollment_token(:s)"),
                        {"s": valid_sha},
                    )
                ).all()
            )
            == 1
        )

    rid_1 = uuid.uuid4()
    res1 = (
        await db_session.execute(
            text(
                "SELECT * FROM enroll_remote_runner_with_id("
                ":s, :rid, 'r1.local', :cert, :exp, '{}'::jsonb)"
            ),
            {
                "s": valid_sha,
                "rid": rid_1,
                "cert": hashlib.sha256(b"c1").digest(),
                "exp": datetime.now(UTC) + timedelta(days=10),
            },
        )
    ).all()
    assert len(res1) == 1
    res2 = (
        await db_session.execute(
            text(
                "SELECT * FROM enroll_remote_runner_with_id("
                ":s, :rid, 'r2.local', :cert, :exp, '{}'::jsonb)"
            ),
            {
                "s": valid_sha,
                "rid": uuid.uuid4(),
                "cert": hashlib.sha256(b"c2").digest(),
                "exp": datetime.now(UTC) + timedelta(days=10),
            },
        )
    ).all()
    assert res2 == []

    await db_session.execute(text("SELECT set_config('app.aal_level', 'not_an_int', true)"))
    with pytest.raises(SQLAlchemyError, match="PASSWORD_UPDATE_FORBIDDEN"):
        async with db_session.begin_nested():
            await db_session.execute(
                text("SELECT kb_auth.local_set_password_hash(:pid, 'x')"),
                {"pid": ws_admin},
            )

    ok_act = await db_session.scalar(
        text("SELECT append_activity(:ws, NULL, NULL, :actor, 'POST_SP_OK')"),
        {"ws": ws_a, "actor": ws_admin},
    )
    assert ok_act is not None
