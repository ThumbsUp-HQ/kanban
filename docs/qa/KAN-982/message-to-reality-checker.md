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
   - Updated `agent/cli_commands/validate_sparkle.py` to pass `p_workspace_id` (`lookup_principal_by_handle(:ws_id, :h)`), keeping CLI lookup and `seed_rls_demo.sql` in sync (using `--workspace-id` if present, `KANBAN_DEMO_WORKSPACE_ID`, or `get_default_workspace_id()`).

2. **Test Database Lifecycle (`scripts/testdb_up.sh`, `scripts/testdb_down.sh`, `docker-compose.test.yml`):**
   - Validated `CI_JOB_NAME`, `KB_TEST_RUN_ID`, and `GITHUB_RUN_ID-GITHUB_RUN_ATTEMPT` against `^[a-z0-9-]+$`.
   - Validated socket/config directory paths against `^/[a-zA-Z0-9._/-]+$`, rejecting `..` traversal, redundant slashes, and any symlink or ancestor-symlink prefix component (walked in both `testdb_up.sh` and `testdb_down.sh` before `rm -rf`).
   - Eliminated `0777` and `POSTGRES_HOST_AUTH_METHOD=trust`; mounted socket at `/run/kb-pgsock` (bypassing PG entrypoint `chmod 03775 /var/run/postgresql`) with `KB_TEST_PG_SOCK_MODE` (`0700` owned by `UID_NOW` for non-root, or `PG_UID=999 PG_GID=0` with `0770` `999:0` when `UID_NOW == 0` in CI containers), `listen_addresses=`, ephemeral CSPRNG `0600` `pg_pw` (`scram-sha-256` host), and kernel-verified `SO_PEERCRED` `peer map=kb_test_map` (`root`, `postgres`, and non-0/999 `kanban_peer`).
   - Replaced `--volumes-from "${CID}"` with targeted dedicated Docker mount resolution (`resolve_mount_arg` with `|` delimiter supporting `bind` and `volume` subpath mounts).
   - Enforced non-root `--user "${PG_UID}:${PG_GID}"`, `--rm`, `--cap-drop=ALL`, `--security-opt=no-new-privileges:true`, `--memory=2g`, `--pids-limit=256`, and `--cpus=2`.
   - Preserved `KB_TEST_PGHOST`/`KB_TEST_PGSOCKET_DIR` `GITHUB_ENV` exports and matched run-specific container/config teardown in `scripts/testdb_down.sh`.

3. **Workout Runners & Mock OIDC Companions:**
   - `scripts/capture_kan413_screenshots.mjs`: rejected legacy argv secrets (exit 2) before loading Playwright; loaded `admin_cookie`/`admin_csrf` strictly from `KB_ADMIN_COOKIE`/`KB_ADMIN_CSRF` env vars or bounded (64 KiB) stdin JSON; enforced loopback-only `SERVER_URL`.
   - `scripts/kan413_workout_runner.py`: switched to CSPRNG `secrets.token_bytes(32)` keys, `0o700` `mkdtemp` socket/log dirs, `O_NOFOLLOW`/`0o600` log creation, stdin JSON credential handoff to screenshot script, and `finally:` cleanup closing log handles, removing temp dirs (`state_dir`, `replay_state_dir`, `log_dir`, `owned_pg_socket_dir`), and `kill()` fallback on `TimeoutExpired`.
   - `scripts/oidc_jwks_companion.py`: replaced predictable `/tmp/kan418-oidc-certs` with `0o700` `mkdtemp` cleaned in `stop()`, wrote keys atomically with `0o600` (rejecting symlinks), required bearer/`X-Mint-Token` auth (`hmac.compare_digest`) on `POST /mint-token`, allowlisted kwargs and blocked reserved JWT claim overrides, bounded `Content-Length` (16 KiB -> 413), and returned generic error JSON strings.
   - `scripts/slice1_live_companions.py`: wrote `server.key` atomically `0o600` in `0o700` `tmp_dir` cleaned in `LiveOidcCompanion.stop()`; validated `redirect_uri` against loopback allowlist (rejecting control chars `<= 0x20` / `0x7F`, `@` in netloc, trailing `:`, and ports outside `1..65535`) and URL-encoded `code`/`state`; enforced body cap (16 KiB), client authentication (Basic or form), single-use `code`, `client_id`/`redirect_uri` match, and mandatory PKCE `S256` on `/oauth/token`; restricted `/set_verified` to authenticated `POST` only.

## Turn-1 Primary Source Files

- `examples/sparkle/seed_rls_demo.sql` `L140-L186` (47 lines): `app_rls_reader` check, `DROP FUNCTION`, workspace-isolated `SECURITY DEFINER` helpers, `OWNER TO kanban_migrator`, `REVOKE ALL ... FROM PUBLIC`.
- `agent/cli_commands/validate_sparkle.py` `L411-L428` (18 lines): passes `p_workspace_id` to `lookup_principal_by_handle(:ws_id, :h)`.
- `scripts/testdb_up.sh` `L210-L250` (41 lines): `UID_NOW == 0` `PG_UID=999` `PG_GID=0` `SOCK_MODE=770` vs non-root `0700`, `--cap-drop=ALL`, `no-new-privileges`, resource limits, `scram-sha-256`.
- `scripts/testdb_down.sh` `L1-L35` (35 lines): ancestor-symlink walk (`validate_abs_no_symlinks`), strict `CI_JOB_NAME`/`KB_TEST_RUN_ID` slug validation, safe teardown.
- `docker-compose.test.yml` `L10-L48` (39 lines): hardened non-root PG16 compose definition with `KB_TEST_PG_SOCK_MODE`, `scram-sha-256`, resource limits, and zero `trust`/`0777`.
- `scripts/capture_kan413_screenshots.mjs` `L14-L35` (22 lines): argv secret rejection and stdin/env credential loader.
- `scripts/kan413_workout_runner.py` `L44-L76` (33 lines): `0o700` temp dirs, `0o600` `O_NOFOLLOW` log helper, `TimeoutExpired` `kill()` fallback, argv-free screenshot command.
- `scripts/oidc_jwks_companion.py` `L167-L200` (34 lines): strict `/mint-token` kwarg allowlist and reserved-claim override protection.
- `scripts/slice1_live_companions.py` `L93-L118` (26 lines): loopback `redirect_uri` allowlist (`parts.port` check) and URL-encoded query helper.
- `scripts/tests/test_workout_companions_security.py` `L55-L85` (31 lines): live RLS demo SQL and security companion verification tests.
- `docs/qa/KAN-982/unit-test-results.txt` `L1-L20` (20 lines): isolated `testdb_up.sh` and `0700` socket proof.
- `docs/qa/KAN-982/build-check.txt` `L1-L13` (13 lines): verbatim `bash -n`, `shellcheck`, `node --check`, `ruff check`, `ruff format --check`, `mypy`, `check_no_dashes --all` (`EXIT_CODE=0`).

## Verification Results & Coverage Notes

- `docs/qa/KAN-982/unit-test-results.txt`: isolated normal-user (`uid=1000`, `0700`) `testdb_up.sh`, zero-env `pytest database/tests/test_p1_14_rls_catalog.py scripts/tests/test_workout_companions_security.py -q -W error --cov=scripts.oidc_jwks_companion --cov-branch --cov-report=term-missing` (`23 passed in 9.99s`, `0` warnings, `oidc_jwks_companion.py` at **95%**), `testdb_down.sh`, plus root (`uid=0`, `0770` `999:0`) CI-container `testdb_up.sh` connection proof and `uid=65534` (`nobody`) rejection proof (`EXIT_CODE=0`).
- `docs/qa/KAN-982/build-check.txt`: `bash -n`, `shellcheck` (both scripts via `koalaman/shellcheck:stable`), `node --check`, `ruff check .`, `ruff format --check .`, `mypy` (1948 source files), and `scripts.check_no_dashes --all` all exited `0`.
- **Non-Destructive Attestation:** All tests ran strictly against local hermetic Docker/ephemeral fixtures; `k.hackedyour.info`, `192.168.1.101`, and `inferrence1` were never touched.
