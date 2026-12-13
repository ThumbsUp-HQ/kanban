# UI/UX Specialist Gate Review - KAN-635 (SEC-PUBSHR-009 / CWE-200)

- **Ticket:** `KAN-635` (`[SEC-PUBSHR-009][MEDIUM] Case-Sensitive Regexes in strip_inline_attachments Bypass show_attachments=False Scrubbing`, CWE-200)
- **Evaluated Commit:** `196f106ebeeb33be0126422372e051ce074e4815` (`main`)
- **Specialist Role:** `ux-architect` (Native Read-Only Custom Subagent - API + UI Dual Specialist Gate)
- **UI Asset / Layout Mutation Scope:** None (Backend public-share Markdown scrubbing only; zero `kanban/web/` files modified)
- **Verdict:** **APPROVED**

---

## 1. Artifacts Inspected Directly From Disk

1. `kanban/services/public_share_service.py` (lines 1-2888; specifically inline attachment regexes and linear-time scrubbers at lines 187-238 and 352-583, plus `_format_public_markdown` call sites across all public share endpoints at lines 1420, 1596, 1774, 2172, 2243, 2254, 2294, and 2498)
2. `kanban/api/v1/public_shares.py` (lines 1-797) and `kanban/api/v1/schemas/public_share.py` (lines 1-724)
3. `kanban/tests/api/test_sec_pubshr_009.py` (lines 1-774)
4. `docs/qa/KAN-635/git-diff.patch` (lines 560-876 covering `kanban/services/public_share_service.py`)
5. `docs/qa/KAN-635/contract-sample.json` (lines 1-27)

---

## 2. Frontend/UX Consumption & Public Share Markdown Rendering Compatibility

### 2.1 Clean Rendering Across All `/share/:token` Surfaces When `show_attachments=False`
Every public share Markdown field consumed by the `/share/:token` frontend passes through `_format_public_markdown(markdown, policy)` (`kanban/services/public_share_service.py` lines 578-583):
- Project manifest description (`GET /api/v1/public/shares/{token}` -> `project.description_markdown`, line 1420)
- Issue list and issue detail descriptions (`GET /api/v1/public/shares/{token}/issues` and `/issues/{issue_key}` -> `description_markdown`, line 1596)
- Issue comments (`GET /api/v1/public/shares/{token}/issues/{issue_key}/comments` -> `body_markdown`, line 1774)
- Project modules (`GET /api/v1/public/shares/{token}/modules` -> `description_markdown`, line 2172)
- Project docs and nested pages (`GET /api/v1/public/shares/{token}/docs` -> `body_markdown` and `pages[].body_markdown`, lines 2243, 2254)
- Project stickies (`GET /api/v1/public/shares/{token}/stickies` -> `body_markdown`, line 2294)
- Saved view summaries (`GET /api/v1/public/shares/{token}/views` -> `summary_markdown`, line 2498)

Prior to commit `196f106ebeeb33be0126422372e051ce074e4815`, uppercase/mixed-case schemes and paths (`ATTACHMENT://ATT_<uuid>`, `/API/V1/ATTACHMENTS/<uuid>`), percent-encoded paths (`/api/v1/%61ttachments/<uuid>`), dot-segment/multi-slash paths, and HTML anchor/media attributes (`<a href>`, `<img srcset>`, `<source>`, `<video>`, `<audio>`, `<iframe>`, `<embed>`, `<track>`, `<object data>`, `<image xlink:href>`) bypassed `strip_inline_attachments`. Because `GET /api/v1/public/shares/{token}/attachments/{attachment_id}` enforces `404 Not Found` whenever `show_attachments=False` (`get_public_attachment_or_404`, lines 2871-2872), any leaked inline URI not only disclosed internal attachment UUIDs (CWE-200) but also degraded `/share/:token` UX with broken-image icons, failed media embeds, and dead 404 download links.

With commit `196f106ebeeb33be0126422372e051ce074e4815`:
1. **Canonical URI Normalization (`_is_attachment_uri`, lines 352-378):** Strips ASCII control characters, unescapes HTML entities, runs up to 3 bounded percent-decode passes (`_MAX_PERCENT_DECODE_PASSES = 3`), collapses multi-slashes, normalizes POSIX dot-segments (`posixpath.normpath`), and matches `_RE_NORMALIZED_ATTACHMENT_URI` case-insensitively (`re.IGNORECASE`, lines 215-222). All legacy regexes (`_RE_MD_ATTACHMENT_IMAGE`, `_RE_MD_ATTACHMENT_LINK`, `_RE_HTML_ATTACHMENT_TAG`, `_RE_BARE_ATTACHMENT_URI`, lines 195-210) also carry `re.IGNORECASE` and optional `(?:att_)?` prefixes.
2. **Zero Broken Images & Readable Unwrapped Link Prose (`_strip_markdown_attachment_links`, lines 460-499):**
   - Markdown images targeting attachments (`![alt](...)`) are removed completely (`tail[:open_idx - 1]`, line 495), preventing broken-image placeholders and stray alt fragments.
   - Markdown links targeting attachments (`[Report](...)`) unwrap cleanly to their visible label (`"Report"`, `tail[:open_idx] + tail[open_idx + 1:]`, line 495), preserving natural prose readability without dead 404 anchors (`docs/qa/KAN-635/contract-sample.json` lines 14-21).
   - Nested Markdown badge links (`[![badge](https://example.com/b.svg)](/api/v1/%61ttachments/<uuid>)`) unwrap the disallowed attachment link while retaining the valid external badge image (`kanban/tests/api/test_sec_pubshr_009.py` lines 604-615).
3. **HTML Media Removal & Balanced Anchor Unwrapping (`_strip_html_attachment_tags`, lines 521-553):**
   - Attachment-referencing `<img src/srcset>`, `<source src/srcset>`, `<video>`, `<audio>`, `<iframe>`, `<embed>`, `<track>`, `<object data>`, `<area>`, `<link>`, and `<image xlink:href>` elements are removed cleanly so zero broken media containers render.
   - Attachment-referencing `<a href="...">AnchorLabel</a>` tags unwrap both the opening `<a ...>` and matching closing `</a>` via `a_stack` (lines 527-545), preserving inner text and nested inline markup (`<b>BoldInside</b>`) while leaving external `<a href="https://...">` links and external `<img>` tags untouched (`docs/qa/KAN-635/contract-sample.json` lines 22-25; `kanban/tests/api/test_sec_pubshr_009.py` lines 97-127, 488-602).
4. **Punctuation-Preserving Bare URI Scrubbing (`_strip_bare_attachment_uris`, lines 555-566):**
   - Bare attachment URIs, autolinks, and reference-link definitions are stripped while retaining trailing sentence punctuation (`.,;:!?`, lines 560-564), Unicode/emoji content, CRLF/LF parity, protocol-relative external links (`//cdn.example.com/...`), internal app routes (`/projects/ROAD/issues/ROAD-1`), and literal percentages in prose (`"100% done"`, `kanban/tests/api/test_sec_pubshr_009.py` lines 107-109, 123-125, 623-649).

### 2.2 100% Preservation When `show_attachments=True` & Sub-500ms Linear Latency
- **Authorized Inline Attachments Preserved (`show_attachments=True`):** `_format_public_markdown` (`kanban/services/public_share_service.py` lines 578-583) bypasses `strip_inline_attachments` completely when `policy.show_attachments` is `True`, returning all Markdown and inline attachment URIs byte-for-byte unchanged while `GET /api/v1/public/shares/{token}/attachments/{attachment_id}` serves the attachment blob (`docs/qa/KAN-635/contract-sample.json` lines 6-9; `kanban/tests/api/test_sec_pubshr_009.py` lines 112-114, 384-392).
- **O(N) Linear-Time UI Responsiveness:** Bounded scanner windows (`_MD_LINK_LOOKBACK_LIMIT = 2048`, `_MD_LINK_TARGET_LIMIT = 4096`, 4096-char HTML attribute cap in `_RE_HTML_TAG_TOKEN`, and possessive scheme matching in `_RE_BARE_CANDIDATE_URI`) process 180 KB and 50,000-token adversarial Markdown inputs in `< 0.5s` (`kanban/tests/api/test_sec_pubshr_009.py` lines 656-675), preventing ReDoS stalls on public share page loads.

---

## 3. Wire JSON DTO & Header Contract Compatibility

- All Pydantic v2 public share wire schemas in `kanban/api/v1/schemas/public_share.py` (lines 309-724, enforcing `ConfigDict(extra="forbid")`) are 100% unmodified: `PublicShareManifestResponse`, `PublicShareIssueListResponse`, `PublicShareIssueSummary`, `PublicShareCommentListResponse`, `PublicShareModuleListResponse`, `PublicShareDocListResponse`, `PublicShareStickyListResponse`, and `PublicShareSavedViewListResponse` retain identical JSON field names, types, and nullability.
- Mandatory `PUBLIC_SHARE_HEADERS` (`Referrer-Policy: no-referrer`, `Cache-Control: no-store, max-age=0`, `X-Robots-Tag: noindex, nofollow, noarchive` at `kanban/services/public_share_service.py` lines 138-142) and 25.0ms `timing_floor` equalization on `PublicShareRoute` (`kanban/api/v1/public_shares.py` lines 221-243, 446-793) remain unchanged.

---

## 4. UI Component, Styling & Accessibility Non-Regression Check

- Commit `196f106ebeeb33be0126422372e051ce074e4815` modifies only backend Python service logic (`kanban/services/public_share_service.py`) and backend regression tests (`kanban/tests/api/test_sec_pubshr_009.py`).
- Zero frontend React/TypeScript components, CSS stylesheets, design tokens, theme variables, ARIA attributes, or static SPA assets under `kanban/web/` were modified.
- Zero UI component, layout, theme, or CSP regressions exist (`visual_screenshots`: N/A for this backend Markdown-scrubbing hardening fix).

---

## 5. Gate Verdict

**APPROVED** - Commit `196f106ebeeb33be0126422372e051ce074e4815` closes `SEC-PUBSHR-009` (`CWE-200`) completely across all seven public-share Markdown surfaces, eliminates broken image/media embeds and dead attachment links when `show_attachments=False`, preserves 100% of authorized inline attachments when `show_attachments=True`, maintains linear-time `O(N)` rendering performance and exact wire JSON DTO contracts, and introduces zero UI regressions.
