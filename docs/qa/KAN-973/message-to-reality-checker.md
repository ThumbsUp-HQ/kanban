# KAN-973 Verification Packet (SEC-CICD-002)

Ticket: `KAN-973` (`[SEC-CICD-002] Harden upload_dash_log.sh and run_and_log.sh Against Symlinks, Log Wipes, and Token Leaks`)
Branch: `feat/KAN-973` (forked from `630b52503`)

## Turn-1 Primary Source Files

- `.forgejo/workflows/release.yml` (L17-L20)
- `scripts/ci/run_and_log.sh` (L78-L190)
- `scripts/ci/upload_dash_log.sh` (L232-L334)
- `scripts/ci/upload_dash_log.sh` (L335-L416)
- `scripts/ci/upload_dash_log.sh` (L508-L551)

Turn-1 line total: `346` lines (`<= 380`).

## Summary of Changes

1. **Symlink Refusal, Traversal Validation, and Safe Temp Cleanup (`scripts/ci/run_and_log.sh`, `scripts/ci/upload_dash_log.sh`):**
   - Added `_validate_log_dir` in both scripts (`run_and_log.sh:29-76`, `upload_dash_log.sh:61-108`) rejecting empty paths, control characters, root `/`, `..` traversal segments, symlinked parent or leaf components, and non-directory targets (exit `64`).
   - In `run_and_log.sh` (`L86-L189`), refused symlinks and non-regular files on `$log_file` and `$exit_file` before executing the wrapped command, and wrote both atomically via `os.O_DIRECTORY | os.O_NOFOLLOW` + `os.O_NOFOLLOW` with `umask 077` and `os.fchmod(fd, 0o600)` without altering the wrapped command's `umask`.
   - In `upload_dash_log.sh`, skipped symlinks and non-regular files for `*.log` (`L148-L155`) and reopened both `*.log` and `*.exit` via `os.O_RDONLY | os.O_NOFOLLOW` + `S_ISREG` (`L183-L237`).
   - Added script-level globals and `EXIT`/`INT`/`TERM` traps (`upload_dash_log.sh:27-59`, plus subshell traps at `L491-L493`) guaranteeing cleanup of `_DASH_BODY_FILE`, `_DASH_GET_FILE`, `_DASH_CURL_CFG`, `_DASH_TMP_FIFO`, and lock fd `8`.
2. **Strict `.exit` Validation, Secret Scrubbing, and Fail-Closed Dash Appends (`scripts/ci/upload_dash_log.sh`):**
   - Validated `.exit` contents (`<= 16` ASCII bytes, trimmed) strictly against `^(?:[0-9]{1,3}|\?)$` (`L226-L240`), emitting `?` on missing, symlinked, non-regular, non-ASCII, or malformed files.
   - Extended `_scrub_and_append_one_log` (`L243-L327`) to redact `kb_(?:pat|eat|agt|runner|adm|doc|setup|del|rnr_enroll)_`, `KANBAN_DB_PASSWORD`, `Authorization: Basic`, `bearer%20`, URL-encoded secrets (upper and lower hex percent-encoding plus `quote_plus`), JSON-escaped strings, and standard/URL-safe base64 variants (padded, unpadded, and URL-encoded). Excluded `DOCKERHUB_USERNAME` from `secret_vars` so public repo slugs are preserved.
   - In `_read_append_post` (`L335-L415`), treated prior Dash logs as empty strictly on verified HTTP `404`; aborted fail-closed without POSTing on curl errors, non-`200`/`404` HTTP statuses (`401`, `403`, `429`, `5xx`), invalid JSON, missing/non-`str` `"log"`, or payloads over `16 MiB` (`--max-filesize 16777216` plus Python `read(max_bytes + 1)`). Removed the prior-log substring wipe (`"Forgejo/Gitea logs are not natively available"`). Escaped both `\` and `"` when writing `curl_cfg`.
   - Verified owner (`st_uid == os.getuid()`), non-group/world-writable mode (`(st_mode & 0o022) == 0`), and non-symlink directory invariants on `${TMPDIR:-/tmp}/kanban-ci-locks` (`L417-L477`, newly created under `umask 077` as `0700`), rejected symlinked lock files, aborted without overwriting on lock timeout/unavailability, and added `--security-opt=no-new-privileges:true --cap-drop=ALL` plus symlink check to `LOCK_IMAGE` `docker run` (`L512-L520`).
   - Preserved `CI_WORKFLOW_ID: release.yml` in `.forgejo/workflows/release.yml:20` (did not modify `.forgejo/workflows/ci.yml`), exit `0` + `"Notice: DASH_TOKEN or DASH_ENDPOINT missing; skipping Dash upload"`, exit `64` validation errors, loopback `http://127.0.0.1:<port>`, `owner=ThumbsUp-HQ&repo=kanban`, and `https://dash.hackedyour.info`.
3. **Regression & Security Tests (`scripts/tests/test_upload_dash_log.py`, `scripts/tests/test_run_and_log.py`):**
   - Added tests covering `0600` creation and caller `umask` preservation, traversal and symlink rejection on `CI_LOG_DIR`, symlink/FIFO refusal on `.log`/`.exit`, `.exit` regex validation, dynamic runtime-concatenated `kb_*` tokens and encoded `KANBAN_DB_PASSWORD` scrubbing with `DOCKERHUB_USERNAME` preservation, `404` vs `4xx`/`5xx`/malformed-JSON/non-`str`/oversized-payload fail-closed aborts, prior-log substring preservation, `TMPDIR` lock dir safety, lock timeout abort, temp file cleanup, hardened `docker run` flags, docker lock failure abort, and `release.yml` `CI_WORKFLOW_ID` pinning.

## Verification Proof Artifacts

- `docs/qa/KAN-973/unit-test-results.txt` - verbatim `uv run pytest scripts/tests/test_upload_dash_log.py scripts/tests/test_run_and_log.py kanban/tests/ci/test_github_workflows.py -q -W error`: `37 passed in 10.19s`, zero warnings, zero synthetic raw tokens printed. (Adjacent `scripts/tests/test_ci_workflow.py`, `scripts/tests/test_release_pipeline.py`, and `scripts/tests/test_audit_ci_cutover.py` also passed: `75 passed in 9.73s` with `-q -W error`.)
- `docs/qa/KAN-973/build-check.txt` - verbatim `bash -n`, `koalaman/shellcheck:v0.9.0`, SHA-pinned `actionlint` on `.forgejo/workflows/release.yml`, `uv run ruff check .`, `uv run ruff format --check .` (`4939` files), and `uv run python -m scripts.check_no_dashes --all` (all exit `0`).
- `docs/qa/KAN-973/ui-specialist-review.md` - `N/A - Non-UI Ticket`.
- Full diff excluding `docs/qa/` archived at `docs/qa/KAN-973/git-diff.patch` (`1255` lines).
