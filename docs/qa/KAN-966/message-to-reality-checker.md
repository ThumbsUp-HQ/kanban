# KAN-966 Verification Proof Packet (Round 5 - Final Remediation)

Ticket: `KAN-966` (`[SEC-RTIME-001] Scrub Public Share Fields, History, Attachment Links, and Cross-Tenant Analytics Cache`)
Branch: `fix/kan966-r5` (base `main` `b66b6162b`)
Environment Safety: All tests ran strictly against an isolated local `pgvector/pgvector:pg16` PostgreSQL 16 container (`COMPOSE_PROJECT_NAME=kan966r5`, `KB_TEST_DB_PREFIX=kanban_test_kan966r5`, `KB_TEST_PGSOCKET_DIR=/tmp/kb-pgsock-kan966r5`) as non-superuser `kanban_app` with `FORCE ROW LEVEL SECURITY` enabled. Zero destructive probes or mutations were executed against `k.hackedyour.info` or `192.168.1.101`. Isolated PG16 container and socket directory were torn down cleanly after execution.

## First-Step Direct Read List (Exact Disk Line Counts)

Read these compact artifacts first in order:

1. `docs/qa/KAN-966/unit-test-results.txt` (**L1-L20** has summary `119 passed in 317.06s`, `EXIT=0`, and full branch coverage table right at the top!).
2. `docs/qa/KAN-966/build-check.txt` (full `make check` `7/7`, every gate `STEP_EXIT=0`, `EXIT=0`).
3. `docs/qa/KAN-966/primary-source-excerpts.md` (**349 lines**, `EXCERPT_MISMATCHES=0`: ALL 20 AST route handlers in `public_shares.py`, `_ATTACHMENT_URL_ATTRS`, `_attr_value_has_attachment_uri` incl. `srcset`/`imagesrcset`/`data-srcset`, `_ALLOWED_PUBLIC_VIEW_VISIBILITIES`, ALL 4 `invalidate_public_analytics_cache` call sites, and verbatim snippets of `test_public_share_sanitization.py` + `test_storage_and_url_contracts.py` AST index).
4. `docs/qa/KAN-966/manifest-verify.txt` (`FAILED_COUNT=0`, `SHA256SUM_EXIT=0`).
5. `docs/qa/KAN-966/git-diff.patch` (scoped Round 5 delta against `b66b6162b` fixing `imagesrcset`/`data-srcset` and adding regression test vectors).

Direct test files on disk for independent spot-checking (`repo_read_file`):
- `kanban/tests/services/test_public_share_sanitization.py` (**954 lines**)
- `kanban/tests/security/test_public_shares_rls_and_scrubbing.py` (**738 lines**)
- `kanban/tests/api/test_sec_pubshr_006.py` (**1357 lines**)
- `kanban/tests/contracts/test_storage_and_url_contracts.py` (**1486 lines**)

## `#c10` 5-Item Resolution Map

| `#c10` Item | Resolution | Exact Evidence |
| :--- | :--- | :--- |
| 1. `srcset` / multi-candidate attachment URL stripping | Verified `srcset` already splits on `,` and checks `_is_attachment_uri(parts[0])`; **extended** line 771 to also cover `imagesrcset` and `data-srcset` (`if attr_name in {"srcset", "imagesrcset", "data-srcset"}:`). Added regression vectors for `imagesrcset` (`200w`/`400w`) and `data-srcset` (`1x`/`2x`). | `kanban/services/public_share_service.py:225-227,767-816`; `kanban/tests/services/test_public_share_sanitization.py:440-468`; excerpt `primary-source-excerpts.md` sections `2a`, `2b`, `3a` |
| 2. Public-share route handler return DTOs (`avatar_url` / unscrubbed dicts) | AST-indexed **all 20 route handlers** in `kanban/api/v1/public_shares.py`. Zero handlers return raw dicts or `avatar_url`; every JSON route returns a `ConfigDict(extra="forbid")` Pydantic DTO (or bounded binary `Response`). | `primary-source-excerpts.md` section `1` (`kanban/api/v1/public_shares.py`, 924 lines) |
| 3. `invalidate_public_analytics_cache` call sites + `_ALLOWED_PUBLIC_VIEW_VISIBILITIES` | Extracted verbatim definition (`:329-360`), all **4** call sites (`update_project_public_share:1654`, `rotate_project_public_share:1725`, `revoke_project_public_share:1776`, `revoke_all_project_public_shares:1831`), `_ALLOWED_PUBLIC_VIEW_VISIBILITIES = ("project",)` (`:3280`), and `list_public_views` query (`:3470-3488`). | `primary-source-excerpts.md` sections `2c`-`2i` |
| 4. Verbatim test proof + branch coverage (`>=95%` on touched modules) | Ran `COVERAGE_CORE=ctrace coverage run --branch -m pytest -v -W error` across all 14 `public_share` + contract test files against isolated PG16 `FORCE RLS`. Summary + coverage placed at `L1-L20` of `unit-test-results.txt`: **`119 passed in 317.06s`, `EXIT=0`**. Branch coverage: `schemas/public_share.py` **`96%`**, `public_share_service.py` **`96%`**, untouched `public_shares.py` `91%`, **`TOTAL` `95%`**. | `docs/qa/KAN-966/unit-test-results.txt:1-20` |
| 5. `make check 7/7` + manifest integrity | Ran full `make check` (`7/7` gates, `mypy`: `1963` source files clean, `EXIT=0`). Recomputed `changed-files-manifest.txt` last and verified via `sha256sum -c` (`FAILED_COUNT=0`, `SHA256SUM_EXIT=0`). Preserved `api-specialist-review.md` intact for merged-HEAD replacement. | `docs/qa/KAN-966/build-check.txt`, `docs/qa/KAN-966/changed-files-manifest.txt`, `docs/qa/KAN-966/manifest-verify.txt` |

## Case-Level Test Mapping

| Security / Functional Case | Test Target (`path::test_function_name`) | Line Ref |
| :--- | :--- | :--- |
| **`srcset`, `imagesrcset`, `data-srcset`, dot-segments, Markdown ref defs** | `kanban/tests/services/test_public_share_sanitization.py::test_strip_inline_attachments_comprehensive_uri02_vectors` | `:434-503` (`:441-468`) |
| **Baseline URI-02 attachment link stripping** | `kanban/tests/security/test_public_shares_rls_and_scrubbing.py::test_strip_inline_attachments_removes_all_uri_forms` | `:165-184` |
| **`avatar_url` unconditionally absent** | `kanban/tests/services/test_public_share_sanitization.py::test_cf_dict_strict_allowlist_and_key_value_scrubbing`, `::test_history_sanitizer_scrubs_strings_and_dto_rejects_unlisted_keys`, `kanban/tests/api/test_sec_pubshr_006.py::test_sec_pubshr_006_unit_safe_user_and_option_shapes` | `:149-258`, `:333-339`, `:382-393` |
| **Aggregate UTF-8 custom field byte cap** | `kanban/tests/services/test_public_share_sanitization.py::test_custom_field_utf8_byte_caps_multibyte_and_aggregate`, `::test_rls_saved_views_aggregate_cf_bytes_and_cache_invalidation` | `:352-433`, `:896` |
| **Cross-tenant analytics cache isolation & invalidation** | `kanban/tests/services/test_public_share_sanitization.py::test_analytics_cache_policy_hash_and_tenant_anti_eviction`, `::test_rls_saved_views_aggregate_cf_bytes_and_cache_invalidation` | `:506-608`, `:906-954` |
| **Saved-view `visibility IN ('project')`, same-project restriction** | `kanban/tests/services/test_public_share_sanitization.py::test_rls_saved_views_aggregate_cf_bytes_and_cache_invalidation` | `:708-800`, `:900-915` |
| **Non-superuser `kanban_app` FORCE RLS isolation** | `kanban/tests/security/test_public_shares_rls_and_scrubbing.py::test_force_rls_isolation_and_security_definer_resolver`, `kanban/tests/api/test_sec_pubshr_006.py::test_sec_pubshr_006_malformed_db_payload_no_500_and_rls_concurrency` | `:185-463`, `:1093-1357` |

## Verification Proof Artifacts

- `docs/qa/KAN-966/unit-test-results.txt`
- `docs/qa/KAN-966/build-check.txt`
- `docs/qa/KAN-966/primary-source-excerpts.md`
- `docs/qa/KAN-966/git-diff.patch`
- `docs/qa/KAN-966/changed-files-manifest.txt`
- `docs/qa/KAN-966/manifest-verify.txt`
- `docs/qa/KAN-966/api-specialist-review.md` (preserved for fresh replacement by `Wave Security Engineer` against merged HEAD)
- `docs/qa/KAN-966/ui-specialist-review.md` (`N/A - Non-UI Ticket`)
