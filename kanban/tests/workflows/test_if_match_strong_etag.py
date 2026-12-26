# Copyright 2026 Kanban Platform Contributors
# Apache-2.0 License. See LICENSE for details.
"""Regression tests for strong If-Match ETag enforcement on TransitionEngine (KAN-914)."""

from __future__ import annotations

import hashlib
from typing import TYPE_CHECKING

import pytest

if TYPE_CHECKING:
    import uuid
    from collections.abc import Awaitable, Callable

    import httpx

    from kanban.tests.api.conftest import ApiEnv, SeededUser

pytestmark = pytest.mark.committed_db


@pytest.mark.parametrize(
    "weak_header_template",
    [
        'W/"{etag}"',
        'w/"{etag}"',
        '  W/"{etag}"  ',
        '  w/"{etag}"  ',
        "W/",
        "w/",
    ],
)
async def test_execute_transition_rejects_weak_etag_if_match(
    api_env: ApiEnv,
    make_user: Callable[..., Awaitable[SeededUser]],
    make_project: Callable[..., Awaitable[uuid.UUID]],
    as_principal: Callable[..., httpx.AsyncClient],
    weak_header_template: str,
) -> None:
    """RFC 9110 Section 13.1.1: Weak W/ and w/ ETags must fail with 412 PRECONDITION_FAILED."""
    del api_env
    admin = await make_user("weak_etag_admin", workspace_role="WORKSPACE_ADMIN")
    await make_project("WETAG", created_by=admin, roles={admin: "PROJECT_ADMIN"})
    client = as_principal(admin)

    desc = "Strong ETag transition test body"
    create_resp = await client.post(
        "/api/v1/projects/WETAG/issues",
        json={"summary": "Weak ETag Guard", "description_markdown": desc},
    )
    assert create_resp.status_code == 201
    issue_key = create_resp.json()["key"]
    composite_hex = create_resp.headers["ETag"].strip('"')
    desc_sha = hashlib.sha256(desc.encode("utf-8")).hexdigest()

    for candidate_hex in (composite_hex, desc_sha):
        weak_value = weak_header_template.format(etag=candidate_hex)
        resp = await client.post(
            f"/api/v1/issues/{issue_key}/transitions",
            json={"to_state": "In Progress"},
            headers={"If-Match": weak_value},
        )
        assert resp.status_code == 412
        body = resp.json()
        assert body["code"] == "PRECONDITION_FAILED"
        assert "Weak ETags" in body["detail"]
        assert body["current_etag"] == create_resp.headers["ETag"]


async def test_execute_transition_accepts_strong_etag_and_omitted_if_match(
    api_env: ApiEnv,
    make_user: Callable[..., Awaitable[SeededUser]],
    make_project: Callable[..., Awaitable[uuid.UUID]],
    as_principal: Callable[..., httpx.AsyncClient],
) -> None:
    """Strong composite/sha256 ETags and omitted If-Match succeed; mismatched strong ETag 412s."""
    del api_env
    admin = await make_user("strong_etag_admin", workspace_role="WORKSPACE_ADMIN")
    await make_project("SETAG", created_by=admin, roles={admin: "PROJECT_ADMIN"})
    client = as_principal(admin)

    desc = "Strong ETag happy path body"
    desc_sha = hashlib.sha256(desc.encode("utf-8")).hexdigest()
    create_resp = await client.post(
        "/api/v1/projects/SETAG/issues",
        json={"summary": "Strong ETag Pass", "description_markdown": desc},
    )
    assert create_resp.status_code == 201
    issue_key = create_resp.json()["key"]
    strong_etag = create_resp.headers["ETag"]

    # 1. Mismatched strong ETag -> 412 PRECONDITION_FAILED
    bad_resp = await client.post(
        f"/api/v1/issues/{issue_key}/transitions",
        json={"to_state": "In Progress"},
        headers={"If-Match": f'"{"0" * 64}"'},
    )
    assert bad_resp.status_code == 412
    assert bad_resp.json()["code"] == "PRECONDITION_FAILED"

    # 2. Matching strong composite ETag -> 200 OK
    ok_composite = await client.post(
        f"/api/v1/issues/{issue_key}/transitions",
        json={"to_state": "In Progress"},
        headers={"If-Match": strong_etag},
    )
    assert ok_composite.status_code == 200

    # 3. Matching uppercase strong description_sha256 ETag -> 200 OK
    ok_sha = await client.post(
        f"/api/v1/issues/{issue_key}/transitions",
        json={"to_state": "Done"},
        headers={"If-Match": f'"{desc_sha.upper()}"'},
    )
    assert ok_sha.status_code == 200

    # 4. Omitted If-Match -> 200 OK
    ok_omitted = await client.post(
        f"/api/v1/issues/{issue_key}/transitions",
        json={"to_state": "In Progress"},
    )
    assert ok_omitted.status_code == 200


@pytest.mark.parametrize(
    "invalid_header",
    [
        '""',
        '"   "',
        "",
        "*",
        '"{etag}", W/"{etag}"',
    ],
)
async def test_execute_transition_rejects_empty_wildcard_and_mixed_if_match(
    api_env: ApiEnv,
    make_user: Callable[..., Awaitable[SeededUser]],
    make_project: Callable[..., Awaitable[uuid.UUID]],
    as_principal: Callable[..., httpx.AsyncClient],
    invalid_header: str,
) -> None:
    """Empty, wildcard, and comma-separated mixed weak If-Match headers must fail with 412."""
    del api_env
    admin = await make_user("empty_etag_admin", workspace_role="WORKSPACE_ADMIN")
    await make_project("EETAG", created_by=admin, roles={admin: "PROJECT_ADMIN"})
    client = as_principal(admin)

    create_resp = await client.post(
        "/api/v1/projects/EETAG/issues",
        json={"summary": "Empty and Mixed ETag Guard"},
    )
    assert create_resp.status_code == 201
    issue_key = create_resp.json()["key"]
    strong_hex = create_resp.headers["ETag"].strip('"')

    resp = await client.post(
        f"/api/v1/issues/{issue_key}/transitions",
        json={"to_state": "In Progress"},
        headers={"If-Match": invalid_header.format(etag=strong_hex)},
    )
    assert resp.status_code == 412
    body = resp.json()
    assert body["code"] == "PRECONDITION_FAILED"
    assert body["current_etag"] == create_resp.headers["ETag"]
