# API & Supply-Chain Security Review - KAN-838 (`KB-TRUST-COSIGN-07`)

- **Ticket:** `KAN-838` (`[KB-TRUST-COSIGN-07] Sigstore Cosign Digest Signing (cosign.pub + Rekor Transparency Log) for Forgejo Container & Release Publishing`)
- **Branch:** `feat/kan-838`
- **Review Scope:** CLI & Workflow Security Contract (`cosign.pub`, `scripts/ci/sign_with_cosign.py`, `.forgejo/workflows/ci.yml`, `.forgejo/workflows/release.yml`, `docs/CI.md`, `scripts/tests/test_cosign_signing.py`, `scripts/tests/test_ci_workflow.py`)
- **Status:** **APPROVED**

---

## 1. Cryptographic & Secret Hygiene Audit

1. **Public-Only Key Committed (`cosign.pub`, `L1-L4`):**
   - `cosign.pub` contains solely an ECDSA-P256 (`prime256v1`) SubjectPublicKeyInfo PEM block (`-----BEGIN PUBLIC KEY----- ... -----END PUBLIC KEY-----`), verified offline via `uv run python -m scripts.ci.sign_with_cosign --verify-pub-only` (`Verified public key cosign.pub (ECDSA-P256)`).
   - Zero private key material (`PRIVATE KEY` / `ENCRYPTED COSIGN PRIVATE KEY`) exists anywhere in code, tests, fixtures, or QA artifacts.
2. **Digest-Only Invariant (`scripts/ci/sign_with_cosign.py:L201-L214`):**
   - `validate_image_digest()` enforces `<repo>@sha256:<64-hex>` and raises `ValueError("refusing to sign mutable tag without @sha256 digest: ...")` for mutable tags such as `:latest` or `:1.2.0` as well as rejecting path traversal and shell metacharacters.
3. **SHA256-Pinned Cosign Container & Secret Isolation (`scripts/ci/sign_with_cosign.py:L18-L21, L249-L315`):**
   - Invokes `ghcr.io/sigstore/cosign/cosign:v2.4.1@sha256:b03690aa52bfe94054187142fba24dc54137650682810633901767d8a3e15b31` via `docker run --rm -e COSIGN_PRIVATE_KEY -e COSIGN_PASSWORD` without `shell=True`.
   - Reads `COSIGN_PRIVATE_KEY` and `COSIGN_PASSWORD` strictly from `os.environ` (never CLI `argv`), enforces `<= 120s` timeout (`DEFAULT_TIMEOUT_SECONDS = 120.0`), uploads transparency log entries to `https://rekor.sigstore.dev`, and scrubs `COSIGN_PRIVATE_KEY` (including multi-line sub-tokens), `COSIGN_PASSWORD`, and `Bearer` headers to `[REDACTED]` across stdout, stderr, `TimeoutExpired`, and `OSError`.
4. **Workflow Secret Scoping (`.forgejo/workflows/ci.yml:L523-L545`, `.forgejo/workflows/release.yml:L1-L205`):**
   - `COSIGN_PRIVATE_KEY` and `COSIGN_PASSWORD` exist strictly in `env:` mappings on trusted `inferrence1` `main`/tag push jobs (`docker-push` in `ci.yml`, `release-publish` in `release.yml`), are forbidden on `ephemeral-pr-sandbox` PR jobs, never appear inside `run:` shell strings, and keep `Upload logs to Dash` (`if: always()`) as the final step in every job.
   - `ci.yml` omits `--require-key` so missing secrets log `"Notice: COSIGN_PRIVATE_KEY missing; skipping Cosign signing"` and exit `0`, whereas `release.yml` passes `--require-key` to fail closed (`exit 2`) if signing secrets are absent on a tag release.

## 2. Verification Summary

- `pytest -W error`: **40/40 passed**, `99%` statement + branch coverage on `scripts/ci/sign_with_cosign.py` (`docs/qa/KAN-838/unit-test-results.txt`).
- `make check`, `--verify-pub-only`, and `actionlint` on `.forgejo/workflows/ci.yml` + `.forgejo/workflows/release.yml`: all exit `0` (`docs/qa/KAN-838/build-check.txt`).

**Verdict: `APPROVED`**
