# KAN-579 Verification Proof Packet (Round 2 - All 6 RC1 Items Resolved)

- **Ticket:** `KAN-579` (`[KB-MARKDOWN-GFM-UNIFY-AND-NORMALIZE] Fix Broken Markdown Rendering Across Issues, Comments, Docs & Previews`)
- **Branch:** `feat/KAN-579-gfm-markdown`
- **Worktree:** `/home/adamoutler/.gemini/antigravity-cli/worktrees/9e0717fe-81d4-4260-b1a8-c35c5f951afb/swarm-b-kan579-a48201d9`

## Summary of Changes & RC1 Resolutions
1. **`CustomFieldValue.tsx` (`markdown_snippet`) + `SafeMarkdownPreview.tsx` (`disableMedia` & `suppressRawHtml`):**
   - Removed the destructive `.replace(/<[^>]+>/g, '')` regex from `CustomFieldValue.tsx` so `<https://...>` autolinks and `Latency < 5ms and throughput > 10k` render intact.
   - Added `disableMedia?: boolean` and `suppressRawHtml?: boolean` to `SafeMarkdownPreview.tsx` to suppress images, SVG/Mermaid blocks, and raw HTML (`<script>`, `<style>`, `<img onerror=...>`) cleanly at the MDAST level.
   - Added Vitest unit tests in `CustomFieldValue.test.tsx` proving autolinks and `< / >` comparisons render while `<script>` and images are suppressed.
2. **Backend `kanban/content/normalize.py` (`&gt;` Preservation, Tag Re-formation Guard & Same-Line `<details><summary>`):**
   - Added `_mask_bare_angles` in `_process_markdown_segment` to preserve bare `<` and `>` outside HTML tags/comments (e.g., `<b>Throughput</b> > 10k req/s`, `<!-- note --> x > 0`) without `&lt;` / `&gt;` corruption, paired with a bounded re-formation loop so `<<!--x-->img src=x onerror=alert(1)>` and `<<<script>alert(1)</script>>` can never re-form an unsanitized HTML tag after comment stripping.
   - Updated `DETAILS_OPEN_LINE_RE` and `_open_details_line` / `_try_handle_details_line` to handle `<details><summary>Title</summary>` on the opening line of a multi-line `<details>` block without prematurely auto-closing `<details></details>`, while still pruning hidden-DOM `<details style="display:none">` and hidden `<summary>` blocks.
   - Added `test_kan579_bare_gt_with_html_and_reformed_tag_xss_guard` in `kanban/tests/content/test_normalize_markdown.py`.
3. **Styled Secondary Preview Controls (`StickiesGrid.css` & `DocsWorkspaceView.css`):**
   - Added theme-token CSS rules (zero raw hex, `cssTokensAudit.test.ts` compliant) in `StickiesGrid.css` for `.sticky-promote-modal__label-row`, `.sticky-promote-modal__mode-tabs`, `.sticky-promote-modal__mode-tab`, `.sticky-promote-modal__mode-tab--active`, and `.sticky-promote-modal__rendered-preview`.
   - Added theme-token CSS rules in `DocsWorkspaceView.css` for `.docs-version-preview__rendered` (`max-height`, `overflow-y: auto`, surface background, border, padding).
4. **Light-Theme Inline Code Contrast (`activity.css`):**
   - Replaced hardcoded `rgba(255, 255, 255, 0.08)` on `.safe-md__inline-code` with `background: var(--bg-hover); color: var(--fg-primary); border: 1px solid var(--border-subtle);` (`tokens.css` first `:root` block untouched at 16 declarations).
5. **`SafeSvgFenceBlock` Single Blob Lifecycle (`SafeMarkdownPreview.tsx`):**
   - Replaced the duplicate `useMemo` + async microtask `useEffect` in `SafeSvgFenceBlock` with a single `useLayoutEffect` managing one `blob:` URL with deterministic `next.revoke()` cleanup and zero React `act(...)` stderr warnings in Vitest.
6. **Complete Zero-Mock Live Playwright Visual Proof Suite (`docs/qa/KAN-579/screenshots/`):**
   - `01-issue-gfm-desktop-light.png` (`1440x900` Light: crisp `.safe-md__inline-code` pills, GFM table with `data-align`, `<https://...>` autolink, `< 5ms`, `> 10k req/s`, task lists, nested list, and `<details><summary>`).
   - `02-issue-gfm-desktop-dark.png` (`1440x900` Dark).
   - `03-issue-gfm-mobile-light.png` (`390x844` Mobile).
   - `04-comment-composer-write-desktop.png` (`1440x900` `CommentComposer` Write mode).
   - `05-comment-composer-preview-desktop.png` (`1440x900` `CommentComposer` active Preview mode via `[data-testid="comment-tool-raw"]` showing `[data-testid="comment-preview"]` GFM table & task list).
   - `06-custom-field-markdown-snippet-desktop.png` (`1440x900` Custom Field `markdown_snippet` rendering `<https://example.com/sla>`, `Latency < 5ms`, `throughput > 10k req/s`, and GFM table).
   - `07-sticky-promote-preview-desktop.png` (`1440x900` `StickyPromotePreviewModal` with styled `Rendered Preview` tab active).
   - `08-docs-center-gfm-table-desktop.png` (`1440x900` `DocsCenterPage` GFM table + inline-code pills via `DocMarkdownViewer`).
   - `09-docs-version-preview-gfm-desktop.png` (`1440x900` Project Docs GFM table with `` `a \| b` ``, `Escaped \| Pipe`, alignments, `h5`/`h6`, and `OutlineAndVersionsRail` `v1 Preview` rendered pane).
