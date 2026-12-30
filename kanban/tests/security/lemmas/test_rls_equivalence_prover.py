# Copyright 2026 Kanban Platform Contributors
# Apache-2.0 License. See LICENSE for details.
"""Unit, negative SAVEPOINT trap, and Hypothesis FORCE RLS equivalence tests (KAN-855)."""

from __future__ import annotations

import json
import uuid
from dataclasses import replace
from typing import TYPE_CHECKING

import pytest
from hypothesis import HealthCheck, example, given, settings
from hypothesis import strategies as st
from sqlalchemy import text
from sqlalchemy.exc import DBAPIError

from database.rls.catalog_inspector import (
    EXEMPT_RLS_TABLES,
    EXPECTED_RLS_GUCS,
    RlsCatalogSnapshot,
    RlsExposedViewSnapshot,
    RlsPolicyEntry,
    RlsRoleSnapshot,
    RlsTableSnapshot,
    SecurityDefinerFuncSnapshot,
    inspect_rls_catalog,
    is_pinned_safe_search_path,
)
from database.rls.context import RLSContext, bind_rls_context
from kanban.api.deps import PrincipalContext
from kanban.security.lemmas.primitives import (
    SCOPE_CAPABILITY_MAP,
    Capability,
    CredentialBoundary,
)
from kanban.security.lemmas.rls_prover import (
    PGRLS_REPORT_SCHEMA_VERSION,
    RlsEquivalenceProbeResult,
    RlsEquivalenceReport,
    RlsVerdict,
    evaluate_catalog_snapshot,
    verify_rls_catalog_equivalence,
)
from kanban.security.permissions import evaluate_capabilities

if TYPE_CHECKING:
    from sqlalchemy.ext.asyncio import AsyncSession


def test_is_pinned_safe_search_path_variants() -> None:
    """Verify safe search_path validator accepts pg_catalog-first safe paths and rejects unsafe."""
    assert is_pinned_safe_search_path(None) is False
    assert is_pinned_safe_search_path(()) is False
    assert is_pinned_safe_search_path(("statement_timeout=5000",)) is False
    assert is_pinned_safe_search_path(("malformed_no_equals",)) is False
    assert is_pinned_safe_search_path(("search_path=",)) is False
    assert is_pinned_safe_search_path(("search_path=public, pg_catalog",)) is False
    assert is_pinned_safe_search_path(("search_path=pg_catalog, pg_temp",)) is False
    assert is_pinned_safe_search_path(("search_path=pg_catalog, $user, public",)) is False
    assert is_pinned_safe_search_path(("search_path=pg_catalog, public",)) is True
    assert is_pinned_safe_search_path(('search_path="pg_catalog", "public", kb_auth',)) is True


@pytest.mark.asyncio
async def test_positive_clean_catalog_100_percent_proven_and_kb_harness_excluded(
    db_session: AsyncSession,
) -> None:
    """Clean migrated catalog proves 100% of non-exempt public tables and ignores kb_harness."""
    async with db_session.begin_nested() as sp:
        await db_session.execute(text("CREATE SCHEMA IF NOT EXISTS kb_harness"))
        await db_session.execute(
            text("CREATE TABLE kb_harness.probe_unprotected (id INT PRIMARY KEY)")
        )
        await db_session.execute(
            text(
                "CREATE OR REPLACE FUNCTION kb_harness.unpinned_fn() RETURNS INT "
                "LANGUAGE sql SECURITY DEFINER AS 'SELECT 1'"
            )
        )

        snapshot = await inspect_rls_catalog(db_session)
        assert snapshot.expected_gucs == EXPECTED_RLS_GUCS
        assert len(snapshot.expected_gucs) == 10
        assert all(t.schema_name != "kb_harness" for t in snapshot.tables)
        assert all(f.schema_name != "kb_harness" for f in snapshot.security_definer_functions)
        assert {t.table_name for t in snapshot.tables if t.is_exempt} == EXEMPT_RLS_TABLES

        report = await verify_rls_catalog_equivalence(db_session, run_equivalence_probes=True)
        await sp.rollback()

    assert report.schema_version == PGRLS_REPORT_SCHEMA_VERSION
    assert report.overall_verdict == RlsVerdict.PROVEN
    assert report.all_proven is True
    assert report.exit_code == 0
    assert report.counts["PROVEN"] >= 80
    assert report.counts["LEAK"] == 0
    assert report.counts["POSSIBLE"] == 0
    assert report.counts["UNKNOWN"] == 0
    assert report.counts["EXEMPT"] == 2
    assert report.role_violations == ()
    assert report.secdef_violations == ()
    assert report.exposed_view_violations == ()
    assert report.equivalence_probes_executed is True
    assert len(report.equivalence_probes) >= 8
    assert all(p.passed for p in report.equivalence_probes)

    parsed_json = json.loads(report.to_json())
    assert parsed_json["overall_verdict"] == "PROVEN"
    assert parsed_json["all_proven"] is True
    formatted = report.format_lines()
    assert "✅ pgrls overall_verdict=PROVEN" in formatted
    assert "✅ equivalence_probes:" in formatted

    # Also verify SQL app_parse_token_scope_mask == Python SCOPE_CAPABILITY_MAP 1:1
    for scope_name, expected_cap in SCOPE_CAPABILITY_MAP.items():
        sql_mask = int(
            (
                await db_session.execute(
                    text("SELECT public.app_parse_token_scope_mask(:sc)"),
                    {"sc": scope_name},
                )
            ).scalar_one()
        )
        assert sql_mask == int(expected_cap)

    # Also verify run_equivalence_probes=False fast path
    static_report = await verify_rls_catalog_equivalence(db_session, run_equivalence_probes=False)
    assert static_report.all_proven is True
    assert static_report.equivalence_probes_executed is False


@pytest.mark.asyncio
async def test_negative_savepoint_mutation_traps_a_b_c_d(
    db_session: AsyncSession,
) -> None:
    """Verify all 4 SAVEPOINT DDL mutation traps are caught and leave 0 DDL residue."""
    # Trap (a): Drop AS RESTRICTIVE guard and attach a second PERMISSIVE policy USING (true) -> LEAK
    async with db_session.begin_nested() as sp:
        await db_session.execute(text("DROP POLICY issues_restrictive_ws_rls ON public.issues"))
        await db_session.execute(
            text("CREATE POLICY evil_or_widening_rls ON public.issues FOR SELECT USING (true)")
        )
        rep_a = await verify_rls_catalog_equivalence(db_session, run_equivalence_probes=False)
        await sp.rollback()

    assert rep_a.overall_verdict == RlsVerdict.LEAK
    assert rep_a.all_proven is False
    assert rep_a.exit_code == 2
    issues_a = next(t for t in rep_a.tables if t.table_name == "issues")
    assert issues_a.verdict == RlsVerdict.LEAK
    assert issues_a.permissive_or_widening_detected is True

    # Trap (b): Create a public table without FORCE ROW LEVEL SECURITY -> LEAK
    async with db_session.begin_nested() as sp:
        await db_session.execute(
            text(
                "CREATE TABLE public.trap_no_force_rls ("
                "  id UUID PRIMARY KEY, workspace_id UUID NOT NULL"
                ")"
            )
        )
        await db_session.execute(text("GRANT SELECT ON public.trap_no_force_rls TO kanban_app"))
        rep_b = await verify_rls_catalog_equivalence(db_session, run_equivalence_probes=False)
        await sp.rollback()

    assert rep_b.overall_verdict == RlsVerdict.LEAK
    trap_b = next(t for t in rep_b.tables if t.table_name == "trap_no_force_rls")
    assert trap_b.verdict == RlsVerdict.LEAK
    assert trap_b.force_row_security is False

    # Trap (c): Alter an UPDATE policy to USING (workspace_id = ...) WITH CHECK (true) -> LEAK
    async with db_session.begin_nested() as sp:
        await db_session.execute(text("DROP POLICY issues_update_rls ON public.issues"))
        await db_session.execute(
            text(
                "CREATE POLICY issues_update_rls ON public.issues "
                "FOR UPDATE USING (workspace_id = public.app_current_workspace_id()) "
                "WITH CHECK (true)"
            )
        )
        rep_c = await verify_rls_catalog_equivalence(db_session, run_equivalence_probes=False)
        await sp.rollback()

    assert rep_c.overall_verdict == RlsVerdict.LEAK
    issues_c = next(t for t in rep_c.tables if t.table_name == "issues")
    assert issues_c.verdict == RlsVerdict.LEAK
    assert issues_c.update_using_with_check_symmetric is False

    # Trap (d): Create SECURITY DEFINER function without pinned search_path or with PUBLIC EXECUTE
    async with db_session.begin_nested() as sp:
        await db_session.execute(
            text(
                "CREATE FUNCTION public.trap_unpinned_secdef() RETURNS INT "
                "LANGUAGE sql SECURITY DEFINER AS 'SELECT 1'"
            )
        )
        rep_d = await verify_rls_catalog_equivalence(db_session, run_equivalence_probes=False)
        await sp.rollback()

    assert rep_d.overall_verdict == RlsVerdict.LEAK
    assert rep_d.all_proven is False
    assert any("trap_unpinned_secdef" in v for v in rep_d.secdef_violations)
    assert "❌ secdef_violation:" in rep_d.format_lines()

    # Confirm 0 DDL residue after all SAVEPOINT rollbacks
    clean_after = await verify_rls_catalog_equivalence(db_session, run_equivalence_probes=False)
    assert clean_after.all_proven is True


@pytest.mark.asyncio
async def test_negative_savepoint_partition_and_capability_select_traps_e_f(
    db_session: AsyncSession,
) -> None:
    """Verify partition direct-policy trap (e) and capability-gated SELECT widening trap (f)."""
    # Trap (e): Attach direct USING (true) policy onto a leaf partition -> LEAK
    part_name = str(
        (
            await db_session.execute(
                text(
                    "SELECT c.relname FROM pg_class c "
                    "JOIN pg_namespace n ON n.oid = c.relnamespace "
                    "WHERE n.nspname = 'public' AND c.relispartition "
                    "ORDER BY c.relname LIMIT 1"
                )
            )
        ).scalar_one()
    )
    async with db_session.begin_nested() as sp:
        await db_session.execute(
            text(f"CREATE POLICY evil_part_sel ON public.{part_name} FOR SELECT USING (true)")
        )
        rep_e = await verify_rls_catalog_equivalence(db_session, run_equivalence_probes=False)
        await sp.rollback()

    part_proof = next(t for t in rep_e.tables if t.table_name == part_name)
    assert part_proof.verdict == RlsVerdict.LEAK

    # Trap (f): Rogue intra-workspace PERMISSIVE SELECT on capability-gated table -> LEAK
    async with db_session.begin_nested() as sp:
        await db_session.execute(
            text(
                "CREATE POLICY rogue_ws_wide_sel ON public.issues FOR SELECT "
                "USING (workspace_id = public.app_current_workspace_id())"
            )
        )
        rep_f = await verify_rls_catalog_equivalence(db_session, run_equivalence_probes=False)
        await sp.rollback()

    issues_f = next(t for t in rep_f.tables if t.table_name == "issues")
    assert issues_f.verdict == RlsVerdict.LEAK
    assert issues_f.permissive_or_widening_detected is True

    # Confirm 0 DDL residue after all SAVEPOINT rollbacks
    clean_after = await verify_rls_catalog_equivalence(db_session, run_equivalence_probes=False)
    assert clean_after.all_proven is True


def test_evaluate_catalog_snapshot_edge_branches() -> None:
    """Exercise snapshot classifier edge branches (roles, views, UNKNOWN, POSSIBLE, format)."""
    good_roles = (
        RlsRoleSnapshot(
            role_name="kanban_app",
            is_superuser=False,
            can_bypass_rls=False,
            can_create_role=False,
            can_create_db=False,
            member_of=(),
        ),
        RlsRoleSnapshot(
            role_name="app_rls_reader",
            is_superuser=False,
            can_bypass_rls=False,
            can_create_role=False,
            can_create_db=False,
            member_of=(),
        ),
    )

    # 1. Missing role, bypassrls role, and inherited membership violations
    bad_role_snap = RlsCatalogSnapshot(
        tables=(),
        roles=(
            RlsRoleSnapshot(
                role_name="kanban_app",
                is_superuser=False,
                can_bypass_rls=True,
                can_create_role=False,
                can_create_db=False,
                member_of=("extra_role",),
            ),
        ),
        security_definer_functions=(),
        views=(
            RlsExposedViewSnapshot(
                schema_name="public",
                view_name="leaky_view",
                owner_role="kb_auth_owner",
                owner_bypasses_rls=False,
                security_invoker=False,
                app_accessible=True,
                relkind="v",
            ),
            RlsExposedViewSnapshot(
                schema_name="public",
                view_name="leaky_matview",
                owner_role="kanban_app",
                owner_bypasses_rls=False,
                security_invoker=False,
                app_accessible=True,
                relkind="m",
            ),
            RlsExposedViewSnapshot(
                schema_name="public",
                view_name="other_owner_view",
                owner_role="custom_role",
                owner_bypasses_rls=False,
                security_invoker=False,
                app_accessible=True,
                relkind="v",
            ),
        ),
    )
    rep_roles = evaluate_catalog_snapshot(bad_role_snap)
    assert rep_roles.overall_verdict == RlsVerdict.LEAK
    assert len(rep_roles.role_violations) == 8
    assert len(rep_roles.exposed_view_violations) == 3
    fmt = rep_roles.format_lines()
    assert "❌ role_violation:" in fmt
    assert "❌ view_violation:" in fmt

    # 1b. SECURITY DEFINER trigger granting EXECUTE to runtime role -> LEAK (lines 1826-1830)
    trg_exec_snap = replace(
        bad_role_snap,
        roles=good_roles,
        views=(),
        security_definer_functions=(
            SecurityDefinerFuncSnapshot(
                schema_name="public",
                func_name="rogue_era_trg",
                identity_args="",
                owner_role="kanban_migrator",
                is_trigger=True,
                proconfig=("search_path=pg_catalog, public, kb_auth",),
                pinned_search_path=True,
                public_can_execute=False,
                execute_roles=("kanban_app",),
            ),
        ),
    )
    rep_trg = evaluate_catalog_snapshot(trg_exec_snap)
    assert rep_trg.overall_verdict == RlsVerdict.LEAK
    assert any(
        "SECURITY DEFINER trigger grants EXECUTE to runtime roles ['kanban_app']" in v
        for v in rep_trg.secdef_violations
    )

    # 2. Isolated owner table with unexpected app-targeted PERMISSIVE policy -> POSSIBLE
    iso_bad = RlsTableSnapshot(
        schema_name="public",
        table_name="sessions",
        relkind="r",
        owner_role="kb_auth_owner",
        row_security_enabled=True,
        force_row_security=True,
        is_partition=False,
        parent_table=None,
        has_workspace_id=True,
        workspace_id_nullable=False,
        is_exempt=False,
        kanban_app_privileges=(),
        app_rls_reader_privileges=(),
        policies=(
            RlsPolicyEntry(
                schema_name="public",
                table_name="sessions",
                policy_name="accidental_pub",
                permissive=True,
                roles=("public",),
                cmd="SELECT",
                qual="true",
                with_check=None,
            ),
        ),
    )
    # 3. App table with unrecognized custom predicate and no AS RESTRICTIVE -> UNKNOWN
    unk_tbl = RlsTableSnapshot(
        schema_name="public",
        table_name="custom_mystery",
        relkind="r",
        owner_role="kanban_migrator",
        row_security_enabled=True,
        force_row_security=True,
        is_partition=False,
        parent_table=None,
        has_workspace_id=True,
        workspace_id_nullable=False,
        is_exempt=False,
        kanban_app_privileges=("SELECT",),
        app_rls_reader_privileges=(),
        policies=(
            RlsPolicyEntry(
                schema_name="public",
                table_name="custom_mystery",
                policy_name="mystery_sel",
                permissive=True,
                roles=("kanban_app",),
                cmd="SELECT",
                qual="custom_fn(id) = 1",
                with_check=None,
            ),
        ),
    )
    # 4. App table with privileges and zero policies -> UNKNOWN
    empty_pol_tbl = replace(unk_tbl, table_name="empty_pols", policies=())
    # 5. App table with single recognized PERMISSIVE policy but no AS RESTRICTIVE -> POSSIBLE
    no_rest_tbl = replace(
        unk_tbl,
        table_name="single_perm_only",
        policies=(
            RlsPolicyEntry(
                schema_name="public",
                table_name="single_perm_only",
                policy_name="ok_sel",
                permissive=True,
                roles=("public",),
                cmd="SELECT",
                qual="(workspace_id = app_current_workspace_id())",
                with_check=None,
            ),
        ),
    )
    # 6. Tautological OR true rejection & partial role coverage on restrictive policy
    or_true_tbl = replace(
        unk_tbl,
        table_name="or_true_guard",
        app_rls_reader_privileges=("SELECT",),
        policies=(
            RlsPolicyEntry(
                schema_name="public",
                table_name="or_true_guard",
                policy_name="partial_rest",
                permissive=False,
                roles=("kanban_app",),
                cmd="ALL",
                qual="(workspace_id = app_current_workspace_id())",
                with_check="(workspace_id = app_current_workspace_id())",
            ),
            RlsPolicyEntry(
                schema_name="public",
                table_name="or_true_guard",
                policy_name="bad_rest",
                permissive=False,
                roles=("public",),
                cmd="SELECT",
                qual="(workspace_id = app_current_workspace_id())",
                with_check=None,
            ),
            RlsPolicyEntry(
                schema_name="public",
                table_name="or_true_guard",
                policy_name="taut_perm",
                permissive=True,
                roles=("public",),
                cmd="SELECT",
                qual="(workspace_id = app_current_workspace_id() OR true)",
                with_check=None,
            ),
        ),
    )

    rep_mix = evaluate_catalog_snapshot(
        RlsCatalogSnapshot(
            tables=(iso_bad, unk_tbl, empty_pol_tbl, no_rest_tbl, or_true_tbl),
            roles=good_roles,
            security_definer_functions=(),
        )
    )
    by_name = {t.table_name: t for t in rep_mix.tables}
    assert by_name["sessions"].verdict == RlsVerdict.POSSIBLE
    assert by_name["custom_mystery"].verdict == RlsVerdict.UNKNOWN
    assert by_name["empty_pols"].verdict == RlsVerdict.UNKNOWN
    assert by_name["single_perm_only"].verdict == RlsVerdict.POSSIBLE
    assert by_name["or_true_guard"].verdict == RlsVerdict.UNKNOWN

    # Verify failed probe formatting branch
    rep_with_failed_probe = RlsEquivalenceReport(
        overall_verdict=RlsVerdict.LEAK,
        all_proven=False,
        counts=rep_mix.counts,
        role_violations=(),
        secdef_violations=(),
        exposed_view_violations=(),
        tables=rep_mix.tables,
        equivalence_probes_executed=True,
        equivalence_probes=(
            RlsEquivalenceProbeResult(
                probe_name="synthetic_mismatch",
                passed=False,
                sql_visible=True,
                python_has_view=False,
                detail="sql=True py=False",
            ),
        ),
    )
    assert "❌ probe synthetic_mismatch:" in rep_with_failed_probe.format_lines()


@pytest.mark.asyncio
async def test_verify_rls_catalog_equivalence_flags_unbound_leak_when_probe_detects_it(
    db_session: AsyncSession,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Verify unbound-workspace probe failure marks core tables LEAK in report aggregation."""

    async def _fake_unbound_leak(
        _session: AsyncSession,
    ) -> tuple[tuple[RlsEquivalenceProbeResult, ...], bool]:
        return (
            (
                RlsEquivalenceProbeResult(
                    probe_name="unbound_empty_workspace_fail_closed",
                    passed=False,
                    sql_visible=True,
                    python_has_view=False,
                    detail="unbound_visible_counts={'issues': 1}",
                ),
            ),
            True,
        )

    monkeypatch.setattr(
        "kanban.security.lemmas.rls_prover._run_savepoint_equivalence_probes",
        _fake_unbound_leak,
    )
    rep = await verify_rls_catalog_equivalence(db_session, run_equivalence_probes=True)
    assert rep.overall_verdict == RlsVerdict.LEAK
    assert rep.all_proven is False
    issues_tp = next(t for t in rep.tables if t.table_name == "issues")
    assert issues_tp.verdict == RlsVerdict.LEAK
    assert issues_tp.unbound_workspace_leak_detected is True


_HypCase = tuple[str, str, int, int, str, str, str]


async def _seed_hypothesis_fixture(db_session: AsyncSession) -> dict[str, uuid.UUID]:
    """Seed 2-workspace fixture inside an active SAVEPOINT for Hypothesis equivalence checks."""
    tag = uuid.uuid4().hex[:8]
    ids = {
        "ws_a": uuid.uuid4(),
        "ws_b": uuid.uuid4(),
        "admin_a": uuid.uuid4(),
        "member_a": uuid.uuid4(),
        "guest_a": uuid.uuid4(),
        "member_b": uuid.uuid4(),
        "server_admin_b": uuid.uuid4(),
        "agent_p1": uuid.uuid4(),
        "disabled_agent": uuid.uuid4(),
        "proj1": uuid.uuid4(),
        "proj2": uuid.uuid4(),
        "issue_p1": uuid.uuid4(),
        "issue_p2": uuid.uuid4(),
        "priv_view_p1": uuid.uuid4(),
    }

    for wid, sfx in ((ids["ws_a"], "ha"), (ids["ws_b"], "hb")):
        await db_session.execute(
            text("INSERT INTO workspaces (id, slug, name) VALUES (:id, :sl, :nm)"),
            {"id": wid, "sl": f"hyp-{sfx}-{tag}", "nm": f"Hyp {sfx}"},
        )

    for pid, wid, ptype, status, label in (
        (ids["admin_a"], ids["ws_a"], "USER", "ACTIVE", "adm-a"),
        (ids["member_a"], ids["ws_a"], "USER", "ACTIVE", "mem-a"),
        (ids["guest_a"], ids["ws_a"], "USER", "ACTIVE", "gst-a"),
        (ids["member_b"], ids["ws_b"], "USER", "ACTIVE", "mem-b"),
        (ids["server_admin_b"], ids["ws_b"], "USER", "ACTIVE", "sa-b"),
        (ids["agent_p1"], ids["ws_a"], "AGENT", "ACTIVE", "agt-p1"),
        (ids["disabled_agent"], ids["ws_a"], "AGENT", "DISABLED", "agt-dis"),
    ):
        if ptype == "USER":
            await db_session.execute(
                text("SELECT register_object('user'::object_kind, :ws, NULL, :ck, :nm, :id, :id)"),
                {"ws": wid, "ck": f"u-{label}-{tag}", "nm": label, "id": pid},
            )
        await db_session.execute(
            text(
                "INSERT INTO principals ("
                "  id, principal_type, workspace_id, display_name, status"
                ") VALUES (:id, :pt, :ws, :nm, :st)"
            ),
            {"id": pid, "pt": ptype, "ws": wid, "nm": label, "st": status},
        )
        if ptype == "USER":
            await db_session.execute(
                text("INSERT INTO users (id, workspace_id, email) VALUES (:id, :ws, :em)"),
                {"id": pid, "ws": wid, "em": f"{label}-{tag}@hyp.local"},
            )

    for pr_id, is_id, idx in (
        (ids["proj1"], ids["issue_p1"], 1),
        (ids["proj2"], ids["issue_p2"], 2),
    ):
        pkey = f"HP{idx}{tag[:2].upper()}"
        await db_session.execute(
            text("SELECT register_object('project'::object_kind, :ws, NULL, :ck, :nm, :adm, :id)"),
            {"ws": ids["ws_a"], "ck": pkey, "nm": pkey, "adm": ids["admin_a"], "id": pr_id},
        )
        await db_session.execute(
            text(
                "INSERT INTO projects (id, workspace_id, identifier, name) "
                "VALUES (:id, :ws, :ck, :nm)"
            ),
            {"id": pr_id, "ws": ids["ws_a"], "ck": pkey, "nm": pkey},
        )
        st_id = (
            await db_session.execute(
                text(
                    "SELECT id FROM workflow_states "
                    "WHERE project_id = :pid AND is_default = true LIMIT 1"
                ),
                {"pid": pr_id},
            )
        ).scalar_one()
        prio_id = (
            await db_session.execute(
                text(
                    "SELECT id FROM project_priorities "
                    "WHERE project_id = :pid AND is_default = true LIMIT 1"
                ),
                {"pid": pr_id},
            )
        ).scalar_one()
        await db_session.execute(
            text("UPDATE projects SET issue_seq_counter = 1 WHERE id = :pid"),
            {"pid": pr_id},
        )
        await db_session.execute(
            text("SELECT register_object('issue'::object_kind, :ws, :pid, :ck, :nm, :adm, :id)"),
            {
                "ws": ids["ws_a"],
                "pid": pr_id,
                "ck": f"{pkey}-1",
                "nm": pkey,
                "adm": ids["admin_a"],
                "id": is_id,
            },
        )
        await db_session.execute(
            text(
                "INSERT INTO issues ("
                "  id, workspace_id, project_id, sequence_id, state_id, priority_id, "
                "  summary, created_by_id, board_rank"
                ") VALUES (:id, :ws, :pid, 1, :sid, :prid, :nm, :adm, '0|hzzzzz:')"
            ),
            {
                "id": is_id,
                "ws": ids["ws_a"],
                "pid": pr_id,
                "sid": st_id,
                "prid": prio_id,
                "nm": pkey,
                "adm": ids["admin_a"],
            },
        )

    await db_session.execute(
        text("SELECT register_object('view'::object_kind, :ws, :pid, :ck, :nm, :adm, :id)"),
        {
            "ws": ids["ws_a"],
            "pid": ids["proj1"],
            "ck": f"hview-{tag}",
            "nm": "Hyp Priv View",
            "adm": ids["admin_a"],
            "id": ids["priv_view_p1"],
        },
    )
    await db_session.execute(
        text(
            "INSERT INTO views ("
            "  id, workspace_id, project_id, owner_principal_id, visibility, name, layout"
            ") VALUES (:id, :ws, :pid, :adm, 'private', 'Hyp Priv View', 'board')"
        ),
        {
            "id": ids["priv_view_p1"],
            "ws": ids["ws_a"],
            "pid": ids["proj1"],
            "adm": ids["admin_a"],
        },
    )

    for wid, pid, rl, sct, pr in (
        (ids["ws_a"], ids["admin_a"], "WORKSPACE_ADMIN", "workspace", None),
        (ids["ws_a"], ids["member_a"], "WORKSPACE_MEMBER", "workspace", None),
        (ids["ws_a"], ids["guest_a"], "WORKSPACE_GUEST", "workspace", None),
        (ids["ws_a"], ids["agent_p1"], "MEMBER", "project", ids["proj1"]),
        (ids["ws_a"], ids["disabled_agent"], "MEMBER", "project", ids["proj1"]),
        (ids["ws_b"], ids["member_b"], "WORKSPACE_MEMBER", "workspace", None),
        (ids["ws_b"], ids["server_admin_b"], "SERVER_ADMIN", "server", None),
    ):
        await db_session.execute(
            text(
                "INSERT INTO role_bindings ("
                "  id, workspace_id, principal_id, role, scope_type, project_id"
                ") VALUES (:id, :ws, :pid, :rl, :st, :pr)"
            ),
            {"id": uuid.uuid4(), "ws": wid, "pid": pid, "rl": rl, "st": sct, "pr": pr},
        )
    return ids


async def _assert_hypothesis_case(
    db_session: AsyncSession,
    ids: dict[str, uuid.UUID],
    boundaries: dict[str, CredentialBoundary | None],
    case: _HypCase,
) -> None:
    target_key, actor_key, direct_allow, direct_deny, agent_mode, scope_name, boundary_mode = case
    tbl_name = "views" if target_key == "priv_view_p1" else "issues"
    obj_id = ids[target_key]
    actor_id = ids[actor_key]
    agent_id = None if agent_mode == "none" else ids[agent_mode]
    boundary = boundaries[boundary_mode]

    async with db_session.begin_nested() as case_sp:
        # Same-workspace principals can hold direct ALLOW/DENY entries per resource_acl_guard_biu
        if actor_key in ("admin_a", "member_a", "guest_a"):
            for eff_name, mask_val in (("ALLOW", direct_allow), ("DENY", direct_deny)):
                if mask_val > 0:
                    await db_session.execute(
                        text(
                            "INSERT INTO resource_acl_entries ("
                            "  id, workspace_id, object_id, principal_id, effect, "
                            "  capability_mask, created_by_id"
                            ") VALUES (:id, :ws, :oid, :pid, :eff, :msk, :adm)"
                        ),
                        {
                            "id": uuid.uuid4(),
                            "ws": ids["ws_a"],
                            "oid": obj_id,
                            "pid": actor_id,
                            "eff": eff_name,
                            "msk": mask_val,
                            "adm": ids["admin_a"],
                        },
                    )

        await db_session.execute(text("SET LOCAL ROLE kanban_app"))
        rls_ctx = RLSContext(
            principal_id=actor_id,
            workspace_id=ids["ws_a"],
            agent_principal_id=agent_id,
            token_scopes=(scope_name,),
            credential_boundary=boundary,
        )
        p_ctx = PrincipalContext(
            principal_id=actor_id,
            workspace_id=ids["ws_a"],
            agent_principal_id=agent_id,
            token_scopes=(scope_name,),
            credential_boundary=boundary,
        )
        await bind_rls_context(db_session, rls_ctx)

        tbl_vis = (
            int(
                (
                    await db_session.execute(
                        text(f"SELECT count(*) FROM public.{tbl_name} WHERE id = :oid"),  # noqa: S608
                        {"oid": obj_id},
                    )
                ).scalar_one()
            )
            == 1
        )
        obj_vis = (
            int(
                (
                    await db_session.execute(
                        text("SELECT count(*) FROM public.objects WHERE id = :oid"),
                        {"oid": obj_id},
                    )
                ).scalar_one()
            )
            == 1
        )
        py_caps = await evaluate_capabilities(db_session, p_ctx, obj_id)

        assert tbl_vis == obj_vis == (Capability.VIEW in py_caps), (
            f"VIEW mismatch for {case}: tbl={tbl_vis} obj={obj_vis} py={py_caps}"
        )

        for bit in (1, 2, 4, 8, 16, 32, 64, 128):
            sql_has_bit = bool(
                (
                    await db_session.execute(
                        text("SELECT public.app_has_object_capability(:oid, :msk)"),
                        {"oid": obj_id, "msk": bit},
                    )
                ).scalar_one()
            )
            py_has_bit = Capability(bit) in py_caps
            assert sql_has_bit == py_has_bit, (
                f"Bit {bit} mismatch for {case}: sql={sql_has_bit} py={py_has_bit}"
            )

        await case_sp.rollback()


@pytest.mark.asyncio
async def test_hypothesis_savepoint_python_vs_sql_force_rls_8bit_equivalence(
    db_session: AsyncSession,
) -> None:
    """Hypothesis SAVEPOINT oracle: 8-bit SQL capability == Python evaluate_capabilities."""
    examples: list[_HypCase] = []

    @settings(
        max_examples=48,
        database=None,
        derandomize=True,
        deadline=None,
        suppress_health_check=[HealthCheck.function_scoped_fixture],
    )
    @example(("priv_view_p1", "member_a", 0, 0, "none", "session", "none"))
    @example(("priv_view_p1", "guest_a", 1, 0, "none", "session", "none"))
    @example(("issue_p1", "server_admin_b", 0, 0, "none", "session", "none"))
    @example(("issue_p1", "member_a", 0, 1, "none", "session", "none"))
    @example(("issue_p2", "member_a", 0, 0, "agent_p1", "agent:write", "none"))
    @example(("issue_p1", "member_a", 0, 0, "none", "read", "none"))
    @example(("issue_p2", "member_a", 0, 0, "none", "session", "proj1_only"))
    @given(
        case=st.tuples(
            st.sampled_from(["issue_p1", "issue_p2", "priv_view_p1"]),
            st.sampled_from(["admin_a", "member_a", "guest_a", "member_b", "server_admin_b"]),
            st.sampled_from([0, 1, 5, 31]),
            st.sampled_from([0, 1, 4, 255]),
            st.sampled_from(["none", "agent_p1", "disabled_agent"]),
            st.sampled_from(["session", "read", "comment", "write", "admin:write"]),
            st.sampled_from(["none", "proj1_only", "empty_proj", "ws_b_only"]),
        )
    )
    def _collect(case: _HypCase) -> None:
        examples.append(case)

    _collect()
    assert len(examples) >= 48

    async with db_session.begin_nested() as outer_sp:
        ids = await _seed_hypothesis_fixture(db_session)
        boundaries: dict[str, CredentialBoundary | None] = {
            "none": None,
            "proj1_only": CredentialBoundary(
                scope_tier="project",
                surface="agent",
                workspace_allowlist=frozenset({ids["ws_a"]}),
                project_allowlist=frozenset({ids["proj1"]}),
                capability_mask=int(Capability.ALL),
            ),
            "empty_proj": CredentialBoundary(
                scope_tier="project",
                surface="agent",
                workspace_allowlist=frozenset({ids["ws_a"]}),
                project_allowlist=frozenset(),
                capability_mask=int(Capability.ALL),
            ),
            "ws_b_only": CredentialBoundary(
                scope_tier="workspace",
                surface="agent",
                workspace_allowlist=frozenset({ids["ws_b"]}),
                capability_mask=int(Capability.ALL),
            ),
        }
        for case in examples:
            await _assert_hypothesis_case(db_session, ids, boundaries, case)
        await outer_sp.rollback()


@pytest.mark.asyncio
async def test_secdef_helpers_fail_closed_against_cross_tenant_oracles_under_kanban_app(
    db_session: AsyncSession,
) -> None:
    """Verify SECDEF helpers reject unbound/foreign-ws probes under SET LOCAL ROLE kanban_app."""
    async with db_session.begin_nested() as outer_sp:
        ids = await _seed_hypothesis_fixture(db_session)

        await db_session.execute(text("SET LOCAL ROLE kanban_app"))

        # 1. Running equivalence probes under kanban_app fails fast with clear diagnostic
        with pytest.raises(RuntimeError, match="KANBAN_MIGRATOR_DATABASE_URL"):
            await verify_rls_catalog_equivalence(db_session, run_equivalence_probes=True)

        # 2. Unbound app.workspace_id: app_effective_principal_set_for returns [] for foreign user
        db_session.info["_binding_in_progress"] = True
        try:
            await db_session.execute(
                text(
                    "SELECT set_config('app.workspace_id', '', true), "
                    "set_config('app.principal_id', '', true)"
                )
            )
            db_session.info["rls_bound"] = True
        finally:
            db_session.info.pop("_binding_in_progress", None)

        unbound_pset = (
            await db_session.execute(
                text("SELECT public.app_effective_principal_set_for(:pid)"),
                {"pid": ids["member_b"]},
            )
        ).scalar_one()
        assert list(unbound_pset) == []

        # 3. Bound to ws_a as member_a: cross-workspace oracles on ws_b all fail closed
        await bind_rls_context(
            db_session,
            RLSContext(
                principal_id=ids["member_a"],
                workspace_id=ids["ws_a"],
                token_scopes=("session",),
            ),
        )
        foreign_era = int(
            (
                await db_session.execute(
                    text("SELECT public.app_eval_principal_era_mask(:pid, :ws, :oid)"),
                    {"pid": ids["member_b"], "ws": ids["ws_b"], "oid": ids["issue_p1"]},
                )
            ).scalar_one()
        )
        assert foreign_era == 0

        # Intra-workspace unauthorized ERA probe on private view where member_a lacks VIEW -> 0
        priv_era = int(
            (
                await db_session.execute(
                    text("SELECT public.app_eval_principal_era_mask(:pid, :ws, :oid)"),
                    {"pid": ids["admin_a"], "ws": ids["ws_a"], "oid": ids["priv_view_p1"]},
                )
            ).scalar_one()
        )
        assert priv_era == 0

        foreign_active = bool(
            (
                await db_session.execute(
                    text("SELECT public.app_is_active_principal_in_workspace(:pid, :ws)"),
                    {"pid": ids["member_b"], "ws": ids["ws_b"]},
                )
            ).scalar_one()
        )
        assert foreign_active is False

        eff_foreign_member = bool(
            (
                await db_session.execute(
                    text("SELECT public.app_is_active_effective_principal(:pid)"),
                    {"pid": ids["member_b"]},
                )
            ).scalar_one()
        )
        assert eff_foreign_member is False

        eff_cross_ws_sa = bool(
            (
                await db_session.execute(
                    text("SELECT public.app_is_active_effective_principal(:pid)"),
                    {"pid": ids["server_admin_b"]},
                )
            ).scalar_one()
        )
        assert eff_cross_ws_sa is True

        foreign_can_access = bool(
            (
                await db_session.execute(
                    text("SELECT public.kb_auth_can_access_workspace(:pid, :ws)"),
                    {"pid": ids["member_b"], "ws": ids["ws_b"]},
                )
            ).scalar_one()
        )
        assert foreign_can_access is False

        # Direct cross-workspace ERA rebuild under kanban_app raises 42501
        with pytest.raises(DBAPIError, match="CROSS_WORKSPACE_ERA_REBUILD_FORBIDDEN"):
            async with db_session.begin_nested():
                await db_session.execute(
                    text("SELECT public.rebuild_effective_access_for_workspace(:ws)"),
                    {"ws": ids["ws_b"]},
                )

        # Direct call to app_principal_is_active_server_admin is revoked from kanban_app
        with pytest.raises(DBAPIError, match="permission denied"):
            async with db_session.begin_nested():
                await db_session.execute(
                    text("SELECT public.app_principal_is_active_server_admin(:pid)"),
                    {"pid": ids["server_admin_b"]},
                )

        await outer_sp.rollback()
