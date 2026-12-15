## Turn-1 Primary Source Files

Inspect these primary non-`docs/qa/` files directly via `repo_read_file` on Turn 1:

| File | Exact HEAD Line Range | Role |
| :--- | :--- | :--- |
| `cosign.pub` | `L1-L4` | Committed ECDSA-P256 public verification key (`-----BEGIN PUBLIC KEY-----`, zero private key material) |
| `scripts/ci/sign_with_cosign.py` | `L1-L508` | Stdlib Cosign wrapper: PEM/SPKI validation, digest-only guard, SHA256-pinned `cosign:v2.4.1`, Rekor upload, 120s timeout, secret scrubbing |
| `.forgejo/workflows/ci.yml` | `L560-L583` | `docker-push` `id: build_push` + `Sign pushed container digest with Cosign` step (`env:`-only secrets) |
| `.forgejo/workflows/release.yml` | `L1-L424` | Tag-triggered (`v*`) release workflow signing all 4 container target digests and `SHA256SUMS.txt` (`SHA256SUMS.txt.sigstore.json`) with `--require-key` |
| `docs/CI.md` | `L31-L75, L121-L139` | Documents `cosign.pub`, `sign_with_cosign.py`, `release.yml`, secret scoping, and `cosign verify` / `cosign verify-blob` usage |
| `scripts/tests/test_ci_workflow.py` | `L102-L400` | Enforces `COSIGN_PRIVATE_KEY` / `COSIGN_PASSWORD` scoping on `docker-push` and `release.yml` (forbidden on PRs and in `run:` bodies) |
| `scripts/tests/test_cosign_signing.py` | `L1-L440` | Unit, security, and boundary suite (`99%` coverage on `scripts/ci/sign_with_cosign.py`) |

---

# Reality-Checker Forensic Orientation: KAN-838 (`KB-TRUST-COSIGN-07`)

## Architecture Note: Encrypted Keypair + Rekor Transparency Log vs. GitHub OIDC (`KAN-627`)

- **UI Scope:** `N/A - Non-UI Cryptographic Supply-Chain Signing Ticket` (zero frontend files touched; zero screenshots applicable).
- **Why Encrypted Keypair + Rekor Tlog Was Selected Over GitHub Fulcio OIDC:** Under `KAN-627`, GitHub Actions is permanently disabled (`actions/permissions` `enabled: false`, `.github/workflows/` strictly empty) and all CI/CD builds and releases execute on the self-hosted Forgejo runner (`inferrence1`). Because Forgejo runners do not emit GitHub Actions OIDC identity tokens (`token.actions.githubusercontent.com`) required for GitHub-hosted keyless Fulcio OIDC certificates, `KAN-838` uses an asymmetric ECDSA-P256 keypair whose public verification key (`cosign.pub`) is committed at repository root while the encrypted private key (`COSIGN_PRIVATE_KEY` + `COSIGN_PASSWORD`) remains isolated in Forgejo Secrets for trusted `main`/tag push jobs (`inferrence1`). Every `cosign sign` and `cosign sign-blob` invocation uploads a verifiable inclusion entry to the public Sigstore Rekor transparency log (`https://rekor.sigstore.dev`) and emits a self-contained `.sigstore.json` bundle for offline/online auditability.

## Definition of Done Traceability

| DoD Requirement | Code / Test Mapping | Proof Artifact |
| :--- | :--- | :--- |
| Public key `cosign.pub` (ECDSA-P256, public only) at repo root | `cosign.pub:L1-L4`; `scripts/ci/sign_with_cosign.py:L157-L199` | `build-check.txt` (`--verify-pub-only`), `git-diff.patch` |
| Digest-only wrapper (`@sha256:<64-hex>`), Rekor upload, 120s timeout, env-only secrets, `[REDACTED]` scrubbing, `--require-key` | `scripts/ci/sign_with_cosign.py:L18-L508`; `scripts/tests/test_cosign_signing.py:L1-L440` | `unit-test-results.txt`, `git-diff.patch` |
| Forgejo `ci.yml` (`docker-push` `id: build_push` + Cosign digest sign) & `release.yml` (4 target digests + `SHA256SUMS.txt.sigstore.json` + `--require-key`) | `.forgejo/workflows/ci.yml:L560-L583`; `.forgejo/workflows/release.yml:L1-L424`; `scripts/tests/test_ci_workflow.py:L102-L400` | `unit-test-results.txt`, `build-check.txt` (`actionlint` exit 0), `git-diff.patch` |
| `docs/CI.md` documentation + zero em/en-dashes | `docs/CI.md:L30-L119`; `scripts/tests/test_ci_workflow.py:L949-L970` | `build-check.txt` (`check_no_dashes --all` exit 0), `git-diff.patch` |
| `>=95%` coverage (`-W error`), `make check` exit 0 | `40/40 passed` (`4.95s`), `scripts/ci/sign_with_cosign.py` `99%` stmt+branch cov; `ruff`, `mypy` (`1769` files), `lint-imports`, `check_no_dashes`, `check_docs_taxonomy`, `actionlint` exit `0` | `unit-test-results.txt`, `build-check.txt` |

## Specialist Gate Notes

- `docs/qa/KAN-838/api-specialist-review.md`: `APPROVED` (CLI contract, digest-only enforcement, secret redaction, and workflow secret scoping verified).
- `docs/qa/KAN-838/ui-specialist-review.md`: `N/A - Non-UI Cryptographic Supply-Chain Signing Ticket`.
