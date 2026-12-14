# UI/UX Specialist Gate Review (Round 2) - KAN-813

- **Ticket:** `KAN-813` (`[SEC-PUBSHR-005] Public Share Admin API Unseals Live Bearer Tokens at AAL1 Without Freshness or No-Store Headers`)
- **Merged Commit (`main`):** `11b9c70ba2ca39c77a9f3559374d82320f2d4001` (remediating Round-1 commit `7860e5945196a6395b0f23fc6db03dffd74e4d17`)
- **Specialist Reviewer:** `ux-architect` (ArchitectUX)
- **Review Scope:** Round-2 Verification of `ProjectPublicSharePanel.tsx` Redacted Active Share UX, In-Place WebSudo AAL2 Step-Up Reveal Flow, `HeaderPills.tsx` AAL1 Compatibility, Non-Caching Admin Headers, and Zero UI Regression Audit
- **Verdict:** **APPROVED**

---

## 1. Files & Artifacts Audited Directly from Disk

1. `kanban/web/src/features/settings/ProjectPublicSharePanel.tsx` (lines 1-677)
2. `kanban/web/src/features/settings/ProjectPublicSharePanel.css` (lines 1-400)
3. `kanban/web/src/features/settings/__tests__/ProjectPublicSharePanel.test.tsx` (lines 1-974)
4. `kanban/web/src/components/help/WebSudoModalHost.tsx` (lines 44-112)
5. `kanban/web/src/api/client.ts` (lines 22-58)
6. `kanban/api/v1/public_shares.py` (via `docs/qa/KAN-813/git-diff.patch`, lines 1-100)
7. `kanban/services/public_share_service.py` (via `docs/qa/KAN-813/git-diff.patch`, lines 101-271)
8. `docs/qa/KAN-813/git-diff.patch` (lines 1-1530)
9. `docs/qa/KAN-813/unit-test-results.txt` (lines 1-71)
10. `docs/qa/KAN-813/contract-sample.json`

---

## 2. Round-1 Defect Delta & Remediation Verification

### 2.1 Round-1 Finding (Resolved)
- **Round-1 Defect (`7860e5945196a6395b0f23fc6db03dffd74e4d17`):** When `GET /api/v1/projects/{project_ref}/public-shares` redacted `share_url: null` and `share_path: null` for AAL1 or stale-AAL2 sessions, `resolveShareDisplayUrl(item)` returned `""` and `ProjectPublicSharePanel.tsx` rendered `<ExampleSnippet value="" copyable />`, presenting a live `"Copy"` button that copied an empty string onto the administrator's clipboard without offering an AAL2 reveal action.
- **Round-2 Fix (`11b9c70ba2ca39c77a9f3559374d82320f2d4001`):** Completely resolved in `kanban/web/src/features/settings/ProjectPublicSharePanel.tsx` (lines 119-217, 384-432):
  1. **Explicit Locked State with Zero Empty Copy Widget (`lines 391-410`):** When `!item.is_revoked && displayUrl.length === 0`, `<ExampleSnippet>` and the `"Open"` anchor are unmounted completely. Instead, `.kb-public-share-url-cell` renders:
     - `<span className="kb-public-share-redacted" data-testid="public-share-locked-${item.id}">Hidden - 2FA required</span>`
     - `<button type="button" className="kb-btn kb-btn-secondary kb-public-share-action-btn" data-testid="reveal-public-share-btn-${item.id}" disabled={isBusy || isRevealing}>Verify 2FA to Reveal</button>`
  2. **In-Place AAL2 Step-Up Reveal (`handleRevealUrls`, `lines 181-217`):** Invokes `getActiveAal2StepUpHandler()` (`kanban/web/src/api/client.ts`, lines 55-57; registered by `WebSudoModalHost.tsx`, lines 53-61) with `{ challengeId: 'aal2-stepup', methods: ['webauthn', 'totp'] }`, re-fetches `listProjectPublicShares(projectKey, true)` upon verification, and transitions rows cleanly from locked to `<ExampleSnippet copyable value={displayUrl} />` + `"Open"` link.
  3. **Graceful Cancellation & Actionable Un-Enrolled 2FA Guidance (`lines 183-188, 198-213`):**
     - Cancelling WebSudo (`verified === false` or `isAal2StepUpCancelled(err)`) clears `isRevealing` quietly without displaying spurious error banners.
     - If no step-up handler is mounted or if `stillLocked` remains `true` after verification (account lacks enrolled MFA), `public-share-error-banner` (`role="alert"`, `lines 581-589`) guides the admin to enroll a Passkey or Authenticator App in Personal Settings.
  4. **Cross-Action Auto-Refresh (`lines 154-175`):** Subscribes to `window` `'kb:aal2-stepup-success'` (dispatched by `WebSudoModalHost.tsx`, line 94), automatically refreshing and unsealing all active share rows whenever any WebSudo elevation completes in the session.

---

## 3. End-to-End Frontend & Backend UX Contract Verification

1. **`HeaderPills.tsx` Zero-Popup Board Load at AAL1:**
   - `GET /api/v1/projects/{project_ref}/public-shares` continues returning `200 OK` with `active_count` and full preset metadata (`name`, `shared_views`, `default_view`, `metadata_policy`, `is_revoked`) at AAL1 while keeping `share_url: null` and `share_path: null` (`kanban/services/public_share_service.py`, lines 775-821).
   - `HeaderPills` renders `N Public Links Active` on project load without triggering intrusive AAL2 WebSudo prompts during normal board browsing (`ProjectPublicSharePanel.test.tsx`, lines 503-557).
2. **Non-Caching Admin Headers Guarantee Immediate Post-Step-Up Reveal:**
   - `AdminPublicShareRoute` (`kanban/api/v1/public_shares.py`, lines 42-69, 78) stamps `Cache-Control: no-store, max-age=0` and `Pragma: no-cache` on every `2xx` and `4xx/5xx` admin public-share response, ensuring browsers never serve a stale AAL1 `share_url: null` cached payload when `ProjectPublicSharePanel.tsx` re-fetches immediately after AAL2 step-up.
3. **Role-Based Governance & Semantic Design Tokens:**
   - Both Workspace Admins and Project Admins can click `Verify 2FA to Reveal` to unseal and copy active share URLs once verified at fresh AAL2 (`test_public_shares_api.py`, lines 284-320), and both retain immediate 1-click `Revoke` / `Revoke All` emergency controls even while URLs are hidden at AAL1.
   - Zero inline styles were introduced; `.kb-public-share-url-cell`, `.kb-public-share-redacted`, and `.kb-btn.kb-btn-secondary.kb-public-share-action-btn` (`ProjectPublicSharePanel.css`, lines 209-215, 256-266, 329-333) use pure semantic CSS variables across Light, Dark, and System themes and responsive `< 1024px` stacked card layouts (`lines 376-400`).
4. **Automated Test & Coverage Proof:**
   - Frontend: `14/14` Vitest tests pass in `ProjectPublicSharePanel.test.tsx` (`100%` Statements, `98.37%` Branches, `100%` Functions, `100%` Lines on `ProjectPublicSharePanel.tsx`; `docs/qa/KAN-813/unit-test-results.txt`, lines 49-71).
   - Backend: `86/86` public-share security/API tests and `14/14` parity tests pass (`98%` coverage on `kanban/api/v1/public_shares.py`, `97%` on `kanban/services/public_share_service.py`; `unit-test-results.txt`, lines 1-44).

---

## 4. Final Gate Decision

**Verdict: `APPROVED`**

Commit `11b9c70ba2ca39c77a9f3559374d82320f2d4001` cleanly resolves the Round-1 `ProjectPublicSharePanel.tsx` redacted-URL UX defect while preserving `SEC-PUBSHR-005` fail-closed AAL2 token unsealing, mandatory `no-store` admin headers, zero-popup `HeaderPills` AAL1 board loading, semantic design-token styling, and `100%` statement / line test coverage on `ProjectPublicSharePanel.tsx`.
