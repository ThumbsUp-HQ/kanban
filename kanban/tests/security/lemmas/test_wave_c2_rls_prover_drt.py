# Copyright 2026 Kanban Platform Contributors
# Apache-2.0 License. See LICENSE for details.
"""KAN-912 (Wave C2) adversarial SQL-boolean AST prover, catalog inspector, and live DRT tests."""

from __future__ import annotations

from dataclasses import replace
from typing import TYPE_CHECKING

import pytest

from database.rls.catalog_inspector import (
    AUDITED_DB_ROLES,
    RlsCatalogSnapshot,
    RlsExposedViewSnapshot,
    RlsPolicyEntry,
    RlsRoleSnapshot,
    RlsTableSnapshot,
    SecurityDefinerFuncSnapshot,
    classify_secret_return_columns,
    extract_function_return_columns,
    has_prosrc_auth_guard,
    inspect_rls_catalog,
    parse_security_invoker_reloption,
)
from kanban.security.lemmas.ast import BoolVar, SymIff, SymImplies, SymNot, eval_expr
from kanban.security.lemmas.catalog import build_canonical_lemma_dag
from kanban.security.lemmas.dag import LemmaDAG
from kanban.security.lemmas.drt import (
    DEFAULT_DRT_SEED,
    EXTENDED_DRT_ORACLE_IDS,
    DrtOracleSpec,
    build_extended_drt_specs,
    get_builtin_drt_oracles,
    run_drt_suite,
    run_extended_drt_suite,
    shrink_drt_vector,
)
from kanban.security.lemmas.rls_prover import (
    RlsEquivalenceProbeResult,
    RlsEquivalenceReport,
    RlsVerdict,
    evaluate_catalog_snapshot,
    verify_rls_catalog_equivalence,
)
from kanban.security.lemmas.types import (
    AssignmentValue,
    LemmaDomain,
    LemmaSpec,
    LemmaTier,
)

if TYPE_CHECKING:
    from sqlalchemy.ext.asyncio import AsyncSession


def _clean_six_roles() -> tuple[RlsRoleSnapshot, ...]:
    return (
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
        RlsRoleSnapshot(
            role_name="kanban_relay",
            is_superuser=False,
            can_bypass_rls=False,
            can_create_role=False,
            can_create_db=False,
            member_of=(),
        ),
        RlsRoleSnapshot(
            role_name="kb_auth_owner",
            is_superuser=False,
            can_bypass_rls=False,
            can_create_role=False,
            can_create_db=False,
            member_of=(),
        ),
        RlsRoleSnapshot(
            role_name="kb_infra_owner",
            is_superuser=False,
            can_bypass_rls=False,
            can_create_role=False,
            can_create_db=False,
            member_of=(),
        ),
        RlsRoleSnapshot(
            role_name="kanban_migrator",
            is_superuser=False,
            can_bypass_rls=True,
            can_create_role=False,
            can_create_db=False,
            member_of=("kb_auth_owner", "kb_infra_owner"),
        ),
    )


def _make_base_table(  # noqa: PLR0913
    table_name: str = "widgets",
    *,
    has_workspace_id: bool = True,
    workspace_id_nullable: bool = False,
    kanban_app_privileges: tuple[str, ...] = ("SELECT", "INSERT", "UPDATE", "DELETE"),
    app_rls_reader_privileges: tuple[str, ...] = ("SELECT",),
    kanban_relay_privileges: tuple[str, ...] = (),
    policies: tuple[RlsPolicyEntry, ...] = (),
) -> RlsTableSnapshot:
    return RlsTableSnapshot(
        schema_name="public",
        table_name=table_name,
        relkind="r",
        owner_role="kanban_migrator",
        row_security_enabled=True,
        force_row_security=True,
        is_partition=False,
        parent_table=None,
        has_workspace_id=has_workspace_id,
        workspace_id_nullable=workspace_id_nullable,
        is_exempt=False,
        kanban_app_privileges=kanban_app_privileges,
        app_rls_reader_privileges=app_rls_reader_privileges,
        kanban_relay_privileges=kanban_relay_privileges,
        policies=policies,
    )


def _eval_single_table(
    table: RlsTableSnapshot,
    *,
    extra_tables: tuple[RlsTableSnapshot, ...] = (),
    roles: tuple[RlsRoleSnapshot, ...] | None = None,
    secdefs: tuple[SecurityDefinerFuncSnapshot, ...] = (),
    views: tuple[RlsExposedViewSnapshot, ...] = (),
) -> tuple[RlsVerdict, RlsVerdict, tuple[str, ...]]:
    snap = RlsCatalogSnapshot(
        tables=(table, *extra_tables),
        roles=_clean_six_roles() if roles is None else roles,
        security_definer_functions=secdefs,
        views=views,
    )
    rep = evaluate_catalog_snapshot(snap)
    proof = next(t for t in rep.tables if t.table_name == table.table_name)
    return rep.overall_verdict, proof.verdict, proof.reasons


@pytest.mark.parametrize(
    "adversarial_qual",
    [
        # Operator precedence: AND binds tighter than OR, so trailing OR true widens to all rows!
        "workspace_id = public.app_current_workspace_id() AND status = 'open' OR true",
        "true OR workspace_id = public.app_current_workspace_id() AND 1 = 1",
        # Whitespace-free )OR( and tautology disjunction
        "(workspace_id = public.app_current_workspace_id())OR(true)",
        "(workspace_id = public.app_current_workspace_id()) OR ('a' = 'a')",
        "(workspace_id = public.app_current_workspace_id()) OR (1 = 1)",
        # Negation inversion
        "NOT (workspace_id = public.app_current_workspace_id())",
        "NOT workspace_id = public.app_current_workspace_id()",
        # COALESCE / CASE / NULLIF / GREATEST / LEAST fallback widening
        "COALESCE(workspace_id = public.app_current_workspace_id(), true)",
        "CASE WHEN false THEN workspace_id = public.app_current_workspace_id() ELSE true END",
        "NULLIF(workspace_id, workspace_id) IS NULL",
        # Postfix boolean inversion
        "(workspace_id = public.app_current_workspace_id()) IS FALSE",
        "(workspace_id = public.app_current_workspace_id()) IS NOT TRUE",
        "(workspace_id = public.app_current_workspace_id()) = false",
        "(workspace_id = public.app_current_workspace_id()) IS UNKNOWN",
        "(true) IS FALSE",
        "(public.app_principal_has_role(NULL, ARRAY['SERVER_ADMIN'])) IS FALSE",
        "(workspace_id IS NULL) IS FALSE",
        # CASE / BETWEEN / scalar SELECT / doubled quote / trailing rparen
        "CASE WHEN workspace_id IS NULL THEN false ELSE false END",
        "seq_num BETWEEN 1 AND 10",
        "(SELECT 1) = 1",
        "label = 'O''Brien'",
        "workspace_id = public.app_current_workspace_id())",
        "(workspace_id = public.app_current_workspace_id()) AND true",
        # Malformed app_principal_has_role variants
        "(workspace_id IS NULL) AND public.app_principal_has_role(id, ARRAY['SERVER_ADMIN'])",
        "(workspace_id IS NULL) AND public.app_principal_has_role(NULL, 'SERVER_ADMIN')",
        "(workspace_id IS NULL) AND public.app_principal_has_role(NULL, ARRAY[123])",
        "(workspace_id IS NULL) AND public.app_principal_has_role(NULL, ARRAY['SERVER_ADMIN', ])",
        "(workspace_id IS NULL) AND public.app_principal_has_role(NULL)",
        # SQL comments & escaped/prefixed strings
        "workspace_id = public.app_current_workspace_id() -- trailing comment",
        "/* block comment */ workspace_id = public.app_current_workspace_id()",
        "workspace_id = public.app_current_workspace_id() AND kind = E'safe'",
        "workspace_id = public.app_current_workspace_id() AND kind = B'1'",
        "workspace_id = public.app_current_workspace_id() AND kind = X'41'",
        # Control chars, malformed tokens, unbalanced parens, non-exact qualifiers
        "workspace_id = public.app_current_workspace_id()\x01",
        "workspace_id = public.app_current_workspace_id() AND 'unterminated",
        "workspace_id = public.app_current_workspace_id() AND 123bad = 1",
        "workspace_id = public.app_current_workspace_id() AND $1 = 1",
        "(workspace_id = public.app_current_workspace_id()",
        "()",
        "",
        "other_table.workspace_id = public.app_current_workspace_id()",
        "evil_workspace_id = public.app_current_workspace_id()",
        "workspace_id = evil_app_current_workspace_id()",
    ],
)
def test_adversarial_sql_boolean_predicates_never_prove_workspace_guard(
    adversarial_qual: str,
) -> None:
    """Every adversarial SQL predicate fails closed and never proves an AS RESTRICTIVE guard."""
    restrictive = RlsPolicyEntry(
        schema_name="public",
        table_name="widgets",
        policy_name="widgets_restrictive_ws",
        permissive=False,
        roles=("public",),
        cmd="ALL",
        qual=adversarial_qual,
        with_check=adversarial_qual,
    )
    permissive = RlsPolicyEntry(
        schema_name="public",
        table_name="widgets",
        policy_name="widgets_perm_all",
        permissive=True,
        roles=("kanban_app", "app_rls_reader"),
        cmd="ALL",
        qual=adversarial_qual,
        with_check=adversarial_qual,
    )
    overall, verdict, _ = _eval_single_table(
        _make_base_table("widgets", policies=(restrictive, permissive))
    )
    assert verdict != RlsVerdict.PROVEN
    assert overall != RlsVerdict.PROVEN


def test_legitimate_boolean_conjunctions_special_tables_and_nullable_role_allowlist() -> None:
    """Verify positive AST recognition for legitimate conjuncts and strict nullable role checks."""
    # 1. Legitimate `(workspace_id = app_current_workspace_id()) AND (NOT is_builtin)` proves!
    rb_pol = RlsPolicyEntry(
        schema_name="public",
        table_name="widgets",
        policy_name="widgets_all",
        permissive=False,
        roles=("public",),
        cmd="ALL",
        qual="(widgets.workspace_id = public.app_current_workspace_id()) AND (NOT is_builtin)",
        with_check="(public.app_current_workspace_id() = workspace_id) AND (NOT is_builtin)",
    )
    rb_perm = replace(rb_pol, policy_name="widgets_perm", permissive=True)
    overall, verdict, _ = _eval_single_table(
        _make_base_table("widgets", policies=(rb_pol, rb_perm))
    )
    assert overall == RlsVerdict.PROVEN
    assert verdict == RlsVerdict.PROVEN

    # 2. comment_reactions: valid EXISTS join+ws guard vs adversarial EXISTS (... OR true)
    cr_good_q = (
        "EXISTS (SELECT 1 FROM public.issue_comments AS ic "
        "WHERE (ic.id = comment_reactions.comment_id) "
        "AND (ic.workspace_id = public.app_current_workspace_id()))"
    )
    cr_good = _make_base_table(
        "comment_reactions",
        has_workspace_id=False,
        policies=(
            RlsPolicyEntry(
                schema_name="public",
                table_name="comment_reactions",
                policy_name="cr_restrictive",
                permissive=False,
                roles=("public",),
                cmd="ALL",
                qual=cr_good_q,
                with_check=cr_good_q,
            ),
            RlsPolicyEntry(
                schema_name="public",
                table_name="comment_reactions",
                policy_name="cr_perm",
                permissive=True,
                roles=("kanban_app", "app_rls_reader"),
                cmd="ALL",
                qual=cr_good_q,
                with_check=cr_good_q,
            ),
        ),
    )
    assert _eval_single_table(cr_good)[1] == RlsVerdict.PROVEN

    cr_bad_q = (
        "EXISTS (SELECT 1 FROM public.issue_comments ic "
        "WHERE ic.id = comment_reactions.comment_id OR true)"
    )
    cr_bad = replace(
        cr_good,
        policies=(
            replace(cr_good.policies[0], qual=cr_bad_q, with_check=cr_bad_q),
            replace(cr_good.policies[1], qual=cr_bad_q, with_check=cr_bad_q),
        ),
    )
    assert _eval_single_table(cr_bad)[1] != RlsVerdict.PROVEN

    # 3. Nullable workspace_id guard: SERVER_ADMIN allowed, WORKSPACE_GUEST / PROJECT_ADMIN rejected
    good_null_q = (
        "(audit_events.workspace_id = public.app_current_workspace_id()) "
        "OR ((audit_events.workspace_id IS NULL) "
        "AND public.app_principal_has_role(NULL::uuid, ARRAY['SERVER_ADMIN'::text]))"
    )
    ae_good = _make_base_table(
        "audit_events",
        workspace_id_nullable=True,
        policies=(
            RlsPolicyEntry(
                schema_name="public",
                table_name="audit_events",
                policy_name="ae_rest",
                permissive=False,
                roles=("public",),
                cmd="ALL",
                qual=good_null_q,
                with_check=good_null_q,
            ),
            RlsPolicyEntry(
                schema_name="public",
                table_name="audit_events",
                policy_name="ae_perm",
                permissive=True,
                roles=("kanban_app", "app_rls_reader"),
                cmd="ALL",
                qual=good_null_q,
                with_check=good_null_q,
            ),
        ),
    )
    assert _eval_single_table(ae_good)[1] == RlsVerdict.PROVEN

    bad_guest_q = good_null_q.replace("SERVER_ADMIN", "WORKSPACE_GUEST")
    ae_guest = replace(
        ae_good,
        policies=(
            replace(ae_good.policies[0], qual=bad_guest_q, with_check=bad_guest_q),
            replace(ae_good.policies[1], qual=bad_guest_q, with_check=bad_guest_q),
        ),
    )
    assert _eval_single_table(ae_guest)[1] != RlsVerdict.PROVEN

    # 4. Workspace-less table with write privilege cannot rely on app_current_workspace_id() != NULL
    ws_less_q = "public.app_current_workspace_id() IS NOT NULL"
    ro_catalog = _make_base_table(
        "achievement_definitions",
        has_workspace_id=False,
        kanban_app_privileges=("SELECT",),
        app_rls_reader_privileges=("SELECT",),
        policies=(
            RlsPolicyEntry(
                schema_name="public",
                table_name="achievement_definitions",
                policy_name="ad_rest",
                permissive=False,
                roles=("public",),
                cmd="ALL",
                qual=ws_less_q,
                with_check="false",
            ),
            RlsPolicyEntry(
                schema_name="public",
                table_name="achievement_definitions",
                policy_name="ad_perm",
                permissive=True,
                roles=("kanban_app", "app_rls_reader"),
                cmd="SELECT",
                qual=ws_less_q,
                with_check=None,
            ),
        ),
    )
    assert _eval_single_table(ro_catalog)[1] == RlsVerdict.PROVEN
    rw_catalog = replace(ro_catalog, kanban_app_privileges=("SELECT", "INSERT"))
    assert _eval_single_table(rw_catalog)[1] != RlsVerdict.PROVEN

    # 5. local_admin_credentials, default_workflow_hooks, and comment_reactions AST edge branches
    lac_q = "principal_id = ANY (public.app_effective_principal_set())"
    lac_tbl = _make_base_table(
        "local_admin_credentials",
        has_workspace_id=False,
        policies=(
            RlsPolicyEntry(
                "public",
                "local_admin_credentials",
                "lac_rest",
                permissive=False,
                roles=("public",),
                cmd="ALL",
                qual=lac_q,
                with_check=lac_q,
            ),
            RlsPolicyEntry(
                "public",
                "local_admin_credentials",
                "lac_perm",
                permissive=True,
                roles=("public",),
                cmd="ALL",
                qual=lac_q,
                with_check=lac_q,
            ),
        ),
    )
    assert _eval_single_table(lac_tbl)[1] == RlsVerdict.PROVEN
    lac_bad = replace(
        lac_tbl,
        policies=(
            replace(
                lac_tbl.policies[0],
                qual="other_id = ANY (public.app_effective_principal_set())",
            ),
        ),
    )
    assert _eval_single_table(lac_bad)[1] != RlsVerdict.PROVEN

    dwh_sel_q = (
        "(default_workflow_hooks.workspace_id = public.app_current_workspace_id()) "
        "OR ((public.app_current_workspace_id() IS NOT NULL) "
        "AND (default_workflow_hooks.workspace_id IS NULL) "
        "AND (default_workflow_hooks.scope_kind = 'system'::text))"
    )
    dwh_wc_q = (
        "(default_workflow_hooks.workspace_id = public.app_current_workspace_id()) "
        "OR ((default_workflow_hooks.scope_tier = 'global'::text) "
        "AND public.app_principal_has_role(NULL::uuid, ARRAY['SERVER_ADMIN']))"
    )
    dwh_tbl = _make_base_table(
        "default_workflow_hooks",
        workspace_id_nullable=True,
        policies=(
            RlsPolicyEntry(
                "public",
                "default_workflow_hooks",
                "dwh_rest",
                permissive=False,
                roles=("public",),
                cmd="ALL",
                qual=dwh_sel_q,
                with_check=dwh_wc_q,
            ),
            RlsPolicyEntry(
                "public",
                "default_workflow_hooks",
                "dwh_perm",
                permissive=True,
                roles=("public",),
                cmd="ALL",
                qual=dwh_sel_q,
                with_check=dwh_wc_q,
            ),
        ),
    )
    assert _eval_single_table(dwh_tbl)[1] == RlsVerdict.PROVEN

    for bad_cr_q in (
        "EXISTS (SELECT 1 FROM public.other_tbl ic WHERE ic.id = comment_reactions.comment_id)",
        (
            "EXISTS (SELECT 1 FROM public.issue_comments xx "
            "WHERE xx.id = comment_reactions.comment_id)"
        ),
        "EXISTS (SELECT 1 FROM public.issue_comments ic)",
        "EXISTS (SELECT 1)",
        (
            "EXISTS (SELECT 1 FROM public.issue_comments ic "
            "WHERE NOT (ic.id = comment_reactions.comment_id))"
        ),
        (
            "EXISTS (SELECT 1 FROM public.issue_comments ic "
            "WHERE COALESCE(ic.workspace_id = public.app_current_workspace_id(), true))"
        ),
    ):
        cr_mut = replace(
            cr_good,
            policies=(replace(cr_good.policies[0], qual=bad_cr_q, with_check=bad_cr_q),),
        )
        assert _eval_single_table(cr_mut)[1] != RlsVerdict.PROVEN

    cr_rev_or_q = (
        "EXISTS (SELECT 1 FROM public.issue_comments ic "
        "WHERE ((comment_reactions.comment_id = ic.id) "
        "AND (ic.workspace_id = public.app_current_workspace_id())) "
        "OR ((ic.id = comment_reactions.comment_id) "
        "AND (public.app_current_workspace_id() = ic.workspace_id)))"
    )
    cr_rev_or = replace(
        cr_good,
        policies=(
            replace(cr_good.policies[0], qual=cr_rev_or_q, with_check=cr_rev_or_q),
            replace(cr_good.policies[1], qual=cr_rev_or_q, with_check=cr_rev_or_q),
        ),
    )
    assert _eval_single_table(cr_rev_or)[1] == RlsVerdict.PROVEN


@pytest.mark.parametrize(
    "trailing_clause",
    [
        "UNION SELECT 1",
        "UNION ALL SELECT 1",
        "INTERSECT SELECT 1",
        "EXCEPT SELECT 1",
        "LIMIT 1",
        "OFFSET 0",
        "FETCH FIRST 1 ROWS ONLY",
        "GROUP BY ic.id",
        "HAVING true",
        "WINDOW w AS ()",
        "ORDER BY ic.id",
    ],
)
def test_comment_reactions_rejects_set_ops_and_subquery_clauses(trailing_clause: str) -> None:
    """Reject `UNION`/`INTERSECT`/`EXCEPT`/`LIMIT`/`OFFSET`/`FETCH`/`GROUP`/`HAVING`/`ORDER`."""
    base_prefix = (
        "EXISTS (SELECT 1 FROM public.issue_comments ic "
        "WHERE ic.id = comment_reactions.comment_id "
        "AND ic.workspace_id = public.app_current_workspace_id() "
        "AND 1 = 1 "
    )
    injected_q = base_prefix + trailing_clause + ")"
    paren_prefix = (
        "EXISTS (SELECT 1 FROM public.issue_comments ic "
        "WHERE (ic.id = comment_reactions.comment_id) "
        "AND (ic.workspace_id = public.app_current_workspace_id()) "
        "AND (1 = 1 "
    )
    paren_injected_q = paren_prefix + trailing_clause + "))"
    for bad_q in (injected_q, paren_injected_q):
        tbl = _make_base_table(
            "comment_reactions",
            has_workspace_id=False,
            policies=(
                RlsPolicyEntry(
                    "public",
                    "comment_reactions",
                    "cr_rest",
                    permissive=False,
                    roles=("public",),
                    cmd="ALL",
                    qual=bad_q,
                    with_check=bad_q,
                ),
                RlsPolicyEntry(
                    "public",
                    "comment_reactions",
                    "cr_perm",
                    permissive=True,
                    roles=("kanban_app", "app_rls_reader"),
                    cmd="ALL",
                    qual=bad_q,
                    with_check=bad_q,
                ),
            ),
        )
        overall, verdict, _ = _eval_single_table(tbl)
        assert verdict != RlsVerdict.PROVEN
        assert overall != RlsVerdict.PROVEN


def test_attachments_capability_gating_and_p6_62_view_bit_symmetry() -> None:
    """Verify `attachments` enforces owner capability gating and `{1, 3, 5, 64, 128}` VIEW bit."""
    ws_q = "attachments.workspace_id = public.app_current_workspace_id()"
    sel_q = (
        f"({ws_q}) AND public.app_attachment_owner_has_capability("
        "attachments.workspace_id, attachments.owner_object_id, attachments.owner_object_type, "
        "1, false)"
    )
    ins_good_q = sel_q.replace(", 1, false)", ", 5, false)")
    upd_good_q = sel_q.replace(", 1, false)", ", 3, false)")
    del_good_q = sel_q.replace(", 1, false)", ", 64, true)")

    valid_att = _make_base_table(
        "attachments",
        policies=(
            RlsPolicyEntry(
                schema_name="public",
                table_name="attachments",
                policy_name="att_rest",
                permissive=False,
                roles=("public",),
                cmd="ALL",
                qual=ws_q,
                with_check=ws_q,
            ),
            RlsPolicyEntry(
                schema_name="public",
                table_name="attachments",
                policy_name="att_sel",
                permissive=True,
                roles=("kanban_app", "app_rls_reader"),
                cmd="SELECT",
                qual=sel_q,
                with_check=None,
            ),
            RlsPolicyEntry(
                schema_name="public",
                table_name="attachments",
                policy_name="att_ins",
                permissive=True,
                roles=("kanban_app",),
                cmd="INSERT",
                qual=None,
                with_check=ins_good_q,
            ),
            RlsPolicyEntry(
                schema_name="public",
                table_name="attachments",
                policy_name="att_upd",
                permissive=True,
                roles=("kanban_app",),
                cmd="UPDATE",
                qual=upd_good_q,
                with_check=upd_good_q,
            ),
            RlsPolicyEntry(
                schema_name="public",
                table_name="attachments",
                policy_name="att_del",
                permissive=True,
                roles=("kanban_app",),
                cmd="DELETE",
                qual=del_good_q,
                with_check=None,
            ),
        ),
    )
    assert _eval_single_table(valid_att)[1] == RlsVerdict.PROVEN

    # Missing VIEW bit (mask 4 instead of 5) -> LEAK!
    broken_sym_att = replace(
        valid_att,
        policies=(
            valid_att.policies[0],
            valid_att.policies[1],
            replace(valid_att.policies[2], with_check=sel_q.replace(", 1, false)", ", 4, false)")),
            valid_att.policies[3],
            valid_att.policies[4],
        ),
    )
    _, sym_verdict, sym_reasons = _eval_single_table(broken_sym_att)
    assert sym_verdict == RlsVerdict.LEAK
    assert any("VIEW-bit symmetry" in r for r in sym_reasons)

    # Permissive SELECT lacking app_attachment_owner_has_capability -> LEAK!
    widened_sel_att = replace(
        valid_att,
        policies=(
            valid_att.policies[0],
            replace(valid_att.policies[1], qual=ws_q),
            valid_att.policies[2],
            valid_att.policies[3],
            valid_att.policies[4],
        ),
    )
    assert _eval_single_table(widened_sel_att)[1] == RlsVerdict.LEAK


def test_six_roles_reader_write_privs_grandparent_partitions_views_and_secret_secdefs() -> None:
    """Verify 6-role invariants, reader write leaks, 3-level partitions, views, and secret RPCs."""
    assert len(AUDITED_DB_ROLES) == 6

    # 1. Role audit catches kb_auth_owner bypassrls & kanban_migrator superuser/host membership
    mutated_roles = tuple(
        replace(r, can_bypass_rls=True, member_of=("rogue_group",))
        if r.role_name == "kb_auth_owner"
        else (
            replace(r, is_superuser=True, member_of=("pg_read_server_files",))
            if r.role_name == "kanban_migrator"
            else r
        )
        for r in _clean_six_roles()
    )
    rep_bad_roles = evaluate_catalog_snapshot(
        RlsCatalogSnapshot(
            tables=(),
            roles=mutated_roles,
            security_definer_functions=(),
            views=(),
        )
    )
    assert rep_bad_roles.overall_verdict == RlsVerdict.LEAK
    assert len(rep_bad_roles.role_violations) >= 4

    # 2. app_rls_reader granted UPDATE on an otherwise-valid table -> LEAK!
    ws_q = "widgets.workspace_id = public.app_current_workspace_id()"
    valid_pols = (
        RlsPolicyEntry(
            "public",
            "widgets",
            "w_rest",
            permissive=False,
            roles=("public",),
            cmd="ALL",
            qual=ws_q,
            with_check=ws_q,
        ),
        RlsPolicyEntry(
            "public",
            "widgets",
            "w_perm",
            permissive=True,
            roles=("public",),
            cmd="ALL",
            qual=ws_q,
            with_check=ws_q,
        ),
    )
    reader_upd_tbl = _make_base_table(
        "widgets",
        app_rls_reader_privileges=("SELECT", "UPDATE"),
        policies=valid_pols,
    )
    _, rdr_verdict, rdr_reasons = _eval_single_table(reader_upd_tbl)
    assert rdr_verdict == RlsVerdict.LEAK
    assert any("app_rls_reader holds forbidden write privilege" in r for r in rdr_reasons)

    # 3. kanban_relay granted SELECT without restrictive workspace coverage -> LEAK!
    relay_tbl = _make_base_table(
        "relay_outbox",
        kanban_app_privileges=(),
        app_rls_reader_privileges=(),
        kanban_relay_privileges=("SELECT",),
        policies=(
            RlsPolicyEntry(
                "public",
                "relay_outbox",
                "r_perm",
                permissive=True,
                roles=("kanban_relay",),
                cmd="SELECT",
                qual="true",
                with_check=None,
            ),
        ),
    )
    assert _eval_single_table(relay_tbl)[1] == RlsVerdict.LEAK

    # 4. Grandparent 3-level partition inheritance (root -> mid_part -> leaf_part)
    root_q = "part_root.workspace_id = public.app_current_workspace_id()"
    root_tbl = replace(
        _make_base_table(
            "part_root",
            policies=(
                RlsPolicyEntry(
                    "public",
                    "part_root",
                    "pr_rest",
                    permissive=False,
                    roles=("public",),
                    cmd="ALL",
                    qual=root_q,
                    with_check=root_q,
                ),
                RlsPolicyEntry(
                    "public",
                    "part_root",
                    "pr_perm",
                    permissive=True,
                    roles=("public",),
                    cmd="ALL",
                    qual=root_q,
                    with_check=root_q,
                ),
            ),
        ),
        relkind="p",
    )
    mid_tbl = replace(
        _make_base_table("part_mid", policies=()),
        relkind="p",
        is_partition=True,
        parent_table="part_root",
    )
    leaf_tbl = replace(
        _make_base_table("part_leaf", policies=()),
        is_partition=True,
        parent_table="part_mid",
    )
    overall_gp, leaf_verdict, _ = _eval_single_table(leaf_tbl, extra_tables=(root_tbl, mid_tbl))
    assert overall_gp == RlsVerdict.PROVEN
    assert leaf_verdict == RlsVerdict.PROVEN

    # Missing FORCE RLS on intermediate partition, ghost parent, or cycle -> LEAK / non-PROVEN!
    mid_no_force = replace(mid_tbl, force_row_security=False)
    bad_gp_overall, bad_gp_leaf, _ = _eval_single_table(
        leaf_tbl, extra_tables=(root_tbl, mid_no_force)
    )
    assert bad_gp_overall == RlsVerdict.LEAK
    assert bad_gp_leaf != RlsVerdict.PROVEN
    orphan_part = replace(leaf_tbl, parent_table="nonexistent_parent")
    assert _eval_single_table(orphan_part)[1] != RlsVerdict.PROVEN
    cyc_a = replace(mid_tbl, table_name="cyc_a", parent_table="cyc_b")
    cyc_b = replace(mid_tbl, table_name="cyc_b", parent_table="cyc_a")
    assert _eval_single_table(cyc_a, extra_tables=(cyc_b,))[1] != RlsVerdict.PROVEN

    # 5. Materialized view (relkind == 'm') accessible to app -> LEAK even if security_invoker=True
    matview_rep = evaluate_catalog_snapshot(
        RlsCatalogSnapshot(
            tables=(),
            roles=_clean_six_roles(),
            security_definer_functions=(),
            views=(
                RlsExposedViewSnapshot(
                    schema_name="public",
                    view_name="mv_exposed",
                    owner_role="kanban_migrator",
                    owner_bypasses_rls=True,
                    security_invoker=True,
                    app_accessible=True,
                    relkind="m",
                ),
            ),
        )
    )
    assert matview_rep.overall_verdict == RlsVerdict.LEAK
    assert any(
        "exposed materialized view bypasses RLS" in v for v in matview_rep.exposed_view_violations
    )

    # 6. Secret-returning SECURITY DEFINER RPC granted to app_rls_reader or unguarded kanban_app
    secdef_reader_secret = SecurityDefinerFuncSnapshot(
        schema_name="kb_auth",
        func_name="leak_decoy_salt_to_reader",
        identity_args="",
        owner_role="kb_auth_owner",
        is_trigger=False,
        proconfig=("search_path=pg_catalog, public",),
        pinned_search_path=True,
        public_can_execute=False,
        execute_roles=("kanban_app", "app_rls_reader"),
        return_columns=("id", "fake_env_decoy_salt"),
        secret_return_columns=("fake_env_decoy_salt",),
        prosrc_has_auth_guard=False,
    )
    secdef_unguarded_app = SecurityDefinerFuncSnapshot(
        schema_name="kb_auth",
        func_name="leak_api_secret_to_app",
        identity_args="",
        owner_role="kb_auth_owner",
        is_trigger=False,
        proconfig=("search_path=pg_catalog, public",),
        pinned_search_path=True,
        public_can_execute=False,
        execute_roles=("kanban_app",),
        return_columns=("client_secret",),
        secret_return_columns=("client_secret",),
        prosrc_has_auth_guard=False,
    )
    secdef_rep = evaluate_catalog_snapshot(
        RlsCatalogSnapshot(
            tables=(),
            roles=_clean_six_roles(),
            security_definer_functions=(
                secdef_reader_secret,
                secdef_unguarded_app,
                replace(secdef_unguarded_app, func_name="pub_secret", public_can_execute=True),
                replace(
                    secdef_unguarded_app,
                    func_name="guarded_secret",
                    prosrc_has_auth_guard=True,
                ),
            ),
            views=(),
        )
    )
    assert secdef_rep.overall_verdict == RlsVerdict.LEAK
    assert len(secdef_rep.secdef_violations) >= 4

    failed_probe_rep = RlsEquivalenceReport(
        overall_verdict=RlsVerdict.LEAK,
        all_proven=False,
        counts={"PROVEN": 0, "LEAK": 1, "POSSIBLE": 0, "UNKNOWN": 0, "EXEMPT": 0},
        role_violations=(),
        secdef_violations=(),
        exposed_view_violations=(),
        tables=(),
        equivalence_probes_executed=True,
        equivalence_probes=(
            RlsEquivalenceProbeResult(
                probe_name="synthetic_fail_probe",
                passed=False,
                sql_visible=True,
                python_has_view=False,
                detail="synthetic mismatch",
            ),
        ),
    )
    assert "❌ probe synthetic_fail_probe:" in failed_probe_rep.format_lines()


def test_catalog_inspector_boolean_reloption_and_secret_column_parsers() -> None:
    """Unit-test PG reloptions boolean spellings and secret return-column classification."""
    for true_opt in (
        ("security_invoker=true",),
        ("security_invoker=t",),
        ("security_invoker=on",),
        ("security_invoker=yes",),
        ("security_invoker=y",),
        ("security_invoker=1",),
        ('security_invoker="ON"',),
        ("check_option=cascaded", "security_invoker=true"),
    ):
        assert parse_security_invoker_reloption(true_opt) is True

    for false_or_bad_opt in (
        None,
        (),
        ("check_option=local",),
        ("security_invoker=false",),
        ("security_invoker=f",),
        ("security_invoker=off",),
        ("security_invoker=of",),
        ("security_invoker=no",),
        ("security_invoker=n",),
        ("security_invoker=0",),
        ("security_invoker=maybe",),
        ("security_invoker",),
        ("security_invoker=true", "security_invoker=off"),
        (123,),
    ):
        assert parse_security_invoker_reloption(false_or_bad_opt) is False

    cols = extract_function_return_columns(
        "TABLE(id smallint, fake_env_decoy_salt character varying, token_hash bytea, "
        "idempotency_key text, project_key text)",
        ("id", "fake_env_decoy_salt", "token_hash", "idempotency_key", "project_key"),
        ("o", "t", "t", "t", "t"),
    )
    assert "fake_env_decoy_salt" in cols
    assert "token_hash" in cols
    secret_cols = classify_secret_return_columns(cols, "SELECT * FROM system_settings")
    assert secret_cols == ("fake_env_decoy_salt", "token_hash")

    # Scalar function without TABLE(...) return signature still detected via prosrc secret column
    scalar_secrets = classify_secret_return_columns(
        (), "SELECT s.fake_env_decoy_salt FROM public.system_settings s WHERE s.id = 1"
    )
    assert scalar_secrets == ("fake_env_decoy_salt",)

    assert has_prosrc_auth_guard(
        "IF current_setting('app.aal_level', true)::int >= 2 THEN RETURN; END IF;"
    )
    assert has_prosrc_auth_guard(
        "v_msg := 'note -- not comment /* either ''ok'''; "
        'v_col := "col--name"; '
        "IF public.app_principal_is_active_server_admin(v_id) THEN RETURN; END IF;"
    )
    assert has_prosrc_auth_guard("SELECT * FROM public.system_settings") is False
    assert has_prosrc_auth_guard(None) is False
    assert (
        has_prosrc_auth_guard(
            "-- app_principal_is_active_server_admin(v_pid)\nSELECT * FROM public.system_settings;"
        )
        is False
    )
    assert (
        has_prosrc_auth_guard(
            "/* app_principal_is_active_server_admin(v_pid) */ SELECT * FROM system_settings;"
        )
        is False
    )
    assert (
        has_prosrc_auth_guard("/* outer /* app_has_object_capability(id, 1) */ end */ SELECT 1;")
        is False
    )
    assert has_prosrc_auth_guard("/* unclosed app_principal_has_role(NULL, ARRAY['SA'])") is False
    assert has_prosrc_auth_guard("SELECT 'unterminated app_principal_has_role('") is False
    assert (
        has_prosrc_auth_guard("RAISE NOTICE 'app_principal_is_active_server_admin(x)'; SELECT 1;")
        is False
    )
    assert (
        has_prosrc_auth_guard("DECLARE v_can_read_decoy_salt BOOLEAN := TRUE; BEGIN SELECT 1; END;")
        is False
    )


@pytest.mark.asyncio
async def test_live_pg16_catalog_and_extended_savepoint_probes_all_proven(
    db_session: AsyncSession,
) -> None:
    """Verify live PG16 catalog (post-p6_69) and all 12+ SAVEPOINT probes return PROVEN."""
    snapshot = await inspect_rls_catalog(db_session)
    assert {r.role_name for r in snapshot.roles} == set(AUDITED_DB_ROLES)

    sys_get = next(
        f
        for f in snapshot.security_definer_functions
        if f.schema_name == "kb_auth" and f.func_name == "system_settings_get"
    )
    assert "fake_env_decoy_salt" in sys_get.secret_return_columns
    assert sys_get.prosrc_has_auth_guard is True
    assert "kanban_app" in sys_get.execute_roles

    sys_upsert = next(
        f
        for f in snapshot.security_definer_functions
        if f.schema_name == "kb_auth" and f.func_name == "system_settings_upsert"
    )
    assert "app_rls_reader" not in sys_upsert.execute_roles
    assert "kanban_relay" not in sys_upsert.execute_roles
    assert sys_upsert.prosrc_has_auth_guard is True

    report = await verify_rls_catalog_equivalence(db_session, run_equivalence_probes=True)
    assert report.overall_verdict == RlsVerdict.PROVEN
    assert report.all_proven is True
    assert report.role_violations == ()
    assert report.secdef_violations == ()
    assert report.exposed_view_violations == ()

    probe_names = {p.probe_name for p in report.equivalence_probes}
    assert {
        "attachments_owner_capability_and_deny_parity",
        "obo_empty_token_scopes_fail_closed",
        "unknown_token_scope_fail_closed",
        "malformed_rls_guc_casts_fail_closed",
        "system_settings_decoy_salt_aal2_and_reader_redaction",
    }.issubset(probe_names)
    assert all(p.passed for p in report.equivalence_probes)


def test_live_drt_canonical_and_extended_13_oracles_zero_mismatches() -> None:
    """Run all 8 canonical and all 5 extended live DRT oracles (13 * 256 samples) with 0 drift."""
    oracles = get_builtin_drt_oracles()
    assert len(oracles) == 13
    assert set(EXTENDED_DRT_ORACLE_IDS).issubset(oracles.keys())

    dag = build_canonical_lemma_dag()
    canon_report = run_drt_suite(dag, seed=DEFAULT_DRT_SEED, samples_per_lemma=256)
    assert canon_report.all_passed is True
    assert canon_report.total_samples_checked == 8 * 256
    assert all(r.mismatch is None for r in canon_report.results)

    ext_specs = build_extended_drt_specs()
    assert len(ext_specs) == 5
    ext_report = run_extended_drt_suite(dag, seed=DEFAULT_DRT_SEED, samples_per_lemma=256)
    assert ext_report.all_passed is True
    assert len(ext_report.results) == 13
    assert ext_report.total_samples_checked == 13 * 256
    assert all(r.mismatch is None for r in ext_report.results)


def test_multi_coordinate_2d_pair_shrinking_and_live_oracle_mutation_detection() -> None:
    """Verify 2D coupled pair shrinking escapes 1D diagonal traps and catches defective oracles."""
    # 1. Diagonal equality trap: 1D shrinking alone stalls at (19, 19, 14) on coords 0 & 1!
    shrunk_diag = shrink_drt_vector(
        (19, 19, 14),
        lambda v: not (v[0] == v[1] and v[0] >= 1),
    )
    assert shrunk_diag == (1, 1, 0)

    # 2. Full zero-origin diagonal trap shrinks (17, 17) -> (0, 0)
    shrunk_zero_diag = shrink_drt_vector((17, 17), lambda v: v[0] != v[1])
    assert shrunk_zero_diag == (0, 0)

    # 3. Non-equal bitwise overlap trap shrinks (14, 10) -> minimal shared bit
    shrunk_bits = shrink_drt_vector((14, 10), lambda v: (v[0] & v[1]) == 0)
    assert shrunk_bits[0] & shrunk_bits[1] != 0
    assert sum(shrunk_bits) < 24

    # 4. Defective script_depth_guard oracle that fails to block depth >= 1 -> caught & shrunk!
    dag = build_canonical_lemma_dag()

    def _defective_depth_oracle(
        spec: LemmaSpec, vec: tuple[int, ...]
    ) -> tuple[dict[str, AssignmentValue], bool]:
        depth_val, dup_i, nondigit_i, path_idx = vec
        # Bug: never blocks protected script/MCP requests even when depth >= 1 or malformed!
        env: dict[str, AssignmentValue] = {
            "inbound_depth": depth_val,
            "dup_hdr": bool(dup_i),
            "nondigit_hdr": bool(nondigit_i),
            "targets_script_or_mcp": path_idx >= 2,
            "blocked_409": False,
        }
        return env, all(bool(eval_expr(a, env)) for a in spec.assumptions) and bool(
            eval_expr(spec.obligation, env)
        )

    custom_oracles = {
        "script_depth_guard": DrtOracleSpec(
            oracle_id="script_depth_guard",
            bounds=(15, 1, 1, 8),
            evaluate=_defective_depth_oracle,
        )
    }
    failing_rep = run_drt_suite(dag, samples_per_lemma=64, oracle_overrides=custom_oracles)
    assert failing_rep.all_passed is False
    depth_res = next(r for r in failing_rep.results if r.oracle_id == "script_depth_guard")
    assert depth_res.passed is False
    assert depth_res.mismatch is not None
    assert sum(depth_res.mismatch.shrunk_vector) <= sum(depth_res.mismatch.original_vector)

    # 5. Defective extended verification_proof oracle -> caught!
    p_valid = BoolVar("p_valid")
    p_acc = BoolVar("p_acc")
    mini_dag = LemmaDAG(
        (
            LemmaSpec(
                lemma_id="TEST_BAD_PROOF_ORACLE",
                tier=LemmaTier.REUSE,
                domain=LemmaDomain.OBJECT_GRAPH_LEDGER,
                title="Bad proof oracle test",
                description="Detects false acceptance on invalid proof input",
                assumptions=(SymIff(p_acc, p_valid),),
                obligation=SymImplies(SymNot(p_valid), SymNot(p_acc)),
                drt_oracle_id="bad_proof",
            ),
        )
    )
    bad_proof_rep = run_drt_suite(
        mini_dag,
        samples_per_lemma=16,
        oracle_overrides={
            "bad_proof": DrtOracleSpec(
                oracle_id="bad_proof",
                bounds=(3, 3),
                evaluate=lambda _s, v: (
                    {"p_valid": v == (0, 0), "p_acc": True},
                    v == (0, 0),
                ),
            )
        },
    )
    assert bad_proof_rep.all_passed is False
    assert bad_proof_rep.results[0].mismatch is not None
    assert bad_proof_rep.results[0].mismatch.shrunk_vector in ((0, 1), (1, 0))
