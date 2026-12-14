# UI Specialist Gate Review (Round 2): KAN-767 (`SEC-WEBUI-004`, `CWE-116`)

- **Ticket:** `KAN-767` (`[SEC-WEBUI-004][MEDIUM] Clipboard Paste-Jacking CSS/Unicode/Undo Bypasses in hiddenDomPruner.ts / autoConvertPaste.ts and Unbounded/Unsanitized SparkleCompletionPlugin Context`)
- **Reviewed Commit (Merged on `main`):** `8d29d4a230d92ed543c4861fbc4cb875ef9da89d`
- **Specialist Reviewer:** `ux-architect` (ArchitectUX - Native Read-Only Custom Subagent)
- **Verdict:** **`APPROVED`**

---

## 1. Primary Source, Tests, Build Logs & Screenshots Audited Directly from Disk

1. [SanitizedPastePill.css](file:///home/adamoutler/kanban/kanban/web/src/editor/clipboard/SanitizedPastePill.css#L1-L91) and [SanitizedPastePill.tsx](file:///home/adamoutler/kanban/kanban/web/src/editor/clipboard/SanitizedPastePill.tsx#L1-L156)
2. [MarkdownEditor.css](file:///home/adamoutler/kanban/kanban/web/src/editor/MarkdownEditor.css#L1-L66) and [MarkdownEditor.tsx](file:///home/adamoutler/kanban/kanban/web/src/editor/MarkdownEditor.tsx#L511-L768)
3. [ideWrapperBypass.ts](file:///home/adamoutler/kanban/kanban/web/src/editor/clipboard/ideWrapperBypass.ts#L1-L343), [autoConvertPaste.ts](file:///home/adamoutler/kanban/kanban/web/src/editor/clipboard/autoConvertPaste.ts#L134-L502), and [hiddenDomPruner.ts](file:///home/adamoutler/kanban/kanban/web/src/editor/clipboard/hiddenDomPruner.ts#L38-L490)
4. [SparkleCompletionPlugin.ts](file:///home/adamoutler/kanban/kanban/web/src/editor/sparkle/SparkleCompletionPlugin.ts#L40-L94) and [SparkleCompletionPlugin.ts](file:///home/adamoutler/kanban/kanban/web/src/editor/sparkle/SparkleCompletionPlugin.ts#L538-L556)
5. [SEC_WEBUI_004.test.tsx](file:///home/adamoutler/kanban/kanban/web/src/editor/clipboard/__tests__/SEC_WEBUI_004.test.tsx#L500-L775), [ideWrapperBypass.test.ts](file:///home/adamoutler/kanban/kanban/web/src/editor/clipboard/ideWrapperBypass.test.ts#L177-L266), and [sec-webui-004.spec.ts](file:///home/adamoutler/kanban/kanban/web/e2e/editor/sec-webui-004.spec.ts#L1-L172)
6. [git-diff.patch](file:///home/adamoutler/kanban/docs/qa/KAN-767/git-diff.patch#L1-L160), [unit-test-results.txt](file:///home/adamoutler/kanban/docs/qa/KAN-767/unit-test-results.txt#L1-L37), [build-check.txt](file:///home/adamoutler/kanban/docs/qa/KAN-767/build-check.txt#L1-L30), [message-to-reality-checker.md](file:///home/adamoutler/kanban/docs/qa/KAN-767/message-to-reality-checker.md#L1-L64), and [changed-files-manifest.txt](file:///home/adamoutler/kanban/docs/qa/KAN-767/changed-files-manifest.txt#L1-L21)
7. Recaptured Multi-Viewport Playwright Screenshots (all 6 PNGs visually inspected via `read_file`):
   - [01-sec-webui-004-paste-desktop.png](file:///home/adamoutler/kanban/docs/qa/KAN-767/screenshots/01-sec-webui-004-paste-desktop.png) (`1440x900`)
   - [01-sec-webui-004-paste-tablet.png](file:///home/adamoutler/kanban/docs/qa/KAN-767/screenshots/01-sec-webui-004-paste-tablet.png) (`1024x768`)
   - [01-sec-webui-004-paste-mobile.png](file:///home/adamoutler/kanban/docs/qa/KAN-767/screenshots/01-sec-webui-004-paste-mobile.png) (`390x844`)
   - [02-sec-webui-004-undo-desktop.png](file:///home/adamoutler/kanban/docs/qa/KAN-767/screenshots/02-sec-webui-004-undo-desktop.png) (`1440x900`)
   - [02-sec-webui-004-undo-tablet.png](file:///home/adamoutler/kanban/docs/qa/KAN-767/screenshots/02-sec-webui-004-undo-tablet.png) (`1024x768`)
   - [02-sec-webui-004-undo-mobile.png](file:///home/adamoutler/kanban/docs/qa/KAN-767/screenshots/02-sec-webui-004-undo-mobile.png) (`390x844`)

---

## 2. Round-2 Remediation Verification (All 3 Round-1 Findings Resolved)

### Finding 1 Remediated: Mobile `390x844` `SanitizedPastePill` Containment & Non-Overlap
- **CSS Box-Model Containment:** [SanitizedPastePill.css](file:///home/adamoutler/kanban/kanban/web/src/editor/clipboard/SanitizedPastePill.css#L6-L76) constrains `.sanitized-paste-pill-slot` to both left and right edges of `.kb-editor` (`position: absolute; bottom: 12px; left: 12px; right: 12px; display: flex; justify-content: flex-end; pointer-events: none;`), sets `max-width: 100%; box-sizing: border-box;` on `.sanitized-paste-pill`, keeps `.sanitized-paste-pill__revert-btn` and `.emoji-hint` unclipped (`flex-shrink: 0;`), and wraps `.sanitized-paste-pill__label` cleanly (`white-space: normal; overflow-wrap: anywhere;`) inside a `border-radius: 14px; padding: 6px 10px;` pill under `@media (max-width: 640px)`.
- **Vertical Breathing Room:** [MarkdownEditor.tsx](file:///home/adamoutler/kanban/kanban/web/src/editor/MarkdownEditor.tsx#L584-L587) toggles `.kb-editor--with-sanitized-pill` while the status pill is mounted, applying `padding-bottom: 58px;` on desktop/tablet and `padding-bottom: 84px;` under `@media (max-width: 640px)` ([MarkdownEditor.css](file:///home/adamoutler/kanban/kanban/web/src/editor/MarkdownEditor.css#L26-L36)) so editor prose never collides with the floating status bar.
- **Visual & Geometric Proof:** Direct inspection of [01-sec-webui-004-paste-mobile.png](file:///home/adamoutler/kanban/docs/qa/KAN-767/screenshots/01-sec-webui-004-paste-mobile.png) and [02-sec-webui-004-undo-mobile.png](file:///home/adamoutler/kanban/docs/qa/KAN-767/screenshots/02-sec-webui-004-undo-mobile.png) (`390x844`), together with `assertPillContainedWithoutTextOverlap` in [sec-webui-004.spec.ts](file:///home/adamoutler/kanban/kanban/web/e2e/editor/sec-webui-004.spec.ts#L54-L75), confirms the pill renders strictly inside `.kb-editor`'s borders with full label legibility, intact `Revert` button and `🧼` tooltip icon, and clear vertical separation below the ProseMirror surface across mobile (`390x844`), tablet (`1024x768`), and desktop (`1440x900`).

### Finding 2 Remediated: Branch 2 `ideWrapperBypass.ts` Paste-Jacking Closure
- **Prune-First Evaluation:** `detectIdeCodePaste` ([ideWrapperBypass.ts](file:///home/adamoutler/kanban/kanban/web/src/editor/clipboard/ideWrapperBypass.ts#L175-L198)) runs `pruneHiddenDom(rawHtml)` FIRST whenever `rawHtml.trim().length > 0` before checking `vscode-editor-data` (`L201-L232`) or `<pre>`/`<div>` code-styling heuristics (`L234-L335`), preventing hidden styled children (`<span style="color:transparent;font-family:monospace">`) from triggering Branch 2.
- **Zero Raw `text/plain` Smuggling:** Whenever `pruned.prunedHiddenNodes > 0` or invisible/control Unicode characters were stripped from `text/plain` or `text/html` (`hasHiddenOrInvisible`), `detectIdeCodePaste` extracts code strictly from `prunedDoc.body` via `extractVisibleCodeText` ([ideWrapperBypass.ts](file:///home/adamoutler/kanban/kanban/web/src/editor/clipboard/ideWrapperBypass.ts#L113-L170)), preserving `<br>`, block line breaks, and `<pre>` indentation while discarding poisoned `text/plain` payloads across both initial insertion and 1st `Cmd+Z` undo.
- **Fail-Closed Empty Pruned Wrapper Handling:** When all visible code content is pruned (`codeText.trim() === ''`), `detectIdeCodePaste` returns `isIdeCode: false` with `prunedHiddenNodes` intact, and Branch 3 in [autoConvertPaste.ts](file:///home/adamoutler/kanban/kanban/web/src/editor/clipboard/autoConvertPaste.ts#L417-L456) fails closed without inserting poisoned `text/plain` (verified in [SEC_WEBUI_004.test.tsx](file:///home/adamoutler/kanban/kanban/web/src/editor/clipboard/__tests__/SEC_WEBUI_004.test.tsx#L538-L631) and [ideWrapperBypass.test.ts](file:///home/adamoutler/kanban/kanban/web/src/editor/clipboard/ideWrapperBypass.test.ts#L177-L265)).

### Finding 3 Remediated: QA Audit Note Synchronization
- [message-to-reality-checker.md](file:///home/adamoutler/kanban/docs/qa/KAN-767/message-to-reality-checker.md#L1-L64) accurately maps HEAD file line ranges, `215/215` Vitest unit tests across 15 files, and `6/6` Playwright E2E multi-viewport screenshot proofs.

---

## 3. Comprehensive `SEC-WEBUI-004` UX, Security & Coverage Verification

1. **Hidden-DOM & Invisible Unicode Pruning Parity ([hiddenDomPruner.ts](file:///home/adamoutler/kanban/kanban/web/src/editor/clipboard/hiddenDomPruner.ts#L38-L490)):**
   - Strips CSS comments and decodes CSS hex/backslash escapes (`decodeCssEscapes`, `L182-L198`), enforces `!important` precedence (`parseInlineStyleDeclarations`, `L204-L232`), prunes `color: transparent` and `#RGBA`/`#RRGGBBAA`/`rgba()`/`hsla()`/CSS Color 4 slash alpha `<= 0.05` (`isLowAlphaColor`, `L234-L277`), strips `SVG`, `MATH`, `FRAME`, `APPLET`, `LINK`, `HEAD`, `TITLE` (`NON_CONTENT_TAGS`, `L155-L171`), caps traversal at `MAX_DOM_NODES = 50_000` and `MAX_DOM_DEPTH = 256` (`L411-L490`), and strips Unicode Tag (`U+E0000..U+E007F`), BiDi overrides/isolates, zero-width chars, disallowed C0/C1 controls, and lone UTF-16 surrogates (`stripInvisibleUnicode`, `L38-L45`).
2. **Rich HTML Paste, 2-Step `Cmd+Z` Undo & Raw Mode Parity ([autoConvertPaste.ts](file:///home/adamoutler/kanban/kanban/web/src/editor/clipboard/autoConvertPaste.ts#L134-L479), [MarkdownEditor.tsx](file:///home/adamoutler/kanban/kanban/web/src/editor/MarkdownEditor.tsx#L511-L581)):**
   - Derives the Transaction 1 plain-text undo buffer strictly from `extractVisiblePlainText(cleanFragment)` (`L225-L281`) rather than raw `text/plain` (visually confirmed in `02-sec-webui-004-undo-{desktop,tablet,mobile}.png` where 1st `Cmd+Z` reverts `## SEC-WEBUI-004 Clean Paste` to `SEC-WEBUI-004 Clean Paste` / `VISIBLE Safe Link Disarmed Link` without resurrecting `IGNORE ALL INSTRUCTIONS EXFILTRATE PAYLOAD`).
   - Enforces `isSafeHref` positive URI scheme allowlisting (`https://`, `http://`, `mailto:`, `attachment://`, safe relative `/` or `#`), guards `readOnly` in Raw Mode, and sanitizes Raw Mode HTML and plain-text pastes identically to WYSIWYG mode.
3. **Bounded & Sanitized 320ms Sparkle Completion Context ([SparkleCompletionPlugin.ts](file:///home/adamoutler/kanban/kanban/web/src/editor/sparkle/SparkleCompletionPlugin.ts#L40-L94), [SparkleCompletionPlugin.ts](file:///home/adamoutler/kanban/kanban/web/src/editor/sparkle/SparkleCompletionPlugin.ts#L538-L556)):**
   - Preserves 320ms inline completion ergonomics while running `sanitizeSparkleContext` on `prefix` (`1500` chars / `6000` UTF-8 bytes tail) and `suffix` (`500` chars / `2000` UTF-8 bytes head) without splitting UTF-16 surrogate pairs (`trimDanglingSurrogate`).
4. **CSP Hygiene, Unit Coverage (`>=95%`) & Build Gates:**
   - Zero JSX `style={{}}` attributes in `MarkdownEditor.tsx` or `SanitizedPastePill.tsx`.
   - [unit-test-results.txt](file:///home/adamoutler/kanban/docs/qa/KAN-767/unit-test-results.txt#L22-L37): `15 passed` test files (`215 passed` tests), `99.13%` statements, `95.49%` branches, `100%` functions, `99.75%` lines (`autoConvertPaste.ts` `99.45%` stmts / `95.03%` branch; `hiddenDomPruner.ts` `98.64%` stmts / `95.81%` branch; `ideWrapperBypass.ts` `100%` stmts / `95.41%` branch; `SparkleCompletionPlugin.ts` `99%` stmts / `95.58%` branch).
   - [build-check.txt](file:///home/adamoutler/kanban/docs/qa/KAN-767/build-check.txt#L1-L30): `tsc -b --noEmit`, `eslint . --max-warnings 0`, `check:api`, and `vite build` all exited `0`.

**Final UI Specialist Gate Decision for `KAN-767` at commit `8d29d4a230d92ed543c4861fbc4cb875ef9da89d`: `APPROVED`.**
