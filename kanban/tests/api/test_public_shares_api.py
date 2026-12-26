# Copyright 2026 Kanban Platform Contributors
# Apache-2.0 License. See LICENSE for details.
"""End-to-end API tests for hardened multi-preset project public shares (KAN-604)."""

from __future__ import annotations

import base64
import hashlib
import uuid
from datetime import UTC, datetime, timedelta
from typing import TYPE_CHECKING, Any

import pytest
from sqlalchemy import text

from database.models import (
    Attachment,
    CommentReaction,
    CustomFieldDefinition,
    CustomFieldValue,
    Cycle,
    Doc,
    Issue,
    IssueAssignee,
    IssueComment,
    IssueCustomFieldValue,
    IssueLabel,
    IssueModule,
    Module,
    ObjectKind,
    Page,
    Project,
    ProjectLabel,
    Sticky,
    View,
    ViewLayout,
)
from kanban.api.v1.schemas.public_share import MAX_ACTIVE_SHARES_PER_PROJECT
from kanban.attachments.storage import LocalFilesystemBlobStore
from kanban.security.permissions import Capability
from kanban.services.activity import ActivityEventType, record_activity
from kanban.services.public_share_service import (
    REDACTED_ACTOR_NAME,
)
from kanban.tests.security.helpers import (
    add_acl_entry,
    create_registered_object,
    rebuild_era,
)

if TYPE_CHECKING:
    from collections.abc import Awaitable, Callable
    from pathlib import Path

    import httpx

    from kanban.tests.api.conftest import ApiEnv, SeededUser

pytestmark = pytest.mark.committed_db

_TINY_PNG = base64.b64decode(
    "iVBORw0KGgoAAAANSUhEUgAAAAEAAAABCAYAAAAfFcSJAAAADUlEQVR42mNk+M9QDwADhgGAWjR9awAAAABJRU5ErkJggg=="
)


async def _enroll_totp(api_env: ApiEnv, user: SeededUser) -> None:
    """Seed a confirmed TOTP factor so require_admin_aal2 accepts AAL2 sessions."""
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


def _assert_public_headers(resp: httpx.Response) -> None:
    assert resp.headers.get("referrer-policy") == "no-referrer"
    assert resp.headers.get("cache-control") == "no-store, max-age=0"
    assert resp.headers.get("x-robots-tag") == "noindex, nofollow, noarchive"


def _extract_token(share_resp: dict[str, Any]) -> str:
    share_path = str(share_resp["share_path"])
    assert share_path.startswith("/share/shr_")
    return share_path.removeprefix("/share/")


@pytest.mark.asyncio
async def test_admin_governance_split_lifecycle_limits_and_audit(  # noqa: PLR0915
    api_env: ApiEnv,
    make_user: Callable[..., Awaitable[SeededUser]],
    make_project: Callable[..., Awaitable[uuid.UUID]],
    as_principal: Callable[..., httpx.AsyncClient],
) -> None:
    """Verify Workspace-Admin AAL2 create/patch/rotate vs Project-Admin AAL1 read/revoke."""
    ws_admin = await make_user("ps_ws_admin", workspace_role="WORKSPACE_ADMIN")
    proj_admin = await make_user("ps_proj_admin")
    member = await make_user("ps_member")
    await _enroll_totp(api_env, ws_admin)
    await _enroll_totp(api_env, proj_admin)

    proj_id = await make_project(
        "PUBA",
        created_by=ws_admin,
        roles={proj_admin: "PROJECT_ADMIN", member: "MEMBER"},
    )

    valid_payload: dict[str, Any] = {
        "name": "External Roadmap",
        "description": "Internal note: shared with beta partners only",
        "shared_views": ["board", "list", "cycles"],
        "default_view": "board",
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
    }

    # 1. WORKSPACE_ADMIN at AAL1 rejected with 403 AAL2_REQUIRED
    r_aal1 = await as_principal(ws_admin, aal_level=1).post(
        "/api/v1/projects/PUBA/public-shares", json=valid_payload
    )
    assert r_aal1.status_code == 403
    assert r_aal1.json()["code"] == "AAL2_REQUIRED"

    # 2. Non-workspace PROJECT_ADMIN rejected from create even at AAL2
    r_pa_create = await as_principal(proj_admin, aal_level=2).post(
        "/api/v1/projects/PUBA/public-shares", json=valid_payload
    )
    assert r_pa_create.status_code == 403

    # 3. Regular member rejected from listing
    r_mem_list = await as_principal(member, aal_level=1).get("/api/v1/projects/PUBA/public-shares")
    assert r_mem_list.status_code == 403

    # 4. Validation errors (422): missing ack, bad default_view, reactions w/o comments
    bad_ack = {**valid_payload, "acknowledged_public_exposure": False}
    assert (
        await as_principal(ws_admin, aal_level=2).post(
            "/api/v1/projects/PUBA/public-shares", json=bad_ack
        )
    ).status_code == 422

    bad_default = {**valid_payload, "default_view": "analytics"}
    assert (
        await as_principal(ws_admin, aal_level=2).post(
            "/api/v1/projects/PUBA/public-shares", json=bad_default
        )
    ).status_code == 422

    bad_reactions = {
        **valid_payload,
        "metadata_policy": {
            **valid_payload["metadata_policy"],
            "show_comments": False,
            "show_reactions": True,
        },
    }
    assert (
        await as_principal(ws_admin, aal_level=2).post(
            "/api/v1/projects/PUBA/public-shares", json=bad_reactions
        )
    ).status_code == 422

    # 5. WORKSPACE_ADMIN with AAL2 creates share cleanly (201)
    r_create = await as_principal(ws_admin, aal_level=2).post(
        "/api/v1/projects/PUBA/public-shares", json=valid_payload
    )
    assert r_create.status_code == 201
    created = r_create.json()
    share_id = created["id"]
    token_v1 = _extract_token(created)
    assert created["share_url"].endswith(f"/share/{token_v1}")
    assert created["is_revoked"] is False
    assert created["description"] == "Internal note: shared with beta partners only"

    # 6. Duplicate active name (case-insensitive) -> 409 SHARE_NAME_CONFLICT
    dup_payload = {**valid_payload, "name": "external roadmap"}
    r_dup = await as_principal(ws_admin, aal_level=2).post(
        "/api/v1/projects/PUBA/public-shares", json=dup_payload
    )
    assert r_dup.status_code == 409
    assert r_dup.json()["code"] == "SHARE_NAME_CONFLICT"

    # 7. PROJECT_ADMIN at AAL1 CAN list & inspect metadata (share_url/share_path redacted);
    #    at verified AAL2, PROJECT_ADMIN receives unsealed share_url/share_path (SEC-PUBSHR-005).
    r_pa_list_aal1 = await as_principal(proj_admin, aal_level=1).get(
        "/api/v1/projects/PUBA/public-shares"
    )
    assert r_pa_list_aal1.status_code == 200
    assert r_pa_list_aal1.json()["active_count"] == 1
    assert r_pa_list_aal1.json()["items"][0]["share_url"] is None
    assert r_pa_list_aal1.json()["items"][0]["share_path"] is None
    assert "shr_" not in r_pa_list_aal1.text

    r_pa_get_aal1 = await as_principal(proj_admin, aal_level=1).get(
        f"/api/v1/projects/PUBA/public-shares/{share_id}"
    )
    assert r_pa_get_aal1.status_code == 200
    assert r_pa_get_aal1.json()["id"] == share_id
    assert r_pa_get_aal1.json()["share_url"] is None
    assert r_pa_get_aal1.json()["share_path"] is None

    r_pa_list_aal2 = await as_principal(proj_admin, aal_level=2).get(
        "/api/v1/projects/PUBA/public-shares"
    )
    assert r_pa_list_aal2.status_code == 200
    assert r_pa_list_aal2.json()["active_count"] == 1
    assert r_pa_list_aal2.json()["items"][0]["share_url"] == created["share_url"]
    assert r_pa_list_aal2.json()["items"][0]["share_path"] == created["share_path"]

    r_pa_get_aal2 = await as_principal(proj_admin, aal_level=2).get(
        f"/api/v1/projects/PUBA/public-shares/{share_id}"
    )
    assert r_pa_get_aal2.status_code == 200
    assert r_pa_get_aal2.json()["id"] == share_id
    assert r_pa_get_aal2.json()["share_url"] == created["share_url"]

    # 8. PROJECT_ADMIN CANNOT PATCH or ROTATE even at AAL2 (403)
    assert (
        await as_principal(proj_admin, aal_level=2).patch(
            f"/api/v1/projects/PUBA/public-shares/{share_id}",
            json={"name": "Hijacked Name"},
        )
    ).status_code == 403
    assert (
        await as_principal(proj_admin, aal_level=2).post(
            f"/api/v1/projects/PUBA/public-shares/{share_id}/rotate"
        )
    ).status_code == 403

    # 9. WORKSPACE_ADMIN with AAL2 updates share & validates patch invariants
    assert (
        await as_principal(ws_admin, aal_level=2).patch(
            f"/api/v1/projects/PUBA/public-shares/{share_id}",
            json={"default_view": "analytics"},
        )
    ).status_code == 422

    assert (
        await as_principal(ws_admin, aal_level=2).patch(
            f"/api/v1/projects/PUBA/public-shares/{share_id}",
            json={"metadata_policy": {"show_reactions": True}},
        )
    ).status_code == 422

    r_patch = await as_principal(ws_admin, aal_level=2).patch(
        f"/api/v1/projects/PUBA/public-shares/{share_id}",
        json={
            "name": "External Roadmap v2",
            "default_view": "list",
            "metadata_policy": {"show_comments": True, "show_reactions": True},
        },
    )
    assert r_patch.status_code == 200
    assert r_patch.json()["name"] == "External Roadmap v2"
    assert r_patch.json()["default_view"] == "list"
    assert r_patch.json()["metadata_policy"]["show_reactions"] is True

    # 10. WORKSPACE_ADMIN with AAL2 rotates token -> old token immediately 404, new token works
    r_rot = await as_principal(ws_admin, aal_level=2).post(
        f"/api/v1/projects/PUBA/public-shares/{share_id}/rotate"
    )
    assert r_rot.status_code == 200
    token_v2 = _extract_token(r_rot.json())
    assert token_v2 != token_v1

    api_env.resolver.principal = None
    r_old_pub = await api_env.client.get(f"/api/v1/public/shares/{token_v1}")
    assert r_old_pub.status_code == 404
    _assert_public_headers(r_old_pub)

    r_new_pub = await api_env.client.get(f"/api/v1/public/shares/{token_v2}")
    assert r_new_pub.status_code == 200
    _assert_public_headers(r_new_pub)
    assert r_new_pub.json()["share_name"] == "External Roadmap v2"
    assert "description" not in r_new_pub.json()

    # 11. PROJECT_ADMIN at AAL1 permanently revokes the share
    r_rev = await as_principal(proj_admin, aal_level=1).post(
        f"/api/v1/projects/PUBA/public-shares/{share_id}/revoke"
    )
    assert r_rev.status_code == 200
    rev_data = r_rev.json()
    assert rev_data["is_revoked"] is True
    assert rev_data["share_url"] is None
    assert rev_data["share_path"] is None

    # Revoked token immediately returns 404
    api_env.resolver.principal = None
    assert (await api_env.client.get(f"/api/v1/public/shares/{token_v2}")).status_code == 404

    # PATCH and ROTATE on revoked share -> 409 SHARE_REVOKED
    assert (
        await as_principal(ws_admin, aal_level=2).patch(
            f"/api/v1/projects/PUBA/public-shares/{share_id}",
            json={"name": "Cannot Edit Revoked"},
        )
    ).status_code == 409
    assert (
        await as_principal(ws_admin, aal_level=2).post(
            f"/api/v1/projects/PUBA/public-shares/{share_id}/rotate"
        )
    ).status_code == 409

    # include_revoked=true returns revoked row with share_url=None (never unsealed)
    r_list_rev = await as_principal(proj_admin, aal_level=1).get(
        "/api/v1/projects/PUBA/public-shares?include_revoked=true"
    )
    assert r_list_rev.status_code == 200
    assert r_list_rev.json()["active_count"] == 0
    assert len(r_list_rev.json()["items"]) == 1
    assert r_list_rev.json()["items"][0]["share_url"] is None

    # 12. Creating up to 25 active shares succeeds (reusing revoked name allowed!); 26th -> 409
    for idx in range(MAX_ACTIVE_SHARES_PER_PROJECT):
        name = "External Roadmap v2" if idx == 0 else f"Preset #{idx + 1}"
        resp_i = await as_principal(ws_admin, aal_level=2).post(
            "/api/v1/projects/PUBA/public-shares",
            json={**valid_payload, "name": name},
        )
        assert resp_i.status_code == 201, f"Failed at share {idx + 1}: {resp_i.text}"

    r_cap = await as_principal(ws_admin, aal_level=2).post(
        "/api/v1/projects/PUBA/public-shares",
        json={**valid_payload, "name": "Preset #26 Over Cap"},
    )
    assert r_cap.status_code == 409
    assert r_cap.json()["code"] == "SHARE_LIMIT_REACHED"

    # 13. PROJECT_ADMIN at AAL1 revokes all 25 active shares via /revoke-all
    r_rev_all = await as_principal(proj_admin, aal_level=1).post(
        "/api/v1/projects/PUBA/public-shares/revoke-all"
    )
    assert r_rev_all.status_code == 200
    assert r_rev_all.json()["revoked_count"] == MAX_ACTIVE_SHARES_PER_PROJECT

    # 14. Verify activity audit events emitted and ZERO raw shr_ tokens leaked in activity_records
    events = (
        await api_env.seed.execute(
            text(
                "SELECT event_type, payload::text FROM activity_records "
                "WHERE object_id = :pid AND event_type LIKE 'PROJECT_PUBLIC_SHARE_%'"
            ),
            {"pid": proj_id},
        )
    ).all()
    event_types = {r[0] for r in events}
    assert {
        "PROJECT_PUBLIC_SHARE_CREATED",
        "PROJECT_PUBLIC_SHARE_UPDATED",
        "PROJECT_PUBLIC_SHARE_ROTATED",
        "PROJECT_PUBLIC_SHARE_REVOKED",
    }.issubset(event_types)
    for _, payload_txt in events:
        assert "shr_" not in payload_txt


@pytest.mark.asyncio
async def test_public_endpoints_policy_toggles_scoping_and_attachments(  # noqa: PLR0915
    api_env: ApiEnv,
    make_user: Callable[..., Awaitable[SeededUser]],
    make_project: Callable[..., Awaitable[uuid.UUID]],
    as_principal: Callable[..., httpx.AsyncClient],
    tmp_path: Path,
) -> None:
    """Verify all /api/v1/public/shares/{token}/* endpoints, policy scrubbing, and containment."""
    ws_admin = await make_user("pub_owner", workspace_role="WORKSPACE_ADMIN")
    dev_user = await make_user("alice_dev", workspace_role="WORKSPACE_MEMBER")
    await _enroll_totp(api_env, ws_admin)

    proj_id = await make_project(
        "ROAD",
        created_by=ws_admin,
        roles={dev_user: "MEMBER"},
        modules_enabled=True,
    )
    other_proj_id = await make_project("PRIV", created_by=ws_admin)

    # Configure isolated blob store on app state
    blob_store = LocalFilesystemBlobStore(tmp_path / "attachments")
    app = api_env.client._transport.app  # type: ignore[attr-defined]  # noqa: SLF001
    app.state.attachment_blob_store = blob_store

    # Store project icon image
    icon_key, icon_sha = blob_store.store(_TINY_PNG)
    proj_obj = await api_env.seed.get(Project, proj_id)
    assert proj_obj is not None
    proj_obj.description_markdown = "Public roadmap project"
    proj_obj.icon_type = "image"
    proj_obj.icon_storage_key = icon_key
    proj_obj.icon_content_type = "image/png"
    proj_obj.icon_sha256 = icon_sha

    # Fetch default state & priority
    st_rows = (
        await api_env.seed.execute(
            text(
                "SELECT id, name, state_group FROM workflow_states "
                "WHERE project_id = :pid ORDER BY sort_order ASC"
            ),
            {"pid": proj_id},
        )
    ).all()
    default_state_id = st_rows[0][0]
    done_state_id = next((r[0] for r in st_rows if r[2] == "completed"), st_rows[-1][0])

    pr_rows = (
        await api_env.seed.execute(
            text(
                "SELECT id, slug FROM project_priorities "
                "WHERE project_id = :pid ORDER BY sort_order ASC"
            ),
            {"pid": proj_id},
        )
    ).all()
    default_priority_id = pr_rows[0][0]
    other_priority_id = pr_rows[-1][0]

    # Seed Label, Cycle, Module, Editable + Scripted Custom Fields
    lbl = ProjectLabel(
        workspace_id=api_env.workspace_id,
        project_id=proj_id,
        name="feature",
        color_hex="#3b82f6",
    )
    api_env.seed.add(lbl)
    await api_env.seed.flush()

    cycle_id = await create_registered_object(
        api_env.seed,
        api_env.workspace_id,
        kind="cycle",
        key="ROAD/cycles/sprint-1",
        title="Sprint 1",
        project_id=proj_id,
        created_by_id=ws_admin.id,
    )
    api_env.seed.add(
        Cycle(
            id=cycle_id,
            workspace_id=api_env.workspace_id,
            project_id=proj_id,
            name="Sprint 1",
            status="active",
        )
    )

    mod_id = await create_registered_object(
        api_env.seed,
        api_env.workspace_id,
        kind="module",
        key="ROAD/modules/core",
        title="Core Module",
        project_id=proj_id,
        created_by_id=ws_admin.id,
    )
    api_env.seed.add(
        Module(
            id=mod_id,
            workspace_id=api_env.workspace_id,
            project_id=proj_id,
            name="Core Module",
            description_markdown="Core module details",
            lead_principal_id=dev_user.id,
            status="in_progress",
        )
    )
    await api_env.seed.flush()

    # Seed active issue + soft-deleted issue + ACL-denied issue
    async def _create_issue(  # noqa: PLR0913
        p_id: uuid.UUID,
        key: str,
        summary: str,
        desc: str,
        *,
        st_id: uuid.UUID = default_state_id,
        pr_id: uuid.UUID = default_priority_id,
        c_id: uuid.UUID | None = None,
        deleted: bool = False,
    ) -> uuid.UUID:
        seq = (
            await api_env.seed.execute(
                text("SELECT allocate_issue_sequence(:pid)"),
                {"pid": p_id},
            )
        ).scalar_one()
        oid = await create_registered_object(
            api_env.seed,
            api_env.workspace_id,
            kind="issue",
            key=key,
            title=summary,
            project_id=p_id,
            created_by_id=ws_admin.id,
        )
        api_env.seed.add(
            Issue(
                id=oid,
                workspace_id=api_env.workspace_id,
                project_id=p_id,
                sequence_id=seq,
                summary=summary,
                description_markdown=desc,
                state_id=st_id,
                priority_id=pr_id,
                created_by_id=ws_admin.id,
                original_created_by_id=ws_admin.id,
                cycle_id=c_id,
                ancestry_path=str(seq),
                board_rank=f"0|h{seq:05d}:",
            )
        )
        await api_env.seed.flush()
        if deleted:
            await api_env.seed.execute(
                text("UPDATE objects SET deleted_at = clock_timestamp() WHERE id = :oid"),
                {"oid": oid},
            )
        return oid

    # Store attachments
    att_key, att_sha = blob_store.store(_TINY_PNG)
    att_id = uuid.uuid4()
    other_att_id = uuid.uuid4()
    orphan_att_id = uuid.uuid4()

    iss_id = await _create_issue(
        proj_id,
        "ROAD-1",
        "Ship Public Share",
        f"Details here ![diagram](attachment://att_{att_id}) end.",
        c_id=cycle_id,
    )
    iss_deleted_id = await _create_issue(
        proj_id,
        "ROAD-2",
        "Deleted Secret Issue",
        "Should never appear",
        deleted=True,
    )
    iss_denied_id = await _create_issue(
        proj_id,
        "ROAD-3",
        "DENY ACL Issue",
        "Should never appear",
    )

    api_env.seed.add(
        Attachment(
            id=att_id,
            workspace_id=api_env.workspace_id,
            project_id=proj_id,
            issue_id=iss_id,
            uploaded_by_id=ws_admin.id,
            original_filename="diagram.png",
            content_type="image/png",
            byte_size=len(_TINY_PNG),
            blob_sha256=att_sha,
            storage_key=att_key,
        )
    )
    api_env.seed.add(
        Attachment(
            id=other_att_id,
            workspace_id=api_env.workspace_id,
            project_id=other_proj_id,
            issue_id=None,
            owner_object_id=other_proj_id,
            owner_object_type=ObjectKind.PROJECT,
            uploaded_by_id=ws_admin.id,
            original_filename="secret.png",
            content_type="image/png",
            byte_size=len(_TINY_PNG),
            blob_sha256=att_sha,
            storage_key=att_key,
        )
    )
    api_env.seed.add(
        Attachment(
            id=orphan_att_id,
            workspace_id=api_env.workspace_id,
            project_id=proj_id,
            issue_id=None,
            owner_object_id=proj_id,
            owner_object_type=ObjectKind.PROJECT,
            uploaded_by_id=ws_admin.id,
            original_filename="orphan.png",
            content_type="image/png",
            byte_size=len(_TINY_PNG),
            blob_sha256=att_sha,
            storage_key=att_key,
        )
    )

    # Labels, modules, assignees on ROAD-1
    api_env.seed.add(
        IssueLabel(workspace_id=api_env.workspace_id, issue_id=iss_id, label_id=lbl.id)
    )
    api_env.seed.add(
        IssueModule(workspace_id=api_env.workspace_id, issue_id=iss_id, module_id=mod_id)
    )
    api_env.seed.add(
        IssueAssignee(
            workspace_id=api_env.workspace_id,
            issue_id=iss_id,
            principal_id=dev_user.id,
        )
    )

    # Editable AND Scripted custom fields on ROAD-1 (only editable may ever appear!)
    editable_def = CustomFieldDefinition(
        workspace_id=api_env.workspace_id,
        project_id=proj_id,
        slug="release-url",
        name="Release URL",
        field_kind="editable",
        tier=None,
        output_format="url",
        output_format_metadata={},
        script_source=None,
        manifest_sha256=hashlib.sha256(b"editable:release-url").digest(),
        created_by_id=ws_admin.id,
    )
    scripted_def = CustomFieldDefinition(
        workspace_id=api_env.workspace_id,
        project_id=proj_id,
        slug="internal-score",
        name="Internal Scripted Score",
        field_kind="scripted",
        tier="wasm",
        output_format="number",
        output_format_metadata={},
        script_source="return 99;",
        manifest_sha256=hashlib.sha256(b"scripted:internal-score").digest(),
        created_by_id=ws_admin.id,
    )
    api_env.seed.add_all([editable_def, scripted_def])
    await api_env.seed.flush()

    api_env.seed.add(
        IssueCustomFieldValue(
            workspace_id=api_env.workspace_id,
            project_id=proj_id,
            issue_id=iss_id,
            field_id=editable_def.id,
            value_json="https://example.org/release",
            updated_by_id=ws_admin.id,
        )
    )
    api_env.seed.add(
        CustomFieldValue(
            workspace_id=api_env.workspace_id,
            project_id=proj_id,
            issue_id=iss_id,
            field_id=scripted_def.id,
            script_version=1,
            user_access_hash=b"",
            value_json=999999,
            last_latency_ms=5,
            expires_at=datetime.now(UTC) + timedelta(hours=1),
        )
    )

    # Comment + Reaction on ROAD-1
    comment = IssueComment(
        workspace_id=api_env.workspace_id,
        issue_id=iss_id,
        author_id=dev_user.id,
        body_markdown=f"Looks great! ![cimg](attachment://att_{att_id})",
    )
    api_env.seed.add(comment)
    await api_env.seed.flush()
    api_env.seed.add(CommentReaction(comment_id=comment.id, principal_id=ws_admin.id, emoji="👍"))
    api_env.seed.add(CommentReaction(comment_id=comment.id, principal_id=dev_user.id, emoji="👍"))

    # Activity history on ROAD-1: allowlisted + forbidden (GATE, SYSTEM, LINK, DESCRIPTION_CHANGED)
    await record_activity(
        api_env.seed,
        workspace_id=api_env.workspace_id,
        object_id=iss_id,
        actor_principal_id=dev_user.id,
        event_type=ActivityEventType.ISSUE_CREATED,
        payload={"key": "ROAD-1"},
    )
    await record_activity(
        api_env.seed,
        workspace_id=api_env.workspace_id,
        object_id=iss_id,
        actor_principal_id=dev_user.id,
        event_type=ActivityEventType.ISSUE_STATE_CHANGED,
        payload={"from_state_id": str(default_state_id), "to_state_id": str(done_state_id)},
    )
    await record_activity(
        api_env.seed,
        workspace_id=api_env.workspace_id,
        object_id=iss_id,
        actor_principal_id=dev_user.id,
        event_type=ActivityEventType.ISSUE_FIELD_CHANGED,
        payload={
            "field": "priority_id",
            "old": str(default_priority_id),
            "new": str(other_priority_id),
        },
    )
    await record_activity(
        api_env.seed,
        workspace_id=api_env.workspace_id,
        object_id=iss_id,
        actor_principal_id=dev_user.id,
        event_type=ActivityEventType.ISSUE_LABELS_CHANGED,
        payload={"added": [str(lbl.id)], "removed": []},
    )
    await record_activity(
        api_env.seed,
        workspace_id=api_env.workspace_id,
        object_id=iss_id,
        actor_principal_id=dev_user.id,
        event_type=ActivityEventType.ISSUE_CYCLE_CHANGED,
        payload={"from_cycle_id": None, "to_cycle_id": str(cycle_id)},
    )
    await record_activity(
        api_env.seed,
        workspace_id=api_env.workspace_id,
        object_id=iss_id,
        actor_principal_id=dev_user.id,
        event_type=ActivityEventType.ASSIGNEE_ADDED,
        payload={"principal_id": str(dev_user.id)},
    )
    # Forbidden events that MUST NEVER leak to public history
    await record_activity(
        api_env.seed,
        workspace_id=api_env.workspace_id,
        object_id=iss_id,
        actor_principal_id=ws_admin.id,
        event_type=ActivityEventType.GATE_REJECTED,
        payload={"reason": "Secret AI gate transcript leak"},
    )
    await record_activity(
        api_env.seed,
        workspace_id=api_env.workspace_id,
        object_id=iss_id,
        actor_principal_id=ws_admin.id,
        event_type=ActivityEventType.LINK_CREATED,
        payload={"target_key": "PRIV-99"},
    )
    await record_activity(
        api_env.seed,
        workspace_id=api_env.workspace_id,
        object_id=iss_id,
        actor_principal_id=ws_admin.id,
        event_type=ActivityEventType.ISSUE_DESCRIPTION_CHANGED,
        payload={"old_sha256": "a" * 64, "new_sha256": "b" * 64},
    )

    # Seed Project Doc + Page, Project Sticky, Public & Private Views
    doc_id = await create_registered_object(
        api_env.seed,
        api_env.workspace_id,
        kind="doc",
        key="ROAD/docs/guide",
        title="Public Guide",
        project_id=proj_id,
        created_by_id=ws_admin.id,
    )
    api_env.seed.add(
        Doc(
            id=doc_id,
            workspace_id=api_env.workspace_id,
            project_id=proj_id,
            title="Public Guide",
            body_markdown=f"Guide body ![d](attachment://att_{att_id})",
            hierarchy_path="guide",
        )
    )
    page_id = await create_registered_object(
        api_env.seed,
        api_env.workspace_id,
        kind="page",
        key="ROAD/docs/guide/intro",
        title="Intro Page",
        project_id=proj_id,
        created_by_id=ws_admin.id,
    )
    api_env.seed.add(
        Page(
            id=page_id,
            workspace_id=api_env.workspace_id,
            doc_id=doc_id,
            title="Intro Page",
            body_markdown="Welcome to the roadmap",
            hierarchy_path="guide.intro",
        )
    )

    stk_id = await create_registered_object(
        api_env.seed,
        api_env.workspace_id,
        kind="sticky",
        key="ROAD/stickies/note-1",
        title="Launch Note",
        project_id=proj_id,
        created_by_id=ws_admin.id,
    )
    api_env.seed.add(
        Sticky(
            id=stk_id,
            workspace_id=api_env.workspace_id,
            project_id=proj_id,
            body_markdown="Target Q4 launch",
            color_token="sky",  # noqa: S106
        )
    )

    pub_view_id = await create_registered_object(
        api_env.seed,
        api_env.workspace_id,
        kind="view",
        key="ROAD/views/shared-board",
        title="Shared Board View",
        project_id=proj_id,
        created_by_id=ws_admin.id,
    )
    api_env.seed.add(
        View(
            id=pub_view_id,
            workspace_id=api_env.workspace_id,
            project_id=proj_id,
            owner_principal_id=ws_admin.id,
            visibility="project",
            name="Shared Board View",
            layout=ViewLayout.BOARD,
            filters_json={"assignee_ids": [str(dev_user.id)], "state_groups": ["started"]},
        )
    )
    priv_view_id = await create_registered_object(
        api_env.seed,
        api_env.workspace_id,
        kind="view",
        key="ROAD/views/private-triage",
        title="Private Triage",
        project_id=proj_id,
        created_by_id=ws_admin.id,
    )
    api_env.seed.add(
        View(
            id=priv_view_id,
            workspace_id=api_env.workspace_id,
            project_id=proj_id,
            owner_principal_id=ws_admin.id,
            visibility="private",
            name="Private Triage",
            layout=ViewLayout.LIST,
        )
    )

    await rebuild_era(api_env.seed, api_env.workspace_id)
    await api_env.seed.commit()

    # Create a restrictive default share (only board + list; all sensitive toggles default False)
    r_restrict = await as_principal(ws_admin, aal_level=2).post(
        "/api/v1/projects/ROAD/public-shares",
        json={
            "name": "Minimal Board",
            "shared_views": ["board", "list"],
            "default_view": "board",
            "acknowledged_public_exposure": True,
        },
    )
    assert r_restrict.status_code == 201
    tok_min = _extract_token(r_restrict.json())

    # Add DENY VIEW ACL on ROAD-3 for the lazily-provisioned share principal
    sp_id = (
        await api_env.seed.execute(
            text(
                "SELECT share_principal_id FROM project_public_shares "
                "WHERE project_id = :pid LIMIT 1"
            ),
            {"pid": proj_id},
        )
    ).scalar_one()
    await add_acl_entry(
        api_env.seed,
        api_env.workspace_id,
        iss_denied_id,
        sp_id,
        effect="DENY",
        capability_mask=Capability.VIEW,
    )
    await rebuild_era(api_env.seed, api_env.workspace_id)
    await api_env.seed.commit()

    # Switch to unauthenticated client
    api_env.resolver.principal = None

    # 1. Manifest + Icon
    r_man = await api_env.client.get(f"/api/v1/public/shares/{tok_min}")
    assert r_man.status_code == 200
    _assert_public_headers(r_man)
    man = r_man.json()
    assert man["default_view"] == "board"
    assert man["shared_views"] == ["board", "list"]
    assert man["project"]["identifier"] == "ROAD"
    assert man["project"]["icon_url"].startswith(f"/api/v1/public/shares/{tok_min}/icon")

    r_icon = await api_env.client.get(f"/api/v1/public/shares/{tok_min}/icon")
    assert r_icon.status_code == 200
    _assert_public_headers(r_icon)
    assert (
        r_icon.headers.get("content-security-policy")
        == "default-src 'none'; sandbox; frame-ancestors 'none'"
    )
    assert r_icon.headers.get("x-content-type-options") == "nosniff"
    assert r_icon.content == _TINY_PNG

    # 2. Minimal share: issues exclude soft-deleted (ROAD-2) and DENY ACL (ROAD-3),
    #    strip attachment://, omit assignees, include ONLY editable custom fields (not scripted!)
    r_iss = await api_env.client.get(f"/api/v1/public/shares/{tok_min}/issues")
    assert r_iss.status_code == 200
    _assert_public_headers(r_iss)
    iss_list = r_iss.json()["items"]
    assert [i["key"] for i in iss_list] == ["ROAD-1"]
    i1 = iss_list[0]
    assert "attachment://" not in (i1["description_markdown"] or "")
    assert i1["assignees"] == []
    assert [cf["slug"] for cf in i1["custom_fields"]] == ["release-url"]
    assert all(cf["slug"] != "internal-score" for cf in i1["custom_fields"])

    # Soft-deleted and DENY-ACL issues return 404 directly
    assert (
        await api_env.client.get(f"/api/v1/public/shares/{tok_min}/issues/ROAD-2")
    ).status_code == 404
    assert (
        await api_env.client.get(f"/api/v1/public/shares/{tok_min}/issues/ROAD-3")
    ).status_code == 404
    assert iss_deleted_id != iss_id

    # Disabled endpoints on Minimal share ALL return 404 with public headers
    for disabled_ep in (
        "/issues/ROAD-1/comments",
        "/issues/ROAD-1/history",
        "/cycles",
        "/modules",
        "/docs",
        "/stickies",
        "/analytics",
        "/views",
        f"/attachments/{att_id}",
    ):
        resp_dis = await api_env.client.get(f"/api/v1/public/shares/{tok_min}{disabled_ep}")
        assert resp_dis.status_code == 404, (
            f"Expected 404 on {disabled_ep}, got {resp_dis.status_code}"
        )
        _assert_public_headers(resp_dis)

    # 3. Create Full share with comments, reactions, history, attachments enabled; assignees=False
    r_full = await as_principal(ws_admin, aal_level=2).post(
        "/api/v1/projects/ROAD/public-shares",
        json={
            "name": "Full Public Portal",
            "shared_views": [
                "board",
                "list",
                "table",
                "calendar",
                "timeline",
                "cycles",
                "modules",
                "project_docs",
                "project_stickies",
                "analytics",
                "saved_views",
            ],
            "default_view": "board",
            "metadata_policy": {
                "show_descriptions": True,
                "show_fields": True,
                "show_assignees": False,
                "show_comments": True,
                "show_reactions": True,
                "show_history": True,
                "show_attachments": True,
            },
            "acknowledged_public_exposure": True,
        },
    )
    assert r_full.status_code == 201
    full_share_id = r_full.json()["id"]
    tok_full = _extract_token(r_full.json())

    api_env.resolver.principal = None

    # Comments: author redacted to "Team Member", reactions aggregated {emoji, count}
    r_com = await api_env.client.get(f"/api/v1/public/shares/{tok_full}/issues/ROAD-1/comments")
    assert r_com.status_code == 200
    _assert_public_headers(r_com)
    comments = r_com.json()["items"]
    assert len(comments) == 1
    assert comments[0]["author_display_name"] == REDACTED_ACTOR_NAME
    assert comments[0]["reactions"] == [{"emoji": "👍", "count": 2}]
    assert f"attachment://att_{att_id}" in comments[0]["body_markdown"]

    # History: positive allowlist only; actor redacted; ASSIGNEE_ADDED excluded
    #          while show_assignees=False; GATE/LINK/DESCRIPTION_CHANGED excluded!
    r_hist = await api_env.client.get(f"/api/v1/public/shares/{tok_full}/issues/ROAD-1/history")
    assert r_hist.status_code == 200
    hist_items = r_hist.json()["items"]
    hist_types = [h["event_type"] for h in hist_items]
    assert "ISSUE_CREATED" in hist_types
    assert "STATE_CHANGED" in hist_types
    assert "PRIORITY_CHANGED" in hist_types
    assert "LABEL_ADDED" in hist_types
    assert "ISSUE_CYCLE_CHANGED" in hist_types
    assert "ASSIGNEE_ADDED" not in hist_types
    assert "GATE_REJECTED" not in hist_types
    assert "LINK_CREATED" not in hist_types
    assert "ISSUE_DESCRIPTION_CHANGED" not in hist_types
    assert all(h["actor_display_name"] == REDACTED_ACTOR_NAME for h in hist_items)
    assert "PRIV-99" not in r_hist.text
    assert "Secret AI gate" not in r_hist.text

    # Cycles, Modules, Docs, Stickies, Views (private excluded & assignee_ids stripped), Analytics
    r_cyc = await api_env.client.get(f"/api/v1/public/shares/{tok_full}/cycles")
    assert r_cyc.status_code == 200
    assert [c["name"] for c in r_cyc.json()["items"]] == ["Sprint 1"]

    r_mod = await api_env.client.get(f"/api/v1/public/shares/{tok_full}/modules")
    assert r_mod.status_code == 200
    assert r_mod.json()["items"][0]["name"] == "Core Module"
    assert r_mod.json()["items"][0]["lead_display_name"] == REDACTED_ACTOR_NAME

    r_doc = await api_env.client.get(f"/api/v1/public/shares/{tok_full}/docs")
    assert r_doc.status_code == 200
    assert r_doc.json()["items"][0]["title"] == "Public Guide"
    assert [p["title"] for p in r_doc.json()["items"][0]["pages"]] == ["Intro Page"]

    r_stk = await api_env.client.get(f"/api/v1/public/shares/{tok_full}/stickies")
    assert r_stk.status_code == 200
    assert [s["title"] for s in r_stk.json()["items"]] == ["Launch Note"]

    r_vw = await api_env.client.get(f"/api/v1/public/shares/{tok_full}/views")
    assert r_vw.status_code == 200
    views = r_vw.json()["items"]
    assert [v["name"] for v in views] == ["Shared Board View"]
    assert "assignee_ids" not in views[0]["filters"]

    r_an = await api_env.client.get(f"/api/v1/public/shares/{tok_full}/analytics?trials=20&seed=42")
    assert r_an.status_code == 200
    assert r_an.json()["project_key"] == "ROAD"
    assert "Deleted Secret Issue" not in r_an.text

    # Attachments: active project attachment works with sandbox CSP; cross-project & orphan -> 404
    r_att = await api_env.client.get(f"/api/v1/public/shares/{tok_full}/attachments/{att_id}")
    assert r_att.status_code == 200
    _assert_public_headers(r_att)
    assert (
        r_att.headers.get("content-security-policy")
        == "default-src 'none'; sandbox; frame-ancestors 'none'"
    )
    assert r_att.headers.get("x-content-type-options") == "nosniff"
    assert r_att.content == _TINY_PNG

    assert (
        await api_env.client.get(f"/api/v1/public/shares/{tok_full}/attachments/{other_att_id}")
    ).status_code == 404
    assert (
        await api_env.client.get(f"/api/v1/public/shares/{tok_full}/attachments/{orphan_att_id}")
    ).status_code == 404

    # 4. Enable show_assignees=True -> display names appear (no email/UUID) + ASSIGNEE_ADDED
    r_patch_ass = await as_principal(ws_admin, aal_level=2).patch(
        f"/api/v1/projects/ROAD/public-shares/{full_share_id}",
        json={"metadata_policy": {"show_assignees": True}},
    )
    assert r_patch_ass.status_code == 200

    api_env.resolver.principal = None
    r_iss_one = await api_env.client.get(f"/api/v1/public/shares/{tok_full}/issues/ROAD-1")
    assert r_iss_one.status_code == 200
    assert r_iss_one.json()["assignees"] == [{"display_name": "Alice_Dev", "kind": "member"}]
    assert str(dev_user.id) not in r_iss_one.text
    assert "@example.com" not in r_iss_one.text

    r_hist2 = await api_env.client.get(f"/api/v1/public/shares/{tok_full}/issues/ROAD-1/history")
    assert r_hist2.status_code == 200
    assert any(h["event_type"] == "ASSIGNEE_ADDED" for h in r_hist2.json()["items"])
    assert str(dev_user.id) not in r_hist2.text

    # 5. Live intersection with project feature toggles (compute_effective_project_features):
    #    Disable board on ROAD -> default_view falls back from 'board' to 'list', 'board' omitted
    await api_env.seed.execute(
        text(
            "UPDATE projects SET feature_overrides_json = "
            '\'{"board": false, "analytics": false}\'::jsonb WHERE id = :pid'
        ),
        {"pid": proj_id},
    )
    await api_env.seed.commit()

    r_man_int = await api_env.client.get(f"/api/v1/public/shares/{tok_min}")
    assert r_man_int.status_code == 200
    assert r_man_int.json()["default_view"] == "list"
    assert r_man_int.json()["shared_views"] == ["list"]

    # Analytics disabled by project feature toggle -> 404 even on full share
    assert (
        await api_env.client.get(f"/api/v1/public/shares/{tok_full}/analytics")
    ).status_code == 404

    # Share whose ONLY view is disabled -> 404 on bootstrap manifest
    r_an_only = await as_principal(ws_admin, aal_level=2).post(
        "/api/v1/projects/ROAD/public-shares",
        json={
            "name": "Analytics Only",
            "shared_views": ["analytics"],
            "default_view": "analytics",
            "acknowledged_public_exposure": True,
        },
    )
    assert r_an_only.status_code == 201
    tok_an_only = _extract_token(r_an_only.json())

    api_env.resolver.principal = None
    r_an_boot = await api_env.client.get(f"/api/v1/public/shares/{tok_an_only}")
    assert r_an_boot.status_code == 404
    _assert_public_headers(r_an_boot)


@pytest.mark.asyncio
async def test_public_shares_edge_cases_filters_attachments_rate_limit_and_empty(  # noqa: PLR0915
    api_env: ApiEnv,
    make_user: Callable[..., Awaitable[SeededUser]],
    make_project: Callable[..., Awaitable[uuid.UUID]],
    as_principal: Callable[..., httpx.AsyncClient],
    tmp_path: Path,
) -> None:
    """Cover edge cases: 404s, rename conflict, empty project, filters, unattached refs, 429."""
    ws_admin = await make_user("edge_admin", workspace_role="WORKSPACE_ADMIN")
    await _enroll_totp(api_env, ws_admin)

    proj_id = await make_project("EDGE", created_by=ws_admin, modules_enabled=True)
    empty_proj_id = await make_project("EMPT", created_by=ws_admin, modules_enabled=True)
    assert empty_proj_id != proj_id

    blob_store = LocalFilesystemBlobStore(tmp_path / "edge_blobs")
    app = api_env.client._transport.app  # type: ignore[attr-defined]  # noqa: SLF001
    app.state.attachment_blob_store = blob_store

    # 1. Missing share_id on get/patch/rotate/revoke -> 404; revoke-all on empty -> 0
    missing_id = uuid.uuid4()
    assert (
        await as_principal(ws_admin, aal_level=1).get(
            f"/api/v1/projects/EDGE/public-shares/{missing_id}"
        )
    ).status_code == 404
    assert (
        await as_principal(ws_admin, aal_level=2).patch(
            f"/api/v1/projects/EDGE/public-shares/{missing_id}", json={"name": "Nope"}
        )
    ).status_code == 404
    assert (
        await as_principal(ws_admin, aal_level=2).post(
            f"/api/v1/projects/EDGE/public-shares/{missing_id}/rotate"
        )
    ).status_code == 404
    assert (
        await as_principal(ws_admin, aal_level=1).post(
            f"/api/v1/projects/EDGE/public-shares/{missing_id}/revoke"
        )
    ).status_code == 404
    r_empty_rev_all = await as_principal(ws_admin, aal_level=1).post(
        "/api/v1/projects/EDGE/public-shares/revoke-all"
    )
    assert r_empty_rev_all.status_code == 200
    assert r_empty_rev_all.json()["revoked_count"] == 0

    # 2. Create two shares, test PATCH rename conflict (409), idempotent second revoke
    r_s1 = await as_principal(ws_admin, aal_level=2).post(
        "/api/v1/projects/EDGE/public-shares",
        json={
            "name": "Alpha Share",
            "shared_views": [
                "list",
                "cycles",
                "modules",
                "project_docs",
                "project_stickies",
                "saved_views",
            ],
            "default_view": "list",
            "metadata_policy": {
                "show_descriptions": True,
                "show_fields": False,
                "show_assignees": True,
                "show_comments": True,
                "show_reactions": False,
                "show_history": True,
                "show_attachments": True,
            },
            "acknowledged_public_exposure": True,
        },
    )
    assert r_s1.status_code == 201
    s1_id = r_s1.json()["id"]
    tok_s1 = _extract_token(r_s1.json())

    r_s2 = await as_principal(ws_admin, aal_level=2).post(
        "/api/v1/projects/EDGE/public-shares",
        json={
            "name": "Beta Share",
            "shared_views": ["project_docs"],
            "default_view": "project_docs",
            "metadata_policy": {"show_attachments": True},
            "acknowledged_public_exposure": True,
        },
    )
    assert r_s2.status_code == 201
    s2_id = r_s2.json()["id"]
    tok_docs_only = _extract_token(r_s2.json())

    # Rename s2 to match s1 -> 409 SHARE_NAME_CONFLICT
    assert (
        await as_principal(ws_admin, aal_level=2).patch(
            f"/api/v1/projects/EDGE/public-shares/{s2_id}",
            json={"name": "alpha share"},
        )
    ).status_code == 409

    # 3. Empty project endpoints all return empty items cleanly + letters icon returns 404
    r_emp = await as_principal(ws_admin, aal_level=2).post(
        "/api/v1/projects/EMPT/public-shares",
        json={
            "name": "Empty Portal",
            "shared_views": [
                "list",
                "cycles",
                "modules",
                "project_docs",
                "project_stickies",
                "saved_views",
            ],
            "default_view": "list",
            "acknowledged_public_exposure": True,
        },
    )
    assert r_emp.status_code == 201
    tok_emp = _extract_token(r_emp.json())

    api_env.resolver.principal = None
    for ep in ("/issues", "/cycles", "/modules", "/docs", "/stickies", "/views"):
        resp = await api_env.client.get(f"/api/v1/public/shares/{tok_emp}{ep}")
        assert resp.status_code == 200
        assert resp.json()["items"] == []
    assert (await api_env.client.get(f"/api/v1/public/shares/{tok_emp}/icon")).status_code == 404

    # Malformed tokens return 404 with headers
    for bad_tok in ("short", "not_a_share_token_" + "x" * 30, "shr_" + "!" * 43):
        r_bad = await api_env.client.get(f"/api/v1/public/shares/{bad_tok}")
        assert r_bad.status_code == 404
        _assert_public_headers(r_bad)

    # Docs-only share blocks /issues and /issues/EDGE-1 with 404
    assert (
        await api_env.client.get(f"/api/v1/public/shares/{tok_docs_only}/issues")
    ).status_code == 404
    assert (
        await api_env.client.get(f"/api/v1/public/shares/{tok_docs_only}/issues/EDGE-1")
    ).status_code == 404

    # 4. Seed parent/child issues, external free-text assignee, filters, and unattached attachments
    st_id = (
        await api_env.seed.execute(
            text("SELECT id FROM workflow_states WHERE project_id = :pid AND is_default = true"),
            {"pid": proj_id},
        )
    ).scalar_one()
    pr_id = (
        await api_env.seed.execute(
            text("SELECT id FROM project_priorities WHERE project_id = :pid AND is_default = true"),
            {"pid": proj_id},
        )
    ).scalar_one()

    cyc_id = await create_registered_object(
        api_env.seed,
        api_env.workspace_id,
        kind="cycle",
        key="EDGE/cycles/c1",
        title="C1",
        project_id=proj_id,
        created_by_id=ws_admin.id,
    )
    api_env.seed.add(
        Cycle(id=cyc_id, workspace_id=api_env.workspace_id, project_id=proj_id, name="C1")
    )
    mod_id = await create_registered_object(
        api_env.seed,
        api_env.workspace_id,
        kind="module",
        key="EDGE/modules/m1",
        title="M1",
        project_id=proj_id,
        created_by_id=ws_admin.id,
    )
    api_env.seed.add(
        Module(id=mod_id, workspace_id=api_env.workspace_id, project_id=proj_id, name="M1")
    )
    await api_env.seed.flush()

    # Store 5 unattached attachments + 1 SVG issue att + 1 missing blob
    att_key, att_sha = blob_store.store(_TINY_PNG)
    svg_bytes = b'<svg xmlns="http://www.w3.org/2000/svg"><rect width="1" height="1"/></svg>'
    svg_key, svg_sha = blob_store.store(svg_bytes)

    a_desc, a_com, a_doc, a_page, a_stk, a_svg, a_miss = [uuid.uuid4() for _ in range(7)]

    seq1 = (
        await api_env.seed.execute(text("SELECT allocate_issue_sequence(:pid)"), {"pid": proj_id})
    ).scalar_one()
    parent_id = await create_registered_object(
        api_env.seed,
        api_env.workspace_id,
        kind="issue",
        key=f"EDGE-{seq1}",
        title="Parent Issue",
        project_id=proj_id,
        created_by_id=ws_admin.id,
    )
    api_env.seed.add(
        Issue(
            id=parent_id,
            workspace_id=api_env.workspace_id,
            project_id=proj_id,
            sequence_id=seq1,
            summary="Parent Issue",
            description_markdown=(
                f"Ref desc attachment://att_{a_desc} ![vec](attachment://att_{a_svg})"
            ),
            state_id=st_id,
            priority_id=pr_id,
            created_by_id=ws_admin.id,
            original_created_by_id=ws_admin.id,
            cycle_id=cyc_id,
            ancestry_path=str(seq1),
            board_rank="0|h00001:",
        )
    )
    await api_env.seed.flush()

    seq2 = (
        await api_env.seed.execute(text("SELECT allocate_issue_sequence(:pid)"), {"pid": proj_id})
    ).scalar_one()
    child_id = await create_registered_object(
        api_env.seed,
        api_env.workspace_id,
        kind="issue",
        key=f"EDGE-{seq2}",
        title="Child Issue",
        project_id=proj_id,
        created_by_id=ws_admin.id,
    )
    api_env.seed.add(
        Issue(
            id=child_id,
            workspace_id=api_env.workspace_id,
            project_id=proj_id,
            sequence_id=seq2,
            summary="Child Issue",
            description_markdown="Child desc",
            state_id=st_id,
            priority_id=pr_id,
            created_by_id=ws_admin.id,
            original_created_by_id=ws_admin.id,
            parent_issue_id=parent_id,
            ancestry_path=f"{seq1}.{seq2}",
            board_rank="0|h00002:",
        )
    )
    await api_env.seed.flush()

    api_env.seed.add(
        IssueModule(workspace_id=api_env.workspace_id, issue_id=parent_id, module_id=mod_id)
    )
    api_env.seed.add(
        IssueAssignee(
            workspace_id=api_env.workspace_id,
            issue_id=child_id,
            free_text_assignee="External Partner",
        )
    )
    api_env.seed.add(
        IssueComment(
            workspace_id=api_env.workspace_id,
            issue_id=parent_id,
            author_id=ws_admin.id,
            body_markdown=f"Comment ref attachment://att_{a_com}",
        )
    )

    doc_id = await create_registered_object(
        api_env.seed,
        api_env.workspace_id,
        kind="doc",
        key="EDGE/docs/d1",
        title="D1",
        project_id=proj_id,
        created_by_id=ws_admin.id,
    )
    api_env.seed.add(
        Doc(
            id=doc_id,
            workspace_id=api_env.workspace_id,
            project_id=proj_id,
            title="D1",
            body_markdown=f"Doc ref attachment://att_{a_doc}",
            hierarchy_path="d1",
        )
    )
    page_id = await create_registered_object(
        api_env.seed,
        api_env.workspace_id,
        kind="page",
        key="EDGE/docs/d1/p1",
        title="P1",
        project_id=proj_id,
        created_by_id=ws_admin.id,
    )
    api_env.seed.add(
        Page(
            id=page_id,
            workspace_id=api_env.workspace_id,
            doc_id=doc_id,
            title="P1",
            body_markdown=f"Page ref attachment://att_{a_page}",
            hierarchy_path="d1.p1",
        )
    )
    stk_id = await create_registered_object(
        api_env.seed,
        api_env.workspace_id,
        kind="sticky",
        key="EDGE/stickies/s1",
        title="S1",
        project_id=proj_id,
        created_by_id=ws_admin.id,
    )
    api_env.seed.add(
        Sticky(
            id=stk_id,
            workspace_id=api_env.workspace_id,
            project_id=proj_id,
            body_markdown=f"Sticky ref attachment://att_{a_stk}",
        )
    )
    vw_id = await create_registered_object(
        api_env.seed,
        api_env.workspace_id,
        kind="view",
        key="EDGE/views/v1",
        title="V1",
        project_id=proj_id,
        created_by_id=ws_admin.id,
    )
    api_env.seed.add(
        View(
            id=vw_id,
            workspace_id=api_env.workspace_id,
            project_id=proj_id,
            owner_principal_id=ws_admin.id,
            visibility="project",
            name="V1",
            summary_markdown="Summary text",
            layout=ViewLayout.LIST,
        )
    )
    await api_env.seed.flush()

    for aid, iss_fk, o_id, o_type, ct, skey, ssha, fn in (
        (a_desc, None, proj_id, ObjectKind.PROJECT, "image/png", att_key, att_sha, "desc.png"),
        (a_com, None, proj_id, ObjectKind.PROJECT, "image/png", att_key, att_sha, "com.png"),
        (a_doc, None, doc_id, ObjectKind.DOC, "image/png", att_key, att_sha, "doc.png"),
        (a_page, None, page_id, ObjectKind.PAGE, "image/png", att_key, att_sha, "page.png"),
        (a_stk, None, stk_id, ObjectKind.STICKY, "image/png", att_key, att_sha, "stk.png"),
        (
            a_svg,
            parent_id,
            parent_id,
            ObjectKind.ISSUE,
            "image/svg+xml",
            svg_key,
            svg_sha,
            "vec.svg",
        ),
        (
            a_miss,
            parent_id,
            parent_id,
            ObjectKind.ISSUE,
            "image/png",
            "sha256/00/00/" + "0" * 64,
            b"\x00" * 32,
            "missing.png",
        ),
    ):
        api_env.seed.add(
            Attachment(
                id=aid,
                workspace_id=api_env.workspace_id,
                project_id=proj_id,
                issue_id=iss_fk,
                owner_object_id=o_id,
                owner_object_type=o_type,
                uploaded_by_id=ws_admin.id,
                original_filename=fn,
                content_type=ct,
                byte_size=len(_TINY_PNG),
                blob_sha256=ssha,
                storage_key=skey,
            )
        )

    # Set SVG project icon on EDGE to verify SVG icon attachment disposition
    edge_proj = await api_env.seed.get(Project, proj_id)
    assert edge_proj is not None
    edge_proj.icon_type = "image"
    edge_proj.icon_storage_key = svg_key
    edge_proj.icon_content_type = "image/svg+xml"
    edge_proj.icon_sha256 = svg_sha

    await rebuild_era(api_env.seed, api_env.workspace_id)
    await api_env.seed.commit()

    api_env.resolver.principal = None

    # Filtered issues queries (state_id, cycle_id, module_id) + parent_issue_key + external assignee
    r_filt = await api_env.client.get(
        f"/api/v1/public/shares/{tok_s1}/issues?state_id={st_id}&cycle_id={cyc_id}&module_id={mod_id}"
    )
    assert r_filt.status_code == 200
    assert [i["key"] for i in r_filt.json()["items"]] == ["EDGE-1"]

    r_child = await api_env.client.get(f"/api/v1/public/shares/{tok_s1}/issues/EDGE-2")
    assert r_child.status_code == 200
    assert r_child.json()["parent_issue_key"] == "EDGE-1"
    assert r_child.json()["assignees"] == [{"display_name": "External Partner", "kind": "external"}]

    # All active unattached refs resolve; SVG gets attachment disposition; missing -> 404
    for aid in (a_desc, a_com, a_doc, a_page, a_stk):
        r_a = await api_env.client.get(f"/api/v1/public/shares/{tok_s1}/attachments/{aid}")
        assert r_a.status_code == 200

    r_svg = await api_env.client.get(f"/api/v1/public/shares/{tok_s1}/attachments/{a_svg}")
    assert r_svg.status_code == 200
    assert "attachment;" in (r_svg.headers.get("content-disposition") or "")
    assert (
        r_svg.headers.get("content-security-policy")
        == "default-src 'none'; sandbox; frame-ancestors 'none'"
    )

    assert (
        await api_env.client.get(f"/api/v1/public/shares/{tok_s1}/attachments/{a_miss}")
    ).status_code == 404

    # Issue-attached blob blocked on docs-only share (404)
    assert (
        await api_env.client.get(f"/api/v1/public/shares/{tok_docs_only}/attachments/{a_svg}")
    ).status_code == 404

    # SVG project icon gets attachment disposition + sandbox CSP + no-store
    r_svg_icon = await api_env.client.get(f"/api/v1/public/shares/{tok_s1}/icon")
    assert r_svg_icon.status_code == 200
    assert "attachment;" in (r_svg_icon.headers.get("content-disposition") or "")
    _assert_public_headers(r_svg_icon)

    # Views summary_markdown included when show_descriptions=True
    r_v1 = await api_env.client.get(f"/api/v1/public/shares/{tok_s1}/views")
    assert r_v1.status_code == 200
    assert r_v1.json()["items"][0]["summary_markdown"] == "Summary text"

    # 5. Rate-limit 429 path preserves Retry-After AND all 3 mandatory public headers
    from kanban.security.ratelimit.base import RateLimitDecision  # noqa: PLC0415

    class _DenyLimiter:
        async def hit(self, _policy: object, _key: str) -> RateLimitDecision:
            return RateLimitDecision(allowed=False, remaining=0, retry_after_seconds=42)

    orig_limiter = app.state.rate_limiter
    app.state.rate_limiter = _DenyLimiter()
    try:
        r_429 = await api_env.client.get(f"/api/v1/public/shares/{tok_s1}")
        assert r_429.status_code == 429
        assert r_429.headers.get("retry-after") == "42"
        _assert_public_headers(r_429)
    finally:
        app.state.rate_limiter = orig_limiter

    # 6. Idempotent revoke on already-revoked share
    r_rev1 = await as_principal(ws_admin, aal_level=1).post(
        f"/api/v1/projects/EDGE/public-shares/{s1_id}/revoke"
    )
    assert r_rev1.status_code == 200
    r_rev2 = await as_principal(ws_admin, aal_level=1).post(
        f"/api/v1/projects/EDGE/public-shares/{s1_id}/revoke"
    )
    assert r_rev2.status_code == 200
    assert r_rev2.json()["is_revoked"] is True
