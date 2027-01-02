# Copyright 2026 Kanban Platform Contributors
# Apache-2.0 License. See LICENSE for details.
"""Security tests for public project shares: FORCE RLS, CRYP-04 AAD, and log scrubbing (KAN-604)."""

from __future__ import annotations

import hashlib
import logging
import uuid
from datetime import UTC, datetime
from typing import TYPE_CHECKING

import pytest
from sqlalchemy import select, text
from sqlalchemy.exc import DBAPIError, IntegrityError

from database.models import (
    Issue,
    ProjectPublicShare,
)
from database.session import RLSContext, RLSSessionFactory
from kanban.logging import (
    KanbanLogFormatter,
    sanitize_log_text,
    scrub_log_secrets,
)
from kanban.security.envelope import (
    CODE_TAG_MISMATCH,
    EnvelopeDecryptError,
    SealedSecret,
    StaticKekProvider,
    open_bound,
)
from kanban.security.permissions import Capability
from kanban.services.public_share_service import (
    build_public_share_aad,
    generate_public_share_token,
    seal_public_share_token,
    strip_inline_attachments,
    unseal_public_share_token,
)
from kanban.storage_contracts import CRYPTO_DERIVATION_CONTRACTS
from kanban.tests.security.helpers import (
    add_acl_entry,
    add_role_binding,
    create_project,
    create_registered_object,
    create_user,
    create_workspace,
    rebuild_era,
)

if TYPE_CHECKING:
    from sqlalchemy.ext.asyncio import AsyncEngine, AsyncSession

pytestmark = pytest.mark.committed_db


def _make_kek() -> StaticKekProvider:
    return StaticKekProvider({"kek-v1": b"k" * 32}, current="kek-v1")


def test_cryp04_aad_contract_and_envelope_roundtrip() -> None:
    """CRYP-04 registers public-share AAD and seal/open enforces exact AAD binding."""
    aad_formats = CRYPTO_DERIVATION_CONTRACTS["CRYP-04"].aad_formats
    assert any("kanban/public-share/v1" in fmt for fmt in aad_formats)

    share_id = uuid.uuid4()
    ws_id = uuid.uuid4()
    proj_id = uuid.uuid4()
    kek = _make_kek()

    token, digest = generate_public_share_token()
    assert token.startswith("shr_")
    assert len(token) == 47
    assert digest == hashlib.sha256(token.encode("utf-8")).digest()
    assert len(digest) == 32

    aad = build_public_share_aad(share_id, ws_id, proj_id)
    assert aad == f"kanban/public-share/v1|{share_id}|{ws_id}|{proj_id}".encode()

    sealed = seal_public_share_token(
        share_id=share_id,
        workspace_id=ws_id,
        project_id=proj_id,
        token=token,
        kek=kek,
    )

    now = datetime.now(UTC)
    row = ProjectPublicShare(
        id=share_id,
        workspace_id=ws_id,
        project_id=proj_id,
        name="Board Preset",
        token_sha256=digest,
        token_sealed=sealed.encrypted_secret_blob,
        wrapped_dek=sealed.wrapped_dek,
        dek_kid=sealed.dek_kid,
        share_principal_id=uuid.uuid4(),
        shared_views_json=["board"],
        default_view="board",
        metadata_policy_json={"show_descriptions": True},
        created_by_id=uuid.uuid4(),
        acknowledged_at=now,
        acknowledged_by_id=uuid.uuid4(),
        created_at=now,
        updated_at=now,
    )
    assert unseal_public_share_token(row, kek) == token

    # Tampering with share_id, workspace_id, or project_id MUST fail AES-GCM tag verification
    for bad_aad in (
        build_public_share_aad(uuid.uuid4(), ws_id, proj_id),
        build_public_share_aad(share_id, uuid.uuid4(), proj_id),
        build_public_share_aad(share_id, ws_id, uuid.uuid4()),
    ):
        with pytest.raises(EnvelopeDecryptError) as exc_info:
            open_bound(
                SealedSecret(
                    encrypted_secret_blob=sealed.encrypted_secret_blob,
                    wrapped_dek=sealed.wrapped_dek,
                    dek_kid=sealed.dek_kid,
                ),
                bad_aad,
                kek,
            )
        assert exc_info.value.code == CODE_TAG_MISMATCH


def test_logging_scrubs_public_share_tokens() -> None:
    """kanban/logging.py redacts shr_[A-Za-z0-9_-]{32,} tokens across all log surfaces."""
    token, _ = generate_public_share_token()
    assert len(token) >= 40

    raw_url = f"GET /api/v1/public/shares/{token}/issues HTTP/1.1 200"
    scrubbed = scrub_log_secrets(raw_url)
    assert token not in scrubbed
    assert "[REDACTED:PUBLIC_SHARE_TOKEN]" in scrubbed

    sanitized = sanitize_log_text(f"share={token}\nforged-line")
    assert token not in sanitized
    assert "[REDACTED:PUBLIC_SHARE_TOKEN]" in sanitized
    assert "\n" not in sanitized

    formatter = KanbanLogFormatter()
    rec = logging.LogRecord(
        name="uvicorn.access",
        level=logging.INFO,
        pathname=__file__,
        lineno=1,
        msg='127.0.0.1 - "GET /api/v1/public/shares/%s HTTP/1.1" 200',
        args=(token,),
        exc_info=None,
    )
    formatted = formatter.format(rec)
    assert token not in formatted
    assert "[REDACTED:PUBLIC_SHARE_TOKEN]" in formatted

    # Short non-token prefix must remain untouched
    benign = "prefix shr_short is not a full token"
    assert scrub_log_secrets(benign) == benign


def test_strip_inline_attachments_removes_all_uri_forms() -> None:
    """strip_inline_attachments strips canonical, legacy, HTML, and bare attachment URIs."""
    att_id = uuid.uuid4()
    md = (
        f"Intro ![img](attachment://att_{att_id}) "
        f"and [download](attachment://{att_id}) "
        f'and <img src="/api/v1/attachments/{att_id}" alt="x"> '
        f"bare attachment://att_{att_id} done."
    )
    cleaned = strip_inline_attachments(md)
    assert "attachment://" not in cleaned
    assert "/api/v1/attachments/" not in cleaned
    assert str(att_id) not in cleaned
    assert "Intro" in cleaned
    assert "download" in cleaned
    assert "done." in cleaned
    assert strip_inline_attachments("") == ""


@pytest.mark.asyncio
async def test_force_rls_isolation_and_security_definer_resolver(  # noqa: PLR0915
    committed_db_session: AsyncSession,
    pg_worker_db: AsyncEngine,
) -> None:
    """Verify FORCE RLS on project_public_shares, kb_auth resolver, and read-only containment."""
    ws_a = await create_workspace(committed_db_session, name="WS Alpha")
    ws_b = await create_workspace(committed_db_session, name="WS Beta")

    admin_a = await create_user(
        committed_db_session, ws_a, handle="@admin_a", display_name="Admin A"
    )
    member_a = await create_user(
        committed_db_session, ws_a, handle="@member_a", display_name="Member A"
    )
    admin_b = await create_user(
        committed_db_session, ws_b, handle="@admin_b", display_name="Admin B"
    )

    await add_role_binding(
        committed_db_session, ws_a, admin_a, role="WORKSPACE_ADMIN", scope_type="workspace"
    )
    await add_role_binding(
        committed_db_session, ws_a, member_a, role="WORKSPACE_MEMBER", scope_type="workspace"
    )
    await add_role_binding(
        committed_db_session, ws_b, admin_b, role="WORKSPACE_ADMIN", scope_type="workspace"
    )

    proj_a1 = await create_project(
        committed_db_session, ws_a, identifier="ALPA", name="Alpha One", created_by_id=admin_a
    )
    proj_a2 = await create_project(
        committed_db_session, ws_a, identifier="ALPB", name="Alpha Two", created_by_id=admin_a
    )

    # Create read-only SERVICE_PRINCIPAL bound ONLY to proj_a1
    sp_id = uuid.uuid4()
    await committed_db_session.execute(
        text(
            "INSERT INTO principals (id, workspace_id, principal_type, status, display_name) "
            "VALUES (:id, :ws, 'SERVICE_PRINCIPAL', 'ACTIVE', :name)"
        ),
        {"id": sp_id, "ws": ws_a, "name": f"public-share:{proj_a1}"},
    )
    await add_role_binding(
        committed_db_session,
        ws_a,
        sp_id,
        role="VIEWER",
        scope_type="project",
        project_id=proj_a1,
    )

    # Create issues in proj_a1 (visible + DENY VIEW) and proj_a2 (other project)
    async def _seed_issue(proj_id: uuid.UUID, key: str, summary: str) -> uuid.UUID:
        st_id = (
            await committed_db_session.execute(
                text(
                    "SELECT id FROM workflow_states WHERE project_id = :pid AND is_default = true"
                ),
                {"pid": proj_id},
            )
        ).scalar_one()
        pr_id = (
            await committed_db_session.execute(
                text(
                    "SELECT id FROM project_priorities "
                    "WHERE project_id = :pid AND is_default = true"
                ),
                {"pid": proj_id},
            )
        ).scalar_one()
        seq = (
            await committed_db_session.execute(
                text("SELECT allocate_issue_sequence(:pid)"),
                {"pid": proj_id},
            )
        ).scalar_one()
        oid = await create_registered_object(
            committed_db_session,
            ws_a,
            kind="issue",
            key=key,
            title=summary,
            project_id=proj_id,
            created_by_id=admin_a,
        )
        await committed_db_session.execute(
            text(
                "INSERT INTO issues ("
                "  id, workspace_id, project_id, sequence_id, summary, "
                "  state_id, priority_id, created_by_id, original_created_by_id, "
                "  ancestry_path, board_rank"
                ") VALUES ("
                "  :id, :ws, :pid, :seq, :summary, :st, :pr, :u, :u, :anc, '0|hzzzzz:'"
                ")"
            ),
            {
                "id": oid,
                "ws": ws_a,
                "pid": proj_id,
                "seq": seq,
                "summary": summary,
                "st": st_id,
                "pr": pr_id,
                "u": admin_a,
                "anc": str(seq),
            },
        )
        return oid

    iss_visible = await _seed_issue(proj_a1, "ALPA-1", "Visible Public Issue")
    iss_denied = await _seed_issue(proj_a1, "ALPA-2", "Secret ACL Denied Issue")
    iss_other_proj = await _seed_issue(proj_a2, "ALPB-1", "Other Project Issue")

    await add_acl_entry(
        committed_db_session,
        ws_a,
        iss_denied,
        sp_id,
        effect="DENY",
        capability_mask=Capability.VIEW,
    )

    # Insert active public share row
    kek = _make_kek()
    share_id = uuid.uuid4()
    token, digest = generate_public_share_token()
    sealed = seal_public_share_token(
        share_id=share_id, workspace_id=ws_a, project_id=proj_a1, token=token, kek=kek
    )
    now = datetime.now(UTC)
    committed_db_session.add(
        ProjectPublicShare(
            id=share_id,
            workspace_id=ws_a,
            project_id=proj_a1,
            name="Roadmap Share",
            description="Internal admin note",
            token_sha256=digest,
            token_sealed=sealed.encrypted_secret_blob,
            wrapped_dek=sealed.wrapped_dek,
            dek_kid=sealed.dek_kid,
            share_principal_id=sp_id,
            shared_views_json=["list", "board"],
            default_view="board",
            metadata_policy_json={"show_descriptions": True, "show_comments": False},
            created_by_id=admin_a,
            acknowledged_at=now,
            acknowledged_by_id=admin_a,
            created_at=now,
            updated_at=now,
        )
    )
    await rebuild_era(committed_db_session, ws_a)
    await committed_db_session.commit()

    # Open kanban_app RLS session factory (non-bypass role)
    import os  # noqa: PLC0415

    from sqlalchemy.ext.asyncio import create_async_engine  # noqa: PLC0415

    from database.testing.pg_harness import build_dsn  # noqa: PLC0415

    db_name = pg_worker_db.url.database or "kanban_test"
    sock = os.environ.get("KB_TEST_PGHOST", "/tmp/kb-pgsock")
    app_engine = create_async_engine(
        build_dsn(database=db_name, host=sock, user="kanban_app"),
        pool_size=4,
        max_overflow=0,
    )
    sf = RLSSessionFactory(app_engine)
    try:
        # 1. Cross-workspace admin sees 0 rows in project_public_shares
        async with sf.session(RLSContext(principal_id=admin_b, workspace_id=ws_b)) as sess:
            rows = (await sess.execute(select(ProjectPublicShare))).scalars().all()
            assert rows == []

        # 2. Same-workspace regular member sees 0 rows in project_public_shares
        async with sf.session(RLSContext(principal_id=member_a, workspace_id=ws_a)) as sess:
            rows = (await sess.execute(select(ProjectPublicShare))).scalars().all()
            assert rows == []

        # 3. Same-workspace admin sees the share row
        async with sf.session(RLSContext(principal_id=admin_a, workspace_id=ws_a)) as sess:
            rows = (await sess.execute(select(ProjectPublicShare))).scalars().all()
            assert [r.id for r in rows] == [share_id]

        # 4. SECURITY DEFINER resolver resolves active token under anonymous context
        anon_ctx = RLSContext(
            principal_id=uuid.UUID(int=0),
            workspace_id=uuid.UUID(int=0),
            token_scopes=("auth",),
            aal_level=1,
            read_only=True,
        )
        async with sf.session(anon_ctx) as sess:
            resolved = (
                (
                    await sess.execute(
                        text("SELECT * FROM kb_auth.resolve_public_share_token(:d)"),
                        {"d": digest},
                    )
                )
                .mappings()
                .first()
            )
            assert resolved is not None
            assert resolved["id"] == share_id
            assert resolved["project_id"] == proj_a1
            assert resolved["share_principal_id"] == sp_id
            assert "description" not in resolved
            assert "token_sealed" not in resolved

            # Bad digest length returns empty
            bad_res = (
                (
                    await sess.execute(
                        text("SELECT * FROM kb_auth.resolve_public_share_token(:d)"),
                        {"d": b"short"},
                    )
                )
                .mappings()
                .first()
            )
            assert bad_res is None

        # 5. Public share RLSContext containment: sees ONLY proj_a1 visible issue, NOT denied,
        #    NOT proj_a2, NOT project_public_shares, and blocks ALL writes (READ ONLY)
        pub_ctx = RLSContext(
            principal_id=sp_id,
            workspace_id=ws_a,
            token_scopes=("read",),
            aal_level=1,
            ephemeral_project_id=proj_a1,
            credential_projects=(proj_a1,),
            credential_capability_mask=1,
            read_only=True,
        )
        async with sf.session(pub_ctx) as sess:
            visible_ids = {row.id for row in (await sess.execute(select(Issue))).scalars().all()}
            assert iss_visible in visible_ids
            assert iss_denied not in visible_ids
            assert iss_other_proj not in visible_ids

            # Cannot directly read project_public_shares table
            share_rows = (await sess.execute(select(ProjectPublicShare))).scalars().all()
            assert share_rows == []

            # Transaction is strictly READ ONLY at PostgreSQL level
            with pytest.raises(DBAPIError):
                await sess.execute(
                    text("UPDATE issues SET summary = 'pwned' WHERE id = :id"),
                    {"id": iss_visible},
                )

        # 6. Soft-deleting parent project causes resolver to immediately return 0 rows
        await committed_db_session.execute(
            text("UPDATE objects SET deleted_at = clock_timestamp() WHERE id = :pid"),
            {"pid": proj_a1},
        )
        await committed_db_session.commit()
        async with sf.session(anon_ctx) as sess:
            after_del = (
                (
                    await sess.execute(
                        text("SELECT * FROM kb_auth.resolve_public_share_token(:d)"),
                        {"d": digest},
                    )
                )
                .mappings()
                .first()
            )
            assert after_del is None
    finally:
        await app_engine.dispose()


@pytest.mark.asyncio
async def test_db_check_constraints_enforced(
    committed_db_session: AsyncSession,
) -> None:
    """Verify PostgreSQL CHECK constraints enforce views/default_view, reactions, and name."""
    ws = await create_workspace(committed_db_session, name="Constraints WS")
    admin = await create_user(
        committed_db_session, ws, handle="@chk_admin", display_name="Check Admin"
    )
    proj = await create_project(
        committed_db_session, ws, identifier="CHK", name="Check Project", created_by_id=admin
    )
    sp_id = uuid.uuid4()
    await committed_db_session.execute(
        text(
            "INSERT INTO principals (id, workspace_id, principal_type, status, display_name) "
            "VALUES (:id, :ws, 'SERVICE_PRINCIPAL', 'ACTIVE', 'public-share:chk')"
        ),
        {"id": sp_id, "ws": ws},
    )
    await committed_db_session.commit()

    now = datetime.now(UTC)

    async def _insert_bad_share(
        name: str,
        tok: bytes,
        views: list[str],
        default_view: str,
        policy: dict[str, bool],
    ) -> None:
        async with committed_db_session.begin_nested():
            committed_db_session.add(
                ProjectPublicShare(
                    workspace_id=ws,
                    project_id=proj,
                    name=name,
                    token_sha256=hashlib.sha256(tok).digest(),
                    token_sealed=b"sealed",
                    wrapped_dek=b"dek",
                    dek_kid="kek-v1",
                    share_principal_id=sp_id,
                    shared_views_json=views,
                    default_view=default_view,
                    metadata_policy_json=policy,
                    created_by_id=admin,
                    acknowledged_at=now,
                    acknowledged_by_id=admin,
                )
            )
            await committed_db_session.flush()

    # 1. default_view NOT in shared_views_json -> CHECK violation
    with pytest.raises(IntegrityError):
        await _insert_bad_share(
            "Bad Default",
            b"tok1",
            ["list"],
            "board",
            {"show_comments": False, "show_reactions": False},
        )

    # 2. show_reactions=true without show_comments=true -> CHECK violation
    with pytest.raises(IntegrityError):
        await _insert_bad_share(
            "Bad Reactions",
            b"tok2",
            ["list"],
            "list",
            {"show_comments": False, "show_reactions": True},
        )

    # 3. Empty shared_views_json -> CHECK violation
    with pytest.raises(IntegrityError):
        await _insert_bad_share(
            "Empty Views", b"tok3", [], "list", {"show_comments": False, "show_reactions": False}
        )


def test_schema_validators_and_history_sanitizer_edge_cases() -> None:
    """Cover schema validator edge cases and every positive history sanitizer branch."""
    from pydantic import ValidationError  # noqa: PLC0415

    from database.models import ActivityRecord  # noqa: PLC0415
    from kanban.api.v1.schemas.public_share import (  # noqa: PLC0415
        PublicShareCreateRequest,
        PublicShareMetadataPolicy,
        PublicShareUpdateRequest,
    )
    from kanban.services.public_share_service import _sanitize_history_record  # noqa: PLC0415

    # Create schema validation: whitespace name, blank description, deduplicated views
    with pytest.raises(ValidationError):
        PublicShareCreateRequest(
            name="   ",
            shared_views=["list"],
            default_view="list",
            acknowledged_public_exposure=True,
        )

    c_req = PublicShareCreateRequest(
        name="  Demo Share  ",
        description="   ",
        shared_views=["board", "board", "list"],
        default_view="board",
        acknowledged_public_exposure=True,
    )
    assert c_req.name == "Demo Share"
    assert c_req.description is None
    assert c_req.shared_views == ["board", "list"]

    # Update schema validation: whitespace name, blank/non-blank description, dedupe views
    with pytest.raises(ValidationError):
        PublicShareUpdateRequest(name="   ")

    u_req = PublicShareUpdateRequest(
        name="  Renamed  ",
        description="  note  ",
        shared_views=["list", "list", "cycles"],
    )
    assert u_req.name == "Renamed"
    assert u_req.description == "note"
    assert u_req.shared_views == ["list", "cycles"]
    assert PublicShareUpdateRequest(description="   ").description is None

    # History sanitizer direct branch coverage
    now = datetime.now(UTC)
    s1, s2 = str(uuid.uuid4()), str(uuid.uuid4())
    p1, p2 = str(uuid.uuid4()), str(uuid.uuid4())
    l1, l2 = str(uuid.uuid4()), str(uuid.uuid4())
    c1 = str(uuid.uuid4())
    u1 = str(uuid.uuid4())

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

    pol_all = PublicShareMetadataPolicy(show_assignees=True)
    pol_no_ass = PublicShareMetadataPolicy(show_assignees=False)
    common: dict[str, object] = {
        "issue_key": "TST-1",
        "state_names": {s1: "Todo", s2: "Done"},
        "priority_names": {p1: "Low", p2: "High"},
        "label_names": {l1: "bug", l2: "ui"},
        "cycle_names": {c1: "Sprint 1"},
        "principal_names": {u1: "Alice"},
    }

    assert _sanitize_history_record(
        _rec("PRIORITY_CHANGED", {"from_priority_id": p1, "to_priority_id": p2}),
        policy=pol_all,
        cycles_enabled=True,
        **common,  # type: ignore[arg-type]
    ) == ("PRIORITY_CHANGED", {"from_priority": "Low", "to_priority": "High"})

    assert _sanitize_history_record(
        _rec("ISSUE_FIELD_CHANGED", {"field": "state_id", "old": s1, "new": s2}),
        policy=pol_all,
        cycles_enabled=True,
        **common,  # type: ignore[arg-type]
    ) == ("STATE_CHANGED", {"from_state": "Todo", "to_state": "Done"})

    assert (
        _sanitize_history_record(
            _rec("ISSUE_FIELD_CHANGED", {"field": "internal_secret", "old": "a", "new": "b"}),
            policy=pol_all,
            cycles_enabled=True,
            **common,  # type: ignore[arg-type]
        )
        is None
    )

    assert _sanitize_history_record(
        _rec("LABEL_ADDED", {"label_id": l1}),
        policy=pol_all,
        cycles_enabled=True,
        **common,  # type: ignore[arg-type]
    ) == ("LABEL_ADDED", {"added": ["bug"]})

    assert _sanitize_history_record(
        _rec("LABEL_REMOVED", {"label_id": l2}),
        policy=pol_all,
        cycles_enabled=True,
        **common,  # type: ignore[arg-type]
    ) == ("LABEL_REMOVED", {"removed": ["ui"]})

    assert _sanitize_history_record(
        _rec("ISSUE_LABELS_CHANGED", {"added": [], "removed": [l2]}),
        policy=pol_all,
        cycles_enabled=True,
        **common,  # type: ignore[arg-type]
    ) == ("LABEL_REMOVED", {"removed": ["ui"]})

    assert _sanitize_history_record(
        _rec("ISSUE_LABELS_CHANGED", {"added": [l1], "removed": [l2]}),
        policy=pol_all,
        cycles_enabled=True,
        **common,  # type: ignore[arg-type]
    ) == ("LABEL_ADDED", {"added": ["bug"], "removed": ["ui"]})

    assert (
        _sanitize_history_record(
            _rec("ISSUE_CYCLE_CHANGED", {"to_cycle_id": c1}),
            policy=pol_all,
            cycles_enabled=False,
            **common,  # type: ignore[arg-type]
        )
        is None
    )

    assert (
        _sanitize_history_record(
            _rec("ASSIGNEE_REMOVED", {"free_text_assignee": "Contractor"}),
            policy=pol_no_ass,
            cycles_enabled=True,
            **common,  # type: ignore[arg-type]
        )
        is None
    )

    assert _sanitize_history_record(
        _rec("ASSIGNEE_REMOVED", {"free_text_assignee": "Contractor"}),
        policy=pol_all,
        cycles_enabled=True,
        **common,  # type: ignore[arg-type]
    ) == ("ASSIGNEE_REMOVED", {"assignee_display_name": "Contractor"})

    assert (
        _sanitize_history_record(
            _rec("GATE_APPROVED", {"verdict": "approve"}),
            policy=pol_all,
            cycles_enabled=True,
            **common,  # type: ignore[arg-type]
        )
        is None
    )


def test_router_helpers_kek_provider_and_session_factory(monkeypatch: pytest.MonkeyPatch) -> None:
    """Cover _get_kek_provider and _get_session_factory helper paths in public_shares router."""
    from types import SimpleNamespace  # noqa: PLC0415

    from kanban.api.problems import ProblemException  # noqa: PLC0415
    from kanban.api.v1.public_shares import _get_kek_provider, _get_session_factory  # noqa: PLC0415

    # 1. Missing session_factory raises RuntimeError
    req_empty = SimpleNamespace(app=SimpleNamespace(state=SimpleNamespace()))
    with pytest.raises(RuntimeError, match="session_factory"):
        _get_session_factory(req_empty)  # type: ignore[arg-type]

    # 2. _get_kek_provider resolves from app.state.key_material
    km = SimpleNamespace(master_kek_kid="km-kid", master_kek=b"m" * 32)
    req_km = SimpleNamespace(app=SimpleNamespace(state=SimpleNamespace(key_material=km)))
    provider = _get_kek_provider(req_km)  # type: ignore[arg-type]
    assert provider.current_kid() == "km-kid"
    assert provider.get("km-kid") == b"m" * 32

    # 3. _get_kek_provider raises 500 KEY_MATERIAL_UNAVAILABLE outside pytest when load fails
    monkeypatch.delenv("PYTEST_CURRENT_TEST", raising=False)
    monkeypatch.setattr(
        "kanban.security.keys.load_key_material",
        lambda *_a, **_kw: (_ for _ in ()).throw(RuntimeError("no keys")),
    )
    req_no_keys = SimpleNamespace(app=SimpleNamespace(state=SimpleNamespace()))
    with pytest.raises(ProblemException) as exc_info:
        _get_kek_provider(req_no_keys)  # type: ignore[arg-type]
    assert exc_info.value.status == 500
    assert exc_info.value.code == "KEY_MATERIAL_UNAVAILABLE"

    # 4. _get_kek_provider loads via load_key_material when available (returns resolved provider)
    monkeypatch.setattr(
        "kanban.security.keys.load_key_material",
        lambda *_a, **_kw: SimpleNamespace(master_kek_kid="loaded-kid", master_kek=b"k" * 32),
    )
    req_load = SimpleNamespace(app=SimpleNamespace(state=SimpleNamespace()))
    loaded = _get_kek_provider(req_load)  # type: ignore[arg-type]
    assert loaded.current_kid() == "loaded-kid"


def test_blob_response_media_type_allowlist_and_raster_branches() -> None:
    """Cover all safe raster, svg, pdf, and octet-stream _build_blob_response branches."""
    from kanban.api.v1.public_shares import _build_blob_response  # noqa: PLC0415

    headers = {"X-Content-Type-Options": "nosniff"}
    for expected in (
        "image/png",
        "image/jpeg",
        "image/webp",
        "image/avif",
        "image/gif",
        "image/svg+xml",
        "application/pdf",
        "application/octet-stream",
    ):
        resp = _build_blob_response(b"data", expected, headers)
        assert resp.media_type == expected
        assert resp.body == b"data"
    # Unknown or dangerous content types fall back to application/octet-stream
    assert _build_blob_response(b"x", "text/html", headers).media_type == "application/octet-stream"
    assert _build_blob_response(b"x", None, headers).media_type == "application/octet-stream"
