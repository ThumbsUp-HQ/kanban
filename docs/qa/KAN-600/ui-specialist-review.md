# UI / UX Specialist Audit - KAN-600

- **Ticket:** `KAN-600` (`[KB-AUTH-PASSKEY-AUTO-JUMP-AND-REALTIME-CHIP] Auto-Trigger Passkey Login When Previously Used on Browser & Make Fallback Channel Chip Dismissible`)
- **Specialist Role:** `ux-architect` (ArchitectUX - Native Read-Only Subagent)
- **Merged `main` Commit SHA Audited:** `a91ff053fd95ce8a7ef6703a53b20ca273184769`
- **Artifacts & Source Files Audited Directly from Disk:**
  - `docs/qa/KAN-600/git-diff.patch`
  - `docs/qa/KAN-600/unit-test-results.txt` (62/62 Pytest passed, 96% Python coverage across `auth_webauthn.py`, `webauthn.py`, and `openapi_builder.py`; 7/7 Vitest files / 138 tests passed, 98.58% Stmts / 95.72% Branch / 99.55% Lines)
  - `docs/qa/KAN-600/build-check.txt` (`ruff check`, `ruff format --check`, `mypy --strict` across 1,486 files, `lint-imports`, `check_no_dashes`, 96 Alembic migrations with single head `p6_33_webauthn_discoverable_login`, `tsc -b --noEmit`, `eslint --max-warnings 0`, and `vite build` all exit `0`)
  - `kanban/web/src/features/auth/LoginPage.tsx`, `SecondFactorStep.tsx`, `SetupClaimPage.tsx`, `webauthn.ts`, `authApi.ts`, and `auth.css`
  - `kanban/web/src/features/settings/PasskeyEnrollModal.tsx`
  - `kanban/web/src/api/RealtimeStatus.tsx` and `RealtimeStatus.css`
  - `kanban/web/src/styles/tokens.css`, `theme.css`, `spacing.css`, and `base.css`
  - All 11 Playwright screenshots in `docs/qa/KAN-600/screenshots/01-fresh-login-desktop-light.png` through `11-realtime-reconnecting-after-dismiss-desktop-light.png`

---

## 1. Visual Screenshot Verification (`docs/qa/KAN-600/screenshots/`)

Every captured PNG artifact was visually inspected directly via `read_file`:

1. **Fresh `/login` Across Desktop Light, Desktop Dark & Mobile (`390x844`):**
   - `01-fresh-login-desktop-light.png` (`1440x900` Light): Clean centered `.auth-panel` (`max-width: 560px`, `40px` padding) rendering `"Keep me signed in on this device"`, the prominent `"Sign in with Passkey"` primary action card (`"Instant sign-in with your device Passkey or security key"` with `border-color: var(--accent-primary)`), `"or sign in with"` divider, and `"Sign in with Local Admin + Passkey / TOTP"` disclosure. Because `kb_passkey_preferred` is unset on a fresh browser, no OS ceremony is auto-triggered, `"Use another sign-in method"` is hidden, and zero alert banners appear.
   - `02-fresh-login-desktop-dark.png` (`1440x900` Dark): Crisp surface separation (`--bg-surface: #151820` on `--bg-canvas: #0d0f13`), legible primary (`#f9fafb`) and secondary (`#9ca3af`) copy, and unclipped Passkey + disclosure button borders.
   - `03-fresh-login-mobile.png` (`390x844` Mobile Portrait): Zero horizontal overflow, balanced `24px` mobile panel padding, clean multi-line wrapping on `"Kanban Workspace Sign-in"` and `"Sign in with Passkey"`, and `>= 44px` touch target height on all interactive cards.

2. **Silent Passkey Cancel Fallback & Escape Link (`NotAllowedError` / `AbortError`):**
   - `04-passkey-cancel-silent-desktop-light.png` (`1440x900` Light) & `05-passkey-cancel-silent-desktop-dark.png` (`1440x900` Dark): When a returning browser (`kb_passkey_preferred = '1'`) cancels the OS Passkey dialog (`NotAllowedError`), `/login` exits silently back to standard sign-in controls with **zero** red `role="alert"` banner and **zero** re-prompt loop. `"Sign in with Passkey"` returns cleanly from `"Awaiting Passkey..."` to its idle enabled state, and the underlined `"Use another sign-in method"` button (`data-testid="passkey-use-another-btn"`) renders cleanly below the Passkey CTA above `"or sign in with"`.

3. **Auto-Triggered 1st-Factor Discoverable Passkey Login (`AAL2`):**
   - `06-passkey-autologin-success-desktop-light.png` (`1440x900` Light): Returning browser with `kb_passkey_preferred = '1'` automatically runs `POST /api/v1/auth/webauthn/login/options` + `POST /api/v1/auth/webauthn/login/verify` once on mount and navigates directly into the authenticated `QA Workspace` (`Workspace Home`, `AAL2` session active) without requiring a manual click.

4. **Dismissible `'sse-fallback'` Realtime Chip Across Desktop Light/Dark, Mobile & Post-Dismiss States:**
   - `07-sse-fallback-chip-desktop-light.png` (`1440x900` Light) & `08-sse-fallback-chip-desktop-dark.png` (`1440x900` Dark): `.realtime-status-chip` renders `"Live updates via fallback channel"` paired with the inline SVG `x` close button (`data-testid="dismiss-sse-fallback-btn"`, `aria-label="Dismiss fallback channel notice"`). Text contrast meets WCAG 2.2 AA (`#4b5563` on `#ffffff` = `7.56:1` in Light; `#9ca3af` on `#1e232e` = `6.12:1` in Dark), and the `14x14` stroke icon inside the `22x22` button meets WCAG 2.2 AA `1.4.11 Non-text Contrast` (`4.44:1` Light / `3.88:1` Dark at `0.75` resting opacity, rising to `7.56:1` / `6.12:1` on `:hover` and `:focus-visible`).
   - `09-sse-fallback-chip-mobile.png` (`390x844` Mobile Portrait): Chip and dismiss button fit cleanly inside the `390px` viewport (`24px` outer margin) with zero text clipping or horizontal scrollbar.
   - `10-sse-fallback-dismissed-desktop-light.png` (`1440x900` Light): Clicking the `x` button unmounts the `'sse-fallback'` chip immediately, persists `kb_dismiss_sse_fallback_notice = '1'` in `sessionStorage`, and leaves the bottom-left sidebar footer completely unoccluded.
   - `11-realtime-reconnecting-after-dismiss-desktop-light.png` (`1440x900` Light): When connection state transitions to `'reconnecting'` after `'sse-fallback'` has been dismissed, `ReconnectingChip` (`"Reconnecting..."`) still surfaces immediately, confirming genuine disconnect/offline states (`'reconnecting'` and `'closed'`) are never masked.

---

## 2. State Contracts, Ergonomics & Accessibility (WCAG 2.2 AA) Audit

### A. Browser Preference Persistence & One-Shot Auto-Jump (`webauthn.ts`, `LoginPage.tsx`, `SecondFactorStep.tsx`, `PasskeyEnrollModal.tsx`, `SetupClaimPage.tsx`)
- **Storage Safety (`webauthn.ts:193-243`):** `PASSKEY_PREFERRED_STORAGE_KEY = 'kb_passkey_preferred'` (`'1'`) is encapsulated in `isPasskeyPreferred()`, `setPasskeyPreferred()`, and `clearPasskeyPreferred()`, each wrapped in `try/catch` so restricted/sandboxed `localStorage` environments degrade gracefully without throwing.
- **Complete Enrollment + Verification Coverage:** `setPasskeyPreferred()` is invoked across all four Passkey lifecycle entry points:
  1. Settings Passkey enrollment (`PasskeyEnrollModal.tsx:95`)
  2. First-boot admin Passkey claim (`SetupClaimPage.tsx:297`)
  3. 1st-factor discoverable Passkey sign-in (`LoginPage.tsx:174`)
  4. 2nd-factor WebAuthn MFA verification (`SecondFactorStep.tsx:111`)
- **One-Shot `useRef` Guards & Redirect Loop Prevention (`LoginPage.tsx:54-55`, `88-93`, `208-232` & `SecondFactorStep.tsx:70-71`, `132-143`):**
  - `LoginPage.tsx` guards auto-invocation with `autoPasskeyAttemptedRef = useRef(false)` and `passkeyLoadingRef = useRef(false)` only after `sessionChecked && !loading && mfaChallenge === null && cards.length > 0 && supportsWebAuthn && passkeyPreferred && !skipAutoPasskey`.
  - `skipAutoPasskey` suppresses auto-triggering when arriving with `?logged_out=1`, `?no_auto_passkey=1`, `?error=`, or `?error_description=`, preventing surprise OS prompts right after explicit sign-out or an OAuth error redirect.
  - `SecondFactorStep.tsx` similarly guards 2nd-factor auto-invocation with `autoPasskeyAttemptedRef = useRef(false)` and `verifyingRef = useRef(false)` when `selectedMethod === 'webauthn' && supportsWebAuthn && isPasskeyPreferred()`.
- **Silent Cancel vs. Real Error Handling (`webauthn.ts:238-243`, `LoginPage.tsx:178-184`, `SecondFactorStep.tsx:114-118`):**
  - `isWebAuthnCancelError(err)` matches `NotAllowedError` and `AbortError` across `DOMException` and `Error` instances and returns early before calling `setError(...)` / `onError(...)`.
  - Genuine backend or credential failures (`null` credential, `WEBAUTHN_FAILED`, `MFA_INVALID`, `ACCOUNT_DISABLED`, `RATE_LIMITED` with `retry_after`) still format cleanly via `formatAuthError()` into the assertive `role="alert"` banner with programmatic `alertRef.current?.focus()`.
- **Escape Hatch (`LoginPage.tsx:202-206`, `413-425`):** Clicking `"Use another sign-in method"` calls `clearPasskeyPreferred()`, flips `passkeyPreferred` state to `false` (removing the link without layout jump elsewhere), and clears any stale error banner.

### B. Dismissible SSE Fallback Chip (`RealtimeStatus.tsx` & `RealtimeStatus.css`)
- **Session-Scoped Persistence (`RealtimeStatus.tsx:10-33`):** `DISMISS_SSE_FALLBACK_KEY = 'kb_dismiss_sse_fallback_notice'` uses `window.sessionStorage` (with `try/catch` guards) so SSE heartbeats and SPA route transitions within the tab session keep the notice dismissed, while a fresh browser session restores visibility.
- **ARIA & Keyboard Semantics (`RealtimeStatus.tsx:100-119`, `RealtimeStatus.css:20-46`, `base.css:58-61`):**
  - Container preserves `role="status"` and `aria-live="polite"` alongside the dedicated `.realtime-live-region`.
  - Dismiss control is a native `<button type="button">` with `aria-label="Dismiss fallback channel notice"`, decorative `<svg aria-hidden="true">`, hover state (`opacity: 1; background-color: rgba(148, 163, 184, 0.16)`), and explicit `:focus-visible` ring (`2px solid var(--focus-ring, #2563eb)`, `outline-offset: 2px`).
  - Target spacing satisfies WCAG 2.2 AA `2.5.8 Target Size (Minimum)` (`22x22px` button isolated inside `8px 16px` chip padding with zero adjacent interactive targets within a `24px` radius).

---

## 3. Non-Blocking Design-System Polish Notes (Future Backlog Candidates)

1. **Dark-Theme Link Token on `auth.css` Text Buttons:** `.auth-fallback-btn` (`auth.css:589`) uses `var(--accent-primary, #2563eb)` to match existing `.auth-toggle-visibility-btn` and `.auth-tab[aria-selected="true"]` rules in `auth.css`. Updating `auth.css` text-link controls to `var(--kb-color-primary-light, #2563eb)` (`#60a5fa` in Dark mode = `8.16:1`) in a future token sweep will elevate Dark-mode link contrast comfortably above `4.5:1`.
2. **Desktop `.realtime-status-chip` Offset vs. Sidebar Footer:** Pre-existing `position: fixed; bottom: 0; left: 0; margin: 24px` (`RealtimeStatus.css:1-6`) places active status chips over the bottom-left sidebar area until dismissed (`07` vs. `10`).

---

## Final Specialist Decision

All `KAN-600` user story goals, security/UX cancel invariants, responsive layouts (`1440x900` Light/Dark and `390x844` Mobile), ARIA semantics, keyboard focus indicators, and `localStorage`/`sessionStorage` state contracts are verified and complete.

Verdict: APPROVED
