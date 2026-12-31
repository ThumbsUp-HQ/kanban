### UI/UX Specialist Review - KAN-943 (`feat/KAN-943` @ `b0cae88ae`, code `7bc295b84`)

**Scope Inspected:**
- `docs/qa/KAN-943/git-diff.patch`
- `docs/qa/KAN-943/primary-source-excerpts.md`
- `docs/qa/KAN-943/screenshots/workspace-home-admin-desktop-light-1440x900.png`
- `docs/qa/KAN-943/screenshots/workspace-home-viewer-desktop-light-1440x900.png`

**Findings:**
1. **Copy Accuracy:**
   - Verified `"point me at /llms.txt at any time to reconfigure"` across `routes.tsx`, `AgentQuickSetupCard.tsx`, and `AgentOnboardingPromptCard.tsx` (fixed `"at anytime"` -> `"at any time"` and added leading slash to `"/llms.txt"`).
   - Visually confirmed exact string in both `ADMIN` and `VIEWER` onboarding strips.
2. **RBAC Link Visibility:**
   - `routes.tsx` gates `workspace-home-configure-onboarding-link` behind `canConfigureAutomation` (`!isViewer && (canCreateProject || hasProjectAdmin)`).
   - `ADMIN` (`workspace-home-admin-desktop-light-1440x900.png`): `Configure Automation Level ->` is clearly visible next to `Dismiss`.
   - `VIEWER` (`workspace-home-viewer-desktop-light-1440x900.png`): `Configure Automation Level ->` is cleanly omitted; `Dismiss` remains right-aligned with no empty gap or layout shift.
   - Unit tests cover `VIEWER`, `WORKSPACE_GUEST`, `PROJECT_ADMIN`, and `WORKSPACE_ADMIN`.
3. **Whitespace, Contrast, and Screenshot Hygiene:**
   - Clean layout, generous whitespace, and WCAG AA contrast across both screenshots.
   - Zero offline or "Reconnecting..." banners.

**Verdict:** **`APPROVED`**


### UI/UX Specialist Delta Check - KAN-943 (`b2b9f0323`)

**Screenshot Inspected:**
- `docs/qa/KAN-943/screenshots/workspace-home-admin-desktop-dark-1440x900.png`

**Findings:**
- Dark mode contrast is crisp and WCAG AA compliant across the badge, copy, link, and `Dismiss` button.
- Corrected copy reads exactly: `Tell your agent "point me at /llms.txt at any time to reconfigure".`
- `Configure Automation Level ->` link is clearly visible next to `Dismiss` for `ADMIN`.
- Zero offline or "Reconnecting..." banners; balanced spacing and clean alignment.

**Verdict:** **`APPROVED`**
