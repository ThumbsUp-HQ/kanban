; ===========================================================================
; KAN-854 Canonical 32-Lemma QF_BV SMT-LIB v2.6 Bundle (Merkle: 9a8446219cf3250381d00223120f8f036b508b4ffc6869e14d263cefdbd885db)
; ===========================================================================

; --- BEGIN SRC_E1_EDGE_HEADER_ORIGIN ---
; Lemma ID: SRC_E1_EDGE_HEADER_ORIGIN
; Tier: sources | Domain: auth_aal2
; Spec SHA-256: e5292409e7aefab51af15806dec77ea38866456508f248fa5a215787d795e836
(set-logic QF_BV)
(declare-const edge_forwarded Bool)
(declare-const internal_hdrs_stripped Bool)
(declare-const is_internal_path Bool)
(declare-const mtls_verified Bool)
(declare-const port_443 Bool)
(assert (=> edge_forwarded (and internal_hdrs_stripped (=> port_443 (not is_internal_path)) (=> (not port_443) mtls_verified))))
(assert (not (=> (and edge_forwarded port_443) (and internal_hdrs_stripped (not is_internal_path)))))
(check-sat)
(exit)
; --- END SRC_E1_EDGE_HEADER_ORIGIN ---

; --- BEGIN SRC_E2_CRYPTO_PRINCIPAL_ORIGIN ---
; Lemma ID: SRC_E2_CRYPTO_PRINCIPAL_ORIGIN
; Tier: sources | Domain: auth_aal2
; Spec SHA-256: 31f8c1d0a76498b72b73b29ef82aa1b7e4bf1c1762787fbdc7f5babe42b7f275
(set-logic QF_BV)
(declare-const aal_level (_ BitVec 2))
(declare-const cred_verified Bool)
(declare-const is_mfa_route Bool)
(declare-const mfa_pending Bool)
(declare-const principal_accepted Bool)
(assert (= principal_accepted (and cred_verified (or (= aal_level (_ bv1 2)) (= aal_level (_ bv2 2))) (=> mfa_pending is_mfa_route))))
(assert (not (=> (and principal_accepted (not is_mfa_route)) (and cred_verified (not mfa_pending) (bvule (_ bv1 2) aal_level)))))
(check-sat)
(exit)
; --- END SRC_E2_CRYPTO_PRINCIPAL_ORIGIN ---

; --- BEGIN LEM_ADMIN_ROUTE_AAL2_TOTALITY ---
; Lemma ID: LEM_ADMIN_ROUTE_AAL2_TOTALITY
; Tier: reuse | Domain: auth_aal2
; Spec SHA-256: d3bb3fa7b01ddb185bdb28a5b8ab92bdf6cb72a5557110782321bca124281fb2
(set-logic QF_BV)
(declare-const aal2_age_15s (_ BitVec 8))
(declare-const aal_is_2 Bool)
(declare-const admin_allowed Bool)
(declare-const has_aal2_dep Bool)
(declare-const has_aal2_prov Bool)
(declare-const is_admin_role Bool)
(declare-const is_admin_route Bool)
(declare-const is_mcp_cred Bool)
(declare-const surface (_ BitVec 2))
(assert (bvult surface (_ bv3 2)))
(assert (=> is_admin_route has_aal2_dep))
(assert (= admin_allowed (and is_admin_route has_aal2_dep aal_is_2 (bvule aal2_age_15s (_ bv60 8)) is_admin_role (=> is_mcp_cred (and (= surface (_ bv0 2)) has_aal2_prov)))))
(assert (not (=> admin_allowed (and has_aal2_dep aal_is_2 (bvule aal2_age_15s (_ bv60 8)) is_admin_role (=> is_mcp_cred (= surface (_ bv0 2)))))))
(check-sat)
(exit)
; --- END LEM_ADMIN_ROUTE_AAL2_TOTALITY ---

; --- BEGIN INV_AAL2_FRESHNESS_AND_LOCKOUT_SAFETY ---
; Lemma ID: INV_AAL2_FRESHNESS_AND_LOCKOUT_SAFETY
; Tier: invariant | Domain: auth_aal2
; Spec SHA-256: fb31b0eab961d63be550078a9a7fa6e5c6c87df337c32d2c24d128aa418822e0
(set-logic QF_BV)
(declare-const aal2_active Bool)
(declare-const abs_15m (_ BitVec 6))
(declare-const card_disable_committed Bool)
(declare-const cards_after (_ BitVec 4))
(declare-const cards_before (_ BitVec 4))
(declare-const idle_15s (_ BitVec 8))
(assert (= aal2_active (and (bvule idle_15s (_ bv60 8)) (bvule abs_15m (_ bv16 6)))))
(assert (bvule (_ bv1 4) cards_before))
(assert (=> card_disable_committed (bvule (_ bv1 4) cards_after)))
(assert (not (and (=> (bvult (_ bv60 8) idle_15s) (not aal2_active)) (=> card_disable_committed (not (= cards_after (_ bv0 4)))))))
(check-sat)
(exit)
; --- END INV_AAL2_FRESHNESS_AND_LOCKOUT_SAFETY ---

; --- BEGIN LEM_RBAC_EXPLICIT_DENY_PRECEDENCE ---
; Lemma ID: LEM_RBAC_EXPLICIT_DENY_PRECEDENCE
; Tier: reuse | Domain: obo_rbac
; Spec SHA-256: 90e73f96ca1e596b86d586b9f3d0336b0821684295f6b4eeb167981c5527b8f8
(set-logic QF_BV)
(declare-const direct_allow (_ BitVec 8))
(declare-const direct_deny (_ BitVec 8))
(declare-const effective_mask (_ BitVec 8))
(declare-const group_allow (_ BitVec 8))
(declare-const group_deny (_ BitVec 8))
(assert (= effective_mask (bvand (bvor direct_allow group_allow) (bvnot (bvor direct_deny group_deny)))))
(assert (not (and (= (bvand effective_mask (bvor direct_deny group_deny)) (_ bv0 8)) (= (bvand effective_mask (bvnot (bvor direct_allow group_allow))) (_ bv0 8)))))
(check-sat)
(exit)
; --- END LEM_RBAC_EXPLICIT_DENY_PRECEDENCE ---

; --- BEGIN SRC_E7_UNTAMPERED_BYTES_AND_UNICODE_ORIGIN ---
; Lemma ID: SRC_E7_UNTAMPERED_BYTES_AND_UNICODE_ORIGIN
; Tier: sources | Domain: hostile_content_secrets
; Spec SHA-256: f37f6e4bc3ba63c08e9795ee6ccee93a6dc5b7e79c920e4a6a26debd1aa64846
(set-logic QF_BV)
(declare-const has_lone_surrogate Bool)
(declare-const ingest_admitted Bool)
(declare-const within_byte_cap Bool)
(assert (= ingest_admitted (and (not has_lone_surrogate) within_byte_cap)))
(assert (not (=> has_lone_surrogate (not ingest_admitted))))
(check-sat)
(exit)
; --- END SRC_E7_UNTAMPERED_BYTES_AND_UNICODE_ORIGIN ---

; --- BEGIN LEM_SECRET_PUSH_AND_EGRESS_SCRUB_TOTALITY ---
; Lemma ID: LEM_SECRET_PUSH_AND_EGRESS_SCRUB_TOTALITY
; Tier: reuse | Domain: hostile_content_secrets
; Spec SHA-256: e2f78c5c2cd3e897bb73f9a7b2205ae888a1f8c143a13023c66c4d795964a79e
(set-logic QF_BV)
(declare-const egress_leaked (_ BitVec 8))
(declare-const egress_sent Bool)
(declare-const extra_secrets_bound Bool)
(declare-const push_gate_on Bool)
(declare-const scrubber_applied Bool)
(declare-const secret_bits (_ BitVec 8))
(declare-const write_persisted Bool)
(assert (=> (and push_gate_on (not (= secret_bits (_ bv0 8)))) (not write_persisted)))
(assert (=> egress_sent (and scrubber_applied extra_secrets_bound)))
(assert (=> (and scrubber_applied extra_secrets_bound) (= egress_leaked (_ bv0 8))))
(assert (not (and (=> (and push_gate_on write_persisted) (= secret_bits (_ bv0 8))) (=> egress_sent (= egress_leaked (_ bv0 8))))))
(check-sat)
(exit)
; --- END LEM_SECRET_PUSH_AND_EGRESS_SCRUB_TOTALITY ---

; --- BEGIN INV_ACTIVITY_HASH_CHAIN_AND_UOG_CONSERVATION ---
; Lemma ID: INV_ACTIVITY_HASH_CHAIN_AND_UOG_CONSERVATION
; Tier: invariant | Domain: object_graph_ledger
; Spec SHA-256: 546c0aff793e35c646bd982263e49c245cc9029f27b1ac938731f8aacd2c0332
(set-logic QF_BV)
(declare-const dek_shredded Bool)
(declare-const ledger_step_valid Bool)
(declare-const link_audited Bool)
(declare-const link_severed Bool)
(declare-const link_silently_dropped Bool)
(declare-const next_seq (_ BitVec 8))
(declare-const outer_chain_intact Bool)
(declare-const payload_kib (_ BitVec 6))
(declare-const prev_seq (_ BitVec 7))
(assert (= ledger_step_valid (and (bvult (_ bv0 8) next_seq) (bvule payload_kib (_ bv16 6)) outer_chain_intact (=> link_severed (and link_audited (not link_silently_dropped))))))
(assert (=> dek_shredded outer_chain_intact))
(assert (bvule prev_seq (_ bv120 7)))
(assert (not (=> ledger_step_valid (and (bvule payload_kib (_ bv16 6)) outer_chain_intact (=> link_severed (and link_audited (not link_silently_dropped)))))))
(check-sat)
(exit)
; --- END INV_ACTIVITY_HASH_CHAIN_AND_UOG_CONSERVATION ---

; --- BEGIN SRC_E6_SANDBOX_NAMESPACE_AND_DEPTH_ORIGIN ---
; Lemma ID: SRC_E6_SANDBOX_NAMESPACE_AND_DEPTH_ORIGIN
; Tier: sources | Domain: agent_mcp_attenuation
; Spec SHA-256: 095059c51a627f672bbe9c46f8e38f743104c9c5002ea87f931caa048415bcd0
(set-logic QF_BV)
(declare-const netns_isolated Bool)
(declare-const proxy_forwarded Bool)
(declare-const proxy_method_get Bool)
(declare-const proxy_reqs (_ BitVec 5))
(declare-const proxy_stamped_depth (_ BitVec 4))
(declare-const token_inside_sandbox Bool)
(assert (= proxy_forwarded (and netns_isolated (not token_inside_sandbox) proxy_method_get (= proxy_stamped_depth (_ bv1 4)) (bvule proxy_reqs (_ bv10 5)))))
(assert (not (=> proxy_forwarded (and (not token_inside_sandbox) proxy_method_get (= proxy_stamped_depth (_ bv1 4))))))
(check-sat)
(exit)
; --- END SRC_E6_SANDBOX_NAMESPACE_AND_DEPTH_ORIGIN ---

; --- BEGIN LEM_AMEP_SCRIPT_DEPTH_AND_EGRESS_CONFINEMENT ---
; Lemma ID: LEM_AMEP_SCRIPT_DEPTH_AND_EGRESS_CONFINEMENT
; Tier: reuse | Domain: agent_mcp_attenuation
; Spec SHA-256: b6437b8e863fc73385806205b160ee7afdcdaece67952980ff265be986866cea
(set-logic QF_BV)
(declare-const blocked_409 Bool)
(declare-const dup_hdr Bool)
(declare-const inbound_depth (_ BitVec 4))
(declare-const nondigit_hdr Bool)
(declare-const targets_script_or_mcp Bool)
(assert (= blocked_409 (and targets_script_or_mcp (or dup_hdr nondigit_hdr (bvule (_ bv1 4) inbound_depth)))))
(assert (not (=> (and targets_script_or_mcp (or dup_hdr nondigit_hdr (= inbound_depth (_ bv1 4)))) blocked_409)))
(check-sat)
(exit)
; --- END LEM_AMEP_SCRIPT_DEPTH_AND_EGRESS_CONFINEMENT ---

; --- BEGIN SRC_E5_MCP_SURFACE_AND_SESSION_ORIGIN ---
; Lemma ID: SRC_E5_MCP_SURFACE_AND_SESSION_ORIGIN
; Tier: sources | Domain: agent_mcp_attenuation
; Spec SHA-256: 8da1eaf32d42e0fe3e041b7e8a2c523a3ae34ec12f12dfde22f2c15ac55e78fe
(set-logic QF_BV)
(declare-const body_within_1mib Bool)
(declare-const is_jsonrpc_batch Bool)
(declare-const mcp_frame_accepted Bool)
(declare-const session_fp_matches Bool)
(declare-const surface (_ BitVec 2))
(assert (bvult surface (_ bv3 2)))
(assert (= mcp_frame_accepted (and (not is_jsonrpc_batch) body_within_1mib session_fp_matches)))
(assert (not (=> (and mcp_frame_accepted (= surface (_ bv1 2))) (and (not is_jsonrpc_batch) body_within_1mib session_fp_matches))))
(check-sat)
(exit)
; --- END SRC_E5_MCP_SURFACE_AND_SESSION_ORIGIN ---

; --- BEGIN LEM_MCP_CONNECTION_SCOPE_NARROWING ---
; Lemma ID: LEM_MCP_CONNECTION_SCOPE_NARROWING
; Tier: reuse | Domain: agent_mcp_attenuation
; Spec SHA-256: fa83a934ee5c369dcc6778e13ee5c8fcfcc8610bcff61c52f594bbb3eaf5dded
(set-logic QF_BV)
(declare-const conn_accepted Bool)
(declare-const eff_projects (_ BitVec 4))
(declare-const key_projects (_ BitVec 4))
(declare-const key_ws (_ BitVec 2))
(declare-const key_ws_pinned Bool)
(declare-const multi_proj_global_req Bool)
(declare-const req_projects (_ BitVec 4))
(declare-const req_ws (_ BitVec 2))
(assert (= conn_accepted (and (not multi_proj_global_req) (=> key_ws_pinned (= req_ws key_ws)) (= (bvand req_projects (bvnot key_projects)) (_ bv0 4)))))
(assert (=> conn_accepted (= eff_projects (bvand key_projects req_projects))))
(assert (not (=> conn_accepted (and (= (bvand eff_projects (bvnot key_projects)) (_ bv0 4)) (not multi_proj_global_req) (=> key_ws_pinned (= req_ws key_ws))))))
(check-sat)
(exit)
; --- END LEM_MCP_CONNECTION_SCOPE_NARROWING ---

; --- BEGIN LEM_OBO_AND_BOUNDARY_MONOTONIC_CLAMP ---
; Lemma ID: LEM_OBO_AND_BOUNDARY_MONOTONIC_CLAMP
; Tier: reuse | Domain: obo_rbac
; Spec SHA-256: e2708e694298b5580bfc443d8a118ee58a01bce7535917008242daeba40486dc
(set-logic QF_BV)
(declare-const agent_active Bool)
(declare-const agent_mask (_ BitVec 8))
(declare-const boundary_mask (_ BitVec 8))
(declare-const human_active Bool)
(declare-const human_mask (_ BitVec 8))
(declare-const is_obo Bool)
(declare-const obo_effective (_ BitVec 8))
(declare-const project_allowed Bool)
(declare-const token_mask (_ BitVec 8))
(assert (bvule token_mask (_ bv255 8)))
(assert (=> (not (and human_active (=> is_obo agent_active) project_allowed)) (= obo_effective (_ bv0 8))))
(assert (=> (and (and human_active (=> is_obo agent_active) project_allowed) is_obo) (= obo_effective (bvand (bvand human_mask token_mask) (bvand agent_mask boundary_mask)))))
(assert (=> (and (and human_active (=> is_obo agent_active) project_allowed) (not is_obo)) (= obo_effective (bvand human_mask (bvand token_mask boundary_mask)))))
(assert (not (and (= (bvand obo_effective (bvnot human_mask)) (_ bv0 8)) (= (bvand obo_effective (bvnot token_mask)) (_ bv0 8)) (= (bvand obo_effective (bvnot boundary_mask)) (_ bv0 8)) (=> is_obo (= (bvand obo_effective (bvnot agent_mask)) (_ bv0 8))) (=> (not project_allowed) (= obo_effective (_ bv0 8))))))
(check-sat)
(exit)
; --- END LEM_OBO_AND_BOUNDARY_MONOTONIC_CLAMP ---

; --- BEGIN INV_AMEP_DELEGATION_ATTENUATION_CHAIN ---
; Lemma ID: INV_AMEP_DELEGATION_ATTENUATION_CHAIN
; Tier: invariant | Domain: agent_mcp_attenuation
; Spec SHA-256: 911abeaf31d8c272f0bc873be222aad65fa32337a696daf0aea7c8078bb1e692
(set-logic QF_BV)
(declare-const chain_valid Bool)
(declare-const leaf_calls (_ BitVec 6))
(declare-const leaf_caps (_ BitVec 8))
(declare-const leaf_depth (_ BitVec 4))
(declare-const leaf_exp (_ BitVec 8))
(declare-const leaf_proj (_ BitVec 4))
(declare-const leaf_ws (_ BitVec 4))
(declare-const mid_caps (_ BitVec 8))
(declare-const mid_exp (_ BitVec 8))
(declare-const mid_proj (_ BitVec 4))
(declare-const mid_ws (_ BitVec 4))
(declare-const root_caps (_ BitVec 8))
(declare-const root_exp (_ BitVec 8))
(declare-const root_proj (_ BitVec 4))
(declare-const root_ws (_ BitVec 4))
(assert (= chain_valid (and (= (bvand mid_ws (bvnot root_ws)) (_ bv0 4)) (= (bvand leaf_ws (bvnot mid_ws)) (_ bv0 4)) (= (bvand mid_proj (bvnot root_proj)) (_ bv0 4)) (= (bvand leaf_proj (bvnot mid_proj)) (_ bv0 4)) (= (bvand mid_caps (bvnot root_caps)) (_ bv0 8)) (= (bvand leaf_caps (bvnot mid_caps)) (_ bv0 8)) (bvule mid_exp root_exp) (bvule leaf_exp mid_exp) (bvule leaf_calls (_ bv25 6)) (bvule leaf_depth (_ bv4 4)))))
(assert (not (=> chain_valid (and (= (bvand leaf_ws (bvnot root_ws)) (_ bv0 4)) (= (bvand leaf_proj (bvnot root_proj)) (_ bv0 4)) (= (bvand leaf_caps (bvnot root_caps)) (_ bv0 8)) (bvule leaf_exp root_exp) (bvule leaf_calls (_ bv25 6)) (bvule leaf_depth (_ bv4 4))))))
(check-sat)
(exit)
; --- END INV_AMEP_DELEGATION_ATTENUATION_CHAIN ---

; --- BEGIN SRC_E3_INTERNAL_HMAC_ORIGIN ---
; Lemma ID: SRC_E3_INTERNAL_HMAC_ORIGIN
; Tier: sources | Domain: auth_aal2
; Spec SHA-256: d9a1b2b4d10142757f8d1c502436a9600cae2687220580cf2ec0fab3eb412752
(set-logic QF_BV)
(declare-const hmac_ok Bool)
(declare-const internal_accepted Bool)
(declare-const skew_sec (_ BitVec 9))
(assert (= internal_accepted (and hmac_ok (bvule skew_sec (_ bv300 9)))))
(assert (not (=> internal_accepted (and hmac_ok (bvult skew_sec (_ bv301 9))))))
(check-sat)
(exit)
; --- END SRC_E3_INTERNAL_HMAC_ORIGIN ---

; --- BEGIN INV_AMEP_ROOT_AUTHORITY_REVOCATION_LIVENESS ---
; Lemma ID: INV_AMEP_ROOT_AUTHORITY_REVOCATION_LIVENESS
; Tier: invariant | Domain: agent_mcp_attenuation
; Spec SHA-256: 37f92c3f97c579d93c0abb098ee6d03627da6b94c5a71fb633e3fbccc2dd0479
(set-logic QF_BV)
(declare-const agent_active Bool)
(declare-const exec_terminal Bool)
(declare-const leaf_eff_caps (_ BitVec 8))
(declare-const leaf_permitted Bool)
(declare-const parent_key_revoked Bool)
(declare-const root_active Bool)
(assert (=> leaf_permitted (and root_active agent_active (not parent_key_revoked) (not exec_terminal))))
(assert (=> (not (and root_active agent_active (not parent_key_revoked) (not exec_terminal))) (= leaf_eff_caps (_ bv0 8))))
(assert (not (=> (or (not root_active) (not agent_active) parent_key_revoked exec_terminal) (and (not leaf_permitted) (= leaf_eff_caps (_ bv0 8))))))
(check-sat)
(exit)
; --- END INV_AMEP_ROOT_AUTHORITY_REVOCATION_LIVENESS ---

; --- BEGIN SRC_E8_OPERATOR_CLI_AND_HKDF_DOMAIN_ORIGIN ---
; Lemma ID: SRC_E8_OPERATOR_CLI_AND_HKDF_DOMAIN_ORIGIN
; Tier: sources | Domain: auth_aal2
; Spec SHA-256: bf879fe7d523926808b14ba494209db8b2a0543eacc78c5de4080506574c7916
(set-logic QF_BV)
(declare-const cli_boot_ok Bool)
(declare-const keyring_0600_nonsymlink Bool)
(declare-const p_kek (_ BitVec 2))
(declare-const p_pepper (_ BitVec 2))
(declare-const p_session (_ BitVec 2))
(declare-const secret_in_argv Bool)
(assert (= cli_boot_ok (and keyring_0600_nonsymlink (not secret_in_argv) (not (= p_kek p_pepper)) (not (= p_kek p_session)) (not (= p_pepper p_session)))))
(assert (not (=> cli_boot_ok (and (not secret_in_argv) (not (= p_kek p_pepper))))))
(check-sat)
(exit)
; --- END SRC_E8_OPERATOR_CLI_AND_HKDF_DOMAIN_ORIGIN ---

; --- BEGIN LEM_S132_ESCALATION_MATRIX_AND_DUAL_CONTROL ---
; Lemma ID: LEM_S132_ESCALATION_MATRIX_AND_DUAL_CONTROL
; Tier: reuse | Domain: auth_aal2
; Spec SHA-256: 2f6c1cc66c0c906be34cebcc2dabf489d21ac47a9fec780a2870f74aca147756
(set-logic QF_BV)
(declare-const approval_ok Bool)
(declare-const approver_1 (_ BitVec 2))
(declare-const approver_2 (_ BitVec 2))
(declare-const cache_allowed Bool)
(declare-const cred_mode (_ BitVec 2))
(declare-const exec_authorized Bool)
(declare-const has_approver_2 Bool)
(declare-const hmac_ok_s132 Bool)
(declare-const manifest_ok Bool)
(declare-const requester (_ BitVec 2))
(declare-const target_scope (_ BitVec 2))
(assert (bvult cred_mode (_ bv3 2)))
(assert (bvult target_scope (_ bv3 2)))
(assert (= exec_authorized (or (and (= target_scope (_ bv0 2)) (= cred_mode (_ bv0 2))) (and (and (= target_scope (_ bv0 2)) (= cred_mode (_ bv1 2))) approval_ok hmac_ok_s132 manifest_ok (not (= requester approver_1))) (and (and (= target_scope (_ bv2 2)) (= cred_mode (_ bv0 2))) approval_ok hmac_ok_s132 manifest_ok has_approver_2 (not (= requester approver_1)) (not (= requester approver_2)) (not (= approver_1 approver_2))) (and (and (= target_scope (_ bv2 2)) (= cred_mode (_ bv2 2))) approval_ok hmac_ok_s132 manifest_ok has_approver_2 (not (= requester approver_1)) (not (= requester approver_2)) (not (= approver_1 approver_2))) (and (and (= target_scope (_ bv1 2)) (= cred_mode (_ bv0 2))) approval_ok hmac_ok_s132 manifest_ok (not (= requester approver_1))) (and (and (= target_scope (_ bv1 2)) (= cred_mode (_ bv1 2))) approval_ok hmac_ok_s132 manifest_ok (not (= requester approver_1))))))
(assert (=> (= target_scope (_ bv2 2)) (not cache_allowed)))
(assert (not (and (=> (and exec_authorized (= target_scope (_ bv2 2))) (and has_approver_2 (not (= requester approver_1)) (not (= requester approver_2)) (not (= approver_1 approver_2)) (not cache_allowed))) (=> (and (= target_scope (_ bv0 2)) (= cred_mode (_ bv2 2))) (not exec_authorized)))))
(check-sat)
(exit)
; --- END LEM_S132_ESCALATION_MATRIX_AND_DUAL_CONTROL ---

; --- BEGIN INV_CUSTOM_FIELD_TAMPER_AUTO_REVOCATION ---
; Lemma ID: INV_CUSTOM_FIELD_TAMPER_AUTO_REVOCATION
; Tier: invariant | Domain: auth_aal2
; Spec SHA-256: 1fcaf797d4dac0ac819e5965ada367b108cf2faca73da45b656b712119189ae1
(set-logic QF_BV)
(declare-const approved_hash (_ BitVec 8))
(declare-const live_hash (_ BitVec 8))
(declare-const script_runs Bool)
(declare-const still_approved Bool)
(declare-const was_approved Bool)
(assert (= still_approved (and was_approved (= approved_hash live_hash))))
(assert (=> script_runs still_approved))
(assert (not (=> (not (= approved_hash live_hash)) (and (not still_approved) (not script_runs)))))
(check-sat)
(exit)
; --- END INV_CUSTOM_FIELD_TAMPER_AUTO_REVOCATION ---

; --- BEGIN INV_ISSUE_LEASE_FENCING_MONOTONICITY ---
; Lemma ID: INV_ISSUE_LEASE_FENCING_MONOTONICITY
; Tier: invariant | Domain: object_graph_ledger
; Spec SHA-256: f274eea186c9569189e9494077a9ef61a8a57ed4d770dbb92f02d372cedd42be
(set-logic QF_BV)
(declare-const caller (_ BitVec 2))
(declare-const curr_token (_ BitVec 8))
(declare-const holder (_ BitVec 2))
(declare-const lease_active Bool)
(declare-const mutation_committed Bool)
(declare-const presented_token (_ BitVec 8))
(assert (= mutation_committed (and (bvule curr_token presented_token) (=> lease_active (= caller holder)))))
(assert (not (and (=> (bvult presented_token curr_token) (not mutation_committed)) (=> (and lease_active (not (= caller holder))) (not mutation_committed)))))
(check-sat)
(exit)
; --- END INV_ISSUE_LEASE_FENCING_MONOTONICITY ---

; --- BEGIN LEM_CIDR_FAIL_CLOSED_ON_MISSING_IP ---
; Lemma ID: LEM_CIDR_FAIL_CLOSED_ON_MISSING_IP
; Tier: reuse | Domain: auth_aal2
; Spec SHA-256: 68f8fa7062b0ac97d22a0cf6e7ae85e0d51a9b539f1be6a5624a6c7524db217a
(set-logic QF_BV)
(declare-const cidr_allowed Bool)
(declare-const has_cidr Bool)
(declare-const ip_matches Bool)
(declare-const ip_present Bool)
(declare-const ip_valid Bool)
(assert (= cidr_allowed (or (not has_cidr) (and ip_present ip_valid ip_matches))))
(assert (not (=> (and has_cidr (or (not ip_present) (not ip_valid) (not ip_matches))) (not cidr_allowed))))
(check-sat)
(exit)
; --- END LEM_CIDR_FAIL_CLOSED_ON_MISSING_IP ---

; --- BEGIN LEM_MCP_SURFACE_AND_TOOL_CONFINEMENT ---
; Lemma ID: LEM_MCP_SURFACE_AND_TOOL_CONFINEMENT
; Tier: reuse | Domain: agent_mcp_attenuation
; Spec SHA-256: dfa6a945f64304b9a3f9943d111b132c5b9dbe93b7132dd9d670edeca4636052
(set-logic QF_BV)
(declare-const bnd_cap_mask (_ BitVec 8))
(declare-const call_permitted Bool)
(declare-const is_admin_path Bool)
(declare-const is_doc_path Bool)
(declare-const is_mutation_method Bool)
(declare-const surf_var (_ BitVec 2))
(declare-const tool_req_cap (_ BitVec 8))
(assert (bvult surf_var (_ bv3 2)))
(assert (bvule (_ bv1 8) tool_req_cap))
(assert (= call_permitted (and (=> is_admin_path (= surf_var (_ bv0 2))) (=> (and (= surf_var (_ bv2 2)) is_mutation_method) is_doc_path) (= (bvand tool_req_cap (bvnot bnd_cap_mask)) (_ bv0 8)))))
(assert (not (=> call_permitted (and (=> (not (= surf_var (_ bv0 2))) (not is_admin_path)) (=> (and (= surf_var (_ bv2 2)) is_mutation_method) is_doc_path) (= (bvand tool_req_cap (bvnot bnd_cap_mask)) (_ bv0 8))))))
(check-sat)
(exit)
; --- END LEM_MCP_SURFACE_AND_TOOL_CONFINEMENT ---

; --- BEGIN SRC_DB_GUC_TRANSACTION_ORIGIN ---
; Lemma ID: SRC_DB_GUC_TRANSACTION_ORIGIN
; Tier: sources | Domain: postgres_rls
; Spec SHA-256: e18b669e323a4a43f632b555d5efd2b44742af641c5c10964e3b7d00c73afdfb
(set-logic QF_BV)
(declare-const guc_mask_10 (_ BitVec 10))
(declare-const in_explicit_tx Bool)
(declare-const orm_query_allowed Bool)
(declare-const rls_bound Bool)
(declare-const rolbypassrls Bool)
(declare-const rolsuper Bool)
(assert (= orm_query_allowed (and in_explicit_tx rls_bound (not rolsuper) (not rolbypassrls) (= guc_mask_10 (_ bv1023 10)))))
(assert (not (=> orm_query_allowed (and in_explicit_tx (not rolsuper) (not rolbypassrls) (= guc_mask_10 (_ bv1023 10))))))
(check-sat)
(exit)
; --- END SRC_DB_GUC_TRANSACTION_ORIGIN ---

; --- BEGIN LEM_RLS_RESTRICTIVE_ISOLATION_AND_SYMMETRY ---
; Lemma ID: LEM_RLS_RESTRICTIVE_ISOLATION_AND_SYMMETRY
; Tier: reuse | Domain: postgres_rls
; Spec SHA-256: 4fa7546f1f42eafae319b73c2c9c557a3f54da0a9f9d9c0fff168e6d1ddf85d4
(set-logic QF_BV)
(declare-const extra_permissive_true Bool)
(declare-const guc_ws_set Bool)
(declare-const has_restrictive Bool)
(declare-const row_visible Bool)
(declare-const row_ws_new (_ BitVec 2))
(declare-const row_ws_old (_ BitVec 2))
(declare-const sess_ws (_ BitVec 2))
(declare-const update_ok Bool)
(assert has_restrictive)
(assert (= row_visible (and (and guc_ws_set (= row_ws_old sess_ws)) (or (and guc_ws_set (= row_ws_old sess_ws)) extra_permissive_true))))
(assert (= update_ok (and row_visible (and guc_ws_set (= row_ws_new sess_ws)))))
(assert (not (and (=> row_visible (and guc_ws_set (= row_ws_old sess_ws))) (=> update_ok (and (= row_ws_old sess_ws) (= row_ws_new sess_ws))))))
(check-sat)
(exit)
; --- END LEM_RLS_RESTRICTIVE_ISOLATION_AND_SYMMETRY ---

; --- BEGIN LEM_S34_ANTI_ENUM_404_AND_TIMING_EQUIVALENCE ---
; Lemma ID: LEM_S34_ANTI_ENUM_404_AND_TIMING_EQUIVALENCE
; Tier: reuse | Domain: obo_rbac
; Spec SHA-256: b779ddfce2fc5efe27febef1ba4c375d92508e5cdc421d799e74ce7af6f2251e
(set-logic QF_BV)
(declare-const eff_caps (_ BitVec 8))
(declare-const elapsed_ms (_ BitVec 8))
(declare-const http_outcome (_ BitVec 2))
(declare-const obj_exists Bool)
(declare-const req_caps (_ BitVec 8))
(declare-const rls_visible Bool)
(assert (bvult http_outcome (_ bv3 2)))
(assert (bvule (_ bv25 8) elapsed_ms))
(assert (=> (not (and obj_exists rls_visible (not (= (bvand eff_caps (_ bv1 8)) (_ bv0 8))))) (= http_outcome (_ bv2 2))))
(assert (=> (and (and obj_exists rls_visible (not (= (bvand eff_caps (_ bv1 8)) (_ bv0 8)))) (not (= (bvand req_caps (bvnot eff_caps)) (_ bv0 8)))) (= http_outcome (_ bv1 2))))
(assert (=> (and (and obj_exists rls_visible (not (= (bvand eff_caps (_ bv1 8)) (_ bv0 8)))) (= (bvand req_caps (bvnot eff_caps)) (_ bv0 8))) (= http_outcome (_ bv0 2))))
(assert (not (and (=> (= http_outcome (_ bv1 2)) (and obj_exists rls_visible (not (= (bvand eff_caps (_ bv1 8)) (_ bv0 8))))) (=> (not (not (= (bvand eff_caps (_ bv1 8)) (_ bv0 8)))) (and (= http_outcome (_ bv2 2)) (bvule (_ bv25 8) elapsed_ms))))))
(check-sat)
(exit)
; --- END LEM_S34_ANTI_ENUM_404_AND_TIMING_EQUIVALENCE ---

; --- BEGIN LEM_SANITIZATION_ORDER_AND_SVG_DAG_SAFETY ---
; Lemma ID: LEM_SANITIZATION_ORDER_AND_SVG_DAG_SAFETY
; Tier: reuse | Domain: hostile_content_secrets
; Spec SHA-256: 7be7b811bf7d65cda797be5fe232e4518e1f92b21184cf479bf9866b8a9e8b8f
(set-logic QF_BV)
(declare-const content_accepted Bool)
(declare-const step_hidden (_ BitVec 3))
(declare-const step_links (_ BitVec 3))
(declare-const step_nh3 (_ BitVec 3))
(declare-const step_unicode (_ BitVec 3))
(declare-const svg_ext_href Bool)
(declare-const svg_has_dtd Bool)
(declare-const svg_use_depth (_ BitVec 4))
(assert (= content_accepted (and (bvult step_unicode step_hidden) (bvult step_hidden step_nh3) (bvult step_nh3 step_links) (not svg_has_dtd) (not svg_ext_href) (bvule svg_use_depth (_ bv5 4)))))
(assert (not (=> content_accepted (and (bvult step_hidden step_nh3) (not svg_has_dtd) (not svg_ext_href) (bvule svg_use_depth (_ bv5 4))))))
(check-sat)
(exit)
; --- END LEM_SANITIZATION_ORDER_AND_SVG_DAG_SAFETY ---

; --- BEGIN SRC_E4_REALTIME_AND_RUNNER_POP_ORIGIN ---
; Lemma ID: SRC_E4_REALTIME_AND_RUNNER_POP_ORIGIN
; Tier: sources | Domain: agent_mcp_attenuation
; Spec SHA-256: 87b476e7ecceca182166c5c1370ae5bb5603f4d8421dce163b1d3fa9098b31a2
(set-logic QF_BV)
(declare-const active_conns (_ BitVec 6))
(declare-const origin_allowed Bool)
(declare-const session_valid Bool)
(declare-const ws_accepted Bool)
(assert (= ws_accepted (and origin_allowed session_valid (bvult active_conns (_ bv16 6)))))
(assert (not (=> ws_accepted (and origin_allowed session_valid (bvule active_conns (_ bv15 6))))))
(check-sat)
(exit)
; --- END SRC_E4_REALTIME_AND_RUNNER_POP_ORIGIN ---

; --- BEGIN THM_ADMIN_AND_ESCALATION_AAL2_INTEGRITY ---
; Lemma ID: THM_ADMIN_AND_ESCALATION_AAL2_INTEGRITY
; Tier: theorem | Domain: auth_aal2
; Spec SHA-256: 932a336ac5326342f96c610d1c1a44b1890c0d03024aabaecc1d6def7607d17c
(set-logic QF_BV)
(declare-const fresh_aal2 Bool)
(declare-const is_server_escalation Bool)
(declare-const manifest_hmac_valid Bool)
(declare-const privileged_op_executed Bool)
(declare-const three_distinct_principals Bool)
(declare-const tier_admin_role Bool)
(assert (=> privileged_op_executed (and fresh_aal2 tier_admin_role manifest_hmac_valid (=> is_server_escalation three_distinct_principals))))
(assert (not (=> (or (not fresh_aal2) (not manifest_hmac_valid) (and is_server_escalation (not three_distinct_principals))) (not privileged_op_executed))))
(check-sat)
(exit)
; --- END THM_ADMIN_AND_ESCALATION_AAL2_INTEGRITY ---

; --- BEGIN THM_AGENT_DELEGATION_CONFINEMENT_AND_REVOCATION ---
; Lemma ID: THM_AGENT_DELEGATION_CONFINEMENT_AND_REVOCATION
; Tier: theorem | Domain: agent_mcp_attenuation
; Spec SHA-256: 920f6b4c9f45d87a88466165a99578953300fae38165d4279087ec26e1e1764b
(set-logic QF_BV)
(declare-const agent_caps (_ BitVec 8))
(declare-const ancestor_revoked Bool)
(declare-const delegated_caps (_ BitVec 8))
(declare-const parent_caps (_ BitVec 8))
(declare-const recursion_depth (_ BitVec 4))
(declare-const subagent_action_ran Bool)
(assert (=> subagent_action_ran (and (= (bvand delegated_caps (bvnot (bvand parent_caps agent_caps))) (_ bv0 8)) (not ancestor_revoked) (= recursion_depth (_ bv0 4)))))
(assert (not (and (=> subagent_action_ran (and (= (bvand delegated_caps (bvnot parent_caps)) (_ bv0 8)) (= (bvand delegated_caps (bvnot agent_caps)) (_ bv0 8)))) (=> (or ancestor_revoked (bvule (_ bv1 4) recursion_depth)) (not subagent_action_ran)))))
(check-sat)
(exit)
; --- END THM_AGENT_DELEGATION_CONFINEMENT_AND_REVOCATION ---

; --- BEGIN THM_CONCURRENT_GRAPH_AND_LEDGER_INTEGRITY ---
; Lemma ID: THM_CONCURRENT_GRAPH_AND_LEDGER_INTEGRITY
; Tier: theorem | Domain: object_graph_ledger
; Spec SHA-256: 6b76d0e8c5b46c97e1de9dc9758fb4ce0cdf25467a44c4ef290f81035ec533d3
(set-logic QF_BV)
(declare-const deny_bits_clear Bool)
(declare-const fencing_matches Bool)
(declare-const graph_tx_committed Bool)
(declare-const hash_chain_verified Bool)
(declare-const invalid_links_audited Bool)
(declare-const no_foreign_lease Bool)
(assert (=> graph_tx_committed (and fencing_matches no_foreign_lease deny_bits_clear hash_chain_verified invalid_links_audited)))
(assert (not (=> (or (not fencing_matches) (not no_foreign_lease) (not hash_chain_verified) (not invalid_links_audited)) (not graph_tx_committed))))
(check-sat)
(exit)
; --- END THM_CONCURRENT_GRAPH_AND_LEDGER_INTEGRITY ---

; --- BEGIN THM_HOSTILE_CONTENT_AND_SECRET_NON_EXFILTRATION ---
; Lemma ID: THM_HOSTILE_CONTENT_AND_SECRET_NON_EXFILTRATION
; Tier: theorem | Domain: hostile_content_secrets
; Spec SHA-256: d23f637894b51cede0c9e987c420f6acb83453391b51a759a858f7e0ae107610
(set-logic QF_BV)
(declare-const hidden_dom_pruned_pre_nh3 Bool)
(declare-const no_surrogates Bool)
(declare-const pipeline_dispatched Bool)
(declare-const svg_acyclic_bounded Bool)
(declare-const zero_egress_secrets Bool)
(declare-const zero_persisted_secrets Bool)
(assert (=> pipeline_dispatched (and no_surrogates hidden_dom_pruned_pre_nh3 svg_acyclic_bounded zero_persisted_secrets zero_egress_secrets)))
(assert (not (=> (or (not no_surrogates) (not hidden_dom_pruned_pre_nh3) (not svg_acyclic_bounded) (not zero_persisted_secrets) (not zero_egress_secrets)) (not pipeline_dispatched))))
(check-sat)
(exit)
; --- END THM_HOSTILE_CONTENT_AND_SECRET_NON_EXFILTRATION ---

; --- BEGIN THM_ZERO_CROSS_TENANT_AND_ENUMERATION_LEAK ---
; Lemma ID: THM_ZERO_CROSS_TENANT_AND_ENUMERATION_LEAK
; Tier: theorem | Domain: postgres_rls
; Spec SHA-256: fc06016fd54992ae56dc16b81d7a40a62d4c1bb392dba39ad106959fa3b20f59
(set-logic QF_BV)
(declare-const allowed_projs (_ BitVec 4))
(declare-const caller_ws (_ BitVec 2))
(declare-const data_disclosed Bool)
(declare-const eff_caps (_ BitVec 8))
(declare-const obj_proj (_ BitVec 2))
(declare-const obj_ws (_ BitVec 2))
(declare-const py_sql_equiv Bool)
(declare-const rls_restrictive_ok Bool)
(declare-const status_is_403 Bool)
(assert (=> data_disclosed (and rls_restrictive_ok py_sql_equiv (= caller_ws obj_ws) (not (= (bvand allowed_projs (bvshl (_ bv1 4) ((_ zero_extend 2) obj_proj))) (_ bv0 4))) (not (= (bvand eff_caps (_ bv1 8)) (_ bv0 8))))))
(assert (=> status_is_403 (and rls_restrictive_ok py_sql_equiv (= caller_ws obj_ws) (not (= (bvand allowed_projs (bvshl (_ bv1 4) ((_ zero_extend 2) obj_proj))) (_ bv0 4))) (not (= (bvand eff_caps (_ bv1 8)) (_ bv0 8))))))
(assert (not (=> (or (not (= caller_ws obj_ws)) (not (not (= (bvand allowed_projs (bvshl (_ bv1 4) ((_ zero_extend 2) obj_proj))) (_ bv0 4)))) (not (not (= (bvand eff_caps (_ bv1 8)) (_ bv0 8))))) (and (not data_disclosed) (not status_is_403)))))
(check-sat)
(exit)
; --- END THM_ZERO_CROSS_TENANT_AND_ENUMERATION_LEAK ---
