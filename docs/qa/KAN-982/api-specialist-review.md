## Round-4 Security Re-Audit (9b41445bc): APPROVED

- `test_kan413_run_workouts_finally_cleans_owned_temp_dir_on_exception` (`:555`) exercises real `run_workouts()` `finally:` cleanup on exception (zero DB/network calls, zero raw secrets).
- Explicit missing PKCE `code_verifier` assertion (`:933`) verifies HTTP `400` fail-closed rejection.
- Exact `file:line` pointers for `testdb_up.sh`, `oidc_jwks_companion.py`, `slice1_live_companions.py`, `kan413_workout_runner.py`; honest coverage (`kan413_workout_runner` 23%, `oidc_jwks_companion` 95%, `slice1_live_companions` 55%, combined 53%; `25 passed in 10.79s`, `OVERALL_EXIT_CODE=0`).

---

# API & Security Specialist Review: KAN-982 (commit `efc5fe1cd343aed6d62568de348e923fd85b1149`)

## Verified Source Citations
- `scripts/capture_kan413_screenshots.mjs:14-33`:
  - Strictly requires exactly 3 positional arguments (`rawArgs.length !== 3`), rejecting leading-dash flags (`arg.startsWith('-')`), `=` in either output directory (`isSafeOutputDir` at `:18-20`), and sensitive flags/key-value/bearer strings via `FORBIDDEN_ARGV_PATTERN` (`:15-16`: `cookie`, `csrf`, `session`, `token`, `secret`, `password`, `auth`, `-c`, `kb_session=`, `kb_csrf=`, `authorization=`, `bearer `).
  - Exits with code `2` and a generic usage message (never echoing argv values) at `:28-32` before Playwright is loaded (`require(.../@playwright/test)` is deferred inside `run()` at `:116`).
- `scripts/capture_kan413_screenshots.mjs:36-80`:
  - `loadSecretsFromEnvOrStdin()` loads credentials strictly from `KB_ADMIN_COOKIE`/`KB_ADMIN_CSRF` env vars or bounded stdin JSON capped at `MAX_STDIN_BYTES = 64 * 1024` (`:36`, `:60-63`), exiting `2` on oversize or malformed JSON without echoing stdin content.
- `scripts/capture_kan413_screenshots.mjs:82-95`:
  - Enforces `http:`/`https:` loopback-only `SERVER_URL` (`127.0.0.1`, `localhost`, `::1`, `[::1]`).
- `scripts/tests/test_workout_companions_security.py:370-450`:
  - `test_capture_screenshots_rejects_argv_secrets_and_bad_inputs` verifies exit code `2` and zero secret echoing for legacy 5-arg invocation, `--cookie=kb_session=abc`, `--admin-cookie=...`, `--admin-csrf=...`, `--token=...`, `--secret=...`, `--password=...`, `cookie=...`, `Authorization=Bearer ...`, `-c`, `out=with-equals`, non-loopback host, invalid URL, empty stdin, and malformed JSON stdin.

## Findings
- argv credential exposure is blocked fail-closed before Playwright loads, with bounded stdin parsing and loopback-only URL enforcement.
- Negative tests cover all sensitive argv patterns and confirm exit code `2` with zero secret echo.

**Verdict:** `APPROVED`

## Round-3 Security Re-Audit (64ed50153)

Verdict: **APPROVED**

- `docs/tickets/publish_to_board.py` (L255,257,258,299,320) strict mypy fixes (zero behavioral change; repo-wide `uv run mypy --no-incremental` EXIT 0).
- Honest coverage (`oidc_jwks_companion.py` 95%, `slice1_live_companions.py` 55%, `kan413_workout_runner.py` 17%, 24/24 PG16 `-W error`), `build-check.txt` `OVERALL_EXIT_CODE=0`, zero secrets/dashes.
