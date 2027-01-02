# API and Security Specialist Review: KAN-982 (Round 6)

- **Ticket:** `KAN-982` (`[SEC-RESRC-003] Harden testdb_up.sh Sockets/Auth, Demo SQL SECURITY DEFINER, and Workout Companions`)
- **Reviewed Code Commit:** `68435635c` (Note: the immediately following chore(qa) commit modifies ONLY docs/qa/* proof files and zero production/test files; verified via git diff --stat 68435635c..HEAD -- ':!docs/qa/' being empty.)
- **Scope:** All 8 target implementation files + `docker-compose.test.yml` + `scripts/tests/test_workout_companions_security.py` + `database/tests/test_p1_14_rls_catalog.py`.

## Per-File Security Audit (Exact `file:line` Citations)

1. **`scripts/testdb_up.sh`**
   - Strict input and ancestor-symlink validation (`validate_slug` `:26-32`, `validate_abs_path` `:34-57`, `ensure_private_dir` `:59-103`).
   - Ephemeral CSPRNG password with `umask 077` and `0600` mode replacing `trust` auth (`:147-151`), paired with `scram-sha-256` host auth and kernel-verified `SO_PEERCRED` peer usermap (`pg_hba.conf` `:129-133`, `pg_ident.conf` `:135-143`).
   - Strict socket directory permissions (`0700` non-root, `0770` owned by `999:0` when `UID_NOW == 0`; zero `0777`) at `:210-218`.
   - Eliminated `--volumes-from` in favor of targeted dedicated mount resolution (`resolve_mount_arg` `:160-205`, invoked `:257-264`).
   - Hardened container runtime flags (`--rm`, `--user`, `--cap-drop=ALL`, `--security-opt=no-new-privileges:true`, `--memory=2g`, `--pids-limit=256`, `--cpus=2`, `listen_addresses=`, `unix_socket_permissions=0${SOCK_MODE}`) at `:267-289`.
   - Negative probes confirm zero `0777`, zero `trust`, and zero `--volumes-from` in code (`docs/qa/KAN-982/negative-probes.txt`).

2. **`scripts/testdb_down.sh`**
   - Ancestor-symlink walk (`validate_abs_no_symlinks` `:8-22`) and strict slug regex checks (`CI_JOB_NAME` `:24-28`, `KB_TEST_RUN_ID` `:30-36`).
   - Ownership check before accepting `.pg_cfg_dir` (`:70-78`), targeted container/compose teardown (`:81-89`), and symlink-validated cleanup preserving unrelated local dirs (`:91-104`).

3. **`docker-compose.test.yml`**
   - Non-root user (`:12`), `cap_drop: ["ALL"]` (`:13`), `security_opt: ["no-new-privileges:true"]` (`:14`), resource limits (`mem_limit`, `pids_limit`, `cpus` `:15-17`).
   - `listen_addresses=` (`:25`), `unix_socket_permissions=${KB_TEST_PG_SOCK_MODE:-0700}` (`:27`), `POSTGRES_PASSWORD_FILE: /run/kb-pg-cfg/pg_pw` (`:35`), `POSTGRES_HOST_AUTH_METHOD: scram-sha-256` (`:36`), and `POSTGRES_INITDB_ARGS: "--auth-local=peer --auth-host=scram-sha-256"` (`:37`).

4. **`examples/sparkle/seed_rls_demo.sql`**
   - Drops legacy 1-argument cross-workspace signature `public.lookup_principal_by_handle(text)` (`:144`).
   - Both `public.lookup_principal_by_handle(uuid, text)` (`:146-168`) and `public.lookup_project_by_identifier(uuid, text)` (`:170-186`) set `search_path = pg_catalog, public`, enforce `WHERE p_workspace_id IS NOT NULL` (`:156`, `:179`) plus `workspace_id = p_workspace_id` (`:157-158`, `:180`), assign explicit owner `kanban_migrator` (`:166`, `:184`), `REVOKE ALL ... FROM PUBLIC` (`:167`, `:185`), and `GRANT EXECUTE ... TO kanban_app` (`:168`, `:186`).
   - Full verbatim SQL block captured in `docs/qa/KAN-982/negative-probes.txt` (Probe 5).

5. **`agent/cli_commands/validate_sparkle.py`**
   - Passes explicit `ws_id_arg` to `lookup_principal_by_handle(:ws_id, :h)` (`:412-425`) instead of the removed 1-arg signature.

6. **`scripts/capture_kan413_screenshots.mjs`**
   - Strictly accepts 3 positional arguments (`<SERVER_URL> <OUT_DIR1> <OUT_DIR2>`), rejects flags starting with `-`, rejects `=` in output dirs, and rejects cookie/csrf/session/token/secret/password/auth/bearer tokens in `argv` with exit code `2` (`:14-33`).
   - Negative probe confirms zero `process.argv[4+]` or inline secret assignments (`docs/qa/KAN-982/negative-probes.txt`, Probe 4).

7. **`scripts/kan413_workout_runner.py`**
   - Ephemeral 32-byte CSPRNG keys via `secrets.token_bytes(32)` (`:39-41`).
   - Mode-`0o700` temp dir (`create_private_temp_dir` `:44-48`), `O_NOFOLLOW`/`0o600` exclusive log file (`open_private_log_file` `:51-55`), process teardown with `kill()` fallback (`terminate_process` `:58-67`), argv-free screenshot command + stdin JSON payload (`:70-86`), `resolve_pg_socket_dir` (`:90-97`), and `finally:` cleanup disposing DB engine, closing handles, terminating child processes, and deleting owned temp dirs (`:1013-1024`).

8. **`scripts/oidc_jwks_companion.py`**
   - Mode-`0o700` cert dir and symlink-safe atomic `0o600` key writes (`_ensure_private_dir` `:44-55`, `_write_file_atomic` `:58-76`, key modes `:111-157`).
   - Strict `/mint-token` payload allowlist and `RESERVED_JWT_CLAIMS` override block (`_validate_mint_payload` `:167-210`).
   - Constant-time `verify_mint_auth` (`:242-252`), mandatory auth check returning `401` (`:339-344`), and integer/non-negative/`MAX_MINT_BODY_BYTES` `Content-Length` bounds returning `400`/`413` (`:346-358`).

9. **`scripts/slice1_live_companions.py`**
   - Symlink-safe atomic `0o600` key writes (`_write_private_text_atomic` `:70-89`, cert generation `:223-227`, atomic writes `:229-231`).
   - Loopback `redirect_uri` allowlist rejecting non-loopback hosts, control chars, `@`, trailing `:`, invalid ports, and fragments (`_is_valid_loopback_redirect_uri` `:93-120`).
   - `/oauth/authorize` loopback and PKCE `S256` enforcement (`:637-651`).
   - `/oauth/token` body size cap (`:666-693`), client auth (`:697-708`), single-use code replay rejection via `self.issued_codes.pop` (`:717-722`), mandatory PKCE `S256` verification incl. missing/wrong/non-ASCII verifier rejection (`:740-764`), and POST-only authenticated `/set_verified` (`:796-805`).

## Verification & Coverage Assessment

- **Static & repo gates (`docs/qa/KAN-982/build-check.txt`):** `bash -n`, `shellcheck` x2, `node --check`, and `make check` 7/7 (`ruff check`, `ruff format --check`, `mypy`, `lint-imports`, `check_no_dashes --all`, `check_docs_taxonomy`, `check-migrations --static-only`) all exit `0` (`OVERALL_EXIT_CODE=0`).
- **Unit & live PG16 tests (`docs/qa/KAN-982/unit-test-results.txt`):** `make testdb-up` (`EXIT=0`), `pytest -v -W error` (`26 passed in 11.28s`, `EXIT=0`), `make testdb-down` (`EXIT=0`), `OVERALL_EXIT_CODE=0`.
- **Honest Python coverage scope (full-file AND security-function coverage):** `pyproject.toml` `[tool.coverage.run]` (`:124-127`) omits `scripts/kan413_*.py`, `scripts/*_companion*.py`, and `scripts/slice1_*.py`. Measuring with an explicit minimal coverage config (`branch=true`, no omit) yields:
  - `scripts/oidc_jwks_companion.py`: `95%` full-file (259 stmts, 13 miss, 72 branch, 2 partial; only `__main__` lines `411, 420-431` uncovered; `100%` of KAN-982 security helper lines covered).
  - `scripts/slice1_live_companions.py`: `56%` full-file (450 stmts, 187 miss, 120 branch, 6 partial; `84-85` mid-write symlink race and `690` spoofed `Content-Length` body cap now covered; remaining uncovered lines are live LDAP/TCP harness code).
  - `scripts/kan413_workout_runner.py`: `31%` full-file (465 stmts, 330 miss, 28 branch, 3 partial; `finally:` cleanup lines `1013-1024` incl. `1015`, `1019`, `1024` all covered; remaining uncovered lines are live E2E workout orchestration).
  - Combined across those 3 Python harness/companion scripts: `57%` full-file (not claimed as `>=95%` overall).
- **Non-Python targets:** Validated via static/live tests, `bash -n`, `shellcheck`, `node --check`, and `negative-probes.txt`.

## Verdict

**PASS / APPROVED**
