# API Specialist Review - KAN-830 (SEC-CNTWEB-004)

- **Reviewer:** Backend Architect (API Specialist Gate)
- **Ticket:** `KAN-830` (`[SEC-CNTWEB-004][HIGH] Inbound SCM Webhook Signature Bypass on Unseal Fallback, Provider Confusion, Binding Enumeration & Replay Race`)
- **Commit Reviewed:** `c0d3c246` (`main`)
- **Verdict:** **APPROVED**

## Scope & Files Audited
- [kanban/api/v1/webhooks_scm.py](file:///home/adamoutler/kanban/kanban/api/v1/webhooks_scm.py)
- [docs/qa/KAN-830/git-diff.patch](file:///home/adamoutler/kanban/docs/qa/KAN-830/git-diff.patch)
- [docs/qa/KAN-830/unit-test-results.txt](file:///home/adamoutler/kanban/docs/qa/KAN-830/unit-test-results.txt)
- [docs/qa/KAN-830/build-check.txt](file:///home/adamoutler/kanban/docs/qa/KAN-830/build-check.txt)

## Architecture & Security Evaluation

1. **Fail-Closed Secret Unsealing:**
   - `_unseal_webhook_secret()` in `kanban/api/v1/webhooks_scm.py` no longer falls back to returning raw ciphertext bytes (`raw_s`) on malformed envelope headers, invalid `w_len`, or `open_bound()` decryption failure. Instead, it fails closed with HTTP `500 WEBHOOK_SECRET_UNSEAL_FAILED`, and rejects empty or whitespace-only unsealed secrets with HTTP `401 INVALID_SIGNATURE`.

2. **Uniform Error Responses (Anti-Enumeration):**
   - `_raise_invalid_signature()` returns a uniform HTTP `401 INVALID_SIGNATURE` across missing bindings (`_lookup_repo_binding`), missing webhook secrets, cross-provider mismatches (`_verify_binding_provider`), empty/whitespace secrets, and invalid HMAC/token signatures. This closes the `404`/`400`/`401` binding-existence oracle.

3. **Strict Provider Verification & Constant-Time Signature Validation:**
   - `_resolve_binding_provider()` and `_verify_binding_provider()` normalize and validate the canonical provider (`github`, `gitlab`, `forgejo`/`gitea`) against the binding's `provider`, `remote_url`, or `slug`, blocking cross-provider header confusion (e.g., sending a GitLab token to a GitHub binding).
   - `_verify_signature()` rejects empty/whitespace `secret_bytes` and whitespace-only `X-Gitlab-Token`, and performs exact `hmac.compare_digest` without `.strip()`.

4. **Atomic Replay Deduplication & Payload-Hash Integrity:**
   - `receive_scm_webhook()` consolidates replay deduplication and event persistence into a single transaction guarded by `pg_advisory_xact_lock(hashtext('scm-webhook:' || binding_id))`.
   - It verifies `payload_sha256` against `scm_webhook_deliveries` (blocking header-mutated replays with altered delivery IDs) and uses atomic `INSERT ... ON CONFLICT (repo_binding_id, delivery_id) DO NOTHING RETURNING id` to eliminate TOCTOU race conditions under concurrent deliveries.

## Verification & Quality Gates
- **Security & Content/Webhook Suites (`-q -W error`):** `266 passed in 55.37s` (`test_sec_cntweb_004.py`, `test_sec_cntweb_001.py`, `test_inbound_scm_webhooks.py`, `kanban/tests/content/`).
- **Coverage:** `kanban/api/v1/webhooks_scm.py` **97%** (`465` stmts, `194` branches), `test_sec_cntweb_004.py` **100%**, combined **98%**.
- **Static Gates (`build-check.txt`):** `ruff check .`, `ruff format --check .` (`3929` files), `mypy` (`1630` files), `lint-imports` (`2 kept, 0 broken`), `check_no_dashes --all` - all passed with exit code `0`.
