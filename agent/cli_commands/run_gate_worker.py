# Copyright 2026 Kanban Platform Contributors
# Apache-2.0 License. See LICENSE for details.
"""CLI subcommand run-gate-worker executing GateWorker via DB or internal HTTP (KAN-45, KAN-611)."""

from __future__ import annotations

import asyncio
import contextlib
import datetime as dt
import json
import logging
import os
import signal
import uuid
from typing import TYPE_CHECKING, Any

import httpx
from sqlalchemy import text
from sqlalchemy.ext.asyncio import create_async_engine

from agent.cli_report import (
    ContextScrubber,
    ExitCode,
    ReportMetrics,
    SchemaStatus,
    ValidationReport,
    default_context_scrubber,
)
from agent.context.transition_context import RepoContext
from agent.gates.runner import GateWorkerRunner
from agent.gates.worker import GateWorker, HarnessRegistry
from agent.testing.fixtures import Cassette, CassetteMatcher, FixtureLLMProvider
from database.dsn import resolve_agent_runtime_database_dsn
from database.session import RLSRoleViolationError, RLSSessionFactory
from kanban.security.service_auth import (
    INTERNAL_AUTH_HEADER,
    create_internal_service_auth_header,
    verify_internal_service_auth,
)

if TYPE_CHECKING:
    import argparse

    from kanban.workflows.gate_types import GateDecision

logger = logging.getLogger(__name__)

DEFAULT_API_BASE_URL = "http://kanban-api:8000"
INTERNAL_GATE_WORKER_PREFIX = "/api/v1/internal/gate-worker"
AGENT_RUNTIME_PRINCIPAL = "agent-runtime"


def configure_run_gate_worker_parser(parser: argparse.ArgumentParser) -> None:
    """Configure CLI argument flags for run-gate-worker."""
    parser.add_argument(
        "--poll-interval",
        type=float,
        default=1.0,
        help="Polling interval in seconds for pending gate executions.",
    )
    parser.add_argument(
        "--once",
        action="store_true",
        default=False,
        help="Poll once and exit immediately.",
    )
    parser.add_argument(
        "--api-base-url",
        type=str,
        default=None,
        help=(
            "Internal kanban-api base URL for HTTP dispatch mode when DATABASE_URL is unset "
            "(defaults to KANBAN_API_BASE_URL or http://kanban-api:8000)."
        ),
    )
    parser.add_argument(
        "--fixture",
        action="store_true",
        default=False,
        help=(
            "Run against an in-process HMAC-verified fixture transport and FixtureLLMProvider "
            "without requiring DATABASE_URL or a live kanban-api server."
        ),
    )
    parser.add_argument(
        "--report",
        choices=("text", "json"),
        default="text",
        help="Output report serialization format.",
    )


def build_default_fixture_provider() -> FixtureLLMProvider:
    """Create a deterministic FixtureLLMProvider emitting an approve gate verdict."""
    verdict_payload: dict[str, Any] = {
        "decision": "approve",
        "reason_markdown": "Fixture gate evaluation approved via internal HTTP dispatch.",
        "echo_nonce": "{{challenge_nonce}}",
        "grade": "A",
        "field_updates": {},
        "add_labels": [],
        "add_links": [],
        "cited_files": [],
    }
    cassette = Cassette(
        matcher=CassetteMatcher(),
        final_verdict=verdict_payload,
        structured_output=verdict_payload,
    )
    return FixtureLLMProvider(cassette)


def _serialize_decision(decision: GateDecision | Any) -> dict[str, Any]:  # noqa: ANN401
    """Serialize GateDecision dataclass or mapping into JSON-safe dict."""
    if isinstance(decision, dict):
        return dict(decision)
    verdict_sha = getattr(decision, "verdict_sha256", b"")
    sha_hex = verdict_sha.hex() if isinstance(verdict_sha, (bytes, bytearray)) else str(verdict_sha)
    raw_links = getattr(decision, "add_links", ()) or ()
    links = [
        {"link_type": link.link_type, "target": link.target}
        if not isinstance(link, dict)
        else dict(link)
        for link in raw_links
    ]
    return {
        "decision": str(getattr(decision, "decision", "reject")),
        "reason_markdown": str(getattr(decision, "reason_markdown", "")),
        "field_updates": dict(getattr(decision, "field_updates", {}) or {}),
        "add_labels": list(getattr(decision, "add_labels", ()) or ()),
        "add_links": links,
        "cited_files": list(getattr(decision, "cited_files", ()) or ()),
        "verdict_sha256_hex": sha_hex,
        "latency_ms": int(getattr(decision, "latency_ms", 0) or 0),
        "grade": getattr(decision, "grade", None),
    }


def build_fixture_internal_transport(
    *,
    recorded_events: list[dict[str, Any]] | None = None,
) -> httpx.MockTransport:
    """Build an in-process HMAC-verified MockTransport for offline HTTP gate-worker validation."""
    events_sink = recorded_events if recorded_events is not None else []
    claimed_once = False
    ws_id = str(uuid.UUID("0196ed42-0000-7000-8000-000000000001"))
    admin_id = str(uuid.UUID("0196ed42-0000-7000-8000-000000000002"))
    exec_id = str(uuid.UUID("0196ed42-0000-7000-8000-000000000010"))
    hook_id = str(uuid.UUID("0196ed42-0000-7000-8000-000000000011"))
    inv_id = str(uuid.UUID("0196ed42-0000-7000-8000-000000000012"))

    class _MinimalRequest:
        def __init__(self, req: httpx.Request) -> None:
            self.method = req.method
            self.url = req.url
            self.headers = req.headers
            self.scope: dict[str, Any] = {}
            self._body = req.content

    def _handler(request: httpx.Request) -> httpx.Response:
        nonlocal claimed_once
        try:
            verify_internal_service_auth(
                _MinimalRequest(request),  # type: ignore[arg-type]
                allowed_principals=(AGENT_RUNTIME_PRINCIPAL, "kanban-api"),
                body_bytes=request.content,
            )
        except Exception as exc:  # noqa: BLE001
            status_code = getattr(exc, "status", 401)
            code = getattr(exc, "code", "AUTHENTICATION_REQUIRED")
            detail = getattr(exc, "detail", str(exc))
            return httpx.Response(
                status_code=status_code,
                json={"code": code, "detail": detail},
            )

        path = request.url.path
        body = json.loads(request.content.decode("utf-8")) if request.content else {}
        events_sink.append({"path": path, "body": body})

        if path == f"{INTERNAL_GATE_WORKER_PREFIX}/claim":
            if claimed_once:
                return httpx.Response(200, json={"expired": [], "dispatches": []})
            claimed_once = True
            return httpx.Response(
                200,
                json={
                    "expired": [],
                    "dispatches": [
                        {
                            "invocation_id": inv_id,
                            "execution_id": exec_id,
                            "hook_id": hook_id,
                            "workspace_id": ws_id,
                            "admin_principal_id": admin_id,
                            "agent_principal_id": admin_id,
                            "agent_definition_id": str(
                                uuid.UUID("0196ed42-0000-7000-8000-000000000013")
                            ),
                            "deadline_at": (
                                dt.datetime.now(dt.UTC) + dt.timedelta(seconds=60)
                            ).isoformat(),
                            "timeout_ms": 30_000,
                            "execution": {
                                "id": exec_id,
                                "project_key": "KAN",
                                "from_state": "In Review",
                                "to_state": "Done",
                                "to_state_group": "completed",
                                "actor": "@system",
                                "allowed_mutable_fields": ["labels", "priority"],
                            },
                            "issue": {
                                "key": "KAN-611",
                                "summary": "Fixture transition gate dispatch validation",
                                "description_markdown": "Verify HTTP internal service dispatch.",
                                "comments": [],
                            },
                            "agent_def": {
                                "slug": "fixture-gate-checker",
                                "harness_kind": "in_app_sdk",
                                "timeout_ms": 30_000,
                                "repo_access_mode": "none",
                                "model": "fixture-echo-v1",
                                "model_identifier": "fixture-echo-v1",
                                "provider_kind": "fixture",
                                "system_instructions_md": "Approve valid fixture transitions.",
                                "mcp_allowed_tools": [],
                                "to_state": "Done",
                                "to_state_group": "completed",
                                "reality_checker": False,
                            },
                            "repo_context": None,
                            "mcp_urls": None,
                        }
                    ],
                },
            )
        if path in (
            f"{INTERNAL_GATE_WORKER_PREFIX}/heartbeat",
            f"{INTERNAL_GATE_WORKER_PREFIX}/decision",
            f"{INTERNAL_GATE_WORKER_PREFIX}/failure",
            f"{INTERNAL_GATE_WORKER_PREFIX}/transcript",
        ):
            return httpx.Response(200, json={"status": "ok"})
        return httpx.Response(404, json={"detail": "Not Found"})

    return httpx.MockTransport(_handler)


def _json_default(obj: object) -> object:
    """Serialize datetime, UUID, and bytes values deterministically for JSON bodies."""
    if isinstance(obj, dt.datetime):
        return obj.isoformat()
    if isinstance(obj, uuid.UUID):
        return str(obj)
    if isinstance(obj, (bytes, bytearray)):
        return obj.hex()
    msg = f"Object of type {type(obj).__name__} is not JSON serializable"
    raise TypeError(msg)


class HttpGateWorkerRunner:
    """Executes transition gates via signed internal HTTP calls to kanban-api (no DB access)."""

    def __init__(  # noqa: PLR0913
        self,
        *,
        api_base_url: str = DEFAULT_API_BASE_URL,
        harness_registry: HarnessRegistry | None = None,
        poll_interval_s: float = 1.0,
        worker_id: str | None = None,
        heartbeat_interval_s: float = 20.0,
        lease_ttl_s: float = 60.0,
        transport: httpx.AsyncBaseTransport | None = None,
        fixture_provider: FixtureLLMProvider | None = None,
        request_timeout_s: float = 30.0,
    ) -> None:
        """Initialize HTTP gate worker runner using role-bound agent-runtime HMAC signing."""
        self.api_base_url = api_base_url.rstrip("/")
        self.registry = harness_registry or HarnessRegistry()
        self.poll_interval_s = poll_interval_s
        self.worker_id = worker_id or f"worker-{uuid.uuid4().hex[:8]}"
        self.heartbeat_interval_s = heartbeat_interval_s
        self.lease_ttl_s = lease_ttl_s
        self.fixture_provider = fixture_provider
        self._client = httpx.AsyncClient(
            base_url=self.api_base_url,
            transport=transport,
            timeout=httpx.Timeout(request_timeout_s),
        )
        self.worker = GateWorker(
            registry=self.registry,
            coordinator=self,
            entity_loader=self._load_entities,
        )
        self._active_invocations: set[str] = set()
        self._execution_contexts: dict[str, dict[str, Any]] = {}

    async def aclose(self) -> None:
        """Close underlying HTTP client resources."""
        await self._client.aclose()

    async def _post_signed(self, path: str, payload: dict[str, Any]) -> dict[str, Any]:
        """Send a POST request signed with CRYP-01 internal-service-v2/agent-runtime HMAC."""
        body_bytes = json.dumps(
            payload,
            separators=(",", ":"),
            sort_keys=True,
            default=_json_default,
        ).encode("utf-8")
        # CASCADING CONTRACT [CRYP-01]: Sign dispatch with internal-service-v2/agent-runtime.
        auth_header = create_internal_service_auth_header(
            principal=AGENT_RUNTIME_PRINCIPAL,
            method="POST",
            path=path,
            body_bytes=body_bytes,
        )
        resp = await self._client.post(
            path,
            content=body_bytes,
            headers={
                "Content-Type": "application/json",
                INTERNAL_AUTH_HEADER: auth_header,
            },
        )
        resp.raise_for_status()
        parsed = resp.json()
        return parsed if isinstance(parsed, dict) else {}

    async def _load_entities(
        self, event: object
    ) -> tuple[object, object, object, RepoContext | None, object]:
        """Extract hydrated entities from the claimed HTTP dispatch payload."""
        payload: dict[str, Any] = event if isinstance(event, dict) else {}
        execution = dict(payload.get("execution") or {})
        issue = dict(payload.get("issue") or {})
        agent_def = dict(payload.get("agent_def") or {})

        if self.fixture_provider is not None and "provider" not in agent_def:
            agent_def["provider"] = self.fixture_provider

        raw_repo = payload.get("repo_context")
        repo_ctx: RepoContext | None = None
        if isinstance(raw_repo, dict) and raw_repo.get("mirror_path"):
            repo_ctx = RepoContext(
                head_commit=str(raw_repo.get("head_commit") or "HEAD"),
                mirror_path=str(raw_repo["mirror_path"]),
            )
        return execution, issue, agent_def, repo_ctx, payload.get("mcp_urls")

    def _ctx_ids(self, execution_id: object) -> tuple[str, str]:
        exec_str = str(execution_id)
        ctx = self._execution_contexts.get(exec_str, {})
        ws_id = str(ctx.get("workspace_id") or uuid.UUID(int=0))
        admin_id = str(ctx.get("admin_principal_id") or uuid.UUID(int=0))
        return ws_id, admin_id

    async def record_decision(
        self, execution_id: object, hook_id: object, decision: object
    ) -> None:
        """Forward validated gate decision to kanban-api over signed internal HTTP."""
        ws_id, admin_id = self._ctx_ids(execution_id)
        await self._post_signed(
            f"{INTERNAL_GATE_WORKER_PREFIX}/decision",
            {
                "execution_id": str(execution_id),
                "hook_id": str(hook_id),
                "workspace_id": ws_id,
                "admin_principal_id": admin_id,
                "decision": _serialize_decision(decision),
            },
        )

    async def record_failure(
        self,
        execution_id: object,
        hook_id: object,
        code: str,
        *,
        invocation_id: uuid.UUID | str | None = None,
        detail: str | None = None,
    ) -> None:
        """Forward gate failure or timeout to kanban-api over signed internal HTTP."""
        ws_id, admin_id = self._ctx_ids(execution_id)
        await self._post_signed(
            f"{INTERNAL_GATE_WORKER_PREFIX}/failure",
            {
                "execution_id": str(execution_id),
                "hook_id": str(hook_id),
                "workspace_id": ws_id,
                "admin_principal_id": admin_id,
                "code": code,
                "invocation_id": str(invocation_id) if invocation_id is not None else None,
                "detail": detail,
            },
        )

    async def record_transcript(
        self,
        execution_id: object,
        hook_id: object,
        transcript_data: dict[str, Any],
    ) -> None:
        """Forward scrubbed gate transcript to kanban-api over signed internal HTTP."""
        ws_id, admin_id = self._ctx_ids(execution_id)
        await self._post_signed(
            f"{INTERNAL_GATE_WORKER_PREFIX}/transcript",
            {
                "execution_id": str(execution_id),
                "hook_id": str(hook_id) if hook_id is not None else None,
                "workspace_id": ws_id,
                "admin_principal_id": admin_id,
                "transcript_fields": dict(transcript_data),
            },
        )

    async def _heartbeat_lease(
        self,
        invocation_id: str,
        workspace_id: str,
        admin_principal_id: str,
        deadline_at: dt.datetime | None = None,
    ) -> None:
        """Periodically renew worker lease via signed internal HTTP."""
        while True:
            await asyncio.sleep(self.heartbeat_interval_s)
            if invocation_id not in self._active_invocations:
                break
            now = dt.datetime.now(dt.UTC)
            if deadline_at is not None and now >= deadline_at:
                break
            new_expiry = now + dt.timedelta(seconds=self.lease_ttl_s)
            if deadline_at is not None and new_expiry > deadline_at:
                new_expiry = deadline_at
            try:
                await self._post_signed(
                    f"{INTERNAL_GATE_WORKER_PREFIX}/heartbeat",
                    {
                        "invocation_id": invocation_id,
                        "worker_id": self.worker_id,
                        "workspace_id": workspace_id,
                        "admin_principal_id": admin_principal_id,
                        "new_expiry": new_expiry.isoformat(),
                    },
                )
            except Exception as exc:  # noqa: BLE001
                logger.debug("HTTP lease heartbeat failed for %s: %s", invocation_id, exc)

    async def poll_once(self) -> int:  # noqa: C901, PLR0912, PLR0915
        """Claim and process pending transition gate invocations via signed internal HTTP."""
        claimed = await self._post_signed(
            f"{INTERNAL_GATE_WORKER_PREFIX}/claim",
            {
                "worker_id": self.worker_id,
                "lease_ttl_s": self.lease_ttl_s,
            },
        )
        handled = 0

        for item in claimed.get("expired") or []:
            inv_id = str(item["invocation_id"])
            exec_id = str(item["execution_id"])
            hook_id = str(item["hook_id"])
            if inv_id in self._active_invocations:
                continue
            self._active_invocations.add(inv_id)
            self._execution_contexts[exec_id] = item
            try:
                await self.record_failure(
                    exec_id,
                    hook_id,
                    "GATE_TIMEOUT",
                    invocation_id=inv_id,
                    detail="Async agent gate exceeded deadline_at",
                )
                handled += 1
            except Exception as exc:
                logger.warning("Error recording HTTP gate timeout: %s", exc, exc_info=True)
            finally:
                self._active_invocations.discard(inv_id)
                self._execution_contexts.pop(exec_id, None)

        for item in claimed.get("dispatches") or []:
            inv_id = str(item["invocation_id"])
            exec_id = str(item["execution_id"])
            hook_id = str(item["hook_id"])
            if inv_id in self._active_invocations:
                continue
            self._active_invocations.add(inv_id)
            self._execution_contexts[exec_id] = item
            raw_deadline = item.get("deadline_at")
            deadline: dt.datetime | None = None
            if isinstance(raw_deadline, str) and raw_deadline:
                with contextlib.suppress(ValueError):
                    deadline = dt.datetime.fromisoformat(raw_deadline)

            heartbeat_task: asyncio.Task[None] | None = None
            try:
                heartbeat_task = asyncio.create_task(
                    self._heartbeat_lease(
                        invocation_id=inv_id,
                        workspace_id=str(item.get("workspace_id") or uuid.UUID(int=0)),
                        admin_principal_id=str(item.get("admin_principal_id") or uuid.UUID(int=0)),
                        deadline_at=deadline,
                    )
                )
                remaining_s: float | None = None
                if deadline is not None:
                    remaining_s = (deadline - dt.datetime.now(dt.UTC)).total_seconds()
                if remaining_s is not None and remaining_s <= 0.0:
                    msg = "Gate exceeded deadline_at before dispatch"
                    raise TimeoutError(msg)  # noqa: TRY301
                if remaining_s is not None:
                    await asyncio.wait_for(self.worker.handle_dispatch(item), timeout=remaining_s)
                else:
                    await self.worker.handle_dispatch(item)
                handled += 1
            except TimeoutError:
                try:
                    await self.record_failure(
                        exec_id,
                        hook_id,
                        "GATE_TIMEOUT",
                        invocation_id=inv_id,
                        detail="Async agent gate exceeded deadline_at",
                    )
                    handled += 1
                except Exception as exc:
                    logger.warning("Error recording HTTP timeout failure: %s", exc, exc_info=True)
            except Exception as exc:
                logger.warning("Error handling HTTP gate dispatch: %s", exc, exc_info=True)
            finally:
                if heartbeat_task is not None:
                    heartbeat_task.cancel()
                    with contextlib.suppress(asyncio.CancelledError):
                        await heartbeat_task
                self._active_invocations.discard(inv_id)
                self._execution_contexts.pop(exec_id, None)

        return handled

    async def run(self, stop_event: asyncio.Event) -> None:
        """Run HTTP polling loop until stop_event is set."""
        while not stop_event.is_set():
            try:
                await self.poll_once()
            except Exception as exc:
                logger.warning("HTTP gate worker poll error: %s", exc, exc_info=True)
            with contextlib.suppress(TimeoutError):
                await asyncio.wait_for(stop_event.wait(), timeout=self.poll_interval_s)


def _install_stop_signal_handlers(stop_event: asyncio.Event) -> None:
    """Attach SIGTERM/SIGINT handlers to trigger clean loop drain."""
    loop = asyncio.get_running_loop()
    for sig in (signal.SIGTERM, signal.SIGINT):
        with contextlib.suppress(NotImplementedError, RuntimeError):
            loop.add_signal_handler(sig, stop_event.set)


async def _run_direct_db_gate_worker(
    args: argparse.Namespace,
    db_url: str,
) -> tuple[ValidationReport, ExitCode]:
    """Run direct-DB gate worker with isolated kanban_agent_runtime secret pool."""
    engine = create_async_engine(db_url, pool_pre_ping=True)
    sf = RLSSessionFactory(engine)
    secret_engine = None
    secret_sf: RLSSessionFactory | None = None
    agent_rt_dsn = resolve_agent_runtime_database_dsn()
    if agent_rt_dsn:
        secret_engine = create_async_engine(
            agent_rt_dsn,
            pool_size=2,
            max_overflow=2,
            pool_pre_ping=True,
        )
        secret_sf = RLSSessionFactory(secret_engine)
    db_runner = GateWorkerRunner(
        session_factory=sf,
        secret_session_factory=secret_sf,
        poll_interval_s=args.poll_interval,
    )
    try:
        if secret_sf is not None and secret_engine is not None:
            await secret_sf.verify_non_bypass_role()
            async with secret_engine.connect() as rt_conn:
                cur_user = (await rt_conn.execute(text("SELECT current_user"))).scalar_one()
                if str(cur_user) != "kanban_agent_runtime":
                    msg = (
                        f"agent_runtime_engine connected as {str(cur_user)!r}; "
                        "must connect strictly as 'kanban_agent_runtime'"
                    )
                    raise RLSRoleViolationError(msg)
        if args.once:
            count = await db_runner.poll_once()
            report = ValidationReport(
                command="run-gate-worker",
                rendered_context=f"Processed {count} gate dispatches.",
                tool_trace=(),
                metrics=ReportMetrics(total_latency_ms=0.0),
                schema_status=SchemaStatus(valid=True, status="passed"),
            )
            return report, ExitCode.OK

        stop_event = asyncio.Event()
        _install_stop_signal_handlers(stop_event)
        with contextlib.suppress(asyncio.CancelledError, KeyboardInterrupt):
            await db_runner.run(stop_event)
    finally:
        if secret_engine is not None:
            await secret_engine.dispose()
        await engine.dispose()

    report = ValidationReport(
        command="run-gate-worker",
        rendered_context="Gate worker runner stopped cleanly.",
        tool_trace=(),
        metrics=ReportMetrics(total_latency_ms=0.0),
        schema_status=SchemaStatus(valid=True, status="passed"),
    )
    return report, ExitCode.OK


async def handle_run_gate_worker(
    args: argparse.Namespace,
    *,
    scrubber: ContextScrubber = default_context_scrubber,
) -> tuple[ValidationReport, ExitCode]:
    """Execute gate worker runner loop or single poll (HTTP internal dispatch or direct DB)."""
    del scrubber
    use_fixture = (
        bool(getattr(args, "fixture", False)) or os.environ.get("KANBAN_GATE_WORKER_FIXTURE") == "1"
    )
    explicit_api_url = getattr(args, "api_base_url", None)
    db_url = os.environ.get("DATABASE_URL") or os.environ.get("KANBAN_DATABASE_URL")

    if use_fixture:
        recorded: list[dict[str, Any]] = []
        http_runner = HttpGateWorkerRunner(
            api_base_url=explicit_api_url or DEFAULT_API_BASE_URL,
            poll_interval_s=args.poll_interval,
            transport=build_fixture_internal_transport(recorded_events=recorded),
            fixture_provider=build_default_fixture_provider(),
        )
        try:
            if args.once:
                count = await http_runner.poll_once()
                report = ValidationReport(
                    command="run-gate-worker",
                    rendered_context=(
                        f"Processed {count} gate dispatches via signed HTTP fixture mode "
                        f"({len(recorded)} internal HMAC requests)."
                    ),
                    tool_trace=(),
                    metrics=ReportMetrics(total_latency_ms=0.0),
                    schema_status=SchemaStatus(valid=True, status="passed"),
                )
                return report, ExitCode.OK

            stop_event = asyncio.Event()
            _install_stop_signal_handlers(stop_event)
            with contextlib.suppress(asyncio.CancelledError, KeyboardInterrupt):
                await http_runner.run(stop_event)
        finally:
            await http_runner.aclose()

        report = ValidationReport(
            command="run-gate-worker",
            rendered_context="Gate worker HTTP fixture runner stopped cleanly.",
            tool_trace=(),
            metrics=ReportMetrics(total_latency_ms=0.0),
            schema_status=SchemaStatus(valid=True, status="passed"),
        )
        return report, ExitCode.OK

    if db_url and not explicit_api_url:
        return await _run_direct_db_gate_worker(args, db_url)

    # Default 5-network Compose mode: DATABASE_URL unset -> HTTP internal service dispatch
    api_base_url = explicit_api_url or os.environ.get("KANBAN_API_BASE_URL", DEFAULT_API_BASE_URL)
    http_runner = HttpGateWorkerRunner(
        api_base_url=api_base_url,
        poll_interval_s=args.poll_interval,
    )
    try:
        if args.once:
            count = await http_runner.poll_once()
            report = ValidationReport(
                command="run-gate-worker",
                rendered_context=(
                    f"Processed {count} gate dispatches via internal HTTP ({api_base_url})."
                ),
                tool_trace=(),
                metrics=ReportMetrics(total_latency_ms=0.0),
                schema_status=SchemaStatus(valid=True, status="passed"),
            )
            return report, ExitCode.OK

        stop_event = asyncio.Event()
        _install_stop_signal_handlers(stop_event)
        with contextlib.suppress(asyncio.CancelledError, KeyboardInterrupt):
            await http_runner.run(stop_event)
    finally:
        await http_runner.aclose()

    report = ValidationReport(
        command="run-gate-worker",
        rendered_context=f"Gate worker HTTP runner ({api_base_url}) stopped cleanly.",
        tool_trace=(),
        metrics=ReportMetrics(total_latency_ms=0.0),
        schema_status=SchemaStatus(valid=True, status="passed"),
    )
    return report, ExitCode.OK
