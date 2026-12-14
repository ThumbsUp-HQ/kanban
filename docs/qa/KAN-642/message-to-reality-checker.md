## Turn-1 Primary Source Files

Inspect these primary non-`docs/qa/` files directly via `repo_read_file` on Turn 1:

| File | Exact HEAD Line Range | Role |
| :--- | :--- | :--- |
| `kanban/ops/compose_export.py` | `L8-L846` | Primary Source |
| `kanban/tests/ops/test_sec_opsio_010.py` | `L1-L431` | Test |

---
# Verification Proof Packet: KAN-642 (SEC-OPSIO-010)

## Summary of Changes

Closed `SEC-OPSIO-010` (`CWE-94`: Caddyfile and `.env.production` Injection via Unvalidated `domain` and Unauthenticated Valkey in `kanban/ops/compose_export.py`) while preserving 100% of `KAN-639`, `KAN-641`, `KAN-643`, and `KAN-785` invariants:

1. **Strict RFC 1035/1123 ASCII FQDN `domain` Validation (`kanban/ops/compose_export.py`):**
   - Added `validate_domain(domain)` enforcing non-empty ASCII strings `<= 253` characters, zero leading/trailing whitespace or control characters (`<= 0x20`, `0x7F`), strict per-label RFC 1035/1123 regex (`^[a-zA-Z0-9](?:[a-zA-Z0-9-]{0,61}[a-zA-Z0-9])?\Z`), single-label allowance restricted strictly to `'localhost'` (all other single-label strings rejected), and non-numeric TLD enforcement (blocking IPv4 literals and directive/Caddyfile/env injection vectors such as `\r`, `\n`, `\x00`, `{`, `}`, `"`, `'`, `;`, `:8080`, `http://`, `/foo`, `-leading-hyphen.com`, `>63`-char labels, `>253`-char domains).
   - Enforced `validate_domain(domain)` at the very start of `export_production_bundle()` (before keyring loading or directory/file creation, leaving zero partial state on disk) and inside `_get_caddyfile_content()` (also guarding `public_origin` against directive characters).

2. **Valkey Authentication & Authenticated Healthcheck (`kanban/ops/compose_export.py`):**
   - Preserved `KAN-641` `--aclfile /run/secrets/valkey_acl` default-user password enforcement (`user default on ><pw> ~* &* +@all`, no `nopass`, zero cmdline password exposure in `valkey-server`).
   - Fixed the broken `KAN-641` double-backslash `sed` regex in the `valkey` healthcheck and replaced `valkey-cli -a ...` with `REDISCLI_AUTH="$(sed -n 's/.*>\([^ ]*\).*/\1/p' /run/secrets/valkey_acl | head -n1)" valkey-cli ping | grep -q PONG` so healthchecks authenticate cleanly without exposing credentials on the `valkey-cli` command line.

3. **Atomic `0600` `O_NOFOLLOW` Secret & Env Creation (`kanban/ops/compose_export.py`):**
   - Added `_assert_no_symlink_targets()` pre-checking `out_dir`, `secrets_dir`, `docker-compose.yml`, `Caddyfile`, `init-db-roles.sh`, `.env.production`, `.env.api`, `.env.migrate`, `.env.relay`, and all `secrets/*.txt` targets prior to any file writes so symlinked targets fail closed with zero partial secret leakage.
   - Kept atomic temp-file creation in `_write_env_file_atomic()` (`os.O_WRONLY | os.O_CREAT | os.O_EXCL | O_NOFOLLOW`, mode `0o600`, `os.fchmod`, pre/post `is_symlink()` and `ELOOP` handling, and `tmp_env.replace()`).

4. **4-Category Security & Contract Tests (`kanban/tests/ops/test_sec_opsio_010.py`):**
   - Category 1: Valid RFC 1035/1123 ASCII FQDNs (`kanban.example.com`, multi-label subdomains, `localhost`, 63-char label, 253-char FQDN boundary, uppercase ASCII) and keyring carryover.
   - Category 2: 32 hostile/invalid `domain` vectors, non-string domains, hostile `public_origin` values, symlinked `out_dir`/`.env.production`/`secrets/valkey_acl.txt`, `ELOOP`, and `replace()` error cleanup.
   - Category 3: Valkey ACL enforcement, `REDISCLI_AUTH` healthcheck verification (executing POSIX `sed` extraction against generated `secrets/valkey_acl.txt` and matching `.env.api` `KANBAN_VALKEY_URL`), `validate_compose_dict`, re-export parity, and CLI `kanban-ctl promote export-compose` failure on invalid domain.
   - Category 4: Atomic `0600` birth mode verification at `os.open()` time under `os.umask(0o000)` across all 10 env/secret files plus concurrent mixed valid/invalid export isolation.

## Verification Artifacts

- `docs/qa/KAN-642/unit-test-results.txt`: 138/138 tests passed (`-W error`, `PYTEST_EXIT=0`, `KB_TEST_DB_PREFIX=kanban_test_kan642`, unfiltered across `test_sec_opsio_010.py`, `test_sec_opsio_007.py`, `test_sec_opsio_009.py`, `test_sec_opsio_011.py`, `test_compose_export.py`, `test_ops_coverage.py`, and `test_storage_and_url_contracts.py`); `kanban/ops/compose_export.py` at `100%` statement+branch coverage (`176 Stmts, 0 Miss, 38 Branch, 0 BrPart`).
- `docs/qa/KAN-642/build-check.txt`: `ruff check .` (0), `ruff format --check .` (4337 files), `mypy` (1747 files, 0 issues), `lint-imports` (2 kept, 0 broken), `scripts.check_no_dashes --all` (0), `scripts.check_compose_networks` (PASS), `BUILD_CHECK_EXIT=0`.
- `docs/qa/KAN-642/ui-specialist-review.md` & `docs/qa/KAN-642/api-specialist-review.md`: `N/A - Non-UI / Non-API Internal Ticket`.
- `docs/qa/KAN-642/git-diff.patch`: Diff of `kanban/` against `main`.
- `docs/qa/KAN-642/changed-files-manifest.txt`: SHA-256 manifest verified via `sha256sum -c`.
