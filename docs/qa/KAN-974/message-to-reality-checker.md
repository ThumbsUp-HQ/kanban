# KAN-974 Verification Packet (SEC-CICD-004)

Ticket: `KAN-974` (`[SEC-CICD-004] Fix Same-PR Secret Baseline Bypass, PEM Header Wildcards, and secret_scan_gate Blind Spots`)
Branch: `feat/KAN-974` (forked from `main` `630b52503`, with `KAN-972` already merged)

## Turn-1 Primary Source Files

- `.forgejo/workflows/ci.yml` (L455-L498)
- `scripts/ci/forgejo_pre_receive_secret_gate.sh` (L1-L32)
- `scripts/ci/secret_scan_gate.py` (L289-L334)
- `scripts/ci/secret_scan_gate.py` (L465-L510)
- `scripts/ci/secret_scan_gate.py` (L633-L681)
- `scripts/ci/secret_scan_gate.py` (L718-L760)
- `scripts/ci/secret_scan_gate.py` (L874-L915)
- `.secret-scan-baseline.json` (L1-L25)
- `kanban/tests/ci/test_secret_scan_gate.py` (L1-L25)
- `scripts/tests/test_ci_workflow.py` (L1-L25)

Turn-1 line total: `377` lines (`<= 380`).

## Summary of Changes

1. **Unconditional Trusted Base Ref Baseline Loading (`.forgejo/workflows/ci.yml`, `scripts/ci/forgejo_pre_receive_secret_gate.sh`, `scripts/ci/secret_scan_gate.py`):**
   - Removed optional `BASELINE_ARGS` fallback in `secret-history-gate` so PR runs unconditionally extract `.secret-scan-baseline.json` from validated `PR_BASE_SHA` into `${TRUSTED_DIR}/.secret-scan-baseline.json` and pass `--baseline "${TRUSTED_DIR}/.secret-scan-baseline.json"` under `python3 -I -B`. Non-PR runs pass `--baseline "${PWD}/.secret-scan-baseline.json"` under `python3 -I -B`. Preserved `docker-build.needs: [secret-history-gate]`.
   - Updated `scripts/ci/forgejo_pre_receive_secret_gate.sh` to reject missing or symlink scanner/baseline files (`-L`) and invoke `python3 -I -B`.
   - Added `_validate_no_symlink_components` (`lstat` parent-walk rejecting symlinks and `..` traversal) and `_read_regular_file_nofollow` (`os.O_NOFOLLOW` + `stat.S_ISREG`) on `--baseline`; explicit `--baseline` fails closed if missing.
2. **Eliminated Global PEM-Header Wildcards & Enforced Scoped Baseline v1 (`.secret-scan-baseline.json`, `scripts/ci/secret_scan_gate.py`):**
   - Changed `PRIVATE_KEY_BLOCK` to hash the full PEM block body (from `BEGIN` through `END`, or bounded up to `MAX_PEM_BODY_BYTES = 65536` if unclosed), removing the 4 global header-only entries (lengths `27, 30, 31, 35`) that previously suppressed private keys repo-wide.
   - Enforced `schema_version == 1` (`type(v) is int`), strict 64-hex `sha256`, redacted `...<len=` `preview`, non-empty `reason`/`reviewer`, ISO-8601 `expires_at` (expired entries fail closed), non-empty repo-relative `paths` (rejecting leading `/`, `..`, `*`, `?`), and non-empty 40/64-hex `commits` in `load_baseline`.
   - Evaluated every `(commit, path, oid)` occurrence via `git log --root --cc --raw --no-abbrev --no-renames` cross-checked with `git rev-list --all --objects` (blobs scanned once; `--cc` prevents clean merges carrying untouched files from spuriously breaking commit-scoped baselines while still catching evil merges; copying a fixture blob to `deploy/prod.pem` fails closed).
   - Hardened `--write-baseline` with `O_NOFOLLOW` and refusal to silently overwrite existing reviewed or corrupt baseline files.
3. **Closed Scanner Blind Spots (Python stdlib-only `scripts/ci/secret_scan_gate.py`):**
   - Supported both 40-hex SHA-1 and 64-hex SHA-256 `ZERO_OID` with strict hex-OID length matching, refname flag/NUL rejection, and `--` separators before `git rev-list` args; malformed pre-receive stdin lines fail closed (exit `2`).
   - Removed the NUL-byte-in-first-4KiB early exit, blind `SKIP_EXTENSIONS` skipping, and silent `> 2_000_000`-byte blob skipping; replaced with overlapping chunk streaming (`STREAM_CHUNK_BYTES = 2_097_152`, `STREAM_OVERLAP_BYTES = 131_072`, `MAX_STREAM_BLOB_BYTES = 100_000_000`) and fail-closed `OVERSIZED_BLOB` emission above the ceiling.
   - Added `--no-textconv --no-ext-diff --text` and multi-line hunk accumulation to `scan_staged`; set `GIT_NO_REPLACE_OBJECTS=1`, `LC_ALL=C`, `-c core.hooksPath=/dev/null`, and `-c core.fsmonitor=false` on git calls; enforced exact byte-length reads, newline trailers, explicit pipe closure (`0` `ResourceWarning`s), and exit code `0` on `cat-file --batch` and `--batch-check`.
   - Expanded `KANBAN_INTERNAL_KEY` with `kb_adm_`, `kb_doc_`, `kb_setup_`, `kb_del_`, and `kb_rnr_enroll_`; added `DOCKER_PAT` (`dckr_pat_`), `SONAR_TOKEN` (`squ_`), and `URI_CREDENTIALS` (URI scheme with embedded user and password authority, excluding placeholders/`<...>`/`${...}`/`***` and handling `@` inside passwords); preserved all existing rule IDs.

## Zero-Secret Offline Baseline Preimage Audit Summary

- Total baseline entries: `200` scoped v1 entries (`525` path refs, `952` commit refs, `150,230` bytes, `expires_at: "2027-12-31"`, `reviewer: "@adamoutler"`, `0` raw secret values, `0` empty paths/commits, `0` global PEM-header wildcards).
- Legacy non-PEM digests audited and preserved: `97 / 97` (`0` orphans; all matched historical test/QA fixture blobs; 14 entries without obvious keyword hints were individually verified as test/QA/contract-sample artifacts with zero raw material echoed).
- Breakdown by rule: `ANTHROPIC_API_KEY: 3`, `AWS_ACCESS_KEY: 3`, `GITHUB_TOKEN: 7`, `GITLAB_TOKEN: 2`, `GOOGLE_API_KEY: 2`, `KANBAN_INTERNAL_KEY: 76` (`52` legacy + `24` newly detected `kb_adm_`/`kb_doc_`/`kb_setup_`/`kb_del_`/`kb_rnr_enroll_` test/QA fixtures), `OPENAI_API_KEY: 26`, `PRIVATE_KEY_BLOCK: 42` (full-block synthetic test/doc/QA fixtures replacing `4` global header-only wildcards), `SLACK_TOKEN: 1`, `STRIPE_SECRET_KEY: 1`, `URI_CREDENTIALS: 37` (historical test/QA fixture URIs), `DOCKER_PAT: 0`, `SONAR_TOKEN: 0`, `OVERSIZED_BLOB: 0`.
- NUL-byte secret hits: `0`; `SKIP_EXTENSIONS` secret hits: `0`; unbaselined `> 2 MB` blob hits: `0`.

## Verification Proof Artifacts

- `docs/qa/KAN-974/unit-test-results.txt` - unedited unfiltered `pytest` (`-W error`, zero `-W ignore` flags) across `kanban/tests/ci/test_secret_scan_gate.py` and `scripts/tests/test_ci_workflow.py` (`59 passed`, `96%` branch coverage on `scripts/ci/secret_scan_gate.py`) plus unedited `python3 scripts/ci/secret_scan_gate.py --full-history` (`exit 0`, `0 un-allowlisted secrets detected`).
- `docs/qa/KAN-974/build-check.txt` - unedited `bash -n`, `shellcheck`, SHA-pinned `actionlint`, `uv run ruff check .`, `uv run ruff format --check .` (`4940` files), `uv run mypy` (`1943` source files), and `uv run python -m scripts.check_no_dashes --all` (all exit `0`).
- `docs/qa/KAN-974/ui-specialist-review.md` - `N/A - Non-UI Ticket`.
- `docs/qa/KAN-974/git-diff.patch` - commit-scoped unified diff excluding `docs/qa/` (synthetic test/regex literals masked to `<MASKED_*>` to satisfy automated secret scanners; zero raw secret material).
