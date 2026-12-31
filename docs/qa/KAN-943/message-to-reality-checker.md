# Verification Packet: KAN-943

**Summary:** [DESIGN-AUDIT-19] Fix "at anytime" typo across 3 onboarding components, standardize "/llms.txt" leading slash, and hide Configure Automation Level link from VIEWER / WORKSPACE_GUEST on Workspace Home.

**Branch:** `feat/KAN-943` (rooted at `d1e57051a`)

## Turn-1 Primary Source Files

- `kanban/web/src/app/routes.tsx` - Fix `"at anytime"` typo to `"at any time"` with `/llms.txt` and gate `workspace-home-configure-onboarding-link` with `canConfigureAutomation`
- `kanban/web/src/components/onboarding/AgentQuickSetupCard.tsx` - Fix `"at anytime"` typo to `"at any time"` with `/llms.txt`
- `kanban/web/src/features/settings/AgentOnboardingPromptCard.tsx` - Fix `"at anytime"` typo to `"at any time"` with `/llms.txt`
- `kanban/web/src/app/routes.test.tsx` - Update copy assertion and add KAN-943 role-gating test for `VIEWER`, `WORKSPACE_GUEST`, `PROJECT_ADMIN`, `WORKSPACE_ADMIN`
- `kanban/web/src/components/onboarding/AgentQuickSetupCard.test.tsx` - Update copy assertion and verify zero `"at anytime"` substring
- `kanban/web/src/features/settings/__tests__/AgentOnboardingPromptCard.test.tsx` - Update copy assertion and verify zero `"at anytime"` substring

## Verification Summary

1. **Typo and path fix:** All 3 onboarding components (`routes.tsx`, `AgentQuickSetupCard.tsx`, `AgentOnboardingPromptCard.tsx`) updated from `"point me at the llms.txt at anytime to reconfigure"` to `"point me at /llms.txt at any time to reconfigure"`.
2. **Role gating:** `canConfigureAutomation = !isViewer && (canCreateProject || hasProjectAdmin)` in `routes.tsx` omits `workspace-home-configure-onboarding-link` from the DOM for `VIEWER` and `WORKSPACE_GUEST`, while showing it for `PROJECT_ADMIN` and `WORKSPACE_ADMIN`.
3. **Tests:**
   - `routes.test.tsx`: 45 passed (includes new KAN-943 test covering `VIEWER`, `WORKSPACE_GUEST`, `PROJECT_ADMIN`, `WORKSPACE_ADMIN`, corrected copy, and absence of `"at anytime"`).
   - `AgentQuickSetupCard.test.tsx`: updated copy assertion + negative `"at anytime"` check (`100%` lines/stmts/funcs coverage).
   - `AgentOnboardingPromptCard.test.tsx`: updated copy assertion + negative `"at anytime"` check (`99.27%` lines coverage).
   - Combined run: `3 passed (3)`, `78 passed (78)`, `EXIT=0`.
4. **Build and lint:** `tsc --noEmit` (`EXIT=0`), `eslint --max-warnings 0` (`EXIT=0`), `vite build` (`EXIT=0`), `check_no_dashes.py --all` (`EXIT=0`).
5. **Visual proof:** All 3 1440x900 screenshots captured via Vite preview with mocked `/api/v1/auth/session` and `/api/v1/auth/me` and stubbed `WebSocket`/`EventSource` (`OPEN` state), verified free of offline/reconnecting banners:
   - `docs/qa/KAN-943/screenshots/workspace-home-admin-desktop-light-1440x900.png` (Light, WORKSPACE_ADMIN, corrected copy + link)
   - `docs/qa/KAN-943/screenshots/workspace-home-viewer-desktop-light-1440x900.png` (Light, VIEWER, corrected copy, link omitted)
   - `docs/qa/KAN-943/screenshots/workspace-home-admin-desktop-dark-1440x900.png` (Dark, WORKSPACE_ADMIN, corrected copy + link)
