# Copyright 2026 Kanban Platform Contributors
# Apache-2.0 License. See LICENSE for details.
"""Regression and SSRF/OOM/HMAC closure tests for KAN-652 (SEC-CNTWEB-008).

Covers:
1. Authorized Happy-Path Non-Regression (literal pinned_ip URL with Host header,
   sni_hostname TLS extension, IPv6 pinned_ip, and timestamp-bound HMAC).
2. Exploit / Bypass Closure (CWE-918 pinned_ip SSRF closure, fail-closed
   _unseal_secret eliminating b'' HMAC signing, 64 KiB response byte cap,
   DB transaction closed before HTTP I/O, WorkspaceSettings.air_gap_mode drift,
   and PATCH is_active=True re-validation).
3. Mode & Environment Parity (unsigned legacy test subscriptions omit empty-key
   HMAC, valid PATCH reactivation succeeds, and fresh client sets trust_env=False).
4. Resource, Concurrency & Boundary Limits (65,536 vs 65,537 byte streaming caps,
   malformed Content-Length fallback, and invalid port 400 vs 500 prevention).
"""

from __future__ import annotations

import hashlib
import hmac
import ipaddress
import uuid
from datetime import UTC, datetime
from types import SimpleNamespace
from typing import TYPE_CHECKING, Self

import httpx
import pytest
from sqlalchemy import select, text

from database.models.webhooks import WebhookDelivery, WebhookSubscription
from database.models.workspace_settings import WorkspaceSettings
from database.outbox.broker import OutboxEnvelope
from database.session import RLSContext
from kanban.api.v1.kek_deps import get_kek_provider
from kanban.security.envelope import KekProvider, seal_bound
from kanban.security.ssrf import SSRFBlockedError
from kanban.webhooks.outbound_dispatcher import (
    MAX_RESPONSE_BYTES,
    OutboundWebhookDispatcher,
    WebhookSecretUnsealError,
    _build_pinned_request,
)

if TYPE_CHECKING:
    from collections.abc import AsyncIterator, Awaitable, Callable

    from sqlalchemy.ext.asyncio import AsyncSession

    from kanban.tests.api.conftest import ApiEnv, SeededUser

pytestmark = pytest.mark.committed_db


async def _enroll_totp(session: AsyncSession, p_id: uuid.UUID) -> None:
    fid = (
        await session.execute(
            text("SELECT kb_auth.totp_enroll(:p_id, :blob, :dek, 'kek-v1')"),
            {"p_id": p_id, "blob": b"\x01" + b"\x00" * 28, "dek": b"\x01" + b"\x00" * 44},
        )
    ).scalar_one()
    await session.execute(
        text("SELECT kb_auth.totp_confirm(:p_fid, 100)"),
        {"p_fid": fid},
    )
    await session.commit()


def _seal_sub_secret(
    sub_id: uuid.UUID,
    workspace_id: uuid.UUID,
    plaintext: bytes,
    kek: KekProvider,
) -> tuple[bytes, str]:
    aad = f"kanban/webhook-sub/v1|{sub_id}|{workspace_id}".encode()
    sealed = seal_bound(plaintext, aad, kek)
    ct = (
        len(sealed.wrapped_dek).to_bytes(2, "big")
        + sealed.wrapped_dek
        + sealed.encrypted_secret_blob
    )
    return ct, sealed.dek_kid


class _ChunkedAsyncStream(httpx.AsyncByteStream):
    """Streaming byte source yielding arbitrary chunks for cap boundary testing."""

    def __init__(self, chunks: list[bytes]) -> None:
        self._chunks = chunks

    async def __aiter__(self) -> AsyncIterator[bytes]:
        for chunk in self._chunks:
            yield chunk


# ---------------------------------------------------------------------------
# Category 1: Authorized Happy-Path Non-Regression
# ---------------------------------------------------------------------------


@pytest.mark.asyncio
async def test_pinned_ip_delivery_preserves_host_sni_and_timestamp_hmac(
    api_env: ApiEnv,
    make_user: Callable[..., Awaitable[SeededUser]],
    make_project: Callable[..., Awaitable[uuid.UUID]],
) -> None:
    """Dispatcher connects to literal pinned_ip with Host, sni_hostname, and timestamped HMAC."""
    admin = await make_user("wh008_ok", workspace_role="WORKSPACE_ADMIN")
    project_id = await make_project("W8", created_by=admin)
    app = api_env.client._transport.app  # type: ignore[attr-defined] # noqa: SLF001
    engine = app.state.session_factory.engine
    kek = get_kek_provider(SimpleNamespace(app=app))  # type: ignore[arg-type]

    sub_id = uuid.uuid4()
    secret_bytes = b"sec008-signing-secret"
    secret_ct, secret_kid = _seal_sub_secret(sub_id, admin.workspace_id, secret_bytes, kek)
    sub = WebhookSubscription(
        id=sub_id,
        workspace_id=admin.workspace_id,
        project_id=project_id,
        target_url="https://hooks.example.com:8443/events?v=1",
        events=["issue.*"],
        secret_ciphertext=secret_ct,
        secret_dek_kid=secret_kid,
        is_active=True,
        created_by=admin.id,
    )
    ctx = RLSContext(principal_id=admin.id, workspace_id=admin.workspace_id)
    async with app.state.session_factory.session(ctx) as session:
        session.add(sub)
        await session.commit()

    seen: list[httpx.Request] = []

    def handler(req: httpx.Request) -> httpx.Response:
        seen.append(req)
        return httpx.Response(200, content=b"ok")

    client = httpx.AsyncClient(transport=httpx.MockTransport(handler))
    dispatcher = OutboundWebhookDispatcher(
        engine=engine,
        kek_provider=kek,
        http_client=client,
        dns_resolver=lambda _h: ["93.184.216.34"],
    )
    envelope = OutboxEnvelope(
        id=uuid.uuid4(),
        seq=1,
        workspace_id=admin.workspace_id,
        project_id=project_id,
        object_id=uuid.uuid4(),
        topic="issue.created",
        payload={"key": "W8-1"},
        created_at=datetime.now(UTC),
    )

    deliveries = await dispatcher.dispatch_envelope(envelope)
    assert len(deliveries) == 1
    assert deliveries[0].status == "delivered"
    assert deliveries[0].status_code == 200

    req = seen[0]
    assert str(req.url) == "https://93.184.216.34:8443/events?v=1"
    assert req.headers["Host"] == "hooks.example.com:8443"
    assert req.extensions.get("sni_hostname") == "hooks.example.com"

    ts = req.headers["X-Kanban-Timestamp"]
    expected_sig = hmac.new(
        secret_bytes,
        f"{ts}.".encode("ascii") + req.content,
        hashlib.sha256,
    ).hexdigest()
    assert req.headers["X-Kanban-Signature-256"] == f"sha256={expected_sig}"


@pytest.mark.asyncio
async def test_fresh_client_sets_trust_env_false_and_ipv6_pinned_brackets(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Default client enforces follow_redirects=False and trust_env=False; IPv6 URLs bracketed."""
    pinned = _build_pinned_request(
        "https://hooks.ipv6.org/cb",
        ipaddress.ip_address("2606:4700:4700::1111"),
        {"X-Test": "1"},
    )
    assert pinned.pinned_url == "https://[2606:4700:4700::1111]/cb"
    assert pinned.headers["Host"] == "hooks.ipv6.org"
    assert pinned.extensions == {"sni_hostname": "hooks.ipv6.org"}

    client_kwargs: list[dict[str, object]] = []
    stream_kwargs: list[dict[str, object]] = []

    class _FakeAsyncClient:
        def __init__(self, **kwargs: object) -> None:
            client_kwargs.append(kwargs)

        async def __aenter__(self) -> Self:
            return self

        async def __aexit__(self, *_args: object) -> None:
            return None

        def stream(self, method: str, url: str, **kwargs: object) -> object:
            stream_kwargs.append({"method": method, "url": url, **kwargs})

            class _RespCtx:
                def __init__(self) -> None:
                    self.status_code = 204
                    self.headers: dict[str, str] = {}

                async def __aenter__(self) -> Self:
                    return self

                async def __aexit__(self, *_a: object) -> None:
                    return None

                async def aiter_bytes(self, *, chunk_size: int = 8192) -> AsyncIterator[bytes]:
                    del chunk_size
                    empty_chunks: tuple[bytes, ...] = ()
                    for chunk in empty_chunks:
                        yield chunk

            return _RespCtx()

    monkeypatch.setattr(httpx, "AsyncClient", _FakeAsyncClient)
    dispatcher = OutboundWebhookDispatcher(engine=None)  # type: ignore[arg-type]
    resp = await dispatcher._send_payload(  # noqa: SLF001
        "https://hooks.ipv6.org/cb",
        b"{}",
        {"X-Test": "1"},
        ipaddress.ip_address("93.184.216.34"),
    )
    assert resp.status_code == 204
    assert client_kwargs[0]["follow_redirects"] is False
    assert client_kwargs[0]["trust_env"] is False
    assert stream_kwargs[0]["follow_redirects"] is False
    assert stream_kwargs[0]["url"] == "https://93.184.216.34/cb"


# ---------------------------------------------------------------------------
# Category 2: Exploit / Bypass Closure (SEC-CNTWEB-008 / CWE-918)
# ---------------------------------------------------------------------------


@pytest.mark.asyncio
async def test_corrupted_or_missing_secret_fails_closed_without_sending_http(
    api_env: ApiEnv,
    make_user: Callable[..., Awaitable[SeededUser]],
) -> None:
    """_unseal_secret failure aborts delivery fail-closed instead of signing with b''."""
    admin = await make_user("wh008_unseal", workspace_role="WORKSPACE_ADMIN")
    app = api_env.client._transport.app  # type: ignore[attr-defined] # noqa: SLF001
    engine = app.state.session_factory.engine
    kek = get_kek_provider(SimpleNamespace(app=app))  # type: ignore[arg-type]

    sub = WebhookSubscription(
        id=uuid.uuid4(),
        workspace_id=admin.workspace_id,
        target_url="https://hooks.example.com/events",
        events=["*"],
        secret_ciphertext=b"\x00\x051234567890corrupted",
        secret_dek_kid="kek-v1",  # noqa: S106
        is_active=True,
        created_by=admin.id,
    )
    ctx = RLSContext(principal_id=admin.id, workspace_id=admin.workspace_id)
    async with app.state.session_factory.session(ctx) as session:
        session.add(sub)
        await session.commit()

    called = 0

    def handler(_req: httpx.Request) -> httpx.Response:
        nonlocal called
        called += 1
        return httpx.Response(200)

    dispatcher = OutboundWebhookDispatcher(
        engine=engine,
        kek_provider=kek,
        http_client=httpx.AsyncClient(transport=httpx.MockTransport(handler)),
        dns_resolver=lambda _h: ["93.184.216.34"],
    )
    envelope = OutboxEnvelope(
        id=uuid.uuid4(),
        seq=2,
        workspace_id=admin.workspace_id,
        project_id=None,
        object_id=None,
        topic="issue.created",
        payload={"ok": True},
        created_at=datetime.now(UTC),
    )
    deliveries = await dispatcher.dispatch_envelope(envelope)
    assert called == 0
    assert deliveries[0].status == "failed"
    assert (deliveries[0].error_message or "").startswith("SECRET_UNSEAL_FAILED")

    # Additional _unseal_secret fail-closed branches: missing kek, truncated envelope, 0-byte secret
    no_kek_dispatcher = OutboundWebhookDispatcher(engine=engine, kek_provider=None)
    with pytest.raises(WebhookSecretUnsealError):
        no_kek_dispatcher._unseal_secret(sub)  # noqa: SLF001

    trunc_sub = WebhookSubscription(
        id=uuid.uuid4(),
        workspace_id=admin.workspace_id,
        target_url="https://hooks.example.com/e",
        secret_ciphertext=b"\x00\x20short",
        secret_dek_kid="kek-v1",  # noqa: S106
    )
    with pytest.raises(WebhookSecretUnsealError):
        dispatcher._unseal_secret(trunc_sub)  # noqa: SLF001

    zero_id = uuid.uuid4()
    zero_ct, zero_kid = _seal_sub_secret(zero_id, admin.workspace_id, b"", kek)
    zero_sub = WebhookSubscription(
        id=zero_id,
        workspace_id=admin.workspace_id,
        target_url="https://hooks.example.com/e",
        secret_ciphertext=zero_ct,
        secret_dek_kid=zero_kid,
    )
    with pytest.raises(WebhookSecretUnsealError):
        dispatcher._unseal_secret(zero_sub)  # noqa: SLF001


@pytest.mark.asyncio
async def test_db_transaction_closed_before_http_io_and_live_air_gap_drift_blocked(
    api_env: ApiEnv,
    make_user: Callable[..., Awaitable[SeededUser]],
) -> None:
    """Transaction commits pending row BEFORE HTTP I/O; live WorkspaceSettings air-gap blocks."""
    admin = await make_user("wh008_tx", workspace_role="WORKSPACE_ADMIN")
    app = api_env.client._transport.app  # type: ignore[attr-defined] # noqa: SLF001
    engine = app.state.session_factory.engine
    kek = get_kek_provider(SimpleNamespace(app=app))  # type: ignore[arg-type]

    sub = WebhookSubscription(
        id=uuid.uuid4(),
        workspace_id=admin.workspace_id,
        target_url="https://hooks.example.com/events",
        events=["*"],
        is_active=True,
        created_by=admin.id,
    )
    ctx = RLSContext(principal_id=admin.id, workspace_id=admin.workspace_id)
    async with app.state.session_factory.session(ctx) as session:
        session.add(sub)
        await session.commit()

    saw_committed_pending_row = False

    async def async_handler(_req: httpx.Request) -> httpx.Response:
        nonlocal saw_committed_pending_row
        # Separate independent DB session MUST already see the committed 'pending' delivery row
        async with app.state.session_factory.session(ctx) as check_sess:
            rows = (
                (
                    await check_sess.execute(
                        select(WebhookDelivery).where(WebhookDelivery.subscription_id == sub.id)
                    )
                )
                .scalars()
                .all()
            )
            saw_committed_pending_row = len(rows) == 1 and rows[0].status == "pending"
        return httpx.Response(200)

    dispatcher = OutboundWebhookDispatcher(
        engine=engine,
        kek_provider=kek,
        air_gap_mode=False,
        http_client=httpx.AsyncClient(transport=httpx.MockTransport(async_handler)),
        dns_resolver=lambda _h: ["93.184.216.34"],
    )
    env1 = OutboxEnvelope(
        id=uuid.uuid4(),
        seq=3,
        workspace_id=admin.workspace_id,
        project_id=None,
        object_id=None,
        topic="issue.created",
        payload={"n": 1},
        created_at=datetime.now(UTC),
    )
    deliveries1 = await dispatcher.dispatch_envelope(env1)
    assert saw_committed_pending_row is True
    assert deliveries1[0].status == "delivered"

    # Enable WorkspaceSettings.air_gap_mode dynamically WITHOUT recreating dispatcher
    async with app.state.session_factory.session(ctx) as session:
        ws = await session.get(WorkspaceSettings, admin.workspace_id)
        if ws is None:
            session.add(WorkspaceSettings(workspace_id=admin.workspace_id, air_gap_mode=True))
        else:
            ws.air_gap_mode = True
        await session.commit()

    env2 = OutboxEnvelope(
        id=uuid.uuid4(),
        seq=4,
        workspace_id=admin.workspace_id,
        project_id=None,
        object_id=None,
        topic="issue.created",
        payload={"n": 2},
        created_at=datetime.now(UTC),
    )
    deliveries2 = await dispatcher.dispatch_envelope(env2)
    assert deliveries2[0].status == "failed"
    assert deliveries2[0].error_message == "AIR_GAP_MODE"


@pytest.mark.asyncio
async def test_patch_reactivate_revalidates_target_url_and_air_gap(
    api_env: ApiEnv,
    make_user: Callable[..., Awaitable[SeededUser]],
    as_principal: Callable[..., httpx.AsyncClient],
) -> None:
    """PATCH is_active=True without target_url re-validates SSRF and air_gap_mode."""
    admin = await make_user("wh008_patch", workspace_role="WORKSPACE_ADMIN")
    await _enroll_totp(api_env.seed, admin.id)
    admin_client = as_principal(admin, aal_level=2)
    app = api_env.client._transport.app  # type: ignore[attr-defined] # noqa: SLF001
    app.state.git_dns_resolver = lambda _h: ["93.184.216.34"]

    resp_create = await admin_client.post(
        "/api/v1/admin/webhooks",
        json={
            "target_url": "https://rebind.example.com/hook",
            "events": ["issue.created"],
            "is_active": False,
        },
    )
    assert resp_create.status_code == 201, resp_create.text
    sub_id = resp_create.json()["id"]

    # Scenario A: target domain rebinds to IMDS before admin reactivates subscription
    app.state.git_dns_resolver = lambda _h: ["169.254.169.254"]
    resp_rebind = await admin_client.patch(
        f"/api/v1/admin/webhooks/{sub_id}",
        json={"is_active": True},
    )
    assert resp_rebind.status_code == 400
    assert resp_rebind.json()["code"] == "SSRF_TARGET_BLOCKED"

    # Scenario B: public DNS restored, but air_gap_mode enabled in WorkspaceSettings
    app.state.git_dns_resolver = lambda _h: ["93.184.216.34"]
    ctx = RLSContext(principal_id=admin.id, workspace_id=admin.workspace_id)
    async with app.state.session_factory.session(ctx) as s:
        ws = await s.get(WorkspaceSettings, admin.workspace_id)
        if ws is None:
            s.add(WorkspaceSettings(workspace_id=admin.workspace_id, air_gap_mode=True))
        else:
            ws.air_gap_mode = True
        await s.commit()

    resp_ag = await admin_client.patch(
        f"/api/v1/admin/webhooks/{sub_id}",
        json={"is_active": True},
    )
    assert resp_ag.status_code == 400
    assert resp_ag.json()["code"] == "AIR_GAP_RESTRICTION"

    # Verify subscription remained inactive
    resp_get = await admin_client.get(f"/api/v1/admin/webhooks/{sub_id}")
    assert resp_get.json()["is_active"] is False


def test_build_pinned_request_rejects_non_public_ip_and_invalid_ports() -> None:
    """_build_pinned_request refuses non-public IPs and malformed URLs/ports."""
    for bad_ip in ("127.0.0.1", "169.254.169.254", "100.64.0.1"):
        with pytest.raises(SSRFBlockedError):
            _build_pinned_request("https://hooks.example.com/a", ipaddress.ip_address(bad_ip), {})

    for bad_url in (
        "ftp://hooks.example.com/a",
        "https://hooks.example.com:99999/a",
        "https://hooks.example.com:0/a",
    ):
        with pytest.raises(SSRFBlockedError):
            _build_pinned_request(bad_url, ipaddress.ip_address("93.184.216.34"), {})


# ---------------------------------------------------------------------------
# Category 3: Mode & Environment Parity
# ---------------------------------------------------------------------------


@pytest.mark.asyncio
async def test_unsigned_subscription_parity_and_reactivate_ok(
    api_env: ApiEnv,
    make_user: Callable[..., Awaitable[SeededUser]],
    as_principal: Callable[..., httpx.AsyncClient],
) -> None:
    """Unsigned subscriptions omit empty-key HMAC; valid reactivation returns 200."""
    admin = await make_user("wh008_parity", workspace_role="WORKSPACE_ADMIN")
    await _enroll_totp(api_env.seed, admin.id)
    admin_client = as_principal(admin, aal_level=2)
    app = api_env.client._transport.app  # type: ignore[attr-defined] # noqa: SLF001
    engine = app.state.session_factory.engine
    app.state.git_dns_resolver = lambda _h: ["93.184.216.34"]

    resp_create = await admin_client.post(
        "/api/v1/admin/webhooks",
        json={"target_url": "https://valid.example.org/hook", "events": ["*"], "is_active": False},
    )
    assert resp_create.status_code == 201
    sub_id = resp_create.json()["id"]
    resp_reactivate = await admin_client.patch(
        f"/api/v1/admin/webhooks/{sub_id}",
        json={"is_active": True},
    )
    assert resp_reactivate.status_code == 200
    assert resp_reactivate.json()["is_active"] is True

    # Unsigned test subscription omits empty-key X-Kanban-Signature-256 header
    sub_unsigned = WebhookSubscription(
        id=uuid.uuid4(),
        workspace_id=admin.workspace_id,
        target_url="https://valid.example.org/unsigned",
        events=["*"],
        is_active=True,
        created_by=admin.id,
    )
    seen: list[httpx.Request] = []

    def _capture(req: httpx.Request) -> httpx.Response:
        seen.append(req)
        return httpx.Response(200)

    client = httpx.AsyncClient(transport=httpx.MockTransport(_capture))
    dispatcher = OutboundWebhookDispatcher(
        engine=engine,
        http_client=client,
        dns_resolver=lambda _h: ["93.184.216.34"],
    )
    delivery = WebhookDelivery(
        id=uuid.uuid4(),
        workspace_id=admin.workspace_id,
        subscription_id=sub_unsigned.id,
        event_topic="issue.updated",
        payload_json={"k": "v"},
        attempt_count=0,
    )
    await dispatcher._perform_http_delivery(delivery, sub_unsigned, air_gap_mode=False)  # noqa: SLF001
    assert delivery.status == "delivered"
    assert "X-Kanban-Signature-256" not in seen[0].headers
    assert "X-Kanban-Timestamp" in seen[0].headers


# ---------------------------------------------------------------------------
# Category 4: Resource, Concurrency & Boundary Limits
# ---------------------------------------------------------------------------


@pytest.mark.asyncio
async def test_response_size_cap_boundaries_and_invalid_port_api_400(
    api_env: ApiEnv,
    make_user: Callable[..., Awaitable[SeededUser]],
    as_principal: Callable[..., httpx.AsyncClient],
) -> None:
    """65,536B passes while 65,537B stream or Content-Length aborts; invalid port gives 400."""
    admin = await make_user("wh008_cap", workspace_role="WORKSPACE_ADMIN")
    await _enroll_totp(api_env.seed, admin.id)
    admin_client = as_principal(admin, aal_level=2)
    app = api_env.client._transport.app  # type: ignore[attr-defined] # noqa: SLF001
    engine = app.state.session_factory.engine

    # 1. Exact boundary 65,536 bytes succeeds even with unparseable Content-Length
    client_ok = httpx.AsyncClient(
        transport=httpx.MockTransport(
            lambda _r: httpx.Response(
                200,
                headers={"Content-Length": "invalid-int"},
                stream=_ChunkedAsyncStream([b"a" * 32768, b"b" * 32768]),
            )
        )
    )
    d_ok = WebhookDelivery(
        id=uuid.uuid4(),
        workspace_id=admin.workspace_id,
        subscription_id=uuid.uuid4(),
        event_topic="t",
        payload_json={},
        attempt_count=0,
    )
    sub = WebhookSubscription(
        id=d_ok.subscription_id,
        workspace_id=admin.workspace_id,
        target_url="https://hooks.example.com/ok",
        events=["*"],
    )
    disp_ok = OutboundWebhookDispatcher(
        engine=engine,
        http_client=client_ok,
        dns_resolver=lambda _h: ["93.184.216.34"],
    )
    await disp_ok._perform_http_delivery(d_ok, sub, air_gap_mode=False)  # noqa: SLF001
    assert d_ok.status == "delivered"

    # 2. Streaming 65,537 bytes (MAX_RESPONSE_BYTES + 1) aborts with RESPONSE_TOO_LARGE
    client_over = httpx.AsyncClient(
        transport=httpx.MockTransport(
            lambda _r: httpx.Response(
                200,
                stream=_ChunkedAsyncStream([b"a" * MAX_RESPONSE_BYTES, b"x"]),
            )
        )
    )
    d_over = WebhookDelivery(
        id=uuid.uuid4(),
        workspace_id=admin.workspace_id,
        subscription_id=sub.id,
        event_topic="t",
        payload_json={},
        attempt_count=0,
    )
    disp_over = OutboundWebhookDispatcher(
        engine=engine,
        http_client=client_over,
        dns_resolver=lambda _h: ["93.184.216.34"],
    )
    await disp_over._perform_http_delivery(d_over, sub, air_gap_mode=False)  # noqa: SLF001
    assert d_over.status == "failed"
    assert "RESPONSE_TOO_LARGE" in (d_over.error_message or "")

    # 3. Content-Length exceeding MAX_RESPONSE_BYTES aborts prior to reading body
    client_cl = httpx.AsyncClient(
        transport=httpx.MockTransport(
            lambda _r: httpx.Response(
                200,
                headers={"Content-Length": str(MAX_RESPONSE_BYTES + 1024)},
                content=b"small",
            )
        )
    )
    d_cl = WebhookDelivery(
        id=uuid.uuid4(),
        workspace_id=admin.workspace_id,
        subscription_id=sub.id,
        event_topic="t",
        payload_json={},
        attempt_count=0,
    )
    disp_cl = OutboundWebhookDispatcher(
        engine=engine,
        http_client=client_cl,
        dns_resolver=lambda _h: ["93.184.216.34"],
    )
    await disp_cl._perform_http_delivery(d_cl, sub, air_gap_mode=False)  # noqa: SLF001
    assert d_cl.status == "failed"
    assert "RESPONSE_TOO_LARGE" in (d_cl.error_message or "")

    # 4. Invalid port on admin create API returns 400 (never 500)
    resp_port = await admin_client.post(
        "/api/v1/admin/webhooks",
        json={"target_url": "https://hooks.example.com:99999/hook", "events": ["*"]},
    )
    assert resp_port.status_code == 400
    assert resp_port.json()["code"] == "INVALID_TARGET_URL"
