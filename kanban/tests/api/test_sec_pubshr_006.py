# Copyright 2026 Kanban Platform Contributors
# Apache-2.0 License. See LICENSE for details.
"""Security regression and boundary tests for SEC-PUBSHR-006 (KAN-814).

Verifies:
1. Authorized Happy-Path Non-Regression (Positive): all editable custom field display types
   (text, url, number, select, multi_select, date, boolean, plus option dicts and safe
   user/member display objects) preserve legitimate values when show_fields=True,
   show_attachments=True, and show_assignees=True across list and detail issue endpoints.
2. Exploit / Bypass Closure (SEC-PUBSHR-006 Negative Security Invariant):
   - attachment://att_<uuid>, attachment://<uuid>, /api/v1/attachments/<uuid>, percent-encoded
     variants, http(s)://.../api/v1/attachments/... URLs, Markdown links/images, and HTML
     media tags inside text, url, list, and dict custom fields are stripped when
     show_attachments=False on BOTH GET /issues and GET /issues/{issue_key}.
   - User/principal/assignee-typed custom fields and embedded internal emails / principal dicts
     are redacted or omitted when show_assignees=False, and raw internal emails, password
     hashes, principal UUIDs, and OAuth subjects are never exposed even when show_assignees=True.
3. Environment & Mode Compatibility Parity: show_fields=False returns empty custom_fields;
   disabled editable fields and scripted fields remain excluded; PATCH policy toggles take
   immediate effect; KAN-634/635/813 invariants stay intact.
4. Resource, Concurrency & Boundary Limits: PublicShareCustomFieldValue rejects non-allowlisted
   Python objects, non-finite floats, nested containers, and oversized lists/dicts/strings;
   malformed/hostile DB value_json payloads never trigger HTTP 500 ValidationError;
   SAVEPOINT-isolated kanban_app FORCE RLS and concurrent mixed-policy reads hold cleanly.
"""

from __future__ import annotations

import asyncio
import hashlib
import uuid
from datetime import UTC, datetime
from typing import TYPE_CHECKING, Any, cast
from unittest.mock import patch

import pytest
from pydantic import ValidationError
from sqlalchemy import text

from database.models import (
    CustomFieldDefinition,
    CustomFieldValue,
    Issue,
    IssueCustomFieldValue,
)
from database.session import RLSContext, RLSSessionFactory
from kanban.api.v1.schemas.public_share import (
    MAX_PUBLIC_CUSTOM_FIELD_DICT_KEY_LEN,
    MAX_PUBLIC_CUSTOM_FIELD_DICT_KEYS,
    MAX_PUBLIC_CUSTOM_FIELD_LIST_ITEMS,
    MAX_PUBLIC_CUSTOM_FIELD_STRING_LEN,
    PublicCustomFieldValueType,
    PublicShareCustomFieldValue,
)
from kanban.services import public_share_service as svc
from kanban.tests.security.helpers import (
    create_project,
    create_registered_object,
    create_user,
    create_workspace,
    rebuild_era,
)

if TYPE_CHECKING:
    from collections.abc import Awaitable, Callable

    import httpx
    from sqlalchemy.ext.asyncio import AsyncSession

    from kanban.tests.api.conftest import ApiEnv, SeededUser


async def _enroll_totp(api_env: ApiEnv, user: SeededUser) -> None:
    """Seed a confirmed TOTP factor so AAL2 share management calls succeed."""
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


async def _create_share(  # noqa: PLR0913
    client: httpx.AsyncClient,
    project_key: str,
    *,
    name: str,
    show_fields: bool = True,
    show_assignees: bool = True,
    show_attachments: bool = True,
) -> tuple[str, str]:
    resp = await client.post(
        f"/api/v1/projects/{project_key}/public-shares",
        json={
            "name": name,
            "shared_views": ["board", "list"],
            "default_view": "list",
            "metadata_policy": {
                "show_descriptions": True,
                "show_fields": show_fields,
                "show_assignees": show_assignees,
                "show_comments": False,
                "show_reactions": False,
                "show_history": False,
                "show_attachments": show_attachments,
            },
            "acknowledged_public_exposure": True,
        },
    )
    assert resp.status_code == 201, resp.text
    data = resp.json()
    return str(data["id"]), _extract_token(data)


async def _seed_editable_field(  # noqa: PLR0913
    session: AsyncSession,
    *,
    workspace_id: uuid.UUID,
    project_id: uuid.UUID,
    created_by_id: uuid.UUID,
    slug: str,
    name: str,
    output_format: str,
    output_format_metadata: dict[str, Any] | None = None,
    is_enabled: bool = True,
    sort_order: int = 0,
) -> CustomFieldDefinition:
    defn = CustomFieldDefinition(
        workspace_id=workspace_id,
        project_id=project_id,
        slug=slug,
        name=name,
        field_kind="editable",
        tier=None,
        output_format=output_format,
        output_format_metadata=output_format_metadata or {},
        script_source=None,
        manifest_sha256=hashlib.sha256(f"editable:{slug}".encode()).digest(),
        is_enabled=is_enabled,
        sort_order=sort_order,
        created_by_id=created_by_id,
    )
    session.add(defn)
    await session.flush()
    return defn


# ---------------------------------------------------------------------------
# Category 1: Authorized Happy-Path Non-Regression (Positive)
# ---------------------------------------------------------------------------


@pytest.mark.committed_db
@pytest.mark.asyncio
async def test_sec_pubshr_006_happy_path_all_editable_types(
    api_env: ApiEnv,
    make_user: Callable[..., Awaitable[SeededUser]],
    make_project: Callable[..., Awaitable[uuid.UUID]],
    as_principal: Callable[..., httpx.AsyncClient],
) -> None:
    """All editable custom field types preserve valid values when policy enables disclosure."""
    ws_admin = await make_user("pub006_admin", workspace_role="WORKSPACE_ADMIN")
    await _enroll_totp(api_env, ws_admin)

    proj_id = await make_project("P006", created_by=ws_admin)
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
    seq = (
        await api_env.seed.execute(text("SELECT allocate_issue_sequence(:pid)"), {"pid": proj_id})
    ).scalar_one()

    att_id = uuid.uuid4()
    iss_id = await create_registered_object(
        api_env.seed,
        api_env.workspace_id,
        kind="issue",
        key="P006-1",
        title="Happy Path Editable Fields",
        project_id=proj_id,
        created_by_id=ws_admin.id,
    )
    api_env.seed.add(
        Issue(
            id=iss_id,
            workspace_id=api_env.workspace_id,
            project_id=proj_id,
            sequence_id=seq,
            summary="Happy Path Editable Fields",
            description_markdown="Baseline description",
            state_id=st_id,
            priority_id=pr_id,
            board_rank="a0",
            created_by_id=ws_admin.id,
        )
    )
    await api_env.seed.flush()

    f_text = await _seed_editable_field(
        api_env.seed,
        workspace_id=api_env.workspace_id,
        project_id=proj_id,
        created_by_id=ws_admin.id,
        slug="cf-text",
        name="Notes",
        output_format="text",
        sort_order=1,
    )
    f_url = await _seed_editable_field(
        api_env.seed,
        workspace_id=api_env.workspace_id,
        project_id=proj_id,
        created_by_id=ws_admin.id,
        slug="cf-url",
        name="Runbook URL",
        output_format="url",
        sort_order=2,
    )
    f_num = await _seed_editable_field(
        api_env.seed,
        workspace_id=api_env.workspace_id,
        project_id=proj_id,
        created_by_id=ws_admin.id,
        slug="cf-number",
        name="Story Points",
        output_format="number",
        sort_order=3,
    )
    f_sel = await _seed_editable_field(
        api_env.seed,
        workspace_id=api_env.workspace_id,
        project_id=proj_id,
        created_by_id=ws_admin.id,
        slug="cf-select",
        name="Environment",
        output_format="select",
        output_format_metadata={"options": [{"value": "prod", "label": "Production"}]},
        sort_order=4,
    )
    f_ms = await _seed_editable_field(
        api_env.seed,
        workspace_id=api_env.workspace_id,
        project_id=proj_id,
        created_by_id=ws_admin.id,
        slug="cf-multi",
        name="Components",
        output_format="multi_select",
        output_format_metadata={
            "options": [{"value": "api", "label": "API"}, {"value": "auth", "label": "Auth"}]
        },
        sort_order=5,
    )
    f_date = await _seed_editable_field(
        api_env.seed,
        workspace_id=api_env.workspace_id,
        project_id=proj_id,
        created_by_id=ws_admin.id,
        slug="cf-date",
        name="Target Date",
        output_format="date",
        sort_order=6,
    )
    f_bool = await _seed_editable_field(
        api_env.seed,
        workspace_id=api_env.workspace_id,
        project_id=proj_id,
        created_by_id=ws_admin.id,
        slug="cf-bool",
        name="Customer Facing",
        output_format="boolean",
        sort_order=7,
    )
    f_opt_dict = await _seed_editable_field(
        api_env.seed,
        workspace_id=api_env.workspace_id,
        project_id=proj_id,
        created_by_id=ws_admin.id,
        slug="cf-opt-dict",
        name="Option Dict",
        output_format="select",
        output_format_metadata={"options": [{"value": "high", "label": "High"}]},
        sort_order=8,
    )

    seeded_values: list[tuple[CustomFieldDefinition, Any]] = [
        (f_text, f"Release notes with attachment://att_{att_id} and markdown **ok**"),
        (f_url, "https://docs.thumbsup.dev/runbooks/deploy"),
        (f_num, 13.5),
        (f_sel, "prod"),
        (f_ms, ["api", "auth"]),
        (f_date, "2026-12-20"),
        (f_bool, True),
        (f_opt_dict, {"value": "high", "label": "High", "color_token": "danger"}),
    ]
    for defn, val in seeded_values:
        api_env.seed.add(
            IssueCustomFieldValue(
                workspace_id=api_env.workspace_id,
                project_id=proj_id,
                issue_id=iss_id,
                field_id=defn.id,
                value_json=val,
                updated_by_id=ws_admin.id,
            )
        )
    await api_env.seed.commit()

    _, tok_open = await _create_share(
        as_principal(ws_admin, aal_level=2),
        "P006",
        name="Full Editable Fields",
        show_fields=True,
        show_assignees=True,
        show_attachments=True,
    )

    api_env.resolver.principal = None
    r_list = await api_env.client.get(f"/api/v1/public/shares/{tok_open}/issues")
    r_detail = await api_env.client.get(f"/api/v1/public/shares/{tok_open}/issues/P006-1")
    assert r_list.status_code == 200
    assert r_detail.status_code == 200

    for payload in (r_list.json()["items"][0], r_detail.json()):
        cf_map = {cf["slug"]: cf["value"] for cf in payload["custom_fields"]}
        expected_txt = f"Release notes with attachment://att_{att_id} and markdown **ok**"
        assert cf_map["cf-text"] == expected_txt
        assert cf_map["cf-url"] == "https://docs.thumbsup.dev/runbooks/deploy"
        assert cf_map["cf-number"] == 13.5
        assert cf_map["cf-select"] == "prod"
        assert cf_map["cf-multi"] == ["api", "auth"]
        assert cf_map["cf-date"] == "2026-12-20"
        assert cf_map["cf-bool"] is True
        assert cf_map["cf-opt-dict"] == {
            "value": "high",
            "label": "High",
            "color_token": "danger",
        }


def test_sec_pubshr_006_unit_safe_user_and_option_shapes() -> None:
    """Unit verify user-typed fields, option dicts, and primitives under show_assignees=True."""
    policy_open = svc.parse_metadata_policy(
        {"show_fields": True, "show_assignees": True, "show_attachments": True}
    )
    att_id = uuid.uuid4()
    user_payload = {
        "principal_id": str(uuid.uuid4()),
        "user_id": str(uuid.uuid4()),
        "email": "alice@corp.internal",
        "password_hash": "$argon2id$secret",
        "oauth_subject": "google|9999",
        "display_name": "Alice Smith",
        "kind": "member",
        "avatar_url": f"/api/v1/attachments/{att_id}",
    }
    sanitized = svc._sanitize_public_custom_field_value(  # noqa: SLF001
        user_payload,
        output_format="user",
        policy=policy_open,
    )
    assert sanitized == {
        "display_name": "Alice Smith",
        "kind": "member",
    }
    assert "avatar_url" not in str(sanitized)
    assert "email" not in str(sanitized)
    assert "password_hash" not in str(sanitized)
    assert "principal_id" not in str(sanitized)
    assert "oauth_subject" not in str(sanitized)

    # Plain email string inside user field must still redact email even when show_assignees=True
    assert (
        svc._sanitize_public_custom_field_value(  # noqa: SLF001
            "alice@corp.internal",
            output_format="assignee",
            policy=policy_open,
        )
        == "[REDACTED:EMAIL]"
    )
    # Option dict list preserves option metadata and strips sensitive keys
    opts = svc._sanitize_public_custom_field_value(  # noqa: SLF001
        [{"value": "sec", "label": "Security", "color_token": "info", "secret": "drop"}],
        output_format="multi_select",
        policy=policy_open,
    )
    assert opts == [{"value": "sec", "label": "Security", "color_token": "info"}]


# ---------------------------------------------------------------------------
# Category 2: SEC-PUBSHR-006 Exploit / Bypass Closure
# ---------------------------------------------------------------------------


@pytest.mark.committed_db
@pytest.mark.asyncio
async def test_sec_pubshr_006_strips_attachments_and_redacts_principals(  # noqa: PLR0915
    api_env: ApiEnv,
    make_user: Callable[..., Awaitable[SeededUser]],
    make_project: Callable[..., Awaitable[uuid.UUID]],
    as_principal: Callable[..., httpx.AsyncClient],
) -> None:
    """Attachments and principal/email metadata in custom fields are scrubbed fail-closed."""
    ws_admin = await make_user("pub006_sec_admin", workspace_role="WORKSPACE_ADMIN")
    await _enroll_totp(api_env, ws_admin)

    proj_id = await make_project("P6S", created_by=ws_admin)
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
    seq = (
        await api_env.seed.execute(text("SELECT allocate_issue_sequence(:pid)"), {"pid": proj_id})
    ).scalar_one()

    att1 = uuid.uuid4()
    att2 = uuid.uuid4()
    att3 = uuid.uuid4()
    att4 = uuid.uuid4()

    iss_id = await create_registered_object(
        api_env.seed,
        api_env.workspace_id,
        kind="issue",
        key="P6S-1",
        title="Leak Vector Issue",
        project_id=proj_id,
        created_by_id=ws_admin.id,
    )
    api_env.seed.add(
        Issue(
            id=iss_id,
            workspace_id=api_env.workspace_id,
            project_id=proj_id,
            sequence_id=seq,
            summary="Leak Vector Issue",
            description_markdown="Clean issue description",
            state_id=st_id,
            priority_id=pr_id,
            board_rank="a0",
            created_by_id=ws_admin.id,
        )
    )
    await api_env.seed.flush()

    f_md_text = await _seed_editable_field(
        api_env.seed,
        workspace_id=api_env.workspace_id,
        project_id=proj_id,
        created_by_id=ws_admin.id,
        slug="md-leak",
        name="MD Leak",
        output_format="text",
        sort_order=1,
    )
    f_url_att = await _seed_editable_field(
        api_env.seed,
        workspace_id=api_env.workspace_id,
        project_id=proj_id,
        created_by_id=ws_admin.id,
        slug="url-att",
        name="Attachment URL",
        output_format="url",
        sort_order=2,
    )
    f_url_http_att = await _seed_editable_field(
        api_env.seed,
        workspace_id=api_env.workspace_id,
        project_id=proj_id,
        created_by_id=ws_admin.id,
        slug="url-http-att",
        name="HTTP Attachment URL",
        output_format="url",
        sort_order=3,
    )
    f_list_att = await _seed_editable_field(
        api_env.seed,
        workspace_id=api_env.workspace_id,
        project_id=proj_id,
        created_by_id=ws_admin.id,
        slug="list-att",
        name="List Att",
        output_format="multi_select",
        output_format_metadata={"options": [{"value": "safe", "label": "Safe"}]},
        sort_order=4,
    )
    f_dict_att = await _seed_editable_field(
        api_env.seed,
        workspace_id=api_env.workspace_id,
        project_id=proj_id,
        created_by_id=ws_admin.id,
        slug="dict-att",
        name="Dict Att",
        output_format="select",
        output_format_metadata={"options": [{"value": "opt", "label": "Opt"}]},
        sort_order=5,
    )
    f_principal_dict = await _seed_editable_field(
        api_env.seed,
        workspace_id=api_env.workspace_id,
        project_id=proj_id,
        created_by_id=ws_admin.id,
        slug="principal-obj",
        name="Owner Info",
        output_format="text",
        sort_order=6,
    )
    f_principal_list = await _seed_editable_field(
        api_env.seed,
        workspace_id=api_env.workspace_id,
        project_id=proj_id,
        created_by_id=ws_admin.id,
        slug="principal-list",
        name="Reviewers Info",
        output_format="multi_select",
        output_format_metadata={"options": [{"value": "x"}]},
        sort_order=7,
    )
    f_email_text = await _seed_editable_field(
        api_env.seed,
        workspace_id=api_env.workspace_id,
        project_id=proj_id,
        created_by_id=ws_admin.id,
        slug="email-text",
        name="Contact",
        output_format="text",
        sort_order=8,
    )

    secret_pid = str(uuid.uuid4())
    values_to_seed: list[tuple[CustomFieldDefinition, Any]] = [
        (
            f_md_text,
            (
                f"Keep https://example.org/ok "
                f"![img](attachment://att_{att1}) "
                f"[raw](ATTACHMENT://{att2}) "
                f'<img src="/api/v1/%61ttachments/{att3}"> '
                f"bare /api/v1/attachments/{att4}/content"
            ),
        ),
        (f_url_att, f"attachment://att_{att1}"),
        (f_url_http_att, f"https://kanban.internal.test/api/v1/%61ttachments/{att2}/content"),
        (
            f_list_att,
            [
                "safe-item",
                f"attachment://att_{att1}",
                f"attachment://{att2}",
                f"/api/v1/attachments/{att3}",
            ],
        ),
        (
            f_dict_att,
            {
                "value": "opt",
                "label": f"See attachment://att_{att1}",
                "href": f"/api/v1/attachments/{att3}",
            },
        ),
        (
            f_principal_dict,
            {
                "principal_id": secret_pid,
                "email": "alice.secret@corp.internal",
                "password_hash": "$argon2id$leak",
                "oauth_subject": "oidc|secret-sub",
                "display_name": "Alice Secret",
                "kind": "member",
            },
        ),
        (
            f_principal_list,
            [
                {
                    "user_id": secret_pid,
                    "email": "bob.secret@corp.internal",
                    "display_name": "Bob Secret",
                    "kind": "member",
                }
            ],
        ),
        (f_email_text, "Escalation owner: carol.hidden@corp.internal"),
    ]
    for defn, val in values_to_seed:
        api_env.seed.add(
            IssueCustomFieldValue(
                workspace_id=api_env.workspace_id,
                project_id=proj_id,
                issue_id=iss_id,
                field_id=defn.id,
                value_json=val,
                updated_by_id=ws_admin.id,
            )
        )
    await api_env.seed.commit()

    # 1. Restricted share: show_fields=True, show_attachments=False, show_assignees=False
    share_id, tok_restricted = await _create_share(
        as_principal(ws_admin, aal_level=2),
        "P6S",
        name="Restricted Fields",
        show_fields=True,
        show_assignees=False,
        show_attachments=False,
    )

    api_env.resolver.principal = None
    r_list = await api_env.client.get(f"/api/v1/public/shares/{tok_restricted}/issues")
    r_detail = await api_env.client.get(f"/api/v1/public/shares/{tok_restricted}/issues/P6S-1")
    assert r_list.status_code == 200
    assert r_detail.status_code == 200

    for resp_obj, payload in (
        (r_list, r_list.json()["items"][0]),
        (r_detail, r_detail.json()),
    ):
        body_text = resp_obj.text
        for forbidden_att in (str(att1), str(att2), str(att3), str(att4)):
            assert forbidden_att not in body_text
        assert "attachment://" not in body_text.lower()
        assert "/api/v1/attachments/" not in body_text.lower()
        assert "%61ttachments" not in body_text.lower()
        assert "alice.secret@corp.internal" not in body_text
        assert "bob.secret@corp.internal" not in body_text
        assert "carol.hidden@corp.internal" not in body_text
        assert "Alice Secret" not in body_text
        assert "Bob Secret" not in body_text
        assert secret_pid not in body_text
        assert "$argon2id$leak" not in body_text
        assert "oidc|secret-sub" not in body_text

        cf_map = {cf["slug"]: cf["value"] for cf in payload["custom_fields"]}
        assert "https://example.org/ok" in str(cf_map["md-leak"])
        assert cf_map["url-att"] == ""
        assert cf_map["url-http-att"] == ""
        assert cf_map["list-att"] == ["safe-item", "", "", ""]
        assert cf_map["dict-att"] == {"value": "opt", "label": "See ", "href": ""}
        assert "principal-obj" not in cf_map
        assert "principal-list" not in cf_map
        assert cf_map["email-text"] == "Escalation owner: [REDACTED:EMAIL]"

    # 2. Enable show_assignees=True via PATCH: display_name appears, private keys stay stripped
    patch_resp = await as_principal(ws_admin, aal_level=2).patch(
        f"/api/v1/projects/P6S/public-shares/{share_id}",
        json={"metadata_policy": {"show_assignees": True}},
    )
    assert patch_resp.status_code == 200

    api_env.resolver.principal = None
    r_assignees_on = await api_env.client.get(
        f"/api/v1/public/shares/{tok_restricted}/issues/P6S-1"
    )
    assert r_assignees_on.status_code == 200
    body_on = r_assignees_on.text
    assert "alice.secret@corp.internal" not in body_on
    assert "bob.secret@corp.internal" not in body_on
    assert "carol.hidden@corp.internal" not in body_on
    assert secret_pid not in body_on
    assert "$argon2id$leak" not in body_on
    assert "oidc|secret-sub" not in body_on

    cf_on = {cf["slug"]: cf["value"] for cf in r_assignees_on.json()["custom_fields"]}
    assert cf_on["principal-obj"] == {"display_name": "Alice Secret", "kind": "member"}
    assert cf_on["principal-list"] == [{"display_name": "Bob Secret", "kind": "member"}]


def test_sec_pubshr_006_user_field_types_omitted_when_show_assignees_false() -> None:
    """User/member/person/principal/assignee field types are omitted when show_assignees=False."""
    policy_hidden = svc.parse_metadata_policy({"show_fields": True, "show_assignees": False})
    policy_shown = svc.parse_metadata_policy({"show_fields": True, "show_assignees": True})

    for fmt in ("user", "users", "member", "members", "person", "principal", "assignee"):
        res_hidden = svc._sanitize_public_custom_field_value(  # noqa: SLF001
            {"display_name": "Alice", "email": "alice@corp.test", "kind": "member"},
            output_format=fmt,
            policy=policy_hidden,
        )
        assert res_hidden is svc._OMIT_CUSTOM_FIELD  # noqa: SLF001

        res_shown = svc._sanitize_public_custom_field_value(  # noqa: SLF001
            {"display_name": "Alice", "email": "alice@corp.test", "kind": "member"},
            output_format=fmt,
            policy=policy_shown,
        )
        assert res_shown == {"display_name": "Alice", "kind": "member"}

    # Principal dict with only private keys returns _OMIT_CUSTOM_FIELD even when show_assignees=True
    assert (
        svc._sanitize_public_custom_field_value(  # noqa: SLF001
            {"email": "only-email@corp.test", "principal_id": str(uuid.uuid4())},
            output_format="user",
            policy=policy_shown,
        )
        is svc._OMIT_CUSTOM_FIELD  # noqa: SLF001
    )

    # kind="user" + name triggers _is_principal_dict even without email/display_name
    assert (
        svc._sanitize_public_custom_field_value(  # noqa: SLF001
            {"name": "Bob", "kind": "user"},
            output_format="text",
            policy=policy_hidden,
        )
        is svc._OMIT_CUSTOM_FIELD  # noqa: SLF001
    )
    assert svc._sanitize_public_custom_field_value(  # noqa: SLF001
        {"name": "Bob", "kind": "user"},
        output_format="text",
        policy=policy_shown,
    ) == {"name": "Bob", "kind": "user"}


# ---------------------------------------------------------------------------
# Category 3: Environment & Mode Compatibility Parity
# ---------------------------------------------------------------------------


@pytest.mark.committed_db
@pytest.mark.asyncio
async def test_sec_pubshr_006_mode_parity_show_fields_disabled_and_scripted(
    api_env: ApiEnv,
    make_user: Callable[..., Awaitable[SeededUser]],
    make_project: Callable[..., Awaitable[uuid.UUID]],
    as_principal: Callable[..., httpx.AsyncClient],
) -> None:
    """show_fields=False, disabled editable fields, scripted fields, and PATCH parity work."""
    ws_admin = await make_user("pub006_par_admin", workspace_role="WORKSPACE_ADMIN")
    await _enroll_totp(api_env, ws_admin)

    proj_id = await make_project("P6M", created_by=ws_admin)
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
    seq = (
        await api_env.seed.execute(text("SELECT allocate_issue_sequence(:pid)"), {"pid": proj_id})
    ).scalar_one()

    att_id = uuid.uuid4()
    iss_id = await create_registered_object(
        api_env.seed,
        api_env.workspace_id,
        kind="issue",
        key="P6M-1",
        title="Parity Check",
        project_id=proj_id,
        created_by_id=ws_admin.id,
    )
    api_env.seed.add(
        Issue(
            id=iss_id,
            workspace_id=api_env.workspace_id,
            project_id=proj_id,
            sequence_id=seq,
            summary="Parity Check",
            description_markdown=f"Desc ![a](attachment://att_{att_id})",
            state_id=st_id,
            priority_id=pr_id,
            board_rank="a0",
            created_by_id=ws_admin.id,
        )
    )
    await api_env.seed.flush()

    f_active = await _seed_editable_field(
        api_env.seed,
        workspace_id=api_env.workspace_id,
        project_id=proj_id,
        created_by_id=ws_admin.id,
        slug="active-cf",
        name="Active",
        output_format="text",
        is_enabled=True,
    )
    f_disabled = await _seed_editable_field(
        api_env.seed,
        workspace_id=api_env.workspace_id,
        project_id=proj_id,
        created_by_id=ws_admin.id,
        slug="disabled-cf",
        name="Disabled",
        output_format="text",
        is_enabled=False,
    )
    f_scripted = CustomFieldDefinition(
        workspace_id=api_env.workspace_id,
        project_id=proj_id,
        slug="scripted-cf",
        name="Scripted",
        field_kind="scripted",
        tier="wasm",
        output_format="number",
        output_format_metadata={},
        script_source="return 7;",
        manifest_sha256=hashlib.sha256(b"scripted:scripted-cf").digest(),
        created_by_id=ws_admin.id,
    )
    api_env.seed.add(f_scripted)
    await api_env.seed.flush()

    api_env.seed.add_all(
        [
            IssueCustomFieldValue(
                workspace_id=api_env.workspace_id,
                project_id=proj_id,
                issue_id=iss_id,
                field_id=f_active.id,
                value_json=f"Public value attachment://att_{att_id}",
                updated_by_id=ws_admin.id,
            ),
            IssueCustomFieldValue(
                workspace_id=api_env.workspace_id,
                project_id=proj_id,
                issue_id=iss_id,
                field_id=f_disabled.id,
                value_json="Should never appear",
                updated_by_id=ws_admin.id,
            ),
            CustomFieldValue(
                workspace_id=api_env.workspace_id,
                project_id=proj_id,
                issue_id=iss_id,
                field_id=f_scripted.id,
                script_version=1,
                user_access_hash=b"",
                value_json=777,
                last_latency_ms=1,
                expires_at=datetime.now(UTC),
            ),
        ]
    )
    await api_env.seed.commit()

    share_id, tok = await _create_share(
        as_principal(ws_admin, aal_level=2),
        "P6M",
        name="Mode Parity",
        show_fields=False,
        show_assignees=False,
        show_attachments=False,
    )

    api_env.resolver.principal = None
    r_off_list = await api_env.client.get(f"/api/v1/public/shares/{tok}/issues")
    r_off_det = await api_env.client.get(f"/api/v1/public/shares/{tok}/issues/P6M-1")
    assert r_off_list.status_code == 200
    assert r_off_det.status_code == 200
    assert r_off_list.json()["items"][0]["custom_fields"] == []
    assert r_off_det.json()["custom_fields"] == []
    assert str(att_id) not in r_off_det.text
    assert r_off_det.headers.get("cache-control") == "no-store, max-age=0"
    assert r_off_det.headers.get("x-robots-tag") == "noindex, nofollow, noarchive"

    # Toggle show_fields=True -> only enabled editable field appears, attachment stripped
    await as_principal(ws_admin, aal_level=2).patch(
        f"/api/v1/projects/P6M/public-shares/{share_id}",
        json={"metadata_policy": {"show_fields": True}},
    )
    api_env.resolver.principal = None
    r_on = await api_env.client.get(f"/api/v1/public/shares/{tok}/issues/P6M-1")
    assert r_on.status_code == 200
    cfs = r_on.json()["custom_fields"]
    assert [cf["slug"] for cf in cfs] == ["active-cf"]
    assert cfs[0]["value"] == "Public value "
    assert "Should never appear" not in r_on.text
    assert "scripted-cf" not in r_on.text

    # Toggle show_attachments=True -> attachment URI reappears cleanly
    await as_principal(ws_admin, aal_level=2).patch(
        f"/api/v1/projects/P6M/public-shares/{share_id}",
        json={"metadata_policy": {"show_attachments": True}},
    )
    api_env.resolver.principal = None
    r_att_on = await api_env.client.get(f"/api/v1/public/shares/{tok}/issues/P6M-1")
    assert r_att_on.status_code == 200
    assert r_att_on.json()["custom_fields"][0]["value"] == f"Public value attachment://att_{att_id}"


# ---------------------------------------------------------------------------
# Category 4: Resource, Concurrency & Boundary Limits
# ---------------------------------------------------------------------------


def test_sec_pubshr_006_schema_rejects_non_allowlisted_and_oversized_values() -> None:
    """PublicShareCustomFieldValue enforces strict allowlist and size/depth bounds."""
    # Valid display shapes
    valid_values: list[PublicCustomFieldValueType] = [
        "text value",
        42,
        3.14,
        True,
        False,
        None,
        ["a", 1, 2.5, True, None],
        {"value": 3, "label": "P1", "status": True, "text": None, "color_token": "info"},
        [{"value": "a", "label": "A"}, "plain"],
    ]
    for valid_val in valid_values:
        dto = PublicShareCustomFieldValue(
            slug="f",
            name="Field",
            output_format="text",
            value=valid_val,
        )
        assert dto.value == valid_val

    # Arbitrary non-allowlisted Python objects, non-finite floats, nested & oversized containers
    class _ArbitraryObj:
        pass

    invalid_values: list[Any] = [
        object(),
        _ArbitraryObj(),
        {1, 2, 3},
        ("tuple",),
        b"raw-bytes",
        uuid.uuid4(),
        datetime.now(UTC),
        float("nan"),
        float("inf"),
        float("-inf"),
        "x" * (MAX_PUBLIC_CUSTOM_FIELD_STRING_LEN + 1),
        {"nested": {"deep": "nope"}},
        {"nested_list": ["nope"]},
        [["nested_list"]],
        [{"nested": {"deep": 1}}],
        {1: "non-str-key"},
        {"": "empty-key"},
        {"k" * (MAX_PUBLIC_CUSTOM_FIELD_DICT_KEY_LEN + 1): "long-key"},
        ["item"] * (MAX_PUBLIC_CUSTOM_FIELD_LIST_ITEMS + 1),
        {f"k{i}": i for i in range(MAX_PUBLIC_CUSTOM_FIELD_DICT_KEYS + 1)},
        [{"a": object()}],
        [b"bytes-in-list"],
        {"count": 3, "active": True, "note": None},
    ]
    for bad_val in invalid_values:
        with pytest.raises(ValidationError):
            PublicShareCustomFieldValue(
                slug="f",
                name="Field",
                output_format="text",
                value=bad_val,
            )


def test_sec_pubshr_006_service_sanitizer_handles_malformed_and_oversized_inputs() -> None:
    """Malformed, deep, oversized, or hostile value_json normalizes without ValidationError."""
    policy = svc.parse_metadata_policy({"show_fields": True, "show_attachments": False})
    att_id = uuid.uuid4()

    # Principal-like hostile dict with email is omitted completely when show_assignees=False
    assert (
        svc._sanitize_public_custom_field_value(  # noqa: SLF001
            {"email": "drop@corp.test", "nested": {"inner": f"attachment://att_{att_id}"}},
            output_format="text",
            policy=policy,
        )
        is svc._OMIT_CUSTOM_FIELD  # noqa: SLF001
    )

    # Non-principal hostile dict: oversized keys, non-allowlisted key, nested objs, attachment URI
    hostile_dict: dict[object, Any] = {
        "": "ignored-empty-key",
        "secret": "drop-secret",
        "custom_unlisted_key": "drop-unlisted",
        "nested": {"inner": f"attachment://att_{att_id}"},
        "nested_list": [f"/api/v1/attachments/{att_id}"],
        "label": f"keep https://example.com/ok attachment://att_{att_id}",
    }
    for i in range(50):
        hostile_dict[f"extra_{i}"] = i

    clean_dict = svc._sanitize_public_custom_field_value(  # noqa: SLF001
        hostile_dict,
        output_format="text",
        policy=policy,
    )
    dto_d = PublicShareCustomFieldValue(
        slug="hd",
        name="Hostile Dict",
        output_format="text",
        value=cast("PublicCustomFieldValueType", clean_dict),
    )
    assert isinstance(dto_d.value, dict)
    assert len(dto_d.value) <= MAX_PUBLIC_CUSTOM_FIELD_DICT_KEYS
    assert str(att_id) not in str(dto_d.value)
    assert "drop-secret" not in str(dto_d.value)
    assert "drop-unlisted" not in str(dto_d.value)
    assert "custom_unlisted_key" not in dto_d.value
    assert dto_d.value["label"] == "keep https://example.com/ok "

    # Deep nested lists + oversized list + arbitrary Python object
    hostile_list: list[Any] = [
        ["nested-sublist"],
        {"nested": {"bad": 1}, "label": f"Item ![x](attachment://{att_id})"},
        object(),
        float("nan"),
        *([f"val_{i}"] for i in range(10)),
        *[f"s_{i}" for i in range(120)],
    ]
    clean_list = svc._sanitize_public_custom_field_value(  # noqa: SLF001
        hostile_list,
        output_format="multi_select",
        policy=policy,
    )
    dto_l = PublicShareCustomFieldValue(
        slug="hl",
        name="Hostile List",
        output_format="multi_select",
        value=cast("PublicCustomFieldValueType", clean_list),
    )
    assert isinstance(dto_l.value, list)
    assert len(dto_l.value) <= MAX_PUBLIC_CUSTOM_FIELD_LIST_ITEMS
    assert str(att_id) not in str(dto_l.value)

    # Non-http string and query-bearing http attachment URL in _strip_http_attachment_urls
    assert svc._strip_http_attachment_urls("plain text") == "plain text"  # noqa: SLF001
    assert (
        svc._strip_http_attachment_urls(  # noqa: SLF001
            f"Download https://kanban.example.com/api/v1/attachments/{att_id}?download=1."
        )
        == "Download ."
    )

    # Non-finite float, oversized string, and unknown object coerce safely
    assert (
        svc._sanitize_public_custom_field_value(  # noqa: SLF001
            float("inf"), output_format="number", policy=policy
        )
        is None
    )
    assert (
        svc._sanitize_public_custom_field_value(  # noqa: SLF001
            object(), output_format="text", policy=policy
        )
        is None
    )
    long_str = svc._sanitize_public_custom_field_value(  # noqa: SLF001
        "a" * (MAX_PUBLIC_CUSTOM_FIELD_STRING_LEN + 500),
        output_format="text",
        policy=policy,
    )
    assert isinstance(long_str, str)
    assert len(long_str) == MAX_PUBLIC_CUSTOM_FIELD_STRING_LEN


@pytest.mark.committed_db
@pytest.mark.asyncio
async def test_sec_pubshr_006_malformed_db_payload_no_500_and_rls_concurrency(  # noqa: PLR0915
    api_env: ApiEnv,
    make_user: Callable[..., Awaitable[SeededUser]],
    make_project: Callable[..., Awaitable[uuid.UUID]],
    as_principal: Callable[..., httpx.AsyncClient],
) -> None:
    """Malformed DB JSONB never triggers HTTP 500; kanban_app FORCE RLS and concurrency hold."""
    ws_admin = await make_user("pub006_rls_admin", workspace_role="WORKSPACE_ADMIN")
    await _enroll_totp(api_env, ws_admin)

    proj_id = await make_project("P6R", created_by=ws_admin)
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
    seq = (
        await api_env.seed.execute(text("SELECT allocate_issue_sequence(:pid)"), {"pid": proj_id})
    ).scalar_one()

    att_id = uuid.uuid4()
    iss_id = await create_registered_object(
        api_env.seed,
        api_env.workspace_id,
        kind="issue",
        key="P6R-1",
        title="Malformed DB JSONB",
        project_id=proj_id,
        created_by_id=ws_admin.id,
    )
    api_env.seed.add(
        Issue(
            id=iss_id,
            workspace_id=api_env.workspace_id,
            project_id=proj_id,
            sequence_id=seq,
            summary="Malformed DB JSONB",
            description_markdown="Clean",
            state_id=st_id,
            priority_id=pr_id,
            board_rank="a0",
            created_by_id=ws_admin.id,
        )
    )
    await api_env.seed.flush()

    f_deep = await _seed_editable_field(
        api_env.seed,
        workspace_id=api_env.workspace_id,
        project_id=proj_id,
        created_by_id=ws_admin.id,
        slug="deep-malformed",
        name="Deep Malformed",
        output_format="text",
    )
    f_email_dict = await _seed_editable_field(
        api_env.seed,
        workspace_id=api_env.workspace_id,
        project_id=proj_id,
        created_by_id=ws_admin.id,
        slug="email-dict",
        name="Email Dict",
        output_format="text",
    )
    f_oversized = await _seed_editable_field(
        api_env.seed,
        workspace_id=api_env.workspace_id,
        project_id=proj_id,
        created_by_id=ws_admin.id,
        slug="oversized-list",
        name="Oversized List",
        output_format="multi_select",
    )
    api_env.seed.add_all(
        [
            IssueCustomFieldValue(
                workspace_id=api_env.workspace_id,
                project_id=proj_id,
                issue_id=iss_id,
                field_id=f_deep.id,
                value_json={
                    "label": "Safe",
                    "deep": {"l2": {"l3": f"attachment://att_{att_id}"}},
                    "secret": "leak-secret",
                },
                updated_by_id=ws_admin.id,
            ),
            IssueCustomFieldValue(
                workspace_id=api_env.workspace_id,
                project_id=proj_id,
                issue_id=iss_id,
                field_id=f_email_dict.id,
                value_json={
                    "display_name": "Hidden User",
                    "email": "leak@corp.internal",
                },
                updated_by_id=ws_admin.id,
            ),
            IssueCustomFieldValue(
                workspace_id=api_env.workspace_id,
                project_id=proj_id,
                issue_id=iss_id,
                field_id=f_oversized.id,
                value_json=[f"tag_{i}" for i in range(100)] + [f"attachment://att_{att_id}"],
                updated_by_id=ws_admin.id,
            ),
        ]
    )

    # Seed an isolated second workspace + project with custom field that MUST NOT leak under RLS
    ws_other = await create_workspace(api_env.seed, name="Other Tenant")
    other_admin_id = await create_user(
        api_env.seed, ws_other, handle="@other6", display_name="Other Admin"
    )
    other_proj = await create_project(
        api_env.seed, ws_other, identifier="OTH6", created_by_id=other_admin_id
    )
    other_st = (
        await api_env.seed.execute(
            text("SELECT id FROM workflow_states WHERE project_id = :pid AND is_default = true"),
            {"pid": other_proj},
        )
    ).scalar_one()
    other_pr = (
        await api_env.seed.execute(
            text("SELECT id FROM project_priorities WHERE project_id = :pid AND is_default = true"),
            {"pid": other_proj},
        )
    ).scalar_one()
    other_seq = (
        await api_env.seed.execute(
            text("SELECT allocate_issue_sequence(:pid)"), {"pid": other_proj}
        )
    ).scalar_one()
    other_iss = await create_registered_object(
        api_env.seed,
        ws_other,
        kind="issue",
        key="OTH6-1",
        title="Cross Tenant Issue",
        project_id=other_proj,
        created_by_id=other_admin_id,
    )
    api_env.seed.add(
        Issue(
            id=other_iss,
            workspace_id=ws_other,
            project_id=other_proj,
            sequence_id=other_seq,
            summary="Cross Tenant Issue",
            state_id=other_st,
            priority_id=other_pr,
            board_rank="a0",
            created_by_id=other_admin_id,
        )
    )
    await api_env.seed.flush()
    other_cf = await _seed_editable_field(
        api_env.seed,
        workspace_id=ws_other,
        project_id=other_proj,
        created_by_id=other_admin_id,
        slug="tenant-secret",
        name="Tenant Secret",
        output_format="text",
    )
    api_env.seed.add(
        IssueCustomFieldValue(
            workspace_id=ws_other,
            project_id=other_proj,
            issue_id=other_iss,
            field_id=other_cf.id,
            value_json="TOP-SECRET-OTHER-TENANT",
            updated_by_id=other_admin_id,
        )
    )
    await rebuild_era(api_env.seed, ws_other)
    await api_env.seed.commit()

    _, tok_closed = await _create_share(
        as_principal(ws_admin, aal_level=2),
        "P6R",
        name="Closed Concurrency",
        show_fields=True,
        show_assignees=False,
        show_attachments=False,
    )
    _, tok_open = await _create_share(
        as_principal(ws_admin, aal_level=2),
        "P6R",
        name="Open Concurrency",
        show_fields=True,
        show_assignees=True,
        show_attachments=True,
    )

    api_env.resolver.principal = None

    # Concurrent mixed-policy bursts verify zero 500s and zero cross-policy contamination
    async def _fetch(tok: str) -> tuple[int, dict[str, Any]]:
        r = await api_env.client.get(f"/api/v1/public/shares/{tok}/issues/P6R-1")
        return r.status_code, r.json()

    results = await asyncio.gather(
        *[_fetch(tok_closed) for _ in range(4)],
        *[_fetch(tok_open) for _ in range(4)],
    )
    for code, body in results:
        assert code == 200
        cf_map = {cf["slug"]: cf["value"] for cf in body["custom_fields"]}
        assert cf_map["deep-malformed"] == {"label": "Safe"}
        assert len(cf_map["oversized-list"]) == MAX_PUBLIC_CUSTOM_FIELD_LIST_ITEMS
        assert "leak@corp.internal" not in str(body)
        assert "TOP-SECRET-OTHER-TENANT" not in str(body)

    for _, body in results[:4]:
        assert str(att_id) not in str(body)
        assert "Hidden User" not in str(body)
    for _, body in results[4:]:
        cf_open = {cf["slug"]: cf["value"] for cf in body["custom_fields"]}
        assert cf_open["email-dict"] == {"display_name": "Hidden User"}

    # Verify non-superuser kanban_app FORCE RLS blocks cross-workspace IssueCustomFieldValue read
    app = api_env.client._transport.app  # type: ignore[attr-defined]  # noqa: SLF001
    rls_factory: RLSSessionFactory = app.state.session_factory
    share_principal_id = (
        await api_env.seed.execute(
            text(
                "SELECT share_principal_id FROM project_public_shares "
                "WHERE project_id = :pid LIMIT 1"
            ),
            {"pid": proj_id},
        )
    ).scalar_one()

    ctx = RLSContext(
        principal_id=share_principal_id,
        workspace_id=api_env.workspace_id,
        token_scopes=("read",),
        aal_level=1,
        ephemeral_project_id=proj_id,
        credential_projects=(proj_id,),
        credential_capability_mask=1,
        read_only=True,
    )
    async with rls_factory.session(ctx) as rls_sess:
        cross_rows = (
            await rls_sess.execute(
                text("SELECT value_json FROM issue_custom_field_values WHERE workspace_id = :ws"),
                {"ws": ws_other},
            )
        ).all()
        assert cross_rows == []
        # Also verify direct _hydrate_public_issues omits synthetic user-typed rows
        with patch.object(svc, "_USER_CUSTOM_FIELD_FORMATS", frozenset({"text"})):
            async with svc.open_public_share_session(rls_factory, tok_closed) as bundle:
                res = await svc.get_public_issue(bundle, "P6R-1")
                assert [cf.slug for cf in res.custom_fields] == ["oversized-list"]
