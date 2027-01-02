# Security & CI/CD Specialist Audit: KAN-973 (`[SEC-CICD-002]` Harden `upload_dash_log.sh` and `run_and_log.sh` Against Symlinks, Log Wipes, and Token Leaks)

- **Reviewed Code Commit**: `7a913ef76` (Note: the immediately following chore(qa) commit modifies ONLY docs/qa/* proof files and zero production/test files; verified via git diff --stat 7a913ef76..HEAD -- ':!docs/qa/' being empty.)
- **Reviewer**: Security & CI/CD Specialist Review (Draft for `@merge-ci` commit stamping)
- **Verdict**: `APPROVED`

## 1. `#c2` & `#r3` Security Remediation Verified

1. **Contract-String Duplication Eliminated (`scripts/ci/upload_dash_log.sh:144`)**:
   - Removed the duplicated `"Notice: DASH_TOKEN missing - "` prefix so missing/empty `DASH_TOKEN` or `DASH_ENDPOINT` emits the exact contract string:
     `Notice: DASH_TOKEN or DASH_ENDPOINT missing; skipping Dash upload`
   - Tightened both `kanban/tests/ci/test_github_workflows.py:241-243` (referencing `DASH_NOTICE` at `L63`) and `scripts/tests/test_upload_dash_log.py:144-146` to exact full-line assertions (`result.stdout.strip() == ...`).
2. **Immediate `SIGTERM` Trap Delivery via Backgrounded `curl` & Child PID Cleanup (`scripts/ci/upload_dash_log.sh:35-84, 360-384, 439-453, 546-579`)**:
   - Eliminated the Bash foreground-`curl` and `_run_with_local_flock` subshell signal deferral vulnerabilities where `TERM` traps waited up to `20-60s` while plaintext `DASH_TOKEN` remained in `_DASH_CURL_CFG` on disk.
   - `_run_with_local_flock` (`L517-L545`) now acquires fd `9` in the main shell (`_DASH_LOCK_FD9_OPEN=1`), cleaned up deterministically in `_cleanup_dash_temp`.
   - Both GET (`L371-L380`, writing status to `0600` `_DASH_HTTP_CODE_FILE` instead of a command substitution subshell) and POST (`L442-L448`) run `curl` in the background, record `_DASH_CURL_PID=$!`, and block on `wait "${_DASH_CURL_PID}"`.
   - `_run_with_docker_flock` (`L546-L579`) tracks `_DASH_LOCK_PID=$!` (`L558`) at module scope (cleared after `wait` at `L567` and `L577`).
   - `_cleanup_dash_temp` (`L41-L80`) sends `kill -TERM` and reaps live `_DASH_CURL_PID` and `_DASH_LOCK_PID` before closing fds `8`/`9` and unlinking `_DASH_BODY_FILE`, `_DASH_GET_FILE`, `_DASH_CURL_CFG`, `_DASH_HTTP_CODE_FILE`, and `_DASH_TMP_FIFO`.
3. **Behavioral Single-PID `SIGTERM` Test (`kanban/tests/ci/test_github_workflows.py:246-330`)**:
   - Spawns `upload_dash_log.sh` in a real subprocess session with isolated `TMPDIR`, `CI_LOG_DIR`, `CI_LOCK_DIR`, and `CI_IGNORE_DEFAULT_LOCKS=1`.
   - Uses an executable stub `curl` writing a ready marker file (zero flaky sleep race), asserts at least 4 in-flight temp files exist in `TMPDIR` including exactly 1 file containing `Authorization: Bearer <runtime_token>`, sends **single-PID `proc.terminate()`** (not `os.killpg`), asserts **`proc.returncode == 143`**, and asserts `list(iso_tmp.iterdir()) == []`.

## 2. Core Security Invariants Audited

1. **Symlink, Traversal & Descriptor-Bound `0600` File Safety (`scripts/ci/run_and_log.sh:29-190`, `scripts/ci/upload_dash_log.sh:86-269`)**:
   - `_validate_log_dir` in both scripts rejects empty paths, control characters (`[[:cntrl:]]`), root `/`, `..` traversal segments, symlinked parent or leaf directory components (`-L`), and non-directory targets with exit status `64`.
   - `run_and_log.sh:86-100` refuses symlink and non-regular `$log_file` / `$exit_file` targets prior to executing the wrapped command.
   - `run_and_log.sh:104-189` opens `$log_dir` via `os.O_RDONLY | os.O_DIRECTORY | os.O_NOFOLLOW` and opens `$logname.log` and `$logname.exit` via `os.O_WRONLY | os.O_CREAT | os.O_TRUNC | os.O_NOFOLLOW` (`dir_fd=dfd`, `0o600` + explicit `os.fchmod(fd, 0o600)` + `stat.S_ISREG`), isolating `umask 077` inside subshells so the wrapped command's `umask` is preserved.
   - `upload_dash_log.sh:172-180` skips symlink/non-regular `*.log` entries during globbing and re-verifies both `*.log` and `*.exit` at read time via `_open_regular_nofollow` (`L210`) using `os.O_RDONLY | os.O_NOFOLLOW` + `stat.S_ISREG(os.fstat(fd).st_mode)` (`L201-L269`), closing post-glob TOCTOU windows and bounding single-log reads to `32 MiB`.
2. **Lock Directory Ownership/Mode Hardening & Container Privileges (`scripts/ci/upload_dash_log.sh:455-579`)**:
   - `_verify_lock_dir` (`L455-L515`) rejects traversal and symlinked lock path components, creates missing directories under `umask 077` (`0700`), and enforces `st_uid == os.getuid()` and `(st_mode & 0o022) == 0` when `strict_mode="1"`.
   - `_run_with_docker_flock` (`L546-L579`) executes the SHA-256-pinned `LOCK_IMAGE` with `--security-opt=no-new-privileges:true --cap-drop=ALL`, checks `[[ ! -L "/locks/$1" ]]` inside the container, and aborts fail-closed without uploading if lock acquisition fails or times out.
3. **Strict `.exit` Validation, Secret Scrubbing & `DOCKERHUB_USERNAME` Preservation (`scripts/ci/upload_dash_log.sh:251-358`)**:
   - `.exit` reads (`raw_exit` at `L259`) are capped at `16` ASCII bytes and matched strictly against `re.fullmatch(r"(?:[0-9]{1,3}|\?)", candidate)` (`L268`, assigning `exit_code = candidate` at `L269`).
   - `_scrub_and_append_one_log` (`L201-L358`) scrubs multiline PEM private keys, `KANBAN_DB_PASSWORD`, and CI secret env vars across raw, whitespace-normalized, escaped, URL-encoded (upper/lower hex and `quote_plus`), JSON-escaped, and standard/URL-safe Base64 (padded, unpadded, URL-encoded) variants, plus `Bearer`, `Authorization: Basic`, and `kb_(?:pat|eat|agt|runner|adm|doc|setup|del|rnr_enroll)_[A-Za-z0-9_-]{8,}` tokens while excluding `DOCKERHUB_USERNAME`.
4. **Fail-Closed Prior-Log Append & Workflow Isolation (`scripts/ci/upload_dash_log.sh:360-453`, `.forgejo/workflows/release.yml:17-22`)**:
   - Escapes both `\` and `"` in `0600` `_DASH_CURL_CFG` (`escaped_token` at `L366-L367`), enforces `--max-redirs 0` and TLS verification, starts fresh strictly on HTTP `404`, and appends strictly on HTTP `200` with UTF-8 JSON dict containing `isinstance(payload.get("log"), str)` within `16 MiB` (`--max-filesize 16777216` + `fh.read(max_bytes + 1)`).
   - Removes the prior-log `"Forgejo/Gitea logs are not natively available"` substring wipe.
   - Pins `CI_WORKFLOW_ID: release.yml` in `.forgejo/workflows/release.yml:20`.

## 3. Verification Artifact Cross-Check

- `docs/qa/KAN-973/unit-test-results.txt`: exact invocation + unfiltered `uv run pytest --noconftest scripts/tests/test_upload_dash_log.py scripts/tests/test_run_and_log.py kanban/tests/ci/test_github_workflows.py -v -W error` -> `38 passed`, `EXIT=0`.
- `docs/qa/KAN-973/build-check.txt`: `bash -n`, `koalaman/shellcheck:v0.9.0`, and full `make check` (`7/7`), every `STEP_EXIT=0`, literal `EXIT=0`.
- `docs/qa/KAN-973/primary-source-excerpts.md`: `216` lines, `179` source lines verified with `EXCERPT_MISMATCHES=0`.
- `docs/qa/KAN-973/manifest-verify.txt`: `sha256sum -c` output with `FAILED_COUNT=0` and `SHA256SUM_EXIT=0`.
- `docs/qa/KAN-973/ui-specialist-review.md`: `N/A - Non-UI Ticket`.

**Final Security Verdict**: `APPROVED`
