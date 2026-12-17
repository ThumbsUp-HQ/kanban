"""Unit tests for QF_BV AST, ROBDD prover, SMT-LIB2 exporter, and unified primitives."""

from __future__ import annotations

import ast as py_ast
import uuid
from dataclasses import dataclass
from pathlib import Path
from typing import Any

import pytest

from kanban.api.problems import ProblemException
from kanban.security.boundary import CredentialBoundary as KanbanCredentialBoundary
from kanban.security.lemmas import (
    MIN_NODES_FOR_CV_GATE,
    BitVecConst,
    BitVecVar,
    BoolConst,
    BoolVar,
    Capability,
    CredentialBoundary,
    EmptyCapabilitySet,
    EntityVar,
    EnumVar,
    FiniteDomainProver,
    FinSetVar,
    LemmaDomain,
    LemmaSpec,
    LemmaTier,
    MutationCanary,
    MutationCanarySurvivedError,
    ProofVerdict,
    SymAnd,
    SymBitAnd,
    SymBitNot,
    SymBitOr,
    SymEq,
    SymIff,
    SymImplies,
    SymInSet,
    SymNot,
    SymOr,
    SymSubmask,
    SymSubset,
    SymUle,
    SymUlt,
    build_canonical_lemma_dag,
    capabilities_to_names,
    collect_variables,
    domain_constraints_for_vars,
    enum_const,
    eval_expr,
    export_catalog_smt2,
    export_lemma_smt2,
    expr_to_smt2,
    finset_const,
    get_required_tool_capability,
    parse_token_scope_mask,
    sym_and,
    sym_or,
)
from kanban.security.lemmas.primitives import (
    SURFACE_ALLOWED_SCOPES as PRIMITIVES_SURFACE_SCOPES,
)
from kanban.security.lemmas.primitives import (
    apply_explicit_deny_mask,
    as_uuid_or_none,
    compute_effective_capabilities,
    evaluate_issue_lease_fencing,
    evaluate_s132_cache_partition,
    evaluate_s132_principal_separation,
    lookup_s132_approver_tier,
)
from kanban.security.mcp_keys import SURFACE_ALLOWED_SCOPES
from kanban.security.permissions import Capability as PermissionsCapability


class _FakeUrl:
    def __init__(self, path: str) -> None:
        self.path = path


class _FakeRequest:
    def __init__(self, method: str, path: str, client_ip: str | None = None) -> None:
        self.method = method
        self.url = _FakeUrl(path)
        self.scope: dict[str, Any] = {
            "type": "http",
            "headers": [],
            "client": (client_ip, 44321) if client_ip is not None else None,
        }


@dataclass(frozen=True)
class _FakeIntrospection:
    scope_tier: str | None = "project"
    surface: str | None = "admin"
    token_kind: str | None = "api_key"
    workspace_id: uuid.UUID | str | None = None
    project_id: uuid.UUID | str | None = None
    capability_mask: int | None = None
    allowed_tools: tuple[str, ...] | None = ("search_tickets",)
    allowed_cidrs: list[str] | None = None
    execution_id: uuid.UUID | None = None
    allowed_workspace_ids: tuple[str, ...] | None = None
    allowed_project_ids: tuple[str, ...] | None = None
    allowed_projects: tuple[str, ...] | None = None
    allowed_project_keys: tuple[str, ...] | None = None


def test_zero_database_and_zero_mcp_imports_in_lemmas_package() -> None:
    """Verify kanban/security/lemmas/ has zero database or mcp module imports."""
    lemmas_dir = Path(__file__).resolve().parents[3] / "security" / "lemmas"
    py_files = sorted(lemmas_dir.glob("*.py"))
    assert len(py_files) >= 8

    for py_file in py_files:
        tree = py_ast.parse(py_file.read_text(encoding="utf-8"), filename=str(py_file))
        for node in py_ast.walk(tree):
            if isinstance(node, py_ast.Import):
                for alias in node.names:
                    root_pkg = alias.name.split(".")[0]
                    assert root_pkg not in {"database", "mcp"}, f"{py_file.name}: {alias.name}"
            elif isinstance(node, py_ast.ImportFrom) and node.module is not None:
                root_pkg = node.module.split(".")[0]
                assert root_pkg not in {"database", "mcp"}, f"{py_file.name}: {node.module}"


def test_unified_credential_boundary_identity_and_cidr_fail_closed() -> None:
    """Verify single CredentialBoundary class across kanban modules with fail-closed CIDR."""
    assert CredentialBoundary is KanbanCredentialBoundary
    assert Capability is PermissionsCapability
    assert SURFACE_ALLOWED_SCOPES is PRIMITIVES_SURFACE_SCOPES

    unrestricted = CredentialBoundary(allowed_cidrs=())
    assert unrestricted.allows_ip(None) is True
    assert unrestricted.allows_ip("") is True
    assert unrestricted.allows_ip("203.0.113.9") is True

    cidr_bound = CredentialBoundary(allowed_cidrs=["10.20.0.0/16", "2001:db8::/32"])
    assert cidr_bound.allows_ip(None) is False
    assert cidr_bound.allows_ip("") is False
    assert cidr_bound.allows_ip("   ") is False
    assert cidr_bound.allows_ip("not-an-ip-address") is False
    assert cidr_bound.allows_ip("10.20.4.19") is True
    assert cidr_bound.allows_ip("2001:db8::cafe") is True
    assert cidr_bound.allows_ip("2001:db8::/64") is True
    assert cidr_bound.allows_ip("10.20.1.0/24") is True
    assert cidr_bound.allows_ip("192.168.1.50") is False

    host128_bound = CredentialBoundary(allowed_cidrs=["::1/128", "2001:db8:1:2::/128"])
    assert host128_bound.allows_ip("::1") is True
    assert host128_bound.allows_ip("2001:db8:1:2::") is True
    assert host128_bound.allows_ip("2001:db8:1:2::beef") is False
    assert host128_bound.allows_ip("2001:db8:1:2::/64") is False
    host128_bound.validate_request(_FakeRequest("GET", "/api/v1/docs", client_ip="::1"))  # type: ignore[arg-type]
    with pytest.raises(ProblemException) as exc_v6_host:
        host128_bound.validate_request(
            _FakeRequest("GET", "/api/v1/docs", client_ip="2001:db8:1:2::beef")  # type: ignore[arg-type]
        )
    assert exc_v6_host.value.code == "CIDR_NOT_ALLOWED"


def test_credential_boundary_normalization_and_allowlists() -> None:
    """Verify CredentialBoundary normalization, allowlist predicates, and capabilities."""
    ws_id = uuid.uuid4()
    proj_id = uuid.uuid4()
    other_ws = uuid.uuid4()
    other_proj = uuid.uuid4()

    bnd = CredentialBoundary(
        scope_tier="server",
        surface="docs",
        workspace_allowlist=[str(ws_id)],
        project_allowlist=[str(proj_id)],
        capability_mask=int(Capability.VIEW | Capability.EDIT),
        allowed_tools=["read_doc"],
        allowed_cidrs=["127.0.0.1/32"],
        project_key_allowlist=[" kan ", ""],
    )
    assert bnd.scope_tier == "global"
    assert bnd.workspace_allowlist == frozenset({ws_id})
    assert bnd.project_allowlist == frozenset({proj_id})
    assert bnd.project_key_allowlist == frozenset({"KAN"})
    assert bnd.allowed_tools == frozenset({"read_doc"})
    assert bnd.allowed_cidrs == ("127.0.0.1/32",)

    assert bnd.allows_workspace(None) is True
    assert bnd.allows_workspace("invalid-uuid") is False
    assert bnd.allows_workspace(ws_id) is True
    assert bnd.allows_workspace(other_ws) is False

    assert bnd.allows_project(None) is True
    assert bnd.allows_project(proj_id) is True
    assert bnd.allows_project(other_proj) is False
    assert bnd.allows_project("kan") is True
    assert bnd.allows_project("OTHER") is False
    assert bnd.allows_project_key(None) is True
    assert bnd.allows_project_key("   ") is False

    ephem = CredentialBoundary(scope_tier="ephemeral", project_allowlist=frozenset({proj_id}))
    assert ephem.allows_project_key("ANY") is True
    proj_only_uuid = CredentialBoundary(
        scope_tier="project", project_allowlist=frozenset({proj_id})
    )
    assert proj_only_uuid.allows_project_key("ANY") is False
    empty_proj = CredentialBoundary(scope_tier="project")
    assert empty_proj.allows_project(other_proj) is False
    assert empty_proj.allows_project_key("ANY") is False
    global_empty = CredentialBoundary(scope_tier="global")
    assert global_empty.allows_workspace(other_ws) is True

    # Effective capabilities across int, set[Capability], set[str], empty, and passthrough
    assert bnd.effective_capabilities(Capability.ALL) == (Capability.VIEW | Capability.EDIT)
    assert bnd.effective_capabilities(set()) == frozenset()
    assert bnd.effective_capabilities({Capability.VIEW, Capability.DELETE}) == frozenset(
        {Capability.VIEW}
    )
    assert bnd.effective_capabilities(["view", "delete"]) == frozenset({"VIEW"})
    sentinel = object()
    assert bnd.effective_capabilities(sentinel) is sentinel


def test_credential_boundary_request_validation_and_introspection() -> None:
    """Verify CredentialBoundary.validate_request and from_introspection branches."""
    ws_id = uuid.uuid4()
    proj_id = uuid.uuid4()
    other_ws = uuid.uuid4()
    other_proj = uuid.uuid4()

    bnd = CredentialBoundary(
        scope_tier="workspace",
        surface="docs",
        workspace_allowlist=frozenset({ws_id}),
        allowed_cidrs=("127.0.0.1/32",),
    )

    with pytest.raises(ProblemException) as exc_cidr:
        bnd.validate_request(_FakeRequest("GET", "/api/v1/docs", client_ip=None))  # type: ignore[arg-type]
    assert exc_cidr.value.code == "CIDR_NOT_ALLOWED"

    with pytest.raises(ProblemException) as exc_ws:
        bnd.validate_request(
            _FakeRequest("GET", "/api/v1/docs", client_ip="127.0.0.1"),  # type: ignore[arg-type]
            workspace_id=other_ws,
        )
    assert exc_ws.value.code == "CREDENTIAL_SCOPE_VIOLATION"

    with pytest.raises(ProblemException) as exc_admin:
        bnd.validate_request(_FakeRequest("GET", "/api/v1/admin/users", client_ip="127.0.0.1"))  # type: ignore[arg-type]
    assert exc_admin.value.code == "AAL2_REQUIRED"

    with pytest.raises(ProblemException) as exc_docs:
        bnd.validate_request(_FakeRequest("POST", "/api/v1/issues", client_ip="127.0.0.1"))  # type: ignore[arg-type]
    assert exc_docs.value.code == "INSUFFICIENT_SCOPE"

    bnd.validate_request(
        _FakeRequest("POST", "/api/v1/docs/123", client_ip="127.0.0.1"),  # type: ignore[arg-type]
        workspace_id=ws_id,
    )

    intro = _FakeIntrospection(
        scope_tier="server",
        surface="admin",
        token_kind="api_key",  # noqa: S106
        workspace_id=ws_id,
        project_id=proj_id,
        allowed_workspace_ids=(str(other_ws),),
        allowed_projects=(str(other_proj), "not-a-uuid"),
        allowed_project_keys=("kan",),
    )
    from_intro = CredentialBoundary.from_introspection(intro)
    assert from_intro.scope_tier == "global"
    assert from_intro.has_aal2_provenance is True
    assert other_ws in from_intro.workspace_allowlist
    assert proj_id in from_intro.project_allowlist
    assert other_proj in from_intro.project_allowlist
    assert from_intro.project_key_allowlist == frozenset({"KAN"})

    fallback_intro = _FakeIntrospection(
        scope_tier="custom_unknown",
        surface="unknown_surface",
        token_kind="oauth",  # noqa: S106
        workspace_id=ws_id,
        allowed_project_ids=(str(proj_id),),
    )
    fb_bnd = CredentialBoundary.from_introspection(fallback_intro)
    assert fb_bnd.scope_tier == "workspace"
    assert fb_bnd.surface == "agent"
    assert fb_bnd.has_aal2_provenance is False
    assert fb_bnd.workspace_allowlist == frozenset()
    assert proj_id in fb_bnd.project_allowlist

    ws_intro = _FakeIntrospection(
        scope_tier="workspace",
        surface="agent",
        token_kind="oauth",  # noqa: S106
        workspace_id=ws_id,
    )
    ws_bnd = CredentialBoundary.from_introspection(ws_intro)
    assert ws_id in ws_bnd.workspace_allowlist

    eph_bnd = CredentialBoundary.from_introspection(
        _FakeIntrospection(scope_tier="ephemeral", surface="agent", token_kind="ephemeral")  # noqa: S106
    )
    val_bnd = CredentialBoundary.from_introspection(
        _FakeIntrospection(scope_tier="validation", surface="agent", token_kind="validation")  # noqa: S106
    )
    assert eph_bnd.scope_tier == "ephemeral"
    assert val_bnd.scope_tier == "validation"


def test_primitives_helpers_and_empty_capability_set() -> None:
    """Verify pure policy helper functions in kanban.security.lemmas.primitives."""
    assert parse_token_scope_mask(()) == Capability.NONE
    assert parse_token_scope_mask(("session",)) == Capability.ALL
    assert parse_token_scope_mask(("docs:read",)) == int(Capability.VIEW)
    assert parse_token_scope_mask(("unknown:scope",)) == 0
    assert capabilities_to_names(Capability.VIEW | Capability.ADMIN) == ["VIEW", "ADMIN"]

    assert get_required_tool_capability("search_tickets") == Capability.VIEW
    assert get_required_tool_capability("admin_tool", action="delete_user") == Capability.DELETE
    assert get_required_tool_capability("admin_tool", action="create_card") == Capability.ADMIN
    assert get_required_tool_capability("unmapped_tool", action=None) == Capability.ADMIN

    assert lookup_s132_approver_tier("PROJECT", "INVOKING_USER") == (True, None)
    assert lookup_s132_approver_tier("SERVER", "SERVER_ADMIN_SP") == (True, "SERVER_ADMIN_DUAL")
    assert lookup_s132_approver_tier("INVALID", "MODE") == (False, None)

    assert evaluate_s132_cache_partition("SERVER", "SERVER_ADMIN_SP", b"abc") == (False, b"")
    assert evaluate_s132_cache_partition("PROJECT", "PROJECT_ADMIN_SP", b"abc") == (True, b"")
    assert evaluate_s132_cache_partition("PROJECT", "INVOKING_USER", b"abc") == (True, b"abc")

    assert apply_explicit_deny_mask(0b0011, 0b0010) == Capability(0b0001)
    assert evaluate_s132_principal_separation(
        None, requester_id="u1", primary_approver_id=None
    ) == (True, None)
    assert evaluate_s132_principal_separation(
        "PROJECT_ADMIN", requester_id="u1", primary_approver_id=None
    ) == (False, "PRIMARY_APPROVER_MISSING")
    assert evaluate_s132_principal_separation(
        "PROJECT_ADMIN", requester_id="u1", primary_approver_id="u1"
    ) == (False, "SELF_APPROVAL_FORBIDDEN")
    assert evaluate_s132_principal_separation(
        "SERVER_ADMIN_DUAL",
        requester_id="u1",
        primary_approver_id="u2",
        secondary_approver_id="u2",
    ) == (False, "DUAL_CONTROL_DISTINCT_APPROVER_REQUIRED")
    assert evaluate_s132_principal_separation(
        "SERVER_ADMIN_DUAL",
        requester_id="u1",
        primary_approver_id="u2",
        secondary_approver_id="u3",
    ) == (True, None)

    assert evaluate_issue_lease_fencing(
        current_fencing_token=3,
        presented_fencing_token=2,
        lease_active=False,
        lease_holder_id=None,
        caller_id="u1",
    ) == (False, "FENCING_TOKEN_STALE")
    assert evaluate_issue_lease_fencing(
        current_fencing_token=3,
        presented_fencing_token=5,
        lease_active=True,
        lease_holder_id="u2",
        caller_id="u1",
    ) == (False, "LEASE_HELD")
    assert evaluate_issue_lease_fencing(
        current_fencing_token=3,
        presented_fencing_token=5,
        lease_active=True,
        lease_holder_id="u2",
        caller_id="u1",
        admin_override=True,
    ) == (True, None)

    uid = uuid.uuid4()
    assert as_uuid_or_none(None) is None
    assert as_uuid_or_none(uid) == uid
    assert as_uuid_or_none(str(uid)) == uid
    assert as_uuid_or_none("bad-uuid") is None

    empty = EmptyCapabilitySet()
    assert int(empty) == 0
    assert hash(empty) == hash(frozenset())
    assert empty == 0
    assert empty == Capability.NONE
    assert empty == frozenset()
    assert empty != Capability.VIEW

    assert compute_effective_capabilities([Capability.VIEW], caller=None) == frozenset(
        {Capability.VIEW}
    )
    assert compute_effective_capabilities(Capability.VIEW, caller=None) == Capability.VIEW

    @dataclass
    class _CallerHolder:
        credential_boundary: CredentialBoundary

    swapped_fn: Any = compute_effective_capabilities
    holder = _CallerHolder(CredentialBoundary(capability_mask=int(Capability.VIEW)))
    assert swapped_fn(holder, Capability.ALL) == Capability.VIEW
    bad_allowlist_bnd = CredentialBoundary(workspace_allowlist=123, project_allowlist=None)
    assert bad_allowlist_bnd.workspace_allowlist == frozenset()
    assert bad_allowlist_bnd.project_allowlist == frozenset()


def test_ast_variable_type_validation() -> None:
    """Verify AST variable and constant domain validation guards."""
    with pytest.raises(ValueError, match="Invalid symbolic variable identifier"):
        BoolVar("1bad-name")
    with pytest.raises(TypeError, match="BoolConst requires bool"):
        BoolConst(1)  # type: ignore[arg-type]
    with pytest.raises(ValueError, match="Bitvector width"):
        BitVecVar("x", width=0)
    with pytest.raises(ValueError, match="Bitvector width"):
        BitVecVar("x", width=True)
    with pytest.raises(ValueError, match="Bitvector width"):
        BitVecConst(0, width=99)
    with pytest.raises(ValueError, match="out of range"):
        BitVecConst(16, width=4)
    with pytest.raises(ValueError, match=">= 2 distinct choices"):
        EnumVar("e", ("ONLY_ONE",))
    with pytest.raises(ValueError, match="Unknown enum choice"):
        EnumVar("e", ("A", "B")).index_of("C")
    with pytest.raises(ValueError, match="EntityVar universe"):
        EntityVar("ent", universe=1)
    with pytest.raises(ValueError, match="FinSetVar universe"):
        FinSetVar("fs", universe=17)

    assert finset_const((0, 2), universe=4) == BitVecConst(0b0101, width=4)
    with pytest.raises(ValueError, match="outside universe"):
        finset_const((4,), universe=4)


def test_ast_operator_type_validation() -> None:
    """Verify AST sort and width validation guards across boolean and bitvector operators."""
    fs4 = FinSetVar("fs4", universe=4)
    bv4 = BitVecVar("bv4", width=4)
    bv8 = BitVecVar("bv8", width=8)
    bflag = BoolVar("bflag")

    with pytest.raises(TypeError, match="requires boolean expression"):
        SymNot(bv4)
    with pytest.raises(ValueError, match="at least one"):
        SymAnd(())
    with pytest.raises(TypeError, match="requires boolean expression"):
        SymAnd((bflag, bv4))
    with pytest.raises(ValueError, match="at least one"):
        SymOr(())
    with pytest.raises(TypeError, match="requires boolean expression"):
        SymOr((bv4,))
    with pytest.raises(TypeError, match="requires boolean expression"):
        SymImplies(bv4, bflag)
    with pytest.raises(TypeError, match="requires boolean expression"):
        SymIff(bflag, bv4)
    with pytest.raises(TypeError, match="sort/width mismatch"):
        SymEq(bflag, bv4)
    with pytest.raises(TypeError, match="sort/width mismatch"):
        SymEq(bv4, bv8)
    with pytest.raises(TypeError, match="bitvector operands"):
        SymBitAnd(bflag, bv4)
    with pytest.raises(ValueError, match="width mismatch"):
        SymBitOr(bv4, bv8)
    with pytest.raises(TypeError, match="bitvector operand"):
        SymBitNot(bflag)
    with pytest.raises(ValueError, match="width mismatch"):
        SymSubmask(bv4, bv8)
    with pytest.raises(TypeError, match="bitvector operands"):
        SymSubset(bflag, bv4)
    with pytest.raises(ValueError, match="width mismatch"):
        SymUlt(bv4, bv8)
    with pytest.raises(TypeError, match="bitvector operands"):
        SymUle(bflag, bv4)
    with pytest.raises(TypeError, match="bitvector element"):
        SymInSet(bflag, fs4)
    with pytest.raises(ValueError, match="width mismatch"):
        SymInSet(bv8, fs4)


def test_ast_flattening_concrete_evaluation_and_spec_guards() -> None:
    """Verify sym_and/sym_or flattening, eval_expr, and LemmaSpec/Canary guards."""
    bv4 = BitVecVar("bv4", width=4)
    bflag = BoolVar("bflag")
    fs4 = FinSetVar("fs4", universe=4)

    # sym_and / sym_or flattening and identity elements
    assert sym_and() == BoolConst(value=True)
    assert sym_and(bflag) == bflag
    assert sym_or() == BoolConst(value=False)
    assert sym_or(bflag) == bflag
    flat_and = sym_and(SymAnd((bflag, BoolConst(value=True))), BoolVar("b2"))
    assert isinstance(flat_and, SymAnd)
    assert len(flat_and.operands) == 2
    flat_or = sym_or(SymOr((bflag, BoolConst(value=False))), BoolVar("b2"))
    assert isinstance(flat_or, SymOr)
    assert len(flat_or.operands) == 2

    # Conflicting variable declaration detection
    with pytest.raises(ValueError, match="Conflicting variable declarations"):
        collect_variables(SymEq(BitVecVar("dup", width=4), BitVecConst(1, 4)), BoolVar("dup"))

    # Concrete evaluation across all variable representations and operators
    ev_enum = EnumVar("mode", ("READ", "WRITE", "ADMIN"))
    ev_ent = EntityVar("actor", universe=3)
    expr = sym_and(
        BoolConst(value=True),
        SymNot(BoolConst(value=False)),
        SymEq(bflag, BoolConst(value=True)),
        SymEq(SymBitNot(BitVecConst(0b0000, 4)), BitVecConst(0b1111, 4)),
        SymEq(SymBitOr(bv4, BitVecConst(0b0010, 4)), BitVecConst(0b0011, 4)),
        SymSubmask(bv4, BitVecConst(0b0111, 4)),
        SymSubset(bv4, BitVecConst(0b1111, 4)),
        SymUlt(bv4, BitVecConst(5, 4)),
        SymUle(bv4, BitVecConst(1, 4)),
        SymInSet(ev_ent, fs4),
        SymEq(ev_enum, enum_const(ev_enum, "WRITE")),
    )
    assert len(domain_constraints_for_vars(collect_variables(expr))) == 2
    assert (
        eval_expr(
            expr,
            {
                "bflag": True,
                "bv4": 1,
                "actor": "e2",
                "fs4": frozenset({1, 2}),
                "mode": "WRITE",
            },
        )
        is True
    )

    with pytest.raises(TypeError, match="Expected bool"):
        eval_expr(bflag, {"bflag": 1})
    with pytest.raises(TypeError, match="Expected integer/decoded value"):
        eval_expr(bv4, {"bv4": True})

    with pytest.raises(ValueError, match="requires defective_assumptions or defective_obligation"):
        MutationCanary(canary_id="BAD", description="empty canary")
    with pytest.raises(ValueError, match="must be non-empty"):
        LemmaSpec(
            lemma_id="",
            tier=LemmaTier.SOURCES,
            domain=LemmaDomain.AUTH_AAL2,
            title="t",
            description="d",
            assumptions=(),
            obligation=BoolConst(value=True),
        )


def test_prover_counterexample_vacuity_canary_survival_and_complexity_caps() -> None:
    """Verify ROBDD counterexample decoding, vacuity rejection, canary survival, and caps."""
    prover = FiniteDomainProver()

    # 1. Counterexample decoding across BoolVar, BitVecVar, EnumVar, EntityVar, FinSetVar
    b_var = BoolVar("flag")
    bv_var = BitVecVar("count", width=3)
    en_var = EnumVar("tier", ("LOW", "MID", "HIGH"))
    ent_var = EntityVar("user", universe=3)
    fs_var = FinSetVar("allowed", universe=3)
    falsifiable = LemmaSpec(
        lemma_id="TEST_CEX_DECODE",
        tier=LemmaTier.REUSE,
        domain=LemmaDomain.OBO_RBAC,
        title="Deliberately falsifiable spec",
        description="Checks typed counterexample extraction",
        assumptions=(
            b_var,
            SymEq(bv_var, BitVecConst(5, 3)),
            SymEq(en_var, enum_const(en_var, "HIGH")),
            SymInSet(ent_var, fs_var),
        ),
        obligation=SymNot(SymEq(ent_var, BitVecConst(1, 2))),
    )
    cex_res = prover.prove_lemma(falsifiable)
    assert cex_res.verdict == ProofVerdict.COUNTEREXAMPLE
    assert cex_res.counterexample is not None
    assignments = cex_res.counterexample.assignments
    assert assignments["flag"] is True
    assert assignments["count"] == 5
    assert assignments["tier"] == "HIGH"
    assert assignments["user"] == "e1"
    assert isinstance(assignments["allowed"], tuple)
    assert 1 in assignments["allowed"]
    serialized = cex_res.to_dict()
    assert serialized["verdict"] == "COUNTEREXAMPLE"
    assert serialized["counterexample"]["assignments"]["tier"] == "HIGH"

    # 2. Vacuous assumptions (x == 1 AND x == 0) MUST fail with VACUOUS_ASSUMPTIONS
    x_var = BitVecVar("x", width=4)
    vacuous = LemmaSpec(
        lemma_id="TEST_VACUOUS",
        tier=LemmaTier.SOURCES,
        domain=LemmaDomain.AUTH_AAL2,
        title="Contradictory assumptions",
        description="Must not pass as False => Anything",
        assumptions=(SymEq(x_var, BitVecConst(1, 4)), SymEq(x_var, BitVecConst(0, 4))),
        obligation=BoolConst(value=False),
    )
    vac_res = prover.prove_lemma(vacuous)
    assert vac_res.verdict == ProofVerdict.VACUOUS_ASSUMPTIONS
    assert vac_res.non_vacuous_witness is None

    # 3. Surviving tautological mutation canary MUST raise MutationCanarySurvivedError
    surviving_canary_spec = LemmaSpec(
        lemma_id="TEST_CANARY_SURVIVES",
        tier=LemmaTier.REUSE,
        domain=LemmaDomain.AUTH_AAL2,
        title="Canary survival detector",
        description="Raises when canary fails to falsify obligation",
        assumptions=(SymUle(x_var, BitVecConst(3, 4)),),
        obligation=SymUle(x_var, BitVecConst(7, 4)),
        mutation_canaries=(
            MutationCanary(
                canary_id="CAN_STILL_TRUE",
                description="Too weak mutant that still implies x <= 7",
                defective_assumptions=(SymUle(x_var, BitVecConst(5, 4)),),
                defective_obligation=SymUle(x_var, BitVecConst(7, 4)),
            ),
        ),
    )
    with pytest.raises(MutationCanarySurvivedError, match="CAN_STILL_TRUE"):
        prover.prove_lemma(surviving_canary_spec)

    # 4. Node cap exceeded -> COMPLEXITY_BUDGET_EXCEEDED
    tiny_prover = FiniteDomainProver(max_nodes_per_lemma=6)
    wide_a = BitVecVar("wide_a", width=8)
    wide_b = BitVecVar("wide_b", width=8)
    budget_spec = LemmaSpec(
        lemma_id="TEST_BUDGET_CAP",
        tier=LemmaTier.INVARIANT,
        domain=LemmaDomain.OBO_RBAC,
        title="Exceeds tiny 6-node arena",
        description="Triggers hard node cap cleanly",
        assumptions=(SymUle(wide_a, wide_b),),
        obligation=SymUle(wide_a, wide_b),
    )
    cap_res = tiny_prover.prove_lemma(budget_spec)
    assert cap_res.verdict == ProofVerdict.COMPLEXITY_BUDGET_EXCEEDED
    assert cap_res.complexity.stable is False

    # 5. Custom pathological non-interleaved bit order + custom_bit_order execution
    non_interleaved_order = [
        *(("wide_a", i) for i in range(8)),
        *(("wide_b", i) for i in range(8)),
    ]
    custom_ok = prover.prove_lemma(budget_spec, custom_bit_order=non_interleaved_order)
    assert custom_ok.verdict == ProofVerdict.PROVEN
    assert custom_ok.complexity.permutations_checked == 1
    assert custom_ok.complexity.max_bdd_nodes >= MIN_NODES_FOR_CV_GATE


def test_smt2_exporter_well_formed_qf_bv_scripts_across_full_catalog() -> None:
    """Verify SMT-LIB v2.6 QF_BV export across all AST operators and all 32 catalog lemmas."""
    # Exercise SymBitNot, SymBitOr, BoolConst, single-arg SymAnd/SymOr, and SymInSet
    b1 = BoolVar("b1")
    bv1 = BitVecVar("bv1", width=1)
    bv2 = BitVecVar("bv2", width=2)
    fs2 = FinSetVar("fs2", universe=2)
    synthetic = LemmaSpec(
        lemma_id="TEST_SMT2_OPERATORS",
        tier=LemmaTier.SOURCES,
        domain=LemmaDomain.AUTH_AAL2,
        title="Operator coverage",
        description="Covers all SMT-LIB2 translation branches",
        assumptions=(
            SymAnd((b1,)),
            SymOr((BoolConst(value=True),)),
            SymIff(b1, SymNot(BoolConst(value=False))),
            SymEq(SymBitNot(bv2), SymBitOr(bv2, BitVecConst(1, 2))),
            SymInSet(bv1, fs2),
        ),
        obligation=b1,
    )
    synthetic_smt = export_lemma_smt2(synthetic)
    assert "(bvnot bv2)" in synthetic_smt
    assert "(bvor bv2 (_ bv1 2))" in synthetic_smt
    assert "zero_extend 1" in expr_to_smt2(SymInSet(bv1, fs2))

    # Full 32-lemma canonical catalog export verification
    dag = build_canonical_lemma_dag()
    scripts = export_catalog_smt2(dag)
    assert len(scripts) == 32

    for lemma_id, script in scripts.items():
        spec = dag.get(lemma_id)
        variables = collect_variables(*spec.assumptions, spec.obligation)
        assert f"; Lemma ID: {lemma_id}\n" in script
        assert "(set-logic QF_BV)\n" in script
        assert script.endswith("(check-sat)\n(exit)\n")

        # Parentheses must be strictly balanced on every script
        depth = 0
        for ch in script:
            if ch == "(":
                depth += 1
            elif ch == ")":
                depth -= 1
            assert depth >= 0, f"Negative parenthesis depth in {lemma_id}"
        assert depth == 0, f"Unbalanced parentheses in {lemma_id}"

        # Every collected variable must be declared exactly once
        for var_name in variables:
            assert script.count(f"(declare-const {var_name} ") == 1
