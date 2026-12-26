## Turn-1 Primary Source Files

Inspect these primary non-`docs/qa/` files directly on Turn 1:

| File | Exact HEAD Line Range | Role |
| :--- | :--- | :--- |
| `kanban/ops/qa_packet_verifier.py` | `L1-L1979` | Shared wave QA packet verifier, POSIX symlink-walk & `O_NOFOLLOW` containment, zero-echo GH013 secret detector, Turn-1 line-range check, placeholder scan, and atomic manifest refresh |
| `kanban/cli/verify_qa_packets.py` | `L1-L392` | `kanban-ctl verify-qa-packets` CLI handler, plain ASCII table formatter, `--json-out` atomic writer, and exit code dispatch (`0`/`1`/`2`) |
| `kanban/cli/ctl.py` | `L1-L134` | Registers `verify-qa-packets` subcommand on `kanban-ctl` root parser (`L27, L122`) |
| `agent/qa_validator/bundle_inspector.py` | `L1-L618` | Refactored to import shared verifier, PNG, containment, and deterministic check primitives from `kanban.ops.qa_packet_verifier` |
| `kanban/tests/cli/test_verify_qa_packets.py` | `L1-L1193` | Unit, security, symlink-escape, zero-echo secret, line-range, placeholder, manifest-refresh, and CLI tests (`97%` CLI / `96%` verifier coverage) |

---

# Verification Proof Packet - KAN-846

**Ticket:** `KAN-846` (`[KB-QA-WAVE-VERIFIER] Add Deterministic Wave QA Packet Verifier & Atomic Shared-File Manifest Refresh CLI (kanban-ctl verify-qa-packets)`)
**Scope:** `N/A - Non-UI Ticket` (Backend ops verifier, `kanban-ctl` CLI, `agent/qa_validator` refactoring, and unit tests; zero `kanban/web/` modifications).

## Implementation Summary

1. **Shared Verifier Primitives (`kanban/ops/qa_packet_verifier.py`, `agent/qa_validator/bundle_inspector.py`):**
   - Preserves the `agent -> mcp -> kanban -> database` import-linter hierarchy (`2 kept, 0 broken`) by placing shared verification, containment, PNG IHDR validation, specialist approval detection, unit/build output checks, and zero-echo secret scanning in `kanban/ops/qa_packet_verifier.py` and importing them into both `kanban/cli/verify_qa_packets.py` and `agent/qa_validator/bundle_inspector.py`.
2. **POSIX Symlink Walk, `O_NOFOLLOW` + `fstat` & Secret-Path Guard:**
   - Walks every intermediate segment (`docs`, `docs/qa`, `docs/qa/<KEY>`, `screenshots`, target files) with `os.lstat()` (`PROOF_SYMLINK_ESCAPE` exit `2`), opens regular files with `O_RDONLY | O_NOFOLLOW | O_NONBLOCK`, checks `stat.S_ISREG(os.fstat(fd).st_mode)` prior to reading, caps reads at `16 MiB` (`16_777_216 + 1`), enforces `resolve(strict=True).is_relative_to(resolved_repo_root)`, and enforces `is_secret_repo_path` parity.
3. **Packet Checks, Zero-Echo GH013 Detector & Atomic Manifest Refresh:**
   - Verifies core artifacts (`git-diff.patch`, `unit-test-results.txt`, `build-check.txt`/`build-or-typecheck.txt`, `message-to-reality-checker.md`, `changed-files-manifest.txt`, `api-specialist-review.md`, `ui-specialist-review.md`), zero Unicode em/en-dashes across `*.md`, `>= 1` non-`docs/qa/` `## Turn-1 Primary Source Files` paths with `1 <= start <= end <= actual_lines` (`STALE_LINE_RANGE`), placeholder rejection (`PLACEHOLDER_TEXT_FOUND`, excluding `git-diff.patch`), UI screenshot gate (`>= 3` valid `IHDR` PNGs when frontend files touched; `APPROVED` or `N/A - Non-UI` when non-UI), zero-echo secret scanning reporting only `(rel_path, line_number, rule_id, sha256_prefix_8)` with regex parts assembled via `_compile_split`, and atomic `NamedTemporaryFile` + `chmod 0o644` + `replace()` manifest refresh.

## Definition of Done Traceability

- [x] **CLI & Root Registration (`kanban/cli/verify_qa_packets.py`, `kanban/cli/ctl.py`):** Supports positional `TICKETS`, `--tickets`, `--changed` (default), `--all-bundles`, `--allow-empty`, `--repo-root`, `--qa-root`, `--refresh-manifests`, `--check-line-ranges` / `--no-check-line-ranges`, `--json-out <PATH|->`, plain ASCII table (`-`/`|`, zero ANSI/Unicode dashes), and exit codes `0`/`1`/`2`.
- [x] **Tests & Coverage (`docs/qa/KAN-846/unit-test-results.txt`):** `pytest -W error` across `kanban/tests/cli/test_verify_qa_packets.py`, `agent/tests/qa_validator/`, and `agent/tests/test_sec_agent_013.py` passed (`63 passed` in targeted suite, `195 passed` with `agent/tests/cli/`, and `1289 passed` across full `agent/tests/` + `test_verify_qa_packets.py` with `97%` coverage on `kanban.cli.verify_qa_packets` and `96%` coverage on `kanban.ops.qa_packet_verifier`).
- [x] **Static & Architecture Gates (`docs/qa/KAN-846/build-check.txt`):** `ruff check .`, `ruff format --check .`, `mypy` (1878 source files), `lint-imports` (`2 kept, 0 broken`), and `scripts.check_no_dashes --all` all exited `0`.
- [x] **Self-Verified Proof Packet (`docs/qa/KAN-846/`):** Manifest refreshed atomically via `uv run kanban-ctl verify-qa-packets --tickets KAN-846 --refresh-manifests --json-out -` and verified clean (`ok: true`, exit `0`).
