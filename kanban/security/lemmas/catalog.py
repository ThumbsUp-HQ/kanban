"""Authoritative 4-tier QF_BV security lemma and theorem catalog for Kanban.

Covers all 8 Entrypoint Tiers (E1..E8) and all 6 Asset Domains (A1..A6) across:
- Tier 0 `[sources]`: 9 trust-boundary origin and GUC typing lemmas,
- Tier 1 `[reuse]`: 12 compositional authorization, RLS, escalation, and scrub lemmas,
- Tier 2 `[invariant]`: 6 inductive state-transition invariants, and
- Tier 3 `[theorem]`: 5 top-level platform security theorems,
each paired with mutation-kill canaries verifying defect sensitivity.
"""

from __future__ import annotations

from functools import lru_cache

from kanban.security.lemmas.ast import (
    BitVecConst,
    BitVecVar,
    BoolVar,
    EntityVar,
    EnumVar,
    FinSetVar,
    SymBitAnd,
    SymBitNot,
    SymBitOr,
    SymEq,
    SymExpr,
    SymIff,
    SymImplies,
    SymInSet,
    SymNot,
    SymSubmask,
    SymSubset,
    SymUle,
    SymUlt,
    enum_const,
    sym_and,
    sym_or,
)
from kanban.security.lemmas.dag import LemmaDAG
from kanban.security.lemmas.primitives import (
    REQUIRED_APPROVER_TIERS,
    SCOPE_CAPABILITY_MAP,
    SURFACE_ALLOWED_SCOPES,
    TOOL_REQUIRED_CAPABILITIES,
    Capability,
)
from kanban.security.lemmas.types import (
    LemmaDomain,
    LemmaSpec,
    LemmaTier,
    MutationCanary,
)

__all__ = [
    "build_canonical_lemma_dag",
    "get_canonical_lemma_specs",
]


def _build_sources_lemmas() -> list[LemmaSpec]:  # noqa: PLR0915
    """Build Tier 0 [sources] trust-boundary origin and domain typing guards."""
    # 1. E1 Edge Header Origin
    port_443 = BoolVar("port_443")
    is_internal_path = BoolVar("is_internal_path")
    internal_hdrs_stripped = BoolVar("internal_hdrs_stripped")
    mtls_verified = BoolVar("mtls_verified")
    edge_forwarded = BoolVar("edge_forwarded")
    src_e1 = LemmaSpec(
        lemma_id="SRC_E1_EDGE_HEADER_ORIGIN",
        tier=LemmaTier.SOURCES,
        domain=LemmaDomain.AUTH_AAL2,
        title="E1 Edge Header Stripping and Internal Path Block",
        description=(
            "Public ingress on :443 strips spoofed internal identity headers and "
            "blocks /internal/* routes; :8444 requires mTLS PoP."
        ),
        assumptions=(
            SymImplies(
                edge_forwarded,
                sym_and(
                    internal_hdrs_stripped,
                    SymImplies(port_443, SymNot(is_internal_path)),
                    SymImplies(SymNot(port_443), mtls_verified),
                ),
            ),
        ),
        obligation=SymImplies(
            sym_and(edge_forwarded, port_443),
            sym_and(internal_hdrs_stripped, SymNot(is_internal_path)),
        ),
        entrypoints=("E1",),
        assets=("A1", "A3"),
    )

    # 2. E2 Cryptographic Principal Origin
    cred_verified = BoolVar("cred_verified")
    mfa_pending = BoolVar("mfa_pending")
    is_mfa_route = BoolVar("is_mfa_route")
    aal_level = BitVecVar("aal_level", width=2)
    principal_accepted = BoolVar("principal_accepted")
    src_e2 = LemmaSpec(
        lemma_id="SRC_E2_CRYPTO_PRINCIPAL_ORIGIN",
        tier=LemmaTier.SOURCES,
        domain=LemmaDomain.AUTH_AAL2,
        title="E2 Cryptographic Principal Resolution and MFA Pending Gate",
        description=(
            "PrincipalContext requires verified credentials, aal_level in {1, 2}, "
            "and rejects mfa_pending callers outside MFA enrollment/verify endpoints."
        ),
        assumptions=(
            SymIff(
                principal_accepted,
                sym_and(
                    cred_verified,
                    sym_or(
                        SymEq(aal_level, BitVecConst(1, 2)),
                        SymEq(aal_level, BitVecConst(2, 2)),
                    ),
                    SymImplies(mfa_pending, is_mfa_route),
                ),
            ),
        ),
        obligation=SymImplies(
            sym_and(principal_accepted, SymNot(is_mfa_route)),
            sym_and(cred_verified, SymNot(mfa_pending), SymUle(BitVecConst(1, 2), aal_level)),
        ),
        entrypoints=("E2",),
        assets=("A3",),
    )

    # 3. E3 Internal Service HMAC Origin
    hmac_ok = BoolVar("hmac_ok")
    skew_sec = BitVecVar("skew_sec", width=9)
    internal_accepted = BoolVar("internal_accepted")
    src_e3 = LemmaSpec(
        lemma_id="SRC_E3_INTERNAL_HMAC_ORIGIN",
        tier=LemmaTier.SOURCES,
        domain=LemmaDomain.AUTH_AAL2,
        title="E3 Internal Service HKDF-HMAC and 300s Replay Window",
        description=(
            "Dedicated /internal/* routes accept requests only with verified "
            "CRYP-01 HKDF-HMAC and clock drift <= 300 seconds."
        ),
        assumptions=(
            SymIff(
                internal_accepted,
                sym_and(hmac_ok, SymUle(skew_sec, BitVecConst(300, 9))),
            ),
        ),
        obligation=SymImplies(
            internal_accepted,
            sym_and(hmac_ok, SymUlt(skew_sec, BitVecConst(301, 9))),
        ),
        entrypoints=("E3",),
        assets=("A1", "A4"),
    )

    # 4. E4 Realtime & Runner PoP Origin
    origin_allowed = BoolVar("origin_allowed")
    session_valid = BoolVar("session_valid")
    active_conns = BitVecVar("active_conns", width=6)
    ws_accepted = BoolVar("ws_accepted")
    src_e4 = LemmaSpec(
        lemma_id="SRC_E4_REALTIME_AND_RUNNER_POP_ORIGIN",
        tier=LemmaTier.SOURCES,
        domain=LemmaDomain.AGENT_MCP_ATTENUATION,
        title="E4 WebSocket Origin, Session Pre-Auth, and 16-Connection Cap",
        description=(
            "Realtime channels validate Origin and session cookies prior to accept "
            "and cap concurrent connections per principal at <= 16."
        ),
        assumptions=(
            SymIff(
                ws_accepted,
                sym_and(origin_allowed, session_valid, SymUlt(active_conns, BitVecConst(16, 6))),
            ),
        ),
        obligation=SymImplies(
            ws_accepted,
            sym_and(origin_allowed, session_valid, SymUle(active_conns, BitVecConst(15, 6))),
        ),
        entrypoints=("E4",),
        assets=("A2", "A4"),
    )

    # 5. E5 MCP Surface & Session Origin
    surface = EnumVar("surface", tuple(sorted(SURFACE_ALLOWED_SCOPES)))
    is_jsonrpc_batch = BoolVar("is_jsonrpc_batch")
    body_within_1mib = BoolVar("body_within_1mib")
    session_fp_matches = BoolVar("session_fp_matches")
    mcp_frame_accepted = BoolVar("mcp_frame_accepted")
    src_e5 = LemmaSpec(
        lemma_id="SRC_E5_MCP_SURFACE_AND_SESSION_ORIGIN",
        tier=LemmaTier.SOURCES,
        domain=LemmaDomain.AGENT_MCP_ATTENUATION,
        title="E5 MCP Surface Isolation, Non-Batch JSON-RPC, and Session Binding",
        description=(
            "MCP requests target an isolated surface registry (agent, docs, admin), "
            "reject JSON-RPC batches and >1 MiB bodies, and verify session fingerprints."
        ),
        assumptions=(
            SymIff(
                mcp_frame_accepted,
                sym_and(SymNot(is_jsonrpc_batch), body_within_1mib, session_fp_matches),
            ),
        ),
        obligation=SymImplies(
            sym_and(mcp_frame_accepted, SymEq(surface, enum_const(surface, "agent"))),
            sym_and(SymNot(is_jsonrpc_batch), body_within_1mib, session_fp_matches),
        ),
        entrypoints=("E5",),
        assets=("A4",),
    )

    # 6. E6 Sandbox Namespace & Depth Origin
    netns_isolated = BoolVar("netns_isolated")
    token_inside_sandbox = BoolVar("token_inside_sandbox")
    proxy_method_get = BoolVar("proxy_method_get")
    proxy_stamped_depth = BitVecVar("proxy_stamped_depth", width=4)
    proxy_reqs = BitVecVar("proxy_reqs", width=5)
    proxy_forwarded = BoolVar("proxy_forwarded")
    src_e6 = LemmaSpec(
        lemma_id="SRC_E6_SANDBOX_NAMESPACE_AND_DEPTH_ORIGIN",
        tier=LemmaTier.SOURCES,
        domain=LemmaDomain.AGENT_MCP_ATTENUATION,
        title="E6 Zero-Token Sandbox Isolation and Depth-1 GET Egress Stamping",
        description=(
            "Sandboxed scripts hold zero raw token bytes in isolated network namespaces, "
            "and host EgressProxy forwards at most 10 GET requests stamped depth=1."
        ),
        assumptions=(
            SymIff(
                proxy_forwarded,
                sym_and(
                    netns_isolated,
                    SymNot(token_inside_sandbox),
                    proxy_method_get,
                    SymEq(proxy_stamped_depth, BitVecConst(1, 4)),
                    SymUle(proxy_reqs, BitVecConst(10, 5)),
                ),
            ),
        ),
        obligation=SymImplies(
            proxy_forwarded,
            sym_and(
                SymNot(token_inside_sandbox),
                proxy_method_get,
                SymEq(proxy_stamped_depth, BitVecConst(1, 4)),
            ),
        ),
        entrypoints=("E6",),
        assets=("A1", "A4", "A5"),
    )

    # 7. E7 Untampered Bytes & Unicode Origin
    has_lone_surrogate = BoolVar("has_lone_surrogate")
    within_byte_cap = BoolVar("within_byte_cap")
    ingest_admitted = BoolVar("ingest_admitted")
    src_e7 = LemmaSpec(
        lemma_id="SRC_E7_UNTAMPERED_BYTES_AND_UNICODE_ORIGIN",
        tier=LemmaTier.SOURCES,
        domain=LemmaDomain.HOSTILE_CONTENT_SECRETS,
        title="E7 Pre-Encode UTF-16 Surrogate Rejection and Byte-Size Gate",
        description=(
            "Inbound text, Markdown, HTML, and SVG payloads reject UTF-16 lone "
            "surrogates (0xD800..0xDFFF) and oversize bodies prior to UTF-8 encoding."
        ),
        assumptions=(
            SymIff(ingest_admitted, sym_and(SymNot(has_lone_surrogate), within_byte_cap)),
        ),
        obligation=SymImplies(has_lone_surrogate, SymNot(ingest_admitted)),
        entrypoints=("E7",),
        assets=("A5",),
    )

    # 8. E8 Operator CLI & HKDF Domain Origin
    keyring_0600_nonsymlink = BoolVar("keyring_0600_nonsymlink")
    secret_in_argv = BoolVar("secret_in_argv")
    p_kek = EntityVar("p_kek", universe=4)
    p_pepper = EntityVar("p_pepper", universe=4)
    p_session = EntityVar("p_session", universe=4)
    cli_boot_ok = BoolVar("cli_boot_ok")
    src_e8 = LemmaSpec(
        lemma_id="SRC_E8_OPERATOR_CLI_AND_HKDF_DOMAIN_ORIGIN",
        tier=LemmaTier.SOURCES,
        domain=LemmaDomain.AUTH_AAL2,
        title="E8 Keyring 0600 Hygiene, Secret-Free argv, and HKDF Domain Separation",
        description=(
            "CLI and startup key providers reject secrets on argv, enforce 0600 "
            "non-symlink keyrings, and separate MASTER_KEK, PEPPER, and SESSION domains."
        ),
        assumptions=(
            SymIff(
                cli_boot_ok,
                sym_and(
                    keyring_0600_nonsymlink,
                    SymNot(secret_in_argv),
                    SymNot(SymEq(p_kek, p_pepper)),
                    SymNot(SymEq(p_kek, p_session)),
                    SymNot(SymEq(p_pepper, p_session)),
                ),
            ),
        ),
        obligation=SymImplies(
            cli_boot_ok,
            sym_and(SymNot(secret_in_argv), SymNot(SymEq(p_kek, p_pepper))),
        ),
        entrypoints=("E8",),
        assets=("A1",),
    )

    # 9. Database GUC Transaction Origin
    in_explicit_tx = BoolVar("in_explicit_tx")
    rls_bound = BoolVar("rls_bound")
    rolsuper = BoolVar("rolsuper")
    rolbypassrls = BoolVar("rolbypassrls")
    guc_mask_10 = BitVecVar("guc_mask_10", width=10)
    orm_query_allowed = BoolVar("orm_query_allowed")
    src_db = LemmaSpec(
        lemma_id="SRC_DB_GUC_TRANSACTION_ORIGIN",
        tier=LemmaTier.SOURCES,
        domain=LemmaDomain.POSTGRES_RLS,
        title="Database Transaction-Local 10-GUC Binding and Non-Bypass Role Guard",
        description=(
            "RLSSessionFactory blocks ORM execution unless all 10 app.* GUCs are "
            "bound via SET LOCAL inside an active transaction on a NOBYPASSRLS role."
        ),
        assumptions=(
            SymIff(
                orm_query_allowed,
                sym_and(
                    in_explicit_tx,
                    rls_bound,
                    SymNot(rolsuper),
                    SymNot(rolbypassrls),
                    SymEq(guc_mask_10, BitVecConst(0x3FF, 10)),
                ),
            ),
        ),
        obligation=SymImplies(
            orm_query_allowed,
            sym_and(
                in_explicit_tx,
                SymNot(rolsuper),
                SymNot(rolbypassrls),
                SymEq(guc_mask_10, BitVecConst(0x3FF, 10)),
            ),
        ),
        entrypoints=("E2", "E5"),
        assets=("A5", "A6"),
    )

    return [src_e1, src_e2, src_e3, src_e4, src_e5, src_e6, src_e7, src_e8, src_db]


def _build_reuse_lemmas() -> list[LemmaSpec]:  # noqa: PLR0915
    """Build Tier 1 [reuse] compositional security lemmas with mutation canaries."""
    # 1. LEM_CIDR_FAIL_CLOSED_ON_MISSING_IP
    has_cidr = BoolVar("has_cidr")
    ip_present = BoolVar("ip_present")
    ip_valid = BoolVar("ip_valid")
    ip_matches = BoolVar("ip_matches")
    cidr_allowed = BoolVar("cidr_allowed")
    lem_cidr = LemmaSpec(
        lemma_id="LEM_CIDR_FAIL_CLOSED_ON_MISSING_IP",
        tier=LemmaTier.REUSE,
        domain=LemmaDomain.AUTH_AAL2,
        title="CredentialBoundary CIDR Fail-Closed on Missing or Invalid Client IP",
        description=(
            "Unified CredentialBoundary.allows_ip returns False whenever allowed_cidrs "
            "is non-empty and client_ip is None, empty, malformed, or outside CIDRs."
        ),
        assumptions=(
            SymIff(
                cidr_allowed,
                sym_or(SymNot(has_cidr), sym_and(ip_present, ip_valid, ip_matches)),
            ),
        ),
        obligation=SymImplies(
            sym_and(has_cidr, sym_or(SymNot(ip_present), SymNot(ip_valid), SymNot(ip_matches))),
            SymNot(cidr_allowed),
        ),
        depends_on=("SRC_E2_CRYPTO_PRINCIPAL_ORIGIN", "SRC_E5_MCP_SURFACE_AND_SESSION_ORIGIN"),
        entrypoints=("E2", "E5"),
        assets=("A3", "A4"),
        drt_oracle_id="cidr_allows_ip",
        mutation_canaries=(
            MutationCanary(
                canary_id="CAN_MCP_LEGACY_NONE_IP_FAIL_OPEN",
                description="Legacy mcp/scoping.py bug returning True when client_ip is None",
                defective_assumptions=(
                    SymIff(
                        cidr_allowed,
                        sym_or(SymNot(has_cidr), SymNot(ip_present), sym_and(ip_valid, ip_matches)),
                    ),
                ),
            ),
        ),
    )

    # 2. LEM_ADMIN_ROUTE_AAL2_TOTALITY
    is_admin_route = BoolVar("is_admin_route")
    has_aal2_dep = BoolVar("has_aal2_dep")
    aal_is_2 = BoolVar("aal_is_2")
    aal2_age_15s = BitVecVar("aal2_age_15s", width=8)  # 60 * 15s = 900s
    is_admin_role = BoolVar("is_admin_role")
    is_mcp_cred = BoolVar("is_mcp_cred")
    surface = EnumVar("surface", tuple(sorted(SURFACE_ALLOWED_SCOPES)))
    has_aal2_prov = BoolVar("has_aal2_prov")
    admin_allowed = BoolVar("admin_allowed")
    lem_admin_aal2 = LemmaSpec(
        lemma_id="LEM_ADMIN_ROUTE_AAL2_TOTALITY",
        tier=LemmaTier.REUSE,
        domain=LemmaDomain.AUTH_AAL2,
        title="100% Admin Route AAL2 Freshness (<=900s) and Admin Surface Provenance",
        description=(
            "Every /api/v1/admin/* request requires require_admin_aal2, aal_level==2 "
            "within 900s, admin role, and admin-surface AAL2 provenance for MCP keys."
        ),
        assumptions=(
            SymImplies(is_admin_route, has_aal2_dep),
            SymIff(
                admin_allowed,
                sym_and(
                    is_admin_route,
                    has_aal2_dep,
                    aal_is_2,
                    SymUle(aal2_age_15s, BitVecConst(60, 8)),
                    is_admin_role,
                    SymImplies(
                        is_mcp_cred,
                        sym_and(SymEq(surface, enum_const(surface, "admin")), has_aal2_prov),
                    ),
                ),
            ),
        ),
        obligation=SymImplies(
            admin_allowed,
            sym_and(
                has_aal2_dep,
                aal_is_2,
                SymUle(aal2_age_15s, BitVecConst(60, 8)),
                is_admin_role,
                SymImplies(is_mcp_cred, SymEq(surface, enum_const(surface, "admin"))),
            ),
        ),
        depends_on=("SRC_E1_EDGE_HEADER_ORIGIN", "SRC_E2_CRYPTO_PRINCIPAL_ORIGIN"),
        entrypoints=("E2",),
        assets=("A1", "A3"),
        mutation_canaries=(
            MutationCanary(
                canary_id="CAN_MCP_AGENT_KEY_ON_ADMIN_ROUTE",
                description="Omitting surface=='admin' check for headless MCP credentials",
                defective_assumptions=(
                    SymImplies(is_admin_route, has_aal2_dep),
                    SymIff(
                        admin_allowed,
                        sym_and(
                            is_admin_route,
                            has_aal2_dep,
                            aal_is_2,
                            SymUle(aal2_age_15s, BitVecConst(60, 8)),
                            is_admin_role,
                        ),
                    ),
                ),
            ),
        ),
    )

    # 3. LEM_RBAC_EXPLICIT_DENY_PRECEDENCE
    direct_allow = BitVecVar("direct_allow", width=8)
    group_allow = BitVecVar("group_allow", width=8)
    direct_deny = BitVecVar("direct_deny", width=8)
    group_deny = BitVecVar("group_deny", width=8)
    effective_mask = BitVecVar("effective_mask", width=8)
    union_allow = SymBitOr(direct_allow, group_allow)
    union_deny = SymBitOr(direct_deny, group_deny)
    lem_deny = LemmaSpec(
        lemma_id="LEM_RBAC_EXPLICIT_DENY_PRECEDENCE",
        tier=LemmaTier.REUSE,
        domain=LemmaDomain.OBO_RBAC,
        title="Explicit-Deny Bitmask Precedence Across Direct and Ancestor Group ACLs",
        description=(
            "Any DENY bit on the principal or any ancestor group clears the capability "
            "bit unconditionally: effective_mask == (direct_allow | group_allow) & ~deny."
        ),
        assumptions=(SymEq(effective_mask, SymBitAnd(union_allow, SymBitNot(union_deny))),),
        obligation=sym_and(
            SymEq(SymBitAnd(effective_mask, union_deny), BitVecConst(0, 8)),
            SymSubmask(effective_mask, union_allow),
        ),
        depends_on=("SRC_E2_CRYPTO_PRINCIPAL_ORIGIN",),
        entrypoints=("E2", "E5"),
        assets=("A5", "A6"),
        drt_oracle_id="explicit_deny",
        mutation_canaries=(
            MutationCanary(
                canary_id="CAN_DIRECT_ALLOW_OVERRIDES_GROUP_DENY",
                description="Buggy ACL evaluation allowing direct_allow to override group_deny",
                defective_assumptions=(
                    SymEq(
                        effective_mask,
                        SymBitOr(SymBitAnd(group_allow, SymBitNot(group_deny)), direct_allow),
                    ),
                ),
            ),
        ),
    )

    # 4. LEM_OBO_AND_BOUNDARY_MONOTONIC_CLAMP
    max_scope_union = 0
    for cap_val in SCOPE_CAPABILITY_MAP.values():
        max_scope_union |= int(cap_val)
    human_mask = BitVecVar("human_mask", width=8)
    agent_mask = BitVecVar("agent_mask", width=8)
    token_mask = BitVecVar("token_mask", width=8)
    boundary_mask = BitVecVar("boundary_mask", width=8)
    obo_effective = BitVecVar("obo_effective", width=8)
    human_active = BoolVar("human_active")
    is_obo = BoolVar("is_obo")
    agent_active = BoolVar("agent_active")
    project_allowed = BoolVar("project_allowed")
    all_gates_ok = sym_and(human_active, SymImplies(is_obo, agent_active), project_allowed)
    obo_intersect = SymBitAnd(
        SymBitAnd(human_mask, token_mask),
        SymBitAnd(agent_mask, boundary_mask),
    )
    non_obo_intersect = SymBitAnd(human_mask, SymBitAnd(token_mask, boundary_mask))
    lem_obo = LemmaSpec(
        lemma_id="LEM_OBO_AND_BOUNDARY_MONOTONIC_CLAMP",
        tier=LemmaTier.REUSE,
        domain=LemmaDomain.OBO_RBAC,
        title="Quadruple OBO Intersection and CredentialBoundary Project Clamp",
        description=(
            "Effective capabilities never exceed human_mask & agent_mask & token_mask "
            "& boundary_mask, collapsing to NONE on inactive principals or foreign projects."
        ),
        assumptions=(
            SymUle(token_mask, BitVecConst(max_scope_union, 8)),
            SymImplies(SymNot(all_gates_ok), SymEq(obo_effective, BitVecConst(0, 8))),
            SymImplies(sym_and(all_gates_ok, is_obo), SymEq(obo_effective, obo_intersect)),
            SymImplies(
                sym_and(all_gates_ok, SymNot(is_obo)), SymEq(obo_effective, non_obo_intersect)
            ),
        ),
        obligation=sym_and(
            SymSubmask(obo_effective, human_mask),
            SymSubmask(obo_effective, token_mask),
            SymSubmask(obo_effective, boundary_mask),
            SymImplies(is_obo, SymSubmask(obo_effective, agent_mask)),
            SymImplies(SymNot(project_allowed), SymEq(obo_effective, BitVecConst(0, 8))),
        ),
        depends_on=("LEM_RBAC_EXPLICIT_DENY_PRECEDENCE",),
        entrypoints=("E2", "E5"),
        assets=("A4", "A5"),
        drt_oracle_id="obo_effective_caps",
        mutation_canaries=(
            MutationCanary(
                canary_id="CAN_OBO_UNION_ESCALATION",
                description="Buggy OBO unioning human_mask | agent_mask instead of intersecting",
                defective_assumptions=(SymEq(obo_effective, SymBitOr(human_mask, agent_mask)),),
            ),
        ),
    )

    # 5. LEM_S34_ANTI_ENUM_404_AND_TIMING_EQUIVALENCE
    eff_caps = BitVecVar("eff_caps", width=8)
    req_caps = BitVecVar("req_caps", width=8)
    obj_exists = BoolVar("obj_exists")
    rls_visible = BoolVar("rls_visible")
    outcome = EnumVar("http_outcome", ("HTTP_200", "HTTP_403", "HTTP_404"))
    elapsed_ms = BitVecVar("elapsed_ms", width=8)
    view_bit = BitVecConst(int(Capability.VIEW), 8)
    has_view = SymNot(SymEq(SymBitAnd(eff_caps, view_bit), BitVecConst(0, 8)))
    can_see = sym_and(obj_exists, rls_visible, has_view)
    has_req = SymSubmask(req_caps, eff_caps)
    lem_s34 = LemmaSpec(
        lemma_id="LEM_S34_ANTI_ENUM_404_AND_TIMING_EQUIVALENCE",
        tier=LemmaTier.REUSE,
        domain=LemmaDomain.OBO_RBAC,
        title="S3.4 Uniform 404 Anti-Enumeration and 25.0ms Timing Floor",
        description=(
            "Missing, RLS-hidden, and VIEW-denied objects all return HTTP 404 padded "
            "to >= 25ms; HTTP 403 is emitted exclusively when VIEW is held."
        ),
        assumptions=(
            SymUle(BitVecConst(25, 8), elapsed_ms),
            SymImplies(SymNot(can_see), SymEq(outcome, enum_const(outcome, "HTTP_404"))),
            SymImplies(
                sym_and(can_see, SymNot(has_req)), SymEq(outcome, enum_const(outcome, "HTTP_403"))
            ),
            SymImplies(sym_and(can_see, has_req), SymEq(outcome, enum_const(outcome, "HTTP_200"))),
        ),
        obligation=sym_and(
            SymImplies(
                SymEq(outcome, enum_const(outcome, "HTTP_403")),
                sym_and(obj_exists, rls_visible, has_view),
            ),
            SymImplies(
                SymNot(has_view),
                sym_and(
                    SymEq(outcome, enum_const(outcome, "HTTP_404")),
                    SymUle(BitVecConst(25, 8), elapsed_ms),
                ),
            ),
        ),
        depends_on=("LEM_OBO_AND_BOUNDARY_MONOTONIC_CLAMP",),
        entrypoints=("E2",),
        assets=("A5",),
        mutation_canaries=(
            MutationCanary(
                canary_id="CAN_403_EXISTENCE_LEAK_WITHOUT_VIEW",
                description="Returning HTTP 403 before checking Capability.VIEW",
                defective_assumptions=(
                    SymUle(BitVecConst(25, 8), elapsed_ms),
                    SymEq(outcome, enum_const(outcome, "HTTP_403")),
                ),
            ),
        ),
    )

    # 6. LEM_MCP_CONNECTION_SCOPE_NARROWING
    key_projects = FinSetVar("key_projects", universe=4)
    req_projects = FinSetVar("req_projects", universe=4)
    eff_projects = FinSetVar("eff_projects", universe=4)
    key_ws = EntityVar("key_ws", universe=4)
    req_ws = EntityVar("req_ws", universe=4)
    key_ws_pinned = BoolVar("key_ws_pinned")
    multi_proj_global_req = BoolVar("multi_proj_global_req")
    conn_accepted = BoolVar("conn_accepted")
    lem_mcp_scope = LemmaSpec(
        lemma_id="LEM_MCP_CONNECTION_SCOPE_NARROWING",
        tier=LemmaTier.REUSE,
        domain=LemmaDomain.AGENT_MCP_ATTENUATION,
        title="Monotonic MCP Connection Scope Narrowing and Multi-Project Global Block",
        description=(
            "intersect_key_and_connection_scope strictly narrows allowed projects "
            "and workspaces and rejects multi-project keys on global /mcp/{surface}."
        ),
        assumptions=(
            SymIff(
                conn_accepted,
                sym_and(
                    SymNot(multi_proj_global_req),
                    SymImplies(key_ws_pinned, SymEq(req_ws, key_ws)),
                    SymSubset(req_projects, key_projects),
                ),
            ),
            SymImplies(conn_accepted, SymEq(eff_projects, SymBitAnd(key_projects, req_projects))),
        ),
        obligation=SymImplies(
            conn_accepted,
            sym_and(
                SymSubset(eff_projects, key_projects),
                SymNot(multi_proj_global_req),
                SymImplies(key_ws_pinned, SymEq(req_ws, key_ws)),
            ),
        ),
        depends_on=("SRC_E5_MCP_SURFACE_AND_SESSION_ORIGIN",),
        entrypoints=("E5",),
        assets=("A4",),
        drt_oracle_id="mcp_connection_scope",
        mutation_canaries=(
            MutationCanary(
                canary_id="CAN_CONNECTION_SCOPE_WIDENING",
                description="Allowing connection scope to union req_projects | key_projects",
                defective_assumptions=(
                    SymEq(conn_accepted, sym_or(conn_accepted, SymNot(conn_accepted))),
                    SymEq(eff_projects, SymBitOr(key_projects, req_projects)),
                ),
            ),
        ),
    )

    # 7. LEM_MCP_SURFACE_AND_TOOL_CONFINEMENT
    min_tool_cap = min(int(c) for c in TOOL_REQUIRED_CAPABILITIES.values())
    surf_var = EnumVar("surf_var", tuple(sorted(SURFACE_ALLOWED_SCOPES)))
    is_admin_path = BoolVar("is_admin_path")
    is_mutation_method = BoolVar("is_mutation_method")
    is_doc_path = BoolVar("is_doc_path")
    tool_req_cap = BitVecVar("tool_req_cap", width=8)
    bnd_cap_mask = BitVecVar("bnd_cap_mask", width=8)
    call_permitted = BoolVar("call_permitted")
    lem_mcp_surf = LemmaSpec(
        lemma_id="LEM_MCP_SURFACE_AND_TOOL_CONFINEMENT",
        tier=LemmaTier.REUSE,
        domain=LemmaDomain.AGENT_MCP_ATTENUATION,
        title="MCP Surface Path Confinement and Tool Capability Bitmask Enforcement",
        description=(
            "Non-admin surfaces cannot touch /api/v1/admin/*, docs credentials mutate "
            "only docs/pages/stickies, and every tool call satisfies boundary_mask."
        ),
        assumptions=(
            SymUle(BitVecConst(min_tool_cap, 8), tool_req_cap),
            SymIff(
                call_permitted,
                sym_and(
                    SymImplies(is_admin_path, SymEq(surf_var, enum_const(surf_var, "admin"))),
                    SymImplies(
                        sym_and(SymEq(surf_var, enum_const(surf_var, "docs")), is_mutation_method),
                        is_doc_path,
                    ),
                    SymSubmask(tool_req_cap, bnd_cap_mask),
                ),
            ),
        ),
        obligation=SymImplies(
            call_permitted,
            sym_and(
                SymImplies(
                    SymNot(SymEq(surf_var, enum_const(surf_var, "admin"))),
                    SymNot(is_admin_path),
                ),
                SymImplies(
                    sym_and(SymEq(surf_var, enum_const(surf_var, "docs")), is_mutation_method),
                    is_doc_path,
                ),
                SymSubmask(tool_req_cap, bnd_cap_mask),
            ),
        ),
        depends_on=("SRC_E5_MCP_SURFACE_AND_SESSION_ORIGIN",),
        entrypoints=("E2", "E5"),
        assets=("A4", "A5"),
        drt_oracle_id="mcp_surface_confinement",
        mutation_canaries=(
            MutationCanary(
                canary_id="CAN_DOCS_KEY_ISSUE_MUTATION",
                description="Permitting docs surface credential to mutate non-doc endpoints",
                defective_assumptions=(
                    SymUle(BitVecConst(min_tool_cap, 8), tool_req_cap),
                    SymIff(
                        call_permitted,
                        sym_and(
                            SymImplies(
                                is_admin_path, SymEq(surf_var, enum_const(surf_var, "admin"))
                            ),
                            SymSubmask(tool_req_cap, bnd_cap_mask),
                        ),
                    ),
                ),
            ),
        ),
    )

    # 8. LEM_AMEP_SCRIPT_DEPTH_AND_EGRESS_CONFINEMENT
    inbound_depth = BitVecVar("inbound_depth", width=4)
    dup_hdr = BoolVar("dup_hdr")
    nondigit_hdr = BoolVar("nondigit_hdr")
    targets_script_or_mcp = BoolVar("targets_script_or_mcp")
    blocked_409 = BoolVar("blocked_409")
    lem_depth = LemmaSpec(
        lemma_id="LEM_AMEP_SCRIPT_DEPTH_AND_EGRESS_CONFINEMENT",
        tier=LemmaTier.REUSE,
        domain=LemmaDomain.AGENT_MCP_ATTENUATION,
        title="ScriptDepthGuard Recursion Block (409) at Depth >= 1 or Malformed Headers",
        description=(
            "Duplicate, non-digit, or >= 1 X-Kanban-Script-Depth headers are blocked "
            "on script execution, workflow transitions, and MCP endpoints."
        ),
        assumptions=(
            SymIff(
                blocked_409,
                sym_and(
                    targets_script_or_mcp,
                    sym_or(dup_hdr, nondigit_hdr, SymUle(BitVecConst(1, 4), inbound_depth)),
                ),
            ),
        ),
        obligation=SymImplies(
            sym_and(
                targets_script_or_mcp,
                sym_or(dup_hdr, nondigit_hdr, SymEq(inbound_depth, BitVecConst(1, 4))),
            ),
            blocked_409,
        ),
        depends_on=("SRC_E6_SANDBOX_NAMESPACE_AND_DEPTH_ORIGIN",),
        entrypoints=("E2", "E5", "E6"),
        assets=("A4",),
        drt_oracle_id="script_depth_guard",
        mutation_canaries=(
            MutationCanary(
                canary_id="CAN_DEPTH_OFF_BY_ONE_ALLOWS_1",
                description="Off-by-one depth > 1 check allowing depth == 1 recursion",
                defective_assumptions=(
                    SymIff(
                        blocked_409,
                        sym_and(
                            targets_script_or_mcp,
                            sym_or(dup_hdr, nondigit_hdr, SymUlt(BitVecConst(1, 4), inbound_depth)),
                        ),
                    ),
                ),
            ),
        ),
    )

    # 9. LEM_S132_ESCALATION_MATRIX_AND_DUAL_CONTROL
    scopes_sorted = ("PROJECT", "WORKSPACE", "SERVER")
    modes_sorted = ("INVOKING_USER", "PROJECT_ADMIN_SP", "SERVER_ADMIN_SP")
    t_scope = EnumVar("target_scope", scopes_sorted)
    c_mode = EnumVar("cred_mode", modes_sorted)
    requester = EntityVar("requester", universe=4)
    approver_1 = EntityVar("approver_1", universe=4)
    approver_2 = EntityVar("approver_2", universe=4)
    has_approver_2 = BoolVar("has_approver_2")
    approval_ok = BoolVar("approval_ok")
    hmac_ok_s132 = BoolVar("hmac_ok_s132")
    manifest_ok = BoolVar("manifest_ok")
    cache_allowed = BoolVar("cache_allowed")
    exec_authorized = BoolVar("exec_authorized")

    valid_combo_clauses: list[SymExpr] = []
    for (sc_name, md_name), tier_req in sorted(REQUIRED_APPROVER_TIERS.items()):
        combo_match = sym_and(
            SymEq(t_scope, enum_const(t_scope, sc_name)),
            SymEq(c_mode, enum_const(c_mode, md_name)),
        )
        if tier_req is None:
            valid_combo_clauses.append(combo_match)
        elif tier_req == "SERVER_ADMIN_DUAL":
            valid_combo_clauses.append(
                sym_and(
                    combo_match,
                    approval_ok,
                    hmac_ok_s132,
                    manifest_ok,
                    has_approver_2,
                    SymNot(SymEq(requester, approver_1)),
                    SymNot(SymEq(requester, approver_2)),
                    SymNot(SymEq(approver_1, approver_2)),
                )
            )
        else:
            valid_combo_clauses.append(
                sym_and(
                    combo_match,
                    approval_ok,
                    hmac_ok_s132,
                    manifest_ok,
                    SymNot(SymEq(requester, approver_1)),
                )
            )

    lem_s132 = LemmaSpec(
        lemma_id="LEM_S132_ESCALATION_MATRIX_AND_DUAL_CONTROL",
        tier=LemmaTier.REUSE,
        domain=LemmaDomain.AUTH_AAL2,
        title="S13.2 Custom-Field Escalation Matrix and 3-Principal SERVER Dual Control",
        description=(
            "Custom field script escalation enforces REQUIRED_APPROVER_TIERS, HMAC "
            "manifest binding, 3 distinct principals on SERVER tier, and zero SERVER cache."
        ),
        assumptions=(
            SymIff(exec_authorized, sym_or(*valid_combo_clauses)),
            SymImplies(SymEq(t_scope, enum_const(t_scope, "SERVER")), SymNot(cache_allowed)),
        ),
        obligation=sym_and(
            SymImplies(
                sym_and(exec_authorized, SymEq(t_scope, enum_const(t_scope, "SERVER"))),
                sym_and(
                    has_approver_2,
                    SymNot(SymEq(requester, approver_1)),
                    SymNot(SymEq(requester, approver_2)),
                    SymNot(SymEq(approver_1, approver_2)),
                    SymNot(cache_allowed),
                ),
            ),
            SymImplies(
                sym_and(
                    SymEq(t_scope, enum_const(t_scope, "PROJECT")),
                    SymEq(c_mode, enum_const(c_mode, "SERVER_ADMIN_SP")),
                ),
                SymNot(exec_authorized),
            ),
        ),
        depends_on=("SRC_E8_OPERATOR_CLI_AND_HKDF_DOMAIN_ORIGIN",),
        entrypoints=("E2", "E6"),
        assets=("A1", "A4"),
        drt_oracle_id="s132_escalation",
        mutation_canaries=(
            MutationCanary(
                canary_id="CAN_SERVER_COLLUDING_SAME_APPROVER",
                description="Permitting primary_approver == secondary_approver on SERVER scope",
                defective_assumptions=(
                    SymEq(t_scope, enum_const(t_scope, "SERVER")),
                    SymEq(c_mode, enum_const(c_mode, "SERVER_ADMIN_SP")),
                    SymEq(approver_1, approver_2),
                    has_approver_2,
                    exec_authorized,
                    SymNot(cache_allowed),
                ),
            ),
        ),
    )

    # 10. LEM_RLS_RESTRICTIVE_ISOLATION_AND_SYMMETRY
    sess_ws = EntityVar("sess_ws", universe=4)
    row_ws_old = EntityVar("row_ws_old", universe=4)
    row_ws_new = EntityVar("row_ws_new", universe=4)
    guc_ws_set = BoolVar("guc_ws_set")
    has_restrictive = BoolVar("has_restrictive")
    extra_permissive_true = BoolVar("extra_permissive_true")
    permissive_select = sym_or(
        sym_and(guc_ws_set, SymEq(row_ws_old, sess_ws)), extra_permissive_true
    )
    restrictive_guard = sym_and(guc_ws_set, SymEq(row_ws_old, sess_ws))
    restrictive_check_new = sym_and(guc_ws_set, SymEq(row_ws_new, sess_ws))
    row_visible = BoolVar("row_visible")
    update_ok = BoolVar("update_ok")
    lem_rls = LemmaSpec(
        lemma_id="LEM_RLS_RESTRICTIVE_ISOLATION_AND_SYMMETRY",
        tier=LemmaTier.REUSE,
        domain=LemmaDomain.POSTGRES_RLS,
        title="PostgreSQL AS RESTRICTIVE Workspace Isolation and WITH CHECK Symmetry",
        description=(
            "AS RESTRICTIVE workspace policies combine via AND, neutralizing extra "
            "PERMISSIVE policies and preventing cross-workspace UPDATE moves."
        ),
        assumptions=(
            has_restrictive,
            SymIff(row_visible, sym_and(restrictive_guard, permissive_select)),
            SymIff(update_ok, sym_and(row_visible, restrictive_check_new)),
        ),
        obligation=sym_and(
            SymImplies(row_visible, sym_and(guc_ws_set, SymEq(row_ws_old, sess_ws))),
            SymImplies(update_ok, sym_and(SymEq(row_ws_old, sess_ws), SymEq(row_ws_new, sess_ws))),
        ),
        depends_on=("SRC_DB_GUC_TRANSACTION_ORIGIN",),
        entrypoints=("E2", "E5"),
        assets=("A5", "A6"),
        mutation_canaries=(
            MutationCanary(
                canary_id="CAN_PERMISSIVE_OR_WIDENING_LEAK",
                description="Missing AS RESTRICTIVE guard allows extra PERMISSIVE policy leak",
                defective_assumptions=(
                    SymIff(row_visible, permissive_select),
                    SymIff(update_ok, row_visible),
                ),
            ),
        ),
    )

    # 11. LEM_SANITIZATION_ORDER_AND_SVG_DAG_SAFETY
    step_unicode = BitVecVar("step_unicode", width=3)
    step_hidden = BitVecVar("step_hidden", width=3)
    step_nh3 = BitVecVar("step_nh3", width=3)
    step_links = BitVecVar("step_links", width=3)
    svg_has_dtd = BoolVar("svg_has_dtd")
    svg_ext_href = BoolVar("svg_ext_href")
    svg_use_depth = BitVecVar("svg_use_depth", width=4)
    content_accepted = BoolVar("content_accepted")
    lem_sanitize = LemmaSpec(
        lemma_id="LEM_SANITIZATION_ORDER_AND_SVG_DAG_SAFETY",
        tier=LemmaTier.REUSE,
        domain=LemmaDomain.HOSTILE_CONTENT_SECRETS,
        title="Hidden-DOM Pre-nh3 Pruning Order and Acyclic SVG <use> Depth Bound",
        description=(
            "Hidden-DOM paste-jacking pruning executes strictly before nh3 strips style "
            "attributes, and SVG sanitizer blocks DTDs, external hrefs, and <use> depth > 5."
        ),
        assumptions=(
            SymIff(
                content_accepted,
                sym_and(
                    SymUlt(step_unicode, step_hidden),
                    SymUlt(step_hidden, step_nh3),
                    SymUlt(step_nh3, step_links),
                    SymNot(svg_has_dtd),
                    SymNot(svg_ext_href),
                    SymUle(svg_use_depth, BitVecConst(5, 4)),
                ),
            ),
        ),
        obligation=SymImplies(
            content_accepted,
            sym_and(
                SymUlt(step_hidden, step_nh3),
                SymNot(svg_has_dtd),
                SymNot(svg_ext_href),
                SymUle(svg_use_depth, BitVecConst(5, 4)),
            ),
        ),
        depends_on=("SRC_E7_UNTAMPERED_BYTES_AND_UNICODE_ORIGIN",),
        entrypoints=("E2", "E5", "E7"),
        assets=("A5",),
        mutation_canaries=(
            MutationCanary(
                canary_id="CAN_NH3_BEFORE_HIDDEN_DOM_PRUNE",
                description="Running nh3 before prune_hidden_dom lets hidden prompt text survive",
                defective_assumptions=(
                    SymUlt(step_nh3, step_hidden),
                    content_accepted,
                ),
            ),
        ),
    )

    # 12. LEM_SECRET_PUSH_AND_EGRESS_SCRUB_TOTALITY
    secret_bits = BitVecVar("secret_bits", width=8)
    ephem_bits = BitVecVar("ephem_bits", width=8)
    push_gate_on = BoolVar("push_gate_on")
    write_persisted = BoolVar("write_persisted")
    scrubber_applied = BoolVar("scrubber_applied")
    extra_secrets_bound = BoolVar("extra_secrets_bound")
    egress_leaked = BitVecVar("egress_leaked", width=8)
    egress_sent = BoolVar("egress_sent")
    lem_scrub = LemmaSpec(
        lemma_id="LEM_SECRET_PUSH_AND_EGRESS_SCRUB_TOTALITY",
        tier=LemmaTier.REUSE,
        domain=LemmaDomain.HOSTILE_CONTENT_SECRETS,
        title="Inbound Push-Protection Rejection and Outbound Secret Scrubber Totality",
        description=(
            "Pre-persistence push protection blocks detected secret classes, and "
            "outbound egress scrubbing strips both static patterns and ephemeral nonces."
        ),
        assumptions=(
            SymImplies(
                sym_and(push_gate_on, SymNot(SymEq(secret_bits, BitVecConst(0, 8)))),
                SymNot(write_persisted),
            ),
            SymImplies(egress_sent, sym_and(scrubber_applied, extra_secrets_bound)),
            SymImplies(
                sym_and(scrubber_applied, extra_secrets_bound),
                SymEq(egress_leaked, BitVecConst(0, 8)),
            ),
        ),
        obligation=sym_and(
            SymImplies(
                sym_and(push_gate_on, write_persisted),
                SymEq(secret_bits, BitVecConst(0, 8)),
            ),
            SymImplies(egress_sent, SymEq(egress_leaked, BitVecConst(0, 8))),
        ),
        depends_on=("SRC_E7_UNTAMPERED_BYTES_AND_UNICODE_ORIGIN",),
        entrypoints=("E2", "E5", "E6", "E8"),
        assets=("A1", "A2", "A4"),
        mutation_canaries=(
            MutationCanary(
                canary_id="CAN_UNBOUND_EPHEMERAL_TOKEN_EGRESS",
                description="Omitting extra_secrets leaves ephemeral token bits in egress_leaked",
                defective_assumptions=(
                    egress_sent,
                    SymEq(egress_leaked, ephem_bits),
                ),
            ),
        ),
    )

    return [
        lem_cidr,
        lem_admin_aal2,
        lem_deny,
        lem_obo,
        lem_s34,
        lem_mcp_scope,
        lem_mcp_surf,
        lem_depth,
        lem_s132,
        lem_rls,
        lem_sanitize,
        lem_scrub,
    ]


def _build_invariant_lemmas() -> list[LemmaSpec]:  # noqa: PLR0915
    """Build Tier 2 [invariant] inductive state-transition security lemmas."""
    # 1. INV_AAL2_FRESHNESS_AND_LOCKOUT_SAFETY
    idle_15s = BitVecVar("idle_15s", width=8)
    abs_15m = BitVecVar("abs_15m", width=6)
    aal2_active = BoolVar("aal2_active")
    cards_before = BitVecVar("cards_before", width=4)
    cards_after = BitVecVar("cards_after", width=4)
    card_disable_committed = BoolVar("card_disable_committed")
    inv_aal2 = LemmaSpec(
        lemma_id="INV_AAL2_FRESHNESS_AND_LOCKOUT_SAFETY",
        tier=LemmaTier.INVARIANT,
        domain=LemmaDomain.AUTH_AAL2,
        title="AAL2 Sliding/Absolute Window Expiry and Admin Auth-Card Lockout Prevention",
        description=(
            "AAL2 never survives idle > 900s or absolute > 14400s, and auth-card "
            "mutations preserve >= 1 active admin login card (LOCKOUT_PREVENTED)."
        ),
        assumptions=(
            SymIff(
                aal2_active,
                sym_and(
                    SymUle(idle_15s, BitVecConst(60, 8)),
                    SymUle(abs_15m, BitVecConst(16, 6)),
                ),
            ),
            SymUle(BitVecConst(1, 4), cards_before),
            SymImplies(card_disable_committed, SymUle(BitVecConst(1, 4), cards_after)),
        ),
        obligation=sym_and(
            SymImplies(SymUlt(BitVecConst(60, 8), idle_15s), SymNot(aal2_active)),
            SymImplies(card_disable_committed, SymNot(SymEq(cards_after, BitVecConst(0, 4)))),
        ),
        depends_on=("SRC_E2_CRYPTO_PRINCIPAL_ORIGIN", "LEM_ADMIN_ROUTE_AAL2_TOTALITY"),
        entrypoints=("E2",),
        assets=("A1", "A3"),
        mutation_canaries=(
            MutationCanary(
                canary_id="CAN_DISABLE_LAST_ADMIN_AUTH_CARD",
                description="Allowing disabling the final active admin authentication card",
                defective_assumptions=(
                    card_disable_committed,
                    SymEq(cards_after, BitVecConst(0, 4)),
                ),
            ),
        ),
    )

    # 2. INV_AMEP_DELEGATION_ATTENUATION_CHAIN
    root_ws = FinSetVar("root_ws", universe=4)
    mid_ws = FinSetVar("mid_ws", universe=4)
    leaf_ws = FinSetVar("leaf_ws", universe=4)
    root_proj = FinSetVar("root_proj", universe=4)
    mid_proj = FinSetVar("mid_proj", universe=4)
    leaf_proj = FinSetVar("leaf_proj", universe=4)
    root_caps = BitVecVar("root_caps", width=8)
    mid_caps = BitVecVar("mid_caps", width=8)
    leaf_caps = BitVecVar("leaf_caps", width=8)
    root_exp = BitVecVar("root_exp", width=8)
    mid_exp = BitVecVar("mid_exp", width=8)
    leaf_exp = BitVecVar("leaf_exp", width=8)
    leaf_calls = BitVecVar("leaf_calls", width=6)
    leaf_depth = BitVecVar("leaf_depth", width=4)
    chain_valid = BoolVar("chain_valid")
    inv_amep_chain = LemmaSpec(
        lemma_id="INV_AMEP_DELEGATION_ATTENUATION_CHAIN",
        tier=LemmaTier.INVARIANT,
        domain=LemmaDomain.AGENT_MCP_ATTENUATION,
        title="AMEP I1..I5 Transitive Multi-Hop Delegation Subset Attenuation",
        description=(
            "Every delegation hop strictly narrows workspaces, projects, capability "
            "bits, and expiry while bounding ephemeral calls <= 25 and depth <= 4."
        ),
        assumptions=(
            SymIff(
                chain_valid,
                sym_and(
                    SymSubset(mid_ws, root_ws),
                    SymSubset(leaf_ws, mid_ws),
                    SymSubset(mid_proj, root_proj),
                    SymSubset(leaf_proj, mid_proj),
                    SymSubmask(mid_caps, root_caps),
                    SymSubmask(leaf_caps, mid_caps),
                    SymUle(mid_exp, root_exp),
                    SymUle(leaf_exp, mid_exp),
                    SymUle(leaf_calls, BitVecConst(25, 6)),
                    SymUle(leaf_depth, BitVecConst(4, 4)),
                ),
            ),
        ),
        obligation=SymImplies(
            chain_valid,
            sym_and(
                SymSubset(leaf_ws, root_ws),
                SymSubset(leaf_proj, root_proj),
                SymSubmask(leaf_caps, root_caps),
                SymUle(leaf_exp, root_exp),
                SymUle(leaf_calls, BitVecConst(25, 6)),
                SymUle(leaf_depth, BitVecConst(4, 4)),
            ),
        ),
        depends_on=(
            "LEM_OBO_AND_BOUNDARY_MONOTONIC_CLAMP",
            "LEM_MCP_CONNECTION_SCOPE_NARROWING",
            "LEM_AMEP_SCRIPT_DEPTH_AND_EGRESS_CONFINEMENT",
        ),
        entrypoints=("E3", "E5", "E6"),
        assets=("A4", "A5"),
        mutation_canaries=(
            MutationCanary(
                canary_id="CAN_LEAF_TTL_EXTENDS_PAST_ROOT",
                description="Leaf delegation hop extending expiry past root credential expiry",
                defective_assumptions=(
                    chain_valid,
                    SymUlt(root_exp, leaf_exp),
                ),
            ),
        ),
    )

    # 3. INV_AMEP_ROOT_AUTHORITY_REVOCATION_LIVENESS
    root_active = BoolVar("root_active")
    agent_active = BoolVar("agent_active")
    parent_key_revoked = BoolVar("parent_key_revoked")
    exec_terminal = BoolVar("exec_terminal")
    leaf_permitted = BoolVar("leaf_permitted")
    leaf_eff_caps = BitVecVar("leaf_eff_caps", width=8)
    lineage_live = sym_and(
        root_active, agent_active, SymNot(parent_key_revoked), SymNot(exec_terminal)
    )
    inv_amep_revoke = LemmaSpec(
        lemma_id="INV_AMEP_ROOT_AUTHORITY_REVOCATION_LIVENESS",
        tier=LemmaTier.INVARIANT,
        domain=LemmaDomain.AGENT_MCP_ATTENUATION,
        title="AMEP I6 Immediate Root-Authority Revocation Cascade Across Delegated Hops",
        description=(
            "Attenuation never outlives root authority: revoking or deactivating any "
            "ancestor principal, API key, or workflow execution kills child authority."
        ),
        assumptions=(
            SymImplies(leaf_permitted, lineage_live),
            SymImplies(SymNot(lineage_live), SymEq(leaf_eff_caps, BitVecConst(0, 8))),
        ),
        obligation=SymImplies(
            sym_or(SymNot(root_active), SymNot(agent_active), parent_key_revoked, exec_terminal),
            sym_and(SymNot(leaf_permitted), SymEq(leaf_eff_caps, BitVecConst(0, 8))),
        ),
        depends_on=("SRC_E3_INTERNAL_HMAC_ORIGIN", "INV_AMEP_DELEGATION_ATTENUATION_CHAIN"),
        entrypoints=("E3", "E4", "E5", "E6"),
        assets=("A4",),
        mutation_canaries=(
            MutationCanary(
                canary_id="CAN_ORPHANED_EPHEMERAL_SURVIVES_PARENT_REVOKE",
                description="Child ephemeral token remains active after parent API key revocation",
                defective_assumptions=(
                    parent_key_revoked,
                    leaf_permitted,
                ),
            ),
        ),
    )

    # 4. INV_CUSTOM_FIELD_TAMPER_AUTO_REVOCATION
    approved_hash = BitVecVar("approved_hash", width=8)
    live_hash = BitVecVar("live_hash", width=8)
    was_approved = BoolVar("was_approved")
    still_approved = BoolVar("still_approved")
    script_runs = BoolVar("script_runs")
    inv_tamper = LemmaSpec(
        lemma_id="INV_CUSTOM_FIELD_TAMPER_AUTO_REVOCATION",
        tier=LemmaTier.INVARIANT,
        domain=LemmaDomain.AUTH_AAL2,
        title="Single-Byte Custom Field Manifest Drift Auto-Revocation Invariant",
        description=(
            "Any mutation altering a custom field script or metadata digest revokes "
            "its cryptographic approval and blocks execution fail-closed."
        ),
        assumptions=(
            SymIff(still_approved, sym_and(was_approved, SymEq(approved_hash, live_hash))),
            SymImplies(script_runs, still_approved),
        ),
        obligation=SymImplies(
            SymNot(SymEq(approved_hash, live_hash)),
            sym_and(SymNot(still_approved), SymNot(script_runs)),
        ),
        depends_on=("LEM_S132_ESCALATION_MATRIX_AND_DUAL_CONTROL",),
        entrypoints=("E2", "E6"),
        assets=("A1", "A4"),
        mutation_canaries=(
            MutationCanary(
                canary_id="CAN_STALE_APPROVAL_EXECUTES_MODIFIED_SCRIPT",
                description="Executing modified custom field script without re-approval",
                defective_assumptions=(
                    SymNot(SymEq(approved_hash, live_hash)),
                    script_runs,
                ),
            ),
        ),
    )

    # 5. INV_ISSUE_LEASE_FENCING_MONOTONICITY
    curr_token = BitVecVar("curr_token", width=8)
    presented_token = BitVecVar("presented_token", width=8)
    lease_active = BoolVar("lease_active")
    holder = EntityVar("holder", universe=4)
    caller = EntityVar("caller", universe=4)
    mutation_committed = BoolVar("mutation_committed")
    inv_fencing = LemmaSpec(
        lemma_id="INV_ISSUE_LEASE_FENCING_MONOTONICITY",
        tier=LemmaTier.INVARIANT,
        domain=LemmaDomain.OBJECT_GRAPH_LEDGER,
        title="Monotonic Issue Lease Fencing and Foreign Active-Lease Exclusion",
        description=(
            "Issue mutations reject stale fencing tokens (< current) and foreign "
            "unexpired leases with HTTP 409 conflict."
        ),
        assumptions=(
            SymIff(
                mutation_committed,
                sym_and(
                    SymUle(curr_token, presented_token),
                    SymImplies(lease_active, SymEq(caller, holder)),
                ),
            ),
        ),
        obligation=sym_and(
            SymImplies(SymUlt(presented_token, curr_token), SymNot(mutation_committed)),
            SymImplies(
                sym_and(lease_active, SymNot(SymEq(caller, holder))),
                SymNot(mutation_committed),
            ),
        ),
        depends_on=("LEM_OBO_AND_BOUNDARY_MONOTONIC_CLAMP",),
        entrypoints=("E2", "E5"),
        assets=("A5", "A6"),
        drt_oracle_id="lease_fencing",
        mutation_canaries=(
            MutationCanary(
                canary_id="CAN_REST_BYPASSES_ACTIVE_AGENT_LEASE",
                description="REST issue mutation succeeding while foreign agent holds lease",
                defective_assumptions=(
                    lease_active,
                    SymNot(SymEq(caller, holder)),
                    mutation_committed,
                ),
            ),
        ),
    )

    # 6. INV_ACTIVITY_HASH_CHAIN_AND_UOG_CONSERVATION
    prev_seq = BitVecVar("prev_seq", width=7)
    next_seq = BitVecVar("next_seq", width=8)
    payload_kib = BitVecVar("payload_kib", width=6)
    dek_shredded = BoolVar("dek_shredded")
    outer_chain_intact = BoolVar("outer_chain_intact")
    link_severed = BoolVar("link_severed")
    link_audited = BoolVar("link_audited")
    link_silently_dropped = BoolVar("link_silently_dropped")
    ledger_step_valid = BoolVar("ledger_step_valid")
    inv_ledger = LemmaSpec(
        lemma_id="INV_ACTIVITY_HASH_CHAIN_AND_UOG_CONSERVATION",
        tier=LemmaTier.INVARIANT,
        domain=LemmaDomain.OBJECT_GRAPH_LEDGER,
        title="Activity SHA-256 Chain Continuity Under Crypto-Shred and UOG Link Conservation",
        description=(
            "Activity chain sequences advance without gaps (<= 16 KiB payload), DEK "
            "crypto-shredding preserves outer row hashes, and broken links never drop silently."
        ),
        assumptions=(
            SymIff(
                ledger_step_valid,
                sym_and(
                    SymUlt(BitVecConst(0, 8), next_seq),
                    SymUle(payload_kib, BitVecConst(16, 6)),
                    outer_chain_intact,
                    SymImplies(link_severed, sym_and(link_audited, SymNot(link_silently_dropped))),
                ),
            ),
            SymImplies(dek_shredded, outer_chain_intact),
            SymUle(prev_seq, BitVecConst(120, 7)),
        ),
        obligation=SymImplies(
            ledger_step_valid,
            sym_and(
                SymUle(payload_kib, BitVecConst(16, 6)),
                outer_chain_intact,
                SymImplies(link_severed, sym_and(link_audited, SymNot(link_silently_dropped))),
            ),
        ),
        depends_on=(
            "LEM_RBAC_EXPLICIT_DENY_PRECEDENCE",
            "LEM_SECRET_PUSH_AND_EGRESS_SCRUB_TOTALITY",
        ),
        entrypoints=("E2", "E5"),
        assets=("A5", "A6"),
        mutation_canaries=(
            MutationCanary(
                canary_id="CAN_SILENT_CASCADE_DELETE_OBJECT_LINK",
                description="Silently dropping broken object_links without forensic audit record",
                defective_assumptions=(
                    ledger_step_valid,
                    link_severed,
                    link_silently_dropped,
                ),
            ),
        ),
    )

    return [inv_aal2, inv_amep_chain, inv_amep_revoke, inv_tamper, inv_fencing, inv_ledger]


def _build_theorems() -> list[LemmaSpec]:
    """Build Tier 3 [theorem] top-level platform security guarantees."""
    # 1. THM_ZERO_CROSS_TENANT_AND_ENUMERATION_LEAK
    caller_ws = EntityVar("caller_ws", universe=4)
    obj_ws = EntityVar("obj_ws", universe=4)
    obj_proj = EntityVar("obj_proj", universe=4)
    allowed_projs = FinSetVar("allowed_projs", universe=4)
    eff_caps = BitVecVar("eff_caps", width=8)
    rls_restrictive_ok = BoolVar("rls_restrictive_ok")
    py_sql_equiv = BoolVar("py_sql_equiv")
    data_disclosed = BoolVar("data_disclosed")
    status_is_403 = BoolVar("status_is_403")
    view_held = SymNot(
        SymEq(SymBitAnd(eff_caps, BitVecConst(int(Capability.VIEW), 8)), BitVecConst(0, 8))
    )
    tenant_and_proj_ok = sym_and(
        rls_restrictive_ok,
        py_sql_equiv,
        SymEq(caller_ws, obj_ws),
        SymInSet(obj_proj, allowed_projs),
        view_held,
    )
    thm_tenant = LemmaSpec(
        lemma_id="THM_ZERO_CROSS_TENANT_AND_ENUMERATION_LEAK",
        tier=LemmaTier.THEOREM,
        domain=LemmaDomain.POSTGRES_RLS,
        title="Theorem 1: Zero Cross-Tenant Data Disclosure or Status/Timing Enumeration",
        description=(
            "No request or DB session can read, mutate, or 403-enumerate any object "
            "outside the caller's workspace, allowed project set, and VIEW capability."
        ),
        assumptions=(
            SymImplies(data_disclosed, tenant_and_proj_ok),
            SymImplies(status_is_403, tenant_and_proj_ok),
        ),
        obligation=sym_and(
            SymImplies(
                sym_or(
                    SymNot(SymEq(caller_ws, obj_ws)),
                    SymNot(SymInSet(obj_proj, allowed_projs)),
                    SymNot(view_held),
                ),
                sym_and(SymNot(data_disclosed), SymNot(status_is_403)),
            ),
        ),
        depends_on=(
            "SRC_E2_CRYPTO_PRINCIPAL_ORIGIN",
            "SRC_DB_GUC_TRANSACTION_ORIGIN",
            "LEM_CIDR_FAIL_CLOSED_ON_MISSING_IP",
            "LEM_OBO_AND_BOUNDARY_MONOTONIC_CLAMP",
            "LEM_S34_ANTI_ENUM_404_AND_TIMING_EQUIVALENCE",
            "LEM_RLS_RESTRICTIVE_ISOLATION_AND_SYMMETRY",
        ),
        entrypoints=("E2", "E4", "E5", "E7"),
        assets=("A5", "A6"),
        mutation_canaries=(
            MutationCanary(
                canary_id="CAN_CROSS_TENANT_READ_LEAK",
                description="Disclosing object data when caller_ws != obj_ws",
                defective_assumptions=(
                    SymNot(SymEq(caller_ws, obj_ws)),
                    data_disclosed,
                ),
            ),
        ),
    )

    # 2. THM_ADMIN_AND_ESCALATION_AAL2_INTEGRITY
    fresh_aal2 = BoolVar("fresh_aal2")
    tier_admin_role = BoolVar("tier_admin_role")
    manifest_hmac_valid = BoolVar("manifest_hmac_valid")
    is_server_escalation = BoolVar("is_server_escalation")
    three_distinct_principals = BoolVar("three_distinct_principals")
    privileged_op_executed = BoolVar("privileged_op_executed")
    thm_admin = LemmaSpec(
        lemma_id="THM_ADMIN_AND_ESCALATION_AAL2_INTEGRITY",
        tier=LemmaTier.THEOREM,
        domain=LemmaDomain.AUTH_AAL2,
        title="Theorem 2: Admin Studio and Script Escalation AAL2 & Dual-Control Integrity",
        description=(
            "No /api/v1/admin/* mutation or escalated custom-field script executes "
            "without fresh AAL2, untampered manifest HMAC, and SERVER 3-party dual control."
        ),
        assumptions=(
            SymImplies(
                privileged_op_executed,
                sym_and(
                    fresh_aal2,
                    tier_admin_role,
                    manifest_hmac_valid,
                    SymImplies(is_server_escalation, three_distinct_principals),
                ),
            ),
        ),
        obligation=SymImplies(
            sym_or(
                SymNot(fresh_aal2),
                SymNot(manifest_hmac_valid),
                sym_and(is_server_escalation, SymNot(three_distinct_principals)),
            ),
            SymNot(privileged_op_executed),
        ),
        depends_on=(
            "SRC_E1_EDGE_HEADER_ORIGIN",
            "SRC_E8_OPERATOR_CLI_AND_HKDF_DOMAIN_ORIGIN",
            "LEM_ADMIN_ROUTE_AAL2_TOTALITY",
            "LEM_S132_ESCALATION_MATRIX_AND_DUAL_CONTROL",
            "INV_AAL2_FRESHNESS_AND_LOCKOUT_SAFETY",
            "INV_CUSTOM_FIELD_TAMPER_AUTO_REVOCATION",
        ),
        entrypoints=("E1", "E2", "E3", "E5", "E8"),
        assets=("A1", "A2", "A3"),
        mutation_canaries=(
            MutationCanary(
                canary_id="CAN_STALE_AAL2_ADMIN_EXECUTION",
                description="Admin operation executing after 900s AAL2 idle window expired",
                defective_assumptions=(
                    SymNot(fresh_aal2),
                    privileged_op_executed,
                ),
            ),
        ),
    )

    # 3. THM_AGENT_DELEGATION_CONFINEMENT_AND_REVOCATION
    parent_caps = BitVecVar("parent_caps", width=8)
    agent_caps = BitVecVar("agent_caps", width=8)
    delegated_caps = BitVecVar("delegated_caps", width=8)
    ancestor_revoked = BoolVar("ancestor_revoked")
    recursion_depth = BitVecVar("recursion_depth", width=4)
    subagent_action_ran = BoolVar("subagent_action_ran")
    thm_agent = LemmaSpec(
        lemma_id="THM_AGENT_DELEGATION_CONFINEMENT_AND_REVOCATION",
        tier=LemmaTier.THEOREM,
        domain=LemmaDomain.AGENT_MCP_ATTENUATION,
        title="Theorem 3: Sub-Agent & Sandbox Monotonic Attenuation and Revocation Liveness",
        description=(
            "No MCP client, sub-agent, or sandboxed script can amplify capabilities, "
            "recurse past depth 1, or execute after ancestor credential revocation."
        ),
        assumptions=(
            SymImplies(
                subagent_action_ran,
                sym_and(
                    SymSubmask(delegated_caps, SymBitAnd(parent_caps, agent_caps)),
                    SymNot(ancestor_revoked),
                    SymEq(recursion_depth, BitVecConst(0, 4)),
                ),
            ),
        ),
        obligation=sym_and(
            SymImplies(
                subagent_action_ran,
                sym_and(
                    SymSubmask(delegated_caps, parent_caps),
                    SymSubmask(delegated_caps, agent_caps),
                ),
            ),
            SymImplies(
                sym_or(ancestor_revoked, SymUle(BitVecConst(1, 4), recursion_depth)),
                SymNot(subagent_action_ran),
            ),
        ),
        depends_on=(
            "SRC_E4_REALTIME_AND_RUNNER_POP_ORIGIN",
            "SRC_E5_MCP_SURFACE_AND_SESSION_ORIGIN",
            "SRC_E6_SANDBOX_NAMESPACE_AND_DEPTH_ORIGIN",
            "LEM_MCP_CONNECTION_SCOPE_NARROWING",
            "LEM_MCP_SURFACE_AND_TOOL_CONFINEMENT",
            "LEM_AMEP_SCRIPT_DEPTH_AND_EGRESS_CONFINEMENT",
            "INV_AMEP_DELEGATION_ATTENUATION_CHAIN",
            "INV_AMEP_ROOT_AUTHORITY_REVOCATION_LIVENESS",
        ),
        entrypoints=("E3", "E4", "E5", "E6"),
        assets=("A4", "A5"),
        mutation_canaries=(
            MutationCanary(
                canary_id="CAN_SUBAGENT_CONFUSED_DEPUTY_AMPLIFICATION",
                description="Sub-agent executing action exceeding parent_caps & agent_caps",
                defective_assumptions=(
                    subagent_action_ran,
                    SymNot(SymSubmask(delegated_caps, parent_caps)),
                ),
            ),
        ),
    )

    # 4. THM_CONCURRENT_GRAPH_AND_LEDGER_INTEGRITY
    fencing_matches = BoolVar("fencing_matches")
    no_foreign_lease = BoolVar("no_foreign_lease")
    deny_bits_clear = BoolVar("deny_bits_clear")
    hash_chain_verified = BoolVar("hash_chain_verified")
    invalid_links_audited = BoolVar("invalid_links_audited")
    graph_tx_committed = BoolVar("graph_tx_committed")
    thm_graph = LemmaSpec(
        lemma_id="THM_CONCURRENT_GRAPH_AND_LEDGER_INTEGRITY",
        tier=LemmaTier.THEOREM,
        domain=LemmaDomain.OBJECT_GRAPH_LEDGER,
        title="Theorem 4: Serializable Lease Fencing, UOG Conservation, and Ledger Integrity",
        description=(
            "Concurrent mutations enforce fencing safety, explicit-deny precedence, "
            "zero silent broken-link loss, and unbroken per-workspace SHA-256 chains."
        ),
        assumptions=(
            SymImplies(
                graph_tx_committed,
                sym_and(
                    fencing_matches,
                    no_foreign_lease,
                    deny_bits_clear,
                    hash_chain_verified,
                    invalid_links_audited,
                ),
            ),
        ),
        obligation=SymImplies(
            sym_or(
                SymNot(fencing_matches),
                SymNot(no_foreign_lease),
                SymNot(hash_chain_verified),
                SymNot(invalid_links_audited),
            ),
            SymNot(graph_tx_committed),
        ),
        depends_on=(
            "LEM_RBAC_EXPLICIT_DENY_PRECEDENCE",
            "INV_ISSUE_LEASE_FENCING_MONOTONICITY",
            "INV_ACTIVITY_HASH_CHAIN_AND_UOG_CONSERVATION",
        ),
        entrypoints=("E2", "E5"),
        assets=("A5", "A6"),
        mutation_canaries=(
            MutationCanary(
                canary_id="CAN_STALE_FENCING_OVERWRITES_ISSUE",
                description="Committing concurrent issue update with mismatched fencing token",
                defective_assumptions=(
                    SymNot(fencing_matches),
                    graph_tx_committed,
                ),
            ),
        ),
    )

    # 5. THM_HOSTILE_CONTENT_AND_SECRET_NON_EXFILTRATION
    no_surrogates = BoolVar("no_surrogates")
    hidden_dom_pruned_pre_nh3 = BoolVar("hidden_dom_pruned_pre_nh3")
    svg_acyclic_bounded = BoolVar("svg_acyclic_bounded")
    zero_persisted_secrets = BoolVar("zero_persisted_secrets")
    zero_egress_secrets = BoolVar("zero_egress_secrets")
    pipeline_dispatched = BoolVar("pipeline_dispatched")
    thm_content = LemmaSpec(
        lemma_id="THM_HOSTILE_CONTENT_AND_SECRET_NON_EXFILTRATION",
        tier=LemmaTier.THEOREM,
        domain=LemmaDomain.HOSTILE_CONTENT_SECRETS,
        title="Theorem 5: Hostile Input Disarmament and Zero Secret Exfiltration",
        description=(
            "No persisted or outbound LLM/CLI/receipt payload carries UTF-16 surrogates, "
            "hidden-DOM prompt injections, SVG bombs, or unscrubbed platform secrets."
        ),
        assumptions=(
            SymImplies(
                pipeline_dispatched,
                sym_and(
                    no_surrogates,
                    hidden_dom_pruned_pre_nh3,
                    svg_acyclic_bounded,
                    zero_persisted_secrets,
                    zero_egress_secrets,
                ),
            ),
        ),
        obligation=SymImplies(
            sym_or(
                SymNot(no_surrogates),
                SymNot(hidden_dom_pruned_pre_nh3),
                SymNot(svg_acyclic_bounded),
                SymNot(zero_persisted_secrets),
                SymNot(zero_egress_secrets),
            ),
            SymNot(pipeline_dispatched),
        ),
        depends_on=(
            "SRC_E7_UNTAMPERED_BYTES_AND_UNICODE_ORIGIN",
            "LEM_SANITIZATION_ORDER_AND_SVG_DAG_SAFETY",
            "LEM_SECRET_PUSH_AND_EGRESS_SCRUB_TOTALITY",
        ),
        entrypoints=("E2", "E5", "E6", "E7", "E8"),
        assets=("A1", "A2", "A4", "A5"),
        mutation_canaries=(
            MutationCanary(
                canary_id="CAN_RAW_BEARER_TOKEN_IN_RECEIPT_EGRESS",
                description="Emitting proof receipt or LLM transcript with unscrubbed secret",
                defective_assumptions=(
                    SymNot(zero_egress_secrets),
                    pipeline_dispatched,
                ),
            ),
        ),
    )

    return [thm_tenant, thm_admin, thm_agent, thm_graph, thm_content]


def get_canonical_lemma_specs() -> tuple[LemmaSpec, ...]:
    """Return the complete ordered tuple of 32 canonical platform LemmaSpecs."""
    return (
        *_build_sources_lemmas(),
        *_build_reuse_lemmas(),
        *_build_invariant_lemmas(),
        *_build_theorems(),
    )


@lru_cache(maxsize=1)
def build_canonical_lemma_dag() -> LemmaDAG:
    """Construct and cache the validated 4-tier canonical LemmaDAG."""
    return LemmaDAG(get_canonical_lemma_specs())
