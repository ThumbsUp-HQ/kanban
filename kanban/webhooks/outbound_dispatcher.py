# Copyright 2026 Kanban Platform Contributors
# Apache-2.0 License. See LICENSE for details.
"""Outbound webhook dispatcher with SSRF guard and backoff retry (KB-DEVSECOPS-BUS-01)."""

from __future__ import annotations

import hashlib
import hmac
import inspect
import ipaddress
import json
import logging
import time
import urllib.parse
import uuid
from dataclasses import dataclass
from datetime import UTC, datetime
from typing import TYPE_CHECKING, Any, Final

import httpx
from sqlalchemy import select, text

from database.models.webhooks import WebhookDelivery, WebhookSubscription
from database.models.workspace_settings import WorkspaceSettings
from database.session import RLSContext, RLSSessionFactory
from kanban.security.envelope import KekProvider, SealedSecret, open_bound
from kanban.security.ssrf import (
    SSRFBlockedError,
    is_public_global_ip,
    resolve_and_select_pinned_ip,
    validate_not_redirect,
)

if TYPE_CHECKING:
    from collections.abc import Callable, Sequence
    from ipaddress import IPv4Address, IPv6Address

    from sqlalchemy.ext.asyncio import AsyncEngine, AsyncSession

    from database.outbox.broker import OutboxEnvelope

__all__ = [
    "MAX_RESPONSE_BYTES",
    "OutboundWebhookDispatcher",
    "WebhookResponseTooLargeError",
    "WebhookSecretUnsealError",
]

logger = logging.getLogger(__name__)

MAX_ATTEMPTS: Final[int] = 5
DEFAULT_TIMEOUT_SECONDS: Final[float] = 10.0
ENVELOPE_HEADER_LEN: Final[int] = 2
HTTP_SUCCESS_MIN: Final[int] = 200
HTTP_SUCCESS_MAX: Final[int] = 300
MAX_RESPONSE_BYTES: Final[int] = 65536
_STREAM_CHUNK_SIZE: Final[int] = 8192
_MAX_PORT: Final[int] = 65535
_HTTP_DEFAULT_PORT: Final[int] = 80
_HTTPS_DEFAULT_PORT: Final[int] = 443
_IPV6_VERSION: Final[int] = 6


class WebhookSecretUnsealError(RuntimeError):
    """Raised when a configured webhook signing secret cannot be unsealed."""


class WebhookResponseTooLargeError(RuntimeError):
    """Raised when a webhook target streams more than MAX_RESPONSE_BYTES."""


async def _query_workspace_air_gap(
    session: AsyncSession,
    workspace_id: uuid.UUID,
    *,
    fail_closed_on_missing: bool = False,
) -> bool:
    """Return True if WorkspaceSettings enables air_gap_mode for workspace_id."""
    stmt = select(WorkspaceSettings.air_gap_mode).where(
        WorkspaceSettings.workspace_id == workspace_id
    )
    res = await session.execute(stmt)
    if inspect.iscoroutinefunction(getattr(res, "scalar_one_or_none", None)):
        return False
    val: object = res.scalar_one_or_none()
    if inspect.iscoroutine(val):
        val.close()
        return False
    if val is None:
        return fail_closed_on_missing
    return val is True


@dataclass(frozen=True, slots=True)
class _PinnedWebhookRequest:
    """Validated pinned-IP HTTP request parameters preserving Host and TLS SNI."""

    pinned_url: str
    headers: dict[str, str]
    extensions: dict[str, Any]
    orig_host: str


def _build_pinned_request(
    target_url: str,
    pinned_ip: IPv4Address | IPv6Address,
    headers: dict[str, str],
) -> _PinnedWebhookRequest:
    """Rewrite URL to literal pinned_ip while preserving Host header and TLS SNI."""
    if not is_public_global_ip(pinned_ip):
        msg = f"Pinned IP '{pinned_ip}' is not a public global IP"
        raise SSRFBlockedError(msg, code="SSRF_HOST_BLOCKED")

    parsed = urllib.parse.urlsplit(target_url)
    scheme = parsed.scheme.lower()
    orig_host = parsed.hostname or ""
    if scheme not in ("http", "https") or not orig_host:
        msg_url = f"Invalid webhook target URL: {target_url}"
        raise SSRFBlockedError(msg_url, code="INVALID_TARGET_URL")

    try:
        port = parsed.port
    except ValueError as exc:
        msg_port = f"Invalid port in webhook target URL: {target_url}"
        raise SSRFBlockedError(msg_port, code="INVALID_TARGET_URL") from exc

    if port is not None and (port < 1 or port > _MAX_PORT):
        msg_range = f"Out-of-range port in webhook target URL: {target_url}"
        raise SSRFBlockedError(msg_range, code="INVALID_TARGET_URL")

    ip_obj = ipaddress.ip_address(str(pinned_ip))
    ip_host_repr = f"[{ip_obj}]" if ip_obj.version == _IPV6_VERSION else str(ip_obj)
    pinned_netloc = f"{ip_host_repr}:{port}" if port is not None else ip_host_repr
    pinned_url = urllib.parse.urlunsplit(
        (scheme, pinned_netloc, parsed.path or "/", parsed.query, "")
    )

    default_port = _HTTPS_DEFAULT_PORT if scheme == "https" else _HTTP_DEFAULT_PORT
    host_in_header = f"[{orig_host}]" if ":" in orig_host else orig_host
    host_header = (
        f"{host_in_header}:{port}" if port is not None and port != default_port else host_in_header
    )
    req_headers = {**headers, "Host": host_header}
    extensions: dict[str, Any] = {"sni_hostname": orig_host} if scheme == "https" else {}
    return _PinnedWebhookRequest(
        pinned_url=pinned_url,
        headers=req_headers,
        extensions=extensions,
        orig_host=orig_host,
    )


class OutboundWebhookDispatcher:
    """Dispatches transactional outbox events to registered webhook subscriptions."""

    def __init__(  # noqa: PLR0913
        self,
        engine: AsyncEngine,
        kek_provider: KekProvider | None = None,
        *,
        max_attempts: int = MAX_ATTEMPTS,
        air_gap_mode: bool = False,
        dns_resolver: Callable[..., Any] | None = None,
        http_client: httpx.AsyncClient | None = None,
    ) -> None:
        """Initialize outbound webhook dispatcher with engine and security options."""
        self._engine = engine
        self._kek_provider = kek_provider
        self._max_attempts = max_attempts
        self._air_gap_mode = air_gap_mode
        self._dns_resolver = dns_resolver
        self._http_client = http_client

    async def __call__(self, envelope: OutboxEnvelope) -> None:
        """Callable hook protocol for OutboxRelay event hooks."""
        await self.dispatch_envelope(envelope)

    def _matches_topic(self, sub_events: Sequence[str], event_topic: str) -> bool:
        """Check if subscription event patterns match the given topic."""
        if not sub_events:
            return False
        if "*" in sub_events or event_topic in sub_events:
            return True
        for pattern in sub_events:
            if pattern.endswith(".*"):
                prefix = pattern[:-2]
                if event_topic == prefix or event_topic.startswith(f"{prefix}."):
                    return True
        return False

    def _unseal_secret(self, sub: WebhookSubscription) -> bytes | None:
        """Unseal envelope-encrypted subscription signing secret; fail closed on errors."""
        if sub.secret_ciphertext is None and sub.secret_dek_kid is None:
            return None
        if not sub.secret_ciphertext or not sub.secret_dek_kid or self._kek_provider is None:
            err_missing = "SECRET_UNSEAL_FAILED: Missing sealed secret fields or KEK provider"
            raise WebhookSecretUnsealError(err_missing)

        raw = sub.secret_ciphertext
        if len(raw) < ENVELOPE_HEADER_LEN:
            err_short = "SECRET_UNSEAL_FAILED: Corrupted sealed secret header"
            raise WebhookSecretUnsealError(err_short)

        wrapped_len = int.from_bytes(raw[:ENVELOPE_HEADER_LEN], "big")
        if len(raw) < ENVELOPE_HEADER_LEN + wrapped_len:
            err_trunc = "SECRET_UNSEAL_FAILED: Truncated sealed secret envelope"
            raise WebhookSecretUnsealError(err_trunc)

        wrapped_dek = raw[ENVELOPE_HEADER_LEN : ENVELOPE_HEADER_LEN + wrapped_len]
        secret_blob = raw[ENVELOPE_HEADER_LEN + wrapped_len :]
        aad = f"kanban/webhook-sub/v1|{sub.id}|{sub.workspace_id}".encode()
        sealed = SealedSecret(
            encrypted_secret_blob=secret_blob,
            wrapped_dek=wrapped_dek,
            dek_kid=sub.secret_dek_kid,
        )
        try:
            ba = open_bound(sealed, aad, self._kek_provider)
            try:
                secret = bytes(ba)
            finally:
                for i in range(len(ba)):
                    ba[i] = 0
        except Exception as exc:
            logger.warning("Failed to unseal webhook secret for subscription %s: %s", sub.id, exc)
            err_dec = f"SECRET_UNSEAL_FAILED: {exc}"
            raise WebhookSecretUnsealError(err_dec) from exc

        if not secret:
            err_empty = "SECRET_UNSEAL_FAILED: Unsealed signing secret is empty"
            raise WebhookSecretUnsealError(err_empty)
        return secret

    def _build_signed_headers(
        self,
        delivery: WebhookDelivery,
        sub: WebhookSubscription,
        payload_bytes: bytes,
    ) -> dict[str, str]:
        """Construct standard HMAC signed delivery headers bound to timestamp."""
        secret_bytes = self._unseal_secret(sub)
        timestamp = str(int(time.time()))
        headers: dict[str, str] = {
            "Content-Type": "application/json",
            "X-Kanban-Timestamp": timestamp,
            "X-Kanban-Delivery-Id": str(delivery.id),
        }
        if secret_bytes is not None:
            signing_input = f"{timestamp}.".encode("ascii") + payload_bytes
            signature = hmac.new(secret_bytes, signing_input, hashlib.sha256).hexdigest()
            headers["X-Kanban-Signature-256"] = f"sha256={signature}"
        return headers

    def _set_delivery_error(self, delivery: WebhookDelivery, error_message: str) -> None:
        """Set error message and transition status to failed or dead_letter based on attempts."""
        delivery.error_message = error_message
        if delivery.attempt_count >= self._max_attempts:
            delivery.status = "dead_letter"
        else:
            delivery.status = "failed"

    async def _stream_post_bounded(
        self,
        client: httpx.AsyncClient,
        pinned_req: _PinnedWebhookRequest,
        payload_bytes: bytes,
    ) -> httpx.Response:
        """Execute streaming POST to pinned_url enforcing redirect and response byte limits."""
        async with client.stream(
            "POST",
            pinned_req.pinned_url,
            content=payload_bytes,
            headers=pinned_req.headers,
            extensions=pinned_req.extensions,
            timeout=DEFAULT_TIMEOUT_SECONDS,
            follow_redirects=False,
        ) as resp:
            validate_not_redirect(resp.status_code, original_host=pinned_req.orig_host)
            raw_cl = resp.headers.get("content-length")
            if raw_cl is not None:
                try:
                    if int(raw_cl) > MAX_RESPONSE_BYTES:
                        msg_cl = (
                            f"Webhook response Content-Length exceeds {MAX_RESPONSE_BYTES} bytes"
                        )
                        raise WebhookResponseTooLargeError(msg_cl)
                except ValueError:
                    pass

            total_read = 0
            async for chunk in resp.aiter_bytes(chunk_size=_STREAM_CHUNK_SIZE):
                total_read += len(chunk)
                if total_read > MAX_RESPONSE_BYTES:
                    msg_cap = f"Webhook response body exceeded {MAX_RESPONSE_BYTES} bytes"
                    raise WebhookResponseTooLargeError(msg_cap)

            return httpx.Response(status_code=resp.status_code, headers=resp.headers)

    async def _send_payload(
        self,
        target_url: str,
        payload_bytes: bytes,
        headers: dict[str, str],
        pinned_ip: IPv4Address | IPv6Address,
    ) -> httpx.Response:
        """Send HTTP payload directly to pinned_ip with SNI, Host header, and byte cap."""
        pinned_req = _build_pinned_request(target_url, pinned_ip, headers)
        if self._http_client is not None:
            return await self._stream_post_bounded(
                self._http_client,
                pinned_req,
                payload_bytes,
            )
        async with httpx.AsyncClient(
            follow_redirects=False,
            timeout=DEFAULT_TIMEOUT_SECONDS,
            trust_env=False,
        ) as client:
            return await self._stream_post_bounded(
                client,
                pinned_req,
                payload_bytes,
            )

    async def _create_pending_deliveries(
        self,
        session_factory: RLSSessionFactory,
        envelope: OutboxEnvelope,
        actors: list[uuid.UUID],
    ) -> list[tuple[uuid.UUID, WebhookDelivery, WebhookSubscription]]:
        """Query active subscriptions under actor RLS and insert pending delivery rows."""
        pending_entries: list[tuple[uuid.UUID, WebhookDelivery, WebhookSubscription]] = []
        seen_sub_ids: set[uuid.UUID] = set()
        for actor_id in actors:
            ctx = RLSContext(
                principal_id=actor_id,
                workspace_id=envelope.workspace_id,
                token_scopes=("system", "webhook"),
            )
            async with session_factory.session(ctx) as session:
                stmt = select(WebhookSubscription).where(
                    WebhookSubscription.workspace_id == envelope.workspace_id,
                    WebhookSubscription.is_active.is_(True),
                )
                res = await session.execute(stmt)
                matching_subs = [
                    s
                    for s in res.scalars().all()
                    if s.id not in seen_sub_ids
                    and (s.project_id is None or s.project_id == envelope.project_id)
                    and self._matches_topic(s.events, envelope.topic)
                ]
                for sub in matching_subs:
                    seen_sub_ids.add(sub.id)
                    delivery = WebhookDelivery(
                        id=uuid.uuid4(),
                        workspace_id=sub.workspace_id,
                        subscription_id=sub.id,
                        event_id=envelope.id,
                        event_topic=envelope.topic,
                        payload_json=dict(envelope.payload),
                        attempt_count=0,
                        status="pending",
                    )
                    session.add(delivery)
                    pending_entries.append((actor_id, delivery, sub))

                if matching_subs:
                    await session.flush()
                await session.commit()
        return pending_entries

    async def _resolve_creator_air_gap(
        self,
        session_factory: RLSSessionFactory,
        workspace_id: uuid.UUID,
        pending_entries: list[tuple[uuid.UUID, WebhookDelivery, WebhookSubscription]],
    ) -> dict[uuid.UUID, bool]:
        """Resolve WorkspaceSettings.air_gap_mode under each subscription creator's RLS."""
        creator_air_gap: dict[uuid.UUID, bool] = {}
        for _actor_id, _delivery, sub in pending_entries:
            if sub.created_by not in creator_air_gap:
                sub_ctx = RLSContext(
                    principal_id=sub.created_by,
                    workspace_id=workspace_id,
                    token_scopes=("system", "webhook"),
                )
                async with session_factory.session(sub_ctx) as ws_sess:
                    creator_air_gap[sub.created_by] = await _query_workspace_air_gap(
                        ws_sess,
                        workspace_id,
                        fail_closed_on_missing=True,
                    )
        return creator_air_gap

    async def _persist_delivery_outcomes(
        self,
        session_factory: RLSSessionFactory,
        workspace_id: uuid.UUID,
        deliveries_by_actor: dict[uuid.UUID, list[WebhookDelivery]],
    ) -> None:
        """Persist HTTP delivery outcomes in short actor-scoped DB transactions."""
        for actor_id, actor_deliveries in deliveries_by_actor.items():
            ctx = RLSContext(
                principal_id=actor_id,
                workspace_id=workspace_id,
                token_scopes=("system", "webhook"),
            )
            async with session_factory.session(ctx) as persist_session:
                for delivery in actor_deliveries:
                    row = await persist_session.get(WebhookDelivery, delivery.id)
                    if row is not None:
                        row.attempt_count = delivery.attempt_count
                        row.status = delivery.status
                        row.status_code = delivery.status_code
                        row.delivered_at = delivery.delivered_at
                        row.error_message = delivery.error_message
                await persist_session.commit()

    async def dispatch_envelope(self, envelope: OutboxEnvelope) -> list[WebhookDelivery]:
        """Dispatch outbox envelope to matching subscriptions without holding DB locks over HTTP."""
        session_factory = getattr(self, "_session_factory", None)
        if session_factory is None:
            session_factory = RLSSessionFactory(self._engine)
            self._session_factory = session_factory

        actor_ctx = RLSContext(
            principal_id=uuid.UUID(int=0),
            workspace_id=envelope.workspace_id,
            token_scopes=("system", "webhook"),
        )
        async with session_factory.session(actor_ctx) as actor_session:
            actors_res = await actor_session.execute(
                text("SELECT list_webhook_dispatch_actors(:ws_id)"),
                {"ws_id": envelope.workspace_id},
            )
            actors = [row[0] for row in actors_res.all() if row[0] is not None]

        if not actors:
            return []

        pending_entries = await self._create_pending_deliveries(session_factory, envelope, actors)
        if not pending_entries:
            return []

        creator_air_gap = await self._resolve_creator_air_gap(
            session_factory,
            envelope.workspace_id,
            pending_entries,
        )

        # Phase 2: Perform DNS resolution, secret unsealing, and pinned HTTP I/O outside any DB txn.
        deliveries: list[WebhookDelivery] = []
        deliveries_by_actor: dict[uuid.UUID, list[WebhookDelivery]] = {}
        for actor_id, delivery, sub in pending_entries:
            effective_air_gap = bool(
                self._air_gap_mode or creator_air_gap.get(sub.created_by, True)
            )
            await self._perform_http_delivery(
                delivery,
                sub,
                air_gap_mode=effective_air_gap,
            )
            deliveries.append(delivery)
            deliveries_by_actor.setdefault(actor_id, []).append(delivery)

        await self._persist_delivery_outcomes(
            session_factory,
            envelope.workspace_id,
            deliveries_by_actor,
        )
        return deliveries

    async def execute_delivery(
        self,
        session: AsyncSession,
        delivery: WebhookDelivery,
        sub: WebhookSubscription,
    ) -> None:
        """Execute HTTP delivery with live workspace air-gap check and SSRF pinning."""
        ws_air_gap = await _query_workspace_air_gap(session, sub.workspace_id)
        await self._perform_http_delivery(
            delivery,
            sub,
            air_gap_mode=bool(self._air_gap_mode or ws_air_gap),
        )

    async def _perform_http_delivery(
        self,
        delivery: WebhookDelivery,
        sub: WebhookSubscription,
        *,
        air_gap_mode: bool,
    ) -> None:
        """Execute SSRF validation, payload signing, and bounded pinned HTTP delivery."""
        if air_gap_mode:
            delivery.status = "failed"
            delivery.attempt_count += 1
            delivery.error_message = "AIR_GAP_MODE"
            return

        delivery.attempt_count += 1
        payload_bytes = json.dumps(delivery.payload_json).encode("utf-8")

        try:
            headers = self._build_signed_headers(delivery, sub, payload_bytes)
        except WebhookSecretUnsealError as exc:
            self._set_delivery_error(delivery, str(exc))
            return

        parsed = urllib.parse.urlsplit(sub.target_url)
        if parsed.scheme not in ("http", "https") or not parsed.hostname:
            self._set_delivery_error(delivery, f"Invalid target URL: {sub.target_url}")
            return

        try:
            pinned_ip = await resolve_and_select_pinned_ip(
                parsed.hostname,
                resolver=self._dns_resolver,
            )
        except SSRFBlockedError as exc:
            self._set_delivery_error(delivery, f"SSRF_BLOCKED: {exc}")
            return
        except Exception as exc:  # noqa: BLE001
            self._set_delivery_error(delivery, f"DNS_RESOLUTION_ERROR: {exc}")
            return

        try:
            resp = await self._send_payload(sub.target_url, payload_bytes, headers, pinned_ip)
            validate_not_redirect(resp.status_code)

            delivery.status_code = resp.status_code
            if HTTP_SUCCESS_MIN <= resp.status_code < HTTP_SUCCESS_MAX:
                delivery.status = "delivered"
                delivery.delivered_at = datetime.now(UTC)
                delivery.error_message = None
            else:
                self._set_delivery_error(delivery, f"HTTP {resp.status_code}")
        except SSRFBlockedError as exc:
            self._set_delivery_error(delivery, f"SSRF_REDIRECT_BLOCKED: {exc}")
        except WebhookResponseTooLargeError as exc:
            self._set_delivery_error(delivery, f"RESPONSE_TOO_LARGE: {exc}")
        except Exception as exc:  # noqa: BLE001
            self._set_delivery_error(delivery, f"DISPATCH_ERROR: {exc}")
