# Copyright 2026 Kanban Platform Contributors
# Apache-2.0 License. See LICENSE for details.
"""API tests for POST /api/v1/telemetry/metrics, Sparkle nonces, and domain hooks."""

from __future__ import annotations

import uuid
from datetime import UTC, datetime, timedelta
from typing import TYPE_CHECKING
from unittest.mock import patch

import pytest
from sqlalchemy import select

from database.models import AchievementDefinition, UserAchievement, UserMetricCounter
from database.session import RLSContext, RLSSessionFactory
from kanban.achievements.evaluator import (
    clear_achievement_listener,
    clear_boop_windows,
    mint_sparkle_nonce,
    register_achievement_listener,
)
from kanban.achievements.rules import VALID_SHORTCUT_KEYS
from kanban.api.deps import PrincipalContext
from kanban.security.ratelimit.base import RateLimitDecision
from kanban.security.ratelimit.pg import PgRateLimiter

if TYPE_CHECKING:
    from collections.abc import Awaitable, Callable

    from httpx import AsyncClient
    from sqlalchemy.ext.asyncio import AsyncEngine, AsyncSession

    from kanban.tests.api.conftest import ApiEnv, SeededUser

pytestmark = pytest.mark.committed_db


async def _seed_telemetry_defs(session: AsyncSession) -> None:
    defs = [
        ("full-read-1", "view.full_read.any", 1, "human", False),
        ("thread-read-1", "view.full_read.comment_thread", 1, "human", False),
        ("sparkle-1", "ai.assist.accepted", 1, "all", False),
        ("shortcuts-25", "ux.keyboard_shortcuts_25", 25, "human", False),
        ("dark-mode", "ux.dark_theme_enabled", 1, "human", False),
        ("boop-5", "secret.mascot_boop_5", 5, "human", True),
        ("collab-1", "collab.touch.any", 1, "all", False),
        ("paste-foiled", "security.hostile_paste_blocked", 1, "human", True),
    ]
    for slug, mkey, thresh, ch, secret in defs:
        session.add(
            AchievementDefinition(
                id=uuid.uuid4(),
                slug=slug,
                series_slug=None,
                tier=None,
                title=slug,
                description=slug,
                category="telemetry",
                rarity="common",
                icon_asset_path="/assets/meatloaf/02-sniff-test-reader.webp",
                metric_key=mkey,
                actor_channel=ch,
                threshold_value=thresh,
                is_secret=secret,
            )
        )
    await session.commit()


@pytest.mark.asyncio
async def test_telemetry_auth_batch_validation_and_rate_limit(
    api_env: ApiEnv,
    make_user: Callable[..., Awaitable[SeededUser]],
) -> None:
    """Verify 401 unauth, 422 batch > 20 / empty, and 429 rate limit on telemetry endpoint."""
    api_env.resolver.principal = None
    unauth_resp = await api_env.client.post(
        "/api/v1/telemetry/metrics",
        json={"events": [{"event_kind": "mascot_boop"}]},
    )
    assert unauth_resp.status_code == 401

    alice = await make_user("tel_alice")
    api_env.resolver.principal = PrincipalContext(
        principal_id=alice.id,
        workspace_id=alice.workspace_id,
        token_scopes=("session",),
    )

    over_resp = await api_env.client.post(
        "/api/v1/telemetry/metrics",
        json={"events": [{"event_kind": "mascot_boop"} for _ in range(21)]},
    )
    assert over_resp.status_code == 422

    empty_resp = await api_env.client.post(
        "/api/v1/telemetry/metrics",
        json={"events": []},
    )
    assert empty_resp.status_code == 422

    with patch.object(
        PgRateLimiter,
        "hit",
        return_value=RateLimitDecision(allowed=False, remaining=0, retry_after_seconds=15),
    ):
        rl_resp = await api_env.client.post(
            "/api/v1/telemetry/metrics",
            json={"events": [{"event_kind": "mascot_boop"}]},
        )
        assert rl_resp.status_code == 429
        assert rl_resp.headers.get("retry-after") == "15"

    # service_bot caller is rejected cleanly
    api_env.resolver.principal = PrincipalContext(
        principal_id=alice.id,
        workspace_id=alice.workspace_id,
        token_scopes=("agent:write",),
        is_mcp_credential=True,
        token_kind="api_key",  # noqa: S106
        owner_kind="service_bot",
    )
    bot_resp = await api_env.client.post(
        "/api/v1/telemetry/metrics",
        json={"events": [{"event_kind": "mascot_boop"}]},
    )
    assert bot_resp.status_code == 202
    assert bot_resp.json() == {"accepted": 0, "deduped": 0, "rejected": 1, "unlocked_count": 0}


@pytest.mark.asyncio
async def test_full_read_capability_view_and_revision_dedup(
    api_env: ApiEnv,
    make_user: Callable[..., Awaitable[SeededUser]],
    make_project: Callable[..., Awaitable[uuid.UUID]],
    as_principal: Callable[..., AsyncClient],
) -> None:
    """Verify full_read Capability.VIEW enforcement and (principal, object, revision) dedup."""
    await _seed_telemetry_defs(api_env.seed)
    alice = await make_user("read_alice")
    bob = await make_user("read_bob")
    await make_project("PRV", created_by=alice, roles={alice: "PROJECT_ADMIN"})

    as_principal(alice)
    issue_resp = await api_env.client.post(
        "/api/v1/projects/PRV/issues",
        json={"summary": "Private Ticket", "description_markdown": "Secret text"},
    )
    assert issue_resp.status_code == 201
    issue_id = issue_resp.json()["id"]

    comment_resp = await api_env.client.post(
        f"/api/v1/issues/{issue_id}/comments",
        json={"body_markdown": "Long thread comment"},
    )
    assert comment_resp.status_code == 201
    comment_id = comment_resp.json()["id"]

    r1 = await api_env.client.post(
        "/api/v1/telemetry/metrics",
        json={
            "events": [
                {
                    "event_kind": "full_read",
                    "object_kind": "issue",
                    "object_id": issue_id,
                    "content_revision": "rev-1",
                    "dwell_ms": 3200,
                },
                {
                    "event_kind": "full_read",
                    "object_kind": "comment",
                    "object_id": comment_id,
                    "content_revision": "c-1",
                    "dwell_ms": 2500,
                },
                {
                    "event_kind": "full_read",
                    "object_kind": "wiki",
                    "object_id": "zero-trust-service-auth-and-workload-oidc",
                    "content_revision": "w-1",
                    "dwell_ms": 2500,
                },
            ]
        },
    )
    assert r1.status_code == 202
    assert r1.json() == {"accepted": 3, "deduped": 0, "rejected": 0, "unlocked_count": 2}

    r2 = await api_env.client.post(
        "/api/v1/telemetry/metrics",
        json={
            "events": [
                {
                    "event_kind": "full_read",
                    "object_kind": "issue",
                    "object_id": issue_id,
                    "content_revision": "rev-1",
                    "dwell_ms": 3000,
                },
                {
                    "event_kind": "full_read",
                    "object_kind": "comment",
                    "object_id": comment_id,
                    "content_revision": "c-1",
                    "dwell_ms": 2500,
                },
                {
                    "event_kind": "full_read",
                    "object_kind": "wiki",
                    "object_id": "zero-trust-service-auth-and-workload-oidc",
                    "content_revision": "w-1",
                    "dwell_ms": 2500,
                },
            ]
        },
    )
    assert r2.status_code == 202
    assert r2.json()["deduped"] == 3
    assert r2.json()["accepted"] == 0

    r3 = await api_env.client.post(
        "/api/v1/telemetry/metrics",
        json={
            "events": [
                {
                    "event_kind": "full_read",
                    "object_kind": "issue",
                    "object_id": issue_id,
                    "content_revision": "rev-2",
                    "dwell_ms": 2200,
                }
            ]
        },
    )
    assert r3.status_code == 202
    assert r3.json()["accepted"] == 1

    # Invalid object IDs, fake wiki slugs, short/missing dwell, and fake shortcuts rejected cleanly
    r_bad = await api_env.client.post(
        "/api/v1/telemetry/metrics",
        json={
            "events": [
                {
                    "event_kind": "full_read",
                    "object_kind": "issue",
                    "object_id": "not-uuid",
                    "dwell_ms": 2500,
                },
                {
                    "event_kind": "full_read",
                    "object_kind": "comment",
                    "object_id": str(uuid.uuid4()),
                    "dwell_ms": 2500,
                },
                {
                    "event_kind": "full_read",
                    "object_kind": "wiki",
                    "object_id": "fake-slug-999",
                    "dwell_ms": 2500,
                },
                {
                    "event_kind": "full_read",
                    "object_kind": "issue",
                    "object_id": issue_id,
                    "content_revision": "short-dwell",
                    "dwell_ms": 500,
                },
                {
                    "event_kind": "full_read",
                    "object_kind": "issue",
                    "object_id": issue_id,
                    "content_revision": "missing-dwell",
                },
                {"event_kind": "shortcut_used", "shortcut_key": "   "},
                {"event_kind": "shortcut_used", "shortcut_key": "fake-shortcut-999"},
            ]
        },
    )
    assert r_bad.status_code == 202
    assert r_bad.json()["rejected"] == 7

    as_principal(bob)
    r_bob = await api_env.client.post(
        "/api/v1/telemetry/metrics",
        json={
            "events": [
                {
                    "event_kind": "full_read",
                    "object_kind": "issue",
                    "object_id": issue_id,
                    "content_revision": "rev-1",
                    "dwell_ms": 3000,
                },
                {
                    "event_kind": "full_read",
                    "object_kind": "comment",
                    "object_id": comment_id,
                    "content_revision": "c-1",
                    "dwell_ms": 2500,
                },
            ]
        },
    )
    assert r_bob.status_code == 202
    assert r_bob.json() == {"accepted": 0, "deduped": 0, "rejected": 2, "unlocked_count": 0}


@pytest.mark.asyncio
async def test_sparkle_nonce_single_use_shortcuts_theme_boop_and_hooks(
    api_env: ApiEnv,
    make_user: Callable[..., Awaitable[SeededUser]],
    make_project: Callable[..., Awaitable[uuid.UUID]],
    as_principal: Callable[..., AsyncClient],
    pg_worker_db: AsyncEngine,
) -> None:
    """Verify Sparkle single-use nonce, 25 shortcuts, theme_dark, mascot_boop, reaction hook."""
    clear_achievement_listener()
    register_achievement_listener()
    await _seed_telemetry_defs(api_env.seed)

    alice = await make_user("ux_alice", workspace_role="WORKSPACE_ADMIN")
    bob = await make_user("ux_bob")
    await make_project("UXP", created_by=alice, roles={alice: "PROJECT_ADMIN"})

    completion_id = str(uuid.uuid4())
    factory = RLSSessionFactory(pg_worker_db)
    async with factory.session(
        RLSContext(principal_id=alice.id, workspace_id=alice.workspace_id, aal_level=1)
    ) as nonce_sess:
        assert await mint_sparkle_nonce(nonce_sess, alice.id, completion_id) is True

    # Bob cannot consume Alice's completion_id
    as_principal(bob)
    bob_sp = await api_env.client.post(
        "/api/v1/telemetry/metrics",
        json={"events": [{"event_kind": "sparkle_accepted", "completion_id": completion_id}]},
    )
    assert bob_sp.status_code == 202
    assert bob_sp.json()["rejected"] == 1

    # Alice consumes her completion_id once -> accepted=1, unlocked=1; replay -> rejected=1
    as_principal(alice)
    alice_sp1 = await api_env.client.post(
        "/api/v1/telemetry/metrics",
        json={"events": [{"event_kind": "sparkle_accepted", "completion_id": completion_id}]},
    )
    assert alice_sp1.status_code == 202
    assert alice_sp1.json() == {"accepted": 1, "deduped": 0, "rejected": 0, "unlocked_count": 1}

    alice_sp2 = await api_env.client.post(
        "/api/v1/telemetry/metrics",
        json={"events": [{"event_kind": "sparkle_accepted", "completion_id": completion_id}]},
    )
    assert alice_sp2.status_code == 202
    assert alice_sp2.json()["rejected"] == 1

    res_theme = await api_env.client.post(
        "/api/v1/telemetry/metrics",
        json={"events": [{"event_kind": "theme_dark"}, {"event_kind": "theme_dark"}]},
    )
    assert res_theme.status_code == 202
    assert res_theme.json() == {"accepted": 1, "deduped": 1, "rejected": 0, "unlocked_count": 1}

    batch1 = [
        {"event_kind": "shortcut_used", "shortcut_key": sc}
        for sc in sorted(VALID_SHORTCUT_KEYS)[:20]
    ]
    r_sc1 = await api_env.client.post("/api/v1/telemetry/metrics", json={"events": batch1})
    assert r_sc1.status_code == 202
    assert r_sc1.json() == {"accepted": 20, "deduped": 0, "rejected": 0, "unlocked_count": 0}

    batch2 = [
        {"event_kind": "shortcut_used", "shortcut_key": min(VALID_SHORTCUT_KEYS).upper()},
        {"event_kind": "shortcut_used", "shortcut_key": sorted(VALID_SHORTCUT_KEYS)[1]},
        *[
            {"event_kind": "shortcut_used", "shortcut_key": sc}
            for sc in sorted(VALID_SHORTCUT_KEYS)[20:25]
        ],
    ]
    r_sc2 = await api_env.client.post("/api/v1/telemetry/metrics", json={"events": batch2})
    assert r_sc2.status_code == 202
    assert r_sc2.json() == {"accepted": 5, "deduped": 2, "rejected": 0, "unlocked_count": 1}

    r_boop = await api_env.client.post(
        "/api/v1/telemetry/metrics",
        json={"events": [{"event_kind": "mascot_boop"} for _ in range(5)]},
    )
    assert r_boop.status_code == 202
    assert r_boop.json() == {"accepted": 5, "deduped": 0, "rejected": 0, "unlocked_count": 1}

    issue_resp = await api_env.client.post(
        "/api/v1/projects/UXP/issues",
        json={"summary": "React Issue", "description_markdown": "React here"},
    )
    assert issue_resp.status_code == 201
    issue_id = issue_resp.json()["id"]
    c_resp = await api_env.client.post(
        f"/api/v1/issues/{issue_id}/comments",
        json={"body_markdown": "Nice!"},
    )
    assert c_resp.status_code == 201
    comment_id = c_resp.json()["id"]

    react_1 = await api_env.client.put(
        f"/api/v1/comments/{comment_id}/reactions/%F0%9F%91%8D",
    )
    assert react_1.status_code in (200, 201)
    react_2 = await api_env.client.put(
        f"/api/v1/comments/{comment_id}/reactions/%F0%9F%91%8D",
    )
    assert react_2.status_code in (200, 201)

    collab_cnt = (
        await api_env.seed.execute(
            select(UserMetricCounter.value).where(
                UserMetricCounter.principal_id == alice.id,
                UserMetricCounter.metric_key == "collab.touch.any",
            )
        )
    ).scalar_one()
    assert collab_cnt == 1

    unlocked = set(
        (
            await api_env.seed.execute(
                select(AchievementDefinition.slug)
                .join(UserAchievement, UserAchievement.achievement_id == AchievementDefinition.id)
                .where(UserAchievement.principal_id == alice.id)
            )
        )
        .scalars()
        .all()
    )
    assert {"sparkle-1", "dark-mode", "shortcuts-25", "boop-5", "collab-1"} <= unlocked


@pytest.mark.asyncio
async def test_mascot_boop_endpoint_windowed_positive_and_negative(
    api_env: ApiEnv,
    make_user: Callable[..., Awaitable[SeededUser]],
) -> None:
    """Verify telemetry endpoint enforces 5x/10s OR 20x/60s sliding window for mascot_boop."""
    clear_boop_windows()
    await _seed_telemetry_defs(api_env.seed)
    slow_bob = await make_user("boop_slow_bob")
    sustained_eve = await make_user("boop_eve")
    t0 = datetime(2026, 12, 2, 15, 0, 0, tzinfo=UTC)

    # Slow Bob sends 5 separate boops spaced 4s apart (16s total): MUST NOT unlock
    api_env.resolver.principal = PrincipalContext(
        principal_id=slow_bob.id,
        workspace_id=slow_bob.workspace_id,
        token_scopes=("session",),
    )
    for idx in range(5):
        with patch(
            "kanban.achievements.evaluator._now_utc",
            return_value=t0 + timedelta(seconds=idx * 4),
        ):
            resp = await api_env.client.post(
                "/api/v1/telemetry/metrics",
                json={"events": [{"event_kind": "mascot_boop"}]},
            )
            assert resp.status_code == 202
            assert resp.json() == {"accepted": 1, "deduped": 0, "rejected": 0, "unlocked_count": 0}

    bob_unlocked = (
        await api_env.seed.execute(
            select(UserAchievement).where(UserAchievement.principal_id == slow_bob.id)
        )
    ).scalar_one_or_none()
    assert bob_unlocked is None

    # Sustained Eve sends 20 boops spaced 2.8s apart (53.2s <= 60s, max 4 in 10s): unlocks on 20th
    api_env.resolver.principal = PrincipalContext(
        principal_id=sustained_eve.id,
        workspace_id=sustained_eve.workspace_id,
        token_scopes=("session",),
    )
    for idx in range(20):
        with patch(
            "kanban.achievements.evaluator._now_utc",
            return_value=t0 + timedelta(seconds=idx * 2.8),
        ):
            resp = await api_env.client.post(
                "/api/v1/telemetry/metrics",
                json={"events": [{"event_kind": "mascot_boop"}]},
            )
            assert resp.status_code == 202
            expected_unlock = 1 if idx == 19 else 0
            assert resp.json() == {
                "accepted": 1,
                "deduped": 0,
                "rejected": 0,
                "unlocked_count": expected_unlock,
            }

    eve_slugs = set(
        (
            await api_env.seed.execute(
                select(AchievementDefinition.slug)
                .join(UserAchievement, UserAchievement.achievement_id == AchievementDefinition.id)
                .where(UserAchievement.principal_id == sustained_eve.id)
            )
        )
        .scalars()
        .all()
    )
    assert "boop-5" in eve_slugs


@pytest.mark.asyncio
async def test_hostile_paste_http_endpoints_unlock_paste_jack_foiled(
    api_env: ApiEnv,
    make_user: Callable[..., Awaitable[SeededUser]],
    make_project: Callable[..., Awaitable[uuid.UUID]],
    as_principal: Callable[..., AsyncClient],
) -> None:
    """Verify hostile HTML/script paste through HTTP issue/comment/doc/sticky unlocks Paste-Jack."""
    clear_achievement_listener()
    register_achievement_listener()
    await _seed_telemetry_defs(api_env.seed)

    alice = await make_user("paste_alice", workspace_role="WORKSPACE_ADMIN")
    await make_project("PST", created_by=alice, roles={alice: "PROJECT_ADMIN"})
    as_principal(alice)

    hostile = '<p>Safe <script>alert(1)</script><a href="javascript:evil()">link</a></p>'
    issue_res = await api_env.client.post(
        "/api/v1/projects/PST/issues",
        json={"summary": "Hostile Paste Issue", "description_markdown": hostile},
    )
    assert issue_res.status_code == 201
    issue_id = issue_res.json()["id"]

    # Comment, doc, and sticky endpoints also sanitize and pass hostile_paste_blocked safely
    c_res = await api_env.client.post(
        f"/api/v1/issues/{issue_id}/comments",
        json={"body_markdown": hostile},
    )
    assert c_res.status_code == 201
    d_res = await api_env.client.post(
        "/api/v1/docs",
        json={"title": "Hostile Doc", "body_markdown": hostile},
    )
    assert d_res.status_code == 201
    s_res = await api_env.client.post(
        "/api/v1/projects/PST/stickies",
        json={"body_markdown": hostile, "color_token": "amber"},
    )
    assert s_res.status_code == 201

    unlocked = set(
        (
            await api_env.seed.execute(
                select(AchievementDefinition.slug)
                .join(UserAchievement, UserAchievement.achievement_id == AchievementDefinition.id)
                .where(UserAchievement.principal_id == alice.id)
            )
        )
        .scalars()
        .all()
    )
    assert "paste-foiled" in unlocked
