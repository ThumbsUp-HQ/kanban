## Turn-1 Primary Source Files

| File | Range | Purpose |
| :--- | :--- | :--- |
| `scripts/drain_cancelled_gate_queue.py` | `#L79-L150` | `DEFAULT_BASE_URL` loopback, `MAX_SESSION_ID_LEN = 1024` (`#L104`), `MAX_SEARCH_PAGES = 100` (`#L106`), `_RC_CONTRADICTION_RE` (`#L139-L149`) |
| `scripts/drain_cancelled_gate_queue.py` | `#L475-L535` | `_normalize_h2_heading` (`#L475`), `_extract_rc_sections` (`#L516-L532`) with `NFKD` + `("Cf", "Mn")` parity matching `kanban/issues/proof.py:466-471` |
| `scripts/drain_cancelled_gate_queue.py` | `#L677-L712` | `_collect_ticket_qa_files` prioritizing top-level proof files before `MAX_ARTIFACTS` |
| `scripts/drain_cancelled_gate_queue.py` | `#L981-L1315` | `_BLOCK_SCALAR_RE`, `_consume_continued_yaml_line` (`#L1167`), `_UNICODE_MAX_CODEPOINT` (`#L1264`), `_decode_yaml_hex_escape` (`#L1267-L1280`), `_decode_double_quoted_yaml` (`#L1283-L1314`) |
| `scripts/drain_cancelled_gate_queue.py` | `#L1842-L1955` | `_fetch_cancelled_candidates` (`#L1842`), `_wait_for_no_pending_gates` (`#L1891`), `_is_ticket_pending_in_search` (`#L1926`) |
| `scripts/drain_cancelled_gate_queue.py` | `#L2018-L2067` | Fail-closed `_is_non_passing_verdict` (`#L2018`) and `_has_rejected_gate_verdict` (`#L2026`) |
| `scripts/drain_cancelled_gate_queue.py` | `#L2240-L2275` | Per-ticket `McpToolError` isolation on post-transition `read_ticket` in `_process_single_ticket` |
| `scripts/tests/test_drain_cancelled_gate_queue.py` | `#L2160-L2505` | Real `mcss1.` session token, `dump_yaml` round-trips, R5 hex escape rejects (`\x-1`, `\u-001`, `\U-0000001`, `\x+1`, `\x 1`, `\u1_23`), `NFKD`+`Mn` parity (`NEEDS\u0301_WORK`, `F\u0300AIL`, `N\u0308OT READY`), and M1-M4 tests |

Code commit pinned in `unit-test-results.txt`, `build-check.txt`, and `dry-run-smoke.txt`: `5f5d132931f013cd6cb61d6936025e6dda69ac40` (`git-diff.patch` generated via `git diff 7cf13d94d~1 HEAD -- scripts/drain_cancelled_gate_queue.py scripts/tests/test_drain_cancelled_gate_queue.py`, strictly 2 `new file mode 100644` entries, `5035` lines).

## Round 6 / RC R5 Remediation Summary (KAN-910-rc-r5.md)

Both code defects cited in `KAN-910-rc-r5.md` are fixed and covered by direct regression tests on commit `5f5d132931f013cd6cb61d6936025e6dda69ac40`, while keeping `scripts/drain_cancelled_gate_queue.py` 100% pure Python stdlib (zero subprocess/shell, AST-enforced).

1. **HIGH - `_decode_yaml_hex_escape` strict hex and non-negative code point check (`scripts/drain_cancelled_gate_queue.py#L1267-L1280`):**
   - Already landed in `aaf228c29`: enforces `re.fullmatch(r"[0-9A-Fa-f]+", raw_hex)` before `int(raw_hex, 16)` and checks `code_point < 0 or code_point > _UNICODE_MAX_CODEPOINT or _SURROGATE_MIN <= code_point <= _SURROGATE_MAX`, raising `McpTransportError` on all invalid escapes instead of an unhandled `ValueError`.
   - Added missing negative regression payloads `r'a: "\u-001"'` and `r'a: "\U-0000001"'` alongside existing `r'a: "\x-1"'`, `r'a: "\x+1"'`, `r'a: "\x 1"'`, `r'a: "\u1_23"'`, `r'a: "\xZZ"'`, `r'a: "\UFFFFFFFF"'`, `r'a: "\x41\uD800"`, and `r'a: "\uD800"'` (`scripts/tests/test_drain_cancelled_gate_queue.py#L2301-L2314`).
2. **MEDIUM - `_extract_rc_sections` `NFKD` + `("Cf", "Mn")` parity (`scripts/drain_cancelled_gate_queue.py#L516-L532`):**
   - Already landed in `aaf228c29`: normalizes with `unicodedata.normalize("NFKD", raw_line)` and excludes `unicodedata.category(ch) not in ("Cf", "Mn")`, matching `kanban/issues/proof.py:466-471`.
   - Fixed stale docstring at `#L517` from `NFKC` to `NFKD`.
   - Added direct parity regression test (`scripts/tests/test_drain_cancelled_gate_queue.py#L2393-L2398`) asserting both `validate_reality_checker_report(..., require_ready=True)` and `mod.is_valid_rc_report_body(...)` reject `NEEDS\u0301_WORK`, `F\u0300AIL`, and `N\u0308OT READY`.
3. **MEDIUM - Proof SHA alignment and specialist review refresh:**
   - All three execution proof logs (`unit-test-results.txt`, `build-check.txt`, `dry-run-smoke.txt`) echo `git rev-parse HEAD` = `5f5d132931f013cd6cb61d6936025e6dda69ac40`.
   - `docs/qa/KAN-910/ui-specialist-review.md` records `N/A - Non-UI CLI Script Ticket`.
   - `docs/qa/KAN-910/api-specialist-review.md` currently holds the prior Round 8 review; Round 9 re-review against `5f5d132931f013cd6cb61d6936025e6dda69ac40` is being issued by the coordinator after this branch commit.
4. **Verification Summary (at code SHA `5f5d132931f013cd6cb61d6936025e6dda69ac40`):**
   - `uv run pytest scripts/tests/test_drain_cancelled_gate_queue.py -W error --cov=scripts.drain_cancelled_gate_queue --cov-branch --cov-report=term-missing`: `40 passed in 9.13s`, exact combined stmt+branch coverage `98.11% (2082/2122)`, `EXIT=0`.
   - `uv run ruff check`, `uv run ruff format --check`, `uv run mypy`, `uv run python -m scripts.check_no_dashes --all`, `uv run python scripts/ci/secret_scan_gate.py --full-history`: all `EXIT=0`.
   - Loopback dry-run smoke (`dry-run-smoke.txt`): real 282-char `mcss1.` session ID, 1,411-byte 3-line `dump_yaml` response, `EXIT=0`, `STATE_FILE_CREATED=False`, zero real tokens leaked.
   - `git-diff.patch`: `5035` lines (`2518 + 6 + 2505 + 6`), strictly `scripts/drain_cancelled_gate_queue.py` and `scripts/tests/test_drain_cancelled_gate_queue.py`.
