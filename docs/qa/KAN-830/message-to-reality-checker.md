## Turn-1 Primary Source Files

Inspect these primary non-`docs/qa/` files directly via `repo_read_file` on Turn 1:

| File | Exact HEAD Line Range | Role |
| :--- | :--- | :--- |
| `kanban/api/v1/webhooks_scm.py` | `L12-L18, L122-L239, L294-L359, L913-L966, L972-L983` | Primary Source |
| `kanban/tests/api/test_sec_cntweb_001.py` | `L682-L709` | Test |
| `kanban/tests/api/test_sec_cntweb_004.py` | `L1-L625` | Test |
| `kanban/tests/webhooks/test_inbound_scm_webhooks.py` | `L319-L333, L526-L532, L547-L554, L593-L606` | Test |

---

# Message to Reality-Checker - KAN-830 (SEC-CNTWEB-004)

## Scope and Additive Closure
`SEC-CNTWEB-004` (`CWE-287`) closed additively in `kanban/api/v1/webhooks_scm.py` with zero DB schema modifications and full preservation of authorized GitHub, GitLab, and Forgejo/Gitea webhook workflows:

1. **Fail-Closed Envelope Secret Unsealing (`_unseal_webhook_secret`)**:
   - Removed the raw ciphertext fallback (`return raw_s`): truncated headers, corrupted `wrapped_dek` lengths, and `open_bound()` decryption failures now log an exception and fail closed with HTTP `500 WEBHOOK_SECRET_UNSEAL_FAILED`.
   - Empty or whitespace-only unsealed secrets fail closed with uniform `401 INVALID_SIGNATURE`.
2. **Uniform Pre-Auth Anti-Enumeration (`_raise_invalid_signature`, `_lookup_repo_binding`, `_unseal_webhook_secret`, `_verify_signature`)**:
   - Missing bindings, non-UUID `binding_id`, unconfigured secrets, cross-provider mismatches, whitespace-only `X-Gitlab-Token` headers, and invalid/missing signatures all return the identical HTTP `401 INVALID_SIGNATURE` (`title="Invalid Signature"`, `detail="Webhook authentication failed"`) inside `timing_floor(floor_ms=25.0)`.
   - Aligned stale pre-hardening test assertions in `kanban/tests/webhooks/test_inbound_scm_webhooks.py` (expecting legacy 404/400) and `kanban/tests/api/test_sec_cntweb_001.py` (expecting legacy raw-ciphertext fallback).
3. **Provider Verification and Strict Token Comparison (`_resolve_binding_provider`, `_verify_binding_provider`, `_verify_signature`, `_verify_hmac_sha256`)**:
   - Inferred configured forge provider from binding metadata, `remote_url` hostname (HTTPS/SSH/SCP), or slug, rejecting cross-provider confusion (`401 INVALID_SIGNATURE`).
   - Rejected whitespace-only `X-Gitlab-Token` headers and compared exact UTF-8 tokens without stripping whitespace.
4. **Atomic Single-Transaction Replay Deduplication (`receive_scm_webhook`)**:
   - Replaced split `dedup_session` + `proc_session` SELECT/INSERT with a single `proc_session` transaction acquiring `pg_advisory_xact_lock(hashtext(:lock_key))`, checking `payload_sha256` against existing `scm_webhook_deliveries` for the binding (blocking header-mutated replays), and executing `INSERT INTO scm_webhook_deliveries ... ON CONFLICT (repo_binding_id, delivery_id) DO NOTHING RETURNING id` atomically.

## Forensic Proof Inventory (`docs/qa/KAN-830/`)
- `git-diff.patch` - Unified diff against base `2bb29ef2` scoped strictly to `KAN-830` code and test files.
- `unit-test-results.txt` - Verbatim `coverage run --branch -m pytest -q -W error` across `kanban/tests/api/test_sec_cntweb_004.py`, `test_sec_cntweb_001.py`, `test_inbound_scm_webhooks.py`, and `kanban/tests/content/` (`266 passed`, `97%` `webhooks_scm.py`, `100%` `test_sec_cntweb_004.py`, `98%` combined).
- `build-check.txt` - Verbatim outputs of `ruff check .`, `ruff format --check .`, `mypy`, `lint-imports`, and `python3 -m scripts.check_no_dashes --all`.
- `contract-sample.json` - Sample authorized webhook request/response and rejected error/dedup responses.
- `changed-files-manifest.txt` - SHA-256 manifest verified via `sha256sum -c`.
