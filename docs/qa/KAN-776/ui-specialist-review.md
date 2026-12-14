# UI/UX Specialist Gate Review: KAN-776 (`SEC-AUTH-016`)

- **Ticket:** `KAN-776` (`[SEC-AUTH-016][MEDIUM] WebAuthn Registration and Second-Factor Authentication Hardcode require_user_verification=False`, `CWE-287`)
- **Merged `main` Commit:** `cc8efdc43e7d5cdc8eedd772295bfefad027f727` (builder commit `68f3beaba4d2e198e28429e1b1ddebd4f017afd4`)
- **Specialist Reviewer:** `ux-architect` (ArchitectUX)
- **Verdict:** **APPROVED**

---

## 1. Browser WebAuthn & WebSudo UX Compatibility Audit

1. **Admin Passkey/PIN User Verification (`UV`) Prompt on `navigator.credentials.create`:** `_is_admin_principal` and `_resolve_uv_policy` emit `authenticatorSelection.userVerification: "required"` for all `SERVER_ADMIN`, `WORKSPACE_ADMIN`, and `PROJECT_ADMIN` principals (direct and group-inherited), prompting browser/OS CTAP2 authenticators for biometric or PIN verification across `PasskeyEnrollModal.tsx` and `SetupClaimPage.tsx` while preserving `rp.name = "👍kanban"` and strict ASCII `rp.id`.
2. **Admin 2FA Login, In-Place WebSudo AAL2 Step-Up & Live Role Promotion (`navigator.credentials.get`):** Emits `userVerification: "required"` across `/authenticate/options` and `/assertion/options` for admin roles (including live role promotion of an existing `WORKSPACE_MEMBER` to `PROJECT_ADMIN`/`WORKSPACE_ADMIN`), preserving in-place WebSudo step-up replay in `WebSudoModalHost.tsx` and `SecondFactorStep.tsx`.
3. **Non-Admin Legacy U2F Hardware Key Compatibility (`webauthn_allow_non_admin_up_only=True`):** Preserves `userVerification: "preferred"` / `require_user_verification=False` for non-admin `WORKSPACE_MEMBER` legacy CTAP1/U2F touch-only hardware keys by default while allowing global UV enforcement via `KB_WEBAUTHN_ALLOW_NON_ADMIN_UP_ONLY=false`, and keeping 1st-factor `/login/*` unconditionally `UV=REQUIRED`.
4. **Singleflight First-Enrollment Recovery Code Modal & `401 MFA_INVALID` Handling:** `pg_advisory_xact_lock` guarantees singleflight 10-code batch generation displayed in `SetupClaimPage.tsx` Step 3, and single-use challenge consumption + `401 MFA_INVALID` RFC 7807 Problem Details integrate cleanly with retry alerts.
5. **Zero UI Component & Style Regressions:** Zero `kanban/web/` files modified.

---

## 2. Final Specialist Verdict

**Verdict:** `APPROVED` at commit `cc8efdc43e7d5cdc8eedd772295bfefad027f727`.
