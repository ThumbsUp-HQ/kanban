# Copyright 2026 Kanban Platform Contributors
# Apache-2.0 License. See LICENSE for details.
# ruff: noqa: PLR0913, ARG002
"""KAN-551: gate system errors are distinct from QA content vetoes."""

from __future__ import annotations

import uuid
from typing import TYPE_CHECKING, Any

import pytest
from sqlalchemy import select

from agent.context.transition_context import ContextTooLargeError
from agent.gates import worker as worker_mod
from agent.gates.worker import GateWorker, HarnessRegistry
from database.models.issues import Issue, IssueComment
from database.models.workflow import WorkflowHookInvocation
from kanban.tests.workflows.test_async_gate import (
    _get_states,
    create_agent_definition,
    create_agent_hook,
)
from kanban.workflows.async_gate import GateCoordinator, _gate_result_from_row

if TYPE_CHECKING:
    from collections.abc import Awaitable, Callable

    import httpx

    from kanban.tests.api.conftest import ApiEnv, SeededUser

pytestmark = pytest.mark.committed_db

SECRET = "sk-live-secretabcdefghijklmnop1234567890"


async def _pending(
    api_env: ApiEnv,
    make_user: Callable[..., Awaitable[SeededUser]],
    make_project: Callable[..., Awaitable[uuid.UUID]],
    as_principal: Callable[..., httpx.AsyncClient],
    key: str,
    *,
    policy: str = "fail_closed",
    to_name: str = "In Progress",
) -> tuple[uuid.UUID, uuid.UUID, uuid.UUID]:
    admin = await make_user(f"adm_{key.lower()}", workspace_role="WORKSPACE_ADMIN")
    proj_id = await make_project(key, created_by=admin, roles={admin: "PROJECT_ADMIN"})
    client = as_principal(admin)
    states = await _get_states(api_env.seed, proj_id)
    agent_def, _ = await create_agent_definition(
        api_env.seed, api_env.workspace_id, proj_id, slug=f"ag-{key.lower()}"
    )
    hook = await create_agent_hook(
        api_env.seed,
        api_env.workspace_id,
        proj_id,
        agent_def.id,
        to_state_id=states[to_name],
        name="sys_gate",
        failure_policy=policy,
    )
    resp = await client.post(
        f"/api/v1/projects/{key}/issues",
        json={"summary": "S", "description_markdown": "D", "state_id": str(states["Todo"])},
    )
    issue_key = resp.json()["key"]
    issue_id = uuid.UUID(resp.json()["id"])
    t = await client.post(f"/api/v1/issues/{issue_key}/transitions", json={"to_state": to_name})
    assert t.status_code == 202
    return uuid.UUID(t.json()["execution_id"]), hook.id, issue_id


async def _comments(api_env: ApiEnv, issue_id: uuid.UUID) -> list[str]:
    rows = (
        (await api_env.seed.execute(select(IssueComment).where(IssueComment.issue_id == issue_id)))
        .scalars()
        .all()
    )
    return [r.body_markdown for r in rows]


async def test_harness_error_is_system_error_not_veto(
    api_env: ApiEnv,
    make_user: Callable[..., Awaitable[SeededUser]],
    make_project: Callable[..., Awaitable[uuid.UUID]],
    as_principal: Callable[..., httpx.AsyncClient],
) -> None:
    """HARNESS_ERROR with secret detail: error status, scrubbed, no streak, warning comment."""
    exec_id, hook_id, issue_id = await _pending(
        api_env, make_user, make_project, as_principal, "SE1"
    )
    ex = await GateCoordinator.record_failure(
        api_env.seed, exec_id, hook_id, "HARNESS_ERROR", detail=f"boom {SECRET}"
    )
    await api_env.seed.commit()
    inv = (
        await api_env.seed.execute(
            select(WorkflowHookInvocation).where(WorkflowHookInvocation.execution_id == exec_id)
        )
    ).scalar_one()
    assert inv.status == "error"
    assert inv.error_code == "HARNESS_ERROR"
    vj: dict[str, Any] = ex.verdict_json or {}
    assert vj["system_error"] is True
    assert vj["outcome_kind"] == "system_error"
    assert SECRET not in str(vj)
    assert SECRET not in str(inv.output_json)
    res = _gate_result_from_row(exec_id, ex.status, vj)
    assert res["status"] == "failed"
    assert res["verdict"] == "error"
    assert res["system_error"] is True
    assert res["error_code"] == "HARNESS_ERROR"
    issue = (await api_env.seed.execute(select(Issue).where(Issue.id == issue_id))).scalar_one()
    assert issue.rework_rejection_streak == 0
    assert issue.rework_tripped_at is None
    assert issue.pending_transition_exec_id is None
    bodies = await _comments(api_env, issue_id)
    assert len(bodies) == 1
    assert bodies[0].startswith("⚠️🤖")
    assert "vetoed" not in bodies[0]
    assert SECRET not in bodies[0]


async def test_legacy_code_string_is_split(
    api_env: ApiEnv,
    make_user: Callable[..., Awaitable[SeededUser]],
    make_project: Callable[..., Awaitable[uuid.UUID]],
    as_principal: Callable[..., httpx.AsyncClient],
) -> None:
    """A legacy 'HARNESS_ERROR: detail' string yields a short code plus detail."""
    exec_id, hook_id, _ = await _pending(api_env, make_user, make_project, as_principal, "SE2")
    ex = await GateCoordinator.record_failure(
        api_env.seed, exec_id, hook_id, f"HARNESS_ERROR: bad {SECRET}"
    )
    vj: dict[str, Any] = ex.verdict_json or {}
    assert vj["code"] == "HARNESS_ERROR"
    assert "bad" in vj["reason"]
    assert SECRET not in vj["reason"]


async def test_timeout_shape(
    api_env: ApiEnv,
    make_user: Callable[..., Awaitable[SeededUser]],
    make_project: Callable[..., Awaitable[uuid.UUID]],
    as_principal: Callable[..., httpx.AsyncClient],
) -> None:
    """Timeouts stay timed_out and are not system errors."""
    exec_id, hook_id, _ = await _pending(api_env, make_user, make_project, as_principal, "SE3")
    ex = await GateCoordinator.record_failure(api_env.seed, exec_id, hook_id, "GATE_TIMEOUT")
    assert ex.status == "timed_out"
    vj: dict[str, Any] = ex.verdict_json or {}
    assert vj["system_error"] is False
    res = _gate_result_from_row(exec_id, ex.status, vj)
    assert res["status"] == "failed"
    assert res["error_code"] == "GATE_TIMEOUT"
    assert "system_error" not in res


@pytest.mark.parametrize("code", ["VERDICT_NONCE_MISMATCH", "TOOL_NOT_PERMITTED"])
async def test_security_codes_fail_closed_under_fail_open_warn(
    api_env: ApiEnv,
    make_user: Callable[..., Awaitable[SeededUser]],
    make_project: Callable[..., Awaitable[uuid.UUID]],
    as_principal: Callable[..., httpx.AsyncClient],
    code: str,
) -> None:
    """Security codes never auto-approve even with fail_open_warn."""
    exec_id, hook_id, issue_id = await _pending(
        api_env,
        make_user,
        make_project,
        as_principal,
        f"SF{len(code) % 7}",
        policy="fail_open_warn",
    )
    ex = await GateCoordinator.record_failure(api_env.seed, exec_id, hook_id, code)
    await api_env.seed.commit()
    assert ex.status == "rejected"
    issue = (await api_env.seed.execute(select(Issue).where(Issue.id == issue_id))).scalar_one()
    assert issue.pending_transition_exec_id is None


async def test_late_failure_does_not_overwrite_terminal_state(
    api_env: ApiEnv,
    make_user: Callable[..., Awaitable[SeededUser]],
    make_project: Callable[..., Awaitable[uuid.UUID]],
    as_principal: Callable[..., httpx.AsyncClient],
) -> None:
    """A failure after approval or after a prior failure is a no-op."""
    exec_id, hook_id, _ = await _pending(api_env, make_user, make_project, as_principal, "SE4")
    first = await GateCoordinator.record_failure(api_env.seed, exec_id, hook_id, "HARNESS_ERROR")
    await api_env.seed.commit()
    again = await GateCoordinator.record_failure(api_env.seed, exec_id, hook_id, "GATE_TIMEOUT")
    assert again.status == first.status == "rejected"
    assert (again.verdict_json or {})["code"] == "HARNESS_ERROR"


class _Coord:
    def __init__(self) -> None:
        self.calls: list[tuple[Any, ...]] = []

    async def record_failure(
        self, execution_id: object, hook_id: object, code: str, *, detail: str | None = None
    ) -> None:
        self.calls.append((execution_id, hook_id, code, detail))

    async def record_decision(self, *a: object) -> None:  # pragma: no cover
        raise AssertionError


async def test_worker_context_build_failure_and_destroy(monkeypatch: pytest.MonkeyPatch) -> None:
    """ContextTooLargeError becomes CONTEXT_BUILD_FAILED; ctx.destroy runs on later failure."""

    def too_big(*_a: object, **_k: object) -> object:
        msg = f"too large {SECRET}"
        raise ContextTooLargeError(msg)

    monkeypatch.setattr(worker_mod, "build_transition_context", too_big)

    class _H:
        async def run(self, ctx: object, agent_def: object) -> bytes:  # pragma: no cover
            return b""

    reg = HarnessRegistry(register_defaults=False)
    reg.register("cli_pipe", _H())
    coord = _Coord()
    await GateWorker(reg, coord).handle_dispatch(
        {"execution_id": "e1", "hook_id": "h1", "harness_kind": "cli_pipe", "timeout_ms": 5}
    )
    assert coord.calls[0][2] == "CONTEXT_BUILD_FAILED"
    assert SECRET not in (coord.calls[0][3] or "")

    destroyed: list[bool] = []

    class _Ctx:
        def destroy(self) -> None:
            destroyed.append(True)

    monkeypatch.setattr(worker_mod, "build_transition_context", lambda *_a, **_k: _Ctx())

    class _Boom:
        async def run(self, ctx: object, agent_def: object) -> bytes:
            msg = "x"
            raise RuntimeError(msg)

    reg.register("cli_pipe", _Boom())
    await GateWorker(reg, coord).handle_dispatch(
        {"execution_id": "e2", "hook_id": "h2", "harness_kind": "cli_pipe"}
    )
    assert coord.calls[1][2] == "HARNESS_ERROR"
    assert destroyed == [True]
