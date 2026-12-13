## Turn-1 Primary Source Files

Inspect these primary non-`docs/qa/` files directly via `repo_read_file` on Turn 1:

| File | Exact HEAD Line Range | Role |
| :--- | :--- | :--- |
| `kanban/content/html_to_gfm.py` | `L618-L641, L756-L766, L774-L780, L787-L794, L832-L838` | Primary Source |
| `kanban/content/normalize.py` | `L19-L25, L220-L227, L320-L327` | Primary Source |
| `kanban/tests/content/test_sec_cntweb_012.py` | `L1-L177` | Test |

---

# Message to Reality-Checker - KAN-686 (SEC-CNTWEB-012)

## Scope and Additive Closure
`SEC-CNTWEB-012` (`CWE-79`) closed additively across `kanban/content/html_to_gfm.py` and `kanban/content/normalize.py` (branched cleanly over merged `KAN-684` + `KAN-685` base `b96f648f`) with zero changes to REST/WebSocket schemas, DB tables, or UI components:

1. **Escape Entity-Decoded Characters Outside Code (`kanban/content/html_to_gfm.py`)**:
   - `_serialize_ast_node` escapes `<`, `>`, and `&` (`html.escape(..., quote=False)`) on all `#text` nodes emitted outside `<pre>` and `<code>`, preventing entity-encoded HTML (`&lt;script&gt;`, `&lt;img&gt;`, `&lt;svg&gt;`, `&lt;iframe&gt;`) decoded by `AstBuilder` from re-injecting raw HTML into canonical GFM Markdown.
   - `_serialize_details` normalizes whitespace and escapes `<summary>` text (`html.escape(raw_sum, quote=False)`).
   - `_serialize_link_or_image` escapes `img` `alt` text in both safe and unsafe image fallback paths.
2. **Dynamic Backtick Fence Lengths and Code/IDE Guarding (`kanban/content/html_to_gfm.py`, `kanban/content/normalize.py`)**:
   - Added `compute_backtick_fence(code_text, min_len=3)` returning a fence strictly longer than any contiguous backtick run in `code_text`.
   - Wired `compute_backtick_fence` into `_serialize_pre` (`min_len=3`), `_serialize_inline_element` `code` spans (`min_len=2`, also collapsing blank lines `\n\s*\n+` via `_get_text_content` so `<code>` keeps literal `<`/`>` while blocking blank-line/backtick breakouts), and `_detect_and_bypass_ide_wrapper` (`min_len=3`).
   - Updated `_normalize_html_content` so IDE wrapper outputs also pass through `disarm_dangerous_markdown_links` (preserving properly fenced IDE code blocks while ensuring link disarming is never bypassed on non-fenced output).

## Forensic Proof Inventory (`docs/qa/KAN-686/`)
- `git-diff.patch` - Unified diff against base `b96f648f` (`fix/KAN-685-gfm-dangerous-links` merged with `fix/KAN-684-hidden-dom-normalize`) scoped strictly to `kanban/content/html_to_gfm.py`, `kanban/content/normalize.py`, and `kanban/tests/content/test_sec_cntweb_012.py`.
- `unit-test-results.txt` - Verbatim `coverage run --branch -m pytest -q -W error` across `kanban/tests/content/test_sec_cntweb_012.py` and `kanban/tests/content/` (`238 passed`, `96%` `html_to_gfm.py`, `97%` `normalize.py`, `100%` `test_sec_cntweb_012.py`, `97%` combined).
- `build-check.txt` - Verbatim outputs of `ruff check .`, `ruff format --check .`, `mypy`, `lint-imports`, and `python3 -m scripts.check_no_dashes --all`.
- `ui-specialist-review.md` and `api-specialist-review.md` - Marked `N/A - Non-UI / Non-API Internal Ticket`.
- `changed-files-manifest.txt` - SHA-256 manifest verified via `sha256sum -c`.
