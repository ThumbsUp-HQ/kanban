# Forensic Verification Map: KAN-857 ([KB-LEMMA-SEC-04])

- **Ticket:** `KAN-857` (`[KB-LEMMA-SEC-04] Implement Scrubbed Hash-Chained LemmaProofReceipt Ledger, Admin Lemma REST API, AccessManifest Receipt & kanban-ctl lemmas verify`)
- **Base Commit:** `c4992f408cb29014e4218330858cb6ddf2655b3f` (`KAN-856`)
- **Scope:** 25 changed/added files (19 modified including auto-generated `kanban/web/openapi.json` and `kanban/web/src/api/schema.gen.ts`, 6 added) + 9 artifacts in `docs/qa/KAN-857/`. **0 Alembic migrations.**
- **Visual Browser Screenshots:** `N/A - Non-UI REST/CLI Backend Ticket` (`0` `.tsx`/`.css` files modified; `kanban/web/openapi.json` and `kanban/web/src/api/schema.gen.ts` are auto-generated schema artifacts required by CI `pnpm --dir kanban/web check:api`. Frontend Studio and annotated desktop/tablet/mobile Playwright screenshots are scoped to `KAN-859` `[KB-LEMMA-SEC-06]`).

## Requirement-to-File Forensic Map

1. **CRYP-01 HKDF Domain Label (`lemma-receipt/v1`):**
   - `kanban/storage_contracts.py`: exports `LEMMA_RECEIPT_HKDF_PURPOSE = "lemma-receipt/v1"` and `LEMMA_RECEIPT_HKDF_INFO = b"kanban/lemma-receipt/v1"`, appended to `MASTER_KEK_HKDF_PURPOSES` (`7` total).
   - `kanban/tests/contracts/test_storage_and_url_contracts.py`: updated `len(MASTER_KEK_HKDF_PURPOSES) == 7` and added `"kek_lemma_receipt"` KAT vector (`16a25a04ad8cc8951732b2fb1b4ae3720ac3370969f997eaebbd823292935f53`).

2. **Scrubbed, Size-Bounded `LemmaProofReceipt` (`<= 4,096` bytes, zero DB/MCP AST imports):**
   - `kanban/security/lemmas/receipts.py`: zero `database`/`mcp`/`sqlalchemy`/`kanban.services` imports (verified by `test_zero_database_and_zero_mcp_imports_in_lemmas_package` and `lint-imports` `2 kept, 0 broken`). Enforces deep lone-surrogate scan BEFORE scrubbing (`INVALID_UTF8_SURROGATE`), sensitive dict-key pre-redaction (`cookie`, `__host-kb_session`, `authorization`, etc.), `scrub_transcript_payload`, post-scrub residual secret scan (`RECEIPT_SECRET_FORBIDDEN`), strict `^[0-9a-f]{12}$` `credential_fingerprint_12`, deterministic offline `receipt_sha256` (`b"kanban/lemma-receipt/v1\x00"` prefix), optional `CRYP-01` workspace-bound `receipt_hmac_sha256`, and `<= 4,096` UTF-8 byte cap (`RECEIPT_TOO_LARGE`). Exports `LemmaProofReceiptOut` and `@lru_cache` `get_cached_catalog_digest_meta()`.
   - `kanban/security/lemmas/__init__.py`: re-exports `receipts.py` public symbols.

3. **Hash-Chained `activity_records` Integration (zero new tables):**
   - `kanban/services/activity.py`: adds `LEMMA_VERIFICATION_EXECUTED`, `LEMMA_POLICY_DENIED`, and `LEMMA_WITNESS_VIOLATION` (`ActivityCategory.SYSTEM`, unencrypted system rows) plus lazy re-export wrapper `record_lemma_receipt`.
   - `kanban/services/lemma_receipts.py`: implements `record_lemma_receipt` (with `objects` existence guard so non-`objects` targets never raise `ActivityObjectNotFound`) and `list_workspace_lemma_receipts` using actual `ActivityRecord` columns (`recorded_at`, `actor_id`, `encryption_ver`), `FORCE RLS`, integrity re-verification, and cross-workspace `actor_display_name` redaction for non-`SERVER_ADMIN` callers.

4. **AAL2 Admin Security Lemma REST API & Diagnostics Subsystem:**
   - `kanban/api/v1/admin/lemmas.py` (mounted in `kanban/api/v1/__init__.py`): router-level `Depends(require_admin_aal2)` plus explicit `require_workspace_or_server_admin_aal2` on `GET` routes and `require_server_admin_aal2` on `POST /verify` (blocking `PROJECT_ADMIN` with `403` and `WORKSPACE_ADMIN` on `POST /verify` with `403`). Enforces `Cache-Control: no-store`, `timing_floor(floor_ms=25.0)`, `asyncio.Semaphore(2)` (`429 PROBE_CONCURRENCY_LIMIT`), catalog-only `verify_rls_catalog_equivalence(session, run_equivalence_probes=False)` under runtime `kanban_app`, subset `lemma_ids` dependency closure (`422 UNKNOWN_SECURITY_LEMMA`), verdict filter validation (`422 INVALID_PROOF_RECEIPT`), and `WORKSPACE_ADMIN` redaction of RLS violation details, `counterexample`, and `drt.mismatch`.
   - `kanban/api/v1/admin/diagnostics.py`: adds `lemma_security: SubsystemHealthItem` on `AdminDiagnosticsResponse` and `subsystems["lemma_security"]` with strictly flat scalar primitive `details` (`all_proven`, `proven_lemmas`, `canaries_killed`, `rls_equivalence`, `spec_tree_sha256`).
   - `kanban/api/problems.py`: registers `UNKNOWN_SECURITY_LEMMA` and `INVALID_PROOF_RECEIPT` pointing to verified wiki `#header-anchor` URLs.

5. **`AccessManifest.proof_receipt` (Deterministic Content-Addressed Embedded Receipts + Correlated Dedicated `/access` Endpoints):**
   - `kanban/security/access_manifest.py`: adds optional `proof_receipt: LemmaProofReceiptOut | None = None` populated via deterministic zero-SQL/zero-solve `_build_manifest_proof_receipt()` (`receipt_id` derived via UUIDv5 over `_MANIFEST_RECEIPT_UUID_NAMESPACE` + canonical receipt tuple, `duration_us=0`, `request_id=request_id` without implicit ContextVar fallback so embedded manifests stay byte-for-byte deterministic across batch/single serializers and repeated HTTP GETs). Wired in `assemble_access_manifest_for_object`, `_build_draft_attachment_access_manifest`, and recomputed inside `build_attachment_access_manifest`'s `model_copy(update={...})`. Omits `fencing_token`, `credential_fingerprint_12`, `receipt_hmac_sha256`, `receipt_key_id`, `principal_id`, and `agent_principal_id`.
   - `kanban/api/v1/objects_access.py`: preserves the existing 3-argument signature `get_object_access_manifest(object_id, caller, session)` and passes explicit `request_id=get_request_id()` from `kanban.api.request_id` on `GET /{object_id}/access`, `POST /{object_id}/access/agent-kill-switch`, `POST /{object_id}/access/entries`, and `DELETE /{object_id}/access/entries`.
   - `kanban/api/v1/attachments.py`: passes explicit `request_id=get_request_id()` on `GET /attachments/{attachment_id}/access`.

6. **Operator CLI, `verify-install`, Docs & OpenAPI Parity:**
   - `kanban/cli/lemmas.py` (wired in `kanban/cli/ctl.py`): implements `kanban-ctl lemmas verify` with repeatable/comma `--lemma`, `--drt-samples`, `--permutations`, role-aware `--include-rls` (auto-enabling probes on `kanban_migrator`/superuser, catalog-only on runtime roles, `--require-equivalence-probes` exit `2`), symlink-safe atomic `O_NOFOLLOW | O_EXCL` `0o600` writes for `--emit-smt2` and `--json-out`, `SECRET_IN_ARGV_FORBIDDEN` exit `2`, and exit codes `0`/`2`/`1`.
   - `kanban/ops/verify_install.py`: adds 6th check `LEMMA-DAG-PROVEN` verifying canonical `LemmaDAG` proofs (`permutations=4`, `verify_canaries=True`) and 64 DRT samples per oracle (`DEFAULT_DRT_SEED`).
   - `kanban/AGENTS.md` and `database/AGENTS.md`: updated contracts, budgets, and failure modes.
   - `README.md:351` and `kanban/tests/test_feature_comparison_parity.py:414-423`: synchronized OpenAPI metrics (`329->332` paths, `436->439` operations, `461->469` schemas).
   - `kanban/web/openapi.json` and `kanban/web/src/api/schema.gen.ts`: regenerated to keep CI `pnpm --dir kanban/web check:api` green.

## Proof Artifacts & Notes for Auditors

- **`docs/qa/KAN-857/unit-test-results.txt` (`TEST_EXIT=0`, `PARITY_EXIT=0`):**
  - Coverage command note: passing dotted `--cov=kanban.api.v1.admin.lemmas` triggers `coverage.py` `find_spec` pre-import of `kanban.api.v1` before pytest initializes `conftest.py`, hitting a Python 3.12.7 / `numpy 2.5.4` `ImportError: cannot load module more than once per process`. Using `--cov=kanban --cov-branch --cov-report=` (matching `.forgejo/workflows/ci.yml:108`) followed by `uv run coverage report --include=... --show-missing` measures exact branch coverage cleanly under `-W error`:
    - `kanban/api/v1/admin/lemmas.py`: 95% (307 stmts, 8 miss, 52 branches, 7 partial)
    - `kanban/cli/lemmas.py`: 97% (243 stmts, 3 miss, 74 branches, 5 partial)
    - `kanban/security/lemmas/receipts.py`: 98% (247 stmts, 4 miss, 68 branches, 3 partial)
    - `kanban/services/lemma_receipts.py`: 100% (83 stmts, 0 miss, 26 branches, 0 partial)
    - Combined: 97% (880 stmts, 15 miss, 220 branches, 15 partial)
  - Regression suites: 31 + 188 + 13 = 232 tests passed with `-W error` and 0 warnings (including `kanban/tests/api/test_issues.py` batch/single/multi-GET parity and `kanban/tests/attachments/test_attachments_api.py`; `kanban/tests/ci/test_secret_scan_gate.py` run with `-q`). Prior full web Vitest (`task-4986`, before `diagnostics.py:353` docstring-only OpenAPI regeneration): 343/343 files (5,237 tests) passed.
- **`docs/qa/KAN-857/ctl-verify-output.txt`:** `kanban-ctl lemmas verify --json-out -` exited `0` (32/32 `PROVEN`, 23/23 canaries killed, 2,048 DRT samples, 0 mismatches, `110.481ms`). `kanban-ctl verify-install --json-out -` ran on the non-container dev workstation (UID 1000, no keyring/DSN), so `PROC-UID-65532`, `KEYRING-0600`, and `PG-FORCE-RLS` reflect host state while `BUNDLE-SRI-STOR` (225 assets) and `LEMMA-DAG-PROVEN` (32/32, 512 DRT samples, 0 mismatches) both report `PASS`.
- **`docs/qa/KAN-857/contract-sample.json`:** 8 live ASGI transcripts captured against a temporary template-cloned PostgreSQL database (dropped in `finally:`), with cookies/auth/CSRF headers redacted.
- **`docs/qa/KAN-857/build-check.txt`:** full exit-`0` output across 10 static, security, docs taxonomy, secret history, web typecheck, web lint, and Vite build checks.
- **`docs/qa/KAN-857/git-diff.patch`:** full diff across all 25 `KAN-857` files vs `c4992f408cb29014e4218330858cb6ddf2655b3f`.
- **`docs/qa/KAN-857/api-specialist-review.md`** and **`docs/qa/KAN-857/ui-specialist-review.md`:** verbatim Round 3 `APPROVED` specialist delta confirmations (with Round 2 + Round 1 appendices) from `backend-architect` and `ux-architect`.
- **`docs/qa/KAN-857/changed-files-manifest.txt`:** `sha256sum` manifest verified with `sha256sum -c --quiet`.
