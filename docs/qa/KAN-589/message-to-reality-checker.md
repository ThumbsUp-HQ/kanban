# Message to Reality-Checker: KAN-589

- **Ticket:** `KAN-589` ([Meatloaf-02] Frontend Scroll-to-End Read Observers, Sparkle/UX Hooks & Non-Intrusive Micro-Toast Host)
- **Authoritative Merged Commit SHA:** `0b57575dee3901cecfb6f5e36be46767a78394e5`

## Requirement-to-Proof Mapping (Round 2)
1. **Telemetry Client & Scroll-to-End Read Observer:**
   - `kanban/web/src/features/achievements/telemetryTypes.ts`, `telemetryClient.ts` (`<= 20` events per `3000ms` or `visibilitychange` flush, session dedup, silent failure handling), and `useReadCompletionObserver.ts` (`IntersectionObserver` + visible dwell `Math.min(15000, Math.max(2000, wordCount * 120))`).
   - Wired into `IssueSurface.tsx`, `CommentCard.tsx`, `ActivitySection.tsx`, `PageEditorPane.tsx`, `DocsCenterPage.tsx`, `SparkleCompletionPlugin.ts`, `sparkleClient.ts`, `shortcuts.ts`, and `ThemeProvider.tsx` (`docs/qa/KAN-589/git-diff.patch`).
2. **Non-Intrusive Micro-Toast Host, Silent Unread Dot & Focus Mute:**
   - `AchievementToastHost.tsx` + `AchievementToastHost.css` mounted in `AppShell.tsx` subscribing to `notifications:self` for `notification.achievement_unlocked` (and registered in `SSE_EVENT_NAMES` in `realtime.ts`).
   - Round-2 fixes: added top-left unread tier counter badge in `AchievementToastHost.tsx`, added `silentUnreadStore.ts` + silent gold indicator dot in `Topbar.tsx` (avatar menu link) & `PersonalSettingsPage.tsx` (Profile Trophy Yard tab) when `silent: true` / `focus_mute_until` suppresses popups, enforced `340px x 68px` bottom-right geometry, zero inline `style` attributes, `5.5s` hover-pausable auto-dismiss, `2.5s` burst coalescer, reduced-motion fallback, and click navigation to `/settings/profile?tab=achievements#<slug>`.
3. **Automated Tests & Coverage (`>=95%`):**
   - Verified verbatim in `docs/qa/KAN-589/unit-test-results.txt` (`15 passed (15)` targeted files, `302 passed (302)` tests, `99.28%` Stmts / `95.79%` Branch / `98.95%` Funcs / `99.73%` Lines; `AchievementToastHost.tsx` 100% lines / 96.22% branch, `useReadCompletionObserver.ts` 100% lines / 94.28% branch, `telemetryClient.ts` 100% lines, `sparkleClient.ts` 99.08% lines, `realtime.ts` 99.41% lines, `Topbar.tsx` 99.25% lines, `silentUnreadStore.ts` 100% lines) + full Vitest (`313 passed (313)` files, `4912 passed (4912)` tests, exit 0).
4. **Live Zero-Mock Playwright Screenshots & Specialist Audits:**
   - Fresh responsive screenshots on `0b57575d` in `docs/qa/KAN-589/screenshots/` (`kan589-single-toast-light-1440x900.png`, `kan589-single-toast-dark-1440x900.png`, `kan589-coalesced-toast-light-1440x900.png`, `kan589-coalesced-toast-dark-1440x900.png`, tablet `768x1024`, mobile portrait `390x844`, mobile landscape `844x390`).
   - Specialist sign-offs (`api-specialist-review.md` fixed to document `credentials: 'same-origin'` and `ui-specialist-review.md`) in `docs/qa/KAN-589/`.
   - Static/build gates in `docs/qa/KAN-589/build-check.txt`.
