# Message to Reality-Checker: KAN-588

- **Ticket:** `KAN-588` ([Meatloaf-01] Event-Driven Metric Counter Engine, Principal/Token Attribution & Telemetry Beacons)
- **Authoritative Merged Commit SHA:** `0b57575dee3901cecfb6f5e36be46767a78394e5`
- **UI Screenshots Applicability:** `N/A - Non-UI Backend/Database/Engine Ticket`. Live end-to-end UI rendering, micro-toasts, and Profile Trophy Yard verification driven by this engine are captured in sibling packets `docs/qa/KAN-589/screenshots/`, `docs/qa/KAN-590/screenshots/`, and `docs/qa/KAN-258/screenshots/`.

## Requirement-to-Proof Mapping (Round 2)
1. **Database Schema & Kernel Security (`p6_32_meatloaf_achievements`):**
   - See `docs/qa/KAN-588/git-diff.patch` for `database/migrations/sql/p6_32_meatloaf_achievements.{up,down}.sql`, `database/migrations/versions/p6_32_meatloaf_achievements.py`, and `database/models/{achievements,__init__,principals}.py`.
   - `FORCE ROW LEVEL SECURITY` enabled on `achievement_definitions`, `user_metric_counters`, `user_achievements`, and `achievement_focus_mute_until` on `user_preferences`; `kanban_app` holds `SELECT` only (`REVOKE INSERT, UPDATE, DELETE`) and mutates exclusively via `SECURITY DEFINER` `kb_infra.apply_metric_signal(...)`.
   - Verified in `docs/qa/KAN-588/unit-test-results.txt`: migration lifecycle, static consistency, and catalog RLS gates (`7 passed in 1.23s`).
2. **Principal / Token Attribution (`agent_delegated`):**
   - `PrincipalContext` (`kanban/api/deps.py`) and `SessionCookieResolver._resolve_subject_token` (`kanban/auth/sessions/resolver.py`) propagate `credential_id`, `token_kind`, and `owner_kind`.
   - Round-2 fixes: wired `profile.completion` hook in `kanban/api/v1/user_settings.py` (when both `display_name` and avatar are set) + `focus_mute_minutes` (up to `1440` min -> `achievement_focus_mute_until`), exact 34-slug `VALID_WIKI_CHAPTER_SLUGS` + `MIN_FULL_READ_DWELL_MS = 2000` + `VALID_SHORTCUT_KEYS` validation in `kanban/api/v1/telemetry_metrics.py` & `kanban/achievements/rules.py`, `is_hostile_paste` via `normalize_inspect` in `kanban/content/normalize.py` wired into `issues.py`, `comments.py`, `docs.py`, and `stickies.py`, bulk-import exclusion, mixed-channel `quality.zero_defect_streak` reset including `GATE_ABORTED_STALE`, and `AchievementEvaluatorWorker` outbox consumer.
3. **Automated Tests & Coverage (`>=95%` on Every Touched File):**
   - Verified verbatim in `docs/qa/KAN-588/unit-test-results.txt` (`313 passed in 130.01s` + `7 passed in 1.23s`, `TOTAL 97%` across `2396` statements): `database/models/achievements.py` 100%, `database/models/principals.py` 100%, `database/seeds/achievement_catalog.py` 100%, `kanban/achievements/__init__.py` 100%, `kanban/achievements/evaluator.py` 95%, `kanban/achievements/rules.py` 100%, `kanban/achievements/schemas.py` 100%, `kanban/api/v1/achievements.py` 99%, `kanban/api/v1/telemetry_metrics.py` 98%, `kanban/api/v1/user_settings.py` 95%, `kanban/content/normalize.py` 95%, `kanban/realtime/rls_filter.py` 97%, `scripts/verify_meatloaf_assets.py` 99%.
4. **Live Wire Contract & Specialist Sign-Offs:**
   - Raw live captures (`http://127.0.0.1:18921`) in `docs/qa/KAN-588/contract-sample.json`.
   - Specialist audits in `docs/qa/KAN-588/api-specialist-review.md` and `docs/qa/KAN-588/ui-specialist-review.md`.
   - Static/build gates (`check-migrations --static-only`, `ruff`, `mypy`, `lint-imports`, `check_no_dashes --all`) in `docs/qa/KAN-588/build-check.txt`.
