# API Specialist Gate Review: KAN-258

- **Ticket**: `KAN-258` (Epic: Meatloaf Collectible Achievements, PostgreSQL Counter Engine, Telemetry Beacons, Micro-Toasts, and Profile Trophy Yard)
- **Reviewer**: `@spec-qa` (Dual API + UI Specialist Gate)
- **Merged Commit SHA**: `0b57575dee3901cecfb6f5e36be46767a78394e5` (Round-2 remediation merged onto `main`)
- **QA Stack Verified**: Live isolated local PostgreSQL + ASGI server at `http://127.0.0.1:18921` (`v0.2.2514`)
- **Scope**: End-to-end integration of `KAN-588` (PostgreSQL `FORCE RLS` counter engine, `AchievementEvaluatorWorker`, profile/paste hooks, anti-cheat telemetry), `KAN-591` (28-badge WebP pack + 76-entry always-upsert catalog seeding), `KAN-589` (client dwell/telemetry, `AchievementToastHost` counter pill, silent unread store), and `KAN-590` (`/api/v1/users/me/achievements`, `1h Focus Mute`, and `/settings/profile?tab=achievements`).

---

### 1. End-to-End Architecture & Security Verification

1. **Always-Upsert Startup Seeding & Schema Parity**:
   - `kanban/app.py` (`_seed_achievement_catalog_on_startup`) unconditionally reconciles all `76` `achievement_definitions` rows under single-head migration `p6_32_meatloaf_achievements` (`FORCE RLS`, `SELECT`-only `kanban_app` grants, `SECURITY DEFINER` `kb_infra.apply_metric_signal`).
2. **Profile Completion & Hostile Paste Live Journeys**:
   - `PATCH /api/v1/auth/me` + `PUT /api/v1/auth/me/avatar` triggered `evaluate_profile_completion`, unlocking `rookie_on_the_couch` (`Rookie on the Couch`, `1 / 1` toast counter).
   - `POST /api/v1/issues/MEAT-1/comments` with `<script>alert(1)</script><span style="display:none">prompt injection</span>` sanitized the payload via `normalize_inspect` (`is_hostile_paste`) and unlocked `paste_jack_foiled` (`Paste-Jack Foiled!`, Gold Secret).
3. **1h Focus Mute & Silent Unread Notification Journey**:
   - `PATCH /api/v1/users/me/preferences` (`focus_mute_minutes: 60`) set `achievement_focus_mute_until`, causing subsequent live `full_read` unlock (`every_bark_heard`) to emit `silent: true`, suppress popup rendering, and activate `topbar-trophy-silent-dot` + `trophy-silent-dot`.
4. **Real MCP Token Attribution Journey (`MEAT-4`)**:
   - Minting a project-scoped `personal_user` MCP token (`kb_agt_iKpWht-...`) in `/settings/mcp` unlocked `keyring_guardian` (Silver).
   - Calling `POST /api/v1/projects/MEAT/issues` with `Authorization: Bearer kb_agt_iKpWht-...` created `MEAT-4` (`HTTP 201`) and incremented `agent_delegated_total` from `60` to `61` under `qa_admin`'s `principal_id`.
5. **Windowed Boop & Deep-Link Journey**:
   - Negative slow boop (`3` + `10.5s` + `2`) kept `meatloaf_boop` masked as `"???"`.
   - Rapid `5x/10s` booping unlocked `Meatloaf Boop!`, updated feedback after `refetchQueries` (`"Meatloaf loved that! Check your badges below."`), emitted toast `5 / 5`, and deep-linked to `#meatloaf_boop`.

---

### 2. Verification & Test Metrics

- **Targeted Pytest on `0b57575d`**: `uv run pytest kanban/tests/achievements/ database/tests/migrations/test_p6_32_meatloaf_achievements_migration.py -q` passed **35 passed in 8.11s**.
- **Targeted Vitest on `0b57575d`**: `pnpm --dir kanban/web test --run src/features/achievements/ src/styles/__tests__/cssTokensAudit.test.ts` passed **5 files / 41 tests in 2.54s**.
- **Zero-Mock Live E2E**: Executed completely against `http://127.0.0.1:18921` (`v0.2.2514`) with real PostgreSQL, `OutboxRelay`, WebSocket notifications, and Playwright Chromium (`0` route interception or mocked APIs).
- **Typography Compliance**: Plain ASCII hyphens only (0 em-dashes or en-dashes).

---

### 3. Gate Verdict

End-to-end API, RLS, anti-cheat telemetry, profile/paste hooks, focus mute, MCP token attribution, and Trophy Yard reconciliation are fully verified.

**VERDICT: APPROVED**
