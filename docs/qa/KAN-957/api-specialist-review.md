# API & Backend Architecture Specialist Review - KAN-957

- **Ticket:** `KAN-957` (`[SEC-WFGATE-001] Pin QA Auditor to Canonical Reality-Checker Prompt and Harden Proof-Bundle Containment`)
- **Reviewer:** `backend-architect` (Native Subagent Audit)
- **Target Worktree:** `swarm-b-kan957-a3f4ada4` (including security polish commit `209ec733d038ba2dc23450a677f3319a41a08578`)
- **Verdict:** **APPROVED**

## 1. Executive Summary

Audited `docs/qa/KAN-957/git-diff.patch`, the primary production modules (`agent/qa_validator/auditor.py`, `agent/qa_validator/bundle_inspector.py`, `agent/cli_commands/validate_qa_packet.py`, `kanban/ops/qa_packet_verifier.py`), unit/CLI test suites, `docs/qa/KAN-957/message-to-reality-checker.md`, and raw execution outputs (`unit-test-results.txt`, `build-check.txt`).

All 5 Scoped Technical Actions and security invariants (`SEC-WFGATE-001`, `SEC-WFGATE-004`, `SEC-WFGATE-010`, `CWE-494`, `CWE-200`, `CWE-863`) are cleanly implemented without violating the `agent -> mcp -> kanban -> database` import-linter boundary, the JSON report schema (`agent/schemas/kb-qa-verdict-v1.json`), or the sacred verbatim `CANONICAL_REALITY_CHECKER_SYSTEM_INSTRUCTIONS_MD` persona.

## 2. Requirement-by-Requirement Forensic Verification (`file:line`)

### 2.1 Immutable Canonical Reality-Checker Persona Pinning (`SEC-WFGATE-001`, `CWE-494`)
- **`agent/qa_validator/auditor.py:16-18` & `69-72`:** `load_reality_checker_system_prompt(repo_root: Path | None = None) -> str` preserves its optional `repo_root` parameter signature for backwards caller compatibility, removes all filesystem candidate resolution (`repo_root`, `Path.cwd()`, `cwd.parent`, and package-relative `.agents/agents/reality-checker.md`), and returns strictly `f"{CANONICAL_REALITY_CHECKER_SYSTEM_INSTRUCTIONS_MD.strip()}{PASSIVE_FORENSIC_OVERRIDE}"`.
- **`kanban/agents/reality_checker_persona.py`:** Unmodified; upstream Agency Agents `Reality Checker` instructions remain 100% verbatim.

### 2.2 Fail-Closed Scrubbing, Delimiter Neutralization & Anti-Fantasy Gate (`SEC-WFGATE-004`, `CWE-200`)
- **`agent/qa_validator/auditor.py:36-48`, `129-133` & `161-165`:** Replaces truthy `or` fallbacks on both `message-to-reality-checker.md` and general text artifacts with explicit `is not None` ternaries (`_neutralize_delimiter(entry.scrubbed_content) if entry.scrubbed_content is not None else _sanitize_untrusted(entry.content)`), ensuring an empty scrubbed string (`""`) never falls back to raw secret-bearing `entry.content` and untrusted artifacts cannot spoof `<<<UNTRUSTED_QA_EVIDENCE_<hex>>>>` spotlighting boundaries.
- **`agent/qa_validator/auditor.py:75-85`, `100-123` & `145`:** Sanitizes `ticket.id`, `ticket.title`, `ticket.epic`, `ticket.gates`, `ticket.new_dependencies`, `ticket.definition_of_done`, `ticket.body_markdown`, `DeterministicCheckResult.check_id`, `DeterministicCheckResult.detail` (`_format_deterministic_checks`), and artifact `rel_path` via `_sanitize_untrusted` (`scrub_transcript_text` + delimiter neutralization).
- **`agent/qa_validator/auditor.py:197-221`:** `enforce_anti_fantasy` computes `missing_dod_verdicts = not verdict.dod_verdicts` (`L204`) and downgrades `READY` approvals to `readiness="NEEDS_WORK"`, `policy_override="FANTASY_APPROVAL_BLOCKED"` whenever `dod_verdicts` is empty (`L211`), closing the vacuous-truth bypass when Pydantic `min_length=1` is circumvented via `model_construct` or `model_copy`.

### 2.3 Unified `SECRET_PATH_PATTERNS`, Import-Linter Layering & `O_NOFOLLOW`+`fstat` Containment
- **Layer Contract (`pyproject.toml` / `lint-imports`):** `kanban/ops/qa_packet_verifier.py` maintains zero imports from `agent` or `mcp`. `agent/qa_validator/bundle_inspector.py:22-59` imports `SECRET_PATH_PATTERNS`, `CODE_SECRET_PATH_DENIED`, `CODE_INVALID_ENTRY`, `check_no_symlink_segments`, `inspect_png_bytes`, `is_secret_repo_path`, `scan_text_for_zero_echo_secrets`, and `open_regular_file_nofollow` upward from `kanban.ops.qa_packet_verifier`. `build-check.txt` confirms `lint-imports` passes (`Contracts: 2 kept, 0 broken`).
- **`kanban/ops/qa_packet_verifier.py:117-153` & `706-770`:** `SECRET_PATH_PATTERNS` includes `.env_*`, `.env-*`, `.envrc`, `.direnv`, `.direnv/*`, and `*/.direnv/*`. `_verify_collected_regular_entry` (`L721-L725`) and `collect_packet_files` (`L756-L759`) enforce `is_secret_repo_path` on packet-relative file and directory paths even when `resolved_repo_root is None` and even on empty `.direnv` directories.
- **`agent/qa_validator/bundle_inspector.py:200-209`, `564-574` & `630`:** `check_no_parent_symlink_segments` walks every ancestor and target segment via `check_no_symlink_segments` (`os.lstat`) across absolute and relative paths for both `ticket_file` and `proof_dir` before `.resolve(strict=True)`, and `parse_ticket_file` (`L203-L206`) rejects secret-matching ticket paths (`PROOF_SECRET_PATH_DENIED`).
- **`agent/qa_validator/bundle_inspector.py:477-561`, `577-623` & `646-715`:** `_read_entry_nofollow_with_fstat` (`L577-L623`) closes the stat-to-open TOCTOU window via a single `O_RDONLY | O_NOFOLLOW | O_NONBLOCK` descriptor verified with `os.fstat(fd)` (`stat.S_ISREG` and per-file/bundle byte caps) and in-memory `inspect_png_bytes(raw_data)` (`L667`). `_check_no_raw_secrets` (`L495-L561`) scans both `ticket.raw_text` and text artifacts with `outbound_secret_scrubber` and `scan_text_for_zero_echo_secrets`, populates `scrubbed_content` on every text entry via `scrub_transcript_text` + `_redact_surviving_zero_echo_lines` (`L477-L492`), and scrubs `ToolCallStep` args/results (`L690-L714`).

### 2.4 Non-Certifying `--deterministic-only` Mode & CLI Symlink Preflight (`SEC-WFGATE-010`, `CWE-863`)
- **`agent/cli_commands/validate_qa_packet.py:319-374`:** `_handle_deterministic_only` never emits `Grade: A` or `READY`. Passing pre-checks emit `SchemaStatus(valid=True, status="DETERMINISTIC_CHECKS_PASSED", detail="Deterministic pre-checks passed (N/N). Non-certifying: LLM forensic audit was not executed.")` with `qa_verdict=None` and `ExitCode.OK`; failing pre-checks emit `status="DETERMINISTIC_CHECKS_FAILED"`, `error_code="DETERMINISTIC_CHECK_FAILED"`, `qa_verdict=None`, and `ExitCode.SCHEMA_OR_POLICY_VIOLATION` (`2`), conforming to `agent/schemas/kb-qa-verdict-v1.json`.
- **`agent/cli_commands/validate_qa_packet.py:484-558`:** `_preflight_validate_paths` runs `check_no_parent_symlink_segments` on `ticket_file` and `proof_dir` (`L492-L493`) before `.exists()` / `.is_dir()`, ensuring dangling symlinks and symlinked parent segments fail closed with `ExitCode.SCHEMA_OR_POLICY_VIOLATION` (`2`). Outbound report surfaces are scrubbed via `_scrub_str`, `_scrub_tool_trace`, and `_scrub_qa_verdict` (`L250-L316`, `L443`).

## 3. Line-Bound Audit of `docs/qa/KAN-957/message-to-reality-checker.md`

Verified all `## Turn-1 Primary Source Files` and table line ranges against actual worktree EOF line counts:

- `agent/qa_validator/auditor.py` (247 lines): `L40-L220`, `69-72`, `40-48`, `75-177`, `204-218` are all within `[1, 247]`.
- `agent/qa_validator/bundle_inspector.py` (722 lines): `L1-L722`, `36,64`, `202-209`, `477-536`, `565-681` are all within `[1, 722]`.
- `agent/cli_commands/validate_qa_packet.py` (600 lines): `L250-L600`, `250-318`, `319-372`, `484-557` are all within `[1, 600]`.
- `kanban/ops/qa_packet_verifier.py` (2000 lines): `L117-L155`, `L720-L765`, `723-760` are all within `[1, 2000]`.

## 4. Test Coverage & Static Gate Verification

- **Pytest & Coverage (`docs/qa/KAN-957/unit-test-results.txt`):** `135 passed` in `8.29s` with `0` failures. Line+branch coverage exceeds `>= 95%` on every modified module (`validate_qa_packet.py`: `100%`, `auditor.py`: `99%`, `bundle_inspector.py`: `95%`, `qa_packet_verifier.py`: `96%`, aggregate `97%`).
- **Manual CLI Validation (`docs/qa/KAN-957/unit-test-results.txt`):** Both `--report text` and `--report json` under `--deterministic-only` emit `DETERMINISTIC_CHECKS_PASSED` with `"qa_verdict": null` and zero occurrences of `READY` or `Grade: A`.
- **Build / Type / Lint / Import Contracts (`docs/qa/KAN-957/build-check.txt`):** `ruff check .`, `ruff format --check .`, `mypy`, `lint-imports` (`2 kept, 0 broken`), and `scripts.check_no_dashes --all` all pass cleanly.

## 5. Final Sign-Off

**Verdict: APPROVED**
