## Turn-1 Primary Source Files

Inspect these primary non-`docs/qa/` files directly via `repo_read_file` on Turn 1:

| File | Exact HEAD Line Range | Role |
| :--- | :--- | :--- |
| `database/seeds/achievement_catalog.py` | `L200-L914` | Updated 10k thresholds for 3 high-volume series, ~10% dog-nod catalog titles (6/76), `reconcile_progressive_unlocks()`, and startup `seed_achievement_definitions()` integration |
| `kanban/achievements/rules.py` | `L161-L178` | Lockstep `(1, 50, 500, 2500, 10000)` thresholds for `agent.delegated.create`, `agent.delegated.transition_and_audit`, and `workflow.triggered.any` |
| `kanban/api/v1/achievements.py` | `L42-L50`, `L255-L274` | Server-side masking of locked future tier titles/descriptions (`MASKED_MYSTERY_TITLE`, `MASKED_LOCKED_TIER_DESCRIPTION`) and `MASKED_MYSTERY_DESCRIPTION` |
| `kanban/web/src/features/achievements/TrophyCard.tsx` | `L4-L355` | Removed `selectedIndex`, `.kb-tier-pips`, `Tier N` / `T1..T5` spoilers; bound `SeriesTrophyCard` directly to highest unlocked tier with rarity nameplate caption and clean hover tooltip |
| `kanban/web/src/features/achievements/TrophyYard.css` | `L51`, `L756-L925` | Removed `.kb-tier-pips`, `.kb-tier-pip`, `.kb-tier-pip--unlocked`, `.kb-tier-pip--selected` rules and mobile/reduced-motion selectors |
| `kanban/web/src/features/achievements/TrophyYardPanel.tsx` | `L254-L615` | Updated headers/copy (`Achievement Summary`, `Achievement Score`, `Progressive Series`, `Loading Trophy Yard...`, `No badges unlocked yet`, clean hero subcopy) |
| `kanban/web/src/features/achievements/AchievementToastHost.tsx` | `L228-L235` | Updated coalesced toast title to `Badges Unlocked! View in Trophy Yard` |
| `kanban/tests/achievements/test_achievement_catalog_assets.py` | `L125-L300` | Enforced `(1, 50, 500, 2500, 10000)` parity, 0 forbidden kennel terms, 6/76 (~10%) dog-nod count assertion, and `reconcile_progressive_unlocks` unit checks |
| `kanban/tests/achievements/test_achievements_api.py` | `L88-L115`, `L605-L660`, `L1065-L1200` | Verified locked tier masking and end-to-end PostgreSQL 10k reconciliation (`426 / 100` -> `T2 (50)`, `next_threshold=500`, pin stripping, backfill, streak preservation) |
| `kanban/web/src/features/achievements/__tests__/TrophyYardPanel.test.tsx` | `L40-L405`, `L670-L760` | Verified `Achievement Summary`, `Achievement Score`, zero `.kb-tier-pips`, highest-tier binding, spoiler-free tooltip, and 10k scale |
| `kanban/web/src/features/achievements/__tests__/AchievementToastHost.test.tsx` | `L260-L276` | Verified updated coalesced toast message `2 Badges Unlocked! View in Trophy Yard` |

---

# Reality-Checker Forensic Orientation: KAN-831 (`KB-TROPHY-YARD-10K-NO-PIPS-NAMING`)

## Summary of Implementation

1. **Bump 3 High-Volume Agent & Workflow Series to `10,000` + Startup Reconciliation:**
   - `database/seeds/achievement_catalog.py` (`L278-L339`) and `kanban/achievements/rules.py` (`L161-L178`) set `puppy_wrangler_commander` (`agent.delegated.create`), `superdog_gate_dispatch` (`agent.delegated.transition_and_audit`), and `agility_champion_flow` (`workflow.triggered.any`) to `(1, 50, 500, 2500, 10000)`.
   - `reconcile_progressive_unlocks(session)` (`database/seeds/achievement_catalog.py:L712-L875`) runs inside `seed_achievement_definitions()` (`L878-L895`) on startup: deletes premature `public.user_achievements` rows for progressive non-streak series where counter `< threshold_value`, backfills earned lower tiers (`>= threshold_value`), and strips revoked IDs from `public.user_preferences.pinned_achievement_ids`.

2. **Remove Green `T1..T5` Buttons & Tier Spoilers:**
   - Deleted `selectedIndex` state and `.kb-tier-pips` / `tier-pip-*` buttons completely from `TrophyCard.tsx` and `TrophyYard.css`.
   - Bound `SeriesTrophyCard` directly to `highestUnlockedTierObj` (falling back to `series.tiers[0]`), rendered `caption={RARITY_LABELS[activeTier.rarity]}` on `CardArtwork`, removed `Tier N` / `T1..T5` prefixes from hover tooltips (`currentEarnedText` + earned-title-only `previousEarnedText`), and masked locked tiers in `GET /api/v1/users/me/achievements` (`kanban/api/v1/achievements.py:L255-L274`).

3. **Tone Dog References Down to ~10% (`6 / 76` = `7.9%`):**
   - Preserved 100% of DB `slug`s, `series_slug`s, and `/assets/meatloaf/*.webp` paths.
   - Replaced UI chrome (`Achievement Summary`, `Achievement Score`, `Loading Trophy Yard...`, `No badges unlocked yet`, `Badges Unlocked!`, `Progressive Series`, `"Unlock progressive achievement badges and rare milestones across human and agent workflows."`).
   - Replaced all hardcore kennel/breed/show titles (`AKC`, `Bully`, `Paws`, `Leash`, `Bone`, `Groomer`, `Doggo`, `Dash-Hound`, `Retriever`, `Bloodhound`, etc.) and kept `6` light mascot nods (`Context Hound`, `Good Boy Dispatch`, `Tail Wag`, `Rookie on the Couch`, `Midnight Zoomies`, `Meatloaf Boop!`).

## Definition of Done Traceability

| DoD Requirement | Code / Test Mapping | Proof Artifact |
| :--- | :--- | :--- |
| 3 agent/workflow series at `(1, 50, 500, 2500, 10000)` in catalog + rules + startup unlock/pin reconciliation | `database/seeds/achievement_catalog.py`, `kanban/achievements/rules.py`, `test_achievement_catalog_assets.py`, `test_achievements_api.py` (`test_seed_reconciles_10k_thresholds_and_pins`) | `unit-test-results.txt`, `git-diff.patch` |
| Zero green `T1..T5` buttons (`.kb-tier-pips`) or locked-tier title/threshold spoilers | `TrophyCard.tsx`, `TrophyYard.css`, `kanban/api/v1/achievements.py`, `TrophyYardPanel.test.tsx` | `unit-test-results.txt`, `ui-specialist-review.md`, `screenshots/` |
| Zero hardcore kennel terms + `~10%` (`6..8` of `76`) dog-nod badge ratio + `Achievement Summary` / `Achievement Score` labels | `database/seeds/achievement_catalog.py`, `TrophyYardPanel.tsx`, `AchievementToastHost.tsx`, `test_catalog_dog_theme_ratio_and_forbidden_terms` | `unit-test-results.txt`, `ui-specialist-review.md`, `screenshots/` |
| `>=95%` coverage (`-W error`), clean `tsc`/`vite build`, `ruff`, `mypy`, `lint-imports`, `check_no_dashes` | Pytest `38 passed` (`99%` total cov), `verify_meatloaf_assets` exit `0`, Vitest `35 passed` (`99.21%` stmts / `95.31%` branch / `99.59%` lines), static gates exit `0` | `unit-test-results.txt`, `build-check.txt` |

## Specialist Gate Sign-Off

- `docs/qa/KAN-831/ui-specialist-review.md`: `Status: APPROVED` (6 zero-mock Playwright screenshots across `1440x900` and `390x844` Light & Dark).
- `docs/qa/KAN-831/api-specialist-review.md`: `Status: APPROVED`.
