# Copyright 2026 Kanban Platform Contributors
# Apache-2.0 License. See LICENSE for details.
"""Per-user project order persistence, RLS isolation, and unified sorting tests (KAN-623)."""

from __future__ import annotations

from typing import TYPE_CHECKING

import pytest
from sqlalchemy import text

if TYPE_CHECKING:
    from collections.abc import Awaitable, Callable

    import httpx

    from kanban.tests.api.conftest import ApiEnv, SeededUser

pytestmark = pytest.mark.committed_db


async def test_put_project_order_validation_dedupe_cap_and_aal1_access(
    api_env: ApiEnv,
    make_user: Callable[..., Awaitable[SeededUser]],
    as_principal: Callable[..., httpx.AsyncClient],
) -> None:
    """Any authenticated AAL1 user can save normalized project order; invalid payloads fail 422."""
    # 1. Unauthenticated caller fails 401
    api_env.resolver.principal = None
    unauth = await api_env.client.put(
        "/api/v1/users/me/project-order",
        json={"project_keys": ["KAN"]},
    )
    assert unauth.status_code == 401

    # 2. Standard AAL1 non-admin VIEWER/MEMBER succeeds
    viewer = await make_user("viewer_order", workspace_role="WORKSPACE_GUEST")
    viewer_client = as_principal(viewer, aal_level=1)

    deduped = await viewer_client.put(
        "/api/v1/users/me/project-order",
        json={"project_keys": ["KAN", "GATELAB", "KAN", "ALPHA", "GATELAB"]},
    )
    assert deduped.status_code == 200, deduped.text
    assert deduped.json() == {"project_keys": ["KAN", "GATELAB", "ALPHA"]}

    # 3. Invalid identifiers and extra fields rejected with 422
    for bad_payload in (
        {"project_keys": ["kan"]},
        {"project_keys": ["K"]},
        {"project_keys": ["TOOLONGKEY123"]},
        {"project_keys": ["KAN-1"]},
        {"project_keys": [""]},
        {"project_keys": ["KAN"], "extra_field": True},
        {"project_keys": [f"K{i:04d}" for i in range(2001)]},
    ):
        resp = await viewer_client.put("/api/v1/users/me/project-order", json=bad_payload)
        assert resp.status_code == 422, f"Expected 422 for {bad_payload}, got {resp.status_code}"

    # 4. More than 500 unique valid keys is capped at 500 preserving order
    many_keys = [f"P{i:04d}" for i in range(525)]
    capped = await viewer_client.put(
        "/api/v1/users/me/project-order",
        json={"project_keys": many_keys},
    )
    assert capped.status_code == 200, capped.text
    capped_keys = capped.json()["project_keys"]
    assert len(capped_keys) == 500
    assert capped_keys == many_keys[:500]

    # 5. Empty list resets order cleanly
    reset = await viewer_client.put(
        "/api/v1/users/me/project-order",
        json={"project_keys": []},
    )
    assert reset.status_code == 200
    assert reset.json() == {"project_keys": []}


async def test_per_user_rls_isolation_sorting_and_cursor_pagination(  # noqa: PLR0915
    api_env: ApiEnv,
    make_user: Callable[..., Awaitable[SeededUser]],
    as_principal: Callable[..., httpx.AsyncClient],
) -> None:
    """User A and User B keep independent project orders across list, autocomplete, and cursors."""
    from kanban.tests.security.helpers import (  # noqa: PLC0415
        add_role_binding,
        create_project,
        rebuild_era,
    )

    user_a = await make_user("order_user_a", workspace_role="WORKSPACE_ADMIN")
    user_b = await make_user("order_user_b", workspace_role="WORKSPACE_MEMBER")

    # Seed projects where name order and identifier order differ slightly for fallback verification
    seeded = [
        ("AAA", "Delta Project"),
        ("GATELAB", "Alpha Gate Lab"),
        ("KAN", "Kanban Platform"),
        ("ZZZ", "Beta Zeta"),
    ]
    project_ids = []
    for ident, name in seeded:
        pid = await create_project(
            api_env.seed,
            api_env.workspace_id,
            identifier=ident,
            name=name,
            created_by_id=user_a.id,
        )
        project_ids.append(pid)
        await add_role_binding(
            api_env.seed,
            api_env.workspace_id,
            user_b.id,
            role="VIEWER",
            scope_type="project",
            project_id=pid,
        )
    await rebuild_era(api_env.seed, api_env.workspace_id)
    await api_env.seed.commit()

    # Pre-seed user_a timezone to verify upsert preserves other user_preferences columns
    await api_env.seed.execute(
        text(
            "INSERT INTO public.user_preferences (principal_id, workspace_id, timezone) "
            "VALUES (:pid, :ws, 'America/Chicago')"
        ),
        {"pid": user_a.id, "ws": api_env.workspace_id},
    )
    await api_env.seed.commit()

    # 1. Default ordering before custom order
    client_a = as_principal(user_a)
    list_default = (await client_a.get("/api/v1/projects")).json()
    assert [p["identifier"] for p in list_default["items"]] == ["AAA", "GATELAB", "KAN", "ZZZ"]

    auto_default = (await client_a.get("/api/v1/projects/autocomplete")).json()
    # Fallback on autocomplete is name ASC, identifier ASC: Alpha Gate Lab, Beta Zeta, Delta, Kanban
    assert [p["identifier"] for p in auto_default["items"]] == ["GATELAB", "ZZZ", "AAA", "KAN"]

    # 2. User A puts KAN #1, ZZZ #2 (plus a stale/nonexistent key GHOST that must be ignored)
    put_a = await client_a.put(
        "/api/v1/users/me/project-order",
        json={"project_keys": ["GHOST", "KAN", "ZZZ"]},
    )
    assert put_a.status_code == 200
    assert put_a.json() == {"project_keys": ["GHOST", "KAN", "ZZZ"]}

    # Verify timezone was preserved on upsert
    tz_val = (
        await api_env.seed.execute(
            text("SELECT timezone FROM public.user_preferences WHERE principal_id = :pid"),
            {"pid": user_a.id},
        )
    ).scalar_one()
    assert tz_val == "America/Chicago"

    # 3. User B puts GATELAB #1, AAA #2
    client_b = as_principal(user_b)
    put_b = await client_b.put(
        "/api/v1/users/me/project-order",
        json={"project_keys": ["GATELAB", "AAA"]},
    )
    assert put_b.status_code == 200
    assert put_b.json() == {"project_keys": ["GATELAB", "AAA"]}

    # 4. User A sees KAN, ZZZ first, then unranked NULLS LAST in fallback order
    client_a = as_principal(user_a)
    list_a = (await client_a.get("/api/v1/projects")).json()
    assert [p["identifier"] for p in list_a["items"]] == ["KAN", "ZZZ", "AAA", "GATELAB"]

    auto_a = (await client_a.get("/api/v1/projects/autocomplete")).json()
    # Ranked: KAN, ZZZ; Unranked by name ASC: Alpha Gate Lab (GATELAB), Delta Project (AAA)
    assert [p["identifier"] for p in auto_a["items"]] == ["KAN", "ZZZ", "GATELAB", "AAA"]

    # 5. User B sees GATELAB, AAA first, completely isolated from User A
    client_b = as_principal(user_b)
    list_b = (await client_b.get("/api/v1/projects")).json()
    assert [p["identifier"] for p in list_b["items"]] == ["GATELAB", "AAA", "KAN", "ZZZ"]

    auto_b = (await client_b.get("/api/v1/projects/autocomplete")).json()
    # Ranked: GATELAB, AAA; Unranked by name ASC: Beta Zeta (ZZZ), Kanban Platform (KAN)
    assert [p["identifier"] for p in auto_b["items"]] == ["GATELAB", "AAA", "ZZZ", "KAN"]

    # 6. Newly created project appears NULLS LAST in fallback order
    client_a = as_principal(user_a)
    created_new = await client_a.post(
        "/api/v1/projects",
        json={"identifier": "MID1", "name": "Middle Project"},
    )
    assert created_new.status_code == 201

    list_a_with_new = (await client_a.get("/api/v1/projects")).json()
    assert [p["identifier"] for p in list_a_with_new["items"]] == [
        "KAN",
        "ZZZ",
        "AAA",
        "GATELAB",
        "MID1",
    ]

    # 7. Backward-compatible keyset cursor pagination traverses custom order cleanly across pages
    collected: list[str] = []
    cursor: str | None = None
    pages = 0
    while True:
        params: dict[str, str | int] = {"limit": 2}
        if cursor is not None:
            params["cursor"] = cursor
        page = (await client_a.get("/api/v1/projects", params=params)).json()
        collected.extend(p["identifier"] for p in page["items"])
        cursor = page["next_cursor"]
        pages += 1
        if cursor is None:
            break
    assert pages == 3
    assert collected == ["KAN", "ZZZ", "AAA", "GATELAB", "MID1"]

    # 8. Autocomplete search filter respects caller's custom order among matching projects
    auto_a_filtered = (
        await client_a.get("/api/v1/projects/autocomplete", params={"q": "a"})
    ).json()
    # Matching 'a': KAN (Kanban), ZZZ (Beta Zeta), GATELAB (Alpha Gate Lab), AAA (Delta)
    assert [p["identifier"] for p in auto_a_filtered["items"]] == ["KAN", "ZZZ", "GATELAB", "AAA"]
