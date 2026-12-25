# UI & UX Specialist Gate Audit (Round 2 Delta Sign-Off) - KAN-856

- **Ticket:** `KAN-856` (`[KB-LEMMA-SEC-03] Implement GDP LemmaWitness[L] Capabilities, rls_tx_epoch TOCTOU Binding, FastAPI Guards & AMEP I1..I6 Attenuation`)
- **Specialist Reviewer:** `ux-architect` (ArchitectUX)
- **Audit Round:** Round 2 Post-Remediation Delta Confirmation (`14` files, `3,645` patch lines vs base `a0d08ca869b1492552c0f8e4f0d136aae1d61fd3`)
- **Browser Screenshots & Layout Scope:** `N/A - Non-UI Security Runtime Ticket` (zero `.tsx`, `.css`, or frontend bundle modifications; Admin Studio proof explorer and receipt chips remain scoped to `KAN-859`)

---

## 1. Round 2 Delta Verification (Operator, Multi-Workspace & Error-Contract Coherence)

### 1.1 Ambient Admin Witness Workspace Switching & Multi-Guard Request Coherence
- **`X-KB-Scope-Workspace` parity on ambient admin witnesses:** [guards.py](file:///home/adamoutler/kanban/kanban/security/lemmas/guards.py#L85-L99) adds `_resolve_admin_witness_workspace_id(request, principal)` and wires it into `require_admin_aal2_witness` ([guards.py](file:///home/adamoutler/kanban/kanban/security/lemmas/guards.py#L145-L167)). When an Admin Studio operator switches workspaces via `X-KB-Scope-Workspace` (or `request.state.scoped_workspace_id`), ambient `AdminAal2Proven` witnesses now bind to the active scoped workspace rather than falling back to the operator's home `principal.workspace_id`, matching `require_admin_aal2_tx_witness` ([guards.py](file:///home/adamoutler/kanban/kanban/security/lemmas/guards.py#L183)) and `require_capability_witness` ([guards.py](file:///home/adamoutler/kanban/kanban/security/lemmas/guards.py#L311)).
- **Coherent `request_id` across combined FastAPI witness dependencies:** `_resolve_witness_request_id` ([guards.py](file:///home/adamoutler/kanban/kanban/security/lemmas/guards.py#L61-L83)) caches and reuses `request.state.witness_request_id` across `Request` and `session.info` even when `RequestIdMiddleware` context variables are absent. Routes composing `require_admin_aal2_witness` with `require_capability_witness` on the same HTTP request therefore produce matching `request_id` seals without spurious `WitnessBindingError` rejections during `combine_witnesses`.

### 1.2 Non-Widening `combine_witnesses`, Fail-Closed Minting & Tool-Alias UX
- **Non-widening capability combination:** [witness.py](file:///home/adamoutler/kanban/kanban/security/lemmas/witness.py#L562-L566) unions capability masks (`(w1.capability_mask | w2.capability_mask) & _MAX_CAPABILITY_MASK`) strictly when both witnesses target the same concrete `object_id` (`w1.object_id is not None and w1.object_id == w2.object_id`), and intersects masks (`&`) whenever either witness is ambient (`object_id=None`). Combining an ambient `AdminAal2Proven` witness (`0xFF`) with a narrower object or boundary witness never inflates effective permissions displayed or enforced downstream.
- **Fail-closed unknown `lemma_id` & UUID canonicalization:** `_mint_witness` ([witness.py](file:///home/adamoutler/kanban/kanban/security/lemmas/witness.py#L497-L503)) raises `WitnessForgeryError` when an uncataloged `lemma_id` is passed without an explicit `spec_sha256`, and `_normalize_uuid` canonicalizes `uuid.UUID` subclasses prior to BLAKE2b sealing.
- **Root-to-Docs MCP tool-alias normalization:** `_validate_pair_narrowing` ([attenuation.py](file:///home/adamoutler/kanban/kanban/security/lemmas/attenuation.py#L294-L307)) resolves parent tool names under `parent.surface or child.surface`, preventing false `403 DELEGATION_ATTENUATION_VIOLATION` (`AMEP_I4`) errors when a surface-agnostic parent step (`surface=None`) delegates to `/mcp/docs` using the `"search"` -> `"search_knowledge"` alias.
- **Single monotonic epoch increment per transaction checkout:** `_rebind_on_begin` ([session.py](file:///home/adamoutler/kanban/database/session.py#L262-L268)) reuses `conn.info["rls_tx_epoch"]` stamped by `bind_rls_context_sync`, keeping `rls_tx_epoch` values sequential and predictable in diagnostics traces.

### 1.3 Module Manifest Self-Description (Round 1 Observation #3 Resolved)
- Both [kanban/AGENTS.md](file:///home/adamoutler/kanban/kanban/AGENTS.md#L23) and [database/AGENTS.md](file:///home/adamoutler/kanban/database/AGENTS.md#L23) now document the outbound contracts for `LemmaWitness[L]`, `combine_witnesses`, `attenuation.py`, `guards.py`, `DELEGATION_ATTENUATION_VIOLATION` / `DELEGATION_CHAIN_REVOKED`, and `rls_tx_epoch` `SAVEPOINT` rotation, resolving Round 1 non-blocking observation #3.

---

## 2. Preserved Round 1 UX, RFC 9457, Docs-Taxonomy & S3.4 Anti-Enumeration Invariants

1. **RFC 9457 Problem Details & Exact Wiki `#header-anchor` Links:**
   - [problems.py](file:///home/adamoutler/kanban/kanban/api/problems.py#L148-L162) maps `DELEGATION_ATTENUATION_VIOLATION` (`403`) to `/docs/zero-trust-security-and-access-visibility#monotonic-credentialboundary-enforcement` and `DELEGATION_CHAIN_REVOKED` (`401`) to `/docs/zero-trust-security-and-access-visibility#explicit-credentialboundary-key-scoping-defense` with concise, ASCII-clean, non-leaking operator remediation copy.
   - Confirmed `0` taxonomy or dash violations in [build-check.txt](file:///home/adamoutler/kanban/docs/qa/KAN-856/build-check.txt#L30-L35).
2. **Frontend Error Help Catalog & WebSudo Step-Up Compatibility:**
   - Neither `DELEGATION_ATTENUATION_VIOLATION` nor `DELEGATION_CHAIN_REVOKED` collides with any of the 20 regex fallback rules in [errorHelpCatalog.ts](file:///home/adamoutler/kanban/kanban/web/src/components/help/errorHelpCatalog.ts#L263-L344), and neither triggers false `<WebSudoModalHost />` step-up prompts (`isAal2StepUp: false`), while genuine `403 AAL2_REQUIRED` responses from `Depends(require_admin_aal2)` inside `require_admin_aal2_witness` and `require_admin_aal2_tx_witness` ([guards.py](file:///home/adamoutler/kanban/kanban/security/lemmas/guards.py#L147-L174)) preserve `methods` and `preferred_method` step-up UX and `assert_admin_routes_protected(app) == []`.
3. **S3.4 `25.0ms` `404`-Before-`403` Anti-Enumeration & Non-Secret Fingerprints:**
   - `require_capability_witness` ([guards.py](file:///home/adamoutler/kanban/kanban/security/lemmas/guards.py#L290-L306)) executes inside `timing_floor(floor_ms=25.0)`, returning uniform `404 NOT_FOUND` when `Capability.VIEW` is absent and canonical `403 INSUFFICIENT_CAPABILITY` role-hint copy ([guards.py](file:///home/adamoutler/kanban/kanban/security/lemmas/guards.py#L101-L117)) only after `VIEW` is proven.
   - `token_fingerprint_12` values derive strictly from domain-separated SHA-256 digests (`kb-amep-token-fp/v1`), never raw credential prefixes, keeping future `KAN-859` receipt chips safe to display.
4. **Static Checks & Test Evidence:**
   - [build-check.txt](file:///home/adamoutler/kanban/docs/qa/KAN-856/build-check.txt#L1-L35): all 6 static gates pass (`ruff check .`, `ruff format --check .` on 4,587 files, `mypy` on 1,875 files, `lint-imports` 2 kept / 0 broken preserving `mcp -/-> database`, `check_no_dashes --all`, `check_docs_taxonomy` 0 violations).
   - [unit-test-results.txt](file:///home/adamoutler/kanban/docs/qa/KAN-856/unit-test-results.txt#L25-L33) and [unit-test-results.txt](file:///home/adamoutler/kanban/docs/qa/KAN-856/unit-test-results.txt#L1325-L1327): Part 1A `10 passed in 1.90s` (`99%` combined branch coverage across `506` statements / `174` branches: `attenuation.py` `100%`, `guards.py` `99%`, `witness.py` `100%`), Part 1B `654 passed`, Part 2 `603 passed`.

---

## 3. Non-Blocking Residual Observations (Deferred to Downstream Tickets)

1. **Static Client Catalog Entries for Offline / Pre-Parsed Fallbacks (`KAN-859`):** Because `KAN-856` intentionally leaves `kanban/web/` untouched, static `title` and `remediation` overrides for `DELEGATION_ATTENUATION_VIOLATION` and `DELEGATION_CHAIN_REVOKED` are not yet listed in `ERROR_HELP_CATALOG` ([errorHelpCatalog.ts](file:///home/adamoutler/kanban/kanban/web/src/components/help/errorHelpCatalog.ts#L238-L261)). Server-emitted RFC 9457 `help_url` and `help_summary` fields render cleanly today; adding matching static entries in `KAN-859` will provide identical copy if a client constructs an error view locally without a parsed server body.
2. **UUID-Only Parameter Parsing in `_extract_target_object_id` (`KAN-857`):** `_extract_target_object_id` ([guards.py](file:///home/adamoutler/kanban/kanban/security/lemmas/guards.py#L119-L143)) parses strict UUIDs (`404` on non-UUID strings). Endpoints accepting human-readable canonical keys (such as `KAN-142` on `/api/v1/objects/{object_ref}/access`) that adopt `LemmaWitness` in `KAN-857` should resolve `EntityResolver` keys to UUIDs inside `timing_floor(floor_ms=25.0)` rather than binding `_extract_target_object_id` directly to a human-key path parameter.

---

## VERDICT: APPROVED

`KAN-856` Round 2 passes the UI & UX Specialist Gate. All Round 2 backend witness/guard/attenuation fixes strengthen multi-workspace operator ergonomics and error-contract accuracy while maintaining strict S3.4 anti-enumeration, AAL2 WebSudo step-up compatibility, zero docs-taxonomy or dash violations, and `N/A - Non-UI Security Runtime Ticket` frontend visual scope.


---

# UI & UX Specialist Gate Audit (Round 3 Delta Sign-Off) - KAN-856

- **Ticket:** `KAN-856` (`[KB-LEMMA-SEC-03] Implement GDP LemmaWitness[L] Capabilities, rls_tx_epoch TOCTOU Binding, FastAPI Guards & AMEP I1..I6 Attenuation`)
- **Specialist Reviewer:** `ux-architect` (ArchitectUX)
- **Audit Round:** Round 3 Post-CI Import-Boundary Delta Confirmation (`15` files, `3,660` patch lines vs base `a0d08ca869b1492552c0f8e4f0d136aae1d61fd3`)
- **Browser Screenshots & Layout Scope:** `N/A - Non-UI Security Runtime Ticket` (zero `.tsx`, `.css`, or frontend bundle modifications; Admin Studio proof explorer and receipt chips remain scoped to `KAN-859`)

---

## 1. Round 3 Delta Verification (`kanban.security.lemmas` Zero-`database` AST Boundary)

1. **Module Boundary Re-Export & Guard Import Cleanup:**
   - [deps.py](file:///home/adamoutler/kanban/kanban/api/deps.py#L15-L17) explicitly re-exports `UnboundRLSSessionError` from `database.session`.
   - [guards.py](file:///home/adamoutler/kanban/kanban/security/lemmas/guards.py#L5-L9) and [guards.py](file:///home/adamoutler/kanban/kanban/security/lemmas/guards.py#L20-L27) import `UnboundRLSSessionError` via `kanban.api.deps` rather than `database.rls.context`, keeping every module under `kanban/security/lemmas/` free of direct `database` or `mcp` AST imports while raising the identical `UnboundRLSSessionError` class at runtime when `rls_tx_epoch` is absent.
   - `test_zero_database_and_zero_mcp_imports_in_lemmas_package` passes in [unit-test-results.txt](file:///home/adamoutler/kanban/docs/qa/KAN-856/unit-test-results.txt#L20), and `lint-imports` preserves both layer contracts (`2 kept, 0 broken` across `1,639` files / `7,302` dependencies in [build-check.txt](file:///home/adamoutler/kanban/docs/qa/KAN-856/build-check.txt#L23-L29)).

2. **Preserved UX, RFC 9457, S3.4 Anti-Enumeration & Docs-Taxonomy Contracts:**
   - Zero changes to [problems.py](file:///home/adamoutler/kanban/kanban/api/problems.py#L148-L162) (`DELEGATION_ATTENUATION_VIOLATION` 403 and `DELEGATION_CHAIN_REVOKED` 401 wiki `#header-anchor` links and remediation copy), [errorHelpCatalog.ts](file:///home/adamoutler/kanban/kanban/web/src/components/help/errorHelpCatalog.ts#L252-L344) compatibility, `25.0ms` S3.4 `404`-before-`403` guard timing, `X-KB-Scope-Workspace` ambient admin witness scoping, coherent `request.state.witness_request_id`, or `Depends(require_admin_aal2)` WebSudo step-up semantics.
   - Static checks and full test suites pass in [build-check.txt](file:///home/adamoutler/kanban/docs/qa/KAN-856/build-check.txt#L1-L35) (`check_no_dashes --all` and `check_docs_taxonomy` 0 violations) and [unit-test-results.txt](file:///home/adamoutler/kanban/docs/qa/KAN-856/unit-test-results.txt#L51-L58) (`36 passed in 6.69s` across all `kanban/tests/security/lemmas/` with `99%` combined branch coverage over `505` statements / `174` branches; Part 1B `654 passed`; Part 2 `603 passed`).

---

## 2. Non-Blocking Residual Observations (Unchanged from Round 2)

1. **Static Client Error Catalog Entries (`KAN-859`):** Adding explicit `ERROR_HELP_CATALOG` entries for `DELEGATION_ATTENUATION_VIOLATION` and `DELEGATION_CHAIN_REVOKED` in [errorHelpCatalog.ts](file:///home/adamoutler/kanban/kanban/web/src/components/help/errorHelpCatalog.ts#L238-L261) remains deferred to `KAN-859` when `kanban/web/` is modified (server-supplied RFC 9457 `help_url` and `help_summary` render cleanly today).
2. **UUID-Only Parameter Parsing in `_extract_target_object_id` (`KAN-857`):** Routes accepting human-readable canonical keys (such as `KAN-142`) that adopt `LemmaWitness` in `KAN-857` should resolve `EntityResolver` keys to UUIDs inside `timing_floor(floor_ms=25.0)` rather than binding `_extract_target_object_id` ([guards.py](file:///home/adamoutler/kanban/kanban/security/lemmas/guards.py#L120-L144)) directly to a human-key parameter.

---

## VERDICT: APPROVED

`KAN-856` Round 3 passes the UI & UX Specialist Gate. The 1-import boundary remediation resolves the AST layering check cleanly with zero regression to RFC 9457 problem contracts, S3.4 anti-enumeration, AAL2 WebSudo step-up parity, or `N/A - Non-UI Security Runtime Ticket` visual scope.


---

# UI & UX Specialist Gate Audit (Round 4 Delta Sign-Off) - KAN-856

- **Ticket:** `KAN-856` (`[KB-LEMMA-SEC-03] Implement GDP LemmaWitness[L] Capabilities, rls_tx_epoch TOCTOU Binding, FastAPI Guards & AMEP I1..I6 Attenuation`)
- **Specialist Reviewer:** `ux-architect` (ArchitectUX)
- **Audit Round:** Round 4 Clean-Room R1 Hardening & Secret-Gate Hygiene Delta (`16` files, `3,855` patch lines vs base `a0d08ca869b1492552c0f8e4f0d136aae1d61fd3`)
- **Browser Screenshots & Layout Scope:** `N/A - Non-UI Security Runtime Ticket` (zero `.tsx`, `.css`, or frontend bundle modifications; Admin Studio proof explorer and receipt chips remain scoped to `KAN-859`)

---

## 1. Round 4 Delta Verification (Client/MCP Error-Code Stability & Runtime Hardening)

1. **Fail-Closed Ephemeral Token Bounds & Deterministic `AMEP_I5` Diagnostics:**
   - `_validate_ephemeral_step` ([attenuation.py](file:///home/adamoutler/kanban/kanban/security/lemmas/attenuation.py#L216-L249)) now rejects `remaining_calls is None`, `expires_at_mono_ns is None`, and TTL windows exceeding `MAX_EPHEMERAL_TTL_NS` anchored against `ttl_base = min(now_ns, step.issued_at_mono_ns)` with clear, non-leaking `AMEP_I5` violation strings (`403 DELEGATION_ATTENUATION_VIOLATION`).

2. **Live Ephemeral Introspection Liveness & Backward-Compatible MCP Reason Codes:**
   - `verify_ephemeral_delegation_chain` ([ephemeral_mcp_tokens.py](file:///home/adamoutler/kanban/kanban/security/ephemeral_mcp_tokens.py#L203-L233)) and both non-consuming and consuming paths of `introspect_and_consume_ephemeral_token` ([ephemeral_mcp_tokens.py](file:///home/adamoutler/kanban/kanban/security/ephemeral_mcp_tokens.py#L621-L667) and [ephemeral_mcp_tokens.py](file:///home/adamoutler/kanban/kanban/security/ephemeral_mcp_tokens.py#L734-L764)) now evaluate live `parent_active=principals_active` and `execution_active=exec_active` inside the AMEP `I6` check while mapping `(DelegationRevokedError, DelegationAttenuationError)` to the established `McpIntrospectionResult(active=False, reason="TOKEN_EXPIRED_OR_REVOKED")` contract expected by MCP middleware and agent clients, and explicitly documenting the zero-migration `parent_key_id` boundary ([ephemeral_mcp_tokens.py](file:///home/adamoutler/kanban/kanban/security/ephemeral_mcp_tokens.py#L642-L645)).

3. **Witness Type-Safety, Docstring Clarity & Nested `SAVEPOINT` Rollback Hygiene:**
   - [witness.py](file:///home/adamoutler/kanban/kanban/security/lemmas/witness.py#L313-L318) rejects `bool` and non-`int` `fencing_token` inputs with `WitnessForgeryError`, and `assert_bound` ([witness.py](file:///home/adamoutler/kanban/kanban/security/lemmas/witness.py#L459-L463)) explicitly documents opt-in `agent_principal_id` / `require_agent_match=True` OBO pinning for downstream route authors.
   - `_after_nested_begin` and `_after_soft_rollback` ([session.py](file:///home/adamoutler/kanban/database/session.py#L77-L81) and [session.py](file:///home/adamoutler/kanban/database/session.py#L102-L116)) snapshot `prev_bound` and clear `rls_bound`, `rls_context`, and `rls_tx_epoch` when a nested `SAVEPOINT` rolls back into an unbound outer session.

4. **Preserved RFC 9457, S3.4 Anti-Enumeration, Docs-Taxonomy & Secret-Gate Proofs:**
   - Zero changes to [problems.py](file:///home/adamoutler/kanban/kanban/api/problems.py#L148-L162), [errorHelpCatalog.ts](file:///home/adamoutler/kanban/kanban/web/src/components/help/errorHelpCatalog.ts#L252-L344), `25.0ms` S3.4 `404`-before-`403` timing, `X-KB-Scope-Workspace` ambient admin witness resolution, or `Depends(require_admin_aal2)` WebSudo step-up UX.
   - All `7/7` static and security gates pass in [build-check.txt](file:///home/adamoutler/kanban/docs/qa/KAN-856/build-check.txt#L1-L37) (including `check_no_dashes --all`, `check_docs_taxonomy` `0` violations, and `secret_scan_gate.py --full-history` `0` un-allowlisted secrets), and all 4 test suites pass in [unit-test-results.txt](file:///home/adamoutler/kanban/docs/qa/KAN-856/unit-test-results.txt#L51-L63) (`36 passed` across `kanban/tests/security/lemmas/` with `99%` combined branch coverage across `512` statements / `178` branches, `13 passed` in `test_secret_scan_gate.py`, `654 passed` Part 1B, `603 passed` Part 2).

---

## 2. Non-Blocking Residual Observations (Unchanged from Rounds 2-3)

1. **Static Client Error Catalog Entries (`KAN-859`):** Adding explicit `ERROR_HELP_CATALOG` entries for `DELEGATION_ATTENUATION_VIOLATION` and `DELEGATION_CHAIN_REVOKED` in [errorHelpCatalog.ts](file:///home/adamoutler/kanban/kanban/web/src/components/help/errorHelpCatalog.ts#L238-L261) remains deferred to `KAN-859` when `kanban/web/` is modified (server-supplied RFC 9457 `help_url` and `help_summary` render cleanly today).
2. **UUID-Only Parameter Parsing in `_extract_target_object_id` (`KAN-857`):** Endpoints accepting human-readable canonical keys (such as `KAN-142`) that adopt `LemmaWitness` in `KAN-857` should resolve `EntityResolver` keys to UUIDs inside `timing_floor(floor_ms=25.0)` rather than binding `_extract_target_object_id` ([guards.py](file:///home/adamoutler/kanban/kanban/security/lemmas/guards.py#L120-L144)) directly to a human-key parameter.

---

## VERDICT: APPROVED

`KAN-856` Round 4 passes the UI & UX Specialist Gate. All Clean-Room R1 runtime hardening and secret-scan hygiene updates preserve RFC 9457 problem contracts, MCP introspection compatibility, S3.4 anti-enumeration, AAL2 WebSudo step-up parity, zero docs-taxonomy or dash violations, and `N/A - Non-UI Security Runtime Ticket` visual scope.


---

# UI & UX Specialist Gate Audit (Round 5 Delta Sign-Off) - KAN-856

- **Ticket:** `KAN-856` (`[KB-LEMMA-SEC-03] Implement GDP LemmaWitness[L] Capabilities, rls_tx_epoch TOCTOU Binding, FastAPI Guards & AMEP I1..I6 Attenuation`)
- **Specialist Reviewer:** `ux-architect` (ArchitectUX)
- **Audit Round:** Round 5 Clean-Room R2 Remediation Delta (`16` files, `3,996` patch lines vs base `a0d08ca869b1492552c0f8e4f0d136aae1d61fd3`)
- **Browser Screenshots & Layout Scope:** `N/A - Non-UI Security Runtime Ticket` (zero `.tsx`, `.css`, or frontend bundle modifications; Admin Studio proof explorer and receipt chips remain scoped to `KAN-859`)

---

## 1. Round 5 Delta Verification (Fingerprint Hygiene, Ephemeral Error Precedence & Runtime Hardening)

1. **Domain-Separated `token_fingerprint_12` & `AMEP_I1` Local Depth Cap:**
   - `fingerprint_token_12` ([attenuation.py](file:///home/adamoutler/kanban/kanban/security/lemmas/attenuation.py#L97-L104)) now prepends `_TOKEN_FINGERPRINT_DOMAIN = b"kb-amep-token-fp/v1\x00"` prior to SHA-256 truncation. Any `token_fingerprint_12` surfaced in `DelegationRevokedError` diagnostics or future `KAN-859` receipt chips is cryptographically decoupled from both raw tokens and database `token_sha256` column prefixes.
   - `_validate_pair_narrowing` ([attenuation.py](file:///home/adamoutler/kanban/kanban/security/lemmas/attenuation.py#L261-L271)) adds `child.depth > child.max_depth` to `AMEP_I1`, ensuring narrowed intermediate `max_depth` caps fail closed immediately with `403 DELEGATION_ATTENUATION_VIOLATION`.

2. **Ephemeral Introspection Error Precedence & Call-Budget Conservation:**
   - `verify_ephemeral_delegation_chain` ([ephemeral_mcp_tokens.py](file:///home/adamoutler/kanban/kanban/security/ephemeral_mcp_tokens.py#L214-L220)) propagates `parent_active and execution_active` onto an explicit `parent_step` via `replace(parent_step, active=False)` whenever either liveness signal is false.
   - In `introspect_and_consume_ephemeral_token`, non-consuming checks ([ephemeral_mcp_tokens.py](file:///home/adamoutler/kanban/kanban/security/ephemeral_mcp_tokens.py#L625-L644)) evaluate `_are_principals_active` before returning `EPHEMERAL_CALL_BUDGET_EXCEEDED` (avoiding call-budget state disclosure to disabled principals), and consuming checks ([ephemeral_mcp_tokens.py](file:///home/adamoutler/kanban/kanban/security/ephemeral_mcp_tokens.py#L709-L718)) verify `_are_principals_active` prior to `consume_ephemeral_mcp_token`, preventing disabled principals from burning `calls_used` counters while preserving uniform `reason="TOKEN_EXPIRED_OR_REVOKED"` for MCP clients.

3. **Strict Witness Field Bounds & Multi-Level Nested `SAVEPOINT` Rollback Tracking:**
   - `LemmaWitness.__post_init__` ([witness.py](file:///home/adamoutler/kanban/kanban/security/lemmas/witness.py#L309-L320)) rejects non-`(int, str, None)` `rls_tx_epoch` values and negative `fencing_token` values (`raw_fencing < 0`) with `WitnessForgeryError`.
   - `_after_soft_rollback` and `_after_transaction_end` ([session.py](file:///home/adamoutler/kanban/database/session.py#L84-L129)) store ended nested snapshots in dict-keyed `_rls_ended_sp_snaps[id(transaction)]`, preserving fail-closed `rls_tx_epoch` rotation across double-nested `SAVEPOINT` rollbacks.

4. **Preserved RFC 9457, S3.4 Anti-Enumeration, Docs-Taxonomy & Test Evidence:**
   - Zero changes to [problems.py](file:///home/adamoutler/kanban/kanban/api/problems.py#L148-L162), [errorHelpCatalog.ts](file:///home/adamoutler/kanban/kanban/web/src/components/help/errorHelpCatalog.ts#L252-L344), `25.0ms` S3.4 `404`-before-`403` timing, `X-KB-Scope-Workspace` ambient admin witness scoping, or `Depends(require_admin_aal2)` WebSudo step-up UX.
   - All `7/7` static and security checks pass in [build-check.txt](file:///home/adamoutler/kanban/docs/qa/KAN-856/build-check.txt#L1-L37) (`0` taxonomy, dash, import-layer, or secret-gate violations), and all test suites pass with verbatim commands in [unit-test-results.txt](file:///home/adamoutler/kanban/docs/qa/KAN-856/unit-test-results.txt#L1-L65) (`36 passed in 6.97s` across `kanban/tests/security/lemmas/` with `100%` branch coverage on `attenuation.py` and `witness.py`, `99%` on `guards.py`, `99%` combined across `513` statements / `178` branches; `13 passed` secret-scan gate; `654 passed` Part 1B; `603 passed` Part 2).

---

## 2. Non-Blocking Residual Observations (Unchanged from Rounds 2-4)

1. **Static Client Error Catalog Entries (`KAN-859`):** Adding explicit `ERROR_HELP_CATALOG` entries for `DELEGATION_ATTENUATION_VIOLATION` and `DELEGATION_CHAIN_REVOKED` in [errorHelpCatalog.ts](file:///home/adamoutler/kanban/kanban/web/src/components/help/errorHelpCatalog.ts#L238-L261) remains deferred to `KAN-859` when `kanban/web/` is modified (server-supplied RFC 9457 `help_url` and `help_summary` render cleanly today).
2. **UUID-Only Parameter Parsing in `_extract_target_object_id` (`KAN-857`):** Endpoints accepting human-readable canonical keys (such as `KAN-142`) that adopt `LemmaWitness` in `KAN-857` should resolve `EntityResolver` keys to UUIDs inside `timing_floor(floor_ms=25.0)` rather than binding `_extract_target_object_id` ([guards.py](file:///home/adamoutler/kanban/kanban/security/lemmas/guards.py#L120-L144)) directly to a human-key parameter.

---

## VERDICT: APPROVED

`KAN-856` Round 5 passes the UI & UX Specialist Gate. Domain-separated `token_fingerprint_12` hashing, ephemeral principal-liveness precedence, strict witness field validation, and multi-level `SAVEPOINT` epoch tracking strengthen security and diagnostic hygiene without regression to RFC 9457 contracts, S3.4 anti-enumeration, AAL2 WebSudo step-up parity, or `N/A - Non-UI Security Runtime Ticket` visual scope.
