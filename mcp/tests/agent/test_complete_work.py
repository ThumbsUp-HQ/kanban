# Copyright 2026 Kanban Platform Contributors
# Apache-2.0 License. See LICENSE for details.
"""Unit tests for /mcp/agent complete_work standalone gate proof decoupling (KAN-616)."""

from __future__ import annotations

from typing import Any
from unittest.mock import AsyncMock, MagicMock

import jsonschema
import pytest

from mcp.errors import KbMcpError, McpErrorCode
from mcp.surfaces.agent.complete_work import COMPLETE_WORK_SCHEMA, complete_work
from mcp.surfaces.agent.proof import VERIFICATION_PROOF_SCHEMA


def _canonical_rc_report() -> str:
    return """# Integration Agent Reality-Based Report

## Reality Check Validation
- Verified all deliverables.

## Complete System Evidence
- Logs and artifacts verified.

## Integration Testing Results
- All suites passed.

## Comprehensive Issue Assessment
- Security invariants preserved.

## Realistic Quality Certification
- Verdict: READY
- Grade: A

## Deployment Readiness Assessment
- READY for deployment.
"""


def test_mcp_verification_proof_schema_makes_reality_checker_optional() -> None:
    """KAN-616 / KAN-881: slim proof schema omits reality_checker from required fields."""
    assert VERIFICATION_PROOF_SCHEMA["required"] == ["ci_run_url", "artifacts"]
    assert VERIFICATION_PROOF_SCHEMA["additionalProperties"] is False
    assert "reality_checker" in VERIFICATION_PROOF_SCHEMA["properties"]
    assert VERIFICATION_PROOF_SCHEMA["properties"]["reality_checker"]["type"] == [
        "object",
        "null",
    ]
    assert COMPLETE_WORK_SCHEMA["properties"]["verification_proof"] == VERIFICATION_PROOF_SCHEMA


async def test_mcp_complete_work_standalone_omitted_reality_checker_pending_gate() -> None:
    """KAN-616: /mcp/agent complete_work accepts omitted rc and returns pending_gate."""
    mock_client = AsyncMock()
    mock_client.request = AsyncMock(
        return_value={
            "status": "pending_agent_gate",
            "key": "KAN-616",
            "execution_id": "0196ed40-7b2a-7000-8000-112233445566",
            "active_agent": "reality-checker",
            "from_state": {"name": "In Progress"},
            "to_state": {"name": "Done"},
        }
    )

    res = await complete_work(
        {
            "identifier": "KAN-616",
            "summary_markdown": "Implemented KAN-616 cleanly with all tests passing.",
            "verification_proof": {
                "qa_dir": "docs/qa/KAN-616/",
                "artifacts": ["docs/qa/KAN-616/unit-test-results.txt"],
                "ci_run_url": "https://dash.hackedyour.info/runs/616",
            },
        },
        client=mock_client,
    )
    assert res == {
        "key": "KAN-616",
        "status": "pending_gate",
        "execution_id": "0196ed40-7b2a-7000-8000-112233445566",
    }


async def test_mcp_complete_work_standalone_completed_without_gate_block() -> None:
    """KAN-616: _complete_single handles omitted reality_checker cleanly."""
    mock_client = AsyncMock()
    mock_client.request = AsyncMock(
        return_value={
            "key": "KAN-616",
            "state": "Done",
            "comment_ref": "KAN-616#c-abc12345",
        }
    )

    res = await complete_work(
        {
            "identifier": "KAN-616",
            "summary_markdown": "Implemented KAN-616 cleanly.",
            "verification_proof": {
                "qa_dir": "docs/qa/KAN-616/",
                "artifacts": ["docs/qa/KAN-616/unit-test-results.txt"],
                "ci_run_url": "https://dash.hackedyour.info/runs/616",
            },
        },
        client=mock_client,
    )
    assert res == {"key": "KAN-616", "state": "Done"}


async def test_mcp_complete_work_rejects_smuggled_reality_checker_report() -> None:
    """KAN-616: /mcp/agent complete_work rejects reality-checker-report.md when rc is omitted."""
    mock_client = AsyncMock()

    with pytest.raises(KbMcpError) as exc_info:
        await complete_work(
            {
                "identifier": "KAN-616",
                "summary_markdown": "Smuggle attempt.",
                "verification_proof": {
                    "qa_dir": "docs/qa/KAN-616/",
                    "artifacts": [
                        "docs/qa/KAN-616/unit-test-results.txt",
                        "docs/qa/KAN-616/reality-checker-report.md",
                    ],
                    "ci_run_url": "https://dash.hackedyour.info/runs/616",
                },
            },
            client=mock_client,
        )
    assert exc_info.value.code == McpErrorCode.VALIDATION_FAILED
    assert "cannot be included in artifacts" in exc_info.value.message
    mock_client.request.assert_not_awaited()


async def test_mcp_complete_work_dual_gate_backward_compatible() -> None:
    """KAN-616: /mcp/agent complete_work with populated reality_checker preserves READY verdict."""
    mock_client = AsyncMock()
    mock_client.request = AsyncMock(
        return_value={
            "key": "KAN-616",
            "state": "Done",
            "comment_ref": "KAN-616#c-dual0001",
        }
    )

    proof_payload: dict[str, Any] = {
        "qa_dir": "docs/qa/KAN-616/",
        "artifacts": [
            "docs/qa/KAN-616/unit-test-results.txt",
            "docs/qa/KAN-616/reality-checker-report.md",
        ],
        "reality_checker": {
            "verdict": "READY",
            "grade": "A",
            "report_path": "docs/qa/KAN-616/reality-checker-report.md",
        },
        "ci_run_url": "https://dash.hackedyour.info/runs/616",
    }

    res = await complete_work(
        {
            "identifier": "KAN-616",
            "summary_markdown": _canonical_rc_report(),
            "verification_proof": proof_payload,
        },
        client=mock_client,
    )
    assert res == {"key": "KAN-616", "state": "Done"}


async def test_mcp_complete_work_allows_failed_and_needs_work_substrings_and_null_rc() -> None:
    """KAN-616: normal summaries with FAILED/NEEDS_WORK and explicit reality_checker=None work."""
    mock_client = AsyncMock()
    mock_client.request = AsyncMock(
        return_value={
            "status": "pending_agent_gate",
            "key": "KAN-616",
            "execution_id": "0196ed40-7b2a-7000-8000-112233445566",
            "active_agent": "reality-checker",
            "from_state": {"name": "In Progress"},
            "to_state": {"name": "Done"},
        }
    )

    proof_with_null_rc: dict[str, Any] = {
        "artifacts": ["unit-test-results.txt"],
        "reality_checker": None,
        "ci_run_url": "https://dash.hackedyour.info/runs/616",
    }
    jsonschema.validate(instance=proof_with_null_rc, schema=VERIFICATION_PROOF_SCHEMA)

    res = await complete_work(
        {
            "identifier": "KAN-616",
            "summary": "Resolved VALIDATION_FAILED and NEEDS_WORK regressions; 47 passed.",
            "verification_proof": proof_with_null_rc,
        },
        client=mock_client,
    )
    assert res["status"] == "pending_gate"
    assert res["key"] == "KAN-616"


@pytest.mark.asyncio
async def test_complete_work_rejected_includes_rework_warning() -> None:
    """Ensure rejected complete_work receipts preserve rework breaker warning metadata."""
    client = MagicMock()
    client.request = AsyncMock(
        return_value={
            "key": "KAN-983",
            "state": {"name": "In Progress"},
            "gate": {
                "passed": False,
                "verdict": "reject",
                "grade": "F",
                "comment": "Needs more proof",
                "findings": [],
                "rework_warning": (
                    "This ticket will become locked, requiring human intervention, "
                    "in 1 more failed attempt"
                ),
                "rework_rejection_streak": 2,
                "rework_max_attempts": 3,
                "rework_remaining_attempts": 1,
            },
        }
    )
    res = await complete_work({"identifier": "KAN-983", "summary": "Done"}, client=client)
    assert res["key"] == "KAN-983"
    assert res["rework_remaining_attempts"] == 1
    assert res["rework_rejection_streak"] == 2
    assert res["rework_max_attempts"] == 3
    assert "1 more failed attempt" in res["rework_warning"]
