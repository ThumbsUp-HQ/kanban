# API and Backend Architecture Specialist Gate Review - KAN-846 (`[KB-QA-WAVE-VERIFIER]`)

- **Ticket:** `KAN-846` (`[KB-QA-WAVE-VERIFIER] Add Deterministic Wave QA Packet Verifier & Atomic Shared-File Manifest Refresh CLI (kanban-ctl verify-qa-packets)`)
- **Reviewer:** `backend-architect` (Native Read-Only Custom Subagent)
- **Reviewed Commit:** `b6cd5cf211b97953808c45c486ea23ed1bf8c0ac`
- **Worktree Inspected:** `swarm-b-846-0576be34`

---

## 1. Module Layering and Diff Scope Hygiene (`agent -> mcp -> kanban -> database`)

- **Inspected Files:** `kanban/ops/qa_packet_verifier.py`, `kanban/cli/verify_qa_packets.py`, `kanban/cli/ctl.py`, `agent/qa_validator/bundle_inspector.py`, `docs/qa/KAN-846/git-diff.patch`, and `docs/qa/KAN-846/changed-files-manifest.txt`.
- **Findings:**
  - `kanban/ops/qa_packet_verifier.py` depends exclusively on Python stdlib and `kanban.security.scrubber.outbound_secret_scrubber` (zero upward imports into `mcp/` or `agent/`).
  - `agent/qa_validator/bundle_inspector.py` delegates symlink-safe directory collection, `O_NOFOLLOW` bounded file reading, PNG `IHDR` dimension parsing, specialist approval negation parsing, and core artifact/test/build checks directly to `kanban.ops.qa_packet_verifier`, eliminating rule drift while keeping `uv run lint-imports` (`2 kept, 0 broken`) green.
  - `docs/qa/KAN-846/git-diff.patch` (`4037` lines) touches exclusively the 5 `KAN-846`-owned files (`agent/qa_validator/bundle_inspector.py`, `kanban/cli/ctl.py`, `kanban/cli/verify_qa_packets.py`, `kanban/ops/qa_packet_verifier.py`, and `kanban/tests/cli/test_verify_qa_packets.py`) with zero stray edits to unrelated QA packets.

## 2. Filesystem Symlink Containment, `O_NOFOLLOW` TOCTOU Guards, and Secret-Path Denial (`kanban/ops/qa_packet_verifier.py`)

- **Inspected Lines:** `kanban/ops/qa_packet_verifier.py:322-720`.
- **Findings:**
  - `_validate_raw_path_text()`, `check_no_symlink_segments()`, and `resolve_contained_repo_path()` reject control characters, UTF-16 lone surrogates (`0xD800..0xDFFF`), backslashes, `..` traversal, and symlinks across every intermediate directory segment from `repo_root` down to each target via `os.lstat()` (`PROOF_SYMLINK_ESCAPE` / `PROOF_PATH_ESCAPE`), and deny sensitive repository paths (`.env*`, `*.pem`, `*.key`, `.git/*`, `.ssh/*`, `*credentials*`, etc.) via `is_secret_repo_path()` (`PROOF_SECRET_PATH_DENIED`).
  - `open_regular_file_nofollow()` and `read_regular_bytes_bounded()` verify `stat.S_ISREG` via `os.lstat()`, open descriptors with `os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK`, re-verify `os.fstat(fd)` `S_ISREG` and `st_size <= DEFAULT_MAX_FILE_BYTES` (`16 MiB`), and enforce chunked mid-read byte caps (`PROOF_BUNDLE_TOO_LARGE`) so FIFOs, device nodes, symlink swaps, and growing files fail closed without blocking.

## 3. Turn-1 Line-Range Verification, Placeholder Scanning, Zero-Echo `GH013` Secret Detection, and Atomic Manifest Refresh

- **Inspected Lines:** `kanban/ops/qa_packet_verifier.py:165-225`, `801-1675`.
- **Findings:**
  - **`## Turn-1 Primary Source Files` & Line Ranges:** `parse_turn1_primary_source_files()` parses Markdown table rows and bullet items, requires `>= 1` non-`docs/qa/` repository file (`MISSING_PRIMARY_SOURCE_FILE`), verifies worktree existence, and enforces `1 <= start <= end <= actual_lines` (`STALE_LINE_RANGE`) when `--check-line-ranges` is active.
  - **Placeholder & Specialist Gates:** `scan_placeholders()` rejects all 4 forbidden builder placeholder phrases across `message-to-reality-checker.md`, `*-specialist-review.md`, `unit-test-results.txt`, and `build-check.txt` while excluding `git-diff.patch` (`PLACEHOLDER_TEXT_FOUND`). Specialist gate checks enforce non-negated `APPROVED` verdicts (and `>= 3` valid `IHDR` PNG screenshots whenever `kanban/web/**`, `*.tsx`, or `*.css` files are touched) plus `UNICODE_DASH_FREE` across packet Markdown files.
  - **Zero-Echo `GH013` Secret Detection:** `scan_text_for_zero_echo_secrets()` scans all packet text files (including `git-diff.patch` and `unit-test-results.txt`) with both `outbound_secret_scrubber` and split-compiled entropy-independent detectors (`GITHUB_TOKEN`, `GITLAB_TOKEN`, `AWS_ACCESS_KEY`, `GOOGLE_KEY`, `STRIPE_KEY`, `API_KEY`, `SLACK_TOKEN`, `KANBAN_KEY`, `AGE_SECRET_KEY`, and `PRIVATE_KEY` PEM headers). Matches emit only `(rel_path, line_number, rule_id, sha256_prefix_8)` (`ZeroEchoSecretFinding`), never echoing raw secret substrings to stdout, stderr, or JSON reports.
  - **Atomic `--refresh-manifests` & `--json-out`:** `refresh_manifest_atomically()` and `_atomic_write_json_out()` validate non-symlink destinations, `write()` + `flush()` + `os.fsync()` to a sibling `NamedTemporaryFile(delete=False)`, set mode `0o644`, and `Path.replace()` atomically with `finally` temp-file cleanup on failure.

## 4. CLI Contract, Exit Codes, and Test Coverage (`kanban/cli/verify_qa_packets.py` & `ctl.py`)

- **Inspected Lines:** `kanban/cli/verify_qa_packets.py:1-392`, `kanban/cli/ctl.py:26`, `119`, and `docs/qa/KAN-846/{unit-test-results,build-check}.txt`.
- **Findings:**
  - `kanban-ctl verify-qa-packets` supports positional `TICKETS`, `--tickets`, `--changed` (`git status --porcelain=v1 -z` handling renames/deletes safely), `--all-bundles`, `--allow-empty`, `--repo-root`, `--qa-root`, `--refresh-manifests`, `--check-line-ranges` / `--no-check-line-ranges`, and `--json-out <PATH|->`, returning deterministic exit codes (`0` pass, `1` packet failure, `2` usage/containment/empty selection without `--allow-empty`) and pure ASCII table output free of ANSI escape sequences.
  - `63 passed` in Pytest with `96%` aggregate coverage (`97%` `kanban/cli/verify_qa_packets.py`, `96%` `kanban/ops/qa_packet_verifier.py`), and `ruff check .`, `ruff format --check .`, `mypy` (`1878` files, `0` issues), `lint-imports`, and `scripts.check_no_dashes --all` all exited `0`.

Verdict: APPROVED
