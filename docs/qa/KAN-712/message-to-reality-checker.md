## Turn-1 Primary Source Files

Inspect these primary non-`docs/qa/` files directly via `repo_read_file` on Turn 1:

| File | Exact HEAD Line Range | Role |
| :--- | :--- | :--- |
| `kanban/security/ratelimit/base.py` | `L75-L142` | Primary Source |
| `kanban/security/ratelimit/decorator.py` | `L5-L17, L27-L103, L202-L208` | Primary Source |
| `kanban/tests/security/test_sec_perim_010.py` | `L1-L575` | Test |

---
# Verification Proof Packet - KAN-712 (SEC-PERIM-010)

## Summary of Changes
- **Target File 1:** `kanban/security/ratelimit/decorator.py`
  - Removed the insecure `b"\x00" * 32` fallback in `rate_limited` and replaced key resolution with `_derive_rate_limit_key()`.
  - Catches both `KeyMaterialError` and `ValueError` cleanly and fails closed with RFC 7807 `ProblemException(code="RATE_LIMIT_UNAVAILABLE", status=503)`.
  - Preserves hermetic `PYTEST_CURRENT_TEST` test-app isolation only when key material is unconfigured (`hmac_k is None`, not `UnicodeEncodeError`, and not `KeyMaterialError`) using a non-zero process-scoped random key (`_get_pytest_ephemeral_hmac_key()` via `secrets.token_bytes(32)`). Malformed keys, corrupt keyrings, or unset `PYTEST_CURRENT_TEST` always fail closed with HTTP `503 RATE_LIMIT_UNAVAILABLE`.
- **Target File 2:** `kanban/security/ratelimit/base.py`
  - Aligned `make_key()` env lookup in `_resolve_session_hmac_env()` to support `KANBAN_SESSION_HMAC_KEY`, `KB_SESSION_HMAC_KEY_B64`, and legacy `KB_SESSION_HMAC_KEY`, rejecting malformed or empty configured values deterministically with `KeyMaterialError` (and re-raising `KeyMaterialError` when `KANBAN_KEYRING_FILE` / `KB_KEYRING_PATH` is explicitly configured and invalid).
  - Replaced unescaped `\x1f` delimiter concatenation with unambiguous length-prefixed byte framing via `_frame_part()` (`f"{len(encoded)}:".encode("ascii") + encoded`) across `(policy.name, *parts)` so untrusted inputs containing `\x1f`, `:`, empty strings, or multi-byte UTF-8 sequences can never collide across multi-part buckets.
- **New Security Regression Suite:** `kanban/tests/security/test_sec_perim_010.py`
  - Category 1 (`test_sec_perim_010_happy_path_kb_session_hmac_key_b64_and_rate_limited`): Verifies `KB_SESSION_HMAC_KEY_B64` drives `make_key` and `rate_limited` end-to-end (200 then 429 `RATE_LIMITED`).
  - Category 2 (`test_sec_perim_010_missing_key_fails_closed_outside_pytest`, `test_sec_perim_010_malformed_env_key_fails_closed_with_503`, `test_sec_perim_010_pytest_fallback_never_uses_all_zero_key`, `test_sec_perim_010_invalid_explicit_key_corrupt_keyring_and_surrogate_fail_closed`, `test_sec_perim_010_multipart_delimiter_collision_impossible`): Proves fail-closed `503 RATE_LIMIT_UNAVAILABLE` outside `PYTEST_CURRENT_TEST` (for both `closed` and `open` backend fail modes), fail-closed `503` on malformed env keys across all three env var names even inside pytest, non-zero ephemeral test key under `PYTEST_CURRENT_TEST`, fail-closed `503` on short explicit keys / corrupt keyrings / UTF-16 surrogates, and zero delimiter collisions across `0x1f`, `:`, and differing arities.
  - Category 3 (`test_sec_perim_010_env_keyring_and_app_state_parity`, `test_sec_perim_010_standalone_vs_production_limiter_mode_parity`): Verifies identical key digests across `KB_SESSION_HMAC_KEY_B64`, `KANBAN_SESSION_HMAC_KEY`, `KB_SESSION_HMAC_KEY`, and `KB_KEYRING_PATH`, plus standalone (`PgRateLimiter`) vs production (`ValkeyRateLimiter`) wiring.
  - Category 4 (`test_sec_perim_010_concurrent_enforcement_and_fail_closed_boundary`, `test_sec_perim_010_key_length_and_arity_boundaries`, `test_sec_perim_010_app_state_async_key_func_and_backend_fail_modes`): Verifies concurrent bucket enforcement and fail-closed boundaries, 15-byte vs 16-byte key length boundaries, `RateLimitPolicy` validation boundaries, `app.state` caching, async `key_func`, and backend failure handling.

## Verification Evidence
- `docs/qa/KAN-712/unit-test-results.txt`:
  - Command 1 (`test_sec_perim_010.py` + `test_storage_and_url_contracts.py` with coverage): 37 passed in 12.65s; `kanban/security/ratelimit/base.py` = 100% (72 stmts, 0 miss, 22 branches, 0 partial), `kanban/security/ratelimit/decorator.py` = 98% (93 stmts, 0 miss, 38 branches, 2 partial), TOTAL = 99%.
  - Command 2 (`kanban/tests/security/` with `-W error`): 400 passed in 20.35s.
  - Command 3 (`test_local_login.py` + `test_webauthn.py` + `test_totp.py`): 37 passed in 22.26s.
- `docs/qa/KAN-712/build-check.txt`:
  - `uv run ruff check .`: All checks passed!
  - `uv run ruff format --check .`: 4225 files already formatted.
  - `uv run mypy`: Success: no issues found in 1713 source files.
  - `uv run lint-imports`: Contracts: 2 kept, 0 broken.
  - `uv run python -m scripts.check_no_dashes --all`: Exited 0.
- `docs/qa/KAN-712/ui-specialist-review.md`: N/A - Non-UI Internal Security Hardening Ticket.
- `docs/qa/KAN-712/api-specialist-review.md`: N/A - Non-API Internal Rate Limiter Key Hardening Ticket.
- `docs/qa/KAN-712/git-diff.patch`: Unified diff generated from `git show --format="" HEAD -- kanban/`.
- `docs/qa/KAN-712/changed-files-manifest.txt`: SHA-256 manifest of all modified/created files verified with `sha256sum -c`.
