# Reality-Checker Forensic Proof Packet (Round 2): KAN-957

**Ticket:** KAN-957 (`[SEC-AGENT-001] Pin QA Auditor to Canonical Reality-Checker Prompt and Harden Proof-Bundle Containment`)
**Branch:** `fix/KAN-957-r2` (from `main` `624d41cd5`; base before KAN-957: `5950ee3f32fd3d40ac09984e144440bb0847d391`)
**Environment Scope:** 100% hermetic local tests and static checks. Zero calls to `k.hackedyour.info` or `192.168.1.101`.

## Specialist Gate Status

- **API Specialist Review:** `docs/qa/KAN-957/api-specialist-review.md` - APPROVED (`backend-architect`, `527b0744f`)
- **UI Specialist Review:** `docs/qa/KAN-957/ui-specialist-review.md` - N/A - Non-UI Ticket

## Turn-1 Primary Source Files

Summed line count: **274 lines** (strictly <= 280 to prevent context compression).

- `agent/qa_validator/auditor.py:L65-L75` - Verbatim `CANONICAL_REALITY_CHECKER_SYSTEM_INSTRUCTIONS_MD` concatenation (no `.strip()`).
- `kanban/agents/reality_checker_persona.py:L1-L30` - Upstream canonical Reality Checker persona docstring and exports (unmodified from `5950ee3f`).
- `kanban/agents/reality_checker_persona.py:L356-L374` - `build_reality_checker_markdown` and `CANONICAL_REALITY_CHECKER_SYSTEM_INSTRUCTIONS_MD` definition.
- `kanban/ops/qa_packet_verifier.py:L117-L132` - Unified `SECRET_PATH_PATTERNS` (`.env`, `.env.*`, `.env_*`, `.env-*`, `.envrc`, `.direnv`, `.direnv/*`, `*/.direnv/*`).
- `kanban/ops/qa_packet_verifier.py:L595-L610` - `stat.S_ISREG` + `os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK`.
- `agent/qa_validator/bundle_inspector.py:L34-L48` - Import edge reusing `SECRET_PATH_PATTERNS` and shared helpers from `kanban.ops.qa_packet_verifier`.
- `agent/qa_validator/bundle_inspector.py:L565-L595` - `check_no_parent_symlink_segments` and `_read_entry_nofollow_with_fstat` (`os.fstat(fd)` + `stat.S_ISREG`).
- `agent/qa_validator/bundle_inspector.py:L648-L658` - `is_secret_repo_path` rejection inside `inspect_proof_directory`.
- `agent/tests/qa_validator/test_auditor.py:L37-L68` - Verbatim canonical prompt equality and hostile file ignore tests.
- `kanban/tests/ops/test_qa_packet_verifier.py:L75-L105` - Case 1/2: `.envrc`/`.env_*`/`.env-*`/`.direnv/*` patterns and secret rejection without `repo_root`.
- `kanban/tests/ops/test_qa_packet_verifier.py:L116-L147` - Case 3: parent symlink block and `O_NOFOLLOW`/`fstat` symlink and FIFO rejection.
- `agent/cli_commands/validate_qa_packet.py:L319-L328` - `_handle_deterministic_only` non-certifying handler entry.
- `agent/tests/cli/test_validate_qa_packet.py:L29-L38` - CLI Case 1 positive run (`validate-qa-packet`).
- `agent/tests/qa_validator/test_bundle_inspector.py:L477-L486` - Parent-directory symlink escape rejection test.

## Round-2 Remediation Summary (All 6 Bounce Findings)

1. **Removed `.strip()` at `agent/qa_validator/auditor.py:72`:** Concatenates `CANONICAL_REALITY_CHECKER_SYSTEM_INSTRUCTIONS_MD` character-for-character verbatim. `kanban/agents/reality_checker_persona.py` SHA-256 matches pre-KAN-957 `5950ee3f` (`372137e9669ba713aa66854b37d38fdb3993c9f1adc07e45cb60e15b7c19f82f`).
2. **Eliminated Context Compression:** Added `docs/qa/KAN-957/bundle_inspector-containment.md` (< 65 lines) with verbatim line-numbered excerpts, and trimmed Turn-1 citations above to 244 summed lines.
3. **Unfiltered `-W error` Pytest + Deterministic CLI (`docs/qa/KAN-957/unit-test-results.txt:L1-L42`):** Literal `uv run pytest -W error ...` with zero warning-ignore flags; 135 passed, >=95% coverage across all 4 modules (`validate_qa_packet.py`: 100%, `auditor.py`: 99%, `bundle_inspector.py`: 95%, `qa_packet_verifier.py`: 96%, total: 97%), plus unedited `uv run kanban-agent validate-qa-packet --ticket-file examples/tickets/kan-142.yaml --proof-dir examples/qa_packets/kan-142-ready --deterministic-only` (`DETERMINISTIC_CHECKS_PASSED`, zero `READY`/Grade `A`), ending with `EXIT_CODE=0`.
4. **`kanban/tests/ops/test_qa_packet_verifier.py` Committed & Cited:** All 3 cases verified (`L75-L105`, `L116-L147`; plus CLI cases in `agent/tests/cli/test_validate_qa_packet.py`: Case 1 `L29-L61`, Case 2 `L64-L121`, Case 3 `L162-L190`).
5. **Fixed `docs/qa/KAN-957/build-check.txt:L1-L28`:** Literal full-workspace `uv run ruff check . && uv run ruff format --check . && uv run mypy && uv run lint-imports && uv run python -m scripts.check_no_dashes --all` (`4928` formatted, `1940` mypy clean, `2 kept, 0 broken`) ending with `EXIT_CODE=0`.
6. **Full 8-File Proof Packet:** `git-diff.patch` regenerated against pre-KAN-957 base `5950ee3f` across all 8 KAN-957 files (excluding `docs/qa/`); `ui-specialist-review.md` is literal `N/A - Non-UI Ticket`.

## Proof Artifacts in `docs/qa/KAN-957/`

- `bundle_inspector-containment.md` (`L1-L62`) - Verbatim line-numbered containment excerpts (< 65 lines)
- `git-diff.patch` (`L1-L1839`) - Full KAN-957 diff vs `5950ee3f` across 8 source/test files
- `unit-test-results.txt` (`L1-L42`) - Unfiltered `-W error` pytest + coverage + `--deterministic-only` CLI (`EXIT_CODE=0`)
- `build-check.txt` (`L1-L28`) - Full-workspace static checks + `check_no_dashes --all` (`EXIT_CODE=0`)
- `api-specialist-review.md` (`L1-L52`) - APPROVED (`backend-architect`)
- `ui-specialist-review.md` (`L1-L1`) - `N/A - Non-UI Ticket`
- `changed-files-manifest.txt` - Refreshed SHA-256 manifest
- `message-to-reality-checker.md` - This summary
