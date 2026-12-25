# KAN-856 Verification Packet (Factual Summary)

- **Ticket:** `KAN-856` (`[KB-LEMMA-SEC-03] Implement GDP LemmaWitness[L] Capabilities, rls_tx_epoch TOCTOU Binding, FastAPI Guards & AMEP I1..I6 Attenuation`)
- **Base Commit:** `a0d08ca869b1492552c0f8e4f0d136aae1d61fd3`
- **Database Migrations Required:** None (0 Alembic migrations added or modified).
- **UI Screenshots:** `N/A - Non-UI Security Runtime Ticket` (0 `.tsx`, `.css`, or frontend files modified by `KAN-856`; only RFC 9457 entries added to `kanban/api/problems.py`, cross-checked against `kanban/web/src/components/help/errorHelpCatalog.ts` and `scripts.check_docs_taxonomy`).

## Changed and Added Files (16 files, +3,548 / -26 lines)

1. `.secret-scan-baseline.json` (+18): appends 3 verified-synthetic `KANBAN_INTERNAL_KEY` SHA-256 digests (`217dbde70a1d92f5...`, `37dee70c7f13e232...`, `dc169f15ceda0094...`) matching synthetic test strings originally committed in `c659de6d` (zero existing entries modified or removed).
2. `database/rls/__init__.py` (+2): re-exports `next_rls_tx_epoch`.
3. `database/rls/context.py` (+12): adds monotonic `next_rls_tx_epoch()` and stamps `rls_tx_epoch` in `bind_rls_context_sync` (`conn.info`) and `bind_rls_context` (`session.info`).
4. `database/session.py` (+74): adds `_after_nested_begin` snapshotting `(rls_bound, rls_context, rls_tx_epoch)`, `_after_soft_rollback` (with dict-keyed `_rls_ended_sp_snaps` matching SQLAlchemy 2.x event order across double-nested savepoints, clearing `rls_bound`/`rls_context`/`rls_tx_epoch` when rolling back to an unbound outer session without minting an epoch), `_rebind_on_begin` reusing `conn.info["rls_tx_epoch"]`, and cleanup symmetry in `_after_transaction_end` and `finally:`.
5. `database/AGENTS.md` (+1/-1): updates `database.session` outbound contract summary (referencing dict-keyed `_rls_ended_sp_snaps`; fixed Round 5 doc-drift note after specialist sign-off).
6. `kanban/AGENTS.md` (+2): documents `witness.py`, `attenuation.py`, `guards.py`, RFC 9457 codes, and `<50us` `assert_bound` runtime budget.
7. `kanban/api/deps.py` (+3): explicitly re-exports `UnboundRLSSessionError` from `database.session` (`# noqa: PLC0414`) so `kanban/security/lemmas/guards.py` holds zero direct `database.*` AST imports.
8. `kanban/api/problems.py` (+14): adds `DELEGATION_ATTENUATION_VIOLATION` (403) and `DELEGATION_CHAIN_REVOKED` (401) to `PROBLEM_HELP_CATALOG` with verified wiki `#header-anchor` doc paths.
9. `kanban/security/lemmas/__init__.py` (+64): exports public symbols from `witness.py` and `attenuation.py`; omits `guards.py` to preserve `mcp -/-> database`.
10. `kanban/security/lemmas/witness.py` (+597, new): zero runtime `database`/`sqlalchemy` imports; PEP 695 `LemmaWitness[L: ProofTag]` with distinct `Literal[...]` tag discriminators, `_MINT_CAPABILITY` `InitVar`, `_normalize_uuid()` canonicalization prior to BLAKE2b sealing, strict `int | str | None` `rls_tx_epoch` (no `bool`) and non-negative `int | None` `fencing_token` (no `bool`) validation, blocked subclass/copy/deepcopy/replace/pickle/getstate, fail-closed unknown `lemma_id` lookup in `_mint_witness`, `assert_bound` (documenting opt-in `agent_principal_id`/`require_agent_match=True` OBO pinning), and non-widening `combine_witnesses` (unions only on matching non-`None` `object_id`, intersects whenever either witness has `object_id=None`).
11. `kanban/security/lemmas/attenuation.py` (+379, new): zero runtime `database`/`sqlalchemy` imports; domain-separated `fingerprint_token_12()` (`b"kb-amep-token-fp/v1\x00"` + raw bytes, decoupled from DB `token_sha256`), `DelegationStep` with `^[0-9a-f]{12}$` validation without echoing rejected secrets, `AMEP_I1..AMEP_I6` checks (incl. `child.depth > child.max_depth`), `parent.surface or child.surface` tool-alias normalization, and fail-closed `_validate_ephemeral_step(step, idx, now_ns)` requiring explicit `remaining_calls <= 25` and `expires_at_mono_ns` bounded against `ttl_base = min(now_ns, step.issued_at_mono_ns)` (or `now_ns`).
12. `kanban/security/lemmas/guards.py` (+324, new): zero direct `database.*` AST imports (`UnboundRLSSessionError` imported from `kanban.api.deps`); FastAPI dependencies (`require_admin_aal2_witness`, `require_admin_aal2_tx_witness` declaring `Depends(require_admin_aal2)`, `@overload` `require_capability_witness` with `timing_floor(floor_ms=25.0)` and S3.4 `404`-before-`403`), `_resolve_admin_witness_workspace_id` honoring `X-KB-Scope-Workspace` / `request.state.scoped_workspace_id`, and coherent `_resolve_witness_request_id` sharing `request.state.witness_request_id`.
13. `kanban/security/ephemeral_mcp_tokens.py` (+276): adds `_expiry_to_mono_ns`, `verify_ephemeral_delegation_chain` (propagating `parent_active` and `execution_active` even when `parent_step` is supplied via `replace(parent_step, active=False)`), `_enforce_ephemeral_attenuation_or_raise`, optional `parent_step` on `mint_ephemeral_token`, non-consuming `_are_principals_active` check before `EPHEMERAL_CALL_BUDGET_EXCEEDED`, pre-consume `_are_principals_active` check before `consume_ephemeral_mcp_token` (preventing disabled principals from burning `calls_used`), and live `parent_active`/`execution_active` passed into `verify_ephemeral_delegation_chain` (preserving `TOKEN_EXPIRED_OR_REVOKED` reason compatibility and documenting zero-migration `parent_key_id` boundary).
14. `kanban/security/mcp_keys.py` (+143): adds `_verify_introspection_attenuation` wired into workload JWT, OAuth 2.1 JWT, and MCP API key introspection paths without clamping legacy `McpApiKey.capability_mask`.
15. `kanban/tests/security/lemmas/test_witness_and_guards.py` (+1,054, new): tests mint/binding, forgery vectors (incl. `fencing_token=True`, `"1"`, `-1`, and `rls_tx_epoch=object()`), ambient+ambient and ambient+object `combine_witnesses`, unknown `lemma_id`, `<50us` median `assert_bound` latency, `rls_tx_epoch` savepoint/rollback/rebind lifecycle (incl. unbound outer `RLSAsyncSession` and double-nested savepoint rollbacks both sequential and simultaneous), combined FastAPI routes without `RequestIdMiddleware`, `X-KB-Scope-Workspace` scoping, S3.4 404/403 anti-enumeration, and `assert_admin_routes_protected(app) == []`.
16. `kanban/tests/security/lemmas/test_amep_attenuation.py` (+610, new): tests 4-hop chain, domain-separated `fingerprint_token_12` decoupling, dynamic `_syn_tok()` helper, `surface=None` alias normalization, `AMEP_I1..AMEP_I6` negative cases (incl. intermediate `child.depth > child.max_depth`, sub-25 `remaining_calls` widening `10 -> 15`, `issued_at_mono_ns=None`, `expires_at_mono_ns=None`, `remaining_calls=None`, future-dated `issued_at_mono_ns`), `parent_step` + `parent_active=False` propagation, and live DB `ephemeral_mcp_tokens` (asserting `calls_used` unchanged when root principal is `DISABLED`) / `mcp_keys` wiring.

## Specialist Review, CI & Clean-Room History

- **Specialist Round 1 (`backend-architect`):** `CHANGES_REQUESTED` (`combine_witnesses` ambient widening, workspace/`request_id` split-brain).
- **Specialist Round 2 (`backend-architect`, `ux-architect`):** `APPROVED` after fixing both blockers + `_normalize_uuid()`.
- **CI Run 361 (`c659de6d`):** `py-kanban-core` failed `test_zero_database_and_zero_mcp_imports_in_lemmas_package`. Fixed in `e9204581`; Specialist Round 3 `APPROVED`.
- **CI Run 362 (`e9204581`):** 11/14 passed; `secret-history-gate` failed on 3 verified-synthetic test strings from `c659de6d`. Fixed in `51653801` via `_syn_tok()` + `.secret-scan-baseline.json`.
- **CI Run 363 (`51653801`):** 11/14 passed; `web-unit` failed on pre-existing `CreateProjectModal.tsx` ref race. Fixed in standalone non-`KAN-856` commit `4aaa4fa3` (CI Run 364: 14/14 `success`).
- **Clean-Room R1 (`a0675ad3`):** `B+ / NEEDS_WORK` (5 items). Fixed in `eb5b5ca5` (Specialist Round 4 `APPROVED`; **CI Run 365**: 14/14 `success`, native gate `8b89c04f` `Grade A`, reopened to `In Progress` due to concurrent Clean-Room R2).
- **Clean-Room R2 (`88a1002a`):** Confirmed 5/5 R1 items fixed; returned `B+ / NEEDS_WORK` on 5 new items (`_rls_ended_sp_snaps` dict, `parent_active` with `parent_step`, pre-consume `_are_principals_active`, `kb-amep-token-fp/v1` domain separation, `AMEP_I1` `child.depth > child.max_depth` + sub-25 `remaining_calls` test + verbatim `pytest` commands + CI status evidence).
- **Round 6 Remediation (this commit):** Resolved all 5 Clean-Room R2 items, tightened `rls_tx_epoch`/`fencing_token` validation, and fixed `database/AGENTS.md:23` prose reference to `_rls_ended_sp_snaps`. Obtained **Round 5 Delta `APPROVED`** from both `backend-architect` (`api-specialist-review.md`) and `ux-architect` (`ui-specialist-review.md`).

### Baseline Historical CI Run 365 (`eb5b5ca5`, 14/14 `success`, superseded by Run 366 on push of Round 6)
- `coverage-gate`: success (54s) | `docker-build`: success (2m58s) | `docker-push`: success (2m46s)
- `license-gate`: success (27s) | `lint-type`: success (49s) | `perf-budgets`: success (49s)
- `py-db-tests`: success (46s) | `py-kanban-api`: success (8m31s) | `py-kanban-core`: success (7m25s)
- `py-unit-fast`: success (1m14s) | `secret-history-gate`: success (32s) | `stride-security-gate`: success (1m29s)
- `web-check-build`: success (2m32s) | `web-unit`: success (2m5s)

## Verification Artifacts in `docs/qa/KAN-856/`

- `build-check.txt`: exit 0 across 7 checks: `ruff check .`, `ruff format --check .` (4,589 files), `mypy` (1,875 source files), `lint-imports` (2 kept, 0 broken), `python -m scripts.check_no_dashes --all`, `python -m scripts.check_docs_taxonomy` (0 violations), and `python3 scripts/ci/secret_scan_gate.py --full-history` (0 un-allowlisted secrets).
- `mypy-phantom-rejection-proof.txt`: verbatim standalone `mypy --strict -c` commands and Python snippets importing `kanban.security.lemmas.witness` (`negative exit 1 [arg-type]`, `positive exit 0`).
- `unit-test-results.txt`: verbatim `uv run pytest ...` commands and unedited outputs across all 4 suites (exit 0):
  - Part 1A (ALL `kanban/tests/security/lemmas/`, strict `-W error`, zero ignores): `36 passed in 6.97s`.
  - Part 1A-SEC (`kanban/tests/ci/test_secret_scan_gate.py -q`, strict `-W error`): `13 passed in 0.86s`.
  - Part 1B (`database/tests/` + lemma tests, `-W error -W "ignore:A test tried to use socket.socket.:UserWarning:pytest_socket"` strictly for pre-existing `database/tests/test_pg_harness.py:84`): `654 passed in 152.40s`.
  - Part 2 (`test_ephemeral_mcp_tokens.py`, `test_mcp_keys.py`, `test_mcp_scopable_keys.py`, `mcp/tests/`, strict `-W error`, zero ignores): `603 passed in 89.66s`.
  - Coverage: `attenuation.py` **100%** (152 stmts, 0 miss, 72 branches, 0 partial), `witness.py` **100%** (261 stmts, 0 miss, 68 branches, 0 partial), `guards.py` **99%** (100 stmts, 0 miss, 38 branches, 1 partial at `136->138`), total **99%** (513 stmts, 0 miss, 178 branches, 1 partial).
- `git-diff.patch`: regenerated against `a0d08ca869b1492552c0f8e4f0d136aae1d61fd3` excluding `docs/qa/KAN-856` and standalone `CreateProjectModal.tsx` (0 raw `KANBAN_INTERNAL_KEY` pattern matches).
- `api-specialist-review.md`: Round 2 + Round 3 + Round 4 + Round 5 Delta `backend-architect` verbatim reports (`APPROVED`).
- `ui-specialist-review.md`: Round 2 + Round 3 + Round 4 + Round 5 Delta `ux-architect` verbatim reports (`APPROVED`).
- `changed-files-manifest.txt`: `sha256sum` manifest over the 16 changed/added files and the 7 other proof files in `docs/qa/KAN-856/`.

## Known Scope Notes / Non-Blocking Residuals

- `mcp_ephemeral_tokens` does not carry a `parent_key_id` column in `KAN-856` (0 Alembic migrations). Parent `McpApiKey` liveness is enforced at mint time via `parent_step` (`401 DELEGATION_CHAIN_REVOKED`) and via `parent_active` on `verify_ephemeral_delegation_chain`.
- Introspection failure reason remains `TOKEN_EXPIRED_OR_REVOKED` for backward compatibility with existing MCP middleware and test assertions.
- Single remaining partial branch `guards.py:136->138` fails closed with `404` on non-dict JSON root payloads (`attenuation.py` and `witness.py` are both 100%).
- `LemmaWitness[L]` is intentionally process-local (`MAX_WITNESS_TTL_NS = 5s`); cross-process proof receipts belong to `KAN-857`.
- Static frontend `ERROR_HELP_CATALOG` entries belong to `KAN-859`.
