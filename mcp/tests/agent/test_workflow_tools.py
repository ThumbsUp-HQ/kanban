# Copyright 2026 Kanban Platform Contributors
# Apache-2.0 License. See LICENSE for details.
"""Feature unit tests for /mcp/agent workflow tools (KB-P4-06).

Covers:
  - begin_work: help, positive transition, plan comment, validation errors.
  - transition_ticket: help, positive transition, USE_COMPLETE_WORK guard, validation.
  - complete_work: help, positive completion, QA gate check, blocker guard, validation.
"""

from __future__ import annotations

from typing import TYPE_CHECKING, Any, cast
from unittest.mock import AsyncMock

import httpx
import pytest
import yaml

from kanban.issues.proof import hydrate_verification_proof
from mcp.errors import KbMcpError, McpErrorCode
from mcp.internal_client import KanbanApiClient
from mcp.lod import verify_short_or_full_etag
from mcp.scoping import (
    ConnectionScope,
    CredentialBoundary,
    ScopeMode,
    enforce_connection_scope_on_tool_call,
    enforce_credential_boundary_on_tool_call,
)
from mcp.settings import McpSettings
from mcp.surfaces.agent.begin_work import begin_work, pre_validate_begin_work
from mcp.surfaces.agent.complete_work import complete_work
from mcp.surfaces.agent.transition_ticket import transition_ticket

if TYPE_CHECKING:
    from mcp.tests.agent.conftest import AgentTestEnv

pytestmark = pytest.mark.committed_db


def _make_proof(ticket_key: str, verdict: str = "READY", grade: str = "A") -> dict[str, Any]:
    """Construct a valid VerificationProof dictionary for a ticket key."""
    return {
        "qa_dir": f"docs/qa/{ticket_key}/",
        "reality_checker": {
            "verdict": verdict,
            "grade": grade,
            "report_path": f"docs/qa/{ticket_key}/reality-checker-report.md",
        },
        "ci_run_url": "https://dash.hackedyour.info/runs/9876",
        "artifacts": [
            f"docs/qa/{ticket_key}/git-diff.patch",
            f"docs/qa/{ticket_key}/unit-test-results.txt",
        ],
    }


def _make_report(verdict: str = "READY", grade: str = "A") -> str:
    return f"""# Integration Agent Reality-Based Report

## Reality Check Validation
- Verified all deliverables against acceptance criteria.
- Complete audit of all source files and assets.

## Complete System Evidence
- System running smoothly with zero errors.
- Verification artifacts collected in docs/qa.

## Integration Testing Results
- All unit and integration test suites executed cleanly.
- Full regression suite passing.

## Comprehensive Issue Assessment
- Root cause identified and systematically resolved.
- Security and performance invariants verified.

## Realistic Quality Certification
- Verdict: {verdict}
- Grade: {grade}

## Deployment Readiness Assessment
- Ready for immediate production deployment.
- No rollback concerns or migration locks.
"""


async def _call_tool(
    env: AgentTestEnv,
    tool_name: str,
    arguments: dict[str, Any],
    *,
    subject_token: str | None = None,
    session_id: str | None = None,
) -> dict[str, Any]:
    """Invoke tool via JSON-RPC 2.0 tools/call."""
    active_session_id = session_id
    if active_session_id is None:
        init_resp = await env.mcp_client.post(
            "/mcp/agent",
            json={
                "jsonrpc": "2.0",
                "id": 999,
                "method": "initialize",
                "params": {
                    "protocolVersion": "2025-06-18",
                    "capabilities": {},
                    "clientInfo": {"name": "test-agent", "version": "1.0"},
                },
            },
            headers={"X-KB-Subject-Token": subject_token} if subject_token else {},
        )
        assert init_resp.status_code == 200
        active_session_id = init_resp.headers["mcp-session-id"]

    headers: dict[str, str] = {"mcp-session-id": active_session_id}
    if subject_token is not None:
        headers["X-KB-Subject-Token"] = subject_token

    req_payload = {
        "jsonrpc": "2.0",
        "id": 1,
        "method": "tools/call",
        "params": {
            "name": tool_name,
            "arguments": arguments,
        },
    }
    resp = await env.mcp_client.post("/mcp/agent", json=req_payload, headers=headers)
    assert resp.status_code == 200
    data = resp.json()
    assert data["jsonrpc"] == "2.0"
    assert data["id"] == 1
    return cast("dict[str, Any]", data["result"])


async def test_begin_work_help(agent_test_env: AgentTestEnv) -> None:
    """begin_work('help') returns tool help documentation."""
    env = agent_test_env
    res = await _call_tool(env, "begin_work", {"identifier": "help", "plan_markdown": "none"})
    assert res["isError"] is False
    text = res["content"][0]["text"]
    assert "begin_work" in text


async def test_begin_work_validation_errors(agent_test_env: AgentTestEnv) -> None:
    """begin_work allows omitted/empty plan (preserving workpad) and enforces size bounds."""
    env = agent_test_env

    # Omitted plan succeeds (zero-ceremony)
    res1 = await _call_tool(
        env,
        "begin_work",
        {"identifier": "KAN-142"},
        subject_token=env.token_adam,
    )
    assert res1["isError"] is False

    # Oversized plan (> 65536 bytes) rejected
    res3 = await _call_tool(
        env,
        "begin_work",
        {"identifier": "KAN-142", "plan": "x" * 65537},
        subject_token=env.token_adam,
    )
    assert res3["isError"] is True


async def test_begin_work_positive_execution(agent_test_env: AgentTestEnv) -> None:
    """begin_work moves issue to started state and returns slim {key, state, assignees?, etag}."""
    env = agent_test_env
    res = await _call_tool(
        env,
        "begin_work",
        {"identifier": "KAN-150", "plan": "### Implementation Plan\n1. Run tests"},
        subject_token=env.token_adam,
    )
    assert res["isError"] is False
    parsed = yaml.safe_load(res["content"][0]["text"])
    assert parsed["key"] == "KAN-150"
    assert parsed["state"] == "In Progress"
    assert "@adam" in parsed["assignees"]
    assert "etag" in parsed
    assert "status" not in parsed
    assert "comment" not in parsed


async def test_transition_ticket_help_and_guards(agent_test_env: AgentTestEnv) -> None:
    """transition_ticket provides help and routes completed states through the gate."""
    env = agent_test_env

    # Help
    h_res = await _call_tool(env, "transition_ticket", {"identifier": "help", "to_state": "Todo"})
    assert h_res["isError"] is False
    assert "transition_ticket" in h_res["content"][0]["text"]

    # KAN-537 / SEC-SNDBX-001: transition to Done routes through the server-side complete_work
    # gate and fails closed when verification_proof is omitted without an agent_interceptor
    guard_res = await _call_tool(
        env,
        "transition_ticket",
        {"identifier": "KAN-142", "to_state": "Done"},
        subject_token=env.token_adam,
    )
    assert guard_res["isError"] is True
    assert "QA_VERDICT_NOT_READY" in guard_res["content"][0]["text"]


async def test_transition_ticket_positive_execution(agent_test_env: AgentTestEnv) -> None:
    """transition_ticket successfully transitions to another non-completed state."""
    env = agent_test_env
    res = await _call_tool(
        env,
        "transition_ticket",
        {
            "identifier": "KAN-142",
            "to_state": "Todo",
            "comment_markdown": "Moving back to Todo for refinement",
        },
        subject_token=env.token_adam,
    )
    assert res["isError"] is False
    parsed = yaml.safe_load(res["content"][0]["text"])
    assert parsed == {"key": "KAN-142", "state": "Todo"}


async def test_transition_ticket_dict_from_state_extraction() -> None:
    """transition_ticket extracts target state cleanly into slim {key, state} receipt."""
    mock_client = AsyncMock()
    mock_client.request.return_value = {
        "key": "KAN-142",
        "from_state": {
            "id": "01932e6a-7a54-7221-a3f1-e7a9b0c1d2e3",
            "name": "In Progress",
            "group": "started",
        },
        "state": {"name": "Todo"},
        "target_state": "Todo",
    }
    res = await transition_ticket(
        {"identifier": "KAN-142", "to_state": "Todo"},
        client=mock_client,
    )
    assert res == {"key": "KAN-142", "state": "Todo"}


async def test_transition_ticket_unknown_state_hints(agent_test_env: AgentTestEnv) -> None:
    """transition_ticket with unknown to_state returns INVALID_TRANSITION listing valid states."""
    env = agent_test_env
    res = await _call_tool(
        env,
        "transition_ticket",
        {
            "identifier": "KAN-142",
            "to_state": "FlyingToMars",
        },
        subject_token=env.token_adam,
    )
    assert res["isError"] is True
    err_text = res["content"][0]["text"]
    assert "INVALID_TRANSITION" in err_text
    assert "FlyingToMars" in err_text
    assert "Backlog" in err_text or "Todo" in err_text or "In Progress" in err_text


async def test_complete_work_help_and_validations(agent_test_env: AgentTestEnv) -> None:
    """complete_work validates proof paths, traversal, and verdict."""
    env = agent_test_env

    # Help
    h_res = await _call_tool(
        env,
        "complete_work",
        {"identifier": "help", "summary_markdown": "Done", "verification_proof": {}},
    )
    assert h_res["isError"] is False

    # Path traversal rejection (..)
    bad_proof = _make_proof("KAN-142")
    bad_proof["artifacts"].append("docs/qa/KAN-142/../../evil.sh")
    res1 = await _call_tool(
        env,
        "complete_work",
        {"identifier": "KAN-142", "summary_markdown": "Summary", "verification_proof": bad_proof},
        subject_token=env.token_adam,
    )
    assert res1["isError"] is True
    err_text = res1["content"][0]["text"]
    assert "traversal" in err_text.lower() or "VALIDATION_FAILED" in err_text

    # Key mismatch rejection
    mismatch_proof = _make_proof("KAN-999")
    res2 = await _call_tool(
        env,
        "complete_work",
        {
            "identifier": "KAN-142",
            "summary_markdown": "Summary",
            "verification_proof": mismatch_proof,
        },
        subject_token=env.token_adam,
    )
    assert res2["isError"] is True


async def test_complete_work_positive_execution(agent_test_env: AgentTestEnv) -> None:
    """complete_work marks ticket Done and posts verification proof table."""
    env = agent_test_env
    proof = _make_proof("KAN-150")
    res = await _call_tool(
        env,
        "complete_work",
        {
            "identifier": "KAN-150",
            "summary_markdown": _make_report(),
            "verification_proof": proof,
        },
        subject_token=env.token_adam,
    )
    assert res["isError"] is False
    parsed = yaml.safe_load(res["content"][0]["text"])
    assert parsed == {"key": "KAN-150", "state": "Done"}


@pytest.mark.asyncio
async def test_kan881_zero_ceremony_begin_work_batch_and_scoping(
    agent_test_env: AgentTestEnv,
) -> None:
    """Case 1 & 2: Omitting plan preserves existing workpad; batch begin_work + scoping guard."""
    env = agent_test_env

    # Seed existing workpad on KAN-142 via inline update_ticket(workpad=...)
    r_pad = await _call_tool(
        env,
        "update_ticket",
        {"identifier": "KAN-142", "workpad": "Preserved workpad instructions"},
        subject_token=env.token_adam,
    )
    assert r_pad["isError"] is False

    # Call begin_work with NO plan -> preserves existing workpad untouched
    r_bw = await _call_tool(
        env,
        "begin_work",
        {"identifier": "KAN-142"},
        subject_token=env.token_adam,
    )
    assert r_bw["isError"] is False
    parsed_bw = yaml.safe_load(r_bw["content"][0]["text"])
    assert parsed_bw["key"] == "KAN-142"
    assert parsed_bw["state"] == "In Progress"
    assert "etag" in parsed_bw

    r_read = await _call_tool(
        env,
        "read_ticket",
        {"identifier": "KAN-142", "lod": "full"},
        subject_token=env.token_adam,
    )
    read_parsed = yaml.safe_load(r_read["content"][0]["text"])
    assert read_parsed.get("workpad") == "Preserved workpad instructions"

    # Batch begin_work over multiple keys
    r_batch = await _call_tool(
        env,
        "begin_work",
        {"identifier": ["KAN-142", "KAN-150"]},
        subject_token=env.token_adam,
    )
    assert r_batch["isError"] is False
    parsed_batch = yaml.safe_load(r_batch["content"][0]["text"])
    assert parsed_batch["started"] == ["KAN-142", "KAN-150"]
    assert parsed_batch["state"] == "In Progress"

    # Scoping & CredentialBoundary guard: foreign key inside identifier / identifiers blocked
    scope = ConnectionScope(mode=ScopeMode.PROJECT, workspace_slug="kanban", project_key="KAN")
    with pytest.raises(KbMcpError) as exc_sc:
        enforce_connection_scope_on_tool_call(
            "complete_work",
            {"identifiers": ["KAN-1", "OTHER-2"]},
            scope,
        )
    assert exc_sc.value.code == McpErrorCode.CONNECTION_SCOPE_VIOLATION

    boundary = CredentialBoundary(
        scope_tier="project",
        surface="agent",
        project_key_allowlist=frozenset({"KAN"}),
    )
    for bad_batch in ({"identifier": ["KAN-1", "OTHER-2"]}, {"identifiers": ["KAN-1", "OTHER-2"]}):
        with pytest.raises(KbMcpError) as exc_kb:
            enforce_credential_boundary_on_tool_call("begin_work", bad_batch, boundary)
        assert exc_kb.value.code == McpErrorCode.KEY_SCOPE_VIOLATION
    enforce_credential_boundary_on_tool_call(
        "begin_work", {"identifier": ["KAN-1", "KAN-2"]}, boundary
    )


@pytest.mark.asyncio
async def test_kan881_complete_work_45s_pending_gate_and_hydrated_proofs() -> None:
    """Case 2 & 3: 45s pending_gate receipt, hydrated proofs, and traversal rejections."""
    seen_queries: list[str] = []
    seen_bodies: list[dict[str, Any]] = []

    def handler(request: httpx.Request) -> httpx.Response:
        if request.url.path == "/api/v1/auth/session":
            return httpx.Response(200, json={"csrf_token": "csrf"})
        seen_queries.append(request.url.query.decode())
        body = yaml.safe_load(request.content.decode()) if request.content else {}
        seen_bodies.append(body)
        if "HOLD-1" in request.url.path:
            return httpx.Response(
                202,
                json={"key": "HOLD-1", "execution_id": "exec-45", "active_agent": "rc"},
            )
        if "FAIL-1" in request.url.path:
            return httpx.Response(
                200,
                json={
                    "key": "FAIL-1",
                    "state": "In Review",
                    "gate": {
                        "passed": False,
                        "verdict": "NEEDS_WORK",
                        "grade": "C",
                        "comment": "Missing tests",
                        "findings": ["Add negative test"],
                        "execution_id": "exec-99",
                    },
                },
            )
        return httpx.Response(
            200,
            json={
                "key": "KAN-150",
                "state": "Done",
                "gate": {"passed": True, "verdict": "READY", "grade": "A"},
            },
        )

    client = KanbanApiClient(settings=McpSettings(), transport=httpx.MockTransport(handler))

    # 1. Hydrated short proof + H2 summary allowed without client-side policing
    pass_res = await complete_work(
        {
            "identifier": "KAN-150",
            "summary": "## Integration Testing Results\nAll tests passed cleanly.",
            "verification_proof": {
                "ci_run_url": "https://dash.hackedyour.info/runs/881",
                "artifacts": ["unit-test-results.txt"],
                "reality_checker": {"verdict": "READY", "grade": "A"},
            },
        },
        client=client,
    )
    assert pass_res == {"key": "KAN-150", "state": "Done", "verdict": "READY", "grade": "A"}
    assert seen_queries[0] == "wait=true&wait_timeout_ms=45000"
    sent_proof = seen_bodies[0]["verification_proof"]
    assert sent_proof["qa_dir"] == "docs/qa/KAN-150/"
    assert sent_proof["artifacts"] == ["docs/qa/KAN-150/unit-test-results.txt"]
    assert (
        sent_proof["reality_checker"]["report_path"] == "docs/qa/KAN-150/reality-checker-report.md"
    )

    # 2. >45s hold -> slim pending_gate receipt
    hold_res = await complete_work({"identifier": "HOLD-1"}, client=client)
    assert hold_res == {"key": "HOLD-1", "status": "pending_gate", "execution_id": "exec-45"}

    # 3. Gate rejection -> full verdict/grade/comment/findings receipt
    rej_res = await complete_work({"identifier": "FAIL-1"}, client=client)
    assert rej_res == {
        "key": "FAIL-1",
        "state": "In Review",
        "verdict": "NEEDS_WORK",
        "grade": "C",
        "comment": "Missing tests",
        "findings": ["Add negative test"],
    }

    # 4. Negative traversal / percent-encoding / foreign key proof rejections
    for bad_art in (
        "",
        "../secret.txt",
        "%2e%2e/secret.txt",
        "sub\\%2e%2e/secret.txt",
        "/etc/passwd",
        "sub//file.txt",
        "C:file.txt",
        "bad\x01file.txt",
        "docs/qa/FOREIGN-1/file.txt",
    ):
        with pytest.raises(KbMcpError) as exc_bad:
            await complete_work(
                {
                    "identifier": "KAN-150",
                    "verification_proof": {
                        "ci_run_url": "https://dash.hackedyour.info/runs/1",
                        "artifacts": [bad_art],
                    },
                },
                client=client,
            )
        assert exc_bad.value.code == McpErrorCode.VALIDATION_FAILED

    with pytest.raises(ValueError, match="lone surrogate"):
        hydrate_verification_proof(
            {"ci_run_url": "https://x", "artifacts": ["bad-\ud800.txt"]},
            "KAN-150",
        )
    await client.aclose()


@pytest.mark.asyncio
async def test_kan881_begin_work_and_proof_edge_branches() -> None:
    """Cover batch begin_work cycle/error isolation, verify_short_or_full_etag, and proof edges."""
    # 1. pre_validate_begin_work idempotency on ForwardedArgsDict
    fwd = pre_validate_begin_work({"identifier": "KAN-1", "ttl_seconds": 120})
    assert pre_validate_begin_work(fwd) is fwd

    # 2. Batch begin_work with cycle + isolated KbMcpError and generic Exception
    def _batch_handler(request: httpx.Request) -> httpx.Response:
        if request.url.path == "/api/v1/auth/session":
            return httpx.Response(200, json={"csrf_token": "csrf"})
        if "KAN-1/" in request.url.path:
            return httpx.Response(
                200,
                json={"key": "KAN-1", "state": "In Progress", "cycle": {"name": "Sprint 4"}},
            )
        if "KAN-2/" in request.url.path:
            return httpx.Response(404, json={"code": "NOT_FOUND", "detail": "missing"})
        msg = "boom"
        raise RuntimeError(msg)

    client = KanbanApiClient(settings=McpSettings(), transport=httpx.MockTransport(_batch_handler))
    res_batch = await begin_work(
        {"identifier": ["KAN-1", "KAN-2", "KAN-3"]},
        client=client,
    )
    assert res_batch["started"] == ["KAN-1"]
    assert res_batch["cycle"] == "Sprint 4"
    assert len(res_batch["failed"]) == 2
    assert res_batch["failed"][1]["code"] == "INTERNAL"
    await client.aclose()

    # 3. verify_short_or_full_etag edge branches (weak W/ caller ETag rejected)
    assert verify_short_or_full_etag("", "a" * 64) is False
    assert verify_short_or_full_etag("badhex", "a" * 64) is False
    assert verify_short_or_full_etag('W/"' + "a" * 12 + '"', 'W/"' + "a" * 64 + '"') is False
    assert verify_short_or_full_etag('"' + "a" * 12 + '"', 'W/"' + "a" * 64 + '"') is True
    assert verify_short_or_full_etag("a" * 20, "a" * 12) is False

    # 4. hydrate_verification_proof TypeError / ValueError guards
    with pytest.raises(TypeError, match="dictionary"):
        hydrate_verification_proof(["not-a-dict"], "KAN-1")
    with pytest.raises(ValueError, match="canonical_ticket_key"):
        hydrate_verification_proof({"ci_run_url": "https://x", "artifacts": []}, "  ")
    with pytest.raises(TypeError, match="string"):
        hydrate_verification_proof({"ci_run_url": "https://x", "artifacts": [123]}, "KAN-1")
