# KAN-579 Verification Proof Packet

- **Ticket:** `KAN-579` (`[KB-MARKDOWN-GFM-UNIFY-AND-NORMALIZE] Fix Broken Markdown Rendering Across Issues, Comments, Docs & Previews`)
- **Branch:** `feat/KAN-579-gfm-markdown`
- **Worktree:** `/home/adamoutler/.gemini/antigravity-cli/worktrees/9e0717fe-81d4-4260-b1a8-c35c5f951afb/swarm-b-kan579-a48201d9`

## Summary of Changes
1. **Backend (`kanban/content/normalize.py`):**
   - Removed `|<!--` from `HTML_DETECTION_PATTERN` and updated `_classify_input` so Markdown documents containing HTML comments (`<!-- ... -->`), fenced code blocks (` ``` ` / `~~~`), or inline tags are not misclassified as `"html"`.
   - Updated `_process_markdown_segment` and `_process_markdown_line_spans` to preserve GFM autolinks (`<https://...>`, `<http://...>`, `<mailto:...>`) and bare `<` / `>` comparisons (`Latency < 5ms`, `> quote`) without emitting `&lt;` / `&gt;` or `''`, while still running `prune_hidden_dom` + `nh3_clean_html` + `disarm_dangerous_markdown_links` on embedded HTML tags.
   - Added `_try_handle_details_line` and `_sanitize_details_open_tag` in `_normalize_markdown_content` so multi-line `<details><summary>...</summary>...</details>` blocks are preserved intact across lines while hidden-DOM `<details style="display:none">` blocks are pruned completely.
2. **Frontend Primary Renderer (`SafeMarkdownPreview.tsx`, `activity.css`, `IssueSurface.css`):**
   - Replaced the regex/line stub in `SafeMarkdownPreview.tsx` with a `unified` + `remark-parse` + `remark-gfm` MDAST-to-React renderer (zero new npm dependencies, zero `dangerouslySetInnerHTML`, zero inline `style={{...}}`).
   - Supports full GFM: tables with `.safe-md__table-wrap` (`overflow-x: auto`) and `data-align="left|center|right"` CSS attributes, `h1..h6`, `blockquote`, nested `ul`/`ol` and read-only `taskListItem` checkboxes, `mermaid` (`<MermaidBlockView readOnly />`), `svg` (`<SafeSvgFenceBlock />`), `~~~` and backtick fences, `thematicBreak`, `strong`, `emphasis` (`*` & `_`), `delete` (`~~`), `inlineCode`, `link` (GFM autolinks, `isSafeUrl`, `PdfAttachmentCard`, in-app `?gateTranscript=<id>` `pushState`+`popstate` navigation), `image` (`<MediaViewport />`), `break`, and safe `<details><summary>` disclosure blocks.
   - Removed `white-space: pre-wrap` from `.surface__description` in `IssueSurface.css`.
3. **Secondary Frontend Surfaces:**
   - `CustomFieldValue.tsx` (`markdown_snippet`), `StickyPromotePreviewModal.tsx` (Rendered Preview tab), `ReportExportModal.tsx` (MD preview), `OutlineAndVersionsRail.tsx` (version Preview tab + `stripInlineMarkdown`), and `DocMarkdownViewer.tsx` + `DocMarkdownViewer.css` (escaped `\|` & inline-code `` `a | b` `` cells, `data-align`, `h5`/`h6`, nested lists).

## Verification Evidence
- `docs/qa/KAN-579/unit-test-results.txt`: Backend `pytest` (`167 passed`, `normalize.py` 95%, `html_to_gfm.py` 97%, total 96%) + Frontend `vitest` (`7` files / `174 passed`, `97.46%` stmts / `98.32%` lines).
- `docs/qa/KAN-579/build-or-typecheck.txt`: `ruff check`, `ruff format --check`, `mypy`, `check_no_dashes.py --all`, `eslint --max-warnings 0`, and `npm --prefix kanban/web run build` all exited `0`.
- `docs/qa/KAN-579/screenshots/`: 5 zero-mock live Playwright screenshots against local ASGI + PostgreSQL (`FORCE RLS`) (`01-issue-gfm-desktop-light.png`, `02-issue-gfm-desktop-dark.png`, `03-issue-gfm-mobile-light.png`, `04-comment-composer-preview-desktop.png`, `05-docs-center-gfm-desktop.png`), with `0` CSP violations and `0` inline `style` attributes on table cells.
