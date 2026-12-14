## Turn-1 Primary Source Files

Inspect these primary non-`docs/qa/` files directly via `repo_read_file` on Turn 1:

| File | Exact HEAD Line Range | Role |
| :--- | :--- | :--- |
| `kanban/web/src/editor/clipboard/hiddenDomPruner.ts` | `L1-L490` | Primary Source |
| `kanban/web/src/editor/clipboard/autoConvertPaste.ts` | `L100-L502` | Primary Source |
| `kanban/web/src/editor/clipboard/ideWrapperBypass.ts` | `L1-L343` | Primary Source (R2) |
| `kanban/web/src/editor/clipboard/SanitizedPastePill.css` | `L1-L91` | Primary Source (R2) |
| `kanban/web/src/editor/MarkdownEditor.css` | `L1-L45` | Primary Source (R2) |
| `kanban/web/src/editor/sparkle/SparkleCompletionPlugin.ts` | `L35-L100, L520-L570` | Primary Source |
| `kanban/web/src/editor/MarkdownEditor.tsx` | `L510-L595` | Primary Source |
| `kanban/web/src/editor/clipboard/__tests__/SEC_WEBUI_004.test.tsx` | `L1-L775` | Test |
| `kanban/web/src/editor/clipboard/ideWrapperBypass.test.ts` | `L1-L266` | Test (R2) |
| `kanban/web/e2e/editor/sec-webui-004.spec.ts` | `L1-L172` | E2E Test (R2) |

---

# KAN-767 (SEC-WEBUI-004) Verification Packet Summary for Reality Checker

Branch: `fix/KAN-767-r2-sec` (cumulative Round-1 + Round-2 over Round-1 merge `10029f1799bbb0bb09579fb91def1120f4895a2f`)
Ticket: `KAN-767` (`SEC-WEBUI-004` - `[MEDIUM] Client paste-jacking pruner bypasses, two-step undo text/plain resurrection, and pre-save Sparkle AI prompt injection`, `CWE-116`)

## Requirement-to-Proof Matrix

1. **Bring `hiddenDomPruner.ts` to full parity with `kanban/content/hidden_dom.py`**
   - Implementation: [`kanban/web/src/editor/clipboard/hiddenDomPruner.ts`](../../../kanban/web/src/editor/clipboard/hiddenDomPruner.ts):
     - `decodeCssEscapes` (`L182-L198`) strips CSS comments (`/* ... */` including unclosed trailing `/*...`) and decodes CSS hex escapes (`\<1-6 hex><optional ws>`) and backslash escapes (`\<char>`) before matching properties/values (closing `\64 isplay:none` and `dis/*x*/play:none`).
     - `parseInlineStyleDeclarations` (`L204-L232`) strips `!important` and enforces `!important` precedence before numeric, length, color, zero-box, and off-screen checks.
     - `isLowAlphaColor` (`L234-L277`) prunes `color: transparent`, 4/8-digit `#RGBA` / `#RRGGBBAA`, comma `rgba()` / `hsla()`, and CSS Color 4 slash alpha colors with `alpha <= 0.05` (`OPACITY_THRESHOLD = 0.05`), even without an inherited background.
     - `NON_CONTENT_TAGS` (`L155-L171`) includes `SVG`, `MATH`, `FRAME`, `APPLET`, `LINK`, `HEAD`, `TITLE` (normalized via `el.tagName.toUpperCase()` for HTML5 SVG/MathML elements).
     - `pruneHiddenDom` (`L411-L490`) enforces `MAX_DOM_NODES = 50_000` and `MAX_DOM_DEPTH = 256` (truncating excess nodes/deep subtrees fail-closed without main-thread hang).
     - `stripInvisibleUnicode` (`L40-L42`) strips Unicode Tag block (`U+E0000..U+E007F`), BiDi overrides/isolates (`U+202A..U+202E`, `U+2066..U+2069`, `U+200E`, `U+200F`, `U+061C`), zero-width chars, disallowed C0/C1 controls, and lone UTF-16 surrogates.
   - Proof: `SEC_WEBUI_004.test.tsx` (`L211-L280`, `L633-L735`), `hiddenDomPruner.test.ts` (`13/13` passing).

2. **Eliminate Branch 2 `ideWrapperBypass.ts` paste-jacking bypass & 2-step undo (`Cmd+Z`) raw `text/plain` resurrection (Round-1 + Round-2)**
   - Implementation:
     - [`kanban/web/src/editor/clipboard/ideWrapperBypass.ts`](../../../kanban/web/src/editor/clipboard/ideWrapperBypass.ts): `detectIdeCodePaste` (`L175-L343`) now runs `pruneHiddenDom(rawHtml)` FIRST whenever `rawHtml.trim().length > 0` before evaluating `vscode-editor-data` or `hasCodeStyling`. When `pruned.prunedHiddenNodes > 0` or invisible/control chars were present, it never trusts raw `clipboardData.getData('text/plain')`, extracts visible code strictly from the pruned DOM via `extractVisibleCodeText` (`L113-L169`, preserving `<br>`, block line breaks, and `<pre>` indentation), fails closed when all visible content was pruned, and propagates `prunedHiddenNodes` (`L425` of `autoConvertPaste.ts`).
     - [`kanban/web/src/editor/clipboard/autoConvertPaste.ts`](../../../kanban/web/src/editor/clipboard/autoConvertPaste.ts): Branch 2 (`L416-L427`) forwards `ideResult.prunedHiddenNodes`. Branch 3 (`L429-L456`) derives the Transaction 1 plain-text undo target strictly from `extractVisiblePlainText(cleanFragment)` (`L225-L281`), skips empty-wrapper markdown conversion when `prunedHiddenNodes > 0` leaves zero visible text and zero embedded media, and fails closed when hidden-only HTML accompanies non-empty `text/plain`. Branch 5 (`L467-L476`) strips invisible Unicode/BiDi/control/lone-surrogate chars via `stripInvisibleUnicode`. `isSafeHref` (`L134-L162`) enforces an explicit safe URI scheme allowlist paired with `ALLOWED_URI_REGEXP` in DOMPurify (`L199-L204`).
     - [`kanban/web/src/editor/MarkdownEditor.tsx`](../../../kanban/web/src/editor/MarkdownEditor.tsx): `handleRawPaste` (`L511-L581`) guards `readOnly` and runs `stripInvisibleUnicode` on Raw Mode plain-text pastes.
   - Proof: `SEC_WEBUI_004.test.tsx` (`L282-L631`, including `L538-L631` Branch 2 `<div style="background:#fff">` + `<pre style="font-family:monospace">` + `vscode-editor-data` + all-hidden fail-closed regressions), `ideWrapperBypass.test.ts` (`16/16` passing), `autoConvertPaste.test.tsx` (`28/28` passing), `MarkdownEditor.test.tsx` (`14/14` passing).

3. **Mobile `390x844` `SanitizedPastePill` containment & zero text overlap (Round-2)**
   - Implementation:
     - [`kanban/web/src/editor/clipboard/SanitizedPastePill.css`](../../../kanban/web/src/editor/clipboard/SanitizedPastePill.css) (`L6-L91`): `.sanitized-paste-pill-slot` constrains left/right bounds (`left: 12px; right: 12px; bottom: 12px; display: flex; justify-content: flex-end; pointer-events: none;`), `.sanitized-paste-pill` sets `max-width: 100%; box-sizing: border-box; pointer-events: auto;`, `.sanitized-paste-pill__label` uses `min-width: 0; overflow: hidden; text-overflow: ellipsis;` on wider viewports and wraps cleanly (`white-space: normal; overflow-wrap: anywhere;`) under `@media (max-width: 640px)`, and `.sanitized-paste-pill__revert-btn` + `.emoji-hint` enforce `flex-shrink: 0;`.
     - [`kanban/web/src/editor/MarkdownEditor.css`](../../../kanban/web/src/editor/MarkdownEditor.css) (`L26-L36`) and [`kanban/web/src/editor/MarkdownEditor.tsx`](../../../kanban/web/src/editor/MarkdownEditor.tsx) (`L585`): `.kb-editor--with-sanitized-pill` reserves bottom breathing room (`58px` desktop/tablet, `84px` under `@media (max-width: 640px)`) while the floating pill is mounted so it never overlaps editor text.
   - Proof: Playwright E2E `kanban/web/e2e/editor/sec-webui-004.spec.ts` (`6/6` passed across `desktop`, `tablet`, `mobile` with bounding-box containment and zero-overlap assertions) and recaptured screenshots in `docs/qa/KAN-767/screenshots/`.

4. **Pre-save Sparkle AI prompt-injection defense**
   - Implementation: [`kanban/web/src/editor/sparkle/SparkleCompletionPlugin.ts`](../../../kanban/web/src/editor/sparkle/SparkleCompletionPlugin.ts): `sanitizeSparkleContext` (`L67-L94`) strips invisible Unicode Tag/BiDi/control/lone-surrogate payloads and enforces `MAX_SPARKLE_PREFIX_CHARS = 1500` (`MAX_SPARKLE_PREFIX_BYTES = 6000`) and `MAX_SPARKLE_SUFFIX_CHARS = 500` (`MAX_SPARKLE_SUFFIX_BYTES = 2000`) in `triggerFetch` (`L538-L558`) without splitting UTF-16 surrogate pairs.
   - Proof: `SEC_WEBUI_004.test.tsx` (`L282-L340`, `L497-L536`, `L737-L774`), `SparkleCompletionPlugin.test.ts` (`9/9` passing), `sparkleCoverage.test.tsx` (`13/13` passing).

## Verification Summary

- **Unit & Coverage (`docs/qa/KAN-767/unit-test-results.txt`):**
  - 15 test files, `215/215` tests passed.
  - Coverage on modified target modules: `All files` 99.13% Stmts / 95.49% Branch / 100% Funcs / 99.75% Lines (`autoConvertPaste.ts` 99.45% stmts / 95.03% branch / 99.45% lines; `hiddenDomPruner.ts` 98.64% stmts / 95.81% branch / 100% lines; `ideWrapperBypass.ts` 100% stmts / 95.41% branch / 100% lines; `SparkleCompletionPlugin.ts` 99% stmts / 95.58% branch / 99.66% lines).
- **Playwright Multi-Viewport Visual Proof (`docs/qa/KAN-767/screenshots/`):**
  - Captured and visually inspected `01-sec-webui-004-paste-{desktop,tablet,mobile}.png` and `02-sec-webui-004-undo-{desktop,tablet,mobile}.png` across `1440x900`, `1024x768`, and `390x844` via `e2e/editor/sec-webui-004.spec.ts` (`6/6` passed against local Vite preview `127.0.0.1`).
- **Static & Build Gates (`docs/qa/KAN-767/build-check.txt`):**
  - `pnpm --dir kanban/web typecheck`, `pnpm --dir kanban/web lint`, `pnpm --dir kanban/web check:api`, `pnpm --dir kanban/web build`, and `uv run python -m scripts.check_no_dashes --all` all exited `0`.
- **Specialist Gate Notes:**
  - `docs/qa/KAN-767/api-specialist-review.md`: `N/A - Pure Frontend Ticket (zero REST/WS/MCP route or schema modifications)`.
