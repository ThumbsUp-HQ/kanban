# Copyright 2026 Kanban Platform Contributors
# Apache-2.0 License. See LICENSE for details.
"""Tests for Meatloaf Trophy Yard API & User Preferences Extensions (KAN-590)."""

from __future__ import annotations

import json
import uuid
from datetime import UTC, datetime
from typing import TYPE_CHECKING, Any, Self

import pytest
from fastapi import FastAPI
from sqlalchemy import text
from sqlalchemy.exc import SQLAlchemyError
from starlette.requests import Request

from database.seeds.achievement_catalog import seed_achievement_definitions
from kanban.api.deps import PrincipalContext
from kanban.api.problems import ProblemException
from kanban.api.v1 import achievements as ach_mod
from kanban.api.v1 import user_settings as us_mod
from kanban.api.v1.achievements import (
    MASKED_LOCKED_TIER_DESCRIPTION,
    MASKED_MYSTERY_DESCRIPTION,
    MASKED_MYSTERY_TITLE,
    _compute_series_counter,
    _format_timestamp,
    _is_series_group,
    _normalize_actor_channel,
    _normalize_rarity,
    _normalize_toast_mode,
    _parse_pinned_ids,
)
from kanban.api.v1.achievements import (
    router as achievements_router,
)
from kanban.api.v1.user_settings import (
    UpdateUserPreferencesRequest,
    _parse_stored_pinned_ids,
    update_user_preferences,
)
from kanban.auth.sessions.csrf import CSRF_COOKIE_NAME, CSRF_HEADER_NAME, generate_csrf_token

if TYPE_CHECKING:
    from collections.abc import AsyncIterator, Awaitable, Callable
    from pathlib import Path

    import httpx
    from sqlalchemy.ext.asyncio import AsyncSession

    from kanban.tests.api.conftest import ApiEnv, SeededUser

pytestmark = pytest.mark.committed_db

_SERIES_SPECS: tuple[tuple[str, str, str, str, str, tuple[int, ...]], ...] = (
    (
        "sniff-test-reader",
        "view.full_read.any",
        "human",
        "reading",
        "/assets/meatloaf/02-sniff-test-reader.webp",
        (1, 50, 100, 500, 1500),
    ),
    (
        "every-bark-heard",
        "view.full_read.comment_thread",
        "human",
        "reading",
        "/assets/meatloaf/03-every-bark-heard.webp",
        (1, 50, 100, 500, 1000),
    ),
    (
        "tidy-paws-editor",
        "edit.object.any",
        "human",
        "editing",
        "/assets/meatloaf/04-tidy-paws-editor.webp",
        (1, 25, 100, 500, 1000),
    ),
    (
        "pack-architect-builder",
        "create.object.human",
        "human",
        "building",
        "/assets/meatloaf/05-pack-architect-builder.webp",
        (1, 25, 100, 500, 1000),
    ),
    (
        "puppy-wrangler-commander",
        "agent.delegated.create",
        "agent_delegated",
        "agentic",
        "/assets/meatloaf/06-puppy-wrangler-commander.webp",
        (1, 50, 500, 2500, 10000),
    ),
    (
        "superdog-gate-dispatch",
        "agent.delegated.transition_and_audit",
        "agent_delegated",
        "agentic",
        "/assets/meatloaf/07-superdog-gate-dispatch.webp",
        (1, 50, 500, 2500, 10000),
    ),
    (
        "agility-champion-flow",
        "workflow.triggered.any",
        "all",
        "workflow",
        "/assets/meatloaf/08-agility-champion-flow.webp",
        (1, 50, 500, 2500, 10000),
    ),
    (
        "sparkle-magnet-assist",
        "ai.assist.accepted",
        "human",
        "ai",
        "/assets/meatloaf/09-sparkle-magnet-assist.webp",
        (1, 25, 100, 500, 1000),
    ),
    (
        "century-club-closer",
        "transition.issue.completed",
        "all",
        "delivery",
        "/assets/meatloaf/10-century-club-closer.webp",
        (1, 25, 100, 500, 1000),
    ),
    (
        "belly-up-bliss-streak",
        "quality.zero_defect_streak",
        "all",
        "quality",
        "/assets/meatloaf/11-belly-up-bliss-streak.webp",
        (1, 10, 25, 50, 100),
    ),
    (
        "graph-weaver-linker",
        "graph.link.created",
        "all",
        "graph",
        "/assets/meatloaf/12-graph-weaver-linker.webp",
        (1, 25, 100, 500, 1000),
    ),
    (
        "morale-officer-vibes",
        "collab.touch.any",
        "human",
        "collab",
        "/assets/meatloaf/13-morale-officer-vibes.webp",
        (1, 25, 100, 500, 1000),
    ),
)

_SINGLE_SPECS: tuple[tuple[str, str, str, str, str, str, int, bool], ...] = (
    (
        "first-kanban-thrill",
        "First Kanban Thrill",
        "First card drag or board action",
        "onboarding",
        "common",
        "/assets/meatloaf/01-first-kanban-thrill.webp",
        1,
        False,
    ),
    (
        "rookie-on-the-couch",
        "Rookie on the Couch",
        "Complete initial profile, avatar, and timezone setup",
        "onboarding",
        "common",
        "/assets/meatloaf/14-rookie-on-the-couch.webp",
        1,
        False,
    ),
    (
        "summa-cum-doggo",
        "Workflow Graduate",
        "Configure project workflow hooks and bind a Git repository",
        "onboarding",
        "silver",
        "/assets/meatloaf/15-summa-cum-doggo.webp",
        1,
        False,
    ),
    (
        "ironclad-vault-bone",
        "Hardware Vault",
        "Register a hardware WebAuthn Passkey and elevate session to AAL2",
        "security",
        "epic",
        "/assets/meatloaf/16-ironclad-vault-bone.webp",
        1,
        False,
    ),
    (
        "keyring-guardian-collar",
        "Keyring Guardian",
        "Mint a least-privilege project/tool-scoped MCP key",
        "security",
        "silver",
        "/assets/meatloaf/17-keyring-guardian-collar.webp",
        1,
        False,
    ),
    (
        "paste-jack-foiled",
        "Paste-Jack Foiled!",
        "Server sanitizer strips a hostile script, URI, or hidden payload",
        "security",
        "gold",
        "/assets/meatloaf/18-paste-jack-foiled.webp",
        1,
        True,
    ),
    (
        "snap-back-survivor",
        "Snap-Back Survivor",
        "Recover from a GATE_REJECTED snap-back cleanly",
        "quality",
        "silver",
        "/assets/meatloaf/19-snap-back-survivor.webp",
        1,
        False,
    ),
    (
        "backlog-sweeper-clean",
        "Backlog Sweeper",
        "Triage or archive >= 10 stale Backlog items in one day",
        "triage",
        "silver",
        "/assets/meatloaf/20-backlog-sweeper-clean.webp",
        10,
        False,
    ),
    (
        "cycle-finisher-ribbon",
        "Cycle Finisher",
        "Complete a Cycle with 100% of scoped issues finished",
        "delivery",
        "epic",
        "/assets/meatloaf/21-cycle-finisher-ribbon.webp",
        100,
        False,
    ),
    (
        "crazy-idea-hatcher",
        "Crazy Idea Hatcher",
        "Safely park a brainstorm item inside Crazy_Ideas",
        "workflow",
        "common",
        "/assets/meatloaf/22-crazy-idea-hatcher.webp",
        1,
        False,
    ),
    (
        "dash-hound-dispatcher",
        "Dash Pipeline Linker",
        "Bind a Module to Dash CI/CD and external resource URLs",
        "graph",
        "silver",
        "/assets/meatloaf/23-dash-hound-dispatcher.webp",
        1,
        False,
    ),
    (
        "sticky-note-alchemist",
        "Sticky Note Alchemist",
        "First Project Sticky synthesized into a canonical Doc",
        "knowledge",
        "silver",
        "/assets/meatloaf/24-sticky-note-alchemist.webp",
        1,
        False,
    ),
    (
        "night-vision-bully",
        "Night Owl Mode",
        "Switch workspace UI into Dark Mode",
        "ux",
        "common",
        "/assets/meatloaf/25-night-vision-bully.webp",
        1,
        False,
    ),
    (
        "speed-paw-shortcuts",
        "Keyboard Virtuoso",
        "Execute 25 distinct keyboard shortcut commands",
        "ux",
        "silver",
        "/assets/meatloaf/26-speed-paw-shortcuts.webp",
        25,
        False,
    ),
    (
        "midnight-zoomies-shipper",
        "Midnight Zoomies",
        "Ship a ticket to Done between 00:00 and 04:00 local time",
        "secret",
        "gold",
        "/assets/meatloaf/27-midnight-zoomies-shipper.webp",
        1,
        True,
    ),
    (
        "meatloaf-nose-boop",
        "Meatloaf Boop!",
        "Boop Meatloaf portrait 5 times in the Profile Trophy Yard",
        "secret",
        "common",
        "/assets/meatloaf/28-meatloaf-nose-boop.webp",
        5,
        True,
    ),
)

_TIER_RARITIES: tuple[str, ...] = ("common", "silver", "gold", "epic", "legendary")


async def _ensure_achievements_schema(session: AsyncSession) -> bool:
    """Create Meatloaf tables/columns temporarily if p6_32 migration is not yet merged."""
    exists_res = await session.execute(
        text("SELECT to_regclass('public.achievement_definitions') IS NOT NULL")
    )
    if bool(exists_res.scalar_one()):
        return False

    await session.execute(
        text(
            """
            CREATE TABLE public.achievement_definitions (
                id UUID PRIMARY KEY DEFAULT uuidv7(),
                slug TEXT NOT NULL UNIQUE,
                series_slug TEXT NULL,
                tier SMALLINT NULL,
                title TEXT NOT NULL,
                description TEXT NOT NULL,
                category TEXT NOT NULL,
                rarity TEXT NOT NULL CHECK (
                    rarity IN ('common', 'silver', 'gold', 'epic', 'legendary')
                ),
                icon_asset_path TEXT NOT NULL,
                metric_key TEXT NOT NULL,
                actor_channel TEXT NOT NULL DEFAULT 'all' CHECK (
                    actor_channel IN ('human', 'agent_delegated', 'all')
                ),
                threshold_value BIGINT NOT NULL DEFAULT 1,
                is_secret BOOLEAN NOT NULL DEFAULT false,
                criteria_rule JSONB NOT NULL DEFAULT '{}'::jsonb,
                is_active BOOLEAN NOT NULL DEFAULT true,
                created_at TIMESTAMPTZ NOT NULL DEFAULT clock_timestamp(),
                UNIQUE (series_slug, tier)
            )
            """
        )
    )
    await session.execute(
        text(
            """
            CREATE TABLE public.user_metric_counters (
                id UUID PRIMARY KEY DEFAULT uuidv7(),
                workspace_id UUID NOT NULL REFERENCES public.workspaces(id) ON DELETE CASCADE,
                principal_id UUID NOT NULL REFERENCES public.principals(id) ON DELETE CASCADE,
                metric_key TEXT NOT NULL,
                actor_channel TEXT NOT NULL CHECK (
                    actor_channel IN ('human', 'agent_delegated')
                ),
                value BIGINT NOT NULL DEFAULT 0,
                current_streak BIGINT NOT NULL DEFAULT 0,
                best_streak BIGINT NOT NULL DEFAULT 0,
                last_event_at TIMESTAMPTZ NOT NULL DEFAULT clock_timestamp(),
                updated_at TIMESTAMPTZ NOT NULL DEFAULT clock_timestamp(),
                UNIQUE (workspace_id, principal_id, metric_key, actor_channel)
            )
            """
        )
    )
    await session.execute(
        text(
            """
            CREATE TABLE public.user_achievements (
                id UUID PRIMARY KEY DEFAULT uuidv7(),
                workspace_id UUID NOT NULL REFERENCES public.workspaces(id) ON DELETE CASCADE,
                principal_id UUID NOT NULL REFERENCES public.principals(id) ON DELETE CASCADE,
                achievement_id UUID NOT NULL REFERENCES public.achievement_definitions(id)
                    ON DELETE CASCADE,
                unlocked_at TIMESTAMPTZ NOT NULL DEFAULT clock_timestamp(),
                trigger_channel TEXT NOT NULL DEFAULT 'human',
                transaction_ref TEXT NULL,
                metadata JSONB NOT NULL DEFAULT '{}'::jsonb,
                UNIQUE (workspace_id, principal_id, achievement_id)
            )
            """
        )
    )
    await session.execute(
        text(
            """
            ALTER TABLE public.user_preferences
                ADD COLUMN IF NOT EXISTS achievement_toast_mode TEXT NOT NULL DEFAULT 'all'
                    CHECK (achievement_toast_mode IN ('all', 'rare_plus', 'silent')),
                ADD COLUMN IF NOT EXISTS pinned_achievement_ids JSONB NOT NULL DEFAULT '[]'::jsonb
            """
        )
    )
    for stmt in (
        "ALTER TABLE public.achievement_definitions ENABLE ROW LEVEL SECURITY",
        "ALTER TABLE public.achievement_definitions FORCE ROW LEVEL SECURITY",
        "ALTER TABLE public.user_metric_counters ENABLE ROW LEVEL SECURITY",
        "ALTER TABLE public.user_metric_counters FORCE ROW LEVEL SECURITY",
        "ALTER TABLE public.user_achievements ENABLE ROW LEVEL SECURITY",
        "ALTER TABLE public.user_achievements FORCE ROW LEVEL SECURITY",
        (
            "CREATE POLICY achievement_definitions_read_all "
            "ON public.achievement_definitions FOR SELECT USING (true)"
        ),
        (
            "CREATE POLICY user_metric_counters_self_select "
            "ON public.user_metric_counters FOR SELECT "
            "USING (workspace_id = app_current_workspace_id() "
            "AND principal_id = app_current_principal_id())"
        ),
        (
            "CREATE POLICY user_achievements_self_select "
            "ON public.user_achievements FOR SELECT "
            "USING (workspace_id = app_current_workspace_id() "
            "AND principal_id = app_current_principal_id())"
        ),
        "GRANT SELECT ON public.achievement_definitions TO kanban_app",
        "GRANT SELECT ON public.user_metric_counters TO kanban_app",
        "GRANT SELECT ON public.user_achievements TO kanban_app",
    ):
        await session.execute(text(stmt))
    await session.commit()
    return True


async def _drop_temporary_achievements_schema(session: AsyncSession) -> None:
    for stmt in (
        "DROP TABLE IF EXISTS public.user_achievements CASCADE",
        "DROP TABLE IF EXISTS public.user_metric_counters CASCADE",
        "DROP TABLE IF EXISTS public.achievement_definitions CASCADE",
        (
            "ALTER TABLE public.user_preferences "
            "DROP COLUMN IF EXISTS pinned_achievement_ids, "
            "DROP COLUMN IF EXISTS achievement_toast_mode"
        ),
    ):
        await session.execute(text(stmt))
    await session.commit()


def _mount_achievements_route_if_needed(client: httpx.AsyncClient) -> None:
    """Mount achievements_router before catch-all routes if not yet registered in v1."""
    transport = getattr(client, "_transport", None)
    app = getattr(transport, "app", None)
    if not isinstance(app, FastAPI):
        return
    route_paths = {getattr(route, "path", "") for route in app.routes}
    if "/api/v1/users/me/achievements" not in route_paths:
        before_len = len(app.router.routes)
        app.include_router(achievements_router, prefix="/api/v1")
        added = app.router.routes[before_len:]
        del app.router.routes[before_len:]
        app.router.routes[0:0] = added


async def _seed_catalog(session: AsyncSession) -> dict[str, uuid.UUID]:
    """Seed all 76 achievement definitions (12x5 series + 16 singles) and return slug->UUID."""
    slug_to_id: dict[str, uuid.UUID] = {}

    for s_slug, metric_key, channel, category, icon_path, thresholds in _SERIES_SPECS:
        for idx, threshold in enumerate(thresholds, start=1):
            ach_id = uuid.uuid4()
            slug = f"{s_slug}-t{idx}"
            rarity = _TIER_RARITIES[idx - 1]
            await session.execute(
                text(
                    "INSERT INTO public.achievement_definitions ("
                    "  id, slug, series_slug, tier, title, description, category, rarity, "
                    "  icon_asset_path, metric_key, actor_channel, threshold_value, is_secret"
                    ") VALUES ("
                    "  :id, :slug, :series_slug, :tier, :title, :desc, :cat, :rarity, "
                    "  :icon, :metric_key, :channel, :threshold, FALSE"
                    ")"
                ),
                {
                    "id": ach_id,
                    "slug": slug,
                    "series_slug": s_slug,
                    "tier": idx,
                    "title": f"{s_slug.replace('-', ' ').title()} T{idx}",
                    "desc": f"Reach {threshold} on {metric_key}",
                    "cat": category,
                    "rarity": rarity,
                    "icon": icon_path,
                    "metric_key": metric_key,
                    "channel": channel,
                    "threshold": threshold,
                },
            )
            slug_to_id[slug] = ach_id

    for slug, title, desc, category, rarity, icon_path, threshold, is_secret in _SINGLE_SPECS:
        ach_id = uuid.uuid4()
        await session.execute(
            text(
                "INSERT INTO public.achievement_definitions ("
                "  id, slug, series_slug, tier, title, description, category, rarity, "
                "  icon_asset_path, metric_key, actor_channel, threshold_value, is_secret"
                ") VALUES ("
                "  :id, :slug, NULL, NULL, :title, :desc, :cat, :rarity, "
                "  :icon, :metric_key, 'all', :threshold, :is_secret"
                ")"
            ),
            {
                "id": ach_id,
                "slug": slug,
                "title": title,
                "desc": desc,
                "cat": category,
                "rarity": rarity,
                "icon": icon_path,
                "metric_key": f"single.{slug}",
                "threshold": threshold,
                "is_secret": is_secret,
            },
        )
        slug_to_id[slug] = ach_id

    await session.commit()
    return slug_to_id


@pytest.fixture
async def ach_env(api_env: ApiEnv) -> AsyncIterator[dict[str, Any]]:
    """Provision Meatloaf schema if needed, mount router, and clean up afterward."""
    created_temp = await _ensure_achievements_schema(api_env.seed)
    _mount_achievements_route_if_needed(api_env.client)
    try:
        slug_map = await _seed_catalog(api_env.seed)
        yield {"api_env": api_env, "slug_map": slug_map}
    finally:
        if created_temp:
            await _drop_temporary_achievements_schema(api_env.seed)


async def _seed_alice_progress(
    api_env: ApiEnv,
    user_id: uuid.UUID,
    slug_map: dict[str, uuid.UUID],
) -> str:
    """Seed counters, unlocked achievements, and preferences for Alice."""
    seed = api_env.seed
    await seed.execute(
        text(
            "INSERT INTO public.user_metric_counters "
            "(workspace_id, principal_id, metric_key, actor_channel, "
            " value, current_streak, best_streak) "
            "VALUES "
            "(:ws, :pa, 'view.full_read.any', 'human', 75, 0, 0), "
            "(:ws, :pa, 'agent.delegated.create', 'agent_delegated', 30, 0, 0), "
            "(:ws, :pa, 'quality.zero_defect_streak', 'human', 0, 4, 12), "
            "(:ws, :pa, 'quality.zero_defect_streak', 'agent_delegated', 2, 2, 5), "
            "(:ws, :pa, 'transition.issue.completed', 'human', 1000, 0, 0)"
        ),
        {"ws": api_env.workspace_id, "pa": user_id},
    )

    unlocked_slugs = [
        "sniff-test-reader-t1",
        "sniff-test-reader-t2",
        "century-club-closer-t1",
        "century-club-closer-t2",
        "century-club-closer-t3",
        "century-club-closer-t4",
        "century-club-closer-t5",
        "first-kanban-thrill",
        "paste-jack-foiled",
    ]
    for u_slug in unlocked_slugs:
        await seed.execute(
            text(
                "INSERT INTO public.user_achievements "
                "(workspace_id, principal_id, achievement_id, trigger_channel) "
                "VALUES (:ws, :pa, :aid, 'human')"
            ),
            {"ws": api_env.workspace_id, "pa": user_id, "aid": slug_map[u_slug]},
        )

    pinned_id = str(slug_map["first-kanban-thrill"])
    await seed.execute(
        text(
            "INSERT INTO public.user_preferences "
            "(principal_id, workspace_id, achievement_toast_mode, pinned_achievement_ids) "
            "VALUES (:pa, :ws, 'rare_plus', CAST(:pinned AS jsonb))"
        ),
        {"pa": user_id, "ws": api_env.workspace_id, "pinned": json.dumps([pinned_id])},
    )
    await seed.commit()
    return pinned_id


def _assert_masked_sniff_series(sniff: dict[str, Any]) -> None:
    """Verify progressive series payload masks locked future tier titles and descriptions."""
    assert sniff["current_value"] == 75
    assert sniff["highest_unlocked_tier"] == 2
    assert sniff["next_threshold"] == 100
    assert sniff["progress_pct"] == 75.0
    assert len(sniff["tiers"]) == 5
    assert sniff["tiers"][0]["unlocked"] is True
    assert sniff["tiers"][0]["title"] == "Sniff Test Reader T1"
    assert sniff["tiers"][1]["unlocked"] is True
    assert sniff["tiers"][2]["unlocked"] is False
    assert sniff["tiers"][2]["title"] == MASKED_MYSTERY_TITLE
    assert sniff["tiers"][2]["description"] == MASKED_LOCKED_TIER_DESCRIPTION
    assert sniff["tiers"][3]["title"] == MASKED_MYSTERY_TITLE
    assert sniff["tiers"][4]["title"] == MASKED_MYSTERY_TITLE


async def test_get_my_achievements_full_payload(
    ach_env: dict[str, Any],
    make_user: Callable[..., Awaitable[SeededUser]],
    as_principal: Callable[..., httpx.AsyncClient],
) -> None:
    """Verify GET /api/v1/users/me/achievements shape, counters, and secret masking."""
    api_env: ApiEnv = ach_env["api_env"]
    slug_map: dict[str, uuid.UUID] = ach_env["slug_map"]

    user_a = await make_user("trophy_alice")
    pinned_id = await _seed_alice_progress(api_env, user_a.id, slug_map)

    client_a = as_principal(user_a)
    res_a = await client_a.get("/api/v1/users/me/achievements")
    assert res_a.status_code == 200
    data_a = res_a.json()

    summary = data_a["summary"]
    assert summary["total_unlocked"] == 9
    assert summary["total_available"] == 76
    assert summary["treat_score"] == 530
    assert summary["human_actions_total"] == 1075
    assert summary["agent_delegated_total"] == 32
    assert summary["current_zero_defect_streak"] == 4
    assert summary["best_zero_defect_streak"] == 12
    assert summary["achievement_toast_mode"] == "rare_plus"
    assert summary["pinned_achievement_ids"] == [pinned_id]

    assert len(data_a["series_progress"]) == 12
    by_series = {s["series_slug"]: s for s in data_a["series_progress"]}

    _assert_masked_sniff_series(by_series["sniff-test-reader"])

    closer = by_series["century-club-closer"]
    assert closer["highest_unlocked_tier"] == 5
    assert closer["next_threshold"] is None
    assert closer["progress_pct"] == 100.0

    streak_series = by_series["belly-up-bliss-streak"]
    assert streak_series["current_value"] == 12
    assert streak_series["best_streak"] == 12

    assert len(data_a["single_milestones"]) == 16
    by_single = {m["slug"]: m for m in data_a["single_milestones"]}

    paste_jack = by_single["paste-jack-foiled"]
    assert paste_jack["is_secret"] is True
    assert paste_jack["unlocked"] is True
    assert paste_jack["title"] == "Paste-Jack Foiled!"

    boop = by_single["meatloaf-nose-boop"]
    assert boop["is_secret"] is True
    assert boop["unlocked"] is False
    assert boop["title"] == MASKED_MYSTERY_TITLE
    assert boop["description"] == MASKED_MYSTERY_DESCRIPTION


async def test_get_my_achievements_rls_isolation(
    ach_env: dict[str, Any],
    make_user: Callable[..., Awaitable[SeededUser]],
    as_principal: Callable[..., httpx.AsyncClient],
) -> None:
    """Verify FORCE RLS prevents user_b from reading user_a achievements or counters."""
    api_env: ApiEnv = ach_env["api_env"]
    slug_map: dict[str, uuid.UUID] = ach_env["slug_map"]

    user_a = await make_user("trophy_rls_alice")
    user_b = await make_user("trophy_rls_bob")
    await _seed_alice_progress(api_env, user_a.id, slug_map)

    client_b = as_principal(user_b)
    res_b = await client_b.get("/api/v1/users/me/achievements")
    assert res_b.status_code == 200
    data_b = res_b.json()
    assert data_b["summary"]["total_unlocked"] == 0
    assert data_b["summary"]["treat_score"] == 0
    assert data_b["summary"]["human_actions_total"] == 0
    assert data_b["summary"]["agent_delegated_total"] == 0
    assert data_b["summary"]["achievement_toast_mode"] == "all"
    assert data_b["summary"]["pinned_achievement_ids"] == []
    by_single_b = {m["slug"]: m for m in data_b["single_milestones"]}
    assert by_single_b["paste-jack-foiled"]["title"] == MASKED_MYSTERY_TITLE


async def test_preferences_toast_mode_and_pinned_validation(
    ach_env: dict[str, Any],
    make_user: Callable[..., Awaitable[SeededUser]],
    as_principal: Callable[..., httpx.AsyncClient],
) -> None:
    """Validate GET/PATCH /api/v1/users/me/preferences for toast mode and pinned showcase."""
    api_env: ApiEnv = ach_env["api_env"]
    slug_map: dict[str, uuid.UUID] = ach_env["slug_map"]
    seed = api_env.seed

    user = await make_user("pin_user")
    unlocked_keys = [
        "first-kanban-thrill",
        "rookie-on-the-couch",
        "night-vision-bully",
        "crazy-idea-hatcher",
    ]
    for key in unlocked_keys:
        await seed.execute(
            text(
                "INSERT INTO public.user_achievements "
                "(workspace_id, principal_id, achievement_id, trigger_channel) "
                "VALUES (:ws, :pa, :aid, 'human')"
            ),
            {"ws": api_env.workspace_id, "pa": user.id, "aid": slug_map[key]},
        )
    await seed.commit()

    client = as_principal(user)
    session_id = uuid.uuid4()
    if api_env.resolver.principal is not None:
        api_env.resolver.principal = type(api_env.resolver.principal)(
            principal_id=user.id,
            workspace_id=user.workspace_id,
            token_scopes=("user",),
            aal_level=1,
            session_id=session_id,
        )
    csrf_tok = generate_csrf_token(session_id, b"\x00" * 32)
    client.cookies.set(CSRF_COOKIE_NAME, csrf_tok)
    headers = {CSRF_HEADER_NAME: csrf_tok}

    # 1. Valid PATCH: toast mode + 3 owned pinned achievements
    three_owned = [str(slug_map[k]) for k in unlocked_keys[:3]]
    ok_res = await client.patch(
        "/api/v1/users/me/preferences",
        json={
            "achievement_toast_mode": "silent",
            "pinned_achievement_ids": three_owned,
        },
        headers=headers,
    )
    assert ok_res.status_code == 200
    ok_data = ok_res.json()
    assert ok_data["achievement_toast_mode"] == "silent"
    assert ok_data["pinned_achievement_ids"] == three_owned

    # GET verifies persistence
    get_res = await client.get("/api/v1/users/me/preferences")
    assert get_res.status_code == 200
    assert get_res.json()["achievement_toast_mode"] == "silent"
    assert get_res.json()["pinned_achievement_ids"] == three_owned

    # 2. >3 pinned IDs -> 422
    four_owned = [str(slug_map[k]) for k in unlocked_keys]
    too_many_res = await client.patch(
        "/api/v1/users/me/preferences",
        json={"pinned_achievement_ids": four_owned},
        headers=headers,
    )
    assert too_many_res.status_code == 422
    assert too_many_res.json()["code"] == "PINNED_LIMIT_EXCEEDED"

    # 3. Unowned achievement UUID -> 422
    locked_id = str(slug_map["summa-cum-doggo"])
    unowned_res = await client.patch(
        "/api/v1/users/me/preferences",
        json={"pinned_achievement_ids": [locked_id]},
        headers=headers,
    )
    assert unowned_res.status_code == 422
    assert unowned_res.json()["code"] == "ACHIEVEMENT_NOT_UNLOCKED"

    # 4. Invalid UUID string -> 422
    bad_uuid_res = await client.patch(
        "/api/v1/users/me/preferences",
        json={"pinned_achievement_ids": ["not-a-uuid"]},
        headers=headers,
    )
    assert bad_uuid_res.status_code == 422
    assert bad_uuid_res.json()["code"] == "INVALID_ACHIEVEMENT_ID"

    # 5. Duplicate UUIDs -> 422
    dup_res = await client.patch(
        "/api/v1/users/me/preferences",
        json={"pinned_achievement_ids": [three_owned[0], three_owned[0]]},
        headers=headers,
    )
    assert dup_res.status_code == 422
    assert dup_res.json()["code"] == "DUPLICATE_PINNED_ACHIEVEMENT"

    # 6. Invalid toast mode -> 422
    bad_mode_res = await client.patch(
        "/api/v1/users/me/preferences",
        json={"achievement_toast_mode": "loud_confetti"},
        headers=headers,
    )
    assert bad_mode_res.status_code == 422

    # 7. Unpin all -> 200
    clear_res = await client.patch(
        "/api/v1/users/me/preferences",
        json={"pinned_achievement_ids": [], "achievement_toast_mode": "rare_plus"},
        headers=headers,
    )
    assert clear_res.status_code == 200
    assert clear_res.json()["pinned_achievement_ids"] == []
    assert clear_res.json()["achievement_toast_mode"] == "rare_plus"


@pytest.mark.asyncio
async def test_preferences_focus_mute_toggle(
    ach_env: dict[str, Any],
    make_user: Callable[..., Awaitable[SeededUser]],
    as_principal: Callable[..., httpx.AsyncClient],
) -> None:
    """Validate focus_mute_minutes persists future mute timestamp and 0 clears it."""
    api_env: ApiEnv = ach_env["api_env"]
    user = await make_user("focus_mute_user")
    client = as_principal(user)
    session_id = uuid.uuid4()
    if api_env.resolver.principal is not None:
        api_env.resolver.principal = type(api_env.resolver.principal)(
            principal_id=user.id,
            workspace_id=user.workspace_id,
            token_scopes=("user",),
            aal_level=1,
            session_id=session_id,
        )
    csrf_tok = generate_csrf_token(session_id, b"\x00" * 32)
    client.cookies.set(CSRF_COOKIE_NAME, csrf_tok)
    headers = {CSRF_HEADER_NAME: csrf_tok}

    mute_res = await client.patch(
        "/api/v1/users/me/preferences",
        json={"focus_mute_minutes": 60},
        headers=headers,
    )
    assert mute_res.status_code == 200
    assert mute_res.json()["focus_mute_until"] is not None

    ach_muted_res = await client.get("/api/v1/users/me/achievements")
    assert ach_muted_res.status_code == 200
    assert ach_muted_res.json()["summary"]["focus_mute_until"] is not None

    unmute_res = await client.patch(
        "/api/v1/users/me/preferences",
        json={"focus_mute_minutes": 0},
        headers=headers,
    )
    assert unmute_res.status_code == 200
    assert unmute_res.json()["focus_mute_until"] is None


@pytest.mark.asyncio
async def test_profile_and_avatar_endpoints_unlock_rookie_on_the_couch(
    ach_env: dict[str, Any],
    make_user: Callable[..., Awaitable[SeededUser]],
    as_principal: Callable[..., httpx.AsyncClient],
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Verify PATCH /auth/me + PUT /auth/me/avatar unlock onboarding.profile_complete end-to-end."""
    import io  # noqa: PLC0415

    from PIL import Image  # noqa: PLC0415

    from kanban.attachments.storage import LocalFilesystemBlobStore  # noqa: PLC0415

    api_env: ApiEnv = ach_env["api_env"]
    await api_env.seed.execute(
        text(
            "UPDATE public.achievement_definitions "
            "SET metric_key = 'onboarding.profile_complete' "
            "WHERE slug = 'rookie-on-the-couch'"
        )
    )
    await api_env.seed.commit()
    asgi_app = getattr(api_env.client._transport, "app", None)  # noqa: SLF001
    if asgi_app is not None:
        asgi_app.state.attachment_blob_store = LocalFilesystemBlobStore(tmp_path)
    monkeypatch.setenv("KB_DATA_DIR", str(tmp_path))

    user = await make_user("rookie_http_user")
    client = as_principal(user)
    session_id = uuid.uuid4()
    if api_env.resolver.principal is not None:
        api_env.resolver.principal = type(api_env.resolver.principal)(
            principal_id=user.id,
            workspace_id=user.workspace_id,
            token_scopes=("user",),
            aal_level=1,
            session_id=session_id,
        )
    csrf_tok = generate_csrf_token(session_id, b"\x00" * 32)
    client.cookies.set(CSRF_COOKIE_NAME, csrf_tok)
    headers = {CSRF_HEADER_NAME: csrf_tok}

    # Step 1: PATCH profile display_name + timezone (no avatar yet -> still locked)
    patch_res = await client.patch(
        "/api/v1/auth/me",
        json={"display_name": "Rookie Tester", "timezone": "America/New_York"},
        headers=headers,
    )
    assert patch_res.status_code == 200

    mid_ach = await client.get("/api/v1/users/me/achievements")
    assert mid_ach.status_code == 200
    rookie_mid = next(
        m for m in mid_ach.json()["single_milestones"] if m["slug"] == "rookie-on-the-couch"
    )
    assert rookie_mid["unlocked"] is False

    # Step 2: PUT valid PNG avatar -> unlocks rookie-on-the-couch automatically!
    buf = io.BytesIO()
    with Image.new("RGB", (64, 64), color=(18, 92, 168)) as img:
        img.save(buf, format="PNG")
    put_res = await client.put(
        "/api/v1/auth/me/avatar",
        content=buf.getvalue(),
        headers={**headers, "Content-Type": "image/png", "X-Filename": "rookie.png"},
    )
    assert put_res.status_code == 200

    final_ach = await client.get("/api/v1/users/me/achievements")
    assert final_ach.status_code == 200
    rookie_final = next(
        m for m in final_ach.json()["single_milestones"] if m["slug"] == "rookie-on-the-couch"
    )
    assert rookie_final["unlocked"] is True


async def test_achievements_helper_edge_cases() -> None:
    """Cover edge-case branches in achievements and user_settings helpers."""
    assert _normalize_rarity("UNKNOWN") == "common"
    assert _normalize_actor_channel("INVALID") == "all"
    assert _normalize_toast_mode("INVALID") == "all"
    assert _format_timestamp(None) is None
    dt = datetime(2026, 12, 1, 12, 0, tzinfo=UTC)
    assert _format_timestamp(dt) == dt.isoformat()
    assert _format_timestamp("2026-12-01") == "2026-12-01"

    u1 = str(uuid.uuid4())
    u2 = str(uuid.uuid4())
    u3 = str(uuid.uuid4())
    u4 = str(uuid.uuid4())
    assert _parse_pinned_ids(None) == []
    assert _parse_pinned_ids("not-json") == []
    assert _parse_pinned_ids('{"not": "list"}') == []
    assert _parse_pinned_ids(json.dumps(["bad", u1, u2, u3, u4])) == [u1, u2, u3]
    assert _parse_stored_pinned_ids(None) == []
    assert _parse_stored_pinned_ids("not-json") == []
    assert _parse_stored_pinned_ids('{"not": "list"}') == []
    assert _parse_stored_pinned_ids(json.dumps(["bad", u1, u2, u3, u4])) == [u1, u2, u3]

    # Series vs single detection edge cases
    assert _is_series_group([{"series_slug": None, "slug": "x"}]) is False
    assert (
        _is_series_group(
            [{"series_slug": "s1", "slug": "s1", "tier": 1, "criteria_rule": {"is_series": True}}]
        )
        is True
    )
    assert (
        _is_series_group([{"series_slug": "s1", "slug": "s1", "tier": 1, "criteria_rule": {}}])
        is False
    )

    # Zero-threshold series item branch
    series_zero = ach_mod._build_series_item(  # noqa: SLF001
        "zero-series",
        [
            {
                "id": uuid.uuid4(),
                "slug": "zero-t1",
                "series_slug": "zero-series",
                "tier": 1,
                "title": "Zero",
                "description": "Desc",
                "rarity": "common",
                "threshold_value": 0,
                "metric_key": "m.zero",
                "actor_channel": "human",
                "category": "onboarding",
                "icon_asset_path": "/assets/meatloaf/01-first-kanban-thrill.webp",
            }
        ],
        {},
        {},
    )
    assert series_zero.progress_pct == 0.0

    # Series counter lookup for single channel and streak inflation guard (KAN-889)
    assert _compute_series_counter("m", "human", {("m", "human"): (9, 1, 2)}) == (9, 1, 2)
    assert _compute_series_counter(
        "quality.zero_defect_streak",
        "all",
        {
            ("quality.zero_defect_streak", "human"): (5, 2, 3),
            ("quality.zero_defect_streak", "agent_delegated"): (0, 0, 0),
        },
    ) == (3, 2, 3)

    # update_user_preferences when session_factory is None rejects non-empty pins
    mock_app = type("MockApp", (), {"state": type("MockState", (), {"session_factory": None})()})()
    mock_req = Request({"type": "http", "app": mock_app, "headers": []})
    p_ctx = PrincipalContext(
        principal_id=uuid.uuid4(),
        workspace_id=uuid.uuid4(),
        token_scopes=("user",),
        aal_level=1,
        session_id=uuid.uuid4(),
    )
    with pytest.raises(ProblemException) as exc_unowned:
        await update_user_preferences(
            UpdateUserPreferencesRequest(pinned_achievement_ids=[u1]),
            mock_req,
            p_ctx,
        )
    assert exc_unowned.value.code == "ACHIEVEMENT_NOT_UNLOCKED"

    # Error propagation when has_achievement_patch=True and DB column missing
    class _FakeSession:
        def __init__(self) -> None:
            self.calls = 0

        async def __aenter__(self) -> Self:
            return self

        async def __aexit__(self, *_args: object) -> None:
            return None

        def begin_nested(self) -> Self:
            return self

        async def execute(self, *_args: object, **_kwargs: object) -> object:
            self.calls += 1
            if self.calls in (2, 5):
                err_msg = "missing column"
                raise SQLAlchemyError(err_msg)
            mappings_obj = type("M", (), {"first": staticmethod(lambda: None)})
            return type(
                "FakeRes",
                (),
                {
                    "scalar_one_or_none": staticmethod(lambda: None),
                    "fetchall": staticmethod(lambda: [(uuid.UUID(u1),)]),
                    "mappings": staticmethod(mappings_obj),
                },
            )()

    class _FakeFactory:
        def session(self, _ctx: object) -> _FakeSession:
            return _FakeSession()

    fake_app = type(
        "MockApp", (), {"state": type("MockState", (), {"session_factory": _FakeFactory()})()}
    )()
    fake_req = Request({"type": "http", "app": fake_app, "headers": []})
    with pytest.raises(SQLAlchemyError):
        await update_user_preferences(
            UpdateUserPreferencesRequest(achievement_toast_mode="silent"),
            fake_req,
            p_ctx,
        )
    assert us_mod._normalize_toast_mode("bad") == "all"  # noqa: SLF001


@pytest.mark.asyncio
async def test_seed_reconciles_10k_thresholds_and_pins(
    ach_env: dict[str, Any],
    make_user: Callable[..., Awaitable[SeededUser]],
    as_principal: Callable[..., httpx.AsyncClient],
) -> None:
    """Verify startup seeding reconciles 426/100 unlocks to T2 (50) and strips stale pins."""
    api_env: ApiEnv = ach_env["api_env"]
    seed = api_env.seed

    # Clear test-seeded definitions so seed_achievement_definitions() seeds the real 76 catalog
    await seed.execute(text("DELETE FROM public.user_achievements"))
    await seed.execute(text("DELETE FROM public.achievement_definitions"))
    await seed.commit()

    # Seed old pre-KAN-831 thresholds for the 3 high-volume series first
    seeded_count = await seed_achievement_definitions(seed, reconcile_unlocks=False)
    assert seeded_count == 76
    await seed.execute(
        text(
            "UPDATE public.achievement_definitions "
            "SET threshold_value = CASE tier "
            "  WHEN 1 THEN 1 WHEN 2 THEN 10 WHEN 3 THEN 25 WHEN 4 THEN 50 WHEN 5 THEN 100 "
            "END "
            "WHERE series_slug IN ('superdog_gate_dispatch', 'agility_champion_flow')"
        )
    )
    await seed.commit()

    def_rows = (
        await seed.execute(text("SELECT id, slug FROM public.achievement_definitions"))
    ).fetchall()
    slug_to_id = {str(r[1]): r[0] for r in def_rows}

    user = await make_user("reconcile_10k_user")
    await seed.execute(
        text(
            "INSERT INTO public.user_metric_counters "
            "(workspace_id, principal_id, metric_key, actor_channel, "
            " value, current_streak, best_streak) "
            "VALUES "
            "(:ws, :pa, 'agent.delegated.transition_and_audit', 'agent_delegated', 426, 0, 0), "
            "(:ws, :pa, 'agent.delegated.create', 'agent_delegated', 600, 0, 0), "
            "(:ws, :pa, 'workflow.triggered.any', 'human', 2000, 0, 0), "
            "(:ws, :pa, 'workflow.triggered.any', 'agent_delegated', 500, 0, 0), "
            "(:ws, :pa, 'quality.zero_defect_streak', 'human', 0, 12, 12)"
        ),
        {"ws": api_env.workspace_id, "pa": user.id},
    )

    # User prematurely unlocked old T1..T5 on superdog_gate_dispatch (426 / 100) + streak T1/T2
    stale_slugs = [
        "good_boy_dispatch",
        "automated_patrol",
        "superdog_dispatch",
        "forensic_bloodhound",
        "zero_touch_overlord",
        "first_fetch_command",
        "clean_paws",
        "belly_up_bliss",
    ]
    for slug in stale_slugs:
        await seed.execute(
            text(
                "INSERT INTO public.user_achievements "
                "(workspace_id, principal_id, achievement_id, trigger_channel) "
                "VALUES (:ws, :pa, :aid, 'agent_delegated')"
            ),
            {"ws": api_env.workspace_id, "pa": user.id, "aid": slug_to_id[slug]},
        )

    # User pinned zero_touch_overlord (will be revoked) and good_boy_dispatch (remains unlocked)
    pinned_before = [
        str(slug_to_id["zero_touch_overlord"]),
        str(slug_to_id["good_boy_dispatch"]),
    ]
    await seed.execute(
        text(
            "INSERT INTO public.user_preferences "
            "(principal_id, workspace_id, achievement_toast_mode, pinned_achievement_ids) "
            "VALUES (:pa, :ws, 'all', CAST(:pinned AS jsonb))"
        ),
        {"pa": user.id, "ws": api_env.workspace_id, "pinned": json.dumps(pinned_before)},
    )
    await seed.commit()

    # Run startup seed + reconciliation against the new 10,000 scale
    assert await seed_achievement_definitions(seed) == 76
    await seed.commit()

    client = as_principal(user)
    res = await client.get("/api/v1/users/me/achievements")
    assert res.status_code == 200
    payload = res.json()

    # Stale zero_touch_overlord pin stripped; good_boy_dispatch preserved
    assert payload["summary"]["pinned_achievement_ids"] == [str(slug_to_id["good_boy_dispatch"])]

    by_series = {s["series_slug"]: s for s in payload["series_progress"]}

    # superdog_gate_dispatch at 426 reconciles from T5 (100) -> T2 (50), next_threshold=500
    dispatch = by_series["superdog_gate_dispatch"]
    assert dispatch["current_value"] == 426
    assert dispatch["highest_unlocked_tier"] == 2
    assert dispatch["next_threshold"] == 500
    assert [t["unlocked"] for t in dispatch["tiers"]] == [True, True, False, False, False]
    assert dispatch["tiers"][1]["title"] == "Automated Patrol"
    assert dispatch["tiers"][2]["title"] == MASKED_MYSTERY_TITLE

    # puppy_wrangler_commander at 600 backfills T2 (50) and T3 (500)
    wrangler = by_series["puppy_wrangler_commander"]
    assert wrangler["highest_unlocked_tier"] == 3
    assert wrangler["next_threshold"] == 2500
    assert [t["unlocked"] for t in wrangler["tiers"]] == [True, True, True, False, False]

    # agility_champion_flow ('all': 2000 human + 500 agent = 2500) backfills T1..T4
    flow = by_series["agility_champion_flow"]
    assert flow["current_value"] == 2500
    assert flow["highest_unlocked_tier"] == 4
    assert flow["next_threshold"] == 10000
    assert [t["unlocked"] for t in flow["tiers"]] == [True, True, True, True, False]

    # Streak series (value=0, best_streak=12) was NOT deleted by non-streak reconciliation
    streak = by_series["belly_up_bliss_streak"]
    assert streak["highest_unlocked_tier"] == 2
    assert [t["unlocked"] for t in streak["tiers"]] == [True, True, False, False, False]
