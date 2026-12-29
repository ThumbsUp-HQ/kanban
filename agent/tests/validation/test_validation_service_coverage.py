# Copyright 2026 Kanban Platform Contributors
# Apache-2.0 License. See LICENSE for details.
"""Focused unit tests covering remaining branches in agent.validation.service."""

from __future__ import annotations

import asyncio
import base64
import json
import uuid
from contextlib import asynccontextmanager
from dataclasses import dataclass, field
from types import SimpleNamespace
from typing import TYPE_CHECKING
from unittest.mock import AsyncMock, MagicMock

import pytest
import yaml

if TYPE_CHECKING:
    from collections.abc import AsyncIterator, Awaitable, Callable

from agent.harnesses.remote_runner import RemoteRunnerHarness
from agent.validation import VALIDATION_CANARY_TOOL_NAME
from agent.validation.service import (
    AgentValidationService,
    _build_ollama_provider,
    _extract_mcp_agent_url,
    _is_air_gap_active,
)
from kanban.ai_config.net_guard import EgressDeniedError
from kanban.runners.hub import RunnerWssHub
from kanban.security.validation_mcp_tokens import ValidationProbeStore


@dataclass
class _FakeWs:
    """Minimal WebSocket stub matching RunnerWssHub dispatch expectations."""

    sent_frames: list[dict[str, object]] = field(default_factory=list)
    on_dispatch: Callable[[dict[str, object]], Awaitable[None]] | None = None

    async def send_text(self, text_data: str) -> None:
        frame = json.loads(text_data)
        self.sent_frames.append(frame)
        if frame.get("type") == "job.dispatch" and self.on_dispatch is not None:
            await self.on_dispatch(frame)


@asynccontextmanager
async def _noop_session_opener() -> AsyncIterator[MagicMock]:
    yield MagicMock()


def _make_agent_def(**overrides: object) -> SimpleNamespace:
    defaults: dict[str, object] = {
        "id": uuid.uuid4(),
        "workspace_id": uuid.uuid4(),
        "project_id": None,
        "principal_id": uuid.uuid4(),
        "slug": "cov-probe-agent",
        "harness_kind": "in_app_sdk",
        "provider_kind": "fixture",
        "model_id": "fixture-canary",
        "cli_binary_allowlist_id": None,
        "cli_args_json": [],
        "remote_runner_pool_slug": None,
        "system_instructions_md": "Be concise.",
        "timeout_ms": 5000,
    }
    defaults.update(overrides)
    return SimpleNamespace(**defaults)


@pytest.mark.asyncio
async def test_helpers_extract_mcp_url_air_gap_and_ollama_options() -> None:
    """Cover _extract_mcp_agent_url, _is_air_gap_active, and _build_ollama_provider flags."""
    app_state = SimpleNamespace(
        settings=SimpleNamespace(
            public_base_url="https://kanban.example.com/",
            air_gap_mode=True,
        )
    )
    assert _extract_mcp_agent_url(app_state, None) == "https://kanban.example.com/mcp/agent"
    assert _extract_mcp_agent_url(SimpleNamespace(settings=None), None) == ""

    session = MagicMock()
    assert await _is_air_gap_active(session, uuid.uuid4(), app_state) is True

    cfg = SimpleNamespace(
        provider_kind="ollama",
        base_url="http://127.0.0.1:11434",
        model_allowlist=["llama3.2"],
        settings_json={"num_ctx": 4096},
    )
    provider = _build_ollama_provider(
        cfg,  # type: ignore[arg-type]
        "ollama-optional-key",
        timeout_s=5.0,
        max_ctx_val=8192,
        resolver=None,
    )
    assert provider is not None


@pytest.mark.asyncio
async def test_cli_pipe_policy_violation_and_provider_not_configured() -> None:
    """Cover CliPolicyError in _prepare_cli_pipe and missing provider config in SDK prepare."""
    svc = AgentValidationService()

    cli_agent = _make_agent_def(
        harness_kind="cli_pipe",
        provider_kind=None,
        model_id=None,
        cli_binary_allowlist_id="disallowed-binary",
        cli_args_json=["--dangerously-skip-permissions"],
    )
    cli_outcome = await svc.validate(
        cli_agent,  # type: ignore[arg-type]
        session_opener=_noop_session_opener,
        initial_session=MagicMock(),
    )
    assert cli_outcome.status == "policy_violation"
    assert cli_outcome.valid is False

    empty_result = MagicMock()
    empty_result.scalar_one_or_none.return_value = None
    db_sess = MagicMock()
    db_sess.execute = AsyncMock(return_value=empty_result)

    sdk_agent = _make_agent_def(
        harness_kind="in_app_sdk",
        provider_kind="openai",
        model_id="gpt-4o-mini",
    )
    sdk_outcome = await svc.validate(
        sdk_agent,  # type: ignore[arg-type]
        session_opener=_noop_session_opener,
        initial_session=db_sess,
    )
    assert sdk_outcome.error_code == "PROVIDER_NOT_CONFIGURED"
    assert sdk_outcome.valid is False


@pytest.mark.asyncio
async def test_remote_runner_offline_and_online_probe_lifecycle() -> None:
    """Cover remote_runner offline rejection and online canary completion."""
    hub = RunnerWssHub()
    store = ValidationProbeStore()
    ws_id = uuid.uuid4()

    offline_svc = AgentValidationService(probe_store=store, runner_hub=hub)
    offline_agent = _make_agent_def(
        harness_kind="remote_runner",
        provider_kind=None,
        model_id=None,
        remote_runner_pool_slug="missing-pool",
    )
    offline_outcome = await offline_svc.validate(
        offline_agent,  # type: ignore[arg-type]
        session_opener=_noop_session_opener,
        initial_session=MagicMock(),
    )
    assert offline_outcome.error_code == "RUNNER_OFFLINE"
    assert offline_outcome.status == "error"

    async def _simulate_canary(frame: dict[str, object]) -> None:
        tok = str(frame["ephemeral_mcp_token"])
        ctx_b64 = str(frame["context_yaml_b64"])
        ctx_data = yaml.safe_load(base64.b64decode(ctx_b64))
        nonce = ctx_data["challenge_nonce"]
        asyncio.get_running_loop().call_soon(
            lambda: store.consume_and_record(
                tok,
                tool_name=VALIDATION_CANARY_TOOL_NAME,
                arguments={"echo_nonce": nonce, "probe_status": "ready"},
                surface="agent",
            )
        )

    fake_ws = _FakeWs(on_dispatch=_simulate_canary)
    hub.register_runner(
        runner_id=uuid.uuid4(),
        workspace_id=ws_id,
        pool_slug="online-pool",
        hostname="runner-cov-1",
        websocket=fake_ws,  # type: ignore[arg-type]
    )

    online_svc = AgentValidationService(
        probe_store=store,
        runner_hub=hub,
        remote_harness_factory=lambda h, _spec, _timeout: RemoteRunnerHarness(hub=h),
    )
    online_agent = _make_agent_def(
        workspace_id=ws_id,
        harness_kind="remote_runner",
        provider_kind=None,
        model_id=None,
        remote_runner_pool_slug="online-pool",
    )
    online_outcome = await online_svc.validate(
        online_agent,  # type: ignore[arg-type]
        session_opener=_noop_session_opener,
        initial_session=MagicMock(),
    )
    assert online_outcome.valid is True
    assert online_outcome.session_killed_cleanly is True


@pytest.mark.asyncio
async def test_check_sdk_network_policy_local_airgap_and_egress_denied(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Cover _check_sdk_network_policy branches for air-gap, local CIDR, and EgressDeniedError."""
    svc = AgentValidationService()
    pin_calls: list[dict[str, object]] = []

    async def _fake_pin(
        host: str,
        port: int,
        *,
        allowed_cidrs: object = None,
        allow_private_ips: bool = False,
        resolver: object = None,
    ) -> None:
        pin_calls.append(
            {
                "host": host,
                "port": port,
                "allowed_cidrs": allowed_cidrs,
                "allow_private_ips": allow_private_ips,
                "resolver": resolver,
            }
        )
        if host == "169.254.169.254":
            blocked_msg = "Link-local metadata IP blocked"
            raise EgressDeniedError(blocked_msg)

    monkeypatch.setattr("agent.validation.service.resolve_and_pin_egress", _fake_pin)

    airgap_cfg = SimpleNamespace(
        provider_kind="openai",
        base_url="http://127.0.0.1:8080/v1",
        settings_json={},
    )
    res_airgap = await svc._check_sdk_network_policy(  # noqa: SLF001
        airgap_cfg,  # type: ignore[arg-type]
        air_gap_active=True,
        rendered_ctx="Provider: openai | Model: local",
    )
    assert res_airgap is None
    assert pin_calls[-1]["allow_private_ips"] is True

    public_cfg = SimpleNamespace(
        provider_kind="openai",
        base_url="http://127.0.0.1:8080/v1",
        settings_json={},
    )
    res_local = await svc._check_sdk_network_policy(  # noqa: SLF001
        public_cfg,  # type: ignore[arg-type]
        air_gap_active=False,
        rendered_ctx="Provider: openai | Model: local",
    )
    assert res_local is None
    assert pin_calls[-1]["allow_private_ips"] is True

    blocked_cfg = SimpleNamespace(
        provider_kind="openai",
        base_url="http://169.254.169.254/latest",
        settings_json={},
    )
    res_blocked = await svc._check_sdk_network_policy(  # noqa: SLF001
        blocked_cfg,  # type: ignore[arg-type]
        air_gap_active=False,
        rendered_ctx="Provider: openai | Model: blocked",
    )
    assert res_blocked is not None
    assert res_blocked.status == "policy_violation"
    assert res_blocked.valid is False
