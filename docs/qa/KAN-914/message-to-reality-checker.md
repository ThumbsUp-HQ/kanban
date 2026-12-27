# KAN-914 Verification Handoff (Round 3 - Proof Hardened)

Ticket: `KAN-914` (`[KB-AUDIT-SEC-AUTH-03]`)
Proof commit base: `3e80eb75173c35b6a3ab005bd6031ef6028e6871` (Round 2 `4da7f121`, base `745172bf`; Round 1 merged at `258cea04`; original pre-KAN-914 base `1f4a241c`)

## Summary of Changes

1. **Non-Bypass `kanban_app` `FORCE RLS` Proof (`kanban/tests/api/test_auth_mfa_fail_closed.py`):** Replaced superuser `pg_worker_db` execution in `test_group_granted_admin_enforces_last_factor_on_totp_and_webauthn_delete` with `api_env` HTTP requests (`DELETE /api/v1/auth/mfa/totp` and `DELETE /api/v1/auth/webauthn/credentials/{id}`) backed by non-bypass `kanban_app`. Added `_assert_non_bypass_kanban_app_rls` opening an explicit `build_dsn(..., user="kanban_app")` engine to verify `current_user == 'kanban_app'`, `rolsuper = False`, `rolbypassrls = False`, `relforcerowsecurity = True` on `role_bindings`, and transitive membership in `app_effective_principal_set()`. Parametrized over both direct-group `WORKSPACE_ADMIN` (downgraded to `WORKSPACE_MEMBER`) and nested-group `PROJECT_ADMIN` (`user -> child_group -> parent_group`, downgraded to `MEMBER`).
2. **Explicit Keyring Error Fail-Closed (`kanban/api/v1/auth_mfa.py`):** Added `_explicit_keyring_configured()` checking `KANBAN_KEYRING_FILE` / `KB_KEYRING_PATH` (matching `kanban/security/keys.py:507-508`). In `_get_auth_pepper` and `_get_session_hmac_key`, a `KeyMaterialError` raised while an explicit keyring file is configured is now re-raised immediately instead of silently falling through to environment variables; env fallback remains only when no keyring file is configured. Added regression tests in `kanban/tests/api/test_auth_mfa_fail_closed.py` covering corrupt JSON (`0600`) and permissive (`0644`) keyring files with env vars populated, plus `OSError` non-`KeyMaterialError` fallback assertions.
3. **Empty/Wildcard/Mixed `If-Match` Rejection (`kanban/workflows/engine.py`, `kanban/tests/workflows/test_if_match_strong_etag.py`):** Updated `TransitionEngine.execute_transition` to reject empty `client_hex` (`If-Match: ""`, `If-Match: "   "`, `If-Match: `) with `412 PRECONDITION_FAILED` even when `description_sha256` is empty/null. Added parametrized HTTP tests in `kanban/tests/workflows/test_if_match_strong_etag.py` for `""`, `"   "`, empty header, `*`, and comma-separated `"{etag}", W/"{etag}"`.
4. **Setup Token Docstring Alignment (`kanban/auth/setup.py`):** Updated `generate_setup_token` docstring from `^...$` to raw `\Akb_setup_[A-Za-z0-9_-]{43}\Z` to match `SETUP_TOKEN_REGEX`.
5. **Out-of-Scope Sibling Gap Tracked Separately:** `kanban/auth/mfa/policy.py:454-466` (`require_admin_aal2` lacking `OR principal_id = ANY(app_effective_principal_set())`) is intentionally unchanged in `KAN-914` and tracked separately in **`KAN-918`**.

## Coverage Results (Modified Lines & File-Level Totals)

From `docs/qa/KAN-914/unit-test-results.txt` (`HEAD=3e80eb75173c35b6a3ab005bd6031ef6028e6871`, full `kanban/tests/workflows/` suite plus all 10 auth/API test files including `kanban/tests/api/test_auth_mfa_fail_closed.py` and `kanban/tests/workflows/test_if_match_strong_etag.py`; **`312 passed in 290.24s`**, `-W error`, `--branch`, `EXIT=0`):
- **Modified lines (all 4 source files):** **`100%`** statement and branch coverage (zero modified lines appear in `Missing`).
- **File-level totals (every file `>=96%`, combined `97%`):**
  - `kanban/api/v1/auth_mfa.py`: `377 stmts, 9 miss, 122 branches, 7 brpart` -> **`96%`**
  - `kanban/api/v1/auth_webauthn.py`: `395 stmts, 14 miss, 112 branches, 8 brpart` -> **`96%`**
  - `kanban/auth/setup.py`: `212 stmts, 6 miss, 54 branches, 3 brpart` -> **`97%`**
  - `kanban/workflows/engine.py`: `496 stmts, 4 miss, 136 branches, 13 brpart` -> **`97%`**
  - **Combined 4-file total:** `1480 stmts, 33 miss, 424 branches, 31 brpart` -> **`97%`**

## Static & Security Checks

From `docs/qa/KAN-914/build-check.txt` (`HEAD=3e80eb75173c35b6a3ab005bd6031ef6028e6871`, all 6 commands echoed with `EXIT=0`):
- `uv run ruff check` (10 files): `All checks passed!` (`EXIT=0`)
- `uv run ruff format --check` (10 files): `10 files already formatted` (`EXIT=0`)
- `uv run mypy` (10 files): `Success: no issues found in 10 source files` (`EXIT=0`)
- `uv run lint-imports`: `Contracts: 2 kept, 0 broken.` (`EXIT=0`)
- `python3 scripts/check_no_dashes.py --all`: `EXIT=0`
- `python3 scripts/ci/secret_scan_gate.py --full-history`: `SECRET GATE PASSED (full git history): 0 un-allowlisted secrets detected.` (`EXIT=0`)

## Turn-1 Primary Source Files

| File | Range | Purpose |
| :--- | :--- | :--- |
| `kanban/workflows/engine.py` | `#L377-L407` | Reject weak `W/`/`w/` and empty `If-Match: ""` headers with `412 PRECONDITION_FAILED` |
| `kanban/api/v1/auth_mfa.py` | `#L126-L209`, `#L671-L720` | `_explicit_keyring_configured`, fail-closed `_get_auth_pepper`/`_get_session_hmac_key`, `_has_admin_role_binding`, and `delete_totp` |
| `kanban/api/v1/auth_webauthn.py` | `#L177-L181`, `#L1100-L1139` | Delegate `_get_session_hmac_key` and enforce group-admin `LAST_FACTOR` in `delete_credential` |
| `kanban/auth/setup.py` | `#L41-L45`, `#L151-L155` | `\A...\Z` anchored `SETUP_TOKEN_REGEX` and aligned `generate_setup_token` docstring |
| `kanban/tests/workflows/test_if_match_strong_etag.py` | `#L23-L70`, `#L71-L125`, `#L126-L165` | Weak `W/`/`w/`, strong/omitted, and empty/wildcard/mixed `If-Match` HTTP tests |
| `kanban/tests/api/test_auth_mfa_fail_closed.py` | `#L61-L100`, `#L101-L156`, `#L157-L222`, `#L223-L252`, `#L253-L323`, `#L324-L404`, `#L405-L478` | Fail-closed key custody, corrupt keyring re-raise, setup regex, `kanban_app` `FORCE RLS` check, and HTTP direct/nested group-admin `LAST_FACTOR` tests |

## Additional Source Ranges

- `kanban/api/v1/auth_mfa.py#L75-L125`: Fail-closed `_get_kek_provider` and `_decode_env_key_b64`.
- `kanban/api/v1/auth_webauthn.py#L24-L32`: Shared imports from `kanban.api.v1.auth_mfa`.
- `kanban/tests/workflows/test_transition_engine.py#L1254-L1270`: Updated RFC 9110 Section 13.1.1 assertions (`W/` -> `412`, strong `"{desc_sha}"` -> `200`).
- `kanban/tests/api/test_sec_auth_008.py#L401-L406`: Updated `_get_auth_pepper` assertion to expect `KeyMaterialError`.
- `kanban/tests/api/test_sec_auth_009.py#L318-L322`: Updated `_get_session_hmac_key` assertion to expect `KeyMaterialError`.
- `kanban/tests/api/test_sec_auth_020.py#L538-L556`: Updated `_get_kek_provider` assertion to expect `KeyMaterialError`.

## Specialist Reviews

- `docs/qa/KAN-914/api-specialist-review.md`: `Attached and APPROVED`
- `docs/qa/KAN-914/ui-specialist-review.md`: `N/A - Non-UI Security & Auth API Hardening Ticket`

Note: `changed-files-manifest.txt` is generated by `uv run kanban-ctl verify-qa-packets --ticket KAN-914 --refresh-manifests --check-line-ranges`, which hashes the 6 Turn-1 primary source files plus the 6 other `docs/qa/KAN-914/` artifacts (12 entries total). All 10 modified/added code and test files (including the 4 existing test files updated in Round 1) are included in `docs/qa/KAN-914/git-diff.patch` relative to `1f4a241c`.
