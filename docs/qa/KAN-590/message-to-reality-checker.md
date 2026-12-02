# Message to Reality-Checker: KAN-590

- **Ticket:** `KAN-590` ([Meatloaf-03] User Profile Trophy Yard Gallery, Tiered Progress Bars & Pinned Showcase)
- **Authoritative Merged Commit SHA:** `0b57575dee3901cecfb6f5e36be46767a78394e5`

## Requirement-to-Proof Mapping (Round 2)
1. **Trophy Yard & Preferences API:**
   - `kanban/api/v1/achievements.py` (`GET /api/v1/users/me/achievements` returning `summary` including `focus_mute_until`, 12 `series_progress`, and 16 `single_milestones` with secret `"???"` masking while locked) and `kanban/api/v1/user_settings.py` (`achievement_toast_mode`, `focus_mute_minutes` up to `1440` min, and `<= 3` owned `pinned_achievement_ids` validation returning `422` for unowned/excess).
   - Verified verbatim in `docs/qa/KAN-590/unit-test-results.txt`: `achievements.py` 99%, `user_settings.py` 95%, and live contract payload in `docs/qa/KAN-590/contract-sample.json`.
2. **Trophy Yard UI, Tier Borders, Cumulative Hover Tooltip, Focus Mute & Sliding-Window Boop:**
   - `TrophyYardPanel.tsx`, `TrophyCard.tsx` (rendering `<MeatloafCardFrame />` with exact remaining count `N more to next tier`), `TrophyYard.css`, `achievementsApi.ts`, `silentUnreadStore.ts`, and `PersonalSettingsPage.tsx` (`?tab=profile` default, `?tab=achievements` + `#<slug>` highlight + silent dot clearance).
   - Round-2 fixes: added `"1h Focus Mute"` toggle button + active countdown pill in `TrophyYardPanel.tsx`, wired `refetchQueries` in `useBoopMeatloafMutation` so booping refreshes unlocked count / Trophy Yard immediately, added `\u00d7` unpin action on populated pinned showcase slots, and constrained `.kb-trainer-identity` (`flex: 1 1 280px`) so the `h2` never crowds the stat pills.
   - Verified verbatim in `docs/qa/KAN-590/unit-test-results.txt`: `TrophyYardPanel.tsx` 99.33% stmts / 96.29% branch / 99.23% lines, `TrophyCard.tsx` 98.33% stmts / 95.72% branch / 100% lines, `PersonalSettingsPage.tsx` 99.5% stmts / 96.79% branch / 100% lines, `achievementsApi.ts` 100% across all metrics, plus full Vitest `313 passed (313)` files (`4912 passed (4912)` tests).
3. **Live Responsive Visual Verification & Specialist Audits:**
   - Fresh screenshots on `0b57575d` across dark/light `1440x900`, hover tooltip, epic/legendary & single milestones, tablet `768x1024`, mobile portrait `390x844`, and mobile landscape `844x390` in `docs/qa/KAN-590/screenshots/`.
   - `docs/qa/KAN-590/api-specialist-review.md`, `docs/qa/KAN-590/ui-specialist-review.md`, and `docs/qa/KAN-590/build-check.txt`.
