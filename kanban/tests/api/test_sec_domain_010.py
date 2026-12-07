# Copyright 2026 Kanban Platform Contributors
# Apache-2.0 License. See LICENSE for details.
"""Security regression and non-regression tests for KAN-829 (SEC-DOMAIN-010).

Covers:
1. Authorized Happy-Path Non-Regression (Positive): active USER/AGENT principals with
   VIEW on the target project appear in assignee view buckets; query/search/activity
   cursor pagination succeeds cleanly with HKDF-derived SESSION_HMAC_KEY subkeys.
2. Exploit / Bypass Closure (CWE-798 / principal enumeration):
   - _fetch_assignee_buckets excludes non-project users, non-ACTIVE principals, and GROUPs.
   - Legacy hardcoded cursor secrets ('kb-query-engine-signer-v1',
     'kanban-search-cursor-secret-signing-key', b'kanban-activity-cursor-hmac-secret-v1')
     fail closed with 422 INVALID_CURSOR.
   - Missing key material outside PYTEST_CURRENT_TEST fails closed with 500
     KEY_MATERIAL_UNAVAILABLE.
3. Environment & Mode Compatibility Parity: keyring file, env var, standalone, and
   production ASGI parity produce deterministic HKDF-separated subkeys.
4. Resource & Boundary Limits: malformed env key rejection (500), cross-purpose HKDF
   isolation, descending/ascending query cursor boundaries, and removal of defaults.
"""

from __future__ import annotations

import base64
import hashlib
import hmac
import json
import os
import stat
import uuid
from datetime import UTC, datetime
from types import SimpleNamespace
from typing import TYPE_CHECKING

import httpx
import pytest
from sqlalchemy import text
from sqlalchemy.ext.asyncio import AsyncEngine, create_async_engine

from database.session import RLSSessionFactory
from database.testing.pg_harness import build_dsn
from kanban.api.deps import PrincipalContext
from kanban.api.problems import ProblemException
from kanban.api.v1.schemas.activity import ActivityItemResponse
from kanban.app import create_app
from kanban.security.keys import derive_subkey
from kanban.security.ratelimit.decorator import build_rate_limiter
from kanban.services import activity_feed, query_engine, search
from kanban.services.activity import ActivityCategory, ActivityEventType, record_activity
from kanban.settings import Settings
from kanban.tests.security.helpers import (
    add_acl_entry,
    add_role_binding,
    create_agent,
    create_group,
    rebuild_era,
)

if TYPE_CHECKING:
    from collections.abc import Awaitable, Callable
    from pathlib import Path

    from kanban.tests.api.conftest import ApiEnv, SeededUser

pytestmark = pytest.mark.committed_db


def _b64(raw: bytes) -> str:
    """Encode raw bytes as unpadded base64url."""
    return base64.urlsafe_b64encode(raw).decode("ascii").rstrip("=")


def _mint_raw_query_cursor(sort_val: str, issue_id: uuid.UUID, q_hash: str, secret: str) -> str:
    """Forge a query cursor signed with an explicit plaintext secret string."""
    raw = f"{sort_val}|{issue_id}|{q_hash}"
    sig = hmac.new(secret.encode(), raw.encode(), hashlib.sha256).hexdigest()
    pkt = {"v": sort_val, "i": str(issue_id), "q": q_hash, "s": sig}
    return (
        base64.urlsafe_b64encode(json.dumps(pkt, separators=(",", ":")).encode())
        .decode("ascii")
        .rstrip("=")
    )


async def test_sec_domain_010_authorized_happy_path_assignee_buckets_and_cursors(
    api_env: ApiEnv,
    make_user: Callable[..., Awaitable[SeededUser]],
    make_project: Callable[..., Awaitable[uuid.UUID]],
    as_principal: Callable[..., httpx.AsyncClient],
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Case 1: Authorized assignee buckets and cursor pagination work across all 3 services."""
    monkeypatch.setenv("KANBAN_SESSION_HMAC_KEY", _b64(b"H" * 32))
    admin = await make_user("dom10_adm", workspace_role="WORKSPACE_ADMIN")
    member = await make_user("dom10_mem")
    proj_id = await make_project(
        "D10H", created_by=admin, roles={admin: "PROJECT_ADMIN", member: "MEMBER"}
    )
    agent_id = await create_agent(api_env.seed, api_env.workspace_id, display_name="Dom10 Agent")
    await add_role_binding(
        api_env.seed, api_env.workspace_id, agent_id, "MEMBER", project_id=proj_id
    )
    await rebuild_era(api_env.seed, api_env.workspace_id)
    await api_env.seed.commit()

    client = as_principal(member)
    created_issues: list[tuple[str, uuid.UUID]] = []
    for title in ("First queryable item", "Second queryable item"):
        r_iss = await client.post(
            "/api/v1/projects/D10H/issues",
            json={"summary": title, "priority": "low"},
        )
        assert r_iss.status_code == 201
        created_issues.append((r_iss.json()["key"], uuid.UUID(r_iss.json()["id"])))

    r_q1 = await client.post(
        "/api/v1/projects/D10H/issues:query",
        json={"group_by": "assignee", "limit": 1, "sort_by": "sequence_id", "sort_dir": "asc"},
    )
    assert r_q1.status_code == 200, r_q1.text
    q1 = r_q1.json()
    bucket_keys = {b["key"] for b in q1["groups"]}
    assert f"assignee:{member.id}" in bucket_keys
    assert f"assignee:{agent_id}" in bucket_keys
    assert "assignee:unassigned" in bucket_keys
    assert q1["next_cursor"]

    r_q2 = await client.post(
        "/api/v1/projects/D10H/issues:query",
        json={
            "group_by": "assignee",
            "limit": 1,
            "sort_by": "sequence_id",
            "sort_dir": "asc",
            "cursor": q1["next_cursor"],
        },
    )
    assert r_q2.status_code == 200

    # Search & activity feed pagination work end-to-end with HKDF keys
    r_search = await client.get("/api/v1/search?q=queryable&limit=1")
    assert r_search.status_code == 200
    assert r_search.json()["next_cursor"]
    r_search2 = await client.get(
        f"/api/v1/search?q=queryable&limit=1&cursor={r_search.json()['next_cursor']}"
    )
    assert r_search2.status_code == 200

    r_act = await client.get("/api/v1/projects/D10H/activity?limit=1")
    assert r_act.status_code == 200
    assert r_act.json()["next_cursor"]

    await _assert_activity_feed_edge_paths(
        api_env, client, admin, member, proj_id, created_issues[0], monkeypatch
    )


async def _assert_activity_feed_edge_paths(  # noqa: PLR0913, PLR0917
    api_env: ApiEnv,
    client: httpx.AsyncClient,
    admin: SeededUser,
    member: SeededUser,
    proj_id: uuid.UUID,
    issue_info: tuple[str, uuid.UUID],
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Exercise encrypted activity payloads, creator override labels, and cursor error paths."""
    monkeypatch.setenv("KANBAN_MASTER_KEK", _b64(b"M" * 32))
    monkeypatch.setenv("KANBAN_AUTH_PEPPER", _b64(b"P" * 32))
    issue_key, issue_id = issue_info
    async with api_env.seed.begin_nested():
        await record_activity(
            api_env.seed,
            workspace_id=api_env.workspace_id,
            object_id=issue_id,
            actor_principal_id=admin.id,
            event_type=ActivityEventType.COMMENT_CREATED,
            payload={"comment_id": str(uuid.uuid4())},
            encrypt_payload=True,
        )
    await api_env.seed.commit()
    assert (await client.get(f"/api/v1/issues/{issue_key}/activity")).status_code == 200
    assert (await client.get("/api/v1/projects/D10H/activity")).status_code == 200

    override_payload: dict[str, object] = {
        "old_created_by_id": str(admin.id),
        "new_created_by_id": str(uuid.uuid4()),
    }
    await activity_feed._enrich_creator_override_payload(  # noqa: SLF001
        api_env.seed,
        PrincipalContext(principal_id=member.id, workspace_id=member.workspace_id),
        override_payload,
        {},
        proj_id,
    )
    assert "old_created_by" in override_payload
    assert override_payload["new_created_by"] == "1 External Collaborator"

    monkeypatch.setattr(
        activity_feed,
        "_parse_cursor",
        lambda *_a, **_kw: (_ for _ in ()).throw(RuntimeError("corrupt")),
    )
    with pytest.raises(ProblemException) as exc_parse:
        activity_feed.decode_activity_cursor("bad", proj_id, "all", "desc")
    assert exc_parse.value.code == "INVALID_CURSOR"
    await _assert_gate_transcript_hydration(issue_id)


async def _assert_gate_transcript_hydration(issue_id: uuid.UUID) -> None:
    """Verify _hydrate_gate_transcripts handling for matched, missing, and bad IDs."""
    exec_id = uuid.uuid4()
    missing_exec_id = uuid.uuid4()

    class _FakeTranscriptSession:
        async def execute(self, stmt: object) -> object:
            del stmt
            return SimpleNamespace(all=lambda: [(exec_id, 4, issue_id)])

    now = datetime.now(UTC)
    items = [
        ActivityItemResponse(
            id=uuid.uuid4(),
            category=ActivityCategory.AGENT_GATE,
            event_type="WORKFLOW_GATE_PASSED",
            created_at=now,
            payload={"execution_id": str(exec_id)},
        ),
        ActivityItemResponse(
            id=uuid.uuid4(),
            category=ActivityCategory.AGENT_GATE,
            event_type="WORKFLOW_GATE_PASSED",
            created_at=now,
            payload={"transition_execution_id": str(missing_exec_id)},
        ),
        ActivityItemResponse(
            id=uuid.uuid4(),
            category=ActivityCategory.AGENT_GATE,
            event_type="WORKFLOW_GATE_PASSED",
            created_at=now,
            payload={"execution_id": "not-a-uuid"},
        ),
        ActivityItemResponse(
            id=uuid.uuid4(),
            category=ActivityCategory.AGENT_GATE,
            event_type="WORKFLOW_GATE_PASSED",
            created_at=now,
            payload={},
        ),
    ]
    await activity_feed._hydrate_gate_transcripts(  # noqa: SLF001
        _FakeTranscriptSession(),  # type: ignore[arg-type]
        items,
    )
    assert items[0].payload["has_transcript"] is True
    assert items[0].payload["tool_call_count"] == 4
    assert items[1].payload["has_transcript"] is False


async def test_sec_domain_010_exploit_closure_principal_enum_and_hardcoded_cursor(
    api_env: ApiEnv,
    make_user: Callable[..., Awaitable[SeededUser]],
    make_project: Callable[..., Awaitable[uuid.UUID]],
    as_principal: Callable[..., httpx.AsyncClient],
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Case 2: Close cross-project principal enumeration, legacy cursors, and missing keys."""
    monkeypatch.setenv("KANBAN_SESSION_HMAC_KEY", _b64(b"X" * 32))
    admin = await make_user("dom10_sec_adm", workspace_role="WORKSPACE_ADMIN")
    pub_viewer = await make_user("dom10_pub_view")
    priv_only = await make_user("dom10_priv_only")
    inactive_user = await make_user("dom10_inactive")

    pub_proj = await make_project("D10P", created_by=admin, roles={pub_viewer: "VIEWER"})
    await make_project("D10X", created_by=admin, roles={priv_only: "PROJECT_ADMIN"})

    # Add suspended user and a GROUP principal with VIEW on pub_proj
    await add_role_binding(
        api_env.seed, api_env.workspace_id, inactive_user.id, "MEMBER", project_id=pub_proj
    )
    await api_env.seed.execute(
        text("UPDATE principals SET status = 'DISABLED' WHERE id = :pid"),
        {"pid": inactive_user.id},
    )
    grp_id = await create_group(
        api_env.seed,
        api_env.workspace_id,
        "Hidden Group Principal",
    )
    await add_acl_entry(api_env.seed, api_env.workspace_id, pub_proj, grp_id, capability_mask=1)
    await rebuild_era(api_env.seed, api_env.workspace_id)
    await api_env.seed.commit()

    # Create one issue so query endpoint has project access
    admin_client = as_principal(admin)
    assert (
        await admin_client.post("/api/v1/projects/D10P/issues", json={"summary": "Public Issue"})
    ).status_code == 201

    viewer_client = as_principal(pub_viewer)
    r_buckets = await viewer_client.post(
        "/api/v1/projects/D10P/issues:query",
        json={"group_by": "assignee"},
    )
    assert r_buckets.status_code == 200
    keys = {b["key"] for b in r_buckets.json()["groups"]}
    assert f"assignee:{pub_viewer.id}" in keys
    assert f"assignee:{priv_only.id}" not in keys
    assert f"assignee:{inactive_user.id}" not in keys
    assert f"assignee:{grp_id}" not in keys

    # Forge query cursor with legacy hardcoded secret -> rejected 422 INVALID_CURSOR
    await _assert_legacy_cursors_and_missing_keys_fail_closed(viewer_client, monkeypatch)


async def _assert_legacy_cursors_and_missing_keys_fail_closed(
    viewer_client: httpx.AsyncClient,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Assert legacy hardcoded cursor secrets and missing keyring fail closed."""
    forged_q = _mint_raw_query_cursor("1", uuid.uuid4(), "0" * 64, "kb-query-engine-signer-v1")
    with pytest.raises(ProblemException) as exc_q:
        query_engine.decode_query_cursor(forged_q, "0" * 64)
    assert exc_q.value.code == "INVALID_CURSOR"

    r_forged_api = await viewer_client.post(
        "/api/v1/projects/D10P/issues:query",
        json={"cursor": forged_q},
    )
    assert r_forged_api.status_code == 422
    assert r_forged_api.json()["code"] == "INVALID_CURSOR"

    forged_s = _mint_raw_query_cursor(
        "1.0", uuid.uuid4(), "abc", "kanban-search-cursor-secret-signing-key"
    )
    with pytest.raises(ProblemException) as exc_s:
        search.decode_search_cursor(forged_s, "abc")
    assert exc_s.value.code == "INVALID_CURSOR"

    raw_a = f"{uuid.uuid4()}:all:desc:1700000000:{uuid.uuid4()}".encode("ascii")
    sig_a = (
        hmac.new(b"kanban-activity-cursor-hmac-secret-v1", raw_a, hashlib.sha256)
        .hexdigest()
        .encode("ascii")
    )
    forged_a = base64.urlsafe_b64encode(raw_a + b"." + sig_a).decode("ascii").rstrip("=")
    with pytest.raises(ProblemException) as exc_a:
        activity_feed.decode_activity_cursor(forged_a, uuid.uuid4(), "all", "desc")
    assert exc_a.value.code == "INVALID_CURSOR"

    monkeypatch.delenv("PYTEST_CURRENT_TEST", raising=False)
    monkeypatch.delenv("KANBAN_KEYRING_FILE", raising=False)
    monkeypatch.delenv("KB_KEYRING_PATH", raising=False)
    monkeypatch.delenv("KANBAN_MASTER_KEK", raising=False)
    monkeypatch.delenv("KANBAN_SESSION_HMAC_KEY", raising=False)
    monkeypatch.delenv("KB_SESSION_HMAC_KEY_B64", raising=False)
    monkeypatch.delenv("KB_SESSION_HMAC_KEY", raising=False)
    for fn in (
        query_engine.resolve_cursor_hmac_key,
        search._get_signing_key,  # noqa: SLF001
        activity_feed._get_cursor_secret,  # noqa: SLF001
    ):
        with pytest.raises(ProblemException) as exc_km:
            fn()
        assert exc_km.value.status == 500
        assert exc_km.value.code == "KEY_MATERIAL_UNAVAILABLE"


async def test_sec_domain_010_mode_parity_keyring_and_env_sources(
    pg_worker_db: AsyncEngine,
    make_user: Callable[..., Awaitable[SeededUser]],
    make_project: Callable[..., Awaitable[uuid.UUID]],
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Case 3: Keyring file vs env parity and standalone/production ASGI execution."""
    root_hmac = b"K" * 32
    keyring_path = tmp_path / "keyring.json"
    keyring_path.write_text(
        json.dumps(
            {
                "MASTER_KEK": _b64(b"M" * 32),
                "KB_AUTH_PEPPER": _b64(b"P" * 32),
                "SESSION_HMAC_KEY": _b64(root_hmac),
                "MASTER_KEK_KID": "kek-dom10",
            }
        ),
        encoding="utf-8",
    )
    keyring_path.chmod(stat.S_IRUSR | stat.S_IWUSR)

    monkeypatch.setenv("KANBAN_KEYRING_FILE", str(keyring_path))
    monkeypatch.delenv("KANBAN_SESSION_HMAC_KEY", raising=False)
    kr_query = query_engine.resolve_cursor_hmac_key()
    kr_search = search._get_signing_key()  # noqa: SLF001
    kr_act = activity_feed._get_cursor_secret()  # noqa: SLF001

    monkeypatch.delenv("KANBAN_KEYRING_FILE", raising=False)
    monkeypatch.setenv("KANBAN_SESSION_HMAC_KEY", _b64(root_hmac))
    assert kr_query == derive_subkey(root_hmac, "cursor/query-engine-v1")
    assert kr_search == derive_subkey(root_hmac, "cursor/search-v1")
    assert kr_act == derive_subkey(root_hmac, "cursor/activity-feed-v1")
    assert query_engine.resolve_cursor_hmac_key() == kr_query
    assert len({kr_query, kr_search, kr_act}) == 3

    admin = await make_user("dom10_m_adm", workspace_role="WORKSPACE_ADMIN")
    await make_project("D10M", created_by=admin, roles={admin: "PROJECT_ADMIN"})

    class _StaticResolver:
        def __init__(self, principal: PrincipalContext) -> None:
            self.principal = principal

        async def resolve(self, request: object) -> PrincipalContext:
            del request
            return self.principal

    db_name = pg_worker_db.url.database or "kanban_test_master"
    socket_dir = os.environ.get("KB_TEST_PGHOST", "/tmp/kb-pgsock")
    app_engine = create_async_engine(
        build_dsn(database=db_name, host=socket_dir, user="kanban_app")
    )
    try:
        for mode in ("standalone", "production"):
            app = create_app(
                Settings(
                    deployment_mode=mode,
                    public_base_url="https://kanban.example",
                    standalone_cleartext_hosts=frozenset({"localhost", "127.0.0.1", "testserver"}),
                )
            )
            app.state.session_factory = RLSSessionFactory(app_engine)
            app.state.rate_limiter = build_rate_limiter(engine=app_engine)
            app.state.principal_resolver = _StaticResolver(
                PrincipalContext(
                    principal_id=admin.id,
                    workspace_id=admin.workspace_id,
                    token_scopes=("session",),
                )
            )
            async with httpx.AsyncClient(
                transport=httpx.ASGITransport(app=app),
                base_url="http://testserver",
            ) as client:
                r = await client.post(
                    "/api/v1/projects/D10M/issues:query",
                    headers={"X-KB-Internal-Auth": "1"},
                    json={"group_by": "assignee"},
                )
                assert r.status_code in (200, 403)
    finally:
        await app_engine.dispose()


def test_sec_domain_010_boundaries_invalid_keys_and_no_hardcoded_defaults(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Case 4: Invalid env keys fail closed and hardcoded fallback constants are removed."""
    assert not hasattr(query_engine, "_DEFAULT_SIGNING_KEY")
    assert not hasattr(search, "_DEFAULT_CURSOR_KEY")
    assert not hasattr(activity_feed, "_DEFAULT_CURSOR_SECRET")

    monkeypatch.delenv("KANBAN_KEYRING_FILE", raising=False)
    monkeypatch.delenv("KB_KEYRING_PATH", raising=False)
    monkeypatch.delenv("KANBAN_MASTER_KEK", raising=False)
    monkeypatch.setenv("KANBAN_SESSION_HMAC_KEY", "too-short-key")
    with pytest.raises(ProblemException) as exc_bad:
        query_engine.resolve_cursor_hmac_key()
    assert exc_bad.value.status == 500
    assert exc_bad.value.code == "KEY_MATERIAL_UNAVAILABLE"

    # Explicit byte secret override + HKDF cross-purpose isolation check
    c_query = query_engine.encode_query_cursor("5", uuid.uuid4(), "qh1", secret_key=b"b" * 32)
    with pytest.raises(ProblemException) as exc_cross:
        query_engine.decode_query_cursor(c_query, "qh1", secret_key=b"c" * 32)
    assert exc_cross.value.code == "INVALID_CURSOR"

    # Ephemeral pytest fallback produces valid non-deterministic subkeys when env is cleared
    monkeypatch.delenv("KANBAN_SESSION_HMAC_KEY", raising=False)
    monkeypatch.setenv("PYTEST_CURRENT_TEST", "test_sec_domain_010_boundaries")
    query_engine._PYTEST_EPHEMERAL_CURSOR_ROOT = None  # noqa: SLF001
    k_ephem = query_engine.resolve_cursor_hmac_key()
    assert len(k_ephem) == 32
    assert query_engine.resolve_cursor_hmac_key() == k_ephem
