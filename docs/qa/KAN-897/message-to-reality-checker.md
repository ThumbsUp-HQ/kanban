# KAN-897 Verification Proof Packet (Turn 1)

| Check | Result | Evidence |
| :--- | :--- | :--- |
| Setup Step 4 (`Step X of 4`, 960px, clear codes, 2 CTAs) | PASS | `kanban/web/src/features/auth/SetupClaimPage.tsx`, `kanban/web/src/features/auth/auth.css` |
| `AgentQuickSetupCard` reconfigure hint (Levels 1-4) | PASS | `kanban/web/src/components/onboarding/AgentQuickSetupCard.tsx`, `AgentQuickSetupCard.css` |
| `WorkspaceHomeInner` active-level strip + QueryClient guard | PASS | `kanban/web/src/app/routes.tsx`, `kanban/web/src/app/AppShell.css` |
| Dark-mode card & cascade fix (`#1e232e` / `rgba(37,99,235,0.22)` + `#f9fafb`) | PASS | `kanban/web/src/features/settings/AgentOnboardingPromptCard.css`, `auth.css` |
| Unit tests (`SetupClaimPage`, `routes`, `AgentQuickSetupCard`, `AgentOnboardingPromptCard`) | PASS (6 files) | `docs/qa/KAN-897/unit-test-results.txt` |
| Typecheck, ESLint (`--max-warnings 0`), Vite build | PASS (0 errors, 0 warnings) | `docs/qa/KAN-897/build-check.txt` |
| Playwright visual checks (desktop light/dark, mobile `390x844`, 0 overflow) | PASS (6 screenshots) | `docs/qa/KAN-897/screenshots/` |
| Unicode dash hygiene (`scripts.check_no_dashes --all`) | PASS | Verified 0 em/en-dashes |

## Turn-1 Primary Source Files

| File | Line Range | Purpose |
| :--- | :--- | :--- |
| `kanban/web/src/features/auth/SetupClaimPage.tsx` | `L400-L490` | Step 3->4 `setRecoveryCodes([])` clear and Save/Skip Step 4 handlers |
| `kanban/web/src/features/auth/SetupClaimPage.tsx` | `L505-L535` | `Step X of 4` pill and conditional `.auth-panel--onboarding-levels` class |
| `kanban/web/src/features/auth/SetupClaimPage.tsx` | `L935-L990` | Step 4 `AgentOnboardingPromptCard` mount and Save/Skip CTAs |
| `kanban/web/src/features/auth/auth.css` | `L17-L92` | Scoped `.auth-container > .auth-panel` (560px / 960px) and mobile padding |
| `kanban/web/src/components/onboarding/AgentQuickSetupCard.tsx` | `L230-L259` | Plain-ASCII Levels 1-4 reconfigure hint |
| `kanban/web/src/app/routes.tsx` | `L690-L760` | `WorkspaceHomeInner` dismissible active-level strip |
| `kanban/web/src/app/routes.tsx` | `L835-L890` | `WorkspaceHomeWithQuery` `userPreferences` fetch and `QueryClient` guard |
| `kanban/web/src/app/AppShell.css` | `L220-L315` | Active-level strip layout, dark-mode parity, and mobile `>=44px` targets |
| `kanban/web/src/features/settings/AgentOnboardingPromptCard.css` | `L655-L715` | Dark-mode `.kb-level-card` (`#1e232e`) and `--selected` (`rgba(37,99,235,0.22)`) |

## Screenshots
- `docs/qa/KAN-897/screenshots/setup-step4-desktop-light.png` (1440x900)
- `docs/qa/KAN-897/screenshots/setup-step4-desktop-dark.png` (1440x900, `cardBg=rgb(30, 35, 46)`, `selBg=rgba(37, 99, 235, 0.22)`, `titleColor=rgb(249, 250, 251)`)
- `docs/qa/KAN-897/screenshots/setup-step4-mobile.png` (390x844, `panelWidth=358px`, `scrollWidth <= innerWidth`)
- `docs/qa/KAN-897/screenshots/workspace-home-strip-desktop.png` (1440x900)
- `docs/qa/KAN-897/screenshots/workspace-home-strip-desktop-dark.png` (1440x900)
- `docs/qa/KAN-897/screenshots/workspace-home-strip-mobile.png` (390x844, `scrollWidth <= innerWidth`)
