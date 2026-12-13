## Turn-1 Primary Source Files

Inspect these primary non-`docs/qa/` files directly via `repo_read_file` on Turn 1:

| File | Exact HEAD Line Range | Role |
| :--- | :--- | :--- |
| `kanban/content/hidden_dom.py` | `L94-L381` | Primary Source |
| `kanban/content/normalize.py` | `L295-L314, L397-L456, L558-L595, L602-L625` | Primary Source |
| `kanban/tests/content/test_sec_cntweb_010.py` | `L1-L327` | Test |

---

# Message to Reality-Checker - KAN-684 (SEC-CNTWEB-010)

## Scope and Additive Closure
`SEC-CNTWEB-010` (`CWE-74`) closed additively across `kanban/content/hidden_dom.py` and `kanban/content/normalize.py` with zero changes to REST/WebSocket schemas, DB tables, or UI components:

1. **Bounded CSS Hex Escape Decoding (`kanban/content/hidden_dom.py`)**:
   - `_decode_css_hex_match` validates `0 < cp <= 0x10FFFF` and excludes UTF-16 surrogates (`0xD800..0xDFFF`), returning `"\ufffd"` instead of raising `ValueError`.
2. **Attribute Entities, First-Attribute-Wins, and CSS Visibility Rules (`kanban/content/hidden_dom.py`)**:
   - `HiddenDomTreeBuilder.handle_starttag` decodes HTML character references in attribute values via `html.unescape` and preserves first-attribute-wins semantics; `handle_entityref` and `handle_charref` preserve text-node entities rather than dropping them under `convert_charrefs=False`.
   - `parse_inline_style_declarations` strips trailing `!important` (case-insensitive) and prevents non-`!important` duplicate properties from overriding earlier `!important` values.
   - `_is_low_alpha_color`, `_parse_rgb_channel`, `parse_css_color`, and `_check_color_and_clip` detect 4/8-digit hex alpha (`<= 0.05`), CSS Color 4 space/slash alpha and percentage RGB channels, and `transform: scale(0)` / `scaleX(0)` / `scaleY(0)` / `scale3d(..., 0, ...)`.
3. **Multi-Line Markdown, Plain Mode, and Summary Pruning (`kanban/content/normalize.py`)**:
   - `_normalize_plain` runs `prune_hidden_dom` before `nh3.clean(..., tags=set())`.
   - `_try_handle_details_line` runs `prune_hidden_dom` before `nh3_clean_html` on standalone `<summary>` lines.
   - `_normalize_markdown_content` buffers contiguous non-code, non-`<details>`-delimiter lines into multi-line blocks and masks inline backtick spans per line (`_mask_inline_code_line` + `_process_markdown_block`), pruning multi-line hidden HTML while preserving fenced code blocks, inline code, GFM autolinks, and bare `<`/`>`.

## Forensic Proof Inventory (`docs/qa/KAN-684/`)
- `git-diff.patch` - Unified diff against base `22393015` scoped strictly to `KAN-684` code and test files.
- `unit-test-results.txt` - Verbatim `coverage run --branch -m pytest -q -W error` across `kanban/tests/content/test_sec_cntweb_010.py` and `kanban/tests/content/` plus coverage report (`98%` `hidden_dom.py`, `97%` `normalize.py`, `100%` `test_sec_cntweb_010.py`, `98%` combined).
- `build-check.txt` - Verbatim outputs of `ruff check .`, `ruff format --check .`, `mypy`, `lint-imports`, and `python3 -m scripts.check_no_dashes --all`.
- `ui-specialist-review.md` and `api-specialist-review.md` - Marked `N/A - Non-UI / Non-API Internal Ticket`.
- `changed-files-manifest.txt` - SHA-256 manifest verified via `sha256sum -c`.
