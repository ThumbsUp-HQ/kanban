# API Specialist Gate Review: KAN-590

- **Ticket**: `KAN-590` (Trophy Yard Read API, Achievement Preferences Validation, Profile Tab & Interactive Trophy Yard UI)
- **Reviewer**: `@spec-qa` (Dual API + UI Specialist Gate)
- **Merged Commit SHA**: `0b57575dee3901cecfb6f5e36be46767a78394e5` (Round-2 remediation merged onto `main`)
- **QA Stack Verified**: Live isolated local PostgreSQL + ASGI server at `http://127.0.0.1:18921` (`v0.2.2514`)
- **Scope**: `kanban/api/v1/achievements.py`, `kanban/api/v1/user_settings.py`, `kanban/api/v1/__init__.py`, `kanban/web/src/features/achievements/{achievementsApi.ts,TrophyYardPanel.tsx,TrophyCard.tsx,TrophyYard.css,silentUnreadStore.ts}`, `kanban/web/src/features/settings/PersonalSettingsPage.tsx`, `kanban/web/src/app/Topbar.tsx`

---

### 1. REST API & Security Evaluation

#### A. Trophy Yard Read Endpoint (`GET /api/v1/users/me/achievements`)
- Mounted in `kanban/api/v1/__init__.py` (`achievements_router`), authenticated via `Depends(get_principal)` and `Depends(get_rls_session)` (`FORCE RLS`).
- Returns strict `ConfigDict(extra="forbid")` `UserAchievementsResponse` containing:
  - `summary`: `total_unlocked`, `total_available` (`76`), `treat_score` (`10/25/50/100/250`), `human_actions_total`, `agent_delegated_total`, `best_zero_defect_streak`, `achievement_toast_mode`, `pinned_achievement_ids`, `focus_mute_until`.
  - `series_progress`: `12` progressive 5-tier series with `current_value`, `current_streak`, `best_streak`, `highest_unlocked_tier`, `next_threshold`, `progress_pct`, and ordered `tiers`.
  - `single_milestones`: `16` single-shot/secret cards.
- **Secret Metadata Masking**: `_build_single_milestone` masks locked secret entries (`is_secret=True` and `unlocked=False`) to `title="???"` and `description="Secret Meatloaf Milestone - keep exploring Kanban to unlock!"` server-side.

#### B. Preferences, 1h Focus Mute & Pin Validation (`GET/PATCH /api/v1/users/me/preferences`)
- Validates `achievement_toast_mode` (`"all" | "rare_plus" | "silent"`), `focus_mute_minutes` (`0..1440`, setting/clearing `achievement_focus_mute_until`), and `pinned_achievement_ids` (`<= 3` unique owned achievement UUIDs, returning HTTP `422` on duplicates, invalid UUIDs, `> 3` items, or unowned IDs).
- Live Playwright QA verified activating `1h Focus Mute` (`focus_mute_minutes: 60`) suppressed toast popups while triggering `topbar-trophy-silent-dot` and `trophy-silent-dot` on silent unlock, and verified clearing mute restored live toasts.

#### C. Windowed Mascot Boop Telemetry & Immediate Refresh (`TrophyYardPanel.tsx`)
- `handleBoop` enforces trailing `BOOP_SHORT_WINDOW_MS = 10_000` (`>= 5` clicks) OR `BOOP_LONG_WINDOW_MS = 60_000` (`>= 20` clicks), awaits `queryClient.refetchQueries({ queryKey: ['myAchievements'] })`, and updates feedback to `"Meatloaf loved that! Check your badges below."` upon resolution.
- Live QA verified: 3 clicks + `10.5s` wait + 2 clicks kept `meatloaf_boop` masked as `"???"`; 5 rapid clicks within `< 1s` unlocked `Meatloaf Boop!`.

---

### 2. Verification & Test Metrics

- **Targeted Pytest on `0b57575d`**: `test_achievements_api.py` passed inside the `35 passed in 8.11s` suite (`kanban/tests/achievements/`).
- **Targeted Vitest on `0b57575d`**: `TrophyYardPanel.test.tsx` (11/11) passed inside the `41 passed in 2.54s` suite (`src/features/achievements/`).
- **Typography Compliance**: Plain ASCII hyphens only (0 em-dashes or en-dashes).

---

### 3. Gate Verdict

The Trophy Yard API, `1h Focus Mute` preference contract, secret masking, pinned preference validation, and sliding-window boop integration pass all security and contract requirements.

**VERDICT: APPROVED**
