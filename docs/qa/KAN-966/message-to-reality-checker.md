# KAN-966 Verification Proof Packet (Round 6 - Final Security Remediation)

Ticket: `KAN-966` (`[SEC-RTIME-001] Scrub Public Share Fields, History, Attachment Links, and Cross-Tenant Analytics Cache`)
Branch: `fix/kan966-r5` (base `main` `b66b6162b`)
Environment Safety: All tests ran strictly against an isolated local `pgvector/pgvector:pg16` PostgreSQL 16 container (`COMPOSE_PROJECT_NAME=kan966r6`, `KB_TEST_DB_PREFIX=kanban_test_kan966r6`, `KB_TEST_PGSOCKET_DIR=/tmp/kb-pgsock-kan966r6`) as non-superuser `kanban_app` with `FORCE ROW LEVEL SECURITY` enabled. Zero destructive probes or mutations were executed against `k.hackedyour.info` or `192.168.1.101`. Isolated PG16 container and socket directory were torn down cleanly after execution.

## First-Step Direct Read List (Exact Disk Line Counts)

Read these compact artifacts first in order:

1. `docs/qa/KAN-966/unit-test-results.txt` (**L1-L20** has literal CLI invocation `COMMAND:`, summary `120 passed in 322.56s`, `EXIT=0`, and full branch coverage table right at the top: `public_shares.py` **`98%`**, `schemas/public_share.py` **`96%`**, `public_share_service.py` **`96%`**, **`TOTAL` `96%`**!).
2. `docs/qa/KAN-966/build-check.txt` (**44 lines**, full `make check` `7/7`, every gate `STEP_EXIT=0`, `EXIT=0`).
3. `docs/qa/KAN-966/primary-source-excerpts.md` (**385 lines**, `EXCERPT_MISMATCHES=0`: ALL 20 AST route handlers in `public_shares.py`, `_ATTACHMENT_URL_ATTRS`, `_attr_value_has_attachment_uri` with bounded HTML-entity unescape + `srcset`/`imagesrcset`/`data-srcset`, `_ALLOWED_PUBLIC_VIEW_VISIBILITIES`, ALL 4 `invalidate_public_analytics_cache` call sites, and verbatim snippets of `test_public_share_sanitization.py` + `test_storage_and_url_contracts.py` AST index).
4. `docs/qa/KAN-966/manifest-verify.txt` (`FAILED_COUNT=0`, `SHA256SUM_EXIT=0`).
5. `docs/qa/KAN-966/git-diff.patch` (scoped delta against `b66b6162b` closing BOTH HTML-entity `srcset` bypasses, adding `imagesrcset`/`data-srcset` + regression vectors, and lifting `public_shares.py` branch coverage from `91%` to `98%`).

Direct test files on disk for independent spot-checking (`repo_read_file`):
- `kanban/tests/services/test_public_share_sanitization.py` (**966 lines**)
- `kanban/tests/security/test_public_shares_rls_and_scrubbing.py` (**770 lines**)
- `kanban/tests/api/test_sec_pubshr_006.py` (**1357 lines**)
- `kanban/tests/contracts/test_storage_and_url_contracts.py` (**1486 lines**)

## Round 6 Security & Coverage Resolution Map

| Item | Resolution | Exact Evidence |
| :--- | :--- | :--- |
| 1. HTML-entity `srcset` Bypass A (`&#x20;2x`) & Bypass B (`&#44` semicolon-omitted comma) | Added bounded `_MAX_HTML_UNESCAPE_PASSES` `html.unescape` loop inside `_attr_value_has_attachment_uri` (NO percent-decoding before `.split(",")`, keeping `%2C` intact as a path char) before splitting on `,` and whitespace. Covers `srcset`, `imagesrcset`, and `data-srcset` (lowercased by parser). | `kanban/services/public_share_service.py:767-823`; excerpt `primary-source-excerpts.md` section `2b` |
| 2. Regression vectors & `<div>` survival assertion | Added vectors for `&#x20;2x`, `&#44`, double-encoded `&amp;#44;`, uppercase `SRCSET`/`IMAGESRCSET`/`DATA-SRCSET`, unquoted `data-srcset`, `imagesrcset` (`200w`/`400w`), `data-srcset` (`1x`/`2x`), plus explicit assertion `stripped_div == "<div>keep</div>"` with UUID absent. | `kanban/tests/services/test_public_share_sanitization.py:440-475,506-517`; excerpt `primary-source-excerpts.md` sections `3a`-`3b` |
| 3. Public-share route handler DTOs & coverage (`91%` -> **`98%`**) | AST-indexed **all 20 route handlers** in `public_shares.py` (zero raw dicts or `avatar_url`). Added `test_blob_response_media_type_allowlist_and_raster_branches` and `load_key_material` success branch test, lifting `public_shares.py` from `91%` to **`98%`** (all 3 modules **`>=96%`**). | `kanban/tests/security/test_public_shares_rls_and_scrubbing.py:709-770`; `docs/qa/KAN-966/unit-test-results.txt:1-20` |
| 4. `invalidate_public_analytics_cache` call sites + `_ALLOWED_PUBLIC_VIEW_VISIBILITIES` | Extracted verbatim definition (`:329-360`), all **4** call sites (`update:1657-1667`, `rotate:1729-1739`, `revoke:1780-1790`, `revoke_all:1835-1845`), `_ALLOWED_PUBLIC_VIEW_VISIBILITIES = ("project",)` (`:3287-3290`), and `list_public_views` query (`:3477-3495`). | `primary-source-excerpts.md` sections `2c`-`2i` |
| 5. `make check 7/7` + manifest integrity | Ran full `make check` (`7/7` gates, `mypy`: `1963` source files clean, `EXIT=0`). Recomputed `changed-files-manifest.txt` last and verified via `sha256sum -c` (`FAILED_COUNT=0`, `SHA256SUM_EXIT=0`). Preserved `api-specialist-review.md` intact for merged-HEAD replacement. | `docs/qa/KAN-966/build-check.txt`, `docs/qa/KAN-966/changed-files-manifest.txt`, `docs/qa/KAN-966/manifest-verify.txt` |

## Case-Level Test Mapping (Exact AST Ranges)

| Security / Functional Case | Test Target (`path::test_function_name`) | Exact AST Range |
| :--- | :--- | :--- |
| **`srcset`/`imagesrcset`/`data-srcset`, `&#x20;`, `&#44`, `&amp;#44;`, uppercase, unquoted, dot-segments, Markdown ref defs** | `kanban/tests/services/test_public_share_sanitization.py::test_strip_inline_attachments_comprehensive_uri02_vectors` | `:434-515` |
| **Baseline URI-02 attachment link stripping** | `kanban/tests/security/test_public_shares_rls_and_scrubbing.py::test_strip_inline_attachments_removes_all_uri_forms` | `:165-181` |
| **`avatar_url` unconditionally absent** | `kanban/tests/services/test_public_share_sanitization.py::test_cf_dict_strict_allowlist_and_key_value_scrubbing`, `::test_history_sanitizer_scrubs_strings_and_dto_rejects_unlisted_keys`, `kanban/tests/api/test_sec_pubshr_006.py::test_sec_pubshr_006_unit_safe_user_and_option_shapes` | `:149-256`, `:259-349`, `:368-414` |
| **Aggregate UTF-8 custom field byte cap** | `kanban/tests/services/test_public_share_sanitization.py::test_custom_field_utf8_byte_caps_multibyte_and_aggregate`, `::test_rls_saved_views_aggregate_cf_bytes_and_cache_invalidation` | `:352-431`, `:621-966` |
| **Cross-tenant analytics cache isolation & invalidation** | `kanban/tests/services/test_public_share_sanitization.py::test_analytics_cache_policy_hash_and_tenant_anti_eviction`, `::test_rls_saved_views_aggregate_cf_bytes_and_cache_invalidation` | `:518-616`, `:621-966` |
| **Saved-view `visibility IN ('project')`, same-project restriction** | `kanban/tests/services/test_public_share_sanitization.py::test_rls_saved_views_aggregate_cf_bytes_and_cache_invalidation` | `:621-966` |
| **Non-superuser `kanban_app` FORCE RLS isolation** | `kanban/tests/security/test_public_shares_rls_and_scrubbing.py::test_force_rls_isolation_and_security_definer_resolver`, `kanban/tests/api/test_sec_pubshr_006.py::test_sec_pubshr_006_malformed_db_payload_no_500_and_rls_concurrency` | `:185-460`, `:1093-1357` |
| **Router KEK provider & safe blob response allowlist** | `kanban/tests/security/test_public_shares_rls_and_scrubbing.py::test_router_helpers_kek_provider_and_session_factory`, `::test_blob_response_media_type_allowlist_and_raster_branches` | `:709-747`, `:750-770` |

## Verification Proof Artifacts

- `docs/qa/KAN-966/unit-test-results.txt`
- `docs/qa/KAN-966/build-check.txt`
- `docs/qa/KAN-966/primary-source-excerpts.md`
- `docs/qa/KAN-966/git-diff.patch`
- `docs/qa/KAN-966/changed-files-manifest.txt`
- `docs/qa/KAN-966/manifest-verify.txt`
- `docs/qa/KAN-966/api-specialist-review.md` (preserved for fresh replacement by `Wave Security Engineer` against merged HEAD)
- `docs/qa/KAN-966/ui-specialist-review.md` (`N/A - Non-UI Ticket`)
