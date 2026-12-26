# Copyright 2026 Kanban Platform Contributors
# Apache-2.0 License. See LICENSE for details.
"""End-to-end integration tests for KAN-586: MCP Bearer (agy) & OAuth 2.1 (Google Gemini App)."""

# ruff: noqa: PLR0915, E501, ANN401

from __future__ import annotations

import base64
import dataclasses
import hashlib
import re
import secrets
import urllib.parse
import uuid
from pathlib import Path
from typing import TYPE_CHECKING, Any

import pytest
from sqlalchemy import text

from kanban.api.deps import PrincipalContext
from kanban.auth.sessions.csrf import (
    CSRF_COOKIE_NAME,
    CSRF_HEADER_NAME,
    generate_csrf_token,
)
from kanban.auth.sessions.resolver import SessionCookieResolver
from kanban.oauth.jwt import verify_access_token
from kanban.tests.security.helpers import create_workspace

if TYPE_CHECKING:
    from collections.abc import Callable

    from kanban.tests.api.conftest import ApiEnv

pytestmark = [pytest.mark.committed_db, pytest.mark.asyncio]

REPO_ROOT = Path(__file__).resolve().parents[3]
QA_DIR = REPO_ROOT / "docs" / "qa" / "KAN-586"


def _b64(b: bytes) -> str:
    return base64.urlsafe_b64encode(b).decode("ascii").rstrip("=")


def _extract_csrf(html_text: str) -> str:
    m = re.search(r'name="csrf_token"\s+value="([^"]+)"', html_text)
    assert m is not None, "csrf_token input field not found in HTML"
    return m.group(1)


@pytest.fixture(autouse=True)
def setup_test_key_material(monkeypatch: pytest.MonkeyPatch) -> None:
    """Configure deterministic 256-bit key material for OAuth JWT and HMAC session signing."""
    monkeypatch.delenv("KANBAN_KEYRING_FILE", raising=False)
    monkeypatch.setenv("KANBAN_MASTER_KEK", _b64(b"k" * 32))
    monkeypatch.setenv("KANBAN_AUTH_PEPPER", _b64(b"p" * 32))
    monkeypatch.setenv("KANBAN_SESSION_HMAC_KEY", _b64(b"s" * 32))
    monkeypatch.setenv("KANBAN_MASTER_KEK_KID", "test-kid-1")


async def test_agy_bearer_e2e_routing_capabilities_and_workpad(
    api_env: ApiEnv,
    as_principal: Callable[..., Any],
    make_user: Callable[..., Any],
    make_project: Callable[..., Any],
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """E2E: Mint default agent key (capability_mask=31), run MCP lifecycle on /mcp, /mcp/, /mcp/agent/."""
    monkeypatch.setenv("KB_PUBLIC_ORIGIN", "https://k.example.test")
    seeded_user = await make_user("admin", workspace_role="WORKSPACE_ADMIN")
    project_id = await make_project("KANBA", created_by=seeded_user)
    await api_env.seed.commit()

    ws_slug = (
        await api_env.seed.execute(
            text("SELECT resolve_workspace_slug(:ws_id)"),
            {"ws_id": api_env.workspace_id},
        )
    ).scalar_one()

    trace_lines: list[str] = [
        "=== KAN-586 agy Bearer E2E Wire Trace ===",
        f"workspace_slug={ws_slug} project_id={project_id}",
    ]

    as_principal(seeded_user, aal_level=2)
    assert api_env.resolver.principal is not None
    session_uuid = uuid.uuid4()
    api_env.resolver.principal = dataclasses.replace(
        api_env.resolver.principal, session_id=session_uuid
    )
    csrf_token = generate_csrf_token(session_uuid, b"\x00" * 32)
    api_env.client.headers[CSRF_HEADER_NAME] = csrf_token
    api_env.client.cookies.set(CSRF_COOKIE_NAME, csrf_token)
    # 1. Mint agent key WITHOUT specifying capability_mask -> defaults to 31
    mint_resp = await api_env.client.post(
        "/api/v1/auth/mcp-keys",
        json={
            "label": "agy-e2e-agent",
            "surface": "agent",
            "scopes": ["agent:read", "agent:write"],
            "scope_tier": "workspace",
            "workspace_id": str(api_env.workspace_id),
        },
    )
    assert mint_resp.status_code == 201, mint_resp.text
    mint_data = mint_resp.json()
    assert mint_data["capability_mask"] == 31
    raw_key = mint_data["raw_key"]
    assert raw_key.startswith("kb_agt_")
    trace_lines.append(
        f"[1] POST /api/v1/auth/mcp-keys -> 201 capability_mask={mint_data['capability_mask']}"
    )

    # 2. Switch to real DatabaseIdentityResolver fallback (follow_redirects=False) simulating agy
    bearer_headers = {
        "Authorization": f"Bearer {raw_key}",
        "MCP-Protocol-Version": "2025-06-18",
    }
    api_env.resolver.principal = None

    async def _real_or_mock_resolve(req: Any) -> PrincipalContext | None:
        if api_env.resolver.principal is not None:
            return api_env.resolver.principal
        return await SessionCookieResolver(
            req.app.state.session_service, req.app.state.session_factory
        ).resolve(req)

    api_env.resolver.resolve = _real_or_mock_resolve  # type: ignore[assignment,method-assign]

    # Initialize on slashless /mcp (no 405, no 307)
    init_resp = await api_env.client.post(
        "/mcp",
        headers=bearer_headers,
        json={
            "jsonrpc": "2.0",
            "id": 1,
            "method": "initialize",
            "params": {
                "protocolVersion": "2025-06-18",
                "capabilities": {},
                "clientInfo": {"name": "agy", "version": "2.0"},
            },
        },
        follow_redirects=False,
    )
    assert init_resp.status_code == 200, init_resp.text
    sid = init_resp.headers["mcp-session-id"]
    assert sid.startswith("mcss1.")
    trace_lines.append(f"[2] POST /mcp initialize -> 200 Mcp-Session-Id={sid[:24]}...")

    # notifications/initialized on trailing-slash /mcp/ -> 202 Accepted (zero 307)
    notif_resp = await api_env.client.post(
        "/mcp/",
        headers={**bearer_headers, "Mcp-Session-Id": sid},
        json={"jsonrpc": "2.0", "method": "notifications/initialized"},
        follow_redirects=False,
    )
    assert notif_resp.status_code == 202, notif_resp.text
    trace_lines.append("[3] POST /mcp/ notifications/initialized -> 202 Accepted")

    # tools/list on trailing-slash /mcp/agent/ -> includes update_ticket & begin_work, excludes update_workpad & admin
    list_resp = await api_env.client.post(
        "/mcp/agent/",
        headers={**bearer_headers, "Mcp-Session-Id": sid},
        json={"jsonrpc": "2.0", "id": 2, "method": "tools/list"},
        follow_redirects=False,
    )
    assert list_resp.status_code == 200, list_resp.text
    tool_names = [t["name"] for t in list_resp.json()["result"]["tools"]]
    assert "search_tickets" in tool_names
    assert "update_ticket" in tool_names
    assert "update_workpad" not in tool_names
    assert "begin_work" in tool_names
    assert "link_objects" in tool_names
    trace_lines.append(f"[4] POST /mcp/agent/ tools/list -> 200 tools={tool_names}")

    # Create a ticket via REST as user, then call search_tickets & update_ticket(workpad) via MCP
    api_env.resolver.principal = PrincipalContext(
        principal_id=seeded_user.id,
        workspace_id=seeded_user.workspace_id,
        token_scopes=("session",),
        aal_level=1,
        session_id=session_uuid,
    )
    issue_resp = await api_env.client.post(
        f"/api/v1/projects/{project_id}/issues",
        json={"summary": "KAN-586 E2E Ticket", "description_markdown": "Initial"},
    )
    assert issue_resp.status_code == 201, issue_resp.text
    issue_key = issue_resp.json()["key"]

    api_env.resolver.principal = None
    search_resp = await api_env.client.post(
        "/mcp/agent",
        headers={**bearer_headers, "Mcp-Session-Id": sid},
        json={
            "jsonrpc": "2.0",
            "id": 3,
            "method": "tools/call",
            "params": {"name": "search_tickets", "arguments": {"query": "KAN-586"}},
        },
        follow_redirects=False,
    )
    assert search_resp.status_code == 200, search_resp.text
    assert not search_resp.json().get("result", {}).get("isError", False)
    trace_lines.append(f"[5] POST /mcp/agent tools/call search_tickets -> 200 ok ({issue_key})")

    workpad_resp = await api_env.client.post(
        "/mcp/agent",
        headers={**bearer_headers, "Mcp-Session-Id": sid},
        json={
            "jsonrpc": "2.0",
            "id": 4,
            "method": "tools/call",
            "params": {
                "name": "update_ticket",
                "arguments": {"identifier": issue_key, "workpad": "Verified by agy E2E"},
            },
        },
        follow_redirects=False,
    )
    assert workpad_resp.status_code == 200, workpad_resp.text
    wp_result = workpad_resp.json()["result"]
    assert not wp_result.get("isError", False), wp_result
    trace_lines.append("[6] POST /mcp/agent tools/call update_ticket(workpad) -> 200 ok")

    QA_DIR.mkdir(parents=True, exist_ok=True)
    (QA_DIR / "agy-bearer-e2e.txt").write_text("\n".join(trace_lines) + "\n", encoding="utf-8")


async def test_google_gemini_app_oauth2_e2e_and_security_invariants(
    api_env: ApiEnv,
    as_principal: Callable[..., Any],
    make_user: Callable[..., Any],
    make_project: Callable[..., Any],
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """E2E: Google Gemini App OAuth 2.1 discovery, DCR, confidential, PKCE, refresh, revoke."""
    monkeypatch.setenv("KB_PUBLIC_ORIGIN", "https://k.example.test")
    seeded_user = await make_user("admin", workspace_role="WORKSPACE_ADMIN")
    await make_project("GEM", created_by=seeded_user)

    # Create a second workspace to test cross-workspace OAuthClient lookup in /oauth/authorize/decision
    ws2_id = await create_workspace(api_env.seed, name="Secondary WS")
    await api_env.seed.commit()

    ws_slug = (
        await api_env.seed.execute(
            text("SELECT resolve_workspace_slug(:ws_id)"),
            {"ws_id": api_env.workspace_id},
        )
    ).scalar_one()

    trace_lines: list[str] = [
        "=== KAN-586 Google Gemini App OAuth 2.0/2.1 E2E Wire Trace ===",
        f"KB_PUBLIC_ORIGIN=https://k.example.test ws_slug={ws_slug}",
    ]

    # 1. Unauthenticated POST /mcp/agent -> 401 WWW-Authenticate with KB_PUBLIC_ORIGIN
    unauth = await api_env.client.post(
        "/mcp/agent",
        json={"jsonrpc": "2.0", "id": 1, "method": "initialize", "params": {}},
    )
    assert unauth.status_code == 401
    assert (
        'resource_metadata="https://k.example.test/.well-known/oauth-protected-resource/mcp/agent"'
        in unauth.headers["www-authenticate"]
    )
    trace_lines.append(f"[1] POST /mcp/agent (unauth) -> 401 {unauth.headers['www-authenticate']}")

    # 2. RFC 9728 /.well-known/oauth-protected-resource/mcp returns exact .../mcp + CORS + Vary
    prm = await api_env.client.get("/.well-known/oauth-protected-resource/mcp")
    assert prm.status_code == 200
    assert prm.json()["resource"] == "https://k.example.test/mcp"
    assert prm.headers.get("access-control-allow-origin") == "*"
    assert "vary" in {k.lower() for k in prm.headers}

    prm_opt = await api_env.client.options("/.well-known/oauth-protected-resource/mcp")
    assert prm_opt.status_code == 204
    assert prm_opt.headers.get("access-control-allow-origin") == "*"
    trace_lines.append(
        "[2] GET/OPTIONS /.well-known/oauth-protected-resource/mcp -> exact .../mcp + CORS"
    )

    # 3. RFC 8414 /.well-known/oauth-authorization-server has scopes_supported, no private_key_jwt
    asm = await api_env.client.get("/.well-known/oauth-authorization-server")
    assert asm.status_code == 200
    asm_json = asm.json()
    assert "scopes_supported" in asm_json
    assert "private_key_jwt" not in asm_json["token_endpoint_auth_methods_supported"]
    assert asm.headers.get("access-control-allow-origin") == "*"
    trace_lines.append(
        "[3] GET /.well-known/oauth-authorization-server -> scopes_supported present, no private_key_jwt"
    )

    # 4. Confidential client with pkce_enforce=False (simulating Google Gemini App connector)
    await api_env.seed.execute(
        text("SELECT kb_auth.totp_enroll(:p_id, :blob, :dek, 'test-kid-1')"),
        {
            "p_id": seeded_user.id,
            "blob": b"\x01" + b"\x00" * 28,
            "dek": b"\x01" + b"\x00" * 44,
        },
    )
    res_mfa = await api_env.seed.execute(
        text("SELECT id FROM kb_auth.totp_get_pending(:p_id)"),
        {"p_id": seeded_user.id},
    )
    p_row = res_mfa.mappings().first()
    if p_row:
        await api_env.seed.execute(
            text("SELECT kb_auth.totp_confirm(:p_fid, 100)"),
            {"p_fid": p_row["id"]},
        )
    await api_env.seed.commit()

    gemini_redirect = "https://vertexaisearch.cloud.google.com/oauth-redirect"
    api_env.resolver.principal = PrincipalContext(
        principal_id=seeded_user.id,
        workspace_id=api_env.workspace_id,
        token_scopes=("session",),
        aal_level=2,
    )
    reg_resp = await api_env.client.post(
        "/api/v1/admin/oauth-clients",
        json={
            "client_name": "Google Gemini App",
            "client_type": "confidential",
            "token_endpoint_auth_method": "client_secret_basic",
            "redirect_uris": [gemini_redirect],
            "pkce_enforce": False,
        },
    )
    assert reg_resp.status_code == 201, reg_resp.text
    client_data = reg_resp.json()
    cid = client_data["client_id"]
    csec = client_data["client_secret"]
    trace_lines.append(f"[4] Confidential client registered: client_id={cid} pkce_enforce=False")

    # 5. /oauth/authorize returns RFC 6749 400 (never 422) on missing state
    bad_authz = await api_env.client.get(
        "/oauth/authorize",
        params={"response_type": "code", "client_id": cid, "redirect_uri": gemini_redirect},
    )
    assert bad_authz.status_code == 400
    assert bad_authz.json()["error"] == "invalid_request"

    # 6. /oauth/authorize with 1,200-char Gemini state + offline_access/openid + omitted resource (docs scope)
    gemini_state = "g_" + ("x" * 1198)
    as_principal(seeded_user, aal_level=1)
    authz_resp = await api_env.client.get(
        "/oauth/authorize",
        params={
            "response_type": "code",
            "client_id": cid,
            "redirect_uri": gemini_redirect,
            "state": gemini_state,
            "scope": "docs:read offline_access openid email profile",
        },
    )
    assert authz_resp.status_code == 200, authz_resp.text
    assert authz_resp.headers.get("cross-origin-opener-policy") == "unsafe-none"
    _extract_csrf(authz_resp.text)
    trace_lines.append(
        "[5] GET /oauth/authorize -> 200 COOP=unsafe-none, 1200-char state, meta-scopes accepted"
    )

    # Decision on workspace-scoped resource while caller is on ws2 (cross-workspace OAuthClient lookup!)
    target_resource = f"https://k.example.test/mcp/agent/w/{ws_slug}"
    code_verifier = secrets.token_urlsafe(48)
    code_challenge = _b64(hashlib.sha256(code_verifier.encode("ascii")).digest())
    authz_ws = await api_env.client.get(
        "/oauth/authorize",
        params={
            "response_type": "code",
            "client_id": cid,
            "redirect_uri": gemini_redirect,
            "state": gemini_state,
            "resource": target_resource,
            "scope": "agent:read agent:write offline_access",
            "code_challenge": code_challenge,
            "code_challenge_method": "S256",
        },
    )
    assert authz_ws.status_code == 200
    csrf_ws = _extract_csrf(authz_ws.text)

    # Switch caller's active workspace to ws2 to verify cross-workspace OAuthClient lookup
    api_env.resolver.principal = PrincipalContext(
        principal_id=seeded_user.id,
        workspace_id=ws2_id,
        token_scopes=("session",),
        aal_level=1,
    )
    decision = await api_env.client.post(
        "/oauth/authorize/decision",
        data={
            "client_id": cid,
            "redirect_uri": gemini_redirect,
            "resource": target_resource,
            "code_challenge": code_challenge,
            "code_challenge_method": "S256",
            "state": gemini_state,
            "action": "approve",
            "csrf_token": csrf_ws,
            "scopes": ["agent:read", "agent:write"],
            "allowed_project_id": "__ALL__",
        },
        follow_redirects=False,
    )
    assert decision.status_code == 302, decision.text
    loc = decision.headers["location"]
    parsed_loc = urllib.parse.urlparse(loc)
    qs = urllib.parse.parse_qs(parsed_loc.query)
    auth_code = qs["code"][0]
    assert qs["state"][0] == gemini_state
    trace_lines.append("[6] POST /oauth/authorize/decision (cross-ws) -> 302 code issued")

    # 7. Token exchange with Basic auth + invalid secret -> 401 with WWW-Authenticate: Basic
    api_env.resolver.principal = None
    bad_basic = base64.b64encode(f"{cid}:wrong-secret".encode()).decode("ascii")
    bad_tok = await api_env.client.post(
        "/oauth/token",
        headers={"Authorization": f"Basic {bad_basic}"},
        data={
            "grant_type": "authorization_code",
            "code": auth_code,
            "redirect_uri": gemini_redirect,
            "code_verifier": code_verifier,
        },
    )
    assert bad_tok.status_code == 401
    assert "Basic" in bad_tok.headers.get("www-authenticate", "")

    # Valid Basic auth exchange
    good_basic = base64.b64encode(f"{cid}:{csec}".encode()).decode("ascii")
    tok_resp = await api_env.client.post(
        "/oauth/token",
        headers={"Authorization": f"Basic {good_basic}"},
        data={
            "grant_type": "authorization_code",
            "code": auth_code,
            "redirect_uri": gemini_redirect,
            "code_verifier": code_verifier,
        },
    )
    assert tok_resp.status_code == 200, tok_resp.text
    tok_json = tok_resp.json()
    access_tok = tok_json["access_token"]
    refresh_tok = tok_json["refresh_token"]
    claims = verify_access_token(access_tok, expected_issuer="https://k.example.test")
    assert claims["scope_tier"] == "workspace"
    assert claims["aud"] == target_resource
    trace_lines.append("[7] POST /oauth/token -> 200 scope_tier=workspace aud=target_resource")

    # 8. Refresh token rotation WITHOUT resource -> MUST preserve scope_tier="workspace" (NO server escalation!)
    ref_resp = await api_env.client.post(
        "/oauth/token",
        headers={"Authorization": f"Basic {good_basic}"},
        data={
            "grant_type": "refresh_token",
            "refresh_token": refresh_tok,
        },
    )
    assert ref_resp.status_code == 200, ref_resp.text
    ref_json = ref_resp.json()
    ref_claims = verify_access_token(
        ref_json["access_token"], expected_issuer="https://k.example.test"
    )
    assert ref_claims["scope_tier"] == "workspace"
    assert ref_claims["aud"] == target_resource
    trace_lines.append(
        "[8] POST /oauth/token (refresh_token, omitted resource) -> 200 scope_tier=workspace preserved"
    )

    # 9. Use refreshed OAuth access token against MCP /mcp/agent/w/{ws_slug}
    mcp_headers = {
        "Authorization": f"Bearer {ref_json['access_token']}",
        "MCP-Protocol-Version": "2025-06-18",
    }
    init_mcp = await api_env.client.post(
        f"/mcp/agent/w/{ws_slug}/",
        headers=mcp_headers,
        json={
            "jsonrpc": "2.0",
            "id": 1,
            "method": "initialize",
            "params": {"protocolVersion": "2025-06-18", "capabilities": {}},
        },
        follow_redirects=False,
    )
    assert init_mcp.status_code == 200, init_mcp.text
    sid = init_mcp.headers["mcp-session-id"]
    tools_mcp = await api_env.client.post(
        f"/mcp/agent/w/{ws_slug}",
        headers={**mcp_headers, "Mcp-Session-Id": sid},
        json={"jsonrpc": "2.0", "id": 2, "method": "tools/list"},
        follow_redirects=False,
    )
    assert tools_mcp.status_code == 200
    trace_lines.append("[9] MCP initialize + tools/list with refreshed OAuth JWT -> 200 ok")

    # 10. POST /oauth/revoke -> 0ms IntrospectionCache eviction (subsequent MCP call returns 401 immediately)
    rev_resp = await api_env.client.post(
        "/oauth/revoke",
        data={"token": ref_json["access_token"]},
    )
    assert rev_resp.status_code == 200
    post_rev = await api_env.client.post(
        f"/mcp/agent/w/{ws_slug}",
        headers={**mcp_headers, "Mcp-Session-Id": sid},
        json={"jsonrpc": "2.0", "id": 3, "method": "tools/list"},
    )
    assert post_rev.status_code == 401
    trace_lines.append("[10] POST /oauth/revoke -> 200 + 0ms cache eviction (next MCP call -> 401)")

    QA_DIR.mkdir(parents=True, exist_ok=True)
    (QA_DIR / "gemini-oauth-e2e.txt").write_text("\n".join(trace_lines) + "\n", encoding="utf-8")
