# Copyright 2026 Kanban Platform Contributors
# Apache-2.0 License. See LICENSE for details.
# ruff: noqa: C901, PLR0912, PLR0915, ANN401
"""RemoteRunnerHarness for transition gate execution over WSS control hub (KB-P5-22a, S14.2)."""

from __future__ import annotations

import asyncio
import base64
import contextlib
import uuid
from typing import TYPE_CHECKING, Any

from agent.gates.worker import Harness, HarnessRegistry
from kanban.agents.cli_policy import assert_runtime_argv
from kanban.runners.hub import (
    RunnerWssHub,
    get_global_hub,
)

if TYPE_CHECKING:
    from agent.context.transition_context import RenderedContext

__all__ = [
    "RemoteRunnerHarness",
    "register_remote_runner_harness",
]


def _hub_tool_events(hub: object, job_id: str) -> list[dict[str, Any]]:
    """Return buffered tool events for ``job_id``; ``[]`` when the hub lacks the getter."""
    getter = getattr(hub, "get_job_tool_events", None)
    if getter is None:
        return []
    return list(getter(job_id))


class RemoteRunnerHarness(Harness):
    """Transition gate execution harness delegating work to remote runner hosts."""

    def __init__(self, hub: RunnerWssHub | None = None) -> None:
        """Initialize with provided RunnerWssHub or default global hub."""
        self._hub = hub

    @property
    def hub(self) -> RunnerWssHub:
        """Return active RunnerWssHub instance."""
        if self._hub is not None:
            return self._hub
        return get_global_hub()

    async def run(
        self,
        ctx: RenderedContext,
        agent_def: object,
        *,
        stop_event: asyncio.Event | None = None,
        execution_mode: str | None = None,
    ) -> bytes:
        """Dispatch transition or validation probe context to remote runner pool."""

        def _get_field(name: str, default: Any = None) -> Any:
            val = (
                agent_def.get(name)
                if isinstance(agent_def, dict)
                else getattr(agent_def, name, None)
            )
            return val if val is not None else default

        resolved_mode = execution_mode or _get_field("execution_mode")
        is_validation_probe = resolved_mode == "validation_probe" or stop_event is not None

        raw_ws = _get_field("workspace_id")
        if raw_ws is None:
            raw_ws = getattr(ctx, "workspace_id", None)
        if raw_ws is None:
            if is_validation_probe:
                ws_err = "workspace_id is required for validation_probe"
                raise ValueError(ws_err)
            workspace_id = uuid.UUID(int=0)
        elif isinstance(raw_ws, uuid.UUID):
            workspace_id = raw_ws
        else:
            workspace_id = uuid.UUID(str(raw_ws))

        pool_slug = _get_field("remote_runner_pool_slug")
        if not pool_slug:
            err_msg = "Agent definition must specify remote_runner_pool_slug"
            raise ValueError(err_msg)

        timeout_ms = _get_field("timeout_ms", 60_000)
        timeout_s = float(timeout_ms) / 1000.0

        cli_binary_id = _get_field("cli_binary_allowlist_id")
        cli_args = _get_field("cli_args_json")
        if cli_args is None:
            cli_args = _get_field("cli_args", [])
        cli_args_list = list(cli_args) if isinstance(cli_args, (list, tuple)) else []
        if cli_binary_id is not None or cli_args_list:
            assert_runtime_argv(
                {"cli_binary_allowlist_id": cli_binary_id, "cli_args_json": cli_args_list}
            )

        mcp_tools = _get_field("mcp_allowed_tools", [])

        agent_spec: dict[str, Any] = {
            "harness_mode": "remote_runner",
            "harness_kind": (
                "cli_pipe"
                if cli_binary_id
                else (
                    _get_field("harness_kind")
                    if _get_field("harness_kind") != "remote_runner"
                    else "in_app_sdk"
                )
            ),
            "provider_kind": _get_field("provider_kind"),
            "model_id": _get_field("model_id"),
            "cli_binary_allowlist_id": cli_binary_id,
            "cli_args": cli_args_list,
            "repo_access_mode": (
                "none" if is_validation_probe else _get_field("repo_access_mode", "none")
            ),
            "repo_slug": _get_field("repo_slug") or "default",
            "mcp_allowed_tools": (
                ["kanban_validation_ping"]
                if is_validation_probe
                else (list(mcp_tools) if isinstance(mcp_tools, (list, tuple)) else [])
            ),
            "system_instructions_md": _get_field("system_instructions_md", ""),
            "timeout_ms": timeout_ms,
        }
        if is_validation_probe:
            agent_spec["execution_mode"] = "validation_probe"

        context_yaml_b64 = base64.b64encode(ctx.yaml_bytes).decode("ascii")
        raw_token = getattr(ctx, "ephemeral_token", None)
        if raw_token:
            if isinstance(raw_token, str):
                ephemeral_token_str = raw_token
            elif isinstance(raw_token, (bytes, bytearray)):
                try:
                    ephemeral_token_str = raw_token.decode("utf-8")
                except UnicodeDecodeError:
                    b64_part = base64.urlsafe_b64encode(raw_token).rstrip(b"=").decode("ascii")
                    ephemeral_token_str = f"kb_agt_eph_{b64_part}"
            else:
                ephemeral_token_str = str(raw_token)
        else:
            ephemeral_token_str = ""

        repo_context = None if is_validation_probe else getattr(ctx, "repo_context", None)
        head_commit = getattr(repo_context, "head_commit", None) if repo_context else None

        execution_id = getattr(ctx, "execution_id", None) or str(uuid.uuid4())
        job_id = f"job-{uuid.uuid4()}"

        job_spec = {
            "job_id": job_id,
            "execution_id": str(execution_id),
            "agent_spec": agent_spec,
            "context_yaml_b64": context_yaml_b64,
            "ephemeral_mcp_token": ephemeral_token_str,
            "head_commit": head_commit,
        }

        collector = getattr(ctx, "transcript_collector", None)
        if collector is not None:
            collector.harness_kind = "remote_runner"
            collector.harness_metadata["pool_slug"] = str(pool_slug)
            collector.harness_metadata["job_id"] = job_id

        try:
            if stop_event is not None:
                dispatch_task = asyncio.create_task(
                    self.hub.dispatch_job(
                        workspace_id=workspace_id,
                        pool_slug=str(pool_slug),
                        job_spec=job_spec,
                        timeout_s=timeout_s,
                    )
                )
                event_task = asyncio.create_task(stop_event.wait())
                done, _ = await asyncio.wait(
                    {dispatch_task, event_task},
                    return_when=asyncio.FIRST_COMPLETED,
                )
                if event_task in done:
                    await self.hub.cancel_job(job_id, reason="validation_canary_satisfied")
                    if not dispatch_task.done():
                        dispatch_task.cancel()
                    with contextlib.suppress(asyncio.CancelledError, Exception):
                        await dispatch_task
                    return b""
                event_task.cancel()
                with contextlib.suppress(asyncio.CancelledError):
                    await event_task
                out_bytes = await dispatch_task
            else:
                out_bytes = await self.hub.dispatch_job(
                    workspace_id=workspace_id,
                    pool_slug=str(pool_slug),
                    job_spec=job_spec,
                    timeout_s=timeout_s,
                )
        except Exception as exc:
            if collector is not None:
                for ev in _hub_tool_events(self.hub, job_id):
                    collector.record_tool_call(
                        call_id=str(ev.get("call_id") or f"remote-{len(collector.tool_calls)}"),
                        turn_index=int(ev.get("turn_index") or 0),
                        tool_name=str(ev.get("tool_name") or "remote_tool"),
                        args=ev.get("args_redacted") or {},
                        output_preview=str(ev.get("output_preview") or ""),
                        output_bytes=int(ev.get("output_bytes") or 0),
                        duration_ms=int(ev.get("duration_ms") or 0),
                        status=str(ev.get("status") or "ok"),
                    )
                collector.set_outcome(
                    "timed_out" if isinstance(exc, TimeoutError) else "error",
                    is_partial=True,
                    error_code=getattr(exc, "code", type(exc).__name__),
                )
            raise

        if collector is not None:
            for ev in _hub_tool_events(self.hub, job_id):
                collector.record_tool_call(
                    call_id=str(ev.get("call_id") or f"remote-{len(collector.tool_calls)}"),
                    turn_index=int(ev.get("turn_index") or 0),
                    tool_name=str(ev.get("tool_name") or "remote_tool"),
                    args=ev.get("args_redacted") or {},
                    output_preview=str(ev.get("output_preview") or ""),
                    output_bytes=int(ev.get("output_bytes") or 0),
                    duration_ms=int(ev.get("duration_ms") or 0),
                    status=str(ev.get("status") or "ok"),
                )
            if out_bytes:
                collector.record_stream("stdout", out_bytes.decode("utf-8", errors="replace"))
            collector.set_outcome("completed", is_partial=False)

        return out_bytes


def register_remote_runner_harness(
    registry: HarnessRegistry,
    hub: RunnerWssHub | None = None,
) -> RemoteRunnerHarness:
    """Register RemoteRunnerHarness under kind name 'remote_runner'."""
    harness = RemoteRunnerHarness(hub=hub)
    registry.register("remote_runner", harness)
    return harness
