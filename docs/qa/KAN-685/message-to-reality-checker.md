## Turn-1 Primary Source Files

Inspect these primary non-`docs/qa/` files directly via `repo_read_file` on Turn 1:

| File | Exact HEAD Line Range | Role |
| :--- | :--- | :--- |
| `kanban/content/html_to_gfm.py` | `L13-L19, L167-L559` | Primary Source |
| `kanban/tests/content/test_sec_cntweb_011.py` | `L1-L196` | Test |

---

# Message to Reality-Checker - KAN-685 (SEC-CNTWEB-011)

## Scope and Additive Closure
`SEC-CNTWEB-011` (`CWE-79`) closed additively in `kanban/content/html_to_gfm.py` with zero changes to REST/WebSocket schemas, DB tables, or UI components:

1. **O(N) Iterative Balanced-Bracket Link Disarmer (`_build_bracket_map`, `_disarm_text_links`, `_try_open_link_frame`)**:
   - Replaced naive single-line `token.find("]")` matching with a precomputed `O(N)` stack-based bracket map and iterative scan stack (`_ScanFrame`), closing nested-bracket bypasses (`[![img](https://safe.example/a.png)](javascript:alert(1))`, `[![evil](javascript:alert(1))](https://safe.example/page)`, nested `[...]` labels) without `RecursionError` or quadratic time on deep/unclosed inputs.
   - Added backslash-escape handling (`_build_bracket_map`, `_scan_matching_paren`, `_disarm_text_links`) and quote/angle-aware parenthesis balancing (`_consume_quoted_or_angled`, `_scan_matching_paren`, `_find_matching_paren`) so unbalanced parentheses inside quoted JS strings (`javascript:alert("(")`) or `<...>` targets cannot evade matching.
2. **Reference-Style Link Definitions and Multi-Line / Code-Span Isolation (`_strip_unsafe_ref_defs`, `_mask_non_code_segment`, `disarm_dangerous_markdown_links`)**:
   - Split non-fenced Markdown segments while preserving fenced code blocks (`_split_fenced_segments`) and masking only matched inline backtick spans per paragraph (`_mask_matched_code_spans_in_para`), preventing unmatched backticks from shielding subsequent links.
   - Extracted and validated CommonMark link reference definitions (`[id]: url "title"`, including multi-line and blockquote definitions) via `is_safe_url`, removing unsafe definitions and disarming full (`[text][id]`), collapsed (`[id][]`), and shortcut (`[id]`) usages while preserving safe reference links and plain prose.

## Forensic Proof Inventory (`docs/qa/KAN-685/`)
- `git-diff.patch` - Unified diff against base `22393015` scoped strictly to `kanban/content/html_to_gfm.py` and `kanban/tests/content/test_sec_cntweb_011.py`.
- `unit-test-results.txt` - Verbatim `coverage run --branch -m pytest -q -W error` across `kanban/tests/content/test_sec_cntweb_011.py` and `kanban/tests/content/` (`218 passed`, `96%` `html_to_gfm.py`, `100%` `test_sec_cntweb_011.py`, `97%` combined).
- `build-check.txt` - Verbatim outputs of `ruff check .`, `ruff format --check .`, `mypy`, `lint-imports`, and `python3 -m scripts.check_no_dashes --all`.
- `ui-specialist-review.md` and `api-specialist-review.md` - Marked `N/A - Non-UI / Non-API Internal Ticket`.
- `changed-files-manifest.txt` - SHA-256 manifest verified via `sha256sum -c`.
