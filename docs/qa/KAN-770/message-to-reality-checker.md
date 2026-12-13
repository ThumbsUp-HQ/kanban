## Turn-1 Primary Source Files

Inspect these primary non-`docs/qa/` files directly via `repo_read_file` on Turn 1:

| File | Exact HEAD Line Range | Role |
| :--- | :--- | :--- |
| `kanban/repos/signature_verifier.py` | `L12-L470` | Primary Source |
| `kanban/tests/api/test_sec_cntweb_003.py` | `L1-L445` | Test |
| `kanban/tests/repos/test_commit_signature_verifier.py` | `L261-L267, L282-L299, L305-L311` | Test |

---

# Message to Reality-Checker - KAN-770 (`SEC-CNTWEB-003`)

## Summary of Hardening (Additive, Non-Disruptive)
`KAN-770` (`SEC-CNTWEB-003`, `CWE-347` / `A02:2021 Cryptographic Failures`) has been closed fail-closed in `kanban/repos/signature_verifier.py` while preserving 100% of existing SSH and GPG signature verification contracts (`SignatureVerificationResult`, `CommitSignatureVerifier`, `verify_commit_signature`, `verify_tag_signature`):

1. **Sigstore Spoofing & Unverified Bundle Fail-Closed (`verify_commit`, `_verify_sigstore`):**
   - `verify_commit` now inspects ONLY the commit header section (`commit_text.split("\n\n", 1)[0]`) instead of scanning the entire commit message body, preventing commit message text from spoofing `BEGIN SSH SIGNATURE`, `BEGIN PGP SIGNATURE`, or `sigstore`.
   - Sigstore detection requires `"BEGIN SIGSTORE BUNDLE"` in `header_section` (or `gpgsig` in `header_section` when `sigstore_trusted_identities` is provided).
   - `_verify_sigstore` now fails closed deterministically with `verified=False`, `sig_scheme="sigstore"`, `error_code="UNSUPPORTED_SIGNATURE_SCHEME"` until real Fulcio/Rekor cryptographic verification via `sigstore`/`gitsign` is installed and wired, eliminating substring-based attestation forgery.
   - Aligned `kanban/tests/repos/test_commit_signature_verifier.py::test_sigstore_oidc_identity_verification` to assert fail-closed `UNSUPPORTED_SIGNATURE_SCHEME`.

2. **Strict GPG Verification (`_verify_gpg`):**
   - Replaced `if res.returncode == 0 or "VALIDSIG" in combined_output:` with strict conjunction: `res.returncode == 0 and _RE_GPG_BAD_STATUS.search(combined_output) is None and _RE_GPG_VALIDSIG.search(combined_output) is not None and _RE_GPG_GOODSIG.search(combined_output) is not None`.
   - Any non-zero GPG exit code, missing `VALIDSIG`/`GOODSIG`, or `BADSIG`/`ERRSIG`/`REVKEYSIG`/`EXPSIG` marker now fails closed with `verified=False`.

3. **Tag Option Injection Defense & Sanitized Subprocess Isolation (`verify_tag`, `_hardened_git_prefix`, `_build_sanitized_git_env`):**
   - Added `_is_valid_tag_name(clean_tag)` rejecting leading `-`/`/`, trailing `/`/`.`, control/whitespace characters, git rev-spec metacharacters (`~^:?*[\\`), `..`, `@{`, and `//` before invoking any git subprocess (`TAG_NAME_INVALID`).
   - Added `repo_dir.exists()` guard on `verify_tag` (`REPO_PATH_INVALID`).
   - All `git` invocations (`cat-file`, `rev-parse`, `verify-commit`, `verify-tag`) now use `_hardened_git_prefix` (`-c core.hooksPath=/dev/null -c core.fsmonitor=false`), `--end-of-options`, explicit `refs/tags/<tag>` targets, and `_build_sanitized_git_env` (minimal replaced env with `GIT_CONFIG_NOSYSTEM=1`, `GIT_CONFIG_GLOBAL=/dev/null`, `GIT_TERMINAL_PROMPT=0`, `PATH=/usr/local/bin:/usr/bin:/bin`, `LC_ALL=C`, plus temporary `HOME`/`GNUPGHOME` without inheriting `os.environ`).

## Verification Artifacts in `docs/qa/KAN-770/`
- `git-diff.patch` - Unified diff scoped strictly to `KAN-770` (against `fix/KAN-769-media-proxy-ssrf-dos`).
- `unit-test-results.txt` - Raw console output of `uv run coverage run -m pytest kanban/tests/api/test_sec_cntweb_003.py kanban/tests/repos/test_commit_signature_verifier.py kanban/tests/content/ -W error -q` and `uv run coverage report --include='kanban/repos/signature_verifier.py' --show-missing` (`0` warnings, `>=95%` coverage).
- `build-check.txt` (and `build-or-typecheck.txt`) - Raw console output of `ruff check .`, `ruff format --check .`, `mypy`, `lint-imports`, and `python -m scripts.check_no_dashes --all`.
- `ui-specialist-review.md` & `api-specialist-review.md` - `N/A - Non-UI / Non-API Internal Ticket`.
- `changed-files-manifest.txt` - SHA-256 manifest verified via `sha256sum -c`.
