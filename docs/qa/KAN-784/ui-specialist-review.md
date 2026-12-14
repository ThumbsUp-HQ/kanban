# UI & UX Specialist Gate Review - KAN-784 (`SEC-WEBUI-006`)

- **Ticket:** `KAN-784` (`[SEC-WEBUI-006][MEDIUM] SafeMarkdownPreview allows blob: links, triggers cross-origin pushState on ?gateTranscript=, and bypasses suppressRawHtml for details blocks`, `CWE-79`)
- **Reviewed Commit (`main`):** `be766623383a268d5d3881906bc2bb71223282ee` (`HEAD` `1c11537cfabc4e3aa9087816c7ee2334158fd090`)
- **Specialist Agent:** `ux-architect` (ArchitectUX - Native Read-Only Custom Subagent)
- **Gate Scope:** UI Specialist Gate (Markdown/Diagram Capability Continuity, CSP Zero-Inline-Style Audit, Multi-Viewport Responsive Ergonomics across `1440x900` / `1024x768` / `390x844`, and `SEC-WEBUI-006` Hardening UX)
- **Verdict:** **APPROVED**

---

## 1. Artifacts & Visual Proof Audited Directly From Disk

1. `kanban/web/src/features/activity/SafeMarkdownPreview.tsx` (lines `1-892`)
2. `kanban/web/src/features/activity/__tests__/SEC_WEBUI_006.test.tsx` (lines `1-382`)
3. `kanban/web/src/features/activity/SafeMarkdownPreview.test.tsx` (lines `250-435`)
4. `docs/qa/KAN-784/git-diff.patch`, `docs/qa/KAN-784/unit-test-results.txt`, `docs/qa/KAN-784/build-check.txt`, and `docs/qa/KAN-784/message-to-reality-checker.md`
5. All 6 annotated Playwright PNG screenshots in `docs/qa/KAN-784/screenshots/` inspected visually via `read_file`:
   - `docs/qa/KAN-784/screenshots/01-sec-webui-006-desktop.png` (`1440x900`)
   - `docs/qa/KAN-784/screenshots/01-sec-webui-006-tablet.png` (`1024x768`)
   - `docs/qa/KAN-784/screenshots/01-sec-webui-006-mobile.png` (`390x844`)
   - `docs/qa/KAN-784/screenshots/02-sec-webui-006-suppress-desktop.png` (`1440x900`)
   - `docs/qa/KAN-784/screenshots/02-sec-webui-006-suppress-tablet.png` (`1024x768`)
   - `docs/qa/KAN-784/screenshots/02-sec-webui-006-suppress-mobile.png` (`390x844`)

---

## 2. Markdown Rendering Continuity & Security UX Verification

### 2.1 Disarmed `blob:` Anchor Links vs. Preserved Sanitized `blob:` Image Previews
- **Anchor Hardening (`kanban/web/src/features/activity/SafeMarkdownPreview.tsx:59-78, 268, 369`):**
  - `isSafeUrl()` removes `lower.startsWith('blob:')`, matching server-side `kanban/content/html_to_gfm.py`. Any Markdown link targeting a `blob:` URI (`[x](blob:https://...)`, `[x](BLOB:...)`, or whitespace-padded variants) fails `isSafeUrl(linkUrl)` at `case 'link':` (`line 268`) and degrades gracefully to plain inline text (`line 369`) without emitting an `<a>` element or broken placeholder.
- **Preserved Diagram & Image Capabilities (`SafeMarkdownPreview.tsx:80-87, 247-258, 415-449, 767-783`):**
  - `isSafeImageUrl()` (`lines 80-87`) rejects `//`, `/\`, and `\` prefixes while explicitly permitting `blob:` alongside `isSafeUrl(trimmed)` for `case 'image':` (`line 247`).
  - `SafeSvgFenceBlock` (`lines 415-449`, backed by `createSafeSvgBlobUrl`) and `MermaidBlockView` (`lines 767-774`) continue rendering sanitized `blob:` `<img src="blob:...">` previews inside `MediaViewport` with zero loss of diagram or zoom/download toolbar functionality.

### 2.2 Same-Origin `?gateTranscript=` Drawer Navigation vs. External Origin Safety
- **Origin-Verified In-App Routing (`SafeMarkdownPreview.tsx:89-109, 320-339`):**
  - `isGateTranscriptUrl()` restricts in-SPA `window.history.pushState` routing strictly to trimmed relative paths starting with `?` or `/` (excluding `//` and `/\`) whose `new URL(trimmed, origin)` matches `origin` and has `searchParams.has('gateTranscript')`.
  - Valid in-app links (`?gateTranscript=<uuid>` and `/projects/KAN/issues/KAN-1?gateTranscript=<uuid>`) retain `className="safe-md__link safe-md__link--in-app"` and open the Gate Transcript drawer smoothly via `history.pushState` + `PopStateEvent('popstate')` without a full page reload.
- **External & Protocol-Relative Link Protection (`SafeMarkdownPreview.tsx:62, 340-367`):**
  - External URLs containing `?gateTranscript=` (`https://evil.example/?gateTranscript=1`, `http://...`) no longer enter the `pushState` handler (preventing unhandled cross-origin `DOMException: SecurityError` crashes on click) and instead render cleanly in the standard external anchor branch (`lines 355-366`) with `target="_blank" rel="noopener noreferrer"`.
  - Protocol-relative (`//evil.example/?gateTranscript=1`) and backslash-prefixed (`/\evil.example/?gateTranscript=1`) URLs are rejected by `isSafeUrl()` (`line 62`) and disarmed to plain text.

### 2.3 `suppressRawHtml` Enforcement on `<details>` / `<br>` / `<hr>` & Unclosed `<script>`/`<style>` Resilience
- **Block HTML Suppression (`SafeMarkdownPreview.tsx:800-849`):**
  - Moving `if (ctx.suppressRawHtml) { break; }` to the entry of `case 'html':` (`lines 801-803`) ensures restricted surfaces (`suppressRawHtml={true}`, such as custom-field `markdown_snippet` previews in the ticket sidebar) suppress single-block `<details>`, multi-block `<details>`, `<br/>`, and `<hr/>` raw HTML nodes completely.
  - Standard full Markdown surfaces (`suppressRawHtml={false}`, default for issue descriptions, comments, and docs) continue rendering collapsible `<details className="safe-md__details"><summary className="safe-md__summary">...</summary>...</details>` blocks identically (`lines 816-842`).
- **Inline `<script>`/`<style>` Pair Matching Without Swallowing Trailing Text (`SafeMarkdownPreview.tsx:150-179, 200-206`):**
  - `computeSuppressedHtmlRanges()` uses stack-based tag matching so matched `<script>...</script>` and `<style>...</style>` pairs suppress both the tags and their enclosed payload (`"Hello <script>alert(1)</script> world"` -> `"Hello  world"`), whereas an unclosed `<script>` or `<style>` tag suppresses only the HTML tag token itself without swallowing subsequent plain-text content (`"Hello <script> world"` -> `"Hello  world"`).

---

## 3. CSS Architecture, CSP & Multi-Viewport Visual Ergonomics Audit

- **Zero Inline `style={{}}` Regressions:** Audited all `892` lines of `SafeMarkdownPreview.tsx` and confirmed zero inline `style=` JSX attributes (table alignments use `data-align={align}` at `lines 542, 561`; unit test `SEC_WEBUI_006.test.tsx:307, 321` explicitly asserts `querySelector('[style]') === null`).
- **Theme Token Parity (Light & Dark Modes):** `SafeMarkdownPreview` uses strictly semantic CSS classes (`safe-md-preview`, `safe-md__p`, `safe-md__link`, `safe-md__link--in-app`, `safe-md__details`, `safe-md__summary`, `safe-md__details-body`, `safe-md__callout`, `safe-md__code-block`, `safe-md__table-wrap`) backed by theme custom properties, introducing zero hardcoded colors or dark/light theme regressions.
- **Multi-Viewport Visual Proof Inspection (`docs/qa/KAN-784/screenshots/`):**
  1. **Desktop (`1440x900` - `01-sec-webui-006-desktop.png` & `02-sec-webui-006-suppress-desktop.png`):**
     - Three-pane issue layout (left workspace rail, center issue content, right properties sidebar) maintains generous whitespace and clean visual hierarchy.
     - In `01-sec-webui-006-desktop.png`, Annotation `1` confirms `malicious-blob-link` renders disarmed as plain body text alongside clickable `in-app-gate-link` and `external-gate-link`, while Annotation `2` shows the expanded `Authorized Disclosure Block (suppressRawHtml=false)` `<details>` card rendering cleanly.
     - In `02-sec-webui-006-suppress-desktop.png`, Annotation `1` in the right sidebar (`Advanced Properties -> CUSTOM FIELDS -> Sanitized Snippet`, `suppressRawHtml=true`) confirms `<details>` is suppressed while `"Hello world (trailing text preserved)"` renders intact after an unclosed `<script>` tag, side-by-side with the center column's functional `<details>` block (`suppressRawHtml=false`).
  2. **Tablet (`1024x768` - `01-sec-webui-006-tablet.png` & `02-sec-webui-006-suppress-tablet.png`):**
     - Left navigation rail collapses cleanly into the header menu button, preserving comfortable two-column spacing between the issue description / activity composer and the right properties sidebar without text crowding or badge collision.
  3. **Mobile (`390x844` - `01-sec-webui-006-mobile.png` & `02-sec-webui-006-suppress-mobile.png`):**
     - Single-column mobile layout stacks header controls, title, bulleted link list, `<details>` disclosure card, and `Advanced Properties -> Sanitized Snippet` card cleanly within the `390px` viewport with legible line wrapping, touch-friendly target spacing, and zero horizontal overflow or clipping.

---

## 4. Test Coverage & Build Gate Verification

- **Unit & Non-Regression Tests (`docs/qa/KAN-784/unit-test-results.txt`):**
  - `6` test suites (`SEC_WEBUI_006.test.tsx`, `SafeMarkdownPreview.test.tsx`, `drawerActivityCoverage.test.tsx`, `gfmAlerts.test.tsx`, `SEC_WEBUI_001.test.tsx`, `SEC_WEBUI_002.test.tsx`), `83 passed (83)` in `4.64s`.
  - V8 coverage on `SafeMarkdownPreview.tsx`: **`99.69%` Statements, `97.1%` Branches, `100%` Functions, `99.67%` Lines** (exceeding the `>=95%` threshold).
- **Static & Production Build Gates (`docs/qa/KAN-784/build-check.txt`):**
  - `tsc -b --noEmit`, `eslint . --max-warnings 0`, `check:api` (`openapi-typescript` zero drift), `vite build`, and `scripts.check_no_dashes --all` all passed with `0` errors and `0` warnings.

---

## 5. Gate Decision

**Verdict: `APPROVED`**

Commit `be766623383a268d5d3881906bc2bb71223282ee` (`HEAD` `1c11537cfabc4e3aa9087816c7ee2334158fd090`) closes `SEC-WEBUI-006` (`CWE-79`) cleanly and additively in `SafeMarkdownPreview.tsx` with zero lost GFM/SVG/Mermaid/`<details>` capabilities, zero inline `style={{}}` attributes, verified multi-viewport responsive ergonomics across desktop (`1440x900`), tablet (`1024x768`), and mobile (`390x844`), and `99.69%` statement / `97.1%` branch test coverage.
