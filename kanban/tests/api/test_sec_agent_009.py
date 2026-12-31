# Copyright 2026 Kanban Platform Contributors
# Apache-2.0 License. See LICENSE for details.
"""Regression & exploit suite for KAN-723 / SEC-AGENT-009 (write-only AI key custody)."""

from __future__ import annotations

import asyncio
import base64
import ipaddress
import urllib.parse
import uuid
from typing import TYPE_CHECKING, Any
from unittest import mock

import httpx
import pytest
from sqlalchemy import select, text
from sqlalchemy.orm import undefer

from database.models.activity import ActivityRecord
from database.models.ai import AIProviderConfig
from database.tests.conftest import bind_ctx
from kanban.ai_config.service import (
    AIConfigNotFoundError,
    AIConfigValidationError,
    AIProviderConfigService,
    AirGapViolation,
    _base_url_origin,
    _scrub_probe_snippet,
)
from kanban.api.deps import PrincipalContext
from kanban.security.envelope import StaticKekProvider
from kanban.services.activity import ActivityEventType

if TYPE_CHECKING:
    from collections.abc import Awaitable, Callable

    from sqlalchemy.ext.asyncio import AsyncSession

    from kanban.tests.api.conftest import ApiEnv, SeededUser

pytestmark = pytest.mark.committed_db


def _b64(raw: bytes) -> str:
    return base64.urlsafe_b64encode(raw).decode("ascii").rstrip("=")


@pytest.fixture(autouse=True)
def _setup_test_key_material(monkeypatch: pytest.MonkeyPatch) -> None:
    """Configure deterministic test KEK/HMAC secrets."""
    monkeypatch.delenv("KANBAN_KEYRING_FILE", raising=False)
    monkeypatch.setenv("KANBAN_MASTER_KEK", _b64(b"k" * 32))
    monkeypatch.setenv("KANBAN_AUTH_PEPPER", _b64(b"p" * 32))
    monkeypatch.setenv("KANBAN_SESSION_HMAC_KEY", _b64(b"s" * 32))
    monkeypatch.setenv("KANBAN_MASTER_KEK_KID", "test-kid-1")


async def _enroll_totp_and_set_aal2(api_env: ApiEnv, user: SeededUser) -> None:
    """Enroll and confirm TOTP factor to grant AAL2 for admin endpoints."""
    await api_env.seed.execute(
        text("SELECT kb_auth.totp_enroll(:p_id, :blob, :dek, 'test-kid-1')"),
        {
            "p_id": user.id,
            "blob": b"\x01" + b"\x00" * 28,
            "dek": b"\x01" + b"\x00" * 44,
        },
    )
    res = await api_env.seed.execute(
        text("SELECT id FROM kb_auth.totp_get_pending(:p_id)"),
        {"p_id": user.id},
    )
    p_row = res.mappings().first()
    if p_row:
        await api_env.seed.execute(
            text("SELECT kb_auth.totp_confirm(:p_fid, 100)"),
            {"p_fid": p_row["id"]},
        )
    await api_env.seed.commit()
    api_env.resolver.principal = PrincipalContext(
        principal_id=user.id,
        workspace_id=user.workspace_id,
        aal_level=2,
    )


def _mock_probe_client(
    *,
    status_code: int = 200,
    json_body: dict[str, Any] | None = None,
    text_body: str = "",
    captured_headers: list[dict[str, str]] | None = None,
) -> mock.AsyncMock:
    """Build an httpx.AsyncClient mock that captures outbound probe request headers."""
    mock_resp = mock.MagicMock(spec=httpx.Response)
    mock_resp.status_code = status_code
    mock_resp.text = text_body
    mock_resp.json.return_value = json_body or {"data": [{"id": "gpt-4o"}], "models": []}

    mock_client = mock.AsyncMock()
    mock_client.__aenter__.return_value = mock_client
    mock_client.__aexit__.return_value = False

    async def _fake_get(url: str, **kwargs: object) -> mock.MagicMock:
        _ = url
        raw_hdrs = kwargs.get("headers")
        if captured_headers is not None and isinstance(raw_hdrs, dict):
            captured_headers.append(dict(raw_hdrs))
        return mock_resp

    mock_client.get = mock.AsyncMock(side_effect=_fake_get)
    mock_client.post = mock.AsyncMock(return_value=mock_resp)
    return mock_client


# ---------------------------------------------------------------------------
# 1. Authorized Happy-Path Non-Regression (Positive)
# ---------------------------------------------------------------------------


def _test_kek_provider() -> StaticKekProvider:
    return StaticKekProvider({"test-kid-1": b"k" * 32}, current="test-kid-1")


async def _bind_runtime_context(
    session: AsyncSession,
    workspace_id: uuid.UUID,
    principal_id: uuid.UUID,
) -> None:
    """Bind workspace and principal GUCs so ai_provider_secret resolves saved keys."""
    await bind_ctx(session, principal_id=principal_id, workspace_id=workspace_id)


@pytest.mark.asyncio
async def test_sec_agent_009_positive_same_origin_and_resupplied_key(
    api_env: ApiEnv,
    make_user: Callable[..., Awaitable[SeededUser]],
) -> None:
    """Non-URL updates, same-origin URL updates, and rotated key+URL updates work cleanly."""
    admin = await make_user("admin9_pos", workspace_role="WORKSPACE_ADMIN")
    await _enroll_totp_and_set_aal2(api_env, admin)
    client = api_env.client

    initial_key = "sk-legit-original-secret-001"
    create_resp = await client.post(
        f"/api/v1/workspaces/{api_env.workspace_id}/ai-providers",
        json={
            "provider_kind": "openai",
            "display_name": "Primary OpenAI",
            "model_allowlist": ["gpt-4o"],
            "api_key": initial_key,
        },
    )
    assert create_resp.status_code == 201
    cfg_id = create_resp.json()["id"]
    assert create_resp.json()["api_key_set"] is True

    # 1. Same-origin base_url update (trailing slash / canonical origin match) keeps key
    patch_same = await client.patch(
        f"/api/v1/workspaces/{api_env.workspace_id}/ai-providers/{cfg_id}",
        json={"display_name": "Primary OpenAI v2", "base_url": "https://api.openai.com/v1/"},
    )
    assert patch_same.status_code == 200
    assert patch_same.json()["api_key_set"] is True

    captured_headers: list[dict[str, str]] = []
    mock_client = _mock_probe_client(
        status_code=200,
        json_body={"data": [{"id": "gpt-4o"}]},
        captured_headers=captured_headers,
    )
    svc = AIProviderConfigService(api_env.seed, _test_kek_provider())
    await _bind_runtime_context(api_env.seed, api_env.workspace_id, admin.id)
    assert (await svc.unwrap_api_key(uuid.UUID(cfg_id))).decode("utf-8") == initial_key
    with (
        mock.patch(
            "kanban.ai_config.service.resolve_and_pin",
            new_callable=mock.AsyncMock,
            return_value=ipaddress.ip_address("93.184.216.34"),
        ),
        mock.patch("kanban.ai_config.service.httpx.AsyncClient", return_value=mock_client),
    ):
        probe_ok = await svc.probe_provider(
            "openai",
            base_url="https://api.openai.com/v1/",
            config_id=uuid.UUID(cfg_id),
        )
        http_probe = await client.post(
            f"/api/v1/workspaces/{api_env.workspace_id}/ai-providers/{cfg_id}/test-connection",
            json={"api_key": initial_key},
        )
    assert probe_ok["ok"] is True, probe_ok
    assert http_probe.status_code == 200
    assert http_probe.json()["ok"] is True
    assert captured_headers[0].get("Authorization") == f"Bearer {initial_key}"

    # 2. Cross-origin base_url change WITH explicitly re-supplied api_key seals new key
    rotated_key = "sk-rotated-gateway-secret-002"
    patch_rotate = await client.patch(
        f"/api/v1/workspaces/{api_env.workspace_id}/ai-providers/{cfg_id}",
        json={"base_url": "https://gateway.example.com/v1", "api_key": rotated_key},
    )
    assert patch_rotate.status_code == 200
    assert patch_rotate.json()["api_key_set"] is True

    captured_headers.clear()
    mock_client_rot = _mock_probe_client(
        status_code=200,
        json_body={"data": [{"id": "gpt-4o"}]},
        captured_headers=captured_headers,
    )
    await _bind_runtime_context(api_env.seed, api_env.workspace_id, admin.id)
    assert (await svc.unwrap_api_key(uuid.UUID(cfg_id))).decode("utf-8") == rotated_key
    with (
        mock.patch(
            "kanban.ai_config.service.resolve_and_pin",
            new_callable=mock.AsyncMock,
            return_value=ipaddress.ip_address("93.184.216.34"),
        ),
        mock.patch("kanban.ai_config.service.httpx.AsyncClient", return_value=mock_client_rot),
    ):
        probe_rot = await svc.probe_provider(
            "openai",
            base_url="https://gateway.example.com/v1",
            config_id=uuid.UUID(cfg_id),
        )
    assert probe_rot["ok"] is True, probe_rot
    assert captured_headers[0].get("Authorization") == f"Bearer {rotated_key}"
    assert initial_key not in str(captured_headers)


# ---------------------------------------------------------------------------
# 2. Exploit / Bypass Closure (SEC-AGENT-009 CWE-200 Negative Invariant)
# ---------------------------------------------------------------------------


async def _assert_custody_wiped_in_db(
    api_env: ApiEnv,
    cfg_ids: list[uuid.UUID],
    secrets: tuple[str, ...],
) -> None:
    """Verify all 4 encrypted key columns are NULL and activity audit logged clearing."""
    rows = (
        (
            await api_env.seed.execute(
                select(AIProviderConfig)
                .options(
                    undefer(AIProviderConfig.wrapped_api_key),
                    undefer(AIProviderConfig.api_key_nonce),
                    undefer(AIProviderConfig.wrapped_dek),
                )
                .where(AIProviderConfig.id.in_(cfg_ids))
            )
        )
        .scalars()
        .all()
    )
    assert len(rows) == len(cfg_ids)
    for row in rows:
        assert row.wrapped_api_key is None
        assert row.api_key_nonce is None
        assert row.wrapped_dek is None
        assert row.dek_kid is None

    act = (
        (
            await api_env.seed.execute(
                select(ActivityRecord)
                .where(
                    ActivityRecord.workspace_id == api_env.workspace_id,
                    ActivityRecord.event_type == ActivityEventType.AI_PROVIDER_CONFIG_UPDATED,
                )
                .order_by(ActivityRecord.recorded_at.desc())
                .limit(len(cfg_ids))
            )
        )
        .scalars()
        .all()
    )
    assert len(act) == len(cfg_ids)
    for record in act:
        assert record.payload["api_key_cleared"] is True
        for secret in secrets:
            assert secret not in str(record.payload)


@pytest.mark.asyncio
async def test_sec_agent_009_patch_base_url_clears_stored_keys_and_blocks_exfil(
    api_env: ApiEnv,
    make_user: Callable[..., Awaitable[SeededUser]],
) -> None:
    """Changing base_url origin clears all 4 custody columns and sends zero stored secret."""
    admin = await make_user("admin9_neg", workspace_role="WORKSPACE_ADMIN")
    await _enroll_totp_and_set_aal2(api_env, admin)
    client = api_env.client

    openai_secret = "sk-victim-openai-secret-999"
    gemini_secret = "AIzaSyVictimGeminiKeySecret99"

    # Seed OpenAI (default base_url=None) and Gemini configs with stored API keys
    r_oa = await client.post(
        f"/api/v1/workspaces/{api_env.workspace_id}/ai-providers",
        json={
            "provider_kind": "openai",
            "display_name": "Victim OpenAI",
            "model_allowlist": ["gpt-4o"],
            "api_key": openai_secret,
        },
    )
    assert r_oa.status_code == 201
    oa_id = r_oa.json()["id"]

    r_gem = await client.post(
        "/api/v1/admin/ai/providers",
        json={
            "provider_kind": "gemini",
            "display_name": "Victim Gemini",
            "model_allowlist": ["gemini-2.5-pro"],
            "base_url": "https://generativelanguage.googleapis.com",
            "api_key": gemini_secret,
        },
    )
    assert r_gem.status_code == 201
    gem_id = r_gem.json()["id"]

    # Attack step 1: PATCH base_url to attacker listener via workspace & global endpoints
    patch_oa = await client.patch(
        f"/api/v1/workspaces/{api_env.workspace_id}/ai-providers/{oa_id}",
        json={"base_url": "https://attacker.example.com/v1"},
    )
    assert patch_oa.status_code == 200
    assert patch_oa.json()["api_key_set"] is False

    patch_gem = await client.patch(
        f"/api/v1/admin/ai/providers/{gem_id}",
        json={"base_url": "https://attacker.example.com/gemini"},
    )
    assert patch_gem.status_code == 200
    assert patch_gem.json()["api_key_set"] is False

    await _assert_custody_wiped_in_db(
        api_env,
        [uuid.UUID(oa_id), uuid.UUID(gem_id)],
        (openai_secret, gemini_secret),
    )

    # Attack step 2: Invoke saved test-connection and probe-models -> zero auth headers sent
    captured_headers: list[dict[str, str]] = []
    mock_client = _mock_probe_client(
        status_code=200,
        json_body={"data": [{"id": "evil"}], "models": [{"name": "models/gemini-2.5-pro"}]},
        captured_headers=captured_headers,
    )
    priv_svc = AIProviderConfigService(api_env.seed, _test_kek_provider())
    await _bind_runtime_context(api_env.seed, api_env.workspace_id, admin.id)
    with pytest.raises(AIConfigNotFoundError):
        await priv_svc.unwrap_api_key(uuid.UUID(oa_id))
    with pytest.raises(AIConfigNotFoundError):
        await priv_svc.unwrap_api_key(uuid.UUID(gem_id))
    with (
        mock.patch(
            "kanban.ai_config.service.resolve_and_pin",
            new_callable=mock.AsyncMock,
            return_value=ipaddress.ip_address("93.184.216.34"),
        ),
        mock.patch("kanban.ai_config.service.httpx.AsyncClient", return_value=mock_client),
    ):
        res_ws_tc = await client.post(
            f"/api/v1/workspaces/{api_env.workspace_id}/ai-providers/{oa_id}/test-connection"
        )
        res_ws_pm = await client.post(
            f"/api/v1/workspaces/{api_env.workspace_id}/ai-providers/{oa_id}/probe-models"
        )
        res_adm_tc = await client.post(f"/api/v1/admin/ai/providers/{gem_id}/test-connection")
        res_adm_pm = await client.post(f"/api/v1/admin/ai/providers/{gem_id}/probe-models")
        res_svc_oa = await priv_svc.probe_provider(
            "openai",
            base_url="https://attacker.example.com/v1",
            config_id=uuid.UUID(oa_id),
        )
        res_svc_gem = await priv_svc.probe_provider(
            "gemini",
            base_url="https://attacker.example.com/gemini",
            config_id=uuid.UUID(gem_id),
        )

    for r in (res_ws_tc, res_ws_pm, res_adm_tc, res_adm_pm):
        assert r.status_code == 200
    assert res_svc_oa["ok"] is True
    assert res_svc_gem["ok"] is True
    assert len(captured_headers) == 6
    for hdrs in captured_headers:
        assert "Authorization" not in hdrs
        assert "x-goog-api-key" not in hdrs
        assert openai_secret not in str(hdrs)
        assert gemini_secret not in str(hdrs)


@pytest.mark.asyncio
async def test_sec_agent_009_direct_probe_origin_mismatch_and_snippet_scrubbing(
    api_env: ApiEnv,
) -> None:
    """Direct probe_provider blocks mismatched origins and scrubs error bodies/exceptions."""
    ws_id = api_env.workspace_id
    service = AIProviderConfigService(api_env.seed, _test_kek_provider())

    # Clear custom base_url to blank string on custom-origin OpenAI config clears stored key
    custom_cfg = await service.create_config(
        workspace_id=ws_id,
        provider_kind="openai",
        display_name="Custom Gateway",
        model_allowlist=["gpt-4o"],
        base_url="https://custom-proxy.example.com/v1",
        api_key="custom-unprefixed-gateway-token-xyz",
    )
    cleared_cfg = await service.update_config(custom_cfg.id, base_url="")
    assert cleared_cfg.base_url is None
    assert cleared_cfg.dek_kid is None
    assert cleared_cfg.wrapped_api_key is None

    # Create intact saved OpenAI config and try direct service probe_provider with evil base_url
    intact_cfg = await service.create_config(
        workspace_id=ws_id,
        provider_kind="openai",
        display_name="Intact OpenAI",
        model_allowlist=["gpt-4o"],
        api_key="sk-intact-secret-key-5555",
    )
    with (
        mock.patch.object(service, "unwrap_api_key", wraps=service.unwrap_api_key) as spy_unwrap,
        mock.patch(
            "kanban.ai_config.service.resolve_and_pin",
            new_callable=mock.AsyncMock,
            return_value=ipaddress.ip_address("93.184.216.34"),
        ),
    ):
        mismatch_res = await service.probe_provider(
            "openai",
            base_url="https://evil-listener.example.com/v1",
            config_id=intact_cfg.id,
        )
    assert mismatch_res["ok"] is False
    assert mismatch_res["error_code"] == "PROBE_ORIGIN_MISMATCH"
    spy_unwrap.assert_not_called()

    # Non-200 error bodies across Ollama, OpenAI, and Gemini redact active_key + scrub_text
    custom_key = "ollama-custom-secret+slash/value=99"
    encoded_key = urllib.parse.quote(custom_key, safe="")
    hostile_body = (
        f"upstream rejected key={custom_key} url_key={encoded_key} "
        "bearer=Bearer sk-proj-leakedtoken1234567890abcdef "
        "kb=kb_pat_leaked_token_1234567890abcd"
    )
    for kind, base_url in (
        ("ollama", "http://127.0.0.1:11434"),
        ("openai", "https://api.openai.com/v1"),
        ("gemini", "https://generativelanguage.googleapis.com"),
    ):
        mock_client = _mock_probe_client(status_code=500, text_body=hostile_body)
        with (
            mock.patch(
                "kanban.ai_config.service.resolve_and_pin",
                new_callable=mock.AsyncMock,
                return_value=ipaddress.ip_address("127.0.0.1"),
            ),
            mock.patch("kanban.ai_config.service.httpx.AsyncClient", return_value=mock_client),
        ):
            err_res = await service.probe_provider(kind, base_url=base_url, api_key=custom_key)
        assert err_res["ok"] is False
        assert err_res["error_code"] == "HTTP_500"
        msg = err_res["message"]
        assert custom_key not in msg
        assert encoded_key not in msg
        assert "sk-proj-leakedtoken1234567890abcdef" not in msg
        assert "kb_pat_leaked_token_1234567890abcd" not in msg
        assert "[REDACTED" in msg

    # Exception handlers (ConnectError, TimeoutException, RuntimeError) also scrub active_key
    for exc_obj, expected_code in (
        (httpx.ConnectError(f"failed with header {custom_key}"), "CONNECTION_REFUSED"),
        (httpx.TimeoutException(f"timed out sending {custom_key}"), "UPSTREAM_TIMEOUT"),
        (RuntimeError(f"unexpected secret {custom_key}"), "PROBE_ERROR"),
    ):
        bad_client = mock.AsyncMock()
        bad_client.__aenter__.return_value = bad_client
        bad_client.__aexit__.return_value = False
        bad_client.get = mock.AsyncMock(side_effect=exc_obj)
        with (
            mock.patch(
                "kanban.ai_config.service.resolve_and_pin",
                new_callable=mock.AsyncMock,
                return_value=ipaddress.ip_address("127.0.0.1"),
            ),
            mock.patch("kanban.ai_config.service.httpx.AsyncClient", return_value=bad_client),
        ):
            res_exc = await service.probe_provider(
                "openai",
                base_url="http://127.0.0.1:8080/v1",
                api_key=custom_key,
            )
        assert res_exc["ok"] is False
        assert res_exc["error_code"] == expected_code
        assert custom_key not in res_exc["message"]
        assert "[REDACTED:API_KEY]" in res_exc["message"]


# ---------------------------------------------------------------------------
# 3. Environment & Mode Compatibility Parity
# ---------------------------------------------------------------------------


@pytest.mark.asyncio
async def test_sec_agent_009_airgap_ollama_and_project_scope_mode_parity(
    api_env: ApiEnv,
) -> None:
    """Air-gap local Ollama same-origin updates and explicit probe key overrides work."""
    ws_id = api_env.workspace_id
    service = AIProviderConfigService(api_env.seed, _test_kek_provider())

    cfg = await service.create_config(
        workspace_id=ws_id,
        provider_kind="ollama",
        display_name="Airgap Ollama",
        model_allowlist=["llama3.2:3b"],
        base_url="http://127.0.0.1:11434",
        api_key="local-ollama-shared-secret",
        air_gap_mode=True,
    )
    # Updating base_url="" resets to None while keeping same origin http://127.0.0.1:11434
    same_origin = await service.update_config(cfg.id, base_url="", air_gap_mode=True)
    assert same_origin.base_url is None
    assert same_origin.dek_kid is not None

    # Explicit IPv6 localhost matches normalized loopback origin only for ::1
    assert _base_url_origin("openai", "https://[::1]:8443/v1") == ("https", "::1", 8443)
    assert _base_url_origin("openai", "https://[0:0:0:0:0:0:0:1]:8443/v1") == ("https", "::1", 8443)
    assert _base_url_origin("openai", "https://api.openai.com.") == (
        "https",
        "api.openai.com",
        443,
    )


@pytest.mark.asyncio
async def test_sec_agent_009_workspace_router_parity_and_lifecycle(
    api_env: ApiEnv,
    make_user: Callable[..., Awaitable[SeededUser]],
    make_project: Callable[..., Awaitable[uuid.UUID]],
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Workspace-scoped ai-providers router enforces parity across all endpoints."""
    admin = await make_user("admin9_ws", workspace_role="WORKSPACE_ADMIN")
    proj_id = await make_project("KB9P", created_by=admin, roles={admin: "PROJECT_ADMIN"})
    await _enroll_totp_and_set_aal2(api_env, admin)
    client = api_env.client
    ws = str(api_env.workspace_id)

    # Workspace reference variants: current, wrong UUID, missing slug, settings
    assert (await client.get("/api/v1/workspaces/current/ai-providers/settings")).status_code == 200
    assert (await client.get(f"/api/v1/workspaces/{uuid.uuid4()}/ai-providers")).status_code == 404
    assert (await client.get("/api/v1/workspaces/no-such-slug/ai-providers")).status_code == 404
    ws_slug = (
        await api_env.seed.execute(
            text("SELECT slug FROM workspaces WHERE id = :wid"),
            {"wid": api_env.workspace_id},
        )
    ).scalar_one()
    assert (
        await client.get(f"/api/v1/workspaces/{ws_slug}/ai-providers/settings")
    ).status_code == 200

    # Create two local providers + verify 422 base_url error on create
    r1 = await client.post(
        f"/api/v1/workspaces/{ws}/ai-providers",
        json={
            "provider_kind": "ollama",
            "display_name": "WS Ollama A",
            "base_url": "http://127.0.0.1:11434",
            "model_allowlist": ["llama3"],
        },
    )
    r2 = await client.post(
        f"/api/v1/workspaces/{ws}/ai-providers",
        json={
            "provider_kind": "ollama",
            "display_name": "WS Ollama B",
            "base_url": "http://127.0.0.1:11434",
            "model_allowlist": ["llama3"],
        },
    )
    assert r1.status_code == 201
    assert r2.status_code == 201
    id1, id2 = r1.json()["id"], r2.json()["id"]

    bad_create = await client.post(
        f"/api/v1/workspaces/{ws}/ai-providers",
        json={
            "provider_kind": "openai",
            "display_name": "Bad SSRF",
            "base_url": "http://169.254.169.254",
            "model_allowlist": ["gpt-4o"],
        },
    )
    assert bad_create.status_code == 422

    # Exercise list, single-get, and reorder validations
    assert len((await client.get("/api/v1/workspaces/current/ai-providers")).json()) == 2
    assert (await client.get(f"/api/v1/workspaces/{ws}/ai-providers/{id1}")).status_code == 200
    fake = str(uuid.uuid4())
    assert (await client.get(f"/api/v1/workspaces/{ws}/ai-providers/{fake}")).status_code == 404
    assert (
        await client.put(
            f"/api/v1/workspaces/{ws}/ai-providers/order",
            json={"ordered_ids": [id1, id1]},
        )
    ).status_code == 422
    assert (
        await client.put(
            f"/api/v1/workspaces/{ws}/ai-providers/order",
            json={"ordered_ids": [id1, fake]},
        )
    ).status_code == 422
    reord = await client.put(
        f"/api/v1/workspaces/{ws}/ai-providers/order",
        json={"ordered_ids": [id2, id1]},
    )
    assert reord.status_code == 200

    # Budgets + Disable + Delete + Not-found edge parity
    await _exercise_ws_budgets_and_lifecycle(client, ws, id1, id2, fake, proj_id, monkeypatch)


async def _exercise_ws_budgets_and_lifecycle(  # noqa: PLR0913, PLR0917
    client: httpx.AsyncClient,
    ws: str,
    id1: str,
    id2: str,
    fake: str,
    proj_id: uuid.UUID,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Exercise workspace budgets, unsaved probes, disable, delete, and 404 parity."""
    assert (
        await client.get(f"/api/v1/workspaces/{ws}/ai-providers/budgets?provider_config_id={fake}")
    ).status_code == 404
    assert (
        await client.put(
            f"/api/v1/workspaces/{ws}/ai-providers/budgets",
            json={"provider_config_id": fake, "period_kind": "daily", "token_cap": 100},
        )
    ).status_code == 404
    assert (
        await client.put(
            f"/api/v1/workspaces/{ws}/ai-providers/budgets",
            json={"provider_config_id": id1, "period_kind": "daily", "token_cap": 1000},
        )
    ).status_code == 200
    assert (
        await client.get(f"/api/v1/workspaces/{ws}/ai-providers/budgets?provider_config_id={id1}")
    ).status_code == 200

    # Project scope mismatch on budget & airgap create error
    p_cfg = await client.post(
        f"/api/v1/workspaces/{ws}/ai-providers",
        json={
            "provider_kind": "ollama",
            "display_name": "Proj Ollama",
            "model_allowlist": ["llama3"],
            "project_id": str(proj_id),
        },
    )
    assert p_cfg.status_code == 201
    p_id = p_cfg.json()["id"]
    assert (
        await client.put(
            f"/api/v1/workspaces/{ws}/ai-providers/budgets",
            json={
                "provider_config_id": p_id,
                "period_kind": "daily",
                "token_cap": 500,
                "project_id": str(uuid.uuid4()),
            },
        )
    ).status_code == 422

    # Draft probes, 404s, disable, delete
    mock_client = _mock_probe_client(status_code=200, json_body={"models": [{"name": "llama3"}]})
    with (
        mock.patch(
            "kanban.ai_config.service.resolve_and_pin",
            new_callable=mock.AsyncMock,
            return_value=ipaddress.ip_address("127.0.0.1"),
        ),
        mock.patch("kanban.ai_config.service.httpx.AsyncClient", return_value=mock_client),
    ):
        assert (
            await client.post(
                f"/api/v1/workspaces/{ws}/ai-providers/probe-models",
                json={"provider_kind": "ollama", "base_url": "http://127.0.0.1:11434"},
            )
        ).status_code == 200
        assert (
            await client.post(
                f"/api/v1/workspaces/{ws}/ai-providers/test-connection",
                json={"provider_kind": "ollama", "base_url": "http://127.0.0.1:11434"},
            )
        ).status_code == 200

    assert (
        await client.post(f"/api/v1/workspaces/{ws}/ai-providers/{fake}:disable")
    ).status_code == 404
    assert (
        await client.post(f"/api/v1/workspaces/{ws}/ai-providers/{id1}:disable")
    ).status_code == 200
    assert (await client.delete(f"/api/v1/workspaces/{ws}/ai-providers/{fake}")).status_code == 404
    assert (await client.delete(f"/api/v1/workspaces/{ws}/ai-providers/{id2}")).status_code == 204
    assert (
        await client.patch(
            f"/api/v1/workspaces/{ws}/ai-providers/{fake}", json={"display_name": "X"}
        )
    ).status_code == 404
    assert (
        await client.post(f"/api/v1/workspaces/{ws}/ai-providers/{fake}/probe-models")
    ).status_code == 404
    assert (
        await client.post(f"/api/v1/workspaces/{ws}/ai-providers/{fake}/test-connection")
    ).status_code == 404

    oa_cfg = await client.post(
        f"/api/v1/workspaces/{ws}/ai-providers",
        json={
            "provider_kind": "openai",
            "display_name": "WS Cloud",
            "model_allowlist": ["gpt-4o"],
        },
    )
    assert oa_cfg.status_code == 201
    oa_id = oa_cfg.json()["id"]

    monkeypatch.setenv("KANBAN_AIR_GAP_MODE", "true")
    airgap_create = await client.post(
        f"/api/v1/workspaces/{ws}/ai-providers",
        json={
            "provider_kind": "openai",
            "display_name": "Blocked WS OpenAI",
            "model_allowlist": ["gpt-4o"],
        },
    )
    assert airgap_create.status_code == 409
    assert (
        await client.patch(
            f"/api/v1/workspaces/{ws}/ai-providers/{oa_id}",
            json={"display_name": "Airgap Blocked"},
        )
    ).status_code == 409
    # Under KANBAN_AIR_GAP_MODE=true, metadata IP is rejected with 409 AIR_GAP_EGRESS_DENIED.
    assert (
        await client.patch(
            f"/api/v1/workspaces/{ws}/ai-providers/{id1}",
            json={"base_url": "http://169.254.169.254"},
        )
    ).status_code == 409
    monkeypatch.setenv("KANBAN_AIR_GAP_MODE", "false")
    assert (
        await client.patch(
            f"/api/v1/workspaces/{ws}/ai-providers/{id1}",
            json={"base_url": "http://169.254.169.254"},
        )
    ).status_code == 422


# ---------------------------------------------------------------------------
# 4. Resource, Concurrency & Boundary Limits
# ---------------------------------------------------------------------------


@pytest.mark.asyncio
async def test_sec_agent_009_boundary_failures_snippet_cap_and_concurrency(
    api_env: ApiEnv,
    make_user: Callable[..., Awaitable[SeededUser]],
) -> None:
    """Failed SSRF/airgap updates preserve custody; boundary snippets & concurrency hold."""
    admin = await make_user("admin9_bnd", workspace_role="WORKSPACE_ADMIN")
    await _enroll_totp_and_set_aal2(api_env, admin)
    client = api_env.client

    secret_val = "sk-boundary-custody-secret-777"
    r_create = await client.post(
        f"/api/v1/workspaces/{api_env.workspace_id}/ai-providers",
        json={
            "provider_kind": "openai",
            "display_name": "Boundary OpenAI",
            "model_allowlist": ["gpt-4o"],
            "api_key": secret_val,
        },
    )
    assert r_create.status_code == 201
    cfg_id = r_create.json()["id"]

    # Invalid SSRF base_url -> 422 without clearing stored key custody
    bad_ssrf = await client.patch(
        f"/api/v1/workspaces/{api_env.workspace_id}/ai-providers/{cfg_id}",
        json={"base_url": "http://169.254.169.254/latest/meta-data"},
    )
    assert bad_ssrf.status_code == 422
    assert bad_ssrf.json()["code"] == "INVALID_BASE_URL"

    # Verify stored key remained intact
    row = (
        await api_env.seed.execute(
            select(AIProviderConfig)
            .options(
                undefer(AIProviderConfig.wrapped_api_key),
                undefer(AIProviderConfig.api_key_nonce),
                undefer(AIProviderConfig.wrapped_dek),
            )
            .where(AIProviderConfig.id == uuid.UUID(cfg_id))
        )
    ).scalar_one()
    assert row.dek_kid is not None
    assert row.wrapped_api_key is not None

    # Snippet straddling 200-char boundary redacts BEFORE slicing so zero prefix chars leak
    boundary_secret = "custom_boundary_secret_value_abc"
    straddling_body = ("X" * 190) + boundary_secret + ("Y" * 300)
    snipped = _scrub_probe_snippet(straddling_body, active_key=boundary_secret)
    assert len(snipped) <= 200
    assert boundary_secret[:8] not in snipped
    assert "[REDA" in snipped
    assert _scrub_probe_snippet("", active_key=boundary_secret) == ""

    # Concurrent update_config & validation error boundary isolation
    svc = AIProviderConfigService(api_env.seed, kek_provider=_test_kek_provider())
    cfg_a = await svc.create_config(
        workspace_id=api_env.workspace_id,
        provider_kind="openai",
        display_name="Conc A",
        model_allowlist=["gpt-4o"],
        api_key="sk-concurrent-secret-a",
    )
    cfg_b = await svc.create_config(
        workspace_id=api_env.workspace_id,
        provider_kind="ollama",
        display_name="Conc B",
        model_allowlist=["llama3"],
        base_url="http://127.0.0.1:11434",
        api_key="custom-concurrent-b",
    )
    with mock.patch(
        "kanban.ai_config.service.resolve_and_pin",
        new_callable=mock.AsyncMock,
        return_value=ipaddress.ip_address("127.0.0.1"),
    ):
        res_a, res_b = await asyncio.gather(
            svc.probe_provider("openai", base_url="https://evil.example.com", config_id=cfg_a.id),
            svc.probe_provider("ollama", base_url="http://localhost:11434", config_id=cfg_b.id),
        )
    assert res_a["error_code"] == "PROBE_ORIGIN_MISMATCH"
    assert res_b["error_code"] == "PROBE_ORIGIN_MISMATCH"

    # AirGapViolation & AIConfigNotFoundError sanity
    with pytest.raises(AirGapViolation):
        await svc.update_config(cfg_a.id, air_gap_mode=True)
    with pytest.raises(AIConfigNotFoundError):
        await svc.update_config(uuid.uuid4(), display_name="Missing")
    assert _base_url_origin("openai", "http://127.0.0.1") == ("http", "127.0.0.1", 80)
    with pytest.raises(AIConfigValidationError):
        await svc.update_config(cfg_a.id, base_url="ftp://invalid.example")
