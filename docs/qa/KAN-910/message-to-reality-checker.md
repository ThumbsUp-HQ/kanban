## Turn-1 Primary Source Files

| File | Range | Purpose |
| :--- | :--- | :--- |
| `scripts/drain_cancelled_gate_queue.py` | `#L75-L115` | C1 `MAX_SESSION_ID_LEN = 1024`, M4 `MAX_SEARCH_PAGES = 100`, safe loopback `DEFAULT_BASE_URL` |
| `scripts/drain_cancelled_gate_queue.py` | `#L139-L150` | M3 `_RC_CONTRADICTION_RE` aligned with `kanban/issues/proof.py` `_FAIL_CONTRA_RE` |
| `scripts/drain_cancelled_gate_queue.py` | `#L475-L490` | M3 `_normalize_h2_heading` aligned with `kanban/issues/proof.py` (`S`, `C`, `Z` only) |
| `scripts/drain_cancelled_gate_queue.py` | `#L675-L710` | M4 `_collect_ticket_qa_files` prioritizing top-level proof files before `MAX_ARTIFACTS` |
| `scripts/drain_cancelled_gate_queue.py` | `#L979-L1300` | C2 explicit block scalar indicators (`|2-`, `|+2`, `>2-`), wrapped flow/quoted YAML, and `_decode_double_quoted_yaml` |
| `scripts/drain_cancelled_gate_queue.py` | `#L1820-L1955` | M4 `MAX_SEARCH_PAGES` cap and unscoped global `gate_status="pending"` check with project fallback |
| `scripts/drain_cancelled_gate_queue.py` | `#L1996-L2055` | M1 fail-closed `_is_non_passing_verdict` / `_has_rejected_gate_verdict` allowlist |
| `scripts/drain_cancelled_gate_queue.py` | `#L2218-L2270` | M2 per-ticket `McpToolError` isolation on post-transition `read_ticket` |
| `scripts/tests/test_drain_cancelled_gate_queue.py` | `#L2160-L2480` | C1 real 282-char `InMemorySessionStore` `mcss1.` token, C2 `dump_yaml` round-trips, M1/M2/M3/M4 regression tests |

Code commit pinned in `unit-test-results.txt` and `build-check.txt`: `fdea359ae5128542486c38a30b1a68ff03fd693a` (`git-diff.patch` generated against `7cf13d94d~1`, strictly 2 `new file mode 100644` entries).

## Round 5 Remediation Summary (KAN-910-rc-r4.md)

All Round 4 Clean-Room Reality Checker findings (`C1`, `C2`, `M1`, `M2`, `M3`, `M4`) are fixed in `scripts/drain_cancelled_gate_queue.py` and `scripts/tests/test_drain_cancelled_gate_queue.py` while keeping `scripts/drain_cancelled_gate_queue.py` 100% pure Python stdlib (zero subprocess/shell, AST-enforced).

1. **C1 (`MAX_SESSION_ID_LEN` live `mcss1.` handshake fix):**
   - Raised `MAX_SESSION_ID_LEN` (`#L104`) from `256` to `1024` (real `kanban-mcp` `mcss1.` tokens are `282` chars).
   - Added `test_real_inmemory_session_store_token_and_empty_session_header` (`scripts/tests/test_drain_cancelled_gate_queue.py#L2160`) using a real `InMemorySessionStore().create_session(Surface.AGENT, token_sha256=b"\xab"*32, scope_fingerprint=b"\xcd"*32)` token end to end plus empty `Mcp-Session-Id` header handling.
   - Updated `docs/qa/KAN-910/dry-run-smoke.txt` to run the CLI against a loopback server returning a real 282-char `mcss1.` session ID and a real `1411`-byte `dump_yaml` 4-item response (`EXIT=0`, `STATE_FILE_CREATED=False`).
2. **C2 (Real `InlineSafeDumper` YAML parsing):**
   - Replaced fixed block scalar indicator set with `_BLOCK_SCALAR_RE` (`#L979`) + `_parse_block_scalar_indicator` / `_resolve_block_scalar_spec` supporting explicit indentation/chomping indicators (`|[1-9]?[-+]?`, `|[-+][1-9]`, `>[1-9]?[-+]?`, `>[-+][1-9]`).
   - Added `_consume_continued_yaml_line` (`#L1165`) for multi-line wrapped flow lists/dicts and wrapped single-/double-quoted scalars emitted at `width=1000`.
   - Added `_decode_double_quoted_yaml` (`#L1264`) and `_decode_yaml_hex_escape` (`#L1265`) for PyYAML double-quoted escapes (`\ `, `\xXX`, `\uXXXX`, `\UXXXXXXXX`, `\t`, etc.) while preserving unknown escapes (`\q` -> `\q`), rejecting invalid hex (`\xZZ`), code points `> U+10FFFF` (`\UFFFFFFFF`), and UTF-16 lone surrogates (`\x41\uD800`, `\uD800`) with `McpTransportError` (Round 7 `B1`).
   - Added `test_real_dump_yaml_flow_wrapped_search_and_full_ticket_round_trip` (`#L2215`) verifying real `dump_yaml` round-trips against `yaml.safe_load` for 4-item >1000-char flow-wrapped `search_tickets` payloads and `read_ticket(lod="full")` payloads with `|2-` Markdown, `\t` tabs, quotes, wrapped double-quoted strings, and `latest_gate_verdict`.
3. **M1 (Fail-closed verdict allowlist):**
   - Added `_is_non_passing_verdict` (`#L1996`) and updated `_has_rejected_gate_verdict` (`#L2004`) to treat any non-empty `verdict`/`decision` outside `_PASSING_GATE_VERDICTS` (on top-level, nested `gate`, and `latest_gate_verdict`) as rejected, plus non-passing `grade` on `latest_gate_verdict`.
4. **M2 (Post-transition `read_ticket` error isolation):**
   - Wrapped `client.call_tool("read_ticket", {"identifier": ticket_key, "lod": "low"})` inside `_process_single_ticket` (`#L2218`) in `try ... except McpToolError`, persisting redacted `last_error` with `status="bounced"` and `retries + 1` so remaining tickets continue draining.
5. **M3 & M4 (Parity, pagination cap, global pending gate check, artifact priority, hygiene):**
   - Aligned `_normalize_h2_heading` (`#L475`, categories `S`/`C`/`Z`) and `_RC_CONTRADICTION_RE` (`#L139`, `FAIL(?!(?:-(?:closed|safe)(?![A-Za-z0-9_-])))`) with `kanban/issues/proof.py`; asserted `validate_reality_checker_report(four_backtick_valid, require_ready=True)` parity.
   - Added `MAX_SEARCH_PAGES = 100` cap in `_fetch_cancelled_candidates` (`#L1820`) and `_is_ticket_pending_in_search` (`#L1904`).
   - Updated `_wait_for_no_pending_gates` (`#L1869`) to query unscoped global `gate_status="pending"` first, falling back to `project`-scoped query on `McpToolError`.
   - Prioritized top-level proof files ahead of subdirectories before the 50-file `MAX_ARTIFACTS` slice in `_collect_ticket_qa_files` (`#L675`).
   - Replaced `https://k.hackedyour.info/mcp/agent` in `_FakeMcpClient.__init__` with `http://127.0.0.1:8080/mcp/agent`.
   - Added tests for async `pending_gate` `transition_ticket` returning `"In Progress"` -> `"done"`.
6. **Verification Summary (at code SHA `fdea359ae5128542486c38a30b1a68ff03fd693a`):**
   - `uv run pytest scripts/tests/test_drain_cancelled_gate_queue.py -W error --cov=scripts.drain_cancelled_gate_queue --cov-branch`: `40 passed in 11.52s`, exact combined stmt+branch coverage `98.11% (2081/2121)`, `EXIT=0`.
   - `ruff check`, `ruff format --check`, `mypy`, `check_no_dashes --all`, `secret_scan_gate.py --full-history`: all `EXIT=0`.
   - `docs/qa/KAN-910/api-specialist-review.md`: verbatim Round 8 `backend-architect` `APPROVED` review.
