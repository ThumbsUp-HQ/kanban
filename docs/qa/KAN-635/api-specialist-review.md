# API Specialist Gate Review: KAN-635 (SEC-PUBSHR-009 / CWE-200)

- **Ticket:** `KAN-635` (`[SEC-PUBSHR-009][MEDIUM] Case-Sensitive Regexes in strip_inline_attachments Bypass show_attachments=False Scrubbing`)
- **Vulnerability Class:** `CWE-200` (Exposure of Sensitive Information to an Unauthorized Actor)
- **Evaluated Commit:** `196f106ebeeb33be0126422372e051ce074e4815` (merged on `main`)
- **Surfaces Under Review:** `kanban/services/public_share_service.py` and unauthenticated `GET /api/v1/public/shares/{token}/*` endpoints (`kanban/api/v1/public_shares.py`)
- **Specialist Role:** `backend-architect` (API & Security Architecture Gate)
- **Verdict:** `APPROVED`

---

## 1. Executive Summary

Commit `196f106ebeeb33be0126422372e051ce074e4815` closes `SEC-PUBSHR-009` (`CWE-200`) fail-closed across all public share Markdown surfaces. Prior to this commit, `strip_inline_attachments` in `kanban/services/public_share_service.py` relied on case-sensitive regexes for Markdown images, Markdown links, and bare attachment URIs, and restricted HTML scrubbing to `<img src="...">`. As a result, uppercase/mixed-case schemes and paths (`ATTACHMENT://ATT_<uuid>`, `/API/V1/ATTACHMENTS/<uuid>`), percent-encoded path segments (`/api/v1/%61ttachments/<uuid>`), dot-segment or multi-slash paths (`/api/v1/./foo/../attachments/<uuid>`, `/api/v1//attachments/<uuid>`), HTML character entities (`&#x2f;`), and HTML anchor/media tags (`<a href>`, `<source src/srcset>`, `<video>`, `<audio>`, `<iframe>`, `<embed>`, `<track>`, `<object data>`, `<area>`, `<link>`, `<image xlink:href>`) bypassed `show_attachments=False` scrubbing and leaked internal attachment UUIDs and paths to unauthenticated viewers.

The remediation replaces naive single-pass regex substitution with a canonical URI normalizer (`_is_attachment_uri`, `kanban/services/public_share_service.py:352-379`) paired with a bounded three-stage `O(N)` linear-time scrubbing pipeline (`_strip_markdown_attachment_links`, `_strip_html_attachment_tags`, `_strip_bare_attachment_uris`, `kanban/services/public_share_service.py:460-576`), while adding `re.IGNORECASE` and `(?:att_)?` coverage to all module-level attachment regex constants (`kanban/services/public_share_service.py:195-210`). All `63` security, API, and RLS tests pass in `9.38s` with `100%` statement and branch coverage across all modified lines (`188-237` and `352-583`) and zero wire-contract regressions.

---

## 2. Forensic Security, Complexity & Normalization Audit

### 2.1 Fail-Closed Closure of `SEC-PUBSHR-009` (`CWE-200`)

1. **Canonical Attachment URI Normalization (`kanban/services/public_share_service.py:188-222, 352-379`):**
   - `_is_attachment_uri(raw_uri)` decodes HTML character entities (`html.unescape`), strips ASCII control characters (`[\x00-\x1f\x7f]`, `_RE_ASCII_CTRL`) before and after percent-decoding, and performs up to `_MAX_PERCENT_DECODE_PASSES = 3` bounded passes of `urllib.parse.unquote` (`kanban/services/public_share_service.py:354-364`), defeating single (`%61`), double (`%2561`), and triple (`%252561`) percent-encoding and control-byte injection (`attach\tment://`).
   - Splits query/fragment suffixes (`?`, `#`) prior to path canonicalization (`kanban/services/public_share_service.py:366-368`):
     - `attachment://` URIs match case-insensitively against `_RE_NORMALIZED_ATTACHMENT_URI` (`^attachment://(?:att_)?[0-9a-z_-]{3,128}(?:[/?#].*)?$`, `re.IGNORECASE`, `kanban/services/public_share_service.py:215-222, 370-371`).
     - Relative `/` paths exclude protocol-relative external origins (`//cdn.example.com/...`) while collapsing multi-slash prefixes (including `///api/v1/attachments/...` and `/api/v1//attachments/...`) via `_RE_MULTI_SLASH` and resolving dot-segments via `posixpath.normpath` before matching `^/api/v1/attachments/(?:att_)?[0-9a-z_.-]{3,128}(?:[/?#].*)?$` (`re.IGNORECASE`, `kanban/services/public_share_service.py:373-376`).
   - Covers all persisted `URI-02` forms defined in `kanban/storage_contracts.py:291-311` (`attachment://att_<uuid>`, `attachment://<uuid>`, `/api/v1/attachments/<uuid>`, plus `/api/v1/attachments/att_<uuid>` and `/content` suffixes).
   - Module-level compiled patterns `_RE_MD_ATTACHMENT_IMAGE`, `_RE_MD_ATTACHMENT_LINK`, `_RE_HTML_ATTACHMENT_TAG`, and `_RE_BARE_ATTACHMENT_URI` (`kanban/services/public_share_service.py:195-210`) all enforce `re.IGNORECASE` and optional `(?:att_)?` prefixes.

2. **Markdown Image, Link, Nested Badge, Reference-Link & Autolink Scrubbing (`kanban/services/public_share_service.py:381-499`):**
   - `_extract_markdown_link_url` (`kanban/services/public_share_service.py:381-394`) extracts destinations from standard targets, titled targets (`"PDF"`, `'Title'`), and `<angle-bracket>` destinations.
   - `_strip_markdown_attachment_links` (`kanban/services/public_share_service.py:460-499`) handles balanced parentheses inside query strings (`_find_closing_paren`, `kanban/services/public_share_service.py:396-420`), backslash-escaped brackets and `!` prefixes (`_is_unescaped_char`, `_find_opening_bracket`, `kanban/services/public_share_service.py:422-458`), and nested Markdown constructs (`[![badge](https://example.com/b.svg)](/api/v1/%61ttachments/<id>)` unwraps the attachment link while keeping the safe external badge image, and `[![pic](ATTACHMENT://att_1)](/api/v1/%61ttachments/2)` strips both).
   - Markdown images (`![alt](...)`) targeting attachments are removed completely; Markdown links (`[label](...)`) unwrap cleanly to `label`.

3. **HTML Anchor Unwrapping & Media/Source Tag Removal (`kanban/services/public_share_service.py:188-190, 223-229, 501-553`):**
   - Inspects `<a|img|source|video|audio|iframe|embed|track|object|area|link|image>` tags (`_RE_HTML_TAG_TOKEN`, `re.IGNORECASE`) across double-quoted, single-quoted, and unquoted attributes (`_RE_HTML_ATTR`).
   - Evaluates `_ATTACHMENT_URL_ATTRS` (`src`, `href`, `poster`, `data`, `data-src`, `xlink:href`) and every comma-separated descriptor in `srcset` (`_html_tag_has_attachment_uri`, `kanban/services/public_share_service.py:501-519`).
   - Unwraps `<a ...>...</a>` anchors via `a_stack` (`kanban/services/public_share_service.py:527, 534-545`), preserving inner visible text/markup while removing opening and closing anchor tags; removes non-anchor media/embed/source tags completely.

4. **Bare URI Scrubbing with Prose Punctuation Preservation (`kanban/services/public_share_service.py:230-237, 555-566`):**
   - `_strip_bare_attachment_uris` matches bare scheme URIs (including percent-encoded schemes like `%61ttachment://att_<id>`, autolinks `<ATTACHMENT://...>`, and reference definitions `[r1]: /api/v1/%61ttachments/<id>`) and bare relative `/...` paths, stripping trailing sentence punctuation (`.,;:!?`) before URI evaluation and restoring trailing punctuation afterward.

### 2.2 `O(N)` Linear-Time Complexity & Zero-ReDoS Verification

- **Bounded Markdown Cursor Scanner:** `_strip_markdown_attachment_links` advances monotonically via `text.find("](", cursor)` with hard per-candidate lookahead (`_MD_LINK_TARGET_LIMIT = 4096`) and lookbehind (`_MD_LINK_LOOKBACK_LIMIT = 2048`) caps, plus chunked `flushed` buffer rotation (`len(tail) > _MD_LINK_TARGET_LIMIT * 2`, `kanban/services/public_share_service.py:476-478`) avoiding `O(N^2)` string reallocation.
- **Backtracking-Free HTML & Bare-URI Tokenizers:**
  - `_RE_HTML_TAG_TOKEN` bounds tag attribute bodies to `[^<>]{0,4096}` (`kanban/services/public_share_service.py:224`), preventing cross-tag backtracking on malformed/unclosed tags (`'<img alt="x" ' * 10_000`).
  - `_RE_BARE_CANDIDATE_URI` uses a Python 3.11+ possessive quantifier `(?:[a-z0-9%]{1,36}+)://[^\s<>"')\]`]+` and negative lookbehinds (`kanban/services/public_share_service.py:231-236`), preventing polynomial backtracking on repeated percent tokens (`"a%61" * 20_000`).
- **Empirical Adversarial Verification (`kanban/tests/api/test_sec_pubshr_009.py:656-675`):** Verified `< 0.5s` execution across `50,000` unmatched `![` tokens, `20,000` nested `![x` prefixes, `20,000` `[x](` links, `20,000` `<a>` tags, `10,000` unclosed `<img` tags, `20,000` `a%61` sequences, and `180,000`-byte payloads.

### 2.3 Complete Endpoint Coverage Across Public Share API

Verified that `_format_public_markdown(..., policy)` (`kanban/services/public_share_service.py:578-582`) guards every public Markdown field across all `GET /api/v1/public/shares/{token}/*` routes (`kanban/api/v1/public_shares.py:446-750`):
- Manifest project description (`build_public_manifest`, `kanban/services/public_share_service.py:1420`)
- Issue list & single issue detail (`_hydrate_public_issues`, `kanban/services/public_share_service.py:1596`)
- Issue comments (`list_public_issue_comments`, `kanban/services/public_share_service.py:1774`)
- Project modules (`list_public_modules`, `kanban/services/public_share_service.py:2172`)
- Project docs and nested pages (`list_public_docs`, `kanban/services/public_share_service.py:2243, 2254`)
- Project stickies (`list_public_stickies`, `kanban/services/public_share_service.py:2294`)
- Project saved views (`list_public_views`, `kanban/services/public_share_service.py:2498`)
- Binary attachment download route (`get_public_attachment_or_404`, `kanban/services/public_share_service.py:2871-2872`, returning anti-enumeration HTTP `404` with `PUBLIC_SHARE_HEADERS` when `show_attachments=False`)

---

## 3. Wire Contract Stability & Non-Regression Audit

Verified against `kanban/api/v1/public_shares.py`, `docs/qa/KAN-635/contract-sample.json:1-27`, and `kanban/tests/api/test_sec_pubshr_009.py:97-422`:

1. **100% DTO & Header Stability:** No Pydantic request/response schemas, route paths, status codes, rate-limit policies, `25.0ms` timing floors, or `PUBLIC_SHARE_HEADERS` (`Referrer-Policy: no-referrer`, `Cache-Control: no-store, max-age=0`, `X-Robots-Tag: noindex, nofollow, noarchive`) were altered.
2. **`show_attachments=True` Non-Regression (`kanban/services/public_share_service.py:578-582`):** When `policy.show_attachments` is `True`, `_format_public_markdown` returns `markdown` verbatim without mutation, and `GET /api/v1/public/shares/{token}/attachments/{attachment_id}` continues serving active referenced attachments with `Content-Security-Policy: default-src 'none'; sandbox` (`kanban/tests/api/test_sec_pubshr_009.py:385-391`).
3. **Non-Attachment Content Preservation (`show_attachments=False`):** External `https://` images and links, relative application links (`/projects/ROAD/issues/ROAD-1`), protocol-relative links (`//cdn.example.com/asset.js`), external HTML `<img>`/`<a>` elements, paths normalizing outside `/api/v1/attachments/`, percentage prose (`100% done`), CRLF/LF line endings, and Unicode text are preserved verbatim (`kanban/tests/api/test_sec_pubshr_009.py:97-126, 623-649, 709-752`).
4. **Fail-Closed Policy Default:** `parse_metadata_policy(None)` defaults `show_attachments` to `False` (`kanban/services/public_share_service.py:348`, verified at `kanban/tests/api/test_sec_pubshr_009.py:625-626`).

---

## 4. Test Evidence & Coverage Verification

Verified directly from `kanban/tests/api/test_sec_pubshr_009.py` (`774` lines) and `docs/qa/KAN-635/unit-test-results.txt` (`82` lines):

- **Execution Result:** `63 passed in 9.38s` (`EXIT_CODE=0`, `0` failures, `0` errors, `0` skipped):
  - `kanban/tests/api/test_sec_pubshr_009.py`: `53 passed`
    - `test_sec_pubshr_009_happy_path_preserves_non_attachment_and_enabled_policy` (`1 passed`)
    - `test_sec_pubshr_009_api_happy_path_and_scrubbing_across_all_surfaces` (`1 passed` - end-to-end ASGI + PostgreSQL RLS verification across all `8` content routes plus `/attachments/{id}` for both `show_attachments=True` and `show_attachments=False`)
    - `test_sec_pubshr_009_regexes_enforce_ignorecase_flag` (`1 passed`)
    - `test_sec_pubshr_009_case_and_percent_encoded_bypasses_stripped` (`26 passed` parametrized vectors)
    - `test_sec_pubshr_009_html_anchor_and_source_attributes_stripped` (`19 passed` parametrized HTML element/attribute vectors)
    - `test_sec_pubshr_009_nested_markdown_badges_and_links` (`1 passed`)
    - `test_sec_pubshr_009_mode_policy_defaults_and_encoding_parity` (`1 passed`)
    - `test_sec_pubshr_009_linear_redos_bounds_on_adversarial_inputs` (`1 passed` - `8` adversarial workloads `< 0.5s` each)
    - `test_sec_pubshr_009_boundary_and_helper_edge_cases` (`1 passed`)
    - `test_sec_pubshr_009_concurrent_stripping_isolation` (`1 passed` - `50` concurrent tasks)
  - `kanban/tests/api/test_public_shares_api.py`: `3 passed` (admin governance AAL2 lifecycle, policy toggles, rate limits, and attachment containment non-regression)
  - `kanban/tests/security/test_public_shares_rls_and_scrubbing.py`: `7 passed` (`CRYP-04` AAD roundtrip, token log scrubbing, `FORCE RLS` isolation, `SECURITY DEFINER` resolver, DB check constraints, and history sanitizer non-regression)
- **Coverage:** Every modified statement and branch in `kanban/services/public_share_service.py` (`lines 188-237` and `lines 352-583`) achieved **`100%` statement and branch coverage** (`0` missed lines or branches in the `283..686` range; `92%` single-run whole-module coverage across the full `2,888`-line service file).

---

## 5. Gate Decision

- **Status:** `APPROVED`
- **Blocking Findings:** None (`0` open issues).
- **Sign-Off:** Commit `196f106ebeeb33be0126422372e051ce074e4815` closes `SEC-PUBSHR-009` (`CWE-200`) fail-closed with `O(N)` linear-time execution, `100%` touched-code test coverage, and zero wire-contract regressions.
