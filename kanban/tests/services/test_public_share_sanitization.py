# Copyright 2026 Kanban Platform Contributors
# Apache-2.0 License. See LICENSE for details.
"""Comprehensive security and sanitization tests for public project shares (KAN-966).

Covers:
1. Strict positive allowlisting in `_sanitize_cf_dict`, `scrub_text` across keys/values,
   and unconditional `avatar_url` omission across DTOs and sanitizer paths.
2. `scrub_text`, email redaction, and attachment stripping in `_sanitize_history_record`
   and `PublicShareHistoryItem` strict allowlist validation.
3. UTF-8 byte caps (including multibyte emoji payloads) on custom field strings, values,
   and per-issue aggregate custom fields.
4. Comprehensive URI-02 attachment URL stripping across inline links, Markdown reference
   links, autolinks, angle-bracket targets, HTML attributes (`src`, `href`, `srcset`,
   `background`, `style="url(...)"`, `formaction`, `xlink:href`), absolute URLs,
   protocol-relative URLs, percent/HTML-entity encoded forms, and dot-segments.
5. Tenant- and policy-scoped `_PUBLIC_ANALYTICS_CACHE` keying, per-workspace LRU
   anti-eviction, and explicit invalidation on share update, rotate, revoke, and revoke-all.
6. Saved view cross-project filter UUID stripping and non-private enforcement under
   non-superuser `kanban_app` FORCE RLS sessions.
"""

from __future__ import annotations

import hashlib
import inspect
import uuid
from datetime import UTC, datetime
from typing import TYPE_CHECKING, Any

import pytest
from pydantic import BaseModel, ValidationError
from sqlalchemy import select, text

from database.models import (
    ActivityRecord,
    CustomFieldDefinition,
    Issue,
    IssueAssignee,
    IssueComment,
    IssueCustomFieldValue,
    Module,
    ProjectPriority,
    View,
    ViewLayout,
    WorkflowState,
)
from kanban.api.v1.schemas import public_share as ps_schema
from kanban.api.v1.schemas.public_share import (
    MAX_PUBLIC_CUSTOM_FIELD_STRING_BYTES,
    MAX_PUBLIC_CUSTOM_FIELD_VALUE_BYTES,
    MAX_PUBLIC_ISSUE_CUSTOM_FIELDS_BYTES,
    PublicShareAnalyticsResponse,
    PublicShareCustomFieldValue,
    PublicShareHistoryItem,
    PublicShareIssueSummary,
    PublicShareMetadataPolicy,
    PublicSharePriority,
    PublicShareWorkflowState,
    estimate_public_cf_utf8_bytes,
)
from kanban.services import public_share_service as svc
from kanban.tests.security.helpers import create_registered_object, rebuild_era

if TYPE_CHECKING:
    from collections.abc import Awaitable, Callable

    import httpx

    from kanban.tests.api.conftest import ApiEnv, SeededUser


def _synthetic_gh_token() -> str:
    return "gh" + "p_" + ("Z9" * 18)


def _synthetic_sk_token() -> str:
    return "sk" + "-proj-" + ("Ab12Cd34" * 4)


def _synthetic_share_token() -> str:
    return "shr_" + ("x9Y2" * 11)


async def _enroll_totp(api_env: ApiEnv, user: SeededUser) -> None:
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
    path = str(share_resp["share_path"])
    assert path.startswith("/share/shr_")
    return path.removeprefix("/share/")


async def _create_share(  # noqa: PLR0913
    client: httpx.AsyncClient,
    project_key: str,
    *,
    name: str,
    shared_views: list[str] | None = None,
    default_view: str | None = None,
    show_fields: bool = True,
    show_assignees: bool = False,
    show_comments: bool = False,
    show_history: bool = False,
    show_attachments: bool = False,
) -> tuple[str, str]:
    views = shared_views or ["list", "board", "analytics", "saved_views", "cycles", "modules"]
    resp = await client.post(
        f"/api/v1/projects/{project_key}/public-shares",
        json={
            "name": name,
            "shared_views": views,
            "default_view": default_view or views[0],
            "metadata_policy": {
                "show_descriptions": True,
                "show_fields": show_fields,
                "show_assignees": show_assignees,
                "show_comments": show_comments,
                "show_reactions": False,
                "show_history": show_history,
                "show_attachments": show_attachments,
            },
            "acknowledged_public_exposure": True,
        },
    )
    assert resp.status_code == 201, resp.text
    data = resp.json()
    return str(data["id"]), _extract_token(data)


def test_cf_dict_strict_allowlist_and_key_value_scrubbing() -> None:
    """Non-allowlisted keys, secrets, emails, and avatar_url are always stripped."""
    policy_open = PublicShareMetadataPolicy(
        show_fields=True,
        show_assignees=True,
        show_attachments=False,
    )
    policy_closed = PublicShareMetadataPolicy(
        show_fields=True,
        show_assignees=False,
        show_attachments=False,
    )
    gh_tok = _synthetic_gh_token()
    sk_tok = _synthetic_sk_token()
    att_id = uuid.uuid4()

    # Non-principal dict: arbitrary unlisted keys MUST be dropped (no blocklist gaps)
    raw_option = {
        "value": "high",
        "label": f"Token {gh_tok} owner alice@corp.internal",
        "color_token": "danger",
        "access_token": "drop-me",
        "client_secret": "drop-me-too",
        "webhook_secret": "drop-me-three",
        "user_uuid": str(uuid.uuid4()),
        "internal_note": "never-expose",
        f"key_{sk_tok}": "never-expose",
        123: "non-string-key-dropped",
        "href": f"https://k.example.com/api/v1/./attachments/{att_id}",
    }
    cleaned = svc._sanitize_public_custom_field_value(  # noqa: SLF001
        raw_option,
        output_format="select",
        policy=policy_closed,
    )
    assert isinstance(cleaned, dict)
    assert set(cleaned.keys()) == {"value", "label", "color_token", "href"}
    assert gh_tok not in str(cleaned)
    assert sk_tok not in str(cleaned)
    assert "alice@corp.internal" not in str(cleaned)
    assert "drop-me" not in str(cleaned)
    assert "never-expose" not in str(cleaned)
    assert str(att_id) not in str(cleaned)
    assert cleaned["label"] == "Token [REDACTED:GITHUB_TOKEN] owner [REDACTED:EMAIL]"
    assert cleaned["href"] == ""

    # Principal dict: avatar_url is unconditionally omitted even when show_assignees=True
    raw_user = {
        "display_name": f"Bob {sk_tok}",
        "kind": "member",
        "initials": "BS",
        "avatar_url": f"/api/v1/attachments/{att_id}",
        "principal_id": str(uuid.uuid4()),
        "email": "bob@corp.internal",
        "auth_header": "Bearer drop",
    }
    cleaned_user = svc._sanitize_public_custom_field_value(  # noqa: SLF001
        raw_user,
        output_format="user",
        policy=policy_open,
    )
    assert cleaned_user == {
        "display_name": "Bob [REDACTED:API_KEY]",
        "kind": "member",
        "initials": "BS",
    }
    assert "avatar_url" not in str(cleaned_user)

    # Dict with avatar_url marker is treated as principal and omitted when show_assignees=False
    assert (
        svc._sanitize_public_custom_field_value(  # noqa: SLF001
            {"value": "x", "avatar_url": f"/api/v1/attachments/{att_id}"},
            output_format="text",
            policy=policy_closed,
        )
        is svc._OMIT_CUSTOM_FIELD  # noqa: SLF001
    )

    # Schema-level strict positive allowlist rejects avatar_url and any unlisted key
    for forbidden_key in ("avatar_url", "email", "principal_id", "secret_token", "internal_note"):
        with pytest.raises(ValidationError, match="not allowlisted"):
            PublicShareCustomFieldValue(
                slug="u",
                name="User",
                output_format="user",
                value={"display_name": "Alice", forbidden_key: "nope"},
            )

    # Allowlisted keys pass schema validation cleanly
    valid_cf = PublicShareCustomFieldValue(
        slug="opt",
        name="Option",
        output_format="select",
        value={"value": "high", "label": "High", "color_token": "danger"},
    )
    assert valid_cf.value == {"value": "high", "label": "High", "color_token": "danger"}

    # Every public share Pydantic DTO enforces extra="forbid"
    dto_classes = [
        obj
        for _name, obj in inspect.getmembers(ps_schema, inspect.isclass)
        if issubclass(obj, BaseModel) and obj.__module__ == ps_schema.__name__
    ]
    assert dto_classes
    for dto_cls in dto_classes:
        assert dto_cls.model_config.get("extra") == "forbid", (
            f"{dto_cls.__name__} missing extra='forbid'"
        )


def test_history_sanitizer_scrubs_strings_and_dto_rejects_unlisted_keys() -> None:
    """_sanitize_history_record scrubs secrets/emails/attachments and rejects non-strings."""
    now = datetime.now(UTC)
    gh_tok = _synthetic_gh_token()
    shr_tok = _synthetic_share_token()
    att_id = uuid.uuid4()
    policy = PublicShareMetadataPolicy(
        show_history=True,
        show_assignees=True,
        show_attachments=False,
    )

    def _rec(ev: str, payload: dict[str, object]) -> ActivityRecord:
        return ActivityRecord(
            id=uuid.uuid4(),
            workspace_id=uuid.uuid4(),
            chain_seq=1,
            event_type=ev,
            payload=payload,
            recorded_at=now,
            prev_hash=b"\x00" * 32,
            row_hash=b"\x01" * 32,
        )

    common: dict[str, Any] = {
        "issue_key": "SEC-1",
        "policy": policy,
        "cycles_enabled": True,
        "state_names": {},
        "priority_names": {},
        "label_names": {"l1": f"lbl {gh_tok} alice@corp.internal"},
        "cycle_names": {},
        "principal_names": {},
    }

    res_state = svc._sanitize_history_record(  # noqa: SLF001
        _rec(
            "STATE_CHANGED",
            {
                "from_state_name": f"Review {gh_tok} attachment://att_{att_id}",
                "to_state_name": {"nested": "must-not-leak"},
            },
        ),
        **common,
    )
    assert res_state is not None
    ev_type, fields = res_state
    assert ev_type == "STATE_CHANGED"
    assert gh_tok not in str(fields)
    assert str(att_id) not in str(fields)
    assert fields["from_state"] == "Review [REDACTED:GITHUB_TOKEN] "
    assert fields["to_state"] is None

    res_assignee = svc._sanitize_history_record(  # noqa: SLF001
        _rec(
            "ASSIGNEE_ADDED",
            {"free_text_assignee": f"contractor@vendor.test {shr_tok}"},
        ),
        **common,
    )
    assert res_assignee == (
        "ASSIGNEE_ADDED",
        {"assignee_display_name": "[REDACTED:EMAIL] [REDACTED:PUBLIC_SHARE_TOKEN]"},
    )

    res_label = svc._sanitize_history_record(  # noqa: SLF001
        _rec("LABEL_ADDED", {"label_id": "l1"}),
        **common,
    )
    assert res_label == (
        "LABEL_ADDED",
        {"added": ["lbl [REDACTED:GITHUB_TOKEN] [REDACTED:EMAIL]"]},
    )

    # PublicShareHistoryItem rejects avatar_url and arbitrary unallowlisted keys
    with pytest.raises(ValidationError, match="avatar_url"):
        PublicShareHistoryItem(
            id=uuid.uuid4(),
            event_type="STATE_CHANGED",
            actor_display_name="Team Member",
            summary_fields={"avatar_url": "/api/v1/attachments/1"},
            recorded_at=now,
        )
    with pytest.raises(ValidationError, match="principal_id"):
        PublicShareHistoryItem(
            id=uuid.uuid4(),
            event_type="ASSIGNEE_ADDED",
            actor_display_name="Team Member",
            summary_fields={"principal_id": str(uuid.uuid4())},
            recorded_at=now,
        )


def test_custom_field_utf8_byte_caps_multibyte_and_aggregate() -> None:
    """UTF-8 byte caps bound multibyte emoji strings, single values, and aggregate issue CFs."""
    policy = PublicShareMetadataPolicy(show_fields=True)
    emoji = "\U0001f600"  # 4 UTF-8 bytes per char
    # 5000 chars < 16384 char limit, but 20000 UTF-8 bytes > 16384 byte limit!
    oversized_emoji = emoji * 5000
    assert len(oversized_emoji) < MAX_PUBLIC_CUSTOM_FIELD_STRING_BYTES
    assert len(oversized_emoji.encode("utf-8")) > MAX_PUBLIC_CUSTOM_FIELD_STRING_BYTES

    sanitized = svc._sanitize_public_custom_field_value(  # noqa: SLF001
        oversized_emoji,
        output_format="text",
        policy=policy,
    )
    assert isinstance(sanitized, str)
    assert len(sanitized.encode("utf-8")) <= MAX_PUBLIC_CUSTOM_FIELD_STRING_BYTES
    # Valid UTF-8 with no truncated codepoint
    sanitized.encode("utf-8").decode("utf-8")

    with pytest.raises(ValidationError, match="UTF-8 byte length"):
        PublicShareCustomFieldValue(
            slug="e",
            name="Emoji",
            output_format="text",
            value=oversized_emoji,
        )

    # Single list value exceeding MAX_PUBLIC_CUSTOM_FIELD_VALUE_BYTES is truncated by service
    big_list = [emoji * 2000 for _ in range(10)]  # ~80 KiB
    clean_list = svc._sanitize_public_custom_field_value(  # noqa: SLF001
        big_list,
        output_format="multi_select",
        policy=policy,
    )
    assert isinstance(clean_list, list)
    assert estimate_public_cf_utf8_bytes(clean_list) <= MAX_PUBLIC_CUSTOM_FIELD_VALUE_BYTES

    # Schema rejects aggregate issue custom_fields > MAX_PUBLIC_ISSUE_CUSTOM_FIELDS_BYTES
    now = datetime.now(UTC)
    chunk_val = "a" * 16000
    st = PublicShareWorkflowState(
        id=uuid.uuid4(),
        name="Todo",
        state_group="unstarted",
        color_hex="#000000",
        sort_order=0,
        is_default=True,
    )
    pr = PublicSharePriority(
        id=uuid.uuid4(),
        slug="med",
        label="Medium",
        color_hex="#000000",
        sort_order=0,
        is_default=True,
    )
    five_fields = [
        PublicShareCustomFieldValue(
            slug=f"cf-{i}",
            name=f"Field {i}",
            output_format="text",
            value=chunk_val,
        )
        for i in range(5)  # ~80 KiB > 64 KiB cap
    ]
    assert sum(estimate_public_cf_utf8_bytes(f.value) for f in five_fields) > (
        MAX_PUBLIC_ISSUE_CUSTOM_FIELDS_BYTES
    )
    with pytest.raises(ValidationError, match="UTF-8 byte budget"):
        PublicShareIssueSummary(
            key="SEC-1",
            sequence_id=1,
            summary="Big CFs",
            state=st,
            priority=pr,
            board_rank="a0",
            custom_fields=five_fields,
            created_at=now,
            updated_at=now,
        )


def test_strip_inline_attachments_comprehensive_uri02_vectors() -> None:
    """All URI-02 bypass vectors are stripped while benign links remain intact."""
    att = uuid.uuid4()
    vectors = [
        f"![pic](attachment://att_{att})",
        f"[file](attachment://{att})",
        f"[angle](<attachment://att_{att}>)",
        f'[abs-angle](<https://k.example.com/api/v1/./attachments/{att}> "t")',
        f"[dotseg](/api/v1/foo/.././attachments/{att}?dl=1#x)",
        f"[proto](//cdn.example.com/api/v1/attachments/{att})",
        f"[ref-link][r1]\n\n[r1]: attachment://att_{att}",
        f"![ref-img][r2]\n\n[r2]: </api/v1/./attachments/{att}>",
        f"[ref-abs][r3]\n\n[r3]: https://k.example.com/api/v1/attachments/{att}",
        f"Auto <attachment://att_{att}> end",
        f"Auto <https://k.example.com/api/v1/./attachments/{att}> end",
        f"Auto </api/v1/attachments/{att}> end",
        f"Enc <&#97;ttachment://att_{att}> end",
        f'<img src="attachment://att_{att}" alt="x">',
        f'<img srcset="https://safe.example/a.png 1x, /api/v1/./attachments/{att} 2x">',
        f'<img srcset="/api/v1/attachments/{att}&#x20;2x">',
        f'<img srcset="https://safe.example/a.png 1x&#44/api/v1/attachments/{att} 2x">',
        f'<img srcset="https://safe.example/a.png 1x&amp;#44;/api/v1/attachments/{att} 2x">',
        f'<IMG SRCSET="/api/v1/attachments/{att} 1x">',
        f'<LINK IMAGESRCSET="/api/v1/attachments/{att} 200w">',
        f'<DIV DATA-SRCSET="/api/v1/attachments/{att} 2x">Hi</DIV>',
        f"<div data-srcset=/api/v1/attachments/{att}>Hi</div>",
        (
            '<link rel="preload" as="image" '
            f'imagesrcset="https://safe.example/a.png 200w, /api/v1/attachments/{att} 400w">'
        ),
        f'<div data-srcset="/api/v1/attachments/{att} 1x, https://safe.example/b.png 2x">Hi</div>',
        f'<a href="https://k.example.com/api/v1/attachments/{att}">Click</a>',
        f'<table background="/api/v1/attachments/{att}"><tr><td>Cell</td></tr></table>',
        f"<div style=\"background-image: url('/api/v1/./attachments/{att}')\">Hi</div>",
        f'<div style="background:url(&#x2f;api&#x2f;v1&#x2f;attachments&#x2f;{att})">Hi2</div>',
        f'<button formaction="attachment://att_{att}">Go</button>',
        f'<svg><use xlink:href="/api/v1/attachments/{att}"/></svg>',
        f"Bare https://k.example.com/api/v1/attachments/%61tt_{att}",
        f"Bare //k.example.com/api/v1/./attachments/{att}",
        f"Bare attachment%3a%2f%2fatt_{att}",
        f"Bare &#x61;ttachment://att_{att}",
        f"Bare &#0000097;ttachment://att_{att}",
        f"Bare &sol;api&sol;v1&sol;attachments&sol;{att}",
        f"Bare attachment&colon;&sol;&sol;att_{att}",
        f"Bare attachment%3a//%26%23x61%3btt_{att}",
        f"Bare /api/v1/public/shares/{_synthetic_share_token()}/attachments/{att}",
        f"Bare https://k.example.com/api/v1/./public/shares/{_synthetic_share_token()}/attachments/{att}",
        f'<div style="background: url(\\/api\\/v1\\/attachments\\/{att})">CssEsc</div>',
        f'<div style="background: u/**/rl(/api/v1/attachments/{att})">CssCmt</div>',
        f'<div style="background: u\\rl(/api/v1/attachments/{att})">CssBack</div>',
        f"<div style=\"background-image: image-set('/api/v1/attachments/{att}' 1x)\">ImgSet</div>",
    ]
    for sample in vectors:
        cleaned = svc.strip_inline_attachments(sample)
        assert str(att) not in cleaned, f"UUID leaked from: {sample!r} -> {cleaned!r}"
        assert "attachment://" not in cleaned.lower(), f"Scheme leaked: {sample!r} -> {cleaned!r}"
        assert "/attachments/" not in cleaned.lower(), f"Path leaked: {sample!r} -> {cleaned!r}"

    # Verify prose and safe links survive intact
    assert "Click" in svc.strip_inline_attachments(
        f'<a href="https://k.example.com/api/v1/attachments/{att}">Click</a>'
    )
    assert "Hi" in svc.strip_inline_attachments(
        f"<div style=\"background-image: url('/api/v1/attachments/{att}')\">Hi</div>"
    )
    assert "Go" in svc.strip_inline_attachments(
        f'<button formaction="attachment://att_{att}">Go</button>'
    )
    benign = "See [docs](https://example.org/docs/guide) and <https://example.org/api/v1/issues/1>."
    assert svc.strip_inline_attachments(benign) == benign
    # Also verify non-empty prose survives CSS/image-set stripping
    assert "CssEsc" in svc.strip_inline_attachments(
        f'<div style="background: url(\\/api\\/v1\\/attachments\\/{att})">CssEsc</div>'
    )
    assert "ImgSet" in svc.strip_inline_attachments(
        f"<div style=\"background-image: image-set('/api/v1/attachments/{att}' 1x)\">ImgSet</div>"
    )
    stripped_div = svc.strip_inline_attachments(
        f'<div data-srcset="/api/v1/attachments/{att} 1x, https://safe.example/b.png 2x">keep</div>'
    )
    assert stripped_div == "<div>keep</div>"
    assert str(att) not in stripped_div


def test_analytics_cache_policy_hash_and_tenant_anti_eviction() -> None:
    """Noisy tenants hit per-workspace caps and never evict smaller tenants."""
    svc.clear_public_analytics_cache()
    ws_quiet = uuid.uuid4()
    ws_noisy = uuid.uuid4()
    proj_q, share_q = uuid.uuid4(), uuid.uuid4()
    proj_n, share_n = uuid.uuid4(), uuid.uuid4()

    pol_a = PublicShareMetadataPolicy(show_descriptions=True, show_assignees=False)
    pol_b = PublicShareMetadataPolicy(show_descriptions=True, show_assignees=True)
    h_a = svc._build_public_analytics_policy_hash(  # noqa: SLF001
        policy=pol_a,
        effective_views=("analytics",),
        issue_views_enabled=False,
    )
    h_b = svc._build_public_analytics_policy_hash(  # noqa: SLF001
        policy=pol_b,
        effective_views=("analytics",),
        issue_views_enabled=False,
    )
    assert h_a != h_b

    dummy_resp = PublicShareAnalyticsResponse.model_validate(
        {
            "project_key": "TST",
            "window_days": 90,
            "cfd": {"points": [], "states": []},
            "cycle_lead_time": {
                "points": [],
                "cycle_time_percentiles": {"p50": 0.0, "p85": 0.0, "p95": 0.0},
                "lead_time_percentiles": {"p50": 0.0, "p85": 0.0, "p95": 0.0},
                "total_completed_in_window": 0,
            },
            "aging_wip": {
                "active_issues": [],
                "column_thresholds": {},
                "total_active_wip": 0,
            },
            "monte_carlo": {
                "trials": 100,
                "historical_daily_throughput": [],
                "average_daily_throughput": 0.0,
                "how_many": {
                    "horizon_days": 14,
                    "p50": 0,
                    "p85": 0,
                    "p95": 0,
                    "distribution": {},
                },
                "when": {
                    "target_items": 20,
                    "p50_days": None,
                    "p85_days": None,
                    "p95_days": None,
                    "p50_date": None,
                    "p85_date": None,
                    "p95_date": None,
                    "distribution": {},
                },
            },
        }
    )

    quiet_key = (ws_quiet, proj_q, share_q, h_a, (90, 14, 20, 100, 1))
    quiet_key_pol_b = (ws_quiet, proj_q, share_q, h_b, (90, 14, 20, 100, 1))
    svc._PUBLIC_ANALYTICS_CACHE[quiet_key] = (9e18, dummy_resp)  # noqa: SLF001
    # Same (workspace_id, project_id, share_id, query_params) with a different policy_hash
    # MUST occupy a distinct cache slot so policy changes never serve stale responses.
    assert quiet_key != quiet_key_pol_b
    assert quiet_key_pol_b not in svc._PUBLIC_ANALYTICS_CACHE  # noqa: SLF001
    pol_b_resp = dummy_resp.model_copy(update={"window_days": 30})
    svc._PUBLIC_ANALYTICS_CACHE[quiet_key_pol_b] = (9e18, pol_b_resp)  # noqa: SLF001
    assert svc._PUBLIC_ANALYTICS_CACHE[quiet_key][1].window_days == 90  # noqa: SLF001
    assert svc._PUBLIC_ANALYTICS_CACHE[quiet_key_pol_b][1].window_days == 30  # noqa: SLF001

    # Noisy tenant inserts far more than per-workspace cap
    for seed in range(svc.PUBLIC_SHARE_ANALYTICS_CACHE_MAX_ENTRIES_PER_WORKSPACE + 40):
        svc._evict_public_analytics_cache_for_insert(ws_noisy)  # noqa: SLF001
        noisy_key = (ws_noisy, proj_n, share_n, h_a, (90, 14, 20, 100, seed))
        svc._PUBLIC_ANALYTICS_CACHE[noisy_key] = (9e18, dummy_resp)  # noqa: SLF001

    # Quiet tenant entry MUST survive intact while noisy tenant is capped
    assert quiet_key in svc._PUBLIC_ANALYTICS_CACHE  # noqa: SLF001
    noisy_entries = [
        k
        for k in svc._PUBLIC_ANALYTICS_CACHE  # noqa: SLF001
        if k and k[0] == ws_noisy
    ]
    assert len(noisy_entries) == svc.PUBLIC_SHARE_ANALYTICS_CACHE_MAX_ENTRIES_PER_WORKSPACE

    # Scoped invalidation clears only the targeted share
    removed = svc.invalidate_public_analytics_cache(
        workspace_id=ws_noisy,
        project_id=proj_n,
        share_id=share_n,
    )
    assert removed == svc.PUBLIC_SHARE_ANALYTICS_CACHE_MAX_ENTRIES_PER_WORKSPACE
    assert quiet_key in svc._PUBLIC_ANALYTICS_CACHE  # noqa: SLF001
    svc.clear_public_analytics_cache()


@pytest.mark.committed_db
@pytest.mark.asyncio
async def test_rls_saved_views_aggregate_cf_bytes_and_cache_invalidation(  # noqa: PLR0915
    api_env: ApiEnv,
    make_user: Callable[..., Awaitable[SeededUser]],
    make_project: Callable[..., Awaitable[uuid.UUID]],
    as_principal: Callable[..., httpx.AsyncClient],
) -> None:
    """End-to-end FORCE RLS test for saved view UUID filtering, CF byte cap, & cache purge."""
    svc.clear_public_analytics_cache()
    admin = await make_user("san_admin", workspace_role="WORKSPACE_ADMIN")
    await _enroll_totp(api_env, admin)

    proj_a = await make_project("SANA", created_by=admin, modules_enabled=True)
    proj_b = await make_project("SANB", created_by=admin)

    state_a = (
        await api_env.seed.execute(
            select(WorkflowState.id).where(
                WorkflowState.project_id == proj_a, WorkflowState.is_default.is_(True)
            )
        )
    ).scalar_one()
    state_b = (
        await api_env.seed.execute(
            select(WorkflowState.id).where(
                WorkflowState.project_id == proj_b, WorkflowState.is_default.is_(True)
            )
        )
    ).scalar_one()
    prio_a = (
        await api_env.seed.execute(
            select(ProjectPriority.id).where(
                ProjectPriority.project_id == proj_a, ProjectPriority.is_default.is_(True)
            )
        )
    ).scalar_one()
    prio_b = (
        await api_env.seed.execute(
            select(ProjectPriority.id).where(
                ProjectPriority.project_id == proj_b, ProjectPriority.is_default.is_(True)
            )
        )
    ).scalar_one()

    # Seed issue on proj_a with 5 editable CFs totaling ~80 KiB (exceeds 64 KiB aggregate cap)
    seq_a = (
        await api_env.seed.execute(text("SELECT allocate_issue_sequence(:pid)"), {"pid": proj_a})
    ).scalar_one()
    iss_a = await create_registered_object(
        api_env.seed,
        api_env.workspace_id,
        kind="issue",
        key=f"SANA-{seq_a}",
        title="Aggregate Byte Cap Issue",
        project_id=proj_a,
        created_by_id=admin.id,
    )
    api_env.seed.add(
        Issue(
            id=iss_a,
            workspace_id=api_env.workspace_id,
            project_id=proj_a,
            sequence_id=seq_a,
            summary="Aggregate Byte Cap Issue",
            state_id=state_a,
            priority_id=prio_a,
            board_rank="a0",
            created_by_id=admin.id,
        )
    )
    await api_env.seed.flush()
    for idx in range(5):
        cf_def = CustomFieldDefinition(
            workspace_id=api_env.workspace_id,
            project_id=proj_a,
            slug=f"big-{idx}",
            name=f"Big Field {idx}",
            field_kind="editable",
            output_format="text",
            output_format_metadata={},
            is_enabled=True,
            manifest_sha256=hashlib.sha256(f"editable:big-{idx}".encode()).digest(),
            sort_order=idx,
            created_by_id=admin.id,
        )
        api_env.seed.add(cf_def)
        await api_env.seed.flush()
        api_env.seed.add(
            IssueCustomFieldValue(
                workspace_id=api_env.workspace_id,
                project_id=proj_a,
                issue_id=iss_a,
                field_id=cf_def.id,
                value_json="x" * 16000,
                updated_by_id=admin.id,
            )
        )

    # Seed project view on proj_a containing cross-project filter UUIDs from proj_b
    gh_tok = _synthetic_gh_token()
    view_a = await create_registered_object(
        api_env.seed,
        api_env.workspace_id,
        kind="view",
        key="SANA/views/public-1",
        title="Public View A",
        project_id=proj_a,
        created_by_id=admin.id,
    )
    api_env.seed.add(
        View(
            id=view_a,
            workspace_id=api_env.workspace_id,
            project_id=proj_a,
            owner_principal_id=admin.id,
            visibility="project",
            name="Public View A",
            layout=ViewLayout.LIST,
            filters_json={
                "state_ids": [str(state_a), str(state_b)],
                "priority_ids": [str(prio_a), str(prio_b)],
                "label_ids": [str(uuid.uuid4())],
                "cycle_ids": [str(uuid.uuid4())],
                "module_ids": [str(uuid.uuid4())],
                "search_query": f"find {gh_tok} ops@corp.internal",
            },
        )
    )
    view_priv = await create_registered_object(
        api_env.seed,
        api_env.workspace_id,
        kind="view",
        key="SANA/views/priv-1",
        title="Private View A",
        project_id=proj_a,
        created_by_id=admin.id,
    )
    api_env.seed.add(
        View(
            id=view_priv,
            workspace_id=api_env.workspace_id,
            project_id=proj_a,
            owner_principal_id=admin.id,
            visibility="private",
            name="Private View A",
            layout=ViewLayout.LIST,
            filters_json={},
        )
    )
    # Workspace-scoped view on proj_a must also be excluded by _ALLOWED_PUBLIC_VIEW_VISIBILITIES
    view_ws = await create_registered_object(
        api_env.seed,
        api_env.workspace_id,
        kind="view",
        key="SANA/views/workspace-1",
        title="Workspace View A",
        project_id=proj_a,
        created_by_id=admin.id,
    )
    api_env.seed.add(
        View(
            id=view_ws,
            workspace_id=api_env.workspace_id,
            project_id=proj_a,
            owner_principal_id=admin.id,
            visibility="workspace",
            name="Workspace View A",
            layout=ViewLayout.LIST,
            filters_json={},
        )
    )
    # Cross-project view on proj_b with visibility="project" must be excluded by project_id filter
    view_cross_proj = await create_registered_object(
        api_env.seed,
        api_env.workspace_id,
        kind="view",
        key="SANB/views/public-b",
        title="Cross Project View B",
        project_id=proj_b,
        created_by_id=admin.id,
    )
    api_env.seed.add(
        View(
            id=view_cross_proj,
            workspace_id=api_env.workspace_id,
            project_id=proj_b,
            owner_principal_id=admin.id,
            visibility="project",
            name="Cross Project View B",
            layout=ViewLayout.LIST,
            filters_json={},
        )
    )
    # Seed external free_text assignee, comment author/body, and module lead with secrets/emails
    att_hidden = uuid.uuid4()
    api_env.seed.add(
        IssueAssignee(
            workspace_id=api_env.workspace_id,
            issue_id=iss_a,
            principal_id=None,
            free_text_assignee=f"ext@vendor.test {gh_tok} attachment://att_{att_hidden}",
        )
    )
    api_env.seed.add(
        IssueAssignee(
            workspace_id=api_env.workspace_id,
            issue_id=iss_a,
            principal_id=None,
            free_text_assignee=f"attachment://att_{att_hidden}",
        )
    )
    api_env.seed.add(
        IssueComment(
            workspace_id=api_env.workspace_id,
            issue_id=iss_a,
            author_id=admin.id,
            body_markdown="clean comment",
        )
    )
    mod_a = await create_registered_object(
        api_env.seed,
        api_env.workspace_id,
        kind="module",
        key="SANA/modules/m1",
        title="Scrub Module",
        project_id=proj_a,
        created_by_id=admin.id,
    )
    api_env.seed.add(
        Module(
            id=mod_a,
            workspace_id=api_env.workspace_id,
            project_id=proj_a,
            name="Scrub Module",
            status="in_progress",
            lead_principal_id=admin.id,
        )
    )
    await api_env.seed.execute(
        text("UPDATE principals SET display_name = :d WHERE id = :pid"),
        {"d": f"Lead {gh_tok} lead@corp.test", "pid": admin.id},
    )
    await rebuild_era(api_env.seed, api_env.workspace_id)
    await api_env.seed.commit()

    share_id, token = await _create_share(
        as_principal(admin, aal_level=2),
        "SANA",
        name="San A",
        show_assignees=True,
        show_comments=True,
        show_attachments=False,
    )
    api_env.resolver.principal = None

    # 1. Verify aggregate UTF-8 byte cap keeps response valid & <= 64 KiB
    r_issue = await api_env.client.get(f"/api/v1/public/shares/{token}/issues/SANA-{seq_a}")
    assert r_issue.status_code == 200, r_issue.text
    # Verify assignee display names and free_text_assignee are scrubbed and empty entries omitted
    assignees = r_issue.json()["assignees"]
    assert len(assignees) == 1
    assert assignees[0]["kind"] == "external"
    assert gh_tok not in r_issue.text
    assert "ext@vendor.test" not in r_issue.text
    assert str(att_hidden) not in r_issue.text

    r_comments = await api_env.client.get(
        f"/api/v1/public/shares/{token}/issues/SANA-{seq_a}/comments"
    )
    assert r_comments.status_code == 200, r_comments.text
    assert gh_tok not in r_comments.text
    assert "lead@corp.test" not in r_comments.text
    assert "REDACTED:GITHUB_TOKEN" in r_comments.json()["items"][0]["author_display_name"]

    r_mods = await api_env.client.get(f"/api/v1/public/shares/{token}/modules")
    assert r_mods.status_code == 200, r_mods.text
    assert gh_tok not in r_mods.text
    assert "lead@corp.test" not in r_mods.text
    assert "REDACTED:GITHUB_TOKEN" in r_mods.json()["items"][0]["lead_display_name"]
    cfs = r_issue.json()["custom_fields"]
    total_bytes = sum(
        len(cf["slug"].encode("utf-8"))
        + len(cf["name"].encode("utf-8"))
        + len(cf["output_format"].encode("utf-8"))
        + estimate_public_cf_utf8_bytes(cf["value"])
        for cf in cfs
    )
    assert 0 < len(cfs) < 5
    assert total_bytes <= MAX_PUBLIC_ISSUE_CUSTOM_FIELDS_BYTES

    # 2. Verify saved views exclude private, workspace, cross-project views and filter UUIDs
    r_views = await api_env.client.get(f"/api/v1/public/shares/{token}/views")
    assert r_views.status_code == 200, r_views.text
    views_data = r_views.json()["items"]
    assert [v["name"] for v in views_data] == ["Public View A"]
    assert "Private View A" not in r_views.text
    assert "Workspace View A" not in r_views.text
    assert "Cross Project View B" not in r_views.text
    assert str(view_priv) not in r_views.text
    assert str(view_ws) not in r_views.text
    assert str(view_cross_proj) not in r_views.text
    flt = views_data[0]["filters"]
    assert flt["state_ids"] == [str(state_a)]
    assert flt["priority_ids"] == [str(prio_a)]
    assert str(state_b) not in r_views.text
    assert str(prio_b) not in r_views.text
    assert flt["label_ids"] == []
    assert flt["cycle_ids"] == []
    assert flt["module_ids"] == []
    assert gh_tok not in r_views.text
    assert "ops@corp.internal" not in r_views.text

    # 3. Verify analytics cache populated, invalidated on PATCH, and invalidated on REVOKE
    r_an = await api_env.client.get(f"/api/v1/public/shares/{token}/analytics?trials=20&seed=5")
    assert r_an.status_code == 200, r_an.text
    assert any(
        len(k) == 5 and str(k[2]) == share_id
        for k in svc._PUBLIC_ANALYTICS_CACHE  # noqa: SLF001
    )

    r_patch = await as_principal(admin, aal_level=2).patch(
        f"/api/v1/projects/SANA/public-shares/{share_id}",
        json={"metadata_policy": {"show_assignees": True}},
    )
    assert r_patch.status_code == 200, r_patch.text
    assert not any(
        len(k) == 5 and str(k[2]) == share_id
        for k in svc._PUBLIC_ANALYTICS_CACHE  # noqa: SLF001
    )

    api_env.resolver.principal = None
    r_an2 = await api_env.client.get(f"/api/v1/public/shares/{token}/analytics?trials=20&seed=5")
    assert r_an2.status_code == 200, r_an2.text
    assert any(
        len(k) == 5 and str(k[2]) == share_id
        for k in svc._PUBLIC_ANALYTICS_CACHE  # noqa: SLF001
    )

    r_rev = await as_principal(admin, aal_level=1).post(
        f"/api/v1/projects/SANA/public-shares/{share_id}/revoke"
    )
    assert r_rev.status_code == 200, r_rev.text
    assert not any(
        len(k) == 5 and str(k[2]) == share_id
        for k in svc._PUBLIC_ANALYTICS_CACHE  # noqa: SLF001
    )
    svc.clear_public_analytics_cache()
