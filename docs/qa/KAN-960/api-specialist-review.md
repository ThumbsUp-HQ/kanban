# API & Backend Architecture Specialist Review - KAN-960

- **Ticket:** KAN-960
- **Reviewer:** backend-architect (Native Custom Subagent)
- **Commit Audited:** `6135cdcd76262e61260b9ff32b938ea5a53a346b`
- **Verdict: APPROVED**

## 1. Security, Mirror & Verifier Architecture Audit

1. **`MirrorManager` `refs/replace/*` Exclusion & Cold-Clone Hardening (`kanban/repos/mirror.py:59-62, 240-258, 621-660, 701, 855-940`):**
   - Replaces `clone --mirror` and `+refs/*:refs/*` with `git --no-replace-objects init --bare` followed by `fetch --prune --no-tags` using explicit `_SAFE_FETCH_REFSPECS = ("+refs/heads/*:refs/heads/*", "+refs/tags/*:refs/tags/*")` (`L59-62, 863-899`), preventing `refs/replace/*` ingestion on both cold clone and subsequent fetches.
   - `_build_base_argv` (`L621-639`) passes `--no-replace-objects` before every Git subcommand and `_build_env` (`L648-660`) sets `"GIT_NO_REPLACE_OBJECTS": "1"`.
   - Warm-mirror fetches (`L855-860`) safely unlink any pre-existing `refs/replace` symlink/file before `shutil.rmtree` on directories, and cold-clone `init`/`fetch` failures or timeouts (`L875-919`) clean up partial mirror directories so subsequent runs never misclassify an uninitialized directory as warm.
   - `_validate_default_ref` (`L240-258`) rejects empty, whitespace/control-char, leading-`-`, and `refs/replace` (`refs/replace` or `refs/replace/*`, case-insensitive) values before touching disk or invoking Git.
   - Preserves `STOR-03` (`resolve_mirror_base_dir`) and passes all 11 `test_storage_and_url_contracts.py` checks unmodified (`docs/qa/KAN-960/unit-test-results.txt:415-425`).
2. **Decoupled Trusted Binary Resolution, Config Overrides & Container Parity (`kanban/repos/signature_verifier.py:53-68, 75-100, 170-218, 461-470, 659-668`, `Dockerfile:47-56, 145-154`):**
   - `_build_sanitized_git_env` (`L170-180`) sets `"GIT_NO_REPLACE_OBJECTS": "1"`, and `_hardened_git_prefix` (`L191-218`) prepends `--no-replace-objects` before the Git subcommand while overriding repo-local config via `-c credential.helper=`, `-c core.pager=cat`, `-c gpg.openpgp.program=<abs_gpg>`, `-c gpg.program=<abs_gpg>`, `-c gpg.ssh.program=<abs_ssh_keygen>`, and `-c gpg.ssh.defaultKeyCommand=`.
   - `_try_resolve_trusted_binary` (`L183-188`) resolves executables strictly from `_SANITIZED_PATH` (`/usr/local/bin:/usr/bin:/bin`) with fixed non-hijackable `/usr/bin/{gpg,ssh-keygen}` fallback for `-c` overrides so `cat-file`/`rev-parse` and SSH verification never fail when `gpg` is absent (`kanban/tests/repos/test_signature_verifier.py:678-707`), while `_verify_ssh` (`L461-470`) and `_verify_gpg` (`L659-668`) each enforce mandatory `_resolve_trusted_binary(...)` and catch `_VerifierBinaryError` to return `VERIFIER_BINARY_UNAVAILABLE`.
   - `Dockerfile` (`L47-55, 151`) installs `gpg` and `openssh-client` in `runtime-slim` Stage 3 and purges only `curl` in `standalone` Stage 5 so `/usr/bin/gpg` and `/usr/bin/ssh-keygen` resolve across all container targets (`tests/deploy/` passed in `unit-test-results.txt`).
3. **Bounded `gpg --import` & Strict LF-Split `stderr`-Only Signature Parsing (`kanban/repos/signature_verifier.py:38-51, 103-167, 488-765`):**
   - `_import_and_list_gpg_keys` (`L557-656`) executes `gpg --no-autostart --batch --yes --import` and `--with-colons --list-keys` via `_run_bounded_subprocess` (`start_new_session=True`, 15s deadline, `killpg` cleanup), requires `returncode == 0` and `>=1` valid hex fingerprint, rejects smuggled secret keys (`sec:` / `ssb:` or `"secret key"` stderr), and scrubs outputs via `scrub_text`.
   - `_split_strict_lf_lines` (`L103-112`) splits strictly on `\n` and flags internal `\r` spoofing; `_verify_ssh` (`L488-535`) and `_verify_gpg` (`L690-750`) parse `res.stderr` exclusively (never `res.stdout`), enforce `\A...\Z`-anchored `Good "git" signature` for SSH, reject all 7 GPG bad status tokens (`BADSIG`, `ERRSIG`, `REVKEYSIG`, `KEYREVOKED`, `EXPKEYSIG`, `EXPKEY`, `EXPSIG`), and require both `GOODSIG` and `VALIDSIG` matching an imported fingerprint.

## 2. Test Coverage, Static Checks & Line Bounds

- **Unit Tests & Coverage (`docs/qa/KAN-960/unit-test-results.txt:1-2, 428-438`):** `416 passed, 1 deselected in 89.59s` under `-v -W error` (`0` warnings, `0` failures, including `tests/deploy/` and `test_storage_and_url_contracts.py`) with `kanban/repos/mirror.py` at `96%` and `kanban/repos/signature_verifier.py` at `99%` (`TOTAL 97%`).
- **Build & Packet Verification (`docs/qa/KAN-960/build-check.txt:1-36`, `docs/qa/KAN-960/message-to-reality-checker.md:1-39`):** `ruff check`, `ruff format --check`, `mypy` (1928 source files), `lint-imports` (2 kept, 0 broken), and `check_no_dashes --all` all exited `0`, and every `file:Lstart-Lend` citation in `message-to-reality-checker.md` falls strictly within actual file EOF bounds.

**Verdict: APPROVED**
