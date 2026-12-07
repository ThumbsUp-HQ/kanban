# Message to Reality-Checker - KAN-688 (SEC-CNTWEB-014)

## Scope and Additive Closure
`SEC-CNTWEB-014` (`CWE-200`) closed additively in `kanban/security/push_protection.py` with zero changes to REST/WebSocket schemas, DB tables, or UI components:

1. **Default-Off `allow_markers` (`scan_text_for_secrets`, `enforce_secret_push_protection`)**:
   - Changed the default parameter `allow_markers: bool = False` in both `scan_text_for_secrets` and `enforce_secret_push_protection` so production callers never honor client-supplied `kb-allow-secret` suppression markers (including inside multi-line PEM blocks), while preserving explicit `allow_markers=True` opt-in for unit-test fixtures.
2. **Synchronized Rule 14 Pre-Filter Keywords (`_RULE14_PREFILTER_KEYWORDS`)**:
   - Expanded the Rule 14 uppercase keyword pre-filter in `scan_text_for_secrets` from `("PASSWORD", "SECRET", "TOKEN", "API_KEY")` to `_RULE14_PREFILTER_KEYWORDS` (`"PASSWORD"`, `"PASSWD"`, `"PASS"`, `"SECRET"`, `"TOKEN"`, `"API_KEY"`, `"API_SECRET"`, `"PRIVATE_KEY"`), matching `_RE_KEY_VALUE_ASSIGNMENT` so `PASS=`, `PASSWD=`, and `PRIVATE_KEY=` credentials are always caught even on 8-19 character values.
3. **Scoped Non-Backtracking Connection/Redis URI Password Regexes (`_RE_CONNECTION_URI`, `_RE_REDIS_URI`)**:
   - Replaced greedy `(.+)@` with `([^\s"']+)@`, preventing cross-token over-redaction across whitespace/quotes and eliminating exponential ReDoS backtracking on repeated `@` payloads while still supporting `@`-containing passwords inside a single URI token.

## Forensic Proof Inventory (`docs/qa/KAN-688/`)
- `git-diff.patch` - Unified diff against base `22393015` scoped strictly to `kanban/security/push_protection.py` and `kanban/tests/api/test_sec_cntweb_014.py`.
- `unit-test-results.txt` - Verbatim `coverage run --branch -m pytest -q -W error` (`-q`, no `-v`) across `kanban/tests/api/test_sec_cntweb_014.py`, `test_push_protection.py`, `test_secret_push_protection.py`, and `kanban/tests/content/` (`267 passed`, `99%` `push_protection.py`, `100%` `test_sec_cntweb_014.py`, `99%` combined).
- `build-check.txt` - Verbatim outputs of `ruff check .`, `ruff format --check .`, `mypy`, `lint-imports`, and `python3 -m scripts.check_no_dashes --all`.
- `ui-specialist-review.md` and `api-specialist-review.md` - Marked `N/A - Non-UI / Non-API Internal Ticket`.
- `changed-files-manifest.txt` - SHA-256 manifest verified via `sha256sum -c`.
