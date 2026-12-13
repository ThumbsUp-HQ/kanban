## Turn-1 Primary Source Files

Inspect these primary non-`docs/qa/` files directly via `repo_read_file` on Turn 1:

| File | Exact HEAD Line Range | Role |
| :--- | :--- | :--- |
| `kanban/logging.py` | `L23-L275` | Primary Source |
| `kanban/security/scrubber.py` | `L30-L38, L71-L77, L106-L140, L213-L235` | Primary Source |

---

# KAN-724 Forensic Proof Packet (SEC-PERIM-001 / CWE-532)

Ticket: KAN-724 (`[SEC-PERIM-001][HIGH] Log and Outbound Scrubber Leaks via Escaped-Newline PEM Truncation, Snake-Case KV Bypass, and Asymmetric Redaction`)
Branch: `fix/KAN-724-log-secret-scrubber` (branched cleanly from `22393015`)

## Root Cause Closed

1. `sanitize_log_text()` (`kanban/logging.py`) previously escaped `\r`/`\n`/`\t` to literal `\r`/`\n`/`\t` before invoking `scrub_log_secrets()`, causing truncated multiline PEM private keys at default `INFO` logging to stop redaction immediately after the header and emit the base64 key body in cleartext.
2. `_find_base64_body_end()` (`kanban/security/scrubber.py`) only scanned `\n` delimiters, failing whenever pre-escaped `\n` / `\r\n` strings appeared in logs or outbound payloads.
3. `_RE_KV_SECRETS` (`kanban/logging.py`) only matched `password|client_secret|secret` with `\b`, missing compound snake_case names (`db_password`, `webhook_secret`, `totp_secret`, `api_key`, `access_token`, etc.) and JSON-quoted keys.
4. `scrub_log_secrets()` (`kanban/logging.py`) omitted HTTP `Basic` credentials, generic `Cookie`/`Set-Cookie` headers, and signed-URL query secrets, while `outbound_secret_scrubber()` (`kanban/security/scrubber.py`) omitted `shr_*` public share tokens.

## Implementation & Evidence Mapping

1. **Escaped-Newline PEM & `shr_*` Hardening (`kanban/security/scrubber.py` L33-35, L78, L106-143, L219-229)**
   - Added `_RE_PUBLIC_SHARE_TOKEN` (`L33-35`), `SecretKind.PUBLIC_SHARE_TOKEN` (`L78`), and Rule 2b (`L219-229`) inside `outbound_secret_scrubber()`.
   - Added `_next_pem_delimiter()` (`L106-115`) and updated `_find_base64_body_end()` (`L118-143`) to advance across both raw (`\r\n`, `\n`, `\r`) and literal escaped (`\r\n`, `\n`, `\r`) delimiters while preserving inline base64 scanning only when no delimiter preceded the body.

2. **Log Scrubbing Ordering, Compound Snake-Case KV, & Header Redaction (`kanban/logging.py` L74-105, L193-273)**
   - Added `_RE_NON_NEWLINE_CONTROL` (`L74-76`) so `sanitize_log_text()` strips lone surrogates, ANSI OSC/CSI, BiDi overrides, and non-newline controls first, runs `scrub_log_secrets()` while multiline PEM structure is intact (`L265`), escapes line breaks/tabs (`L268-269`), strips remaining C0/C1 controls (`L272`), and re-runs `scrub_log_secrets()` idempotently (`L273`).
   - Updated `_RE_KV_SECRETS` (`L101-106`) to match compound `[A-Za-z0-9_]*(?:password|passwd|secret|api_key|apikey|access_token|refresh_token|auth_token|private_key)` in both KV and JSON formats.
   - Wired `_RE_BASIC_AUTH`, `_RE_SIGNED_URL_SECRET` / `_replace_signed_url_secret`, `_RE_COOKIE_KV`, `_RE_COOKIE_HEADER`, and `_RE_COOKIE_HEADER_PAIRS` / `_redact_cookie_header_pairs` into `scrub_log_secrets()` (`L193-235`).

3. **Security & Non-Regression Tests (`kanban/tests/security/test_sec_perim_001.py`)**
   - `test_case_1_authorized_happy_path_non_regression`: Benign logs, URLs, outbound prose, and full PEM blocks preserve expected behavior.
   - `test_case_2_exploit_bypass_closure_sec_perim_001`: Blocks truncated INFO-level PEM leaks, pre-escaped `\n`/`\r\n` PEM leaks, compound snake_case KV/JSON bypasses, `Basic` auth, `Cookie`/`Set-Cookie` headers, signed-URL tokens, and `shr_*` outbound share tokens.
   - `test_case_3_environment_and_mode_compatibility_parity`: Verifies DEBUG multiline vs INFO single-line formatter parity, ANSI/surrogate injection + PEM, and transcript payload scrubbing parity.
   - `test_case_4_resource_concurrency_and_boundary_limits`: Verifies linear time on >16KB truncated PEM cutoffs, EOF/empty-segment delimiter boundaries, and concurrent redaction task isolation.

## Verification Proof Index

- `docs/qa/KAN-724/git-diff.patch`: Unified diff scoped strictly against `22393015`.
- `docs/qa/KAN-724/build-check.txt` & `docs/qa/KAN-724/build-or-typecheck.txt`: `ruff check .`, `ruff format --check .` (3790 files), `mypy` (1583 source files, 0 issues), `lint-imports` (2 kept, 0 broken), and `python -m scripts.check_no_dashes --all` - all exited `0`.
- `docs/qa/KAN-724/unit-test-results.txt`:
  - `pytest kanban/tests/security/test_sec_perim_001.py -q -W error`: `4 passed in 0.09s` (0 warnings).
  - `pytest test_sec_perim_001.py test_scrubber.py test_scrubber_entropy.py test_push_protection.py test_logging_standard.py test_gate_transcripts.py test_storage_and_url_contracts.py -q --cov=...`: `100 passed in 17.21s`; touched files: `kanban/logging.py` `99%`, `kanban/security/scrubber.py` `98%`, `kanban/tests/security/test_sec_perim_001.py` `100%` (`99%` combined).
- `docs/qa/KAN-724/ui-specialist-review.md` & `docs/qa/KAN-724/api-specialist-review.md`: `N/A - Non-UI / Non-API Internal Ticket`.
- `docs/qa/KAN-724/changed-files-manifest.txt`: `sha256sum` over all changed files and proof artifacts, verified with `sha256sum -c`.
