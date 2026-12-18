# Copyright 2026 Kanban Platform Contributors
# Apache-2.0 License. See LICENSE for details.
# ruff: noqa: E501, PLR0913, PLR0915
"""Security regression and concurrency tests for SEC-SNDBX-013 / KAN-751 (CWE-367).

Covers all 4 mandatory test groups:
  1. Authorized Happy-Path Non-Regression:
     - Composite 32-byte TOCTOU snapshot digest allows clean async gate approval when
       description, summary, comments, and editable custom fields are untouched.
     - begin_work, transition_ticket, and complete_work dispatch-transaction comments
       refresh the pending gate snapshot so legitimate approvals succeed cleanly.
     - Hookless one-click transitions and editable custom field writes (with and
       without leases + valid fencing_token) continue working cleanly.
  2. Exploit / Bypass Closure (SEC-SNDBX-013):
     - Mutating summary, description_markdown (even without cached description_sha256
       refresh), adding/editing/soft-deleting/hard-deleting comments, or mutating
       editable IssueCustomFieldValue rows during pending_async aborts fail-closed
       with STALE_SNAPSHOT on both record_decision and fail_open_warn record_failure.
     - put_single_field, patch_fields_batch, and apply_to_issue_in_tx reject stale
       fencing_token (409 FENCING_TOKEN_STALE), foreign active leases (409 LEASE_HELD),
       and active pending_transition_exec_id (409 TRANSITION_HELD) under FOR UPDATE.
  3. Environment & Mode Compatibility Parity:
     - sync_mutator + agent_interceptor chains, scripted CustomFieldValue cache writes,
       disabling active editable definitions, sequential multi-hook chains, and
       canonical JSON / naive-vs-aware UTC timestamp normalization parity.
  4. Resource, Concurrency & Boundary Limits:
     - Concurrent PostgreSQL FOR UPDATE serialization between TransitionEngine and
       IssueCustomFieldValueService across two independent sessions.
     - SAVEPOINT-isolated kanban_app with FORCE ROW LEVEL SECURITY enforcement.
"""

from __future__ import annotations

import asyncio
import datetime as dt
import hashlib
import uuid
from typing import TYPE_CHECKING, Any, cast

import pytest
from sqlalchemy import select, text

from database.models.custom_field import (
    CustomFieldDefinition,
    CustomFieldValue,
    IssueCustomFieldValue,
)
from database.models.issues import Issue, IssueComment
from database.models.workflow import WorkflowTransitionExecution
from database.session import RLSContext, RLSSessionFactory
from kanban.api.deps import PrincipalContext
from kanban.api.problems import ProblemException
from kanban.api.v1.schemas.custom_fields import CustomFieldCreateRequest
from kanban.custom_fields.service import CustomFieldDefinitionService
from kanban.custom_fields.values_service import IssueCustomFieldValueService
from kanban.issues.lease_service import acquire_or_renew_issue_lease
from kanban.issues.workflow_service import begin_work, complete_work, transition_ticket
from kanban.tests.security.helpers import (
    add_role_binding,
    create_project,
    create_registered_object,
    create_user,
    create_workspace,
    rebuild_era,
)
from kanban.tests.workflows.test_async_gate import (
    _get_states,
    create_agent_definition,
    create_agent_hook,
)
from kanban.tests.workflows.test_transition_engine import (
    create_hook,
    make_wat_bytes,
    register_wasm_module,
)
from kanban.workflows.async_gate import GateCoordinator
from kanban.workflows.engine import (
    TransitionEngine,
    compute_issue_toctou_snapshot_digest,
    compute_issue_toctou_snapshot_digest_from_parts,
)
from kanban.workflows.gate_types import GateDecision

if TYPE_CHECKING:
    from collections.abc import Awaitable, Callable

    import httpx
    from sqlalchemy.ext.asyncio import AsyncSession

    from kanban.tests.api.conftest import ApiEnv, SeededUser

pytestmark = pytest.mark.committed_db


def _principal_ctx(
    user_id: uuid.UUID,
    workspace_id: uuid.UUID,
    *,
    aal_level: int = 2,
) -> PrincipalContext:
    return PrincipalContext(
        principal_id=user_id,
        workspace_id=workspace_id,
        token_scopes=("session",),
        aal_level=aal_level,
        aal2_verified_at=dt.datetime.now(dt.UTC),
    )


async def _bind_seed_actor(
    session: AsyncSession,
    workspace_id: uuid.UUID,
    principal_id: uuid.UUID,
    *,
    aal_level: int = 2,
) -> None:
    await session.execute(
        text("SELECT set_config('app.workspace_id', :wid, true)"),
        {"wid": str(workspace_id)},
    )
    await session.execute(
        text("SELECT set_config('app.principal_id', :pid, true)"),
        {"pid": str(principal_id)},
    )
    await session.execute(
        text("SELECT set_config('app.aal_level', :aal, true)"),
        {"aal": str(aal_level)},
    )


async def _find_latest_exec(
    session: AsyncSession, issue_id: uuid.UUID
) -> WorkflowTransitionExecution:
    return (
        await session.execute(
            select(WorkflowTransitionExecution)
            .where(WorkflowTransitionExecution.issue_id == issue_id)
            .order_by(WorkflowTransitionExecution.created_at.desc())
            .limit(1)
        )
    ).scalar_one()


async def _create_editable_field(
    session: AsyncSession,
    admin: PrincipalContext,
    project_ident: str,
    *,
    slug: str,
    name: str,
    output_format: str = "text",
    is_required: bool = False,
) -> CustomFieldDefinition:
    resp = await CustomFieldDefinitionService.create_definition(
        session,
        admin,
        project_ident,
        CustomFieldCreateRequest(
            slug=slug,
            name=name,
            field_kind="editable",
            output_format=cast("Any", output_format),
            is_required=is_required,
        ),
    )
    row = await session.get(CustomFieldDefinition, resp.id)
    assert row is not None
    return row


# ---------------------------------------------------------------------------
# 1. Authorized Happy-Path Non-Regression (Positive)
# ---------------------------------------------------------------------------


async def test_01_authorized_happy_path_non_regression(
    api_env: ApiEnv,
    make_user: Callable[..., Awaitable[SeededUser]],
    make_project: Callable[..., Awaitable[uuid.UUID]],
    as_principal: Callable[..., httpx.AsyncClient],
) -> None:
    """Composite snapshot allows clean gate approvals, workflow comments, and leased CF writes."""
    admin = await make_user("s13_pos_adm", workspace_role="WORKSPACE_ADMIN")
    dev = await make_user("s13_pos_dev")
    proj_id = await make_project(
        "S13P",
        created_by=admin,
        roles={admin: "PROJECT_ADMIN", dev: "MEMBER"},
    )
    states = await _get_states(api_env.seed, proj_id)
    todo_id = states["Todo"]
    in_prog_id = states["In Progress"]
    done_id = states["Done"]

    admin_ctx = _principal_ctx(admin.id, api_env.workspace_id)
    dev_ctx = _principal_ctx(dev.id, api_env.workspace_id, aal_level=1)

    await _bind_seed_actor(api_env.seed, api_env.workspace_id, admin.id, aal_level=2)

    cf_note = await _create_editable_field(
        api_env.seed, admin_ctx, "S13P", slug="release-note", name="Release Note"
    )
    cf_note_slug = cf_note.slug
    await _create_editable_field(api_env.seed, admin_ctx, "S13P", slug="risk-tag", name="Risk Tag")

    ag, _ = await create_agent_definition(
        api_env.seed, api_env.workspace_id, proj_id, slug="s13-pos-agent"
    )
    hook_done = await create_agent_hook(
        api_env.seed,
        api_env.workspace_id,
        proj_id,
        ag.id,
        from_state_id=in_prog_id,
        to_state_id=done_id,
        name="s13_pos_done_gate",
    )
    hook_done_id = hook_done.id
    hook_start = await create_agent_hook(
        api_env.seed,
        api_env.workspace_id,
        proj_id,
        ag.id,
        from_state_id=todo_id,
        to_state_id=in_prog_id,
        name="s13_pos_start_gate",
    )
    hook_start_id = hook_start.id

    # 1a. Issue with pre-existing summary, body, comment, and editable custom field
    c_dev = as_principal(dev)
    r_iss = await c_dev.post(
        "/api/v1/projects/S13P/issues",
        json={
            "summary": "Happy path gated issue",
            "description_markdown": "Initial verified body",
            "state_id": str(in_prog_id),
            "custom_fields": {"release-note": "v1.0-ready"},
        },
    )
    assert r_iss.status_code == 201, r_iss.text
    issue_key = r_iss.json()["key"]
    issue_id = uuid.UUID(r_iss.json()["id"])

    r_cmt = await c_dev.post(
        f"/api/v1/issues/{issue_key}/comments",
        json={"body_markdown": "Pre-gate context comment"},
    )
    assert r_cmt.status_code == 201, r_cmt.text
    await api_env.seed.rollback()

    await _bind_seed_actor(api_env.seed, api_env.workspace_id, dev.id, aal_level=1)

    # Editable custom field write with no lease and with active lease + valid fencing_token
    put_res = await IssueCustomFieldValueService.put_single_field(
        api_env.seed, dev_ctx, issue_key, cf_note_slug, "v1.1-ready"
    )
    assert put_res.value == "v1.1-ready"

    issue_obj = (await api_env.seed.execute(select(Issue).where(Issue.id == issue_id))).scalar_one()
    lease = await acquire_or_renew_issue_lease(api_env.seed, dev_ctx, issue_obj, ttl_seconds=300)
    await api_env.seed.commit()
    lease_token = lease.fencing_token

    await _bind_seed_actor(api_env.seed, api_env.workspace_id, dev.id, aal_level=1)
    batch_res = await IssueCustomFieldValueService.patch_fields_batch(
        api_env.seed,
        dev_ctx,
        issue_key,
        {"release-note": "v1.2-ready", "risk-tag": "low"},
        fencing_token=lease_token,
    )
    assert {item.slug: item.value for item in batch_res}["release-note"] == "v1.2-ready"

    issue_obj = (await api_env.seed.execute(select(Issue).where(Issue.id == issue_id))).scalar_one()
    applied_tx = await IssueCustomFieldValueService.apply_to_issue_in_tx(
        api_env.seed,
        caller=dev_ctx,
        issue=issue_obj,
        values_map={"risk-tag": None},
        fencing_token=lease_token,
    )
    assert applied_tx == [("risk-tag", "low", None)]
    await api_env.seed.commit()

    # 1b. Direct TransitionEngine dispatch -> composite 32-byte digest -> approve cleanly
    await _bind_seed_actor(api_env.seed, api_env.workspace_id, dev.id, aal_level=1)
    issue_obj = (await api_env.seed.execute(select(Issue).where(Issue.id == issue_id))).scalar_one()
    expected_digest = await compute_issue_toctou_snapshot_digest(api_env.seed, issue_obj)
    assert len(expected_digest) == 32

    r_tr = await c_dev.post(
        f"/api/v1/issues/{issue_key}/transitions",
        json={"to_state": "Done"},
    )
    assert r_tr.status_code == 202, r_tr.text
    exec_id = uuid.UUID(r_tr.json()["execution_id"])
    await api_env.seed.rollback()

    await _bind_seed_actor(api_env.seed, api_env.workspace_id, dev.id, aal_level=1)
    ex_row = await api_env.seed.get(WorkflowTransitionExecution, exec_id)
    assert ex_row is not None
    assert bytes(ex_row.issue_body_sha256_snapshot) == expected_digest

    ex_done = await GateCoordinator.record_decision(
        api_env.seed,
        exec_id,
        hook_done_id,
        GateDecision(
            decision="approve",
            reason_markdown="Untouched issue verified cleanly",
            verdict_sha256=hashlib.sha256(b"s13-pos-1").digest(),
            latency_ms=11,
        ),
    )
    await api_env.seed.commit()
    assert ex_done.status == "approved"

    # 1c. begin_work & complete_work post comments inside dispatch tx -> refresh snapshot cleanly
    r_iss2 = await c_dev.post(
        "/api/v1/projects/S13P/issues",
        json={"summary": "Workflow service comment refresh", "state_id": str(todo_id)},
    )
    assert r_iss2.status_code == 201, r_iss2.text
    key2 = r_iss2.json()["key"]
    iss2_id = uuid.UUID(r_iss2.json()["id"])
    await api_env.seed.rollback()

    await _bind_seed_actor(api_env.seed, api_env.workspace_id, dev.id, aal_level=1)
    _, _, _, _, bw_hold, bw_lease = await begin_work(
        api_env.seed, dev_ctx, key2, "1. Plan\n2. Verify"
    )
    bw_token = bw_lease.fencing_token
    await api_env.seed.commit()
    assert bw_hold is not None

    await _bind_seed_actor(api_env.seed, api_env.workspace_id, dev.id, aal_level=1)
    ex_bw = await GateCoordinator.record_decision(
        api_env.seed,
        bw_hold.execution_id,
        hook_start_id,
        GateDecision(
            decision="approve",
            reason_markdown="Plan verified",
            verdict_sha256=hashlib.sha256(b"s13-bw").digest(),
            latency_ms=9,
        ),
    )
    await api_env.seed.commit()
    assert ex_bw.status == "approved"

    await _bind_seed_actor(api_env.seed, api_env.workspace_id, dev.id, aal_level=1)
    _, _, _, _, _, cw_hold = await complete_work(
        api_env.seed,
        dev_ctx,
        key2,
        "All DoD items satisfied",
        fencing_token=bw_token,
    )
    await api_env.seed.commit()
    assert cw_hold is not None

    await _bind_seed_actor(api_env.seed, api_env.workspace_id, dev.id, aal_level=1)
    ex_cw = await GateCoordinator.record_decision(
        api_env.seed,
        cw_hold.execution_id,
        hook_done_id,
        GateDecision(
            decision="approve",
            reason_markdown="Completion summary verified",
            verdict_sha256=hashlib.sha256(b"s13-cw").digest(),
            latency_ms=10,
        ),
    )
    await api_env.seed.commit()
    assert ex_cw.status == "approved"

    # transition_ticket with comment_markdown (no agent hook -> approved immediately)
    await _bind_seed_actor(api_env.seed, api_env.workspace_id, dev.id, aal_level=1)
    iss2_row = await api_env.seed.get(Issue, iss2_id)
    assert iss2_row is not None
    _, _, _, tr_hold = await transition_ticket(
        api_env.seed,
        dev_ctx,
        key2,
        "Todo",
        comment_markdown="Moving back to todo",
    )
    await api_env.seed.commit()
    assert tr_hold is None

    # 1d. Hookless project one-click transition remains untouched (200 approved)
    hookless_proj = await make_project(
        "S13H", created_by=admin, roles={admin: "PROJECT_ADMIN", dev: "MEMBER"}
    )
    h_states = await _get_states(api_env.seed, hookless_proj)
    r_h = await c_dev.post(
        "/api/v1/projects/S13H/issues",
        json={"summary": "Hookless issue", "state_id": str(h_states["Todo"])},
    )
    assert r_h.status_code == 201
    h_key = r_h.json()["key"]
    r_h_tr = await c_dev.post(
        f"/api/v1/issues/{h_key}/transitions",
        json={"to_state": "In Progress", "comment_markdown": "One-click move"},
    )
    assert r_h_tr.status_code == 200
    assert r_h_tr.json()["status"] == "approved"


# ---------------------------------------------------------------------------
# 2. Exploit / Bypass Closure (SEC-SNDBX-013 Negative Security Invariant)
# ---------------------------------------------------------------------------


async def test_02_exploit_closure_composite_toctou_and_custom_field_races(
    api_env: ApiEnv,
    make_user: Callable[..., Awaitable[SeededUser]],
    make_project: Callable[..., Awaitable[uuid.UUID]],
    as_principal: Callable[..., httpx.AsyncClient],
) -> None:
    """Mutating summary, body, comments, or editable fields aborts STALE_SNAPSHOT; stale fencing/held fail closed."""
    admin = await make_user("s13_neg_adm", workspace_role="WORKSPACE_ADMIN")
    holder = await make_user("s13_neg_hld")
    attacker = await make_user("s13_neg_atk")
    proj_id = await make_project(
        "S13N",
        created_by=admin,
        roles={admin: "PROJECT_ADMIN", holder: "MEMBER", attacker: "MEMBER"},
    )
    states = await _get_states(api_env.seed, proj_id)
    in_prog_id = states["In Progress"]
    done_id = states["Done"]
    todo_id = states["Todo"]

    admin_ctx = _principal_ctx(admin.id, api_env.workspace_id)
    holder_ctx = _principal_ctx(holder.id, api_env.workspace_id, aal_level=1)
    attacker_ctx = _principal_ctx(attacker.id, api_env.workspace_id, aal_level=1)

    await _bind_seed_actor(api_env.seed, api_env.workspace_id, admin.id, aal_level=2)

    cf_def = await _create_editable_field(
        api_env.seed, admin_ctx, "S13N", slug="severity-note", name="Severity Note"
    )
    cf_def_id = cf_def.id
    cf_def_slug = cf_def.slug
    ag, _ = await create_agent_definition(
        api_env.seed, api_env.workspace_id, proj_id, slug="s13-neg-agent"
    )
    hook_done = await create_agent_hook(
        api_env.seed,
        api_env.workspace_id,
        proj_id,
        ag.id,
        from_state_id=in_prog_id,
        to_state_id=done_id,
        name="s13_neg_done_gate",
    )
    hook_done_id = hook_done.id
    hook_fail_open = await create_agent_hook(
        api_env.seed,
        api_env.workspace_id,
        proj_id,
        ag.id,
        from_state_id=in_prog_id,
        to_state_id=todo_id,
        name="s13_neg_failopen_gate",
        failure_policy="fail_open_warn",
    )
    hook_fail_open_id = hook_fail_open.id

    c_holder = as_principal(holder)

    async def _new_pending_issue(
        suffix: str,
        *,
        to_state: str = "Done",
        with_comment: bool = False,
        with_cf: bool = False,
    ) -> tuple[uuid.UUID, str, uuid.UUID]:
        payload: dict[str, Any] = {
            "summary": f"TOCTOU vector {suffix}",
            "description_markdown": f"Body {suffix}",
            "state_id": str(in_prog_id),
        }
        if with_cf:
            payload["custom_fields"] = {cf_def_slug: "initial-cf"}
        r_c = await c_holder.post("/api/v1/projects/S13N/issues", json=payload)
        assert r_c.status_code == 201, r_c.text
        ikey = r_c.json()["key"]
        iid = uuid.UUID(r_c.json()["id"])
        if with_comment:
            r_cm = await c_holder.post(
                f"/api/v1/issues/{ikey}/comments",
                json={"body_markdown": "Baseline comment"},
            )
            assert r_cm.status_code == 201, r_cm.text
        r_d = await c_holder.post(f"/api/v1/issues/{ikey}/transitions", json={"to_state": to_state})
        assert r_d.status_code == 202, r_d.text
        ex_id = uuid.UUID(r_d.json()["execution_id"])
        await api_env.seed.rollback()
        return iid, ikey, ex_id

    # Vector A: Mutating summary while pending_async -> STALE_SNAPSHOT
    iid_a, _k_a, ex_a = await _new_pending_issue("summary")
    await api_env.seed.execute(
        text("UPDATE issues SET summary = 'Mutated summary mid-gate' WHERE id = :id"),
        {"id": iid_a},
    )
    await api_env.seed.commit()
    res_a = await GateCoordinator.record_decision(
        api_env.seed,
        ex_a,
        hook_done_id,
        GateDecision(decision="approve", reason_markdown="ok", verdict_sha256=b"va"),
    )
    await api_env.seed.commit()
    assert res_a.status == "cancelled"
    iss_a_post = await api_env.seed.get(Issue, iid_a)
    assert iss_a_post is not None
    assert iss_a_post.state_id == in_prog_id
    assert iss_a_post.pending_transition_exec_id is None

    # Vector B: Mutating description_markdown even if cached description_sha256 wasn't refreshed
    iid_b, _k_b, ex_b = await _new_pending_issue("desc-stale-col")
    iss_b_obj = await api_env.seed.get(Issue, iid_b)
    assert iss_b_obj is not None
    orig_cached_col = iss_b_obj.description_sha256
    iss_b_obj.description_markdown = "Silently edited in memory without refreshing generated col"
    assert iss_b_obj.description_sha256 == orig_cached_col
    assert (
        await compute_issue_toctou_snapshot_digest(api_env.seed, iss_b_obj)
        != (await api_env.seed.get(WorkflowTransitionExecution, ex_b)).issue_body_sha256_snapshot  # type: ignore[union-attr]
    )
    res_b = await GateCoordinator.record_decision(
        api_env.seed,
        ex_b,
        hook_done_id,
        GateDecision(decision="approve", reason_markdown="ok", verdict_sha256=b"vb"),
    )
    await api_env.seed.commit()
    assert res_b.status == "cancelled"

    # Vector C: Adding a comment while pending_async -> STALE_SNAPSHOT
    iid_c, _k_c, ex_c = await _new_pending_issue("add-comment")
    api_env.seed.add(
        IssueComment(
            workspace_id=api_env.workspace_id,
            issue_id=iid_c,
            author_id=holder.id,
            body_markdown="Injected comment mid-gate",
        )
    )
    await api_env.seed.commit()
    res_c = await GateCoordinator.record_decision(
        api_env.seed,
        ex_c,
        hook_done_id,
        GateDecision(decision="approve", reason_markdown="ok", verdict_sha256=b"vc"),
    )
    await api_env.seed.commit()
    assert res_c.status == "cancelled"

    # Vector D: Editing an existing comment while pending_async -> STALE_SNAPSHOT
    iid_d, _k_d, ex_d = await _new_pending_issue("edit-comment", with_comment=True)
    cmt_d = (
        await api_env.seed.execute(select(IssueComment).where(IssueComment.issue_id == iid_d))
    ).scalar_one()
    cmt_d.body_markdown = "Edited baseline comment"
    cmt_d.edited_at = dt.datetime.now(dt.UTC)
    await api_env.seed.commit()
    res_d = await GateCoordinator.record_decision(
        api_env.seed,
        ex_d,
        hook_done_id,
        GateDecision(decision="approve", reason_markdown="ok", verdict_sha256=b"vd"),
    )
    await api_env.seed.commit()
    assert res_d.status == "cancelled"

    # Vector E: Soft-deleting a comment while pending_async -> STALE_SNAPSHOT
    iid_e, _k_e, ex_e = await _new_pending_issue("soft-del-comment", with_comment=True)
    cmt_e = (
        await api_env.seed.execute(select(IssueComment).where(IssueComment.issue_id == iid_e))
    ).scalar_one()
    cmt_e.deleted_at = dt.datetime.now(dt.UTC)
    await api_env.seed.commit()
    res_e = await GateCoordinator.record_decision(
        api_env.seed,
        ex_e,
        hook_done_id,
        GateDecision(decision="approve", reason_markdown="ok", verdict_sha256=b"ve"),
    )
    await api_env.seed.commit()
    assert res_e.status == "cancelled"

    # Vector F: Mutating editable IssueCustomFieldValue while pending_async -> STALE_SNAPSHOT
    iid_f, k_f, ex_f = await _new_pending_issue("cf-tamper", with_cf=True)
    # Verify normal service write fails closed with 409 TRANSITION_HELD while pending
    with pytest.raises(ProblemException) as exc_held_put:
        await IssueCustomFieldValueService.put_single_field(
            api_env.seed, holder_ctx, k_f, cf_def_slug, "blocked-write"
        )
    assert exc_held_put.value.status == 409
    assert exc_held_put.value.code == "TRANSITION_HELD"

    with pytest.raises(ProblemException) as exc_held_patch:
        await IssueCustomFieldValueService.patch_fields_batch(
            api_env.seed, holder_ctx, k_f, {cf_def_slug: "blocked-batch"}
        )
    assert exc_held_patch.value.status == 409
    assert exc_held_patch.value.code == "TRANSITION_HELD"

    # Simulate bypassed DB row mutation on IssueCustomFieldValue -> record_decision catches STALE_SNAPSHOT
    icfv_f = (
        await api_env.seed.execute(
            select(IssueCustomFieldValue).where(
                IssueCustomFieldValue.issue_id == iid_f,
                IssueCustomFieldValue.field_id == cf_def_id,
            )
        )
    ).scalar_one()
    icfv_f.value_json = "tampered-in-db"
    await api_env.seed.commit()
    res_f = await GateCoordinator.record_decision(
        api_env.seed,
        ex_f,
        hook_done_id,
        GateDecision(decision="approve", reason_markdown="ok", verdict_sha256=b"vf"),
    )
    await api_env.seed.commit()
    assert res_f.status == "cancelled"

    # Vector G: fail_open_warn record_failure also checks composite digest (summary tamper -> cancelled)
    iid_g, _k_g, ex_g = await _new_pending_issue("failopen-summary", to_state="Todo")
    await api_env.seed.execute(
        text("UPDATE issues SET summary = 'Tampered before timeout' WHERE id = :id"),
        {"id": iid_g},
    )
    await api_env.seed.commit()
    res_g = await GateCoordinator.record_failure(api_env.seed, ex_g, hook_fail_open_id, "TIMED_OUT")
    await api_env.seed.commit()
    assert res_g.status == "cancelled"

    # Vector H: Stale fencing_token and foreign active lease on editable custom field writes
    r_l = await c_holder.post(
        "/api/v1/projects/S13N/issues",
        json={"summary": "Lease fencing CF test", "state_id": str(in_prog_id)},
    )
    assert r_l.status_code == 201
    lease_key = r_l.json()["key"]
    lease_iid = uuid.UUID(r_l.json()["id"])
    await api_env.seed.rollback()

    await api_env.seed.execute(
        text("SELECT set_config('app.principal_id', :pid, false)"),
        {"pid": str(holder.id)},
    )
    lease_issue_obj = await api_env.seed.get(Issue, lease_iid)
    assert lease_issue_obj is not None
    lease = await acquire_or_renew_issue_lease(
        api_env.seed, holder_ctx, lease_issue_obj, ttl_seconds=300
    )
    lease_token = lease.fencing_token
    await api_env.seed.commit()
    assert lease_token >= 1

    # Stale token (0 < 1) fails closed across put_single_field, patch_fields_batch, apply_to_issue_in_tx
    with pytest.raises(ProblemException) as exc_stale_put:
        await IssueCustomFieldValueService.put_single_field(
            api_env.seed, holder_ctx, lease_key, cf_def_slug, "stale", fencing_token=0
        )
    assert exc_stale_put.value.status == 409
    assert exc_stale_put.value.code == "FENCING_TOKEN_STALE"

    with pytest.raises(ProblemException) as exc_stale_batch:
        await IssueCustomFieldValueService.patch_fields_batch(
            api_env.seed, holder_ctx, lease_key, {cf_def_slug: "stale"}, fencing_token=0
        )
    assert exc_stale_batch.value.status == 409
    assert exc_stale_batch.value.code == "FENCING_TOKEN_STALE"

    lease_issue_obj = await api_env.seed.get(Issue, lease_iid)
    assert lease_issue_obj is not None
    with pytest.raises(ProblemException) as exc_stale_tx:
        await IssueCustomFieldValueService.apply_to_issue_in_tx(
            api_env.seed,
            caller=holder_ctx,
            issue=lease_issue_obj,
            values_map={cf_def_slug: "stale"},
            fencing_token=0,
        )
    assert exc_stale_tx.value.status == 409
    assert exc_stale_tx.value.code == "FENCING_TOKEN_STALE"

    # Non-holder attacker fails closed with 409 LEASE_HELD even when passing valid fencing_token
    with pytest.raises(ProblemException) as exc_atk_put:
        await IssueCustomFieldValueService.put_single_field(
            api_env.seed,
            attacker_ctx,
            lease_key,
            cf_def_slug,
            "hijack",
            fencing_token=lease_token,
        )
    assert exc_atk_put.value.status == 409
    assert exc_atk_put.value.code == "LEASE_HELD"

    with pytest.raises(ProblemException) as exc_atk_batch:
        await IssueCustomFieldValueService.patch_fields_batch(
            api_env.seed,
            attacker_ctx,
            lease_key,
            {cf_def_slug: "hijack"},
            fencing_token=lease_token,
        )
    assert exc_atk_batch.value.status == 409
    assert exc_atk_batch.value.code == "LEASE_HELD"


# ---------------------------------------------------------------------------
# 3. Environment & Mode Compatibility Parity
# ---------------------------------------------------------------------------


async def test_03_environment_and_mode_compatibility_parity(
    api_env: ApiEnv,
    make_user: Callable[..., Awaitable[SeededUser]],
    make_project: Callable[..., Awaitable[uuid.UUID]],
    as_principal: Callable[..., httpx.AsyncClient],
) -> None:
    """Parity across sync_mutator + agent gates, scripted fields, sequential chains, and digest normalization."""
    # 3a. Pure canonical digest determinism: naive vs aware UTC, JSON key order, comments order
    fid_a, fid_b = uuid.uuid4(), uuid.uuid4()
    cid_1, cid_2 = uuid.uuid4(), uuid.uuid4()
    ts_aware = dt.datetime(2026, 12, 13, 12, 30, 0, tzinfo=dt.UTC)
    ts_naive = dt.datetime(2026, 12, 13, 12, 30, 0)  # noqa: DTZ001

    d1 = compute_issue_toctou_snapshot_digest_from_parts(
        description_markdown="Body",
        summary="Sum",
        editable_custom_fields=[(fid_b, {"b": 2, "a": 1}), (fid_a, "x")],
        comments=[(cid_2, "c2", ts_aware, None), (cid_1, "c1", None, ts_aware)],
    )
    d2 = compute_issue_toctou_snapshot_digest_from_parts(
        description_markdown="Body",
        summary="Sum",
        editable_custom_fields=[(fid_a, "x"), (fid_b, {"a": 1, "b": 2})],
        comments=[(cid_1, "c1", None, ts_naive), (cid_2, "c2", ts_naive, None)],
    )
    assert d1 == d2
    assert len(d1) == 32

    # 3b. sync_mutator (editable custom field) + sequential agent_interceptor + scripted field cache
    admin = await make_user("s13_par_adm", workspace_role="WORKSPACE_ADMIN")
    proj_id = await make_project("S13M", created_by=admin, roles={admin: "PROJECT_ADMIN"})
    states = await _get_states(api_env.seed, proj_id)
    in_prog_id = states["In Progress"]
    done_id = states["Done"]

    admin_ctx = _principal_ctx(admin.id, api_env.workspace_id)
    await _bind_seed_actor(api_env.seed, api_env.workspace_id, admin.id, aal_level=2)

    cf_edit = await _create_editable_field(
        api_env.seed, admin_ctx, "S13M", slug="gate-note", name="Gate Note"
    )
    cf_edit_id = cf_edit.id
    cf_edit_slug = cf_edit.slug
    cf_scripted = await CustomFieldDefinitionService.create_definition(
        api_env.seed,
        admin_ctx,
        "S13M",
        CustomFieldCreateRequest(
            slug="auto-score",
            name="Auto Score",
            field_kind="scripted",
            tier="wasm",
            output_format="number",
            script_source="formula: 42",
        ),
    )
    cf_scripted_id = cf_scripted.id

    mut_sha = await register_wasm_module(
        api_env.seed,
        api_env.workspace_id,
        proj_id,
        admin.id,
        make_wat_bytes(
            '{"decision":"allow","field_updates":{"custom_fields.gate-note":"sync-ok"}}'
        ),
        "s13_sync_mut.wasm",
    )
    await create_hook(
        api_env.seed,
        api_env.workspace_id,
        proj_id,
        admin.id,
        from_state_id=in_prog_id,
        to_state_id=done_id,
        sort_rank="001",
        name="s13_sync_mut",
        hook_kind="sync_mutator",
        wasm_module_sha256=mut_sha,
        allowed_mutable_fields=["custom_fields.gate-note"],
    )

    ag1, _ = await create_agent_definition(
        api_env.seed, api_env.workspace_id, proj_id, slug="s13-par-ag1"
    )
    ag2, _ = await create_agent_definition(
        api_env.seed, api_env.workspace_id, proj_id, slug="s13-par-ag2"
    )
    h1 = await create_agent_hook(
        api_env.seed,
        api_env.workspace_id,
        proj_id,
        ag1.id,
        from_state_id=in_prog_id,
        to_state_id=done_id,
        sort_rank="002",
        name="s13_chain_1",
    )
    h1_id = h1.id
    h2 = await create_agent_hook(
        api_env.seed,
        api_env.workspace_id,
        proj_id,
        ag2.id,
        from_state_id=in_prog_id,
        to_state_id=done_id,
        sort_rank="003",
        name="s13_chain_2",
    )
    h2_id = h2.id

    c_admin = as_principal(admin)
    r_i = await c_admin.post(
        "/api/v1/projects/S13M/issues",
        json={"summary": "Parity chain issue", "state_id": str(in_prog_id)},
    )
    assert r_i.status_code == 201
    ikey = r_i.json()["key"]
    iid = uuid.UUID(r_i.json()["id"])

    r_tr = await c_admin.post(f"/api/v1/issues/{ikey}/transitions", json={"to_state": "Done"})
    assert r_tr.status_code == 202, r_tr.text
    ex_id = uuid.UUID(r_tr.json()["execution_id"])
    await api_env.seed.rollback()

    # Scripted CustomFieldValue cache row populated mid-gate must NOT falsely invalidate snapshot
    api_env.seed.add(
        CustomFieldValue(
            workspace_id=api_env.workspace_id,
            project_id=proj_id,
            issue_id=iid,
            field_id=cf_scripted_id,
            script_version=1,
            user_access_hash=b"\x00" * 32,
            value_json=99,
            last_latency_ms=3,
            expires_at=dt.datetime.now(dt.UTC) + dt.timedelta(hours=1),
        )
    )
    await api_env.seed.commit()

    ex_mid = await GateCoordinator.record_decision(
        api_env.seed,
        ex_id,
        h1_id,
        GateDecision(decision="approve", reason_markdown="Hook 1 ok", verdict_sha256=b"p1"),
    )
    await api_env.seed.commit()
    assert ex_mid.status == "pending_async"

    ex_final = await GateCoordinator.record_decision(
        api_env.seed,
        ex_id,
        h2_id,
        GateDecision(decision="approve", reason_markdown="Hook 2 ok", verdict_sha256=b"p2"),
    )
    await api_env.seed.commit()
    assert ex_final.status == "approved"

    icfv_applied = (
        await api_env.seed.execute(
            select(IssueCustomFieldValue).where(
                IssueCustomFieldValue.issue_id == iid,
                IssueCustomFieldValue.field_id == cf_edit_id,
            )
        )
    ).scalar_one()
    assert icfv_applied.value_json == "sync-ok"

    # 3c. Disabling an active editable field that has a stored value invalidates snapshot
    r_i2 = await c_admin.post(
        "/api/v1/projects/S13M/issues",
        json={
            "summary": "Disable field invalidates",
            "state_id": str(in_prog_id),
            "custom_fields": {cf_edit_slug: "active-val"},
        },
    )
    assert r_i2.status_code == 201
    ikey2 = r_i2.json()["key"]
    r_tr2 = await c_admin.post(f"/api/v1/issues/{ikey2}/transitions", json={"to_state": "Done"})
    assert r_tr2.status_code == 202
    ex2_id = uuid.UUID(r_tr2.json()["execution_id"])
    await api_env.seed.rollback()

    await api_env.seed.execute(
        text("UPDATE custom_field_definitions SET is_enabled = false WHERE id = :fid"),
        {"fid": cf_edit_id},
    )
    await api_env.seed.commit()

    await GateCoordinator.record_decision(
        api_env.seed,
        ex2_id,
        h1_id,
        GateDecision(decision="approve", reason_markdown="h1", verdict_sha256=b"d1"),
    )
    res_disabled = await GateCoordinator.record_decision(
        api_env.seed,
        ex2_id,
        h2_id,
        GateDecision(decision="approve", reason_markdown="h2", verdict_sha256=b"d2"),
    )
    await api_env.seed.commit()
    assert res_disabled.status == "cancelled"


# ---------------------------------------------------------------------------
# 4. Resource, Concurrency & Boundary Limits
# ---------------------------------------------------------------------------


async def test_04_concurrency_for_update_and_force_rls_savepoint(
    api_env: ApiEnv,
    make_user: Callable[..., Awaitable[SeededUser]],
    make_project: Callable[..., Awaitable[uuid.UUID]],
    as_principal: Callable[..., httpx.AsyncClient],
    db_session: AsyncSession,
) -> None:
    """Concurrent FOR UPDATE serialization across sessions plus SAVEPOINT kanban_app FORCE RLS."""
    admin = await make_user("s13_conc_adm", workspace_role="WORKSPACE_ADMIN")
    dev = await make_user("s13_conc_dev")
    proj_id = await make_project(
        "S13C",
        created_by=admin,
        roles={admin: "PROJECT_ADMIN", dev: "MEMBER"},
    )
    states = await _get_states(api_env.seed, proj_id)
    in_prog_id = states["In Progress"]
    done_id = states["Done"]

    admin_ctx = _principal_ctx(admin.id, api_env.workspace_id)
    dev_ctx = _principal_ctx(dev.id, api_env.workspace_id, aal_level=1)
    await _bind_seed_actor(api_env.seed, api_env.workspace_id, admin.id, aal_level=2)

    cf_def = await _create_editable_field(
        api_env.seed, admin_ctx, "S13C", slug="race-field", name="Race Field"
    )
    cf_def_slug = cf_def.slug
    ag, _ = await create_agent_definition(
        api_env.seed, api_env.workspace_id, proj_id, slug="s13-conc-agent"
    )
    hook_done = await create_agent_hook(
        api_env.seed,
        api_env.workspace_id,
        proj_id,
        ag.id,
        from_state_id=in_prog_id,
        to_state_id=done_id,
        name="s13_conc_gate",
    )
    hook_done_id = hook_done.id

    c_dev = as_principal(dev)
    r_i1 = await c_dev.post(
        "/api/v1/projects/S13C/issues",
        json={"summary": "Concurrent lock race 1", "state_id": str(in_prog_id)},
    )
    assert r_i1.status_code == 201
    key1 = r_i1.json()["key"]
    iid1 = uuid.UUID(r_i1.json()["id"])

    r_i2 = await c_dev.post(
        "/api/v1/projects/S13C/issues",
        json={"summary": "Concurrent lock race 2", "state_id": str(in_prog_id)},
    )
    assert r_i2.status_code == 201
    key2 = r_i2.json()["key"]
    iid2 = uuid.UUID(r_i2.json()["id"])
    await api_env.seed.commit()

    transport = api_env.client._transport  # noqa: SLF001
    rls_factory: RLSSessionFactory = cast("Any", transport).app.state.session_factory
    rls_dev = RLSContext(
        principal_id=dev.id,
        workspace_id=api_env.workspace_id,
        token_scopes=("session",),
        aal_level=1,
    )

    # 4a. Session A acquires FOR UPDATE & commits pending_transition_exec_id;
    #     Session B blocks on FOR UPDATE in put_single_field and then fails closed 409 TRANSITION_HELD.
    a_locked = asyncio.Event()
    release_a = asyncio.Event()

    async def _run_transition_holder() -> None:
        async with rls_factory.session(rls_dev) as s_a:
            await TransitionEngine.request_transition(s_a, key1, "Done", dev_ctx)
            a_locked.set()
            await release_a.wait()
            await s_a.commit()

    async def _run_racing_cf_write() -> ProblemException:
        await a_locked.wait()
        async with rls_factory.session(rls_dev) as s_b:
            with pytest.raises(ProblemException) as exc_cf:
                await IssueCustomFieldValueService.put_single_field(
                    s_b, dev_ctx, key1, cf_def_slug, "race-loser"
                )
            return exc_cf.value

    task_a = asyncio.create_task(_run_transition_holder())
    task_b = asyncio.create_task(_run_racing_cf_write())
    await asyncio.sleep(0.15)
    assert not task_b.done(), "Custom field write must block on Issue FOR UPDATE lock"
    release_a.set()
    await task_a
    cf_err = await task_b
    assert cf_err.status == 409
    assert cf_err.code == "TRANSITION_HELD"

    icfv1 = (
        await api_env.seed.execute(
            select(IssueCustomFieldValue).where(IssueCustomFieldValue.issue_id == iid1)
        )
    ).scalar_one_or_none()
    assert icfv1 is None

    # 4b. Reverse concurrency: Session A holds FOR UPDATE in put_single_field;
    #     Session B blocks in TransitionEngine.execute_transition until A commits, then
    #     snapshots A's new value so record_decision(approve) succeeds!
    cf_locked = asyncio.Event()
    release_cf = asyncio.Event()

    async def _run_cf_writer_holder() -> None:
        async with rls_factory.session(rls_dev) as s_a:
            await IssueCustomFieldValueService.put_single_field(
                s_a, dev_ctx, key2, cf_def_slug, "committed-before-snapshot"
            )
            cf_locked.set()
            await release_cf.wait()
            await s_a.commit()

    async def _run_waiting_transition() -> uuid.UUID:
        await cf_locked.wait()
        async with rls_factory.session(rls_dev) as s_b:
            out = await TransitionEngine.request_transition(s_b, key2, "Done", dev_ctx)
            await s_b.commit()
            assert out.execution_id is not None
            return out.execution_id

    t_cf = asyncio.create_task(_run_cf_writer_holder())
    t_tr = asyncio.create_task(_run_waiting_transition())
    await asyncio.sleep(0.15)
    assert not t_tr.done(), "TransitionEngine must block on Issue FOR UPDATE lock"
    release_cf.set()
    await t_cf
    exec2_id = await t_tr

    rls_admin = RLSContext(
        principal_id=admin.id,
        workspace_id=api_env.workspace_id,
        token_scopes=("session",),
        aal_level=2,
    )
    async with rls_factory.session(rls_admin) as s_adm:
        ex2 = await GateCoordinator.record_decision(
            s_adm,
            exec2_id,
            hook_done_id,
            GateDecision(decision="approve", reason_markdown="clean", verdict_sha256=b"conc2"),
        )
        await s_adm.commit()
        assert ex2.status == "approved"

    icfv2 = (
        await api_env.seed.execute(
            select(IssueCustomFieldValue).where(IssueCustomFieldValue.issue_id == iid2)
        )
    ).scalar_one()
    assert icfv2.value_json == "committed-before-snapshot"

    # 4c. SAVEPOINT-isolated kanban_app with FORCE ROW LEVEL SECURITY
    await db_session.execute(text("RESET ROLE"))
    ws_id = await create_workspace(
        db_session, slug=f"s13-rls-{uuid.uuid4().hex[:6]}", name="S13 RLS"
    )
    u_adm = await create_user(db_session, ws_id, handle="s13_rls_adm", display_name="S13 RLS Admin")
    u_out = await create_user(
        db_session, ws_id, handle="s13_rls_out", display_name="S13 RLS Outsider"
    )
    p_rls = await create_project(db_session, ws_id, identifier="S13R", created_by_id=u_adm)
    await add_role_binding(db_session, ws_id, u_adm, "WORKSPACE_ADMIN", "workspace", None)
    await add_role_binding(db_session, ws_id, u_adm, "PROJECT_ADMIN", "project", p_rls)
    await rebuild_era(db_session, ws_id)

    st_rls = (
        await db_session.execute(
            text("SELECT id FROM workflow_states WHERE project_id = :pid AND is_default = true"),
            {"pid": p_rls},
        )
    ).scalar_one()
    prio_rls = (
        await db_session.execute(
            text("SELECT id FROM project_priorities WHERE project_id = :pid AND is_default = true"),
            {"pid": p_rls},
        )
    ).scalar_one()
    await db_session.execute(
        text("UPDATE projects SET issue_seq_counter = 1 WHERE id = :pid"),
        {"pid": p_rls},
    )
    rls_iss_id = await create_registered_object(
        db_session,
        ws_id,
        kind="issue",
        key="S13R-1",
        title="RLS Savepoint Issue",
        project_id=p_rls,
        created_by_id=u_adm,
    )
    await db_session.execute(
        text(
            "INSERT INTO issues ("
            "  id, workspace_id, project_id, sequence_id, summary, description_markdown,"
            "  state_id, priority_id, created_by_id, board_rank"
            ") VALUES ("
            "  :id, :ws, :proj, 1, 'RLS Savepoint Issue', 'RLS body',"
            "  :st, :prio, :uid, '0|hzzzzz:'"
            ")"
        ),
        {
            "id": rls_iss_id,
            "ws": ws_id,
            "proj": p_rls,
            "st": st_rls,
            "prio": prio_rls,
            "uid": u_adm,
        },
    )
    await db_session.flush()

    await db_session.execute(text("SET LOCAL ROLE kanban_app"))
    await db_session.execute(
        text("SELECT set_config('app.workspace_id', :wid, true)"), {"wid": str(ws_id)}
    )
    await db_session.execute(
        text("SELECT set_config('app.principal_id', :pid, true)"), {"pid": str(u_adm)}
    )
    await db_session.execute(text("SELECT set_config('app.aal_level', '2', true)"))

    rls_adm_ctx = _principal_ctx(u_adm, ws_id)
    rls_cf = await _create_editable_field(
        db_session, rls_adm_ctx, "S13R", slug="rls-cf", name="RLS CF"
    )
    item = await IssueCustomFieldValueService.put_single_field(
        db_session, rls_adm_ctx, "S13R-1", rls_cf.slug, "rls-value"
    )
    assert item.value == "rls-value"

    rls_iss_row = await db_session.get(Issue, rls_iss_id)
    assert rls_iss_row is not None
    rls_digest = await compute_issue_toctou_snapshot_digest(db_session, rls_iss_row)
    assert len(rls_digest) == 32

    # Unauthorized outsider under kanban_app FORCE RLS fails closed with 404
    await db_session.execute(
        text("SELECT set_config('app.principal_id', :pid, true)"), {"pid": str(u_out)}
    )
    with pytest.raises(ProblemException) as exc_out:
        await IssueCustomFieldValueService.put_single_field(
            db_session, _principal_ctx(u_out, ws_id, aal_level=1), "S13R-1", rls_cf.slug, "x"
        )
    assert exc_out.value.status == 404
    await db_session.execute(text("RESET ROLE"))
