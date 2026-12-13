## Turn-1 Primary Source Files

Inspect these primary non-`docs/qa/` files directly via `repo_read_file` on Turn 1:

| File | Exact HEAD Line Range | Role |
| :--- | :--- | :--- |
| `kanban/tests/workflows/test_ci_and_slsa_attestation_gates.py` | `L15-L1010` | Test |
| `kanban/tests/workflows/test_sec_sndbx_002.py` | `L23-L30, L37-L46, L102-L132, L690-L708` | Test |
| `kanban/tests/workflows/test_sec_sndbx_003.py` | `L1-L1029` | Test |
| `kanban/workflows/attestation_gate.py` | `L13-L1347` | Primary Source |
| `kanban/workflows/engine.py` | `L1227-L1233, L1268-L1291` | Primary Source |

---

# Forensic Orientation for Reality-Checker (KAN-773 / SEC-SNDBX-003)

## Summary of Hardening Changes
- `kanban/workflows/attestation_gate.py`:
  - Closed `SEC-SNDBX-003` (`CWE-347`) in `verify_slsa_provenance`:
    - Removed `del trusted_keys` and replaced unverified JSON/DSSE acceptance with fail-closed cryptographic signature verification via `_decode_signed_dsse_statement` and `_verify_dsse_envelope_signatures`.
    - Rejected raw unsigned JSON in-toto statements unconditionally (`SLSA_SIGNATURE_INVALID`) and required a signed DSSE envelope or Sigstore bundle (`dsseEnvelope` + `verificationMaterial`) with a non-empty `signatures` list.
    - Computed canonical DSSE Pre-Authentication Encoding via `_pre_authentication_encoding(payload_type, payload_bytes)` and verified at least one signature cryptographically against configured trust material (`SLSA_UNTRUSTED_KEY` when zero trusted keys/roots are configured; `SLSA_SIGNATURE_INVALID` when no signature verifies).
    - Added multi-format trust material loading (`_parse_trust_material`, `_ingest_pem_or_ssh_spec`, `_ingest_ssh_lines`) supporting PEM public keys (`Ed25519`, `ECDSA`, `RSA`), OpenSSH / `allowed_signers` keys, non-CA X.509 signing certificates, and Fulcio/CA root certificates paired with Sigstore OIDC identity rules (`_verify_fulcio_chain_and_identity`, `_verify_cert_chain_to_root`, `_matches_oidc_identities` validating Fulcio Issuer V1/V2 OIDs and SAN URI/RFC822 subjects).
    - Hardened `base64` decoding (`_decode_base64_strict` with `validate=True` or strict URL-safe regex) and rejected empty `head_sha` or empty digest values.
- `kanban/workflows/engine.py`:
  - Updated `TransitionEngine._evaluate_deterministic_gates` (`slsa_provenance` branch) to load project `ProjectRepoBinding` rows (`ssh_allowed_signers` and `sigstore_trusted_identities_json`) strictly from the database and pass `trusted_keys` and `trusted_identities` into `verify_slsa_provenance` (never reading keys from untrusted `verification_proof`).
- Tests:
  - Added `kanban/tests/workflows/test_sec_sndbx_003.py` covering all 4 mandatory test groups: authorized SSH/Ed25519, ECDSA, RSA, and Fulcio X.509 Sigstore bundle flows; `SEC-SNDBX-003` exploit vectors (unsigned JSON statements, dummy signatures, rogue keys, tampered PAE payloads, empty truststore, expired/CA-impersonating/wrong-OIDC Fulcio chains); air-gap offline SLSA v0.2 and hookless parity; and malformed input resilience.
  - Updated legacy dummy-signature test fixtures in `kanban/tests/workflows/test_ci_and_slsa_attestation_gates.py` and `kanban/tests/workflows/test_sec_sndbx_002.py` to generate real cryptographic DSSE signatures backed by configured trust material.

## Evidence Packet Map (`docs/qa/KAN-773/`)
- `git-diff.patch`: Scoped strictly against `fix/KAN-772-ci-check-run-ssrf-airgap` across the 5 modified/added code and test files.
- `unit-test-results.txt`: Raw outputs of `test_sec_sndbx_003.py -W error -v` (`4 passed`), `test_sec_sndbx_003.py kanban/tests/sandbox/ -q` (`96 passed`), and full `kanban/tests/workflows/ -q` (`146 passed`, `attestation_gate.py` 96%, `engine.py` 96%, `test_sec_sndbx_003.py` 99%, `TOTAL` 96%).
- `build-check.txt` / `build-or-typecheck.txt`: Full static gate output (`ruff check .`, `ruff format --check .`, `mypy`, `lint-imports`, `check_no_dashes --all`, exit code `0`).
- `ui-specialist-review.md` / `api-specialist-review.md`: `N/A - Non-UI / Non-API Internal Ticket`.
- `changed-files-manifest.txt`: SHA-256 manifest verified via `sha256sum -c`.
