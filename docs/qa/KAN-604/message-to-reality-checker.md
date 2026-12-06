# Verification Proof Packet - KAN-604

## Summary
Implemented the hardened multi-preset unauthenticated project share backend and security boundary (`KAN-604`):
- Linear Alembic migration `p6_35_project_public_shares` (`database/migrations/versions/p6_35_project_public_shares.py`, `.up.sql`, `.down.sql`) adding `project_public_shares` with `ENABLE` + `FORCE ROW LEVEL SECURITY`, DB `CHECK` constraints (`name`, `description`, `token_sha256`, `shared_views_json`/`default_view`, `metadata_policy_json` `show_reactions => show_comments`, `revoked_at`/`revoked_by_id`), partial unique index `uq_project_public_shares_active_name` on `(project_id, lower(name)) WHERE revoked_at IS NULL`, and `SECURITY DEFINER` resolver `kb_auth.resolve_public_share_token(BYTEA)` owned by `kb_auth_owner` (`GRANT EXECUTE TO kanban_app`, returning metadata only when `s.revoked_at IS NULL AND o.deleted_at IS NULL`).
- ORM model `ProjectPublicShare` in `database/models/public_share.py` re-exported in `database/models/__init__.py`.
- Registered `CRYP-04` AES-256-GCM AAD format `kanban/public-share/v1|{share_id}|{workspace_id}|{project_id}` in `kanban/storage_contracts.py` and sealed tokens (`shr_` + 43-char URL-safe entropy) via `seal_bound` / `open_bound`.
- Added `shr_[A-Za-z0-9_-]{32,}` credential scrubber in `kanban/logging.py` (`[REDACTED:PUBLIC_SHARE_TOKEN]`).
- Implemented governance split under `/api/v1/projects/{project_ref}/public-shares`:
  - `GET` list / `/{share_id}` & `POST` `/{share_id}/revoke` / `/revoke-all`: `PROJECT_ADMIN` (`Capability.ADMIN`), `WORKSPACE_ADMIN`, `SERVER_ADMIN` at `AAL1` (unsealing `share_url` only for active rows; permanent one-way revoke).
  - `POST` create, `PATCH /{share_id}`, `POST /{share_id}/rotate`: `WORKSPACE_ADMIN` / `SERVER_ADMIN` ONLY + fresh `AAL2` (`require_admin_aal2`), explicit `acknowledged_public_exposure: true` (`422` otherwise), max 25 active shares per project (`409 SHARE_LIMIT_REACHED`), immutable revoked shares (`409 SHARE_REVOKED`), and audit events (`PROJECT_PUBLIC_SHARE_CREATED`, `PROJECT_PUBLIC_SHARE_UPDATED`, `PROJECT_PUBLIC_SHARE_ROTATED`, `PROJECT_PUBLIC_SHARE_REVOKED`).
- Implemented `FORCE RLS` contained read-only unauthenticated routes under `/api/v1/public/shares/{token}/*` (`/`, `/issues`, `/issues/{key}`, `/issues/{key}/comments`, `/issues/{key}/history`, `/cycles`, `/modules`, `/docs`, `/stickies`, `/analytics`, `/views`, `/attachments/{attachment_id}`, `/icon`) with strict Pydantic `extra="forbid"` wire allowlist DTOs, live `compute_effective_project_features` view/default intersection, `timing_floor(floor_ms=25.0)`, IP-keyed sliding-window rate limiting (`PUBLIC_SHARE_READ_IP`), mandatory headers (`Referrer-Policy: no-referrer`, `Cache-Control: no-store, max-age=0`, `X-Robots-Tag: noindex, nofollow, noarchive`), and sandboxed attachment/icon CSP (`Content-Security-Policy: default-src 'none'; sandbox`, `X-Content-Type-Options: nosniff`).
- Updated `README.md` and `kanban/tests/test_feature_comparison_parity.py` for live codebase metrics parity (`98` models, `98` migrations, `327` OpenAPI paths, `434` operations, `454` schemas).

## Browser Screenshots
`N/A - Backend Ticket` (frontend public share reader UI and settings controls are implemented and visually verified in `KAN-605`).

## Evidence Inventory
- `docs/qa/KAN-604/git-diff.patch`: Full unedited git diff against `main` (including all new untracked source/migration/test files).
- `docs/qa/KAN-604/migration-and-rls-check.txt`: Raw output of `uv run kanban-ctl db check-migrations --static-only` (`98 migrations valid. Single head: p6_35_project_public_shares`) plus `11 passed` across `test_p6_35_project_public_shares_migration.py`, `test_p1_17_models.py`, and `test_p1_14_rls_catalog.py`.
- `docs/qa/KAN-604/unit-test-results.txt`: Raw output of `31 passed` across `test_public_shares_rls_and_scrubbing.py`, `test_public_shares_api.py`, `test_storage_and_url_contracts.py`, and `test_feature_comparison_parity.py`, with coverage report:
  - `database/models/public_share.py`: `100%`
  - `kanban/api/v1/public_shares.py`: `97%`
  - `kanban/api/v1/schemas/public_share.py`: `95%`
  - `kanban/services/public_share_service.py`: `95%`
  - Combined touched modules: `95%` (`>=95%` requirement met).
- `docs/qa/KAN-604/build-check.txt`: Raw output of `ruff check .`, `ruff format --check .`, `mypy`, `lint-imports` (2 kept, 0 broken), and `scripts.check_no_dashes --all` (all exit 0).
- `docs/qa/KAN-604/changed-files-manifest.txt`: SHA-256 manifest verified with `sha256sum -c`.
