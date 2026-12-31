# API & Backend Security Specialist Review - KAN-971

**Ticket:** KAN-971 (`[SEC-MDPROXY-001]` Harden Hidden-DOM/Entity Normalization and Block Cloud Metadata IPs in Media Proxy)
**Reviewer:** backend-architect (Native Custom Subagent)
**Commit Audited:** `08ad95911d4b4daee76241e0583b4c16ba130f11`
**Verdict: APPROVED**

## Executive Summary

All Round-1 audit findings and `[SEC-MDPROXY-001]` requirements are cleanly resolved at commit `08ad95911d4b4daee76241e0583b4c16ba130f11`. Content normalization now strips zero-padded, semicolonless, and named invisible/BiDi/control HTML entities and rejects entity-encoded lone surrogates prior to DOM pruning and tag detection without corrupting literal Markdown inline code spans or fenced code blocks, enforces quote- and escape-aware fail-closed CSS comment stripping, and restores sentinels in linear `O(N)` time. Media proxy and shared SSRF guards unconditionally block cloud metadata and local-NAT64 ranges across raw, IPv4-mapped, NAT64, 6to4 (`2002::/16`), and Teredo (`2001::/32`) embeddings, block HTTPS-to-HTTP redirect downgrades, re-validate `initial_ip`, and return non-reflecting RFC 9457 error payloads.

## Requirement-by-Requirement Verification

1. **Quote-Aware Fail-Closed CSS Comments & Attribute Charref Guard (`kanban/content/hidden_dom.py:141-195, 320-328`) - PASS**
   - `_strip_css_comments` (`hidden_dom.py:160-195`) performs a single-pass lexical scan tracking single/double-quoted CSS strings and backslash escapes via `_copy_css_quoted_token` (`L141-L157`), preserving `'/*'` and `"/*"` literals inside `font-family`/`content` declarations while stripping unclosed outside-quote `/*` comments fail-closed to EOF (`O(N)`, zero regex backtracking).
   - `HiddenDomTreeBuilder.handle_starttag` (`hidden_dom.py:320-328`) runs `strip_invisible_and_control_chars(html.unescape(v or ""))` on tag attributes so `style="display&#x200b;:none"` cannot evade inline style pruning.

2. **Zero-Padded/Semicolonless HTML Entity Guard, Code-Span Preservation & Linear Sentinel Restore (`kanban/content/unicode_guard.py:117-208`, `kanban/content/normalize.py:302-375, 498-578, 619-637, 714-763`) - PASS**
   - `_HTML_ENTITY_RE` and `_parse_bounded_codepoint` (`unicode_guard.py:117-168`) match leading-zero padded (`&#x00000202e;`, `&#x00000d800;`, `&#00000000000;`) and semicolonless (`&#x202e`, `&#xD800`, `&shy`) numeric/named character references with bounded significant-digit parsing (`<= 8` hex / `<= 10` dec), raising `ContentNormalizeError("INVALID_UTF8_SURROGATE")` on `U+D800..U+DFFF` while preserving `U+FE0F` for emoji variation sequences.
   - `strip_invisible_html_entities` runs before `prune_hidden_dom` and `HTML_TAG_START_RE` in `_normalize_plain` (`normalize.py:306`), `_normalize_html_content` (`L331`), `_process_markdown_segment` (`L523`, after inline code spans are masked in `_process_markdown_block` at `L619-L637`), and `<details>`/`<summary>` handlers (`L714-L723`, `L755-L763`), preventing `<&#8203;script>` post-`nh3` tag synthesis while preserving literal `` `&#x200b;` `` and `` `&#xD800;` `` inside Markdown code spans and fenced code blocks.
   - `_process_markdown_segment` (`normalize.py:540-573`) enforces in-loop invisible/entity stripping prior to `reformed_tag_re`, executes `prune_hidden_dom` inside the Pass-5 `else:` fallback (`L560-L570`), checks `html.unescape(text)` in `_make_unique_sentinel` (`L367-L375`), and restores sentinels via single-pass `_restore_sentinels` (`L498-L510`).

3. **Shared Hard-Denied Cloud Metadata CIDRs, 6to4/Teredo Unwrapping & Strict LDH Allowlist (`kanban/security/ssrf.py:33-48, 108-173`, `kanban/media_proxy/ssrf.py:88-126, 206-237`) - PASS**
   - `HARD_DENIED_METADATA_NETWORKS` (`security/ssrf.py:36-47`) and `is_hard_denied_metadata_ip` (`L124-L130`) enforce unconditional denial of `169.254.0.0/16`, `100.100.100.200/32`, `fd00:ec2::254/128`, `64:ff9b:1::/48`, and `168.63.129.16/32` across `_iter_ip_candidates` (`L108-L121`: raw IPv6, `ipv4_mapped`, `64:ff9b::/96` NAT64, `sixtofour` `2002::/16`, and both `teredo` `2001::/32` server/client endpoints) before `is_public_global_ip` (`L150-L173`) and `is_allowed_split_horizon_ip` (`media_proxy/ssrf.py:206-237`), and re-export cleanly for downstream SSRF callers.
   - `_is_valid_allowlist_hostname` (`media_proxy/ssrf.py:88-100`) enforces ASCII `<= 253` chars, strict LDH labels, non-IP literals, non-numeric TLDs (`0177.0.0.1`), and non-hex single labels (`0x7f000001`).

4. **HTTPS-to-HTTP Redirect Block, `initial_ip` Re-Validation & Non-Reflecting RFC 9457 Errors (`kanban/media_proxy/client.py:268-279, 420-436, 510-530`) - PASS**
   - `_resolve_and_validate_redirect_target` (`client.py:271-277`) unconditionally rejects `https -> http` downgrades across all redirect hops even for allowlisted hosts.
   - `PinnedTlsMediaClient.fetch_media` (`client.py:510-530`) re-validates `pinned_ip` against `is_allowed_split_horizon_ip` / `is_public_global_ip` prior to socket connection.
   - `_validate_content_type_and_length` (`client.py:420-436`) emits a static, non-reflecting `415 MEDIA_TYPE_DISALLOWED` detail string while logging upstream headers through `_sanitize_log_value`.

5. **Unit Test Coverage, Full-Workspace Static Checks & QA Evidence Bounds - PASS**
   - `docs/qa/KAN-971/unit-test-results.txt` (`L1-L41`): `337 passed in 20.26s` under `pytest -W error` (`0` warnings), with `96%` on `hidden_dom.py`, `96%` on `normalize.py`, `96%` on `unicode_guard.py`, `97%` on `client.py`, `97%` on `media_proxy/ssrf.py`, and `100%` on `security/ssrf.py` (`TOTAL 97%`).
   - `docs/qa/KAN-971/build-check.txt` (`L1-L27`): full-workspace `ruff check .`, `ruff format --check .` (`4927` files), `mypy` (`1941` files), `lint-imports` (`2` kept, `0` broken), and `python -m scripts.check_no_dashes --all` all exited `0`.
   - Every `file:Lstart-Lend` citation in `docs/qa/KAN-971/message-to-reality-checker.md` (`L13-L30`) is verified within actual file line bounds (`<= wc -l`).
