# API Specialist Review - KAN-799 (SEC-RUNNR-011)

- **Reviewer:** Backend Architect (API Specialist Gate)
- **Ticket:** `KAN-799` (`[SEC-RUNNR-011][HIGH] Workspace Runner CA Private Key Scalar Leakage (128 of 256 Bits) in Public CA Certificate Serial Number`)
- **Commit Reviewed:** `c0384d14` (`main`)
- **Verdict:** **APPROVED**

## Scope & Files Audited
- `kanban/runners/pki.py`
- `kanban/api/v1/remote_runners.py`
- `docs/qa/KAN-799/git-diff.patch`
- `docs/qa/KAN-799/message-to-reality-checker.md`

## Evaluation
1. **Elimination of Private Key Scalar Leakage in Public CA Serial (`kanban/runners/pki.py`):**
   - Replaces `int.from_bytes(ca_seed[:16], "big")` with a domain-separated SHA-256 digest over `workspace_id` and public SubjectPublicKeyInfo DER bytes (`b"kanban-runner-ca-serial-v1:"`), masked to a positive non-zero 127-bit RFC 5280 serial, leaking zero bits of `ca_seed` or the ECDSA P-256 private scalar while preserving frozen `CRYP-01` HKDF purpose `f"runner-ca/{workspace_id}"` on `ca_version=1`.
2. **Versioned CA Rotation, Non-Secret Bounded LRU Cache & SPIFFE SAN Enforcement (`pki.py` & `remote_runners.py`):**
   - Adds bounded `ca_version` (`1..999_999`), `derive_runner_ca_pems()` for active + previous-version grace PEMs, and `_resolve_runner_ca_version()` wired into `/agent-runners/enroll` and `remote_runner_websocket_endpoint`.
   - Replaces raw `master_kek` dict keys in `_CA_CACHE` with an `RLock`-guarded bounded LRU `OrderedDict` (`_MAX_CA_CACHE_ENTRIES = 128`) keyed strictly by `(master_kek_kid, SHA-256(b"kanban-runner-ca-cache-v1:" + master_kek), ca_version, workspace_id)` plus `clear_runner_ca_cache()`.
   - Enforces single-URI SPIFFE SAN validation (`_validate_spiffe_san`, `SAN_MISSING`/`SAN_MISMATCH`) against `expected_runner_id`, `expected_workspace_id`, and `expected_pool_slug` during WebSocket mTLS verification.
3. **Verification & Quality Gates:**
   - `4/4` (`test_sec_runnr_011.py`), `62/62` runner + contract regression (`-q -W error`); coverage: `pki.py` 97%, `remote_runners.py` 98%, `test_sec_runnr_011.py` 100% (combined 98%); all static gates clean.
