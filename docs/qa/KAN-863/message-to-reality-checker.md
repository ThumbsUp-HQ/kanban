# KAN-863 Verification Proof Packet for Reality Checker

## 1. Core Non-QA Source & Test Files (`repo_read_file(path, start_line, end_line)`)

Note: `thumbs-up-kanban.wiki/` is `.gitignore`d in the main repository (`.gitignore` line 39); its 1:1 synchronized git-tracked mirror is `kanban/web/src/features/docs-center/wikiManifest.ts` (`L1534-1652`), verified by `scripts/check_docs_taxonomy.py`. All 49 modified/added files are checksum-indexed in `docs/qa/KAN-863/changed-files-manifest.txt`.

| File Path | Line Range | Verification Target |
| :--- | :--- | :--- |
| `database/migrations/sql/p6_59_webauthn_multi_origin_policy.up.sql` | `L1-200`, `L201-562` | `public.system_settings` FORCE RLS, `kb_auth_owner` RPCs, global vs domain `mfa_status`, `(rp_id, expected_origin)` |
| `kanban/auth/origin_policy.py` | `L104-465`, `L655-989` | Strict HTTPS origin validation, trusted-proxy `getlist()`, `derive_rp_id_for_origin`, `403 WEBAUTHN_ORIGIN_NOT_ALLOWED` |
| `kanban/auth/mfa/webauthn.py` | `L185-451`, `L452-946` | Per-request `WebauthnService`, challenge `(rp_id, expected_origin)` binding, domain-filtered credentials |
| `kanban/api/v1/admin/system_settings.py` | `L44-309` | `require_admin_aal2` + `require_server_admin` + interactive browser session guard + live allowlist sync |
| `kanban/web/src/features/admin/OriginSecurityPolicyPanel.tsx` | `L1-539` | Roving `tabIndex` Allow/Deny radiogroup, `tabbable={true}` help, env-pinned & admin extra HTTPS origins |
| `kanban/web/src/features/settings/PersonalSettingsPage.tsx` | `L1120-1368` | `Current domain` pill, `(this domain)`/`(other domain)` badges, disabled cross-domain `Test Key` hint |

## 2. Primary Visual Proofs (`repo_view_image(path)`)

| # | Viewport & Theme | Repo-Relative Screenshot Path |
| :-: | :--- | :--- |
| 1 | `390x844` Mobile Light | `docs/qa/KAN-863/screenshots/personal-settings-passkeys-mobile-light.png` |
| 2 | `390x844` Mobile Dark | `docs/qa/KAN-863/screenshots/personal-settings-passkeys-mobile-dark.png` |
| 3 | `1440x900` Desktop Dark | `docs/qa/KAN-863/screenshots/personal-settings-passkeys-desktop-dark.png` |
| 4 | `1440x900` Desktop Dark | `docs/qa/KAN-863/screenshots/auth-studio-passkey-policy-desktop-dark.png` |
| 5 | `390x844` Mobile Light | `docs/qa/KAN-863/screenshots/auth-studio-passkey-policy-mobile-light.png` |
| 6 | `1440x900` Desktop Light | `docs/qa/KAN-863/screenshots/admin-diagnostics-security-desktop-light.png` |

Remaining 4 of 10 zero-mock PNGs in `docs/qa/KAN-863/screenshots/`: `personal-settings-passkeys-desktop-light.png`, `auth-studio-passkey-policy-desktop-light.png`, `auth-studio-passkey-policy-mobile-dark.png`, `admin-diagnostics-security-desktop-dark.png`.

## Summary & Evidence Index

- **Specialist Reviews:** Both native `backend-architect` (`docs/qa/KAN-863/api-specialist-review.md`) and `ux-architect` (`docs/qa/KAN-863/ui-specialist-review.md`) returned `Verdict: APPROVED`.
- **Invariants Delivered:** Migration `p6_59_webauthn_multi_origin_policy` (`down_revision = p6_58_outbox_diagnostics_stats_rpc`), `FORCE RLS` + `kb_auth_owner` RPCs, global vs per-domain MFA gating (blocks AAL1 cross-domain hijack while suppressing broken cross-domain prompts), live cache sync into CSRF/WS/OIDC/OAuth/CSP `connect-src`, high-contrast dark-mode `.osp-badge--primary`, keyboard radiogroup, and `>=44px` mobile tap targets.
- **Verification Files (`docs/qa/KAN-863/`):** `unit-test-results.txt` (229/229 backend `-W error`, 95% backend coverage, 205/205 frontend Vitest, 98.4% Stmts / 96.02% Branch / 99.63% Lines; plus `py-db-tests` 530 passed, `stride-security-gate` 129 passed, `web-unit` 343/343 passed), `build-check.txt`, `git-diff.patch`, `changed-files-manifest.txt`.
