# Copyright 2026 Kanban Platform Contributors
# Apache-2.0 License. See LICENSE for details.
"""Recursion guard middleware enforcing X-Kanban-Script-Depth limits (KB-P5-14, S13.3)."""

from __future__ import annotations

import json
import posixpath
import re
from typing import TYPE_CHECKING, Final

from starlette.requests import Request  # noqa: TC002  # Evaluated at runtime by FastAPI
from starlette.responses import Response

from kanban.api.problems import ProblemException

if TYPE_CHECKING:
    from collections.abc import Sequence

    from starlette.types import ASGIApp, Receive, Scope, Send

__all__ = [
    "ScriptDepthGuardMiddleware",
    "evaluate_script_depth_headers",
    "require_zero_script_depth",
]

_BLOCKED_PATH_PATTERNS: Final[tuple[re.Pattern[str], ...]] = (
    re.compile(r"^/api/v1/issues/[^/]+/custom-fields/[^/]+/execute(?:/.*)?$"),
    re.compile(r"^/api/v1/issues/[^/]+/transitions(?:/.*)?$"),
    re.compile(r"^/api/v1/issues/[^/]+/(?:transition|begin-work|complete-work)(?:/.*)?$"),
    re.compile(r"^/api/v1/projects/[^/]+/custom-fields/test-execute(?:/.*)?$"),
    re.compile(r"^/api/v1/projects/[^/]+/workflow-hooks/dry-run(?:/.*)?$"),
    re.compile(r"^/mcp(?:/.*)?$"),
)


def _normalize_request_path(raw_path: str) -> str:
    """Normalize ASGI scope path via posixpath.normpath, collapsing leading slashes."""
    collapsed = re.sub(r"/+", "/", raw_path or "/")
    norm = posixpath.normpath(collapsed)
    if not norm.startswith("/"):
        return "/" + norm
    return norm


def evaluate_script_depth_headers(
    raw_headers: Sequence[tuple[bytes, bytes]],
) -> tuple[bool, int, str | None]:
    """Evaluate all X-Kanban-Script-Depth headers fail-closed.

    Rejects duplicate headers, non-ASCII/non-digit values, and any depth >= 1.
    Returns (is_blocked, depth_int, detail_label).
    """
    decoded_values: list[str] = []
    for k, v in raw_headers:
        if k.lower() == b"x-kanban-script-depth":
            try:
                decoded_values.append(v.decode("ascii").strip())
            except UnicodeDecodeError:
                decoded_values.append("invalid")

    if not decoded_values:
        return False, 0, None

    if len(decoded_values) > 1:
        parsed_ints = [
            int(val) if (val.isascii() and val.isdigit()) else 1 for val in decoded_values
        ]
        return True, max(1, *parsed_ints), "duplicate headers"

    depth_val = decoded_values[0]
    if not (depth_val.isascii() and depth_val.isdigit()):
        return True, 1, depth_val

    depth_int = int(depth_val)
    return depth_int >= 1, depth_int, depth_val


async def require_zero_script_depth(request: Request) -> None:
    """FastAPI defense-in-depth dependency rejecting nested script execution (>= 1)."""
    raw_headers = request.headers.raw
    is_blocked, _, depth_label = evaluate_script_depth_headers(raw_headers)
    state_depth = getattr(request.state, "script_depth", 0)
    if (
        not is_blocked
        and isinstance(state_depth, int)
        and not isinstance(state_depth, bool)
        and state_depth >= 1
    ):
        is_blocked = True
        depth_label = str(state_depth)

    if is_blocked:
        raise ProblemException(
            code="SCRIPT_RECURSION_BLOCKED",
            status=409,
            title="Script Recursion Blocked",
            detail=(
                f"Nested script execution or MCP access blocked at script depth '{depth_label}'"
            ),
        )


class ScriptDepthGuardMiddleware:
    """Pure ASGI middleware enforcing X-Kanban-Script-Depth recursion limits.

    Any inbound request bearing duplicate X-Kanban-Script-Depth headers, a
    non-digit value, or integer >= 1 attempting to execute scripts, trigger
    transitions (including composite transition/begin-work/complete-work), or
    access MCP surfaces is rejected immediately with HTTP 409 SCRIPT_RECURSION_BLOCKED.
    """

    def __init__(self, app: ASGIApp) -> None:
        """Initialize the script depth guard middleware wrapping the ASGI app."""
        self.app = app

    async def __call__(self, scope: Scope, receive: Receive, send: Send) -> None:
        """Process incoming ASGI request, enforcing script depth policy."""
        if scope["type"] != "http":
            await self.app(scope, receive, send)
            return

        raw_headers = scope.get("headers", [])
        is_blocked, depth_int, depth_label = evaluate_script_depth_headers(raw_headers)

        if "state" not in scope:
            scope["state"] = {}

        scope["state"]["script_depth"] = depth_int

        if is_blocked:
            norm_path = _normalize_request_path(scope.get("path", ""))
            for pattern in _BLOCKED_PATH_PATTERNS:
                if pattern.match(norm_path):
                    problem_payload = {
                        "type": "urn:kanban:problem:SCRIPT_RECURSION_BLOCKED",
                        "title": "Script Recursion Blocked",
                        "status": 409,
                        "code": "SCRIPT_RECURSION_BLOCKED",
                        "detail": (
                            f"Nested script execution or MCP access blocked at script depth "
                            f"'{depth_label}'"
                        ),
                    }
                    body = json.dumps(problem_payload).encode("utf-8")
                    resp = Response(
                        content=body,
                        status_code=409,
                        media_type="application/problem+json",
                    )
                    await resp(scope, receive, send)
                    return

        await self.app(scope, receive, send)
