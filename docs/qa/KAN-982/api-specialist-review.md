# KAN-982 Round-2 API and Architecture Specialist Review

- **Verdict:** APPROVED
- **Branch Commit Audited:** 3f5544ab1 (feat/KAN-982 pre-merge head; target-file SHA-256 digests anchored in docs/qa/KAN-982/changed-files-manifest.txt)
- **Scope:** Read-only verification of `scripts/testdb_up.sh`, `scripts/testdb_down.sh`, `docker-compose.test.yml`, `scripts/slice1_live_companions.py`, `scripts/tests/test_workout_companions_security.py`, and `docs/qa/KAN-982/`.

## Findings

1. **`scripts/testdb_up.sh` and `scripts/testdb_down.sh` (PASS):**
   - `UID_NOW`/`GID_NOW` vs `PG_UID`/`PG_GID` CI root handling is sound: root (`uid=0`) runs PG16 as `999:0` with `SOCK_MODE=770` (`0770` dir owned by `999:0`, config dir `0750` `999:0`, `pg_pw` `0600` `999:0`), while non-root runs as `UID_NOW:GID_NOW` with `SOCK_MODE=700`.
   - `resolve_mount_arg` uses `while IFS='|' read -r mtype mname msrc mdst` with matching `%s|%s|%s|%s\n` Docker inspect format, avoiding empty `.Name` field-shift bugs on bind mounts while supporting both `bind` and named `volume` subpath mounts.
   - Full ancestor-symlink walks (`validate_abs_path` and `validate_abs_no_symlinks`), slug regexes (`^[a-z0-9-]+$`), `--cap-drop=ALL`, `no-new-privileges:true`, resource limits, `listen_addresses=`, `scram-sha-256`, and `SO_PEERCRED` peer usermaps are intact. Zero `0777`, `trust`, or `--volumes-from`.
   - Note: `testdb_up.sh` relies on `validate_abs_path` restricting `WS_SOCK_DIR`/`CFG_DIR` to `^/[a-zA-Z0-9._/-]+$`, preventing comma injection in `--mount` options. No issues found in teardown ownership checks.

2. **`docker-compose.test.yml` (PASS):**
   - `unix_socket_permissions` defaults to `0700` via `${KB_TEST_PG_SOCK_MODE:-0700}`.
   - Non-root user, `cap_drop: ["ALL"]`, `no-new-privileges:true`, memory/pids/cpu limits, `listen_addresses=`, `/run/kb-pgsock` socket mount, and `scram-sha-256` with `POSTGRES_PASSWORD_FILE` match `testdb_up.sh`.

3. **`scripts/slice1_live_companions.py` (PASS):**
   - `_is_valid_loopback_redirect_uri` strictly rejects empty URIs, backslashes, control characters (`<= 0x20` including space, and `0x7F`), `@` in `netloc`, trailing `:`, userinfo, fragments, non-`http`/`https` schemes, non-integer or out-of-range ports (`1..65535`), and non-loopback hosts. Exact allowlist matching is enforced when `allowed_redirect_uris` is supplied.
   - OAuth/OIDC `/oauth/authorize`, `/oauth/token` (16 KiB cap, Basic/form auth, single-use code, `client_id`/`redirect_uri` match, mandatory PKCE `S256`), and POST-only authenticated `/set_verified` are properly enforced.

4. **Tests (`scripts/tests/test_workout_companions_security.py`) (PASS):**
   - Covers static and live RLS/grant checks for `seed_rls_demo.sql`, `testdb_up.sh`/`testdb_down.sh` validation including ancestor-symlink refusal, `capture_kan413_screenshots.mjs` argv/loopback/stdin bounds, `kan413_workout_runner.py` helpers, `oidc_jwks_companion.py` cert/symlink/payload/HTTPS flows, and `_is_valid_loopback_redirect_uri` edge cases plus full OAuth/PKCE flows.

5. **QA Packet (`docs/qa/KAN-982/`) (PASS):**
   - `build-check.txt`: `bash -n`, `shellcheck`, `node --check`, `ruff check .`, `ruff format --check .`, `mypy` (1948 files), and `scripts.check_no_dashes --all` all exited `0`.
   - `unit-test-results.txt`: `23 passed in 9.99s` with `-W error` (0 warnings), `scripts/oidc_jwks_companion.py` at 95% branch+statement coverage, isolated `uid=1000` (`0700`) socket proof, and root (`uid=0`, `0770` `postgres:root`) CI-container proof confirming `kanban_test` connection and `uid=65534` (`Permission denied`) rejection (`EXIT_CODE=0`).
   - `changed-files-manifest.txt`: 15 SHA-256 digests present.
   - `message-to-reality-checker.md`: contains explicit non-destructive attestation confirming `k.hackedyour.info`, `192.168.1.101`, and `inferrence1` were never touched.
   - `ui-specialist-review.md`: `N/A - Non-UI Ticket`.

Branch Commit Audited: 3f5544ab1 (feat/KAN-982 pre-merge head; target-file SHA-256 digests anchored in docs/qa/KAN-982/changed-files-manifest.txt)


---

# Round-2 Security Review: KAN-982 [SEC-RESRC-003]

Verdict: APPROVED
Branch Commit Audited: 3f5544ab1 (feat/KAN-982 pre-merge head; target-file SHA-256 digests anchored in docs/qa/KAN-982/changed-files-manifest.txt)

Scope Note: Read-only subagent sandbox does not provide shell execution for `git show` / `git diff`; all verifications were performed directly against the actual worktree source files and `docs/qa/KAN-982/` artifacts under `/home/adamoutler/.gemini/antigravity-cli/worktrees/e30c0015-350b-457d-871f-bf850d93a6d9/swarm-b-kan982-4bafe282`.

## Round-1 Findings Closure Table

| # | Severity | Finding | Status | Evidence Verified |
|---|----------|---------|--------|-------------------|
| 1 | CRITICAL | `testdb_up.sh`, `testdb_down.sh`, `docker-compose.test.yml` uid 0 vs 999 CI fix | CLOSED | `scripts/testdb_up.sh` separates `PG_UID`/`PG_GID` from `UID_NOW`/`GID_NOW` (L207-L218): when `UID_NOW == 0`, sets `PG_UID=999`, `PG_GID=0`, `SOCK_MODE=770`; otherwise uses `UID_NOW:GID_NOW` and `SOCK_MODE=700`. `ensure_private_dir` (L85-L102) permits mode `700`/`770` owned by `0:0` or `${pg_uid}:0` ONLY when `uid_now == 0`, and enforces strict `700` owned by `uid_now` otherwise. `write_private_config_dir` (L153-L157) sets `CFG_DIR` to `0750` and `pg_pw` to `0600` when `uid_now == 0`. `pg_ident.conf` (L135-L143) maps `root` and `postgres` (plus `kanban_peer` for non-0/999 UIDs). `docker-compose.test.yml` (L27) defaults `KB_TEST_PG_SOCK_MODE` to `0700`. `resolve_mount_arg` (L168-L177) uses `IFS='|'`. `docs/qa/KAN-982/unit-test-results.txt` proves `uid=1000` (`0700`, `23 passed in 9.99s`) and `uid=0` (`0770 postgres:root`, connected as `kanban_test`) connect cleanly while `uid=65534` is rejected (`Permission denied`, `EXIT_CODE=0`). |
| 2 | MEDIUM | Ancestor-symlink walk in `testdb_up.sh` and `testdb_down.sh` (incl. before `rm -rf CFG_DIR`) | CLOSED | `validate_abs_path` (`scripts/testdb_up.sh` L46-L56) and `validate_abs_no_symlinks` (`scripts/testdb_down.sh` L8-L22) walk every prefix component via `IFS='/'` and reject any symlink segment. `testdb_down.sh` checks `validate_abs_no_symlinks` on `SOCKET_DIR` (L60, L94), `SAVED_CFG` (L72), and `CFG_DIR` directly before `rm -rf "${CFG_DIR}"` (L91-L92). `scripts/tests/test_workout_companions_security.py` (L275-L298) verifies both parent-symlink rejection in `testdb_up.sh` (no child created) and `testdb_down.sh` refusal to delete `CFG_DIR` behind a symlink (`keep.txt` preserved). |
| 3 | LOW | `_is_valid_loopback_redirect_uri` hardening in `scripts/slice1_live_companions.py` | CLOSED | `scripts/slice1_live_companions.py` (L93-L119) rejects empty values, `\`, control/space chars (`ord(c) <= 0x20` or `ord(c) == 0x7F`), `@` in `netloc`, trailing `:`, `username`/`password`, ports outside `1..65535`, fragments, and non-loopback hosts. Unit tests at `scripts/tests/test_workout_companions_security.py` (L756-L781) cover each rejection case. |
| 4 | INFO | `docs/qa/KAN-982/` packet hygiene | CLOSED | `unit-test-results.txt` ran with `-W error` (`0` warnings, `23 passed in 9.99s`, `scripts/oidc_jwks_companion.py` at `95%` branch coverage). `build-check.txt` reports `EXIT_CODE=0` across `bash -n`, `shellcheck`, `node --check`, `ruff check`, `ruff format --check`, `mypy`, and `scripts.check_no_dashes --all`. `message-to-reality-checker.md` (L51) includes explicit non-destructive attestation for `k.hackedyour.info`, `192.168.1.101`, and `inferrence1`. No secrets leaked and no em-dashes/en-dashes present. `changed-files-manifest.txt` anchors SHA-256 digests for all 15 files. |

## Non-Blocking Informational Notes

- `scripts/testdb_down.sh` L97 executes `rm -rf .kb-pgsock .kb-pgcfg-kanban-pg-test-*` relative to CWD. Safe in standard CI/workspace roots; no action required for KAN-982.
- `scripts/slice1_live_companions.py` L328/L354/L370/L568 contain static loopback-only test fixture credentials (`127.0.0.1`), which are non-production mock values.
