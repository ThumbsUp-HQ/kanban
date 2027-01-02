# API and Security Specialist Review: KAN-966

Reviewed Code Commit: 68435635c (Note: the immediately following chore(qa) commit modifies ONLY docs/qa/* proof files and zero production/test files; verified via git diff --stat 68435635c..HEAD -- ':!docs/qa/' being empty.)

## 1. HTML-Entity `srcset` / `imagesrcset` / `data-srcset` Hardening - PASS
- `kanban/services/public_share_service.py:248, 771-783`: Bounded `_MAX_HTML_UNESCAPE_PASSES` `html.unescape` loop runs inside `_attr_value_has_attachment_uri` prior to splitting on `,` and whitespace (without percent-decoding before `.split(",")`, keeping `%2C` intact as a path character). Covers `srcset`, `imagesrcset`, and `data-srcset`.
- Regression vectors in `kanban/tests/services/test_public_share_sanitization.py:452-464, 511-515`: covers `&#x20;2x`, semicolon-omitted `&#44`, double-encoded `&amp;#44;`, uppercase `SRCSET`/`IMAGESRCSET`/`DATA-SRCSET`, unquoted `data-srcset`, `imagesrcset` (`200w`/`400w`), `data-srcset` (`1x`/`2x`), and explicit survival assertion `stripped_div == "<div>keep</div>"` with UUID absent.

## 2. Public Share Route DTOs & Zero `avatar_url` - PASS
- `kanban/api/v1/public_shares.py`: AST-verified all `20` route handlers return strict `extra="forbid"` DTOs with zero raw dicts and zero `avatar_url` exposure (`docs/qa/KAN-966/primary-source-excerpts.md`).
- `kanban/tests/security/test_public_shares_rls_and_scrubbing.py:709-770`: covers `load_key_material` success branch and `test_blob_response_media_type_allowlist_and_raster_branches`.

## 3. Saved Views Visibility & Cache Invalidation - PASS
- `_ALLOWED_PUBLIC_VIEW_VISIBILITIES` (`kanban/services/public_share_service.py:3287, 3477-3495`) restricts public saved views strictly to `visibility IN ('project')` and matching project scope.
- `invalidate_public_analytics_cache` invoked at all `4` mutation/revocation sites (`update:1661`, `rotate:1732`, `revoke:1783`, `revoke_all:1838`).

## 4. Test, Coverage & Static Gate Evidence - PASS
- `docs/qa/KAN-966/unit-test-results.txt` (isolated PG16 `kan966r6`, `COVERAGE_CORE=ctrace`, `-v -W error`): `120 passed in 322.56s`, `0` failures, `0` warnings, `EXIT=0`. Branch coverage: `public_shares.py 98%`, `schemas/public_share.py 96%`, `public_share_service.py 96%`, `TOTAL 96%`.
- `docs/qa/KAN-966/build-check.txt`: `make check` 7/7 `EXIT=0`.
- `docs/qa/KAN-966/changed-files-manifest.txt` (`24` entries) and `manifest-verify.txt` (`FAILED_COUNT=0`, `SHA256SUM_EXIT=0`).

Verdict: APPROVED
