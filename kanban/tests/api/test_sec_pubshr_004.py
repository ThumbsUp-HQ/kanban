# Copyright 2026 Kanban Platform Contributors
# Apache-2.0 License. See LICENSE for details.
"""Security regression and boundary tests for SEC-PUBSHR-004 (KAN-817).

Verifies:
1. Authorized Happy-Path Non-Regression (Positive): shares with an effective
   issue-bearing view alongside analytics expose active (non-deleted, non-archived)
   completed points and aging WIP items with real issue keys and titles.
2. Exploit / Bypass Closure (SEC-PUBSHR-004 Negative Security Invariant): analytics-only
   shares (and shares with only analytics/docs/stickies) redact all per-issue
   identifiers (issue_key and title) across cycle_lead_time.points and
   aging_wip.active_issues while keeping aggregate telemetry and counts intact.
3. Environment & Mode Compatibility Parity: downgrading an issue-bearing+analytics share
   via PATCH /public-shares/{id} or project feature_overrides_json immediately returns
   redacted analytics with zero cross-mode cache poisoning, and upgrading back works.
4. Resource, Concurrency & Boundary Limits: deterministic identifier-free ordering,
   empty-project boundary, trials bounds (422), and disabled-analytics (404) isolation.
"""

from __future__ import annotations

from typing import TYPE_CHECKING, Any

import pytest
from sqlalchemy import text

from database.models import Issue
from kanban.services.public_share_service import clear_public_analytics_cache
from kanban.tests.security.helpers import create_registered_object, rebuild_era

if TYPE_CHECKING:
    import uuid
    from collections.abc import Awaitable, Callable

    import httpx

    from kanban.tests.api.conftest import ApiEnv, SeededUser

pytestmark = pytest.mark.committed_db


async def _enroll_totp(api_env: ApiEnv, user: SeededUser) -> None:
    """Enroll confirmed TOTP factor for AAL2 admin share governance calls."""
    await api_env.seed.execute(
        text("SELECT kb_auth.totp_enroll(:p_id, :blob, :dek, 'kek-v1')"),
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
    row = res.mappings().first()
    if row:
        await api_env.seed.execute(
            text("SELECT kb_auth.totp_confirm(:p_fid, 100)"),
            {"p_fid": row["id"]},
        )
    await api_env.seed.commit()


def _extract_token(share_resp: dict[str, Any]) -> str:
    share_path = str(share_resp["share_path"])
    assert share_path.startswith("/share/shr_")
    return share_path.removeprefix("/share/")


async def _create_share(
    client: httpx.AsyncClient,
    project_key: str,
    *,
    name: str,
    shared_views: list[str],
    default_view: str,
) -> tuple[str, str]:
    resp = await client.post(
        f"/api/v1/projects/{project_key}/public-shares",
        json={
            "name": name,
            "shared_views": shared_views,
            "default_view": default_view,
            "metadata_policy": {
                "show_descriptions": True,
                "show_fields": True,
                "show_assignees": False,
                "show_comments": False,
                "show_reactions": False,
                "show_history": False,
                "show_attachments": False,
            },
            "acknowledged_public_exposure": True,
        },
    )
    assert resp.status_code == 201
    data = resp.json()
    return str(data["id"]), _extract_token(data)


async def _seed_analytics_project(
    api_env: ApiEnv,
    admin: SeededUser,
    proj_id: uuid.UUID,
    project_key: str,
) -> dict[str, Any]:
    """Seed completed, WIP, and archived issues with distinct confidential titles."""
    started_row = (
        await api_env.seed.execute(
            text(
                "SELECT id, name FROM workflow_states "
                "WHERE project_id = :pid AND state_group = 'started' LIMIT 1"
            ),
            {"pid": proj_id},
        )
    ).one()
    st_started, started_name = started_row[0], str(started_row[1])
    st_done = (
        await api_env.seed.execute(
            text(
                "SELECT id FROM workflow_states "
                "WHERE project_id = :pid AND state_group = 'completed' LIMIT 1"
            ),
            {"pid": proj_id},
        )
    ).scalar_one()
    pr_id = (
        await api_env.seed.execute(
            text("SELECT id FROM project_priorities WHERE project_id = :pid LIMIT 1"),
            {"pid": proj_id},
        )
    ).scalar_one()

    specs = [
        ("done_1", "Launch Payment Key Rotation", st_done, False),
        ("done_2", "Migrate Billing Vault Secrets", st_done, False),
        ("wip_1", "Audit OAuth Client Rotation", st_started, False),
        ("wip_2", "Patch Production Firewall Rule", st_started, False),
        ("archived_done", "Archived Acquisition Merger", st_done, True),
    ]
    keys: dict[str, str] = {}
    titles: dict[str, str] = {}
    archived_ids: list[uuid.UUID] = []

    for idx, (slot, summary, state_id, is_archived) in enumerate(specs, start=1):
        seq = (
            await api_env.seed.execute(
                text("SELECT allocate_issue_sequence(:pid)"), {"pid": proj_id}
            )
        ).scalar_one()
        key = f"{project_key}-{seq}"
        iss_id = await create_registered_object(
            api_env.seed,
            api_env.workspace_id,
            kind="issue",
            key=key,
            title=summary,
            project_id=proj_id,
            created_by_id=admin.id,
        )
        api_env.seed.add(
            Issue(
                id=iss_id,
                workspace_id=api_env.workspace_id,
                project_id=proj_id,
                sequence_id=seq,
                summary=summary,
                description_markdown="Confidential body",
                state_id=state_id,
                priority_id=pr_id,
                created_by_id=admin.id,
                original_created_by_id=admin.id,
                ancestry_path=str(seq),
                board_rank=f"0|h0000{idx}:",
            )
        )
        keys[slot] = key
        titles[slot] = summary
        if is_archived:
            archived_ids.append(iss_id)

    await api_env.seed.flush()
    if archived_ids:
        await api_env.seed.execute(
            text("UPDATE objects SET archived_at = clock_timestamp() WHERE id = ANY(:ids)"),
            {"ids": archived_ids},
        )
    await rebuild_era(api_env.seed, api_env.workspace_id)
    await api_env.seed.commit()
    return {"keys": keys, "titles": titles, "started_state_name": started_name}


def _assert_no_confidential_identifiers(
    raw_text: str,
    seeded: dict[str, Any],
) -> None:
    for key in seeded["keys"].values():
        assert key not in raw_text
    for title in seeded["titles"].values():
        assert title not in raw_text


@pytest.mark.asyncio
async def test_case_1_and_2_analytics_only_redacts_issue_identifiers(
    api_env: ApiEnv,
    make_user: Callable[..., Awaitable[SeededUser]],
    make_project: Callable[..., Awaitable[uuid.UUID]],
    as_principal: Callable[..., httpx.AsyncClient],
) -> None:
    """Cases 1 & 2: Issue-bearing+analytics keeps real IDs; analytics-only redacts them."""
    clear_public_analytics_cache()
    admin = await make_user("pubshr4_admin", workspace_role="WORKSPACE_ADMIN")
    await _enroll_totp(api_env, admin)
    proj_id = await make_project("AN01", created_by=admin, modules_enabled=True)
    seeded = await _seed_analytics_project(api_env, admin, proj_id, "AN01")

    admin_client = as_principal(admin, aal_level=2)
    _, tok_full = await _create_share(
        admin_client,
        "AN01",
        name="List and Analytics",
        shared_views=["list", "analytics"],
        default_view="list",
    )
    _, tok_analytics_only = await _create_share(
        admin_client,
        "AN01",
        name="Analytics Only",
        shared_views=["analytics"],
        default_view="analytics",
    )
    _, tok_non_issue_mix = await _create_share(
        admin_client,
        "AN01",
        name="Docs Stickies Analytics",
        shared_views=["analytics", "project_docs", "project_stickies"],
        default_view="analytics",
    )

    api_env.resolver.principal = None

    # Case 1: issue-bearing view + analytics keeps exact non-archived keys & titles
    r_full = await api_env.client.get(
        f"/api/v1/public/shares/{tok_full}/analytics?trials=20&seed=42"
    )
    assert r_full.status_code == 200
    full_data = r_full.json()
    assert full_data["cycle_lead_time"]["total_completed_in_window"] == 2
    assert full_data["aging_wip"]["total_active_wip"] == 2
    assert {pt["issue_key"] for pt in full_data["cycle_lead_time"]["points"]} == {
        seeded["keys"]["done_1"],
        seeded["keys"]["done_2"],
    }
    assert {pt["title"] for pt in full_data["cycle_lead_time"]["points"]} == {
        seeded["titles"]["done_1"],
        seeded["titles"]["done_2"],
    }
    assert {ai["issue_key"] for ai in full_data["aging_wip"]["active_issues"]} == {
        seeded["keys"]["wip_1"],
        seeded["keys"]["wip_2"],
    }
    assert {ai["title"] for ai in full_data["aging_wip"]["active_issues"]} == {
        seeded["titles"]["wip_1"],
        seeded["titles"]["wip_2"],
    }
    assert seeded["keys"]["archived_done"] not in r_full.text
    assert seeded["titles"]["archived_done"] not in r_full.text

    # Case 2: analytics-only blocks /issues and redacts all per-issue keys & titles
    r_issues_blocked = await api_env.client.get(
        f"/api/v1/public/shares/{tok_analytics_only}/issues"
    )
    assert r_issues_blocked.status_code == 404
    assert r_issues_blocked.headers.get("referrer-policy") == "no-referrer"

    for tok in (tok_analytics_only, tok_non_issue_mix):
        r_anon = await api_env.client.get(
            f"/api/v1/public/shares/{tok}/analytics?trials=20&seed=42"
        )
        assert r_anon.status_code == 200
        assert r_anon.headers.get("cache-control") == "no-store, max-age=0"
        _assert_no_confidential_identifiers(r_anon.text, seeded)

        anon_data = r_anon.json()
        assert anon_data["project_key"] == "AN01"
        assert anon_data["cycle_lead_time"]["total_completed_in_window"] == 2
        assert anon_data["aging_wip"]["total_active_wip"] == 2
        assert (
            anon_data["cycle_lead_time"]["cycle_time_percentiles"]
            == full_data["cycle_lead_time"]["cycle_time_percentiles"]
        )
        assert (
            anon_data["monte_carlo"]["average_daily_throughput"]
            == full_data["monte_carlo"]["average_daily_throughput"]
        )

        pts = anon_data["cycle_lead_time"]["points"]
        assert [p["issue_key"] for p in pts] == ["Completed #1", "Completed #2"]
        assert all(p["title"] == "Redacted" for p in pts)

        wips = anon_data["aging_wip"]["active_issues"]
        assert [w["issue_key"] for w in wips] == ["WIP #1", "WIP #2"]
        assert all(w["title"] == "Redacted" for w in wips)
        assert all(w["state_name"] == seeded["started_state_name"] for w in wips)

    # Docs view still works cleanly alongside analytics-only redaction
    r_docs = await api_env.client.get(f"/api/v1/public/shares/{tok_non_issue_mix}/docs")
    assert r_docs.status_code == 200
    assert r_docs.json()["items"] == []


@pytest.mark.asyncio
async def test_case_3_cache_mode_isolation_and_feature_override(
    api_env: ApiEnv,
    make_user: Callable[..., Awaitable[SeededUser]],
    make_project: Callable[..., Awaitable[uuid.UUID]],
    as_principal: Callable[..., httpx.AsyncClient],
) -> None:
    """Case 3: Share PATCH / feature override prevent cross-mode analytics cache poisoning."""
    clear_public_analytics_cache()
    admin = await make_user("pubshr4_admin2", workspace_role="WORKSPACE_ADMIN")
    await _enroll_totp(api_env, admin)
    proj_id = await make_project("AN02", created_by=admin, modules_enabled=True)
    seeded = await _seed_analytics_project(api_env, admin, proj_id, "AN02")

    admin_client = as_principal(admin, aal_level=2)
    share_patch_id, tok_patch = await _create_share(
        admin_client,
        "AN02",
        name="Dynamic Patch Share",
        shared_views=["board", "analytics"],
        default_view="board",
    )
    _, tok_feat = await _create_share(
        admin_client,
        "AN02",
        name="Feature Toggle Share",
        shared_views=["board", "analytics"],
        default_view="board",
    )

    # Warm analytics cache with issue-bearing view active
    api_env.resolver.principal = None
    r_warm = await api_env.client.get(
        f"/api/v1/public/shares/{tok_patch}/analytics?trials=20&seed=99"
    )
    assert r_warm.status_code == 200
    assert seeded["keys"]["done_1"] in r_warm.text

    # Case 3a: Admin narrows share to analytics-only via PATCH; zero cache leak
    r_up = await as_principal(admin, aal_level=2).patch(
        f"/api/v1/projects/AN02/public-shares/{share_patch_id}",
        json={"shared_views": ["analytics"], "default_view": "analytics"},
    )
    assert r_up.status_code == 200

    api_env.resolver.principal = None
    r_after_patch = await api_env.client.get(
        f"/api/v1/public/shares/{tok_patch}/analytics?trials=20&seed=99"
    )
    assert r_after_patch.status_code == 200
    _assert_no_confidential_identifiers(r_after_patch.text, seeded)
    assert [p["issue_key"] for p in r_after_patch.json()["cycle_lead_time"]["points"]] == [
        "Completed #1",
        "Completed #2",
    ]

    # Cache hit on same analytics-only mode stays redacted via deep copy
    r_after_patch_hit = await api_env.client.get(
        f"/api/v1/public/shares/{tok_patch}/analytics?trials=20&seed=99"
    )
    assert r_after_patch_hit.status_code == 200
    _assert_no_confidential_identifiers(r_after_patch_hit.text, seeded)

    # Upgrade back to issue-bearing ("cycles" + "analytics") immediately restores keys
    r_readd = await as_principal(admin, aal_level=2).patch(
        f"/api/v1/projects/AN02/public-shares/{share_patch_id}",
        json={"shared_views": ["cycles", "analytics"], "default_view": "cycles"},
    )
    assert r_readd.status_code == 200

    api_env.resolver.principal = None
    r_restored = await api_env.client.get(
        f"/api/v1/public/shares/{tok_patch}/analytics?trials=20&seed=99"
    )
    assert r_restored.status_code == 200
    assert seeded["keys"]["done_1"] in r_restored.text
    assert seeded["titles"]["wip_1"] in r_restored.text

    # Case 3b: Warm cache on tok_feat, then project feature_overrides_json disables board
    r_feat_warm = await api_env.client.get(
        f"/api/v1/public/shares/{tok_feat}/analytics?trials=20&seed=99"
    )
    assert r_feat_warm.status_code == 200
    assert seeded["keys"]["wip_1"] in r_feat_warm.text

    await api_env.seed.execute(
        text(
            "UPDATE projects SET feature_overrides_json = "
            "'{\"board\": false}'::jsonb WHERE id = :pid"
        ),
        {"pid": proj_id},
    )
    await api_env.seed.commit()

    r_feat_down = await api_env.client.get(
        f"/api/v1/public/shares/{tok_feat}/analytics?trials=20&seed=99"
    )
    assert r_feat_down.status_code == 200
    _assert_no_confidential_identifiers(r_feat_down.text, seeded)


@pytest.mark.asyncio
async def test_case_4_analytics_boundaries_empty_project_and_disabled(
    api_env: ApiEnv,
    make_user: Callable[..., Awaitable[SeededUser]],
    make_project: Callable[..., Awaitable[uuid.UUID]],
    as_principal: Callable[..., httpx.AsyncClient],
) -> None:
    """Case 4: Trials bounds (422), empty-project boundary, and disabled analytics (404)."""
    clear_public_analytics_cache()
    admin = await make_user("pubshr4_admin3", workspace_role="WORKSPACE_ADMIN")
    await _enroll_totp(api_env, admin)
    await make_project("AN03", created_by=admin, modules_enabled=True)
    _, tok_empty = await _create_share(
        as_principal(admin, aal_level=2),
        "AN03",
        name="Empty Analytics Only",
        shared_views=["analytics"],
        default_view="analytics",
    )

    api_env.resolver.principal = None
    r_bad_trials = await api_env.client.get(
        f"/api/v1/public/shares/{tok_empty}/analytics?trials=5001"
    )
    assert r_bad_trials.status_code == 422

    r_empty = await api_env.client.get(
        f"/api/v1/public/shares/{tok_empty}/analytics?trials=20&seed=7"
    )
    assert r_empty.status_code == 200
    empty_data = r_empty.json()
    assert empty_data["cycle_lead_time"]["points"] == []
    assert empty_data["cycle_lead_time"]["total_completed_in_window"] == 0
    assert empty_data["aging_wip"]["active_issues"] == []
    assert empty_data["aging_wip"]["total_active_wip"] == 0

    await api_env.seed.execute(
        text(
            "UPDATE projects SET feature_overrides_json = "
            "'{\"analytics\": false}'::jsonb WHERE identifier = 'AN03'"
        )
    )
    await api_env.seed.commit()
    assert (
        await api_env.client.get(f"/api/v1/public/shares/{tok_empty}/analytics?trials=20")
    ).status_code == 404
