# KAN-856 Verification Packet (Factual Summary)

- **Ticket:** `KAN-856` (`[KB-LEMMA-SEC-03] Implement GDP LemmaWitness[L] Capabilities, rls_tx_epoch TOCTOU Binding, FastAPI Guards & AMEP I1..I6 Attenuation`)
- **Base Commit:** `a0d08ca869b1492552c0f8e4f0d136aae1d61fd3`
- **Database Migrations Required:** None (0 Alembic migrations added or modified).
- **UI Screenshots:** `N/A - Non-UI Security Runtime Ticket` (0 `.tsx`, `.css`, or frontend files modified; only RFC 9457 entries added to `kanban/api/problems.py`, cross-checked against `kanban/web/src/components/help/errorHelpCatalog.ts` and `scripts.check_docs_taxonomy`).

## Changed and Added Files (14 files, +3,293 / -1 lines)

1. `database/rls/__init__.py` (+2): re-exports `next_rls_tx_epoch`.
2. `database/rls/context.py` (+12): adds monotonic `next_rls_tx_epoch()` and stamps `rls_tx_epoch` in `bind_rls_context_sync` (`conn.info`) and `bind_rls_context` (`session.info`).
3. `database/session.py` (+73): adds `_after_nested_begin`, `_after_soft_rollback` (with `_ENDED_SP_SNAP_PAIR_LEN = 2` and single-slot `_rls_ended_sp_snap` matching SQLAlchemy 2.x event order `after_transaction_end` before `after_soft_rollback`), `_rebind_on_begin` reusing `conn.info["rls_tx_epoch"]`, and cleanup symmetry in `_after_transaction_end` and `finally:`.
4. `database/AGENTS.md` (+1/-1): updates `database.session` outbound contract summary.
5. `kanban/AGENTS.md` (+2): documents `witness.py`, `attenuation.py`, `guards.py`, RFC 9457 codes, and `<50us` `assert_bound` runtime budget.
6. `kanban/api/problems.py` (+14): adds `DELEGATION_ATTENUATION_VIOLATION` (403) and `DELEGATION_CHAIN_REVOKED` (401) to `PROBLEM_HELP_CATALOG` with verified wiki `#header-anchor` doc paths.
7. `kanban/security/lemmas/__init__.py` (+64): exports public symbols from `witness.py` and `attenuation.py`; omits `guards.py` to preserve `mcp -/-> database`.
8. `kanban/security/lemmas/witness.py` (+585, new): zero runtime `database`/`sqlalchemy` imports; PEP 695 `LemmaWitness[L: ProofTag]` with distinct `Literal[...]` tag discriminators, `_MINT_CAPABILITY` `InitVar`, `_normalize_uuid()` canonicalization prior to BLAKE2b sealing, blocked subclass/copy/deepcopy/replace/pickle/getstate, fail-closed unknown `lemma_id` lookup in `_mint_witness`, `assert_bound`, and non-widening `combine_witnesses` (unions only on matching non-`None` `object_id`, intersects whenever either witness has `object_id=None`).
9. `kanban/security/lemmas/attenuation.py` (+372, new): zero runtime `database`/`sqlalchemy` imports; `DelegationStep` with `^[0-9a-f]{12}$` `token_fingerprint_12` validation without echoing rejected secrets, `AMEP_I1..AMEP_I6` checks in `verify_attenuation_chain`, and `parent.surface or child.surface` tool-alias normalization.
10. `kanban/security/lemmas/guards.py` (+323, new): FastAPI dependencies (`require_admin_aal2_witness`, `require_admin_aal2_tx_witness` declaring `Depends(require_admin_aal2)`, `@overload` `require_capability_witness` with `timing_floor(floor_ms=25.0)` and S3.4 `404`-before-`403`), `_resolve_admin_witness_workspace_id` honoring `X-KB-Scope-Workspace` / `request.state.scoped_workspace_id`, and coherent `_resolve_witness_request_id` sharing `request.state.witness_request_id`.
11. `kanban/security/ephemeral_mcp_tokens.py` (+206): adds `_expiry_to_mono_ns`, `verify_ephemeral_delegation_chain`, `_enforce_ephemeral_attenuation_or_raise`, optional `parent_step` on `mint_ephemeral_token`, and AMEP verification on both non-consuming and consuming introspection paths while preserving legacy reason codes.
12. `kanban/security/mcp_keys.py` (+143): adds `_verify_introspection_attenuation` wired into workload JWT, OAuth 2.1 JWT, and MCP API key introspection paths without clamping legacy `McpApiKey.capability_mask`.
13. `kanban/tests/security/lemmas/test_witness_and_guards.py` (+968, new): tests mint/binding, forgery vectors, ambient+ambient and ambient+object `combine_witnesses`, unknown `lemma_id`, `<50us` median `assert_bound` latency, `rls_tx_epoch` savepoint/rollback/rebind lifecycle, combined FastAPI routes without `RequestIdMiddleware`, `X-KB-Scope-Workspace` scoping, S3.4 404/403 anti-enumeration, and `assert_admin_routes_protected(app) == []`.
14. `kanban/tests/security/lemmas/test_amep_attenuation.py` (+528, new): tests 4-hop chain, fingerprint hygiene, `surface=None` alias normalization, `AMEP_I1..AMEP_I6` negative cases, and live DB `ephemeral_mcp_tokens` / `mcp_keys` wiring.

## Specialist Review History

- **Round 1 `backend-architect`:** `CHANGES_REQUESTED` (flagged ambient `combine_witnesses` mask union widening and `require_admin_aal2_witness` workspace/`request_id` split-brain, plus 4 non-blocking items).
- **Remediation:** Fixed both blocking items, all 4 non-blocking items, and a UUID-subclass mismatch (`asyncpg.pgproto.pgproto.UUID` vs stdlib `uuid.UUID`) uncovered by the new cross-workspace FastAPI test.
- **Round 2 `backend-architect`:** `APPROVED` (verbatim in `docs/qa/KAN-856/api-specialist-review.md`).
- **Round 2 `ux-architect`:** `APPROVED` (verbatim in `docs/qa/KAN-856/ui-specialist-review.md`).

## Verification Artifacts in `docs/qa/KAN-856/`

- `build-check.txt`: exit 0 across `ruff check .`, `ruff format --check .` (4,587 files), `mypy` (1,875 source files), `lint-imports` (2 kept, 0 broken), `python -m scripts.check_no_dashes --all`, and `python -m scripts.check_docs_taxonomy` (0 violations).
- `mypy-phantom-rejection-proof.txt`: standalone `mypy --config-file /dev/null --strict --ignore-missing-imports --python-version 3.12 -c ...` negative exit 1 (`[arg-type]` on `ViewProven -> EditProven` and swapped `Conj`) and positive exit 0.
- `unit-test-results.txt`: exit 0 across all 3 parts:
  - Part 1A (strict `-W error`, zero ignores): `10 passed in 1.90s`; coverage `attenuation.py` 100% (148 stmts, 0 miss, 70 branches, 0 partial), `guards.py` 99% (101 stmts, 0 miss, 38 branches, 1 partial at `135->137`), `witness.py` 100% (257 stmts, 0 miss, 66 branches, 0 partial), total 99% (506 stmts, 0 miss, 174 branches, 1 partial).
  - Part 1B (`database/tests/` + lemma tests, `-W error -W "ignore:A test tried to use socket.socket.:UserWarning:pytest_socket"` strictly for pre-existing `database/tests/test_pg_harness.py:84` where `pytest_socket` raises `UserWarning` inside `SocketBlockedError.__init__`): `654 passed in 151.97s`, same 99% branch coverage.
  - Part 2 (`test_ephemeral_mcp_tokens.py`, `test_mcp_keys.py`, `test_mcp_scopable_keys.py`, `mcp/tests/`, strict `-W error`, zero ignores): `603 passed in 90.71s`.
- `git-diff.patch`: 3,645 lines against `a0d08ca869b1492552c0f8e4f0d136aae1d61fd3` excluding `docs/qa/KAN-856`.
- `api-specialist-review.md`: Round 2 `backend-architect` verbatim report (`APPROVED`).
- `ui-specialist-review.md`: Round 2 `ux-architect` verbatim report (`APPROVED`).
- `changed-files-manifest.txt`: `sha256sum` manifest over the 14 changed/added files and the 7 other proof files in `docs/qa/KAN-856/`.

## Known Scope Notes / Non-Blocking Residuals

- `kanban/security/lemmas/guards.py:135->137` is the single uncovered branch (non-dict JSON root payload when `body_attr` is set; leaves `raw_val = None` and fails closed with `404`).
- `LemmaWitness[L]` is intentionally process-local (`_PROCESS_WITNESS_KEY`, `time.monotonic_ns()`, `next_rls_tx_epoch()`, `MAX_WITNESS_TTL_NS = 5s`). Cross-process audit receipts belong to `KAN-857`.
- Static frontend `ERROR_HELP_CATALOG` fallback entries belong to `KAN-859`.
- Endpoints accepting canonical human-readable keys (not UUIDs) should resolve keys via `EntityResolver` before invoking witness guards (`KAN-857`).
- Forgejo CI runs upon push of the `KAN-856` commit containing this packet.
