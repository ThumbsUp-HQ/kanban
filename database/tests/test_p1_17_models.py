"""Unit tests for SQLAlchemy 2.0 ORM models and schema parity (KANBA-55 / KB-P1-17)."""

import hashlib
import importlib.metadata
import sys
import uuid
from typing import TYPE_CHECKING, cast

import pytest
from sqlalchemy import CheckConstraint, ColumnDefault, DefaultClause, select, text
from sqlalchemy.engine.default import DefaultDialect
from sqlalchemy.exc import IntegrityError
from sqlalchemy.ext.asyncio import AsyncSession

from database.models import (
    ActivityRecordKey,
    Base,
    CustomFieldDefinition,
    DefaultWorkflowHook,
    Doc,
    EffectiveResourceAccess,
    Issue,
    IssueCustomFieldValue,
    IssueLease,
    IssueWorkpad,
    LinkKind,
    LtreeType,
    ObjectKind,
    ObjectLink,
    ObjectRecord,
    Page,
    PageVersion,
    Project,
    ProjectPriority,
    Sticky,
    User,
    View,
    ViewLayout,
    WorkflowState,
    WorkflowTransitionHook,
    Workspace,
)

if TYPE_CHECKING:
    from sqlalchemy.engine.interfaces import Dialect


@pytest.mark.asyncio
async def test_orm_schema_parity(db_session: AsyncSession) -> None:
    """Compare Base.metadata.tables against pg_tables for column parity (Test Case 1)."""
    result = await db_session.execute(
        text(
            "SELECT tablename FROM pg_tables "
            "WHERE schemaname = 'public' "
            "  AND tablename != 'alembic_version' "
            "  AND tablename NOT LIKE 'activity_records_y%' "
            "ORDER BY tablename;"
        )
    )
    pg_tables = {row[0] for row in result.all()}
    orm_tables = set(Base.metadata.tables.keys())

    # Exact table set equality across all public tables
    assert orm_tables == pg_tables
    assert len(orm_tables) >= 50

    # Column-level and primary key parity across every table
    cols_res = await db_session.execute(
        text(
            "SELECT table_name, column_name, is_nullable "
            "FROM information_schema.columns "
            "WHERE table_schema = 'public' "
            "  AND table_name != 'alembic_version' "
            "  AND table_name NOT LIKE 'activity_records_y%' "
            "ORDER BY table_name, ordinal_position;"
        )
    )
    pg_columns: dict[str, dict[str, bool]] = {}
    for r in cols_res.all():
        pg_columns.setdefault(r[0], {})[r[1]] = r[2] == "YES"

    pk_res = await db_session.execute(
        text(
            "SELECT tc.table_name, kcu.column_name "
            "FROM information_schema.table_constraints tc "
            "JOIN information_schema.key_column_usage kcu "
            "  ON tc.constraint_name = kcu.constraint_name "
            "  AND tc.table_schema = kcu.table_schema "
            "WHERE tc.constraint_type = 'PRIMARY KEY' "
            "  AND tc.table_schema = 'public' "
            "ORDER BY tc.table_name, kcu.ordinal_position;"
        )
    )
    pg_pks: dict[str, set[str]] = {}
    for r in pk_res.all():
        pg_pks.setdefault(r[0], set()).add(r[1])

    for table_name, table_obj in Base.metadata.tables.items():
        assert table_name in pg_columns, f"Table {table_name} missing from database columns catalog"
        db_cols = pg_columns[table_name]
        orm_cols = {col.name: bool(col.nullable) for col in table_obj.columns}

        assert set(orm_cols.keys()) == set(db_cols.keys()), (
            f"Column drift on table '{table_name}': "
            f"ORM={set(orm_cols.keys()) ^ set(db_cols.keys())}"
        )

        for col_name, orm_nullable in orm_cols.items():
            db_nullable = db_cols[col_name]
            assert orm_nullable == db_nullable, (
                f"Nullability mismatch on {table_name}.{col_name}: "
                f"ORM nullable={orm_nullable} vs DB nullable={db_nullable}"
            )

        orm_pks = {col.name for col in table_obj.primary_key.columns}
        db_pk_cols = pg_pks.get(table_name, set())
        assert orm_pks == db_pk_cols, (
            f"Primary key mismatch on '{table_name}': ORM PK={orm_pks} vs DB PK={db_pk_cols}"
        )


async def _setup_test_project_spine(
    db_session: AsyncSession,
) -> tuple[uuid.UUID, uuid.UUID, uuid.UUID, WorkflowState, ProjectPriority]:
    """Provision workspace, user, and project, returning identifiers and default states."""
    ws_id = uuid.uuid4()
    ws = Workspace(id=ws_id, slug=f"ws-{ws_id.hex[:10]}", name="Parity Workspace")
    db_session.add(ws)
    await db_session.flush()

    u_id = uuid.uuid4()
    u_obj = ObjectRecord(
        id=u_id,
        object_type=ObjectKind.USER,
        workspace_id=ws_id,
        canonical_key=f"usr-{u_id.hex}",
        display_title="Test Engineer",
        created_by_id=u_id,
    )
    db_session.add(u_obj)
    await db_session.flush()

    user = User(
        id=u_id,
        object_type=ObjectKind.USER,
        principal_type="USER",
        workspace_id=ws_id,
        email="eng@example.com",
    )
    await db_session.execute(
        text(
            "INSERT INTO principals (id, principal_type, workspace_id, display_name) "
            "VALUES (:id, 'USER', :ws_id, 'Test Engineer')"
        ),
        {"id": u_id, "ws_id": ws_id},
    )
    db_session.add(user)
    await db_session.flush()

    p_id = uuid.uuid4()
    p_obj = ObjectRecord(
        id=p_id,
        object_type=ObjectKind.PROJECT,
        workspace_id=ws_id,
        canonical_key="CORE",
        display_title="Core Project",
        created_by_id=u_id,
    )
    db_session.add(p_obj)
    await db_session.flush()

    project = Project(
        id=p_id,
        object_type=ObjectKind.PROJECT,
        workspace_id=ws_id,
        identifier="CORE",
        name="Core Project",
    )
    db_session.add(project)
    await db_session.flush()
    await db_session.refresh(project)
    assert project.is_benchmark_fixture is False

    fx_id = uuid.uuid4()
    fx_obj = ObjectRecord(
        id=fx_id,
        object_type=ObjectKind.PROJECT,
        workspace_id=ws_id,
        canonical_key="FX",
        display_title="Fixture Project",
        created_by_id=u_id,
    )
    db_session.add(fx_obj)
    await db_session.flush()
    fx_project = Project(
        id=fx_id,
        object_type=ObjectKind.PROJECT,
        workspace_id=ws_id,
        identifier="FX",
        name="Fixture Project",
        is_benchmark_fixture=True,
    )
    db_session.add(fx_project)
    await db_session.flush()
    fetched_fx = await db_session.get(Project, fx_id)
    assert fetched_fx is not None
    assert fetched_fx.is_benchmark_fixture is True

    state_res = await db_session.execute(
        select(WorkflowState).where(
            WorkflowState.project_id == p_id, WorkflowState.is_default.is_(True)
        )
    )
    state = state_res.scalar_one()

    priority_res = await db_session.execute(
        select(ProjectPriority).where(
            ProjectPriority.project_id == p_id, ProjectPriority.slug == "medium"
        )
    )
    priority = priority_res.scalar_one()

    return ws_id, u_id, p_id, state, priority


@pytest.mark.asyncio
async def test_orm_round_trip_issues_and_knowledge(db_session: AsyncSession) -> None:  # noqa: PLR0915
    """Verify round-trip ORM INSERT + SELECT on Issue, Doc, and Page with Computed SHA-256."""
    ws_id, u_id, p_id, state, priority = await _setup_test_project_spine(db_session)

    # 1. Issue with computed description_sha256 and search_tsv
    seq_id = await db_session.scalar(text("SELECT allocate_issue_sequence(:p_id)"), {"p_id": p_id})
    desc_text = "## High priority defect\nRequires immediate investigation."
    expected_desc_hash = hashlib.sha256(desc_text.encode("utf-8")).digest()
    iss_id = uuid.uuid4()
    iss_obj = ObjectRecord(
        id=iss_id,
        object_type=ObjectKind.ISSUE,
        workspace_id=ws_id,
        project_id=p_id,
        canonical_key=f"CORE-{seq_id}",
        display_title="Defect 1",
        created_by_id=u_id,
    )
    db_session.add(iss_obj)
    await db_session.flush()

    issue = Issue(
        id=iss_id,
        object_type=ObjectKind.ISSUE,
        workspace_id=ws_id,
        project_id=p_id,
        sequence_id=seq_id,
        summary="Defect 1",
        description_markdown=desc_text,
        state_id=state.id,
        priority_id=priority.id,
        created_by_id=u_id,
        original_created_by_id=u_id,
        ancestry_path=str(seq_id),
        board_rank="0|hzzzzz:",
    )
    db_session.add(issue)
    await db_session.flush()

    fetched_issue = await db_session.get(Issue, iss_id)
    assert fetched_issue is not None
    assert fetched_issue.description_sha256 == expected_desc_hash
    assert fetched_issue.search_tsv is not None
    assert fetched_issue.fencing_token == 0
    assert fetched_issue.row_version == 1
    assert fetched_issue.provenance_tier == "trusted_member"
    assert fetched_issue.is_untrusted_content is False

    # 1b. IssueLease round-trip
    from datetime import UTC, datetime, timedelta  # noqa: PLC0415

    now_utc = datetime.now(UTC)
    lease = IssueLease(
        workspace_id=ws_id,
        issue_id=iss_id,
        principal_id=u_id,
        fencing_token=1,
        expires_at=now_utc + timedelta(seconds=900),
    )
    db_session.add(lease)
    await db_session.flush()

    fetched_lease = await db_session.get(IssueLease, lease.id)
    assert fetched_lease is not None
    assert fetched_lease.fencing_token == 1
    assert fetched_lease.issue_id == iss_id
    assert fetched_lease.principal_id == u_id

    # 2. Doc and Page with computed body_sha256
    doc_text = "# Spec Document\nDetailed specification."
    expected_doc_hash = hashlib.sha256(doc_text.encode("utf-8")).digest()
    doc_id = uuid.uuid4()
    doc_obj = ObjectRecord(
        id=doc_id,
        object_type=ObjectKind.DOC,
        workspace_id=ws_id,
        project_id=p_id,
        canonical_key=f"doc-{doc_id.hex[:6]}",
        display_title="Spec Document",
        created_by_id=u_id,
    )
    db_session.add(doc_obj)
    await db_session.flush()

    doc = Doc(
        id=doc_id,
        object_type=ObjectKind.DOC,
        workspace_id=ws_id,
        project_id=p_id,
        title="Spec Document",
        body_markdown=doc_text,
        hierarchy_path="spec",
    )
    db_session.add(doc)
    await db_session.flush()

    fetched_doc = await db_session.get(Doc, doc_id)
    assert fetched_doc is not None
    assert fetched_doc.body_sha256 == expected_doc_hash

    # 3. Page and PageVersion
    page_text = "Page content."
    expected_page_hash = hashlib.sha256(page_text.encode("utf-8")).digest()
    page_id = uuid.uuid4()
    page_obj = ObjectRecord(
        id=page_id,
        object_type=ObjectKind.PAGE,
        workspace_id=ws_id,
        project_id=p_id,
        canonical_key=f"page-{page_id.hex[:6]}",
        display_title="Architecture Page",
        created_by_id=u_id,
    )
    db_session.add(page_obj)
    await db_session.flush()

    page = Page(
        id=page_id,
        object_type=ObjectKind.PAGE,
        workspace_id=ws_id,
        doc_id=doc_id,
        title="Architecture Page",
        body_markdown=page_text,
        hierarchy_path="spec.arch",
    )
    db_session.add(page)
    await db_session.flush()

    pv = PageVersion(
        page_id=page_id,
        version_seq=1,
        workspace_id=ws_id,
        title="Architecture Page v1",
        body_markdown=page_text,
        created_by_id=u_id,
    )
    db_session.add(pv)
    await db_session.flush()

    fetched_page = await db_session.get(Page, page_id)
    assert fetched_page is not None
    assert fetched_page.body_sha256 == expected_page_hash

    fetched_pv = await db_session.get(PageVersion, (page_id, 1))
    assert fetched_pv is not None
    assert fetched_pv.body_sha256 == expected_page_hash


@pytest.mark.asyncio
async def test_orm_round_trip_stickies_views_and_links(db_session: AsyncSession) -> None:
    """Verify round-trip ORM INSERT + SELECT on Sticky, View, ObjectLink, and ERA."""
    ws_id, u_id, p_id, _state, _priority = await _setup_test_project_spine(db_session)

    # 1. Sticky note
    sticky_text = "Quick note on architecture."
    expected_sticky_hash = hashlib.sha256(sticky_text.encode("utf-8")).digest()
    stk_id = uuid.uuid4()
    stk_obj = ObjectRecord(
        id=stk_id,
        object_type=ObjectKind.STICKY,
        workspace_id=ws_id,
        project_id=p_id,
        canonical_key=f"stk-{stk_id.hex[:6]}",
        display_title="Sticky Note",
        created_by_id=u_id,
    )
    db_session.add(stk_obj)
    await db_session.flush()

    sticky = Sticky(
        id=stk_id,
        object_type=ObjectKind.STICKY,
        workspace_id=ws_id,
        project_id=p_id,
        body_markdown=sticky_text,
        color_token="sky",  # noqa: S106
    )
    db_session.add(sticky)
    await db_session.flush()

    fetched_sticky = await db_session.get(Sticky, stk_id)
    assert fetched_sticky is not None
    assert fetched_sticky.body_sha256 == expected_sticky_hash

    # 2. View
    view_text = "Board summary."
    expected_view_hash = hashlib.sha256(view_text.encode("utf-8")).digest()
    view_id = uuid.uuid4()
    view_obj = ObjectRecord(
        id=view_id,
        object_type=ObjectKind.VIEW,
        workspace_id=ws_id,
        project_id=p_id,
        canonical_key=f"view-{view_id.hex[:6]}",
        display_title="Main Board View",
        created_by_id=u_id,
    )
    db_session.add(view_obj)
    await db_session.flush()

    view = View(
        id=view_id,
        object_type=ObjectKind.VIEW,
        workspace_id=ws_id,
        project_id=p_id,
        owner_principal_id=u_id,
        name="Main Board View",
        summary_markdown=view_text,
        layout=ViewLayout.BOARD,
    )
    db_session.add(view)
    await db_session.flush()

    fetched_view = await db_session.get(View, view_id)
    assert fetched_view is not None
    assert fetched_view.summary_sha256 == expected_view_hash

    # 3. ObjectLink and EffectiveResourceAccess
    link_id = uuid.uuid4()
    link = ObjectLink(
        id=link_id,
        workspace_id=ws_id,
        source_id=stk_id,
        source_type=ObjectKind.STICKY,
        target_id=view_id,
        target_type=ObjectKind.VIEW,
        link_type=LinkKind.RELATES_TO,
        source_key_snapshot=f"stk-{stk_id.hex[:6]}",
        target_key_snapshot=f"view-{view_id.hex[:6]}",
        created_by_id=u_id,
    )
    db_session.add(link)
    await db_session.flush()

    fetched_link = await db_session.get(ObjectLink, link_id)
    assert fetched_link is not None
    assert fetched_link.link_state == "ACTIVE"

    era = EffectiveResourceAccess(
        object_id=stk_id,
        principal_id=u_id,
        workspace_id=ws_id,
        allow_mask=7,
        deny_mask=2,
    )
    db_session.add(era)
    await db_session.flush()

    fetched_era = await db_session.get(EffectiveResourceAccess, (stk_id, u_id))
    assert fetched_era is not None
    assert fetched_era.effective_mask == (7 & ~2)

    # 4. ActivityRecordKey model persistence
    act_id = uuid.uuid4()
    act_key = ActivityRecordKey(
        workspace_id=ws_id,
        activity_id=act_id,
        object_id=stk_id,
        actor_id=u_id,
        wrapped_dek=b"wrapped_dek_bytes_12345",
        dek_nonce=b"nonce_123456",
        dek_kid="kek-v1",
    )
    db_session.add(act_key)
    await db_session.flush()

    fetched_act_key = await db_session.get(ActivityRecordKey, (ws_id, act_id))
    assert fetched_act_key is not None
    assert fetched_act_key.dek_kid == "kek-v1"
    assert fetched_act_key.wrapped_dek == b"wrapped_dek_bytes_12345"
    assert fetched_act_key.shredded_at is None


def test_ltree_type_validation() -> None:
    """Verify LtreeType custom type validator rejects malformed paths and permits valid ltree."""
    ltree = LtreeType()
    assert ltree.get_col_spec() == "LTREE"

    dialect = cast("Dialect", DefaultDialect())
    proc = ltree.bind_processor(dialect)
    assert proc is not None
    assert proc(None) is None
    assert proc("root") == "root"
    assert proc("root.sub_1") == "root.sub_1"
    assert proc("a_1.b_2.c_3") == "a_1.b_2.c_3"

    res_proc = ltree.result_processor(dialect, None)
    assert res_proc is not None
    assert res_proc(None) is None
    assert res_proc("root.sub") == "root.sub"

    # Bad hyphen path must raise ValueError
    with pytest.raises(ValueError, match="Invalid ltree path: 'bad-hyphen-label'"):
        proc("bad-hyphen-label")

    with pytest.raises(ValueError, match="Invalid ltree path"):
        proc("bad..path")

    with pytest.raises(ValueError, match="Invalid ltree path"):
        proc("bad path with spaces")


def test_supply_chain_checks() -> None:
    """Verify banned packages (sqlmodel, sqlalchemy-utils) are completely absent."""
    assert "sqlmodel" not in sys.modules
    assert "sqlalchemy_utils" not in sys.modules

    installed = {dist.metadata["Name"].lower() for dist in importlib.metadata.distributions()}
    assert "sqlmodel" not in installed
    assert "sqlalchemy-utils" not in installed


@pytest.mark.asyncio
async def test_commit_attestation_and_repo_truststore_roundtrip(db_session: AsyncSession) -> None:
    """Verify round-trip ORM persistence for ProjectRepoBinding truststore and CommitAttestation."""
    from database.models import CommitAttestation, ProjectRepoBinding  # noqa: PLC0415

    ws_id, u_id, p_id, _state, _priority = await _setup_test_project_spine(db_session)

    dev_key = "dev@example.com ssh-ed25519 AAAAC3NzaC1lZDI1NTE5AAAAI..."
    binding = ProjectRepoBinding(
        workspace_id=ws_id,
        project_id=p_id,
        slug="attest-repo",
        remote_url="https://github.com/example/attest-repo.git",
        default_ref="main",
        access_mode="bare_git_tools",
        ssh_allowed_signers=dev_key,
        gpg_trusted_armored_keys="-----BEGIN PGP PUBLIC KEY BLOCK-----\n...",
        sigstore_trusted_identities_json=[
            {
                "issuer": "https://token.actions.githubusercontent.com",
                "subject": "https://github.com/example/attest-repo/.github/workflows/ci.yml@refs/heads/main",
            }
        ],
        created_by=u_id,
    )
    db_session.add(binding)
    await db_session.flush()

    attestation = CommitAttestation(
        workspace_id=ws_id,
        repo_binding_id=binding.id,
        commit_sha="a" * 40,
        sig_scheme="ssh",
        signer_identity="dev@example.com",
        key_fingerprint="SHA256:fingerprint1234567890",
        verified=True,
    )
    db_session.add(attestation)
    await db_session.flush()

    fetched_binding = await db_session.get(ProjectRepoBinding, binding.id)
    assert fetched_binding is not None
    assert fetched_binding.ssh_allowed_signers == dev_key
    assert len(fetched_binding.sigstore_trusted_identities_json) == 1

    fetched_attestation = await db_session.get(CommitAttestation, attestation.id)
    assert fetched_attestation is not None
    assert fetched_attestation.commit_sha == "a" * 40
    assert fetched_attestation.sig_scheme == "ssh"
    assert fetched_attestation.signer_identity == "dev@example.com"
    assert fetched_attestation.verified is True


@pytest.mark.asyncio
async def test_issue_workpad_model_roundtrip(db_session: AsyncSession) -> None:
    """Verify IssueWorkpad ORM insertion and generated SHA-256 computation."""
    ws_id, u_id, proj_id, state, priority = await _setup_test_project_spine(db_session)

    seq_id = await db_session.scalar(
        text("SELECT allocate_issue_sequence(:p_id)"), {"p_id": proj_id}
    )
    iss_id = uuid.uuid4()
    iss_obj = ObjectRecord(
        id=iss_id,
        object_type=ObjectKind.ISSUE,
        workspace_id=ws_id,
        project_id=proj_id,
        canonical_key=f"CORE-{seq_id}",
        display_title="Workpad Issue",
        created_by_id=u_id,
    )
    db_session.add(iss_obj)
    await db_session.flush()

    issue = Issue(
        id=iss_id,
        object_type=ObjectKind.ISSUE,
        workspace_id=ws_id,
        project_id=proj_id,
        sequence_id=seq_id,
        summary="Workpad Issue",
        description_markdown="Initial issue",
        state_id=state.id,
        priority_id=priority.id,
        created_by_id=u_id,
        original_created_by_id=u_id,
        ancestry_path=str(seq_id),
        board_rank="0|hzzzzz:",
    )
    db_session.add(issue)
    await db_session.flush()

    workpad = IssueWorkpad(
        workspace_id=ws_id,
        project_id=proj_id,
        issue_id=issue.id,
        principal_id=u_id,
        body_markdown="# Workpad Notes\nLine 1",
    )
    db_session.add(workpad)
    await db_session.flush()

    res = await db_session.execute(select(IssueWorkpad).where(IssueWorkpad.id == workpad.id))
    loaded = res.scalar_one()
    assert loaded.body_markdown == "# Workpad Notes\nLine 1"
    assert loaded.revision == 1
    assert loaded.body_sha256 is not None


@pytest.mark.asyncio
async def test_issue_custom_field_value_model_roundtrip(db_session: AsyncSession) -> None:
    """Verify editable CustomFieldDefinition and IssueCustomFieldValue ORM round-trip (KAN-577)."""
    ws_id, u_id, proj_id, state, priority = await _setup_test_project_spine(db_session)

    seq_id = await db_session.scalar(
        text("SELECT allocate_issue_sequence(:p_id)"), {"p_id": proj_id}
    )
    iss_id = uuid.uuid4()
    iss_obj = ObjectRecord(
        id=iss_id,
        object_type=ObjectKind.ISSUE,
        workspace_id=ws_id,
        project_id=proj_id,
        canonical_key=f"CORE-{seq_id}",
        display_title="Editable CF Issue",
        created_by_id=u_id,
    )
    db_session.add(iss_obj)
    await db_session.flush()

    issue = Issue(
        id=iss_id,
        object_type=ObjectKind.ISSUE,
        workspace_id=ws_id,
        project_id=proj_id,
        sequence_id=seq_id,
        summary="Editable CF Issue",
        description_markdown="Testing IssueCustomFieldValue ORM",
        state_id=state.id,
        priority_id=priority.id,
        created_by_id=u_id,
        original_created_by_id=u_id,
        ancestry_path=str(seq_id),
        board_rank="0|hzzzzz:",
    )
    db_session.add(issue)
    await db_session.flush()

    editable_def = CustomFieldDefinition(
        workspace_id=ws_id,
        project_id=proj_id,
        slug="website-url",
        name="Website URL",
        field_kind="editable",
        tier=None,
        output_format="url",
        output_format_metadata={"allowed_schemes": ["https"]},
        script_source=None,
        manifest_sha256=hashlib.sha256(b"editable:website-url").digest(),
        is_required=True,
        show_in_create_modal=True,
        sort_order=10,
        created_by_id=u_id,
    )
    db_session.add(editable_def)
    await db_session.flush()

    cf_val = IssueCustomFieldValue(
        workspace_id=ws_id,
        project_id=proj_id,
        issue_id=iss_id,
        field_id=editable_def.id,
        value_json="https://docs.thumbsup.dev/runbooks/auth",
        updated_by_id=u_id,
    )
    db_session.add(cf_val)
    await db_session.flush()

    loaded_val = await db_session.get(IssueCustomFieldValue, cf_val.id)
    assert loaded_val is not None
    assert loaded_val.value_json == "https://docs.thumbsup.dev/runbooks/auth"
    assert loaded_val.field_id == editable_def.id
    assert loaded_val.issue_id == iss_id


@pytest.mark.asyncio
async def test_workflow_state_custom_emoji_roundtrip(db_session: AsyncSession) -> None:
    """Verify WorkflowState.emoji nullable ORM column round-trip and reset (KAN-582)."""
    ws_id, _u_id, proj_id, _state, _priority = await _setup_test_project_spine(db_session)

    custom_state = WorkflowState(
        workspace_id=ws_id,
        project_id=proj_id,
        name="Crazy_Ideas",
        state_group="backlog",
        emoji="💡",
        color_hex="#f59e0b",
        sort_order=5,
        is_default=False,
    )
    db_session.add(custom_state)
    await db_session.flush()

    loaded_state = await db_session.get(WorkflowState, custom_state.id)
    assert loaded_state is not None
    assert loaded_state.emoji == "💡"
    assert loaded_state.name == "Crazy_Ideas"

    loaded_state.emoji = None
    await db_session.flush()
    reloaded = await db_session.get(WorkflowState, custom_state.id)
    assert reloaded is not None
    assert reloaded.emoji is None


def test_rework_breaker_bounds_model_constraints() -> None:
    """Verify rework breaker columns, defaults, and CHECK constraints on ORM models (KAN-983)."""
    proj_table = Base.metadata.tables[Project.__tablename__]
    proj_col = proj_table.c["default_max_rework_attempts"]
    assert proj_col.nullable is False
    assert isinstance(proj_col.default, ColumnDefault)
    assert proj_col.default.arg == 3
    assert isinstance(proj_col.server_default, DefaultClause)
    assert str(proj_col.server_default.arg) == "3"
    proj_checks = {
        c.name: str(c.sqltext) for c in proj_table.constraints if isinstance(c, CheckConstraint)
    }
    assert "chk_projects_default_max_rework_attempts" in proj_checks
    assert "BETWEEN 0 AND 20" in proj_checks["chk_projects_default_max_rework_attempts"]

    hook_table = Base.metadata.tables[WorkflowTransitionHook.__tablename__]
    hook_col = hook_table.c["max_rework_attempts"]
    assert hook_col.nullable is True
    hook_checks = {
        c.name: str(c.sqltext) for c in hook_table.constraints if isinstance(c, CheckConstraint)
    }
    assert "ck_workflow_transition_hooks_max_rework" in hook_checks
    assert "IS NULL OR" in hook_checks["ck_workflow_transition_hooks_max_rework"]
    assert "BETWEEN 0 AND 20" in hook_checks["ck_workflow_transition_hooks_max_rework"]

    tmpl_table = Base.metadata.tables[DefaultWorkflowHook.__tablename__]
    tmpl_col = tmpl_table.c["max_rework_attempts"]
    assert tmpl_col.nullable is False
    assert isinstance(tmpl_col.default, ColumnDefault)
    assert tmpl_col.default.arg == 3
    assert isinstance(tmpl_col.server_default, DefaultClause)
    assert str(tmpl_col.server_default.arg) == "3"
    tmpl_checks = {
        c.name: str(c.sqltext) for c in tmpl_table.constraints if isinstance(c, CheckConstraint)
    }
    assert "chk_default_workflow_hooks_max_rework" in tmpl_checks
    assert "BETWEEN 0 AND 20" in tmpl_checks["chk_default_workflow_hooks_max_rework"]


@pytest.mark.asyncio
async def test_rework_breaker_bounds_roundtrip_and_constraints(db_session: AsyncSession) -> None:
    """Verify DB round-trip and 0..20 CHECK enforcement for rework breaker bounds (KAN-983)."""
    ws_id, _u_id, proj_id, state, _priority = await _setup_test_project_spine(db_session)

    project = await db_session.get(Project, proj_id)
    assert project is not None
    assert project.default_max_rework_attempts == 3

    for valid in (0, 20):
        project.default_max_rework_attempts = valid
        await db_session.flush()
        await db_session.refresh(project)
        assert project.default_max_rework_attempts == valid

    for invalid in (-1, 21):
        async with db_session.begin_nested():
            project.default_max_rework_attempts = invalid
            with pytest.raises(IntegrityError):
                await db_session.flush()
        await db_session.refresh(project)

    hook = WorkflowTransitionHook(
        workspace_id=ws_id,
        project_id=proj_id,
        name="kan983-bounds-check",
        to_state_id=state.id,
        hook_kind="ci_check_run",
        sort_rank="00100",
        manifest_sha256=hashlib.sha256(b"kan983-bounds-check").digest(),
        max_rework_attempts=None,
    )
    db_session.add(hook)
    await db_session.flush()
    assert hook.max_rework_attempts is None

    for valid_hook in (0, 20):
        hook.max_rework_attempts = valid_hook
        await db_session.flush()
        await db_session.refresh(hook)
        assert hook.max_rework_attempts == valid_hook

    for invalid_hook in (-1, 21):
        async with db_session.begin_nested():
            hook.max_rework_attempts = invalid_hook
            with pytest.raises(IntegrityError):
                await db_session.flush()
        await db_session.refresh(hook)

    tmpl = DefaultWorkflowHook(
        scope_kind="workspace",
        workspace_id=ws_id,
        name="kan983-tmpl-bounds-check",
        to_state_name="Done",
        hook_kind="builtin",
    )
    db_session.add(tmpl)
    await db_session.flush()
    assert tmpl.max_rework_attempts == 3

    for valid_tmpl in (0, 20):
        tmpl.max_rework_attempts = valid_tmpl
        await db_session.flush()
        await db_session.refresh(tmpl)
        assert tmpl.max_rework_attempts == valid_tmpl

    for invalid_tmpl in (-1, 21):
        async with db_session.begin_nested():
            tmpl.max_rework_attempts = invalid_tmpl
            with pytest.raises(IntegrityError):
                await db_session.flush()
        await db_session.refresh(tmpl)
