## Turn-1 Primary Source Files

Inspect these primary non-`docs/qa/` files directly via `repo_read_file` on Turn 1:

| File | Exact HEAD Line Range | Role |
| :--- | :--- | :--- |
| `kanban/web/src/app/AppShell.tsx` | `L235-L242` | Primary Source |
| `kanban/web/src/app/routes.tsx` | `L2452-L2488, L2686-L2704` | Primary Source |
| `kanban/web/src/features/auth/AuthContext.test.tsx` | `L27-L34` | Test |
| `kanban/web/src/features/auth/AuthContext.tsx` | `L52-L58` | Primary Source |
| `kanban/web/src/features/auth/useSessionGuard.test.tsx` | `L37-L63` | Test |
| `kanban/web/src/features/auth/useSessionGuard.ts` | `L41-L361` | Primary Source |
| `kanban/web/src/features/oauth/DeviceActivatePage.css` | `L277-L347` | Primary Source |
| `kanban/web/src/features/oauth/DeviceActivatePage.tsx` | `L2-L507` | Primary Source |
| `kanban/web/src/features/oauth/__tests__/DeviceActivatePage.test.tsx` | `L65-L656` | Test |
| `kanban/web/src/features/oauth/__tests__/SEC_WEBAUTH_002.test.tsx` | `L1-L458` | Test |
| `kanban/web/src/realtime/context.tsx` | `L47-L54` | Primary Source |

---

# Reality-Checker Forensic Orientation - KAN-661 (`SEC-WEBAUTH-002`)

**Ticket:** `KAN-661` (`[SEC-WEBAUTH-002][HIGH] RFC 8628 Device Activation Pre-Selects All Scopes/Projects, Retains user_code in URL History, and Lacks /oauth/device Guard Parity`)
**Status:** Merged and verified on `main` (`>=95%` coverage, `0` warnings, API + UI Dual Specialist Gate `APPROVED`)

## Turn-1 Mandatory Primary Source Files (Read Directly via `repo_read_file`)

| Primary Repository File | Role in `KAN-661` (`SEC-WEBAUTH-002`) |
| :--- | :--- |
| `kanban/web/src/features/oauth/DeviceActivatePage.tsx` | Scrubs `?user_code=` from URL history on mount, requires manual `Verify & Continue` confirmation, resets `selectedScopes` and `selectedProjects` to `[]` least-privilege defaults, and enforces `useSessionGuard({ enabled: true, requireSession: true })` |
| `kanban/web/src/features/auth/useSessionGuard.ts` | Adds `'/oauth/device'` to `PUBLIC_PATH_PREFIXES` and `AUTH_RESET_PATH_PREFIXES`, adds `requireSession` enforcement, and strips `user_code` in `buildSafeNextTarget` |
| `kanban/web/src/app/routes.tsx` | Wraps `activate` and `oauth/device` routes in `DeviceActivationRouteGuard` |
| `kanban/web/src/features/auth/AuthContext.tsx` | Adds `'/oauth/device'` public auth route guard parity |
| `kanban/web/src/features/oauth/__tests__/SEC_WEBAUTH_002.test.tsx` | Full feature and negative security invariant test suite for `SEC-WEBAUTH-002` |
| `kanban/web/src/features/oauth/__tests__/DeviceActivatePage.test.tsx` | Regression coverage for RFC 8628 device activation consent flows |

*(When citing any `.png` screenshot, inspect all 6 viewport screenshots in `docs/qa/KAN-661/screenshots/` via `repo_view_image`.)*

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
