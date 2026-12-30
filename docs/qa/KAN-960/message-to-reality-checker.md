# KAN-960 Verification Packet: Block refs/replace in MirrorManager and Harden Git SSH/GPG Signature Verifier

**Ticket:** KAN-960 (`[SEC-GITSCM-006] Block refs/replace in MirrorManager and Harden Git SSH/GPG Signature Verifier`)
**Branch:** `feat/KAN-960`
**Scope:** Non-UI backend security hardening (`kanban/repos/mirror.py`, `kanban/repos/signature_verifier.py`), new and expanded unit tests (`test_mirror.py`, `test_signature_verifier.py`), and updates to 8 pre-existing test files whose stale fixtures assumed the pre-hardening 2-call `clone --mirror` flow, `stdout`-based signature parsing, or invalid armored GPG key placeholders.
**Protected Instance Note:** Zero destructive probes, configuration changes, or requests were sent to `k.hackedyour.info` or `192.168.1.101`. All tests executed against local hermetic `tmp_path` Git repositories, dynamically generated SSH/GPG test keys, and mock runners.

## Turn-1 Primary Source Files

| File | Lines | Purpose |
| --- | --- | --- |
| `kanban/repos/mirror.py` | `L58-L65, L239-L260, L618-L658, L700-L710, L850-L945` | Explicit safe fetch refspecs, `_validate_default_ref`, `--no-replace-objects`, `GIT_NO_REPLACE_OBJECTS=1`, warm-mirror `refs/replace` purge, cold-clone `git init --bare` + safe `fetch` with partial-dir cleanup |
| `kanban/repos/signature_verifier.py` | `L37-L199, L490-L545, L546-L735` | Strict `\A...\Z` regexes, `_resolve_trusted_binary`, `_split_strict_lf_lines`, `_parse_gpg_fingerprints`, `_contains_gpg_secret_key`, `_run_bounded_subprocess`, `--no-replace-objects`, explicit absolute-path `gpg`/`ssh-keygen` CLI overrides + `gpg.ssh.defaultKeyCommand=`, `--no-autostart`, bounded `gpg --import` + `VALIDSIG` fingerprint match, strict LF-split `stderr`-only parsing |
| `docs/qa/KAN-960/unit-test-results.txt` | `L1-L2, L212-L222` | Raw pytest command header, branch coverage table (`mirror.py` 96%, `signature_verifier.py` 99%, TOTAL 97%), `200 passed in 85.35s`, `EXIT=0` |
| `docs/qa/KAN-960/build-check.txt` | `L1-L36` | Full raw `ruff check .`, `ruff format --check .`, `mypy`, `lint-imports`, and `scripts.check_no_dashes --all` (`EXIT=0` on all 5 checks) |
| `docs/qa/KAN-960/ui-specialist-review.md` | `L1-L1` | `N/A - Non-UI Ticket` |

## Additional Proof Artifacts

- `kanban/tests/repos/test_mirror.py` (392 lines): tests safe fetch refspecs, `default_ref` rejection (`-`, `refs/replace`, `REFS/REPLACE/`, whitespace/control chars), cold-clone init/fetch failure & timeout cleanup, warm-mirror `refs/replace` dir & symlink purge, and real Git `refs/replace/*` exclusion on cold clone and fetch.
- `kanban/tests/repos/test_signature_verifier.py` (704 lines): tests real SSH and GPG signed commits/tags, repo-local `gpg.ssh.program` / `gpg.openpgp.program` / `gpg.program` / `credential.helper` / `core.pager` neutralization with canary scripts, real `refs/replace` neutralization, SSH exit 0 without `Good "git" signature` rejection, `stdout` spoofing rejection, internal CR spoofing rejection, all 7 GPG bad status tokens (`EXPKEYSIG`, `KEYREVOKED`, `EXPKEY`, `EXPSIG`, `REVKEYSIG`, `BADSIG`, `ERRSIG`), `VALIDSIG` fingerprint mismatch rejection, failed/timed-out `gpg --import` and empty keyring rejection, secret key smuggling rejection with `--no-autostart`, and `VERIFIER_BINARY_UNAVAILABLE` fail-closed boundaries.
- Updated stale pre-audit test fixtures (approved on board #99):
  - `kanban/tests/repos/test_mirror_manager.py`
  - `kanban/tests/api/test_sec_cntweb_005.py`
  - `kanban/tests/api/test_sec_cntweb_006.py`
  - `kanban/tests/api/test_sec_cntweb_007.py`
  - `kanban/tests/repos/test_repo_bindings_api.py`
  - `kanban/tests/repos/test_commit_signature_verifier.py`
  - `kanban/tests/api/test_sec_cntweb_003.py`
  - `kanban/tests/security/test_codeql_remediation_parsers_and_ops.py`
- Contract verification: `kanban/tests/contracts/test_storage_and_url_contracts.py` passed 11/11 unmodified (`STOR-03` green).
- Full commit-scoped diff: `docs/qa/KAN-960/git-diff.patch` (`git diff -U1 main..HEAD -- . ':!docs/qa'`).

## Security Invariants Summary

1. **Mirror `refs/replace` & Option Injection Defense:** `MirrorManager` initializes cold mirrors via `git --no-replace-objects init --bare` followed by `fetch --prune --no-tags -- <url> +refs/heads/*:refs/heads/* +refs/tags/*:refs/tags/*`, sets `GIT_NO_REPLACE_OBJECTS=1`, purges any pre-existing `refs/replace` directory or symlink on warm fetch, cleans up partial directories when cold-clone `init` or `fetch` fails/times out, and rejects invalid/replace/option-like `default_ref` values before touching disk or invoking Git.
2. **Verifier Config Override & `refs/replace` Neutralization:** `CommitSignatureVerifier` sets `GIT_NO_REPLACE_OBJECTS=1`, passes `--no-replace-objects` before the Git subcommand, resolves `gpg` and `ssh-keygen` lazily from `_SANITIZED_PATH` (`/usr/local/bin:/usr/bin:/bin`) with trusted prefix and executability checks (failing closed with `VERIFIER_BINARY_UNAVAILABLE`), and overrides `gpg.openpgp.program`, `gpg.program`, `gpg.ssh.program`, `gpg.ssh.defaultKeyCommand=`, `credential.helper=`, and `core.pager=cat`.
3. **Strict GPG/SSH Verification & Bounded Key Import:** `gpg --import` and `gpg --list-keys --with-colons` execute via `_run_bounded_subprocess` with `--no-autostart`, `start_new_session=True`, hard 15s timeouts, and `killpg` cleanup; non-zero import exits, empty keyrings, and smuggled secret keys fail closed with scrubbed output. Status parsing splits strictly on LF (rejecting internal CR spoofing), reads `stderr` only (never `stdout`), matches `\A...\Z` line patterns, rejects bad status tokens, requires `Good "git" signature` for SSH, and requires both `GOODSIG` and `VALIDSIG` matching an imported key/subkey fingerprint for GPG.
