# KAN-897 Verification Proof Packet (Turn 1)

| Check | Result | Evidence |
| :--- | :--- | :--- |
| Setup Step 4 (`Step X of 4`, 960px, clear codes, 2 CTAs) | PASS | `kanban/web/src/features/auth/SetupClaimPage.tsx`, `kanban/web/src/features/auth/auth.css` |
| `AgentQuickSetupCard` reconfigure hint (Levels 1-4) | PASS | `kanban/web/src/components/onboarding/AgentQuickSetupCard.tsx`, `AgentQuickSetupCard.css` |
| `WorkspaceHomeInner` active-level strip + QueryClient guard | PASS | `kanban/web/src/app/routes.tsx`, `kanban/web/src/app/AppShell.css` |
| Unit tests (`SetupClaimPage`, `routes`, `AgentQuickSetupCard`) | PASS (5 files, 123 tests) | `docs/qa/KAN-897/unit-test-results.txt` |
| Typecheck, ESLint (`--max-warnings 0`), Vite build | PASS (0 errors, 0 warnings) | `docs/qa/KAN-897/build-check.txt` |
| Playwright visual checks (desktop light/dark, mobile `390x844`, 0 overflow) | PASS (5 screenshots) | `docs/qa/KAN-897/screenshots/` |
| Unicode dash hygiene (`scripts.check_no_dashes --all`) | PASS | Verified 0 em/en-dashes |

## Screenshots
- `docs/qa/KAN-897/screenshots/setup-step4-desktop-light.png` (1440x900)
- `docs/qa/KAN-897/screenshots/setup-step4-desktop-dark.png` (1440x900)
- `docs/qa/KAN-897/screenshots/setup-step4-mobile.png` (390x844, `scrollWidth <= innerWidth`)
- `docs/qa/KAN-897/screenshots/workspace-home-strip-desktop.png` (1440x900)
- `docs/qa/KAN-897/screenshots/workspace-home-strip-mobile.png` (390x844, `scrollWidth <= innerWidth`)
