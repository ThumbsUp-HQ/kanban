## Turn-1 Primary Source Files

Inspect these primary non-`docs/qa/` files directly via `repo_read_file` on Turn 1:

| File | Exact HEAD Line Range | Role |
| :--- | :--- | :--- |
| `kanban/services/public_share_service.py` | `L187-L238`, `L351-L583` | Primary Source |
| `kanban/tests/api/test_sec_pubshr_009.py` | `L1-L774` | Feature Test |

---

# Verification Proof Packet: KAN-635 (SEC-PUBSHR-009)

- **Ticket:** KAN-635 (`SEC-PUBSHR-009`, Medium, `CWE-200`)
- **Branch:** `fix/KAN-635-sec`
- **UI / API Scope:** Non-UI API/service scope only (zero frontend component, layout, or stylesheet changes). Specialist reviews (`docs/qa/KAN-635/api-specialist-review.md` and `docs/qa/KAN-635/ui-specialist-review.md`) are attached and `APPROVED` in `docs/qa/KAN-635/`. Visual screenshots: `N/A - Non-UI Service/API Ticket`.

## Requirement-to-Implementation Mapping

1. **Add `re.IGNORECASE` to `_RE_MD_ATTACHMENT_IMAGE`, `_RE_MD_ATTACHMENT_LINK`, and `_RE_BARE_ATTACHMENT_URI` (`kanban/services/public_share_service.py` `L195-L210`):**
   - Added `re.IGNORECASE` to `_RE_MD_ATTACHMENT_IMAGE`, `_RE_MD_ATTACHMENT_LINK`, and `_RE_BARE_ATTACHMENT_URI` (matching `_RE_HTML_ATTACHMENT_TAG`), and extended `_RE_HTML_ATTACHMENT_TAG` to cover HTML media/source/anchor elements and attributes.
   - Verified in `kanban/tests/api/test_sec_pubshr_009.py::test_sec_pubshr_009_regexes_enforce_ignorecase_flag`.

2. **Normalize and match percent-encoded `/api/v1/attachments/` paths, `attachment://` URIs, and HTML anchor/source attributes (`kanban/services/public_share_service.py` `L212-L237`, `L351-L575`):**
   - `_is_attachment_uri` (`L351-L377`) decodes HTML character references (`html.unescape`), strips ASCII control characters (`_RE_ASCII_CTRL`), performs bounded iterative percent-decoding (`unquote`, up to 3 passes), collapses redundant path slashes (`_RE_MULTI_SLASH`), normalizes `.` / `..` segments via `posixpath.normpath`, and matches against case-insensitive `_RE_NORMALIZED_ATTACHMENT_URI` (`attachment://` and `/api/v1/attachments/`). Path traversal resolving outside `/api/v1/attachments/` (for example `/api/v1/attachments/../../../etc/passwd`) is rejected as non-attachment.
   - `_strip_markdown_attachment_links` (`L460-L500`), `_find_closing_paren` (`L396-L419`), `_find_opening_bracket` (`L432-L457`), and `_extract_markdown_link_url` (`L380-L393`) strip Markdown images (`![...](...)` -> `""`) and unwrap Markdown links (`[label](...)` -> `label`) in O(N) linear time without ReDoS exposure, supporting `<...>` targets, optional titles, nested safe badges, and balanced parentheses.
   - `_strip_html_attachment_tags` (`L521-L552`) and `_html_tag_has_attachment_uri` (`L501-L518`) inspect HTML `<a>`, `<img>`, `<source>`, `<video>`, `<audio>`, `<iframe>`, `<embed>`, `<track>`, `<object>`, `<area>`, `<link>`, and `<image>` attributes (`src`, `href`, `poster`, `data`, `data-src`, `xlink:href`, and comma-separated `srcset`) across double-quoted, single-quoted, and unquoted forms. Anchor tags pointing to attachments are unwrapped while preserving inner label text; media/source tags pointing to attachments are removed.
   - `_strip_bare_attachment_uris` (`L555-L566`) strips bare `attachment://`, percent-encoded scheme/path forms, and normalized `/api/v1/attachments/` URIs while preserving trailing sentence punctuation (`.,;:!?`).
   - Verified in `kanban/tests/api/test_sec_pubshr_009.py::test_sec_pubshr_009_case_and_percent_encoded_bypasses_stripped`, `test_sec_pubshr_009_html_anchor_and_source_attributes_stripped`, `test_sec_pubshr_009_nested_markdown_badges_and_links`, `test_sec_pubshr_009_api_happy_path_and_scrubbing_across_all_surfaces`, `test_sec_pubshr_009_linear_redos_bounds_on_adversarial_inputs`, and `test_sec_pubshr_009_boundary_and_helper_edge_cases`.

3. **Preserve 100% of authorized `/share/:token` behavior when `show_attachments=True` or for non-attachment URIs (`kanban/services/public_share_service.py` `L578-L582`):**
   - `_format_public_markdown` returns Markdown verbatim when `policy.show_attachments` is `True`, and `strip_inline_attachments` leaves non-attachment external URLs (`https://...`), relative project/docs routes, HTML links/images to non-attachment URLs, and percentage text untouched.
   - Verified in `kanban/tests/api/test_sec_pubshr_009.py::test_sec_pubshr_009_happy_path_preserves_non_attachment_and_enabled_policy` and `test_sec_pubshr_009_api_happy_path_and_scrubbing_across_all_surfaces`, alongside full regression in `kanban/tests/api/test_public_shares_api.py` and `kanban/tests/security/test_public_shares_rls_and_scrubbing.py`.

## Verification Evidence Summary

- **Unit & API Tests (`docs/qa/KAN-635/unit-test-results.txt`):** `63 passed, 0 failed, 0 warnings` (`-W error`) across `test_sec_pubshr_009.py`, `test_public_shares_api.py`, and `test_public_shares_rls_and_scrubbing.py`, with 100% statement and branch coverage on all newly added and modified lines (`L187-L238`, `L351-L583`) in `kanban/services/public_share_service.py`.
- **Static & Hygiene Gates (`docs/qa/KAN-635/build-check.txt`):** `uv run ruff check .`, `uv run ruff format --check .`, `uv run mypy`, `uv run lint-imports`, and `uv run python -m scripts.check_no_dashes --all` all exit 0.
- **Contract Samples (`docs/qa/KAN-635/contract-sample.json`):** Verified outputs for `show_attachments=True`, non-attachment preservation, mixed-case, percent-encoded, dot-segment, and HTML anchor/source scrubbing.
