# KAN-963 Verification Packet (Round-4 Evidence Refresh)

**Ticket:** KAN-963 (`[SEC-PROV-001] Enforce Secret Push-Protection on Workpads and Close push_protection/scrubber Evasions`)
**Branch:** `fix/kan963-r3` (rebased onto `main` at `458811a16b1b07657126d91d6a87a3e24840cdae`)
**UI / Screenshots:** `N/A - Non-UI Ticket` (`docs/qa/KAN-963/ui-specialist-review.md` records `N/A - Non-UI Ticket`; no `screenshots/` directory applies.)
**Protected Instance Note:** Zero requests or mutations touched `k.hackedyour.info` or `192.168.1.101`. All database tests ran against an isolated ephemeral `pgvector/pgvector:pg16` container with peer auth and `FORCE RLS`.

## Mandatory Test Files (Call `repo_read_file` Directly Instead of Content-Grepping)

| Mandatory Test File | Line Count | Key Regression / SLA Tests |
| --- | --- | --- |
| `kanban/tests/security/test_push_protection_hardening.py` | `405` lines | `test_push_protection_performance_and_redos_sla` (`L273-L309`: 2,000-char median `<= 1.0 ms` and 100 KiB adversarial ReDoS `< 50 ms` covering `_RE_CONNECTION_URI*`, `_RE_SIGNED_URL_SECRET`, and `_RE_COOKIE_HEADER`) |
| `kanban/tests/security/test_scrubber_hardening.py` | `555` lines | `test_scrubber_performance_and_redos_sla` (`L292-L330`: 2,000-char median `<= 1.0 ms` and 100 KiB adversarial `< 50 ms` covering `_RE_CONNECTION_URI*`, `_RE_SIGNED_URL_SECRET`, and `_RE_COOKIE_HEADER`); `test_mask_fingerprint_shared_between_scrubber_and_push_protection` (`L542-L555`) |
| `kanban/tests/issues/test_workpad_push_protection.py` | `270` lines | `test_put_issue_workpad_blocks_secrets_post_normalization` (`L92-L114`); `test_tree_service_blocks_evasion_split_secrets_all_fields` (`L251-L270`) |

All 3 mandatory test files above are included and verified in `docs/qa/KAN-963/changed-files-manifest.txt`.

## Verbatim Primary Source Excerpts (Compact Slices, Zero Compression)

Pass `start_line` / `end_line` directly to `repo_read_file` on `docs/qa/KAN-963/primary-source-excerpts.md`:

- `L1-L59`: `_scrub_recursive` fail-closed depth/cycle handling (`kanban/security/scrubber.py:1162-1164, 1439-1484`)
- `L60-L84`: ReDoS-bounded possessive regexes `_RE_CONNECTION_URI_PASSWORD` (`L81-L86`), `_RE_COOKIE_HEADER` (`L753-L755`), and `_RE_SIGNED_URL_SECRET` (`L804-L808`)
- `L85-L114`: `tree_service.py` post-normalization push-protection enforcement (`L99, L136, L401`) and DB-only `ProjectLabel` lookup (`L258-L265`, no free-text label creation)
- `L115-L132`: `workpad_service.py` pre-lock push-protection enforcement (`L141` before `with_for_update()` at `L152`)

## Exact Source Line Map (HEAD)

| File | Lines | Evidence |
| --- | --- | --- |
| `kanban/issues/workpad_service.py` | `L20, L85, L141, L152` | `put_issue_workpad` invokes `enforce_secret_push_protection(normalized, field="body_markdown")` at `L141` post-normalization (covering fenced code blocks and HTML entities) before the `with_for_update()` row lock at `L152` |
| `kanban/issues/tree_service.py` | `L99, L136, L258-L265, L401` | Calls `enforce_secret_push_protection` post-normalization on `summary` (`L99`), `description_markdown` (`L136`), and free-text `assignees` (`L401`); labels resolve strictly against existing `ProjectLabel` DB rows |
| `kanban/security/scrubber.py` | `L81-L86, L285-L340, L753-L755, L804-L808, L1162-L1164, L1439-L1484` | `_RE_CONNECTION_URI_PASSWORD` (`L81-L86`), canonical `KNOWN_SECRET_PREFIXES` (`L285-L320`) and `mask_fingerprint` (`L323-L340`), `_RE_COOKIE_HEADER` (`L753-L755`), `_RE_SIGNED_URL_SECRET` (`L804-L808`), `_scrub_recursive` depth/cycle guard (`L1439-L1484`) |
| `kanban/security/push_protection.py` | `L28, L37, L49, L698, L736` | Imports `_RE_COOKIE_HEADER` (`L28`), `_RE_SIGNED_URL_SECRET` (`L37`), and shared `mask_fingerprint` (`L49`) from `scrubber.py`; invokes both regexes at `L698` and `L736` |

## Verification Artifacts

| Artifact | Summary |
| --- | --- |
| `docs/qa/KAN-963/primary-source-excerpts.md` | Verbatim line-numbered excerpts for `_scrub_recursive`, possessive ReDoS regexes, `tree_service.py`, and `workpad_service.py` (`L1-L132`) |
| `docs/qa/KAN-963/unit-test-results.txt` | Unedited PG16 `-W error` pytest output: `225 passed in 14.28s` (`PYTEST_UNTRACED_EXIT=0`, 0 errors, 0 skipped, 0 warnings); branch coverage (`COVERAGE_PYTEST_EXIT=0 COVERAGE_REPORT_EXIT=0`): `tree_service.py` 97%, `workpad_service.py` 100%, `push_protection.py` 97%, `scrubber.py` 98%, TOTAL 97%; ReDoS SLA timings (`REDOS_BENCH_EXIT=0`): 2,000-char medians `0.053 ms` (`push_protection`) and `0.049 ms` (`scrubber`), all 7 `100 KiB` adversarial inputs `1.58 ms - 9.55 ms` (`< 50.0 ms`) |
| `docs/qa/KAN-963/build-check.txt` | `ruff check .` (EXIT=0), `ruff format --check .` (5097 files formatted, EXIT=0), `mypy` (7 files, EXIT=0), `lint-imports` (2 kept, 0 broken, EXIT=0), `check_no_dashes.py --all` (EXIT=0), `secret_scan_gate.py --staged` (0 un-allowlisted secrets, EXIT=0) |
| `docs/qa/KAN-963/api-specialist-review.md` | API and security specialist review (left intact for fresh replacement against merged HEAD) |
| `docs/qa/KAN-963/ui-specialist-review.md` | `N/A - Non-UI Ticket` (no `screenshots/` directory applies) |
| `docs/qa/KAN-963/git-diff.patch` | Cumulative KAN-963 diff across the 7 code/test files excluding `docs/qa/KAN-963/` |
| `docs/qa/KAN-963/changed-files-manifest.txt` | SHA-256 manifest computed last over all 14 source, mandatory test, and QA packet files (`sha256sum -c` OK) |
