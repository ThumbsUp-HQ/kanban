# Copyright 2026 Kanban Platform Contributors
# Apache-2.0 License. See LICENSE for details.
"""Wave C1 verification tests for AST, primitives, prover, catalog, DAG, and SMT-LIB2 (KAN-911).

Covers:
1. `ast.py`: SMT-LIB2 reserved keyword & leading-underscore/empty/non-ASCII rejection in
   `_validate_identifier`, strict bounds checking in `_resolve_bv_value` without silent
   bitmasking, and Hypothesis property-based tests.
2. `primitives.py`: retired `update_workpad` exclusion, complete 24-tool MCP capability
   mappings (9 agent + 3 docs + 12 admin), `0 <= capability_mask <= 255`, fail-closed
   empty-allowlist `ephemeral`/`validation` `allows_project` & `allows_project_key`,
   normalized segment-bounded `validate_request`, `minted_aal_level` gating of
   `has_aal2_provenance`, and Hypothesis property-based tests.
3. `types.py` & `dag.py`: `compute_spec_sha256` sensitivity to `drt_oracle_id` and
   `mutation_canaries`, `compute_reflected_constants_sha256` sensitivity across all 15
   constant tables/limits, and `LemmaDAG.prove_all(..., strict_expected_keys=True)`.
4. `prover.py` & `smt2.py`: `SymImplies` antecedent-trigger non-vacuity (`SAT(Assumptions
   AND Antecedent)`), full 8-permutation CV stability across all 4 tiers, consistent
   `reachable_node_count` reporting, accurate `permutations_checked` on mid-run budget
   exhaustion, `eval_expr` canary cross-verification, identifier validation/quoting,
   `pad == 0` `SymInSet` guard, Merkle headers, and companion `(push 1)/(check-sat)/(pop 1)`
   Z3 `sat` + `unsat` parity across all 39 canonical lemmas.
5. `catalog.py`: all 9 `[sources]` canaries + tightened obligations, exact 8-bit overflow-safe
   `next_seq == prev_seq + 1` (`_bv_succ_eq`), and `KAN-906` + `p6_60..p6_68` lemmas.
"""

from __future__ import annotations

import re
import shutil
import subprocess
import uuid
from dataclasses import dataclass, replace
from typing import Any, cast
from unittest.mock import patch

import pytest
from hypothesis import given, settings
from hypothesis import strategies as st

from kanban.api.problems import ProblemException
from kanban.security.lemmas import (
    MIN_NODES_FOR_CV_GATE,
    BitVecConst,
    BitVecVar,
    BoolConst,
    BoolVar,
    Capability,
    CredentialBoundary,
    EntityVar,
    EnumVar,
    FiniteDomainProver,
    FinSetVar,
    LemmaDAG,
    LemmaDAGError,
    LemmaDomain,
    LemmaSpec,
    LemmaTier,
    LemmaVerificationInternalError,
    MutationCanary,
    ProofVerdict,
    SymAnd,
    SymBitAnd,
    SymBitNot,
    SymBitOr,
    SymImplies,
    SymInSet,
    SymNot,
    SymSubmask,
    build_canonical_lemma_dag,
    compute_reflected_constants_sha256,
    compute_spec_sha256,
    eval_expr,
    export_catalog_smt2,
    export_lemma_smt2,
    expr_to_smt2,
    finset_const,
    get_canonical_lemma_specs,
    get_required_tool_capability,
    length_prefixed_bytes,
)
from kanban.security.lemmas import attenuation as attenuation_mod
from kanban.security.lemmas import primitives as primitives_mod
from kanban.security.lemmas import prover as prover_mod
from kanban.security.lemmas.ast import SMTLIB2_RESERVED_IDENTIFIERS
from kanban.security.lemmas.catalog import _bv_succ_eq
from kanban.security.lemmas.primitives import (
    MUTATING_SCOPED_TOOLS,
    TOOL_REQUIRED_CAPABILITIES,
)
from kanban.security.lemmas.smt2 import format_smt2_identifier

try:
    import z3
except ImportError:  # pragma: no cover
    z3 = None


class _MockUrl:
    def __init__(self, path: str) -> None:
        self.path = path


class _MockRequest:
    def __init__(self, method: str, path: str, client_ip: str | None = "127.0.0.1") -> None:
        self.method = method
        self.url = _MockUrl(path)
        self.scope: dict[str, Any] = {
            "type": "http",
            "headers": [],
            "client": (client_ip, 50123) if client_ip is not None else None,
        }


@dataclass(frozen=True)
class _IntrospectStub:
    scope_tier: str | None = "workspace"
    surface: str | None = "admin"
    token_kind: str | None = "api_key"
    workspace_id: uuid.UUID | str | None = None
    project_id: uuid.UUID | str | None = None
    capability_mask: int | None = 255
    allowed_tools: tuple[str, ...] | None = None
    allowed_cidrs: tuple[str, ...] | None = None
    execution_id: uuid.UUID | None = None
    allowed_project_keys: tuple[str, ...] | None = None
    minted_aal_level: Any = None
    aal_level: Any = None
    has_aal2_provenance: Any = None


# ---------------------------------------------------------------------------
# 1. ast.py: Identifier Validation, Strict Bounds, and Hypothesis Properties
# ---------------------------------------------------------------------------


def test_ast_rejects_smtlib2_reserved_keywords_and_malformed_identifiers() -> None:
    """Reject every SMT-LIB2 reserved word, empty string, leading underscore, and non-ASCII."""
    for reserved in sorted(SMTLIB2_RESERVED_IDENTIFIERS):
        with pytest.raises(ValueError, match="Invalid symbolic variable identifier"):
            BoolVar(reserved)
        with pytest.raises(ValueError, match="Invalid symbolic variable identifier"):
            BitVecVar(reserved, width=4)

    malformed_names: tuple[Any, ...] = (
        "",
        "_",
        "_leading",
        "__dunder",
        "0starts_with_digit",
        "has-hyphen",
        "has space",
        "pipe|char",
        "back\\slash",
        "newline\nx",
        "nul\x00x",
        "\u03b1_unicode",
        "x" * 129,
        None,
        42,
    )
    for bad in malformed_names:
        with pytest.raises(ValueError, match="Invalid symbolic variable identifier"):
            BoolVar(bad)


def test_ast_resolve_bv_value_strict_bounds_no_silent_bitmasking() -> None:
    """Reject out-of-range integers, invalid atoms, and booleans without silent bitmasking."""
    bv8 = BitVecVar("val8", width=8)
    assert eval_expr(bv8, {"val8": 0}) == 0
    assert eval_expr(bv8, {"val8": 255}) == 255
    for out_of_range in (-1, -256, 256, 512, 1 << 32):
        with pytest.raises(ValueError, match="out of range"):
            eval_expr(bv8, {"val8": out_of_range})
    for bad_type in (True, False, "12", (1,)):
        with pytest.raises(TypeError):
            eval_expr(bv8, {"val8": bad_type})

    ent = EntityVar("actor", universe=4)
    assert eval_expr(ent, {"actor": "e0"}) == 0
    assert eval_expr(ent, {"actor": "e3"}) == 3
    assert eval_expr(ent, {"actor": 2}) == 2
    for bad_ent in ("e4", "e99", "e-1", "e+1", "e01", "e", "x1", "e\u0661", -1, 4):
        with pytest.raises(ValueError, match=r"(out of range|Invalid EntityVar)"):
            eval_expr(ent, {"actor": bad_ent})
    with pytest.raises(TypeError):
        eval_expr(ent, {"actor": True})

    en = EnumVar("role_tier", ("GUEST", "MEMBER", "ADMIN"))
    assert eval_expr(en, {"role_tier": "ADMIN"}) == 2
    assert eval_expr(en, {"role_tier": 1}) == 1
    for bad_enum in ("SUPER", -1, 3, 7):
        with pytest.raises(ValueError, match=r"(Unknown enum choice|out of range)"):
            eval_expr(en, {"role_tier": bad_enum})
    with pytest.raises(TypeError):
        eval_expr(en, {"role_tier": False})

    fs = FinSetVar("projs", universe=4)
    assert eval_expr(fs, {"projs": (0, 2)}) == 0b0101
    assert eval_expr(fs, {"projs": frozenset({1, 3})}) == 0b1010
    assert eval_expr(fs, {"projs": {0, 1, 2, 3}}) == 0b1111  # type: ignore[dict-item]
    assert eval_expr(fs, {"projs": 15}) == 15
    for bad_fs in ((4,), (-1,), frozenset({4}), {9}, -1, 16, 255):
        with pytest.raises(ValueError, match="out of range"):
            eval_expr(fs, {"projs": bad_fs})  # type: ignore[dict-item]
    for bad_fs_type in ((True,), ("0",), True, "e0"):
        with pytest.raises(TypeError):
            eval_expr(fs, {"projs": bad_fs_type})  # type: ignore[dict-item]

    with pytest.raises(TypeError, match="FinSet element index must be int"):
        finset_const((True,), universe=4)


_VALID_IDENT_ST = st.from_regex(r"\A[A-Za-z][A-Za-z0-9_]{0,16}\Z").filter(
    lambda s: s not in SMTLIB2_RESERVED_IDENTIFIERS
)


@settings(max_examples=60, deadline=None)
@given(
    name=_VALID_IDENT_ST,
    width=st.integers(min_value=1, max_value=16),
    raw_val=st.integers(min_value=-200_000, max_value=200_000),
)
def test_hypothesis_ast_bitvec_strict_bounds_and_bitwise_algebra(
    name: str,
    width: int,
    raw_val: int,
) -> None:
    """Property: BitVecVar accepts iff 0 <= raw_val < 2^width and obeys exact De Morgan laws."""
    var = BitVecVar(name, width=width)
    max_val = (1 << width) - 1
    if 0 <= raw_val <= max_val:
        resolved = eval_expr(var, {name: raw_val})
        assert resolved == raw_val
        comp = eval_expr(SymBitNot(var), {name: raw_val})
        assert comp == ((~raw_val) & max_val)
        assert eval_expr(SymSubmask(var, BitVecConst(max_val, width)), {name: raw_val}) is True
    else:
        with pytest.raises(ValueError, match="out of range"):
            eval_expr(var, {name: raw_val})


@settings(max_examples=50, deadline=None)
@given(
    a=st.text(max_size=24),
    b=st.text(max_size=24),
    c=st.text(max_size=24),
    d=st.text(max_size=24),
)
def test_hypothesis_length_prefixed_bytes_injectivity(a: str, b: str, c: str, d: str) -> None:
    """Property: length_prefixed_bytes is strictly injective across arbitrary string tuples."""
    if (a, b) != (c, d):
        assert length_prefixed_bytes(a, b) != length_prefixed_bytes(c, d)


# ---------------------------------------------------------------------------
# 2. primitives.py: Retired update_workpad, Admin Tools, Boundary & Hypothesis
# ---------------------------------------------------------------------------


def test_update_workpad_retired_and_all_24_active_mcp_tools_mapped() -> None:
    """Verify retired update_workpad is removed and all 24 official MCP tools are mapped."""
    assert "update_workpad" not in MUTATING_SCOPED_TOOLS
    assert "update_workpad" not in TOOL_REQUIRED_CAPABILITIES
    assert get_required_tool_capability("update_workpad") == Capability.ADMIN

    official_agent_tools = {
        "search_tickets",
        "read_ticket",
        "create_ticket",
        "update_ticket",
        "begin_work",
        "transition_ticket",
        "complete_work",
        "add_comment",
        "link_objects",
    }
    official_docs_tools = {"search", "create", "update"}
    official_admin_tools = {
        "configure_workspace",
        "manage_auth_cards",
        "manage_principals_and_groups",
        "manage_access_policies",
        "architect_project",
        "manage_cycles_and_modules",
        "manage_custom_fields_and_scripts",
        "manage_workflow_interceptors",
        "manage_ai_and_agent_runners",
        "override_ticket_provenance",
        "audit_and_purge_object_links",
        "destructive_lifecycle",
    }
    all_24 = official_agent_tools | official_docs_tools | official_admin_tools
    assert len(all_24) == 24
    assert all_24.issubset(set(TOOL_REQUIRED_CAPABILITIES))

    for admin_tool in official_admin_tools - {"destructive_lifecycle"}:
        assert TOOL_REQUIRED_CAPABILITIES[admin_tool] == Capability.ADMIN
        assert get_required_tool_capability(admin_tool) == Capability.ADMIN
        assert get_required_tool_capability(admin_tool, "list") == Capability.ADMIN
        assert get_required_tool_capability(admin_tool, "create_item") == Capability.ADMIN
        assert get_required_tool_capability(admin_tool, "delete") == Capability.DELETE
        assert get_required_tool_capability(admin_tool, "revoke_key") == Capability.DELETE
        assert get_required_tool_capability(admin_tool, "purge_audited") == Capability.DELETE

    assert get_required_tool_capability("destructive_lifecycle", "status") == Capability.DELETE
    assert get_required_tool_capability("manage_stickies", "delete") == Capability.EDIT


def test_credential_boundary_capability_mask_bounds_and_fail_closed_tiers() -> None:
    """Enforce 0..255 capability_mask and fail-closed empty allowlists on ephemeral/validation."""
    bnd_flag = CredentialBoundary(capability_mask=Capability.VIEW | Capability.COMMENT)
    assert bnd_flag.capability_mask == 3
    assert type(bnd_flag.capability_mask) is int

    for out_mask in (-1, -100, 256, 511, 65535):
        with pytest.raises(ValueError, match="capability_mask must be in 0\\.\\.255"):
            CredentialBoundary(capability_mask=out_mask)
    for bad_mask_type in (True, False, None, "255"):
        with pytest.raises(TypeError, match="capability_mask must be an int"):
            CredentialBoundary(capability_mask=bad_mask_type)  # type: ignore[arg-type]

    proj_a = uuid.uuid4()
    proj_b = uuid.uuid4()
    for restricted_tier in ("project", "ephemeral", "validation"):
        empty_bnd = CredentialBoundary(scope_tier=restricted_tier)
        assert empty_bnd.allows_project(None) is True
        assert empty_bnd.allows_project_key(None) is True
        assert empty_bnd.allows_project(proj_a) is False
        assert empty_bnd.allows_project("KAN") is False
        assert empty_bnd.allows_project_key("KAN") is False

    # Ephemeral with explicit project_key_allowlist enforces exact key membership
    eph_keyed = CredentialBoundary(
        scope_tier="ephemeral",
        project_allowlist=frozenset({proj_a}),
        project_key_allowlist=frozenset({"KAN"}),
    )
    assert eph_keyed.allows_project(proj_a) is True
    assert eph_keyed.allows_project(proj_b) is False
    assert eph_keyed.allows_project_key("kan") is True
    assert eph_keyed.allows_project_key("OTHER") is False

    # Single-UUID ephemeral intentionally passes pre-resolution key screening so
    # downstream UUID resolution enforces allows_project(uuid) (mcp/scoping.py, search.py).
    eph_uuid_only = CredentialBoundary(
        scope_tier="ephemeral",
        project_allowlist=frozenset({proj_a}),
    )
    assert eph_uuid_only.allows_project(proj_a) is True
    assert eph_uuid_only.allows_project(proj_b) is False
    assert eph_uuid_only.allows_project_key("KAN") is True

    # Validation with UUID allowlist only denies arbitrary key fallback
    val_uuid_only = CredentialBoundary(
        scope_tier="validation",
        project_allowlist=frozenset({proj_a}),
    )
    assert val_uuid_only.allows_project(proj_a) is True
    assert val_uuid_only.allows_project(proj_b) is False
    assert val_uuid_only.allows_project_key("KAN") is False


def test_credential_boundary_validate_request_path_normalization_and_segments() -> None:
    """Enforce path normalization and segment boundaries in CredentialBoundary.validate_request."""
    agent_bnd = CredentialBoundary(surface="agent")
    docs_bnd = CredentialBoundary(surface="docs")
    admin_bnd = CredentialBoundary(surface="admin")

    admin_traversal_paths = (
        "/api/v1/admin",
        "/api/v1/admin/",
        "/api/v1/admin/users",
        "//api//v1///admin//users",
        "/api/v1/./admin/users",
        "/api/v1/docs/../admin/users",
        "/api/v1/%61dmin/users",
        "/api/v1/%2561dmin/users",
        "\\api\\v1\\admin\\users",
        "api/v1/admin/settings",
    )
    for adm_path in admin_traversal_paths:
        admin_bnd.validate_request(_MockRequest("GET", adm_path))  # type: ignore[arg-type]
        for non_adm in (agent_bnd, docs_bnd):
            with pytest.raises(ProblemException) as exc_adm:
                non_adm.validate_request(_MockRequest("GET", adm_path))  # type: ignore[arg-type]
            assert exc_adm.value.code == "AAL2_REQUIRED"
            assert exc_adm.value.status == 403

    # Segment-distinct non-admin siblings must NOT false-positive as /api/v1/admin
    for non_admin_sibling in ("/api/v1/admin_notes", "/api/v1/administrator/profile", "/"):
        agent_bnd.validate_request(_MockRequest("GET", non_admin_sibling))  # type: ignore[arg-type]

    # Docs surface mutations: allow exact /api/v1/{docs,pages,stickies}(/...), reject collisions
    allowed_doc_mutations = (
        "/api/v1/docs",
        "/api/v1/docs/",
        "/api/v1/docs/123",
        "/api/v1/pages",
        "/api/v1/pages/p1",
        "/api/v1/stickies",
        "/api/v1/stickies/s1",
        "//api/v1/./docs/123",
    )
    for ok_path in allowed_doc_mutations:
        docs_bnd.validate_request(_MockRequest("POST", ok_path))  # type: ignore[arg-type]

    blocked_doc_mutations = (
        "/api/v1/docs_export",
        "/api/v1/pages_admin",
        "/api/v1/stickies_batch",
        "/api/v1/docs/../issues",
        "/api/v1/docs/%2e%2e/issues",
        "/api/v1/docs/%252e%252e/issues",
        "/api/v1/issues",
    )
    for bad_path in blocked_doc_mutations:
        docs_bnd.validate_request(_MockRequest("GET", bad_path))  # type: ignore[arg-type]
        docs_bnd.validate_request(_MockRequest("HEAD", bad_path))  # type: ignore[arg-type]
        for mut_method in ("POST", "PUT", "PATCH", "DELETE", "PROPFIND"):
            with pytest.raises(ProblemException) as exc_doc:
                docs_bnd.validate_request(_MockRequest(mut_method, bad_path))  # type: ignore[arg-type]
            assert exc_doc.value.code == "INSUFFICIENT_SCOPE"
            assert exc_doc.value.status == 403

    # Control / NUL characters (raw or percent-encoded) fail closed with 400
    for ctrl_path in ("/api/v1/docs\x00", "/api/v1/admin%00", "/api/v1/docs/%0a", "/api/\x7f"):
        with pytest.raises(ProblemException) as exc_ctrl:
            agent_bnd.validate_request(_MockRequest("GET", ctrl_path))  # type: ignore[arg-type]
        assert exc_ctrl.value.code == "INVALID_REQUEST_PATH"
        assert exc_ctrl.value.status == 400


def test_credential_boundary_minted_aal_level_gates_aal2_provenance() -> None:
    """Verify backward-compatible minted_aal_level gating on direct and introspected boundaries."""
    # Explicit has_aal2_provenance preserved when minted_aal_level is None or >= 2
    assert CredentialBoundary(surface="admin", has_aal2_provenance=True).has_aal2_provenance is True
    assert (
        CredentialBoundary(
            surface="admin", has_aal2_provenance=True, minted_aal_level=2
        ).has_aal2_provenance
        is True
    )
    assert (
        CredentialBoundary(
            surface="admin", has_aal2_provenance=False, minted_aal_level=2
        ).has_aal2_provenance
        is False
    )
    # Clamped to False when minted_aal_level == 1
    clamped = CredentialBoundary(surface="admin", has_aal2_provenance=True, minted_aal_level=1)
    assert clamped.has_aal2_provenance is False
    assert clamped.minted_aal_level == 1

    for bad_aal_val in (0, -1, 4):
        with pytest.raises(ValueError, match="minted_aal_level must be in 1\\.\\.3"):
            CredentialBoundary(minted_aal_level=bad_aal_val)
    for bad_aal_type in (True, False, "2"):
        with pytest.raises(TypeError, match="minted_aal_level must be an int"):
            CredentialBoundary(minted_aal_level=bad_aal_type)  # type: ignore[arg-type]

    # Introspection: legacy None -> True for admin api_key; minted_aal_level=1 -> False!
    b_legacy = CredentialBoundary.from_introspection(_IntrospectStub())
    assert b_legacy.has_aal2_provenance is True
    assert b_legacy.minted_aal_level is None

    b_aal2 = CredentialBoundary.from_introspection(_IntrospectStub(minted_aal_level=2))
    assert b_aal2.has_aal2_provenance is True
    assert b_aal2.minted_aal_level == 2

    b_aal1 = CredentialBoundary.from_introspection(_IntrospectStub(minted_aal_level=1))
    assert b_aal1.has_aal2_provenance is False
    assert b_aal1.minted_aal_level == 1

    b_fallback_aal1 = CredentialBoundary.from_introspection(_IntrospectStub(aal_level=1))
    assert b_fallback_aal1.has_aal2_provenance is False
    assert b_fallback_aal1.minted_aal_level == 1

    # Explicit has_aal2_provenance on introspection object still gated by minted_aal_level=1
    b_exp_ok = CredentialBoundary.from_introspection(
        _IntrospectStub(
            token_kind="oauth",  # noqa: S106
            has_aal2_provenance=True,
            minted_aal_level=2,
        )
    )
    assert b_exp_ok.has_aal2_provenance is True
    b_exp_denied = CredentialBoundary.from_introspection(
        _IntrospectStub(
            token_kind="api_key",  # noqa: S106
            has_aal2_provenance=True,
            minted_aal_level=1,
        )
    )
    assert b_exp_denied.has_aal2_provenance is False

    # Malformed introspection minted_aal_level fails closed to level 1 (no AAL2 promotion)
    for malformed_aal in (0, -2, 4, 99, False, "2"):
        b_bad = CredentialBoundary.from_introspection(
            _IntrospectStub(minted_aal_level=malformed_aal)
        )
        assert b_bad.minted_aal_level == 1
        assert b_bad.has_aal2_provenance is False

    b_fallback_over = CredentialBoundary.from_introspection(_IntrospectStub(aal_level=5))
    assert b_fallback_over.minted_aal_level == 1
    assert b_fallback_over.has_aal2_provenance is False


@settings(max_examples=60, deadline=None)
@given(
    params=st.tuples(
        st.sampled_from(["global", "server", "workspace", "project", "ephemeral", "validation"]),
        st.sampled_from(["agent", "docs", "admin"]),
        st.integers(min_value=0, max_value=255),
        st.integers(min_value=0, max_value=255),
        st.sampled_from([None, 1, 2, 3]),
        st.booleans(),
    )
)
def test_hypothesis_credential_boundary_invariants(
    params: tuple[str, str, int, int, int | None, bool],
) -> None:
    """Property: capability clamping is monotonic, AAL1 blocks AAL2, and empty tiers fail closed."""
    tier, surface, cap_mask, rbac_mask, minted_aal, req_aal2 = params
    bnd = CredentialBoundary(
        scope_tier=tier,
        surface=surface,
        capability_mask=cap_mask,
        has_aal2_provenance=req_aal2,
        minted_aal_level=minted_aal,
    )
    eff = int(cast("Capability", bnd.effective_capabilities(Capability(rbac_mask))))
    assert (eff & ~cap_mask) == 0
    assert (eff & ~rbac_mask) == 0
    if minted_aal == 1:
        assert bnd.has_aal2_provenance is False
    probe_proj = uuid.UUID("00000000-0000-7000-8000-000000000099")
    if bnd.scope_tier in ("project", "ephemeral", "validation"):
        assert bnd.allows_project(probe_proj) is False
        assert bnd.allows_project_key("KAN") is False
    else:
        assert bnd.allows_project(probe_proj) is True
        assert bnd.allows_project_key("KAN") is True


@settings(max_examples=60, deadline=None)
@given(
    case=st.tuples(
        st.one_of(
            st.none(),
            st.integers(min_value=-10, max_value=100),
            st.booleans(),
            st.text(max_size=6),
        ),
        st.one_of(st.none(), st.booleans()),
    )
)
def test_hypothesis_from_introspection_aal_fail_closed(
    case: tuple[int | bool | str | None, bool | None],
) -> None:
    """Property: from_introspection never grants AAL2 for malformed or out-of-range AAL levels."""
    raw_aal, explicit_prov = case
    bnd = CredentialBoundary.from_introspection(
        _IntrospectStub(
            minted_aal_level=raw_aal,
            has_aal2_provenance=explicit_prov,
        )
    )
    if raw_aal is None:
        assert bnd.minted_aal_level is None
    elif isinstance(raw_aal, bool) or not isinstance(raw_aal, int) or raw_aal < 1 or raw_aal > 3:
        assert bnd.minted_aal_level == 1
        assert bnd.has_aal2_provenance is False
    else:
        assert bnd.minted_aal_level == raw_aal
        if raw_aal < 2:
            assert bnd.has_aal2_provenance is False


# ---------------------------------------------------------------------------
# 3. types.py & dag.py: Digest Sensitivity and strict_expected_keys
# ---------------------------------------------------------------------------


def test_spec_sha256_and_reflected_constants_sha256_sensitivity(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Verify drt_oracle_id, mutation_canaries, and all 15 reflected constants alter SHA-256."""
    b = BoolVar("flag_x")
    base = LemmaSpec(
        lemma_id="TEST_DIGEST",
        tier=LemmaTier.REUSE,
        domain=LemmaDomain.AUTH_AAL2,
        title="Digest probe",
        description="Digest sensitivity",
        assumptions=(b,),
        obligation=b,
    )
    with_empty_oracle = replace(base, spec_sha256="", drt_oracle_id="")
    with_none_str_oracle = replace(base, spec_sha256="", drt_oracle_id="NONE")
    with_oracle_a = replace(base, spec_sha256="", drt_oracle_id="oracle_a")
    with_oracle_b = replace(base, spec_sha256="", drt_oracle_id="oracle_b")
    can_1 = MutationCanary(
        canary_id="C1",
        description="desc 1",
        defective_assumptions=(),
    )
    can_2 = MutationCanary(
        canary_id="C1",
        description="desc 1",
        defective_obligation=BoolConst(value=False),
    )
    can_3 = MutationCanary(
        canary_id="C2",
        description="desc 1",
        defective_assumptions=(),
    )
    with_can_1 = replace(base, spec_sha256="", mutation_canaries=(can_1,))
    with_can_2 = replace(base, spec_sha256="", mutation_canaries=(can_2,))
    with_can_3 = replace(base, spec_sha256="", mutation_canaries=(can_3,))

    digests = {
        base.spec_sha256,
        with_empty_oracle.spec_sha256,
        with_none_str_oracle.spec_sha256,
        with_oracle_a.spec_sha256,
        with_oracle_b.spec_sha256,
        with_can_1.spec_sha256,
        with_can_2.spec_sha256,
        with_can_3.spec_sha256,
        compute_spec_sha256(
            lemma_id="TEST_DIGEST",
            tier=LemmaTier.REUSE,
            domain=LemmaDomain.AUTH_AAL2,
            assumptions=(b,),
            obligation=b,
            depends_on=(),
            drt_oracle_id="oracle_a",
            mutation_canaries=(can_1, can_2),
        ),
    }
    assert len(digests) == 9

    baseline_const_sha = compute_reflected_constants_sha256()
    mutations: tuple[tuple[object, str, object], ...] = (
        (
            primitives_mod,
            "ALLOWED_SURFACES",
            frozenset({*primitives_mod.ALLOWED_SURFACES, "extra"}),
        ),
        (
            primitives_mod,
            "ADMIN_DESTRUCTIVE_ACTIONS",
            frozenset({*primitives_mod.ADMIN_DESTRUCTIVE_ACTIONS, "nuke_all"}),
        ),
        (
            primitives_mod,
            "ADMIN_WRITE_PREFIXES",
            (*primitives_mod.ADMIN_WRITE_PREFIXES, "patch_"),
        ),
        (
            primitives_mod,
            "ADMIN_WRITE_ACTIONS",
            frozenset({*primitives_mod.ADMIN_WRITE_ACTIONS, "force_sync"}),
        ),
        (
            primitives_mod,
            "MUTATING_SCOPED_TOOLS",
            frozenset({*primitives_mod.MUTATING_SCOPED_TOOLS, "extra_mut"}),
        ),
        (
            primitives_mod,
            "TOOL_REQUIRED_CAPABILITIES",
            {**primitives_mod.TOOL_REQUIRED_CAPABILITIES, "extra_tool": Capability.VIEW},
        ),
        (
            attenuation_mod,
            "ALLOWED_EPHEMERAL_TOOLS",
            frozenset({"read_ticket"}),
        ),
        (attenuation_mod, "MAX_DELEGATION_DEPTH", 5),
        (attenuation_mod, "MAX_EPHEMERAL_CALLS", 26),
        (attenuation_mod, "MAX_EPHEMERAL_TTL_NS", 1_800_000_000_000),
        (attenuation_mod, "MAX_EPHEMERAL_TOOLS", 3),
    )
    for target_mod, attr_name, mutated_val in mutations:
        with monkeypatch.context() as mp:
            mp.setattr(target_mod, attr_name, mutated_val)
            mutated_sha = compute_reflected_constants_sha256()
            assert mutated_sha != baseline_const_sha, f"No digest change for {attr_name}"


def test_lemma_dag_strict_expected_keys_enforcement() -> None:
    """Verify strict_expected_keys=True rejects None, missing keys, and extra keys."""
    b = BoolVar("ok")
    s1 = LemmaSpec(
        lemma_id="SRC_1",
        tier=LemmaTier.SOURCES,
        domain=LemmaDomain.AUTH_AAL2,
        title="S1",
        description="S1",
        assumptions=(b,),
        obligation=b,
    )
    l1 = LemmaSpec(
        lemma_id="LEM_1",
        tier=LemmaTier.REUSE,
        domain=LemmaDomain.AUTH_AAL2,
        title="L1",
        description="L1",
        assumptions=(b,),
        obligation=b,
        depends_on=("SRC_1",),
    )
    dag = LemmaDAG((s1, l1))

    with pytest.raises(LemmaDAGError, match="requires expected_spec_hashes"):
        dag.prove_all(strict_expected_keys=True)

    with pytest.raises(LemmaDAGError, match="missing=\\['LEM_1'\\]"):
        dag.prove_all(
            expected_spec_hashes={"SRC_1": s1.spec_sha256},
            strict_expected_keys=True,
        )

    with pytest.raises(LemmaDAGError, match="unexpected=\\['GHOST_LEMMA'\\]"):
        dag.prove_all(
            expected_spec_hashes={
                "SRC_1": s1.spec_sha256,
                "LEM_1": l1.spec_sha256,
                "GHOST_LEMMA": "0" * 64,
            },
            strict_expected_keys=True,
        )

    with pytest.raises(LemmaDAGError, match="None or non-string/empty hash values"):
        dag.prove_all(
            expected_spec_hashes={"SRC_1": None, "LEM_1": l1.spec_sha256},  # type: ignore[dict-item]
            strict_expected_keys=True,
        )

    exact_rep = dag.prove_all(
        expected_spec_hashes={"SRC_1": s1.spec_sha256, "LEM_1": l1.spec_sha256},
        strict_expected_keys=True,
    )
    assert exact_rep.all_proven is True

    stale_rep = dag.prove_all(
        expected_spec_hashes={"SRC_1": "f" * 64, "LEM_1": l1.spec_sha256},
        strict_expected_keys=True,
    )
    assert stale_rep.all_proven is False
    assert all(r.verdict == ProofVerdict.STALE_DEPENDENCY for r in stale_rep.results)


# ---------------------------------------------------------------------------
# 4. prover.py & smt2.py: Antecedent Non-Vacuity, 8-Perm, Budgets & Z3 Parity
# ---------------------------------------------------------------------------


def test_prover_antecedent_non_vacuity_and_mid_permutation_budget_tracking() -> None:
    """Reject vacuous SymImplies antecedents, track mid-run budget caps, and cross-check eval."""
    prover = FiniteDomainProver(permutations=4)
    x = BoolVar("x")
    y = BoolVar("y")

    # 1. SAT(assumptions) is True (x=False), but SAT(assumptions AND antecedent) is UNSAT!
    vac_imp = LemmaSpec(
        lemma_id="TEST_VACUOUS_IMPLICATION",
        tier=LemmaTier.SOURCES,
        domain=LemmaDomain.AUTH_AAL2,
        title="Unreachable antecedent",
        description="Must be rejected as VACUOUS_ASSUMPTIONS",
        assumptions=(SymNot(x),),
        obligation=SymImplies(x, BoolConst(value=False)),
    )
    res_vac = prover.prove_lemma(vac_imp)
    assert res_vac.verdict == ProofVerdict.VACUOUS_ASSUMPTIONS
    assert res_vac.non_vacuous_witness is None

    # 2. Conjunction of two SymImplies where second antecedent is unreachable -> VACUOUS_ASSUMPTIONS
    vac_conj = LemmaSpec(
        lemma_id="TEST_VACUOUS_CONJUNCT",
        tier=LemmaTier.REUSE,
        domain=LemmaDomain.AUTH_AAL2,
        title="Second conjunct antecedent unreachable",
        description="Must fail closed on dead implication branch",
        assumptions=(SymNot(y),),
        obligation=SymAnd((SymImplies(x, x), SymImplies(y, BoolConst(value=False)))),
    )
    assert prover.prove_lemma(vac_conj).verdict == ProofVerdict.VACUOUS_ASSUMPTIONS

    # 3. Mutually exclusive reachable branches -> PROVEN (uses first branch witness)
    disjoint_branches = LemmaSpec(
        lemma_id="TEST_DISJOINT_REACHABLE_BRANCHES",
        tier=LemmaTier.REUSE,
        domain=LemmaDomain.AUTH_AAL2,
        title="Mutually exclusive reachable antecedents",
        description="Each antecedent is individually SAT",
        assumptions=(),
        obligation=SymAnd((SymImplies(x, x), SymImplies(SymNot(x), SymNot(x)))),
    )
    res_disjoint = prover.prove_lemma(disjoint_branches)
    assert res_disjoint.verdict == ProofVerdict.PROVEN
    assert res_disjoint.complexity.permutations_checked == 4

    # 4. Mid-run COMPLEXITY_BUDGET_EXCEEDED after permutation 0 succeeds
    # Use asymmetric variable widths across independent conjuncts so different permutations
    # allocate distinct total ROBDD arena node counts during compilation.
    bv_a = BitVecVar("bv_a", width=8)
    bv_b = BitVecVar("bv_b", width=8)
    bv_c = BitVecVar("bv_c", width=8)
    bv_d = BitVecVar("bv_d", width=8)
    multi_perm_spec = LemmaSpec(
        lemma_id="TEST_MID_PERM_BUDGET",
        tier=LemmaTier.SOURCES,
        domain=LemmaDomain.OBO_RBAC,
        title="Mid-permutation node cap probe",
        description="Checks accurate permutations_checked when perm k > 0 exceeds cap",
        assumptions=(SymSubmask(SymBitAnd(bv_a, bv_b), SymBitOr(bv_c, bv_d)),),
        obligation=SymSubmask(SymBitAnd(bv_a, bv_b), SymBitOr(bv_c, bv_d)),
    )
    # Binary-search arena cap: low fails on perm 0 (checked=1), high passes all 16 perms.
    low_cap = 16
    high_cap = 2048
    assert (
        FiniteDomainProver(max_nodes_per_lemma=low_cap, permutations=16)
        .prove_lemma(multi_perm_spec)
        .complexity.permutations_checked
        == 1
    )
    assert (
        FiniteDomainProver(max_nodes_per_lemma=high_cap, permutations=16)
        .prove_lemma(multi_perm_spec)
        .verdict
        == ProofVerdict.PROVEN
    )
    probe_res: Any = None
    for candidate_cap in range(low_cap, high_cap, 2):
        trial = FiniteDomainProver(max_nodes_per_lemma=candidate_cap, permutations=16).prove_lemma(
            multi_perm_spec
        )
        if trial.verdict == ProofVerdict.PROVEN:
            break
        if trial.complexity.permutations_checked >= 2:
            probe_res = trial
            break
    assert probe_res is not None
    assert probe_res.verdict == ProofVerdict.COMPLEXITY_BUDGET_EXCEEDED
    assert probe_res.complexity.permutations_checked >= 2
    assert len(probe_res.complexity.seed_node_counts) == probe_res.complexity.permutations_checked
    assert probe_res.complexity.seed_node_counts[-1] == probe_res.complexity.max_bdd_nodes


def test_prover_internal_eval_cross_verification_and_rhs_bv_def() -> None:
    """Verify LemmaVerificationInternalError cross-checks and RHS SymEq BV partitioning."""
    prover = FiniteDomainProver(permutations=4)
    x = BoolVar("x")
    bv_a = BitVecVar("bv_a", width=4)
    bv_b = BitVecVar("bv_b", width=4)
    bv_c = BitVecVar("bv_c", width=4)

    canary_spec = LemmaSpec(
        lemma_id="TEST_INTERNAL_EVAL_GUARD",
        tier=LemmaTier.SOURCES,
        domain=LemmaDomain.AUTH_AAL2,
        title="Internal cross-check probe",
        description="Verifies LemmaVerificationInternalError on corrupted decode",
        assumptions=(x,),
        obligation=SymImplies(x, x),
        mutation_canaries=(
            MutationCanary(
                canary_id="CAN_FALSE",
                description="Falsifies obligation",
                defective_obligation=SymNot(x),
            ),
        ),
    )
    with (
        patch.object(prover_mod, "_decode_assignment", return_value={"x": False}),
        pytest.raises(LemmaVerificationInternalError, match="non-vacuity witness mismatch"),
    ):
        prover.prove_lemma(canary_spec)

    orig_decode = getattr(prover_mod, "_decode_assignment")  # noqa: B009
    call_n = {"n": 0}

    def _corrupt_canary_decode(
        sat_bits: dict[int, bool],
        level_map: dict[tuple[str, int], int],
        variables: dict[str, object],
    ) -> dict[str, object]:
        call_n["n"] += 1
        # Corrupt only the canary counterexample decode (after base + antecedent checks)
        if call_n["n"] >= 3:
            return {"x": False}
        res_map: dict[str, object] = orig_decode(sat_bits, level_map, variables)
        return res_map

    with (
        patch.object(prover_mod, "_decode_assignment", side_effect=_corrupt_canary_decode),
        pytest.raises(LemmaVerificationInternalError, match="canary counterexample mismatch"),
    ):
        FiniteDomainProver(permutations=1).prove_lemma(canary_spec)

    from kanban.security.lemmas import SymEq  # noqa: PLC0415

    # Cover right-hand BitVecVar SymEq(compound, var) in _collect_defined_bv_names
    rhs_def_spec = LemmaSpec(
        lemma_id="TEST_RHS_BV_DEF",
        tier=LemmaTier.SOURCES,
        domain=LemmaDomain.OBO_RBAC,
        title="RHS BV definition",
        description="Covers SymEq(compound, var) ordering partition",
        assumptions=(SymEq(SymBitOr(bv_a, bv_b), bv_c),),
        obligation=SymSubmask(bv_a, bv_c),
    )
    assert FiniteDomainProver(permutations=2).prove_lemma(rhs_def_spec).verdict == (
        ProofVerdict.PROVEN
    )

    # Cover non-SymImplies witness mismatch and COUNTEREXAMPLE witness/cex mismatch guards
    non_imp_spec = LemmaSpec(
        lemma_id="TEST_NON_IMP_MISMATCH",
        tier=LemmaTier.SOURCES,
        domain=LemmaDomain.AUTH_AAL2,
        title="Non-implies witness check",
        description="Covers non-antecedent witness cross-check",
        assumptions=(x,),
        obligation=x,
    )
    with (
        patch.object(prover_mod, "_decode_assignment", return_value={"x": False}),
        pytest.raises(LemmaVerificationInternalError, match="non-vacuity witness mismatch"),
    ):
        FiniteDomainProver(permutations=1).prove_lemma(non_imp_spec)

    cex_spec = LemmaSpec(
        lemma_id="TEST_CEX_MISMATCH",
        tier=LemmaTier.SOURCES,
        domain=LemmaDomain.AUTH_AAL2,
        title="Counterexample cross-check",
        description="Covers COUNTEREXAMPLE witness and cex cross-checks",
        assumptions=(x,),
        obligation=SymNot(x),
    )
    with (
        patch.object(prover_mod, "_decode_assignment", return_value={"x": False}),
        pytest.raises(LemmaVerificationInternalError, match="non-vacuity witness mismatch"),
    ):
        FiniteDomainProver(permutations=1).prove_lemma(cex_spec)

    cex_n = {"n": 0}

    def _corrupt_cex_only(
        sat_bits: dict[int, bool],
        level_map: dict[tuple[str, int], int],
        variables: dict[str, object],
    ) -> dict[str, object]:
        cex_n["n"] += 1
        if cex_n["n"] == 2:
            return {"x": False}
        res_map: dict[str, object] = orig_decode(sat_bits, level_map, variables)
        return res_map

    with (
        patch.object(prover_mod, "_decode_assignment", side_effect=_corrupt_cex_only),
        pytest.raises(LemmaVerificationInternalError, match="counterexample mismatch"),
    ):
        FiniteDomainProver(permutations=1).prove_lemma(cex_spec)


def test_smt2_headers_quoting_pad_zero_and_injection_guards() -> None:
    """Verify SMT-LIB2 metadata headers, identifier quoting/validation, and pad == 0 guard."""
    assert format_smt2_identifier("valid_var_1") == "valid_var_1"
    assert format_smt2_identifier("valid_var_1", quote=True) == "|valid_var_1|"
    for bad_ident in ("", "bad|pipe", "bad\\slash", "bad\nline", "\x00", "\u03b1"):
        with pytest.raises(ValueError, match=r"(Invalid|Forbidden)"):
            format_smt2_identifier(bad_ident, quote=True)
    with pytest.raises(ValueError, match="Invalid symbolic variable identifier"):
        format_smt2_identifier("assert", quote=False)

    # Bypassed SymInSet with pad == 0 (equal widths) and pad < 0
    el2 = BitVecVar("el2", width=2)
    fs2 = FinSetVar("fs2", universe=2)
    in_set_expr = SymInSet(BitVecVar("el1", width=1), fs2)
    object.__setattr__(in_set_expr, "element", el2)
    smt_pad0 = expr_to_smt2(in_set_expr)
    assert "zero_extend" not in smt_pad0
    assert "(bvshl (_ bv1 2) el2)" in smt_pad0

    el4 = BitVecVar("el4", width=4)
    object.__setattr__(in_set_expr, "element", el4)
    with pytest.raises(ValueError, match="exceeds finset width"):
        expr_to_smt2(in_set_expr)

    # Header newline / parenthesis / C1 control / Unicode separator injection rejected fail-closed
    b = BoolVar("b_ok")
    for bad_id in ("BAD_ID\n(assert false)", "BAD_ID\x85NEXT", "BAD_ID\u2028SEP"):
        injected = LemmaSpec(
            lemma_id=bad_id,
            tier=LemmaTier.SOURCES,
            domain=LemmaDomain.AUTH_AAL2,
            title="Injected",
            description="Injected",
            assumptions=(b,),
            obligation=b,
        )
        with pytest.raises(ValueError, match="Invalid SMT-LIB2 header token"):
            export_lemma_smt2(injected)

    no_vac_script = export_lemma_smt2(
        LemmaSpec(
            lemma_id="TEST_NO_NON_VAC",
            tier=LemmaTier.SOURCES,
            domain=LemmaDomain.AUTH_AAL2,
            title="Refutation only",
            description="Omits push/pop when include_non_vacuity=False",
            assumptions=(b,),
            obligation=b,
        ),
        include_non_vacuity=False,
    )
    assert "(push 1)" not in no_vac_script
    assert no_vac_script.count("(check-sat)") == 1


def _assert_z3_py_script_parity(lemma_id: str, script: str, push_count: int) -> None:
    """Execute companion (push 1)...(pop 1) SAT scopes and final refutation UNSAT in z3-py."""
    preamble_end = script.index("; Companion non-vacuity checks")
    preamble = script[:preamble_end]
    push_blocks = re.findall(
        r"\(push 1\)\n(.*?)\n\(check-sat\)\n\(pop 1\)",
        script,
        flags=re.DOTALL,
    )
    assert len(push_blocks) == push_count
    for block in push_blocks:
        sub_ctx = z3.Context()
        sub_solver = z3.Solver(ctx=sub_ctx)
        sub_solver.from_string(f"{preamble}\n{block}\n(check-sat)\n")
        assert sub_solver.check() == z3.sat, f"Companion vacuous in Z3 on {lemma_id}"

    ref_ctx = z3.Context()
    ref_solver = z3.Solver(ctx=ref_ctx)
    ref_solver.from_string(script)
    assert ref_solver.check() == z3.unsat, f"Refutation SAT in Z3 on {lemma_id}"


def test_z3_companion_sat_and_refutation_unsat_parity_across_full_catalog() -> None:
    """Verify every companion non-vacuity scope is SAT and final refutation is UNSAT in Z3."""
    dag = build_canonical_lemma_dag()
    prover = FiniteDomainProver(permutations=8)
    report = dag.prove_all(prover, verify_canaries=True)
    assert report.all_proven is True

    scripts = export_catalog_smt2(dag)
    quoted_scripts = export_catalog_smt2(dag, quote_identifiers=True)
    assert len(scripts) == 39

    z3_bin = shutil.which("z3")
    if z3_bin is None and z3 is None:
        pytest.fail("Z3 solver (CLI binary or z3-solver package) is required for SMT-LIB2 parity")

    for lemma_id, script in scripts.items():
        spec = dag.get(lemma_id)
        res = next(r for r in report.results if r.lemma_id == lemma_id)
        assert res.complexity.permutations_checked == 8
        if res.complexity.max_bdd_nodes >= MIN_NODES_FOR_CV_GATE:
            assert res.complexity.node_count_cv <= 0.15

        assert f"; Spec SHA-256: {spec.spec_sha256}\n" in script
        assert f"; Merkle SHA-256: {dag.merkle_hash_for(lemma_id)}\n" in script
        assert f"; Reflected Constants SHA-256: {dag.reflected_constants_sha256}\n" in script
        assert f"; Catalog Merkle Root: {dag.catalog_merkle_root}\n" in script
        assert "(push 1)\n" in script
        assert "(pop 1)\n" in script

        push_count = script.count("(push 1)")
        assert push_count >= 1
        assert script.count("(pop 1)") == push_count
        assert script.count("(check-sat)") == push_count + 1

        if z3_bin is not None:
            proc = subprocess.run(
                [z3_bin, "-smt2", "-in"],
                input=script,
                text=True,
                capture_output=True,
                check=True,
                timeout=10,
            )
            verdicts = [ln.strip() for ln in proc.stdout.splitlines() if ln.strip()]
            assert verdicts == [*["sat"] * push_count, "unsat"], f"{lemma_id}: {verdicts}"
        elif z3 is not None:
            _assert_z3_py_script_parity(lemma_id, script, push_count)
            _assert_z3_py_script_parity(f"{lemma_id}[quoted]", quoted_scripts[lemma_id], push_count)


def test_nested_symimplies_vacuity_and_canary_budget_accounting() -> None:
    """Verify nested SymImplies vacuity is rejected and canary budget keeps counts aligned."""
    outer = BoolVar("outer_a")
    inner = BoolVar("inner_b")
    nested_vac = LemmaSpec(
        lemma_id="TEST_NESTED_VACUOUS_IMPLIES",
        tier=LemmaTier.SOURCES,
        domain=LemmaDomain.AUTH_AAL2,
        title="Nested vacuous implication",
        description="A => (B => False) under A => ~B must report VACUOUS_ASSUMPTIONS",
        assumptions=(SymImplies(outer, SymNot(inner)),),
        obligation=SymImplies(outer, SymImplies(inner, BoolConst(value=False))),
    )
    nested_res = FiniteDomainProver(permutations=2).prove_lemma(nested_vac)
    assert nested_res.verdict == ProofVerdict.VACUOUS_ASSUMPTIONS

    nested_smt = export_lemma_smt2(nested_vac)
    assert nested_smt.count("(push 1)") == 2
    assert "(and outer_a inner_b)" in nested_smt

    # Step-4 canary budget exhaustion must keep len(seed_node_counts) == permutations_checked
    flag = BoolVar("flag_c")
    canary_spec = LemmaSpec(
        lemma_id="TEST_CANARY_BUDGET_OFF_BY_ONE",
        tier=LemmaTier.SOURCES,
        domain=LemmaDomain.AUTH_AAL2,
        title="Canary budget accounting",
        description="Forces _ComplexityBudgetExceededError inside step-4 canary verification",
        assumptions=(flag,),
        obligation=flag,
        mutation_canaries=(
            MutationCanary(
                canary_id="CAN_FORCE_BUDGET",
                description="Triggers budget error in step 4",
                defective_obligation=SymNot(flag),
            ),
        ),
    )
    budget_exc_cls = getattr(prover_mod, "_ComplexityBudgetExceededError")  # noqa: B009
    with patch.object(
        prover_mod,
        "_verify_mutation_canaries",
        side_effect=budget_exc_cls("canary limit"),
    ):
        budget_res = FiniteDomainProver(permutations=4, max_nodes_per_lemma=64).prove_lemma(
            canary_spec
        )
    assert budget_res.verdict == ProofVerdict.COMPLEXITY_BUDGET_EXCEEDED
    assert budget_res.complexity.permutations_checked == 4
    assert len(budget_res.complexity.seed_node_counts) == budget_res.complexity.permutations_checked
    assert budget_res.complexity.max_bdd_nodes >= prover_mod.MAX_BDD_NODES_PER_LEMMA


# ---------------------------------------------------------------------------
# 5. catalog.py: All-9 [sources] Canaries, Exact +1 Sequence, KAN-906 & p6_60..68
# ---------------------------------------------------------------------------


def test_catalog_sources_canaries_exact_seq_successor_and_kan906_p6_coverage() -> None:
    """Verify all 9 [sources] have canaries, _bv_succ_eq is exact, and KAN-906/p6_60..68 exist."""
    specs = get_canonical_lemma_specs()
    by_id = {s.lemma_id: s for s in specs}

    sources_specs = [s for s in specs if s.tier == LemmaTier.SOURCES]
    assert len(sources_specs) == 9
    for src_spec in sources_specs:
        assert len(src_spec.mutation_canaries) >= 1, f"Missing canary on {src_spec.lemma_id}"

    required_new_lemmas = (
        "LEM_MCP_NESTED_KEY_AND_DSL_CONFINEMENT",
        "LEM_DSN_SECRET_FILE_AND_HOST_HYGIENE",
        "LEM_RC_PROOF_CONTRADICTION_AND_FENCE_INTEGRITY",
        "LEM_P6_63_64_MANIFEST_RPC_GUEST_CONFINEMENT",
        "LEM_P6_68_SYSTEM_SETTINGS_DECOY_SALT_AAL2",
        "INV_P6_60_62_ATTACHMENT_CAS_AND_VIEW_SYMMETRY",
        "INV_P6_65_67_GATE_60M_TTL_AND_FIXTURE_ISOLATION",
    )
    for lid in required_new_lemmas:
        assert lid in by_id, f"Missing required lemma {lid}"
        assert len(by_id[lid].mutation_canaries) >= 1

    # Exhaustively verify 4-bit (256 pairs) + boundary 8-bit pairs on _bv_succ_eq
    p4 = BitVecVar("p4", width=4)
    n4 = BitVecVar("n4", width=4)
    succ4 = _bv_succ_eq(p4, n4)
    for pv in range(16):
        for nv in range(16):
            expected = (pv < 15) and (nv == pv + 1)
            assert bool(eval_expr(succ4, {"p4": pv, "n4": nv})) is expected

    p8 = BitVecVar("p8", width=8)
    n8 = BitVecVar("n8", width=8)
    succ8 = _bv_succ_eq(p8, n8)
    for pv, nv, expected in (
        (0, 1, True),
        (0, 0, False),
        (0, 2, False),
        (127, 128, True),
        (127, 129, False),
        (254, 255, True),
        (255, 0, False),
        (255, 255, False),
    ):
        assert bool(eval_expr(succ8, {"p8": pv, "n8": nv})) is expected

    # Verify INV_ACTIVITY_HASH_CHAIN_AND_UOG_CONSERVATION rejects sequence gap prev=10, next=12
    ledger_spec = by_id["INV_ACTIVITY_HASH_CHAIN_AND_UOG_CONSERVATION"]
    gap_env = {
        "prev_seq": 10,
        "next_seq": 12,
        "payload_kib": 4,
        "dek_shredded": False,
        "outer_chain_intact": True,
        "link_severed": False,
        "link_audited": True,
        "link_silently_dropped": False,
        "ledger_step_valid": True,
    }
    assert all(bool(eval_expr(a, gap_env)) for a in ledger_spec.assumptions) is False
    ok_env = {**gap_env, "next_seq": 11}
    assert all(bool(eval_expr(a, ok_env)) for a in ledger_spec.assumptions) is True
    assert bool(eval_expr(ledger_spec.obligation, ok_env)) is True

    # Verify INV_P6_65_67 enforces 5m verdict reserve & benchmark fixture rollup canaries
    p6_65_spec = by_id["INV_P6_65_67_GATE_60M_TTL_AND_FIXTURE_ISOLATION"]
    p6_65_canaries = {c.canary_id for c in p6_65_spec.mutation_canaries}
    assert "CAN_MISSING_VERDICT_RESERVE_5M" in p6_65_canaries
    assert "CAN_BENCHMARK_FIXTURE_ROLLUP_LEAK" in p6_65_canaries
    bad_reserve_env = {
        "gate_timeout_min": 15,
        "verdict_reserve_min": 2,
        "ephem_ttl_min": 30,
        "is_benchmark_fixture": False,
        "explicit_fixture_opt_in": False,
        "gate_and_token_valid": True,
        "included_in_prod_rollup": False,
    }
    assert bool(eval_expr(p6_65_spec.obligation, bad_reserve_env)) is False

    # Verify INV_AMEP_DELEGATION_ATTENUATION_CHAIN enforces leaf_ttl_min > 0 & canary
    amep_spec = by_id["INV_AMEP_DELEGATION_ATTENUATION_CHAIN"]
    assert "CAN_EPHEMERAL_LEAF_ZERO_TTL" in {c.canary_id for c in amep_spec.mutation_canaries}
    zero_ttl_env = {
        "root_ws": 1,
        "mid_ws": 1,
        "leaf_ws": 1,
        "root_proj": 1,
        "mid_proj": 1,
        "leaf_proj": 1,
        "root_caps": 1,
        "mid_caps": 1,
        "leaf_caps": 1,
        "root_exp": 5,
        "mid_exp": 5,
        "leaf_exp": 5,
        "leaf_calls": 1,
        "leaf_depth": 1,
        "leaf_tools": 1,
        "leaf_ttl_min": 0,
        "is_ephemeral_leaf": True,
        "chain_valid": True,
    }
    assert bool(eval_expr(amep_spec.obligation, zero_ttl_env)) is False
