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
