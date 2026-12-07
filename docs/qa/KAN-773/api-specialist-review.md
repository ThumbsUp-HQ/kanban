# API Specialist Review - KAN-773 (`[SEC-SNDBX-003][CRITICAL]`)

- **Ticket:** `KAN-773` - `slsa_provenance` Deterministic Gate Skips All Cryptographic Signature Verification
- **Commit Reviewed:** `6b960ad2` (merged locally on `main`)
- **Reviewer Role:** Backend Architect (`backend-architect` subagent)
- **Verdict:** **APPROVED**

---

## Executive Summary

Commit `6b960ad2` closes the `CWE-347` cryptographic signature verification bypass in `kanban/workflows/attestation_gate.py` and `kanban/workflows/engine.py` while preserving offline SLSA v1.0 / v0.2 provenance verification, Sigstore/Fulcio bundles, and existing `TransitionEngine` wire contracts:

1. **Mandatory Signed DSSE Envelope & PAE Verification (`kanban/workflows/attestation_gate.py`):**
   - Rejects raw unsigned JSON statements fail-closed (`SLSA_SIGNATURE_INVALID`) and requires a signed DSSE envelope (bare DSSE or Sigstore bundle `dsseEnvelope` + `verificationMaterial`).
   - Strictly decodes standard or URL-safe base64 (`_decode_base64_strict`), computes PAE via `_pre_authentication_encoding(payload_type, payload_bytes)`, and cryptographically verifies at least one signature over PAE via `_verify_dsse_envelope_signatures` **before** decoding or trusting the statement payload.
   - Fails closed with `SLSA_UNTRUSTED_KEY` when no trusted public keys or Fulcio root certificates are configured, and `SLSA_SIGNATURE_INVALID` when signature verification fails.
2. **Multi-Algorithm Public Key & Fulcio X.509 Chain Verification (`kanban/workflows/attestation_gate.py`):**
   - `_parse_trust_material` loads Ed25519, ECDSA (P-256/P-384/P-521), and RSA (PSS / PKCS#1 v1.5) PEM public keys, OpenSSH/`allowed_signers` keys, non-CA leaf certs, CA root certificates (`BasicConstraints ca=True`), and OIDC issuer/subject rules.
   - `_verify_fulcio_chain_and_identity` validates non-CA leaf certificates, validity windows against `check_time`, full cryptographic X.509 signature chains to a trusted root CA (with cycle protection), and Fulcio V1/V2 OIDC issuer + SAN URI/RFC822 subject rules.
3. **DB-Backed Trust Material Wiring (`kanban/workflows/engine.py`):**
   - `TransitionEngine._evaluate_deterministic_gates` (`slsa_provenance` branch) loads `ProjectRepoBinding` rows for `issue.project_id` exclusively from PostgreSQL (`ssh_allowed_signers` -> `trusted_keys`, `sigstore_trusted_identities_json` -> `trusted_identities`) and passes them into `verify_slsa_provenance(...)`, never trusting caller-supplied keys.

---

## API Contract, Error Codes & Verification Evidence

- **Error Codes:** Canonical `409 PROVENANCE_ATTESTATION_FAILED` with structured `SLSA_SIGNATURE_INVALID`, `SLSA_UNTRUSTED_KEY`, and `SLSA_STATEMENT_INVALID` error codes; zero partial state mutations on rejection.
- **Tests & Coverage (`docs/qa/KAN-773/unit-test-results.txt`, `EXIT_CODE=0`):**
  - `kanban/tests/workflows/test_sec_sndbx_003.py` (`-W error`): **4 passed in 1.98s**.
  - DoD suite (`test_sec_sndbx_003.py` + `kanban/tests/sandbox/`): **96 passed in 7.32s**.
  - Full `kanban/tests/workflows/` suite: **146 passed in 116.48s** (`TOTAL: 1308 stmts, 392 branches -> 96%`).
  - Touched module coverage: `kanban/workflows/attestation_gate.py` **96%**, `kanban/workflows/engine.py` **96%**, `kanban/tests/workflows/test_sec_sndbx_003.py` **99%**.
- **Static Gates (`docs/qa/KAN-773/build-check.txt`, `EXIT_CODE=0`):** `ruff check`, `ruff format --check` (`3631 files`), `mypy` (`1543 source files`), `lint-imports` (`Contracts: 2 kept, 0 broken`), and `scripts.check_no_dashes --all`.

---

## Final Verdict

**APPROVED** - Commit `6b960ad2` completely closes `SEC-SNDBX-003` with fail-closed DSSE PAE signature verification, Fulcio X.509 chain and OIDC identity checks, DB-only trust material loading, and `96%` coverage across all touched modules. Ready for `docs/qa/KAN-773/api-specialist-review.md` and Dual-Gate closure.
