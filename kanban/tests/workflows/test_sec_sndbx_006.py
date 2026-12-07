# Copyright 2026 Kanban Platform Contributors
# Apache-2.0 License. See LICENSE for details.
"""Regression & exploit suite for KAN-757 / SEC-SNDBX-006 transcript OBO masking & scoped upsert."""

from __future__ import annotations

import datetime as dt
import json
import uuid
from typing import TYPE_CHECKING

import pytest
from sqlalchemy import select, text

from database.models.workflow import (
    WorkflowGateTranscript,
    WorkflowHookInvocation,
    WorkflowTransitionExecution,
)
from kanban.api.problems import ProblemException
from kanban.tests.security.helpers import add_acl_entry, rebuild_era
from kanban.tests.workflows.test_async_gate import _get_states
from kanban.tests.workflows.test_transition_engine import (
    create_hook,
    make_wat_bytes,
    register_wasm_module,
)
from kanban.workflows.transcript_collector import (
    MAX_HARNESS_METADATA_BYTES,
    MAX_SERIALIZED_ARRAY_BYTES,
    TranscriptCollector,
)
from kanban.workflows.transcripts import (
    _bound_transcript_payloads,
    _compact_single_entry,
    build_transcript_api_url,
    build_transcript_ui_link,
    persist_gate_transcript,
)

if TYPE_CHECKING:
    from collections.abc import Awaitable, Callable

    import httpx
    from sqlalchemy.ext.asyncio import AsyncSession

    from kanban.tests.api.conftest import ApiEnv, SeededUser


async def _bind_session_actor(
    session: AsyncSession,
    workspace_id: uuid.UUID,
    principal_id: uuid.UUID,
) -> None:
    """Bind RLS session GUCs for direct workflow persistence helpers."""
    await session.execute(
        text("SELECT set_config('app.workspace_id', :ws, true)"),
        {"ws": str(workspace_id)},
    )
    await session.execute(
        text("SELECT set_config('app.principal_id', :p, true)"),
        {"p": str(principal_id)},
    )


async def _seed_execution_and_issue(  # noqa: PLR0913
    api_env: ApiEnv,
    client: httpx.AsyncClient,
    *,
    project_key: str,
    project_id: uuid.UUID,
    invoker_id: uuid.UUID,
    summary: str,
) -> tuple[uuid.UUID, str, uuid.UUID]:
    """Create an issue + approved WorkflowTransitionExecution row."""
    resp = await client.post(
        f"/api/v1/projects/{project_key}/issues",
        json={"summary": summary, "description_markdown": "Body"},
    )
    assert resp.status_code == 201
    issue_id = uuid.UUID(resp.json()["id"])
    issue_key = str(resp.json()["key"])

    states = await _get_states(api_env.seed, project_id)
    exec_id = uuid.uuid4()
    await _bind_session_actor(api_env.seed, api_env.workspace_id, invoker_id)
    ex = WorkflowTransitionExecution(
        id=exec_id,
        workspace_id=api_env.workspace_id,
        project_id=project_id,
        issue_id=issue_id,
        invoking_principal_id=invoker_id,
        from_state_id=states["Backlog"],
        to_state_id=states["Done"],
        status="approved",
        issue_body_sha256_snapshot=b"\x01" * 32,
        completed_at=dt.datetime.now(dt.UTC),
    )
    api_env.seed.add(ex)
    await api_env.seed.flush()
    return issue_id, issue_key, exec_id


# ---------------------------------------------------------------------------
# 1. Positive: Invoking Principal & Project Admin Retain Full Transcript Access
# ---------------------------------------------------------------------------


@pytest.mark.committed_db
@pytest.mark.asyncio
async def test_sec_sndbx_006_positive_invoker_and_project_admin_full_transcript(
    api_env: ApiEnv,
    make_user: Callable[..., Awaitable[SeededUser]],
    make_project: Callable[..., Awaitable[uuid.UUID]],
    as_principal: Callable[[SeededUser], httpx.AsyncClient],
) -> None:
    """Positive: invoking principal and PROJECT_ADMIN receive full messages and tool_calls."""
    proj_admin = await make_user("s6_adm", workspace_role="WORKSPACE_MEMBER")
    invoker = await make_user("s6_inv", workspace_role="WORKSPACE_MEMBER")
    proj_id = await make_project(
        "S6POS",
        created_by=proj_admin,
        roles={proj_admin: "PROJECT_ADMIN"},
    )
    await add_acl_entry(
        api_env.seed,
        api_env.workspace_id,
        proj_id,
        invoker.id,
        capability_mask=1 | 4 | 8,  # VIEW | EDIT | TRANSITION
    )
    await rebuild_era(api_env.seed, api_env.workspace_id)
    await api_env.seed.commit()

    inv_client = as_principal(invoker)
    states = await _get_states(api_env.seed, proj_id)
    wasm_sha = await register_wasm_module(
        api_env.seed,
        api_env.workspace_id,
        proj_id,
        proj_admin.id,
        make_wat_bytes('{"decision": "allow"}'),
        "s6_pos.wasm",
    )
    hook = await create_hook(
        api_env.seed,
        api_env.workspace_id,
        proj_id,
        proj_admin.id,
        to_state_id=states["Done"],
        from_state_id=None,
        sort_rank="10",
        name="pos-gate",
        hook_kind="sync_validator",
        wasm_module_sha256=wasm_sha,
    )
    issue_id, issue_key, exec_id = await _seed_execution_and_issue(
        api_env,
        inv_client,
        project_key="S6POS",
        project_id=proj_id,
        invoker_id=invoker.id,
        summary="Authorized invoker transcript",
    )
    inv_row_id = uuid.uuid4()
    api_env.seed.add(
        WorkflowHookInvocation(
            id=inv_row_id,
            workspace_id=api_env.workspace_id,
            execution_id=exec_id,
            hook_id=hook.id,
            hook_kind="sync_validator",
            status="allowed",
        )
    )
    await api_env.seed.flush()

    row1 = await persist_gate_transcript(
        api_env.seed,
        workspace_id=api_env.workspace_id,
        project_id=proj_id,
        issue_id=issue_id,
        execution_id=exec_id,
        invocation_id=inv_row_id,
        hook_id=hook.id,
        hook_name="pos-gate",
        fields={
            "harness_kind": "in_app_sdk",
            "harness_label": "in_app_sdk (gemini/gemini-2.5-flash)",
            "outcome_status": "approved",
            "harness_metadata": {"phase": "initial"},
            "messages_json": [{"turn_index": 0, "role": "assistant", "content": "Checking PR"}],
            "tool_calls_json": [
                {
                    "call_id": "c-1",
                    "turn_index": 1,
                    "tool_name": "read_ticket",
                    "args_redacted": {"identifier": issue_key},
                    "output_preview": "Authorized summary",
                    "status": "ok",
                }
            ],
        },
    )
    # Upsert on matching (workspace_id, execution_id, invocation_id) updates cleanly
    row2 = await persist_gate_transcript(
        api_env.seed,
        workspace_id=api_env.workspace_id,
        project_id=proj_id,
        issue_id=issue_id,
        execution_id=exec_id,
        invocation_id=inv_row_id,
        hook_id=hook.id,
        hook_name="pos-gate",
        fields={
            "harness_kind": "in_app_sdk",
            "harness_label": "in_app_sdk (gemini/gemini-2.5-flash)",
            "outcome_status": "approved",
            "harness_metadata": {"phase": "final"},
            "messages_json": [
                {"turn_index": 0, "role": "assistant", "content": "Invoker-only verdict detail"}
            ],
            "tool_calls_json": [
                {
                    "call_id": "c-1",
                    "turn_index": 1,
                    "tool_name": "read_ticket",
                    "args_redacted": {"identifier": issue_key},
                    "output_preview": "Updated tool output",
                    "status": "ok",
                }
            ],
        },
    )
    assert row1.id == row2.id
    await api_env.seed.commit()

    # Invoking principal gets full details
    r_inv = await inv_client.get(f"/api/v1/issues/{issue_key}/gate-executions/{exec_id}/transcript")
    assert r_inv.status_code == 200
    body_inv = r_inv.json()
    assert len(body_inv["messages"]) == 1
    assert body_inv["messages"][0]["content"] == "Invoker-only verdict detail"
    assert len(body_inv["tool_calls"]) == 1
    assert body_inv["tool_calls"][0]["output_preview"] == "Updated tool output"
    assert body_inv["harness_metadata"] == {"phase": "final"}

    # PROJECT_ADMIN on the project also gets full details
    adm_client = as_principal(proj_admin)
    r_adm = await adm_client.get(f"/api/v1/transitions/{exec_id}/transcript")
    assert r_adm.status_code == 200
    body_adm = r_adm.json()
    assert body_adm["messages"][0]["content"] == "Invoker-only verdict detail"
    assert body_adm["tool_calls"][0]["output_preview"] == "Updated tool output"


# ---------------------------------------------------------------------------
# 2. Exploit / Bypass Closure: OBO Cross-Object Masking & Scoped Upsert
# ---------------------------------------------------------------------------


async def _assert_cross_scope_upsert_blocked(  # noqa: PLR0913
    api_env: ApiEnv,
    *,
    invoker_id: uuid.UUID,
    proj_a: uuid.UUID,
    proj_b: uuid.UUID,
    issue_id: uuid.UUID,
    exec_id: uuid.UUID,
    other_exec_id: uuid.UUID,
    inv_row_id: uuid.UUID,
) -> None:
    """Verify cross-execution, cross-workspace, and cross-project upserts fail closed."""
    await _bind_session_actor(api_env.seed, api_env.workspace_id, invoker_id)
    for ws, proj, ex_id in (
        (api_env.workspace_id, proj_a, other_exec_id),
        (uuid.uuid4(), proj_a, exec_id),
        (api_env.workspace_id, proj_b, exec_id),
    ):
        with pytest.raises(ProblemException) as exc_collision:
            await persist_gate_transcript(
                api_env.seed,
                workspace_id=ws,
                project_id=proj,
                issue_id=issue_id,
                execution_id=ex_id,
                invocation_id=inv_row_id,
                hook_name="hijack",
            )
        assert exc_collision.value.status == 404

    persisted = (
        await api_env.seed.execute(
            select(WorkflowGateTranscript).where(WorkflowGateTranscript.invocation_id == inv_row_id)
        )
    ).scalar_one()
    assert persisted.hook_name == "obo-gate"


@pytest.mark.committed_db
@pytest.mark.asyncio
async def test_sec_sndbx_006_blocks_cross_object_disclosure_and_unscoped_upsert(
    api_env: ApiEnv,
    make_user: Callable[..., Awaitable[SeededUser]],
    make_project: Callable[..., Awaitable[uuid.UUID]],
    as_principal: Callable[[SeededUser], httpx.AsyncClient],
) -> None:
    """Negative: redact non-invoker/other-project views and reject cross-scope upserts."""
    invoker = await make_user("s6_neg_inv", workspace_role="WORKSPACE_ADMIN")
    viewer = await make_user("s6_neg_view", workspace_role="WORKSPACE_MEMBER")
    other_proj_admin = await make_user("s6_neg_padm", workspace_role="WORKSPACE_MEMBER")
    outsider = await make_user("s6_neg_out", workspace_role="WORKSPACE_GUEST")

    proj_a = await make_project("S6NEGA", created_by=invoker, roles={invoker: "PROJECT_ADMIN"})
    proj_b = await make_project(
        "S6NEGB",
        created_by=invoker,
        roles={other_proj_admin: "PROJECT_ADMIN"},
    )
    await add_acl_entry(api_env.seed, api_env.workspace_id, proj_a, viewer.id, capability_mask=1)
    await add_acl_entry(
        api_env.seed, api_env.workspace_id, proj_a, other_proj_admin.id, capability_mask=1
    )
    await rebuild_era(api_env.seed, api_env.workspace_id)
    await api_env.seed.commit()

    inv_client = as_principal(invoker)
    states = await _get_states(api_env.seed, proj_a)
    wasm_sha = await register_wasm_module(
        api_env.seed,
        api_env.workspace_id,
        proj_a,
        invoker.id,
        make_wat_bytes('{"decision": "allow"}'),
        "s6_neg.wasm",
    )
    hook = await create_hook(
        api_env.seed,
        api_env.workspace_id,
        proj_a,
        invoker.id,
        to_state_id=states["Done"],
        from_state_id=None,
        sort_rank="10",
        name="obo-gate",
        hook_kind="sync_validator",
        wasm_module_sha256=wasm_sha,
    )
    issue_id, issue_key, exec_id = await _seed_execution_and_issue(
        api_env,
        inv_client,
        project_key="S6NEGA",
        project_id=proj_a,
        invoker_id=invoker.id,
        summary="Issue A with OBO cross-object transcript",
    )
    inv_row_id = uuid.uuid4()
    api_env.seed.add(
        WorkflowHookInvocation(
            id=inv_row_id,
            workspace_id=api_env.workspace_id,
            execution_id=exec_id,
            hook_id=hook.id,
            hook_kind="sync_validator",
            status="allowed",
        )
    )
    await api_env.seed.flush()

    collector = TranscriptCollector(
        harness_kind="in_app_sdk",
        harness_label="in_app_sdk (gemini/gemini-2.5-flash)",
    )
    collector.record_message(
        "assistant",
        "Cross-project SECRET-99 reveals confidential acquisition deal!",
        turn_index=0,
    )
    collector.record_tool_call(
        call_id="call-obo-1",
        turn_index=1,
        tool_name="read_ticket",
        args={"identifier": "SECRET-99", "workspace_note": "private-b"},
        output_preview="TOP SECRET ACQUISITION PAYLOAD",
        output_bytes=32,
        duration_ms=10,
        status="ok",
    )
    collector.record_stream("stdout", "SECRET_STREAM_OUTPUT")
    collector.set_outcome("approved", is_partial=False, duration_ms=50)

    await persist_gate_transcript(
        api_env.seed,
        workspace_id=api_env.workspace_id,
        project_id=proj_a,
        issue_id=issue_id,
        execution_id=exec_id,
        invocation_id=inv_row_id,
        hook_id=hook.id,
        hook_name="obo-gate",
        collector=collector,
    )
    await api_env.seed.commit()

    # Non-invoking VIEW user AND Project B admin MUST NOT see messages, tool_calls, or metadata text
    for restricted_user in (viewer, other_proj_admin):
        r_client = as_principal(restricted_user)
        for path in (
            f"/api/v1/issues/{issue_key}/gate-executions/{exec_id}/transcript",
            f"/api/v1/transitions/{exec_id}/transcript",
        ):
            r_masked = await r_client.get(path)
            assert r_masked.status_code == 200
            data = r_masked.json()
            assert data["outcome_status"] == "approved"
            assert data["tool_call_count"] == 1
            assert data["messages"] == []
            assert data["tool_calls"] == []
            assert data["harness_metadata"] == {"transcript_redacted": True}
            assert len(data["entries"]) == 1
            assert data["entries"][0]["messages"] == []
            assert data["entries"][0]["tool_calls"] == []
            assert data["entries"][0]["harness_metadata"] == {"transcript_redacted": True}
            dumped = json.dumps(data)
            assert "SECRET-99" not in dumped
            assert "TOP SECRET ACQUISITION PAYLOAD" not in dumped
            assert "SECRET_STREAM_OUTPUT" not in dumped

    # Outsider without Capability.VIEW still receives 404
    assert (
        await as_principal(outsider).get(f"/api/v1/transitions/{exec_id}/transcript")
    ).status_code == 404

    # Cross-execution / cross-workspace invocation_id upsert collision fails closed (404)
    _, _, other_exec_id = await _seed_execution_and_issue(
        api_env,
        as_principal(invoker),
        project_key="S6NEGA",
        project_id=proj_a,
        invoker_id=invoker.id,
        summary="Other execution",
    )
    await _assert_cross_scope_upsert_blocked(
        api_env,
        invoker_id=invoker.id,
        proj_a=proj_a,
        proj_b=proj_b,
        issue_id=issue_id,
        exec_id=exec_id,
        other_exec_id=other_exec_id,
        inv_row_id=inv_row_id,
    )


# ---------------------------------------------------------------------------
# 3. Parity: Multi-Entry Masking, Direct Helpers & URL Contract Parity
# ---------------------------------------------------------------------------


@pytest.mark.committed_db
@pytest.mark.asyncio
async def test_sec_sndbx_006_multi_entry_masking_and_helper_parity(
    api_env: ApiEnv,
    make_user: Callable[..., Awaitable[SeededUser]],
    make_project: Callable[..., Awaitable[uuid.UUID]],
    as_principal: Callable[[SeededUser], httpx.AsyncClient],
) -> None:
    """Parity: multi-entry transcripts mask all entries for VIEW users; helpers normalize shapes."""
    admin = await make_user("s6_par_adm", workspace_role="WORKSPACE_ADMIN")
    viewer = await make_user("s6_par_view", workspace_role="WORKSPACE_MEMBER")
    proj_id = await make_project("S6PAR", created_by=admin, roles={admin: "PROJECT_ADMIN"})
    await add_acl_entry(api_env.seed, api_env.workspace_id, proj_id, viewer.id, capability_mask=1)
    await rebuild_era(api_env.seed, api_env.workspace_id)
    await api_env.seed.commit()

    adm_client = as_principal(admin)
    issue_id, issue_key, exec_id = await _seed_execution_and_issue(
        api_env,
        adm_client,
        project_key="S6PAR",
        project_id=proj_id,
        invoker_id=admin.id,
        summary="Multi-entry parity issue",
    )

    for idx in range(2):
        await persist_gate_transcript(
            api_env.seed,
            workspace_id=api_env.workspace_id,
            project_id=proj_id,
            issue_id=issue_id,
            execution_id=exec_id,
            hook_name=f"hook-{idx}",
            fields={
                "outcome_status": "approved",
                "messages_json": [{"role": "assistant", "content": f"Secret-{idx}"}],
                "tool_calls_json": [
                    {"tool_name": "repo_grep", "output_preview": f"ToolSecret-{idx}"}
                ],
            },
        )
    await api_env.seed.commit()

    # Invoker sees both aggregated entries
    r_ok = await adm_client.get(f"/api/v1/issues/{issue_key}/gate-executions/{exec_id}/transcript")
    assert r_ok.status_code == 200
    assert len(r_ok.json()["entries"]) == 2
    assert len(r_ok.json()["messages"]) == 2
    assert len(r_ok.json()["tool_calls"]) == 2

    # Non-invoking VIEW viewer sees 2 entries metadata but ALL messages/tool_calls masked
    r_mask = await as_principal(viewer).get(
        f"/api/v1/issues/{issue_key}/gate-executions/{exec_id}/transcript"
    )
    assert r_mask.status_code == 200
    masked = r_mask.json()
    assert len(masked["entries"]) == 2
    assert masked["messages"] == []
    assert masked["tool_calls"] == []
    assert all(e["messages"] == [] and e["tool_calls"] == [] for e in masked["entries"])
    assert "Secret-" not in json.dumps(masked)
    assert "ToolSecret-" not in json.dumps(masked)

    # Direct URL and container-normalization parity
    assert (
        build_transcript_api_url(issue_key, exec_id)
        == f"/api/v1/issues/{issue_key}/gate-executions/{exec_id}/transcript"
    )
    assert build_transcript_ui_link(exec_id) == f"?gateTranscript={exec_id}"
    meta, msgs, tools = _bound_transcript_payloads("not-dict", "not-list", "not-list")
    assert (meta, msgs, tools) == ({}, [], [])


# ---------------------------------------------------------------------------
# 4. Boundary: Payload Size Limits & Multi-Tenant Persistence Isolation
# ---------------------------------------------------------------------------


@pytest.mark.committed_db
@pytest.mark.asyncio
async def test_sec_sndbx_006_payload_size_bounds_and_compaction(
    api_env: ApiEnv,
    make_user: Callable[..., Awaitable[SeededUser]],
    make_project: Callable[..., Awaitable[uuid.UUID]],
    as_principal: Callable[[SeededUser], httpx.AsyncClient],
) -> None:
    """Boundary: persist_gate_transcript bounds oversized raw fields within DB CheckConstraints."""
    admin = await make_user("s6_bnd_adm", workspace_role="WORKSPACE_ADMIN")
    proj_id = await make_project("S6BND", created_by=admin, roles={admin: "PROJECT_ADMIN"})
    await api_env.seed.commit()

    client = as_principal(admin)
    issue_id, _, exec_id = await _seed_execution_and_issue(
        api_env,
        client,
        project_key="S6BND",
        project_id=proj_id,
        invoker_id=admin.id,
        summary="Oversized raw fields boundary",
    )

    # 1. Pure compaction helper check for > 900KB single entries
    giant_msg = {"role": "assistant", "content": "M" * (MAX_SERIALIZED_ARRAY_BYTES + 1000)}
    giant_tool = {
        "tool_name": "repo_read_file",
        "args_redacted": {"blob": "A" * (MAX_SERIALIZED_ARRAY_BYTES + 1000)},
        "output_preview": "B" * 2000,
    }
    compacted_msg = _compact_single_entry(giant_msg, is_tool=False)
    compacted_tool = _compact_single_entry(giant_tool, is_tool=True)
    assert compacted_msg["truncated"] is True
    assert compacted_tool["truncated"] is True

    # 2. End-to-end DB persistence of oversized multi-entry arrays & metadata via fields=
    chunk = "Z" * 50_000
    oversized_msgs = [{"turn_index": i, "role": "user", "content": chunk} for i in range(25)]
    oversized_tools = [
        {
            "call_id": f"t-{i}",
            "tool_name": "repo_read_file",
            "args_redacted": {"path": f"file_{i}.py"},
            "output_preview": chunk,
            "status": "ok",
        }
        for i in range(25)
    ]
    oversized_meta = {"huge_blob": "X" * (MAX_HARNESS_METADATA_BYTES + 5000)}

    row = await persist_gate_transcript(
        api_env.seed,
        workspace_id=api_env.workspace_id,
        project_id=proj_id,
        issue_id=issue_id,
        execution_id=exec_id,
        hook_name="size-bound-gate",
        fields={
            "outcome_status": "approved",
            "harness_metadata": oversized_meta,
            "messages_json": oversized_msgs,
            "tool_calls_json": oversized_tools,
        },
    )
    await api_env.seed.commit()

    assert row.harness_metadata.get("truncated") is True
    assert row.harness_metadata.get("messages_truncated") is True
    assert row.harness_metadata.get("tool_previews_compacted") is True
    assert (
        len(json.dumps(row.messages_json, ensure_ascii=False).encode("utf-8"))
        <= MAX_SERIALIZED_ARRAY_BYTES
    )
    assert (
        len(json.dumps(row.tool_calls_json, ensure_ascii=False).encode("utf-8"))
        <= MAX_SERIALIZED_ARRAY_BYTES
    )
    assert (
        len(json.dumps(row.harness_metadata, ensure_ascii=False).encode("utf-8"))
        <= MAX_HARNESS_METADATA_BYTES
    )

    # 3. Single pathological 1MB entry in both messages_json and tool_calls_json also clamps safely
    row_single = await persist_gate_transcript(
        api_env.seed,
        workspace_id=api_env.workspace_id,
        project_id=proj_id,
        issue_id=issue_id,
        execution_id=exec_id,
        hook_name="single-entry-bound-gate",
        fields={
            "outcome_status": "approved",
            "harness_metadata": {},
            "messages_json": [
                {
                    "role": "assistant",
                    "content": "ok",
                    "metadata": {"huge": "K" * (MAX_SERIALIZED_ARRAY_BYTES + 2000)},
                }
            ],
            "tool_calls_json": [
                {
                    "tool_name": "repo_grep",
                    "output_preview": "ok",
                    "args_redacted": {"big": "B" * 20_000},
                }
                for _ in range(60)
            ],
        },
    )
    await api_env.seed.commit()
    assert row_single.harness_metadata.get("messages_truncated") is True
    assert row_single.harness_metadata.get("tool_calls_truncated") is True
    assert (
        len(json.dumps(row_single.messages_json, ensure_ascii=False).encode("utf-8"))
        <= MAX_SERIALIZED_ARRAY_BYTES
    )
    assert (
        len(json.dumps(row_single.tool_calls_json, ensure_ascii=False).encode("utf-8"))
        <= MAX_SERIALIZED_ARRAY_BYTES
    )
