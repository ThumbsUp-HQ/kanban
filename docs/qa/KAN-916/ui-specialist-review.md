Status: APPROVED

# UI / API-Schema Consumer Specialist Review (Round 2): KAN-916 (`[KB-PERF-STICKIES-01]`)

- **Ticket:** `KAN-916` (`[KB-PERF-STICKIES-01]` Batch stickies listing hydration & cap project limit <= 500)
- **Reviewer:** `ux-architect` (Native Read-Only Specialist Subagent)
- **Worktree Audited:** `/home/adamoutler/.gemini/antigravity-cli/worktrees/8767cbda-b2ab-45a7-9298-b4ebce8f3242/swarm-b-kan916-e373514e`
- **Commit Audited:** `852a70ae6a61af91e52a50747a96f456f28c3f67` (tested code `HEAD=210acf05b3affe77b3301f380f72e17a21e7adc0`)
- **Screenshots:** `N/A - API/Perf & Generated Schema Ticket` (zero `.tsx`/`.css`/layout files modified)

---

## 1. OpenAPI & Generated TypeScript Client Parity

- **`kanban/web/openapi.json:51570-51620`:**
  - `GET /api/v1/projects/{project_ref}/stickies` (`list_project_stickies_api_v1_projects__project_ref__stickies_get`) declares optional query parameter `limit` with `in: "query"`, `required: false`, `type: "integer"`, `default: 200`, `minimum: 1`, `maximum: 500`.
  - Matches `kanban/api/v1/stickies.py:41` (`limit: Annotated[int, Query(ge=1, le=500)] = 200`) and preserves `response_model=list[StickyResponse]` (`type: "array"`, items `$ref: "#/components/schemas/StickyResponse"`).
- **`kanban/web/src/api/schema.gen.ts:33568-33589`:**
  - Declares optional `limit?: number;` alongside `include_promoted?: boolean;` on `list_project_stickies_api_v1_projects__project_ref__stickies_get`, returning `components["schemas"]["StickyResponse"][]`.
- **Automated Drift Check (`docs/qa/KAN-916/build-check.txt:36-43`):**
  - `pnpm --dir kanban/web check:api` (`node scripts/gen-api.mjs && git diff --exit-code src/api/schema.gen.ts openapi.json`) ran cleanly with `EXIT=0` (alongside `ruff check`, `ruff format --check`, `mypy`, `lint-imports`, `scripts.check_no_dashes --all`, and `secret_scan_gate.py --full-history`, all `EXIT=0`).
- **Frontend Consumer Compatibility (`kanban/web/src/features/stickies/stickiesApi.ts:132-151`):**
  - `fetchProjectStickies` omits `limit` (using default `200`) and accepts either a direct `StickyItem[]` array or `{ items: StickyItem[] }`, preserving full backward compatibility without UI edits.

---

## 2. Zero UI / CSS / TSX Changes & `restricted=True` Contract Alignment

- **Scope Audit (`docs/qa/KAN-916/changed-files-manifest.txt:1-11`, `docs/qa/KAN-916/git-diff.patch:1-1161`):**
  - Exactly 5 repository files modified: `kanban/api/v1/stickies.py`, `kanban/services/stickies.py`, `kanban/tests/api/test_stickies.py`, `kanban/web/openapi.json`, and `kanban/web/src/api/schema.gen.ts` (plus 6 `docs/qa/KAN-916/*` proof files).
  - Zero `.tsx`, `.css`, `.html`, or handcrafted frontend UI files were modified; `screenshots/` is `N/A`.
- **Restricted Promoted Doc Summary Alignment (`kanban/web/src/features/stickies/PromotedStickyStub.tsx:33-42`):**
  - `_batch_resolve_promoted_doc_summaries` emits `PromotedDocSummary(restricted=True)` with `id=None`, `canonical_key=None`, `title=None`, `root_page_id=None`, and `root_page_canonical_key=None` when a target `Doc` is hidden by RLS/ACL or OBO agent denial (verified by the split-brain OBO promoted-`Doc` regression test referenced in `docs/qa/KAN-916/message-to-reality-checker.md:27`).
  - Matches existing `PromotedStickyStub.tsx` rendering contract identically to single-item `GET /api/v1/stickies/{id}`.

---

## Non-Blocking Notes

1. **Silent `200`-sticky default cap:** Because `fetchProjectStickies` omits `limit` and `GET /api/v1/projects/{project_ref}/stickies` returns a plain array without `next_cursor` or `X-Total-Count`, projects exceeding `200` stickies silently render the first `200` ordered by `sort_rank COLLATE "C" ASC, id ASC` (and SQL `LIMIT` runs before Python-side `Capability.VIEW` filtering). Track pagination/truncation UI in a follow-up ticket if projects are expected to exceed `200` stickies.
2. **Pre-existing `PromotedStickyStub.tsx:33-42` UX:** When `promoted_to_doc.restricted === true`, the stub falls back to title `"Promoted Specification"` and `sticky.promoted_to_doc_id` rather than rendering a dedicated restricted-access label (pre-existing, unchanged by `KAN-916`).
3. **Pre-existing `fetchWorkspaceStickies` (`stickiesApi.ts:154-169`):** Discards `next_cursor` from `StickyList` (pre-existing, unchanged by `KAN-916`).
4. **Manifest refresh:** Refresh `docs/qa/KAN-916/changed-files-manifest.txt` after writing this file to `docs/qa/KAN-916/ui-specialist-review.md`.

*(Plain ASCII hyphens only; zero Unicode em-dashes or en-dashes.)*

Verdict: APPROVED

---

## Round 3 Live Visual Inspection Addendum (`docs/qa/KAN-916/screenshots/`)

- **Inspected PNGs (high resolution, real FastAPI + PG16 FORCE RLS + built SPA, zero mocks):**
  - `desktop-1440x900.png`
  - `tablet-768x1024.png`
  - `mobile-390x844.png`
- **Confirmation Across All 3 Viewports:**
  - **Desktop (`1440x900`):** Clean 3-column grid rendering 5 active stickies (`Amber`, `Mint`, `Sky`, `Lavender`, `Coral`) plus 1 promoted stub (`Promoted to Doc`: `Stickies Hydration Spec`) with legible pastel contrast, color-independent text badges, access shields, and aligned topbar/sidebar chrome.
  - **Tablet (`768x1024`):** Clean 2-column responsive grid with collapsed sidebar drawer toggle, crisp card spacing, readable Markdown body content, and intact swatches/actions.
  - **Mobile (`390x844`):** Clean 1-column stack with zero horizontal overflow across visible cards, legible typography, and usable swatch/action headers.
- **Pre-Existing Non-Blocking Visual Polish Observations (Unchanged by `KAN-916`, Zero CSS/TSX Edits):**
  1. **Tablet `Lavender` card header crowding (`tablet-768x1024.png`):** The longer `Lavender` badge text pushes the `...` overflow trigger close to the right card padding edge on 2-column tablet width (`300px+` card). Recommend allowing subtle flex shrink/wrap or tighter swatch gap at tablet widths in a follow-up UI polish ticket.
  2. **Mobile `+ New Sticky` button wrapping (`mobile-390x844.png`):** Button text wraps onto two lines (`New` / `Sticky`) beside the 2-line `Project Overview Stickies` heading (`white-space: nowrap` + `flex-shrink: 0` recommended).
  3. **Embedded editor toolbar wrapping (all 3 viewports):** One trailing toolbar icon wraps onto a second row on desktop/mobile (two icons on tablet); minor toolbar spacing polish.
  4. **Topbar `Overview` spacing (tablet & mobile):** `Overview` breadcrumb sits tightly adjacent to the blue `+` quick-create circular button.

*(Zero UI/CSS/TSX regressions introduced by `KAN-916`. Plain ASCII hyphens only; zero Unicode em-dashes or en-dashes.)*

Status: APPROVED
