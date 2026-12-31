# KAN-961 Verification Packet (Round 2): [SEC-AUTH-001] Restrict allow_mfa_pending to Exact Login Routes and Require Fresh AAL2 on Password Changes

All database and HTTP verification ran strictly against isolated local PostgreSQL (`KB_TEST_DB_PREFIX=kanban_test_kan961r2`) as non-superuser `kanban_app` with `FORCE ROW LEVEL SECURITY` active. Zero destructive probes or configuration changes were executed against `k.hackedyour.info` or `192.168.1.101`.

**Bounded-Read Auditor Note:** Every primary-source guard referenced in Round 1 is reproduced verbatim with exact line numbers in `docs/qa/KAN-961/primary-source-excerpts.md` (82 lines). Read the Turn-1 slices below directly; summed Turn-1 lines = 186 (budget <= 220).

## Turn-1 Primary Source Files (186 lines total <= 220)

- `kanban/api/deps.py:L120-L145` (26 lines): Exact canonical `(HTTP_METHOD, path)` `MFA_PENDING_ALLOWED_ROUTES` allowlist.
- `kanban/api/v1/auth_mfa.py:L61-L69` (9 lines): `_reject_mfa_pending` defense-in-depth guard (`401 MFA_REQUIRED`).
- `kanban/api/v1/auth_webauthn.py:L977-L983` (7 lines): `list_credentials` `_reject_mfa_pending` guard (`rename_credential:1039`, `delete_credential:1115` in excerpts).
- `docs/qa/KAN-961/primary-source-excerpts.md:L1-L82` (82 lines): Verbatim line-numbered excerpts proving:
  1. `kanban/api/deps.py:120-145,185-192,224-227,270-275`: exact canonical `(HTTP_METHOD, path)` `MFA_PENDING_ALLOWED_ROUTES` allowlist and `is_mfa_pending_route_allowed` parity across both `get_principal` (`401 MFA_REQUIRED`) and `get_optional_principal` (`mfa_pending_principal = True`, returns `None`).
  2. `kanban/api/v1/auth_webauthn.py:977-983,1031-1039,1105-1115`: explicit `_reject_mfa_pending(principal)` on `list_credentials`, `rename_credential`, and `delete_credential`.
  3. `kanban/api/v1/auth_mfa.py:61-64,730-739,937-947`: `_reject_mfa_pending` definition and explicit guards on `delete_totp` and `regenerate_recovery_codes` (both `/recovery/regenerate` and `/recovery-codes/generate`).
  4. `kanban/api/v1/auth_mfa.py:234-238`: `KAN-918` non-reversion proof preserving `app_principal_has_role` and `app_effective_principal_set()` group-aware admin role bindings.
- `docs/qa/KAN-961/unit-test-results.txt:L1-L24` (24 lines): Verbatim `-W error` pytest output (221 passed, 0 failed, 0 warnings, zero `-W ignore` / `-k` deselections) with branch coverage: `deps.py` 97%, `auth_mfa.py` 97%, `auth_webauthn.py` 96%, `user_settings.py` 96%, `TOTAL` 97%.
- `docs/qa/KAN-961/build-check.txt:L1-L38` (38 lines): Verbatim `make check` output (`ruff check .`, `ruff format --check .`, `mypy`, `lint-imports`, `check_no_dashes --all`, `check_docs_taxonomy`, `check-migrations --static-only`), `EXIT=0`.

## Round-2 Remediation Summary

- Confirmed zero `allow_mfa_pending` bypasses in `kanban/api/deps.py` (`is_mfa_pending_route_allowed` runs path-normalization fail-closed checks before endpoint/allowlist evaluation for both `get_principal` and `get_optional_principal`).
- Confirmed explicit `_reject_mfa_pending(principal)` already protects all 5 credential management routes across `auth_webauthn.py` (`L983`, `L1039`, `L1115`) and `auth_mfa.py` (`L739`, `L947`), covered by both HTTP `kanban_app` RLS tests and direct-handler regression tests in `kanban/tests/api/test_auth_mfa_pending_routes.py`.
- Fixed 5 deprecated per-request `cookies={...}` calls in `kanban/tests/auth/test_sessions.py` to use `client.cookies.set(...)` so the full suite passes cleanly under strict `-W error`.

## Additional Proof Artifacts

- `docs/qa/KAN-961/api-specialist-review.md`: `backend-architect` APPROVED review.
- `docs/qa/KAN-961/ui-specialist-review.md`: `N/A - Non-UI Ticket`.
- `docs/qa/KAN-961/git-diff.patch`: Branch-scoped diff from `merge-base main HEAD` (excluding `docs/qa/`).
