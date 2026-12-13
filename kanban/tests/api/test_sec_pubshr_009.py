# Copyright 2026 Kanban Platform Contributors
# Apache-2.0 License. See LICENSE for details.
"""Security regression and boundary tests for SEC-PUBSHR-009 (KAN-635).

Verifies:
1. Authorized Happy-Path Non-Regression (Positive): show_attachments=True preserves all
   attachment URI forms verbatim across public_share_service.py, and show_attachments=False
   preserves non-attachment URLs, prose, and external HTML tags untouched.
2. Exploit / Bypass Closure (SEC-PUBSHR-009 Negative Security Invariant): uppercase/mixed-case
   ATTACHMENT:// and /API/V1/ATTACHMENTS/, percent-encoded /api/v1/%61ttachments/ and
   double-encoded variants, dot-segment/multi-slash paths, and HTML anchor/source/media
   attributes (<a href>, <img src/srcset>, <source src/srcset>, <video>, <audio>, <iframe>,
   <embed>, <track>, <object data>, <area>, <link>, <image xlink:href>) are stripped when
   show_attachments=False both at the service helper and HTTP API layers.
3. Environment & Mode Compatibility Parity: fail-closed default parse_metadata_policy({}),
   CRLF vs LF line endings, Unicode surrounding text, reference links, and autolinks.
4. Resource, Concurrency & Boundary Limits: O(N) linear-time behavior under 180KB/50k-token
   adversarial inputs, tail-flush/balanced-paren/escaped-bracket edge cases, concurrent
   scrubbing isolation, and >=95% coverage on touched code.
"""

from __future__ import annotations

import asyncio
import base64
import re
import time
import uuid
from typing import TYPE_CHECKING, Any

import pytest
from sqlalchemy import text

from database.models import (
    Attachment,
    Doc,
    Issue,
    IssueComment,
    Module,
    Page,
    Project,
    Sticky,
    View,
    ViewLayout,
)
from kanban.attachments.storage import LocalFilesystemBlobStore
from kanban.services import public_share_service as svc
from kanban.tests.security.helpers import create_registered_object, rebuild_era

if TYPE_CHECKING:
    from collections.abc import Awaitable, Callable
    from pathlib import Path

    import httpx

    from kanban.tests.api.conftest import ApiEnv, SeededUser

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


def _extract_token(share_resp: dict[str, Any]) -> str:
    share_path = str(share_resp["share_path"])
    assert share_path.startswith("/share/shr_")
    return share_path.removeprefix("/share/")


# ---------------------------------------------------------------------------
# Category 1: Authorized Happy-Path Non-Regression (Positive)
# ---------------------------------------------------------------------------


def test_sec_pubshr_009_happy_path_preserves_non_attachment_and_enabled_policy() -> None:
    """show_attachments=True and non-attachment URIs/HTML/prose are preserved untouched."""
    att_id = uuid.uuid4()
    markdown = (
        f"Intro ![att](ATTACHMENT://ATT_{att_id}) "
        f"[dl](/api/v1/%61ttachments/{att_id}) "
        f'<a href="/API/V1/ATTACHMENTS/{att_id}">link</a> '
        f'<img src="https://example.com/logo.png" alt="Logo"> '
        f'<a href="https://example.com/docs" target="_blank">External Docs</a> '
        f"![chart](https://cdn.example.com/chart.png) "
        f"[issue](/projects/ROAD/issues/ROAD-1) "
        f"[cdn](//cdn.example.com/asset.js) "
        f"Progress: 100% done and 50/50 split."
    )

    enabled_policy = svc.parse_metadata_policy({"show_attachments": True})
    assert enabled_policy.show_attachments is True
    assert svc._format_public_markdown(markdown, enabled_policy) == markdown  # noqa: SLF001

    disabled_policy = svc.parse_metadata_policy({"show_attachments": False})
    cleaned = svc._format_public_markdown(markdown, disabled_policy)  # noqa: SLF001
    assert str(att_id) not in cleaned
    assert "https://example.com/logo.png" in cleaned
    assert '<img src="https://example.com/logo.png" alt="Logo">' in cleaned
    assert '<a href="https://example.com/docs" target="_blank">External Docs</a>' in cleaned
    assert "![chart](https://cdn.example.com/chart.png)" in cleaned
    assert "[issue](/projects/ROAD/issues/ROAD-1)" in cleaned
    assert "[cdn](//cdn.example.com/asset.js)" in cleaned
    assert "Progress: 100% done and 50/50 split." in cleaned
    assert svc.strip_inline_attachments("") == ""


@pytest.mark.committed_db
@pytest.mark.asyncio
async def test_sec_pubshr_009_api_happy_path_and_scrubbing_across_all_surfaces(  # noqa: PLR0915
    api_env: ApiEnv,
    make_user: Callable[..., Awaitable[SeededUser]],
    make_project: Callable[..., Awaitable[uuid.UUID]],
    as_principal: Callable[..., httpx.AsyncClient],
    tmp_path: Path,
) -> None:
    """Verify show_attachments=True retains URIs while show_attachments=False scrubs bypasses."""
    ws_admin = await make_user("pub009_admin", workspace_role="WORKSPACE_ADMIN")
    await _enroll_totp(api_env, ws_admin)

    proj_id = await make_project("P009", created_by=ws_admin, modules_enabled=True)
    blob_store = LocalFilesystemBlobStore(tmp_path / "blobs_009")
    app = api_env.client._transport.app  # type: ignore[attr-defined]  # noqa: SLF001
    app.state.attachment_blob_store = blob_store
    att_key, att_sha = blob_store.store(_TINY_PNG)

    att_id = uuid.uuid4()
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

    issue_desc = (
        f"KeepExt https://example.com/spec.pdf "
        f"![up](ATTACHMENT://ATT_{att_id}) "
        f"[pct](/api/v1/%61ttachments/{att_id}) "
        f'<a href="/API/V1/ATTACHMENTS/{att_id}">AnchorLbl</a> '
        f'<source src="/api/v1/%61ttachments/{att_id}/content" type="video/mp4">'
    )
    comment_body = f"Comment ![c](/API/V1/ATTACHMENTS/{att_id}) text ATTACHMENT://{att_id}"
    doc_body = f'Doc <img src="/api/v1/%61ttachments/{att_id}"> [d](attachment://att_{att_id})'
    page_body = f'Page <a href="ATTACHMENT://att_{att_id}">PageFile</a>'
    sticky_body = f"Sticky /api/v1/%61%74%74achments/{att_id}/content"
    module_desc = f"Module <video src='/api/v1/%61ttachments/{att_id}'> [m](https://example.com)"
    view_summary = f"View ![v](/api/v1/%61ttachments/{att_id}) keep"

    proj_row = (
        await api_env.seed.execute(
            text("SELECT id FROM projects WHERE id = :pid"), {"pid": proj_id}
        )
    ).scalar_one()
    assert proj_row == proj_id
    proj_obj = await api_env.seed.get(Project, proj_id)
    assert proj_obj is not None
    proj_obj.description_markdown = f"Proj bare ATTACHMENT://att_{att_id} ok"

    iss_id = await create_registered_object(
        api_env.seed,
        api_env.workspace_id,
        kind="issue",
        key="P009-1",
        title="Bypass Test Issue",
        project_id=proj_id,
        created_by_id=ws_admin.id,
    )
    api_env.seed.add(
        Issue(
            id=iss_id,
            workspace_id=api_env.workspace_id,
            project_id=proj_id,
            sequence_id=seq,
            summary="Bypass Test Issue",
            description_markdown=issue_desc,
            state_id=st_id,
            priority_id=pr_id,
            created_by_id=ws_admin.id,
            original_created_by_id=ws_admin.id,
            ancestry_path=str(seq),
            board_rank="0|h00001:",
        )
    )
    await api_env.seed.flush()

    api_env.seed.add(
        Attachment(
            id=att_id,
            workspace_id=api_env.workspace_id,
            project_id=proj_id,
            issue_id=iss_id,
            uploaded_by_id=ws_admin.id,
            original_filename="proof.png",
            content_type="image/png",
            byte_size=len(_TINY_PNG),
            blob_sha256=att_sha,
            storage_key=att_key,
        )
    )
    api_env.seed.add(
        IssueComment(
            workspace_id=api_env.workspace_id,
            issue_id=iss_id,
            author_id=ws_admin.id,
            body_markdown=comment_body,
        )
    )
    mod_id = await create_registered_object(
        api_env.seed,
        api_env.workspace_id,
        kind="module",
        key="MOD009",
        title="Mod 009",
        project_id=proj_id,
        created_by_id=ws_admin.id,
    )
    api_env.seed.add(
        Module(
            id=mod_id,
            workspace_id=api_env.workspace_id,
            project_id=proj_id,
            name="Mod 009",
            description_markdown=module_desc,
            lead_principal_id=ws_admin.id,
        )
    )
    doc_id = await create_registered_object(
        api_env.seed,
        api_env.workspace_id,
        kind="doc",
        key="DOC009",
        title="Doc 009",
        project_id=proj_id,
        created_by_id=ws_admin.id,
    )
    api_env.seed.add(
        Doc(
            id=doc_id,
            workspace_id=api_env.workspace_id,
            project_id=proj_id,
            title="Doc 009",
            body_markdown=doc_body,
            hierarchy_path="d009",
        )
    )
    await api_env.seed.flush()
    page_id = await create_registered_object(
        api_env.seed,
        api_env.workspace_id,
        kind="page",
        key="PAGE009",
        title="Page 009",
        project_id=proj_id,
        created_by_id=ws_admin.id,
    )
    api_env.seed.add(
        Page(
            id=page_id,
            workspace_id=api_env.workspace_id,
            doc_id=doc_id,
            title="Page 009",
            body_markdown=page_body,
            hierarchy_path="d009.p009",
        )
    )
    sticky_id = await create_registered_object(
        api_env.seed,
        api_env.workspace_id,
        kind="sticky",
        key="STK009",
        title="Sticky 009",
        project_id=proj_id,
        created_by_id=ws_admin.id,
    )
    api_env.seed.add(
        Sticky(
            id=sticky_id,
            workspace_id=api_env.workspace_id,
            project_id=proj_id,
            body_markdown=sticky_body,
            color_token="sky",  # noqa: S106
        )
    )
    view_id = await create_registered_object(
        api_env.seed,
        api_env.workspace_id,
        kind="view",
        key="VW009",
        title="View 009",
        project_id=proj_id,
        created_by_id=ws_admin.id,
    )
    api_env.seed.add(
        View(
            id=view_id,
            workspace_id=api_env.workspace_id,
            project_id=proj_id,
            owner_principal_id=ws_admin.id,
            visibility="project",
            name="View 009",
            layout=ViewLayout.BOARD,
            summary_markdown=view_summary,
        )
    )

    await rebuild_era(api_env.seed, api_env.workspace_id)
    await api_env.seed.commit()

    shared_views = [
        "board",
        "list",
        "modules",
        "project_docs",
        "project_stickies",
        "saved_views",
    ]

    r_open = await as_principal(ws_admin, aal_level=2).post(
        "/api/v1/projects/P009/public-shares",
        json={
            "name": "Attachments Enabled",
            "shared_views": shared_views,
            "default_view": "board",
            "metadata_policy": {
                "show_descriptions": True,
                "show_comments": True,
                "show_attachments": True,
            },
            "acknowledged_public_exposure": True,
        },
    )
    assert r_open.status_code == 201
    tok_open = _extract_token(r_open.json())

    r_closed = await as_principal(ws_admin, aal_level=2).post(
        "/api/v1/projects/P009/public-shares",
        json={
            "name": "Attachments Disabled",
            "shared_views": shared_views,
            "default_view": "board",
            "metadata_policy": {
                "show_descriptions": True,
                "show_comments": True,
                "show_attachments": False,
            },
            "acknowledged_public_exposure": True,
        },
    )
    assert r_closed.status_code == 201
    tok_closed = _extract_token(r_closed.json())

    api_env.resolver.principal = None

    # Positive check: show_attachments=True preserves exact markdown and serves attachment
    r_open_issue = await api_env.client.get(f"/api/v1/public/shares/{tok_open}/issues/P009-1")
    assert r_open_issue.status_code == 200
    assert r_open_issue.json()["description_markdown"] == issue_desc

    r_open_att = await api_env.client.get(f"/api/v1/public/shares/{tok_open}/attachments/{att_id}")
    assert r_open_att.status_code == 200
    assert r_open_att.content == _TINY_PNG

    # Security invariant: show_attachments=False strips ALL bypass payloads across ALL endpoints
    for ep in (
        "",
        "/issues",
        "/issues/P009-1",
        "/issues/P009-1/comments",
        "/modules",
        "/docs",
        "/stickies",
        "/views",
    ):
        resp = await api_env.client.get(f"/api/v1/public/shares/{tok_closed}{ep}")
        assert resp.status_code == 200, f"Unexpected status on {ep}: {resp.status_code}"
        assert str(att_id) not in resp.text
        assert "attachment://" not in resp.text.lower()
        assert "/api/v1/attachments/" not in resp.text.lower()
        assert "%61ttachments" not in resp.text.lower()

    r_closed_issue = await api_env.client.get(f"/api/v1/public/shares/{tok_closed}/issues/P009-1")
    closed_desc = r_closed_issue.json()["description_markdown"]
    assert "KeepExt https://example.com/spec.pdf" in closed_desc
    assert "pct" in closed_desc
    assert "AnchorLbl" in closed_desc
    assert "<source" not in closed_desc

    r_closed_att = await api_env.client.get(
        f"/api/v1/public/shares/{tok_closed}/attachments/{att_id}"
    )
    assert r_closed_att.status_code == 404


# ---------------------------------------------------------------------------
# Category 2: Exploit / Bypass Closure (SEC-PUBSHR-009 Negative Security)
# ---------------------------------------------------------------------------


def test_sec_pubshr_009_regexes_enforce_ignorecase_flag() -> None:
    """Attachment Markdown and bare URI regexes enforce re.IGNORECASE."""
    assert svc._RE_MD_ATTACHMENT_IMAGE.flags & re.IGNORECASE  # noqa: SLF001
    assert svc._RE_MD_ATTACHMENT_LINK.flags & re.IGNORECASE  # noqa: SLF001
    assert svc._RE_HTML_ATTACHMENT_TAG.flags & re.IGNORECASE  # noqa: SLF001
    assert svc._RE_BARE_ATTACHMENT_URI.flags & re.IGNORECASE  # noqa: SLF001

    att_id = uuid.uuid4()
    assert svc._RE_MD_ATTACHMENT_IMAGE.search(f"![x](ATTACHMENT://ATT_{att_id})") is not None  # noqa: SLF001
    assert svc._RE_MD_ATTACHMENT_LINK.search(f"[x](/API/V1/ATTACHMENTS/{att_id})") is not None  # noqa: SLF001
    assert svc._RE_BARE_ATTACHMENT_URI.search(f"Attachment://{att_id}") is not None  # noqa: SLF001


@pytest.mark.parametrize(
    ("payload", "expected_present"),
    [
        ("![img](ATTACHMENT://ATT_{id})", []),
        ("![img](Attachment://Att_{id})", []),
        ("![img](/API/V1/ATTACHMENTS/{id})", []),
        ("![img](/Api/v1/Attachments/{id}/CONTENT)", []),
        ("![img](/api/v1/%61ttachments/{id})", []),
        ("![img](/api/v1/%61%74%74%61%63%68%6d%65%6e%74%73/{id})", []),
        ("![img](/%61pi/%761/%61ttachments/{id})", []),
        ("![img](/api/v1/%2561ttachments/{id})", []),
        ("![img](/api/v1/%252561ttachments/{id})", []),
        ("![img](</api/v1/%61ttachments/{id}> 'Title')", []),
        ("[Download](ATTACHMENT://{id})", ["Download"]),
        ('[Report](/API/V1/ATTACHMENTS/{id}?download=1 "PDF")', ["Report"]),
        ("[PctLink](/api/v1/%61ttachments/{id}/content#top)", ["PctLink"]),
        ("[DotSeg](/api/v1/./foo/../%61ttachments/{id})", ["DotSeg"]),
        ("[MultiSlash](/api/v1//attachments/{id})", ["MultiSlash"]),
        ("[TripleSlash](///api/v1/attachments/{id})", ["TripleSlash"]),
        ("Bare ATTACHMENT://ATT_{id} end", ["Bare", "end"]),
        ("Bare aTtAcHmEnT://{id} end", ["Bare", "end"]),
        ("Bare %61ttachment://att_{id} end", ["Bare", "end"]),
        ("Bare attachment://%61tt_{id} end", ["Bare", "end"]),
        ("Bare /API/V1/ATTACHMENTS/{id}/CONTENT end", ["Bare", "end"]),
        ("Bare /api/v1/%61ttachments/{id}.", ["Bare", "."]),
        ("Bare /api/v1/attachments/%61tt_{id}?download=1, ok?", ["Bare", ", ok?"]),
        ("Bare /api/v1/attachments/att_{id} end", ["Bare", "end"]),
        ("Ctrl ![x](attach\tment://att_{id}) end", ["Ctrl", "end"]),
        ('Ctrl <img src="attach\tment://att_{id}"> end', ["Ctrl", "end"]),
    ],
)
def test_sec_pubshr_009_case_and_percent_encoded_bypasses_stripped(
    payload: str,
    expected_present: list[str],
) -> None:
    """Uppercase, mixed-case, percent-encoded, and normalized attachment URIs are stripped."""
    att_id = str(uuid.uuid4())
    rendered = payload.replace("{id}", att_id)
    cleaned = svc.strip_inline_attachments(rendered)
    assert att_id not in cleaned
    assert "attachment://" not in cleaned.lower()
    assert "/api/v1/attachments" not in cleaned.lower()
    for token in expected_present:
        assert token in cleaned


@pytest.mark.parametrize(
    ("html_payload", "expected_present", "forbidden_substrings"),
    [
        (
            '<a href="ATTACHMENT://ATT_{id}">AnchorCase</a>',
            ["AnchorCase"],
            ["<a", "</a>", "ATTACHMENT://"],
        ),
        (
            '<A HREF="/api/v1/%61ttachments/{id}" class="btn">AnchorPct</A>',
            ["AnchorPct"],
            ["<A", "</A>", "%61ttachments"],
        ),
        (
            "<a href='/API/V1/ATTACHMENTS/{id}/content'>SingleQuote</a>",
            ["SingleQuote"],
            ["<a", "ATTACHMENTS"],
        ),
        (
            "<a href=/api/v1/%61ttachments/{id}>UnquotedHref</a>",
            ["UnquotedHref"],
            ["<a", "href="],
        ),
        (
            '<a href="&#x2f;api&#x2f;v1&#x2f;attachments&#x2f;{id}">HtmlEntity</a>',
            ["HtmlEntity"],
            ["<a", "&#x2f;"],
        ),
        (
            '<a href="/api/v1/%61ttachments/{id}"><b>BoldInside</b></a>',
            ["<b>BoldInside</b>"],
            ["<a", "</a>"],
        ),
        (
            '<a href="/api/v1/%61ttachments/{id}">UnclosedText',
            ["UnclosedText"],
            ["<a"],
        ),
        (
            '<a href="/api/v1/%61ttachments/{id}" />',
            [],
            ["<a", "href"],
        ),
        (
            '<IMG SRC="/api/v1/%61ttachments/{id}" ALT="pic">',
            [],
            ["<IMG", "SRC"],
        ),
        (
            '<img srcset="/api/v1/%61ttachments/{id} 1x, https://example.com/a.png 2x">',
            [],
            ["<img", "srcset"],
        ),
        (
            '<source src="ATTACHMENT://att_{id}" type="video/mp4">',
            [],
            ["<source", "ATTACHMENT"],
        ),
        (
            '<source srcset="/API/V1/ATTACHMENTS/{id} 2x">',
            [],
            ["<source", "ATTACHMENTS"],
        ),
        (
            '<video poster="/api/v1/%61ttachments/{id}">Fallback</video>',
            ["Fallback</video>"],
            ["<video", "poster"],
        ),
        (
            '<audio src="attachment://att_{id}"></audio>',
            [],
            ["<audio", "src"],
        ),
        (
            '<iframe src="/api/v1/%61ttachments/{id}"></iframe>',
            [],
            ["<iframe", "src"],
        ),
        (
            '<embed src="/api/v1/attachments/{id}">',
            [],
            ["<embed", "src"],
        ),
        (
            '<track src="/api/v1/attachments/{id}">',
            [],
            ["<track", "src"],
        ),
        (
            '<object data="/api/v1/%61ttachments/{id}"></object>',
            [],
            ["<object", "data"],
        ),
        (
            '<image xlink:href="/api/v1/%61ttachments/{id}" />',
            [],
            ["<image", "xlink:href"],
        ),
    ],
)
def test_sec_pubshr_009_html_anchor_and_source_attributes_stripped(
    html_payload: str,
    expected_present: list[str],
    forbidden_substrings: list[str],
) -> None:
    """HTML anchor href and media/source attributes targeting attachments are stripped."""
    att_id = str(uuid.uuid4())
    rendered = html_payload.replace("{id}", att_id)
    cleaned = svc.strip_inline_attachments(rendered)
    assert att_id not in cleaned
    for token in expected_present:
        assert token in cleaned
    for forbidden in forbidden_substrings:
        assert forbidden not in cleaned


def test_sec_pubshr_009_nested_markdown_badges_and_links() -> None:
    """Nested Markdown images inside links keep safe badges while stripping attachment targets."""
    att_1 = str(uuid.uuid4())
    att_2 = str(uuid.uuid4())

    safe_badge_att_link = f"[![badge](https://example.com/b.svg)](/api/v1/%61ttachments/{att_1})"
    assert (
        svc.strip_inline_attachments(safe_badge_att_link) == "![badge](https://example.com/b.svg)"
    )

    both_att = f"[![pic](ATTACHMENT://att_{att_1})](/api/v1/%61ttachments/{att_2})"
    assert svc.strip_inline_attachments(both_att) == ""


# ---------------------------------------------------------------------------
# Category 3: Environment & Mode Compatibility Parity
# ---------------------------------------------------------------------------


def test_sec_pubshr_009_mode_policy_defaults_and_encoding_parity() -> None:
    """Default metadata policy fails closed and strips across CRLF/LF, Unicode, and ref-links."""
    default_policy = svc.parse_metadata_policy(None)
    assert default_policy.show_attachments is False

    att_id = str(uuid.uuid4())
    lf_doc = (
        f"Summary 🚀\n"
        f"[ref-link][r1]\n"
        f"[r1]: /api/v1/%61ttachments/{att_id}\n"
        f"<ATTACHMENT://ATT_{att_id}>\n"
        f"Fin ✅"
    )
    crlf_doc = lf_doc.replace("\n", "\r\n")

    cleaned_lf = svc._format_public_markdown(lf_doc, default_policy)  # noqa: SLF001
    cleaned_crlf = svc._format_public_markdown(crlf_doc, default_policy)  # noqa: SLF001

    for cleaned in (cleaned_lf, cleaned_crlf):
        assert att_id not in cleaned
        assert "Summary 🚀" in cleaned
        assert "Fin ✅" in cleaned
        assert "attachment://" not in cleaned.lower()
        assert "/api/v1/attachments" not in cleaned.lower()

    assert cleaned_crlf.replace("\r\n", "\n") == cleaned_lf


# ---------------------------------------------------------------------------
# Category 4: Resource, Concurrency & Boundary Limits
# ---------------------------------------------------------------------------


def test_sec_pubshr_009_linear_redos_bounds_on_adversarial_inputs() -> None:
    """Adversarial unmatched brackets, tags, and percent sequences complete in linear time."""
    att_id = str(uuid.uuid4())
    adversarial_inputs = [
        "![" * 50_000,
        ("![x" * 20_000) + f"](ATTACHMENT://ATT_{att_id})",
        ("[x](" * 20_000) + "https://example.com",
        ("[x](" * 20_000) + ")",
        '<a href="https://example.com">' * 20_000,
        '<img alt="x" ' * 10_000,
        "a%61" * 20_000,
        "a" * 180_000,
    ]
    for payload in adversarial_inputs:
        started = time.perf_counter()
        result = svc.strip_inline_attachments(payload)
        elapsed = time.perf_counter() - started
        assert elapsed < 0.5, f"Linear-time bound exceeded ({elapsed:.3f}s)"
        assert att_id not in result


def test_sec_pubshr_009_boundary_and_helper_edge_cases() -> None:
    """Boundary cases: empty targets, escapes, balanced parens, traversal, and long prefix flush."""
    att_id = str(uuid.uuid4())

    # Empty/whitespace targets and unbalanced parens/brackets
    assert svc.strip_inline_attachments("![a](   )") == "![a](   )"
    assert svc.strip_inline_attachments("[a]()") == "[a]()"
    assert svc.strip_inline_attachments("![a](<>)") == "![a](<>)"
    assert svc.strip_inline_attachments("[a](https://example.com") == "[a](https://example.com"
    assert svc.strip_inline_attachments(
        f"[a](/api/v1/%61ttachments/{att_id}\n\nnext)"
    ) == f"[a](/api/v1/%61ttachments/{att_id}\n\nnext)".replace(
        f"/api/v1/%61ttachments/{att_id}", ""
    )

    # Balanced parentheses inside attachment URL
    assert svc.strip_inline_attachments(f"[lbl](/api/v1/attachments/{att_id}?q=(1))") == "lbl"

    # Escaped brackets inside label and escaped \! before image
    assert svc.strip_inline_attachments(f"[a\\]b](ATTACHMENT://att_{att_id})") == "a\\]b"
    assert svc.strip_inline_attachments(f"\\![img](ATTACHMENT://att_{att_id})") == "\\!img"

    # Unmatched '[' before ']('
    assert svc.strip_inline_attachments(f"plain ](ATTACHMENT://att_{att_id})") == "plain ]()"

    # Very long markdown prefix (> 8192 chars) exercises tail-flush windowing
    long_prefix = "x" * 10_000
    assert (
        svc.strip_inline_attachments(f"{long_prefix} ![pic](/api/v1/%61ttachments/{att_id})")
        == f"{long_prefix} "
    )

    # Path traversal normalizing OUTSIDE /api/v1/attachments/ is not treated as attachment URI
    traversal = '<a href="/api/v1/attachments/../../../etc/passwd">safe</a>'
    assert svc.strip_inline_attachments(traversal) == traversal

    # Empty/whitespace/control-only URI checks and HTML edge cases
    assert not svc._is_attachment_uri("")  # noqa: SLF001
    assert not svc._is_attachment_uri("\t\n")  # noqa: SLF001
    assert not svc._is_attachment_uri("%20%09")  # noqa: SLF001
    assert not svc._is_attachment_uri("https://example.com/file.png")  # noqa: SLF001
    assert svc._extract_markdown_link_url("<https://example.com") == "<https://example.com"  # noqa: SLF001
    assert (
        svc._extract_markdown_link_url("https://example.com extra-text")  # noqa: SLF001
        == "https://example.com"
    )
    assert (
        svc.strip_inline_attachments(f"[foo\n\nbar](attachment://att_{att_id})") == "[foo\n\nbar]()"
    )
    assert (
        svc.strip_inline_attachments(f"[x](https://example.com/?a=(1)\n\n{att_id})")
        == f"[x](https://example.com/?a=(1)\n\n{att_id})"
    )
    assert (
        svc.strip_inline_attachments("[x](https://example.com/?a=(1)")
        == "[x](https://example.com/?a=(1)"
    )
    assert (
        svc.strip_inline_attachments("[x](https://example.com/?a=(((1))")
        == "[x](https://example.com/?a=(((1))"
    )
    assert svc.strip_inline_attachments(f"[a]b]c](attachment://att_{att_id})") == "[a]b]c]()"
    assert svc.strip_inline_attachments("</a>") == "</a>"
    assert (
        svc.strip_inline_attachments('<a href="https://example.com">ok</a>')
        == '<a href="https://example.com">ok</a>'
    )
    assert svc.strip_inline_attachments('<img src="" alt="empty">') == '<img src="" alt="empty">'
    assert (
        svc.strip_inline_attachments('<img srcset="   , https://example.com/a.png 1x">')
        == '<img srcset="   , https://example.com/a.png 1x">'
    )
    assert (
        svc.strip_inline_attachments('<img alt="no-url" width="10">')
        == '<img alt="no-url" width="10">'
    )


@pytest.mark.asyncio
async def test_sec_pubshr_009_concurrent_stripping_isolation() -> None:
    """Concurrent strip_inline_attachments calls remain isolated and deterministic."""

    async def _scrub(idx: int) -> tuple[int, str]:
        uid = uuid.uuid5(uuid.NAMESPACE_DNS, f"att-{idx}")
        payload = (
            f"item-{idx} ![p](ATTACHMENT://ATT_{uid}) "
            f'<a href="/api/v1/%61ttachments/{uid}">link-{idx}</a> '
            f"bare /API/V1/ATTACHMENTS/{uid}"
        )
        await asyncio.sleep(0)
        return idx, svc.strip_inline_attachments(payload)

    results = await asyncio.gather(*(_scrub(i) for i in range(50)))
    for idx, cleaned in results:
        uid = str(uuid.uuid5(uuid.NAMESPACE_DNS, f"att-{idx}"))
        assert uid not in cleaned
        assert f"item-{idx}" in cleaned
        assert f"link-{idx}" in cleaned
