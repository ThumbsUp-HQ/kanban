"""Authoritative 4-tier QF_BV security lemma and theorem catalog for Kanban.

Covers all 8 Entrypoint Tiers (E1..E8) and all 6 Asset Domains (A1..A6) across:
- Tier 0 `[sources]`: 9 trust-boundary origin and GUC typing lemmas (all canary-backed),
- Tier 1 `[reuse]`: 17 compositional authorization, RLS, MCP/KAN-906, and RPC lemmas,
- Tier 2 `[invariant]`: 8 inductive state-transition and p6_60..p6_68 migration invariants, and
- Tier 3 `[theorem]`: 5 top-level multi-stage platform security theorems,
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


def _bv_succ_eq(prev_bv: SymExpr, next_bv: SymExpr) -> SymExpr:
    """Exact overflow-safe unsigned successor predicate `next_bv == prev_bv + 1` in pure QF_BV.

    Uses the disjoint carry-ripple identity `(~prev & next) == 2^k AND (prev & ~next) == 2^k - 1`
    for `k in 0..width-1`, rejecting wraparound at `prev == 2^width - 1`.
    """
    width = prev_bv.bit_width
    up_bits = SymBitAnd(SymBitNot(prev_bv), next_bv)
    down_bits = SymBitAnd(prev_bv, SymBitNot(next_bv))
    return sym_or(
        *(
            sym_and(
                SymEq(up_bits, BitVecConst(1 << k, width)),
                SymEq(down_bits, BitVecConst((1 << k) - 1, width)),
            )
            for k in range(width)
        )
    )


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
            SymIff(
                edge_forwarded,
                sym_and(
                    internal_hdrs_stripped,
                    SymImplies(port_443, SymNot(is_internal_path)),
                    SymImplies(SymNot(port_443), mtls_verified),
                ),
            ),
        ),
        obligation=sym_and(
            SymImplies(
                sym_and(edge_forwarded, port_443),
                sym_and(internal_hdrs_stripped, SymNot(is_internal_path)),
            ),
            SymImplies(
                sym_and(edge_forwarded, SymNot(port_443)),
                sym_and(internal_hdrs_stripped, mtls_verified),
            ),
        ),
        entrypoints=("E1",),
        assets=("A1", "A3"),
        mutation_canaries=(
            MutationCanary(
                canary_id="CAN_EDGE_UNSTRIPPED_INTERNAL_HEADERS",
                description="Forwarding :443 ingress without stripping spoofed internal headers",
                defective_assumptions=(
                    SymIff(
                        edge_forwarded,
                        sym_and(
                            SymImplies(port_443, SymNot(is_internal_path)),
                            SymImplies(SymNot(port_443), mtls_verified),
                        ),
                    ),
                ),
            ),
        ),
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
            sym_and(
                cred_verified,
                SymNot(mfa_pending),
                SymUle(BitVecConst(1, 2), aal_level),
                SymUle(aal_level, BitVecConst(2, 2)),
            ),
        ),
        entrypoints=("E2",),
        assets=("A3",),
        mutation_canaries=(
            MutationCanary(
                canary_id="CAN_MFA_PENDING_ACCESSES_NON_MFA_ROUTE",
                description="Permitting mfa_pending pre-auth token to access non-MFA API routes",
                defective_assumptions=(
                    SymIff(
                        principal_accepted,
                        sym_and(
                            cred_verified,
                            sym_or(
                                SymEq(aal_level, BitVecConst(1, 2)),
                                SymEq(aal_level, BitVecConst(2, 2)),
                            ),
                        ),
                    ),
                ),
            ),
        ),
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
        mutation_canaries=(
            MutationCanary(
                canary_id="CAN_STALE_INTERNAL_HMAC_REPLAY_ACCEPTED",
                description="Accepting /internal/* request with clock skew > 300 seconds",
                defective_assumptions=(
                    SymIff(
                        internal_accepted,
                        sym_and(hmac_ok, SymUle(skew_sec, BitVecConst(450, 9))),
                    ),
                ),
            ),
        ),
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
        mutation_canaries=(
            MutationCanary(
                canary_id="CAN_WS_ORIGIN_SKIPPED_OR_CAP_OFF_BY_ONE",
                description=(
                    "Accepting WebSocket upgrade without Origin check or at 16 active conns"
                ),
                defective_assumptions=(
                    SymIff(
                        ws_accepted,
                        sym_and(session_valid, SymUle(active_conns, BitVecConst(16, 6))),
                    ),
                ),
            ),
        ),
    )

    # 5. E5 MCP Surface & Session Origin (tightened across all 3 surfaces + key_surface binding)
    surfaces_tuple = tuple(sorted(SURFACE_ALLOWED_SCOPES))
    surface = EnumVar("surface", surfaces_tuple)
    key_surface = EnumVar("key_surface", surfaces_tuple)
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
            "MCP requests target an isolated surface registry matching credential "
            "surface (agent, docs, admin), reject JSON-RPC batches and >1 MiB bodies, "
            "and verify stateless HMAC session fingerprints."
        ),
        assumptions=(
            SymIff(
                mcp_frame_accepted,
                sym_and(
                    SymEq(surface, key_surface),
                    SymNot(is_jsonrpc_batch),
                    body_within_1mib,
                    session_fp_matches,
                ),
            ),
        ),
        obligation=SymImplies(
            mcp_frame_accepted,
            sym_and(
                SymEq(surface, key_surface),
                SymNot(is_jsonrpc_batch),
                body_within_1mib,
                session_fp_matches,
            ),
        ),
        entrypoints=("E5",),
        assets=("A4",),
        mutation_canaries=(
            MutationCanary(
                canary_id="CAN_MCP_CROSS_SURFACE_OR_BATCH_ACCEPTED",
                description="Accepting MCP frame when credential surface != endpoint surface",
                defective_assumptions=(
                    SymIff(
                        mcp_frame_accepted,
                        sym_and(SymNot(is_jsonrpc_batch), body_within_1mib, session_fp_matches),
                    ),
                ),
            ),
        ),
    )

    # 6. E6 Sandbox Namespace & Depth Origin (tightened: netns_isolated + <= 10 GET reqs in goal)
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
                netns_isolated,
                SymNot(token_inside_sandbox),
                proxy_method_get,
                SymEq(proxy_stamped_depth, BitVecConst(1, 4)),
                SymUle(proxy_reqs, BitVecConst(10, 5)),
            ),
        ),
        entrypoints=("E6",),
        assets=("A1", "A4", "A5"),
        mutation_canaries=(
            MutationCanary(
                canary_id="CAN_SANDBOX_UNISOLATED_NETNS_OR_EXCESS_REQS",
                description="Forwarding sandbox egress without netns isolation or > 10 requests",
                defective_assumptions=(
                    SymIff(
                        proxy_forwarded,
                        sym_and(
                            SymNot(token_inside_sandbox),
                            proxy_method_get,
                            SymEq(proxy_stamped_depth, BitVecConst(1, 4)),
                            SymUle(proxy_reqs, BitVecConst(15, 5)),
                        ),
                    ),
                ),
            ),
        ),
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
        obligation=SymImplies(
            sym_or(has_lone_surrogate, SymNot(within_byte_cap)),
            SymNot(ingest_admitted),
        ),
        entrypoints=("E7",),
        assets=("A5",),
        mutation_canaries=(
            MutationCanary(
                canary_id="CAN_LONE_SURROGATE_ADMITTED_PRE_UTF8",
                description="Admitting UTF-16 lone surrogate payload when within byte cap",
                defective_assumptions=(SymIff(ingest_admitted, within_byte_cap),),
            ),
        ),
    )

    # 8. E8 Operator CLI & HKDF Domain Origin (tightened: keyring + all 3 HKDF inequalities)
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
            sym_and(
                keyring_0600_nonsymlink,
                SymNot(secret_in_argv),
                SymNot(SymEq(p_kek, p_pepper)),
                SymNot(SymEq(p_kek, p_session)),
                SymNot(SymEq(p_pepper, p_session)),
            ),
        ),
        entrypoints=("E8",),
        assets=("A1",),
        mutation_canaries=(
            MutationCanary(
                canary_id="CAN_SYMLINK_KEYRING_OR_SHARED_SESSION_KEY",
                description="Booting with world-readable/symlink keyring or p_kek == p_session",
                defective_assumptions=(
                    SymIff(
                        cli_boot_ok,
                        sym_and(SymNot(secret_in_argv), SymNot(SymEq(p_kek, p_pepper))),
                    ),
                ),
            ),
        ),
    )

    # 9. Database GUC Transaction Origin (tightened: rls_bound + force_rls_active in goal)
    in_explicit_tx = BoolVar("in_explicit_tx")
    rls_bound = BoolVar("rls_bound")
    force_rls_active = BoolVar("force_rls_active")
    rolsuper = BoolVar("rolsuper")
    rolbypassrls = BoolVar("rolbypassrls")
    guc_mask_10 = BitVecVar("guc_mask_10", width=10)
    orm_query_allowed = BoolVar("orm_query_allowed")
    src_db = LemmaSpec(
        lemma_id="SRC_DB_GUC_TRANSACTION_ORIGIN",
        tier=LemmaTier.SOURCES,
        domain=LemmaDomain.POSTGRES_RLS,
        title="Database Transaction-Local 10-GUC Binding and FORCE RLS Non-Bypass Guard",
        description=(
            "RLSSessionFactory blocks ORM execution unless all 10 app.* GUCs are "
            "bound via SET LOCAL inside an active FORCE RLS transaction on a NOBYPASSRLS role."
        ),
        assumptions=(
            SymIff(
                orm_query_allowed,
                sym_and(
                    in_explicit_tx,
                    rls_bound,
                    force_rls_active,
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
                rls_bound,
                force_rls_active,
                SymNot(rolsuper),
                SymNot(rolbypassrls),
                SymEq(guc_mask_10, BitVecConst(0x3FF, 10)),
            ),
        ),
        entrypoints=("E2", "E5"),
        assets=("A5", "A6"),
        mutation_canaries=(
            MutationCanary(
                canary_id="CAN_UNBOUND_RLS_SESSION_EXECUTES_ORM",
                description=(
                    "Allowing ORM query execution when rls_bound or force_rls_active is off"
                ),
                defective_assumptions=(
                    SymIff(
                        orm_query_allowed,
                        sym_and(
                            in_explicit_tx,
                            SymNot(rolsuper),
                            SymNot(rolbypassrls),
                            SymEq(guc_mask_10, BitVecConst(0x3FF, 10)),
                        ),
                    ),
                ),
            ),
        ),
    )

    return [src_e1, src_e2, src_e3, src_e4, src_e5, src_e6, src_e7, src_e8, src_db]


def _build_kan906_and_p6_reuse_lemmas() -> list[LemmaSpec]:
    """Build Tier 1 [reuse] lemmas covering KAN-906 (scoping/DSL, dsn, proof) and p6_63..68."""
    # 13. LEM_MCP_NESTED_KEY_AND_DSL_CONFINEMENT (KAN-906 mcp/scoping.py + query_dsl.py)
    key_allow_set = FinSetVar("key_allow_set", universe=2)
    top_proj = EntityVar("top_proj", universe=2)
    child_proj = EntityVar("child_proj", universe=2)
    link_proj = EntityVar("link_proj", universe=2)
    dsl_proj = EntityVar("dsl_proj", universe=2)
    has_children = BoolVar("has_children")
    has_links = BoolVar("has_links")
    has_dsl_proj = BoolVar("has_dsl_proj")
    ephemeral_empty_allowlist = BoolVar("ephemeral_empty_allowlist")
    dsl_has_ctrl_or_surrogate = BoolVar("dsl_has_ctrl_or_surrogate")
    scoped_call_admitted = BoolVar("scoped_call_admitted")
    lem_kan906_mcp = LemmaSpec(
        lemma_id="LEM_MCP_NESTED_KEY_AND_DSL_CONFINEMENT",
        tier=LemmaTier.REUSE,
        domain=LemmaDomain.AGENT_MCP_ATTENUATION,
        title="KAN-906 Nested children[]/links[]/DSL Project-Key Confinement and Control Gate",
        description=(
            "CredentialBoundary and MCP scoping enforce project_key_allowlist across "
            "top-level args, nested children[], inline links[], and search_tickets DSL, "
            "failing closed on empty ephemeral allowlists and raw control/surrogate chars."
        ),
        assumptions=(
            SymIff(
                scoped_call_admitted,
                sym_and(
                    SymNot(ephemeral_empty_allowlist),
                    SymNot(dsl_has_ctrl_or_surrogate),
                    SymInSet(top_proj, key_allow_set),
                    SymImplies(has_children, SymInSet(child_proj, key_allow_set)),
                    SymImplies(has_links, SymInSet(link_proj, key_allow_set)),
                    SymImplies(has_dsl_proj, SymInSet(dsl_proj, key_allow_set)),
                ),
            ),
        ),
        obligation=sym_and(
            SymImplies(
                scoped_call_admitted,
                sym_and(
                    SymNot(ephemeral_empty_allowlist),
                    SymNot(dsl_has_ctrl_or_surrogate),
                    SymInSet(top_proj, key_allow_set),
                    SymImplies(has_children, SymInSet(child_proj, key_allow_set)),
                    SymImplies(has_links, SymInSet(link_proj, key_allow_set)),
                    SymImplies(has_dsl_proj, SymInSet(dsl_proj, key_allow_set)),
                ),
            ),
            SymImplies(
                sym_or(ephemeral_empty_allowlist, dsl_has_ctrl_or_surrogate),
                SymNot(scoped_call_admitted),
            ),
        ),
        depends_on=(
            "SRC_E5_MCP_SURFACE_AND_SESSION_ORIGIN",
            "LEM_MCP_CONNECTION_SCOPE_NARROWING",
        ),
        entrypoints=("E5",),
        assets=("A4", "A5"),
        mutation_canaries=(
            MutationCanary(
                canary_id="CAN_CHILDREN_OR_DSL_FOREIGN_PROJECT_BYPASS",
                description="Omitting nested children[] or search_tickets DSL project key check",
                defective_assumptions=(
                    SymIff(
                        scoped_call_admitted,
                        sym_and(
                            SymNot(dsl_has_ctrl_or_surrogate),
                            SymInSet(top_proj, key_allow_set),
                        ),
                    ),
                ),
            ),
        ),
    )

    # 14. LEM_DSN_SECRET_FILE_AND_HOST_HYGIENE (KAN-906 database/dsn.py)
    mode_is_0600_or_0400 = BoolVar("mode_is_0600_or_0400")
    is_regular_nonsymlink = BoolVar("is_regular_nonsymlink")
    owner_matches_euid = BoolVar("owner_matches_euid")
    has_unicode_line_sep = BoolVar("has_unicode_line_sep")
    host_has_port_or_pct = BoolVar("host_has_port_or_pct")
    dsn_resolved = BoolVar("dsn_resolved")
    lem_kan906_dsn = LemmaSpec(
        lemma_id="LEM_DSN_SECRET_FILE_AND_HOST_HYGIENE",
        tier=LemmaTier.REUSE,
        domain=LemmaDomain.HOSTILE_CONTENT_SECRETS,
        title="KAN-906 Secret-File 0600/0400 Ownership, Unicode Line-Sep, and Host Validation",
        description=(
            "database/dsn.py *_FILE readers enforce regular non-symlink {0600, 0400} "
            "files owned by effective UID, reject U+0085/U+2028/U+2029 in single-line "
            "secrets, and reject :port or % smuggling in KANBAN_DB_HOST."
        ),
        assumptions=(
            SymIff(
                dsn_resolved,
                sym_and(
                    mode_is_0600_or_0400,
                    is_regular_nonsymlink,
                    owner_matches_euid,
                    SymNot(has_unicode_line_sep),
                    SymNot(host_has_port_or_pct),
                ),
            ),
        ),
        obligation=SymImplies(
            dsn_resolved,
            sym_and(
                mode_is_0600_or_0400,
                is_regular_nonsymlink,
                owner_matches_euid,
                SymNot(has_unicode_line_sep),
                SymNot(host_has_port_or_pct),
            ),
        ),
        depends_on=(
            "SRC_E7_UNTAMPERED_BYTES_AND_UNICODE_ORIGIN",
            "SRC_E8_OPERATOR_CLI_AND_HKDF_DOMAIN_ORIGIN",
        ),
        entrypoints=("E7", "E8"),
        assets=("A1", "A6"),
        mutation_canaries=(
            MutationCanary(
                canary_id="CAN_DSN_GROUP_READABLE_OR_HOST_PORT_SMUGGLE",
                description="Accepting 0640 secret file or :port smuggling in KANBAN_DB_HOST",
                defective_assumptions=(
                    SymIff(
                        dsn_resolved,
                        sym_and(is_regular_nonsymlink, owner_matches_euid),
                    ),
                ),
            ),
        ),
    )

    # 15. LEM_RC_PROOF_CONTRADICTION_AND_FENCE_INTEGRITY (KAN-906 kanban/issues/proof.py)
    open_fence_len = BitVecVar("open_fence_len", width=3)
    close_fence_len = BitVecVar("close_fence_len", width=3)
    fence_closed = BoolVar("fence_closed")
    verdict_is_ready = BoolVar("verdict_is_ready")
    grade_is_passing = BoolVar("grade_is_passing")
    has_contradiction_marker = BoolVar("has_contradiction_marker")
    artifacts_trimmed_list = BoolVar("artifacts_trimmed_list")
    proof_certified_ready = BoolVar("proof_certified_ready")
    lem_kan906_proof = LemmaSpec(
        lemma_id="LEM_RC_PROOF_CONTRADICTION_AND_FENCE_INTEGRITY",
        tier=LemmaTier.REUSE,
        domain=LemmaDomain.AGENT_MCP_ATTENUATION,
        title="KAN-906 Reality Checker Exact Fence-Length Matching and Contradiction Rejection",
        description=(
            "validate_reality_checker_report closes Markdown fences only when closing "
            "backtick/tilde count >= opening count (>= 3), requires trimmed list "
            "artifacts and passing grade, and rejects NOT-READY/NEEDS-WORK/FAIL-* markers."
        ),
        assumptions=(
            SymUle(BitVecConst(3, 3), open_fence_len),
            SymIff(fence_closed, SymUle(open_fence_len, close_fence_len)),
            SymIff(
                proof_certified_ready,
                sym_and(
                    verdict_is_ready,
                    grade_is_passing,
                    SymNot(has_contradiction_marker),
                    artifacts_trimmed_list,
                ),
            ),
        ),
        obligation=sym_and(
            SymImplies(
                SymUlt(close_fence_len, open_fence_len),
                SymNot(fence_closed),
            ),
            SymImplies(
                proof_certified_ready,
                sym_and(
                    verdict_is_ready,
                    grade_is_passing,
                    SymNot(has_contradiction_marker),
                    artifacts_trimmed_list,
                ),
            ),
        ),
        depends_on=("SRC_E7_UNTAMPERED_BYTES_AND_UNICODE_ORIGIN",),
        entrypoints=("E2", "E5", "E7"),
        assets=("A4", "A5"),
        mutation_canaries=(
            MutationCanary(
                canary_id="CAN_FOUR_BACKTICK_FENCE_PREMATURE_CLOSE",
                description=(
                    "Closing 4-backtick outer fence on 3-backtick inner marker or FAIL-GATE"
                ),
                defective_assumptions=(
                    SymUle(BitVecConst(3, 3), open_fence_len),
                    SymIff(fence_closed, SymUle(BitVecConst(3, 3), close_fence_len)),
                    SymIff(proof_certified_ready, sym_and(verdict_is_ready, grade_is_passing)),
                ),
            ),
        ),
    )

    # 16. LEM_P6_63_64_MANIFEST_RPC_GUEST_CONFINEMENT (p6_63 + p6_64)
    sess_ws_rpc = EntityVar("sess_ws_rpc", universe=4)
    obj_ws_rpc = EntityVar("obj_ws_rpc", universe=4)
    caller_p = EntityVar("caller_p", universe=4)
    binding_p = EntityVar("binding_p", universe=4)
    caller_has_obj_view = BoolVar("caller_has_obj_view")
    non_guest_on_target_proj = BoolVar("non_guest_on_target_proj")
    has_role_on_other_proj = BoolVar("has_role_on_other_proj")
    custom_null_system_role = BoolVar("custom_null_system_role")
    rpc_row_returned = BoolVar("rpc_row_returned")
    lem_p6_63_64 = LemmaSpec(
        lemma_id="LEM_P6_63_64_MANIFEST_RPC_GUEST_CONFINEMENT",
        tier=LemmaTier.REUSE,
        domain=LemmaDomain.POSTGRES_RLS,
        title="p6_63..p6_64 AccessManifest Role-Bindings RPC Per-Project Guest Confinement",
        description=(
            "list_objects_manifest_role_bindings(UUID[]) enforces active workspace + "
            "object VIEW, scopes guest checks per project so mixed-project arrays never "
            "leak peer bindings, and rejects custom system_role IS NULL guest elevation."
        ),
        assumptions=(
            SymImplies(custom_null_system_role, SymNot(non_guest_on_target_proj)),
            SymIff(
                rpc_row_returned,
                sym_and(
                    SymEq(obj_ws_rpc, sess_ws_rpc),
                    caller_has_obj_view,
                    sym_or(non_guest_on_target_proj, SymEq(binding_p, caller_p)),
                ),
            ),
        ),
        obligation=sym_and(
            SymImplies(
                rpc_row_returned,
                sym_and(SymEq(obj_ws_rpc, sess_ws_rpc), caller_has_obj_view),
            ),
            SymImplies(
                sym_and(
                    rpc_row_returned,
                    SymNot(non_guest_on_target_proj),
                    sym_or(has_role_on_other_proj, custom_null_system_role),
                ),
                SymEq(binding_p, caller_p),
            ),
        ),
        depends_on=(
            "SRC_DB_GUC_TRANSACTION_ORIGIN",
            "LEM_RLS_RESTRICTIVE_ISOLATION_AND_SYMMETRY",
        ),
        entrypoints=("E2", "E5"),
        assets=("A5", "A6"),
        mutation_canaries=(
            MutationCanary(
                canary_id="CAN_MIXED_ARRAY_GUEST_PEER_BINDING_LEAK",
                description="Allowing role on Project A to disclose peer bindings on Project B",
                defective_assumptions=(
                    SymIff(
                        rpc_row_returned,
                        sym_and(
                            SymEq(obj_ws_rpc, sess_ws_rpc),
                            caller_has_obj_view,
                            sym_or(
                                non_guest_on_target_proj,
                                has_role_on_other_proj,
                                SymEq(binding_p, caller_p),
                            ),
                        ),
                    ),
                ),
            ),
        ),
    )

    # 17. LEM_P6_68_SYSTEM_SETTINGS_DECOY_SALT_AAL2 (p6_68 + p6_69 hardening contract)
    is_privileged_owner = BoolVar("is_privileged_owner")
    is_server_admin = BoolVar("is_server_admin")
    aal_is_2_settings = BoolVar("aal_is_2_settings")
    decoy_salt_disclosed = BoolVar("decoy_salt_disclosed")
    settings_upsert_ok = BoolVar("settings_upsert_ok")
    settings_auth_ok = sym_or(is_privileged_owner, sym_and(is_server_admin, aal_is_2_settings))
    lem_p6_68 = LemmaSpec(
        lemma_id="LEM_P6_68_SYSTEM_SETTINGS_DECOY_SALT_AAL2",
        tier=LemmaTier.REUSE,
        domain=LemmaDomain.AUTH_AAL2,
        title="p6_68 System Settings Decoy Salt Redaction and AAL2 Upsert Guard",
        description=(
            "kb_auth.system_settings_get withholds fake_env_decoy_salt from unprivileged "
            "or AAL1 sessions, and kb_auth.system_settings_upsert requires AAL2 server "
            "admin or privileged owner authority."
        ),
        assumptions=(
            SymImplies(decoy_salt_disclosed, settings_auth_ok),
            SymIff(settings_upsert_ok, settings_auth_ok),
        ),
        obligation=SymImplies(
            sym_and(
                SymNot(is_privileged_owner),
                sym_or(SymNot(is_server_admin), SymNot(aal_is_2_settings)),
            ),
            sym_and(SymNot(decoy_salt_disclosed), SymNot(settings_upsert_ok)),
        ),
        depends_on=(
            "SRC_DB_GUC_TRANSACTION_ORIGIN",
            "LEM_ADMIN_ROUTE_AAL2_TOTALITY",
        ),
        entrypoints=("E2", "E8"),
        assets=("A1", "A3", "A6"),
        mutation_canaries=(
            MutationCanary(
                canary_id="CAN_DECOY_SALT_EXPOSED_TO_AAL1_READER",
                description="Returning fake_env_decoy_salt or permitting upsert on AAL1 session",
                defective_assumptions=(
                    decoy_salt_disclosed,
                    SymNot(is_privileged_owner),
                    SymNot(aal_is_2_settings),
                ),
            ),
        ),
    )

    return [lem_kan906_mcp, lem_kan906_dsn, lem_kan906_proof, lem_p6_63_64, lem_p6_68]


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

    # 2. LEM_ADMIN_ROUTE_AAL2_TOTALITY (tightened: has_aal2_prov + minted_aal_is_2 in goal)
    is_admin_route = BoolVar("is_admin_route")
    has_aal2_dep = BoolVar("has_aal2_dep")
    aal_is_2 = BoolVar("aal_is_2")
    aal2_age_15s = BitVecVar("aal2_age_15s", width=8)  # 60 * 15s = 900s
    is_admin_role = BoolVar("is_admin_role")
    is_mcp_cred = BoolVar("is_mcp_cred")
    surface = EnumVar("surface", tuple(sorted(SURFACE_ALLOWED_SCOPES)))
    has_aal2_prov = BoolVar("has_aal2_prov")
    minted_aal_is_2 = BoolVar("minted_aal_is_2")
    admin_allowed = BoolVar("admin_allowed")
    lem_admin_aal2 = LemmaSpec(
        lemma_id="LEM_ADMIN_ROUTE_AAL2_TOTALITY",
        tier=LemmaTier.REUSE,
        domain=LemmaDomain.AUTH_AAL2,
        title="100% Admin Route AAL2 Freshness (<=900s) and Minted-AAL2 Surface Provenance",
        description=(
            "Every /api/v1/admin/* request requires require_admin_aal2, aal_level==2 "
            "within 900s, admin role, and minted-at-AAL2 admin-surface provenance for MCP keys."
        ),
        assumptions=(
            SymImplies(is_admin_route, has_aal2_dep),
            SymImplies(has_aal2_prov, minted_aal_is_2),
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
                        sym_and(
                            SymEq(surface, enum_const(surface, "admin")),
                            has_aal2_prov,
                            minted_aal_is_2,
                        ),
                    ),
                ),
            ),
        ),
        obligation=SymImplies(
            admin_allowed,
            sym_and(
                is_admin_route,
                has_aal2_dep,
                aal_is_2,
                SymUle(aal2_age_15s, BitVecConst(60, 8)),
                is_admin_role,
                SymImplies(
                    is_mcp_cred,
                    sym_and(
                        SymEq(surface, enum_const(surface, "admin")),
                        has_aal2_prov,
                        minted_aal_is_2,
                    ),
                ),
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
            MutationCanary(
                canary_id="CAN_ADMIN_API_KEY_MINTED_AT_AAL1_PROMOTED",
                description="Implicitly promoting surface=='admin' API key minted at AAL1",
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
                            SymImplies(
                                is_mcp_cred,
                                SymEq(surface, enum_const(surface, "admin")),
                            ),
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

    # 5. LEM_S34_ANTI_ENUM_404_AND_TIMING_EQUIVALENCE (tightened: HTTP_200, HTTP_403, ~can_see)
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
        title="S3.4 Uniform 404 Anti-Enumeration, 200 Capability Gate, and 25.0ms Timing Floor",
        description=(
            "Missing, RLS-hidden, and VIEW-denied objects all return HTTP 404 padded "
            "to >= 25ms; HTTP 403 requires VIEW without req_caps; HTTP 200 requires both."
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
                SymEq(outcome, enum_const(outcome, "HTTP_200")),
                sym_and(obj_exists, rls_visible, has_view, has_req),
            ),
            SymImplies(
                SymEq(outcome, enum_const(outcome, "HTTP_403")),
                sym_and(obj_exists, rls_visible, has_view, SymNot(has_req)),
            ),
            SymImplies(
                SymNot(can_see),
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
            MutationCanary(
                canary_id="CAN_200_WITHOUT_REQUIRED_CAPABILITY",
                description="Returning HTTP 200 when VIEW is held without required mutation bit",
                defective_assumptions=(
                    SymUle(BitVecConst(25, 8), elapsed_ms),
                    SymImplies(SymNot(can_see), SymEq(outcome, enum_const(outcome, "HTTP_404"))),
                    SymImplies(can_see, SymEq(outcome, enum_const(outcome, "HTTP_200"))),
                ),
            ),
        ),
    )

    # 6. LEM_MCP_CONNECTION_SCOPE_NARROWING
    key_projects = FinSetVar("key_projects", universe=4)
    req_projects = FinSetVar("req_projects", universe=4)
    eff_projects = FinSetVar("eff_projects", universe=4)
    empty_projects = BitVecConst(0, 4)
    key_ws = EntityVar("key_ws", universe=4)
    req_ws = EntityVar("req_ws", universe=4)
    key_ws_pinned = BoolVar("key_ws_pinned")
    multi_proj_global_req = BoolVar("multi_proj_global_req")
    conn_accepted = BoolVar("conn_accepted")
    key_has_projects = SymNot(SymEq(key_projects, empty_projects))
    req_has_projects = SymNot(SymEq(req_projects, empty_projects))
    lem_mcp_scope = LemmaSpec(
        lemma_id="LEM_MCP_CONNECTION_SCOPE_NARROWING",
        tier=LemmaTier.REUSE,
        domain=LemmaDomain.AGENT_MCP_ATTENUATION,
        title="Monotonic MCP Connection Scope Narrowing and Multi-Project Global Block",
        description=(
            "intersect_key_and_connection_scope strictly narrows allowed projects "
            "and workspaces, rejects project-pinned keys in workspace-wide mode, "
            "and rejects multi-project keys on global /mcp/{surface}."
        ),
        assumptions=(
            SymIff(
                conn_accepted,
                sym_and(
                    SymNot(multi_proj_global_req),
                    SymImplies(key_ws_pinned, SymEq(req_ws, key_ws)),
                    SymSubset(req_projects, key_projects),
                    SymImplies(key_has_projects, req_has_projects),
                ),
            ),
            SymImplies(conn_accepted, SymEq(eff_projects, SymBitAnd(key_projects, req_projects))),
        ),
        obligation=SymImplies(
            conn_accepted,
            sym_and(
                SymSubset(eff_projects, key_projects),
                SymImplies(key_has_projects, req_has_projects),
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

    # 8. LEM_AMEP_SCRIPT_DEPTH_AND_EGRESS_CONFINEMENT (tightened across all inbound_depth >= 1)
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
        obligation=sym_and(
            SymImplies(
                sym_and(
                    targets_script_or_mcp,
                    sym_or(dup_hdr, nondigit_hdr, SymUle(BitVecConst(1, 4), inbound_depth)),
                ),
                blocked_409,
            ),
            SymImplies(
                sym_and(targets_script_or_mcp, SymNot(blocked_409)),
                sym_and(
                    SymNot(dup_hdr),
                    SymNot(nondigit_hdr),
                    SymEq(inbound_depth, BitVecConst(0, 4)),
                ),
            ),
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
            MutationCanary(
                canary_id="CAN_DEPTH_EXACT_1_ALLOWS_DEPTH_2",
                description="Exact depth == 1 equality check allowing inbound_depth >= 2 bypass",
                defective_assumptions=(
                    SymIff(
                        blocked_409,
                        sym_and(
                            targets_script_or_mcp,
                            sym_or(dup_hdr, nondigit_hdr, SymEq(inbound_depth, BitVecConst(1, 4))),
                        ),
                    ),
                ),
            ),
        ),
    )

    # 9. LEM_S132_ESCALATION_MATRIX_AND_DUAL_CONTROL (tightened across all scopes & modes)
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

    is_escalated_single = sym_or(
        SymEq(t_scope, enum_const(t_scope, "WORKSPACE")),
        sym_and(
            SymEq(t_scope, enum_const(t_scope, "PROJECT")),
            SymEq(c_mode, enum_const(c_mode, "PROJECT_ADMIN_SP")),
        ),
    )
    is_invalid_server_sp_combo = sym_and(
        SymEq(c_mode, enum_const(c_mode, "SERVER_ADMIN_SP")),
        sym_or(
            SymEq(t_scope, enum_const(t_scope, "PROJECT")),
            SymEq(t_scope, enum_const(t_scope, "WORKSPACE")),
        ),
    )
    lem_s132 = LemmaSpec(
        lemma_id="LEM_S132_ESCALATION_MATRIX_AND_DUAL_CONTROL",
        tier=LemmaTier.REUSE,
        domain=LemmaDomain.AUTH_AAL2,
        title="S13.2 Custom-Field Escalation Matrix and 3-Principal SERVER Dual Control",
        description=(
            "Custom field script escalation enforces REQUIRED_APPROVER_TIERS, HMAC "
            "manifest binding, SoD on PROJECT_ADMIN_SP/WORKSPACE, 3 distinct principals "
            "on SERVER tier, and zero SERVER cache."
        ),
        assumptions=(
            SymIff(exec_authorized, sym_or(*valid_combo_clauses)),
            SymImplies(SymEq(t_scope, enum_const(t_scope, "SERVER")), SymNot(cache_allowed)),
        ),
        obligation=sym_and(
            SymImplies(
                sym_and(exec_authorized, SymEq(t_scope, enum_const(t_scope, "SERVER"))),
                sym_and(
                    approval_ok,
                    hmac_ok_s132,
                    manifest_ok,
                    has_approver_2,
                    SymNot(SymEq(requester, approver_1)),
                    SymNot(SymEq(requester, approver_2)),
                    SymNot(SymEq(approver_1, approver_2)),
                    SymNot(cache_allowed),
                ),
            ),
            SymImplies(
                sym_and(exec_authorized, is_escalated_single),
                sym_and(
                    approval_ok,
                    hmac_ok_s132,
                    manifest_ok,
                    SymNot(SymEq(requester, approver_1)),
                ),
            ),
            SymImplies(is_invalid_server_sp_combo, SymNot(exec_authorized)),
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
            MutationCanary(
                canary_id="CAN_WORKSPACE_SELF_APPROVAL_OR_UNVERIFIED_HMAC",
                description="Permitting requester == approver_1 or bad HMAC on WORKSPACE scope",
                defective_assumptions=(
                    SymEq(t_scope, enum_const(t_scope, "WORKSPACE")),
                    SymEq(c_mode, enum_const(c_mode, "INVOKING_USER")),
                    SymEq(requester, approver_1),
                    exec_authorized,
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
                SymUlt(step_unicode, step_hidden),
                SymUlt(step_hidden, step_nh3),
                SymUlt(step_nh3, step_links),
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
        *_build_kan906_and_p6_reuse_lemmas(),
    ]


def _build_p6_invariant_lemmas() -> list[LemmaSpec]:
    """Build Tier 2 [invariant] lemmas covering p6_60..p6_62 and p6_65..p6_67 migrations."""
    # 7. INV_P6_60_62_ATTACHMENT_CAS_AND_VIEW_SYMMETRY (p6_60, p6_61, p6_62)
    att_refs = BitVecVar("att_refs", width=4)
    avatar_refs = BitVecVar("avatar_refs", width=4)
    owner_live = BoolVar("owner_live")
    cas_blob_unlinked = BoolVar("cas_blob_unlinked")
    owner_deleted = BoolVar("owner_deleted")
    caller_caps_att = BitVecVar("caller_caps_att", width=8)
    is_issue_owner = BoolVar("is_issue_owner")
    is_public_share = BoolVar("is_public_share")
    att_insert_ok = BoolVar("att_insert_ok")
    pub_share_caps = BitVecVar("pub_share_caps", width=8)

    view_bit = BitVecConst(int(Capability.VIEW), 8)
    view_edit_mask = BitVecConst(int(Capability.VIEW | Capability.EDIT), 8)
    view_comment_mask = BitVecConst(int(Capability.VIEW | Capability.COMMENT), 8)
    inv_p6_60_62 = LemmaSpec(
        lemma_id="INV_P6_60_62_ATTACHMENT_CAS_AND_VIEW_SYMMETRY",
        tier=LemmaTier.INVARIANT,
        domain=LemmaDomain.OBJECT_GRAPH_LEDGER,
        title="p6_60..p6_62 Attachment Owner RESTRICT, Avatar CAS Conservation, and VIEW Symmetry",
        description=(
            "Attachments enforce ON DELETE RESTRICT owner conservation, CAS purge "
            "retains blobs referenced by user_preferences.avatar_storage_key, public "
            "shares clamp to VIEW, and attachment RLS requires VIEW alongside EDIT/COMMENT."
        ),
        assumptions=(
            SymImplies(SymUlt(BitVecConst(0, 4), att_refs), owner_live),
            SymImplies(owner_deleted, SymNot(owner_live)),
            SymIff(
                cas_blob_unlinked,
                sym_and(
                    SymEq(att_refs, BitVecConst(0, 4)),
                    SymEq(avatar_refs, BitVecConst(0, 4)),
                ),
            ),
            SymImplies(is_public_share, SymSubmask(pub_share_caps, view_bit)),
            SymIff(
                att_insert_ok,
                sym_or(
                    SymSubmask(view_edit_mask, caller_caps_att),
                    sym_and(is_issue_owner, SymSubmask(view_comment_mask, caller_caps_att)),
                ),
            ),
        ),
        obligation=sym_and(
            SymImplies(
                sym_or(
                    SymUlt(BitVecConst(0, 4), att_refs),
                    SymUlt(BitVecConst(0, 4), avatar_refs),
                ),
                SymNot(cas_blob_unlinked),
            ),
            SymImplies(SymUlt(BitVecConst(0, 4), att_refs), SymNot(owner_deleted)),
            SymImplies(att_insert_ok, SymSubmask(view_bit, caller_caps_att)),
            SymImplies(is_public_share, SymSubmask(pub_share_caps, view_bit)),
        ),
        depends_on=(
            "LEM_RBAC_EXPLICIT_DENY_PRECEDENCE",
            "LEM_RLS_RESTRICTIVE_ISOLATION_AND_SYMMETRY",
        ),
        entrypoints=("E2", "E5", "E8"),
        assets=("A5", "A6"),
        mutation_canaries=(
            MutationCanary(
                canary_id="CAN_CAS_PURGE_UNLINKS_ACTIVE_USER_AVATAR",
                description="Unlinking CAS blob when attachment count is 0 while avatar_refs > 0",
                defective_assumptions=(
                    SymIff(cas_blob_unlinked, SymEq(att_refs, BitVecConst(0, 4))),
                    SymImplies(is_public_share, SymSubmask(pub_share_caps, view_bit)),
                    SymIff(att_insert_ok, SymSubmask(view_edit_mask, caller_caps_att)),
                ),
            ),
            MutationCanary(
                canary_id="CAN_ATTACHMENT_INSERT_WITHOUT_VIEW_BIT",
                description=(
                    "Permitting attachment insert with EDIT=4 when VIEW=1 is explicitly denied"
                ),
                defective_assumptions=(
                    SymIff(
                        cas_blob_unlinked,
                        sym_and(
                            SymEq(att_refs, BitVecConst(0, 4)),
                            SymEq(avatar_refs, BitVecConst(0, 4)),
                        ),
                    ),
                    SymIff(
                        att_insert_ok,
                        SymSubmask(BitVecConst(int(Capability.EDIT), 8), caller_caps_att),
                    ),
                ),
            ),
        ),
    )

    # 8. INV_P6_65_67_GATE_60M_TTL_AND_FIXTURE_ISOLATION (p6_65, p6_66, p6_67)
    gate_timeout_min = BitVecVar("gate_timeout_min", width=7)
    verdict_reserve_min = BitVecVar("verdict_reserve_min", width=4)
    ephem_ttl_min = BitVecVar("ephem_ttl_min", width=7)
    is_benchmark_fixture = BoolVar("is_benchmark_fixture")
    explicit_fixture_opt_in = BoolVar("explicit_fixture_opt_in")
    gate_and_token_valid = BoolVar("gate_and_token_valid")
    included_in_prod_rollup = BoolVar("included_in_prod_rollup")
    inv_p6_65_67 = LemmaSpec(
        lemma_id="INV_P6_65_67_GATE_60M_TTL_AND_FIXTURE_ISOLATION",
        tier=LemmaTier.INVARIANT,
        domain=LemmaDomain.AGENT_MCP_ATTENUATION,
        title=(
            "p6_65..p6_67 60m Gate Ceiling, 5m Verdict Reserve, 3600s Ephemeral TTL, and Fixtures"
        ),
        description=(
            "Gate timeouts enforce 1..60m ceiling with 5m verdict reserve, ephemeral "
            "MCP tokens enforce 0 < ttl <= 3600s, and benchmark fixture projects stay "
            "excluded from production rollups without explicit opt-in."
        ),
        assumptions=(
            SymIff(
                gate_and_token_valid,
                sym_and(
                    SymUle(BitVecConst(1, 7), gate_timeout_min),
                    SymUle(gate_timeout_min, BitVecConst(60, 7)),
                    SymImplies(
                        SymUle(BitVecConst(10, 7), gate_timeout_min),
                        SymUle(BitVecConst(5, 4), verdict_reserve_min),
                    ),
                    SymUlt(BitVecConst(0, 7), ephem_ttl_min),
                    SymUle(ephem_ttl_min, BitVecConst(60, 7)),
                ),
            ),
            SymImplies(
                included_in_prod_rollup,
                SymImplies(is_benchmark_fixture, explicit_fixture_opt_in),
            ),
        ),
        obligation=sym_and(
            SymImplies(
                gate_and_token_valid,
                sym_and(
                    SymUle(BitVecConst(1, 7), gate_timeout_min),
                    SymUle(gate_timeout_min, BitVecConst(60, 7)),
                    SymImplies(
                        SymUle(BitVecConst(10, 7), gate_timeout_min),
                        SymUle(BitVecConst(5, 4), verdict_reserve_min),
                    ),
                    SymUlt(BitVecConst(0, 7), ephem_ttl_min),
                    SymUle(ephem_ttl_min, BitVecConst(60, 7)),
                ),
            ),
            SymImplies(
                sym_and(is_benchmark_fixture, SymNot(explicit_fixture_opt_in)),
                SymNot(included_in_prod_rollup),
            ),
        ),
        depends_on=("INV_AMEP_DELEGATION_ATTENUATION_CHAIN",),
        entrypoints=("E3", "E5", "E8"),
        assets=("A4", "A5"),
        mutation_canaries=(
            MutationCanary(
                canary_id="CAN_EPHEMERAL_TTL_OVER_3600S_OR_ZERO",
                description="Allowing ephemeral token TTL == 0 or > 60 minutes (3600s)",
                defective_assumptions=(
                    SymIff(
                        gate_and_token_valid,
                        sym_and(
                            SymUle(BitVecConst(1, 7), gate_timeout_min),
                            SymUle(gate_timeout_min, BitVecConst(60, 7)),
                            SymUle(ephem_ttl_min, BitVecConst(90, 7)),
                        ),
                    ),
                    SymImplies(
                        included_in_prod_rollup,
                        SymImplies(is_benchmark_fixture, explicit_fixture_opt_in),
                    ),
                ),
            ),
            MutationCanary(
                canary_id="CAN_MISSING_VERDICT_RESERVE_5M",
                description="Omitting 5m verdict reserve when gate_timeout_min >= 10",
                defective_assumptions=(
                    SymIff(
                        gate_and_token_valid,
                        sym_and(
                            SymUle(BitVecConst(1, 7), gate_timeout_min),
                            SymUle(gate_timeout_min, BitVecConst(60, 7)),
                            SymUlt(BitVecConst(0, 7), ephem_ttl_min),
                            SymUle(ephem_ttl_min, BitVecConst(60, 7)),
                        ),
                    ),
                    SymImplies(
                        included_in_prod_rollup,
                        SymImplies(is_benchmark_fixture, explicit_fixture_opt_in),
                    ),
                ),
            ),
            MutationCanary(
                canary_id="CAN_BENCHMARK_FIXTURE_ROLLUP_LEAK",
                description="Allowing benchmark fixture projects into prod rollups without opt-in",
                defective_assumptions=(
                    SymIff(
                        gate_and_token_valid,
                        sym_and(
                            SymUle(BitVecConst(1, 7), gate_timeout_min),
                            SymUle(gate_timeout_min, BitVecConst(60, 7)),
                            SymImplies(
                                SymUle(BitVecConst(10, 7), gate_timeout_min),
                                SymUle(BitVecConst(5, 4), verdict_reserve_min),
                            ),
                            SymUlt(BitVecConst(0, 7), ephem_ttl_min),
                            SymUle(ephem_ttl_min, BitVecConst(60, 7)),
                        ),
                    ),
                ),
            ),
        ),
    )

    return [inv_p6_60_62, inv_p6_65_67]


def _build_invariant_lemmas() -> list[LemmaSpec]:  # noqa: PLR0915
    """Build Tier 2 [invariant] inductive state-transition security lemmas."""
    from kanban.security.lemmas import attenuation as _attenuation  # noqa: PLC0415

    # 1. INV_AAL2_FRESHNESS_AND_LOCKOUT_SAFETY (tightened: idle > 900s OR abs > 14400s + lockout)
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
            SymImplies(
                sym_or(
                    SymUlt(BitVecConst(60, 8), idle_15s),
                    SymUlt(BitVecConst(16, 6), abs_15m),
                ),
                SymNot(aal2_active),
            ),
            SymImplies(
                card_disable_committed,
                sym_and(
                    SymUle(BitVecConst(1, 4), cards_before),
                    SymNot(SymEq(cards_after, BitVecConst(0, 4))),
                ),
            ),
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
            MutationCanary(
                canary_id="CAN_ABSOLUTE_14400S_WINDOW_IGNORED",
                description="Allowing AAL2 session to remain active past 14400s absolute window",
                defective_assumptions=(
                    SymIff(aal2_active, SymUle(idle_15s, BitVecConst(60, 8))),
                    SymUle(BitVecConst(1, 4), cards_before),
                    SymImplies(card_disable_committed, SymUle(BitVecConst(1, 4), cards_after)),
                ),
            ),
        ),
    )

    # 2. INV_AMEP_DELEGATION_ATTENUATION_CHAIN (tightened with reflected AMEP ephemeral limits)
    max_depth_const = int(_attenuation.MAX_DELEGATION_DEPTH)
    max_calls_const = int(_attenuation.MAX_EPHEMERAL_CALLS)
    max_tools_const = int(_attenuation.MAX_EPHEMERAL_TOOLS)
    max_ttl_min_const = max(1, int(_attenuation.MAX_EPHEMERAL_TTL_NS // 60_000_000_000))

    root_ws = FinSetVar("root_ws", universe=4)
    mid_ws = FinSetVar("mid_ws", universe=4)
    leaf_ws = FinSetVar("leaf_ws", universe=4)
    root_proj = FinSetVar("root_proj", universe=4)
    mid_proj = FinSetVar("mid_proj", universe=4)
    leaf_proj = FinSetVar("leaf_proj", universe=4)
    root_caps = BitVecVar("root_caps", width=8)
    mid_caps = BitVecVar("mid_caps", width=8)
    leaf_caps = BitVecVar("leaf_caps", width=8)
    root_exp = BitVecVar("root_exp", width=5)
    mid_exp = BitVecVar("mid_exp", width=5)
    leaf_exp = BitVecVar("leaf_exp", width=5)
    leaf_calls = BitVecVar("leaf_calls", width=6)
    leaf_depth = BitVecVar("leaf_depth", width=4)
    leaf_tools = BitVecVar("leaf_tools", width=4)
    leaf_ttl_min = BitVecVar("leaf_ttl_min", width=6)
    is_ephemeral_leaf = BoolVar("is_ephemeral_leaf")
    chain_valid = BoolVar("chain_valid")
    ephem_view_mask = BitVecConst(int(Capability.VIEW), 8)
    inv_amep_chain = LemmaSpec(
        lemma_id="INV_AMEP_DELEGATION_ATTENUATION_CHAIN",
        tier=LemmaTier.INVARIANT,
        domain=LemmaDomain.AGENT_MCP_ATTENUATION,
        title="AMEP I1..I5 Transitive Multi-Hop Delegation Subset & Ephemeral VIEW Attenuation",
        description=(
            "Every delegation hop strictly narrows workspaces, projects, capability "
            "bits, and expiry while clamping ephemeral leaves to VIEW, 1..4 tools, "
            "<= 25 calls, <= 3600s TTL, and depth <= 4."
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
                    SymUle(leaf_calls, BitVecConst(max_calls_const, 6)),
                    SymUle(leaf_depth, BitVecConst(max_depth_const, 4)),
                    SymImplies(
                        is_ephemeral_leaf,
                        sym_and(
                            SymSubmask(leaf_caps, ephem_view_mask),
                            SymUle(BitVecConst(1, 4), leaf_tools),
                            SymUle(leaf_tools, BitVecConst(max_tools_const, 4)),
                            SymUlt(BitVecConst(0, 6), leaf_ttl_min),
                            SymUle(leaf_ttl_min, BitVecConst(max_ttl_min_const, 6)),
                        ),
                    ),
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
                SymUle(leaf_calls, BitVecConst(max_calls_const, 6)),
                SymUle(leaf_depth, BitVecConst(max_depth_const, 4)),
                SymImplies(
                    is_ephemeral_leaf,
                    sym_and(
                        SymSubmask(leaf_caps, ephem_view_mask),
                        SymUle(BitVecConst(1, 4), leaf_tools),
                        SymUle(leaf_tools, BitVecConst(max_tools_const, 4)),
                        SymUlt(BitVecConst(0, 6), leaf_ttl_min),
                        SymUle(leaf_ttl_min, BitVecConst(max_ttl_min_const, 6)),
                    ),
                ),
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
            MutationCanary(
                canary_id="CAN_EPHEMERAL_LEAF_AMPLIFIES_BEYOND_VIEW",
                description="Ephemeral leaf carrying EDIT/DELETE bits or > 4 allowed tools",
                defective_assumptions=(
                    chain_valid,
                    is_ephemeral_leaf,
                    SymSubset(leaf_ws, root_ws),
                    SymSubset(leaf_proj, root_proj),
                    SymSubmask(leaf_caps, root_caps),
                    SymUle(leaf_exp, root_exp),
                    SymUle(leaf_calls, BitVecConst(max_calls_const, 6)),
                    SymUle(leaf_depth, BitVecConst(max_depth_const, 4)),
                ),
            ),
            MutationCanary(
                canary_id="CAN_EPHEMERAL_LEAF_ZERO_TTL",
                description="Ephemeral leaf permitted with leaf_ttl_min == 0",
                defective_assumptions=(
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
                            SymUle(leaf_calls, BitVecConst(max_calls_const, 6)),
                            SymUle(leaf_depth, BitVecConst(max_depth_const, 4)),
                            SymImplies(
                                is_ephemeral_leaf,
                                sym_and(
                                    SymSubmask(leaf_caps, ephem_view_mask),
                                    SymUle(BitVecConst(1, 4), leaf_tools),
                                    SymUle(leaf_tools, BitVecConst(max_tools_const, 4)),
                                    SymUle(leaf_ttl_min, BitVecConst(max_ttl_min_const, 6)),
                                ),
                            ),
                        ),
                    ),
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

    # 6. INV_ACTIVITY_HASH_CHAIN_AND_UOG_CONSERVATION (exact next_seq == prev_seq + 1)
    prev_seq = BitVecVar("prev_seq", width=8)
    next_seq = BitVecVar("next_seq", width=8)
    payload_kib = BitVecVar("payload_kib", width=6)
    dek_shredded = BoolVar("dek_shredded")
    outer_chain_intact = BoolVar("outer_chain_intact")
    link_severed = BoolVar("link_severed")
    link_audited = BoolVar("link_audited")
    link_silently_dropped = BoolVar("link_silently_dropped")
    ledger_step_valid = BoolVar("ledger_step_valid")
    seq_is_exact_successor = _bv_succ_eq(prev_seq, next_seq)
    inv_ledger = LemmaSpec(
        lemma_id="INV_ACTIVITY_HASH_CHAIN_AND_UOG_CONSERVATION",
        tier=LemmaTier.INVARIANT,
        domain=LemmaDomain.OBJECT_GRAPH_LEDGER,
        title="Activity SHA-256 Chain Exact +1 Continuity Under Crypto-Shred & UOG Conservation",
        description=(
            "Activity chain sequences advance strictly by next_seq == prev_seq + 1 "
            "(<= 16 KiB payload), DEK crypto-shredding preserves outer row hashes, "
            "and broken links never drop silently."
        ),
        assumptions=(
            SymIff(
                ledger_step_valid,
                sym_and(
                    seq_is_exact_successor,
                    SymUle(payload_kib, BitVecConst(16, 6)),
                    outer_chain_intact,
                    SymImplies(link_severed, sym_and(link_audited, SymNot(link_silently_dropped))),
                ),
            ),
            SymImplies(dek_shredded, outer_chain_intact),
            SymUle(prev_seq, BitVecConst(250, 8)),
        ),
        obligation=SymImplies(
            ledger_step_valid,
            sym_and(
                seq_is_exact_successor,
                SymUlt(prev_seq, next_seq),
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
            MutationCanary(
                canary_id="CAN_ACTIVITY_SEQUENCE_GAP_SKIPPED",
                description="Permitting gap next_seq > prev_seq + 1 in activity ledger sequence",
                defective_assumptions=(
                    SymIff(
                        ledger_step_valid,
                        sym_and(
                            SymUlt(prev_seq, next_seq),
                            SymUle(payload_kib, BitVecConst(16, 6)),
                            outer_chain_intact,
                            SymImplies(
                                link_severed,
                                sym_and(link_audited, SymNot(link_silently_dropped)),
                            ),
                        ),
                    ),
                    SymUle(prev_seq, BitVecConst(250, 8)),
                ),
            ),
        ),
    )

    return [
        inv_aal2,
        inv_amep_chain,
        inv_amep_revoke,
        inv_tamper,
        inv_fencing,
        inv_ledger,
        *_build_p6_invariant_lemmas(),
    ]


def _build_theorems() -> list[LemmaSpec]:  # noqa: PLR0915
    """Build Tier 3 [theorem] top-level compositional platform security guarantees."""
    # 1. THM_ZERO_CROSS_TENANT_AND_ENUMERATION_LEAK
    caller_ws = EntityVar("caller_ws", universe=4)
    obj_ws = EntityVar("obj_ws", universe=4)
    obj_proj = EntityVar("obj_proj", universe=4)
    allowed_projs = FinSetVar("allowed_projs", universe=4)
    eff_caps = BitVecVar("eff_caps", width=8)
    rls_restrictive_ok = BoolVar("rls_restrictive_ok")
    py_sql_equiv = BoolVar("py_sql_equiv")
    rls_row_visible = BoolVar("rls_row_visible")
    app_view_granted = BoolVar("app_view_granted")
    data_disclosed = BoolVar("data_disclosed")
    status_is_403 = BoolVar("status_is_403")
    view_held = SymNot(
        SymEq(SymBitAnd(eff_caps, BitVecConst(int(Capability.VIEW), 8)), BitVecConst(0, 8))
    )
    thm_tenant = LemmaSpec(
        lemma_id="THM_ZERO_CROSS_TENANT_AND_ENUMERATION_LEAK",
        tier=LemmaTier.THEOREM,
        domain=LemmaDomain.POSTGRES_RLS,
        title="Theorem 1: Zero Cross-Tenant Data Disclosure or Status/Timing Enumeration",
        description=(
            "No request, RPC, or DB session can read, mutate, or 403-enumerate any object "
            "outside the caller's workspace, allowed project set, and VIEW capability."
        ),
        assumptions=(
            SymIff(rls_row_visible, sym_and(rls_restrictive_ok, SymEq(caller_ws, obj_ws))),
            SymIff(
                app_view_granted,
                sym_and(
                    rls_row_visible,
                    py_sql_equiv,
                    SymInSet(obj_proj, allowed_projs),
                    view_held,
                ),
            ),
            SymImplies(data_disclosed, app_view_granted),
            SymImplies(status_is_403, app_view_granted),
        ),
        obligation=SymImplies(
            sym_or(
                SymNot(rls_restrictive_ok),
                SymNot(py_sql_equiv),
                SymNot(SymEq(caller_ws, obj_ws)),
                SymNot(SymInSet(obj_proj, allowed_projs)),
                SymNot(view_held),
            ),
            sym_and(SymNot(data_disclosed), SymNot(status_is_403)),
        ),
        depends_on=(
            "SRC_E2_CRYPTO_PRINCIPAL_ORIGIN",
            "SRC_DB_GUC_TRANSACTION_ORIGIN",
            "LEM_CIDR_FAIL_CLOSED_ON_MISSING_IP",
            "LEM_OBO_AND_BOUNDARY_MONOTONIC_CLAMP",
            "LEM_S34_ANTI_ENUM_404_AND_TIMING_EQUIVALENCE",
            "LEM_RLS_RESTRICTIVE_ISOLATION_AND_SYMMETRY",
            "LEM_P6_63_64_MANIFEST_RPC_GUEST_CONFINEMENT",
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
    minted_aal2_ok = BoolVar("minted_aal2_ok")
    tier_admin_role = BoolVar("tier_admin_role")
    admin_gate_passed = BoolVar("admin_gate_passed")
    manifest_hmac_valid = BoolVar("manifest_hmac_valid")
    is_server_escalation = BoolVar("is_server_escalation")
    three_distinct_principals = BoolVar("three_distinct_principals")
    escalation_gate_passed = BoolVar("escalation_gate_passed")
    privileged_op_executed = BoolVar("privileged_op_executed")
    thm_admin = LemmaSpec(
        lemma_id="THM_ADMIN_AND_ESCALATION_AAL2_INTEGRITY",
        tier=LemmaTier.THEOREM,
        domain=LemmaDomain.AUTH_AAL2,
        title="Theorem 2: Admin Studio and Script Escalation AAL2 & Dual-Control Integrity",
        description=(
            "No /api/v1/admin/* mutation, decoy-salt query, or escalated custom-field "
            "script executes without fresh minted-AAL2 provenance, untampered manifest "
            "HMAC, and SERVER 3-party dual control."
        ),
        assumptions=(
            SymIff(admin_gate_passed, sym_and(fresh_aal2, minted_aal2_ok, tier_admin_role)),
            SymIff(
                escalation_gate_passed,
                sym_and(
                    manifest_hmac_valid,
                    SymImplies(is_server_escalation, three_distinct_principals),
                ),
            ),
            SymImplies(privileged_op_executed, sym_and(admin_gate_passed, escalation_gate_passed)),
        ),
        obligation=SymImplies(
            sym_or(
                SymNot(fresh_aal2),
                SymNot(minted_aal2_ok),
                SymNot(tier_admin_role),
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
            "LEM_P6_68_SYSTEM_SETTINGS_DECOY_SALT_AAL2",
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
    nested_scope_ok = BoolVar("nested_scope_ok")
    ancestor_revoked = BoolVar("ancestor_revoked")
    recursion_depth = BitVecVar("recursion_depth", width=4)
    hop_attenuated = BoolVar("hop_attenuated")
    subagent_action_ran = BoolVar("subagent_action_ran")
    thm_agent = LemmaSpec(
        lemma_id="THM_AGENT_DELEGATION_CONFINEMENT_AND_REVOCATION",
        tier=LemmaTier.THEOREM,
        domain=LemmaDomain.AGENT_MCP_ATTENUATION,
        title="Theorem 3: Sub-Agent & Sandbox Monotonic Attenuation and Revocation Liveness",
        description=(
            "No MCP client, sub-agent, or sandboxed script can amplify capabilities, "
            "escape nested project_key_allowlist bounds, recurse past depth 1, or "
            "execute after ancestor credential revocation."
        ),
        assumptions=(
            SymIff(
                hop_attenuated,
                sym_and(
                    SymSubmask(delegated_caps, SymBitAnd(parent_caps, agent_caps)),
                    nested_scope_ok,
                ),
            ),
            SymImplies(
                subagent_action_ran,
                sym_and(
                    hop_attenuated,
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
                    nested_scope_ok,
                ),
            ),
            SymImplies(
                sym_or(
                    SymNot(nested_scope_ok),
                    ancestor_revoked,
                    SymUle(BitVecConst(1, 4), recursion_depth),
                ),
                SymNot(subagent_action_ran),
            ),
        ),
        depends_on=(
            "SRC_E4_REALTIME_AND_RUNNER_POP_ORIGIN",
            "SRC_E5_MCP_SURFACE_AND_SESSION_ORIGIN",
            "SRC_E6_SANDBOX_NAMESPACE_AND_DEPTH_ORIGIN",
            "LEM_MCP_CONNECTION_SCOPE_NARROWING",
            "LEM_MCP_SURFACE_AND_TOOL_CONFINEMENT",
            "LEM_MCP_NESTED_KEY_AND_DSL_CONFINEMENT",
            "LEM_RC_PROOF_CONTRADICTION_AND_FENCE_INTEGRITY",
            "LEM_AMEP_SCRIPT_DEPTH_AND_EGRESS_CONFINEMENT",
            "INV_AMEP_DELEGATION_ATTENUATION_CHAIN",
            "INV_AMEP_ROOT_AUTHORITY_REVOCATION_LIVENESS",
            "INV_P6_65_67_GATE_60M_TTL_AND_FIXTURE_ISOLATION",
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
    cas_refs_conserved = BoolVar("cas_refs_conserved")
    lease_gate_ok = BoolVar("lease_gate_ok")
    hash_chain_verified = BoolVar("hash_chain_verified")
    invalid_links_audited = BoolVar("invalid_links_audited")
    ledger_gate_ok = BoolVar("ledger_gate_ok")
    graph_tx_committed = BoolVar("graph_tx_committed")
    thm_graph = LemmaSpec(
        lemma_id="THM_CONCURRENT_GRAPH_AND_LEDGER_INTEGRITY",
        tier=LemmaTier.THEOREM,
        domain=LemmaDomain.OBJECT_GRAPH_LEDGER,
        title="Theorem 4: Serializable Lease Fencing, CAS/UOG Conservation, and Ledger Integrity",
        description=(
            "Concurrent mutations enforce fencing safety, explicit-deny precedence, "
            "avatar/attachment CAS conservation, zero silent broken-link loss, and "
            "unbroken +1 per-workspace SHA-256 chains."
        ),
        assumptions=(
            SymIff(lease_gate_ok, sym_and(fencing_matches, no_foreign_lease, deny_bits_clear)),
            SymIff(
                ledger_gate_ok,
                sym_and(hash_chain_verified, invalid_links_audited, cas_refs_conserved),
            ),
            SymImplies(graph_tx_committed, sym_and(lease_gate_ok, ledger_gate_ok)),
        ),
        obligation=SymImplies(
            sym_or(
                SymNot(fencing_matches),
                SymNot(no_foreign_lease),
                SymNot(deny_bits_clear),
                SymNot(hash_chain_verified),
                SymNot(invalid_links_audited),
                SymNot(cas_refs_conserved),
            ),
            SymNot(graph_tx_committed),
        ),
        depends_on=(
            "LEM_RBAC_EXPLICIT_DENY_PRECEDENCE",
            "INV_ISSUE_LEASE_FENCING_MONOTONICITY",
            "INV_ACTIVITY_HASH_CHAIN_AND_UOG_CONSERVATION",
            "INV_P6_60_62_ATTACHMENT_CAS_AND_VIEW_SYMMETRY",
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
    dsn_file_hygiene_ok = BoolVar("dsn_file_hygiene_ok")
    ingest_stage_safe = BoolVar("ingest_stage_safe")
    zero_persisted_secrets = BoolVar("zero_persisted_secrets")
    zero_egress_secrets = BoolVar("zero_egress_secrets")
    egress_stage_safe = BoolVar("egress_stage_safe")
    pipeline_dispatched = BoolVar("pipeline_dispatched")
    thm_content = LemmaSpec(
        lemma_id="THM_HOSTILE_CONTENT_AND_SECRET_NON_EXFILTRATION",
        tier=LemmaTier.THEOREM,
        domain=LemmaDomain.HOSTILE_CONTENT_SECRETS,
        title="Theorem 5: Hostile Input Disarmament, DSN Hygiene, and Zero Secret Exfiltration",
        description=(
            "No boot config, persisted row, or outbound LLM/CLI/receipt payload carries "
            "UTF-16 surrogates, hidden-DOM prompt injections, SVG bombs, unsafe DSN files, "
            "or unscrubbed platform secrets."
        ),
        assumptions=(
            SymIff(
                ingest_stage_safe,
                sym_and(
                    no_surrogates,
                    hidden_dom_pruned_pre_nh3,
                    svg_acyclic_bounded,
                    dsn_file_hygiene_ok,
                ),
            ),
            SymIff(egress_stage_safe, sym_and(zero_persisted_secrets, zero_egress_secrets)),
            SymImplies(pipeline_dispatched, sym_and(ingest_stage_safe, egress_stage_safe)),
        ),
        obligation=SymImplies(
            sym_or(
                SymNot(no_surrogates),
                SymNot(hidden_dom_pruned_pre_nh3),
                SymNot(svg_acyclic_bounded),
                SymNot(dsn_file_hygiene_ok),
                SymNot(zero_persisted_secrets),
                SymNot(zero_egress_secrets),
            ),
            SymNot(pipeline_dispatched),
        ),
        depends_on=(
            "SRC_E7_UNTAMPERED_BYTES_AND_UNICODE_ORIGIN",
            "LEM_SANITIZATION_ORDER_AND_SVG_DAG_SAFETY",
            "LEM_SECRET_PUSH_AND_EGRESS_SCRUB_TOTALITY",
            "LEM_DSN_SECRET_FILE_AND_HOST_HYGIENE",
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
    """Return the complete ordered tuple of 39 canonical platform LemmaSpecs."""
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
