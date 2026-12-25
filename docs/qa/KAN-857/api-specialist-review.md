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
