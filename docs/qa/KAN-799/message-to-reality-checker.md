## Turn-1 Primary Source Files

Inspect these primary non-`docs/qa/` files directly via `repo_read_file` on Turn 1:

| File | Exact HEAD Line Range | Role |
| :--- | :--- | :--- |
| `kanban/api/v1/remote_runners.py` | `L23-L29, L52-L58, L334-L340, L407-L427, L801-L822` | Primary Source |
| `kanban/runners/pki.py` | `L5-L544` | Primary Source |
| `kanban/tests/api/test_sec_runnr_011.py` | `L1-L441` | Test |

---

# Reality Checker Verification Packet - KAN-799 (SEC-RUNNR-011)

Ticket: KAN-799 (`[SEC-RUNNR-011][HIGH] Workspace Runner CA Private Key Scalar Leakage (128 of 256 Bits) in Public CA Certificate Serial Number`, `CWE-200`)
Branch: `fix/KAN-799-runner-pki-serial-cache` (branched cleanly from `40e445b4`)

## Implemented Security Controls

1. **Eliminated Private Scalar Leakage in CA Certificate Serial (`kanban/runners/pki.py`):**
   - Replaced `fixed_serial = int.from_bytes(ca_seed[:16], "big")` with a domain-separated SHA-256 hash over `workspace_id` and public SubjectPublicKeyInfo DER bytes (`b"kanban-runner-ca-serial-v1:"`), masked to positive non-zero 127-bit RFC 5280 range (`0 < serial < 2^127`), leaking zero bits of `ca_seed` or the ECDSA P-256 private scalar.
   - Preserved `CRYP-01` HKDF purpose `f"runner-ca/{workspace_id}"` on default `ca_version=1`.
2. **Versioned CA Rotation + `previous_ca_cert_pem` Grace Verification (`kanban/runners/pki.py`, `kanban/api/v1/remote_runners.py`):**
   - Added `ca_version: int = 1` parameter (bounded `1..999_999`, using `f"runner-ca/v{ca_version}/{workspace_id}"` for `ca_version > 1`) across `derive_runner_ca`, `validate_and_sign_csr`, and new helper `derive_runner_ca_pems`.
   - Wired `_resolve_runner_ca_version` (`app.state.runner_ca_version` / `KANBAN_RUNNER_CA_VERSION`) into `/enroll` and wired `derive_runner_ca_pems` + `previous_ca_cert_pem` grace verification + `expected_workspace_id` + `expected_pool_slug` into `remote_runner_websocket_endpoint`.
3. **Non-Secret Bounded LRU `_CA_CACHE` (`kanban/runners/pki.py`):**
   - Replaced raw `master_kek` dict keys with an `RLock`-guarded `OrderedDict` keyed strictly by `(master_kek_kid, SHA-256(b"kanban-runner-ca-cache-v1:" + master_kek), ca_version, workspace_id)` with `_MAX_CA_CACHE_ENTRIES = 128` LRU eviction and `clear_runner_ca_cache()`.
4. **SPIFFE URI SAN Verification (`_validate_spiffe_san` in `kanban/runners/pki.py`):**
   - Verified `SubjectAlternativeName` contains exactly one valid `spiffe://kanban.internal/ws/{ws_id}/pool/{pool_slug}/runner/{runner_id}` URI (`SAN_MISMATCH`), failing closed with `SAN_MISSING` when `expected_workspace_id` or `expected_pool_slug` is provided without SAN URI entries.

## Evidence Artifacts in `docs/qa/KAN-799/`

- `git-diff.patch`: Scoped unified diff against `40e445b4`.
- `unit-test-results.txt`: Standalone (`test_sec_runnr_011.py` `4/4`), runner + contract regression (`62/62` passed, `-q -W error`, `98%` combined branch+statement coverage: `pki.py` `97%`, `remote_runners.py` `98%`, `test_sec_runnr_011.py` `100%`), CLI `kanban-agent validate-tool-call --help`, and `agent/tests/`.
- `build-check.txt`: Verbatim `ruff check .`, `ruff format --check .`, `mypy`, `lint-imports`, and `python -m scripts.check_no_dashes --all` (all exit `0`).
- `ui-specialist-review.md` & `api-specialist-review.md`: `N/A - Non-UI / Non-API Internal Ticket`.
- `changed-files-manifest.txt`: SHA-256 manifest verified via `sha256sum -c`.
