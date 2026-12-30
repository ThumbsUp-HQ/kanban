# KAN-963 Verification Packet: Enforce Secret Push-Protection on Workpads and Close push_protection/scrubber Evasions

**Ticket:** KAN-963 (`[SEC-PROV-001] Enforce Secret Push-Protection on Workpads and Close push_protection/scrubber Evasions`)
**Branch:** `feat/KAN-963`
**Scope:** Non-UI backend security hardening across `kanban/issues/workpad_service.py`, `kanban/issues/tree_service.py`, `kanban/security/push_protection.py`, and `kanban/security/scrubber.py`, plus 3 new test suites (`test_push_protection_hardening.py`, `test_scrubber_hardening.py`, `test_workpad_push_protection.py`) and 1 stale assertion update in `kanban/tests/security/test_codeql_remediation_parsers_and_ops.py`.
**Protected Instance Note:** Zero destructive probes, configuration changes, or requests were sent to `k.hackedyour.info` or `192.168.1.101`. All tests executed locally against hermetic unit fixtures, mock sessions, and the local tmpfs PostgreSQL test instance (`/tmp/kb-pgsock`, isolated prefix `kanban_test_kan963`) under non-superuser `kanban_app` `FORCE RLS`.

## Turn-1 Primary Source Files

| File | Lines | Purpose |
| --- | --- | --- |
| `kanban/issues/workpad_service.py` | `L127-L143` | Maps `CONTENT_TOO_LARGE` to `WORKPAD_PAYLOAD_TOO_LARGE` and invokes `enforce_secret_push_protection(normalized, field="body_markdown")` before DB lock, attachment binding, or persistence |
| `kanban/issues/tree_service.py` | `L98-L100, L135-L137, L400-L402` | Enforces `enforce_secret_push_protection` after normalization on `summary`, `description_markdown`, and free-text `assignees` (premature raw check removed) |
| `kanban/security/push_protection.py` | `L259-L269, L300-L350, L361-L426, L470-L481` | Synced `mask_fingerprint` prefixes, tightened slash/kebab/snake path guards without blanket `.islower()`/`.isupper()`, Rule 13/14 non-slash exemption + prefixed UUID exemption, single-line `kb-allow-secret` restriction |
| `kanban/security/scrubber.py` | `L133-L209, L656-L674, L834-L855, L1354-L1375` | O(N) `_find_uri_password_span`/`_scan_connection_uris` (embedded DSN rewind, empty-pw guard, web-port guard), RFC 7617 Basic Auth decoder, uppercase/expression-guarded outbound env filter, and `_scrub_recursive` `max_depth`/cycle safety |
| `docs/qa/KAN-963/unit-test-results.txt` | `L1-L21` | Full raw un-traced `-W error` pytest output (`179 passed in 15.76s`, `PYTEST_UNTRACED_EXIT=0`) and branch coverage table (`workpad_service.py` 100%, `push_protection.py` 98%, `tree_service.py` 97%, `scrubber.py` 97%, TOTAL 97%, `COVERAGE_EXIT=0`) |
| `docs/qa/KAN-963/build-check.txt` | `L1-L44` | Full raw `ruff check .`, `ruff format --check .`, `mypy` (8 files), `lint-imports`, `scripts.check_no_dashes --all`, and `scripts/ci/secret_scan_gate.py --full-history` (all `EXIT=0`) |
| `docs/qa/KAN-963/ui-specialist-review.md` | `L1-L1` | `N/A - Non-UI Ticket` |

Total Turn-1 Primary Source Lines: 373 (within 400-line Turn-1 budget).

## Additional Proof Artifacts

- `kanban/tests/security/test_push_protection_hardening.py`: tests all 16 evasion char classes with original-text offset mapping, terminated 7-bit/C1 OSC title & OSC 8 hyperlink embedded secrets, synced rules (`shr_*`, Basic Auth with CamelCase/acronym prose guards, Cookie/Set-Cookie/KV, signed URLs incl. 64-hex AWS SigV4 and `?key=KANBA-205`/UUID exemptions, prefixed env assignments), synced `mask_fingerprint` prefixes, Rule 13/14 slash non-exemption, embedded DSNs, empty-password ZWSP guard, `http://localhost:3000/packages/@kanban/web` non-FP, lower/upper+digit path tokens vs benign repo/QA paths/UUIDs/SHAs/`att_<uuid>`, `[REDACTED:` bypass prevention, single-line `kb-allow-secret` restriction, and 2k (`<=1.0ms` median) / 100 KiB (`<50ms`) ReDoS SLAs.
- `kanban/tests/security/test_scrubber_hardening.py`: tests evasion stripping in both `outbound_secret_scrubber` and `scrub_transcript_text`, terminated OSC title/OSC 8 embedded secrets, synced rules + idempotence, CamelCase/acronym Basic Auth prose guards (both outbound and transcript), uppercase/code-expression/empty-quote/UUID/enum env guards, `?key=KANBA-205`/UUID/generic `key=`/`auth=` URL guards, `[REDACTED:` bypass rejection (incl. non-Python-expr bracket guard), `max_depth` fail-closed behavior, cycle detection, shared non-cyclic DAG scrubbing, `contains_lone_surrogates` fail-closed at `max_depth` (`True`), embedded DSN/empty-pw/web-port URI guards, and 2k/100 KiB ReDoS SLAs.
- `kanban/tests/issues/test_workpad_push_protection.py`: tests post-normalization push protection on `put_issue_workpad` and `tree_service.py` normalizers (`_normalize_summary`, `_normalize_description`, `_validate_resolved_node_assignees`).
- `kanban/tests/security/test_codeql_remediation_parsers_and_ops.py`: updated 1 stale assertion (`L163-L165`) where pre-KAN-963 `scrub_transcript_text` previously left raw C0 `0x1B` bytes intact on malformed `\x1b[0`.
- Full commit-scoped diff: `docs/qa/KAN-963/git-diff.patch` (`git diff -U1 $(git merge-base main HEAD)..HEAD -- . ':!docs/qa'`).

## Round-2 Remediations (#162 & #169)

1. **`BASIC_AUTH` RFC 7617 Base64 Validation (#162.1):** Without preceding `Authorization:`, requires valid RFC 7617 Base64 decoding cleanly to printable UTF-8 containing `:`. Gated `scrub_transcript_text` through `_is_likely_basic_auth_credential` as well (fixes `"Basic WebSocket support"`, `"Basic PostgreSQL setup"`, `"Basic TypeScript types"`, `"Basic Playwright test"`, `"Basic OAuth2/OIDC flow"`, and `"Basic authentication"`).
2. **`ENV_SECRET` Outbound Python/Config Guards (#162.2):** `_is_outbound_sensitive_env_assignment` requires uppercase exact/suffix keys (`key == key.upper()`), strips optional quotes for exemption checks, skips empty quotes, `_COMMON_EXEMPT_WORDS`, pure numbers, UUIDs/prefixed UUIDs, `ALL_UPPERCASE_SNAKE_CASE` alpha constants, self-named enums, and unquoted Python expressions (while rejecting `[REDACTED:` inside real secrets).
3. **`SIGNED_URL_SECRET` Benign Param Guards (#162.3):** `_is_exempt_signed_url_param` (shared across `outbound_secret_scrubber` Rule 10 and `push_protection.py` Rule 11d) exempts `_COMMON_EXEMPT_WORDS`, UUIDs/prefixed UUIDs, and ticket keys (`^[A-Z][A-Z0-9]{1,9}-[0-9]{1,18}$`), and requires `len >= 16` + secret-like character class mix for generic `key=`/`auth=` params while keeping `X-Amz-*`, `X-Goog-*`, `sig`, `signature`, `token`, `secret`, `api_key`, `password`, `passwd` strict and `scrub_transcript_text` KAN-629 behavior intact.
4. **Terminated OSC Embedded Secret Scanning (#169.1):** `_strip_evasion_chars_and_osc_bodies` records interior spans of terminated 7-bit/C1 OSC sequences; both `outbound_secret_scrubber` and `scan_text_for_secrets` run a secondary scan over OSC bodies and merge findings in original-string coordinates while keeping OSC-split reassembly intact.
5. **URI Scanner Hardening (#169.2):** `_rewind_embedded_scheme_start` rewinds past embedded URI schemes (`?dsn=postgres://...`); `at_pos > pwd_start` and `end > start` guards eliminate empty-password zero-length span inversions; `_RE_URI_USER_PASS_START` excludes `/?#` and `_is_web_port_segment` stops `http(s)/ws(s)` numeric port URLs from crossing `/` into `@scope` paths.
6. **`contains_lone_surrogates` Fail-Closed (#169.3):** Non-container primitives return `False`, strings scan for surrogates, and containers at `_depth >= max_depth` fail closed returning `True`.
