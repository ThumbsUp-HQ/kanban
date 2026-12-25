# KAN-857 (`[KB-LEMMA-SEC-04]`) Backend, Security & API Specialist Gate Audit (Round 6 Delta)

## Round 6 Delta Verification (`e4818c4dc25e31bd7361e1302c71a736428aacc5`)

Inspected all 6 modified source and test files alongside the regenerated verification logs in `docs/qa/KAN-857/` directly on disk against all Clean-Room `reality-checker` R3 (`cbbc69c3`) findings:

1. **Environment-Variable vs `--db-url` `argv` Secret Hygiene (`kanban/cli/lemmas.py:256,270-272,439`, `kanban/tests/cli/test_ctl_lemmas.py:565-621`):**
   - `run_lemmas_verify` defaults `check_db_url_password: bool = True` so direct programmatic callers remain fail-closed on inline DSN passwords, while `_cmd_lemmas_verify` passes `check_db_url_password=bool(getattr(args, "db_url", None))`.
   - Password-bearing environment DSNs (`KANBAN_MIGRATOR_DATABASE_URL`, `DATABASE_URL`, `KB_DATABASE_URL`), which never appear in OS process `argv` listings, now execute `--include-rls` cleanly, while `--db-url` `argv` passwords continue to exit `2` (`SECRET_IN_ARGV_FORBIDDEN`). Verified end-to-end via `ctl_main` (`test_ctl_lemmas.py:565-621`).

2. **Independent Embedded Principal Workspace Redaction & Write-Time `master_kek` Enforcement (`kanban/services/lemma_receipts.py:108,116-127,166-195,222-246,282-291`, `kanban/tests/api/admin/test_admin_lemmas.py:1316-1347`):**
   - `record_lemma_receipt` accepts `master_kek: bytes | None = None`, enforces `allow_nan=False`, and passes `master_kek=master_kek` into `verify_lemma_proof_receipt` so keyed servers reject unsigned receipts at write time (`INVALID_PROOF_RECEIPT`).
   - `list_workspace_lemma_receipts` adds two `FORCE RLS`-scoped `LEFT JOIN principals` clauses (`pp`, `pa`) guarded by `a.encryption_ver = 0` and canonical UUID regex matching prior to `::uuid` casts (preventing SQL cast errors on malformed or null JSON values). `_redact_row_actor_fields` independently scrubs `payload_dict["principal_id"]` when `payload_pid_ws != workspace_id` and `payload_dict["agent_principal_id"]` when `payload_aid_ws != workspace_id` for `WORKSPACE_ADMIN` callers even when the outer `actor_id` belongs to the active workspace (`test_admin_lemmas.py:1318-1347`).

3. **Full `outbound_secret_scrubber` Parity, `allow_nan=False` & Closed 23-Key Envelope Schema (`kanban/security/lemmas/receipts.py:98,273-275,304-306,496-508,565-691`, `kanban/tests/api/admin/test_admin_lemmas.py:509-536`):**
   - `_assert_no_residual_secrets` invokes `outbound_secret_scrubber(serialized_json).redacted` alongside `_RESIDUAL_SECRET_PATTERNS` (including `basic_auth`), rejecting residual `Bearer`, `Basic`, GitHub (`ghp_`/`github_pat_`), GitLab (`glpat-`), AWS (`AKIA`/`ASIA`), `sk-*`, Slack, Google, and connection-URI password patterns while maintaining sub-millisecond warm 200-iteration p95 latency (`without_kek p95=0.7924ms`, `with_kek p95=0.6732ms` in `docs/qa/KAN-857/unit-test-results.txt:151-152`).
   - `allow_nan=False` is enforced across all `json.dumps` calls (`_canonical_body_bytes`, `build_lemma_proof_receipt`, `verify_lemma_proof_receipt`), rejecting non-RFC-8259 `NaN`/`Infinity` values (`test_admin_lemmas.py:523-524`).
   - `_has_valid_receipt_envelope` enforces exact key subset membership in the 23-field `_ALLOWED_RECEIPT_KEYS` (matching `LemmaProofReceiptOut` `extra="forbid"`), mandatory `_REQUIRED_RECEIPT_KEYS`, and `str | None` / `bool | None` typing across `_OPTIONAL_STR_KEYS` and `_OPTIONAL_BOOL_KEYS` (`test_admin_lemmas.py:510-522`).

4. **Admin Endpoint Offloading, Non-Truncating `discharged_lemmas` & OBO Depth (`kanban/api/v1/admin/lemmas.py:655-705`):**
   - Offloaded `export_catalog_smt2` and `export_lemma_smt2` to `asyncio.to_thread`, removed the `discharged[:48]` slice so receipt sizing remains governed strictly by the fail-closed `4096`-byte cap, set `delegation_depth = 1 if caller.agent_principal_id is not None else 0`, and passed `master_kek=master_kek` into `record_lemma_receipt`.

5. **Static, Coverage & Contract Verification (`docs/qa/KAN-857/build-check.txt:1-86`, `docs/qa/KAN-857/unit-test-results.txt:1-153`):**
   - `STATIC_EXIT=0` across all 11 static, secret-history, OpenAPI (`check:api`), TypeScript, lint, and Vite bundle gates.
   - `TEST_EXIT=0` across 234 tests (`33 + 188 + 13`) under `-W error`, achieving `99%` combined coverage (`254/260 = 97.69%` pure branch coverage) across the 4 core KAN-857 modules (`admin/lemmas.py` `99%`, `cli/lemmas.py` `99%`, `receipts.py` `98%`, `lemma_receipts.py` `99%`) and `95%` combined coverage across all 15 touched production files.

---

## Residual Observations (Non-Blocking)

1. **Convenience Re-Export Signature (`kanban/services/activity.py:661-686`):**
   - The lazy convenience wrapper `kanban.services.activity.record_lemma_receipt` forwards the 5 base parameters without exposing the optional `master_kek` keyword added on `kanban.services.lemma_receipts.record_lemma_receipt` (all keyed production paths import `kanban.services.lemma_receipts.record_lemma_receipt` directly).
2. **Server-Side Verification Preceding Cross-Workspace Redaction (`kanban/services/lemma_receipts.py:276-291`):**
   - As noted in Round 5, `integrity_verified` is evaluated against the stored cryptographic digest and `CRYP-01` HMAC prior to scrubbing cross-workspace `principal_id` / `agent_principal_id` fields for `WORKSPACE_ADMIN` callers.

---

## Verdict

`VERDICT: APPROVED`

---

# KAN-857 (`[KB-LEMMA-SEC-04]`) Backend, Security & API Specialist Gate Audit (Round 5 Delta)

## Round 5 Delta Verification (`1894a412c7e160307fc2fbebe4d90d3991ccfeaa`)

Inspected all 7 modified source and test files alongside the regenerated verification logs in `docs/qa/KAN-857/` directly on disk against all 12 Clean-Room `reality-checker` R2 (`cfacad40`) findings:

1. **Write-Side Workspace Binding & Read-Side Inner+Outer Cross-Workspace Actor Redaction (`kanban/services/lemma_receipts.py:134-136,220-243`):**
   - `record_lemma_receipt` now rejects `receipt.workspace_id != str(resolved_ws_id)` with `ReceiptValidationError("INVALID_PROOF_RECEIPT", ...)` prior to ledger insertion (`test_admin_lemmas.py:1225-1228`).
   - `list_workspace_lemma_receipts` runs `verify_lemma_proof_receipt(payload_dict, master_kek=master_kek, expected_workspace_id=row["workspace_id"])` first, and then for non-`SERVER_ADMIN` callers when `cross_ws_actor` or `embedded_actor_only` holds, scrubs both the outer metadata (`actor_display_name = "Restricted Principal"`, `actor_principal_id = None`) and the embedded JSON receipt fields (`payload_dict["principal_id"] = None`, `payload_dict["agent_principal_id"] = None`). Verified across both real DB cross-workspace rows and RLS-hidden (`actor_ws is None`) rows (`test_admin_lemmas.py:1230-1288`).

2. **SAVEPOINT Isolation Around Diagnostics RLS Prover (`kanban/api/v1/admin/diagnostics.py:1435-1446`):**
   - Wrapped `await verify_rls_catalog_equivalence(session, run_equivalence_probes=False)` inside `async with _maybe_savepoint(session):` so PostgreSQL statement errors roll back cleanly to the diagnostic savepoint without poisoning the outer `RLSSessionFactory` exit commit. Verified with a real PostgreSQL division-by-zero (`SELECT 1 / 0`) fault injection returning HTTP `200` with `status == "degraded"` and `rls_equivalence == "UNKNOWN"` (`test_admin_lemmas.py:952-964`).

3. **Event-Loop-Scoped Concurrency Semaphore & Granular RLS Receipt Verdicts (`kanban/api/v1/admin/lemmas.py:215-229,530-579,662-671`):**
   - `_get_verify_semaphore` now keys `asyncio.Semaphore(2)` per `(app_state, asyncio.get_running_loop())` on `app_state._lemma_verify_semaphores` (matching `diagnostics.py:435-448`).
   - `_summarize_closure_verdict` distinguishes `rls_verdict_value == "LEAK"` (`"COUNTEREXAMPLE"`) from non-leak unverified states such as `"POSSIBLE"` or `"UNKNOWN"` (`"UNVERIFIED"`), verified at `test_admin_lemmas.py:1121-1136`.

4. **`receipt_key_id` HMAC Binding, Mandatory Envelope Schema & `<0.5ms` p95 Scrub Latency (`kanban/security/lemmas/receipts.py:306-328,422-499,531-623`):**
   - `_compute_receipt_hmac` now domain-separates and binds `receipt_key_id` (`RECEIPT_HMAC_DOMAIN + ws_bytes + b"\x00" + kid_bytes + b"\x00" + bytes.fromhex(receipt_sha256)`), scrubbing `effective_kid` prior to MAC computation and rejecting non-`str` `receipt_key_id` values in `_verify_receipt_hmac` (`test_admin_lemmas.py:461-480`).
   - `build_lemma_proof_receipt` validates `spec_tree_sha256` against `_HEX64_RE` (`INVALID_RECEIPT_FIELD`), and `_has_valid_receipt_envelope` enforces `_REQUIRED_RECEIPT_KEYS` presence plus non-empty `str` and `Sequence[str]` field types (`test_admin_lemmas.py:452-460,481-494`).
   - Eliminating the duplicate pre-scrub surrogate pass and duplicate pre-hash JSON scan yields warm 200-iteration p95 latencies of `0.4392ms` (unkeyed) and `0.4866ms` (keyed), satisfying the `<= 1.0ms (p95)` budget in `kanban/AGENTS.md:63` (`docs/qa/KAN-857/unit-test-results.txt:96-98`, `test_admin_lemmas.py:270-299`).

5. **Descriptor Ownership Safety & Operator Human Summary Clarity (`kanban/cli/lemmas.py:88-105,229-238`):**
   - `_atomic_write_text_secure` sets `fd_owned = False` strictly after `fh = os.fdopen(fd, "w", encoding="utf-8")` succeeds, preventing descriptor leaks if `os.fchmod` or `os.fdopen` raises (`test_ctl_lemmas.py:466-478`).
   - `_format_human_summary` explicitly reports `[missing_required_probes=True (privileged role required for --require-equivalence-probes)]` when catalog-only execution fails `--require-equivalence-probes` (`test_ctl_lemmas.py:480-506`).

6. **End-to-End `/access` `X-Request-ID` Correlation, Static Gates & Branch Coverage (`docs/qa/KAN-857/build-check.txt:1-86`, `docs/qa/KAN-857/unit-test-results.txt:1-99`, `docs/qa/KAN-857/ctl-verify-output.txt:1270-1286`):**
   - `test_admin_lemmas.py:1451-1528` verifies `proof_receipt.request_id == response.headers["x-request-id"]` and `verify_lemma_proof_receipt(pr) is True` across all 5 dedicated access endpoints (`GET /objects/{id}/access`, `POST /objects/{id}/access/entries`, `DELETE /objects/{id}/access/entries`, `POST /objects/{id}/access/agent-kill-switch`, and `GET /attachments/{id}/access`).
   - `STATIC_EXIT=0` across all 10 static, secret-history, OpenAPI (`check:api`), TypeScript, lint, and Vite checks; `TEST_EXIT=0` across 233 tests (`32 + 188 + 13`) under `-W error`, achieving `99%` combined coverage (`244/250 = 97.60%` pure branch coverage) across the 4 core KAN-857 modules and `95%` combined coverage across all 15 touched production modules.

---

## Residual Observations (Accepted By Design)

1. **Redacted Cross-Workspace Receipt Client Re-Hashing (`kanban/services/lemma_receipts.py:223-243`):**
   - For `WORKSPACE_ADMIN` callers viewing a receipt authored by a cross-workspace principal, `integrity_verified` is cryptographically verified server-side *before* `receipt["principal_id"]` and `receipt["agent_principal_id"]` are scrubbed to `None`. Consequently, offline client re-hashing of the redacted JSON payload is intentionally inapplicable for cross-workspace rows (while `SERVER_ADMIN` callers receive the unredacted payload matching `receipt_sha256`).
2. **Worker-Local Proof Cache & Subset Sub-DAG Merkle Root (`kanban/api/v1/admin/lemmas.py:69-70,599,680`):**
   - `_cached_snapshot` and `_lemma_verify_semaphores` remain scoped per ASGI worker process, and subset verification commits `spec_tree_sha256` to `eval_dag.catalog_merkle_root` for the evaluated dependency closure.

---

## Verdict

`VERDICT: APPROVED`

---

# KAN-857 (`[KB-LEMMA-SEC-04]`) Backend, Security & API Specialist Gate Audit (Round 4 Delta)

## Round 4 Delta Verification (`95bd3fb338b98fe3cd9aed78c94278aaa3b93bbd`)

Inspected all 6 modified source and test files alongside the regenerated proof artifacts in `docs/qa/KAN-857/` directly on disk against the 6 Clean-Room `reality-checker` (`949c4208`) findings:

1. **Diagnostics `lemma_security` Live RLS Prover, DRT Health & Thread Offload (`kanban/api/v1/admin/diagnostics.py:1426-1478`):**
   - `get_cached_lemma_proof_snapshot` is now offloaded via `await asyncio.to_thread(...)` (protected by `_cache_lock` in `admin/lemmas.py:70,243`), preventing cold-cache ROBDD + DRT CPU work from blocking the asyncio event loop.
   - Invokes `await verify_rls_catalog_equivalence(session, run_equivalence_probes=False)` directly instead of inferring `"PROVEN"` from `force_rls_verified`, failing closed to `rls_verdict = "UNKNOWN"` and `rls_all_proven = False` on exception (`diagnostics.py:1435-1443`).
   - Incorporates `drt_report.all_passed` and `rls_all_proven` into `all_proven` and `sub8_status` (`"unhealthy"` on counterexample, vacuous assumptions, DRT failure, or RLS `"LEAK"`; `"degraded"` on stale/complexity failure or RLS `"POSSIBLE"`/`"UNKNOWN"`), while keeping `details` strictly flat scalars (`all_proven`, `proven_lemmas`, `canaries_killed`, `drt_passed`, `drt_mismatches`, `rls_equivalence`, `spec_tree_sha256`). Verified by negative DRT, `LEAK`, `POSSIBLE`, and exception tests (`test_admin_lemmas.py:816-886`) and live ASGI transcript (`docs/qa/KAN-857/contract-sample.json:3529-3543`).

2. **Unconditional Keyed HMAC Verification Against Stripping Downgrades (`kanban/services/lemma_receipts.py:217-224`):**
   - Removed the conditional `if payload_dict.get("receipt_hmac_sha256") is not None` bypass; `list_workspace_lemma_receipts` now passes `master_kek=master_kek` unconditionally into `verify_lemma_proof_receipt(...)`, so a tampered `activity_records` row with `receipt_hmac_sha256` stripped and `receipt_sha256` recomputed fails closed with `integrity_verified=False` (`test_admin_lemmas.py:1270-1320`).

3. **Async Thread Offloading & Transitive Closure Taint Attribution on Admin Lemma Endpoints (`kanban/api/v1/admin/lemmas.py:508-510,523-591,622-659`):**
   - Offloaded `get_cached_lemma_proof_snapshot`, `eval_dag.prove_all`, and `run_drt_suite` via `asyncio.to_thread`.
   - Extracted `_resolve_eval_dag` (handling `None`, empty `[]`, valid subsets, and `422 UNKNOWN_SECURITY_LEMMA`) and `_summarize_closure_verdict` (`admin/lemmas.py:523-570`), which seeds `tainted_ids` from non-`PROVEN` proof nodes, failed DRT oracles, and `LemmaDomain.POSTGRES_RLS` specs when `rls_failed=True`, propagates taint transitively along `reverse_edges` to exclude affected downstream theorems from `discharged_lemmas`, and preserves exact non-counterexample `ProofVerdict` values (`STALE_DEPENDENCY`, etc.) as well as `failed_lemma="RLS_CATALOG_EQUIVALENCE"`. Verified in `test_admin_lemmas.py:887-1056`.

4. **Accurate `drt_executed` Reporting on Oracle-Free Subsets (`kanban/api/v1/admin/lemmas.py:447`, `kanban/cli/lemmas.py:387`):**
   - Updated `drt_executed` from hardcoded `True` to `len(selected_drt) > 0` across both REST and CLI `kb-lemma-report/v1` summaries (verified at `test_admin_lemmas.py:913-914`, `test_ctl_lemmas.py:99-100`, and `docs/qa/KAN-857/contract-sample.json:3329-3330`).

5. **Race-Free `mkstemp` Descriptor Handling in `_atomic_write_text_secure` (`kanban/cli/lemmas.py:88-105`):**
   - Eliminated the `tmp_path.unlink()` + `os.open()` gap in favor of `os.fchmod(fd, 0o600)` + `os.fdopen(fd, "w", encoding="utf-8")` + `os.fsync(fh.fileno())` + `tmp_path.replace(target)` with `fd_owned` cleanup tracking on pre-`fdopen` exceptions.

6. **Expanded Test & Branch Coverage Evidence (`docs/qa/KAN-857/build-check.txt:1-86`, `docs/qa/KAN-857/unit-test-results.txt:1-73`, `docs/qa/KAN-857/ctl-verify-output.txt:1270-1285`):**
   - `test_admin_lemmas.py:619-624` explicitly asserts `fencing_token`, `receipt_hmac_sha256`, `principal_id`, `agent_principal_id`, `credential_fingerprint_12`, and `receipt_key_id` are all `None` on `AccessManifest.proof_receipt`.
   - `unit-test-results.txt` records 232 passed tests (`31 + 188 + 13`) under `-W error` with `98%` combined coverage (`95.76%` pure branch coverage; `kanban/api/v1/admin/lemmas.py` at `99%` total / `98.48%` pure branch coverage, `lemma_receipts.py` `100%`, `receipts.py` `98%`, `cli/lemmas.py` `97%`).
   - `build-check.txt` confirms `STATIC_EXIT=0` across all 10 static, secret-scan, OpenAPI (`pnpm --dir kanban/web check:api`), TypeScript, lint, and Vite bundle checks, and `ctl-verify-output.txt` matches commit `95bd3fb338b9`.

---

## Residual Observations (Non-Blocking)

1. **`diagnostics.py` RLS Catalog Inspection Transaction Scope (`kanban/api/v1/admin/diagnostics.py:1435-1443`):**
   - `verify_rls_catalog_equivalence(session, run_equivalence_probes=False)` queries `PUBLIC`-readable `pg_catalog` relations directly on `session` without `_maybe_savepoint(session)`. While `pg_catalog` reads cannot hit tenant/isolated-table permission errors on a healthy PostgreSQL 16 session, wrapping in `_maybe_savepoint(session)` in a future touch would also isolate mid-query SQL aborts prior to `RLSSessionFactory`'s exit commit.
2. **Strict Keyed Receipt Ledger Policy (`kanban/services/lemma_receipts.py:218-224`):**
   - Because `master_kek` is passed unconditionally when configured on `app.state.key_material`, any out-of-band or unit-test `activity_records` receipt row persisted without `master_kek` will intentionally evaluate `integrity_verified=False` when read through a keyed server.
3. **Worker-Local Snapshot Cache & Subset Sub-DAG Merkle Root (`kanban/api/v1/admin/lemmas.py:69-71,590,667`):**
   - `_cached_snapshot` and `_verify_sems` remain scoped per ASGI worker process, and subset verifications commit `spec_tree_sha256` to `eval_dag.catalog_merkle_root` for the evaluated dependency closure.

---

## Verdict

`VERDICT: APPROVED`

---

## Appendix: Verbatim Round 3 Delta Audit

# KAN-857 (`[KB-LEMMA-SEC-04]`) Backend, Security & API Specialist Gate Audit (Round 3 Delta)

## Round 3 Delta Verification (CI Run 367 `py-kanban-api` Parity Fix)

Inspected the 4 modified files and refreshed verification artifacts in `docs/qa/KAN-857/` directly on disk:

1. **Deterministic Content-Addressed Manifest Proof Receipt (`kanban/security/access_manifest.py:6,249-315`):**
   - Removed the implicit `get_request_id()` fallback from `_build_manifest_proof_receipt` so embedded `AccessManifest` fields on entity responses (such as `IssueOut.access_manifest` in `list_issues` vs `get_issue`) remain byte-for-byte deterministic across separate HTTP requests (`request_id=None`, `duration_us=0`, and content-addressed `receipt_id = uuid.uuid5(_MANIFEST_RECEIPT_UUID_NAMESPACE, receipt_key)`).
   - Because the first 8 components of `receipt_key` (`catalog_root`, `workspace_id`, `object_id`, `object_type`, `int(caller_caps)`, `delegation_depth`, `has_public_share`, and `",".join(discharged)`) are fixed-format hex/UUID/int/enum tokens containing no `|` characters, the UUIDv5 preimage tuple is unambiguous, and `receipt_sha256` continues to hash the full canonical JSON body independently.
   - Removed the unused `# noqa: TC003` directive on `import uuid` cleanly (`ruff check .` passes with 0 warnings).

2. **Explicit `request_id` Correlation on Dedicated Access Endpoints (`kanban/api/v1/objects_access.py:45,165-167,227-229,269-271`, `kanban/api/v1/attachments.py:25,487-489`):**
   - All 4 `build_access_manifest(...)` calls in `objects_access.py` (`get_object_access_manifest`, `agent_kill_switch`, `grant_object_acl_entry`, `revoke_object_acl_entry`) and `get_attachment_access` in `attachments.py` explicitly pass `request_id=get_request_id()`, preserving `X-Request-ID` correlation on dedicated access inspection and ACL mutation endpoints without polluting embedded entity DTO parity.

3. **Regression, Parity & Static Gate Evidence (`kanban/tests/api/admin/test_admin_lemmas.py:620-623,940-946`, `docs/qa/KAN-857/build-check.txt:1-78`, `docs/qa/KAN-857/unit-test-results.txt:1-74`, `docs/qa/KAN-857/contract-sample.json:775-812`):**
   - `test_admin_lemmas.py` verifies `pr["duration_us"] == 0` and `pr["request_id"] == res_acc.headers["x-request-id"]` on `GET /api/v1/objects/{id}/access`, plus byte-identical `model_dump()` parity across repeated `build_access_manifest(sess, sa_ctx, ids["issue_id"])` calls.
   - `docs/qa/KAN-857/unit-test-results.txt` confirms 232 tests passed under `-W error` (`31 + 188 + 13`, including `kanban/tests/api/test_issues.py` and `kanban/tests/attachments/test_attachments_api.py`) with 97% combined branch coverage, and `docs/qa/KAN-857/build-check.txt` confirms `STATIC_EXIT=0` across `ruff`, `format`, `mypy`, `lint-imports`, `check_no_dashes`, `check_docs_taxonomy`, `secret_scan_gate`, and frontend `typecheck`/`lint`/`build`.

---

## Verdict

`VERDICT: APPROVED`

---

## Appendix: Verbatim Round 2 Delta Audit

# KAN-857 (`[KB-LEMMA-SEC-04]`) Backend, Security & API Specialist Gate Audit (Round 2 Delta)

## Round 2 Delta Verification

All 3 blocking findings and all 4 non-blocking items from Round 1 were verified directly against primary source files and regenerated verification logs in `docs/qa/KAN-857/`:

1. **`[BLOCKING-1]` Remediated (`kanban/tests/cli/test_ctl_lemmas.py:319-320`, `kanban/security/lemmas/receipts.py:548-595`, `kanban/api/v1/admin/lemmas.py:302-310`, `docs/qa/KAN-857/build-check.txt:1-78`):**
   - Split the `PT018` compound assertion in `test_ctl_lemmas.py:319-320`.
   - Widened `receipt_data: object` on `_has_valid_receipt_envelope` and `verify_lemma_proof_receipt` (`receipts.py:549,590`), removing the unreachable-statement error under `mypy` and eliminating the `# type: ignore` in `test_admin_lemmas.py:401`.
   - Narrowed `verdict_lit` via explicit `if/elif/else` branches in `admin/lemmas.py:302-310`.
   - Regenerated `docs/qa/KAN-857/build-check.txt` cleanly (`ruff check .` -> `All checks passed!`, `ruff format --check .` -> `4596 files already formatted`, `mypy` -> `Success: no issues found in 1881 source files`, `lint-imports` -> `2 kept, 0 broken`, `check_no_dashes --all` -> clean, `check_docs_taxonomy` -> `0 violations`, `secret_scan_gate.py --full-history` -> `0 un-allowlisted secrets`, frontend `typecheck`, `lint`, and `build` all green, `STATIC_EXIT=0`).

2. **`[BLOCKING-2]` Remediated (`kanban/security/lemmas/receipts.py:316,548-615`, `kanban/tests/api/admin/test_admin_lemmas.py:413-424`):**
   - `_compute_receipt_hmac` encodes `workspace_id` with UTF-8 (`errors="strict"`), preserving byte-identical output for ASCII UUIDs while avoiding `UnicodeEncodeError` on arbitrary UTF-8 strings, and `_verify_receipt_hmac` executes inside the `try/except (TypeError, ValueError, ReceiptValidationError)` guard (`receipts.py:612-614`).
   - `_has_valid_receipt_envelope` enforces 64-hex `spec_tree_sha256` and `_validate_receipt_scalars` (`verdict in _VALID_VERDICTS`, strict `int` / non-`bool` / non-negative bounds on `capability_mask`, `delegation_depth`, `fencing_token`, and `duration_us`). Negative forged-digest tests (`test_admin_lemmas.py:415-423`) verify `False` on recomputed `receipt_sha256` over invalid verdicts, negative masks, non-hex `spec_tree_sha256`, and mismatched HMAC workspace IDs.

3. **`[BLOCKING-3]` Remediated (`kanban/api/v1/admin/lemmas.py:454-458,610-614`, `kanban/cli/lemmas.py:353-390`, `kanban/tests/api/admin/test_admin_lemmas.py:859-880`, `kanban/tests/cli/test_ctl_lemmas.py:97-99`):**
   - Both `_serialize_report` and `post_verify_admin_security_lemmas` compute overall pass status from `proof_report.all_proven and drt_report.all_passed and (rls_report is None or rls_report.all_proven)`, preventing disagreement between `LemmaReportOut.all_proven` and `receipt.verdict` when an upstream dependency's DRT oracle fails (`test_admin_lemmas.py:859-880`).
   - `kanban-ctl lemmas verify` (`cli/lemmas.py:353-390`) computes `summary` KPI counts over `selected_results` / `selected_drt` (`summary["total_lemmas"] == len(payload["lemmas"])`, verified at `test_ctl_lemmas.py:97-99`) while preserving full dependency-closure `overall_proven` for `all_proven` and `exit_code`.

4. **Non-Blocking Polish Items Applied (`kanban/services/lemma_receipts.py:225-235`, `kanban/security/access_manifest.py:48,275`, `kanban/api/v1/admin/diagnostics.py:353`, `kanban/tests/api/admin/test_admin_lemmas.py:826-858,882-934`):**
   - Cross-workspace and RLS-hidden (`actor_ws is None`) receipt actors redact both `actor_display_name = "Restricted Principal"` and `actor_principal_id = None` for `WORKSPACE_ADMIN` callers.
   - `_build_manifest_proof_receipt` populates `request_id` automatically from `get_request_id()` across object, attachment, and post-mutation manifest responses.
   - Direct tests cover `build_attachment_access_manifest` `proof_receipt` recomputation for both unbound draft and project-bound attachments (`test_admin_lemmas.py:882-934`), and `AdminDiagnosticsResponse` schema/OpenAPI descriptions reflect all 8 subsystems (`test_export_openapi.py` green in `unit-test-results.txt:62-66`; 198 tests passed with `-W error`, 97% combined branch coverage across `admin/lemmas.py` [95%], `cli/lemmas.py` [97%], `receipts.py` [98%], and `lemma_receipts.py` [100%]).

---

## Residual Architectural Observations (Accepted Trade-Offs)

1. **Worker-Local Snapshot Cache & Concurrency Limiter (`kanban/api/v1/admin/lemmas.py:69-71,216-221,238-257`):**
   - `_cached_snapshot` (keyed by `(catalog_merkle_root, reflected_constants_sha256)`) and `_verify_sems` (`asyncio.Semaphore(2)` keyed by `app.state`) are scoped per ASGI worker process, matching `/api/v1/admin/diagnostics/probes/realtime`. `rls_equivalence_summary` is still queried live on every `GET /api/v1/admin/security/lemmas` request.
2. **Sub-DAG Merkle Root on Subset Verification (`kanban/api/v1/admin/lemmas.py:562,621`, `kanban/cli/lemmas.py:277,364`):**
   - When a caller requests a proper subset of `lemma_ids`, `spec_tree_sha256` records `eval_dag.catalog_merkle_root` (committing to the exact transitive dependency closure evaluated) rather than the full 32-lemma catalog Merkle root.

---

## Verdict

`VERDICT: APPROVED`

---

## Appendix: Verbatim Round 1 Audit (Prior to Remediation)

# KAN-857 (`[KB-LEMMA-SEC-04]`) Backend, Security & API Specialist Gate Audit (Round 1)

## Audit Scope & Methodology
Read-only post-implementation inspection of all 24 modified/added backend, CLI, contract, documentation, OpenAPI, and test files against base commit `c4992f408cb29014e4218330858cb6ddf2655b3f`, alongside raw verification artifacts in `docs/qa/KAN-857/` (`build-check.txt`, `unit-test-results.txt`, `contract-sample.json`, `ctl-verify-output.txt`, and `git-diff.patch`).

---

## Checkpoint Verification Summary

1. **CRYP-01 `"lemma-receipt/v1"` HKDF Contract & KAT Parity (`kanban/storage_contracts.py:350-361`, `kanban/tests/contracts/test_storage_and_url_contracts.py:137,666,678`, `kanban/security/lemmas/receipts.py:306-318`):**
   - `LEMMA_RECEIPT_HKDF_PURPOSE = "lemma-receipt/v1"` (`info = b"kanban/lemma-receipt/v1"`) is frozen as the 7th entry in `MASTER_KEK_HKDF_PURPOSES`, annotated with `# CASCADING CONTRACT [CRYP-01]:` in both `storage_contracts.py:350` and `receipts.py:313`, and locked by frozen KAT digest `16a25a04ad8cc8951732b2fb1b4ae3720ac3370969f997eaebbd823292935f53`.
   - Workspace-bound HMAC derivation binds `RECEIPT_HMAC_DOMAIN + ws_bytes + b"\x00" + bytes.fromhex(receipt_sha256)` and compares via `hmac.compare_digest`. See `[BLOCKING-2]` below for untrusted-input hardening in `verify_lemma_proof_receipt`.

2. **Import-Linter & Zero-DB AST Isolation (`kanban/security/lemmas/receipts.py:21-39,594`, `kanban/security/lemmas/__init__.py:95-107`, `kanban/services/lemma_receipts.py:18-25`):**
   - `kanban/security/lemmas/receipts.py` has zero runtime or `TYPE_CHECKING` imports from `database`, `mcp`, `sqlalchemy`, or `kanban.services`.
   - `lint-imports` keeps 2/2 contracts (`agent -> mcp -> kanban -> database` and `mcp -/-> database`) across 1,645 files (`docs/qa/KAN-857/build-check.txt:48-54`), and `test_zero_database_and_zero_mcp_imports_in_lemmas_package` passes (`docs/qa/KAN-857/unit-test-results.txt:62-66`).

3. **Hash-Chained `activity_records` Persistence (`kanban/services/activity.py:237-239,415-417,518-520,661-686`, `kanban/services/lemma_receipts.py:100-250`):**
   - Registers `LEMMA_VERIFICATION_EXECUTED`, `LEMMA_POLICY_DENIED`, and `LEMMA_WITNESS_VIOLATION` under `ActivityCategory.SYSTEM` and `_UNENCRYPTED_EVENT_TYPES`.
   - `record_lemma_receipt` verifies `<= 4096` UTF-8 bytes and `verify_lemma_proof_receipt(receipt_dict)` prior to write, and probes `SELECT 1 FROM objects WHERE id = :oid` (`lemma_receipts.py:140-150`) so attachment or RLS-hidden UUIDs do not trigger `ActivityObjectNotFound` while remaining preserved inside `payload["object_id"]`.
   - `list_workspace_lemma_receipts` queries real `activity_records` columns (`recorded_at`, `actor_id`, `encryption_ver`) and verifies `verify_activity_chain(:ws_id)` integrity (`test_admin_lemmas.py:556-570`).

4. **Admin Security Lemma REST Guards, Concurrency & Runtime RLS Safety (`kanban/api/v1/admin/lemmas.py:73-81,486-692`, `kanban/auth/mfa/policy.py:627-650`):**
   - Router declares `Depends(require_admin_aal2)` (`assert_admin_routes_protected` green), GET routes enforce `require_workspace_or_server_admin_aal2`, and `POST /api/v1/admin/security/lemmas/verify` enforces `require_server_admin_aal2` (blocking `PROJECT_ADMIN` with `403 INSUFFICIENT_CAPABILITY`, verified in `test_admin_lemmas.py:464-478`).
   - Runtime DB checks invoke `verify_rls_catalog_equivalence(session, run_equivalence_probes=False)` exclusively (catalog-only under `kanban_app`), `POST /verify` enforces an app-scoped `asyncio.Semaphore(2)` with `0.05s` timeout (`429 PROBE_CONCURRENCY_LIMIT`) and `finally: sem.release()`, and all three endpoints enforce `Cache-Control: no-store` and `timing_floor(floor_ms=25.0)`.

5. **Role-Scoped Redaction (`kanban/api/v1/admin/lemmas.py:327-345,375-392`, `kanban/services/lemma_receipts.py:225-234`):**
   - For `WORKSPACE_ADMIN`, `rls_equivalence_summary` suppresses `violations`, `role_violations`, `secdef_violations`, `exposed_view_violations`, and `table_findings` while setting `redacted = violation_count > 0`; `LemmaNodeOut` suppresses `counterexample` (`counterexample_redacted=True`) and redacts DRT `mismatch`; `list_workspace_lemma_receipts` masks cross-workspace `actor_display_name` to `"Restricted Principal"`.

6. **`AccessManifest.proof_receipt` (`kanban/security/access_manifest.py:240-294,1308-1317,1797-1806,1877-1898`, `kanban/api/v1/objects_access.py:35-45`):**
   - Assembled in `<1ms` with 0 SQL queries and 0 ROBDD solves via `get_cached_catalog_digest_meta()`, omitting `fencing_token`, `credential_fingerprint_12`, `receipt_hmac_sha256`, `principal_id`, and `agent_principal_id`.
   - Recomputes `proof_receipt` for both unbound draft attachments (`access_manifest.py:1797-1806`) and bound attachments (`access_manifest.py:1877-1898`), and preserves the 3-parameter signature of `get_object_access_manifest` using `get_request_id()`.

7. **Operator CLI & `verify-install` (`kanban/cli/lemmas.py:58-209,237-420`, `kanban/cli/ctl.py:100-117`, `kanban/ops/verify_install.py:872-910,974-977`):**
   - `kanban-ctl lemmas verify` auto-detects PostgreSQL role privileges for `--include-rls` (`catalog_and_equivalence_probes` on `kanban_migrator`/superuser vs `catalog_only` on runtime roles, failing closed with exit `2` under `--require-equivalence-probes` or `PermissionError` exit `1` on explicit `--equivalence` without privileges).
   - `_atomic_write_text_secure` enforces NUL/symlink ancestor rejection, regular-file `lstat` checks, `O_NOFOLLOW | O_CREAT | O_EXCL` mode `0o600`, `fsync`, and atomic `Path.replace`. Inline passwords and secret argv flags fail closed with `SECRET_IN_ARGV_FORBIDDEN` exit `2`.
   - `kanban-ctl verify-install` adds `LEMMA-DAG-PROVEN` as the 6th check (`permutations=4`, `verify_canaries=True`, 64-sample DRT).

8. **OpenAPI & Parity Metrics (`README.md:351`, `kanban/tests/test_feature_comparison_parity.py:414-423`, `kanban/web/openapi.json`, `kanban/web/src/api/schema.gen.ts`):**
   - Verified `332` paths, `439` operations, and `469` schemas across `openapi.json`, `schema.gen.ts`, `README.md`, and `test_feature_comparison_parity.py`.

---

## Blocking Findings (Must Remediate Before Approval)

### `[BLOCKING-1]` Static Gate Failures (`ruff check .` `PT018` and `mypy` `[unreachable]` / `[assignment]`) Masked in `docs/qa/KAN-857/build-check.txt`
- **Evidence (`docs/qa/KAN-857/build-check.txt:1-31,100`):**
  1. `uv run ruff check .` failed with 1 error at `kanban/tests/cli/test_ctl_lemmas.py:318:5`:
     `PT018 Assertion should be broken down into multiple parts` (`assert combined is not None and "(set-logic QF_BV)" in combined`).
  2. `uv run mypy` failed with 2 errors across 1,881 source files:
     - `kanban/security/lemmas/receipts.py:542`: `error: Statement is unreachable [unreachable]` inside `_has_valid_receipt_envelope(receipt_data: Mapping[str, Any], ...)` on `if not isinstance(receipt_data, Mapping): return None` under strict `warn_unreachable = true`.
     - `kanban/api/v1/admin/lemmas.py:303`: `error: Incompatible types in assignment (expression has type "str", variable has type "Literal['PROVEN', 'LEAK', 'POSSIBLE', 'UNKNOWN']") [assignment]` because tuple membership (`verdict_raw in ("PROVEN", ...)`) does not narrow `str` to `Literal[...]` in `mypy`.
  3. The shell capture that generated `docs/qa/KAN-857/build-check.txt` did not enable `set -euo pipefail`, so `STATIC_EXIT=0` at line 100 recorded only the final `pnpm --dir kanban/web build` exit status and masked the `ruff` and `mypy` failures (which would immediately break Forgejo CI shard `lint-type`).
- **Required Fix:**
  - Split `kanban/tests/cli/test_ctl_lemmas.py:318` into `assert combined is not None` followed by `assert "(set-logic QF_BV)" in combined`.
  - Widen `receipt_data: object` (or `Mapping[str, Any] | object`) on `_has_valid_receipt_envelope` and `verify_lemma_proof_receipt` in `kanban/security/lemmas/receipts.py:538,563` (and remove the now-unnecessary `# type: ignore[arg-type]` in `kanban/tests/api/admin/test_admin_lemmas.py:401`).
  - Narrow `verdict_lit` in `kanban/api/v1/admin/lemmas.py:301-304` via explicit equality branches (`if verdict_raw == "PROVEN": ... elif verdict_raw == "LEAK": ... elif verdict_raw == "POSSIBLE": ... else: "UNKNOWN"`).
  - Regenerate `docs/qa/KAN-857/build-check.txt` under `set -euo pipefail` (including `pnpm --dir kanban/web check:api`) and verify zero errors across every command.

### `[BLOCKING-2]` `verify_lemma_proof_receipt` Uncaught `UnicodeEncodeError` on Non-ASCII `workspace_id` and Missing Scalar Invariant Validation (`kanban/security/lemmas/receipts.py:316,517-588`)
- **Evidence:**
  1. In `verify_lemma_proof_receipt` (`receipts.py:586-588`), `_verify_receipt_hmac` runs outside the `try ... except (TypeError, ValueError, ReceiptValidationError):` guard (`lines 573-582`). `_compute_receipt_hmac` (`receipts.py:316`) executes `(workspace_id or "").encode("ascii", errors="strict")`, which raises an uncaught `UnicodeEncodeError` instead of returning `False` if an untrusted payload supplies a non-ASCII `workspace_id` string with a matching `receipt_sha256`.
  2. `_has_valid_receipt_envelope` (`receipts.py:537-559`) validates `schema_version`, surrogates, `receipt_sha256`, `credential_fingerprint_12`, and `expected_workspace_id`, but does not enforce `_validate_receipt_scalars` (`verdict in _VALID_VERDICTS`, non-bool non-negative `capability_mask`, `delegation_depth`, `fencing_token`, `duration_us`) or 64-hex `spec_tree_sha256`. A forged dict carrying `"verdict": "BOGUS"` or `"capability_mask": -1` with a recomputed `receipt_sha256` currently returns `True` from `verify_lemma_proof_receipt`.
- **Required Fix:**
  - Encode `ws_bytes` with `.encode("utf-8", errors="strict")` in `_compute_receipt_hmac` (byte-identical for ASCII UUIDs while total over valid UTF-8) and/or include `_verify_receipt_hmac` inside the `ValueError` guard.
  - Validate `spec_tree_sha256` (`_HEX64_RE`) and invoke `_validate_receipt_scalars` (checking `isinstance(..., int)` before `< 0`) inside `verify_lemma_proof_receipt`, returning `False` on `ReceiptValidationError`, `TypeError`, or `ValueError`. Add negative unit assertions in `test_admin_lemmas.py`.

### `[BLOCKING-3]` Subset Verification `all_proven` & `summary` Consistency Across REST and CLI (`kanban/api/v1/admin/lemmas.py:448-452,604-608`, `kanban/cli/lemmas.py:345-378`)
- **Evidence:**
  1. In `kanban/api/v1/admin/lemmas.py:604-608`, `post_verify_admin_security_lemmas` computes the persisted receipt verdict using `drt_report.all_passed` across the evaluated dependency closure (`eval_dag`), whereas `_serialize_report` (`lemmas.py:448-452`) computes `LemmaReportOut.all_proven` using `all(d.passed for d in selected_drt)`. When `lemma_ids` selects a `[theorem]` node (which has `drt=None`) and an upstream dependency's DRT oracle fails, `receipt.verdict` is `"COUNTEREXAMPLE"` while `LemmaReportOut.all_proven` reports `True`.
  2. In `kanban/cli/lemmas.py:345-378`, passing `--lemma <ID>` filters `payload["lemmas"]` to `selected_set` (e.g., 1 entry in `test_ctl_lemmas.py:97`), but `payload["summary"]["total_lemmas"]` and `proven_count` (`lines 364-377`) aggregate over unfiltered `proof_report.results` (e.g., 7 entries in the closure), diverging from REST `kb-lemma-report/v1` (`admin/lemmas.py:418-445`) where `summary.total_lemmas == len(lemmas)`.
- **Required Fix:**
  - In `kanban/api/v1/admin/lemmas.py:448-452` (and `604-608`), include `proof_report.all_proven and drt_report.all_passed` in `overall_proven` so `LemmaReportOut.all_proven` and `receipt.verdict` can never disagree when a transitive dependency fails proof or DRT.
  - In `kanban/cli/lemmas.py:363-378`, compute `summary` counts over `selected_results` / `selected_drt` (filtered by `selected_set` when `requested` is non-empty, matching `admin/lemmas.py:418-445`), while keeping `overall_proven = proof_report.all_proven and drt_report.all_passed and rls_ok`.

---

## Non-Blocking Observations & Recommended Polish

1. **Cross-Workspace Actor Redaction Under Runtime `kanban_app` `FORCE RLS` (`kanban/services/lemma_receipts.py:225-234`):**
   - Under `kanban_app`, `LEFT JOIN principals p ON p.id = a.actor_id` is filtered by `principals_restrictive_ws_rls`, so a cross-workspace `SERVER_ADMIN` actor yields `actor_display_name = None` and `actor_workspace_id = None`. Changing `and actor_ws is not None and actor_ws != workspace_id` at line 230 to `and (actor_ws is None or actor_ws != workspace_id)` ensures `"Restricted Principal"` is emitted consistently under both `kanban_app` `FORCE RLS` and privileged test sessions (unless the principal was hard-deleted).
2. **`request_id` Correlation on Attachment & ACL-Mutation `AccessManifest` Responses (`kanban/api/v1/attachments.py:486`, `kanban/api/v1/objects_access.py:165,225,265`):**
   - `get_object_access_manifest` (`objects_access.py:45`) passes `request_id=get_request_id()`, whereas `get_attachment_access` and the refreshed manifests returned by `agent_kill_switch`, `grant_object_acl_entry`, and `revoke_object_acl_entry` omit `request_id` (leaving `proof_receipt.request_id = None`). Defaulting `effective_req_id = request_id if request_id is not None else (get_request_id() or None)` inside `_build_manifest_proof_receipt` (`access_manifest.py:259`) populates `request_id` uniformly without altering any call signature.
3. **Explicit Bound & Draft Attachment `proof_receipt` Test Assertion (`kanban/tests/api/admin/test_admin_lemmas.py:598-610`):**
   - Adding a direct assertion on `GET /api/v1/attachments/{id}/access` (or `build_attachment_access_manifest`) for both an unbound draft and an issue-bound attachment verifying `proof_receipt.object_id == str(attachment.id)` and `"INV_ACTIVITY_HASH_CHAIN_AND_UOG_CONSERVATION" in proof_receipt.discharged_lemmas` will directly exercise `access_manifest.py:1797-1806` and `1877-1898` in the KAN-857 test suite.
4. **Minor Docstring Count (`kanban/api/v1/admin/diagnostics.py:353`):**
   - Update `AdminDiagnosticsResponse` docstring from `"covering all 7 subsystems"` to `"covering all 8 subsystems"`.

---

## Verdict

`VERDICT: CHANGES_REQUESTED`
