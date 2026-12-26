# UI, Accessibility, CSP & Docs Specialist Gate Review - KAN-896

- **Ticket:** `KAN-896` (`[KB-ONBOARD-4L-02] Upgrade AgentOnboardingPromptCard with 4-Level Cards, Comparison Table, Customize Level Panel & Built-In Docs`)
- **Requirement Traceability:** `KAN-853` (supersedes `KAN-885` Part 2/3)
- **Audited Commit SHA:** `f44e3ff5d685f1781276e614a99291bdda579cab` (Round-2 re-review following remediation of Round-1 findings from `4d57de54f5e5f524b766ca2e9dfb6b23fb771ab7`)
- **Specialist Role:** `ui-designer` (Native Read-Only Custom Subagent)
- **Audited Source, Test, Docs & QA Files:**
  - `kanban/web/src/features/settings/personalSettingsApi.ts` (`L269-315`)
  - `kanban/web/src/features/settings/agentOnboardingPrompt.ts` (`L1-367`)
  - `kanban/web/src/features/settings/AgentOnboardingPromptCard.tsx` (`L1-787`)
  - `kanban/web/src/features/settings/AgentOnboardingPromptCard.css` (`L1-773`)
  - `kanban/web/src/features/settings/__tests__/AgentOnboardingPromptCard.test.tsx` (`L1-956`)
  - `kanban/web/src/features/settings/__tests__/agentOnboardingPrompt.test.ts` (`L1-177`)
  - `kanban/web/src/features/docs-center/wikiManifest.ts` (`L1154-1160`)
  - `docs/qa/KAN-896/{wiki-diff.patch,unit-test-results.txt,build-check.txt,message-to-reality-checker.md}`
  - `docs/qa/KAN-896/screenshots/{desktop-1440x900-light-cards-table.png,desktop-1440x900-dark-customized.png,mobile-390x844-light.png,mobile-390x844-dark.png}`

---

## 1. Round-1 Remediation Verification (`f44e3ff5d685f1781276e614a99291bdda579cab`)

Both accessibility and dark-theme parity findings identified in Round 1 were remediated and re-verified across source CSS, Vitest unit assertions, and re-captured Playwright screenshots:

1. **Dark & System-Dark Mode Token Parity + Non-Text Meter Contrast (`AgentOnboardingPromptCard.css:658-708`):**
   - Both `[data-theme="dark"]` (`L658-681`) and `@media (prefers-color-scheme: dark) { :root:not([data-theme="light"]) ... }` (`L683-708`) now style `.kb-level-card--selected`, `.kb-comparison-col--active`, `.kb-comparison-col-btn--active`, `.kb-workflow-gate-link`, and `.kb-token-meter--1..4`.
   - Active `.kb-token-meter--1..4` bars now resolve to `var(--kb-color-primary-light, #60a5fa)` in both dark-mode selectors (`6.72:1` against `--bg-surface-raised: #1e232e` and `7.73:1` against `--bg-surface: #151820`), exceeding WCAG 2.2 AA 1.4.11 (`3.0:1` non-text contrast) and 1.4.3 (`4.5:1` text contrast for `.kb-comparison-col-btn--active` and `.kb-workflow-gate-link`).
   - Verified visually in `desktop-1440x900-dark-customized.png` and `mobile-390x844-dark.png`, and locked by CSS regression assertions in `AgentOnboardingPromptCard.test.tsx:938-954`.
2. **Mobile `>= 44x44px` Touch Target & Keyboard Focus Ring on Workflow Gate Link (`AgentOnboardingPromptCard.css:439-459`):**
   - `.kb-workflow-gate-link` defines `border-radius: 4px` with `:focus-visible { outline: 2px solid var(--focus-ring, #2563eb); outline-offset: 2px; }` (`L447-450`).
   - Under `@media (max-width: 767px), (pointer: coarse)` (`L452-459`), `.kb-workflow-gate-link` enforces `display: inline-flex; align-items: center; min-height: var(--tap-min, 44px); min-width: var(--tap-min, 44px);`.
   - Verified visually in `mobile-390x844-light.png` (`Configure workflow gates` link beneath `Closing QA Gates` renders with clear 44px touch spacing and zero overlap) and locked in `AgentOnboardingPromptCard.test.tsx:942-944`.

---

## 2. Component Architecture, Accessibility & CSP Audit

### 2.1 4-Level Radio Cards & Pure-CSS Token Meters (`AgentOnboardingPromptCard.tsx:373-431`, `AgentOnboardingPromptCard.css:79-260`)
- **ARIA & Keyboard Semantics:** Container renders `role="radiogroup"` (`aria-labelledby="onboarding-level-heading"`, `data-testid="onboarding-level-radiogroup"`). Each of the 4 tier cards (`level_1_manual`, `level_2_exec`, `level_3_plan_exec`, `level_4_factory`) renders `<button type="button" role="radio" aria-checked={isSelected} tabIndex={isSelected ? 0 : -1}>`, implementing roving `tabIndex` plus cyclic `ArrowRight` / `ArrowDown`, `ArrowLeft` / `ArrowUp`, `Home`, and `End` focus management (`handleLevelKeyDown`, `L290-314`).
- **CSP Compliance (`style-src 'self'`):** Zero inline `style={{...}}` attributes exist anywhere in `AgentOnboardingPromptCard.tsx` (enforced by static source inspection and `AgentOnboardingPromptCard.test.tsx:690-699`). The 4-bar token usage meter uses pure CSS classes `.kb-token-meter--1..4` with `:nth-child(-n + k)` selectors (`AgentOnboardingPromptCard.css:202-231`) and `aria-hidden="true"` so screen readers announce clean card text and chips (`Skills`, `Fan-Out`, `Gates`) without decorative bar noise.
- **Responsive Grid:** `.kb-level-cards-grid` scales cleanly from 1 column (`< 640px`) to 2 columns (`640px-1023px`) to 4 equal columns (`>= 1024px`, `repeat(4, minmax(0, 1fr))`) with `min-height: 44px` and `2px solid var(--focus-ring, #2563eb)` `:focus-visible` outlines.

### 2.2 Interactive 4-Level Comparison Table (`AgentOnboardingPromptCard.tsx:434-514`, `AgentOnboardingPromptCard.css:262-391`)
- Renders all 6 capability rows (`Token Usage`, `Human Intervention`, `Workflow Flexibility`, `Skills Included`, `Sub-Agent Fan-Out`, `Closing Gates`) across Levels 1-4 (`COMPARISON_ROWS`, `agentOnboardingPrompt.ts:144-199`).
- Column headers contain `<button type="button" className="kb-comparison-col-btn" min-height: 44px>` (`aria-pressed={isActive}`) so clicking any level column header selects that tier and resets individual overrides to its defaults.
- Below `640px`, `.kb-comparison-mobile-toggle` (`min-height: 44px`, `aria-expanded`, `aria-controls="level-comparison-container"`) collapses the table by default to keep mobile vertical density scannable; when expanded, `.kb-comparison-table-scroll` confines horizontal scroll internally (`max-width: 100%; overflow-x: auto`) with an opaque sticky first column (`.kb-comparison-sticky-col { position: sticky; left: 0; z-index: 1; background: var(--bg-surface, #ffffff); }`) preventing text bleed-through during horizontal panning.

### 2.3 Customize Level Panel, Legacy Hydration & Reconfigure Notice (`AgentOnboardingPromptCard.tsx:516-749`, `agentOnboardingPrompt.ts:204-366`)
- `<AdvancedSection title="Customize Level & Individual Switches">` (`defaultOpen={isCustomized}`) surfaces:
  - `Customized (N)` pill badge (`data-testid="customized-badge"`) in the Automation Level header plus `badge="Customized"` on the disclosure bar whenever `overrideCount > 0`.
  - `Reset to Level N defaults` button (`min-height: 44px`, disabled when `overrideCount === 0`).
  - Individual controls for `Install kanban-ticket Skill`, `Install kanban-agent-manager Skill`, `Planning Sub-Agents` (`Off` / `none`, `Lean` / `single`, `Full` / `multi` 3-way segmented control with `min-height: 44px` buttons), `Closing QA Gates` + `Configure workflow gates` link (`/projects/${encodeURIComponent(projectKey)}/settings?tab=workflows` or `/admin/workflows`), `Persistence Scope`, `Execution Topology`, `Model & Quota Strategy`, `QA & Verification Rigor`, and `Custom Instructions / Constraints`.
- **Deterministic URL & Legacy Hydration:** Default Level 4 emits clean `/llms.txt` (`buildCastQueryString` omits default parameters), non-default presets or individual overrides emit deterministic query strings (for example `/llms.txt?level=level_4_factory&planning_subagents=none`), and legacy saved preferences lacking `level` hydrate deterministically without false `Customized` state (`single_thread` -> `level_2_exec`, `teamwork` -> `level_3_plan_exec`, `swarm` -> `level_4_factory`).
- **Reusable Props for `KAN-897` (`SetupClaimPage.tsx` Step 4):** `AgentOnboardingPromptCardProps` exports `initialLevel`, `onConfigChange`, `hideSaveButton`, and `compact` (`.kb-agent-onboarding-card--compact`), verified by unit tests (`AgentOnboardingPromptCard.test.tsx:916-936`).
- **Reconfigure Callout:** `<Callout variant="tip" compact testId="onboarding-reconfigure-notice">` renders the exact `point me at the llms.txt at anytime to reconfigure` guidance alongside matching generated prompt copy (`RECONFIGURE_REMINDER`).

---

## 3. Visual Inspection of Multi-Viewport Playwright Screenshots

1. **`desktop-1440x900-light-cards-table.png` (Desktop Light):**
   - Clean 4-column card grid with `Level 4` (`Full Software Factory`) selected (`2px` `#1d4ed8` accent border/ring, white text on `#1d4ed8` `Level 4` pill at `6.70:1` contrast, 4/4 `#1d4ed8` token meter bars vs muted `#d1d5db` inactive bars on Levels 1-3).
   - 6-row `Compare Levels` table aligns cleanly below the cards with `Level 4` active column subtly highlighted, collapsed `Customize Level & Individual Switches` disclosure row, green tip `<Callout>` reconfigure notice, monospace generated `/llms.txt` prompt box, and `Copy Agent Onboarding Prompt` + `Save Preferences` action bar (`>= 44px` height).
2. **`desktop-1440x900-dark-customized.png` (Desktop Dark - Customized + Open `?` Popover):**
   - High-contrast dark surface hierarchy (`#151820` card surface, `#1e232e` raised controls). Active `#60a5fa` token meter bars across Levels 1-4 (`1/4`, `2/4`, `3/4`, `4/4`) and `#60a5fa` `Level 4` active comparison column header text are crisp and immediately legible (`>= 6.72:1` contrast).
   - `Customized (1)` amber pill badge (`--warn-bg` / `--warn-fg`) in the section header and `Customized` badge on the expanded `Customize Level & Individual Switches` disclosure header clearly reflect `Planning Sub-Agents = Off` (`planning_subagents=none`), matching the generated prompt URL `http://127.0.0.1:4177/llms.txt?level=level_4_factory&planning_subagents=none`.
   - Open `?` `FieldHelpPopover` (`Automation Levels and Token Budgets`) layers cleanly above the grid without clipping or z-index bleed and links `More info ->` to the in-app Docs Center.
3. **`mobile-390x844-light.png` (Mobile Light - Customized Expanded):**
   - Zero horizontal viewport overflow (`390px` width); header `Documentation ->` button wraps cleanly onto its own row under `< 480px`, 4 radio cards stack vertically in a single column, `Compare Levels (1-4)` renders as a `>= 44px` mobile disclosure button, and all checkboxes, segmented buttons (`Off` / `Lean` / `Full`), `Configure workflow gates` link (`>= 44px` tap target), `<select>` inputs, and footer buttons maintain comfortable spacing and `>= 44x44px` touch targets.
4. **`mobile-390x844-dark.png` (Mobile Dark - Comparison Table Expanded):**
   - Zero horizontal viewport overflow (`390px` width); `Hide Comparison` button (`>= 44px`) expands `.kb-comparison-table-scroll--open` inside the card boundary, with the sticky `Capability` left column (`#151820` opaque background + subtle right border) keeping row headers anchored cleanly alongside `Level 1` and `Level 2` columns, and `#60a5fa` token-meter bars clearly visible on all 4 stacked dark cards.

---

## 4. Built-In Docs Taxonomy, Test Coverage & Build Hygiene

- **Built-In Docs & Taxonomy Parity (`docs/qa/KAN-896/wiki-diff.patch`, `build-check.txt`):**
  - `Using-AI-Agents-and-Runners.md` and `kanban/web/src/features/docs-center/wikiManifest.ts` (`L1154-1160`) are synchronized with `#automation-levels-and-token-budgets` and `#customizing-skills-subagents-and-closing-gates`, matching `<FieldHelpPopover docHref="...">` links in `AgentOnboardingPromptCard.tsx` (`L381`, `L532`).
  - `uv run python -m scripts.check_docs_taxonomy` passed with `0 violations`, and `uv run python -m scripts.check_no_dashes --all` passed with zero Unicode em-dashes or en-dashes.
- **Unit Test Coverage & Build (`docs/qa/KAN-896/unit-test-results.txt`, `build-check.txt`):**
  - `36/36` Vitest tests passed (`8` in `agentOnboardingPrompt.test.ts` + `28` in `AgentOnboardingPromptCard.test.tsx`), achieving `99.52%` Statements, `95.47%` Branches, `98.03%` Functions, and `99.51%` Lines (exceeding the `>= 95%` mandate).
  - `tsc -b --noEmit`, `eslint . --max-warnings 0`, and `vite build` all completed with exit code `0` and zero warnings.

Verdict: APPROVED
