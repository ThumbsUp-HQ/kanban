# Copyright 2026 Kanban Platform Contributors
# Apache-2.0 License. See LICENSE for details.
"""Regression & exploit suite for KAN-760 / SEC-AGENT-011 AI budget enforcement and leak closure."""

from __future__ import annotations

import asyncio
import importlib
import uuid
from contextlib import asynccontextmanager
from pathlib import Path
from types import SimpleNamespace
from typing import TYPE_CHECKING, Any

import pytest
from sqlalchemy import text

from kanban.api.v1.sticky_promo_ai import (
    _is_budget_exceeded_error,
    _resolve_budget_runtime,
    _resolve_provider_config_id,
    _supports_kwarg,
)
from kanban.tests.security.helpers import add_acl_entry, create_project, rebuild_era

if TYPE_CHECKING:
    from collections.abc import AsyncIterator, Awaitable, Callable

    import httpx
    from sqlalchemy.ext.asyncio import AsyncSession

    from kanban.tests.api.conftest import ApiEnv, SeededUser

_FIXTURES_DIR = Path(__file__).parents[3] / "tests" / "fixtures" / "ai"


def _mod(name: str) -> Any:  # noqa: ANN401
    """Dynamically load agent modules without violating import-linter layer boundaries."""
    return importlib.import_module(name)


def _snapshot_app_state(app: Any) -> dict[str, Any]:  # noqa: ANN401
    """Capture mutable app.state fields touched by tests."""
    return {
        "provider_router": getattr(app.state, "provider_router", None),
        "air_gap_mode": getattr(app.state, "air_gap_mode", None),
        "sticky_structurer": getattr(app.state, "sticky_structurer", None),
        "budget_enforcer": getattr(app.state, "budget_enforcer", None),
    }


def _restore_app_state(app: Any, snap: dict[str, Any]) -> None:  # noqa: ANN401
    """Restore app.state attributes after test completion."""
    for key, val in snap.items():
        if val is None and hasattr(app.state, key):
            delattr(app.state, key)
        else:
            setattr(app.state, key, val)


async def _seed_provider_and_ledgers(  # noqa: PLR0913
    session: AsyncSession,
    ws_id: uuid.UUID,
    *,
    project_id: uuid.UUID | None = None,
    ws_daily_cap: int | None = None,
    ws_daily_used: int = 0,
    proj_daily_cap: int | None = None,
    proj_daily_used: int = 0,
    provider_kind: str = "fixture",
    model_name: str = "gemini-2.5-flash",
) -> tuple[uuid.UUID, uuid.UUID | None, uuid.UUID | None]:
    """Seed AIProviderConfig and optional workspace/project daily AITokenLedger rows."""
    budget_mod = _mod("agent.budget")
    d_start, _ = budget_mod.get_current_period_dates()
    cfg_id = uuid.uuid4()
    await session.execute(
        text(
            "INSERT INTO ai_provider_configs ("
            "  id, workspace_id, project_id, provider_kind, display_name, "
            "  model_allowlist, residency_tier, priority, is_enabled"
            ") VALUES ("
            "  :id, :ws_id, NULL, :pkind, :dname, :models, 'fixture', 1, true"
            ")"
        ),
        {
            "id": cfg_id,
            "ws_id": ws_id,
            "pkind": provider_kind,
            "dname": f"Sec011-{cfg_id.hex[:8]}",
            "models": [model_name],
        },
    )

    ws_ledger_id: uuid.UUID | None = None
    if ws_daily_cap is not None:
        ws_ledger_id = uuid.uuid4()
        await session.execute(
            text(
                "INSERT INTO ai_token_ledgers ("
                "  id, workspace_id, project_id, provider_config_id, period_kind, period_start, "
                "  token_cap, tokens_reserved, tokens_used"
                ") VALUES ("
                "  :id, :ws_id, NULL, :cfg_id, 'daily', :p_start, :cap, 0, :used"
                ")"
            ),
            {
                "id": ws_ledger_id,
                "ws_id": ws_id,
                "cfg_id": cfg_id,
                "p_start": d_start,
                "cap": ws_daily_cap,
                "used": ws_daily_used,
            },
        )

    proj_ledger_id: uuid.UUID | None = None
    if project_id is not None and proj_daily_cap is not None:
        proj_ledger_id = uuid.uuid4()
        await session.execute(
            text(
                "INSERT INTO ai_token_ledgers ("
                "  id, workspace_id, project_id, provider_config_id, period_kind, period_start, "
                "  token_cap, tokens_reserved, tokens_used"
                ") VALUES ("
                "  :id, :ws_id, :proj_id, :cfg_id, 'daily', :p_start, :cap, 0, :used"
                ")"
            ),
            {
                "id": proj_ledger_id,
                "ws_id": ws_id,
                "proj_id": project_id,
                "cfg_id": cfg_id,
                "p_start": d_start,
                "cap": proj_daily_cap,
                "used": proj_daily_used,
            },
        )

    return cfg_id, ws_ledger_id, proj_ledger_id


async def _seed_runtime_principal(session: AsyncSession, ws_id: uuid.UUID) -> uuid.UUID:
    """Seed active svc-agent-runtime SERVICE_PRINCIPAL in ws_id."""
    existing = (
        await session.execute(
            text(
                "SELECT id FROM principals "
                "WHERE workspace_id = :ws_id "
                "  AND principal_type = 'SERVICE_PRINCIPAL' "
                "  AND display_name = 'svc-agent-runtime' "
                "LIMIT 1"
            ),
            {"ws_id": ws_id},
        )
    ).scalar_one_or_none()
    if existing is not None:
        return uuid.UUID(str(existing))
    pid = uuid.uuid4()
    await session.execute(
        text(
            "INSERT INTO principals (id, workspace_id, principal_type, display_name, status) "
            "VALUES (:id, :ws_id, 'SERVICE_PRINCIPAL', 'svc-agent-runtime', 'ACTIVE')"
        ),
        {"id": pid, "ws_id": ws_id},
    )
    return pid


async def _fetch_ledger(
    session: AsyncSession,
    ledger_id: uuid.UUID,
) -> tuple[int, int, int]:
    """Read (token_cap, tokens_reserved, tokens_used) for an ai_token_ledgers row."""
    session.expire_all()
    row = (
        await session.execute(
            text(
                "SELECT token_cap, tokens_reserved, tokens_used "
                "FROM ai_token_ledgers WHERE id = :id"
            ),
            {"id": ledger_id},
        )
    ).one()
    return int(row[0]), int(row[1]), int(row[2])


def _make_promo_router(
    ws_id: uuid.UUID,
    cfg_id: uuid.UUID,
    cassette_name: str = "sticky_promo_auth_notes_ok.yaml",
) -> Any:  # noqa: ANN401
    """Build a fixture-backed ProviderRouter for Sticky promotion tests."""
    fixtures_mod = _mod("agent.testing.fixtures")
    router_mod = _mod("agent.providers.router")
    cas = fixtures_mod.load_cassette(_FIXTURES_DIR / cassette_name)
    provider = fixtures_mod.FixtureLLMProvider(cassettes=[cas])
    cand = router_mod.RouteCandidate(
        provider_config_id=cfg_id,
        provider=provider,
        residency_tier="fixture",
        priority=1,
    )
    return router_mod.ProviderRouter(
        workspace_id=ws_id,
        candidates=[cand],
        air_gap_mode=False,
    )


def _dummy_rendered_context() -> Any:  # noqa: ANN401
    """Build a minimal RenderedContext for InAppSdkHarness tests."""
    ctx_mod = _mod("agent.context.transition_context")
    return ctx_mod.RenderedContext(
        yaml_bytes=b"ticket: {}",
        sha256="sha-sec011",
        delimiter="---",
        verdict_nonce="nonce-sec011",
        ephemeral_token=bytearray(b"dummy-tok"),
        allowed_mutable_fields=frozenset(),
    )


async def _create_member_with_sticky_edit(
    api_env: ApiEnv,
    make_user: Callable[..., Awaitable[SeededUser]],
    as_principal: Callable[..., httpx.AsyncClient],
    *,
    tag: str,
) -> tuple[httpx.AsyncClient, uuid.UUID, uuid.UUID]:
    """Create a low-privilege workspace member with EDIT permission on a new sticky."""
    admin = await make_user(f"adm11_{tag}", workspace_role="WORKSPACE_ADMIN")
    member = await make_user(f"mem11_{tag}", workspace_role="WORKSPACE_MEMBER")
    proj_id = await create_project(
        api_env.seed,
        api_env.workspace_id,
        identifier=f"S11{tag[:3].upper()}",
        name=f"Sec011 {tag}",
        created_by_id=admin.id,
    )
    await add_acl_entry(
        api_env.seed,
        api_env.workspace_id,
        proj_id,
        member.id,
        capability_mask=1 | 4,  # VIEW | EDIT
    )
    await rebuild_era(api_env.seed, api_env.workspace_id)
    await api_env.seed.commit()

    mem_client = as_principal(member)
    c_resp = await mem_client.post(
        f"/api/v1/projects/{proj_id}/stickies",
        json={"body_markdown": "# Auth Notes\n\n- [ ] Check cap", "color_token": "amber"},
    )
    assert c_resp.status_code == 201
    return mem_client, proj_id, uuid.UUID(c_resp.json()["id"])


# ---------------------------------------------------------------------------
# 1. Authorized Happy-Path Non-Regression (Positive)
# ---------------------------------------------------------------------------


async def _assert_validation_phase2_settle(  # noqa: PLR0913
    api_env: ApiEnv,
    enforcer: Any,  # noqa: ANN401
    *,
    proj_id: uuid.UUID,
    cfg_id: uuid.UUID,
    ws_ledger_id: uuid.UUID,
    proj_ledger_id: uuid.UUID,
) -> None:
    """Verify AgentValidationService.execute_prepared settles cleanly on normal completion."""
    val_mod = _mod("agent.validation.service")
    rls_mod = _mod("database.session")
    sf = api_env.client._transport.app.state.session_factory  # type: ignore[attr-defined]  # noqa: SLF001
    svc_id = await _seed_runtime_principal(api_env.seed, api_env.workspace_id)
    runtime_ctx = rls_mod.RLSContext(
        principal_id=svc_id,
        workspace_id=api_env.workspace_id,
        token_scopes=("agent",),
        aal_level=2,
    )

    @asynccontextmanager
    async def _runtime_opener() -> AsyncIterator[AsyncSession]:
        async with sf.session(runtime_ctx) as s:
            yield s

    res_val = await enforcer.reserve(api_env.workspace_id, proj_id, cfg_id, 512)
    await api_env.seed.commit()
    prepared = val_mod._PreparedProbe(  # noqa: SLF001
        harness_kind="in_app_sdk",
        effective_timeout_ms=5000,
        safe_agent_def={"slug": "pos-val"},
        workspace_id=api_env.workspace_id,
        principal_id=svc_id,
        slug="pos-val",
        system_instructions_md="",
        provider_kind="fixture",
        provider_config_id=cfg_id,
        project_id=proj_id,
        reservation=res_val,
    )

    async def _ok_phase2(_prep: object) -> Any:  # noqa: ANN401
        return SimpleNamespace(
            ttft_ms=5.0,
            total_latency_ms=10.0,
            prompt_tokens=15,
            completion_tokens=10,
            route_trace=[{"provider": "fixture", "status": "ok"}],
            tool_calls=(SimpleNamespace(name="canary", arguments={"ping": "pong"}),),
            aborted_early=False,
            prompt_scrubbed="ok",
            validation=SimpleNamespace(valid=True, error_code=None, detail=None),
        )

    svc = val_mod.AgentValidationService()
    svc._phase2_execute_probe = _ok_phase2  # noqa: SLF001
    val_out = await svc.execute_prepared(prepared, session_opener=_runtime_opener)
    assert val_out.valid is True
    assert (await _fetch_ledger(api_env.seed, ws_ledger_id))[1] == 0
    assert (await _fetch_ledger(api_env.seed, proj_ledger_id))[1] == 0


async def _assert_validation_cancel_release(  # noqa: PLR0913
    api_env: ApiEnv,
    enforcer: Any,  # noqa: ANN401
    *,
    svc_id: uuid.UUID,
    proj_id: uuid.UUID,
    cfg_id: uuid.UUID,
    ws_ledger_id: uuid.UUID,
    proj_ledger_id: uuid.UUID,
) -> None:
    """Verify CancelledError during Phase 2 still releases 512 reserved tokens."""
    val_mod = _mod("agent.validation.service")
    rls_mod = _mod("database.session")
    sf = api_env.client._transport.app.state.session_factory  # type: ignore[attr-defined]  # noqa: SLF001
    runtime_ctx = rls_mod.RLSContext(
        principal_id=svc_id,
        workspace_id=api_env.workspace_id,
        token_scopes=("agent",),
        aal_level=2,
    )

    @asynccontextmanager
    async def _runtime_opener() -> AsyncIterator[AsyncSession]:
        async with sf.session(runtime_ctx) as s:
            yield s

    res_cancel = await enforcer.reserve(api_env.workspace_id, proj_id, cfg_id, 512)
    await api_env.seed.commit()
    assert (await _fetch_ledger(api_env.seed, ws_ledger_id))[1] == 512
    assert (await _fetch_ledger(api_env.seed, proj_ledger_id))[1] == 512

    started = asyncio.Event()

    async def _hanging_phase2(_prep: object) -> Any:  # noqa: ANN401
        started.set()
        await asyncio.sleep(30.0)
        raise AssertionError

    prepared_cancel = val_mod._PreparedProbe(  # noqa: SLF001
        harness_kind="in_app_sdk",
        effective_timeout_ms=5000,
        safe_agent_def={"slug": "cancel-val"},
        workspace_id=api_env.workspace_id,
        principal_id=svc_id,
        slug="cancel-val",
        system_instructions_md="",
        provider_kind="fixture",
        provider_config_id=cfg_id,
        project_id=proj_id,
        reservation=res_cancel,
    )
    svc = val_mod.AgentValidationService()
    svc._phase2_execute_probe = _hanging_phase2  # noqa: SLF001
    task = asyncio.create_task(
        svc.execute_prepared(prepared_cancel, session_opener=_runtime_opener)
    )
    await started.wait()
    task.cancel()
    with pytest.raises(asyncio.CancelledError):
        await task

    assert (await _fetch_ledger(api_env.seed, ws_ledger_id))[1] == 0
    assert (await _fetch_ledger(api_env.seed, proj_ledger_id))[1] == 0


async def _assert_positive_harness_run(
    api_env: ApiEnv,
    *,
    proj_id: uuid.UUID,
    cfg_id: uuid.UUID,
    ws_ledger_id: uuid.UUID,
    proj_ledger_id: uuid.UUID,
) -> None:
    """Verify InAppSdkHarness with real IDs settles tokens cleanly."""
    budget_mod = _mod("agent.budget")
    harnesses_mod = _mod("agent.harnesses.in_app_sdk")
    fixtures_mod = _mod("agent.testing.fixtures")
    cas_ok = fixtures_mod.load_cassette(_FIXTURES_DIR / "sticky_promo_auth_notes_ok.yaml")
    harness = harnesses_mod.InAppSdkHarness(
        provider=fixtures_mod.FixtureLLMProvider([cas_ok]),
        budget_enforcer=budget_mod.BudgetEnforcer(session=api_env.seed),
        session=api_env.seed,
    )
    out_bytes = await harness.run(
        _dummy_rendered_context(),
        {
            "slug": "pos-gate",
            "workspace_id": api_env.workspace_id,
            "project_id": proj_id,
            "provider_config_id": cfg_id,
            "repo_access_mode": "none",
        },
    )
    assert b"kb-transition-verdict/v1" in out_bytes
    await api_env.seed.commit()
    assert (await _fetch_ledger(api_env.seed, ws_ledger_id))[1] == 0
    assert (await _fetch_ledger(api_env.seed, proj_ledger_id))[1] == 0


async def _assert_negative_in_app_harness_guards(
    api_env: ApiEnv,
    cfg_id: uuid.UUID,
) -> None:
    """Verify InAppSdkHarness fails closed instead of substituting hardcoded dummy UUIDs."""
    budget_mod = _mod("agent.budget")
    harnesses_mod = _mod("agent.harnesses.in_app_sdk")
    errors_mod = _mod("agent.providers.errors")
    fixtures_mod = _mod("agent.testing.fixtures")
    cas_ok = fixtures_mod.load_cassette(_FIXTURES_DIR / "sticky_promo_auth_notes_ok.yaml")
    harness = harnesses_mod.InAppSdkHarness(
        provider=fixtures_mod.FixtureLLMProvider([cas_ok]),
        budget_enforcer=budget_mod.BudgetEnforcer(session=api_env.seed),
        session=api_env.seed,
    )
    for bad_def, expected_code in (
        ({"slug": "missing-ws", "provider_config_id": str(cfg_id)}, "BUDGET_CONTEXT_MISSING"),
        (
            {"slug": "missing-cfg", "workspace_id": str(api_env.workspace_id)},
            "BUDGET_CONTEXT_MISSING",
        ),
        (
            {"slug": "bad-uuid", "workspace_id": "not-a-uuid", "provider_config_id": str(cfg_id)},
            "BUDGET_CONTEXT_INVALID",
        ),
    ):
        with pytest.raises(errors_mod.ProviderPolicyError) as exc_h:
            await harness.run(_dummy_rendered_context(), bad_def)
        assert exc_h.value.code == expected_code


@pytest.mark.committed_db
@pytest.mark.asyncio
async def test_sec_agent_011_positive_hierarchy_promo_harness_and_validation(
    api_env: ApiEnv,
    make_user: Callable[..., Awaitable[SeededUser]],
    as_principal: Callable[..., httpx.AsyncClient],
) -> None:
    """Positive: hierarchy caps, sticky promo budget, InAppSdkHarness, and validation."""
    budget_mod = _mod("agent.budget")

    mem_client, proj_id, sticky_id = await _create_member_with_sticky_edit(
        api_env,
        make_user,
        as_principal,
        tag="pos",
    )
    await _seed_runtime_principal(api_env.seed, api_env.workspace_id)
    cfg_id, ws_ledger_id, proj_ledger_id = await _seed_provider_and_ledgers(
        api_env.seed,
        api_env.workspace_id,
        project_id=proj_id,
        ws_daily_cap=5000,
        proj_daily_cap=3000,
    )
    await api_env.seed.commit()
    assert ws_ledger_id is not None
    assert proj_ledger_id is not None

    # 1a. BudgetEnforcer reserves both workspace-wide and project-scoped rows when project_id set
    enforcer = budget_mod.BudgetEnforcer(session=api_env.seed)
    res_both = await enforcer.reserve(
        api_env.workspace_id,
        proj_id,
        cfg_id,
        estimate_tokens=100,
    )
    assert set(res_both.reserved_ledger_ids) == {ws_ledger_id, proj_ledger_id}
    assert (await _fetch_ledger(api_env.seed, ws_ledger_id))[1] == 100
    assert (await _fetch_ledger(api_env.seed, proj_ledger_id))[1] == 100
    await enforcer.settle(res_both, actual_tokens=60)
    await api_env.seed.commit()
    assert await _fetch_ledger(api_env.seed, ws_ledger_id) == (5000, 0, 60)
    assert await _fetch_ledger(api_env.seed, proj_ledger_id) == (3000, 0, 60)

    # 1b. Workspace-level reserve (project_id=None) touches only workspace-wide row
    res_ws_only = await enforcer.reserve(
        api_env.workspace_id,
        None,
        cfg_id,
        estimate_tokens=40,
    )
    assert res_ws_only.reserved_ledger_ids == (ws_ledger_id,)
    await enforcer.settle(res_ws_only, actual_tokens=40)
    await api_env.seed.commit()
    assert await _fetch_ledger(api_env.seed, ws_ledger_id) == (5000, 0, 100)
    assert await _fetch_ledger(api_env.seed, proj_ledger_id) == (3000, 0, 60)

    # 1c. Sticky promote-preview succeeds for authorized member and settles tokens in DB
    app: Any = api_env.client._transport.app  # type: ignore[attr-defined]  # noqa: SLF001
    snap = _snapshot_app_state(app)
    try:
        app.state.sticky_structurer = None
        app.state.air_gap_mode = False
        app.state.provider_router = _make_promo_router(api_env.workspace_id, cfg_id)
        prev_resp = await mem_client.post(f"/api/v1/stickies/{sticky_id}/promote-preview")
        assert prev_resp.status_code == 200
        prev_body = prev_resp.json()
        assert prev_body["proposal"]["proposed_title"] == (
            "Authentication Architecture and Multi-Card Flow"
        )
        _, ws_res_after, ws_used_after = await _fetch_ledger(api_env.seed, ws_ledger_id)
        _, pr_res_after, pr_used_after = await _fetch_ledger(api_env.seed, proj_ledger_id)
        assert ws_res_after == 0
        assert pr_res_after == 0
        assert ws_used_after > 100
        assert pr_used_after > 60
    finally:
        _restore_app_state(app, snap)

    # 1d. InAppSdkHarness with real workspace_id + provider_config_id completes & settles
    await _assert_positive_harness_run(
        api_env,
        proj_id=proj_id,
        cfg_id=cfg_id,
        ws_ledger_id=ws_ledger_id,
        proj_ledger_id=proj_ledger_id,
    )

    # 1e. AgentValidationService.execute_prepared settles cleanly on normal completion
    await _assert_validation_phase2_settle(
        api_env,
        enforcer,
        proj_id=proj_id,
        cfg_id=cfg_id,
        ws_ledger_id=ws_ledger_id,
        proj_ledger_id=proj_ledger_id,
    )


# ---------------------------------------------------------------------------
# 2. Exploit / Bypass Closure (Negative Security Invariants)
# ---------------------------------------------------------------------------


@pytest.mark.committed_db
@pytest.mark.asyncio
async def test_sec_agent_011_blocks_cap_bypasses_sticky_promo_dummy_uuids_and_cancel_leak(
    api_env: ApiEnv,
    make_user: Callable[..., Awaitable[SeededUser]],
    as_principal: Callable[..., httpx.AsyncClient],
) -> None:
    """Negative: close hierarchical bypasses, sticky spend, dummy UUIDs, and cancel leaks."""
    budget_mod = _mod("agent.budget")

    mem_client, proj_id, sticky_id = await _create_member_with_sticky_edit(
        api_env,
        make_user,
        as_principal,
        tag="neg",
    )
    svc_id = await _seed_runtime_principal(api_env.seed, api_env.workspace_id)
    cfg_id, ws_ledger_id, proj_ledger_id = await _seed_provider_and_ledgers(
        api_env.seed,
        api_env.workspace_id,
        project_id=proj_id,
        ws_daily_cap=500,
        ws_daily_used=450,
        proj_daily_cap=10_000,
        proj_daily_used=0,
    )
    await api_env.seed.commit()
    assert ws_ledger_id is not None
    assert proj_ledger_id is not None

    # 2a. Project-scoped call CANNOT bypass exhausted workspace-wide cap, and rollback is atomic
    enforcer = budget_mod.BudgetEnforcer(session=api_env.seed)
    with pytest.raises(budget_mod.BudgetExceeded) as exc_ws_cap:
        await enforcer.reserve(
            api_env.workspace_id,
            proj_id,
            cfg_id,
            estimate_tokens=100,
        )
    assert exc_ws_cap.value.code == "AI_BUDGET_EXCEEDED"
    assert await _fetch_ledger(api_env.seed, ws_ledger_id) == (500, 0, 450)
    assert await _fetch_ledger(api_env.seed, proj_ledger_id) == (10_000, 0, 0)

    # Reverse: plenty workspace cap, tight project cap -> workspace row rolls back cleanly too
    await api_env.seed.execute(
        text("UPDATE ai_token_ledgers SET token_cap = 10000, tokens_used = 0 WHERE id = :id"),
        {"id": ws_ledger_id},
    )
    await api_env.seed.execute(
        text("UPDATE ai_token_ledgers SET token_cap = 100, tokens_used = 80 WHERE id = :id"),
        {"id": proj_ledger_id},
    )
    await api_env.seed.commit()
    with pytest.raises(budget_mod.BudgetExceeded):
        await enforcer.reserve(api_env.workspace_id, proj_id, cfg_id, estimate_tokens=50)
    assert await _fetch_ledger(api_env.seed, ws_ledger_id) == (10_000, 0, 0)
    assert await _fetch_ledger(api_env.seed, proj_ledger_id) == (100, 0, 80)

    # 2b. Low-privilege member sticky promote-preview blocked fail-closed (429 AI_BUDGET_EXCEEDED)
    app: Any = api_env.client._transport.app  # type: ignore[attr-defined]  # noqa: SLF001
    snap = _snapshot_app_state(app)
    try:
        app.state.sticky_structurer = None
        app.state.air_gap_mode = False
        app.state.provider_router = _make_promo_router(api_env.workspace_id, cfg_id)
        for path in (
            f"/api/v1/stickies/{sticky_id}/promote-preview",
            f"/api/v1/stickies/{sticky_id}/preview-promotion",
        ):
            r_blocked = await mem_client.post(path)
            assert r_blocked.status_code == 429
            assert r_blocked.json()["code"] == "AI_BUDGET_EXCEEDED"

        # Even with empty router candidates, svc-agent-runtime resolves DB ledger cap
        router_mod = _mod("agent.providers.router")
        app.state.provider_router = router_mod.ProviderRouter(
            workspace_id=api_env.workspace_id,
            candidates=[],
            air_gap_mode=False,
        )
        r_empty_cand_blocked = await mem_client.post(
            f"/api/v1/stickies/{sticky_id}/promote-preview"
        )
        assert r_empty_cand_blocked.status_code == 429
        assert r_empty_cand_blocked.json()["code"] == "AI_BUDGET_EXCEEDED"

        # With sufficient cap, AllProvidersUnavailable triggers fallback and releases reservation
        await api_env.seed.execute(
            text("UPDATE ai_token_ledgers SET token_cap = 5000, tokens_used = 0 WHERE id = :id"),
            {"id": proj_ledger_id},
        )
        await api_env.seed.commit()
        r_fallback = await mem_client.post(f"/api/v1/stickies/{sticky_id}/promote-preview")
        assert r_fallback.status_code == 200
        assert (await _fetch_ledger(api_env.seed, proj_ledger_id))[1] == 0
    finally:
        _restore_app_state(app, snap)

    # 2c. InAppSdkHarness fails closed instead of substituting hardcoded dummy UUIDs
    await _assert_negative_in_app_harness_guards(api_env, cfg_id)

    # 2d. AgentValidationService.execute_prepared releases 512 reserved tokens on CancelledError
    await _assert_validation_cancel_release(
        api_env,
        enforcer,
        svc_id=svc_id,
        proj_id=proj_id,
        cfg_id=cfg_id,
        ws_ledger_id=ws_ledger_id,
        proj_ledger_id=proj_ledger_id,
    )


# ---------------------------------------------------------------------------
# 3. Environment & Helper Branch Parity
# ---------------------------------------------------------------------------


@pytest.mark.committed_db
@pytest.mark.asyncio
async def test_sec_agent_011_mode_compatibility_and_helper_branches(
    api_env: ApiEnv,
    make_user: Callable[..., Awaitable[SeededUser]],
    as_principal: Callable[..., httpx.AsyncClient],
) -> None:
    """Parity: helper fallbacks, custom structurers/enforcers, and cross-project isolation."""
    budget_mod = _mod("agent.budget")

    admin = await make_user("adm11_par", workspace_role="WORKSPACE_ADMIN")
    proj_a = await create_project(
        api_env.seed,
        api_env.workspace_id,
        identifier="S11PA",
        name="Parity A",
        created_by_id=admin.id,
    )
    proj_b = await create_project(
        api_env.seed,
        api_env.workspace_id,
        identifier="S11PB",
        name="Parity B",
        created_by_id=admin.id,
    )
    cfg_a, ws_lid, proj_a_lid = await _seed_provider_and_ledgers(
        api_env.seed,
        api_env.workspace_id,
        project_id=proj_a,
        ws_daily_cap=2000,
        proj_daily_cap=1000,
    )
    # Seed distinct ledger for proj_b on same provider config
    d_start, _ = budget_mod.get_current_period_dates()
    proj_b_lid = uuid.uuid4()
    await api_env.seed.execute(
        text(
            "INSERT INTO ai_token_ledgers ("
            "  id, workspace_id, project_id, provider_config_id, period_kind, period_start, "
            "  token_cap, tokens_reserved, tokens_used"
            ") VALUES ("
            "  :id, :ws_id, :proj_id, :cfg_id, 'daily', :p_start, 1000, 0, 0"
            ")"
        ),
        {
            "id": proj_b_lid,
            "ws_id": api_env.workspace_id,
            "proj_id": proj_b,
            "cfg_id": cfg_a,
            "p_start": d_start,
        },
    )
    await api_env.seed.commit()
    assert ws_lid is not None
    assert proj_a_lid is not None

    # Reserving for proj_a touches workspace + proj_a, never proj_b
    enforcer = budget_mod.BudgetEnforcer(session=api_env.seed)
    res_a = await enforcer.reserve(api_env.workspace_id, proj_a, cfg_a, 120)
    assert set(res_a.reserved_ledger_ids) == {ws_lid, proj_a_lid}
    assert (await _fetch_ledger(api_env.seed, proj_b_lid))[1] == 0
    await enforcer.release(res_a)
    await api_env.seed.commit()
    assert (await _fetch_ledger(api_env.seed, ws_lid))[1] == 0
    assert (await _fetch_ledger(api_env.seed, proj_a_lid))[1] == 0

    # Pure unit branches for sticky_promo_ai helpers
    assert _is_budget_exceeded_error(budget_mod.BudgetExceeded("daily")) is True
    assert _is_budget_exceeded_error(ValueError("nope")) is False
    assert _supports_kwarg(lambda **_kw: None, "budget_enforcer") is True
    assert _supports_kwarg(lambda body_markdown: body_markdown, "budget_enforcer") is False
    assert _supports_kwarg(42, "budget_enforcer") is False  # type: ignore[arg-type]

    # _resolve_budget_runtime & _resolve_provider_config_id without and with custom enforcer
    fake_req = SimpleNamespace(
        app=SimpleNamespace(
            state=SimpleNamespace(budget_enforcer="custom-enf", session_factory=None)
        )
    )
    enf_custom, _, ctx_none = await _resolve_budget_runtime(
        api_env.seed,
        fake_req,  # type: ignore[arg-type]
        api_env.workspace_id,
    )
    assert enf_custom == "custom-enf"
    assert ctx_none is None

    # Without svc-agent-runtime, session_factory resolves provider_config_id via AIProviderConfig
    fake_req_no_custom = SimpleNamespace(
        app=SimpleNamespace(state=SimpleNamespace(budget_enforcer=None, session_factory=None))
    )
    enf_sess, _, _ = await _resolve_budget_runtime(
        api_env.seed,
        fake_req_no_custom,  # type: ignore[arg-type]
        api_env.workspace_id,
    )
    assert isinstance(enf_sess, budget_mod.BudgetEnforcer)

    resolved_unlisted = await _resolve_provider_config_id(
        api_env.seed,
        workspace_id=api_env.workspace_id,
        project_id=proj_a,
        router_inst=SimpleNamespace(_candidates=[SimpleNamespace(provider_config_id=uuid.uuid4())]),
        session_factory=None,
        runtime_rls_ctx=None,
    )
    assert resolved_unlisted == cfg_a

    # Sticky endpoint with custom sticky_structurer omitting budget kwargs still executes cleanly
    admin_client = as_principal(admin)
    c_resp = await admin_client.post(
        f"/api/v1/projects/{proj_a}/stickies",
        json={"body_markdown": "# Parity\n- [ ] One", "color_token": "amber"},
    )
    assert c_resp.status_code == 201
    sticky_id = c_resp.json()["id"]

    app: Any = api_env.client._transport.app  # type: ignore[attr-defined]  # noqa: SLF001
    snap = _snapshot_app_state(app)
    try:

        async def _minimal_struct(
            *,
            body_markdown: str,
            caller_workspace_id: uuid.UUID,
            caller_project_id: uuid.UUID,
        ) -> Any:  # noqa: ANN401
            _ = (caller_workspace_id, caller_project_id)
            return _mod("agent.sticky_promo.structurer").deterministic_fallback_structuring(
                body_markdown
            )

        app.state.sticky_structurer = _minimal_struct
        r_min = await admin_client.post(f"/api/v1/stickies/{sticky_id}/promote-preview")
        assert r_min.status_code == 200
    finally:
        _restore_app_state(app, snap)


# ---------------------------------------------------------------------------
# 4. Concurrent Hierarchical Caps & Boundary Limits
# ---------------------------------------------------------------------------


@pytest.mark.committed_db
@pytest.mark.asyncio
async def test_sec_agent_011_concurrent_hierarchical_caps_and_boundaries(
    api_env: ApiEnv,
    make_user: Callable[..., Awaitable[SeededUser]],
) -> None:
    """Concurrency: parallel project reservations obey shared workspace cap atomically."""
    budget_mod = _mod("agent.budget")
    rls_mod = _mod("database.session")

    admin = await make_user("adm11_conc", workspace_role="WORKSPACE_ADMIN")
    proj_id = await create_project(
        api_env.seed,
        api_env.workspace_id,
        identifier="S11CN",
        name="Concurrent Cap",
        created_by_id=admin.id,
    )
    svc_id = await _seed_runtime_principal(api_env.seed, api_env.workspace_id)
    cfg_id, ws_lid, proj_lid = await _seed_provider_and_ledgers(
        api_env.seed,
        api_env.workspace_id,
        project_id=proj_id,
        ws_daily_cap=350,
        proj_daily_cap=1000,
    )
    await api_env.seed.commit()
    assert ws_lid is not None
    assert proj_lid is not None

    sf = api_env.client._transport.app.state.session_factory  # type: ignore[attr-defined]  # noqa: SLF001
    runtime_ctx = rls_mod.RLSContext(
        principal_id=svc_id,
        workspace_id=api_env.workspace_id,
        token_scopes=("agent",),
        aal_level=2,
    )

    async def _worker() -> bool:
        enforcer = budget_mod.BudgetEnforcer(session_factory=sf, rls_context=runtime_ctx)
        try:
            await enforcer.reserve(api_env.workspace_id, proj_id, cfg_id, 100)
        except budget_mod.BudgetExceeded:
            return False
        else:
            return True

    outcomes = await asyncio.gather(*(_worker() for _ in range(8)))
    assert outcomes.count(True) == 3
    assert outcomes.count(False) == 5
    assert await _fetch_ledger(api_env.seed, ws_lid) == (350, 300, 0)
    assert await _fetch_ledger(api_env.seed, proj_lid) == (1000, 300, 0)

    # Exact threshold boundary: remaining workspace cap = 50 -> 51 fails, 50 succeeds
    enforcer_bound = budget_mod.BudgetEnforcer(session_factory=sf, rls_context=runtime_ctx)
    with pytest.raises(budget_mod.BudgetExceeded):
        await enforcer_bound.reserve(api_env.workspace_id, proj_id, cfg_id, 51)
    res_exact = await enforcer_bound.reserve(api_env.workspace_id, proj_id, cfg_id, 50)
    assert set(res_exact.reserved_ledger_ids) == {ws_lid, proj_lid}
    assert await _fetch_ledger(api_env.seed, ws_lid) == (350, 350, 0)
    assert await _fetch_ledger(api_env.seed, proj_lid) == (1000, 350, 0)
    await enforcer_bound.settle(res_exact, 50)
    assert await _fetch_ledger(api_env.seed, ws_lid) == (350, 300, 50)
