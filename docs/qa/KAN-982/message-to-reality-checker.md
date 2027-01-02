# KAN-982 Forensic Verification Packet

- **Ticket:** `KAN-982` (`[SEC-RESRC-003] Harden testdb_up.sh Sockets/Auth, Demo SQL SECURITY DEFINER, and Workout Companions`)
- **Branch:** `fix/kan982-r2` (branched from local `main` at `519c54030`)
- **UI Specialist Review:** `N/A - Non-UI Ticket` (`docs/qa/KAN-982/ui-specialist-review.md`)
- **Screenshots:** `docs/qa/KAN-982/screenshots/` does not exist (non-UI ticket; zero UI files modified).
- **Full Patch:** `docs/qa/KAN-982/git-diff.patch` (base `540723fd1`, excludes `docs/qa/`)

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

### 4. Workout Runner & Mock OIDC Companions

- `scripts/kan413_workout_runner.py:39-97`: CSPRNG `secrets.token_bytes(32)` keys, `0o700` `mkdtemp`, `O_NOFOLLOW`/`0o600` log creation, `build_screenshot_command` omitting secrets, `build_screenshot_stdin_payload` passing JSON via stdin, and `terminate_process` with `kill()` fallback on `TimeoutExpired`.
- `scripts/oidc_jwks_companion.py:167-210`: strict `/mint-token` kwarg allowlist and `RESERVED_JWT_CLAIMS` override protection.
- `scripts/slice1_live_companions.py:93-128`: loopback `redirect_uri` allowlist (`ALLOWED_LOOPBACK_HOSTS`, rejecting control chars, `@` in netloc, trailing `:`, invalid ports, and fragments) plus URL-encoded query appending.

## Verification Artifacts

- `docs/qa/KAN-982/unit-test-results.txt`: verbatim isolated `testdb_up.sh` (`SOCK_STAT=1000:126:700`, `TESTDB_UP_EXIT_CODE=0`), `pytest database/tests/test_p1_14_rls_catalog.py scripts/tests/test_workout_companions_security.py -q -W error` (`24 passed in 12.47s`, `PYTEST_EXIT_CODE=0`), and `testdb_down.sh` (`TESTDB_DOWN_EXIT_CODE=0`, `OVERALL_EXIT_CODE=0`).
- `docs/qa/KAN-982/build-check.txt`: verbatim `bash -n` (0), `shellcheck` via `koalaman/shellcheck:stable` for both scripts (0), `node --check` (0), `ruff check .` (0), `ruff format --check .` (0), `python -m scripts.check_no_dashes --all` (0), and `mypy` (1: 5 pre-existing errors exclusively in unrelated `docs/tickets/publish_to_board.py`; 0 errors in any KAN-982 file).
- `docs/qa/KAN-982/changed-files-manifest.txt`: recomputed last and verified with `sha256sum -c`.
- **Non-Destructive Attestation:** All tests ran strictly against local hermetic Docker/ephemeral fixtures; `k.hackedyour.info`, `192.168.1.101`, and `inferrence1` were never touched.
