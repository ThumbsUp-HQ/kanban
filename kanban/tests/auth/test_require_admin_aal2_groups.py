# Copyright 2026 Kanban Platform Contributors
# Apache-2.0 License. See LICENSE for details.
"""Group-granted admin AAL2 and LAST_FACTOR integration tests under FORCE RLS (KAN-918)."""

from __future__ import annotations

import os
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
from kanban.tests.api.test_auth_mfa_fail_closed import _assert_non_bypass_kanban_app_rls
from kanban.tests.security import helpers as h

if TYPE_CHECKING:
    from collections.abc import AsyncIterator, Awaitable, Callable

    import httpx
    from sqlalchemy.ext.asyncio import AsyncEngine

    from kanban.tests.api.conftest import ApiEnv

pytestmark = pytest.mark.committed_db
_CASES = [("WORKSPACE_ADMIN", "workspace", False), ("PROJECT_ADMIN", "project", True)]


@dataclass(frozen=True, slots=True)
class _Env:
    api: ApiEnv
    db: AsyncEngine
    fac: RLSSessionFactory
    mk_u: Callable[..., Awaitable[SeededUser]]
    mk_p: Callable[..., Awaitable[uuid.UUID]]
    as_p: Callable[..., httpx.AsyncClient]


@pytest.fixture
async def env(
    api_env: ApiEnv,
    pg_worker_db: AsyncEngine,
    make_user: Callable[..., Awaitable[SeededUser]],
    make_project: Callable[..., Awaitable[uuid.UUID]],
    as_principal: Callable[..., httpx.AsyncClient],
) -> AsyncIterator[_Env]:
    """Bundle ASGI/RLS fixtures and dispose kanban_app engine after each test."""
    db = pg_worker_db.url.database or "kanban_test"
    host = os.environ.get("KB_TEST_PGHOST", "/tmp/kb-pgsock")
    eng = create_async_engine(build_dsn(database=db, host=host, user="kanban_app"), pool_size=2)
    try:
        fac = RLSSessionFactory(eng)
        yield _Env(api_env, pg_worker_db, fac, make_user, make_project, as_principal)
    finally:
        await eng.dispose()


async def _seed_grp(
    env: _Env, ws: uuid.UUID, uid: uuid.UUID, spec: tuple[str, str, uuid.UUID | None, bool]
) -> tuple[uuid.UUID, ...]:
    role, scope, pid, nested = spec
    s = env.api.seed
    pg = await h.create_group(s, ws, f"P {role}")
    cg = await h.create_group(s, ws, f"C {role}") if nested else None
    for g, m in ((cg, uid), (pg, cg)) if cg is not None else ((pg, uid),):
        await h.add_group_member(s, ws, g, m)
    await h.add_role_binding(s, ws, pg, role=role, scope_type=scope, project_id=pid)
    await h.rebuild_era(s, ws)
    return (pg, cg) if cg is not None else (pg,)


async def _enroll(env: _Env, uid: uuid.UUID) -> None:
    s, b, d = env.api.seed, b"\x01" + b"\x00" * 28, b"\x01" + b"\x00" * 44
    await s.execute(text("SELECT kb_auth.totp_enroll(:p,:b,:d,'k')"), {"p": uid, "b": b, "d": d})
    res = await s.execute(text("SELECT id FROM kb_auth.totp_get_pending(:p)"), {"p": uid})
    await s.execute(text("SELECT kb_auth.totp_confirm(:fid, 100)"), {"fid": res.scalar_one()})


async def _has_adm(
    env: _Env, ws: uuid.UUID, p: PrincipalContext, b: CredentialBoundary | None = None
) -> bool:
    ctx = RLSContext(p.principal_id, ws, aal_level=2, credential_boundary=b)
    async with env.fac.session(ctx) as s:
        return await auth_mfa._has_admin_role_binding(s, p)  # noqa: SLF001


def _keys(mp: pytest.MonkeyPatch) -> None:
    for k in ("KANBAN_KEYRING_FILE", "KB_KEYRING_PATH"):
        mp.delenv(k, raising=False)
    for k in ("KANBAN_MASTER_KEK", "KANBAN_AUTH_PEPPER", "KANBAN_SESSION_HMAC_KEY"):
        mp.setenv(k, "a" * 43)
    mp.setenv("KANBAN_MASTER_KEK_KID", "kid")


async def test_non_bypass_kanban_app_force_rls_and_group_closure(env: _Env) -> None:
    """Verify non-bypass kanban_app FORCE RLS, group closure, and fail-closed checks."""
    s, own, usr = env.api.seed, await env.mk_u("c_own"), await env.mk_u("c_usr")
    ws, pid = usr.workspace_id, await env.mk_p("CLOS", created_by=own)
    url, other = (
        f"/api/v1/admin/projects/{pid}/blueprint",
        await h.create_workspace(s, name="Other"),
    )
    groups = await _seed_grp(env, ws, usr.id, ("WORKSPACE_ADMIN", "workspace", None, True))
    await _enroll(env, usr.id)
    await s.commit()
    await _assert_non_bypass_kanban_app_rls(env.db, ws, usr.id, groups)
    bad = await h.create_group(s, ws, "Bad Scope")
    with pytest.raises(IntegrityError):
        await h.add_role_binding(s, ws, bad, role="SERVER_ADMIN", scope_type="workspace")
    await s.rollback()
    ws_al = frozenset({other})
    b = CredentialBoundary("workspace", "admin", ws_al, has_aal2_provenance=True)
    cm = env.as_p(usr, scopes=("admin",), aal_level=2)
    mis = PrincipalContext(usr.id, ws, ("admin",), 2, credential_boundary=b)
    env.api.resolver.principal = mis
    assert (await cm.get(url)).json()["code"] == "CREDENTIAL_SCOPE_VIOLATION"
    assert not await _has_adm(env, ws, mis, b)
    await s.execute(text("UPDATE principals SET status='DISABLED' WHERE id=:g"), {"g": groups[0]})
    await s.commit()
    assert (await env.as_p(usr, aal_level=2).get(url)).json()["code"] == "FORBIDDEN"
    assert env.api.resolver.principal is not None
    assert not await _has_adm(env, ws, env.api.resolver.principal)


@pytest.mark.parametrize("case", _CASES)
async def test_group_workspace_and_project_admin_aal1_rejected_and_fresh_aal2_allowed(
    env: _Env, case: tuple[str, str, bool]
) -> None:
    """Group-granted WORKSPACE_ADMIN and PROJECT_ADMIN enforce MFA and fresh AAL2."""
    role, scope, nested = case
    own, usr = await env.mk_u(f"o_{role[:3]}"), await env.mk_u(f"a_{role[:3]}")
    pid = await env.mk_p(f"ADM{role[:4]}", created_by=own)
    spec = (role, scope, pid if scope == "project" else None, nested)
    groups = await _seed_grp(env, usr.workspace_id, usr.id, spec)
    await env.api.seed.commit()
    await _assert_non_bypass_kanban_app_rls(env.db, usr.workspace_id, usr.id, groups)
    c1, url = env.as_p(usr, aal_level=1), f"/api/v1/admin/projects/{pid}/blueprint"
    assert env.api.resolver.principal is not None
    assert env.api.resolver.principal.is_server_admin is False
    assert (await c1.get(url)).json()["code"] == "MFA_ENROLLMENT_REQUIRED"
    await _enroll(env, usr.id)
    await env.api.seed.commit()
    assert (await c1.get(url)).json()["code"] == "AAL2_REQUIRED"
    assert (r2 := await env.as_p(usr, aal_level=2).get(url)).status_code == 200
    assert r2.json()["identifier"] == f"ADM{role[:4]}"


async def test_nested_group_server_admin_last_factor_blocked_with_flag_false(
    env: _Env, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Nested-group SERVER_ADMIN with is_server_admin=False is enforced in home and secondary WS."""
    _keys(monkeypatch)
    s, usr = env.api.seed, await env.mk_u("nested_sa")
    h_ws, h_pid = usr.workspace_id, await env.mk_p("HOMEWS", created_by=usr)
    groups = await _seed_grp(env, h_ws, usr.id, ("SERVER_ADMIN", "server", None, True))
    await _enroll(env, usr.id)
    s_ws = await h.create_workspace(s, name="Sec WS")
    s_pid = await h.create_project(s, s_ws, identifier="SECWS", created_by_id=usr.id)
    await h.rebuild_era(s, s_ws)
    await s.commit()
    await _assert_non_bypass_kanban_app_rls(env.db, h_ws, usr.id, groups)
    sa_sql = "SELECT app_principal_has_role(NULL, ARRAY['SERVER_ADMIN'])"
    async with env.fac.session(RLSContext(usr.id, s_ws, aal_level=2)) as rs:
        assert (await rs.execute(text("SELECT 1 FROM role_bindings LIMIT 1"))).scalar() is None
        assert (await rs.execute(text(sa_sql))).scalar_one() is True
    for ws_id, pid, ident in ((h_ws, h_pid, "HOMEWS"), (s_ws, s_pid, "SECWS")):
        su, url = SeededUser(usr.id, ws_id, usr.handle), f"/api/v1/admin/projects/{pid}/blueprint"
        c1 = env.as_p(su, aal_level=1)
        assert env.api.resolver.principal is not None
        assert env.api.resolver.principal.is_server_admin is False
        assert (await c1.get(url)).json()["code"] == "AAL2_REQUIRED"
        r2 = await (c2 := env.as_p(su, aal_level=2)).get(url)
        assert (r2.status_code, r2.json()["identifier"]) == (200, ident)
        assert (await c2.delete("/api/v1/auth/mfa/totp")).json()["code"] == "LAST_FACTOR"
    pr = {"i": uuid.uuid4(), "p": usr.id, "c": uuid.uuid4().bytes, "k": b"\xa5\x01"}
    qw = "INSERT INTO webauthn_credentials(id,principal_id,credential_id,public_key,sign_count)"
    await s.execute(text(f"{qw}VALUES(:i,:p,:c,:k,0)"), pr)
    await s.commit()
    assert (await c2.delete("/api/v1/auth/mfa/totp")).status_code == 200
    rw = await c2.delete(f"/api/v1/auth/webauthn/credentials/{pr['i']}")
    assert (rw.status_code, rw.json()["code"]) == (409, "LAST_FACTOR")


async def test_regular_group_non_admin_member_receives_403_forbidden(
    env: _Env, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Non-admin nested regular group member gets 403 FORBIDDEN at AAL2 and can delete sole TOTP."""
    _keys(monkeypatch)
    own, mem = await env.mk_u("reg_own"), await env.mk_u("reg_mem")
    pid = await env.mk_p("REGGRP", created_by=own)
    spec = ("WORKSPACE_MEMBER", "workspace", None, True)
    groups = await _seed_grp(env, mem.workspace_id, mem.id, spec)
    await _enroll(env, mem.id)
    await env.api.seed.commit()
    await _assert_non_bypass_kanban_app_rls(env.db, mem.workspace_id, mem.id, groups)
    client = env.as_p(mem, aal_level=2)
    res = await client.get(f"/api/v1/admin/projects/{pid}/blueprint")
    assert (res.status_code, res.json()["code"]) == (403, "FORBIDDEN")
    assert (await client.delete("/api/v1/auth/mfa/totp")).status_code == 200
