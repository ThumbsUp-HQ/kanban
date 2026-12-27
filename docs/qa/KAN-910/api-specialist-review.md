Status: APPROVED

# API & Security Specialist Review (Round 9): KAN-910

- **Reviewer:** Backend Architect (read-only specialist audit)
- **Ticket:** **KAN-910** (`[KB-OPS-GATE-QUEUE-01]`)
- **Worktree / Commits:** `swarm-b-kan910-f9790271` (QA head `99a3be11b24250388d78fa3501904259473b5f2d`; recorded code SHA `5f5d132931f013cd6cb61d6936025e6dda69ac40`)
- **Scope:** Audit of both RC R5 findings (`_decode_yaml_hex_escape` strict hex/non-negative guard and `_extract_rc_sections` `NFKD` + `("Cf", "Mn")` parity with `kanban/issues/proof.py`), regression tests, and refreshed `docs/qa/KAN-910/` proof packet.

## Verification Matrix

| Check | Status | Verification & Exact `file:line` Citations |
| :--- | :--- | :--- |
| **`_decode_yaml_hex_escape` strict hex & range guard** | PASS | `scripts/drain_cancelled_gate_queue.py:1267-1280` validates `re.fullmatch(r"[0-9A-Fa-f]+", raw_hex)` before `int(raw_hex, 16)` and enforces `code_point < 0 or code_point > _UNICODE_MAX_CODEPOINT or _SURROGATE_MIN <= code_point <= _SURROGATE_MAX`, raising `McpTransportError` instead of `ValueError` or surrogate smuggling. Post-`json.loads` surrogate check remains active at `:1286-1290`. |
| **Hex escape regression tests** | PASS | `scripts/tests/test_drain_cancelled_gate_queue.py:2301-2314` asserts `pytest.raises(mod.McpTransportError)` across all 10 invalid payloads: `\xZZ`, `\UFFFFFFFF`, `\x41\uD800`, `\uD800`, `\x-1`, `\u-001`, `\U-0000001`, `\x+1`, `\x 1`, and `\u1_23`. |
| **`_extract_rc_sections` `NFKD` + `("Cf", "Mn")` parity** | PASS | `scripts/drain_cancelled_gate_queue.py:516-532` updates the docstring at `:517` to `NFKD` and normalizes lines with `unicodedata.normalize("NFKD", raw_line)` excluding `unicodedata.category(ch) not in ("Cf", "Mn")`, matching `kanban/issues/proof.py:466-471` verbatim. |
| **`NFKD` + `Mn` parity regression tests** | PASS | `scripts/tests/test_drain_cancelled_gate_queue.py:2316-2325` covers combining-mark H2 handling, and `:2393-2398` asserts both `validate_reality_checker_report(..., require_ready=True)` and `mod.is_valid_rc_report_body(...)` reject `NEEDS\u0301_WORK`, `F\u0300AIL`, and `N\u0308OT READY`. |
| **`docs/qa/KAN-910/unit-test-results.txt`** | PASS | Echoes `git rev-parse HEAD` = `5f5d132931f013cd6cb61d6936025e6dda69ac40`, `40 passed in 9.13s` under `-W error`, exact combined stmt+branch coverage `98.11% (2082/2122)` (`1487/1506` stmts + `595/616` branches), `EXIT=0`. |
| **`docs/qa/KAN-910/build-check.txt`** | PASS | Echoes `git rev-parse HEAD` = `5f5d132931f013cd6cb61d6936025e6dda69ac40`; `ruff check`, `ruff format --check`, `mypy`, `python -m scripts.check_no_dashes --all`, and `secret_scan_gate.py --full-history` (`0 un-allowlisted secrets detected`) all report `EXIT=0`. |
| **`docs/qa/KAN-910/dry-run-smoke.txt`** | PASS | Echoes `git rev-parse HEAD` = `5f5d132931f013cd6cb61d6936025e6dda69ac40`; real 282-char `mcss1.` session ID, `DUMP_YAML_BYTES=1411 DUMP_YAML_LINES=3`, `KANBAN_SMOKE_TOKEN=[REDACTED]`, `EXIT=0`, `STATE_FILE_CREATED=False`. |
| **`docs/qa/KAN-910/git-diff.patch`** | PASS | `5035` lines exact (`2518` + 6 + `2505` + 6), strictly 2 `new file mode 100644` entries (`scripts/drain_cancelled_gate_queue.py` and `scripts/tests/test_drain_cancelled_gate_queue.py`). |
| **`docs/qa/KAN-910/message-to-reality-checker.md` & `changed-files-manifest.txt`** | PASS | Turn-1 ranges and line anchors match disk accurately; `changed-files-manifest.txt` lists all `9/9` packet and source entries. |

## Summary

Both RC R5 defects are verified resolved on disk with zero regressions, strict `McpTransportError` fail-closed handling for all malformed YAML hex/Unicode escapes, exact `NFKD` + `("Cf", "Mn")` parity with `kanban/issues/proof.py:466-471`, aligned SHA provenance (`5f5d132931f013cd6cb61d6936025e6dda69ac40`) across `unit-test-results.txt`, `build-check.txt`, and `dry-run-smoke.txt`, and clean 2-file diff scope.

## Verdict

**`APPROVED`**
