## Turn-1 Primary Source Files

Inspect these primary non-`docs/qa/` files directly via `repo_read_file` on Turn 1:

| File | Exact HEAD Line Range | Role |
| :--- | :--- | :--- |
| `agent/tests/test_sec_agent_007.py` | `L1-L393` | Test |
| `agent/tools/repo_tools.py` | `L80-L958` | Primary Source |

---

# Forensic Verification Orientation for KAN-721 (SEC-AGENT-007)

## Vulnerability Summary (CWE-200)
`BareGitRepoToolkit` (`agent/tools/repo_tools.py`) previously suffered from four gaps:
1. `_exec_git` ran `git` without `-c core.quotePath=false` and buffered unbounded `git` stdout/stderr via `proc.communicate()`.
2. `_SECRET_PATH_EXCLUDES` used case-sensitive pathspecs (`:(exclude)...`), missing uppercase secret paths such as `PROD.ENV`, `TLS.KEY`, `sub/.NETRC`, and `Credentials.JSON`.
3. `_filter_diff_blocks` split `diff --git` headers on spaces and checked `p[:2] in ("a/", "b/")`, bypassing filtering on Git-quoted paths (spaces, quotes, UTF-8 octal escapes) and unquoted space-containing filenames.
4. `BareGitRepoToolkit.repo_git_log` omitted post-filtering of secret-only commits.

## Additive Hardening Applied
- **`agent/tools/repo_tools.py`:**
  1. Added `-c core.quotePath=false` to `_exec_git` and replaced `proc.communicate()` with `_read_stream_capped`, `_collect_capped_streams`, and `_terminate_process_group` (stream-capping stdout/stderr incrementally up to `MAX_GIT_STDOUT_BYTES` = 1 MiB / `MAX_IMAGE_READ_BYTES + 1` for `cat-file -p` images and `MAX_GIT_STDERR_BYTES` = 64 KiB, forcibly terminating the process group with `SIGKILL` and closing pipes immediately on overflow).
  2. Converted all `_SECRET_PATH_EXCLUDES` entries to case-insensitive pathspecs (`:(exclude,icase)...`) and expanded nested variants (`*/.netrc`, `*/.npmrc`, `*/.pypirc`, `.ssh`, `.aws`, `.kube`).
  3. Added `_unquote_git_path`, `_tokenize_git_header_args`, `_parse_diff_git_header`, `_parse_binary_diff_paths`, `_parse_diff_header_line`, and `_extract_diff_block_paths` in `_filter_diff_blocks` (decoding C-quoted paths and octal UTF-8 sequences, scanning space-containing `diff --git` sides, parsing `---`/`+++`/`rename`/`copy`/`Binary files` headers prior to `@@` hunk markers, and failing closed when a `diff --git` block lacks parseable paths), and applied `_unquote_git_path` to `_filter_tree_lines` and `repo_grep`.
  4. Added `--name-only` with `_LOG_RECORD_MARKER` and `_filter_log_records` in `BareGitRepoToolkit.repo_git_log` to drop commits touching only secret paths while preserving the canonical tab-separated `%H\t%ad\t%an\t%s\t%G?\t%GS\t%GK` output format.

## Verification Artifacts
- `agent/tests/test_sec_agent_007.py`: Tests covering legitimate spaced/UTF-8 filenames and `FixtureLLMProvider` continuity (Positive), spaced/quoted/octal/non-ASCII/uppercase secret blocking across diff/tree/grep/log plus `_filter_diff_blocks` & `_filter_log_records` bypasses (Negative), `allowed_mirror_root` & directory read parity (Mode Parity), and streaming stdout/stderr caps with process-group termination + concurrency (Resource/Boundary Limits).
- `docs/qa/KAN-721/unit-test-results.txt`: Standalone `test_sec_agent_007.py` (`-q -W error`), CLI `kanban-agent validate-tool-call --help` smoke check, and full regression suite across `agent/tests/tools/`, `agent/tests/harnesses/`, `agent/tests/cli/`, and `agent/tests/gates/` (`>=95%` branch+statement coverage on `agent/tools/repo_tools.py` and `100%` on `agent/tests/test_sec_agent_007.py`).
- `docs/qa/KAN-721/build-check.txt`: All 5 static gates (`ruff check .`, `ruff format --check .`, `mypy`, `lint-imports`, `python -m scripts.check_no_dashes --all`) passed with exit code 0.
- `docs/qa/KAN-721/ui-specialist-review.md` & `docs/qa/KAN-721/api-specialist-review.md`: `N/A - Non-UI / Non-API Internal Ticket`.
