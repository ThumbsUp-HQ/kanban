# KAN-971 Forensic QA Evidence Packet

**Ticket:** KAN-971 (`[SEC-MDPROXY-001] Harden Hidden-DOM/Entity Normalization and Block Cloud Metadata IPs in Media Proxy`)
**Branch:** `feat/KAN-971`
**Environment & Safety:** All unit tests executed locally against hermetic in-memory doubles (`_StubResolver`, `_RawResponseTransport`, `MockSpyResolver`, `MockSpyTransport`, `FakeValkey`). Zero destructive or administrative probes were executed against `k.hackedyour.info` or `192.168.1.101`.

## Turn-1 Primary Source Files

Summed targeted line count: **385 lines** (strictly `<= 420` lines; targeted source ranges and verbatim logs only).

- `docs/qa/KAN-971/unit-test-results.txt` (`L1-L41`, 41 lines) - verbatim `coverage run -m pytest -W error` output (`330 passed in 24.41s`, 0 failures, 0 warnings, all 6 target modules `>= 96%`, `TOTAL 97%` coverage)
- `docs/qa/KAN-971/build-check.txt` (`L1-L31`, 31 lines) - verbatim `ruff check`, `ruff format --check`, `mypy` (6 source files), `lint-imports` (2 kept, 0 broken), and `scripts/check_no_dashes.py --all`
- `kanban/content/hidden_dom.py` (`L138-L168`, 31 lines) - non-regex single-pass `_strip_css_comments` stripping unclosed `/*` fail-closed to EOF, called from `decode_css_escapes`
- `kanban/content/unicode_guard.py` (`L120-L188`, 69 lines) - `strip_invisible_html_entities` stripping invisible/BiDi/control entities, rejecting numeric lone surrogates (`INVALID_UTF8_SURROGATE`), and preserving `U+FE0F`
- `kanban/content/normalize.py` (`L320-L357`, 38 lines) - `_normalize_html_content` running post-entity Unicode guard on both IDE-wrapper and GFM paths before link disarming
- `kanban/content/normalize.py` (`L490-L502`, 13 lines) - `_restore_sentinels` single-pass linear `re.sub` callback helper
- `kanban/content/normalize.py` (`L547-L567`, 21 lines) - Pass-5 fallback calling `prune_hidden_dom` before `nh3_clean_html`, linear autolink restoration, and post-entity guard
- `kanban/security/ssrf.py` (`L33-L48`, 16 lines) - shared `HARD_DENIED_METADATA_NETWORKS` constant covering `169.254.0.0/16`, `100.100.100.200/32`, `fd00:ec2::254/128`, `64:ff9b:1::/48`, and `168.63.129.16/32`
- `kanban/security/ssrf.py` (`L108-L135`, 28 lines) - `is_hard_denied_metadata_ip` checked after `_unwrap_ip` and before `is_public_global_ip`
- `kanban/security/ssrf.py` (`L378-L398`, 21 lines) - `validate_not_redirect` with CRLF-sanitized server logging and generic client-safe `MEDIA_REDIRECT_BLOCKED` detail
- `kanban/media_proxy/ssrf.py` (`L88-L110`, 23 lines) - strict ASCII LDH `_is_valid_allowlist_hostname` (`isascii()`, `<= 253`, label regex) and `removesuffix(".")` in `_normalize_single_allowlist_entry`
- `kanban/media_proxy/ssrf.py` (`L213-L225`, 13 lines) - `is_allowed_split_horizon_ip` checking `is_hard_denied_metadata_ip` after `_unwrap_ip` and before `_SPLIT_HORIZON_INTERNAL_NETWORKS`
- `kanban/media_proxy/client.py` (`L263-L280`, 18 lines) - unconditional HTTPS to HTTP redirect downgrade block even for allowlisted hosts
- `kanban/media_proxy/client.py` (`L508-L529`, 22 lines) - `initial_ip` re-validation inside `PinnedTlsMediaClient.fetch_media` before socket connection

## Definition of Done Traceability

1. **Hidden-DOM, Post-Entity Unicode Guard & Linear Sentinel Restoration:**
   - `kanban/content/hidden_dom.py`: replaced regex CSS comment stripping with `_strip_css_comments`, a single-pass non-regex scan that strips unclosed `/*` comments fail-closed to EOF (`test_strip_css_comments_unclosed_fail_closed`, `test_decode_css_escapes_comment_opener_reconstruction_blocked`).
   - `kanban/content/normalize.py`: Pass-5 `else:` fallback now runs `prune_hidden_dom(current)` before `nh3_clean_html` and records pruned count/reasons (`test_pass5_fallback_never_skips_prune_hidden_dom`).
   - `kanban/content/unicode_guard.py` + `kanban/content/normalize.py`: `strip_invisible_html_entities` and post-decode `strip_invisible_and_control_chars` execute on both HTML (including IDE wrapper) and Markdown branches (with and without `<`), rejecting numeric lone surrogates while preserving `U+FE0F` for heart emoji reactions in `kanban/services/comments.py` (`test_strip_invisible_html_entities_behaviors`, `test_post_entity_unicode_guard_html_and_markdown_branches`, `test_variation_selector_fe0f_preserved_for_comments_heart`).
   - `kanban/content/normalize.py`: replaced both `O(N*K)` sentinel loops (`autolinks` and `spans`) with single-pass `re.sub` callback `_restore_sentinels` (`test_restore_sentinels_linear_single_pass_under_50ms`, `< 50ms` on 100 KiB multi-sentinel Markdown).
2. **Shared Hard-Denied Metadata IPs & Strict Allowlist Validation:**
   - `kanban/security/ssrf.py` exports `HARD_DENIED_METADATA_NETWORKS` and `is_hard_denied_metadata_ip` (re-exported by `kanban/media_proxy/ssrf.py` and ready for import by `kanban/ai_config/net_guard.py` and `kanban/repos/url_policy.py`), covering `169.254.0.0/16` (including `169.254.169.254` and ECS `169.254.170.2`), `100.100.100.200/32`, `fd00:ec2::254/128`, `64:ff9b:1::/48`, and `168.63.129.16/32`.
   - Evaluated after IPv4-mapped/NAT64 unwrapping and before both `is_public_global_ip` and `_SPLIT_HORIZON_INTERNAL_NETWORKS` so `KANBAN_MEDIA_PROXY_ALLOWED_HOSTS` can never bypass metadata ranges (`test_shared_hard_denied_metadata_networks_constant`, `test_metadata_ips_never_bypassed_even_when_allowlisted`).
   - `_is_valid_allowlist_hostname` enforces `host.isascii()`, `len(host) <= 253`, and `^[a-zA-Z0-9](?:[a-zA-Z0-9-]{0,61}[a-zA-Z0-9])?$` per label, rejecting empty `..` labels, leading/trailing `-`, non-ASCII, wildcards, and IP literals (`test_strict_allowlist_hostname_validation`).
3. **Redirect Downgrade Block, `initial_ip` Re-Validation & Generic Error Responses:**
   - Unconditionally blocks `current.scheme == "https" and next_scheme == "http"` redirects across `301/302/303/307/308` even when targeting allowlisted hosts (`test_https_to_http_redirect_downgrade_blocked_even_allowlisted`). Updated the legacy downgrade test in `kanban/tests/media_proxy/test_kan583_media_proxy.py` (and added `mock_db_session.info = {}` to eliminate 4 pre-existing unawaited `AsyncMock` warnings under `-W error`).
   - Re-validates `initial_ip` inside `PinnedTlsMediaClient.fetch_media` before opening any socket (`test_fetch_media_revalidates_initial_ip`).
   - Replaced raw resolved IP, hostname, DNS exception, HTTP status code, and raw non-HTTP banner details in `MEDIA_HOST_BLOCKED`, `MEDIA_REDIRECT_BLOCKED`, `MEDIA_UPSTREAM_ERROR`, and `SSRF_HOST_BLOCKED` with generic client-safe RFC 9457 messages, logging CRLF-sanitized diagnostics server-side via `_sanitize_log_value` (`test_generic_client_safe_errors_and_sanitized_logs`, `test_client_bounded_read_header_and_redirect_errors`, `test_client_chunked_body_error_responses`).
4. **Tests, Coverage & Static Verification:**
   - `330 passed in 24.41s` under `-W error` (0 failures, 0 warnings).
   - Coverage: `hidden_dom.py` 96%, `normalize.py` 96%, `unicode_guard.py` 96%, `client.py` 97%, `ssrf.py` (media_proxy) 96%, `ssrf.py` (security) 100%, `TOTAL` 97%.
   - `ruff check`, `ruff format --check`, `mypy`, `lint-imports`, and `scripts/check_no_dashes.py --all` all exited `0`.
   - `docs/qa/KAN-971/ui-specialist-review.md` records `N/A - Non-UI Ticket`.
