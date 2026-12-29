# Copyright 2026 Kanban Platform Contributors
# Apache-2.0 License. See LICENSE for details.
# ruff: noqa: E501, PLR0913, PLR0915
"""Causal emission order, deferred WORK_COMPLETED, and ASC keyset tie-breaking tests (KAN-921)."""

from __future__ import annotations

import hashlib
import uuid
from datetime import UTC, datetime
from typing import TYPE_CHECKING, Any

import pytest
from sqlalchemy import select, text

from database.models.activity import ActivityRecord
from database.models.agent_definition import AgentDefinition
from database.models.issues import Issue, IssueComment
from database.models.principals import Principal
from database.models.projects import WorkflowState
from database.models.workflow import (
    WorkflowTransitionExecution,
    WorkflowTransitionHook,
)
from kanban.api.deps import PrincipalContext
from kanban.api.internal.gate_worker import _load_latest_proof_plain
from kanban.api.problems import ProblemException
from kanban.api.v1.schemas.public_share import PublicShareMetadataPolicy
from kanban.issues.workflow_service import complete_work
from kanban.services.activity import ActivityEventType
from kanban.services.activity_feed import (
    decode_activity_cursor,
    encode_activity_cursor,
    get_issue_activity,
    get_project_activity,
)
from kanban.services.public_share_service import (
    PublicShareSessionBundle,
    list_public_issue_history,
)
from kanban.workflows.async_gate import GateCoordinator
from kanban.workflows.gate_types import GateDecision
from kanban.workflows.manifest import compute_hook_manifest_sha256

if TYPE_CHECKING:
    from collections.abc import Awaitable, Callable

    import httpx
    from sqlalchemy.ext.asyncio import AsyncSession

    from kanban.tests.api.conftest import ApiEnv, SeededUser

pytestmark = pytest.mark.committed_db


def _make_proof(issue_key: str, *, with_rc: bool = True) -> dict[str, Any]:
    proof: dict[str, Any] = {
        "qa_dir": f"docs/qa/{issue_key}",
        "artifacts": [f"docs/qa/{issue_key}/unit-test-results.txt"],
        "ci_run_url": "https://github.com/ThumbsUp-HQ/kanban/actions/runs/921",
    }
    if with_rc:
        proof["reality_checker"] = {
            "verdict": "READY",
            "grade": "A",
            "report_path": f"docs/qa/{issue_key}/reality-checker-report.md",
        }
    return proof


def _make_report() -> str:
    return (
        "# Integration Agent Reality-Based Report\n\n"
        "## Reality Check Validation\n- Verified.\n\n"
        "## Complete System Evidence\n- Evidence.\n\n"
        "## Integration Testing Results\n- Passed.\n\n"
        "## Comprehensive Issue Assessment\n- Complete.\n\n"
        "## Realistic Quality Certification\n- Verdict: READY\n- Grade: A\n\n"
        "## Deployment Readiness Assessment\n- Ready.\n"
    )


async def _attach_agent_gate(
    session: AsyncSession,
    workspace_id: uuid.UUID,
    project_id: uuid.UUID,
    to_state_id: uuid.UUID,
    *,
    sort_rank: str = "10",
    name: str = "rc_done_gate",
) -> tuple[WorkflowTransitionHook, AgentDefinition]:
    agent_p = Principal(
        id=uuid.uuid7() if hasattr(uuid, "uuid7") else uuid.uuid4(),
        workspace_id=workspace_id,
        principal_type="AGENT",
        display_name="Reality Checker",
    )
    session.add(agent_p)
    await session.flush()

    agent_def = AgentDefinition(
        id=uuid.uuid7() if hasattr(uuid, "uuid7") else uuid.uuid4(),
        workspace_id=workspace_id,
        project_id=project_id,
        principal_id=agent_p.id,
        slug=f"rc-{uuid.uuid4().hex[:8]}",
        display_name="Reality Checker",
        harness_kind="in_app_sdk",
        provider_kind="openai",
        model_id="gpt-4o",
        timeout_ms=60_000,
    )
    session.add(agent_def)
    await session.flush()

    manifest_sha = compute_hook_manifest_sha256(
        hook_kind="agent_interceptor",
        wasm_module_sha256=None,
        agent_definition_id=agent_def.id,
        allowed_mutable_fields=[],
        failure_policy="fail_closed",
        from_state_id=None,
        to_state_id=to_state_id,
    )
    hook = WorkflowTransitionHook(
        id=uuid.uuid7() if hasattr(uuid, "uuid7") else uuid.uuid4(),
        workspace_id=workspace_id,
        project_id=project_id,
        from_state_id=None,
        to_state_id=to_state_id,
        sort_rank=sort_rank,
        name=name,
        hook_kind="agent_interceptor",
        is_enabled=True,
        wasm_module_sha256=None,
        agent_definition_id=agent_def.id,
        allowed_mutable_fields=[],
        failure_policy="fail_closed",
        manifest_sha256=manifest_sha,
    )
    session.add(hook)
    await session.commit()
    return hook, agent_def


async def test_gated_complete_work_causal_order_and_deferred_work_completed(
    api_env: ApiEnv,
    make_user: Callable[..., Awaitable[SeededUser]],
    make_project: Callable[..., Awaitable[uuid.UUID]],
    as_principal: Callable[..., httpx.AsyncClient],
) -> None:
    """Gated complete_work emits COMMENT_CREATED(N)->GATE_PENDING(N+1), defers WORK_COMPLETED until approval."""
    admin = await make_user("causal_adm", workspace_role="WORKSPACE_ADMIN")
    project_id = await make_project("CAUS", created_by=admin, roles={admin: "PROJECT_ADMIN"})

    done_state = (
        await api_env.seed.execute(
            select(WorkflowState).where(
                WorkflowState.project_id == project_id,
                WorkflowState.state_group == "completed",
            )
        )
    ).scalar_one()
    hook, _ = await _attach_agent_gate(api_env.seed, admin.workspace_id, project_id, done_state.id)

    client = as_principal(admin)
    issue_resp = await client.post(
        "/api/v1/projects/CAUS/issues",
        json={"summary": "Causal order verification"},
    )
    assert issue_resp.status_code == 201
    issue_key = issue_resp.json()["key"]
    issue_id = uuid.UUID(issue_resp.json()["id"])

    bw_resp = await client.post(
        f"/api/v1/issues/{issue_key}/begin-work",
        json={"plan_markdown": "Begin work plan"},
    )
    assert bw_resp.status_code == 200

    proof = _make_proof(issue_key, with_rc=False)
    cw_resp = await client.post(
        f"/api/v1/issues/{issue_key}/complete-work",
        json={"summary_markdown": "Done work summary", "verification_proof": proof},
    )
    assert cw_resp.status_code == 202, cw_resp.text
    exec_id = uuid.UUID(cw_resp.json()["execution_id"])

    # 1. Default GET /activity is strict ASC, exposes chain_seq, and has ZERO premature WORK_COMPLETED
    act_pending_resp = await client.get(f"/api/v1/issues/{issue_key}/activity")
    assert act_pending_resp.status_code == 200
    pending_items = act_pending_resp.json()["items"]
    pending_seqs = [it["chain_seq"] for it in pending_items]
    assert all(isinstance(s, int) and s > 0 for s in pending_seqs)
    assert pending_seqs == sorted(pending_seqs)

    pending_types = [it["event_type"] for it in pending_items]
    assert "WORK_COMPLETED" not in pending_types
    # Last two events from complete_work: COMMENT_CREATED (N) then GATE_PENDING (N+1)
    assert pending_types[-2:] == ["COMMENT_CREATED", "GATE_PENDING"]
    assert pending_seqs[-1] == pending_seqs[-2] + 1

    # 2. Execution verdict_json stores pending_complete_work + verification_proof (no nested verdict_sha256)
    exec_row = await api_env.seed.get(WorkflowTransitionExecution, exec_id)
    assert exec_row is not None
    assert exec_row.verdict_json is not None
    assert exec_row.verdict_json.get("pending_complete_work") is True
    assert exec_row.verdict_json.get("verification_proof") == proof
    assert "verdict_sha256" not in exec_row.verdict_json

    # Simulate pre-existing deterministic attestation key that must survive approval overwrite
    exec_row.verdict_json = {
        **exec_row.verdict_json,
        "commit_attestation": {"verified": True, "commit_sha": "abc123"},
    }
    await api_env.seed.commit()

    # 3. Proof loader reads pending_complete_work while gate is pending
    loaded_plain = await _load_latest_proof_plain(api_env.seed, issue_id)
    assert loaded_plain == proof

    # 4. Approve the gate -> emits COMMENT_CREATED -> GATE_APPROVED -> ISSUE_STATE_CHANGED -> WORK_COMPLETED
    verdict_sha = hashlib.sha256(b"approve-kan921").digest()
    await GateCoordinator.record_decision(
        api_env.seed,
        exec_id,
        hook.id,
        GateDecision(
            decision="approve",
            reason_markdown="All checks verified.",
            verdict_sha256=verdict_sha,
            latency_ms=250,
            grade="A",
        ),
    )
    await api_env.seed.commit()

    # Duplicate idempotent approve does not emit second WORK_COMPLETED
    await GateCoordinator.record_decision(
        api_env.seed,
        exec_id,
        hook.id,
        GateDecision(
            decision="approve",
            reason_markdown="All checks verified.",
            verdict_sha256=verdict_sha,
            latency_ms=250,
            grade="A",
        ),
    )
    await api_env.seed.commit()

    await api_env.seed.refresh(exec_row)
    assert exec_row.status == "approved"
    assert exec_row.verdict_json is not None
    assert "pending_complete_work" not in exec_row.verdict_json
    assert exec_row.verdict_json.get("commit_attestation") == {
        "verified": True,
        "commit_sha": "abc123",
    }

    act_done_resp = await client.get(f"/api/v1/issues/{issue_key}/activity")
    assert act_done_resp.status_code == 200
    done_items = act_done_resp.json()["items"]
    done_seqs = [it["chain_seq"] for it in done_items]
    assert done_seqs == sorted(done_seqs)

    # Strict causal tail after GATE_PENDING
    gate_idx = next(i for i, it in enumerate(done_items) if it["event_type"] == "GATE_PENDING")
    tail_types = [it["event_type"] for it in done_items[gate_idx:]]
    assert tail_types == [
        "GATE_PENDING",
        "COMMENT_CREATED",
        "GATE_APPROVED",
        "ISSUE_STATE_CHANGED",
        "WORK_COMPLETED",
    ]
    work_items = [it for it in done_items if it["event_type"] == "WORK_COMPLETED"]
    assert len(work_items) == 1
    assert work_items[0]["payload"]["qa_dir"] == proof["qa_dir"]

    # Explicit order=desc reverses exact chain_seq order
    desc_resp = await client.get(f"/api/v1/issues/{issue_key}/activity?order=desc")
    assert desc_resp.status_code == 200
    assert [it["chain_seq"] for it in desc_resp.json()["items"]] == list(reversed(done_seqs))

    # Plain proof loader falls back to WORK_COMPLETED once approved, returns None on empty pending or DB error
    assert await _load_latest_proof_plain(api_env.seed, issue_id) == proof

    from unittest.mock import AsyncMock, MagicMock  # noqa: PLC0415

    bad_sess = AsyncMock()
    bad_sess.execute.side_effect = RuntimeError("db error")
    assert await _load_latest_proof_plain(bad_sess, issue_id) is None

    empty_exec = MagicMock(spec=WorkflowTransitionExecution)
    empty_exec.verdict_json = {"pending_complete_work": True, "verification_proof": {}}
    res_none = MagicMock()
    res_none.scalar_one_or_none.return_value = None
    res_empty_exec = MagicMock()
    res_empty_exec.scalar_one_or_none.return_value = empty_exec
    sess_empty_pending = AsyncMock()
    sess_empty_pending.execute.side_effect = [res_none, res_empty_exec]
    assert await _load_latest_proof_plain(sess_empty_pending, issue_id) is None


async def test_gated_complete_work_reject_stale_timeout_cancel_never_emit_work_completed(
    api_env: ApiEnv,
    make_user: Callable[..., Awaitable[SeededUser]],
    make_project: Callable[..., Awaitable[uuid.UUID]],
    as_principal: Callable[..., httpx.AsyncClient],
) -> None:
    """Reject, stale-cancel, record_failure timeout, and operator cancel never emit WORK_COMPLETED."""
    admin = await make_user("rej_adm", workspace_role="WORKSPACE_ADMIN")
    project_id = await make_project("REJ9", created_by=admin, roles={admin: "PROJECT_ADMIN"})
    done_state = (
        await api_env.seed.execute(
            select(WorkflowState).where(
                WorkflowState.project_id == project_id,
                WorkflowState.state_group == "completed",
            )
        )
    ).scalar_one()
    hook, _ = await _attach_agent_gate(api_env.seed, admin.workspace_id, project_id, done_state.id)
    client = as_principal(admin)

    async def _submit_pending(label: str) -> tuple[str, uuid.UUID, uuid.UUID]:
        cr = await client.post("/api/v1/projects/REJ9/issues", json={"summary": label})
        assert cr.status_code == 201
        ikey = cr.json()["key"]
        iid = uuid.UUID(cr.json()["id"])
        cw = await client.post(
            f"/api/v1/issues/{ikey}/complete-work",
            json={
                "summary_markdown": "Summary",
                "verification_proof": _make_proof(ikey, with_rc=False),
            },
        )
        assert cw.status_code == 202
        return ikey, iid, uuid.UUID(cw.json()["execution_id"])

    # 1. Reject
    _, iid_rej, eid_rej = await _submit_pending("Reject path")
    await GateCoordinator.record_decision(
        api_env.seed,
        eid_rej,
        hook.id,
        GateDecision(
            decision="reject",
            reason_markdown="Missing proof artifact.",
            verdict_sha256=hashlib.sha256(b"rej").digest(),
            latency_ms=100,
            grade="C",
        ),
    )
    await api_env.seed.commit()

    # 2. Stale snapshot cancel
    _, iid_stale, eid_stale = await _submit_pending("Stale path")
    stale_issue = await api_env.seed.get(Issue, iid_stale)
    assert stale_issue is not None
    stale_issue.summary = "Mutated concurrently"
    await api_env.seed.commit()
    await GateCoordinator.record_decision(
        api_env.seed,
        eid_stale,
        hook.id,
        GateDecision(
            decision="approve",
            reason_markdown="Looks good",
            verdict_sha256=hashlib.sha256(b"stale").digest(),
            latency_ms=80,
            grade="A",
        ),
    )
    await api_env.seed.commit()

    # 3. Record failure timeout
    _, iid_to, eid_to = await _submit_pending("Timeout path")
    await GateCoordinator.record_failure(api_env.seed, eid_to, hook.id, "GATE_TIMEOUT")
    await api_env.seed.commit()

    # 4. Operator cancel
    _, iid_can, eid_can = await _submit_pending("Cancel path")
    admin_ctx = PrincipalContext(
        principal_id=admin.id, workspace_id=admin.workspace_id, token_scopes=("session",)
    )
    await GateCoordinator.cancel(api_env.seed, eid_can, admin_ctx)
    await api_env.seed.commit()

    for iid, eid in (
        (iid_rej, eid_rej),
        (iid_stale, eid_stale),
        (iid_to, eid_to),
        (iid_can, eid_can),
    ):
        wc_count = (
            (
                await api_env.seed.execute(
                    select(ActivityRecord).where(
                        ActivityRecord.object_id == iid,
                        ActivityRecord.event_type == ActivityEventType.WORK_COMPLETED.value,
                    )
                )
            )
            .scalars()
            .all()
        )
        assert wc_count == []
        ex = await api_env.seed.get(WorkflowTransitionExecution, eid)
        assert ex is not None
        assert "pending_complete_work" not in (ex.verdict_json or {})


async def test_sync_hook_failure_rolls_back_comment_and_activity_atomically(
    api_env: ApiEnv,
    make_user: Callable[..., Awaitable[SeededUser]],
    make_project: Callable[..., Awaitable[uuid.UUID]],
    as_principal: Callable[..., httpx.AsyncClient],
) -> None:
    """Sync deterministic gate rejection in complete_work rolls back IssueComment & COMMENT_CREATED."""
    admin = await make_user("sync_adm", workspace_role="WORKSPACE_ADMIN")
    project_id = await make_project("SYNC9", created_by=admin, roles={admin: "PROJECT_ADMIN"})
    done_state = (
        await api_env.seed.execute(
            select(WorkflowState).where(
                WorkflowState.project_id == project_id,
                WorkflowState.state_group == "completed",
            )
        )
    ).scalar_one()

    manifest_sha = compute_hook_manifest_sha256(
        hook_kind="ci_check_run",
        wasm_module_sha256=None,
        agent_definition_id=None,
        allowed_mutable_fields=[],
        failure_policy="fail_closed",
        from_state_id=None,
        to_state_id=done_state.id,
    )
    hook = WorkflowTransitionHook(
        id=uuid.uuid7() if hasattr(uuid, "uuid7") else uuid.uuid4(),
        workspace_id=admin.workspace_id,
        project_id=project_id,
        from_state_id=None,
        to_state_id=done_state.id,
        sort_rank="05",
        name="ci_required",
        hook_kind="ci_check_run",
        is_enabled=True,
        wasm_module_sha256=None,
        agent_definition_id=None,
        allowed_mutable_fields=[],
        failure_policy="fail_closed",
        manifest_sha256=manifest_sha,
    )
    api_env.seed.add(hook)
    await api_env.seed.commit()

    client = as_principal(admin)
    cr = await client.post("/api/v1/projects/SYNC9/issues", json={"summary": "Sync rollback"})
    assert cr.status_code == 201
    ikey = cr.json()["key"]
    iid = uuid.UUID(cr.json()["id"])

    assert (await client.post(f"/api/v1/issues/{ikey}/begin-work", json={})).status_code == 200
    # Missing head_sha causes ci_check_run deterministic gate to fail with 409 PROVENANCE_ATTESTATION_FAILED
    cw = await client.post(
        f"/api/v1/issues/{ikey}/complete-work",
        json={
            "summary_markdown": _make_report(),
            "verification_proof": _make_proof(ikey, with_rc=True),
        },
    )
    assert cw.status_code == 409, cw.text

    comments = (
        (await api_env.seed.execute(select(IssueComment).where(IssueComment.issue_id == iid)))
        .scalars()
        .all()
    )
    assert comments == []
    acts = (
        (
            await api_env.seed.execute(
                select(ActivityRecord).where(
                    ActivityRecord.object_id == iid,
                    ActivityRecord.event_type.in_(["COMMENT_CREATED", "WORK_COMPLETED"]),
                )
            )
        )
        .scalars()
        .all()
    )
    assert acts == []


async def test_ungated_complete_work_causal_order(
    api_env: ApiEnv,
    make_user: Callable[..., Awaitable[SeededUser]],
    make_project: Callable[..., Awaitable[uuid.UUID]],
    as_principal: Callable[..., httpx.AsyncClient],
) -> None:
    """Ungated complete_work emits COMMENT_CREATED -> ISSUE_STATE_CHANGED -> WORK_COMPLETED in chain_seq ASC."""
    admin = await make_user("ungated_adm", workspace_role="WORKSPACE_ADMIN")
    await make_project("UNG9", created_by=admin, roles={admin: "PROJECT_ADMIN"})
    caller = PrincipalContext(
        principal_id=admin.id, workspace_id=admin.workspace_id, token_scopes=("session",)
    )
    client = as_principal(admin)

    cr = await client.post("/api/v1/projects/UNG9/issues", json={"summary": "Ungated causal check"})
    assert cr.status_code == 201
    issue_key = cr.json()["key"]

    await complete_work(
        api_env.seed,
        caller,
        issue_key,
        _make_report(),
        verification_proof=_make_proof(issue_key, with_rc=True),
    )
    await api_env.seed.commit()

    feed = await get_issue_activity(api_env.seed, caller, issue_key)
    types = [it.event_type for it in feed.items]
    seqs = [it.chain_seq for it in feed.items]
    assert seqs == sorted(seqs)
    assert types == ["ISSUE_CREATED", "COMMENT_CREATED", "ISSUE_STATE_CHANGED", "WORK_COMPLETED"]


async def test_equal_timestamp_chain_seq_tie_breaking_cursor_and_public_share(
    api_env: ApiEnv,
    make_user: Callable[..., Awaitable[SeededUser]],
    make_project: Callable[..., Awaitable[uuid.UUID]],
    as_principal: Callable[..., httpx.AsyncClient],
) -> None:
    """Equal timestamps with sub-ms .123456 paginate strictly by chain_seq without skips/dups."""
    admin = await make_user("tie_adm", workspace_role="WORKSPACE_ADMIN")
    proj_id = await make_project("TIE9", created_by=admin, roles={admin: "PROJECT_ADMIN"})
    client = as_principal(admin)

    cr = await client.post("/api/v1/projects/TIE9/issues", json={"summary": "Tie breaker"})
    assert cr.status_code == 201
    ikey = cr.json()["key"]
    iid = uuid.UUID(cr.json()["id"])

    # Exact non-round microsecond timestamp that loses precision in float64 ns conversion,
    # placed strictly after ISSUE_CREATED clock_timestamp() within the active partition.
    from datetime import timedelta  # noqa: PLC0415

    tied_ts = datetime.now(UTC).replace(microsecond=123456) + timedelta(seconds=10)
    # Reverse UUID ordering relative to chain_seq to prove tie-breaking uses chain_seq, not id
    forced_ids = [
        uuid.UUID("ffffffff-ffff-4fff-8fff-000000000005"),
        uuid.UUID("ffffffff-ffff-4fff-8fff-000000000004"),
        uuid.UUID("ffffffff-ffff-4fff-8fff-000000000003"),
        uuid.UUID("ffffffff-ffff-4fff-8fff-000000000002"),
        uuid.UUID("ffffffff-ffff-4fff-8fff-000000000001"),
    ]
    for idx, forced_id in enumerate(forced_ids):
        await api_env.seed.execute(
            text(
                "INSERT INTO activity_records ("
                "  id, workspace_id, object_id, object_type, actor_id, event_type, payload, recorded_at"
                ") VALUES ("
                "  :id, :ws, :oid, 'issue'::object_kind, :actor, 'ISSUE_FIELD_CHANGED', "
                "  CAST(:payload AS jsonb), :rec_at"
                ")"
            ),
            {
                "id": forced_id,
                "ws": admin.workspace_id,
                "oid": iid,
                "actor": admin.id,
                "payload": f'{{"field": "state_id", "seq_idx": {idx}}}',
                "rec_at": tied_ts,
            },
        )
    await api_env.seed.commit()

    # Exact microsecond cursor round-trip unit verification
    tok = encode_activity_cursor(iid, "all", "asc", tied_ts, 777)
    dec_ts, dec_seq = decode_activity_cursor(tok, iid, "all", "asc")
    assert dec_ts == tied_ts
    assert dec_seq == 777

    # Negative chain_seq rejected
    neg_tok = encode_activity_cursor(iid, "all", "asc", tied_ts, -1)
    with pytest.raises(ProblemException) as exc_neg:
        decode_activity_cursor(neg_tok, iid, "all", "asc")
    assert exc_neg.value.status == 422

    # Paginate ASC with limit=2 across equal timestamps
    asc_ids: list[str] = []
    asc_seqs: list[int] = []
    cursor: str | None = None
    while True:
        url = f"/api/v1/issues/{ikey}/activity?limit=2" + (f"&cursor={cursor}" if cursor else "")
        resp = await client.get(url)
        assert resp.status_code == 200
        data = resp.json()
        asc_ids.extend(it["id"] for it in data["items"])
        asc_seqs.extend(it["chain_seq"] for it in data["items"])
        cursor = data["next_cursor"]
        if cursor is None:
            break

    assert len(asc_ids) == 6
    assert len(set(asc_ids)) == 6
    assert asc_seqs == sorted(asc_seqs)
    assert asc_ids[1:] == [str(u) for u in forced_ids]

    # Paginate DESC with limit=2 across equal timestamps -> exact reverse
    desc_ids: list[str] = []
    cursor = None
    while True:
        url = f"/api/v1/issues/{ikey}/activity?order=desc&limit=2" + (
            f"&cursor={cursor}" if cursor else ""
        )
        resp = await client.get(url)
        assert resp.status_code == 200
        data = resp.json()
        desc_ids.extend(it["id"] for it in data["items"])
        cursor = data["next_cursor"]
        if cursor is None:
            break

    assert desc_ids == list(reversed(asc_ids))

    # Project feed default order is ASC with chain_seq tie-breaking
    caller = PrincipalContext(
        principal_id=admin.id, workspace_id=admin.workspace_id, token_scopes=("session",)
    )
    proj_feed = await get_project_activity(api_env.seed, caller, "TIE9")
    proj_seqs = [it.chain_seq for it in proj_feed.items]
    assert proj_seqs == sorted(proj_seqs)

    # Public share issue history orders equal timestamps by chain_seq ASC, not random UUID
    from types import SimpleNamespace  # noqa: PLC0415

    from database.models.projects import Project  # noqa: PLC0415

    proj_row = await api_env.seed.get(Project, proj_id)
    assert proj_row is not None
    fake_share = SimpleNamespace(
        metadata_policy=PublicShareMetadataPolicy(show_history=True),
    )
    pub_bundle = PublicShareSessionBundle(
        session=api_env.seed,
        share=fake_share,  # type: ignore[arg-type]
        project=proj_row,
        effective_views=("list",),
        effective_default_view="list",
    )
    pub_hist = await list_public_issue_history(pub_bundle, ikey)
    pub_ids = [str(it.id) for it in pub_hist.items]
    assert pub_ids[1:] == [str(u) for u in forced_ids]
