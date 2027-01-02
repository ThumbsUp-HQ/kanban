# KAN-974 Verification Packet (SEC-CICD-004)

Ticket: `KAN-974` (`[SEC-CICD-004] Fix Same-PR Secret Baseline Bypass, PEM Header Wildcards, and secret_scan_gate Blind Spots`)
Base Commit Verified: `2f4733a04178ca20e13b07054f8cfeb84b44a3ef` (branch `fix/kan974-drift`; refreshes drifted QA proof packet without modifying product code)
Environment Note: Read-only QA gate environment. All verification outputs, primary-source excerpts, and AST-verified test ranges are pre-captured on disk under `docs/qa/KAN-974/`.
UI Screenshots: `screenshots/ = N/A - Non-UI Ticket` (see `docs/qa/KAN-974/ui-specialist-review.md`).
Specialist Review Note: `docs/qa/KAN-974/api-specialist-review.md` is preserved intact for fresh replacement against merged HEAD.

## First-Step Direct Read List

Read these exact files first (exact disk line counts verified at `2f4733a04178ca20e13b07054f8cfeb84b44a3ef`):

- `docs/qa/KAN-974/primary-source-excerpts.md` (`213` lines; `189` numbered lines checked, `EXCERPT_MISMATCHES=0`)
- `docs/qa/KAN-974/unit-test-results.txt` (`16` lines; `59 passed in 7.63s`, `96%` branch coverage on `scripts/ci/secret_scan_gate.py`, `-q -W error` so parametrize IDs containing synthetic test tokens do not trip `secret_scan_gate.py --staged`, literal `EXIT=0`; `secret_scan_gate.py --full-history` literal `EXIT=0`)
- `docs/qa/KAN-974/build-check.txt` (`57` lines; `make check` `7/7`, every step `STEP_EXIT=0`, plus `bash -n` `BASH_N_EXIT=0` and `koalaman/shellcheck:v0.9.0` `SHELLCHECK_EXIT=0`, overall `EXIT=0`)
- `docs/qa/KAN-974/changed-files-manifest.txt` (`13` entries; `sha256sum -c` verified OK, `0 FAILED`)
- `.forgejo/workflows/ci.yml` (`843` lines total; `secret-history-gate` job header at `L450`, scan step `L462-L491`, Dash upload `L493-L498`, `docker-build:` at `L500`, `needs: [secret-history-gate]` at `L501`)
- `scripts/ci/forgejo_pre_receive_secret_gate.sh` (`32` lines total)
- `scripts/ci/secret_scan_gate.py` (`1086` lines total)
- `.secret-scan-baseline.json` (`3906` lines total; `201` scoped v1 entries)
- `kanban/tests/ci/test_secret_scan_gate.py` (`835` lines total)
- `scripts/tests/test_ci_workflow.py` (`1184` lines total)

## Summary of Implementation Verified Intact

1. **Unconditional Trusted Base Ref Baseline Loading (`.forgejo/workflows/ci.yml`, `scripts/ci/forgejo_pre_receive_secret_gate.sh`, `scripts/ci/secret_scan_gate.py`):**
   - `secret-history-gate` in `.forgejo/workflows/ci.yml` (job header `L450`, scan step `L462-L491`, Dash upload `L493-L498`) validates 40-hex `PR_BASE_SHA`, extracts `run_and_log.sh`, `secret_scan_gate.py`, and `.secret-scan-baseline.json` into `${TRUSTED_DIR}`, and invokes `python3 -I -B "${TRUSTED_DIR}/scripts/ci/secret_scan_gate.py" --full-history --repo "${PWD}" --baseline "${TRUSTED_DIR}/.secret-scan-baseline.json"`. Non-PR runs invoke `python3 -I -B` with `--baseline "${PWD}/.secret-scan-baseline.json"`. `docker-build:` (`L500`) preserves `needs: [secret-history-gate]` (`L501`).
   - `scripts/ci/forgejo_pre_receive_secret_gate.sh` (`L1-L32`) rejects missing or symlinked (`-L`) scanner/baseline files and runs `exec python3 -I -B`.
   - `scripts/ci/secret_scan_gate.py` (`L283-L334`) enforces `_validate_no_symlink_components` (`os.lstat` parent-walk rejecting symlinks and `..` traversal) and `_read_regular_file_nofollow` (`os.O_NOFOLLOW` + `stat.S_ISREG`) on `--baseline`, failing closed if an explicit baseline is missing or invalid.
2. **Full-Block PEM Hashing & Scoped Baseline v1 (`.secret-scan-baseline.json`, `scripts/ci/secret_scan_gate.py`):**
   - `PRIVATE_KEY_BLOCK` hashes the full PEM block body from `BEGIN` through `END` (or bounded up to `MAX_PEM_BODY_BYTES = 65536` when unclosed). All `4` legacy global header-only PEM wildcards (lengths `27, 30, 31, 35`) remain absent (`0` found).
   - Entry parser tail (`L472-L500`) and `load_baseline` (`L503+`) enforce `schema_version == 1` (`type(v) is int`), strict 64-hex `sha256`, redacted `...<len=` `preview`, non-empty `reason`/`reviewer`, ISO-8601 `expires_at` (expired entries fail closed), non-empty repo-relative `paths` (rejecting leading `/`, `..`, `*`, `?`), and non-empty 40/64-hex `commits`.
   - `_collect_commit_occurrences` (`L633-L671`) uses `git log --root --cc --raw --no-abbrev --no-renames` cross-checked against `git rev-list --all --objects` so copying an allowlisted fixture blob to another path or introducing an evil merge fails closed while clean merges carrying untouched parent files pass.
   - `write_baseline` uses `O_NOFOLLOW` and refuses to overwrite existing reviewed or corrupt baseline files.
3. **Stdlib-Only Scanner Blind-Spot Closures (`scripts/ci/secret_scan_gate.py`):**
   - Supports 40-hex SHA-1 and 64-hex SHA-256 `ZERO_OIDS`, validates pre-receive stdin (`3` fields, matching OID lengths, non-flag/non-NUL refname, `--` separators, exit `2` on malformed lines).
   - Removes NUL-byte early exit, `SKIP_EXTENSIONS`, and silent `> 2 MB` blob skipping in favor of overlapping chunk streaming (`2 MiB` chunk, `128 KiB` overlap, `100 MiB` cap emitting fail-closed `OVERSIZED_BLOB`).
   - Hardens git invocations with `GIT_NO_REPLACE_OBJECTS=1`, `LC_ALL=C`, `-c core.hooksPath=/dev/null`, `-c core.fsmonitor=false`, `--no-textconv --no-ext-diff --text`, exact byte reads, newline trailer validation, explicit pipe closure (`0` `ResourceWarning`s under `-W error`), and exit-code `0` checks on `cat-file --batch` / `--batch-check`.
   - Expands `KANBAN_INTERNAL_KEY` (`kb_adm_`, `kb_doc_`, `kb_setup_`, `kb_del_`, `kb_rnr_enroll_`) and adds `DOCKER_PAT` (`dckr_pat_`), `SONAR_TOKEN` (`squ_`), and linear-time `URI_CREDENTIALS`.

## Baseline State at `2f4733a04178ca20e13b07054f8cfeb84b44a3ef`

- `schema_version`: `1`
- Total baseline entries: `201` (`526` path refs, `962` commit refs, `151,219` bytes, `expires_at: "2027-12-31"`, `reviewer: "@adamoutler"`, `0` empty paths, `0` empty commits, `0` global PEM-header wildcards).
- Breakdown by rule: `ANTHROPIC_API_KEY: 3`, `AWS_ACCESS_KEY: 3`, `GITHUB_TOKEN: 7`, `GITLAB_TOKEN: 2`, `GOOGLE_API_KEY: 2`, `KANBAN_INTERNAL_KEY: 77`, `OPENAI_API_KEY: 26`, `PRIVATE_KEY_BLOCK: 42`, `SLACK_TOKEN: 1`, `STRIPE_SECRET_KEY: 1`, `URI_CREDENTIALS: 37`.
- Drift note vs original KAN-974 merge: only unrelated main-branch additions occurred (1 extra scoped `KANBAN_INTERNAL_KEY` test fixture entry + commit refs in `.secret-scan-baseline.json`, `docker-push` / shard-ignore edits in `.forgejo/workflows/ci.yml`, and corresponding assertions in `scripts/tests/test_ci_workflow.py`).

## AST-Verified Case-Level Test Mapping

| Case Type | DoD Area | Test (`path::test_function_name`) | AST Lines |
| :--- | :--- | :--- | :--- |
| Positive | Clean repo staged + full history | `kanban/tests/ci/test_secret_scan_gate.py::test_clean_repo_passes_staged_and_full_history` | `L135-L146` |
| Negative | All secret formats blocked (incl. `DOCKER_PAT`, `SONAR_TOKEN`, `KANBAN_INTERNAL_KEY`, `URI_CREDENTIALS`) | `kanban/tests/ci/test_secret_scan_gate.py::test_staged_gate_blocks_all_secret_formats` | `L150-L163` |
| Boundary | URI placeholder exclusions and `@` inside password | `kanban/tests/ci/test_secret_scan_gate.py::test_uri_credentials_excludes_placeholders_and_catches_at_in_password` | `L166-L194` |
| Negative | Deleted historical secret still caught | `kanban/tests/ci/test_secret_scan_gate.py::test_full_history_blocks_secret_even_after_deletion` | `L197-L212` |
| Negative | Full-block PEM hashing + scoped copy detection | `kanban/tests/ci/test_secret_scan_gate.py::test_pem_full_block_hashing_and_scoped_copy_detection` | `L215-L290` |
| Boundary | NUL bytes, skip extensions removed, large streaming | `kanban/tests/ci/test_secret_scan_gate.py::test_nul_bytes_skip_extensions_and_large_streaming` | `L293-L322` |
| Negative | `scan_staged` ignores `textconv` and `ext-diff` | `kanban/tests/ci/test_secret_scan_gate.py::test_scan_staged_ignores_textconv_and_ext_diff` | `L325-L340` |
| Boundary | Pre-receive SHA-1/SHA-256 zero OID and malformed lines | `kanban/tests/ci/test_secret_scan_gate.py::test_pre_receive_zero_oid_sha1_sha256_and_malformed_lines` | `L343-L406` |
| Negative | Baseline symlink rejection and missing explicit baseline | `kanban/tests/ci/test_secret_scan_gate.py::test_baseline_symlink_rejection_and_missing_explicit_baseline` | `L409-L434` |
| Negative | Baseline v1 schema validation errors | `kanban/tests/ci/test_secret_scan_gate.py::test_baseline_schema_validation_errors` | `L437-L500` |
| Negative | `write_baseline` refuses overwriting reviewed baseline | `kanban/tests/ci/test_secret_scan_gate.py::test_write_baseline_and_refuse_overwriting_reviewed` | `L503-L533` |
| Negative | Git transport errors fail closed | `kanban/tests/ci/test_secret_scan_gate.py::test_git_transport_errors_fail_closed` | `L536-L652` |
| Positive | Repo baseline and pre-receive hook integrity | `kanban/tests/ci/test_secret_scan_gate.py::test_repo_baseline_and_pre_receive_hook_integrity` | `L655-L689` |
| Positive | In-process CLI modes | `kanban/tests/ci/test_secret_scan_gate.py::test_in_process_cli_modes` | `L692-L729` |
| Boundary | In-process symlink and multiline PEM guards | `kanban/tests/ci/test_secret_scan_gate.py::test_in_process_symlink_and_multiline_pem_guards` | `L732-L780` |
| Negative | Clean merge preserves baseline; evil merge fails closed | `kanban/tests/ci/test_secret_scan_gate.py::test_clean_merge_preserves_baseline_and_evil_merge_fails_closed` | `L783-L835` |
| Positive | Forgejo trusted base-ref secret gate wiring | `scripts/tests/test_ci_workflow.py::test_forgejo_kan972_main_only_sandbox_sha_approval_and_trusted_gates` | `L1103-L1171` |
| Positive | Forgejo coverage gate and docker push fan-in | `scripts/tests/test_ci_workflow.py::test_forgejo_coverage_gate_and_docker_push_fanin` | `L322-L390` |
| Positive | Forgejo release workflow security contract | `scripts/tests/test_ci_workflow.py::test_forgejo_release_workflow_cosign_and_security_contract` | `L393-L458` |

## Verification Proof Artifacts

- `docs/qa/KAN-974/unit-test-results.txt` - unedited unfiltered `pytest` (`-p no:database.testing.pg_harness -q -W error`, `COVERAGE_CORE=ctrace`; `-q` avoids printing synthetic parametrize token IDs that trip `secret_scan_gate.py --staged`) across `kanban/tests/ci/test_secret_scan_gate.py` and `scripts/tests/test_ci_workflow.py` (`59 passed in 7.63s`, `96%` branch coverage on `scripts/ci/secret_scan_gate.py`, literal `EXIT=0`) plus `python3 scripts/ci/secret_scan_gate.py --full-history` (literal `EXIT=0`, `0 un-allowlisted secrets detected`).
- `docs/qa/KAN-974/build-check.txt` - unedited `make check` (`7/7`: `ruff check`, `ruff format --check`, `mypy`, `lint-imports`, `check_no_dashes --all`, `check_docs_taxonomy`, `check-migrations --static-only`; every step `STEP_EXIT=0`), plus `bash -n scripts/ci/forgejo_pre_receive_secret_gate.sh` (`BASH_N_EXIT=0`) and `koalaman/shellcheck:v0.9.0` (`SHELLCHECK_EXIT=0`), overall `EXIT=0`.
- `docs/qa/KAN-974/primary-source-excerpts.md` - programmatically extracted 1-indexed excerpts (`213` lines, `189` lines checked, `EXCERPT_MISMATCHES=0`).
- `docs/qa/KAN-974/ui-specialist-review.md` - `N/A - Non-UI Ticket`.
- `docs/qa/KAN-974/api-specialist-review.md` - preserved intact for fresh replacement against merged HEAD.
- `docs/qa/KAN-974/git-diff.patch` - preserved original KAN-974 merge diff excluding `docs/qa/` (synthetic test/regex literals masked to satisfy automated secret scanners; zero raw secret material).
- `docs/qa/KAN-974/changed-files-manifest.txt` - `13` entries recomputed last (`sha256sum -c` OK, `0 FAILED`).
