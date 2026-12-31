# KAN-971 Forensic QA Evidence Packet

**Ticket:** KAN-971 (`[SEC-MDPROXY-001] Harden Hidden-DOM/Entity Normalization and Block Cloud Metadata IPs in Media Proxy`)
**Branch:** `feat/KAN-971`
**Environment & Safety:** All unit tests executed locally against hermetic in-memory doubles (`_StubResolver`, `_RawResponseTransport`, `MockSpyResolver`, `MockSpyTransport`, `FakeValkey`). Zero destructive or administrative probes were executed against `k.hackedyour.info` or `192.168.1.101`.

## Turn-1 Primary Source Files

Summed targeted line count: **409 lines** (strictly `<= 420` lines; targeted source ranges and verbatim logs only).

- `docs/qa/KAN-971/unit-test-results.txt` (`L1-L41`, 41 lines) - verbatim `coverage run -m pytest -W error` output (`337 passed in 20.26s`, 0 failures, 0 warnings, all 6 target modules `>= 96%`, `TOTAL 97%` coverage)
- `docs/qa/KAN-971/build-check.txt` (`L1-L27`, 27 lines) - verbatim full-workspace `uv run --offline --no-sync ruff check .`, `ruff format --check .` (`4927` files), `mypy` (`1941` files), `lint-imports` (`2` kept, `0` broken), and `python -m scripts.check_no_dashes --all`
- `kanban/content/hidden_dom.py` (`L160-L195`, 36 lines) - quote/escape-aware single-pass `_strip_css_comments` (unclosed outside-quote `/*` stripped fail-closed to EOF; `'/*'`/`"/*"` inside strings preserved)
- `kanban/content/hidden_dom.py` (`L320-L328`, 9 lines) - `handle_starttag` stripping invisible/control chars after `html.unescape`
- `kanban/content/unicode_guard.py` (`L117-L168`, 52 lines) - widened `_HTML_ENTITY_RE` (leading zeros, semicolonless refs, clamped digit length) and `_parse_bounded_codepoint`
- `kanban/content/normalize.py` (`L330-L340`, 11 lines) - `_normalize_html_content` running `strip_invisible_html_entities` before `prune_hidden_dom`
- `kanban/content/normalize.py` (`L367-L375`, 9 lines) - `_make_unique_sentinel` checking both raw text and `html.unescape(text)`
- `kanban/content/normalize.py` (`L498-L510`, 13 lines) - `_restore_sentinels` single-pass linear `re.sub` callback helper
- `kanban/content/normalize.py` (`L522-L573`, 52 lines) - `_process_markdown_segment` pre-tag entity strip, in-loop sanitization before `reformed_tag_re`, and Pass-5 `prune_hidden_dom` fallback
- `kanban/content/normalize.py` (`L714-L723`, 10 lines) - `_open_details_line` `<summary>` entity/invisible stripping (code spans/fences remain untouched)
- `kanban/security/ssrf.py` (`L33-L48`, 16 lines) - shared `HARD_DENIED_METADATA_NETWORKS` constant covering `169.254.0.0/16`, `100.100.100.200/32`, `fd00:ec2::254/128`, `64:ff9b:1::/48`, and `168.63.129.16/32`
- `kanban/security/ssrf.py` (`L108-L133`, 26 lines) - `_iter_ip_candidates` (raw + `ipv4_mapped` + NAT64 + `sixtofour` + both `teredo` endpoints) and `is_hard_denied_metadata_ip`
- `kanban/security/ssrf.py` (`L150-L173`, 24 lines) - `is_public_global_ip` enforcing hard-deny and public-global checks across all embedded IPv4 candidates
- `kanban/media_proxy/ssrf.py` (`L88-L102`, 15 lines) - strict ASCII LDH `_is_valid_allowlist_hostname` rejecting numeric TLDs (`0177.0.0.1`), single-label hex (`0x7f000001`), empty labels, and hyphens
- `kanban/media_proxy/ssrf.py` (`L220-L237`, 18 lines) - `is_allowed_split_horizon_ip` hard-deny and 6to4/Teredo rejection before `_SPLIT_HORIZON_INTERNAL_NETWORKS`
- `kanban/media_proxy/client.py` (`L268-L279`, 12 lines) - unconditional HTTPS to HTTP redirect downgrade block even for allowlisted hosts
- `kanban/media_proxy/client.py` (`L420-L436`, 17 lines) - generic non-reflecting `415 MEDIA_TYPE_DISALLOWED` response with CRLF-sanitized server log
- `kanban/media_proxy/client.py` (`L510-L530`, 21 lines) - `initial_ip` re-validation inside `PinnedTlsMediaClient.fetch_media` before socket connect

## Definition of Done Traceability

1. **Hidden-DOM, Post-Entity Unicode Guard & Linear Sentinel Restoration (incl. Round-2 Fixes):**
   - `kanban/content/hidden_dom.py`: quote- and backslash-escape-aware single-pass `_strip_css_comments` prevents `'/*'` / `"/*"` CSS string bypasses while stripping unclosed outside-quote `/*` comments fail-closed to EOF; `HiddenDomTreeBuilder.handle_starttag` strips invisible/control chars after `html.unescape(v or "")` (`display&#x200b;:none`).
   - `kanban/content/unicode_guard.py`: `_HTML_ENTITY_RE` handles leading-zero padded numeric refs (`&#x00000202e;`, `&#x00000d800;`, `&#00000008238;`, `&#00000000000;`), semicolonless numeric/named refs (`&#x202e`, `&#xD800`, `&shy`), and clamps oversized digit sequences (`>8` hex / `>10` dec) without unbounded integer conversion, while preserving `U+FE0F` for `comments.py` heart reactions.
   - `kanban/content/normalize.py`: runs `strip_invisible_html_entities` before `prune_hidden_dom` / `HTML_TAG_START_RE` on plain, HTML, and non-code Markdown segments (preventing `<&#8203;script>` synthesis), sanitizes `cleaned` inside the 5-pass loop before `reformed_tag_re`, preserves literal entities inside Markdown inline code spans and fenced blocks (moving summary HTML sanitization into `_open_details_line` / `_try_handle_details_line`), checks `html.unescape(text)` in `_make_unique_sentinel`, enforces `prune_hidden_dom` in the Pass-5 `else:` fallback, and restores sentinels via linear single-pass `re.sub` callback `_restore_sentinels` (`< 50ms` on 100 KiB multi-sentinel Markdown).
2. **Shared Hard-Denied Metadata IPs & Strict Allowlist Validation (incl. 6to4/Teredo):**
   - `kanban/security/ssrf.py` exports `HARD_DENIED_METADATA_NETWORKS` and `is_hard_denied_metadata_ip` (re-exported by `kanban/media_proxy/ssrf.py` for reuse by `net_guard.py` and `url_policy.py`), evaluating raw IPv6 + `ipv4_mapped` + NAT64 (`64:ff9b::/96`) + `sixtofour` (`2002::/16`) + both `teredo` `(server, client)` endpoints before `is_public_global_ip` and `_SPLIT_HORIZON_INTERNAL_NETWORKS`.
   - `_is_valid_allowlist_hostname` enforces ASCII, `<= 253` chars, strict LDH labels, rejects `labels[-1].isdigit()` and single-label `0x[0-9a-f]+`; `is_media_host_allowlisted` and `is_allowlisted_target_allowed` use `.removesuffix(".")` + `_is_valid_allowlist_hostname`.
3. **Redirect Downgrade Block, `initial_ip` Re-Validation & Generic Error Responses:**
   - Unconditionally blocks `https -> http` redirects across `301/302/303/307/308` even for allowlisted hosts; re-validates `initial_ip` inside `fetch_media` before socket connect.
   - Generic client-safe RFC 9457 messages across `MEDIA_HOST_BLOCKED`, `MEDIA_REDIRECT_BLOCKED`, `MEDIA_UPSTREAM_ERROR`, `MEDIA_TYPE_DISALLOWED` (415, no reflected `Content-Type`), and `SSRF_HOST_BLOCKED`, with CRLF-sanitized server logging via `_sanitize_log_value`. Preserved `REDIRECT_BLOCKED` detail default for untouched `test_shared_ssrf_transport.py`.
   - Updated legacy HTTPS to HTTP allowlisted downgrade assertion and added `mock_db_session.info = {}` (fixing 4 pre-existing unawaited AsyncMock warnings under `-W error`) in `kanban/tests/media_proxy/test_kan583_media_proxy.py`.
4. **Tests, Coverage & Full-Workspace Static Checks:**
   - `337 passed in 20.26s` under `-W error` (0 failures, 0 warnings); `hidden_dom.py` 96%, `normalize.py` 96%, `unicode_guard.py` 96%, `client.py` 97%, `media_proxy/ssrf.py` 97%, `security/ssrf.py` 100%, `TOTAL` 97%.
   - Full-workspace `ruff check .`, `ruff format --check .` (`4927` files), `mypy` (`1941` files), `lint-imports` (`2` kept, `0` broken), and `python -m scripts.check_no_dashes --all` all exited `0`.
   - `docs/qa/KAN-971/ui-specialist-review.md` records `Verdict: APPROVED` (`ux-architect` Frontend/UX Consumption Audit).
