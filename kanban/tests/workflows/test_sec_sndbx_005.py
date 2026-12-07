# Copyright 2026 Kanban Platform Contributors
# Apache-2.0 License. See LICENSE for details.
# ruff: noqa: E501, PLR0915
"""Security regression and boundary tests for SEC-SNDBX-005 / KAN-756.

Verifies closure of Cross-Project IDOR and Unvalidated Cache Poisoning in
``apply_field_updates`` (`kanban/workflows/mutations.py`) and
``GateCoordinator._apply_links`` (`kanban/workflows/async_gate.py`):
  1. Authorized Happy-Path Non-Regression (Positive):
     Project-owned labels, priority, cycle, workspace-active assignees, dates,
     editable custom fields (via IssueCustomFieldValueService), and same-project
     authorized ObjectLinks apply atomically.
  2. Exploit / Bypass Closure (`SEC-SNDBX-005` / `CWE-639` Negative Invariant):
     - Foreign-project label/priority/cycle UUIDs -> `422 INVALID_REFERENCE`.
     - Foreign-workspace, inactive, or non-USER/AGENT assignee UUIDs -> `422 INVALID_REFERENCE`.
     - Scripted/disabled `custom_fields.` cache poisoning -> `422 CUSTOM_FIELD_NOT_EDITABLE`
       with zero rows written to `custom_field_values`.
     - Secret-bearing & UTF-16 lone surrogate payloads -> fail-closed 422.
     - Cross-project target links (existent or nonexistent, oracle-free),
       capability-denied targets (`DENY VIEW` / `DENY EDIT`), and disallowed
       link kinds (`PARENT_OF`, `VERIFIED_BY_DOC`, `BOGUS`) -> `422 HOOK_MUTATION_NOT_ALLOWED`.
  3. Environment & Mode Compatibility Parity:
     Hookless `begin_work` / `complete_work`, free-text assignees, `dt.datetime`
     dates, nonexistent custom field ignore, and duplicate same-project link
     idempotency retain full compatibility.
  4. Resource, Concurrency & Boundary Limits:
     PostgreSQL SAVEPOINT rollback atomicity prevents partial mutations across
     both `apply_field_updates` and `GateCoordinator._apply_links` when any
     later field or link fails validation.
"""

from __future__ import annotations

import datetime as dt
import uuid
from typing import TYPE_CHECKING, Any, cast

import pytest
from sqlalchemy import func, select, text

from database.models.custom_field import (
    CustomFieldDefinition,
    CustomFieldValue,
    IssueCustomFieldValue,
)
from database.models.issues import Issue, IssueAssignee
from database.models.projects import Cycle, ProjectLabel, ProjectPriority
from database.models.spine import ObjectLink
from kanban.api.deps import PrincipalContext
from kanban.api.problems import ProblemException
from kanban.tests.security.helpers import create_user, create_workspace
from kanban.tests.workflows.test_async_gate import (
    _get_states,
    create_agent_definition,
    create_agent_hook,
)
from kanban.workflows.async_gate import GateCoordinator
from kanban.workflows.gate_types import GateDecision, LinkSpec
from kanban.workflows.mutations import (
    apply_field_updates,
    is_in_mutable_universe,
    validate_field_updates,
)

if TYPE_CHECKING:
    from collections.abc import Awaitable, Callable

    import httpx
    from sqlalchemy.ext.asyncio import AsyncSession

    from kanban.tests.api.conftest import ApiEnv, SeededUser

pytestmark = pytest.mark.committed_db


async def _create_cycle(
    session: AsyncSession,
    workspace_id: uuid.UUID,
    project_id: uuid.UUID,
    creator_id: uuid.UUID,
    name: str,
) -> uuid.UUID:
    """Register and persist a Cycle owned by project_id."""
    cy_id = uuid.uuid4()
    await session.execute(
        text("SELECT register_object('cycle'::object_kind, :ws, :proj, :key, :name, :uid, :id)"),
        {
            "ws": workspace_id,
            "proj": project_id,
            "key": f"CY-{uuid.uuid4().hex[:6]}",
            "name": name,
            "uid": creator_id,
            "id": cy_id,
        },
    )
    session.add(
        Cycle(
            id=cy_id,
            workspace_id=workspace_id,
            project_id=project_id,
            name=name,
        )
    )
    await session.flush()
    return cy_id


async def _find_active_exec(session: AsyncSession, issue_id: uuid.UUID) -> uuid.UUID:
    """Return active WorkflowTransitionExecution.id for issue_id."""
    row = (
        await session.execute(
            text(
                "SELECT id FROM workflow_transition_executions "
                "WHERE issue_id = :iid ORDER BY created_at DESC LIMIT 1"
            ),
            {"iid": issue_id},
        )
    ).first()
    assert row is not None
    return uuid.UUID(str(row[0]))


# ---------------------------------------------------------------------------
# Test Case 1: Authorized Happy-Path Non-Regression (Positive)
# ---------------------------------------------------------------------------


async def test_case_1_positive_authorized_mutations_and_same_project_links(
    api_env: ApiEnv,
    make_user: Callable[..., Awaitable[SeededUser]],
    make_project: Callable[..., Awaitable[uuid.UUID]],
    as_principal: Callable[..., httpx.AsyncClient],
) -> None:
    """Authorized project-owned field updates and same-project gate links apply cleanly."""
    admin = await make_user("sb5_pos_admin", workspace_role="WORKSPACE_ADMIN")
    dev = await make_user("sb5_pos_dev", workspace_role="WORKSPACE_MEMBER")
    proj_id = await make_project(
        "SB5P", created_by=admin, roles={admin: "PROJECT_ADMIN", dev: "MEMBER"}
    )
    c_admin = as_principal(admin)
    states = await _get_states(api_env.seed, proj_id)

    lbl_id = uuid.uuid4()
    api_env.seed.add(
        ProjectLabel(
            id=lbl_id,
            workspace_id=api_env.workspace_id,
            project_id=proj_id,
            name="sb5-owned",
            color_hex="#0284c7",
        )
    )
    prio_high = (
        await api_env.seed.execute(
            select(ProjectPriority).where(
                ProjectPriority.project_id == proj_id,
                ProjectPriority.slug == "high",
            )
        )
    ).scalar_one()
    cy_id = await _create_cycle(api_env.seed, api_env.workspace_id, proj_id, admin.id, "SB5 Sprint")

    cf_edit_id = uuid.uuid4()
    api_env.seed.add(
        CustomFieldDefinition(
            id=cf_edit_id,
            workspace_id=api_env.workspace_id,
            project_id=proj_id,
            slug="qa-note",
            name="QA Note",
            field_kind="editable",
            tier=None,
            output_format="text",
            script_source=None,
            manifest_sha256=b"\x01" * 32,
            created_by_id=admin.id,
        )
    )
    await api_env.seed.commit()

    r1 = await c_admin.post(
        "/api/v1/projects/SB5P/issues",
        json={"summary": "Positive target", "state_id": str(states["In Progress"])},
    )
    r2 = await c_admin.post(
        "/api/v1/projects/SB5P/issues",
        json={"summary": "Positive sibling", "state_id": str(states["In Progress"])},
    )
    assert r1.status_code == 201
    assert r2.status_code == 201
    iss1_id = uuid.UUID(r1.json()["id"])
    iss1_key = r1.json()["key"]
    iss2_id = uuid.UUID(r2.json()["id"])
    iss2_key = r2.json()["key"]
    await api_env.seed.rollback()

    iss1 = await api_env.seed.get(Issue, iss1_id)
    assert iss1 is not None
    caller = PrincipalContext(
        principal_id=admin.id,
        workspace_id=api_env.workspace_id,
        token_scopes=("session",),
    )

    changes = await apply_field_updates(
        api_env.seed,
        iss1,
        {
            "labels": [lbl_id],
            "priority": prio_high.id,
            "assignees": [dev.id],
            "cycle": cy_id,
            "start_date": "2026-12-01",
            "due_date": dt.date(2026, 12, 10),
            "custom_fields.qa-note": "Verified clean",
        },
        caller,
    )
    await api_env.seed.commit()

    assert changes["priority"][1] == str(prio_high.id)
    assert changes["cycle"][1] == str(cy_id)
    assert changes["custom_fields.qa-note"] == (None, "Verified clean")

    icfv = (
        await api_env.seed.execute(
            select(IssueCustomFieldValue).where(
                IssueCustomFieldValue.issue_id == iss1_id,
                IssueCustomFieldValue.field_id == cf_edit_id,
            )
        )
    ).scalar_one()
    assert icfv.value_json == "Verified clean"

    cache_count = (
        await api_env.seed.execute(
            select(func.count())
            .select_from(CustomFieldValue)
            .where(CustomFieldValue.issue_id == iss1_id)
        )
    ).scalar_one()
    assert cache_count == 0

    # Same-project gate approval creating BLOCKS link succeeds
    agent_def, _ = await create_agent_definition(
        api_env.seed, api_env.workspace_id, proj_id, slug="sb5-pos-bot"
    )
    hook = await create_agent_hook(
        api_env.seed,
        api_env.workspace_id,
        proj_id,
        agent_def.id,
        to_state_id=states["Done"],
        name="sb5_pos_hook",
    )
    r_disp = await c_admin.post(
        f"/api/v1/issues/{iss1_key}/transitions",
        json={"to_state": "Done"},
    )
    assert r_disp.status_code == 202
    await api_env.seed.rollback()
    exec_id = await _find_active_exec(api_env.seed, iss1_id)

    ex = await GateCoordinator.record_decision(
        api_env.seed,
        exec_id,
        hook.id,
        GateDecision(
            decision="approve",
            reason_markdown="Linked sibling cleanly",
            add_links=(LinkSpec(link_type="BLOCKS", target=iss2_key),),
            verdict_sha256=b"pos-link",
            latency_ms=15,
        ),
    )
    await api_env.seed.commit()
    assert ex.status == "approved"

    link_row = (
        await api_env.seed.execute(
            select(ObjectLink).where(
                ObjectLink.source_id == iss1_id,
                ObjectLink.target_id == iss2_id,
                ObjectLink.link_type == "BLOCKS",
            )
        )
    ).scalar_one_or_none()
    assert link_row is not None


# ---------------------------------------------------------------------------
# Test Case 2: Exploit / Bypass Closure (SEC-SNDBX-005 Negative Invariant)
# ---------------------------------------------------------------------------


async def test_case_2_negative_sec_sndbx_005_exploit_vectors(
    api_env: ApiEnv,
    make_user: Callable[..., Awaitable[SeededUser]],
    make_project: Callable[..., Awaitable[uuid.UUID]],
    as_principal: Callable[..., httpx.AsyncClient],
) -> None:
    """Cross-project IDOR, unvalidated CustomFieldValue poisoning, and unauthorized links fail closed."""
    admin = await make_user("sb5_neg_admin", workspace_role="WORKSPACE_ADMIN")
    member = await make_user("sb5_neg_member", workspace_role="WORKSPACE_MEMBER")
    proj_a = await make_project(
        "SB5A", created_by=admin, roles={admin: "PROJECT_ADMIN", member: "MEMBER"}
    )
    proj_b = await make_project("SB5X", created_by=admin, roles={admin: "PROJECT_ADMIN"})
    states_a = await _get_states(api_env.seed, proj_a)
    states_b = await _get_states(api_env.seed, proj_b)

    # Seed foreign workspace + foreign user, and foreign project resources
    foreign_ws_id = await create_workspace(
        api_env.seed, slug=f"sb5-frgn-{uuid.uuid4().hex[:6]}", name="Foreign WS"
    )
    foreign_user_id = await create_user(
        api_env.seed, foreign_ws_id, handle="sb5_foreign_u", display_name="Foreign User"
    )
    disabled_uid = await create_user(
        api_env.seed,
        api_env.workspace_id,
        handle="sb5_disabled",
        display_name="Disabled",
        status="DISABLED",
    )

    foreign_lbl_id = uuid.uuid4()
    api_env.seed.add(
        ProjectLabel(
            id=foreign_lbl_id,
            workspace_id=api_env.workspace_id,
            project_id=proj_b,
            name="foreign-lbl",
            color_hex="#ef4444",
        )
    )
    foreign_prio = (
        await api_env.seed.execute(
            select(ProjectPriority).where(ProjectPriority.project_id == proj_b).limit(1)
        )
    ).scalar_one()
    foreign_cy_id = await _create_cycle(
        api_env.seed, api_env.workspace_id, proj_b, admin.id, "Foreign Cycle"
    )

    # Scripted field + disabled editable field + enabled editable field in proj_a
    cf_scripted = CustomFieldDefinition(
        id=uuid.uuid4(),
        workspace_id=api_env.workspace_id,
        project_id=proj_a,
        slug="computed-risk",
        name="Computed Risk",
        field_kind="scripted",
        tier="wasm",
        output_format="text",
        script_source="return 'low';",
        manifest_sha256=b"\x02" * 32,
        created_by_id=admin.id,
    )
    cf_disabled = CustomFieldDefinition(
        id=uuid.uuid4(),
        workspace_id=api_env.workspace_id,
        project_id=proj_a,
        slug="disabled-note",
        name="Disabled Note",
        field_kind="editable",
        tier=None,
        is_enabled=False,
        output_format="text",
        script_source=None,
        manifest_sha256=b"\x03" * 32,
        created_by_id=admin.id,
    )
    cf_editable = CustomFieldDefinition(
        id=uuid.uuid4(),
        workspace_id=api_env.workspace_id,
        project_id=proj_a,
        slug="sec-note",
        name="Sec Note",
        field_kind="editable",
        tier=None,
        output_format="text",
        script_source=None,
        manifest_sha256=b"\x04" * 32,
        created_by_id=admin.id,
    )
    api_env.seed.add_all([cf_scripted, cf_disabled, cf_editable])
    await api_env.seed.commit()

    c_admin = as_principal(admin)
    r_a1 = await c_admin.post(
        "/api/v1/projects/SB5A/issues",
        json={"summary": "Victim issue", "state_id": str(states_a["In Progress"])},
    )
    r_a_denied = await c_admin.post(
        "/api/v1/projects/SB5A/issues",
        json={"summary": "Restricted same-project issue", "state_id": str(states_a["In Progress"])},
    )
    r_b1 = await c_admin.post(
        "/api/v1/projects/SB5X/issues",
        json={
            "summary": "Restricted foreign-project issue",
            "state_id": str(states_b["In Progress"]),
        },
    )
    assert r_a1.status_code == 201
    assert r_a_denied.status_code == 201
    assert r_b1.status_code == 201
    iss_a1_id = uuid.UUID(r_a1.json()["id"])
    iss_a1_key = r_a1.json()["key"]
    iss_denied_id = uuid.UUID(r_a_denied.json()["id"])
    iss_denied_key = r_a_denied.json()["key"]
    iss_b1_key = r_b1.json()["key"]

    # Explicitly DENY VIEW and EDIT for member on iss_denied_id
    await api_env.seed.execute(
        text(
            "INSERT INTO resource_acl_entries "
            "(id, workspace_id, object_id, principal_id, effect, capability_mask) "
            "VALUES (uuidv7(), :ws, :obj, :pid, 'DENY', 5)"
        ),
        {"ws": api_env.workspace_id, "obj": iss_denied_id, "pid": member.id},
    )
    await api_env.seed.commit()

    iss_a1 = await api_env.seed.get(Issue, iss_a1_id)
    assert iss_a1 is not None
    orig_prio = iss_a1.priority_id
    orig_cycle = iss_a1.cycle_id
    caller = PrincipalContext(
        principal_id=admin.id,
        workspace_id=api_env.workspace_id,
        token_scopes=("session",),
    )

    # 2a. Cross-project label / priority / cycle UUIDs rejected with 422 INVALID_REFERENCE
    for bad_updates in (
        {"labels": [foreign_lbl_id]},
        {"labels": [uuid.uuid4()]},
        {"priority": foreign_prio.id},
        {"assignees": [foreign_user_id]},
        {"assignees": [disabled_uid]},
        {"cycle": foreign_cy_id},
    ):
        with pytest.raises(ProblemException) as exc_ref:
            await apply_field_updates(api_env.seed, iss_a1, bad_updates, caller)
        assert exc_ref.value.status == 422
        assert exc_ref.value.code == "INVALID_REFERENCE"

    await api_env.seed.rollback()
    iss_reloaded = await api_env.seed.get(Issue, iss_a1_id)
    assert iss_reloaded is not None
    assert iss_reloaded.priority_id == orig_prio
    assert iss_reloaded.cycle_id == orig_cycle

    # 2b. Scripted & disabled custom field cache poisoning blocked + zero rows in custom_field_values
    for bad_cf in ("custom_fields.computed-risk", "custom_fields.disabled-note"):
        with pytest.raises(ProblemException) as exc_cf:
            await apply_field_updates(api_env.seed, iss_reloaded, {bad_cf: "poisoned"}, caller)
        assert exc_cf.value.status == 422
        assert exc_cf.value.code == "CUSTOM_FIELD_NOT_EDITABLE"

    cf_cache_rows = (
        await api_env.seed.execute(
            select(func.count())
            .select_from(CustomFieldValue)
            .where(CustomFieldValue.issue_id == iss_a1_id)
        )
    ).scalar_one()
    assert cf_cache_rows == 0

    # 2c. Secret push protection & UTF-16 lone surrogate blocked on editable custom_fields & base fields
    fake_secret = "API_KEY=" + "sk_test_0123456789ABCDEFGH" + "IJKLMNOPQR"
    with pytest.raises(ProblemException) as exc_sec:
        await apply_field_updates(
            api_env.seed, iss_reloaded, {"custom_fields.sec-note": fake_secret}, caller
        )
    assert exc_sec.value.status == 422

    for bad_surr in (
        {"labels": ["bad\ud800label"]},
        {"priority": "bad\ud800"},
        {"custom_fields.sec-note": "bad\ud800val"},
    ):
        with pytest.raises(ProblemException) as exc_s:
            await apply_field_updates(api_env.seed, iss_reloaded, bad_surr, caller)
        assert exc_s.value.status == 422
        assert exc_s.value.code == "INVALID_UTF8_SURROGATE"

    # 2d. GateCoordinator._apply_links blocks cross-project (oracle-free), denied target, and bad link_type
    # Cross-project existing vs nonexistent produce byte-for-byte identical 422 HOOK_MUTATION_NOT_ALLOWED
    errors_cross: list[tuple[int, str, str]] = []
    for cross_target in (iss_b1_key, "SB5X-999999"):
        with pytest.raises(ProblemException) as exc_cl:
            await GateCoordinator._apply_links(  # noqa: SLF001
                api_env.seed,
                iss_reloaded,
                (LinkSpec(link_type="BLOCKS", target=cross_target),),
                member.id,
            )
        errors_cross.append((exc_cl.value.status, exc_cl.value.code, exc_cl.value.detail or ""))
    assert errors_cross[0] == errors_cross[1]
    assert errors_cross[0][0] == 422
    assert errors_cross[0][1] == "HOOK_MUTATION_NOT_ALLOWED"

    # Restricted same-project target (member has DENY VIEW/EDIT) fails closed
    with pytest.raises(ProblemException) as exc_deny:
        await GateCoordinator._apply_links(  # noqa: SLF001
            api_env.seed,
            iss_reloaded,
            (LinkSpec(link_type="RELATES_TO", target=iss_denied_key),),
            member.id,
        )
    assert exc_deny.value.status == 422
    assert exc_deny.value.code == "HOOK_MUTATION_NOT_ALLOWED"

    # Invalid / disallowed link_types fail closed
    for bad_kind in ("PARENT_OF", "VERIFIED_BY_DOC", "IN_CYCLE", "BOGUS"):
        with pytest.raises(ProblemException) as exc_kind:
            await GateCoordinator._apply_links(  # noqa: SLF001
                api_env.seed,
                iss_reloaded,
                (LinkSpec(link_type=cast("Any", bad_kind), target=iss_a1_key),),
                admin.id,
            )
        assert exc_kind.value.status == 422
        assert exc_kind.value.code == "HOOK_MUTATION_NOT_ALLOWED"

    # Full GateCoordinator.record_decision rolls back and refuses state transition on cross-project link
    agent_def, _ = await create_agent_definition(
        api_env.seed, api_env.workspace_id, proj_a, slug="sb5-neg-bot"
    )
    hook = await create_agent_hook(
        api_env.seed,
        api_env.workspace_id,
        proj_a,
        agent_def.id,
        to_state_id=states_a["Done"],
        name="sb5_neg_hook",
    )
    c_member = as_principal(member)
    r_disp = await c_member.post(
        f"/api/v1/issues/{iss_a1_key}/transitions", json={"to_state": "Done"}
    )
    assert r_disp.status_code == 202
    await api_env.seed.rollback()
    exec_id = await _find_active_exec(api_env.seed, iss_a1_id)

    with pytest.raises(ProblemException) as exc_dec:
        await GateCoordinator.record_decision(
            api_env.seed,
            exec_id,
            hook.id,
            GateDecision(
                decision="approve",
                reason_markdown="Attempt cross-project BLOCKS",
                add_links=(LinkSpec(link_type="BLOCKS", target=iss_b1_key),),
                verdict_sha256=b"neg-link",
            ),
        )
    assert exc_dec.value.code == "HOOK_MUTATION_NOT_ALLOWED"
    await api_env.seed.rollback()

    iss_after = await api_env.seed.get(Issue, iss_a1_id)
    assert iss_after is not None
    assert iss_after.state_id == states_a["In Progress"]
    links_count = (
        await api_env.seed.execute(
            select(func.count()).select_from(ObjectLink).where(ObjectLink.source_id == iss_a1_id)
        )
    ).scalar_one()
    assert links_count == 0


# ---------------------------------------------------------------------------
# Test Case 3: Environment & Mode Compatibility Parity
# ---------------------------------------------------------------------------


async def test_case_3_mode_compatibility_parity(
    api_env: ApiEnv,
    make_user: Callable[..., Awaitable[SeededUser]],
    make_project: Callable[..., Awaitable[uuid.UUID]],
    as_principal: Callable[..., httpx.AsyncClient],
) -> None:
    """Hookless lifecycle, string lookups, datetime dates, and duplicate link idempotency preserve parity."""
    owner = await make_user("sb5_mode_owner", workspace_role="WORKSPACE_ADMIN")
    dev = await make_user("sb5_mode_dev", workspace_role="WORKSPACE_MEMBER")
    proj_id = await make_project(
        "SB5M", created_by=owner, roles={owner: "PROJECT_ADMIN", dev: "MEMBER"}
    )
    states = await _get_states(api_env.seed, proj_id)
    c_dev = as_principal(dev)

    # Hookless begin-work / complete-work workflow remains intact
    r_iss = await c_dev.post(
        "/api/v1/projects/SB5M/issues",
        json={"summary": "Hookless parity issue", "state_id": str(states["Todo"])},
    )
    r_iss2 = await c_dev.post(
        "/api/v1/projects/SB5M/issues",
        json={"summary": "Parity sibling", "state_id": str(states["Todo"])},
    )
    assert r_iss.status_code == 201
    assert r_iss2.status_code == 201
    iss_key = r_iss.json()["key"]
    iss2_id = uuid.UUID(r_iss2.json()["id"])

    r_bw = await c_dev.post(f"/api/v1/issues/{iss_key}/begin-work", json={"plan_markdown": "plan"})
    assert r_bw.status_code == 200
    r_tr = await c_dev.post(f"/api/v1/issues/{iss_key}/transitions", json={"to_state": "Done"})
    assert r_tr.status_code == 200
    await api_env.seed.rollback()

    # String lookups + datetime + empty custom field ignore + duplicate assignees/links deduplication
    iss_obj = await api_env.seed.get(Issue, iss2_id)
    assert iss_obj is not None
    caller = PrincipalContext(
        principal_id=owner.id, workspace_id=api_env.workspace_id, token_scopes=("session",)
    )
    ch = await apply_field_updates(
        api_env.seed,
        iss_obj,
        {
            "labels": ["new-mode-lbl", "new-mode-lbl"],
            "priority": "no-such-priority",
            "assignees": [dev.id, dev.id, "  ", "external-vendor@example.com"],
            "start_date": dt.datetime(2026, 12, 2, 10, 30, tzinfo=dt.UTC),
            "due_date": "   ",
            "cycle": "Nonexistent Cycle",
            "custom_fields.nonexistent-slug": "ignored",
        },
        caller,
    )
    await api_env.seed.commit()
    assert ch["start_date"][1] == "2026-12-02"
    assert ch["due_date"][1] is None
    assert "priority" not in ch
    assert "custom_fields.nonexistent-slug" not in ch

    assignee_rows = (
        (await api_env.seed.execute(select(IssueAssignee).where(IssueAssignee.issue_id == iss2_id)))
        .scalars()
        .all()
    )
    assert len(assignee_rows) == 2

    # Idempotent same-project duplicate link (iss_obj SB5M-2 -> iss_key SB5M-1)
    await GateCoordinator._apply_links(  # noqa: SLF001
        api_env.seed,
        iss_obj,
        (
            LinkSpec(link_type="RELATES_TO", target=iss_key),
            LinkSpec(link_type="RELATES_TO", target=iss_key),
        ),
        owner.id,
    )
    await api_env.seed.commit()


# ---------------------------------------------------------------------------
# Test Case 4: Boundary, Rollback & Edge Guards
# ---------------------------------------------------------------------------


async def test_case_4_boundary_rollback_and_edge_guards(
    api_env: ApiEnv,
    make_user: Callable[..., Awaitable[SeededUser]],
    make_project: Callable[..., Awaitable[uuid.UUID]],
    as_principal: Callable[..., httpx.AsyncClient],
) -> None:
    """SAVEPOINT rollback leaves zero partial label/link mutations on downstream errors."""
    admin = await make_user("sb5_edge_admin", workspace_role="WORKSPACE_ADMIN")
    proj_id = await make_project("SB5E", created_by=admin, roles={admin: "PROJECT_ADMIN"})
    proj_b = await make_project("SB5F", created_by=admin, roles={admin: "PROJECT_ADMIN"})
    states = await _get_states(api_env.seed, proj_id)
    states_b = await _get_states(api_env.seed, proj_b)
    c_admin = as_principal(admin)

    r1 = await c_admin.post(
        "/api/v1/projects/SB5E/issues",
        json={"summary": "Rollback target 1", "state_id": str(states["In Progress"])},
    )
    r2 = await c_admin.post(
        "/api/v1/projects/SB5E/issues",
        json={"summary": "Rollback target 2", "state_id": str(states["In Progress"])},
    )
    rb = await c_admin.post(
        "/api/v1/projects/SB5F/issues",
        json={"summary": "Foreign target", "state_id": str(states_b["In Progress"])},
    )
    assert r1.status_code == 201
    assert r2.status_code == 201
    assert rb.status_code == 201
    iss1_id = uuid.UUID(r1.json()["id"])
    iss2_key = r2.json()["key"]
    iss_b_key = rb.json()["key"]
    await api_env.seed.commit()

    iss1 = await api_env.seed.get(Issue, iss1_id)
    assert iss1 is not None
    caller = PrincipalContext(
        principal_id=admin.id, workspace_id=api_env.workspace_id, token_scopes=("session",)
    )

    # Empty dict / None return {}
    assert await apply_field_updates(api_env.seed, iss1, {}, caller) == {}
    assert is_in_mutable_universe("custom_fields.valid_slug-1") is True
    validate_field_updates([], None)

    # Atomic SAVEPOINT rollback: valid label creation rolled back if later field fails
    for bad_payload in (
        {"labels": ["should-rollback-lbl"], "start_date": "not-a-date"},
        {"labels": ["should-rollback-lbl"], "due_date": 12345},
        {"labels": ["   "]},
    ):
        with pytest.raises(ProblemException) as exc_p:
            await apply_field_updates(api_env.seed, iss1, bad_payload, caller)
        assert exc_p.value.status == 422
        assert exc_p.value.code == "INVALID_VALUE"

    rolled_back_lbl = (
        await api_env.seed.execute(
            select(ProjectLabel).where(
                ProjectLabel.project_id == proj_id,
                ProjectLabel.name == "should-rollback-lbl",
            )
        )
    ).scalar_one_or_none()
    assert rolled_back_lbl is None

    # Atomic SAVEPOINT rollback in _apply_links: valid link #1 rolled back when link #2 fails
    with pytest.raises(ProblemException) as exc_l:
        await GateCoordinator._apply_links(  # noqa: SLF001
            api_env.seed,
            iss1,
            (
                LinkSpec(link_type="RELATES_TO", target=iss2_key),
                LinkSpec(link_type="BLOCKS", target=iss_b_key),
            ),
            admin.id,
        )
    assert exc_l.value.code == "HOOK_MUTATION_NOT_ALLOWED"

    partial_links = (
        await api_env.seed.execute(
            select(func.count()).select_from(ObjectLink).where(ObjectLink.source_id == iss1_id)
        )
    ).scalar_one()
    assert partial_links == 0
