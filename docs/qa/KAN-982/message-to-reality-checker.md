# KAN-982 Forensic Verification Packet

- **Ticket:** `KAN-982` (`[SEC-RESRC-003] Harden testdb_up.sh Sockets/Auth, Demo SQL SECURITY DEFINER, and Workout Companions`)
- **Branch:** `feat/KAN-982`
- **UI Specialist Review:** `N/A - Non-UI Ticket` (`docs/qa/KAN-982/ui-specialist-review.md`)
- **Full Patch:** `docs/qa/KAN-982/git-diff.patch` (excludes `docs/qa/`)

## Summary of Hardening Changes

1. **Demo `SECURITY DEFINER` SQL (`examples/sparkle/seed_rls_demo.sql`):**
   - Marked header `LOCAL HERMETIC DEMO ONLY - DO NOT APPLY TO PRODUCTION OR STAGING DATABASES.`
   - Added runtime `pg_catalog.pg_roles` guard verifying `app_rls_reader` is non-superuser and `NOBYPASSRLS` before `GRANT app_rls_reader TO kanban_app;`.
   - Dropped legacy 1-arg `public.lookup_principal_by_handle(text)` and created `public.lookup_principal_by_handle(p_workspace_id uuid, p_handle text)` with mandatory `p_workspace_id IS NOT NULL` isolation on both `users` and `principals`.
   - Removed `OR p_workspace_id IS NULL` from `public.lookup_project_by_identifier(p_workspace_id uuid, p_ident text)`.
   - Set explicit owner `kanban_migrator` and executed `REVOKE ALL ON FUNCTION ... FROM PUBLIC;` on both functions, granting `EXECUTE` only to `kanban_app`.
   - **Follow-up note (outside KAN-982 owned files):** `agent/cli_commands/validate_sparkle.py:415` still calls the legacy 1-arg `lookup_principal_by_handle(:h)` signature and must be updated to pass `workspace_id`.

2. **Test Database Lifecycle (`scripts/testdb_up.sh`, `scripts/testdb_down.sh`, `docker-compose.test.yml`):**
   - Validated `CI_JOB_NAME`, `KB_TEST_RUN_ID`, and `GITHUB_RUN_ID-GITHUB_RUN_ATTEMPT` against `^[a-z0-9-]+$`.
   - Validated socket/config directory paths against `^/[a-zA-Z0-9._/-]+$`, rejecting `..` traversal, redundant slashes, and symlinks; in local mode verified existing dir ownership matches `$(id -u)` and mode is strictly `0700` (removed blind `|| [[ -d ... ]]`).
   - Eliminated `0777` and `POSTGRES_HOST_AUTH_METHOD=trust`; mounted socket at `/run/kb-pgsock` (bypassing PG entrypoint `chmod 03775 /var/run/postgresql`) with `unix_socket_permissions=0700`, `listen_addresses=`, ephemeral CSPRNG `0600` `pg_pw` (`scram-sha-256` for host), and kernel-verified `SO_PEERCRED` `peer map=kb_test_map` for local Unix-socket test roles so zero-env `make testdb-up && uv run pytest ... && make testdb-down` continues working seamlessly.
   - Replaced `--volumes-from "${CID}"` with targeted dedicated Docker mount resolution (`resolve_mount_arg` supporting `bind` and `volume` subpath mounts).
   - Enforced non-root `--user "${UID_NOW}:${GID_NOW}"`, `--rm`, `--cap-drop=ALL`, `--security-opt=no-new-privileges:true`, `--memory=2g`, `--pids-limit=256`, and `--cpus=2`.
   - Preserved `KB_TEST_PGHOST`/`KB_TEST_PGSOCKET_DIR` `GITHUB_ENV` exports and matched run-specific container/config teardown in `scripts/testdb_down.sh`.

3. **Workout Runners & Mock OIDC Companions:**
   - `scripts/capture_kan413_screenshots.mjs`: rejected legacy argv secrets (exit 2) before loading Playwright; loaded `admin_cookie`/`admin_csrf` strictly from `KB_ADMIN_COOKIE`/`KB_ADMIN_CSRF` env vars or bounded (64 KiB) stdin JSON; enforced loopback-only `SERVER_URL`.
   - `scripts/kan413_workout_runner.py`: switched to CSPRNG `secrets.token_bytes(32)` keys, `0o700` `mkdtemp` socket/log dirs, `O_NOFOLLOW`/`0o600` log creation, stdin JSON credential handoff to screenshot script, and `finally:` cleanup closing log handles, removing temp dirs (`state_dir`, `replay_state_dir`, `log_dir`, `owned_pg_socket_dir`), and `kill()` fallback on `TimeoutExpired`.
   - `scripts/oidc_jwks_companion.py`: replaced predictable `/tmp/kan418-oidc-certs` with `0o700` `mkdtemp` cleaned in `stop()`, wrote keys atomically with `0o600` (rejecting symlinks), required bearer/`X-Mint-Token` auth (`hmac.compare_digest`) on `POST /mint-token`, allowlisted kwargs and blocked reserved JWT claim overrides, bounded `Content-Length` (16 KiB -> 413), and returned generic error JSON strings.
   - `scripts/slice1_live_companions.py`: wrote `server.key` atomically `0o600` in `0o700` `tmp_dir` cleaned in `LiveOidcCompanion.stop()`; validated `redirect_uri` against loopback allowlist (including `parts.port` validation) and URL-encoded `code`/`state`; enforced body cap (16 KiB), client authentication (Basic or form), single-use `code`, `client_id`/`redirect_uri` match, and mandatory PKCE `S256` on `/oauth/token`; restricted `/set_verified` to authenticated `POST` only.

## Turn-1 Primary Source Files

- `examples/sparkle/seed_rls_demo.sql` `L140-L186` (47 lines): `app_rls_reader` check, `DROP FUNCTION`, workspace-isolated `SECURITY DEFINER` helpers, `OWNER TO kanban_migrator`, `REVOKE ALL ... FROM PUBLIC`.
- `scripts/testdb_up.sh` `L195-L240` (46 lines): dedicated mount resolution, non-root `--cap-drop=ALL`, `no-new-privileges`, resource limits, `scram-sha-256`, `unix_socket_permissions=0700`.
- `scripts/testdb_down.sh` `L1-L30` (30 lines): strict `CI_JOB_NAME`/`KB_TEST_RUN_ID` slug validation and safe teardown setup.
- `docker-compose.test.yml` `L10-L48` (39 lines): hardened non-root PG16 compose definition with `0700` socket, `scram-sha-256`, resource limits, and zero `trust`/`0777`.
- `scripts/capture_kan413_screenshots.mjs` `L14-L35` (22 lines): argv secret rejection and stdin/env credential loader.
- `scripts/kan413_workout_runner.py` `L44-L76` (33 lines): `0o700` temp dirs, `0o600` `O_NOFOLLOW` log helper, `TimeoutExpired` `kill()` fallback, argv-free screenshot command.
- `scripts/oidc_jwks_companion.py` `L167-L200` (34 lines): strict `/mint-token` kwarg allowlist and reserved-claim override protection.
- `scripts/slice1_live_companions.py` `L93-L118` (26 lines): loopback `redirect_uri` allowlist (`parts.port` check) and URL-encoded query helper.
- `scripts/tests/test_workout_companions_security.py` `L55-L85` (31 lines): live RLS demo SQL and security companion verification tests.
- `docs/qa/KAN-982/unit-test-results.txt` `L163-L175` (13 lines): verbatim coverage summary (`23 passed in 10.60s`, `EXIT_CODE=0`).
- `docs/qa/KAN-982/build-check.txt` `L1-L13` (13 lines): verbatim `bash -n`, `shellcheck`, `node --check`, `ruff check`, `ruff format --check`, `mypy`, `check_no_dashes --all` (`EXIT_CODE=0`).

## Verification Results & Coverage Notes

- `docs/qa/KAN-982/unit-test-results.txt`: isolated `testdb_up.sh` (`drwx------` socket dir, `srwx------` socket file), zero-env `pytest database/tests/test_p1_14_rls_catalog.py scripts/tests/test_workout_companions_security.py -q -W error` -> **`23 passed in 10.60s`**, `testdb_down.sh`, `EXIT_CODE=0`.
- Coverage (via explicit `--cov-config` override without `pyproject.toml` omit):
  - `scripts/oidc_jwks_companion.py`: **95%** (remaining uncovered lines are `if __name__ == "__main__"` and defensive symlink race/thread-join paths).
  - `scripts/slice1_live_companions.py`: **55%** overall (all modified OIDC, atomic cert, and URL/auth helpers covered; untouched `LiveLdapCompanion` BER server `L245-542` accounts for uncovered lines).
  - `scripts/kan413_workout_runner.py`: **17%** overall (all added security helpers covered; live Docker/Uvicorn end-to-end `run_workouts()` accounts for uncovered lines).
- `docs/qa/KAN-982/build-check.txt`: `bash -n`, `shellcheck` (both scripts via `koalaman/shellcheck:stable`), `node --check`, `ruff check .`, `ruff format --check .`, `mypy` (1948 source files), and `scripts.check_no_dashes --all` all exited `0`.
