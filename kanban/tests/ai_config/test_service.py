# Copyright 2026 Kanban Platform Contributors
# Apache-2.0 License. See LICENSE for details.
"""Unit tests for AIProviderConfigService, key custody, and air-gap enforcement (KB-P5-05a)."""

from __future__ import annotations

import ipaddress
import uuid
from types import SimpleNamespace
from typing import TYPE_CHECKING
from unittest import mock

import httpx
import pytest
from sqlalchemy import text

from database.rls.context import RLSContext, bind_rls_context
from database.session import RLSContextError, RLSSessionFactory, UnboundRLSSessionError
from database.testing.pg_harness import build_dsn
from database.tests.conftest import bootstrap_workspace_admin
from kanban.ai_config.model_capabilities import (
    compute_ollama_effective_ctx,
    get_task_requirements,
    next_oom_stepdown_ctx,
    parse_gemini_model_entry,
    parse_modelfile_num_ctx,
    parse_ollama_ps_metadata,
    parse_ollama_show_metadata,
    parse_openai_model_entry,
    try_parse_json_dict,
)
from kanban.ai_config.net_guard import EgressDeniedError
from kanban.ai_config.service import (
    AIConfigNotFoundError,
    AIConfigValidationError,
    AIProviderConfigService,
    AirGapViolation,
    EnvelopeIntegrityError,
    validate_base_url,
)
from kanban.security.envelope import StaticKekProvider
from kanban.tests.security.helpers import create_project, rebuild_era

if TYPE_CHECKING:
    from sqlalchemy.ext.asyncio import AsyncEngine, AsyncSession


@pytest.fixture
def kek_provider() -> StaticKekProvider:
    """Fixture providing static KEK provider."""
    return StaticKekProvider(
        keys={"kek-v1": b"k" * 32, "kek-v2": b"m" * 32},
        current="kek-v1",
    )


@pytest.mark.asyncio
async def test_01_positive_create_and_unwrap_secret(
    db_session: AsyncSession,
    kek_provider: StaticKekProvider,
) -> None:
    """Test Case 1: Positive create config with key, verify public dict and unwrap roundtrip."""
    ws_id, _ = await bootstrap_workspace_admin(db_session)
    service = AIProviderConfigService(db_session, kek_provider)

    original_key = bytearray(b"test-openai-super-secret-key-12345")
    config = await service.create_config(
        workspace_id=ws_id,
        provider_kind="openai",
        display_name="Production OpenAI",
        model_allowlist=["gpt-4o", "gpt-4o-mini"],
        residency_tier="us-east-1",
        base_url="https://api.openai.com/v1",
        api_key=original_key,
    )

    # 1. Row has ciphertext, nonce, wrapped_dek, dek_kid
    assert config.wrapped_api_key is not None
    assert len(config.wrapped_api_key) > 0
    assert config.api_key_nonce is not None
    assert len(config.api_key_nonce) == 12
    assert config.wrapped_dek is not None
    assert len(config.wrapped_dek) > 0
    assert config.dek_kid == "kek-v1"

    # 2. to_public_dict() has api_key_set: true and no secret key material
    public_dict = service.to_public_dict(config)
    assert public_dict["api_key_set"] is True
    assert "wrapped_api_key" not in public_dict
    assert "api_key_nonce" not in public_dict
    assert "wrapped_dek" not in public_dict
    assert "dek_kid" not in public_dict
    assert public_dict["display_name"] == "Production OpenAI"
    assert public_dict["provider_kind"] == "openai"

    # 3. Unwrap through ai_provider_secret yields original plaintext key
    unwrapped = await service.unwrap_api_key(config.id)
    assert unwrapped == bytearray(b"test-openai-super-secret-key-12345")


@pytest.mark.asyncio
async def test_03_gcm_tag_tamper_fails_closed(
    db_session: AsyncSession,
    kek_provider: StaticKekProvider,
) -> None:
    """Test Case 3: GCM tag tamper (flip 1 byte) raises EnvelopeIntegrityError."""
    ws_id, _ = await bootstrap_workspace_admin(db_session)
    service = AIProviderConfigService(db_session, kek_provider)

    config = await service.create_config(
        workspace_id=ws_id,
        provider_kind="fixture",
        display_name="Fixture LLM",
        model_allowlist=["fixture-fast"],
        residency_tier="test-tier",
        api_key=bytearray(b"fixture-secret-token"),
    )

    assert config.wrapped_api_key is not None
    assert config.api_key_nonce is not None
    assert config.wrapped_dek is not None
    assert config.dek_kid is not None

    # Flip 1 byte in the wrapped API key ciphertext/tag
    tampered_bytes = bytearray(config.wrapped_api_key)
    tampered_bytes[-1] ^= 0x01

    tampered_secret = (
        bytes(tampered_bytes),
        config.api_key_nonce,
        config.wrapped_dek,
        config.dek_kid,
    )

    with pytest.raises(EnvelopeIntegrityError) as exc_info:
        await service.unwrap_api_key(config.id, secret_override=tampered_secret)

    assert exc_info.value.code == "TAG_MISMATCH"


@pytest.mark.asyncio
async def test_04_save_gemini_air_gap_violation(
    db_session: AsyncSession,
    kek_provider: StaticKekProvider,
) -> None:
    """Test Case 4: Security: save gemini/openai with air_gap_mode=TRUE raises AirGapViolation."""
    ws_id, _ = await bootstrap_workspace_admin(db_session)
    service = AIProviderConfigService(db_session, kek_provider)

    # 1. Saving gemini under air_gap_mode=True raises AirGapViolation
    with pytest.raises(AirGapViolation) as exc_gemini:
        await service.create_config(
            workspace_id=ws_id,
            provider_kind="gemini",
            display_name="Cloud Gemini",
            model_allowlist=["gemini-1.5-pro"],
            air_gap_mode=True,
        )
    assert exc_gemini.value.code == "AIR_GAP_EGRESS_DENIED"

    # 2. Saving openai under air_gap_mode=True raises AirGapViolation
    with pytest.raises(AirGapViolation) as exc_openai:
        await service.create_config(
            workspace_id=ws_id,
            provider_kind="openai",
            display_name="Cloud OpenAI",
            model_allowlist=["gpt-4o"],
            air_gap_mode=True,
        )
    assert exc_openai.value.code == "AIR_GAP_EGRESS_DENIED"

    # 3. Saving ollama and fixture under air_gap_mode=True is permitted
    ollama_cfg = await service.create_config(
        workspace_id=ws_id,
        provider_kind="ollama",
        display_name="Local Ollama",
        model_allowlist=["llama3.1:8b"],
        air_gap_mode=True,
    )
    assert ollama_cfg.provider_kind == "ollama"

    fixture_cfg = await service.create_config(
        workspace_id=ws_id,
        provider_kind="fixture",
        display_name="Fixture LLM",
        model_allowlist=["fixture-model"],
        air_gap_mode=True,
    )
    assert fixture_cfg.provider_kind == "fixture"

    # 4. Saving gemini under air_gap_mode=False succeeds
    cloud_ok = await service.create_config(
        workspace_id=ws_id,
        provider_kind="gemini",
        display_name="Permitted Cloud Gemini",
        model_allowlist=["gemini-1.5-pro"],
        air_gap_mode=False,
    )
    assert cloud_ok.provider_kind == "gemini"


@pytest.mark.asyncio
async def test_05_plaintext_bytearray_zeroized_after_create(
    db_session: AsyncSession,
    kek_provider: StaticKekProvider,
) -> None:
    """Test Case 5: Security: plaintext bytearray is all zero bytes after create() returns."""
    ws_id, _ = await bootstrap_workspace_admin(db_session)
    service = AIProviderConfigService(db_session, kek_provider)

    secret_payload = b"test-sensitive-api-token-must-be-scrubbed"
    key_buf = bytearray(secret_payload)
    assert any(b != 0 for b in key_buf)

    config = await service.create_config(
        workspace_id=ws_id,
        provider_kind="openai",
        display_name="Zeroize Test Provider",
        model_allowlist=["gpt-4o"],
        api_key=key_buf,
    )

    # In-place zeroization verified: every single byte in the caller's bytearray is 0x00
    assert len(key_buf) == len(secret_payload)
    assert all(b == 0 for b in key_buf)

    # Key was sealed properly and can still be unwrapped
    unwrapped = await service.unwrap_api_key(config.id)
    assert unwrapped == bytearray(secret_payload)


def test_base_url_validation_matrix() -> None:
    """Verify base_url constraints: schemes, userinfo, queries, fragments, and loopback rules."""
    # Valid configurations
    assert validate_base_url(None) is None
    assert validate_base_url("   ") is None
    assert validate_base_url("https://api.openai.com/v1") == "https://api.openai.com/v1"
    assert validate_base_url("http://127.0.0.1:11434") == "http://127.0.0.1:11434"
    assert validate_base_url("http://localhost:8000") == "http://localhost:8000"
    assert validate_base_url("http://[::1]:8080") == "http://[::1]:8080"

    # Invalid schemes
    with pytest.raises(AIConfigValidationError, match="scheme must be 'http' or 'https'"):
        validate_base_url("ftp://127.0.0.1:11434")

    # Userinfo rejected
    with pytest.raises(AIConfigValidationError, match="userinfo"):
        validate_base_url("https://user:pass@api.openai.com/v1")

    # Query parameters rejected
    with pytest.raises(AIConfigValidationError, match="query parameters"):
        validate_base_url("https://api.openai.com/v1?token=123")

    # Fragment rejected
    with pytest.raises(AIConfigValidationError, match="fragment"):
        validate_base_url("https://api.openai.com/v1#heading")

    # Insecure HTTP on non-loopback rejected
    with pytest.raises(AIConfigValidationError, match="must use HTTPS unless targeting loopback"):
        validate_base_url("http://api.openai.com/v1")


@pytest.mark.asyncio
async def test_field_validation_errors(
    db_session: AsyncSession,
    kek_provider: StaticKekProvider,
) -> None:
    """Verify validation errors for provider_kind, display_name, models, and residency_tier."""
    ws_id, _ = await bootstrap_workspace_admin(db_session)
    service = AIProviderConfigService(db_session, kek_provider)

    # 1. Invalid provider kind
    with pytest.raises(AIConfigValidationError, match="provider_kind must be one of"):
        await service.create_config(
            workspace_id=ws_id,
            provider_kind="unknown-kind",
            display_name="Invalid Provider",
            model_allowlist=["model-1"],
        )

    # 2. Display name too short or too long
    with pytest.raises(AIConfigValidationError, match="display_name length"):
        await service.create_config(
            workspace_id=ws_id,
            provider_kind="fixture",
            display_name="",
            model_allowlist=["model-1"],
        )
    with pytest.raises(AIConfigValidationError, match="display_name length"):
        await service.create_config(
            workspace_id=ws_id,
            provider_kind="fixture",
            display_name="A" * 81,
            model_allowlist=["model-1"],
        )

    # 3. Model allowlist empty or too large or containing empty items
    with pytest.raises(AIConfigValidationError, match="model_allowlist cardinality"):
        await service.create_config(
            workspace_id=ws_id,
            provider_kind="fixture",
            display_name="Empty Models",
            model_allowlist=[],
        )
    with pytest.raises(AIConfigValidationError, match="model_allowlist cardinality"):
        await service.create_config(
            workspace_id=ws_id,
            provider_kind="fixture",
            display_name="Too Many Models",
            model_allowlist=[f"m-{i}" for i in range(33)],
        )
    with pytest.raises(AIConfigValidationError, match="non-empty string"):
        await service.create_config(
            workspace_id=ws_id,
            provider_kind="fixture",
            display_name="Blank Model Entry",
            model_allowlist=["valid", "  "],
        )

    # 4. Residency tier regex violation
    with pytest.raises(AIConfigValidationError, match="residency_tier must match"):
        await service.create_config(
            workspace_id=ws_id,
            provider_kind="fixture",
            display_name="Bad Residency",
            model_allowlist=["model-1"],
            residency_tier="INVALID TIER WITH SPACES",
        )


@pytest.mark.asyncio
async def test_crud_and_lifecycle_operations(
    db_session: AsyncSession,
    kek_provider: StaticKekProvider,
) -> None:
    """Verify create, get, list, update, disable, delete, and string/bytes API key support."""
    ws_id, admin_id = await bootstrap_workspace_admin(db_session)
    proj_id = await create_project(db_session, ws_id, identifier="PRJ", created_by_id=admin_id)

    service = AIProviderConfigService(db_session, kek_provider)

    # 1. Create with str key and project_id
    cfg1 = await service.create_config(
        workspace_id=ws_id,
        project_id=proj_id,
        provider_kind="fixture",
        display_name="Provider 1",
        model_allowlist=["model-a"],
        priority=10,
        api_key="str-api-key-test",
    )
    assert cfg1.project_id == proj_id

    # 2. Create with bytes key (no project_id -> workspace default)
    cfg2 = await service.create_config(
        workspace_id=ws_id,
        project_id=None,
        provider_kind="ollama",
        display_name="Provider 2",
        model_allowlist=["model-b"],
        priority=20,
        api_key=b"bytes-api-key-test",
    )

    # 3. Create without key
    cfg3 = await service.create_config(
        workspace_id=ws_id,
        provider_kind="fixture",
        display_name="Provider 3",
        model_allowlist=["model-c"],
        priority=5,
    )
    assert cfg3.wrapped_api_key is None
    pub3 = service.to_public_dict(cfg3)
    assert pub3["api_key_set"] is False

    # 4. List configs
    all_ws = await service.list_configs(ws_id)
    assert len(all_ws) == 3
    # Ordered by priority: cfg3 (5), cfg1 (10), cfg2 (20)
    assert [c.id for c in all_ws] == [cfg3.id, cfg1.id, cfg2.id]

    proj_only = await service.list_configs(ws_id, project_id=proj_id)
    assert len(proj_only) == 1
    assert proj_only[0].id == cfg1.id

    # 5. Get config
    fetched = await service.get_config(cfg1.id)
    assert fetched is not None
    assert fetched.display_name == "Provider 1"
    assert await service.get_config(uuid.uuid4()) is None

    # 6. Update config fields
    new_key = bytearray(b"rotated-secret-key")
    updated = await service.update_config(
        cfg1.id,
        display_name="Updated Provider 1",
        model_allowlist=["model-a-new", "model-a-v2"],
        residency_tier="eu-west-1",
        base_url="http://127.0.0.1:9000",
        priority=50,
        settings_json={"timeout": 30},
        api_key=new_key,
        is_enabled=True,
    )
    assert updated.display_name == "Updated Provider 1"
    assert updated.model_allowlist == ["model-a-new", "model-a-v2"]
    assert updated.residency_tier == "eu-west-1"
    assert updated.base_url == "http://127.0.0.1:9000"
    assert updated.priority == 50
    assert updated.settings_json == {"timeout": 30}
    assert all(b == 0 for b in new_key)  # zeroized

    # Verify unwrapped key is updated key
    unwrapped_new = await service.unwrap_api_key(cfg1.id)
    assert unwrapped_new == bytearray(b"rotated-secret-key")

    # 7. Update air-gap check
    cloud_cfg = await service.create_config(
        workspace_id=ws_id,
        provider_kind="openai",
        display_name="Cloud For Update",
        model_allowlist=["gpt-4o"],
        air_gap_mode=False,
    )
    with pytest.raises(AirGapViolation):
        await service.update_config(cloud_cfg.id, air_gap_mode=True)

    # 8. Update validation error checks
    with pytest.raises(AIConfigNotFoundError):
        await service.update_config(uuid.uuid4(), display_name="Ghost")
    with pytest.raises(AIConfigValidationError):
        await service.update_config(cfg1.id, display_name="")
    with pytest.raises(AIConfigValidationError):
        await service.update_config(cfg1.id, model_allowlist=[])
    with pytest.raises(AIConfigValidationError):
        await service.update_config(cfg1.id, residency_tier="BAD TIER")

    # 9. Disable config
    disabled = await service.disable_config(cfg2.id)
    assert disabled.is_enabled is False

    # 10. Delete config
    await service.delete_config(cfg2.id)
    assert await service.get_config(cfg2.id) is None


@pytest.mark.asyncio
async def test_unwrap_edge_cases(
    db_session: AsyncSession,
    kek_provider: StaticKekProvider,
) -> None:
    """Verify unwrap_api_key edge cases: missing config and missing secret."""
    ws_id, _ = await bootstrap_workspace_admin(db_session)
    service = AIProviderConfigService(db_session, kek_provider)

    cfg = await service.create_config(
        workspace_id=ws_id,
        provider_kind="fixture",
        display_name="No Key Provider",
        model_allowlist=["m1"],
    )

    # 1. Row has no secret -> AIConfigNotFoundError
    with pytest.raises(AIConfigNotFoundError, match="No secret or configuration found"):
        await service.unwrap_api_key(cfg.id)

    # 2. Non-existent ID -> AIConfigNotFoundError
    with pytest.raises(AIConfigNotFoundError, match="No secret or configuration found"):
        await service.unwrap_api_key(uuid.uuid4())

    # 3. Secret override with non-existent ID -> AIConfigNotFoundError
    with pytest.raises(AIConfigNotFoundError, match="not found"):
        await service.unwrap_api_key(
            uuid.uuid4(),
            secret_override=(b"k", b"n" * 12, b"d", "kek-v1"),
        )


def test_private_lan_and_ssrf_base_urls() -> None:
    """Verify validate_base_url allows private LAN and rejects SSRF/metadata/insecure public."""
    # 1. RFC1918 private IPv4 addresses allowed over http
    assert validate_base_url("http://10.0.0.1:11434") == "http://10.0.0.1:11434"
    assert validate_base_url("http://172.16.0.5:8000/v1") == "http://172.16.0.5:8000/v1"
    assert validate_base_url("http://192.168.1.100:8080") == "http://192.168.1.100:8080"

    # 2. IPv6 ULA (fc00::/7) allowed over http
    assert validate_base_url("http://[fc00::1]:8000") == "http://[fc00::1]:8000"
    assert (
        validate_base_url("http://[fd12:3456:789a::1]:11434") == "http://[fd12:3456:789a::1]:11434"
    )

    # 3. Pinned private LAN hostnames allowed over http
    assert validate_base_url("http://ollama.local:11434") == "http://ollama.local:11434"
    assert validate_base_url("http://vllm.internal:8000") == "http://vllm.internal:8000"
    assert validate_base_url("http://inference.lan:8000") == "http://inference.lan:8000"
    assert validate_base_url("http://model.home:8000") == "http://model.home:8000"
    assert validate_base_url("http://cluster.corp:8000") == "http://cluster.corp:8000"

    # 4. Public HTTPS allowed
    assert validate_base_url("https://api.openai.com/v1") == "https://api.openai.com/v1"
    assert (
        validate_base_url("https://generativelanguage.googleapis.com")
        == "https://generativelanguage.googleapis.com"
    )

    # 5. Public HTTP rejected
    with pytest.raises(AIConfigValidationError, match="must use HTTPS"):
        validate_base_url("http://api.openai.com/v1")
    with pytest.raises(AIConfigValidationError, match="must use HTTPS"):
        validate_base_url("http://8.8.8.8:8000")

    # 6. Hard-denied cloud metadata and link-local rejected on HTTP and HTTPS
    with pytest.raises(AIConfigValidationError, match="link-local, multicast, or metadata"):
        validate_base_url("http://169.254.169.254/latest/meta-data")
    with pytest.raises(AIConfigValidationError, match="link-local, multicast, or metadata"):
        validate_base_url("https://169.254.169.254")
    with pytest.raises(AIConfigValidationError, match="link-local, multicast, or metadata"):
        validate_base_url("http://[fe80::1]:8000")
    with pytest.raises(AIConfigValidationError, match="link-local, multicast, or metadata"):
        validate_base_url("http://100.64.0.1:8000")
    with pytest.raises(AIConfigValidationError, match="link-local, multicast, or metadata"):
        validate_base_url("http://0.0.0.0:8000")
    with pytest.raises(AIConfigValidationError, match="link-local, multicast, or metadata"):
        validate_base_url("http://224.0.0.1:8000")
    with pytest.raises(AIConfigValidationError, match="link-local, multicast, or metadata"):
        validate_base_url("http://[ff02::1]:8000")


@pytest.mark.asyncio
async def test_air_gap_with_local_openai(
    db_session: AsyncSession,
    kek_provider: StaticKekProvider,
) -> None:
    """Verify local openai endpoints are allowed under air gap mode, while cloud is rejected."""
    ws_id, _ = await bootstrap_workspace_admin(db_session)
    service = AIProviderConfigService(db_session, kek_provider)

    # 1. Local OpenAI endpoint with private LAN base_url works under air-gap
    local_cfg = await service.create_config(
        workspace_id=ws_id,
        provider_kind="openai",
        display_name="Local vLLM Server",
        model_allowlist=["llama-3-70b"],
        base_url="http://192.168.1.50:8000/v1",
        air_gap_mode=True,
    )
    assert local_cfg.base_url == "http://192.168.1.50:8000/v1"

    # 2. Cloud OpenAI endpoint without local base_url fails under air-gap
    with pytest.raises(AirGapViolation, match="outbound cloud egress"):
        await service.create_config(
            workspace_id=ws_id,
            provider_kind="openai",
            display_name="Cloud OpenAI",
            model_allowlist=["gpt-4o"],
            base_url="https://api.openai.com/v1",
            air_gap_mode=True,
        )


@pytest.mark.asyncio
async def test_probe_provider_ollama(
    db_session: AsyncSession,
    kek_provider: StaticKekProvider,
) -> None:
    """Verify probe_provider for ollama returns models on 200 and handles non-200."""
    await bootstrap_workspace_admin(db_session)
    service = AIProviderConfigService(db_session, kek_provider)

    # 1. Successful probe
    mock_resp = mock.MagicMock(spec=httpx.Response)
    mock_resp.status_code = 200
    mock_resp.json.return_value = {"models": [{"name": "llama3:8b"}, {"name": "mistral:latest"}]}

    with (
        mock.patch.object(httpx.AsyncClient, "get", new_callable=mock.AsyncMock) as mock_get,
        mock.patch.object(httpx.AsyncClient, "post", new_callable=mock.AsyncMock) as mock_post,
    ):
        mock_get.return_value = mock_resp
        mock_post.return_value = _fake_httpx_resp(404)
        res = await service.probe_provider(
            provider_kind="ollama",
            base_url="http://127.0.0.1:11434",
        )
        assert res["ok"] is True
        assert res["models"] == ["llama3:8b", "mistral:latest"]
        assert res["model_count"] == 2
        assert res["error_code"] is None
        assert mock_get.call_args[0][0] == "http://127.0.0.1:11434/api/tags"

    # 2. HTTP error response
    mock_err_resp = mock.MagicMock(spec=httpx.Response)
    mock_err_resp.status_code = 503
    mock_err_resp.text = "Service Unavailable"

    with mock.patch.object(httpx.AsyncClient, "get", new_callable=mock.AsyncMock) as mock_get:
        mock_get.return_value = mock_err_resp
        res = await service.probe_provider(
            provider_kind="ollama",
            base_url="http://127.0.0.1:11434",
        )
        assert res["ok"] is False
        assert res["error_code"] == "HTTP_503"
        assert "Service Unavailable" in res["message"]


@pytest.mark.asyncio
async def test_probe_provider_gemini_and_headers(
    db_session: AsyncSession,
    kek_provider: StaticKekProvider,
) -> None:
    """Verify probe_provider sends x-goog-api-key header and strips prefix."""
    await bootstrap_workspace_admin(db_session)
    service = AIProviderConfigService(db_session, kek_provider)

    # 1. Successful probe with x-goog-api-key header
    mock_resp = mock.MagicMock(spec=httpx.Response)
    mock_resp.status_code = 200
    mock_resp.json.return_value = {
        "models": [{"name": "models/gemini-1.5-pro"}, {"name": "models/gemini-1.5-flash"}]
    }

    with (
        mock.patch(
            "kanban.ai_config.service.resolve_and_pin",
            new_callable=mock.AsyncMock,
            return_value=ipaddress.ip_address("93.184.216.34"),
        ),
        mock.patch.object(httpx.AsyncClient, "get", new_callable=mock.AsyncMock) as mock_get,
    ):
        mock_get.return_value = mock_resp
        res = await service.probe_provider(
            provider_kind="gemini",
            api_key="secret-gemini-key",
        )
        assert res["ok"] is True
        assert res["models"] == ["gemini-1.5-pro", "gemini-1.5-flash"]
        assert res["model_count"] == 2

        # Verify x-goog-api-key header was used, not ?key= URL query
        called_url = mock_get.call_args[0][0]
        assert "?key=" not in called_url
        headers = mock_get.call_args[1].get("headers", {})
        assert headers.get("x-goog-api-key") == "secret-gemini-key"

    # 2. Upstream auth failure
    mock_auth_fail = mock.MagicMock(spec=httpx.Response)
    mock_auth_fail.status_code = 401
    mock_auth_fail.text = "API key not valid"

    with (
        mock.patch(
            "kanban.ai_config.service.resolve_and_pin",
            new_callable=mock.AsyncMock,
            return_value=ipaddress.ip_address("93.184.216.34"),
        ),
        mock.patch.object(httpx.AsyncClient, "get", new_callable=mock.AsyncMock) as mock_get,
    ):
        mock_get.return_value = mock_auth_fail
        res = await service.probe_provider(
            provider_kind="gemini",
            api_key="invalid-key",
        )
        assert res["ok"] is False
        assert res["error_code"] == "UPSTREAM_AUTH_FAILED"


@pytest.mark.asyncio
async def test_probe_provider_openai_and_network_errors(  # noqa: PLR0915
    db_session: AsyncSession,
    kek_provider: StaticKekProvider,
) -> None:
    """Verify probe_provider for openai handles fallback, connection errors, and timeouts."""
    await bootstrap_workspace_admin(db_session)
    service = AIProviderConfigService(db_session, kek_provider)

    # 1. OpenAI 404 fallback from /v1/models to /models
    resp_404 = mock.MagicMock(spec=httpx.Response)
    resp_404.status_code = 404
    resp_200 = mock.MagicMock(spec=httpx.Response)
    resp_200.status_code = 200
    resp_200.json.return_value = {"data": [{"id": "gpt-4o"}, {"id": "gpt-4o-mini"}]}

    with mock.patch.object(httpx.AsyncClient, "get", new_callable=mock.AsyncMock) as mock_get:
        mock_get.side_effect = [resp_404, resp_200]
        res = await service.probe_provider(
            provider_kind="openai",
            base_url="http://127.0.0.1:8000",
            api_key="test-key",
        )
        assert res["ok"] is True
        assert res["models"] == ["gpt-4o", "gpt-4o-mini"]
        assert mock_get.call_count == 2

    # 2. Connection refused error
    with mock.patch.object(httpx.AsyncClient, "get", new_callable=mock.AsyncMock) as mock_get:
        mock_get.side_effect = httpx.ConnectError("Connection refused")
        res = await service.probe_provider(
            provider_kind="openai",
            base_url="http://127.0.0.1:8000/v1",
        )
        assert res["ok"] is False
        assert res["error_code"] == "CONNECTION_REFUSED"

    # 3. Upstream timeout error
    with mock.patch.object(httpx.AsyncClient, "get", new_callable=mock.AsyncMock) as mock_get:
        mock_get.side_effect = httpx.TimeoutException("Timed out")
        res = await service.probe_provider(
            provider_kind="openai",
            base_url="http://127.0.0.1:8000/v1",
        )
        assert res["ok"] is False
        assert res["error_code"] == "UPSTREAM_TIMEOUT"

    # 4. Air gap rejection during probe
    res_air_gap = await service.probe_provider(
        provider_kind="openai",
        base_url="https://api.openai.com/v1",
        air_gap_mode=True,
    )
    assert res_air_gap["ok"] is False
    assert res_air_gap["error_code"] == "AIR_GAP_EGRESS_DENIED"

    # 5. Invalid base URL during probe
    res_bad_url = await service.probe_provider(
        provider_kind="openai",
        base_url="ftp://127.0.0.1",
    )
    assert res_bad_url["ok"] is False
    assert res_bad_url["error_code"] == "INVALID_BASE_URL"

    # 6. EgressDeniedError during probe
    with mock.patch(
        "kanban.ai_config.service.resolve_and_pin", new_callable=mock.AsyncMock
    ) as mock_pin:
        mock_pin.side_effect = EgressDeniedError("SSRF denied", code="METADATA_DENIED")
        res_egress = await service.probe_provider(
            provider_kind="ollama",
            base_url="http://127.0.0.1:11434",
        )
        assert res_egress["ok"] is False
        assert res_egress["error_code"] == "METADATA_DENIED"

    # 7. Generic unexpected Exception during probe
    with mock.patch.object(httpx.AsyncClient, "get", new_callable=mock.AsyncMock) as mock_get:
        mock_get.side_effect = RuntimeError("Fatal hardware failure")
        res_err = await service.probe_provider(
            provider_kind="openai",
            base_url="http://127.0.0.1:8000/v1",
        )
        assert res_err["ok"] is False
        assert res_err["error_code"] == "PROBE_ERROR"

    # 8. Gemini HTTP 500 error
    resp_500 = mock.MagicMock(spec=httpx.Response)
    resp_500.status_code = 500
    resp_500.text = "Internal error"
    with (
        mock.patch(
            "kanban.ai_config.service.resolve_and_pin",
            new_callable=mock.AsyncMock,
            return_value=ipaddress.ip_address("93.184.216.34"),
        ),
        mock.patch.object(httpx.AsyncClient, "get", new_callable=mock.AsyncMock) as mock_get,
    ):
        mock_get.return_value = resp_500
        res_g500 = await service.probe_provider(
            provider_kind="gemini",
            api_key="valid-key",
        )
        assert res_g500["ok"] is False
        assert res_g500["error_code"] == "HTTP_500"

    # 9. OpenAI HTTP 500 error
    with (
        mock.patch(
            "kanban.ai_config.service.resolve_and_pin",
            new_callable=mock.AsyncMock,
            return_value=ipaddress.ip_address("127.0.0.1"),
        ),
        mock.patch.object(httpx.AsyncClient, "get", new_callable=mock.AsyncMock) as mock_get,
    ):
        mock_get.return_value = resp_500
        res_o500 = await service.probe_provider(
            provider_kind="openai",
            base_url="http://127.0.0.1:8000/v1",
        )
        assert res_o500["ok"] is False
        assert res_o500["error_code"] == "HTTP_500"

    # 7. Empty host rejected
    with pytest.raises(AIConfigValidationError, match="valid host"):
        validate_base_url("http://:8080")


@pytest.mark.asyncio
async def test_budget_additional_branches(
    db_session: AsyncSession,
    kek_provider: StaticKekProvider,
) -> None:
    """Verify set_budget and get_budgets validation branches and monthly period."""
    ws_id, _ = await bootstrap_workspace_admin(db_session)
    service = AIProviderConfigService(db_session, kek_provider)
    proj_id = await create_project(db_session, ws_id, identifier="BPRJ")

    cfg = await service.create_config(
        workspace_id=ws_id,
        provider_kind="ollama",
        display_name="Budget Ollama",
        model_allowlist=["llama3"],
    )

    # 1. Invalid period_kind
    with pytest.raises(AIConfigValidationError, match="period_kind must be 'daily' or 'monthly'"):
        await service.set_budget(ws_id, cfg.id, period_kind="yearly", token_cap=1000)

    # 2. Negative token_cap
    with pytest.raises(AIConfigValidationError, match="token_cap must be between 0"):
        await service.set_budget(ws_id, cfg.id, period_kind="daily", token_cap=-1)

    # 3. Monthly budget creation and update
    monthly_b = await service.set_budget(
        ws_id, cfg.id, period_kind="monthly", token_cap=50000, project_id=proj_id
    )
    assert monthly_b.period_kind == "monthly"
    assert monthly_b.token_cap == 50000
    assert monthly_b.project_id == proj_id

    # Update existing monthly budget
    monthly_updated = await service.set_budget(
        ws_id, cfg.id, period_kind="monthly", token_cap=60000, project_id=proj_id
    )
    assert monthly_updated.token_cap == 60000

    # 4. get_budgets with project_id
    budgets = await service.get_budgets(cfg.id, project_id=proj_id)
    assert len(budgets) == 1
    assert budgets[0].project_id == proj_id


@pytest.mark.asyncio
async def test_probe_provider_zero_rebinding_and_ssrf_rejection(
    db_session: AsyncSession,
    kek_provider: StaticKekProvider,
) -> None:
    """Explicitly verify TOCTOU zero-rebinding target pinning and SSRF rejection."""
    await bootstrap_workspace_admin(db_session)
    service = AIProviderConfigService(db_session, kek_provider)

    # (i) probe_provider() connects to literal pinned_ip URL with Host header + sni_hostname
    mock_resp = mock.MagicMock(spec=httpx.Response)
    mock_resp.status_code = 200
    mock_resp.json.return_value = {"data": [{"id": "model-1"}]}

    async def mock_custom_resolver(host: str, _port: int) -> list[str]:
        if host == "ai.example.internal":
            return ["10.0.5.10"]
        if host == "secure-llm.example.com":
            return ["93.184.216.34"]
        return ["127.0.0.1"]

    # Test HTTPS: connects to pinned_ip URL with Host and sni_hostname
    with mock.patch.object(httpx.AsyncClient, "get", new_callable=mock.AsyncMock) as mock_get:
        mock_get.return_value = mock_resp
        res = await service.probe_provider(
            provider_kind="openai",
            base_url="https://secure-llm.example.com:8443/v1",
            api_key="sk-test",
            resolver=mock_custom_resolver,
        )
        assert res["ok"] is True
        assert res["models"] == ["model-1"]
        called_url = mock_get.call_args[0][0]
        # Literal pinned IP is in URL, NOT raw hostname!
        assert called_url == "https://93.184.216.34:8443/v1/models"
        headers = mock_get.call_args[1].get("headers", {})
        assert headers.get("Host") == "secure-llm.example.com:8443"
        extensions = mock_get.call_args[1].get("extensions", {})
        assert extensions.get("sni_hostname") == "secure-llm.example.com"

    # Test HTTP private LAN: connects to pinned_ip URL with Host, no sni_hostname
    mock_ollama_resp = mock.MagicMock(spec=httpx.Response)
    mock_ollama_resp.status_code = 200
    mock_ollama_resp.json.return_value = {"models": [{"name": "qwen2.5-coder:7b"}]}

    with (
        mock.patch.object(httpx.AsyncClient, "get", new_callable=mock.AsyncMock) as mock_get,
        mock.patch.object(httpx.AsyncClient, "post", new_callable=mock.AsyncMock) as mock_post,
    ):
        mock_get.return_value = mock_ollama_resp
        mock_post.return_value = _fake_httpx_resp(404)
        res = await service.probe_provider(
            provider_kind="ollama",
            base_url="http://ai.example.internal:11434",
            resolver=mock_custom_resolver,
        )
        assert res["ok"] is True
        assert res["models"] == ["qwen2.5-coder:7b"]
        called_url = mock_get.call_args[0][0]
        assert called_url == "http://10.0.5.10:11434/api/tags"
        headers = mock_get.call_args[1].get("headers", {})
        assert headers.get("Host") == "ai.example.internal:11434"
        extensions = mock_get.call_args[1].get("extensions", {})
        assert "sni_hostname" not in extensions

    # (ii) http://evil.local:11434 resolving via DNS to 93.184.216.34 (public IP) is rejected
    # before any HTTP socket opens!
    async def mock_evil_resolver(host: str, _port: int) -> list[str]:
        if host == "evil.local":
            return ["93.184.216.34"]
        return ["127.0.0.1"]

    with mock.patch.object(httpx.AsyncClient, "get", new_callable=mock.AsyncMock) as mock_get:
        res_evil = await service.probe_provider(
            provider_kind="ollama",
            base_url="http://evil.local:11434",
            resolver=mock_evil_resolver,
        )
        assert res_evil["ok"] is False
        assert res_evil["error_code"] in ("OLLAMA_CIDR_DENIED", "SSRF_BLOCKED")
        assert "outside allowed CIDRs" in res_evil["message"] or "public IP" in res_evil["message"]
        # Indisputable proof: ZERO HTTP requests initiated!
        mock_get.assert_not_called()

    # (iii) Additional assertion: SSRFBlockedError triggered if pinned IP is non-private on http://
    with (
        mock.patch(
            "kanban.ai_config.service.resolve_and_pin",
            new_callable=mock.AsyncMock,
            return_value=ipaddress.ip_address("93.184.216.34"),
        ),
        mock.patch.object(httpx.AsyncClient, "get", new_callable=mock.AsyncMock) as mock_get,
    ):
        res_public_http = await service.probe_provider(
            provider_kind="ollama",
            base_url="http://custom.lan:11434",
        )
        assert res_public_http["ok"] is False
        assert res_public_http["error_code"] == "SSRF_BLOCKED"
        mock_get.assert_not_called()


@pytest.mark.asyncio
async def test_probe_provider_gemini_aq_key_fallback(
    db_session: AsyncSession,
    kek_provider: StaticKekProvider,
) -> None:
    """Verify AQ.* Gemini keys fall back to Vertex Express on 400/401/403."""
    await bootstrap_workspace_admin(db_session)
    service = AIProviderConfigService(db_session, kek_provider)

    mock_get_resp = mock.MagicMock(spec=httpx.Response)
    mock_get_resp.status_code = 400
    mock_get_resp.text = "API key not valid for generativelanguage"

    mock_post_resp = mock.MagicMock(spec=httpx.Response)
    mock_post_resp.status_code = 200
    mock_post_resp.json.return_value = {"totalTokens": 1}

    with (
        mock.patch(
            "kanban.ai_config.service.resolve_and_pin",
            new_callable=mock.AsyncMock,
            return_value=ipaddress.ip_address("93.184.216.34"),
        ),
        mock.patch.object(httpx.AsyncClient, "get", new_callable=mock.AsyncMock) as mock_get,
        mock.patch.object(httpx.AsyncClient, "post", new_callable=mock.AsyncMock) as mock_post,
    ):
        mock_get.return_value = mock_get_resp
        mock_post.return_value = mock_post_resp

        res = await service.probe_provider(
            provider_kind="gemini",
            api_key="AQ.mockgeminikey1234567890",
        )

        assert res["ok"] is True
        assert res["models"] == ["gemini-2.5-flash-lite", "gemini-2.5-flash", "gemini-2.5-pro"]
        assert "Vertex Express" in res["message"]
        mock_post.assert_called_once()
        headers = mock_post.call_args[1].get("headers", {})
        assert headers.get("Host") == "aiplatform.googleapis.com"
        assert headers.get("x-goog-api-key") == "AQ.mockgeminikey1234567890"
        # Zero query-string secret leak
        call_kwargs = mock_post.call_args[1]
        assert "params" not in call_kwargs or call_kwargs.get("params") is None
        # SSRF sni_hostname extension pinned
        sni = call_kwargs.get("extensions", {}).get("sni_hostname")
        assert sni == "aiplatform.googleapis.com"


@pytest.mark.asyncio
async def test_probe_provider_exception_scrubs_secrets(
    db_session: AsyncSession,
    kek_provider: StaticKekProvider,
) -> None:
    """Verify probe_provider scrubs API keys from exception messages."""
    await bootstrap_workspace_admin(db_session)
    service = AIProviderConfigService(db_session, kek_provider)

    with (
        mock.patch(
            "kanban.ai_config.service.resolve_and_pin",
            new_callable=mock.AsyncMock,
            return_value=ipaddress.ip_address("93.184.216.34"),
        ),
        mock.patch.object(httpx.AsyncClient, "get", new_callable=mock.AsyncMock) as mock_get,
    ):
        mock_get.side_effect = RuntimeError(
            "HTTP failure on https://generativelanguage.googleapis.com?key=AQ.leakedSecretKey9876543210"
        )
        res = await service.probe_provider(
            provider_kind="gemini",
            api_key="AQ.leakedSecretKey9876543210",
        )
        assert res["ok"] is False
        assert res["error_code"] == "PROBE_ERROR"
        assert "AQ.leakedSecretKey9876543210" not in res["message"]
        assert "[REDACTED:API_KEY]" in res["message"]


@pytest.mark.asyncio
async def test_service_coverage_branches(
    db_session: AsyncSession,
    kek_provider: StaticKekProvider,
) -> None:
    """Cover clear_api_key, missing unwrap, cap validation, and probe branches."""
    ws_id, _ = await bootstrap_workspace_admin(db_session)
    service = AIProviderConfigService(db_session, kek_provider)

    # 1. create config then clear_api_key
    cfg = await service.create_config(
        workspace_id=ws_id,
        provider_kind="openai",
        display_name="OpenAI Clear Test",
        model_allowlist=["gpt-4o"],
        api_key=bytearray(b"initial-key-material"),
    )
    assert cfg.wrapped_api_key is not None

    cleared = await service.update_config(cfg.id, clear_api_key=True)
    assert cleared.wrapped_api_key is None
    assert cleared.api_key_nonce is None
    assert cleared.wrapped_dek is None
    assert cleared.dek_kid is None

    # 2. unwrap_api_key with missing config_id
    missing_id = uuid.uuid4()
    with pytest.raises(AIConfigNotFoundError):
        await service.unwrap_api_key(missing_id)

    # 3. set_budget cap less than used + reserved
    await service.set_budget(
        workspace_id=ws_id,
        provider_config_id=cfg.id,
        period_kind="monthly",
        token_cap=1000,
    )
    # simulate usage by updating db row (400 used + 200 reserved = 600 <= 1000)
    update_sql = (
        "UPDATE ai_token_ledgers SET tokens_used = 400, tokens_reserved = 200 "
        "WHERE workspace_id = :ws"
    )
    await db_session.execute(text(update_sql), {"ws": ws_id})
    with pytest.raises(AIConfigValidationError):
        await service.set_budget(
            workspace_id=ws_id,
            provider_config_id=cfg.id,
            period_kind="monthly",
            token_cap=500,  # 500 < 400 + 200 = 600
        )

    # 4. probe_provider with nonexistent config_id handles AIConfigNotFoundError gracefully
    with (
        mock.patch(
            "kanban.ai_config.service.resolve_and_pin",
            new_callable=mock.AsyncMock,
            return_value=ipaddress.ip_address("93.184.216.34"),
        ),
        mock.patch.object(httpx.AsyncClient, "get", new_callable=mock.AsyncMock) as mock_get,
    ):
        mock_resp = mock.MagicMock(spec=httpx.Response)
        mock_resp.status_code = 500
        mock_resp.text = "Internal Server Error"
        mock_get.return_value = mock_resp

        res_gemini_500 = await service.probe_provider(
            provider_kind="gemini",
            config_id=missing_id,
        )
        assert res_gemini_500["ok"] is False
        assert res_gemini_500["error_code"] == "HTTP_500"

        res_openai_500 = await service.probe_provider(
            provider_kind="openai",
            api_key="sk-test",
        )
        assert res_openai_500["ok"] is False
        assert res_openai_500["error_code"] == "HTTP_500"


@pytest.mark.asyncio
async def test_probe_provider_strict_timeout_cutoff(
    db_session: AsyncSession,
    kek_provider: StaticKekProvider,
) -> None:
    """Verify probe_provider enforces timeout_ms cutoff via httpx and asyncio.timeout."""
    await bootstrap_workspace_admin(db_session)
    service = AIProviderConfigService(db_session, kek_provider)

    with (
        mock.patch(
            "kanban.ai_config.service.resolve_and_pin",
            new_callable=mock.AsyncMock,
            return_value=ipaddress.ip_address("127.0.0.1"),
        ),
        mock.patch.object(httpx.AsyncClient, "get", new_callable=mock.AsyncMock) as mock_get,
    ):
        mock_get.side_effect = httpx.TimeoutException("Read timed out")
        res = await service.probe_provider(
            provider_kind="ollama",
            base_url="http://127.0.0.1:11434",
            timeout_ms=100,
        )
        assert res["ok"] is False
        assert res["error_code"] == "UPSTREAM_TIMEOUT"
        assert res["latency_ms"] == 100.0


def _fake_httpx_resp(
    status_code: int,
    *,
    json_data: object | None = None,
    text: str = "",
    headers: dict[str, str] | None = None,
) -> mock.MagicMock:
    resp = mock.MagicMock(spec=httpx.Response)
    resp.status_code = status_code
    resp.headers = headers or {"content-type": "application/json"}
    resp.text = text
    if json_data is not None:
        resp.json.return_value = json_data
    else:
        resp.json.side_effect = ValueError("not json")
    return resp


@pytest.mark.asyncio
async def test_probe_provider_openwebui_url_variants_html_fallback_and_excluded_models(
    db_session: AsyncSession,
    kek_provider: StaticKekProvider,
) -> None:
    """Verify OpenWebUI 3 base URL shapes, HTML 200 fallback, and excluded_models filtering."""
    await bootstrap_workspace_admin(db_session)
    service = AIProviderConfigService(db_session, kek_provider)

    ow_models_payload = {
        "data": [
            {
                "id": "qwen3:30b",
                "owned_by": "ollama",
                "ollama": {"model_info": {"qwen3.context_length": 262144}},
                "info": {"meta": {"capabilities": {"tools": True}}, "params": {"num_ctx": 65536}},
            },
            {
                "id": "nomic-embed-text:latest",
                "owned_by": "ollama",
                "ollama": {"model_info": {"bert.context_length": 8192}},
            },
            {
                "id": "small-4k:latest",
                "owned_by": "ollama",
                "ollama": {"model_info": {"llama.context_length": 4096}},
                "info": {"meta": {"capabilities": {"tools": True}}},
            },
            {
                "id": "no-tools-coder:latest",
                "owned_by": "ollama",
                "ollama": {"model_info": {"llama.context_length": 32768}},
                "info": {"meta": {"capabilities": {"tools": False}}},
            },
        ]
    }

    async def fake_get(url: str, **_kwargs: object) -> mock.MagicMock:
        if url == "http://127.0.0.1:3000/api/models":
            return _fake_httpx_resp(
                200,
                text="<html>Open WebUI</html>",
                headers={"content-type": "text/html"},
            )
        if url == "http://127.0.0.1:3000/api/v1/models":
            return _fake_httpx_resp(200, json_data=ow_models_payload)
        if url == "http://127.0.0.1:3000/ollama/api/ps":
            return _fake_httpx_resp(
                200,
                json_data={
                    "models": [
                        {
                            "name": "qwen3:30b",
                            "context_length": 65536,
                            "size": 100,
                            "size_vram": 100,
                        }
                    ]
                },
            )
        if url == "http://127.0.0.1:3000/models":
            return _fake_httpx_resp(404, text="not found")
        return _fake_httpx_resp(404, text="not found")

    async def fake_post(url: str, **_kwargs: object) -> mock.MagicMock:
        if url == "http://127.0.0.1:3000/ollama/api/show":
            return _fake_httpx_resp(200, json_data={"capabilities": ["completion", "tools"]})
        return _fake_httpx_resp(404)

    for variant in (
        "http://127.0.0.1:3000",
        "http://127.0.0.1:3000/api",
        "http://127.0.0.1:3000/api/v1",
    ):
        with (
            mock.patch(
                "kanban.ai_config.service.resolve_and_pin",
                new_callable=mock.AsyncMock,
                return_value=ipaddress.ip_address("127.0.0.1"),
            ),
            mock.patch.object(httpx.AsyncClient, "get", side_effect=fake_get),
            mock.patch.object(httpx.AsyncClient, "post", side_effect=fake_post),
        ):
            res = await service.probe_provider(
                provider_kind="openai",
                base_url=variant,
                api_key="sk-ow",
            )
        assert res["ok"] is True
        assert res["models"] == ["qwen3:30b"]
        assert res["backend_flavor"] == "openwebui_ollama"
        assert res["server_max_ctx_tokens"] == 65_536
        excluded_map = {item["id"]: item["reason_code"] for item in res["excluded_models"]}
        assert excluded_map["nomic-embed-text:latest"] == "EMBEDDING_MODEL"
        assert excluded_map["small-4k:latest"] == "CONTEXT_BELOW_MIN_16K"
        assert excluded_map["no-tools-coder:latest"] == "NO_TOOL_SUPPORT"
        assert res["model_capabilities"]["qwen3:30b"]["effective_ctx_tokens"] == 65_536


@pytest.mark.asyncio
async def test_probe_provider_vllm_llamacpp_and_gemini_metadata(
    db_session: AsyncSession,
    kek_provider: StaticKekProvider,
) -> None:
    """Verify probe_provider extracts vLLM, llama.cpp /props, LiteLLM, and Gemini token ceilings."""
    await bootstrap_workspace_admin(db_session)
    service = AIProviderConfigService(db_session, kek_provider)

    # 1. llama.cpp /v1/models + /props n_ctx
    async def llamacpp_get(url: str, **_kwargs: object) -> mock.MagicMock:
        if url == "http://127.0.0.1:8080/v1/models":
            return _fake_httpx_resp(
                200,
                json_data={"data": [{"id": "qwen2.5.gguf", "meta": {"n_ctx_train": 131072}}]},
            )
        if url == "http://127.0.0.1:8080/props":
            return _fake_httpx_resp(
                200, json_data={"default_generation_settings": {"n_ctx": 32768}}
            )
        return _fake_httpx_resp(404)

    with (
        mock.patch(
            "kanban.ai_config.service.resolve_and_pin",
            new_callable=mock.AsyncMock,
            return_value=ipaddress.ip_address("127.0.0.1"),
        ),
        mock.patch.object(httpx.AsyncClient, "get", side_effect=llamacpp_get),
    ):
        llama_res = await service.probe_provider(
            provider_kind="openai",
            base_url="http://127.0.0.1:8080/v1",
        )
    assert llama_res["ok"] is True
    assert llama_res["backend_flavor"] == "llamacpp"
    assert llama_res["server_max_ctx_tokens"] == 32_768

    # 2. Gemini inputTokenLimit / outputTokenLimit + embedding exclusion
    async def gemini_get(_url: str, **_kwargs: object) -> mock.MagicMock:
        return _fake_httpx_resp(
            200,
            json_data={
                "models": [
                    {
                        "name": "models/gemini-2.5-pro",
                        "inputTokenLimit": 1_048_576,
                        "outputTokenLimit": 65_536,
                        "supportedGenerationMethods": ["generateContent"],
                    },
                    {
                        "name": "models/gemini-low-out",
                        "inputTokenLimit": 32_768,
                        "outputTokenLimit": 1_024,
                        "supportedGenerationMethods": ["generateContent"],
                    },
                    {
                        "name": "models/text-embedding-004",
                        "inputTokenLimit": 2_048,
                        "outputTokenLimit": 0,
                        "supportedGenerationMethods": ["embedContent"],
                    },
                ]
            },
        )

    with (
        mock.patch(
            "kanban.ai_config.service.resolve_and_pin",
            new_callable=mock.AsyncMock,
            return_value=ipaddress.ip_address("93.184.216.34"),
        ),
        mock.patch.object(httpx.AsyncClient, "get", side_effect=gemini_get),
    ):
        gem_res = await service.probe_provider(provider_kind="gemini", api_key="gem-key")
    assert gem_res["ok"] is True
    assert gem_res["models"] == ["gemini-2.5-pro"]
    assert gem_res["server_max_ctx_tokens"] == 1_048_576
    excluded_gem = {item["id"]: item["reason_code"] for item in gem_res["excluded_models"]}
    assert excluded_gem["gemini-low-out"] == "OUTPUT_BELOW_MIN_4K"
    assert excluded_gem["text-embedding-004"] == "EMBEDDING_MODEL"


def test_model_capabilities_parsers_and_edge_cases() -> None:
    """Cover Modelfile, /api/ps, LM Studio, LiteLLM, Gemini, and JSON dict edge cases."""
    assert get_task_requirements("unknown_task").task_kind == "agent_gate"
    assert parse_modelfile_num_ctx("num_ctx true", None) is None
    assert parse_modelfile_num_ctx("num_ctx abc", None) is None
    assert parse_modelfile_num_ctx("temperature 0.2\nnum_ctx 32768", None) == 32_768
    assert parse_modelfile_num_ctx(None, "FROM qwen3\nPARAMETER num_ctx 65536\n") == 65_536

    assert parse_ollama_ps_metadata("bad", "m") == (None, False)
    assert parse_ollama_ps_metadata({"models": "bad"}, "m") == (None, False)
    assert parse_ollama_ps_metadata(
        {"models": ["skip", {"name": ""}, {"name": "qwen3:latest", "context": 32768}]},
        "qwen3",
    ) == (32_768, False)

    assert parse_ollama_show_metadata(
        {"capabilities": {"tools": True, "embedding": False}}, model_name="custom"
    )[2:] == (True, False)
    assert compute_ollama_effective_ctx(
        pinned_num_ctx=131_072,
        user_cap=None,
        slot_ctx=None,
        cpu_spill=False,
        modelfile_num_ctx=None,
        native_max_ctx=None,
        oom_ceiling=65_536,
    ) == (65_536, True, "oom_stepdown")
    assert compute_ollama_effective_ctx(
        pinned_num_ctx=None,
        user_cap=None,
        slot_ctx=None,
        cpu_spill=False,
        modelfile_num_ctx=32_768,
        native_max_ctx=262_144,
    ) == (32_768, False, "modelfile_num_ctx")
    assert compute_ollama_effective_ctx(
        pinned_num_ctx=None,
        user_cap=None,
        slot_ctx=None,
        cpu_spill=False,
        modelfile_num_ctx=None,
        native_max_ctx=32_768,
    ) == (32_768, True, "native_max_ctx")

    assert parse_openai_model_entry("invalid", model_id="m").model_id == "m"
    lms = parse_openai_model_entry(
        {
            "id": "qwen-lms",
            "type": "llm",
            "loaded_context_length": 32_768,
            "max_context_length": 131_072,
            "tool_use": True,
        }
    )
    assert lms.backend_flavor == "lmstudio"
    assert lms.slot_ctx_tokens == 32_768
    assert lms.supports_tools is True
    assert (
        parse_openai_model_entry(
            {"id": "emb-lms", "type": "embeddings", "max_context_length": 8192}
        ).is_embedding
        is True
    )
    litellm = parse_openai_model_entry(
        {
            "id": "claude-sonnet",
            "max_input_tokens": 200_000,
            "model_info": {"max_output_tokens": 16_384, "supports_function_calling": True},
        }
    )
    assert litellm.backend_flavor == "litellm"
    assert litellm.supports_tools is True

    gem_obj = SimpleNamespace(
        name="models/gemini-2.5-flash",
        input_token_limit=1_048_576,
        output_token_limit=65_536,
        supported_generation_methods=["generateContent"],
    )
    assert parse_gemini_model_entry(gem_obj).native_max_ctx_tokens == 1_048_576

    assert next_oom_stepdown_ctx(16_384, min_exclusive=16_384) is None
    bad_resp = mock.MagicMock(spec=httpx.Response)
    bad_resp.headers = {"content-type": "text/html"}
    assert try_parse_json_dict(bad_resp) is None
    bad_json_resp = mock.MagicMock(spec=httpx.Response)
    bad_json_resp.headers = {"content-type": "application/json"}
    bad_json_resp.json.side_effect = ValueError("bad json")
    assert try_parse_json_dict(bad_json_resp) is None
    list_resp = mock.MagicMock(spec=httpx.Response)
    list_resp.headers = {"content-type": "application/json"}
    list_resp.json.return_value = [1, 2, 3]
    assert try_parse_json_dict(list_resp) is None


@pytest.mark.asyncio
async def test_probe_provider_ollama_show_capabilities_and_errors(
    db_session: AsyncSession,
    kek_provider: StaticKekProvider,
) -> None:
    """Verify Ollama /api/show extracts vision/thinking and tolerates errors."""
    await bootstrap_workspace_admin(db_session)
    service = AIProviderConfigService(db_session, kek_provider)

    async def ollama_get(url: str, **_kwargs: object) -> mock.MagicMock:
        if url.endswith("/api/tags"):
            return _fake_httpx_resp(
                200,
                json_data={
                    "models": [
                        {"name": "gemma4:31b"},
                        {"name": "qwen-err:latest"},
                        {"name": "nomic-embed-text:latest"},
                    ]
                },
            )
        if url.endswith("/api/ps"):
            return _fake_httpx_resp(
                200,
                json_data={"models": [{"name": "gemma4:31b", "context_length": 65_536}]},
            )
        return _fake_httpx_resp(404)

    async def ollama_post(
        _url: str, json: dict[str, object] | None = None, **_kwargs: object
    ) -> mock.MagicMock:
        name = (json or {}).get("model")
        if name == "gemma4:31b":
            return _fake_httpx_resp(
                200,
                json_data={
                    "model_info": {"gemma4.context_length": 131_072},
                    "capabilities": ["completion", "vision", "tools", "thinking"],
                },
            )
        err_msg = "show failed"
        raise httpx.ConnectError(err_msg)

    with (
        mock.patch(
            "kanban.ai_config.service.resolve_and_pin",
            new_callable=mock.AsyncMock,
            return_value=ipaddress.ip_address("127.0.0.1"),
        ),
        mock.patch.object(httpx.AsyncClient, "get", side_effect=ollama_get),
        mock.patch.object(httpx.AsyncClient, "post", side_effect=ollama_post),
    ):
        oll_res = await service.probe_provider(
            provider_kind="ollama", base_url="http://127.0.0.1:11434"
        )
    assert oll_res["ok"] is True
    assert "gemma4:31b" in oll_res["models"]
    assert oll_res["model_capabilities"]["gemma4:31b"]["supports_vision"] is True
    assert oll_res["model_capabilities"]["gemma4:31b"]["supports_thinking"] is True


@pytest.mark.asyncio
async def test_probe_provider_openwebui_show_capabilities_and_errors(
    db_session: AsyncSession,
    kek_provider: StaticKekProvider,
) -> None:
    """Verify OpenWebUI /ollama/api/show fallback populates vision/thinking safely."""
    await bootstrap_workspace_admin(db_session)
    service = AIProviderConfigService(db_session, kek_provider)

    async def owui_get(url: str, **_kwargs: object) -> mock.MagicMock:
        if url.endswith("/models"):
            return _fake_httpx_resp(
                200,
                json_data={
                    "data": [
                        {"id": "gemma4:31b", "owned_by": "ollama", "ollama": {"size": 1}},
                        {"id": "broken-show:7b", "owned_by": "ollama", "ollama": {"size": 1}},
                    ]
                },
            )
        if url.endswith("/ollama/api/ps"):
            err_msg = "ps boom"
            raise RuntimeError(err_msg)
        return _fake_httpx_resp(404)

    async def owui_post(
        _url: str, json: dict[str, object] | None = None, **_kwargs: object
    ) -> mock.MagicMock:
        if (json or {}).get("model") == "gemma4:31b":
            return _fake_httpx_resp(
                200,
                json_data={
                    "model_info": {"gemma4.context_length": 131_072},
                    "capabilities": ["completion", "vision", "tools", "thinking"],
                },
            )
        err_msg = "show boom"
        raise RuntimeError(err_msg)

    with (
        mock.patch(
            "kanban.ai_config.service.resolve_and_pin",
            new_callable=mock.AsyncMock,
            return_value=ipaddress.ip_address("127.0.0.1"),
        ),
        mock.patch.object(httpx.AsyncClient, "get", side_effect=owui_get),
        mock.patch.object(httpx.AsyncClient, "post", side_effect=owui_post),
    ):
        ow_res = await service.probe_provider(
            provider_kind="openai", base_url="http://127.0.0.1:3000/api"
        )
    assert ow_res["ok"] is True
    assert ow_res["model_capabilities"]["gemma4:31b"]["supports_vision"] is True
    assert ow_res["model_capabilities"]["gemma4:31b"]["supports_thinking"] is True


@pytest.mark.asyncio
async def test_probe_provider_openai_error_paths_and_daily_budget(
    db_session: AsyncSession,
    kek_provider: StaticKekProvider,
) -> None:
    """Cover OpenAI 401/non-JSON/llamacpp-/props failures and daily budget + missing KEK paths."""
    ws_id, _user = await bootstrap_workspace_admin(db_session)
    service = AIProviderConfigService(db_session, kek_provider)
    service_no_kek = AIProviderConfigService(db_session, None)

    with pytest.raises(RuntimeError, match="No KEK provider"):
        await service_no_kek.create_config(
            ws_id,
            provider_kind="openai",
            display_name="No KEK",
            base_url="https://api.openai.com/v1",
            model_allowlist=["gpt-4o"],
            api_key="sk-x",
        )

    async def get_401(_url: str, **_kwargs: object) -> mock.MagicMock:
        return _fake_httpx_resp(401, text="unauthorized")

    with (
        mock.patch(
            "kanban.ai_config.service.resolve_and_pin",
            new_callable=mock.AsyncMock,
            return_value=ipaddress.ip_address("93.184.216.34"),
        ),
        mock.patch.object(httpx.AsyncClient, "get", side_effect=get_401),
    ):
        r401 = await service.probe_provider(provider_kind="openai", api_key="bad")
    assert r401["error_code"] == "UPSTREAM_AUTH_FAILED"

    async def get_html(_url: str, **_kwargs: object) -> mock.MagicMock:
        return _fake_httpx_resp(
            200, text="<html>login</html>", headers={"content-type": "text/html"}
        )

    with (
        mock.patch(
            "kanban.ai_config.service.resolve_and_pin",
            new_callable=mock.AsyncMock,
            return_value=ipaddress.ip_address("93.184.216.34"),
        ),
        mock.patch.object(httpx.AsyncClient, "get", side_effect=get_html),
    ):
        r_html = await service.probe_provider(provider_kind="openai", api_key="k")
    assert r_html["error_code"] == "PROBE_ERROR"

    async def get_llama_err(url: str, **_kwargs: object) -> mock.MagicMock:
        if url.endswith("/models"):
            return _fake_httpx_resp(
                200, json_data={"data": [{"id": "m.gguf", "meta": {"n_ctx_train": 65536}}]}
            )
        err_msg = "props error"
        raise RuntimeError(err_msg)

    with (
        mock.patch(
            "kanban.ai_config.service.resolve_and_pin",
            new_callable=mock.AsyncMock,
            return_value=ipaddress.ip_address("127.0.0.1"),
        ),
        mock.patch.object(httpx.AsyncClient, "get", side_effect=get_llama_err),
    ):
        r_llama = await service.probe_provider(
            provider_kind="openai", base_url="http://127.0.0.1:8080/v1"
        )
    assert r_llama["ok"] is True

    cfg = await service.create_config(
        ws_id,
        provider_kind="openai",
        display_name="Daily Test",
        base_url="https://api.openai.com/v1",
        model_allowlist=["gpt-4o"],
        api_key="sk-daily-test",
    )
    ledger = await service.set_budget(ws_id, cfg.id, "daily", 10_000)
    assert ledger.period_kind == "daily"
    proj_ledgers = await service.get_budgets(cfg.id, project_id=uuid.uuid4())
    assert proj_ledgers == []


@pytest.mark.committed_db
@pytest.mark.asyncio
async def test_unwrap_and_probe_via_isolated_agent_runtime_pool(
    committed_db_session: AsyncSession,
    pg_worker_db: AsyncEngine,
    kek_provider: StaticKekProvider,
) -> None:
    """Verify dual-pool unwrap + probe_provider isolation, fail-closed guards, and zeroization."""
    import os  # noqa: PLC0415

    from sqlalchemy.ext.asyncio import create_async_engine  # noqa: PLC0415

    rt_engine = create_async_engine(
        build_dsn(
            database=pg_worker_db.url.database or "kanban_test",
            host=os.environ.get("KB_TEST_PGHOST", "/tmp/kb-pgsock"),
            user="kanban_agent_runtime",
        ),
        pool_size=2,
        max_overflow=2,
        pool_pre_ping=True,
    )
    agent_runtime_session_factory = RLSSessionFactory(rt_engine)
    try:
        ws_id, admin_id = await bootstrap_workspace_admin(committed_db_session)
        proj_id = await create_project(
            committed_db_session, ws_id, identifier="RTPOOL", created_by_id=admin_id
        )
        service = AIProviderConfigService(
            committed_db_session,
            kek_provider,
            secret_session_factory=agent_runtime_session_factory,
        )
        cfg = await service.create_config(
            workspace_id=ws_id,
            project_id=proj_id,
            provider_kind="openai",
            display_name="Isolated Pool OpenAI",
            base_url="https://api.openai.com/v1",
            model_allowlist=["gpt-4o"],
            api_key="provider-secret-value-kan922",
        )
        # Seed explicit active svc-agent-runtime principal + commit so runtime pool sees rows
        rt_pid = uuid.uuid4()
        await committed_db_session.execute(
            text(
                "INSERT INTO principals (id, workspace_id, principal_type, display_name, status) "
                "VALUES (:pid, :ws, 'SERVICE_PRINCIPAL', 'svc-agent-runtime', 'ACTIVE')"
            ),
            {"pid": rt_pid, "ws": ws_id},
        )
        await rebuild_era(committed_db_session, ws_id)
        await committed_db_session.commit()

        # 1. Fail closed when RLSContext is missing from both call & session.info
        committed_db_session.info.pop("rls_context", None)
        with pytest.raises(UnboundRLSSessionError, match="Caller RLSContext is required"):
            await service.unwrap_api_key(cfg.id)

        # 2. Fail closed on cross-workspace caller RLSContext
        wrong_ws_ctx = RLSContext(principal_id=admin_id, workspace_id=uuid.uuid4())
        with pytest.raises(RLSContextError, match="does not match AI provider config workspace"):
            await service.unwrap_api_key(cfg.id, rls_context=wrong_ws_ctx)

        # 3. Empty credential_projects narrows away project-scoped secret cleanly
        narrowed_ctx = RLSContext(
            principal_id=admin_id,
            workspace_id=ws_id,
            credential_projects=frozenset(),
            credential_capability_mask=0,
        )
        with pytest.raises(AIConfigNotFoundError, match="No secret or configuration found"):
            await service.unwrap_api_key(cfg.id, rls_context=narrowed_ctx)

        # 4. Authorized unwrap via kanban_app -> meta + kanban_agent_runtime -> READ ONLY RPC
        await committed_db_session.execute(text("SET LOCAL SESSION AUTHORIZATION kanban_app"))
        caller_ctx = RLSContext(
            principal_id=admin_id,
            workspace_id=ws_id,
            credential_workspaces=frozenset({ws_id}),
            credential_projects=frozenset({proj_id}),
            credential_capability_mask=0xFF,
        )
        await bind_rls_context(committed_db_session, caller_ctx)
        unwrapped = await service.unwrap_api_key(cfg.id)
        assert unwrapped == bytearray(b"provider-secret-value-kan922")

        # 5. probe_provider with preloaded_config + secret_session_factory closes DB before httpx
        async def ok_models(_url: str, **_kwargs: object) -> mock.MagicMock:
            return _fake_httpx_resp(200, json_data={"data": [{"id": "gpt-4o"}]})

        probe_svc = AIProviderConfigService(
            None,
            kek_provider,
            secret_session_factory=agent_runtime_session_factory,
        )
        with pytest.raises(UnboundRLSSessionError, match="active RLS database session"):
            await probe_svc.get_config(cfg.id)
        preloaded_row: dict[str, object] = {
            "id": cfg.id,
            "workspace_id": ws_id,
            "provider_kind": "openai",
            "base_url": "https://api.openai.com/v1",
            "is_enabled": True,
        }
        rt_ctx = RLSContext(
            principal_id=rt_pid,
            workspace_id=ws_id,
            ephemeral_project_id=proj_id,
        )
        with (
            mock.patch(
                "kanban.ai_config.service.resolve_and_pin",
                new_callable=mock.AsyncMock,
                return_value=ipaddress.ip_address("93.184.216.34"),
            ),
            mock.patch.object(httpx.AsyncClient, "get", side_effect=ok_models),
        ):
            probe_res = await probe_svc.probe_provider(
                provider_kind="openai",
                config_id=cfg.id,
                preloaded_config=preloaded_row,
                rls_context=rt_ctx,
            )
        assert probe_res["ok"] is True
        assert probe_res["models"] == ["gpt-4o"]

        # 6. Build secret read-only context preserves _deny_all_workspaces=True
        deny_ws_ctx = RLSContext(
            principal_id=rt_pid,
            workspace_id=ws_id,
            credential_workspaces=frozenset(),
            credential_projects=frozenset(),
        )
        ro_ctx = service._build_secret_read_only_context(deny_ws_ctx)  # noqa: SLF001
        assert ro_ctx.read_only is True
        assert getattr(ro_ctx, "_deny_all_workspaces", False) is True
        assert getattr(ro_ctx, "_deny_all_projects", False) is True
    finally:
        await rt_engine.dispose()


@pytest.mark.asyncio
async def test_kan970_ollama_metadata_ssrf_and_net_guard_branches(  # noqa: C901, PLR0915
    db_session: AsyncSession,
    kek_provider: StaticKekProvider,
) -> None:
    """KAN-970: Unconditional metadata IP / NAT64 / 6to4 / Teredo blocking on ollama routes."""
    from kanban.ai_config.net_guard import (  # noqa: PLC0415
        LOCAL_AND_PRIVATE_CIDRS,
        SSRFBlockedError,
        _extract_ip,
        enforce_local_private_egress,
        is_hard_denied,
        is_local_base_url,
        is_local_or_private_ip,
        is_private_lan_hostname,
        resolve_and_pin,
    )

    await bootstrap_workspace_admin(db_session)
    service = AIProviderConfigService(db_session, kek_provider)

    metadata_ips = [
        "169.254.169.254",
        "100.100.100.200",
        "fd00:ec2::254",
        "64:ff9b:1::1",
        "64:ff9b:1::a9fe:a9fe",
        "168.63.129.16",
        "::ffff:169.254.169.254",
        "::ffff:168.63.129.16",
        "::ffff:100.100.100.200",
        "64:ff9b::169.254.169.254",
        "64:ff9b::168.63.129.16",
        "64:ff9b::10.0.0.1",
        "2002:a9fe:a9fe::1",  # 6to4 -> 169.254.169.254
        "2002:a83f:8110::1",  # 6to4 -> 168.63.129.16
        "2002:6464:64c8::1",  # 6to4 -> 100.100.100.200
        "2001:0000:4136:e378:8000:63bf:5601:5601",  # Teredo client -> 169.254.169.254
        "2001:0000:4136:e378:8000:63bf:57c0:7eef",  # Teredo client -> 168.63.129.16
    ]

    with mock.patch.object(httpx.AsyncClient, "get", new_callable=mock.AsyncMock) as mock_get:
        for raw in metadata_ips:
            ip = ipaddress.ip_address(raw)
            assert is_hard_denied(ip) is True, raw
            assert is_local_or_private_ip(ip) is False, raw
            host_fmt = f"[{raw}]" if ":" in raw else raw
            for scheme in ("http", "https"):
                url = f"{scheme}://{host_fmt}:11434"
                with pytest.raises(AIConfigValidationError):
                    validate_base_url(url)
                probe_res = await service.probe_provider(provider_kind="ollama", base_url=url)
                assert probe_res["ok"] is False
                assert probe_res["error_code"] == "INVALID_BASE_URL"

        # Trailing-dot bypass closed on validate_base_url and probe_provider
        for td_url in ("http://169.254.169.254.:11434", "https://168.63.129.16.:11434"):
            with pytest.raises(AIConfigValidationError):
                validate_base_url(td_url)
            res_td = await service.probe_provider(provider_kind="ollama", base_url=td_url)
            assert res_td["ok"] is False
            assert res_td["error_code"] == "INVALID_BASE_URL"

        # DNS rebinding to metadata IP blocked even over HTTPS on ollama
        for rebind_ip in (
            "169.254.169.254",
            "100.100.100.200",
            "fd00:ec2::254",
            "64:ff9b:1::1",
            "168.63.129.16",
            "2002:a9fe:a9fe::1",
        ):

            async def _rebind(_host: str, _port: int, _ip: str = rebind_ip) -> list[str]:
                return [_ip]

            for scheme in ("http", "https"):
                target = f"{scheme}://ollama.internal:11434"
                res_rb = await service.probe_provider(
                    provider_kind="ollama",
                    base_url=target,
                    resolver=_rebind,
                )
                assert res_rb["ok"] is False
                assert res_rb["error_code"] == "OLLAMA_METADATA_DENIED"

        # DNS rebinding to public IP blocked on HTTPS ollama and air_gap_mode=True HTTPS vLLM
        async def _rebind_public(_host: str, _port: int) -> list[str]:
            return ["93.184.216.34"]

        res_ollama_https_pub = await service.probe_provider(
            provider_kind="ollama",
            base_url="https://ollama.lan:11434",
            resolver=_rebind_public,
        )
        assert res_ollama_https_pub["ok"] is False
        assert res_ollama_https_pub["error_code"] == "OLLAMA_CIDR_DENIED"

        res_ag_https_pub = await service.probe_provider(
            provider_kind="openai",
            base_url="https://vllm.lan:8443",
            air_gap_mode=True,
            resolver=_rebind_public,
        )
        assert res_ag_https_pub["ok"] is False
        assert res_ag_https_pub["error_code"] == "AIR_GAP_EGRESS_DENIED"

        # Air-gap ollama rejects non-local public URL on create/update/probe
        with pytest.raises(AirGapViolation) as e_ag_oll:
            await service.create_config(
                workspace_id=uuid.uuid4(),
                provider_kind="ollama",
                display_name="Public Ollama",
                model_allowlist=["llama3"],
                base_url="https://public-ollama.example.com:11434",
                air_gap_mode=True,
            )
        assert e_ag_oll.value.code == "AIR_GAP_EGRESS_DENIED"
        res_ag_oll_probe = await service.probe_provider(
            provider_kind="ollama",
            base_url="https://public-ollama.example.com:11434",
            air_gap_mode=True,
        )
        assert res_ag_oll_probe["ok"] is False
        assert res_ag_oll_probe["error_code"] == "AIR_GAP_EGRESS_DENIED"

        # ZERO HTTP sockets opened across all SSRF probes
        mock_get.assert_not_called()

    # Additional net_guard coverage branches (including 6to4/Teredo private-LAN unwrapping)
    assert is_hard_denied(ipaddress.ip_address("2002:6440:0001::1")) is True  # 6to4 -> 100.64.0.1
    assert is_hard_denied(ipaddress.ip_address("2002:7f00:0001::1")) is True  # 6to4 -> 127.0.0.1
    assert is_hard_denied(ipaddress.ip_address("2002:0a00:0001::1")) is True  # 6to4 -> 10.0.0.1
    assert is_local_or_private_ip(ipaddress.ip_address("2002:7f00:0001::1")) is False
    assert is_local_or_private_ip(ipaddress.ip_address("2002:0a00:0001::1")) is False
    assert is_hard_denied(ipaddress.ip_address("2001:0000:4136:e378:8000:63bf:9bbf:fffe")) is True
    assert is_hard_denied(ipaddress.ip_address("64:ff9b::192.168.1.1")) is True  # NAT64 -> RFC1918
    assert is_local_or_private_ip(ipaddress.ip_address("192.168.1.5")) is True
    assert is_local_or_private_ip(ipaddress.ip_address("::ffff:10.0.0.1")) is True
    assert is_local_or_private_ip(ipaddress.ip_address("93.184.216.34")) is False

    assert is_private_lan_hostname("localhost.") is True
    assert is_private_lan_hostname("ollama.lan") is True
    assert is_private_lan_hostname("2852039166") is False  # decimal integer IP
    assert is_private_lan_hostname("0xa9fea9fe") is False  # hex integer IP
    assert is_private_lan_hostname("0xzzzz") is True  # invalid hex falls back to DNS label
    assert is_private_lan_hostname("0x") is True
    assert is_private_lan_hostname("[::2") is False
    assert is_private_lan_hostname("a..b") is False

    assert is_local_base_url(None) is False
    assert is_local_base_url("http://[::1") is False
    assert is_local_base_url("ftp://127.0.0.1") is False
    assert is_local_base_url("http://" + "user" + ":pass" + "@127.0.0.1:11434") is False
    assert is_local_base_url("http://127.0.0.1:11434") is True
    assert is_local_base_url("http://ollama.lan:11434") is True
    assert is_local_base_url("http://168.63.129.16:11434") is False

    assert _extract_ip(ipaddress.ip_address("10.0.0.1")) == ipaddress.ip_address("10.0.0.1")
    assert _extract_ip("10.0.0.2") == ipaddress.ip_address("10.0.0.2")
    assert _extract_ip((2, 1, 6, "", ("10.0.0.3", 80))) == ipaddress.ip_address("10.0.0.3")
    with pytest.raises(ValueError, match="Unable to parse IP address"):
        _extract_ip(12345)

    # Literal IP + metadata + CIDR checks + default getaddrinfo + DNS timeout + empty response
    with pytest.raises(EgressDeniedError) as e_meta:
        await resolve_and_pin("168.63.129.16.", 11434, LOCAL_AND_PRIVATE_CIDRS)
    assert e_meta.value.code == "OLLAMA_METADATA_DENIED"
    with pytest.raises(EgressDeniedError) as e_cidr:
        await resolve_and_pin("93.184.216.34", 11434, LOCAL_AND_PRIVATE_CIDRS)
    assert e_cidr.value.code == "OLLAMA_CIDR_DENIED"

    async def _fake_gai(_host: str, _port: int) -> list[tuple[object, ...]]:
        return [(2, 1, 6, "", ("127.0.0.1", 11434))]

    fake_loop = mock.MagicMock()
    fake_loop.getaddrinfo = _fake_gai
    with mock.patch("kanban.ai_config.net_guard.asyncio.get_running_loop", return_value=fake_loop):
        assert (
            str(await resolve_and_pin("local.lan", 11434, LOCAL_AND_PRIVATE_CIDRS)) == "127.0.0.1"
        )

    async def _empty_res(_h: str, _p: int) -> list[str]:
        return []

    with pytest.raises(EgressDeniedError) as e_empty:
        await resolve_and_pin("empty.lan", 11434, LOCAL_AND_PRIVATE_CIDRS, resolver=_empty_res)
    assert e_empty.value.code == "OLLAMA_CIDR_DENIED"

    async def _pub_res(_h: str, _p: int) -> list[str]:
        return ["93.184.216.34"]

    with pytest.raises(EgressDeniedError) as e_pub:
        await resolve_and_pin("pub.lan", 11434, LOCAL_AND_PRIVATE_CIDRS, resolver=_pub_res)
    assert e_pub.value.code == "OLLAMA_CIDR_DENIED"

    async def _slow_res(_h: str, _p: int) -> list[str]:
        import asyncio  # noqa: PLC0415

        await asyncio.sleep(3.0)
        return ["127.0.0.1"]

    with (
        mock.patch("kanban.ai_config.net_guard._DNS_RESOLVE_TIMEOUT_SECONDS", 0.01),
        pytest.raises(SSRFBlockedError) as e_to,
    ):
        await resolve_and_pin("slow.lan", 11434, LOCAL_AND_PRIVATE_CIDRS, resolver=_slow_res)
    assert e_to.value.code == "SSRF_BLOCKED"

    # enforce_local_private_egress edge branches
    for bad in (
        None,
        "  ",
        "http://[::1]:badport",
        "ftp://127.0.0.1",
        "http://" + "user" + ":pass" + "@127.0.0.1",
        "http://:80",
    ):
        with pytest.raises(EgressDeniedError) as e_ag:
            await enforce_local_private_egress(bad)
        assert e_ag.value.code == "AIR_GAP_EGRESS_DENIED"
    with pytest.raises(EgressDeniedError) as e_ag_meta:
        await enforce_local_private_egress("http://168.63.129.16:11434")
    assert e_ag_meta.value.code == "AIR_GAP_EGRESS_DENIED"
    assert str(await enforce_local_private_egress("http://127.0.0.1:11434")) == "127.0.0.1"

    # Additional service.py branch coverage (base_path, pinned IP, scrub helpers, include_projects)
    from kanban.ai_config.service import (  # noqa: PLC0415
        _default_base_url,
        _scrub_probe_snippet,
        _scrub_probe_text,
        _validate_and_rebuild_base_path,
        _validate_pinned_ip,
    )

    assert _default_base_url("ollama") == "http://127.0.0.1:11434"
    assert _scrub_probe_text("", active_key="abcd+ef") == ""
    assert _scrub_probe_text("err abcd%2Bef", active_key="abcd+ef") == "err [REDACTED:API_KEY]"
    assert _scrub_probe_snippet("", active_key="abcd+ef") == ""
    assert _validate_and_rebuild_base_path("/") == ""
    for bad_path in ("/a%20b", "/a//b", "/" + "/".join(["s"] * 9), "/a/../b"):
        with pytest.raises(AIConfigValidationError):
            _validate_and_rebuild_base_path(bad_path)
    for bad_pin in ("not-an-ip", 12345, "168.63.129.16"):
        with pytest.raises(EgressDeniedError):
            _validate_pinned_ip(bad_pin, "ollama.internal")
    assert (await service.probe_provider("ollama", base_url="ftp://127.0.0.1"))[
        "error_code"
    ] == "INVALID_BASE_URL"
    assert (await service.probe_provider("ollama", base_url="http://127.0.0.1:99999"))[
        "error_code"
    ] == "INVALID_BASE_URL"
    assert (await service.probe_provider("ollama", base_url="http://127.0.0.1:11434/a/../b"))[
        "error_code"
    ] == "INVALID_BASE_URL"
    assert (await service.probe_provider("ollama", base_url="http://127.0.0.1:badport"))[
        "error_code"
    ] == "INVALID_BASE_URL"
    assert await service.list_configs(uuid.uuid4(), include_projects=False) == []
    svc_nokek = AIProviderConfigService(db_session, None)
    with pytest.raises(RuntimeError, match="No KEK provider"):
        svc_nokek._unwrap_key_material(  # noqa: SLF001
            uuid.uuid4(), uuid.uuid4(), "openai", b"w", b"n" * 12, b"d", "kid", None
        )
