# Copyright 2026 Kanban Platform Contributors
# Apache-2.0 License. See LICENSE for details.
"""Feature tests for 60m (3,600,000 ms) gate timeout ceiling and PendingGateSummary."""

from __future__ import annotations

import base64
import datetime as dt
import uuid
from typing import TYPE_CHECKING

import pytest
from pydantic import ValidationError
from sqlalchemy import select, text

from database.models.agent_definition import AgentDefinition
from database.models.principals import Principal
from database.models.projects import Project, WorkflowState
from database.models.workflow import (
    DefaultWorkflowHook,
    WorkflowHookInvocation,
    WorkflowTransitionExecution,
    WorkflowTransitionHook,
)
from kanban.agents.reality_checker_persona import (
    CANONICAL_REALITY_CHECKER_SYSTEM_INSTRUCTIONS_MD,
)
from kanban.agents.schemas import AgentDefinitionCreate, AgentDefinitionPatch
from kanban.api.v1.admin.ai_schemas import ProviderConfigCreate, ProviderConfigUpdate
from kanban.api.v1.admin.default_workflow_hooks import (
    DefaultWorkflowHookCreateRequest,
    DefaultWorkflowHookUpdateRequest,
)
from kanban.api.v1.schemas.projects import ProjectCreate, ProjectPatch
from kanban.workflows.default_hooks import (
    materialize_default_workflow_hooks,
    resolve_default_hook_timeout_ms,
)
from kanban.workflows.gate_types import (
    DEFAULT_RC_DONE_GATE_TIMEOUT_MS,
    MAX_GATE_TIMEOUT_MS,
    resolve_effective_gate_timeout_ms,
)
from kanban.workflows.hooks_service import (
    WorkflowHookCreateRequest,
    WorkflowHookUpdateRequest,
)
from kanban.workflows.manifest import compute_hook_manifest_sha256

if TYPE_CHECKING:
    from collections.abc import Awaitable, Callable

    import httpx
    from sqlalchemy.ext.asyncio import AsyncSession

    from kanban.tests.api.conftest import ApiEnv, SeededUser

pytestmark = pytest.mark.committed_db


async def _enroll_mfa(session: AsyncSession, user_id: uuid.UUID) -> None:
    """Enroll and confirm TOTP factor for AAL2 admin endpoints."""
    await session.execute(
        text("SELECT kb_auth.totp_enroll(:p_id, :blob, :dek, 'test-kid-1')"),
        {
            "p_id": user_id,
            "blob": b"\x01" + b"\x00" * 28,
            "dek": b"\x01" + b"\x00" * 44,
        },
    )
    res = await session.execute(
        text("SELECT id FROM kb_auth.totp_get_pending(:p_id)"),
        {"p_id": user_id},
    )
    p_row = res.mappings().first()
    if p_row:
        await session.execute(
            text("SELECT kb_auth.totp_confirm(:p_fid, 100)"),
            {"p_fid": p_row["id"]},
        )
    await session.commit()


def test_timeout_constants_and_resolution_bounds() -> None:
    """Verify 60m ceiling, 30m RC default constants, bool rejection, and clamping."""
    assert MAX_GATE_TIMEOUT_MS == 3_600_000
    assert DEFAULT_RC_DONE_GATE_TIMEOUT_MS == 1_800_000

    assert resolve_effective_gate_timeout_ms(1_800_000, None, None) == 1_800_000
    assert resolve_effective_gate_timeout_ms(3_600_000, None, None) == 3_600_000
    assert resolve_effective_gate_timeout_ms(3_600_001, None, None) == 3_600_000
    assert resolve_effective_gate_timeout_ms(999, None, None) == 1_000
    assert resolve_effective_gate_timeout_ms(None, 2_400_000, 60_000) == 2_400_000
    assert resolve_effective_gate_timeout_ms(None, None, 3_600_000) == 3_600_000

    # Bool values must be rejected in precedence and fallback
    assert (
        resolve_effective_gate_timeout_ms(
            hook_timeout_ms=True,
            project_default_timeout_ms=1_800_000,
            agent_timeout_ms=60_000,
        )
        == 1_800_000
    )
    assert (
        resolve_effective_gate_timeout_ms(
            hook_timeout_ms=None,
            project_default_timeout_ms=False,
            agent_timeout_ms=120_000,
        )
        == 120_000
    )
    assert (
        resolve_effective_gate_timeout_ms(
            hook_timeout_ms=None,
            project_default_timeout_ms=None,
            agent_timeout_ms=True,
        )
        == 60_000
    )
    assert (
        resolve_effective_gate_timeout_ms(
            None,
            None,
            None,
            fallback_default_ms=True,
        )
        == 60_000
    )


def test_all_schemas_accept_30m_and_60m_and_reject_out_of_bounds() -> None:
    """All Pydantic & MCP schemas accept 1,800,000 / 3,600,000 and reject 999 / 3,600,001."""
    for valid_ms in (1_800_000, 3_600_000):
        assert (
            ProjectCreate(
                name="Proj", identifier="PRJ", default_gate_timeout_ms=valid_ms
            ).default_gate_timeout_ms
            == valid_ms
        )
        assert ProjectPatch(default_gate_timeout_ms=valid_ms).default_gate_timeout_ms == valid_ms
        assert (
            WorkflowHookCreateRequest(
                name="Hook",
                from_state="In Progress",
                to_state="Done",
                hook_kind="agent_interceptor",
                timeout_ms=valid_ms,
            ).timeout_ms
            == valid_ms
        )
        assert WorkflowHookUpdateRequest(timeout_ms=valid_ms).timeout_ms == valid_ms
        assert (
            DefaultWorkflowHookCreateRequest(
                name="DefHook",
                scope_kind="system",
                to_state_name="Done",
                timeout_ms=valid_ms,
            ).timeout_ms
            == valid_ms
        )
        assert DefaultWorkflowHookUpdateRequest(timeout_ms=valid_ms).timeout_ms == valid_ms
        assert (
            AgentDefinitionCreate(
                slug="rc-test",
                display_name="RC Test",
                harness_kind="in_app_sdk",
                provider_kind="gemini",
                model_id="gemini-4-hydrogen-low",
                timeout_ms=valid_ms,
            ).timeout_ms
            == valid_ms
        )
        assert AgentDefinitionPatch(timeout_ms=valid_ms).timeout_ms == valid_ms
        assert (
            ProviderConfigCreate(
                provider_kind="gemini",
                display_name="Gemini",
                settings={"timeout_ms": valid_ms, "cutoff_timeout_ms": valid_ms},
            ).settings["timeout_ms"]
            == valid_ms
        )
        assert (ProviderConfigUpdate(settings={"timeout_ms": valid_ms}).settings or {})[
            "timeout_ms"
        ] == valid_ms

    # Generic AgentDefinitionCreate keeps 60000 default
    default_agent = AgentDefinitionCreate(
        slug="generic-agent",
        display_name="Generic Agent",
        harness_kind="in_app_sdk",
        provider_kind="gemini",
        model_id="gemini-4-hydrogen-low",
    )
    assert default_agent.timeout_ms == 60_000

    # Reject 999 and 3,600,001 across all schemas
    for invalid_ms in (999, 3_600_001):
        with pytest.raises(ValidationError):
            ProjectCreate(name="Bad", identifier="BAD", default_gate_timeout_ms=invalid_ms)
        with pytest.raises(ValidationError):
            ProjectPatch(default_gate_timeout_ms=invalid_ms)
        with pytest.raises(ValidationError):
            WorkflowHookCreateRequest(
                name="BadHook",
                from_state="In Progress",
                to_state="Done",
                hook_kind="agent_interceptor",
                timeout_ms=invalid_ms,
            )
        with pytest.raises(ValidationError):
            WorkflowHookUpdateRequest(timeout_ms=invalid_ms)
        with pytest.raises(ValidationError):
            DefaultWorkflowHookCreateRequest(
                name="BadDefHook",
                scope_kind="system",
                to_state_name="Done",
                timeout_ms=invalid_ms,
            )
        with pytest.raises(ValidationError):
            DefaultWorkflowHookUpdateRequest(timeout_ms=invalid_ms)
        with pytest.raises(ValidationError):
            AgentDefinitionCreate(
                slug="bad-agent",
                display_name="Bad Agent",
                harness_kind="in_app_sdk",
                provider_kind="gemini",
                model_id="gemini-4-hydrogen-low",
                timeout_ms=invalid_ms,
            )
        with pytest.raises(ValidationError):
            AgentDefinitionPatch(timeout_ms=invalid_ms)
        with pytest.raises(ValidationError):
            ProviderConfigCreate(
                provider_kind="gemini",
                display_name="Bad Gemini",
                settings={"timeout_ms": invalid_ms},
            )
        with pytest.raises(ValidationError):
            ProviderConfigUpdate(settings={"timeout_ms": invalid_ms})


def test_resolve_default_hook_timeout_ms_rc_done_gate() -> None:
    """agency-reality-checker-done-gate defaults to 1,800,000 when unset or legacy."""
    assert resolve_default_hook_timeout_ms("agency-reality-checker-done-gate", None) == 1_800_000
    assert resolve_default_hook_timeout_ms("agency-reality-checker-done-gate", 60_000) == 1_800_000
    assert resolve_default_hook_timeout_ms("agency-reality-checker-done-gate", 600_000) == 1_800_000
    assert (
        resolve_default_hook_timeout_ms("agency-reality-checker-done-gate", 3_600_000) == 3_600_000
    )
    assert (
        resolve_default_hook_timeout_ms(
            "custom-done-gate", None, agent_slug="@agency-reality-checker-done-gate"
        )
        == 1_800_000
    )
    assert resolve_default_hook_timeout_ms("other-hook", None) is None
    assert resolve_default_hook_timeout_ms("other-hook", 60_000) == 60_000


async def test_api_roundtrips_and_rc_default_hook_materialization(  # noqa: PLR0915
    api_env: ApiEnv,
    make_user: Callable[..., Awaitable[SeededUser]],
    make_project: Callable[..., Awaitable[uuid.UUID]],
    as_principal: Callable[..., httpx.AsyncClient],
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Verify REST endpoints accept 30m/60m, reject 999/3600001 with 422, and preserve RC prompt."""
    monkeypatch.delenv("KANBAN_KEYRING_FILE", raising=False)
    monkeypatch.setenv("KANBAN_MASTER_KEK", base64.b64encode(b"k" * 32).decode("ascii"))
    monkeypatch.setenv("KANBAN_AUTH_PEPPER", base64.b64encode(b"p" * 32).decode("ascii"))
    monkeypatch.setenv("KANBAN_SESSION_HMAC_KEY", base64.b64encode(b"s" * 32).decode("ascii"))
    monkeypatch.setenv("KANBAN_MASTER_KEK_KID", "test-kid-1")

    session = api_env.seed
    ws_id = api_env.workspace_id
    admin = await make_user("gate60_admin", workspace_role="SERVER_ADMIN")
    await _enroll_mfa(session, admin.id)
    client = as_principal(admin, aal_level=2)

    # 1. Create agency-reality-checker-done-gate AgentDefinition with 1,800,000 ms & empty prompt
    # Service populates CANONICAL_REALITY_CHECKER_SYSTEM_INSTRUCTIONS_MD verbatim.
    rc_resp = await client.post(
        f"/api/v1/workspaces/{ws_id}/agent-definitions",
        json={
            "slug": "agency-reality-checker-done-gate",
            "display_name": "Agency Reality Checker Done Gate",
            "harness_kind": "in_app_sdk",
            "provider_kind": "gemini",
            "model_id": "gemini-4-hydrogen-low",
            "timeout_ms": 1_800_000,
        },
    )
    assert rc_resp.status_code == 201, rc_resp.text
    rc_body = rc_resp.json()
    assert rc_body["timeout_ms"] == 1_800_000
    assert rc_body["system_instructions_md"] == CANONICAL_REALITY_CHECKER_SYSTEM_INSTRUCTIONS_MD

    # 2. Agent definition accepts 3,600,000 and rejects 3,600,001 / 999 (422)
    ag_60m = await client.post(
        f"/api/v1/workspaces/{ws_id}/agent-definitions",
        json={
            "slug": "ag-60m-test",
            "display_name": "AG 60m",
            "harness_kind": "in_app_sdk",
            "provider_kind": "gemini",
            "model_id": "gemini-4-hydrogen-low",
            "timeout_ms": 3_600_000,
        },
    )
    assert ag_60m.status_code == 201, ag_60m.text
    assert ag_60m.json()["timeout_ms"] == 3_600_000

    for bad_ms in (999, 3_600_001):
        bad_ag = await client.post(
            f"/api/v1/workspaces/{ws_id}/agent-definitions",
            json={
                "slug": f"ag-bad-{bad_ms}",
                "display_name": "Bad",
                "harness_kind": "in_app_sdk",
                "provider_kind": "gemini",
                "model_id": "gemini-4-hydrogen-low",
                "timeout_ms": bad_ms,
            },
        )
        assert bad_ag.status_code == 422, bad_ag.text

    # 3. Default workflow hook accepts 3,600,000 and rejects 3,600,001 / 999 (422)
    def_resp = await client.post(
        "/api/v1/admin/default-workflow-hooks",
        json={
            "name": "agency-reality-checker-done-gate",
            "scope_kind": "system",
            "from_state_name": "*",
            "to_state_name": "Done",
            "hook_kind": "agent_async",
            "agent": "@agency-reality-checker-done-gate",
            "failure_policy": "fail_closed",
            "timeout_ms": None,
        },
    )
    assert def_resp.status_code == 201, def_resp.text

    def_60m = await client.post(
        "/api/v1/admin/default-workflow-hooks",
        json={
            "name": "sixty-min-default-hook",
            "scope_kind": "system",
            "from_state_name": "*",
            "to_state_name": "Done",
            "hook_kind": "agent_async",
            "agent": "@ag-60m-test",
            "timeout_ms": 3_600_000,
        },
    )
    assert def_60m.status_code == 201, def_60m.text
    assert def_60m.json()["timeout_ms"] == 3_600_000

    for bad_ms in (999, 3_600_001):
        bad_def = await client.post(
            "/api/v1/admin/default-workflow-hooks",
            json={
                "name": f"bad-def-{bad_ms}",
                "scope_kind": "system",
                "to_state_name": "Done",
                "hook_kind": "agent_async",
                "agent": "@ag-60m-test",
                "timeout_ms": bad_ms,
            },
        )
        assert bad_def.status_code == 422, bad_def.text

    # 4. Materialize default hooks onto a project -> RC hook defaults to 1,800,000 ms
    proj_id = await make_project("RC30", created_by=admin, roles={admin: "PROJECT_ADMIN"})
    materialized = await materialize_default_workflow_hooks(
        session, ws_id, proj_id, skip_existing=True
    )
    rc_hooks = [h for h in materialized if h.name == "agency-reality-checker-done-gate"]
    assert len(rc_hooks) == 1
    assert rc_hooks[0].timeout_ms == 1_800_000

    sixty_hooks = [h for h in materialized if h.name == "sixty-min-default-hook"]
    assert len(sixty_hooks) == 1
    assert sixty_hooks[0].timeout_ms == 3_600_000

    # Verify DefaultWorkflowHook row untouched vs prompt invariant
    rc_agent_row = (
        await session.execute(
            select(AgentDefinition).where(
                AgentDefinition.workspace_id == ws_id,
                AgentDefinition.slug == "agency-reality-checker-done-gate",
            )
        )
    ).scalar_one()
    assert rc_agent_row.system_instructions_md == CANONICAL_REALITY_CHECKER_SYSTEM_INSTRUCTIONS_MD

    # 5. Project PATCH & Hook CREATE/PATCH accept 3,600,000 and reject 999 / 3,600,001
    proj_patch_ok = await client.patch(
        "/api/v1/projects/RC30",
        json={"default_gate_timeout_ms": 3_600_000},
    )
    assert proj_patch_ok.status_code == 200, proj_patch_ok.text
    assert proj_patch_ok.json()["default_gate_timeout_ms"] == 3_600_000

    for bad_ms in (999, 3_600_001):
        proj_patch_bad = await client.patch(
            "/api/v1/projects/RC30",
            json={"default_gate_timeout_ms": bad_ms},
        )
        assert proj_patch_bad.status_code == 422, proj_patch_bad.text

    hook_create_ok = await client.post(
        "/api/v1/projects/RC30/workflow-hooks",
        json={
            "name": "custom-60m-hook",
            "from_state": "In Progress",
            "to_state": "Done",
            "hook_kind": "agent_interceptor",
            "agent": "ag-60m-test",
            "timeout_ms": 3_600_000,
        },
    )
    assert hook_create_ok.status_code == 201, hook_create_ok.text
    hook_id = hook_create_ok.json()["id"]
    assert hook_create_ok.json()["timeout_ms"] == 3_600_000
    assert hook_create_ok.json()["effective_timeout_ms"] == 3_600_000

    hook_patch_ok = await client.patch(
        f"/api/v1/workflow-hooks/{hook_id}",
        json={"timeout_ms": 1_800_000},
    )
    assert hook_patch_ok.status_code == 200, hook_patch_ok.text
    assert hook_patch_ok.json()["timeout_ms"] == 1_800_000
    assert hook_patch_ok.json()["effective_timeout_ms"] == 1_800_000

    for bad_ms in (999, 3_600_001):
        hook_patch_bad = await client.patch(
            f"/api/v1/workflow-hooks/{hook_id}",
            json={"timeout_ms": bad_ms},
        )
        assert hook_patch_bad.status_code == 422, hook_patch_bad.text

    # 6. Provider config accepts 3,600,000 and rejects 3,600,001 / 999
    prov_ok = await client.post(
        "/api/v1/admin/ai/providers",
        json={
            "provider_kind": "gemini",
            "display_name": "Gemini 60m",
            "model_allowlist": ["gemini-4-hydrogen-low"],
            "settings": {"timeout_ms": 3_600_000},
        },
    )
    assert prov_ok.status_code == 201, prov_ok.text
    assert prov_ok.json()["settings"]["timeout_ms"] == 3_600_000

    for bad_ms in (999, 3_600_001):
        prov_bad = await client.post(
            "/api/v1/admin/ai/providers",
            json={
                "provider_kind": "gemini",
                "display_name": f"Bad Gemini {bad_ms}",
                "model_allowlist": ["gemini-4-hydrogen-low"],
                "settings": {"timeout_ms": bad_ms},
            },
        )
        assert prov_bad.status_code == 422, prov_bad.text

    # Also verify DefaultWorkflowHook row cleanup/update check constraint directly in DB
    dwh = DefaultWorkflowHook(
        scope_kind="system",
        workspace_id=None,
        name="direct-db-30m",
        from_state_name="*",
        to_state_name="Done",
        hook_kind="agent_async",
        agent_slug="ag-60m-test",
        timeout_ms=1_800_000,
    )
    session.add(dwh)
    await session.commit()


async def test_pending_gate_summary_deadline_batch_and_single_issue(  # noqa: PLR0915
    api_env: ApiEnv,
    make_user: Callable[..., Awaitable[SeededUser]],
    make_project: Callable[..., Awaitable[uuid.UUID]],
    as_principal: Callable[..., httpx.AsyncClient],
) -> None:
    """PendingGateSummary.deadline_at uses deadline_at or effective fallback in both paths."""
    session = api_env.seed
    ws_id = api_env.workspace_id
    admin = await make_user("pg_admin", workspace_role="WORKSPACE_ADMIN")
    proj_id = await make_project("PGS", created_by=admin, roles={admin: "PROJECT_ADMIN"})
    client = as_principal(admin)

    # Set project default_gate_timeout_ms = 1,800,000 ms (30m)
    proj = await session.get(Project, proj_id)
    assert proj is not None
    proj.default_gate_timeout_ms = 1_800_000
    await session.commit()

    states = {
        str(r[0]): r[1]
        for r in (
            await session.execute(
                select(WorkflowState.name, WorkflowState.id).where(
                    WorkflowState.project_id == proj_id
                )
            )
        ).all()
    }
    in_prog_id = states["In Progress"]
    done_id = states["Done"]

    # Seed agent definition with 60,000 ms timeout (distinct from project & hook timeouts)
    agent_p = Principal(
        id=uuid.uuid4(),
        workspace_id=ws_id,
        principal_type="AGENT",
        display_name="PG Deadline Agent",
    )
    session.add(agent_p)
    await session.flush()

    agent_def = AgentDefinition(
        id=uuid.uuid4(),
        workspace_id=ws_id,
        principal_id=agent_p.id,
        slug="pg-deadline-agent",
        display_name="PG Deadline Agent",
        harness_kind="in_app_sdk",
        provider_kind="gemini",
        model_id="gemini-4-hydrogen-low",
        timeout_ms=60_000,
    )
    session.add(agent_def)

    hook_manifest = compute_hook_manifest_sha256(
        hook_kind="agent_interceptor",
        wasm_module_sha256=None,
        agent_definition_id=agent_def.id,
        allowed_mutable_fields=[],
        failure_policy="fail_closed",
        from_state_id=in_prog_id,
        to_state_id=done_id,
    )
    hook = WorkflowTransitionHook(
        id=uuid.uuid4(),
        workspace_id=ws_id,
        project_id=proj_id,
        from_state_id=in_prog_id,
        to_state_id=done_id,
        sort_rank="10",
        name="pg-deadline-hook",
        hook_kind="agent_interceptor",
        is_enabled=True,
        agent_definition_id=agent_def.id,
        allowed_mutable_fields=[],
        failure_policy="fail_closed",
        manifest_sha256=hook_manifest,
        timeout_ms=2_400_000,  # 40m override
    )
    session.add(hook)
    await session.commit()

    # Create issue and trigger async gate -> invocation.deadline_at is started_at + 2,400,000 ms
    create_resp = await client.post(
        "/api/v1/projects/PGS/issues",
        json={
            "summary": "PendingGateSummary Deadline Test",
            "description_markdown": "Verify single-issue and batch deadline_at parity",
            "state_id": str(in_prog_id),
        },
    )
    assert create_resp.status_code == 201, create_resp.text
    issue_key = create_resp.json()["key"]

    t_resp = await client.post(
        f"/api/v1/issues/{issue_key}/transitions",
        json={"to_state": "Done"},
    )
    assert t_resp.status_code == 202, t_resp.text
    exec_id = uuid.UUID(t_resp.json()["execution_id"])

    await session.rollback()
    inv = (
        await session.execute(
            select(WorkflowHookInvocation).where(
                WorkflowHookInvocation.execution_id == exec_id,
                WorkflowHookInvocation.hook_id == hook.id,
            )
        )
    ).scalar_one()

    # 1. Explicit persisted deadline_at (e.g. shifted to +45m = 2,700,000 ms) takes precedence
    explicit_deadline = inv.started_at + dt.timedelta(milliseconds=2_700_000)
    inv.deadline_at = explicit_deadline
    await session.commit()

    single_1 = await client.get(f"/api/v1/issues/{issue_key}")
    assert single_1.status_code == 200, single_1.text
    batch_1 = await client.get("/api/v1/projects/PGS/issues")
    assert batch_1.status_code == 200, batch_1.text

    single_dl_1 = dt.datetime.fromisoformat(single_1.json()["pending_gate"]["deadline_at"])
    batch_items_1 = {item["key"]: item for item in batch_1.json()["items"]}
    batch_dl_1 = dt.datetime.fromisoformat(batch_items_1[issue_key]["pending_gate"]["deadline_at"])
    assert single_dl_1 == explicit_deadline
    assert batch_dl_1 == explicit_deadline

    # 2. Legacy row with invocation.deadline_at = None uses hook.timeout_ms (2,400,000 ms)
    inv = (
        await session.execute(
            select(WorkflowHookInvocation).where(WorkflowHookInvocation.id == inv.id)
        )
    ).scalar_one()
    inv.deadline_at = None
    await session.commit()

    expected_hook_dl = inv.started_at + dt.timedelta(milliseconds=2_400_000)
    single_2 = await client.get(f"/api/v1/issues/{issue_key}")
    assert single_2.status_code == 200, single_2.text
    batch_2 = await client.get("/api/v1/projects/PGS/issues")
    assert batch_2.status_code == 200, batch_2.text

    single_dl_2 = dt.datetime.fromisoformat(single_2.json()["pending_gate"]["deadline_at"])
    batch_dl_2 = dt.datetime.fromisoformat(
        {item["key"]: item for item in batch_2.json()["items"]}[issue_key]["pending_gate"][
            "deadline_at"
        ]
    )
    assert single_dl_2 == expected_hook_dl
    assert batch_dl_2 == expected_hook_dl

    # 3. With deadline_at = None and hook.timeout_ms = None, fall back to project (1,800,000 ms)
    hook_row = (
        await session.execute(
            select(WorkflowTransitionHook).where(WorkflowTransitionHook.id == hook.id)
        )
    ).scalar_one()
    hook_row.timeout_ms = None
    await session.commit()

    expected_proj_dl = inv.started_at + dt.timedelta(milliseconds=1_800_000)
    single_3 = await client.get(f"/api/v1/issues/{issue_key}")
    assert single_3.status_code == 200, single_3.text
    batch_3 = await client.get("/api/v1/projects/PGS/issues")
    assert batch_3.status_code == 200, batch_3.text

    single_dl_3 = dt.datetime.fromisoformat(single_3.json()["pending_gate"]["deadline_at"])
    batch_dl_3 = dt.datetime.fromisoformat(
        {item["key"]: item for item in batch_3.json()["items"]}[issue_key]["pending_gate"][
            "deadline_at"
        ]
    )
    assert single_dl_3 == expected_proj_dl
    assert batch_dl_3 == expected_proj_dl

    # Sanity check execution row exists
    exec_row = await session.get(WorkflowTransitionExecution, exec_id)
    assert exec_row is not None
