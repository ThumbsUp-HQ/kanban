# Copyright 2026 Kanban Platform Contributors
# Apache-2.0 License. See LICENSE for details.
"""Unit and integration tests for complete_work standalone gate proof decoupling (KAN-616)."""

from __future__ import annotations

import uuid
from typing import TYPE_CHECKING, Any

import pytest
from sqlalchemy import select

from database.models.agent_definition import AgentDefinition
from database.models.issues import Issue, IssueComment
from database.models.principals import Principal
from database.models.projects import WorkflowState
from database.models.workflow import WorkflowTransitionHook
from kanban.issues.workflow_service import render_proof_table
from kanban.workflows.manifest import compute_hook_manifest_sha256

if TYPE_CHECKING:
    from collections.abc import Awaitable, Callable

    import httpx

    from kanban.tests.api.conftest import ApiEnv, SeededUser

pytestmark = pytest.mark.committed_db


def _canonical_rc_report(verdict: str = "READY", grade: str = "A") -> str:
    return f"""# Integration Agent Reality-Based Report

## Reality Check Validation
- Verified all deliverables against acceptance criteria.

## Complete System Evidence
- System running cleanly with zero errors.

## Integration Testing Results
- All unit and integration test suites executed cleanly.

## Comprehensive Issue Assessment
- Root cause identified and systematically resolved.

## Realistic Quality Certification
- Verdict: {verdict}
- Grade: {grade}

## Deployment Readiness Assessment
- Ready for immediate production deployment.
"""


async def _attach_agent_interceptor_hook(
    api_env: ApiEnv,
    workspace_id: uuid.UUID,
    project_id: uuid.UUID,
    to_state_id: uuid.UUID,
) -> WorkflowTransitionHook:
    session = api_env.seed
    agent_p = Principal(
        id=uuid.uuid7() if hasattr(uuid, "uuid7") else uuid.uuid4(),
        workspace_id=workspace_id,
        principal_type="AGENT",
        display_name="Reality Checker Gate",
    )
    session.add(agent_p)
    await session.flush()

    agent_def = AgentDefinition(
        id=uuid.uuid7() if hasattr(uuid, "uuid7") else uuid.uuid4(),
        workspace_id=workspace_id,
        project_id=project_id,
        principal_id=agent_p.id,
        slug=f"rc-gate-{uuid.uuid4().hex[:8]}",
        display_name="Reality Checker Gate",
        harness_kind="in_app_sdk",
        provider_kind="openai",
        model_id="gpt-4o",
        timeout_ms=60000,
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
        sort_rank="10",
        name="agent_gate",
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
    return hook


def test_render_proof_table_pending_gate_and_dual_gate() -> None:
    """KAN-616: render_proof_table renders Pending Gate when reality_checker is omitted or None."""
    base_proof: dict[str, Any] = {
        "qa_dir": "docs/qa/KAN-616/",
        "artifacts": [
            "docs/qa/KAN-616/unit-test-results.txt",
            "docs/qa/KAN-616/build-check.txt",
        ],
        "ci_run_url": "https://dash.hackedyour.info/runs/616",
    }

    rendered_omitted = render_proof_table("Implemented KAN-616 cleanly.", base_proof)
    assert "| **Verdict** | `Pending Gate` |" in rendered_omitted
    assert "| **Grade** | `Pending Gate` |" in rendered_omitted
    assert "| **Report** | `Pending Gate` |" in rendered_omitted
    assert "| **Artifacts** | 2 files |" in rendered_omitted

    rendered_none = render_proof_table(
        "Implemented KAN-616 cleanly.", {**base_proof, "reality_checker": None}
    )
    assert "| **Verdict** | `Pending Gate` |" in rendered_none
    assert "| **Grade** | `Pending Gate` |" in rendered_none
    assert "| **Report** | `Pending Gate` |" in rendered_none

    rendered_dual = render_proof_table(
        "Implemented KAN-616 cleanly.",
        {
            **base_proof,
            "reality_checker": {
                "verdict": "READY",
                "grade": "A",
                "report_path": "docs/qa/KAN-616/reality-checker-report.md",
            },
        },
    )
    assert "| **Verdict** | `READY` |" in rendered_dual
    assert "| **Grade** | `A` |" in rendered_dual
    assert "| **Report** | `docs/qa/KAN-616/reality-checker-report.md` |" in rendered_dual


async def test_complete_work_standalone_agent_gated_allows_null_reality_checker(
    api_env: ApiEnv,
    make_user: Callable[..., Awaitable[SeededUser]],
    make_project: Callable[..., Awaitable[uuid.UUID]],
    as_principal: Callable[..., httpx.AsyncClient],
) -> None:
    """KAN-616 positive: agent-gated complete_work accepts reality_checker=None."""
    user = await make_user("cw_builder", workspace_role="WORKSPACE_ADMIN")
    project_id = await make_project("CW1", created_by=user)

    done_state = (
        await api_env.seed.execute(
            select(WorkflowState).where(
                WorkflowState.project_id == project_id,
                WorkflowState.state_group == "completed",
            )
        )
    ).scalar_one()
    await _attach_agent_interceptor_hook(api_env, user.workspace_id, project_id, done_state.id)

    client = as_principal(user)
    create_resp = await client.post(
        f"/api/v1/projects/{project_id}/issues",
        json={"summary": "KAN-616 standalone gate test"},
    )
    assert create_resp.status_code == 201
    issue_key = create_resp.json()["key"]

    bw_resp = await client.post(
        f"/api/v1/issues/{issue_key}/begin-work",
        json={"plan_markdown": "Implement and test standalone gate proof decoupling."},
    )
    assert bw_resp.status_code == 200

    cw_resp = await client.post(
        f"/api/v1/issues/{issue_key}/complete-work",
        json={
            "summary_markdown": "Implemented KAN-616 with 100% passing unit tests.",
            "verification_proof": {
                "qa_dir": f"docs/qa/{issue_key}/",
                "artifacts": [f"docs/qa/{issue_key}/unit-test-results.txt"],
                "ci_run_url": "https://dash.hackedyour.info/runs/616",
            },
        },
    )
    assert cw_resp.status_code == 202, cw_resp.text
    body = cw_resp.json()
    assert body["status"] == "pending_agent_gate"
    assert body["execution_id"]

    issue = (
        await api_env.seed.execute(select(Issue).where(Issue.project_id == project_id))
    ).scalar_one()
    comments = (
        (
            await api_env.seed.execute(
                select(IssueComment)
                .where(IssueComment.issue_id == issue.id)
                .order_by(IssueComment.created_at.desc())
            )
        )
        .scalars()
        .all()
    )
    assert any("| **Verdict** | `Pending Gate` |" in c.body_markdown for c in comments)
    assert any("| **Report** | `Pending Gate` |" in c.body_markdown for c in comments)


async def test_complete_work_ungated_board_rejects_missing_reality_checker(
    api_env: ApiEnv,
    make_user: Callable[..., Awaitable[SeededUser]],
    make_project: Callable[..., Awaitable[uuid.UUID]],
    as_principal: Callable[..., httpx.AsyncClient],
) -> None:
    """KAN-616 negative: static board without agent_interceptor rejects reality_checker=None."""
    del api_env
    user = await make_user("cw_static", workspace_role="WORKSPACE_ADMIN")
    project_id = await make_project("CW2", created_by=user)

    client = as_principal(user)
    create_resp = await client.post(
        f"/api/v1/projects/{project_id}/issues",
        json={"summary": "KAN-616 ungated rejection test"},
    )
    assert create_resp.status_code == 201
    issue_key = create_resp.json()["key"]

    bw_resp = await client.post(
        f"/api/v1/issues/{issue_key}/begin-work",
        json={"plan_markdown": "Plan"},
    )
    assert bw_resp.status_code == 200

    cw_resp = await client.post(
        f"/api/v1/issues/{issue_key}/complete-work",
        json={
            "summary_markdown": "Plain summary without reality checker.",
            "verification_proof": {
                "qa_dir": f"docs/qa/{issue_key}/",
                "artifacts": [f"docs/qa/{issue_key}/unit-test-results.txt"],
                "ci_run_url": "https://dash.hackedyour.info/runs/616",
            },
        },
    )
    assert cw_resp.status_code == 422, cw_resp.text
    assert cw_resp.json()["code"] == "QA_VERDICT_NOT_READY"


async def test_complete_work_rejects_smuggled_report_and_lone_surrogate(
    api_env: ApiEnv,
    make_user: Callable[..., Awaitable[SeededUser]],
    make_project: Callable[..., Awaitable[uuid.UUID]],
    as_principal: Callable[..., httpx.AsyncClient],
) -> None:
    """KAN-616 negative: reject smuggled reality-checker-report.md when rc is omitted."""
    user = await make_user("cw_smuggle", workspace_role="WORKSPACE_ADMIN")
    project_id = await make_project("CW3", created_by=user)

    done_state = (
        await api_env.seed.execute(
            select(WorkflowState).where(
                WorkflowState.project_id == project_id,
                WorkflowState.state_group == "completed",
            )
        )
    ).scalar_one()
    await _attach_agent_interceptor_hook(api_env, user.workspace_id, project_id, done_state.id)

    client = as_principal(user)
    create_resp = await client.post(
        f"/api/v1/projects/{project_id}/issues",
        json={"summary": "KAN-616 smuggling test"},
    )
    assert create_resp.status_code == 201
    issue_key = create_resp.json()["key"]

    bw_resp = await client.post(
        f"/api/v1/issues/{issue_key}/begin-work",
        json={"plan_markdown": "Plan"},
    )
    assert bw_resp.status_code == 200

    smuggle_resp = await client.post(
        f"/api/v1/issues/{issue_key}/complete-work",
        json={
            "summary_markdown": "Attempted smuggling.",
            "verification_proof": {
                "qa_dir": f"docs/qa/{issue_key}/",
                "artifacts": [
                    f"docs/qa/{issue_key}/unit-test-results.txt",
                    f"docs/qa/{issue_key}/reality-checker-report.md",
                ],
                "ci_run_url": "https://dash.hackedyour.info/runs/616",
            },
        },
    )
    assert smuggle_resp.status_code == 422, smuggle_resp.text
    assert smuggle_resp.json()["code"] == "VALIDATION_FAILED"

    surrogate_payload = (
        '{"summary_markdown": "Invalid lone surrogate \\ud800 here.", '
        f'"verification_proof": {{"qa_dir": "docs/qa/{issue_key}/", '
        f'"artifacts": ["docs/qa/{issue_key}/unit-test-results.txt"], '
        '"ci_run_url": "https://dash.hackedyour.info/runs/616"}}'
    ).encode()
    surrogate_resp = await client.post(
        f"/api/v1/issues/{issue_key}/complete-work",
        content=surrogate_payload,
        headers={"Content-Type": "application/json"},
    )
    assert surrogate_resp.status_code == 422, surrogate_resp.text
    assert surrogate_resp.json()["code"] == "INVALID_UTF8_SURROGATE"


async def test_complete_work_dual_gate_populated_reality_checker_backward_compatible(
    api_env: ApiEnv,
    make_user: Callable[..., Awaitable[SeededUser]],
    make_project: Callable[..., Awaitable[uuid.UUID]],
    as_principal: Callable[..., httpx.AsyncClient],
) -> None:
    """KAN-616 backward compat: populated reality_checker enforces READY/A and 6-section report."""
    del api_env
    user = await make_user("cw_dual", workspace_role="WORKSPACE_ADMIN")
    project_id = await make_project("CW4", created_by=user)

    client = as_principal(user)
    create_resp = await client.post(
        f"/api/v1/projects/{project_id}/issues",
        json={"summary": "KAN-616 dual-gate compat test"},
    )
    assert create_resp.status_code == 201
    issue_key = create_resp.json()["key"]

    bw_resp = await client.post(
        f"/api/v1/issues/{issue_key}/begin-work",
        json={"plan_markdown": "Plan"},
    )
    assert bw_resp.status_code == 200

    cw_resp = await client.post(
        f"/api/v1/issues/{issue_key}/complete-work",
        json={
            "summary_markdown": _canonical_rc_report("READY", "A"),
            "verification_proof": {
                "qa_dir": f"docs/qa/{issue_key}/",
                "artifacts": [
                    f"docs/qa/{issue_key}/unit-test-results.txt",
                    f"docs/qa/{issue_key}/reality-checker-report.md",
                ],
                "reality_checker": {
                    "verdict": "READY",
                    "grade": "A",
                    "report_path": f"docs/qa/{issue_key}/reality-checker-report.md",
                },
                "ci_run_url": "https://dash.hackedyour.info/runs/616",
            },
        },
    )
    assert cw_resp.status_code == 200, cw_resp.text
    assert cw_resp.json()["status"] == "completed"
