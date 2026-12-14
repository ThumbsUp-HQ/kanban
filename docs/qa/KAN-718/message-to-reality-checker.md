## Turn-1 Primary Source Files

Inspect these primary non-`docs/qa/` files directly via `repo_read_file` on Turn 1:

| File | Exact HEAD Line Range | Role |
| :--- | :--- | :--- |
| `agent/qa_validator/auditor.py` | `L201-L210` | Primary Source |
| `agent/qa_validator/bundle_inspector.py` | `L3-L12, L53-L96, L212-L288, L516-L522, L552-L558, L568-L574` | Primary Source |
| `agent/sparkle/output_filter.py` | `L15-L66, L78-L275` | Primary Source |
| `agent/sticky_promo/structurer.py` | `L20-L26, L299-L313, L445-L457, L464-L474` | Primary Source |
| `agent/tests/test_sec_agent_013.py` | `L1-L510` | Test |

---
# Verification Packet - KAN-718 (SEC-AGENT-013)

## Scope
Non-UI / Non-API internal security hardening for CWE-74 across Sparkle FIM output filtering, Sticky-to-Doc structuring, and QA Validator auditor and bundle inspector:
- `agent/sparkle/output_filter.py`
- `agent/sticky_promo/structurer.py`
- `agent/qa_validator/auditor.py`
- `agent/qa_validator/bundle_inspector.py`
- `agent/tests/test_sec_agent_013.py` (4-category security and boundary test suite)

Specialist reviews (`ui-specialist-review.md` and `api-specialist-review.md`) are marked N/A because no UI or HTTP/MCP API surface was modified.

## Sacred Invariant Confirmation
Zero characters of the upstream Agency Agents Reality Checker prompt text in `agent/qa_validator/auditor.py`, `kanban/agents/reality_checker_persona.py`, `.agents/agents/reality-checker.md`, or anywhere else were altered, condensed, or paraphrased. Both `agent/tests/harnesses/test_reality_checker_anti_rubber_stamp.py` (4/4 passed) and `kanban/tests/ops/test_sec_opsio_014.py` (6/6 passed) enforce 100% verbatim byte-for-byte parity.

## Definition of Done Traceability

1. **Sparkle FIM Output Filter (`agent/sparkle/output_filter.py`)**
   - Expanded `_RE_ZERO_WIDTH_AND_TAGS` to strip Unicode BiDi override/isolate codepoints (`U+202A..U+202E`, `U+2066..U+2069`, `U+200E`, `U+200F`, `U+061C`), `U+FEFF`, `U+00AD`, invisible math operators (`U+2060..U+2064`), and Plane-14 tag characters (`U+E0000..U+E007F`), applied both before and after bounded HTML unescaping.
   - Added `_unescape_bounded` iterating `html.unescape` up to `_MAX_DECODE_PASSES = 5` until fixed point so multi-encoded entities (`&amp;lt;...&amp;gt;`, `&amp;#x202e;`) cannot smuggle tags, BiDi overrides, or URI schemes.
   - Added `_is_dangerous_uri`, `_disarm_markdown_links`, `_try_disarm_bracket_link`, and `_strip_dangerous_html_attributes` (applied before and after quote-aware HTML tag stripping) to neutralize `javascript:`, `vbscript:`, `data:`, `file:`, and `blob:` schemes across whitespace/control/case/percent-encoded variants in Markdown inline/reference links, images, angle-bracket autolinks, and HTML URI attributes while preserving safe links (`https://`).

2. **Sticky-to-Doc Post-Append Normalization (`agent/sticky_promo/structurer.py`)**
   - In `structure_sticky_to_doc_proposal` (and `deterministic_fallback_structuring`), `verify_fenced_blocks_preserved` checks against `sanitized_source` and `normalize_to_markdown(..., mode="markdown")` is re-run immediately AFTER `append_missing_fenced_blocks` appends any omitted fenced blocks, ensuring control, invisible, BiDi, or surrogate characters inside fenced blocks cannot bypass normalization.

3. **QA Packet Audit Role Isolation (`agent/qa_validator/auditor.py`)**
   - Updated `run_qa_packet_audit` to pass `system_prompt=system_prompt` and `prompt=user_prompt` as separate fields on `StructuredRequest` instead of concatenating `system_prompt` into `prompt`, preserving strict system/untrusted-evidence role separation across `FixtureLLMProvider` and all LLM providers.

4. **QA Bundle Inspector Negated-Approval & Safe Ticket File Inspection (`agent/qa_validator/bundle_inspector.py`)**
   - Added `_is_specialist_approved` shared helper across `_check_ui_specialist_gate` and `_check_api_specialist_gate` (both `api-specialist-review.md` and `ui-specialist-review.md` checks), failing closed (`passed=False`) on negated approvals (`NOT APPROVED`, `UNAPPROVED`, `NEVER APPROVED`, `DISAPPROVED`, `NEEDS_WORK`, `NEEDS WORK`, `REJECTED`, `Non-approved`, `No longer approved`) using explicit negation rejection and negative lookbehinds/prefix guards.
   - Added `_open_regular_file_nofollow` and `_read_regular_file_bounded` for `parse_ticket_file`, using `os.lstat()` + `os.open(..., O_RDONLY | O_NOFOLLOW | O_NONBLOCK)` + `os.fstat(fd)` + `stat.S_ISREG(st.st_mode)` + chunked bounded reads (`MAX_FILE_BYTES`) so FIFOs, sockets, symlinks, device nodes, directories, and mid-read size-growth races fail closed without blocking.

5. **Verification Results (`docs/qa/KAN-718/unit-test-results.txt`, `docs/qa/KAN-718/build-check.txt`)**
   - Targeted test + coverage run (`agent/tests/test_sec_agent_013.py`, `agent/tests/sparkle/test_output_filter.py`, `agent/tests/sticky_promo/test_structurer.py`, `agent/tests/qa_validator/`, `agent/tests/cli/test_validate_qa_packet.py`, `agent/tests/harnesses/test_reality_checker_anti_rubber_stamp.py`): **95 passed, 0 failed**.
   - Line + branch coverage across all 4 touched modules: **97% total** (`auditor.py` 97%, `bundle_inspector.py` 97%, `output_filter.py` 96%, `structurer.py` 96%).
   - Kanban security & Reality Checker parity tests (`test_sec_opsio_014.py`, `test_security_model_contract.py`): **16 passed, 0 failed**.
   - CLI verification (`kanban-agent --help`, `kanban-agent validate-qa-packet`, `kanban-agent validate-sticky-promo`): all exited `0` with `schema_status.valid = true`.
   - Static gates (`ruff check .`, `ruff format --check .`, `mypy`, `lint-imports`, `scripts.check_no_dashes --all`): all exited `0` (4237 files formatted, 1717 source files type-checked, 2 import contracts kept / 0 broken).
