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
