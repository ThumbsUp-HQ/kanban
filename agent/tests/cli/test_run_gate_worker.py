# Copyright 2026 Kanban Platform Contributors
# Apache-2.0 License. See LICENSE for details.
"""Unit and security tests for run-gate-worker HTTP internal dispatch (KAN-611)."""

from __future__ import annotations

import argparse
import asyncio
import base64
import datetime as dt
import json
import uuid
from typing import TYPE_CHECKING, Any
from unittest.mock import AsyncMock, MagicMock, patch

import httpx
import pytest

from agent.cli import main as agent_cli_main
from agent.cli_commands.run_gate_worker import (
    DEFAULT_API_BASE_URL,
    INTERNAL_GATE_WORKER_PREFIX,
    HttpGateWorkerRunner,
    _install_stop_signal_handlers,
    _json_default,
    _serialize_decision,
    build_default_fixture_provider,
    build_fixture_internal_transport,
    configure_run_gate_worker_parser,
    handle_run_gate_worker,
)
from agent.cli_report import ExitCode
from kanban.app import create_app
from kanban.security.keys import KeyMaterialError
from kanban.security.service_auth import (
    INTERNAL_AUTH_HEADER,
    create_internal_service_auth_header,
    derive_internal_service_key,
)
from kanban.workflows.gate_types import GateDecision, LinkSpec

if TYPE_CHECKING:
    from pathlib import Path


def _b64(raw: bytes) -> str:
    return base64.urlsafe_b64encode(raw).decode("ascii").rstrip("=")


@pytest.fixture(autouse=True)
def _clean_env(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.delenv("DATABASE_URL", raising=False)
    monkeypatch.delenv("KANBAN_DATABASE_URL", raising=False)
    monkeypatch.delenv("KANBAN_GATE_WORKER_FIXTURE", raising=False)
    monkeypatch.delenv("KANBAN_KEYRING_FILE", raising=False)
    monkeypatch.delenv("KB_KEYRING_PATH", raising=False)
    monkeypatch.delenv("KANBAN_MASTER_KEK_FILE", raising=False)
    monkeypatch.delenv("KANBAN_AUTH_PEPPER", raising=False)
    monkeypatch.delenv("KANBAN_SESSION_HMAC_KEY", raising=False)
    monkeypatch.setenv("KANBAN_MASTER_KEK", _b64(b"k" * 32))


def test_service_auth_resolves_standalone_master_kek_and_kek_file(
    monkeypatch: pytest.MonkeyPatch,
    tmp_path: Path,
) -> None:
    """Verify CRYP-01 internal-service-v2/agent-runtime derives from standalone KEK & KEK file."""
    key_from_env = derive_internal_service_key("agent-runtime")
    assert len(key_from_env) == 32

    kek_file = tmp_path / "master_kek.txt"
    kek_file.write_text(_b64(b"k" * 32) + "\n", encoding="utf-8")
    monkeypatch.delenv("KANBAN_MASTER_KEK", raising=False)
    monkeypatch.delenv("KB_MASTER_KEK_B64", raising=False)
    monkeypatch.setenv("KANBAN_MASTER_KEK_FILE", str(kek_file))

    key_from_file = derive_internal_service_key("agent-runtime")
    assert key_from_file == key_from_env

    # Fail closed on missing KANBAN_MASTER_KEK_FILE
    monkeypatch.setenv("KANBAN_MASTER_KEK_FILE", str(tmp_path / "nonexistent_kek.txt"))
    with pytest.raises(KeyMaterialError, match="Failed to read KANBAN_MASTER_KEK_FILE"):
        derive_internal_service_key("agent-runtime")


@pytest.mark.asyncio
async def test_run_gate_worker_once_fixture_without_database_url() -> None:
    """Positive: run-gate-worker --once executes FixtureLLMProvider via signed HTTP with no DB."""
    parser = argparse.ArgumentParser()
    configure_run_gate_worker_parser(parser)
    args = parser.parse_args(["--once", "--fixture"])

    report, exit_code = await handle_run_gate_worker(args)
    assert exit_code == ExitCode.OK
    assert report.schema_status.valid is True
    assert "Processed 1 gate dispatches via signed HTTP fixture mode" in report.rendered_context
    assert "(3 internal HMAC requests)" in report.rendered_context


def test_agent_cli_run_gate_worker_once_via_fixture_env(
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
) -> None:
    """Positive: kanban-agent run-gate-worker --once works with KANBAN_GATE_WORKER_FIXTURE=1."""
    monkeypatch.setenv("KANBAN_GATE_WORKER_FIXTURE", "1")
    rc = agent_cli_main(["run-gate-worker", "--once"])
    assert rc == 0
    captured = capsys.readouterr()
    assert "Processed 1 gate dispatches via signed HTTP fixture mode" in captured.out


@pytest.mark.asyncio
async def test_internal_gate_worker_routes_enforce_hmac_and_preserve_openapi() -> None:
    """Security: Forged/missing HMAC rejected (401), wrong principal (403), hidden schema."""
    app = create_app()
    openapi_paths = list(app.openapi().get("paths", {}).keys())
    assert not any("/internal/gate-worker" in p for p in openapi_paths)

    ws_id = str(uuid.uuid4())
    admin_id = str(uuid.uuid4())
    exec_id = str(uuid.uuid4())
    hook_id = str(uuid.uuid4())
    inv_id = str(uuid.uuid4())

    endpoints_and_bodies: list[tuple[str, dict[str, Any]]] = [
        (f"{INTERNAL_GATE_WORKER_PREFIX}/claim", {"worker_id": "worker-test", "lease_ttl_s": 60.0}),
        (
            f"{INTERNAL_GATE_WORKER_PREFIX}/heartbeat",
            {
                "invocation_id": inv_id,
                "worker_id": "worker-test",
                "workspace_id": ws_id,
                "admin_principal_id": admin_id,
                "new_expiry": dt.datetime.now(dt.UTC).isoformat(),
            },
        ),
        (
            f"{INTERNAL_GATE_WORKER_PREFIX}/decision",
            {
                "execution_id": exec_id,
                "hook_id": hook_id,
                "workspace_id": ws_id,
                "admin_principal_id": admin_id,
                "decision": {
                    "decision": "approve",
                    "reason_markdown": "Verified.",
                    "verdict_sha256_hex": "aa" * 32,
                    "add_links": [{"link_type": "VERIFIED_BY_DOC", "target": "DOC-1"}],
                },
            },
        ),
        (
            f"{INTERNAL_GATE_WORKER_PREFIX}/failure",
            {
                "execution_id": exec_id,
                "hook_id": hook_id,
                "workspace_id": ws_id,
                "admin_principal_id": admin_id,
                "code": "GATE_TIMEOUT",
                "invocation_id": inv_id,
                "detail": "deadline exceeded",
            },
        ),
        (
            f"{INTERNAL_GATE_WORKER_PREFIX}/transcript",
            {
                "execution_id": exec_id,
                "hook_id": hook_id,
                "workspace_id": ws_id,
                "admin_principal_id": admin_id,
                "transcript_fields": {
                    "started_at": dt.datetime.now(dt.UTC).isoformat(),
                    "outcome_status": "approved",
                },
            },
        ),
    ]

    transport = httpx.ASGITransport(app=app)
    async with httpx.AsyncClient(transport=transport, base_url=DEFAULT_API_BASE_URL) as client:
        for path, body in endpoints_and_bodies:
            raw_body = json.dumps(body, separators=(",", ":"), sort_keys=True).encode("utf-8")

            # 1. Missing HMAC header -> 401
            resp_missing = await client.post(
                path, content=raw_body, headers={"Content-Type": "application/json"}
            )
            assert resp_missing.status_code == 401

            # 2. Forged HMAC header -> 401
            resp_forged = await client.post(
                path,
                content=raw_body,
                headers={
                    "Content-Type": "application/json",
                    INTERNAL_AUTH_HEADER: "t=1700000000,p=agent-runtime,v2=" + "0" * 64,
                },
            )
            assert resp_forged.status_code == 401

            # 3. Valid HMAC from mcp-gateway (wrong principal) -> 403
            mcp_hdr = create_internal_service_auth_header(
                principal="mcp-gateway",
                method="POST",
                path=path,
                body_bytes=raw_body,
            )
            resp_wrong_principal = await client.post(
                path,
                content=raw_body,
                headers={
                    "Content-Type": "application/json",
                    INTERNAL_AUTH_HEADER: mcp_hdr,
                },
            )
            assert resp_wrong_principal.status_code == 403

            # 4. Valid HMAC from agent-runtime -> 200
            agent_hdr = create_internal_service_auth_header(
                principal="agent-runtime",
                method="POST",
                path=path,
                body_bytes=raw_body,
            )
            resp_ok = await client.post(
                path,
                content=raw_body,
                headers={
                    "Content-Type": "application/json",
                    INTERNAL_AUTH_HEADER: agent_hdr,
                },
            )
            assert resp_ok.status_code == 200


@pytest.mark.asyncio
async def test_http_gate_worker_runner_expired_timeout_heartbeat_and_loop() -> None:
    """Verify expired timeout reporting, deadline timeout, heartbeat, and clean loop stop."""
    calls: list[tuple[str, dict[str, Any]]] = []
    ws_id = str(uuid.uuid4())
    admin_id = str(uuid.uuid4())
    exec_exp = str(uuid.uuid4())
    hook_exp = str(uuid.uuid4())
    inv_exp = str(uuid.uuid4())
    exec_past = str(uuid.uuid4())
    hook_past = str(uuid.uuid4())
    inv_past = str(uuid.uuid4())

    def _mock_handler(request: httpx.Request) -> httpx.Response:
        body = json.loads(request.content.decode("utf-8"))
        calls.append((request.url.path, body))
        if request.url.path == f"{INTERNAL_GATE_WORKER_PREFIX}/claim":
            return httpx.Response(
                200,
                json={
                    "expired": [
                        {
                            "invocation_id": inv_exp,
                            "execution_id": exec_exp,
                            "hook_id": hook_exp,
                            "workspace_id": ws_id,
                            "admin_principal_id": admin_id,
                        }
                    ],
                    "dispatches": [
                        {
                            "invocation_id": inv_past,
                            "execution_id": exec_past,
                            "hook_id": hook_past,
                            "workspace_id": ws_id,
                            "admin_principal_id": admin_id,
                            "deadline_at": (
                                dt.datetime.now(dt.UTC) - dt.timedelta(seconds=5)
                            ).isoformat(),
                            "execution": {"id": exec_past},
                            "issue": {"key": "KAN-611", "summary": "Past deadline"},
                            "agent_def": {"slug": "test", "harness_kind": "in_app_sdk"},
                            "repo_context": {
                                "head_commit": "a" * 40,
                                "mirror_path": "/var/lib/kanban/data/git-mirrors/w/b.git",
                            },
                        }
                    ],
                },
            )
        return httpx.Response(200, json={"status": "ok"})

    runner = HttpGateWorkerRunner(
        api_base_url=DEFAULT_API_BASE_URL,
        transport=httpx.MockTransport(_mock_handler),
        fixture_provider=build_default_fixture_provider(),
        poll_interval_s=0.02,
        heartbeat_interval_s=0.01,
    )
    try:
        handled = await runner.poll_once()
        assert handled == 2
        failure_calls = [b for p, b in calls if p.endswith("/failure")]
        assert len(failure_calls) == 2
        assert {f["execution_id"] for f in failure_calls} == {exec_exp, exec_past}
        assert all(f["code"] == "GATE_TIMEOUT" for f in failure_calls)

        # Verify _load_entities hydrates RepoContext
        _ex, _iss, _ag, repo_ctx, _mcp = await runner._load_entities(  # noqa: SLF001
            {
                "execution": {"id": exec_past},
                "issue": {"key": "KAN-611"},
                "agent_def": {"slug": "test"},
                "repo_context": {
                    "head_commit": "b" * 40,
                    "mirror_path": "/var/lib/kanban/data/git-mirrors/w/b.git",
                },
            }
        )
        assert repo_ctx is not None
        assert repo_ctx.head_commit == "b" * 40

        # Verify run() loop stops cleanly when stop_event is set
        stop_event = asyncio.Event()
        _install_stop_signal_handlers(stop_event)

        async def _trigger_stop() -> None:
            await asyncio.sleep(0.03)
            stop_event.set()

        stopper = asyncio.create_task(_trigger_stop())
        await runner.run(stop_event)
        await stopper
    finally:
        await runner.aclose()


@pytest.mark.asyncio
async def test_http_mode_default_and_db_mode_fallback(monkeypatch: pytest.MonkeyPatch) -> None:
    """Verify default HTTP mode when DATABASE_URL is unset and DB mode when DATABASE_URL is set."""
    parser = argparse.ArgumentParser()
    configure_run_gate_worker_parser(parser)

    # 1. Default HTTP mode against live ASGI app (DATABASE_URL unset)
    app = create_app()
    asgi_transport = httpx.ASGITransport(app=app)
    args_http = parser.parse_args(["--once", "--api-base-url", "http://kanban-api:8000"])
    orig_init = HttpGateWorkerRunner.__init__

    def _patched_init(self: HttpGateWorkerRunner, *a: object, **kw: object) -> None:
        kw.setdefault("transport", asgi_transport)
        orig_init(self, *a, **kw)  # type: ignore[arg-type]

    with patch.object(HttpGateWorkerRunner, "__init__", _patched_init):
        report_http, code_http = await handle_run_gate_worker(args_http)
    assert code_http == ExitCode.OK
    assert "via internal HTTP (http://kanban-api:8000)" in report_http.rendered_context

    # 2. Direct DB mode when DATABASE_URL is explicitly set
    monkeypatch.setenv("DATABASE_URL", "postgresql+asyncpg://u:p@localhost:5432/kanban")
    args_db = parser.parse_args(["--once"])
    fake_engine = MagicMock()
    fake_engine.dispose = AsyncMock()
    with (
        patch("agent.cli_commands.run_gate_worker.create_async_engine", return_value=fake_engine),
        patch(
            "agent.cli_commands.run_gate_worker.GateWorkerRunner.poll_once",
            new=AsyncMock(return_value=0),
        ),
    ):
        report_db, code_db = await handle_run_gate_worker(args_db)
    assert code_db == ExitCode.OK
    assert "Processed 0 gate dispatches." in report_db.rendered_context
    fake_engine.dispose.assert_awaited_once()


def test_serializers_and_fixture_transport_auth_rejection() -> None:
    """Verify decision/JSON serializers and fixture transport rejecting forged HMAC."""
    dec = GateDecision(
        decision="approve",
        reason_markdown="All checks passed.",
        field_updates={"priority": "high"},
        add_labels=("qa-passed",),
        add_links=(LinkSpec(link_type="VERIFIED_BY_DOC", target="DOC-1"),),
        cited_files=("kanban/sandbox/worker.py",),
        verdict_sha256=b"\xab" * 32,
        latency_ms=42,
        grade="A",
    )
    serialized = _serialize_decision(dec)
    assert serialized["decision"] == "approve"
    assert serialized["verdict_sha256_hex"] == "ab" * 32
    assert serialized["add_links"] == [{"link_type": "VERIFIED_BY_DOC", "target": "DOC-1"}]
    assert _serialize_decision({"decision": "reject"}) == {"decision": "reject"}

    assert isinstance(_json_default(dt.datetime.now(dt.UTC)), str)
    assert isinstance(_json_default(uuid.uuid4()), str)
    assert _json_default(b"\x01\x02") == "0102"
    with pytest.raises(TypeError, match="not JSON serializable"):
        _json_default(object())

    # Fixture transport rejects unsigned request with 401
    transport = build_fixture_internal_transport()
    with httpx.Client(transport=transport, base_url=DEFAULT_API_BASE_URL) as sync_client:
        unauth = sync_client.post(f"{INTERNAL_GATE_WORKER_PREFIX}/claim", json={"worker_id": "x"})
        assert unauth.status_code == 401
        signed_404 = create_internal_service_auth_header(
            principal="agent-runtime",
            method="POST",
            path="/api/v1/internal/gate-worker/unknown",
            body_bytes=b"{}",
        )
        not_found_resp = sync_client.post(
            "/api/v1/internal/gate-worker/unknown",
            content=b"{}",
            headers={"Content-Type": "application/json", INTERNAL_AUTH_HEADER: signed_404},
        )
        assert not_found_resp.status_code == 404


@pytest.mark.asyncio
async def test_internal_gate_worker_endpoints_with_mock_session_factory(  # noqa: C901, PLR0915
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Positive: Internal gate-worker routes claim active/expired jobs and persist updates."""
    from contextlib import asynccontextmanager  # noqa: PLC0415
    from types import SimpleNamespace  # noqa: PLC0415

    from database.models.agent_definition import AgentDefinition  # noqa: PLC0415
    from database.models.issues import Issue  # noqa: PLC0415
    from database.models.projects import Project, WorkflowState  # noqa: PLC0415
    from database.models.workflow import (  # noqa: PLC0415
        WorkflowTransitionExecution,
        WorkflowTransitionHook,
    )
    from database.session import RLSSessionFactory  # noqa: PLC0415

    ws_id = uuid.uuid4()
    admin_id = uuid.uuid4()
    proj_id = uuid.uuid4()
    issue_id = uuid.uuid4()
    from_state_id = uuid.uuid4()
    to_state_id = uuid.uuid4()
    agent_def_id = uuid.uuid4()
    agent_pid = uuid.uuid4()
    binding_id = uuid.uuid4()
    hook_id = uuid.uuid4()
    exec_active_id = uuid.uuid4()
    exec_expired_id = uuid.uuid4()
    inv_active_id = uuid.uuid4()
    inv_expired_id = uuid.uuid4()

    mirror_root = tmp_path / "git-mirrors"
    mirror_dir = mirror_root / str(ws_id) / f"{binding_id}.git"
    mirror_dir.mkdir(parents=True)
    monkeypatch.setenv("KANBAN_REPO_MIRROR_DIR", str(mirror_root))

    now = dt.datetime.now(dt.UTC)
    inv_active = SimpleNamespace(
        id=inv_active_id,
        execution_id=exec_active_id,
        hook_id=hook_id,
        workspace_id=ws_id,
        status="running",
        started_at=now,
        deadline_at=(now + dt.timedelta(seconds=60)).isoformat(),
        output_json={},
        claimed_by_worker=None,
        claim_expires_at=None,
    )
    inv_expired = SimpleNamespace(
        id=inv_expired_id,
        execution_id=exec_expired_id,
        hook_id=hook_id,
        workspace_id=ws_id,
        status="running",
        started_at=now - dt.timedelta(seconds=120),
        deadline_at=None,
        output_json={"deadline_at": "invalid-iso"},
        claimed_by_worker=None,
        claim_expires_at=None,
    )
    hook_obj = SimpleNamespace(
        id=hook_id,
        project_id=proj_id,
        agent_definition_id=agent_def_id,
        timeout_ms=30_000,
        allowed_mutable_fields=("labels", "priority"),
    )
    exec_active = SimpleNamespace(
        id=exec_active_id,
        project_id=proj_id,
        issue_id=issue_id,
        from_state_id=from_state_id,
        to_state_id=to_state_id,
        invoking_principal_id=admin_id,
    )
    proj_obj = SimpleNamespace(id=proj_id, identifier="KAN", default_gate_timeout_ms=60_000)
    agent_obj = SimpleNamespace(
        id=agent_def_id,
        principal_id=agent_pid,
        slug="reality-checker",
        harness_kind="in_app_sdk",
        timeout_ms=45_000,
        repo_access_mode="read-only",
        cli_binary_allowlist_id=None,
        model_id="gemini-4-hydrogen-medium",
        provider_kind="gemini",
        system_instructions_md="Check proof.",
        mcp_allowed_tools=["read_issue"],
        reality_checker=True,
    )
    issue_obj = SimpleNamespace(
        id=issue_id,
        sequence_id=611,
        summary="Wire compose workers",
        description_markdown="Hardened 5-network compose.",
    )
    from_state = SimpleNamespace(id=from_state_id, name="In Review", state_group="started")
    to_state = SimpleNamespace(id=to_state_id, name="Done", state_group="completed")
    prov_row = SimpleNamespace(
        id=uuid.uuid4(),
        base_url="https://generativelanguage.googleapis.com",
        residency_tier="cloud-us",
        model_allowlist=["gemini-4-hydrogen-medium"],
        settings_json={"timeout_ms": 25_000},
    )
    comment_row = SimpleNamespace(
        body_markdown="Proof attached",
        author_id=admin_id,
        provenance_tier="human",
    )
    proof_row = SimpleNamespace(payload={"qa_dir": "docs/qa/KAN-611", "artifacts": ["a.txt"]})
    binding_row = SimpleNamespace(
        id=binding_id,
        workspace_id=ws_id,
        last_synced_commit="f" * 40,
    )

    entities_by_key: dict[tuple[object, object], object] = {
        (WorkflowTransitionHook, hook_id): hook_obj,
        (WorkflowTransitionExecution, exec_active_id): exec_active,
        (Project, proj_id): proj_obj,
        (AgentDefinition, agent_def_id): agent_obj,
        (Issue, issue_id): issue_obj,
        (WorkflowState, from_state_id): from_state,
        (WorkflowState, to_state_id): to_state,
    }

    class _FakeResult:
        def __init__(self, items: list[Any]) -> None:
            self._items = items

        def scalars(self) -> _FakeResult:
            return self

        def all(self) -> list[Any]:
            return list(self._items)

        def scalar_one_or_none(self) -> object:
            return self._items[0] if self._items else None

        def scalar(self) -> object:
            return self._items[0] if self._items else None

        def first(self) -> object:
            return (self._items[0],) if self._items else None

    class _FakeSession:
        def __init__(self) -> None:
            self.committed = False
            self.executed_sql: list[str] = []

        async def get(self, model: object, key: object) -> object:
            return entities_by_key.get((model, key))

        async def execute(self, stmt: object, params: object = None) -> _FakeResult:
            del params
            sql = str(stmt)
            self.executed_sql.append(sql)
            if "workflow_hook_invocations" in sql and not sql.lstrip().startswith("UPDATE"):
                return _FakeResult([inv_active, inv_expired])
            if "ai_provider_configs" in sql:
                return _FakeResult([prov_row])
            if "issue_comments" in sql:
                return _FakeResult([comment_row])
            if "activity_records" in sql:
                return _FakeResult([proof_row])
            if "project_repo_bindings" in sql:
                return _FakeResult([binding_row])
            return _FakeResult([])

        async def flush(self) -> None:
            return None

        async def commit(self) -> None:
            self.committed = True

    class _FakeConn:
        async def execute(self, stmt: object) -> _FakeResult:
            sql = str(stmt)
            if "get_default_workspace_id" in sql:
                return _FakeResult([ws_id])
            return _FakeResult([admin_id])

    class _FakeEngine:
        @asynccontextmanager
        async def connect(self) -> Any:  # noqa: ANN401
            yield _FakeConn()

    fake_session = _FakeSession()

    class _FakeSessionFactory(RLSSessionFactory):
        def __init__(self) -> None:
            self._engine = _FakeEngine()  # type: ignore[assignment]

        @asynccontextmanager
        async def session(self, _ctx: object) -> Any:  # noqa: ANN401
            yield fake_session

    app = create_app()
    app.state.session_factory = _FakeSessionFactory()
    transport = httpx.ASGITransport(app=app)

    async with httpx.AsyncClient(transport=transport, base_url=DEFAULT_API_BASE_URL) as client:

        async def _signed_post(path: str, body: dict[str, Any]) -> httpx.Response:
            raw = json.dumps(body, separators=(",", ":"), sort_keys=True).encode("utf-8")
            hdr = create_internal_service_auth_header(
                principal="agent-runtime",
                method="POST",
                path=path,
                body_bytes=raw,
            )
            return await client.post(
                path,
                content=raw,
                headers={"Content-Type": "application/json", INTERNAL_AUTH_HEADER: hdr},
            )

        # 1. Claim returns 1 expired + 1 hydrated active dispatch with repo_context & proof
        claim_resp = await _signed_post(
            f"{INTERNAL_GATE_WORKER_PREFIX}/claim",
            {"worker_id": "worker-1", "lease_ttl_s": 60.0},
        )
        assert claim_resp.status_code == 200
        claim_data = claim_resp.json()
        assert len(claim_data["expired"]) == 1
        assert claim_data["expired"][0]["invocation_id"] == str(inv_expired_id)
        assert len(claim_data["dispatches"]) == 1
        disp = claim_data["dispatches"][0]
        assert disp["invocation_id"] == str(inv_active_id)
        assert disp["timeout_ms"] == 25_000
        assert disp["repo_context"]["head_commit"] == "f" * 40
        assert disp["execution"]["verification_proof"]["qa_dir"] == "docs/qa/KAN-611"
        assert len(disp["issue"]["comments"]) == 1

        # 1b. Claim with explicit workspace_id/admin_principal_id & missing proof/mirror fallback
        inv_bare = SimpleNamespace(
            id=uuid.uuid4(),
            execution_id=uuid.uuid4(),
            hook_id=uuid.uuid4(),
            workspace_id=ws_id,
            status="running",
            started_at=now,
            deadline_at=now + dt.timedelta(seconds=30),
            output_json={},
            claimed_by_worker=None,
            claim_expires_at=None,
        )
        orig_exec = fake_session.execute

        async def _bare_exec(stmt: object, params: object = None) -> _FakeResult:
            sql = str(stmt)
            if "workflow_hook_invocations" in sql and not sql.lstrip().startswith("UPDATE"):
                return _FakeResult([inv_bare])
            if "activity_records" in sql:
                msg = "db error"
                raise RuntimeError(msg)
            return await orig_exec(stmt, params)

        fake_session.execute = _bare_exec  # type: ignore[method-assign]
        claim_explicit = await _signed_post(
            f"{INTERNAL_GATE_WORKER_PREFIX}/claim",
            {
                "worker_id": "worker-2",
                "lease_ttl_s": 60.0,
                "workspace_id": str(ws_id),
                "admin_principal_id": str(admin_id),
            },
        )
        assert claim_explicit.status_code == 200
        assert len(claim_explicit.json()["dispatches"]) == 1
        fake_session.execute = orig_exec  # type: ignore[method-assign]

        # 2. Heartbeat updates claim_expires_at
        hb_resp = await _signed_post(
            f"{INTERNAL_GATE_WORKER_PREFIX}/heartbeat",
            {
                "invocation_id": str(inv_active_id),
                "worker_id": "worker-1",
                "workspace_id": str(ws_id),
                "admin_principal_id": str(admin_id),
                "new_expiry": (now + dt.timedelta(seconds=90)).isoformat(),
            },
        )
        assert hb_resp.status_code == 200

        # 3. Decision, Failure, Transcript delegate to GateCoordinator
        with (
            patch(
                "kanban.api.internal.gate_worker.GateCoordinator.record_decision",
                new=AsyncMock(),
            ) as mock_dec,
            patch(
                "kanban.api.internal.gate_worker.GateCoordinator.record_failure",
                new=AsyncMock(),
            ) as mock_fail,
            patch(
                "kanban.api.internal.gate_worker.GateCoordinator.record_transcript",
                new=AsyncMock(),
            ) as mock_tr,
        ):
            dec_resp = await _signed_post(
                f"{INTERNAL_GATE_WORKER_PREFIX}/decision",
                {
                    "execution_id": str(exec_active_id),
                    "hook_id": str(hook_id),
                    "workspace_id": str(ws_id),
                    "admin_principal_id": str(admin_id),
                    "decision": {
                        "decision": "approve",
                        "reason_markdown": "Approved.",
                        "verdict_sha256_hex": "bb" * 32,
                        "add_links": [{"link_type": "VERIFIED_BY_DOC", "target": "DOC-2"}],
                    },
                },
            )
            assert dec_resp.status_code == 200
            mock_dec.assert_awaited_once()

            fail_resp = await _signed_post(
                f"{INTERNAL_GATE_WORKER_PREFIX}/failure",
                {
                    "execution_id": str(exec_expired_id),
                    "hook_id": str(hook_id),
                    "workspace_id": str(ws_id),
                    "admin_principal_id": str(admin_id),
                    "code": "GATE_TIMEOUT",
                    "invocation_id": str(inv_expired_id),
                    "detail": "expired",
                },
            )
            assert fail_resp.status_code == 200
            mock_fail.assert_awaited_once()

            tr_resp = await _signed_post(
                f"{INTERNAL_GATE_WORKER_PREFIX}/transcript",
                {
                    "execution_id": str(exec_active_id),
                    "hook_id": str(hook_id),
                    "workspace_id": str(ws_id),
                    "admin_principal_id": str(admin_id),
                    "transcript_fields": {
                        "started_at": now.isoformat(),
                        "finished_at": now.isoformat(),
                        "outcome_status": "approved",
                    },
                },
            )
            assert tr_resp.status_code == 200
            mock_tr.assert_awaited_once()


@pytest.mark.asyncio
async def test_run_gate_worker_loop_modes_and_heartbeat_and_error_recovery(  # noqa: PLR0915
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Boundary: Loop stop in fixture, HTTP, and DB modes, plus heartbeat firing & poll errors."""
    parser = argparse.ArgumentParser()
    configure_run_gate_worker_parser(parser)

    # 1. Fixture loop mode stops cleanly
    args_fix_loop = parser.parse_args(["--fixture", "--poll-interval", "0.01"])
    with patch(
        "agent.cli_commands.run_gate_worker.HttpGateWorkerRunner.run",
        new=AsyncMock(),
    ):
        rep_f, code_f = await handle_run_gate_worker(args_fix_loop)
    assert code_f == ExitCode.OK
    assert "fixture runner stopped cleanly" in rep_f.rendered_context

    # 2. HTTP loop mode stops cleanly
    args_http_loop = parser.parse_args(["--poll-interval", "0.01"])
    with patch(
        "agent.cli_commands.run_gate_worker.HttpGateWorkerRunner.run",
        new=AsyncMock(),
    ):
        rep_h, code_h = await handle_run_gate_worker(args_http_loop)
    assert code_h == ExitCode.OK
    assert "HTTP runner" in rep_h.rendered_context

    # 3. DB loop mode stops cleanly
    monkeypatch.setenv("DATABASE_URL", "postgresql+asyncpg://u:p@localhost:5432/kanban")
    args_db_loop = parser.parse_args(["--poll-interval", "0.01"])
    fake_engine = MagicMock()
    fake_engine.dispose = AsyncMock()
    with (
        patch("agent.cli_commands.run_gate_worker.create_async_engine", return_value=fake_engine),
        patch("agent.cli_commands.run_gate_worker.GateWorkerRunner.run", new=AsyncMock()),
    ):
        rep_d, code_d = await handle_run_gate_worker(args_db_loop)
    assert code_d == ExitCode.OK
    assert "stopped cleanly" in rep_d.rendered_context

    # 4. Heartbeat renewal fires and poll_once handles network errors gracefully in run()
    hb_hits = 0

    def _hb_handler(request: httpx.Request) -> httpx.Response:
        nonlocal hb_hits
        if request.url.path.endswith("/heartbeat"):
            hb_hits += 1
            return httpx.Response(200, json={"status": "ok"})
        return httpx.Response(500, json={"detail": "transient error"})

    runner = HttpGateWorkerRunner(
        api_base_url=DEFAULT_API_BASE_URL,
        transport=httpx.MockTransport(_hb_handler),
        poll_interval_s=0.01,
        heartbeat_interval_s=0.01,
        lease_ttl_s=30.0,
    )
    try:
        inv_id = str(uuid.uuid4())
        runner._active_invocations.add(inv_id)  # noqa: SLF001
        hb_task = asyncio.create_task(
            runner._heartbeat_lease(  # noqa: SLF001
                invocation_id=inv_id,
                workspace_id=str(uuid.uuid4()),
                admin_principal_id=str(uuid.uuid4()),
                deadline_at=dt.datetime.now(dt.UTC) + dt.timedelta(seconds=5),
            )
        )
        await asyncio.sleep(0.03)
        runner._active_invocations.discard(inv_id)  # noqa: SLF001
        await asyncio.wait_for(hb_task, timeout=1.0)
        assert hb_hits >= 1

        # run() recovers from transient poll_once exception
        stop = asyncio.Event()

        async def _stop_soon() -> None:
            await asyncio.sleep(0.03)
            stop.set()

        t = asyncio.create_task(_stop_soon())
        await runner.run(stop)
        await t
    finally:
        await runner.aclose()

    # 5. Error recovery branches in poll_once (expired failure error, active error, no deadline)
    def _err_handler(request: httpx.Request) -> httpx.Response:
        if request.url.path.endswith("/claim"):
            return httpx.Response(
                200,
                json={
                    "expired": [
                        {
                            "invocation_id": str(uuid.uuid4()),
                            "execution_id": str(uuid.uuid4()),
                            "hook_id": str(uuid.uuid4()),
                            "workspace_id": str(uuid.uuid4()),
                            "admin_principal_id": str(uuid.uuid4()),
                        }
                    ],
                    "dispatches": [
                        {
                            "invocation_id": str(uuid.uuid4()),
                            "execution_id": str(uuid.uuid4()),
                            "hook_id": str(uuid.uuid4()),
                            "workspace_id": str(uuid.uuid4()),
                            "admin_principal_id": str(uuid.uuid4()),
                            "deadline_at": None,
                            "execution": {"id": str(uuid.uuid4())},
                            "issue": {"key": "KAN-611", "summary": "No deadline"},
                            "agent_def": {"slug": "test", "harness_kind": "in_app_sdk"},
                        }
                    ],
                },
            )
        return httpx.Response(500, json={"detail": "write failed"})

    err_runner = HttpGateWorkerRunner(
        api_base_url=DEFAULT_API_BASE_URL,
        transport=httpx.MockTransport(_err_handler),
        heartbeat_interval_s=0.01,
    )
    try:
        # Heartbeat error branch & deadline reached break
        err_inv = str(uuid.uuid4())
        err_runner._active_invocations.add(err_inv)  # noqa: SLF001
        hb_err_task = asyncio.create_task(
            err_runner._heartbeat_lease(  # noqa: SLF001
                invocation_id=err_inv,
                workspace_id=str(uuid.uuid4()),
                admin_principal_id=str(uuid.uuid4()),
                deadline_at=dt.datetime.now(dt.UTC) + dt.timedelta(milliseconds=40),
            )
        )
        await asyncio.wait_for(hb_err_task, timeout=1.0)
        err_runner._active_invocations.discard(err_inv)  # noqa: SLF001

        with patch.object(
            err_runner.worker, "handle_dispatch", new=AsyncMock(side_effect=RuntimeError("boom"))
        ):
            handled_err = await err_runner.poll_once()
        assert handled_err == 0
    finally:
        await err_runner.aclose()


@pytest.mark.asyncio
async def test_db_mode_wires_isolated_agent_runtime_pool_and_verifies_role(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Direct-DB mode resolves KANBAN_AGENT_RUNTIME_DATABASE_URL, verifies role, and disposes."""
    from database.session import RLSRoleViolationError  # noqa: PLC0415

    parser = argparse.ArgumentParser()
    configure_run_gate_worker_parser(parser)
    monkeypatch.setenv("DATABASE_URL", "postgresql+asyncpg://kanban_app:pw@localhost/kanban")
    monkeypatch.setenv(
        "KANBAN_AGENT_RUNTIME_DATABASE_URL",
        "postgresql+asyncpg://kanban_agent_runtime:pw@localhost/kanban",
    )
    args_db = parser.parse_args(["--once"])

    fake_app_engine = MagicMock()
    fake_app_engine.dispose = AsyncMock()
    fake_rt_res = MagicMock()
    fake_rt_res.scalar_one.return_value = "kanban_agent_runtime"
    fake_rt_conn = AsyncMock()
    fake_rt_conn.execute = AsyncMock(return_value=fake_rt_res)

    class _ConnCtx:
        async def __aenter__(self) -> AsyncMock:
            return fake_rt_conn

        async def __aexit__(self, *args: object) -> None:
            pass

    fake_rt_engine = MagicMock()
    fake_rt_engine.connect.return_value = _ConnCtx()
    fake_rt_engine.dispose = AsyncMock()

    created_urls: list[str] = []

    def _fake_engine(url: str, **_kw: object) -> MagicMock:
        created_urls.append(url)
        return fake_rt_engine if "kanban_agent_runtime" in url else fake_app_engine

    captured_secret_sfs: list[object] = []

    def _capture_runner(*_a: object, **kw: object) -> MagicMock:
        captured_secret_sfs.append(kw.get("secret_session_factory"))
        m = MagicMock()
        m.poll_once = AsyncMock(return_value=0)
        return m

    with (
        patch("agent.cli_commands.run_gate_worker.create_async_engine", side_effect=_fake_engine),
        patch(
            "database.session.RLSSessionFactory.verify_non_bypass_role",
            new=AsyncMock(),
        ) as mock_verify,
        patch("agent.cli_commands.run_gate_worker.GateWorkerRunner", side_effect=_capture_runner),
    ):
        report_ok, code_ok = await handle_run_gate_worker(args_db)

    assert code_ok == ExitCode.OK
    assert "Processed 0 gate dispatches." in report_ok.rendered_context
    assert len(created_urls) == 2
    assert len(captured_secret_sfs) == 1
    assert captured_secret_sfs[0] is not None
    mock_verify.assert_awaited_once()
    fake_app_engine.dispose.assert_awaited_once()
    fake_rt_engine.dispose.assert_awaited_once()

    # Fail closed if agent_runtime pool does not connect as kanban_agent_runtime
    fake_app_engine.dispose.reset_mock()
    fake_rt_engine.dispose.reset_mock()
    fake_rt_res.scalar_one.return_value = "kanban_app"
    with (
        patch("agent.cli_commands.run_gate_worker.create_async_engine", side_effect=_fake_engine),
        patch(
            "database.session.RLSSessionFactory.verify_non_bypass_role",
            new=AsyncMock(),
        ),
        pytest.raises(
            RLSRoleViolationError, match="must connect strictly as 'kanban_agent_runtime'"
        ),
    ):
        await handle_run_gate_worker(args_db)
    fake_app_engine.dispose.assert_awaited_once()
    fake_rt_engine.dispose.assert_awaited_once()
