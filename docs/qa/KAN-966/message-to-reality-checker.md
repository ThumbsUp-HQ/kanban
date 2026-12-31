# KAN-966 Verification Proof Packet

Ticket: `KAN-966` (`[SEC-RTIME-001] Scrub Public Share Fields, History, Attachment Links, and Cross-Tenant Analytics Cache`)
Branch: `feat/KAN-966`
Environment Safety: All tests ran strictly against an isolated local PostgreSQL test database (`KB_TEST_DB_PREFIX=kanban_test_kan966`) as non-superuser `kanban_app` with `FORCE ROW LEVEL SECURITY` enabled. Zero destructive probes or mutations were executed against `k.hackedyour.info` or `192.168.1.101`.

## Summary of Changes

1. Custom field, history, and principal DTO hardening (`kanban/services/public_share_service.py`, `kanban/api/v1/schemas/public_share.py`):
   - Replaced `_SENSITIVE_DICT_KEYS` blocklist in `_sanitize_cf_dict` with strict positive allowlists (`_PUBLIC_USER_DICT_KEYS` and `_PUBLIC_DISPLAY_DICT_KEYS`) and `scrub_text` (via `_scrub_public_cf_string`) across both dict keys and string values.
   - Removed `avatar_url` from `_PUBLIC_USER_DICT_KEYS` while keeping it in `_PRINCIPAL_DICT_MARKERS`, and added schema-level rejection of `avatar_url` in `_validate_public_cf_dict`.
   - Tightened `PublicShareHistoryItem.summary_fields` to `dict[str, str | list[str] | None]` with `_ALLOWED_PUBLIC_HISTORY_SUMMARY_KEYS` allowlist validation (blocking `avatar_url`, `principal_id`, and all unlisted keys).
   - Added `_scrub_history_str` and `_scrub_history_payload` running `scrub_text`, email redaction, and attachment stripping across `_sanitize_history_record` string payloads and `actor_display_name`.
   - Verified `kanban/api/v1/public_shares.py` read-only: every JSON route uses a strict `PublicShare*` `response_model` DTO (only `/attachments/{attachment_id}` and `/icon` return binary `Response` bytes with sandbox CSP and `nosniff`), and zero routes emit `avatar_url`.
   - Verified `kanban/web/src/features/public-share/publicShareApi.ts` read-only: zero references to `avatar_url`.
   - Enforced UTF-8 byte caps on custom field strings (`MAX_PUBLIC_CUSTOM_FIELD_STRING_BYTES = 16384`), single values (`MAX_PUBLIC_CUSTOM_FIELD_VALUE_BYTES = 32768`), and aggregate per-issue custom fields (`MAX_PUBLIC_ISSUE_CUSTOM_FIELDS_BYTES = 65536`) in both `schemas/public_share.py` and `_hydrate_public_issues`.
   - Hardened `list_public_views` and `_sanitize_public_view_filters` to check `View.workspace_id`, `ObjectRecord.project_id`, `View.visibility == 'project'`, filter `state_ids`/`priority_ids`/`label_ids`/`cycle_ids`/`module_ids` strictly against live same-project UUID sets, and scrub `search_query`.
2. Comprehensive URI-02 attachment stripping (`kanban/services/public_share_service.py`):
   - Added bounded interleaved HTML-entity and percent decoding (`_decode_bounded_html_and_percent`), backslash/multi-slash collapse, `urlsplit` handling for absolute `http(s)://` and protocol-relative `//host/...` URLs, `posixpath.normpath` dot-segment normalization, and public-share attachment path support (`/api/v1/public/shares/<token>/attachments/<uuid>`) in `_is_attachment_uri` and `_RE_NORMALIZED_ATTACHMENT_URI`.
   - Added `_strip_markdown_reference_links` (definitions plus explicit/collapsed/shortcut usages), `_strip_markdown_autolinks`, angle-bracket inline target support in `_find_angle_target_close`, CSS comment stripping plus hex/non-hex backslash unescaping (`_unescape_css_escapes`), `url(...)` and `image-set(...)` detection in `_style_attr_has_attachment_uri`, and attribute-level pruning on non-media HTML tags across `src`, `href`, `srcset`, `background`, `style`, `formaction`, and `xlink:href`.
   - Expanded `_RE_BARE_CANDIDATE_URI` to catch absolute `http(s)://`, protocol-relative `//`, zero-padded numeric entities (`&#0000097;`), named HTML5 entities (`&sol;`, `&colon;`), and percent/HTML-entity-encoded bare URIs using disjoint character classes.
   - Scrubbed `Principal.display_name` and `IssueAssignee.free_text_assignee` through `_scrub_history_str` on issues (omitting empty scrubbed `free_text`), comments, and modules (falling back to `REDACTED_ACTOR_NAME`).
3. Tenant- and policy-scoped analytics cache (`kanban/services/public_share_service.py`):
   - Keyed `_PUBLIC_ANALYTICS_CACHE` by `(workspace_id, project_id, share_id, policy_hash, query_params)` where `policy_hash` is a SHA-256 digest of `metadata_policy`, sorted `effective_views`, and `issue_views_enabled`.
   - Added per-workspace LRU sub-cap (`PUBLIC_SHARE_ANALYTICS_CACHE_MAX_ENTRIES_PER_WORKSPACE = 64`) and heaviest-tenant global eviction in `_evict_public_analytics_cache_for_insert` so noisy tenants never evict quieter tenants.
   - Added `invalidate_public_analytics_cache` and invoked it on `update_project_public_share`, `rotate_project_public_share`, `revoke_project_public_share`, and `revoke_all_project_public_shares`.
4. Tests and stale fixture updates:
   - Added `kanban/tests/services/test_public_share_sanitization.py` covering strict allowlisting, key/value `scrub_text`, `avatar_url` omission, history scrubbing, multibyte UTF-8 byte caps, 35 URI-02 attachment vectors (incl. CSS escapes, comments, `image-set`, named/zero-padded entities, interleaved encoding, and `/api/v1/public/shares/<token>/attachments/<uuid>`), cache policy-hash/anti-eviction, and end-to-end FORCE RLS assignee/comment/module display-name scrubbing, saved view UUID filtering, aggregate CF byte capping, and PATCH/revoke cache invalidation.
   - Updated stale pre-KAN-966 test fixtures only: `kanban/tests/api/test_sec_pubshr_003.py` (random nonexistent filter UUIDs replaced with real same-project IDs and assertion that foreign UUID is stripped), `kanban/tests/api/test_sec_pubshr_006.py` (removed stale `avatar_url` expectation and replaced unlisted `"safe"` key with `"label"`), and `kanban/tests/api/test_sec_pubshr_007.py` (replaced unlisted `"primary"`/`"secondary"` keys with `"url"`/`"href"`).

## Turn-1 Primary Source Files

- `docs/qa/KAN-966/unit-test-results.txt` (L1-L11, 11 lines): verbatim 119-test FORCE RLS pytest + `coverage run --include=...` output (`119 passed in 310.24s`, 0 warnings under `-W error`, `schemas/public_share.py` 96%, `public_share_service.py` 96%, untouched `api/v1/public_shares.py` 91%, `TOTAL` 95%).
- `docs/qa/KAN-966/build-check.txt` (L1-L27, 27 lines): verbatim `ruff check .`, `ruff format --check .`, `mypy` (1930 source files), `lint-imports` (2 kept, 0 broken), and `scripts.check_no_dashes --all` output (exit 0).
- `kanban/api/v1/schemas/public_share.py` (L425-L453, 29 lines): `estimate_public_cf_utf8_bytes` compact UTF-8 byte counter.
- `kanban/api/v1/schemas/public_share.py` (L572-L589, 18 lines): `PublicShareIssueSummary._validate_aggregate_custom_field_bytes`.
- `kanban/api/v1/schemas/public_share.py` (L651-L658, 8 lines): `PublicShareHistoryItem._validate_summary_fields` strict key allowlist.
- `kanban/services/public_share_service.py` (L327-L350, 24 lines): `invalidate_public_analytics_cache`.
- `kanban/services/public_share_service.py` (L455-L463, 9 lines): `_decode_bounded_html_and_percent` interleaved bounded loop.
- `kanban/services/public_share_service.py` (L473-L511, 39 lines): `_is_attachment_uri` bounded decoding, `urlsplit`, and `posixpath.normpath`.
- `kanban/services/public_share_service.py` (L726-L763, 38 lines): `_unescape_css_escapes` and `_style_attr_has_attachment_uri` (`url()` + `image-set()`).
- `kanban/services/public_share_service.py` (L862-L870, 9 lines): `strip_inline_attachments` full pipeline.
- `kanban/services/public_share_service.py` (L1026-L1068, 43 lines): `_sanitize_cf_dict` strict allowlisting, key/value scrubbing, and byte budget.
- `kanban/services/public_share_service.py` (L2764-L2796, 33 lines): `_sanitize_history_record` using `_scrub_history_payload`.
- `kanban/services/public_share_service.py` (L3361-L3426, 66 lines): `_sanitize_public_view_filters` project UUID filtering and `search_query` scrubbing.
- `kanban/services/public_share_service.py` (L3652-L3672, 21 lines): `_evict_public_analytics_cache_for_insert` per-workspace and heaviest-tenant LRU.
- `kanban/services/public_share_service.py` (L3740-L3756, 17 lines): `get_public_analytics` tenant- and policy-scoped cache key.

Turn-1 total lines: 392 (`<= 400`).

## Additional Proof Artifacts

- `docs/qa/KAN-966/git-diff.patch`: full diff against merge-base excluding `docs/qa/`.
- `docs/qa/KAN-966/ui-specialist-review.md`: `N/A - Non-UI Ticket`.
- `kanban/tests/services/test_public_share_sanitization.py`: new unit and FORCE RLS integration tests (all 6 passed within the 119-test run).
- `kanban/tests/api/test_sec_pubshr_003.py`, `kanban/tests/api/test_sec_pubshr_006.py`, `kanban/tests/api/test_sec_pubshr_007.py`: stale fixture updates only.
