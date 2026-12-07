# Copyright 2026 Kanban Platform Contributors
# Apache-2.0 License. See LICENSE for details.
"""Security regression and non-regression tests for KAN-747 (SEC-DBRLS-004, CWE-287).

Covers all 4 mandatory test categories under non-superuser roles (kanban_app,
kanban_relay, app_rls_reader) with FORCE RLS:
1. Authorized Happy-Path Non-Regression (Positive)
2. Exploit / Bypass Closure (SEC-DBRLS-004 Negative Security Invariant)
3. Environment & Mode Compatibility Parity (CredentialBoundary GUCs, ACL isolation)
4. Resource, Concurrency & Boundary Limits (SAVEPOINT, whitespace/empty args, roundtrip)
"""

from __future__ import annotations

import uuid
from typing import TYPE_CHECKING, Literal

import pytest
from sqlalchemy import text
from sqlalchemy.exc import SQLAlchemyError

from database.rls.context import RLSContext, bind_rls_context
from database.tests.test_p1_14_rls_policies import _create_workspace

if TYPE_CHECKING:
    from sqlalchemy.ext.asyncio import AsyncSession

ZERO_UUID = uuid.UUID(int=0)
_HASH_PREFIX = "$argon2id$v=19$m=65536,t=3,p=4$"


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


async def _seed_user_with_email(
    session: AsyncSession,
    ws_id: uuid.UUID,
    *,
    email: str,
    role: str,
    display_name: str = "User",
) -> uuid.UUID:
    """Create user with explicit email and role_binding as superuser."""
    uid = uuid.uuid4()
    await session.execute(
        text("SELECT register_object('user'::object_kind, :ws_id, NULL, :ckey, :name, :uid, :id)"),
        {
            "ws_id": ws_id,
            "ckey": f"usr-{uid.hex[:12]}",
            "name": display_name,
            "uid": uid,
            "id": uid,
        },
    )
    await session.execute(
        text(
            "INSERT INTO principals (id, workspace_id, principal_type, display_name) "
            "VALUES (:id, :ws_id, 'USER', :name)"
        ),
        {"id": uid, "ws_id": ws_id, "name": display_name},
    )
    await session.execute(
        text("INSERT INTO users (id, workspace_id, email) VALUES (:id, :ws_id, :email)"),
        {"id": uid, "ws_id": ws_id, "email": email},
    )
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


async def _seed_auth_card(
    session: AsyncSession,
    ws_id: uuid.UUID,
    *,
    slug: str = "oidc-corp",
) -> uuid.UUID:
    """Create an OIDC auth_provider_card row as superuser."""
    card_id = uuid.uuid4()
    await session.execute(
        text(
            "INSERT INTO auth_provider_cards ("
            "  id, workspace_id, provider_kind, slug, display_name, is_enabled, sort_rank, "
            "  auto_provision_users, allowed_email_domains"
            ") VALUES ("
            "  :id, :ws_id, 'OIDC', :slug, 'Corp OIDC', true, '0|h00000:', true, :domains"
            ")"
        ),
        {
            "id": card_id,
            "ws_id": ws_id,
            "slug": f"{slug}-{card_id.hex[:6]}",
            "domains": ["example.com"],
        },
    )
    return card_id


async def _seed_local_admin_cred(
    session: AsyncSession,
    *,
    principal_id: uuid.UUID,
    username: str,
) -> None:
    """Attach local_admin_credentials to an existing principal."""
    await session.execute(
        text(
            "INSERT INTO local_admin_credentials (principal_id, username, password_hash) "
            "VALUES (:pid, :uname, :phash)"
        ),
        {
            "pid": principal_id,
            "uname": username,
            "phash": f"{_HASH_PREFIX}synthetic-hash-for-sec004",
        },
    )


# ---------------------------------------------------------------------------
# 1. Authorized Happy-Path Non-Regression (Positive)
# ---------------------------------------------------------------------------
@pytest.mark.asyncio
async def test_01_authorized_provision_and_verified_switch_non_regression(
    db_session: AsyncSession,
) -> None:
    """Fresh OIDC provisioning, verified-identity switch, and SERVER_ADMIN switch succeed."""
    ws_a = await _create_workspace(db_session, slug=f"sec004-a-{uuid.uuid4().hex[:6]}")
    ws_b = await _create_workspace(db_session, slug=f"sec004-b-{uuid.uuid4().hex[:6]}")
    card_a = await _seed_auth_card(db_session, ws_a)

    # Regular member in ws_a explicitly linked in ws_b on same card+subject
    member_a = await _seed_user_with_email(
        db_session,
        ws_a,
        email="linked-member@example.com",
        role="WORKSPACE_MEMBER",
        display_name="Member A",
    )
    member_b = await _seed_user_with_email(
        db_session,
        ws_b,
        email="linked-member@example.com",
        role="WORKSPACE_MEMBER",
        display_name="Member B",
    )
    shared_subject = f"sub-{uuid.uuid4().hex}"
    await db_session.execute(
        text(
            "INSERT INTO user_identities "
            "(id, workspace_id, principal_id, auth_card_id, immutable_subject_id, "
            " subject_email_at_link) "
            "VALUES (:id, :ws, :pid, :card, :sub, 'linked-member@example.com')"
        ),
        {
            "id": uuid.uuid4(),
            "ws": ws_a,
            "pid": member_a,
            "card": card_a,
            "sub": shared_subject,
        },
    )
    await db_session.execute(
        text(
            "INSERT INTO user_identities "
            "(id, workspace_id, principal_id, auth_card_id, immutable_subject_id, "
            " subject_email_at_link) "
            "VALUES (:id, :ws, :pid, :card, :sub, 'linked-member@example.com')"
        ),
        {
            "id": uuid.uuid4(),
            "ws": ws_b,
            "pid": member_b,
            "card": card_a,
            "sub": shared_subject,
        },
    )

    server_admin = await _seed_user_with_email(
        db_session,
        ws_a,
        email="sysadmin@example.com",
        role="SERVER_ADMIN",
        display_name="SysAdmin",
    )

    # 1a. Non-colliding email provisions new principal + user_identities via kanban_app
    await _bind_clean(db_session, principal_id=ZERO_UUID, workspace_id=ws_a)
    prov = (
        await db_session.execute(
            text(
                "SELECT principal_id, identity_id "
                "FROM kb_auth.identity_provision_new_user(:ws, :card, :sub, :email, :disp)"
            ),
            {
                "ws": ws_a,
                "card": card_a,
                "sub": f"fresh-sub-{uuid.uuid4().hex}",
                "email": "fresh.user@example.com",
                "disp": "Fresh User",
            },
        )
    ).one()
    assert prov.principal_id is not None
    assert prov.identity_id is not None

    # 1b. Verified external identity member switches ws_a -> ws_b cleanly (no promotion!)
    await _bind_clean(db_session, principal_id=member_a, workspace_id=ws_a)
    sw_member = (
        await db_session.execute(
            text("SELECT workspace_id, principal_id FROM kb_auth_switch_workspace(:ws, :pid)"),
            {"ws": ws_b, "pid": member_a},
        )
    ).one()
    assert sw_member.workspace_id == ws_b
    assert sw_member.principal_id == member_b

    # 1c. Genuine SERVER_ADMIN switching to clean workspace provisions dedicated SERVER_ADMIN
    await _bind_clean(db_session, principal_id=server_admin, workspace_id=ws_a, aal_level=2)
    sw_admin = (
        await db_session.execute(
            text("SELECT workspace_id, principal_id FROM kb_auth_switch_workspace(:ws, :pid)"),
            {"ws": ws_b, "pid": server_admin},
        )
    ).one()
    assert sw_admin.workspace_id == ws_b
    assert sw_admin.principal_id != member_b


# ---------------------------------------------------------------------------
# 2. Exploit / Bypass Closure (SEC-DBRLS-004 Negative Security Invariant)
# ---------------------------------------------------------------------------
@pytest.mark.asyncio
async def test_02a_local_admin_email_automerge_blocked(
    db_session: AsyncSession,
) -> None:
    """External login claiming local_admin_credentials email raises IDENTITY_LINK_REQUIRED."""
    ws_id = await _create_workspace(db_session, slug=f"sec004-merge-{uuid.uuid4().hex[:6]}")
    card_id = await _seed_auth_card(db_session, ws_id)
    admin_id = await _seed_user_with_email(
        db_session,
        ws_id,
        email="root-admin@example.com",
        role="SERVER_ADMIN",
        display_name="Root Bootstrap Admin",
    )
    await _seed_local_admin_cred(
        db_session, principal_id=admin_id, username=f"rootadmin_{uuid.uuid4().hex[:6]}"
    )

    attacker_sub = f"attacker-sub-{uuid.uuid4().hex}"
    await _bind_clean(db_session, principal_id=ZERO_UUID, workspace_id=ws_id)

    with pytest.raises(SQLAlchemyError) as exc_info:
        async with db_session.begin_nested():
            await db_session.execute(
                text(
                    "SELECT * FROM kb_auth.identity_provision_new_user("
                    "  :ws, :card, :sub, :email, 'Attacker Admin Takeover'"
                    ")"
                ),
                {
                    "ws": ws_id,
                    "card": card_id,
                    "sub": attacker_sub,
                    "email": "Root-Admin@EXAMPLE.com",
                },
            )
    assert "IDENTITY_LINK_REQUIRED" in str(exc_info.value)

    # Confirm zero user_identities rows were attached to admin_id or attacker_sub
    await db_session.execute(text("RESET SESSION AUTHORIZATION"))
    bound_count = (
        await db_session.execute(
            text(
                "SELECT count(*) FROM user_identities "
                "WHERE principal_id = :pid OR immutable_subject_id = :sub"
            ),
            {"pid": admin_id, "sub": attacker_sub},
        )
    ).scalar_one()
    assert bound_count == 0


@pytest.mark.asyncio
async def test_02b_switch_workspace_never_matches_or_promotes_colliding_email_user(
    db_session: AsyncSession,
) -> None:
    """Ensure SERVER_ADMIN switch never selects or promotes an email-colliding user."""
    ws_home = await _create_workspace(db_session, slug=f"sec004-home-{uuid.uuid4().hex[:6]}")
    ws_target = await _create_workspace(db_session, slug=f"sec004-tgt-{uuid.uuid4().hex[:6]}")
    shared_email = "ops-admin@example.com"

    server_admin = await _seed_user_with_email(
        db_session,
        ws_home,
        email=shared_email,
        role="SERVER_ADMIN",
        display_name="Real Server Admin",
    )
    victim_member = await _seed_user_with_email(
        db_session,
        ws_target,
        email=shared_email,
        role="WORKSPACE_MEMBER",
        display_name="Low-Priv Target User",
    )

    await _bind_clean(db_session, principal_id=server_admin, workspace_id=ws_home, aal_level=2)
    sw_row = (
        await db_session.execute(
            text("SELECT workspace_id, principal_id FROM kb_auth_switch_workspace(:ws, :pid)"),
            {"ws": ws_target, "pid": server_admin},
        )
    ).one()

    assert sw_row.workspace_id == ws_target
    # Must provision a dedicated SERVER_ADMIN principal, NEVER hijack victim_member
    assert sw_row.principal_id != victim_member

    # Verify victim_member did NOT acquire SERVER_ADMIN role in role_bindings
    await db_session.execute(text("RESET SESSION AUTHORIZATION"))
    victim_roles = set(
        (
            await db_session.execute(
                text(
                    "SELECT role::text FROM role_bindings "
                    "WHERE workspace_id = :ws AND principal_id = :pid"
                ),
                {"ws": ws_target, "pid": victim_member},
            )
        )
        .scalars()
        .all()
    )
    assert victim_roles == {"WORKSPACE_MEMBER"}

    # Verify dedicated provisioned principal owns SERVER_ADMIN and synthetic email
    provisioned_roles = set(
        (
            await db_session.execute(
                text(
                    "SELECT role::text FROM role_bindings "
                    "WHERE workspace_id = :ws AND principal_id = :pid"
                ),
                {"ws": ws_target, "pid": sw_row.principal_id},
            )
        )
        .scalars()
        .all()
    )
    assert "SERVER_ADMIN" in provisioned_roles

    provisioned_email = (
        await db_session.execute(
            text("SELECT email FROM users WHERE id = :pid"),
            {"pid": sw_row.principal_id},
        )
    ).scalar_one()
    assert provisioned_email.startswith("server-admin+")
    assert provisioned_email.endswith("@local.kanban")


@pytest.mark.asyncio
async def test_02c_non_admin_colliding_email_without_identity_link_is_forbidden(
    db_session: AsyncSession,
) -> None:
    """Regular member with colliding email in target workspace (no user_identities) gets 42501."""
    ws_a = await _create_workspace(db_session, slug=f"sec004-na-{uuid.uuid4().hex[:6]}")
    ws_b = await _create_workspace(db_session, slug=f"sec004-nb-{uuid.uuid4().hex[:6]}")
    shared_email = "alice@example.com"

    member_a = await _seed_user_with_email(
        db_session, ws_a, email=shared_email, role="WORKSPACE_MEMBER", display_name="Alice A"
    )
    await _seed_user_with_email(
        db_session, ws_b, email=shared_email, role="WORKSPACE_ADMIN", display_name="Alice B"
    )

    await _bind_clean(db_session, principal_id=member_a, workspace_id=ws_a)
    with pytest.raises(SQLAlchemyError) as exc_info:
        async with db_session.begin_nested():
            await db_session.execute(
                text("SELECT * FROM kb_auth_switch_workspace(:ws, :pid)"),
                {"ws": ws_b, "pid": member_a},
            )
    assert "FORBIDDEN_WORKSPACE_SWITCH" in str(exc_info.value)


# ---------------------------------------------------------------------------
# 3. Environment & Mode Compatibility Parity (CredentialBoundary, Roles, ACLs)
# ---------------------------------------------------------------------------
@pytest.mark.asyncio
async def test_03_credential_boundary_and_role_acl_parity(
    db_session: AsyncSession,
) -> None:
    """Ensure credential boundary GUCs block SERVER_ADMIN switch; low-priv roles denied."""
    ws_a = await _create_workspace(db_session, slug=f"sec004-cb-a-{uuid.uuid4().hex[:6]}")
    ws_b = await _create_workspace(db_session, slug=f"sec004-cb-b-{uuid.uuid4().hex[:6]}")
    server_admin = await _seed_user_with_email(
        db_session, ws_a, email="sa@example.com", role="SERVER_ADMIN", display_name="SA"
    )

    # 3a. Ephemeral script context blocks workspace switch even for SERVER_ADMIN
    await _bind_clean(db_session, principal_id=server_admin, workspace_id=ws_a, aal_level=2)
    await db_session.execute(
        text("SELECT set_config('app.ephemeral_project_id', :proj, true)"),
        {"proj": str(uuid.uuid4())},
    )
    with pytest.raises(SQLAlchemyError) as exc_ephem:
        async with db_session.begin_nested():
            await db_session.execute(
                text("SELECT * FROM kb_auth_switch_workspace(:ws, :pid)"),
                {"ws": ws_b, "pid": server_admin},
            )
    assert "FORBIDDEN_WORKSPACE_SWITCH" in str(exc_ephem.value)

    # 3b. Read-only capability mask (mask=1, missing ADMIN bit 8) strips SERVER_ADMIN fast-path
    await _bind_clean(db_session, principal_id=server_admin, workspace_id=ws_a, aal_level=2)
    await db_session.execute(text("SELECT set_config('app.credential_capability_mask', '1', true)"))
    with pytest.raises(SQLAlchemyError) as exc_mask:
        async with db_session.begin_nested():
            await db_session.execute(
                text("SELECT * FROM kb_auth_switch_workspace(:ws, :pid)"),
                {"ws": ws_b, "pid": server_admin},
            )
    assert "FORBIDDEN_WORKSPACE_SWITCH" in str(exc_mask.value)

    # 3c. Cross-principal impersonation rejected (CALLER_PRINCIPAL_MISMATCH)
    await _bind_clean(db_session, principal_id=ZERO_UUID, workspace_id=ws_a)
    with pytest.raises(SQLAlchemyError) as exc_mismatch:
        async with db_session.begin_nested():
            await db_session.execute(
                text("SELECT * FROM kb_auth_switch_workspace(:ws, :pid)"),
                {"ws": ws_b, "pid": server_admin},
            )
    assert "CALLER_PRINCIPAL_MISMATCH" in str(exc_mismatch.value)

    # 3d. app_rls_reader and kanban_relay must NOT execute auth provisioning/switch RPCs
    await db_session.execute(text("RESET SESSION AUTHORIZATION"))
    prov_sig = "kb_auth.identity_provision_new_user(uuid,uuid,text,text,text)"
    sw_sig = "public.kb_auth_switch_workspace(uuid,uuid)"
    for role_name in ("app_rls_reader", "kanban_relay"):
        priv = (
            await db_session.execute(
                text(
                    "SELECT "
                    "  has_function_privilege(:r, :prov_sig, 'EXECUTE') AS prov, "
                    "  has_function_privilege(:r, :sw_sig, 'EXECUTE') AS sw"
                ),
                {"r": role_name, "prov_sig": prov_sig, "sw_sig": sw_sig},
            )
        ).one()
        assert priv.prov is False
        assert priv.sw is False


# ---------------------------------------------------------------------------
# 4. Resource, Concurrency & Boundary Limits (Input edges, SAVEPOINT, Roundtrip)
# ---------------------------------------------------------------------------
@pytest.mark.asyncio
async def test_04_input_boundaries_and_server_admin_roundtrip(
    db_session: AsyncSession,
) -> None:
    """Whitespace/NULL arguments rejected, ALREADY_LINKED enforced, roundtrip preserves users."""
    ws_a = await _create_workspace(db_session, slug=f"sec004-rt-a-{uuid.uuid4().hex[:6]}")
    ws_b = await _create_workspace(db_session, slug=f"sec004-rt-b-{uuid.uuid4().hex[:6]}")
    card_id = await _seed_auth_card(db_session, ws_a)

    server_admin = await _seed_user_with_email(
        db_session,
        ws_a,
        email="roundtrip-sa@example.com",
        role="SERVER_ADMIN",
        display_name="Roundtrip Admin",
    )

    # 4a. Blank/whitespace subject & email rejected cleanly with NULL_ARGUMENT
    await _bind_clean(db_session, principal_id=ZERO_UUID, workspace_id=ws_a)
    for bad_sub, bad_email in [
        ("   ", "valid@example.com"),
        ("valid-sub", "   "),
        (None, "valid@example.com"),
        ("valid-sub", None),
    ]:
        with pytest.raises(SQLAlchemyError) as exc_arg:
            async with db_session.begin_nested():
                await db_session.execute(
                    text(
                        "SELECT * FROM kb_auth.identity_provision_new_user("
                        "  :ws, :card, :sub, :email, 'Test'"
                        ")"
                    ),
                    {"ws": ws_a, "card": card_id, "sub": bad_sub, "email": bad_email},
                )
        assert "NULL_ARGUMENT" in str(exc_arg.value)

    # 4b. Duplicate (card, subject) raises IDENTITY_ALREADY_LINKED even under SAVEPOINT
    dup_sub = f"dup-sub-{uuid.uuid4().hex}"
    await db_session.execute(
        text(
            "SELECT * FROM kb_auth.identity_provision_new_user("
            "  :ws, :card, :sub, 'first@example.com', 'First'"
            ")"
        ),
        {"ws": ws_a, "card": card_id, "sub": dup_sub},
    )
    with pytest.raises(SQLAlchemyError) as exc_dup:
        async with db_session.begin_nested():
            await db_session.execute(
                text(
                    "SELECT * FROM kb_auth.identity_provision_new_user("
                    "  :ws, :card, :sub, 'different@example.com', 'Dup'"
                    ")"
                ),
                {"ws": ws_a, "card": card_id, "sub": dup_sub},
            )
    assert "IDENTITY_ALREADY_LINKED" in str(exc_dup.value)

    # 4c. SERVER_ADMIN roundtrip ws_a -> ws_b -> ws_a succeeds without email unique conflict
    await _bind_clean(db_session, principal_id=server_admin, workspace_id=ws_a, aal_level=2)
    row_b = (
        await db_session.execute(
            text("SELECT workspace_id, principal_id FROM kb_auth_switch_workspace(:ws, :pid)"),
            {"ws": ws_b, "pid": server_admin},
        )
    ).one()
    assert row_b.workspace_id == ws_b

    await _bind_clean(db_session, principal_id=row_b.principal_id, workspace_id=ws_b, aal_level=2)
    row_a2 = (
        await db_session.execute(
            text("SELECT workspace_id, principal_id FROM kb_auth_switch_workspace(:ws, :pid)"),
            {"ws": ws_a, "pid": row_b.principal_id},
        )
    ).one()
    assert row_a2.workspace_id == ws_a
    assert row_a2.principal_id != server_admin
