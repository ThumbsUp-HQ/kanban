# Reality-Checker Forensic Orientation - KAN-661 (`SEC-WEBAUTH-002`)

**Ticket:** `KAN-661` (`[SEC-WEBAUTH-002][HIGH] RFC 8628 Device Activation Pre-Selects All Scopes/Projects, Retains user_code in URL History, and Lacks /oauth/device Guard Parity`)
**Branch:** `fix/KAN-661-device-activate-phishing` (branched cleanly from `main` at `c0d3c246`)

## Summary of Additive Hardening Changes

1. **History Scrubbing & Explicit Manual Confirmation (`kanban/web/src/features/oauth/DeviceActivatePage.tsx`):**
   - Bounded `formatUserCodeInput` input length to `MAX_USER_CODE_RAW_LEN = 64` so oversized `?user_code=` query strings execute in bounded `O(1)` time.
   - Removed automatic `fetchDeviceCodeInfo` execution on `?user_code=` mount; added a `useEffect` that immediately removes `user_code` from browser URL history via `window.history.replaceState` and React Router `setSearchParams(..., { replace: true })` while preserving unrelated query parameters (`?source=cli`) and displaying `[data-testid="prefill-confirmation-notice"]` requiring explicit click on `[data-testid="lookup-button"]` (`Verify & Continue`).
   - Added `isMountedRef` cleanup guards across both `handleLookup` and `handleDecision` to prevent post-unmount state updates.

2. **Least-Privilege Consent Defaults & Ergonomic Selectors (`kanban/web/src/features/oauth/DeviceActivatePage.tsx`, `DeviceActivatePage.css`):**
   - Reset both `selectedScopes` and `selectedProjects` to `[]` after manual code verification so sensitive/write/admin scopes (`isSensitiveScope`) and workspace projects are never blindly pre-checked (keeping `Approve` disabled until explicit selection).
   - Added 1-click `[data-testid="select-readonly-scopes-button"]` (for non-admin read scopes), `[data-testid="select-all-scopes-button"]`, `[data-testid="select-all-projects-button"]`, and `.kb-device-scope-badge-sensitive` (`Elevated`) indicators without inline `style={{}}`.

3. **Route-Guard Parity & Mandatory Session Enforcement (`useSessionGuard.ts`, `AuthContext.tsx`, `realtime/context.tsx`, `AppShell.tsx`, `routes.tsx`, `DeviceActivatePage.tsx`):**
   - Added `'/oauth/device'` to `PUBLIC_PATH_PREFIXES` and `AUTH_RESET_PATH_PREFIXES` in `useSessionGuard.ts`, `PUBLIC_PATH_PREFIXES` in `AuthContext.tsx`, `isPublicAuthRoute()` in `realtime/context.tsx`, and `isPublicRoute` in `AppShell.tsx`.
   - Extended `useSessionGuard` with `UseSessionGuardOptions` (`{ enabled?: boolean; requireSession?: boolean }`) plus `buildSafeNextTarget` (stripping `user_code` from `/login?next=...` redirects).
   - Enforced `useSessionGuard({ enabled: true, requireSession: true })` inside both `DeviceActivationRouteGuard` (`kanban/web/src/app/routes.tsx` wrapping `activate` and `oauth/device`) and `DeviceActivatePage.tsx` before rendering lookup or consent UI.

## Forensic Evidence Map

| Requirement | Code Location | Test / Visual Proof |
| :--- | :--- | :--- |
| URL `?user_code=` scrubbing & manual verify | `kanban/web/src/features/oauth/DeviceActivatePage.tsx` | `SEC_WEBAUTH_002.test.tsx` (Tests 2a, 3), `01-prefill-scrubbed-verify-*.png` |
| Least-privilege scope/project defaults | `kanban/web/src/features/oauth/DeviceActivatePage.tsx` (`isSensitiveScope`, `handleLookup`) | `SEC_WEBAUTH_002.test.tsx` (Tests 1, 2a), `DeviceActivatePage.test.tsx`, `02-consent-least-privilege-*.png` |
| `useSessionGuard` enforcement & `/oauth/device` parity | `useSessionGuard.ts`, `AuthContext.tsx`, `realtime/context.tsx`, `AppShell.tsx`, `routes.tsx` | `SEC_WEBAUTH_002.test.tsx` (Test 2b), `useSessionGuard.test.tsx`, `AuthContext.test.tsx` |
| Oversized payload bounds & unmount safety | `DeviceActivatePage.tsx` (`formatUserCodeInput`, `isMountedRef`) | `SEC_WEBAUTH_002.test.tsx` (Test 4) |
| Build, lint, types, API schema, ASCII hyphens | `docs/qa/KAN-661/build-check.txt` | `tsc`, `eslint --max-warnings 0`, `check:api`, `vite build`, `check_no_dashes --all` exit `0` |

## Test & Static Check Proof

- `docs/qa/KAN-661/unit-test-results.txt` - Unedited Vitest output with coverage report (`>=95%` across Stmts/Branch/Funcs/Lines on touched modules `DeviceActivatePage.tsx`, `useSessionGuard.ts`, `AuthContext.tsx`) plus regression suites.
- `docs/qa/KAN-661/build-check.txt` - Unedited output of `typecheck`, `lint`, `check:api`, `build`, and `check_no_dashes --all`.
- `docs/qa/KAN-661/git-diff.patch` - Unified diff against `c0d3c246`.
- `docs/qa/KAN-661/changed-files-manifest.txt` - Verified via `sha256sum -c`.
