## Turn-1 Primary Source Files

Inspect these primary non-`docs/qa/` files directly via `repo_read_file` on Turn 1:

| File | Exact HEAD Line Range | Role |
| :--- | :--- | :--- |
| `kanban/content/svg_sanitizer.py` | `L10-L16, L195-L222, L262-L294, L304-L310, L368-L386` | Primary Source |
| `kanban/tests/content/test_sec_cntweb_013.py` | `L1-L189` | Test |

---

# Message to Reality-Checker - KAN-687 (SEC-CNTWEB-013)

## Scope and Additive Closure
`SEC-CNTWEB-013` (`CWE-674`) closed additively in `kanban/content/svg_sanitizer.py` with zero changes to REST/WebSocket schemas, DB tables, or UI components:

1. **Iterative XML Depth Traversal (`_get_xml_depth`)**:
   - Replaced recursive `_get_xml_depth` with an iterative stack-based DFS that short-circuits as soon as `depth > MAX_XML_DEPTH` (`64`), preventing Python `RecursionError` DoS on deeply nested SVGs (e.g., 1,500 nested `<g>` elements) while returning `SVG_COMPLEXITY_EXCEEDED`.
2. **`viewBox` Finiteness and Physical-Unit Dimension Multipliers (`_parse_dimension_value`, `_validate_dimension_coordinates`, `_CSS_UNIT_TO_PX`)**:
   - Checked `math.isfinite(c)` across all 4 `viewBox` coordinates and parsed dimensions so `NaN`, `Infinity`, and `-Infinity` fail closed with `SVG_DIMENSIONS_INVALID`.
   - Captured explicit unit suffixes in `_DIM_PATTERN` and converted physical/font-relative CSS units (`in=96px`, `cm=96/2.54px`, `mm=96/25.4px`, `pt=96/72px`, `pc=16px`, `em/rem=16px`) into pixels before comparing against `MAX_COORDINATE_DIMENSION` (`32768.0`), while preserving `%` and `px` behavior.
3. **CSS Comment Stripping and Surrogate Rejection (`_decode_css_escapes`)**:
   - Stripped `/* ... */` CSS comments (including trailing unclosed `/*...`) before decoding hex/char escapes and inspecting presentation attributes, plus rejected UTF-16 surrogates (`SURROGATE_MIN <= cp <= SURROGATE_MAX`) in `_replace_hex`.

## Forensic Proof Inventory (`docs/qa/KAN-687/`)
- `git-diff.patch` - Unified diff against base `22393015` scoped strictly to `kanban/content/svg_sanitizer.py` and `kanban/tests/content/test_sec_cntweb_013.py`.
- `unit-test-results.txt` - Verbatim `coverage run --branch -m pytest -q -W error` across `kanban/tests/content/test_sec_cntweb_013.py` and `kanban/tests/content/` (`216 passed`, `97%` `svg_sanitizer.py`, `100%` `test_sec_cntweb_013.py`, `97%` combined).
- `build-check.txt` - Verbatim outputs of `ruff check .`, `ruff format --check .`, `mypy`, `lint-imports`, and `python3 -m scripts.check_no_dashes --all`.
- `ui-specialist-review.md` and `api-specialist-review.md` - Marked `N/A - Non-UI / Non-API Internal Ticket`.
- `changed-files-manifest.txt` - SHA-256 manifest verified via `sha256sum -c`.
