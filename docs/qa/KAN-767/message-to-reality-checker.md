## Turn-1 Primary Source Files

Inspect these primary non-`docs/qa/` files directly via `repo_read_file` on Turn 1:

| File | Exact HEAD Line Range | Role |
| :--- | :--- | :--- |
| `kanban/web/src/editor/clipboard/hiddenDomPruner.ts` | `L1-L490` | Primary Source |
| `kanban/web/src/editor/clipboard/autoConvertPaste.ts` | `L100-L498` | Primary Source |
| `kanban/web/src/editor/sparkle/SparkleCompletionPlugin.ts` | `L35-L100, L520-L570` | Primary Source |
| `kanban/web/src/editor/MarkdownEditor.tsx` | `L30-L40, L510-L585` | Primary Source |
| `kanban/web/src/editor/clipboard/__tests__/SEC_WEBUI_004.test.tsx` | `L1-L679` | Test |

---

# KAN-767 (SEC-WEBUI-004) Verification Packet Summary for Reality Checker

Branch: `fix/KAN-767-sec`
Ticket: `KAN-767` (`SEC-WEBUI-004` - `[MEDIUM] Client paste-jacking pruner bypasses, two-step undo text/plain resurrection, and pre-save Sparkle AI prompt injection`, `CWE-116`)

## Requirement-to-Proof Matrix

1. **Bring `hiddenDomPruner.ts` to full parity with `kanban/content/hidden_dom.py`**
   - Implementation: [`kanban/web/src/editor/clipboard/hiddenDomPruner.ts`](../../../kanban/web/src/editor/clipboard/hiddenDomPruner.ts):
     - `decodeCssEscapes` (`L166-L185`) strips CSS comments (`/* ... */` including unclosed trailing `/*...`) and decodes CSS hex escapes (`\<1-6 hex><optional ws>`) and backslash escapes (`\<char>`) before matching properties/values (closing `\64 isplay:none` and `dis/*x*/play:none`).
     - `parseInlineStyleDeclarations` (`L191-L218`) strips `!important` and enforces `!important` precedence before numeric, length, color, zero-box, and off-screen checks.
     - `isLowAlphaColor` (`L220-L261`) prunes `color: transparent`, 4/8-digit `#RGBA` / `#RRGGBBAA`, comma `rgba()` / `hsla()`, and CSS Color 4 slash alpha colors with `alpha <= 0.05` (`OPACITY_THRESHOLD = 0.05`), even without an inherited background.
     - `NON_CONTENT_TAGS` (`L140-L156`) includes `SVG`, `MATH`, `FRAME`, `APPLET`, `LINK`, `HEAD`, `TITLE` (normalized via `el.tagName.toUpperCase()` for HTML5 SVG/MathML elements).
     - `pruneHiddenDom` (`L409-L490`) enforces `MAX_DOM_NODES = 50_000` and `MAX_DOM_DEPTH = 256` (truncating excess nodes/deep subtrees fail-closed without main-thread hang).
     - `stripInvisibleUnicode` (`L27-L38`) strips Unicode Tag block (`U+E0000..U+E007F`), BiDi overrides/isolates (`U+202A..U+202E`, `U+2066..U+2069`, `U+200E`, `U+200F`, `U+061C`), zero-width chars, disallowed C0/C1 controls, and lone UTF-16 surrogates.
   - Proof: `SEC_WEBUI_004.test.tsx` (`L220-L280`, `L530-L620`), `hiddenDomPruner.test.ts` (`13/13` passing).

2. **Eliminate 2-step undo (`Cmd+Z`) raw `text/plain` resurrection & plain-text invisible-Unicode bypass**
   - Implementation:
     - [`kanban/web/src/editor/clipboard/autoConvertPaste.ts`](../../../kanban/web/src/editor/clipboard/autoConvertPaste.ts): Branch 3 (`L427-L448`) derives the Transaction 1 plain-text undo target from `extractVisiblePlainText(cleanFragment)` (`L211-L270`) on the pruned and DOMPurify-sanitized DOM, never from raw `clipboardData.getData('text/plain')`, and fails closed when hidden-only HTML accompanies non-empty `text/plain`.
     - Branch 5 (`L458-L468`) intercepts plain-text pastes containing invisible Unicode/BiDi/control/lone-surrogate chars via `stripInvisibleUnicode` before native insertion.
     - `isSafeHref` (`L128-L162`) replaces the denylist with an explicit safe URI scheme allowlist (`https://`, `http://`, `mailto:`, `attachment://`, and safe relative `/` `#` excluding `//` and `/\`), paired with `ALLOWED_URI_REGEXP` in DOMPurify (`L199-L204`).
     - [`kanban/web/src/editor/MarkdownEditor.tsx`](../../../kanban/web/src/editor/MarkdownEditor.tsx): `handleRawPaste` (`L511-L580`) guards `readOnly` and runs `stripInvisibleUnicode` on Raw Mode plain-text pastes when invisible characters are present.
   - Proof: `SEC_WEBUI_004.test.tsx` (`L282-L480`), `autoConvertPaste.test.tsx` (`21/21` passing), `MarkdownEditor.test.tsx` (`14/14` passing), and Playwright visual proof screenshots (`docs/qa/KAN-767/screenshots/`).

3. **Pre-save Sparkle AI prompt-injection defense**
   - Implementation: [`kanban/web/src/editor/sparkle/SparkleCompletionPlugin.ts`](../../../kanban/web/src/editor/sparkle/SparkleCompletionPlugin.ts): `sanitizeSparkleContext` (`L68-L94`) strips invisible Unicode Tag/BiDi/control/lone-surrogate payloads and enforces `MAX_SPARKLE_PREFIX_CHARS = 1500` (`MAX_SPARKLE_PREFIX_BYTES = 6000`) and `MAX_SPARKLE_SUFFIX_CHARS = 500` (`MAX_SPARKLE_SUFFIX_BYTES = 2000`) in `triggerFetch` (`L535-L548`) without splitting UTF-16 surrogate pairs.
   - Proof: `SEC_WEBUI_004.test.tsx` (`L282-L340`, `L482-L520`, `L622-L678`), `SparkleCompletionPlugin.test.ts` (`9/9` passing), `sparkleCoverage.test.tsx` (`13/13` passing).

## Verification Summary

- **Unit & Coverage (`docs/qa/KAN-767/unit-test-results.txt`):**
  - 15 test files, `211/211` tests passed.
  - Coverage on modified target modules: `All files` 99% Stmts / 95.28% Branch / 100% Funcs / 99.71% Lines (`hiddenDomPruner.ts` 98.64% stmts / 95.81% branch / 100% lines; `autoConvertPaste.ts` 99.44% stmts / 94.16% branch / 99.44% lines; `SparkleCompletionPlugin.ts` 99% stmts / 95.58% branch / 99.66% lines).
- **Playwright Multi-Viewport Visual Proof (`docs/qa/KAN-767/screenshots/`):**
  - Captured and visually inspected `01-sec-webui-004-paste-{desktop,tablet,mobile}.png` and `02-sec-webui-004-undo-{desktop,tablet,mobile}.png` across `1440x900`, `1024x768`, and `390x844` against local Vite preview (`127.0.0.1`).
- **Static & Build Gates (`docs/qa/KAN-767/build-check.txt`):**
  - `pnpm --dir kanban/web typecheck`, `pnpm --dir kanban/web lint`, `pnpm --dir kanban/web check:api`, `pnpm --dir kanban/web build`, and `uv run python -m scripts.check_no_dashes --all` all exited `0`.
- **Specialist Gate Notes:**
  - `docs/qa/KAN-767/api-specialist-review.md`: `N/A - Pure Frontend Ticket (zero REST/WS/MCP route or schema modifications)`.
