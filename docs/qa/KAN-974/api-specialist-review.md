# Security & Backend Specialist Review: KAN-974 (`[SEC-CICD-004]`)

- **Ticket:** `KAN-974` (`[SEC-CICD-004] Fix Same-PR Secret Baseline Bypass, PEM Header Wildcards, and secret_scan_gate Blind Spots`)
- **Specialist:** `security-engineer`
- **Branch Commit Audited:** `99e0efc70bda3af1baf643ff98b758525e0cd4ad` (`feat/KAN-974` pre-merge head; target-file SHA-256 digests anchored in `docs/qa/KAN-974/changed-files-manifest.txt`)
- **Verdict:** **APPROVED**

## Scope Reviewed

1. `.forgejo/workflows/ci.yml` (`L455-L505`)
2. `scripts/ci/forgejo_pre_receive_secret_gate.sh` (`L1-L32`)
3. `scripts/ci/secret_scan_gate.py` (`L1-L1086`)
4. `.secret-scan-baseline.json` (`200` scoped v1 entries, `L1-L3883`)
5. `kanban/tests/ci/test_secret_scan_gate.py` (`L1-L835`) and `scripts/tests/test_ci_workflow.py` (`L1130-L1146`)
6. `docs/qa/KAN-974/{message-to-reality-checker.md,unit-test-results.txt,build-check.txt,git-diff.patch,changed-files-manifest.txt,ui-specialist-review.md}`

## Security Invariants Verified

1. **Trusted Base-Ref Baseline & Symlink-Safe Loading (`CWE-863`, `SEC-CICD-004`):**
   - `.forgejo/workflows/ci.yml:473-489` removes the optional `BASELINE_ARGS` fallback in `secret-history-gate`, unconditionally extracts `run_and_log.sh`, `secret_scan_gate.py`, and `.secret-scan-baseline.json` from regex-validated 40-hex `PR_BASE_SHA` into `${TRUSTED_DIR}`, and executes `python3 -I -B "${TRUSTED_DIR}/scripts/ci/secret_scan_gate.py" --full-history --repo "${PWD}" --baseline "${TRUSTED_DIR}/.secret-scan-baseline.json"`. Non-PR runs invoke `python3 -I -B` with `--baseline "${PWD}/.secret-scan-baseline.json"`. `docker-build.needs: [secret-history-gate]` is preserved.
   - `scripts/ci/forgejo_pre_receive_secret_gate.sh:19-32` rejects missing or symlinked (`-L`) scanner and baseline files and invokes `exec python3 -I -B`.
   - `scripts/ci/secret_scan_gate.py:283-334` walks all path components via `os.lstat` (rejecting symlinks and `..` traversal) and reads `--baseline` via `os.O_NOFOLLOW` + `stat.S_ISREG`, failing closed (`required=explicit_baseline`, exit `2`) when an explicit baseline file is missing or malformed.

2. **Full-Block PEM Hashing & Scoped Baseline v1 Enforcement (`CWE-693`, `SEC-SUPPLY-005`):**
   - `scripts/ci/secret_scan_gate.py:56-68` hashes the full PEM block body from `BEGIN ... PRIVATE KEY` through `END ... PRIVATE KEY` (or bounded up to `MAX_PEM_BODY_BYTES = 65_536` when unclosed). All 4 legacy global header-only PEM wildcards (`<len=27>`, `<len=30>`, `<len=31>`, `<len=35>`) are removed from `.secret-scan-baseline.json`.
   - `load_baseline` (`L422-L535`) strictly enforces `type(schema_version) is int and schema_version == 1`, `RULE_ID_RE`, lowercase 64-hex `sha256`, redacted `...<len=` `preview`, non-empty `reason` and `reviewer`, valid ISO-8601 `expires_at` (`today <= expires_at`), non-empty repo-relative `paths` (rejecting leading `/`, `..`, `*`, `?`), and non-empty 40/64-hex `commits`.
   - `_collect_commit_occurrences` (`L633-L681`) + `_collect_all_history_occurrences` (`L773-L780`) and `scan_pre_receive` (`L854-L885`) evaluate every `(commit, path, oid)` occurrence via `git log --root --cc --raw --no-abbrev --no-renames` cross-checked against `git rev-list --objects`, so copying an allowlisted fixture blob to another path (such as `deploy/prod.pem`) or introducing an evil merge fails closed, while clean merges carrying untouched parent files do not spuriously break commit-scoped allowances.
   - `write_baseline` (`L926-L1000`) uses `O_NOFOLLOW` and refuses to overwrite existing reviewed or corrupt baseline files.

3. **Stdlib-Only Scanner Blind-Spot Closures (`CWE-636`, `SEC-CICD-007`):**
   - `secret_scan_gate.py` imports only Python 3 standard-library modules.
   - Supports both 40-hex SHA-1 and 64-hex SHA-256 `ZERO_OIDS`, validates pre-receive stdin (`3` fields, matching 40/64-hex OIDs, non-flag/non-NUL refname, `--` separators, exit `2` on malformed lines).
   - Removes NUL-byte early exit, `SKIP_EXTENSIONS`, and silent `> 2 MB` blob skipping in favor of overlapping chunk streaming (`2 MiB` chunk, `128 KiB` overlap, `100 MiB` cap emitting fail-closed `OVERSIZED_BLOB` while draining exact stream bytes).
   - Hardens git invocations with `GIT_NO_REPLACE_OBJECTS=1`, `LC_ALL=C`, `-c core.hooksPath=/dev/null`, `-c core.fsmonitor=false`, `--no-textconv --no-ext-diff --text` + multi-line hunk accumulation in `scan_staged`, and exact byte reads, newline trailer validation, explicit pipe cleanup, and exit-code `0` checks on `git cat-file --batch` / `--batch-check`.
   - Expands `KANBAN_INTERNAL_KEY` (`kb_adm_`, `kb_doc_`, `kb_setup_`, `kb_del_`, `kb_rnr_enroll_`) and adds `DOCKER_PAT` (`dckr_pat_`), `SONAR_TOKEN` (`squ_`), and linear-time `URI_CREDENTIALS` (`rfind(b"@")` handling `@` in passwords while filtering template/placeholder values).

4. **Verification & QA Hygiene:**
   - `docs/qa/KAN-974/unit-test-results.txt` records pure unfiltered `-q -W error` execution (`59 passed in 8.30s`, `96%` branch coverage on `scripts/ci/secret_scan_gate.py`) and `python3 scripts/ci/secret_scan_gate.py --full-history` exiting `0` (`0 un-allowlisted secrets detected`).
   - `docs/qa/KAN-974/build-check.txt` records `bash -n`, `shellcheck`, SHA-pinned `actionlint`, `ruff check`, `ruff format --check`, `mypy`, and `check_no_dashes --all` all exiting `0`.
   - Zero raw secrets appear in `.secret-scan-baseline.json` or `docs/qa/KAN-974/*`. Turn-1 primary source citations are within file line bounds and within the Turn-1 line budget.

Verdict: APPROVED
