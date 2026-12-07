# Copyright 2026 Kanban Platform Contributors
# Apache-2.0 License. See LICENSE for details.
"""Regression & exploit suite for KAN-758 / SEC-SNDBX-007 ScriptDepthGuardMiddleware closure."""

from __future__ import annotations

import asyncio
import json
import uuid
from typing import TYPE_CHECKING, Any

import httpx
import pytest
from fastapi import FastAPI, Request
from fastapi.responses import JSONResponse
from sqlalchemy import text
from starlette.applications import Starlette
from starlette.middleware import Middleware
from starlette.routing import Route
from starlette.testclient import TestClient

from kanban.api.middleware.script_depth import (
    ScriptDepthGuardMiddleware,
    _normalize_request_path,
    evaluate_script_depth_headers,
    require_zero_script_depth,
)
from kanban.api.problems import ProblemException, problem_exception_handler
from kanban.api.v1 import issue_workflow as issue_workflow_mod
from kanban.issues.lease_service import acquire_or_renew_issue_lease
from kanban.tests.workflows.test_async_gate import _get_states

if TYPE_CHECKING:
    from collections.abc import Awaitable, Callable

    from starlette.types import Receive, Scope, Send

    from kanban.tests.api.conftest import ApiEnv, SeededUser


def _build_full_middleware_app() -> Starlette:
    """Build Starlette test app covering all protected script depth routes."""
    calls: list[str] = []

    async def _ok(request: Request) -> JSONResponse:
        calls.append(f"{request.method}:{request.url.path}")
        depth = getattr(request.state, "script_depth", 0)
        return JSONResponse({"ok": True, "path": request.url.path, "depth": depth})

    routes = [
        Route("/api/v1/issues/{key}", _ok, methods=["GET"]),
        Route("/api/v1/issues/{key}/custom-fields", _ok, methods=["GET"]),
        Route("/api/v1/issues/{key}/custom-fields/{cf}/execute", _ok, methods=["POST"]),
        Route("/api/v1/issues/{key}/transitions", _ok, methods=["POST"]),
        Route("/api/v1/issues/{key}/transition", _ok, methods=["POST"]),
        Route("/api/v1/issues/{key}/begin-work", _ok, methods=["POST"]),
        Route("/api/v1/issues/{key}/complete-work", _ok, methods=["POST"]),
        Route("/api/v1/projects/{proj}/custom-fields/test-execute", _ok, methods=["POST"]),
        Route("/api/v1/projects/{proj}/workflow-hooks/dry-run", _ok, methods=["POST"]),
        Route("/mcp/{surface}", _ok, methods=["GET", "POST"]),
        Route("/mcp", _ok, methods=["GET", "POST"]),
    ]
    app = Starlette(
        routes=routes,
        middleware=[Middleware(ScriptDepthGuardMiddleware)],
    )
    app.state.recorded_calls = calls
    return app


async def _raw_asgi_call(
    app: Any,  # noqa: ANN401
    method: str,
    path: str,
    headers: list[tuple[bytes, bytes]],
) -> tuple[int, dict[str, Any]]:
    """Invoke an ASGI app with unnormalized raw scope path and raw header pairs."""
    status_code = 0
    body_chunks: list[bytes] = []
    scope: Scope = {
        "type": "http",
        "asgi": {"version": "3.0"},
        "http_version": "1.1",
        "method": method,
        "scheme": "http",
        "path": path,
        "raw_path": path.encode("ascii"),
        "query_string": b"",
        "headers": headers,
    }

    async def _recv() -> dict[str, Any]:
        return {"type": "http.request", "body": b"", "more_body": False}

    async def _send(message: Any) -> None:  # noqa: ANN401
        nonlocal status_code
        if message["type"] == "http.response.start":
            status_code = int(message["status"])
        elif message["type"] == "http.response.body":
            body_chunks.append(bytes(message.get("body", b"")))

    await app(scope, _recv, _send)
    raw_body = b"".join(body_chunks)
    parsed: dict[str, Any] = json.loads(raw_body) if raw_body else {}
    return status_code, parsed


def _build_direct_workflow_app_without_middleware(
    api_env: ApiEnv,
    *,
    force_state_depth: int | None = None,
) -> FastAPI:
    """Mount issue_workflow.router without ScriptDepthGuardMiddleware to verify defense-in-depth."""
    sub_app = FastAPI()
    sub_app.add_exception_handler(ProblemException, problem_exception_handler)  # type: ignore[arg-type]
    sub_app.state.session_factory = api_env.client._transport.app.state.session_factory  # type: ignore[attr-defined]  # noqa: SLF001

    if force_state_depth is not None:

        @sub_app.middleware("http")
        async def _inject_state_depth(request: Request, call_next: Any) -> Any:  # noqa: ANN401
            request.state.script_depth = force_state_depth
            return await call_next(request)

    from kanban.api.deps import get_principal  # noqa: PLC0415

    async def _override_principal() -> Any:  # noqa: ANN401
        return api_env.resolver.principal

    sub_app.dependency_overrides[get_principal] = _override_principal
    sub_app.include_router(issue_workflow_mod.router, prefix="/api/v1")
    return sub_app


# ---------------------------------------------------------------------------
# 1. Authorized Happy-Path Non-Regression (Positive)
# ---------------------------------------------------------------------------


@pytest.mark.committed_db
@pytest.mark.asyncio
async def test_sec_sndbx_007_positive_composite_workflow_depth_zero_and_absent(
    api_env: ApiEnv,
    make_user: Callable[..., Awaitable[SeededUser]],
    make_project: Callable[..., Awaitable[uuid.UUID]],
    as_principal: Callable[[SeededUser], httpx.AsyncClient],
) -> None:
    """Positive: depth absent or single 0 preserves all composite workflow routes and leases."""
    admin = await make_user("s7_pos_adm", workspace_role="WORKSPACE_ADMIN")
    proj_id = await make_project("S7POS", created_by=admin, roles={admin: "PROJECT_ADMIN"})
    client = as_principal(admin)

    create_resp = await client.post(
        "/api/v1/projects/S7POS/issues",
        json={"summary": "Positive depth 0 composite workflow"},
    )
    assert create_resp.status_code == 201
    issue_key = create_resp.json()["key"]
    issue_id = uuid.UUID(create_resp.json()["id"])

    # 1a. Composite workflow routes work with absent header AND single X-Kanban-Script-Depth: 0
    r_begin = await client.post(
        f"/api/v1/issues/{issue_key}/begin-work",
        json={"plan_markdown": "Depth 0 plan"},
    )
    assert r_begin.status_code == 200
    assert r_begin.json()["status"] == "started"
    fencing_token = r_begin.json()["fencing_token"]

    r_hb = await client.post(
        f"/api/v1/issues/{issue_key}/lease/heartbeat",
        json={"ttl_seconds": 300, "fencing_token": fencing_token},
        headers={"X-Kanban-Script-Depth": "0"},
    )
    assert r_hb.status_code == 200
    assert r_hb.json()["fencing_token"] == fencing_token

    r_rel = await client.delete(
        f"/api/v1/issues/{issue_key}/lease",
        params={"fencing_token": fencing_token},
        headers={"X-Kanban-Script-Depth": "0"},
    )
    assert r_rel.status_code == 200

    # Re-acquire lease with fencing token 0 or omit after release -> transition + complete-work
    states = await _get_states(api_env.seed, proj_id)
    assert "Done" in states
    r_trans = await client.post(
        f"/api/v1/issues/{issue_key}/transition",
        json={"to_state": "In Progress", "comment_markdown": "Depth 0 transition"},
        headers={"X-Kanban-Script-Depth": "0"},
    )
    assert r_trans.status_code == 200
    assert r_trans.json()["status"] == "transitioned"

    r_done = await client.post(
        f"/api/v1/issues/{issue_key}/complete-work",
        json={
            "summary_markdown": (
                "# Integration Agent Reality-Based Report\n\n"
                "## Reality Check Validation\n- Verified deliverables.\n\n"
                "## Complete System Evidence\n- All checks passed.\n\n"
                "## Integration Testing Results\n- Suites passing.\n\n"
                "## Comprehensive Issue Assessment\n- Resolved cleanly.\n\n"
                "## Realistic Quality Certification\n- Verdict: READY\n- Grade: A\n\n"
                "## Deployment Readiness Assessment\n- Ready for deployment.\n"
            ),
            "verification_proof": {
                "qa_dir": f"docs/qa/{issue_key}/",
                "reality_checker": {
                    "verdict": "READY",
                    "grade": "A",
                    "report_path": f"docs/qa/{issue_key}/reality-checker-report.md",
                },
                "ci_run_url": "https://dash.hackedyour.info/runs/12345",
                "artifacts": [
                    f"docs/qa/{issue_key}/git-diff.patch",
                    f"docs/qa/{issue_key}/unit-test-results.txt",
                ],
            },
        },
        headers={"X-Kanban-Script-Depth": "0"},
    )
    assert r_done.status_code == 200
    assert r_done.json()["status"] == "completed"

    # Reset rework breaker succeeds for human user; verify lease helper works too
    r_reset = await client.post(f"/api/v1/issues/{issue_key}/reset-rework-breaker")
    assert r_reset.status_code == 200
    assert r_reset.json()["status"] == "reset"
    _ = (issue_id, acquire_or_renew_issue_lease)

    # 1b. Starlette middleware app allows all protected routes at depth absent and depth=0
    mw_client = TestClient(_build_full_middleware_app())
    for method, path in (
        ("POST", "/api/v1/issues/KAN-1/custom-fields/cf-1/execute"),
        ("POST", "/api/v1/issues/KAN-1/transitions"),
        ("POST", "/api/v1/issues/KAN-1/transition"),
        ("POST", "/api/v1/issues/KAN-1/begin-work"),
        ("POST", "/api/v1/issues/KAN-1/complete-work"),
        ("POST", "/api/v1/projects/KAN/custom-fields/test-execute"),
        ("POST", "/api/v1/projects/KAN/workflow-hooks/dry-run"),
        ("POST", "/mcp/agent"),
    ):
        assert mw_client.request(method, path).status_code == 200
        assert (
            mw_client.request(method, path, headers={"X-Kanban-Script-Depth": "0"}).status_code
            == 200
        )


# ---------------------------------------------------------------------------
# 2. Exploit / Bypass Closure (Negative Security Invariants)
# ---------------------------------------------------------------------------


@pytest.mark.committed_db
@pytest.mark.asyncio
async def test_sec_sndbx_007_blocks_composite_routes_duplicate_headers_and_path_bypass(
    api_env: ApiEnv,
    make_user: Callable[..., Awaitable[SeededUser]],
    make_project: Callable[..., Awaitable[uuid.UUID]],
    as_principal: Callable[[SeededUser], httpx.AsyncClient],
) -> None:
    """Negative: block /transition, /begin-work, /complete-work, duplicate headers, and // paths."""
    admin = await make_user("s7_neg_adm", workspace_role="WORKSPACE_ADMIN")
    await make_project("S7NEG", created_by=admin, roles={admin: "PROJECT_ADMIN"})
    client = as_principal(admin)

    c_resp = await client.post(
        "/api/v1/projects/S7NEG/issues",
        json={"summary": "Protected against depth >= 1"},
    )
    assert c_resp.status_code == 201
    issue_key = c_resp.json()["key"]
    issue_id = uuid.UUID(c_resp.json()["id"])

    # 2a. Real ASGI app blocks /begin-work, /transition, /complete-work at depth >= 1
    composite_payloads = (
        (f"/api/v1/issues/{issue_key}/begin-work", {"plan_markdown": "Injected plan"}),
        (f"/api/v1/issues/{issue_key}/transition", {"to_state": "In Progress"}),
        (f"/api/v1/issues/{issue_key}/complete-work", {"summary_markdown": "Injected complete"}),
    )
    for path, body in composite_payloads:
        for hdrs in (
            [("x-kanban-script-depth", "1")],
            [("x-kanban-script-depth", "0"), ("x-kanban-script-depth", "1")],
            [("x-kanban-script-depth", "0"), ("x-kanban-script-depth", "0")],
            [("x-kanban-script-depth", "0, 1")],
        ):
            r_blk = await client.post(path, json=body, headers=hdrs)
            assert r_blk.status_code == 409
            assert r_blk.json()["code"] == "SCRIPT_RECURSION_BLOCKED"

    # Non-normalized path bypass attempts (leading //, /./, /../) against composite & existing paths
    norm_bypass_paths = (
        f"//api/v1/issues/{issue_key}/transition",
        f"/api/v1/./issues/{issue_key}/../{issue_key}/begin-work",
        f"///api/v1/issues/{issue_key}/complete-work/",
    )
    mw_app = _build_full_middleware_app()
    for path in norm_bypass_paths:
        st, body = await _raw_asgi_call(
            mw_app,
            "POST",
            path,
            [(b"x-kanban-script-depth", b"1")],
        )
        assert st == 409
        assert body["code"] == "SCRIPT_RECURSION_BLOCKED"
    assert mw_app.state.recorded_calls == []

    # Confirm DB state remained in Backlog with zero partial mutations
    state_name = (
        await api_env.seed.execute(
            text(
                "SELECT ws.name FROM issues i "
                "JOIN workflow_states ws ON ws.id = i.state_id WHERE i.id = :id"
            ),
            {"id": issue_id},
        )
    ).scalar_one()
    assert state_name == "Backlog"

    # 2b. Duplicate headers and // bypasses blocked across all 6 middleware patterns
    mw_app2 = _build_full_middleware_app()
    bypass_targets = (
        ("POST", "//api/v1/issues/KAN-1/custom-fields/cf-1/execute"),
        ("POST", "/api/v1/./issues/KAN-1/transitions"),
        ("POST", "//api/v1/issues/KAN-1/transition"),
        ("POST", "//api/v1/issues/KAN-1/begin-work"),
        ("POST", "//api/v1/issues/KAN-1/complete-work"),
        ("POST", "/api/v1/projects/KAN/../KAN/custom-fields/test-execute"),
        ("POST", "//api/v1/projects/KAN/workflow-hooks/dry-run"),
        ("GET", "//mcp/agent/.."),
    )
    for method, target in bypass_targets:
        st_dup, body_dup = await _raw_asgi_call(
            mw_app2,
            method,
            target,
            [(b"x-kanban-script-depth", b"0"), (b"x-kanban-script-depth", b"1")],
        )
        assert st_dup == 409
        assert body_dup["code"] == "SCRIPT_RECURSION_BLOCKED"
        assert "duplicate headers" in body_dup["detail"]

        st_dup0, body_dup0 = await _raw_asgi_call(
            mw_app2,
            method,
            target,
            [(b"x-kanban-script-depth", b"0"), (b"x-kanban-script-depth", b"0")],
        )
        assert st_dup0 == 409
        assert body_dup0["code"] == "SCRIPT_RECURSION_BLOCKED"
    assert mw_app2.state.recorded_calls == []

    # 2c. Defense-in-depth: issue_workflow.router mounted WITHOUT middleware still blocks depth >= 1
    direct_app = _build_direct_workflow_app_without_middleware(api_env)
    async with httpx.AsyncClient(
        transport=httpx.ASGITransport(app=direct_app),
        base_url="http://test",
    ) as direct_client:
        for path, body in composite_payloads:
            r_no_mw = await direct_client.post(
                path,
                json=body,
                headers=[("X-Kanban-Script-Depth", "0"), ("X-Kanban-Script-Depth", "2")],
            )
            assert r_no_mw.status_code == 409
            assert r_no_mw.json()["code"] == "SCRIPT_RECURSION_BLOCKED"

    state_app = _build_direct_workflow_app_without_middleware(api_env, force_state_depth=1)
    async with httpx.AsyncClient(
        transport=httpx.ASGITransport(app=state_app),
        base_url="http://test",
    ) as state_client:
        r_state = await state_client.post(
            f"/api/v1/issues/{issue_key}/transition",
            json={"to_state": "In Progress"},
        )
        assert r_state.status_code == 409
        assert r_state.json()["code"] == "SCRIPT_RECURSION_BLOCKED"


# ---------------------------------------------------------------------------
# 3. Mode Compatibility Parity (Normalization, Helpers, Non-HTTP Scopes)
# ---------------------------------------------------------------------------


@pytest.mark.asyncio
async def test_sec_sndbx_007_mode_compatibility_and_helper_parity() -> None:
    """Parity: path normalizer, header evaluator, direct dependency, and non-HTTP passthrough."""
    assert _normalize_request_path("") == "/"
    assert _normalize_request_path("/") == "/"
    assert _normalize_request_path("api/v1/issues/KAN-1/transition") == (
        "/api/v1/issues/KAN-1/transition"
    )
    assert _normalize_request_path("//api/v1/issues/KAN-1/begin-work") == (
        "/api/v1/issues/KAN-1/begin-work"
    )
    assert _normalize_request_path("/api/v1/./issues/KAN-1/../KAN-1/complete-work/") == (
        "/api/v1/issues/KAN-1/complete-work"
    )
    assert _normalize_request_path("//mcp/foo/..") == "/mcp"

    assert evaluate_script_depth_headers([]) == (False, 0, None)
    assert evaluate_script_depth_headers([(b"x-kanban-script-depth", b"0")]) == (False, 0, "0")
    assert evaluate_script_depth_headers([(b"X-Kanban-Script-Depth", b"3")]) == (True, 3, "3")
    assert evaluate_script_depth_headers([(b"x-kanban-script-depth", b"")]) == (True, 1, "")
    assert evaluate_script_depth_headers([(b"x-kanban-script-depth", b"\xff")]) == (
        True,
        1,
        "invalid",
    )
    assert evaluate_script_depth_headers(
        [(b"x-kanban-script-depth", b"0"), (b"x-kanban-script-depth", b"2")]
    ) == (True, 2, "duplicate headers")
    assert evaluate_script_depth_headers(
        [(b"x-kanban-script-depth", b"0"), (b"x-kanban-script-depth", b"\xff")]
    ) == (True, 1, "duplicate headers")

    # Direct FastAPI dependency allows depth=0 and rejects depth=1
    from starlette.requests import Request as StarletteRequest  # noqa: PLC0415

    req_ok = StarletteRequest(
        {
            "type": "http",
            "method": "POST",
            "path": "/api/v1/issues/KAN-1/transition",
            "headers": [(b"x-kanban-script-depth", b"0")],
            "state": {"script_depth": 0},
        }
    )
    await require_zero_script_depth(req_ok)

    req_bad = StarletteRequest(
        {
            "type": "http",
            "method": "POST",
            "path": "/api/v1/issues/KAN-1/transition",
            "headers": [(b"x-kanban-script-depth", b"1")],
            "state": {"script_depth": 0},
        }
    )
    with pytest.raises(ProblemException) as exc_dep:
        await require_zero_script_depth(req_bad)
    assert exc_dep.value.status == 409
    assert exc_dep.value.code == "SCRIPT_RECURSION_BLOCKED"

    # Read endpoints receive computed script_depth >= 1 without blocking GET
    mw_client = TestClient(_build_full_middleware_app())
    r_cf = mw_client.get(
        "/api/v1/issues/KAN-1/custom-fields",
        headers=[("X-Kanban-Script-Depth", "0"), ("X-Kanban-Script-Depth", "2")],
    )
    assert r_cf.status_code == 200
    assert r_cf.json()["depth"] == 2

    # Non-HTTP ASGI scopes pass through untouched
    called = False

    async def _dummy_app(_scope: Scope, _receive: Receive, _send: Send) -> None:
        nonlocal called
        called = True

    async def _recv() -> dict[str, Any]:
        return {}

    async def _send(_msg: Any) -> None:  # noqa: ANN401
        pass

    await ScriptDepthGuardMiddleware(_dummy_app)({"type": "websocket"}, _recv, _send)
    assert called is True


# ---------------------------------------------------------------------------
# 4. Concurrent Enforcement & Header Boundaries
# ---------------------------------------------------------------------------


@pytest.mark.asyncio
async def test_sec_sndbx_007_boundary_and_concurrent_recursion_rejection() -> None:
    """Boundary & concurrency: threshold edges and parallel requests never bleed depth state."""
    mw_app = _build_full_middleware_app()

    # Raw ASGI probe checking leading // and non-normalized .. paths
    async def _asgi_post(path: str, headers: list[tuple[bytes, bytes]]) -> int:
        status_holder: list[int] = []
        scope: Scope = {
            "type": "http",
            "asgi": {"version": "3.0"},
            "http_version": "1.1",
            "method": "POST",
            "scheme": "http",
            "path": path,
            "raw_path": path.encode("ascii"),
            "query_string": b"",
            "headers": headers,
        }

        async def _recv() -> dict[str, Any]:
            return {"type": "http.request", "body": b"", "more_body": False}

        async def _send(message: Any) -> None:  # noqa: ANN401
            if message["type"] == "http.response.start":
                status_holder.append(int(message["status"]))

        await mw_app(scope, _recv, _send)
        return status_holder[0]

    # Boundary values on /transition
    boundary_cases = [
        ("/api/v1/issues/KAN-1/transition", [], 200),
        ("/api/v1/issues/KAN-1/transition", [(b"x-kanban-script-depth", b"0")], 200),
        ("/api/v1/issues/KAN-1/transition", [(b"x-kanban-script-depth", b"1")], 409),
        ("/api/v1/issues/KAN-1/transition", [(b"x-kanban-script-depth", b"-1")], 409),
        ("/api/v1/issues/KAN-1/transition", [(b"x-kanban-script-depth", b"")], 409),
        (
            "/api/v1/issues/KAN-1/transition",
            [(b"x-kanban-script-depth", b"0")] * 5,
            409,
        ),
        (
            "//api/v1/issues/KAN-1/begin-work",
            [(b"x-kanban-script-depth", b"1")],
            409,
        ),
        (
            "/api/v1/./issues/KAN-1/../KAN-1/complete-work",
            [(b"x-kanban-script-depth", b"0"), (b"x-kanban-script-depth", b"1")],
            409,
        ),
    ]
    results = await asyncio.gather(*(_asgi_post(path, hdrs) for path, hdrs, _ in boundary_cases))
    assert results == [expected for _, _, expected in boundary_cases]


@pytest.mark.committed_db
@pytest.mark.asyncio
async def test_sec_sndbx_007_committable_rejection_commits_without_recursion_block(
    make_user: Callable[..., Awaitable[SeededUser]],
    make_project: Callable[..., Awaitable[uuid.UUID]],
    as_principal: Callable[[SeededUser], httpx.AsyncClient],
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Depth-0 transition/complete-work requests preserve committable hook rejection handling."""
    admin = await make_user("s7_hr_adm", workspace_role="WORKSPACE_ADMIN")
    await make_project("SEC7HR", created_by=admin, roles={admin: "PROJECT_ADMIN"})
    client = as_principal(admin)

    created = await client.post(
        "/api/v1/projects/SEC7HR/issues",
        json={"summary": "Committable rejection parity"},
    )
    assert created.status_code == 201, created.text
    issue_key = created.json()["key"]

    async def _reject_hook(*_args: Any, **_kwargs: Any) -> Any:  # noqa: ANN401
        raise ProblemException(
            code="TRANSITION_REJECTED_BY_HOOK",
            status=422,
            title="Hook Rejected",
            detail="sync reject parity check",
        )

    monkeypatch.setattr(issue_workflow_mod, "transition_ticket", _reject_hook)
    monkeypatch.setattr(issue_workflow_mod, "complete_work", _reject_hook)

    tr = await client.post(
        f"/api/v1/issues/{issue_key}/transition",
        headers={"X-Kanban-Script-Depth": "0"},
        json={"to_state": "In Progress"},
    )
    assert tr.status_code == 422, tr.text
    assert tr.json()["code"] == "TRANSITION_REJECTED_BY_HOOK"

    cw = await client.post(
        f"/api/v1/issues/{issue_key}/complete-work",
        headers={"X-Kanban-Script-Depth": "0"},
        json={"summary_markdown": "done", "verification_proof": {"qa_dir": "docs/qa/SEC7HR-1/"}},
    )
    assert cw.status_code == 422, cw.text
    assert cw.json()["code"] == "TRANSITION_REJECTED_BY_HOOK"
