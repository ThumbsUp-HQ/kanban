# Verification Proof Packet: KAN-948

Ticket: KAN-948 ([DESIGN-AUDIT-24] Fix P0 AAL2 WebSudo modal trap (remove Passkey auto-fire, keep Cancel/TOTP enabled, add close button))
Branch: `feat/KAN-948`
API Specialist Review: [api-specialist-review.md](./api-specialist-review.md) (`N/A - UI-Only Ticket`)
UI Specialist Review: [ui-specialist-review.md](./ui-specialist-review.md) (`Verdict: APPROVED`)
Unit Test Results: [unit-test-results.txt](./unit-test-results.txt) (8/8 files, 157/157 tests passed; 99.56% Stmts / 95.34% Branch / 100% Funcs / 100% Lines)
Build & Lint Results: [build-check.txt](./build-check.txt) (`typecheck`, `lint`, `build`, `check_no_dashes --all` all exit 0)
Commit-Scoped Diff: [git-diff.patch](./git-diff.patch)

## Turn-1 Primary Source Files

| File | Range | DoD Clause & Verified Implementation |
| --- | --- | --- |
| `kanban/web/src/components/help/WebSudoModalHost.tsx` | `L165-L190` | Adds crisp 16x16 2-line SVG close button (`aria-label="Close dialog"`, `data-testid="websudo-close-btn"`, `aria-hidden="true"`, `focusable="false"`, zero inline `style={{}}`) that invokes `handleCancel` even while verifying, placed after `SecondFactorStep` so `useFocusTrap` keeps primary focus order and `websudoReplay.test.tsx` stays green; `StudioDocLink` preserved inside `.kb-websudo-modal-header` (`L145-L152`). |
| `kanban/web/src/components/help/ErrorHelpHint.css` | `L149-L195` | Styles `.kb-websudo-modal-close-btn` (`position: absolute; top: 20px; right: 20px; width: 32px; height: 32px;`, 44px tap target on `<=767px`/coarse) and `.kb-websudo-modal-close-icon`; `.kb-websudo-modal-header` adds `padding-right: 40px` (`L137-L140`). |
| `kanban/web/src/features/auth/SecondFactorStep.tsx` | `L77-L192` | Removes `isPasskeyPreferred` mount auto-fire effect; focuses `passkeyBtnRef` once on mount; adds `abortPendingAssertion()` + unmount cleanup; creates `AbortController`, passes `signal: controller.signal` into `navigator.credentials.get({ publicKey, signal })`, guards post-await boundaries via `isAborted()`, suppresses expected abort/cancel errors, and guards `finally` with `abortControllerRef.current === controller` and `!isAborted()`. |
| `kanban/web/src/features/auth/SecondFactorStep.tsx` | `L318-L355`, `L385-L412` | Aborts pending Passkey ceremony on tab switches (keyboard & click), renders pure CSS `.auth-spinner` (`aria-hidden="true"`, zero inline `style={{}}`) beside `Awaiting Passkey...`, and keeps `use-totp-fallback-btn` (`Use 6-digit authenticator code instead`) enabled while `isVerifying` is `true` to abort and switch immediately to TOTP. |
| `kanban/web/src/features/auth/SecondFactorStep.tsx` | `L510-L523` | Keeps bottom `Cancel` button enabled while `isVerifying` is `true` and invokes `abortPendingAssertion()` before `onCancel()`. |
| `kanban/web/src/features/auth/auth.css` | `L437-L460` | Adds `@keyframes auth-spin`, `.auth-spinner` (`16x16` pure CSS ring using `currentColor`), and `@media (prefers-reduced-motion: reduce)` slowdown. |
| `docs/qa/KAN-948/unit-test-results.txt` | `L1-L5`, `L75-L91` | Raw verbatim Vitest + v8 coverage output (`EXIT_CODE: 0`, 8/8 files, 157/157 tests, `WebSudoModalHost.tsx` 100/100/100/100, `SecondFactorStep.tsx` 99.41% Stmts / 94.66% Branch / 100% Funcs / 100% Lines, combined 99.56% / 95.34% / 100% / 100%). |
| `docs/qa/KAN-948/build-check.txt` | `L1-L40` | Raw verbatim `typecheck`, `lint` (`eslint . --max-warnings 0`), `build`, and `check_no_dashes --all` output (all `EXIT_CODE: 0`). |

## Turn-2 Visual Proof Screenshots

All 6 screenshots were captured against a hermetic local Vite preview build with mocked `/api/v1/*`, mocked OPEN WebSocket (zero `"Reconnecting..."` toast, `pageErrors=0`), and mocked abortable `navigator.credentials.get`:

- `docs/qa/KAN-948/screenshots/websudo-idle-desktop-light.png` (`1440x900` Light: idle modal waiting for explicit click on `Use passkey`, zero passive mount auto-fire, crisp SVG close button, enabled `Cancel` and TOTP fallback link)
- `docs/qa/KAN-948/screenshots/websudo-awaiting-passkey-desktop-light.png` (`1440x900` Light: `Awaiting Passkey...` with spinning `.auth-spinner`, enabled `Use 6-digit authenticator code instead`, enabled `Cancel`, crisp top-right SVG close button, zero `"Reconnecting..."` toast)
- `docs/qa/KAN-948/screenshots/websudo-awaiting-passkey-desktop-dark.png` (`1440x900` Dark: `Awaiting Passkey...` spinner state, high-contrast enabled `Cancel`, TOTP fallback link, and SVG close button)
- `docs/qa/KAN-948/screenshots/websudo-awaiting-passkey-tablet-light.png` (`1024x768` Light: centered modal with spinner, enabled `Cancel`, TOTP fallback link, and unclipped close button)
- `docs/qa/KAN-948/screenshots/websudo-awaiting-passkey-tablet-dark.png` (`1024x768` Dark: centered modal with spinner, enabled `Cancel`, TOTP fallback link, and unclipped close button)
- `docs/qa/KAN-948/screenshots/websudo-totp-switched-desktop-dark.png` (`1440x900` Dark: after clicking `Use 6-digit authenticator code instead` while awaiting Passkey, confirms `aborts >= 1`, zero error banners, and enabled focused 6-digit TOTP input)

## Additional Proof Artifacts

- `docs/qa/KAN-948/git-diff.patch` (full commit-scoped diff covering the 6 modified source/CSS/test files: `git diff main -- . ':!docs/qa'`)
- `docs/qa/KAN-948/ui-specialist-review.md` (independent read-only UI specialist review, `Verdict: APPROVED`)
- `docs/qa/KAN-948/api-specialist-review.md` (`N/A - UI-Only Ticket`)

## Scope & Implementation Notes

- Strict file scope: modified only `WebSudoModalHost.tsx`, `ErrorHelpHint.css`, `SecondFactorStep.tsx`, `auth.css`, `WebSudoModalHost.test.tsx`, `SecondFactorStep.test.tsx`, and `docs/qa/KAN-948/`.
- `authApi.ts` was left untouched to preserve strict target-file scope and avoid changing existing `getWebauthnAssertionOptions` call signatures checked by tests; `SecondFactorStep.tsx` passes `signal: controller.signal` directly into `navigator.credentials.get({ publicKey, signal })` and guards both `getWebauthnAssertionOptions` and `verifyWebauthnAssertion` post-await boundaries with `isAborted()`.
- Note on screenshot `consoleErrors=2`: the Vite preview shell attempted two non-mocked static/dev requests; `pageErrors=0`, zero `"Reconnecting..."` toasts, and all modal assertions passed.
