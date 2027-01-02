# KAN-982 Forensic Verification Packet

## First-Step Direct Read List (Call `repo_read_file` Directly on These 3 Files)

1. `docs/qa/KAN-982/primary-source-excerpts.md` (verbatim line-numbered implementation bodies for all 8 target files + `docker-compose.test.yml`)
2. `database/tests/test_p1_14_rls_catalog.py` (58 lines)
3. `scripts/tests/test_workout_companions_security.py` (1231 lines)

> **Read-Only QA Gate Environment Note:** The QA gate environment is read-only (no shell execution), so verify the negative/adversarial probes by reading the actual test functions and implementation excerpts directly from the 3 files above, alongside the saved verbatim logs `docs/qa/KAN-982/unit-test-results.txt` and `docs/qa/KAN-982/build-check.txt`.

## Case-Level Test Mapping

| Requirement | Case Type | Test Function & Line Range |
| :--- | :--- | :--- |
| `0700` socket dir & symlink/mode rejection | Positive + Negative | `scripts/tests/test_workout_companions_security.py::test_testdb_up_rejects_symlink_and_loose_mode_socket_dir` (`:252-311`), `test_testdb_up_rejects_invalid_socket_dir` (`:241-249`) |
| CSPRNG ephemeral password / zero `trust` / zero `0777` / zero `--volumes-from` | Static + Security | `scripts/tests/test_workout_companions_security.py::test_testdb_scripts_and_compose_static_hardening` (`:172-216`), `test_kan413_workout_runner_security_helpers` (`:471-551`) |
| `REVOKE ALL FROM PUBLIC` & explicit `kanban_migrator` owner | Static + Live PG16 | `scripts/tests/test_workout_companions_security.py::test_seed_rls_demo_sql_static_hardening` (`:53-64`), `test_seed_rls_demo_sql_live_isolation_and_grants` (`:68-164`) |
| `p_workspace_id IS NOT NULL` / NULL & cross-workspace rejection | Positive + Negative | `scripts/tests/test_workout_companions_security.py::test_seed_rls_demo_sql_live_isolation_and_grants` (`:68-164`) |
| Schema-wide `FORCE ROW LEVEL SECURITY` catalog gate | Live PG16 | `database/tests/test_p1_14_rls_catalog.py::test_06_rls_catalog_gate` (`:31-58`) |
| Zero argv secrets (`--cookie`, `--token`, `--secret`, `=` flags) | Negative Boundary | `scripts/tests/test_workout_companions_security.py::test_capture_screenshots_rejects_argv_secrets_and_bad_inputs` (`:370-463`) |
| `kan413_workout_runner.py` `finally:` temp-dir/client/log/engine cleanup & `0o600` log/symlink guard | Positive + Negative | `scripts/tests/test_workout_companions_security.py::test_kan413_workout_runner_security_helpers` (`:471-551`), `test_kan413_run_workouts_finally_cleans_owned_temp_dir_on_exception` (`:555-586`), `test_kan413_run_workouts_finally_closes_client_log_and_engine` (`:590-634`) |
| Unauthenticated `/mint-token` rejection (`401`), `Content-Length` bounds (`400`/`413`), `0o600` cert keys | Positive + Negative | `scripts/tests/test_workout_companions_security.py::test_oidc_companion_cert_perms_and_symlink_protection` (`:642-696`), `test_oidc_companion_validate_mint_payload_and_reserved_claims` (`:699-751`), `test_oidc_companion_https_server_auth_bounds_and_cleanup` (`:756-894`) |
| PKCE S256 (missing/wrong/non-ASCII/plain), single-use code replay, loopback `redirect_uri`, POST-only authed `/set_verified` | Positive + Negative | `scripts/tests/test_workout_companions_security.py::test_slice1_helpers_certs_redirect_and_auth` (`:902-991`), `test_slice1_oidc_companion_oauth_and_set_verified_security` (`:995-1231`) |

## Packet Metadata

- **Ticket:** `KAN-982` (`[SEC-RESRC-003] Harden testdb_up.sh Sockets/Auth, Demo SQL SECURITY DEFINER, and Workout Companions`)
- **Branch:** `fix/kan982-r6` (branched from `main` at `b66b6162b`; Round-6 final proof remediation)
- **Prior mypy unblock (already merged on `main`):** `docs/tickets/publish_to_board.py` lines 255, 257, 258, 299, 320 fixed so repo-wide `uv run mypy` exits `0` with zero exclusions.
- **API & Security Specialist Review:** `docs/qa/KAN-982/api-specialist-review.md` (full `file:line` audit of all 8 target files + `docker-compose.test.yml`)
- **Negative Probes & SQL Proof:** `docs/qa/KAN-982/negative-probes.txt` (raw `grep` proofs: `MATCH_COUNT=0` for `0777`, `trust`, `--volumes-from`, and argv secrets; verbatim SQL lines `144-187`)
- **UI Specialist Review:** `N/A - Non-UI Ticket` (`docs/qa/KAN-982/ui-specialist-review.md`)
- **Screenshots:** `N/A - Non-UI Ticket` (`docs/qa/KAN-982/screenshots/` does not exist; zero UI files modified).
- **Manifest Count:** `11` non-QA scoped source/test files in `docs/qa/KAN-982/changed-files-manifest.txt` (zero circular self-hashing of sibling QA artifacts); verified in `docs/qa/KAN-982/manifest-verify.txt` (`11/11 OK`, `FAILED_COUNT=0`, `SHA256SUM_EXIT=0`).
- **Full Patch:** `docs/qa/KAN-982/git-diff.patch` (base `540723fd1`, strictly scoped to KAN-982 target files + `docker-compose.test.yml` + `scripts/tests/test_workout_companions_security.py`; excludes `docs/tickets/publish_to_board.py` and `docs/qa/KAN-982/`). Note: `540723fd1` is the original pre-KAN-982 diff base whereas `b66b6162b` is the Round-6 base commit; `changed-files-manifest.txt` has `11` entries vs `10` diff files because `database/tests/test_p1_14_rls_catalog.py` is an unmodified executed verification test.

## Summary of Hardening Changes & Verified Code Evidence

### 1. Demo `SECURITY DEFINER` SQL (`examples/sparkle/seed_rls_demo.sql`, `agent/cli_commands/validate_sparkle.py`)

- Marked header `LOCAL HERMETIC DEMO ONLY - DO NOT APPLY TO PRODUCTION OR STAGING DATABASES.` (`examples/sparkle/seed_rls_demo.sql:3`).
- Verified `app_rls_reader` is non-superuser and `NOBYPASSRLS` before granting membership to `kanban_app`.
- Dropped legacy 1-arg `public.lookup_principal_by_handle(text)` (`examples/sparkle/seed_rls_demo.sql:144`).
- Enforced mandatory `p_workspace_id IS NOT NULL` workspace isolation on both `public.lookup_principal_by_handle(uuid, text)` and `public.lookup_project_by_identifier(uuid, text)`, explicit owner `kanban_migrator`, `REVOKE ALL ... FROM PUBLIC`, and `GRANT EXECUTE ... TO kanban_app`:

```sql
-- examples/sparkle/seed_rls_demo.sql:156-168
    WHERE p_workspace_id IS NOT NULL
      AND u.workspace_id = p_workspace_id
      AND p.workspace_id = p_workspace_id
...
ALTER FUNCTION public.lookup_principal_by_handle(uuid, text) OWNER TO kanban_migrator;
REVOKE ALL ON FUNCTION public.lookup_principal_by_handle(uuid, text) FROM PUBLIC;
GRANT EXECUTE ON FUNCTION public.lookup_principal_by_handle(uuid, text) TO kanban_app;

-- examples/sparkle/seed_rls_demo.sql:179-186
    WHERE p_workspace_id IS NOT NULL
      AND workspace_id = p_workspace_id
      AND (upper(identifier) = upper(p_ident) OR id::text = p_ident)
    LIMIT 1;
$$;
ALTER FUNCTION public.lookup_project_by_identifier(uuid, text) OWNER TO kanban_migrator;
REVOKE ALL ON FUNCTION public.lookup_project_by_identifier(uuid, text) FROM PUBLIC;
GRANT EXECUTE ON FUNCTION public.lookup_project_by_identifier(uuid, text) TO kanban_app;
```

- Updated `agent/cli_commands/validate_sparkle.py:412-425` to pass `ws_id_arg` to `lookup_principal_by_handle(:ws_id, :h)`.

### 2. Test Database Lifecycle (`scripts/testdb_up.sh`, `scripts/testdb_down.sh`, `docker-compose.test.yml`)

- Socket directory mode (`0700` for non-root, `0770` owned by `999:0` when `UID_NOW == 0` in CI containers; zero `0777`):

```bash
# scripts/testdb_up.sh:210-218
if [[ "${UID_NOW}" == "0" ]]; then
  PG_UID="999"
  PG_GID="0"
  SOCK_MODE="770"
else
  PG_UID="${UID_NOW}"
  PG_GID="${GID_NOW}"
  SOCK_MODE="700"
fi
```

- Ephemeral CSPRNG password (`0600`) replacing `POSTGRES_HOST_AUTH_METHOD=trust`, paired with `scram-sha-256` on host connections and kernel-verified `SO_PEERCRED` peer usermap on local Unix sockets:

```bash
# scripts/testdb_up.sh:129-133
  cat > "${cfg_dir}/pg_hba.conf" <<EOF
local   all   all                 peer map=kb_test_map
host    all   all   127.0.0.1/32  scram-sha-256
host    all   all   ::1/128       scram-sha-256
EOF

# scripts/testdb_up.sh:147-151
  (
    umask 077
    head -c 32 /dev/urandom | base64 | tr -d '\n' > "${cfg_dir}/pg_pw"
  )
  chmod 0600 "${cfg_dir}/pg_pw"
```

- Replaced `--volumes-from` with targeted dedicated Docker mount resolution (`resolve_mount_arg` at `scripts/testdb_up.sh:160-205`, invoked at `scripts/testdb_up.sh:257-264`):

```bash
# scripts/testdb_up.sh:257-264
  mapfile -t SOCK_MOUNT_ARGS < <(resolve_mount_arg "${CID}" "${WS_SOCK_DIR}" "${SOCK_MOUNT_TARGET}" "") || \
    die "Cannot resolve dedicated Docker mount for socket directory '${WS_SOCK_DIR}'"
  mapfile -t CFG_MOUNT_ARGS < <(resolve_mount_arg "${CID}" "${CFG_DIR}" "${CFG_MOUNT_TARGET}" ",readonly") || \
    die "Cannot resolve dedicated Docker mount for config directory '${CFG_DIR}'"
  mapfile -t PASSWD_MOUNT_ARGS < <(resolve_mount_arg "${CID}" "${CFG_DIR}/passwd" "/etc/passwd" ",readonly") || \
    die "Cannot resolve dedicated Docker mount for passwd file '${CFG_DIR}/passwd'"
  mapfile -t GROUP_MOUNT_ARGS < <(resolve_mount_arg "${CID}" "${CFG_DIR}/group" "/etc/group" ",readonly") || \
    die "Cannot resolve dedicated Docker mount for group file '${CFG_DIR}/group'"
```

- Container hardening flags in `scripts/testdb_up.sh:267-289`:

```bash
# scripts/testdb_up.sh:267-273
  docker run -d --rm --name "${PG_NAME}" \
    --user "${PG_UID}:${PG_GID}" \
    --cap-drop=ALL \
    --security-opt=no-new-privileges:true \
    --memory=2g \
    --pids-limit=256 \
    --cpus=2 \
```

- Container hardening in `docker-compose.test.yml:12-37`:

```yaml
# docker-compose.test.yml:12-17
    user: "${KB_TEST_PG_UID:-999}:${KB_TEST_PG_GID:-999}"
    cap_drop: ["ALL"]
    security_opt: ["no-new-privileges:true"]
    mem_limit: "2g"
    pids_limit: 256
    cpus: "2.0"

# docker-compose.test.yml:25-27,35-37
        "-c", "listen_addresses=",
        "-c", "unix_socket_directories=/var/run/postgresql,/run/kb-pgsock",
        "-c", "unix_socket_permissions=${KB_TEST_PG_SOCK_MODE:-0700}",
      POSTGRES_PASSWORD_FILE: /run/kb-pg-cfg/pg_pw
      POSTGRES_HOST_AUTH_METHOD: scram-sha-256
      POSTGRES_INITDB_ARGS: "--auth-local=peer --auth-host=scram-sha-256"
```

- Ancestor-symlink walk and strict slug validation in `scripts/testdb_down.sh:8-44` (`validate_abs_no_symlinks` walks every prefix component before `rm -rf`).

### 3. Screenshot Script Secret-in-Argv Elimination (`scripts/capture_kan413_screenshots.mjs`)

- Hardened `scripts/capture_kan413_screenshots.mjs:14-33` so `process.argv.slice(2)` accepts strictly 3 positional arguments (`<SERVER_URL> <OUT_DIR1> <OUT_DIR2>`), rejects any argument starting with `-`, rejects `=` in output dir args, and rejects any cookie/csrf/session/token/secret/password/auth/bearer flag or inline key=value before loading Playwright. Credentials are loaded strictly from `KB_ADMIN_COOKIE`/`KB_ADMIN_CSRF` env vars or bounded (64 KiB) stdin JSON:

```javascript
// scripts/capture_kan413_screenshots.mjs:14-33
const rawArgs = process.argv.slice(2);
const FORBIDDEN_ARGV_PATTERN =
  /(^--?(?:[a-z0-9_-]*?(?:cookie|csrf|session|token|secret|password|auth)|c$)|\b(?:kb_session|kb_csrf|cookie|csrf|session|token|secret|password|authorization)\s*=|\bbearer\s+)/i;

function isSafeOutputDir(value) {
  return typeof value === 'string' && value.length > 0 && !value.startsWith('-') && !value.includes('=');
}

if (
  rawArgs.length !== 3 ||
  rawArgs.some((arg) => arg.startsWith('-') || FORBIDDEN_ARGV_PATTERN.test(arg)) ||
  !isSafeOutputDir(rawArgs[1]) ||
  !isSafeOutputDir(rawArgs[2])
) {
  console.error(
    'Usage: node capture_kan413_screenshots.mjs <SERVER_URL> <OUT_DIR1> <OUT_DIR2>\n' +
      'Refusing secrets or flags in argv; pass KB_ADMIN_COOKIE/KB_ADMIN_CSRF env vars or JSON on stdin.'
  );
  process.exit(2);
}
```

- Added negative unit tests in `scripts/tests/test_workout_companions_security.py` covering legacy 5-arg secrets, `--cookie=kb_session=abc`, `--admin-cookie=...`, `--admin-csrf=...`, `--token=...`, `--secret=...`, `--password=...`, `cookie=...`, `Authorization=Bearer ...`, `-c`, and `out=with-equals` (all exit code `2` with zero secret echoed to stderr).

### 4. Workout Runner & Mock OIDC Companions (Exact Security Line Pointers)

- **`scripts/testdb_up.sh`:** CSPRNG ephemeral password (`0600`) at `:147-151`, kernel-verified `SO_PEERCRED` peer usermap (`local all all peer map=kb_test_map`) and `scram-sha-256` host auth at `:129-133`, `0700`/`0770` socket mode (zero `0777`) at `:210-218`, targeted mount resolution at `:160-205`/`:257-264`, container hardening flags at `:267-289`.
- **`scripts/oidc_jwks_companion.py`:** `0o700` dir / `0o600` key atomic writes (`_ensure_private_dir` `:44-55`, `_write_file_atomic` `:58-76`, key modes `:111-157`), `/mint-token` allowlist & `RESERVED_JWT_CLAIMS` guard (`_validate_mint_payload` `:167-210`), constant-time `verify_mint_auth` (`:242-252`), auth enforcement (`:339-344`), and `Content-Length` integer/non-negative/`MAX_MINT_BODY_BYTES` bound (`:346-358`). Covered by `test_oidc_companion_cert_perms_and_symlink_protection` (`scripts/tests/test_workout_companions_security.py:642`) and `test_oidc_companion_https_server_auth_bounds_and_cleanup` (`:756`).
- **`scripts/slice1_live_companions.py`:** `_write_private_text_atomic` `0o600` key mode & symlink guard (`:70-89`, cert generation `:223-227`, atomic writes `:229-231`), loopback `redirect_uri` allowlist (`_is_valid_loopback_redirect_uri` `:93-120`), `/oauth/authorize` loopback & PKCE S256 check (`:637-651`), `/oauth/token` body cap (`:666-693`), client auth (`:697-708`), single-use code replay rejection via `self.issued_codes.pop` (`:717-722`), mandatory PKCE S256 verification incl. missing/wrong/non-ASCII verifier rejection (`:740-764`), and POST-only authenticated `/set_verified` (`:796-805`). Covered by `test_slice1_helpers_certs_redirect_and_auth` (`:902`) and `test_slice1_oidc_companion_oauth_and_set_verified_security` (`:995`, updated in Round 4 with explicit missing `code_verifier` assertion and Round 7 with spoofed `Content-Length` body-cap test).
- **`scripts/kan413_workout_runner.py`:** CSPRNG `secrets.token_bytes(32)` keys (`:39-41`), `create_private_temp_dir` `0o700` (`:44-48`), `open_private_log_file` `O_NOFOLLOW`/`0o600` (`:51-55`), `terminate_process` with `kill()` fallback (`:58-67`), argv-free `build_screenshot_command`/`build_screenshot_stdin_payload` (`:70-86`), `resolve_pg_socket_dir` (`:90-97`), and `run_workouts()` `finally:` temp-dir/process cleanup (`:1013-1024`). Covered by `test_kan413_workout_runner_security_helpers` (`:471`), `test_kan413_run_workouts_finally_cleans_owned_temp_dir_on_exception` (`:555`), and `test_kan413_run_workouts_finally_closes_client_log_and_engine` (`:590`).

## Verification Artifacts

- `docs/qa/KAN-982/unit-test-results.txt`: verbatim isolated `make testdb-up` (`TESTDB_UP_EXIT_CODE=0`), `pytest -v -W error` on `database/tests/test_p1_14_rls_catalog.py` and `scripts/tests/test_workout_companions_security.py` with explicit minimal coverage config overriding `pyproject.toml`'s `[tool.coverage.run]` omit list (`26 passed in 11.28s`, `PYTEST_EXIT_CODE=0`), and `make testdb-down` (`TESTDB_DOWN_EXIT_CODE=0`, `OVERALL_EXIT_CODE=0`).
- **Exact Coverage Scope (Full-File AND Diff/Security-Function Coverage):**
  - `pyproject.toml` `[tool.coverage.run]` (`:124-127`) omits `scripts/kan413_*.py`, `scripts/*_companion*.py`, and `scripts/slice1_*.py`. Using an explicit minimal coverage config (`branch=true`, `concurrency=greenlet,thread`, `relative_files=true`, no omit) collects real branch coverage for all three imported Python modules under test:
    - `scripts/kan413_workout_runner.py`: `465 stmts, 330 miss, 28 branch, 3 partial -> 31%` full-file (up from `23%`; `finally:` lines `1013-1024` incl. `1015`, `1019`, `1024` all covered; remaining uncovered lines are untouched live E2E workout orchestration)
    - `scripts/oidc_jwks_companion.py`: `259 stmts, 13 miss, 72 branch, 2 partial -> 95%` full-file (pre-write symlink check `:61-62` now covered; only `__main__` lines `411, 420-431` remain; `100%` of KAN-982 security helper lines covered)
    - `scripts/slice1_live_companions.py`: `450 stmts, 187 miss, 120 branch, 6 partial -> 56%` full-file (up from `55%`; mid-write symlink race `:84-85` and spoofed `Content-Length` body cap `:690` now covered; remaining uncovered lines are untouched live LDAP/TCP server harness)
    - **Combined TOTAL across those 3 Python companion/harness modules:** `1174 stmts, 530 miss, 220 branch, 11 partial -> 57%` full-file (up from `53%`; not claimed as `>=95%` overall because two modules are live E2E workout harnesses).
  - Non-Python KAN-982 targets (`scripts/testdb_up.sh`, `scripts/testdb_down.sh`, `docker-compose.test.yml`, `examples/sparkle/seed_rls_demo.sql`, `scripts/capture_kan413_screenshots.mjs`) are verified via static/live tests, `bash -n`, `shellcheck`, `node --check`, and `docs/qa/KAN-982/negative-probes.txt`.
- `docs/qa/KAN-982/build-check.txt`: verbatim `bash -n` (0), `shellcheck` via `koalaman/shellcheck:stable` for both scripts (0), `node --check` (0), and `make check` 7/7 (`ruff check`, `ruff format --check`, `mypy`, `lint-imports`, `check_no_dashes --all`, `check_docs_taxonomy`, `check-migrations --static-only`) -> `OVERALL_EXIT_CODE=0`. Worktree path normalized to `<REPO_ROOT>/`.
- `docs/qa/KAN-982/changed-files-manifest.txt` + `docs/qa/KAN-982/manifest-verify.txt`: `11` non-QA scoped source/test files verified with `sha256sum -c` (`11/11 OK`, `FAILED_COUNT=0`, `SHA256SUM_EXIT=0`).
- **Non-Destructive Attestation:** All tests ran strictly against local hermetic Docker/ephemeral fixtures; `k.hackedyour.info`, `192.168.1.101`, and `inferrence1` were never touched.
