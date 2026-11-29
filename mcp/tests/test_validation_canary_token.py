# Copyright 2026 Kanban Platform Contributors
# Apache-2.0 License. See LICENSE for details.
"""Security and MCP protocol tests for kb_agt_val_* single-use validation tokens (KAN-556)."""

from __future__ import annotations

import asyncio
import hashlib
import json
import uuid
from typing import TYPE_CHECKING, Any

import httpx
import pytest
import yaml
from fastapi import FastAPI

if TYPE_CHECKING:
    from collections.abc import MutableMapping

from kanban.api.internal.mcp_introspect import router as introspect_router
from kanban.security.scrubber import SecretKind, outbound_secret_scrubber
from kanban.security.service_auth import create_internal_service_auth_header
from kanban.security.validation_mcp_tokens import (
    VALIDATION_CANARY_TOOL_NAME,
    ValidationProbeStore,
    get_validation_probe_store,
    zeroize_bytearray,
)
from mcp.app import create_mcp_app
from mcp.auth import RESERVED_VALIDATION_PREFIX, IntrospectionCache, McpAuthContext
from mcp.protocol import InMemorySessionStore, McpProtocolHandler
from mcp.registry import Surface, ToolRegistry, ToolSpec
from mcp.settings import McpSettings


def _build_full_test_registries() -> tuple[ToolRegistry, ToolRegistry, ToolRegistry]:
    agent_reg = ToolRegistry(Surface.AGENT)

    async def _read_ticket(args: dict[str, Any]) -> dict[str, Any]:
        return {"key": args.get("identifier", "KAN-1")}

    agent_reg.register(
        ToolSpec(
            name="read_ticket",
            description="Read ticket",
            surface=Surface.AGENT,
            input_schema={"type": "object", "properties": {"identifier": {"type": "string"}}},
            handler=_read_ticket,
        )
    )
    docs_reg = ToolRegistry(Surface.DOCS)
    docs_reg.register(
        ToolSpec(
            name="ping_docs",
            description="Ping docs",
            surface=Surface.DOCS,
            input_schema={"type": "object"},
            handler=lambda _a: {"ok": True},
        )
    )
    admin_reg = ToolRegistry(Surface.ADMIN)
    admin_reg.register(
        ToolSpec(
            name="configure_workspace",
            description="Config",
            surface=Surface.ADMIN,
            input_schema={"type": "object"},
            handler=lambda _a: {"ok": True},
        )
    )
    return agent_reg, docs_reg, admin_reg


def _create_internal_introspect_app() -> FastAPI:
    app = FastAPI()
    app.include_router(introspect_router)
    return app


def test_validation_probe_store_security_and_scrubber() -> None:
    """Verify SHA-256 storage, zeroization, caps, non-ASCII rejection, and scrubber."""
    now_box = [100.0]
    store = ValidationProbeStore(clock=lambda: now_box[0])

    # zeroize_bytearray(None) is a safe no-op
    zeroize_bytearray(None)

    with pytest.raises(ValueError, match="TTL"):
        store.mint(challenge_nonce="nonce_123456789012", ttl_s=26.0)
    with pytest.raises(ValueError, match="max_calls"):
        store.mint(challenge_nonce="nonce_123456789012", max_calls=2)
    with pytest.raises(ValueError, match="challenge_nonce"):
        store.mint(challenge_nonce="")

    rec, token_ba = store.mint(
        challenge_nonce="nonce_123456789012",
        workspace_id=uuid.uuid4(),
        ttl_s=25.0,
    )
    token_str = bytes(token_ba).decode("ascii")
    assert token_str.startswith(RESERVED_VALIDATION_PREFIX)
    assert token_str not in repr(rec)
    assert len(rec.token_sha256) == 32
    assert store.get_probe(rec.probe_id) is rec
    assert store.get_probe_by_digest(rec.token_sha256) is rec
    assert store.get_probe_by_digest(b"\x00" * 32) is None

    # Scrubber recognizes kb_agt_val_* as KANBAN_KEY
    scrub_res = outbound_secret_scrubber(f"leaked token: {token_str}")
    assert scrub_res.redacted is True
    assert scrub_res.findings[0].kind == SecretKind.KANBAN_KEY
    assert token_str not in scrub_res.text

    # Non-ASCII, wrong prefix, unknown token checks for both introspect and consume_and_record
    assert (
        store.introspect("kb_agt_val_non_ascii_\u2603", surface="agent").reason == "INVALID_TOKEN"
    )
    assert store.introspect("kb_agt_wrong_prefix_12345678", surface="agent").reason == (
        "SURFACE_KEY_MISMATCH"
    )
    assert store.introspect("kb_agt_val_unknown_token_123", surface="agent").reason == "NOT_FOUND"
    assert (
        store.consume_and_record(
            "kb_agt_val_non_ascii_\u2603",
            tool_name=VALIDATION_CANARY_TOOL_NAME,
            surface="agent",
        ).reason
        == "INVALID_TOKEN"
    )
    assert (
        store.consume_and_record(
            "kb_agt_wrong_prefix_12345678",
            tool_name=VALIDATION_CANARY_TOOL_NAME,
            surface="agent",
        ).reason
        == "SURFACE_KEY_MISMATCH"
    )
    assert (
        store.consume_and_record(
            token_str,
            tool_name=VALIDATION_CANARY_TOOL_NAME,
            surface="docs",
        ).reason
        == "SURFACE_KEY_MISMATCH"
    )
    assert (
        store.consume_and_record(
            "kb_agt_val_unknown_token_123",
            tool_name=VALIDATION_CANARY_TOOL_NAME,
            surface="agent",
        ).reason
        == "NOT_FOUND"
    )

    # Surface restrictions
    assert store.introspect(token_str, surface="docs").reason == "SURFACE_KEY_MISMATCH"
    assert store.introspect(token_str, surface="admin").reason == "SURFACE_KEY_MISMATCH"
    assert store.introspect(token_str, surface="agent").active is True

    # Expiry check and stale purge
    now_box[0] = 126.0
    assert store.introspect(token_str, surface="agent").reason == "TOKEN_EXPIRED_OR_REVOKED"
    assert (
        store.consume_and_record(
            token_str,
            tool_name=VALIDATION_CANARY_TOOL_NAME,
            surface="agent",
        ).reason
        == "TOKEN_EXPIRED_OR_REVOKED"
    )

    # Advance > 60s past expiry and mint another to trigger stale purge
    now_box[0] = 200.0
    rec2, token_ba2 = store.mint(challenge_nonce="nonce_123456789012_2")
    assert store.get_probe(rec.probe_id) is None
    assert store.revoke_by_id(rec2.probe_id) is True
    assert store.revoke_by_id(uuid.uuid4()) is False
    assert store.revoke(b"\x01" * 32) is False
    # Synchronous event signaling without running loop
    assert (
        store.consume_and_record(
            bytes(token_ba2).decode("ascii"),
            tool_name=VALIDATION_CANARY_TOOL_NAME,
        ).reason
        == "TOKEN_EXPIRED_OR_REVOKED"
    )

    zeroize_bytearray(token_ba)
    zeroize_bytearray(token_ba2)
    assert len(token_ba) == 0


@pytest.mark.asyncio
async def test_validation_probe_store_concurrent_single_call_cap() -> None:
    """Verify threading.Lock ensures exactly one concurrent consume succeeds."""
    store = ValidationProbeStore()
    rec, token_ba = store.mint(challenge_nonce="nonce_123456789012")
    token_str = bytes(token_ba).decode("ascii")
    zeroize_bytearray(token_ba)

    async def _try_consume(idx: int) -> bool:
        out = await asyncio.to_thread(
            store.consume_and_record,
            token_str,
            tool_name=VALIDATION_CANARY_TOOL_NAME,
            arguments={"echo_nonce": f"nonce_123456789012_{idx}", "probe_status": "ready"},
            surface="agent",
        )
        return out.active

    results = await asyncio.gather(*(_try_consume(i) for i in range(10)))
    assert sum(1 for ok in results if ok) == 1
    assert rec.calls_used == 1
    assert rec.result_event.is_set() is True


async def _init_session(client: httpx.AsyncClient, path: str, token: str) -> str:
    res = await client.post(
        path,
        headers={"Authorization": f"Bearer {token}"},
        json={
            "jsonrpc": "2.0",
            "id": 1,
            "method": "initialize",
            "params": {
                "protocolVersion": "2025-06-18",
                "capabilities": {},
                "clientInfo": {"name": "test-client", "version": "1.0"},
            },
        },
    )
    assert res.status_code == 200
    return res.headers["mcp-session-id"]


@pytest.mark.asyncio
async def test_mcp_validation_token_surfaces_cache_bypass_and_single_tool(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Verify full ASGI MCP enforcement for kb_agt_val_* tokens."""
    monkeypatch.setenv("KANBAN_INTERNAL_AUTH_SECRET", "test-internal-hmac-secret-32bytes!!")
    store = get_validation_probe_store()
    store.clear()

    nonce = "canary_nonce_abcdef123456"
    rec, token_ba = store.mint(challenge_nonce=nonce)
    token = bytes(token_ba).decode("ascii")
    zeroize_bytearray(token_ba)

    internal_app = _create_internal_introspect_app()
    agent_reg, docs_reg, admin_reg = _build_full_test_registries()
    cache = IntrospectionCache()
    settings = McpSettings(mode="standalone_inprocess", auth_enabled=True)
    mcp_app = create_mcp_app(
        settings,
        kanban_app=internal_app,
        agent_registry=agent_reg,
        docs_registry=docs_reg,
        admin_registry=admin_reg,
    )

    transport = httpx.ASGITransport(app=mcp_app)
    async with httpx.AsyncClient(transport=transport, base_url="http://test") as client:
        # 1. Docs and Admin surfaces must return 403 SURFACE_KEY_MISMATCH
        for bad_surface in ("/mcp/docs", "/mcp/admin"):
            r_bad = await client.post(
                bad_surface,
                headers={"Authorization": f"Bearer {token}"},
                json={"jsonrpc": "2.0", "id": 1, "method": "initialize", "params": {}},
            )
            assert r_bad.status_code == 403
            assert r_bad.json()["error"] == "SURFACE_KEY_MISMATCH"

        # 2. Non-ASCII token sent at ASGI boundary must return 401 without crashing
        asgi_responses: list[dict[str, Any]] = []
        raw_body = json.dumps(
            {"jsonrpc": "2.0", "id": 1, "method": "initialize", "params": {}}
        ).encode("utf-8")

        async def _recv() -> dict[str, Any]:
            return {"type": "http.request", "body": raw_body, "more_body": False}

        async def _send(msg: MutableMapping[str, Any]) -> None:
            asgi_responses.append(dict(msg))

        await mcp_app(
            {
                "type": "http",
                "method": "POST",
                "path": "/mcp/agent",
                "headers": [
                    (b"authorization", b"Bearer kb_agt_val_\xe2\x98\x83"),
                    (b"content-type", b"application/json"),
                ],
            },
            _recv,
            _send,
        )
        assert asgi_responses[0]["status"] == 401

        # 3. Initialize on /mcp/agent
        session_id = await _init_session(client, "/mcp/agent", token)
        assert cache.get("agent", hashlib.sha256(token.encode("ascii")).digest()) is None

        # 4. tools/list returns ONLY kanban_validation_ping even with escalation headers
        r_list = await client.post(
            "/mcp/agent",
            headers={
                "Authorization": f"Bearer {token}",
                "mcp-session-id": session_id,
                "x-kb-aal-level": "2",
                "x-kb-scopes": "agent:read,agent:write,admin:destructive",
            },
            json={"jsonrpc": "2.0", "id": 2, "method": "tools/list", "params": {}},
        )
        assert r_list.status_code == 200
        tools = r_list.json()["result"]["tools"]
        assert [t["name"] for t in tools] == [VALIDATION_CANARY_TOOL_NAME]

        # 5. Calling kanban_validation_ping succeeds once, records args, sets event, revokes token
        r_call1 = await client.post(
            "/mcp/agent",
            headers={
                "Authorization": f"Bearer {token}",
                "mcp-session-id": session_id,
                "x-kb-aal-level": "2",
                "x-kb-scopes": "agent:write",
            },
            json={
                "jsonrpc": "2.0",
                "id": 3,
                "method": "tools/call",
                "params": {
                    "name": VALIDATION_CANARY_TOOL_NAME,
                    "arguments": {"echo_nonce": nonce, "probe_status": "ready"},
                },
            },
        )
        assert r_call1.status_code == 200
        assert r_call1.json()["result"]["isError"] is False
        assert rec.result_event.is_set() is True
        assert rec.recorded_tool == VALIDATION_CANARY_TOOL_NAME
        assert rec.recorded_args == {"echo_nonce": nonce, "probe_status": "ready"}
        assert rec.revoked is True

        # 6. Second call fails immediately with VALIDATION_CALL_CAP_EXCEEDED
        r_call2 = await client.post(
            "/mcp/agent",
            headers={"Authorization": f"Bearer {token}", "mcp-session-id": session_id},
            json={
                "jsonrpc": "2.0",
                "id": 4,
                "method": "tools/call",
                "params": {
                    "name": VALIDATION_CANARY_TOOL_NAME,
                    "arguments": {"echo_nonce": nonce, "probe_status": "ready"},
                },
            },
        )
        assert r_call2.status_code == 200
        res2 = r_call2.json()["result"]
        assert res2["isError"] is True
        err2 = yaml.safe_load(res2["content"][0]["text"])
        assert err2["error"]["code"] == "VALIDATION_CALL_CAP_EXCEEDED"


@pytest.mark.asyncio
async def test_mcp_validation_token_rejects_read_ticket_and_signals_event(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Verify read_ticket with kb_agt_val_* returns VALIDATION_TOOL_FORBIDDEN and sets event."""
    monkeypatch.setenv("KANBAN_INTERNAL_AUTH_SECRET", "test-internal-hmac-secret-32bytes!!")
    store = get_validation_probe_store()
    store.clear()

    rec, token_ba = store.mint(challenge_nonce="nonce_for_wrong_tool_12345")
    token = bytes(token_ba).decode("ascii")
    zeroize_bytearray(token_ba)

    internal_app = _create_internal_introspect_app()
    agent_reg, docs_reg, admin_reg = _build_full_test_registries()
    settings = McpSettings(mode="standalone_inprocess", auth_enabled=True)
    mcp_app = create_mcp_app(
        settings,
        kanban_app=internal_app,
        agent_registry=agent_reg,
        docs_registry=docs_reg,
        admin_registry=admin_reg,
    )

    transport = httpx.ASGITransport(app=mcp_app)
    async with httpx.AsyncClient(transport=transport, base_url="http://test") as client:
        session_id = await _init_session(client, "/mcp/agent", token)

        r_bad = await client.post(
            "/mcp/agent",
            headers={"Authorization": f"Bearer {token}", "mcp-session-id": session_id},
            json={
                "jsonrpc": "2.0",
                "id": 2,
                "method": "tools/call",
                "params": {"name": "read_ticket", "arguments": {"identifier": "KAN-1"}},
            },
        )
        assert r_bad.status_code == 200
        res_bad = r_bad.json()["result"]
        assert res_bad["isError"] is True
        err_bad = yaml.safe_load(res_bad["content"][0]["text"])
        assert err_bad["error"]["code"] == "VALIDATION_TOOL_FORBIDDEN"
        assert rec.result_event.is_set() is True
        assert rec.recorded_calls == [("read_ticket", {"identifier": "KAN-1"})]

    # Direct internal endpoint check without DB session_factory succeeds cleanly
    int_transport = httpx.ASGITransport(app=internal_app)
    async with httpx.AsyncClient(transport=int_transport, base_url="http://internal") as int_client:
        body_bytes = json.dumps({"token": token, "surface": "agent"}).encode("utf-8")
        auth_hdr = create_internal_service_auth_header(
            principal="mcp-gateway",
            method="POST",
            path="/internal/v1/mcp/introspect",
            body_bytes=body_bytes,
        )
        r_int = await int_client.post(
            "/internal/v1/mcp/introspect",
            content=body_bytes,
            headers={"x-kb-internal-auth": auth_hdr, "content-type": "application/json"},
        )
        assert r_int.status_code == 200
        assert r_int.json()["active"] is False
        assert r_int.json()["reason"] == "VALIDATION_CALL_CAP_EXCEEDED"


@pytest.mark.asyncio
async def test_mcp_protocol_handler_direct_validation_fallback() -> None:
    """Verify McpProtocolHandler handles validation tokens directly when internal_client is None."""
    store = get_validation_probe_store()
    store.clear()
    _rec, token_ba = store.mint(challenge_nonce="direct_nonce_1234567890")
    token = bytes(token_ba).decode("ascii")
    zeroize_bytearray(token_ba)

    agent_reg, _, _ = _build_full_test_registries()
    handler = McpProtocolHandler(
        Surface.AGENT,
        agent_reg,
        InMemorySessionStore(),
        McpSettings(auth_enabled=False),
        internal_client=None,
    )
    auth_ctx = McpAuthContext(
        token=token,
        token_sha256=hashlib.sha256(token.encode("ascii")).digest(),
        surface=Surface.AGENT,
        scopes=frozenset({"agent:read"}),
        token_kind="validation",  # noqa: S106
        aal_level=1,
        capability_mask=1,
        read_only=True,
        allowed_tools=frozenset({VALIDATION_CANARY_TOOL_NAME}),
    )

    resp = await handler._handle_validation_tools_call(  # noqa: SLF001
        1,
        VALIDATION_CANARY_TOOL_NAME,
        {"echo_nonce": "short", "probe_status": "ready"},
        auth_context=auth_ctx,
    )
    body = json.loads(bytes(resp.body))
    assert body["result"]["isError"] is True
    assert "VALIDATION_FAILED" in body["result"]["content"][0]["text"]
