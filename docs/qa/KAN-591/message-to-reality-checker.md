# Message to Reality-Checker: KAN-591

- **Ticket:** `KAN-591` ([Meatloaf-04] Canonical Meatloaf Mascot Artwork Pack & Dynamic Rarity Border Compositor)
- **Authoritative Merged Commit SHA:** `0b57575dee3901cecfb6f5e36be46767a78394e5`

## Requirement-to-Proof Mapping (Round 2)
1. **28 Curated 512x512 1:1 WebP Assets & 76-Entry Authoritative Catalog:**
   - `kanban/web/public/assets/meatloaf/01-first-kanban-thrill.webp`..`28-meatloaf-nose-boop.webp`, `database/seeds/achievement_catalog.py` (`ACHIEVEMENT_CATALOG` with 76 entries + `seed_achievement_definitions` always upserting catalog rows on startup + `seed_achievement_definitions_from_url`, wired into `kanban/app.py`, `kanban/cli/db.py`, and `deploy/standalone/entrypoint.py`), and `scripts/verify_meatloaf_assets.py`.
   - Round-2 fixes: enforced `MIN_WEBP_DIMENSION = 512` (512x512 exact minimum 1:1 aspect ratio) in `scripts/verify_meatloaf_assets.py` and fixed singular Tier-1 display titles/descriptions (e.g., `"1 day"`, `"1 comment"`, `"1 doc"`, `"1 checklist item"`, `"1 view"`) in `database/seeds/achievement_catalog.py`.
   - Verified in `docs/qa/KAN-591/build-check.txt`: `uv run python -m scripts.verify_meatloaf_assets` passed (`76 achievement definitions and 28 1:1 WebP assets <= 122880 bytes`).
   - Verified in `docs/qa/KAN-591/unit-test-results.txt`: `achievement_catalog.py` 100%, `verify_meatloaf_assets.py` 99%.
2. **Chamfered Tech-Bracket Frame (`MeatloafCardFrame`):**
   - `MeatloafCardFrame.tsx` + `MeatloafCardFrame.css` implement the 45-degree chamfered window, 4 corner rail brackets, outer reticle ticks, bottom stadium-pill uppercase nameplate, 5 CSS rarity border modifiers (`common` `#E09F3E`, `silver` `#B8C4CC`, `gold` `#F2B705`, `epic` `#2EAE6D`, `legendary` `#8A4FFF`), hover `hoverDetails` tooltip (`meatloaf-hover-tooltip` + `title`), secret silhouette overlay, reduced-motion fallback, zero undeclared CSS custom properties (`cssTokensAudit.test.ts` 8/8), and zero inline `style` attributes.
   - Verified verbatim in `docs/qa/KAN-591/unit-test-results.txt`: `MeatloafCardFrame.tsx` 100% statements, branches, functions, and lines.
3. **Self-Contained Live Visual Proof & Specialist Audits:**
   - All 28 cards + 5 rarity levels + tablet/mobile screenshots captured directly inside `docs/qa/KAN-591/screenshots/` (16 screenshots, zero cross-references to other ticket directories).
   - `docs/qa/KAN-591/api-specialist-review.md`, `docs/qa/KAN-591/ui-specialist-review.md`, and `docs/qa/KAN-591/contract-sample.json`.
