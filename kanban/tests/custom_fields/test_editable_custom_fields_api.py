# Copyright 2026 Kanban Platform Contributors
# Apache-2.0 License. See LICENSE for details.
"""Comprehensive unit & REST API tests for Editable Custom Fields (KAN-577)."""

from __future__ import annotations

from datetime import UTC, datetime
from typing import TYPE_CHECKING, Any

import pytest
from sqlalchemy import text

from kanban.api.deps import PrincipalContext
from kanban.content.unicode_guard import ContentNormalizeError
from kanban.custom_fields.manifest import compute_field_manifest_sha256
from kanban.custom_fields.output_formats import (
    check_no_surrogates,
    parse_editable_format_metadata,
    scrub_editable_field_value,
    validate_editable_field_value,
)

if TYPE_CHECKING:
    import uuid
    from collections.abc import Awaitable, Callable

    import httpx

    from kanban.tests.api.conftest import ApiEnv, SeededUser

pytestmark = pytest.mark.committed_db


def _as_admin_aal2(api_env: ApiEnv, user: SeededUser) -> httpx.AsyncClient:
    api_env.resolver.principal = PrincipalContext(
        principal_id=user.id,
        workspace_id=user.workspace_id,
        token_scopes=("session",),
        aal_level=2,
    )
    return api_env.client


def _as_user_aal1(api_env: ApiEnv, user: SeededUser) -> httpx.AsyncClient:
    api_env.resolver.principal = PrincipalContext(
        principal_id=user.id,
        workspace_id=user.workspace_id,
        token_scopes=("session",),
        aal_level=1,
    )
    return api_env.client


def test_editable_validators_and_metadata_unit() -> None:  # noqa: PLR0915
    """Validate all 7 editable formats, bounds, schemes, surrogates, and scrubbing."""
    # Surrogates
    with pytest.raises(ContentNormalizeError) as exc_surr:
        check_no_surrogates(["ok", {"bad": "hello\ud800world"}])
    assert exc_surr.value.code == "INVALID_UTF8_SURROGATE"

    # Metadata validation errors
    with pytest.raises(ValueError, match="Invalid editable output_format"):
        parse_editable_format_metadata("unsupported_type", {})

    with pytest.raises(ValueError, match="at least 1 item"):
        parse_editable_format_metadata("select", {"options": []})

    with pytest.raises(ValueError, match="Duplicate select option value"):
        parse_editable_format_metadata(
            "select",
            {"options": [{"value": "dup"}, {"value": "dup"}]},
        )

    with pytest.raises(ValueError, match="min_value cannot exceed max_value"):
        parse_editable_format_metadata(
            "number",
            {"min_value": 50.0, "max_value": 10.0},
        )

    with pytest.raises(ValueError, match="min_date cannot be after max_date"):
        parse_editable_format_metadata(
            "date",
            {"min_date": "2026-12-31", "max_date": "2026-01-01"},
        )

    with pytest.raises(ValueError, match="YYYY-MM-DD"):
        parse_editable_format_metadata(
            "date",
            {"min_date": "not-a-date"},
        )

    with pytest.raises(ValueError, match="Invalid regular expression"):
        parse_editable_format_metadata(
            "text",
            {"pattern": "[unclosed-regex"},
        )

    with pytest.raises(ValueError, match="nested quantifiers"):
        parse_editable_format_metadata(
            "text",
            {"pattern": "(a+)+$"},
        )

    # 1. text validator
    text_meta = parse_editable_format_metadata(
        "text", {"max_length": 64, "pattern": r"^[0-9.]+$", "monospace": True}
    )
    assert validate_editable_field_value("text", text_meta, "  10.42.0.19\u200b  ") == "10.42.0.19"
    with pytest.raises(TypeError):
        validate_editable_field_value("text", text_meta, 123)
    with pytest.raises(ValueError, match="exceeds"):
        validate_editable_field_value(
            "text", parse_editable_format_metadata("text", {"max_length": 10}), "x" * 25
        )
    with pytest.raises(ValueError, match="pattern"):
        validate_editable_field_value("text", text_meta, "not-an-ip")

    # 2. url validator (reject javascript:, data:, vbscript:, //, embedded creds, >2048)
    url_meta = parse_editable_format_metadata(
        "url", {"allowed_schemes": ["https"], "allowed_host_suffixes": ["thumbsup.dev"]}
    )
    assert (
        validate_editable_field_value(
            "url",
            url_meta,
            "https://docs.thumbsup.dev/runbooks/auth",
        )
        == "https://docs.thumbsup.dev/runbooks/auth"
    )
    for hostile_url in (
        "javascript:alert(1)",
        "data:text/html,<script>alert(1)</script>",
        "vbscript:msgbox(1)",
        "//evil.example.com/payload",
        "https://user:pass@docs.thumbsup.dev/secret",
        "http://docs.thumbsup.dev/cleartext",
        "https://untrusted.example.org/page",
        "https://docs.thumbsup.dev/" + ("a" * 2050),
        "",
        42,
    ):
        with pytest.raises((ValueError, TypeError)):
            validate_editable_field_value("url", url_meta, hostile_url)

    # 3. number validator (reject bool, NaN, Infinity, bounds)
    num_meta = parse_editable_format_metadata("number", {"min_value": 0, "max_value": 100})
    assert validate_editable_field_value("number", num_meta, 42.5) == 42.5
    assert (
        validate_editable_field_value(
            "number",
            parse_editable_format_metadata("number", {"maximum_fraction_digits": 0}),
            42.6,
        )
        == 43
    )
    for bad_num in (True, False, float("nan"), float("inf"), "42", -1, 101):
        with pytest.raises((ValueError, TypeError)):
            validate_editable_field_value("number", num_meta, bad_num)

    # 4. select & multi_select validators
    sel_raw: dict[str, Any] = {
        "options": [
            {"value": "low", "label": "Low", "color_token": "info"},
            {"value": "critical", "label": "Critical", "color_token": "danger"},
        ],
    }
    sel_meta = parse_editable_format_metadata("select", sel_raw)
    assert validate_editable_field_value("select", sel_meta, "critical") == "critical"
    with pytest.raises(ValueError, match="not in configured options"):
        validate_editable_field_value("select", sel_meta, "unknown")
    with pytest.raises(TypeError):
        validate_editable_field_value("select", sel_meta, ["critical"])

    ms_meta = parse_editable_format_metadata("multi_select", {**sel_raw, "max_selections": 2})
    assert validate_editable_field_value(
        "multi_select", ms_meta, ["critical", "low", "critical"]
    ) == ["critical", "low"]
    with pytest.raises(TypeError):
        validate_editable_field_value("multi_select", ms_meta, "not-a-list")
    with pytest.raises(TypeError):
        validate_editable_field_value("multi_select", ms_meta, [123])
    with pytest.raises(ValueError, match="not in configured options"):
        validate_editable_field_value("multi_select", ms_meta, ["bad-opt"])
    with pytest.raises(ValueError, match="exceeds maximum allowed"):
        validate_editable_field_value(
            "multi_select",
            parse_editable_format_metadata("multi_select", {**sel_raw, "max_selections": 1}),
            ["low", "critical"],
        )

    # 5. date validator
    date_meta = parse_editable_format_metadata(
        "date", {"min_date": "2026-01-01", "max_date": "2026-12-31"}
    )
    assert validate_editable_field_value("date", date_meta, "2026-11-15") == "2026-11-15"
    for bad_date in ("2026-02-30", "11/15/2026", "2025-12-31", "2027-01-01", 20261115):
        with pytest.raises((ValueError, TypeError)):
            validate_editable_field_value("date", date_meta, bad_date)

    # 6. boolean validator
    bool_meta = parse_editable_format_metadata("boolean", {})
    assert validate_editable_field_value("boolean", bool_meta, value=True) is True
    assert validate_editable_field_value("boolean", bool_meta, value=False) is False
    for bad_bool in ("true", 1, 0, None):
        with pytest.raises(TypeError):
            validate_editable_field_value("boolean", bool_meta, bad_bool)

    with pytest.raises(ValueError, match="Unsupported editable format"):
        validate_editable_field_value("unknown_fmt", bool_meta, value=True)

    # Manifest sha256 nullable script_source / tier support
    digest = compute_field_manifest_sha256(
        script_source=None,
        wasm_module_sha256=None,
        tier=None,
        target_scope="PROJECT",
        credential_mode="INVOKING_USER",
        output_format="url",
        output_format_metadata={"allowed_schemes": ["https"]},
        egress_allowlist=[],
    )
    assert len(digest) == 32
    assert len(digest.hex()) == 64

    # Read-path scrubbing
    fake_tok = "ghp_" + ("A" * 36)
    scrubbed = scrub_editable_field_value(f"token={fake_tok}")
    assert fake_tok not in str(scrubbed)
    scrubbed_list = scrub_editable_field_value([f"token={fake_tok}", "clean"])
    assert fake_tok not in str(scrubbed_list)
    assert scrub_editable_field_value(99) == 99


async def test_editable_custom_fields_end_to_end_lifecycle_and_security(  # noqa: PLR0915
    api_env: ApiEnv,
    make_user: Callable[..., Awaitable[SeededUser]],
    make_project: Callable[..., Awaitable[uuid.UUID]],
) -> None:
    """Verify CRUD, PUT/PATCH, IssueCreate/IssuePatch/LOD, RBAC, 409 locks, and secret checks."""
    admin = await make_user("admin", workspace_role="WORKSPACE_ADMIN")
    member = await make_user("member")
    viewer = await make_user("viewer")
    restricted_editor = await make_user("restricted_editor")

    _ = await make_project(
        "ECF",
        created_by=admin,
        roles={
            admin: "PROJECT_ADMIN",
            member: "MEMBER",
            viewer: "VIEWER",
            restricted_editor: "VIEWER",
        },
    )

    client_admin = _as_admin_aal2(api_env, admin)

    # 1. Invalid definition requests (scripted without script, editable with script/format)
    bad_scripted = await client_admin.post(
        "/api/v1/projects/ECF/custom-fields",
        json={
            "slug": "bad-scripted",
            "name": "Bad Scripted",
            "field_kind": "scripted",
            "output_format": "text",
        },
    )
    assert bad_scripted.status_code == 422

    bad_editable_fmt = await client_admin.post(
        "/api/v1/projects/ECF/custom-fields",
        json={
            "slug": "bad-editable-fmt",
            "name": "Bad Editable Fmt",
            "field_kind": "editable",
            "output_format": "json_table",
        },
    )
    assert bad_editable_fmt.status_code == 422

    bad_editable_script = await client_admin.post(
        "/api/v1/projects/ECF/custom-fields",
        json={
            "slug": "bad-editable-script",
            "name": "Bad Editable Script",
            "field_kind": "editable",
            "output_format": "text",
            "script_source": "scalar: 'nope'",
        },
    )
    assert bad_editable_script.status_code == 422

    # 2. Create all 7 editable field types + 1 scripted field
    defs_spec: list[dict[str, Any]] = [
        {
            "slug": "website-url",
            "name": "Website URL",
            "field_kind": "editable",
            "output_format": "url",
            "output_format_metadata": {"allowed_schemes": ["https", "http"]},
            "is_required": True,
            "show_in_create_modal": True,
            "sort_order": 1,
        },
        {
            "slug": "criticality",
            "name": "Criticality",
            "field_kind": "editable",
            "output_format": "select",
            "output_format_metadata": {
                "options": [
                    {"value": "low", "label": "Low", "color_token": "info"},
                    {"value": "medium", "label": "Medium", "color_token": "warning"},
                    {"value": "high", "label": "High", "color_token": "danger"},
                    {"value": "critical", "label": "Critical", "color_token": "danger"},
                ]
            },
            "is_required": True,
            "show_in_create_modal": True,
            "default_value": "medium",
            "sort_order": 2,
        },
        {
            "slug": "ip-address",
            "name": "IP Address",
            "field_kind": "editable",
            "output_format": "text",
            "output_format_metadata": {
                "max_length": 64,
                "monospace": True,
                "pattern": r"^[0-9a-fA-F.:]+$",
            },
            "is_required": False,
            "show_in_create_modal": True,
            "sort_order": 3,
        },
        {
            "slug": "impact-score",
            "name": "Impact Score",
            "field_kind": "editable",
            "output_format": "number",
            "output_format_metadata": {"min_value": 0, "max_value": 100, "unit_suffix": "pts"},
            "sort_order": 4,
        },
        {
            "slug": "affected-systems",
            "name": "Affected Systems",
            "field_kind": "editable",
            "output_format": "multi_select",
            "output_format_metadata": {
                "options": [
                    {"value": "auth", "label": "Auth"},
                    {"value": "billing", "label": "Billing"},
                    {"value": "edge", "label": "Edge"},
                ]
            },
            "sort_order": 5,
        },
        {
            "slug": "target-go-live",
            "name": "Target Go Live",
            "field_kind": "editable",
            "output_format": "date",
            "output_format_metadata": {},
            "sort_order": 6,
        },
        {
            "slug": "customer-facing",
            "name": "Customer Facing",
            "field_kind": "editable",
            "output_format": "boolean",
            "output_format_metadata": {"true_label": "Yes", "false_label": "No"},
            "sort_order": 7,
        },
    ]

    created_defs: dict[str, dict[str, Any]] = {}
    for spec in defs_spec:
        resp = await client_admin.post("/api/v1/projects/ECF/custom-fields", json=spec)
        assert resp.status_code == 201, resp.text
        body = resp.json()
        assert body["field_kind"] == "editable"
        assert body["tier"] is None
        assert body["script_source"] is None
        assert body["manifest_sha256"] is None
        created_defs[spec["slug"]] = body

    resp_scripted = await client_admin.post(
        "/api/v1/projects/ECF/custom-fields",
        json={
            "slug": "computed-tag",
            "name": "Computed Tag",
            "field_kind": "scripted",
            "tier": "wasm",
            "output_format": "text",
            "script_source": 'scalar: "Auto"',
        },
    )
    assert resp_scripted.status_code == 201, resp_scripted.text
    scripted_def = resp_scripted.json()

    # Update editable definition (cannot inject tier or script_source on editable field)
    resp_bad_patch = await client_admin.patch(
        f"/api/v1/projects/ECF/custom-fields/{created_defs['ip-address']['id']}",
        json={"script_source": 'scalar: "illegal"'},
    )
    assert resp_bad_patch.status_code == 422

    resp_ok_patch = await client_admin.patch(
        f"/api/v1/projects/ECF/custom-fields/{created_defs['ip-address']['id']}",
        json={"name": "Host IP Address", "sort_order": 3},
    )
    assert resp_ok_patch.status_code == 200
    assert resp_ok_patch.json()["name"] == "Host IP Address"

    # 3. Issue creation enforces required fields (website-url required; criticality default)
    client_member = _as_user_aal1(api_env, member)

    resp_missing_req = await client_member.post(
        "/api/v1/projects/ECF/issues",
        json={"summary": "Missing required URL"},
    )
    assert resp_missing_req.status_code == 422
    assert resp_missing_req.json()["code"] == "CUSTOM_FIELD_REQUIRED"

    resp_create_issue = await client_member.post(
        "/api/v1/projects/ECF/issues",
        json={
            "summary": "Auth Gateway Hardening",
            "custom_fields": {
                "website-url": "https://docs.thumbsup.dev/runbooks/auth",
                "ip-address": "10.42.0.19",
                "impact-score": 85,
                "affected-systems": ["auth", "edge"],
                "target-go-live": "2026-12-15",
                "customer-facing": True,
            },
        },
    )
    assert resp_create_issue.status_code == 201, resp_create_issue.text
    issue_body = resp_create_issue.json()
    issue_key = issue_body["key"]
    assert issue_body["custom_fields"]["website-url"] == "https://docs.thumbsup.dev/runbooks/auth"
    assert issue_body["custom_fields"]["criticality"] == "medium"  # from default_value!
    assert issue_body["custom_fields"]["ip-address"] == "10.42.0.19"
    assert issue_body["custom_fields"]["impact-score"] == 85
    assert issue_body["custom_fields"]["affected-systems"] == ["auth", "edge"]
    assert issue_body["custom_fields"]["target-go-live"] == "2026-12-15"
    assert issue_body["custom_fields"]["customer-facing"] is True

    # 4. LOD filtering: summary omits custom_fields, standard/full includes custom_fields
    resp_summary = await client_member.get(f"/api/v1/issues/{issue_key}?lod=summary")
    assert resp_summary.status_code == 200
    assert resp_summary.json().get("custom_fields") is None

    resp_full = await client_member.get(f"/api/v1/issues/{issue_key}?lod=full")
    assert resp_full.status_code == 200
    assert resp_full.json()["custom_fields"]["ip-address"] == "10.42.0.19"

    # 5. GET /api/v1/issues/{issue_key}/custom-fields returns both editable and scripted items
    resp_list_cf = await client_member.get(f"/api/v1/issues/{issue_key}/custom-fields")
    assert resp_list_cf.status_code == 200
    items_by_slug = {item["slug"]: item for item in resp_list_cf.json()}
    assert items_by_slug["website-url"]["field_kind"] == "editable"
    assert items_by_slug["website-url"]["value"] == "https://docs.thumbsup.dev/runbooks/auth"
    assert items_by_slug["computed-tag"]["field_kind"] == "scripted"

    # 6. Reject POST .../execute on editable field (422 CUSTOM_FIELD_NOT_EXECUTABLE)
    resp_exec_editable = await client_member.post(
        f"/api/v1/issues/{issue_key}/custom-fields/{created_defs['website-url']['id']}/execute"
    )
    assert resp_exec_editable.status_code == 422
    assert resp_exec_editable.json()["code"] == "CUSTOM_FIELD_NOT_EXECUTABLE"

    # 7. Reject PUT / PATCH on scripted field (422 CUSTOM_FIELD_NOT_EDITABLE)
    resp_put_scripted = await client_member.put(
        f"/api/v1/issues/{issue_key}/custom-fields/{scripted_def['slug']}",
        json={"value": "manual"},
    )
    assert resp_put_scripted.status_code == 422
    assert resp_put_scripted.json()["code"] == "CUSTOM_FIELD_NOT_EDITABLE"

    resp_patch_scripted = await client_member.patch(
        f"/api/v1/issues/{issue_key}/custom-fields",
        json={"values": {"computed-tag": "manual"}},
    )
    assert resp_patch_scripted.status_code == 422
    assert resp_patch_scripted.json()["code"] == "CUSTOM_FIELD_NOT_EDITABLE"

    # 8. Hostile URL & Secret Push Protection rejection on PUT
    for hostile_url in (
        "javascript:alert(document.cookie)",
        "data:text/html,xss",
        "//attacker.example/path",
        "https://admin:hunter2@docs.thumbsup.dev/x",
    ):
        r_bad_url = await client_member.put(
            f"/api/v1/issues/{issue_key}/custom-fields/website-url",
            json={"value": hostile_url},
        )
        assert r_bad_url.status_code == 422

    gh_secret = "ghp_" + ("B" * 36)
    resp_secret = await client_member.put(
        f"/api/v1/issues/{issue_key}/custom-fields/website-url",
        json={"value": f"https://docs.thumbsup.dev/{gh_secret}"},
    )
    assert resp_secret.status_code == 422
    assert resp_secret.json()["code"] == "SECRET_DETECTED_IN_PAYLOAD"

    # 9. Valid PUT by slug & by UUID, clearing optional field, and rejecting clearing required field
    resp_put_crit = await client_member.put(
        f"/api/v1/issues/{issue_key}/custom-fields/criticality",
        json={"value": "critical"},
    )
    assert resp_put_crit.status_code == 200
    assert resp_put_crit.json()["value"] == "critical"

    resp_clear_req = await client_member.put(
        f"/api/v1/issues/{issue_key}/custom-fields/website-url",
        json={"value": None},
    )
    assert resp_clear_req.status_code == 422
    assert resp_clear_req.json()["code"] == "CUSTOM_FIELD_REQUIRED"

    resp_clear_opt = await client_member.put(
        f"/api/v1/issues/{issue_key}/custom-fields/{created_defs['ip-address']['id']}",
        json={"value": None},
    )
    assert resp_clear_opt.status_code == 200
    assert resp_clear_opt.json()["value"] is None

    # 10. Batch PATCH and IssuePatch custom_fields
    resp_batch = await client_member.patch(
        f"/api/v1/issues/{issue_key}/custom-fields",
        json={
            "values": {
                "ip-address": "2001:db8::1",
                "impact-score": 92.5,
            }
        },
    )
    assert resp_batch.status_code == 200
    batch_map = {r["slug"]: r["value"] for r in resp_batch.json()}
    assert batch_map["ip-address"] == "2001:db8::1"
    assert batch_map["impact-score"] == 92.5

    cur_etag = (await client_member.get(f"/api/v1/issues/{issue_key}")).json()["etag"]
    resp_issue_patch = await client_member.patch(
        f"/api/v1/issues/{issue_key}",
        headers={"If-Match": cur_etag},
        json={"custom_fields": {"criticality": "high"}},
    )
    assert resp_issue_patch.status_code == 200, resp_issue_patch.text
    assert resp_issue_patch.json()["custom_fields"]["criticality"] == "high"
    assert resp_issue_patch.json()["etag"] != cur_etag

    # 11. RBAC: VIEWER gets 403 INSUFFICIENT_CAPABILITY;
    # restricted_editor with issue Capability.EDIT (allow_mask=5) but VIEWER role
    # lacks field:modify_custom_fields -> 403 INSUFFICIENT_PERMISSION
    client_viewer = _as_user_aal1(api_env, viewer)
    resp_viewer_put = await client_viewer.put(
        f"/api/v1/issues/{issue_key}/custom-fields/criticality",
        json={"value": "low"},
    )
    assert resp_viewer_put.status_code == 403
    assert resp_viewer_put.json()["code"] == "INSUFFICIENT_CAPABILITY"

    await api_env.seed.execute(
        text("SELECT seed_workspace_rbac_roles(:ws)"),
        {"ws": admin.workspace_id},
    )
    await api_env.seed.execute(
        text(
            "INSERT INTO effective_resource_access "
            "(object_id, principal_id, workspace_id, allow_mask, deny_mask) "
            "VALUES (:oid, :pid, :ws, 5, 0) "
            "ON CONFLICT (object_id, principal_id) DO UPDATE SET allow_mask = 5"
        ),
        {"oid": issue_body["id"], "pid": restricted_editor.id, "ws": admin.workspace_id},
    )
    await api_env.seed.commit()

    client_restricted = _as_user_aal1(api_env, restricted_editor)
    resp_restricted_put = await client_restricted.put(
        f"/api/v1/issues/{issue_key}/custom-fields/criticality",
        json={"value": "low"},
    )
    assert resp_restricted_put.status_code == 403
    assert resp_restricted_put.json()["code"] == "INSUFFICIENT_PERMISSION"
    assert "field:modify_custom_fields" in resp_restricted_put.json().get("missing_permissions", [])

    # 11b. UTF-16 lone surrogate rejected over HTTP with 422 INVALID_UTF8_SURROGATE
    client_member = _as_user_aal1(api_env, member)
    resp_surrogate = await client_member.put(
        f"/api/v1/issues/{issue_key}/custom-fields/ip-address",
        content=b'{"value": "10.0.0.1\\ud800"}',
        headers={"Content-Type": "application/json"},
    )
    assert resp_surrogate.status_code == 422
    assert resp_surrogate.json()["code"] == "INVALID_UTF8_SURROGATE"

    # 12. 409 Lock enforcement: archived issue rejects custom field edits
    await api_env.seed.execute(
        text("UPDATE objects SET archived_at = :ts WHERE id = :iid"),
        {"ts": datetime.now(UTC), "iid": issue_body["id"]},
    )
    await api_env.seed.commit()

    resp_archived_put = await client_member.put(
        f"/api/v1/issues/{issue_key}/custom-fields/criticality",
        json={"value": "low"},
    )
    assert resp_archived_put.status_code == 409
    assert resp_archived_put.json()["code"] == "ISSUE_ARCHIVED"


async def test_editable_custom_fields_edge_cases_and_service_branches(
    api_env: ApiEnv,
    make_user: Callable[..., Awaitable[SeededUser]],
    make_project: Callable[..., Awaitable[uuid.UUID]],
) -> None:
    """Cover definition default/metadata errors, empty required checks, and missing refs."""
    from kanban.api.problems import ProblemException  # noqa: PLC0415
    from kanban.custom_fields.values_service import (  # noqa: PLC0415
        IssueCustomFieldValueService,
        _assert_no_surrogates_or_422,
    )

    with pytest.raises(ProblemException) as surr_exc:
        _assert_no_surrogates_or_422("\ud800", field="slug")
    assert surr_exc.value.code == "INVALID_UTF8_SURROGATE"

    admin = await make_user("admin2", workspace_role="WORKSPACE_ADMIN")
    member = await make_user("member2")
    _ = await make_project(
        "EDG",
        created_by=admin,
        roles={admin: "PROJECT_ADMIN", member: "MEMBER"},
    )

    assert (
        await IssueCustomFieldValueService.hydrate_custom_fields_map_for_issues(api_env.seed, [])
        == {}
    )

    client_member = _as_user_aal1(api_env, member)

    # Issue created when 0 editable fields exist
    r_empty_proj_iss = await client_member.post(
        "/api/v1/projects/EDG/issues",
        json={"summary": "No custom fields yet"},
    )
    assert r_empty_proj_iss.status_code == 201
    empty_key = r_empty_proj_iss.json()["key"]
    assert (await client_member.get(f"/api/v1/issues/{empty_key}/custom-fields")).json() == []

    # Invalid metadata, invalid default_value, secret in default_value, surrogate in name
    client_admin = _as_admin_aal2(api_env, admin)
    r_bad_meta = await client_admin.post(
        "/api/v1/projects/EDG/custom-fields",
        json={
            "slug": "bad-meta",
            "name": "Bad Meta",
            "field_kind": "editable",
            "output_format": "select",
            "output_format_metadata": {"options": []},
        },
    )
    assert r_bad_meta.status_code == 422

    r_bad_def = await client_admin.post(
        "/api/v1/projects/EDG/custom-fields",
        json={
            "slug": "bad-def",
            "name": "Bad Default",
            "field_kind": "editable",
            "output_format": "number",
            "default_value": "not-a-number",
        },
    )
    assert r_bad_def.status_code == 422

    gh_tok = "ghp_" + ("C" * 36)
    r_sec_def = await client_admin.post(
        "/api/v1/projects/EDG/custom-fields",
        json={
            "slug": "sec-def",
            "name": "Sec Default",
            "field_kind": "editable",
            "output_format": "text",
            "default_value": gh_tok,
        },
    )
    assert r_sec_def.status_code == 422

    r_surr_name = await client_admin.post(
        "/api/v1/projects/EDG/custom-fields",
        content=b'{"slug":"surr-name","name":"Bad\\ud800","field_kind":"editable","output_format":"text"}',
        headers={"Content-Type": "application/json"},
    )
    assert r_surr_name.status_code == 422

    # Create required text, required multi_select, optional url, and scripted field
    await client_admin.post(
        "/api/v1/projects/EDG/custom-fields",
        json={
            "slug": "req-text",
            "name": "Req Text",
            "field_kind": "editable",
            "output_format": "text",
            "is_required": True,
        },
    )
    await client_admin.post(
        "/api/v1/projects/EDG/custom-fields",
        json={
            "slug": "req-ms",
            "name": "Req MS",
            "field_kind": "editable",
            "output_format": "multi_select",
            "output_format_metadata": {"options": [{"value": "a"}, {"value": "b"}]},
            "is_required": True,
        },
    )
    await client_admin.post(
        "/api/v1/projects/EDG/custom-fields",
        json={
            "slug": "opt-url",
            "name": "Opt URL",
            "field_kind": "editable",
            "output_format": "url",
            "is_required": False,
        },
    )
    await client_admin.post(
        "/api/v1/projects/EDG/custom-fields",
        json={
            "slug": "sc-field",
            "name": "SC Field",
            "field_kind": "scripted",
            "tier": "wasm",
            "output_format": "text",
            "script_source": 'scalar: "ok"',
        },
    )

    # IssueCreate validation errors: unknown ref, scripted ref, surrogate, empty required
    client_member = _as_user_aal1(api_env, member)
    assert (
        await client_member.post(
            "/api/v1/projects/EDG/issues",
            json={"summary": "S", "custom_fields": {"nonexistent": "x"}},
        )
    ).status_code == 422
    assert (
        await client_member.post(
            "/api/v1/projects/EDG/issues",
            json={"summary": "S", "custom_fields": {"sc-field": "x"}},
        )
    ).status_code == 422
    assert (
        await client_member.post(
            "/api/v1/projects/EDG/issues",
            content=b'{"summary":"S","custom_fields":{"req-text":"\\ud800"}}',
            headers={"Content-Type": "application/json"},
        )
    ).status_code == 422
    assert (
        await client_member.post(
            "/api/v1/projects/EDG/issues",
            json={"summary": "S", "custom_fields": {"req-text": "   ", "req-ms": ["a"]}},
        )
    ).status_code == 422
    assert (
        await client_member.post(
            "/api/v1/projects/EDG/issues",
            json={"summary": "S", "custom_fields": {"req-text": "ok", "req-ms": []}},
        )
    ).status_code == 422

    # Valid issue create & edge PUT / PATCH / IssuePatch calls
    r_iss = await client_member.post(
        "/api/v1/projects/EDG/issues",
        json={
            "summary": "Valid EDG Issue",
            "custom_fields": {
                "req-text": "valid",
                "req-ms": ["a"],
                "opt-url": "https://example.com/doc",
            },
        },
    )
    assert r_iss.status_code == 201
    ikey = r_iss.json()["key"]

    # Clearing optional URL via empty string "" returns None
    r_clr_url = await client_member.put(
        f"/api/v1/issues/{ikey}/custom-fields/opt-url",
        json={"value": "   "},
    )
    assert r_clr_url.status_code == 200
    assert r_clr_url.json()["value"] is None

    # Unknown field on PUT -> 404; on PATCH -> 422; surrogate on PATCH -> 422
    assert (
        await client_member.put(
            f"/api/v1/issues/{ikey}/custom-fields/missing-slug",
            json={"value": "x"},
        )
    ).status_code == 404
    assert (
        await client_member.patch(
            f"/api/v1/issues/{ikey}/custom-fields",
            json={"values": {"missing-slug": "x"}},
        )
    ).status_code == 422
    assert (
        await client_member.patch(
            f"/api/v1/issues/{ikey}/custom-fields",
            content=b'{"values":{"req-text":"\\ud800"}}',
            headers={"Content-Type": "application/json"},
        )
    ).status_code == 422

    # IssuePatch unknown ref & scripted ref -> 422
    etag = (await client_member.get(f"/api/v1/issues/{ikey}")).json()["etag"]
    assert (
        await client_member.patch(
            f"/api/v1/issues/{ikey}",
            headers={"If-Match": etag},
            json={"custom_fields": {"missing-slug": "x"}},
        )
    ).status_code == 422
    assert (
        await client_member.patch(
            f"/api/v1/issues/{ikey}",
            headers={"If-Match": etag},
            json={"custom_fields": {"sc-field": "x"}},
        )
    ).status_code == 422
