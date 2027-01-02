# Copyright 2026 Kanban Platform Contributors
# Apache-2.0 License. See LICENSE for details.
# ruff: noqa: D102, SLF001
"""Unit tests for KAN-983 MCP rework breaker error mapping and warning propagation."""

from __future__ import annotations

import json

import httpx
import pytest

from mcp.errors import KbMcpError, McpErrorCode
from mcp.internal_client import KanbanApiClient
from mcp.surfaces.agent.complete_work import _format_complete_response
from mcp.surfaces.agent.transition_ticket import _format_transition_response


class TestMcpReworkMappingAndFormatting:
    """Tests for MCP error code mapping and rework warning propagation."""

    def test_resolve_error_code_rework_loop_limit(self) -> None:
        assert (
            KanbanApiClient._resolve_error_code(409, "", "REWORK_LOOP_LIMIT_EXCEEDED")
            == McpErrorCode.REWORK_LOOP_LIMIT_EXCEEDED
        )
        assert (
            KanbanApiClient._resolve_error_code(
                409, "https://kanban.local/errors/rework-loop-limit-exceeded", ""
            )
            == McpErrorCode.REWORK_LOOP_LIMIT_EXCEEDED
        )

    @pytest.mark.asyncio
    async def test_client_request_maps_http_409_rework_loop_limit(self) -> None:
        def handler(_request: httpx.Request) -> httpx.Response:
            return httpx.Response(
                409,
                headers={"content-type": "application/problem+json"},
                content=json.dumps(
                    {
                        "type": "https://kanban.local/errors/rework-loop-limit-exceeded",
                        "title": "Rework Loop Limit Exceeded",
                        "status": 409,
                        "code": "REWORK_LOOP_LIMIT_EXCEEDED",
                        "detail": (
                            "Agent-initiated transitions are blocked because the rework loop "
                            "limit has been exceeded on this issue."
                        ),
                    }
                ),
            )

        settings = type(
            "_Settings",
            (),
            {
                "mode": "cli_remote",
                "kanban_api_base_url": "http://127.0.0.1:8000",
                "internal_hmac_secret": None,
            },
        )()
        client = KanbanApiClient(
            settings=settings,
            transport=httpx.MockTransport(handler),
            api_token="mock-bearer-fixture",  # noqa: S106
        )
        try:
            with pytest.raises(KbMcpError) as exc_info:
                await client.request("POST", "/api/v1/issues/KAN-1/transitions")
            assert exc_info.value.code == McpErrorCode.REWORK_LOOP_LIMIT_EXCEEDED
        finally:
            await client.aclose()

    def test_mcp_rejected_responses_include_rework_fields(self) -> None:
        warning = (
            "This ticket will become locked, requiring human intervention, in 1 more failed attempt"
        )
        gate = {
            "passed": False,
            "verdict": "reject",
            "grade": "F",
            "comment": "Fix tests",
            "findings": ["a.py"],
            "rework_warning": warning,
            "rework_rejection_streak": 2,
            "rework_max_attempts": 3,
            "rework_remaining_attempts": 1,
        }
        cw = _format_complete_response(
            {"key": "KAN-1", "state": "In Progress", "gate": gate}, "KAN-1"
        )
        assert cw["rework_warning"] == warning
        assert cw["rework_remaining_attempts"] == 1
        assert cw["rework_rejection_streak"] == 2
        assert cw["rework_max_attempts"] == 3

        tr = _format_transition_response(
            {"key": "KAN-1", "state": "In Progress", "gate": gate}, "KAN-1", "Done"
        )
        assert tr["rework_warning"] == warning
        assert tr["rework_remaining_attempts"] == 1
