# API & Security Specialist Review - KAN-579

- **Ticket:** `KAN-579` (`[KB-MARKDOWN-GFM-UNIFY-AND-NORMALIZE] Fix Broken Markdown Rendering Across Issues, Comments, Docs & Previews`)
- **Reviewer:** `api-spec-2` (API & Security Specialist)
- **Worktree:** `/home/adamoutler/.gemini/antigravity-cli/worktrees/9e0717fe-81d4-4260-b1a8-c35c5f951afb/swarm-b-kan579-a48201d9`
- **Branch:** `feat/KAN-579-gfm-markdown`
- **Commit SHA:** `db969df8a5bbc6ba0dd294ed40623c25a0f5672c`
- **Verdict:** **APPROVED**

## Scope Audited

Backend normalization and security sanitization changes in `kanban/content/normalize.py` and `kanban/tests/content/test_normalize_markdown.py`, plus cross-layer XSS/CSP/URL-allowlist alignment with `kanban/web/src/features/activity/SafeMarkdownPreview.tsx`:

1. **Input Classification (`_classify_input` in `kanban/content/normalize.py`):**
   - Removed unconditional `<!--` matching from `HTML_DETECTION_PATTERN` so Markdown documents with HTML comments (`<!-- markdownlint-disable ... -->`) are not misclassified as raw HTML.
   - Added `HTML_ROOT_START_PATTERN` and `MD_BLOCK_PATTERN` so Markdown block documents containing inline HTML tags are classified as `"markdown"` while still passing non-code segments through `prune_hidden_dom` + `nh3_clean_html`.
2. **GFM Autolinks, Bare Comparisons, Blockquotes & Multi-Line `<details>` (`_process_markdown_segment`, `_process_markdown_line_spans`, `_try_handle_details_line`):**
   - Masks only `https?://` and `mailto:` GFM autolinks (`GFM_AUTOLINK_RE`) using collision-free sentinels (`_make_unique_sentinel`), leaving dangerous schemes such as `<javascript:alert(1)>` unmasked for `nh3_clean_html` stripping and `disarm_dangerous_markdown_links`.
   - Masks bare `<` operators (`BARE_LT_RE`) before `prune_hidden_dom` + `nh3_clean_html` so `< 5ms` does not become `&lt; 5ms`. Verified `<<!--x-->img src=x onerror=alert(1)>` and `<<!--x-->script>alert(1)</script>` cannot re-assemble an active HTML tag (`nh3_clean_html` escapes trailing `>` to `&gt;`), and `SafeMarkdownPreview.tsx` uses zero `dangerouslySetInnerHTML` with `isSafeUrl()` scheme filtering.
   - Preserves leading blockquote `>` prefixes in `_process_markdown_line_spans` and code fences (` ``` ` / `~~~`) via `_update_fence_state`.
   - Handles `<details>` / `<summary>` / `</details>` across lines via `_MdNormState` and `_try_handle_details_line`, pruning hidden `<details style="display:none">` blocks completely and sanitizing `<details ...>` attributes via `nh3_clean_html`.
3. **Unicode & Secret/Security Invariants:**
   - Verified `normalize_to_markdown("a\ud800b")` raises `ContentNormalizeError: INVALID_UTF8_SURROGATE`.
   - No new REST routes, DB migrations, RLS policies, or OpenAPI schema changes were introduced; existing API/OpenAPI/RLS invariants remain intact.

## Verification Results

- **Backend Pytest + Coverage (`uv run pytest kanban/tests/content/`):** `168 passed` (`kanban/content/normalize.py`: `95%`, `kanban/content/html_to_gfm.py`: `97%`, combined `96%`; re-verified directly in worktree: `168 passed`).
- **Lint & Typecheck:** `uv run ruff check` (`All checks passed!`), `uv run ruff format --check` (`3 files already formatted`), `uv run mypy kanban/content/normalize.py` (`Success: no issues found in 1 source file`).
- **Hygiene:** `check_no_dashes.py --all` passed with exit code `0`.

## Round 2 Re-Audit (RC1 fixes, cc2a12f4..a8928169)

- **Bare `>` preservation (`_mask_bare_angles`, `HTML_TOKEN_RE`):** `<b>Throughput</b> > 10k req/s` and `<!-- note --> x > 0 and y < 10` no longer produce `&gt;`.
- **Tag re-formation XSS guard:** the loop (max 5 passes, then a final `nh3_clean_html`) re-sanitizes whenever a masked `<` re-forms a tag after comment removal. Independently fuzzed: `<<!--x-->img src=x onerror=alert(1)>` -> `<img>`; `<<!--a--><!--b-->script>alert(1)</script>` -> empty; `<<!--x-->a href=javascript:alert(1)>click</a>` -> `<a>click</a>`; `<<!--x-->iframe src=//evil>` -> empty; six-deep nested `<<!--n-->` chain -> inert `<<<<<<img>`. No attributes or executable tags survive.
- **Same-line `<details><summary>` opening (`_open_details_line`, `DETAILS_OPEN_LINE_RE`):** multi-line block preserved intact; hidden `<details style="display:none">` with same-line summary is pruned completely (`SECRET` body absent).
- **Verification:** `uv run pytest kanban/tests/content/` -> `168 passed` (`normalize.py` 95%, `html_to_gfm.py` 97%, total 96%); `ruff check` and `mypy` clean; `check_no_dashes.py --all` exit 0. No API, migration, or RLS changes in the delta.

## Round 3 Delta (a8928169..db969df8)

- Frontend only (`custom-fields.css`, `SafeMarkdownPreview.test.tsx`). Zero Python, migration, RLS, or OpenAPI changes, so all Round 2 backend findings (168 passed, sanitizer fuzz) stand unchanged.
