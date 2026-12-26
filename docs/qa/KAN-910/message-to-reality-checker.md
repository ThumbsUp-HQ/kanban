## Turn-1 Primary Source Files

| File | Range | Purpose |
| :--- | :--- | :--- |
| `scripts/drain_cancelled_gate_queue.py` | `#L510-L600` | `proof.py`-aligned RC report section parser (`_extract_rc_sections`, `parse_ready_rc_report`) |
| `scripts/drain_cancelled_gate_queue.py` | `#L757-L846` | `O_NOFOLLOW` state loader, `project` match, non-bool `retries` schema, and symlink-safe replace |
| `scripts/drain_cancelled_gate_queue.py` | `#L1012-L1090` | Raw YAML `\|` / `>` block-scalar consumer preserving Markdown `#`, `---`, blanks, and ` # ` |
| `scripts/drain_cancelled_gate_queue.py` | `#L1408-L1498` | `McpHttpClient._send_rpc` (`TimeoutError`, `IncompleteRead`, `OSError`, `ValueError`, `exc.close()`) |
| `scripts/drain_cancelled_gate_queue.py` | `#L1624-L1716` | Fail-closed `_wait_for_no_pending_gates`, string `gate: pending`, and `NEEDS_WORK` bounce check |
| `scripts/tests/test_drain_cancelled_gate_queue.py` | `#L152-L241` | Direct `kanban.issues.proof.validate_reality_checker_report` parity and 4-backtick fence tests |

## Round 2 Remediation Summary

All Round 1 Clean-Room Reality Checker findings are resolved with `97.94%` (`1708/1744`) combined statement+branch coverage (`23 passed` under `pytest -W error --cov-branch`) while keeping `scripts/drain_cancelled_gate_queue.py` 100% pure Python 3.12 stdlib (enforced by AST test `test_script_imports_strictly_python_stdlib`):

1. **RC Report Validation Parity (`scripts/drain_cancelled_gate_queue.py` `#L460-L604`):**
   - Evaluates readiness, grades, and contradictions strictly inside `## Realistic Quality Certification` and `## Deployment Readiness Assessment` (supporting emoji-prefixed H2 headers and bolded fields), NFKC-normalizes and strips `Cf` characters, tracks exact matching opening fence tokens (` ``` ` vs `~~~`, length `>= 3`), strips intra-line and multi-line HTML comments, rejects multi-word/hyphenated contradiction markers (`NEEDS WORK`, `NEEDS-WORK`, `NOT READY`, `NOT-READY`, `FAIL`, `FAIL-GATE`, `FAILED`, `HOLD`, `BLOCKED`, `REJECT`, `REJECTED`) while permitting `fail-closed` / `fail-safe`, rejects non-passing grades (plain, bold, backtick, bracket, and Markdown table cells), and filters `/reality-checker-report.md` case-insensitively (`#L1724`).
   - Verified directly against `kanban.issues.proof.validate_reality_checker_report(..., require_ready=True)` in `test_rc_report_validation_parity_with_kanban_proof`.
2. **Top-Level Canonical RC Path & CI URL Hardening (`#L618-L718`, `#L1717-L1747`):**
   - Restricts RC report discovery strictly to top-level `rel == "reality-checker-report.md"` (ignoring nested subdirectories).
   - Enforces total CI URL length `<= 2048`, strips trailing sentence punctuation, prefers real CI run paths (`/actions/runs/`, `/runs/`, etc.), rejects bare homepage URLs, and never fabricates a fallback homepage `ci_run_url`.
3. **Transport, YAML, State, and Regex Hardening (`#L130-L157`, `#L281-L295`, `#L737-L870`, `#L965-L1090`, `#L1408-L1716`):**
   - Validates bearer tokens against `\r`, `\n`, whitespace, ASCII/C1 (`0x80..0x9F`) controls, and UTF-16 surrogates without echoing secrets.
   - Catches `TimeoutError`, `http.client.HTTPException` / `IncompleteRead`, `OSError`, and `ValueError` in `_send_rpc()` with `client.redact()` and calls `exc.close()` on `HTTPError` responses (including retried `429` and `503`).
   - Adds `seen_cursors` loop detection in `_fetch_cancelled_candidates()`, fails closed in `_wait_for_no_pending_gates()` on missing/invalid `total` or `items`, supports string `gate: "pending"`, and bounces `verdict == "NEEDS_WORK"` even when `state == "Done"`.
   - Tokenizes YAML `|` / `>` block scalars from raw lines before comment/blank stripping, validates `state_file` `project` match and non-bool `retries` schemas via `O_NOFOLLOW`, writes atomically via `O_NOFOLLOW` + `os.fchmod(fd, 0o600)` without post-replace `chmod`, and anchors regexes with `\A...\Z`, `{1,18}`, and no-`..` checks.
4. **Hermetic Loopback Smoke Proof (`docs/qa/KAN-910/dry-run-smoke.txt`):**
   - Captured real `python3 -W error scripts/drain_cancelled_gate_queue.py --dry-run` execution over an ephemeral `127.0.0.1` HTTP MCP mock server with redacted bearer credentials.
