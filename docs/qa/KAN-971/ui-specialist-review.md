# UI Specialist Review - KAN-971

- **Ticket:** `KAN-971` (`[SEC-MDPROXY-001] Harden Hidden-DOM/Entity Normalization and Block Cloud Metadata IPs in Media Proxy`)
- **Reviewer:** `ux-architect` (Native Custom Subagent - API + UI Dual Specialist Gate, Frontend/UX Consumption Audit)
- **Commit Audited:** `08ad95911d4b4daee76241e0583b4c16ba130f11` (`feat/KAN-971`)
- **Verdict: APPROVED**

## 1. Frontend & UX Consumption Audit

1. **Emoji Variation Selector (`U+FE0F`) & Reaction Fidelity (`kanban/content/unicode_guard.py:L51-L61`, `L172-L208`):**
   - `is_zero_width_or_invisible` targets strictly invisible/spoofing ranges (`U+00AD`, `U+200B..U+200F`, `U+202A..U+202E`, `U+2060..U+2064`, `U+2066..U+2069`, `U+FEFF`, `U+E0000..U+E007F`) and explicitly preserves `U+FE0F` (Variation Selector-16) across both raw Unicode characters and numeric HTML character references.
   - Comment heart reactions, warning indicators, and semantic `EmojiHint` sequences across `IssueSurface`, `MarkdownEditor`, and `DocsCenterPage` retain full color-emoji presentation without degrading into monochrome text glyphs.

2. **Technical Code Spans, Fenced Blocks & Editor Save Latency (`kanban/content/normalize.py:L367-L375`, `L498-L578`, `L585-L645`, `L800-L855`):**
   - Fenced code blocks (` ``` ` / `~~~`) bypass HTML/entity stripping (`L807-L814`), and inline backtick code spans (such as `` `&#xD800;` ``, `` `&#x200b;` ``, and `` `<&#8203;script>` ``) are masked via `_mask_inline_code_line` (`L585-L645`) prior to `_process_markdown_segment` and restored unaltered via `_restore_sentinels`. Authors writing security tickets, audit notes, or documentation examples with literal entity strings will never encounter false `422 INVALID_UTF8_SURROGATE` save rejections or corrupted code snippets.
   - Outside code spans/fences, `<&#8203;script>`, leading-zero/semicolonless invisible or surrogate entities (`&#x00000202e;`, `&#xD800`, `&shy`), `<details>/<summary>` payloads (`L700-L767`), and Pass-5 nested tags (`L563-L573`) are stripped and pruned fail-closed.
   - `_make_unique_sentinel` validates non-collision against both raw `text` and `html.unescape(text)`, and `_restore_sentinels` replaces O(N * M) chained `.replace()` loops with a single linear `re.sub` callback (`< 50ms` on 100 KiB multi-sentinel Markdown), preventing UI editor save stalls on large documents.

3. **Clipboard Paste-Jacking Pruner & Quoted CSS String Safety (`kanban/content/hidden_dom.py:L141-L202`, `L320-L328`):**
   - `_strip_css_comments` performs a quote- and backslash-escape-aware single-pass lexical scan so legitimate quoted `'/*'` or `"/*"` tokens inside inline `font-family` or `content` styles are preserved, while `font-family: '/*'; display: none` can no longer mask `display: none` and unclosed outside-quote `/*` comments strip fail-closed to EOF.
   - `HiddenDomTreeBuilder.handle_starttag` strips invisible/control characters after `html.unescape(v or "")`, ensuring entity-obfuscated hidden styles (`style="display&#x200b;:none"`) are pruned and trigger `is_hostile_paste` paste-sanitization feedback cleanly in `MarkdownEditor`.

4. **Media Proxy Error Contract & `MediaViewport` Fallback Compatibility (`kanban/media_proxy/client.py:L130-L315`, `L416-L436`, `L510-L530`):**
   - Disallowed content types (`415 MEDIA_TYPE_DISALLOWED`), hard-denied metadata/egress hosts and `initial_ip` re-validation failures (`403 MEDIA_HOST_BLOCKED`), blocked redirects including unconditional `https -> http` downgrades (`502 MEDIA_REDIRECT_BLOCKED`), and upstream protocol anomalies (`502 MEDIA_UPSTREAM_ERROR`) emit clean, static, non-reflecting RFC 9457 Problem JSON details with CRLF-sanitized server logging.
   - Frontend consumers (`MediaViewport.tsx` `onError` fallback card with safe external `Open <filename>` link and `ApiProblem` error banners) receive predictable HTTP status codes and human-readable problem details with zero reflected upstream `Content-Type` strings or raw banner leakage.

## 2. Verification Packet, Coverage & Static Gate Check

- **Line-Range Citation Check (`docs/qa/KAN-971/message-to-reality-checker.md`):** Every cited `file:Lstart-Lend` range is strictly within actual file line counts (`unit-test-results.txt` 41, `build-check.txt` 27, `hidden_dom.py` 642, `unicode_guard.py` 208, `normalize.py` 965, `security/ssrf.py` 426, `media_proxy/ssrf.py` 322, `media_proxy/client.py` 865).
- **Unit Coverage (`docs/qa/KAN-971/unit-test-results.txt`):** `337 passed` under `pytest -W error` (0 warnings, 0 failures), with `96%-100%` per-file coverage (`TOTAL 97% >= 95%`).
- **Workspace Static Checks (`docs/qa/KAN-971/build-check.txt`):** `ruff check .`, `ruff format --check .`, `mypy`, `lint-imports`, and `python -m scripts.check_no_dashes --all` all exited `0`.

## 3. Final Determination

All Markdown/HTML ingestion UX contracts, emoji and code-span fidelity invariants, paste-jacking hidden-DOM defenses, and `MediaViewport` RFC 9457 media-proxy error consumption contracts are verified. **Verdict: APPROVED**.
