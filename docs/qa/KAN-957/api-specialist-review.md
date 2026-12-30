# API & Agent Security Specialist Review - KAN-957

**Ticket:** KAN-957 (`[SEC-WFGATE-001]` Pin QA Auditor to Canonical Reality-Checker Prompt and Harden Proof-Bundle Containment)
**Reviewer:** backend-architect (Native Custom Subagent)
**Branch Commit Audited:** `527b0744fad3ac95ba7a56d001080d51f84306e7` (`fix/KAN-957-r2` pre-merge head; target-file SHA-256 digests anchored in `docs/qa/KAN-957/changed-files-manifest.txt`)
**Verdict: APPROVED**

## 1. Executive Summary

Audited `docs/qa/KAN-957/git-diff.patch`, `docs/qa/KAN-957/bundle_inspector-containment.md`, the four production modules (`agent/qa_validator/auditor.py`, `agent/qa_validator/bundle_inspector.py`, `agent/cli_commands/validate_qa_packet.py`, `kanban/ops/qa_packet_verifier.py`), `kanban/agents/reality_checker_persona.py`, unit/CLI test suites, `docs/qa/KAN-957/message-to-reality-checker.md`, and raw outputs (`unit-test-results.txt`, `build-check.txt`, `ui-specialist-review.md`).

All 5 Scoped Technical Actions, all 6 Round-1 gate-bounce remediations, and all QA-packet literal-DoD items are completely verified without violating the `agent -> mcp -> kanban -> database` import-linter contract, `agent/schemas/kb-qa-verdict-v1.json`, or the verbatim `CANONICAL_REALITY_CHECKER_SYSTEM_INSTRUCTIONS_MD` persona.

## 2. Requirement-by-Requirement Forensic Verification (`file:line`)

### 2.1 Immutable Canonical Reality-Checker Persona Pinning (`SEC-WFGATE-001`, `CWE-494`)
- **`agent/qa_validator/auditor.py:16-18` & `69-72`:** `load_reality_checker_system_prompt(repo_root: Path | None = None) -> str` removes all filesystem lookups (`repo_root`, `Path.cwd()`, `cwd.parent`, and package paths) and returns strictly `f"{CANONICAL_REALITY_CHECKER_SYSTEM_INSTRUCTIONS_MD}{PASSIVE_FORENSIC_OVERRIDE}"` character-for-character verbatim (zero `.strip()`).
- **`kanban/agents/reality_checker_persona.py:1-30, 356-374`:** 100% unmodified from pre-KAN-957 (`372137e9669ba713aa66854b37d38fdb3993c9f1adc07e45cb60e15b7c19f82f`).

### 2.2 Fail-Closed Scrubbing, Delimiter Neutralization & Anti-Fantasy Gate (`SEC-WFGATE-004`, `CWE-200`)
- **`agent/qa_validator/auditor.py:36-48`, `129-133` & `161-165`:** Replaces truthy `or` fallbacks with explicit `is not None` guards so empty `scrubbed_content=""` never falls back to raw `entry.content`, and neutralizes spoofed `<<<UNTRUSTED_QA_EVIDENCE_` delimiter prefixes.
- **`agent/qa_validator/auditor.py:75-85`, `100-123` & `145`:** Scrubs `ticket.id`, `ticket.title`, `ticket.epic`, `ticket.gates`, `ticket.new_dependencies`, `ticket.definition_of_done`, `ticket.body_markdown`, `DeterministicCheckResult.detail`, and artifact `rel_path`.
- **`agent/qa_validator/auditor.py:197-221`:** `enforce_anti_fantasy` forces `readiness="NEEDS_WORK"` and `policy_override="FANTASY_APPROVAL_BLOCKED"` whenever `not verdict.dod_verdicts`.

### 2.3 Unified `SECRET_PATH_PATTERNS`, Layering & `O_NOFOLLOW` + `fstat` Containment
- **Layer Contract (`lint-imports`):** `kanban/ops/qa_packet_verifier.py` has zero imports from `agent` or `mcp`; `agent/qa_validator/bundle_inspector.py:22-59` imports `SECRET_PATH_PATTERNS` and containment helpers upward from `kanban.ops.qa_packet_verifier` (`Contracts: 2 kept, 0 broken`).
- **`kanban/ops/qa_packet_verifier.py:117-132` & `595-610`:** `SECRET_PATH_PATTERNS` unifies `.env`, `.env.*`, `.env_*`, `.env-*`, `.envrc`, `*.env`, `.direnv`, `.direnv/*`, and `*/.direnv/*`; `open_regular_file_nofollow` enforces `stat.S_ISREG` and `os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK`.
- **`agent/qa_validator/bundle_inspector.py:202-209`, `565-625` & `648-658`:** `check_no_parent_symlink_segments` walks all parent segments for symlinks, `_read_entry_nofollow_with_fstat` verifies `os.fstat(fd)` `stat.S_ISREG` and per-file/bundle byte caps, and `parse_ticket_file` + `inspect_proof_directory` reject secret paths (`PROOF_SECRET_PATH_DENIED`).
- **`docs/qa/KAN-957/bundle_inspector-containment.md:1-62`:** Provides verbatim line-numbered excerpts and negative-test citations (`agent/tests/qa_validator/test_bundle_inspector.py:470-560`, `kanban/tests/ops/test_qa_packet_verifier.py:75-147`).

### 2.4 Non-Certifying `--deterministic-only` Mode & CLI Symlink Preflight (`SEC-WFGATE-010`, `CWE-863`)
- **`agent/cli_commands/validate_qa_packet.py:296-352` & `484-558`:** `_handle_deterministic_only` emits `status="DETERMINISTIC_CHECKS_PASSED"` (or `"DETERMINISTIC_CHECKS_FAILED"`) with `qa_verdict=None` and non-certifying detail (never emitting `READY` or `Grade: A`); `_preflight_validate_paths` checks parent symlinks before `.exists()`.

## 3. Line-Bound Audit of `docs/qa/KAN-957/message-to-reality-checker.md`

All Turn-1 `file:Lstart-Lend` citations (`244` summed lines `<= 280`) are within actual worktree EOF line bounds:
- `agent/qa_validator/auditor.py` (247 lines): `L65-L75` within `[1, 247]`.
- `kanban/agents/reality_checker_persona.py` (374 lines): `L1-L30`, `L356-L374` within `[1, 374]`.
- `kanban/ops/qa_packet_verifier.py` (2000 lines): `L117-L132`, `L595-L610` within `[1, 2000]`.
- `agent/qa_validator/bundle_inspector.py` (722 lines): `L34-L48`, `L565-L595`, `L648-L658` within `[1, 722]`.
- `agent/tests/qa_validator/test_auditor.py` (343 lines): `L37-L68` within `[1, 343]`.
- `kanban/tests/ops/test_qa_packet_verifier.py` (154 lines): `L75-L105`, `L116-L147` within `[1, 154]`.

## 4. Test Coverage, CLI & Full-Workspace Static Gate Verification

- **Pytest & Coverage (`docs/qa/KAN-957/unit-test-results.txt:L1-L17`):** Unfiltered `uv run pytest -W error` passed `135 passed in 8.45s` (`0` warnings); `validate_qa_packet.py` `100%`, `auditor.py` `99%`, `bundle_inspector.py` `95%`, `qa_packet_verifier.py` `96%` (`TOTAL 97%`).
- **Manual CLI Check (`docs/qa/KAN-957/unit-test-results.txt:L19-L42`):** `uv run kanban-agent validate-qa-packet ... --deterministic-only` emits `Status: DETERMINISTIC_CHECKS_PASSED` (non-certifying, zero `READY`/`Grade: A`, `EXIT_CODE=0`).
- **Full-Workspace Static Checks (`docs/qa/KAN-957/build-check.txt:L1-L28`):** `uv run ruff check . && uv run ruff format --check . && uv run mypy && uv run lint-imports && uv run python -m scripts.check_no_dashes --all` (`4928` formatted, `1940` mypy clean, `2 kept, 0 broken`, `EXIT_CODE=0`); `ui-specialist-review.md` is literal `N/A - Non-UI Ticket`.

## 5. Final Sign-Off

**Verdict: APPROVED**
