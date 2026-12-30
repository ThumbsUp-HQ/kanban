# KAN-978 Verification Packet: Scrub Unredacted Workout Credentials and Internal Hosts From Docs and KAN-408 Transcript

**Ticket:** KAN-978 (`[SEC-SECDOCS-001] Scrub Unredacted Workout Credentials and Internal Hosts From Docs and KAN-408 Transcript`)
**Branch:** `feat/KAN-978`
**Scope:** Documentation and transcript redaction across 17 files in `docs/workouts/slice-1-auth-rbac/`, `docs/workouts/slice-2-ai-agents-runners/`, `docs/workouts/slice-3-mcp-oauth/`, `docs/workouts/slice-4-ops-backups-imports/`, `docs/workouts/slice-5-workspace-project-workflows/`, `docs/qa/KAN-408/workout-transcript.txt`, and `docs/qa/KAN-418/workout-transcript.txt`. Zero application code modified, zero `docs/qa/KAN-9*` directories touched, zero Git history rewrites performed.
**Protected Instance Note:** Zero probes, requests, or mutations were sent to the protected pre-production instance (`<PREPROD_FQDN>` / `<LAN_IP>` / `<HOST>`). All verification commands executed locally in the isolated worktree.

## Turn-1 Primary Source Files

| File | Lines | Purpose |
| --- | --- | --- |
| `docs/workouts/slice-1-auth-rbac/03-live-workout-report.md` | `L19-L19, L40-L42, L608-L624` | Scrubbed report prose correcting inaccurate `scrub_text` claim (cross-referencing `KAN-963`), Fry `WORKSPACE_MEMBER` RBAC reconciliation, runtime verification follow-ups, and `git filter-repo` operator decision |
| `docs/workouts/slice-1-auth-rbac/workout-results.json` | `L1-L104` | Valid JSON workout results with `recovery_codes.code_sample_format` redacted to `<REDACTED>` |
| `docs/qa/KAN-978/unit-test-results.txt` | `L1-L16` | Expanded regex sweep across 26 files incl. `Password:`, `*_PASSWORD=`, backup `passphrase`, and prose Base20 `user_code` (`TOTAL_HITS=0`, `REGEX_SWEEP_EXIT=0`), `json.tool` validation (`JSON_TOOL_EXIT=0`), `secret_scan_gate.py --staged` (`SECRET_SCAN_STAGED_EXIT=0`), and `KAN-963` scrubber baseline (`23 passed in 0.37s`, `PYTEST_SCRUBBER_EXIT=0`) |
| `docs/qa/KAN-978/build-check.txt` | `L1-L8` | `scripts.check_no_dashes --all` (`CHECK_NO_DASHES_EXIT=0`) and `scripts.check_docs_taxonomy` (`CHECK_DOCS_TAXONOMY_EXIT=0`) |
| `docs/qa/KAN-978/api-specialist-review.md` | `L1-L35` | `Verdict: APPROVED` (`security-engineer`) |
| `docs/qa/KAN-978/ui-specialist-review.md` | `L1-L1` | `N/A - Non-UI Ticket` |

Total Turn-1 Primary Source Lines: 151 (within 350-line Turn-1 budget).

## Referenced Source Files (Read-Only, Unmodified)

- `kanban/auth/sessions/cookies.py` (`L369-L388`): `allow_insecure_http_cookies` fails closed in `production` unless `KB_ALLOW_INSECURE_HTTP_COOKIES=1` (`opt_in is True`).
- `kanban/security/access_manifest.py` (`L319-L335`): `_RBAC_ROLE_CAPABILITY_MAP["WORKSPACE_MEMBER"]` grants `VIEW | COMMENT | EDIT | TRANSITION | LINK`.
- `kanban/security/granular_permissions.py` (`L149-L162`, `L292-L294`): `DEFAULT_BUILTIN_ROLE_PERMISSIONS["WORKSPACE_MEMBER"]` unions `issue:create`, `issue:view`, `issue:comment`, `issue:transition`, `issue:move_rank`, `issue:link`, `issue:copy`, and `FIELD_PERMISSIONS` with custom role `ALLOW` grants.
- `kanban/api/v1/auth_webauthn.py` (`L397-L415`) and `kanban/auth/mfa/webauthn.py` (`L251, L323, L378, L458, L668`): admin UV `REQUIRED` vs non-admin `PREFERRED` policy when `webauthn_allow_non_admin_up_only` defaults to `True`.

## Scrubbed Inventory (17 Modified Files)

1. **Credentials scrubbed to `<REDACTED>`:**
   - `docs/qa/KAN-408/workout-transcript.txt`, `docs/workouts/slice-1-auth-rbac/workout-transcript.txt`, `docs/workouts/slice-1-auth-rbac/03-live-workout-report.md`: plaintext fixture passwords, escaped LDAP `bind_dn_password`, `__Host-kb_session`/`kb_session`, `__Host-kb_csrf`/`kb_csrf`, and `__Host-kb_oidc`/`kb_oidc` cookies, `X-Csrf-Token` headers and JSON `csrf_token` values, `otpauth://` URI, Base32 TOTP seed (`secret` and `secret_base32`), 6-digit TOTP `code`, all 32 MFA recovery codes (10 registration + 10 TOTP confirm + 10 regenerated + 2 redeemed), OIDC `secret`, and OAuth `code`/`state` query parameters.
   - `docs/workouts/slice-1-auth-rbac/01-audit-and-cuts.md` and `02-implemented-changes.md`: plaintext LDAP admin/user fixture passwords (incl. `leela`), `KEYCLOAK_ADMIN_PASSWORD`, and OIDC client secret.
   - `docs/workouts/slice-1-auth-rbac/workout-results.json`: 5-char MFA recovery prefix sample (`code_sample_format`).
   - `docs/workouts/slice-2-ai-agents-runners/02-implemented-changes.md`: `KANBAN_SERVER_ADMIN_PASSWORD`.
   - `docs/qa/KAN-418/workout-transcript.txt`: truncated `kb_agt_`/`kb_doc_`/`kb_adm_`/`kb_del_` token prefixes and RFC 8628 `user_code`.
   - `docs/workouts/slice-3-mcp-oauth/03-live-workout-report.md`: RFC 8628 `user_code` in both JSON response and prose Base20 format validation line.
   - `docs/workouts/slice-4-ops-backups-imports/01-audit-and-cuts.md` and `02-implemented-changes.md`: test backup passphrase literals and `KANBAN_SERVER_ADMIN_PASSWORD`.
   - `docs/workouts/slice-5-workspace-project-workflows/03-live-workout-report.md`: raw `kb_del_*` destructive confirmation token.
2. **Internal infrastructure identifiers scrubbed (`<LAN_IP>`, `<HOST>`, `<PREPROD_FQDN>`):**
   - Replaced across all `docs/workouts/slice-*/` Markdown/JSON/TXT files and `docs/qa/*/workout-transcript.txt` (excluding `docs/qa/KAN-9*`).
3. **Inaccurate claims reconciled (`SEC-SECDOCS-005`):**
   - Corrected `docs/workouts/slice-1-auth-rbac/03-live-workout-report.md` claim regarding `kanban.security.scrubber.scrub_text`, accurately cross-referencing `KAN-963` while noting which structured JSON/header fields still require dedicated runtime scrubber follow-up.
   - Reconciled Fry `WORKSPACE_MEMBER` RBAC claim citing `access_manifest.py:323-330` and `granular_permissions.py:149-160,292-294`.
   - Documented runtime verification follow-ups (`cookies.py:369-388`, `webauthn.py` + `auth_webauthn.py:397-415`, and `KAN-968` custom-role clamping) and recorded `git filter-repo` history purge explicitly as an **operator decision**.
4. **Additional Proof & Diff Hygiene:**
   - `docs/qa/KAN-978/git-diff.patch`: scrubbed commit-scoped unified diff across `main..HEAD` (1222 lines). Removed `-` lines and `@@` hunk context tails were passed through `kanban.security.scrubber.scrub_text` plus structured credential and internal host masking (`<REDACTED_OLD>`, `<OLD_LAN_IP>`, `<OLD_HOST>`, `<OLD_PREPROD_FQDN>`), and `Set-Cookie:` header lines collapsed to `[REDACTED:COOKIE]`, yielding 0 secret or internal host findings in `verify-qa-packets`.
   - Out-of-scope follow-up note for operator: historical patch files `docs/qa/KAN-405/git-diff.patch` and `docs/qa/KAN-429/git-diff.patch` contain older synthetic fixture password lines and were left untouched as outside KAN-978's strictly owned scope.
