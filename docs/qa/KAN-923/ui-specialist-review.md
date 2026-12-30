# UI Specialist Review - KAN-923

- **Ticket**: `KAN-923` (`[DESIGN-AUDIT-01] Remove DOMPurify USE_PROFILES + ALLOWED_TAGS conflict in safeSvg and trustedTypes`)
- **Reviewer**: `ui-designer` (Native Read-Only Custom Subagent)
- **Worktree Audited**: `/home/adamoutler/.gemini/antigravity-cli/worktrees/e30c0015-350b-457d-871f-bf850d93a6d9/swarm-b-kan923-b92ec145`
- **Verdict**: **APPROVED**

---

## 1. Executive Summary

Audited the commit-scoped diff (`docs/qa/KAN-923/git-diff.patch`), client-side SVG/Trusted Types sanitizer modules (`kanban/web/src/editor/clipboard/trustedTypes.ts` and `kanban/web/src/editor/media/safeSvg.ts`), unit and security test suites (`docs/qa/KAN-923/unit-test-results.txt`, `docs/qa/KAN-923/build-check.txt`), Chromium runtime console log (`docs/qa/KAN-923/browser-console-log.txt`), forensic verification packet line ranges (`docs/qa/KAN-923/message-to-reality-checker.md`), and both zero-mock 1440x900 Light/Dark desktop screenshots (`docs/qa/KAN-923/screenshots/`).

The `USE_PROFILES` + `ALLOWED_TAGS` configuration conflict and the invalid `PARSER_MEDIA_TYPE: 'image/svg+xml' as never` cast have been cleanly eliminated from both `trustedTypes.ts` and `safeSvg.ts`. Both entry points now share a single frozen explicit SVG tag, attribute, and local-fragment URI allowlist that preserves valid diagram rendering (`linearGradient`, `radialGradient`, `clipPath`, `viewBox`, `gradientUnits`, `gradientTransform`, local `<use href="#...">`, and `data-*` attributes), blocks hostile tags/attributes/filters/URIs, and produces zero DOMPurify or Chromium console warnings.

---

## 2. Sanitizer & UI Rendering Architecture Audit

### 2.1 Single-Source Explicit SVG Allowlist (`kanban/web/src/editor/clipboard/trustedTypes.ts`, 382 lines total)
- **Explicit Frozen Allowlists (`trustedTypes.ts:19-158`)**:
  - `ALLOWED_SVG_TAGS` (`L19-L40`) freezes the 20 permitted SVG diagram elements including camelCase `linearGradient`, `radialGradient`, and `clipPath`, plus `use`, `marker`, `defs`, `title`, and `desc`.
  - `SVG_LOCAL_FRAGMENT_URI_REGEXP` (`L42`, `/^#[A-Za-z0-9_.:-]+$/`) restricts URI-bearing attributes strictly to same-document fragment references.
  - `ALLOWED_SVG_ATTR` (`L44-L140`) explicitly enumerates safe SVG geometry, gradient, marker, presentation, typography, and reference attributes (including camelCase `preserveAspectRatio`, `viewBox`, `pathLength`, `clipPathUnits`, `markerHeight`, `markerUnits`, `markerWidth`, `refX`, `refY`, `gradientUnits`, `gradientTransform`, `spreadMethod`, `textLength`, and `lengthAdjust`), omitting `style`, `on*` event handlers, HTML-only form/frame attributes (`action`, `formaction`, `src`, `srcdoc`), SMIL timing/animation attributes (`begin`, `dur`, `repeatCount`, `attributeName`), and SVG filter attributes.
  - `SVG_URI_SAFE_ATTR` (`L142-L144`) excludes `href` and `xlink:href` so non-link SVG attributes (such as `fill="url(#grad1)"` and `gradientTransform="rotate(45)"`) are not prematurely stripped by `ALLOWED_URI_REGEXP`, while `href` and `xlink:href` remain strictly enforced against `SVG_LOCAL_FRAGMENT_URI_REGEXP`.
- **Trusted Types SVG Sanitization (`trustedTypes.ts:213-231`)**:
  - Removes `USE_PROFILES: { svg: true, svgFilters: false }`, `PARSER_MEDIA_TYPE: 'image/svg+xml' as never`, `ADD_TAGS`, and `ADD_ATTR`.
  - Enforces `ALLOWED_TAGS`, `ALLOWED_ATTR`, `ADD_URI_SAFE_ATTR`, `ALLOW_DATA_ATTR: true`, `ALLOWED_URI_REGEXP: SVG_LOCAL_FRAGMENT_URI_REGEXP`, `FORBID_TAGS: FORBIDDEN_SVG_TAGS`, and `FORBID_ATTR: ['style']`.

### 2.2 Safe SVG Blob Pipeline (`kanban/web/src/editor/media/safeSvg.ts`, 422 lines total)
- **Shared Allowlist Consumption (`safeSvg.ts:7-19`, `safeSvg.ts:188-199`)**:
  - Imports and re-exports `ALLOWED_SVG_ATTR`, `ALLOWED_SVG_TAGS`, and `FORBIDDEN_SVG_TAGS`, and imports `SVG_LOCAL_FRAGMENT_URI_REGEXP` and `SVG_URI_SAFE_ATTR` directly from `../clipboard/trustedTypes` so the Trusted Types HTML sanitizer and the `blob:` SVG renderer cannot drift.
  - Removes `USE_PROFILES: { svg: true, svgFilters: false }`, `ADD_TAGS`, and `ADD_ATTR` in `createSafeSvgBlobUrl`, applying the identical explicit allowlist configuration ahead of the existing XML `DOMParser` attribute scrubber and acyclic `<use>` DAG guard.

### 2.3 Console Hygiene & Test Verification
- **`docs/qa/KAN-923/browser-console-log.txt` (`L1-L7`)**:
  - Confirms live Chromium verification across both Light and Dark viewports (`zero_mock=true`, `bypassCSP=false`) with `use_profiles_warnings=0`, `dompurify_warnings=0`, `page_errors=0`, `Total console warnings: 0`, and `Total console errors: 0`.
- **`docs/qa/KAN-923/unit-test-results.txt` (`L1-L51`) & `docs/qa/KAN-923/build-check.txt` (`L1-L43`)**:
  - `39/39` core SVG/Trusted Types security tests and `58/58` downstream consumer tests (`MermaidBlockView`, `EntityIconPicker`, `SafeMarkdownPreview`) pass with `99.59%` statements, `96.4%` branches, `100%` functions, `99.59%` lines, and explicit `console.warn` spy assertions confirming `0` `USE_PROFILES` warnings.
  - `typecheck`, `eslint --max-warnings 0`, `vite build`, `scripts.check_no_dashes --all`, and `secret_scan_gate.py --full-history` all exit `0`.

---

## 3. Verification Proof Line-Range Audit

Verified every `file:Lstart-Lend` citation in `docs/qa/KAN-923/message-to-reality-checker.md` against actual worktree file line counts:

| File | Actual Line Count | Cited Ranges in `message-to-reality-checker.md` | Status |
| :--- | :---: | :--- | :---: |
| `kanban/web/src/editor/clipboard/trustedTypes.ts` | 382 | `L19-L158`, `L42`, `L213-L231`, `L217-L223` | PASS (all within 1-382 and exact) |
| `kanban/web/src/editor/media/safeSvg.ts` | 422 | `L8-L19`, `L188-L199`, `L190-L196`, `L190-L199` | PASS (all within 1-422 and exact) |
| `kanban/web/src/editor/clipboard/trustedTypes.test.ts` | 245 | `L180-L245`, `L200-L213` | PASS (all within 1-245 and exact) |
| `kanban/web/src/editor/media/safeSvg.test.ts` | 507 | `L66-L80`, `L425-L463`, `L425-L507` | PASS (all within 1-507 and exact) |
| `docs/qa/KAN-923/unit-test-results.txt` | 51 | `L1-L51` | PASS (exact 51 lines) |
| `docs/qa/KAN-923/build-check.txt` | 43 | `L1-L43` | PASS (exact 43 lines) |
| `docs/qa/KAN-923/browser-console-log.txt` | 7 | `L1-L7` | PASS (exact 7 lines) |

---

## 4. Visual & Theme Inspection (1440x900 Light & Dark Screenshots)

1. **`docs/qa/KAN-923/screenshots/01-kan1-drawer-light-desktop.png` (1440x900 Light Desktop)**:
   - Displays `Engineering / Kanban Core` board with `KAN-1` (`Remove DOMPurify USE_PROFILES + ALLOWED_TAGS conflict`) open in the detail drawer.
   - The embedded SVG diagram renders crisply inside its rounded preview frame via a sandboxed `blob:` `<img>`: the `<linearGradient>` navy-to-blue banner, emerald checkmark badge (using local fragment `<use>`), bold white `"DOMPurify Allowlist Active"` heading, and light-blue `"0 USE_PROFILES warnings | filters blocked"` subtext preserve full SVG geometry, camelCase gradient attributes, and typography while stripping `<script>`, `<foreignObject>`, `<filter>`, `<feGaussianBlur>`, and `<feImage>`.
   - The floating media control bar (`contrast toggle`, `-`, `100%`, `+`, `Copy`, `download`, `expand`) aligns cleanly along the lower center of the diagram container with clear interactive affordances and balanced whitespace.
2. **`docs/qa/KAN-923/screenshots/02-kan1-drawer-dark-desktop.png` (1440x900 Dark Desktop)**:
   - Displays the identical `KAN-1` drawer in `[data-theme="dark"]`.
   - Dark surface tokens, inline code badges (`ALLOWED_TAGS`, `USE_PROFILES`, `blob:`, `script`, `foreignObject`, `filter`, `feGaussianBlur`, `feImage`), SVG preview frame border, dark floating media control pill, and the gradient SVG diagram all meet WCAG AA contrast requirements with zero layout shifts or visual artifacts.

---

## 5. Final Verdict

**Verdict**: **APPROVED**
