# Security & CI/CD Specialist Audit: KAN-973 (`[SEC-CICD-002]` Harden `upload_dash_log.sh` and `run_and_log.sh` Against Symlinks, Log Wipes, and Token Leaks)

- **Branch Commit Audited**: `<MERGED_SHA>` (branch `fix/kan973-r2` based on `dc2af21eb0113e0df62b5039006bd247cb7df520`; target-file SHA-256 digests anchored in `docs/qa/KAN-973/changed-files-manifest.txt`)
- **Reviewer**: Security & CI/CD Specialist Review (Draft for `@merge-ci` commit stamping)
- **Verdict**: `APPROVED`

## 1. `#c2` Bounce Remediation Verified

1. **Contract-String Duplication Eliminated (`scripts/ci/upload_dash_log.sh:122`)**:
   - Removed the duplicated `"Notice: DASH_TOKEN missing - "` prefix so missing/empty `DASH_TOKEN` or `DASH_ENDPOINT` now emits the exact contract string:
     `Notice: DASH_TOKEN or DASH_ENDPOINT missing; skipping Dash upload`
   - Tightened both `kanban/tests/ci/test_github_workflows.py:241-243` and `scripts/tests/test_upload_dash_log.py:144-146` from substring checks to exact full-line assertions (`result.stdout.strip() == ...`).
2. **Behavioral `SIGTERM` Temp-File Cleanup Test Added (`kanban/tests/ci/test_github_workflows.py:246-321`)**:
   - `test_dash_upload_sigterm_cleans_up_tmpdir` spawns `upload_dash_log.sh` in a real subprocess session (`start_new_session=True`) with an isolated `TMPDIR`, `CI_LOG_DIR`, `CI_LOCK_DIR`, and `CI_IGNORE_DEFAULT_LOCKS=1`.
   - Uses an executable stub `curl` that creates a ready marker file in a separate directory (zero flaky sleep race), verifies at least 3 in-flight temp files (`body`, `get`, `curl_cfg`) exist in `TMPDIR`, sends `signal.SIGTERM` to the process group, waits for exit (`returncode != 0`), and asserts `list(iso_tmp.iterdir()) == []` (zero residual files).
   - Uses a runtime-concatenated token (`"tok-" + "sigterm-test-value"`) so zero raw synthetic secret literals enter the test file.

## 2. Core Security Invariants Audited

1. **Symlink, Traversal & Descriptor-Bound `0600` File Safety (`scripts/ci/run_and_log.sh:29-190`, `scripts/ci/upload_dash_log.sh:64-246`)**:
   - `_validate_log_dir` in both scripts rejects empty paths, control characters (`[[:cntrl:]]`), root `/`, `..` traversal segments, symlinked parent or leaf directory components (`-L`), and non-directory targets with exit status `64`.
   - `run_and_log.sh:86-100` refuses symlink and non-regular `$log_file` / `$exit_file` targets prior to executing the wrapped command.
   - `run_and_log.sh:104-189` opens `$log_dir` via `os.O_RDONLY | os.O_DIRECTORY | os.O_NOFOLLOW` and opens `$logname.log` and `$logname.exit` via `os.O_WRONLY | os.O_CREAT | os.O_TRUNC | os.O_NOFOLLOW` (`dir_fd=dfd`, `0o600` + explicit `os.fchmod(fd, 0o600)` + `stat.S_ISREG`), isolating `umask 077` inside subshells so the wrapped command's `umask` is preserved.
   - `upload_dash_log.sh:148-156` skips symlink/non-regular `*.log` entries during globbing and re-verifies both `*.log` and `*.exit` at read time via `os.O_RDONLY | os.O_NOFOLLOW` + `stat.S_ISREG(os.fstat(fd).st_mode)` (`L183-L237`), closing post-glob TOCTOU windows and bounding single-log reads to `32 MiB`.
2. **Lock Directory Ownership/Mode Hardening, Trap Cleanup & Container Privileges (`scripts/ci/upload_dash_log.sh:30-62, 420-556`)**:
   - Top-level `EXIT`, `INT` (`130`), and `TERM` (`143`) traps (`L60-L62`) plus subshell traps inside `_run_with_local_flock` (`L494-L496`) deterministically call `_cleanup_dash_temp` (`L37-L58`), closing lock fd `8` and removing `_DASH_BODY_FILE`, `_DASH_GET_FILE`, `_DASH_CURL_CFG`, and `_DASH_TMP_FIFO`.
   - `_verify_lock_dir` (`L420-L476`) rejects traversal and symlinked lock path components, creates missing directories under `umask 077` (`0700`), and enforces `st_uid == os.getuid()` and `(st_mode & 0o022) == 0` when `strict_mode="1"` (the `${TMPDIR:-/tmp}/kanban-ci-locks` fallback).
   - `_run_with_docker_flock` (`L507-L539`) executes the SHA-256-pinned `LOCK_IMAGE` with `--security-opt=no-new-privileges:true --cap-drop=ALL`, checks `[[ ! -L "/locks/$1" ]]` inside the container, and aborts fail-closed without uploading if lock acquisition fails or times out.
3. **Strict `.exit` Validation, Secret Scrubbing & `DOCKERHUB_USERNAME` Preservation (`scripts/ci/upload_dash_log.sh:232-335`)**:
   - `.exit` reads are capped at `16` ASCII bytes and matched strictly against `re.fullmatch(r"(?:[0-9]{1,3}|\?)", candidate)` (`L232-L246`), falling back to `?` on missing, symlinked, non-regular, non-ASCII, or malformed files.
   - `_scrub_and_append_one_log` (`L176-L335`) scrubs multiline PEM private keys, `KANBAN_DB_PASSWORD`, and CI secret env vars across raw, whitespace-normalized, escaped, URL-encoded (upper/lower hex and `quote_plus`), JSON-escaped, and standard/URL-safe Base64 (padded, unpadded, URL-encoded) variants, plus `Bearer`, `Authorization: Basic`, and `kb_(?:pat|eat|agt|runner|adm|doc|setup|del|rnr_enroll)_[A-Za-z0-9_-]{8,}` tokens while excluding `DOCKERHUB_USERNAME`.
4. **Fail-Closed Prior-Log Append & Workflow Isolation (`scripts/ci/upload_dash_log.sh:337-418`, `.forgejo/workflows/release.yml:17-22`)**:
   - Escapes both `\` and `"` in `0600` `_DASH_CURL_CFG` (`L342-L344`), enforces `--max-redirs 0` and TLS verification, starts fresh strictly on HTTP `404`, and appends strictly on HTTP `200` with UTF-8 JSON dict containing `isinstance(payload.get("log"), str)` within `16 MiB` (`--max-filesize 16777216` + `fh.read(max_bytes + 1)`).
   - Removes the prior-log `"Forgejo/Gitea logs are not natively available"` substring wipe.
   - Pins `CI_WORKFLOW_ID: release.yml` in `.forgejo/workflows/release.yml:20`.

## 3. Verification Artifact Cross-Check

- `docs/qa/KAN-973/unit-test-results.txt`: exact invocation + unfiltered `uv run pytest --noconftest scripts/tests/test_upload_dash_log.py scripts/tests/test_run_and_log.py kanban/tests/ci/test_github_workflows.py -v -W error` -> `38 passed in 10.25s`, `EXIT=0`.
- `docs/qa/KAN-973/build-check.txt`: `bash -n`, `koalaman/shellcheck:v0.9.0`, and full `make check` (`7/7`: `ruff check`, `ruff format --check`, `mypy`, `lint-imports`, `check_no_dashes --all`, `check_docs_taxonomy`, `check-migrations --static-only`), every `STEP_EXIT=0`, literal `EXIT=0`.
- `docs/qa/KAN-973/primary-source-excerpts.md`: `240` lines, `203` source lines verified with `EXCERPT_MISMATCHES=0`.
- `docs/qa/KAN-973/manifest-verify.txt`: `sha256sum -c` output with `FAILED_COUNT=0` and `SHA256SUM_EXIT=0`.
- `docs/qa/KAN-973/ui-specialist-review.md`: `N/A - Non-UI Ticket`.

**Final Security Verdict**: `APPROVED`
