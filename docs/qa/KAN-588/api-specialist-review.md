# API Specialist Gate Review: KAN-588

- **Ticket**: `KAN-588` (PostgreSQL Counter Engine, FORCE RLS, Token Attribution, Telemetry Beacons, and Real-Time Achievement Notifications)
- **Reviewer**: `@spec-qa` (Dual API + UI Specialist Gate)
- **Merged Commit SHA**: `0b57575dee3901cecfb6f5e36be46767a78394e5` (Round-2 remediation merged onto `main`)
- **QA Stack Verified**: Live isolated local PostgreSQL + ASGI server at `http://127.0.0.1:18921` (`v0.2.2514`)
- **Scope**: `database/migrations/versions/p6_32_meatloaf_achievements.py`, `database/migrations/sql/p6_32_meatloaf_achievements.{up,down}.sql`, `database/models/{achievements,__init__,principals}.py`, `kanban/achievements/{__init__,schemas,rules,evaluator}.py`, `kanban/api/v1/{telemetry_metrics,user_settings}.py`, `kanban/services/{issues,comments,docs}.py`, `kanban/api/deps.py`, `kanban/auth/sessions/resolver.py`, `kanban/realtime/rls_filter.py`, `agent/sparkle/router.py`

---

### 1. Architectural & Security Evaluation

#### A. PostgreSQL Schema, FORCE RLS & Privilege Separation
- Migration `p6_32_meatloaf_achievements` creates `achievement_definitions`, `user_metric_counters`, `user_achievements`, `kb_infra.metric_dedup_ledger`, and extends `user_preferences` with `achievement_toast_mode`, `pinned_achievement_ids`, and `achievement_focus_mute_until`.
- `ENABLE ROW LEVEL SECURITY` and `FORCE ROW LEVEL SECURITY` are enforced on `user_metric_counters` and `user_achievements`, isolating reads strictly to `workspace_id = app_current_workspace_id()` and `principal_id = app_current_principal_id()`, with explicit SQL `UPDATE`/`DELETE` denial for `kanban_app` and cross-principal `SELECT` isolation verified in `test_p6_32_meatloaf_achievements_migration.py`.
- All counter increments, streak updates, dedup ledger checks, and badge unlocks execute atomically inside `SECURITY DEFINER` function `kb_infra.apply_metric_signal(...)` and `kb_infra.mint_metric_nonce` / `kb_infra.consume_metric_nonce`.

#### B. Mixed-Channel Streak Reset, Bulk-Import Exclusion & AchievementEvaluatorWorker
- `kb_infra.apply_metric_signal` and `evaluator.py` reset `current_streak = 0` across **both** `'human'` and `'agent_delegated'` rows for `(workspace_id, principal_id, metric_key)` whenever `GATE_REJECTED` or `GATE_ABORTED_STALE` triggers `streak_mode="reset"`.
- Bulk-import events (`ISSUE_BULK_IMPORTED`, `PLANE_IMPORT_COMPLETED`, and `bulk_import` / `csv_import` / `plane_import` markers) are explicitly excluded from `create.object.human` and `onboarding.first_board_action` in `kanban/achievements/rules.py`.
- `AchievementEvaluatorWorker` (`kanban/achievements/evaluator.py`) provides an `after_commit` non-blocking signal hook plus durable `activity_records` watermark sweep and lifespan start/stop, preserving low-latency board mutations.

#### C. Profile Completion, Hostile Paste & Anti-Cheat Telemetry Validation
- **Profile Completion (`rookie_on_the_couch`)**: `evaluate_profile_completion` is wired into both `PATCH /api/v1/auth/me` and `PUT /api/v1/auth/me/avatar` (`kanban/api/v1/user_settings.py`). Live zero-mock QA verified uploading an avatar and saving profile settings unlocked `Rookie on the Couch` immediately.
- **Hostile Paste (`paste_jack_foiled`)**: `is_hostile_paste` is wired into markdown normalization (`normalize_inspect`) across `issues`, `comments`, `docs`, `pages`, and `stickies`. Live QA verified posting `<script>alert(1)</script><span style="display:none">prompt injection</span>` on `MEAT-1` sanitized the stored markdown and unlocked `Paste-Jack Foiled!`.
- **Telemetry Anti-Cheat (`kanban/api/v1/telemetry_metrics.py`)**:
  - `object_kind == "wiki"` validates slugs against `VALID_WIKI_CHAPTER_SLUGS` (34 exact registry slugs from `wikiManifest.ts`).
  - `full_read` enforces `dwell_ms >= MIN_FULL_READ_DWELL_MS` (`2000` ms) and `Capability.VIEW`.
  - `shortcut_used` validates against `VALID_SHORTCUT_KEYS` allowlist (`25` allowlisted shortcuts unlocked `Speed-Paw Shortcuts` live via `HTTP [202, 202]`).
  - `mascot_boop` enforces `evaluate_boop_sliding_window` (`>= 5` in `10s` or `>= 20` in `60s`), verified live via negative slow-boop and positive 5x/10s boop journeys.

#### D. Principal & Token Channel Attribution & Focus Mute
- `PrincipalContext` (`kanban/api/deps.py`) and `SessionCookieResolver` (`kanban/auth/sessions/resolver.py`) bind `actor_channel` (`human` vs `agent_delegated`). Live QA verified minting a project-scoped `personal_user` MCP key (`kb_agt_iKpWht-...`) and creating `MEAT-4` (`HTTP 201`) incremented `agent_delegated_total` from `60` to `61` under `qa_admin`.
- `achievement_focus_mute_until` (`focus_mute_minutes` on `PATCH /api/v1/users/me/preferences`) forces `silent: true` on `notification.achievement_unlocked` outbox payloads while active, verified live via `1h Focus Mute` + silent unlock.

---

### 2. Verification & Test Metrics

- **Targeted Pytest on `0b57575d`**: `uv run pytest kanban/tests/achievements/ database/tests/migrations/test_p6_32_meatloaf_achievements_migration.py -q` passed **35 passed in 8.11s** (0 failures, 0 skipped).
- **Live Server E2E Verification (`http://127.0.0.1:18921`)**: Verified `PATCH /auth/me`, `PUT /auth/me/avatar`, hostile comment sanitization (`paste_jack_foiled`), MCP Bearer `MEAT-4` (`60 -> 61`), `focus_mute_minutes` silent delivery, `shortcut_used` allowlist (`202`), and `mascot_boop` sliding window.
- **Typography Compliance**: Plain ASCII hyphens only (0 em-dashes or en-dashes).

---

### 3. Gate Verdict

All Round-2 database, RLS, anti-cheat telemetry, worker, profile/paste hooks, and token attribution requirements are verified and solid.

**VERDICT: APPROVED**
