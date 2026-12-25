# API & Backend Specialist Gate Audit (Round 2): KAN-856

- **Ticket:** `KAN-856` (`[KB-LEMMA-SEC-03] Implement GDP LemmaWitness[L] Capabilities, rls_tx_epoch TOCTOU Binding, FastAPI Guards & AMEP I1..I6 Attenuation`)
- **Auditor:** `backend-architect` (Read-Only Native Subagent)
- **Reviewed Base & Diff:** 14 changed/added files (`3,645` patch lines, `+3,293 / -1`) against base `a0d08ca869b1492552c0f8e4f0d136aae1d61fd3` (`docs/qa/KAN-856/git-diff.patch`, `build-check.txt`, `mypy-phantom-rejection-proof.txt`, `unit-test-results.txt`)

---

## 1. Round 1 Remediation Verification

1. **[BLOCKING-1 Remediated] Non-Widening Ambient Capability Mask Composition (`kanban/security/lemmas/witness.py:562-566`, `kanban/tests/security/lemmas/test_witness_and_guards.py:424-452`):**
   - `combine_witnesses` now unions `(w1.capability_mask | w2.capability_mask) & _MAX_CAPABILITY_MASK` exclusively when `w1.object_id is not None and w1.object_id == w2.object_id`, and intersects `(w1.capability_mask & w2.capability_mask) & _MAX_CAPABILITY_MASK` whenever either or both witnesses are ambient (`object_id is None`).
   - Verified directly in `test_witness_binding_mismatches_and_combine`:
     - `AdminAal2Proven` (`mask=0xFF, object_id=None`) + `AttenuatedDelegationProven` (`mask=1, object_id=None`) -> `capability_mask == 1` (`Capability.VIEW`), `object_id is None`.
     - `AttenuatedDelegationProven` (`mask=1, object_id=None`) + `EditProven` (`mask=5, object_id=oid`) -> `capability_mask == 1`, `object_id == oid`, and `assert_bound(..., required_mask=int(Capability.EDIT))` fails closed with `WitnessBindingError`.
2. **[BLOCKING-2 Remediated] Cross-Workspace `X-KB-Scope-Workspace` & Order-Independent `request_id` Alignment (`kanban/security/lemmas/guards.py:61-99, 145-194, 311-321`, `kanban/security/lemmas/witness.py:217-222, 313-317`, `test_witness_and_guards.py:586-607, 788-873`):**
   - `_resolve_admin_witness_workspace_id(request, principal)` resolves `await resolve_scoped_workspace_id(request, principal, session_factory)` when `app.state.session_factory` is present, falls back to `request.state.scoped_workspace_id` when typed as `uuid.UUID`, and otherwise returns `principal.workspace_id`.
   - `_resolve_witness_request_id(session=None, *, request=None)` synchronizes `request.state.witness_request_id` across `_REQUEST_ID_CTX`, `request.state`, and `session.info["witness_request_id"]` regardless of FastAPI dependency evaluation order.
   - `_normalize_uuid` in `LemmaWitness.__post_init__` normalizes `UUID` subclasses (such as `asyncpg.pgproto.pgproto.UUID` returned from SQL scalar lookups vs stdlib `uuid.UUID` from headers) to exact stdlib `uuid.UUID(bytes=val.bytes)` prior to computing `_seal`, keeping `_resolve_compatible_value` (`type(left) is not type(right)`) type-strict without false mismatches across DB drivers.
   - Verified via `/api/v1/admin/items/{object_id}` combining `Depends(require_admin_aal2_witness)` and `Depends(require_capability_witness(Capability.EDIT))` both on home workspace `ws_a` (without `RequestIdMiddleware`) and cross-workspace `ws_b` via `X-KB-Scope-Workspace`.
3. **[Non-Blocking Items 1..4 Addressed]:**
   - `_mint_witness` (`witness.py:497-503`) raises `WitnessForgeryError` when `lemma_id` is unknown and `spec_sha256` is omitted (`test_witness_and_guards.py:269-277`).
   - `_validate_pair_narrowing` (`attenuation.py:294-298`) normalizes parent tool sets using `parent.surface or child.surface` (`test_amep_attenuation.py:201-225`).
   - `_rebind_on_begin` (`database/session.py:262-268`) reuses `conn.info["rls_tx_epoch"]` stamped by `bind_rls_context_sync` so `conn.info` and `session.info` share a single epoch increment per top-level checkout.
   - `kanban/AGENTS.md:23, 62` and `database/AGENTS.md:23` document the new modules, outbound contracts, and `<50us` `assert_bound` runtime budget.

---

## 2. Core Invariant & Layering Checklist

- **Layering & Supply Chain (`pyproject.toml`, `kanban/security/lemmas/__init__.py`, `docs/qa/KAN-856/build-check.txt`):**
  - Zero new runtime or dev dependencies added.
  - `witness.py` and `attenuation.py` have zero runtime `database` or `sqlalchemy` imports; `guards.py` is not re-exported in `kanban/security/lemmas/__init__.py`; `lint-imports` passes (`2 kept, 0 broken` across `1,639` files).
- **Static Typing & GDP Phantom Proof Discrimination (`docs/qa/KAN-856/mypy-phantom-rejection-proof.txt`, `build-check.txt`):**
  - `mypy` passes across `1,875` source files (`0` issues); standalone `--strict` negative proof rejects `LemmaWitness[ViewProven]` where `LemmaWitness[EditProven]` is required and rejects `Conj[ViewProven, EditProven]` where `Conj[EditProven, ViewProven]` is required (`exit 1`, `[arg-type]`).
- **Runtime Sealing, TOCTOU Epoch Lifecycle & Performance (`witness.py:267-479`, `database/session.py:70-134`, `test_witness_and_guards.py:192-315, 525-571, 610-681`):**
  - Direct construction, sentinel spoofing, `copy`, `deepcopy`, `dataclasses.replace`, `__replace__`, `pickle`, `object.__new__`, subclassing, and `object.__setattr__` slot mutation all fail closed with `WitnessForgeryError`, with `_MINT_CAPABILITY` absent from instance slots and GC referents.
  - `rls_tx_epoch` preserves epoch across benign `SAVEPOINT`, rotates epoch and restores `rls_context` on rolled-back rebind savepoints (preventing privilege splicing), rotates on mid-tx `bind_rls_context`, and clears on top-level `commit()` / `rollback()` / teardown.
  - Median `assert_bound` latency verified `< 50.0us` in `test_assert_bound_latency_budget_flake_free`.
- **FastAPI S3.4 Anti-Enumeration, Admin AAL2 Audit & AMEP `I1..I6` Attenuation (`guards.py:119-323`, `attenuation.py:139-372`, `ephemeral_mcp_tokens.py:188-323, 644-661, 738-756`, `mcp_keys.py:733-794, 1086-1100, 1226-1266, 1454-1469`, `kanban/api/problems.py:148-162`):**
  - `assert_admin_routes_protected(app) == []` holds across both `require_admin_aal2_witness` and `require_admin_aal2_tx_witness`.
  - Missing, malformed, cross-workspace, ephemeral-out-of-project, and `VIEW`-denied object targets return uniform HTTP `404` under the `25.0ms` timing floor; `403 INSUFFICIENT_CAPABILITY` is emitted only when `Capability.VIEW` is held.
  - `DelegationStep` enforces `^[0-9a-f]{12}$` fingerprints without echoing rejected raw token strings, enforces `AMEP_I1..AMEP_I6` across 4-hop chains, and passes all `654` Part 1B (`database/tests/` + lemma tests, `99%` branch coverage: `witness.py` `100%`, `attenuation.py` `100%`, `guards.py` `99%`) and `603` Part 2 (`mcp/tests/` + key/ephemeral security suites) tests under `-W error`.

---

## 3. Residual Risks & Non-Blocking Observations

1. **Single Partial Branch in JSON Body Extraction (`kanban/security/lemmas/guards.py:135->137`):**
   - When `body_attr` is configured and a client submits valid JSON whose root value is not a JSON object (for example `[1, 2, 3]`), `isinstance(body, dict)` evaluates `False` (`135->137`), leaving `raw_val = None` and failing closed via `not_found()` (HTTP `404`) at line `138`. Module branch coverage remains `99%` (`37/38` branches in `guards.py`; `173/174` combined).
2. **In-Process Ephemeral Witness Scope (`kanban/security/lemmas/witness.py:49-57, 350-365`):**
   - `_PROCESS_WITNESS_KEY`, `time.monotonic_ns()`, and `next_rls_tx_epoch()` intentionally bind `LemmaWitness[L]` to a single Python worker process and active transaction (`MAX_WITNESS_TTL_NS = 5_000_000_000` ns = 5s; pickling and state extraction forbidden). Cross-process audit persistence must use redacted proof receipts rather than serialized witness instances.
3. **Pre-Existing Workload JWT `capability_mask` Claim Coercion (`kanban/security/mcp_keys.py:1052`):**
   - Pre-existing `int(claims.get("capability_mask", 255))` executes prior to `_verify_introspection_attenuation`; out-of-range integer masks (`< 0` or `> 255`) are rejected fail-closed by `AMEP_I3` (`mcp_keys.py:1086-1100`).

---

## VERDICT: APPROVED

`KAN-856` satisfies all GDP witness unforgeability, `rls_tx_epoch` TOCTOU/savepoint-rollback isolation, FastAPI S3.4 anti-enumeration & `assert_admin_routes_protected` contracts, AMEP `I1..I6` multi-hop attenuation rules, `import-linter` boundaries, and `>=95%` branch coverage (`99%` achieved). Ready for QA gate closure and CI push.


---

# API & Backend Specialist Gate Audit (Round 3 Delta): KAN-856

- **Ticket:** `KAN-856` (`[KB-LEMMA-SEC-03] Implement GDP LemmaWitness[L] Capabilities, rls_tx_epoch TOCTOU Binding, FastAPI Guards & AMEP I1..I6 Attenuation`)
- **Auditor:** `backend-architect` (Read-Only Native Subagent)
- **Reviewed Delta & Artifacts:** 15 changed/added files (`3,660` patch lines, `+3,297 / -1`) against base `a0d08ca869b1492552c0f8e4f0d136aae1d61fd3` (`kanban/api/deps.py:15-17`, `kanban/security/lemmas/guards.py:5-8, 20-27`, `docs/qa/KAN-856/{git-diff.patch,build-check.txt,unit-test-results.txt}`)

---

## Round 3 Delta Verification

1. **Zero Test Weakening & AST Package Import Hygiene (`kanban/api/deps.py:15-17`, `kanban/security/lemmas/guards.py:20-27`, `kanban/tests/security/lemmas/test_prover_and_smt2.py:112-120`):**
   - `kanban/api/deps.py` explicitly re-exports `UnboundRLSSessionError` from `database.session` (`UnboundRLSSessionError as UnboundRLSSessionError`, matching its existing `RLSContext` and `get_rls_session` responsibility), and `kanban/security/lemmas/guards.py` imports `UnboundRLSSessionError` from `kanban.api.deps`.
   - `kanban/security/lemmas/*.py` now contains zero direct `database*` or `mcp*` AST import nodes, satisfying `test_zero_database_and_zero_mcp_imports_in_lemmas_package` unmodified (`36 passed in 6.69s` across all `kanban/tests/security/lemmas/` suites under `-W error`).
   - `guards.py` remains intentionally excluded from `kanban/security/lemmas/__init__.py`, keeping `lint-imports` clean (`2 kept, 0 broken` across `1,639` files and `7,302` dependencies).
2. **Static, Coverage & Regression Proof Verification (`docs/qa/KAN-856/build-check.txt`, `docs/qa/KAN-856/unit-test-results.txt`):**
   - All 6 static checks pass (`ruff check .`, `ruff format --check .` across `4,589` files, `mypy` across `1,875` files, `lint-imports`, `check_no_dashes --all`, `check_docs_taxonomy` `0` violations).
   - Branch coverage across new modules remains `99%` (`attenuation.py` `100%`, `witness.py` `100%`, `guards.py` `99%` with single fail-closed partial branch `136->138` on non-dict JSON bodies; `505` statements, `0` missed, `173/174` branches covered).
   - Part 1B (`654 passed`) and Part 2 (`603 passed`) remain green under `-W error`.
   - Residual scope notes from Round 2 (single partial branch `136->138`, in-process ephemeral `LemmaWitness` sealing, and pre-existing `mcp_keys.py:1052` integer coercion) remain unchanged and non-blocking.

---

## VERDICT: APPROVED

Round 3 delta cleanly resolves the `test_zero_database_and_zero_mcp_imports_in_lemmas_package` AST check without weakening any test or boundary contract. Ready for CI push and final QA gate closure.


---

# API & Backend Specialist Gate Audit (Round 4 Delta): KAN-856

- **Ticket:** `KAN-856` (`[KB-LEMMA-SEC-03] Implement GDP LemmaWitness[L] Capabilities, rls_tx_epoch TOCTOU Binding, FastAPI Guards & AMEP I1..I6 Attenuation`)
- **Auditor:** `backend-architect` (Read-Only Native Subagent)
- **Reviewed Delta & Artifacts:** 16 changed/added files (`3,855` patch lines, `+3,437 / -21`) against base `a0d08ca869b1492552c0f8e4f0d136aae1d61fd3` (`docs/qa/KAN-856/{git-diff.patch,build-check.txt,mypy-phantom-rejection-proof.txt,unit-test-results.txt}`)

---

## Round 4 Clean-Room R1 Hardening Verification

1. **Ephemeral Step `AMEP_I5` Budget & TTL Pinning (`kanban/security/lemmas/attenuation.py:212-249`, `kanban/tests/security/lemmas/test_amep_attenuation.py:358-392`):**
   - `_validate_ephemeral_step(step, idx, now_ns)` now rejects `remaining_calls is None`, rejects `expires_at_mono_ns is None`, and bounds `(step.expires_at_mono_ns - ttl_base) <= MAX_EPHEMERAL_TTL_NS` against `ttl_base = min(now_ns, step.issued_at_mono_ns) if step.issued_at_mono_ns is not None else now_ns`.
   - Closes both omitted-`issued_at_mono_ns` and future-dated-`issued_at_mono_ns` TTL extension vectors while preserving valid elapsed-window checks when `issued_at_mono_ns <= now_ns`.
2. **Unbound Outer Session Fail-Closed Savepoint Rollback (`database/session.py:70-116`, `kanban/tests/security/lemmas/test_witness_and_guards.py:702-715`):**
   - `_after_nested_begin` snapshots `(bool(session.info.get("rls_bound", False)), rls_context, rls_tx_epoch)`.
   - On `_after_soft_rollback`, when `not prev_bound or prev_ctx is None`, `rls_bound`, `rls_context`, and `rls_tx_epoch` are all popped (never minting a live `rls_tx_epoch` on an unbound outer transaction), causing subsequent ORM execution on `raw_sess` to raise `UnboundRLSSessionError`.
3. **Strict `fencing_token` Type Validation & OBO Agent Docstring Contract (`kanban/security/lemmas/witness.py:313-318, 459-463`, `test_witness_and_guards.py:278-297`):**
   - `LemmaWitness.__post_init__` rejects `bool` and non-`int` `fencing_token` values with `WitnessForgeryError` before computing `_seal`.
   - `assert_bound` explicitly documents opt-in OBO `agent_principal_id` / `require_agent_match=True` pinning.
4. **Live `AMEP_I6` Revocation Evaluation in `introspect_and_consume_ephemeral_token` (`kanban/security/ephemeral_mcp_tokens.py:621-667, 734-765`):**
   - Both non-consuming and consuming introspection paths evaluate `exec_active` and `principals_active` and pass `parent_active=principals_active, execution_active=exec_active` into `verify_ephemeral_delegation_chain` (preserving `EPHEMERAL_CALL_BUDGET_EXCEEDED` only when `exec_active` is `True`, and translating `DelegationRevokedError` to `TOKEN_EXPIRED_OR_REVOKED` for MCP middleware compatibility while documenting the zero-migration `parent_key_id` boundary).
5. **Secret-Scan Gate & Verbatim Phantom Proof Reproducibility (`.secret-scan-baseline.json:353-412`, `test_amep_attenuation.py:50-53`, `docs/qa/KAN-856/{build-check.txt,mypy-phantom-rejection-proof.txt,unit-test-results.txt}`):**
   - All 7 static and security gates exit `0` (`ruff check`, `ruff format --check` across `4,589` files, `mypy` across `1,875` files, `lint-imports` `2 kept / 0 broken`, `check_no_dashes --all`, `check_docs_taxonomy` `0` violations, and `secret_scan_gate.py --full-history` `0` un-allowlisted secrets).
   - `mypy-phantom-rejection-proof.txt` records the exact standalone `mypy --strict -c` commands and `[arg-type]` rejection / positive acceptance outputs.
   - All test suites pass under `-W error`: Part 1A (`36 passed`), Part 1A-SEC (`13 passed`), Part 1B (`654 passed`), Part 2 (`603 passed`), with `99%` combined branch coverage (`witness.py` `100%`, `attenuation.py` `99%`, `guards.py` `99%`; `511/512` statements, `176/178` branches).

---

## Non-Blocking Residual Notes

1. **Two Unhit Fail-Closed Partial Branches (`attenuation.py:322`, `guards.py:136->138`):**
   - In `attenuation.py:319-326`, because `_validate_single_step` now rejects `ephemeral_token` `remaining_calls is None` or `> 25` prior to `_validate_pair_narrowing`, line `322` (`child.remaining_calls > parent.remaining_calls`) is only reached when a valid sub-25 budget still widens relative to a narrower parent (for example `parent.remaining_calls=10 -> child.remaining_calls=15`).
   - In `guards.py:136->138`, non-`dict` JSON bodies bypass `isinstance(body, dict)` and raise HTTP `404` via `not_found()`. Both modules remain at `99%` branch coverage (`99%` combined).
2. **In-Process Ephemeral Witness Scope & Pre-Existing Workload Claim Coercion:**
   - Unchanged from Rounds 2-3 (`_PROCESS_WITNESS_KEY` + `time.monotonic_ns()` 5s in-process lifetime; pre-existing `int(claims.get("capability_mask", 255))` in `mcp_keys.py:1052` bounded by `AMEP_I3`).

---

## VERDICT: APPROVED

All Clean-Room R1 hardening items are soundly implemented, covered by negative regression tests, and verified across all 7 static/security gates and `1,306` passing unit/integration tests (`99%` branch coverage). Ready for CI push and final Dual-Gate closure.


---

# API & Backend Specialist Gate Audit (Round 5 Delta): KAN-856

- **Ticket:** `KAN-856` (`[KB-LEMMA-SEC-03] Implement GDP LemmaWitness[L] Capabilities, rls_tx_epoch TOCTOU Binding, FastAPI Guards & AMEP I1..I6 Attenuation`)
- **Auditor:** `backend-architect` (Read-Only Native Subagent)
- **Reviewed Delta & Artifacts:** 16 changed/added files (`3,996` patch lines, `+3,548 / -26`) against base `a0d08ca869b1492552c0f8e4f0d136aae1d61fd3` (`docs/qa/KAN-856/{git-diff.patch,build-check.txt,mypy-phantom-rejection-proof.txt,unit-test-results.txt}`)

---

## Round 5 Clean-Room R2 Remediation Verification

1. **Multi-Level Nested Savepoint Snapshot Map (`database/session.py:84-129, 252, 294`, `kanban/tests/security/lemmas/test_witness_and_guards.py:736-767`):**
   - Replaced single-slot `_rls_ended_sp_snap` with `_rls_ended_sp_snaps` dictionary keyed by `id(transaction)` (populated in `_after_transaction_end`, popped by `id(previous_transaction)` in `_after_soft_rollback`, and cleared on top-level `_after_transaction_end`, `_rebind_on_begin`, and `finally:`).
   - Verified under both sequential double-nested savepoint rollbacks (`sp2.rollback()` followed by `sp1.rollback()`) and direct outer rollback while an inner savepoint remains open (`sp_outer.rollback()`). Even if CPython reuses an ended savepoint's memory address within the same outer transaction, `_after_transaction_end` overwrites `ended_snaps[id(tx)]` with the new savepoint's snapshot immediately before `_after_soft_rollback` pops it.
2. **Domain-Separated `fingerprint_token_12`, `child.max_depth` Enforcement & `100%` `attenuation.py` Coverage (`kanban/security/lemmas/attenuation.py:97-104, 261-266, 323-330`, `kanban/tests/security/lemmas/test_amep_attenuation.py:307, 369`):**
   - `fingerprint_token_12` prepends `_TOKEN_FINGERPRINT_DOMAIN = b"kb-amep-token-fp/v1\x00"` prior to SHA-256 hashing so 12-hex AMEP fingerprints are cryptographically domain-separated from persisted `token_sha256` / `key_hash` digests.
   - `_validate_pair_narrowing` now enforces `child.depth <= child.max_depth` alongside `root_max_depth` and `child.max_depth <= parent.max_depth` (`AMEP_I1`).
   - Sub-25 `remaining_calls` widening (`10 -> 15`) is covered directly, bringing `kanban/security/lemmas/attenuation.py` to `100%` statement and `100%` branch coverage (`152/152` statements, `72/72` branches).
3. **`parent_step` Liveness Propagation & Pre-Decrement Principal Check (`kanban/security/ephemeral_mcp_tokens.py:214-220, 626-645, 698-718`, `test_amep_attenuation.py:520-579`):**
   - `verify_ephemeral_delegation_chain` propagates `not (parent_active and execution_active)` onto explicit `parent_step` inputs via `replace(parent_step, active=False)`, guaranteeing `AMEP_I6` (`DelegationRevokedError`) fires regardless of whether `parent_step` was supplied.
   - Non-consuming `introspect_and_consume_ephemeral_token` gates `EPHEMERAL_CALL_BUDGET_EXCEEDED` on `exec_active and principals_active` so disabled principals return `TOKEN_EXPIRED_OR_REVOKED` without leaking call-budget counters.
   - Consuming `introspect_and_consume_ephemeral_token` verifies `_are_principals_active` before calling `consume_ephemeral_mcp_token(:digest, :tool_name)`, preventing revoked/disabled principals from incrementing `calls_used` in PostgreSQL.
4. **Strict `rls_tx_epoch` & Non-Negative `fencing_token` Guards (`kanban/security/lemmas/witness.py:309-320`, `test_witness_and_guards.py:298-318`):**
   - `LemmaWitness.__post_init__` rejects non-`(int | str)` / `bool` `rls_tx_epoch` values and negative / `bool` / non-`int` `fencing_token` values with `WitnessForgeryError`, maintaining `100%` statement and `100%` branch coverage (`261/261` statements, `68/68` branches).
5. **Static, Security & Coverage Proof Verification (`docs/qa/KAN-856/{build-check.txt,unit-test-results.txt}`):**
   - All 7 static and security gates exit `0` (`ruff check`, `ruff format --check` across `4,589` files, `mypy` across `1,875` files, `lint-imports` `2 kept / 0 broken`, `check_no_dashes --all`, `check_docs_taxonomy` `0` violations, `secret_scan_gate.py --full-history` `0` un-allowlisted secrets).
   - `unit-test-results.txt` records verbatim `uv run pytest` invocations with `36` (`Part 1A`), `13` (`Part 1A-SEC`), `654` (`Part 1B`), and `603` (`Part 2`) passing tests under `-W error`, achieving `99%` combined branch coverage (`attenuation.py` `100%`, `witness.py` `100%`, `guards.py` `99%`; `513/513` statements, `177/178` branches).

---

## Non-Blocking Residual Notes

1. **Minor Manifest Prose Drift (`database/AGENTS.md:23`):**
   - `database/AGENTS.md:23` still mentions `with single-slot _rls_ended_sp_snap` from Round 2 rather than `_rls_ended_sp_snaps` keyed by transaction ID. Updating that single identifier in `database/AGENTS.md:23` is optional polish to avoid any doc-vs-code nit in Clean-Room R3.
2. **Remaining Scope Notes (`guards.py:136->138`, in-process 5s witness lifetime, pre-existing `mcp_keys.py:1052`):**
   - Single partial branch `136->138` in `guards.py` fails closed via `not_found()` (HTTP `404`) on non-`dict` JSON bodies; `LemmaWitness` remains intentionally unpicklable and process-local (`5s` max TTL).

---

## VERDICT: APPROVED

All Clean-Room R2 findings are soundly remediated and backed by negative regression tests with `100%` statement coverage (`513/513`) and `99%` branch coverage (`177/178`). Ready for CI push and final Dual-Gate closure.
