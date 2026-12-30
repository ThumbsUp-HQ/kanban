# UI Specialist Review - KAN-948

Verdict: APPROVED
- **Ticket**: `KAN-948` (`[DESIGN-AUDIT-24] Fix P0 AAL2 WebSudo modal trap (remove Passkey auto-fire, keep Cancel/TOTP enabled, add close button)`)
- **Commit Audited**: `07cf5de92e9027c1b87798d03b7c4bbb40f433e5`
- **Reviewer**: `ui-designer` (Native Read-Only Custom Subagent)

---

## 1. Executive Summary

Audited `kanban/web/src/features/auth/SecondFactorStep.tsx`, `kanban/web/src/components/help/WebSudoModalHost.tsx`, `kanban/web/src/features/auth/auth.css`, `kanban/web/src/components/help/ErrorHelpHint.css`, `docs/qa/KAN-948/git-diff.patch`, `docs/qa/KAN-948/unit-test-results.txt`, `docs/qa/KAN-948/build-check.txt`, every `file:Lstart-Lend` citation in `docs/qa/KAN-948/message-to-reality-checker.md`, and all six Desktop (`1440x900`) and Tablet (`1024x768`) Light/Dark PNG screenshots in `docs/qa/KAN-948/screenshots/` inside worktree `/home/adamoutler/.gemini/antigravity-cli/worktrees/e30c0015-350b-457d-871f-bf850d93a6d9/swarm-b-kan948-9e14c789`.

The P0 AAL2 WebSudo modal trap is completely eliminated: Passkey assertions no longer auto-fire on mount, pending WebAuthn ceremonies abort deterministically via `AbortController` on any escape path, `Cancel`, `Use 6-digit authenticator code instead`, MFA tabs, and the top-right crisp SVG `Close dialog` button all remain enabled during verification, and the pure CSS `.auth-spinner` provides clear loading feedback with zero inline styles.

---

## 2. Interaction Ergonomics, Accessibility & Design System Audit

### 2.1 Explicit User-Initiated Passkey Flow & `AbortController` (`SecondFactorStep.tsx`, 527 lines total)
- **No Unsolicited Auto-Fire (`SecondFactorStep.tsx:101-112`)**:
  - Removes the passive mount `useEffect` that previously called `handleAssertion()` automatically whenever `kb_passkey_preferred` was set.
  - Focuses `passkeyBtnRef` (`[data-testid="webauthn-verify-btn"]`) once on initial mount so keyboard users can trigger Passkey verification intentionally with `Enter`/`Space` or navigate away immediately without dismissing an unsolicited OS credential sheet.
- **Deterministic `AbortController` Cancellation & Race Guard (`SecondFactorStep.tsx:77-192,318-355,403-411,510-523`)**:
  - Instantiates an `AbortController` per ceremony, passes `signal: controller.signal` to `navigator.credentials.get({ publicKey: requestOptions, signal: controller.signal })`, checks `isAborted()` after every async boundary (`getWebauthnAssertionOptions`, `navigator.credentials.get`, `verifyWebauthnAssertion`), suppresses expected abort/cancel rejections without displaying error banners, and guards `finally` with `abortControllerRef.current === controller` and `!isAborted()` so late settlements from an aborted ceremony cannot clobber a subsequent verification attempt.
  - Invokes `abortPendingAssertion()` across all user escape paths: `Use 6-digit authenticator code instead`, bottom `Cancel`, tab clicks, keyboard tab navigation (`ArrowLeft`/`ArrowRight`/`ArrowUp`/`ArrowDown`/`Home`/`End`), and component unmount.
- **Non-Trapping Escape Controls (`SecondFactorStep.tsx:403-411,510-523`)**:
  - Removes `disabled={isVerifying}` from both `use-totp-fallback-btn` (`Use 6-digit authenticator code instead`) and the bottom `.auth-copy-btn` (`Cancel`), keeping both escape controls interactive throughout `Awaiting Passkey...`.

### 2.2 Pure CSS Loading Spinner & Motion Sensitivity (`auth.css`, 832 lines total)
- **Accessible Loading Feedback (`auth.css:421-460`, `SecondFactorStep.tsx:388-396`)**:
  - Renders `<span className="auth-spinner" aria-hidden="true" />` beside `<span>Awaiting Passkey...</span>` inside `.auth-submit-btn` (`display: flex; align-items: center; justify-content: center; gap: var(--space-2, 8px);`, `aria-busy={isVerifying}`).
  - Uses `currentColor` (`16x16px`, `2px` stroke) with `@keyframes auth-spin` (`0.7s linear infinite`) and respects `@media (prefers-reduced-motion: reduce)` (`animation-duration: 1.6s`) with zero inline `style={{...}}` props.

### 2.3 Header SVG Close Button & Focus-Trap Order (`WebSudoModalHost.tsx`, 193 lines; `ErrorHelpHint.css`, 209 lines)
- **Crisp Vector Close Control (`WebSudoModalHost.tsx:166-189`, `ErrorHelpHint.css:137-195`)**:
  - Adds `<button type="button" className="kb-websudo-modal-close-btn" onClick={handleCancel} aria-label="Close dialog" data-testid="websudo-close-btn">` with a `16x16` 2-line `stroke="currentColor"` SVG (`aria-hidden="true"`, `focusable="false"`, zero inline styles), always enabled.
  - `.kb-websudo-modal-header` adds `padding-right: 40px` (`48px` at `@media (max-width: 767px), (pointer: coarse)`, where `.kb-websudo-modal-close-btn` expands from `32x32px` to `44x44px` `var(--tap-min, 44px)`) so header typography never overlaps the close button, while preserving `<StudioDocLink>` (`Admin Security Architecture ->`) inside `.kb-websudo-modal-doc-link` (`WebSudoModalHost.tsx:145-151`).
  - Placed after `<SecondFactorStep />` in DOM order so `useFocusTrap` preserves primary action initial focus order while `Escape` and close-button clicks both resolve the singleflight step-up promise cleanly to `false`.

---

## 3. Verification Handoff Line-Range Audit

Verified every `file:Lstart-Lend` citation in `docs/qa/KAN-948/message-to-reality-checker.md` against actual `wc -l` file line counts:

| File | Actual Line Count | Cited Ranges in `message-to-reality-checker.md` | Status |
| :--- | :---: | :--- | :---: |
| `kanban/web/src/components/help/WebSudoModalHost.tsx` | 193 | `L145-L152`, `L165-L190` | PASS (all <= 193 and exact) |
| `kanban/web/src/components/help/ErrorHelpHint.css` | 209 | `L137-L140`, `L149-L195` | PASS (all <= 209 and exact) |
| `kanban/web/src/features/auth/SecondFactorStep.tsx` | 527 | `L77-L192`, `L318-L355`, `L385-L412`, `L510-L523` | PASS (all <= 527 and exact) |
| `kanban/web/src/features/auth/auth.css` | 832 | `L437-L460` | PASS (<= 832 and exact) |
| `docs/qa/KAN-948/unit-test-results.txt` | 91 | `L1-L5`, `L75-L91` | PASS (all <= 91; 8/8 files, 157/157 tests passed, 99.56% Stmts / 95.34% Branch / 100% Funcs / 100% Lines) |
| `docs/qa/KAN-948/build-check.txt` | 40 | `L1-L40` | PASS (exact 40 lines; `typecheck`, `lint`, `build`, `check_no_dashes` all `EXIT_CODE: 0`) |
| `docs/qa/KAN-948/git-diff.patch` | 986 | Full commit-scoped diff (6 files) | PASS (exact 986 lines) |

---

## 4. Visual & Responsive Screenshot Inspection (6 PNGs)

1. **`websudo-idle-desktop-light.png` (`1440x900` Desktop Light - Idle on Open)**:
   - Modal opens cleanly over the dimmed backdrop with focus on `Passkey` / `Use passkey` waiting for explicit user activation (zero auto-fire).
   - Top-right `16x16` SVG `X` close button sits cleanly in the `40px` reserved header gutter without touching `Admin Verification Required (AAL2)`, and `Admin Security Architecture ->` (`StudioDocLink`), `Use 6-digit authenticator code instead`, and `Cancel` are all legible and enabled. Zero `"Reconnecting..."` banner.
2. **`websudo-awaiting-passkey-desktop-light.png` & `websudo-awaiting-passkey-desktop-dark.png` (`1440x900` Desktop Light & Dark - Awaiting Passkey)**:
   - Primary button displays the crisp circular `.auth-spinner` arc inline beside `Awaiting Passkey...`, while `Use 6-digit authenticator code instead`, `Cancel`, the MFA method tabs, and the top-right SVG close button remain enabled and full-contrast across both Light and Dark themes. Zero `"Reconnecting..."` banner.
3. **`websudo-awaiting-passkey-tablet-light.png` & `websudo-awaiting-passkey-tablet-dark.png` (`1024x768` Tablet Light & Dark - Awaiting Passkey)**:
   - Centered `480px` modal container preserves identical header clearance, spinner alignment, WCAG AA text/button contrast, and enabled escape controls across Light and Dark tablet viewports. Zero `"Reconnecting..."` banner.
4. **`websudo-totp-switched-desktop-dark.png` (`1440x900` Desktop Dark - Switched to TOTP Mid-Ceremony)**:
   - Clicking `Use 6-digit authenticator code instead` while awaiting a Passkey aborts the ceremony cleanly with zero error banner, highlights the `Authenticator code` tab, focuses the enabled `6-digit Authenticator Code` input (`123456` placeholder with crisp focus ring), and renders `Verify code` and `Cancel` cleanly. Zero `"Reconnecting..."` banner.

---

## 5. Final Verdict

Verdict: APPROVED
