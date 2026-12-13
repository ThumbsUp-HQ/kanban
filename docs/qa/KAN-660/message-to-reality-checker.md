## Turn-1 Primary Source Files

Inspect these primary non-`docs/qa/` files directly via `repo_read_file` on Turn 1:

| File | Exact HEAD Line Range | Role |
| :--- | :--- | :--- |
| `kanban/web/e2e/auth/sec-webauth-001.spec.ts` | `L1-L168` | Test |
| `kanban/web/src/api/client.ts` | `L285-L295, L406-L417, L425-L432` | Primary Source |
| `kanban/web/src/app/CommandPalette.tsx` | `L16-L699` | Primary Source |
| `kanban/web/src/app/Topbar.test.tsx` | `L460-L466, L505-L511, L537-L543` | Test |
| `kanban/web/src/app/Topbar.tsx` | `L23-L29, L254-L288` | Primary Source |
| `kanban/web/src/app/__tests__/MenuConsolidation_KAN362.test.tsx` | `L2-L8, L14-L21, L25-L31, L429-L457` | Test |
| `kanban/web/src/app/__tests__/SEC_WEBAUTH_001.test.tsx` | `L1-L340` | Test |
| `kanban/web/src/features/auth/LoginPage.tsx` | `L21-L27, L49-L55, L91-L115` | Primary Source |

---

# Reality Checker Verification Packet - KAN-660 (SEC-WEBAUTH-001)

Ticket: KAN-660 (`[SEC-WEBAUTH-001][HIGH] Incomplete Logout & 204/401 Cache and CSRF Teardown Causes Cross-User Cache Leakage and Passkey Auto-Login Loop`, `CWE-613`)
Branch: `fix/KAN-660-logout-cache-csrf-clear` (branched cleanly from `b1f30469`)

## Implemented Security Controls

1. **`kanban/web/src/api/client.ts`**:
   - On HTTP `401` inside `executeRequest`, calls `setCsrfToken(null)` before dispatching `kb:auth-unauthorized` so cached CSRF tokens never survive session expiry.
   - Inside `apiFetch`, executes `/api/v1/auth/logout` teardown (`setCsrfToken(null)` and `window.dispatchEvent(new CustomEvent('kb:auth-logout'))`) **before** the HTTP `204` early return.
2. **`kanban/web/src/app/Topbar.tsx`**:
   - Routes `handleLogout` through `apiFetch('POST', '/api/v1/auth/logout')` (sending `X-CSRF-Token` via `executeRequest`) instead of raw `apiClient.post` / bypassing `apiFetch` invariants.
   - Inside `finally`, guarantees `setCsrfToken(null)`, `queryClient.clear()`, `setAvatarMenuOpen(false)`, dispatches `kb:auth-logout`, and navigates via `window.location.assign('/login?logged_out=1')`.
   - Subscribes to `kb:auth-logout` and `kb:auth-unauthorized` to run `setCsrfToken(null)` and `queryClient.clear()` whenever logout or HTTP `401` occurs anywhere in the app.
3. **`kanban/web/src/app/CommandPalette.tsx`**:
   - Subscribes to `kb:auth-logout` and `kb:auth-unauthorized` to execute `setCsrfToken(null)`, `queryClient.clear()`, reset `query`/`selectedIndex`/`liveSearchResults`, increment `cacheEpoch` (forcing `wsFeatures`, `projEffective`, and `issuesFromCache` `useMemo` blocks to recompute against the cleared cache), and call `onClose()` only when `isOpen` is true.
4. **`kanban/web/src/features/auth/LoginPage.tsx`**:
   - Retains `?logged_out=1`, `?no_auto_passkey=1`, and error URL parameter guards on `skipAutoPasskey`.
   - Subscribes to `kb:auth-logout` and `kb:auth-unauthorized` to run `setCsrfToken(null)`, flip `authEventSuppressedPasskey = true`, and mark `autoPasskeyAttemptedRef.current = true` so shared/public browsers never auto-prompt Passkeys after logout or 401 expiry.

## Evidence Artifacts in `docs/qa/KAN-660/`

- `git-diff.patch`: Complete scoped diff against base `b1f30469`.
- `unit-test-results.txt`: Full `@kanban/web` Vitest unit + coverage run (`324/324` files passed, `5056/5056` tests passed; `client.ts` `99.48%` stmts, `Topbar.tsx` `97.98%` stmts, `CommandPalette.tsx` `97.74%` stmts, `LoginPage.tsx` `97.98%` stmts; overall `98.81%` stmts / `99.20%` lines).
- `build-check.txt`: Verbatim `pnpm --dir kanban/web typecheck`, `lint`, `check:api`, `build`, and `uv run python3 -m scripts.check_no_dashes --all` (`0` errors, `0` warnings).
- `screenshots/`: 6 annotated Playwright screenshots (`desktop` 1440x900, `tablet` 1024x768, `mobile` 390x844) capturing both authenticated Topbar logout menu and post-logout `/login?logged_out=1` passkey-suppressed view (`6/6` E2E specs passed with zero console errors or unmatched API calls).
- `api-specialist-review.md`: `N/A - Pure Frontend Ticket`.
- `changed-files-manifest.txt`: SHA-256 manifest verified via `sha256sum -c`.
