## Turn-1 Primary Source Files

Inspect these primary non-`docs/qa/` files directly via `repo_read_file` on Turn 1:

| File | Exact HEAD Line Range | Role |
| :--- | :--- | :--- |
| `agent/harnesses/in_app_sdk.py` | `L96-L124, L686-L697, L1621-L1656, L1959-L1966, L2187-L2201, L2692-L2724` | Primary Source |
| `agent/tests/harnesses/test_rc_evidence_gate_dod_and_ctx.py` | `L1-L539` | Test |

---

# Message to Reality-Checker - KAN-832 (`KB-HARNESS-DOD-REGEX-AND-CTX`)

## Scope and Implemented Changes

1. **`_DOD_FAIL_MARKER_RE` Verdict-Status Precision (`agent/harnesses/in_app_sdk.py:L686-L697`)**:
   - Anchored `MISSING` verdict detection to status positions (`^MISSING[:|-]`, `[MISSING]`, `(MISSING)`, `Status: MISSING` followed by end/delimiter, and trailing `: MISSING` / `-> MISSING` / `=> MISSING` / ` - MISSING`) while keeping `FAIL`, `FAILED`, `UNVERIFIED`, `NEEDS_WORK`, and `NEEDS WORK` blocked only when bounded away from compound defensive adjectives (`(?![A-Za-z0-9_-])` and leading `(?:^|[\s:\(\[])`).
   - Passing `dod_checks` strings containing `fail-closed`, `fast-fail`, `fail-safe`, `missing header rejected: PASS`, and `missing-header rejection: PASS` pass `INV-RC-DOD-01`, while true failure markers (`: FAIL`, `[FAILED]`, `UNVERIFIED`, `NEEDS_WORK`, `NEEDS WORK`, `: MISSING`, `Status: MISSING`, `[MISSING]`) deterministically block `approve` (`Grade: F`).

2. **`num_ctx`-Bounded Tool-Output Compression (`agent/harnesses/in_app_sdk.py:L104-L124, L1621-L1656, L1959-L1966, L2187-L2201, L2692-L2724`)**:
   - Added and exported `compute_effective_tool_output_budget(num_ctx: int | None) -> int`, computing `min(MAX_TOTAL_TOOL_OUTPUT_BYTES, max(1, int(num_ctx * 2.2)))` when `num_ctx` is a positive non-bool integer and falling back to `MAX_TOTAL_TOOL_OUTPUT_BYTES` (`262_144` bytes) otherwise (`32_768` -> `72_089` bytes; `65_536` -> `144_179` bytes; `131_072` -> `262_144` bytes).
   - Bounded `_run_tool_loop` `effective_turn_byte_budget` (`active_tool_byte_budget` and per-turn output budget) and `effective_watermark_tokens` (`min(compute_context_budgets(num_ctx).watermark_tokens, effective_tool_byte_budget // 3)`) by active `num_ctx`, and recorded `effective_tool_output_bytes` in `_run_inner`'s `context_budget` metadata.
   - Multi-file `repo_read_file` bursts exceeding `~72` KB under `num_ctx=32768` trigger `[COMPRESSED_PRIOR_TOOL_OUTPUT ...]` digest compression while preserving `messages[0]` (system prompt) and `messages[1]` (initial ticket prompt) intact.

## Scoped Definition of Done Traceability

| DoD Criterion | Verification Evidence |
| :--- | :--- |
| `agent/harnesses/in_app_sdk.py` refines `_DOD_FAIL_MARKER_RE` and `num_ctx`-aware compression without weakening `INV-RC-DOD-01` or `INV-RC-SOURCE-01` | `agent/harnesses/in_app_sdk.py:L104-L124, L686-L697, L1621-L1656, L1959-L1966, L2187-L2201, L2692-L2724`; `docs/qa/KAN-832/git-diff.patch` |
| Unit tests cover true negatives, security terminology non-regression, and 32K `num_ctx` prompt preservation via `FixtureLLMProvider` with `>=95%` branch coverage and zero warnings | `agent/tests/harnesses/test_rc_evidence_gate_dod_and_ctx.py:L1-L539`; `docs/qa/KAN-832/unit-test-results.txt` (`442 passed`, `-W error`, `96%` `in_app_sdk.py`, `100%` `test_rc_evidence_gate_dod_and_ctx.py`, `97%` combined) |
| Static checks (`ruff check`, `ruff format --check`, `mypy`, `lint-imports`, `scripts.check_no_dashes --all`) exit `0` | `docs/qa/KAN-832/build-check.txt` (all exited `0`) |
| Forensic proof packet populated in `docs/qa/KAN-832/` | `git-diff.patch`, `unit-test-results.txt`, `build-check.txt`, `ui-specialist-review.md`, `api-specialist-review.md`, `message-to-reality-checker.md`, `changed-files-manifest.txt` (`sha256sum -c` verified) |
