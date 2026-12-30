# Copyright 2026 Kanban Platform Contributors
# Apache-2.0 License. See LICENSE for details.
"""Group-granted admin AAL2 and LAST_FACTOR integration tests under FORCE RLS (KAN-918)."""

from __future__ import annotations

import uuid
from dataclasses import dataclass
from typing import TYPE_CHECKING

import pytest
from sqlalchemy import text
from sqlalchemy.exc import IntegrityError
from sqlalchemy.ext.asyncio import create_async_engine

from database.session import RLSContext, RLSSessionFactory
from database.testing.pg_harness import build_dsn
from kanban.api.deps import PrincipalContext
from kanban.api.v1 import auth_mfa
from kanban.security.boundary import CredentialBoundary
from kanban.tests.api.conftest import SeededUser
from kanban.tests.security import helpers as h

if TYPE_CHECKING:
    from collections.abc import AsyncIterator, Awaitable, Callable

    import httpx
    from sqlalchemy.ext.asyncio import AsyncEngine

    from kanban.tests.api.conftest import ApiEnv

pytestmark = pytest.mark.committed_db
_CASES = [("WORKSPACE_ADMIN", "workspace", False), ("PROJECT_ADMIN", "project", True)]
_SA = "SELECT app_principal_has_role(NULL, ARRAY['SERVER_ADMIN'])"
_POL = (
    "SELECT 1 WHERE app_principal_has_role(NULL, ARRAY['SERVER_ADMIN']) "
    "OR EXISTS (SELECT 1 FROM role_bindings WHERE (principal_id = :p_id "
    "OR principal_id = ANY(app_effective_principal_set())) AND ((role = 'SERVER_ADMIN' "
    "AND scope_type = 'server') OR role IN ('WORKSPACE_ADMIN', 'PROJECT_ADMIN'))) LIMIT 1"
)
_PRE_FIX_POL = (
    "SELECT 1 WHERE app_principal_has_role(NULL, ARRAY['SERVER_ADMIN']) "
    "OR EXISTS (SELECT 1 FROM role_bindings WHERE principal_id = :p_id "
    "AND role IN ('SERVER_ADMIN', 'WORKSPACE_ADMIN', 'PROJECT_ADMIN')) LIMIT 1"
)
_RC, _PC, _CB = RLSContext, PrincipalContext, CredentialBoundary
_EMPTY: frozenset[uuid.UUID] = frozenset()
_BP, _TOTP = "/api/v1/admin/projects/{}/blueprint".format, "/api/v1/auth/mfa/totp"


async def _assert_non_bypass_kanban_app_rls(
    fac: RLSSessionFactory, ws: uuid.UUID, uid: uuid.UUID, groups: tuple[uuid.UUID, ...]
) -> None:
    """Verify non-bypass kanban_app, FORCE RLS on role_bindings, and effective principal set."""
    qr = "SELECT current_user, rolsuper, rolbypassrls FROM pg_roles WHERE rolname=current_user"
    qb = "SELECT relforcerowsecurity FROM pg_class WHERE relname='role_bindings'"
    async with fac.session(_RC(uid, ws, aal_level=2)) as s:
        assert (await s.execute(text(qr))).one() == ("kanban_app", False, False)
        assert (await s.execute(text(qb))).scalar_one() is True
        eff = set((await s.execute(text("SELECT app_effective_principal_set()"))).scalar_one())
        assert uid in eff
        assert all(g in eff for g in groups)


@dataclass(frozen=True, slots=True)
class _Env:
    api: ApiEnv
    fac: RLSSessionFactory
    mk_u: Callable[..., Awaitable[SeededUser]]
    mk_p: Callable[..., Awaitable[uuid.UUID]]
    as_p: Callable[..., httpx.AsyncClient]

    async def seed_grp(
        self, ws: uuid.UUID, uid: uuid.UUID, spec: tuple[str, str, uuid.UUID | None, bool]
    ) -> tuple[uuid.UUID, ...]:
        role, scope, pid, nested = spec
        s = self.api.seed
        pg = await h.create_group(s, ws, f"P {role}")
        cg = await h.create_group(s, ws, f"C {role}") if nested else None
        for g, m in ((cg, uid), (pg, cg)) if cg is not None else ((pg, uid),):
            await h.add_group_member(s, ws, g, m)
        await h.add_role_binding(s, ws, pg, role=role, scope_type=scope, project_id=pid)
        await h.rebuild_era(s, ws)
        await s.commit()
        g_ids = (pg, cg) if cg is not None else (pg,)
        await _assert_non_bypass_kanban_app_rls(self.fac, ws, uid, g_ids)
        return g_ids

    async def enroll(self, uid: uuid.UUID) -> None:
        s, b, d = self.api.seed, b"\x01" + b"\x00" * 28, b"\x01" + b"\x00" * 44
        await s.execute(
            text("SELECT kb_auth.totp_enroll(:p,:b,:d,'k')"), {"p": uid, "b": b, "d": d}
        )
        res = await s.execute(text("SELECT id FROM kb_auth.totp_get_pending(:p)"), {"p": uid})
        await s.execute(text("SELECT kb_auth.totp_confirm(:fid, 100)"), {"fid": res.scalar_one()})
        await s.commit()

    async def has_adm(self, ctx: RLSContext, p: PrincipalContext) -> bool:
        async with self.fac.session(ctx) as s:
            return await auth_mfa._has_admin_role_binding(s, p)  # noqa: SLF001


@pytest.fixture
async def env(  # noqa: PLR0913, PLR0917
    api_env: ApiEnv,
    pg_worker_db: AsyncEngine,
    make_user: Callable[..., Awaitable[SeededUser]],
    make_project: Callable[..., Awaitable[uuid.UUID]],
    as_principal: Callable[..., httpx.AsyncClient],
    monkeypatch: pytest.MonkeyPatch,
) -> AsyncIterator[_Env]:
    """Bundle ASGI/RLS fixtures and dispose kanban_app engine after each test."""
    for k in ("KANBAN_KEYRING_FILE", "KB_KEYRING_PATH"):
        monkeypatch.delenv(k, raising=False)
    for k in ("KANBAN_MASTER_KEK", "KANBAN_AUTH_PEPPER", "KANBAN_SESSION_HMAC_KEY"):
        monkeypatch.setenv(k, "a" * 43)
    monkeypatch.setenv("KANBAN_MASTER_KEK_KID", "kid")
    db = pg_worker_db.url.database or "kanban_test"
    host = str(pg_worker_db.url.query.get("host", "/tmp/kb-pgsock"))
    eng = create_async_engine(build_dsn(db, host, "kanban_app"), pool_size=2)
    try:
        yield _Env(api_env, RLSSessionFactory(eng), make_user, make_project, as_principal)
    finally:
        await eng.dispose()


async def test_non_bypass_kanban_app_force_rls_and_group_closure(env: _Env) -> None:
    """Verify non-bypass kanban_app FORCE RLS, group closure, and fail-closed checks."""
    s, own, usr = env.api.seed, await env.mk_u("c_own"), await env.mk_u("c_usr")
    ws, pid = usr.workspace_id, await env.mk_p("CLOS", created_by=own)
    url, other = _BP(pid), await h.create_workspace(s, name="O")
    groups = await env.seed_grp(ws, usr.id, ("WORKSPACE_ADMIN", "workspace", None, True))
    await env.enroll(usr.id)
    bad = await h.create_group(s, ws, "Bad Scope")
    with pytest.raises(IntegrityError):
        await h.add_role_binding(s, ws, bad, role="SERVER_ADMIN", scope_type="workspace")
    await s.rollback()
    b = _CB("workspace", "admin", frozenset({other}), has_aal2_provenance=True)
    cm = env.as_p(usr, scopes=("admin",), aal_level=2)
    mis = _PC(usr.id, ws, ("admin",), 2, credential_boundary=b)
    env.api.resolver.principal = mis
    assert (await cm.get(url)).json()["code"] == "CREDENTIAL_SCOPE_VIOLATION"
    assert not await env.has_adm(_RC(usr.id, ws, aal_level=2, credential_boundary=b), mis)
    await s.execute(text("UPDATE principals SET status='DISABLED' WHERE id=:g"), {"g": groups[0]})
    await s.commit()
    assert (await env.as_p(usr, aal_level=2).get(url)).json()["code"] == "FORBIDDEN"
    assert (rp := env.api.resolver.principal) is not None
    assert not await env.has_adm(_RC(usr.id, ws, aal_level=2), rp)


@pytest.mark.parametrize("case", _CASES)
async def test_group_workspace_and_project_admin_aal1_rejected_and_fresh_aal2_allowed(
    env: _Env, case: tuple[str, str, bool]
) -> None:
    """Group-granted WORKSPACE_ADMIN and PROJECT_ADMIN enforce MFA and fresh AAL2."""
    role, scope, nested = case
    own, usr = await env.mk_u(f"o_{role[:3]}"), await env.mk_u(f"a_{role[:3]}")
    pid = await env.mk_p(f"ADM{role[:4]}", created_by=own)
    spec = (role, scope, pid if scope == "project" else None, nested)
    await env.seed_grp(usr.workspace_id, usr.id, spec)
    c1, url = env.as_p(usr, aal_level=1), _BP(pid)
    assert getattr(env.api.resolver.principal, "is_server_admin", None) is False
    assert (await c1.get(url)).json()["code"] == "MFA_ENROLLMENT_REQUIRED"
    await env.enroll(usr.id)
    assert (await c1.get(url)).json()["code"] == "AAL2_REQUIRED"
    assert (r2 := await env.as_p(usr, aal_level=2).get(url)).status_code == 200
    assert r2.json()["identifier"] == f"ADM{role[:4]}"


async def test_nested_group_server_admin_last_factor_blocked_with_flag_false(env: _Env) -> None:
    """Nested-group SERVER_ADMIN with is_server_admin=False is enforced in home and secondary WS."""
    s, usr = env.api.seed, await env.mk_u("nested_sa")
    hw, hp = usr.workspace_id, await env.mk_p("HOMEWS", created_by=usr)
    sw = await h.create_workspace(s, name="Sec WS")
    sp = await h.create_project(s, sw, identifier="SECWS", created_by_id=usr.id)
    await h.rebuild_era(s, sw)
    await env.seed_grp(hw, usr.id, ("SERVER_ADMIN", "server", None, True))
    await env.enroll(usr.id)
    async with env.fac.session(_RC(usr.id, sw, aal_level=2)) as rs:
        assert (await rs.execute(text("SELECT 1 FROM role_bindings LIMIT 1"))).scalar() is None
        assert (await rs.execute(text(_SA))).scalar_one() is True
    for ws_id, pid, ident in ((hw, hp, "HOMEWS"), (sw, sp, "SECWS")):
        su, url = SeededUser(usr.id, ws_id, usr.handle), _BP(pid)
        c1 = env.as_p(su, aal_level=1)
        assert getattr(env.api.resolver.principal, "is_server_admin", None) is False
        assert (await c1.get(url)).json()["code"] == "AAL2_REQUIRED"
        r2 = await (c2 := env.as_p(su, aal_level=2)).get(url)
        assert (r2.status_code, r2.json()["identifier"]) == (200, ident)
        assert (await c2.delete(_TOTP)).json()["code"] == "LAST_FACTOR"
    pr = {"i": uuid.uuid4(), "p": usr.id, "c": uuid.uuid4().bytes, "k": b"\xa5\x01"}
    qw = "INSERT INTO webauthn_credentials(id,principal_id,credential_id,public_key,sign_count)"
    await s.execute(text(f"{qw}VALUES(:i,:p,:c,:k,0)"), pr)
    await s.commit()
    assert (await c2.delete(_TOTP)).status_code == 200
    rw = await c2.delete(f"/api/v1/auth/webauthn/credentials/{pr['i']}")
    assert rw.json()["code"] == "LAST_FACTOR"


async def test_regular_group_non_admin_member_receives_403_forbidden(env: _Env) -> None:
    """Non-admin nested regular group member gets 403 FORBIDDEN at AAL2 and can delete sole TOTP."""
    own, mem = await env.mk_u("reg_own"), await env.mk_u("reg_mem")
    pid = await env.mk_p("REGGRP", created_by=own)
    await env.seed_grp(mem.workspace_id, mem.id, ("WORKSPACE_MEMBER", "workspace", None, True))
    await env.enroll(mem.id)
    client = env.as_p(mem, aal_level=2)
    assert (await client.get(_BP(pid))).json()["code"] == "FORBIDDEN"
    assert (await client.delete(_TOTP)).status_code == 200


async def test_credential_boundary_guc_parity_across_policy_and_auth_mfa(env: _Env) -> None:
    """Verify policy.py and auth_mfa.py agree across boundary and ephemeral GUCs."""
    s, u = env.api.seed, await env.mk_u("guc_sa")
    hw, hp = u.workspace_id, await env.mk_p("GUCHOME", created_by=u)
    sw = await h.create_workspace(s, name="GUC Sec")
    await h.rebuild_era(s, sw)
    await env.seed_grp(hw, u.id, ("SERVER_ADMIN", "server", None, True))
    await env.enroll(u.id)
    ai, cp = "/api/v1/admin/ai/providers", frozenset({hp})
    for ws, ctx, exp in (
        (hw, _RC(u.id, hw, aal_level=2, credential_projects=cp), True),
        (sw, _RC(u.id, sw, aal_level=2, credential_projects=cp), False),
        (hw, _RC(u.id, hw, aal_level=2, credential_workspaces=_EMPTY), False),
        (hw, _RC(u.id, hw, aal_level=2, ephemeral_project_id=hp), True),
        (sw, _RC(u.id, sw, aal_level=2, ephemeral_project_id=hp), False),
    ):
        async with env.fac.session(ctx) as rs:
            assert (await rs.execute(text(_SA))).scalar_one() is False
            assert ((await rs.execute(text(_POL), {"p_id": u.id})).scalar() is not None) is exp
        assert await env.has_adm(ctx, _PC(u.id, ws, ("admin",), 2)) is exp
    bn = _CB("workspace", "admin", _EMPTY, has_aal2_provenance=True)
    ca = env.as_p(u, scopes=("admin",), aal_level=2)
    env.api.resolver.principal = _PC(u.id, hw, ("admin",), 2, credential_boundary=bn)
    assert (await ca.get(ai)).json()["code"] == "CREDENTIAL_SCOPE_VIOLATION"
    be = _CB("project", "agent", frozenset({hw}), cp, has_aal2_provenance=True)
    cg = env.as_p(u, scopes=("agent",), aal_level=2)
    env.api.resolver.principal = _PC(
        u.id, hw, ("agent",), 2, ephemeral_project_id=hp, credential_boundary=be
    )
    assert (await cg.get(ai)).json()["code"] == "AAL2_REQUIRED"


@pytest.mark.parametrize("case", _CASES)
async def test_differential_prefix_vs_kan918_predicate_for_group_admins(
    env: _Env, case: tuple[str, str, bool]
) -> None:
    """Differential test: pre-fix predicate misses group bindings that KAN-918 admits under RLS."""
    role, scope, nested = case
    own, usr = await env.mk_u(f"do_{role[:3]}"), await env.mk_u(f"da_{role[:3]}")
    ws = usr.workspace_id
    pid = await env.mk_p(f"DIF{role[:4]}", created_by=own)
    spec = (role, scope, pid if scope == "project" else None, nested)
    groups = await env.seed_grp(ws, usr.id, spec)
    group_with_binding = groups[0]
    ctx = _RC(usr.id, ws, aal_level=2)
    async with env.fac.session(ctx) as rs:
        role_row = (
            await rs.execute(
                text(
                    "SELECT current_user, rolsuper, rolbypassrls "
                    "FROM pg_roles WHERE rolname = current_user"
                )
            )
        ).one()
        assert role_row == ("kanban_app", False, False)
        force_rls = (
            await rs.execute(
                text("SELECT relforcerowsecurity FROM pg_class WHERE relname = 'role_bindings'")
            )
        ).scalar_one()
        assert force_rls is True
        direct_cnt = (
            await rs.execute(
                text("SELECT count(*) FROM role_bindings WHERE principal_id = :p_id"),
                {"p_id": usr.id},
            )
        ).scalar_one()
        group_cnt = (
            await rs.execute(
                text("SELECT count(*) FROM role_bindings WHERE principal_id = :g_id"),
                {"g_id": group_with_binding},
            )
        ).scalar_one()
        assert direct_cnt == 0
        assert group_cnt >= 1
        assert (await rs.execute(text(_SA))).scalar_one() is False
        pre_fix_hit = (await rs.execute(text(_PRE_FIX_POL), {"p_id": usr.id})).scalar()
        kan918_hit = (await rs.execute(text(_POL), {"p_id": usr.id})).scalar()
        assert pre_fix_hit is None
        assert kan918_hit == 1
    assert await env.has_adm(ctx, _PC(usr.id, ws, ("session",), 2)) is True
