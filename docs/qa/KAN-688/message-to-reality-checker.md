## Turn-1 Primary Source Files

Inspect these primary non-`docs/qa/` files directly via `repo_read_file` on Turn 1:

| File | Exact HEAD Line Range | Role |
| :--- | :--- | :--- |
| `kanban/security/push_protection.py` | `L62-L103, L335-L341, L547-L571, L651-L657` | Primary Source |
| `kanban/tests/api/test_sec_cntweb_014.py` | `L1-L251` | Test |

---

# Message to Reality-Checker - KAN-688 (SEC-CNTWEB-014)

## Scope and Additive Closure
`SEC-CNTWEB-014` (`CWE-200`) closed additively in `kanban/security/push_protection.py` with zero changes to REST/WebSocket schemas, DB tables, or UI components:

1. **Default-Off `allow_markers` (`scan_text_for_secrets`, `enforce_secret_push_protection`)**:
   - Changed the default parameter `allow_markers: bool = False` in both `scan_text_for_secrets` and `enforce_secret_push_protection` so production callers never honor client-supplied `kb-allow-secret` suppression markers (including inside multi-line PEM blocks), while preserving explicit `allow_markers=True` opt-in for unit-test fixtures.
2. **Synchronized Rule 14 Pre-Filter Keywords (`_RULE14_PREFILTER_KEYWORDS`)**:
   - Expanded the Rule 14 uppercase keyword pre-filter in `scan_text_for_secrets` from `("PASSWORD", "SECRET", "TOKEN", "API_KEY")` to `_RULE14_PREFILTER_KEYWORDS` (`"PASSWORD"`, `"PASSWD"`, `"PASS"`, `"SECRET"`, `"TOKEN"`, `"API_KEY"`, `"API_SECRET"`, `"PRIVATE_KEY"`), covering all 13 `_RE_KEY_VALUE_ASSIGNMENT` keywords (`PASSWORD`, `PASSWD`, `PASS`, `SECRET`, `SECRET_KEY`, `TOKEN`, `API_KEY`, `API_SECRET`, `AUTH_TOKEN`, `PRIVATE_KEY`, `ACCESS_TOKEN`, `STRIPE_SECRET_KEY`, `WEBHOOK_SECRET`) even on 8-19 character values.
3. **Non-Greedy `([^\s@]+)@` Connection/Redis URI Regexes + Narrow Unencoded-`@` Authority Fallback**:
   - Updated `_RE_CONNECTION_URI` and `_RE_REDIS_URI` to literally use `([^\s@]+)@` with bounded host/path/termination tail `_URI_HOST_AND_BOUNDARY_PATTERN` (`(?:[/?#][^\s"',;}\])]*)?(?=$|[\s"',;}\])<>`]|[.!:](?=$|\s))`), guaranteeing multi-`@` URIs (including same-token query-param `@` like `postgres://admin:<pwd>@db1.internal:5432/app?peer=readonly@db2.internal` and comma/quote-delimited URIs) stop strictly at the first `@` and never over-redact across `?`, `/`, `#`, `,`, or `"`.
   - Added narrow defense-in-depth fallback patterns `_RE_CONNECTION_URI_UNENCODED_AT` and `_RE_REDIS_URI_UNENCODED_AT` using `(?:(?!://)[^\s"',;/?#])+?@` scoped strictly to the authority userinfo segment (excluding `/`, `?`, `#`, `,`, `;`, `"`, `'`, and `://`) so pre-existing regression tests with unencoded `@` inside passwords (`test_push_protection.py::test_connection_uri_exempt_and_redis` and `test_secret_push_protection.py::test_negative_rejection_connection_uri_password`) continue to pass cleanly without any ReDoS backtracking or cross-field over-redaction.

## Forensic Proof Inventory (`docs/qa/KAN-688/`)
- `git-diff.patch` - Unified diff against pre-KAN-688 base `2fa54eb2` scoped strictly to `kanban/security/push_protection.py` and `kanban/tests/api/test_sec_cntweb_014.py` (includes remediation on top of `e03fa1c2`).
- `unit-test-results.txt` - Verbatim `pytest -q` (`625 passed`, `99%` branch+statement coverage on `kanban/security/push_protection.py`: 250 statements / 0 missed, 132 branches / 1 partial) across `kanban/tests/api/test_sec_cntweb_014.py`, `kanban/tests/content/`, and `kanban/tests/security/`, plus `-W error` clean run (`302 passed`, 0 warnings) on push-protection and content tests.
- `build-check.txt` - Verbatim outputs of `ruff check .`, `ruff format --check .`, `mypy`, `lint-imports --no-cache`, and `python -m scripts.check_no_dashes --all` (all exit `0`).
- `ui-specialist-review.md` and `api-specialist-review.md` - Marked `N/A - Non-UI / Non-API Internal Ticket`.
- `changed-files-manifest.txt` - SHA-256 manifest verified via `sha256sum -c`.
