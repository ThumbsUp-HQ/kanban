# Security & CI/CD Specialist Audit: KAN-973 (`[SEC-CICD-002]` Harden `upload_dash_log.sh` and `run_and_log.sh` Against Symlinks, Log Wipes, and Token Leaks)

- **Branch Commit Audited**: `c283c60504989b51701eb3ad9791e9f2e98d607 (feat/KAN-973 pre-merge head; target-file SHA-256 digests anchored in docs/qa/KAN-973/changed-files-manifest.txt)`
- **Reviewer**: Security Engineer (Native Read-Only Subagent)
- **Verdict**: `APPROVED`

## 1. Security Invariants Verified

1. **Symlink, Traversal & Descriptor-Bound `0600` File Safety (`scripts/ci/run_and_log.sh:29-189`, `scripts/ci/upload_dash_log.sh:61-237`)**:
   - `_validate_log_dir` in both scripts rejects empty paths, control characters (`[[:cntrl:]]`), root `/`, `..` traversal segments, symlinked parent or leaf directory components (`-L`), and non-directory targets with exit status `64`.
   - `run_and_log.sh` refuses symlink and non-regular `$log_file` / `$exit_file` targets prior to executing the wrapped command, then opens `$log_dir` via `os.O_RDONLY | os.O_DIRECTORY | os.O_NOFOLLOW` and opens `$logname.log` and `$logname.exit` via `os.O_WRONLY | os.O_CREAT | os.O_TRUNC | os.O_NOFOLLOW` (`dir_fd=dfd`, `0o600` + explicit `os.fchmod(fd, 0o600)` + `stat.S_ISREG`), isolating `umask 077` inside subshells so the wrapped command's `umask` is preserved (`0022` verified).
   - `upload_dash_log.sh` skips symlink/non-regular `*.log` candidates during globbing (`L147-L154`) and re-verifies both `*.log` and `*.exit` at read time using `os.O_RDONLY | os.O_NOFOLLOW` + `stat.S_ISREG(os.fstat(fd).st_mode)` (`L186-L237`), closing post-glob TOCTOU windows and bounding single-log reads to `32 MiB`.
2. **Lock Directory Ownership/Mode Hardening, Trap Cleanup & Container Privileges (`scripts/ci/upload_dash_log.sh:27-59, 417-550`)**:
   - `_verify_lock_dir` enforces non-traversal, non-symlink directory checks on all lock paths, creates missing directories under `umask 077` (`0700`), and enforces strict `st_uid == os.getuid()` and `(st_mode & 0o022) == 0` checks on the `${TMPDIR:-/tmp}/kanban-ci-locks` fallback (`strict_mode="1"`), plus rejects symlink/non-regular lock files before acquiring `flock`.
   - `EXIT`, `INT` (`130`), and `TERM` (`143`) traps in both the top-level script and `_run_with_local_flock` subshell deterministically clean up `_DASH_BODY_FILE`, `_DASH_GET_FILE`, `_DASH_CURL_CFG`, `_DASH_TMP_FIFO`, and FIFO descriptor `8`.
   - `_run_with_docker_flock` runs the SHA-256-pinned `LOCK_IMAGE` with `--security-opt=no-new-privileges:true --cap-drop=ALL`, checks `[[ ! -L "/locks/$1" ]]` inside the container, and aborts fail-closed without uploading if lock acquisition times out or fails.
3. **Strict `.exit` Validation, Secret Scrubbing & `DOCKERHUB_USERNAME` Slug Preservation (`scripts/ci/upload_dash_log.sh:226-331`)**:
   - `.exit` reads are capped to `16` ASCII bytes and validated strictly against `re.fullmatch(r"(?:[0-9]{1,3}|\?)", candidate)` (`^[0-9]{1,3}$|^\?$`), defaulting to `?` on missing, symlinked, non-regular, non-ASCII, or malformed files.
   - `_scrub_and_append_one_log` scrubs multi-line PEM private keys, `KANBAN_DB_PASSWORD` and all CI/runtime secret environment variables across raw, whitespace-normalized, `\n`-escaped, JSON-escaped, URL-encoded (upper/lower hex and `quote_plus`), and standard/URL-safe Base64 (padded, unpadded, and URL-encoded) representations, `Bearer` (`\s+` and `%20`), `Authorization: Basic`, and all `kb_(?:pat|eat|agt|runner|adm|doc|setup|del|rnr_enroll)_[A-Za-z0-9_-]{8,}` tokens while excluding `DOCKERHUB_USERNAME` so public container repository slugs remain intact.
4. **Fail-Closed Prior-Log Append & Workflow Isolation (`scripts/ci/upload_dash_log.sh:117-137, 335-415`, `.forgejo/workflows/release.yml:17-20`)**:
   - Escapes both `\` and `"` when writing `0600` `_DASH_CURL_CFG` and keeps TLS verification and `--max-redirs 0` enforced.
   - Starts a fresh log strictly on verified HTTP `404` and appends strictly on verified HTTP `200` with UTF-8 JSON `dict` containing `isinstance(payload.get("log"), str)` within the `16 MiB` ceiling (`--max-filesize 16777216` + `fh.read(max_bytes + 1)`). Aborts fail-closed without POSTing on curl errors, `401`/`403`/`429`/`5xx` statuses, malformed JSON, non-`str` `"log"`, or oversized payloads, and removes the prior-log `"Forgejo/Gitea logs are not natively available"` substring wipe.
   - Pins `CI_WORKFLOW_ID: release.yml` in `.forgejo/workflows/release.yml:20` (leaving `.forgejo/workflows/ci.yml` untouched) and preserves the exact `"Notice: DASH_TOKEN or DASH_ENDPOINT missing; skipping Dash upload"` skip contract.

## 2. Test, Static Gate & Citation Verification

- **Automated Tests (`docs/qa/KAN-973/unit-test-results.txt`)**: Pure unfiltered `uv run pytest scripts/tests/test_upload_dash_log.py scripts/tests/test_run_and_log.py kanban/tests/ci/test_github_workflows.py -q -W error` passed (`37 passed in 10.19s`, `0` warnings, dynamic runtime token construction with zero raw synthetic secret literals).
- **Static & Lint Gates (`docs/qa/KAN-973/build-check.txt`)**: `bash -n`, `koalaman/shellcheck:v0.9.0`, SHA-pinned `rhysd/actionlint`, `uv run ruff check .`, `uv run ruff format --check .`, and `uv run python -m scripts.check_no_dashes --all` all exited `0`.
- **Turn-1 Citations (`docs/qa/KAN-973/message-to-reality-checker.md`)**: `346 <= 380` lines across `release.yml` (`L17-L20` of `452`), `run_and_log.sh` (`L78-L190` of `190`), and `upload_dash_log.sh` (`L232-L334`, `L335-L416`, `L508-L551` of `551`), all within exact `wc -l` bounds.

**Final Security Verdict**: `APPROVED`
