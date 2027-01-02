# KAN-960 Verification Packet: Block refs/replace in MirrorManager and Harden Git SSH/GPG Signature Verifier

**Ticket:** KAN-960 (`[SEC-GITSCM-006] Block refs/replace in MirrorManager and Harden Git SSH/GPG Signature Verifier`)
**Branch:** `fix/kan960-drift` (refreshed on `2f4733a04178ca20e13b07054f8cfeb84b44a3ef`)
**Scope:** Non-UI backend security hardening (`kanban/repos/mirror.py`, `kanban/repos/signature_verifier.py`, `Dockerfile`), new and expanded unit tests (`kanban/tests/repos/test_mirror.py`, `kanban/tests/repos/test_signature_verifier.py`), and updates to 8 pre-existing test files whose stale fixtures assumed the pre-hardening 2-call `clone --mirror` flow, `stdout`-based signature parsing, or invalid armored GPG key placeholders.
**Environment & Screenshots:** Read-only QA gate environment (all evidence is self-contained on disk under `docs/qa/KAN-960/`; no shell execution required). `screenshots/ = N/A - Non-UI Ticket`.
**Specialist Review Note:** `docs/qa/KAN-960/api-specialist-review.md` is preserved intact from the prior specialist audit for fresh replacement against the final merged HEAD. `docs/qa/KAN-960/ui-specialist-review.md` records `N/A - Non-UI Ticket`.
**Protected Instance Note:** Zero destructive probes, configuration changes, or requests were sent to `k.hackedyour.info` or `192.168.1.101`. All tests executed against local hermetic `tmp_path` Git repositories, dynamically generated SSH/GPG test keys, mock runners, and an isolated `pgvector/pgvector:pg16` test database container (`COMPOSE_PROJECT_NAME=kan960drift`, torn down cleanly on exit).

## First-Step Direct Read List

Read these exact files first via `repo_read_file` (disk line counts verified at packet refresh):

1. `docs/qa/KAN-960/primary-source-excerpts.md` (239 lines) - Programmatically extracted verbatim excerpts from disk (1-indexed, `EXCERPT_MISMATCHES=0`) covering `kanban/repos/mirror.py`, `kanban/repos/signature_verifier.py`, and `Dockerfile`.
2. `docs/qa/KAN-960/unit-test-results.txt` (579 lines) - Full raw pytest `-v -W error` output (`416 passed, 1 deselected in 95.01s` (`tests/deploy/test_standalone_container.py::test_standalone_container_smoke`, `@pytest.mark.container`, excluded by `-m "not container"`), `EXIT=0` at L579) with branch coverage table (`mirror.py` 96%, `signature_verifier.py` 99%, `TOTAL 97%` at L577).
3. `docs/qa/KAN-960/build-check.txt` (44 lines) - Full raw 7/7 `make check` output (`ruff check`, `ruff format --check`, `mypy`, `lint-imports`, `check_no_dashes --all`, `check_docs_taxonomy`, `check-migrations --static-only`; every step `STEP_EXIT=0`, final `EXIT=0`).
4. `docs/qa/KAN-960/api-specialist-review.md` (29 lines) - Preserved prior `backend-architect` `APPROVED` review (to be replaced fresh against merged HEAD).
5. `docs/qa/KAN-960/ui-specialist-review.md` (1 line) - `N/A - Non-UI Ticket`.
6. `docs/qa/KAN-960/changed-files-manifest.txt` (10 lines) - SHA-256 manifest of all packet and primary source files (`sha256sum -c`, `0 FAILED`).
7. `docs/qa/KAN-960/git-diff.patch` (2224 lines) - Cumulative diff of the 13 scoped files (`Dockerfile`, `mirror.py`, `signature_verifier.py`, and 10 test files) from `6fc12e812~1` through current HEAD.

## AST-Verified Case-Level Test Mapping

All line ranges verified directly via Python `ast.parse`:

| Category | Test Case (`path::test_function_name`) | AST Lines | What It Verifies |
| --- | --- | --- | --- |
| Positive / Boundary | `kanban/tests/repos/test_mirror.py::test_is_dir_writable_success` | `L29-L32` | Writable mirror base directory check succeeds |
| Negative | `kanban/tests/repos/test_mirror.py::test_is_dir_writable_failure` | `L35-L38` | Unwritable mirror base directory check fails closed |
| Positive | `kanban/tests/repos/test_mirror.py::test_resolve_mirror_base_dir_override` | `L41-L44` | Explicit base dir override respected |
| Positive | `kanban/tests/repos/test_mirror.py::test_resolve_mirror_base_dir_kanban_repo_mirror_dir` | `L47-L53` | `KANBAN_REPO_MIRROR_DIR` env precedence |
| Positive | `kanban/tests/repos/test_mirror.py::test_resolve_mirror_base_dir_kb_data_dir` | `L56-L65` | `KB_DATA_DIR` derivation (`STOR-03`) |
| Boundary | `kanban/tests/repos/test_mirror.py::test_resolve_mirror_base_dir_unwritable_fallback` | `L68-L81` | Fallback when preferred mirror dir is unwritable |
| Positive | `kanban/tests/repos/test_mirror.py::test_mirror_manager_default_base_dir` | `L84-L89` | Default `MirrorManager` base dir initialization |
| Positive | `kanban/tests/repos/test_mirror.py::test_project_repo_binding_mirror_path_with_env` | `L96-L121` | Binding mirror path resolution with env overrides |
| Boundary | `kanban/tests/repos/test_mirror.py::test_clone_or_fetch_permission_fallback` | `L125-L169` | Permission fallback during clone/fetch |
| Negative | `kanban/tests/repos/test_mirror.py::test_clone_or_fetch_rejects_unsafe_default_ref` | `L189-L211` | Rejects empty, whitespace/control-char, leading `-`, `refs/replace`, and `REFS/REPLACE/` |
| Negative / Boundary | `kanban/tests/repos/test_mirror.py::test_cold_clone_init_and_fetch_failure_cleanup` | `L215-L291` | Cold-clone `init`/`fetch` failure and timeout remove partial mirror directory |
| Positive / Negative | `kanban/tests/repos/test_mirror.py::test_real_git_excludes_refs_replace_on_cold_clone_and_fetch` | `L295-L392` | Real Git excludes `refs/replace/*` on cold clone and purges warm-mirror dir/symlink |
| Positive / Security | `kanban/tests/repos/test_signature_verifier.py::test_real_ssh_commit_and_tag_verified_and_local_override_neutralized` | `L187-L239` | Real SSH commit/tag verification; repo-local `gpg.ssh.program`, `credential.helper`, `core.pager`, and `refs/replace` neutralized |
| Positive / Security | `kanban/tests/repos/test_signature_verifier.py::test_real_gpg_commit_and_tag_verified_and_local_override_neutralized` | `L243-L273` | Real GPG commit/tag verification; repo-local `gpg.openpgp.program` and `gpg.program` neutralized |
| Boundary | `kanban/tests/repos/test_signature_verifier.py::test_hardened_prefix_and_env_contracts` | `L276-L299` | `--no-replace-objects`, `GIT_NO_REPLACE_OBJECTS=1`, sanitized `PATH`, config override invariants |
| Negative | `kanban/tests/repos/test_signature_verifier.py::test_ssh_exit_zero_without_good_signature_and_stdout_spoof_rejected` | `L303-L380` | SSH exit 0 without `Good "git" signature`, `stdout` spoofing, and CR spoofing rejected |
| Negative | `kanban/tests/repos/test_signature_verifier.py::test_gpg_bad_status_tokens_and_stdout_spoof_rejected` | `L388-L425` | All 7 GPG bad status tokens (`EXPKEYSIG`, `KEYREVOKED`, `EXPKEY`, `EXPSIG`, `REVKEYSIG`, `BADSIG`, `ERRSIG`) rejected |
| Negative | `kanban/tests/repos/test_signature_verifier.py::test_gpg_stdout_spoof_and_fingerprint_mismatch_rejected` | `L429-L523` | GPG `stdout` spoofing, CR spoofing, and `VALIDSIG` fingerprint mismatch rejected |
| Negative / Boundary | `kanban/tests/repos/test_signature_verifier.py::test_gpg_import_failures_timeouts_and_empty_keyring` | `L527-L598` | Failed/timed-out `gpg --import` and empty keyring fail closed |
| Negative / Security | `kanban/tests/repos/test_signature_verifier.py::test_gpg_secret_key_smuggling_rejected_and_no_autostart` | `L602-L650` | Secret key smuggling rejected with `--no-autostart` |
| Boundary / Negative | `kanban/tests/repos/test_signature_verifier.py::test_resolve_trusted_binary_and_bounded_subprocess_boundaries` | `L654-L754` | Decoupled SSH success when `gpg` is absent, fixed `/usr/bin/*` fallback, per-scheme `VERIFIER_BINARY_UNAVAILABLE` |

## Additional Test Fixtures & Contracts Verified

- Updated stale pre-audit test fixtures included in `docs/qa/KAN-960/unit-test-results.txt`:
  - `kanban/tests/repos/test_mirror_manager.py`
  - `kanban/tests/api/test_sec_cntweb_003.py`
  - `kanban/tests/api/test_sec_cntweb_005.py`
  - `kanban/tests/api/test_sec_cntweb_006.py`
  - `kanban/tests/api/test_sec_cntweb_007.py`
  - `kanban/tests/repos/test_repo_bindings_api.py`
  - `kanban/tests/repos/test_commit_signature_verifier.py`
  - `kanban/tests/security/test_codeql_remediation_parsers_and_ops.py`
- Contract suite: `kanban/tests/contracts/test_storage_and_url_contracts.py` passed 11/11 (`STOR-03` green).

## Security Invariants Summary

1. **Mirror `refs/replace` & Option Injection Defense:** `MirrorManager` initializes cold mirrors via `git --no-replace-objects init --bare` followed by `fetch --prune --no-tags -- <url> +refs/heads/*:refs/heads/* +refs/tags/*:refs/tags/*`, sets `GIT_NO_REPLACE_OBJECTS=1`, purges any pre-existing `refs/replace` directory or symlink on warm fetch, cleans up partial directories when cold-clone `init` or `fetch` fails/times out, and rejects invalid/replace/option-like `default_ref` values before touching disk or invoking Git.
2. **Verifier Config Override, Decoupled Binaries & Container Support:** `CommitSignatureVerifier` sets `GIT_NO_REPLACE_OBJECTS=1`, passes `--no-replace-objects` before the Git subcommand, resolves `gpg` and `ssh-keygen` lazily from `_SANITIZED_PATH` (`/usr/local/bin:/usr/bin:/bin`) with fixed non-hijackable `/usr/bin/{gpg,ssh-keygen}` fallback in `_hardened_git_prefix` so `cat-file`/`rev-parse` and SSH verification work independently of `gpg` availability, enforces mandatory per-scheme binary checks inside `_verify_ssh` and `_verify_gpg` (returning `VERIFIER_BINARY_UNAVAILABLE`), and overrides `gpg.openpgp.program`, `gpg.program`, `gpg.ssh.program`, `gpg.ssh.defaultKeyCommand=`, `credential.helper=`, and `core.pager=cat`. `Dockerfile` installs `gpg` and `openssh-client` in `runtime-slim` Stage 3 and purges only `curl` (preserving `gpg`) in `standalone` Stage 5.
3. **Strict GPG/SSH Verification & Bounded Key Import:** `gpg --import` and `gpg --list-keys --with-colons` execute via `_run_bounded_subprocess` with `--no-autostart`, `start_new_session=True`, hard 15s timeouts, and `killpg` cleanup; non-zero import exits, empty keyrings, and smuggled secret keys fail closed with scrubbed output. Status parsing splits strictly on LF (rejecting internal CR spoofing), reads `stderr` only (never `stdout`), matches `\A...\Z` line patterns, rejects bad status tokens, requires `Good "git" signature` for SSH, and requires both `GOODSIG` and `VALIDSIG` matching an imported key/subkey fingerprint for GPG.
