# Copyright 2026 Kanban Platform Contributors
# Apache-2.0 License. See LICENSE for details.
"""Comprehensive tests for KAN-580: Gate transaction transcripts, scrubbing, RLS, and API."""

from __future__ import annotations

import base64
import datetime as dt
import json
import uuid
from pathlib import Path
from typing import TYPE_CHECKING

import pytest
from sqlalchemy import text

from database.models.workflow import WorkflowTransitionExecution
from kanban.api.problems import ProblemException
from kanban.runners.hub import ConnectedRunner, RunnerWssHub
from kanban.security.scrubber import contains_lone_surrogates, scrub_transcript_payload
from kanban.tests.workflows.test_async_gate import _get_states
from kanban.workflows.transcript_collector import TranscriptCollector
from kanban.workflows.transcripts import persist_gate_transcript

if TYPE_CHECKING:
    from collections.abc import Awaitable, Callable

    import httpx

    from kanban.tests.api.conftest import ApiEnv, SeededUser


def test_scrub_transcript_payload_redacts_secrets_and_base64() -> None:
    """Verify recursive secret, nonce, control-char, and base64 image scrubbing."""
    raw_png = base64.b64encode(b"\x89PNG\r\n\x1a\nfakepngbytes").decode("ascii")
    payload = {
        "prompt": (
            "token=kb_agt_eph_1234567890abcdef1234 "
            "nonce=nonce-secret-999 "
            "Authorization: Bearer abcdef1234567890abcdef1234567890\n"
            "Authorization: Basic dXNlcjpwYXNzMTIzNA==\n"
            "Cookie: session=supersecretcookie12345\n"
            "https://s3.example.com/file?X-Amz-Signature=deadbeef123456\n"
            "OPENAI_API_KEY=sk-proj-AbCdEf1234567890AbCdEf1234\n"
            "postgres://app:mysecretpw@db.internal:5432/kanban\n"
            "\x00\x1b[31mRED\x1b[0m\u202ebidi"
        ),
        "image_result": {
            "path": "docs/qa/KAN-580/screenshots/shot.png",
            "mime_type": "image/png",
            "width": 1440,
            "height": 900,
            "data_base64": raw_png,
        },
        "inline_data_url": f"prefix data:image/png;base64,{raw_png} suffix",
        "nested_tuple": ("sk-ant-api03-AbCdEf1234567890AbCdEf1234",),
    }

    scrubbed = scrub_transcript_payload(
        payload,
        ephemeral_token=bytearray(b"ephemeral-tok-xyz123"),
        verdict_nonce="nonce-secret-999",
    )

    p = scrubbed["prompt"]
    assert "kb_agt_eph_" not in p
    assert "nonce-secret-999" not in p
    assert "abcdef1234567890abcdef1234567890" not in p
    assert "dXNlcjpwYXNzMTIzNA==" not in p
    assert "supersecretcookie12345" not in p
    assert "deadbeef123456" not in p
    assert "mysecretpw" not in p
    assert "\x00" not in p
    assert "\x1b" not in p
    assert "\u202e" not in p
    assert "RED" in p

    img = scrubbed["image_result"]
    assert "data_base64" not in img
    assert img["path"] == "docs/qa/KAN-580/screenshots/shot.png"
    assert img["mime_type"] == "image/png"
    assert img["width"] == 1440
    assert img["height"] == 900
    assert img["bytes"] > 0
    assert len(img["sha256"]) == 64

    assert raw_png not in scrubbed["inline_data_url"]
    assert "[REDACTED:IMAGE_BASE64" in scrubbed["inline_data_url"]
    assert "[REDACTED:API_KEY]" in scrubbed["nested_tuple"][0]


def test_contains_lone_surrogates() -> None:
    """Verify lone UTF-16 surrogate detection across nested structures."""
    assert contains_lone_surrogates("hello") is False
    assert contains_lone_surrogates({"a": ["ok", "\ud800bad"]}) is True


def test_runner_hub_rejects_surrogates_and_scrubs_tool_events() -> None:
    """Verify RunnerWssHub rejects lone surrogates (422) and scrubs job.tool_event."""
    hub = RunnerWssHub()
    runner_id = uuid.uuid4()
    ws_id = uuid.uuid4()

    class _FakeWs:
        async def send_text(self, _t: str) -> None:
            pass

    hub._runners[runner_id] = ConnectedRunner(  # noqa: SLF001
        runner_id=runner_id,
        workspace_id=ws_id,
        pool_slug="default",
        hostname="runner-1",
        websocket=_FakeWs(),
    )
    hub._job_to_runner["job-1"] = runner_id  # noqa: SLF001

    with pytest.raises(ProblemException) as exc_info:
        hub.handle_frame(
            runner_id,
            {"type": "job.tool_event", "job_id": "job-1", "tool_name": "bad\ud800"},
        )
    assert exc_info.value.status == 422
    assert exc_info.value.code == "INVALID_UTF8_SURROGATE"

    hub.handle_frame(
        runner_id,
        {
            "type": "job.tool_event",
            "job_id": "job-1",
            "tool_name": "repo_read_file",
            "duration_ms": 12,
            "status": "ok",
            "call_id": "c-1",
            "turn_index": 1,
            "args_redacted": {"path": "README.md", "token": "kb_pat_1234567890abcdef1234"},
            "output_preview": "Bearer secret_token_1234567890abcdef",
            "output_bytes": 42,
        },
    )
    events = hub.get_job_tool_events("job-1")
    assert len(events) == 1
    assert "kb_pat_" not in str(events[0]["args_redacted"])
    assert "secret_token_1234567890abcdef" not in str(events[0]["output_preview"])


@pytest.mark.committed_db
@pytest.mark.asyncio
async def test_transcript_persistence_rls_and_http_api(
    api_env: ApiEnv,
    make_user: Callable[..., Awaitable[SeededUser]],
    make_project: Callable[..., Awaitable[uuid.UUID]],
    as_principal: Callable[..., httpx.AsyncClient],
) -> None:
    """Verify DB persistence, FORCE RLS / unauthorized 404 isolation, and HTTP transcript APIs."""
    admin = await make_user("tr_adm", workspace_role="WORKSPACE_ADMIN")
    outsider = await make_user("tr_out", workspace_role="WORKSPACE_GUEST")
    proj_id = await make_project("TR580", created_by=admin, roles={admin: "PROJECT_ADMIN"})
    states = await _get_states(api_env.seed, proj_id)

    client = as_principal(admin)
    create_resp = await client.post(
        "/api/v1/projects/TR580/issues",
        json={"summary": "Gate transcript test issue", "description_markdown": "Body"},
    )
    assert create_resp.status_code == 201
    issue_data = create_resp.json()
    issue_id = uuid.UUID(issue_data["id"])
    issue_key = issue_data["key"]

    exec_id = uuid.uuid4()
    sess = api_env.seed
    await sess.execute(
        text("SELECT set_config('app.workspace_id', :ws, true)"),
        {"ws": str(api_env.workspace_id)},
    )
    await sess.execute(
        text("SELECT set_config('app.principal_id', :p, true)"),
        {"p": str(admin.id)},
    )
    ex = WorkflowTransitionExecution(
        id=exec_id,
        workspace_id=api_env.workspace_id,
        project_id=proj_id,
        issue_id=issue_id,
        invoking_principal_id=admin.id,
        from_state_id=states["Backlog"],
        to_state_id=states["Done"],
        status="approved",
        issue_body_sha256_snapshot=b"\x01" * 32,
        completed_at=dt.datetime.now(dt.UTC),
    )
    sess.add(ex)
    await sess.flush()

    collector = TranscriptCollector(
        harness_kind="in_app_sdk",
        harness_label="in_app_sdk (gemini/gemini-2.5-flash)",
        provider_kind="gemini",
        model_id="gemini-2.5-flash",
    )
    collector.record_message("system", "Gate preamble", turn_index=0)
    collector.record_tool_call(
        call_id="call-repo-1",
        turn_index=1,
        tool_name="repo_read_file",
        args={"path": "kanban/workflows/engine.py", "token": "kb_pat_1234567890abcdef1234"},
        output_preview="def run(): pass",
        output_bytes=15,
        duration_ms=12,
        status="ok",
    )
    collector.set_outcome("approved", is_partial=False, duration_ms=145)
    await persist_gate_transcript(
        sess,
        workspace_id=api_env.workspace_id,
        project_id=proj_id,
        issue_id=issue_id,
        execution_id=exec_id,
        hook_name="Reality Checker",
        hook_kind="agent_interceptor",
        collector=collector,
    )
    await sess.commit()

    # 1. Authorized caller fetches via issue-scoped endpoint
    r1 = await client.get(f"/api/v1/issues/{issue_key}/gate-executions/{exec_id}/transcript")
    assert r1.status_code == 200
    assert r1.headers.get("cache-control") == "private, no-store"
    body1 = r1.json()
    assert body1["execution_id"] == str(exec_id)
    assert body1["tool_call_count"] == 1
    assert body1["tool_calls"][0]["tool_name"] == "repo_read_file"
    assert "kb_pat_" not in json.dumps(body1)

    # Save contract-sample.json for QA packet
    qa_dir = Path("docs/qa/KAN-580")
    qa_dir.mkdir(parents=True, exist_ok=True)  # noqa: ASYNC240
    (qa_dir / "contract-sample.json").write_text(
        json.dumps(body1, indent=2) + "\n", encoding="utf-8"
    )

    # 2. Authorized caller fetches via transition-scoped endpoint
    r2 = await client.get(f"/api/v1/transitions/{exec_id}/transcript")
    assert r2.status_code == 200
    assert r2.headers.get("cache-control") == "private, no-store"
    assert r2.json()["execution_id"] == str(exec_id)

    # 3. Non-project member gets indistinguishable 404
    out_client = as_principal(outsider)
    r3 = await out_client.get(f"/api/v1/issues/{issue_key}/gate-executions/{exec_id}/transcript")
    assert r3.status_code == 404
    r4 = await out_client.get(f"/api/v1/transitions/{exec_id}/transcript")
    assert r4.status_code == 404


@pytest.mark.asyncio
async def test_cli_pipe_exec_process_timeout_captures_partial_streams() -> None:
    """Verify NsjailCLISubprocessRunner._exec_process drains partial stdout/stderr on timeout."""
    import os
    import sys

    from agent.runners.cli_pipe import GateTimeoutError, NsjailCLISubprocessRunner

    runner = NsjailCLISubprocessRunner()
    argv = [
        sys.executable,
        "-c",
        (
            "import sys, time; "
            "sys.stdout.write('partial-out-line\\n'); sys.stdout.flush(); "
            "sys.stderr.write('partial-err-line\\n'); sys.stderr.flush(); "
            "time.sleep(5)"
        ),
    ]
    with pytest.raises(GateTimeoutError) as exc_info:
        await runner._exec_process(
            argv,
            stdin_bytes=b"",
            timeout_s=0.2,
            env={"PATH": os.environ.get("PATH", "/usr/bin:/bin")},
        )
    assert "partial-out-line" in exc_info.value.partial_stdout.decode("utf-8", errors="replace")
    assert "partial-err-line" in exc_info.value.partial_stderr.decode("utf-8", errors="replace")


@pytest.mark.committed_db
@pytest.mark.asyncio
async def test_sync_hook_rejection_commits_transcript_and_activity_and_validation_rolls_back(
    api_env: ApiEnv,
    make_user: Callable[..., Awaitable[SeededUser]],
    make_project: Callable[..., Awaitable[uuid.UUID]],
    as_principal: Callable[[SeededUser], httpx.AsyncClient],
) -> None:
    """Sync Wasm rejection (422) commits transcript + SYNC_HOOK_REJECTED; oversized comment rolls back."""
    from sqlalchemy import select

    from database.models.issues import Issue
    from kanban.tests.workflows.test_transition_engine import (
        create_hook,
        make_wat_bytes,
        register_wasm_module,
    )

    admin = await make_user("kan580_sync_admin", workspace_role="WORKSPACE_ADMIN")
    proj_id = await make_project("K580S", created_by=admin, roles={admin: "PROJECT_ADMIN"})
    client = as_principal(admin)

    states = await _get_states(api_env.seed, proj_id)
    backlog_id = states["Backlog"]
    done_id = states["Done"]

    rej_wasm = make_wat_bytes(
        '{"decision": "reject", "reason": "Missing QA proof link in ticket"}'
    )
    rej_sha = await register_wasm_module(
        api_env.seed, api_env.workspace_id, proj_id, admin.id, rej_wasm, "reject_kan580.wasm"
    )
    await create_hook(
        api_env.seed,
        api_env.workspace_id,
        proj_id,
        admin.id,
        to_state_id=done_id,
        from_state_id=None,
        sort_rank="10",
        name="require-qa-proof-kan580",
        hook_kind="sync_validator",
        wasm_module_sha256=rej_sha,
    )

    resp = await client.post(
        "/api/v1/projects/K580S/issues",
        json={"summary": "Sync hook transcript test", "description_markdown": "No proof"},
    )
    assert resp.status_code == 201
    issue_key = resp.json()["key"]
    issue_id = uuid.UUID(resp.json()["id"])

    # 1) Validation error (comment > 65536 bytes) must fail with 422 VALIDATION_FAILED and keep Backlog
    bad_resp = await client.post(
        f"/api/v1/issues/{issue_key}/transitions",
        json={"to_state": "Done", "comment_markdown": "x" * 65_600},
    )
    assert bad_resp.status_code == 422
    assert bad_resp.json()["code"] == "VALIDATION_FAILED"
    await api_env.seed.rollback()
    issue_row = (await api_env.seed.execute(select(Issue).where(Issue.id == issue_id))).scalar_one()
    assert issue_row.state_id == backlog_id

    # 2) Sync hook rejection must commit execution + transcript + SYNC_HOOK_REJECTED activity
    t_resp = await client.post(
        f"/api/v1/issues/{issue_key}/transitions",
        json={"to_state": "Done"},
    )
    assert t_resp.status_code == 422
    assert t_resp.json()["code"] == "TRANSITION_REJECTED_BY_HOOK"

    act_resp = await client.get(f"/api/v1/issues/{issue_key}/activity?tab=gates")
    assert act_resp.status_code == 200
    items = act_resp.json()["items"]
    sync_rej = [i for i in items if i["event_type"] == "SYNC_HOOK_REJECTED"]
    assert len(sync_rej) == 1
    payload = sync_rej[0]["payload"]
    exec_id = payload["execution_id"]
    assert payload["has_transcript"] is True
    assert payload["tool_call_count"] == 1
    assert payload["transcript_url"] == f"/api/v1/issues/{issue_id}/gate-executions/{exec_id}/transcript"

    tr_resp = await client.get(payload["transcript_url"])
    assert tr_resp.status_code == 200
    tr_data = tr_resp.json()
    assert tr_data["execution_id"] == exec_id
    assert tr_data["outcome_status"] == "rejected"
    assert tr_data["harness_kind"] == "sync_validator"
    assert tr_data["tool_call_count"] == 1


@pytest.mark.committed_db
@pytest.mark.asyncio
async def test_transcript_collector_truncation_upsert_and_multi_entry_aggregation(
    api_env: ApiEnv,
    make_user: Callable[..., Awaitable[SeededUser]],
    make_project: Callable[..., Awaitable[uuid.UUID]],
    as_principal: Callable[[SeededUser], httpx.AsyncClient],
) -> None:
    """Cover TranscriptCollector truncation, invocation upsert, multi-hook entries, and 404 mismatch."""
    from kanban.workflows.transcripts import (
        build_transcript_api_url,
        build_transcript_ui_link,
        persist_sync_hook_transcript,
    )

    # 1) TranscriptCollector truncation + stream + token helpers
    col = TranscriptCollector(harness_kind="cli_pipe", harness_label="CLI Pipe")
    col.bind_secrets()  # None no-op branches
    col.bind_secrets(ephemeral_token=b"", verdict_nonce=None)
    col.bind_secrets(ephemeral_token=b"byte-secret-123", verdict_nonce="nonce-abc")
    col.bind_secrets(ephemeral_token="str-secret-456")
    col.record_stream("stdout", "")  # empty stream no-op
    col.record_stream("stdout", "normal stdout", is_partial=False)
    col.record_stream("stderr", "err line with byte-secret-123", is_partial=True)
    col.add_tokens(prompt_tokens=0, completion_tokens=0)
    col.add_tokens(prompt_tokens=10, completion_tokens=5)
    col.add_tokens(prompt_tokens=2, completion_tokens=3)
    assert col.prompt_tokens == 12
    assert col.completion_tokens == 8

    # Also test to_persisted_fields before set_outcome (elapsed_ms fallback)
    col2 = TranscriptCollector(harness_kind="in_app_sdk", harness_label="SDK")
    col2.set_outcome("approved")
    col2.set_outcome("approved")  # completed_at already set branch
    assert col2.to_persisted_fields()["duration_ms"] >= 0

    # Exceed MAX_SERIALIZED_ARRAY_BYTES and MAX_HARNESS_METADATA_BYTES
    big_chunk = "A" * 16_500
    for i in range(60):
        col.record_message("assistant", f"msg-{i}-{big_chunk}")
        col.record_tool_call(
            call_id=f"c-{i}",
            turn_index=i,
            tool_name="repo_read",
            args={"big": big_chunk},
            output_preview=big_chunk,
            output_bytes=len(big_chunk),
            duration_ms=5,
            status="ok",
        )
    col.harness_metadata["huge"] = "B" * 60_000
    col.set_outcome("timed_out", is_partial=True, error_code="GATE_TIMEOUT")
    persisted = col.to_persisted_fields(ephemeral_token="str-secret-456", verdict_nonce="nonce-abc")
    assert persisted["harness_metadata"].get("truncated") is True
    assert persisted["is_partial"] is True
    assert persisted["duration_ms"] >= 0
    assert build_transcript_api_url("KAN-580", uuid.UUID(int=1)) == f"/api/v1/issues/KAN-580/gate-executions/{uuid.UUID(int=1)}/transcript"
    assert build_transcript_ui_link(uuid.UUID(int=1)) == f"?gateTranscript={uuid.UUID(int=1)}"

    # 2) Multi-hook entries + invocation upsert + issue_ref mismatch 404
    admin = await make_user("kan580_multi_admin", workspace_role="WORKSPACE_ADMIN")
    proj_id = await make_project("K580M", created_by=admin, roles={admin: "PROJECT_ADMIN"})
    client = as_principal(admin)

    from database.models.workflow import WorkflowHookInvocation
    from kanban.tests.workflows.test_transition_engine import (
        create_hook,
        make_wat_bytes,
        register_wasm_module,
    )

    states = await _get_states(api_env.seed, proj_id)
    r1 = await client.post("/api/v1/projects/K580M/issues", json={"summary": "Issue One"})
    r2 = await client.post("/api/v1/projects/K580M/issues", json={"summary": "Issue Two"})
    k1, id1 = r1.json()["key"], uuid.UUID(r1.json()["id"])
    k2 = r2.json()["key"]

    wasm_sha = await register_wasm_module(
        api_env.seed,
        api_env.workspace_id,
        proj_id,
        admin.id,
        make_wat_bytes('{"decision": "allow"}'),
        "allow_multi.wasm",
    )
    hook_a = await create_hook(
        api_env.seed,
        api_env.workspace_id,
        proj_id,
        admin.id,
        to_state_id=states["Done"],
        from_state_id=None,
        sort_rank="10",
        name="hook-alpha",
        hook_kind="sync_validator",
        wasm_module_sha256=wasm_sha,
    )
    hook_b = await create_hook(
        api_env.seed,
        api_env.workspace_id,
        proj_id,
        admin.id,
        to_state_id=states["Done"],
        from_state_id=None,
        sort_rank="20",
        name="hook-beta",
        hook_kind="sync_validator",
        wasm_module_sha256=wasm_sha,
    )

    exec_id = uuid.uuid4()
    inv_id = uuid.uuid4()
    inv_id_2 = uuid.uuid4()
    sess = api_env.seed
    await sess.execute(
        text("SELECT set_config('app.workspace_id', :ws, true)"),
        {"ws": str(api_env.workspace_id)},
    )
    await sess.execute(
        text("SELECT set_config('app.principal_id', :p, true)"),
        {"p": str(admin.id)},
    )
    ex = WorkflowTransitionExecution(
        id=exec_id,
        workspace_id=api_env.workspace_id,
        project_id=proj_id,
        issue_id=id1,
        invoking_principal_id=admin.id,
        from_state_id=states["Backlog"],
        to_state_id=states["Done"],
        status="approved",
        issue_body_sha256_snapshot=b"\x01" * 32,
        completed_at=dt.datetime.now(dt.UTC),
    )
    sess.add(ex)
    await sess.flush()

    sess.add(
        WorkflowHookInvocation(
            id=inv_id,
            workspace_id=api_env.workspace_id,
            execution_id=exec_id,
            hook_id=hook_a.id,
            hook_kind="sync_validator",
            status="allowed",
        )
    )
    sess.add(
        WorkflowHookInvocation(
            id=inv_id_2,
            workspace_id=api_env.workspace_id,
            execution_id=exec_id,
            hook_id=hook_b.id,
            hook_kind="commit_signature",
            status="allowed",
        )
    )
    await sess.flush()

    # Execution with no transcripts yet must 404
    no_tr = await client.get(f"/api/v1/issues/{k1}/gate-executions/{exec_id}/transcript")
    assert no_tr.status_code == 404

    # First persist + upsert on same invocation_id
    t1 = await persist_sync_hook_transcript(
        sess,
        workspace_id=api_env.workspace_id,
        project_id=proj_id,
        issue_id=id1,
        execution_id=exec_id,
        invocation_id=inv_id,
        hook_id=hook_a.id,
        hook_name="hook-alpha",
        hook_kind="sync_validator",
        outcome_status="approved",
        summary_text="Initial summary",
        duration_ms=10,
        input_payload={"check": 1},
        output_payload={"ok": True},
    )
    t2 = await persist_sync_hook_transcript(
        sess,
        workspace_id=api_env.workspace_id,
        project_id=proj_id,
        issue_id=id1,
        execution_id=exec_id,
        invocation_id=inv_id,
        hook_id=hook_a.id,
        hook_name="hook-alpha",
        hook_kind="sync_validator",
        outcome_status="approved",
        summary_text="Updated summary",
        duration_ms=12,
    )
    assert t1.id == t2.id

    # Second distinct invocation under same execution_id
    await persist_sync_hook_transcript(
        sess,
        workspace_id=api_env.workspace_id,
        project_id=proj_id,
        issue_id=id1,
        execution_id=exec_id,
        invocation_id=inv_id_2,
        hook_id=hook_b.id,
        hook_name="hook-beta",
        hook_kind="commit_signature",
        outcome_status="approved",
        summary_text="Signature valid",
        duration_ms=4,
    )
    await sess.commit()

    # Cross-issue mismatch must return 404
    mismatch = await client.get(f"/api/v1/issues/{k2}/gate-executions/{exec_id}/transcript")
    assert mismatch.status_code == 404

    # Multi-entry aggregation on matching issue
    ok_resp = await client.get(f"/api/v1/issues/{k1}/gate-executions/{exec_id}/transcript")
    assert ok_resp.status_code == 200
    body = ok_resp.json()
    assert len(body["entries"]) == 2
    assert body["tool_call_count"] == 2
    assert body["turn_count"] >= 2
