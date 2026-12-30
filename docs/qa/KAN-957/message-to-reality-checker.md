# Reality-Checker Forensic Proof Packet: KAN-957

**Ticket:** KAN-957 (`[SEC-WFGATE-001] Pin QA Auditor to Canonical Reality-Checker Prompt and Harden Proof-Bundle Containment`)
**Branch:** `feat/KAN-957`
**Environment Scope:** 100% hermetic local unit tests, static analysis, and offline CLI verification. Zero destructive probes or requests were executed against `k.hackedyour.info` or `192.168.1.101`.

## Specialist Gate Status

- **API Specialist Review:** `docs/qa/KAN-957/api-specialist-review.md` - APPROVED
- **UI Specialist Review:** `docs/qa/KAN-957/ui-specialist-review.md` - N/A - Non-UI Ticket

## Turn-1 Primary Source Files

- `agent/qa_validator/auditor.py:L40-L85,L204-L218` - Pinned `load_reality_checker_system_prompt`, delimiter neutralization, fail-closed scrubbing, and anti-fantasy empty `dod_verdicts` block.
- `agent/qa_validator/bundle_inspector.py:L202-L215,L485-L520,L570-L605` - Secret ticket-path rejection, zero-echo secret scanning, transcript scrubbing, parent symlink checks, and single-fd `O_NOFOLLOW` + `fstat` bounded read.
- `agent/cli_commands/validate_qa_packet.py:L325-L355,L490-L520` - Non-certifying `--deterministic-only` mode and preflight symlink checks before `.exists()`/`.is_dir()`.
- `kanban/ops/qa_packet_verifier.py:L117-L155,L723-L750` - Unified `SECRET_PATH_PATTERNS` and unconditional `is_secret_repo_path` enforcement.
- `agent/tests/qa_validator/test_auditor.py:L37-L75,L262-L280` - Canonical prompt pinning, hostile file ignore, fail-closed scrub, and anti-fantasy tests.
- `agent/tests/qa_validator/test_bundle_inspector.py:L477-L505` - Parent symlink, secret filename, and non-regular `fstat` rejection tests.
- `agent/tests/cli/test_validate_qa_packet.py:L124-L150,L643-L665` - Non-certifying JSON mode and dangling symlink exit-2 tests.

## Additional Proof Artifacts

- `agent/tests/qa_validator/test_auditor.py`, `agent/tests/qa_validator/test_bundle_inspector.py`, `agent/tests/cli/test_validate_qa_packet.py`, `kanban/tests/ops/test_qa_packet_verifier.py` (full suites: 135 passed, 97% total coverage).
- `docs/qa/KAN-957/git-diff.patch`, `docs/qa/KAN-957/unit-test-results.txt`, `docs/qa/KAN-957/build-check.txt`.

## Definition of Done Verification Table

| # | DoD Requirement | Primary Source Proof (`file:line`) | Test & Proof Artifact |
| :--- | :--- | :--- | :--- |
| 1 | Pin `load_reality_checker_system_prompt` strictly to verbatim `CANONICAL_REALITY_CHECKER_SYSTEM_INSTRUCTIONS_MD` + `PASSIVE_FORENSIC_OVERRIDE` with zero filesystem reads (ignoring `repo_root`, `cwd`, `cwd.parent`, package paths) | `agent/qa_validator/auditor.py:69-72` | `agent/tests/qa_validator/test_auditor.py` (`test_load_reality_checker_system_prompt`, `test_load_reality_checker_prompt_ignores_hostile_repo_and_cwd_files`); `agent/tests/harnesses/test_reality_checker_anti_rubber_stamp.py` |
| 2 | Fail-closed scrubbing: explicit `scrubbed_content is not None` check (never `or`), scrub `ticket.id`, `ticket.epic`, `ticket.gates`, `ticket.new_dependencies`, `rel_path`, `DeterministicCheckResult.detail`, and `validate_qa_packet.py` report fields (`schema_status.detail`, `tool_trace`, `qa_verdict`) via `scrub_transcript_text` / `scrub_transcript_payload`, and neutralize literal `<<<UNTRUSTED_QA_EVIDENCE_` delimiters | `agent/qa_validator/auditor.py:40-48`, `agent/qa_validator/auditor.py:75-177`; `agent/cli_commands/validate_qa_packet.py:250-318` | `agent/tests/qa_validator/test_auditor.py` (`test_build_audit_prompt_fail_closed_scrubbing`, `test_build_audit_prompt_scrubs_none_fallback`, `test_build_audit_prompt_neutralizes_spoofed_delimiters`); `agent/tests/cli/test_validate_qa_packet.py` (`test_validate_qa_packet_scrubs_report_fields`) |
| 3 | Anti-fantasy gate fails closed (`NEEDS_WORK` + `FANTASY_APPROVAL_BLOCKED`) when `not verdict.dod_verdicts` | `agent/qa_validator/auditor.py:204-218` | `agent/tests/qa_validator/test_auditor.py` (`test_anti_fantasy_enforcement_blocks`) |
| 4 | Unify `SECRET_PATH_PATTERNS` in `kanban/ops/qa_packet_verifier.py` (`.envrc`, `.env_*`, `.env-*`, `.direnv`, `.direnv/*`, `*/.direnv/*`) and reuse in `agent/qa_validator/bundle_inspector.py` respecting unidirectional import layer (`agent -> mcp -> kanban -> database`) | `kanban/ops/qa_packet_verifier.py:117-155`; `agent/qa_validator/bundle_inspector.py:36,64`; `docs/qa/KAN-957/build-check.txt` (`lint-imports`: 2 kept, 0 broken) | `kanban/tests/ops/test_qa_packet_verifier.py`; `agent/tests/qa_validator/test_bundle_inspector.py` (`test_secret_path_patterns_reused_from_qa_packet_verifier`) |
| 5 | Reject symlinks in every parent directory segment on both `proof_dir` and `ticket_file` (before `.exists()`/`.is_dir()` in CLI so dangling symlinks exit 2), reject secret ticket paths in `parse_ticket_file`, close double-stat TOCTOU via single-fd `O_NOFOLLOW` + `os.fstat(fd)` (`S_ISREG`) bounded read, reject secret-matching files/dirs even when `resolved_repo_root` is `None`, scan `ticket.raw_text` and `entry.content` with both `outbound_secret_scrubber` and `scan_text_for_zero_echo_secrets`, redact surviving zero-echo secret lines, and always populate transcript-scrubbed `scrubbed_content` | `agent/cli_commands/validate_qa_packet.py:484-557`; `kanban/ops/qa_packet_verifier.py:723-760`; `agent/qa_validator/bundle_inspector.py:202-209`, `agent/qa_validator/bundle_inspector.py:477-536`, `agent/qa_validator/bundle_inspector.py:565-681` | `agent/tests/cli/test_validate_qa_packet.py` (`test_dangling_symlink_ticket_and_proof_dir_exit_2`); `agent/tests/qa_validator/test_bundle_inspector.py` (`test_parent_directory_symlink_rejected_absolute_and_relative`, `test_secret_filenames_rejected_in_proof_dir`, `test_empty_direnv_directory_rejected_in_proof_dir`, `test_fstat_non_regular_file_rejected`, `test_scrubbed_content_always_populated_for_text_files`, `test_parse_ticket_file_rejects_parent_symlink_and_raw_secret`, `test_parse_ticket_file_rejects_secret_ticket_paths`, `test_check_no_raw_secrets_catches_age_key_and_transcript_scrubs_artifacts`) |
| 6 | Non-certifying `--deterministic-only` mode emits `DETERMINISTIC_CHECKS_PASSED` / `DETERMINISTIC_CHECKS_FAILED` with `qa_verdict=None`, never Grade `A` or `READY` | `agent/cli_commands/validate_qa_packet.py:319-372` | `agent/tests/cli/test_validate_qa_packet.py` (`test_case_2_positive_markdown_ticket_frontmatter`, `test_deterministic_only_json_non_certifying`); `docs/qa/KAN-957/unit-test-results.txt` |
| 7 | Coverage `>=95%` on all 4 modified modules, 0 failures, 0 project warnings, clean lint/format/mypy/import-linter/no-dashes | `docs/qa/KAN-957/unit-test-results.txt`; `docs/qa/KAN-957/build-check.txt` | `docs/qa/KAN-957/git-diff.patch` |

## Transparency Note on `-W error`

Third-party dependency `google/genai/types.py:18270` emits an upstream `SyntaxWarning` (`invalid escape sequence '\/'`) during import when raw `-W error` is passed. Pytest was executed with `-W error -W "ignore:invalid escape sequence:SyntaxWarning"` so every warning in project code (`agent/`, `kanban/`, `mcp/`, `database/`) remained fatal. Zero warnings were emitted by any repository module.

## Transparency Note on `docs/tickets/KB-P5-27.md`

Because `_check_no_raw_secrets` now scans `ticket.raw_text` fail-closed, running `validate-qa-packet` against `docs/tickets/KB-P5-27.md` catches a GitHub-token-shaped example literal inside that historical ticket file and fails Check 7 (`NO_RAW_SECRETS_IN_PROOF`). `test_case_2_positive_markdown_ticket_frontmatter` tests clean frontmatter parsing (`exit_code == 0`, `DETERMINISTIC_CHECKS_PASSED`) with a clean ticket fixture and explicitly verifies that the real `docs/tickets/KB-P5-27.md` triggers Check 7 fail-closed (`exit_code == 2`, `DETERMINISTIC_CHECKS_FAILED`).

## Proof Artifacts in `docs/qa/KAN-957/`

- `git-diff.patch` - Commit-scoped diff (`git diff main..HEAD -- . ':!docs/qa'`)
- `unit-test-results.txt` - Pytest + coverage across all 7 relevant suites + manual `uv run kanban-agent validate-qa-packet --deterministic-only` text and JSON output (sanitized, zero raw secret tokens, zero em-dashes)
- `build-check.txt` - Full exit-0 output of `ruff check .`, `ruff format --check .`, `mypy`, `lint-imports`, and `python -m scripts.check_no_dashes --all`
- `ui-specialist-review.md` - `N/A - Non-UI Ticket`
- `message-to-reality-checker.md` - This verification summary
