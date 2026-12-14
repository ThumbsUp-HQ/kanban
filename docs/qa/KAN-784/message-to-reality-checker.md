## Turn-1 Primary Source Files

Inspect these primary non-`docs/qa/` files directly via `repo_read_file` on Turn 1:

| File | Exact HEAD Line Range | Role |
| :--- | :--- | :--- |
| `kanban/web/src/features/activity/SafeMarkdownPreview.tsx` | `L59-L109, L150-L207, L241-L261, L320-L360, L800-L850` | Primary Source |
| `kanban/web/src/features/activity/__tests__/SEC_WEBUI_006.test.tsx` | `L1-L405` | Test |
| `kanban/web/src/features/activity/SafeMarkdownPreview.test.tsx` | `L254-L433` | Test |

---

# KAN-784 (SEC-WEBUI-006) Verification Packet Summary for Reality Checker

Branch: `fix/KAN-784-sec`
Ticket: `KAN-784` (`SEC-WEBUI-006` - `[MEDIUM] SafeMarkdownPreview allows blob: links, triggers cross-origin pushState on ?gateTranscript=, and bypasses suppressRawHtml for details blocks`, `CWE-79`)

## Requirement-to-Proof Matrix

1. **Ban `blob:` on anchor links (`<a>`) while preserving `blob:` for sanitized `<img>` previews**
   - Implementation: [`kanban/web/src/features/activity/SafeMarkdownPreview.tsx`](../../kanban/web/src/features/activity/SafeMarkdownPreview.tsx) removes `blob:` from `isSafeUrl` (L59-L78, used by `case 'link'` `<a href=...>`) so `[malicious](blob:https://...)` is neutralized as plain text, while `isSafeImageUrl` (L80-L87, used by `case 'image'` at L247) and `SafeSvgFenceBlock` / `MermaidBlockView` preserve internal sanitized `blob:` `<img src="blob:...">` rendering.
   - Proof: `SEC_WEBUI_006.test.tsx` Test `2a` and Playwright screenshots `01-sec-webui-006-{desktop,tablet,mobile}.png` (`blobLinks: 0`).

2. **Restrict `isGateTranscriptUrl` strictly to safe same-origin relative paths**
   - Implementation: [`kanban/web/src/features/activity/SafeMarkdownPreview.tsx`](../../kanban/web/src/features/activity/SafeMarkdownPreview.tsx) (`isGateTranscriptUrl`, L89-L109; `case 'link'`, L320-L340) restricts in-SPA `pushState` links strictly to relative paths starting with `?` or `/` (rejecting `//` and `/\`) verified via `new URL(trimmed, origin)` origin parity and `searchParams.has('gateTranscript')`. External links like `https://evil.example/?gateTranscript=1` render as normal external `<a target="_blank" rel="noopener noreferrer">` links without calling `window.history.pushState`; `//evil.example/?gateTranscript=1` is disarmed.
   - Proof: `SEC_WEBUI_006.test.tsx` Test `1` & `2b` and Playwright DOM assertions (`extGateRel: 'noopener noreferrer'`, `extGateTarget: '_blank'`, `extGateInApp: false`).

3. **Enforce `if (ctx.suppressRawHtml)` BEFORE `<details>` / `<br>` / `<hr>` in `renderBlockNodes`**
   - Implementation: [`kanban/web/src/features/activity/SafeMarkdownPreview.tsx`](../../kanban/web/src/features/activity/SafeMarkdownPreview.tsx) (`renderBlockNodes`, L800-L849) moves `if (ctx.suppressRawHtml) break;` to the top of `case 'html':` before comment, `<br>`, `<hr>`, single-block `<details>`, and multi-block `<details>` handling, while preserving collapsible `<details><summary>...</summary>...</details>` when `suppressRawHtml` is `false`.
   - Proof: `SEC_WEBUI_006.test.tsx` Test `1`, `2c`, `3` and Playwright screenshots `02-sec-webui-006-suppress-{desktop,tablet,mobile}.png` (`snippetDetails: 0`, `validDetails: 1`).

4. **Prevent unclosed inline `<script>`/`<style>` tags from swallowing trailing plain-text nodes**
   - Implementation: [`kanban/web/src/features/activity/SafeMarkdownPreview.tsx`](../../kanban/web/src/features/activity/SafeMarkdownPreview.tsx) (`computeSuppressedHtmlRanges` + `renderInlineNodes`, L150-L207) matches `<script>...</script>` and `<style>...</style>` pairs via stack matching so only text inside matched open/close pairs is suppressed, while standalone unclosed `<script>` or `<style>` tag tokens are suppressed without dropping trailing user text.
   - Proof: `SEC_WEBUI_006.test.tsx` Test `2d`, `3`, `4` and Playwright screenshots `02-sec-webui-006-suppress-{desktop,tablet,mobile}.png` (`snippetText: 'Hello  world (trailing text preserved)'`).

## Verification Summary

- **Unit & Coverage (`docs/qa/KAN-784/unit-test-results.txt`):**
  - 6 test files (`SEC_WEBUI_006.test.tsx`, `SafeMarkdownPreview.test.tsx`, `drawerActivityCoverage.test.tsx`, `gfmAlerts.test.tsx`, `SEC_WEBUI_001.test.tsx`, `SEC_WEBUI_002.test.tsx`), `83 passed (83)`, exit code `0`.
  - `SafeMarkdownPreview.tsx`: `99.69%` Stmts / `97.1%` Branch / `100%` Funcs / `99.67%` Lines.
- **Static & Build Gates (`docs/qa/KAN-784/build-check.txt`):**
  - `pnpm --dir kanban/web typecheck`, `pnpm --dir kanban/web lint`, `pnpm --dir kanban/web check:api`, `pnpm --dir kanban/web build`, and `uv run python -m scripts.check_no_dashes --all` all exited `0`.
- **Visual Proof (`docs/qa/KAN-784/screenshots/`):**
  - 6 annotated Playwright screenshots across Desktop (`1440x900`), Tablet (`1024x768`), and Mobile (`390x844`) visually inspected and verified.
- **Specialist Gate Notes:**
  - `docs/qa/KAN-784/api-specialist-review.md`: `N/A - Pure Frontend Ticket (zero REST/WS/MCP route or schema modifications)`.
  - `docs/qa/KAN-784/ui-specialist-review.md`: Attached and `APPROVED` in `docs/qa/KAN-784/` (`ux-architect` UI specialist gate).
