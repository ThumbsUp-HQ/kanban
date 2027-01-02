# KAN-963 Verification Packet (Round-3 Remediation)

**Ticket:** KAN-963 (`[SEC-PROV-001] Enforce Secret Push-Protection on Workpads and Close push_protection/scrubber Evasions`)
**Branch:** `fix/kan963-r3` (branched from `main` at `86c8f1ed128b978d57433b5f3427da6ed60757e1`)
**Scope:** Non-UI backend security hardening and regression test verification. Zero production source edits were needed in Round 3; explicit 100 KiB `_RE_COOKIE_HEADER` adversarial ReDoS SLA inputs were added to both security hardening test suites.
**Protected Instance Note:** Zero requests or mutations touched `k.hackedyour.info` or `192.168.1.101`. All database tests ran against an isolated ephemeral `pgvector/pgvector:pg16` container with peer auth and `FORCE RLS`.

## Exact File and Line Map (HEAD)

| File | Lines | Evidence |
| --- | --- | --- |
| `kanban/issues/workpad_service.py` | `L20, L85, L141, L152` | `put_issue_workpad` invokes `enforce_secret_push_protection(normalized, field="body_markdown")` at `L141` post-normalization (covering fenced code blocks and HTML entities) before the `with_for_update()` row lock at `L152` |
| `kanban/issues/tree_service.py` | `L99, L136, L401` | Calls `enforce_secret_push_protection` post-normalization on `summary` (`L99`), `description_markdown` (`L136`), and free-text `assignees` (`L401`) |
| `kanban/security/scrubber.py` | `L81, L285-L340, L753-L755, L804-L808, L1439-L1484` | `_RE_CONNECTION_URI_PASSWORD` (`L81`), canonical `KNOWN_SECRET_PREFIXES` (`L285-L320`) and `mask_fingerprint` (`L323-L340`), `_RE_COOKIE_HEADER` (`L753-L755`, possessive `[ \t]*+`), `_RE_SIGNED_URL_SECRET` (`L804-L808`, possessive `[^&#\s"'`<>]++`), `_scrub_recursive` depth/cycle guard (`L1439-L1484`) |
| `kanban/security/push_protection.py` | `L28, L37, L49, L698, L736` | Imports `_RE_COOKIE_HEADER` (`L28`), `_RE_SIGNED_URL_SECRET` (`L37`), and shared `mask_fingerprint` (`L49`) from `scrubber.py`; invokes both regexes at `L698` and `L736` |
| `kanban/tests/security/test_push_protection_hardening.py` | `L273-L309` | `test_push_protection_performance_and_redos_sla`: 2,000-char median `<= 1.0 ms` and 100 KiB adversarial ReDoS `< 50 ms` covering `_RE_CONNECTION_URI*`, `_RE_SIGNED_URL_SECRET`, and `_RE_COOKIE_HEADER` |
| `kanban/tests/security/test_scrubber_hardening.py` | `L292-L330, L542-L555` | `test_scrubber_performance_and_redos_sla` (`L292-L330`): 2,000-char median `<= 1.0 ms` and 100 KiB adversarial `< 50 ms` covering `_RE_CONNECTION_URI*`, `_RE_SIGNED_URL_SECRET`, and `_RE_COOKIE_HEADER`; `test_mask_fingerprint_shared_between_scrubber_and_push_protection` (`L542-L555`) |
| `kanban/tests/issues/test_workpad_push_protection.py` | `L92-L114, L251-L270` | `test_put_issue_workpad_blocks_secrets_post_normalization` (`L92-L114`) and `test_tree_service_blocks_evasion_split_secrets_all_fields` (`L251-L270`) |

## Verification Artifacts

| Artifact | Lines | Summary |
| --- | --- | --- |
| `docs/qa/KAN-963/unit-test-results.txt` | `L1-L36` | Unedited PG16 `-W error` pytest output: `225 passed in 14.28s` (`PYTEST_UNTRACED_EXIT=0`, 0 errors, 0 skipped, 0 warnings); branch coverage (`COVERAGE_PYTEST_EXIT=0 COVERAGE_REPORT_EXIT=0`): `tree_service.py` 97%, `workpad_service.py` 100%, `push_protection.py` 97%, `scrubber.py` 98%, TOTAL 97%; ReDoS SLA timings (`REDOS_BENCH_EXIT=0`): 2,000-char medians `0.053 ms` (`push_protection`) and `0.049 ms` (`scrubber`), all 7 `100 KiB` adversarial inputs `1.58 ms - 9.55 ms` (`< 50.0 ms`) |
| `docs/qa/KAN-963/build-check.txt` | `L1-L44` | `ruff check .` (EXIT=0), `ruff format --check .` (5097 files formatted, EXIT=0), `mypy` (7 files, EXIT=0), `lint-imports` (2 kept, 0 broken, EXIT=0), `check_no_dashes.py --all` (EXIT=0), `secret_scan_gate.py --staged` (0 un-allowlisted secrets, EXIT=0) |
| `docs/qa/KAN-963/api-specialist-review.md` | `L1-L22` | `APPROVED` API and security specialist review |
| `docs/qa/KAN-963/ui-specialist-review.md` | `L1-L1` | `N/A - Non-UI Ticket` |
| `docs/qa/KAN-963/git-diff.patch` | `L1-L236` | Cumulative KAN-963 diff (`git diff -U1 3d2dfb6f0`) across the 7 code/test files excluding `docs/qa/KAN-963/` |
| `docs/qa/KAN-963/changed-files-manifest.txt` | `L1-L13` | SHA-256 manifest computed last over all 13 packet and source/test files (`sha256sum -c` OK) |

## Round-3 Gaps Closed (from #c4)

1. Verified `put_issue_workpad` (`kanban/issues/workpad_service.py:L141`) invokes `enforce_secret_push_protection` on normalized Markdown pre-persist and prior to the DB row lock (`L152`).
2. Verified `_RE_COOKIE_HEADER` (`kanban/security/scrubber.py:L753-L755`), `_RE_CONNECTION_URI_PASSWORD` (`L81`), and `_RE_SIGNED_URL_SECRET` (`L804-L808`) use possessive quantifiers with linear scan times. Added explicit `100 KiB` adversarial `_RE_COOKIE_HEADER` payloads (built via concatenation, zero secret literals) to both `test_push_protection_hardening.py:L273-L309` and `test_scrubber_hardening.py:L292-L330`.
3. Re-ran full isolated PG16 `-W error` pytest (225 passed, 0 skipped, 0 warnings), branch coverage (97% total, 100% `workpad_service.py`), ReDoS SLA benchmarks (`<= 0.053 ms` 2k median, `<= 9.55 ms` 100 KiB), all static checks, and `secret_scan_gate.py --staged` (0 findings).
4. Refreshed `git-diff.patch`, `message-to-reality-checker.md`, and `changed-files-manifest.txt` (verified with `sha256sum -c`).
