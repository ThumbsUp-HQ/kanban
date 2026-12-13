## Turn-1 Primary Source Files

Inspect these primary non-`docs/qa/` files directly via `repo_read_file` on Turn 1:

| File | Exact HEAD Line Range | Role |
| :--- | :--- | :--- |
| `kanban/logging.py` | `L23-L275` | Primary Source |
| `kanban/security/scrubber.py` | `L30-L626` | Primary Source |
| `kanban/tests/security/test_sec_perim_006.py` | `L1-L159` | Test |

---

# Verification Proof Packet: KAN-754 (SEC-PERIM-006)

- **Ticket:** KAN-754 (`SEC-PERIM-006`, High, `CWE-1333`)
- **Branch:** `fix/KAN-754-scrubber-uri-redos` (cleanly branched from `c0d3c246`)
- **UI / API Scope:** Internal URI/DSN credential scrubber regex hardening (`ui-specialist-review.md` and `api-specialist-review.md` marked `N/A - Non-UI / Non-API Internal Ticket`)

## Requirement-to-Implementation Mapping

1. **Harden `_RE_CONNECTION_URI_PASSWORD` Against ReDoS and Cross-Field Over-Redaction (`kanban/security/scrubber.py`):**
   - Replaced greedy `(.+)@` with linear-time possessive `((?:[^/@\s]|/(?!/))++)@` and tightened the scheme/userinfo prefix to `[a-zA-Z][a-zA-Z0-9+.-]++://[^:\s@]*+:` so passwords cannot span whitespace, multiple `@` addresses, or nested `://` schemes.
   - Prevents both quadratic `O(N^2)` backtracking on crafted `"a://:x" * N + "@!"` payloads (180 KiB completes in a few milliseconds) and cross-field over-redaction when legitimate URIs appear before email addresses on the same line.
   - Verified in `kanban/tests/security/test_sec_perim_006.py::test_sec_perim_006_cross_field_over_redaction_and_redos_blocked` and `test_sec_perim_006_linear_scaling_bounds_at_180kb`.

2. **Tighten `_RE_DSN_PASSWORD` in Structured Logging (`kanban/logging.py`):**
   - Updated `_RE_DSN_PASSWORD` userinfo match from `[^:]+:` to `[^:\s@]+:` so PostgreSQL DSN matching cannot span spaces or unrelated `@` addresses across a log line.
   - Verified in `kanban/tests/security/test_sec_perim_006.py::test_sec_perim_006_happy_path_uri_and_dsn_redaction` and `test_sec_perim_006_cross_field_over_redaction_and_redos_blocked`.

## Verification Evidence Summary

- **Feature Gate (`test_sec_perim_006.py -q -W error`):** 4 passed, 0 warnings.
- **Storage & URL Contracts (`test_storage_and_url_contracts.py -q`):** 11 passed.
- **Combined Scrubber & Logging Regression + Branch Coverage (`-q -W error`):** Tested across `test_sec_perim_006.py`, `test_sec_perim_003.py`, `test_sec_perim_001.py`, `test_scrubber.py`, and `test_logging_standard.py` with `>=95%` coverage.
- **Static Gates (`docs/qa/KAN-754/build-check.txt` and `build-or-typecheck.txt`):** `uv run ruff check .`, `uv run ruff format --check .`, `uv run mypy`, `uv run lint-imports`, and `uv run python -m scripts.check_no_dashes --all` all exit 0 with zero warnings or errors.
