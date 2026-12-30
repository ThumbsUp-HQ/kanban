# Copyright 2026 Kanban Platform Contributors
# Apache-2.0 License. See LICENSE for details.
"""Unit tests for GateWorkerRunner and background gate execution (KAN-45).

Covers:
  - GateWorkerRunner initialization and configuration.
  - Outbox event polling and dispatch.
  - Background task start and cancellation lifecycle.
"""

from __future__ import annotations

import asyncio
import datetime as dt
import uuid
from typing import TYPE_CHECKING, Any
from unittest.mock import AsyncMock, MagicMock, patch

import pytest

from agent.gates.runner import GateWorkerRunner, start_gate_worker
from agent.gates.worker import GateWorker, HarnessRegistry
from agent.providers.errors import ProviderTimeout
from agent.providers.gemini import GeminiProvider
from agent.providers.ollama import OllamaProvider
from agent.providers.openai_provider import OpenAIProvider
from database.models.agent_definition import AgentDefinition
from database.models.ai import AIProviderConfig
from database.models.issues import Issue
from database.models.projects import Project, WorkflowState
from database.models.workflow import WorkflowTransitionExecution, WorkflowTransitionHook

if TYPE_CHECKING:
    import types
    from pathlib import Path


@pytest.fixture(autouse=True)
def _allow_tmp_git_mirrors(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    """Permit tmp_path bare git mirrors under STOR-03 containment in tests (KAN-958)."""
    monkeypatch.setenv("KB_GIT_MIRRORS_DIR", str(tmp_path))


class MockSessionFactory:
    """Mock session factory for GateWorkerRunner."""

    def __init__(self, session: object) -> None:
        """Initialize mock session factory with session object."""
        self._session = session

    class SessionContext:
        """Async context manager wrapper around mock session."""

        def __init__(self, session: object) -> None:
            """Initialize context manager with mock session."""
            self._session = session

        async def __aenter__(self) -> object:
            """Enter async context returning session."""
            return self._session

        async def __aexit__(
            self,
            exc_type: type[BaseException] | None,
            exc_val: BaseException | None,
            exc_tb: types.TracebackType | None,
        ) -> None:
            """Exit async context."""
            del exc_type, exc_val, exc_tb

    def session(self, ctx: object = None) -> SessionContext:
        """Create a session context."""
        del ctx
        return self.SessionContext(self._session)


@pytest.mark.asyncio
async def test_gate_worker_runner_init_and_properties() -> None:
    """Runner initializes with poll interval and default harness registry."""
    runner = GateWorkerRunner(
        session_factory=None,
        poll_interval_s=0.25,
    )
    assert runner.poll_interval_s == 0.25
    assert runner.registry is not None
    assert runner.worker is not None


@pytest.mark.asyncio
async def test_gate_worker_runner_poll_once_empty() -> None:
    """Runner handles empty event queue gracefully."""
    mock_session = AsyncMock()
    # Return empty list of invocations
    mock_result = MagicMock()
    mock_result.scalars.return_value.all.return_value = []
    mock_session.execute.return_value = mock_result

    session_factory = MockSessionFactory(mock_session)
    runner = GateWorkerRunner(session_factory=session_factory)  # type: ignore[arg-type]

    processed = await runner.poll_once()
    assert processed == 0


@pytest.mark.asyncio
async def test_start_gate_worker_lifecycle() -> None:
    """start_gate_worker launches a task that cancels cleanly on stop_event."""
    mock_session = AsyncMock()
    mock_result = MagicMock()
    mock_result.scalars.return_value.all.return_value = []
    mock_session.execute.return_value = mock_result
    session_factory = MockSessionFactory(mock_session)

    class DummyApp:
        class State:
            session_factory = None

        state = State()

    task, stop_event = await start_gate_worker(
        DummyApp(),
        session_target=session_factory,  # type: ignore[arg-type]
    )

    # Let worker run one cycle
    await asyncio.sleep(0.05)
    stop_event.set()
    await asyncio.wait_for(task, timeout=2.0)
    assert task.done()


@pytest.mark.asyncio
async def test_gate_worker_runner_dispatch_and_prevent_double_dispatch() -> None:
    """Runner dispatches pending running invocation once and guards against double-dispatch."""
    inv_id = uuid.uuid4()
    exec_id = uuid.uuid4()
    hook_id = uuid.uuid4()

    mock_inv = MagicMock()
    mock_inv.id = inv_id
    mock_inv.execution_id = exec_id
    mock_inv.hook_id = hook_id
    mock_inv.status = "running"
    mock_inv.hook_kind = "agent_interceptor"
    mock_inv.started_at = dt.datetime.now(dt.UTC)
    mock_inv.deadline_at = dt.datetime.now(dt.UTC) + dt.timedelta(seconds=60)

    mock_session = AsyncMock()
    mock_result = MagicMock()
    mock_result.scalars.return_value.all.return_value = [mock_inv]
    mock_session.execute.return_value = mock_result

    session_factory = MockSessionFactory(mock_session)
    runner = GateWorkerRunner(session_factory=session_factory)  # type: ignore[arg-type]

    # Track dispatches on worker
    dispatches: list[dict[str, str]] = []

    async def fake_handle_dispatch(event: dict[str, str]) -> None:
        dispatches.append(event)
        # Verify active guard is active during dispatch execution
        assert inv_id in runner.active_invocations

    runner.worker.handle_dispatch = AsyncMock(side_effect=fake_handle_dispatch)  # type: ignore[method-assign]

    processed = await runner.poll_once()
    assert processed == 1
    assert len(dispatches) == 1
    assert dispatches[0]["execution_id"] == str(exec_id)
    assert dispatches[0]["hook_id"] == str(hook_id)

    # In-memory claim active: guard prevents double dispatch
    runner._active_invocations.add(inv_id)  # noqa: SLF001
    processed_2 = await runner.poll_once()
    assert processed_2 == 0
    assert len(dispatches) == 1  # Still 1, NOT double dispatched!


@pytest.mark.asyncio
async def test_gate_worker_runner_timeout_sweep() -> None:
    """Runner sweeps expired invocations and calls record_failure with GATE_TIMEOUT."""
    inv_id = uuid.uuid4()
    exec_id = uuid.uuid4()
    hook_id = uuid.uuid4()

    mock_inv = MagicMock()
    mock_inv.id = inv_id
    mock_inv.execution_id = exec_id
    mock_inv.hook_id = hook_id
    mock_inv.status = "running"
    mock_inv.hook_kind = "agent_interceptor"
    mock_inv.started_at = dt.datetime.now(dt.UTC) - dt.timedelta(seconds=120)
    mock_inv.deadline_at = dt.datetime.now(dt.UTC) - dt.timedelta(seconds=10)

    mock_session = AsyncMock()
    mock_result = MagicMock()
    mock_result.scalars.return_value.all.return_value = [mock_inv]
    mock_session.execute.return_value = mock_result

    session_factory = MockSessionFactory(mock_session)
    runner = GateWorkerRunner(session_factory=session_factory)  # type: ignore[arg-type]

    with patch("agent.gates.runner.GateCoordinator") as mock_coord_cls:
        mock_coord_cls.record_failure = AsyncMock()

        processed = await runner.poll_once()
        assert processed == 1

        mock_coord_cls.record_failure.assert_awaited_once_with(
            session=mock_session,
            execution_id=exec_id,
            hook_id=hook_id,
            code="GATE_TIMEOUT",
            invocation_id=inv_id,
            detail="Async agent gate exceeded deadline_at",
        )


@pytest.mark.asyncio
async def test_gate_worker_runner_record_decision_and_failure() -> None:
    """record_decision and record_failure invoke GateCoordinator within admin session."""
    # 1. Without session factory: no-op
    runner_no_sf = GateWorkerRunner(session_factory=None)
    await runner_no_sf.record_decision(uuid.uuid4(), uuid.uuid4(), "approve")
    await runner_no_sf.record_failure(uuid.uuid4(), uuid.uuid4(), "TIMEOUT")

    # 2. With session factory
    mock_session = AsyncMock()
    session_factory = MockSessionFactory(mock_session)
    runner = GateWorkerRunner(session_factory=session_factory)  # type: ignore[arg-type]

    exec_id = uuid.uuid4()
    hook_id = uuid.uuid4()

    with patch("agent.gates.runner.GateCoordinator") as mock_coord_cls:
        mock_coord_cls.record_decision = AsyncMock()
        mock_coord_cls.record_failure = AsyncMock()

        await runner.record_decision(exec_id, hook_id, "approve")
        mock_coord_cls.record_decision.assert_awaited_once()
        mock_session.commit.assert_awaited_once()

        mock_session.commit.reset_mock()
        await runner.record_failure(exec_id, hook_id, "ERROR_CODE")
        mock_coord_cls.record_failure.assert_awaited_once()
        mock_session.commit.assert_awaited_once()


@pytest.mark.asyncio
async def test_gate_worker_runner_load_entities_no_session_factory() -> None:
    """_load_entities returns event payload when session_factory is None."""
    runner_no_sf = GateWorkerRunner(session_factory=None)
    res_no_sf = await runner_no_sf._load_entities(  # noqa: SLF001
        {"execution": "ex", "issue": "iss", "agent_def": "ag"}
    )
    assert res_no_sf[0] == "ex"
    assert res_no_sf[1] == "iss"


@pytest.mark.asyncio
async def test_gate_worker_runner_load_entities() -> None:  # noqa: PLR0915
    """_load_entities loads entities from DB when session_factory is present."""
    exec_id = uuid.uuid4()
    hook_id = uuid.uuid4()
    agent_def_id = uuid.uuid4()
    issue_id = uuid.uuid4()
    proj_id = uuid.uuid4()
    mock_session = AsyncMock()

    mock_exec = MagicMock()
    mock_exec.id = exec_id
    mock_exec.issue_id = issue_id
    mock_exec.project_id = proj_id
    mock_exec.from_state_id = uuid.uuid4()
    mock_exec.to_state_id = uuid.uuid4()
    mock_exec.invoking_principal_id = uuid.uuid4()

    mock_hook = MagicMock()
    mock_hook.agent_definition_id = agent_def_id
    mock_hook.allowed_mutable_fields = ("labels", "priority")

    mock_agent = MagicMock()
    mock_agent.slug = "test-agent"
    mock_agent.harness_kind = "in_app_sdk"
    mock_agent.timeout_ms = 30000
    mock_agent.repo_access_mode = "read-only"
    mock_agent.cli_binary_allowlist_id = None
    mock_agent.model_id = "test-model"

    mock_issue = MagicMock()
    mock_issue.id = issue_id
    mock_issue.sequence_id = 42
    mock_issue.summary = "Test issue"
    mock_issue.description_markdown = "Test desc"

    mock_proj = MagicMock()
    mock_proj.identifier = "TEST"

    mock_from = MagicMock()
    mock_from.name = "In Progress"

    mock_to = MagicMock()
    mock_to.name = "Done"

    entity_map: dict[object, object] = {
        WorkflowTransitionExecution: mock_exec,
        WorkflowTransitionHook: mock_hook,
        AgentDefinition: mock_agent,
        Issue: mock_issue,
        Project: mock_proj,
        WorkflowState: mock_to,
    }

    async def fake_get(model_cls: type, _key: uuid.UUID) -> object:
        return entity_map.get(model_cls)

    mock_res = MagicMock()
    mock_res.scalar_one_or_none.return_value = None
    mock_session.execute.return_value = mock_res
    mock_session.get.side_effect = fake_get
    session_factory = MockSessionFactory(mock_session)
    runner = GateWorkerRunner(session_factory=session_factory)  # type: ignore[arg-type]

    event = {
        "execution_id": str(exec_id),
        "hook_id": str(hook_id),
        "agent_definition_id": str(agent_def_id),
    }
    exec_dict, issue_dict, agent_dict, repo_ctx, _mcp_urls = await runner._load_entities(event)  # noqa: SLF001

    assert isinstance(exec_dict, dict)
    assert isinstance(issue_dict, dict)
    assert isinstance(agent_dict, dict)
    assert exec_dict["id"] == str(exec_id)
    assert issue_dict["key"] == "TEST-42"
    assert agent_dict["slug"] == "test-agent"
    assert repo_ctx is None


@pytest.mark.asyncio
async def test_gate_worker_runner_poll_once_inferred_deadline_and_exceptions() -> None:
    """poll_once infers deadline when None and handles dispatch/timeout exceptions gracefully."""
    inv_id = uuid.uuid4()
    exec_id = uuid.uuid4()
    hook_id = uuid.uuid4()

    mock_inv = MagicMock()
    mock_inv.id = inv_id
    mock_inv.execution_id = exec_id
    mock_inv.hook_id = hook_id
    mock_inv.status = "running"
    mock_inv.hook_kind = "agent_interceptor"
    mock_inv.started_at = dt.datetime.now(dt.UTC) - dt.timedelta(seconds=120)
    mock_inv.deadline_at = None  # Inferred from hook / agent_def

    mock_hook = MagicMock()
    mock_hook.agent_definition_id = uuid.uuid4()

    mock_agent = MagicMock()
    mock_agent.timeout_ms = 30000

    mock_session = AsyncMock()
    mock_result = MagicMock()
    mock_result.scalars.return_value.all.return_value = [mock_inv]
    mock_session.execute.return_value = mock_result

    hook_map: dict[object, object] = {
        WorkflowTransitionHook: mock_hook,
        AgentDefinition: mock_agent,
    }

    async def fake_get(model_cls: type, _key: uuid.UUID) -> object:
        return hook_map.get(model_cls)

    mock_res = MagicMock()
    mock_res.scalar_one_or_none.return_value = None
    mock_session.execute.return_value = mock_res
    mock_session.get.side_effect = fake_get
    session_factory = MockSessionFactory(mock_session)
    runner = GateWorkerRunner(session_factory=session_factory)  # type: ignore[arg-type]

    # Test failure record exception branch
    with patch("agent.gates.runner.GateCoordinator") as mock_coord_cls:
        mock_coord_instance = AsyncMock()
        mock_coord_instance.record_failure.side_effect = RuntimeError("DB write error")
        mock_coord_cls.return_value = mock_coord_instance

        processed = await runner.poll_once()
        assert processed == 0  # Exception caught and logged

    # Test dispatch exception branch
    mock_inv.deadline_at = dt.datetime.now(dt.UTC) + dt.timedelta(seconds=60)
    mock_inv.started_at = dt.datetime.now(dt.UTC)  # Not expired
    runner.worker.handle_dispatch = AsyncMock(side_effect=RuntimeError("Dispatch error"))  # type: ignore[method-assign]
    processed_dispatch_err = await runner.poll_once()
    assert processed_dispatch_err == 0


@pytest.mark.asyncio
async def test_gate_worker_runner_run_exception_and_start_worker_app_state() -> None:
    """Run handles exceptions in loop and start_gate_worker falls back.

    Verifies fallback to app.state.session_factory.
    """
    mock_session = AsyncMock()
    mock_result = MagicMock()
    mock_result.scalars.return_value.all.return_value = []
    mock_session.execute.return_value = mock_result
    session_factory = MockSessionFactory(mock_session)

    runner = GateWorkerRunner(session_factory=session_factory, poll_interval_s=0.01)  # type: ignore[arg-type]
    runner.poll_once = AsyncMock(side_effect=[RuntimeError("Loop error"), 0])  # type: ignore[method-assign]

    stop_event = asyncio.Event()
    task = asyncio.create_task(runner.run(stop_event))
    await asyncio.sleep(0.03)
    stop_event.set()
    await task
    assert task.done()

    # start_gate_worker with app.state.session_factory fallback
    app_obj = MagicMock()
    app_obj.state.session_factory = session_factory

    t2, s2 = await start_gate_worker(app_obj)
    s2.set()
    await t2
    assert t2.done()


@pytest.mark.asyncio
async def test_gate_worker_runner_load_entities_wires_live_provider_and_timeout() -> None:  # noqa: PLR0915
    """_load_entities queries AIProviderConfig, unwraps key, and sets effective cutoff."""
    exec_id = uuid.uuid4()
    hook_id = uuid.uuid4()
    agent_def_id = uuid.uuid4()
    ws_id = uuid.uuid4()

    mock_agent = MagicMock()
    mock_agent.slug = "live-gemini-agent"
    mock_agent.harness_kind = "in_app_sdk"
    mock_agent.provider_kind = "gemini"
    mock_agent.model_id = "gemini-2.5-flash-lite"
    mock_agent.timeout_ms = 45000
    mock_agent.repo_access_mode = "none"
    mock_agent.cli_binary_allowlist_id = None
    mock_agent.system_instructions_md = "Evaluate carefully"
    mock_agent.mcp_allowed_tools = ["read_ticket"]

    mock_exec = MagicMock()
    mock_exec.id = exec_id
    mock_exec.issue_id = uuid.uuid4()
    mock_exec.project_id = uuid.uuid4()
    mock_exec.from_state_id = uuid.uuid4()
    mock_exec.to_state_id = uuid.uuid4()
    mock_exec.invoking_principal_id = uuid.uuid4()

    mock_hook = MagicMock()
    mock_hook.agent_definition_id = agent_def_id
    mock_hook.allowed_mutable_fields = ("labels",)

    mock_cfg = MagicMock(spec=AIProviderConfig)
    mock_cfg.id = uuid.uuid4()
    mock_cfg.workspace_id = ws_id
    mock_cfg.provider_kind = "gemini"
    mock_cfg.display_name = "Gemini Express"
    mock_cfg.base_url = None
    mock_cfg.model_allowlist = ["gemini-2.5-flash-lite"]
    mock_cfg.settings_json = {"timeout_ms": 20000}
    mock_cfg.wrapped_api_key = b"encrypted"
    mock_cfg.residency_tier = "gemini-vertex:us-central1"

    mock_session = AsyncMock()

    async def fake_get(model_cls: type, _key: uuid.UUID) -> object:
        if model_cls == AgentDefinition:
            return mock_agent
        if model_cls == WorkflowTransitionExecution:
            return mock_exec
        if model_cls == WorkflowTransitionHook:
            return mock_hook
        return None

    mock_res = MagicMock()
    mock_res.scalar_one_or_none.return_value = None
    mock_session.execute.return_value = mock_res
    mock_session.get.side_effect = fake_get

    mock_exec_result = MagicMock()
    mock_exec_result.scalar_one_or_none.return_value = mock_cfg
    mock_session.execute.return_value = mock_exec_result

    with patch(
        "kanban.ai_config.service.AIProviderConfigService.unwrap_api_key",
        new_callable=AsyncMock,
    ) as mock_unwrap:
        mock_unwrap.return_value = bytearray(b"AQ.mockkey12345678901234567890")

        session_factory = MockSessionFactory(mock_session)
        runner = GateWorkerRunner(session_factory=session_factory, workspace_id=ws_id)  # type: ignore[arg-type]

        event = {
            "execution_id": str(exec_id),
            "hook_id": str(hook_id),
            "agent_definition_id": str(agent_def_id),
            "workspace_id": str(ws_id),
        }

        _ex, _iss, agent_dict, _rc, _mcp = await runner._load_entities(event)  # noqa: SLF001

        assert isinstance(agent_dict, dict)
        assert agent_dict["model"] == "gemini-2.5-flash-lite"
        assert agent_dict["model_identifier"] == "gemini-2.5-flash-lite"
        assert agent_dict["provider_kind"] == "gemini"
        assert agent_dict["system_instructions_md"] == "Evaluate carefully"
        assert agent_dict["mcp_allowed_tools"] == ["read_ticket"]
        assert agent_dict["timeout_ms"] == 20000  # min(20000, 45000)
        assert isinstance(agent_dict["provider"], GeminiProvider)
        assert runner.registry.get("in_app_sdk") is not None


@pytest.mark.asyncio
async def test_gate_worker_runner_load_entities_wires_ollama_and_openai_providers() -> None:  # noqa: PLR0915
    """_load_entities correctly builds Ollama and OpenAI providers and handles unwrap failures."""
    exec_id = uuid.uuid4()
    ws_id = uuid.uuid4()

    mock_exec = MagicMock()
    mock_exec.id = exec_id
    mock_exec.issue_id = uuid.uuid4()
    mock_exec.project_id = uuid.uuid4()
    mock_exec.from_state_id = uuid.uuid4()
    mock_exec.to_state_id = uuid.uuid4()
    mock_exec.invoking_principal_id = uuid.uuid4()

    # 1. Ollama provider
    mock_agent_ollama = MagicMock()
    mock_agent_ollama.slug = "ollama-agent"
    mock_agent_ollama.harness_kind = "in_app_sdk"
    mock_agent_ollama.provider_kind = "ollama"
    mock_agent_ollama.model_id = "gemma3:4b"
    mock_agent_ollama.timeout_ms = 35000
    mock_agent_ollama.repo_access_mode = "none"
    mock_agent_ollama.cli_binary_allowlist_id = None
    mock_agent_ollama.system_instructions_md = ""
    mock_agent_ollama.mcp_allowed_tools = []

    mock_cfg_ollama = MagicMock(spec=AIProviderConfig)
    mock_cfg_ollama.id = uuid.uuid4()
    mock_cfg_ollama.workspace_id = ws_id
    mock_cfg_ollama.provider_kind = "ollama"
    mock_cfg_ollama.base_url = "http://127.0.0.1:11434"
    mock_cfg_ollama.model_allowlist = ["gemma3:4b"]
    mock_cfg_ollama.settings_json = {"timeout_ms": 30000}
    mock_cfg_ollama.wrapped_api_key = None

    mock_session_ollama = AsyncMock()
    mock_session_ollama.get.return_value = mock_agent_ollama
    mock_result_ollama = MagicMock()
    mock_result_ollama.scalar_one_or_none.return_value = mock_cfg_ollama
    mock_session_ollama.execute.return_value = mock_result_ollama

    runner_ollama = GateWorkerRunner(
        session_factory=MockSessionFactory(mock_session_ollama),  # type: ignore[arg-type]
        workspace_id=ws_id,
    )
    event_ollama = {
        "execution_id": str(exec_id),
        "hook_id": str(uuid.uuid4()),
        "agent_definition_id": str(uuid.uuid4()),
    }
    _ex, _iss, agent_dict_ollama, _rc, _mcp = await runner_ollama._load_entities(event_ollama)  # noqa: SLF001
    assert isinstance(agent_dict_ollama, dict)
    assert isinstance(agent_dict_ollama["provider"], OllamaProvider)
    assert agent_dict_ollama["timeout_ms"] == 30000

    # 2. OpenAI provider with unwrapped key
    mock_agent_openai = MagicMock()
    mock_agent_openai.slug = "openai-agent"
    mock_agent_openai.harness_kind = "in_app_sdk"
    mock_agent_openai.provider_kind = "openai"
    mock_agent_openai.model_id = "gpt-4o-mini"
    mock_agent_openai.timeout_ms = 50000
    mock_agent_openai.repo_access_mode = "none"
    mock_agent_openai.cli_binary_allowlist_id = None
    mock_agent_openai.system_instructions_md = ""
    mock_agent_openai.mcp_allowed_tools = []

    mock_cfg_openai = MagicMock(spec=AIProviderConfig)
    mock_cfg_openai.id = uuid.uuid4()
    mock_cfg_openai.workspace_id = ws_id
    mock_cfg_openai.provider_kind = "openai"
    mock_cfg_openai.base_url = "https://api.openai.com/v1"
    mock_cfg_openai.model_allowlist = ["gpt-4o-mini"]
    mock_cfg_openai.settings_json = {"timeout_ms": 40000}
    mock_cfg_openai.wrapped_api_key = b"wrapped_secret_bytes"
    mock_cfg_openai.residency_tier = "openai-zdr-us"

    mock_session_openai = AsyncMock()
    mock_session_openai.get.return_value = mock_agent_openai
    mock_result_openai = MagicMock()
    mock_result_openai.scalar_one_or_none.return_value = mock_cfg_openai
    mock_session_openai.execute.return_value = mock_result_openai

    with patch(
        "kanban.ai_config.service.AIProviderConfigService.unwrap_api_key",
        return_value=b"sk-test-openai-key-valid-12345",
    ):
        runner_openai = GateWorkerRunner(
            session_factory=MockSessionFactory(mock_session_openai),  # type: ignore[arg-type]
            workspace_id=ws_id,
        )
        event_openai = {
            "execution_id": str(exec_id),
            "hook_id": str(uuid.uuid4()),
            "agent_definition_id": str(uuid.uuid4()),
        }
        _ex, _iss, agent_dict_openai, _rc, _mcp = await runner_openai._load_entities(event_openai)  # noqa: SLF001
        assert isinstance(agent_dict_openai, dict)
        assert isinstance(agent_dict_openai["provider"], OpenAIProvider)
        assert agent_dict_openai["timeout_ms"] == 40000

    # 3. OpenAI provider with corrupted key unwrap failure handled gracefully
    with patch(
        "kanban.ai_config.service.AIProviderConfigService.unwrap_api_key",
        side_effect=ValueError("Corrupted key envelope"),
    ):
        runner_openai_fail = GateWorkerRunner(
            session_factory=MockSessionFactory(mock_session_openai),  # type: ignore[arg-type]
            workspace_id=ws_id,
        )
        event_openai_fail = {
            "execution_id": str(exec_id),
            "hook_id": str(uuid.uuid4()),
            "agent_definition_id": str(uuid.uuid4()),
        }
        _ex, _iss, agent_dict_openai_fail, _rc, _mcp = await runner_openai_fail._load_entities(  # noqa: SLF001
            event_openai_fail
        )
        assert isinstance(agent_dict_openai_fail, dict)
        assert agent_dict_openai_fail.get("provider") is None
        assert agent_dict_openai_fail["timeout_ms"] == 40000


@pytest.mark.asyncio
async def test_gate_worker_fail_closed_on_provider_timeout() -> None:
    """GateWorker fails closed with GATE_TIMEOUT when provider raises ProviderTimeout."""
    mock_coordinator = AsyncMock()
    registry = HarnessRegistry()

    class TimingOutHarness:
        async def run(self, _ctx: object, _agent_def: object) -> bytes:
            msg = "Upstream request timed out: deadline breached"
            raise ProviderTimeout(msg, code="TIMEOUT")

    registry.register("in_app_sdk", TimingOutHarness())

    worker = GateWorker(registry=registry, coordinator=mock_coordinator)

    event = {
        "execution_id": "0196ed40-7b2a-7000-8000-112233445566",
        "hook_id": "0196ed40-7b2a-7000-8000-223344556677",
        "harness_kind": "in_app_sdk",
        "timeout_ms": 5000,
        "to_state": "Done",
    }

    await worker.handle_dispatch(event)

    mock_coordinator.record_failure.assert_called_once_with(
        "0196ed40-7b2a-7000-8000-112233445566",
        "0196ed40-7b2a-7000-8000-223344556677",
        "GATE_TIMEOUT",
    )


@pytest.mark.asyncio
async def test_gate_worker_runner_resolve_workspace_and_admin_branches() -> None:
    """_resolve_workspace_and_admin handles preset, no-session-factory, and engine queries."""
    # 1. Preset ws and admin
    ws_preset = uuid.uuid4()
    admin_preset = uuid.uuid4()
    r1 = GateWorkerRunner(workspace_id=ws_preset, admin_principal_id=admin_preset)
    assert await r1._resolve_workspace_and_admin() == (ws_preset, admin_preset)  # noqa: SLF001

    # 2. No session factory
    r2 = GateWorkerRunner(session_factory=None)
    assert await r2._resolve_workspace_and_admin() == (None, None)  # noqa: SLF001

    # 3. Engine query execution
    mock_conn = AsyncMock()
    mock_res_ws = MagicMock()
    mock_res_ws.scalar.return_value = ws_preset
    mock_res_admin = MagicMock()
    mock_res_admin.first.return_value = (admin_preset,)

    mock_conn.execute.side_effect = [mock_res_ws, mock_res_admin]

    mock_engine = MagicMock()

    class FakeConnContext:
        async def __aenter__(self) -> AsyncMock:
            return mock_conn

        async def __aexit__(self, *args: object) -> None:
            pass

    mock_engine.connect.return_value = FakeConnContext()

    mock_sf = MagicMock()
    mock_sf.engine = mock_engine
    r3 = GateWorkerRunner(session_factory=mock_sf)
    resolved_ws, resolved_admin = await r3._resolve_workspace_and_admin()  # noqa: SLF001
    assert resolved_ws == ws_preset
    assert resolved_admin == admin_preset

    # 4. Engine exception handled cleanly
    mock_conn_err = AsyncMock()
    mock_conn_err.execute.side_effect = RuntimeError("DB connection error")
    mock_engine_err = MagicMock()

    class FakeConnContextErr:
        async def __aenter__(self) -> AsyncMock:
            return mock_conn_err

        async def __aexit__(self, *args: object) -> None:
            pass

    mock_engine_err.connect.return_value = FakeConnContextErr()
    mock_sf_err = MagicMock()
    mock_sf_err.engine = mock_engine_err
    r4 = GateWorkerRunner(session_factory=mock_sf_err)
    assert await r4._resolve_workspace_and_admin() == (None, None)  # noqa: SLF001


@pytest.mark.asyncio
async def test_gate_worker_runner_record_decision_no_sf() -> None:
    """record_decision returns early when session_factory is None."""
    r = GateWorkerRunner(session_factory=None)
    await r.record_decision("exec", "hook", "decision")


@pytest.mark.asyncio
async def test_gate_worker_runner_poll_once_no_sf_and_active_skip() -> None:
    """poll_once returns 0 with no session factory and skips active invocations."""
    r_no_sf = GateWorkerRunner(session_factory=None)
    assert await r_no_sf.poll_once() == 0

    inv_id = uuid.uuid4()
    exec_id = uuid.uuid4()
    hook_id = uuid.uuid4()

    mock_inv = MagicMock()
    mock_inv.id = inv_id
    mock_inv.execution_id = exec_id
    mock_inv.hook_id = hook_id
    mock_inv.status = "running"
    mock_inv.hook_kind = "agent_interceptor"
    mock_inv.started_at = dt.datetime.now(dt.UTC) - dt.timedelta(seconds=120)
    past_iso = (dt.datetime.now(dt.UTC) - dt.timedelta(seconds=10)).isoformat()
    mock_inv.output_json = {"deadline_at": past_iso}
    mock_inv.deadline_at = None

    mock_session = AsyncMock()
    mock_execute_res = MagicMock()
    mock_execute_res.scalars.return_value.all.return_value = [mock_inv]
    mock_session.execute.return_value = mock_execute_res

    sf = MockSessionFactory(mock_session)
    runner = GateWorkerRunner(session_factory=sf)  # type: ignore[arg-type]
    runner._active_invocations.add(inv_id)  # noqa: SLF001

    handled = await runner.poll_once()
    assert handled == 0


@pytest.mark.asyncio
async def test_gate_worker_runner_additional_branches() -> None:  # noqa: PLR0915
    """Cover remaining runner branches: dummy fixture, unknown p_kind, and sweep."""
    # 1. _load_entities with dummy fixture
    exec_id = uuid.uuid4()
    hook_id = uuid.uuid4()
    agent_id = uuid.uuid4()
    mock_exec = MagicMock()
    mock_exec.id = exec_id
    mock_exec.issue_id = uuid.uuid4()
    mock_exec.project_id = uuid.uuid4()
    mock_exec.from_state_id = uuid.uuid4()
    mock_exec.to_state_id = uuid.uuid4()
    mock_exec.invoking_principal_id = uuid.uuid4()

    mock_hook = MagicMock()
    mock_hook.agent_definition_id = agent_id
    mock_hook.allowed_mutable_fields = ()

    mock_agent = MagicMock()
    mock_agent.slug = "fixture-agent"
    mock_agent.harness_kind = "fixture"
    mock_agent.timeout_ms = 10000
    mock_agent.repo_access_mode = "read-only"
    mock_agent.provider_kind = "ollama"

    mock_prov = MagicMock()
    mock_prov.base_url = "http://fixture-llm"
    mock_prov.provider_kind = "ollama"

    entity_map: dict[type, Any] = {
        WorkflowTransitionExecution: mock_exec,
        WorkflowTransitionHook: mock_hook,
        AgentDefinition: mock_agent,
        Issue: MagicMock(
            id=mock_exec.issue_id, sequence_id=1, summary="S", description_markdown="D"
        ),
        Project: MagicMock(identifier="PRJ"),
        WorkflowState: MagicMock(name="Done"),
    }

    mock_session = AsyncMock()
    mock_res_prov = MagicMock()
    mock_res_prov.scalar_one_or_none.return_value = mock_prov
    mock_session.execute.return_value = mock_res_prov

    async def fake_get(model_cls: type, _key: uuid.UUID) -> object:
        return entity_map.get(model_cls)

    mock_session.get.side_effect = fake_get
    sf = MockSessionFactory(mock_session)
    runner = GateWorkerRunner(session_factory=sf)  # type: ignore[arg-type]

    evt = {
        "execution_id": str(exec_id),
        "hook_id": str(hook_id),
        "agent_definition_id": str(agent_id),
    }
    _e_dict, _i_dict, a_dict, _, _ = await runner._load_entities(evt)  # noqa: SLF001
    assert isinstance(a_dict, dict)
    assert a_dict["slug"] == "fixture-agent"
    assert a_dict.get("provider") is None  # Skipped because is_dummy_fixture

    # 2. _load_entities with unknown provider kind (hits exception logger branch)
    mock_agent.harness_kind = "in_app_sdk"
    mock_prov.base_url = "http://custom-url"
    mock_prov.provider_kind = "unsupported_unknown_kind"
    mock_prov.dek_kid = None
    mock_prov.__dict__["wrapped_api_key"] = None
    mock_prov.settings_json = {"timeout_ms": 15000}

    _e2, _i2, a_dict2, _, _ = await runner._load_entities(evt)  # noqa: SLF001
    assert isinstance(a_dict2, dict)
    assert a_dict2.get("provider") is None  # Unknown kind caught and live_provider is None

    # 3. poll_once with invalid deadline string and sweep
    inv_id = uuid.uuid4()
    mock_inv = MagicMock()
    mock_inv.id = inv_id
    mock_inv.execution_id = exec_id
    mock_inv.hook_id = hook_id
    mock_inv.status = "running"
    mock_inv.hook_kind = "agent_interceptor"
    mock_inv.started_at = dt.datetime.now(dt.UTC) - dt.timedelta(seconds=120)
    mock_inv.output_json = {"deadline_at": "not-a-valid-iso-date"}
    mock_inv.deadline_at = None

    mock_agent_def = MagicMock()
    mock_agent_def.principal_id = uuid.uuid4()
    mock_agent_def.timeout_ms = 50000
    mock_agent_def.provider_kind = "ollama"

    mock_hook_rec = MagicMock()
    mock_hook_rec.agent_definition_id = agent_id

    async def fake_get_poll(model_cls: type, _key: uuid.UUID) -> object:
        if model_cls == WorkflowTransitionHook:
            return mock_hook_rec
        if model_cls == AgentDefinition:
            return mock_agent_def
        return None

    mock_session_poll = AsyncMock()
    mock_session_poll.get.side_effect = fake_get_poll

    mock_sweep_res = MagicMock()
    mock_sweep_res.scalars.return_value.all.return_value = [mock_inv]

    mock_prov_config = MagicMock()
    mock_prov_config.settings_json = {"timeout_ms": 10000}
    mock_prov_res = MagicMock()
    mock_prov_res.scalar_one_or_none.return_value = mock_prov_config

    mock_session_poll.execute.side_effect = [mock_sweep_res, mock_prov_res]

    sf_poll = MockSessionFactory(mock_session_poll)
    runner_poll = GateWorkerRunner(session_factory=sf_poll)  # type: ignore[arg-type]
    runner_poll.record_failure = AsyncMock()  # type: ignore[method-assign]

    handled = await runner_poll.poll_once()
    assert handled == 1

    # 4. poll_once with record_failure exception and dispatch exception
    runner_err = GateWorkerRunner(session_factory=sf_poll)  # type: ignore[arg-type]
    runner_err.record_failure = AsyncMock(side_effect=RuntimeError("timeout write failure"))  # type: ignore[method-assign]
    mock_session_poll.execute.side_effect = [mock_sweep_res, mock_prov_res]
    assert await runner_err.poll_once() == 0  # Exception caught and logged

    # Active candidate dispatch error
    mock_inv_active = MagicMock()
    mock_inv_active.id = uuid.uuid4()
    mock_inv_active.execution_id = exec_id
    mock_inv_active.hook_id = hook_id
    mock_inv_active.status = "running"
    mock_inv_active.hook_kind = "agent_interceptor"
    mock_inv_active.started_at = dt.datetime.now(dt.UTC)
    mock_inv_active.deadline_at = dt.datetime.now(dt.UTC) + dt.timedelta(seconds=60)
    mock_inv_active.output_json = None

    mock_sweep_active = MagicMock()
    mock_sweep_active.scalars.return_value.all.return_value = [mock_inv_active]
    mock_session_active = AsyncMock()
    mock_session_active.execute.return_value = mock_sweep_active
    sf_active = MockSessionFactory(mock_session_active)
    runner_active = GateWorkerRunner(session_factory=sf_active)  # type: ignore[arg-type]
    runner_active.worker.handle_dispatch = AsyncMock(side_effect=RuntimeError("dispatch boom"))  # type: ignore[method-assign]
    assert await runner_active.poll_once() == 0


@pytest.mark.asyncio
async def test_gate_runner_record_transcript_and_alias() -> None:
    """GateRunner alias and record_transcript delegate to GateCoordinator inside admin session."""
    from agent.gates.runner import GateRunner  # noqa: PLC0415

    assert GateRunner is GateWorkerRunner

    # 1. No session factory -> no-op
    runner_no_sf = GateRunner(session_factory=None)
    await runner_no_sf.record_transcript(uuid.uuid4(), uuid.uuid4(), {"turn_count": 1})

    # 2. Empty execution_id -> no-op
    mock_session = AsyncMock()
    runner = GateRunner(
        session_factory=MockSessionFactory(mock_session),  # type: ignore[arg-type]
        workspace_id=uuid.uuid4(),
        admin_principal_id=uuid.uuid4(),
    )
    await runner.record_transcript("", uuid.uuid4(), {"turn_count": 1})
    mock_session.commit.assert_not_awaited()

    # 3. Valid UUIDs -> delegates to GateCoordinator.record_transcript and commits
    exec_id = uuid.uuid4()
    hook_id = uuid.uuid4()
    transcript_payload = {"tool_call_count": 3, "duration_ms": 42}
    with patch("agent.gates.runner.GateCoordinator") as mock_coord_cls:
        mock_coord_cls.record_transcript = AsyncMock()
        await runner.record_transcript(str(exec_id), str(hook_id), transcript_payload)
        mock_coord_cls.record_transcript.assert_awaited_once_with(
            session=mock_session,
            execution_id=exec_id,
            hook_id=hook_id,
            transcript_fields=transcript_payload,
        )
        mock_session.commit.assert_awaited_once()


def _seed_bare_service_repo(tmp_path: Any) -> tuple[Any, str]:  # noqa: ANN401
    """Create a bare git repo containing src/service.py and return (bare_path, head_sha)."""
    import subprocess  # noqa: PLC0415
    from pathlib import Path  # noqa: PLC0415

    work = Path(tmp_path) / "work"
    work.mkdir()

    def _git(*args: str) -> str:
        return subprocess.run(
            ["git", *args],
            cwd=work,
            check=True,
            capture_output=True,
            text=True,
        ).stdout.strip()

    _git("init")
    _git("config", "user.name", "Tester")
    _git("config", "user.email", "tester@example.com")
    _git("config", "commit.gpgsign", "false")
    (work / "src").mkdir()
    (work / "src" / "service.py").write_text("def ok(): return True\n", encoding="utf-8")
    _git("add", ".")
    _git("commit", "-m", "init")
    head_sha = _git("rev-parse", "HEAD")
    bare = Path(tmp_path) / "repo.git"
    subprocess.run(
        ["git", "clone", "--bare", str(work), str(bare)],
        check=True,
        capture_output=True,
    )
    return bare, head_sha


def _build_two_tool_provider() -> object:
    """Build a ToolCallingProvider executing two repo tools before FINAL VERDICT TURN."""
    import json  # noqa: PLC0415

    from agent.providers.base import (  # noqa: PLC0415
        ChatMessage,
        ChatToolCall,
        ChatTurnRequest,
        ChatTurnResponse,
    )

    class _ToolLoopProvider:
        def __init__(self) -> None:
            self.calls = 0

        async def chat_turn(self, req: ChatTurnRequest) -> ChatTurnResponse:
            self.calls += 1
            if req.response_model is not None:
                raw = json.dumps(
                    {
                        "decision": "approve",
                        "reason_markdown": (
                            "Forensically inspected src/service.py via repo_read_file and "
                            "verified all Definition of Done clauses and negative boundaries "
                            "with zero unresolved defects."
                        ),
                        "grade": "A",
                        "cited_files": ["src/service.py"],
                        "dod_checks": [
                            "DoD 1: Primary service logic verified in src/service.py -> PASS"
                        ],
                        "adversarial_checks": [
                            "Checked src/service.py for fail-open paths and verified clean behavior"
                        ],
                    }
                )
                return ChatTurnResponse(
                    message=ChatMessage(role="assistant", content=raw),
                    raw_content=raw,
                    done_reason="stop",
                    ttft_ms=2.0,
                    total_latency_ms=5.0,
                    prompt_tokens=30,
                    completion_tokens=15,
                )
            if self.calls == 1:
                return ChatTurnResponse(
                    message=ChatMessage(
                        role="assistant",
                        content="",
                        tool_calls=(
                            ChatToolCall(id="tc-1", name="repo_tree", arguments={"path": "src"}),
                            ChatToolCall(
                                id="tc-2",
                                name="repo_read_file",
                                arguments={"path": "src/service.py"},
                            ),
                        ),
                    ),
                    raw_content="",
                    done_reason="tool_calls",
                    ttft_ms=2.0,
                    total_latency_ms=4.0,
                    prompt_tokens=20,
                    completion_tokens=10,
                )
            return ChatTurnResponse(
                message=ChatMessage(role="assistant", content="All checks verified."),
                raw_content="All checks verified.",
                done_reason="stop",
                ttft_ms=1.0,
                total_latency_ms=2.0,
                prompt_tokens=10,
                completion_tokens=5,
            )

    return _ToolLoopProvider()


@pytest.mark.asyncio
async def test_gate_runner_persists_workflow_gate_transcript_after_in_app_sdk_loop(
    tmp_path: Any,  # noqa: ANN401
) -> None:
    """Case 1: GateRunner persists WorkflowGateTranscript with tool_call_count and latency > 0."""
    from agent.context.transition_context import RepoContext  # noqa: PLC0415
    from agent.gates.runner import GateRunner  # noqa: PLC0415
    from agent.harnesses.in_app_sdk import InAppSdkHarness  # noqa: PLC0415
    from database.models.workflow import WorkflowGateTranscript  # noqa: PLC0415

    bare, head_sha = _seed_bare_service_repo(tmp_path)
    ws_id, proj_id, issue_id = uuid.uuid4(), uuid.uuid4(), uuid.uuid4()
    exec_id, hook_id, inv_id = uuid.uuid4(), uuid.uuid4(), uuid.uuid4()

    mock_exec = MagicMock(id=exec_id, workspace_id=ws_id, project_id=proj_id, issue_id=issue_id)
    mock_hook = MagicMock(id=hook_id, name="reality-checker", hook_kind="agent_interceptor")
    mock_inv = MagicMock(id=inv_id, workspace_id=ws_id, execution_id=exec_id)

    added_rows: list[object] = []
    mock_session = AsyncMock()
    entity_lookup = {
        WorkflowTransitionExecution: mock_exec,
        WorkflowTransitionHook: mock_hook,
    }
    mock_session.get.side_effect = lambda cls, _k: entity_lookup.get(cls)
    inv_res = MagicMock()
    inv_res.scalar_one_or_none.side_effect = [mock_inv, mock_inv, None]
    mock_session.execute.return_value = inv_res
    mock_session.add = added_rows.append

    registry = HarnessRegistry(auto_register_defaults=False)
    registry.register("in_app_sdk", InAppSdkHarness(provider=_build_two_tool_provider()))  # type: ignore[arg-type]

    runner = GateRunner(
        session_factory=MockSessionFactory(mock_session),  # type: ignore[arg-type]
        harness_registry=registry,
        workspace_id=ws_id,
        admin_principal_id=uuid.uuid4(),
    )
    recorded_decisions: list[object] = []

    async def _capture_decision(_exec: object, _hook: object, decision: object) -> None:
        recorded_decisions.append(decision)

    async def _entity_loader(_evt: object) -> tuple[object, object, object, object, object]:
        return (
            {
                "id": str(exec_id),
                "project_key": "KAN",
                "from_state": "In Review",
                "to_state": "Done",
                "actor": "@reviewer",
                "allowed_mutable_fields": ("labels",),
            },
            {"key": "KAN-593", "summary": "Transcript persistence", "description_markdown": "Ok"},
            {
                "slug": "reality-checker",
                "harness_kind": "in_app_sdk",
                "timeout_ms": 30_000,
                "repo_access_mode": "read-only",
            },
            RepoContext(head_commit=head_sha, mirror_path=bare),
            None,
        )

    runner.worker._entity_loader = _entity_loader  # noqa: SLF001
    with patch.object(runner, "record_decision", side_effect=_capture_decision):
        await runner.worker.handle_dispatch(
            {"execution_id": str(exec_id), "hook_id": str(hook_id), "harness_kind": "in_app_sdk"}
        )

    transcripts = [r for r in added_rows if isinstance(r, WorkflowGateTranscript)]
    assert len(transcripts) == 1
    tr = transcripts[0]
    assert tr.execution_id == exec_id
    assert tr.invocation_id == inv_id
    assert tr.hook_id == hook_id
    assert tr.tool_call_count == 2
    assert tr.duration_ms is not None
    assert tr.duration_ms > 0
    assert tr.outcome_status == "approved"
    assert tr.is_partial is False
    assert len(tr.tool_calls_json) == 2
    assert len(recorded_decisions) == 1
    assert getattr(recorded_decisions[0], "latency_ms", 0) > 0
    mock_session.commit.assert_awaited_once()


@pytest.mark.asyncio
async def test_load_entities_loads_work_completed_verification_proof() -> None:
    """_load_entities loads WORK_COMPLETED verification_proof on Done transitions."""
    from database.models.activity import ActivityRecord  # noqa: PLC0415

    exec_id, hook_id, agent_def_id = uuid.uuid4(), uuid.uuid4(), uuid.uuid4()
    issue_id, proj_id = uuid.uuid4(), uuid.uuid4()
    proof_payload = {
        "qa_dir": "docs/qa/KAN-593",
        "artifacts": ["docs/qa/KAN-593/unit-test-results.txt"],
        "reality_checker": {
            "verdict": "READY",
            "grade": "A",
            "report_path": "docs/qa/KAN-593/reality-checker-report.md",
        },
        "ci_run_url": "https://github.com/ThumbsUp-HQ/kanban/actions/runs/1",
    }
    mock_act = MagicMock(spec=ActivityRecord)
    mock_act.event_type = "WORK_COMPLETED"
    mock_act.encryption_ver = 0
    mock_act.payload = proof_payload

    entity_map: dict[object, object] = {
        WorkflowTransitionExecution: MagicMock(
            id=exec_id,
            issue_id=issue_id,
            project_id=proj_id,
            from_state_id=uuid.uuid4(),
            to_state_id=uuid.uuid4(),
            invoking_principal_id=uuid.uuid4(),
        ),
        WorkflowTransitionHook: MagicMock(
            agent_definition_id=agent_def_id,
            allowed_mutable_fields=("labels",),
        ),
        AgentDefinition: MagicMock(
            slug="rc",
            harness_kind="in_app_sdk",
            timeout_ms=60_000,
            repo_access_mode="none",
            cli_binary_allowlist_id=None,
            model_id=None,
            provider_kind=None,
            system_instructions_md="",
            mcp_allowed_tools=[],
        ),
        Issue: MagicMock(
            id=issue_id,
            sequence_id=593,
            summary="Proof check",
            description_markdown="Desc",
        ),
        Project: MagicMock(identifier="KAN"),
        WorkflowState: MagicMock(name="Done", state_group="completed"),
    }
    comments_res = MagicMock()
    comments_res.scalars.return_value.all.return_value = []
    act_res = MagicMock()
    act_res.scalar_one_or_none.return_value = mock_act

    mock_session = AsyncMock()
    mock_session.get.side_effect = lambda cls, _k: entity_map.get(cls)
    mock_session.execute.side_effect = [comments_res, act_res]

    runner = GateWorkerRunner(
        session_factory=MockSessionFactory(mock_session),  # type: ignore[arg-type]
    )
    exec_dict, _iss, agent_dict, _rc, _mcp = await runner._load_entities(  # noqa: SLF001
        {"execution_id": str(exec_id), "hook_id": str(hook_id)}
    )
    assert isinstance(exec_dict, dict)
    assert isinstance(agent_dict, dict)
    assert exec_dict["verification_proof"] == proof_payload
    assert agent_dict["verification_proof"] == proof_payload
    assert agent_dict["to_state_group"] == "completed"


@pytest.mark.asyncio
async def test_load_latest_verification_proof_edge_branches() -> None:
    """Cover _load_latest_verification_proof encryption, error, and fallback paths."""
    from database.models.activity import ActivityRecord  # noqa: PLC0415

    uid = uuid.uuid4()
    bad_sess = AsyncMock()
    bad_sess.execute.side_effect = RuntimeError("db down")
    from agent.gates.runner import _coerce_uuid, _load_latest_verification_proof  # noqa: PLC0415

    assert _coerce_uuid(None) is None
    assert _coerce_uuid("  ") is None
    assert _coerce_uuid(uid) == uid
    assert await _load_latest_verification_proof(bad_sess, uid) is None

    non_proof_row = MagicMock(spec=ActivityRecord)
    non_proof_row.event_type = "WORK_COMPLETED"
    non_proof_row.encryption_ver = 0
    non_proof_row.payload = {"unrelated": True}
    res_non = MagicMock()
    res_non.scalar_one_or_none.return_value = non_proof_row
    sess_non = AsyncMock()
    sess_non.execute.return_value = res_non
    assert await _load_latest_verification_proof(sess_non, uid) is None

    enc_row = MagicMock(spec=ActivityRecord)
    enc_row.id = uuid.uuid4()
    enc_row.event_type = "WORK_COMPLETED"
    enc_row.encryption_ver = 1
    res_enc = MagicMock()
    res_enc.scalar_one_or_none.side_effect = [enc_row, MagicMock()]
    sess_enc = AsyncMock()
    sess_enc.execute.return_value = res_enc
    with patch(
        "kanban.services.crypto_shred.unwrap_activity_payload",
        return_value={"qa_dir": "docs/qa/KAN-1"},
    ):
        assert await _load_latest_verification_proof(sess_enc, uid) == {"qa_dir": "docs/qa/KAN-1"}

    res_enc.scalar_one_or_none.side_effect = [enc_row, MagicMock()]
    with patch(
        "kanban.services.crypto_shred.unwrap_activity_payload",
        side_effect=ValueError("bad key"),
    ):
        assert await _load_latest_verification_proof(sess_enc, uid) is None


@pytest.mark.asyncio
async def test_load_latest_verification_proof_pending_complete_work() -> None:
    """Pending complete_work execution supersedes stale WORK_COMPLETED proof."""
    from agent.gates.runner import _load_latest_verification_proof  # noqa: PLC0415
    from database.models.activity import ActivityRecord  # noqa: PLC0415
    from database.models.workflow import WorkflowTransitionExecution  # noqa: PLC0415

    uid = uuid.uuid4()
    pending_proof = {
        "qa_dir": "docs/qa/KAN-921",
        "artifacts": ["docs/qa/KAN-921/unit-test-results.txt"],
    }
    stale_act = MagicMock(spec=ActivityRecord)
    stale_act.event_type = "WORK_COMPLETED"
    stale_act.encryption_ver = 0
    stale_act.payload = {"qa_dir": "docs/qa/STALE"}

    pending_exec = MagicMock(spec=WorkflowTransitionExecution)
    pending_exec.verdict_json = {
        "pending_complete_work": True,
        "verification_proof": pending_proof,
    }

    res_act_stale = MagicMock()
    res_act_stale.scalar_one_or_none.return_value = stale_act
    res_pending = MagicMock()
    res_pending.scalar_one_or_none.return_value = pending_exec

    sess_pending = AsyncMock()
    sess_pending.execute.side_effect = [res_act_stale, res_pending]
    assert await _load_latest_verification_proof(sess_pending, uid) == pending_proof

    # Empty pending proof returns None instead of falling back to stale WORK_COMPLETED
    empty_pending_exec = MagicMock(spec=WorkflowTransitionExecution)
    empty_pending_exec.verdict_json = {"pending_complete_work": True, "verification_proof": {}}
    res_empty_pending = MagicMock()
    res_empty_pending.scalar_one_or_none.return_value = empty_pending_exec
    sess_empty = AsyncMock()
    sess_empty.execute.side_effect = [res_act_stale, res_empty_pending]
    assert await _load_latest_verification_proof(sess_empty, uid) is None


@pytest.mark.asyncio
async def test_worker_helpers_and_payload_proof_fallback() -> None:
    """Cover GateWorker helper edge branches and payload verification_proof fallback."""
    from dataclasses import replace  # noqa: PLC0415

    from agent.gates.worker import (  # noqa: PLC0415
        _accepts_detail,
        _attach_verification_proof,
        _with_effective_latency,
    )
    from kanban.workflows.gate_types import GateDecision  # noqa: PLC0415

    assert _accepts_detail(123) is False  # type: ignore[arg-type]
    assert _attach_verification_proof("obj", {}, {}, {}) == "obj"
    assert _attach_verification_proof({}, {"verification_proof": {"a": 1}}, {}, {}) == {
        "verification_proof": {"a": 1}
    }
    assert _attach_verification_proof({}, {}, {}, {}) == {}

    dec_nonzero = GateDecision(decision="approve", reason_markdown="ok", latency_ms=25)
    assert _with_effective_latency(dec_nonzero, None, 10).latency_ms == 25
    dec_zero = replace(dec_nonzero, latency_ms=0)
    assert _with_effective_latency(dec_zero, None, 12).latency_ms == 12

    w = GateWorker(registry=HarnessRegistry(auto_register_defaults=False), coordinator=None)
    await w._persist_ctx_transcript("e", "h", object(), "approved", is_partial=False)  # noqa: SLF001

    exec_id = uuid.uuid4()
    mock_exec = MagicMock(
        id=exec_id,
        issue_id=None,
        project_id=uuid.uuid4(),
        from_state_id=uuid.uuid4(),
        to_state_id=uuid.uuid4(),
        invoking_principal_id=uuid.uuid4(),
    )
    mock_to = MagicMock()
    mock_to.name = "Done"
    mock_to.state_group = "completed"
    sess_fb = AsyncMock()
    sess_fb.get.side_effect = lambda cls, _k: (
        mock_exec
        if cls is WorkflowTransitionExecution
        else (mock_to if cls is WorkflowState else None)
    )
    runner_fb = GateWorkerRunner(session_factory=MockSessionFactory(sess_fb))  # type: ignore[arg-type]
    fb_proof = {"qa_dir": "docs/qa/KAN-593"}
    ed, _id, ad, _rc, _mcp = await runner_fb._load_entities(  # noqa: SLF001
        {"execution_id": str(exec_id), "verification_proof": fb_proof}
    )
    assert isinstance(ed, dict)
    assert isinstance(ad, dict)
    assert ed["verification_proof"] == fb_proof
    assert ad["verification_proof"] == fb_proof

    # Cover remaining GateWorker branches: legacy_append=False, invalid timeout, ImportErrors
    failures_recorded: list[tuple[object, ...]] = []

    class _SyncDetailCoord:
        def record_failure(
            self, ex_id: object, hk_id: object, code: str, *, detail: str | None = None
        ) -> None:
            failures_recorded.append((ex_id, hk_id, code, detail))

    w_detail = GateWorker(
        registry=HarnessRegistry(auto_register_defaults=False),
        coordinator=_SyncDetailCoord(),
    )
    await w_detail._record_failure(  # noqa: SLF001
        "ex-1", "hk-1", "ERR_CODE", RuntimeError("boom"), legacy_append=False
    )
    assert failures_recorded[-1] == ("ex-1", "hk-1", "ERR_CODE", "boom")

    class _BadTimeoutHarness:
        async def run(self, _ctx: object, _ag: object) -> bytes:
            return b"not-json"

    reg_bad_to = HarnessRegistry(auto_register_defaults=False)
    reg_bad_to.register("cli_pipe", _BadTimeoutHarness())
    w_bad_to = GateWorker(registry=reg_bad_to, coordinator=_SyncDetailCoord())
    await w_bad_to.handle_dispatch(
        {
            "execution_id": "",
            "hook_id": "hk-2",
            "execution": {"id": "exec-from-obj"},
            "agent_def": {"slug": "s", "harness_kind": "cli_pipe", "timeout_ms": "not-an-int"},
        }
    )
    assert len(failures_recorded) == 2
    latest_failure: tuple[object, ...] = failures_recorded[1]
    assert latest_failure[0] == "exec-from-obj"
    assert latest_failure[2] == "VERDICT_MALFORMED"

    with patch.dict(
        "sys.modules",
        {"agent.runners.cli_pipe": None, "agent.harnesses.remote_runner": None},
    ):
        reg_missing = HarnessRegistry(register_defaults=True)
        assert reg_missing.get("cli_pipe") is None
        assert reg_missing.get("remote_runner") is None


@pytest.mark.asyncio
async def test_gate_worker_runner_principal_fallback() -> None:
    """Verify start_gate_worker forwards secret pool and _resolve_workspace_and_admin fallback."""
    ws_id = uuid.uuid4()
    rt_id = uuid.uuid4()
    app = MagicMock()
    app.state.db_session_factory = MagicMock()
    secret_sf = MagicMock()
    app.state.agent_runtime_session_factory = secret_sf
    app.state.kek_provider = MagicMock()

    with patch.object(GateWorkerRunner, "run", new=AsyncMock()):
        task, stop_event = await start_gate_worker(app)
        stop_event.set()
        await asyncio.gather(task, return_exceptions=True)

    mock_conn = AsyncMock()
    res_ws = MagicMock()
    res_ws.scalar.return_value = ws_id
    res_no_admin = MagicMock()
    res_no_admin.first.return_value = None
    res_fb = MagicMock()
    res_fb.scalar_one_or_none.return_value = rt_id
    mock_conn.execute.side_effect = [res_ws, res_no_admin, res_fb]

    class _ConnCtx:
        async def __aenter__(self) -> AsyncMock:
            return mock_conn

        async def __aexit__(self, *args: object) -> None:
            pass

    mock_sf = MagicMock()
    mock_sf.engine = MagicMock()
    mock_sf.engine.connect.return_value = _ConnCtx()
    runner = GateWorkerRunner(session_factory=mock_sf, secret_session_factory=secret_sf)
    resolved_ws, resolved_admin = await runner._resolve_workspace_and_admin()  # noqa: SLF001
    assert resolved_ws == ws_id
    assert resolved_admin == rt_id


@pytest.mark.asyncio
async def test_gate_worker_runner_agent_runtime_pool_and_zeroize() -> None:
    """Verify _load_entities forwards secret_session_factory, svc-agent-runtime, and zeroizes."""
    ws_id = uuid.uuid4()
    rt_id = uuid.uuid4()
    secret_sf = MagicMock()
    exec_id = uuid.uuid4()
    hook_id = uuid.uuid4()
    cfg_id = uuid.uuid4()
    agent_def_id = uuid.uuid4()
    mock_exec = MagicMock(
        id=exec_id,
        issue_id=None,
        project_id=uuid.uuid4(),
        from_state_id=uuid.uuid4(),
        to_state_id=uuid.uuid4(),
        invoking_principal_id=uuid.uuid4(),
    )
    mock_hook = MagicMock(
        id=hook_id,
        agent_definition_id=agent_def_id,
        allowed_mutable_fields=(),
    )
    mock_agent = MagicMock(
        slug="live-openai",
        harness_kind="in_app_sdk",
        provider_kind="openai",
        model_id="gpt-4o",
        timeout_ms=30000,
        repo_access_mode="none",
        cli_binary_allowlist_id=None,
        system_instructions_md="Check",
        mcp_allowed_tools=[],
        reality_checker=False,
    )
    mock_cfg = MagicMock(
        spec=AIProviderConfig,
        id=cfg_id,
        workspace_id=ws_id,
        provider_kind="openai",
        base_url="https://api.openai.com/v1",
        is_enabled=True,
        model_allowlist=["gpt-4o"],
        settings_json={},
        dek_kid="kek-v1",
    )
    sess = AsyncMock()
    sess.info = {}
    sess.get.side_effect = lambda cls, _k: (
        mock_exec
        if cls is WorkflowTransitionExecution
        else (
            mock_hook
            if cls is WorkflowTransitionHook
            else (mock_agent if cls is AgentDefinition else None)
        )
    )
    prov_res = MagicMock()
    prov_res.scalar_one_or_none.return_value = mock_cfg
    rt_res = MagicMock()
    rt_res.scalar_one_or_none.return_value = rt_id
    sess.execute.side_effect = [prov_res, rt_res]

    buf = bytearray(b"ephemeral-gate-secret")
    captured_svc_kwargs: list[object] = []
    captured_rls_ctxs: list[object] = []

    class _FakeAIConfigSvc:
        def __init__(self, _s: object, **kw: object) -> None:
            captured_svc_kwargs.append(kw.get("secret_session_factory"))

        async def unwrap_api_key(self, *_a: object, **kw: object) -> bytearray:
            captured_rls_ctxs.append(kw.get("rls_context"))
            return buf

    runner2 = GateWorkerRunner(
        session_factory=MockSessionFactory(sess),  # type: ignore[arg-type]
        secret_session_factory=secret_sf,
        workspace_id=ws_id,
    )
    with (
        patch("kanban.ai_config.service.AIProviderConfigService", _FakeAIConfigSvc),
        patch(
            "agent.providers.registry.build_provider",
            return_value=MagicMock(spec=OpenAIProvider),
        ),
    ):
        _ed, _id, _ad, _rc, _mcp = await runner2._load_entities(  # noqa: SLF001
            {"execution_id": str(exec_id), "hook_id": str(hook_id)}
        )
    assert captured_svc_kwargs == [secret_sf]
    assert len(captured_rls_ctxs) == 1
    assert getattr(captured_rls_ctxs[0], "principal_id", None) == rt_id
    assert buf == bytearray(len(buf))
