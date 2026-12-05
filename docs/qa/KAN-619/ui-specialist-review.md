# UI Specialist Review - KAN-619 (`[KB-SANE-HARDWARE-CTX]`)

- **Ticket**: `KAN-619`
- **Branch**: `feat/KAN-619`
- **Commit Audited**: `dff31173bf2ecca976e78551ef3441049fe86720`
- **Gate Scope**: API + UI Dual Specialist Gate (`AGENTS.md` Rules #1 & #2 - Visual design system, responsive ergonomics, WCAG AA accessibility, CSP compliance, and state alignment across `AiStudioPage` and `AiProviderEditorDrawer`)

## 1. Visual & Viewport Screenshot Audit (`docs/qa/KAN-619/screenshots/`)

All 6 Playwright screenshot artifacts were visually inspected across Desktop (`1440x900`, light and dark), Tablet (`768x1024`), and Mobile (`390x844`):

1. `01-ai-studio-cards-desktop-light.png` (`1440x900`, Light):
   - Provider Card #1 (`Open WebUI Local Ollama`) cleanly displays the blue `Context: Auto` pill (`kb-context-badge--auto`) inline with `Failover Priority: #1 (Priority 10)` and `Tier: local_only`.
   - Provider Card #2 (`Local Ollama 16GB Baseline`) cleanly displays the amber `Context Cap: 32k` pill (`kb-context-badge--cap`) inline with `Failover Priority: #2 (Priority 20)` and `Tier: local_only`.
   - Generous card whitespace (`20px` internal padding, `8px` row gaps), crisp badge borders, and zero horizontal wrapping collisions.
2. `02-ai-drawer-auto-probe-desktop-light.png` (`1440x900`, Light):
   - Inside `Advanced Settings`, `Context Window Policy` renders a balanced 2-column segmented `role="radiogroup"` (`Auto (Hardware-Aware Sane Default)` active with crisp blue accent border and subtle fill; `Cap Smaller (Low-VRAM / Token Saver)` unselected).
   - In `Auto` mode, the explicit token input and preset chips stay collapsed out of sight, showing only the calm explanatory helper text (`Auto uses the active server slot or model context limit...`).
3. `02a-ai-drawer-probe-callout-desktop-light.png` (`1440x900`, Light):
   - Below the `Model Allowlist` header and `Probe Models` button, the live server capability status pill (`Backend: openwebui_ollama | Server max context: 64k (65,536 tokens)`) renders cleanly with `role="status"` and balanced pill padding.
   - Immediately beneath it, `<Callout variant="tip" compact>` (`Excluded Models (3 ineligible for agent tasks)`) renders with `role="note"` (never `role="alert"`), left accent bar, lightbulb icon, and clear bulleted reason codes (`EMBEDDING_MODEL`, `CONTEXT_BELOW_MIN_16K`, `NO_TOOL_SUPPORT`) without red-alert alarm fatigue.
4. `03-ai-drawer-cap-smaller-desktop-dark.png` (`1440x900`, Dark):
   - Verifies dark-theme surface elevation (`--bg-surface`, `--bg-surface-raised`, `--bg-accent-subtle`) and WCAG AA foreground contrast.
   - `Cap Smaller (Low-VRAM / Token Saver)` is active (`aria-checked="true"`), expanding `.kb-ctx-cap-panel` with the 4 hardware preset chips: `16k - 12 GB RTX 3060 Min`, `32k - 16-24 GB Baseline` (selected), `64k - 32-48 GB RAM`, and `128k - 64-128 GB Unified RAM` (visually dimmed at `opacity: 0.45` and disabled because `131,072 > 65,536` probed server max).
   - `#provider-num-ctx-input` displays `32768` with helper text `Total context cap (2,048 to 2,097,152 tokens; must exceed Max Tokens). Probed server ceiling: 65,536 tokens.`
5. `04-ai-drawer-cap-smaller-tablet.png` (`768x1024`, Light):
   - At `768px`, `.kb-ctx-mode-group` stacks cleanly into a single full-width column (`grid-template-columns: 1fr`), preventing cramped button text wrapping. Hardware preset chips wrap naturally across two rows with `128k` disabled above the 64k server ceiling, and zero horizontal clipping occurs.
6. `05-ai-drawer-cap-smaller-mobile.png` (`390x844`, Light):
   - At `390px` mobile width, `Temperature`, `Top-P`, `Max Tokens`, `Context Window Policy` radio buttons, and all 4 hardware preset chips stack cleanly within the modal card with comfortable breathing room, `>= 44px` vertical tap heights, and zero horizontal scrollbar or text truncation.

## 2. Source Code, Accessibility & CSP Findings

### 2.1 Multi-Task Input Floor Alignment (`#provider-num-ctx-input` `min="2048"` + `16k` Preset)
- In `AiProviderEditorDrawer.tsx` and `aiAdminApi.ts`, `#provider-num-ctx-input` preserves `min="2048"` (`2,048 to 2,097,152 tokens`), matching backend `MIN_CONTEXT_TOKENS_LOWER = 2048` in `kanban/ai_config/model_capabilities.py` so a single provider configuration can also serve `sparkle_fim` (`4,096` min) and `structured_synthesis` (`8,192` min) while keeping `16k - 12 GB RTX 3060 Min` as the first hardware preset chip and enforcing `16,384` specifically for `agent_gate` tasks via `evaluate_task_eligibility`.

### 2.2 Component Semantics & Accessibility (WCAG 2.2 AA)
- **Radiogroup Pattern (`AiProviderEditorDrawer.tsx:1240-1272`)**: Uses `role="radiogroup"` paired with `aria-labelledby="provider-ctx-policy-label"`, and two `<button type="button" role="radio" aria-checked={...}>` controls. `<FieldHelpHint>` is placed as a sibling inside `.kb-form-label-row`, never nested inside `<label>`.
- **Polite Live Status Pill (`AiProviderEditorDrawer.tsx:1009-1019`)**: `.kb-ctx-status-pill` uses `role="status"` with `aria-hidden="true"` on the visual pipe separator (`|`), announcing probed backend flavor and server max context without stealing focus.
- **Non-Alarmist Excluded Models Callout (`AiProviderEditorDrawer.tsx:1022-1037`, `Callout.tsx:143-148`)**: Renders `<aside role="note" class="kb-callout kb-callout--tip kb-callout--compact">`, avoiding `role="alert"` assertive announcements while clearly explaining why embedding, `<16k`, or non-tool models were filtered out.
- **Input Description Binding (`AiProviderEditorDrawer.tsx:1308-1331`)**: `<label htmlFor="provider-num-ctx-input">` and `aria-describedby="provider-num-ctx-hint"` properly associate both label and dynamic probed server ceiling hint.
- **Touch Target Ergonomics (`aiStudio.css:342, 1112, 1154, 1202-1211`)**: `.kb-form-input`, `.kb-ctx-mode-btn`, and `.kb-ctx-preset-btn` all enforce `min-height: 44px` across desktop, tablet, mobile, and `(pointer: coarse)`.
- **Strict CSP Compliance (`style-src 'self'`)**: Zero `style={{...}}` props or inline style attributes exist in `AiProviderEditorDrawer.tsx`, `AiStudioPage.tsx`, or `Callout.tsx`; all spacing, opacity, and theme states are driven strictly by CSS classes in `aiStudio.css` using semantic design tokens.

Verdict: APPROVED
